"""Health checks, callable from code (Phase 8).

`healthcheck.py` runs all of them and prints the result. Vision itself runs the quick ones
(seconds, no model generation) at startup and every morning before the briefing, and
tells your phone only when one fails (see core/reliability.py).

A check returns a short detail text when it passes and raises when it fails.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from functools import cache
from pathlib import Path

from .config import PROJECT_ROOT, load_config, workspace_dir
from .router import ollama_options

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flash from the tray


def run_quiet(cmd: list[str], timeout: float = 60, cwd: Path | None = None):
    """Run a command and capture its output, without a console window on Windows."""
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=NO_WINDOW,
    )


@cache
def _client():
    import ollama

    cfg = load_config()["ollama"]
    return ollama.Client(host=cfg["host"], timeout=cfg["timeout_seconds"])


# ---------- quick checks (run by Vision itself) ----------


def ollama_running():
    return f"{len(_client().list().models)} model(s) installed"


def models_present():
    models = load_config()["models"]
    have = {m.model for m in _client().list().models}
    want = [models["default"], models["embedding"]]
    missing = [w for w in want if not any(h == w or h.startswith(w + ":") for h in have)]
    if missing:
        raise RuntimeError(f"missing {missing} - run: ollama pull <name>")
    return ", ".join(want)


def docker_running():
    from .sandbox import Sandbox

    if not Sandbox().docker_ok():
        raise RuntimeError("Docker is not running: start Docker Desktop")
    return "Docker engine running"


def gh_logged_in():
    """The GitHub CLI is used for pull requests (and the GitHub watcher)."""
    if not shutil.which("gh"):
        raise RuntimeError("GitHub CLI (gh) is not installed")
    r = run_quiet(["gh", "auth", "status"], timeout=30)
    if r.returncode != 0:
        raise RuntimeError("gh is not logged in: run `gh auth login`")
    return "logged in"


def disk_space():
    from .reliability import backup_root

    need = load_config()["reliability"]["min_free_gb"]
    out = []
    for path in (PROJECT_ROOT, backup_root()):
        anchor = Path(path.anchor or path)
        if not anchor.exists():
            continue  # the backup check reports a missing drive
        free = shutil.disk_usage(anchor).free / 1e9
        if free < need:
            raise RuntimeError(f"only {free:.1f} GB free on {anchor} (need {need} GB)")
        out.append(f"{anchor} {free:.0f} GB free")
    return " · ".join(out)


def last_backup():
    from .reliability import backup_root, list_backups

    backups = list_backups()
    if not backups:
        raise RuntimeError(f"no backup yet in {backup_root()}")
    newest = backups[0]
    age_h = (time.time() - newest["mtime"]) / 3600
    if age_h > 48:
        raise RuntimeError(f"last backup is {age_h / 24:.0f} days old ({newest['date']})")
    return f"{newest['date']} ({newest['size_mb']} MB, {len(backups)} kept)"


def coder_projects():
    from .projects import load_projects, run_git

    projects = load_projects()
    if not projects:
        raise RuntimeError("no projects enabled (coder.projects in config.yaml)")
    for p in projects.values():
        run_git(p.path, "rev-parse", "--verify", p.base_branch)  # repo + base branch exist
    return ", ".join(projects)


def voice_models():
    from .voice import Speaker, Transcriber, models_dir

    wake = load_config()["voice"]["wake_models"]
    needed = [Transcriber().path, *(models_dir() / d for d in wake)]
    needed += list(Speaker().paths.values())
    missing = [p.name for p in needed if not p.exists()]
    if missing:
        raise RuntimeError(f"missing voice models: {missing}")
    return f"{len(needed)} model files"


# ---------- full checks (healthcheck.py only: slower, or need the model) ----------


def unit_tests():
    r = run_quiet([sys.executable, "-m", "pytest", "-q", "tests"], timeout=900, cwd=PROJECT_ROOT)
    last = (r.stdout.strip().splitlines() or ["no output"])[-1]
    if r.returncode:
        raise RuntimeError(last)
    return last


def generation_speed():
    cfg = load_config()
    r = _client().generate(
        model=cfg["models"]["default"],
        options=ollama_options(cfg),
        keep_alive=cfg["ollama"].get("keep_alive"),
        prompt="Count from 1 to 30 separated by commas.",
    )
    return f"{r.eval_count / (r.eval_duration / 1e9):.1f} tokens/sec"


def gpu_used():
    default = load_config()["models"]["default"]
    m = next(m for m in _client().ps().models if m.model.startswith(default))
    pct = 100 * m.size_vram / m.size if m.size else 0
    if pct < 50:
        raise RuntimeError(f"only {pct:.0f}% of model on GPU - running mostly on CPU")
    return f"{pct:.0f}% of model in GPU memory"


def embeddings():
    models = load_config()["models"]
    # same settings as Vision's memory: on the CPU, so the GPU stays free for chat
    options = {"num_gpu": 0} if models.get("embed_on_cpu", True) else None
    t = time.perf_counter()
    v = _client().embed(model=models["embedding"], input=["hello"], options=options)
    return f"vector size {len(v.embeddings[0])}, {1000 * (time.perf_counter() - t):.0f} ms"


def tools_ok():
    import tools  # noqa: F401  (registers tools)

    from .tools import REGISTRY

    return ", ".join(sorted(REGISTRY))


def agent_end_to_end():
    import tools  # noqa: F401

    from .agent import Agent, RunContext
    from .router import Router

    agent = Agent(
        "healthcheck",
        "You are a file assistant. Use tools to do the task.",
        tools=["write_file", "read_file"],
    )
    start = time.perf_counter()
    asyncio.run(
        agent.run(
            "Write the text 'foundation ok' into a file named healthcheck.txt.",
            RunContext(router=Router()),
        )
    )
    p = workspace_dir() / "healthcheck.txt"
    if not p.exists():
        raise RuntimeError("agent did not create the file (tool calling failed)")
    text = p.read_text(encoding="utf-8")
    p.unlink()
    return f"agent wrote '{text.strip()}' in {time.perf_counter() - start:.1f}s"


def web_search():
    from .web import WebClient

    t = time.perf_counter()
    hits = WebClient().search("Python programming language", n=3)
    if not hits:
        raise RuntimeError("no search backend returned results (offline or rate-limited?)")
    return f"{len(hits)} results in {time.perf_counter() - t:.1f}s"


# ---------- free APIs (Phase 16): a missing key is fine, a rejected one is not ----------


def cloud_provider(name: str) -> Callable[[], str]:
    """Check one cloud model provider: its key is accepted, the models in config exist, and
    one of them answers (a listed model can still be closed to this account: 402, 404)."""

    def run() -> str:
        from .router import Router

        p = Router().providers[name]
        if not p.available():
            return f"no key ({p.key_env}): skipped, Vision stays local"
        have = p.models()
        want = list(dict.fromkeys(e.split("/", 1)[1] for prof in load_config()["profiles"].values()
                                  for e in prof if e.startswith(name + "/")))  # fmt: skip
        gone = [m for m in want if m not in have]
        if gone:
            raise RuntimeError(f"model(s) no longer offered: {gone} - update config.yaml")
        return asyncio.run(answers(p, want))

    return run


async def answers(p, models: list[str]) -> str:
    """The first of `models` that answers is enough (a busy model answers 503)."""
    from .router import ProviderError

    errors = []
    for model in models:
        try:
            msgs = [{"role": "user", "content": "Reply with: ok"}]
            await asyncio.wait_for(p.chat(model, msgs, None, None, 0, 300), 60)  # room to think
            return f"key accepted, {model} answers ({len(models)} model(s) in use)"
        except (ProviderError, TimeoutError) as e:
            errors.append(f"{model}: {str(e)[:80] or 'timeout'}")
    raise RuntimeError("no model answers - " + " | ".join(errors))


def search_api():
    from .web import Tavily

    t = Tavily()
    if not t.key:
        return "no key (TAVILY_API_KEY): skipped, the free search engines only"
    return t.usage()


def web_safety():
    from .web import BlockedURL, check_url

    for url in ("http://127.0.0.1:11434/api/tags", "http://localhost:8765/", "file:///C:/"):
        try:
            check_url(url)
        except BlockedURL:
            continue
        raise RuntimeError(f"{url} was NOT blocked")
    return "local and file addresses blocked"


def docker_sandbox():
    from .sandbox import Sandbox

    sb = Sandbox()
    if not sb.docker_ok():
        raise RuntimeError("Docker is not running: start Docker Desktop (tests will need approval)")
    r = sb.self_test()
    if not r.ok:
        raise RuntimeError(r.output[-300:])
    return f"container ran in {r.seconds}s, no network"


def operator_checks():
    from .config import weather_cities
    from .operator import pc_health, weather

    h = pc_health()
    cities = weather_cities()
    w = weather(cities[:1]) if cities else []
    if w and "error" in w[0]:
        raise RuntimeError(f"weather: {w[0]['error']}")
    sky = f"{w[0]['city']} {w[0]['min_c']} to {w[0]['max_c']} °C" if w else "no city set"
    return f"CPU {h['cpu_percent']:.0f}%, memory {h['memory']['percent']:.0f}%, {sky}"


def tray_ready():
    from server.tray import icon_image

    from .reliability import task_installed

    icon_image()  # Pillow draws the icon
    return f"watchdog task: {'on' if task_installed() else 'off'}"


def voice_ready():
    import sounddevice as sd

    from .voice import Speaker

    voice_models()
    mic, out = sd.default.device
    if mic < 0 or out < 0:
        raise RuntimeError("no default microphone or speakers")
    start = time.perf_counter()
    Speaker().synthesize("Bonjour.", "fr")
    return f"models ok, mic + speakers found, voice in {time.perf_counter() - start:.1f}s"


def phone_access():
    from .phone import ntfy_topic, phone_url, tailscale_status

    ts = tailscale_status()  # optional: reported, not a failure
    state = "connected" if ts["online"] else "installed" if ts["installed"] else "not installed"
    url = "set" if phone_url() else "not set up"
    return f"Tailscale {state} · phone URL {url} · push {'on' if ntfy_topic() else 'off'}"


def skills_sandbox():
    """A tiny skill written here, tested and run in the skills' Docker sandbox; the
    sandbox must block the network."""
    from .config import project_path
    from .skills import SkillError, SkillRunner, check_code

    code = "def run(a: int, b: int) -> int:\n    return a + b\n"
    check_code(code)
    folder = project_path(load_config()["paths"]["memory_dir"]) / "skills" / "_health"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        (folder / "skill.py").write_text(code, encoding="utf-8")
        (folder / "test_skill.py").write_text("from skill import run\nassert run(2, 3) == 5\n")
        runner = SkillRunner()
        ok, out = runner.test(folder)
        if not ok:
            raise RuntimeError(f"test failed: {out[-200:]}")
        start = time.perf_counter()
        if runner.run(folder, {"a": 2, "b": 3}) != 5:
            raise RuntimeError("wrong result")
        seconds = time.perf_counter() - start
        (folder / "skill.py").write_text(
            "def run() -> str:\n    import socket\n"
            "    socket.create_connection(('1.1.1.1', 53), 3)\n    return 'net'\n"
        )
        try:
            runner.run(folder, {})
            raise RuntimeError("the network was reachable from a skill")
        except SkillError:
            pass
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    approved = len(list(folder.parent.glob("*/skill.py")))
    return f"test + run in {seconds:.1f}s, network blocked · {approved} approved skill(s)"


def finetune_ready():
    """Reported, not required: Kaggle key, the fine-tuned model in Ollama."""
    cfg = load_config()
    key = (Path.home() / ".kaggle" / "kaggle.json").is_file()
    have = {m.model for m in _client().list().models}
    name = cfg["finetune"]["ollama_name"]
    model = "in Ollama" if name in have else "not imported"
    in_use = " (in use)" if cfg["models"]["default"] == name else ""
    return f"Kaggle key {'found' if key else 'missing'} · {name} {model}{in_use}"


def mcp_server():
    """Vision's /mcp: refuses a request without the token, lists its tools with it."""
    import httpx
    from mcp.client import Client
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    from .mcp_server import server_token

    if not server_token():
        raise RuntimeError("no VISION_MCP_TOKEN: run `python vision.py mcp setup`")
    srv = load_config()["server"]
    url = f"http://{srv['host']}:{srv['port']}/mcp"
    try:
        refused = httpx.post(url, timeout=5).status_code
    except httpx.HTTPError as e:
        raise RuntimeError("Vision is not running (python vision.py tray)") from e
    if refused != 401:
        raise RuntimeError(f"a request without the token got {refused}, not 401")

    async def list_names():
        http = create_mcp_http_client(headers={"Authorization": f"Bearer {server_token()}"})
        async with Client(streamable_http_client(url, http_client=http), mode="legacy") as c:
            return [t.name for t in (await c.list_tools()).tools]

    return f"{len(asyncio.run(list_names()))} tools over HTTP, no token -> 401"


