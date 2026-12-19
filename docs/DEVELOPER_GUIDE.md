# GeeLark Studio — Developer & Admin Guide

Technical architecture, VPS deployment, Role-Based Access Control (RBAC), Google Sign-In Trial + post-CAPTCHA continuation contract, durable Handoff phone-lease lifecycle, database migrations, and extension guide for **GeeLark Operations Studio (`v2.1`)**.

> [!IMPORTANT] Zero third-party Python dependencies
> Both the web server (`dashboard/`) and the cloud-phone automation runner (`scripts/`) use **Python 3.8+ standard library only** (`sqlite3`, `http.server`, `urllib.request`, `imaplib`, `hashlib`, `hmac`, `threading`, `subprocess`) and vanilla DOM JavaScript (`0` npm runtime packages, `0` `pip` runtime packages).

---

## System Architecture

```
Browser SPA (dashboard/static/* — zero-innerHTML DOM renderer, borderless tonal UI)
   │  HTTPS (via Caddy / nginx) — HttpOnly SameSite=Strict v2 session cookie + X-Requested-With: geelark
   ▼
dashboard/server.py (ThreadingHTTPServer)
   ├── dashboard/auth.py      -> scrypt password hashes, revocable session_gen tokens, RBAC & audit_log
   ├── dashboard/agent.py     -> Admin: Antigravity LS ConversationService + dashboard.cli
   │                          -> Operator: Sandboxed in-process ActionBroker (no raw OS shell/files)
   ├── dashboard/engine.py    -> Task planner, budget & per-channel safety gates, integrated runner supervisor
   ├── dashboard/features.py  -> Personas, Feed, Google-SSO Trials, RPA Warmup, 5-min phone_leases & reaper
   ├── dashboard/doctor.py    -> GeeLark plan/wallet monitor, TCP/API proxy checks, dead-proxy failover
   └── dashboard/store.py     -> Single-lock SQLite WAL store (dashboard/data/dashboard.db, schema v2)
          │
          │  Loopback /exec (shared GEELARK_SHEETS_SECRET)
          ▼
Integrated Background Worker (scripts/geelark.py bulk-run --only-cloud --transport api)
   ├── scripts/gl_transport.py -> ApiTransport over HTTPS openapi.geelark.com (fast-attaches to leased phones)
   ├── scripts/gl_trial.py     -> Google OAuth SSO, post-CAPTCHA adaptive resume, read-only gate detection
   └── scripts/gl_captcha.py   -> Read-only multimodal gate detector (Gemini 2.5 Flash / OpenRouter Vision)
```

---

## VPS Production Deployment

The studio runs unattended on a single Linux VPS (Debian 12 / Ubuntu 22.04+) alongside **Antigravity** and the **integrated HTTPS `ApiTransport` worker**. Because `ApiTransport` executes shell commands and screenshots over `https://openapi.geelark.com`, no local USB phones or raw internet ADB ports are required.

### 1. System User & Directory Layout

```bash
sudo apt-get update && sudo apt-get install -y python3 git caddy
sudo useradd --system --home-dir /var/lib/geelark-dashboard --create-home --shell /usr/sbin/nologin geelark
sudo mkdir -p /opt/geelark-cloud-phone /var/lib/geelark-dashboard
sudo git clone <YOUR_REPO_URL> /opt/geelark-cloud-phone
sudo mkdir -p /opt/geelark-cloud-phone/logs/shots
sudo chown -R geelark:geelark /var/lib/geelark-dashboard /opt/geelark-cloud-phone/logs
```

### 2. Configure `/etc/geelark-dashboard.env`

Copy `dashboard/.env.example` to `/etc/geelark-dashboard.env` (`chmod 600`, read by systemd):

```bash
sudo cp /opt/geelark-cloud-phone/dashboard/.env.example /etc/geelark-dashboard.env
sudo chmod 600 /etc/geelark-dashboard.env
sudo nano /etc/geelark-dashboard.env
```

### 3. Enable `systemd` Service & Caddy HTTPS Reverse Proxy

```bash
sudo cp /opt/geelark-cloud-phone/deploy/dashboard/geelark-dashboard.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now geelark-dashboard

# Configure Caddy (/etc/caddy/Caddyfile) using deploy/dashboard/Caddyfile:
# studio.yourdomain.com {
#     encode gzip
#     reverse_proxy 127.0.0.1:8787
# }
sudo systemctl reload caddy
```

