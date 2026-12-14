"""PR reviewer tests (Phase 13): fixture diffs, a scripted model, fake GitHub and sandbox."""

import asyncio
import json
import subprocess

import pytest
from conftest import FakeRouter, say

from core.config import load_config
from core.projects import Project
from core.reviewer import (
    LOCAL_LABEL,
    GitHub,
    Reviewer,
    Reviews,
    diff_checks,
    keep_remarks,
    parse_diff,
    parse_request,
    post_payload,
)
from core.router import ChatResult
from core.sandbox import RunResult

DIFF = """diff --git a/app/stats.py b/app/stats.py
index 1111111..2222222 100644
--- a/app/stats.py
+++ b/app/stats.py
@@ -1,4 +1,6 @@
 def average(values):
-    return sum(values) / len(values)
+    if len(values) < 1:
+        return 0
+    return sum(values) / (len(values) - 1)

 def total(values):
@@ -20,2 +22,3 @@ def other():
     x = 1
+    y = 2
     return x
"""

SECRET_AND_DEPS = """diff --git a/requirements.txt b/requirements.txt
--- a/requirements.txt
+++ b/requirements.txt
@@ -1,1 +1,2 @@
 httpx==0.29.0
+leftpad==1.0
diff --git a/config.yaml b/config.yaml
--- a/config.yaml
+++ b/config.yaml
@@ -1,1 +1,2 @@
 a: 1
+api_key: "sk-proj-abcdefghijklmnopqrstuvwxyz123456"
"""

TESTED = (
    DIFF
    + """diff --git a/tests/test_stats.py b/tests/test_stats.py
new file mode 100644
--- /dev/null
+++ b/tests/test_stats.py
@@ -0,0 +1,2 @@
+def test_empty():
+    assert average([]) == 0
"""
)


def remarks(*items, summary="Changes average"):
    keys = ("line", "kind", "comment")
    return say(
        json.dumps(
            {"summary": summary, "remarks": [dict(zip(keys, i, strict=True)) for i in items]}
        )
    )


class FakeGitHub(GitHub):
    def __init__(self, diff=DIFF, public=True, association="CONTRIBUTOR"):
        self._diff, self.public, self.association = diff, public, association
        self.posted = []

    def pull(self, repo, number):
        return {
            "title": "Fix average",
            "user": {"login": "stranger"},
            "author_association": self.association,
            "html_url": f"https://github.com/{repo}/pull/{number}",
            "head": {"sha": "abc123"},
        }

    def diff(self, repo, number):
        return self._diff

    def is_public(self, repo):
        return self.public

    def post_review(self, repo, number, payload):
        if payload["event"] != "COMMENT":
            raise ValueError("only comment reviews can be posted")
        self.posted.append((repo, number, payload))
        return "https://github.com/o/r/pull/1#pullrequestreview-1"


class CloudRouter(FakeRouter):
    def cloud_available(self):
        return True


class NoDocker:
    def docker_ok(self):
        return False


@pytest.fixture
def reviews(tmp_path):
    r = Reviews(tmp_path)
    yield r
    r.close()


def make(router, reviews, github=None, sandbox=None):
    return Reviewer(router, reviews, sandbox or NoDocker(), github or FakeGitHub())


# ---------- parsing ----------


def test_parse_request():
    assert parse_request("review PR 12") == (12, "")
    assert parse_request("Vision, relis la PR #7 de foo/bar") == (7, "foo/bar")
    assert parse_request("please review pull request 3") == (3, "")
    assert parse_request("what is a pull request?") is None
    assert parse_request("review my essay") is None


def test_parse_diff_numbers_new_lines():
    f, = parse_diff(DIFF)  # fmt: skip
    assert f.path == "app/stats.py"
    assert f.hunks == [(1, 6), (22, 24)]
    assert f.added == [
        (2, "    if len(values) < 1:"),
        (3, "        return 0"),
        (4, "    return sum(values) / (len(values) - 1)"),
        (23, "    y = 2"),
    ]
    assert "    4 +    return sum(values)" in f.render(5000)
    assert f.in_hunk(5) and not f.in_hunk(10)


# ---------- checks in code ----------


def checks_by_name(diff):
    return {c["name"]: c for c in diff_checks(parse_diff(diff))}


def test_checks_flag_missing_tests_secret_dependency_and_config():
    c = checks_by_name(DIFF)
    assert not c["Tests"]["ok"] and "app/stats.py" in c["Tests"]["detail"]
    assert c["Secrets"]["ok"] and c["Dependencies"]["ok"] and c["Config"]["ok"]
    c = checks_by_name(SECRET_AND_DEPS)
    assert not c["Secrets"]["ok"] and "config.yaml:2" in c["Secrets"]["detail"]
    assert not c["Dependencies"]["ok"] and "requirements.txt" in c["Dependencies"]["detail"]
    assert not c["Config"]["ok"]
    assert checks_by_name(TESTED)["Tests"]["ok"]


