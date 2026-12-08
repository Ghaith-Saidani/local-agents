"""GitHub watcher (core/watcher.py), offline: `gh` answers are recorded, nothing is sent."""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from core import phone, watcher
from core.watcher import ACTIONS, Watcher, in_quiet_hours, trim_log

ME, REPO = "me", "me/local-agents"


def run(rid, branch="main", actor=ME, repo=REPO, conclusion="failure", at="2026-12-08T10:00:00Z"):
    return {
        "id": rid, "run_number": rid, "run_attempt": 1, "name": "CI", "status": "completed",
        "conclusion": conclusion, "head_branch": branch, "updated_at": at,
        "html_url": f"https://github.com/{REPO}/actions/runs/{rid}",
        "triggering_actor": {"login": actor}, "head_repository": {"full_name": repo},
    }  # fmt: skip


def issue(n, author="stranger", pr=False, at="2026-12-08T10:00:00Z"):
    item = {"number": n, "title": f"Item {n}", "user": {"login": author}, "created_at": at,
            "html_url": f"https://github.com/{REPO}/issues/{n}"}  # fmt: skip
    if pr:
        item["pull_request"] = {}
    return item


class FakeGh:
    """Answers `gh api -i <path>` from a dict (with ETags) and `gh run view` with a log."""

    def __init__(self, runs=(), issues=(), notifications=(), log="FAILED tests/test_x.py"):
        self.answers = {
            "user": {"login": ME},
            f"repos/{REPO}": {"default_branch": "main"},
            f"repos/{REPO}/actions/runs?per_page=20": {"workflow_runs": list(runs)},
            f"repos/{REPO}/issues?state=all&sort=created&direction=desc&per_page=20": list(issues),
            "notifications?per_page=30": list(notifications),
        }
        self.log = log
        self.calls = []
        self.fail = False

    def __call__(self, args):
        self.calls.append(args)
        if self.fail:
            return 1, "error: authentication required (gh auth login)"
        if args[:2] == ["run", "view"]:
            return 0, self.log
        path = args[-1]
        data = json.dumps(self.answers[path])
        etag = f'"{abs(hash(data))}"'
        if f"If-None-Match: {etag}" in args:
            return 1, "HTTP/2.0 304 Not Modified\r\nEtag: " + etag + "\r\n\r\n"
        return 0, f"HTTP/2.0 200 OK\r\nEtag: {etag}\r\nContent-Type: json\r\n\r\n{data}"


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(watcher, "load_projects", lambda: {"local-agents": object()})
    made = []

    def _make(gh, quiet=""):
        w = Watcher(tmp_path, gh=gh)
        w.quiet = quiet
        w._exec("INSERT INTO github_state VALUES ('started', '2026-12-08T00:00:00Z')")
        made.append(w)
        return w

    yield _make
    for w in made:
        w.close()


NIGHT, DAY = datetime(2026, 12, 8, 2, 0), datetime(2026, 12, 8, 14, 0)


# ---------- what becomes an alert ----------


def test_a_failed_run_alerts_once_and_old_or_green_runs_never(make):
    gh = FakeGh(runs=[run(1), run(2, conclusion="success"), run(3, at="2026-12-07T10:00:00Z")])
    w, pushed = make(gh), []
    w.listeners.append(pushed.append)
    new = w.poll(DAY)
    assert [a["run_id"] for a in new] == [1] and pushed == new
    assert new[0]["headline"] == "CI failed on main" and new[0]["status"] == "new"
    assert w.poll(DAY) == [] and len(pushed) == 1  # the same run never alerts twice
    # the second check asked "changed since?" (ETag), and got the free 304 answer
    assert any(a[:3] == ["api", "-i", "-H"] for a in gh.calls[-4:])


def test_fix_it_only_for_main_or_your_own_branches(make):
    gh = FakeGh(
        runs=[
            run(1, "main", actor="someone"),  # main: whoever merged, it's your code now
            run(2, "my-feature"),  # your own branch
            run(3, "their-feature", actor="someone"),  # a collaborator's branch
            run(4, "patch-1", actor="stranger", repo="stranger/local-agents"),  # a fork's PR
        ]
    )
    alerts = {a["run_id"]: a for a in make(gh).poll(DAY)}
    names = {rid: [x["name"] for x in a["actions"]] for rid, a in alerts.items()}
    assert names == {1: ["fix", "ignore"], 2: ["fix", "ignore"], 3: ["ignore"], 4: ["ignore"]}


