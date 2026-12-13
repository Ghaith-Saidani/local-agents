"""Model router: one call, many possible models.

Each request names a *profile* (fast / general / reason / code). The router walks
that profile's ordered list of "provider/model" entries and uses the first one
that is allowed and working:

- cloud providers are skipped unless the caller allows cloud,
- providers without an API key are skipped,
- a rate-limited provider is put on cooldown and skipped until it recovers,
- any error falls through to the next entry.

Messages use one internal format (OpenAI-like, arguments as dicts):
    {"role": "assistant", "content": "...", "tool_calls": [{"id", "name", "args"}]}
    {"role": "tool", "tool_call_id": "...", "name": "...", "content": "..."}
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property

import httpx
import ollama

from .config import load_config
from .logger import log_event


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class ChatResult:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0

    def as_message(self) -> dict:
        m = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            m["tool_calls"] = [
                {"id": c.id, "name": c.name, "args": c.args} for c in self.tool_calls
            ]
        return m

    def event(self, agent: str) -> dict:
        """The live "model used" step shown in the dashboard."""
        return {"type": "model", "agent": agent, "provider": self.provider, "model": self.model,
                "seconds": self.seconds}  # fmt: skip

    def json(self) -> dict:
        """Parse the content as JSON (for json_schema requests)."""
        text = self.content.strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("json").strip()
        return json.loads(text)


class ProviderError(Exception):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class NoModelAvailable(Exception):
    pass


def _new_id() -> str:
    return "call_" + uuid.uuid4().hex[:10]


# ---------- message format converters ----------


def to_ollama(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append(
                {
                    "role": "assistant",
                    "content": m.get("content") or "",
                    "tool_calls": [
                        {"function": {"name": c["name"], "arguments": c["args"]}}
                        for c in m["tool_calls"]
                    ],
                }
            )
        elif m["role"] == "tool":
            out.append({"role": "tool", "content": m["content"], "tool_name": m["name"]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def to_openai(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append(
                {
                    "role": "assistant",
                    "content": m.get("content") or "",
                    "tool_calls": [
                        {
                            "id": c["id"],
                            "type": "function",
                            "function": {"name": c["name"], "arguments": json.dumps(c["args"])},
                        }
                        for c in m["tool_calls"]
                    ],
                }
            )
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


# ---------- providers ----------


def ollama_options(cfg: dict | None = None) -> dict:
    """Settings every local chat sends: the same everywhere, since a call with other ones
    makes Ollama load the model again (~10 s)."""
    o = (cfg or load_config())["ollama"]
    return {k: o[k] for k in ("num_ctx", "num_gpu") if o.get(k)}


class OllamaProvider:
    local = True

    def __init__(self, name: str, pcfg: dict, cfg: dict):
        self.name = name
        self.host, self.timeout = cfg["ollama"]["host"], cfg["ollama"]["timeout_seconds"]
        self.options = ollama_options(cfg)
        self.keep_alive = cfg["ollama"].get("keep_alive")

    # HTTP clients are made on first use: each one takes ~0.25 s to set up (TLS certificates)
    @cached_property
    def client(self) -> ollama.AsyncClient:
        return ollama.AsyncClient(host=self.host, timeout=self.timeout)

    def available(self) -> bool:
        return True

    async def chat(
        self, model, messages, tools, json_schema, temperature, max_tokens=None
    ) -> ChatResult:
        options = {**self.options, "temperature": temperature}
        if max_tokens:
            options["num_predict"] = max_tokens
        call = dict(model=model, messages=to_ollama(messages), tools=tools or None,
                    format=json_schema, keep_alive=self.keep_alive)  # fmt: skip
        try:
            try:
                r = await self.client.chat(**call, options=options)
            except ollama.ResponseError:
                if "num_gpu" not in options:
                    raise
                # all layers did not fit on the GPU (another program uses it): let Ollama
                # split the model between the GPU and the CPU this time
                options.pop("num_gpu")
                r = await self.client.chat(**call, options=options)
        except Exception as e:
            raise ProviderError(f"{type(e).__name__}: {e}") from e
        calls = [
            ToolCall(_new_id(), c.function.name, dict(c.function.arguments or {}))
            for c in (r.message.tool_calls or [])
        ]
        return ChatResult(
            r.message.content or "",
            calls,
            self.name,
            model,
            r.prompt_eval_count or 0,
            r.eval_count or 0,
        )


class OpenAICompatibleProvider:
    """Gemini, Groq and OpenRouter all speak the OpenAI chat-completions format."""

    local = False

    def __init__(self, name: str, pcfg: dict, cfg: dict):
        self.name = name
        self.base_url = pcfg["base_url"].rstrip("/")
        self.key = os.getenv(pcfg["api_key_env"], "").strip()
        self.timeout = cfg["ollama"]["timeout_seconds"]

    @cached_property
    def http(self) -> httpx.AsyncClient:  # made on first use, like OllamaProvider.client
        return httpx.AsyncClient(timeout=self.timeout)

    def available(self) -> bool:
        return bool(self.key)

    async def chat(
        self, model, messages, tools, json_schema, temperature, max_tokens=None
    ) -> ChatResult:
        body = {"model": model, "messages": to_openai(messages), "temperature": temperature}
        if max_tokens:
            body["max_tokens"] = max_tokens
        if tools:
            body["tools"] = tools
        if json_schema:
            body["response_format"] = {"type": "json_object"}
        try:
            r = await self.http.post(
                f"{self.base_url}/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {self.key}"},
            )
        except httpx.HTTPError as e:
            raise ProviderError(f"{type(e).__name__}: {e}") from e
        if r.status_code == 429:
            ra = r.headers.get("retry-after", "")
            raise ProviderError(
                "rate limited", retry_after=float(ra) if ra.replace(".", "", 1).isdigit() else 60
            )
        if r.status_code >= 400:
            raise ProviderError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        msg = data["choices"][0]["message"]
        usage = data.get("usage") or {}
        calls = []
        for c in msg.get("tool_calls") or []:
            raw = c["function"].get("arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(c.get("id") or _new_id(), c["function"]["name"], args))
        return ChatResult(
            msg.get("content") or "",
            calls,
            self.name,
            model,
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
        )


PROVIDER_TYPES = {"ollama": OllamaProvider, "openai": OpenAICompatibleProvider}


async def ask(router, prompt: str, schema: dict | None = None, **kw) -> ChatResult:
    """One prompt in, one answer (JSON when a schema is given) out: the shape of most small
    model jobs here (routing, reflection, picking files...). Local and exact by default."""
    kw = {"profile": "fast", "temperature": 0, **kw}
    return await router.chat([{"role": "user", "content": prompt}], json_schema=schema, **kw)


# ---------- router ----------


class Router:
    def __init__(self, on_usage: Callable[..., None] | None = None):
        cfg = load_config()
        self.providers = {
            name: PROVIDER_TYPES[p["type"]](name, p, cfg) for name, p in cfg["providers"].items()
        }
        self.profiles: dict[str, list[str]] = cfg["profiles"]
        self.temperature = cfg["agent"]["temperature"]
        self.cooldown: dict[str, float] = {}
        self.on_usage = on_usage

    def cloud_available(self) -> bool:
        return any(not p.local and p.available() for p in self.providers.values())

    def candidates(self, profile: str, allow_cloud: bool) -> list[tuple[object, str]]:
        out = []
        for entry in self.profiles.get(profile) or self.profiles["general"]:
            pname, model = entry.split("/", 1)
            p = self.providers.get(pname)
            if p is None or not p.available():
                continue
            if not p.local and not allow_cloud:
                continue
            if self.cooldown.get(pname, 0) > time.time():
                continue
            out.append((p, model))
        return out

    def status(self) -> list[dict]:
        now = time.time()
        return [
            {
                "name": n,
                "local": p.local,
                "available": p.available(),
                "cooldown_seconds": max(0, round(self.cooldown.get(n, 0) - now)),
            }
            for n, p in self.providers.items()
        ]

    def _record(self, **data) -> None:
        log_event("llm_call", **data)
        if self.on_usage:
            try:
                self.on_usage(**data)
            except Exception as e:  # usage tracking must never break a request
                log_event("usage_error", error=str(e))

    async def chat(
        self,
        messages: list[dict],
        *,
        profile: str = "general",
        tools: list[dict] | None = None,
        allow_cloud: bool = False,
        json_schema: dict | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> ChatResult:
        cands = self.candidates(profile, allow_cloud)
        if not cands:
            raise NoModelAvailable(f"no model available for profile '{profile}'")
        temp = self.temperature if temperature is None else temperature
        errors = []
        for provider, model in cands:
            attempts = 2 if provider.local else 1  # local model may still be loading
            for _ in range(attempts):
                start = time.perf_counter()
                try:
                    res = await provider.chat(model, messages, tools, json_schema, temp, max_tokens)
                except ProviderError as e:
                    secs = round(time.perf_counter() - start, 2)
                    errors.append(f"{provider.name}/{model}: {e}")
                    self._record(
                        provider=provider.name,
                        model=model,
                        profile=profile,
                        tokens_in=0,
                        tokens_out=0,
                        seconds=secs,
                        ok=False,
                        error=str(e)[:300],
                    )
                    if e.retry_after:
                        self.cooldown[provider.name] = time.time() + e.retry_after
                        break
                    continue
                res.seconds = round(time.perf_counter() - start, 2)
                self._record(
                    provider=provider.name,
                    model=model,
                    profile=profile,
                    tokens_in=res.tokens_in,
                    tokens_out=res.tokens_out,
                    seconds=res.seconds,
                    ok=True,
                    error=None,
                )
                return res
        raise NoModelAvailable("all models failed: " + " | ".join(errors))
