"""Checks the whole foundation. Run:  .venv\\Scripts\\python healthcheck.py"""

import asyncio
import subprocess
import sys
import time

import ollama

import tools  # noqa: F401  (registers tools)
from core.agent import Agent, RunContext
from core.config import load_config, workspace_dir
from core.router import Router
from core.tools import REGISTRY

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

results = []


def check(name, fn):
    try:
        detail = fn()
        results.append(True)
        print(f"  [OK]   {name}" + (f" - {detail}" if detail else ""))
    except Exception as e:
        results.append(False)
        print(f"  [FAIL] {name} - {e}")


cfg = load_config()
client = ollama.Client(host=cfg["ollama"]["host"], timeout=cfg["ollama"]["timeout_seconds"])


def ollama_running():
    return f"{len(client.list().models)} model(s) installed"


def models_present():
    have = {m.model for m in client.list().models}
    want = [cfg["models"]["default"], cfg["models"]["embedding"]]
    missing = [w for w in want if not any(h == w or h.startswith(w + ":") for h in have)]
    if missing:
        raise RuntimeError(f"missing {missing} - run: ollama pull <name>")
    return ", ".join(want)


def generation_speed():
    r = client.generate(
        model=cfg["models"]["default"],
        options={"num_ctx": cfg["ollama"].get("num_ctx", 4096)},
        prompt="Count from 1 to 30 separated by commas.",
    )
    tps = r.eval_count / (r.eval_duration / 1e9)
    return f"{tps:.1f} tokens/sec"


def gpu_used():
    loaded = client.ps().models
    m = next(m for m in loaded if m.model.startswith(cfg["models"]["default"]))
    pct = 100 * m.size_vram / m.size if m.size else 0
    if pct < 50:
        raise RuntimeError(f"only {pct:.0f}% of model on GPU - running mostly on CPU")
    return f"{pct:.0f}% of model in GPU memory"


def embeddings():
    # same settings as Vision's memory: on the CPU, so the GPU stays free for chat
    options = {"num_gpu": 0} if cfg["models"].get("embed_on_cpu", True) else None
    t = time.perf_counter()
    v = client.embed(model=cfg["models"]["embedding"], input=["hello"], options=options)
    return f"vector size {len(v.embeddings[0])}, {1000 * (time.perf_counter() - t):.0f} ms"


def tools_ok():
    return ", ".join(sorted(REGISTRY))


def agent_end_to_end():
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


def unit_tests():
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests"], capture_output=True, text=True
    )
    if r.returncode:
        raise RuntimeError(r.stdout.strip().splitlines()[-1])
    return r.stdout.strip().splitlines()[-1]


def web_search():
    from core.web import WebClient

    t = time.perf_counter()
    hits = WebClient().search("Python programming language", n=3)
    if not hits:
        raise RuntimeError("no search backend returned results (offline or rate-limited?)")
    return f"{len(hits)} results in {time.perf_counter() - t:.1f}s"


def web_safety():
    from core.web import BlockedURL, check_url

    for url in ("http://127.0.0.1:11434/api/tags", "http://localhost:8765/", "file:///C:/"):
        try:
            check_url(url)
        except BlockedURL:
            continue
        raise RuntimeError(f"{url} was NOT blocked")
    return "local and file addresses blocked"


def coder_projects():
    from core.projects import load_projects, run_git

    projects = load_projects()
    if not projects:
        raise RuntimeError("no projects enabled (coder.projects in config.yaml)")
    for p in projects.values():
        run_git(p.path, "rev-parse", "--verify", p.base_branch)  # repo + base branch exist
    return ", ".join(projects)


def docker_sandbox():
    from core.sandbox import Sandbox

    sb = Sandbox()
    if not sb.docker_ok():
        raise RuntimeError("Docker is not running: start Docker Desktop (tests will need approval)")
    r = sb.self_test()
    if not r.ok:
        raise RuntimeError(r.output[-300:])
    return f"container ran in {r.seconds}s, no network"


