"""The Coder: changes code in an isolated copy of a project and proves it with tests.

The steps run in code, the model only writes edits (a small model can't drive a long
process reliably, as Phase 2 showed):

    new worktree + branch -> run tests (baseline) -> find the relevant code ->
    model proposes search/replace edits -> apply (all or nothing) -> run tests ->
    on failure, show the model the new output and retry (max_attempts) ->
    tests pass: commit on the task branch (you as author). Push / PR: only with approval.

Questions about a project ("how does X work?") read the project's own checkout and never
change anything.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path

from .agent import Approve, Emit, _no_emit
from .config import load_config
from .db import SQLiteStore, new_id, now_str
from .language import NAMES, reply_language
from .logger import log_event
from .projects import CodeWorkspace, GitError, Project, get_project
from .research import bm25_rank
from .router import Router
from .sandbox import RunResult, Sandbox, tail

CODE_SUFFIXES = {
    ".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".json", ".yaml", ".yml", ".toml",
    ".cfg", ".ini", ".md", ".css", ".scss", ".html", ".java", ".kt", ".cs", ".go", ".rs",
    ".php", ".rb", ".c", ".h", ".cpp", ".hpp", ".sql", ".sh", ".ps1", ".txt",
}  # fmt: skip
SKIP_DIRS = {"node_modules", "dist", "build", ".venv", "venv", "__pycache__", "vendor"}
MAX_FILE_BYTES = 150_000
WINDOW, STEP = 40, 30  # lines per code snippet, and how far the next one starts
# code names in a task: snake_case, camelCase or PascalCase words (safe_path, getUser...)
IMPORT = re.compile(r"^\s*(?:from|import)\s+([\w.]+)", re.MULTILINE)  # Python imports
IDENTIFIER = re.compile(r"\b(?:[a-z]+_\w+|[a-z]+[A-Z]\w*|[A-Z][a-z]+[A-Z]\w*)\b")
FILE_REF = re.compile(r"([\w./\\-]+\.[a-zA-Z]{1,5})(?:[:\"', line]+(\d+))?")
# names a file defines (Python, JS/TS, Java/C#-style classes), for the project map
SOURCE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".java", ".kt", ".cs", ".go"}
DEFINITION = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:def|class|function|interface|type|const|func)\s+([A-Za-z_]\w*)"
    r"|^([A-Z][A-Z0-9_]{2,})\s*[:=]",  # module constants like ROUTE_PROMPT
    re.MULTILINE,
)

PICK_SCHEMA = {
    "type": "object",
    "properties": {"names": {"type": "array", "items": {"type": "string"}}},
    "required": ["names"],
}

PICK_PROMPT = """Project map of "{project}" (each line: file: names it defines):
{map}

Task or question: {query}

Which functions, classes or components are most relevant? Return JSON
{{"names": ["file:name", ...]}} with at most 5 entries, copied from the map."""

EDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old": {"type": "string"},
                    "new": {"type": "string"},
                },
                "required": ["path", "old", "new"],
            },
        },
    },
    "required": ["summary", "edits"],
}

EDIT_PROMPT = """You are Vision's coding specialist, working on the project "{project}".

Task: {task}
{tests}{previous}
Relevant code (excerpts):
{context}

Make the smallest correct change that completes the task, and fix the cause in general:
it must work for every similar input, not only the example in the task or the test.
Keep the project's style. Change a test only if the test itself is wrong.
Return JSON {{"summary": "one line, imperative, like a commit title", "edits": [{{"path":
"file path as shown above", "old": "exact text copied from the excerpt", "new": "replacement"}}]}}
Rules for "old": copy 1-6 FULL lines exactly from the excerpts (same spaces), unique in the
file. To add code, put a nearby line in "old" and repeat it in "new" with your addition.
To create a new file, use "old": "" and the whole file in "new"."""

ASK_PROMPT = """You answer questions about the code of the project "{project}".
Use only the excerpts below. Mention files as path:line. If the excerpts don't contain the
answer, say which file to look at instead. Write the answer in {language}.

Question: {question}

Code excerpts:
{context}"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS code_tasks (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, task TEXT NOT NULL, branch TEXT NOT NULL,
    path TEXT NOT NULL, status TEXT NOT NULL, summary TEXT, attempts INTEGER DEFAULT 0,
    tests TEXT, where_run TEXT, diff_stat TEXT, commit_sha TEXT, pr_url TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, base TEXT NOT NULL DEFAULT '');
