"""The dashboard's brain: everything the Apps Script backend did, on top of SQLite.

Runner verbs (ping, claim, devices, settings, report, log, summary, cost, phone_report, costs_open, enqueue, queue_manual,
queue_videos, inspect) answer exactly like the Apps Script web app, so the runner needs no change except its address. The
rest is what the sheet's menu and triggers did: queue the Routine, the Manual rows and the approved Videos rows, draft comments
with Gemini, start the cloud routine, and expire what did not run.
"""

import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import timedelta

from . import drafting as D
from .features import PERSONA_SLOTS, FeaturesMixin
from .store import EDITABLE
from .timeutil import iso, minutes_of, normalize_hhmm, now_utc, parse_iso, tzinfo_for

ALLOWED_ACTIONS_FALLBACK = [
    "open-app", "force-stop", "deep-link", "key", "tap", "swipe", "type", "sleep", "screenshot", "click-text", "wait-text",
    "assert-text", "check-device", "description-link", "webhook", "flow", "clear-ads", "tap-like", "send-comment", "pause-video",
    "play-video", "seek-video", "ready-check", "select-account", "dismiss-popup", "wait-stable"]

STALE_MINUTES = 15            # a task stuck in "running" longer than this is handed out again
CELL_LIMIT = 2000
CATCH_UP_MINUTES = 360        # if the tick was missed, still start the day's batch up to this late
REPORT_KEEP_DAYS = 90
MAX_DRAFTS_PER_RUN = 3
DRAFT_TRIES = 3
DRAFT_TRIES_BUSY = 8
TERMINAL = ("success", "failed", "skipped", "expired", "error")
FIRE_URL_RE = re.compile(r"^https://api\.anthropic\.com/v1/claude_code/routines/trig_[A-Za-z0-9]+/fire$")
FIRE_COOLDOWN_MIN = 15
SEED_PATH = os.path.join(os.path.dirname(__file__), "seed", "seed.json")


def truthy(v):
    return v is True or str(v).strip().lower() in ("true", "yes", "y", "1", "on", "checked")


def blank(v):
    return v is None or str(v).strip() == ""


def clip(v, n=CELL_LIMIT):
    return D.clip(v, n)


def slug(s):
    return re.sub(r"^-+|-+$", "", re.sub(r"[^a-z0-9]+", "-", str(s).lower())) or "phone"


def fill_template(template, value, duration):
    out = "{}" if template is None or template == "" else str(template)
    v = "" if value is None else str(value).strip()
    d = "" if duration is None else str(duration).strip()
    if "{value}" in out and v == "":
        raise ValueError('this task needs a value (link or text) in the "value" column')
    if "{duration}" in out and d == "":
        raise ValueError("this task needs a duration_s")
    out = out.replace('"{value}"', json.dumps(v)).replace('"{duration}"', json.dumps(d))
    if "{value}" in out:
        if v[:1] in ("[", "{"):
            try:
                parsed_v = json.loads(v)
            except ValueError:
                raise ValueError("value must be valid JSON for this task")
            if not isinstance(parsed_v, (list, dict)):
                raise ValueError("value must be a JSON array or object for this task")
            out = out.replace("{value}", json.dumps(parsed_v))
        else:
            out = out.replace("{value}", _number(v, "value must be a number for this task"))
    if "{duration}" in out:
        out = out.replace("{duration}", _number(d, "duration_s must be a number"))
    return out


def _number(text, message):
    try:
        n = float(text)
    except ValueError:
        raise ValueError(message)
    if not math.isfinite(n):                                      # "inf", "nan" and "1e999" are not numbers a task can use
        raise ValueError(message)
    return str(int(n)) if n == int(n) else repr(n)


