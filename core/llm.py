"""Thin wrapper around the Ollama client: retries, timing and logging."""
from __future__ import annotations

import time

import ollama

from .config import load_config
from .logger import log_event


class LLM:
    def __init__(self, model: str | None = None):
        cfg = load_config()
        self.model = model or cfg["models"]["default"]
        self.think = cfg["models"].get("think", False)
        self.temperature = cfg["agent"]["temperature"]
        self.max_retries = cfg["ollama"]["max_retries"]
        self.client = ollama.Client(
            host=cfg["ollama"]["host"], timeout=cfg["ollama"]["timeout_seconds"]
        )

    def chat(self, messages: list[dict], tools: list[dict] | None = None):
        """Send a chat request. Returns the Ollama response message."""
        last_error = None
        for attempt in range(1, self.max_retries + 1):
            start = time.perf_counter()
            try:
                resp = self.client.chat(
                    model=self.model,
                    messages=messages,
                    tools=tools or None,
                    think=self.think,
                    options={"temperature": self.temperature},
                )
                elapsed = time.perf_counter() - start
                log_event(
                    "llm_call",
                    model=self.model,
                    seconds=round(elapsed, 2),
                    output_tokens=resp.get("eval_count"),
                    content=resp.message.content,
                    tool_calls=[
                        {"name": c.function.name, "args": c.function.arguments}
                        for c in (resp.message.tool_calls or [])
                    ],
                )
                return resp.message
            except Exception as e:  # network hiccup, model still loading, etc.
                last_error = e
                log_event("llm_error", model=self.model, attempt=attempt, error=str(e))
                time.sleep(2 * attempt)
        raise RuntimeError(f"LLM call failed after {self.max_retries} attempts: {last_error}")

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = load_config()["models"]["embedding"]
        return self.client.embed(model=model, input=texts).embeddings
