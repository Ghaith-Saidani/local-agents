"""Vision command-line interface.

python vision.py serve                      start the dashboard + API (http://127.0.0.1:8765)
python vision.py ask "message"              one-off question in the terminal
python vision.py chat                       interactive chat in the terminal
python vision.py research "question"        web research with sources (--deep for a report)
python vision.py library ["search words"]   list or search saved research
python vision.py watch "topic"              follow news on a topic (--hours 24)
python vision.py news                       list topic watches and check them now
python vision.py unwatch <id>               stop following a topic
python vision.py code "task"                change code in a project, in its own branch (tests run)
python vision.py code-ask "question"        explain code from a project (read-only)
python vision.py tasks                      list coding tasks
python vision.py diff|push|pr|discard <id>  review, push, open a PR for, or drop a coding task
python vision.py memory [--kind K]          list memories
python vision.py remember "fact"            add a memory yourself
python vision.py forget <id>                delete a memory
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys

from core.config import load_config

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

KINDS = ["profile", "episode", "lesson", "skill"]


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
    elif t == "research":
        stage = ev["stage"]
        if stage == "plan":
            print(f"  · plan: {' | '.join(ev['queries'])}")
        elif stage == "search":
            print(f"  · {'news' if ev['news'] else 'search'}: {ev['query']} ({ev['hits']} hits)")
        elif stage == "read":
            print(f"  · {'read' if ev['ok'] else 'skip'}: {ev['title'][:70]}")
        elif stage == "section":
            print(f"  · section {ev['index']}/{ev['total']}: {ev['question']}")
    elif t == "code_task":
        print(f"  · task {ev['id']} on branch {ev['branch']}")
    elif t == "code_step":
        print(f"  · {ev['step']}: {ev['detail']}")
    elif t == "code_test":
        verdict = "pass" if ev["ok"] else "FAIL"
        print(f"  · tests {verdict} ({ev['where']}, {ev['seconds']}s): {ev['output'][-150:]}")


async def _ask(vision, cid: str, text: str) -> None:
    result = await vision.handle(cid, text, _print_event)
    print(f"\nVision: {result['answer']}\n")


def _research(vision, question: str, deep: bool, cloud: bool) -> None:
    rid, result = asyncio.run(vision.run_research(question, deep, _print_event, cloud))
    print(f"\n{result.as_text()}\n\n(saved to library: {rid}, {result.seconds}s)")


def _news(vision) -> None:
    watches = vision.library.list_watches()
    if not watches:
        print('No topics followed yet. Add one with: python vision.py watch "topic"')
        return
    for w in watches:
        print(f"\n== {w['topic']} ({w['id']}, every {w['interval_hours']:g} h) ==")
        rid = asyncio.run(vision.run_watch(w, _print_event))
        item = vision.library.get(rid) if rid else None
        print(item["answer"] if item else "Nothing new since last check.")


def _code(vision, args) -> None:
    coder = vision.coder
    if args.cmd == "code":
        t = asyncio.run(vision.run_code(args.task, args.project, _print_event, args.cloud))
        print(f"\n{t['status'].upper()}: {t['summary']} ({t['diff_stat'] or 'no changes'})")
        print(f"Task {t['id']} on branch {t['branch']}. Review: python vision.py diff {t['id']}")
    elif args.cmd == "code-ask":
        print("\n" + asyncio.run(coder.ask(args.question, args.project, _print_event, args.cloud)))
    elif args.cmd == "tasks":
        for t in coder.tasks.recent():
            print(f"{t['id']}  {t['created_at'][:16]}  {t['status']:9} {t['summary'] or t['task']}")
    elif args.cmd == "diff":
        print(coder.diff(args.id) or "(no changes)")
    elif args.cmd == "push":  # typing the command is the approval
        print(coder.push(args.id))
    elif args.cmd == "pr":
        print(coder.open_pr(args.id))
    elif args.cmd == "discard":
        coder.discard(args.id)
        print("Discarded (copy and branch removed).")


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
    rs = sub.add_parser("research", help="web research with sources")
    rs.add_argument("question")
    rs.add_argument("--deep", action="store_true", help="full report (a few minutes)")
    rs.add_argument("--cloud", action="store_true", help="allow free cloud models")
    lb = sub.add_parser("library", help="list or search saved research")
    lb.add_argument("query", nargs="?")
    w = sub.add_parser("watch", help="follow news on a topic")
    w.add_argument("topic")
    w.add_argument("--hours", type=float, help="check interval (default from config)")
    sub.add_parser("news", help="check followed topics now")
    uw = sub.add_parser("unwatch", help="stop following a topic")
    uw.add_argument("id")
    cd = sub.add_parser("code", help="change code in a project (own branch, tests run)")
    cd.add_argument("task")
    cq = sub.add_parser("code-ask", help="explain code from a project (read-only)")
    cq.add_argument("question")
    for sp in (cd, cq):
        sp.add_argument("--project", help="project name from config.yaml (default: first)")
        sp.add_argument("--cloud", action="store_true", help="allow free cloud models")
    sub.add_parser("tasks", help="list coding tasks")
    for name, text in [
        ("diff", "show a coding task's changes"),
        ("push", "push a coding task's branch to GitHub"),
        ("pr", "push and open a pull request"),
        ("discard", "delete a coding task's copy and branch"),
    ]:
        sub.add_parser(name, help=text).add_argument("id")
    m = sub.add_parser("memory", help="list memories")
    m.add_argument("--kind", choices=KINDS)
    r = sub.add_parser("remember", help="add a memory")
    r.add_argument("fact")
    r.add_argument("--kind", default="profile", choices=KINDS)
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
    lib = vision.library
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
    elif args.cmd == "research":
        _research(vision, args.question, args.deep, args.cloud)
    elif args.cmd == "library":
        items = lib.search(args.query) if args.query else lib.recent(limit=30)
        for it in items:
            print(f"{it['id']}  {it['created_at'][:16]}  [{it['kind']:6}] {it['title'][:70]}")
    elif args.cmd == "watch":
        hours = args.hours or load_config()["news"]["default_interval_hours"]
        wt = lib.add_watch(args.topic, hours)
        print(f"Following '{wt['topic']}' every {hours:g} h (id {wt['id']}).")
    elif args.cmd == "news":
        _news(vision)
    elif args.cmd == "unwatch":
        print("Stopped." if lib.delete_watch(args.id) else "No watch with that id.")
    elif args.cmd in ("code", "code-ask", "tasks", "diff", "push", "pr", "discard"):
        _code(vision, args)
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
