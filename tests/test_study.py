"""Offline tests for study mode (Phase 12): card checks, Leitner boxes, grading, the quiz."""

import asyncio
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from conftest import FakeRouter, say
from fastapi.testclient import TestClient

from core.orchestrator import Vision
from core.research import ResearchResult
from core.study import (
    CardMaker,
    Quiz,
    StudyStore,
    briefing_lines,
    check_card,
    choices,
    grade_choice,
    grade_words,
    next_review,
    pick_passages,
    short_title,
    study_request,
)
from server import app as api

PASSAGE = (
    "Docker creates a default bridge network named bridge when it is installed. Containers "
    "attached to a user-defined bridge network can reach each other by container name, "
    "because Docker runs an embedded DNS server at 127.0.0.11. The host network driver "
    "removes network isolation between the container and the Docker host."
)
TODAY = date(2026, 12, 8)


def card(**over):
    raw = {
        "question": "Which IP address does Docker's embedded DNS server use?",
        "answer": "127.0.0.11",
        "evidence": "Docker runs an embedded DNS server at 127.0.0.11.",
        "source": 1,
        "type": "open",
        "wrong_1": "",
        "wrong_2": "",
        "wrong_3": "",
    }
    return {**raw, **over}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def study(tmp_path):
    s = StudyStore(tmp_path)
    yield s
    s.close()


def add(study, topic_id, **over):
    c, why = check_card(card(**over), PASSAGE, 1, "en", [])
    assert c, why
    study.update_topic(topic_id, status="ready")
    return study.add_card(topic_id, c, {"title": "Docker docs", "url": "https://docs.x/net"}, TODAY)


# ---------- card checks ----------
def test_good_card_passes():
    c, why = check_card(card(), PASSAGE, 1, "en", [])
    assert why == "" and c["answer"] == "127.0.0.11" and c["type"] == "open"


@pytest.mark.parametrize(
    "over, why",
    [
        ({"answer": "Port 8080 on every Kubernetes node"}, "answer not supported"),
        (
            {"evidence": "Docker was written in Rust by Google engineers."},
            "evidence not in passage",
        ),
        ({"source": 3}, "wrong source"),
        ({"source": None}, "wrong source"),
        ({"question": "?"}, "empty or too long"),
        (
            {
                "question": "Quelle adresse IP utilise le serveur DNS intégré de Docker ?",
                "answer": "l'adresse 127.0.0.11 du serveur DNS",
            },
            "wrong language",
        ),
        (
            {
                "question": "What does the host network driver remove from network isolation?",
                "answer": "host network driver",
            },
            "question gives the answer away",
        ),
    ],
)
def test_bad_cards_are_dropped(over, why):
    assert check_card(card(**over), PASSAGE, 1, "en", []) == (None, why)


def test_question_that_needs_its_page_is_dropped():
    q = card(question="Which IP address does the DNS server use in this setup?")
    assert check_card(q, PASSAGE, 1, "en", []) == (None, "question needs the passage")


def test_duplicate_card_is_dropped():
    known = ["What IP address does the Docker embedded DNS server use?"]
    assert check_card(card(), PASSAGE, 1, "en", known) == (None, "duplicate")


def test_french_card_from_english_passage_needs_numbers_and_evidence():
    fr = card(
        question="Quelle est l'adresse du serveur DNS intégré de Docker ?",
        answer="C'est 127.0.0.11.",
    )
    c, why = check_card(fr, PASSAGE, 1, "fr", [])
    assert c and why == ""
    wrong = card(question=fr["question"], answer="C'est 10.0.0.1.")
    assert check_card(wrong, PASSAGE, 1, "fr", []) == (None, "answer not supported")


def test_mcq_needs_three_distinct_wrong_answers():
    mcq = card(type="mcq", wrong_1="8.8.8.8", wrong_2="192.168.0.1", wrong_3="10.0.0.1")
    c, _ = check_card(mcq, PASSAGE, 1, "en", [])
    assert c["type"] == "mcq" and len(c["wrong"]) == 3
    weak = card(type="mcq", wrong_1="8.8.8.8", wrong_2="8.8.8.8", wrong_3="127.0.0.11")
    c, _ = check_card(weak, PASSAGE, 1, "en", [])
    assert c["type"] == "open" and c["wrong"] == []  # kept, as an open question
    long = card(
        type="mcq",
        answer="The embedded DNS server listens on 127.0.0.11 for containers",
        evidence="Docker runs an embedded DNS server at 127.0.0.11.",
        wrong_1="Host",
        wrong_2="None",
        wrong_3="Overlay",
    )
    assert check_card(long, PASSAGE, 1, "en", [])[0]["type"] == "open"  # length gives it away


