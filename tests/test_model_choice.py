"""Phase 17: Vision picks local or cloud by itself (in code), and the best cloud model."""

import asyncio
import json

import pytest
from conftest import FakeRouter, say

from core import model_choice as mc
from core.orchestrator import Vision
from core.research import ResearchResult
from core.router import ChatResult, Router


def run(coro):
    return asyncio.run(coro)


# ---------- personal / hard ----------
@pytest.mark.parametrize(
    "text",
    [
        "what are my weather cities?",
        "where do I live?",
        "I am tired today",
        "remind me to stretch in 20 minutes",
        "remember that I prefer tea",
        "Quel est mon projet principal ?",
        "Où est-ce que je travaille ?",
        "j'ai mal à la tête",
        "note que je pars lundi",
    ],
)
def test_personal_messages(text):
    assert mc.personal(text)
    assert mc.choose("auto", text + " explain why", cloud_ready=True)[0] is False


@pytest.mark.parametrize(
    "text",
    [
        "How do I reverse a list in Python?",
        "Explain how a transformer works",
        "Compare SQLite and Postgres",
        "Explique-moi la photosynthèse",
        "Write a haiku about winter",
    ],
)
def test_general_hard_messages_go_to_the_cloud_in_auto(text):
    assert not mc.personal(text) and mc.hard(text)
    assert mc.choose("auto", text, cloud_ready=True)[0] is True


def test_easy_messages_stay_local():
    for text in ("hello", "What is 2+2?", "merci !"):
        assert mc.choose("auto", text, cloud_ready=True) == (
            False,
            "easy: the local model is enough",
        )
    assert mc.hard("hi", route="web") and mc.hard("x" * 300)


def test_modes_screen_keys_and_sticky_personal():
    hard = "Explain how a transformer works"
    assert mc.choose("local", hard, cloud_ready=True)[0] is False
    assert mc.choose("cloud", "my name?", cloud_ready=True)[0] is True  # your choice
    assert mc.choose("cloud", hard, cloud_ready=True, screen=True)[0] is False
    assert mc.choose("auto", hard, cloud_ready=False)[0] is False
    assert mc.choose("auto", hard, cloud_ready=True, was_personal=True)[0] is False


def test_project_code_goes_to_the_cloud_only_when_marked(monkeypatch):
    import core.projects as projects

    cfg = {"coder": {"projects": {"pub": {"path": ".", "cloud": True}}}, "paths": {}}
    monkeypatch.setattr(projects, "load_config", lambda: cfg)
    projects.register_project("priv", {"path": "."})  # built by Vision, private
    assert mc.project_cloud_ok("where is X in pub?")
    assert not mc.project_cloud_ok("where is X in priv?")
    assert not mc.project_cloud_ok("where is X?")  # two projects, none named


# ---------- conversations ----------
def test_modes_are_stored_and_old_switch_still_works(store):
    assert store.create_conversation("a")["model_mode"] == "auto"  # config default
    c = store.create_conversation("b", allow_cloud=True)
    assert c["model_mode"] == "cloud" and c["allow_cloud"] is True
    c = store.update_conversation(c["id"], model_mode="local")
    assert c["model_mode"] == "local" and c["allow_cloud"] is False
    assert store.update_conversation(c["id"], allow_cloud=True)["model_mode"] == "cloud"


# ---------- in a real message ----------
class Researcher:
    def __init__(self):
        self.cloud = []

    async def quick(self, q, emit, allow_cloud=False):
        self.cloud.append(allow_cloud)
        sources = [{"n": 1, "title": "S", "url": "https://s.org", "date": ""}]
        return ResearchResult("quick", q, q, "From the web [1].", sources)


def brain_call(router):
    return next(c for c in router.calls if c.get("profile") in ("general", "reason"))


def test_auto_personal_stays_local_and_the_conversation_too(store):
    store.add_memory("profile", "Lives in Lyon", pinned=True)
    router = FakeRouter([say('{"route": "none", "query": ""}'), say("You live in Lyon."),
                         say('{"facts": []}'), say('{"route": "none", "query": ""}'),
                         say("Transformers use attention."), say('{"facts": []}')])  # fmt: skip
    router.cloud = True
    events = []

    async def emit(e):
        events.append(e)

    vision = Vision(store, router=router)
    cid = store.create_conversation("q")["id"]
    run(vision.handle(cid, "where do I live?", emit))
    call = brain_call(router)
    assert call["allow_cloud"] is False and call["profile"] == "general"
    assert "Lyon" in json.dumps(call["messages"])  # local: your memories are used
    choice = next(e for e in events if e["type"] == "model_choice")
    assert choice == {"type": "model_choice", "cloud": False, "mode": "auto",
                      "why": "personal: stays local"}  # fmt: skip
    router.calls.clear()
    run(vision.handle(cid, "Explain how a transformer works"))  # hard, but this chat is personal
    assert brain_call(router)["allow_cloud"] is False


