"""SQLite access layer (C2 storage + C8 storage).

Integrity rules are enforced in the database itself, not only in Python:
  * audit_events is append-only (UPDATE and DELETE are aborted by triggers).
  * Records that must never change after creation are immutable the same way.
Anyone with raw file access can still bypass triggers, which is why the audit log
is also hash-chained (see audit.py) so tampering is detectable.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterable

IMMUTABLE_TABLES = [
    "requests",
    "requesters",
    "ai_suggestions",
    "officer_decisions",
    "legal_reviews",
    "release_actions",
    "records_returns",
    "change_entries",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  display_name TEXT NOT NULL,
  role TEXT NOT NULL,
  department_id TEXT,
  password_hash TEXT NOT NULL,
  salt TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(user_id),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests(
  seq INTEGER PRIMARY KEY,
  request_id TEXT UNIQUE NOT NULL,
  received_at TEXT NOT NULL,
  channel TEXT NOT NULL,
  entered_by INTEGER,
  request_text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requesters(
  request_id TEXT PRIMARY KEY REFERENCES requests(request_id),
  name TEXT,
  email TEXT
);
CREATE TABLE IF NOT EXISTS case_status(
  request_id TEXT PRIMARY KEY REFERENCES requests(request_id),
  status TEXT NOT NULL,
  owner_user_id INTEGER,
  status_changed_at TEXT NOT NULL,
  sampling_marked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ai_suggestions(
  suggestion_id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL REFERENCES requests(request_id),
  model_id TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  department_catalog_version TEXT NOT NULL,
  category_catalog_version TEXT NOT NULL,
  departments_json TEXT NOT NULL,
  flags_json TEXT NOT NULL,
  confidence TEXT NOT NULL,
  latency_ms INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'candidate',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS officer_decisions(
  decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL REFERENCES requests(request_id),
  suggestion_id INTEGER REFERENCES ai_suggestions(suggestion_id),
  user_id INTEGER NOT NULL REFERENCES users(user_id),
  stage TEXT NOT NULL,
  action TEXT NOT NULL,
  final_departments_json TEXT NOT NULL,
  final_flags_json TEXT NOT NULL,
  removed_flag_reasons_json TEXT NOT NULL,
  decided_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS legal_reviews(
  review_id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL REFERENCES requests(request_id),
  user_id INTEGER NOT NULL REFERENCES users(user_id),
  outcome TEXT NOT NULL,
  note TEXT NOT NULL,
  reviewed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release_actions(
  release_id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL REFERENCES requests(request_id),
  user_id INTEGER NOT NULL REFERENCES users(user_id),
  released_at TEXT NOT NULL,
  legal_review_id INTEGER REFERENCES legal_reviews(review_id)
);
CREATE TABLE IF NOT EXISTS records_returns(
  return_id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL REFERENCES requests(request_id),
  user_id INTEGER NOT NULL REFERENCES users(user_id),
  department_id TEXT NOT NULL,
  note TEXT NOT NULL,
  returned_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS queue_entries(
  entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
  queue TEXT NOT NULL,
  request_id TEXT NOT NULL,
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL,
  closed_at TEXT
);
CREATE TABLE IF NOT EXISTS notifications(
  notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL,
  department_id TEXT NOT NULL,
  scoped_text TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts(
  alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT NOT NULL,
  level TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(request_id, level)
);
CREATE TABLE IF NOT EXISTS change_entries(
  change_id INTEGER PRIMARY KEY AUTOINCREMENT,
  change_type TEXT NOT NULL,
  description TEXT NOT NULL,
  config_fingerprint TEXT NOT NULL,
  supervisor_user_id INTEGER NOT NULL REFERENCES users(user_id),
  counsel_user_id INTEGER NOT NULL REFERENCES users(user_id),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events(
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT,
  actor_type TEXT NOT NULL,
  actor_id INTEGER,
  event_type TEXT NOT NULL,
  before_state TEXT,
  after_state TEXT,
  detail_json TEXT NOT NULL,
  timestamp TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_request ON audit_events(request_id);
CREATE INDEX IF NOT EXISTS idx_queue_open ON queue_entries(queue, closed_at);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_events
  BEGIN SELECT RAISE(ABORT, 'audit_append_only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_events
  BEGIN SELECT RAISE(ABORT, 'audit_append_only'); END;
"""


def _immutable_triggers() -> str:
    parts = []
    for t in IMMUTABLE_TABLES:
        for op in ("UPDATE", "DELETE"):
            parts.append(
                f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} "
                f"BEGIN SELECT RAISE(ABORT, 'immutable_record'); END;"
            )
    return "\n".join(parts)


class Database:
    """One shared connection guarded by a re-entrant lock. Fine for a prototype;
    a production system would use a real database server and a connection pool."""

    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.lock = threading.RLock()
        self._depth = 0
        self.tamper_hook: Callable[[str, str], None] | None = None
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.executescript(_immutable_triggers())

    @contextmanager
    def transaction(self):
        with self.lock:
            outer = self._depth == 0
            if outer:
                self.conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                if outer:
                    self.conn.execute("ROLLBACK")
                raise
            else:
                self._depth -= 1
                if outer:
                    self.conn.execute("COMMIT")

    def execute(self, sql: str, params: Iterable = ()) -> sqlite3.Cursor:
        with self.lock:
            try:
                return self.conn.execute(sql, tuple(params))
            except sqlite3.IntegrityError as exc:
                msg = str(exc)
                if ("audit_append_only" in msg or "immutable_record" in msg) and self.tamper_hook:
                    self.tamper_hook(sql, msg)
                raise

    def one(self, sql: str, params: Iterable = ()):
        return self.execute(sql, params).fetchone()

    def all(self, sql: str, params: Iterable = ()):
        return self.execute(sql, params).fetchall()

    def close(self) -> None:
        self.conn.close()
