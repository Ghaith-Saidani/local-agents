"""Approval queue for risky tool calls.

Permission tiers (see docs/VISION.md):
  0 read                 - automatic
  1 workspace write      - automatic, logged
  2 change your things   - needs approval
  3 irreversible/outward - needs approval
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from .agent import Emit
from .logger import log_event
from .memory import MemoryStore


class ApprovalManager:
    """Approvals answered from the dashboard (or any API client)."""

    def __init__(self, store: MemoryStore, timeout: float = 300):
        self.store = store
        self.timeout = timeout
        self.pending: dict[str, asyncio.Future] = {}
        # told about every new request (e.g. a phone push with Approve / Deny buttons)
        self.listeners: list[Callable[[dict], None]] = []

    async def request(
        self,
        *,
        tool: str,
        args: dict,
        tier: int,
        agent: str,
        conversation_id: str | None,
        emit: Emit,
        wait_seconds: float | None = None,
    ) -> bool:
        """`wait_seconds`: how long to wait for an answer (default: config); longer for requests
        nobody is waiting on live, like a pull request for a CI fix."""
        aid = self.store.create_approval(
            tool=tool, args=args, tier=tier, agent=agent, conversation_id=conversation_id
        )
        fut = asyncio.get_running_loop().create_future()
        self.pending[aid] = fut
        for listener in self.listeners:
            try:
                listener({"id": aid, "tool": tool, "tier": tier, "agent": agent})
            except Exception as e:  # a failed push must never block the approval
                log_event("approval_listener_error", error=repr(e))
        await emit(
            {
                "type": "approval",
                "id": aid,
                "tool": tool,
                "args": args,
                "tier": tier,
                "agent": agent,
            }
        )
        status = "denied"
        try:
            approved = await asyncio.wait_for(fut, wait_seconds or self.timeout)
            status = "approved" if approved else "denied"
        except TimeoutError:
            approved, status = False, "expired"
        finally:
            self.pending.pop(aid, None)
        self.store.set_approval(aid, status)
        log_event("approval", id=aid, tool=tool, args=args, status=status)
        await emit({"type": "approval_decided", "id": aid, "status": status})
        return approved

    def decide(self, aid: str, approved: bool) -> bool:
        fut = self.pending.get(aid)
        if fut is None or fut.done():
            return False
        fut.set_result(approved)
        return True


class ConsoleApprovalManager(ApprovalManager):
    """Asks in the terminal (used by the CLI)."""

    async def request(
        self,
        *,
        tool: str,
        args: dict,
        tier: int,
        agent: str,
        conversation_id: str | None,
        emit: Emit,
        wait_seconds: float | None = None,
    ) -> bool:
        aid = self.store.create_approval(
            tool=tool, args=args, tier=tier, agent=agent, conversation_id=conversation_id
        )
        answer = await asyncio.to_thread(
            input, f"\n[approval] {agent} wants to run {tool}({args}) [tier {tier}]. Allow? [y/N] "
        )
        approved = answer.strip().lower() in {"y", "yes", "o", "oui"}
        status = "approved" if approved else "denied"
        self.store.set_approval(aid, status)
        log_event("approval", id=aid, tool=tool, args=args, status=status)
        return approved
