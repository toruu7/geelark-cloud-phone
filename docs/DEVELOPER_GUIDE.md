# GeeLark Studio: Developer & Admin Guide

Architecture, visual admin workflows, Linux VPS deployment, Role-Based Access Control (RBAC), Google Sign-In trials with on-phone Gmail OTP reading, 5-minute Handoff phone leases, database backups, and test commands for **GeeLark Operations Studio (`v2.2`)**.

> [!IMPORTANT] Zero third-party Python runtime packages
> Both the web server (`dashboard/`) and the cloud-phone runner (`scripts/`) run on **Python 3.8+ standard library** (`sqlite3`, `http.server`, `urllib.request`, `imaplib`, `hashlib`, `hmac`, `threading`, `subprocess`, plus optional `Pillow` for pixel and gate checks) and zero-`innerHTML` vanilla JavaScript (`0` npm runtime packages).

---

## System Architecture

```
Browser SPA (dashboard/static/* : zero-innerHTML DOM UI, Light and Dark themes)
   │  HTTPS (via Caddy or nginx) : HttpOnly SameSite=Strict v2 session cookie + X-Requested-With: geelark
   ▼
dashboard/server.py (ThreadingHTTPServer)
   ├── dashboard/auth.py      -> scrypt password hashes, revocable session_gen cookies, RBAC, audit_log
   ├── dashboard/agent.py     -> Admin: Antigravity CLI or LS ConversationService + dashboard.cli
   │                          -> Operator: Sandboxed in-process ActionBroker (no OS shell or file access)
   ├── dashboard/engine.py    -> Task planner, daily minute & channel safety caps, worker supervisor
   ├── dashboard/features.py  -> Personas, Feed, Google-SSO Trials, RPA Warmup, 5-min phone_leases & reaper
   ├── dashboard/ux.py        -> Live Device Peek, 24h Schedule Timeline, Pre-Flight Pill, Proof Gallery, Bulk Ops
   ├── dashboard/doctor.py    -> GeeLark plan & balance monitor, proxy checks, automatic spare-proxy failover
   └── dashboard/store.py     -> Single-lock SQLite WAL database (dashboard/data/dashboard.db, schema v2)
          │
          │  Loopback /exec (shared GEELARK_SHEETS_SECRET)
          ▼
Integrated Background Worker (scripts/geelark.py bulk-run --only-cloud --transport api)
   ├── scripts/gl_transport.py -> ApiTransport over HTTPS openapi.geelark.com (attaches directly to leased phones)
   ├── scripts/gl_trial.py     -> Google OAuth SSO, 5-8 digit Gmail & notification OTP reader, gate detector
   └── scripts/gl_captcha.py   -> Read-only multimodal gate detector (Gemini 2.5 Flash / OpenRouter Vision)
```

---

## Admin Visual Walkthroughs

### 1. Fleet Phones & Live Device Peek (`#/phones`)

