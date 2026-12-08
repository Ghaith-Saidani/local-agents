"""Chat tools for the Operator and the Scheduler.

- schedule_task: the user's own words ("remind me every Monday at 9 to ...") are turned
  into a schedule by a small JSON model call, then checked in code before saving.
- organize_folder: plans, shows the full plan in an approval request, and only moves
  files once the user approves (every move can be undone).
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .agent import RunContext
from .briefing import build_briefing
from .logger import log_event
from .operator import OrganizeError, health_text, pc_health
from .scheduler import WEEKDAYS, ScheduleError
from .tools import Tool, make_tool

if TYPE_CHECKING:
    from .orchestrator import Vision

# Flat fields: the small model filled nested objects badly (date inside "time", missing
# fields) and copied examples from the prompt, so the prompt has no example values.
SCHEDULE_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["reminder", "prompt"]},
        "title": {"type": "string"},
        "message": {"type": "string"},
        "repeat": {"type": "string", "enum": ["once", "daily", "weekly", "interval"]},
        "date": {"type": "string"},
        "time": {"type": "string"},
        "weekday": {"type": "string", "enum": ["", *WEEKDAYS]},
        "hours": {"type": "number"},
    },
    "required": ["kind", "title", "message", "repeat", "date", "time", "weekday", "hours"],
}

SCHEDULE_PROMPT = """Turn the user's request below into a scheduled task.
Now: {now}, {weekday}. Tomorrow: {tomorrow}.

Fields:
- kind: "reminder" if the user only wants to be reminded of something; "prompt" if Vision
  must do something at that time (check, search, summarize...) and report back.
- title: 2 to 6 words taken from the request.
- message: what to remind, or the instruction for Vision to carry out. From the request.
- repeat: "once", "daily", "weekly" or "interval".
- date: YYYY-MM-DD for "once", else "".
- time: HH:MM (24 h) for once, daily and weekly; 09:00 if the request gives none; else "".
- weekday: the day name in English for "weekly", else "".
- hours: the number of hours for "interval", else 0.

Request: {request}"""

RELATIVE = re.compile(
    r"\b(?:in|dans)\s+(\d+)\s*(minutes?|mins?|min|hours?|heures?|h)\b", re.IGNORECASE
)


def relative_time(request: str, now: datetime) -> dict | None:
    """'in 20 minutes' / 'dans 2 heures' -> an exact one-off time, computed in code."""
    m = RELATIVE.search(request)
    if not m:
        return None
    n = int(m.group(1))
    at = now + (timedelta(hours=n) if m.group(2).lower().startswith("h") else timedelta(minutes=n))
    if at.second or at.microsecond:  # schedules are per minute: round UP, never into the past
        at = at.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return {"kind": "once", "date": at.strftime("%Y-%m-%d"), "time": at.strftime("%H:%M")}


def to_schedule(spec: dict) -> dict:
    """Flat model fields -> a schedule (checked again by scheduler.validate)."""
    repeat, time_ = spec.get("repeat"), str(spec.get("time") or "09:00").strip()
    if " " in time_:  # "2026-12-01 14:00" given as the time
        spec["date"], time_ = time_.split(" ", 1)
    if repeat == "interval":
        return {"kind": "interval", "hours": spec.get("hours") or 0}
    if repeat == "weekly":
        return {"kind": "weekly", "weekday": spec.get("weekday") or "", "time": time_}
    if repeat == "daily":
        return {"kind": "daily", "time": time_}
    return {"kind": "once", "date": spec.get("date") or "", "time": time_}


async def parse_schedule(vision: Vision, request: str) -> dict:
    """{"kind", "title", "message", "schedule"} from the user's words."""
    now = datetime.now()
    res = await vision.router.chat(
        [
            {
                "role": "user",
                "content": SCHEDULE_PROMPT.format(
                    now=now.strftime("%Y-%m-%d %H:%M"),
                    weekday=WEEKDAYS[now.weekday()].capitalize(),
                    tomorrow=(now + timedelta(days=1)).strftime("%Y-%m-%d"),
                    request=request[:1000],
                ),
            }
        ],
        profile="fast",
        json_schema=SCHEDULE_SCHEMA,
        temperature=0,
        max_tokens=250,
    )
    spec = res.json()
    # "in N minutes" counts from now, AFTER the model call (it can take ~20 s)
    schedule = relative_time(request, datetime.now()) or to_schedule(spec)
    return {
        "kind": spec.get("kind") if spec.get("kind") in ("reminder", "prompt") else "reminder",
        "title": (spec.get("title") or request[:60]).strip(),
        "message": (spec.get("message") or request).strip(),
        "schedule": schedule,
    }


