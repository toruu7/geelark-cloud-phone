"""SQLite storage for the GeeLark dashboard (standard library only).

One table per tab of the old Google Sheet. The tables the owner edits (phones, library, playbooks, routine, manual, videos,
settings) keep their rows in `position` order, exactly like rows in a sheet; the queue and the logs (tasks, reports, runs, costs,
phone_report) are written by the runner and the engine.

Every access goes through one lock, so the runner's task claims are serialised just like the Apps Script's script lock did.
"""

import json
import os
import sqlite3
import threading

# name -> editable columns, in the order the UI shows them. `id` and `position` are added by the store.
EDITABLE = {
    "phones": ["enabled", "label", "type", "phone_id", "group", "google_account", "engage_ready", "engage_note", "proxy",
               "proxy_location", "tiktok", "youtube_channel", "phone_number"],
    "library": ["name", "action", "params_template", "value_hint", "description", "category"],
    "playbooks": ["playbook", "task", "value", "duration_s", "note"],
    "routine": ["enabled", "phone", "task", "value", "duration_s", "note", "account"],
    "manual": ["queue", "phone", "task", "value", "duration_s", "note", "status", "batch", "queued_at", "account"],
    "videos": ["enabled", "phone", "action", "video_link", "comment", "status", "summary", "note", "drafted_at", "batch",
               "evidence", "alternatives", "account"],
    "feed": ["enabled", "phone", "video_link", "note"],
    "trials": ["enabled", "phone", "app", "offer_url", "account_email", "password", "otp_inbox", "success_text",
               "expires_in_days", "status", "claimed_at", "expires_at", "evidence", "note", "batch", "created_by", "approved_auth"],
    "warmup": ["enabled", "phone", "phone_id", "videos_or_min", "keywords", "scheduled_time", "task_id", "status",
               "duration_s", "phone_state", "youtube_shot", "links", "persona_channel"],
    "personas": ["created", "active_on_phone", "phone", "slot", "wave", "region", "channel_name", "handle",
                 "avatar_idea", "warmup_keywords", "notes"],
    "handoff": ["done", "phone", "channel", "video_link", "what_to_do", "assigned_to", "done_at", "notes",
                "prep_phone", "fetch_otp", "temp_email", "temp_password", "otp_or_link", "qa_status",
                "trial_id", "phone_id", "lease_state", "hold_expires_at", "claimed_by", "screenshot"],
    "qa_targets": ["enabled", "service", "video_link", "link_num", "affiliate_url", "preferred_slot",
                   "last_queued_at", "last_phone", "times_tested"],
    "proxies": ["enabled", "scheme", "server", "port", "username", "password", "location", "status",
                "outbound_ip", "assigned_phone", "last_checked", "note"],
}
BOOL_COLUMNS = {"enabled", "queue", "engage_ready", "created", "active_on_phone", "done", "prep_phone", "fetch_otp", "approved_auth"}
LOG_TABLES = ("tasks", "reports", "runs", "costs", "phone_report", "audit_log")
TARGET_SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT, help TEXT, position INTEGER);
CREATE TABLE IF NOT EXISTS phones (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, enabled INTEGER DEFAULT 1,
  label TEXT, type TEXT DEFAULT 'cloud', phone_id TEXT, "group" TEXT, google_account TEXT, engage_ready INTEGER DEFAULT 0,
  engage_note TEXT, proxy TEXT, proxy_location TEXT, tiktok TEXT, youtube_channel TEXT, phone_number TEXT);
CREATE TABLE IF NOT EXISTS library (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, name TEXT, action TEXT,
  params_template TEXT, value_hint TEXT, description TEXT, category TEXT);
