"""Phase 18: new projects from Chat (interview, plan, build), and asking when unclear."""

import asyncio
import json
import subprocess

import pytest
from conftest import FakeRouter, say

from core import builder as b
from core.coder import Coder, CodeTasks
from core.orchestrator import Vision
from core.projects import Project, load_projects
from core.sandbox import RunResult, Sandbox


def run(coro):
    return asyncio.run(coro)


QUESTIONS = json.dumps(
    {
        "name": "rasa-demo",
        "questions": [
            {"question": "What should the bot talk about?", "choices": ["Weather", "Jokes"]},
            {"question": "Your Rasa level?", "choices": ["New", "Some"]},
            {"question": "One choice only", "choices": ["x"]},  # dropped: under 2 choices
        ],
    }
)
PLAN = json.dumps(
    {
        "summary": "A tiny Rasa bot that tells jokes.",
        "language": "python",
        "base_image": "python:3.10-slim",
        "packages": ["rasa==3.6.20"],
        "files": [
            {"path": "bot.py", "purpose": "the bot"},
            {"path": "tests/test_bot.py", "purpose": "tests"},
            {"path": "requirements.txt", "purpose": "written by code instead"},
        ],
        "test_command": "python -m pytest -q",
        "run_command": "python bot.py",
    }
)


# ---------- decided in code ----------
@pytest.mark.parametrize(
    "text",
    [
        "i want to build a simple rasa project to better understand how it works",
        "Build me a website for my recipes",
        "je veux créer une petite application de notes",
        "can you make a small game in Python?",
        "build me a small flask web page that shows how many days until my next birthday",
        "make me a birthday counter",
        "crée une page qui compte les jours",
    ],
)
def test_new_project_requests(text):
    assert b.wants_new_project(text)


@pytest.mark.parametrize(
    "text",
    [
        "make a tool that converts Celsius to Fahrenheit",  # a skill
        "In local-agents, add a test for the router project list",  # an existing project
        "what is a project manager?",
        "how do I build a Python package?",
    ],
)
def test_not_new_project_requests(text):
    assert not b.wants_new_project(text)


def test_plan_is_checked_in_code():
    plan = b.check_plan(json.loads(PLAN))
    assert [f["path"] for f in plan["files"]] == ["bot.py", "tests/test_bot.py"]
    assert plan["base_image"] == "python:3.10-slim" and "pytest" in plan["packages"]
    odd = {**json.loads(PLAN), "base_image": "evil/image:latest"}
    assert b.check_plan(odd)["base_image"] == "python:3.12-slim"  # unknown image: the default
    nested = {**json.loads(PLAN), "run_command": "cd Desktop\\Projects\\demo && python app.py",
              "test_command": "cd demo; pytest -q",
              "files": [{"path": "demo/app.py", "purpose": "app"},
                        {"path": "demo/test_app.py", "purpose": "tests"}]}  # fmt: skip
    clean = b.check_plan(nested, "demo")
    assert [f["path"] for f in clean["files"]] == ["app.py", "test_app.py"]
    assert (clean["run_command"], clean["test_command"]) == ("python app.py", "pytest -q")
    for bad in (
        {"language": "cobol"},
        {"packages": ["rasa; rm -rf /"]},
        {"files": [{"path": "../outside.py", "purpose": ""}, {"path": "t_test.py"}]},
        {"files": [{"path": "a.py", "purpose": ""}, {"path": "b.py", "purpose": ""}]},  # no test
    ):
        with pytest.raises(ValueError):
            b.check_plan({**json.loads(PLAN), **bad})


def test_dependency_files_and_file_content():
    js = b.check_plan({**json.loads(PLAN), "language": "javascript", "base_image": "node:22-slim",
                       "packages": ["jest@29", "express"], "test_command": "npm test"})  # fmt: skip
    files = b.dependency_files(js, "web-demo")
    package = json.loads(files["package.json"])
    assert package["dependencies"] == {"jest": "29", "express": "*"}
    assert package["scripts"]["test"] == "jest" and files[".gitignore"] == "node_modules/\n"
    assert b.file_content("```python\nprint(1)\n```") == "print(1)\n"
    assert b.file_content("print(2)") == "print(2)\n"