# ---------- Leitner boxes ----------
def test_boxes_without_exam():
    box, due = next_review(1, "yes", TODAY)
    assert (box, due) == (2, TODAY + timedelta(days=3))
    assert next_review(4, "yes", TODAY) == (5, TODAY + timedelta(days=30))
    assert next_review(5, "yes", TODAY) == (5, TODAY + timedelta(days=30))  # top box
    assert next_review(3, "almost", TODAY) == (3, TODAY + timedelta(days=7))
    assert next_review(4, "no", TODAY) == (1, TODAY + timedelta(days=1))


def test_exam_date_shrinks_gaps_so_cards_come_back_before_it():
    exam = TODAY + timedelta(days=10)
    assert next_review(4, "yes", TODAY, exam) == (5, TODAY + timedelta(days=5))
    assert next_review(4, "yes", exam - timedelta(days=1), exam)[1] == exam  # daily at the end
    # a card is seen at least twice before the exam, from any box
    day, box, seen = TODAY, 5, 1
    while True:
        box, day = next_review(box, "yes", day, exam)
        if day >= exam:
            break
        seen += 1
    assert seen >= 2
    after = exam + timedelta(days=1)  # once the exam is past: normal gaps
    assert next_review(2, "yes", after, exam) == (3, after + timedelta(days=7))


# ---------- store, grading ----------
def test_store_due_grade_and_bad_card(study):
    t = study.add_topic("Docker networking", "beginner", None, "en")
    a = add(study, t["id"])
    b = add(
        study,
        t["id"],
        question="What is the default Docker network called?",
        answer="bridge",
        evidence="Docker creates a default bridge network named bridge",
    )
    assert [c["id"] for c in study.due_cards(today=TODAY)] == [a["id"], b["id"]]
    g = study.grade(a["id"], "yes", TODAY)
    assert g["box"] == 2 and g["due"] == "2026-12-11" and g["reviews"] == 1
    assert study.grade(b["id"], "no", TODAY)["lapses"] == 1
    assert [c["id"] for c in study.due_cards(today=TODAY)] == []
    assert study.due_summary(TODAY + timedelta(days=1)) == [("Docker networking", 1)]
    assert study.mark_bad(b["id"])
    assert [c["id"] for c in study.cards(t["id"])] == [a["id"]]
    assert study.due_summary(TODAY + timedelta(days=1)) == []
    assert study.review_stats("2000-01-01")["reviews"] == 2
    assert study.find_topic("docker")["id"] == t["id"]
    assert study.find_topic("kubernetes pods") is None


def test_mcq_choices_are_stable_and_graded_in_code(study):
    t = study.add_topic("Docker networking", "beginner", None, "en")
    c = add(study, t["id"], type="mcq", wrong_1="8.8.8.8", wrong_2="1.1.1.1", wrong_3="10.0.0.1")
    assert choices(c) == choices(study.get_card(c["id"])) and len(choices(c)) == 4
    assert grade_choice(c, "127.0.0.11") and not grade_choice(c, "8.8.8.8")


def test_briefing_line(study):
    assert briefing_lines(study, TODAY) is None  # no topic: no section
    t = study.add_topic("Docker networking", "beginner", None, "en")
    assert briefing_lines(study, TODAY) == "No cards due today."
    add(study, t["id"])
    assert briefing_lines(study, TODAY).startswith("- 1 card due (Docker networking)")


# ---------- chat words ----------
@pytest.mark.parametrize(
    "text, expected",
    [
        ("quiz me on Docker networking", ("Docker networking", "intermediate", True)),
        ("Vision, quiz me", ("", "intermediate", True)),
        ("Interroge-moi sur les réseaux Docker", ("réseaux Docker", "intermediate", True)),
        ("quiz me on Kubernetes for a beginner", ("Kubernetes", "beginner", True)),
        ("révise ce texte", ("ce texte", "intermediate", False)),
        ("what is a quiz?", None),
    ],
)
def test_study_request(text, expected):
    assert study_request(text) == expected