def mcp_connectors():
    """Each outside MCP server starts and lists its tools (Docker, npx)."""
    from .mcp_client import Connectors

    async def run():
        cs = Connectors()
        out = []
        try:
            for c in cs.items.values():
                await c.connect()
                free = sum(t["tier"] == 0 for t in c.status()["tools"])
                out.append(f"{c.name} {len(c.tools)} tools ({free} free)")
        finally:
            await cs.close()
        return " · ".join(out)

    return asyncio.run(run())


def github_watcher():
    import tempfile

    from .watcher import Watcher

    with tempfile.TemporaryDirectory() as tmp:  # a real check, in a throwaway database
        w = Watcher(tmp)
        w.poll()
        w.close()
    if w.last_error:
        raise RuntimeError(w.last_error)
    return f"gh as {w.login} · watching {', '.join(w.repo_names)}"


def cloud_grader():
    """Phase 21: the quiz passes its checks, and the best free cloud grader grades every
    anchor right (6 requests)."""
    from . import grader as gr
    from .router import Router

    qs = gr.load_quiz()
    bad = [q.id for q in qs if gr.check_question(q, qs)]
    if len(qs) < 30 or bad:
        raise RuntimeError(f"{len(qs)} questions, refused: {', '.join(bad) or 'none'}")
    g = gr.Grader(Router())
    entry = asyncio.run(g.pick())
    return f"{len(qs)} questions · {entry} graded {len(g.anchors)} anchors right"