def test_a_strangers_failure_can_never_reach_the_coder(make):
    gh = FakeGh(runs=[run(4, "patch-1", actor="stranger", repo="stranger/local-agents")])
    w = make(gh)
    alert = w.poll(DAY)[0]
    with pytest.raises(PermissionError):
        w.claim(alert["id"], "fix")  # the button is refused in code, even if called directly
    assert w.get(alert["id"])["status"] == "new"
    assert not any(a[:2] == ["run", "view"] for a in gh.calls)  # its log was never read


def test_fix_it_needs_a_coder_project(make, monkeypatch):
    w = make(FakeGh(runs=[run(1)]))
    monkeypatch.setattr(watcher, "load_projects", dict)
    assert [x["name"] for x in w.poll(DAY)[0]["actions"]] == ["ignore"]


def test_new_issues_and_prs_from_others_and_notifications(make):
    notes = [
        {"id": "n1", "reason": "review_requested", "updated_at": "2026-12-08T09:00:00Z",
         "repository": {"full_name": "me/other"},
         "subject": {"title": "Add X", "url": "https://api.github.com/repos/me/other/pulls/5"}},
        {"id": "n2", "reason": "subscribed", "updated_at": "2026-12-08T09:00:00Z",
         "repository": {"full_name": "big/project"}, "subject": {"title": "noise"}},
    ]  # fmt: skip
    gh = FakeGh(issues=[issue(7), issue(8, pr=True), issue(9, author=ME)], notifications=notes)
    alerts = {a["key"]: a for a in make(gh).poll(DAY)}
    assert set(alerts) == {
        f"issue:{REPO}#7",
        f"pr:{REPO}#8",
        "notification:n1:2026-12-08T09:00:00Z",
    }
    assert alerts[f"pr:{REPO}#8"]["headline"] == "New pull request"
    note = alerts["notification:n1:2026-12-08T09:00:00Z"]
    assert note["headline"] == "Review requested"
    assert note["url"] == "https://github.com/me/other/pull/5"
    ignore = {"name": "ignore", "label": "Ignore"}
    assert alerts[f"pr:{REPO}#8"]["actions"] == [{"name": "review", "label": "Review it"}, ignore]
    assert all(a["actions"] == [ignore] for k, a in alerts.items() if not k.startswith("pr:"))


def test_gh_errors_are_kept_for_the_dashboard_not_raised(make):
    gh = FakeGh()
    gh.fail = True
    w = make(gh)
    assert w.poll(DAY) == []
    assert "auth" in w.status()["error"]
    gh.fail = False
    w.poll(DAY)
    assert w.status()["error"] == "" and w.status()["last_ok"]


# ---------- quiet hours ----------


def test_quiet_hours():
    assert in_quiet_hours("23:00-07:00", NIGHT)
    assert in_quiet_hours("23:00-07:00", datetime(2026, 12, 8, 23, 30))
    assert not in_quiet_hours("23:00-07:00", DAY)
    assert in_quiet_hours("12:00-15:00", DAY)
    assert not in_quiet_hours("", NIGHT)


def test_quiet_hours_hold_alerts_for_the_morning_briefing(make):
    w, pushed = make(FakeGh(runs=[run(1)], issues=[issue(7)]), quiet="23:00-07:00"), []
    w.listeners.append(pushed.append)
    held = w.poll(NIGHT)
    assert len(held) == 2 and pushed == []  # no push at night
    assert {a["status"] for a in held} == {"held"}
    section = w.briefing_section()
    assert "CI failed on main: CI (me/local-agents) · Fix it from the Today page" in section
    assert "New issue: #7 Item 7" in section
    assert {a["status"] for a in w.recent()} == {"new"}  # now ordinary alerts
    assert w.briefing_section() == "Nothing new on GitHub overnight."


# ---------- actions ----------


