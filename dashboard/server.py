"""HTTP server for the dashboard (standard library only).

* POST /exec (or /)  - the runner's requests, authenticated by the shared secret in the JSON body, exactly like the Apps Script.
* /api/...           - the web UI's JSON API, behind a login (password -> signed, HttpOnly session cookie).
* everything else    - the static single-page UI in dashboard/static.

Put it behind HTTPS (Caddy, nginx or a platform's proxy): the runner refuses plain http for anything but a local test.
"""

import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import drafting
from .features import PERSONA_SLOTS
from .timeutil import valid_tz
from .engine import Engine
from .store import EDITABLE, Store

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
DEFAULT_ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
SESSION_DAYS = 7
MAX_BODY = 2 * 1024 * 1024
VERSION = "1.0"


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

    # -- login --------------------------------------------------------------------------------------------------------
    def make_session(self):
        exp = str(int(time.time()) + SESSION_DAYS * 86400)
        return exp + "." + hmac.new(self.key, exp.encode(), hashlib.sha256).hexdigest()

    def valid_session(self, cookie):
        try:
            exp, sig = str(cookie).split(".", 1)
            good = hmac.new(self.key, exp.encode(), hashlib.sha256).hexdigest()
            return hmac.compare_digest(sig, good) and int(exp) > time.time()
        except (ValueError, TypeError):
            return False

    def check_password(self, ip, password):
        now = time.time()
        with self._fails_lock:
            for key in [k for k, v in self._fails.items() if not v or now - v[-1] >= 60]:
                del self._fails[key]                              # forget old addresses, so the table cannot grow forever
            recent = [t for t in self._fails.get(ip, []) if now - t < 60]
            if len(recent) >= 5:
                return None                                       # too many tries: locked for a minute
            ok = bool(self.password) and isinstance(password, str) and \
                hmac.compare_digest(password.encode("utf-8"), self.password.encode("utf-8"))
            if not ok:
                recent.append(now)
            if recent:
                self._fails[ip] = recent
            return ok

    def runner_ok(self, secret):
        return bool(self.runner_secret) and hmac.compare_digest(str(secret or ""), self.runner_secret)

    # -- the scheduler (the Apps Script's 5-minute trigger) -----------------------------------------------------------------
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

    # -- API ---------------------------------------------------------------------------------------------------------------
    def config(self):
        env = self.engine.env
        return {"version": VERSION, "gemini_key": bool(env.get("GEMINI_API_KEY")), "youtube_key": bool(env.get("YOUTUBE_API_KEY")),
                "geelark_token": bool(self.engine._geelark_cred()),
                "run_trigger": bool(env.get("RUN_URL") and env.get("RUN_TOKEN")), "runner_secret": bool(self.runner_secret),
                "timezone": str(self.engine.tz())}

    def lookups(self):
        e = self.engine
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
        for r in e.s.rows("personas"):
            if not r.get("created"):
                continue
            for cand in (r.get("channel_name"), r.get("handle")):
                c = str(cand or "").strip()
                if c and c not in acc_seen:
                    acc_seen.add(c)
                    accounts.append(c)
        return {"phones": phones, "groups": groups, "targets": phones + groups, "tasks": [r["name"] for r in lib if r["name"]],
                "playbooks": pbs, "actions": e.allowed, "categories": sorted({r["category"] for r in lib if r["category"]}),
                "accounts": accounts, "persona_slots": list(PERSONA_SLOTS),
                "warmup_modes": ["Active on Phone", "Rotate Created"] + list(PERSONA_SLOTS),
                "warmup_platforms": ["YouTube", "TikTok"],
                "trial_statuses": ["", "queued", "active", "expired", "cancelled", "failed", "skipped"],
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

    def action(self, name, body):
        e = self.engine
        if name == "enqueue_routine":
            return e.enqueue_now({"dry_run": body.get("dry_run"), "force": body.get("force", True)})
        if name == "queue_manual":
            if body.get("run") and not body.get("dry_run"):
                return e.queue_and_run("manual")
            return e.queue_manual(dry_run=bool(body.get("dry_run")), hold_others=bool(body.get("hold_others", True)))
        if name == "queue_videos":
            if body.get("run") and not body.get("dry_run"):
                return e.queue_and_run("videos")
            return e.queue_videos(dry_run=bool(body.get("dry_run")), hold_others=bool(body.get("hold_others", True)))
        if name == "draft_videos":
            return {"ok": True, "result": e.draft_videos()}
        if name == "run_routine":
            return e.fire_routine()
        if name == "readiness":
            labels = [str(x) for x in body.get("labels")] if isinstance(body.get("labels"), list) else []
            if not labels:
                labels = [r["label"] for r in e.s.rows("phones") if r["enabled"] and r["label"] and str(r["group"]).lower() != "hold"]
            res = e.queue_readiness(labels, fix_keyboard=bool(body.get("fix_keyboard")))
            if res.get("ok") and body.get("run"):
                res["fire"] = e.fire_routine()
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
            return e.queue_feed(dry_run=bool(body.get("dry_run")), hold_others=bool(body.get("hold_others", False)), run=bool(body.get("run")))
        if name == "queue_trials":
            return e.queue_trials(dry_run=bool(body.get("dry_run")), hold_others=bool(body.get("hold_others", True)),
                                  force=bool(body.get("force", True)), run=bool(body.get("run")))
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
        if name == "handoff_complete":
            return e.handoff_complete(int(body.get("id") or 0))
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
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        if content_type.startswith("text/html"):
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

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

    def _authed(self):
        return self.app.valid_session(self._cookie("gl_session"))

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
        if not self.app.runner_ok(body.get("secret")):
            return self._send(200, {"ok": False, "error": "unauthorized"})     # same shape the Apps Script gave
        self._send(200, self.app.engine.handle_runner(body))

    def _static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        if rel.startswith("static/"):
            rel = rel[len("static/"):]
        full = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not (full == STATIC_DIR or full.startswith(STATIC_DIR + os.sep)) or not os.path.isfile(full):
            full = os.path.join(STATIC_DIR, "index.html")         # single-page app: unknown paths show the app
            if not os.path.isfile(full):
                return self._send(404, {"ok": False, "error": "ui_not_built"})
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    # -- the UI's API -----------------------------------------------------------------------------------------------------
    def _api(self, method, path, query):
        app, e = self.app, self.app.engine
        parts = [p for p in path[len("/api/"):].split("/") if p]
        if parts == ["login"] and method == "POST":
            ip = self._client_ip()
            ok = app.check_password(ip, self._body().get("password", ""))
            if ok is None:
                return self._send(429, {"ok": False, "error": "too_many_tries"})
            if not ok:
                time.sleep(0.4)
                return self._send(401, {"ok": False, "error": "wrong_password"})
            cookie = f"gl_session={app.make_session()}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_DAYS * 86400}"
            if self._secure():
                cookie += "; Secure"
            return self._send(200, {"ok": True}, headers={"Set-Cookie": cookie})
        if parts == ["logout"] and method == "POST":
            return self._send(200, {"ok": True}, headers={"Set-Cookie": "gl_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
        if parts == ["me"]:
            return self._send(200, {"ok": True, "logged_in": self._authed()})
        if not self._authed():
            return self._send(401, {"ok": False, "error": "login_required"})
        if method != "GET" and self.headers.get("X-Requested-With") != "geelark":
            return self._send(403, {"ok": False, "error": "missing_header"})            # a form on another site cannot set this

        if parts == ["overview"]:
            return self._send(200, {"ok": True, **e.overview()})
        if parts == ["config"]:
            return self._send(200, {"ok": True, **app.config()})
        if parts == ["lookups"]:
            return self._send(200, {"ok": True, **app.lookups()})
        if parts == ["settings"]:
            if method == "PUT":
                return self._send(200, app.set_settings(self._body()))
            return self._send(200, {"ok": True, "rows": app.settings_rows()})
        if len(parts) == 2 and parts[0] == "log" and method == "GET":
            q = lambda k, d="": (query.get(k) or [d])[0]
            limit = max(1, min(int(q("limit", "200") or 200), 1000))
            offset = max(0, int(q("offset", "0") or 0))
            return self._send(200, {"ok": True, **e.list_log(parts[1], limit=limit, offset=offset, q=q("q"), status=q("status"))})
        if len(parts) >= 2 and parts[0] == "table" and parts[1] in EDITABLE:
            table = parts[1]
            if len(parts) == 2 and method == "GET":
                rows = e.s.rows(table)
                if table == "phones":
                    for r in rows:
                        r["proxy"] = mask_proxy(r["proxy"])
                elif table == "trials":
                    for r in rows:
                        if r.get("password"):
                            r["password"] = "***"
                elif table == "handoff":
                    for r in rows:
                        if r.get("temp_password"):
                            r["temp_password"] = "***"
                return self._send(200, {"ok": True, "columns": EDITABLE[table], "rows": rows})
            if len(parts) == 2 and method == "POST":
                body = self._body()
                after = body.pop("after", None)
                return self._send(200, {"ok": True, "id": e.s.add_row(table, body, after=int(after) if after else None)})
            if len(parts) == 3 and parts[2] == "swap" and method == "POST":
                body = self._body()
                ok = e.s.swap_fields(table, int(body.get("a")), int(body.get("b")), [str(c) for c in body.get("fields") or []])
                return self._send(200, {"ok": bool(ok)})
            if len(parts) == 3 and method == "PUT":
                values = self._body()
                if table == "phones" and "***" in str(values.get("proxy", "")):
                    values.pop("proxy")                           # the masked text came back from the page: keep the stored login
                elif table == "trials" and values.get("password") == "***":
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
                e.s.delete_row(table, int(parts[2]))
                return self._send(200, {"ok": True})
            if len(parts) == 4 and parts[3] == "move" and method == "POST":
                e.s.move_row(table, int(parts[2]), "up" if self._body().get("direction") == "up" else "down")
                return self._send(200, {"ok": True})
        if len(parts) == 2 and parts[0] == "action" and method == "POST":
            return self._send(200, app.action(parts[1], self._body()))
        self._send(404, {"ok": False, "error": "not_found"})


def build_app(db_path, env=None):
    env = env if env is not None else os.environ
    store = Store(db_path)
    engine = Engine(store, env=env)
    password = env.get("DASHBOARD_PASSWORD", "")
    secret = env.get("GEELARK_SHEETS_SECRET") or env.get("DASHBOARD_SECRET", "")
    return App(engine, password, secret, tick_seconds=int(env.get("DASHBOARD_TICK_S", "60") or 60))


def make_server(app, host="127.0.0.1", port=8787):
    Handler.app = app
    return ThreadingHTTPServer((host, port), Handler)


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
        print("Note: no GEELARK_SHEETS_SECRET set, so the runner cannot connect yet (the web UI works).")
    app = build_app(args.db, env)
    if not args.no_scheduler:
        app.start_scheduler()
    srv = make_server(app, args.host, args.port)
    print(f"GeeLark dashboard on http://{args.host}:{args.port}  (database: {args.db})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
