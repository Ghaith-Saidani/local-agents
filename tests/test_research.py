"""Offline tests for web safety, the research pipeline, the library and watches."""

import asyncio
from datetime import datetime, timedelta

import pytest
from conftest import FakeRouter, call, say

from core.agent import RunContext
from core.approvals import ApprovalManager
from core.library import Library, fts_query
from core.orchestrator import Vision
from core.research import Researcher, SourcePool, bm25_rank, chunk_text, normalize_url
from core.web import BlockedURL, Page, SearchHit, check_url


# ---------- fakes ----------
class FakeWeb:
    def __init__(self, news_items=None):
        self.fetched = []
        self.news_items = news_items or []

    def search(self, q, n=5):
        return [
            SearchHit("NFL 2026 schedule", "https://sports.example.org/nfl", "scores", "web"),
            SearchHit("Qt 6.10 released", "https://qt.example.org/blog/qt-6-10#top", "", "web"),
            SearchHit("Video", "https://www.youtube.com/watch?v=1", "", "web"),  # skipped
            SearchHit("Qt docs", "https://docs.example.org/qt610", "", "web"),
        ]

    def news(self, q, n=8, timelimit="w"):
        return self.news_items

    def wikipedia(self, q, lang="en", n=1):
        return [
            Page(
                "https://en.wikipedia.org/wiki/Qt",
                "Qt — Wikipedia",
                "Qt is a cross-platform application framework. " * 20,
            )
        ]

    def fetch(self, url):
        self.fetched.append(url)
        if "docs" in url:
            raise TimeoutError("slow site")
        return Page(
            url,
            "Qt 6.10 Released!",
            "Qt 6.10 adds a Flexbox layout and a SearchField control for QML. " * 15,
        )


def run(coro):
    return asyncio.run(coro)


# ---------- web safety ----------
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11434/api/tags",  # Ollama
        "http://localhost:8765/api/memories",  # Vision itself
        "http://192.168.1.1/admin",  # home router
        "http://10.0.0.5/",
        "http://169.254.169.254/latest/meta-data",  # cloud metadata
        "file:///C:/Windows/win.ini",
        "ftp://example.org/x",
    ],
)
def test_private_and_non_http_urls_blocked(url):
    with pytest.raises(BlockedURL):
        check_url(url)


# ---------- text helpers ----------
def test_chunking_and_ranking():
    text = "\n\n".join(f"Paragraph {i} about cooking pasta and tomato sauce." for i in range(40))
    text += "\n\nQt QML signals and slots connect objects in Qt applications."
    chunks = chunk_text(text, 300)
    assert all(len(c) <= 600 for c in chunks) and len(chunks) > 3
    best = bm25_rank("Qt signals slots", chunks)[0]
    assert "signals and slots" in chunks[best]


def test_source_pool_numbers_once_and_lists_cited():
    pool = SourcePool()
    a = Page("https://a.org/x#frag", "A", "t")
    assert pool.add(a) == 1 and pool.add(Page("https://A.org/x/", "A2", "t")) == 1
    assert pool.add(Page("https://b.org", "B", "t")) == 2
    assert [s["n"] for s in pool.cited("claim [2]. other")] == [2]
    assert normalize_url("https://a.org/x/#y") == "https://a.org/x"
    # no [n] in the answer -> fall back to the pages the model was given
    pool.given = {1}
    assert [s["n"] for s in pool.cited("an answer without citations")] == [1]


def test_answer_language_follows_question():
    from core.research import rules_for

    assert "Write in French" in rules_for("Quelles sont les nouveautés de Python 3.14 ?")
    assert "Write in English" in rules_for("What is new in Python 3.14?")


# ---------- pipeline ----------
def test_quick_research_cites_and_skips_bad_sources():
    web = FakeWeb()
    router = FakeRouter(
        [
            say('{"queries": ["qt 6.10 features"], "lang": "en", "fresh": false}'),
            say("Qt 6.10 adds a Flexbox layout [2] and is a cross-platform framework [1]."),
        ]
    )
    events = []

    async def emit(e):
        events.append(e)

    r = run(Researcher(router, web).quick("What is new in Qt 6.10?", emit))
    assert {s["n"] for s in r.sources} == {1, 2}
    assert r.sources[0]["url"].startswith("https://en.wikipedia.org")
    assert not any("youtube" in u for u in web.fetched)  # video sites skipped
    assert not any("nfl" in u for u in web.fetched)  # unrelated results skipped
    prompt = router.calls[1]["messages"][0]["content"]
    assert '<source n="2"' in prompt and "untrusted" in prompt
    assert prompt.index("<source") < prompt.index("Rules:")  # rules come last
    assert "Write in English" in prompt
    assert router.calls[1]["max_tokens"] == 450
    stages = [e["stage"] for e in events if e["type"] == "research"]
    assert stages[0] == "plan" and "read" in stages and stages[-1] == "write"


def test_digest_only_reports_new_articles():
    items = [
        SearchHit(f"News {i}", f"https://news.example.org/{i}", f"body {i}", "news", "2026-11-30")
        for i in range(3)
    ]
    web = FakeWeb(items)
    router = FakeRouter([say("- Something happened [1]\nWhy it matters: x")])
    seen = {normalize_url("https://news.example.org/0")}
    result, new = run(Researcher(router, web).digest("ai agents", seen))
    assert new == ["https://news.example.org/1", "https://news.example.org/2"]
    assert result.kind == "digest" and result.sources[0]["url"].endswith("/1")
    # nothing new -> no digest and no model call
    router2 = FakeRouter([])
    result2, new2 = run(
        Researcher(router2, web).digest("ai agents", {normalize_url(i.url) for i in items})
    )
    assert result2 is None and new2 == [] and router2.calls == []


