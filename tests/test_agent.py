import asyncio

from conftest import FakeRouter, call, say

from core.agent import Agent, RunContext
from core.approvals import ApprovalManager
from core.orchestrator import Vision
from core.safety import safe_path


def run(coro):
    return asyncio.run(coro)


def test_tool_loop_and_events():
    router = FakeRouter([call("write_file", path="_t/a.txt", content="x"), say("done")])
    events = []

    async def emit(e):
        events.append(e["type"])

    agent = Agent("w", "instr", tools=["write_file"])
    assert run(agent.run("write it", RunContext(router=router, emit=emit))) == "done"
    assert events == ["thinking", "model", "tool_call", "tool_result", "thinking", "model"]
    assert router.calls[1]["messages"][-1]["content"].startswith("Wrote 1 characters")
    p = safe_path("_t/a.txt")
    p.unlink()
    p.parent.rmdir()


def test_max_steps():
    router = FakeRouter([call("list_files")] * 3)
    agent = Agent("w", "i", tools=["list_files"], max_steps=3)
    assert "stopped after 3 steps" in run(agent.run("loop", RunContext(router=router)))


def _approval_run(store, decision):
    p = safe_path("_appr.txt")
    p.write_text("keep?")
    router = FakeRouter([call("delete_file", path="_appr.txt"), say("ok")])
    approvals = ApprovalManager(store, timeout=5)
    agent = Agent("w", "i", tools=["delete_file"])

    async def main():
        async def emit(e):
            if e["type"] == "approval":
                asyncio.get_running_loop().call_soon(approvals.decide, e["id"], decision)

        return await agent.run("delete", RunContext(router=router, emit=emit, approvals=approvals))

    run(main())
    tool_msg = router.calls[1]["messages"][-1]["content"]
    existed = p.exists()
    if existed:
        p.unlink()
    return tool_msg, existed


def test_approval_denied_keeps_file(store):
    msg, existed = _approval_run(store, False)
    assert msg.startswith("DENIED") and existed
    assert store.list_approvals()[0]["status"] == "denied"


def test_approval_granted_deletes(store):
    msg, existed = _approval_run(store, True)
    assert msg == "Deleted _appr.txt" and not existed
    assert store.list_approvals()[0]["status"] == "approved"


def test_no_approver_blocks():
    router = FakeRouter([call("delete_file", path="x"), say("ok")])
    run(Agent("w", "i", tools=["delete_file"]).run("d", RunContext(router=router)))
    assert "no approver" in router.calls[1]["messages"][-1]["content"]


def test_orchestrator_memory_reflection_and_privacy(store):
    store.add_memory("profile", "Ghaith studies at Esprit", pinned=True)
    store.add_memory("lesson", "Always answer with short bullet points")
    router = FakeRouter(
        [
            say("Bonjour Ghaith!"),
            say('{"facts": [{"kind": "profile", "content": "Ghaith is building Vision"}]}'),
        ]
    )
    vision = Vision(store, router=router)
    vision.auto_route = False  # web routing is tested in test_research.py
    cid = store.create_conversation("hi")["id"]
    out = run(vision.handle(cid, "Salut, je construis Vision"))
    assert out["answer"] == "Bonjour Ghaith!"
    notes = router.calls[0]["messages"][-2]  # memories come just before the message (cache)
    assert notes["role"] == "system"
    system = notes["content"]
    assert "Ghaith studies at Esprit" in system and "short bullet points" in system
    assert router.calls[0]["allow_cloud"] is False
    assert [m["content"] for m in out["memories_saved"]] == ["Ghaith is building Vision"]
    assert [m["role"] for m in store.get_messages(cid)] == ["user", "assistant"]


