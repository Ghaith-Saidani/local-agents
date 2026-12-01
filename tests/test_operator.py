"""Scheduler, organizer, briefing and scheduled jobs (offline: no model, web or PC changes
outside a temp folder)."""

import asyncio
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from conftest import FakeRouter, say

from core import briefing
from core.operator import OrganizeError, Organizer, category_of, check_folder, health_warnings
from core.operator_tools import relative_time, to_schedule
from core.scheduler import ScheduleError, Scheduler, describe, next_run, validate

MON_10 = datetime(2026, 11, 30, 10, 0)  # a Monday


# ---------- schedules ----------


def test_next_run_for_each_kind():
    assert next_run({"kind": "daily", "time": "08:00"}, MON_10) == datetime(2026, 12, 1, 8, 0)
    assert next_run({"kind": "daily", "time": "18:30"}, MON_10) == datetime(2026, 11, 30, 18, 30)
    weekly = {"kind": "weekly", "weekday": 0, "time": "09:00"}  # Monday 9:00 has passed
    assert next_run(weekly, MON_10) == datetime(2026, 12, 7, 9, 0)
    friday = {"kind": "weekly", "weekday": 4, "time": "17:00"}
    assert next_run(friday, MON_10) == datetime(2026, 12, 4, 17, 0)
    assert next_run({"kind": "interval", "hours": 3}, MON_10) == datetime(2026, 11, 30, 13, 0)
    once = {"kind": "once", "date": "2026-11-30", "time": "09:00"}
    assert next_run(once, MON_10) is None  # already passed


def test_schedules_are_validated():
    assert validate({"kind": "weekly", "weekday": "friday", "time": "17:00"})["weekday"] == 4
    assert describe(validate({"kind": "interval", "hours": 2})) == "every 2 hours"
    for bad in (
        {"kind": "daily", "time": "25:00"},
        {"kind": "once", "date": "tomorrow", "time": "09:00"},
        {"kind": "weekly", "weekday": 9, "time": "09:00"},
        {"kind": "interval", "hours": 0.01},
        {"kind": "monthly"},
    ):
        with pytest.raises(ScheduleError):
            validate(bad)


def test_relative_times_are_computed_in_code():
    assert relative_time("remind me in 20 minutes to stretch", MON_10) == {
        "kind": "once", "date": "2026-11-30", "time": "10:20",
    }  # fmt: skip
    assert relative_time("rappelle-moi dans 2 heures", MON_10)["time"] == "12:00"
    # seconds round UP: "in 1 minute" at 10:00:45 is 10:02, not 10:01 (which would pass
    # before the reminder is even saved)
    late = MON_10.replace(second=45)
    assert relative_time("remind me in 1 minute", late)["time"] == "10:02"
    assert relative_time("every day at 9", MON_10) is None
    # the model sometimes puts the date inside "time"
    assert to_schedule({"repeat": "once", "time": "2026-12-02 14:00", "date": ""}) == {
        "kind": "once", "date": "2026-12-02", "time": "14:00",
    }  # fmt: skip


# ---------- jobs and notifications ----------


def test_jobs_run_when_due_and_plan_the_next_run(tmp_path):
    s = Scheduler(tmp_path)
    daily = s.add_job("reminder", "Water", {"kind": "daily", "time": "08:00"}, "drink water")
    later = datetime.now().replace(microsecond=0)
    future = s.add_job("reminder", "Later", {"kind": "interval", "hours": 48})
    assert s.due_jobs(later) == []  # nothing due yet
    tomorrow_9 = datetime.strptime(daily["next_run"], "%Y-%m-%d %H:%M:%S").replace(hour=9)
    due = s.due_jobs(tomorrow_9)
    assert [j["id"] for j in due] == [daily["id"]]  # the interval job is 2 days away
    s.finish_job(daily["id"], tomorrow_9)
    assert s.get_job(daily["id"])["next_run"][11:16] == "08:00"  # next morning, not now
    s.paused = True
    assert s.due_jobs(datetime(2100, 1, 1)) == []
    assert future["enabled"]
    s.close()


