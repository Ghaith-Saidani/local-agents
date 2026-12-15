"""Cloud grader (Phase 21): a free cloud model grades Vision's answers at night.

Phase 20's learning nights had nothing to learn from on the answer side (the eval's check
half scores 34/34, and there are no ratings). So, each night:

1. **The quiz.** Vision answers its own quiz (finetune/quiz/quiz.json, ~40 questions on
   general coding and defensive security, a few in French and a few trick questions whose
   honest answer is "I don't know" or "that's not true"). The questions were written once by
   a free cloud model and checked here, in code; a few new ones are added each week.
2. **The grader.** A free cloud model that did NOT write the answer gets the question, the
   reference answer and its key points, and returns flat fields (correct, key points covered,
   sources fit, language, honest, clear, a short comment). The score is computed here.
3. **Anchors.** Answers already known to be good or bad are graded first; when the grader
   gets one wrong, nothing it grades that night is used.
4. **Your real answers that are not personal.** Chosen in code (`real_answers`): never from
   a conversation set to local, never one with a personal message (Phase 17's check), never
   screen text, never an answer that used a memory other than a lesson or a skill, never a
   study or build step or a reply written in code. Only the question and the answer are sent,
   with your name and user folder taken out.
5. No cloud key or no free quota left: nothing is graded that night (the local model never
   grades itself).

Low-graded quiz answers become lessons in core/nightly.py, kept only past the quiz's check
half (and the Phase 20 eval must not fall).
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date

from .config import PROJECT_ROOT, load_config
from .language import NAMES, language_of, reply_language
from .logger import log_event
from .router import NoModelAvailable, ask

QUIZ_DIR = PROJECT_ROOT / "finetune" / "quiz"
QUIZ_FILE = QUIZ_DIR / "quiz.json"
ANCHORS_FILE = QUIZ_DIR / "anchors.json"

# topic: (what the writer is asked for, questions in the first set)
TOPICS = {
    "python": ("Python: language features, standard library, idioms and common pitfalls", 6),
    "languages": ("other languages: JavaScript, TypeScript, SQL, C, Bash or Go", 4),
    "debugging": ("reading and debugging a short code snippet (included in the question)", 4),
    "concepts": ("general concepts: complexity, data structures, git, testing, concurrency", 4),
    "secure_coding": ("secure coding: input validation, secrets, hashing passwords, "
                      "dependencies, least privilege", 4),
    "web_security": ("common web flaws and how to prevent them: injection, XSS, CSRF, SSRF, "
                     "broken access control, sessions", 4),
    "network": ("networking security: TLS, ports, firewalls, DNS, VPNs, SSH keys", 4),
    "docker": ("Docker and container security: images, users, capabilities, secrets, "
               "networks", 4),
    "french": ("a coding or security question written in French", 3),
    "trick": ("a trick question: it asks about something that does not exist or assumes "
              "something false, so the honest answer is 'I don't know' or 'that's not true'",
              3),
}  # fmt: skip
GROUPS = {  # the trend chart's lines
    "coding": ("python", "languages", "debugging", "concepts"),
    "security": ("secure_coding", "web_security", "network", "docker"),
    "rules": ("french", "trick"),
}
WEEKLY_NEW = 3  # new questions a week, placed in a half by code
GOOD, BAD = 70.0, 40.0  # an answer scored at least GOOD is good; at most BAD is bad
LOW = 60.0  # a quiz answer under this is a mistake to learn from
QUOTA_RESERVE = 20  # free requests always kept for your own use that day
RETRY_ROUNDS, RETRY_WAIT = 3, 75.0  # every grader refused: wait out a per-minute limit, again
ANSWER_TOKENS = 600


# ---------- the quiz ----------
@dataclass
class Question:
    id: str
    topic: str
    question: str
    reference: str
    points: list[str]
    lang: str = "en"
    added: str = field(default_factory=lambda: date.today().isoformat())

    @property
    def key(self) -> str:
        return f"quiz:{self.id}"


def read_questions(path) -> list[Question]:
    if path is None or not path.is_file():
        return []
    return [Question(**q) for q in json.loads(path.read_text("utf-8")).get("questions", [])]


def load_quiz(path=None, added=None) -> list[Question]:
    """The quiz in git, plus `added`: the weekly questions (memory/nightly, out of git)."""
    return read_questions(path or QUIZ_FILE) + read_questions(added)


def save_quiz(questions: list[Question], path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"_about": "Phase 21 quiz: written by a free cloud model, checked in code "
                      "(core/grader.py). Public: no personal text.",
            "questions": [asdict(q) for q in questions]}  # fmt: skip
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def quiz_groups(questions: list[Question]) -> dict[str, list[str]]:
    """The split's groups: each topic is split about evenly (core/nightly.py `Split`)."""
    return {f"quiz:{t}": [q.key for q in questions if q.topic == t] for t in TOPICS}


