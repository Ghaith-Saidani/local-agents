"""Smoke tests for the dashboard API (server/app.py), with temporary stores and no models."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from core.approvals import ApprovalManager
from core.library import Library
from core.scheduler import Scheduler
from server import app as api


@pytest.fixture
def client(store, tmp_path):
    library, scheduler = Library(tmp_path), Scheduler(tmp_path)
    saved = dict(api.state)
    api.state.clear()
    api.state.update(
        store=store,
        library=library,
        approvals=ApprovalManager(store, timeout=1),
        vision=SimpleNamespace(scheduler=scheduler),
    )
    # no `with`: the real startup (models, MCP) is not run
    yield TestClient(api.app, base_url="http://127.0.0.1:8765")
    api.state.clear()
    api.state.update(saved)
    library.close()
    scheduler.close()


def test_conversations(client, store):
    cid = store.create_conversation("First chat")["id"]
    store.add_message(cid, "user", "hello")
    assert [c["id"] for c in client.get("/api/conversations").json()] == [cid]
    assert client.get(f"/api/conversations/{cid}/messages").json()[0]["content"] == "hello"
    r = client.patch(f"/api/conversations/{cid}", json={"title": "Renamed", "allow_cloud": True})
    assert r.json()["title"] == "Renamed" and r.json()["allow_cloud"] is True
    assert client.delete(f"/api/conversations/{cid}").json() == {"ok": True}
    assert client.get(f"/api/conversations/{cid}/messages").status_code == 404
    assert client.patch("/api/conversations/nope", json={"title": "x"}).status_code == 404


def test_memories(client):
    m = client.post("/api/memories", json={"content": "The user likes tea."}).json()
    assert m["kind"] == "profile" and m["pinned"] is False
    # the same fact again is refused as a duplicate
    assert client.post("/api/memories", json={"content": "The user likes tea."}).status_code == 409
    assert client.post("/api/memories", json={"kind": "nope", "content": "x"}).status_code == 422
    r = client.patch(f"/api/memories/{m['id']}", json={"pinned": True, "kind": "lesson"})
    assert r.json()["pinned"] is True and r.json()["kind"] == "lesson"
    assert [x["id"] for x in client.get("/api/memories?kind=lesson").json()] == [m["id"]]
    assert client.get("/api/memories?q=tea").json()[0]["id"] == m["id"]
    assert client.delete(f"/api/memories/{m['id']}").json() == {"ok": True}
    assert client.delete(f"/api/memories/{m['id']}").status_code == 404
    assert client.patch("/api/memories/nope", json={"pinned": True}).status_code == 404


def test_approvals_cannot_be_decided_unless_pending(client):
    assert client.get("/api/approvals").json() == []
    r = client.post("/api/approvals/unknown", json={"approved": True})
    assert r.status_code == 409


def test_watches_and_library(client):
    w = client.post("/api/watches", json={"topic": "local AI models"}).json()
    assert w["topic"] == "local AI models" and w["interval_hours"] > 0
    r = client.patch(f"/api/watches/{w['id']}", json={"enabled": False})
    assert r.json()["enabled"] is False
    listed = client.get("/api/watches").json()
    assert [x["id"] for x in listed["watches"]] == [w["id"]] and listed["running"] == []
    assert client.post("/api/watches/nope/run").status_code == 404
    assert client.delete(f"/api/watches/{w['id']}").json() == {"ok": True}
    assert client.delete(f"/api/watches/{w['id']}").status_code == 404
    assert client.get("/api/library").json() == []
    assert client.get("/api/library/nope").status_code == 404


def test_today_jobs_and_pause(client):
    sched = api.state["vision"].scheduler
    job = sched.add_job("reminder", "Stretch", {"kind": "daily", "time": "09:00"}, "Stand up")
    today = client.get("/api/today").json()
    assert today["briefing"] is None and [j["id"] for j in today["jobs"]] == [job["id"]]
    r = client.patch(f"/api/jobs/{job['id']}", json={"enabled": False})
    assert r.json()["enabled"] is False
    assert client.patch("/api/jobs/nope", json={"enabled": True}).status_code == 404
    assert client.post("/api/jobs/nope/run").status_code == 404
    assert client.post("/api/notifications/read").json() == {"ok": True}
    assert client.post("/api/pause", json={"paused": True}).json() == {"paused": True}
    assert sched.paused is True and sched.due_jobs() == []
    assert client.delete(f"/api/jobs/{job['id']}").json() == {"ok": True}
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 404


def test_speak_returns_the_whole_answer_part_by_part(client):
    said = []
    api.state["speaker"] = SimpleNamespace(
        wav=lambda text, lang: said.append((text, lang)) or b"RIFF"
    )
    text = "Il fait beau à Tunis aujourd'hui. Demain, il va pleuvoir toute la journée."
    first = client.post("/api/voice/speak", json={"text": text, "language": "en"})
    assert first.status_code == 200 and first.headers["X-Parts"] == "2"
    second = client.post("/api/voice/speak", json={"text": text, "part": 1})
    assert second.status_code == 200
    # every part in the voice of the whole answer (French: Jessica)
    assert said == [("Il fait beau à Tunis aujourd'hui.", "fr"),
                    ("Demain, il va pleuvoir toute la journée.", "fr")]  # fmt: skip
    assert client.post("/api/voice/speak", json={"text": text, "part": 2}).status_code == 404


def test_github_alerts_and_buttons(client, tmp_path, monkeypatch):
    from core import watcher

    monkeypatch.setattr(watcher, "load_projects", lambda: {"local-agents": object()})
    w = watcher.Watcher(tmp_path, gh=lambda args: (1, "offline"))
    api.state["vision"].watcher = w
    base = {"repo": "me/local-agents", "headline": "CI failed on x", "title": "CI", "at": "t"}
    w._add({**base, "key": "run:1", "kind": "ci_failed", "own": False}, "new")
    w._add({**base, "key": "issue:7", "kind": "issue", "own": False}, "new")
    stranger, issue = w.get_by_key("run:1"), w.get_by_key("issue:7")
    status = client.get("/api/github").json()
    assert len(status["alerts"]) == 2 and status["quiet_hours"] == w.quiet
    # a stranger's failure: the Fix it button is refused in code
    assert client.post(f"/api/github/alerts/{stranger['id']}/fix").status_code == 409
    assert client.post(f"/api/github/alerts/{issue['id']}/nope").status_code == 409
    assert client.post("/api/github/alerts/unknown/ignore").status_code == 404
    r = client.post(f"/api/github/alerts/{issue['id']}/ignore")
    assert r.json() == {"ok": True, "status": "ignored"}
    assert client.post("/api/github/check").json()["error"]  # gh failing is reported, not raised
    w.close()


def test_other_websites_are_refused(client, monkeypatch):
    """Audit 2: a page that points its own domain at 127.0.0.1 (DNS rebinding) can't read or
    approve anything, and a page from another site can't send changes."""
    monkeypatch.setenv("PHONE_URL", "https://my-pc.tail1234.ts.net")
    assert client.get("/api/approvals").status_code == 200
    rebound = client.get("/api/approvals", headers={"host": "evil.example:8765"})
    assert rebound.status_code == 403
    for host in ("localhost:8765", "my-pc.tail1234.ts.net", "[::1]:8765"):
        assert client.get("/api/approvals", headers={"host": host}).status_code == 200
    foreign = client.post("/api/approvals/abc", json={"approved": True},
                          headers={"origin": "https://evil.example"})  # fmt: skip
    assert foreign.status_code == 403
    # the dashboard itself, and the phone's push buttons (no Origin), still get through
    own = client.post("/api/approvals/abc", json={"approved": True},
                      headers={"origin": "http://127.0.0.1:8765"})  # fmt: skip
    assert own.status_code == 409  # not pending: it reached the route
    assert client.post("/api/approvals/abc", json={"approved": True}).status_code == 409


