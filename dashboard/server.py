"""HTTP server for the dashboard (standard library only).

* POST /exec (or /)  - the runner's requests, authenticated by the shared secret in the JSON body, exactly like the Apps Script.
* /api/...           - the web UI's JSON API, behind a login (password -> signed, HttpOnly session cookie).
* everything else    - the static single-page UI in dashboard/static.

Put it behind HTTPS (Caddy, nginx or a platform's proxy): the runner refuses plain http for anything but a local test.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from . import auth, drafting
from .features import PERSONA_SLOTS
from .timeutil import valid_tz
from .engine import Engine
from .store import EDITABLE, Store

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(HERE, "static")
DOCS_DIR = os.path.abspath(os.path.join(HERE, "..", "docs"))
DEFAULT_SHOTS_DIR = os.path.abspath(os.path.join(HERE, "..", "logs", "shots"))
DEFAULT_ENV_FILE = os.path.join(HERE, ".env")
SESSION_DAYS = 7
MAX_BODY = 2 * 1024 * 1024
VERSION = "2.1"
CLIENT_DISCONNECT_ERRORS = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)
_STATIC_CACHE = {}
_STATIC_CACHE_LOCK = threading.Lock()


def load_dotenv(path=DEFAULT_ENV_FILE, target=None):
    """Read KEY=VALUE lines from dashboard/.env into `target` (defaults to a dict copy). Comments and blank lines are skipped."""
    out = {} if target is None else target
    if not path or not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            if k:
                out[k] = v
    return out


RUNNER_FAIL_LIMIT = 10          # wrong runner secrets one address may send per window before it is locked out
RUNNER_FAIL_WINDOW_S = 60       # the window, and how long the lock-out lasts after the last wrong guess
RUNNER_SECRET_MIN_LEN = 24      # shorter secrets get a start-up warning


class App:
    """Holds the engine and the login rules; the request handler only parses HTTP."""

    def __init__(self, engine, password, runner_secret, tick_seconds=60):
        self.engine = engine
        self.password = password or ""
        self.runner_secret = runner_secret or ""
        self.key = hashlib.sha256(f"{self.password}|{self.runner_secret}|session".encode()).digest()
        self.tick_seconds = tick_seconds
        self._fails = {}
        self._fails_lock = threading.Lock()
        self._runner_fails = {}
        self._runner_fails_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._session_cache = {}
        self._overview_cache = {}
        auth.ensure_bootstrap_users(self.engine.s, self.password, env=self.engine.env, now_iso=self.engine.now_iso())

    # -- login & revocable user sessions ------------------------------------------------------------------------------------
    def make_session(self, user_row=None):
        exp = str(int(time.time()) + SESSION_DAYS * 86400)
        if user_row and user_row.get("id"):
            payload = f"v2.{int(user_row['id'])}.{int(user_row.get('session_gen') or 1)}.{exp}"
            sig = hmac.new(self.key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
            return f"{payload}.{sig}"
        return exp + "." + hmac.new(self.key, exp.encode("utf-8"), hashlib.sha256).hexdigest()

    def session_user(self, cookie):
        raw = str(cookie or "").strip()
        if not raw:
            return None
        now = time.time()
        wgen = getattr(self.engine.s, "write_gen", 0)
        with self._cache_lock:
            cached = self._session_cache.get(raw)
            if cached and cached[0] == wgen and cached[1] > now:
                return dict(cached[2]) if cached[2] else None
        try:
            if raw.startswith("v2."):
                parts = raw.split(".")
                if len(parts) != 5:
                    return None
                _, uid_s, gen_s, exp_s, sig = parts
                payload = f"v2.{uid_s}.{gen_s}.{exp_s}"
                good = hmac.new(self.key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(sig, good) or int(exp_s) <= now:
                    return None
                row = self.engine.s.one("SELECT * FROM users WHERE id=?", (int(uid_s),))
                if not row or not row.get("enabled") or int(row.get("session_gen") or 1) != int(gen_s):
                    return None
                pub = auth.public_user(row)
                with self._cache_lock:
                    if len(self._session_cache) > 256:
                        self._session_cache.clear()
                    self._session_cache[raw] = (wgen, min(float(exp_s), now + 2.0), pub)
                return dict(pub)
            exp, sig = raw.split(".", 1)
            good = hmac.new(self.key, exp.encode("utf-8"), hashlib.sha256).hexdigest()
            if hmac.compare_digest(sig, good) and int(exp) > now:
                row = self.engine.s.one("SELECT * FROM users WHERE role='admin' AND enabled=1 ORDER BY id ASC LIMIT 1")
                if not row:
                    return None
                pub = auth.public_user(row)
                with self._cache_lock:
                    if len(self._session_cache) > 256:
                        self._session_cache.clear()
                    self._session_cache[raw] = (wgen, min(float(exp), now + 2.0), pub)
                return dict(pub)
        except (ValueError, TypeError):
            return None
        return None

    def cached_overview(self, actor=None):
        is_op = str((actor or {}).get("role") or "") == "operator"
        wgen = getattr(self.engine.s, "write_gen", 0)
        t_bucket = int(self.engine.clock().timestamp()) // 2
        key = "op" if is_op else "adm"
        with self._cache_lock:
            hit = self._overview_cache.get(key)
            if hit and hit[0] == wgen and hit[1] == t_bucket:
                return hit[2]
        data = self.engine.overview(actor=actor)
        with self._cache_lock:
            self._overview_cache[key] = (wgen, t_bucket, data)
        return data

    def valid_session(self, cookie):
        return self.session_user(cookie) is not None

    def authenticate(self, ip, username, password):
        uname = auth.norm_username(username) or "admin"
        bucket_key = f"{ip}|{uname}"
        now = time.time()
        with self._fails_lock:
            for key in [k for k, v in self._fails.items() if not v or now - v[-1] >= 60]:
                del self._fails[key]                              # forget old entries, so the table cannot grow forever
            recent = [t for t in self._fails.get(bucket_key, []) if now - t < 60]
            if len(recent) >= 5:
                return "locked", None                             # too many tries for this (ip, username): locked for 60s
            user_row = auth.authenticate_user(
                self.engine.s, uname, password, fallback_admin_pw=self.password, now_iso=self.engine.now_iso()
            )
            if not user_row:
                recent.append(now)
                self._fails[bucket_key] = recent
                return "bad", None
            self._fails.pop(bucket_key, None)
            return "ok", user_row

    def check_password(self, ip, password, username="admin"):
        st, _ = self.authenticate(ip, username, password)
        if st == "locked":
            return None
        return st == "ok"

    def runner_ok(self, secret):
        if not self.runner_secret or not isinstance(secret, str):
            return False
        return hmac.compare_digest(secret.encode("utf-8"), self.runner_secret.encode("utf-8"))

    def runner_check(self, ip, secret):
        """'ok', 'bad' or 'locked'. Each address gets RUNNER_FAIL_LIMIT wrong secrets per window; after that every request
        from it is refused, even with the right secret, until it has been quiet for a full window. A right secret only ever
        comes from the runner, so a working runner is never locked out (unless it shares an address with the guesser)."""
        now = time.time()
        with self._runner_fails_lock:
            for key in [k for k, v in self._runner_fails.items() if not v or now - v[-1] >= RUNNER_FAIL_WINDOW_S]:
                del self._runner_fails[key]
            recent = [t for t in self._runner_fails.get(ip, []) if now - t < RUNNER_FAIL_WINDOW_S]
            if len(recent) >= RUNNER_FAIL_LIMIT:
                recent.append(now)                                # keep guessing and the lock-out keeps moving
                self._runner_fails[ip] = recent[-RUNNER_FAIL_LIMIT:]
                return "locked"
            if self.runner_ok(secret):
                return "ok"
            recent.append(now)
            self._runner_fails[ip] = recent
            return "bad"

    # -- the scheduler & 5-second Handoff lease reaper ----------------------------------------------------------------------
    def start_scheduler(self):
        def loop():
            while True:
                try:
                    self.engine.tick()
                except Exception as e:                            # noqa: BLE001 - the loop must never die
                    print("tick failed:", type(e).__name__, e, file=sys.stderr)
                time.sleep(self.tick_seconds)
        t = threading.Thread(target=loop, name="scheduler", daemon=True)
        t.start()
        return t

    def start_lease_reaper(self, interval_s=5):
        try:
            self.engine.reap_phone_leases()
        except Exception as e:                                    # noqa: BLE001
            print("initial lease reap failed:", type(e).__name__, e, file=sys.stderr)

        def loop():
            while True:
                time.sleep(max(1, int(interval_s)))
                try:
                    self.engine.reap_phone_leases()
                except Exception as e:                            # noqa: BLE001
                    print("lease reaper failed:", type(e).__name__, e, file=sys.stderr)
        t = threading.Thread(target=loop, name="handoff-lease-reaper", daemon=True)
        t.start()
        return t

    # -- API ---------------------------------------------------------------------------------------------------------------
    def config(self, actor=None):
        env = self.engine.env
        is_op = str((actor or {}).get("role") or "") == "operator"
        return {"version": VERSION, "gemini_key": bool(env.get("GEMINI_API_KEY")), "youtube_key": bool(env.get("YOUTUBE_API_KEY")),
                "geelark_token": bool(self.engine._geelark_cred()),
                "trial_imap": False if is_op else bool(env.get("TRIAL_IMAP_USER") and env.get("TRIAL_IMAP_PASSWORD")),
                "run_trigger": bool(env.get("RUN_URL") and env.get("RUN_TOKEN")),
                "runner_mode": self.engine.runner_mode(),
                "runner_secret": bool(self.runner_secret),
                "timezone": str(self.engine.tz()),
                "comment_min_chars": drafting.COMMENT_MIN_CHARS,
                "comment_max_chars": drafting.comment_max(self.engine.settings_map())}

    def lookups(self, actor=None):
        e = self.engine
        is_op = str((actor or {}).get("role") or "") == "operator"
        phones = [r["label"] for r in e.s.rows("phones") if r["label"]]
        groups = sorted({r["group"] for r in e.s.rows("phones") if r["group"]})
        lib = e.s.rows("library")
        pbs, seen = [], set()
        for r in e.s.rows("playbooks"):
            if r["playbook"] and r["playbook"] not in seen:
                seen.add(r["playbook"])
                pbs.append(r["playbook"])
        accounts = list(PERSONA_SLOTS)
        acc_seen = set(accounts)
        personas_by_phone = {}
        for r in e.s.rows("personas"):
            if not r.get("created"):
                continue
            plab = str(r.get("phone") or "").strip()
            if plab:
                personas_by_phone.setdefault(plab, []).append({
                    "slot": str(r.get("slot") or ""),
                    "channel_name": str(r.get("channel_name") or ""),
                    "handle": str(r.get("handle") or ""),
                    "active_on_phone": bool(r.get("active_on_phone")),
                })
            for cand in (r.get("channel_name"), r.get("handle")):
                c = str(cand or "").strip()
                if c and c not in acc_seen:
                    acc_seen.add(c)
                    accounts.append(c)
        return {"phones": phones, "groups": groups, "targets": phones + groups, "tasks": [r["name"] for r in lib if r["name"]],
                "library": [{"name": r["name"], "value_hint": r["value_hint"], "description": r["description"], "category": r["category"]}
                            for r in lib if r.get("name")],
                "playbooks": pbs, "actions": e.allowed, "categories": sorted({r["category"] for r in lib if r["category"]}),
                "accounts": accounts, "persona_slots": list(PERSONA_SLOTS), "personas_by_phone": personas_by_phone,
                "warmup_modes": ["Active on Phone", "Rotate Created"] + list(PERSONA_SLOTS),
                "warmup_platforms": ["YouTube", "TikTok"],
                "otp_inboxes": ["google_sso", "mail.tm"] if is_op else ["google_sso", "mail.tm", "outlook", "imap", "gmail"],
                "trial_statuses": ["", "queued", "active", "handoff_needed", "handoff_expired", "expired", "cancelled", "failed", "skipped"],
                "proxy_schemes": ["socks5", "http", "https"],
                "video_actions": ["like", "comment", "like+comment"],
                "video_statuses": ["", "review_ready", "approved", "queued", "held", "skipped", "error"]}

    def settings_rows(self):
        return self.engine.s.settings_rows()

    def set_settings(self, values):
        e = self.engine
        known = {r["key"] for r in e.s.settings_rows()}
        if "timezone" in values and not valid_tz(str(values["timezone"])):
            return {"ok": False, "error": f'unknown time zone "{values["timezone"]}" (use a name like Asia/Dhaka or Europe/London)'}
        for k, v in values.items():
            if k in known:
                if isinstance(v, bool):
                    v = "TRUE" if v else "FALSE"
                e.s.set_setting(k, v)
        return {"ok": True}

    def action(self, name, body, actor=None):
        e = self.engine
        is_op = str((actor or {}).get("role") or "") == "operator"
        if name == "quick_task":
            return e.quick_task(
                actor=actor,
                phone=body.get("phone"),
                task=body.get("task"),
                value=body.get("value") or "",
                duration_s=body.get("duration_s") or "",
                account=body.get("account") or "",
                note=body.get("note") or "",
                run=bool(body.get("run", True)),
            )
        if name == "cancel_my_task":
            return e.cancel_my_task(actor, body.get("task_id") or "")
        if name == "enqueue_routine":
            return e.enqueue_now({"dry_run": body.get("dry_run"), "force": body.get("force", True)})
        if name == "queue_manual":
            eff_hold = False if is_op else bool(body.get("hold_others", False))
            if body.get("run") and not body.get("dry_run"):
                return e.queue_and_run("manual", hold_others=eff_hold, actor=actor)
            return e.queue_manual(dry_run=bool(body.get("dry_run")), hold_others=eff_hold, actor=actor)
        if name == "queue_videos":
            eff_hold = False if is_op else bool(body.get("hold_others", False))
            only_id = int(body["id"]) if str(body.get("id") or "").isdigit() else None
            if body.get("run") and not body.get("dry_run"):
                return e.queue_and_run("videos", hold_others=eff_hold, actor=actor, only_id=only_id)
            return e.queue_videos(dry_run=bool(body.get("dry_run")), hold_others=eff_hold, actor=actor, only_id=only_id)
        if name == "draft_videos":
            return {"ok": True, "result": e.draft_videos()}
        if name == "run_routine":
            return e.wake_runner("run_routine")
        if name == "readiness":
            labels = [str(x) for x in body.get("labels")] if isinstance(body.get("labels"), list) else []
            if not labels:
                labels = [r["label"] for r in e.s.rows("phones") if r["enabled"] and r["label"] and str(r["group"]).lower() != "hold"]
            res = e.queue_readiness(labels, fix_keyboard=bool(body.get("fix_keyboard")))
            if res.get("ok") and body.get("run"):
                res["fire"] = e.wake_runner("readiness")
            return res
        if name == "pause":
            e.s.set_setting("paused", "TRUE" if body.get("paused") else "FALSE")
            return {"ok": True, "paused": bool(body.get("paused"))}
        if name == "cancel_pending":
            n = e.s.query("SELECT COUNT(*) AS n FROM tasks WHERE status IN ('pending','')")[0]["n"]
            e.s.run("UPDATE tasks SET status='expired', result='cancelled from the dashboard' WHERE status IN ('pending','')")
            return {"ok": True, "cancelled": n}
        if name == "preview_feed":
            return {"ok": True, **e.plan_feed(batch=e.today())}
        if name == "queue_feed":
            eff_hold = False if is_op else bool(body.get("hold_others", False))
            return e.queue_feed(dry_run=bool(body.get("dry_run")), hold_others=eff_hold, run=bool(body.get("run")), actor=actor)
        if name == "queue_trials":
            eff_hold = False if is_op else bool(body.get("hold_others", False))
            only_id = int(body["id"]) if str(body.get("id") or "").isdigit() else None
            return e.queue_trials(dry_run=bool(body.get("dry_run")), hold_others=eff_hold,
                                  force=bool(body.get("force", True)), run=bool(body.get("run")), actor=actor, only_id=only_id)
        if name == "warmup_sync_phones":
            return e.warmup_sync_phones(mode=body.get("persona_mode"))
        if name == "warmup_start":
            return e.warmup_start(body)
        if name == "warmup_refresh":
            return e.warmup_refresh()
        if name == "warmup_cancel":
            return e.warmup_cancel()
        if name == "personas_summary":
            return {"ok": True, **e.personas_summary()}
        if name == "queue_weekly_qa":
            return e.queue_weekly_qa(count=body.get("count"))
        if name == "handoff_prep":
            return e.handoff_prep(int(body.get("id") or 0))
        if name == "handoff_otp":
            return e.handoff_otp(int(body.get("id") or 0))
        if name == "handoff_claim":
            return e.handoff_claim(int(body.get("id") or 0), actor=actor)
        if name == "handoff_resume":
            return e.handoff_resume(int(body.get("id") or 0), actor=actor)
        if name == "handoff_screenshot":
            return e.handoff_screenshot(int(body.get("id") or 0), actor=actor)
        if name == "handoff_complete":
            return e.handoff_complete(int(body.get("id") or 0), actor=actor)
        if name == "trial_prepare_inbox":
            return e.trial_prepare_inbox(int(body.get("id") or 0))
        if name == "doctor_check":
            return e.run_health_doctor(auto_heal=False)
        if name == "doctor_heal":
            return e.run_health_doctor(auto_heal=True)
        if name == "sync_proxies":
            return e.sync_geelark_proxies()
        if name == "phone_screenshot":
            return e.phone_screenshot(body.get("phone") or "", actor=actor)
        if name == "phone_power_off":
            return e.phone_power_off(body.get("phone") or "", actor=actor)
        if name == "preflight":
            return e.preflight_impact(body, actor=actor)
        if name == "bulk_update":
            return e.bulk_update(body, actor=actor)
        return {"ok": False, "error": "unknown_action"}


def mask_proxy(value):
    """A proxy may carry a login (user:pass@host:port). The browser never gets it: it is replaced by ***@."""
    text = re.sub(r"^((?:[A-Za-z][A-Za-z0-9+.-]*://)?)[^@/\s]+@", r"\1***@", str(value or ""))
    return re.sub(r"^(\w[\w.-]*:\d+):[^:\s]+:[^:\s]+$", r"\1:***:***", text)      # host:port:user:pass


class Handler(BaseHTTPRequestHandler):
    app = None
    server_version = "GeeLarkDashboard"
    protocol_version = "HTTP/1.1"
    timeout = 30                                                  # a client that stops talking cannot hold a thread forever
    _raw = b""

    # quiet by default; the runner polls often
    def log_message(self, fmt, *args):
        if os.environ.get("DASHBOARD_ACCESS_LOG"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # -- plumbing ----------------------------------------------------------------------------------------------------------
    def _send(self, code, payload, content_type="application/json; charset=utf-8", headers=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        extra = dict(headers or {})
        cache_ctl = extra.pop("Cache-Control", "no-store")
        try:
            self.send_response(code)
            if code != 304:
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", cache_ctl)
            if self.close_connection:
                self.send_header("Connection", "close")
            if content_type.startswith("text/html"):
                self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:")
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD" and code != 304:
                self.wfile.write(body)
        except CLIENT_DISCONNECT_ERRORS:
            self.close_connection = True

    def _read_raw_body(self):
        """Always read the request body first, whatever the route does with it. A bad or oversized length closes the connection."""
        self._raw = b""
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return
        try:
            n = int(raw_len)
        except ValueError:
            n = -1
        if n < 0:
            self.close_connection = True
            raise ValueError("bad Content-Length")
        if n > MAX_BODY:
            self.close_connection = True                          # the unread bytes must never be parsed as the next request
            raise ValueError("body too large")
        self._raw = self.rfile.read(n) if n else b""

    def _body(self):
        if not self._raw:
            return {}
        data = json.loads(self._raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}

    def _client_ip(self):
        """The address the login lockout counts. Behind a proxy on this machine every connection comes from 127.0.0.1, so the
        right-most X-Forwarded-For entry (the one the trusted proxy added) is used instead."""
        peer = self.client_address[0]
        xff = self.headers.get("X-Forwarded-For")
        if xff and peer in ("127.0.0.1", "::1"):
            return xff.split(",")[-1].strip() or peer
        return peer

    def _cookie(self, name):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def _current_user(self):
        return self.app.session_user(self._cookie("gl_session"))

    def _authed(self):
        return self._current_user() is not None

    def _forbid(self, user, resource, detail="Administrator role required for this action."):
        auth.record_audit(
            self.app.engine.s, self.app.engine.now_iso(), "access_denied",
            resource=resource, detail=detail, actor=user, client_ip=self._client_ip(),
        )
        return self._send(403, {"ok": False, "error": "forbidden_role", "detail": detail})

    def _secure(self):
        return (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

    # -- verbs -------------------------------------------------------------------------------------------------------------
    def do_GET(self):
        self._route("GET")

    do_HEAD = do_GET

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")

    def do_PATCH(self):
        self._route("PATCH")

    def do_OPTIONS(self):
        self._route("OPTIONS")

    def _route(self, method):
        try:
            self._read_raw_body()
            url = urlparse(self.path)
            path = url.path
            if method not in ("GET", "HEAD", "POST", "PUT", "DELETE"):
                return self._send(405, {"ok": False, "error": "method_not_allowed"}, headers={"Allow": "GET, HEAD, POST, PUT, DELETE"})
            if method == "POST" and path in ("/", "/exec"):
                return self._runner()
            if path.startswith("/api/"):
                return self._api(method, path, parse_qs(url.query))
            if method in ("GET", "HEAD"):
                return self._static(path)
            self._send(404, {"ok": False, "error": "not_found"})
        except CLIENT_DISCONNECT_ERRORS:
            self.close_connection = True
        except json.JSONDecodeError:
            self._send(400, {"ok": False, "error": "bad_json"})
        except ValueError as e:
            self._send(400, {"ok": False, "error": str(e)})
        except Exception as e:                                    # noqa: BLE001
            print("request failed:", type(e).__name__, e, file=sys.stderr)
            self._send(500, {"ok": False, "error": "server_error"})

    def _runner(self):
        body = self._body()
        if not self.app.runner_secret:
            return self._send(503, {"ok": False, "error": "runner_secret_not_set"})
        verdict = self.app.runner_check(self._client_ip(), body.get("secret"))
        if verdict == "locked":
            return self._send(429, {"ok": False, "error": "too_many_attempts"},
                              headers={"Retry-After": str(RUNNER_FAIL_WINDOW_S)})
        if verdict != "ok":
            return self._send(200, {"ok": False, "error": "unauthorized"})     # same shape the Apps Script gave
        self._send(200, self.app.engine.handle_runner(body))

    def _etag_matches(self, etag):
        inm = (self.headers.get("If-None-Match") or "").strip()
        if not inm:
            return False
        return inm == "*" or etag in [t.strip() for t in inm.split(",")]

    def _static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        if rel.startswith("static/"):
            rel = rel[len("static/"):]
        full = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not (full == STATIC_DIR or full.startswith(STATIC_DIR + os.sep)) or not os.path.isfile(full):
            full = os.path.join(STATIC_DIR, "index.html")         # single-page app: unknown paths show the app
            if not os.path.isfile(full):
                return self._send(404, {"ok": False, "error": "ui_not_built"})
        is_html = os.path.basename(full).lower() == "index.html"
        st = os.stat(full)
        sig = (st.st_mtime_ns, st.st_size)
        with _STATIC_CACHE_LOCK:
            hit = _STATIC_CACHE.get(full)
        if hit and hit[0] == sig:
            _, etag, ctype, data = hit
        else:
            ext = os.path.splitext(full)[1].lower()
            ctype = {
                ".html": "text/html",
                ".css": "text/css",
                ".js": "application/javascript",
                ".svg": "image/svg+xml",
                ".ico": "image/x-icon",
                ".png": "image/png",
                ".json": "application/json",
                ".webmanifest": "application/manifest+json",
            }.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
                ctype += "; charset=utf-8"
            with open(full, "rb") as f:
                data = f.read()
            etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
            if st.st_size <= 1024 * 1024:
                with _STATIC_CACHE_LOCK:
                    if len(_STATIC_CACHE) > 64:
                        _STATIC_CACHE.clear()
                    _STATIC_CACHE[full] = (sig, etag, ctype, data)
        cache_hdr = "no-cache" if is_html else "public, max-age=3600, must-revalidate"
        hdrs = {"ETag": etag, "Cache-Control": cache_hdr}
        if self._etag_matches(etag):
            return self._send(304, b"", ctype, headers=hdrs)
        self._send(200, data, ctype, headers=hdrs)

    def _serve_shot(self, run_id, filename):
        if not re.fullmatch(r"[A-Za-z0-9_.\-]+", run_id or "") or run_id in (".", ".."):
            return self._send(400, {"ok": False, "error": "invalid_run_id"})
        if not re.fullmatch(r"[A-Za-z0-9_.\-]+\.(?:png|jpg|jpeg)", filename or "", re.I) or ".." in filename:
            return self._send(400, {"ok": False, "error": "invalid_filename"})
        shots_root = os.path.realpath(str(self.app.engine.env.get("DASHBOARD_SHOTS_DIR") or DEFAULT_SHOTS_DIR))
        full = os.path.realpath(os.path.join(shots_root, run_id, filename))
        if not full.startswith(shots_root + os.sep) or not os.path.isfile(full):
            return self._send(404, {"ok": False, "error": "shot_not_found"})
        st = os.stat(full)
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        ctype = mimetypes.guess_type(full)[0] or "image/png"
        hdrs = {"ETag": etag, "Cache-Control": "private, max-age=86400, immutable"}
        if self._etag_matches(etag):
            return self._send(304, b"", ctype, headers=hdrs)
        with open(full, "rb") as f:
            return self._send(200, f.read(), ctype, headers=hdrs)

    def _serve_docs(self, audience, user):
        aud = str(audience or "").strip().lower()
        if aud == "developer":
            if str((user or {}).get("role") or "") != "admin":
                return self._forbid(user, "docs/developer", "Developer & Admin documentation is restricted to Admins.")
            doc_path = os.path.join(DOCS_DIR, "DEVELOPER_GUIDE.md")
            title = "Developer & Admin Guide"
        elif aud in ("user", "operator"):
            doc_path = os.path.join(DOCS_DIR, "USER_GUIDE.md")
            title = "Operator Guide"
        else:
            return self._send(404, {"ok": False, "error": "unknown_doc"})
        if not os.path.isfile(doc_path):
            return self._send(200, {"ok": True, "audience": aud, "title": title, "markdown": f"# {title}\n\nDocumentation file is not generated yet."})
        with open(doc_path, encoding="utf-8") as f:
            text = f.read()
        return self._send(200, {"ok": True, "audience": aud, "title": title, "markdown": text})

    # -- the UI's API -----------------------------------------------------------------------------------------------------
    def _api(self, method, path, query):
        app, e = self.app, self.app.engine
        parts = [p for p in path[len("/api/"):].split("/") if p]
        if parts == ["login"] and method == "POST":
            ip = self._client_ip()
            body = self._body()
            uname = body.get("username") or "admin"
            st, user_row = app.authenticate(ip, uname, body.get("password", ""))
            if st == "locked":
                auth.record_audit(e.s, e.now_iso(), "login_locked", resource=auth.norm_username(uname), client_ip=ip)
                return self._send(429, {"ok": False, "error": "too_many_tries"})
            if st != "ok" or not user_row:
                auth.record_audit(e.s, e.now_iso(), "login_failed", resource=auth.norm_username(uname), client_ip=ip)
                time.sleep(0.4)
                return self._send(401, {"ok": False, "error": "wrong_password"})
            pub = auth.public_user(user_row)
            auth.record_audit(e.s, e.now_iso(), "login_ok", resource=pub["username"], actor=pub, client_ip=ip)
            cookie = f"gl_session={app.make_session(user_row)}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_DAYS * 86400}"
            if self._secure():
                cookie += "; Secure"
            return self._send(200, {"ok": True, "user": pub}, headers={"Set-Cookie": cookie})
        if parts == ["logout"] and method == "POST":
            u = self._current_user()
            if u:
                auth.record_audit(e.s, e.now_iso(), "logout", resource=u["username"], actor=u, client_ip=self._client_ip())
            return self._send(200, {"ok": True}, headers={"Set-Cookie": "gl_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
        user = self._current_user()
        if parts == ["me"]:
            return self._send(200, {"ok": True, "logged_in": user is not None, "user": user,
                                    "server_now_ms": int(e.clock().timestamp() * 1000)})
        if user is None:
            return self._send(401, {"ok": False, "error": "login_required"})
        if method != "GET" and self.headers.get("X-Requested-With") != "geelark":
            return self._send(403, {"ok": False, "error": "missing_header"})            # a form on another site cannot set this

        is_admin = str(user.get("role") or "") == "admin"

        if parts == ["overview"]:
            return self._send(200, {"ok": True, "server_now_ms": int(e.clock().timestamp() * 1000), **app.cached_overview(actor=user)})
        if parts == ["phone_peek"] and method == "GET":
            q_phone = (query.get("phone") or [""])[0]
            res = e.phone_peek(q_phone, actor=user)
            return self._send(200 if res.get("ok") else 404, res)
        if parts == ["schedule_timeline"] and method == "GET":
            t_mode = (query.get("mode") or ["routine"])[0]
            if str(t_mode).lower() != "warmup" and not is_admin:
                return self._forbid(user, "schedule_timeline/routine")
            return self._send(200, e.schedule_timeline(mode=t_mode, actor=user))
        if parts == ["proofs"] and method == "GET":
            q_fn = lambda k, d="": (query.get(k) or [d])[0]
            return self._send(200, e.proof_gallery(
                scope=q_fn("scope", "all"),
                kind=q_fn("kind", "all"),
                phone=q_fn("phone", ""),
                limit=int(q_fn("limit", "36") or 36),
                actor=user,
            ))
        if parts == ["health"]:
            if not is_admin:
                return self._forbid(user, "health")
            return self._send(200, {"ok": True, "report": e.doctor_snapshot(), "progress": e.doctor_progress()})
        if parts == ["config"]:
            return self._send(200, {"ok": True, **app.config(actor=user), "user": user,
                                    "alert_webhook": False if not is_admin else bool(e._webhook_alert_url()),
                                    "agent": e.agent_info(actor=user)})
        if len(parts) == 2 and parts[0] == "docs" and method == "GET":
            return self._serve_docs(parts[1], user)
        if len(parts) == 4 and parts[0] == "artifacts" and parts[1] == "shots" and method == "GET":
            return self._serve_shot(parts[2], parts[3])

        if parts[0:1] == ["users"]:
            if not is_admin:
                return self._forbid(user, "users")
            if parts == ["users"] and method == "GET":
                return self._send(200, {"ok": True, "users": auth.list_users(e.s)})
            if parts == ["users"] and method == "POST":
                b = self._body()
                target_uname = auth.norm_username(b.get("username") or "")
                if target_uname == auth.norm_username(user.get("username") or ""):
                    if not bool(b.get("enabled", True)):
                        return self._send(400, {"ok": False, "error": "self_disable", "detail": "Cannot disable your own active session account."})
                    if str(b.get("role") or "operator").strip().lower() != "admin":
                        return self._send(400, {"ok": False, "error": "self_demote", "detail": "Cannot demote your own active Admin account."})
                res = auth.upsert_user(
                    e.s,
                    username=b.get("username") or "",
                    role=b.get("role") or "operator",
                    password=b.get("password") or "",
                    display_name=b.get("display_name") or "",
                    enabled=bool(b.get("enabled", True)),
                    now_iso=e.now_iso(),
                )
                if res.get("ok"):
                    auth.record_audit(e.s, e.now_iso(), "user_upsert", resource=res["user"]["username"],
                                      detail=f"role={res['user']['role']}, enabled={res['user']['enabled']}",
                                      actor=user, client_ip=self._client_ip())
                return self._send(200 if res.get("ok") else 400, res)
            if len(parts) == 2 and parts[1].isdigit() and method == "DELETE":
                if int(parts[1]) == int(user.get("id") or 0):
                    return self._send(400, {"ok": False, "error": "Cannot delete your own active session account."})
                res = auth.delete_user(e.s, int(parts[1]))
                if res.get("ok"):
                    auth.record_audit(e.s, e.now_iso(), "user_deleted", resource=str(res.get("username")),
                                      actor=user, client_ip=self._client_ip())
                return self._send(200 if res.get("ok") else 400, res)
            return self._send(404, {"ok": False, "error": "not_found"})

        if parts == ["audit"] and method == "GET":
            if not is_admin:
                return self._forbid(user, "audit")
            q_fn = lambda k, d="": (query.get(k) or [d])[0]
            limit = max(1, min(int(q_fn("limit", "100") or 100), 500))
            offset = max(0, int(q_fn("offset", "0") or 0))
            return self._send(200, {"ok": True, **e.list_log("audit_log", limit=limit, offset=offset, q=q_fn("q"))})

        if parts[0:1] == ["chat"]:
            if parts == ["chat", "sessions"] and method == "GET":
                q_str = (query.get("q") or [""])[0]
                return self._send(200, e.list_chat_sessions(q=q_str, actor=user))
            if parts == ["chat", "sessions"] and method == "POST":
                body = self._body()
                created = e.create_chat_session(title=body.get("title") or "", model=body.get("model") or "flash", actor=user)
                if body.get("text"):
                    res = e.send_chat_message(
                        created["session"]["id"], body.get("text"), model=body.get("model"),
                        include_context=body.get("include_context", True), actor=user,
                    )
                    return self._send(200 if res.get("ok") else 400, res)
                return self._send(200, created)
            if parts == ["chat", "sessions", "delete"] and method == "POST":
                return self._send(200, e.delete_chat_sessions(self._body().get("ids") or [], actor=user))
            if len(parts) == 3 and parts[1] == "sessions" and parts[2].isdigit():
                sid = int(parts[2])
                if method == "GET":
                    res = e.get_chat_session(sid, actor=user)
                    return self._send(200 if res.get("ok") else 404, res)
                if method == "DELETE":
                    return self._send(200, e.delete_chat_sessions([sid], actor=user))
            if len(parts) == 4 and parts[1] == "sessions" and parts[2].isdigit() and parts[3] == "send" and method == "POST":
                body = self._body()
                res = e.send_chat_message(
                    int(parts[2]), body.get("text") or "", model=body.get("model"),
                    include_context=body.get("include_context", True), actor=user,
                )
                return self._send(200 if res.get("ok") else 400, res)
            return self._send(404, {"ok": False, "error": "not_found"})
        if parts == ["lookups"]:
            return self._send(200, {"ok": True, **app.lookups(actor=user)})
        if parts == ["settings"]:
            if not is_admin:
                return self._forbid(user, "settings")
            if method == "PUT":
                body = self._body()
                res = app.set_settings(body)
                if res.get("ok"):
                    auth.record_audit(e.s, e.now_iso(), "settings_updated", resource="settings",
                                      detail=", ".join(sorted(body.keys()))[:200], actor=user, client_ip=self._client_ip())
                return self._send(200, res)
            return self._send(200, {"ok": True, "rows": app.settings_rows()})
        if len(parts) == 2 and parts[0] == "log" and method == "GET":
            if not auth.can_access_log(user, parts[1]):
                return self._forbid(user, f"log/{parts[1]}")
            q = lambda k, d="": (query.get(k) or [d])[0]
            limit = max(1, min(int(q("limit", "200") or 200), 1000))
            offset = max(0, int(q("offset", "0") or 0))
            out = e.list_log(parts[1], limit=limit, offset=offset, q=q("q"), status=q("status"), created_by=q("created_by"))
            if parts[1] == "tasks":
                for r in out.get("rows") or []:
                    if not is_admin and str(r.get("device") or "").startswith("cloud:"):
                        r["device"] = r.get("phone") or "cloud"
                    if r.get("params") and ("mail_password" in str(r["params"]) or "site_password" in str(r["params"])):
                        try:
                            p_obj = json.loads(r["params"])
                            if isinstance(p_obj, dict):
                                changed = False
                                for sk in ("mail_password", "site_password"):
                                    if p_obj.get(sk):
                                        p_obj[sk] = "***"
                                        changed = True
                                if changed:
                                    r["params"] = json.dumps(p_obj)
                        except ValueError:
                            pass
            return self._send(200, {"ok": True, **out})
        if len(parts) >= 2 and parts[0] == "table" and parts[1] in EDITABLE:
            table = parts[1]
            if not auth.can_access_table(user, table, write=(method != "GET")):
                return self._forbid(user, f"table/{table}/{method}")
            if len(parts) == 2 and method == "GET":
                rows = e.s.rows(table)
                if table == "phones":
                    for r in rows:
                        r["proxy"] = mask_proxy(r["proxy"])
                elif table in ("trials", "proxies"):
                    for r in rows:
                        if r.get("password"):
                            r["password"] = "***"
                elif table == "handoff":
                    for r in rows:
                        if r.get("temp_password"):
                            r["temp_password"] = "***"
                        if not is_admin and r.get("phone_id"):
                            r["phone_id"] = ""
                elif table == "warmup" and not is_admin:
                    for r in rows:
                        if r.get("phone_id"):
                            r["phone_id"] = ""
                return self._send(200, {"ok": True, "columns": EDITABLE[table], "rows": rows,
                                        "server_now_ms": int(e.clock().timestamp() * 1000)})
            if len(parts) == 2 and method == "POST":
                if not is_admin and table == "warmup":
                    return self._forbid(user, "table/warmup/POST")
                body = self._body()
                if table == "trials":
                    err = auth.check_trial_write_policy(user, body, None)
                    if err:
                        return self._forbid(user, "table/trials/POST", err)
                after = body.pop("after", None)
                if not is_admin and table == "trials":
                    body["created_by"] = user["username"]
                rid = e.s.add_row(table, body, after=int(after) if after else None)
                if table in ("manual", "videos") and user.get("username"):
                    e.s.run(f"UPDATE {table} SET created_by=? WHERE id=?", (user["username"], rid))
                return self._send(200, {"ok": True, "id": rid})
            if len(parts) == 3 and parts[2] == "swap" and method == "POST":
                body = self._body()
                ok = e.s.swap_fields(table, int(body.get("a")), int(body.get("b")), [str(c) for c in body.get("fields") or []])
                return self._send(200, {"ok": bool(ok)})
            if len(parts) == 3 and method == "PUT":
                values = self._body()
                if not is_admin and table == "warmup":
                    values = {k: v for k, v in values.items() if k in auth.OPERATOR_WARMUP_COLS}
                    if not values:
                        return self._forbid(user, f"table/warmup/{parts[2]}", "Operators can only toggle Warmup phones or adjust keywords/count.")
                if table == "trials":
                    existing_tr = e.s.one("SELECT * FROM trials WHERE id=?", (int(parts[2]),))
                    err = auth.check_trial_write_policy(user, values, existing_tr)
                    if err:
                        return self._forbid(user, f"table/trials/{parts[2]}", err)
                if table == "phones" and "***" in str(values.get("proxy", "")):
                    values.pop("proxy")                           # the masked text came back from the page: keep the stored login
                elif table in ("trials", "proxies") and values.get("password") == "***":
                    values.pop("password", None)
                elif table == "handoff" and values.get("temp_password") == "***":
                    values.pop("temp_password", None)
                if table == "videos":
                    e.update_video(int(parts[2]), values)
                elif table == "handoff":
                    e.update_handoff(int(parts[2]), values)
                else:
                    e.s.update_row(table, int(parts[2]), values)
                return self._send(200, {"ok": True})
            if len(parts) == 3 and method == "DELETE":
                if not is_admin and table == "warmup":
                    return self._forbid(user, f"table/warmup/{parts[2]}/DELETE")
                if not is_admin and table == "trials":
                    existing_tr = e.s.one("SELECT * FROM trials WHERE id=?", (int(parts[2]),))
                    err = auth.check_trial_write_policy(user, {}, existing_tr)
                    if err:
                        return self._forbid(user, f"table/trials/{parts[2]}/DELETE", err)
                e.s.delete_row(table, int(parts[2]))
                return self._send(200, {"ok": True})
            if len(parts) == 4 and parts[3] == "move" and method == "POST":
                e.s.move_row(table, int(parts[2]), "up" if self._body().get("direction") == "up" else "down")
                return self._send(200, {"ok": True})
        if len(parts) == 2 and parts[0] == "action" and method == "POST":
            act_name = parts[1]
            if not auth.can_run_action(user, act_name):
                return self._forbid(user, f"action/{act_name}")
            body = self._body()
            res = app.action(act_name, body, actor=user)
            auth.record_audit(e.s, e.now_iso(), f"action:{act_name}", resource=act_name,
                              detail="ok" if res.get("ok") else str(res.get("error") or ""), actor=user, client_ip=self._client_ip())
            return self._send(200, res)
        self._send(404, {"ok": False, "error": "not_found"})


def build_app(db_path, env=None):
    env = env if env is not None else os.environ
    store = Store(db_path)
    engine = Engine(store, env=env)
    password = env.get("DASHBOARD_PASSWORD", "")
    secret = env.get("GEELARK_SHEETS_SECRET") or env.get("DASHBOARD_SECRET", "")
    return App(engine, password, secret, tick_seconds=int(env.get("DASHBOARD_TICK_S", "60") or 60))


class BoundedThreadingHTTPServer(HTTPServer):
    """Bounded worker-pool HTTP server preventing thread/RAM exhaustion under connection bursts."""
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, server_address, RequestHandlerClass, max_workers=24):
        try:
            workers = max(4, min(128, int(max_workers or 24)))
        except (TypeError, ValueError):
            workers = 24
        self._max_workers = workers
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gl-http")
        try:
            super().__init__(server_address, RequestHandlerClass)
        except Exception:
            self._pool.shutdown(wait=False, cancel_futures=True)
            raise

    def process_request_thread(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except CLIENT_DISCONNECT_ERRORS:
            pass
        except Exception:                                         # noqa: BLE001
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)

    def process_request(self, request, client_address):
        try:
            self._pool.submit(self.process_request_thread, request, client_address)
        except RuntimeError:
            self.shutdown_request(request)

    def server_close(self):
        try:
            super().server_close()
        finally:
            self._pool.shutdown(wait=False, cancel_futures=True)


def make_server(app, host="127.0.0.1", port=8787):
    Handler.app = app
    workers = (app.engine.env or {}).get("DASHBOARD_HTTP_WORKERS", 24) if getattr(app, "engine", None) else 24
    return BoundedThreadingHTTPServer((host, port), Handler, max_workers=workers)


def main(argv=None):
    ap = argparse.ArgumentParser(description="GeeLark dashboard")
    ap.add_argument("--host", default=os.environ.get("DASHBOARD_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("DASHBOARD_PORT", "8787")))
    ap.add_argument("--db", default=os.environ.get("DASHBOARD_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "dashboard.db")))
    ap.add_argument("--env-file", default=os.environ.get("DASHBOARD_ENV", DEFAULT_ENV_FILE), help="path to .env file (default: dashboard/.env)")
    ap.add_argument("--no-scheduler", action="store_true", help="do not queue the daily routine or draft comments (for testing)")
    args = ap.parse_args(argv)
    env = dict(os.environ)
    load_dotenv(args.env_file, env)
    if not env.get("DASHBOARD_PASSWORD"):
        if args.host not in ("127.0.0.1", "localhost", "::1"):
            sys.exit("DASHBOARD_PASSWORD must be set when the dashboard listens on a network address.")
        env["DASHBOARD_PASSWORD"] = secrets.token_urlsafe(9)
        print(f"No DASHBOARD_PASSWORD set: this run uses a temporary password: {env['DASHBOARD_PASSWORD']}")
    if not (env.get("GEELARK_SHEETS_SECRET") or env.get("DASHBOARD_SECRET")):
        env["GEELARK_SHEETS_SECRET"] = secrets.token_urlsafe(18)
        print("Note: generated an in-memory GEELARK_SHEETS_SECRET for the integrated local runner.")
    app = build_app(args.db, env)
    if app.runner_secret and len(app.runner_secret) < RUNNER_SECRET_MIN_LEN:
        print(f"Warning: the runner secret is shorter than {RUNNER_SECRET_MIN_LEN} characters. Use a long random one, for example "
              "the output of: python -c \"import secrets; print(secrets.token_urlsafe(32))\"", file=sys.stderr)
    srv = make_server(app, args.host, args.port)
    loop_host = "::1" if args.host == "::1" else "127.0.0.1"
    bound_port = srv.server_address[1]
    app.engine.configure_local_runner(
        f"http://[{loop_host}]:{bound_port}/exec" if ":" in loop_host else f"http://{loop_host}:{bound_port}/exec",
        app.runner_secret,
    )
    app.start_lease_reaper()
    if not args.no_scheduler:
        app.start_scheduler()
    print(f"GeeLark dashboard on http://{args.host}:{bound_port}  (database: {args.db}, runner: {app.engine.runner_mode()})")

    def _graceful_stop(_signum, _frame):
        threading.Thread(target=srv.shutdown, name="sigterm-shutdown", daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _graceful_stop)
    except (ValueError, OSError, AttributeError):
        pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.engine.stop_integrated_runner()
        srv.server_close()


if __name__ == "__main__":
    main()
