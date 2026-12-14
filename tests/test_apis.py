"""Phase 16: free cloud models and the search API, with every response mocked (no network)."""

import asyncio
import json

import httpx
import pytest
from conftest import FakeRouter, say

from core import health
from core.research import Researcher
from core.router import KEY_REJECTED_PAUSE, OpenAICompatibleProvider, ProviderError, Router
from core.web import SearchHit, Tavily, WebClient, day

CFG = {"ollama": {"timeout_seconds": 5}}
PCFG = {"base_url": "https://api.example.org/v1/", "api_key_env": "TEST_KEY"}


def provider(monkeypatch, handler, **extra) -> OpenAICompatibleProvider:
    monkeypatch.setenv("TEST_KEY", "k-123")
    p = OpenAICompatibleProvider("groq", {**PCFG, **extra}, CFG)
    p.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return p


def chat(p):
    return asyncio.run(p.chat("m", [{"role": "user", "content": "hi"}], None, None, 0))


# ---------- cloud models ----------
def test_cloud_answer_and_tool_calls_parsed(monkeypatch):
    def handler(req):
        assert req.headers["authorization"] == "Bearer k-123"
        assert json.loads(req.content)["model"] == "m"
        msg = {"content": "", "tool_calls": [
            {"id": "c1", "function": {"name": "f", "arguments": '{"a": 1}'}}]}  # fmt: skip
        return httpx.Response(
            200,
            json={
                "choices": [{"message": msg}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 2},
            },
        )

    res = chat(provider(monkeypatch, handler))
    assert res.tool_calls[0].args == {"a": 1} and res.tokens_in == 7 and res.provider == "groq"


@pytest.mark.parametrize(
    ("status", "headers", "pause"),
    [
        (402, {}, KEY_REJECTED_PAUSE),
        (429, {"retry-after": "120"}, 120),
        (429, {}, 60),
        (401, {}, KEY_REJECTED_PAUSE),
        (403, {}, KEY_REJECTED_PAUSE),
    ],
)
def test_quota_and_bad_key_pause_the_provider(monkeypatch, status, headers, pause):
    p = provider(monkeypatch, lambda req: httpx.Response(status, headers=headers, text="no"))
    with pytest.raises(ProviderError) as e:
        chat(p)
    assert e.value.retry_after == pause


def test_cloud_answer_that_is_not_json_falls_through(monkeypatch):
    def reply(text):
        msg = {"content": text}
        return lambda req: httpx.Response(200, json={"choices": [{"message": msg}]})

    p = provider(monkeypatch, reply('Sure! Here it is: {"remarks": []} Hope it helps.'))
    res = asyncio.run(p.chat("m", [{"role": "user", "content": "x"}], None, {"type": "object"}, 0))
    assert res.json() == {"remarks": []}  # a sentence around the object is fine
    p = provider(monkeypatch, reply("I think the code looks good overall."))
    with pytest.raises(ProviderError, match="not JSON"):
        asyncio.run(p.chat("m", [{"role": "user", "content": "x"}], None, {"type": "object"}, 0))


def test_empty_answer_falls_through_and_model_options_are_sent(monkeypatch):
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    p = provider(monkeypatch, handler, model_options={"m": {"reasoning_effort": "low"}})
    with pytest.raises(ProviderError, match="empty answer"):
        chat(p)  # a reasoning model spent every token thinking
    assert sent[0]["reasoning_effort"] == "low"


def test_server_error_falls_through_without_pause(monkeypatch):
    p = provider(monkeypatch, lambda req: httpx.Response(503, text="busy"))
    with pytest.raises(ProviderError) as e:
        chat(p)
    assert e.value.retry_after is None


def test_missing_key_means_unavailable(monkeypatch):
    monkeypatch.delenv("TEST_KEY", raising=False)
    assert not OpenAICompatibleProvider("x", PCFG, CFG).available()


def test_public_jobs_need_a_key_and_the_setting():
    r = Router()
    assert not r.public_cloud()  # no key in tests
    r.providers["groq"].key = "k"
    assert r.cloud_available() and r.public_cloud()
    r.public_jobs = False
    assert not r.public_cloud()