# name, function, quick (run by Vision on its own)
CHECKS: list[tuple[str, Callable[[], str], bool]] = [
    ("Unit tests", unit_tests, False),
    ("Ollama server reachable", ollama_running, True),
    ("Required models present", models_present, True),
    ("Generation speed", generation_speed, False),
    ("Model running on GPU", gpu_used, False),
    ("Embeddings", embeddings, False),
    ("Tools registered", tools_ok, False),
    ("Agent end-to-end (tool calling)", agent_end_to_end, False),
    ("Web search", web_search, False),
    ("Web safety (no local addresses)", web_safety, False),
    ("Search API (Tavily)", search_api, False),
    *[
        (f"Cloud models: {n}", cloud_provider(n), False)
        for n, p in load_config()["providers"].items()
        if p["type"] != "ollama"
    ],
    ("Coder projects (git)", coder_projects, True),
    ("Docker running", docker_running, True),
    ("Docker sandbox", docker_sandbox, False),
    ("GitHub CLI logged in", gh_logged_in, True),
    ("Disk space", disk_space, True),
    ("Last backup", last_backup, True),
    ("Voice models", voice_models, True),
    ("PC health + weather", operator_checks, False),
    ("Tray app", tray_ready, False),
    ("Voice (models, mic, speakers)", voice_ready, False),
    ("Phone access", phone_access, False),
    ("Skills sandbox (Docker, no network)", skills_sandbox, False),
    ("Fine-tuned model", finetune_ready, False),
    ("MCP server (for other apps)", mcp_server, False),
    ("MCP connectors (GitHub, shared folder)", mcp_connectors, False),
    ("GitHub watcher (CI, issues, PRs)", github_watcher, False),
    ("Cloud grader (quiz + anchors)", cloud_grader, False),
]


def check(name: str, fn: Callable[[], str]) -> dict:
    start = time.perf_counter()
    try:
        detail, ok = fn() or "", True
    except Exception as e:
        detail, ok = str(e) or type(e).__name__, False
    return {
        "name": name,
        "ok": ok,
        "detail": detail[:300],
        "seconds": round(time.perf_counter() - start, 1),
    }


def run_checks(quick: bool = True, on_result: Callable[[dict], None] | None = None) -> list[dict]:
    """Run the quick checks (or all of them); each result is {name, ok, detail, seconds}."""
    results = []
    for name, fn, is_quick in CHECKS:
        if quick and not is_quick:
            continue
        results.append(check(name, fn))
        if on_result:
            on_result(results[-1])
    return results
