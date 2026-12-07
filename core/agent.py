"""The agent loop: think -> call a tool -> read the result -> repeat.

Every step is reported through ctx.emit(...) so the dashboard can show it live.
Tools at or above the approval tier wait for the user's decision.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any

from .config import load_config
from .logger import log_event
from .safety import SafetyError
from .tools import Tool, get_tools

Emit = Callable[[dict], Awaitable[None]]  # reports one live step to the dashboard
Approve = Callable[[str, dict], Awaitable[bool]]  # (action name, details) -> approved?


async def _no_emit(event: dict) -> None:
    return None


@dataclass
class RunContext:
    router: Any  # core.router.Router
    emit: Emit = _no_emit
    approvals: Any = None  # core.approvals.ApprovalManager
    store: Any = None  # core.memory.MemoryStore
    conversation_id: str | None = None
    allow_cloud: bool = False  # may this run use cloud models?
    depth: int = 0  # delegation depth (orchestrator = 0)
    # Shared by the whole run, including delegated agents (dataclasses.replace keeps the
    # same dict). "untrusted" is set once web content has entered the run.
    flags: dict = field(default_factory=dict)


class Agent:
    def __init__(
        self,
        name: str,
        instructions: str,
        tools: list[str] | None = None,
        extra_tools: list[Tool] | None = None,
        profile: str = "general",
        max_steps: int | None = None,
    ):
        cfg = load_config()
        self.name = name
        self.instructions = instructions
        self.tools: dict[str, Tool] = {t.name: t for t in get_tools(tools or [])}
        for t in extra_tools or []:
            self.tools[t.name] = t
        self.profile = profile
        self.max_steps = max_steps or cfg["agent"]["max_steps"]
        self.approval_tier = cfg["safety"]["approval_tier"]

    async def _run_tool(self, name: str, args: dict, ctx: RunContext) -> str:
        t = self.tools.get(name)
        if t is None:
            return f"ERROR: unknown tool '{name}'. Available: {list(self.tools)}"
        args = {k: v for k, v in args.items() if k != "ctx"}
        tier = t.tier
        if ctx.flags.get("untrusted") and tier >= 1:
            # Web text could contain injected instructions: after reading the web,
            # every write action in this run needs the user's explicit OK.
            tier = max(tier, self.approval_tier)
        if tier >= self.approval_tier:
            if ctx.approvals is None:
                return "ERROR: this action needs the user's approval, but no approver is available."
            ok = await ctx.approvals.request(
                tool=name,
                args=args,
                tier=tier,
                agent=self.name,
                conversation_id=ctx.conversation_id,
                emit=ctx.emit,
            )
            if not ok:
                return (
                    "DENIED: the user did not approve this action. Do not retry it; "
                    "tell the user it was not done."
                )
        if t.wants_ctx:
            args["ctx"] = ctx
        try:
            if inspect.iscoroutinefunction(t.func):
                result = await t.func(**args)
            else:
                result = await asyncio.to_thread(t.func, **args)
        except SafetyError as e:
            return f"BLOCKED: {e}"
        except Exception as e:  # report errors back so the model can recover
            return f"ERROR: {type(e).__name__}: {e}"
        return (
            result
            if isinstance(result, str)
            else json.dumps(result, default=str, ensure_ascii=False)
        )

    async def run(self, task: str | list[dict], ctx: RunContext) -> str:
        history = [{"role": "user", "content": task}] if isinstance(task, str) else task
        messages = [{"role": "system", "content": self.instructions}, *history]
        schemas = [t.schema() for t in self.tools.values()]
        log_event("agent_start", agent=self.name, task=history[-1]["content"][:500])

        for step in range(1, self.max_steps + 1):
            await ctx.emit({"type": "thinking", "agent": self.name, "step": step})
            res = await ctx.router.chat(
                messages, profile=self.profile, tools=schemas, allow_cloud=ctx.allow_cloud
            )
            await ctx.emit(
                {
                    "type": "model",
                    "agent": self.name,
                    "provider": res.provider,
                    "model": res.model,
                    "seconds": res.seconds,
                }
            )
            if res.thinking:
                await ctx.emit(
                    {"type": "reasoning", "agent": self.name, "text": res.thinking[:4000]}
                )
            messages.append(res.as_message())

            if not res.tool_calls:
                log_event("agent_done", agent=self.name, steps=step)
                return res.content.strip()

            for call in res.tool_calls:
                await ctx.emit(
                    {
                        "type": "tool_call",
                        "agent": self.name,
                        "id": call.id,
                        "tool": call.name,
                        "args": call.args,
                    }
                )
                result = await self._run_tool(call.name, dict(call.args), ctx)
                log_event(
                    "tool_call",
                    agent=self.name,
                    tool=call.name,
                    args=call.args,
                    result=result[:2000],
                )
                await ctx.emit(
                    {
                        "type": "tool_result",
                        "agent": self.name,
                        "id": call.id,
                        "tool": call.name,
                        "result": result[:1500],
                    }
                )
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "name": call.name, "content": result}
                )

        log_event("agent_max_steps", agent=self.name)
        return f"I stopped after {self.max_steps} steps without finishing the task."


def delegate_tool(agent: Agent, description: str) -> Tool:
    """Expose a specialist agent as a tool the orchestrator can call."""

    async def delegate(task: str, ctx: RunContext) -> str:
        if ctx.depth >= 2:
            return "ERROR: delegation too deep."
        return await agent.run(task, replace(ctx, depth=ctx.depth + 1))

    return Tool(
        name=f"ask_{agent.name}",
        func=delegate,
        description=description,
        parameters={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Complete, self-contained task"}
            },
            "required": ["task"],
        },
        tier=0,
        wants_ctx=True,
    )
