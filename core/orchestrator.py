"""Vision: the orchestrator ("brain").

For every message it:
1. loads the conversation history and the memories relevant to the message,
2. answers, delegating to specialist agents through tools when action is needed,
3. reflects on the exchange and saves anything worth remembering.

Privacy: when a conversation allows cloud models, personal memories (profile,
episodes) are NOT put in the prompt - only lessons and skills. Reflection and
feedback learning always run locally.
"""

from __future__ import annotations

import asyncio
import time

import tools as _builtin_tools  # noqa: F401  (registers built-in tools)

from . import memory as mem
from .agent import Agent, Emit, RunContext, _no_emit, delegate_tool
from .config import load_config
from .logger import log_event
from .router import NoModelAvailable, Router

PERSONA = """You are Vision, the personal AI assistant of {user}, running locally on their PC.
Today is {date}.

How you work:
- Reply in the language the user writes in (English or French). Be concise and concrete.
- For actions on files, delegate to a specialist with the ask_* tools, giving a complete task.
  Copy file names and folder paths EXACTLY as the user wrote them (e.g. "notes/todo.txt").
- When the user shares something lasting about themselves or their projects
  (preferences, skills, projects, people, decisions), call `remember` with one short
  English sentence in the third person. Don't save what is already listed below.
- Use `search_memory` when you need a fact about the user that is not listed below.
- Never invent facts about the user. If you don't know, say so.
- Memories below are written as "The user ..."; always talk to the user directly ("you").
- Follow the lessons below: they come from the user's corrections.
"""

WORKSPACE_AGENT = """You are Vision's workspace specialist. You manage files inside the
user's workspace folder with your tools. Do exactly the task you are given, then reply
with a short report of what you did (or why you could not)."""

REFLECT_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["profile", "episode"]},
                    "content": {"type": "string"},
                },
                "required": ["kind", "content"],
            },
        }
    },
    "required": ["facts"],
}

REFLECT_PROMPT = """You maintain the long-term memory of a personal assistant.
From the exchange below, extract at most 3 facts worth remembering in FUTURE conversations:
- "profile": a stable fact about the user (preference, skill, project, tool, person, goal).
- "episode": something notable that was done or decided, starting with the date {date}.
Do NOT extract: greetings, small talk, general knowledge, questions without lasting value,
anything the assistant said about itself, routine tasks the assistant just performed
(creating, editing or deleting files, answering a question) unless the user says they
matter, or anything already known (listed below), even reworded or translated.
A "profile" fact must describe the USER (who they are, what they like, use or want).
Most exchanges contain nothing new: then return an empty list.
Write each fact as one short standalone sentence in English, starting with "The user".
Return JSON: {{"facts": [{{"kind": "...", "content": "..."}}]}}

Already known (never repeat these):
{known}

User: {user_msg}
Assistant: {answer}"""

LESSON_SCHEMA = {
    "type": "object",
    "properties": {"lesson": {"type": "string"}},
    "required": ["lesson"],
}

LESSON_PROMPT = """The user corrected a personal assistant. Turn the correction into ONE short,
general rule the assistant should follow in the future (imperative sentence, in English).
Return JSON: {{"lesson": "..."}}

User asked: {question}
Assistant answered: {answer}
User's correction: {correction}"""


