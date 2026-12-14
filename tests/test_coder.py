"""Coder tests: real git repositories in a temp folder, scripted model, fake sandbox."""

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import FakeRouter, fake_embed, say

from core.coder import Coder, CodeTasks, FileIndex, select_context
from core.config import load_config
from core.projects import CodeWorkspace, CopyNotFound, Project, replace_near, replace_once
from core.safety import SafetyError
from core.sandbox import RunResult


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A small project with a bug: average([]) crashes."""
    root = tmp_path / "proj"
    (root / "app").mkdir(parents=True)
    (root / "app" / "stats.py").write_text(
        "def average(values):\n    return sum(values) / len(values)\n", encoding="utf-8"
    )
    (root / "app" / "other.py").write_text("def load_items():\n    return 1\n", encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Test User")
    git(root, "config", "user.email", "test@example.com")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    monkeypatch.setitem(load_config()["coder"], "worktrees_dir", str(tmp_path / "worktrees"))
    project = Project("proj", root, "python -m pytest -q", "main")
    monkeypatch.setattr("core.coder.get_project", lambda name=None: project)
    monkeypatch.setattr("core.projects.get_project", lambda name=None: project)
    return project


class FakeSandbox:
    """'Tests' pass once average([]) returns 0 in the worktree."""

    def __init__(self, docker=True):
        self.docker = docker
        self.runs = []

    def docker_ok(self):
        return self.docker

    def run_docker(self, path, name, command, image_dir=None, base_image=""):
        self.runs.append(command)
        ns = {}
        exec((path / "app" / "stats.py").read_text(encoding="utf-8"), ns)
        try:
            ok = ns["average"]([]) == 0
            out = "1 passed" if ok else "FAILED"
        except ZeroDivisionError:
            ok, out = False, 'File "app/stats.py", line 2, in average\nZeroDivisionError'
        return RunResult(command, 0 if ok else 1, out, 0.1, "docker")

    def run_host(self, *a, **k):
        raise AssertionError("must never run on the PC without approval")


def edit(old, new, summary="Return 0 for an empty list", path="app/stats.py"):
    return say(json.dumps({"summary": summary, "edits": [{"path": path, "old": old, "new": new}]}))


GOOD = edit(
    "return sum(values) / len(values)",
    "if not values:\n    return 0\nreturn sum(values) / len(values)",
)


# ---------- editing ----------


def test_replace_once_exact_unique_and_reindented():
    text = "def f(x):\n    return x\n"
    out = replace_once(text, "return x", "if x is None:\n    return 0\nreturn x", "f.py")
    assert out == "def f(x):\n    if x is None:\n        return 0\n    return x\n"
    with pytest.raises(ValueError, match="are the same"):  # the fixed line sent as `old` (live)
        replace_once(text, "return x", "return x", "f.py")
    with pytest.raises(ValueError, match="not found"):
        replace_once(text, "return y", "z", "f.py")
    with pytest.raises(ValueError, match="2 times"):
        replace_once("a\na\n", "a", "b", "f.py")


def test_replace_keeps_windows_line_endings_and_creates_files():
    assert replace_once("a\r\nb\r\n", "b", "c", "f.py") == "a\r\nc\r\n"
    assert replace_once(None, "", "new file", "n.py") == "new file"
    with pytest.raises(ValueError, match="already exists"):
        replace_once("x", "", "y", "f.py")


def test_replace_tolerates_wrong_indentation():
    text = "class A:\n    def f(self):\n        return 1\n"
    old = "def f(self):\n    return 1"  # copied without the class indentation
    out = replace_once(text, old, "def f(self):\n    return 2", "a.py")
    assert out == "class A:\n    def f(self):\n        return 2\n"


def test_replace_tolerates_lost_triple_quotes_and_blank_lines():
    text = 'def f():\n    """Doc."""\n    return 1\n\n\ndef g():\n    return 2\n'
    old = 'def f():\n    "Doc."\n    return 1\ndef g():'  # as the local model copied it
    out = replace_once(text, old, 'def f():\n    """Doc."""\n    return 0\n\n\ndef g():', "a.py")
    assert out == 'def f():\n    """Doc."""\n    return 0\n\n\ndef g():\n    return 2\n'


FILE = (
    "def char_frequency(text):\n    out = {}\n    for c in text:\n        if c not in out:\n"
    "            out[c] = text.count(c)\n    return out\n"
)


def test_a_loose_copy_is_placed_by_likeness():
    seen = set(FILE.splitlines())
    # copied with a wrong name and lost indentation (as the local model does)
    old = "for ch in text:\n    if ch not in out:\n        out[ch] = text.count(ch)"
    new = "for c in text:\n    out[c] = out.get(c, 0) + 1"
    out = replace_near(FILE, old, new, "a.py", seen)
    assert out == (
        "def char_frequency(text):\n    out = {}\n    for c in text:\n"
        "        out[c] = out.get(c, 0) + 1\n    return out\n"
    )
    assert replace_near(FILE.replace("\n", "\r\n"), old, new, "a.py", seen).count("\r\n") == 5


@pytest.mark.parametrize(
    ("old", "seen"),
    [
        ("import sys\nprint(sys.argv)", set(FILE.splitlines())),  # nothing alike
        ("for c in text:\n    if c not in out:", {"def char_frequency(text):"}),  # not shown
        ("x = 1", {"x = 1", "y = 1"}),  # two places as good as each other
    ],
)
def test_a_loose_copy_is_refused_when_unsure(old, seen):
    text = "x = 1\ny = 1\nx = 1\n" if old == "x = 1" else FILE
    with pytest.raises(CopyNotFound):
        replace_near(text, old.replace("1", "2") if old == "x = 1" else old, "z = 3", "a.py", seen)


def test_a_copy_cut_short_is_not_an_exact_match_and_a_longer_rewrite_is_kept_whole():
    text = (
        "def average(xs):\n    if not xs:\n        return 0.0\n    return sum(xs) / len(xs)\n"
        "\n\ndef spread(xs):\n    mid = average(xs)\n    return max(xs) - mid\n"
    )
    old = "def average(xs):\n    if not xs:\n        return 0"  # its last line cut short
    new = (
        "def mean(xs):\n    if not xs:\n        return 0.0\n    return sum(xs) / len(xs)\n"
        "\n\ndef spread(xs):\n    mid = mean(xs)\n    return max(xs) - mid"
    )
    with pytest.raises(CopyNotFound):  # before: matched inside "return 0.0", leaving ".0"
        replace_once(text, old, new, "s.py")
    assert replace_near(text, old, new, "s.py", set(text.split("\n"))) == new + "\n"
    # a copy that ends with its line break is a whole-line match
    assert replace_once("a = 1\nb = 2\n", "a = 1\nb = 2\n", "a = 3\n", "s.py") == "a = 3\n"


def test_apply_edits_places_a_loose_copy_only_in_shown_code(repo):
    ws = CodeWorkspace.create(repo, "t", "near12")
    edit = {"path": "app/stats.py", "old": "return sum(values)/len(values)",  # spaces lost
            "new": "if not values:\n    return 0\nreturn sum(values) / len(values)"}  # fmt: skip
    with pytest.raises(CopyNotFound):  # nothing shown yet: refused, as before
        ws.apply_edits([edit])
    text = ws.read("app/stats.py")
    ws.show([SimpleNamespace(path="app/stats.py", text=text)])
    ws.apply_edits([edit])
    assert ws.read("app/stats.py") == (
        "def average(values):\n    if not values:\n        return 0\n"
        "    return sum(values) / len(values)\n"
    )


def test_edits_are_all_or_nothing_and_repair_double_escaping(repo, tmp_path):
    ws = CodeWorkspace.create(repo, "t", "abc123")
    before = ws.read("app/other.py")
    with pytest.raises(ValueError):
        ws.apply_edits(
            [
                {"path": "app/other.py", "old": "return 1", "new": "return 2"},
                {"path": "app/stats.py", "old": "missing text", "new": "x"},
            ]
        )
    assert ws.read("app/other.py") == before  # nothing written
    # literal "\n" instead of line breaks (a small-model habit) is repaired
    ws.apply_edits(
        [{"path": "app/other.py", "old": "def load_items():\\n    return 1", "new": "X = 1"}]
    )
    assert ws.read("app/other.py") == "X = 1\n"


def test_python_that_does_not_compile_is_refused(repo):
    ws = CodeWorkspace.create(repo, "t", "syn123")
    before = ws.read("app/stats.py")
    with pytest.raises(ValueError, match=r"syntax error .*line 2.*backslash"):
        ws.apply_edits(
            [{"path": "app/stats.py", "old": "return sum", "new": "x = '\\'\n    return sum"}]
        )
    assert ws.read("app/stats.py") == before


def test_paths_cannot_leave_the_worktree(repo):
    ws = CodeWorkspace.create(repo, "t", "def456")
    for bad in ("../secret.txt", "../../x", ".git/config"):
        with pytest.raises(SafetyError):
            ws.resolve(bad)


def test_context_prefers_failing_lines_and_definitions(repo):
    ws = CodeWorkspace.read_only(repo)
    # a budget that fits one snippet shows what comes first
    picked = select_context(ws, 'fix it\nFile "app/stats.py", line 2, in average', 60)
    assert [s.path for s in picked] == ["app/stats.py"]  # named in the traceback
    picked = select_context(ws, 'File "/work/app/stats.py", line 2 (inside Docker)', 60)
    assert [s.path for s in picked] == ["app/stats.py"]
    picked = select_context(ws, "the average of values is wrong", 60)
    assert [s.path for s in picked] == ["app/stats.py"]  # keyword match
    picked = select_context(ws, "make load_items return the average of all values", 60)
    assert [s.path for s in picked] == ["app/other.py"]  # where load_items is defined


def test_context_includes_the_code_a_failing_test_imports(repo):
    """pytest names only the test file; the bug is in the module it imports (seen live)."""
    (repo.path / "tests").mkdir()
    (repo.path / "tests" / "test_stats.py").write_text(
        "from app.stats import average\n\n\ndef test_avg():\n    assert average([]) == 0\n",
        encoding="utf-8",
    )
    ws = CodeWorkspace.read_only(repo)
    picked = select_context(ws, "FAILED\ntests/test_stats.py:5: ZeroDivisionError", 135)
    assert [s.path for s in picked] == ["app/stats.py", "tests/test_stats.py"]


def test_file_index_finds_files_by_meaning_and_embeds_each_once(repo):
    calls = []

    def embed(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    index = FileIndex(embed)
    ws = CodeWorkspace.read_only(repo)
    assert index.find(ws, "average of the values", k=1) == ["app/stats.py"]
    assert index.find(ws, "load the items", k=1) == ["app/other.py"]
    assert calls == [2, 1, 1]  # the two files once, then only each question
    picked = select_context(ws, "how is it computed?", 60, found=["app/stats.py"])
    assert [s.path for s in picked] == ["app/stats.py"]  # the file found by meaning comes first


# ---------- the fix loop ----------


def test_fix_retries_until_tests_pass_and_commits_on_its_own_branch(repo, tmp_path):
    router = FakeRouter([edit("not in the file", "x"), GOOD])
    sandbox = FakeSandbox()
    tasks = CodeTasks(tmp_path)
    coder = Coder(router, tasks, sandbox)
    events = []

    async def emit(e):
        events.append(e)

    t = asyncio.run(coder.fix("average([]) crashes", "proj", emit))
    assert t["status"] == "ready" and t["attempts"] == 2
    assert len(sandbox.runs) == 2  # baseline + after the good edit
    # the rejected attempt was explained to the model on the next round
    assert "could not be applied" in router.calls[1]["messages"][0]["content"]
    # the user's checkout is untouched; the change lives on the task branch
    assert "/ len(values)" in (repo.path / "app" / "stats.py").read_text()
    assert git(repo.path, "status", "--porcelain") == ""
    log = git(repo.path, "log", t["branch"], "-1", "--format=%an <%ae>%n%B")
    assert log.startswith("Test User <test@example.com>")
    assert "Return 0 for an empty list" in log and "Co-Authored" not in log
    assert "return 0" in coder.diff(t["id"])
    assert any(e["type"] == "code_done" for e in events)


def test_failed_attempt_is_undone_before_the_next_one(repo, tmp_path):
    wrong = edit("return sum(values) / len(values)", "return sum(values) / (len(values) or 1) + 1")
    router = FakeRouter([wrong, GOOD])  # GOOD edits the ORIGINAL line
    coder = Coder(router, CodeTasks(tmp_path), FakeSandbox())
    t = asyncio.run(coder.fix("average([]) crashes", "proj"))
    assert t["status"] == "ready" and t["attempts"] == 2
    retry_prompt = router.calls[1]["messages"][0]["content"]
    assert "was undone" in retry_prompt and "(len(values) or 1) + 1" in retry_prompt
    assert "+ 1" not in coder.diff(t["id"])


def test_fix_gives_up_after_max_attempts(repo, tmp_path):
    bad = edit("return sum(values) / len(values)", "return sum(values) / max(len(values), 1) + 1")
    still_bad = edit("return sum(values) / max(len(values), 1) + 1", "return -1")
    third = edit("return -1", "return -2")
    coder = Coder(FakeRouter([bad, still_bad, third]), CodeTasks(tmp_path), FakeSandbox())
    t = asyncio.run(coder.fix("average([]) crashes", "proj"))
    assert t["status"] == "failed" and t["commit_sha"] is None and t["attempts"] == 3


def test_docker_off_asks_before_running_on_the_pc(repo, tmp_path):
    asked = []

    async def deny(action, details):
        asked.append((action, details))
        return False

    coder = Coder(FakeRouter([GOOD]), CodeTasks(tmp_path), FakeSandbox(docker=False))
    t = asyncio.run(coder.fix("average([]) crashes", "proj", approve=deny))
    assert asked and asked[0][0] == "run_on_this_pc"
    assert t["status"] == "untested" and t["commit_sha"] is None  # nothing committed untested


def test_discard_removes_worktree_and_branch(repo, tmp_path):
    coder = Coder(FakeRouter([GOOD]), CodeTasks(tmp_path), FakeSandbox())
    t = asyncio.run(coder.fix("average([]) crashes", "proj"))
    coder.discard(t["id"])
    assert not Path(t["path"]).exists()
    assert t["branch"] not in git(repo.path, "branch")
    assert coder.tasks.get(t["id"])["status"] == "discarded"


def test_chat_routes_code_questions_and_changes_to_the_coder(store, repo):
    from core.orchestrator import Vision

    class FakeCoder:
        def __init__(self):
            self.calls = []

        async def ask(self, question, project, emit, allow_cloud):
            self.calls.append(("ask", question))
            return "average() is in app/stats.py:1"

        async def fix(self, task, project, emit, approve, allow_cloud, clarify=False):
            self.calls.append(("fix", task))
            return {
                "id": "t1", "status": "ready", "attempts": 1, "branch": "vision/x",
                "summary": "Return 0 for an empty list", "diff_stat": "1 file changed",
                "where_run": "docker", "tests": "1 passed",
            }  # fmt: skip

    coder = FakeCoder()
    router = FakeRouter(
        [
            say('{"route": "code_question", "query": "Where is average defined?"}'),
            say('{"facts": []}'),  # the Coder's answer is shown as it is: no rewrite
            say('{"route": "code_change", "query": "Make average([]) return 0"}'),
            say("Done: tests pass on branch vision/x."),
            say('{"facts": []}'),
        ]
    )
    vision = Vision(store, router=router, coder=coder)
    cid = store.create_conversation("q")["id"]
    first = asyncio.run(vision.handle(cid, "where is average?"))
    assert first["answer"] == "average() is in app/stats.py:1"
    out = asyncio.run(vision.handle(cid, "fix average for empty lists"))
    assert coder.calls == [
        ("ask", "Where is average defined?"),
        ("fix", "Make average([]) return 0"),
    ]
    assert router.calls[3]["messages"][-1]["name"] == "code_change"
    assert "vision/x" in out["answer"]
    vision.library.close()


def test_push_and_pr_need_approval_in_chat(store):
    from core.orchestrator import Vision

    v = Vision(store, FakeRouter([]))
    tiers = {t.name: t.tier for t in v.code_tools}
    assert tiers["push_code"] >= 3 and tiers["open_pull_request"] >= 3
    assert tiers["code_question"] == 0 and tiers["code_change"] == 1


def test_a_task_can_start_from_a_github_branch_and_its_pr_goes_there(repo, tmp_path):
    """Fix it (Phase 10): the Coder starts from the failed branch, fetched from GitHub."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(repo.path), str(origin))
    git(repo.path, "remote", "add", "origin", str(origin))
    other = tmp_path / "other"  # someone pushes a branch the local checkout has never seen
    git(tmp_path, "clone", "-q", str(origin), str(other))
    git(other, "checkout", "-q", "-b", "my-feature")
    (other / "app" / "new.py").write_text("X = 1\n", encoding="utf-8")
    git(other, "add", "-A")
    git(other, "-c", "user.name=T", "-c", "user.email=t@e", "commit", "-q", "-m", "feature")
    git(other, "push", "-q", "origin", "my-feature")

    coder = Coder(FakeRouter([GOOD]), CodeTasks(tmp_path), FakeSandbox())
    t = asyncio.run(coder.fix("CI failed", "proj", name="fix-ci-7", base="my-feature"))
    assert t["branch"] == f"vision/fix-ci-7-{t['id'][:6]}" and t["base"] == "my-feature"
    assert (Path(t["path"]) / "app" / "new.py").exists()  # the feature branch's code
    asked = []
    coder.tasks.workspace = lambda task: SimpleNamespace(
        project=repo,
        push=lambda: None,
        open_pr=lambda title, body, base: asked.append(base) or "URL",
    )
    assert coder.open_pr(t["id"]) == "URL" and asked == ["my-feature"]


def test_read_only_answers_in_a_folder_git_cannot_read(tmp_path):
    # A Vision worktree inside Docker: its .git points to a Windows path that isn't there.
    (tmp_path / ".git").write_text("gitdir: C:/nowhere/.git/worktrees/x\n", encoding="utf-8")
    ws = CodeWorkspace.read_only(Project("proj", tmp_path, "python -m pytest -q", "main"))
    assert ws.path == tmp_path and ws.branch == ""


def test_files_listed_without_git(tmp_path):
    (tmp_path / ".git").write_text("gitdir: C:/nowhere/.git/worktrees/x\n", encoding="utf-8")
    for f in ("app.py", "core/a.py", "node_modules/x.js", ".venv/y.py", ".env"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("x", encoding="utf-8")
    ws = CodeWorkspace.read_only(Project("proj", tmp_path, "python -m pytest -q", "main"))
    assert ws.files() == ["app.py", "core/a.py"]