def test_cloud_conversation_hides_personal_memory(store):
    store.add_memory("profile", "Ghaith lives in Tunis", pinned=True)
    store.add_memory("lesson", "Be concise", pinned=True)
    router = FakeRouter([say("ok"), say('{"facts": []}')])
    router.cloud_available = lambda: True
    vision = Vision(store, router=router)
    vision.auto_route = False  # web routing is tested in test_research.py
    cid = store.create_conversation("q", allow_cloud=True)["id"]
    run(vision.handle(cid, "question"))
    system = router.calls[0]["messages"][-2]["content"]
    assert "Tunis" not in system and "Be concise" in system
    assert router.calls[0]["allow_cloud"] is True and router.calls[0]["profile"] == "reason"
    assert router.calls[1]["profile"] == "fast" and not router.calls[1].get("allow_cloud")


def test_feedback_creates_lesson(store):
    router = FakeRouter([say('{"lesson": "Answer arithmetic carefully"}')])
    vision = Vision(store, router=router)
    vision.auto_route = False  # web routing is tested in test_research.py
    cid = store.create_conversation("m")["id"]
    store.add_message(cid, "user", "2+2?")
    mid = store.add_message(cid, "assistant", "5")
    lesson = run(vision.learn_from_feedback(mid, -1, "It's 4"))
    assert lesson["kind"] == "lesson" and lesson["content"] == "Answer arithmetic carefully"
    assert "It's 4" in router.calls[0]["messages"][0]["content"]


def test_warm_up_reads_the_same_prompt_start_as_a_message(store):
    router = FakeRouter([say("."), say("."), say('{"route": "none", "query": "q"}'), say("ok"),
                         say('{"facts": []}')])  # fmt: skip
    vision = Vision(store, router=router)
    run(vision.warm_up())
    run(vision.warm_up())  # within a minute: nothing more
    assert len(router.calls) == 2 and all(c["max_tokens"] == 1 for c in router.calls)
    route, brain = router.calls
    cid = store.create_conversation("q")["id"]
    run(vision.handle(cid, "hello"))
    real_route, real_brain = router.calls[2], router.calls[3]
    prefix = real_route["messages"][0]["content"].split("Conversation so far")[0]
    assert route["messages"][0]["content"].startswith(prefix)
    assert brain["messages"][0] == real_brain["messages"][0]  # persona, then...
    assert brain["tools"] == real_brain["tools"]  # ...the same tools: Ollama reuses them


def test_remember_request_is_saved_in_code_before_the_answer(store):
    router = FakeRouter(
        [
            say('{"facts": [{"kind": "profile", "content": "The user is allergic to peanuts."}]}'),
            say("C'est noté."),  # no reflection afterwards: the memory step already ran
        ]
    )
    vision = Vision(store, router=router)
    vision.auto_route = False
    cid = store.create_conversation("m")["id"]
    out = run(vision.handle(cid, "Note que je suis allergique aux arachides."))
    assert [m["content"] for m in out["memories_saved"]] == ["The user is allergic to peanuts."]
    assert "explicitly asked to remember" in router.calls[0]["messages"][0]["content"]
    tool_msg = router.calls[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and "allergic to peanuts" in tool_msg["content"]
    assert len(router.calls) == 2


def test_remember_request_keeps_the_users_words_when_the_model_finds_nothing(store):
    router = FakeRouter([say('{"facts": []}'), say("Noted.")])
    vision = Vision(store, router=router)
    vision.auto_route = False
    cid = store.create_conversation("m")["id"]
    out = run(vision.handle(cid, "Remember that I take the 8:10 train."))
    assert out["memories_saved"][0]["content"] == (
        "The user said: Remember that I take the 8:10 train."
    )


def test_recent_questions_go_to_the_web_in_code():
    from core.orchestrator import code_route

    p = ["local-agents"]
    for text in (
        "What is the latest version of Python?",
        "C'est quoi la dernière version de Docker ?",
        "Quelles sont les dernières nouvelles sur l'IA ?",
        "Who is currently the UN chief?",
    ):
        assert code_route(text, p) == "web", text  # fmt: skip
    for text in (
        "Explain the latest commit in local-agents",
        "Rewrite your latest answer shorter",
        "Remind me to check the latest build at 5",
        "Qu'est-ce qu'un nombre premier ?",
        "Résume ma dernière note",
    ):
        assert code_route(text, p) is None, text  # fmt: skip
