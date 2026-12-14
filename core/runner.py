"""Run a project Vision built, or say how to (decided in code).

- "how do I run / test it?" → the exact commands, from what the build recorded;
- "run it for me / see it in action" → after an approval card, the project starts in Docker
  on its test image (its packages are already installed, nothing new is downloaded). A web
  app is reachable only from this PC (127.0.0.1); it stops by itself after 30 minutes, or with
  "Stop it". A command-line app runs once, without network, and its output is shown.
"""

from __future__ import annotations

import asyncio
import re
import socket
import subprocess
import time
import urllib.request
from dataclasses import dataclass

from .logger import log_event
from .projects import Project, built_projects, load_projects
from .sandbox import Sandbox, tail

# about "it" / "the app" (or a project's name, checked in code): "how do I use pandas?" is not
OBJECT = r"(?:it|this|that|the (?:app|project|site|website|bot|server|game|tests?))"
RUN_ASK = re.compile(
    rf"\bhow (?:do|can|should|would|to) (?:i |we |you )?(?:run|test|start|launch|use|try|open|"
    rf"see)\s+{OBJECT}\b"
    r"|\bcomment (?:je |on |tu )?(?:peux |dois |puis-je )?(?:le |la |l'|les )"
    r"(?:lance|lancer|teste|tester|utilise|utiliser|démarre|démarrer|ouvre|ouvrir|essayer)\b",
    re.IGNORECASE,
)
RUN_DO = re.compile(
    r"\b(?:run|start|launch|open)\s+(?:it|this|that|the (?:app|project|site|website|bot|server))"
    r"(?!\s+tests?)\b|\bsee it (?:in action|running|work)|\bshow (?:it to )?me (?:it|the app)\b"
    r"|\blance[- ]le\b|\bdémarre[- ]le\b|\bmontre[- ]le\b|\bfais[- ]le (?:tourner|marcher)\b"
    r"|^\W*(?:run it for me|lance-le pour moi)\W*$",
    re.IGNORECASE,
)
STOP = re.compile(r"^\W*(?:stop(?: it| the app)?|arrête(?:[- ]le)?|stoppe(?:[- ]le)?)\W*$", re.I)
RUN_SECONDS = 30 * 60  # a running app stops by itself after this
READY_SECONDS = 60  # waiting for a web app to answer
# web frameworks: (port inside the container, how to start it so the port can be reached)
WEB = {
    "flask": 5000,
    "fastapi": 8000,
    "uvicorn": 8000,
    "django": 8000,
    "streamlit": 8501,
    "express": 3000,
}

TEXT = {
    "en": {
        "how": "How to run **{name}** yourself (in PowerShell):",
        "tests": "Its tests",
        "open": "then open {url}",
        "button": "Run it for me",
        "stop": "Stop it",
        "declined": "Not started (you declined).",
        "no_docker": "Docker is off, so I can't run it for you. Start Docker Desktop, or run it "
        "yourself:",
        "running": "**{name}** is running: open {url} (only this PC can reach it). It stops by "
        "itself in 30 minutes, or say “stop it”.",
        "failed": "**{name}** didn't start. Its last output:\n```\n{out}\n```",
        "ran": "**{name}** ran in Docker (`{command}`, {seconds} s):\n```\n{out}\n```",
        "stopped": "Stopped **{name}**.",
        "nothing": "Nothing of yours is running.",
        "placeholders": "Its command needs your own values (`{command}`), so here is how to run "
        "it yourself:",
    },
    "fr": {
        "how": "Pour lancer **{name}** toi-même (dans PowerShell) :",
        "tests": "Ses tests",
        "open": "puis ouvre {url}",
        "button": "Lance-le pour moi",
        "stop": "Arrête-le",
        "declined": "Pas lancé (tu as refusé).",
        "no_docker": "Docker est arrêté, je ne peux pas le lancer pour toi. Démarre Docker "
        "Desktop, ou lance-le toi-même :",
        "running": "**{name}** tourne : ouvre {url} (seul ce PC peut y accéder). Il s'arrête "
        "tout seul dans 30 minutes, ou dis « arrête-le ».",
        "failed": "**{name}** n'a pas démarré. Sa dernière sortie :\n```\n{out}\n```",
        "ran": "**{name}** a tourné dans Docker (`{command}`, {seconds} s) :\n```\n{out}\n```",
        "stopped": "**{name}** est arrêté.",
        "nothing": "Rien de ton côté ne tourne.",
        "placeholders": "Sa commande demande tes propres valeurs (`{command}`), voici donc comment "
        "le lancer toi-même :",
    },
}


