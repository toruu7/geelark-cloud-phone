# GeeLark Studio — Developer & Admin Guide

Technical architecture, visual admin walkthroughs, VPS deployment, Role-Based Access Control (RBAC), Google Sign-In Trial + automatic on-device Gmail OTP + post-CAPTCHA continuation contract, durable Handoff phone-lease lifecycle, database migrations, and extension guide for **GeeLark Operations Studio (`v2.2`)**.

> [!IMPORTANT] Zero third-party Python runtime dependencies
> Both the web server (`dashboard/`) and the cloud-phone automation runner (`scripts/`) run on **Python 3.8+ standard library** (`sqlite3`, `http.server`, `urllib.request`, `imaplib`, `hashlib`, `hmac`, `threading`, `subprocess`, plus optional `Pillow` for pixel/gate diagnostics) and zero-`innerHTML` vanilla DOM JavaScript (`0` npm runtime packages).

---

## System Architecture

```
Browser SPA (dashboard/static/* — zero-innerHTML DOM renderer, borderless Light/Dark tonal UI)
   │  HTTPS (via Caddy / nginx) — HttpOnly SameSite=Strict v2 session cookie + X-Requested-With: geelark
   ▼
dashboard/server.py (ThreadingHTTPServer)
   ├── dashboard/auth.py      -> scrypt password hashes, revocable session_gen tokens, RBAC & audit_log
   ├── dashboard/agent.py     -> Admin: Antigravity CLI/LS ConversationService + dashboard.cli
   │                          -> Operator: Sandboxed in-process ActionBroker (no raw OS shell/files)
   ├── dashboard/engine.py    -> Task planner, budget & per-channel safety gates, integrated runner supervisor
   ├── dashboard/features.py  -> Personas, Feed, Google-SSO Trials, RPA Warmup, 5-min phone_leases & reaper
   ├── dashboard/ux.py        -> Live Device Peek, 24h Schedule Timeline, Pre-Flight Impact, Proof Gallery, Bulk Ops
   ├── dashboard/doctor.py    -> GeeLark plan/wallet monitor, TCP/API proxy checks, dead-proxy failover
   └── dashboard/store.py     -> Single-lock SQLite WAL store (dashboard/data/dashboard.db, schema v2)
          │
          │  Loopback /exec (shared GEELARK_SHEETS_SECRET)
          ▼
Integrated Background Worker (scripts/geelark.py bulk-run --only-cloud --transport api)
   ├── scripts/gl_transport.py -> ApiTransport over HTTPS openapi.geelark.com (fast-attaches to leased phones)
   ├── scripts/gl_trial.py     -> Google OAuth SSO, 5-8 digit Gmail/Notification OTP parser, gate detection
   └── scripts/gl_captcha.py   -> Read-only multimodal gate detector (Gemini 2.5 Flash / OpenRouter Vision)
```

---

## Visual Admin Operations Walkthrough

### 1. Fleet Phones & Live Device Peek Drawer (`#/phones`)

