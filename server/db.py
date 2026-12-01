"""SQLite em um arquivo só (copiar o arquivo = migrar o estado)."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  job_id TEXT PRIMARY KEY,
  vod_id TEXT,
  url TEXT NOT NULL,
  channel_login TEXT,
  title TEXT,
  origin TEXT NOT NULL DEFAULT 'manual',      -- manual | monitor
  status TEXT NOT NULL DEFAULT 'PENDENTE',
  current_stage TEXT,
  error TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  retry_after TEXT,
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  claimed_by TEXT,
  lease_until TEXT,
  duration_s REAL,
  vod_created_at TEXT,
  expires_at TEXT,
  stages TEXT NOT NULL DEFAULT '{}',
  logs TEXT NOT NULL DEFAULT '[]',
  options TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS candidates (job_id TEXT PRIMARY KEY, doc TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judgements (
  job_id TEXT PRIMARY KEY, doc TEXT NOT NULL, source TEXT NOT NULL, created_at TEXT NOT NULL,
  delivered INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clips (job_id TEXT PRIMARY KEY, doc TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS render_requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, clip_id TEXT NOT NULL, template TEXT,
  status TEXT NOT NULL DEFAULT 'PENDENTE', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channels (
  login TEXT PRIMARY KEY,
  user_id TEXT,
  display_name TEXT,
  broadcaster_type TEXT,
  template TEXT,
  top_n INTEGER NOT NULL DEFAULT 10,
  active INTEGER NOT NULL DEFAULT 1,
  authorized_note TEXT,
  last_checked TEXT,
  last_error TEXT,
  added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workers (worker_id TEXT PRIMARY KEY, last_seen TEXT NOT NULL, info TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS notifications (key TEXT PRIMARY KEY, sent_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

JSON_COLS = {"stages", "logs", "options", "doc", "info"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).isoformat(timespec="seconds")


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class DB:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(SCHEMA)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [row_to_dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            return self._conn.execute(sql, params).rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def row_to_dict(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for k in JSON_COLS & d.keys():
        if isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except json.JSONDecodeError:
                pass
    return d


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)
