"""Vision Core API. Run with:  python vision.py serve

Chat replies and research stream as Server-Sent Events so the dashboard can show
every agent step (model used, tool calls, approvals, searches, pages read) live.
A background loop runs scheduled jobs (daily briefing, reminders, your tasks), checks
topic watches for news digests, and watches GitHub (core/watcher.py).
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import time
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Literal
from urllib.parse import urlsplit

import httpx
import ollama
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core import reliability as rel
from core.agent import _no_emit
from core.approvals import ApprovalManager
from core.briefing import build_briefing, run_job
from core.config import PROJECT_ROOT, load_config
from core.finetune import TrainingData, training_status
from core.guides import KINDS, MAX_DOWNLOAD, for_api, raw_url
from core.language import language_of
from core.library import Library
from core.logger import log_event
from core.mcp_server import MCPGate, build_server, server_token
from core.memory import Kind, MemoryStore
from core.model_choice import load_scores
from core.nightly import NIGHT_JOB
from core.operator import pc_health
from core.operator_tools import parse_schedule
from core.orchestrator import Vision
from core.phone import PhonePush, ntfy_topic, phone_url, tailscale_status
from core.projects import GitError, load_projects
from core.recap import EVAL_JOB, RECAP_JOB, publish_recap
from core.router import Router
from core.safety import SafetyError
from core.scheduler import ScheduleError
from core.skills import SkillError
from core.study import LEVELS, choices, grade_choice, parse_day
from core.voice import Speaker, Transcriber, speak_parts, speakable
from core.watcher import ACTIONS
from core.web import BlockedURL

state: dict = {}
_background: set[asyncio.Task] = set()  # keeps running tasks referenced until they finish
_running_watches: set[str] = set()  # ids of topic watches being checked now
_running_jobs: set[str] = set()  # ids of scheduled jobs running now


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = load_config()
    store = MemoryStore()
    store.expire_stale_approvals()
    router = Router(on_usage=store.record_usage, stats=store.model_stats, scores=load_scores)
    approvals = ApprovalManager(store, cfg["safety"]["approval_timeout_seconds"])
    library = Library()
    state["training"] = TrainingData()
    state.update(
        store=store,
        router=router,
        approvals=approvals,
        library=library,
        # the tray app passes its own Scheduler so it can show notifications
        vision=Vision(
            store,
            router,
            approvals,
            library=library,
            scheduler=getattr(app.state, "scheduler", None),
        ),
        ollama=ollama.AsyncClient(host=cfg["ollama"]["host"], timeout=5),
    )
    sched = state["vision"].scheduler
    sched.ensure_briefing(cfg["briefing"]["time"])
    # Phase 8: nightly backup (the first one at once), morning health check, start record
    rcfg = cfg["reliability"]
    sched.ensure_daily("backup", "Nightly backup", rcfg["backup_time"], run_now=True)
    sched.ensure_daily("health", "Morning health check", rcfg["health_time"])
    state["reliability"] = rel.ReliabilityStore(sched.base_dir)
    state["reliability"].mark_start(pid=os.getpid())
    for job in (EVAL_JOB, RECAP_JOB):  # Sunday 19:00 eval, 20:00 recap (core/recap.py)
        sched.ensure_job(*job)
    sched.ensure_job(*NIGHT_JOB)  # Phase 20: a learning night at 01:00 (core/nightly.py)
    # the weekly eval waits while you talk to the tray's voice assistant
    state["vision"].voice_state = lambda: (
        app.state.voice.status()["state"] if getattr(app.state, "voice", None) else "off"
    )
    state["vision"].study.fail_interrupted()  # cards being made when Vision stopped
    state["vision"].reviewer.reviews.expire_running()  # cut short by the last restart
    # phone pushes (ntfy) for notifications and approval requests, when a topic is set
    phone = PhonePush()
    state["vision"].scheduler.listeners.append(phone.notification)
    approvals.listeners.append(phone.approval)
    state["vision"].watcher.listeners.append(phone.github)
    # voice engines: shared with the tray's voice assistant when it runs, else loaded
    # on first use by the dashboard's microphone
    state.update(
        phone=phone,
        transcriber=getattr(app.state, "transcriber", None) or Transcriber(),
        speaker=getattr(app.state, "speaker", None) or Speaker(),
    )
    # MCP (Phase 7): outside apps use Vision's tools at /mcp (see core/mcp_server.py)
    mcp_server = build_server(state["vision"])
    state["mcp_app"] = mcp_server.streamable_http_app(streamable_http_path="/mcp")
    loop = asyncio.create_task(_scheduler_loop())
    _spawn(_startup_health(rcfg["startup_check_delay_seconds"]))
    _spawn(state["vision"].warm_up())  # the first message then needs no model load
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(mcp_server.session_manager.run())
        yield
        state.pop("mcp_app", None)
    loop.cancel()
    state["reliability"].record("stop", reason="quit")
    v = state["vision"]
    await v.connectors.close()
    # fmt: off
    for db in (state["reliability"], state["training"], library, store, v.coder.tasks, v.study,
               v.reviewer.reviews, v.scheduler, v.organizer, v.recaps, v.watcher, v.skills.store):
        db.close()
    # fmt: on


LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def allowed_host(host: str) -> bool:
    """This PC's own names and your Tailscale name only (`host` may carry a port)."""
    name = urlsplit(f"//{host}").hostname or ""
    return name in LOCAL_NAMES or name.endswith(".ts.net") or name == urlsplit(phone_url()).hostname


