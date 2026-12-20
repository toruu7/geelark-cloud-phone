"""Antigravity AI Agent backend for the Seto-style AI Workspace chat (standard library only).

Connects directly to the running local Antigravity Language Server (`ConversationService` over Connect HTTP+JSON using
`ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN`) and streams live reasoning, tool calls, and responses from
`<ANTIGRAVITY_APP_DATA_DIR>/brain/<conversation-id>/.system_generated/logs/transcript.jsonl`.

Inside each turn, Antigravity can execute real dashboard & fleet commands via `python -m dashboard.cli <cmd> '<json>'`,
`geelark-cli`, or the GeeLark MCP tools. If the dashboard is ever hosted on a remote VPS without a local Antigravity LS,
it falls back gracefully to Gemini JSON tool-dispatch over `dashboard.cli.execute_cli_command`.
"""

import json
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

from . import auth
from . import cli as dash_cli
from . import drafting as D
from .timeutil import iso, parse_iso

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, ".."))
VALID_MODELS = ("flash", "pro", "flash_lite")
CHAT_TURN_TIMEOUT_S = 240
OPERATOR_MAX_CONCURRENT_CHATS = 2
OPERATOR_DAILY_TURN_LIMIT = 50

OPERATOR_CLI_REFERENCE = """Allowed Operator commands (strictly scoped; no raw shell, proxy, fleet settings, or cost logs):
- `status` `{}` -> live overview, daily minute budget, open handoffs, trials, active warmups, library tasks
- `quick-task` `{"phone": "P01", "task": "Watch YouTube video", "value": "https://...", "duration_s": "90", "account": "", "run": true}`
- `cancel-my-task` `{"task_id": "2026-..."}` -> cancel a pending task queued by this operator
- `add-video` `{"phone": "P01", "action": "like|comment|like+comment", "video_link": "https://...", "comment": "", "draft_now": true, "queue_now": false}`
- `draft-videos` `{}` / `queue-videos` `{"dry_run": false}`
- `preview-feed` `{}` / `queue-feed` `{"dry_run": false, "run": true}`
- `warmup-sync` `{"persona_mode": "Active on Phone"}`
- `warmup-start` `{"platform": "YouTube|TikTok", "phones": ["P01", "P03"], "persona_mode": "Active on Phone"}`
- `warmup-refresh` `{}` / `warmup-cancel` `{}`
- `add-trial` `{"phone": "P01", "app": "Zoho CRM", "offer_url": "https://...", "otp_inbox": "google_sso", "success_text": "Welcome | Get Started | Dashboard | Home", "queue_now": true}` (defaults to Sign in with Google + CAPTCHA Handoff)
- `queue-trials` `{"dry_run": false, "force": true}`
- `handoff-claim` `{"id": 1}` / `handoff-resume` `{"id": 1}` (resume trial after human solved CAPTCHA) / `handoff-screenshot` `{"id": 1}` / `handoff-prep` `{"id": 1}` / `handoff-otp` `{"id": 1}` / `handoff-complete` `{"id": 1}`
- `table` `{"name": "videos|feed|manual|warmup|trials|handoff", "limit": 30}`
- `log` `{"name": "tasks", "limit": 20, "q": "", "status": ""}`"""

CLI_REFERENCE = """Available `dashboard.cli` commands (run from the repo root):
- `status` `{}` -> full overview, queue counts, health doctor summary, open handoffs, trials, active warmups, library tasks
- `health` `{}` -> run Fleet Health Doctor check (plan/balance, proxy reachability, IP collisions)
- `heal` `{}` -> run Fleet Health Doctor and auto-swap dead/colliding proxies on stopped phones from spare pool
- `sync-proxies` `{}` -> import saved proxies from GeeLark into spare pool
- `pause` `{}` / `resume` `{}` -> emergency pause or resume all automation
- `cancel-pending` `{}` -> cancel all waiting tasks in the queue
- `queue-routine` `{"dry_run": false, "force": true}` -> preview or queue the daily Routine
- `preview-feed` `{}` / `queue-feed` `{"dry_run": false, "hold_others": false}` -> preview or queue randomised daily Feed
- `add-manual` `{"phone": "P01", "task": "Watch YouTube video", "value": "https://...", "duration_s": "90", "account": "", "queue_now": true}`
- `queue-manual` `{"dry_run": false, "hold_others": true}`
- `add-video` `{"phone": "P01", "action": "like|comment|like+comment", "video_link": "https://...", "comment": "", "draft_now": true, "queue_now": false}`
- `draft-videos` `{}` / `queue-videos` `{"dry_run": false, "hold_others": true}`
- `warmup-sync` `{"persona_mode": "Active on Phone"}`
- `warmup-start` `{"platform": "YouTube|TikTok", "phones": ["P01", "P03"]}`
- `warmup-refresh` `{}` / `warmup-cancel` `{}`
- `add-trial` `{"phone": "P01", "app": "Zoho CRM", "offer_url": "https://...", "otp_inbox": "google_sso", "success_text": "Welcome | Get Started | Dashboard | Home", "queue_now": true}`
- `queue-trials` `{"dry_run": false, "force": true}`
- `readiness` `{"labels": ["P01"], "fix_keyboard": false}`
- `phone-peek` `{"phone": "P01"}` / `phone-screenshot` `{"phone": "P01"}` / `phone-power-off` `{"phone": "P01"}`
- `proof-gallery` `{"scope": "all|today", "kind": "all|engagement|trial|warmup|handoff|check", "phone": ""}`
- `queue-weekly-qa` `{"count": 1}` / `handoff-claim` `{"id": 1}` / `handoff-resume` `{"id": 1}` / `handoff-screenshot` `{"id": 1}` / `handoff-prep` `{"id": 1}` / `handoff-otp` `{"id": 1}` / `handoff-complete` `{"id": 1}`
- `table` `{"name": "phones|personas|warmup|trials|handoff|videos|manual|routine|feed|qa_targets|proxies|library|playbooks", "limit": 40}`
- `add-row` `{"table": "...", "values": {...}}` / `update-row` `{"table": "...", "id": 1, "values": {...}}` / `delete-row` `{"table": "...", "id": 1}`
- `log` `{"name": "tasks|reports|runs|costs|phone_report", "limit": 20, "q": "", "status": ""}`
- `set-settings` `{"key": "value"}`"""


def _auto_title(text):
    clean = re.sub(r"\s+", " ", str(text or "").strip())
    clean = re.sub(r"^[#>*\-\s]+", "", clean)
    if not clean:
        return "New command"
    words = clean.split(" ")
    short = " ".join(words[:6])
    return (short[:44] + "...") if len(short) > 47 else short


