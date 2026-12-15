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
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .agent import Approve, Emit, _no_emit
from .config import load_config
from .db import SQLiteStore, new_id, now_str
from .guides import Guides, coder_kinds, is_test_path
from .guides import render as render_guides
from .language import NAMES, reply_language
from .logger import log_event
from .projects import (
    WALK_SKIP,
    CodeWorkspace,
    GitError,
    Project,
    get_project,
    load_projects,
    run_git,
)
from .research import bm25_rank
from .router import Router, ask
from .safety import SafetyError
from .sandbox import RunResult, Sandbox, tail

CODE_SUFFIXES = {
    ".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".json", ".yaml", ".yml", ".toml",
    ".cfg", ".ini", ".md", ".css", ".scss", ".html", ".java", ".kt", ".cs", ".go", ".rs",
    ".php", ".rb", ".c", ".h", ".cpp", ".hpp", ".sql", ".sh", ".ps1", ".txt",
}  # fmt: skip
SKIP_DIRS = WALK_SKIP
MAX_FILE_BYTES = 150_000
WINDOW, STEP = 40, 30  # lines per code snippet, and how far the next one starts
# code names in a task: snake_case, camelCase or PascalCase words (safe_path, getUser...)
IMPORT = re.compile(r"^\s*(?:from|import)\s+([\w.]+)", re.MULTILINE)  # Python imports
IDENTIFIER = re.compile(r"\b(?:[a-z]+_\w+|[a-z]+[A-Z]\w*|[A-Z][a-z]+[A-Z]\w*)\b")
FILE_REF = re.compile(r"([\w./\\-]+\.[a-zA-Z]{1,5})(?:[:\"', line]+(\d+))?")
# names a file defines (Python, JS/TS, Java/C#-style classes), to describe a file
SOURCE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".java", ".kt", ".cs", ".go"}
DEFINITION = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:def|class|function|interface|type|const|func)\s+([A-Za-z_]\w*)"
    r"|^([A-Z][A-Z0-9_]{2,})\s*[:=]",  # module constants like ROUTE_PROMPT
    re.MULTILINE,
)
DOCSTRING = re.compile(r'^(?:\s*#[^\n]*\n)*\s*("""|\'\'\')(.*?)\1', re.DOTALL)

ENGLISH_SCHEMA = {
    "type": "object",
    "properties": {"english": {"type": "string"}},
    "required": ["english"],
}
ENGLISH_PROMPT = """Translate this question about a software project into English.
Return JSON {{"english": "the translation"}}

{text}"""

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
{guide}
Task: {task}
{tests}{previous}
Relevant code (excerpts):
{context}

Make the smallest correct change that completes the task, and fix the cause in general:
it must work for every similar input, not only the example in the task or the test.
Keep the project's style. Change a test only if the test itself is wrong.
Return JSON {{{fields}"summary": "one line, imperative, like a commit title", "edits": [{{"path":
"file path as shown above", "old": "exact text copied from the excerpt", "new": "replacement"}}]}}
Rules for "old": copy 1-6 FULL lines exactly from the excerpts (same spaces), unique in the
file. To add code, put a nearby line in "old" and repeat it in "new" with your addition.
To create a new file, use "old": "" and the whole file in "new".{rules}"""

# Phase 19: what a guide asks for, as JSON fields and rules (checked in code)
CAUSE_FIELD = '"cause": "what fails and why, in one sentence", '
PLAN_FIELD = '"plan": ["one short step per line, in order"], '
TEST_FIELDS = (
    '"test_file": "the test file for the new test", '
    '"new_test": "the new test function(s), whole, with the imports they need", '
)
TEST_RULE = (
    "\nWrite the test first (test_file, new_test): it must fail on the code as it is now and "
    "pass after your change. It is added at the end of test_file (created if missing). Put only "
    "the code change in edits."
)
NO_TEST = "the guide asks for a test first: write it in new_test (it must fail now)"

ASK_PROMPT = """You answer questions about the code of the project "{project}".
Use only the excerpts below. Mention files as path:line. If the excerpts don't contain the
answer, say which file to look at instead. Write the answer in {language}.

Question: {question}

