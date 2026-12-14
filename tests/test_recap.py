"""Weekly recap (core/recap.py): counts, eval trend, suggestion rules, Sunday jobs, API.
Offline: fake embeddings and a scripted model."""

import asyncio
from datetime import datetime, timedelta

import numpy as np
import pytest
from conftest import FakeRouter, fake_embed, say
from fastapi.testclient import TestClient

from core import briefing, recap
from core.db import TIME_FMT
from core.skills import Skills, SkillStore

NOW = datetime(2026, 12, 13, 20, 0)  # a Sunday, 20:00


def report(score, failed=(), model="qwen3:4b-instruct"):
    """An Evaluator.run() result with `score` passes out of 10."""
    results = {"route": [{"input": f"q{i}", "ok": f"q{i}" not in failed} for i in range(10)]}
    return {"model": model, "score": score, "total": 10, "by_kind": {"route": score},
            "results": results, "avg_seconds": 1.5}  # fmt: skip


def backdate(store, table, days, where="1=1"):
    old = (datetime.now() - timedelta(days=days)).strftime(TIME_FMT)
    store._exec(f"UPDATE {table} SET created_at=? WHERE {where}", (old,))


@pytest.fixture
def vision(store, tmp_path, monkeypatch):
    from core.orchestrator import Vision

    monkeypatch.setattr(recap, "current_commit", lambda: "abc1234")
    monkeypatch.setenv("VISION_BACKUP_DIR", str(tmp_path / "backups"))  # never the real one
    router = FakeRouter([])
    skills = Skills(router, store, store=SkillStore(tmp_path))
    v = Vision(store, router=router, skills=skills)
    yield v
    for s in (v.library, v.recaps, v.scheduler, v.skills.store, v.coder.tasks, v.organizer):
        s.close()


# ---------- counts ----------


def test_week_counts_from_the_database(store):
    cid = store.create_conversation("chat")["id"]
    store.add_message(cid, "user", "Bonjour, quel temps fait-il ?")
    mid = store.add_message(cid, "assistant", "Il pleut.")
    store.add_message(cid, "user", "Merci beaucoup pour ça")
    store.add_feedback(mid, 1)
    store.add_feedback(mid, -1, "Say where.")
    store.add_memory("lesson", "Say which city the weather is for.")
    aid = store.create_approval(tool="t", args={}, tier=2, agent="a", conversation_id=cid)
    store.set_approval(aid, "approved")
    for provider in ("ollama", "ollama", "groq"):
        store.record_usage(provider=provider, model="m", profile="general", tokens_in=1,
                           tokens_out=1, seconds=1, ok=True, error=None)  # fmt: skip
    old = store.create_conversation("old")["id"]
    store.add_message(old, "user", "an old message")
    backdate(store, "messages", 10, f"conversation_id='{old}'")

    since = (datetime.now() - timedelta(days=7)).strftime(TIME_FMT)
    c = store.week_counts(since)
    assert (c["chats"], c["messages"]) == (1, 2)
    assert (c["local_calls"], c["cloud_calls"]) == (2, 1)
    assert (c["thumbs_up"], c["thumbs_down"]) == (1, 1)
    assert c["approvals"] == {"approved": 1} and c["memories"] == {"lesson": 1}
    assert recap.week_language(store.user_messages(since)) == "fr"
    worst = store.worst_rated(since)
    assert worst[0]["question"].startswith("Bonjour") and worst[0]["correction"] == "Say where."


def test_memory_last_used_comes_from_answers(store):
    cid = store.create_conversation("chat")["id"]
    store.add_message(cid, "assistant", "a", meta={"memories_used": ["m1", "m2"]})
    store.add_message(cid, "assistant", "b", meta={"memories_used": ["m2"]})
    used = store.memory_last_used()
    assert set(used) == {"m1", "m2"}


# ---------- eval trend ----------


def test_eval_scores_are_saved_and_read_back(tmp_path):
    s = recap.RecapStore(tmp_path)
    s.save_eval(report(8, failed=("q1", "q2")), commit="aaa")
    s.save_eval(report(9, failed=("q1",)), commit="bbb")
    s.save_eval(report(5, model="other"), commit="bbb")
    runs = s.evals("qwen3:4b-instruct")
    assert [r["score"] for r in runs] == [8, 9]  # oldest first, one model
    assert runs[0]["failed"] == ["route: q1", "route: q2"] and runs[1]["commit_sha"] == "bbb"
    assert len(s.evals()) == 3
    svg = recap.trend_svg(runs)
    assert svg.startswith("<svg") and "<polyline" in svg and ">9</text>" in svg
    assert recap.trend_svg([]) == ""
    s.close()