def test_node_projects_get_their_own_image_recipe(monkeypatch, tmp_path):
    (tmp_path / "package.json").write_text('{"name": "x"}', encoding="utf-8")
    built = {}

    class R:
        returncode = 1  # "not built yet", then the build itself succeeds
        stderr = ""

    def fake_run(cmd, timeout, cwd=None, stdin=None):
        if cmd[:2] == ["docker", "build"]:
            built["dockerfile"] = stdin
            R.returncode = 0
        return R

    monkeypatch.setattr("core.sandbox._run", fake_run)
    tag = Sandbox().image_for(tmp_path, "web-demo", "node:22-slim")
    assert tag.startswith("vision-sandbox-web-demo:")
    assert built["dockerfile"].startswith("FROM node:22-slim")
    assert "npm install" in built["dockerfile"] and "pip install" not in built["dockerfile"]


# ---------- the interview ----------
def make_builder(store, script, cloud=True):
    router = FakeRouter([say(s) for s in script])
    router.cloud = cloud
    builder = b.Builder(router, coder=None, drafts=b.Drafts(store.base_dir), store=store)
    return builder, router


def test_interview_asks_model_questions_then_name_and_privacy(store):
    builder, router = make_builder(store, [QUESTIONS, PLAN])
    reply, choices = run(builder.turn("c1", "build me a simple rasa project", cloud_ok=True))
    assert "4" in reply and "What should the bot talk about?" in reply
    assert choices == ["Weather", "Jokes", "You decide"]
    assert router.calls[0]["allow_cloud"] is True  # not personal: a free cloud model asks
    assert run(builder.turn("c1", "Jokes", True))[0] == "Your Rasa level?"
    reply, choices = run(builder.turn("c1", "I'm new to it", True))  # own words are fine
    assert "called" in reply and choices == ["rasa-demo", "You decide"]
    reply, choices = run(builder.turn("c1", "You decide", True))
    assert "Public or private" in reply and choices == ["Public", "Private"]
    reply, choices = run(builder.turn("c1", "Public", True))
    assert "**rasa-demo**" in reply and "python:3.10-slim" in reply and "free cloud" in reply
    assert choices == ["Build it", "Change something", "Cancel"]
    plan_call = router.calls[1]
    assert "Jokes" in plan_call["messages"][0]["content"] and plan_call["allow_cloud"] is True
    assert run(builder.turn("c1", "Change something", True)) == ("What should change?", [])
    assert run(builder.turn("c1", "Cancel", True))[0].startswith("Cancelled")
    assert run(builder.turn("c1", "hello", True)) is None  # the draft is closed


def test_private_or_personal_project_stays_local_and_french(store):
    builder, router = make_builder(store, ["not json", PLAN], cloud=False)
    reply, choices = run(builder.turn("c2", "je veux créer un petit jeu", cloud_ok=False))
    assert "Que doit-il faire" in reply and choices == ["À toi de voir"]  # the model failed
    assert router.calls[0]["allow_cloud"] is False
    run(builder.turn("c2", "un jeu de devinettes", False))
    reply, _ = run(builder.turn("c2", "devinette", False))  # the name; no public question
    assert "**devinette**" in reply and "ce PC seulement" in reply
    assert router.calls[1]["allow_cloud"] is False


# ---------- the build ----------
class FakeCoder:
    """Test results in order (True: pass); records fix tasks."""

    def __init__(self, results):
        self.results, self.fixed = list(results), []

    async def run_tests(self, ws, emit, approve):
        assert approve is None  # never on this PC: Docker only
        ok = self.results.pop(0)
        return RunResult("python -m pytest -q", 0 if ok else 1, "E assert 1 == 2", 1.0, "docker")

    async def fix(self, task, project, emit, approve, allow_cloud):
        self.fixed.append((project, allow_cloud))
        return {"status": "done", "branch": "vision/make-the-tests-pass"}


