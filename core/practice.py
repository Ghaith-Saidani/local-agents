"""Coding practice (Phase 20): small public Python tasks that Vision solves at night.

Each task is one Markdown file in `finetune/practice/` (front matter, the task, then three
code blocks): `start` (the code Vision is given), `tests` (hidden: Vision never sees them) and
`reference` (a good solution, the yardstick for speed and size). Three kinds:
    bug      fix a bug            feature   add a feature        speed   make it faster

Vision solves a task the way its Coder works: the local model, the guides picked in code for
that kind of task (core/guides.py), temperature 0. The answers are then graded together in
ONE Docker container without network (the model's code never runs on this PC), and scored
in code, out of 100:
    tests    60   hidden tests passed
    quality  20   ruff clean (10), size against the reference (5), branchiness (5)
    speed    15   timed against the reference (as fast or up to 1.25x slower: full points)
    time      5   seconds the model took (30 s or less: full points)
Quality, speed and time count only when every test passes: fast wrong code is worth nothing.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .config import PROJECT_ROOT, load_config
from .logger import log_event
from .router import ask

PRACTICE_DIR = PROJECT_ROOT / "finetune" / "practice"
KINDS = ("bug", "feature", "speed")
GUIDE_KIND = {"bug": "fix", "feature": "feature", "speed": "change"}  # core/guides.py KINDS
TASK_TIMEOUT = 20  # seconds for one task's tests and benchmark, in the container
RUFF_RULES = "E,F,W,B,UP,SIM,C4,PERF"


@dataclass
class Task:
    id: str
    kind: str
    title: str
    text: str
    start: str
    tests: str
    reference: str
    bench: str


def _block(text: str, heading: str) -> str:
    m = re.search(rf"^## {heading}\s*\n```python\n(.*?)```", text, re.DOTALL | re.MULTILINE)
    if not m:
        raise ValueError(f"no '{heading}' code block")
    return m.group(1)


def load_tasks(folder: Path | None = None) -> list[Task]:
    from .guides import parse_markdown

    tasks = []
    for f in sorted((folder or PRACTICE_DIR).glob("*.md")):
        meta, body = parse_markdown(f.read_text(encoding="utf-8"))
        text = body.split("\n## ", 1)[0].strip()
        code = [_block(body, h) for h in ("start", "tests", "reference")]
        tasks.append(Task(f.stem, meta["kind"], meta["title"], text, *code, meta["bench"]))
    return tasks


# ---------- solving (the local model, like the Coder) ----------
SOLVE_PROMPT = """You are improving a small Python module named solution.py.

Task: {text}
{guide}
Current solution.py:
```python
{start}```

