# GeeLark dashboard

A web app that replaces the Google Sheet + Apps Script. One small Python program (standard library only) with a SQLite database
and a browser UI. It covers all 20 tabs of the sheet: holds the Phones, Personas (4-slot channel matrix & automatic YouTube
channel switching), Library of tasks, Playbooks, daily Routine, Feed (randomised daily plan), Manual, Videos, Warmup (GeeLark
OpenAPI native RPA tasks), Trials, QA targets, Handoff (human-in-the-loop QA checklist + `mail.tm` disposable OTP fetch), and
Settings; builds the task queue; answers the runner; drafts comments with Gemini; starts the cloud routine; and shows Overview,
Phone report, Tasks, Reports, Runs and Costs.

**The runner does not change.** It talks to the dashboard with the same requests it sent to the Apps Script. Only its address
changes (see "Point the runner at it").

## Run it on your computer (to try it)

```powershell
$env:DASHBOARD_PASSWORD = "pick-a-password"
$env:GEELARK_SHEETS_SECRET = "the-same-secret-the-runner-uses"
python -m dashboard            # http://127.0.0.1:8787 ; database: dashboard/data/dashboard.db
```

Without `DASHBOARD_PASSWORD` a temporary password is printed at start (local use only).

## Move your data from the Google Sheet

1. Export the tabs you edit to a JSON file (`phones`, `personas`, `warmup`, `handoff`, `qa_targets`, `feed`, `trials`, `routine`, `playbooks`, `library`, `settings`, `videos`, `manual`; see `importer.py` for the shape).
2. `python -m dashboard.importer sheet_export.json`
3. Optional history, so "a phone never repeats a video" and "no duplicate comment" keep working: in the sheet use File >
   Download > CSV for the Tasks (and Costs, Reports, Runs, Phone report) tabs, then
   `python -m dashboard.importer --tasks-csv Tasks.csv --costs-csv Costs.csv`. Importing twice is safe.

## Put it on a server (the cloud routine needs an HTTPS address)

The Claude cloud routine can only reach HTTPS addresses, so the dashboard must run on a machine that is always on and has a domain:
a small VPS (Linux), or any host that runs a Python or Docker app. Files are in `deploy/dashboard/`:

* `geelark-dashboard.service` (systemd) + `Caddyfile` (automatic HTTPS), or `Dockerfile`.
* `dashboard/.env.example` lists every setting. Keep the real file private (`chmod 600`).
* Back up the database file (`DASHBOARD_DB`). It is the whole state.

## Point the runner at it

In the runner's environment (the cloud routine's environment variables, or your shell):

| Variable | Value |
| :--- | :--- |
| `GEELARK_SHEETS_URL` | `https://dash.example.com/exec` |
| `GEELARK_SHEETS_SECRET` | the same secret as `GEELARK_SHEETS_SECRET` on the server |
| `GEELARK_BACKEND_HOSTS` | `dash.example.com` (the runner only sends its secret to Google's hosts unless you list yours here) |

Then `python scripts/geelark.py bulk-run --only-cloud --probe` should answer `idle` or `work`.

## Full Google Sheet tab parity

All 20 tabs from the Google Sheet are available in the dashboard sidebar:
`Start here`, `Overview`, `Phone report`, `Handoff`, `Videos`, `Manual`, `Warmup`, `Trials`, `Routine`, `Feed`, `Personas`,
`QA targets`, `Phones`, `Library`, `Playbooks`, `Settings`, `Tasks`, `Reports`, `Runs`, and `Costs`.
Set `GEELARK_API_TOKEN` on the server to enable native GeeLark RPA `Warmup` launching/refreshing and `Handoff` cloud-phone stop.

## Safety notes

* Login: one password, signed HttpOnly session cookie (7 days), five wrong tries lock that address for a minute, every change
  needs the `X-Requested-With: geelark` header (blocks cross-site forms). Serve it only over HTTPS.
* The runner secret is compared in constant time and is the only thing that opens `/exec`.
* The Gemini key and the routine token live in environment variables on the server, never in the database or the UI.
* The database holds account names and settings, not passwords. Do not type passwords into the app.

## Tests

`python -m unittest tests.test_dashboard` (runs the real runner client against the real server on localhost).
