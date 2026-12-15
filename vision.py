"""Vision command-line interface.

python vision.py serve                      start the dashboard + API (http://127.0.0.1:8765)
python vision.py tray                       run in the background with an icon by the clock
python vision.py autostart on|off           start at login + restart within 5 min (watchdog task)
python vision.py update                     pull, install, rebuild, test; rolls back if tests fail
python vision.py backup                     back up memory + settings now (nightly at 03:00)
python vision.py restore [<date>]           list backups / restore one (needs your approval)
python vision.py phone [setup]              phone access status / set up Tailscale + push
python vision.py voice                      talk to Vision from the terminal (hotkey or "Vision")
python vision.py say "text"                 hear a voice (test the speakers)
python vision.py briefing                   build today's briefing now
python vision.py recap [--eval]             build the weekly recap now (--eval: run the eval first)
python vision.py night [--hours 3]          run a learning night now (Phase 20)
python vision.py night --try eval:tool "a lesson"    put one given fix through the gate
python vision.py night --quiz-only         eval + graded quiz only, no coding practice (Phase 21)
python vision.py quiz --write              write the quiz once with a free cloud model (Phase 21)
python vision.py schedule "every day at 18:00 remind me to ..."   add a scheduled task
python vision.py jobs                       list scheduled tasks (unschedule <id> to delete)
python vision.py pc                         PC health
python vision.py organize "<folder>"        sort a folder's loose files (shows the plan first)
python vision.py undo-organize <id>         put those files back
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
python vision.py skills list|new "..."|run <name> '{json}'|delete <name>   self-made tools
python vision.py mcp                        MCP server on stdio, for apps like VS Code (a bridge to
                                            the running Vision); mcp setup | mcp status
python vision.py finetune <step>           Vision's own model: review, tick/untick <id>, build,
                                            upload, generate, train, status, download, import, eval
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
import time

from core.config import load_config

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

KINDS = ["profile", "episode", "lesson", "skill"]  # = core.memory.KINDS (not imported: fast CLI)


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
    elif t == "briefing":
        print(f"  · briefing: {ev['step']}")
    elif t == "code_task":
        print(f"  · task {ev['id']} on branch {ev['branch']}")
    elif t == "code_step":
        print(f"  · {ev['step']}: {ev['detail']}")
    elif t == "review_step":
        print(f"  - {ev['step']}: {ev['detail']}")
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


def _operator(vision, args) -> None:
    from core.briefing import build_briefing
    from core.operator import OrganizeError, health_text, pc_health
    from core.operator_tools import parse_schedule
    from core.scheduler import ScheduleError

    sched, organizer = vision.scheduler, vision.organizer
    if args.cmd == "briefing":
        result = asyncio.run(build_briefing(vision, _print_event))
        rid = vision.library.save(result)
        print(f"\n# {result.title}\n\n{result.answer}\n\n(saved to library: {rid})")
    elif args.cmd == "recap":
        from core.phone import PhonePush
        from core.recap import publish_recap, run_eval

        if args.eval:
            print("Running the eval set on the default model (a few minutes)...")
            run = run_eval(vision)
            print(f"Eval: {run['score']}/{run['total']} (saved to the trend)")
        sched.listeners.append(PhonePush(background=False).notification)
        rid, data = asyncio.run(publish_recap(vision))
        item = vision.library.get(rid)
        print(f"\n# {item['title']}\n\n{item['answer']}\n\n(saved to library: {rid})")
        print(f"Push: {data['push']}")
    elif args.cmd == "night":
        from datetime import datetime, timedelta

        from core.nightly import briefing_section, run_night, try_text

        if args.try_kind:
            c = asyncio.run(try_text(vision, args.try_kind, args.text or ""))
            for f in c["fixes"]:
                print(f"{f['status']}: {f['reason']}")
        else:
            until = datetime.now() + timedelta(hours=args.hours)
            asyncio.run(run_night(vision, until, practice_on=not args.quiz_only))
            print(briefing_section(vision.nights) or "No night recorded.")
    elif args.cmd == "quiz":
        from core import grader as gr

        if args.write:
            asyncio.run(gr.write_quiz(vision.router))
        qs = gr.load_quiz()
        for topic in gr.TOPICS:
            print(f"{topic}: {sum(q.topic == topic for q in qs)}/{gr.TOPICS[topic][1]}")
        bad = [(q.id, gr.check_question(q, qs)) for q in qs]
        for qid, why in bad:
            if why:
                print(f"refused {qid}: {why}")
        print(f"{len(qs)} questions in {gr.QUIZ_FILE}")
    elif args.cmd == "schedule":
        try:
            spec = asyncio.run(parse_schedule(vision, args.request))
            job = sched.add_job(spec["kind"], spec["title"], spec["schedule"], spec["message"])
        except (ScheduleError, ValueError, KeyError) as e:
            print(f"Could not understand the schedule: {e}")
            return
        print(f"Scheduled {job['id']}: {job['title']} ({job['kind']}), {job['when']}")
        print(f"Next run: {job['next_run'][:16]} (runs while Vision is running)")
    elif args.cmd == "jobs":
        for j in sched.list_jobs():
            state = (j["next_run"] or "")[:16] if j["enabled"] else "off"
            print(f"{j['id']}  {j['kind']:8} {state:16}  {j['title']} ({j['when']})")
    elif args.cmd == "unschedule":
        print("Deleted." if sched.delete_job(args.id) else "No scheduled task with that id.")
    elif args.cmd == "pc":
        print(health_text(pc_health()))
    elif args.cmd == "organize":
        try:
            plan = organizer.plan(args.folder)
        except OrganizeError as e:
            print(f"Cannot organize that folder: {e}")
            return
        if not plan["moves"]:
            print("Nothing to organize.")
            return
        for m in plan["moves"]:
            print(f"  {m['file']}  ->  {m['to']}/")
        print(
            f"\n{len(plan['moves'])} files: {plan['summary']}. Nothing is deleted or overwritten."
        )
        if input("Move them? [y/N] ").strip().lower() in {"y", "yes", "o", "oui"}:
            out = organizer.apply(plan["id"])
            print(f"Moved {out['moved']} files. Undo: python vision.py undo-organize {plan['id']}")
        else:
            organizer.set_status(plan["id"], "cancelled")
            print("Nothing moved.")
    elif args.cmd == "undo-organize":
        try:
            print(f"Restored {organizer.undo(args.id)['restored']} files.")
        except OrganizeError as e:
            print(f"Cannot undo: {e}")


def _phone(args) -> None:
    from core.phone import (
        create_topic,
        ntfy_topic,
        phone_url,
        save_phone_url,
        serve_dashboard,
        tailscale_status,
    )

    cfg = load_config()
    ts = tailscale_status()
    if args.action == "setup":
        if not ts["installed"] or not ts["online"]:
            print(
                "Step 1: install Tailscale from https://tailscale.com/download on this PC and on"
                "\nyour phone, and sign in with the same account on both. Then run this again."
            )
            return
        try:
            url = serve_dashboard(cfg["server"]["port"])
        except RuntimeError as e:
            print(f"Could not publish the dashboard on your tailnet: {e}")
            print(
                "In the Tailscale admin page, turn on MagicDNS and HTTPS certificates, then retry."
            )
            return
        save_phone_url(url)  # in .env, like the topic: they name your PC and network
        topic = create_topic()
        server = cfg["phone"]["ntfy_server"].rstrip("/")
        print(f"Dashboard on your phone: {url}  (open it, then 'Add to home screen')")
        print("Push notifications: install the ntfy app, tap +, and enter")
        print(f"  Topic name: {topic}   (only this part)")
        print(f"  Server: {server}   (the default)")
        print("  Easier: on the phone, Vision > Today > Phone and voice > Subscribe in ntfy.")
        print("Keep that topic name private. Restart Vision (tray menu: Quit, then start it).")
        return
    print(f"Tailscale: {'installed' if ts['installed'] else 'not installed'}, "
          f"{'connected' if ts['online'] else 'not connected'} {ts['url']}")  # fmt: skip
    print(f"Dashboard URL for the phone: {phone_url() or '(not set up)'}")
    print(f"Push topic: {'set' if ntfy_topic() else 'not set'}  (python vision.py phone setup)")


def _voice(args) -> None:
    from core.voice import Speaker, VoiceAssistant

    if args.cmd == "say":
        from core.language import language_of

        Speaker().say(args.text, language_of(args.text))
        return
    from server.tray import ask_vision

    cfg = load_config()["server"]
    url = f"http://{cfg['host']}:{cfg['port']}"

    def show(kind: str, data: dict) -> None:
        if kind == "heard":
            print(f"You: {data['text']}")
        elif kind == "answer":
            print(f"Vision: {data['answer']}\n")
        elif kind in ("recording", "idle"):
            print(f"  · {kind}")

    va = VoiceAssistant(ask_vision(url, {}), show)
    va.start()
    hotkey = load_config()["voice"]["hotkey"]
    print(f'Listening: press {hotkey} or say "Vision, ...". Ctrl+C to stop.')
    print("(Vision must be running: python vision.py serve or tray)")
    with contextlib.suppress(KeyboardInterrupt):
        while True:
            time.sleep(1)
    va.stop()


OPERATOR_COMMANDS = (
    "briefing",
    "recap",
    "night",
    "quiz",
    "schedule",
    "jobs",
    "unschedule",
    "pc",
    "organize",
    "undo-organize",
)


FINETUNE_ACTIONS = [
    "review", "tick", "untick", "build", "upload", "generate", "train", "status",
    "download", "import", "eval",
]  # fmt: skip


def _skills(vision, args) -> None:
    import json

    skills = vision.skills
    if args.action == "list":
        for s in skills.store.list():
            print(f"{s['status']:9} {s['name']:28} uses {s['uses']:3}  {s['description']}")
    elif args.action == "new":
        s = asyncio.run(skills.create(args.text, vision.approver(_print_event, agent="skills"),
                                      _print_event))  # fmt: skip
        print(f"\n{s['status']}: {s.get('name')}\n{s.get('code', '')}\n{s.get('test_output', '')}")
    elif args.action == "run":
        name, _, raw = args.text.partition(" ")
        print(asyncio.run(skills.run(name, json.loads(raw or "{}"))))
    elif args.action == "delete":
        print("Deleted." if skills.delete(args.text) else "No skill with that name.")


def _finetune(vision, args) -> None:
    from core import finetune as ft

    data = ft.TrainingData(vision.store.base_dir)
    act = args.action
    if act == "review":
        print(f"{data.sync(vision.store)} rated answers (tick the ones that may be used):")
        for r in data.items():
            flags = ("x" if r["include"] else " ") + ("P" if r["personal"] else " ")
            fix = f"  -> correction: {r['correction'][:60]}" if r["correction"] else ""
            print(f"[{flags}] {r['message_id']} {r['rating']:+d} {r['prompt'][:60]!r}{fix}")
        print("x = ticked, P = used your personal memories. `finetune tick <id>` to include.")
    elif act in ("tick", "untick"):
        ok = data.set_include(args.id, act == "tick")
        print("Done." if ok else "No item with that id (run `finetune review` first).")
    elif act == "build":
        data.sync(vision.store)
        info = ft.build_upload(vision, data)
        print(f"Built {info['folder']}: {info['synthetic_planned']} synthetic examples planned, "
              f"{info['mine']} of your answers ticked.")  # fmt: skip
    elif act == "upload":
        print("Private dataset:", ft.Kaggle().upload(ft.finetune_dir() / "upload"))
    elif act in ("generate", "train"):
        print(f"Started on Kaggle: {ft.Kaggle().push(act)} (check with `finetune status`)")
    elif act == "status":
        k = ft.Kaggle()
        for job in ft.JOBS:
            status = k.status(job)
            print(f"{job:9} {status}")
            if status != "not started":
                print("  " + k.log_tail(job, 12).replace("\n", "\n  "))
    elif act == "download":
        files = ft.Kaggle().download("train", ft.models_dir(), r"\.(gguf|json)$")
        for f in files:
            print(f"{f.stat().st_size / 1e6:9.1f} MB  {f}")
    elif act == "import":
        print("Created in Ollama:", ft.import_model())
    elif act == "eval":
        from core.evals import compare

        compare(args.models or None)


def _mcp(args) -> None:
    from core import mcp_server

    cfg = load_config()["server"]
    url = f"http://{cfg['host']}:{cfg['port']}/mcp"
    if args.action == "serve":  # stdout is the MCP channel here: print nothing
        mcp_server.bridge_main(url)
    elif args.action == "setup":
        _token, created = mcp_server.ensure_token()
        print(
            ("New token saved" if created else "Token found")
            + f" in .env ({mcp_server.TOKEN_ENV})."
        )
        print(f"VS Code: added the 'vision' server to {mcp_server.vscode_setup()}")
        print(f"Other apps: stdio command  {sys.executable} vision.py mcp")
        print(f"            or HTTP  {url}  with header  Authorization: Bearer <the token in .env>")
        print("Restart Vision (the tray app) so it reads the new token.")
    else:
        import httpx

        try:
            status = httpx.get(url.replace("/mcp", "/api/mcp"), timeout=5).json()
        except httpx.HTTPError:
            print("Vision is not running (start it with: python vision.py tray).")
            return
        print(f"Server: {status['server']['url']}  token set: {status['server']['token_set']}")
        for c in status["connectors"]:
            state = "connected" if c["connected"] else (c["error"] or "starts on first use")
            print(f"- {c['name']}: {state}")
            for t in c["tools"]:
                print(f"    {t['name']}  (tier {t['tier']})")


def _review(vision, args) -> None:
    from core.reviewer import LOCAL_LABEL, run_eval

    if args.number == "eval":
        result = asyncio.run(run_eval(vision.reviewer, args.cloud, _print_event))
        for c in result["cases"]:
            found = "FOUND" if c["found"] else "missed"
            print(f"{c['id']:12} {found:6} {c['seconds']:6} s  {len(c['other'])} other bug/risk")
            for r in c["remarks"]:
                print(f"    {r['path']}:{r['line']} [{r['kind']}] {r['comment']}")
        print(f"Planted bugs found: {result['found']}/{result['total']}; ", end="")
        print(f"other bug/risk remarks: {result['other']}")
        return
    r = asyncio.run(vision.reviewer.review(args.repo, int(args.number), _print_event))
    if r["status"] == "failed":
        print(f"Review failed: {r['error']}")
        return
    label = f" ({LOCAL_LABEL})" if r["local"] else ""
    print(f"\nPR #{r['number']} {r['title']}{label}")
    for c in r["checks"]:
        print(f"  {'OK ' if c['ok'] else 'NO '} {c['name']}: {c['detail']}")
    print(f"\n{r['summary']}\n")
    for c in r["comments"]:
        print(f"  {c['path']}:{c['line']} [{c['kind']}] {c['comment']}")
    print(f"\nDraft {r['id']}: edit and post it on the Reviews page (posting asks you first).")


def _reliability(args) -> None:
    from core import reliability as rel

    if args.cmd == "update":
        r = rel.update()
        if not r["ok"]:
            print(f"Update failed: {r['reason']}")
            sys.exit(1)
        return
    if args.cmd == "backup":
        import contextlib as cl

        with cl.closing(rel.ReliabilityStore()) as store:
            info = rel.nightly(store)
        print(f"Backed up to {info['path']} ({info['size_mb']} MB, {info['seconds']} s)")
        print(rel.disk_layout()["detail"])
        return
    # restore
    if not args.date:
        backups = rel.list_backups()
        print(f"Backups in {rel.backup_root()}:" if backups else "No backups yet.")
        for b in backups:
            print(f"  {b['date']}  {b['size_mb']:>6} MB  {b['created_at']}")
        return
    if args.approved:  # started by Vision once you approved the card
        import contextlib as cl

        with cl.closing(rel.ReliabilityStore()) as store:
            approval = rel.approved_restore(store, args.date)
        if not approval:
            sys.exit("No approved restore for that date.")
        rel.run_restore(args.date, approval)
        return
    cfg = load_config()["server"]
    if rel.vision_pid():  # Vision runs: the approval card is in the dashboard and on the phone
        import httpx

        url = f"http://{cfg['host']}:{cfg['port']}/api/backups/restore"
        r = httpx.post(url, json={"date": args.date}, timeout=30)
        print(r.json().get("message") or r.json().get("detail"))
        return
    answer = input(f"Replace Vision's memory with the backup of {args.date}? [y/N] ")
    if answer.strip().lower() in {"y", "yes", "o", "oui"}:  # typing it is the approval
        rel.run_restore(args.date, None)


def main() -> None:
    p = argparse.ArgumentParser(prog="vision", description="Vision local agent system")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="start the dashboard and API")
    s.add_argument("--port", type=int)
    tr = sub.add_parser("tray", help="run in the background with a tray icon")
    tr.add_argument("--quiet", action="store_true", help="no browser if it already runs")
    sub.add_parser("update", help="pull, install, rebuild, test (rolls back on failure)")
    sub.add_parser("backup", help="back up memory and settings now")
    rt = sub.add_parser("restore", help="list backups, or restore one (needs approval)")
    rt.add_argument("date", nargs="?", help="YYYY-MM-DD")
    rt.add_argument("--approved", action="store_true", help=argparse.SUPPRESS)
    au = sub.add_parser("autostart", help="start the tray app when you log in")
    au.add_argument("state", choices=["on", "off"])
    ph = sub.add_parser("phone", help="phone access: status, or set it up")
    ph.add_argument("action", nargs="?", choices=["status", "setup"], default="status")
    sub.add_parser("voice", help="talk to Vision from the terminal")
    sub.add_parser("say", help="speak a text aloud (test the voice)").add_argument("text")
    sub.add_parser("briefing", help="build today's briefing now")
    rc = sub.add_parser("recap", help="build the weekly recap now (Library page + push)")
    rc.add_argument("--eval", action="store_true", help="run the eval set first (minutes)")
    nt = sub.add_parser("night", help="run a learning night now (Phase 20)")
    nt.add_argument("--hours", type=float, default=3, help="stop after this long")
    nt.add_argument("--try", dest="try_kind", help="eval:<kind> or practice:<kind>")
    nt.add_argument("text", nargs="?", help="the lesson or guide text to try")
    nt.add_argument("--quiz-only", action="store_true", help="eval + graded quiz, no practice")
    qz = sub.add_parser("quiz", help="the graded quiz (Phase 21): counts, or write it once")
    qz.add_argument("--write", action="store_true", help="fill each topic with a free cloud model")
    sc = sub.add_parser("schedule", help="add a scheduled task from your own words")
    sc.add_argument("request")
    sub.add_parser("jobs", help="list scheduled tasks")
    sub.add_parser("unschedule", help="delete a scheduled task").add_argument("id")
    sub.add_parser("pc", help="PC health")
    sub.add_parser("organize", help="sort a folder's loose files by type").add_argument("folder")
    sub.add_parser("undo-organize", help="put organized files back").add_argument("id")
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
    rv = sub.add_parser("review", help="review a pull request (draft only), or: review eval")
    rv.add_argument("number", help="PR number, or 'eval' for the review eval set")
    rv.add_argument("--repo", default="", help="owner/name (default: your project's repo)")
    rv.add_argument("--cloud", action="store_true", help="eval: use the free cloud models")
    m = sub.add_parser("memory", help="list memories")
    m.add_argument("--kind", choices=KINDS)
    r = sub.add_parser("remember", help="add a memory")
    r.add_argument("fact")
    r.add_argument("--kind", default="profile", choices=KINDS)
    r.add_argument("--pin", action="store_true", help="always include it")
    f = sub.add_parser("forget", help="delete a memory")
    f.add_argument("id")
    sk = sub.add_parser("skills", help="tools Vision wrote itself (list, new, run, delete)")
    sk.add_argument("action", choices=["list", "new", "run", "delete"])
    sk.add_argument("text", nargs="?", default="", help="new: the request · run: name '{\"a\": 1}'")
    mc = sub.add_parser("mcp", help="MCP: stdio server for other apps, setup, status")
    mc.add_argument("action", nargs="?", choices=["serve", "setup", "status"], default="serve")
    ft = sub.add_parser("finetune", help="Vision's own model, trained on Kaggle")
    ft.add_argument("action", choices=FINETUNE_ACTIONS)
    ft.add_argument("id", nargs="?", help="item id for tick / untick")
    ft.add_argument("--models", nargs="+", help="models to compare (eval)")
    args = p.parse_args()

    if args.cmd == "serve":
        import uvicorn

        cfg = load_config()["server"]
        print(f"Vision dashboard: http://{cfg['host']}:{args.port or cfg['port']}")
        uvicorn.run("server.app:app", host=cfg["host"], port=args.port or cfg["port"])
        return
    if args.cmd == "tray":
        from server.tray import run_tray

        run_tray(quiet=args.quiet)
        return
    if args.cmd in ("update", "backup", "restore"):
        _reliability(args)
        return
    if args.cmd == "phone":
        _phone(args)
        return
    if args.cmd in ("voice", "say"):
        _voice(args)
        return
    if args.cmd == "mcp":
        _mcp(args)
        return
    if args.cmd == "autostart":
        from server.tray import set_autostart

        set_autostart(args.state == "on")
        print(f"Start at login + watchdog (Task Scheduler task 'Vision'): {args.state}")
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
    elif args.cmd in OPERATOR_COMMANDS:
        _operator(vision, args)
    elif args.cmd == "memory":
        for item in store.list_memories(args.kind):
            pin = "*" if item["pinned"] else " "
            print(f"{item['id']} {pin} [{item['kind']:7}] {item['content']}")
    elif args.cmd == "remember":
        item = store.add_memory(args.kind, args.fact, source="user", pinned=args.pin)
        print(f"Saved {item['id']}" if item else "Already known (similar memory exists).")
    elif args.cmd == "forget":
        print("Deleted." if store.delete_memory(args.id) else "No memory with that id.")
    elif args.cmd == "review":
        _review(vision, args)
    elif args.cmd == "skills":
        _skills(vision, args)
    elif args.cmd == "finetune":
        _finetune(vision, args)


if __name__ == "__main__":
    main()
