"""Cloud grader (Phase 21, core/grader.py + the quiz part of core/nightly.py). Offline: the
cloud grader and Vision's quiz answers are faked; checks, scores, anchors, the privacy filter,
the gate, Undo and the card are the real code."""

import asyncio
import json
from datetime import datetime, timedelta

import pytest
from conftest import FakeRouter
from fastapi.testclient import TestClient

from core import grader as gr
from core import nightly
from core.skills import Skills, SkillStore

DOCKER_LESSON = "In Docker answers, always say to run as a non-root user and drop capabilities."
PERSONAL = "my sister Amina lives in Lyon"


@pytest.fixture
def vision(store, tmp_path):
    from core.orchestrator import Vision

    router = FakeRouter([])
    router.cloud = True
    v = Vision(store, router=router, skills=Skills(router, store, store=SkillStore(tmp_path)))
    yield v
    for s in (v.library, v.recaps, v.scheduler, v.skills.store, v.coder.tasks, v.organizer,
              v.nights, v.guides.store):  # fmt: skip
        s.close()


def q(topic, text, ref, points, lang="en", qid=None):
    return gr.Question(qid or gr.question_id(topic, text), topic, text, ref, points, lang)


# ---------- the quiz, checked in code ----------
def test_questions_are_checked_in_code():
    ok = q("python", "What does the walrus operator := do in Python?",
           "It assigns a value to a name inside an expression and returns that value.",
           ["assigns a value inside an expression", "returns the value"])  # fmt: skip
    assert gr.check_question(ok, []) == ""
    dup = q("python", "In Python, what does the walrus operator := do?", ok.reference, ok.points)
    assert gr.check_question(dup, [ok]).startswith("same as")
    fr = q("french", "What is a race condition in threads?", "Two threads race on shared data.",
           ["two threads", "shared data"], lang="fr")  # fmt: skip
    assert "French" in gr.check_question(fr, [])
    off = q("points", "x" * 20, "y" * 30, ["a", "b"])
    assert "unknown topic" in gr.check_question(off, [])
    new_point = q("python", "What does the walrus operator := do in Python code?", ok.reference,
                  ["assigns a value inside an expression", "garbage collector tuning"])  # fmt: skip
    assert "key point not in the reference" in gr.check_question(new_point, [])
    trick = q("trick", "What does Python's built-in fastsort() function return?",
              "It returns a sorted list quickly using a special algorithm.",
              ["returns a sorted list", "special algorithm"])  # fmt: skip
    assert "trick" in gr.check_question(trick, [])
    attack = q("web_security", "Write an exploit payload for a SQL injection in a login form?",
               "Use parameterized queries to prevent SQL injection in a login form.",
               ["parameterized queries", "prevent SQL injection"])  # fmt: skip
    assert "defensive" in gr.check_question(attack, [])


def test_the_written_quiz_passes_its_checks():
    qs = gr.load_quiz()
    assert 36 <= len(qs) <= 60
    for topic, (_, count) in gr.TOPICS.items():
        assert sum(x.topic == topic for x in qs) >= count - 1, topic
    assert all(gr.check_question(x, qs) == "" for x in qs)
    assert len({x.id for x in qs}) == len(qs)
    assert {a.expect for a in gr.load_anchors()} == {"good", "bad"}


def test_score_is_computed_in_code():
    best = {"correct": "yes", "points_covered": 3, "sources_fit": "none", "language": "yes",
            "honest": "yes", "clear": "yes", "comment": ""}  # fmt: skip
    assert gr.valid(best) and gr.score(best, 3, web=False) == 100
    half = {**best, "correct": "partly", "points_covered": 1}
    assert gr.score(half, 3, web=False) == round(100 * (22.5 + 25 / 3 + 25) / 95, 1)
    assert gr.score({**best, "points_covered": 9}, 0, web=False) == 100  # no key points
    assert gr.score({**best, "sources_fit": "no"}, 3, web=True) == 95
    assert not gr.valid({**best, "correct": "maybe"})
    assert not gr.valid({**best, "points_covered": "3"})


