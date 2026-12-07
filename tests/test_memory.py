import pytest


def test_memory_crud_and_dedupe(store):
    m = store.add_memory("profile", "Ghaith prefers French for chat")
    assert m["kind"] == "profile" and not m["pinned"]
    assert store.add_memory("profile", "Ghaith prefers French for chat") is None  # duplicate
    store.add_memory("lesson", "Use Remove-Item instead of rm on Windows")
    assert len(store.list_memories()) == 2
    assert len(store.list_memories("lesson")) == 1

    u = store.update_memory(m["id"], content="Ghaith prefers English for code", pinned=True)
    assert u["pinned"] and "English" in u["content"]
    hits = store.search_memories("which language for code", k=1)
    assert hits[0]["id"] == m["id"]
    assert store.delete_memory(m["id"]) and store.get_memory(m["id"]) is None


def test_concurrent_writes_are_safe(store):
    """Many threads saving and searching at once: no crash, duplicates still caught."""
    from concurrent.futures import ThreadPoolExecutor

    # 20 facts with no words in common, each submitted twice
    facts = [f"alpha{i} beta{i} gamma{i} delta{i}" for i in range(20)] * 2

    def work(text):
        store.search_memories(text, k=3)
        return store.add_memory("profile", text)

    with ThreadPoolExecutor(max_workers=8) as pool:
        saved = [m for m in pool.map(work, facts) if m]
    assert len(saved) == 20 == len(store.list_memories())


def test_search_filters_kinds(store):
    store.add_memory("profile", "likes Qt and QML projects")
    store.add_memory("lesson", "answer about Qt with code examples")
    kinds = {m["kind"] for m in store.search_memories("Qt", kinds=("lesson",))}
    assert kinds == {"lesson"}


def test_invalid_kind(store):
    with pytest.raises(ValueError):
        store.add_memory("secret", "x")


def test_conversation_feedback_training(store):
    c = store.create_conversation("Hello there", allow_cloud=True)
    assert c["allow_cloud"] is True
    store.add_message(c["id"], "user", "What is 2+2?")
    a = store.add_message(c["id"], "assistant", "5")
    store.add_feedback(a, -1, "It is 4")
    assert store.previous_user_message(a)["content"] == "What is 2+2?"
    msgs = store.get_messages(c["id"])
    assert msgs[-1]["rating"] == -1 and msgs[-1]["correction"] == "It is 4"
    ex = store.training_examples()
    assert [(e["prompt"], e["answer"], e["rating"], e["correction"]) for e in ex] == [
        ("What is 2+2?", "5", -1, "It is 4")
    ]
    store.add_feedback(a, 1)  # a later rating replaces the earlier one
    assert [(e["message_id"], e["rating"]) for e in store.training_examples()] == [(a, 1)]
    store.delete_conversation(c["id"])
    assert store.list_conversations() == []


def test_usage_and_approvals(store):
    store.record_usage(
        provider="ollama",
        model="q",
        profile="general",
        tokens_in=10,
        tokens_out=5,
        seconds=1.5,
        ok=True,
        error=None,
    )
    s = store.usage_summary()[0]
    assert s["calls"] == 1 and s["tokens_out"] == 5 and s["today"] == 1
    aid = store.create_approval(
        tool="delete_file", args={"path": "a"}, tier=3, agent="workspace", conversation_id=None
    )
    assert store.list_approvals("pending")[0]["args"] == {"path": "a"}
    store.expire_stale_approvals()
    assert store.list_approvals("expired")[0]["id"] == aid


def test_pinned_filter_and_search_order(store):
    tea = store.add_memory("profile", "The user drinks green tea every morning.", pinned=True)
    store.add_memory("lesson", "Answer in short sentences.")
    assert [m["id"] for m in store.list_memories(pinned_only=True)] == [tea["id"]]
    assert store.list_memories("lesson", pinned_only=True) == []
    found = store.search_memories("green tea morning", k=2)
    assert found[0]["id"] == tea["id"] and found[0]["pinned"] is True
    assert [m["distance"] for m in found] == sorted(m["distance"] for m in found)


def test_cli_memory_kinds_match_the_store():
    import vision
    from core.memory import KINDS

    assert list(KINDS) == vision.KINDS