CREATE TABLE IF NOT EXISTS playbooks (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, playbook TEXT, task TEXT,
  value TEXT, duration_s TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS routine (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, enabled INTEGER DEFAULT 1,
  phone TEXT, task TEXT, value TEXT, duration_s TEXT, note TEXT, account TEXT);
CREATE TABLE IF NOT EXISTS manual (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, queue INTEGER DEFAULT 0, phone TEXT,
  task TEXT, value TEXT, duration_s TEXT, note TEXT, status TEXT, batch TEXT, queued_at TEXT, account TEXT, created_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS videos (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, enabled INTEGER DEFAULT 1,
  phone TEXT, action TEXT, video_link TEXT, comment TEXT, status TEXT, summary TEXT, note TEXT, drafted_at TEXT, batch TEXT,
  evidence TEXT, alternatives TEXT, account TEXT, created_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS feed (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, enabled INTEGER DEFAULT 1,
  phone TEXT, video_link TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS trials (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, enabled INTEGER DEFAULT 1,
  phone TEXT, app TEXT, offer_url TEXT, account_email TEXT, password TEXT, otp_inbox TEXT, success_text TEXT,
  expires_in_days TEXT, status TEXT, claimed_at TEXT, expires_at TEXT, evidence TEXT, note TEXT, batch TEXT,
  created_by TEXT DEFAULT '', approved_auth INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS warmup (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, enabled INTEGER DEFAULT 1,
  phone TEXT, phone_id TEXT, videos_or_min TEXT, keywords TEXT, scheduled_time TEXT, task_id TEXT, status TEXT,
  duration_s TEXT, phone_state TEXT, youtube_shot TEXT, links TEXT, persona_channel TEXT);
CREATE TABLE IF NOT EXISTS personas (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, created INTEGER DEFAULT 0,
  active_on_phone INTEGER DEFAULT 0, phone TEXT, slot TEXT, wave TEXT, region TEXT, channel_name TEXT, handle TEXT,
  avatar_idea TEXT, warmup_keywords TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS handoff (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, done INTEGER DEFAULT 0,
  phone TEXT, channel TEXT, video_link TEXT, what_to_do TEXT, assigned_to TEXT, done_at TEXT, notes TEXT,
  prep_phone INTEGER DEFAULT 0, fetch_otp INTEGER DEFAULT 0, temp_email TEXT, temp_password TEXT, otp_or_link TEXT,
  qa_status TEXT, trial_id INTEGER DEFAULT 0, phone_id TEXT DEFAULT '', lease_state TEXT DEFAULT '',
  hold_expires_at TEXT DEFAULT '', claimed_by TEXT DEFAULT '', screenshot TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS qa_targets (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, enabled INTEGER DEFAULT 1,
  service TEXT, video_link TEXT, link_num TEXT, affiliate_url TEXT, preferred_slot TEXT, last_queued_at TEXT,
  last_phone TEXT, times_tested TEXT);
CREATE TABLE IF NOT EXISTS proxies (id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER, enabled INTEGER DEFAULT 1,
  scheme TEXT DEFAULT 'socks5', server TEXT, port TEXT, username TEXT, password TEXT, location TEXT, status TEXT,
  outbound_ip TEXT, assigned_phone TEXT, last_checked TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS tasks (seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT UNIQUE, device TEXT, action TEXT,
  params TEXT, status TEXT, attempts INTEGER DEFAULT 0, worker TEXT, claimed_at TEXT, finished_at TEXT, result TEXT, batch TEXT,
  phone TEXT, task TEXT, value TEXT, account TEXT, created_at TEXT, created_by TEXT DEFAULT '', trigger_source TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS tasks_batch ON tasks(batch);
CREATE INDEX IF NOT EXISTS tasks_batch_seq ON tasks(batch, seq);
CREATE INDEX IF NOT EXISTS tasks_phone_status ON tasks(phone, status);
CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT, run_id TEXT, task_id TEXT, device TEXT,
  action TEXT, status TEXT, attempts INTEGER, duration_s REAL, message TEXT, output TEXT, phone TEXT, task TEXT,
  created_by TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS reports_ts ON reports(timestamp);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, started TEXT, finished TEXT, workers TEXT,
  total INTEGER, success INTEGER, failed INTEGER, other INTEGER, notes TEXT);
CREATE TABLE IF NOT EXISTS costs (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, timestamp TEXT, run_id TEXT, device TEXT,
  phone_id TEXT, minutes REAL, cost REAL, currency TEXT, started TEXT, ended TEXT, status TEXT, note TEXT);
CREATE INDEX IF NOT EXISTS costs_run_phone ON costs(run_id, phone_id);
CREATE INDEX IF NOT EXISTS costs_date_dev ON costs(date, device);
CREATE INDEX IF NOT EXISTS costs_date ON costs(date);
CREATE TABLE IF NOT EXISTS phone_report (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, timestamp TEXT, run_id TEXT,
  phone TEXT, device TEXT, tasks INTEGER, done INTEGER, failed INTEGER, skipped INTEGER, ads_skipped INTEGER, ads_wait_s INTEGER,
  restarts INTEGER, first_problem TEXT, problems TEXT, UNIQUE(run_id, device));
CREATE TABLE IF NOT EXISTS chat_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, preview TEXT,
  model TEXT DEFAULT 'flash', status TEXT DEFAULT 'idle', agy_conversation_id TEXT, badge TEXT,
  created_at TEXT, updated_at TEXT, user_id INTEGER DEFAULT 0, username TEXT DEFAULT '', role TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS chat_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, role TEXT,
  content TEXT, status TEXT DEFAULT 'done', tools_json TEXT, thinking TEXT, agy_conversation_id TEXT, created_at TEXT);
CREATE INDEX IF NOT EXISTS chat_msg_session ON chat_messages(session_id, id);
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, display_name TEXT DEFAULT '',
  role TEXT DEFAULT 'operator', password_hash TEXT DEFAULT '', enabled INTEGER DEFAULT 1, session_gen INTEGER DEFAULT 1,
  created_at TEXT DEFAULT '', last_login_at TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT, request_id TEXT DEFAULT '',
  user_id INTEGER DEFAULT 0, username TEXT DEFAULT '', role TEXT DEFAULT '', client_ip TEXT DEFAULT '',
  event_type TEXT DEFAULT '', resource TEXT DEFAULT '', detail TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS audit_ts ON audit_log(timestamp);
CREATE TABLE IF NOT EXISTS phone_leases (phone_id TEXT PRIMARY KEY, phone_label TEXT DEFAULT '', handoff_id INTEGER DEFAULT 0,
  trial_id INTEGER DEFAULT 0, lease_token TEXT DEFAULT '', state TEXT DEFAULT 'handoff_open', leased_at TEXT DEFAULT '',
  expires_at TEXT DEFAULT '', reserved_min REAL DEFAULT 5.0, claimed_by TEXT DEFAULT '', cost_run_id TEXT DEFAULT '',
  stop_attempts INTEGER DEFAULT 0, last_error TEXT DEFAULT '');
"""


class Store:
    def __init__(self, path=":memory:"):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.write_gen = 0
        had_existing_file = (path != ":memory:" and os.path.isfile(path) and os.path.getsize(path) > 0)
        self.db = sqlite3.connect(path, timeout=15.0, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.execute("PRAGMA busy_timeout=10000")
            if path != ":memory:":
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.execute("PRAGMA synchronous=NORMAL")
                self.db.execute("PRAGMA wal_autocheckpoint=1000")
                self.db.execute("PRAGMA journal_size_limit=16777216")
            self.db.execute("PRAGMA temp_store=MEMORY")
            self.db.execute("PRAGMA cache_size=-8000")
            self.db.execute("PRAGMA foreign_keys=ON")
            self._migrate(had_existing_file)

    def _migrate(self, had_existing_file=False):
        ver = int(self.db.execute("PRAGMA user_version").fetchone()[0] or 0)
        if had_existing_file and ver < TARGET_SCHEMA_VERSION:
            bak_path = f"{self.path}.bak-v{ver}"
            if not os.path.exists(bak_path):
                try:
                    bak_conn = sqlite3.connect(bak_path)
                    try:
                        self.db.backup(bak_conn)
                    finally:
                        bak_conn.close()
                except OSError:
                    pass
        self.db.executescript(SCHEMA)
        if ver < TARGET_SCHEMA_VERSION:
            additive_columns = {
                "manual": [("created_by", "TEXT DEFAULT ''")],
                "videos": [("created_by", "TEXT DEFAULT ''")],
                "trials": [("created_by", "TEXT DEFAULT ''"), ("approved_auth", "INTEGER DEFAULT 0")],
                "handoff": [
                    ("trial_id", "INTEGER DEFAULT 0"),
                    ("phone_id", "TEXT DEFAULT ''"),
                    ("lease_state", "TEXT DEFAULT ''"),
                    ("hold_expires_at", "TEXT DEFAULT ''"),
                    ("claimed_by", "TEXT DEFAULT ''"),
                    ("screenshot", "TEXT DEFAULT ''"),
                ],
                "tasks": [("created_by", "TEXT DEFAULT ''"), ("trigger_source", "TEXT DEFAULT ''")],
                "reports": [("created_by", "TEXT DEFAULT ''")],
                "chat_sessions": [
                    ("user_id", "INTEGER DEFAULT 0"),
                    ("username", "TEXT DEFAULT ''"),
                    ("role", "TEXT DEFAULT ''"),
                ],
            }
            for tbl, cols in additive_columns.items():
                existing = {str(r["name"]) for r in self.db.execute(f"PRAGMA table_info({tbl})").fetchall()}
                for col_name, col_def in cols:
                    if col_name not in existing:
                        self.db.execute(f"ALTER TABLE {tbl} ADD COLUMN {col_name} {col_def}")
            self.db.execute(f"PRAGMA user_version={TARGET_SCHEMA_VERSION}")

    # -- raw access -----------------------------------------------------------------------------------------------------
    def query(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        rows = self.query(sql, args)
        return rows[0] if rows else None

    def run(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.write_gen += 1
            return cur.lastrowid

    def transaction(self):
        return _Tx(self)

    # -- key/value --------------------------------------------------------------------------------------------------------
    def kv_get(self, key, default=""):
        row = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return row["value"] if row and row["value"] is not None else default

    def kv_set(self, key, value):
        self.run("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def kv_del(self, key):
        self.run("DELETE FROM kv WHERE key=?", (key,))

    # -- the editable tables (rows in `position` order, like sheet rows) ----------------------------------------------------
    def rows(self, table):
        out = self.query(f'SELECT * FROM {table} ORDER BY position, id')
        for r in out:
            for c in list(r):
                if c in BOOL_COLUMNS:
                    r[c] = bool(r[c])
                elif r[c] is None:
                    r[c] = ""                                     # an empty cell is "", never null, for the UI and the engine
        return out

    def add_row(self, table, values, after=None):
        """Add a row at the end, or right after the row with id `after` (everything below shifts down by one)."""
        cols = EDITABLE[table]
        with self.lock:
            pos = (self.one(f"SELECT COALESCE(MAX(position),0)+1 AS p FROM {table}") or {"p": 1})["p"]
            anchor = self.one(f"SELECT position FROM {table} WHERE id=?", (after,)) if after else None
            if anchor:
                pos = anchor["position"] + 1
                self.db.execute(f"UPDATE {table} SET position=position+1 WHERE position>=?", (pos,))
            names = ["position"] + [c for c in cols if c in values]
            args = [pos] + [_db_value(c, values[c]) for c in cols if c in values]
            sql = f'INSERT INTO {table}({",".join(_q(n) for n in names)}) VALUES({",".join("?" * len(names))})'
            return self.run(sql, args)

    def update_row(self, table, row_id, values):
        cols = [c for c in EDITABLE[table] if c in values]
        if not cols:
            return
        sets = ",".join(f"{_q(c)}=?" for c in cols)
        self.run(f"UPDATE {table} SET {sets} WHERE id=?", [_db_value(c, values[c]) for c in cols] + [row_id])

    def delete_row(self, table, row_id):
        self.run(f"DELETE FROM {table} WHERE id=?", (row_id,))

    def swap_fields(self, table, id_a, id_b, fields):
        """Swap the given columns of two rows in one step (a failure cannot leave a half-swapped pair)."""
        cols = [c for c in fields if c in EDITABLE[table]]
        with self.transaction():
            a = self.one(f"SELECT * FROM {table} WHERE id=?", (id_a,))
            b = self.one(f"SELECT * FROM {table} WHERE id=?", (id_b,))
            if not a or not b or not cols:
                return False
            sets = ",".join(f"{_q(c)}=?" for c in cols)
            self.db.execute(f"UPDATE {table} SET {sets} WHERE id=?", [b[c] for c in cols] + [id_a])
            self.db.execute(f"UPDATE {table} SET {sets} WHERE id=?", [a[c] for c in cols] + [id_b])
        return True

    def move_row(self, table, row_id, direction):
        rows = self.query(f"SELECT id, position FROM {table} ORDER BY position, id")
        ids = [r["id"] for r in rows]
        if row_id not in ids:
            return
        i = ids.index(row_id)
        j = i - 1 if direction == "up" else i + 1
        if not (0 <= j < len(ids)):
            return
        ids[i], ids[j] = ids[j], ids[i]
        with self.lock:
            for pos, rid in enumerate(ids, 1):
                self.db.execute(f"UPDATE {table} SET position=? WHERE id=?", (pos, rid))
            self.write_gen += 1

    def replace_rows(self, table, rows):
        """Used by the importer: swap a whole table for the given list of dicts."""
        with self.transaction():                                  # all or nothing: a crash cannot leave a half-filled table
            self.db.execute(f"DELETE FROM {table}")
            for r in rows:
                self.add_row(table, r)

    # -- settings ---------------------------------------------------------------------------------------------------------
    def settings_rows(self):
        return self.query("SELECT key, value, help FROM settings ORDER BY position, key")

    def set_setting(self, key, value, help_text=None):
        row = self.one("SELECT key FROM settings WHERE key=?", (key,))
        if row:
            self.run("UPDATE settings SET value=? WHERE key=?", (str(value), key))
        else:
            pos = (self.one("SELECT COALESCE(MAX(position),0)+1 AS p FROM settings") or {"p": 1})["p"]
            self.run("INSERT INTO settings(key,value,help,position) VALUES(?,?,?,?)", (key, str(value), help_text or "", pos))

    def maintenance(self):
        """Passive WAL checkpoint + query-planner statistics update without blocking active readers."""
        if self.path == ":memory:":
            return
        with self.lock:
            try:
                self.db.execute("PRAGMA wal_checkpoint(PASSIVE)")
                self.db.execute("PRAGMA optimize")
            except sqlite3.Error:
                pass

    def close(self):
        with self.lock:
            self.db.close()


class _Tx:
    def __init__(self, store):
        self.store = store

    def __enter__(self):
        self.store.lock.acquire()
        self.store.db.execute("BEGIN IMMEDIATE")
        return self.store

    def __exit__(self, exc_type, exc, tb):
        try:
            self.store.db.execute("ROLLBACK" if exc_type else "COMMIT")
            if not exc_type:
                self.store.write_gen += 1
        finally:
            self.store.lock.release()
        return False


def _q(name):
    return '"' + name + '"'


def _db_value(col, v):
    if col in BOOL_COLUMNS:
        return 1 if _truthy(v) else 0
    return "" if v is None else str(v)


def _truthy(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("true", "yes", "y", "1", "on", "checked")


def to_json(v):
    return json.dumps(v, ensure_ascii=False)
