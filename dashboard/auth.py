"""Role-based authentication, revocable session tokens, audit logging, and ActionBroker policy (stdlib only)."""

import hashlib
import hmac
import re
import secrets

VALID_ROLES = ("admin", "operator")
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,39}$")

OPERATOR_READ_TABLES = {"videos", "feed", "manual", "warmup", "trials", "handoff"}
OPERATOR_WRITE_TABLES = {"videos", "feed", "manual", "warmup", "trials"}
OPERATOR_WARMUP_COLS = {"enabled", "videos_or_min", "keywords"}
OPERATOR_ALLOWED_LOGS = {"tasks"}

OPERATOR_ALLOWED_ACTIONS = {
    "quick_task",
    "cancel_my_task",
    "queue_manual",
    "queue_videos",
    "draft_videos",
    "preview_feed",
    "queue_feed",
    "queue_trials",
    "trial_prepare_inbox",
    "warmup_sync_phones",
    "warmup_start",
    "warmup_refresh",
    "warmup_cancel",
    "handoff_prep",
    "handoff_otp",
    "handoff_complete",
    "handoff_claim",
    "handoff_resume",
    "handoff_screenshot",
    "phone_screenshot",
    "phone_power_off",
    "preflight",
    "bulk_update",
}

OPERATOR_ALLOWED_CLI = {
    "status",
    "preview-feed",
    "queue-feed",
    "add-manual",
    "queue-manual",
    "quick-task",
    "cancel-my-task",
    "add-video",
    "draft-videos",
    "queue-videos",
    "warmup-sync",
    "warmup-start",
    "warmup-refresh",
    "warmup-cancel",
    "add-trial",
    "queue-trials",
    "handoff-prep",
    "handoff-otp",
    "handoff-complete",
    "handoff-claim",
    "handoff-resume",
    "handoff-screenshot",
    "phone-peek",
    "phone-screenshot",
    "phone-power-off",
    "proof-gallery",
    "preflight",
    "table",
    "log",
}

OPERATOR_PAGES = [
    "workspace",
    "overview",
    "videos",
    "feed",
    "manual",
    "warmup",
    "trials",
    "handoff",
    "guide",
    "start",
]


def actor_role(actor):
    """The actor's role if it is a real one, else "" (no access). A missing user, a missing role or an unknown role never
    counts as Admin: every check below denies it."""
    if not isinstance(actor, dict):
        return ""
    role = str(actor.get("role") or "").strip().lower()
    return role if role in VALID_ROLES else ""


def norm_username(raw):
    return str(raw or "").strip().lower()


def hash_password(password: str) -> str:
    pw_bytes = str(password or "").encode("utf-8")
    salt = secrets.token_bytes(16)
    if hasattr(hashlib, "scrypt"):
        dk = hashlib.scrypt(pw_bytes, salt=salt, n=16384, r=8, p=1, dklen=32)
        return f"scrypt${salt.hex()}${dk.hex()}"
    dk = hashlib.pbkdf2_hmac("sha256", pw_bytes, salt, 310000, dklen=32)
    return f"pbkdf2${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if not password or not stored or "$" not in str(stored):
        return False
    parts = str(stored).split("$")
    if len(parts) != 3:
        return False
    scheme, salt_hex, dk_hex = parts
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
    except ValueError:
        return False
    pw_bytes = str(password).encode("utf-8")
    if scheme == "scrypt" and hasattr(hashlib, "scrypt"):
        got = hashlib.scrypt(pw_bytes, salt=salt, n=16384, r=8, p=1, dklen=len(expected))
        return hmac.compare_digest(got, expected)
    if scheme == "pbkdf2":
        got = hashlib.pbkdf2_hmac("sha256", pw_bytes, salt, 310000, dklen=len(expected))
        return hmac.compare_digest(got, expected)
    return False


def public_user(row):
    if not row:
        return None
    return {
        "id": int(row["id"]),
        "username": str(row["username"]),
        "display_name": str(row.get("display_name") or row["username"]),
        "role": str(row.get("role") or "operator"),
        "enabled": bool(row.get("enabled", 1)),
        "created_at": str(row.get("created_at") or ""),
        "last_login_at": str(row.get("last_login_at") or ""),
    }


def system_admin_actor(username="admin"):
    return {"id": 0, "username": username, "display_name": username, "role": "admin", "enabled": True}


