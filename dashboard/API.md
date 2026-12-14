# Dashboard API (used by the web UI)

All JSON. Everything except `/api/login`, `/api/me` needs the session cookie (HttpOnly, set by login). Every non-GET request must
send the header `X-Requested-With: geelark`. Errors look like `{"ok": false, "error": "..."}`; a missing/expired login is HTTP 401
`{"error": "login_required"}` (show the login screen).

## Auth
- `POST /api/login` `{"password": "..."}` -> `{ok:true}` (cookie set) | 401 `wrong_password` | 429 `too_many_tries`
- `POST /api/logout`, `GET /api/me` -> `{ok:true, logged_in:bool}`

## Read
- `GET /api/overview` ->
  `{status:"Active|Paused|Off", next_run:"today at 09:00", batch, updated, timezone,
    tiles:{tasks,done,failed,skipped,unfinished,phones,need_attention,billed_minutes_today},
    phones:[{phone,group,persona,tasks,ok,failed,other,last_result,last_task,first_problem,billed_min,cost_today}],
    last_run:{run_id,started,finished,total,success,failed,other,notes}|null,
    alerts:[{level:"bad|warn|info", text}], phones_not_ready:[labels],
    counts:{phones,videos_waiting,handoff_open,personas_created,trials_expiring}}`
- `GET /api/config` -> `{version, gemini_key, youtube_key, geelark_token, run_trigger, runner_secret, timezone}` (booleans: is it set on the server)
- `GET /api/lookups` -> `{phones:[...], groups:[...], targets:[phones+groups], tasks:[library names], playbooks:[...], actions:[...],
  categories:[...], accounts:[slots + created personas], persona_slots:[...], warmup_modes:[...], warmup_platforms:[...],
  trial_statuses:[...], video_actions:["like","comment","like+comment"], video_statuses:[...]}` (fill dropdowns/datalists from this)
- `GET /api/settings` -> `{rows:[{key,value,help}]}`; `PUT /api/settings` `{key: value, ...}` (values are strings; "TRUE"/"FALSE" for ticks)
- `GET /api/log/<tasks|reports|runs|costs|phone_report>?limit=200&offset=0&q=text&status=failed` -> `{total, rows:[...]}` (newest first)
  - tasks: task_id, device, action, params, status, attempts, worker, claimed_at, finished_at, result, batch, phone, task, value, account, created_at
  - reports: timestamp, run_id, task_id, device, action, status, attempts, duration_s, message, output, phone, task
  - runs: run_id, started, finished, workers, total, success, failed, other, notes
  - costs: date, timestamp, run_id, device, phone_id, minutes, cost, currency, started, ended, status, note
  - phone_report: date, timestamp, run_id, phone, device, tasks, done, failed, skipped, ads_skipped, ads_wait_s, restarts, first_problem, problems

## Editable tables (like sheet tabs): `phones, library, playbooks, routine, manual, videos, feed, trials, warmup, personas, handoff, qa_targets`
- `GET /api/table/<name>` -> `{columns:[...editable columns in order], rows:[{id, position, ...columns}]}`; ticks are real booleans
  (`enabled`, `queue`, `engage_ready`, `created`, `active_on_phone`, `done`, `prep_phone`, `fetch_otp`). Proxy credentials on
  `phones`, `password` on `trials`, and `temp_password` on `handoff` are masked (`***`) in browser responses. Rows come in display order.
- `POST /api/table/<name>` `{...columns}` -> `{ok, id}` (new row at the end)
- `PUT /api/table/<name>/<id>` `{...only the changed columns}`
- `DELETE /api/table/<name>/<id>`
- `POST /api/table/<name>/<id>/move` `{direction:"up"|"down"}`
- Columns: phones: enabled,label,type,phone_id,group,google_account,engage_ready,engage_note,proxy,proxy_location,tiktok,youtube_channel,phone_number
  library: name,action,params_template,value_hint,description,category · playbooks: playbook,task,value,duration_s,note
  (a blank `playbook` continues the playbook above) · routine: enabled,phone,task,value,duration_s,note,account
  manual: queue,phone,task,value,duration_s,note,status,batch,queued_at,account (status/batch/queued_at are system-written)
  videos: enabled,phone,action,video_link,comment,status,summary,note,drafted_at,batch,evidence,alternatives,account
  (status/summary/note/drafted_at/batch/evidence/alternatives are system-written; the user sets status to `approved` after reviewing)
  feed: enabled,phone,video_link,note · trials: enabled,phone,app,offer_url,account_email,password,otp_inbox,success_text,expires_in_days,status,claimed_at,expires_at,evidence,note,batch
  warmup: enabled,phone,phone_id,videos_or_min,keywords,scheduled_time,task_id,status,duration_s,phone_state,youtube_shot,links,persona_channel
  personas: created,active_on_phone,phone,slot,wave,region,channel_name,handle,avatar_idea,warmup_keywords,notes
  handoff: done,phone,channel,video_link,what_to_do,assigned_to,done_at,notes,prep_phone,fetch_otp,temp_email,temp_password,otp_or_link,qa_status
  qa_targets: enabled,service,video_link,link_num,affiliate_url,preferred_slot,last_queued_at,last_phone,times_tested

## Actions: `POST /api/action/<name>` with a JSON body
- `enqueue_routine` `{dry_run:true}` -> preview `{ok, result:{batch, plan:[{phone,task,value,action}], problems:[...]}}`; without dry_run queues the Routine now
  -> `{ok, result:{batch, enqueued, problems}}` or `{ok:false,error:"paused"}`
- `queue_manual` `{dry_run?, run?}`: dry_run -> `{ok, rows, result:{plan, problems}}`; real -> `{ok, result:{batch, enqueued, problems}}` or
  `{ok:false, error:"no_rows_ticked"|"paused"}`; with `run:true` also starts the cloud routine -> `{ok, stage:"started"|"queue"|"fire", queued, batch, problems, fire:{...}}`
- `queue_videos` same shape as queue_manual for the approved Videos rows (`error:"nothing_approved"`, plus `marks:[{row,status,note}]`)
- `draft_videos` -> `{ok, result:{drafted, approved, skipped, errors, waiting_for_key, retry_later}}` (asks Gemini now; can take a minute)
- `run_routine` -> `{ok:true, session_url}` | `{ok:false, error:"not_configured"|"cooldown"|"bad_url"|"http_NNN", wait_min?, detail?}`
- `readiness` `{labels?:[...], fix_keyboard?:bool, run?:bool}` queues "Check phone is ready" for the phones (default: all enabled, not Hold)
- `pause` `{paused:true|false}` (the emergency stop) · `cancel_pending` cancels every waiting task -> `{ok, cancelled}`
- `preview_feed` / `queue_feed` `{dry_run?, hold_others?, run?}` builds or queues the randomised daily Feed plan
- `queue_trials` `{dry_run?, hold_others?, force?, run?}` previews or queues enabled `trials` rows
- `warmup_sync_phones` `{persona_mode?}`, `warmup_start` `{platform?, persona_mode?}`, `warmup_refresh`, `warmup_cancel`
- `personas_summary` -> `{ok, total, created, active, slots}`
- `queue_weekly_qa` `{count?}` rotates the least-recently-tested `qa_targets` into `handoff`
- `handoff_prep` `{id}`, `handoff_otp` `{id}`, `handoff_complete` `{id}`
