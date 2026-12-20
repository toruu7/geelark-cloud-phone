# Dashboard JSON API (`v2.0`)

All endpoints return JSON (except static assets and `/api/artifacts/shots/<run_id>/<filename>`).
- Every `/api/*` endpoint except `/api/login` and `/api/me` requires a valid `gl_session` `HttpOnly; SameSite=Strict` cookie (`v2.<uid>.<session_gen>.<exp>.<hmac>`).
- Every non-`GET` `/api/*` request must include `X-Requested-With: geelark` (`403 missing_header` otherwise).
- Role-restricted routes return HTTP `403` `{"ok": false, "error": "forbidden_role", "detail": "..."}` and record an `access_denied` entry in `audit_log`.
- Runner polling/reporting (`POST /exec` or `POST /`) authenticates via constant-time `secret` comparison against `GEELARK_SHEETS_SECRET`. A wrong secret answers `{ok: false, error: "unauthorized"}`; after 10 wrong secrets in 60 seconds from one address, that address gets HTTP 429 `{ok: false, error: "too_many_attempts"}` with `Retry-After: 60` for every request (even with the right secret) until it has been quiet for 60 seconds. Use a long random secret; the server warns at start-up if it is shorter than 24 characters.

## Authentication & User Management

- `POST /api/login` `{"username": "admin", "password": "..."}` (`username` defaults to `"admin"` if omitted)
  -> `200 {"ok": true, "user": {id, username, display_name, role, enabled, created_at, last_login_at}}` (`Set-Cookie: gl_session=...`)
  | `401 {"ok": false, "error": "wrong_password"}` | `429 {"ok": false, "error": "too_many_tries"}` (per-`(ip, username)` 60s lockout after 5 failures)
- `POST /api/logout` -> clears `gl_session` cookie and logs `logout`
- `GET /api/me` -> `{"ok": true, "logged_in": bool, "user": {...}|null, "server_now_ms": int}`
- `GET /api/users` *(Admin only)* -> `{"ok": true, "users": [...]}`
- `POST /api/users` *(Admin only)* `{"username", "display_name?", "role": "operator"|"admin", "password?", "enabled": bool}` -> creates or updates account; bumps `session_gen` on role/password/disable change to revoke active cookies immediately
- `DELETE /api/users/<id>` *(Admin only)* -> deletes account (refuses self-deletion or deleting the last active Admin)
- `GET /api/audit?limit=100&offset=0&q=...` *(Admin only)* -> `{"ok": true, "total": int, "rows": [...]}`

## Overview, Config, Docs, Health & Proof Artifacts

- `GET /api/overview` ->
  `{ok: true, server_now_ms, status: "Active|Paused|Off", next_run, batch, updated, timezone,
    budget: {today, timezone, used_min, leased_min, limit_min, remaining_min},
    runner: {mode: "integrated|remote_trigger|disabled|unconfigured", running, pid, last_wake, transport},
    active_leases: [{phone_label, handoff_id, state, expires_at, claimed_by, ...}],
    tiles: {tasks, done, failed, skipped, unfinished, phones, need_attention, billed_minutes_today},
    phones: [{phone, group, persona, tasks, ok, failed, other, last_result, last_task, first_problem, billed_min, cost_today?}],
    last_run, alerts, phones_not_ready,
    counts: {phones, videos_waiting, handoff_open, personas_created, trials_expiring}}`
  *(Dollar fields, raw `phone_id`s, and Admin-only alerts are stripped for `operator` sessions.)*
- `GET /api/config` -> `{ok: true, version: "2.0", user, runner_mode, gemini_key, youtube_key, geelark_token, trial_imap, run_trigger, runner_secret, alert_webhook, timezone, comment_min_chars, comment_max_chars, agent: {connected, backend, label, models}}`
- `GET /api/lookups` -> `{ok: true, phones, groups, targets, tasks, library, playbooks, actions, categories, accounts, persona_slots, personas_by_phone, warmup_modes, warmup_platforms, otp_inboxes, trial_statuses, proxy_schemes, video_actions, video_statuses}`
- `GET /api/docs/<user|developer>` -> `{ok: true, audience, title, markdown}` (`developer` is *Admin only*)
- `GET /api/artifacts/shots/<run_id>/<filename>` -> serves `.png`/`.jpg` verification screenshots from `logs/shots/` (real-path traversal guarded)
- `GET /api/health` *(Admin only)* -> `{ok: true, report: {...}|null}`
- `GET /api/settings` / `PUT /api/settings` *(Admin only)*