class Vision:
    def __init__(self, store: mem.MemoryStore, router: Router | None = None, approvals=None):
        self.cfg = load_config()
        self.store = store
        self.router = router or Router(on_usage=store.record_usage)
        self.approvals = approvals
        workspace = Agent(
            "workspace",
            WORKSPACE_AGENT,
            tools=["list_files", "read_file", "write_file", "delete_file"],
        )
        self.specialist_tools = [
            delegate_tool(
                workspace,
                "Delegate a file task in the user's workspace folder "
                "(list, read, write or delete files).",
            )
        ]

    # ---------- context ----------
    def _memory_block(self, query: str, include_personal: bool) -> tuple[str, list[dict]]:
        kinds = mem.KINDS if include_personal else ("lesson", "skill")
        pinned = [m for m in self.store.list_memories() if m["pinned"] and m["kind"] in kinds]
        found = self.store.search_memories(query, k=self.cfg["memory"]["retrieve_k"], kinds=kinds)
        seen, used = set(), []
        for m in pinned + found:
            if m["id"] not in seen:
                seen.add(m["id"])
                used.append(m)
        facts = [m for m in used if m["kind"] != "lesson"]
        lessons = [m for m in used if m["kind"] == "lesson"]
        parts = []
        if facts:
            parts.append(
                "Your notes about the person you are talking to (written in the third "
                'person; when you use them, say "you", never "the user"):\n'
                + "\n".join(f"- {m['content']}" for m in facts)
            )
        if lessons:
            parts.append(
                "Lessons from the user's past corrections:\n"
                + "\n".join(f"- {m['content']}" for m in lessons)
            )
        return "\n\n".join(parts), used

    def _history(self, conversation_id: str) -> list[dict]:
        n = self.cfg["agent"]["history_messages"]
        msgs = [
            m
            for m in self.store.get_messages(conversation_id)
            if m["role"] in ("user", "assistant")
        ]
        return [{"role": m["role"], "content": m["content"]} for m in msgs[-n:]]

    # ---------- main entry ----------
    async def handle(self, conversation_id: str, user_text: str, emit: Emit = _no_emit) -> dict:
        conv = self.store.get_conversation(conversation_id)
        if conv is None:
            raise ValueError(f"unknown conversation {conversation_id}")
        allow_cloud = conv["allow_cloud"] and self.router.cloud_available()

        history = self._history(conversation_id)
        self.store.add_message(conversation_id, "user", user_text)
        block, used = await asyncio.to_thread(self._memory_block, user_text, not allow_cloud)
        await emit(
            {
                "type": "memories_used",
                "items": [
                    {"id": m["id"], "kind": m["kind"], "content": m["content"]} for m in used
                ],
            }
        )

        models_used: list[str] = []
        remembered: list[str] = []  # facts saved with `remember` during this run

        async def tracking_emit(ev: dict) -> None:
            if ev.get("type") == "model":
                models_used.append(f"{ev['provider']}/{ev['model']}")
            elif ev.get("type") == "tool_call" and ev.get("tool") == "remember":
                remembered.append(str(ev["args"].get("fact", "")))
            await emit(ev)

        system = PERSONA.format(user=self.cfg["user"]["name"], date=time.strftime("%Y-%m-%d"))
        if block:
            system += "\n" + block
        brain = Agent(
            "vision",
            system,
            tools=["remember", "search_memory"],
            extra_tools=self.specialist_tools,
            profile="reason" if allow_cloud else "general",
        )
        ctx = RunContext(
            router=self.router,
            emit=tracking_emit,
            approvals=self.approvals,
            store=self.store,
            conversation_id=conversation_id,
            allow_cloud=allow_cloud,
        )
        try:
            answer = await brain.run([*history, {"role": "user", "content": user_text}], ctx)
        except NoModelAvailable as e:
            answer = f"No model is available right now ({e}). Is Ollama running?"
        if not answer:
            answer = "(no answer)"

        mid = self.store.add_message(
            conversation_id,
            "assistant",
            answer,
            meta={"models": sorted(set(models_used)), "memories_used": [m["id"] for m in used]},
        )
        await emit(
            {
                "type": "answer",
                "message_id": mid,
                "content": answer,
                "models": sorted(set(models_used)),
            }
        )

        saved = []
        if self.cfg["memory"]["reflection"]:
            saved = await self.reflect(
                user_text, answer, known=[m["content"] for m in used] + remembered
            )
            if saved:
                await emit({"type": "memories_saved", "items": saved})
        return {"message_id": mid, "answer": answer, "memories_saved": saved}

    # ---------- learning ----------
    async def reflect(
        self, user_text: str, answer: str, known: list[str] | None = None
    ) -> list[dict]:
        """Extract lasting facts from an exchange. Always local (personal data)."""
        known_text = "\n".join(f"- {k}" for k in (known or []) if k) or "- (nothing)"
        prompt = REFLECT_PROMPT.format(
            date=time.strftime("%Y-%m-%d"),
            known=known_text,
            user_msg=user_text[:2000],
            answer=answer[:2000],
        )
        try:
            res = await self.router.chat(
                [{"role": "user", "content": prompt}],
                profile="fast",
                json_schema=REFLECT_SCHEMA,
                temperature=0,
            )
            facts = res.json().get("facts", [])[:3]
        except Exception as e:
            log_event("reflection_error", error=str(e))
            return []
        saved = []
        for f in facts:
            kind, content = f.get("kind"), (f.get("content") or "").strip()
            if kind not in ("profile", "episode") or len(content) < 8:
                continue
            m = await asyncio.to_thread(self.store.add_memory, kind, content, "reflection")
            if m:
                saved.append({"id": m["id"], "kind": m["kind"], "content": m["content"]})
        log_event("reflection", saved=saved)
        return saved

    async def learn_from_feedback(
        self, message_id: str, rating: int, correction: str | None = None
    ) -> dict | None:
        """Store a rating; turn a correction into a lesson memory (local model)."""
        self.store.add_feedback(message_id, rating, correction)
        if not correction or not correction.strip():
            return None
        answer = self.store.get_message(message_id)
        question = self.store.previous_user_message(message_id)
        lesson = None
        try:
            res = await self.router.chat(
                [
                    {
                        "role": "user",
                        "content": LESSON_PROMPT.format(
                            question=(question or {}).get("content", "")[:1500],
                            answer=(answer or {}).get("content", "")[:1500],
                            correction=correction[:1500],
                        ),
                    }
                ],
                profile="fast",
                json_schema=LESSON_SCHEMA,
                temperature=0,
            )
            lesson = (res.json().get("lesson") or "").strip()
        except Exception as e:
            log_event("lesson_error", error=str(e))
        if not lesson:
            lesson = f"User correction: {correction.strip()}"
        m = await asyncio.to_thread(self.store.add_memory, "lesson", lesson, "feedback")
        log_event("lesson", lesson=lesson, saved=bool(m))
        return m
