"""File tools. All paths are relative to workspace/ and cannot escape it."""

from core.safety import safe_path
from core.tools import tool

MAX_READ_CHARS = 20_000


@tool(tier=0)
def list_files(folder: str = ".") -> list:
    """List files and folders inside the workspace. 'folder' is relative to the workspace."""
    p = safe_path(folder)
    return sorted(f"{c.name}/" if c.is_dir() else c.name for c in p.iterdir())


@tool(tier=0)
def read_file(path: str) -> str:
    """Read a text file from the workspace."""
    text = safe_path(path).read_text(encoding="utf-8", errors="replace")
    if len(text) > MAX_READ_CHARS:
        return text[:MAX_READ_CHARS] + f"\n...[truncated, {len(text)} chars total]"
    return text


@tool(tier=1)
def write_file(path: str, content: str) -> str:
    """Create or overwrite a text file in the workspace."""
    p = safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} characters to {path}"


@tool(tier=3)
def delete_file(path: str) -> str:
    """Permanently delete a file from the workspace. Requires the user's approval."""
    p = safe_path(path)
    if not p.is_file():
        return f"ERROR: {path} is not a file"
    p.unlink()
    return f"Deleted {path}"