"""
# base: the GitHub branch the task started from and its PR goes to ('' = the project's own)
# status: running | ready (tests pass, committed) | failed | untested | pushed | pr | discarded


@dataclass
class Snippet:
    path: str
    start: int  # 1-based, inclusive
    end: int
    text: str


# ---------- finding the relevant code ----------


def code_files(ws: CodeWorkspace) -> list[str]:
    out = []
    for f in ws.files():
        parts = f.split("/")
        if Path(f).suffix.lower() not in CODE_SUFFIXES or SKIP_DIRS.intersection(parts):
            continue
        p = ws.path / f
        if p.is_file() and p.stat().st_size <= MAX_FILE_BYTES:
            out.append(f)
    return out


def snippets_of(path: str, text: str) -> list[Snippet]:
    lines = text.splitlines()
    out = []
    for start in range(0, max(len(lines), 1), STEP):
        chunk = lines[start : start + WINDOW]
        out.append(Snippet(path, start + 1, start + len(chunk), "\n".join(chunk)))
        if start + WINDOW >= len(lines):
            break
    return out


def mentioned(text: str, files: list[str]) -> dict[str, set[int]]:
    """Project files named in the task or in test output, with any line numbers.
    Matches "core/x.py", "/work/core/x.py" (inside Docker) and "x.py" alike."""
    known = set(files)
    out: dict[str, set[int]] = {}
    for m in FILE_REF.finditer(text):
        ref = m.group(1).replace("\\", "/").lstrip("./")
        hit = ref if ref in known else None
        hit = hit or next(
            (f for f in files if ref.endswith("/" + f) or f.endswith("/" + ref)), None
        )
        if hit:
            out.setdefault(hit, set())
            if m.group(2):
                out[hit].add(int(m.group(2)))
    return out


def project_map(ws: CodeWorkspace, limit: int = 4500) -> str:
    """One line per source file listing what it defines: a cheap overview of the project
    the model can pick from, even when the task uses none of the code's own words."""
    lines = []
    for f in code_files(ws):
        name = Path(f).name
        # tests are left out: failing ones are found from the test output instead
        if Path(f).suffix.lower() not in SOURCE_SUFFIXES or name.startswith("test"):
            continue
        found = [a or b for a, b in DEFINITION.findall(ws.read(f))]
        names = list(dict.fromkeys(n for n in found if not n.startswith("__")))
        if names:
            lines.append(f"{f}: {', '.join(names[:25])}")
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit].rsplit("\n", 1)[0]


def select_context(
    ws: CodeWorkspace, query: str, budget: int, picks: list[str] | None = None
) -> list[Snippet]:
    """The most relevant code within a character budget: first the lines named in the task
    or test output, then definitions of names in the task (or picked from the project map),
    then the best keyword (BM25) matches."""
    files = code_files(ws)
    refs = mentioned(query, files)
    snippets: list[Snippet] = []
    for f in files:
        snippets += snippets_of(f, ws.read(f))
    order = bm25_rank(query, [f"{s.path}\n{s.text}" for s in snippets])
    named = [
        i
        for i, s in enumerate(snippets)
        if s.path in refs and (any(s.start <= n <= s.end for n in refs[s.path]) or not refs[s.path])
    ]
    # the project modules a named file imports: a failing test names only itself, while the
    # bug is usually in the code it tests (seen live with Fix it, Phase 10)
    modules = {m.replace(".", "/") + ".py" for f in refs for m in IMPORT.findall(ws.read(f) or "")}
    imported = [i for i, s in enumerate(snippets) if s.path in modules and s.path not in refs]
    # (file or None, name): names written in the task, then the model's picks from the map
    wanted = [(None, n) for n in dict.fromkeys(IDENTIFIER.findall(query))]
    for p in picks or []:  # "file:name", or a whole map line "file: a, b, c"
        file, _, names = str(p).rpartition(":")
        wanted += [(file.strip() or None, n) for n in re.findall(r"\w+", names)[:4]]
    defined = []
    for f, name in wanted:
        definition = re.compile(
            rf"\b(?:def|class|function|interface|const|func)\s+{name}\b|^{name}\s*[:=]",
            re.MULTILINE,
        )
        defined += [
            i
            for i, s in enumerate(snippets)
            if (f is None or s.path == f) and definition.search(s.text)
        ]
    picked, used = [], 0
    for i in dict.fromkeys(named + imported + defined + order):
        s = snippets[i]
        if used + len(s.text) > budget:
            continue
        picked.append(s)
        used += len(s.text)
        if used > budget * 0.9:
            break
    return merge_snippets(ws, picked)