# ---------- suggestion rules ----------


def vec(text):
    return np.asarray(fake_embed([text])[0], dtype=np.float32)


def test_repeated_requests_are_strict():
    rows = [{"id": str(i), "text": t, "vector": vec(t)} for i, t in enumerate([
        "convert 10 euros to dollars", "convert 20 euros to dollars", "what is the weather",
        "convert 30 euros to dollars", "convert 40 euros to dollars", "convert 50 euros to dollars",
        "tell me a joke",
    ])]  # fmt: skip
    groups = recap.repeated_requests(rows, count=4, distance=0.25)
    assert len(groups) == 1 and len(groups[0]) == 5 and groups[0][0]["id"] == "0"
    assert recap.repeated_requests(rows[:3], count=4, distance=0.25) == []  # fewer than 4


def test_idle_lessons():
    now = datetime(2026, 12, 13)
    lessons = [
        {"id": "a", "content": "old, never used", "pinned": False, "created_at": "2026-10-01"},
        {"id": "b", "content": "old, used lately", "pinned": False, "created_at": "2026-10-01"},
        {"id": "c", "content": "new", "pinned": False, "created_at": "2026-12-01"},
        {"id": "d", "content": "old but pinned", "pinned": True, "created_at": "2026-10-01"},
    ]
    idle = recap.idle_lessons(lessons, {"b": "2026-12-10 10:00:00"}, now)
    assert [m["id"] for m in idle] == ["a"]


def run(rid, score, commit, failed=()):
    return {"id": rid, "score": score, "total": 61, "commit_sha": commit, "failed": list(failed)}


def test_eval_drop_needs_an_update():
    assert recap.eval_drop([run("1", 58, "a"), run("2", 55, "a")]) is None  # same code
    assert recap.eval_drop([run("1", 58, "a"), run("2", 57, "b")]) is None  # within noise
    drop = recap.eval_drop([run("1", 58, "a", ["x"]), run("2", 55, "b", ["x", "y"])])
    assert drop["failed"] == ["y"]  # only what newly fails


def test_suggestions_are_capped_ordered_and_never_repeated():
    t = recap.T["en"]
    runs = [run("1", 58, "a"), run("2", 55, "b")]
    groups = [[{"id": "r1", "text": "convert euros"}] * 4, [{"id": "r2", "text": "a joke"}] * 4]
    lessons = [{"id": "L1", "content": "Use Remove-Item"}, {"id": "L2", "content": "Be short"}]
    out = recap.make_suggestions(t, runs=runs, groups=groups, lessons=lessons, seen=set())
    assert [s["key"] for s in out] == ["eval:2", "skill:r1", "skill:r2"]  # at most 3
    assert "58/61 to 55/61" in out[0]["text"]
    seen = {s["key"] for s in out}
    again = recap.make_suggestions(t, runs=runs, groups=groups, lessons=lessons, seen=seen)
    assert [s["key"] for s in again] == ["lesson:L1", "lesson:L2"]
    covered = recap.make_suggestions(t, runs=[], groups=groups[:1], lessons=[], seen=set(),
                                     covered=lambda text: True)  # fmt: skip
    assert covered == []  # a skill already does it


# ---------- the recap ----------


