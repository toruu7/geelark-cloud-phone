# GeeLark Operations Studio

A self-contained web operations studio and task controller for GeeLark cloud Android phones (`P01`–`P20`). Built with **Python 3.8+ standard library only** (`sqlite3` WAL, `http.server`, `urllib.request`, `hashlib`, `hmac`, `subprocess`) and vanilla DOM JavaScript (`0` runtime `pip` or `npm` packages).

## Documentation

- **Non-Technical Operator Guide**: [`../docs/USER_GUIDE.md`](../docs/USER_GUIDE.md) — also rendered inside the app at `#/guide` and inside the contextual **`?` How this works** drawer on every operator page.
- **Developer & VPS Admin Guide**: [`../docs/DEVELOPER_GUIDE.md`](../docs/DEVELOPER_GUIDE.md) — system architecture, Linux VPS `systemd` + Caddy setup, Antigravity integration, RBAC model, durable 5-minute `phone_leases` lifecycle, and extension guide (also rendered for Admins under `#/guide`).
- **HTTP JSON API Reference**: [`API.md`](API.md).

## Key Capabilities

- **Named `Admin` and `Operator` Accounts (`#/users`)**:
  - `scrypt` password hashes, revocable `v2` signed `HttpOnly; SameSite=Strict` cookies (`session_gen`), login rate limiting, user attribution across tasks and chats, and an immutable `audit_log`.
  - **Operators** get guided, non-spreadsheet workflow views (`Command Studio`, `Overview`, `1-Click Tasks`, `Videos`, `Feed`, `Warmup`, `Trials` via Google Sign-In + CAPTCHA Handoff, `Handoff`, and `Operator Guide`) with row-isolated queuing (`hold_others=False`) and zero access to proxies, fleet credentials, settings, or dollar billing rates.
  - **Admins** additionally manage `Health & Proxies`, `Users & Audit`, `Phones`, `Personas`, `Routine`, `QA targets`, `Library`, `Playbooks`, `Settings`, `Tasks`, `Reports`, `Runs`, `Phone report`, and `Costs`.
- **1-Click Quick Tasks (`#/manual`) & Plain-English Command Studio (`#/workspace`)**:
  - Single-click task launchers (*Watch YouTube Video*, *Like Video*, *Comment on Video*, *Browse Shorts*, *Click Description Link*, plus custom library tasks and playbooks) alongside natural-language task execution.
  - Admin plain-text turns connect to the local **Antigravity** agent (`ConversationService` + `python -m dashboard.cli`); Operator plain-text turns always execute through a sandboxed in-process `ActionBroker` allowlist.
- **Integrated VPS Cloud-Phone Worker**:
  - Automatically wakes `scripts/geelark.py bulk-run --only-cloud --transport api` over GeeLark HTTPS `ApiTransport` whenever tasks are queued (or triggers a legacy external `RUN_URL` when configured).
- **Google Sign-In Trial Checks (`#/trials`) + Timed 5-Minute CAPTCHA Handoff & 1-Click Resume (`#/handoff` + `phone_leases`)**:
  - Defaults weekly affiliate signup QA checks to **Sign in with Google (`google_sso`)** using the phone's signed-in Google account (zero passwords typed or stored).
  - Never attempts to solve or bypass CAPTCHAs or human-verification challenges. When a DOM or canvas CAPTCHA gate appears (`gl_trial.py` + `gl_captcha.py`), the phone pauses cleanly in `Handoff` under a durable 5-minute countdown lease (`I'm on it (+5 min)` claim extension, `Refresh Screen` live preview).
  - Once an operator clears **only** the CAPTCHA in GeeLark and clicks **`CAPTCHA Solved — Resume Trial`** (`handoff_resume`), the runner fast-attaches to the already-open Chrome tab (`resume_session=True`), finishes Google OAuth and onboarding fields, captures a final proof screenshot, marks both `Handoff` and `Trials` complete, and powers off the phone automatically (with a 5-second background reaper auto-stopping unanswered phones via `/open/v1/phone/stop`).
- **Daily Cloud-Minute & Per-Channel Safety Guardrails**:
  - Enforces `daily_phone_minutes` admission budgets, per-`(phone, channel)` daily like/comment caps, grounded Gemini (`gemini-2.5-flash`) video comment drafting with live client/server validation, and a shared GeeLark OpenAPI token-bucket rate limiter.

## Quick Local Start

```powershell
$env:DASHBOARD_PASSWORD = "choose-a-strong-password"
$env:GEELARK_API_TOKEN  = "your-geelark-openapi-token"
python -m dashboard            # http://127.0.0.1:8787 ; database: dashboard/data/dashboard.db
```

Or create `dashboard/.env` from [`dashboard/.env.example`](.env.example) (`chmod 600` on Linux).

## Migrate Data from a Legacy Google Sheet

1. Export editable sheet tabs to JSON and run: `python -m dashboard.importer sheet_export.json`
2. Optional historical task/cost CSV import: `python -m dashboard.importer --tasks-csv Tasks.csv --costs-csv Costs.csv`

## Verification

```bash
python -m unittest discover -s tests -p "test_*.py"
node --test tests/apps_script.test.js
```
