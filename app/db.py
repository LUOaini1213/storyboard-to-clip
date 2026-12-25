"""One SQLite file holds everything that must survive a stop: projects, jobs, money and events."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(
  id TEXT PRIMARY KEY, created_at REAL NOT NULL, idea TEXT NOT NULL, state TEXT NOT NULL,
  cap_cents INTEGER NOT NULL, questions TEXT, answers TEXT, storyboard TEXT, writer TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), kind TEXT NOT NULL,
  shot INTEGER NOT NULL, revision INTEGER NOT NULL, state TEXT NOT NULL, request TEXT NOT NULL,
  price_cents INTEGER NOT NULL DEFAULT 0, key_no INTEGER NOT NULL DEFAULT 1,
  maybe_sent INTEGER NOT NULL DEFAULT 0, keys_ok INTEGER NOT NULL DEFAULT 0, provider_id TEXT, tries INTEGER NOT NULL DEFAULT 0,
  next_at REAL NOT NULL, progress REAL NOT NULL DEFAULT 0, reason TEXT, file TEXT, draw_s REAL,
  created_at REAL NOT NULL, sent_at REAL, finished_at REAL,
  UNIQUE(project_id, kind, shot, revision));
CREATE INDEX IF NOT EXISTS jobs_due ON jobs(state, next_at);
CREATE TABLE IF NOT EXISTS ledger(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, job_id TEXT NOT NULL,
  send_key TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('hold','charge','release')),
  cents INTEGER NOT NULL, at REAL NOT NULL, note TEXT, UNIQUE(send_key, kind));
CREATE TABLE IF NOT EXISTS requests(
  key TEXT PRIMARY KEY, body_hash TEXT NOT NULL, reply TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, at REAL NOT NULL,
  type TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_project ON events(project_id, seq);
"""


class Database:
    """A single connection behind a lock. The load is a few writes a second, so this is enough."""

    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()

    @contextmanager
    def tx(self):
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            self.conn.execute("COMMIT")

    def all(self, sql, *args):
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args)]

    def one(self, sql, *args):
        with self.lock:
            row = self.conn.execute(sql, args).fetchone()
        return dict(row) if row else None

    def close(self):
        with self.lock:
            self.conn.close()


def add_event(conn, project_id, at, type_, **data):
    conn.execute("INSERT INTO events(project_id, at, type, data) VALUES(?,?,?,?)",
                 (project_id, at, type_, json.dumps(data, ensure_ascii=False)))