class LocalOnly:
    """ASGI middleware against other websites open in your browser (audit 2). A page could
    point its own domain at 127.0.0.1 (DNS rebinding) and then read your memories or press
    Approve: so the Host must be this PC or your Tailscale name. And a page from another
    site may not send changes (POST, PATCH, DELETE) here: its Origin must be allowed too.
    The phone's push buttons send no Origin, so they still work."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            host = headers.get(b"host", b"").decode("latin-1")
            origin = headers.get(b"origin", b"").decode("latin-1")
            foreign = (
                scope["method"] not in SAFE_METHODS
                and origin
                and not allowed_host(urlsplit(origin).netloc)
            )
            if not allowed_host(host) or foreign:
                log_event("api_refused", host=host[:100], origin=origin[:100], path=scope["path"])
                refused = JSONResponse({"error": "Vision answers only this PC."}, status_code=403)
                return await refused(scope, receive, send)
        return await self.app(scope, receive, send)


app = FastAPI(title="Vision", lifespan=lifespan)
app.add_middleware(MCPGate, get_mcp_app=lambda: state.get("mcp_app"))
app.add_middleware(LocalOnly)  # added last = runs first, for /mcp too


def _store() -> MemoryStore:
    return state["store"]


def _library() -> Library:
    return state["library"]


def _spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


# ---------- models ----------
class ChatIn(BaseModel):
    message: str = Field(min_length=1)
    conversation_id: str | None = None
    allow_cloud: bool = False  # only used when creating a conversation (older: = "cloud")
    model_mode: Literal["auto", "local", "cloud"] | None = None  # Phase 17; None: config default


class ScreenIn(BaseModel):
    """A question about text the tray read from the screen (the API never captures)."""

    question: str = Field(min_length=1, max_length=2000)
    text: str = Field(min_length=1, max_length=20_000)
    title: str = Field("", max_length=300)
    app: str = Field("", max_length=100)


class ConversationPatch(BaseModel):
    title: str | None = None
    allow_cloud: bool | None = None
    model_mode: Literal["auto", "local", "cloud"] | None = None


class FeedbackIn(BaseModel):
    message_id: str
    rating: Literal[-1, 1]
    correction: str | None = None


class MemoryIn(BaseModel):
    kind: Kind = "profile"
    content: str = Field(min_length=1)
    pinned: bool = False


class MemoryPatch(BaseModel):
    kind: Kind | None = None
    content: str | None = None
    pinned: bool | None = None


class Decision(BaseModel):
    approved: bool


class ResearchIn(BaseModel):
    question: str = Field(min_length=3)
    deep: bool = False
    allow_cloud: bool = False


class WatchIn(BaseModel):
    topic: str = Field(min_length=2)
    interval_hours: float | None = Field(default=None, ge=1, le=24 * 30)


class CodeIn(BaseModel):
    task: str = Field(min_length=5)
    project: str | None = None
    allow_cloud: bool = False


class CodeAskIn(BaseModel):
    question: str = Field(min_length=3)
    project: str | None = None
    allow_cloud: bool = False


class ReviewIn(BaseModel):
    number: int = Field(ge=1)
    repo: str = Field(default="", pattern=r"^$|^[\w.-]+/[\w.-]+$")  # "" = the project's repo


class ReviewComment(BaseModel):
    id: str
    comment: str


class ReviewPatch(BaseModel):
    summary: str | None = None
    comments: list[ReviewComment] | None = None


class JobIn(BaseModel):
    request: str = Field(min_length=5)  # e.g. "every Monday at 9 remind me to ..."


class JobPatch(BaseModel):
    enabled: bool


class PauseIn(BaseModel):
    paused: bool


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    language: Literal["fr", "en"] = "en"
    part: int = Field(0, ge=0)  # which sentence part (the X-Parts header says how many)


class SkillIn(BaseModel):
    request: str = Field(min_length=8)  # "make a tool that ..."
    allow_cloud: bool = False


class SkillRunIn(BaseModel):
    args: dict = {}


class GuideImportIn(BaseModel):
    text: str = Field("", max_length=100_000)  # a pasted SKILL.md
    url: str = Field("", max_length=500)  # or a GitHub link to one
    confirmed: bool = False  # the user said yes to downloading it


class GuideIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    use_for: str
    body: str = Field(min_length=1, max_length=4000)
    words: list[str] = []
    origin: str = ""


class GuideSwitch(BaseModel):
    enabled: bool


class RestoreIn(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class TrainingPatch(BaseModel):
    include: bool


class StudyTopicIn(BaseModel):
    topic: str = Field(min_length=2, max_length=120)
    level: Literal[LEVELS] = "intermediate"
    exam_date: str | None = None  # YYYY-MM-DD
    language: Literal["auto", "en", "fr"] = "auto"


class StudyTopicPatch(BaseModel):
    exam_date: str | None = None  # "" clears it


class StudyAnswerIn(BaseModel):
    choice: str = Field(min_length=1)


class StudyGradeIn(BaseModel):
    grade: Literal["yes", "almost", "no"]


class SuggestionIn(BaseModel):
    action: Literal["keep", "delete", "done", "dismiss"]


class WatchPatch(BaseModel):
    topic: str | None = None
    interval_hours: float | None = Field(default=None, ge=1, le=24 * 30)
    enabled: bool | None = None


# ---------- status ----------
@app.get("/api/health")
async def health():
    cfg = load_config()
    try:
        models = [m.model for m in (await state["ollama"].list()).models]
        ollama_ok = True
    except Exception:
        models, ollama_ok = [], False
    return {
        "ollama": ollama_ok,
        "local_models": models,
        "providers": state["router"].status(),
        "user": cfg["user"]["name"],
    }


@app.post("/api/warm")
async def warm():
    """The chat box got focus or you started speaking: load the model meanwhile."""
    _spawn(state["vision"].warm_up())
    return {"ok": True}


@app.get("/api/usage")
async def usage():
    router = state["router"]
    return {"models": _store().usage_summary(), "providers": router.status(),
            "ranking": router.ranking()}  # fmt: skip


# ---------- conversations ----------
@app.get("/api/conversations")
async def list_conversations():
    return _store().list_conversations()


@app.get("/api/conversations/{cid}/build")
async def build_status(cid: str):
    """A new project being built in this conversation: its steps so far (Phase 18)."""
    return await asyncio.to_thread(state["vision"].builder.status, cid)


@app.get("/api/conversations/{cid}/messages")
async def get_messages(cid: str):
    if not _store().get_conversation(cid):
        raise HTTPException(404, "conversation not found")
    return _store().get_messages(cid)


@app.patch("/api/conversations/{cid}")
async def patch_conversation(cid: str, body: ConversationPatch):
    c = _store().update_conversation(
        cid, title=body.title, allow_cloud=body.allow_cloud, model_mode=body.model_mode
    )
    if not c:
        raise HTTPException(404, "conversation not found")
    return c


@app.delete("/api/conversations/{cid}")
async def delete_conversation(cid: str):
    _store().delete_conversation(cid)
    return {"ok": True}


# ---------- chat (streaming) ----------
def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


@app.post("/api/chat")
async def chat(body: ChatIn):
    store = _store()
    if body.conversation_id:
        if not store.get_conversation(body.conversation_id):
            raise HTTPException(404, "conversation not found")
        cid = body.conversation_id
    else:
        cid = store.create_conversation(
            body.message, allow_cloud=body.allow_cloud, model_mode=body.model_mode
        )["id"]

    return _stream_run(
        lambda emit: state["vision"].handle(cid, body.message, emit),
        first={"type": "conversation", "id": cid},
    )


def screen_conversation(store: MemoryStore) -> str:
    """Today's "Screen" conversation: local only (cloud models are never offered)."""
    title = f"Screen · {time.strftime('%Y-%m-%d')}"
    found = next((c for c in store.list_conversations() if c["title"] == title), None)
    return (found or store.create_conversation(title, model_mode="local"))["id"]