def _extract_tool_label(tc):
    name = str(tc.get("name") or "tool")
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    if name == "run_command":
        summary = str(args.get("toolSummary") or "").strip().strip('"')
        cmd = str(args.get("CommandLine") or "").strip()
        m = re.search(r"dashboard\.cli\s+([A-Za-z0-9_-]+)", cmd)
        if m:
            return f"dashboard.cli {m.group(1)}"
        return summary or "run_command"
    if name in ("read_file", "edit_file", "write_file"):
        p = str(args.get("Path") or "").strip().strip('"').replace("\\", "/")
        base = p.rsplit("/", 1)[-1] if p else ""
        return f"{name}: {base}" if base else name
    if name == "call_mcp_tool":
        return f"{args.get('ServerName', 'mcp')}.{args.get('ToolName', 'tool')}"
    return name


def parse_agy_transcript(transcript_path):
    """Read an Antigravity transcript.jsonl (+ transcript_full.jsonl for truncated content) into thinking, tools, and reply."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return {"thinking": "", "tools": [], "content": ""}
    try:
        with open(transcript_path, encoding="utf-8", errors="replace") as f:
            raw_lines = [ln for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return {"thinking": "", "tools": [], "content": ""}

    full_lines = None
    full_path = os.path.join(os.path.dirname(transcript_path), "transcript_full.jsonl")

    thinking = ""
    tools = []
    seen_tools = set()
    latest_content = ""

    for idx, raw in enumerate(raw_lines):
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if entry.get("source") != "MODEL":
            continue
        if entry.get("thinking"):
            paragraphs = [p.strip() for p in str(entry["thinking"]).strip().split("\n\n") if p.strip()]
            if paragraphs:
                thinking = D.clip(paragraphs[-1], 220)
        for tc in (entry.get("tool_calls") or []):
            if isinstance(tc, dict):
                lab = _extract_tool_label(tc)
                if lab not in seen_tools:
                    seen_tools.add(lab)
                    tools.append(lab)
        if entry.get("type") == "PLANNER_RESPONSE" and entry.get("content"):
            text = str(entry.get("content") or "")
            if "content" in (entry.get("truncated_fields") or []) and os.path.isfile(full_path):
                if full_lines is None:
                    try:
                        with open(full_path, encoding="utf-8", errors="replace") as ff:
                            full_lines = [ln for ln in ff.read().splitlines() if ln.strip()]
                    except OSError:
                        full_lines = []
                if idx < len(full_lines):
                    try:
                        full_entry = json.loads(full_lines[idx])
                        if full_entry.get("content"):
                            text = str(full_entry["content"])
                    except ValueError:
                        pass
            if text.strip():
                latest_content = text.strip()

    return {"thinking": thinking, "tools": tools, "content": latest_content}


_TRUE = ("1", "true", "yes", "on")

# Environment variables the headless agent may see. Everything else (API tokens, runner secret, passwords, proxy logins,
# mailbox logins) stays out of its process.
_AGENT_ENV_KEEP = (
    "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TERM", "TMPDIR", "TEMP", "TMP",
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "PYTHONIOENCODING",
)


def agent_child_env(base_env, extra=None):
    """The minimal environment handed to the `agy` subprocess: OS basics only, plus `extra`. No secrets."""
    env = {k: str(base_env[k]) for k in _AGENT_ENV_KEEP if base_env.get(k) is not None}
    env.update({k: str(v) for k, v in (extra or {}).items() if v is not None})
    return env


class AgentMixin:
    def _full_agent_enabled(self):
        """The free-running Antigravity agent (it can run any shell command on this server) is off unless the owner turns it on
        with COMMAND_STUDIO_FULL_AGENT=1. Without it every chat turn, Admin or Operator, goes through the ActionBroker, which
        runs only allowlisted dashboard commands and checks each one against the user's role."""
        return str(self.env.get("COMMAND_STUDIO_FULL_AGENT") or "").strip().lower() in _TRUE

    def _agy_config(self):
        addr = str(self.env.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
        csrf = str(self.env.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
        proj = str(self.env.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
        app_dir = str(
            self.env.get("ANTIGRAVITY_APP_DATA_DIR")
            or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity")
        ).strip()
        raw_cli = str(self.env.get("AGY_CLI_BIN") or "").strip()
        cli_bin = ""
        if raw_cli:
            expanded = os.path.expanduser(raw_cli)
            cli_bin = expanded if os.path.isfile(expanded) else (shutil.which(expanded) or "")
        full = self._full_agent_enabled()
        ls_ok = bool(addr and csrf) and full
        cli_ok = bool(cli_bin) and full
        return {
            "address": addr,
            "csrf": csrf,
            "project_id": proj,
            "app_data_dir": app_dir,
            "cli_bin": cli_bin,
            "ls_connected": ls_ok,
            "cli_connected": cli_ok,
            "connected": bool(ls_ok or cli_ok),
        }

    def _agy_call(self, method, payload, timeout=20):
        cfg = self._agy_config()
        if not cfg["connected"]:
            raise RuntimeError("Antigravity Language Server credentials are not present in this process environment.")
        url = f"http://{cfg['address']}/product.v1.ConversationService/{method}"
        headers = {
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": cfg["csrf"],
        }
        code, text = self.http("POST", url, headers, json.dumps(payload), timeout)
        if not (200 <= code < 300):
            raise RuntimeError(f"Antigravity {method} HTTP {code}: {D.clip(text, 200)}")
        return json.loads(text or "{}")

    def agent_info(self, actor=None):
        cfg = self._agy_config()
        is_op = actor is not None and auth.actor_role(actor) != "admin"
        has_gemini = bool(self.env.get("GEMINI_API_KEY"))
        has_openrouter = bool(self.env.get("OPENROUTER_API_KEY"))
        if is_op:
            mode = "operator_broker"
            label = "Operator Command Assistant"
            connected = True
        elif cfg["ls_connected"]:
            connected = True
            mode = "antigravity"
            label = "Antigravity Agent"
        elif cfg["cli_connected"]:
            connected = True
            mode = "antigravity_cli"
            label = "Antigravity CLI"
        else:
            connected = False
            mode = "gemini_fallback" if (has_gemini or has_openrouter) else "local_broker"
            label = "AI Operations Planner" if (has_gemini or has_openrouter) else "Built-in Command Parser"
        return {
            "connected": connected,
            "backend": mode,
            "label": label,
            "models": list(VALID_MODELS),
        }

    def _reap_wedged_chat_turns(self):
        cutoff = iso(self.clock() - timedelta(seconds=CHAT_TURN_TIMEOUT_S))
        stuck = self.s.query("SELECT id FROM chat_sessions WHERE status='running' AND updated_at != '' AND updated_at < ?", (cutoff,))
        now = self.now_iso()
        for row in stuck:
            sid = row["id"]
            self.s.run(
                "UPDATE chat_messages SET status='error', content=COALESCE(NULLIF(content,''), 'Turn timed out after 4 minutes. Try again.'), thinking='' "
                "WHERE session_id=? AND status='running'",
                (sid,),
            )
            self.s.run("UPDATE chat_sessions SET status='idle', badge='Timeout', updated_at=? WHERE id=?", (now, sid))

    @staticmethod
    def _can_access_chat_session(sess, actor):
        if actor is None:                                        # an in-process system call (scheduler, tests, local CLI)
            return True
        if auth.actor_role(actor) == "admin":
            return True
        uid = int(actor.get("id") or 0)
        uname = str(actor.get("username") or "")
        if uid and int(sess.get("user_id") or 0) == uid:
            return True
        if uname and str(sess.get("username") or "") == uname:
            return True
        return False

    def list_chat_sessions(self, q="", actor=None):
        self._reap_wedged_chat_turns()
        q_low = str(q or "").strip().lower()
        rows = self.s.query("SELECT * FROM chat_sessions ORDER BY updated_at DESC, id DESC LIMIT 100")
        rows = [r for r in rows if self._can_access_chat_session(r, actor)]
        if q_low:
            rows = [r for r in rows if q_low in (str(r.get("title") or "") + " " + str(r.get("preview") or "")).lower()]
        return {"ok": True, "agent": self.agent_info(actor), "sessions": rows}

    def create_chat_session(self, title="", model="flash", actor=None):
        m = model if model in VALID_MODELS else "flash"
        now = self.now_iso()
        uid = int((actor or {}).get("id") or 0)
        uname = str((actor or {}).get("username") or "")
        urole = str((actor or {}).get("role") or "")
        sid = self.s.run(
            "INSERT INTO chat_sessions(title,preview,model,status,agy_conversation_id,badge,created_at,updated_at,user_id,username,role) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (str(title or "New chat").strip() or "New chat", "Ready for plain-text fleet commands", m, "idle", "", "", now, now, uid, uname, urole),
        )
        return self.get_chat_session(sid, actor=actor)

    def get_chat_session(self, session_id, actor=None):
        self._reap_wedged_chat_turns()
        sess = self.s.one("SELECT * FROM chat_sessions WHERE id=?", (int(session_id),))
        if not sess or not self._can_access_chat_session(sess, actor):
            return {"ok": False, "error": "not_found"}
        msgs = self.s.query("SELECT * FROM chat_messages WHERE session_id=? ORDER BY id ASC", (int(session_id),))
        for m in msgs:
            try:
                m["tools"] = json.loads(m.get("tools_json") or "[]")
            except ValueError:
                m["tools"] = []
        return {"ok": True, "agent": self.agent_info(actor), "session": sess, "messages": msgs}

    def delete_chat_sessions(self, ids, actor=None):
        clean_ids = [int(x) for x in (ids or []) if str(x).isdigit() and int(x) > 0]
        deleted = 0
        for sid in clean_ids:
            sess = self.s.one("SELECT * FROM chat_sessions WHERE id=?", (sid,))
            if not sess or not self._can_access_chat_session(sess, actor):
                continue
            self.s.run("DELETE FROM chat_messages WHERE session_id=?", (sid,))
            self.s.run("DELETE FROM chat_sessions WHERE id=?", (sid,))
            deleted += 1
        return {"ok": True, "deleted": deleted}

    def _build_agy_prompt(self, session_id, user_text, include_context=True):
        py_exe = sys.executable.replace("\\", "/")
        repo_dir = REPO_ROOT.replace("\\", "/")
        db_path = ""
        db_clause = ""
        if self.s.path and self.s.path != ":memory:":
            db_path = os.path.abspath(self.s.path).replace("\\", "/")
            db_clause = f' (live database: `{db_path}`)'

        history_rows = self.s.query(
            "SELECT role, content FROM chat_messages WHERE session_id=? AND status='done' ORDER BY id DESC LIMIT 10",
            (int(session_id),),
        )
        history_rows.reverse()
        # Exclude the current user message if already inserted as done
        if history_rows and history_rows[-1]["role"] == "user" and history_rows[-1]["content"] == user_text:
            history_rows = history_rows[:-1]

        hist_block = ""
        if history_rows:
            lines = []
            for h in history_rows[-6:]:
                who = "Operator" if h["role"] == "user" else "Antigravity"
                lines.append(f"{who}: {D.clip(h['content'], 700)}")
            hist_block = "\n\nRecent conversation context:\n" + "\n".join(lines)

        ctx_block = ""
        if include_context:
            ov = self.overview()
            hl = self.doctor_snapshot() or {}
            ctx_summary = {
                "automation_status": ov.get("status"),
                "next_run": ov.get("next_run"),
                "counts": ov.get("counts"),
                "alert_count": len(ov.get("alerts") or []),
                "health_api_status": hl.get("api_status"),
                "active_phones": [p["phone"] for p in (ov.get("phones") or [])],
            }
            ctx_block = "\n\nLive fleet snapshot right now:\n```json\n" + json.dumps(ctx_summary, ensure_ascii=False) + "\n```"

        if os.name == "nt":
            db_env = f'$env:DASHBOARD_DB="{db_path}"; ' if db_path else ""
            shell_hint = f'Run `Set-Location "{repo_dir}"; {db_env}& "{py_exe}" -m dashboard.cli <command> \'<json_args>\'`.'
        else:
            db_env = f'DASHBOARD_DB="{db_path}" ' if db_path else ""
            shell_hint = f'Run `cd "{repo_dir}" && {db_env}"{py_exe}" -m dashboard.cli <command> \'<json_args>\'`.'

        return (
            "You are the embedded Antigravity AI Operations Agent inside the user's GeeLark Cloud Phone Dashboard "
            f"(workspace: `{repo_dir}`).\n"
            "The administrator sent a plain-text request from the dashboard's AI chat. Execute the requested dashboard or fleet "
            "action directly, or answer their question using live data.\n\n"
            f"Fastest way to inspect or mutate the live dashboard{db_clause}:\n"
            f"{shell_hint}\n"
            f"{CLI_REFERENCE}\n\n"
            "Strict safety rules:\n"
            "1. NEVER print, echo, or expose secrets (`GEELARK_API_TOKEN`, `GEMINI_API_KEY`, `DASHBOARD_PASSWORD`, "
            "`GEELARK_SHEETS_SECRET`, proxy passwords, or `mail.tm` passwords).\n"
            "2. NEVER solve, click through, or bypass any CAPTCHA or 'Verify you are human' gate.\n"
            "3. Do NOT start or bill cloud phones unless the user explicitly asked to start/run phones or warmups.\n"
            "4. Keep your response concise, direct, and formatted in clean Markdown (short bullets or compact summary of "
            "exact changes made, batch/row IDs, and any next step)."
            f"{ctx_block}{hist_block}\n\n"
            f"Admin command:\n{user_text}"
        )

    def _deterministic_intent_dispatch(self, user_text, actor):
        """Local zero-LLM plain-text command interpreter over ActionBroker (`execute_cli_command`), used as an offline fallback
        and for clear direct operator intents."""
        t = str(user_text or "").strip()
        low = t.lower()
        is_op = actor is not None and auth.actor_role(actor) != "admin"

        # Check explicit admin-only requests first: block & audit Operators, and execute directly for Admins!
        is_auto_heal = bool(re.search(r"\b(auto[- ]?heal|auto[- ]?swap|heal dead|swap dead|swap unreachable)\b", low))
        is_sync_px = bool(re.search(r"\b(sync prox|import prox)\b", low))
        is_health = bool(re.search(r"\b(health check|fleet health|health doctor|doctor|plan status|proxy issue|proxy status|wallet|balance)\b", low))
        admin_patterns = [
            (r"\b(auto[- ]?heal|auto[- ]?swap|heal dead|swap dead|swap unreachable)\b", "heal", {}),
            (r"\b(sync prox|import prox)\b", "sync-proxies", {}),
            (r"\b(health check|fleet health|health doctor|doctor|plan status|proxy issue|proxy status|wallet|balance)\b", "health", {}),
            (r"\b(proxy|proxies)\b", "health", {}),
            (r"\b(setting|settings|daily_phone_minutes|run_time)\b", "set-settings", {}),
            (r"\b(pause all|emergency pause|pause everything|pause dashboard|pause automation)\b", "pause", {}),
            (r"\b(unpause|resume all|resume automation)\b", "resume", {}),
            (r"\b(cancel all pending|cancel all waiting|clear queue)\b", "cancel-pending", {}),
            (r"\b(create user|add operator|reset password|list users|show users|users)\b", "users-list", {}),
        ]
        for pat, cmd, cargs in admin_patterns:
            if re.search(pat, low):
                if is_op:
                    res = dash_cli.execute_cli_command(self, cmd, cargs, actor=actor)
                    return {"content": res.get("detail") or "Only Admins can perform that action.", "tools": [f"dashboard.cli {cmd}"], "thinking": ""}
                if cmd in ("health", "heal") and (is_auto_heal or is_health or not is_sync_px):
                    run_cmd = "heal" if is_auto_heal else "health"
                    res = dash_cli.execute_cli_command(self, run_cmd, {}, actor=actor)
                    sm = res.get("summary") or {}
                    lines = [
                        f"**Fleet Health {'& Auto-Heal ' if run_cmd == 'heal' else ''}Report**",
                        f"- **GeeLark API / Plan:** `{res.get('api_status', 'unknown')}` ({res.get('api_detail', 'checked')})",
                        f"- **Phones Checked:** **{sm.get('healthy_phones', 0)}** healthy, **{sm.get('proxy_issues', 0)}** proxy issue(s), **{sm.get('unused_spares', 0)}** verified spare(s) ready, **{sm.get('not_ready', 0)}** needing readiness check",
                    ]
                    if res.get("swapped"):
                        sw_txt = ", ".join(f"**{s.get('phone')}** → `{s.get('new_proxy')}`" for s in res["swapped"])
                        lines.append(f"- **Auto-Swapped Proxies:** {sw_txt}")
                    if res.get("issues"):
                        lines.append("- **Issues Needing Attention:**\n" + "\n".join(f"  - {it}" for it in res["issues"][:8]))
                    else:
                        lines.append("- **Issues:** None. All enabled phone proxies and API checks passed.")
                    return {"content": "\n".join(lines), "tools": [f"dashboard.cli {run_cmd}"], "thinking": ""}
                if cmd == "sync-proxies":
                    res = dash_cli.execute_cli_command(self, "sync-proxies", {}, actor=actor)
                    msg = (
                        f"Synced proxies from GeeLark: **{res.get('added', 0)}** added, **{res.get('updated', 0)}** updated (`{res.get('total_remote', 0)}` total remote)."
                        if res.get("ok") else f"Could not sync proxies: {res.get('detail') or res.get('error')}"
                    )
                    return {"content": msg, "tools": ["dashboard.cli sync-proxies"], "thinking": ""}
                if cmd == "pause":
                    dash_cli.execute_cli_command(self, "pause", {}, actor=actor)
                    return {"content": "**Emergency Pause activated.** New automated tasks will hold until you resume.", "tools": ["dashboard.cli pause"], "thinking": ""}
                if cmd == "resume":
                    dash_cli.execute_cli_command(self, "resume", {}, actor=actor)
                    return {"content": "**Automation resumed.** Pending and scheduled tasks are active again.", "tools": ["dashboard.cli resume"], "thinking": ""}
                if cmd == "cancel-pending":
                    res = dash_cli.execute_cli_command(self, "cancel-pending", {}, actor=actor)
                    return {"content": f"Cancelled **{res.get('cancelled', 0)}** waiting task(s) in the queue.", "tools": ["dashboard.cli cancel-pending"], "thinking": ""}
                if cmd == "users-list" and re.search(r"\b(list users|show users|who has access|users)\b", low):
                    res = dash_cli.execute_cli_command(self, "users-list", {}, actor=actor)
                    ulines = [f"- **{u['username']}** ({u['role']}): {'enabled' if u.get('enabled') else 'disabled'}" for u in (res.get("users") or [])]
                    return {"content": "**Dashboard Accounts**\n" + ("\n".join(ulines) or "No users found."), "tools": ["dashboard.cli users-list"], "thinking": ""}
                break

        phones = [r["label"] for r in self.s.rows("phones") if r.get("label")]
        groups = sorted({r["group"] for r in self.s.rows("phones") if r.get("group")})
        picked_target = ""
        for lab in sorted(phones + groups, key=len, reverse=True):
            if re.search(r"(?<![A-Za-z0-9])" + re.escape(lab) + r"(?![A-Za-z0-9])", t, re.I):
                picked_target = lab
                break
        urls = re.findall(r"https?://[^\s\"'<>)\]]+", t)
        url = urls[0] if urls else ""

        if re.search(r"\b(warmup)\b", low) and re.search(r"\b(start|launch|run|queue)\b", low):
            plat = "TikTok" if "tiktok" in low else "YouTube"
            p_matches = [lab for lab in phones if re.search(r"(?<![A-Za-z0-9])" + re.escape(lab) + r"(?![A-Za-z0-9])", t, re.I)]
            res = dash_cli.execute_cli_command(self, "warmup-start", {"platform": plat, "phones": p_matches}, actor=actor)
            msg = f"Scheduled **{res.get('scheduled', 0)}** {plat} warmup task(s)." if res.get("ok") else f"Could not start warmup: {res.get('detail') or res.get('error')}"
            return {"content": msg, "tools": ["dashboard.cli warmup-start"], "thinking": ""}

        if re.search(r"\b(warmup)\b", low) and re.search(r"\b(refresh|check|status)\b", low):
            res = dash_cli.execute_cli_command(self, "warmup-refresh", {}, actor=actor)
            msg = f"Warmup refreshed: **{res.get('running', 0)}** running, **{res.get('done', 0)}** completed, **{res.get('failed', 0)}** failed." if res.get("ok") else str(res.get("detail") or res.get("error"))
            return {"content": msg, "tools": ["dashboard.cli warmup-refresh"], "thinking": ""}

        if re.search(r"\b(resume|solved|cleared)\b", low) and re.search(r"\b(handoff|captcha|trial)\b", low):
            hm = re.search(r"#?(\d+)", t)
            hid = int(hm.group(1)) if hm else 0
            if not hid:
                open_rows = [r for r in self.s.rows("handoff") if not r.get("done")]
                if open_rows:
                    hid = int(open_rows[-1]["id"])
            if not hid:
                return {"content": "No open Handoff items found to resume.", "tools": ["dashboard.cli status"], "thinking": ""}
            res = dash_cli.execute_cli_command(self, "handoff-resume", {"id": hid}, actor=actor)
            msg = f"Resumed Handoff **#{hid}**. Finishing Google sign-in and verifying the trial now." if res.get("ok") else f"Could not resume Handoff #{hid}: {res.get('detail') or res.get('error')}"
            return {"content": msg, "tools": ["dashboard.cli handoff-resume"], "thinking": ""}

        if url and picked_target and re.search(r"\b(trial|signup|sign up)\b", low):
            mode = "mail.tm" if "mail.tm" in low or "disposable" in low else "google_sso"
            res = dash_cli.execute_cli_command(self, "add-trial", {"phone": picked_target, "offer_url": url, "otp_inbox": mode, "queue_now": True}, actor=actor)
            msg = f"Queued Trial QA check (#{res.get('trial_id')}, mode: **{mode}**) on **{picked_target}** for {url}. If a CAPTCHA appears, it will pause in Handoff for 5 minutes." if res.get("ok") else f"Trial check refused: {res.get('detail') or res.get('error')}"
            return {"content": msg, "tools": ["dashboard.cli add-trial"], "thinking": ""}

        if url and picked_target and re.search(r"\b(watch|view)\b", low):
            dur_m = re.search(r"(\d+)\s*(?:s|sec|seconds)\b", low)
            min_m = re.search(r"(\d+)\s*(?:m|min|minutes)\b", low)
            dur = str(int(dur_m.group(1))) if dur_m else (str(int(min_m.group(1)) * 60) if min_m else "90")
            res = dash_cli.execute_cli_command(self, "quick-task", {"phone": picked_target, "task": "Watch YouTube video", "value": url, "duration_s": dur}, actor=actor)
            msg = f"Queued **Watch YouTube video** ({dur}s) on **{picked_target}** (`{res.get('batch')}`)." if res.get("ok") else f"Could not queue watch task: {res.get('detail') or res.get('error')}"
            return {"content": msg, "tools": ["dashboard.cli quick-task"], "thinking": ""}

        if url and picked_target and re.search(r"\b(draft|comment)\b", low) and "like" not in low:
            res = dash_cli.execute_cli_command(self, "add-video", {"phone": picked_target, "action": "comment", "video_link": url, "draft_now": True}, actor=actor)
            msg = f"Added video #{res.get('video_id')} for **{picked_target}** and ran comment drafting." if res.get("ok") else f"Could not add video: {res.get('detail') or res.get('error')}"
            return {"content": msg, "tools": ["dashboard.cli add-video"], "thinking": ""}

        if url and picked_target and re.search(r"\b(like)\b", low):
            act = "like+comment" if "comment" in low else "like"
            if act == "like":
                res = dash_cli.execute_cli_command(self, "quick-task", {"phone": picked_target, "task": "Like video", "value": url}, actor=actor)
                msg = f"Queued **Like video** on **{picked_target}** (`{res.get('batch')}`)." if res.get("ok") else f"Could not queue like: {res.get('detail') or res.get('error')}"
                return {"content": msg, "tools": ["dashboard.cli quick-task"], "thinking": ""}
            res = dash_cli.execute_cli_command(self, "add-video", {"phone": picked_target, "action": act, "video_link": url, "draft_now": True}, actor=actor)
            msg = f"Added Like + Comment row #{res.get('video_id')} on **{picked_target}** for review." if res.get("ok") else str(res.get("error"))
            return {"content": msg, "tools": ["dashboard.cli add-video"], "thinking": ""}

        if picked_target and re.search(r"\b(shorts)\b", low):
            res = dash_cli.execute_cli_command(self, "quick-task", {"phone": picked_target, "task": "Browse YouTube Shorts (~2 min)"}, actor=actor)
            msg = f"Queued **Browse YouTube Shorts (~2 min)** on **{picked_target}** (`{res.get('batch')}`)." if res.get("ok") else f"Could not queue Shorts browse: {res.get('detail') or res.get('error')}"
            return {"content": msg, "tools": ["dashboard.cli quick-task"], "thinking": ""}

        snap = dash_cli.execute_cli_command(self, "status", {}, actor=actor)
        ov = snap.get("overview") or {}
        tiles = ov.get("tiles") or {}
        b = ov.get("budget") or {}
        budget_line = f"- **Daily phone minutes:** {b.get('used_min', 0)} / {b.get('limit_min') if b.get('limit_min') is not None else 'unlimited'} min used\n"
        summary = (
            f"**Workspace Status ({ov.get('status', 'Active')})**\n"
            f"- **Queue:** {snap.get('queue', {}).get('pending', 0)} pending, {snap.get('queue', {}).get('running', 0)} running, {tiles.get('done', 0)} done in `{ov.get('batch')}`\n"
            f"{budget_line}"
            f"- **Attention:** {ov.get('counts', {}).get('videos_waiting', 0)} video draft(s) waiting review, {ov.get('counts', {}).get('handoff_open', 0)} open Handoff check(s)\n\n"
            "Tip: Try commands like `Have P01 watch https://youtube.com/watch?v=... for 90s`, `Draft a comment on https://... with P02`, or `Start YouTube warmup on P01, P02`."
        )
        return {"content": summary, "tools": ["dashboard.cli status"], "thinking": ""}

    def _run_broker_planner(self, session_id, user_text, actor):
        """Sandboxed ActionBroker planner: never runs raw shell or reads arbitrary files; executes only allowlisted
        `dashboard.cli.execute_cli_command` verbs for `actor` (mandatory for all Operator turns, fallback for Admin turns)."""
        is_op = actor is not None and auth.actor_role(actor) != "admin"
        # Fast-path explicit admin-only keywords for Operators so they are deterministically blocked & audited even before LLM call
        if is_op and re.search(r"\b(proxy|proxies|auto[- ]?swap|heal|setting|settings|daily_phone_minutes|pause all|pause everything|cancel all pending|create user|reset password|costs|wallet)\b", user_text, re.I):
            return self._deterministic_intent_dispatch(user_text, actor)

        gem_key = str(self.env.get("GEMINI_API_KEY") or "").strip()
        or_key = str(self.env.get("OPENROUTER_API_KEY") or "").strip()
        if not gem_key and not or_key:
            return self._deterministic_intent_dispatch(user_text, actor)

        snap = dash_cli.execute_cli_command(self, "status", {}, actor=actor)
        ref = OPERATOR_CLI_REFERENCE if is_op else CLI_REFERENCE
        history_rows = self.s.query(
            "SELECT role, content FROM chat_messages WHERE session_id=? AND status='done' ORDER BY id DESC LIMIT 6",
            (int(session_id),),
        )
        history_rows.reverse()
        hist_txt = "\n".join(f"{r['role']}: {D.clip(r['content'], 300)}" for r in history_rows[:-1]) if len(history_rows) > 1 else ""

        planner_prompt = (
            f"You are the operations assistant for a {'Team Operator' if is_op else 'Fleet Administrator'} on the GeeLark Cloud Phone Dashboard.\n"
            f"{ref}\n\n"
            "Rules:\n"
            "1. Never invent commands outside the list above. Never solve or bypass CAPTCHAs.\n"
            "2. You may run 0, 1, or 2 commands in sequence via `actions`.\n"
            f"Current status:\n{json.dumps(snap, ensure_ascii=False)[:3500]}\n"
            + (f"\nRecent chat:\n{hist_txt}\n" if hist_txt else "")
            + f"\nUser request: {user_text}\n\n"
            'Respond ONLY with valid JSON: {"actions": [{"command": "<cmd>", "args": {...}}], "reply": "<concise plain-English markdown summary>"}'
        )

        raw_plan = None
        if gem_key:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{D.DEFAULT_GEMINI_MODEL}:generateContent"
            payload = json.dumps({
                "contents": [{"role": "user", "parts": [{"text": planner_prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
            })
            try:
                code, raw = self.http("POST", url, {"Content-Type": "application/json", "x-goog-api-key": gem_key}, payload, 30)
                if code == 200:
                    body = json.loads(raw or "{}")
                    raw_plan = ((((body.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [{}])[0]).get("text")
            except Exception:  # noqa: BLE001
                raw_plan = None
        if not raw_plan and or_key:
            or_model = str(self.env.get("OPENROUTER_MODEL") or "google/gemini-2.5-flash").strip()
            payload = json.dumps({
                "model": or_model,
                "messages": [{"role": "user", "content": planner_prompt}],
                "response_format": {"type": "json_object"},
                "temperature": 0.2,
            })
            try:
                code, raw = self.http("POST", "https://openrouter.ai/api/v1/chat/completions",
                                      {"Content-Type": "application/json", "Authorization": f"Bearer {or_key}"}, payload, 30)
                if code == 200:
                    body = json.loads(raw or "{}")
                    raw_plan = (((body.get("choices") or [{}])[0].get("message") or {}).get("content"))
            except Exception:  # noqa: BLE001
                raw_plan = None

        if not raw_plan:
            return self._deterministic_intent_dispatch(user_text, actor)

        clean_json = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", str(raw_plan)).strip()
        try:
            plan = json.loads(clean_json)
        except ValueError:
            return self._deterministic_intent_dispatch(user_text, actor)

        actions = plan.get("actions")
        if not isinstance(actions, list):
            single_cmd = str(plan.get("command") or "").strip().lower()
            actions = [{"command": single_cmd, "args": plan.get("args") or {}}] if (single_cmd and single_cmd != "none") else []

        tools = []
        notes = []
        for act in actions[:3]:
            if not isinstance(act, dict):
                continue
            cmd = str(act.get("command") or "").strip().lower()
            if not cmd or cmd == "none":
                continue
            tools.append(f"dashboard.cli {cmd}")
            res = dash_cli.execute_cli_command(self, cmd, act.get("args") or {}, actor=actor)
            if not res.get("ok"):
                notes.append(f"- `{cmd}` refused: {res.get('detail') or res.get('error')}")
            else:
                notes.append(f"- Executed `{cmd}`: `{D.clip(json.dumps(res, ensure_ascii=False), 260)}`")
        reply = str(plan.get("reply") or "").strip()
        if notes:
            reply = (reply + "\n\n" + "\n".join(notes)).strip()
        return {"content": dash_cli._scrub_text(reply or "Done.", self.env), "tools": tools, "thinking": ""}

    def _run_agy_cli_headless(self, cfg, session_id, msg_id, user_text, model, include_context, _allow_retry=True):
        """Drive headless Antigravity CLI (`agy -p ... --output-format stream-json`) on a Linux VPS."""
        sess = self.s.one("SELECT agy_conversation_id FROM chat_sessions WHERE id=?", (int(session_id),)) or {}
        existing_cid = str(sess.get("agy_conversation_id") or "").strip()
        prompt = self._build_agy_prompt(session_id, user_text, include_context=include_context)

        # UI tier names ('flash', 'pro', 'flash_lite') are NOT valid `agy` CLI `--model` slugs (`agy models`).
        # Omit `--model` by default so `agy` uses the signed-in Google account's eligible default model;
        # only pass `--model` when AGY_CLI_MODEL explicitly specifies a real `agy` model ID.
        _invalid_short_models = {"flash", "pro", "flash_lite", "default", "inherit", "auto"}
        cli_exe = cfg["cli_bin"]
        base_cmd = [sys.executable, cli_exe] if cli_exe.lower().endswith(".py") else [cli_exe]
        cmd = list(base_cmd) + ["-p", prompt, "--output-format", "stream-json"]
        if str(self.env.get("AGY_CLI_SKIP_PERMISSIONS") or "").strip().lower() in _TRUE:
            cmd.append("--dangerously-skip-permissions")              # second, separate opt-in by the owner
        override_model = str(self.env.get("AGY_CLI_MODEL") or "").strip()
        passed_custom_flags = False
        if override_model and override_model.lower() not in _invalid_short_models:
            cmd += ["--model", override_model]
            passed_custom_flags = True
        override_effort = str(self.env.get("AGY_CLI_EFFORT") or "").strip().lower()
        if override_effort in ("low", "medium", "high", "xhigh", "max"):
            cmd += ["--effort", override_effort]
            passed_custom_flags = True
        if existing_cid:
            cmd += ["--conversation", existing_cid]
            passed_custom_flags = True
        if cfg["project_id"]:
            cmd += ["--project", cfg["project_id"]]

        extra = {k: v for k, v in dict(self.env).items() if str(k).startswith("AGY_CLI_")}
        if self.s.path and self.s.path != ":memory:":
            extra["DASHBOARD_DB"] = os.path.abspath(self.s.path)
        child_env = agent_child_env(dict(os.environ), extra)

        self.s.run("UPDATE chat_messages SET thinking=? WHERE id=?", ("Antigravity CLI is analyzing your request...", msg_id))
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=REPO_ROOT,
            env=child_env,
        )
        timed_out = [False]

        def _kill_on_timeout():
            timed_out[0] = True
            try:
                proc.kill()
            except OSError:
                pass

        watchdog = threading.Timer(CHAT_TURN_TIMEOUT_S, _kill_on_timeout)
        watchdog.daemon = True
        watchdog.start()

        cid = existing_cid
        tools = []
        seen_tools = set()
        chunks = []
        final_response = ""
        result_error = ""
        thinking = "Antigravity CLI is working..."
        last_flush = 0.0

        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                ln = raw_line.strip()
                if not ln:
                    continue
                try:
                    evt = json.loads(ln)
                except ValueError:
                    continue
                etype = evt.get("event")
                if etype == "init":
                    new_cid = str(evt.get("conversation_id") or "").strip()
                    if new_cid and new_cid != cid:
                        cid = new_cid
                        self.s.run("UPDATE chat_sessions SET agy_conversation_id=?, updated_at=? WHERE id=?", (cid, self.now_iso(), session_id))
                        self.s.run("UPDATE chat_messages SET agy_conversation_id=? WHERE id=?", (cid, msg_id))
                elif etype == "step_update":
                    su = evt.get("step_update") if isinstance(evt.get("step_update"), dict) else {}
                    new_cid = str(su.get("conversation_id") or "").strip()
                    if new_cid and not cid:
                        cid = new_cid
                    stype = str(su.get("step_type") or "")
                    if stype == "tool":
                        ti = su.get("tool_info") if isinstance(su.get("tool_info"), dict) else {}
                        lab = _extract_tool_label({
                            "name": su.get("tool_name") or ti.get("name") or "tool",
                            "args": ti.get("parameters") or {},
                        })
                        if lab not in seen_tools:
                            seen_tools.add(lab)
                            tools.append(lab)
                        thinking = f"Running {lab}..." if su.get("state") == "ACTIVE" else f"Completed {lab}"
                    elif stype == "agent_response" and su.get("text_delta"):
                        chunks.append(str(su["text_delta"]))
                    now_m = time.monotonic()
                    if now_m - last_flush >= 0.25:
                        last_flush = now_m
                        self.s.run(
                            "UPDATE chat_messages SET content=?, tools_json=?, thinking=?, agy_conversation_id=? WHERE id=?",
                            (
                                dash_cli._scrub_text("".join(chunks).strip(), self.env),
                                json.dumps(tools),
                                dash_cli._scrub_text(thinking, self.env),
                                cid,
                                msg_id,
                            ),
                        )
                elif etype == "result":
                    ro = evt.get("result") if isinstance(evt.get("result"), dict) else evt
                    cid = str(ro.get("conversation_id") or cid or "").strip()
                    if ro.get("response"):
                        final_response = str(ro["response"]).strip()
                    st_val = str(ro.get("status") or "").upper()
                    if st_val and st_val != "SUCCESS" and not final_response:
                        result_error = str(ro.get("error") or f"status={st_val}")
            err_out = (proc.stderr.read() if proc.stderr else "") or ""
            proc.wait(timeout=5)
        finally:
            watchdog.cancel()
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass

        if timed_out[0]:
            raise RuntimeError(f"Antigravity CLI timed out after {CHAT_TURN_TIMEOUT_S}s")
        text_out = (final_response or "".join(chunks)).strip()
        if not text_out and (proc.returncode not in (0, None) or result_error):
            err_detail = result_error or err_out.strip() or f"agy exited with code {proc.returncode}"
            # If a resumed --conversation ID expired or a custom --model/--effort flag was rejected, retry once cleanly
            if _allow_retry and passed_custom_flags and any(k in err_detail.lower() for k in ("conversation", "invalid model", "not recognized", "effort", "not found")):
                if existing_cid:
                    self.s.run("UPDATE chat_sessions SET agy_conversation_id='' WHERE id=?", (int(session_id),))
                clean_env = dict(self.env)
                clean_env.pop("AGY_CLI_MODEL", None)
                clean_env.pop("AGY_CLI_EFFORT", None)
                old_env = self.env
                try:
                    self.env = clean_env
                    return self._run_agy_cli_headless(cfg, session_id, msg_id, user_text, model, include_context, _allow_retry=False)
                finally:
                    self.env = old_env
            raise RuntimeError(D.clip(err_detail, 240))
        if cid:
            self.s.run("UPDATE chat_sessions SET agy_conversation_id=?, updated_at=? WHERE id=?", (cid, self.now_iso(), session_id))
        return {
            "content": dash_cli._scrub_text(text_out or "Command completed.", self.env),
            "tools": tools,
            "thinking": "",
            "cid": cid,
        }

    def _execute_chat_turn(self, session_id, msg_id, user_text, model, include_context, actor=None):
        cfg = self._agy_config()
        is_op = actor is not None and auth.actor_role(actor) != "admin"
        badge = ""
        try:
            if is_op or not cfg["connected"]:
                fb = self._run_broker_planner(session_id, user_text, actor or auth.system_admin_actor())
                now = self.now_iso()
                b_label = "Operator Broker" if is_op else (f"{len(fb['tools'])} tool{'s' if len(fb['tools']) != 1 else ''}" if fb["tools"] else "Assistant")
                self.s.run(
                    "UPDATE chat_messages SET content=?, status='done', tools_json=?, thinking=? WHERE id=?",
                    (fb["content"], json.dumps(fb["tools"]), fb["thinking"], msg_id),
                )
                self.s.run(
                    "UPDATE chat_sessions SET status='idle', preview=?, badge=?, updated_at=? WHERE id=?",
                    (D.clip(re.sub(r"[#*_`]+", "", fb["content"]).replace("\n", " "), 120), b_label, now, session_id),
                )
                return

            try:
                auth.record_audit(self.s, self.now_iso(), "full_agent_turn", resource=f"chat:{session_id}",
                                  detail=D.clip(str(user_text), 300), actor=actor)
            except Exception:  # noqa: BLE001
                pass
            if not cfg["ls_connected"] and cfg["cli_connected"]:
                try:
                    cli_res = self._run_agy_cli_headless(cfg, session_id, msg_id, user_text, model, include_context)
                except Exception as cli_err:  # noqa: BLE001
                    allow_fb = str(self.env.get("AGY_CLI_FALLBACK", "1")).strip().lower() not in ("0", "false", "no")
                    if not allow_fb or not (self.env.get("GEMINI_API_KEY") or self.env.get("OPENROUTER_API_KEY")):
                        raise
                    fb = self._run_broker_planner(session_id, user_text, actor or auth.system_admin_actor())
                    note = f"\n\n*(Note: Antigravity CLI unavailable: `{D.clip(str(cli_err), 120)}`. Ran through built-in planner.)*"
                    cli_res = {"content": dash_cli._scrub_text(fb["content"] + note, self.env), "tools": fb["tools"], "thinking": "", "cid": ""}
                now = self.now_iso()
                badge = f"{len(cli_res['tools'])} tool{'s' if len(cli_res['tools']) != 1 else ''}" if cli_res["tools"] else "Antigravity CLI"
                self.s.run(
                    "UPDATE chat_messages SET content=?, status='done', tools_json=?, thinking=?, agy_conversation_id=? WHERE id=?",
                    (cli_res["content"], json.dumps(cli_res["tools"]), cli_res["thinking"], cli_res.get("cid") or "", msg_id),
                )
                self.s.run(
                    "UPDATE chat_sessions SET status='idle', preview=?, badge=?, updated_at=? WHERE id=?",
                    (D.clip(re.sub(r"[#*_`]+", "", cli_res["content"]).replace("\n", " "), 120), badge, now, session_id),
                )
                return

            prompt = self._build_agy_prompt(session_id, user_text, include_context=include_context)
            create_body = {
                "title": f"GeeLark AI: {_auto_title(user_text)}",
                "model": model if model in VALID_MODELS else "flash",
                "tags": ["geelark-dashboard-chat"],
                "prompt": [{"text": prompt}],
            }
            if cfg["project_id"]:
                create_body["projectId"] = cfg["project_id"]

            created = self._agy_call("CreateConversation", create_body, timeout=20)
            conv = created.get("conversation") or {}
            cid = str(conv.get("id") or "").strip()
            if not cid:
                raise RuntimeError("Antigravity CreateConversation returned no conversation id")

            self.s.run("UPDATE chat_sessions SET agy_conversation_id=?, updated_at=? WHERE id=?", (cid, self.now_iso(), session_id))
            self.s.run("UPDATE chat_messages SET agy_conversation_id=?, thinking=? WHERE id=?",
                       (cid, "Antigravity agent is analyzing your request...", msg_id))

            t_path = os.path.join(cfg["app_data_dir"], "brain", cid, ".system_generated", "logs", "transcript.jsonl")
            parsed = {"thinking": "", "tools": [], "content": ""}
            for _ in range(220):  # up to ~175 seconds for multi-step operations
                self.sleep(0.8)
                st = self._agy_call("GetConversation", {"conversationId": cid}, timeout=15)
                run_state = str(((st.get("state") or {}).get("runState")) or "")
                cur = parse_agy_transcript(t_path)
                if cur["thinking"] or cur["tools"] or cur["content"]:
                    parsed = cur
                    self.s.run(
                        "UPDATE chat_messages SET content=?, tools_json=?, thinking=? WHERE id=?",
                        (
                            dash_cli._scrub_text(parsed["content"], self.env),
                            json.dumps(parsed["tools"]),
                            dash_cli._scrub_text(parsed["thinking"], self.env),
                            msg_id,
                        ),
                    )
                if run_state == "RUN_STATE_IDLE":
                    # One extra read after a brief beat in case the final line just flushed
                    if not parsed["content"]:
                        self.sleep(0.4)
                    final_read = parse_agy_transcript(t_path)
                    if final_read["content"] or final_read["tools"]:
                        parsed = final_read
                    break
                if run_state == "RUN_STATE_CANCELLING":
                    break

            # Archive the child conversation in Antigravity so the user's IDE/App sidebar stays uncluttered
            # while keeping its full transcript preserved on disk.
            try:
                self._agy_call("UpdateConversation", {"conversationId": cid, "annotations": {"archived": True}}, timeout=10)
            except Exception:  # noqa: BLE001
                pass

            final_text = dash_cli._scrub_text(parsed["content"] or "Command completed.", self.env)
            badge = f"{len(parsed['tools'])} tool{'s' if len(parsed['tools']) != 1 else ''}" if parsed["tools"] else "Antigravity"
            now = self.now_iso()
            self.s.run(
                "UPDATE chat_messages SET content=?, status='done', tools_json=?, thinking=? WHERE id=?",
                (final_text, json.dumps(parsed["tools"]), dash_cli._scrub_text(parsed["thinking"], self.env), msg_id),
            )
            self.s.run(
                "UPDATE chat_sessions SET status='idle', preview=?, badge=?, updated_at=? WHERE id=?",
                (D.clip(re.sub(r"[#*_`]+", "", final_text).replace("\n", " "), 120), badge, now, session_id),
            )
        except Exception as e:  # noqa: BLE001
            err_msg = "Antigravity agent encountered an error: " + dash_cli._scrub_text(D.clip(str(e), 280), self.env)
            now = self.now_iso()
            self.s.run("UPDATE chat_messages SET content=?, status='error', thinking='' WHERE id=?", (err_msg, msg_id))
            self.s.run("UPDATE chat_sessions SET status='idle', preview=?, badge='Error', updated_at=? WHERE id=?",
                       (D.clip(err_msg, 120), now, session_id))

    def send_chat_message(self, session_id, text, model=None, include_context=True, sync=False, actor=None):
        self._reap_wedged_chat_turns()
        prompt_text = str(text or "").strip()
        if not prompt_text:
            return {"ok": False, "error": "empty_message"}
        if len(prompt_text) > 8000:
            return {"ok": False, "error": "message_too_long"}
        is_op = actor is not None and auth.actor_role(actor) != "admin"
        if is_op:
            uname = str((actor or {}).get("username") or "")
            running_n = self.s.one(
                "SELECT COUNT(*) AS n FROM chat_sessions WHERE username=? AND status='running'", (uname,)
            )["n"]
            if running_n >= OPERATOR_MAX_CONCURRENT_CHATS:
                return {"ok": False, "error": "too_many_running_chats",
                        "detail": "You already have 2 active AI commands running. Wait a moment for one to finish."}
            day_prefix = self.today()
            turns_today = self.s.one(
                "SELECT COUNT(*) AS n FROM chat_messages m JOIN chat_sessions s ON s.id=m.session_id "
                "WHERE s.username=? AND m.role='user' AND substr(COALESCE(m.created_at,''),1,10)=?",
                (uname, day_prefix),
            )["n"]
            if turns_today >= OPERATOR_DAILY_TURN_LIMIT:
                return {"ok": False, "error": "daily_chat_quota_reached",
                        "detail": f"Daily AI chat limit ({OPERATOR_DAILY_TURN_LIMIT} commands) reached. Use the 1-Click pages or ask an Admin."}

        sess = self.s.one("SELECT * FROM chat_sessions WHERE id=?", (int(session_id),)) if int(session_id or 0) > 0 else None
        if sess and not self._can_access_chat_session(sess, actor):
            return {"ok": False, "error": "not_found"}
        if not sess:
            created = self.create_chat_session(title=_auto_title(prompt_text), model=model or "flash", actor=actor)
            sess = created["session"]
            session_id = sess["id"]
        if sess.get("status") == "running":
            return {"ok": False, "error": "agent_busy"}

        chosen_model = model if model in VALID_MODELS else (sess.get("model") or "flash")
        now = self.now_iso()
        new_title = sess["title"] if (sess.get("title") and sess["title"] != "New chat") else _auto_title(prompt_text)

        self.s.run(
            "INSERT INTO chat_messages(session_id,role,content,status,tools_json,thinking,agy_conversation_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (int(session_id), "user", prompt_text, "done", "[]", "", "", now),
        )
        msg_id = self.s.run(
            "INSERT INTO chat_messages(session_id,role,content,status,tools_json,thinking,agy_conversation_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (int(session_id), "assistant", "", "running", "[]", "Processing your request...", "", now),
        )
        self.s.run(
            "UPDATE chat_sessions SET title=?, preview=?, model=?, status='running', updated_at=? WHERE id=?",
            (new_title, D.clip(prompt_text, 120), chosen_model, now, int(session_id)),
        )

        if sync:
            self._execute_chat_turn(int(session_id), msg_id, prompt_text, chosen_model, bool(include_context), actor=actor)
        else:
            t = threading.Thread(
                target=self._execute_chat_turn,
                args=(int(session_id), msg_id, prompt_text, chosen_model, bool(include_context), actor),
                name=f"agy-chat-{session_id}",
                daemon=True,
            )
            t.start()
        return self.get_chat_session(int(session_id), actor=actor)
