"""The picture service's own memory: its queue and its own list of charges.

This list is kept apart from the web server's ledger on purpose. It plays the part of the
supplier's bill, so the two can be compared after a crash.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS pictures(
  id TEXT PRIMARY KEY, key TEXT, request TEXT NOT NULL, state TEXT NOT NULL,
  error TEXT NOT NULL DEFAULT '', file TEXT, draw_s REAL, at REAL NOT NULL, finished_at REAL);
CREATE UNIQUE INDEX IF NOT EXISTS pictures_key ON pictures(key) WHERE key IS NOT NULL;
CREATE TABLE IF NOT EXISTS charges(picture_id TEXT PRIMARY KEY, cents INTEGER NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS submits(seq INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, picture_id TEXT, was_new INTEGER, at REAL);
CREATE TABLE IF NOT EXISTS counts(point TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS faults(point TEXT, n INTEGER, kind TEXT, about TEXT, at REAL);
"""


class Store:
    def __init__(self, folder: Path, price_cents: int, use_keys: bool = True):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.price_cents, self.use_keys = price_cents, use_keys
        self.conn = sqlite3.connect(self.folder / "pictures.db", check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()
        # A picture that was being drawn when the service stopped is drawn again. It was not charged.
        self.conn.execute("UPDATE pictures SET state='waiting' WHERE state='drawing'")

    def _do(self, sql, *args):
        with self.lock:
            return self.conn.execute(sql, args)

    def accept(self, key: str | None, request: dict) -> tuple[str, bool]:
        """Take a request. The same key again returns the first job and makes nothing new."""
        if not self.use_keys:
            key = None
        with self.lock:
            row = self._do("SELECT id FROM pictures WHERE key=?", key).fetchone() if key else None
            if row:
                picture_id, new = row["id"], False
            else:
                picture_id, new = uuid.uuid4().hex[:12], True
                self._do("INSERT INTO pictures(id, key, request, state, at) VALUES(?,?,?,'waiting',?)",
                         picture_id, key, json.dumps(request), time.time())
            self._do("INSERT INTO submits(key, picture_id, was_new, at) VALUES(?,?,?,?)", key, picture_id, new, time.time())
        return picture_id, new

    def take_next(self):
        with self.lock:
            row = self._do("SELECT * FROM pictures WHERE state='waiting' ORDER BY at, rowid LIMIT 1").fetchone()
            if row:
                self._do("UPDATE pictures SET state='drawing' WHERE id=?", row["id"])
            return row

    def finish(self, picture_id: str, file: str, draw_s: float):
        """Finished and charged in one step, as a paid service would do it."""
        now = time.time()
        with self.lock, self.conn:  # commits at the end, rolls back on an error
            self.conn.execute("BEGIN IMMEDIATE")
            self._do("UPDATE pictures SET state='finished', file=?, draw_s=?, finished_at=? WHERE id=?", file, draw_s, now, picture_id)
            self._do("INSERT INTO charges VALUES(?,?,?)", picture_id, self.price_cents, now)

    def fail(self, picture_id: str, error: str):
        self._do("UPDATE pictures SET state='failed', error=?, finished_at=? WHERE id=?", error, time.time(), picture_id)

    def get(self, picture_id: str):
        return self._do("SELECT * FROM pictures WHERE id=?", picture_id).fetchone()

    def find(self, key: str):
        return self._do("SELECT * FROM pictures WHERE key=?", key).fetchall()

    def busy(self) -> bool:
        return self._do("SELECT 1 FROM pictures WHERE state IN ('waiting','drawing') LIMIT 1").fetchone() is not None

    def bill(self):
        rows = self._do("SELECT c.picture_id, c.cents, c.at, p.key, p.request, p.draw_s FROM charges c "
                        "JOIN pictures p ON p.id=c.picture_id ORDER BY c.at").fetchall()
        return [dict(r) for r in rows]

    def count(self, point: str) -> int:
        with self.lock:
            self._do("INSERT INTO counts VALUES(?,1) ON CONFLICT(point) DO UPDATE SET n=n+1", point)
            return self._do("SELECT n FROM counts WHERE point=?", point).fetchone()["n"]

    def log_fault(self, point, n, kind, about, at):
        self._do("INSERT INTO faults VALUES(?,?,?,?,?)", point, n, kind, about, at)

    def faults(self):
        return [dict(r) for r in self._do("SELECT * FROM faults ORDER BY at").fetchall()]

    def submits(self):
        return [dict(r) for r in self._do("SELECT * FROM submits ORDER BY seq").fetchall()]