def test_auto_hard_general_message_uses_the_cloud_without_personal_memories(store):
    store.add_memory("profile", "Lives in Lyon", pinned=True)
    router = FakeRouter([say('{"route": "none", "query": ""}'), say("Attention."),
                         say('{"facts": []}')])  # fmt: skip
    router.cloud = True
    vision = Vision(store, router=router)
    cid = store.create_conversation("q")["id"]
    run(vision.handle(cid, "Explain how a transformer works"))
    call = brain_call(router)
    assert call["allow_cloud"] is True and call["profile"] == "reason"
    assert "Lyon" not in json.dumps(call["messages"])  # personal memories never sent


def test_auto_easy_message_upgraded_by_a_web_route(store):
    store.add_memory("profile", "Lives in Lyon", pinned=True)
    router = FakeRouter([say('{"route": "web", "query": "F1 winner"}'), say("X won [1]."),
                         say('{"facts": []}')])  # fmt: skip
    router.cloud = True
    researcher = Researcher()
    vision = Vision(store, router=router, researcher=researcher)
    cid = store.create_conversation("q")["id"]
    run(vision.handle(cid, "Who won the F1 race?"))  # short: "easy" until routed to the web
    assert researcher.cloud == [True]
    call = brain_call(router)
    assert call["allow_cloud"] is True and "Lyon" not in json.dumps(call["messages"])


def test_local_mode_and_no_keys_never_use_the_cloud(store):
    for cloud_ready, mode in ((True, "local"), (False, "auto")):
        router = FakeRouter([say('{"route": "web", "query": "q"}'), say("A [1]."),
                             say('{"facts": []}')])  # fmt: skip
        router.cloud = cloud_ready
        researcher = Researcher()
        vision = Vision(store, router=router, researcher=researcher)
        cid = store.create_conversation("q", model_mode=mode)["id"]
        run(vision.handle(cid, "Explain the latest F1 results"))
        assert researcher.cloud == [False] and brain_call(router)["allow_cloud"] is False


# ---------- which cloud model: Router.rank ----------
class P:
    def __init__(self, name, local=False):
        self.name, self.local = name, local

    def available(self):
        return True

    async def chat(self, model, *a):
        return ChatResult("ok", [], self.name, model)


def ranked(stats=None, scores=None, profile="reason", pcfg=None):
    r = Router(stats=lambda: stats or {}, scores=lambda: scores or {})
    r.providers = {n: P(n, n == "ollama") for n in ("groq", "gemini", "openrouter", "ollama")}
    r.pcfg = pcfg or {}
    r.profiles = {profile: ["groq/a", "gemini/b", "openrouter/c", "ollama/q"]}
    return [f"{p.name}/{m}" for p, m in r.candidates(profile, True)]


def test_rank_config_order_by_default_local_last():
    assert ranked() == ["groq/a", "gemini/b", "openrouter/c", "ollama/q"]


def test_rank_quality_then_speed():
    scores = {"groq/a": {"chat": 0.8}, "gemini/b": {"chat": 0.95}, "openrouter/c": {"chat": 0.8}}
    assert ranked(scores=scores)[0] == "gemini/b"
    stats = {"groq/a": {"today": 1, "avg_seconds": 4.0}, "openrouter/c": {"today": 1,
             "avg_seconds": 1.0}}  # fmt: skip
    assert ranked(stats, scores)[:3] == ["gemini/b", "openrouter/c", "groq/a"]
    # quality counts only when every model has a score (a new model is not ranked last)
    assert ranked(scores={"gemini/b": {"chat": 0.95}})[0] == "groq/a"
    assert ranked(scores=scores, profile="code")[0] == "groq/a"  # no code scores: config order


def test_rank_recent_failures_and_quota():
    stats = {"groq/a": {"today": 3, "failing": True}}
    assert ranked(stats)[:3] == ["gemini/b", "openrouter/c", "groq/a"]
    pcfg = {"groq": {"daily_requests": 100, "per_model": True},
            "openrouter": {"daily_requests": 50}}  # fmt: skip
    stats = {"groq/a": {"today": 95}, "openrouter/x": {"today": 30}, "openrouter/c": {"today": 16}}
    # Groq's model at 95/100, OpenRouter at 46/50 in all: both after Gemini
    assert ranked(stats, pcfg=pcfg) == ["gemini/b", "groq/a", "openrouter/c", "ollama/q"]


def test_model_stats_from_the_usage_log(store):
    for ok, secs in ((True, 1.0), (True, 3.0), (False, 0.0)):
        store.record_usage(provider="groq", model="a", profile="reason", tokens_in=1,
                           tokens_out=1, seconds=secs, ok=ok, error=None)  # fmt: skip
    st = store.model_stats()["groq/a"]
    assert st == {"today": 3, "failing": False, "avg_seconds": 2.0}  # a success too: not failing
    store.record_usage(provider="gemini", model="b", profile="reason", tokens_in=0, tokens_out=0,
                       seconds=60, ok=False, error="timeout")  # fmt: skip
    assert store.model_stats()["gemini/b"]["failing"] is True