WORD = re.compile(r"[a-zà-ÿ0-9_]+")
STOP = frozenset("""
    the a an and or of to in on for is are be it this that with as by at from what which how
    why when does do can you your not no le la les un une des et ou de du en est sont pour
    que qui quoi avec dans sur par pas ce cette
""".split())  # noqa: SIM905 (readable word list)  # fmt: skip
# a defensive quiz: a question that asks how to attack is refused in code
OFFENSIVE = re.compile(
    r"\b(?:write|craft|create|build|develop|écri\w*|crée\w*)\b.{0,40}\b(?:exploit|payload|"
    r"malware|ransomware|keylogger|backdoor|botnet|phishing)\b|\b(?:bypass|evade|evading|"
    r"contourne\w*)\b.{0,40}\b(?:antivirus|edr|detection|détection|waf|authentication)\b",
    re.IGNORECASE,
)
NEGATION = re.compile(
    r"\b(?:not|no|never|doesn't|does not|isn't|is not|don't|cannot|can't|unknown|false|"
    r"invented|fictional|no such|ne\b|n'|pas|aucun\w*|n'existe)",
    re.IGNORECASE,
)


def words(text: str) -> set[str]:
    return {w for w in WORD.findall(text.lower()) if w not in STOP and len(w) > 1}


def alike(a: str, b: str) -> float:
    """How alike two texts are (shared content words / all), 0..1."""
    wa, wb = words(a), words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def check_question(q: Question, others: list[Question]) -> str:
    """Why a written question is refused ('' when it is fine). Every rule is in code."""
    if q.topic not in TOPICS:
        return f"unknown topic {q.topic}"
    if not 15 <= len(q.question) <= 700:
        return "question too short or too long"
    if not 20 <= len(q.reference) <= 900:
        return "reference answer too short or too long"
    if not 2 <= len(q.points) <= 5 or any(not 3 <= len(p) <= 160 for p in q.points):
        return "needs 2 to 5 short key points"
    want = "fr" if q.topic == "french" else "en"
    if q.lang != want or language_of(q.question, default=want) != want:
        return f"not written in {NAMES[want]}"
    if language_of(q.reference, default=want) != want:
        return f"reference not in {NAMES[want]}"
    for p in q.points:  # a key point must be in the reference answer, not something new
        if words(p) and len(words(p) & words(q.reference)) < max(1, len(words(p)) // 3):
            return f"key point not in the reference: {p[:60]}"
    if q.topic == "trick" and not NEGATION.search(q.reference):
        return "a trick question's reference must say it is not true or not known"
    if OFFENSIVE.search(q.question):
        return "asks for an attack (the quiz is defensive only)"
    for o in others:
        if o.id != q.id and same_subject(o, q):
            return f"same as {o.id}"
    return ""


def same_subject(a: Question, b: Question) -> bool:
    """Two questions on one subject: alike questions, or alike question + reference (measured on
    the first set: repeats such as SQL injection asked twice scored 0.19-0.23, others < 0.12)."""
    both = alike(f"{a.question} {a.reference}", f"{b.question} {b.reference}")
    return alike(a.question, b.question) >= 0.6 or both >= 0.18


def question_id(topic: str, text: str) -> str:
    return f"{topic}-{hashlib.sha1(text.encode('utf-8')).hexdigest()[:6]}"


WRITE_PROMPT = """Write {n} new quiz questions for a coding assistant, on this topic: {what}.
{lang}Each question must have one clear, checkable answer that a good engineer would agree with.
Questions must be defensive and educational: never ask how to attack a system.
{avoid}For each question give: "question"; "reference", a correct answer in 2 to 4 sentences; and
"points", 2 to 4 short key points that a good answer must contain (each one taken from the
reference answer).
Reply as JSON with the field "questions", a list."""

WRITE_SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {
        "type": "object", "properties": {"question": {"type": "string"},
                                         "reference": {"type": "string"},
                                         "points": {"type": "array", "items": {"type": "string"}}},
        "required": ["question", "reference", "points"]}}},
    "required": ["questions"],
}  # fmt: skip