@app.post("/api/screen")
async def screen_ask(body: ScreenIn):
    """Answer a question about screen text (core/screen.py), locally, in the Screen
    conversation. The picture itself never reaches this server."""
    cid = screen_conversation(_store())
    screen = {"text": body.text, "title": body.title, "app": body.app}
    return _stream_run(
        lambda emit: state["vision"].handle(cid, body.question, emit, screen=screen),
        first={"type": "conversation", "id": cid},
    )


def _stream_run(start, first: dict | None = None) -> StreamingResponse:
    """Run `start(emit)` in the background and stream its events as SSE.
    The run continues even if the browser disconnects."""
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(event: dict) -> None:
        await queue.put(event)

    async def run() -> None:
        try:
            await start(emit)
        except Exception as e:
            log_event("run_error", error=repr(e))
            await queue.put({"type": "error", "message": f"{type(e).__name__}: {e}"})
        finally:
            await queue.put({"type": "done"})

    _spawn(run())

    async def stream():
        if first:
            yield _sse(first)
        while True:
            event = await queue.get()
            yield _sse(event)
            if event["type"] == "done":
                break

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------- feedback ----------
@app.post("/api/feedback")
async def feedback(body: FeedbackIn):
    msg = _store().get_message(body.message_id)
    if not msg or msg["role"] != "assistant":
        raise HTTPException(404, "assistant message not found")
    lesson = await state["vision"].learn_from_feedback(
        body.message_id, body.rating, body.correction
    )
    return {"ok": True, "lesson": lesson}


# ---------- memories ----------
@app.get("/api/memories")
async def list_memories(kind: str | None = None, q: str | None = None):
    if q:
        kinds = (kind,) if kind else None
        return await asyncio.to_thread(_store().search_memories, q, 20, kinds)
    return _store().list_memories(kind)


@app.post("/api/memories")
async def add_memory(body: MemoryIn):
    m = await asyncio.to_thread(_store().add_memory, body.kind, body.content, "user", body.pinned)
    if m is None:
        raise HTTPException(409, "a very similar memory already exists")
    return m


@app.patch("/api/memories/{mid}")
async def patch_memory(mid: str, body: MemoryPatch):
    m = await asyncio.to_thread(
        _store().update_memory, mid, content=body.content, kind=body.kind, pinned=body.pinned
    )
    if not m:
        raise HTTPException(404, "memory not found")
    return m


@app.delete("/api/memories/{mid}")
async def delete_memory(mid: str):
    if not _store().delete_memory(mid):
        raise HTTPException(404, "memory not found")
    return {"ok": True}


# ---------- approvals ----------
@app.get("/api/approvals")
async def list_approvals(status: str | None = None):
    return _store().list_approvals(status)


@app.post("/api/approvals/{aid}")
async def decide_approval(aid: str, body: Decision):
    if not state["approvals"].decide(aid, body.approved):
        raise HTTPException(409, "approval is not pending (already decided or expired)")
    return {"ok": True}


# ---------- research library ----------
@app.post("/api/research")
async def research(body: ResearchIn):
    async def start(emit):
        rid, result = await state["vision"].run_research(
            body.question, body.deep, emit, allow_cloud=body.allow_cloud
        )
        await emit(result.saved_event(rid))

    return _stream_run(start)


@app.get("/api/library")
async def library_list(q: str | None = None, kind: str | None = None):
    lib = _library()
    if q:
        return await asyncio.to_thread(lib.search, q, 30)
    return lib.recent(kind)


@app.get("/api/library/{rid}")
async def library_get(rid: str):
    item = _library().get(rid)
    if not item:
        raise HTTPException(404, "research not found")
    _library().mark_read(rid)
    return item