def test_scores_saved_and_read(model_scores_file):
    mc.save_score("groq/a", "chat", 35, 37)
    mc.save_score("groq/a", "code", 5, 6)
    s = mc.load_scores()["groq/a"]
    assert s["chat"] == round(35 / 37, 3) and s["code_detail"] == "5/6"


def test_weekly_scoring_uses_one_model_at_a_time(monkeypatch):
    from core import evals

    r = Router()
    for n in ("groq", "gemini"):
        r.providers[n].key = "k"
    entries = dict(evals.cloud_entries(r))
    assert "groq/openai/gpt-oss-120b" in entries and "code" in entries["groq/openai/gpt-oss-120b"]
    assert not any(e.startswith(("openrouter", "ollama")) for e in entries)  # no key / local
    only = r.only("gemini/gemini-flash-lite-latest")
    assert set(map(tuple, only.profiles.values())) == {("gemini/gemini-flash-lite-latest",)}
    assert only.providers["groq"] is not r.providers["groq"]  # its own HTTP clients


def test_quota_left_and_scoring_skips_a_model_short_of_quota(monkeypatch):
    from types import SimpleNamespace

    from core import evals

    r = Router(stats=lambda: {"openrouter/x": {"today": 20}, "openrouter/y": {"today": 10},
                              "groq/qwen/qwen3.8-27b": {"today": 5}})  # fmt: skip
    assert r.quota_left("openrouter/openrouter/free") == 20  # 50 for all its free models
    assert r.quota_left("groq/qwen/qwen3.8-27b") == 95  # 100 per model
    assert r.quota_left("ollama/q") is None
    r.providers["openrouter"].key = "k"
    rows = evals.score_cloud_models(SimpleNamespace(router=r), tools=[])
    assert rows == [{"model": "openrouter/openrouter/free",
                     "skipped": "only 20 free requests left today (needs 52)"}]  # fmt: skip


def test_ranking_for_the_models_page():
    r = Router(stats=lambda: {}, scores=lambda: {"groq/qwen/qwen3.8-27b": {"chat_detail": "35/37"}})
    r.providers["groq"].key = "k"
    rank = r.ranking()
    assert rank["chat"] == [{"model": "groq/qwen/qwen3.8-27b", "score": "35/37", "left": 100}]
    assert (
        rank["code"][0]["model"] == "groq/openai/gpt-oss-120b" and rank["code"][0]["score"] is None
    )


def test_scoring_router_waits_out_a_short_pause(monkeypatch):
    import time

    import core.router as router_mod

    slept = []

    async def sleep(s):
        slept.append(s)
        r.cooldown.clear()  # the pause is over

    monkeypatch.setattr(router_mod.asyncio, "sleep", sleep)
    r = Router().only("groq/qwen/qwen3.8-27b")
    r.providers = {"groq": P("groq")}
    r.cooldown["groq"] = time.time() + 30  # rate limited: tokens per minute
    assert run(r.chat([], profile="reason", allow_cloud=True)).content == "ok"
    assert 29 < slept[0] <= 32


def test_scoring_router_retries_after_a_rate_limit(monkeypatch):
    import core.router as router_mod
    from core.router import ProviderError

    class Limited(P):
        calls = 0

        async def chat(self, model, *a):
            Limited.calls += 1
            if Limited.calls == 1:
                raise ProviderError("rate limited", retry_after=6)
            return ChatResult("ok", [], self.name, model)

    async def sleep(s):
        r.cooldown.clear()

    monkeypatch.setattr(router_mod.asyncio, "sleep", sleep)
    r = Router().only("groq/qwen/qwen3.8-27b")
    r.providers = {"groq": Limited("groq")}
    assert run(r.chat([], profile="reason", allow_cloud=True)).content == "ok"
    plain = Router()  # a normal router does not wait: the next model answers instead
    plain.profiles, plain.providers = {"reason": ["groq/m"]}, {"groq": Limited("groq")}
    Limited.calls = 0
    with pytest.raises(router_mod.NoModelAvailable):
        run(plain.chat([], profile="reason", allow_cloud=True))


def test_quota_left_trusts_the_providers_own_count():
    import time

    r = Router(stats=lambda: {"groq/qwen/qwen3.8-27b": {"today": 5}})
    r.providers["groq"].left["qwen/qwen3.8-27b"] = (12, time.time())  # other apps used it too
    assert r.quota_left("groq/qwen/qwen3.8-27b") == 12
    r.providers["groq"].left["qwen/qwen3.8-27b"] = (12, time.time() - 7200)  # stale: own log
    assert r.quota_left("groq/qwen/qwen3.8-27b") == 95


def test_an_unscored_model_never_passes_a_proven_one():
    scores = {"groq/a": {"code": 1.0}, "gemini/b": {"code": 0.71}}  # openrouter/c: no score
    stats = {"gemini/b": {"today": 1, "avg_seconds": 1.0}, "openrouter/c": {"today": 1,
             "avg_seconds": 4.5}}  # fmt: skip
    assert ranked(stats, scores, profile="code")[:3] == ["groq/a", "gemini/b", "openrouter/c"]