def ensure_bootstrap_users(store, admin_password, env=None, now_iso=""):
    env = env or {}
    admin_name = norm_username(env.get("DASHBOARD_ADMIN_USER") or "admin") or "admin"
    if not USERNAME_RE.match(admin_name):
        admin_name = "admin"
    existing_admin = store.one("SELECT * FROM users WHERE role='admin' ORDER BY id ASC LIMIT 1")
    if not existing_admin and admin_password:
        store.run(
            "INSERT INTO users(username, display_name, role, password_hash, enabled, session_gen, created_at) VALUES(?,?,?,?,1,1,?)",
            (admin_name, "Administrator", "admin", hash_password(admin_password), now_iso),
        )
    op_pw = str(env.get("OPERATOR_PASSWORD") or "").strip()
    if op_pw:
        op_name = norm_username(env.get("DASHBOARD_OPERATOR_USER") or "operator") or "operator"
        if USERNAME_RE.match(op_name) and not store.one("SELECT id FROM users WHERE username=?", (op_name,)):
            store.run(
                "INSERT INTO users(username, display_name, role, password_hash, enabled, session_gen, created_at) VALUES(?,?,?,?,1,1,?)",
                (op_name, "Team Operator", "operator", hash_password(op_pw), now_iso),
            )


def authenticate_user(store, username, password, fallback_admin_pw="", now_iso=""):
    uname = norm_username(username) or "admin"
    if not isinstance(password, str) or not password:
        return None
    row = store.one("SELECT * FROM users WHERE username=?", (uname,))
    if row:
        if not row.get("enabled"):
            return None
        ok = verify_password(password, row.get("password_hash") or "")
        if not ok and row.get("role") == "admin" and uname == "admin" and fallback_admin_pw:
            ok = hmac.compare_digest(password.encode("utf-8"), str(fallback_admin_pw).encode("utf-8"))
        if not ok:
            return None
        if now_iso:
            store.run("UPDATE users SET last_login_at=? WHERE id=?", (now_iso, row["id"]))
            row = dict(row, last_login_at=now_iso)
        return row
    if uname == "admin" and fallback_admin_pw and hmac.compare_digest(password.encode("utf-8"), str(fallback_admin_pw).encode("utf-8")):
        uid = store.run(
            "INSERT INTO users(username, display_name, role, password_hash, enabled, session_gen, created_at, last_login_at) VALUES(?,?,?,?,1,1,?,?)",
            ("admin", "Administrator", "admin", hash_password(password), now_iso, now_iso),
        )
        return store.one("SELECT * FROM users WHERE id=?", (uid,))
    return None


def list_users(store):
    return [public_user(r) for r in store.query("SELECT * FROM users ORDER BY role ASC, username ASC")]


def upsert_user(store, username, role="operator", password="", display_name="", enabled=True, now_iso=""):
    uname = norm_username(username)
    if not USERNAME_RE.match(uname):
        return {"ok": False, "error": "Username must be 2-40 lowercase letters, numbers, dots, hyphens, or underscores."}
    role = str(role or "operator").strip().lower()
    if role not in VALID_ROLES:
        return {"ok": False, "error": "Role must be 'admin' or 'operator'."}
    existing = store.one("SELECT * FROM users WHERE username=?", (uname,))
    disp = str(display_name or (existing or {}).get("display_name") or uname).strip()[:60]
    en_int = 1 if enabled else 0

    if existing:
        if existing["role"] == "admin" and (role != "admin" or not en_int):
            other_admins = store.query(
                "SELECT id FROM users WHERE role='admin' AND enabled=1 AND id!=?", (existing["id"],)
            )
            if not other_admins:
                return {"ok": False, "error": "Cannot disable or demote the last active Admin account."}
        bump = (existing["role"] != role) or (bool(existing["enabled"]) != bool(en_int)) or bool(password)
        pw_hash = existing["password_hash"]
        if password:
            if len(str(password)) < 8:
                return {"ok": False, "error": "Password must be at least 8 characters."}
            pw_hash = hash_password(password)
        new_gen = int(existing.get("session_gen") or 1) + (1 if bump else 0)
        store.run(
            "UPDATE users SET display_name=?, role=?, password_hash=?, enabled=?, session_gen=? WHERE id=?",
            (disp, role, pw_hash, en_int, new_gen, existing["id"]),
        )
        return {"ok": True, "user": public_user(store.one("SELECT * FROM users WHERE id=?", (existing["id"],)))}

    if not password or len(str(password)) < 8:
        return {"ok": False, "error": "New user password must be at least 8 characters."}
    uid = store.run(
        "INSERT INTO users(username, display_name, role, password_hash, enabled, session_gen, created_at) VALUES(?,?,?,?,?,1,?)",
        (uname, disp, role, hash_password(password), en_int, now_iso),
    )
    return {"ok": True, "user": public_user(store.one("SELECT * FROM users WHERE id=?", (uid,)))}


