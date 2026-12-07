"""Phase 7: MCP. Vision as a server (tools, token, local only) and as a client (tiers,
untrusted results, routing decided in code). Offline: no Docker, npx or network."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from conftest import FakeRouter, call, say
from mcp.client import Client

from core import mcp_server
from core.agent import RunContext
from core.mcp_client import Connector, Connectors, result_text, secret, tier_of
from core.mcp_server import MCPGate, authorized, build_server, vscode_setup
from core.orchestrator import ROUTE_PROMPT, Vision, route_template


def run(coro):
    return asyncio.run(coro)


def fake_vision(store, answer="Done."):
    async def handle(cid, message):
        store.add_message(cid, "user", message)
        return {"answer": f"{answer} ({message})"}

    skills = SimpleNamespace(store=SimpleNamespace(list=lambda status: [], get=lambda n: None))
    return SimpleNamespace(store=store, handle=handle, skills=skills)


# ---------- Vision as a server ----------
def test_server_exposes_the_chosen_tools_with_hints(store):
    async def go():
        async with Client(build_server(fake_vision(store))) as c:
            return {t.name: t for t in (await c.list_tools()).tools}

    tools = run(go())
    assert set(tools) == {
        "research",
        "search_library",
        "search_memory",
        "remember",
        "ask_vision",
        "list_skills",
        "run_skill",
    }
    assert tools["search_memory"].annotations.read_only_hint
    assert not tools["remember"].annotations.read_only_hint
    assert "reminder" not in json.dumps([t.name for t in tools.values()])  # not chosen


def test_memory_tools_search_and_add(store):
    store.add_memory("profile", "The user drinks green tea every morning.", "user")

    async def go():
        async with Client(build_server(fake_vision(store))) as c:
            found = await c.call_tool("search_memory", {"query": "green tea"})
            saved = await c.call_tool("remember", {"fact": "The user plays chess on Sundays."})
            short = await c.call_tool("remember", {"fact": "hi"})
            return result_text(found), result_text(saved), result_text(short)

    found, saved, short = run(go())
    assert "green tea" in found
    assert saved.startswith("Saved")
    assert "too short" in short
    chess = [m for m in store.list_memories() if "chess" in m["content"]]
    assert chess and chess[0]["source"] == "mcp"  # visible and editable in the dashboard


def test_ask_vision_runs_a_new_conversation(store):
    async def go():
        async with Client(build_server(fake_vision(store))) as c:
            return result_text(await c.call_tool("ask_vision", {"message": "What's on today?"}))

    assert run(go()) == "Done. (What's on today?)"
    assert store.list_conversations()[0]["title"].startswith("MCP: What's on today?")


def test_unknown_skill_is_refused(store):
    async def go():
        async with Client(build_server(fake_vision(store))) as c:
            return result_text(await c.call_tool("run_skill", {"name": "x", "arguments": {}}))

    assert "Unknown skill" in run(go())


def _scope(client="127.0.0.1", token=None):
    headers = [(b"authorization", f"Bearer {token}".encode())] if token else []
    return {"type": "http", "path": "/mcp", "client": (client, 5000), "headers": headers}


def test_http_needs_the_token_and_a_local_client(monkeypatch):
    monkeypatch.delenv(mcp_server.TOKEN_ENV, raising=False)
    assert authorized(_scope(token="x"))[0] == 503  # no token made yet: MCP is off
    monkeypatch.setenv(mcp_server.TOKEN_ENV, "s3cret")
    assert authorized(_scope())[0] == 401
    assert authorized(_scope(token="wrong"))[0] == 401
    assert authorized(_scope("100.64.0.7", token="s3cret"))[0] == 403  # e.g. over Tailscale
    assert authorized(_scope(token="s3cret")) is None


def test_gate_only_guards_mcp(monkeypatch):
    monkeypatch.setenv(mcp_server.TOKEN_ENV, "s3cret")
    seen, sent = [], []

    async def app(scope, receive, send):
        seen.append(("vision", scope["path"]))

    async def mcp_app(scope, receive, send):
        seen.append(("mcp", scope["path"]))

    async def send(msg):
        sent.append(msg)

    gate = MCPGate(app, lambda: mcp_app)
    run(gate({**_scope(), "path": "/api/health"}, None, send))
    run(gate(_scope(), None, send))  # no token
    run(gate({**_scope(token="s3cret"), "path": "/mcp/"}, None, send))
    assert seen == [("vision", "/api/health"), ("mcp", "/mcp")]
    assert sent[0]["status"] == 401


def test_vscode_setup_keeps_other_servers(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps({"servers": {"other": {"type": "stdio", "command": "x"}}}))
    vscode_setup(path)
    data = json.loads(path.read_text())
    assert set(data["servers"]) == {"other", "vision"}
    assert data["servers"]["vision"]["args"][-1] == "mcp"
    assert "token" not in path.read_text().lower()  # the bridge reads it from .env


# ---------- Vision as a client ----------
def _tool(name, read_only):
    ann = SimpleNamespace(read_only_hint=read_only)
    return SimpleNamespace(name=name, annotations=ann, description=name, input_schema=None)


def test_tiers_read_only_free_others_ask():
    assert tier_of(_tool("list_issues", True)) == 0
    assert tier_of(_tool("issue_write", False)) == 2
    assert tier_of(SimpleNamespace(name="x", annotations=None)) == 2  # unknown: ask
    assert tier_of(_tool("issue_write", False), {"issue_write": 3}) == 3


def test_secret_from_env_first_then_command(monkeypatch):
    monkeypatch.setenv("VISION_TEST_SECRET", "from-env")
    assert secret("VISION_TEST_SECRET", {"VISION_TEST_SECRET": ["nope"]}) == "from-env"
    monkeypatch.delenv("VISION_TEST_SECRET")
    py = ["python", "-c", "print('from-cmd')"]
    assert secret("VISION_TEST_SECRET", {"VISION_TEST_SECRET": py}) == "from-cmd"
    assert secret("VISION_TEST_SECRET") == ""


def test_missing_secret_is_reported(monkeypatch):
    monkeypatch.delenv("NO_SUCH_TOKEN", raising=False)
    c = Connector("gh", {"command": "docker", "env": {"T": "${NO_SUCH_TOKEN}"}})
    with pytest.raises(RuntimeError, match="T is not set"):
        c.params()


def test_result_text_marks_errors():
    ok = SimpleNamespace(content=[SimpleNamespace(text="hello")], is_error=False)
    bad = SimpleNamespace(content=[SimpleNamespace(text="404")], is_error=True)
    assert result_text(ok) == "hello"
    assert result_text(bad) == "ERROR: 404"


class FakeConnector(Connector):
    """A connector whose 'server' is a dict of functions (no process)."""

    def __init__(self, name, cfg, tools):
        super().__init__(name, cfg)
        self.funcs = tools
        self.tools = [_tool(n, ro) for n, (ro, _f) in tools.items()]
        self.calls = []

    @property
    def connected(self):
        return True

    async def connect(self):
        return None

    async def call(self, tool, args):
        self.calls.append((tool, args))
        return self.funcs[tool][1](**args)


def _github(store):
    gh = FakeConnector(
        "github",
        {"description": "issues on GitHub", "words": ["github", "issue", "issues"]},
        {
            "list_issues": (True, lambda repo: "#7 Voice stops after 15 s"),
            "issue_write": (False, lambda title: "created #8"),
        },
    )
    connectors = Connectors({})
    connectors.items = {"github": gh}
    return gh, connectors


def test_outside_results_mark_the_run_untrusted(store):
    gh, _ = _github(store)
    tools = {t.name: t for t in gh.as_tools()}
    ctx = RunContext(router=None)
    out = run(tools["list_issues"].func(ctx=ctx, repo="local-agents"))
    assert out.startswith("#7") and ctx.flags["untrusted"]
    assert tools["list_issues"].tier == 0 and tools["issue_write"].tier == 2


def test_router_offers_a_connector_only_when_named(store):
    gh, connectors = _github(store)
    router = FakeRouter(
        [
            say('{"route": "none", "query": "hello"}'),
            say("Hi!"),
            say('{"facts": []}'),
            say('{"route": "github", "query": "List my open issues on local-agents"}'),
            call("list_issues", repo="local-agents"),  # the github specialist
            say("One open issue: #7 Voice stops after 15 s."),
            say("You have one open issue: #7."),  # the brain
        ]
    )
    vision = Vision(store, router=router, connectors=connectors)
    cid = store.create_conversation("q")["id"]
    run(vision.handle(cid, "hello"))
    assert '"github"' not in router.calls[0]["messages"][0]["content"]
    assert "github" not in router.calls[0]["json_schema"]["properties"]["route"]["enum"]
    out = run(vision.handle(cid, "What issues are open on my GitHub?"))
    assert "github" in router.calls[3]["json_schema"]["properties"]["route"]["enum"]
    assert gh.calls == [("list_issues", {"repo": "local-agents"})]
    assert "#7" in out["answer"]
    # a connector task is not a fact about the user: no reflection afterwards
    assert len(router.calls) == 7
    vision.library.close()


def test_outside_writes_wait_for_approval(store):
    from core.approvals import ApprovalManager

    gh, connectors = _github(store)
    router = FakeRouter(
        [
            say('{"route": "github", "query": "Open an issue: voice stops"}'),
            call("issue_write", title="voice stops"),
            say("I could not create it: not approved."),
            say("The issue was not created."),
        ]
    )
    approvals = ApprovalManager(store, timeout=0.2)
    vision = Vision(store, router=router, approvals=approvals, connectors=connectors)
    cid = store.create_conversation("q")["id"]
    run(vision.handle(cid, "open a github issue: voice stops"))
    assert gh.calls == []  # never ran
    a = store.list_approvals()[0]
    assert (a["tool"], a["agent"], a["status"]) == ("issue_write", "github", "expired")
    vision.library.close()


def test_default_route_prompt_is_unchanged():
    # the fine-tuned model and the eval set saw this exact prompt
    assert "{connectors}" not in route_template() and "{routes}" not in route_template()
    assert route_template().count("{") == ROUTE_PROMPT.count("{") - 2


def test_tool_failures_are_explained(store):
    def broken(query, k=6):
        raise ConnectionError("Failed to connect to Ollama")

    store.search_memories = broken

    async def go():
        async with Client(build_server(fake_vision(store))) as c:
            return result_text(await c.call_tool("search_memory", {"query": "x"}))

    assert run(go()) == ("ERROR: ConnectionError: Failed to connect to Ollama. Is Ollama running?")


def test_change_tools_only_for_tasks_that_ask_for_a_change(store):
    _gh, connectors = _github(store)
    read = run(connectors.agent("github", "Which issues are open on my repo?"))
    write = run(connectors.agent("github", "Open a new issue: the voice stops"))
    assert set(read.tools) == {"list_issues"}
    assert set(write.tools) == {"list_issues", "issue_write"}


def test_context_fact_is_given_to_the_specialist(store):
    gh, connectors = _github(store)
    gh.context = "The user's GitHub login is octo: it is the owner of their repositories."
    agent = run(connectors.agent("github", "list my issues"))
    assert "login is octo" in agent.instructions
