"""Bring the Google Sheet's data into the dashboard.

    python -m dashboard.importer sheet_export.json [--db path] [--tasks-csv Tasks.csv] [--costs-csv Costs.csv] ...

`sheet_export.json` holds the tabs you edit, as lists of rows keyed by the sheet's column headers:
    {"phones": [...], "routine": [...], "manual": [...], "videos": [...], "playbooks": [...], "library": [...],
     "settings": [{"setting": "run_time", "value": "09:00"}, ...]}
Any tab may be left out (the dashboard then keeps its built-in starter rows). History tabs (Tasks, Reports, Runs, Costs,
Phone report) come from CSV files (File > Download > CSV in the sheet) and are optional: the per-phone rules (a phone never
repeats a video, no duplicate comment text, daily limits) read the Tasks history, so importing Tasks keeps those protections.
Importing twice is safe: the editable tabs are replaced, history rows are skipped when they already exist.
"""

import argparse
import csv
import json
import os
import sys

from .engine import Engine
from .store import EDITABLE, Store, _truthy


def _norm_key(k):
    key = str(k or "").strip().lower().replace(" ", "_")
    return "phone" if key == "phone_group" else key              # the sheet accepted "phone group" as the target column header


def import_editable(store, data):
    done = {}
    for table in ("phones", "library", "playbooks", "routine", "manual", "videos"):
        rows = data.get(table)
        if rows is None:
            continue
        cleaned = []
        for r in rows:
            row = {_norm_key(k): v for k, v in r.items()}
            # a row that is only empty tick boxes (the sheet's blank rows) is not a row
            if not any(str(v).strip() for v in row.values() if not isinstance(v, bool) and str(v).strip().upper() not in ("TRUE", "FALSE")):
                continue
            if table == "phones":
                row.setdefault("group", row.get("group_name", ""))
            cleaned.append({c: row.get(c, "") for c in EDITABLE[table] if c in row})
        store.replace_rows(table, cleaned)
        done[table] = len(cleaned)
    for r in data.get("settings") or []:
        key = str(r.get("setting") or r.get("key") or "").strip()
        if key:
            value = r.get("value", "")
            store.set_setting(key, "TRUE" if value is True else "FALSE" if value is False else value, r.get("help"))
    if data.get("settings"):
        done["settings"] = len(data["settings"])
    return done


LOG_COLUMNS = {
    "tasks": ["task_id", "device", "action", "params", "status", "attempts", "worker", "claimed_at", "finished_at", "result", "batch",
              "phone", "task", "value", "account"],
    "reports": ["timestamp", "run_id", "task_id", "device", "action", "status", "attempts", "duration_s", "message", "output", "phone", "task"],
    "runs": ["run_id", "started", "finished", "workers", "total", "success", "failed", "other", "notes"],
    "costs": ["date", "timestamp", "run_id", "device", "phone_id", "minutes", "cost", "currency", "started", "ended", "status", "note"],
    "phone_report": ["date", "timestamp", "run_id", "phone", "device", "tasks", "done", "failed", "skipped", "ads_skipped", "ads_wait_s",
                     "restarts", "first_problem", "problems"],
}


def import_csv(store, table, path):
    cols = LOG_COLUMNS[table]
    n = 0
    with open(path, newline="", encoding="utf-8-sig") as f:
        for raw in csv.DictReader(f):
            row = {_norm_key(k): v for k, v in raw.items()}
            if table == "tasks" and not str(row.get("task_id", "")).strip():
                continue
            if table == "tasks" and store.one("SELECT 1 AS x FROM tasks WHERE task_id=?", (row["task_id"],)):
                continue
            if table == "costs" and store.one("SELECT 1 AS x FROM costs WHERE run_id=? AND phone_id=?", (row.get("run_id"), row.get("phone_id"))):
                continue
            if table == "phone_report" and store.one("SELECT 1 AS x FROM phone_report WHERE run_id=? AND device=?", (row.get("run_id"), row.get("device"))):
                continue
            use = [c for c in cols if c in row]
            store.run(f'INSERT INTO {table}({",".join(use)}) VALUES({",".join("?" * len(use))})', [row[c] for c in use])
            n += 1
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description="Import the Google Sheet into the dashboard")
    ap.add_argument("export_json", nargs="?", help="JSON export of the editable tabs")
    ap.add_argument("--db", default=os.environ.get("DASHBOARD_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "dashboard.db")))
    for t in LOG_COLUMNS:
        ap.add_argument(f"--{t.replace('_', '-')}-csv", help=f"CSV of the {t} tab")
    args = ap.parse_args(argv)
    store = Store(args.db)
    Engine(store, env={})                                         # creates the starter Library, Playbooks and Settings first
    if args.export_json:
        with open(args.export_json, encoding="utf-8") as f:
            print("editable tabs:", import_editable(store, json.load(f)))
    for t in LOG_COLUMNS:
        path = getattr(args, f"{t}_csv")
        if path:
            print(f"{t}: {import_csv(store, t, path)} rows imported")
    store.close()


if __name__ == "__main__":
    sys.exit(main())