@dataclass
class RunPlan:
    command: str  # what runs in the container
    port: int = 0  # inside the container; 0: a command-line app (runs once)


def run_info(name: str) -> dict:
    """What the build recorded about a project (run command, packages, language)."""
    return built_projects().get(name, {})


def run_plan(info: dict) -> RunPlan | None:
    """How to start a built project in Docker, decided in code from its packages; None when
    there is no run command."""
    command = str(info.get("run_command", "")).strip()
    if not command:
        return None
    packages = " ".join(info.get("packages", [])).lower()
    framework = next((f for f in WEB if re.search(rf"\b{f}\b", packages)), None)
    if framework is None:
        return RunPlan(command)
    port = WEB[framework]
    if framework == "flask":  # app.run() listens on 127.0.0.1 only: unreachable from outside
        module = re.search(r"([\w/]+)\.py\b", command)
        if module:
            command = f"flask --app {module.group(1)} run --host 0.0.0.0 --port {port}"
    elif framework in ("fastapi", "uvicorn") and "--host" not in command:
        command += f" --host 0.0.0.0 --port {port}"
    elif framework == "streamlit" and "--server.address" not in command:
        command += f" --server.address 0.0.0.0 --server.port {port} --server.headless true"
    elif framework == "django" and "runserver" in command:
        command = re.sub(r"runserver.*$", f"runserver 0.0.0.0:{port}", command)
    return RunPlan(command, port)


def instructions(project: Project, info: dict, lang: str) -> str:
    """The commands to run it yourself (PowerShell)."""
    t = TEXT[lang]
    command = info.get("run_command", "")
    lines = [f'cd "{project.path}"']
    if info.get("language") == "javascript":
        lines.append("npm install")
    else:
        lines += [
            "python -m venv .venv",
            r".venv\Scripts\Activate.ps1",
            "pip install -r requirements.txt",
        ]
    plan = run_plan(info)
    if command:
        lines.append(command)
    text = t["how"].format(name=project.name) + "\n```powershell\n" + "\n".join(lines) + "\n```"
    if plan and plan.port:
        text += "\n" + t["open"].format(url=f"http://127.0.0.1:{plan.port}")
    return text + f"\n\n{t['tests']}: `{project.test_command}`"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _docker(args: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)  # fmt: skip


def answers(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2):
            return True
    except urllib.error.HTTPError:
        return True  # it answered, even if with an error page
    except OSError:
        return False


