"""Offline tests for tools and the workspace sandbox."""

import pytest

from core.safety import SafetyError, safe_path
from core.tools import REGISTRY


def test_tools_registered():
    assert {
        "list_files",
        "read_file",
        "write_file",
        "delete_file",
        "remember",
        "search_memory",
    } <= set(REGISTRY)


def test_schema_shape_and_ctx_hidden():
    s = REGISTRY["write_file"].schema()["function"]
    assert s["parameters"]["required"] == ["path", "content"]
    r = REGISTRY["remember"]
    assert r.wants_ctx and "ctx" not in r.parameters["properties"]


def test_tiers():
    assert REGISTRY["read_file"].tier == 0
    assert REGISTRY["write_file"].tier == 1
    assert REGISTRY["delete_file"].tier == 3


@pytest.mark.parametrize(
    "bad",
    [
        "../secret.txt",
        "../../Windows/win.ini",
        "C:/Windows/win.ini",
        "d:\\data\\x.txt",
        "C:relative.txt",
        "\\\\server\\share\\x",
        "/etc/passwd",
        "\\Windows\\win.ini",
    ],
)
def test_workspace_escape_blocked(bad):
    with pytest.raises(SafetyError):
        safe_path(bad)


def test_write_read_roundtrip():
    REGISTRY["write_file"].func("_test/hello.txt", "hi")
    assert REGISTRY["read_file"].func("_test/hello.txt") == "hi"
    assert "hello.txt" in REGISTRY["list_files"].func("_test")
    assert REGISTRY["delete_file"].func("_test/hello.txt") == "Deleted _test/hello.txt"
    safe_path("_test").rmdir()


def test_log_lines_stay_whole_when_threads_write_at_once(log_folder):
    """Audit 2: two threads appending at once used to cut each other's lines (Windows)."""
    import json
    from concurrent.futures import ThreadPoolExecutor

    from core.logger import log_event

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: log_event("test_line", i=i, pad="x" * 300), range(400)))
    lines = [json.loads(x) for f in log_folder.glob("*.jsonl") for x in f.open(encoding="utf-8")]
    assert sorted(r["i"] for r in lines) == list(range(400))
