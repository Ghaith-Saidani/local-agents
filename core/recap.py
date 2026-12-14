"""The weekly recap (Phase 9): did Vision get better or worse this week, and what to do.

    Sunday 19:00  the eval set (core/evals.py) runs on the default model; its score is saved
                  with the date, so scores make a trend. Postponed while the GPU is busy or
                  a voice conversation is going on.
    Sunday 20:00  the recap is built in code from what is already stored (conversations,
                  ratings, lessons, skills, approvals, model usage, eval scores). The small
                  model writes only the opening paragraph.

Sections: activity · learning · quality · reliability (Phase 8's data: backups, health,
restarts; "not available" without it). Up to 3 suggestions, each a button in the dashboard;
nothing happens without a click and a suggestion is never shown twice.
Delivered as a Library item (kind "recap") and a short push. `python vision.py recap`.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from collections import Counter
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import numpy as np

from .config import PROJECT_ROOT, load_config
from .db import TIME_FMT, SQLiteStore, new_id, now_str
from .language import NAMES, language_of
from .logger import log_event
from .research import ResearchResult
from .scheduler import next_run

if TYPE_CHECKING:
    from .orchestrator import Vision

EVAL_JOB = ("eval", "Weekly eval", {"kind": "weekly", "weekday": 6, "time": "19:00"})
RECAP_JOB = ("recap", "Weekly recap", {"kind": "weekly", "weekday": 6, "time": "20:00"})
POSTPONE = timedelta(minutes=15)  # a busy GPU or a voice conversation: try again later
GIVE_UP = timedelta(hours=6)  # still busy this long after the planned time: skip this week
GPU_BUSY_PERCENT = 40
VOICE_BUSY = ("recording", "thinking", "speaking")

MAX_SUGGESTIONS = 3
REPEAT_COUNT = 4  # a request this many times in 30 days... (strict on purpose: no noise)
REPEAT_DISTANCE = 0.15  # ...this close in meaning (rewording is ~0.15)
LESSON_IDLE_DAYS = 30
EVAL_DROP = 2  # checks lost since the last run, after an update

SCHEMA = """
CREATE TABLE IF NOT EXISTS eval_runs (
    id TEXT PRIMARY KEY, model TEXT NOT NULL, score INTEGER NOT NULL, total INTEGER NOT NULL,
    by_kind TEXT NOT NULL, failed TEXT NOT NULL, commit_sha TEXT, avg_seconds REAL,
    created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recaps (
    id TEXT PRIMARY KEY, data TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recap_suggestions (
    key TEXT PRIMARY KEY, kind TEXT NOT NULL, text TEXT NOT NULL, data TEXT NOT NULL,
    recap_id TEXT, status TEXT NOT NULL DEFAULT 'new', created_at TEXT NOT NULL,
    decided_at TEXT);
"""


def current_commit() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_ROOT,
                           capture_output=True, text=True, timeout=10)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


class RecapStore(SQLiteStore):
    """Eval scores over time, the recaps' data (chart, suggestions) and suggestion choices."""

    SCHEMA = SCHEMA

    # ---------- eval trend ----------
    def save_eval(self, report: dict, commit: str | None = None) -> dict:
        failed = [f"{kind}: {r['input']}" for kind, rs in report["results"].items()
                  for r in rs if not r["ok"]]  # fmt: skip
        run = {
            "id": new_id(),
            "model": report["model"],
            "score": report["score"],
            "total": report["total"],
            "by_kind": report["by_kind"],
            "failed": failed,
            "commit_sha": current_commit() if commit is None else commit,
            "avg_seconds": report.get("avg_seconds"),
            "created_at": now_str(),
        }
        self._write((
            "INSERT INTO eval_runs VALUES (?,?,?,?,?,?,?,?,?)",
            (run["id"], run["model"], run["score"], run["total"], json.dumps(run["by_kind"]),
             json.dumps(failed, ensure_ascii=False), run["commit_sha"], run["avg_seconds"],
             run["created_at"]),
        ))  # fmt: skip
        return run

    def evals(self, model: str | None = None, limit: int = 12) -> list[dict]:
        """The last runs, oldest first."""
        where, params = ("WHERE model=? ", (model,)) if model else ("", ())
        rows = self._all(
            f"SELECT * FROM eval_runs {where}ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (*params, limit),
        )
        for r in rows:
            r["by_kind"] = json.loads(r["by_kind"])
            r["failed"] = json.loads(r["failed"])
        return rows[::-1]

    # ---------- recaps ----------
    def save_recap(self, rid: str, data: dict) -> None:
        self._write(("INSERT OR REPLACE INTO recaps VALUES (?,?,?)",
                     (rid, json.dumps(data, ensure_ascii=False), now_str())))  # fmt: skip

    def get_recap(self, rid: str) -> dict | None:
        row = self._one("SELECT data FROM recaps WHERE id=?", (rid,))
        if not row:
            return None
        data = json.loads(row["data"])
        status = self.statuses([s["key"] for s in data.get("suggestions", [])])
        for s in data.get("suggestions", []):
            s["status"] = status.get(s["key"], "new")
        return data

    # ---------- suggestions ----------
    def seen_keys(self) -> set[str]:
        return {r["key"] for r in self._all("SELECT key FROM recap_suggestions")}

    def add_suggestions(self, items: list[dict], recap_id: str) -> None:
        self._write(*[
            ("INSERT OR IGNORE INTO recap_suggestions (key, kind, text, data, recap_id, "
             "created_at) VALUES (?,?,?,?,?,?)",
             (s["key"], s["kind"], s["text"], json.dumps(s["data"], ensure_ascii=False),
              recap_id, now_str()))
            for s in items
        ])  # fmt: skip

    def suggestion(self, key: str) -> dict | None:
        row = self._one("SELECT * FROM recap_suggestions WHERE key=?", (key,))
        if row:
            row["data"] = json.loads(row["data"])
        return row

    def statuses(self, keys: list[str]) -> dict[str, str]:
        if not keys:
            return {}
        marks = ",".join("?" * len(keys))
        rows = self._all(
            f"SELECT key, status FROM recap_suggestions WHERE key IN ({marks})", tuple(keys)
        )
        return {r["key"]: r["status"] for r in rows}

    def decide(self, key: str, status: str) -> None:
        self._write(("UPDATE recap_suggestions SET status=?, decided_at=? WHERE key=?",
                     (status, now_str(), key)))  # fmt: skip


# ---------- texts (English / French: the language mostly used that week) ----------
T = {
    "en": {
        "title": "Recap · week of {date}",
        "activity": "Activity", "learning": "Learning", "quality": "Quality",
        "reliability": "Reliability", "suggestions": "Suggestions",
        "chats": "{chats} conversations, {messages} messages from you",
        "research": "Research: {quick} quick answers, {deep} reports, {digest} news digests",
        "code": "Code tasks: {n}",
        "approvals": "Approvals: {approved} approved, {denied} denied, {other} expired",
        "models": "Model calls: {local} on this PC, {cloud} in the cloud ({pct}% local)",
        "lessons": "New lessons: {n}", "skills": "New skills: {n}",
        "memories": "New memories: {n}",
        "study": "Study: {reviews} cards reviewed ({yes} right, {almost} almost, {no} missed)",
        "eval": "Eval: {score}/{total} on {date}{delta}",
        "no_eval": "Eval: no run yet (it runs on Sundays at 19:00)",
        "old_eval": "Eval: no run this week (last: {score}/{total} on {date})",
        "ratings": "Your ratings: {up} 👍 · {down} 👎",
        "worst": "Answers you rated down:",
        "correction": "your correction",
        "no_reliability": "Not available (Phase 8 data could not be read).",
        "starts": "Starts: {n} ({crashes} after a crash, server stopped {deaths} times)",
        "health_ok": "Health checks: {runs} runs, all passed",
        "health_bad": "Health checks: {runs} runs; failed: {checks}",
        "backup": "Last backup: {date} ({mb} MB); {n} made this week",
        "no_backup": "No backup yet",
        "backup_errors": "Backup errors this week: {n}",
        "none": "Nothing to suggest this week.",
        "push": "Recap: {score}, {n} suggestion{s}",
        "skill": "You asked {n} times for something like “{text}”. Make it a skill?",
        "lesson": "This lesson was not used for {days}+ days: “{text}”. Keep it?",
        "drop": "Eval went from {old} to {new} after an update ({a} → {b}).",
    },
    "fr": {
        "title": "Bilan · semaine du {date}",
        "activity": "Activité", "learning": "Apprentissage", "quality": "Qualité",
        "reliability": "Fiabilité", "suggestions": "Suggestions",
        "chats": "{chats} conversations, {messages} messages de ta part",
        "research": "Recherches : {quick} réponses rapides, {deep} rapports, {digest} veilles",
        "code": "Tâches de code : {n}",
        "approvals": "Approbations : {approved} acceptées, {denied} refusées, {other} expirées",
        "models": "Appels de modèle : {local} sur ce PC, {cloud} dans le cloud ({pct} % local)",
        "lessons": "Nouvelles leçons : {n}", "skills": "Nouveaux outils : {n}",
        "memories": "Nouveaux souvenirs : {n}",
        "study": "Révisions : {reviews} cartes revues ({yes} justes, {almost} presque, "
        "{no} ratées)",
        "eval": "Évaluation : {score}/{total} le {date}{delta}",
        "no_eval": "Évaluation : pas encore lancée (le dimanche à 19 h)",
        "old_eval": "Évaluation : pas cette semaine (dernière : {score}/{total} le {date})",
        "ratings": "Tes notes : {up} 👍 · {down} 👎",
        "worst": "Réponses que tu as mal notées :",
        "correction": "ta correction",
        "no_reliability": "Indisponible (données de la phase 8 illisibles).",
        "starts": "Démarrages : {n} ({crashes} après un plantage, serveur arrêté {deaths} fois)",
        "health_ok": "Contrôles de santé : {runs}, tous réussis",
        "health_bad": "Contrôles de santé : {runs} ; en échec : {checks}",
        "backup": "Dernière sauvegarde : {date} ({mb} Mo) ; {n} cette semaine",
        "no_backup": "Aucune sauvegarde pour l'instant",
        "backup_errors": "Erreurs de sauvegarde cette semaine : {n}",
        "none": "Rien à suggérer cette semaine.",
        "push": "Bilan : {score}, {n} suggestion{s}",
        "skill": "Tu as demandé {n} fois quelque chose comme « {text} ». En faire un outil ?",
        "lesson": "Leçon inutilisée depuis {days} jours ou plus : « {text} ». La garder ?",
        "drop": "L'évaluation est passée de {old} à {new} après une mise à jour ({a} → {b}).",
    },
}  # fmt: skip


def week_language(messages: list[str]) -> str:
    """The language of most of the user's messages that week (English if none)."""
    votes = Counter(language_of(m) for m in messages if len(m) >= 8)
    lang = votes.most_common(1)[0][0] if votes else "en"
    return lang if lang in T else "en"


def _short(text: str, n: int = 90) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


# ---------- suggestions (rules in code) ----------
def repeated_requests(rows: list[dict], count: int = REPEAT_COUNT,
                      distance: float = REPEAT_DISTANCE) -> list[list[dict]]:  # fmt: skip
    """Groups of near-identical requests (oldest first); each group is compared with its
    first request, so a group never drifts from what was really asked."""
    groups: list[list[dict]] = []
    for r in rows:
        for g in groups:
            if 1.0 - float(np.dot(g[0]["vector"], r["vector"])) <= distance:
                g.append(r)
                break
        else:
            groups.append([r])
    return sorted((g for g in groups if len(g) >= count), key=len, reverse=True)


def idle_lessons(lessons: list[dict], last_used: dict[str, str], now: datetime,
                 days: int = LESSON_IDLE_DAYS) -> list[dict]:  # fmt: skip
    """Lessons neither added nor used in the last `days` days (pinned ones are kept)."""
    cutoff = (now - timedelta(days=days)).strftime(TIME_FMT)
    last = lambda m: max(m["created_at"], last_used.get(m["id"], ""))  # noqa: E731
    idle = [m for m in lessons if not m["pinned"] and last(m) < cutoff]
    return sorted(idle, key=last)


def eval_drop(runs: list[dict], drop: int = EVAL_DROP) -> dict | None:
    """The last run failed `drop` or more checks more than the one before, after the code
    changed (failures, not scores: the eval set can grow)."""
    if len(runs) < 2:
        return None
    old, new = runs[-2], runs[-1]
    lost = (new["total"] - new["score"]) - (old["total"] - old["score"])
    if lost < drop or old["commit_sha"] == new["commit_sha"]:
        return None
    return {"old": old, "new": new, "failed": [f for f in new["failed"] if f not in old["failed"]]}


def make_suggestions(t: dict, *, runs: list[dict], groups: list[list[dict]],
                     lessons: list[dict], seen: set[str], covered=lambda text: False,
                     limit: int = MAX_SUGGESTIONS) -> list[dict]:  # fmt: skip
    """Up to `limit` suggestions, most important first; never one shown before."""
    out = []
    drop = eval_drop(runs)
    if drop:
        old, new = drop["old"], drop["new"]
        out.append({
            "key": f"eval:{new['id']}", "kind": "eval",
            "text": t["drop"].format(old=f"{old['score']}/{old['total']}",
                                     new=f"{new['score']}/{new['total']}",
                                     a=old["commit_sha"] or "?", b=new["commit_sha"] or "?"),
            "data": {"failed": drop["failed"]},
        })  # fmt: skip
    for g in groups:
        text = g[-1]["text"]
        if not covered(text):
            out.append({"key": f"skill:{g[0]['id']}", "kind": "skill",
                        "text": t["skill"].format(n=len(g), text=_short(text, 80)),
                        "data": {"request": text}})  # fmt: skip
    for m in lessons:
        out.append({"key": f"lesson:{m['id']}", "kind": "lesson",
                    "text": t["lesson"].format(days=LESSON_IDLE_DAYS, text=_short(m["content"])),
                    "data": {"memory_id": m["id"]}})  # fmt: skip
    return [s for s in out if s["key"] not in seen][:limit]


# ---------- the trend chart ----------
def trend_svg(runs: list[dict]) -> str:
    """Eval score (% of checks passed) per run, as a line; '' without any run.
    Drawn for the dashboard's dark panels (transparent background, light text)."""
    if not runs:
        return ""
    w, h, left, right, top, bottom = 640, 240, 48, 24, 48, 40
    pct = [100 * r["score"] / max(r["total"], 1) for r in runs]
    low = max(0, int(min(pct) // 10) * 10 - 10)  # zoomed in: a 2-check change shows
    y = lambda p: top + (100 - p) / (100 - low) * (h - top - bottom)  # noqa: E731
    step = (w - left - right) / max(len(runs) - 1, 1)
    x = lambda i: left + i * step if len(runs) > 1 else (left + w - right) / 2  # noqa: E731
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" '
        'font-family="Segoe UI, Helvetica, Arial, sans-serif" font-size="12" fill="#9ca3af">',
        '<text x="20" y="28" font-size="15" font-weight="600" fill="#e5e7eb">'
        f"Eval score ({runs[-1]['total']} checks)</text>",
    ]
    for p in sorted({low, (low + 100) // 2, 100}):
        parts.append(f'<line x1="{left}" x2="{w - right}" y1="{y(p):.0f}" y2="{y(p):.0f}" '
                     f'stroke="#33333d"/><text x="{left - 6}" y="{y(p) + 4:.0f}" '
                     f'text-anchor="end">{p}%</text>')  # fmt: skip
    points = " ".join(f"{x(i):.0f},{y(p):.0f}" for i, p in enumerate(pct))
    if len(runs) > 1:
        parts.append(f'<polyline points="{points}" fill="none" stroke="#ff4d4d" '
                     'stroke-width="2.5" stroke-linejoin="round"/>')  # fmt: skip
    for i, (r, p) in enumerate(zip(runs, pct, strict=True)):
        last = i == len(runs) - 1
        bold = ' font-weight="600" fill="#ffffff"' if last else ""
        parts.append(f'<circle cx="{x(i):.0f}" cy="{y(p):.0f}" r="{5 if last else 3.5}" '
                     f'fill="#ff4d4d"/><text x="{x(i):.0f}" y="{y(p) - 10:.0f}" '
                     f'text-anchor="middle"{bold}>{r["score"]}</text>'
                     f'<text x="{x(i):.0f}" y="{h - bottom + 18}" text-anchor="middle">'
                     f'{r["created_at"][5:10]}</text>')  # fmt: skip
    return "\n".join([*parts, "</svg>"]) + "\n"


# ---------- reliability (Phase 8) ----------
def reliability_facts(base_dir=None) -> dict | None:
    """Phase 8's week (restarts, health failures, backups): ReliabilityStore.summary(7).
    None when it cannot be read."""
    from contextlib import closing

    from .reliability import ReliabilityStore

    try:
        with closing(ReliabilityStore(base_dir)) as rs:
            return rs.summary(days=7)
    except Exception as e:  # the recap never fails because of this section
        log_event("recap_reliability_error", error=repr(e))
        return None


def reliability_lines(facts: dict | None, t: dict) -> list[str]:
    if facts is None:
        return [t["no_reliability"]]
    lines = [t["starts"].format(n=facts.get("starts", 0),
                                crashes=facts.get("restarts_after_crash", 0),
                                deaths=facts.get("server_deaths", 0))]  # fmt: skip
    fails = facts.get("health_failures") or []
    if fails:
        lines.append(t["health_bad"].format(runs=facts.get("health_runs", 0), checks=", ".join(
            f"{f['name']} ({f['count']}x)" for f in fails[:4])))  # fmt: skip
    else:
        lines.append(t["health_ok"].format(runs=facts.get("health_runs", 0)))
    last = facts.get("last_backup")
    lines.append(t["backup"].format(date=last["date"], mb=last.get("size_mb", "?"),
                                    n=facts.get("backups_made", 0))
                 if last else t["no_backup"])  # fmt: skip
    if facts.get("backup_errors"):
        lines.append(t["backup_errors"].format(n=len(facts["backup_errors"])))
    return lines


# ---------- the recap ----------
INTRO_PROMPT = """You are Vision, a personal AI assistant. Write the opening of your weekly \
report to the person who uses you. Use only the facts below, which cover the last 7 days \
("you" in them is that person): add no number, event or advice that is not in them. Write \
2 or 3 plain, friendly sentences in {language}, saying "I" for yourself and "you" for the \
person. No title, no list.

Facts:
{facts}"""


async def write_intro(router, facts: list[str], lang: str) -> str:
    """The only part written by the model; '' if it fails (the recap is complete without)."""
    try:
        res = await router.chat(
            [{"role": "user", "content": INTRO_PROMPT.format(
                language=NAMES[lang], facts="\n".join(f"- {f}" for f in facts))}],
            profile="fast", temperature=0.3, max_tokens=180,
        )  # fmt: skip
    except Exception as e:
        log_event("recap_intro_error", error=repr(e))
        return ""
    text = (res.content or "").strip()
    return "" if text.startswith(("#", "-", "*")) else text


def _eval_line(t: dict, runs: list[dict], since: str) -> tuple[str, str]:
    """(section line, short score for the push)."""
    if not runs:
        return t["no_eval"], "no eval yet"
    last = runs[-1]
    score = f"{last['score']}/{last['total']}"
    if last["created_at"] < since:
        return t["old_eval"].format(score=last["score"], total=last["total"],
                                    date=last["created_at"][:10]), f"{score} (old)"  # fmt: skip
    delta = ""
    if len(runs) > 1 and runs[-2]["total"] == last["total"]:  # a grown set isn't a change
        d = last["score"] - runs[-2]["score"]
        delta = f" ({d:+d})"
    return (t["eval"].format(score=last["score"], total=last["total"],
                             date=last["created_at"][:10], delta=delta), score + delta)  # fmt: skip


async def build_recap(vision: Vision, now: datetime | None = None,
                      intro: bool = True) -> tuple[ResearchResult, dict]:  # fmt: skip
    """The recap of the 7 days before `now`: (Library item, data for the dashboard)."""
    start = time.perf_counter()
    now = now or datetime.now()
    since = (now - timedelta(days=7)).strftime(TIME_FMT)
    store, recaps = vision.store, vision.recaps
    model = load_config()["models"]["default"]

    counts = await asyncio.to_thread(store.week_counts, since)
    lang = week_language(await asyncio.to_thread(store.user_messages, since))
    t = T[lang]
    research = Counter(r["kind"] for r in vision.library.recent(None, 2000)
                       if r["created_at"] >= since)  # fmt: skip
    code_tasks = [c for c in vision.coder.tasks.recent(500) if c["created_at"] >= since]
    new_skills = [s for s in vision.skills.store.list("approved") if s["created_at"] >= since]
    runs = recaps.evals(model)
    worst = store.worst_rated(since)
    facts = await asyncio.to_thread(reliability_facts, store.base_dir)

    approvals = counts["approvals"]
    local, cloud = counts["local_calls"], counts["cloud_calls"]
    eval_line, eval_short = _eval_line(t, runs, since)
    activity = [
        t["chats"].format(**counts),
        t["research"].format(quick=research["quick"], deep=research["deep"],
                             digest=research["digest"]),
        t["code"].format(n=len(code_tasks)),
        t["approvals"].format(approved=approvals.get("approved", 0),
                              denied=approvals.get("denied", 0),
                              other=sum(approvals.values()) - approvals.get("approved", 0)
                              - approvals.get("denied", 0)),
        t["models"].format(local=local, cloud=cloud,
                           pct=round(100 * local / (local + cloud)) if local + cloud else 100),
    ]  # fmt: skip
    learning = [
        t["lessons"].format(n=counts["memories"].get("lesson", 0)),
        t["skills"].format(n=len(new_skills)),
        t["memories"].format(n=sum(v for k, v in counts["memories"].items()
                                   if k in ("profile", "episode"))),
    ]  # fmt: skip
    study = await asyncio.to_thread(vision.study.review_stats, since)  # Phase 12
    if study["reviews"]:
        learning.append(t["study"].format(**study))
    quality = [eval_line, t["ratings"].format(up=counts["thumbs_up"], down=counts["thumbs_down"])]

    # suggestions: rules in code; requests over 30 days, compared by meaning
    month = (now - timedelta(days=30)).strftime(TIME_FMT)
    groups = repeated_requests(vision.skills.store.requests_since(month))

    def covered(text: str) -> bool:  # an approved skill already does it
        try:
            return vision.skills.best_match(text) is not None
        except Exception:
            return False

    suggestions = await asyncio.to_thread(
        lambda: make_suggestions(
            t,
            runs=runs,
            groups=groups,
            covered=covered,
            seen=recaps.seen_keys(),
            lessons=idle_lessons(store.list_memories("lesson"), store.memory_last_used(), now),
        )
    )

    body = [f"## {t['activity']}", *[f"- {x}" for x in activity],
            f"\n## {t['learning']}", *[f"- {x}" for x in learning],
            f"\n## {t['quality']}", *[f"- {x}" for x in quality]]  # fmt: skip
    if worst:
        body.append(f"\n{t['worst']}")
        for w in worst:
            line = f"- “{_short(w['question'] or '?', 80)}” → {_short(w['answer'], 100)}"
            if w["correction"]:
                line += f" ({t['correction']}: {_short(w['correction'], 100)})"
            body.append(line)
    body += [f"\n## {t['reliability']}", *[f"- {x}" for x in reliability_lines(facts, t)],
             f"\n## {t['suggestions']}",
             *([f"- {s['text']}" for s in suggestions] or [f"- {t['none']}"])]  # fmt: skip

    opening = ""
    if intro:
        opening = await write_intro(vision.router, [*activity, *learning, *quality], lang)
    answer = (opening + "\n\n" if opening else "") + "\n".join(body)
    n = len(suggestions)
    data = {
        "since": since[:10], "until": now.strftime("%Y-%m-%d"), "language": lang,
        "counts": counts, "eval": runs[-1] if runs else None, "trend": runs,
        "chart": trend_svg(runs), "reliability": facts, "suggestions": suggestions,
        "push": t["push"].format(score=eval_short, n=n, s="" if n == 1 else "s"),
    }  # fmt: skip
    result = ResearchResult(
        kind="recap",
        question="Weekly recap",
        title=t["title"].format(date=since[:10]),
        answer=answer,
        seconds=round(time.perf_counter() - start, 1),
    )
    return result, data


async def publish_recap(vision: Vision, now: datetime | None = None) -> tuple[str, dict]:
    """Build, save in the Library, keep the suggestions, notify (pushed to the phone)."""
    result, data = await build_recap(vision, now)
    rid = await asyncio.to_thread(vision.library.save, result)
    vision.recaps.save_recap(rid, data)
    vision.recaps.add_suggestions(data["suggestions"], rid)
    vision.scheduler.notify(result.title, data["push"], link=f"library:{rid}")
    log_event("recap", id=rid, suggestions=len(data["suggestions"]), push=data["push"])
    return rid, data


def latest_recap_text(vision: Vision) -> str:
    items = vision.library.recent("recap", 1)
    if not items:
        return "No weekly recap yet: the first one is built on Sunday at 20:00."
    item = vision.library.get(items[0]["id"])
    return f"{item['title']}\n\n{item['answer']}"


# ---------- the eval run ----------
def run_eval(vision: Vision, model: str | None = None) -> dict:
    """Run the eval set the way Vision uses the model, save the score (blocking: minutes)."""
    from .evals import Evaluator
    from .orchestrator import BRAIN_REGISTRY_TOOLS
    from .tools import get_tools

    model = model or load_config()["models"]["default"]
    tools = [t.schema() for t in get_tools(BRAIN_REGISTRY_TOOLS) + vision.brain_tools()]
    # lessons are added as in Vision's answers (Phase 20: a lesson kept at night must count)
    lessons = lambda text: vision._memory_block(text, include_personal=False)[0]  # noqa: E731
    report = Evaluator(tools, notes=lessons).run(model)
    run = vision.recaps.save_eval(report)
    log_event("eval_run", model=model, score=run["score"], total=run["total"])
    return run


def score_cloud(vision: Vision) -> list[dict]:
    """Score each cloud model with a key (Phase 17; ~40 requests per model, free quotas)."""
    from .evals import score_cloud_models
    from .orchestrator import BRAIN_REGISTRY_TOOLS
    from .tools import get_tools

    if not vision.router.cloud_available():
        return []
    tools = [t.schema() for t in get_tools(BRAIN_REGISTRY_TOOLS) + vision.brain_tools()]
    return score_cloud_models(vision, tools)


# ---------- the Sunday jobs ----------
def busy_reason(vision: Vision) -> str:
    """Why the eval should wait ('' when it can run now)."""
    from .operator import gpu_status

    state = getattr(vision, "voice_state", lambda: "off")()
    if state in VOICE_BUSY:
        return "a voice conversation is going on"
    gpu = gpu_status()
    if gpu and gpu["load_percent"] >= GPU_BUSY_PERCENT:
        return f"the GPU is busy ({gpu['load_percent']}%)"
    return ""


def eval_waiting(vision: Vision, now: datetime) -> str:
    """The recap waits for an eval that is due (or postponed) so it shows this week's score."""
    stamp = now.strftime(TIME_FMT)
    for j in vision.scheduler.list_jobs():
        if j["kind"] == "eval" and j["enabled"] and j["next_run"] and j["next_run"] <= stamp:
            return "the eval has not run yet"
    return ""


async def run_weekly_job(vision: Vision, job: dict, now: datetime | None = None) -> bool:
    """Run the eval or recap job. False: postponed (its next run was moved, not finished)."""
    now = now or datetime.now()
    if job["kind"] == "eval":
        reason = await asyncio.to_thread(busy_reason, vision)
    else:
        reason = eval_waiting(vision, now)
    if reason:
        planned = next_run(job["schedule"], now) - timedelta(days=7)
        if now - planned < GIVE_UP:
            vision.scheduler.postpone(job["id"], now + POSTPONE)
            log_event("weekly_postponed", job_kind=job["kind"], reason=reason)
            return False
        log_event("weekly_late", job_kind=job["kind"], reason=reason)
        if job["kind"] == "eval":  # never compete with you for the GPU: skip this week
            return True
    if job["kind"] == "eval":
        await asyncio.to_thread(run_eval, vision)
        await asyncio.to_thread(score_cloud, vision)
    else:
        await publish_recap(vision, now)
    return True
