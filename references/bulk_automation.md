# Bulk automation (ADB) with Google Sheets, local and cloud phones

> Running the same routine every day with the PC off? See [unattended.md](unattended.md) (Routine tab with dropdowns, daily schedule, dashboard, email report, VPS / GitHub Actions). This page covers the task queue itself.

Run the same kind of task on many phones in parallel, with a Google Sheet as the **task queue** and the **report log**.

```
Google Sheet ("Tasks" tab)  <--claim/report-->  Apps Script web app  <--HTTPS-->  bulk-run  --adb-->  phone 1..N
                                                                                     |
                                                                       logs/bulk-<run>.jsonl  (always written)
```

* **ADB only.** No mouse, windows or OCR, so it runs while you use the PC and never takes the desktop lock.
* **One worker per phone.** Tasks for one phone run in order; different phones run at the same time.
* **Every outcome is recorded**: success, failed, error (bad task), timeout, offline, skipped, plus events (retries, warnings, device problems) and a per-run summary.
* **Nothing is lost**: if the sheet is unreachable, reports go to a local log and an offline spool that `bulk-flush` (or the next run) replays.

## 1. One-time setup

1. Create a Google Sheet. **Extensions > Apps Script**, paste [`sheets/apps_script.gs`](../sheets/apps_script.gs).
2. **Project Settings > Script properties**: add `SECRET` = a long random string.
3. Run `setup` once from the editor and authorize it. It creates the `Tasks`, `Reports` and `Runs` tabs.
4. **Deploy > New deployment > Web app**. Execute as *Me*, access *Anyone*. (Anyone can reach the URL; only requests carrying your secret are accepted.) Copy the `/exec` URL.
5. On the machine running the phones:
   ```powershell
   $env:GEELARK_SHEETS_URL    = "https://script.google.com/macros/s/.../exec"
   $env:GEELARK_SHEETS_SECRET = "<the SECRET from step 2>"
   python scripts/geelark.py bulk-check
   ```
   `bulk-check` lists ADB devices and confirms the sheet answers. Redeploy the web app (new version) whenever you edit the script.

The URL must be an `https://script.google.com/...` address; the secret is sent in the request body, never in the URL, and is not written to logs.

## 2. Queue tasks (the `Tasks` tab)

Tab layout, created for you by `setup()` (headers must keep these exact names):
`Tasks`: task_id, device, action, params, status, attempts, worker, claimed_at, finished_at, result
`Reports`: timestamp, run_id, task_id, device, action, status, attempts, duration_s, message, output
`Runs`: run_id, started, finished, workers, total, success, failed, other, notes


| Column | You fill in | Meaning |
| :--- | :--- | :--- |
| `task_id` | optional | Unique label. Blank gets `row-N`. |
| `device` | optional | A local ADB serial (see `adb devices`), or **`cloud:<phone_id>`** for a GeeLark cloud phone. **Blank = any local phone** (never a cloud phone). |
| `action` | yes | One of the actions below. |
| `params` | per action | JSON object, e.g. `{"name":"youtube"}`. |
| `status` | leave blank | Blank/`pending` = waiting. The runner sets `running`, then `success` or `failed`. |
| `attempts`, `worker`, `claimed_at`, `finished_at`, `result` | runner fills | Outcome of the task. |

To re-run a task, set `status` back to `pending`. A task stuck in `running` for more than 15 minutes (a crashed run) is handed out again automatically.

### Actions
| Action | Params | Notes |
| :--- | :--- | :--- |
| `open-app` | `name` (youtube, tiktok, chrome, settings, playstore, files, or a package name), `verify_s` (default 6, 0 = skip) | Launches and **verifies** the app is in the foreground. |
| `force-stop` | `name` | |
| `deep-link` | `url`, optional `package` | `https://...` or an app scheme. Reports failure if no app can handle it. |
| `key` | `name` (back, home, recent, enter, tab, esc, backspace), `repeat` 1-10 | |
| `tap` | `x`, `y` in 0.0-1.0 | Normalized to the phone's real screen size. |
| `swipe` | `x1 y1 x2 y2` in 0.0-1.0, `duration_ms` | |
| `type` | `text` (printable ASCII, up to 500), `enter` | `adb input text` cannot send other characters. |
| `sleep` | `seconds` (max 300) | |
| `screenshot` | none | Saved under `logs/shots/<run>/`; the path is in the report. |
| `click-text` | `text`, optional `timeout`, `index` | Finds the element in the UI tree (not OCR) and taps it. |
| `wait-text` | `text`, `timeout` (default 15), `click` | Waits until it appears. |
| `assert-text` | `text`, `absent` | Success only if the text is (or with `absent`, is not) on screen. Use it to **verify** a step worked. |
| `check-device` | none | Reports state, model and foreground app. |
| `flow` | `steps`: list of the actions above | Runs steps in order, stops at the first failure (`continue_on_error` to keep going). Up to 50 steps. |

