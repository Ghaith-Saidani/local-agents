"""Research library and topic watches (same SQLite file as memory: memory/vision.db).

- research:   every quick answer, deep report and news digest, with its sources
- library_fts: full-text index (accent-insensitive) so past research is found instantly
- watches:    topics followed for news, checked on a schedule
- watch_seen: article URLs already reported, so digests only show what's new
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from .research import ResearchResult, normalize_url

SCHEMA = """
CREATE TABLE IF NOT EXISTS research (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, question TEXT NOT NULL, title TEXT NOT NULL,
    answer TEXT NOT NULL, sources TEXT NOT NULL, watch_id TEXT, seconds REAL,
    read INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_research_created ON research(created_at);
CREATE VIRTUAL TABLE IF NOT EXISTS library_fts USING fts5(
    id UNINDEXED, title, question, answer, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS watches (
    id TEXT PRIMARY KEY, topic TEXT NOT NULL, interval_hours REAL NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1, last_run TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS watch_seen (
    watch_id TEXT NOT NULL, url TEXT NOT NULL, seen_at TEXT NOT NULL,
    PRIMARY KEY (watch_id, url));
"""

TIME_FMT = "%Y-%m-%d %H:%M:%S"


def _now() -> str:
    return time.strftime(TIME_FMT)


def _id() -> str:
    return uuid.uuid4().hex[:12]


def fts_query(text: str) -> str:
    """Turn free text into a safe FTS5 query: every word as a prefix, any order."""
    words = re.findall(r"\w+", text, flags=re.UNICODE)
    return " OR ".join(f'"{w}"*' for w in words[:12])


class Library:
    def __init__(self, base_dir: Path | None = None):
        from .config import load_config, project_path

        base = Path(base_dir) if base_dir else project_path(load_config()["paths"]["memory_dir"])
        base.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(base / "vision.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def _all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, params).fetchall()]

    def _write(self, *statements: tuple[str, tuple]) -> int:
        """Run statements in one transaction; returns rows changed by the last one."""
        with self.lock, self.db:
            cur = None
            for sql, params in statements:
                cur = self.db.execute(sql, params)
            return cur.rowcount if cur else 0

    @staticmethod
    def _decode(row: dict) -> dict:
        row["sources"] = json.loads(row["sources"])
        row["read"] = bool(row["read"])
        return row

    # ---------- research ----------
    def save(self, r: ResearchResult, watch_id: str | None = None) -> str:
        rid = _id()
        self._write(
            (
                "INSERT INTO research VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    rid,
                    r.kind,
                    r.question,
                    r.title,
                    r.answer,
                    json.dumps(r.sources),
                    watch_id,
                    r.seconds,
                    0,
                    _now(),
                ),
            ),
            (
                "INSERT INTO library_fts (id, title, question, answer) VALUES (?,?,?,?)",
                (rid, r.title, r.question, r.answer),
            ),
        )
        return rid

    def get(self, rid: str) -> dict | None:
        rows = self._all("SELECT * FROM research WHERE id=?", (rid,))
        return self._decode(rows[0]) if rows else None

    def mark_read(self, rid: str) -> None:
        self._write(("UPDATE research SET read=1 WHERE id=?", (rid,)))

    def delete(self, rid: str) -> bool:
        return bool(
            self._write(
                ("DELETE FROM library_fts WHERE id=?", (rid,)),
                ("DELETE FROM research WHERE id=?", (rid,)),
            )
        )

    def recent(self, kind: str | None = None, limit: int = 100) -> list[dict]:
        cols = "id, kind, question, title, watch_id, seconds, read, created_at, sources"
        if kind:
            rows = self._all(
                f"SELECT {cols} FROM research WHERE kind=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (kind, limit),
            )
        else:
            rows = self._all(
                f"SELECT {cols} FROM research ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            )
        return [self._decode(r) for r in rows]

    def search(self, text: str, limit: int = 10) -> list[dict]:
        q = fts_query(text)
        if not q:
            return []
        rows = self._all(
            "SELECT r.id, r.kind, r.question, r.title, r.watch_id, r.seconds, r.read, "
            "r.created_at, r.sources, snippet(library_fts, 3, '[', ']', ' … ', 24) AS snippet "
            "FROM library_fts JOIN research r ON r.id = library_fts.id "
            "WHERE library_fts MATCH ? ORDER BY bm25(library_fts) LIMIT ?",
            (q, limit),
        )
        return [self._decode(r) for r in rows]

    def unread_count(self) -> int:
        return self._all("SELECT COUNT(*) AS n FROM research WHERE read=0 AND kind='digest'")[0][
            "n"
        ]

    # ---------- watches ----------
    def add_watch(self, topic: str, interval_hours: float) -> dict:
        wid = _id()
        self._write(
            (
                "INSERT INTO watches VALUES (?,?,?,?,?,?)",
                (wid, topic.strip(), interval_hours, 1, None, _now()),
            )
        )
        return self.get_watch(wid)

    def get_watch(self, wid: str) -> dict | None:
        rows = self._all("SELECT * FROM watches WHERE id=?", (wid,))
        if rows:
            rows[0]["enabled"] = bool(rows[0]["enabled"])
        return rows[0] if rows else None

    def list_watches(self) -> list[dict]:
        rows = self._all("SELECT * FROM watches ORDER BY created_at, rowid")
        for r in rows:
            r["enabled"] = bool(r["enabled"])
        return rows

    def update_watch(
        self,
        wid: str,
        *,
        topic: str | None = None,
        interval_hours: float | None = None,
        enabled: bool | None = None,
    ) -> dict | None:
        w = self.get_watch(wid)
        if not w:
            return None
        self._write(
            (
                "UPDATE watches SET topic=?, interval_hours=?, enabled=? WHERE id=?",
                (
                    topic.strip() if topic else w["topic"],
                    interval_hours or w["interval_hours"],
                    int(w["enabled"] if enabled is None else enabled),
                    wid,
                ),
            )
        )
        return self.get_watch(wid)

    def delete_watch(self, wid: str) -> bool:
        return bool(
            self._write(
                ("DELETE FROM watch_seen WHERE watch_id=?", (wid,)),
                ("UPDATE research SET watch_id=NULL WHERE watch_id=?", (wid,)),
                ("DELETE FROM watches WHERE id=?", (wid,)),
            )
        )

    def due_watches(self, now: datetime | None = None) -> list[dict]:
        now = now or datetime.now()
        due = []
        for w in self.list_watches():
            if not w["enabled"]:
                continue
            last = datetime.strptime(w["last_run"], TIME_FMT) if w["last_run"] else None
            if last is None or now - last >= timedelta(hours=w["interval_hours"]):
                due.append(w)
        return due

    def seen_urls(self, wid: str) -> set[str]:
        return {r["url"] for r in self._all("SELECT url FROM watch_seen WHERE watch_id=?", (wid,))}

    def finish_watch_run(self, wid: str, new_urls: list[str]) -> None:
        now = _now()
        self._write(
            *[
                ("INSERT OR IGNORE INTO watch_seen VALUES (?,?,?)", (wid, normalize_url(u), now))
                for u in new_urls
            ],
            ("UPDATE watches SET last_run=? WHERE id=?", (now, wid)),
        )