def test_one_off_jobs_switch_off_and_past_times_are_refused(tmp_path):
    s = Scheduler(tmp_path)
    at = datetime.now().replace(second=0, microsecond=0)
    job = s.add_job("reminder", "Once", {"kind": "interval", "hours": 1})
    s.finish_job(job["id"])
    assert s.get_job(job["id"])["enabled"]
    with pytest.raises(ScheduleError, match="passed"):
        s.add_job("reminder", "Past", {"kind": "once", "date": "2020-01-01", "time": "09:00"})
    once = s.add_job(
        "reminder", "Soon", {"kind": "once", "date": "2099-01-01", "time": at.strftime("%H:%M")}
    )
    s.finish_job(once["id"], datetime(2099, 1, 1, 23, 59))
    assert not s.get_job(once["id"])["enabled"]
    s.close()


def test_briefing_job_is_created_once(tmp_path):
    s = Scheduler(tmp_path)
    a = s.ensure_briefing("08:00")
    b = s.ensure_briefing("08:00")
    assert a["id"] == b["id"] and a["when"] == "every day at 08:00"
    s.close()


def test_notifications_reach_listeners_and_a_broken_one_is_dropped(tmp_path):
    s = Scheduler(tmp_path)
    seen = []

    def broken(note):
        raise RuntimeError("tray closed")

    s.listeners += [seen.append, broken]
    s.notify("Hello", "body")
    s.notify("Again", "body")
    assert [n["title"] for n in seen] == ["Hello", "Again"]
    assert broken not in s.listeners and s.unread() == 2
    s.mark_all_read()
    assert s.unread() == 0
    s.close()


# ---------- organizer ----------


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


def make_files(folder: Path, names: list[str], old: bool = True) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        p = folder / n
        p.write_text(n, encoding="utf-8")
        if old:  # older than 5 minutes, so not "still downloading"
            os.utime(p, (time.time() - 3600, time.time() - 3600))


def test_organizer_plans_moves_and_undoes(home):
    dl = home / "Downloads"
    make_files(dl, ["photo.JPG", "cv.pdf", "setup.exe", "notes.xyz", "movie.part"])
    make_files(dl, ["fresh.pdf"], old=False)  # changed just now: skipped
    make_files(dl / "Documents", ["cv.pdf"])  # a file with the same name already there
    org = Organizer(home)
    plan = org.plan(str(dl))
    assert {m["file"]: m["to"] for m in plan["moves"]} == {
        "cv.pdf": "Documents", "notes.xyz": "Other", "photo.JPG": "Images",
        "setup.exe": "Installers",
    }  # fmt: skip
    assert (dl / "photo.JPG").exists()  # planning moves nothing
    out = org.apply(plan["id"])
    assert out["moved"] == 4
    assert (dl / "Documents" / "cv (2).pdf").exists()  # never overwritten
    assert (dl / "Documents" / "cv.pdf").read_text() == "cv.pdf"
    assert (dl / "movie.part").exists() and (dl / "fresh.pdf").exists()
    org.undo(plan["id"])
    assert sorted(p.name for p in dl.iterdir() if p.is_file()) == [
        "cv.pdf", "fresh.pdf", "movie.part", "notes.xyz", "photo.JPG", "setup.exe",
    ]  # fmt: skip
    assert not (dl / "Images").exists()  # created by the plan, empty again, removed
    assert (dl / "Documents" / "cv.pdf").exists()  # was there before: kept
    with pytest.raises(OrganizeError):
        org.apply(plan["id"])  # a plan runs once
    org.close()


def test_organizer_refuses_risky_folders(home, tmp_path):
    make_files(home / "AppData" / "Roaming", ["x.txt"])
    make_files(home / "code" / "proj" / "src", ["a.py"])
    (home / "code" / "proj" / ".git").mkdir()
    for bad in (home, home / "AppData" / "Roaming", home / "code" / "proj" / "src",
                home / "missing"):  # fmt: skip
        with pytest.raises(OrganizeError):
            check_folder(str(bad))
    assert category_of(Path("song.MP3")) == "Audio"


def test_health_warnings():
    h = {
        "disks": [{"drive": "C:\\", "free_gb": 8.0, "used_percent": 98}],
        "memory": {"percent": 50},
        "gpu": {"temperature_c": 90},
        "battery": {"percent": 10, "plugged_in": False},
        "uptime_hours": 10,
    }
    text = " | ".join(health_warnings(h))
    assert "C:\\ is almost full" in text and "GPU is hot" in text and "Battery low" in text


