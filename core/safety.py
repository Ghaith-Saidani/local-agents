"""Safety rules every file tool must go through.
(Approval of risky actions lives in core/approvals.py.)"""

from __future__ import annotations

from pathlib import Path

from .config import workspace_dir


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