def test_grade_words():
    assert grade_words("Yes.") == "yes"
    assert grade_words("oui") == "yes"
    assert grade_words("presque") == "almost"
    assert grade_words("not quite") == "almost"
    assert grade_words("No, I didn't") == "no"
    assert grade_words("hmm") is None


# ---------- the quiz (chat and voice use the same path) ----------
def test_quiz_flow(study):
    t = study.add_topic("Docker networking", "beginner", None, "en")
    mcq = add(study, t["id"], type="mcq", wrong_1="8.8.8.8", wrong_2="1.1.1.1", wrong_3="10.0.0.1")
    add(
        study,
        t["id"],
        question="What is the default Docker network called?",
        answer="bridge",
        evidence="Docker creates a default bridge network named bridge",
    )
    quiz = Quiz(study, size=5)
    first = quiz.start("conv", "en", t)
    assert "2 cards" in first and "Question 1 of 2" in first and "A) " in first
    letter = "ABCD"[choices(mcq).index("127.0.0.11")]
    assert quiz.turn("conv", "banana")[0].startswith("Answer with A, B, C or D")
    reply, listen = quiz.turn("conv", letter)
    assert reply.startswith("Right!") and "Question 2 of 2" in reply and listen
    reply, listen = quiz.turn("conv", "the bridge one")  # open: answer shown with its source
    assert "The answer: bridge" in reply and "Docker docs" in reply and listen
    assert quiz.turn("conv", "hmm")[0] == "Please say yes, almost or no."
    reply, listen = quiz.turn("conv", "yes")
    assert "Done: 2 of 2 right" in reply and not listen
    assert quiz.turn("conv", "anything") is None  # the chat is normal again
    assert study.get_card(mcq["id"])["box"] == 2


def test_quiz_stop_bad_card_and_practice(study):
    t = study.add_topic("Docker networking", "beginner", None, "en")
    c = add(study, t["id"])
    quiz = Quiz(study, size=5)
    assert "Question 1 of 1" in quiz.start("conv", "en", t)
    reply, listen = quiz.turn("conv", "bad card")
    assert reply.startswith("Card removed.") and not listen
    assert study.get_card(c["id"])["status"] == "bad"
    c2 = add(
        study,
        t["id"],
        question="What does the host network driver remove?",
        answer="network isolation",
        evidence="The host network driver removes network isolation",
    )
    study.grade(c2["id"], "yes")  # not due any more: the quiz practises ahead
    assert quiz.start("conv", "fr", t).startswith("Aucune carte à revoir")
    assert quiz.turn("conv", "stop") == ("Quiz arrêté : 0 sur 0 justes.", False)


def test_chat_quiz_needs_no_model_and_saves_no_memory(store):
    vision = Vision(store, router=FakeRouter([]))  # any model call would fail
    t = vision.study.add_topic("Docker networking", "beginner", None, "en")
    add(vision.study, t["id"])
    cid = store.create_conversation("quiz")["id"]
    events = []

    async def emit(ev):
        events.append(ev)

    out = run(vision.handle(cid, "quiz me on docker", emit))
    assert "Question 1 of 1" in out["answer"] and out["listen"]
    assert events[-1]["type"] == "answer" and events[-1]["listen"] is True
    out = run(vision.handle(cid, "127.0.0.11"))
    assert "The answer: 127.0.0.11" in out["answer"]
    out = run(vision.handle(cid, "yes"))
    assert "Done: 1 of 1 right" in out["answer"] and not out["listen"]
    assert store.list_memories() == []
    assert len(store.get_messages(cid)) == 6


def test_chat_starts_building_for_a_new_topic(store):
    vision = Vision(store, router=FakeRouter([]))
    started = []
    vision.build_cards = started.append
    cid = store.create_conversation("quiz")["id"]
    out = run(vision.handle(cid, "quiz me on Kubernetes pods"))
    assert "making about 20 question cards" in out["answer"] and not out["listen"]
    topic = vision.study.get_topic(started[0])
    assert topic["name"] == "Kubernetes pods" and topic["status"] == "building"
    assert "still being made" in run(vision.handle(cid, "quiz me on kubernetes"))["answer"]


# ---------- making cards ----------
class FakeResearcher:
    async def deep(self, question, emit=None, allow_cloud=False):
        text = PASSAGE + " " * 10
        return ResearchResult(
            "deep",
            question,
            f"{question} report",
            "# Report",
            [],
            1.0,
            [
                {
                    "n": 1,
                    "title": "Docker docs",
                    "url": "https://docs.x/net",
                    "text": text,
                    "used": True,
                },
                {"n": 2, "title": "Short", "url": "https://s.x", "text": "too short", "used": True},
            ],
        )