def test_long_jobs_do_not_hold_up_reminders(monkeypatch):
    """Audit 2: the Sunday eval (or the briefing) ran inside the scheduler loop, so a
    reminder due meanwhile waited until it was over. Now long jobs run in the background."""
    import asyncio

    release, ran = asyncio.Event(), []
    jobs = [{"id": "e", "kind": "eval"}, {"id": "w", "kind": "prompt"},
            {"id": "r", "kind": "reminder"}]  # fmt: skip

    async def fake_run_job(vision, job):
        ran.append(job["id"])
        if job["kind"] != "reminder":
            await release.wait()

    sched = SimpleNamespace(due_jobs=lambda: [j for j in jobs if j["id"] not in ran],
                            paused=False)  # fmt: skip
    monkeypatch.setattr(api, "run_job", fake_run_job)
    monkeypatch.setattr(api, "_scheduler", lambda: sched)
    monkeypatch.setattr(api, "_library", lambda: SimpleNamespace(due_watches=list))
    monkeypatch.setattr(api, "_watcher", lambda: SimpleNamespace(due=lambda: False))
    monkeypatch.setitem(api.state, "vision", None)

    async def main():
        loop = asyncio.create_task(api._scheduler_loop())
        for _ in range(100):
            await asyncio.sleep(0.01)
        assert sorted(ran) == ["e", "r"]  # the reminder ran while the eval was still going
        assert "w" in api._running_jobs  # waits its turn, claimed so it isn't started twice
        release.set()
        for _ in range(100):
            await asyncio.sleep(0.01)
        assert ran[-1] == "w" and not api._running_jobs
        loop.cancel()

    asyncio.run(main())


def test_guides_api(client, tmp_path, monkeypatch):
    """Phase 19: list, import (a link is never downloaded before you say yes), save, switch."""
    from conftest import FakeRouter

    from core.guides import Guides, GuideStore

    guides = Guides(FakeRouter([]), GuideStore(tmp_path))
    api.state["vision"].guides = guides
    listed = client.get("/api/guides").json()
    assert "debug" in [g["name"] for g in listed["guides"]] and "fix" in listed["kinds"]

    def no_download(url):
        raise AssertionError("downloaded without the user's yes")

    monkeypatch.setattr(guides, "download", no_download)
    link = "https://github.com/someone/skills/blob/main/tdd/SKILL.md"
    r = client.post("/api/guides/import", json={"url": link}).json()
    assert r == {"download": "https://raw.githubusercontent.com/someone/skills/main/tdd/SKILL.md",
                 "max_kb": 100}  # fmt: skip
    bad = client.post("/api/guides/import", json={"url": "https://evil.com/x.md"})
    assert bad.status_code == 400
    saved = client.post(
        "/api/guides",
        json={"title": "TDD", "use_for": "feature", "body": "1. Test first.\n2. Call the tool."},
    )
    assert saved.json()["body"] == "1. Test first." and saved.json()["source"] == "imported"
    name = saved.json()["name"]
    assert client.patch(f"/api/guides/{name}", json={"enabled": False}).json() == {"ok": True}
    assert client.delete("/api/guides/debug").status_code == 404  # built-in: switch it off
    assert client.delete(f"/api/guides/{name}").json() == {"ok": True}