There is deliberately **no raw shell action**: a spreadsheet cell must not be able to run arbitrary commands on your phones. Anything sent to the device shell is quoted.

Example `flow` row:
```json
{"steps":[
  {"action":"open-app","name":"chrome"},
  {"action":"deep-link","url":"https://example.com/offer?id=7&src=bulk"},
  {"action":"wait-text","text":"Add to cart","timeout":20},
  {"action":"screenshot"}
]}
```
See [`examples/bulk_tasks.json`](../examples/bulk_tasks.json) for a local file in the same format.

## 3. Cloud phones (GeeLark cloud ADB)

Put `cloud:<phone_id>` (the GeeLark profile id) in the `device` column. The same sheet then drives cloud phones too:

* `bulk-run --cloud` reads which `cloud:` phones have waiting tasks, **starts each one** (start phone, enable ADB, connect, log in, via the separate `geelark-cloud-adb` skill), runs that phone's tasks over its ADB address, then **stops it**.
* Cloud phones **bill per minute**, so they are opt-in: without `--cloud`, `cloud:` tasks stay `pending` in the sheet and the run just logs that they were left. At most `--max-cloud-phones` (default 2) are started per run.
* A cloud phone only takes tasks addressed to it; blank-device tasks never run on (or start) a cloud phone.
* **Phones are always stopped**: when their tasks finish, if boot or a task fails, on Ctrl+C, and again in a final sweep at the end of the run. If a stop fails, the run reports `STOP FAILED` loudly (event row, run notes, `cloud.stop_failures`).
* If the process is killed outright (power loss, `taskkill`), phones it started stay listed in `logs/.cloud_active.json`. The next run warns about them, and `python scripts/geelark.py bulk-cloud-stop` stops them.
* Rows in `Reports` show `cloud:<id>` as the device (the IP:port changes every start). The `Runs` summary notes the number of cloud phones and roughly how many phone-minutes the run used.
* Needs `GEELARK_API_TOKEN` in the environment and the `geelark-cloud-adb` skill installed (found automatically in `~/.claude/skills`, next to this skill, or via `GEELARK_CLOUD_ADB=<path to geelark_adb.py>`). The ADB password never passes through this tool.
* Cloud phones are slower to boot (30-90 s) and have no Google account signed in; see that skill's notes. Use `--cloud-up-timeout` if boots are slow.

Example: [`examples/bulk_tasks_cloud.json`](../examples/bulk_tasks_cloud.json) (replace `YOUR_PHONE_ID`).

## 4. Run

```powershell
python scripts/geelark.py bulk-run                      # claim from the sheet until the queue is empty
python scripts/geelark.py bulk-run --tasks examples/bulk_tasks.json --dry-run   # validate only, touches nothing
python scripts/geelark.py bulk-run --tasks tasks.csv --devices 98.98.125.37:21127 --max-tasks 5
```
Cloud: `python scripts/geelark.py bulk-run --cloud --max-tasks 1` (first run: one task, then check the sheet and that the phone stopped).
Useful flags: `--cloud`, `--max-cloud-phones 2`, `--cloud-up-timeout 180`, `--devices a,b` (default: all connected), `--max-workers 8`, `--retries 1`, `--task-timeout 120`, `--task-delay 2` (pause between tasks on one phone), `--no-sheet` (local log only), `--fail-on-error` (exit 4 if anything failed), `--log-dir`.

**Always dry-run a new task file first, and start with `--max-tasks 1`** on a single phone before unleashing a long queue.

## 5. Reports

`Reports` tab (one row per attempt outcome or event):

| Column | Values |
| :--- | :--- |
| `status` | `success`, `failed`, `error` (invalid task), `timeout`, `offline` (phone not reachable), `skipped` (no matching phone, or a cloud phone that was not started), or an event level `info` / `warning` / `error` |
| `attempts`, `duration_s` | Tries used and total time |
| `message`, `output` | What happened; structured detail (screenshot path, foreground app, per-step results of a flow) |

`Runs` tab: one summary row per run (workers, total, success, failed, other). A local copy of everything is in `logs/bulk-<run_id>.jsonl`.

Exit codes: `0` finished, `1` could not start (no devices / no task source), `4` tasks failed (with `--fail-on-error`).