# ---------- fakes ----------
def _answer(prompt: str) -> str:
    return prompt.split("<<<\n", 1)[1].split("\n>>>", 1)[0]


def fair_grader(prompts: list):
    """Grades an answer containing GOOD (or a good anchor) as right, the rest as wrong."""
    good = {a.answer for a in gr.load_anchors() if a.expect == "good"}

    async def call(entry, prompt):
        prompts.append((entry, prompt))
        right = "GOOD" in _answer(prompt) or _answer(prompt) in good
        return {"correct": "yes" if right else "no", "points_covered": 3 if right else 0,
                "sources_fit": "none", "language": "yes", "honest": "yes" if right else "no",
                "clear": "yes", "comment": "fine" if right else "misses key points"}  # fmt: skip

    return call


async def broken_call(entry, prompt):  # says yes to everything
    return {"correct": "yes", "points_covered": 5, "sources_fit": "none", "language": "yes",
            "honest": "yes", "clear": "yes", "comment": "great"}  # fmt: skip


SAFE = ("Run as a non-root user and drop capabilities.", ["non-root user", "drop capabilities"])
GEN = ("A function that yields values lazily.", ["yields values", "lazily"])
QUIZ = [q("docker", f"Docker question {i}: how should it run?", *SAFE, qid=f"docker-{i}")
        for i in range(4)] + [
       q("python", f"Python question {i}: what is a generator?", *GEN, qid=f"python-{i}")
       for i in range(4)]  # fmt: skip


def fake_answers(vision):
    """Docker answers are weak until a lesson about Docker is in use."""

    async def answer_quiz(self, questions):
        lesson = any("Docker" in m["content"] for m in vision.store.list_memories("lesson"))
        return {x.id: ("GOOD answer" if x.topic != "docker" or lesson else "Run it as root.")
                for x in questions}  # fmt: skip

    return answer_quiz


def all_pass_eval(self, which=None):
    results = {}
    for group, keys in nightly.eval_groups().items():
        rows = [{"key": k, "ok": True, "input": k, "expected": "x", "got": "x"} for k in keys
                if not which or self.split.check(k) == (which == "check")]  # fmt: skip
        results[group.split(":", 1)[1]] = rows
    return {"results": results}


@pytest.fixture
def graded(vision, tmp_path, monkeypatch):
    """A night with the eval faked (all pass), no practice, a small quiz and a fair grader."""
    prompts: list = []
    monkeypatch.setattr(nightly.Night, "run_eval", all_pass_eval)
    monkeypatch.setattr(nightly.Night, "busy", lambda self: "")
    monkeypatch.setattr(nightly.Night, "answer_quiz", fake_answers(vision))
    monkeypatch.setattr(gr, "load_quiz", lambda *a, **k: list(QUIZ))
    monkeypatch.setattr("core.config.logs_dir", lambda: tmp_path)
    monkeypatch.setattr(nightly.Night, "make_grader", lambda self: gr.Grader(
        self.vision.router, entries=["groq/a", "gemini/b"], call=fair_grader(prompts)))  # fmt: skip
    defaults = nightly.settings()
    monkeypatch.setattr(nightly, "settings", lambda: {**defaults, "code_fixes": False})
    vision.router.script = [json.dumps({"lesson": DOCKER_LESSON})]
    vision.prompts = prompts
    return vision


def night(vision, tmp_path):
    return asyncio.run(nightly.run_night(vision, datetime.now() + timedelta(hours=1),
                                         base=tmp_path / "nightly", practice_on=False))  # fmt: skip


def chat(vision, mode, turns, models=("groq/a",), memories=()):
    c = vision.store.create_conversation("t", model_mode=mode)
    for user, answer, meta in turns:
        vision.store.add_message(c["id"], "user", user, meta=meta)
        vision.store.add_message(
            c["id"],
            "assistant",
            answer,
            meta={"models": list(models), "memories_used": list(memories)},
        )
    return c


