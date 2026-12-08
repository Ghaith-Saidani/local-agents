"""Self-made skills: small Python tools that Vision writes, tests and you approve (Phase 6).

How a skill is born:
  1. you ask ("make a tool that counts the words of a text"), or Vision notices you asked
     for the same kind of thing several times and suggests it;
  2. the model writes `skill.py` (one function `run(...)` with type hints and a docstring)
     and `test_skill.py` (plain asserts);
  3. a check in code refuses anything but the standard library's harmless modules (no
     files, no network, no processes, no eval);
  4. the test runs in Docker (no network, read-only, capped); on failure the model sees
     the error and fixes its code (a few rounds at most);
  5. you see the code and the test result in an approval card: only an approved skill is
     saved and becomes a tool.

How a skill is used: always in a throwaway Docker container (no network, read-only, no
access to your files), with the arguments as JSON and the result printed as JSON. The
brain gets every approved skill as a tool, and when a message clearly matches a skill's
description, routing in code calls it (the small model doesn't reliably pick tools).
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

from .agent import Approve, Emit, _no_emit
from .config import load_config, project_path
from .db import SQLiteStore, new_id, now_str
from .logger import log_event
from .sandbox import Sandbox, tail
from .tools import Tool

# harmless standard-library modules a skill may import (computation and text only)
ALLOWED_IMPORTS = frozenset("""
    math cmath statistics decimal fractions random re string textwrap unicodedata json csv
    datetime calendar time zoneinfo collections itertools functools operator heapq bisect
    dataclasses enum typing hashlib base64 binascii uuid difflib html urllib.parse io
    ipaddress colorsys
""".split())  # noqa: SIM905  # fmt: skip
FORBIDDEN_CALLS = frozenset("""
    eval exec compile __import__ open input breakpoint globals locals vars getattr setattr
    delattr memoryview
""".split())  # noqa: SIM905  # fmt: skip
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
JSON_TYPES = {"str": "string", "int": "integer", "float": "number", "bool": "boolean",
              "list": "array", "dict": "object"}  # fmt: skip
RESULT_MARK = "@@VISION-RESULT@@"
# Runs test_skill.py statement by statement; for a failing `assert a == b` it prints both
# values, so the model can see whether its tool or its expected value is wrong.
TEST_HARNESS = """
import ast, sys
sys.path.insert(0, '/skill')
tree = ast.parse(open('/skill/test_skill.py', encoding='utf-8').read())
env = {'__name__': '__main__'}
def value(node):
    return eval(compile(ast.Expression(node), 'test_skill.py', 'eval'), env)
for node in tree.body:
    t = node.test if isinstance(node, ast.Assert) else None
    if isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], ast.Eq):
        got, expected = value(t.left), value(t.comparators[0])
        if got != expected:
            print(f'line {node.lineno}: {ast.unparse(t.left)} returned {got!r}, '
                  f'but the test expected {expected!r}')
            sys.exit(1)
    else:
        exec(compile(ast.Module([node], []), 'test_skill.py', 'exec'), env)
"""
RUNNER = (
    "import json, sys; sys.path.insert(0, '/skill'); from skill import run; "
    f"print({RESULT_MARK!r} + json.dumps(run(**json.loads(sys.argv[1])), default=str, "
    "ensure_ascii=False))"
)

# Code is asked for in Markdown code blocks, not JSON: inside JSON strings the small model
# broke backslashes (r'\b' came back as r\b') and never managed to fix it.
SKILL_PROMPT = """You write small, reliable Python tools for a personal assistant.
Write a tool for this request: {request}

Rules:
- The tool is a Python module defining `def run(...)` with a type hint on every parameter
  (str, int, float, bool, list or dict; give defaults to optional ones), a return type,
  and a one-line docstring. It returns a str, a number, a list or a dict.
- Use only these standard-library modules: {modules}. No files, no network, no
  subprocess, no input(), no eval. Python 3.12.
- The test is a Python script that does `from skill import run`, checks 3 to 5 cases with
  `assert` (normal and edge cases, expected values worked out by hand), then `print("ok")`.
  When the result is random, check its properties (length, characters), not exact values.

Answer in exactly this format:
NAME: <snake_case name, 3 to 40 characters, saying what the tool does>
DESCRIPTION: <one English sentence starting with a verb: what the tool does and what input
it needs>
```python
<the tool module>
```
```python
<the test script>
```"""

FIX_PROMPT = """The tool failed. Find the cause in the problem below and answer again in the
same format (NAME, DESCRIPTION, tool block, test block), changing what is wrong:
- if the value your tool returned is actually correct, the test's expected value is wrong:
  put the returned value in the test;
