"""Shared SQLite setup for the stores that live in memory/vision.db
(memory, library, coding tasks, scheduled jobs, notifications, skills...)."""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from pathlib import Path

TIME_FMT = "%Y-%m-%d %H:%M:%S"


def now_str() -> str:
    return time.strftime(TIME_FMT)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class SQLiteStore:
    """One connection per store, shared across threads behind a lock (WAL mode)."""

    SCHEMA = ""

    def __init__(self, base_dir: Path | None = None):
        from .config import load_config, project_path

        base = Path(base_dir) if base_dir else project_path(load_config()["paths"]["memory_dir"])
        base.mkdir(parents=True, exist_ok=True)
        self.base_dir = base
        self.lock = threading.RLock()
        self.db = sqlite3.connect(base / "vision.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")  # faster writes, reads never blocked
        self.db.execute("PRAGMA synchronous=NORMAL")  # safe with WAL, far fewer disk flushes
        if self.SCHEMA:
            self.db.executescript(self.SCHEMA)

    def close(self) -> None:
        self.db.close()

    def _all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, params).fetchall()]

    def _one(self, sql: str, params: tuple = ()) -> dict | None:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    def _exec(self, sql: str, params: tuple = ()) -> int:
        """One write statement; returns the rows it changed."""
        return self._write((sql, params))

    def _write(self, *statements: tuple[str, tuple]) -> int:
        """Run statements in one transaction; returns rows changed by the last one."""
        with self.lock, self.db:
            cur = None
            for sql, params in statements:
                cur = self.db.execute(sql, params)
            return cur.rowcount if cur else 0
