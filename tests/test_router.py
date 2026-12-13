import asyncio

import pytest

from core.router import (
    ChatResult,
    NoModelAvailable,
    OllamaProvider,
    ProviderError,
    Router,
    to_ollama,
    to_openai,
)

MSGS = [
    {"role": "user", "content": "hi"},
    {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": "c1", "name": "f", "args": {"a": 1}}],
    },
    {"role": "tool", "tool_call_id": "c1", "name": "f", "content": "ok"},
]


def test_converters():
    o = to_ollama(MSGS)
    assert o[1]["tool_calls"][0]["function"]["arguments"] == {"a": 1}
    assert o[2] == {"role": "tool", "content": "ok", "tool_name": "f"}
    oa = to_openai(MSGS)
    assert oa[1]["tool_calls"][0]["function"]["arguments"] == '{"a": 1}'
    assert oa[2]["tool_call_id"] == "c1"


def test_chatresult_json_strips_fences():
    assert ChatResult('```json\n{"a": 1}\n```').json() == {"a": 1}


class Fake:
    def __init__(self, name, local, behaviour, has_key=True):
        self.name, self.local, self.behaviour, self.has_key = name, local, behaviour, has_key
        self.used = 0

    def available(self):
        return self.has_key

    async def chat(self, model, *a):
        self.used += 1
        if isinstance(self.behaviour, Exception):
            raise self.behaviour
        return ChatResult(self.behaviour, [], self.name, model)


def make_router(providers, profile):
    r = Router()
    r.providers = {p.name: p for p in providers}
    r.profiles = {"general": profile, "reason": profile}
    return r


def test_cloud_skipped_unless_allowed():
    cloud, local = Fake("cloud", False, "from cloud"), Fake("local", True, "from local")
    r = make_router([cloud, local], ["cloud/x", "local/y"])
    assert asyncio.run(r.chat([], profile="reason")).content == "from local"
    assert asyncio.run(r.chat([], profile="reason", allow_cloud=True)).content == "from cloud"


def test_fallback_and_cooldown():
    cloud = Fake("cloud", False, ProviderError("rate limited", retry_after=60))
    local = Fake("local", True, "fallback")
    r = make_router([cloud, local], ["cloud/x", "local/y"])
    assert asyncio.run(r.chat([], allow_cloud=True)).content == "fallback"
    asyncio.run(r.chat([], allow_cloud=True))
    assert cloud.used == 1  # second call skipped: provider on cooldown


def test_missing_key_skipped_and_all_fail():
    nokey = Fake("cloud", False, "x", has_key=False)
    broken = Fake("local", True, ProviderError("down"))
    r = make_router([nokey, broken], ["cloud/x", "local/y"])
    with pytest.raises(NoModelAvailable):
        asyncio.run(r.chat([], allow_cloud=True))
    assert nokey.used == 0 and broken.used == 2  # local retried once


def test_ollama_all_layers_on_gpu_then_split_if_they_dont_fit():
    from types import SimpleNamespace

    import ollama

    cfg = {"ollama": {"host": "h", "timeout_seconds": 5, "num_ctx": 4096, "num_gpu": 99,
                      "keep_alive": "2h"}}  # fmt: skip
    p = OllamaProvider("ollama", {}, cfg)
    sent = []

    async def chat(**kw):
        sent.append(dict(kw["options"]))
        if "num_gpu" in kw["options"]:
            raise ollama.ResponseError("out of memory")
        assert kw["keep_alive"] == "2h"
        msg = SimpleNamespace(content="hi", tool_calls=None)
        return SimpleNamespace(message=msg, prompt_eval_count=3, eval_count=1)

    p.client = SimpleNamespace(chat=chat)
    res = asyncio.run(p.chat("m", [{"role": "user", "content": "x"}], None, None, 0))
    assert res.content == "hi"
    assert sent[0]["num_gpu"] == 99 and "num_gpu" not in sent[1]
    assert p.options["num_gpu"] == 99  # the next call tries the whole GPU again
