"""Safe, masked command-line bridge for the Antigravity AI Workspace agent (`python -m dashboard.cli <cmd> [json]`).

Standard library only. Loads `dashboard/.env` automatically, operates on `DASHBOARD_DB` (default `dashboard/data/dashboard.db`),
and masks all passwords and proxy credentials before printing JSON to stdout.
"""

import json
import os
import re
import sys

from . import auth
from .store import EDITABLE, Store

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "data", "dashboard.db")
DEFAULT_ENV = os.path.join(HERE, ".env")


def _mask_proxy_text(value):
    text = re.sub(r"^((?:[A-Za-z][A-Za-z0-9+.-]*://)?)[^@/\s]+@", r"\1***@", str(value or ""))
    return re.sub(r"^(\w[\w.-]*:\d+):[^:\s]+:[^:\s]+$", r"\1:***:***", text)


def _mask_row(table, row, is_op=False):
    r = dict(row)
    if table == "phones" and r.get("proxy"):
        r["proxy"] = _mask_proxy_text(r["proxy"])
    if table in ("trials", "proxies") and r.get("password"):
        r["password"] = "***"
    if table == "handoff" and r.get("temp_password"):
        r["temp_password"] = "***"
    if is_op:
        if "phone_id" in r and r["phone_id"]:
            r["phone_id"] = ""
        if "device" in r and str(r.get("device") or "").startswith("cloud:"):
            r["device"] = r.get("phone") or "cloud"
    if table == "tasks" and r.get("params") and ("mail_password" in str(r["params"]) or "site_password" in str(r["params"])):
        try:
            p = json.loads(r["params"])
            if isinstance(p, dict):
                changed = False
                for sk in ("mail_password", "site_password"):
                    if p.get(sk):
                        p[sk] = "***"
                        changed = True
                if changed:
                    r["params"] = json.dumps(p)
        except ValueError:
            pass
    return r


def _scrub_text(text, env):
    out = str(text or "")
    for k in ("GEELARK_API_TOKEN", "GEMINI_API_KEY", "YOUTUBE_API_KEY", "DASHBOARD_PASSWORD", "OPERATOR_PASSWORD",
              "GEELARK_SHEETS_SECRET", "RUN_TOKEN", "OPENROUTER_API_KEY", "VENICE_API_KEY", "TRIAL_IMAP_PASSWORD"):
        val = str(env.get(k) or "").strip()
        if len(val) >= 6:
            out = out.replace(val, "***")
    return out