def test_trim_log_keeps_the_text_and_the_end():
    raw = (
        "test\tRun tests\t2026-12-08T10:00:01.1234567Z ##[group]Run pytest -q\n"
        "test\tRun tests\t2026-12-08T10:00:01Z ^[[36;1mpytest -q^[[0m\n"  # the step's header:
        "test\tRun tests\t2026-12-08T10:00:01Z env:\n"  # dropped (seen live)
        "test\tRun tests\t2026-12-08T10:00:01Z ##[endgroup]\n"
        "test\tRun tests\t2026-12-08T10:00:02.1234567Z \x1b[31mFAILED\x1b[0m tests/test_a.py::t\n"
        "test\tRun tests\t2026-12-08T10:00:03Z ##[error]Process completed with exit code 1.\n"
    )
    assert trim_log(raw) == (
        "$ pytest -q\nFAILED tests/test_a.py::t\nERROR: Process completed with exit code 1."
    )
    long = trim_log("\n".join(f"line {i}" for i in range(2000)), limit=100)
    assert long.startswith("...[earlier lines cut]") and long.endswith("line 1999")


class FakeVision:
    def __init__(self, status="ready", approve=True):
        self.fixes, self.prs, self.notes, self.asked = [], [], [], []

        async def fix(task, project, approve=None, name="", base=""):
            self.fixes.append({"task": task, "project": project, "name": name, "base": base})
            return {"id": "t1", "status": status, "branch": "vision/fix-ci-1-t1",
                    "summary": "Fix the test", "diff_stat": "1 file changed"}  # fmt: skip

        async def request(**kw):
            self.asked.append(kw)
            return approve

        self.coder = SimpleNamespace(fix=fix, open_pr=lambda tid: self.prs.append(tid) or "PR-URL")
        self.approvals = SimpleNamespace(request=request)
        self.approver = lambda emit, agent="coder": None
        self.scheduler = SimpleNamespace(notify=lambda t, b, link="": self.notes.append(t))


def press(w, alert, name, vision):
    claimed = w.claim(alert["id"], name)
    asyncio.run(ACTIONS[name].run(w, claimed, vision))
    return w.get(alert["id"])


def test_fix_it_gives_the_coder_the_log_and_waits_for_pr_approval(make):
    w = make(FakeGh(runs=[run(1, "my-feature")], log="t\ts\t2026-12-08T10:00:00Z FAILED x"))
    alert = w.poll(DAY)[0]
    assert w.claim(alert["id"], "fix")["status"] == "fixing"
    with pytest.raises(PermissionError):
        w.claim(alert["id"], "fix")  # a double tap starts nothing twice
    w.update(alert["id"], status="new")

    vision = FakeVision(approve=True)
    done = press(w, alert, "fix", vision)
    job = vision.fixes[0]
    assert job["project"] == "local-agents" and job["base"] == "my-feature"
    assert job["name"] == "fix-ci-1" and "FAILED x" in job["task"]
    req = vision.asked[0]  # the pull request is tier 3 and waits hours, not minutes
    assert req["tool"] == "open_pull_request" and req["tier"] == 3
    assert req["wait"] == w.approval_hours * 3600 and req["args"]["into"] == "my-feature"
    assert vision.prs == ["t1"] and done["status"] == "fixed" and done["note"] == "PR-URL"


def test_fix_it_without_approval_opens_no_pr(make):
    w = make(FakeGh(runs=[run(1)]))
    vision = FakeVision(approve=False)
    done = press(w, w.poll(DAY)[0], "fix", vision)
    assert vision.prs == [] and done["status"] == "not_pushed"
    assert [a["name"] for a in done["actions"]] == ["fix", "ignore"]  # can be tried again


def test_a_failed_fix_asks_nothing_and_tells_you(make):
    w = make(FakeGh(runs=[run(1)]))
    vision = FakeVision(status="failed")
    done = press(w, w.poll(DAY)[0], "fix", vision)
    assert vision.asked == [] and done["status"] == "fix_failed"
    assert vision.notes == ["GitHub · Fix it failed"] and done["task_id"] == "t1"


def test_a_fix_cut_by_a_restart_can_be_started_again(make, tmp_path):
    w = make(FakeGh(runs=[run(1)]))
    alert = w.poll(DAY)[0]
    w.claim(alert["id"], "fix")  # Vision stops while the Coder works (or the card waits)
    restarted = Watcher(tmp_path, gh=FakeGh())
    again = restarted.get(alert["id"])
    restarted.close()
    assert again["status"] == "not_pushed" and "restarted" in again["note"]
    assert [a["name"] for a in again["actions"]] == ["fix", "ignore"]


def test_ignore_hides_the_alert(make):
    w = make(FakeGh(issues=[issue(7)]))
    press(w, w.poll(DAY)[0], "ignore", FakeVision())
    assert w.recent() == []