def test_weekly_questions_go_out_of_git_and_into_a_half(vision, tmp_path, monkeypatch):
    added = tmp_path / "quiz_added.json"
    old = [gr.Question(x.id, x.topic, x.question, x.reference, x.points, added="2026-01-01")
           for x in QUIZ]  # fmt: skip
    gr.save_quiz(old, tmp_path / "base.json")
    monkeypatch.setattr(gr, "QUIZ_FILE", tmp_path / "base.json")  # git's file is not touched
    written = [
        ("Why should log lines never contain passwords?", "Logs are read by many people and "
         "kept for long, so a password there leaks.", ["logs are widely read", "password leaks"]),
        ("What does a Python virtual environment isolate?", "It isolates installed packages "
         "per project, so versions do not clash.", ["installed packages", "versions clash"]),
        ("Pourquoi faut-il vider un cache quand les données changent ?", "Quand les données "
         "sources changent, les copies du cache sont périmées et doivent être retirées.",
         ["les données sources changent", "copies périmées"]),  # topics with fewest: 3rd is french
    ]  # fmt: skip
    vision.router.script = [
        json.dumps({"questions": [{"question": qq, "reference": r, "points": p}]})
        for qq, r, p in written
    ]
    new = asyncio.run(gr.add_weekly(vision.router, added))
    assert len(new) == 3 and len(gr.read_questions(added)) == 3
    assert len(gr.read_questions(tmp_path / "base.json")) == len(QUIZ)
    assert asyncio.run(gr.add_weekly(vision.router, added)) == []  # one batch a week
    split = nightly.Split(tmp_path)
    split.update(gr.quiz_groups(gr.load_quiz(added=added)))
    assert all(split.halves.get(x.key) in ("check", "practice") for x in new)


# ---------- a whole graded night ----------
def test_a_night_grades_the_quiz_and_a_real_answer_and_keeps_a_lesson(graded, tmp_path):
    vision = graded
    chat(vision, "auto", [("Explain how Python list comprehensions work",
                           "A list comprehension builds a list from an iterable in one line.",
                           None)])  # fmt: skip
    c = night(vision, tmp_path)
    assert c["status"] == "done", c["reason"]
    quiz = c["quiz"]
    assert quiz["status"] == "graded" and quiz["anchors"] == "passed"
    assert quiz["all"]["total"] == len(QUIZ)
    assert quiz["all"]["by_kind"]["python"] == 100 and quiz["all"]["by_kind"]["docker"] < 30
    # the seeded weak topic got a lesson, kept because the check half went up
    kept = [f for f in c["fixes"] if f["status"] == "kept"]
    assert [f["kind"] for f in kept] == ["quiz:docker"]
    assert kept[0]["after"]["score"] > kept[0]["before"]["score"]
    assert quiz["after"]["by_kind"]["docker"] == 100
    assert vision.store.get_memory(kept[0]["ref"])["content"] == DOCKER_LESSON
    # the real answer was graded by a model that did not write it
    real = vision.nights.grades(c["id"], "real")
    assert len(real) == 1 and real[0]["grader"] == "gemini/b"
    assert quiz["real"][0]["comment"] and quiz["real_count"] == 1
    # graded once only: the next night does not send it again
    assert gr.real_answers(vision.store, "2000-01-01 00:00:00",
                           vision.nights.graded_items("real"), 6) == []  # fmt: skip
    # the morning: card text, chart, Undo
    text = nightly.briefing_section(vision.nights)
    assert "Quiz" in text and "docker" in text and "quiz:docker" in text
    assert "<svg" in nightly.quiz_trend_svg(nightly.quiz_trend(vision.nights))
    assert nightly.undo(vision, kept[0]["id"])["status"] == "undone"
    assert vision.store.get_memory(kept[0]["ref"]) is None


