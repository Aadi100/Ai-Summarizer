"""Small SQLite helper. WAL mode so the web server and the workers can share one file."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any, Iterable


class DB:
    def __init__(self, path: str, schema: str):
        self.path = path
        self._local = threading.local()
        self._write_lock = threading.Lock()
        with self._conn() as c:
            c.executescript(schema)

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=30000")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.c = c
        return c

    def ensure_column(self, table: str, col: str, decl: str) -> None:
        """Small migration helper: add a column to an existing database if it's missing."""
        cols = {r["name"] for r in self.all(f"PRAGMA table_info({table})")}
        if col not in cols:
            self.run(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    def run(self, sql: str, args: Iterable[Any] = ()) -> int:
        with self._write_lock:
            cur = self._conn().execute(sql, tuple(args))
            return cur.lastrowid if cur.lastrowid else cur.rowcount

    def all(self, sql: str, args: Iterable[Any] = ()) -> list[dict]:
        return [dict(r) for r in self._conn().execute(sql, tuple(args)).fetchall()]

    def one(self, sql: str, args: Iterable[Any] = ()) -> dict | None:
        r = self._conn().execute(sql, tuple(args)).fetchone()
        return dict(r) if r else None

    def tx(self, fn):
        """Run fn(conn) inside one write transaction."""
        with self._write_lock:
            c = self._conn()
            c.execute("BEGIN IMMEDIATE")
            try:
                out = fn(c)
                c.execute("COMMIT")
                return out
            except Exception:
                c.execute("ROLLBACK")
                raise


def now() -> float:
    return time.time()


def dumps(x: Any) -> str:
    return json.dumps(x, ensure_ascii=False)


ACCOUNTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL, name TEXT DEFAULT '',
  plan TEXT NOT NULL DEFAULT 'free', plan_until REAL, plan_source TEXT DEFAULT '', billing_ref TEXT DEFAULT '',
  token_version INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS api_keys (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  key_hash TEXT UNIQUE NOT NULL, prefix TEXT NOT NULL, name TEXT DEFAULT '', created REAL NOT NULL,
  last_used REAL, revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS usage (
  user_id INTEGER NOT NULL, tool TEXT NOT NULL, period TEXT NOT NULL, metric TEXT NOT NULL,
  amount REAL NOT NULL DEFAULT 0, PRIMARY KEY (user_id, tool, period, metric)
);
CREATE TABLE IF NOT EXISTS billing_events (
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, event_id TEXT NOT NULL, kind TEXT, email TEXT,
  payload TEXT, created REAL NOT NULL, UNIQUE (source, event_id)
);
"""

APP_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, ext TEXT,
  size INTEGER, path TEXT, media_path TEXT, duration REAL, pages INTEGER, source_lang TEXT,
  status TEXT NOT NULL DEFAULT 'queued', error TEXT, text_chars INTEGER DEFAULT 0, sha256 TEXT,
  created REAL NOT NULL, deleted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS files_user ON files(user_id, created);
CREATE TABLE IF NOT EXISTS transcripts (
  file_id TEXT PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE, engine TEXT, language TEXT,
  segments TEXT NOT NULL, text TEXT NOT NULL, seconds REAL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, file_id TEXT, type TEXT NOT NULL, params TEXT,
  status TEXT NOT NULL DEFAULT 'queued', progress REAL DEFAULT 0, message TEXT DEFAULT '', result TEXT,
  priority INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL, started REAL, finished REAL
);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status, priority, created);
CREATE TABLE IF NOT EXISTS outputs (
  id INTEGER PRIMARY KEY, file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE, fmt TEXT NOT NULL,
  lang TEXT NOT NULL, content TEXT NOT NULL, model TEXT, tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0,
  cost REAL DEFAULT 0, seconds REAL, created REAL NOT NULL, UNIQUE (file_id, fmt, lang)
);
CREATE TABLE IF NOT EXISTS shares (
  token TEXT PRIMARY KEY, file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE, user_id INTEGER NOT NULL,
  with_transcript INTEGER NOT NULL DEFAULT 0, views INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL,
  revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS chats (
  id INTEGER PRIMARY KEY, file_id TEXT NOT NULL REFERENCES files(id) ON DELETE CASCADE, user_id INTEGER NOT NULL,
  role TEXT NOT NULL, content TEXT NOT NULL, refs TEXT, created REAL NOT NULL
);
"""