# ---------- phone push ----------


@pytest.fixture
def pushes(monkeypatch):
    sent = []
    monkeypatch.setenv("NTFY_TOPIC", "vision-test-topic")
    monkeypatch.setattr(phone.PhonePush, "send", lambda self, t, m, **kw: sent.append((t, m, kw)))
    return sent


ALERT = {"id": "a1", "kind": "ci_failed", "headline": "CI failed on main", "title": "CI",
         "repo": REPO, "url": "https://github.com/run/1",
         "actions": [{"name": "fix", "label": "Fix it"},
                     {"name": "ignore", "label": "Ignore"}]}  # fmt: skip


def test_push_buttons_call_the_pc(pushes):
    p = phone.PhonePush()
    p.url = "https://my-pc.tail1234.ts.net"
    p.github(ALERT)
    title, message, extra = pushes[-1]
    assert title == "GitHub · CI failed on main" and message == f"CI\n{REPO}"
    urls = {a["label"]: a["url"] for a in extra["actions"]}
    assert urls == {
        "Fix it": "https://my-pc.tail1234.ts.net/api/github/alerts/a1/fix",
        "Ignore": "https://my-pc.tail1234.ts.net/api/github/alerts/a1/ignore",
    }
    assert extra["click"] == "https://github.com/run/1"


def test_push_hides_titles_when_details_are_off(pushes):
    p = phone.PhonePush()
    p.url, p.details = "", False
    p.github({**ALERT, "title": "secret plan"})
    title, message, extra = pushes[-1]
    assert "secret" not in title + message and "actions" not in extra and "click" not in extra


# ---------- Review it (Phase 13) ----------


class ReviewVision(FakeVision):
    def __init__(self, result):
        super().__init__()
        self.reviews = []

        async def review(repo, number):
            self.reviews.append((repo, number))
            return result

        self.reviewer = SimpleNamespace(review=review)


DRAFT = {"id": "r1", "status": "draft", "local": True, "comments": [{"kind": "bug"}],
         "checks": [{"name": "Tests", "ok": False}, {"name": "Secrets", "ok": True}]}  # fmt: skip


def test_review_it_drafts_a_review_of_the_pr_and_tells_you(make):
    w = make(FakeGh(issues=[issue(8, pr=True)]))
    alert = w.poll(DAY)[0]
    assert w.claim(alert["id"], "review")["status"] == "reviewing"
    with pytest.raises(PermissionError):
        w.claim(alert["id"], "review")  # a double tap starts nothing twice
    w.update(alert["id"], status="new")
    vision = ReviewVision(DRAFT)
    done = press(w, alert, "review", vision)
    assert vision.reviews == [(REPO, 8)] and done["status"] == "reviewed"
    assert "1 remark(s), check Tests (local model" in done["note"]
    assert vision.notes == ["GitHub · Review draft ready"] and vision.asked == []  # no posting
    assert [a["name"] for a in done["actions"]] == ["ignore"]


def test_review_it_only_for_prs_and_can_be_retried_after_a_failure(make):
    w = make(FakeGh(issues=[issue(7), issue(8, pr=True)]))
    alerts = {a["number"]: a for a in w.poll(DAY)}
    with pytest.raises(PermissionError):
        w.claim(alerts[7]["id"], "review")  # an issue has no review
    done = press(w, alerts[8], "review", ReviewVision({"status": "failed", "error": "gh down"}))
    assert done["status"] == "review_failed" and "gh down" in done["note"]
    assert [a["name"] for a in done["actions"]] == ["review", "ignore"]


def test_auto_review_is_off_by_default(make, monkeypatch):
    from server import app as api

    w = make(FakeGh(issues=[issue(8, pr=True)]))
    new = w.poll(DAY)
    spawned = []
    monkeypatch.setitem(api.state, "vision", SimpleNamespace(watcher=w))
    monkeypatch.setattr(api, "_spawn", lambda coro: spawned.append(coro) or coro.close())
    api._auto_review(new)
    assert spawned == [] and w.get(new[0]["id"])["status"] == "new"
    monkeypatch.setitem(api.load_config(), "reviewer", {"auto": True})
    api._auto_review(new)
    assert len(spawned) == 1 and w.get(new[0]["id"])["status"] == "reviewing"