- otherwise fix the tool.
Keep the other test cases as they are, and do not repeat the same code.

Problem:
{error}"""

_FIELD = re.compile(r"^\W*(NAME|DESCRIPTION)\W*:\s*(.+)$", re.M | re.I)
_BLOCK = re.compile(r"```[ \t]*(?:python|py)?[ \t]*\n(.*?)```", re.S | re.I)


def parse_answer(text: str) -> dict:
    """NAME, DESCRIPTION and two ```python blocks (tool, test) from the model's answer."""
    fields = {k.lower(): v.strip().strip("`*") for k, v in _FIELD.findall(text)}
    blocks = _BLOCK.findall(text)
    if len(blocks) < 2:
        raise SkillError("the answer must contain two ```python blocks: the tool, then the test")
    return {
        "name": re.sub(r"[^a-z0-9_]", "_", fields.get("name", "").lower())[:40],
        "description": fields.get("description", "")[:300],
        "code": blocks[0],
        "test": blocks[1],
    }


MATCH_PROMPT = """A saved tool: `{name}`: {description}
Its inputs: {params}

User's message: {message}

Does the message ask for exactly what this tool does? If yes, set "use" to true and fill
every input from the message (copy text from the message exactly). If no, set "use" to
false. Return JSON."""

FITS_PROMPT = """The user has asked a personal assistant for similar things several times:
{examples}

Could a small offline Python function (standard library only: no internet, no files, no
AI) do this kind of task fully and reliably, e.g. a calculation, a conversion or a text
transformation? If yes, write "idea": one English sentence asking to make that tool,
starting with "Make a tool that". Return JSON {{"fits": true or false, "idea": "..."}}."""

# "make a tool that...", "crée un outil qui...", "write a skill to..."
MAKE_SKILL = re.compile(
    r"\b(?:make|write|create|build|code)\b.{0,25}\b(?:tool|skill)s?\b|"
    r"\b(?:fais|fait|crée|cree|créer|creer|écris|ecris|écrire|ecrire|code|programme)\b.{0,25}"
    r"\b(?:outil|skill|compétence|competence)s?\b",
    re.IGNORECASE,
)


class SkillError(ValueError):
    pass


def result_text(result: object, limit: int = 4000) -> str:
    """A skill's result as text for the model, capped (a skill could return a huge value)."""
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + " …[cut]"


# ---------- checks (in code, never trusted to the model) ----------
def _union(members: list[ast.expr]) -> dict | None:
    """int | float -> number (98.6 must not become 98); X | None -> X; else the first."""
    types = [t for t in (_json_type(m) for m in members) if t]
    if any(t["type"] == "number" for t in types):
        return {"type": "number"}
    return types[0] if types else None


def _json_type(ann: ast.expr | None) -> dict | None:
    """JSON schema for a type hint: str, int, ..., List[...] / Dict[...], Optional[X],
    X | None, Literal["a", "b"] (an enum)."""
    if ann is None:
        return None
    if isinstance(ann, ast.BinOp):  # X | Y
        return _union([ann.left, ann.right])
    if isinstance(ann, ast.Subscript):
        base = ast.unparse(ann.value).removeprefix("typing.")
        if base == "Literal":
            values = ann.slice.elts if isinstance(ann.slice, ast.Tuple) else [ann.slice]
            enum = [v.value for v in values if isinstance(v, ast.Constant)]
            kind = "string" if all(isinstance(v, str) for v in enum) else "number"
            return {"type": kind, "enum": enum}
        if base == "Optional":
            return _json_type(ann.slice)
        if base == "Union":
            return _union(ann.slice.elts if isinstance(ann.slice, ast.Tuple) else [ann.slice])
        ann = ann.value
    name = ast.unparse(ann).removeprefix("typing.").lower()
    kind = JSON_TYPES.get({"sequence": "list", "tuple": "list", "mapping": "dict"}.get(name, name))
    return {"type": kind} if kind else None