def default_http(method, url, headers, body, timeout):
    req = urllib.request.Request(url, data=body.encode("utf-8") if isinstance(body, str) else body, headers=headers or {},
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode("utf-8", "replace")
        finally:
            e.close()



def _serialised(fn):
    """Run a queue-building method while holding the engine's queue lock (re-entrant: queue_manual calls enqueue)."""
    import functools

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self.queue_lock:
            return fn(self, *args, **kwargs)
    return wrapper


class Engine(FeaturesMixin):
    def __init__(self, store, env=None, clock=None, http=None, sleep=None):
        self.s = store
        self.env = env if env is not None else os.environ
        self.clock = clock or now_utc
        self.http = http or default_http
        self.sleep = sleep or time.sleep
        self.draft_lock = threading.Lock()
        self.queue_lock = threading.RLock()                       # one queue operation at a time (a double click, a second tab, the tick)
        with open(SEED_PATH, encoding="utf-8") as f:
            seed = json.load(f)
        self.allowed = seed.get("allowed_actions") or ALLOWED_ACTIONS_FALLBACK
        self._seed_if_empty(seed)

    # ---------------------------------------------------------------------------------------------------------------
    # first start
    # ---------------------------------------------------------------------------------------------------------------
    def _seed_if_empty(self, seed):
        if not self.s.rows("library"):
            for r in seed["library"]:
                self.s.add_row("library", r)
        if not self.s.rows("playbooks"):
            for r in seed["playbooks"]:
                self.s.add_row("playbooks", r)
        if not self.s.rows("qa_targets") and seed.get("qa_targets"):
            for r in seed["qa_targets"]:
                self.s.add_row("qa_targets", r)
        have = {r["key"] for r in self.s.settings_rows()}
        for r in seed["settings"]:
            if r["key"] not in have:
                self.s.set_setting(r["key"], r["value"], r["help"])

    # ---------------------------------------------------------------------------------------------------------------
    # settings and time
    # ---------------------------------------------------------------------------------------------------------------
    def settings_map(self):
        m = {}
        for r in self.s.settings_rows():
            if r["value"] not in ("", None):
                m[r["key"]] = r["value"]
        return m

    def settings_for_runner(self):
        return {k: str(v) for k, v in self.settings_map().items()}

    def tz(self, settings=None):
        settings = settings if settings is not None else self.settings_map()
        return tzinfo_for((settings.get("timezone") or self.env.get("DASHBOARD_TZ") or "UTC"))

    def local_now(self, settings=None):
        return self.clock().astimezone(self.tz(settings))

    def today(self, settings=None):
        return self.local_now(settings).strftime("%Y-%m-%d")

    def now_iso(self):
        return iso(self.clock())

    # ---------------------------------------------------------------------------------------------------------------
    # runner verbs
    # ---------------------------------------------------------------------------------------------------------------
    def handle_runner(self, body):
        """Same verbs, same answers as the Apps Script web app. Never raises."""
        try:
            action = body.get("action")
            table = {
                "ping": lambda: {"ok": True, "now": self.now_iso()},
                "claim": lambda: self.claim(body),
                "devices": self.devices,
                "settings": lambda: {"ok": True, "settings": self.settings_for_runner()},
                "report": lambda: self.report(body),
                "log": lambda: self.log(body),
                "summary": lambda: self.summary(body),
                "cost": lambda: self.cost(body),
                "phone_report": lambda: self.phone_report(body),
                "costs_open": self.costs_open,
                "enqueue": lambda: self.enqueue_now(body),
                "queue_manual": lambda: self.queue_manual(dry_run=bool(body.get("dry_run")), hold_others=bool(body.get("hold_others"))),
                "queue_videos": lambda: self.queue_videos(dry_run=bool(body.get("dry_run")), hold_others=bool(body.get("hold_others"))),
                "queue_feed": lambda: self.queue_feed(dry_run=bool(body.get("dry_run")), hold_others=bool(body.get("hold_others"))),
                "queue_trials": lambda: self.queue_trials(dry_run=bool(body.get("dry_run")), hold_others=bool(body.get("hold_others", True)), force=bool(body.get("force"))),
                "queue_weekly_qa": lambda: self.queue_weekly_qa(count=body.get("count")),
                "warmup_refresh": self.warmup_refresh,
                "inspect": self.inspect,
            }
            fn = table.get(action)
            return fn() if fn else {"ok": False, "error": "unknown_action"}
        except Exception as e:                                    # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def _waiting(self, row, now):
        status = str(row["status"] or "").strip().lower()
        stale = False
        if status == "running" and row["claimed_at"]:
            t = parse_iso(row["claimed_at"])
            stale = bool(t and (now - t) > timedelta(minutes=STALE_MINUTES))
        action = str(row["action"] or "").strip()
        if not action or action.lower() == "warmup":
            return False
        return status in ("", "pending") or stale

    def claim(self, body):
        worker = str(body.get("worker", ""))
        limit = max(1, min(int(body.get("limit") or 1), 20))
        exact = bool(body.get("exact"))
        now = self.clock()
        claimed = []
        with self.s.transaction():
            for row in self.s.query("SELECT * FROM tasks WHERE status IN ('', 'pending', 'running') ORDER BY seq"):
                if len(claimed) >= limit:
                    break
                if not self._waiting(row, now):
                    continue
                device = str(row["device"] or "").strip()
                if device and device != worker:
                    continue
                if not device and exact:
                    continue
                self.s.run("UPDATE tasks SET status='running', worker=?, claimed_at=? WHERE seq=?", (worker, iso(now), row["seq"]))
                claimed.append({"task_id": row["task_id"], "device": device, "action": str(row["action"]).strip(),
                                "params": str(row["params"] or ""), "attempts": int(row["attempts"] or 0)})
        return {"ok": True, "tasks": claimed}

    def devices(self):
        now = self.clock()
        seen, blank_count = {}, 0
        for row in self.s.query("SELECT * FROM tasks WHERE status IN ('', 'pending', 'running')"):
            if not self._waiting(row, now):
                continue
            device = str(row["device"] or "").strip()
            if device:
                seen[device] = True
            else:
                blank_count += 1
        return {"ok": True, "devices": list(seen), "blank": blank_count}

    def report(self, body):
        status = str(body.get("status") or "unknown")
        row = self.s.one("SELECT * FROM tasks WHERE task_id=?", (str(body.get("task_id", "")),))
        if row:
            final = "success" if status == "success" else ("skipped" if status == "skipped" else "failed")
            self.s.run("UPDATE tasks SET status=?, attempts=?, finished_at=?, result=? WHERE seq=?",
                       (final, int(body.get("attempts") or 0), self.now_iso(), clip(body.get("message")), row["seq"]))
        self.s.run("INSERT INTO reports(timestamp,run_id,task_id,device,action,status,attempts,duration_s,message,output,phone,task) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   (self.now_iso(), body.get("run_id") or "", body.get("task_id") or "", body.get("device") or "",
                    body.get("task_action") or "", status, int(body.get("attempts") or 0), float(body.get("duration_s") or 0),
                    clip(body.get("message")), clip(_as_text(body.get("output"))), (row or {}).get("phone") or "",
                    (row or {}).get("task") or ""))
        if row and row["phone"] and str(body.get("task_action")) == "ready-check":
            self.mark_ready(str(row["phone"]), status == "success", body.get("message"))
        if row and row["phone"]:
            active_acc = str(body.get("active_account") or "").strip()
            if not active_acc and isinstance(body.get("output"), dict):
                active_acc = str(body["output"].get("active_account") or "").strip()
            elif not active_acc and isinstance(body.get("output"), str) and body["output"].strip().startswith("{"):
                try:
                    active_acc = str(json.loads(body["output"]).get("active_account") or "").strip()
                except ValueError:
                    active_acc = ""
            if not active_acc and status == "success" and str(body.get("task_action")) == "select-account":
                active_acc = str(row["account"] or row["value"] or "").strip()
            if active_acc:
                self.sync_persona_active(str(row["phone"]), active_acc)
        if row and row["task"] == "Claim trial":
            self.on_trial_report(row, status, body)
        return {"ok": True}

    def mark_ready(self, label, ready, message):
        """A readiness check's result goes to the Phones tab: engage_ready ticked, or engage_note saying what to fix."""
        self.s.run('UPDATE phones SET engage_ready=?, engage_note=? WHERE label=?',
                   (1 if ready else 0, "" if ready else clip(message), label))

    def log(self, body):
        self.s.run("INSERT INTO reports(timestamp,run_id,task_id,device,action,status,message,output) VALUES(?,?,?,?,?,?,?,?)",
                   (self.now_iso(), body.get("run_id") or "", body.get("task_id") or "", body.get("device") or "",
                    body.get("task_action") or "event", body.get("level") or "info", clip(body.get("message")),
                    clip(_as_text(body.get("output")))))
        return {"ok": True}

    def cost(self, body):
        run_id, phone_id = str(body.get("run_id", "")), str(body.get("phone_id", ""))
        status = str(body.get("status") or "closed")
        cost = body.get("cost")
        cost = None if cost in ("", None) else float(cost)
        started = parse_iso(body.get("started"))
        day = (started or self.clock()).astimezone(self.tz()).strftime("%Y-%m-%d")
        existing = self.s.one("SELECT * FROM costs WHERE run_id=? AND phone_id=?", (run_id, phone_id))
        if existing and status == "open" and str(existing["status"]) != "open":
            return {"ok": True, "ignored": "already " + str(existing["status"])}
        values = (day, self.now_iso(), run_id, str(body.get("device", "")), phone_id, float(body.get("minutes") or 0), cost,
                  str(body.get("currency", "")), str(body.get("started", "")), str(body.get("ended", "")), status,
                  clip(body.get("note")))
        if existing:
            self.s.run("UPDATE costs SET date=?,timestamp=?,run_id=?,device=?,phone_id=?,minutes=?,cost=?,currency=?,started=?,"
                       "ended=?,status=?,note=? WHERE id=?", values + (existing["id"],))
        else:
            self.s.run("INSERT INTO costs(date,timestamp,run_id,device,phone_id,minutes,cost,currency,started,ended,status,note) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", values)
        return {"ok": True}

    def costs_open(self):
        rows = [{"run_id": r["run_id"], "device": r["device"], "phone_id": r["phone_id"], "started": r["started"]}
                for r in self.s.query("SELECT * FROM costs WHERE status='open'")]
        return {"ok": True, "rows": rows}

    def phone_report(self, body):
        run_id, device = str(body.get("run_id", "")), str(body.get("device", ""))
        pid = device.replace("cloud:", "", 1) if device.startswith("cloud:") else device
        ph = self.s.one("SELECT label FROM phones WHERE phone_id=?", (pid,))
        values = (self.today(), self.now_iso(), run_id, (ph or {}).get("label") or device, device, int(body.get("tasks") or 0),
                  int(body.get("done") or 0), int(body.get("failed") or 0), int(body.get("skipped") or 0),
                  int(body.get("ads_skipped") or 0), int(body.get("ads_wait_s") or 0), int(body.get("recoveries") or 0),
                  clip(body.get("first_problem")), clip(body.get("problems")))
        existing = self.s.one("SELECT id FROM phone_report WHERE run_id=? AND device=?", (run_id, device))
        if existing:
            self.s.run("UPDATE phone_report SET date=?,timestamp=?,run_id=?,phone=?,device=?,tasks=?,done=?,failed=?,skipped=?,"
                       "ads_skipped=?,ads_wait_s=?,restarts=?,first_problem=?,problems=? WHERE id=?", values + (existing["id"],))
        else:
            self.s.run("INSERT INTO phone_report(date,timestamp,run_id,phone,device,tasks,done,failed,skipped,ads_skipped,"
                       "ads_wait_s,restarts,first_problem,problems) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", values)
        return {"ok": True}

    def summary(self, body):
        self.s.run("INSERT INTO runs(run_id,started,finished,workers,total,success,failed,other,notes) VALUES(?,?,?,?,?,?,?,?,?)",
                   (body.get("run_id") or "", body.get("started") or "", body.get("finished") or self.now_iso(),
                    body.get("workers") or "", int(body.get("total") or 0), int(body.get("success") or 0),
                    int(body.get("failed") or 0), int(body.get("other") or 0), clip(body.get("notes"))))
        return {"ok": True}

    def inspect(self):
        m = self.settings_map()
        return {"ok": True, "backend": "dashboard", "tabs": {t: len(self.s.rows(t)) for t in tuple(EDITABLE)},
                "settings": {"enabled": m.get("enabled"), "paused": m.get("paused"), "run_time": m.get("run_time"),
                             "timezone": str(self.tz(m))},
                "last_batch": self.s.kv_get("LAST_BATCH"), "last_scheduled_date": self.s.kv_get("LAST_SCHEDULED_DATE")}

    # ---------------------------------------------------------------------------------------------------------------
    # queue building
    # ---------------------------------------------------------------------------------------------------------------
    def read_phones(self):
        out = {}
        for r in self.s.rows("phones"):
            label = str(r["label"] or "").strip()
            if not label:
                continue
            typ = str(r["type"] or "cloud").strip().lower()
            pid = str(r["phone_id"] or "").strip()
            p = {"enabled": bool(r["enabled"]), "device": "", "error": "", "group": str(r["group"] or "").strip()}
            if typ == "local":
                if not re.fullmatch(r"[A-Za-z0-9_.:\-]+", pid):
                    p["error"] = f'phone "{label}" needs an ADB serial in phone_id.'
                p["device"] = pid
            else:
                if not re.fullmatch(r"[A-Za-z0-9_\-]+", pid):
                    p["error"] = f'phone "{label}" needs its GeeLark profile id in phone_id.'
                p["device"] = "cloud:" + pid
            out[label] = p
        return out

    def read_playbooks(self):
        out, current = {}, ""
        for r in self.s.rows("playbooks"):
            if not blank(r["playbook"]):
                current = str(r["playbook"]).strip()
            task = str(r["task"] or "").strip()
            if not current or not task:
                continue
            steps = out.setdefault(current, [])
            steps.append({"task": task, "value": r["value"], "duration": r["duration_s"], "n": len(steps) + 1, "row": r["id"]})
        return out

    def enqueue_now(self, body):
        settings = self.settings_map()
        today = self.today(settings)
        if body.get("dry_run"):
            return {"ok": True, "dry_run": True, "result": self.enqueue(batch=today, dry_run=True)}
        if truthy(settings.get("paused")):
            return {"ok": False, "error": "paused"}
        batch = today + "-manual-" + self.local_now(settings).strftime("%H%M") if body.get("force") else today
        return {"ok": True, "result": self.enqueue(batch=batch, scheduled=not body.get("force"))}

    @_serialised
    def enqueue(self, batch, rows=None, row_label="Routine row", dry_run=False, hold_others=False, scheduled=False):
        """Copy the Routine (or the given rows) into the task queue. Never starts a phone itself; the runner does that."""
        phones = self.read_phones()
        playbooks = self.read_playbooks()
        library = {str(r["name"]).strip(): r for r in self.s.rows("library") if str(r["name"] or "").strip()}
        video_plan = None if rows is not None else self.plan_videos()
        if rows is None:
            if truthy(self.settings_map().get("randomize_plan")):
                base_rows = self.plan_feed(batch=batch)["rows"]
            else:
                base_rows = [dict(r, _row=i, _video=False) for i, r in enumerate(self.s.rows("routine"), 1)]
            routine = base_rows + video_plan["rows"]
        else:
            routine = rows
        plan, problems, counts = [], [], {}
        groups = {}
        for label, p in phones.items():
            if p["group"]:
                groups.setdefault(p["group"], []).append(label)

        def add_task(phone_name, phone, task_name, value, duration, where, account):
            lib = library.get(task_name)
            if not lib:
                problems.append(f'{where}: task "{task_name}" is not in the Library tab (or, for a Routine row, the Playbooks tab).')
                return
            action = str(lib["action"] or "").strip()
            if action not in self.allowed:
                problems.append(f'{where}: library action "{action}" is not supported.')
                return
            try:
                params = fill_template(lib["params_template"], value, duration)
                parsed = json.loads(params)
                if not isinstance(parsed, dict):
                    raise ValueError("params must be a JSON object")
            except ValueError as e:
                problems.append(f"{where} ({task_name}): {e}")
                return
            try:
                resolved_account = self.resolve_account_for_phone(phone_name, account)
            except ValueError as e:
                problems.append(f"{where}: {e}")
                return
            if not blank(resolved_account):
                parsed["account"] = str(resolved_account).strip()
                params = json.dumps(parsed)
            counts[phone_name] = counts.get(phone_name, 0) + 1
            plan.append({"task_id": f"{batch}-{slug(phone_name)}-{counts[phone_name]:02d}", "device": phone["device"],
                         "action": action, "params": params, "status": "pending", "batch": batch, "phone": phone_name,
                         "task": task_name, "value": "" if blank(value) else str(value),
                         "account": "" if blank(resolved_account) else str(resolved_account).strip()})

        def add_row(r, phone_name, where, task_name):
            phone = phones[phone_name]
            if not phone["enabled"]:
                if rows is not None:
                    problems.append(f'{where}: phone "{phone_name}" is switched off in the Phones tab.')
                return
            if phone["error"]:
                problems.append(f"{where}: {phone['error']}")
                return
            if task_name not in library and task_name in playbooks:
                for st in playbooks[task_name]:
                    add_task(phone_name, phone, st["task"], r.get("value") if blank(st["value"]) else st["value"],
                             r.get("duration_s") if blank(st["duration"]) else st["duration"],
                             f'{where} > playbook "{task_name}" step {st["n"]}', r.get("account"))
                return
            add_task(phone_name, phone, task_name, r.get("value"), r.get("duration_s"), where, r.get("account"))

        for r in routine:
            target = str(r.get("phone") or "").strip()
            task_name = str(r.get("task") or "").strip()
            if not target and not task_name:
                continue
            if not truthy(r.get("enabled")):
                continue
            where = f'{"Videos row" if r.get("_video") else row_label} {r.get("_row")}'
            labels = [target] if target in phones else groups.get(target)
            if not labels:
                problems.append(f'{where}: "{target}" is not a phone or a group in the Phones tab.')
                continue
            for phone_name in labels:
                add_row(r, phone_name, where, task_name)

        if dry_run:
            return {"batch": batch, "plan": plan, "problems": problems}

        with self.s.transaction():
            existing = {r["task_id"] for r in self.s.query("SELECT task_id FROM tasks")}
            self.expire_old(batch)
            if hold_others:
                self.hold_others(batch)
            fresh = [p for p in plan if p["task_id"] not in existing]
            now = self.now_iso()
            for p in fresh:
                self.s.run("INSERT INTO tasks(task_id,device,action,params,status,attempts,batch,phone,task,value,account,created_at) "
                           "VALUES(?,?,?,?,?,0,?,?,?,?,?,?)", (p["task_id"], p["device"], p["action"], p["params"], "pending",
                                                              batch, p["phone"], p["task"], p["value"], p["account"], now))
            for msg in problems:
                self.s.run("INSERT INTO reports(timestamp,device,action,status,message) VALUES(?,?,?,?,?)",
                           (now, "", "routine", "error", clip(msg)))
            if video_plan:
                self.apply_video_marks(video_plan, batch, problems)
            self.s.kv_set("LAST_BATCH", batch)
            self.s.kv_set("LAST_BATCH_AT", now)
            if scheduled:
                self.s.kv_set("LAST_SCHEDULED_DATE", batch[:10])
            self.trim()
            note = f"Queued {len(fresh)} task(s) for {batch}" + (f"; {len(problems)} routine problem(s), see error rows." if problems else ".")
            self.s.run("INSERT INTO reports(timestamp,device,action,status,message) VALUES(?,?,?,?,?)", (now, "", "schedule", "info", note))
        return {"batch": batch, "enqueued": len(fresh), "problems": problems}

    def expire_old(self, batch):
        day = str(batch)[:10]
        for r in self.s.query("SELECT seq, batch FROM tasks WHERE status IN ('pending','running')"):
            b = str(r["batch"] or "")
            if not b or b[:10] >= day:
                continue
            self.s.run("UPDATE tasks SET status='expired', result='not run before the next daily batch' WHERE seq=?", (r["seq"],))

    def hold_others(self, batch):
        self.s.run("UPDATE tasks SET status='expired', result='held back: a manual batch was queued to run on its own' "
                   "WHERE status='pending' AND COALESCE(batch,'') != ?", (batch,))

    def trim(self):
        settings = self.settings_map()
        try:
            keep = max(1, int(float(settings.get("keep_days") or 14)))
        except ValueError:
            keep = 14
        now = self.clock()
        cutoff = iso(now - timedelta(days=keep))
        self.s.run("DELETE FROM tasks WHERE status IN ('success','failed','skipped','error') AND finished_at != '' "
                   "AND finished_at IS NOT NULL AND finished_at < ?", (cutoff,))
        self.s.run("DELETE FROM tasks WHERE status='expired' AND batch != '' AND substr(batch,1,10) < ?", (cutoff[:10],))
        rep_cut = iso(now - timedelta(days=REPORT_KEEP_DAYS))
        self.s.run("DELETE FROM reports WHERE timestamp < ?", (rep_cut,))
        self.s.run("DELETE FROM phone_report WHERE timestamp < ?", (rep_cut,))
        self.s.run("DELETE FROM costs WHERE timestamp < ?", (iso(now - timedelta(days=400)),))

    # ---------------------------------------------------------------------------------------------------------------
    # manual rows
    # ---------------------------------------------------------------------------------------------------------------
    @_serialised
    def queue_manual(self, dry_run=False, hold_others=False):
        settings = self.settings_map()
        if truthy(settings.get("paused")) and not dry_run:
            return {"ok": False, "error": "paused"}
        rows = []
        for i, r in enumerate(self.s.rows("manual"), 1):
            if not r["queue"] or (blank(r["phone"]) and blank(r["task"])):
                continue
            rows.append({"_row": i, "_id": r["id"], "enabled": True, "phone": r["phone"], "task": r["task"], "value": r["value"],
                         "duration_s": r["duration_s"], "account": r["account"]})
        if not rows:
            return {"ok": False, "error": "no_rows_ticked"}
        local = self.local_now(settings)
        batch = local.strftime("%Y-%m-%d") + "-manual-" + local.strftime("%H%M%S")
        res = self.enqueue(batch=batch, dry_run=dry_run, rows=rows, row_label="Manual row", hold_others=hold_others)
        if dry_run:
            return {"ok": True, "dry_run": True, "rows": len(rows), "result": res}
        bad = {}
        for msg in res["problems"]:
            m = re.match(r"^Manual row (\d+)[^:]*: (.*)$", msg)
            if m:
                bad.setdefault(int(m.group(1)), m.group(2))
        stamp = local.strftime("%Y-%m-%d %H:%M")
        for r in rows:
            if r["_row"] in bad:
                self.s.update_row("manual", r["_id"], {"status": "problem: " + clip(bad[r["_row"]], 400)})   # stays ticked
            else:
                self.s.update_row("manual", r["_id"], {"queue": False, "status": "queued", "batch": batch, "queued_at": stamp})
        return {"ok": True, "result": res}

    @_serialised
    def queue_readiness(self, labels, fix_keyboard=False):
        """Queue the 'Check phone is ready' task for the given phone labels, running only these."""
        task = "Check phone is ready (fix keyboard)" if fix_keyboard else "Check phone is ready"
        settings = self.settings_map()
        if truthy(settings.get("paused")):
            return {"ok": False, "error": "paused"}
        local = self.local_now(settings)
        batch = local.strftime("%Y-%m-%d") + "-check-" + local.strftime("%H%M%S")
        rows = [{"_row": i, "enabled": True, "phone": lab, "task": task, "value": "", "duration_s": "", "account": ""}
                for i, lab in enumerate(labels, 1)]
        res = self.enqueue(batch=batch, rows=rows, row_label="Readiness check", hold_others=True)
        return {"ok": True, "result": res}

    # ---------------------------------------------------------------------------------------------------------------
    # videos: draft, plan, queue
    # ---------------------------------------------------------------------------------------------------------------
    def comment_history(self, label, vid, except_id):
        recent, others = [], []
        for r in self.s.rows("videos"):
            if r["id"] == except_id or blank(r["comment"]):
                continue
            if str(r["status"] or "").lower() not in ("review_ready", "approved", "queued"):
                continue
            if str(r["phone"]).strip() == label:
                recent.append(str(r["comment"]))
            if vid and D.video_id(r["video_link"]) == vid:
                others.append(str(r["comment"]))
        for t in self.s.query("SELECT phone, task, value FROM tasks ORDER BY seq"):
            if not D.wants_comment(D.task_video_kind(str(t["task"] or "").strip())):
                continue
            c = D.task_comment(t["value"])
            if not c:
                continue
            if str(t["phone"]).strip() == label:
                recent.append(c)
            if vid and D.video_id(t["value"]) == vid:
                others.append(c)
        return {"recent": recent[-5:], "others": others[-8:]}

    def is_duplicate_comment(self, comment, except_id):
        for r in self.s.rows("videos"):
            if r["id"] != except_id and str(r["status"] or "").lower() in ("review_ready", "approved", "queued") \
                    and D.same_comment(r["comment"], comment):
                return True
        for t in self.s.query("SELECT task, value, status FROM tasks"):
            if D.wants_comment(D.task_video_kind(str(t["task"] or "").strip())) and \
                    str(t["status"] or "").lower() in ("", "pending", "running", "success") and \
                    D.same_comment(D.task_comment(t["value"]), comment):
                return True
        return False

    def draft_videos(self, limit=MAX_DRAFTS_PER_RUN):
        out = {"drafted": 0, "approved": 0, "skipped": 0, "errors": 0, "waiting_for_key": 0, "retry_later": 0}
        if not self.draft_lock.acquire(blocking=False):
            out["busy"] = True                                    # another draft run is working; the UI says so instead of "0"
            return out
        try:
            return self._draft_videos(limit, out)
        finally:
            self.draft_lock.release()

    def _draft_videos(self, limit, out):
        settings = self.settings_map()
        review = not (str(settings.get("comment_review", "TRUE")).strip().lower() in ("false", "no", "off", "0"))
        try:
            min_conf = float(settings.get("comment_min_confidence"))
            if not 0 <= min_conf <= 1:
                min_conf = 0.6
        except (TypeError, ValueError):
            min_conf = 0.6
        maximum = D.comment_max(settings)
        phones = self.read_phones()
        key = str(self.env.get("GEMINI_API_KEY", "")).strip()
        yt_key = str(self.env.get("YOUTUBE_API_KEY", "")).strip()
        started = time.monotonic()
        stamp = self.now_iso
        for r in self.s.rows("videos"):
            if not r["enabled"] or blank(r["video_link"]) or not blank(r["status"]):
                continue
            rid = r["id"]

            def upd(**kw):
                self.s.update_row("videos", rid, kw)

            def fail(note):
                upd(status="error", note=note)
                out["errors"] += 1

            vid, kind, label = D.video_id(r["video_link"]), D.video_kind(r["action"]), str(r["phone"] or "").strip()
            if not vid:
                fail("no YouTube link in video_link")
                continue
            if not kind:
                fail("action must be like, comment or like+comment")
                continue
            if not label:
                fail("pick a phone")
                continue
            if not D.wants_comment(kind):
                upd(status="approved", note="like only: nothing to draft")
                out["approved"] += 1
                continue
            if label not in phones:
                fail("a comment needs ONE phone (each account gets its own text), not a group or an unknown name")
                continue
            if not blank(r["comment"]):                           # your own text: only checked, never replaced
                own = D.sanitize_comment(r["comment"], maximum)
                if not own:
                    fail(f"your comment must be {D.COMMENT_MIN_CHARS}-{maximum} plain characters (no emojis, links, @ or #)")
                    continue
                upd(comment=own, status="approved", note="your own comment")
                out["approved"] += 1
                continue
            if out["drafted"] + out["retry_later"] >= limit or time.monotonic() - started > 270:
                continue
            if not key:
                need = "Set GEMINI_API_KEY on the server; drafting starts by itself."
                if str(r["note"]) != need:
                    upd(note=need)
                out["waiting_for_key"] += 1
                break
            m = re.match(r"^retry (\d+)/", str(r["note"] or ""))
            prior = int(m.group(1)) if m else 0
            last = parse_iso(r["drafted_at"])
            if prior > 0 and last and self.clock() - last < timedelta(minutes=prior * 10):
                continue                                          # back off 10, 20, 30... minutes after a failed try
            snapshot = (r["video_link"], r["phone"], r["action"])
            hist = self.comment_history(label, vid, rid)
            real = D.youtube_comments(self.http, vid, yt_key)
            res = D.gemini_draft(self.http, self.sleep, "https://www.youtube.com/watch?v=" + vid,
                                 {"recent": hist["recent"], "others": hist["others"], "real": real, "shapes": D.pick_shapes()},
                                 settings, key)
            now_row = next((x for x in self.s.rows("videos") if x["id"] == rid), None)
            if now_row is None or not blank(now_row["status"]) or not blank(now_row["comment"]) or \
                    (now_row["video_link"], now_row["phone"], now_row["action"]) != snapshot:
                continue                                          # the row was edited, cleared or deleted meanwhile: drop this draft
            if not res["ok"]:
                if res["error"] == "quota_day":
                    fail("Gemini's daily quota is used up for this API key (the free tier allows only about 20 requests a day per "
                         "model). It resets every day. To keep going now: turn on billing for the key in Google AI Studio, or "
                         "choose another model in Settings (gemini_model). Then clear this row's status and note.")
                    self._event("error", f"Videos row {rid}: Gemini daily quota used up. {res.get('detail', '')}", "draft")
                    break
                tries = prior + 1
                allowed = DRAFT_TRIES_BUSY if res["error"] in ("http_503", "http_429") else DRAFT_TRIES
                if res.get("retry") and tries < allowed:
                    upd(note=f"retry {tries}/{allowed}: {res['error']} {res.get('detail', '')}".strip(), drafted_at=stamp())
                    out["retry_later"] += 1
                    if res["error"] == "http_429":
                        break
                    continue
                fail(f"Gemini failed ({res['error']}): {res.get('detail', '')}")
                self._event("error", f"Videos row {rid}: {res['error']} {res.get('detail', '')}", "draft")
                continue
            why, picked, rejected = "", [], {}
            if not res["safe"] or not (res["confidence"] >= min_conf):
                why = "Gemini would not comment (not sure it understood the video, or not suitable)" + \
                      (": " + res["summary"] if res["summary"] else "")
            elif blank(res["evidence"]):
                why = "Gemini named no moment of the video to base the comment on, so the draft was not trusted"
            else:
                for c in res["candidates"]:
                    problem = D.draft_problem(c, maximum)
                    text = "" if problem else D.sanitize_comment(c, maximum)
                    if not problem and (self.is_duplicate_comment(text, rid) or any(D.same_comment(p, text) for p in picked)
                                        or any(D.same_comment(p, text) for p in real)):
                        problem = "repeats an existing comment"
                    if problem:
                        rejected[problem] = rejected.get(problem, 0) + 1
                    else:
                        picked.append(text)
                if not picked:
                    why = f"all {len(res['candidates'])} drafts were rejected (" + \
                          ", ".join(f"{n}x {k}" for k, n in rejected.items()) + ")"
            if why:
                upd(status="skipped", summary=res["summary"], evidence=res["evidence"], note=clip(why, 400), drafted_at=stamp())
                out["skipped"] += 1
                out["drafted"] += 1
                continue
            upd(comment=picked[0], alternatives=clip(" || ".join(picked[1:]), 800), summary=res["summary"], evidence=res["evidence"],
                drafted_at=stamp(), status="review_ready" if review else "approved",
                note=("Check the evidence against the video, edit the comment if you like (other options are in alternatives), "
                      "then set status to approved.") if review else "auto-approved (comment_review is off)")
            out["drafted"] += 1
            if not review:
                out["approved"] += 1
        return out

    def update_video(self, row_id, values):
        """Save a change to a Videos row. Changing the link, phone or action of a row that already has a draft (or an error, a skip
        or a hold) clears that result, so a comment written for video A can never be queued under video B."""
        cur = next((r for r in self.s.rows("videos") if r["id"] == row_id), None)
        values = dict(values)
        if cur and str(cur["status"] or "").lower() in ("review_ready", "approved", "skipped", "error", "held"):
            changed = any(k in values and str(values[k]).strip() != str(cur[k] or "").strip() for k in ("video_link", "phone", "action"))
            if changed:
                own = str(cur["note"] or "") == "your own comment"
                values.update({"status": "", "summary": "", "evidence": "", "alternatives": "", "drafted_at": "", "note": ""})
                if not own and "comment" not in values:
                    values["comment"] = ""                        # a drafted comment goes; a comment you typed stays
        self.s.update_row("videos", row_id, values)

    def plan_videos(self):
        """Approved (or limit-held) Videos rows -> rows the queue builder understands, applying the per-phone rules."""
        plan = {"rows": [], "marks": []}
        settings = self.settings_map()
        today = self.today(settings)
        max_likes, max_comments = D.limit_of(settings.get("max_likes_per_day")), D.limit_of(settings.get("max_comments_per_day"))
        maximum = D.comment_max(settings)
        phones = self.read_phones()
        groups = {}
        for label, p in phones.items():
            if p["group"]:
                groups.setdefault(p["group"], []).append(label)
        engaged, likes_today, comments_today, used = {}, {}, {}, []
        for r in self.s.query("SELECT phone, task, value, status, batch FROM tasks ORDER BY seq"):
            kind = D.task_video_kind(str(r["task"] or "").strip())
            st = str(r["status"] or "").strip().lower()
            if not kind or st not in ("", "pending", "running", "success"):
                continue
            label, vid = str(r["phone"] or "").strip(), D.video_id(r["value"])
            if vid:
                engaged[f"{label}|{vid}"] = True
            if D.wants_comment(kind) and D.task_comment(r["value"]):
                used.append(D.task_comment(r["value"]))
            if str(r["batch"] or "")[:10] == today:
                if D.wants_like(kind):
                    likes_today[label] = likes_today.get(label, 0) + 1
                if D.wants_comment(kind):
                    comments_today[label] = comments_today.get(label, 0) + 1
        videos = self.s.rows("videos")
        for r in videos:
            if str(r["status"] or "").lower() != "queued":
                continue
            if str(r["phone"] or "").strip() in phones:
                engaged[f"{str(r['phone']).strip()}|{D.video_id(r['video_link'])}"] = True
            if not blank(r["comment"]):
                used.append(str(r["comment"]))
        is_used = lambda c: any(D.same_comment(u, c) for u in used)
        for i, r in enumerate(videos, 1):
            st = str(r["status"] or "").strip().lower()
            if not r["enabled"] or st not in ("approved", "held"):
                continue

            def mark(status, note, r=r, i=i):
                plan["marks"].append({"id": r["id"], "row": i, "status": status, "note": note})

            vid, kind, name = D.video_id(r["video_link"]), D.video_kind(r["action"]), str(r["phone"] or "").strip()
            if not vid or not kind:
                mark("error", "needs a YouTube link and an action of like, comment or like+comment")
                continue
            labels = [name] if name in phones else groups.get(name)
            if not labels:
                mark("error", f'"{name}" is not a phone or a group in the Phones tab')
                continue
            comment = ""
            if D.wants_comment(kind):
                if name not in phones:
                    mark("error", "a comment needs ONE phone, not a group")
                    continue
                comment = D.sanitize_comment(r["comment"], maximum)
                if not comment:
                    mark("error", "the comment is missing or not usable plain text")
                    continue
            ok, held = [], []
            for label in labels:
                p = phones[label]
                if not p["enabled"] or p["error"]:
                    held.append(f"{label}: phone off")
                    continue
                if engaged.get(f"{label}|{vid}"):
                    held.append(f"{label}: already did this video")
                    continue
                if D.wants_like(kind) and max_likes is not None and likes_today.get(label, 0) >= max_likes:
                    held.append(f"{label}: daily like limit")
                    continue
                if D.wants_comment(kind) and max_comments is not None and comments_today.get(label, 0) >= max_comments:
                    held.append(f"{label}: daily comment limit")
                    continue
                if D.wants_comment(kind) and is_used(comment):
                    held.append(f"{label}: this comment text was already used")
                    continue
                ok.append(label)
                if D.wants_comment(kind):
                    used.append(comment)
                engaged[f"{label}|{vid}"] = True
                if D.wants_like(kind):
                    likes_today[label] = likes_today.get(label, 0) + 1
                if D.wants_comment(kind):
                    comments_today[label] = comments_today.get(label, 0) + 1
            if not ok:
                mark("held", clip("; ".join(held) or "nothing to queue", 400))
                continue
            for label in ok:
                plan["rows"].append({"_row": i, "_video": True, "enabled": True, "phone": label, "task": D.VIDEO_TASKS[kind],
                                     "duration_s": "", "value": str(r["video_link"]).strip() + (" | " + comment if comment else ""),
                                     "account": r["account"]})
            mark("queued", f"{len(ok)} phone(s) queued" + (f"; held: {'; '.join(held)}" if held else ""))
        return plan

    def apply_video_marks(self, plan, batch, problems):
        if not plan or not plan["marks"]:
            return
        bad = {}
        for msg in problems or []:
            m = re.match(r"^Videos row (\d+)[^:]*: (.*)$", str(msg))
            if m:
                bad.setdefault(int(m.group(1)), m.group(2))
        for mk in plan["marks"]:
            if mk["row"] in bad:
                self.s.update_row("videos", mk["id"], {"status": "error", "note": clip(bad[mk["row"]], 400)})
            else:
                vals = {"status": mk["status"], "note": mk["note"]}
                if mk["status"] == "queued":
                    vals["batch"] = batch
                self.s.update_row("videos", mk["id"], vals)

    @_serialised
    def queue_videos(self, dry_run=False, hold_others=False):
        settings = self.settings_map()
        if truthy(settings.get("paused")) and not dry_run:
            return {"ok": False, "error": "paused"}
        plan = self.plan_videos()
        if dry_run:
            return {"ok": True, "dry_run": True, "rows": len(plan["rows"]), "marks": plan["marks"]}
        if not plan["rows"]:
            self.apply_video_marks(plan, "", [])
            return {"ok": False, "error": "nothing_approved", "marks": plan["marks"]}
        local = self.local_now(settings)
        batch = local.strftime("%Y-%m-%d") + "-videos-" + local.strftime("%H%M%S")
        res = self.enqueue(batch=batch, rows=plan["rows"], row_label="Videos row", hold_others=hold_others)
        self.apply_video_marks(plan, batch, res["problems"])
        return {"ok": True, "result": res, "marks": plan["marks"]}

    # ---------------------------------------------------------------------------------------------------------------
    # start the cloud routine
    # ---------------------------------------------------------------------------------------------------------------
    def fire_check(self):
        url, token = str(self.env.get("RUN_URL", "")).strip(), str(self.env.get("RUN_TOKEN", "")).strip()
        if not url or not token:
            return {"ok": False, "error": "not_configured"}
        if not FIRE_URL_RE.match(url):
            return {"ok": False, "error": "bad_url"}
        last = float(self.s.kv_get("LAST_FIRE_MS", "0") or 0)
        wait = FIRE_COOLDOWN_MIN - (self.clock().timestamp() * 1000 - last) / 60000
        if last and wait > 0:
            return {"ok": False, "error": "cooldown", "wait_min": int(wait) + 1, "session_url": self.s.kv_get("LAST_FIRE_URL")}
        return None

    def fire_routine(self):
        bad = self.fire_check()
        if bad:
            return bad
        url, token = str(self.env["RUN_URL"]).strip(), str(self.env["RUN_TOKEN"]).strip()
        try:
            code, text = self.http("POST", url, {"Content-Type": "application/json", "Authorization": "Bearer " + token,
                                                 "anthropic-version": "2023-06-01",
                                                 "anthropic-beta": "experimental-cc-routine-2026-04-01"}, "{}", 30)
        except Exception as e:                                    # noqa: BLE001
            return {"ok": False, "error": "request_failed", "detail": clip(D.scrub(e, token))}
        try:
            body = json.loads(text)
        except ValueError:
            body = {}
        if code == 200 and body.get("claude_code_session_url"):
            self.s.kv_set("LAST_FIRE_MS", int(self.clock().timestamp() * 1000))
            self.s.kv_set("LAST_FIRE_URL", body["claude_code_session_url"])
            self._event("info", "Cloud routine started from the dashboard: " + body["claude_code_session_url"], "run-now")
            return {"ok": True, "session_url": body["claude_code_session_url"]}
        detail = clip(D.scrub(((body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else ""), token))
        return {"ok": False, "error": f"http_{code}", "detail": detail}

    def queue_and_run(self, what="manual"):
        """Queue the ticked Manual rows (or the approved Videos rows) as 'run only these', then start the routine."""
        bad = self.fire_check()
        if bad:
            return {"ok": False, "stage": "fire", "fire": bad}
        q = self.queue_manual(hold_others=True) if what == "manual" else self.queue_videos(hold_others=True)
        if not q.get("ok"):
            return {"ok": False, "stage": "queue", "error": q.get("error")}
        if not q["result"].get("enqueued"):
            return {"ok": False, "stage": "queue", "error": "nothing_queued", "problems": q["result"].get("problems")}
        f = self.fire_routine()
        return {"ok": f["ok"], "stage": "started" if f["ok"] else "fire", "queued": q["result"]["enqueued"],
                "batch": q["result"]["batch"], "problems": q["result"].get("problems"), "fire": f}

    def _event(self, level, message, action="event"):
        self.s.run("INSERT INTO reports(timestamp,device,action,status,message) VALUES(?,?,?,?,?)",
                   (self.now_iso(), "", action, level, clip(message)))

    # ---------------------------------------------------------------------------------------------------------------
    # the daily schedule (the Apps Script's 5-minute trigger)
    # ---------------------------------------------------------------------------------------------------------------
    def tick(self):
        info = {"queued": None, "drafted": None}
        settings = self.settings_map()
        if truthy(settings.get("enabled", "TRUE")) and not truthy(settings.get("paused")):
            run_at = normalize_hhmm(settings.get("run_time", "09:00"))
            if run_at:
                local = self.local_now(settings)
                today = local.strftime("%Y-%m-%d")
                late = local.hour * 60 + local.minute - minutes_of(run_at)
                if self.s.kv_get("LAST_SCHEDULED_DATE") != today and late >= 0:
                    if late <= CATCH_UP_MINUTES:
                        info["queued"] = self.enqueue(batch=today, scheduled=True)
                    else:
                        self.s.kv_set("LAST_SCHEDULED_DATE", today)
                        self._event("warning", f"Missed the {run_at} start on {today} (the server was not running); skipped.", "schedule")
        if not truthy(settings.get("paused")):
            info["drafted"] = self.draft_videos()
            info["weekly_qa"] = self.maybe_rotate_weekly_qa(settings)
            if self._geelark_cred() and any(not blank(r.get("task_id")) and str(r.get("status") or "") in ("Waiting", "In progress")
                                            for r in self.s.rows("warmup")):
                info["warmup"] = self.warmup_refresh()
        return info

    # ---------------------------------------------------------------------------------------------------------------
    # what the dashboard shows
    # ---------------------------------------------------------------------------------------------------------------
    def next_run_text(self, settings):
        if truthy(settings.get("paused")):
            return "paused"
        if not truthy(settings.get("enabled", "TRUE")):
            return "off"
        run_at = normalize_hhmm(settings.get("run_time", "09:00"))
        if not run_at:
            return "run_time is not a time"
        local = self.local_now(settings)
        if self.s.kv_get("LAST_SCHEDULED_DATE") == local.strftime("%Y-%m-%d") or \
                local.hour * 60 + local.minute > minutes_of(run_at) + CATCH_UP_MINUTES:
            return f"tomorrow at {run_at}"
        return f"today at {run_at}"

    def overview(self):
        settings = self.settings_map()
        batch = self.s.kv_get("LAST_BATCH") or "(none yet)"
        today = self.today(settings)
        counts = {r["status"] or "pending": r["n"] for r in
                  self.s.query("SELECT status, COUNT(*) AS n FROM tasks WHERE batch=? GROUP BY status", (batch,))}
        total = sum(counts.values())
        done = counts.get("success", 0)
        failed = counts.get("failed", 0) + counts.get("error", 0)
        skipped = counts.get("skipped", 0) + counts.get("expired", 0)
        unfinished = counts.get("pending", 0) + counts.get("running", 0)
        phones_out = []
        for lab in [r["phone"] for r in self.s.query("SELECT phone FROM tasks WHERE batch=? GROUP BY phone ORDER BY MIN(seq)", (batch,))]:
            rows = self.s.query("SELECT * FROM tasks WHERE batch=? AND phone=? ORDER BY seq", (batch, lab))
            ok = sum(1 for r in rows if r["status"] == "success")
            bad = sum(1 for r in rows if r["status"] in ("failed", "error"))
            finished = [r for r in rows if r["finished_at"]]
            last = finished[-1] if finished else None
            cur_run = next((r for r in rows if r["status"] == "running"), None)
            next_wait = next((r for r in rows if r["status"] in ("pending", "")), None)
            first_problem = next((f'{r["task"]}: {r["result"]}' for r in rows if r["status"] in ("failed", "error")), "")
            ph = self.s.one("SELECT * FROM phones WHERE label=?", (lab,)) or {}
            pid = str(ph.get("phone_id") or "")
            cost_today = self.s.one("SELECT COALESCE(SUM(minutes),0) AS m, COALESCE(SUM(cost),0) AS c FROM costs WHERE device=? AND date=?",
                                    ("cloud:" + pid, today)) or {"m": 0, "c": 0}
            last_res = cur_run["status"] if cur_run else (last["status"] if last else "waiting")
            last_tsk = cur_run["task"] if cur_run else (last["task"] if last else (next_wait["task"] if next_wait else "waiting"))
            phones_out.append({"phone": lab, "group": ph.get("group") or "", "persona": self.active_persona_display(lab) or (rows[-1].get("account") or ""),
                               "tasks": len(rows), "ok": ok, "failed": bad,
                               "other": len(rows) - ok - bad, "last_result": last_res,
                               "last_task": last_tsk, "first_problem": first_problem,
                               "billed_min": round(cost_today["m"], 1), "cost_today": round(cost_today["c"], 3)})
        billed = self.s.one("SELECT COALESCE(SUM(minutes),0) AS m FROM costs WHERE date=?", (today,))["m"]
        last_run = self.s.one("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
        alerts = []
        if truthy(settings.get("paused")):
            alerts.append({"level": "bad", "text": "Everything is paused. Nothing will start or be queued until you turn the pause off."})
        if not self.env.get("GEMINI_API_KEY") and any(r["status"] in ("", None) and r["enabled"] and not blank(r["video_link"])
                                                      for r in self.s.rows("videos")):
            alerts.append({"level": "warn", "text": "Videos are waiting for comments but GEMINI_API_KEY is not set on the server."})
        if not (self.env.get("RUN_URL") and self.env.get("RUN_TOKEN")):
            alerts.append({"level": "info", "text": "The 'Run now' button needs RUN_URL and RUN_TOKEN set on the server."})
        if truthy(settings.get("randomize_plan")) and not any(r["enabled"] and not blank(r["video_link"]) for r in self.s.rows("feed")):
            alerts.append({"level": "info", "text": "Randomised Feed plan is on in Settings, while Feed has no video links yet (sessions will browse Shorts only until links are added to Feed)."})
        not_ready = [r["label"] for r in self.s.rows("phones") if r["enabled"] and r["label"] and not r["engage_ready"]]
        return {
            "status": "Paused" if truthy(settings.get("paused")) else ("Active" if truthy(settings.get("enabled", "TRUE")) else "Off"),
            "next_run": self.next_run_text(settings), "batch": batch, "updated": self.now_iso(),
            "timezone": str(self.tz(settings)),
            "tiles": {"tasks": total, "done": done, "failed": failed, "skipped": skipped, "unfinished": unfinished,
                      "phones": len(phones_out), "need_attention": sum(1 for p in phones_out if p["first_problem"]),
                      "billed_minutes_today": round(billed, 1)},
            "phones": phones_out, "last_run": last_run, "alerts": alerts,
            "phones_not_ready": not_ready,
            "counts": {
                "phones": len(self.s.rows("phones")),
                "videos_waiting": sum(1 for r in self.s.rows("videos") if r["status"] in ("review_ready",)),
                "handoff_open": sum(1 for r in self.s.rows("handoff") if not r["done"] and not (blank(r["phone"]) and blank(r["what_to_do"]))),
                "personas_created": sum(1 for r in self.s.rows("personas") if r["created"]),
                "trials_expiring": self.trials_expiring_soon_count(),
            },
        }

    def list_log(self, table, limit=200, offset=0, q="", status=""):
        if table not in ("tasks", "reports", "runs", "costs", "phone_report"):
            raise ValueError("unknown table")
        order = {
            "tasks": "COALESCE(NULLIF(created_at,''), NULLIF(finished_at,''), substr(COALESCE(batch,''),1,10)) DESC, seq DESC",
            "reports": "COALESCE(timestamp,'') DESC, id DESC",
            "runs": "COALESCE(started,'') DESC, id DESC",
            "costs": "COALESCE(date,'') DESC, COALESCE(timestamp,'') DESC, id DESC",
            "phone_report": "COALESCE(date,'') DESC, COALESCE(timestamp,'') DESC, id DESC",
        }[table]
        where, args = [], []
        if status and table in ("tasks", "reports", "costs"):
            where.append("status=?")
            args.append(status)
        if q:
            cols = {"tasks": ["task_id", "phone", "task", "value", "result", "batch", "account"],
                    "reports": ["message", "phone", "task", "task_id", "run_id", "device"], "runs": ["run_id", "notes", "workers"],
                    "costs": ["run_id", "device", "note"], "phone_report": ["phone", "problems", "run_id"]}[table]
            where.append("(" + " OR ".join(f"{c} LIKE ?" for c in cols) + ")")
            args += [f"%{q}%"] * len(cols)
        w = (" WHERE " + " AND ".join(where)) if where else ""
        total = self.s.one(f"SELECT COUNT(*) AS n FROM {table}{w}", args)["n"]
        rows = self.s.query(f"SELECT * FROM {table}{w} ORDER BY {order} LIMIT ? OFFSET ?", args + [int(limit), int(offset)])
        return {"total": total, "rows": rows}


def _as_text(v):
    if v is None:
        return ""
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