def test_recap_sections_push_and_suggestions(vision):
    store = vision.store
    cid = store.create_conversation("chat")["id"]
    store.add_message(cid, "user", "What is the weather in Paris today?")
    lesson = store.add_memory("lesson", "Answer weather questions with the city name.")
    backdate(store, "memories", 40, f"id='{lesson['id']}'")
    vision.recaps.save_eval(report(7), commit="aaa")
    vision.recaps.save_eval(report(9), commit="bbb")
    seen = []
    vision.scheduler.listeners.append(seen.append)
    vision.router.script = [say("A calm week: you chatted once and Vision scored 9/10.")]

    rid, data = asyncio.run(recap.publish_recap(vision))
    item = vision.library.get(rid)
    assert item["kind"] == "recap" and item["title"].startswith("Recap · week of")
    for title in ("## Activity", "## Learning", "## Quality", "## Reliability", "## Suggestions"):
        assert title in item["answer"]
    assert item["answer"].startswith("A calm week")
    assert "Eval: 9/10" in item["answer"] and "(+2)" in item["answer"]
    assert "Starts: 0 (0 after a crash" in item["answer"]  # Phase 8's data
    assert data["push"] == "Recap: 9/10 (+2), 1 suggestion"
    assert seen[-1]["body"] == data["push"] and seen[-1]["link"] == f"library:{rid}"
    assert [s["kind"] for s in data["suggestions"]] == ["lesson"]
    assert "<svg" in data["chart"]
    # the intro prompt holds only real facts, in the week's language
    prompt = vision.router.calls[-1]["messages"][0]["content"]
    assert "in English" in prompt and "1 conversations" in prompt

    # the next recap does not repeat the suggestion; the model failing leaves no intro
    vision.router.script = []
    _rid2, data2 = asyncio.run(recap.publish_recap(vision))
    assert data2["suggestions"] == [] and vision.library.get(_rid2)["answer"].startswith("## ")
    assert vision.recaps.get_recap(rid)["suggestions"][0]["status"] == "new"


def test_recap_in_french_and_without_eval(vision):
    cid = vision.store.create_conversation("chat")["id"]
    for text in ("Quel temps fait-il à Paris ?", "Rappelle-moi d'appeler ma mère demain"):
        vision.store.add_message(cid, "user", text)
    result, data = asyncio.run(recap.build_recap(vision, intro=False))
    assert data["language"] == "fr" and "## Activité" in result.answer
    assert "pas encore lancée" in result.answer and data["push"].startswith("Bilan : no eval")


# ---------- the Sunday jobs ----------


def test_jobs_are_created_once_and_eval_waits_while_busy(vision, monkeypatch):
    sched = vision.scheduler
    for _ in range(2):
        for job in (recap.EVAL_JOB, recap.RECAP_JOB):
            sched.ensure_job(*job)
    jobs = {j["kind"]: j for j in sched.list_jobs()}
    assert len(sched.list_jobs()) == 2
    assert jobs["eval"]["when"] == "every Sunday at 19:00"
    assert jobs["recap"]["when"] == "every Sunday at 20:00"

    ran = []
    monkeypatch.setattr(recap, "run_eval", lambda v: ran.append(1) or {})
    eval_job = jobs["eval"]
    at = NOW.replace(hour=19, minute=1)
    vision.voice_state = lambda: "speaking"  # you are talking to Vision: wait
    assert asyncio.run(recap.run_weekly_job(vision, eval_job, at)) is False
    assert sched.get_job(eval_job["id"])["next_run"] == "2026-12-13 19:16:00" and not ran
    # the recap waits for an eval that has not run yet
    assert asyncio.run(recap.run_weekly_job(vision, jobs["recap"], NOW)) is False
    # still busy 6 hours later: the eval is skipped this week, never forced
    assert asyncio.run(recap.run_weekly_job(vision, eval_job, at + timedelta(hours=7))) is True
    assert not ran
    vision.voice_state = lambda: "idle"
    monkeypatch.setattr(recap, "busy_reason", lambda v: "")
    assert asyncio.run(recap.run_weekly_job(vision, eval_job, at)) is True and ran


def test_postponed_job_is_not_finished(vision, monkeypatch):
    job = vision.scheduler.ensure_job(*recap.EVAL_JOB)
    monkeypatch.setattr(recap, "busy_reason", lambda v: "the GPU is busy (90%)")
    vision.scheduler._exec(
        "UPDATE jobs SET next_run=? WHERE id=?",
        ((datetime.now() - timedelta(minutes=1)).strftime(TIME_FMT), job["id"]),
    )
    job = vision.scheduler.get_job(job["id"])
    monkeypatch.setattr(recap, "next_run", lambda s, now: now + timedelta(days=7))
    asyncio.run(briefing.run_job(vision, job))
    after = vision.scheduler.get_job(job["id"])
    assert after["last_run"] is None and after["next_run"] > job["next_run"]


def test_busy_reason(vision, monkeypatch):
    from core import operator

    monkeypatch.setattr(operator, "gpu_status", lambda: {"load_percent": 85})
    assert "GPU is busy" in recap.busy_reason(vision)
    monkeypatch.setattr(operator, "gpu_status", lambda: {"load_percent": 3})
    assert recap.busy_reason(vision) == ""
    vision.voice_state = lambda: "recording"
    assert "voice" in recap.busy_reason(vision)


