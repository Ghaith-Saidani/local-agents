"""Code projects the Coder may work on, and the isolated copies it works in.

Only projects listed under `coder.projects` in config.yaml are visible. The Coder never
edits your checkout: each task gets its own git worktree (a second working folder of the
same repository) under workspace/coder/, on its own branch `vision/<task>`. Your files,
your current branch and any uncommitted work stay untouched.

Commits use the repository's own git identity (you), with no extra trailers.
Pushing and opening pull requests are separate steps that need your approval.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from .config import PROJECT_ROOT, load_config, project_path
from .logger import log_event
from .safety import SafetyError

GIT_TIMEOUT = 120
MAX_SEARCH_LINES = 60
# a copy that matches nowhere is placed by likeness (fix/line-number-edits): how close it must
# be to the lines it replaces, and how much better than any other place
MIN_LIKENESS, MARGIN = 0.8, 0.1
# Folders never read as code (also when git can't list the files).
WALK_SKIP = {"node_modules", "dist", "build", ".venv", "venv", "__pycache__", "vendor"}


class GitError(Exception):
    pass


class CopyNotFound(ValueError):
    """The text to replace is nowhere in the file, even compared loosely."""


def run_cmd(cwd: Path, cmd: list[str], timeout: int = GIT_TIMEOUT) -> str:
    """Run a CLI without a shell; raise GitError with its message on failure."""
    r = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if r.returncode != 0:
        raise GitError((r.stderr or r.stdout).strip()[:1500] or f"{cmd[0]} failed")
    return r.stdout


def run_git(cwd: Path, *args: str, timeout: int = GIT_TIMEOUT) -> str:
    return run_cmd(cwd, ["git", *args], timeout)


def reindent(new: str, indent: str) -> str:
    """Small models copy `old` without its leading spaces and then write the extra lines of
    `new` relative to column 0. When the match starts after leading spaces, shift those lines
    by the same indentation."""
    if not indent or indent.strip():
        return new
    lines = new.split("\n")
    return "\n".join(line if i == 0 or not line else indent + line for i, line in enumerate(lines))


def replace_once(text: str | None, old: str, new: str, path: str) -> str:
    """Replace one exact snippet that must appear exactly once (so the edit is unambiguous).
    An empty `old` creates a new file. Windows line endings are kept."""
    if not old.strip():
        if text is not None:
            raise ValueError(f"{path} already exists: give the exact text to replace")
        return new
    if text is None:
        raise ValueError(f"{path} does not exist")
    if old.strip() == new.strip():  # seen live: the small model sent its fixed line as `old`
        raise ValueError(
            "`old` and `new` are the same: `old` must be the text as it is NOW in the file "
            "(copied from the excerpt), `new` the text you want instead"
        )
    crlf = "\r\n" in text
    body = text.replace("\r\n", "\n")
    old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
    count = body.count(old)
    at = body.find(old) + len(old)
    cut = not old.endswith("\n") and body[at : at + 1] not in ("", "\n")
    if count == 1 and "\n" in old.strip("\n") and cut:
        count = 0  # several lines copied, the last one cut short: not the same lines
    if count == 1:
        at = body.index(old)
        indent = body[body.rfind("\n", 0, at) + 1 : at]
        body = body[:at] + reindent(new, indent) + body[at + len(old) :]
    else:
        body = replace_lines(body, old, new, path, count)
    return body.replace("\n", "\r\n") if crlf else body


def unescape_edit(edit: dict) -> dict:
    """Small models sometimes escape twice in JSON, so a snippet arrives with literal '\\n'
    instead of line breaks. Undo that (tried only when the edit as sent doesn't match)."""
    old, new = str(edit.get("old", "")), str(edit.get("new", ""))
    if "\n" not in old and "\\n" in old:
        old, new = (
            s.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"') for s in (old, new)
        )
    return {**edit, "old": old, "new": new}


def check_syntax(path: str, text: str) -> None:
    """Refuse Python code that doesn't compile, with a message the model can act on."""
    if not path.endswith(".py"):
        return
    try:
        compile(text, path, "exec")
    except SyntaxError as e:
        line = (e.text or "").strip()
        hint = ""
        if "\\" in line:
            hint = " (in JSON, one backslash in code must be written as \\\\)"
        raise ValueError(f"syntax error in {path} line {e.lineno}: {e.msg}: {line}{hint}") from e


def _indent_of(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _loose(line: str) -> str:
    """A line as small models copy it: no indentation, and a docstring's triple quotes often
    come back as single ones (seen live in Phase 19)."""
    return line.strip().replace('"""', '"').replace("'''", "'")


def replace_lines(body: str, old: str, new: str, path: str, exact_count: int) -> str:
    """Fallback: match whole lines ignoring indentation, trailing spaces, blank lines and
    triple quotes (small models often get those wrong), then indent `new` like the matched
    lines."""
    lines = body.split("\n")
    want = [_loose(w) for w in old.strip("\n").split("\n") if w.strip()]
    filled = [i for i, x in enumerate(lines) if x.strip()]  # non-blank lines, in order
    loose = [_loose(lines[i]) for i in filled]
    hits = [
        (filled[k], filled[k + len(want) - 1] + 1)
        for k in range(len(filled) - len(want) + 1)
        if want and loose[k : k + len(want)] == want
    ]
    if len(hits) != 1:
        n = max(exact_count, len(hits))
        where = "was not found" if n == 0 else f"appears {n} times"
        raise CopyNotFound(f"the text to replace {where} in {path}; copy a few full lines exactly")
    start, end = hits[0]
    new_lines = new.strip("\n").split("\n")
    have, target = _indent_of(new_lines[0]), _indent_of(lines[start])
    shifted = (
        [(target + x.removeprefix(have)) if x.strip() else "" for x in new_lines]
        if new.strip()
        else []
    )
    return "\n".join(lines[:start] + shifted + lines[end:])


def _likeness(a: list[str], b: list[str]) -> float:
    """How alike two runs of lines are (0..1), ignoring indentation and blank lines."""
    a, b = [_loose(x) for x in a if x.strip()], [_loose(x) for x in b if x.strip()]
    return SequenceMatcher(None, "\n".join(a), "\n".join(b)).ratio()


def _rewritten_until(lines: list[str], new: list[str], start: int, end: int, seen) -> int:
    """Where the model's rewrite really ends: a copy cut short, with `new` rewriting the
    lines after it too (seen live: "rename average to mean" copied 4 lines and rewrote 11).
    Extended only to a shown line equal to the last line of `new`, when the longer stretch
    is more like `new`."""
    last = next((_loose(x) for x in reversed(new) if x.strip()), None)
    for k in range(end, len(lines)):
        if not seen[k]:
            break
        if _loose(lines[k]) == last:
            longer = _likeness(new, lines[start : k + 1])
            if longer >= MIN_LIKENESS and longer > _likeness(new, lines[start:end]):
                return k + 1
            break
    return end


def replace_near(text: str, old: str, new: str, path: str, shown: set[str]) -> str:
    """Replace the lines the model meant when its copy `old` matches nowhere (the local model
    copies loosely: 284 edits were rejected for that in the Phase 20 nights). Checked in code:
    only lines the model was shown, as it saw them (a stale copy is refused), at least
    MIN_LIKENESS alike, and clearly the best place (MARGIN over any other). `new` keeps the
    indentation the model gave `old`, shifted to where the lines really are."""
    crlf = "\r\n" in text
    lines = text.replace("\r\n", "\n").split("\n")
    want = old.replace("\r\n", "\n").strip("\n").split("\n")
    seen = [x.rstrip() in shown for x in lines]
    places = [
        (_likeness(want, lines[s : s + n]), s, s + n)
        for n in {max(1, len(want) + d) for d in (-1, 0, 1)}
        for s in range(len(lines) - n + 1)
        if all(seen[s : s + n]) and lines[s].strip() and lines[s + n - 1].strip()
    ]
    if not places:
        raise CopyNotFound(f"the text to replace was not found in {path}; copy a few full lines")
    best, start, end = max(places)
    rival = max((x[0] for x in places if x[2] <= start or x[1] >= end), default=0.0)
    if best < MIN_LIKENESS or best - rival < MARGIN:
        raise CopyNotFound(
            f"the text to replace was not found in {path}; copy a few full lines exactly"
        )
    new_lines = new.replace("\r\n", "\n").strip("\n").split("\n") if new.strip() else []
    end = _rewritten_until(lines, new_lines, start, end, seen)
    frame = next(x for x in want if x.strip())
    delta = len(_indent_of(lines[start])) - len(_indent_of(frame))
    shifted = [
        " " * max(0, len(_indent_of(x)) + delta) + x.lstrip() if x.strip() else ""
        for x in new_lines
    ]
    log_event("code_edit_near", path=path, likeness=round(best, 2), lines=f"{start + 1}-{end}")
    body = "\n".join(lines[:start] + shifted + lines[end:])
    return body.replace("\n", "\r\n") if crlf else body


def slugify(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].rstrip("-") or "task"


@dataclass(frozen=True)
class Project:
    name: str
    path: Path
    test_command: str
    base_branch: str
    format_command: str = ""  # run before the tests, so edits follow the project's style
    cloud: bool = False  # a public project: its code may go to a free cloud model
    base_image: str = ""  # Docker image its tests run on (default: coder.sandbox.base_image)


def registry_file() -> Path:
    """Projects Vision built (Phase 18): kept out of git, next to the memory."""
    return project_path(load_config()["paths"]["memory_dir"]) / "projects.json"


def built_projects() -> dict[str, dict]:
    f = registry_file()
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}


def register_project(name: str, entry: dict) -> None:
    """Add a project Vision built, so the Coder can work on it."""
    if name in load_projects():
        raise SafetyError(f"There is already a project named '{name}'.")
    projects = {**built_projects(), name: entry}
    registry_file().write_text(json.dumps(projects, indent=2), encoding="utf-8")


def load_projects() -> dict[str, Project]:
    """config.yaml's projects first (the default one stays first), then those Vision built
    (config.yaml wins a name clash)."""
    listed = load_config().get("coder", {}).get("projects") or {}
    built = {n: p for n, p in built_projects().items() if n not in listed}
    out = {}
    for name, p in {**listed, **built}.items():
        out[name] = Project(
            name=name,
            path=(PROJECT_ROOT / p["path"]).resolve(),
            test_command=p.get("test_command", "python -m pytest -q"),
            base_branch=p.get("base_branch", "main"),
            format_command=p.get("format_command", ""),
            cloud=bool(p.get("cloud")),
            base_image=p.get("base_image", ""),
        )
    return out


def named_in(text: str, project: str) -> bool:
    """Does the text name this project (as a word: "proj" is not in "project")?"""
    return re.search(rf"(?<![\w-]){re.escape(project)}(?![\w-])", text, re.IGNORECASE) is not None


def pick_project(text: str, earlier: list[str] = ()) -> str | None:
    """The project a message is about, decided in code: one it names, else the one named
    most recently in the conversation ("how do I test it?" after building one), else None
    (the default project)."""
    names = list(load_projects())
    for t in (text, *reversed(earlier)):
        found = [n for n in names if named_in(t, n)]
        if found:
            return found[0]
    return None


def get_project(name: str | None = None) -> Project:
    projects = load_projects()
    if not projects:
        raise SafetyError("No projects are enabled for the Coder (coder.projects in config.yaml).")
    if not name:
        return next(iter(projects.values()))
    if name not in projects:
        raise SafetyError(f"Project '{name}' is not enabled. Enabled: {', '.join(projects)}.")
    return projects[name]


class CodeWorkspace:
    """A folder of a project the Coder works in. Every path is checked to stay inside it."""

    def __init__(self, project: Project, branch: str, path: Path):
        self.project = project
        self.branch = branch
        self.path = path.resolve()
        self.shown: dict[str, set[str]] = {}  # path -> the lines the model was shown

    # ---------- lifecycle ----------
    @classmethod
    def create(
        cls, project: Project, task: str, task_id: str, name: str = "", base: str = ""
    ) -> CodeWorkspace:
        """A new worktree on a new branch, started from the project's base branch, or from
        `base` (a branch on GitHub: fetched first, e.g. to fix a failed CI run there)."""
        cfg = load_config()["coder"]
        name = slugify(name or task, 30)
        branch = f"{cfg.get('branch_prefix', 'vision/')}{name}-{task_id[:6]}"
        root = project_path(cfg.get("worktrees_dir", "workspace/coder"))
        path = root / f"{project.name}-{task_id[:6]}"
        start = project.base_branch
        if base:
            run_git(project.path, "fetch", "origin", base, timeout=180)
            start = f"origin/{base}"
        run_git(project.path, "worktree", "add", "-b", branch, str(path), start)
        return cls(project, branch, path)

    @classmethod
    def for_pull(cls, project: Project, number: int, task_id: str) -> CodeWorkspace:
        """A worktree on a pull request's head (works for PRs from forks too), with no branch
        of its own: for the reviewer's checks, removed right after them."""
        cfg = load_config()["coder"]
        root = project_path(cfg.get("worktrees_dir", "workspace/coder"))
        path = root / f"{project.name}-pr{int(number)}-{task_id[:6]}"
        run_git(project.path, "fetch", "origin", f"pull/{int(number)}/head", timeout=180)
        run_git(project.path, "worktree", "add", "--detach", str(path), "FETCH_HEAD")
        return cls(project, "", path)

    @classmethod
    def read_only(cls, project: Project) -> CodeWorkspace:
        """The project's own checkout, for questions (never edited). The branch is only a
        label: a folder git can't read (a worktree copy inside Docker) still answers."""
        branch = ""
        with contextlib.suppress(GitError):
            branch = run_git(project.path, "branch", "--show-current").strip()
        return cls(project, branch, project.path)

    def exists(self) -> bool:
        return (self.path / ".git").exists()

    def remove(self, delete_branch: bool = True) -> None:
        if self.path == self.project.path:
            raise SafetyError("refusing to remove the project's own checkout")
        if self.exists():
            run_git(self.project.path, "worktree", "remove", "--force", str(self.path))
        run_git(self.project.path, "worktree", "prune")
        if delete_branch:
            with contextlib.suppress(GitError):  # already gone
                run_git(self.project.path, "branch", "-D", self.branch)

    # ---------- files ----------
    def resolve(self, relative: str) -> Path:
        target = (self.path / relative.strip().lstrip("/\\")).resolve()
        if target != self.path and self.path not in target.parents:
            raise SafetyError(f"Path '{relative}' is outside the project.")
        if ".git" in target.relative_to(self.path).parts:
            raise SafetyError("The .git folder is off limits.")
        return target

    def files(self) -> list[str]:
        """Tracked files plus new untracked ones (respects .gitignore). Where git can't read
        the folder (a worktree copy inside Docker), every file outside hidden and build
        folders."""
        try:
            out = run_git(self.path, "ls-files", "--cached", "--others", "--exclude-standard")
            return sorted(set(out.splitlines()))
        except GitError:
            found = []
            for root, dirs, names in os.walk(self.path):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in WALK_SKIP]
                rel = Path(root).relative_to(self.path)
                found += [(rel / n).as_posix() for n in names if not n.startswith(".")]
            return sorted(found)

    def read(self, relative: str) -> str:
        p = self.resolve(relative)
        if not p.is_file():
            raise FileNotFoundError(f"{relative} does not exist")
        return p.read_text(encoding="utf-8", errors="replace")

    def write(self, relative: str, content: str) -> None:
        p = self.resolve(relative)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="")

    def show(self, snippets) -> None:
        """Remember the code shown to the model (objects with path and text): a copy that
        matches nowhere is looked for only there (`replace_near`)."""
        self.shown = {}
        for s in snippets:
            self.shown.setdefault(s.path, set()).update(x.rstrip() for x in s.text.split("\n"))

    def apply_edits(self, edits: list[dict]) -> list[str]:
        """Apply search/replace edits all together, or none of them if one fails. A copy
        that matches nowhere is placed by likeness among the lines shown (`replace_near`).
        Returns the changed paths."""
        changed: dict[str, str] = {}
        for e in edits:
            path = str(e.get("path", "")).strip().replace("\\", "/")
            current = changed.get(path)
            if current is None and self.resolve(path).is_file():
                current = self.read(path)
            try:
                changed[path] = replace_once(current, e.get("old", ""), e.get("new", ""), path)
            except CopyNotFound:
                fixed = unescape_edit(e)
                try:
                    changed[path] = replace_once(current, fixed["old"], fixed["new"], path)
                except CopyNotFound:
                    if not self.shown.get(path):
                        raise
                    shown = self.shown[path]
                    changed[path] = replace_near(current, e["old"], e["new"], path, shown)
        for path, text in changed.items():
            check_syntax(path, text)  # a broken file would only waste a test run
        for path, text in changed.items():
            self.write(path, text)
        return list(changed)

    def search(self, pattern: str) -> list[str]:
        """Case-insensitive fixed-string search: 'path:line: text' lines."""
        try:
            out = run_git(self.path, "grep", "-n", "-I", "-i", "-F", "--untracked", "-e", pattern)
        except GitError:
            return []  # git grep exits 1 when nothing matches
        return [line[:300] for line in out.splitlines()[:MAX_SEARCH_LINES]]

    # ---------- git ----------
    def _base(self) -> str:
        """Where the task started (unaffected by later commits on the base branch)."""
        run_git(self.path, "add", "-A", "--intent-to-add")  # so new files show in diffs
        return run_git(self.path, "merge-base", "HEAD", self.project.base_branch).strip()

    def diff(self) -> str:
        """Everything this task changed, committed or not, including new files."""
        return run_git(self.path, "diff", self._base())

    def diff_stat(self) -> str:
        return run_git(self.path, "diff", "--shortstat", self._base()).strip()

    def reset(self) -> None:
        """Undo uncommitted changes in this task's copy (never in the project itself)."""
        if self.path == self.project.path:
            raise SafetyError("refusing to reset the project's own checkout")
        run_git(self.path, "reset", "-q", "--hard")
        run_git(self.path, "clean", "-q", "-fd")

    def has_changes(self) -> bool:
        return bool(run_git(self.path, "status", "--porcelain").strip())

    def commit(self, message: str) -> str:
        """Commit everything on the task branch as the repository's own user."""
        run_git(self.path, "add", "-A")
        run_git(self.path, "commit", "-q", "-m", message)
        return run_git(self.path, "rev-parse", "--short", "HEAD").strip()

    def has_remote(self) -> bool:
        """A project with no GitHub (or other) remote can't be pushed: its tasks are merged
        into its main branch on this PC instead."""
        return bool(run_git(self.project.path, "remote").strip())

    def push(self) -> str:
        run_git(self.path, "push", "-u", "origin", self.branch, timeout=180)
        return f"Pushed branch {self.branch}"

    def open_pr(self, title: str, body: str, base: str = "") -> str:
        base = base or self.project.base_branch
        cmd = ["gh", "pr", "create", "--base", base, "--head", self.branch]
        out = run_cmd(self.path, [*cmd, "--title", title, "--body", body], timeout=180)
        return out.strip().splitlines()[-1]