def make_operator_tools(vision: Vision) -> list[Tool]:
    sched, organizer = vision.scheduler, vision.organizer

    async def schedule_task(request: str) -> str:
        """Schedule a reminder or a recurring task from the user's own words, e.g.
        "remind me tomorrow at 9 to call the bank" or "every Monday at 8 check AI news"."""
        try:
            spec = await parse_schedule(vision, request)
            job = sched.add_job(spec["kind"], spec["title"], spec["schedule"], spec["message"])
        except (ScheduleError, ValueError, KeyError) as e:
            log_event("schedule_parse_error", request=request, error=str(e))
            return f"Could not schedule that: {e}. Ask the user for a clearer day and time."
        return (
            f"Scheduled '{job['title']}' ({job['kind']}) {job['when']}; next run "
            f"{job['next_run'][:16]}. Task id {job['id']}."
        )

    def list_scheduled_tasks() -> list:
        """List the user's scheduled tasks and reminders."""
        return [
            {"id": j["id"], "title": j["title"], "kind": j["kind"], "when": j["when"],
             "next": (j["next_run"] or "")[:16], "enabled": j["enabled"]}
            for j in sched.list_jobs()
        ]  # fmt: skip

    def cancel_scheduled_task(task_id: str) -> str:
        """Delete a scheduled task or reminder by its id (see list_scheduled_tasks)."""
        return "Deleted." if sched.delete_job(task_id) else f"No scheduled task {task_id}."

    def check_pc_health() -> str:
        """Current state of the PC: CPU, memory, disks, GPU, battery, warnings."""
        return health_text(pc_health())

    async def organize_folder(folder: str, ctx: RunContext) -> str:
        """Sort the loose files of one folder the user named into subfolders by type
        (Images, Documents, ...). Shows the plan and asks the user before moving anything."""
        try:
            plan = await asyncio.to_thread(organizer.plan, folder)
        except OrganizeError as e:
            return f"Cannot organize that folder: {e}"
        if not plan["moves"]:
            return f"Nothing to organize in {plan['folder']}."
        ok = ctx.approvals is not None and await ctx.approvals.request(
            tool="organize_folder",
            args={
                "folder": plan["folder"],
                "files": len(plan["moves"]),
                "into": plan["summary"],
                "moves": [f"{m['file']} → {m['to']}/" for m in plan["moves"][:40]],
                "note": "nothing is deleted or overwritten; can be undone",
            },
            tier=2,
            agent="operator",
            conversation_id=ctx.conversation_id,
            emit=ctx.emit,
        )
        if not ok:
            await asyncio.to_thread(organizer.set_status, plan["id"], "cancelled")
            return "The user did not approve; nothing was moved."
        out = await asyncio.to_thread(organizer.apply, plan["id"])
        return (
            f"Moved {out['moved']} files in {plan['folder']} ({plan['summary']}). "
            f"Skipped: {len(out['skipped'])}. Undo id: {plan['id']}."
        )

    def undo_organize(plan_id: str) -> str:
        """Put back the files moved by an organize_folder run (by its undo id)."""
        try:
            out = organizer.undo(plan_id)
        except OrganizeError as e:
            return f"Cannot undo: {e}"
        return f"Restored {out['restored']} files."

    async def daily_briefing(ctx: RunContext) -> str:
        """Build the daily briefing now (weather, news topics, PC health, coding, today)."""
        result = await build_briefing(vision, ctx.emit)
        rid = await asyncio.to_thread(vision.library.save, result)
        return f"{result.answer}\n\n(saved in the Library, id {rid})"

    def weekly_recap() -> str:
        """Read the latest weekly recap of Vision (activity, learning, eval score, reliability,
        suggestions). Use it when the user asks for their recap or "bilan"."""
        from .recap import latest_recap_text

        return latest_recap_text(vision)

    return [
        make_tool(schedule_task, tier=1),
        make_tool(list_scheduled_tasks, tier=0),
        make_tool(cancel_scheduled_task, tier=1),
        make_tool(check_pc_health, tier=0),
        make_tool(organize_folder, tier=0),  # asks for approval itself, with the full plan
        make_tool(undo_organize, tier=2),
        make_tool(daily_briefing, tier=0),
        make_tool(weekly_recap, tier=0),
    ]