# ---------- library & watches ----------
def test_library_save_search_delete(tmp_path):
    from core.research import ResearchResult

    lib = Library(tmp_path)
    rid = lib.save(
        ResearchResult(
            "quick",
            "Qu'est-ce que QML ?",
            "QML",
            "QML est un langage [1].",
            [{"n": 1, "title": "Qt", "url": "https://qt.io", "date": ""}],
        )
    )
    assert lib.get(rid)["sources"][0]["url"] == "https://qt.io"
    assert lib.search("qml langage")[0]["id"] == rid  # accent-insensitive FTS
    assert lib.search('"); DROP TABLE research; --') == []  # hostile input is harmless
    assert fts_query("") == ""
    assert lib.delete(rid) and lib.get(rid) is None and lib.search("qml") == []
    lib.close()


def test_watches_due_and_seen(tmp_path):
    lib = Library(tmp_path)
    w = lib.add_watch("Qt releases", 24)
    assert [x["id"] for x in lib.due_watches()] == [w["id"]]  # never run -> due
    lib.finish_watch_run(w["id"], ["https://n.org/a#x"])
    assert lib.due_watches() == []  # just ran
    assert lib.due_watches(datetime.now() + timedelta(hours=25))  # due again tomorrow
    assert lib.seen_urls(w["id"]) == {"https://n.org/a"}
    lib.update_watch(w["id"], enabled=False)
    assert lib.due_watches(datetime.now() + timedelta(days=9)) == []
    assert lib.delete_watch(w["id"]) and lib.list_watches() == []
    lib.close()


# ---------- orchestrator integration ----------
class FakeResearcher:
    async def quick(self, q, emit, allow_cloud=False):
        from core.research import ResearchResult

        return ResearchResult(
            "quick",
            q,
            q,
            "Answer from the web [1].",
            [{"n": 1, "title": "Src", "url": "https://src.org", "date": ""}],
        )


def test_research_tool_saves_flags_and_restores_sources(store):
    router = FakeRouter(
        [call("research", question="latest Qt?"), say("Qt news is out."), say('{"facts": []}')]
    )
    vision = Vision(store, router=router, researcher=FakeResearcher())
    vision.auto_route = False  # here the brain calls the tool itself
    cid = store.create_conversation("q")["id"]
    out = run(vision.handle(cid, "What's the latest Qt?"))
    assert "https://src.org" in out["answer"]  # source list put back
    assert vision.library.recent()[0]["question"] == "latest Qt?"
    assert "untrusted" in router.calls[1]["messages"][-1]["content"]
    assert "contains web content" in router.calls[2]["messages"][0]["content"]  # reflection


def test_writes_need_approval_after_web_content(store):
    router = FakeRouter([call("remember", fact="The user likes X"), say("ok")])
    approvals = ApprovalManager(store, timeout=0.2)
    vision = Vision(store, router=router, approvals=approvals, researcher=FakeResearcher())
    from core.agent import Agent

    brain = Agent("vision", "i", tools=["remember"])
    ctx = RunContext(router=router, approvals=approvals, store=store)
    ctx.flags["untrusted"] = True
    run(brain.run("remember this", ctx))
    assert store.list_memories() == []  # not approved -> not saved
    assert store.list_approvals()[0]["status"] == "expired"
    vision.library.close()


def test_router_sends_current_events_to_the_web_first(store):
    router = FakeRouter(
        [
            say('{"needs_web": true, "query": "latest F1 race winner"}'),  # routing decision
            say("Verstappen won [1]."),  # brain answers
            say('{"facts": []}'),  # reflection
        ]
    )
    vision = Vision(store, router=router, researcher=FakeResearcher())
    cid = store.create_conversation("q")["id"]
    out = run(vision.handle(cid, "Who won the last F1 race?"))
    brain_msgs = router.calls[1]["messages"]
    assert brain_msgs[-1]["role"] == "tool" and "WEB RESEARCH RESULT" in brain_msgs[-1]["content"]
    assert brain_msgs[-2]["tool_calls"][0]["args"] == {"question": "latest F1 race winner"}
    assert "https://src.org" in out["answer"]
    assert vision.library.recent()[0]["question"] == "latest F1 race winner"


def test_router_skips_web_for_chat_and_invented_sources_are_removed(store):
    router = FakeRouter(
        [
            say('{"needs_web": false, "query": ""}'),
            say("Hello!\n\nSources:\n1. [Fake](https://made-up.example.com/page)"),
            say('{"facts": []}'),
        ]
    )
    vision = Vision(store, router=router, researcher=FakeResearcher())
    cid = store.create_conversation("q")["id"]
    out = run(vision.handle(cid, "Hi Vision"))
    assert "made-up.example.com" not in out["answer"]
    assert out["answer"].startswith("Hello!") and "not backed by a real web search" in out["answer"]
    assert vision.library.recent() == []


def test_strip_keeps_answers_without_fake_sources():
    from core.orchestrator import strip_unverified_sources

    text = "Use list comprehensions.\n\nSources of truth: your own tests."
    assert strip_unverified_sources(text) == text