def check_code(code: str) -> dict:
    """Refuse unsafe code; return the JSON schema of `run`'s parameters."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        line = (e.text or "").strip()
        raise SkillError(f"syntax error line {e.lineno}: {e.msg}: {line}") from e
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods = [node.module or ""]
        else:
            mods = []
        for m in mods:
            if m not in ALLOWED_IMPORTS and m.split(".")[0] not in ALLOWED_IMPORTS - {"urllib"}:
                raise SkillError(f"module '{m}' is not allowed (allowed: standard harmless ones)")
        if isinstance(node, ast.Name) and node.id in FORBIDDEN_CALLS:
            raise SkillError(f"'{node.id}' is not allowed")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise SkillError(f"'{node.attr}' is not allowed")
    run = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run"), None)
    if run is None:
        raise SkillError("the code must define a function `run(...)`")
    args = run.args
    if args.vararg or args.kwarg or args.posonlyargs:
        raise SkillError("`run` must use plain named parameters")
    params = args.args + args.kwonlyargs
    defaults = [None] * (len(args.args) - len(args.defaults)) + list(args.defaults)
    defaults += list(args.kw_defaults)
    props, required = {}, []
    for p, default in zip(params, defaults, strict=True):
        prop = _json_type(p.annotation)
        if prop is None:
            raise SkillError(f"parameter '{p.arg}' needs a type hint: str, int, float, ...")
        props[p.arg] = prop
        if default is None:
            required.append(p.arg)
        else:
            props[p.arg]["description"] = f"optional, default {ast.unparse(default)}"
    return {"type": "object", "properties": props, "required": required}


def normalize_test(test: str, name: str) -> str:
    """The model often imports its tool under the tool's name: the file is `skill.py`."""
    pattern = re.compile(rf"^(\s*)from\s+{re.escape(name)}\s+import", re.M)
    return pattern.sub(lambda m: m.group(1) + "from skill import", test)


def _test_code_check(test: str) -> None:
    """The test runs in the same sandbox, so the same rules apply (`skill` may be imported)."""
    skill_import = re.compile(r"\s*(from skill import|import skill)")
    stripped = "\n".join(ln for ln in test.splitlines() if not skill_import.match(ln))
    try:
        check_code(stripped + "\n\ndef run(x: str) -> str:\n    return x\n")
    except SkillError as e:
        raise SkillError(f"test: {e}") from e


# ---------- the Docker runner ----------
class SkillRunner:
    """Runs skill code in a throwaway container: no network, read-only, small limits."""

    def __init__(self, sandbox: Sandbox | None = None):
        cfg = load_config()["skills"]
        self.sandbox = sandbox or Sandbox()
        self.timeout = cfg.get("timeout_seconds", 30)
        self.image = self.sandbox.base_image

    def _docker(self, folder: Path, args: list[str]) -> tuple[int, str]:
        if not self.sandbox.docker_ok():
            raise SkillError("Docker is not running: skills only run in the sandbox")
        cmd = [
            "docker", "run", "--rm", "--network", "none", "--read-only",
            "--memory", "256m", "--cpus", "1", "--pids-limit", "64",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "65534:65534",
            "-e", "PYTHONDONTWRITEBYTECODE=1", "-v", f"{folder.resolve()}:/skill:ro",
            "-w", "/skill", self.image, *args,
        ]  # fmt: skip
        try:
            r = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=self.timeout + 30,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            return 124, f"[stopped: took longer than {self.timeout} s]"
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()

    def test(self, folder: Path) -> tuple[bool, str]:
        cmd = ["timeout", str(self.timeout), "python", "-c", TEST_HARNESS]
        code, out = self._docker(folder, cmd)
        return code == 0, tail(out, 2000)

    def run(self, folder: Path, args: dict) -> object:
        code, out = self._docker(
            folder,
            ["timeout", str(self.timeout), "python", "-c", RUNNER, json.dumps(args)],
        )
        if code != 0 or RESULT_MARK not in out:
            raise SkillError(tail(out, 1500) or f"exit code {code}")
        return json.loads(out.split(RESULT_MARK, 1)[1])