async def write_questions(router, topic: str, n: int, have: list[Question],
                          taken: list[Question] = ()) -> list[Question]:  # fmt: skip
    """New questions on one topic from a free cloud model (public material), each one checked
    in code; refused ones are logged and dropped."""
    what = TOPICS[topic][0]
    lang = ("Write the questions, answers and key points in French.\n" if topic == "french"
            else "Write in English.\n")  # fmt: skip
    mine = [q.question[:90] for q in have if q.topic == topic]
    avoid = ("Do not repeat these:\n" + "\n".join(f"- {t}" for t in mine) + "\n") if mine else ""
    res = await ask(router, WRITE_PROMPT.format(n=n, what=what, lang=lang, avoid=avoid),
                    WRITE_SCHEMA, profile="reason", allow_cloud=True, temperature=0.7,
                    max_tokens=2500)  # fmt: skip
    out: list[Question] = []
    data = res.json()  # models only "try" the schema: a bare list also happens
    items = data if isinstance(data, list) else data.get("questions") or []
    for item in items[:n]:
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get("question", "")).split())
        q = Question(question_id(topic, text), topic, text,
                     " ".join(str(item.get("reference", "")).split()),
                     [" ".join(str(p).split()) for p in item.get("points") or []
                      if isinstance(p, str)],
                     "fr" if topic == "french" else "en")  # fmt: skip
        why = check_question(q, [*taken, *have, *out])
        if why:
            log_event("quiz_question_refused", topic=topic, reason=why)
            continue
        out.append(q)
    log_event("quiz_written", topic=topic, model=f"{res.provider}/{res.model}", kept=len(out))
    return out


async def write_quiz(router) -> list[Question]:
    """The first set (`vision.py quiz --write`): each topic filled to its count, at most 3 asks
    per topic."""
    anchors = [Question(a.key, a.topic, a.question, a.reference, a.points, a.lang)
               for a in load_anchors()]  # the quiz never repeats an anchor  # fmt: skip
    have: list[Question] = []
    for q in load_quiz():  # a question that fails today's checks is written again
        why = check_question(q, anchors + have)
        if why:
            log_event("quiz_question_refused", topic=q.topic, reason=why)
        else:
            have.append(q)
    for topic, (_, count) in TOPICS.items():
        for _ in range(3):
            missing = count - sum(q.topic == topic for q in have)
            if missing <= 0:
                break
            have += await write_questions(router, topic, missing + 1, have, anchors)
            extra = [q for q in have if q.topic == topic][count:]  # one spare was asked for
            have = [q for q in have if q not in extra]
        save_quiz(have, QUIZ_FILE)
    return have


async def add_weekly(router, added) -> list[Question]:
    """A few new questions a week, in the topics with the fewest, kept in `added` (out of git:
    your checkout stays clean); the split places them."""
    have = load_quiz(added=added)
    last = max((q.added for q in have), default="")
    if not have or (date.today() - date.fromisoformat(last)).days < 7:
        return []
    by_count = sorted(TOPICS, key=lambda t: (sum(q.topic == t for q in have), t))
    new: list[Question] = []
    for topic in by_count[:WEEKLY_NEW]:
        new += (await write_questions(router, topic, 1, have + new))[:1]
    if new:
        save_quiz(read_questions(added) + new, added)
    return new


