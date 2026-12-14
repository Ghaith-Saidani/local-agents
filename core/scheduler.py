"""Scheduled jobs and notifications (memory/vision.db).

A job runs on a schedule:
    once      at a date and time           {"kind": "once", "date": "2026-12-02", "time": "14:00"}
    daily     every day at a time          {"kind": "daily", "time": "08:00"}
    weekly    one day a week at a time     {"kind": "weekly", "weekday": 0, "time": "09:00"}
    interval  every N hours                {"kind": "interval", "hours": 6}

and does one thing:
    briefing  build the daily briefing
    eval      run the eval set and save its score (weekly, core/recap.py)
    recap     build the weekly recap (core/recap.py)
    reminder  show a notification with a text
    prompt    send a message to Vision (as if you typed it) and notify the answer
    backup    nightly backup + old logs cleanup (core/reliability.py)
    health    quick health checks; notifies only about failures
    nightly   a learning night, 01:00-06:30 (core/nightly.py)

If the PC was off at the scheduled time, the job runs once when Vision starts, then
continues on its normal schedule (missed runs are not repeated).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta

from .db import TIME_FMT, SQLiteStore, new_id, now_str

JOB_KINDS = ("briefing", "eval", "recap", "reminder", "prompt", "backup", "health", "nightly")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, schedule TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
    next_run TEXT, last_run TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, link TEXT NOT NULL DEFAULT '',
    read INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
"""


class ScheduleError(ValueError):
    pass


# ---------- schedules ----------


def _hhmm(value: str) -> tuple[int, int]:
    try:
        h, m = (int(x) for x in str(value).strip().split(":"))
    except ValueError as e:
        raise ScheduleError(f"time must be HH:MM, got {value!r}") from e
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ScheduleError(f"invalid time {value!r}")
    return h, m


def validate(s: dict) -> dict:
    """Check a schedule and keep only the fields its kind uses."""
    kind = s.get("kind")
    if kind == "once":
        try:
            datetime.strptime(str(s.get("date")), "%Y-%m-%d")
        except ValueError as e:
            raise ScheduleError(f"date must be YYYY-MM-DD, got {s.get('date')!r}") from e
        _hhmm(s.get("time", ""))
        return {"kind": kind, "date": s["date"], "time": s["time"]}
    if kind == "daily":
        _hhmm(s.get("time", ""))
        return {"kind": kind, "time": s["time"]}
    if kind == "weekly":
        day = s.get("weekday")
        if isinstance(day, str):
            day = WEEKDAYS.index(day.lower()) if day.lower() in WEEKDAYS else None
        if not isinstance(day, int) or not 0 <= day <= 6:
            raise ScheduleError("weekday must be 0 (Monday) to 6 (Sunday)")
        _hhmm(s.get("time", ""))
        return {"kind": kind, "weekday": day, "time": s["time"]}
    if kind == "interval":
        hours = float(s.get("hours") or 0)
        if not 0.25 <= hours <= 24 * 31:
            raise ScheduleError("interval must be between 15 minutes and 31 days")
        return {"kind": kind, "hours": hours}
    raise ScheduleError(f"unknown schedule kind {kind!r}")


def next_run(s: dict, after: datetime) -> datetime | None:
    """The first run strictly after `after` (None: a one-off job that has passed)."""
    if s["kind"] == "interval":
        return after + timedelta(hours=s["hours"])
    h, m = _hhmm(s["time"])
    if s["kind"] == "once":
        at = datetime.strptime(s["date"], "%Y-%m-%d").replace(hour=h, minute=m)
        return at if at > after else None
    at = after.replace(hour=h, minute=m, second=0, microsecond=0)
    if s["kind"] == "daily":
        return at if at > after else at + timedelta(days=1)
    at += timedelta(days=(s["weekday"] - at.weekday()) % 7)  # weekly
    return at if at > after else at + timedelta(days=7)


def describe(s: dict) -> str:
    if s["kind"] == "once":
        return f"once on {s['date']} at {s['time']}"
    if s["kind"] == "daily":
        return f"every day at {s['time']}"
    if s["kind"] == "weekly":
        return f"every {WEEKDAYS[s['weekday']].capitalize()} at {s['time']}"
    hours = s["hours"]
    return f"every {hours:g} hour{'s' if hours != 1 else ''}"


def _fmt(t: datetime | None) -> str | None:
    return t.strftime(TIME_FMT) if t else None


# ---------- store ----------