def operator_checks():
    from core.config import weather_cities
    from core.operator import pc_health, weather

    h = pc_health()
    cities = weather_cities()
    w = weather(cities[:1]) if cities else []
    if w and "error" in w[0]:
        raise RuntimeError(f"weather: {w[0]['error']}")
    sky = f"{w[0]['city']} {w[0]['min_c']} to {w[0]['max_c']} °C" if w else "no city set"
    return f"CPU {h['cpu_percent']:.0f}%, memory {h['memory']['percent']:.0f}%, {sky}"


def tray_ready():
    from server.tray import autostart_enabled, icon_image

    icon_image()  # Pillow draws the icon
    return f"start at login: {'on' if autostart_enabled() else 'off'}"


def voice_ready():
    import sounddevice as sd

    from core.voice import Speaker, Transcriber, models_dir

    vcfg = cfg["voice"]
    needed = [Transcriber().path, *(models_dir() / d for d in vcfg["wake_models"])]
    needed += list(Speaker().paths.values())
    missing = [p.name for p in needed if not p.exists()]
    if missing:
        raise RuntimeError(f"missing voice models: {missing}")
    mic, out = sd.default.device
    if mic < 0 or out < 0:
        raise RuntimeError("no default microphone or speakers")
    start = time.perf_counter()
    Speaker().synthesize("Bonjour.", "fr")
    return f"models ok, mic + speakers found, voice in {time.perf_counter() - start:.1f}s"


def phone_access():
    from core.phone import ntfy_topic, phone_url, tailscale_status

    ts = tailscale_status()  # optional: reported, not a failure
    state = "connected" if ts["online"] else "installed" if ts["installed"] else "not installed"
    url = "set" if phone_url() else "not set up"
    return f"Tailscale {state} · phone URL {url} · push {'on' if ntfy_topic() else 'off'}"


def skills_sandbox():
    """A tiny skill written here, tested and run in the skills' Docker sandbox; the
    sandbox must block the network."""
    import shutil

    from core.config import project_path
    from core.skills import SkillError, SkillRunner, check_code

    code = "def run(a: int, b: int) -> int:\n    return a + b\n"
    check_code(code)
    folder = project_path(cfg["paths"]["memory_dir"]) / "skills" / "_health"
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
    from pathlib import Path

    key = (Path.home() / ".kaggle" / "kaggle.json").is_file()
    have = {m.model for m in client.list().models}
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

    from core.mcp_server import server_token

    if not server_token():
        raise RuntimeError("no VISION_MCP_TOKEN: run `python vision.py mcp setup`")
    url = f"http://{cfg['server']['host']}:{cfg['server']['port']}/mcp"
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
    from core.mcp_client import Connectors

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

    from core.watcher import Watcher

    with tempfile.TemporaryDirectory() as tmp:  # a real check, in a throwaway database
        w = Watcher(tmp)
        w.poll()
        w.close()
    if w.last_error:
        raise RuntimeError(f"{w.last_error} (is gh logged in? run: gh auth login)")
    return f"gh logged in as {w.login} · watching {', '.join(w.repo_names)}"


print("Vision - health check\n")
check("Unit tests", unit_tests)
check("Ollama server reachable", ollama_running)
check("Required models present", models_present)
check("Generation speed", generation_speed)
check("Model running on GPU", gpu_used)
check("Embeddings", embeddings)
check("Tools registered", tools_ok)
check("Agent end-to-end (tool calling)", agent_end_to_end)
check("Web search", web_search)
check("Web safety (no local addresses)", web_safety)
check("Coder projects (git)", coder_projects)
check("Docker sandbox", docker_sandbox)
check("PC health + weather", operator_checks)
check("Tray app", tray_ready)
check("Voice (models, mic, speakers)", voice_ready)
check("Phone access", phone_access)
check("Skills sandbox (Docker, no network)", skills_sandbox)
check("Fine-tuned model", finetune_ready)
check("MCP server (for other apps)", mcp_server)
check("MCP connectors (GitHub, shared folder)", mcp_connectors)
check("GitHub watcher (gh CLI)", github_watcher)

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