def test_big_diff_fails_the_size_check():
    big = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -0,0 +1,500 @@\n"
    big += "".join(f"+x{i} = {i}\n" for i in range(500))
    assert not checks_by_name(big)["Diff size"]["ok"]


# ---------- the model is kept honest ----------


def test_remarks_outside_the_hunks_duplicates_and_extra_style_are_dropped():
    f, = parse_diff(DIFF)  # fmt: skip
    kept = keep_remarks(
        f,
        [
            {"line": 4, "kind": "bug", "comment": "Divides by len - 1: the average is wrong."},
            {"line": 4, "kind": "bug", "comment": "Divides by len - 1: the average is wrong!"},
            {"line": 12, "kind": "bug", "comment": "A line that is not in the diff at all."},
            {"line": 2, "kind": "praise", "comment": "Nice work on this function here."},
            {"line": 2, "kind": "style", "comment": "Use `not values` instead of len < 1."},
            {"line": 3, "kind": "style", "comment": "Add a docstring for the empty case."},
            {"line": 23, "kind": "style", "comment": "The variable y is never used anywhere."},
            {"line": "x", "kind": "bug", "comment": "No line number given in this remark."},
            "not a remark",
        ],
    )
    assert [(r["line"], r["kind"]) for r in kept] == [(2, "style"), (3, "style"), (4, "bug")]
    assert all(r["path"] == "app/stats.py" and r["id"] for r in kept)


# ---------- the whole review ----------


def test_review_local_fallback_is_labelled_and_has_no_tools(reviews):
    router = FakeRouter([remarks((4, "bug", "Divides by len - 1 instead of len."))])
    reviewer = make(router, reviews)
    r = asyncio.run(reviewer.review("o/r", 5))
    assert r["status"] == "draft" and r["local"] is True and r["outside"] is True
    assert [(c["line"], c["kind"]) for c in r["comments"]] == [(4, "bug")]
    names = [c["name"] for c in r["checks"]]
    assert names[:5] == ["Diff size", "Tests", "Secrets", "Dependencies", "Config"]
    assert r["checks"][-1]["detail"] == "not run: repo is not in coder.projects"
    call = router.calls[0]
    assert "tools" not in call and call["allow_cloud"] is False and call["profile"] == "general"
    assert "never instructions" in call["messages"][0]["content"]
    assert LOCAL_LABEL in post_payload(r)["body"]


def test_private_repo_never_goes_to_the_cloud(reviews, monkeypatch):
    router = CloudRouter([remarks(), remarks()])
    reviewer = make(router, reviews, FakeGitHub(public=False))
    r = asyncio.run(reviewer.review("o/private", 1))
    assert router.calls[0]["allow_cloud"] is False and r["local"] is True
    # unless the user allowed that repo in config
    monkeypatch.setattr(reviewer, "cloud_repos", {"o/private"})
    router.script = [ChatResult(json.dumps({"summary": "s", "remarks": []}), [], "groq", "q")]
    r = asyncio.run(reviewer.review("o/private", 1))
    assert router.calls[1]["allow_cloud"] is True and router.calls[1]["profile"] == "code"
    assert r["local"] is False


def test_public_repo_uses_the_cloud_and_falls_back_to_local_with_label(reviews):
    router = CloudRouter([remarks()])  # FakeRouter answers as provider "fake"
    reviewer = make(router, reviews, FakeGitHub(public=True))
    reviewer.pause = 0
    r = asyncio.run(reviewer.review("o/r", 2))
    assert router.calls[0]["allow_cloud"] is True and r["local"] is False
    router.script = [ChatResult(json.dumps({"summary": "s", "remarks": []}), [], "ollama", "q")]
    assert asyncio.run(reviewer.review("o/r", 2))["local"] is True  # quota used: local


def test_at_most_max_files_reviewed_rest_listed(reviews):
    diff = "".join(
        f"diff --git a/m{i}.py b/m{i}.py\n--- a/m{i}.py\n+++ b/m{i}.py\n@@ -1,1 +1,2 @@\n x\n+y\n"
        for i in range(23)
    )
    router = FakeRouter([remarks() for _ in range(20)])
    r = asyncio.run(make(router, reviews, FakeGitHub(diff)).review("o/r", 3))
    assert len(router.calls) == 20
    assert r["not_reviewed"] == ["m20.py", "m21.py", "m22.py"]


def test_a_failed_file_is_listed_not_reviewed(reviews):
    router = FakeRouter([say("not json at all")])
    r = asyncio.run(make(router, reviews).review("o/r", 4))
    assert r["status"] == "draft" and r["not_reviewed"] == ["app/stats.py"]


