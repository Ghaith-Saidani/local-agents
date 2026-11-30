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