def merge_snippets(ws: CodeWorkspace, picked: list[Snippet]) -> list[Snippet]:
    """Join overlapping snippets of the same file, in file order."""
    merged: list[Snippet] = []
    for s in sorted(picked, key=lambda s: (s.path, s.start)):
        last = merged[-1] if merged else None
        if last and last.path == s.path and s.start <= last.end + 1:
            lines = ws.read(s.path).splitlines()
            end = max(last.end, s.end)
            merged[-1] = Snippet(s.path, last.start, end, "\n".join(lines[last.start - 1 : end]))
        else:
            merged.append(s)
    return merged


def render(snippets: list[Snippet]) -> str:
    return "\n\n".join(
        f"### {s.path} (lines {s.start}-{s.end})\n```\n{s.text}\n```" for s in snippets
    )


# ---------- task history ----------


class CodeTasks(SQLiteStore):
    """Coding tasks and their state (memory/vision.db)."""

    SCHEMA = SCHEMA

    def __init__(self, base_dir=None):
        super().__init__(base_dir)
        columns = {r["name"] for r in self._all("PRAGMA table_info(code_tasks)")}
        if "base" not in columns:  # databases made before Phase 10
            self._exec("ALTER TABLE code_tasks ADD COLUMN base TEXT NOT NULL DEFAULT ''")

    def create(self, project: str, task: str, ws: CodeWorkspace, tid: str, base: str = "") -> None:
        self._write(
            (
                "INSERT INTO code_tasks (id, project, task, branch, path, status, created_at,"
                " updated_at, base) VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?)",
                (tid, project, task, ws.branch, str(ws.path), now_str(), now_str(), base),
            )
        )

    def update(self, tid: str, **fields) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)  # keys come from code, never from users
        self._write(
            (
                f"UPDATE code_tasks SET {cols}, updated_at = ? WHERE id = ?",
                (*fields.values(), now_str(), tid),
            )
        )

    def get(self, tid: str) -> dict | None:
        return self._one("SELECT * FROM code_tasks WHERE id = ?", (tid,))

    def recent(self, limit: int = 30) -> list[dict]:
        return self._all("SELECT * FROM code_tasks ORDER BY created_at DESC LIMIT ?", (limit,))

    def workspace(self, task: dict) -> CodeWorkspace:
        return CodeWorkspace(get_project(task["project"]), task["branch"], Path(task["path"]))


# ---------- the coder ----------


