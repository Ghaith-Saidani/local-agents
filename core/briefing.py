"""The daily briefing and the runner for scheduled jobs.

The briefing is assembled in code (fast and predictable) from:
    weather for your cities · new articles on the topics you follow · PC health ·
    coding tasks waiting for you · GitHub alerts held during quiet hours ·
    study cards due · what is scheduled today · last night's learning (core/nightly.py)
It is saved in the Library (kind "briefing") and announced with a notification.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .agent import Emit, _no_emit
from .config import weather_cities
from .db import TIME_FMT
from .logger import log_event
from .nightly import briefing_section as nightly_section
from .operator import health_text, pc_health, weather, weather_text
from .research import ResearchResult
from .study import briefing_lines

if TYPE_CHECKING:
    from .orchestrator import Vision

CITATION = re.compile(r"\s*\[\d+\]")


def _since(hours: float) -> str:
    return (datetime.now() - timedelta(hours=hours)).strftime(TIME_FMT)


def digest_lines(answer: str, n: int = 3) -> list[str]:
    """The first bullets of a news digest, without its [n] citations (they point to the
    digest's own source list, which is one click away in the News tab)."""
    bullets = [b for b in answer.splitlines() if b.lstrip().startswith(("-", "*", "•"))]
    return [CITATION.sub("", b.strip().lstrip("-*• ")) for b in bullets[:n]]


async def news_section(vision: Vision, emit: Emit) -> str:
    """Check topics not checked in the last hour, then list the last day's new digests."""
    lib = vision.library
    for w in lib.list_watches():
        if w["enabled"] and (not w["last_run"] or w["last_run"] < _since(1)):
            await emit({"type": "briefing", "step": f"news: {w['topic']}"})
            try:
                await vision.run_watch(w, emit)
            except Exception as e:  # one topic failing must not stop the briefing
                log_event("briefing_watch_error", topic=w["topic"], error=str(e))
    topics = {w["id"]: w["topic"] for w in lib.list_watches()}
    if not topics:
        return "No topics followed yet (add some in the News tab)."
    recent = [d for d in lib.recent("digest", 20) if d["created_at"] >= _since(24)]
    if not recent:
        return "Nothing new on: " + ", ".join(topics.values()) + "."
    parts = []
    for d in recent:
        item = lib.get(d["id"])
        lines = "\n".join(f"- {b}" for b in digest_lines(item["answer"]))
        parts.append(f"**{topics.get(d['watch_id'], d['title'])}**\n{lines}")
    return "\n\n".join(parts)


def coding_section(vision: Vision) -> str:
    waiting = [t for t in vision.coder.tasks.recent() if t["status"] in ("ready", "untested")]
    if not waiting:
        return "No coding task waiting for you."
    state = {"ready": "tests pass", "untested": "not tested"}
    return "\n".join(
        f"- {t['summary'] or t['task'][:80]} ({state[t['status']]}, branch {t['branch']}): "
        "review it in the Code tab"
        for t in waiting
    )


def schedule_section(vision: Vision, now: datetime | None = None) -> str:
    end = (now or datetime.now()).replace(hour=23, minute=59, second=59).strftime(TIME_FMT)
    today = [
        j
        for j in vision.scheduler.list_jobs()
        if j["enabled"] and j["kind"] != "briefing" and j["next_run"] and j["next_run"] <= end
    ]
    if not today:
        return "Nothing scheduled for the rest of today."
    return "\n".join(f"- {j['next_run'][11:16]} · {j['title']}" for j in today)


async def build_briefing(vision: Vision, emit: Emit = _no_emit) -> ResearchResult:
    start = time.perf_counter()
    cities = weather_cities()
    await emit({"type": "briefing", "step": "weather and PC health"})
    forecast, health = await asyncio.gather(
        asyncio.to_thread(weather, cities), asyncio.to_thread(pc_health)
    )
    news = await news_section(vision, emit)
    sections = [
        ("Weather", weather_text(forecast) if cities else "No city set (WEATHER_CITIES in .env)."),
        ("News on your topics", news),
        ("PC health", health_text(health)),
        ("Coding", coding_section(vision)),
        ("GitHub", vision.watcher.briefing_section()),
        ("Study", briefing_lines(vision.study)),
        ("Last night", nightly_section(vision.nights)),
        ("Today", schedule_section(vision)),
    ]
    sections = [(title, text) for title, text in sections if text]  # no study topic: no section
    day = datetime.now().strftime("%A %d %B")
    body = "\n\n".join(f"## {title}\n{text}" for title, text in sections)
    return ResearchResult(
        kind="briefing",
        question="Daily briefing",
        title=f"Briefing · {day}",
        answer=body,
        seconds=round(time.perf_counter() - start, 1),
    )


def headline(r: ResearchResult) -> str:
    """Short notification text: the weather lines and any PC warnings."""
    keep = [
        line.lstrip("- ")
        for line in r.answer.splitlines()
        if line.startswith("- ") and ("°C" in line or "⚠" in line)
    ]
    return "\n".join(keep[:4]) or "Your briefing is ready."


# ---------- scheduled jobs ----------


def _reliability_job(sched, kind: str) -> None:
    """Phase 8 jobs: nightly backup + log cleanup, or the quick health checks."""
    from contextlib import closing

    from .reliability import ReliabilityStore, nightly, run_health

    with closing(ReliabilityStore(sched.base_dir)) as store:
        if kind == "backup":
            nightly(store)
        else:
            run_health(sched, store)


async def run_job(vision: Vision, job: dict, emit: Emit = _no_emit) -> None:
    """Run one due job and plan its next run (always, even if it failed; a postponed
    weekly job has already moved its next run)."""
    sched = vision.scheduler
    postponed = False
    try:
        if job["kind"] == "nightly":  # learning night (core/nightly.py)
            from .nightly import run_night_job

            await run_night_job(vision, job)
        elif job["kind"] in ("eval", "recap"):  # weekly (core/recap.py)
            from .recap import run_weekly_job

            postponed = not await run_weekly_job(vision, job)
        elif job["kind"] == "briefing":
            result = await build_briefing(vision, emit)
            rid = await asyncio.to_thread(vision.library.save, result)
            sched.notify(result.title, headline(result), link=f"library:{rid}")
        elif job["kind"] == "reminder":
            sched.notify("⏰ " + job["title"], job["payload"] or job["title"])
        elif job["kind"] in ("backup", "health"):
            await asyncio.to_thread(_reliability_job, sched, job["kind"])
        elif job["kind"] == "prompt":
            conv = vision.store.create_conversation(f"⏱ {job['title']}")
            out = await vision.handle(conv["id"], job["payload"], emit)
            sched.notify("⏱ " + job["title"], out["answer"][:500], link=f"chat:{conv['id']}")
        log_event("job_run", id=job["id"], job_kind=job["kind"], title=job["title"])
    except Exception as e:
        log_event("job_error", id=job["id"], error=repr(e))
        sched.notify("⚠ " + job["title"], f"This scheduled task failed: {e}")
    finally:
        if not postponed:
            await asyncio.to_thread(sched.finish_job, job["id"])