def git_identity(monkeypatch):
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "T")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")


REPAIR = "=== bot.py ===\nprint('fixed')\n=== end ===\n=== ../evil.py ===\nx\n=== end ==="


@pytest.mark.parametrize(
    ("results", "repairs", "fix_task"),
    [([True], 0, False), ([False, True], 1, False), ([False, False, False], 2, True)],
)
def test_build_writes_tests_repairs_commits_registers(
    store, tmp_path, monkeypatch, results, repairs, fix_task
):
    git_identity(monkeypatch)
    monkeypatch.setattr(b, "projects_dir", lambda: tmp_path / "Projects")
    files = ["```python\nprint('hi')\n```", "def test_x():\n    pass\n"]
    builder, router = make_builder(store, [QUESTIONS, PLAN, *files, *[REPAIR] * repairs])
    builder.coder = FakeCoder(results)
    notes = []
    builder.notify = lambda title, body: notes.append((title, body))
    cid = store.create_conversation("p")["id"]
    run(builder.turn(cid, "build me a simple rasa project", True))
    for answer in ("Jokes", "New", "You decide", "Public"):
        run(builder.turn(cid, answer, True))

    async def go():
        reply, _ = await builder.turn(cid, "Build it", True)
        assert reply.startswith("Building **rasa-demo**")
        assert "Still building" in (await builder.turn(cid, "how is it going?", True))[0]
        assert builder.status(cid)["building"] and builder.status(cid)["name"] == "rasa-demo"
        await builder.jobs[cid]
        assert builder.status(cid) == {"building": False}

    run(go())
    folder = tmp_path / "Projects" / "rasa-demo"
    bot = (folder / "bot.py").read_text(encoding="utf-8")
    assert bot == ("print('fixed')\n" if repairs else "print('hi')\n")
    assert not (tmp_path / "Projects" / "evil.py").exists()  # only the plan's files change
    assert (folder / "requirements.txt").read_text(encoding="utf-8") == "rasa==3.6.20\npytest\n"
    log = subprocess.run(["git", "log", "--oneline"], cwd=folder, capture_output=True, text=True)
    assert (
        "First version" in log.stdout
        and "--- bot.py ---" in router.calls[3]["messages"][0]["content"]
    )  # the test file is written seeing bot.py whole
    project = load_projects()["rasa-demo"]
    assert project.cloud and project.base_image == "python:3.10-slim"
    assert all(c["allow_cloud"] and c["profile"] == "code" for c in router.calls[2:])
    done = store.get_messages(cid)[-1]
    assert "pip install -r requirements.txt" in done["content"]  # how to run it, always
    assert done["meta"]["choices"] == ["Run it for me"]
    row = builder.drafts._one("SELECT data FROM project_drafts WHERE conversation_id = ?", (cid,))
    steps = [s["step"] for s in json.loads(row["data"])["steps"]]
    assert steps[0].startswith("writing bot.py") and "running the tests" in steps[2]
    last = done["content"]
    assert ("tests pass" in last) != fix_task and notes[0][0] == "Project rasa-demo"
    assert builder.coder.fixed == ([("rasa-demo", True)] if fix_task else [])


def test_build_refuses_an_existing_folder(store, tmp_path, monkeypatch):
    monkeypatch.setattr(b, "projects_dir", lambda: tmp_path)
    (tmp_path / "rasa-demo").mkdir()
    builder, _ = make_builder(store, [QUESTIONS, PLAN])
    run(builder.turn("c3", "build me a simple rasa project", True))
    for answer in ("Jokes", "New", "You decide", "Public"):
        run(builder.turn("c3", answer, True))
    reply, _ = run(builder.turn("c3", "Build it", True))
    assert "already a folder" in reply and not builder.jobs


