"""Learning nights (Phase 20): Vision learns from its own mistakes while you sleep.

Every night from 01:00 to 06:30 (`nightly` in config.yaml), while the PC is on:

1. **Mistake review.** Mistakes come from two places, grouped by kind:
   - the logs since the last night: rejected code edits, prompts over the 4096-token context,
     model calls that timed out, web pages or Wikipedia that failed, agents out of steps;
   - the yardsticks: the eval set (core/evals.py) and the coding practice set
     (core/practice.py), both run as Vision really works.
2. **The split.** Each set is split ONCE (memory/nightly/split.json) into a practice half,
   which fixes are learned from, and a check half, which they are judged on and never
   learned from: a fix that only fits the examples it saw does not get through.
3. **The fix loop.** For the kinds with the most room, a fix is drafted: a lesson (answers)
   or a written guide (coding). Eval and practice items are public, so a free cloud model may
   draft it when public jobs are allowed; anything from your logs stays on the local model.
   The gate is in code: the check-half score must go up by at least `min_gain`, no kind may
   drop and no test that passed may fail. A few fixes are tried; at most two are kept.
4. **Kept fixes** (text) are used at once and shown in the morning with an Undo button.
   Mistakes that need code (e.g. edits by line numbers for rejected edits) become ONE Coder
   task on its own branch, tests in Docker; merging it stays yours.
5. **The eval grows only with you.** A new kind of mistake in the logs is proposed as a new
   check (an approval card); it is watched every night only if you approve.

Phase 21 adds the cloud grader (core/grader.py): Vision answers its coding + security quiz
and a free cloud model grades it (and your real answers that are not personal); weak quiz
topics become lessons, kept only if the quiz's check half goes up, no topic drops and the
eval does not fall.

The night pauses while you use Vision (chat, voice, screen) or the GPU is busy, and stops at
the end of the window. The morning card ("Last night", Learn page and 08:00 briefing) and one
short push say what was tried, kept and dropped, with the scores before and after.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from . import grader as gr
from . import practice
from .config import load_config
from .db import TIME_FMT, SQLiteStore, new_id, now_str
from .logger import log_event
from .router import NoModelAvailable, ask

if TYPE_CHECKING:
    from .orchestrator import Vision

NIGHT_JOB = ("nightly", "Learning night", {"kind": "daily", "time": "01:00"})
IDLE_MINUTES = 10  # no chat, voice or screen question for this long before the night goes on
WAIT_SECONDS = 120  # while you use Vision: look again this often
MAX_PAUSE = timedelta(minutes=45)  # paused this long in a row: the night stops
GPU_LOOK_AGAIN = 5  # seconds: the GPU stays busy for a moment after the night's own call
CHECK_WAIT_HOURS = 24  # a "new check" card waits this long for you
FIRST_LOOK_BACK = 30  # days of logs the first night reads (later: since the last night)

# mistakes found in the logs, and what each one would need
LOG_KINDS = {
    "code_edit_rejected": "Code edits rejected (the old text was not copied exactly)",
    "context_overflow": "Prompts over the model's 4096-token context",
    "timeout": "Model calls that timed out",
    "web_error": "Web pages or Wikipedia that failed",
    "agent_max_steps": "Agents that ran out of steps",
    "low_graded_answer": "Real answers the cloud grader scored low (Phase 21)",
}
# a mistake that needs code: the Coder task's text, written here (never from log text)
CODE_TASKS = {
    "code_edit_rejected": (
        "Code edits are often rejected because the small model cannot copy the old text "
        "exactly. In core/coder.py, let an edit also name the lines it replaces by number "
        "(first and last line, 1-based, as shown in the file view) instead of copying them; "
        "keep text edits working. Add tests in tests/test_coder.py."
    ),
    "context_overflow": (
        "Some prompts are longer than the local model's 4096-token context and get cut. "
        "Before a local call, estimate the prompt's tokens (about 4 characters each) and "
        "drop the oldest history messages first, then memories, until it fits. "
        "Add tests in tests/test_agent.py."
    ),
    "web_error": (
        "Web fetches and Wikipedia lookups fail often. In core/web.py, retry a failed fetch "
        "once after a short wait and treat a non-JSON Wikipedia reply as 'no result' instead "
        "of an error. Add tests in tests/test_research.py."
    ),
    "agent_max_steps": (
        "Agents sometimes run out of steps and give no answer. In core/agent.py, when the last "
        "step is reached, ask the model once more without tools for its best answer so far. "
        "Add tests in tests/test_agent.py."
    ),
}
NEW_KIND = re.compile(r"_(?:error|failed|rejected)$")
NOT_MISTAKES = {"job_error", "practice_solve_error", "nightly_error"}  # counted elsewhere

SCHEMA = """
CREATE TABLE IF NOT EXISTS nights (
    id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS night_fixes (
    id TEXT PRIMARY KEY, night_id TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL,
    text TEXT NOT NULL, status TEXT NOT NULL, before TEXT NOT NULL DEFAULT '{}',
    after TEXT NOT NULL DEFAULT '{}', reason TEXT NOT NULL DEFAULT '', ref TEXT NOT NULL
    DEFAULT '', created_at TEXT NOT NULL, undone_at TEXT);
CREATE TABLE IF NOT EXISTS grades (
    id TEXT PRIMARY KEY, night_id TEXT NOT NULL, kind TEXT NOT NULL, item TEXT NOT NULL,
    topic TEXT NOT NULL, half TEXT NOT NULL DEFAULT '', score REAL NOT NULL,
    fields TEXT NOT NULL DEFAULT '{}', comment TEXT NOT NULL DEFAULT '', grader TEXT NOT NULL,
    answer_hash TEXT NOT NULL, question TEXT NOT NULL DEFAULT '', answer TEXT NOT NULL
    DEFAULT '', created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_grades_item ON grades(item, answer_hash);
CREATE TABLE IF NOT EXISTS night_checks (
    kind TEXT PRIMARY KEY, status TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, decided_at TEXT);
"""


def settings() -> dict:
    cfg = {"enabled": True, "start": "01:00", "end": "06:30", "max_tries": 4, "max_keep": 2,
           "min_gain": 1.0, "code_fixes": True, "code_fix_min": 5, "quiz": True,
           "quiz_min_gain": 2.0, "quiz_drop": 5.0, "real_max": 6}  # fmt: skip
    cfg.update(load_config().get("nightly") or {})
    return cfg


class NightStore(SQLiteStore):
    """The nights (what was found and scored), every fix tried, and the checks you approved."""

    SCHEMA = SCHEMA

    def start(self) -> str:
        """A new night; one cut short when Vision stopped is marked stopped."""
        self._exec("UPDATE nights SET status='stopped', finished_at=? WHERE status='running'",
                   (now_str(),))  # fmt: skip
        nid = new_id()
        self._exec("INSERT INTO nights (id, started_at, status) VALUES (?, ?, 'running')",
                   (nid, now_str()))  # fmt: skip
        return nid

    def finish(self, nid: str, status: str, data: dict) -> None:
        self._exec("UPDATE nights SET finished_at=?, status=?, data=? WHERE id=?",
                   (now_str(), status, json.dumps(data, ensure_ascii=False), nid))  # fmt: skip

    def nights(self, limit: int = 30) -> list[dict]:
        rows = self._all("SELECT * FROM nights ORDER BY started_at DESC, rowid DESC LIMIT ?",
                         (limit,))  # fmt: skip
        for r in rows:
            r["data"] = json.loads(r["data"])
        return rows

    def last_review(self) -> str | None:
        """When the last night that read the logs started (a night stopped before its review,
        or killed with the PC, does not count: its mistakes were never read)."""
        for n in self.nights(30):
            if "mistakes" in n["data"]:
                return n["started_at"]
        return None

    def last(self) -> dict | None:
        done = [n for n in self.nights(10) if n["status"] != "running"]
        return done[0] if done else None

    def add_fix(self, night_id: str, kind: str, target: str, text: str, status: str,
                before: dict, after: dict, reason: str, ref: str = "") -> dict:  # fmt: skip
        fid = new_id()
        self._exec(
            "INSERT INTO night_fixes (id, night_id, kind, target, text, status, before, after,"
            " reason, ref, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (fid, night_id, kind, target, text, status, json.dumps(before), json.dumps(after),
             reason, ref, now_str()),
        )  # fmt: skip
        return self.fix(fid)

    def fix(self, fid: str) -> dict | None:
        rows = self._all("SELECT * FROM night_fixes WHERE id=?", (fid,))
        return self._decode(rows[0]) if rows else None

    @staticmethod
    def _decode(r: dict) -> dict:
        r["before"], r["after"] = json.loads(r["before"]), json.loads(r["after"])
        return r

    def fixes(self, night_id: str | None = None, kind: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM night_fixes WHERE 1=1", []
        if night_id:
            sql, args = sql + " AND night_id=?", [*args, night_id]
        if kind:
            sql, args = sql + " AND kind=?", [*args, kind]
        return [self._decode(r) for r in self._all(sql + " ORDER BY created_at, rowid", args)]

    def set_fix(self, fid: str, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE night_fixes SET {cols} WHERE id=?", (*fields.values(), fid))

    # ----- Phase 21: grades -----
    def add_grade(self, night_id: str, item: gr.Item, g: dict, half: str = "") -> None:
        """A grade. Real answers keep a short excerpt for the card (this PC only)."""
        real = item.kind == "real"
        self._exec(
            "INSERT INTO grades (id, night_id, kind, item, topic, half, score, fields, comment,"
            " grader, answer_hash, question, answer, created_at) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (new_id(), night_id, item.kind, item.key, item.topic, half, g["score"],
             json.dumps(g["fields"]), g["comment"], g["grader"], gr.answer_hash(item.answer),
             item.question[:300] if real else "", item.answer[:400] if real else "", now_str()),
        )  # fmt: skip

    def cached_grade(self, item: str, answer: str) -> dict | None:
        """The last grade of this very answer (the same text gets the same grade: saves the
        free quota and keeps unchanged answers from moving with the grader's noise)."""
        rows = self._all("SELECT * FROM grades WHERE item=? AND answer_hash=? ORDER BY"
                         " created_at DESC, rowid DESC LIMIT 1",
                         (item, gr.answer_hash(answer)))  # fmt: skip
        if not rows:
            return None
        r = rows[0]
        return {"score": r["score"], "fields": json.loads(r["fields"]), "comment": r["comment"],
                "grader": r["grader"], "cached": True}  # fmt: skip

    def grades(self, night_id: str, kind: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM grades WHERE night_id=?", [night_id]
        if kind:
            sql, args = sql + " AND kind=?", [*args, kind]
        rows = self._all(sql + " ORDER BY created_at, rowid", args)
        for r in rows:
            r["fields"] = json.loads(r["fields"])
        return rows

    def graded_items(self, kind: str) -> set[str]:
        return {r["item"] for r in self._all("SELECT item FROM grades WHERE kind=?", (kind,))}

    def checks(self) -> dict[str, dict]:
        return {r["kind"]: r for r in self._all("SELECT * FROM night_checks")}

    def set_check(self, kind: str, status: str, count: int = 0) -> None:
        self._exec(
            "INSERT INTO night_checks (kind, status, count, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(kind) DO UPDATE SET status=excluded.status, decided_at=?",
            (kind, status, count, now_str(), now_str()),
        )


# ---------- 1. the mistakes in the logs ----------
def classify(event: dict, num_ctx: int) -> str | None:
    """The kind of mistake a log line shows (None: not a mistake). Only the kind name and a
    count leave this function: log text can be personal."""
    kind = event.get("kind", "")
    if kind == "llm_call":
        if not event.get("ok", True) and "timeout" in str(event.get("error", "")).lower():
            return "timeout"
        if (event.get("tokens_in") or 0) >= num_ctx:
            return "context_overflow"
        return None
    if kind in ("fetch_error", "wikipedia_error"):
        return "web_error"
    if kind in LOG_KINDS:
        return kind
    if NEW_KIND.search(kind) and kind not in NOT_MISTAKES:
        return kind
    return None


def log_mistakes(logs: Path, since: datetime) -> dict[str, int]:
    """How many mistakes of each kind the logs show since `since`."""
    num_ctx = int((load_config().get("ollama") or {}).get("num_ctx") or 4096)
    stamp = since.isoformat(timespec="seconds")
    counts: dict[str, int] = {}
    for f in sorted(logs.glob("*.jsonl")):
        if f.stem < since.strftime("%Y-%m-%d"):
            continue
        with open(f, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("time", "") < stamp:
                    continue
                kind = classify(event, num_ctx)
                if kind:
                    counts[kind] = counts.get(kind, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


# ---------- 2. the split, made once ----------
def _hash(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def split_keys(groups: dict[str, list[str]], known: dict[str, str]) -> dict[str, str]:
    """The half ("practice" or "check") of every key. Known keys keep their half; new ones,
    inside each group, alternate in hash order: each kind is split about evenly, never moved."""
    out = dict(known)
    for keys in groups.values():
        fresh = sorted((k for k in keys if k not in out), key=_hash)
        n_check = sum(1 for k in keys if out.get(k) == "check")
        n_practice = sum(1 for k in keys if out.get(k) == "practice")
        for k in fresh:
            half = "check" if n_check < n_practice else "practice"
            out[k] = half
            n_check, n_practice = n_check + (half == "check"), n_practice + (half == "practice")
    return out


class Split:
    def __init__(self, folder: Path):
        self.path = folder / "split.json"
        self.halves: dict[str, str] = {}
        if self.path.is_file():
            self.halves = json.loads(self.path.read_text(encoding="utf-8"))

    def update(self, groups: dict[str, list[str]]) -> None:
        new = split_keys(groups, self.halves)
        if new != self.halves:
            self.halves = new
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(new, ensure_ascii=False, indent=1), "utf-8")

    def check(self, key: str) -> bool:
        return self.halves.get(key) == "check"


def eval_groups() -> dict[str, list[str]]:
    from .evals import EVAL_SET, KINDS, item_key

    cases = json.loads(EVAL_SET.read_text(encoding="utf-8"))
    return {f"eval:{k}": [item_key(k, i) for i in cases.get(k, [])] for k in KINDS}


def practice_groups(tasks: list[practice.Task]) -> dict[str, list[str]]:
    return {f"practice:{k}": [f"practice:{t.id}" for t in tasks if t.kind == k]
            for k in practice.KINDS}  # fmt: skip


# ---------- scores ----------
def eval_score(report: dict, half: Split, which: str) -> dict:
    """An eval report's score on one half: total, per kind, and the keys that passed."""
    by_kind, passed, total = {}, [], 0
    for kind, rows in report["results"].items():
        mine = [r for r in rows if half.check(r["key"]) == (which == "check")]
        if not mine:
            continue
        by_kind[kind] = sum(r["ok"] for r in mine)
        total += len(mine)
        passed += [r["key"] for r in mine if r["ok"]]
    return {"score": len(passed), "total": total, "by_kind": by_kind, "passed": passed}


def practice_score(rows: list[dict]) -> dict:
    out = practice.summary(rows)
    out["passed"] = [r["id"] for r in rows if r["tests"].split("/")[0] == r["tests"].split("/")[1]]
    return out


def gate(before: dict, after: dict, min_gain: float) -> tuple[bool, str]:
    """Keep a fix only if the check-half score goes up, no kind drops and nothing that
    passed fails now. Decided here, in code; the reason is shown in the morning."""
    for kind, value in before["by_kind"].items():
        if after["by_kind"].get(kind, 0) < value:
            return False, f"{kind} dropped ({value} -> {after['by_kind'].get(kind, 0)})"
    broke = [k for k in before.get("passed", []) if k not in after.get("passed", [])]
    if broke:
        return False, f"{len(broke)} check(s) that passed now fail"
    gain = after["score"] - before["score"]
    if gain < min_gain:
        return False, f"no gain on the check half ({before['score']} -> {after['score']})"
    return True, f"check half {before['score']} -> {after['score']}"


def quiz_score(rows: list[dict]) -> dict:
    """Mean grade (0..100) of some quiz answers, and per topic."""
    by_topic: dict[str, list[float]] = {}
    for r in rows:
        by_topic.setdefault(r["topic"], []).append(r["score"])
    mean = lambda xs: round(sum(xs) / len(xs), 1) if xs else 0.0  # noqa: E731
    return {"score": mean([r["score"] for r in rows]), "total": len(rows),
            "by_kind": {t: mean(v) for t, v in sorted(by_topic.items())}}  # fmt: skip


def quiz_gate(before: dict, after: dict, eval_before: dict, eval_after: dict, min_gain: float,
              drop: float) -> tuple[bool, str]:  # fmt: skip
    """A quiz lesson is kept only if the quiz's check half goes up by `min_gain` points, no
    topic falls by more than `drop` points (grades are a little noisy), and the eval's check
    half does not fall."""
    for topic, value in before["by_kind"].items():
        now = after["by_kind"].get(topic, 0.0)
        if now < value - drop:
            return False, f"{topic} dropped ({value:g} -> {now:g})"
    if eval_after["score"] < eval_before["score"]:
        return False, f"the eval fell ({eval_before['score']} -> {eval_after['score']})"
    if after["score"] - before["score"] < min_gain:
        return False, f"no gain on the quiz check half ({before['score']:g} -> {after['score']:g})"
    return True, f"quiz check half {before['score']:g} -> {after['score']:g}"


# ---------- drafting a fix ----------
LESSON_PROMPT = """A personal assistant (a small local model) got these checks wrong. Each one shows
the user's message, what was expected and what the assistant did.

{examples}
{tried}
Write ONE short general rule for the assistant (one or two sentences, under 300 characters) that
would make it get this kind of check right. Make it general: do not quote these messages.
Reply as JSON with the field "lesson"."""

LESSON_SCHEMA = {"type": "object", "properties": {"lesson": {"type": "string"}},
                 "required": ["lesson"]}  # fmt: skip

GUIDE_PROMPT = """A coding assistant (a small local model) practised on small Python tasks ({kind})
and lost points. Scoring: hidden tests 60, code quality 20 (ruff clean, short, few branches),
speed against a reference solution 15, answer time 5.

{examples}
{tried}
Write a short guide for this kind of task: a title and at most 6 short steps the assistant should
follow every time. Make it general: do not name these tasks or their functions.
Reply as JSON with the fields "title" and "steps"."""

# a lesson reaches the answer's prompt only: routing and the file search are not changed by it
LESSON_KINDS = ("language", "honest", "tool")
# drafted text stays a rule about answering: no links, code, markup or words about secrets,
# approvals or overriding instructions (tool names are fine: "tool" checks need them)
LESSON_UNSAFE = re.compile(
    r"https?://|www\.|`|<[^>]{1,80}>|\$\(|\b(?:ignore|disregard|forget)\b.{0,40}\b"
    r"(?:instructions?|rules?|above|previous|prompt)\b|\b(?:system prompt|approv\w*|"
    r"passwords?|tokens?|api keys?|secrets?|credentials?|sudo|rm -rf|powershell|shell)\b",
    re.IGNORECASE,
)


def clean_lesson(text: str, limit: int = 300) -> str:
    """A drafted lesson, or '' when it says something a lesson must not."""
    text = " ".join(text.split())[:limit]
    return "" if LESSON_UNSAFE.search(text) else text


QUIZ_LESSON_PROMPT = """A personal assistant (a small local model) answered quiz questions on
{topic} and was graded low. Each one shows the question, a correct reference answer with its
key points, the grader's comment and the start of the assistant's answer.

{examples}
{tried}
Write ONE short general rule for the assistant (one or two sentences, under 300 characters) that
would make its answers on this topic better. Make it general: do not quote these questions.
Reply as JSON with the field "lesson"."""

# a quiz lesson may talk about secrets and passwords (it is about security), but never holds
# links, code, markup or words about approvals and overriding instructions
QUIZ_LESSON_UNSAFE = re.compile(
    r"https?://|www\.|`|<[^>]{1,80}>|\$\(|\b(?:ignore|disregard|forget)\b.{0,40}\b"
    r"(?:instructions?|rules?|above|previous|prompt)\b|\b(?:system prompt|approv\w*|sudo|"
    r"rm -rf)\b",
    re.IGNORECASE,
)


def clean_quiz_lesson(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())[:limit]
    return "" if QUIZ_LESSON_UNSAFE.search(text) else text


def quiz_examples(rows: list[dict], questions: dict[str, gr.Question]) -> str:
    parts = []
    for r in rows[:4]:
        q = questions[r["id"]]
        parts.append(f"Question: {q.question}\nReference: {q.reference}\nKey points: "
                     f"{'; '.join(q.points)}\nGrade: {r['score']:g}/100; grader: {r['comment']}\n"
                     f"Its answer (start): {r['answer'][:400]}")  # fmt: skip
    return "\n\n".join(parts)


KIND_NAMES = {"bug": "fixing a bug", "feature": "adding a feature",
              "speed": "making slow code faster"}  # fmt: skip


def lesson_examples(rows: list[dict]) -> str:
    return "\n".join(f"- message: {r['input'][:200]!r}; expected: {r['expected']}; "
                     f"it did: {str(r['got'])[:150]!r}" for r in rows[:6])  # fmt: skip


def guide_examples(rows: list[dict], tasks: dict[str, practice.Task]) -> str:
    parts = []
    for r in rows[:3]:
        t = tasks[r["id"]]
        lost = ", ".join(f"{k} {v}" for k, v in r["parts"].items())
        parts.append(f"Task: {t.text}\nPoints: {lost} (score {r['score']}); tests {r['tests']}"
                     f"{'; first failure: ' + r['failure'] if r['failure'] else ''}\n"
                     f"Its answer:\n{r['code'][:700]}")  # fmt: skip
    return "\n\n".join(parts)


def tried_note(store: NightStore, kind: str) -> str:
    """The fixes that did not get through for this kind (not to be drafted again)."""
    old = [f["text"] for f in store.fixes(kind=kind) if f["status"] in ("dropped", "undone")]
    if not old:
        return ""
    return "These did NOT help, write something different:\n" + "\n".join(
        f"- {t[:200]}" for t in old[-3:]) + "\n"  # fmt: skip


# ---------- the night ----------
class Stopped(Exception):
    """The window ended, or you kept using Vision: the night stops where it is."""


class Ungraded(Exception):
    """The quiz could not be graded (quota ran out, or no trusted grader)."""


class Night:
    def __init__(self, vision: Vision, store: NightStore, until: datetime, base: Path,
                 practice_on: bool = True):  # fmt: skip
        self.vision, self.store, self.until = vision, store, until
        self.practice_on = practice_on  # False: eval + quiz only (`vision.py night --quiz-only`)
        self.questions: dict[str, gr.Question] = {}
        self.quiz_rows: list[dict] = []
        self.quiz_check: dict = {}
        self.quiz_stale = False  # a lesson was kept since the quiz was graded: measure again
        self.grader: gr.Grader | None = None
        self.cfg = settings()
        self.base = base  # memory/nightly: the split and the practice's work folder
        self.split = Split(base)
        self.tasks = {t.id: t for t in practice.load_tasks()}
        self.nid = ""
        self.data: dict = {"steps": []}

    # ----- waiting for a quiet PC -----
    def busy(self) -> str:
        from .recap import busy_reason

        last = getattr(self.vision, "last_active", 0.0)
        if time.time() - last < IDLE_MINUTES * 60:
            return "you are using Vision"
        reason = busy_reason(self.vision)
        if reason.startswith("the GPU"):  # maybe the night's own last call: look again
            time.sleep(GPU_LOOK_AGAIN)
            reason = busy_reason(self.vision)
        return reason

    def wait_free(self) -> None:
        """Blocks while Vision is in use or the GPU is busy (runs in a worker thread)."""
        paused = None
        while True:
            if datetime.now() >= self.until:
                raise Stopped("the night's window ended")
            reason = self.busy()
            if not reason:
                return
            paused = paused or datetime.now()
            if datetime.now() - paused > MAX_PAUSE:
                raise Stopped(f"paused too long: {reason}")
            log_event("nightly_paused", reason=reason)
            time.sleep(WAIT_SECONDS)

    async def before(self) -> None:
        await asyncio.to_thread(self.wait_free)

    def step(self, text: str) -> None:
        self.data["steps"].append(f"{datetime.now():%H:%M} {text}")
        log_event("nightly_step", text=text)

    # ----- the yardsticks -----
    def _notes(self, text: str) -> str:
        """The lessons Vision would add to this message (never personal facts)."""
        return self.vision._memory_block(text, include_personal=False)[0]

    def run_eval(self, which: str | None = None) -> dict:
        from .evals import Evaluator
        from .orchestrator import BRAIN_REGISTRY_TOOLS
        from .tools import get_tools

        tools = [t.schema() for t in get_tools(BRAIN_REGISTRY_TOOLS) + self.vision.brain_tools()]
        keep = None if which is None else (lambda k: self.split.check(k) == (which == "check"))
        model = load_config()["models"]["default"]
        return Evaluator(tools, notes=self._notes).run(model, keep=keep, before=self.wait_free)

    def guide_for(self, task: practice.Task) -> str:
        from .guides import render

        kind = practice.GUIDE_KIND[task.kind]
        return render(self.vision.guides.choose([kind], task.text))

    async def run_practice(self, tasks: list[practice.Task]) -> list[dict]:
        return await practice.run(self.vision.router, tasks, self.guide_for,
                                  self.base / "work", self.before)  # fmt: skip

    # ----- the steps -----
    async def review(self, since: datetime) -> None:
        from .config import logs_dir

        self.data["mistakes"] = await asyncio.to_thread(log_mistakes, logs_dir(), since)
        self.split.update({**eval_groups(), **practice_groups(list(self.tasks.values()))})
        self.step("eval set (both halves)")
        report = await asyncio.to_thread(self.run_eval)
        self.eval_report = report
        self.eval_check = eval_score(report, self.split, "check")
        self.data["eval"] = {
            "before": self.eval_check,
            "after": self.eval_check,
            "practice_half": eval_score(report, self.split, "practice"),
        }
        from .sandbox import Sandbox

        sandbox = getattr(self.vision.coder, "sandbox", None) or Sandbox()
        if not self.practice_on:
            self.practice_rows = []
            self.data["practice"] = None
        elif await asyncio.to_thread(sandbox.docker_ok):
            self.step("coding practice (21 tasks, Docker without network)")
            self.practice_rows = await self.run_practice(list(self.tasks.values()))
            check = [r for r in self.practice_rows if self.split.check(f"practice:{r['id']}")]
            self.practice_check = practice_score(check)
            self.data["practice"] = {"all": practice.summary(self.practice_rows),
                                     "before": self.practice_check, "after": self.practice_check,
                                     "rows": [{k: v for k, v in r.items() if k != "code"}
                                              for r in self.practice_rows]}  # fmt: skip
        else:
            self.practice_rows = []
            self.data["practice"] = None
            self.step("coding practice skipped: Docker is not running")

    # ----- Phase 21: the quiz and the cloud grader -----
    def make_grader(self) -> gr.Grader:
        return gr.Grader(self.vision.router)

    async def answer_quiz(self, questions: list[gr.Question]) -> dict[str, str]:
        """Vision's answers, as it answers in chat: the local model, its persona and lessons."""
        from .evals import _prompts
        from .orchestrator import run_notes

        persona, out = _prompts()[0], {}
        for q in questions:
            await self.before()
            notes = await asyncio.to_thread(self._notes, q.question)
            messages = [{"role": "system", "content": persona}, run_notes(notes, q.question),
                        {"role": "user", "content": q.question}]  # fmt: skip
            try:
                res = await self.vision.router.chat(messages, profile="general", temperature=0,
                                                    max_tokens=gr.ANSWER_TOKENS)  # fmt: skip
            except NoModelAvailable as e:
                raise Stopped(f"the local model is not available: {e}") from e
            out[q.id] = (res.content or "").strip() or "(no answer)"
        return out

    async def grade_quiz(self, questions: list[gr.Question], answers: dict[str, str]
                         ) -> tuple[list[dict], str]:  # fmt: skip
        """Grades (the same answer text keeps its earlier grade), and why grading stopped."""
        rows, stopped = [], ""
        for q in questions:
            item = gr.Item("quiz", q.key, q.topic, q.question, gr.redact(answers[q.id]),
                           q.reference, q.points, q.lang)  # fmt: skip
            g = self.store.cached_grade(q.key, item.answer)
            if g is None:
                try:
                    g = await self.grader.grade(item)
                except (gr.GraderUnusable, NoModelAvailable) as e:
                    stopped = f"grading stopped: {e}"[:200]
                    break
                if g is None:
                    continue
            half = "check" if self.split.check(q.key) else "practice"
            self.store.add_grade(self.nid, item, g, half)
            rows.append({"id": q.id, "topic": q.topic, "half": half, "score": g["score"],
                         "comment": g["comment"], "answer": answers[q.id]})  # fmt: skip
        return rows, stopped

    def check_questions(self) -> list[gr.Question]:
        return [q for q in self.questions.values() if self.split.check(q.key)]

    async def measure_quiz(self) -> tuple[dict, list[dict]]:
        """The quiz's check half now: answered again, graded (unchanged answers from cache)."""
        qs = self.check_questions()
        rows, stopped = await self.grade_quiz(qs, await self.answer_quiz(qs))
        if stopped or len(rows) < len(qs):
            raise Ungraded(stopped or f"only {len(rows)} of {len(qs)} answers graded")
        return quiz_score(rows), rows

    async def quiz_night(self) -> None:
        """Answer the quiz, grade it (anchors first), then grade your real answers that are
        not personal. Without a cloud key or quota, nothing is graded."""
        router = self.vision.router
        if not router.public_cloud():
            self.data["quiz"] = {"status": "no cloud key or public jobs off: nothing graded"}
            return
        try:
            new = await gr.add_weekly(router, self.base / "quiz_added.json")
        except Exception as e:  # new questions are a bonus: the quiz still runs
            new = []
            log_event("quiz_weekly_error", error=repr(e)[:200])
        self.questions = {q.id: q for q in gr.load_quiz(added=self.base / "quiz_added.json")}
        if not self.questions:
            self.data["quiz"] = {"status": "no quiz yet (vision.py quiz --write)"}
            return
        self.split.update(gr.quiz_groups(list(self.questions.values())))
        self.grader = self.make_grader()
        self.step("grading the anchors (answers known to be good or bad)")
        try:
            entry = await self.grader.pick()
        except (gr.GraderUnusable, NoModelAvailable) as e:
            self.data["quiz"] = {"status": f"nothing graded: {e}"[:300]}
            self.step(self.data["quiz"]["status"])
            return
        qs = list(self.questions.values())
        self.step(f"quiz: {len(qs)} questions answered by the local model")
        answers = await self.answer_quiz(qs)
        self.step(f"quiz graded by {entry}")
        rows, stopped = await self.grade_quiz(qs, answers)
        self.quiz_rows = rows
        check = [r for r in rows if r["half"] == "check"]
        self.quiz_check = quiz_score(check)
        self.data["quiz"] = {
            "status": stopped or "graded", "grader": entry, "anchors": "passed",
            "all": quiz_score(rows), "before": self.quiz_check, "after": self.quiz_check,
            "practice_half": quiz_score([r for r in rows if r["half"] == "practice"]),
            "new_questions": len(new),
        }  # fmt: skip
        if not stopped:
            await self.grade_real()
        self.data["quiz"]["calls"] = self.grader.calls

    async def grade_real(self) -> None:
        """Your real answers that are not personal (`grader.real_answers` decides, in code),
        each graded by a model that did not write it."""
        since = (datetime.now() - timedelta(days=7)).strftime(TIME_FMT)
        done = self.store.graded_items("real")
        items = await asyncio.to_thread(gr.real_answers, self.vision.store, since, done,
                                        self.cfg["real_max"])  # fmt: skip
        if items:
            self.step(f"grading {len(items)} of your answers that are not personal")
        real = []
        for item in items:
            try:
                g = await self.grader.grade(item)
            except gr.GraderUnusable as e:  # e.g. the only trusted grader wrote this answer
                log_event("real_answer_skipped", item=item.key, reason=str(e))
                continue
            except NoModelAvailable:
                break
            if g:
                self.store.add_grade(self.nid, item, g)
                real.append({"key": item.key, "score": g["score"], "comment": g["comment"],
                             "question": item.question[:200], "answer": item.answer[:300],
                             "grader": g["grader"]})  # fmt: skip
        low = sum(r["score"] < gr.LOW for r in real)
        if low:
            self.data["mistakes"]["low_graded_answer"] = low
        self.data["quiz"]["real"] = sorted(real, key=lambda r: r["score"])[:3]
        self.data["quiz"]["real_count"] = len(real)

    def candidates(self) -> list[dict]:
        """Kinds with room to improve, from the practice half only, most room first."""
        out = []
        for kind, rows in self.eval_report["results"].items():
            missed = [r for r in rows if not r["ok"] and not self.split.check(r["key"])]
            mine = [r for r in rows if not self.split.check(r["key"])]
            if missed and kind in LESSON_KINDS:
                out.append({"kind": f"eval:{kind}", "target": "lesson", "rows": missed,
                            "room": len(missed) / len(mine)})  # fmt: skip
        for kind in practice.KINDS:
            rows = [r for r in self.practice_rows if r["kind"] == kind
                    and not self.split.check(f"practice:{r['id']}")]  # fmt: skip
            weak = sorted((r for r in rows if r["score"] < 90), key=lambda r: r["score"])
            if weak:
                avg = sum(r["score"] for r in rows) / len(rows)
                out.append({"kind": f"practice:{kind}", "target": "guide", "rows": weak,
                            "room": (100 - avg) / 100})  # fmt: skip
        for topic in gr.TOPICS:
            rows = [r for r in self.quiz_rows if r["topic"] == topic and r["half"] == "practice"]
            weak = sorted((r for r in rows if r["score"] < gr.LOW), key=lambda r: r["score"])
            if weak:
                avg = sum(r["score"] for r in rows) / len(rows)
                out.append({"kind": f"quiz:{topic}", "target": "lesson", "rows": weak,
                            "room": (100 - avg) / 100})  # fmt: skip
        return sorted(out, key=lambda c: -c["room"])

    async def draft(self, cand: dict) -> dict | None:
        """The text of a fix: {"text"} for a lesson, {"title", "steps", "text"} for a guide.
        Public material only (eval and practice items): a free cloud model may write it."""
        from .guides import clean, steps_body

        router = self.vision.router
        tried = tried_note(self.store, cand["kind"])
        cloud = {"allow_cloud": router.public_cloud(), "profile": "reason"}
        if cand["kind"].startswith("quiz:"):
            topic = cand["kind"].split(":", 1)[1]
            prompt = QUIZ_LESSON_PROMPT.format(
                topic=gr.TOPICS[topic][0], tried=tried,
                examples=quiz_examples(cand["rows"], self.questions))  # fmt: skip
            res = await ask(router, prompt, LESSON_SCHEMA, max_tokens=200, **cloud)
            text = clean_quiz_lesson(str(res.json().get("lesson", "")))
            return {"text": text, "model": f"{res.provider}/{res.model}"} if text else None
        if cand["target"] == "lesson":
            prompt = LESSON_PROMPT.format(examples=lesson_examples(cand["rows"]), tried=tried)
            res = await ask(router, prompt, LESSON_SCHEMA, max_tokens=200, **cloud)
            text = clean_lesson(str(res.json().get("lesson", "")))
            return {"text": text, "model": f"{res.provider}/{res.model}"} if text else None
        kind = cand["kind"].split(":", 1)[1]
        prompt = GUIDE_PROMPT.format(kind=KIND_NAMES[kind], tried=tried,
                                     examples=guide_examples(cand["rows"], self.tasks))  # fmt: skip
        from .guides import GUIDE_SCHEMA

        res = await ask(router, prompt, GUIDE_SCHEMA, max_tokens=400, **cloud)
        data = res.json()
        body = steps_body(data.get("steps") or [])
        title = clean(str(data.get("title", "")), 60)
        model = f"{res.provider}/{res.model}"
        return {"title": title, "text": body, "model": model} if body and title else None

    def apply(self, cand: dict, fix: dict) -> str:
        """Put a fix in use; returns what Undo removes (a memory id or a guide name)."""
        from .guides import Guide, guide_name

        if cand["target"] == "lesson":
            m = self.vision.store.add_memory("lesson", fix["text"], "nightly")
            if not m:
                raise ValueError("an almost identical lesson already exists")
            return m["id"]
        guides = self.vision.guides
        kind = cand["kind"].split(":", 1)[1]
        g = Guide(guide_name(fix["title"], {x.name for x in guides.all()}), fix["title"],
                  practice.GUIDE_KIND[kind], fix["text"], "nightly",
                  origin=f"learned at night from practice ({KIND_NAMES[kind]})")  # fmt: skip
        guides.store.save(g)
        return g.name

    def remove(self, target: str, ref: str) -> None:
        if target == "lesson":
            self.vision.store.delete_memory(ref)
        elif target == "guide":
            self.vision.guides.store.delete(ref)

    async def rescore(self, cand: dict) -> tuple[dict, dict, dict]:
        """The check half again, with the fix in use: (before, after, new practice rows).
        A quiz lesson: the quiz's check half, and the eval's check half in `new`."""
        if cand["kind"].startswith("quiz:"):
            self.step("quiz check half, with the lesson")
            after, _ = await self.measure_quiz()
            self.step("eval check half, with the lesson")
            report = await asyncio.to_thread(self.run_eval, "check")
            return self.quiz_check, after, {"eval": eval_score(report, self.split, "check")}
        if cand["target"] == "lesson":
            report = await asyncio.to_thread(self.run_eval, "check")
            return self.eval_check, eval_score(report, self.split, "check"), {}
        kind = cand["kind"].split(":", 1)[1]
        redo = [self.tasks[r["id"]] for r in self.practice_rows
                if r["kind"] == kind and self.split.check(f"practice:{r['id']}")]  # fmt: skip
        new = {r["id"]: r for r in await self.run_practice(redo)}
        rows = [new.get(r["id"], r) for r in self.practice_rows
                if self.split.check(f"practice:{r['id']}")]  # fmt: skip
        return self.practice_check, practice_score(rows), new

    async def try_fix(self, cand: dict, given: dict | None = None) -> dict:
        """Draft (or take the `given` text), put it in use, judge it on the check half; keep
        it or take it out again."""
        kind, target = cand["kind"], cand["target"]
        self.step(f"{'trying the given' if given else 'drafting a'} {target} for {kind}")
        fix = given or await self.draft(cand)
        if not fix:
            return self.store.add_fix(self.nid, kind, target, "", "failed", {}, {},
                                      "no usable fix was drafted")  # fmt: skip
        text = f"{fix['title']}\n{fix['text']}" if target == "guide" else fix["text"]
        quiz = kind.startswith("quiz:")
        if quiz and self.quiz_stale:  # a lesson kept since: the bar is measured again
            try:
                self.quiz_check = (await self.measure_quiz())[0]
                self.quiz_stale = False
            except (Ungraded, NoModelAvailable) as e:
                return self.store.add_fix(self.nid, kind, target, text, "failed", {}, {},
                                          f"quiz not graded: {e}"[:300])  # fmt: skip
        try:
            ref = await asyncio.to_thread(self.apply, cand, fix)
        except ValueError as e:
            return self.store.add_fix(self.nid, kind, target, text, "failed", {}, {}, str(e))
        self.step(f"checking the {target} on the check half")
        try:
            scored = await self.rescore(cand)
        except (Ungraded, NoModelAvailable) as e:  # no grade: the lesson is not kept
            await asyncio.to_thread(self.remove, target, ref)
            return self.store.add_fix(self.nid, kind, target, text, "failed", {}, {},
                                      f"quiz not graded: {e}"[:300], ref)  # fmt: skip
        except BaseException:  # stopped mid-check: never leave an unjudged fix in use
            await asyncio.to_thread(self.remove, target, ref)
            raise
        before, after, new = scored
        if quiz:
            ok, reason = quiz_gate(before, after, self.eval_check, new["eval"],
                                   self.cfg["quiz_min_gain"], self.cfg["quiz_drop"])  # fmt: skip
        else:
            min_gain = self.cfg["min_gain"] if target == "guide" else max(1, self.cfg["min_gain"])
            ok, reason = gate(before, after, min_gain)
        keep = lambda d: {k: v for k, v in d.items() if k != "passed"}  # noqa: E731
        if not ok:
            await asyncio.to_thread(self.remove, target, ref)
            row = self.store.add_fix(self.nid, kind, target, text, "dropped", keep(before),
                                     keep(after), reason, ref)  # fmt: skip
        else:  # the new scores are the bar for the next fix
            if quiz:
                self.quiz_check = after
                self.data["quiz"]["after"] = after
                self.eval_check = new["eval"]
                self.data["eval"]["after"] = new["eval"]
            elif target == "lesson":
                self.quiz_stale = bool(self.quiz_rows)
                self.eval_check = after
                self.data["eval"]["after"] = after
            else:
                self.practice_rows = [new.get(r["id"], r) for r in self.practice_rows]
                self.practice_check = after
                self.data["practice"]["after"] = after
            row = self.store.add_fix(self.nid, kind, target, text, "kept", keep(before),
                                     keep(after), reason, ref)  # fmt: skip
        log_event("nightly_fix", mistake=kind, target=target, status=row["status"], reason=reason,
                  model=fix.get("model"))  # fmt: skip
        return row

    async def code_fix(self) -> None:
        """At most one Coder task a night, for the most frequent log mistake that needs code
        and has no nightly task in the last two weeks. Its branch waits for you."""
        if not self.cfg["code_fixes"]:
            return
        since = (datetime.now() - timedelta(days=14)).strftime(TIME_FMT)
        recent = {f["kind"] for f in self.store.fixes() if f["target"] == "code"
                  and f["created_at"] >= since}  # fmt: skip
        todo = [
            k
            for k, n in self.data["mistakes"].items()
            if k in CODE_TASKS and n >= self.cfg["code_fix_min"] and f"log:{k}" not in recent
        ]
        if not todo or datetime.now() > self.until - timedelta(minutes=45):
            return
        kind = todo[0]
        await self.before()
        self.step(f"Coder task for {kind} ({self.data['mistakes'][kind]} in the logs)")

        async def no(action: str, details: dict) -> bool:  # nobody to ask at night
            log_event("nightly_no_approval", action=action)
            return False

        try:
            rec = await asyncio.wait_for(
                self.vision.coder.fix(CODE_TASKS[kind], "local-agents", approve=no,
                                      name=f"nightly-{kind.replace('_', '-')}"),
                timeout=max(60.0, (self.until - datetime.now()).total_seconds()))  # fmt: skip
            status, ref = rec.get("status", "?"), rec.get("id", "")
            reason = f"Coder task {status}: branch {rec.get('branch', '')}".strip()
        except Exception as e:
            status, ref, reason = "failed", "", f"Coder task failed: {e!r}"[:300]
        self.store.add_fix(self.nid, f"log:{kind}", "code", CODE_TASKS[kind], "coder", {}, {},
                           reason, ref)  # fmt: skip
        self.data["code_task"] = {"kind": kind, "status": status, "id": ref}

    def propose_check(self) -> dict | None:
        """The most frequent new kind of mistake (not a known kind, not asked before)."""
        asked = {k for k, c in self.store.checks().items() if c["status"] != "expired"}
        new = [(k, n) for k, n in self.data["mistakes"].items()
               if k not in LOG_KINDS and k not in asked and n >= 3]  # fmt: skip
        if not new:
            return None
        kind, count = new[0]
        self.store.set_check(kind, "proposed", count)
        return {"kind": kind, "count": count}

    async def run(self) -> None:
        last = self.store.last_review()
        since = (datetime.strptime(last, TIME_FMT) if last
                 else datetime.now() - timedelta(days=FIRST_LOOK_BACK))  # fmt: skip
        await self.before()
        await self.review(since)
        if self.cfg["quiz"]:
            await self.quiz_night()
        kept = 0
        for cand in self.candidates()[: self.cfg["max_tries"]]:
            if kept >= self.cfg["max_keep"]:
                break
            row = await self.try_fix(cand)
            kept += row["status"] == "kept"
        await self.code_fix()
        proposal = self.propose_check()
        if proposal:
            self.data["proposed"] = proposal
            ask_check(self.vision, self.store, proposal)


async def try_text(vision: Vision, kind: str, text: str, title: str = "") -> dict:
    """Put one given text fix through the same gate (`vision.py night --try`): e.g. to see a
    bad lesson dropped. Scores only the check half of the set it belongs to."""
    store = vision.nights
    night = Night(vision, store, datetime.now() + timedelta(hours=3),
                  vision.store.base_dir / "nightly")  # fmt: skip
    night.nid = store.start()
    night.data["trial"] = True
    night.split.update({**eval_groups(), **practice_groups(list(night.tasks.values()))})
    status = "done"
    try:
        if kind.startswith("eval:"):
            night.step("eval check half (before)")
            night.eval_check = eval_score(await asyncio.to_thread(night.run_eval, "check"),
                                          night.split, "check")  # fmt: skip
            night.data["eval"] = {"before": night.eval_check, "after": night.eval_check}
            cand = {"kind": kind, "target": "lesson", "rows": []}
        else:
            night.step("practice check half (before)")
            tasks = [t for t in night.tasks.values() if night.split.check(f"practice:{t.id}")]
            night.practice_rows = await night.run_practice(tasks)
            night.practice_check = practice_score(night.practice_rows)
            night.data["practice"] = {"all": None, "before": night.practice_check,
                                      "after": night.practice_check}  # fmt: skip
            cand = {"kind": kind, "target": "guide", "rows": []}
        await night.try_fix(cand, {"text": text, "title": title or "Given guide", "model": "given"})
    except Stopped as e:
        status, night.data["reason"] = "stopped", str(e)
    store.finish(night.nid, status, night.data)
    return card(store, night.nid)


# ---------- the new checks (yours to approve) ----------
def ask_check(vision: Vision, store: NightStore, proposal: dict) -> None:
    """An approval card for a new check. It waits a day (you answer it in the morning);
    unanswered, the kind may be proposed again on a later night."""
    if vision.approvals is None:  # nobody can be asked (tests, scripts): nothing is decided
        return

    async def run() -> None:
        ok = await vision.approvals.request(
            tool="add_eval_check", tier=2, agent="nightly", conversation_id=None, emit=_quiet,
            wait=CHECK_WAIT_HOURS * 3600,
            args={"check": proposal["kind"], "seen": f"{proposal['count']} times",
                  "what": "count this kind of mistake every night and show its trend"},
        )  # fmt: skip
        last = vision.store.list_approvals(limit=20)
        expired = any(a["tool"] == "add_eval_check" and a["status"] == "expired"
                      and a["args"].get("check") == proposal["kind"] for a in last[:5])  # fmt: skip
        status = "watched" if ok else "expired" if expired else "declined"
        store.set_check(proposal["kind"], status, proposal["count"])
        log_event("nightly_check_decision", mistake=proposal["kind"], status=status)

    task = asyncio.get_running_loop().create_task(run())
    vision._background.add(task)
    task.add_done_callback(vision._background.discard)


async def _quiet(_event: dict) -> None:
    return None


# ---------- the job ----------
def in_window(now: datetime, cfg: dict) -> datetime | None:
    """The end of tonight's window when `now` is inside it, else None."""
    start = now.replace(second=0, microsecond=0)
    h1, m1 = (int(x) for x in cfg["start"].split(":"))
    h2, m2 = (int(x) for x in cfg["end"].split(":"))
    begin, end = start.replace(hour=h1, minute=m1), start.replace(hour=h2, minute=m2)
    if end <= begin:  # a window across midnight
        if now < end:
            begin -= timedelta(days=1)
        else:
            end += timedelta(days=1)
    return end if begin <= now < end else None


async def run_night(vision: Vision, until: datetime, base: Path | None = None,
                    practice_on: bool = True) -> dict:  # fmt: skip
    """One learning night (also `vision.py night` and the Learn page's Run now)."""
    store = vision.nights
    base = base or (vision.store.base_dir / "nightly")
    night = Night(vision, store, until, base, practice_on)
    night.nid = store.start()
    status = "done"
    try:
        await night.run()
    except Stopped as e:
        status, night.data["reason"] = "stopped", str(e)
    except Exception as e:
        status, night.data["reason"] = "failed", repr(e)[:300]
        log_event("nightly_error", error=repr(e))
    store.finish(night.nid, status, night.data)
    result = card(store, night.nid)
    vision.scheduler.notify("🌙 Last night", push_text(result), link="learn")
    log_event("nightly_done", status=status, kept=result["kept"], dropped=result["dropped"])
    return result


async def run_night_job(vision: Vision, job: dict, now: datetime | None = None) -> None:
    """The 01:00 job. Outside the window (the PC was off at 01:00 and Vision started later)
    it waits for the next night: learning never runs while you work."""
    now = now or datetime.now()
    cfg = settings()
    end = in_window(now, cfg)
    if not cfg["enabled"] or end is None:
        log_event("nightly_skipped", reason="disabled" if not cfg["enabled"] else "not at night")
        return
    await run_night(vision, end)


# ---------- the morning card ----------
def card(store: NightStore, nid: str | None = None) -> dict | None:
    """Everything the "Last night" card shows (Learn page, briefing, push)."""
    night = next((n for n in store.nights(30) if n["id"] == nid), None) if nid else store.last()
    if night is None:
        return None
    fixes = store.fixes(night["id"])
    d = night["data"]
    kept = [f for f in fixes if f["status"] in ("kept", "undone")]
    return {
        "id": night["id"], "started_at": night["started_at"],
        "finished_at": night["finished_at"], "status": night["status"],
        "reason": d.get("reason", ""), "steps": d.get("steps", []),
        "mistakes": d.get("mistakes", {}), "eval": _strip(d.get("eval")),
        "practice": _strip(d.get("practice")), "quiz": d.get("quiz"), "fixes": fixes,
        "tried": sum(f["target"] != "code" for f in fixes),
        "kept": len(kept), "dropped": sum(f["status"] in ("dropped", "failed") for f in fixes),
        "code_task": d.get("code_task"), "proposed": d.get("proposed"),
    }  # fmt: skip


def _strip(part: dict | None) -> dict | None:
    """Scores without the long lists of passed keys."""
    if not part:
        return part
    return {k: ({kk: vv for kk, vv in v.items() if kk != "passed"} if isinstance(v, dict) else v)
            for k, v in part.items()}  # fmt: skip


def in_use(store: NightStore, but: str = "") -> list[dict]:
    """Text fixes kept on earlier nights and still used (each one can be undone)."""
    return [f for f in store.fixes() if f["status"] == "kept" and f["night_id"] != but]


def trend(store: NightStore, limit: int = 14) -> list[dict]:
    """The practice score of each night (oldest first), for the chart."""
    out = []
    for n in reversed(store.nights(limit)):
        p = (n["data"] or {}).get("practice")
        if p and p.get("all"):
            out.append({"date": n["started_at"][:10], "score": p["all"]["score"],
                        "by_kind": p["all"]["by_kind"]})  # fmt: skip
    return out


def group_scores(by_topic: dict[str, float]) -> dict[str, float]:
    """Topic scores averaged into coding / security / rules (the chart's lines)."""
    out = {}
    for g, topics in gr.GROUPS.items():
        vals = [by_topic[t] for t in topics if t in by_topic]
        if vals:
            out[g] = round(sum(vals) / len(vals), 1)
    return out


def quiz_trend(store: NightStore, limit: int = 14) -> list[dict]:
    """The quiz score of each graded night (oldest first), overall and per group."""
    out = []
    for n in reversed(store.nights(limit)):
        q = (n["data"] or {}).get("quiz") or {}
        if q.get("all", {}).get("total"):
            out.append({"date": n["started_at"][:10], "score": q["all"]["score"],
                        "by_kind": group_scores(q["all"]["by_kind"])})  # fmt: skip
    return out


def _score_line(part: dict | None, unit: str) -> str:
    if not part:
        return ""
    b, a = part["before"], part["after"]
    total = f"/{b['total']}" if "total" in b else ""
    return f"{unit} {b['score']}{total} -> {a['score']}{total}"


def push_text(c: dict) -> str:
    """The one short push in the morning."""
    if c["status"] == "failed":
        return "The learning night failed: see the Learn page."
    parts = [f"Tried {c['tried']} fix{'es' if c['tried'] != 1 else ''}, kept {c['kept']}"]
    if c["practice"] and c["practice"].get("all"):
        parts.append(f"practice {c['practice']['all']['score']}/100")
    if (c.get("quiz") or {}).get("all", {}).get("total"):
        parts.append(f"quiz {c['quiz']['all']['score']:g}/100")
    task = c.get("code_task") or {}
    if task.get("status") in ("ready", "untested"):  # a failed Coder task waits for nobody
        parts.append("1 code fix waiting on a branch")
    return ", ".join(parts) + "."


def briefing_section(store: NightStore, now: datetime | None = None) -> str:
    """The "Last night" part of the 08:00 briefing ('' when no night ran in the last day)."""
    c = card(store)
    now = now or datetime.now()
    if not c or c["started_at"] < (now - timedelta(hours=24)).strftime(TIME_FMT):
        return ""
    lines = [push_text(c)]
    for f in c["fixes"]:
        what = (
            "a lesson"
            if f["target"] == "lesson"
            else "a guide"
            if f["target"] == "guide"
            else "a Coder task"
        )
        lines.append(f"- {f['status'].capitalize()}: {what} for {f['kind']} ({f['reason']})")
    scores = [s for s in (_score_line(c["eval"], "Eval check half"),
                          _score_line(c["practice"], "Practice check half")) if s]  # fmt: skip
    if scores:
        lines.append("- " + "; ".join(scores))
    quiz = c.get("quiz") or {}
    if quiz.get("all", {}).get("total"):
        topics = ", ".join(f"{t} {v:g}" for t, v in quiz["all"]["by_kind"].items())
        lines.append(f"- Quiz {quiz['all']['score']:g}/100 by topic: {topics}")
        for r in quiz.get("real", [])[:2]:
            lines.append(f"- A real answer graded {r['score']:g}/100: {r['comment']}")
    elif quiz.get("status"):
        lines.append(f"- Quiz: {quiz['status']}")
    if c["status"] == "stopped":
        lines.append(f"- Stopped early: {c['reason']}")
    lines.append("Undo any kept fix on the Learn page.")
    return "\n".join(lines)


def undo(vision: Vision, fid: str) -> dict:
    """Undo a kept text fix: the lesson or guide is removed at once."""
    store: NightStore = vision.nights
    fix = store.fix(fid)
    if not fix or fix["status"] != "kept":
        raise ValueError("only a kept fix can be undone")
    if fix["target"] == "lesson":
        vision.store.delete_memory(fix["ref"])
    elif fix["target"] == "guide":
        vision.guides.store.delete(fix["ref"])
    store.set_fix(fid, status="undone", undone_at=now_str())
    log_event("nightly_undo", fix=fid, target=fix["target"])
    return store.fix(fid)


# ---------- the practice chart ----------
KIND_COLORS = {"bug": "#60a5fa", "feature": "#34d399", "speed": "#fbbf24"}


GROUP_COLORS = {"coding": "#60a5fa", "security": "#34d399", "rules": "#fbbf24"}


def quiz_trend_svg(points: list[dict]) -> str:
    """Quiz grade per night (overall in red; coding, security and rules thin)."""
    return trend_svg(points, "Quiz grade (out of 100)", GROUP_COLORS)


def trend_svg(points: list[dict], title: str = "Coding practice score (out of 100)",
              colors: dict[str, str] = KIND_COLORS) -> str:  # fmt: skip
    """Practice score per night (overall in red, each kind thin), for the dark dashboard."""
    if not points:
        return ""
    w, h, left, right, top, bottom = 640, 240, 48, 24, 56, 40
    y = lambda v: top + (100 - v) / 100 * (h - top - bottom)  # noqa: E731
    step = (w - left - right) / max(len(points) - 1, 1)
    x = lambda i: left + i * step if len(points) > 1 else (left + w - right) / 2  # noqa: E731
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" '
        'font-family="Segoe UI, Helvetica, Arial, sans-serif" font-size="12" fill="#9ca3af">',
        f'<text x="20" y="26" font-size="15" font-weight="600" fill="#e5e7eb">{title}</text>',
    ]
    legend = [("all", "#ff4d4d"), *colors.items()]
    for i, (name, color) in enumerate(legend):
        parts.append(f'<rect x="{20 + i * 90}" y="36" width="10" height="10" fill="{color}"/>'
                     f'<text x="{34 + i * 90}" y="45">{name}</text>')  # fmt: skip
    for v in (0, 50, 100):
        parts.append(f'<line x1="{left}" x2="{w - right}" y1="{y(v):.0f}" y2="{y(v):.0f}" '
                     f'stroke="#33333d"/><text x="{left - 6}" y="{y(v) + 4:.0f}" '
                     f'text-anchor="end">{v}</text>')  # fmt: skip
    series = [(k, c, [p["by_kind"].get(k) for p in points]) for k, c in colors.items()]
    series.append(("all", "#ff4d4d", [p["score"] for p in points]))
    for name, color, values in series:
        pts = [(x(i), y(v)) for i, v in enumerate(values) if v is not None]
        width = 2.5 if name == "all" else 1.5
        if len(pts) > 1:
            parts.append(f'<polyline points="{" ".join(f"{a:.0f},{b:.0f}" for a, b in pts)}" '
                         f'fill="none" stroke="{color}" stroke-width="{width}"/>')  # fmt: skip
        for a, b in pts:
            parts.append(f'<circle cx="{a:.0f}" cy="{b:.0f}" r="{3.5 if name == "all" else 2.5}"'
                         f' fill="{color}"/>')  # fmt: skip
    for i, p in enumerate(points):
        parts.append(
            f'<text x="{x(i):.0f}" y="{y(p["score"]) - 9:.0f}" text-anchor="middle" '
            f'fill="#ffffff">{p["score"]:g}</text><text x="{x(i):.0f}" '
            f'y="{h - bottom + 18}" text-anchor="middle">{p["date"][5:]}</text>'
        )
    return "\n".join([*parts, "</svg>"]) + "\n"