@app.delete("/api/library/{rid}")
async def library_delete(rid: str):
    if not _library().delete(rid):
        raise HTTPException(404, "research not found")
    return {"ok": True}


# ---------- coder ----------
_code_lock = asyncio.Lock()  # one coding task at a time (one GPU, one model)


def _coder():
    return state["vision"].coder


async def _coder_call(func, *args):
    """Run a blocking coder action; turn its errors into clean HTTP errors."""
    try:
        return await asyncio.to_thread(func, *args)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except (GitError, SafetyError) as e:
        raise HTTPException(409, str(e)) from e


@app.get("/api/projects")
async def projects():
    docker = await asyncio.to_thread(_coder().sandbox.docker_ok)
    return {
        "docker": docker,
        "projects": [
            {"name": p.name, "path": str(p.path), "tests": p.test_command, "base": p.base_branch}
            for p in load_projects().values()
        ],
    }


@app.post("/api/code")
async def code_task(body: CodeIn):
    async def start(emit):
        if _code_lock.locked():
            await emit({"type": "code_step", "step": "queue", "detail": "waiting for a task"})
        async with _code_lock:
            await state["vision"].run_code(body.task, body.project, emit, body.allow_cloud)

    return _stream_run(start)


@app.post("/api/code/ask")
async def code_ask(body: CodeAskIn):
    async def start(emit):
        answer = await _coder().ask(body.question, body.project, emit, body.allow_cloud)
        await emit({"type": "code_answer", "content": answer})

    return _stream_run(start)


@app.get("/api/code/tasks")
async def code_tasks():
    return _coder().tasks.recent()


@app.get("/api/code/tasks/{tid}")
async def code_task_detail(tid: str):
    task = _coder().tasks.get(tid)
    if not task:
        raise HTTPException(404, "task not found")
    diff = (
        "" if task["status"] in ("discarded", "merged") else await _coder_call(_coder().diff, tid)
    )
    local = False  # no remote (a project Vision built): "Merge into main" instead of a push
    if task["status"] in ("ready", "untested"):
        local = not await _coder_call(lambda: _coder().tasks.workspace(task).has_remote())
    return {**task, "diff": diff, "local": local}


# Clicking Push / Open PR in the dashboard IS the user's approval for that action.
@app.post("/api/code/tasks/{tid}/push")
async def code_push(tid: str):
    return {"message": await _coder_call(_coder().push, tid)}


@app.post("/api/code/tasks/{tid}/pr")
async def code_pr(tid: str):
    return {"url": await _coder_call(_coder().open_pr, tid)}


@app.post("/api/code/tasks/{tid}/merge")
async def code_merge(tid: str):
    """Clicking Merge into main IS the user's approval (projects with no remote only)."""
    return {"message": await _coder_call(_coder().merge, tid)}


@app.delete("/api/code/tasks/{tid}")
async def code_discard(tid: str):
    await _coder_call(_coder().discard, tid)
    return {"ok": True}


# ---------- PR reviews ----------
def _reviewer():
    return state["vision"].reviewer


@app.post("/api/reviews")
async def review_start(body: ReviewIn):
    async def start(emit):
        async with _code_lock:  # Docker checks and the model: one coding job at a time
            await _reviewer().review(body.repo, body.number, emit)

    return _stream_run(start)


@app.get("/api/reviews")
async def reviews_list():
    return _reviewer().reviews.recent()


@app.get("/api/reviews/{rid}")
async def review_get(rid: str):
    review = _reviewer().reviews.get(rid)
    if not review:
        raise HTTPException(404, "review not found")
    return review


@app.patch("/api/reviews/{rid}")
async def review_edit(rid: str, body: ReviewPatch):
    comments = None if body.comments is None else [c.model_dump() for c in body.comments]
    return await _coder_call(_reviewer().edit, rid, body.summary, comments)


# Unlike Push / Open PR on the Code page, Post is NOT the approval itself: it puts a tier-3
# card in Approvals showing exactly what will be posted (the design's choice for reviews).
@app.post("/api/reviews/{rid}/post")
async def review_post(rid: str):
    review = await _coder_call(_reviewer().claim, rid)
    _spawn(_reviewer().send(review, state["approvals"]))
    return {"ok": True, "status": "posting"}


@app.delete("/api/reviews/{rid}")
async def review_discard(rid: str):
    await _coder_call(_reviewer().discard, rid)
    return {"ok": True}


# ---------- self-improvement: skills and training data ----------
def _skills():
    return state["vision"].skills


@app.get("/api/skills")
async def skills_list():
    docker = await asyncio.to_thread(_skills().runner.sandbox.docker_ok)
    return {"docker": docker, "skills": _skills().store.list()}


@app.post("/api/skills")
async def skills_create(body: SkillIn):
    """Write and test a new skill (one at a time, like coding tasks: one GPU)."""

    async def start(emit):
        async with _code_lock:
            approve = state["vision"].approver(emit, agent="skills")
            skill = await _skills().create(body.request, approve, emit, body.allow_cloud)
            await emit({"type": "skill_done", "skill": skill})

    return _stream_run(start)


@app.post("/api/skills/{name}/review")
async def skills_review(name: str):
    """Ask for approval again (after it expired or was denied)."""
    if not _skills().store.get(name):
        raise HTTPException(404, "skill not found")

    async def start(emit):
        approve = state["vision"].approver(emit, agent="skills")
        await emit({"type": "skill_done", "skill": await _skills().ask_approval(name, approve)})

    return _stream_run(start)


@app.post("/api/skills/{name}/run")
async def skills_run(name: str, body: SkillRunIn):
    try:
        return {"result": await _skills().run(name, body.args)}
    except SkillError as e:
        raise HTTPException(409, str(e)) from e


