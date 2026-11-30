"""Safety rules every file tool must go through.
(Approval of risky actions lives in core/approvals.py.)"""

from __future__ import annotations

from pathlib import Path, PureWindowsPath

from .config import workspace_dir


class SafetyError(Exception):
    pass


def safe_path(relative: str) -> Path:
    """Resolve a path inside workspace/ and refuse anything that escapes it
    (e.g. '../../Windows' or an absolute path like 'C:/...')."""
    # Windows rules on every OS: a drive ('C:'), UNC share or leading / or \ is an anchor.
    # (On Linux 'C:/x' would otherwise be a harmless-looking relative path.)
    if PureWindowsPath(relative).anchor:
        raise SafetyError(f"Path '{relative}' is absolute; use a path inside the workspace.")
    root = workspace_dir()
    target = (root / relative).resolve()
    if target != root and root not in target.parents:
        raise SafetyError(f"Path '{relative}' is outside the workspace folder.")
    return target