### 4. Connecting Antigravity on the VPS

Admin plain-text turns in Command Studio (`#/workspace`) support two Antigravity backends plus automatic Gemini fallback:

1. **Headless Antigravity CLI (`agy`) on a Linux VPS (`systemd`)**:
   - Install `agy` under the `geelark` service user (`sudo -u geelark HOME=/var/lib/geelark-dashboard bash -c 'curl -fsSL https://antigravity.google/cli/install.sh | bash'`), authenticate once (`sudo -u geelark HOME=/var/lib/geelark-dashboard /var/lib/geelark-dashboard/.local/bin/agy login --no-browser`, or write `{"modelProvider":"gemini"}` to `/var/lib/geelark-dashboard/.gemini/antigravity-cli/settings.json` to use `GEMINI_API_KEY` headlessly), and set `AGY_CLI_BIN=/var/lib/geelark-dashboard/.local/bin/agy` in `/etc/geelark-dashboard.env`.
   - `dashboard/agent.py` drives `agy -p ... --output-format stream-json`, streaming live tool calls (`python3 -m dashboard.cli ...`) and preserving multi-turn `--conversation` IDs across turns.
2. **Antigravity Desktop / IDE Language Server**:
   - When `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` are present, Admin turns connect directly to `product.v1.ConversationService`.
3. **Automatic Fallback**:
   - When neither is configured (or if `agy` is temporarily offline), Admin turns fall back automatically to the built-in Gemini / OpenRouter JSON planner over `dashboard.cli`.

**Operator** plain-text turns **always** execute through the in-process `ActionBroker` (`agent.py:_run_broker_planner`), guaranteeing Operators can never invoke raw OS shell commands or read server files.

---

## Environment Variables Reference

| Variable | Required | Description |
| --- | --- | --- |
| `DASHBOARD_PASSWORD` | **Yes** | Initial password for the bootstrap `admin` account (also signs session HMAC keys). |
| `DASHBOARD_ADMIN_USER` | No | Username for bootstrap Admin account (default: `admin`). |
| `OPERATOR_PASSWORD` | No | Optional bootstrap password to seed an initial `operator` account on first boot. |
| `DASHBOARD_OPERATOR_USER` | No | Username for optional bootstrap Operator account (default: `operator`). |
| `GEELARK_API_TOKEN` | **Yes** (cloud) | GeeLark OpenAPI bearer token (`appId:apiKey` also supported). Powers integrated `ApiTransport` worker, RPA Warmup, Health Doctor, live Handoff screenshots, and Handoff auto-stop. |
| `GEELARK_SHEETS_SECRET` | Recommended | Shared secret authenticating `/exec` runner calls (auto-generated in memory if omitted for integrated single-host runs). |
| `DASHBOARD_DB` | No | Path to SQLite database (default: `dashboard/data/dashboard.db`; VPS: `/var/lib/geelark-dashboard/dashboard.db`). |
| `DASHBOARD_HOST` / `DASHBOARD_PORT` | No | Bind address and port (default `127.0.0.1` and `8787` behind Caddy/nginx). |
| `DASHBOARD_TZ` | No | Default IANA timezone (for example `Asia/Dhaka` or `UTC`) when `settings.timezone` is blank. |
| `RUNNER_MODE` | No | `integrated` (default when `GEELARK_API_TOKEN` is set and `RUN_URL` is unset) or `disabled`. |
| `RUNNER_TRANSPORT` | No | `api` (default HTTPS `ApiTransport`) or `adb`. |
| `GEMINI_API_KEY` | Recommended | Google Gemini API key (`gemini-2.5-flash`) for grounded video comment drafting, read-only multimodal CAPTCHA gate detection (`gl_captcha.py`), and ActionBroker NL parsing. |
| `YOUTUBE_API_KEY` | No | Optional YouTube Data API v3 key to fetch existing video comments as anti-duplication context. |
| `OPENROUTER_API_KEY` | No | Optional OpenRouter key for read-only gate screenshot classification (`gl_captcha.py`) and ActionBroker fallback when `GEMINI_API_KEY` is unset. |
| `OPENROUTER_VISION_MODEL` | No | Vision-capable model ID for OpenRouter fallback in `gl_captcha.py` (for example `qwen/qwen3-vl-30b-a3b-instruct`). Text-only models are automatically bypassed to prevent false positives. |
| `TRIAL_IMAP_HOST` / `USER` / `PASSWORD` | No | Optional shared IMAP credentials for Admin-approved alias Trial QA checks. |
| `ALERT_WEBHOOK_URL` | No | Slack / Discord / n8n webhook URL for Health Doctor alerts and human-gate Handoff notifications. |