def delete_user(store, user_id):
    row = store.one("SELECT * FROM users WHERE id=?", (int(user_id),))
    if not row:
        return {"ok": False, "error": "not_found"}
    if row["role"] == "admin" and row.get("enabled"):
        other_admins = store.query("SELECT id FROM users WHERE role='admin' AND enabled=1 AND id!=?", (row["id"],))
        if not other_admins:
            return {"ok": False, "error": "Cannot delete the last active Admin account."}
    store.run("DELETE FROM users WHERE id=?", (row["id"],))
    return {"ok": True, "deleted": int(row["id"]), "username": row["username"]}


def record_audit(store, timestamp, event_type, resource="", detail="", actor=None, client_ip="", request_id=""):
    actor = actor or {}
    store.run(
        "INSERT INTO audit_log(timestamp, request_id, user_id, username, role, client_ip, event_type, resource, detail) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (
            str(timestamp or ""),
            str(request_id or "")[:40],
            int(actor.get("id") or 0),
            str(actor.get("username") or "")[:60],
            str(actor.get("role") or "")[:20],
            str(client_ip or "")[:64],
            str(event_type or "")[:60],
            str(resource or "")[:120],
            str(detail or "")[:500],
        ),
    )


def can_access_table(actor, table, write=False):
    role = actor_role(actor)
    if role == "admin":
        return True
    if role != "operator":
        return False
    return table in (OPERATOR_WRITE_TABLES if write else OPERATOR_READ_TABLES)


def can_access_log(actor, log_name):
    role = actor_role(actor)
    if role == "admin":
        return True
    return role == "operator" and log_name in OPERATOR_ALLOWED_LOGS


def can_run_action(actor, action_name):
    role = actor_role(actor)
    if role == "admin":
        return True
    return role == "operator" and action_name in OPERATOR_ALLOWED_ACTIONS


def can_run_cli(actor, cmd, payload=None):
    role = actor_role(actor)
    if role == "admin":
        return True, ""
    if role != "operator":
        return False, "Sign in as an Admin or Operator first."
    if cmd not in OPERATOR_ALLOWED_CLI:
        return False, f"Only Admins can run '{cmd}'. Ask an Admin to update fleet settings, proxies, or schedules."
    payload = payload or {}
    if cmd == "table":
        t = str(payload.get("name") or "").strip().lower()
        if t not in OPERATOR_READ_TABLES:
            return False, f"Only Admins can inspect table '{t}'."
    if cmd == "log":
        ln = str(payload.get("name") or "tasks").strip().lower()
        if ln not in OPERATOR_ALLOWED_LOGS:
            return False, f"Only Admins can inspect '{ln}' logs."
    if cmd == "add-trial":
        mode = str(payload.get("otp_inbox") or "google_sso").strip().lower()
        if mode not in ("", "google_sso", "google", "mail.tm"):
            return False, "Operators can run Google Sign-In or disposable mail.tm trial checks directly; ask an Admin to approve shared IMAP trials."
    return True, ""


def check_trial_write_policy(actor, values, existing_row=None):
    role = actor_role(actor)
    if role == "admin":
        return None
    if role != "operator":
        return "Sign in as an Admin or Operator first."
    if "approved_auth" in (values or {}) and bool(values.get("approved_auth")) and not bool((existing_row or {}).get("approved_auth")):
        return "Only Admins can pre-approve shared IMAP authentication on a Trial row."
    mode = str((values or {}).get("otp_inbox", (existing_row or {}).get("otp_inbox") or "google_sso")).strip().lower()
    approved = bool((existing_row or {}).get("approved_auth"))
    if mode not in ("", "google_sso", "google", "mail.tm") and not approved:
        return "Operators can use Google Sign-In ('google_sso') or disposable 'mail.tm' directly; ask an Admin to approve shared IMAP for this trial."
    return None