## Command Studio Chat (`/api/chat/*`)

Sessions are isolated per user (`Operators` see only their own threads and run strictly through the in-process `ActionBroker`; `Admins` see all threads and dispatch to local Antigravity LS when connected).
- `GET /api/chat/sessions?q=...`
- `POST /api/chat/sessions` `{"title?", "model?", "text?", "include_context?"}`
- `GET /api/chat/sessions/<id>` / `DELETE /api/chat/sessions/<id>`
- `POST /api/chat/sessions/<id>/send` `{"text", "model?", "include_context?"}`
- `POST /api/chat/sessions/delete` `{"ids": [...]}`

## Logs (`/api/log/<name>`)

- `GET /api/log/<tasks|reports|runs|costs|phone_report>?limit=200&offset=0&q=...&status=...&created_by=...`
  - `Operators` may query `tasks` only (passwords in `params` are masked as `***` and `cloud:<phone_id>` is redacted to phone label).
  - `Admins` may query all log tables.

## Editable Tables (`/api/table/<name>`)

- **Operator read tables**: `videos, feed, manual, warmup, trials, handoff`
- **Operator write tables**: `videos, feed, manual, trials` (`google_sso` and `mail.tm` allowed directly; shared `imap` requires Admin `approved_auth=1`), plus `PUT /api/table/warmup/<id>` restricted to `{enabled, videos_or_min, keywords}`
- **Admin tables**: all 13 tables (`phones, proxies, library, playbooks, routine, manual, videos, feed, trials, warmup, personas, handoff, qa_targets`)
- Endpoints: `GET /api/table/<name>`, `POST /api/table/<name>`, `PUT /api/table/<name>/<id>`, `DELETE /api/table/<name>/<id>`, `POST /api/table/<name>/<id>/move`, `POST /api/table/<name>/swap`.

## Actions (`POST /api/action/<name>`)

### Operator & Admin Actions
- `quick_task` `{phone, task, value?, duration_s?, account?, note?, run?: true}`: atomic row-isolated 1-click task enqueue (`hold_others=False`), enforces `daily_phone_minutes` budget and per-`(phone, channel)` daily engagement caps, and wakes the integrated runner
- `cancel_my_task` `{task_id}`: cancels a `pending` task (Operators may cancel only tasks where `created_by == username`)
- `queue_manual` `{dry_run?, hold_others?, run?}` (Operators are forced to `hold_others=False`)
- `draft_videos` `{}` · `queue_videos` `{dry_run?, hold_others?, run?}`
- `preview_feed` `{}` · `queue_feed` `{dry_run?, hold_others?, run?}`
- `queue_trials` `{dry_run?, hold_others?, force?, run?}` · `trial_prepare_inbox` `{id}`
- `warmup_sync_phones` `{persona_mode?}` · `warmup_start` `{platform?, persona_mode?, phones?: [...]}` · `warmup_refresh` `{}` · `warmup_cancel` `{}`
- `handoff_claim` `{id}` (claims open Handoff check and extends `phone_leases.expires_at` by `+5` minutes)
- `handoff_resume` `{id}` (releases Handoff lease, enqueues `trial-signup` with `resume_session=True` on the already-open phone to finish Google Sign-In & verification automatically, and wakes the runner)
- `handoff_screenshot` `{id}` (captures a fresh live screenshot from the held-open cloud phone via GeeLark OpenAPI)
- `handoff_prep` `{id}` · `handoff_otp` `{id}` · `handoff_complete` `{id}` (stops cloud phone via priority `/open/v1/phone/stop`, closes `costs`, clears `phone_leases`, and marks linked `trials` row `active`)

### Admin-Only Actions
- `enqueue_routine` `{dry_run?, force?}` · `run_routine` `{}`
- `pause` `{paused: bool}` · `cancel_pending` `{}`
- `readiness` `{labels?: [...], fix_keyboard?: bool, run?: bool}`
- `queue_weekly_qa` `{count?}` · `personas_summary` `{}`
- `doctor_check` `{}` · `doctor_heal` `{}` · `sync_proxies` `{}`
