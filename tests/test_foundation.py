"""Offline tests: no Ollama needed."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tools  # noqa: E402,F401  (registers tools)
from core.safety import SafetyError, safe_path  # noqa: E402
from core.tools import REGISTRY  # noqa: E402


def test_tools_registered():
    assert {"list_files", "read_file", "write_file"} <= set(REGISTRY)


def test_schema_shape():
    s = REGISTRY["write_file"].schema()["function"]
    assert s["parameters"]["required"] == ["path", "content"]
    assert s["parameters"]["properties"]["content"]["type"] == "string"


@pytest.mark.parametrize("bad", ["../secret.txt", "../../Windows/win.ini", "C:/Windows/win.ini"])
def test_workspace_escape_blocked(bad):
    with pytest.raises(SafetyError):
        safe_path(bad)


def test_write_read_roundtrip():
    REGISTRY["write_file"].func("_test/hello.txt", "hi")
    assert REGISTRY["read_file"].func("_test/hello.txt") == "hi"
    assert "hello.txt" in REGISTRY["list_files"].func("_test")
    p = safe_path("_test/hello.txt")
    p.unlink()
    p.parent.rmdir()