class Scheduler(SQLiteStore):
    """Jobs and notifications. `listeners` are called for every new notification
    (the tray icon registers one to show a Windows notification)."""

    SCHEMA = SCHEMA

    def __init__(self, base_dir=None):
        super().__init__(base_dir)
        self.listeners: list[Callable[[dict], None]] = []
        self.paused = False  # "pause all" from the tray or dashboard

    # ---------- jobs ----------
    @staticmethod
    def _decode(row: dict) -> dict:
        row["schedule"] = json.loads(row["schedule"])
        row["enabled"] = bool(row["enabled"])
        row["when"] = describe(row["schedule"])
        return row

    def add_job(self, kind: str, title: str, schedule: dict, payload: str = "") -> dict:
        if kind not in JOB_KINDS:
            raise ScheduleError(f"job kind must be one of {JOB_KINDS}")
        sched = validate(schedule)
        nxt = next_run(sched, datetime.now())
        if nxt is None:
            raise ScheduleError("that time has already passed")
        jid = new_id()
        self._write(
            (
                "INSERT INTO jobs (id, kind, title, schedule, payload, next_run, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (jid, kind, title.strip()[:200], json.dumps(sched), payload, _fmt(nxt), now_str()),
            )
        )
        return self.get_job(jid)

    def get_job(self, jid: str) -> dict | None:
        rows = self._all("SELECT * FROM jobs WHERE id=?", (jid,))
        return self._decode(rows[0]) if rows else None

    def list_jobs(self) -> list[dict]:
        rows = self._all("SELECT * FROM jobs ORDER BY enabled DESC, next_run, created_at")
        return [self._decode(r) for r in rows]

    def set_enabled(self, jid: str, enabled: bool) -> dict | None:
        job = self.get_job(jid)
        if not job:
            return None
        nxt = next_run(job["schedule"], datetime.now()) if enabled else None
        if enabled and nxt is None:
            raise ScheduleError("that one-off time has already passed")
        self._write(
            ("UPDATE jobs SET enabled=?, next_run=? WHERE id=?", (int(enabled), _fmt(nxt), jid))
        )
        return self.get_job(jid)

    def delete_job(self, jid: str) -> bool:
        return bool(self._write(("DELETE FROM jobs WHERE id=?", (jid,))))

    def due_jobs(self, now: datetime | None = None) -> list[dict]:
        if self.paused:
            return []
        rows = self._all(
            "SELECT * FROM jobs WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=? "
            "ORDER BY next_run",
            (_fmt(now or datetime.now()),),
        )
        return [self._decode(r) for r in rows]

    def finish_job(self, jid: str, now: datetime | None = None) -> None:
        """Record a run and plan the next one (one-off jobs switch off)."""
        job = self.get_job(jid)
        if not job:
            return
        now = now or datetime.now()
        nxt = next_run(job["schedule"], now)
        self._write(
            (
                "UPDATE jobs SET last_run=?, next_run=?, enabled=? WHERE id=?",
                (_fmt(now), _fmt(nxt), int(nxt is not None and job["enabled"]), jid),
            )
        )

    def postpone(self, jid: str, until: datetime) -> None:
        """Move the next run of a due job to a later time (the job is not finished)."""
        self._write(("UPDATE jobs SET next_run=? WHERE id=?", (_fmt(until), jid)))

    def ensure_job(self, kind: str, title: str, schedule: dict) -> dict:
        """A built-in job exists exactly once (created on first start)."""
        for job in self.list_jobs():
            if job["kind"] == kind:
                return job
        return self.add_job(kind, title, schedule)

    def ensure_briefing(self, time: str) -> dict:
        return self.ensure_job("briefing", "Daily briefing", {"kind": "daily", "time": time})

    def ensure_daily(self, kind: str, title: str, time: str, run_now: bool = False) -> dict:
        """A daily system job (backup, health) exists exactly once; `run_now` makes its
        first run happen at once when it is created."""
        for job in self.list_jobs():
            if job["kind"] == kind:
                return job
        job = self.add_job(kind, title, {"kind": "daily", "time": time})
        if run_now:
            self._exec("UPDATE jobs SET next_run=? WHERE id=?", (now_str(), job["id"]))
        return self.get_job(job["id"])

    # ---------- notifications ----------
    def notify(self, title: str, body: str, link: str = "") -> dict:
        note = {
            "id": new_id(),
            "title": title[:200],
            "body": body[:2000],
            "link": link,
            "read": False,
            "created_at": now_str(),
        }
        self._write(
            (
                "INSERT INTO notifications VALUES (?,?,?,?,0,?)",
                (note["id"], note["title"], note["body"], link, note["created_at"]),
            )
        )
        for listener in list(self.listeners):
            try:
                listener(note)
            except Exception:  # a broken listener (e.g. tray closed) must not stop jobs
                self.listeners.remove(listener)
        return note

    def notifications(self, limit: int = 30) -> list[dict]:
        rows = self._all(
            "SELECT * FROM notifications ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
        )
        for r in rows:
            r["read"] = bool(r["read"])
        return rows

    def unread(self) -> int:
        return self._all("SELECT COUNT(*) AS n FROM notifications WHERE read=0")[0]["n"]

    def mark_all_read(self) -> None:
        self._write(("UPDATE notifications SET read=1 WHERE read=0", ()))