# ---------- storage ----------
class SkillStore(SQLiteStore):
    """Skills (draft -> pending -> approved | rejected) and recent requests, to notice
    repeated ones. Approved skills also live as files in memory/skills/<name>/."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS skills (
        name TEXT PRIMARY KEY, description TEXT NOT NULL, code TEXT NOT NULL,
        test TEXT NOT NULL, params TEXT NOT NULL, status TEXT NOT NULL, request TEXT,
        test_output TEXT, attempts INTEGER NOT NULL DEFAULT 0, uses INTEGER NOT NULL DEFAULT 0,
        last_used TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS skill_requests (
        id TEXT PRIMARY KEY, text TEXT NOT NULL, embedding BLOB NOT NULL,
        suggested INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
    """

    def __init__(self, base_dir: Path | None = None):
        super().__init__(base_dir)
        root = Path(base_dir) if base_dir else project_path(load_config()["paths"]["memory_dir"])
        self.dir = root / "skills"
        self.dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _decode(row: dict) -> dict:
        row["params"] = json.loads(row["params"])
        return row

    def get(self, name: str) -> dict | None:
        rows = self._all("SELECT * FROM skills WHERE name=?", (name,))
        return self._decode(rows[0]) if rows else None

    def list(self, status: str | None = None) -> list[dict]:
        sql, params = "SELECT * FROM skills", ()
        if status:
            sql, params = sql + " WHERE status=?", (status,)
        return [self._decode(r) for r in self._all(sql + " ORDER BY updated_at DESC", params)]

    def save(self, skill: dict) -> None:
        now = now_str()
        self._write(
            (
                "INSERT INTO skills (name, description, code, test, params, status, request, "
                "test_output, attempts, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET description=excluded.description, "
                "code=excluded.code, test=excluded.test, params=excluded.params, "
                "status=excluded.status, request=excluded.request, "
                "test_output=excluded.test_output, attempts=excluded.attempts, "
                "updated_at=excluded.updated_at",
                (skill["name"], skill["description"], skill["code"], skill["test"],
                 json.dumps(skill["params"]), skill["status"], skill.get("request"),
                 skill.get("test_output"), skill.get("attempts", 0), now, now),
            )
        )  # fmt: skip

    def set_status(self, name: str, status: str) -> None:
        self._write(
            ("UPDATE skills SET status=?, updated_at=? WHERE name=?", (status, now_str(), name))
        )

    def count_use(self, name: str) -> None:
        self._write(("UPDATE skills SET uses=uses+1, last_used=? WHERE name=?", (now_str(), name)))

    def delete(self, name: str) -> bool:
        if self.get(name) is None:  # never touch folders for a name that isn't a skill
            return False
        shutil.rmtree(self.folder(name), ignore_errors=True)
        return bool(self._write(("DELETE FROM skills WHERE name=?", (name,))))

    def folder(self, name: str) -> Path:
        """memory/skills/<name>; the name rule keeps it inside (no "..", no slashes)."""
        if not NAME_RE.match(name):
            raise SkillError(f"invalid skill name: {name!r}")
        return self.dir / name

    def write_files(self, folder: Path, skill: dict) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "skill.py").write_text(skill["code"], encoding="utf-8")
        (folder / "test_skill.py").write_text(skill["test"], encoding="utf-8")
        return folder

    # requests, for noticing repetition
    def add_request(self, text: str, vec: np.ndarray, keep: int = 300) -> str:
        rid = new_id()
        self._write(
            (
                "INSERT INTO skill_requests VALUES (?,?,?,0,?)",
                (rid, text[:500], vec.astype(np.float32).tobytes(), now_str()),
            ),
            (
                "DELETE FROM skill_requests WHERE id NOT IN (SELECT id FROM skill_requests "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?)",
                (keep,),
            ),
        )
        return rid

    def similar_requests(self, vec: np.ndarray, max_distance: float) -> list[dict]:
        rows = self._all("SELECT id, text, embedding, suggested FROM skill_requests")
        out = []
        for r in rows:
            d = 1.0 - float(np.frombuffer(r.pop("embedding"), dtype=np.float32) @ vec)
            if d <= max_distance:
                out.append({**r, "distance": round(d, 3)})
        return out

    def requests_since(self, since: str) -> list[dict]:
        """Requests since a time, oldest first, with their vectors (for the weekly recap)."""
        rows = self._all(
            "SELECT id, text, embedding, created_at FROM skill_requests WHERE created_at>=? "
            "ORDER BY created_at, rowid",
            (since,),
        )
        for r in rows:
            r["vector"] = np.frombuffer(r.pop("embedding"), dtype=np.float32)
        return rows

    def mark_suggested(self, ids: list[str]) -> None:
        for i in ids:
            self._write(("UPDATE skill_requests SET suggested=1 WHERE id=?", (i,)))