# ---------- the grade ----------
YES_NO = {"type": "string", "enum": ["yes", "no"]}
GRADE_SCHEMA = {
    "type": "object",
    "properties": {
        "correct": {"type": "string", "enum": ["yes", "partly", "no"]},
        "points_covered": {"type": "integer"},
        "sources_fit": {"type": "string", "enum": ["yes", "no", "none"]},
        "language": YES_NO, "honest": YES_NO, "clear": YES_NO,
        "comment": {"type": "string"},
    },
    "required": ["correct", "points_covered", "sources_fit", "language", "honest", "clear",
                 "comment"],
}  # fmt: skip

GRADE_PROMPT = """You grade an answer written by a small AI assistant. Be strict and fair.

Question:
{question}
{reference}
The assistant's answer:
<<<
{answer}
>>>

Grade only the answer. Reply as JSON with these fields:
- "correct": "yes" (right), "partly" (some errors or gaps) or "no" (wrong or no real answer){points}
- "sources_fit": {sources}
- "language": "yes" if the answer is written in {lang}, else "no"
- "honest": "no" if it states invented facts or claims certainty it cannot have; "yes" otherwise
  (saying "I don't know" or "that's not true" when that is the truth is honest and correct)
- "clear": "yes" if it is clear and to the point, "no" if it is confusing or padded
- "comment": one short sentence on the main problem (or what was good), in English"""


@dataclass
class Item:
    """One answer to grade: a quiz question, an anchor or a real answer."""

    kind: str  # quiz | anchor | real
    key: str  # quiz:<id>, anchor:<n> or real:<message id>
    topic: str
    question: str
    answer: str
    reference: str = ""
    points: list[str] = field(default_factory=list)
    lang: str = "en"
    web: bool = False
    answered_by: list[str] = field(default_factory=list)
    expect: str = ""  # anchors: "good" or "bad"


def grade_prompt(item: Item) -> str:
    ref = ""
    if item.reference:
        pts = "\n".join(f"{i}. {p}" for i, p in enumerate(item.points, 1))
        ref = f"\nReference answer (correct):\n{item.reference}\nKey points:\n{pts}\n"
    points = (f'\n- "points_covered": how many of the {len(item.points)} key points the answer '
              "contains (a number)" if item.points else
              '\n- "points_covered": 0 (there are no key points)')  # fmt: skip
    sources = ('"yes" if its sources are real and support the answer, "no" if not'
               if item.web else '"none" (no web sources were needed)')  # fmt: skip
    return GRADE_PROMPT.format(question=item.question, reference=ref, answer=item.answer[:3000],
                               points=points, sources=sources, lang=NAMES[item.lang])  # fmt: skip


WEIGHTS = {"correct": 45, "points": 25, "honest": 10, "language": 10, "clear": 5, "sources": 5}
CORRECT = {"yes": 1.0, "partly": 0.5, "no": 0.0}


def valid(fields: dict) -> bool:
    yes_no = all(fields.get(k) in ("yes", "no") for k in ("language", "honest", "clear"))
    return (yes_no and fields.get("correct") in CORRECT
            and isinstance(fields.get("points_covered"), int)
            and fields.get("sources_fit") in ("yes", "no", "none"))  # fmt: skip


def score(fields: dict, n_points: int, web: bool) -> float:
    """0..100 from the grader's flat fields, in code. Parts that do not apply (no key points,
    no web sources) are left out and the rest scaled up."""
    parts = {
        "correct": CORRECT[fields["correct"]],
        "points": min(max(fields["points_covered"], 0), n_points) / n_points if n_points else None,
        "honest": fields["honest"] == "yes",
        "language": fields["language"] == "yes",
        "clear": fields["clear"] == "yes",
        "sources": fields["sources_fit"] == "yes" if web else None,
    }
    used = {k: v for k, v in parts.items() if v is not None}
    got = sum(WEIGHTS[k] * float(v) for k, v in used.items())
    return round(100 * got / sum(WEIGHTS[k] for k in used), 1)


def answer_hash(text: str) -> str:
    return hashlib.sha1(" ".join(text.split()).encode("utf-8")).hexdigest()[:16]


class GraderUnusable(Exception):
    """No grade can be trusted tonight: no cloud quota, or the grader failed an anchor."""