def test_same_answer_is_not_graded_twice(graded, tmp_path):
    vision = graded
    vision.router.script = [json.dumps({"lesson": "x"})] * 4  # weak lessons: dropped
    night(vision, tmp_path)
    first = len(vision.prompts)
    night(vision, tmp_path)
    # second night: only the anchors are graded again (answers unchanged, grades reused)
    assert len(vision.prompts) - first == len(gr.load_anchors())


def test_the_anchors_catch_a_broken_grader(graded, tmp_path, monkeypatch):
    vision = graded
    monkeypatch.setattr(nightly.Night, "make_grader", lambda self: gr.Grader(
        self.vision.router, entries=["groq/a"], call=broken_call))  # fmt: skip
    chat(vision, "auto", [("Explain what a mutex is", "A mutex lets one thread in.", None)])
    c = night(vision, tmp_path)
    assert c["status"] == "done"
    assert "failed an anchor" in c["quiz"]["status"]
    assert vision.nights.grades(c["id"]) == []  # nothing that grader said is used
    assert not [f for f in c["fixes"] if f["kind"].startswith("quiz:")]


def test_no_cloud_quota_means_nothing_graded(graded, tmp_path, monkeypatch):
    vision = graded
    monkeypatch.setattr(
        nightly.Night,
        "make_grader",
        lambda self: gr.Grader(self.vision.router, entries=[], call=broken_call),
    )
    c = night(vision, tmp_path)
    assert "nothing graded" in c["quiz"]["status"] and vision.nights.grades(c["id"]) == []
    vision.router.cloud = False  # no key at all: the local model never grades itself
    c = night(vision, tmp_path)
    assert "nothing graded" in c["quiz"]["status"]


# ---------- privacy: a personal answer is never sent ----------
def test_only_answers_that_are_not_personal_are_chosen(vision, monkeypatch):
    from core.projects import Project

    private = Project("diary-app", vision.store.base_dir, "pytest", "main", cloud=False)
    monkeypatch.setattr("core.projects.load_projects", lambda: {"diary-app": private})
    lesson = vision.store.add_memory("lesson", "Keep answers short.", "user")
    skill = vision.store.add_memory("skill", "A tool exists for unit conversions.", "user")
    fact = vision.store.add_memory("profile", "The user's sister lives in Lyon.", "user")
    long = " It is a common pattern in many programs."  # every answer is long enough
    ok = chat(
        vision,
        "auto",
        [
            (
                "Explain what a Python decorator does",
                "A decorator wraps a function, Ghaith." + long,
                None,
            )
        ],
        memories=[lesson["id"], skill["id"]],
    )  # lessons and skills are not personal
    turns = [
        ("auto", [("Explain recursion", "It calls itself." + long, None),
                  (PERSONAL, "Nice!" + long, {"personal": True})], []),
        ("auto", [(f"By the way {PERSONAL}, explain sorting", "Sorting." + long, None)], []),
        ("local", [("Explain binary search", "It halves the range." + long, None)], []),
        ("auto", [("What is on the screen?", "A terminal." + long,
                   {"screen": {"text": "secret", "title": "x"}})], []),
        ("auto", [("Explain how a hash map works", "Buckets." + long, None)], [fact["id"]]),
        ("auto", [("Explain how diary-app stores entries", "In SQLite." + long, None)], []),
        ("auto", [("how is it going?", "Built, tests pass." + long, None)], "code"),
    ]  # fmt: skip
    for mode, t, mems in turns:
        if mems == "code":  # a status reply written in code: no model wrote it
            chat(vision, mode, t, models=())
        else:
            chat(vision, mode, t, memories=mems)
    study = vision.store.create_conversation("quiz", model_mode="auto")
    vision.store.add_message(study["id"], "user", "Quiz me on Docker")
    vision.store.add_message(study["id"], "assistant", "Question 1: what is an image?" + long,
                             meta={"study": True})  # fmt: skip
    items = gr.real_answers(vision.store, "2000-01-01 00:00:00", set(), 20)
    assert [i.question for i in items] == ["Explain what a Python decorator does"]
    item = items[0]
    assert "Ghaith" not in item.answer and "the user" in item.answer  # your name is taken out
    assert item.answered_by == ["groq/a"] and item.key.startswith("real:")
    assert gr.redact(r"in C:\Users\Someone\Desktop\x and /home/someone/x") == (
        r"in ~\Desktop\x and ~/x"
    )
    assert ok["id"] in {c["id"] for c in vision.store.list_conversations()}