class Coder:
    def __init__(self, router: Router, tasks: CodeTasks, sandbox: Sandbox | None = None):
        cfg = load_config()["coder"]
        self.router = router
        self.tasks = tasks
        self.sandbox = sandbox or Sandbox()
        self.max_attempts = cfg.get("max_attempts", 3)
        self.budget = cfg.get("context_chars", 7000)
        self.host_fallback = cfg["sandbox"].get("allow_host_fallback", True)

    async def _model(self, prompt: str, emit: Emit, allow_cloud: bool, schema=None) -> dict | str:
        res = await self.router.chat(
            [{"role": "user", "content": prompt}],
            profile="code" if allow_cloud else "general",
            allow_cloud=allow_cloud,
            json_schema=schema,
            temperature=0,
            max_tokens=1200,
        )
        await self._report(res, emit)
        return res.json() if schema else res.content.strip()

    @staticmethod
    async def _report(res, emit: Emit) -> None:
        """Show which model answered and how long it took (dashboard steps)."""
        await emit(
            {
                "type": "model",
                "agent": "coder",
                "provider": res.provider,
                "model": res.model,
                "seconds": res.seconds,
            }
        )

    async def _pick(self, ws: CodeWorkspace, query: str, emit: Emit) -> list[str]:
        """Let the model choose the relevant functions from the project map (fast, local)."""
        overview = await asyncio.to_thread(project_map, ws)
        if not overview:
            return []
        prompt = PICK_PROMPT.format(project=ws.project.name, map=overview, query=query[:1500])
        try:
            res = await self.router.chat(
                [{"role": "user", "content": prompt}],
                profile="fast",
                json_schema=PICK_SCHEMA,
                temperature=0,
                max_tokens=300,  # 150 cut long answers mid-JSON
            )
            await self._report(res, emit)
            picks = [str(n) for n in res.json().get("names", [])][:5]
        except Exception as e:  # the map is a hint: keyword search still works without it
            log_event("code_pick_error", error=str(e))
            return []
        await emit({"type": "code_step", "step": "map", "detail": ", ".join(picks) or "none"})
        return picks

    async def _context(
        self, ws: CodeWorkspace, query: str, picks: list[str], emit: Emit
    ) -> list[Snippet]:
        context = await asyncio.to_thread(select_context, ws, query, self.budget, picks)
        detail = ", ".join(f"{s.path}:{s.start}-{s.end}" for s in context)
        await emit({"type": "code_step", "step": "context", "detail": detail})
        return context

    async def run_tests(
        self, ws: CodeWorkspace, emit: Emit, approve: Approve | None
    ) -> RunResult | None:
        """Tests in Docker (after the project's formatter, if set); on this PC only if
        Docker is off AND the user approves."""
        project, command = ws.project, ws.project.test_command
        await emit({"type": "code_step", "step": "test", "detail": command})
        if await asyncio.to_thread(self.sandbox.docker_ok):
            full = command
            if project.format_command:
                full = f"{project.format_command} > /dev/null 2>&1; {command}"
            result = await asyncio.to_thread(self.sandbox.run_docker, ws.path, project.name, full)
            result.command = command
        elif (
            self.host_fallback
            and approve
            and await approve(
                "run_on_this_pc",
                {"command": command, "folder": str(ws.path), "why": "Docker is off"},
            )
        ):
            venv = project.path / ".venv"
            result = await asyncio.to_thread(self.sandbox.run_host, ws.path, command, venv)
        else:
            await emit({"type": "code_step", "step": "test", "detail": "skipped: no sandbox"})
            return None
        await emit(
            {
                "type": "code_test",
                "ok": result.ok,
                "where": result.where,
                "seconds": result.seconds,
                "output": tail(result.output, 1500),
            }
        )
        return result

    async def fix(
        self,
        task: str,
        project: str | None = None,
        emit: Emit = _no_emit,
        approve: Approve | None = None,
        allow_cloud: bool = False,
        name: str = "",
        base: str = "",
    ) -> dict:
        """Do a coding task in a new worktree; returns the task record. `name` names the
        branch; `base` starts it from that GitHub branch (its PR then goes there too)."""
        proj: Project = get_project(project)
        tid = new_id()
        ws = await asyncio.to_thread(CodeWorkspace.create, proj, task, tid, name, base)
        await asyncio.to_thread(self.tasks.create, proj.name, task, ws, tid, base)
        await emit({"type": "code_task", "id": tid, "branch": ws.branch, "project": proj.name})
        try:
            return await self._fix_loop(tid, task, ws, emit, approve, allow_cloud)
        except Exception as e:
            log_event("code_task_error", id=tid, error=str(e))
            await asyncio.to_thread(self.tasks.update, tid, status="failed", summary=f"Error: {e}")
            raise

    async def _fix_loop(self, tid, task, ws, emit, approve, allow_cloud) -> dict:
        baseline = await self.run_tests(ws, emit, approve)
        output = baseline.output if baseline and not baseline.ok else ""
        previous, summary, result, attempts = "", "", baseline, 0
        if baseline and baseline.ok:
            output = "(all tests pass before your change)"
        picks = await self._pick(ws, f"{task}\n{output[-800:]}", emit)

        for attempts in range(1, self.max_attempts + 1):
            await emit({"type": "code_step", "step": "locate", "detail": f"attempt {attempts}"})
            context = await self._context(ws, f"{task}\n{output[-2000:]}", picks, emit)
            tests = ""
            if output:
                command = ws.project.test_command
                tests = f"\nCurrent test output ({command}):\n```\n{tail(output, 1800)}\n```\n"
            prompt = EDIT_PROMPT.format(
                project=ws.project.name,
                task=task,
                tests=tests,
                previous=previous,
                context=render(context),
            )
            plan: dict = {}
            try:
                plan = await self._model(prompt, emit, allow_cloud, EDIT_SCHEMA)
                summary = str(plan.get("summary") or task).strip().splitlines()[0][:72]
                edits = [e for e in plan.get("edits") or [] if isinstance(e, dict)]
                if not edits:
                    raise ValueError("you returned no edits")
                changed = await asyncio.to_thread(ws.apply_edits, edits)
            except (ValueError, OSError) as e:
                log_event("code_edit_rejected", id=tid, error=str(e), plan=plan)
                previous = f"\nYour previous attempt could not be applied: {e}\n"
                await emit({"type": "code_step", "step": "edit", "detail": f"rejected: {e}"})
                continue
            await emit(
                {"type": "code_step", "step": "edit", "detail": f"{summary} ({', '.join(changed)})"}
            )
            result = await self.run_tests(ws, emit, approve)
            if result is None or result.ok:
                break
            output = result.output
            tried = tail(await asyncio.to_thread(ws.diff), 1200)
            previous = (
                f"\nYour previous attempt ({summary}) made the tests fail, so it was undone; "
                f"the code below is the original. Do not repeat it:\n```diff\n{tried}\n```\n"
            )
            if attempts < self.max_attempts:  # keep the last attempt for the user to review
                # start again from clean code: small models compound their own mistakes
                await asyncio.to_thread(ws.reset)

        changes = await asyncio.to_thread(ws.has_changes)
        fields = {
            "attempts": attempts,
            "summary": summary,
            "tests": tail(result.output, 3000) if result else None,
            "where_run": result.where if result else None,
            "diff_stat": await asyncio.to_thread(ws.diff_stat),
        }
        if result is None:
            fields["status"] = "untested" if changes else "failed"
        elif result.ok and changes:
            fields["commit_sha"] = await asyncio.to_thread(ws.commit, summary)
            fields["status"] = "ready"
        else:
            fields["status"] = "failed"
        await asyncio.to_thread(self.tasks.update, tid, **fields)
        record = self.tasks.get(tid)
        log_event("code_task", id=tid, status=record["status"], attempts=attempts)
        await emit({"type": "code_done", "task": record})
        return record

    async def ask(
        self,
        question: str,
        project: str | None = None,
        emit: Emit = _no_emit,
        allow_cloud: bool = False,
    ) -> str:
        """Answer a question from the project's code (read-only)."""
        ws = CodeWorkspace.read_only(get_project(project))
        picks = await self._pick(ws, question, emit)
        context = await self._context(ws, question, picks, emit)
        prompt = ASK_PROMPT.format(
            project=ws.project.name,
            question=question,
            context=render(context),
            # the small model answers in the code's language unless told explicitly
            language=NAMES[reply_language(question)],
        )
        return await self._model(prompt, emit, allow_cloud)

    # ---------- after the task (each needs the user's go-ahead) ----------
    def diff(self, tid: str) -> str:
        task = self._task(tid)
        ws = self.tasks.workspace(task)
        return ws.diff() if ws.exists() else ""

    def push(self, tid: str) -> str:
        task = self._task(tid, allowed=("ready", "untested", "pushed"))
        out = self.tasks.workspace(task).push()
        self.tasks.update(tid, status="pushed")
        return out

    def open_pr(self, tid: str) -> str:
        task = self._task(tid, allowed=("ready", "untested", "pushed"))
        ws = self.tasks.workspace(task)
        if task["status"] != "pushed":
            ws.push()
        body = (
            f"{task['task']}\n\nTests: `{ws.project.test_command}` "
            f"{'passed' if task['status'] != 'untested' else 'not run'}"
            f" ({task['where_run'] or 'n/a'}).\nChanges: {task['diff_stat']}"
        )
        url = ws.open_pr(task["summary"] or task["task"][:72], body, task.get("base", ""))
        self.tasks.update(tid, status="pr", pr_url=url)
        return url

    def discard(self, tid: str) -> None:
        task = self._task(tid)
        if task["status"] in ("pushed", "pr"):
            self.tasks.workspace(task).remove(delete_branch=False)  # keep what's on GitHub
        else:
            self.tasks.workspace(task).remove()
        self.tasks.update(tid, status="discarded")

    def latest_finished(self) -> str:
        """Id of the most recent task that can be pushed (what "push it" refers to)."""
        for t in self.tasks.recent():
            if t["status"] in ("ready", "untested", "pushed"):
                return t["id"]
        raise KeyError("no finished coding task to push")

    def _task(self, tid: str, allowed: tuple[str, ...] | None = None) -> dict:
        task = self.tasks.get(tid)
        if task is None:
            raise KeyError(f"no coding task {tid}")
        if allowed and task["status"] not in allowed:
            raise GitError(f"task is '{task['status']}', expected one of {allowed}")
        return task