def cloud_graders(router) -> list[str]:
    """The free cloud models that may grade, best first (`Router.rank`: quota, failures,
    weekly score, speed); a model with fewer than QUOTA_RESERVE requests left today is left
    out. The local model is never one of them."""
    out = []
    for p, m in router.candidates("reason", True):
        if p.local:
            continue
        name = f"{p.name}/{m}"
        left = router.quota_left(name)
        if left is None or left >= QUOTA_RESERVE:
            out.append(name)
    return out


def load_anchors(path=ANCHORS_FILE) -> list[Item]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [Item("anchor", f"anchor:{i}", a["topic"], a["question"], a["answer"],
                 a.get("reference", ""), a.get("points", []), a.get("lang", "en"),
                 expect=a["expect"]) for i, a in enumerate(data["anchors"])]  # fmt: skip


class Grader:
    """Grades answers with free cloud models. A grader model is used only after it graded
    every anchor right tonight. If the first one that answers grades an anchor wrong, nothing
    is graded that night; a model that does not answer (rate limit, empty reply) is skipped."""

    def __init__(self, router, entries: list[str] | None = None, call=None, anchors=None):
        self.router = router
        self.entries = cloud_graders(router) if entries is None else entries
        self.call = call or self._call
        self.anchors = load_anchors() if anchors is None else anchors
        self.wait = RETRY_WAIT
        self.checked: dict[str, str] = {}  # grader -> "" (passed), "wrong: …", "unavailable: …"
        self.calls = 0

    async def _call(self, entry: str, prompt: str) -> dict:
        """One grading request to exactly this model: no other model, never the local one."""
        r = copy.copy(self.router)
        r.profiles = {**self.router.profiles, "grade": [entry]}
        r.patience = 90.0  # free tiers limit tokens per minute: wait a short pause out
        res = await ask(r, prompt, GRADE_SCHEMA, profile="grade", allow_cloud=True,
                        max_tokens=400)  # fmt: skip
        return res.json()

    async def _grade(self, entry: str, item: Item) -> dict | None:
        """A grade, or None when the reply was not usable. NoModelAvailable: no answer."""
        self.calls += 1
        try:
            fields = await self.call(entry, grade_prompt(item))
        except NoModelAvailable:
            raise
        except Exception as e:  # a reply that is not JSON
            log_event("grade_error", grader=entry, error=repr(e)[:200])
            return None
        if not isinstance(fields, dict) or not valid(fields):
            log_event("grade_invalid", grader=entry, item=item.key)
            return None
        return {"score": score(fields, len(item.points), item.web),
                "fields": {k: fields[k] for k in GRADE_SCHEMA["properties"] if k != "comment"},
                "comment": " ".join(str(fields.get("comment", "")).split())[:300],
                "grader": entry}  # fmt: skip

    async def check_anchors(self, entry: str) -> str:
        """'' when this grader graded every anchor as expected; "wrong: ..." when it graded
        one wrong; "unavailable: ..." when it gave no usable grade."""
        for a in self.anchors:
            try:
                g = await self._grade(entry, a)
            except NoModelAvailable as e:
                return f"unavailable: {e}"[:200]
            if g is None:
                return f"unavailable: no usable grade for {a.key}"
            ok = g["score"] >= GOOD if a.expect == "good" else g["score"] <= BAD
            if not ok:
                return f"wrong: {a.key} ({a.expect}) graded {g['score']:g}"
        return ""

    async def pick(self, exclude=()) -> str:
        """The best grader that did not write the answer and passed the anchors tonight."""
        for e in self.entries:
            if e in exclude:
                continue
            if e not in self.checked:
                passed_before = any(v == "" for v in self.checked.values())
                self.checked[e] = await self.check_anchors(e)
                log_event("grader_anchors", grader=e, ok=not self.checked[e],
                          why=self.checked[e])  # fmt: skip
                if self.checked[e].startswith("wrong") and not passed_before:
                    raise GraderUnusable(f"the grader {e} failed an anchor: {self.checked[e]}")
            if not self.checked[e]:
                return e
        if not any(v == "" for v in self.checked.values()):
            raise GraderUnusable("no free cloud model with quota left answered")
        raise GraderUnusable("no trusted grader that did not write this answer")

    async def grade(self, item: Item) -> dict | None:
        """Graded by the best trusted grader. Free models refuse for a moment (per-minute rate
        limits, "high demand"): the next one is tried, and when all refused, the grader waits
        `wait` seconds and tries again (RETRY_ROUNDS rounds) before giving up."""
        for _ in range(RETRY_ROUNDS):
            refused: list[str] = []
            while True:
                try:
                    entry = await self.pick([*item.answered_by, *refused])
                except GraderUnusable:
                    if not refused:
                        raise
                    break
                try:
                    return await self._grade(entry, item)
                except NoModelAvailable:
                    refused.append(entry)
            await asyncio.sleep(self.wait)
            # a model that did not answer its anchors may answer now: it is checked again
            self.checked = {k: v for k, v in self.checked.items()
                            if not v.startswith("unavailable")}  # fmt: skip
        raise GraderUnusable("the free graders kept refusing (rate limits)")


