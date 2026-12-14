"""Which model answers a chat message (Phase 17), decided in code, never by a model.

A conversation is in one of three modes:
  local   always the local model
  cloud   free cloud models allowed (personal memories are still never sent)
  auto    a free cloud model only when the message is NOT personal and IS hard

Personal is decided by words: on the user's memories, embedding distance did not tell
"what's my name?" from "hello". Once a message of a conversation was personal, the
conversation stays local: its history would carry the personal part to the cloud.
Which cloud model answers is the router's job (`Router.candidates`: quality, speed, health,
quota).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .config import load_config, project_path
from .screen import wants_memory

MODES = ("auto", "local", "cloud")

PERSONAL = re.compile(
    r"\b(?:my|mine|myself|about me|remind me|remember)\b"
    r"|\bI(?:'m| am| was|'ve| have| had| feel| live| work)\b"
    r"|\b(?:where|what|when|who|which|why)\s+(?:do|did|am|was|have|should|could)\s+I\b"
    r"|\b(?:mon|ma|mes|mien|mienne|miens|miennes|notre|nos|chez moi|sur moi|de moi|"
    r"rappelle-moi|retiens|note que)\b"
    r"|\bje (?:suis|m'appelle|vis|travaille|me sens|étais|dois)\b|\bj'(?:ai|avais|étais|habite)\b"
    r"|\b(?:où|quand|qui|quel|quelle|quels|quelles|que|qu'est-ce que)\s+"
    r"(?:est-ce que\s+)?(?:je|j')",
    re.IGNORECASE,
)

HARD = re.compile(
    r"\b(?:explain|compare|why|how does|how do|how can|write|draft|rewrite|translate|"
    r"summari[sz]e|plan|design|analy[sz]e|debug|fix|refactor|optimi[sz]e|step by step|"
    r"pros and cons|difference|essay|story|poem|email|letter|algorithm|code|function|script|"
    r"regex|sql|prove|calculate|solve|"
    r"explique|expliquer|compare|pourquoi|comment fonctionne|comment faire|écris|écrire|rédige|"
    r"traduis|résume|planifie|analyse|corrige|étape|différence|avantages|lettre|fonction|"
    r"calcule|résous)\b",
    re.IGNORECASE,
)
LONG_MESSAGE = 280  # characters: a long message is a task, not small talk


def personal(text: str) -> bool:
    """Is the message about the user (their life, facts, memories)? Then it stays local."""
    return bool(PERSONAL.search(text)) or wants_memory(text)


def hard(text: str, route: str | None = None) -> bool:
    """Would a strong model answer it much better? (web research, code, long or multi-step)"""
    return route in ("web", "code_question", "code_change") or (
        len(text) >= LONG_MESSAGE or bool(HARD.search(text))
    )


def project_cloud_ok(text: str) -> bool:
    """May the code of the project a message is about go to a cloud model? Only for projects
    marked `cloud: true` (public repositories, or projects Vision built as public)."""
    from .projects import load_projects

    projects = load_projects()
    named = [n for n in projects if n.lower() in text.lower()]
    named = named or (list(projects) if len(projects) == 1 else [])
    return bool(named) and all(projects[n].cloud for n in named)


def mode_of(conv: dict) -> str:
    return conv.get("model_mode") or ("cloud" if conv.get("allow_cloud") else "local")


def choose(mode: str, text: str, *, cloud_ready: bool, screen: bool = False,
           was_personal: bool = False, route: str | None = None) -> tuple[bool, str]:  # fmt: skip
    """(use the cloud?, why) for one chat message. The reason is shown as a step."""
    if screen:
        return False, "screen text: local only"
    if not cloud_ready:
        return False, "no cloud key"
    if mode == "local":
        return False, "this conversation is set to local"
    if mode == "cloud":
        return True, "this conversation allows the cloud"
    if was_personal:
        return False, "personal conversation: stays local"
    if personal(text):
        return False, "personal: stays local"
    if not hard(text, route):
        return False, "easy: the local model is enough"
    return True, "not personal, and hard"


# ---------- weekly quality scores of the cloud models (written on Sundays, core/recap.py) ----
def scores_file() -> Path:
    return project_path(load_config()["paths"]["memory_dir"]) / "model_scores.json"


_scores: tuple[float, dict] = (0.0, {})


def load_scores() -> dict:
    """{"provider/model": {"chat": 0..1, "code": 0..1, ...}}; read again when the file changes."""
    global _scores
    f = scores_file()
    try:
        mtime = f.stat().st_mtime
    except OSError:
        return {}
    if mtime != _scores[0]:
        try:
            _scores = (mtime, json.loads(f.read_text(encoding="utf-8")))
        except ValueError:
            return {}
    return _scores[1]


def save_score(name: str, kind: str, found: int, total: int, detail: str = "") -> None:
    data = dict(load_scores())
    data[name] = {
        **data.get(name, {}),
        kind: round(found / total, 3) if total else 0.0,
        f"{kind}_detail": detail or f"{found}/{total}",
        f"{kind}_date": time.strftime("%Y-%m-%d"),
    }
    global _scores
    f = scores_file()
    f.write_text(json.dumps(data, indent=1), encoding="utf-8")
    _scores = (f.stat().st_mtime, data)  # two saves in one clock tick: the cache stays right