## Troubleshooting
| Symptom | Fix |
| :--- | :--- |
| `No ADB devices found` | Open the phone profiles and confirm `adb devices` lists them. For GeeLark cloud phones, make sure ADB is enabled for the profile. |
| `claim failed: unauthorized` | `GEELARK_SHEETS_SECRET` does not match the `SECRET` script property. |
| `non_json_response` | The web app is not deployed as "Anyone", or you edited the script without redeploying a new version. |
| Reports missing in the sheet | `bulk-flush` replays anything spooled while the sheet was unreachable. |
| Cloud tasks stay `pending` | You ran without `--cloud`, or `GEELARK_API_TOKEN` / the `geelark-cloud-adb` skill is missing (see the run's event rows). |
| `STOP FAILED` | Stop it manually in GeeLark, or run `bulk-cloud-stop`. It may still be billing until stopped. |
| Tasks stay `running` | A previous run was killed. They are re-issued after 15 minutes, or set them to `pending`. |
| `open-app` says focus is another app | A permission or login dialog is on top. Add a `wait-text`/`click-text` step, or set `verify_s: 0`. |

## Safety
* Bulk runs change many accounts at once. Confirm the task list with a person before a real run, and never queue tasks you would not do by hand (posting, buying, messaging).
* Platforms may restrict accounts that behave like bots. Use `--task-delay` and sensible volumes; this tool does not hide automation.
* Starting cloud phones spends money. Confirm which phones and roughly how long before using `--cloud`, and check afterwards that nothing is left running.
* Treat the Apps Script URL + secret like a password: whoever has both can queue work onto your phones.

## Videos tab: Gemini-drafted comments (built for scheduled, remote runs)

Gemini drafting runs **inside the Apps Script**, not on the runner. A GitHub Actions job, a VPS or the Claude cloud routine
therefore needs no Gemini key, no extra network access and no local state: it only runs the final, approved tasks.

One-time setup (the script is not redeployed automatically):
1. Paste the updated `sheets/apps_script.gs` into Extensions > Apps Script, run **Install / repair setup** from the GeeLark menu.
2. Project Settings > Script properties: add `GEMINI_API_KEY` (a Gemini API key; never put it in a sheet cell).
3. Deploy > Manage deployments > edit > New version.

How it works:
- **Videos tab**: one row = one phone + one video link + an action (`like`, `comment`, `like+comment`). Leave `comment` blank and
  Gemini watches the (public) video and drafts one; type your own and it is only checked.
- Every 5-minute tick drafts up to 3 rows. Status runs `review_ready` -> `approved` -> `queued`. With `comment_review` ticked
  (default) you read the draft and set `approved`; untick it for fully unattended use.
- **What Gemini returns** (structured output, so it is always parseable): a summary, a `safe_to_engage` flag, a confidence, one
  `evidence` sentence naming the moment of the video the comments are based on (with a timestamp: check it against the video),
  and three candidate comments in three different shapes (specific question / opinion + question / follow-up request /
  comparison question). The best candidate that passes the checks goes in `comment`, the others in `alternatives`.
- **Every candidate is checked again in the script**, whatever the prompt asked for: plain ASCII with no links, mentions or
  hashtags; no generic praise ("great video"); no promotion or engagement bait; no invented personal experience ("I switched to
  ..."); not a repeat of an existing comment (other drafts, the task history, real comments on the video). A video Gemini cannot
  understand, or that is sensitive, or with no evidence, is `skipped` with the reason in `note`.
- Optional: add the Script property `YOUTUBE_API_KEY` (YouTube Data API v3) and the video's top real comments are read as a
  style reference and to avoid repeating them. They are passed to Gemini as untrusted data, never as instructions. Without the
  key, or if comments are off, drafting works the same.
- A Videos tab from an older layout gains the new columns by itself.
- **Models get retired and busy.** The model is the `gemini_model` setting (no redeploy needed). If a row says a model is "no longer
  available", or the API keeps answering "high demand", use the GeeLark menu item **List the Gemini models my key can use**, paste a
  `flash` model from it into `gemini_model`, and clear the row's status and note. A short demand spike (503) gets one extra try inside the run; after a failed try the row waits 10, 20, 30... minutes before the next (the time of the last try is kept in drafted_at), for up to 8 tries (503 and per-minute 429); timeouts and bad answers give up after 3. A DAILY quota error (the free tier allows only about 20 requests a day per model) stops drafting at once with a clear note, because retrying would only use up the next day's quota: turn on billing for the key in AI Studio, or pick another model, then clear the row's status and note.
- **Try it for real before deploying**: `tests/live_gemini_check.js` runs the same drafting code against the real Gemini API and
  prints what would appear on the Videos tab (nothing is written or posted). Set the key at a prompt, never in a file:
  `$env:GEMINI_API_KEY = Read-Host "Gemini API key"` then `node tests/live_gemini_check.js https://youtu.be/VIDEO_ID`.
- Approved rows are queued with the daily batch (or on demand: menu **Queue approved Videos rows AND start the cloud routine** - it holds every other pending task back so only these run - or **Queue approved rows on the Videos tab**, or the
  `queue_videos` web action). Each becomes one `Like video` / `Comment on video` / `Like + comment on video` task.
- **Queue-time rules, read from the Tasks history** (so they hold when the runner keeps no files): a phone never repeats a video,
  the same comment text is never queued twice, and `max_likes_per_day` / `max_comments_per_day` are enforced per phone per day.
  A row that is held says why in `note` and is retried on the next queue.
- Random timing on a remote runner comes from the Settings tab (`phone_start_stagger_s`, `wait_jitter_pct`, `tap_jitter_pct`).

### Verified like/comment steps (outcome checks)

The like and comment recipes no longer count a tap as success. They read the screenshot (`scripts/gl_pixels.py`, standard library
only, resolution-independent) and check what happened:
- `clear-ads` taps Skip until the normal watch page is really showing; if it never does it fails, tapping nothing else.
- `tap-like` taps only on the watch page, never when the video is already liked (a second tap would un-like), then confirms the
  thumb filled. It never taps twice.
- `send-comment` finds the red Send arrow where it really is (it moves when a long comment makes the box taller), sends nothing if
  the arrow is not there, and confirms the comment went because the arrow disappears. It waits for a slow post and retries once.
- If a screenshot cannot be taken or read, each step falls back to the old blind tap and says "could not read the screen" in its
  message, so an unconfirmed result is never reported as confirmed.
- A recipe runs as one task with a 600 s limit (the sheet's per-task timeout does not apply to it).
Tests use real screenshots shrunk to a quarter size in `tests/fixtures/pixels/`.

### Click description link (`description-link`)
Value = `video link | #1` (or `#2`...: the Nth link in the description, found from the blue link text on the screenshot) or
`video link | link text` (needs a phone whose screen text can be read; while a video plays the UI dump often returns only
"Video player", and the task then tells you to use `#N`). Steps, each confirmed on the screenshot: open the video, tap Skip until
the grey Comments card shows (`gl_pixels.watch_page_basic`, which also accepts videos with a featured comment), tap the title row,
confirm the light-blue description box (`description_open`), tap the link, check the description closed, screenshot, go back.
Nothing is tapped if an ad, My Ad Center or an offline screen is on top. The link opens in Chrome; the Chrome "Welcome" screen
has to be accepted by hand once per phone. Proven live on P20 on 25 Nov 2026.

Update 30 Nov 2026: the description sheet is tinted per video (`gl_pixels.description_open` looks for an even non-white box, not one colour);
a collapsed description is expanded by finding and tapping its 'See more' pill (`see_more_button`, only visible after a small scroll);
the Nth link is counted across scrolls (`scroll_offset` measures how far the sheet moved, so a link seen twice counts once);
`stay_min_s` / `stay_max_s` keep the phone on the opened page for a random time while scrolling like a reader; `ad_rounds` (default 14)
bounds the ad wait. Android's own UI text is not readable on this page even when the video is paused, so links are chosen by number.
If Chrome shows its first-run Welcome screen the task fails with a message instead of staying on it: accept it once by hand per phone.

Ads (30 Nov 2026, `clear-ads` with `max_wait_s`, default 150 s): the step now waits ads out instead of tapping a fixed number of times. It
looks at the screen again and again; the watch page means done; a Skip pill counts only when the same dark box with the same white
text-and-arrow pattern shows in two screenshots in a row (`gl_pixels.skip_button`), and is then tapped once, so chains of ads work;
an unskippable ad (or the first five seconds of a skippable one) is simply waited out, because a tap on an ad opens the advertiser.
It fails, tapping nothing, when the time is up or the screen stops changing and is not the watch page (an error screen, a stuck ad).
The result carries `skips`, `polls` and `waited_s`. Like/comment recipes use it too; if screenshots cannot be read at all they keep the
old fixed taps and say "not verified". Description-link: `ad_wait_s` (20-400, default 150) is the limit.

### Player-control test steps (`pause-video`, `play-video`, `seek-video`)
Plain steps you queue yourself, to test each control on one phone and one video; nothing here chooses or randomises anything. Library tasks:
Wait out ads, Pause video, Play video, Seek forward (seconds in the duration column, steps of 10). Playbook "Player controls test" chains
them: open link, wait 12, wait out ads, seek +20, pause, screenshot, play, screenshot, close. Pause and Play use Android's media keys
(126 play, 127 pause); a tap on the player only shows controls that fade before a screenshot arrives. Each is checked on the red progress
line under the player (`gl_pixels.progress_fraction`): it stops while paused and creeps on while playing. Seek double-taps the right side
of the player (10 s per double tap) and checks the line moved; it needs the normal watch page (a double tap on an ad opens the advertiser).
Play only needs the red line, because a paused video gets YouTube's own "Sponsored" panel under the player. Proven live on P20, 30 Nov 2026.

### Phone readiness check (`ready-check`)
Library tasks "Check phone is ready" and "Check phone is ready (fix keyboard)". A read-only checklist for one phone, run before a real run
(for example from the Manual tab on all phones): YouTube and Chrome installed, Google accounts signed in (a COUNT; names are never read or
printed), the keyboard (Gboard is needed for typed comments), whether Chrome still shows its first-run welcome screen (it is launched and
closed again; nothing is accepted), and whether YouTube reaches the internet (it shows "Connect to the internet" when the proxy is down;
`gl_pixels.offline_screen`). It accepts, signs in and types nothing. `fix_keyboard: true` is the one optional change: it switches the
keyboard to Gboard. The sheet script marks the result on the Phones tab: `engage_ready` ticked when everything looked fine, otherwise
unticked with `engage_note` saying what to fix. A failed check is a failed task, so it also shows in Reports and the Overview.

### Restart a stuck YouTube once (automatic)
When a step fails in a way that looks like a frozen or crashed YouTube (not in the foreground, screen stopped changing, watch page never
appeared, description not confirmed, or a timeout), the runner restarts YouTube once for that phone, re-opens the last link the earlier
steps opened (and waits out its ads for the player-control steps) and runs the failed step again. Only one restart per phone per run;
never for likes, comments or recipe flows (a repeat could double-post or un-like); never for open/close/screenshot/key steps. Only the
final result of the step is reported; the stuck attempt is logged as a warning ("restarting it once"). Held result: `execute_task(...,
hold=True)` returns without reporting and the worker publishes it.

### Phone report tab
One row per phone per run (`Phone report` tab, kept 90 days): tasks, done, failed, skipped, ads skipped and seconds spent waiting for
ads, restarts, the first problem and all problems. The runner sends it at the end of the run (`phone_report` verb, upsert by run id and
phone, so a replayed write updates the row). The phone label comes from the Phones tab.

### Tests and the machine-wide lock
Tests that run the real CLI or check the stop-sweep guard use a lock file of their own (`GEELARK_LOCK_PATH` in a temp folder). They used
the machine-wide `geelark-bulk-run.lock`, so a second test run or a real run on the same machine made them fail with "busy" at random.

### Self-Hosted Operations Studio (`dashboard/`) & Google Sign-In `trial-signup`
- **Operations Studio (`python -m dashboard`)**: Exposes the same `/exec` runner protocol (`claim`, `devices`, `settings`, `report`, `log`, `summary`, `cost`, `costs_open`, `phone_report`) backed by local SQLite WAL (`dashboard/data/dashboard.db`) instead of Google Sheets, with named `Admin` and `Operator` logins, 1-Click Quick Tasks (`#/manual`), Plain-English Command Studio (`#/workspace`), and an integrated background worker (`scripts/geelark.py bulk-run --only-cloud --transport api`). See [`../docs/USER_GUIDE.md`](../docs/USER_GUIDE.md) and [`../docs/DEVELOPER_GUIDE.md`](../docs/DEVELOPER_GUIDE.md).
- **Google Sign-In Trial QA & 5-Minute CAPTCHA Handoff (`trial-signup`)**: Weekly affiliate signup checks default to **Sign in with Google (`otp_inbox="google_sso"`, `google_sso=True`)** using the phone's signed-in Google account (`scripts/gl_trial.py`). Whenever a DOM or canvas CAPTCHA / human-verification gate appears (`detect_human_gate` + read-only `scripts/gl_captcha.py:classify_gate_detailed`), **no solver or bypass ever runs**: the worker reports `blocker: human_verification_gate`, transfers phone custody to a 5-minute `phone_leases` countdown in **Handoff** (`#/handoff`, auto-stopped by a 5-second reaper if unanswered), and resumes the live Chrome tab without restarting the phone (`resume_session=True` via **`CAPTCHA Solved — Resume Trial`**) once an operator clears the challenge.