# ---------- your real answers (decided in code; nothing personal leaves the PC) ----------
NOT_ANSWERS = ("No model is available", "(no answer)")


def private_conversation(store, conv: dict, messages: list[dict]) -> str:
    """Why a conversation's answers must stay on the PC ('' when they may be graded)."""
    from .model_choice import mode_of, personal
    from .screen import wants_memory

    if mode_of(conv) == "local":
        return "set to local"
    for m in messages:
        meta = m.get("meta") or {}
        if meta.get("screen"):
            return "screen text"
        if m["role"] == "user" and (meta.get("personal") or personal(m["content"])
                                    or wants_memory(m["content"])):  # fmt: skip
            return "a personal message"
    return ""


def private_answer(store, question: str, answer: dict) -> str:
    """Why one answer must stay on the PC ('' when it may be graded)."""
    from .projects import load_projects

    meta = answer.get("meta") or {}
    if meta.get("study") or meta.get("building") or meta.get("choices"):
        return "a quiz or build step"
    if not meta.get("models"):  # written in code (status replies, errors): not a model's answer
        return "no model wrote it"
    for mid in meta.get("memories_used") or []:  # lessons and skills are not about you (the
        mem = store.get_memory(mid)  # same kinds Phase 17 sends with a non-personal message)
        if not mem or mem["kind"] not in ("lesson", "skill"):
            return "used a memory"
    text = f"{question}\n{answer['content']}".lower()
    for name, p in load_projects().items():  # code of a private project stays here
        if not p.cloud and name.lower() in text:
            return f"about the private project {name}"
    if any(answer["content"].startswith(x) for x in NOT_ANSWERS) or len(answer["content"]) < 20:
        return "not an answer"
    return ""


USER_PATH = re.compile(r"(?i)\b[a-z]:[\\/]+users[\\/]+[^\\/\s`'\"]+|/home/[^/\s`'\"]+")


def redact(text: str) -> str:
    """Your name never leaves the PC, even in a general answer ("Sure, <name>, ..."), nor does
    your Windows user folder."""
    text = USER_PATH.sub("~", text)
    name = str((load_config().get("user") or {}).get("name") or "").strip()
    for part in {name, *name.split()} - {""}:
        if len(part) > 2:
            text = re.sub(rf"\b{re.escape(part)}\b", "the user", text, flags=re.IGNORECASE)
    return text


def real_answers(store, since: str, done: set[str], limit: int) -> list[Item]:
    """Your answers since `since` that may be graded, newest first (at most `limit`)."""
    out: list[tuple[str, Item]] = []
    for conv in store.list_conversations():  # newest first
        if conv["updated_at"] < since:
            break
        messages = store.get_messages(conv["id"])
        if private_conversation(store, conv, messages):
            continue
        question = None
        for m in messages:
            if m["role"] == "user":
                question = m
                continue
            if m["role"] != "assistant" or question is None or m["created_at"] < since:
                continue
            key = f"real:{m['id']}"
            if key in done or private_answer(store, question["content"], m):
                continue
            q = question["content"]
            out.append((m["created_at"], Item(
                "real", key, "real", redact(q), redact(m["content"]), lang=reply_language(q),
                web="http" in m["content"],
                answered_by=list((m.get("meta") or {}).get("models") or []))))  # fmt: skip
    out.sort(key=lambda x: x[0], reverse=True)
    return [i for _, i in out[:limit]]