Open **Phones** (#/phones) to manage cloud Android profiles, group assignments (`Watch 1`, `Watch 2`, `Hold`), readiness checks, and live phone previews. You can also click any `P01`..`P20` badge anywhere in the dashboard to open **Device Peek**.

![Fleet Phones & Live Device Peek Walkthrough](../dashboard/static/guide/09_admin_phones_and_peek.png "Fleet Phones (#/phones): Phone profile cards, Phone-bezel Live Device Peek drawer, daily quota meters, and Emergency Power Off")

- **1. Phone Profile Cards & Bulk Selection**: Turn phones on or off, check group assignment (`Watch 1`), readiness status (`Ready`), and masked proxy (`socks5://***@host:port`), or tick multiple checkboxes to move groups, run readiness checks, or swap proxies in bulk.
- **2. Live Phone Screen Frame**: Clicking any `.phone-tag` (`P01`) or **`Peek`** opens the **Device Peek** drawer (`GET /api/phone_peek?phone=P01`) with the phone's latest screen inside a device frame.
- **3. Active Persona, Proxy & Daily Quotas**: Shows the active YouTube channel on that phone, proxy status, and today's billed minutes, likes, and comments. (When an **Operator** opens Device Peek, raw `phone_id` values and proxy hosts are automatically hidden by `dashboard/ux.py`).
- **4. Live Screenshot & `Emergency Power Off`**: Click **`Refresh Screen`** (`POST /api/action/phone_screenshot`) to pull a fresh live PNG from a running cloud phone, **`Queue Check`** to verify sign-in and English keyboard readiness, or **`Emergency Power Off`** (`POST /api/action/phone_power_off`, Admin only) to stop `/open/v1/phone/stop` right away and close open billing rows.

### 2. Health Doctor & Automatic Proxy Failover (`#/health`)

Open **Health & Proxies** (#/health) to check your GeeLark plan and wallet minutes, test every phone's proxy, spot duplicate IPs across phones, and automatically replace dead proxies from your spare pool.

![Health & Proxy Doctor Walkthrough](../dashboard/static/guide/10_admin_health_and_proxies.png "Health & Proxy Doctor (#/health): Health check and auto-heal buttons, report box, Spare Proxy Pool filters, and proxy cards")

- **1. Health Check & Auto-Heal Controls**:
  - **`Run Health Check`** (`doctor_check`) checks your GeeLark plan and balance, tests each phone's proxy, and warns if two phones share the same outbound IP.
  - **`Auto-Heal Dead Proxies`** (`doctor_heal`) replaces any unreachable or duplicate phone proxy with a working unused proxy from **Spare Proxy Pool** and updates the profile in GeeLark.
  - **`Sync Proxies from GeeLark`** (`sync_proxies`) imports saved proxies directly from your GeeLark account.
- **2. Diagnosis Report Box**: Shows plan status, available minutes, worker health, and any phones needing attention.
- **3. Spare Proxy Pool Filters & `+ Add Spare Proxy`**: Filter between **All**, **Available Spares**, **Assigned**, and **Unreachable** proxies, or add new `socks5` and `http` spares.
- **4. Proxy Cards**: Toggle whether a spare proxy can be used for automatic failover, check which phone (`P01`..`P20`) uses each proxy, or click **Edit** to update credentials (passwords are write-only and always masked as `***` when read).

### 3. Playbooks Visual Workflow Builder (`#/playbooks`)

Open **Playbooks** (#/playbooks) to build multi-step phone sequences visually on an interactive node canvas (`dashboard/static/playbooks_flow.js`) stored in the `playbooks` SQLite table.

![Playbooks Visual Node Canvas Walkthrough](../dashboard/static/guide/08_admin_playbooks_canvas.png "Playbooks (#/playbooks): Workflows list and starter templates, Auto-Arrange and Test Run toolbar, node canvas, and right-side step inspector")

- **1. Workflows List & 1-Click Starters**: Switch between playbooks, create a new workflow, or add a multi-step starter template (*Warm Watch + Shorts Session*, *Channel Switch + Target Watch*, *Quick Readiness & Screen Check*).
- **2. `Auto-Arrange`, `+ Add Node` & `Test Run`**: Arrange nodes into clean rows, add steps, switch to **Step List** view, or run an immediate **Test Run** on any phone or group.
- **3. Node Canvas & `+` Wire Buttons**: Zoom with `Ctrl + Wheel` (`32%` to `155%`), drag empty space to pan, drag nodes to reorder, and click **`+`** on any wire to insert a Library action between two steps.
- **4. Step Settings Panel**: Configure the Task Library action, target URL or `{value}` input, duration presets, step order, and notes.

---

## Linux VPS Production Setup

The dashboard runs unattended on a single Linux VPS (Debian 12 or Ubuntu 22.04+) alongside **Antigravity (`agy`)** and the **integrated HTTPS `ApiTransport` worker**. Because `ApiTransport` runs commands and screenshots over `https://openapi.geelark.com`, you do not need local USB phones or open ADB firewall ports.

### 1. Create Service User & Clone Repository

```bash
sudo apt-get update && sudo apt-get install -y python3 git caddy
sudo useradd --system --home-dir /var/lib/geelark-dashboard --create-home --shell /usr/sbin/nologin geelark
sudo mkdir -p /opt/geelark-cloud-phone /var/lib/geelark-dashboard
sudo git clone <YOUR_REPO_URL> /opt/geelark-cloud-phone
sudo mkdir -p /opt/geelark-cloud-phone/logs/shots
sudo chown -R geelark:geelark /var/lib/geelark-dashboard /opt/geelark-cloud-phone/logs
```

### 2. Configure `/etc/geelark-dashboard.env`

Copy `dashboard/.env.example` to `/etc/geelark-dashboard.env` (`chmod 600`, loaded by `systemd`):

```bash
sudo cp /opt/geelark-cloud-phone/dashboard/.env.example /etc/geelark-dashboard.env
sudo chmod 600 /etc/geelark-dashboard.env
sudo nano /etc/geelark-dashboard.env
```

### 3. Start `systemd` Service & Caddy HTTPS Proxy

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

### 4. Connect Antigravity on the VPS

By default every Command Studio turn, Admin or Operator, runs through the built-in **ActionBroker**: an AI planner picks commands from a fixed list and each one is checked against the user's role. Nothing runs a shell.

The Antigravity agent below is different: it can run **any** shell command on the server, as the `geelark` user, and anything it reads in fleet data could steer it. It is off unless you set `COMMAND_STUDIO_FULL_AGENT=1`. When it is on, its process gets no secrets from the dashboard's environment (only OS basics, `AGY_CLI_*` and `DASHBOARD_DB`), its prompt carries counts and phone labels but no free text from notes or alerts, and every turn is written to the audit log as `full_agent_turn`. Note that the agent can still run `python -m dashboard.cli`, which loads `/etc/geelark-dashboard.env` itself, so keep that file readable by root only if you turn the agent on.


1. **Headless Antigravity CLI (`agy`) on Linux (`systemd`)**:
   - Install `agy` under the `geelark` user (`sudo -u geelark HOME=/var/lib/geelark-dashboard bash -c 'curl -fsSL https://antigravity.google/cli/install.sh | bash'`), sign in once (`sudo -u geelark HOME=/var/lib/geelark-dashboard /var/lib/geelark-dashboard/.local/bin/agy login --no-browser`), and set `AGY_CLI_BIN=/var/lib/geelark-dashboard/.local/bin/agy` in `/etc/geelark-dashboard.env`.
   - `dashboard/agent.py` calls `agy -p ... --output-format stream-json` (plus `--dangerously-skip-permissions` only if you also set `AGY_CLI_SKIP_PERMISSIONS=1`) using your signed-in account's default model (or `AGY_CLI_MODEL` if you set a specific `agy models` ID), streams live `dashboard.cli` tool calls, and keeps multi-turn `--conversation` context across messages.
2. **Antigravity Desktop / IDE Language Server**:
   - When `COMMAND_STUDIO_FULL_AGENT=1`, `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` are set, Admin turns talk directly to `product.v1.ConversationService`.
3. **Built-In Planner (the default)**:
   - Without `COMMAND_STUDIO_FULL_AGENT=1`, or if `agy` is temporarily offline, Admin turns use the built-in Gemini / OpenRouter / local command dispatcher over the allowlisted `dashboard.cli` commands.

**Operator** commands **always** run through the in-process `ActionBroker` allowlist (`agent.py:_run_broker_planner`), so Operators can never run raw OS shell commands or read server files.

---

## Environment Variables Reference

| Variable | Required | Description |
| --- | --- | --- |
| `DASHBOARD_PASSWORD` | **Yes** | Initial password for the bootstrap `admin` account (also signs session cookies). |
| `DASHBOARD_ADMIN_USER` | No | Username for the bootstrap Admin account (default: `admin`). |
| `OPERATOR_PASSWORD` | No | Optional password to create an initial `operator` account on first boot. |
| `DASHBOARD_OPERATOR_USER` | No | Username for the optional initial Operator account (default: `operator`). |
| `GEELARK_API_TOKEN` | **Yes** (cloud) | GeeLark OpenAPI token (`appId:apiKey` also supported). Powers the `ApiTransport` worker, RPA Warmup, Health Doctor, live screenshots, and Handoff auto-stop. |
| `GEELARK_SHEETS_SECRET` | Recommended | Shared secret for loopback `/exec` worker requests (auto-generated in memory if unset on single-host runs). |
| `DASHBOARD_DB` | No | Path to SQLite database (default: `dashboard/data/dashboard.db`; VPS: `/var/lib/geelark-dashboard/dashboard.db`). |
| `DASHBOARD_HOST` / `DASHBOARD_PORT` | No | Bind host and port (default `127.0.0.1` and `8787`). |
| `DASHBOARD_TZ` | No | Default IANA time zone (for example `Asia/Dhaka` or `UTC`). |
| `RUNNER_MODE` | No | `integrated` (default when `GEELARK_API_TOKEN` is set and `RUN_URL` is blank) or `disabled`. |
| `RUNNER_TRANSPORT` | No | `api` (default HTTPS `ApiTransport`) or `adb`. |
| `AGY_CLI_BIN` | No | Path to the `agy` binary on the VPS (for example `/var/lib/geelark-dashboard/.local/bin/agy`). |
| `COMMAND_STUDIO_FULL_AGENT` | No | `1` lets Admin turns use the Antigravity agent, which can run any shell command on the server. Default off. |
| `AGY_CLI_SKIP_PERMISSIONS` | No | `1` adds `--dangerously-skip-permissions` to `agy`. Default off; needs `COMMAND_STUDIO_FULL_AGENT=1`. |
| `AGY_CLI_MODEL` | No | Optional explicit `agy models` slug for headless CLI runs (leave unset to use your signed-in account default). |
| `GEMINI_API_KEY` | Recommended | Google Gemini API key (`gemini-2.5-flash`) for video comment drafting, read-only visual gate detection (`gl_captcha.py`), and fallback NL planning. |
| `YOUTUBE_API_KEY` | No | Optional YouTube Data API v3 key to check existing video comments against duplicates. |
| `OPENROUTER_API_KEY` | No | Optional OpenRouter key for visual gate classification and fallback planning when `GEMINI_API_KEY` is unset. |
| `OPENROUTER_VISION_MODEL` | No | Vision model ID for OpenRouter in `gl_captcha.py` (for example `qwen/qwen3-vl-30b-a3b-instruct`). |
| `TRIAL_IMAP_HOST` / `USER` / `PASSWORD` | No | Optional shared IMAP login for Admin-approved email Trial QA rows. |
| `ALERT_WEBHOOK_URL` | No | Slack, Discord, or n8n webhook URL for Health Doctor warnings and Handoff alerts. |

---

## Role Permissions (RBAC) & Security

### Operator vs. Admin Access

| Area | `Operator` | `Admin` |
| --- | --- | --- |
| **Pages** | `Command Studio`, `Overview`, `1-Click Tasks`, `Videos`, `Feed`, `Warmup`, `Trials`, `Handoff`, `Operator Guide` | All Operator pages plus `Health & Proxies`, `Users & Audit`, `Phones`, `Personas`, `Routine`, `QA targets`, `Library`, `Playbooks`, `Settings`, `Tasks`, `Reports`, `Runs`, `Phone report`, `Costs`, `Developer & Admin Guide` |
| **Queue Isolation** | Always `hold_others=False`; can cancel only own waiting tasks (`cancel_my_task`) | Can run exclusive batches or `cancel_pending` across all users |
| **Trial Login Modes** | `google_sso` (Sign in with Google, default) and `mail.tm` disposable inboxes | `google_sso`, `mail.tm`, `outlook`/`imap`, and approving shared IMAP rows |
| **Plain-Text Chat** | In-process `ActionBroker` allowlist (`OPERATOR_ALLOWED_CLI`), max 2 active / 50 daily turns | Full Antigravity CLI/LS session and all `dashboard.cli` commands |
| **Secrets & Billing** | Raw `phone_id` values, proxy logins, passwords, wallet balances, and dollar rates stripped on the server | Masked passwords (`***`), full cost and proxy diagnostics |
| **Device Peek & Bulk Actions** | `GET /api/phone_peek` (hides `phone_id` and raw proxy host), `schedule_timeline?mode=warmup`, `proofs`, `preflight`, `phone_screenshot`, and `bulk_update` on `warmup` | Full `phone_peek` + `phone_power_off`, `schedule_timeline?mode=routine`, and `bulk_update` across `phones`, `warmup`, and `personas` |

### Instant Session Revocation (`session_gen`)

Session cookies use signed `v2.<user_id>.<session_gen>.<exp_epoch>.<hmac_sha256>` tokens. Whenever an Admin disables a user, changes their role, or resets their password (in `#/users` or via `python -m dashboard.cli users-*`), `users.session_gen` increments in SQLite and invalidates any open browser session on the very next request.

### CLI Commands (`python -m dashboard.cli`)

```bash
# Manage team accounts
python -m dashboard.cli users-list '{}'
python -m dashboard.cli users-create '{"username":"sarah","display_name":"Sarah","role":"operator","password":"ChangeMe123!"}'
python -m dashboard.cli users-reset-password '{"username":"sarah","password":"NewPassword456!"}'
python -m dashboard.cli users-disable '{"username":"sarah"}'

# Queue tasks, inspect phones, and handle Handoff checks
python -m dashboard.cli quick-task '{"phone":"P01","task":"Watch YouTube video","value":"https://www.youtube.com/watch?v=zu_rBFlMTeY","duration_s":90}'
python -m dashboard.cli phone-peek '{"phone":"P01"}'
python -m dashboard.cli queue-trials '{"force":true,"run":true}'
python -m dashboard.cli handoff-claim '{"id":1}'
python -m dashboard.cli handoff-resume '{"id":1}'
python -m dashboard.cli handoff-complete '{"id":1}'
```

---

## Google Sign-In `trial-signup`, On-Phone Gmail OTP & 5-Minute Handoff Leases

Cloud phones bill per minute while turned on. Weekly affiliate trial checks default to **Sign in with Google (`google_sso`)** using the phone's signed-in Google account (no passwords stored). Whenever a site shows a human verification challenge (`human_verification_gate`) or an email code has not arrived yet, **no CAPTCHA solver or bypass ever runs**. Instead, phone power custody moves cleanly to SQLite `phone_leases`.

![Handoff Custody & 5-Minute Lease Controls](../dashboard/static/guide/07_handoff_5min_window.png "Handoff (#/handoff): 5-minute lease timer, I'm on it (+5 min) extension, live phone preview, Resume Trial, and Complete & Power Off")

### `trial-signup` Parameters (`scripts/gl_bulk.py:_r_trial_signup`)

| Parameter | Type / Default | What it does |
| --- | --- | --- |
| `offer_url` | `str` (required) | Direct trial URL, or YouTube URL + pipe + description link number (such as `https://youtu.be/...` and `#3`) to open YouTube, tap the link, and promote Custom Tabs into full `com.android.chrome`. |
| `otp_inbox` | `str` (`"google_sso"`) | `"google_sso"` (phone Google account + on-phone Gmail OTP reader), `"mail.tm"`, or Admin-approved `"imap"` / `"outlook"`. |
| `google_sso` | `bool` (`True` for `google_sso`) | Taps full or icon Google sign-in buttons (`find_google_sso_button`), Chrome One-Tap, the Google account picker (`find_google_account_node`), OAuth consent, and 5-8 digit Gmail OTP codes (`fetch_on_device_gmail_otp`). |
| `resume_session` | `bool` (`False`) | Set to `True` by `handoff_resume`. Skips reloading `offer_url`, checks the live Chrome screen right away, and continues from the current step (verified workspace, email OTP screen, Google picker, onboarding form, or landing page). |
| `visual_gate_check` | `bool` (`True`) | Runs read-only screenshot gate detection (`gl_captcha.classify_gate_detailed`) alongside UI tree checks so canvas CAPTCHAs pause cleanly in Handoff. |
| `trial_id` / `handoff_id` | `int` (`0`) | Links the worker task back to `trials.id` and `handoff.id` so multi-step handoffs update the same card in place. |
| `success_text` | `str` | Pipe-separated confirmation words (default: `Welcome`, `Get Started`, `Dashboard`, `Home`). |
| `company` / `phone_number` | `str` | Values filled automatically if post-login onboarding fields ask for company or phone number. |
| `cleanup` | `bool` (`True` on email, `False` on `google_sso`) | Closes Chrome at completion without clearing the phone's Google login when `google_sso=True`. |

### How Phone Custody & Gmail OTP Work Step by Step

1. **Automatic On-Phone Gmail & Notification OTP Read (`google_sso`)**:
   - When a site like Zoho (`accounts.zoho.com`) shows `Verify your email address` (`Enter OTP` / `7-digit verification code`) after Google login or CAPTCHA clearance, `gl_trial.is_otp_screen` detects it right away without wasting time scrolling.
   - `fetch_on_device_gmail_otp` checks `dumpsys notification --noredact` first (no app switch needed if the push notification arrived), then opens `com.google.android.gm`, pulls to refresh, reads the exact N-digit code (ignoring footer years like `© 2026`), switches back to `com.android.chrome`, focuses `Enter OTP` (skipping Chrome's URL bar and `Resend OTP`), types the code, and taps `Verify`.
   - If the email has not arrived after ~20 seconds, `_r_trial_signup` returns `blocker: "human_verification_gate"` (`email_otp_required`) so `Engine._open_human_gate_handoff()` keeps the phone open under a 5-minute lease with **`I'm on it (+5 min)`** and **`OTP Entered, Resume Trial`** instead of shutting the phone down.
2. **Read-Only CAPTCHA Detection & 5-Minute Lease**:
   - `gl_trial.py:detect_human_gate` and `gl_captcha.py:classify_gate_detailed` detect DOM or canvas CAPTCHAs read-only, save a screenshot, and report `blocker: human_verification_gate` to `POST /exec`.
   - `Engine._open_human_gate_handoff()` creates or renews the `handoff` card and `phone_leases` row (`state='handoff_open'`, `expires_at = now + 5m`, Marker `1`) and returns `{"ok": true, "handoff_hold": true}` so `cloud_worker` leaves the phone and Chrome tab open.
3. **Task Hold, `+5 min` Claim & 1-Click Resume**:
   - While `phone_leases` holds `phone_id`, `Engine.claim()` holds back all other queued tasks for `cloud:<phone_id>`.
   - Clicking **`I'm on it (+5 min)`** (Marker `2`) sets `claimed_by` and adds 5 minutes; **`Refresh Screen`** (Marker `5`) grabs a live screenshot via `/open/v1/phone/screenShot` (Marker `3`).
   - Clicking **`CAPTCHA Solved, Resume Trial`** or **`OTP Entered, Resume Trial`** (Marker `4`) queues `trial-signup` with `resume_session=True`, and `ApiTransport` attaches directly to the running phone without restarting Chrome.
4. **Manual Completion or 5-Second Reaper Shutdown**:
   - Clicking **`Complete & Power Off`** (Marker `5`) or letting `App.start_lease_reaper()` reach `00:00` calls `/open/v1/phone/stop` on the priority OpenAPI lane, closes the open `costs` row with exact elapsed minutes, and clears `phone_leases`.

---

## Database Backups & Retention

- **SQLite WAL & Locking**: `Store` (`dashboard/store.py`) runs with `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA busy_timeout=10000`, and `BEGIN IMMEDIATE` write transactions under one re-entrant lock.
- **Pre-Migration Backup**: Before upgrading an existing database to `TARGET_SCHEMA_VERSION = 2`, `Store._migrate()` writes an automatic backup file at `<dashboard.db>.bak-v<old_version>`.
- **Rollback**: Stop `geelark-dashboard`, copy `dashboard.db.bak-v1` over `dashboard.db` (removing `-wal` and `-shm` files), and start the previous version.
- **Automatic Cleanup (`Engine.trim()`)**:
  - Finished `tasks` and `logs/shots/<run_id>/` files older than `settings.keep_days` (default 14 days) are cleaned up automatically.
  - `chat_sessions` and `chat_messages` keep 30 days; `reports`, `phone_report`, and `audit_log` keep 90 days; `costs` keeps 400 days.

---

## Adding New Actions & Running Tests

### Adding a New Runner or Dashboard Action

1. **Runner action (`scripts/gl_bulk.py`)**: Add the validated handler to `ACTIONS` and include the action name in `allowed_actions` inside `dashboard/seed/seed.json` (and `ALLOWED_ACTIONS` in `sheets/apps_script.gs` so parity tests pass).
2. **Dashboard exposure**:
   - Add a Library row in `dashboard/seed/seed.json` (or in `#/library`) so it appears in **1-Click Tasks**, **Routine**, and **Playbooks**.
   - If Operators should be able to call a new `/api/action/<name>` or `dashboard.cli` verb, add it to `OPERATOR_ALLOWED_ACTIONS` and `OPERATOR_ALLOWED_CLI` in `dashboard/auth.py`.

### Running Tests

```bash
# 1. Full Python test suite (RBAC, Google-SSO trials, Gmail OTP, Handoff leases, 24-route JS smoke test, bulk runner)
python -m unittest discover -s tests -p "test_*.py"

# 2. Frontend JavaScript syntax & 24-route headless runtime check
node tests/js_smoke_all_pages.js

# 3. Legacy Apps Script parity suite
node --test tests/apps_script.test.js
```