---

## Role-Based Access Control (RBAC) & Security Model

### Roles & Capabilities

| Surface | `Operator` | `Admin` |
| --- | --- | --- |
| **UI Pages** | `Command Studio`, `Overview`, `1-Click Tasks`, `Videos`, `Feed`, `Warmup`, `Trials`, `Handoff`, `Operator Guide` | All Operator pages + `Health & Proxies`, `Users & Audit`, `Phones`, `Personas`, `Routine`, `QA targets`, `Library`, `Playbooks`, `Settings`, `Tasks`, `Reports`, `Runs`, `Phone report`, `Costs`, `Developer Guide` |
| **Queue Isolation** | Always `hold_others=False`; can cancel only own `pending` tasks (`cancel_my_task`) | Can run exclusive batches or `cancel_pending` across all users |
| **Trial Auth Modes** | `google_sso` (Sign in with Google — default) and `mail.tm` disposable inboxes (shared `imap` requires Admin `approved_auth=1`) | `google_sso`, `mail.tm`, `outlook`/`imap`, and pre-approving rows |
| **Plain-Text AI** | In-process `ActionBroker` allowlist (`OPERATOR_ALLOWED_CLI`), max 2 concurrent / 50 daily turns | Full Antigravity LS conversation + all `dashboard.cli` verbs |
| **Secrets, PII & Spend** | Raw `phone_id`s (`cloud:<id>`), proxy logins, passwords, wallet balances, and dollar rates stripped at API/CLI boundary | Masked passwords (`***`), full cost/health diagnostics |
| **Telemetry & Bulk UX (`dashboard/ux.py`)** | `GET /api/phone_peek` (redacts `phone_id` & raw proxy host), `GET /api/schedule_timeline?mode=warmup`, `GET /api/proofs`, `POST /api/action/preflight`, `POST /api/action/phone_screenshot`, and `bulk_update` on `warmup` columns | Full `phone_peek` + `phone_power_off`, `schedule_timeline?mode=routine`, and `bulk_update` across `phones`, `warmup`, and `personas` |

### Instant Session Revocation (`session_gen`)