def test_chat_starts_the_interview_with_buttons(store):
    router = FakeRouter([say(QUESTIONS)])
    router.cloud = True
    events = []

    async def emit(e):
        events.append(e)

    vision = Vision(store, router=router)
    cid = store.create_conversation("p")["id"]
    run(vision.handle(cid, "i want to build a simple rasa project, interview me", emit))
    answer = next(e for e in events if e["type"] == "answer")
    assert answer["choices"] == ["Weather", "Jokes", "You decide"]
    assert store.get_messages(cid)[-1]["meta"]["choices"] == answer["choices"]


# ---------- ask when unclear ----------
def clarify_coder(tmp_path, script):
    router = FakeRouter([say(s) for s in script])
    coder = Coder(router, CodeTasks(tmp_path))
    project = Project("proj", tmp_path, "python -m pytest -q", "main")
    return coder, router, project


def test_new_project_typed_as_a_change_is_sent_to_chat(tmp_path):
    coder, router, project = clarify_coder(tmp_path, [])
    question = run(coder.clarify("i want to build a simple rasa project", project, _emit, False))
    assert "new project" in question and not router.calls  # decided in code


def test_vague_change_gets_a_question_and_no_task(tmp_path, monkeypatch):
    coder, _, project = clarify_coder(
        tmp_path, ['{"clear": false, "question": "Which page is slow?"}']
    )
    monkeypatch.setattr("core.coder.get_project", lambda name=None: project)
    events = []

    async def emit(e):
        events.append(e)

    t = run(
        coder.fix("the page should feel faster for users", "proj", emit, None, False, clarify=True)
    )
    assert t == {"status": "needs_info", "question": "Which page is slow?"}
    assert {"type": "code_clarify", "question": "Which page is slow?"} in events
    assert not coder.tasks.recent()


@pytest.mark.parametrize("text", ["fix it", "make it better", "rends-le plus rapide"])
def test_very_short_vague_change_is_asked_about_in_code(tmp_path, text):
    coder, router, project = clarify_coder(tmp_path, [])
    assert run(coder.clarify(text, project, _emit, False)) and not router.calls


def test_clear_change_or_a_failed_check_goes_ahead(tmp_path):
    coder, _, project = clarify_coder(tmp_path, ['{"clear": true, "question": ""}', "oops"])
    assert run(coder.clarify("rename average to mean", project, _emit, False)) is None
    assert run(coder.clarify("rename average to mean", project, _emit, False)) is None


async def _emit(_e):
    pass


def test_config_projects_stay_first(monkeypatch):
    import core.projects as projects

    cfg = {"coder": {"projects": {"main": {"path": ".", "cloud": True}}}, "paths": {}}
    monkeypatch.setattr(projects, "load_config", lambda: cfg)
    projects.register_project("built", {"path": "."})
    assert list(load_projects()) == ["main", "built"]
    with pytest.raises(Exception, match="already"):
        projects.register_project("main", {"path": "."})


def test_a_build_cut_by_a_restart_is_reported(store, tmp_path, monkeypatch):
    monkeypatch.setattr(b, "projects_dir", lambda: tmp_path)
    builder, _ = make_builder(store, [])
    builder.drafts.save("c4", {"lang": "en", "step": "building", "name": "x", "progress": "…"})
    assert "stopped" in run(builder.turn("c4", "how is it going?", True))[0]
    assert run(builder.turn("c4", "hello", True)) is None  # closed


def test_a_plan_does_not_nest_files_in_the_project_folder():
    plan = json.loads(PLAN)
    plan["files"] = [{"path": "quiz/main.py", "purpose": "app"},
                     {"path": "quiz/test_quiz.py", "purpose": "tests"}]  # fmt: skip
    plan["test_command"], plan["run_command"] = "pytest quiz/test_quiz.py", "python quiz/main.py"
    checked = b.check_plan(plan, "quiz")
    assert [f["path"] for f in checked["files"]] == ["main.py", "test_quiz.py"]
    assert checked["test_command"] == "pytest test_quiz.py"
    assert checked["run_command"] == "python main.py"