@app.delete("/api/skills/{name}")
async def skills_delete(name: str):
    if not await asyncio.to_thread(_skills().delete, name):
        raise HTTPException(404, "skill not found")
    return {"ok": True}


# ---------- written guides (Phase 19) ----------
def _guides():
    return state["vision"].guides


@app.get("/api/guides")
async def guides_list():
    return {"guides": [for_api(g) for g in await asyncio.to_thread(_guides().all)],
            "kinds": KINDS}  # fmt: skip


@app.post("/api/guides/import")
async def guides_import(body: GuideImportIn):
    """A public SKILL.md, shortened and cleaned for the small model, NOT saved. A link is
    downloaded only once the user said yes (`confirmed`); until then the answer says what
    would be downloaded."""
    text, origin = body.text, "pasted"
    try:
        if body.url.strip():
            raw = raw_url(body.url)
            if not body.confirmed:
                return {"download": raw, "max_kb": MAX_DOWNLOAD // 1000}
            text, origin = await asyncio.to_thread(_guides().download, raw), raw
        if len(text.strip()) < 20:
            raise ValueError("paste a SKILL.md or a GitHub link to one")
        return {"draft": await _guides().draft(text, origin)}
    except (ValueError, httpx.HTTPError, BlockedURL) as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/guides")
async def guides_save(body: GuideIn):
    """Save an imported guide: clicking Save on the Learn page is the user's approval."""
    try:
        return for_api(await asyncio.to_thread(_guides().save_import, body.model_dump()))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.patch("/api/guides/{name}")
async def guides_switch(name: str, body: GuideSwitch):
    if not await asyncio.to_thread(_guides().set_enabled, name, body.enabled):
        raise HTTPException(404, "guide not found")
    return {"ok": True}


@app.post("/api/guides/{name}/review")
async def guides_review(name: str):
    """Ask again for a learned guide (its card expired): a new approval card."""
    if not any(g.name == name and g.source == "learned" for g in _guides().all()):
        raise HTTPException(404, "learned guide not found")
    _spawn(_guides().ask_approval(name))
    return {"ok": True}


@app.delete("/api/guides/{name}")
async def guides_delete(name: str):
    if not await asyncio.to_thread(_guides().delete, name):
        raise HTTPException(404, "guide not found (built-in guides can only be switched off)")
    return {"ok": True}


def _training() -> TrainingData:
    return state["training"]


@app.get("/api/training")
async def training():
    """Your rated answers (to tick), and where the fine-tune stands."""
    await asyncio.to_thread(_training().sync, _store())
    return {
        "items": _training().items(),
        **await asyncio.to_thread(training_status),
    }


@app.patch("/api/training/items/{mid}")
async def training_item(mid: str, body: TrainingPatch):
    if not _training().set_include(mid, body.include):
        raise HTTPException(404, "item not found")
    return {"ok": True}


# ---------- today: briefing, notifications, scheduled jobs, PC ----------
def _scheduler():
    return state["vision"].scheduler


@app.get("/api/today")
async def today():
    sched = _scheduler()
    briefings = _library().recent("briefing", 1)
    return {
        "briefing": _library().get(briefings[0]["id"]) if briefings else None,
        "notifications": sched.notifications(),
        "unread": sched.unread(),
        "jobs": sched.list_jobs(),
        "paused": sched.paused,
    }


@app.post("/api/notifications/read")
async def notifications_read():
    _scheduler().mark_all_read()
    return {"ok": True}


@app.post("/api/briefing")
async def briefing_now():
    async def start(emit):
        result = await build_briefing(state["vision"], emit)
        rid = await asyncio.to_thread(_library().save, result)
        await emit(result.saved_event(rid))

    return _stream_run(start)


# ---------- weekly recap (core/recap.py) ----------
@app.post("/api/recap")
async def recap_now():
    rid, data = await publish_recap(state["vision"])
    return {"id": rid, "push": data["push"]}


@app.get("/api/recap/{rid}")
async def recap(rid: str):
    data = state["vision"].recaps.get_recap(rid)
    if data is None:
        raise HTTPException(404, "recap not found")
    return data


# ---------- learning nights (core/nightly.py) ----------
_night: dict = {"running": False}


@app.get("/api/nightly")
async def nightly():
    """The "Last night" card, the practice trend chart and the checks you were asked about."""
    from core import nightly as n

    store = state["vision"].nights
    points, last, quiz = n.trend(store), n.card(store), n.quiz_trend(store)
    return {"last": last, "trend": points, "chart": n.trend_svg(points),
            "quiz_trend": quiz, "quiz_chart": n.quiz_trend_svg(quiz),
            "in_use": n.in_use(store, last["id"] if last else ""),
            "checks": list(store.checks().values()), "running": _night["running"]}  # fmt: skip


@app.post("/api/nightly/run")
async def nightly_run():
    """Run a learning night now (it still pauses while you use Vision; at most 3 hours)."""
    from datetime import datetime, timedelta

    from core.nightly import run_night

    if _night["running"]:
        raise HTTPException(409, "a learning night is already running")

    async def run() -> None:
        _night["running"] = True
        try:
            await run_night(state["vision"], datetime.now() + timedelta(hours=3))
        finally:
            _night["running"] = False

    _spawn(_one_at_a_time(run()))
    return {"ok": True}


@app.post("/api/nightly/fixes/{fid}/undo")
async def nightly_undo(fid: str):
    from core.nightly import undo

    try:
        return await asyncio.to_thread(undo, state["vision"], fid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


DECIDED = {"keep": "kept", "delete": "deleted", "done": "done", "dismiss": "dismissed"}


@app.post("/api/recap/suggestions/{key}")
async def recap_suggestion(key: str, body: SuggestionIn):
    """Your answer to a suggestion button. Only "delete" changes anything besides the
    suggestion itself (an unused lesson); a skill goes through the normal skill approval."""
    recaps = state["vision"].recaps
    s = recaps.suggestion(key)
    if s is None:
        raise HTTPException(404, "suggestion not found")
    if body.action == "delete":
        if s["kind"] != "lesson":
            raise HTTPException(400, "only a lesson can be deleted")
        _store().delete_memory(s["data"]["memory_id"])
    recaps.decide(key, DECIDED[body.action])
    return {"ok": True}


@app.get("/api/pc")
async def pc():
    return await asyncio.to_thread(pc_health)


@app.post("/api/jobs")
async def add_job(body: JobIn):
    """A job from your own words; the model turns them into a schedule, checked in code."""
    try:
        spec = await parse_schedule(state["vision"], body.request)
        return _scheduler().add_job(spec["kind"], spec["title"], spec["schedule"], spec["message"])
    except (ScheduleError, ValueError, KeyError) as e:
        raise HTTPException(422, f"Could not understand the schedule: {e}") from e


@app.patch("/api/jobs/{jid}")
async def patch_job(jid: str, body: JobPatch):
    try:
        job = _scheduler().set_enabled(jid, body.enabled)
    except ScheduleError as e:
        raise HTTPException(409, str(e)) from e
    if not job:
        raise HTTPException(404, "job not found")
    return job


@app.delete("/api/jobs/{jid}")
async def delete_job(jid: str):
    if not _scheduler().delete_job(jid):
        raise HTTPException(404, "job not found")
    return {"ok": True}


@app.post("/api/jobs/{jid}/run")
async def run_job_now(jid: str):
    job = _scheduler().get_job(jid)
    if not job:
        raise HTTPException(404, "job not found")
    if jid in _running_jobs:
        raise HTTPException(409, "this job is already running")
    _running_jobs.add(jid)  # claim it now so the scheduler can't start it twice
    _spawn(_run_job(job))
    return {"ok": True}


@app.post("/api/pause")
async def pause(body: PauseIn):
    _scheduler().paused = body.paused
    return {"paused": body.paused}


# ---------- voice (the dashboard microphone, on the PC or the phone) ----------
MAX_AUDIO_BYTES = 10_000_000  # ~10 minutes of compressed speech


@app.get("/api/voice")
async def voice_status():
    assistant = getattr(app.state, "voice", None)  # set by the tray app
    status = assistant.status() if assistant else {"state": "off"}
    return {**status, "models": state["transcriber"].path.exists()}


@app.post("/api/voice/transcribe")
async def voice_transcribe(request: Request):
    """Audio recorded in the browser (webm/ogg/wav) -> text. It is processed on this PC."""
    data = await request.body()
    if not data or len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(413 if data else 400, "send between 1 byte and 10 MB of audio")
    try:
        text, lang = await asyncio.to_thread(state["transcriber"].transcribe, data)
    except Exception as e:
        log_event("voice_transcribe_error", error=repr(e))
        raise HTTPException(422, f"could not read that audio: {e}") from e
    return {"text": text, "language": lang}


@app.post("/api/voice/speak")
async def voice_speak(body: SpeakIn):
    """The whole answer, spoken part by part: one call per sentence part (the X-Parts
    header says how many), so the dashboard plays one while it fetches the next."""
    parts = speak_parts(speakable(body.text, short=False))
    if not parts:
        raise HTTPException(400, "nothing to say")
    if body.part >= len(parts):
        raise HTTPException(404, f"the answer has {len(parts)} parts")
    # one voice for the whole answer, by its language (English: Alan, French: Jessica);
    # the caller's language only decides when the text is unclear
    voice = language_of(" ".join(parts), default=body.language)
    wav = await asyncio.to_thread(state["speaker"].wav, parts[body.part], voice)
    return Response(wav, media_type="audio/wav", headers={"X-Parts": str(len(parts))})


@app.get("/api/phone")
async def phone_status():
    ts = await asyncio.to_thread(tailscale_status)
    topic = ntfy_topic()
    server = load_config()["phone"]["ntfy_server"].rstrip("/")
    host = server.split("://", 1)[-1]
    return {
        "tailscale": ts,
        "dashboard_url": phone_url() or ts.get("url", ""),
        "ntfy": {
            "enabled": bool(topic),
            "topic": topic,  # the app's "Topic name" field wants only this part
            "server": server,
            "subscribe": f"{server}/{topic}" if topic else "",
            "app_link": f"ntfy://{host}/{topic}" if topic else "",  # opens the ntfy app
        },
    }


@app.post("/api/phone/test")
async def phone_test():
    phone: PhonePush = state["phone"]
    if not phone.enabled:
        raise HTTPException(409, "push is not set up (python vision.py phone setup)")
    await asyncio.to_thread(phone.test)
    return {"ok": True}


# ---------- topic watches (news) ----------
@app.get("/api/watches")
async def list_watches():
    return {
        "watches": _library().list_watches(),
        "unread": _library().unread_count(),
        "running": sorted(_running_watches),
    }


@app.post("/api/watches")
async def add_watch(body: WatchIn):
    hours = body.interval_hours or load_config()["news"]["default_interval_hours"]
    return _library().add_watch(body.topic, hours)


@app.patch("/api/watches/{wid}")
async def patch_watch(wid: str, body: WatchPatch):
    w = _library().update_watch(
        wid, topic=body.topic, interval_hours=body.interval_hours, enabled=body.enabled
    )
    if not w:
        raise HTTPException(404, "watch not found")
    return w


@app.delete("/api/watches/{wid}")
async def delete_watch(wid: str):
    if not _library().delete_watch(wid):
        raise HTTPException(404, "watch not found")
    return {"ok": True}


@app.post("/api/watches/{wid}/run")
async def run_watch_now(wid: str):
    w = _library().get_watch(wid)
    if not w:
        raise HTTPException(404, "watch not found")
    if wid in _running_watches:
        raise HTTPException(409, "this watch is already running")
    _running_watches.add(wid)  # claim it now so the scheduler can't start it twice
    _spawn(_run_watch(w))
    return {"ok": True}


async def _run_watch(watch: dict) -> None:
    _running_watches.add(watch["id"])
    try:
        await state["vision"].run_watch(watch)
    except Exception as e:
        log_event("watch_error", topic=watch["topic"], error=repr(e))
    finally:
        _running_watches.discard(watch["id"])


async def _run_job(job: dict) -> None:
    _running_jobs.add(job["id"])
    try:
        await run_job(state["vision"], job)
    finally:
        _running_jobs.discard(job["id"])


_long_lock = asyncio.Lock()  # long scheduled work (jobs, watches): one at a time


async def _one_at_a_time(work) -> None:
    async with _long_lock:
        await work


async def _scheduler_loop() -> None:
    """Every minute: due reminders at once, then the other due jobs and topic watches in
    the background, one at a time (the Sunday eval or the briefing take minutes: before
    audit 2 they held up reminders and GitHub checks). Nothing runs while paused."""
    every = load_config()["news"]["check_every_seconds"]
    while True:
        try:
            for job in await asyncio.to_thread(_scheduler().due_jobs):
                if job["id"] in _running_jobs:
                    continue
                _running_jobs.add(job["id"])  # claimed now: the next minute won't start it
                if job["kind"] == "reminder":
                    await _run_job(job)
                else:
                    _spawn(_one_at_a_time(_run_job(job)))
            if not _scheduler().paused:
                for w in await asyncio.to_thread(_library().due_watches):
                    if w["id"] not in _running_watches:
                        _running_watches.add(w["id"])
                        _spawn(_one_at_a_time(_run_watch(w)))
                if _watcher().due():
                    _auto_review(await asyncio.to_thread(_watcher().poll))
        except Exception as e:  # the scheduler must never die
            log_event("scheduler_error", error=repr(e))
        await asyncio.sleep(every)


# ---------- study (Phase 12) ----------
def _study():
    return state["vision"].study


def _exam_date(text: str | None) -> str | None:
    if text and not parse_day(text):
        raise HTTPException(422, "exam date must be YYYY-MM-DD")
    return text or None


def _card(cid: str) -> dict:
    card = _study().get_card(cid)
    if not card or card["status"] != "active":
        raise HTTPException(404, "card not found")
    return card


def _answer_side(card: dict) -> dict:
    """What the user sees after answering: the answer and where it comes from."""
    keys = ("id", "answer", "evidence", "source_title", "source_url", "box", "due")
    return {k: card[k] for k in keys}


@app.get("/api/study")
async def study_list():
    running = state["vision"].card_maker.running
    topics = [{**t, "running": t["id"] in running} for t in _study().list_topics()]
    return {"topics": topics, "due": sum(t["due"] for t in topics)}


@app.post("/api/study/topics")
async def study_add(body: StudyTopicIn):
    lang = language_of(body.topic) if body.language == "auto" else body.language
    topic = _study().add_topic(body.topic, body.level, _exam_date(body.exam_date), lang)
    return _stream_run(
        lambda emit: state["vision"].card_maker.build(topic["id"], emit),
        first={"type": "study_topic", "id": topic["id"]},
    )


@app.post("/api/study/topics/{tid}/build")
async def study_rebuild(tid: str):
    if not _study().get_topic(tid):
        raise HTTPException(404, "topic not found")
    if tid in state["vision"].card_maker.running:
        raise HTTPException(409, "cards are already being made for this topic")
    return _stream_run(lambda emit: state["vision"].card_maker.build(tid, emit))


@app.patch("/api/study/topics/{tid}")
async def study_patch(tid: str, body: StudyTopicPatch):
    if not _study().get_topic(tid):
        raise HTTPException(404, "topic not found")
    return _study().update_topic(tid, exam_date=_exam_date(body.exam_date))


@app.delete("/api/study/topics/{tid}")
async def study_delete(tid: str):
    if not _study().delete_topic(tid):
        raise HTTPException(404, "topic not found")
    return {"ok": True}


@app.get("/api/study/topics/{tid}/cards")
async def study_cards(tid: str):
    return _study().cards(tid)


@app.get("/api/study/review")
async def study_review(topic_id: str | None = None, practice: bool = False, limit: int = 20):
    """Cards to review now, without their answers (multiple choice: shuffled options)."""
    store = _study()
    cards = store.due_cards(topic_id, limit)
    if not cards and practice:
        cards = store.practice_cards(topic_id, limit)
    names = {t["id"]: t["name"] for t in store.list_topics()}
    return [
        {"id": c["id"], "topic": names.get(c["topic_id"], ""), "question": c["question"],
         "type": c["type"], "box": c["box"], "choices": choices(c) if c["type"] == "mcq" else []}
        for c in cards
    ]  # fmt: skip


@app.post("/api/study/cards/{cid}/answer")
async def study_answer(cid: str, body: StudyAnswerIn):
    """Multiple choice, graded here (right -> next box, wrong -> box 1)."""
    card = _card(cid)
    if card["type"] != "mcq":
        raise HTTPException(400, "open questions are self-graded")
    correct = grade_choice(card, body.choice)
    card = _study().grade(cid, "yes" if correct else "no")
    return {"correct": correct, **_answer_side(card)}


@app.post("/api/study/cards/{cid}/reveal")
async def study_reveal(cid: str):
    return _answer_side(_card(cid))


@app.post("/api/study/cards/{cid}/grade")
async def study_grade(cid: str, body: StudyGradeIn):
    _card(cid)
    return _answer_side(_study().grade(cid, body.grade))


@app.delete("/api/study/cards/{cid}")
async def study_bad_card(cid: str):
    """The "bad card" button: the card is never shown again."""
    _card(cid)
    _study().mark_bad(cid)
    return {"ok": True}


# ---------- reliability (Phase 8) ----------
_health_lock = asyncio.Lock()  # one health run at a time


async def _health_run() -> dict:
    async with _health_lock:
        return await asyncio.to_thread(rel.run_health, _scheduler(), state["reliability"])


async def _startup_health(delay: float) -> None:
    await asyncio.sleep(delay)  # Ollama and Docker may still be starting at logon
    try:
        await _health_run()
    except Exception as e:
        log_event("health_error", error=repr(e))


@app.get("/api/reliability")
async def reliability():
    """Watchdog, last health check, backups, and the last 7 days."""
    store: rel.ReliabilityStore = state["reliability"]
    return {
        "watchdog": await asyncio.to_thread(rel.task_installed),
        "health": store.last_health(),
        "backup_dir": str(rel.backup_root()),
        "disk": await asyncio.to_thread(rel.disk_layout),
        "backups": await asyncio.to_thread(rel.list_backups),
        "week": await asyncio.to_thread(store.summary, 7),
    }


@app.post("/api/reliability/check")
async def reliability_check():
    return await _health_run()


@app.post("/api/backups")
async def backup_now():
    try:
        return await asyncio.to_thread(rel.nightly, state["reliability"])
    except Exception as e:
        raise HTTPException(500, f"backup failed: {e}") from e


@app.post("/api/backups/restore")
async def restore_request(body: RestoreIn):
    """Restoring replaces Vision's memory: tier 3, it waits for your approval card. Once
    approved, a helper process stops Vision, restores (safety copy first), starts it."""
    backup = next((b for b in rel.list_backups() if b["date"] == body.date), None)
    if not backup:
        raise HTTPException(404, f"no backup for {body.date}")
    hours = load_config()["reliability"]["restore_wait_hours"]

    async def ask() -> None:
        approved = await state["approvals"].request(
            tool="restore_backup",
            args={"date": body.date, "backup": backup["path"], "replaces": "memory, skills, .env"},
            tier=3,
            agent="reliability",
            conversation_id=None,
            emit=_no_emit,
            wait=hours * 3600,
        )
        if approved:
            cmd = [str(rel.pythonw()), str(PROJECT_ROOT / "vision.py"), "restore", body.date]
            rel.spawn_detached([*cmd, "--approved"])

    _spawn(ask())
    return {"ok": True, "message": f"Waiting for your approval (up to {hours} h)."}


# ---------- GitHub watcher ----------
def _watcher():
    return state["vision"].watcher


@app.get("/api/github")
async def github_status():
    return {**_watcher().status(), "alerts": _watcher().recent()}


@app.post("/api/github/check")
async def github_check():
    new = await asyncio.to_thread(_watcher().poll)
    return {"new": len(new), **_watcher().status()}


# Pressing a button (dashboard, or the phone push through Tailscale) IS the user's request;
# what each button may do is checked in code (core/watcher.py, ACTIONS).
@app.post("/api/github/alerts/{aid}/{name}")
async def github_action(aid: str, name: str):
    try:
        alert = _watcher().claim(aid, name)
    except KeyError as e:
        raise HTTPException(404, "alert not found") from e
    except PermissionError as e:
        raise HTTPException(409, str(e)) from e
    action = ACTIONS[name]
    if action.coder:  # long: runs in the background, after any other coding task
        _spawn(_github_action(action, alert))
    else:
        await action.run(_watcher(), alert, state["vision"])
    return {"ok": True, "status": _watcher().get(aid)["status"]}


def _auto_review(new: list[dict]) -> None:
    """`reviewer.auto` (off by default): new PR alerts get a draft review by themselves
    (a draft only: posting still waits for your approval)."""
    if not load_config().get("reviewer", {}).get("auto"):
        return
    for alert in new:
        try:
            alert = _watcher().claim(alert["id"], "review")
        except (KeyError, PermissionError):
            continue  # not a PR, or already handled
        _spawn(_github_action(ACTIONS["review"], alert))


async def _github_action(action, alert: dict) -> None:
    try:
        async with _code_lock:
            await action.run(_watcher(), alert, state["vision"])
    except Exception as e:
        log_event("github_action_error", id=alert["id"], error=repr(e))


# ---------- MCP ----------
@app.get("/api/mcp")
async def mcp_status():
    """Vision as a server (for outside apps) and its connectors (outside servers)."""
    cfg = load_config()["server"]
    return {
        "server": {
            "url": f"http://{cfg['host']}:{cfg['port']}/mcp",
            "token_set": bool(server_token()),
        },
        "connectors": state["vision"].connectors.status(),
    }


@app.post("/api/mcp/{name}/connect")
async def mcp_connect(name: str):
    connectors = state["vision"].connectors.items
    if name not in connectors:
        raise HTTPException(404, "unknown connector")
    try:
        await connectors[name].connect()
    except Exception as e:
        raise HTTPException(502, str(e)) from e
    return connectors[name].status()


# ---------- dashboard ----------
mimetypes.add_type("application/manifest+json", ".webmanifest")  # phones need it to install
_dist = PROJECT_ROOT / "web" / "dist"


class Dashboard(StaticFiles):
    """The page itself must always be checked for a new version (a rebuilt dashboard was
    missed: the browser kept the old index.html). Scripts and styles have a content hash
    in their names, so they can stay cached."""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.media_type == "text/html":
            response.headers["Cache-Control"] = "no-cache"
        return response


if _dist.exists():
    app.mount("/", Dashboard(directory=_dist, html=True), name="dashboard")