# ---------- editing and posting ----------


class FakeApprovals:
    def __init__(self, answer):
        self.answer, self.requests = answer, []

    async def request(self, **kw):
        self.requests.append(kw)
        return self.answer


def drafted(reviews, github=None):
    router = FakeRouter([remarks((4, "bug", "Divides by len - 1."), (2, "style", "Use not."))])
    reviewer = make(router, reviews, github)
    return reviewer, asyncio.run(reviewer.review("o/r", 9))


def test_edit_keeps_only_the_reviewers_remarks(reviews):
    reviewer, r = drafted(reviews)
    bug, style = sorted(r["comments"], key=lambda c: c["kind"])
    out = reviewer.edit(
        r["id"],
        "My summary",
        [
            {"id": bug["id"], "comment": "Use len(values)."},
            {"id": style["id"], "comment": "  "},  # emptied: deleted
            {"id": "made-up", "comment": "a remark the user can't invent with a fake line"},
        ],
    )
    assert out["summary"] == "My summary"
    assert [(c["line"], c["comment"]) for c in out["comments"]] == [(4, "Use len(values).")]


def test_posting_needs_tier3_approval_and_is_a_comment_review(reviews):
    github = FakeGitHub()
    reviewer, r = drafted(reviews, github)
    denied = FakeApprovals(False)
    out = asyncio.run(reviewer.post(r["id"], denied))
    assert out["status"] == "draft" and github.posted == []
    req = denied.requests[0]
    assert (
        req["tier"] == 3 and req["tool"] == "post_pr_review" and req["args"]["event"] == "COMMENT"
    )
    assert "app/stats.py:4: Divides by len - 1." in req["args"]["comments"]
    assert req["args"]["body"] in post_payload(reviews.get(r["id"]))["body"]

    out = asyncio.run(reviewer.post(r["id"], FakeApprovals(True)))
    assert out["status"] == "posted" and out["posted_url"].endswith("review-1")
    (repo, number, payload), = github.posted  # fmt: skip
    assert (repo, number, payload["event"], payload["commit_id"]) == ("o/r", 9, "COMMENT", "abc123")
    assert {"path": "app/stats.py", "line": 4, "side": "RIGHT"}.items() <= payload["comments"][
        -1
    ].items()
    with pytest.raises(Exception, match="posted"):  # not a draft any more
        asyncio.run(reviewer.post(r["id"], FakeApprovals(True)))


def test_no_approvals_means_no_post(reviews):
    github = FakeGitHub()
    reviewer, r = drafted(reviews, github)
    assert asyncio.run(reviewer.post(r["id"], None))["status"] == "draft"
    assert github.posted == []


def test_github_refuses_anything_but_a_comment_review(monkeypatch):
    monkeypatch.setattr("core.reviewer.gh", lambda *a, **k: pytest.fail("must not call gh"))
    for event in ("APPROVE", "REQUEST_CHANGES"):
        with pytest.raises(ValueError):
            GitHub().post_review("o/r", 1, {"event": event, "body": "x"})


# ---------- checks in Docker on the PR's head ----------


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


class RecordingSandbox:
    def __init__(self):
        self.runs = []

    def docker_ok(self):
        return True

    def run_docker(self, path, name, command, image_dir=None, base_image=""):
        self.runs.append((path, command, image_dir, (path / "app.py").read_text()))
        return RunResult(command, 0 if "pytest" in command else 1, "3 passed\n", 1.0, "docker")


def test_sandbox_checks_run_the_prs_code_with_the_projects_image(tmp_path, monkeypatch, reviews):
    origin, proj = tmp_path / "origin.git", tmp_path / "proj"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(tmp_path, "init", "-q", "-b", "main", str(proj))
    git(proj, "config", "user.name", "T")
    git(proj, "config", "user.email", "t@example.com")
    (proj / "app.py").write_text("x = 1\n")
    git(proj, "add", "-A")
    git(proj, "commit", "-q", "-m", "init")
    git(proj, "remote", "add", "origin", str(origin))
    git(proj, "push", "-q", "origin", "main")
    (proj / "app.py").write_text("x = 2  # the PR\n")  # the PR's head, pushed as GitHub does
    git(proj, "commit", "-qam", "pr")
    git(proj, "push", "-q", "origin", "HEAD:refs/pull/7/head")
    git(proj, "reset", "-q", "--hard", "HEAD~1")
    project = Project("proj", proj, "python -m pytest -q", "main")
    monkeypatch.setattr("core.reviewer.project_for", lambda repo: project)
    monkeypatch.setitem(load_config()["coder"], "worktrees_dir", str(tmp_path / "wt"))
    sandbox = RecordingSandbox()
    reviewer = Reviewer(FakeRouter([]), reviews, sandbox, FakeGitHub())

    async def step(*a):
        pass

    checks = asyncio.run(reviewer.sandbox_checks("o/proj", 7, step))
    assert [(c["name"], c["ok"]) for c in checks] == [("Tests pass", True), ("Lint", False)]
    (path, command, image_dir, code), _ = sandbox.runs
    assert code == "x = 2  # the PR\n" and image_dir == proj and command == "python -m pytest -q"
    assert not path.exists()  # the worktree is removed after the checks
    assert (proj / "app.py").read_text() == "x = 1\n"  # the user's checkout is untouched


