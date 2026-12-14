import hashlib
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tools  # noqa: E402,F401  (registers tools)
from core.memory import MemoryStore  # noqa: E402
from core.router import ChatResult, ToolCall  # noqa: E402


def fake_embed(texts):
    """Deterministic bag-of-words vectors: similar texts -> similar vectors."""
    out = []
    for t in texts:
        v = [0.0] * 1024
        for w in t.lower().split():
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 1024] += 1
        n = math.sqrt(sum(x * x for x in v)) or 1
        out.append([x / n for x in v])
    return out


@pytest.fixture(autouse=True)
def offline_embeddings(monkeypatch):
    """Tests never reach Ollama: anything embedding by default (the Coder's file index)
    gets the bag-of-words vectors above."""
    monkeypatch.setattr("core.memory._ollama_embedder", lambda: fake_embed)


@pytest.fixture(autouse=True)
def log_folder(tmp_path_factory, monkeypatch):
    """Tests log to a temporary folder, never into your real logs/ (audit 2: they had
    written ~21,000 made-up events there)."""
    folder = tmp_path_factory.mktemp("logs")
    monkeypatch.setattr("core.logger._logs_dir", lambda: folder)
    return folder


@pytest.fixture(autouse=True)
def no_api_keys(monkeypatch):
    """Tests never reach a cloud model or a search API, whatever keys are in your .env."""
    for key in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
                "TAVILY_API_KEY"):  # fmt: skip
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def model_scores_file(tmp_path_factory, monkeypatch):
    """The weekly cloud-model scores (Phase 17) go to a temporary file in tests."""
    f = tmp_path_factory.mktemp("scores") / "model_scores.json"
    monkeypatch.setattr("core.model_choice.scores_file", lambda: f)
    return f


@pytest.fixture(autouse=True)
def built_projects_file(tmp_path_factory, monkeypatch):
    """Projects Vision builds (Phase 18) are listed in a temporary file in tests."""
    f = tmp_path_factory.mktemp("projects") / "projects.json"
    monkeypatch.setattr("core.projects.registry_file", lambda: f)
    return f


@pytest.fixture
def store(tmp_path):
    s = MemoryStore(base_dir=tmp_path, embed_fn=fake_embed, dedupe_distance=0.05)
    yield s
    s.close()


class FakeRouter:
    """Returns scripted ChatResults in order; records every request."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    cloud = False  # a test sets it to True for "a cloud key is set"

    def cloud_available(self):
        return self.cloud

    def public_cloud(self):
        return self.cloud

    async def chat(self, messages, **kw):
        self.calls.append({"messages": list(messages), **kw})
        item = self.script.pop(0)
        return item if isinstance(item, ChatResult) else ChatResult(item, [], "fake", "m")


def say(text):
    return ChatResult(text, [], "fake", "m")


def call(name, **args):
    return ChatResult("", [ToolCall("c_" + name, name, args)], "fake", "m")
