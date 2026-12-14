"""Running a project Vision built, which project a chat is about, and merging locally."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from core import runner as r
from core.coder import Coder, CodeTasks
from core.config import load_config
from core.projects import CodeWorkspace, Project, pick_project, register_project
from core.safety import SafetyError


def run(coro):
    return asyncio.run(coro)


FLASK = {"path": ".", "test_command": "pytest", "run_command": "python app.py",
         "language": "python", "packages": ["flask", "pytest"]}  # fmt: skip


# ---------- which project ----------
def test_project_from_the_message_or_the_conversation():
    register_project("birthday-counter", {"path": "."})
    assert pick_project("how do I test birthday-counter?") == "birthday-counter"
    earlier = ["build me a birthday app", "**birthday-counter** is created in …"]
    assert pick_project("how do i test it?", earlier) == "birthday-counter"
    assert pick_project("how do i test it?", ["hello"]) is None  # the default project
    assert pick_project("In local-agents, where is X?", earlier) == "local-agents"


# ---------- decided in code ----------
@pytest.mark.parametrize(
    ("text", "ask", "do"),
    [
        ("how do i test it?", True, False),
        ("how can I run the app", True, True),  # asking wins: instructions
        ("comment je le lance ?", True, False),
        ("can you run it for me?", False, True),
        ("i just want to see it in action", False, True),
        ("Run it for me", False, True),
        ("lance-le pour moi", False, True),
        ("how do I use pandas?", False, False),
        ("run the tests in local-agents", False, False),
    ],
)
def test_run_triggers(text, ask, do):
    assert bool(r.RUN_ASK.search(text)) == ask and bool(r.RUN_DO.search(text)) == do


def test_run_plan_makes_web_apps_reachable():
    assert r.run_plan(FLASK) == r.RunPlan("flask --app app run --host 0.0.0.0 --port 5000", 5000)
    api = {**FLASK, "packages": ["fastapi", "uvicorn"], "run_command": "uvicorn main:app"}
    assert r.run_plan(api).command == "uvicorn main:app --host 0.0.0.0 --port 8000"
    cli = {**FLASK, "packages": ["pytest"], "run_command": "python cli.py 10 c f"}
    assert r.run_plan(cli) == r.RunPlan("python cli.py 10 c f", 0)
    assert r.run_plan({}) is None


def test_instructions_are_exact_commands():
    project = Project("birthday-counter", Path("C:/P/birthday-counter"), "pytest", "main")
    text = r.instructions(project, FLASK, "en")
    assert "pip install -r requirements.txt" in text and "python app.py" in text
    assert "http://127.0.0.1:5000" in text and "`pytest`" in text
    js = r.instructions(project, {**FLASK, "language": "javascript"}, "fr")
    assert "npm install" in js and "Pour lancer" in js


# ---------- the conversation ----------
class FakeSandbox:
    def docker_ok(self):
        return True

    def image_for(self, path, name, base_image=""):
        return "img"


def test_how_to_run_then_run_it_after_approval(monkeypatch):
    register_project("birthday-counter", FLASK)
    runner = r.Runner(FakeSandbox())
    earlier = ["**birthday-counter** is created"]
    asked = []

    async def approve(action, details):
        asked.append((action, details))
        return len(asked) > 1  # declined once, then approved

    reply, choices = run(runner.turn("c", "how do i test it?", earlier, approve, "en"))
    assert "pip install" in reply and choices == ["Run it for me"] and not asked
    assert run(runner.turn("c", "Run it for me", earlier, approve, "en"))[0].startswith("Not")
    calls = []

    def docker(args, timeout=120):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "true", "")

    monkeypatch.setattr(r, "_docker", docker)
    monkeypatch.setattr(r, "answers", lambda url: True)
    reply, choices = run(runner.turn("c", "can you run it for me?", earlier, approve, "en"))
    assert asked[1][0] == "run_project" and "127.0.0.1 only" in asked[1][1]["where"]
    assert "is running: open http://127.0.0.1:" in reply and choices == ["Stop it"]
    started = next(a for a in calls if a[:2] == ["run", "-d"])
    assert any(x.startswith("127.0.0.1:") and x.endswith(":5000") for x in started)
    assert started[-1].startswith("timeout 1800 flask --app app run --host 0.0.0.0")
    assert (
        run(runner.turn("c", "stop it", earlier, approve, "en"))[0]
        == "Stopped **birthday-counter**."
    )
    assert ["rm", "-f", "vision-run-birthday-counter"] in calls


def test_not_a_built_project_is_answered_as_before():
    runner = r.Runner(FakeSandbox())

    async def approve(action, details):
        raise AssertionError("no card")

    assert (
        run(runner.turn("c", "In local-agents, how do I run the tests?", [], approve, "en")) is None
    )
    assert run(runner.turn("c", "how do I use pandas?", ["x"], approve, "en")) is None


# ---------- merge into main (no remote) ----------
def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_merge_into_main_for_a_project_without_remote(tmp_path, monkeypatch):
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "T")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    monkeypatch.setitem(load_config()["coder"], "worktrees_dir", str(tmp_path / "wt"))
    project = Project("proj", root, "pytest", "main")
    monkeypatch.setattr("core.coder.get_project", lambda name=None: project)
    monkeypatch.setattr("core.projects.get_project", lambda name=None: project)
    coder = Coder(None, CodeTasks(tmp_path))
    ws = CodeWorkspace.create(project, "change x", "t1")
    (ws.path / "a.py").write_text("x = 2\n", encoding="utf-8")
    git(ws.path, "commit", "-qam", "x is 2")
    coder.tasks.create("proj", "change x", ws, "t1")
    coder.tasks.update("t1", status="ready")
    (root / "a.py").write_text("x = 9\n", encoding="utf-8")  # uncommitted: refused
    with pytest.raises(SafetyError, match="uncommitted"):
        coder.merge("t1")
    git(root, "checkout", "--", "a.py")
    assert coder.merge("t1") == "Merged into main of proj."
    assert (root / "a.py").read_text(encoding="utf-8") == "x = 2\n"
    assert coder.tasks.get("t1")["status"] == "merged" and not ws.path.exists()