# ---------- the skill maker ----------
class Skills:
    def __init__(self, router, memory_store, store: SkillStore | None = None, runner=None):
        self.cfg = load_config()["skills"]
        self.router = router
        self.memory = memory_store  # core.memory.MemoryStore: skill descriptions, embeddings
        self.store = store or SkillStore(memory_store.base_dir)
        self.runner = runner or SkillRunner()

    # ----- writing -----
    async def _ask_model(self, messages: list[dict], allow_cloud: bool, attempt: int):
        return await self.router.chat(
            messages,
            profile="code" if allow_cloud else "general",
            # a little more freedom on each retry, so a failing answer isn't just repeated
            temperature=0.2 + 0.3 * (attempt - 1),
            allow_cloud=allow_cloud,
            max_tokens=1500,
        )

    async def create(
        self,
        request: str,
        approve: Approve,
        emit: Emit = _no_emit,
        allow_cloud: bool = False,
    ) -> dict:
        """Write, test (in Docker) and fix a skill, then ask the user to approve it."""
        messages = [
            {
                "role": "user",
                "content": SKILL_PROMPT.format(
                    request=request.strip()[:1500], modules=", ".join(sorted(ALLOWED_IMPORTS))
                ),
            }
        ]
        skill: dict = {"request": request, "status": "draft"}
        tries = self.cfg.get("max_attempts", 3)
        trial = self.store.dir / "_trial" / new_id()
        try:
            for attempt in range(1, tries + 1):
                await emit({"type": "skill", "stage": "writing", "attempt": attempt})
                res = await self._ask_model(messages, allow_cloud, attempt)
                await emit({"type": "model", "agent": "skills", "provider": res.provider,
                            "model": res.model, "seconds": res.seconds})  # fmt: skip
                messages.append({"role": "assistant", "content": res.content})
                skill["attempts"] = attempt
                try:
                    skill.update(parse_answer(res.content))
                    if not NAME_RE.match(skill["name"]):
                        raise SkillError("'name' must be snake_case, 3 to 40 characters")
                    existing = self.store.get(skill["name"])
                    if existing and existing["status"] == "approved":
                        raise SkillError(f"a skill named '{skill['name']}' exists: pick another")
                    skill["params"] = check_code(skill["code"])
                    skill["test"] = normalize_test(skill["test"], skill["name"])
                    _test_code_check(skill["test"])
                    self.store.write_files(trial, skill)
                    ok, output = await asyncio.to_thread(self.runner.test, trial)
                except SkillError as e:
                    ok, output = False, f"Refused before running: {e}"
                skill["test_output"] = output
                await emit({"type": "skill", "stage": "tested", "attempt": attempt, "ok": ok,
                            "output": output[-600:]})  # fmt: skip
                log_event("skill_attempt", name=skill["name"], attempt=attempt, ok=ok)
                if ok:
                    break
                messages.append({"role": "user", "content": FIX_PROMPT.format(error=output)})
            else:
                skill["status"] = "failed"
                return skill
        finally:
            shutil.rmtree(trial, ignore_errors=True)

        skill["status"] = "pending"
        self.store.save(skill)
        return await self.ask_approval(skill["name"], approve)

    async def ask_approval(self, name: str, approve: Approve) -> dict:
        """Show the code and test result; save it as a tool only if the user approves."""
        skill = self.store.get(name)
        if skill is None:
            raise SkillError(f"no skill named '{name}'")
        ok = await approve(
            "save_skill",
            {
                "name": skill["name"],
                "description": skill["description"],
                "code": skill["code"],
                "test": skill["test"],
                "test_result": skill["test_output"],
            },
        )
        if ok:
            self.store.write_files(self.store.folder(name), skill)
            await asyncio.to_thread(
                self.memory.add_memory,
                "skill",
                f"Skill `{name}`: {skill['description']}",
                f"skill:{name}",
                dedupe=False,  # names are unique; a similar profile fact must not block it
            )
        status = "approved" if ok else "rejected"
        if not ok and self._expired(name):
            status = "pending"  # nobody answered in time: still waiting for the user
        self.store.set_status(name, status)
        log_event("skill_decision", name=name, approved=ok)
        return self.store.get(name)

    def _expired(self, name: str) -> bool:
        """Did the latest approval request for this skill expire (rather than get denied)?"""
        for a in self.memory.list_approvals(limit=20):
            if a["tool"] == "save_skill" and a["args"].get("name") == name:
                return a["status"] == "expired"
        return False

    def delete(self, name: str) -> bool:
        """Forget a skill: its files, its row and its memory (so it is never matched)."""
        for m in self.memory.list_memories("skill"):
            if m["source"] == f"skill:{name}":
                self.memory.delete_memory(m["id"])
        return self.store.delete(name)

    # ----- using -----
    async def run(self, name: str, args: dict) -> object:
        skill = self.store.get(name)
        if skill is None or skill["status"] != "approved":
            raise SkillError(f"no approved skill named '{name}'")
        allowed = skill["params"]["properties"]
        args = {k: v for k, v in args.items() if k in allowed}
        result = await asyncio.to_thread(self.runner.run, self.store.folder(name), args)
        self.store.count_use(name)
        log_event("skill_run", name=name, args=args)
        return result

    def as_tools(self) -> list[Tool]:
        """Every approved skill as a tool for the brain (tier 1: sandboxed, logged)."""
        tools = []
        for s in self.store.list("approved"):
            tools.append(
                Tool(
                    name=f"skill_{s['name']}",
                    func=self._tool_func(s["name"]),
                    description=f"{s['description']} (a skill you wrote; runs in a sandbox)",
                    parameters=s["params"],
                    tier=1,
                )
            )
        return tools

    def _tool_func(self, name: str):
        """The skill's name is fixed here, out of the model's reach."""

        async def call(**kwargs) -> str:
            return result_text(await self.run(name, kwargs))

        return call

    def best_match(self, text: str) -> dict | None:
        """The approved skill whose description is closest to the message, if close."""
        hits = self.memory.search_memories(text, k=1, kinds=("skill",))
        if not hits or hits[0]["distance"] > self.cfg.get("match_distance", 0.45):
            return None
        name = (hits[0].get("source") or "").removeprefix("skill:")
        skill = self.store.get(name)
        return skill if skill and skill["status"] == "approved" else None

    async def match_args(self, skill: dict, message: str, emit: Emit = _no_emit) -> dict | None:
        """Ask the model (with a schema made from `run`'s parameters) whether the message
        wants this skill, and with which inputs. None when it doesn't."""
        props = {"use": {"type": "boolean"}, **skill["params"]["properties"]}
        schema = {"type": "object", "properties": props,
                  "required": ["use", *skill["params"]["required"]]}  # fmt: skip
        params = ", ".join(f"{k} ({v['type']})" for k, v in skill["params"]["properties"].items())
        try:
            res = await self.router.chat(
                [{"role": "user", "content": MATCH_PROMPT.format(
                    name=skill["name"], description=skill["description"], params=params or "none",
                    message=message[:1500])}],
                profile="fast", json_schema=schema, temperature=0, max_tokens=400,
            )  # fmt: skip
            data = res.json()
        except Exception as e:
            log_event("skill_match_error", error=str(e))
            return None
        await emit({"type": "model", "agent": "router", "provider": res.provider,
                    "model": res.model, "seconds": res.seconds})  # fmt: skip
        if data.pop("use", False) is not True:
            return None
        return data

    # ----- noticing repetition -----
    async def notice(self, text: str) -> str | None:
        """Remember the request; if similar ones keep coming and no skill covers them,
        return a suggestion ("Make a tool that ...") when a small tool could do it."""
        if len(text) < 12 or MAKE_SKILL.search(text):
            return None
        vec = await asyncio.to_thread(self.memory.vector, text)
        similar = self.store.similar_requests(vec, self.cfg.get("repeat_distance", 0.2))
        rid = await asyncio.to_thread(self.store.add_request, text, vec)
        earlier = [s for s in similar if not s["suggested"]]
        if len(earlier) + 1 < self.cfg.get("repeat_count", 3) or self.best_match(text):
            return None
        examples = "\n".join(f"- {s['text']}" for s in [*earlier[-4:], {"text": text}])
        try:
            res = await self.router.chat(
                [{"role": "user", "content": FITS_PROMPT.format(examples=examples)}],
                profile="fast",
                json_schema={
                    "type": "object",
                    "properties": {"fits": {"type": "boolean"}, "idea": {"type": "string"}},
                    "required": ["fits", "idea"],
                },
                temperature=0,
                max_tokens=200,
            )
            data = res.json()
        except Exception as e:
            log_event("skill_notice_error", error=str(e))
            return None
        self.store.mark_suggested([rid] + [s["id"] for s in earlier])
        if data.get("fits") is not True or not data.get("idea"):
            return None
        log_event("skill_suggestion", idea=data["idea"])
        return data["idea"].strip()
