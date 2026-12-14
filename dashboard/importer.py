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
import re
import sys

from .engine import Engine
from .store import EDITABLE, Store, _truthy


def _norm_key(k):
    key = str(k or "").strip().lower().replace(" ", "_")
    return "phone" if key == "phone_group" else key              # the sheet accepted "phone group" as the target column header


def _extract_formula_url(v):
    s = str(v or "").strip()
    m = re.match(r'^=\s*(?:IMAGE|HYPERLINK)\s*\(\s*"([^"]+)"', s, re.I)
    return m.group(1) if m else v


def import_editable(store, data):
    done = {}
    norm_data = {_norm_key(k): v for k, v in (data or {}).items()}
    for table in tuple(EDITABLE):
        rows = norm_data.get(table)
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
            elif table == "warmup":
                for col in ("youtube_shot", "links"):
                    if col in row:
                        row[col] = _extract_formula_url(row[col])
            cleaned.append({c: row.get(c, "") for c in EDITABLE[table] if c in row})
        store.replace_rows(table, cleaned)
        done[table] = len(cleaned)
    settings_rows = norm_data.get("settings") or []
    for r in settings_rows:
        key = str(r.get("setting") or r.get("key") or "").strip()
        if key:
            value = r.get("value", "")
            store.set_setting(key, "TRUE" if value is True else "FALSE" if value is False else value, r.get("help"))
    if settings_rows:
        done["settings"] = len(settings_rows)
    return done


def import_log_rows(store, table, rows):
    cols = LOG_COLUMNS[table]
    n = 0
    for raw in rows or []:
        row = {_norm_key(k): v for k, v in raw.items()}
        if table == "tasks":
            if not str(row.get("task_id", "")).strip():
                continue
            if store.one("SELECT 1 AS x FROM tasks WHERE task_id=?", (row["task_id"],)):
                continue
            if not str(row.get("created_at") or "").strip():
                b = str(row.get("batch") or "").strip()
                row["created_at"] = str(row.get("claimed_at") or "").strip() or str(row.get("finished_at") or "").strip() or (b[:10] if len(b) >= 10 else "")
        elif table == "costs":
            if not any(str(row.get(k) or "").strip() for k in ("date", "run_id", "device", "phone_id", "minutes")):
                continue
            if store.one("SELECT 1 AS x FROM costs WHERE COALESCE(run_id,'')=? AND COALESCE(phone_id,'')=? AND COALESCE(started,'')=? AND COALESCE(note,'')=?",
                         (row.get("run_id") or "", row.get("phone_id") or "", row.get("started") or "", row.get("note") or "")):
                continue
        elif table == "reports":
            if not any(str(row.get(k) or "").strip() for k in ("timestamp", "message", "task_id")):
                continue
            if store.one("SELECT 1 AS x FROM reports WHERE COALESCE(timestamp,'')=? AND COALESCE(task_id,'')=? AND COALESCE(action,'')=? AND COALESCE(message,'')=?",
                         (row.get("timestamp") or "", row.get("task_id") or "", row.get("action") or "", row.get("message") or "")):
                continue
        elif table == "phone_report":
            if store.one("SELECT 1 AS x FROM phone_report WHERE run_id=? AND device=?", (row.get("run_id"), row.get("device"))):
                continue
        elif table == "runs" and row.get("run_id"):
            if store.one("SELECT 1 AS x FROM runs WHERE run_id=?", (row["run_id"],)):
                continue
        use = [c for c in cols if c in row]
        if not use:
            continue
        store.run(f'INSERT INTO {table}({",".join(use)}) VALUES({",".join("?" * len(use))})', [row[c] for c in use])
        n += 1
    return n


LOG_COLUMNS = {
    "tasks": ["task_id", "device", "action", "params", "status", "attempts", "worker", "claimed_at", "finished_at", "result", "batch",
              "phone", "task", "value", "account", "created_at"],
    "reports": ["timestamp", "run_id", "task_id", "device", "action", "status", "attempts", "duration_s", "message", "output", "phone", "task"],
    "runs": ["run_id", "started", "finished", "workers", "total", "success", "failed", "other", "notes"],
    "costs": ["date", "timestamp", "run_id", "device", "phone_id", "minutes", "cost", "currency", "started", "ended", "status", "note"],
    "phone_report": ["date", "timestamp", "run_id", "phone", "device", "tasks", "done", "failed", "skipped", "ads_skipped", "ads_wait_s",
                     "restarts", "first_problem", "problems"],
}


def import_csv(store, table, path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return import_log_rows(store, table, csv.DictReader(f))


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
            payload = json.load(f)
        print("editable tabs:", import_editable(store, payload))
        norm_payload = {_norm_key(k): v for k, v in (payload or {}).items()}
        for t in LOG_COLUMNS:
            if isinstance(norm_payload.get(t), list):
                print(f"{t} (from json): {import_log_rows(store, t, norm_payload[t])} rows imported")
    for t in LOG_COLUMNS:
        path = getattr(args, f"{t}_csv")
        if path:
            print(f"{t}: {import_csv(store, t, path)} rows imported")
    store.close()


if __name__ == "__main__":
    sys.exit(main())