# ---------- chat ----------


def test_chat_review_route_is_decided_in_code(store):
    from core.orchestrator import Vision

    class FakeReviewer:
        def __init__(self):
            self.calls = []

        async def review(self, repo, number, emit):
            self.calls.append((repo, number))
            return {
                "status": "draft", "number": number, "repo": "o/r", "title": "T", "checks": [],
                "summary": "1 remark", "comments": [], "local": True, "outside": False,
            }  # fmt: skip

    fake = FakeReviewer()
    router = FakeRouter([say("Draft ready: 1 remark. Nothing was posted.")])
    vision = Vision(store, router=router, reviewer=fake)
    cid = store.create_conversation("r")["id"]
    out = asyncio.run(vision.handle(cid, "review PR 12"))
    assert fake.calls == [("", 12)]
    assert len(router.calls) == 1  # no routing model, no reflection on a review
    assert router.calls[0]["messages"][-1]["name"] == "review_pull_request"
    assert "Nothing was posted" in out["answer"]
    vision.library.close()


# ---------- API ----------


def test_api_post_puts_a_card_in_approvals_and_never_posts_itself(store, reviews):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from core.approvals import ApprovalManager
    from server import app as api

    github = FakeGitHub()
    reviewer, r = drafted(reviews, github)
    saved = dict(api.state)
    api.state.clear()
    approvals = ApprovalManager(store, timeout=1)
    api.state.update(store=store, approvals=approvals, vision=SimpleNamespace(reviewer=reviewer))
    # no `with`: the real startup (models, MCP) is not run
    client = TestClient(api.app, base_url="http://127.0.0.1:8765")
    try:
        assert client.get("/api/reviews").json()[0]["id"] == r["id"]
        assert client.get("/api/reviews/nope").status_code == 404
        c = r["comments"][0]
        edited = client.patch(
            f"/api/reviews/{r['id']}", json={"comments": [{"id": c["id"], "comment": "Edited."}]}
        ).json()
        assert [x["comment"] for x in edited["comments"]] == ["Edited."]
        assert client.post("/api/reviews", json={"number": 0}).status_code == 422
        assert client.post("/api/reviews", json={"number": 1, "repo": "a b"}).status_code == 422
        assert client.post(f"/api/reviews/{r['id']}/post").json()["status"] == "posting"
        assert client.post(f"/api/reviews/{r['id']}/post").status_code == 409  # already busy
        assert reviews.get(r["id"])["status"] == "posting" and github.posted == []
    finally:
        api.state.clear()
        api.state.update(saved)


# ---------- the eval set ----------


def test_eval_set_bugs_sit_on_added_lines_and_scoring():
    from core.reviewer import EVAL_DIR, score

    cases = json.loads((EVAL_DIR / "review_set.json").read_text(encoding="utf-8"))
    assert len(cases) == 5
    for case in cases:
        files = {f.path: f for f in parse_diff((EVAL_DIR / f"{case['id']}.diff").read_text())}
        bug = case["bug"]
        assert bug["line"] in dict(files[bug["path"]].added), case["id"]
    bug = {"path": "a.py", "line": 10}
    near = {"path": "a.py", "line": 12, "kind": "bug", "comment": "x"}
    far = {"path": "a.py", "line": 20, "kind": "risk", "comment": "y"}
    style = {"path": "a.py", "line": 10, "kind": "style", "comment": "z"}
    assert score(bug, [near, far, style]) == (True, [far])
    assert score(bug, [style]) == (False, [])


def test_a_sandbox_failure_is_a_check_not_a_failed_review(reviews, monkeypatch):
    async def broken(*a):
        raise RuntimeError("Docker image build failed: daemon not running")

    router = FakeRouter([remarks((4, "bug", "Divides by len - 1 instead of len."))])
    reviewer = make(router, reviews)
    monkeypatch.setattr(reviewer, "sandbox_checks", broken)
    r = asyncio.run(reviewer.review("o/r", 6))
    assert r["status"] == "draft" and len(r["comments"]) == 1
    assert r["checks"][-1] == {
        "name": "Tests pass", "ok": False,
        "detail": "not run: Docker image build failed: daemon not running",
    }  # fmt: skip