class Runner:
    def __init__(self, sandbox: Sandbox | None = None):
        self.sandbox = sandbox or Sandbox()
        self.running: dict[str, dict] = {}  # conversation id -> {project, container, url}

    async def turn(
        self, conversation_id: str, text: str, earlier: list[str], approve, lang: str
    ) -> tuple[str, list[str]] | None:
        """(reply, buttons) for "how do I run it" / "run it" / "stop it"; None otherwise."""
        t = TEXT[lang]
        if STOP.search(text) and conversation_id in self.running:
            return await asyncio.to_thread(self.stop, conversation_id, lang), []
        asking, doing = bool(RUN_ASK.search(text)), bool(RUN_DO.search(text))
        if not (asking or doing):
            return None
        from .projects import pick_project  # the project named here, or earlier in the chat

        name = pick_project(text, earlier)
        info = run_info(name) if name else {}
        if not info.get("run_command"):  # not a project Vision built: answered as before
            return None
        project = load_projects()[name]
        how = instructions(project, info, lang)
        if asking:  # "how do I run it?" explains, even if it also says "run the app"
            return how, [t["button"]]
        if not await asyncio.to_thread(self.sandbox.docker_ok):
            return f"{t['no_docker']}\n\n{how}", []
        plan = run_plan(info)
        if "<" in plan.command or "{" in plan.command:  # "python cli.py <value> <unit>"
            return f"{t['placeholders'].format(command=plan.command)}\n\n{how}", []
        details = {"project": name, "command": plan.command, "folder": str(project.path),
                   "where": "Docker, on its test image" + (", port on 127.0.0.1 only"
                   if plan.port else ", no network")}  # fmt: skip
        if not await approve("run_project", details):
            return t["declined"], []
        return await self.start(conversation_id, project, plan, lang)

    async def start(self, conversation_id: str, project: Project, plan: RunPlan, lang: str):
        t = TEXT[lang]
        image = await asyncio.to_thread(
            self.sandbox.image_for, project.path, project.name, project.base_image
        )
        name = f"vision-run-{project.name}"
        limits = ["--memory", "1g", "--cpus", "1", "--pids-limit", "256",
                  "--security-opt", "no-new-privileges"]  # fmt: skip
        mount = ["-v", f"{project.path}:/work", "-w", "/work"]
        if not plan.port:  # a command-line app: once, no network, output shown
            start = time.perf_counter()
            r = await asyncio.to_thread(_docker, ["run", "--rm", "--network", "none", *limits,
                                        *mount, image, "sh", "-c", plan.command], 120)  # fmt: skip
            seconds = round(time.perf_counter() - start, 1)
            log_event("project_ran", project=project.name, exit=r.returncode, seconds=seconds)
            out = tail((r.stdout + r.stderr).strip() or "(no output)", 1500)
            return t["ran"].format(name=project.name, command=plan.command, seconds=seconds,
                                   out=out), []  # fmt: skip
        await asyncio.to_thread(_docker, ["rm", "-f", name], 60)
        port = free_port()
        cmd = ["run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:{plan.port}", *limits,
               "-e", f"PORT={plan.port}", "-e", "HOST=0.0.0.0", *mount, image, "sh", "-c",
               f"timeout {RUN_SECONDS} {plan.command}"]  # fmt: skip
        r = await asyncio.to_thread(_docker, cmd, 120)
        url = f"http://127.0.0.1:{port}"
        if r.returncode == 0:
            deadline = time.monotonic() + READY_SECONDS
            while time.monotonic() < deadline:
                if await asyncio.to_thread(answers, url):
                    self.running[conversation_id] = {"project": project.name, "container": name}
                    log_event("project_running", project=project.name, port=port)
                    return t["running"].format(name=project.name, url=url), [t["stop"]]
                if _docker(["inspect", "-f", "{{.State.Running}}", name], 30).stdout.strip() != (
                    "true"
                ):
                    break
                await asyncio.sleep(1)
        logs = await asyncio.to_thread(_docker, ["logs", "--tail", "30", name], 30)
        await asyncio.to_thread(_docker, ["rm", "-f", name], 60)
        out = tail((logs.stdout + logs.stderr + r.stderr).strip() or "(no output)", 1500)
        log_event("project_run_failed", project=project.name)
        return t["failed"].format(name=project.name, out=out), []

    def stop(self, conversation_id: str, lang: str) -> str:
        run = self.running.pop(conversation_id, None)
        if run is None:
            return TEXT[lang]["nothing"]
        _docker(["rm", "-f", run["container"]], 60)
        log_event("project_stopped", project=run["project"])
        return TEXT[lang]["stopped"].format(name=run["project"])
