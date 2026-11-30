"""Vision Core API. Run with:  python vision.py serve

Chat replies stream as Server-Sent Events so the dashboard can show every
agent step (model used, tool calls, approvals, memories) as it happens.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Literal

import ollama
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core import memory as mem
from core.approvals import ApprovalManager
from core.config import PROJECT_ROOT, load_config
from core.logger import log_event
from core.memory import MemoryStore
from core.orchestrator import Vision
from core.router import Router

state: dict = {}
_background: set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = load_config()
    store = MemoryStore()
    store.expire_stale_approvals()
    router = Router(on_usage=store.record_usage)
    approvals = ApprovalManager(store, cfg["safety"]["approval_timeout_seconds"])
    state.update(
        store=store,
        router=router,
        approvals=approvals,
        vision=Vision(store, router, approvals),
        ollama=ollama.AsyncClient(host=cfg["ollama"]["host"], timeout=5),
    )
    yield
    store.close()


app = FastAPI(title="Vision", lifespan=lifespan)


def _store() -> MemoryStore:
    return state["store"]


def _spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


# ---------- models ----------
class ChatIn(BaseModel):
    message: str = Field(min_length=1)
    conversation_id: str | None = None
    allow_cloud: bool = False  # only used when creating a conversation


class ConversationPatch(BaseModel):
    title: str | None = None
    allow_cloud: bool | None = None


class FeedbackIn(BaseModel):
    message_id: str
    rating: Literal[-1, 1]
    correction: str | None = None


class MemoryIn(BaseModel):
    kind: Literal["profile", "episode", "lesson", "skill"] = "profile"
    content: str = Field(min_length=1)
    pinned: bool = False


class MemoryPatch(BaseModel):
    kind: Literal["profile", "episode", "lesson", "skill"] | None = None
    content: str | None = None
    pinned: bool | None = None


class Decision(BaseModel):
    approved: bool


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


@app.get("/api/usage")
async def usage():
    return {"models": _store().usage_summary(), "providers": state["router"].status()}


# ---------- conversations ----------
@app.get("/api/conversations")
async def list_conversations():
    return _store().list_conversations()


@app.get("/api/conversations/{cid}/messages")
async def get_messages(cid: str):
    if not _store().get_conversation(cid):
        raise HTTPException(404, "conversation not found")
    return _store().get_messages(cid)


@app.patch("/api/conversations/{cid}")
async def patch_conversation(cid: str, body: ConversationPatch):
    c = _store().update_conversation(cid, title=body.title, allow_cloud=body.allow_cloud)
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
        cid = store.create_conversation(body.message, allow_cloud=body.allow_cloud)["id"]

    queue: asyncio.Queue = asyncio.Queue()

    async def emit(event: dict) -> None:
        await queue.put(event)

    async def run() -> None:
        try:
            await state["vision"].handle(cid, body.message, emit)
        except Exception as e:
            log_event("chat_error", error=repr(e))
            await queue.put({"type": "error", "message": f"{type(e).__name__}: {e}"})
        finally:
            await queue.put({"type": "done"})

    _spawn(run())  # keeps running even if the browser disconnects

    async def stream():
        yield _sse({"type": "conversation", "id": cid})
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


@app.get("/api/memory-kinds")
async def memory_kinds():
    return list(mem.KINDS)


# ---------- approvals ----------
@app.get("/api/approvals")
async def list_approvals(status: str | None = None):
    return _store().list_approvals(status)


@app.post("/api/approvals/{aid}")
async def decide_approval(aid: str, body: Decision):
    if not state["approvals"].decide(aid, body.approved):
        raise HTTPException(409, "approval is not pending (already decided or expired)")
    return {"ok": True}


# ---------- dashboard ----------
_dist = PROJECT_ROOT / "web" / "dist"
if _dist.exists():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="dashboard")