# ---------- briefing and jobs ----------


@pytest.fixture
def vision(store, tmp_path, monkeypatch):
    from core.orchestrator import Vision

    monkeypatch.setattr(briefing, "weather", lambda cities: [
        {"city": "Paris", "min_c": 4, "max_c": 7, "rain_percent": 40, "sky": "light drizzle"}
    ])  # fmt: skip
    monkeypatch.setattr(briefing, "pc_health", lambda: {
        "cpu_percent": 10, "memory": {"used_gb": 8, "total_gb": 16, "percent": 50},
        "disks": [{"drive": "C:\\", "free_gb": 9.0, "total_gb": 500, "used_percent": 98}],
        "gpu": None, "battery": None, "uptime_hours": 5,
        "warnings": ["Disk C:\\ is almost full: 9.0 GB free"],
    })  # fmt: skip
    v = Vision(store, router=FakeRouter([]))
    yield v
    v.library.close()


def test_briefing_has_every_section(vision):
    r = asyncio.run(briefing.build_briefing(vision))
    for title in ("## Weather", "## News on your topics", "## PC health", "## Coding", "## Today"):
        assert title in r.answer
    assert "Paris: light drizzle, 4 to 7 °C" in r.answer
    assert "No topics followed yet" in r.answer
    assert "almost full" in briefing.headline(r)  # warnings make the notification


def test_briefing_lists_what_is_left_today(vision):
    job = vision.scheduler.add_job("reminder", "Call the bank", {"kind": "interval", "hours": 1})
    at = datetime.strptime(job["next_run"], "%Y-%m-%d %H:%M:%S")
    # the same day as the job: listed (an explicit "now" keeps this right near midnight)
    assert "Call the bank" in briefing.schedule_section(vision, at.replace(hour=0, minute=0))
    day_before = at - timedelta(days=1)  # not due before the end of that day: not listed
    assert "Nothing scheduled" in briefing.schedule_section(vision, day_before)


def test_digest_lines_drop_citations():
    answer = "Intro\n- Qt 6.12 is out [1]\n- New tools [2][3]\n- Third\n- Fourth"
    assert briefing.digest_lines(answer) == ["Qt 6.12 is out", "New tools", "Third"]


def test_jobs_notify_and_failures_are_reported(vision):
    sched = vision.scheduler
    seen = []
    sched.listeners.append(seen.append)
    rem = sched.add_job("reminder", "Stretch", {"kind": "interval", "hours": 2}, "stand up")
    asyncio.run(briefing.run_job(vision, rem))
    assert seen[-1]["title"] == "⏰ Stretch" and seen[-1]["body"] == "stand up"

    vision.router.script = [say("Done: nothing new.")]  # a scheduled prompt asks Vision
    vision.auto_route = False
    vision.cfg["memory"]["reflection"] = False
    job = sched.add_job("prompt", "Check", {"kind": "interval", "hours": 2}, "check things")
    asyncio.run(briefing.run_job(vision, job))
    assert seen[-1]["body"] == "Done: nothing new." and seen[-1]["link"].startswith("chat:")

    vision.router.script = []  # the model is gone: the job fails but is reported
    asyncio.run(briefing.run_job(vision, job))
    assert seen[-1]["title"].startswith("⚠") and sched.get_job(job["id"])["last_run"]
    vision.cfg["memory"]["reflection"] = True


def test_organize_tool_moves_nothing_without_approval(vision, home):
    from core.agent import RunContext

    make_files(home / "Downloads", ["a.pdf"])

    class Deny:
        async def request(self, **kw):
            self.args = kw["args"]
            return False

    deny = Deny()
    tool = next(t for t in vision.operator_tools if t.name == "organize_folder")
    ctx = RunContext(router=vision.router, approvals=deny)
    out = asyncio.run(tool.func(folder=str(home / "Downloads"), ctx=ctx))
    assert "nothing was moved" in out and (home / "Downloads" / "a.pdf").exists()
    assert deny.args["moves"] == ["a.pdf → Documents/"]  # the user saw the whole plan