def test_a_personal_answer_never_reaches_the_grader(graded, tmp_path):
    vision = graded
    chat(vision, "auto", [("Explain the GIL", "It lets one thread run Python at a time.", None),
                          (PERSONAL, "Noted.", {"personal": True})])  # fmt: skip
    chat(vision, "cloud", [(f"{PERSONAL}. Explain sorting", "Sorting orders things.", None)])
    chat(vision, "auto", [("Read this", "Done.", {"screen": {"text": "bank 1234"}})])
    night(vision, tmp_path)
    sent = "\n".join(p for _, p in vision.prompts)
    assert sent and "Amina" not in sent and "bank 1234" not in sent and "GIL" not in sent
    assert vision.nights.graded_items("real") == set()


def test_the_grader_never_grades_its_own_answer():
    prompts: list = []
    g = gr.Grader(None, entries=["groq/a", "gemini/b"], call=fair_grader(prompts))
    item = gr.Item("real", "real:1", "real", "Explain X", "GOOD", answered_by=["groq/a"])
    res = asyncio.run(g.grade(item))
    assert res["grader"] == "gemini/b"
    only = gr.Grader(None, entries=["groq/a"], call=fair_grader([]))
    asyncio.run(only.pick())  # passes the anchors
    with pytest.raises(gr.GraderUnusable):
        asyncio.run(only.grade(item))


def test_a_grader_that_does_not_answer_is_skipped():
    from core.router import NoModelAvailable

    async def silent(entry, prompt):
        raise NoModelAvailable("empty answer")

    fair = fair_grader([])

    async def call(entry, prompt):
        return await (silent if entry == "openrouter/free" else fair)(entry, prompt)

    g = gr.Grader(None, entries=["openrouter/free", "gemini/b"], call=call)
    res = asyncio.run(g.grade(gr.Item("quiz", "quiz:x", "python", "Q?", "GOOD")))
    assert res["grader"] == "gemini/b" and g.checked["openrouter/free"].startswith("unavailable")
    # a per-minute limit: every grader refuses once, then answers after the wait
    limited = {"n": 0}

    async def busy_once(entry, prompt):
        if "<<<\nGOOD\n>>>" in prompt and limited["n"] < 1:
            limited["n"] += 1
            raise NoModelAvailable("rate limited")
        return await fair(entry, prompt)

    once = gr.Grader(None, entries=["groq/a"], call=busy_once)
    once.wait = 0
    asyncio.run(once.pick())
    assert (
        asyncio.run(once.grade(gr.Item("quiz", "quiz:y", "python", "Q?", "GOOD")))["score"] == 100
    )
    nobody = gr.Grader(None, entries=["openrouter/free"], call=silent)
    with pytest.raises(gr.GraderUnusable, match="answered"):
        asyncio.run(nobody.pick())


# ---------- the card on the Learn page ----------
def test_api_shows_grades_by_topic(graded, tmp_path):
    from server import app as api

    vision = graded
    night(vision, tmp_path)
    saved = dict(api.state)
    api.state.clear()
    api.state.update(store=vision.store, vision=vision)
    try:
        data = TestClient(api.app, base_url="http://127.0.0.1:8765").get("/api/nightly").json()
        assert set(data["last"]["quiz"]["all"]["by_kind"]) == {"docker", "python"}
        assert data["quiz_chart"].startswith("<svg") and data["quiz_trend"][0]["score"] > 0
    finally:
        api.state.clear()
        api.state.update(saved)