def test_model_list_strips_prefix_and_checks_key_first(monkeypatch):
    seen = []

    def get(url, headers, timeout):
        seen.append(url)
        if url.endswith("/key"):
            return httpx.Response(200, json={"data": {}}, request=httpx.Request("GET", url))
        data = [{"id": "models/gemini-2.5-flash"}, {"id": "llama"}]
        return httpx.Response(200, json={"data": data}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    p = provider(monkeypatch, None, key_check="/key")
    assert p.models() == {"gemini-2.5-flash", "llama"}
    assert seen == ["https://api.example.org/v1/key", "https://api.example.org/v1/models"]


def test_health_check_per_provider(monkeypatch):
    assert "no key" in health.cloud_provider("groq")()
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setattr(OpenAICompatibleProvider, "models", lambda self: {"qwen/qwen3-32b"})
    with pytest.raises(RuntimeError, match="no longer offered"):
        health.cloud_provider("groq")()  # the other Groq models in config.yaml are "gone"
    want = {e.split("/", 1)[1] for prof in health.load_config()["profiles"].values()
            for e in prof if e.startswith("groq/")}  # fmt: skip
    monkeypatch.setattr(OpenAICompatibleProvider, "models", lambda self: want | {"other"})
    tried = []

    async def chat(self, model, *a):
        tried.append(model)
        if len(tried) == 1:
            raise ProviderError("HTTP 503: busy")  # a busy model: the next one is tried
        return say("ok")

    monkeypatch.setattr(OpenAICompatibleProvider, "chat", chat)
    assert "answers" in health.cloud_provider("groq")() and len(tried) == 2

    async def refused(self, model, *a):
        raise ProviderError("key rejected (HTTP 402)", 3600)

    monkeypatch.setattr(OpenAICompatibleProvider, "chat", refused)
    with pytest.raises(RuntimeError, match="no model answers"):
        health.cloud_provider("groq")()


# ---------- public-data jobs use the cloud by themselves ----------
def test_news_digest_uses_cloud_only_when_allowed():
    items = [SearchHit("News", "https://news.example.org/1", "body", "news", "2026-12-14")]

    class Web:
        def news(self, q, n=8, timelimit="w"):
            return items

        def fetch(self, url):
            raise TimeoutError

    for cloud in (False, True):
        router = FakeRouter([say("- x [1]\nWhy it matters: y")])
        router.cloud = cloud
        asyncio.run(Researcher(router, Web()).digest("ai", set()))
        assert router.calls[0]["allow_cloud"] is cloud
        assert router.calls[0]["profile"] == ("reason" if cloud else "general")


# ---------- search API ----------
def tavily(monkeypatch, handler) -> Tavily:
    monkeypatch.setenv("TAVILY_API_KEY", "tv-1")
    t = Tavily()
    sent = []

    def post(url, json, headers, timeout):
        sent.append(json)
        return handler(json)

    monkeypatch.setattr(httpx, "post", post)
    t.sent = sent
    return t


def test_tavily_results_and_news(monkeypatch):
    results = [{"title": "T", "url": "https://a.example.org", "content": "c",
                "published_date": "2026-12-13T10:00:00Z"}, {"title": "no url"}]  # fmt: skip
    t = tavily(monkeypatch, lambda body: httpx.Response(200, json={"results": results}))
    hits = t.search("python", 3)
    assert [h.url for h in hits] == ["https://a.example.org"] and hits[0].source == "web"
    news = t.search("python", 3, days=7)
    assert t.sent[1]["topic"] == "news" and t.sent[1]["days"] == 7
    assert news[0].date == "2026-12-13" and "tavily" in news[0].source
    assert day("Wed, 09 Dec 2026 10:00:00 GMT") == "2026-12-09" and day("") == ""


def test_tavily_used_up_month_pauses_it(monkeypatch):
    t = tavily(monkeypatch, lambda body: httpx.Response(432, text="plan limit"))
    assert t.search("x") == [] and not t.available()
    assert t.search("x") == [] and len(t.sent) == 1  # paused: not asked again


def test_tavily_without_key_does_nothing(monkeypatch):
    def post(*a, **k):
        raise AssertionError("no call without a key")

    monkeypatch.setattr(httpx, "post", post)
    assert Tavily().search("x") == []


def test_search_falls_back_to_tavily_only_when_engines_find_nothing(monkeypatch):
    import ddgs

    rows = []

    class DDGS:
        def text(self, q, max_results, backend):
            return rows

    monkeypatch.setattr(ddgs, "DDGS", DDGS)
    web = WebClient()
    web.tavily = type("T", (), {"search": lambda self, q, n, days=None: [SearchHit("T", "u")]})()
    assert web.search("x")[0].title == "T"  # every engine empty -> Tavily
    rows.append({"title": "D", "href": "https://d.example.org", "body": ""})
    assert web.search("x")[0].title == "D"  # engines work -> no credit spent


def test_models_page_says_why_a_provider_is_paused():
    class Refused:
        name, local = "cloud", False

        def available(self):
            return True

        async def chat(self, *a):
            raise ProviderError("key rejected (HTTP 402)", KEY_REJECTED_PAUSE)

    class Local:
        name, local = "ollama", True

        def available(self):
            return True

        async def chat(self, model, *a):
            return say("local answer")

    r = Router()
    r.providers = {"cloud": Refused(), "ollama": Local()}
    r.profiles = {"general": ["cloud/m", "ollama/q"]}
    assert asyncio.run(r.chat([], allow_cloud=True)).content == "local answer"
    status = {s["name"]: s for s in r.status()}["cloud"]
    assert status["paused_why"] == "key rejected (HTTP 402)" and status["cooldown_seconds"] > 3500


def test_requests_left_read_from_the_answer(monkeypatch):
    def handler(req):
        body = {"choices": [{"message": {"content": "ok"}}]}
        return httpx.Response(200, json=body, headers={"x-ratelimit-remaining-requests": "41"})

    p = provider(monkeypatch, handler)
    chat(p)
    assert p.left["m"][0] == 41
