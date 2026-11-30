"""Vision command-line interface.

python vision.py serve                 start the dashboard + API (http://127.0.0.1:8765)
python vision.py ask "message"         one-off question in the terminal
python vision.py chat                  interactive chat in the terminal
python vision.py memory [--kind K]     list memories
python vision.py remember "fact"       add a memory yourself
python vision.py forget <id>           delete a memory
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys

from core.config import load_config

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def _cli_setup():
    from core.approvals import ConsoleApprovalManager
    from core.memory import MemoryStore
    from core.orchestrator import Vision

    store = MemoryStore()
    return store, Vision(store, approvals=ConsoleApprovalManager(store))


async def _print_event(ev: dict) -> None:
    t = ev["type"]
    if t == "memories_used" and ev["items"]:
        print(f"  · using {len(ev['items'])} memories")
    elif t == "model":
        print(f"  · {ev['agent']}: {ev['provider']}/{ev['model']} ({ev['seconds']}s)")
    elif t == "tool_call":
        print(f"  · {ev['agent']} -> {ev['tool']}({ev['args']})")
    elif t == "tool_result":
        print(f"    = {ev['result'][:200]}")
    elif t == "memories_saved":
        for m in ev["items"]:
            print(f"  · remembered [{m['kind']}] {m['content']}")


async def _ask(vision, cid: str, text: str) -> None:
    result = await vision.handle(cid, text, _print_event)
    print(f"\nVision: {result['answer']}\n")


def main() -> None:
    p = argparse.ArgumentParser(prog="vision", description="Vision local agent system")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="start the dashboard and API")
    s.add_argument("--port", type=int)
    a = sub.add_parser("ask", help="ask one question")
    a.add_argument("message")
    a.add_argument("--cloud", action="store_true", help="allow free cloud models")
    c = sub.add_parser("chat", help="interactive terminal chat")
    c.add_argument("--cloud", action="store_true", help="allow free cloud models")
    m = sub.add_parser("memory", help="list memories")
    m.add_argument("--kind", choices=["profile", "episode", "lesson", "skill"])
    r = sub.add_parser("remember", help="add a memory")
    r.add_argument("fact")
    r.add_argument("--kind", default="profile", choices=["profile", "episode", "lesson", "skill"])
    r.add_argument("--pin", action="store_true", help="always include it")
    f = sub.add_parser("forget", help="delete a memory")
    f.add_argument("id")
    args = p.parse_args()

    if args.cmd == "serve":
        import uvicorn

        cfg = load_config()["server"]
        print(f"Vision dashboard: http://{cfg['host']}:{args.port or cfg['port']}")
        uvicorn.run("server.app:app", host=cfg["host"], port=args.port or cfg["port"])
        return

    store, vision = _cli_setup()
    if args.cmd == "ask":
        cid = store.create_conversation(args.message, allow_cloud=args.cloud)["id"]
        asyncio.run(_ask(vision, cid, args.message))
    elif args.cmd == "chat":
        cid = store.create_conversation("Terminal chat", allow_cloud=args.cloud)["id"]
        print("Vision terminal chat. Empty line or Ctrl+C to quit.\n")

        async def loop():
            while text := (await asyncio.to_thread(input, "You: ")).strip():
                await _ask(vision, cid, text)

        with contextlib.suppress(KeyboardInterrupt, EOFError):
            asyncio.run(loop())
    elif args.cmd == "memory":
        for item in store.list_memories(args.kind):
            pin = "*" if item["pinned"] else " "
            print(f"{item['id']} {pin} [{item['kind']:7}] {item['content']}")
    elif args.cmd == "remember":
        item = store.add_memory(args.kind, args.fact, source="user", pinned=args.pin)
        print(f"Saved {item['id']}" if item else "Already known (similar memory exists).")
    elif args.cmd == "forget":
        print("Deleted." if store.delete_memory(args.id) else "No memory with that id.")


if __name__ == "__main__":
    main()