# ---------- API ----------


def test_recap_api_and_suggestion_buttons(vision):
    from server import app as api

    store = vision.store
    lesson = store.add_memory("lesson", "Never use rm on Windows.")
    backdate(store, "memories", 40, f"id='{lesson['id']}'")
    saved = dict(api.state)
    api.state.clear()
    api.state.update(store=store, library=vision.library, vision=vision)
    try:
        client = TestClient(api.app, base_url="http://127.0.0.1:8765")
        rid = client.post("/api/recap").json()["id"]
        data = client.get(f"/api/recap/{rid}").json()
        key = data["suggestions"][0]["key"]
        assert key == f"lesson:{lesson['id']}" and data["suggestions"][0]["status"] == "new"
        assert client.get("/api/recap/nope").status_code == 404
        assert (
            client.post("/api/recap/suggestions/nope", json={"action": "keep"}).status_code == 404
        )
        r = client.post(f"/api/recap/suggestions/{key}", json={"action": "delete"})
        assert r.json() == {"ok": True} and store.get_memory(lesson["id"]) is None
        assert client.get(f"/api/recap/{rid}").json()["suggestions"][0]["status"] == "deleted"
    finally:
        api.state.clear()
        api.state.update(saved)


def test_reliability_section_uses_phase_8_summary(vision, monkeypatch):
    import sys
    import types

    class FakeStore:
        def __init__(self, base_dir=None):
            pass

        def summary(self, days):
            return {"starts": 3, "restarts_after_crash": 1, "server_deaths": 0,
                    "health_runs": 8, "health_failures": [{"name": "docker", "count": 2}],
                    "backups_made": 7, "backup_errors": [],
                    "last_backup": {"date": "2026-12-13", "size_mb": 12.5}}  # fmt: skip

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "core.reliability",
                        types.SimpleNamespace(ReliabilityStore=FakeStore))  # fmt: skip
    result, data = asyncio.run(recap.build_recap(vision, intro=False))
    assert "Starts: 3 (1 after a crash" in result.answer
    assert "failed: docker (2x)" in result.answer
    assert "Last backup: 2026-12-13 (12.5 MB); 7 made this week" in result.answer
    assert data["reliability"]["starts"] == 3


def test_reliability_section_with_real_phase_8_data(vision, tmp_path, monkeypatch):
    from core import reliability

    rs = reliability.ReliabilityStore(vision.store.base_dir)
    rs.record("start", after_crash=True, pid=1)
    rs.save_health([{"name": "ollama", "ok": False, "detail": "down", "seconds": 0.1}])
    rs.close()
    result, _data = asyncio.run(recap.build_recap(vision, intro=False))
    assert "Starts: 1 (1 after a crash" in result.answer
    assert "failed: ollama (1x)" in result.answer and "No backup yet" in result.answer


def test_recap_counts_study_reviews(vision):
    t = vision.study.add_topic("Docker networking", "beginner", None, "en")
    card = {"question": "Which address does Docker's DNS use?", "answer": "127.0.0.11",
            "evidence": "", "type": "open", "wrong": []}  # fmt: skip
    c = vision.study.add_card(t["id"], card, {"title": "Docs", "url": "https://docs.x"})
    result, _data = asyncio.run(recap.build_recap(vision, intro=False))
    assert "Study:" not in result.answer  # no review this week: no line
    for grade in ("yes", "almost", "no"):
        vision.study.grade(c["id"], grade)
    result, _data = asyncio.run(recap.build_recap(vision, intro=False))
    assert "Study: 3 cards reviewed (1 right, 1 almost, 1 missed)" in result.answer


def test_a_grown_eval_set_is_neither_a_drop_nor_a_gain():
    from core.recap import eval_drop

    old = {"score": 61, "total": 61, "commit_sha": "a", "failed": []}
    grown = {"score": 70, "total": 71, "commit_sha": "b", "failed": ["code: x"]}
    assert eval_drop([old, grown]) is None  # 1 new failure, below the alert threshold
    worse = {"score": 64, "total": 71, "commit_sha": "b", "failed": ["code: x"] * 7}
    assert eval_drop([old, worse])["new"] is worse