def test_card_maker_keeps_checked_cards_only(study, tmp_path):
    from core.library import Library

    good = card()
    unsupported = card(question="What port does Kubernetes use?", answer="6443 on the API server")
    router = FakeRouter([say(json.dumps({"cards": [good, unsupported, good]}))])
    library = Library(tmp_path)
    notes = []
    maker = CardMaker(study, router, FakeResearcher(), library, lambda t, b: notes.append(b))
    t = study.add_topic("Docker networking", "beginner", None, "en")
    topic = run(maker.build(t["id"]))
    cards = study.cards(t["id"])
    assert [c["answer"] for c in cards] == ["127.0.0.11"]  # 1 unsupported, 1 duplicate dropped
    assert cards[0]["source_url"] == "https://docs.x/net"
    assert topic["status"] == "ready" and "1 answer not supported" in topic["note"]
    assert library.get(topic["research_id"])["kind"] == "deep"
    assert notes and "1 cards on Docker networking" in notes[0]
    assert router.calls[0]["profile"] == "reason" and router.calls[0]["allow_cloud"] is True
    library.close()


def test_pick_passages_prefers_used_and_caps_per_source():
    long = "Docker bridge network containers DNS. " * 10
    ps = [{"n": 1, "title": "a", "url": "u1", "text": long, "used": False} for _ in range(5)]
    ps.append({"n": 2, "title": "b", "url": "u2", "text": long, "used": True})
    picked = pick_passages(ps, "docker networking", limit=10)
    assert picked[0]["url"] == "u2" and len(picked) == 4  # 3 from u1 at most


# ---------- API ----------
@pytest.fixture
def client(store, study):
    saved = dict(api.state)
    api.state.clear()
    api.state.update(
        store=store, vision=SimpleNamespace(study=study, card_maker=SimpleNamespace(running=set()))
    )
    yield TestClient(api.app, base_url="http://127.0.0.1:8765")
    api.state.clear()
    api.state.update(saved)


def test_study_api(client, study):
    t = study.add_topic("Docker networking", "beginner", None, "en")
    mcq = add(study, t["id"], type="mcq", wrong_1="8.8.8.8", wrong_2="1.1.1.1", wrong_3="10.0.0.1")
    op = add(
        study,
        t["id"],
        question="What is the default Docker network called?",
        answer="bridge",
        evidence="Docker creates a default bridge network named bridge",
    )
    listed = client.get("/api/study").json()
    assert listed["due"] == 2 and listed["topics"][0]["cards"] == 2
    review = client.get(f"/api/study/review?topic_id={t['id']}").json()
    assert "answer" not in review[0] and len(review[0]["choices"]) == 4
    r = client.post(f"/api/study/cards/{mcq['id']}/answer", json={"choice": "8.8.8.8"}).json()
    assert r["correct"] is False and r["answer"] == "127.0.0.11" and r["box"] == 1
    assert (
        client.post(f"/api/study/cards/{op['id']}/answer", json={"choice": "x"}).status_code == 400
    )
    assert client.post(f"/api/study/cards/{op['id']}/reveal").json()["answer"] == "bridge"
    assert (
        client.post(f"/api/study/cards/{op['id']}/grade", json={"grade": "yes"}).json()["box"] == 2
    )
    assert client.delete(f"/api/study/cards/{op['id']}").json() == {"ok": True}
    assert client.post(f"/api/study/cards/{op['id']}/reveal").status_code == 404
    patch = client.patch(f"/api/study/topics/{t['id']}", json={"exam_date": "2026-12-20"})
    assert patch.json()["exam_date"] == "2026-12-20"
    assert (
        client.patch(f"/api/study/topics/{t['id']}", json={"exam_date": "soon"}).status_code == 422
    )
    assert client.delete(f"/api/study/topics/{t['id']}").json() == {"ok": True}
    assert client.get("/api/study").json() == {"topics": [], "due": 0}


def test_long_source_titles_are_shortened():
    glued = (
        "Docker Networking - Basics, Network Types & ExamplesDocker Networking Basics - "
        "Kev's Robots"
    )
    assert (
        short_title(glued)
        == "Docker Networking - Basics, Network Types & ExamplesDocker Networking Basics…"
    )
    assert short_title("Docker docs") == "Docker docs"
