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
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import timedelta

from . import drafting as D
from .agent import AgentMixin
from .doctor import DoctorMixin
from .features import PERSONA_SLOTS, FeaturesMixin
from .store import EDITABLE
from .timeutil import iso, minutes_of, normalize_hhmm, now_utc, parse_iso, tzinfo_for
from .ux import UxMixin

ALLOWED_ACTIONS_FALLBACK = [
    "open-app", "force-stop", "deep-link", "key", "tap", "swipe", "type", "sleep", "screenshot", "click-text", "wait-text",
    "assert-text", "check-device", "description-link", "webhook", "flow", "clear-ads", "tap-like", "send-comment", "pause-video",
    "play-video", "seek-video", "ready-check", "select-account", "dismiss-popup", "wait-stable", "trial-signup"]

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


class Engine(FeaturesMixin, DoctorMixin, AgentMixin, UxMixin):
    def __init__(self, store, env=None, clock=None, http=None, sleep=None, tcp_probe=None):
        self.s = store
        self.env = env if env is not None else os.environ
        self.clock = clock or now_utc
        self.http = http or default_http
        self.sleep = sleep or time.sleep
        self.tcp_probe = tcp_probe
        self.draft_lock = threading.Lock()
        self.queue_lock = threading.RLock()                       # one queue operation at a time (a double click, a second tab, the tick)
        self._tick_lock = threading.Lock()
        self._runner_lock = threading.Lock()
        self._runner_proc = None
        self.local_exec_url = ""
        self.local_runner_secret = ""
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
        have = {r["key"]: r["value"] for r in self.s.settings_rows()}
        for r in seed["settings"]:
            if r["key"] not in have:
                self.s.set_setting(r["key"], r["value"], r["help"])
        if have.get("gemini_model") == "gemini-3.8-flash":
            self.s.set_setting("gemini_model", "gemini-2.5-flash")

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
                "doctor_check": lambda: self.run_health_doctor(auto_heal=bool(body.get("auto_heal"))),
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

    def active_leased_devices(self):
        rows = self.s.query("SELECT phone_id FROM phone_leases WHERE state IN ('handoff_open', 'claimed', 'stopping')")
        return {"cloud:" + str(r["phone_id"]).strip() for r in rows if str(r.get("phone_id") or "").strip()}

    def claim(self, body):
        worker = str(body.get("worker", ""))
        limit = max(1, min(int(body.get("limit") or 1), 20))
        exact = bool(body.get("exact"))
        now = self.clock()
        leased = self.active_leased_devices()
        if worker and worker in leased:
            return {"ok": True, "tasks": []}
        claimed = []
        with self.s.transaction():
            for row in self.s.query("SELECT * FROM tasks WHERE status IN ('', 'pending', 'running') ORDER BY seq"):
                if len(claimed) >= limit:
                    break
                if not self._waiting(row, now):
                    continue
                device = str(row["device"] or "").strip()
                if device and device in leased:
                    continue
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
        leased = self.active_leased_devices()
        seen, blank_count = {}, 0
        for row in self.s.query("SELECT * FROM tasks WHERE status IN ('', 'pending', 'running')"):
            if not self._waiting(row, now):
                continue
            device = str(row["device"] or "").strip()
            if device:
                if device not in leased:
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
        self.s.run("INSERT INTO reports(timestamp,run_id,task_id,device,action,status,attempts,duration_s,message,output,phone,task,created_by) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (self.now_iso(), body.get("run_id") or "", body.get("task_id") or "", body.get("device") or "",
                    body.get("task_action") or "", status, int(body.get("attempts") or 0), float(body.get("duration_s") or 0),
                    clip(body.get("message")), clip(_as_text(body.get("output"))), (row or {}).get("phone") or "",
                    (row or {}).get("task") or "", (row or {}).get("created_by") or ""))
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
        resp = {"ok": True}
        handoff_info = None
        if row and (row["task"] in ("Claim trial", "Signup & verify trial") or row["action"] == "trial-signup"):
            handoff_info = self.on_trial_report(row, status, body)
        elif status != "success":
            msg_low = str(body.get("message") or "").lower()
            raw_out = body.get("output")
            out_dict = raw_out if isinstance(raw_out, dict) else {}
            if not out_dict and isinstance(raw_out, str) and raw_out.strip().startswith("{"):
                try:
                    out_dict = json.loads(raw_out)
                except ValueError:
                    out_dict = {}
            if "human_verification_gate" in msg_low or out_dict.get("blocker") == "human_verification_gate" or out_dict.get("human_gate"):
                handoff_info = self._open_human_gate_handoff(row, body, trial_row=None)
        if isinstance(handoff_info, dict):
            resp.update(handoff_info)
        return resp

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

    def budget_snapshot(self, settings=None):
        settings = settings if settings is not None else self.settings_map()
        today = self.today(settings)
        billed = float((self.s.one("SELECT COALESCE(SUM(minutes),0) AS m FROM costs WHERE date=?", (today,)) or {"m": 0})["m"] or 0.0)
        leased = float((self.s.one(
            "SELECT COALESCE(SUM(reserved_min),0) AS m FROM phone_leases WHERE state IN ('handoff_open','claimed','stopping')"
        ) or {"m": 0})["m"] or 0.0)
        limit_min = D.limit_of(settings.get("daily_phone_minutes"))
        rem = round(max(0.0, limit_min - billed - leased), 1) if limit_min is not None else None
        return {
            "today": today,
            "timezone": str(self.tz(settings)),
            "used_min": round(billed, 1),
            "leased_min": round(leased, 1),
            "limit_min": round(limit_min, 1) if limit_min is not None else None,
            "remaining_min": rem,
        }

    def check_admission_budget(self, extra_min=0.5, settings=None):
        settings = settings if settings is not None else self.settings_map()
        snap = self.budget_snapshot(settings)
        lim = snap["limit_min"]
        if lim is None:
            return {"ok": True, "budget": snap}
        used = snap["used_min"] + snap["leased_min"]
        if lim <= 0 or used >= lim or (used + float(extra_min or 0.0) > lim):
            return {
                "ok": False,
                "error": "daily_budget_reached",
                "detail": (
                    f"Daily cloud phone-minute limit ({lim:g} min) reached for {snap['today']} "
                    f"({snap['used_min']:g} min used"
                    + (f", {snap['leased_min']:g} min held in Handoff" if snap["leased_min"] else "")
                    + "). Wait for the daily reset or ask an Admin to raise daily_phone_minutes."
                ),
                "budget": snap,
            }
        return {"ok": True, "budget": snap}

    def _engagement_channel_key(self, label, raw_account):
        try:
            acc = self.resolve_account_for_phone(label, raw_account) if not blank(raw_account) else ""
        except ValueError:
            acc = str(raw_account or "").strip()
        return f"{label}|{str(acc or '').strip().lower()}"

    def enqueue_now(self, body):
        settings = self.settings_map()
        today = self.today(settings)
        if body.get("dry_run"):
            return {"ok": True, "dry_run": True, "result": self.enqueue(batch=today, dry_run=True)}
        if truthy(settings.get("paused")):
            return {"ok": False, "error": "paused"}
        adm = self.check_admission_budget(extra_min=0.5, settings=settings)
        if not adm["ok"]:
            return adm
        batch = today + "-manual-" + self.local_now(settings).strftime("%H%M") if body.get("force") else today
        res = self.enqueue(batch=batch, scheduled=not body.get("force"))
        if res.get("enqueued") and self.runner_mode() == "integrated":
            self.wake_runner("enqueue_now")
        return {"ok": True, "result": res}

    @_serialised
    def enqueue(self, batch, rows=None, row_label="Routine row", dry_run=False, hold_others=False, scheduled=False,
                created_by="", trigger_source=""):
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

        def add_task(phone_name, phone, task_name, value, duration, where, account, extra_params=None):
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
            if isinstance(extra_params, dict) and extra_params:
                parsed.update(extra_params)
                params = json.dumps(parsed)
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
            add_task(phone_name, phone, task_name, r.get("value"), r.get("duration_s"), where, r.get("account"), r.get("_extra_params"))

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
                self.s.run("INSERT INTO tasks(task_id,device,action,params,status,attempts,batch,phone,task,value,account,created_at,created_by,trigger_source) "
                           "VALUES(?,?,?,?,?,0,?,?,?,?,?,?,?,?)", (p["task_id"], p["device"], p["action"], p["params"], "pending",
                                                                   batch, p["phone"], p["task"], p["value"], p["account"], now,
                                                                   str(created_by or ""), str(trigger_source or "")))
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
        self.s.run("DELETE FROM audit_log WHERE timestamp < ?", (rep_cut,))
        self.s.run("DELETE FROM costs WHERE timestamp < ?", (iso(now - timedelta(days=400)),))
        chat_cut = iso(now - timedelta(days=30))
        self.s.run("DELETE FROM chat_sessions WHERE updated_at != '' AND updated_at < ? AND status != 'running'", (chat_cut,))
        self.s.run("DELETE FROM chat_messages WHERE session_id NOT IN (SELECT id FROM chat_sessions)")
        if self.s.path != ":memory:":
            logs_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "logs"))
            cutoff_epoch = (now - timedelta(days=keep)).timestamp()
            shots_root = os.path.join(logs_root, "shots")
            if os.path.isdir(shots_root):
                try:
                    for entry in os.scandir(shots_root):
                        if entry.is_dir() and entry.stat().st_mtime < cutoff_epoch:
                            shutil.rmtree(entry.path, ignore_errors=True)
                except OSError:
                    pass
            if os.path.isdir(logs_root):
                try:
                    for entry in os.scandir(logs_root):
                        if entry.is_file() and entry.name.startswith("bulk-") and entry.name.endswith(".jsonl"):
                            if entry.stat().st_mtime < cutoff_epoch:
                                os.remove(entry.path)
                except OSError:
                    pass
                rlog = os.path.join(logs_root, "integrated-runner.log")
                try:
                    if os.path.isfile(rlog) and os.path.getsize(rlog) > 5 * 1024 * 1024:
                        os.replace(rlog, rlog + ".1")
                except OSError:
                    pass
            if hasattr(self.s, "maintenance"):
                self.s.maintenance()

    # ---------------------------------------------------------------------------------------------------------------
    # manual rows & 1-click quick tasks
    # ---------------------------------------------------------------------------------------------------------------
    @_serialised
    def queue_manual(self, dry_run=False, hold_others=False, actor=None):
        settings = self.settings_map()
        if truthy(settings.get("paused")) and not dry_run:
            return {"ok": False, "error": "paused"}
        if not dry_run:
            adm = self.check_admission_budget(extra_min=0.5, settings=settings)
            if not adm["ok"]:
                return adm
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
        uname = str((actor or {}).get("username") or "")
        res = self.enqueue(batch=batch, dry_run=dry_run, rows=rows, row_label="Manual row", hold_others=hold_others,
                           created_by=uname, trigger_source="manual")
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
        if res.get("enqueued") and self.runner_mode() == "integrated":
            self.wake_runner("queue_manual")
        return {"ok": True, "result": res}

    @_serialised
    def quick_task(self, actor, phone, task, value="", duration_s="", account="", note="", run=True):
        """Atomic 1-click task enqueue: row-isolated (never expires other users' tasks) and enforces engagement & budget caps."""
        settings = self.settings_map()
        if truthy(settings.get("paused")):
            return {"ok": False, "error": "paused", "detail": "Everything is paused. Unpause the dashboard before queuing tasks."}
        target = str(phone or "").strip()
        task_name = str(task or "").strip()
        if not target or not task_name:
            return {"ok": False, "error": "missing_fields", "detail": "Choose both a target phone (or group) and a task."}
        est_min = max(0.5, float(duration_s) / 60.0 if str(duration_s or "").replace(".", "", 1).isdigit() else 1.0)
        adm = self.check_admission_budget(extra_min=est_min, settings=settings)
        if not adm["ok"]:
            return adm

        v_kind = D.task_video_kind(task_name)
        clean_val = str(value or "").strip()
        if v_kind:
            raw_link = clean_val.split("|", 1)[0].strip()
            vid = D.video_id(raw_link)
            if not vid:
                return {"ok": False, "error": "bad_video_link", "detail": "Paste a valid YouTube video or Shorts URL."}
            phones = self.read_phones()
            if D.wants_comment(v_kind):
                if target not in phones:
                    return {"ok": False, "error": "group_comment", "detail": "A comment requires one specific phone, not a group."}
                raw_comment = D.task_comment(clean_val)
                maximum = D.comment_max(settings)
                prob = D.draft_problem(raw_comment, maximum)
                if prob:
                    return {"ok": False, "error": "bad_comment", "detail": f"Comment rejected: {prob} ({D.COMMENT_MIN_CHARS}-{maximum} plain ASCII chars, no emojis/@/#/URLs)."}
                san = D.sanitize_comment(raw_comment, maximum)
                if self.is_duplicate_comment(san, -1):
                    return {"ok": False, "error": "duplicate_comment", "detail": "This comment text was already used on another task."}
                clean_val = f"{raw_link} | {san}"
            today = self.today(settings)
            max_likes = D.limit_of(settings.get("max_likes_per_day"))
            max_comments = D.limit_of(settings.get("max_comments_per_day"))
            groups = {}
            for lab, p in phones.items():
                if p["group"]:
                    groups.setdefault(p["group"], []).append(lab)
            labels = [target] if target in phones else (groups.get(target) or [])
            if labels and (max_likes is not None or max_comments is not None):
                likes_today, comments_today = {}, {}
                for t in self.s.query("SELECT phone, task, account, status, batch FROM tasks WHERE substr(COALESCE(batch,''),1,10)=?", (today,)):
                    tk = D.task_video_kind(str(t["task"] or "").strip())
                    if not tk or str(t["status"] or "").lower() not in ("", "pending", "running", "success"):
                        continue
                    ek = self._engagement_channel_key(str(t["phone"] or "").strip(), t.get("account"))
                    if D.wants_like(tk):
                        likes_today[ek] = likes_today.get(ek, 0) + 1
                    if D.wants_comment(tk):
                        comments_today[ek] = comments_today.get(ek, 0) + 1
                for lab in labels:
                    ek = self._engagement_channel_key(lab, account)
                    if D.wants_like(v_kind) and max_likes is not None and likes_today.get(ek, 0) >= max_likes:
                        return {"ok": False, "error": "daily_like_limit", "detail": f"{lab} has reached the daily like limit ({int(max_likes)})."}
                    if D.wants_comment(v_kind) and max_comments is not None and comments_today.get(ek, 0) >= max_comments:
                        return {"ok": False, "error": "daily_comment_limit", "detail": f"{lab} has reached the daily comment limit ({int(max_comments)})."}

        local = self.local_now(settings)
        uname = str((actor or {}).get("username") or "")
        batch = local.strftime("%Y-%m-%d") + "-quick-" + local.strftime("%H%M%S") + "-" + str(int(self.clock().timestamp() * 1000) % 10000)
        res = self.enqueue(
            batch=batch,
            rows=[{"_row": 1, "enabled": True, "phone": target, "task": task_name, "value": clean_val,
                   "duration_s": str(duration_s or ""), "account": str(account or "")}],
            row_label="Quick task",
            hold_others=False,
            created_by=uname,
            trigger_source="ui_1click",
        )
        if res.get("problems") and not res.get("enqueued"):
            return {"ok": False, "error": "validation_failed", "detail": "; ".join(res["problems"]), "problems": res["problems"]}
        stamp = local.strftime("%Y-%m-%d %H:%M")
        mid = self.s.add_row("manual", {
            "queue": False,
            "phone": target,
            "task": task_name,
            "value": clean_val,
            "duration_s": str(duration_s or ""),
            "note": str(note or (f"1-click by {uname}" if uname else "1-click task")),
            "status": "queued",
            "batch": batch,
            "queued_at": stamp,
            "account": str(account or ""),
        })
        if uname:
            self.s.run("UPDATE manual SET created_by=? WHERE id=?", (uname, mid))
        runner_res = None
        if run and res.get("enqueued"):
            runner_res = self.wake_runner("quick_task")
        return {"ok": True, "batch": batch, "enqueued": res.get("enqueued", 0), "problems": res.get("problems", []),
                "manual_id": mid, "runner": runner_res}

    def cancel_my_task(self, actor, task_id):
        tid = str(task_id or "").strip()
        if not tid:
            return {"ok": False, "error": "missing_task_id"}
        row = self.s.one("SELECT * FROM tasks WHERE task_id=?", (tid,))
        if not row:
            return {"ok": False, "error": "not_found"}
        st = str(row.get("status") or "").strip().lower()
        if st not in ("", "pending"):
            return {"ok": False, "error": "not_pending", "detail": f"Task is already {st} and cannot be cancelled."}
        role = str((actor or {}).get("role") or "operator")
        uname = str((actor or {}).get("username") or "")
        owner = str(row.get("created_by") or "")
        if role != "admin" and (not uname or owner != uname):
            return {"ok": False, "error": "forbidden_owner", "detail": "Operators can only cancel pending tasks they queued themselves."}
        self.s.run("UPDATE tasks SET status='expired', result=? WHERE seq=?",
                   (f"Cancelled by {uname or role}", row["seq"]))
        return {"ok": True, "task_id": tid}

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

    def plan_videos(self, only_id=None):
        """Approved (or limit-held) Videos rows -> rows the queue builder understands, applying the per-phone rules."""
        plan = {"rows": [], "marks": []}
        target_id = int(only_id) if only_id else None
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
        for r in self.s.query("SELECT phone, task, value, account, status, batch FROM tasks ORDER BY seq"):
            kind = D.task_video_kind(str(r["task"] or "").strip())
            st = str(r["status"] or "").strip().lower()
            if not kind or st not in ("", "pending", "running", "success"):
                continue
            label, vid = str(r["phone"] or "").strip(), D.video_id(r["value"])
            ek = self._engagement_channel_key(label, r.get("account"))
            if vid:
                engaged[f"{label}|{vid}"] = True
            if D.wants_comment(kind) and D.task_comment(r["value"]):
                used.append(D.task_comment(r["value"]))
            if str(r["batch"] or "")[:10] == today:
                if D.wants_like(kind):
                    likes_today[ek] = likes_today.get(ek, 0) + 1
                if D.wants_comment(kind):
                    comments_today[ek] = comments_today.get(ek, 0) + 1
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
            if target_id is not None and int(r["id"]) != target_id:
                continue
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
                ek = self._engagement_channel_key(label, r.get("account"))
                if not p["enabled"] or p["error"]:
                    held.append(f"{label}: phone off")
                    continue
                if engaged.get(f"{label}|{vid}"):
                    held.append(f"{label}: already did this video")
                    continue
                if D.wants_like(kind) and max_likes is not None and likes_today.get(ek, 0) >= max_likes:
                    held.append(f"{label}: daily like limit")
                    continue
                if D.wants_comment(kind) and max_comments is not None and comments_today.get(ek, 0) >= max_comments:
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
                    likes_today[ek] = likes_today.get(ek, 0) + 1
                if D.wants_comment(kind):
                    comments_today[ek] = comments_today.get(ek, 0) + 1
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
    def queue_videos(self, dry_run=False, hold_others=False, actor=None, only_id=None):
        settings = self.settings_map()
        if truthy(settings.get("paused")) and not dry_run:
            return {"ok": False, "error": "paused"}
        if not dry_run:
            adm = self.check_admission_budget(extra_min=0.5, settings=settings)
            if not adm["ok"]:
                return adm
        plan = self.plan_videos(only_id=only_id)
        if dry_run:
            return {"ok": True, "dry_run": True, "rows": len(plan["rows"]), "marks": plan["marks"]}
        if not plan["rows"]:
            self.apply_video_marks(plan, "", [])
            return {"ok": False, "error": "nothing_approved", "marks": plan["marks"]}
        local = self.local_now(settings)
        batch = local.strftime("%Y-%m-%d") + "-videos-" + local.strftime("%H%M%S")
        uname = str((actor or {}).get("username") or "")
        res = self.enqueue(batch=batch, rows=plan["rows"], row_label="Videos row", hold_others=hold_others,
                           created_by=uname, trigger_source="videos")
        self.apply_video_marks(plan, batch, res["problems"])
        if res.get("enqueued") and self.runner_mode() == "integrated":
            self.wake_runner("queue_videos")
        return {"ok": True, "result": res, "marks": plan["marks"]}

    # ---------------------------------------------------------------------------------------------------------------
    # start the cloud routine (remote RUN_URL trigger OR integrated VPS background runner)
    # ---------------------------------------------------------------------------------------------------------------
    def configure_local_runner(self, exec_url, runner_secret):
        self.local_exec_url = str(exec_url or "").strip()
        self.local_runner_secret = str(runner_secret or "").strip()

    def runner_mode(self):
        if str(self.env.get("RUN_URL") or "").strip():
            return "remote_trigger"
        mode = str(self.env.get("RUNNER_MODE") or "").strip().lower()
        if mode == "disabled":
            return "disabled"
        if self.local_exec_url and self.local_runner_secret and self._geelark_cred():
            return "integrated"
        return "unconfigured"

    def runner_status(self):
        mode = self.runner_mode()
        running = False
        pid = None
        with self._runner_lock:
            if self._runner_proc is not None and self._runner_proc.poll() is None:
                running = True
                pid = self._runner_proc.pid
        return {
            "mode": mode,
            "running": running,
            "pid": pid,
            "last_wake": self.s.kv_get("RUNNER_LAST_WAKE"),
            "transport": str(self.env.get("RUNNER_TRANSPORT") or "api"),
        }

    def runner_wake_check(self):
        if self.runner_mode() == "integrated":
            return None
        return self.fire_check()

    def wake_runner(self, source="manual"):
        mode = self.runner_mode()
        if mode == "integrated":
            return self._spawn_integrated_runner(source=source)
        return self.fire_routine()

    def _spawn_integrated_runner(self, source="manual"):
        settings = self.settings_map()
        if truthy(settings.get("paused")):
            return {"ok": False, "error": "paused"}
        with self._runner_lock:
            if self._runner_proc is not None and self._runner_proc.poll() is None:
                return {"ok": True, "mode": "integrated", "already_running": True, "pid": self._runner_proc.pid}
            script_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts", "geelark.py"))
            if not os.path.isfile(script_path):
                return {"ok": False, "error": "runner_script_missing"}
            transport = str(self.env.get("RUNNER_TRANSPORT") or "api").strip().lower()
            if transport not in ("api", "adb"):
                transport = "api"
            try:
                max_phones = max(1, min(10, int(float(settings.get("max_cloud_phones") or 2))))
            except ValueError:
                max_phones = 2
            child_env = dict(os.environ)
            for k, v in dict(self.env).items():
                if v is not None:
                    child_env[str(k)] = str(v)
            child_env["GEELARK_ALLOW_LOCAL_BACKEND"] = "1"
            child_env["GEELARK_SHEETS_URL"] = self.local_exec_url
            child_env["GEELARK_SHEETS_SECRET"] = self.local_runner_secret
            logs_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "logs"))
            os.makedirs(logs_dir, exist_ok=True)
            log_file = os.path.join(logs_dir, "integrated-runner.log")
            try:
                if os.path.isfile(log_file) and os.path.getsize(log_file) > 5 * 1024 * 1024:
                    os.replace(log_file, log_file + ".1")
            except OSError:
                pass
            cmd = [sys.executable, script_path, "bulk-run", "--only-cloud", "--transport", transport,
                   "--max-cloud-phones", str(max_phones), "--waves", "4"]
            src_key = str(source or "manual").strip().lower()
            if src_key != "tick":
                cmd += ["--start-stagger", "0"]
            try:
                out_f = open(log_file, "a", encoding="utf-8")
                proc = subprocess.Popen(cmd, stdout=out_f, stderr=subprocess.STDOUT, env=child_env,
                                        cwd=os.path.dirname(os.path.dirname(script_path)) or None)
                self._runner_proc = proc
                out_f.close()
            except Exception as e:                                # noqa: BLE001
                return {"ok": False, "error": "spawn_failed", "detail": clip(str(e), 200)}

            def _drain_after_exit(p=proc):
                try:
                    p.wait()
                except Exception:                                 # noqa: BLE001
                    return
                try:
                    if not truthy(self.settings_map().get("paused")) and self.devices().get("devices"):
                        self._spawn_integrated_runner(source="drain")
                except Exception:                                 # noqa: BLE001
                    pass

            threading.Thread(target=_drain_after_exit, name="runner-drain-watch", daemon=True).start()
            now_s = self.now_iso()
            self.s.kv_set("RUNNER_LAST_WAKE", now_s)
            self.s.kv_set("RUNNER_LAST_SOURCE", str(source or "manual"))
            return {"ok": True, "mode": "integrated", "pid": proc.pid, "transport": transport}

    def stop_integrated_runner(self, timeout_s=15):
        with self._runner_lock:
            proc = self._runner_proc
            if proc is None or proc.poll() is not None:
                return
            try:
                proc.terminate()
                proc.wait(timeout=timeout_s)
            except Exception:                                     # noqa: BLE001
                try:
                    proc.kill()
                except Exception:                                 # noqa: BLE001
                    pass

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

    def queue_and_run(self, what="manual", hold_others=True, actor=None, only_id=None):
        """Queue the ticked Manual rows (or the approved Videos rows), then wake the runner."""
        bad = self.runner_wake_check()
        if bad:
            return {"ok": False, "stage": "fire", "fire": bad}
        is_op = str((actor or {}).get("role") or "") == "operator"
        eff_hold = False if is_op else bool(hold_others)
        q = self.queue_manual(hold_others=eff_hold, actor=actor) if what == "manual" else self.queue_videos(hold_others=eff_hold, actor=actor, only_id=only_id)
        if not q.get("ok"):
            return {"ok": False, "stage": "queue", "error": q.get("error"), "detail": q.get("detail", "")}
        if not q["result"].get("enqueued"):
            return {"ok": False, "stage": "queue", "error": "nothing_queued", "problems": q["result"].get("problems")}
        f = self.wake_runner(source=f"queue_and_run:{what}")
        return {"ok": f["ok"], "stage": "started" if f["ok"] else "fire", "queued": q["result"]["enqueued"],
                "batch": q["result"]["batch"], "problems": q["result"].get("problems"), "fire": f}

    def _event(self, level, message, action="event"):
        self.s.run("INSERT INTO reports(timestamp,device,action,status,message) VALUES(?,?,?,?,?)",
                   (self.now_iso(), "", action, level, clip(message)))

    # ---------------------------------------------------------------------------------------------------------------
    # the daily schedule (the Apps Script's 5-minute trigger)
    # ---------------------------------------------------------------------------------------------------------------
    def tick(self):
        if not self._tick_lock.acquire(blocking=False):
            return {"busy": True, "queued": None, "drafted": None}
        try:
            return self._tick_locked()
        finally:
            self._tick_lock.release()

    def _tick_locked(self):
        info = {"queued": None, "drafted": None}
        settings = self.settings_map()
        today_key = self.today(settings)
        if self.s.kv_get("LAST_TRIM_DATE") != today_key:
            self.trim()
            self.s.kv_set("LAST_TRIM_DATE", today_key)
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
            info["doctor"] = self.maybe_run_doctor(settings)
            if self._geelark_cred() and any(not blank(r.get("task_id")) and str(r.get("status") or "") in ("Waiting", "In progress")
                                            for r in self.s.rows("warmup")):
                info["warmup"] = self.warmup_refresh()
            if self.runner_mode() == "integrated" and self.devices().get("devices"):
                info["runner"] = self.wake_runner("tick")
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

    def overview(self, actor=None):
        is_op = str((actor or {}).get("role") or "") == "operator"
        settings = self.settings_map()
        batch = self.s.kv_get("LAST_BATCH") or "(none yet)"
        today = self.today(settings)

        batch_rows = self.s.query("SELECT * FROM tasks WHERE batch=? ORDER BY seq", (batch,))
        counts = {}
        tasks_by_phone = {}
        phone_order = []
        for r in batch_rows:
            st = r["status"] or "pending"
            counts[st] = counts.get(st, 0) + 1
            lab = r["phone"]
            if lab not in tasks_by_phone:
                tasks_by_phone[lab] = []
                phone_order.append(lab)
            tasks_by_phone[lab].append(r)

        total = sum(counts.values())
        done = counts.get("success", 0)
        failed = counts.get("failed", 0) + counts.get("error", 0)
        skipped = counts.get("skipped", 0) + counts.get("expired", 0)
        unfinished = counts.get("pending", 0) + counts.get("running", 0)

        all_phones = self.s.rows("phones")
        phone_by_label = {r["label"]: r for r in all_phones if r.get("label")}

        all_personas = self.s.rows("personas")
        personas_created_count = 0
        active_persona_by_phone = {}
        fallback_persona_by_phone = {}
        for pr in all_personas:
            if not pr.get("created"):
                continue
            personas_created_count += 1
            pk = str(pr.get("phone") or "").strip().lower()
            if not pk:
                continue
            cname = str(pr.get("channel_name") or "").strip()
            chandle = str(pr.get("handle") or "").strip()
            disp = f"{cname} ({chandle if chandle.startswith('@') else '@' + chandle})" if (cname and chandle) else (cname or chandle)
            if pk not in fallback_persona_by_phone:
                fallback_persona_by_phone[pk] = disp
            if pr.get("active_on_phone") and pk not in active_persona_by_phone:
                active_persona_by_phone[pk] = disp

        costs_by_dev = {}
        billed = 0.0
        for cr in self.s.query(
            "SELECT device, COALESCE(SUM(minutes),0) AS m, COALESCE(SUM(cost),0) AS c FROM costs WHERE date=? GROUP BY device",
            (today,),
        ):
            m_val = float(cr["m"] or 0.0)
            billed += m_val
            costs_by_dev[str(cr["device"] or "")] = {"m": m_val, "c": float(cr["c"] or 0.0)}

        open_boot_devs = {
            str(r["device"] or "")
            for r in self.s.query("SELECT device, note FROM costs WHERE status='open'")
            if str(r.get("note") or "") != "handoff_open"
        }

        phones_out = []
        for lab in phone_order:
            rows = tasks_by_phone[lab]
            ok = sum(1 for r in rows if r["status"] == "success")
            bad = sum(1 for r in rows if r["status"] in ("failed", "error"))
            finished = [r for r in rows if r["finished_at"]]
            last = finished[-1] if finished else None
            cur_run = next((r for r in rows if r["status"] == "running"), None)
            next_wait = next((r for r in rows if r["status"] in ("pending", "")), None)
            first_problem = next((f'{r["task"]}: {r["result"]}' for r in rows if r["status"] in ("failed", "error")), "")
            ph = phone_by_label.get(lab) or {}
            pid = str(ph.get("phone_id") or "")
            dev_key = "cloud:" + pid if pid else ""
            cost_today = costs_by_dev.get(dev_key) or {"m": 0.0, "c": 0.0}
            if cur_run:
                last_res = cur_run["status"]
            elif next_wait and dev_key and dev_key in open_boot_devs:
                last_res = "booting"
            else:
                last_res = last["status"] if last else "waiting"
            last_tsk = cur_run["task"] if cur_run else (last["task"] if last else (next_wait["task"] if next_wait else "waiting"))
            pk = str(lab or "").strip().lower()
            persona_disp = active_persona_by_phone.get(pk) or fallback_persona_by_phone.get(pk) or (rows[-1].get("account") or "")
            p_item = {"phone": lab, "group": ph.get("group") or "",
                      "persona": persona_disp,
                      "tasks": len(rows), "ok": ok, "failed": bad,
                      "other": len(rows) - ok - bad, "last_result": last_res,
                      "last_task": last_tsk, "first_problem": first_problem,
                      "billed_min": round(cost_today["m"], 1)}
            if not is_op:
                p_item["cost_today"] = round(cost_today["c"], 3)
            phones_out.append(p_item)

        last_run = None if is_op else self.s.one("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
        all_videos = self.s.rows("videos")
        all_handoff = self.s.rows("handoff")
        alerts = []
        if truthy(settings.get("paused")):
            alerts.append({"level": "bad", "text": "Everything is paused. Nothing will start or be queued until pause is turned off."})
        stuck_leases = self.s.query("SELECT phone_label, phone_id, stop_attempts, last_error FROM phone_leases WHERE stop_attempts >= 3")
        for sl in stuck_leases:
            alerts.append({"level": "bad", "text": f"Urgent: Cloud phone {sl['phone_label'] or sl['phone_id']} failed automatic Handoff stop ({sl['stop_attempts']} tries). Power it off in GeeLark."})
        if not is_op:
            if not self.env.get("GEMINI_API_KEY") and any(r["status"] in ("", None) and r["enabled"] and not blank(r["video_link"])
                                                          for r in all_videos):
                alerts.append({"level": "warn", "text": "Videos are waiting for comments while GEMINI_API_KEY is not set on the server."})
            rmode = self.runner_mode()
            if rmode == "unconfigured" and not self._geelark_cred():
                alerts.append({"level": "info", "text": "Set GEELARK_API_TOKEN (integrated VPS worker) or RUN_URL + RUN_TOKEN to execute cloud tasks automatically."})
            if truthy(settings.get("randomize_plan")) and not any(r["enabled"] and not blank(r["video_link"]) for r in self.s.rows("feed")):
                alerts.append({"level": "info", "text": "Randomised Feed plan is on in Settings, while Feed has no video links yet (sessions will browse Shorts only until links are added to Feed)."})
            doc = self.doctor_snapshot()
            if doc:
                if doc.get("api_status") == "plan_expired":
                    alerts.append({"level": "bad", "text": doc.get("api_detail") or "GeeLark subscription plan expired (API code 40011)."})
                elif doc.get("api_status") == "low_balance":
                    alerts.append({"level": "warn", "text": doc.get("api_detail") or "GeeLark wallet balance is low."})
                px_issues = int((doc.get("summary") or {}).get("proxy_issues") or 0)
                if px_issues:
                    alerts.append({"level": "warn", "text": f"Health Doctor found {px_issues} phone proxy issue(s). Open Health to inspect or auto-swap."})
        not_ready = [] if is_op else [r["label"] for r in all_phones if r["enabled"] and r["label"] and not r["engage_ready"]]
        active_leases = self.s.query("SELECT phone_id, phone_label, handoff_id, state, expires_at, claimed_by FROM phone_leases WHERE state IN ('handoff_open','claimed','stopping')")
        if is_op:
            active_leases = [{k: v for k, v in ls.items() if k != "phone_id"} for ls in active_leases]
        return {
            "status": "Paused" if truthy(settings.get("paused")) else ("Active" if truthy(settings.get("enabled", "TRUE")) else "Off"),
            "next_run": self.next_run_text(settings), "batch": batch, "updated": self.now_iso(),
            "timezone": str(self.tz(settings)),
            "budget": self.budget_snapshot(settings),
            "runner": self.runner_status(),
            "active_leases": active_leases,
            "tiles": {"tasks": total, "done": done, "failed": failed, "skipped": skipped, "unfinished": unfinished,
                      "phones": len(phones_out), "need_attention": sum(1 for p in phones_out if p["first_problem"]),
                      "billed_minutes_today": round(billed, 1)},
            "phones": phones_out, "last_run": last_run, "alerts": alerts,
            "phones_not_ready": not_ready,
            "counts": {
                "phones": len(all_phones),
                "videos_waiting": sum(1 for r in all_videos if r["status"] in ("review_ready",)),
                "handoff_open": sum(1 for r in all_handoff if not r["done"] and not (blank(r["phone"]) and blank(r["what_to_do"]))),
                "personas_created": personas_created_count,
                "trials_expiring": self.trials_expiring_soon_count(),
            },
        }

    def list_log(self, table, limit=200, offset=0, q="", status="", created_by=""):
        if table not in ("tasks", "reports", "runs", "costs", "phone_report", "audit_log"):
            raise ValueError("unknown table")
        order = {
            "tasks": "COALESCE(NULLIF(created_at,''), NULLIF(finished_at,''), substr(COALESCE(batch,''),1,10)) DESC, seq DESC",
            "reports": "COALESCE(timestamp,'') DESC, id DESC",
            "runs": "COALESCE(started,'') DESC, id DESC",
            "costs": "COALESCE(date,'') DESC, COALESCE(timestamp,'') DESC, id DESC",
            "phone_report": "COALESCE(date,'') DESC, COALESCE(timestamp,'') DESC, id DESC",
            "audit_log": "COALESCE(timestamp,'') DESC, id DESC",
        }[table]
        where, args = [], []
        if status and table in ("tasks", "reports", "costs"):
            where.append("status=?")
            args.append(status)
        if created_by and table in ("tasks", "reports"):
            where.append("created_by=?")
            args.append(str(created_by).strip())
        if q:
            cols = {"tasks": ["task_id", "phone", "task", "value", "result", "batch", "account", "created_by"],
                    "reports": ["message", "phone", "task", "task_id", "run_id", "device"], "runs": ["run_id", "notes", "workers"],
                    "costs": ["run_id", "device", "note"], "phone_report": ["phone", "problems", "run_id"],
                    "audit_log": ["username", "event_type", "resource", "detail", "client_ip"]}[table]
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
