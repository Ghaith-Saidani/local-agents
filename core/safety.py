"""Safety rules every tool must go through."""
from __future__ import annotations

from pathlib import Path

from .config import load_config, workspace_dir


class SafetyError(Exception):
    pass


def safe_path(relative: str) -> Path:
    """Resolve a path inside workspace/ and refuse anything that escapes it
    (e.g. '../../Windows' or an absolute path like 'C:/...')."""
    root = workspace_dir()
    target = (root / relative).resolve()
    if target != root and root not in target.parents:
        raise SafetyError(f"Path '{relative}' is outside the workspace folder.")
    return target


def confirm(tool_name: str, args: dict) -> bool:
    """Ask the human before a dangerous tool runs."""
    if not load_config()["safety"]["confirm_dangerous_tools"]:
        return True
    answer = input(f"\n[confirm] Agent wants to run {tool_name}({args}). Allow? [y/N] ")
    return answer.strip().lower() in {"y", "yes"}