Session cookies use signed `v2.<user_id>.<session_gen>.<exp_epoch>.<hmac_sha256>` tokens. Whenever an Admin disables an account, changes its role, or resets its password (via #/users or `python -m dashboard.cli users-*`), `users.session_gen` increments in SQLite, invalidating any existing browser cookie on the very next HTTP request.

### CLI Administration & Operations (`python -m dashboard.cli`)

```bash
# User management
python -m dashboard.cli users-list '{}'
python -m dashboard.cli users-create '{"username":"sarah","display_name":"Sarah","role":"operator","password":"ChangeMe123!"}'
python -m dashboard.cli users-reset-password '{"username":"sarah","password":"NewPassword456!"}'
python -m dashboard.cli users-disable '{"username":"sarah"}'

# Queueing & CAPTCHA Handoff workflow
python -m dashboard.cli quick-task '{"phone":"P01","task":"Watch YouTube video","value":"https://www.youtube.com/watch?v=zu_rBFlMTeY","duration_s":90}'
python -m dashboard.cli queue-trials '{"force":true,"run":true}'
python -m dashboard.cli handoff-claim '{"id":1}'
python -m dashboard.cli handoff-resume '{"id":1}'
python -m dashboard.cli handoff-complete '{"id":1}'
```

---

## Google Sign-In `trial-signup` & Timed 5-Minute Handoff Lifecycle

Cloud phones bill per minute while running. Weekly affiliate trial QA checks default to **Sign in with Google (`google_sso`)** using the phone's existing Google session (zero passwords typed or stored). Whenever a task encounters a human verification challenge (`human_verification_gate`), **no solver or bypass ever runs** — custody transfers cleanly from the worker subprocess to SQLite `phone_leases`.

### `trial-signup` Action Parameters (`scripts/gl_bulk.py:_r_trial_signup`)

| Parameter | Type / Default | Behavior |
| --- | --- | --- |
| `offer_url` | `str` (required) | Direct signup URL, or pipe-separated YouTube link + description index (e.g. `https://youtu.be/...` and `#4`) to open YouTube and tap the Nth link into Chrome. |
| `otp_inbox` | `str` (`"google_sso"`) | `"google_sso"` (default phone Google OAuth), `"mail.tm"`, or Admin-approved `"imap"` / `"outlook"`. |
| `google_sso` | `bool` (`True` for `google_sso`) | Taps full or icon-only Google SSO buttons (`find_google_sso_button`), Chrome One-Tap `"Continue as ..."`, Google account picker (`find_google_account_node`), and OAuth consent (`Allow` / `Continue`). |
| `resume_session` | `bool` (`False`) | Set to `True` by `handoff_resume`. Skips opening YouTube / reloading `offer_url`, inspects the live Chrome screen immediately after human CAPTCHA completion, and adapts from the current step (already verified, Google picker, post-SSO onboarding form, or landing page). |
| `visual_gate_check` | `bool` (`True`) | Enables read-only multimodal screenshot gate detection (`gl_captcha.classify_gate_detailed`) alongside DOM/UIAutomator checks so canvas-rendered CAPTCHAs are caught reliably. |
| `trial_id` / `handoff_id` | `int` (`0`) | Links the runner task back to `trials.id` and `handoff.id` for in-place status updates, deduplicated multi-stage Handoff re-holds, and proof screenshot attachment. |
| `success_text` | `str` | Pipe-separated confirmation phrases (default: `Welcome`, `Get Started`, `Dashboard`, `Home`). |
| `company` / `phone_number` | `str` | Onboarding form fallback values filled if post-OAuth profile fields are requested. |
| `cleanup` | `bool` (`True` on email, `False` on `google_sso`) | Closes Chrome tabs at completion without wiping the phone's signed-in Google session when `google_sso=True`. |

### End-to-End 5-Stage Custody State Machine

1. **Dual-Layer Read-Only Detection & Lease Creation**:
   - `scripts/gl_trial.py:detect_human_gate` inspects Android accessibility nodes (`text`, `desc`, `resource_id`, `hint`, plus `accounts.google.com` password / `"Verify it's you"` challenges) and `scripts/gl_captcha.py:classify_gate_detailed` performs read-only multimodal visual detection (`gemini-2.5-flash` via `GEMINI_API_KEY`, or vision-capable `OPENROUTER_VISION_MODEL`).
   - On detection, the worker saves a diagnostic screenshot and posts `blocker: human_verification_gate` to `POST /exec` (`action="report"`).
   - `Engine._open_human_gate_handoff()` creates (or updates in-place on multi-stage CAPTCHAs, preserving `claimed_by`) the `handoff` row and `phone_leases` row (`state='handoff_open'`, `expires_at = now + settings.handoff_hold_minutes` [default `5` min]) and replies `{"ok": true, "handoff_hold": true}`.
2. **Worker Custody Handoff**:
   - Only when `gl_bulk.py` receives `handoff_hold == true` from `/exec` does `cloud_worker` skip `stop_cloud()`, remove `phone_id` from `.cloud_active.json`, and leave Chrome + the `costs` row open (`note="handoff_open"`). If `/exec` was unreachable, `gl_bulk.py` fails safe and stops the phone immediately.
3. **Claim Exclusion & Live Screen Preview**:
   - While `phone_leases` holds `phone_id`, `Engine.claim()` and `Engine.devices()` withhold all queued tasks for `cloud:<phone_id>` so no worker touches the live phone.
   - Operators can click **Refresh Screen** (`POST /api/action/handoff_screenshot`) to capture a live PNG via `/open/v1/phone/screenShot` and update the Handoff card preview.
4. **Operator Claim (`I'm on it (+5 min)`) & 1-Click Resume (`CAPTCHA Solved — Resume Trial`)**:
   - `POST /api/action/handoff_claim` sets `claimed_by` and extends `expires_at` by +5 minutes.
   - After solving **only** the CAPTCHA in GeeLark, clicking **CAPTCHA Solved — Resume Trial** (`POST /api/action/handoff_resume`) releases the `phone_leases` claim lock, enqueues `trial-signup` with `resume_session=True`, and wakes the integrated runner.
   - `scripts/gl_transport.py:cloud_up` detects that the leased cloud phone already reports `state == "device"` and `sys.boot_completed == "1"` and **fast-attaches without calling `/open/v1/phone/start`**, preserving the live Chrome tab.
   - If the CAPTCHA was still on screen (or a second CAPTCHA appears later), the same Handoff card re-opens in-place with a fresh 5-minute lease; once signup succeeds, both `trials` (`status='active'`, `evidence='<run_id>/<shot>.png'`) and `handoff` (`done=1`) complete and the phone powers off automatically.
5. **Manual Completion or 5-Second Reaper Auto-Stop**:
   - Clicking **Complete & Power Off** (`handoff_complete`) calls `/open/v1/phone/stop` on the priority OpenAPI lane, closes the open `costs` row with exact elapsed minutes, deletes `phone_leases`, and marks any linked `trials` row `active`.
   - If the timer expires unanswered, `App.start_lease_reaper()` (polling every 5 seconds, plus on startup) calls `/open/v1/phone/stop`, closes `costs`, marks the Handoff card `Timed out (phone powered off automatically)`, and marks any linked `trials` row `handoff_expired`. If `/open/v1/phone/stop` fails 3+ times, an urgent webhook and Overview banner fires.

---

## Database Schema, Backups & Retention

- **WAL & Concurrency**: `Store` (`dashboard/store.py`) enables `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA busy_timeout=10000`, and `BEGIN IMMEDIATE` write transactions under a re-entrant lock.
- **Automatic Pre-Migration Snapshot**: Before migrating an existing database to `TARGET_SCHEMA_VERSION = 2`, `Store._migrate()` uses `sqlite3.Connection.backup()` to write an atomic snapshot at `<dashboard.db>.bak-v<old_version>`.
- **Rollback**: Stop `geelark-dashboard`, copy `dashboard.db.bak-v1` over `dashboard.db` (removing `-wal` and `-shm` files), and start the previous release.
- **Disk & Row Retention (`Engine.trim()`)**:
  - Terminal `tasks` and `logs/shots/<run_id>/` + `logs/bulk-*.jsonl` artifacts older than `settings.keep_days` (default 14 days) are pruned automatically.
  - `chat_sessions` / `chat_messages` prune after 30 days; `reports`, `phone_report`, and `audit_log` keep 90 days; `costs` keeps 400 days.

---

## Extending Actions & Running Tests

### Adding a New Runner Action or Operator Action

1. **Runner step (`scripts/gl_bulk.py`)**: Register the validated handler in `ACTIONS` (using `ctx` methods over `AdbTransport` / `ApiTransport` — never raw unquoted shell input) and add the action name to `allowed_actions` in `dashboard/seed/seed.json` (and `sheets/apps_script.gs` `ALLOWED_ACTIONS` so parity tests stay green).
2. **Dashboard / Operator exposure**:
   - Add a Library entry in `dashboard/seed/seed.json` (or via #/library) to make it selectable in **1-Click Tasks**, **Routine**, and **Playbooks**.
   - If adding a new `/api/action/<name>` or `dashboard.cli` verb that Operators should access, add it explicitly to `OPERATOR_ALLOWED_ACTIONS` and `OPERATOR_ALLOWED_CLI` in `dashboard/auth.py` (default-deny).

### Running the Verification Suites

```bash
# 1. Full Python test suite (dashboard RBAC, Google-SSO trials, Handoff resume, transports, bulk runner, doc guards)
python -m unittest discover -s tests -p "test_*.py"

# 2. Frontend JavaScript syntax check across all static bundles
node --check dashboard/static/core.js
node --check dashboard/static/app.js
node --check dashboard/static/workspace.js
node --check dashboard/static/pages_a.js
node --check dashboard/static/pages_b.js
node --check dashboard/static/pages_c.js

# 3. Legacy Apps Script parity suite
node --test tests/apps_script.test.js
```