Code excerpts:
{context}"""

# Phase 18: ask before a vague change (the model judges; leaning towards "clear")
CLARIFY_SCHEMA = {
    "type": "object",
    "properties": {"clear": {"type": "boolean"}, "question": {"type": "string"}},
    "required": ["clear", "question"],
}
CLARIFY_PROMPT = """A user asks for a change in their code project "{project}" ({n} code files;
folders: {folders}).
Request: {task}

Could a developer start this change without asking anything? It is clear when it says what
should change or what should happen, even briefly and without naming files. It is unclear only
when it is too vague to know what to change. When in doubt, it is clear.
If unclear, write one short question to ask the user, in the language of the request;
otherwise leave the question empty.
Return JSON {{"clear": true or false, "question": "..."}}"""
VAGUE_WORDS = 5
VAGUE = re.compile(
    r"\b(?:it|this|that|things?|everything|stuff|the code|the project|le|la|les|ça|ca|"
    r"tout|le code|le projet)\b",
    re.IGNORECASE,
)
VAGUE_EN = (
    "What exactly should change? Say what is wrong or missing now and what should happen "
    "instead (a file or feature name helps)."
)
VAGUE_FR = (
    "Qu'est-ce qui doit changer exactement ? Dis ce qui ne va pas ou ce qui manque, et ce qui "
    "devrait se passer (un nom de fichier ou de fonction aide)."
)
NEW_PROJECT_EN = (
    "This asks for a new project, not a change to this one. Start it in Chat (“build me a "
    "…”): Vision asks a few questions, shows a plan, then creates it in its own folder."
)
NEW_PROJECT_FR = (
    "Ça demande un nouveau projet, pas une modification de celui-ci. Lance-le dans le Chat "
    "(« construis-moi un… ») : Vision pose quelques questions, montre un plan, puis le crée "
    "dans son propre dossier."
)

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


def edit_schema(cause: bool = False, plan: bool = False, test: bool = False) -> dict:
    """EDIT_SCHEMA with the fields a guide asks for (flat: strings, a list of strings), in the
    order the model should think: the cause, the test, the plan, then the edits."""
    props, required = dict(EDIT_SCHEMA["properties"]), list(EDIT_SCHEMA["required"])
    if plan:
        props = {"plan": {"type": "array", "items": {"type": "string"}}, **props}
        required.insert(0, "plan")
    if test:
        props = {"test_file": {"type": "string"}, "new_test": {"type": "string"}, **props}
        required[:0] = ["test_file", "new_test"]
    if cause:
        props = {"cause": {"type": "string"}, **props}
        required.insert(0, "cause")
    return {**EDIT_SCHEMA, "properties": props, "required": required}


def added_tests(plan: dict, edits: list[dict], ws: CodeWorkspace) -> list[dict]:
    """The test edits of an answer: `new_test` added at the end of `test_file`, and the edits
    to test files. Adding to an existing test file never needs an exact "old" text: a new test
    with "old": "" is appended (the local model kept trying to create the file again)."""
    added: dict[str, list[str]] = {}  # path -> new tests to add at its end
    changed = []
    code = str(plan.get("new_test") or "").strip()
    if code:
        path = str(plan.get("test_file") or "").strip().replace("\\", "/").removeprefix("./")
        if not is_test_path(path):
            raise ValueError(f"test_file '{path[:80]}' is not a test file (tests/... or test_*)")
        added[path] = [code]
    for e in edits:
        path = str(e.get("path", "")).strip().replace("\\", "/")
        if is_test_path(path) and not e.get("old"):
            added.setdefault(path, []).append(str(e.get("new", "")).strip())
        elif is_test_path(path):
            changed.append(e)
    out = []
    for path, tests in added.items():
        body = "\n\n\n".join(x for x in tests if x)
        if ws.resolve(path).is_file():
            current = ws.read(path)
            out.append({"path": path, "old": current, "new": f"{current.rstrip()}\n\n\n{body}\n"})
        else:
            out.append({"path": path, "old": "", "new": body + "\n"})
    return out + changed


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


def describe(ws: CodeWorkspace, path: str) -> str:
    """What a file is about, for finding it by meaning: its path, the start of its module
    docstring and the names it defines."""
    text = ws.read(path) or ""
    doc = DOCSTRING.match(text)
    names = [a or b for a, b in DEFINITION.findall(text)]
    names = list(dict.fromkeys(n for n in names if not n.startswith("__")))[:30]
    return f"{path}\n{doc.group(2)[:600] if doc else ''}\nDefines: {', '.join(names)}"


class FileIndex:
    """Finds the files a question is about, by meaning, with the local embedding model and
    no chat model call (Phase 15: the model's pick from a list of every function took ~5 s
    and found the right file 3 times in 10). Only source files of the projects in
    config.yaml; a file is embedded again only when its description changes."""

    def __init__(self, embed: Callable[[list[str]], list[list[float]]] | None = None):
        self._embed = embed
        self._vectors: dict[str, np.ndarray] = {}  # description -> normalized vector

    def _vecs(self, texts: list[str]) -> np.ndarray:
        if self._embed is None:
            from .memory import _ollama_embedder

            self._embed = _ollama_embedder()
        v = np.asarray(self._embed(texts), dtype=np.float32)
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)

    def find(self, ws: CodeWorkspace, query: str, k: int = 3) -> list[str]:
        files = [
            f
            for f in code_files(ws)
            if Path(f).suffix.lower() in SOURCE_SUFFIXES and not Path(f).name.startswith("test")
        ]
        descs = [describe(ws, f) for f in files]
        new = [d for d in dict.fromkeys(descs) if d not in self._vectors]
        if not files:
            return []
        if new:
            vecs = self._vecs([f"search_document: {d}" for d in new])
            self._vectors.update(zip(new, vecs, strict=True))
        scores = (
            np.stack([self._vectors[d] for d in descs])
            @ self._vecs([f"search_query: {query[:1500]}"])[0]
        )
        return [files[i] for i in np.argsort(-scores)[:k]]


def select_context(
    ws: CodeWorkspace,
    query: str,
    budget: int,
    found: list[str] | None = None,
    only_found: bool = False,
) -> list[Snippet]:
    """The most relevant code within a character budget: first the lines named in the task
    or test output, then definitions of names in the task, then the files found by meaning
    (`found`, best first: the start of the first one, then each one's best keyword match),
    then the best keyword (BM25) matches anywhere, or only in those files (`only_found`)."""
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
    defined = []
    for name in dict.fromkeys(IDENTIFIER.findall(query)):  # names written in the task
        definition = re.compile(
            rf"\b(?:def|class|function|interface|const|func)\s+{name}\b|^{name}\s*[:=]",
            re.MULTILINE,
        )
        defined += [i for i, s in enumerate(snippets) if definition.search(s.text)]
    found = found or []
    # the start of the best file (its docstring says what it is for), then one match per file
    by_meaning = [
        i for i, s in enumerate(snippets) if found and s.path == found[0] and s.start == 1
    ]
    for f in found:  # each file's best keyword match
        by_meaning += [i for i in order if snippets[i].path == f][:1]
    if only_found:
        order = [i for i in order if snippets[i].path in found or snippets[i].path in refs]
    picked, used = [], 0
    for i in dict.fromkeys(named + imported + defined + by_meaning + order):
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
    def __init__(
        self,
        router: Router,
        tasks: CodeTasks,
        sandbox: Sandbox | None = None,
        index: FileIndex | None = None,
        guides: Guides | None = None,
    ):
        cfg = load_config()["coder"]
        self.router = router
        self.guides = guides  # Phase 19: written guides, picked in code per task
        self.index = index or FileIndex()
        self.tasks = tasks
        self.sandbox = sandbox or Sandbox()
        self.max_attempts = cfg.get("max_attempts", 3)
        self.budget = cfg.get("context_chars", 7000)
        self.question_budget = cfg.get("question_chars", 3500)
        self.host_fallback = cfg["sandbox"].get("allow_host_fallback", True)

    async def _model(self, prompt: str, emit: Emit, allow_cloud: bool, schema=None) -> dict | str:
        profile = "code" if allow_cloud else "general"
        res = await ask(self.router, prompt, schema, profile=profile, allow_cloud=allow_cloud,
                        max_tokens=1200)  # fmt: skip
        await self._report(res, emit)
        return res.json() if schema else res.content.strip()

    @staticmethod
    async def _report(res, emit: Emit) -> None:
        """Show which model answered and how long it took (dashboard steps)."""
        await emit(res.event("coder"))

    def warm_up(self) -> None:
        """Describe and embed every project's files now, not on the first question."""
        for project in load_projects().values():
            self.index.find(CodeWorkspace.read_only(project), project.name)

    async def _english(self, text: str, emit: Emit) -> str:
        """The question in English, to search English code ("sauvegarde de nuit" found
        nothing; "révision" matched the PR *review* code). Short and local."""
        try:
            res = await ask(self.router, ENGLISH_PROMPT.format(text=text[:500]), ENGLISH_SCHEMA,
                            max_tokens=80)  # fmt: skip
            await self._report(res, emit)
            return str(res.json().get("english", ""))
        except Exception as e:
            log_event("code_translate_error", error=repr(e))
            return ""

    async def _find(self, ws: CodeWorkspace, query: str, emit: Emit) -> list[str]:
        """The files the task is about, found by meaning (no chat model call)."""
        try:
            found = await asyncio.to_thread(self.index.find, ws, query)
        except Exception as e:  # a hint only: keyword search still works without it
            log_event("code_find_error", error=repr(e))
            return []
        await emit({"type": "code_step", "step": "map", "detail": ", ".join(found) or "none"})
        return found

    async def _context(
        self, ws: CodeWorkspace, query: str, found: list[str], emit: Emit, budget: int = 0
    ) -> list[Snippet]:
        context = await asyncio.to_thread(select_context, ws, query, budget or self.budget, found)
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
            result = await asyncio.to_thread(
                self.sandbox.run_docker, ws.path, project.name, full, None, project.base_image
            )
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
        await emit({"type": "code_test", "ok": result.ok, "where": result.where,
                    "seconds": result.seconds, "output": tail(result.output, 1500)})  # fmt: skip
        return result

    async def clarify(
        self, task: str, project: Project, emit: Emit, allow_cloud: bool
    ) -> str | None:
        """A question to ask the user before a vague change, else None (Phase 18). A new
        project typed as a change is sent to Chat (decided in code)."""
        from .builder import NEW_PROJECT, names

        fr = reply_language(task) == "fr"
        if NEW_PROJECT.search(task) and not names(task, project.name):
            return NEW_PROJECT_FR if fr else NEW_PROJECT_EN
        # "fix it", "make it better": the local model called these clear, so a short request
        # about a vague target that names no file or code is asked about in code
        named = FILE_REF.search(task) or IDENTIFIER.search(task)
        if len(task.split()) <= VAGUE_WORDS and VAGUE.search(task) and not named:
            return VAGUE_FR if fr else VAGUE_EN
        ws = CodeWorkspace.read_only(project)
        files = await asyncio.to_thread(code_files, ws)
        folders = sorted({f.split("/")[0] for f in files if "/" in f})[:12]
        prompt = CLARIFY_PROMPT.format(
            project=project.name,
            n=len(files),
            folders=", ".join(folders) or "none",
            task=task[:1500],
        )
        try:
            res = await ask(
                self.router,
                prompt,
                CLARIFY_SCHEMA,
                max_tokens=150,
                profile="code" if allow_cloud else "general",
                allow_cloud=allow_cloud,
            )
            await self._report(res, emit)
            data = res.json()
        except Exception as e:  # can't tell: go ahead, as before Phase 18
            log_event("clarify_error", error=repr(e))
            return None
        question = str(data.get("question", "")).strip()
        log_event("clarify", clear=bool(data.get("clear", True)), asked=bool(question))
        return question[:300] if data.get("clear") is False and question else None

    async def fix(
        self,
        task: str,
        project: str | None = None,
        emit: Emit = _no_emit,
        approve: Approve | None = None,
        allow_cloud: bool = False,
        name: str = "",
        base: str = "",
        clarify: bool = False,
    ) -> dict:
        """Do a coding task in a new worktree; returns the task record. `name` names the
        branch; `base` starts it from that GitHub branch (its PR then goes there too).
        `clarify` (a request the user typed): a vague one gets a question back instead,
        as {"status": "needs_info", "question": ...}, and no task is made."""
        proj: Project = get_project(project)
        if clarify:
            question = await self.clarify(task, proj, emit, allow_cloud)
            if question:
                await emit({"type": "code_clarify", "question": question})
                return {"status": "needs_info", "question": question}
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

    def _guides_for(self, task: str, ws: CodeWorkspace, tests_fail: bool):
        """The task's kinds and guides, decided in code (Phase 19)."""
        if self.guides is None:
            return [], []
        named = len(mentioned(task, code_files(ws)))
        kinds = coder_kinds(task, tests_fail, named)
        return kinds, self.guides.choose(kinds, task)

    async def _apply(self, ws: CodeWorkspace, edits: list[dict], first: list[dict], emit: Emit,
                     approve: Approve | None) -> list[str]:  # fmt: skip
        """Apply the edits; with `first` (test first), the new tests alone, run them (they
        should fail: they test what is not there yet), then the rest."""
        if not first or len(first) == len(edits):
            return await asyncio.to_thread(ws.apply_edits, edits)
        changed = await asyncio.to_thread(ws.apply_edits, first)
        red = await self.run_tests(ws, emit, approve)
        if red is not None:
            detail = ("the new test fails before the change, as it should" if not red.ok
                      else "the new test already passes: it does not test the change")  # fmt: skip
            await emit({"type": "code_step", "step": "test first", "detail": detail})
            log_event("guide_test_first", red=not red.ok)
        try:
            rest = await asyncio.to_thread(ws.apply_edits, [e for e in edits if e not in first])
        except (ValueError, OSError):
            await asyncio.to_thread(ws.reset)  # all or nothing, as before
            raise
        return list(dict.fromkeys(changed + rest))

    async def _fix_loop(self, tid, task, ws, emit, approve, allow_cloud) -> dict:
        baseline = await self.run_tests(ws, emit, approve)
        output = baseline.output if baseline and not baseline.ok else ""
        previous, summary, result, attempts = "", "", baseline, 0
        if baseline and baseline.ok:
            output = "(all tests pass before your change)"
        kinds, guides = await asyncio.to_thread(
            self._guides_for, task, ws, bool(baseline and not baseline.ok)
        )
        if guides:
            await emit({"type": "guides_used", "items": [g.title for g in guides]})
        names = {g.name for g in guides}
        want_cause, want_plan = "debug" in names, "plan" in names
        # test first: a new feature, or a bug that no test shows yet (reproduce it first)
        test_first = "test-first" in names or (want_cause and bool(baseline and baseline.ok))
        guide, rules = render_guides(guides), TEST_RULE if test_first else ""
        fields = "".join(f for f, on in ((CAUSE_FIELD, want_cause), (TEST_FIELDS, test_first),
                                         (PLAN_FIELD, want_plan)) if on)  # fmt: skip
        schema = edit_schema(want_cause, want_plan, test_first)
        budget = self.budget - len(guide) - len(rules)  # the guide takes the code's room
        found = await self._find(ws, f"{task}\n{output[-800:]}", emit)
        tried: list[str] = []  # what went wrong, for a guide learned from a hard task
        cause = ""

        for attempts in range(1, self.max_attempts + 1):
            await emit({"type": "code_step", "step": "locate", "detail": f"attempt {attempts}"})
            context = await self._context(ws, f"{task}\n{output[-2000:]}", found, emit, budget)
            ws.show(context)  # a loose copy is looked for only in what the model saw
            tests = ""
            if output:
                command = ws.project.test_command
                tests = f"\nCurrent test output ({command}):\n```\n{tail(output, 1800)}\n```\n"
            prompt = EDIT_PROMPT.format(
                project=ws.project.name,
                guide=guide,
                task=task,
                tests=tests,
                previous=previous,
                context=render(context),
                fields=fields,
                rules=rules,
            )
            plan: dict = {}
            try:
                plan = await self._model(prompt, emit, allow_cloud, schema)
                summary = str(plan.get("summary") or task).strip().splitlines()[0][:72]
                edits = [e for e in plan.get("edits") or [] if isinstance(e, dict)]
                if not edits:
                    raise ValueError("you returned no edits")
                cause = await self._guide_steps(plan, emit) or cause
                first = added_tests(plan, edits, ws)
                if test_first and not first and attempts < self.max_attempts:
                    raise ValueError(NO_TEST)
                code = [e for e in edits if not is_test_path(str(e.get("path", "")))]
                edits = first + code
                changed = await self._apply(ws, edits, first if test_first else [], emit, approve)
            except (ValueError, OSError) as e:
                log_event("code_edit_rejected", id=tid, error=str(e), plan=plan)
                previous = f"\nYour previous attempt could not be applied: {e}\n"
                tried.append(f"rejected: {e}")
                await emit({"type": "code_step", "step": "edit", "detail": f"rejected: {e}"})
                continue
            for path in changed if want_plan else []:  # step by step, one file at a time
                await emit({"type": "code_step", "step": "edit", "detail": f"{summary}: {path}"})
            if not want_plan:
                detail = f"{summary} ({', '.join(changed)})"
                await emit({"type": "code_step", "step": "edit", "detail": detail})
            result = await self.run_tests(ws, emit, approve)
            if result is None or result.ok:
                break
            output = result.output
            tried.append(f"{summary}: the tests failed: {tail(output, 300)}")
            tried_diff = tail(await asyncio.to_thread(ws.diff), 1200)
            previous = (
                f"\nYour previous attempt ({summary}) made the tests fail, so it was undone; "
                f"the code below is the original. Do not repeat it:\n```diff\n{tried_diff}\n```\n"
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
            message = f"{summary}\n\nCause: {cause}" if cause else summary
            fields["commit_sha"] = await asyncio.to_thread(ws.commit, message)
            fields["status"] = "ready"
        else:
            fields["status"] = "failed"
        await asyncio.to_thread(self.tasks.update, tid, **fields)
        record = self.tasks.get(tid)
        log_event("code_task", id=tid, status=record["status"], attempts=attempts)
        await emit({"type": "code_done", "task": record})
        if record["status"] == "ready" and tried and self.guides is not None:
            # a hard task that passed: Vision may draft a guide from it (you approve it)
            worked = f"{summary}. {f'Cause: {cause}. ' if cause else ''}{fields['diff_stat']}"
            self.guides.after_hard_task(kinds[0], task, attempts, "\n".join(tried), worked)
        return record

    @staticmethod
    async def _guide_steps(plan: dict, emit: Emit) -> str:
        """Show the cause and the plan a guide asked for; returns the cause."""
        cause = str(plan.get("cause") or "").strip()[:300]
        if cause:
            await emit({"type": "code_step", "step": "cause", "detail": cause})
        steps = plan.get("plan") if isinstance(plan.get("plan"), list) else []
        steps = [str(s).strip() for s in steps if str(s).strip()][:8]
        if steps:
            detail = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
            await emit({"type": "code_step", "step": "plan", "detail": detail})
        return cause

    async def ask(
        self,
        question: str,
        project: str | None = None,
        emit: Emit = _no_emit,
        allow_cloud: bool = False,
    ) -> str:
        """Answer a question from the project's code (read-only)."""
        ws = CodeWorkspace.read_only(get_project(project))
        # the project's own name says nothing about where to look ("local-agents" pulled in
        # core/agent.py by keyword)
        query = re.sub(re.escape(ws.project.name), " ", question, flags=re.IGNORECASE)
        if reply_language(question) != "en":  # the code and its docstrings are in English
            query = f"{await self._english(query, emit)}\n{query}"
        found = await self._find(ws, query, emit)
        context = await asyncio.to_thread(
            select_context, ws, query, self.question_budget, found, only_found=True
        )
        detail = ", ".join(f"{s.path}:{s.start}-{s.end}" for s in context)
        await emit({"type": "code_step", "step": "context", "detail": detail})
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

    def merge(self, tid: str) -> str:
        """Merge a finished task into its project's main branch, on this PC: for projects
        with no remote (like those Vision builds), where Push and Open PR can't work. Your
        checkout must be on that branch with no uncommitted changes."""
        task = self._task(tid, allowed=("ready", "untested"))
        ws = self.tasks.workspace(task)
        project = ws.project
        if ws.has_remote():
            raise SafetyError(f"{project.name} has a remote: push it or open a pull request.")
        current = run_git(project.path, "branch", "--show-current").strip()
        if current != project.base_branch:
            raise SafetyError(
                f"{project.name} is on branch '{current}', not {project.base_branch}."
            )
        if run_git(project.path, "status", "--porcelain", "--untracked-files=no").strip():
            raise SafetyError(f"{project.name} has uncommitted changes: commit or undo them first.")
        run_git(project.path, "merge", "--no-ff", "--no-edit", ws.branch)
        ws.remove()  # the worktree and its branch: the work is now on main
        self.tasks.update(tid, status="merged")
        log_event("code_task_merged", id=tid, project=project.name)
        return f"Merged into {project.base_branch} of {project.name}."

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