Reply with the whole new solution.py in one ```python code block, and nothing else."""

CODE_BLOCK = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL)


def extract_code(answer: str) -> str:
    """The first code block of an answer (the whole answer when there is none)."""
    m = CODE_BLOCK.search(answer)
    code = m.group(1) if m else answer
    return code.strip() + "\n"


def solve_prompt(task: Task, guide: str = "") -> str:
    return SOLVE_PROMPT.format(text=task.text, guide=f"\n{guide}" if guide else "",
                               start=task.start)  # fmt: skip


async def solve(router, task: Task, guide: str = "") -> tuple[str, float]:
    """Vision's answer to a task, and the seconds it took. Local only: it measures Vision's
    own skill (and a practice task is cheap to run on this PC)."""
    start = time.perf_counter()
    res = await ask(router, solve_prompt(task, guide), profile="general", max_tokens=1200)
    return extract_code(res.content), round(time.perf_counter() - start, 1)


# ---------- grading (Docker, no network) ----------
# runs inside the container: one subprocess per task, so a task that hangs or crashes
# cannot stop the others
GRADER = r"""
import json, os, subprocess, sys
out = {}
for name in sorted(os.listdir("/work/tasks")):
    folder = os.path.join("/work/tasks", name)
    try:
        r = subprocess.run([sys.executable, "-I", "/work/one.py", folder], capture_output=True,
                           text=True, timeout=%(timeout)d)
        text = r.stdout
    except subprocess.TimeoutExpired as e:
        text = (e.stdout.decode() if isinstance(e.stdout, bytes) else e.stdout) or ""
    lines = [json.loads(x) for x in text.splitlines() if x.startswith("{")]
    res = {"passed": 0, "total": 0, "failure": "took too long or crashed"}
    for line in lines:
        res.update(line)
    out[name] = res
print("RESULTS " + json.dumps(out))
"""

ONE_TASK = r"""
import importlib, json, os, sys, timeit
folder = sys.argv[1]
os.chdir(folder)
sys.path.insert(0, folder)
total, passed, failure = 0, 0, ""
try:
    tests = importlib.import_module("tests")
    names = [n for n in dir(tests) if n.startswith("test_")]
    total = len(names)
    for n in names:
        try:
            getattr(tests, n)()
            passed += 1
        except Exception as e:
            failure = failure or f"{n}: {type(e).__name__}: {str(e)[:150]}"
except Exception as e:
    failure = f"import: {type(e).__name__}: {str(e)[:200]}"
    total = total or 1
print(json.dumps({"passed": passed, "total": total, "failure": failure}), flush=True)
if passed == total:
    bench = open("bench.txt", encoding="utf-8").read()
    def per_call(module):
        timer = timeit.Timer(bench, globals={"m": importlib.import_module(module)})
        number, _ = timer.autorange()
        return min(timer.repeat(3, number)) / number
    ref = per_call("reference")
    print(json.dumps({"ref_seconds": ref}), flush=True)
    print(json.dumps({"seconds": per_call("solution")}), flush=True)
"""


def _docker_cmd(folder: Path) -> list[str]:
    cfg = load_config()["coder"]["sandbox"]
    return ["docker", "run", "--rm", "--network", "none", "--memory", "1g",
            "--cpus", str(cfg.get("cpus", 2)), "--pids-limit", "256",
            "--security-opt", "no-new-privileges", "-v", f"{folder}:/work", "-w", "/work",
            cfg.get("base_image", "python:3.12-slim"),
            "python", "-I", "/work/grade.py"]  # fmt: skip


def grade(answers: dict[str, str], tasks: dict[str, Task], work: Path) -> dict[str, dict]:
    """Run every answer's hidden tests and benchmark in one container (no network)."""
    if work.exists():
        shutil.rmtree(work)
    for tid, code in answers.items():
        t = tasks[tid]
        d = work / "tasks" / tid
        d.mkdir(parents=True)
        for name, text in (("solution.py", code), ("tests.py", t.tests),
                           ("reference.py", t.reference), ("bench.txt", t.bench)):  # fmt: skip
            (d / name).write_text(text, encoding="utf-8")
    (work / "grade.py").write_text(GRADER % {"timeout": TASK_TIMEOUT}, encoding="utf-8")
    (work / "one.py").write_text(ONE_TASK, encoding="utf-8")
    limit = 60 + TASK_TIMEOUT * len(answers)
    try:
        r = subprocess.run(_docker_cmd(work), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=limit)  # fmt: skip
        out = r.stdout
    except subprocess.TimeoutExpired:
        out = ""
    finally:
        shutil.rmtree(work, ignore_errors=True)
    m = re.search(r"^RESULTS (.*)$", out, re.MULTILINE)
    if not m:
        raise RuntimeError(f"the practice container gave no results: {out[-300:]}")
    return json.loads(m.group(1))


# ---------- quality, in code ----------
def code_lines(code: str) -> int:
    return sum(1 for line in code.splitlines() if line.strip() and not line.strip().startswith("#"))


BRANCHES = (ast.If, ast.For, ast.While, ast.Try, ast.ExceptHandler, ast.BoolOp, ast.IfExp,
            ast.comprehension, ast.With, ast.AsyncFor)  # fmt: skip


def complexity(code: str) -> int:
    """The most branchy function (1 + its branches); 99 when the code does not parse."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return 99
    funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]
    return max((1 + sum(isinstance(x, BRANCHES) for x in ast.walk(f)) for f in funcs), default=1)


def ruff_issues(code: str, folder: Path) -> int | None:
    """How many ruff warnings the code has (None: ruff is not available)."""
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / "solution.py"
    f.write_text(code, encoding="utf-8")
    try:
        r = subprocess.run([sys.executable, "-m", "ruff", "check", "--isolated", "--no-cache",
                            "--select", RUFF_RULES, "--line-length", "100",
                            "--output-format", "json", str(f)],
                           capture_output=True, text=True, timeout=60)  # fmt: skip
        return len(json.loads(r.stdout or "[]"))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    finally:
        f.unlink(missing_ok=True)


def score(task: Task, code: str, result: dict, seconds: float, issues: int | None) -> dict:
    """One answer's score out of 100, with its parts (see the module docstring)."""
    total = max(result.get("total") or 0, 1)
    passed = result.get("passed") or 0
    parts = {"tests": round(60 * passed / total, 1), "quality": 0.0, "speed": 0.0, "time": 0.0}
    ratio = None
    if passed == total:
        ruff_pts = 10.0 if issues is None else max(0.0, 10 - 3 * issues)
        size = code_lines(code) / max(code_lines(task.reference), 1)
        size_pts = 5.0 if size <= 1.5 else max(0.0, 5 * (1 - (size - 1.5) / 1.5))
        extra = complexity(code) - complexity(task.reference)
        branch_pts = 5.0 if extra <= 2 else max(0.0, 5 - (extra - 2))
        parts["quality"] = round(ruff_pts + size_pts + branch_pts, 1)
        ratio = (result.get("seconds") or 1e9) / max(result.get("ref_seconds") or 1e-9, 1e-9)
        speed = 15.0 if ratio <= 1.25 else max(0.0, 15 * (1 - (ratio - 1.25) / 3.75))
        took = 5.0 if seconds <= 30 else max(0.0, 5 * (1 - (seconds - 30) / 150))
        parts["speed"], parts["time"] = round(speed, 1), round(took, 1)
    return {"score": round(sum(parts.values()), 1), "parts": parts,
            "tests": f"{passed}/{result.get('total') or 0}",
            "speed_ratio": round(ratio, 2) if ratio is not None else None,
            "failure": result.get("failure", "")[:200]}  # fmt: skip


def summary(rows: list[dict]) -> dict:
    """Average score overall and per kind (rows: {"kind", "score", ...})."""
    by_kind = {}
    for k in KINDS:
        mine = [r["score"] for r in rows if r["kind"] == k]
        if mine:
            by_kind[k] = round(sum(mine) / len(mine), 1)
    avg = round(sum(r["score"] for r in rows) / len(rows), 1) if rows else 0.0
    return {"score": avg, "by_kind": by_kind, "tests_passed": sum(
        int(r["tests"].split("/")[0]) for r in rows)}  # fmt: skip


async def run(router, tasks: list[Task], guide_for, work: Path, before=None) -> list[dict]:
    """Solve and grade `tasks`. `guide_for(task)` gives the guide text for a task (picked in
    code); `before()` is awaited before each model call (the night pauses there when you use
    Vision). Returns one row per task."""
    import asyncio

    answers, secs = {}, {}
    for t in tasks:
        if before:
            await before()
        try:
            answers[t.id], secs[t.id] = await solve(router, t, guide_for(t))
        except Exception as e:  # a failed call is a wrong answer, the run goes on
            log_event("practice_solve_error", task=t.id, error=repr(e)[:200])
            answers[t.id], secs[t.id] = "", 0.0
    by_id = {t.id: t for t in tasks}
    results = await asyncio.to_thread(grade, answers, by_id, work / "grade")
    rows = []
    for t in tasks:
        issues = await asyncio.to_thread(ruff_issues, answers[t.id], work / "ruff")
        row = score(t, answers[t.id], results.get(t.id, {}), secs[t.id], issues)
        rows.append({"id": t.id, "kind": t.kind, "seconds": secs[t.id], **row,
                     "code": answers[t.id][:4000]})  # fmt: skip
    log_event("practice_run", tasks=len(rows), **summary(rows))
    return rows