def execute_cli_command(eng, cmd, args=None, actor=None):
    """Execute a named dashboard operation against `eng` and return a JSON-serializable dict (all secrets masked)."""
    args = args if isinstance(args, dict) else {}
    actor = actor or auth.system_admin_actor()
    is_op = str(actor.get("role") or "admin") == "operator"
    uname = str(actor.get("username") or "")
    cmd = str(cmd or "status").strip().lower().replace("_", "-")

    allowed, reason = auth.can_run_cli(actor, cmd, args)
    if not allowed:
        auth.record_audit(eng.s, eng.now_iso(), "cli_denied", resource=cmd, detail=reason, actor=actor)
        return {"ok": False, "error": "forbidden_role", "detail": reason}

    if cmd in ("status", "overview"):
        ov = eng.overview(actor=actor)
        hl = None if is_op else eng.doctor_snapshot()
        handoffs = [_mask_row("handoff", r, is_op=is_op) for r in eng.s.rows("handoff") if not r.get("done")][:10]
        trials = [_mask_row("trials", r, is_op=is_op) for r in eng.s.rows("trials")][:15]
        warmups = [_mask_row("warmup", r, is_op=is_op) for r in eng.s.rows("warmup") if str(r.get("status") or "") in ("Waiting", "In progress")][:15]
        pending = eng.s.query("SELECT COUNT(*) AS n FROM tasks WHERE status IN ('pending','')")[0]["n"]
        running = eng.s.query("SELECT COUNT(*) AS n FROM tasks WHERE status='running'")[0]["n"]
        out = {
            "ok": True,
            "overview": ov,
            "queue": {"pending": pending, "running": running},
            "open_handoffs": handoffs,
            "trials": trials,
            "active_warmups": warmups,
            "available_tasks": [r["name"] for r in eng.s.rows("library") if r.get("name")],
            "available_playbooks": sorted({r["playbook"] for r in eng.s.rows("playbooks") if r.get("playbook")}),
        }
        if not is_op:
            out["health"] = {
                "checked_at": (hl or {}).get("checked_at"),
                "api_status": (hl or {}).get("api_status"),
                "api_detail": (hl or {}).get("api_detail"),
                "summary": (hl or {}).get("summary"),
            } if hl else None
        return out

    if cmd in ("health", "doctor-check"):
        return eng.run_health_doctor(auto_heal=False)
    if cmd in ("heal", "doctor-heal"):
        return eng.run_health_doctor(auto_heal=True)
    if cmd == "sync-proxies":
        return eng.sync_geelark_proxies()

    if cmd == "pause":
        eng.s.set_setting("paused", "TRUE")
        return {"ok": True, "paused": True}
    if cmd == "resume":
        eng.s.set_setting("paused", "FALSE")
        return {"ok": True, "paused": False}
    if cmd == "cancel-pending":
        n = eng.s.query("SELECT COUNT(*) AS n FROM tasks WHERE status IN ('pending','')")[0]["n"]
        eng.s.run("UPDATE tasks SET status='expired', result='cancelled from AI Workspace' WHERE status IN ('pending','')")
        return {"ok": True, "cancelled": n}

    if cmd in ("queue-routine", "enqueue-routine"):
        return eng.enqueue_now({"dry_run": bool(args.get("dry_run")), "force": bool(args.get("force", True))})
    if cmd == "preview-feed":
        return {"ok": True, **eng.plan_feed(batch=eng.today())}
    if cmd == "queue-feed":
        eff_hold = False if is_op else bool(args.get("hold_others", False))
        return eng.queue_feed(dry_run=bool(args.get("dry_run")), hold_others=eff_hold, run=bool(args.get("run")), actor=actor)

    if cmd == "quick-task":
        return eng.quick_task(
            actor=actor,
            phone=args.get("phone"),
            task=args.get("task"),
            value=args.get("value") or "",
            duration_s=args.get("duration_s") or "",
            account=args.get("account") or "",
            note=args.get("note") or "Queued via AI Workspace",
            run=bool(args.get("run", True)),
        )
    if cmd == "cancel-my-task":
        return eng.cancel_my_task(actor, args.get("task_id") or "")

    if cmd == "add-manual":
        phone = str(args.get("phone") or "").strip()
        task = str(args.get("task") or "").strip()
        if not phone or not task:
            return {"ok": False, "error": "phone and task are required"}
        rid = eng.s.add_row("manual", {
            "queue": True,
            "phone": phone,
            "task": task,
            "value": str(args.get("value") or ""),
            "duration_s": str(args.get("duration_s") or ""),
            "account": str(args.get("account") or ""),
            "note": str(args.get("note") or "Added via AI Workspace"),
        })
        if uname:
            eng.s.run("UPDATE manual SET created_by=? WHERE id=?", (uname, rid))
        out = {"ok": True, "manual_id": rid}
        if args.get("queue_now", True):
            eff_hold = False if is_op else bool(args.get("hold_others", False))
            out["queue_result"] = eng.queue_manual(dry_run=bool(args.get("dry_run")), hold_others=eff_hold, actor=actor)
        return out

    if cmd == "queue-manual":
        eff_hold = False if is_op else bool(args.get("hold_others", False))
        return eng.queue_manual(dry_run=bool(args.get("dry_run")), hold_others=eff_hold, actor=actor)

    if cmd == "add-video":
        phone = str(args.get("phone") or "").strip()
        video_link = str(args.get("video_link") or args.get("url") or "").strip()
        action = str(args.get("action") or "like").strip().lower()
        if not phone or not video_link:
            return {"ok": False, "error": "phone and video_link are required"}
        comment = str(args.get("comment") or "").strip()
        status = "approved" if (args.get("approve") or (action == "like") or bool(comment)) else ""
        rid = eng.s.add_row("videos", {
            "enabled": True,
            "phone": phone,
            "action": action,
            "video_link": video_link,
            "comment": comment,
            "status": status,
            "note": "your own comment" if comment else "",
            "account": str(args.get("account") or ""),
        })
        if uname:
            eng.s.run("UPDATE videos SET created_by=? WHERE id=?", (uname, rid))
        out = {"ok": True, "video_id": rid}
        if args.get("draft_now") and not comment and "comment" in action:
            out["draft_result"] = eng.draft_videos()
        if args.get("queue_now"):
            eff_hold = False if is_op else bool(args.get("hold_others", False))
            out["queue_result"] = eng.queue_videos(dry_run=bool(args.get("dry_run")), hold_others=eff_hold, actor=actor)
        return out

    if cmd == "draft-videos":
        return {"ok": True, "result": eng.draft_videos()}
    if cmd == "queue-videos":
        eff_hold = False if is_op else bool(args.get("hold_others", False))
        return eng.queue_videos(dry_run=bool(args.get("dry_run")), hold_others=eff_hold, actor=actor)

    if cmd == "warmup-sync":
        return eng.warmup_sync_phones(mode=args.get("persona_mode"))
    if cmd == "warmup-start":
        return eng.warmup_start({
            "platform": args.get("platform") or "YouTube",
            "persona_mode": args.get("persona_mode"),
            "phones": args.get("phones"),
        })
    if cmd == "warmup-refresh":
        return eng.warmup_refresh()
    if cmd == "warmup-cancel":
        return eng.warmup_cancel()

    if cmd == "add-trial":
        phone = str(args.get("phone") or "").strip()
        offer_url = str(args.get("offer_url") or args.get("url") or "").strip()
        if not phone or not offer_url:
            return {"ok": False, "error": "phone and offer_url are required"}
        inbox_mode = str(args.get("otp_inbox") or "google_sso").strip() or "google_sso"
        if is_op and inbox_mode.lower() not in ("google_sso", "google", "mail.tm"):
            inbox_mode = "google_sso"
        rid = eng.s.add_row("trials", {
            "enabled": True,
            "phone": phone,
            "app": str(args.get("app") or "Trial QA"),
            "offer_url": offer_url,
            "account_email": str(args.get("account_email") or ""),
            "password": "",
            "otp_inbox": inbox_mode,
            "success_text": str(args.get("success_text") or "Welcome | Get Started | Dashboard | Home"),
            "expires_in_days": str(args.get("expires_in_days") or "14"),
            "created_by": uname,
        })
        out = {"ok": True, "trial_id": rid}
        if args.get("prepare_inbox") and not args.get("queue_now", True):
            out["inbox"] = eng.trial_prepare_inbox(rid)
        if args.get("queue_now", True):
            eff_hold = False if is_op else bool(args.get("hold_others", False))
            out["queue_result"] = eng.queue_trials(dry_run=bool(args.get("dry_run")), force=True, hold_others=eff_hold, actor=actor)
        return out

    if cmd == "queue-trials":
        eff_hold = False if is_op else bool(args.get("hold_others", False))
        return eng.queue_trials(dry_run=bool(args.get("dry_run")), force=bool(args.get("force", True)), hold_others=eff_hold, actor=actor)

    if cmd == "readiness":
        labels = [str(x) for x in args.get("labels")] if isinstance(args.get("labels"), list) else []
        if not labels:
            labels = [r["label"] for r in eng.s.rows("phones") if r["enabled"] and r["label"] and str(r["group"]).lower() != "hold"]
        return eng.queue_readiness(labels, fix_keyboard=bool(args.get("fix_keyboard")))

    if cmd == "queue-weekly-qa":
        return eng.queue_weekly_qa(count=args.get("count"))
    if cmd == "handoff-prep":
        return eng.handoff_prep(int(args.get("id") or 0))
    if cmd == "handoff-otp":
        return eng.handoff_otp(int(args.get("id") or 0))
    if cmd == "handoff-claim":
        return eng.handoff_claim(int(args.get("id") or 0), actor=actor)
    if cmd == "handoff-resume":
        return eng.handoff_resume(int(args.get("id") or 0), actor=actor)
    if cmd == "handoff-screenshot":
        return eng.handoff_screenshot(int(args.get("id") or 0), actor=actor)
    if cmd == "handoff-complete":
        return eng.handoff_complete(int(args.get("id") or 0), actor=actor)

    if cmd == "phone-peek":
        return eng.phone_peek(args.get("phone") or "", actor=actor)
    if cmd == "phone-screenshot":
        return eng.phone_screenshot(args.get("phone") or "", actor=actor)
    if cmd == "phone-power-off":
        return eng.phone_power_off(args.get("phone") or "", actor=actor)
    if cmd == "proof-gallery":
        return eng.proof_gallery(
            scope=args.get("scope") or "all",
            kind=args.get("kind") or "all",
            phone=args.get("phone") or "",
            limit=int(args.get("limit") or 24),
            actor=actor,
        )
    if cmd == "preflight":
        return eng.preflight_impact(args, actor=actor)

    if cmd == "users-list":
        return {"ok": True, "users": auth.list_users(eng.s)}
    if cmd in ("users-create", "users-upsert"):
        res = auth.upsert_user(
            eng.s,
            username=args.get("username") or "",
            role=args.get("role") or "operator",
            password=args.get("password") or "",
            display_name=args.get("display_name") or "",
            enabled=bool(args.get("enabled", True)),
            now_iso=eng.now_iso(),
        )
        if res.get("ok"):
            auth.record_audit(eng.s, eng.now_iso(), "user_upsert", resource=res["user"]["username"], detail=f"role={res['user']['role']}", actor=actor)
        return res
    if cmd == "users-reset-password":
        row = eng.s.one("SELECT * FROM users WHERE username=?", (auth.norm_username(args.get("username")),))
        if not row:
            return {"ok": False, "error": "user_not_found"}
        res = auth.upsert_user(eng.s, username=row["username"], role=row["role"], password=args.get("password") or "",
                               display_name=row["display_name"], enabled=bool(row["enabled"]), now_iso=eng.now_iso())
        if res.get("ok"):
            auth.record_audit(eng.s, eng.now_iso(), "user_password_reset", resource=row["username"], actor=actor)
        return res
    if cmd == "users-set-role":
        row = eng.s.one("SELECT * FROM users WHERE username=?", (auth.norm_username(args.get("username")),))
        if not row:
            return {"ok": False, "error": "user_not_found"}
        res = auth.upsert_user(eng.s, username=row["username"], role=args.get("role") or "operator",
                               display_name=row["display_name"], enabled=bool(row["enabled"]), now_iso=eng.now_iso())
        if res.get("ok"):
            auth.record_audit(eng.s, eng.now_iso(), "user_role_change", resource=row["username"], detail=str(args.get("role")), actor=actor)
        return res
    if cmd == "users-disable":
        row = eng.s.one("SELECT * FROM users WHERE username=?", (auth.norm_username(args.get("username")),))
        if not row:
            return {"ok": False, "error": "user_not_found"}
        res = auth.upsert_user(eng.s, username=row["username"], role=row["role"],
                               display_name=row["display_name"], enabled=False, now_iso=eng.now_iso())
        if res.get("ok"):
            auth.record_audit(eng.s, eng.now_iso(), "user_disabled", resource=row["username"], actor=actor)
        return res
    if cmd == "users-delete":
        res = auth.delete_user(eng.s, int(args.get("id") or 0))
        if res.get("ok"):
            auth.record_audit(eng.s, eng.now_iso(), "user_deleted", resource=str(res.get("username")), actor=actor)
        return res

    if cmd == "table":
        t = str(args.get("name") or "").strip().lower()
        if t not in EDITABLE:
            return {"ok": False, "error": f"unknown table {t!r}; valid: {', '.join(EDITABLE)}"}
        limit = max(1, min(int(args.get("limit") or 50), 300))
        rows = [_mask_row(t, r, is_op=is_op) for r in eng.s.rows(t)]
        return {"ok": True, "table": t, "total": len(rows), "rows": rows[:limit]}

    if cmd == "add-row":
        t = str(args.get("table") or "").strip().lower()
        if t not in EDITABLE:
            return {"ok": False, "error": f"unknown table {t!r}"}
        vals = dict(args.get("values") or {})
        return {"ok": True, "id": eng.s.add_row(t, vals)}

    if cmd == "update-row":
        t = str(args.get("table") or "").strip().lower()
        rid = int(args.get("id") or 0)
        if t not in EDITABLE or not rid:
            return {"ok": False, "error": "valid table and id are required"}
        vals = dict(args.get("values") or {})
        for secret_col in ("password", "temp_password", "proxy"):
            if vals.get(secret_col) == "***" or "***" in str(vals.get(secret_col) or ""):
                vals.pop(secret_col, None)
        if t == "videos":
            eng.update_video(rid, vals)
        elif t == "handoff":
            eng.update_handoff(rid, vals)
        else:
            eng.s.update_row(t, rid, vals)
        return {"ok": True, "updated": rid}

    if cmd == "delete-row":
        t = str(args.get("table") or "").strip().lower()
        rid = int(args.get("id") or 0)
        if t not in EDITABLE or not rid:
            return {"ok": False, "error": "valid table and id are required"}
        eng.s.delete_row(t, rid)
        return {"ok": True, "deleted": rid}

    if cmd == "log":
        name = str(args.get("name") or "reports").strip().lower()
        limit = max(1, min(int(args.get("limit") or 25), 200))
        res = eng.list_log(name, limit=limit, offset=int(args.get("offset") or 0), q=str(args.get("q") or ""),
                           status=str(args.get("status") or ""), created_by=str(args.get("created_by") or ""))
        res["rows"] = [_mask_row(name, r, is_op=is_op) for r in (res.get("rows") or [])]
        return {"ok": True, **res}

    if cmd == "set-settings":
        known = {r["key"] for r in eng.s.settings_rows()}
        updated = []
        for k, v in args.items():
            if k in known:
                if isinstance(v, bool):
                    v = "TRUE" if v else "FALSE"
                eng.s.set_setting(k, str(v))
                updated.append(k)
        return {"ok": True, "updated": updated}

    return {"ok": False, "error": f"unknown command {cmd!r}"}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    actor_user = "admin"
    actor_role = "admin"
    while len(argv) >= 2 and argv[0] in ("--actor", "--role"):
        flag, val = argv[0], argv[1]
        argv = argv[2:]
        if flag == "--actor":
            actor_user = auth.norm_username(val) or "admin"
        elif flag == "--role":
            actor_role = str(val or "admin").strip().lower()
    cmd = argv[0] if argv else "status"
    raw_json = argv[1] if len(argv) > 1 else "{}"
    try:
        args = json.loads(raw_json) if raw_json else {}
    except ValueError as e:
        sys.stdout.write(json.dumps({"ok": False, "error": f"invalid JSON argument: {e}"}) + "\n")
        return 1

    from .engine import Engine
    from .server import load_dotenv

    env = dict(os.environ)
    env_file = os.environ.get("DASHBOARD_ENV") or DEFAULT_ENV
    if not os.path.isfile(env_file) and os.path.isfile("/etc/geelark-dashboard.env"):
        env_file = "/etc/geelark-dashboard.env"
    load_dotenv(env_file, env)
    db_path = env.get("DASHBOARD_DB") or DEFAULT_DB
    store = Store(db_path)
    try:
        eng = Engine(store, env=env)
        actor = {"id": 0, "username": actor_user, "display_name": actor_user, "role": actor_role if actor_role in auth.VALID_ROLES else "operator"}
        res = execute_cli_command(eng, cmd, args, actor=actor)
        out_text = _scrub_text(json.dumps(res, ensure_ascii=False, indent=2), env)
        sys.stdout.write(out_text + "\n")
        return 0 if res.get("ok", True) else 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