Admins manage cloud Android profiles, group pools (`Watch 1`, `Watch 2`, `Hold`), engagement readiness, and instant device inspection from **Phones** (#/phones) — or by clicking any `P01`..`P20` badge anywhere in the Studio.

![Fleet Phones & Live Device Peek Walkthrough](../dashboard/static/guide/09_admin_phones_and_peek.png "Fleet Phones (#/phones) — Profile cards with masked proxies, Phone-bezel Live Device Peek drawer, quota meters, and Emergency Power Off")

- **Marker `1` — Fleet Profile Cards & Multi-Select**: Toggle individual phones on/off, verify assigned Fleet Group (`Watch 1`), Engagement Readiness (`Ready`), and masked proxy endpoint (`socks5://***@host:port`), or tick multiple phones to open the **Floating Bulk Action Dock** (*Move Group*, *Enable/Disable*, *Queue Readiness Check*).
- **Marker `2` — Phone-Bezel Live Screen Frame**: Clicking any `.phone-tag` (`P01`) or **`Peek`** slides open the **Device Peek** drawer (`GET /api/phone_peek?phone=P01`) displaying the latest captured phone screen inside a hardware bezel frame.
- **Marker `3` — Active Persona, Proxy & Daily Quota Telemetry**: Displays the phone's currently active YouTube channel persona, proxy readiness note, and today's billed phone-minutes, likes, and comments. (When an **Operator** opens Device Peek, raw `phone_id`s and proxy hosts are automatically redacted by `dashboard/ux.py`).
- **Marker `4` — Live Screen Capture & `Emergency Power Off`**: Click **`Refresh Screen`** (`POST /api/action/phone_screenshot`) to pull a fresh live PNG from a running cloud phone, **`Queue Check`** to run keyboard/sign-in readiness verification, or **`Emergency Power Off`** (`POST /api/action/phone_power_off`, Admin-only) to stop `/open/v1/phone/stop` immediately and close open billing rows.

### 2. Health Doctor & Automatic Dead-Proxy Failover (`#/health`)

Open **Health & Proxies** (#/health) to verify GeeLark subscription status, bonus/wallet minutes, outbound proxy reachability, IP collisions, and automatic spare-proxy failover.

![Health & Proxy Doctor Walkthrough](../dashboard/static/guide/10_admin_health_and_proxies.png "Health & Proxy Doctor (#/health) — Diagnostic toolbar, pre-flight report panel, Spare Proxy Pool filters, and failover proxy cards")

- **Marker `1` — Diagnostic & Auto-Heal Toolbar**:
  - **`Run Health Check`** (`doctor_check`) probes the GeeLark OpenAPI plan/balance endpoint, tests every phone's proxy, and flags duplicate outbound IPs across phones.
  - **`Auto-Heal Dead Proxies`** (`doctor_heal`) automatically swaps any unreachable or colliding phone proxy with a verified healthy proxy from the **Spare Proxy Pool** and pushes the update to GeeLark.
  - **`Sync Proxies from GeeLark`** (`sync_proxies`) imports configured proxies directly from your GeeLark account.
- **Marker `2` — Pre-Flight Diagnosis Report Panel**: Summarizes plan validity, remaining minutes, runner connectivity, and actionable warnings.
- **Marker `3` — Spare Proxy Pool Filters & `+ Add Spare Proxy`**: Filter between **All**, **Available Spares**, **Assigned**, and **Unreachable** proxies, or add new `socks5`/`http` spares.
- **Marker `4` — Proxy Assignment & Failover Cards**: Toggle whether a spare proxy is eligible for automatic failover, inspect which phone (`P01`..`P20`) holds each proxy, or click **Edit** to update credentials (passwords are write-only and masked as `***` on read).

### 3. Playbooks Visual Node Workflow Studio (`#/playbooks`)

Open **Playbooks** (#/playbooks) to author multi-step phone sequences visually on a pan-and-zoom node graph (`dashboard/static/playbooks_flow.js`) backed directly by the `playbooks` SQLite table.

![Playbooks Visual Node Canvas Walkthrough](../dashboard/static/guide/08_admin_playbooks_canvas.png "Playbooks (#/playbooks) — Workflows & 1-Click Starters rail, Auto-Arrange / Test Run toolbar, serpentine node canvas, and Node Inspector")

- **Marker `1` — Workflows Rail & 1-Click Starters**: Select an existing playbook, create a new named workflow, or instantiate a multi-step template (*Warm Watch + Shorts Session*, *Channel Switch + Target Watch*, *Quick Readiness & Screen Check*).
- **Marker `2` — `Auto-Arrange`, `+ Add Node` & `Test Run`**: Re-layout nodes into a 3-column serpentine grid, append steps, toggle **Step List** mode, or execute an immediate **Test Run** on any target phone/group.
- **Marker `3` — Serpentine Node Canvas & Inline `+` Wire Insertion**: Supports `Ctrl + Wheel` cursor-centered zoom (`32%–155%`), drag-panning, node dragging, and inline **`+`** buttons on every Bezier wire to splice a Library action between existing steps.
- **Marker `4` — Docked Node Inspector**: Edits `task` (from `library`), `value` (blank inherits runtime `{value}`), `duration_s` presets, step ordering, and notes, persisting atomically to SQLite.

---

## VPS Production Deployment

The studio runs unattended on a single Linux VPS (Debian 12 / Ubuntu 22.04+) alongside **Antigravity (`agy`)** and the **integrated HTTPS `ApiTransport` worker**. Because `ApiTransport` executes shell commands and screenshots over `https://openapi.geelark.com`, no local USB phones or raw internet ADB ports are required.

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
   - Install `agy` under the `geelark` service user (`sudo -u geelark HOME=/var/lib/geelark-dashboard bash -c 'curl -fsSL https://antigravity.google/cli/install.sh | bash'`), authenticate once (`sudo -u geelark HOME=/var/lib/geelark-dashboard /var/lib/geelark-dashboard/.local/bin/agy login --no-browser`), and set `AGY_CLI_BIN=/var/lib/geelark-dashboard/.local/bin/agy` in `/etc/geelark-dashboard.env`.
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
| **Plain-Text AI** | In-process `ActionBroker` allowlist (`OPERATOR_ALLOWED_CLI`), max 2 concurrent / 50 daily turns | Full Antigravity CLI/LS conversation + all `dashboard.cli` verbs |
| **Secrets, PII & Spend** | Raw `phone_id`s (`cloud:<id>`), proxy logins, passwords, wallet balances, and dollar rates stripped at API/CLI boundary | Masked passwords (`***`), full cost/health diagnostics |
| **Telemetry & Bulk UX (`dashboard/ux.py`)** | `GET /api/phone_peek` (redacts `phone_id` & raw proxy host), `GET /api/schedule_timeline?mode=warmup`, `GET /api/proofs`, `POST /api/action/preflight`, `POST /api/action/phone_screenshot`, and `bulk_update` on `warmup` columns | Full `phone_peek` + `phone_power_off`, `schedule_timeline?mode=routine`, and `bulk_update` across `phones`, `warmup`, and `personas` |

### Instant Session Revocation (`session_gen`)

Session cookies use signed `v2.<user_id>.<session_gen>.<exp_epoch>.<hmac_sha256>` tokens. Whenever an Admin disables an account, changes its role, or resets its password (via `#/users` or `python -m dashboard.cli users-*`), `users.session_gen` increments in SQLite, invalidating any existing browser cookie on the very next HTTP request.

### CLI Administration & Operations (`python -m dashboard.cli`)

```bash
# User management
python -m dashboard.cli users-list '{}'
python -m dashboard.cli users-create '{"username":"sarah","display_name":"Sarah","role":"operator","password":"ChangeMe123!"}'
python -m dashboard.cli users-reset-password '{"username":"sarah","password":"NewPassword456!"}'
python -m dashboard.cli users-disable '{"username":"sarah"}'

# Queueing & CAPTCHA / OTP Handoff workflow
python -m dashboard.cli quick-task '{"phone":"P01","task":"Watch YouTube video","value":"https://www.youtube.com/watch?v=zu_rBFlMTeY","duration_s":90}'
python -m dashboard.cli queue-trials '{"force":true,"run":true}'
python -m dashboard.cli handoff-claim '{"id":1}'
python -m dashboard.cli handoff-resume '{"id":1}'
python -m dashboard.cli handoff-complete '{"id":1}'
```

---

## Google Sign-In `trial-signup`, Automatic Gmail OTP & Timed 5-Minute Handoff Lifecycle

Cloud phones bill per minute while running. Weekly affiliate trial QA checks default to **Sign in with Google (`google_sso`)** using the phone's existing Google session (zero passwords typed or stored). Whenever a task encounters a human verification challenge (`human_verification_gate`) or an unreceived email OTP, **no CAPTCHA solver or bypass ever runs** — custody transfers cleanly from the worker subprocess to SQLite `phone_leases`.

![Handoff Custody & 5-Minute Lease Controls](../dashboard/static/guide/07_handoff_5min_window.png "Handoff (#/handoff) — 5-minute lease timer, claim/+5m extension, live phone preview, adaptive resume, and immediate power-off")

### `trial-signup` Action Parameters (`scripts/gl_bulk.py:_r_trial_signup`)

| Parameter | Type / Default | Behavior |
| --- | --- | --- |
| `offer_url` | `str` (required) | Direct signup URL, or pipe-separated YouTube link + description index (e.g. `https://youtu.be/...` and `#4`) to open YouTube, tap the Nth link, and promote Chrome Custom Tabs into standalone `com.android.chrome`. |
| `otp_inbox` | `str` (`"google_sso"`) | `"google_sso"` (default phone Google OAuth + on-device Gmail OTP reader), `"mail.tm"`, or Admin-approved `"imap"` / `"outlook"`. |
| `google_sso` | `bool` (`True` for `google_sso`) | Taps full, icon-only, or CSS-sprite Google SSO buttons (`find_google_sso_button`), Chrome One-Tap `"Continue as ..."`, Google account picker (`find_google_account_node`), OAuth consent, and on-phone 5–8 digit Gmail OTP verification (`fetch_on_device_gmail_otp`). |
| `resume_session` | `bool` (`False`) | Set to `True` by `handoff_resume`. Skips opening YouTube / reloading `offer_url`, inspects the live Chrome screen immediately, and adapts from the current step (verified workspace, email OTP prompt, Google picker, post-SSO onboarding form, or landing page). |
| `visual_gate_check` | `bool` (`True`) | Enables read-only multimodal screenshot gate detection (`gl_captcha.classify_gate_detailed`) alongside DOM/UIAutomator checks so canvas-rendered CAPTCHAs escalate to Handoff reliably. |
| `trial_id` / `handoff_id` | `int` (`0`) | Links the runner task back to `trials.id` and `handoff.id` for in-place status updates, deduplicated multi-stage Handoff re-holds, and proof screenshot attachment. |
| `success_text` | `str` | Pipe-separated confirmation phrases (default: `Welcome`, `Get Started`, `Dashboard`, `Home`). |
| `company` / `phone_number` | `str` | Onboarding form fallback values filled if post-OAuth profile fields are requested. |
| `cleanup` | `bool` (`True` on email, `False` on `google_sso`) | Closes Chrome tabs at completion without wiping the phone's signed-in Google session when `google_sso=True`. |

### End-to-End Custody & On-Phone OTP State Machine

1. **On-Device Gmail & Notification OTP Fast Path (`google_sso`)**:
   - When a service (such as Zoho IAM `accounts.zoho.com`) follows Google OAuth or CAPTCHA clearance with `Verify your email address` (`Enter OTP` / `7-digit verification code`), `gl_trial.is_otp_screen` and `detect_expected_otp_digits` identify the prompt immediately (`0` wasted scrolls).
   - `fetch_on_device_gmail_otp` first inspects `dumpsys notification --noredact` (zero app switch when push notifications arrive), then launches `com.google.android.gm`, pulls to refresh, extracts the exact N-digit code while stripping copyright years (`© 2026`), restores `com.android.chrome`, focuses the webpage OTP `EditText` (skipping Chrome's `url_bar` and `Resend OTP`), types the code, and taps `Verify`.
   - If the email has not arrived within ~20s, `_r_trial_signup` escalates `blocker: "human_verification_gate"` (`email_otp_required`) so `Engine._open_human_gate_handoff()` holds the cloud phone open under a 5-minute lease with **`I'm on it (+5 min)`** and **`OTP Entered — Resume Trial`** rather than powering off the phone.
2. **Dual-Layer Read-Only Gate Detection & Lease Creation**:
   - `scripts/gl_trial.py:detect_human_gate` and `scripts/gl_captcha.py:classify_gate_detailed` detect DOM or canvas CAPTCHAs read-only, save a diagnostic screenshot, and post `blocker: human_verification_gate` to `POST /exec`.
   - `Engine._open_human_gate_handoff()` creates or renews the `handoff` row and `phone_leases` row (`state='handoff_open'`, `expires_at = now + 5m`, Marker `1`) and replies `{"ok": true, "handoff_hold": true}` so `cloud_worker` leaves the phone and Chrome tab open.
3. **Claim Exclusion, `+5 min` Extension & 1-Click Resume**:
   - While `phone_leases` holds `phone_id`, `Engine.claim()` and `Engine.devices()` withhold all other tasks for `cloud:<phone_id>`.
   - Clicking **`I'm on it (+5 min)`** (Marker `2`) sets `claimed_by` and extends `expires_at` by +5 minutes; clicking **`Refresh Screen`** (Marker `5`) pulls a live screenshot via `/open/v1/phone/screenShot` (Marker `3`).
   - Clicking **`CAPTCHA Solved — Resume Trial`** / **`OTP Entered — Resume Trial`** (Marker `4`) enqueues `trial-signup` with `resume_session=True`; `ApiTransport` fast-attaches to the already-booted phone without restarting Chrome.
4. **Manual Completion or 5-Second Reaper Auto-Stop**:
   - Clicking **`Complete & Power Off`** (Marker `5`) or letting `App.start_lease_reaper()` reach `00:00` calls `/open/v1/phone/stop` on the priority OpenAPI lane, closes the open `costs` row with exact elapsed minutes, and removes `phone_leases`.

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
   - Add a Library entry in `dashboard/seed/seed.json` (or via `#/library`) to make it selectable in **1-Click Tasks**, **Routine**, and **Playbooks**.
   - If adding a new `/api/action/<name>` or `dashboard.cli` verb that Operators should access, add it explicitly to `OPERATOR_ALLOWED_ACTIONS` and `OPERATOR_ALLOWED_CLI` in `dashboard/auth.py` (default-deny).

### Running the Verification Suites

```bash
# 1. Full Python test suite (dashboard RBAC, Google-SSO trials, Gmail OTP, Handoff leases, transports, bulk runner)
python -m unittest discover -s tests -p "test_*.py"

# 2. Frontend JavaScript syntax check across all static bundles
node --check dashboard/static/core.js
node --check dashboard/static/ux_upgrades.js
node --check dashboard/static/app.js
node --check dashboard/static/workspace.js
node --check dashboard/static/pages_a.js
node --check dashboard/static/pages_b.js
node --check dashboard/static/playbooks_flow.js
node --check dashboard/static/pages_c.js

# 3. Legacy Apps Script parity suite
node --test tests/apps_script.test.js
```
