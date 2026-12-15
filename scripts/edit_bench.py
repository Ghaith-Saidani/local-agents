"""Measure the Coder's edits: how often the local model's edits are rejected, and the score of
what it ends up with (fix/line-number-edits). The same script runs before and after a change:

    python scripts/edit_bench.py before      # saves memory/edit_bench/before.json
    python scripts/edit_bench.py after

Each of the 21 coding practice tasks (finetune/practice/) is given to the Coder's own edit
prompt and edit check (`coder.EDIT_PROMPT`, `coder.render`, `ws.show`, `ws.apply_edits`; on
main, without `ws.show`),
with the Coder's retries: a rejected edit is shown back to the model, up to max_attempts.
Guides are left out (they change the fields asked for) and the hidden tests stay hidden.
The final solution.py is then graded like a learning night (core/practice.py, in Docker).
One more case: "rename average to mean everywhere" in a small 3-file project (Phase 19).
Local model only, temperature 0.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import coder, practice  # noqa: E402
from core.config import load_config, project_path  # noqa: E402
from core.projects import CodeWorkspace, Project  # noqa: E402
from core.router import Router, ask  # noqa: E402

ATTEMPTS = load_config()["coder"].get("max_attempts", 3)

RENAME_FILES = {
    "stats.py": '''"""Small statistics helpers."""


def average(numbers):
    """The mean of a list of numbers (0.0 when empty)."""
    if not numbers:
        return 0.0
    return sum(numbers) / len(numbers)


def spread(numbers):
    """How far the numbers go from their average, at most."""
    mid = average(numbers)
    return max((abs(n - mid) for n in numbers), default=0.0)
''',
    "report.py": '''"""A one-line report of some scores."""

from stats import average, spread


def report(scores):
    return f"average {average(scores):.1f}, spread {spread(scores):.1f}"
''',
    "tests/test_stats.py": """from report import report
from stats import average


def test_average():
    assert average([1, 2, 3]) == 2


def test_report():
    assert report([1, 3]) == "average 2.0, spread 1.0"
""",
}
RENAME_TASK = (
    "Rename the function average to mean everywhere: its definition, the imports and every "
    "call, in all files. Keep the report text as it is."
)


def workspace(folder: Path, files: dict[str, str]) -> CodeWorkspace:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    project = Project("bench", folder, "python -m pytest -q", "main")
    return CodeWorkspace(project, "bench", folder)


async def run_edits(router, ws: CodeWorkspace, task: str, paths: list[str]) -> dict:
    """The Coder's edit step, with its retries, on the whole of `paths`."""
    rejected, errors, seconds, plans = 0, [], 0.0, []  # plans: to replay the answers offline
    previous, attempts = "", 0
    for attempts in range(1, ATTEMPTS + 1):
        context = []
        for p in paths:
            lines = ws.read(p).splitlines()
            context.append(coder.Snippet(p, 1, len(lines), "\n".join(lines)))
        ws.show(context)
        shown = coder.render(context)
        prompt = coder.EDIT_PROMPT.format(project="bench", guide="", task=task, tests="",
                                          previous=previous, context=shown, fields="",
                                          rules="")  # fmt: skip
        start = time.perf_counter()
        try:
            res = await ask(router, prompt, coder.edit_schema(), profile="general",
                            max_tokens=1200)  # fmt: skip
            seconds += time.perf_counter() - start
            plan = res.json()
            plans.append(plan)
            edits = [e for e in plan.get("edits") or [] if isinstance(e, dict)]
            if not edits:
                raise ValueError("you returned no edits")
            ws.apply_edits(edits)
            return {"rejected": rejected, "attempts": attempts, "applied": True,
                    "errors": errors, "seconds": round(seconds, 1), "plans": plans}  # fmt: skip
        except (ValueError, OSError) as e:
            rejected += 1
            errors.append(str(e)[:200])
            previous = f"\nYour previous attempt could not be applied: {e}\n"
    return {"rejected": rejected, "attempts": attempts, "applied": False, "errors": errors,
            "seconds": round(seconds, 1), "plans": plans}  # fmt: skip


async def practice_run(router, work: Path) -> list[dict]:
    tasks = practice.load_tasks()
    rows, answers = [], {}
    for t in tasks:
        folder = work / t.id
        folder.mkdir(parents=True)
        ws = workspace(folder, {"solution.py": t.start})
        r = await run_edits(router, ws, f"{t.text}\n(The code is in solution.py.)",
                            ["solution.py"])  # fmt: skip
        answers[t.id] = ws.read("solution.py")
        rows.append({"id": t.id, "kind": t.kind, **r})
        print(t.id, "rejected", r["rejected"], "applied", r["applied"], flush=True)
    by_id = {t.id: t for t in tasks}
    results = await asyncio.to_thread(practice.grade, answers, by_id, work / "grade")
    for row in rows:
        t = by_id[row["id"]]
        issues = practice.ruff_issues(answers[t.id], work / "ruff")
        row.update(practice.score(t, answers[t.id], results.get(t.id, {}), row["seconds"],
                                  issues))  # fmt: skip
    return rows


async def rename_run(router, work: Path) -> dict:
    folder = work / "rename"
    folder.mkdir(parents=True)
    ws = workspace(folder, RENAME_FILES)
    r = await run_edits(router, ws, RENAME_TASK, list(RENAME_FILES))
    texts = {p: ws.read(p) for p in RENAME_FILES}
    left = [p for p, text in texts.items() if "average(" in text or "import average" in text]
    pytest = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    tests = await asyncio.to_thread(subprocess.run, pytest, cwd=folder, capture_output=True,
                                    text=True, timeout=120)  # fmt: skip
    return {**r, "old_name_left_in": left, "tests_pass": tests.returncode == 0,
            "renamed": not left and "def mean(" in texts["stats.py"]}  # fmt: skip


async def main(label: str) -> None:
    router = Router()
    work = Path(tempfile.mkdtemp(prefix="edit_bench_"))
    try:
        rows = await practice_run(router, work)
        rename = await rename_run(router, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    calls = sum(r["attempts"] for r in rows)
    out = {
        "label": label,
        "tasks": len(rows),
        "model_calls": calls,
        "rejected": sum(r["rejected"] for r in rows),
        "rejection_rate": round(sum(r["rejected"] for r in rows) / max(calls, 1), 3),
        "tasks_never_applied": sum(not r["applied"] for r in rows),
        **practice.summary(rows),
        "rename": rename,
        "rows": rows,
    }
    folder = project_path("memory") / "edit_bench"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{label}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "run"))
