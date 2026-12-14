"""New projects, built from Chat after a short interview (Phase 18). Decided in code:

- "build me a … project / bot / app" starts it (`wants_new_project`), like "quiz me";
- the model writes a few questions with answer choices; code always adds the project's name
  and, when the cloud may be used, public or private; "You decide" is always a choice;
- the model writes a plan, checked in code (language, Docker image, packages, files, tests);
- "Build it" creates Desktop\\Projects\\<name> with its own git repo, writes the files, adds
  the project to the Coder's list, and runs its tests in Docker; failing tests become a normal
  Coder task on its own branch (reviewed on the Code page).

A free cloud model plans and writes unless the conversation is personal; a private project's
code then stays on this PC.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .config import load_config
from .db import SQLiteStore, now_str
from .guides import Guides, build_kinds
from .guides import render as render_guides
from .language import reply_language
from .logger import log_event
from .projects import (
    CodeWorkspace,
    Project,
    check_syntax,
    load_projects,
    named_in,
    register_project,
    run_git,
)
from .router import ask
from .runner import TEXT as RUN_TEXT
from .runner import instructions, run_info
from .sandbox import tail

if TYPE_CHECKING:
    from .coder import Coder

# a verb, then within a few words a kind of program: "build me a simple Rasa project",
# "je veux créer une petite application". Not a tool or skill ("make a tool that…": skills).
NEW_PROJECT = re.compile(
    r"\b(?:build|create|make|start|set up|scaffold|code|write)\b(?:\W+\w+){0,6}?\W+"
    r"(?:project|app|application|bot|chatbot|website|web site|site|web ?page|page|game|api|cli|"
    r"program|dashboard|counter|calculator|tracker|converter|quiz)\b"
    r"|\b(?:construire|créer|creer|crée|cree|faire|fais|démarrer|demarrer|monter|coder)\b"
    r"(?:\W+\w+){0,6}?\W+(?:projet|appli|application|bot|chatbot|site|page|jeu|api|programme|"
    r"compteur|calculatrice|convertisseur)\b",
    re.IGNORECASE,
)
CANCEL = re.compile(r"^\W*(?:cancel|stop|never mind|annule|annuler|arrête|laisse tomber)\b", re.I)
BUILD = re.compile(r"^\W*(?:build it|build|yes|go|go ahead|construis|construis-le|oui|vas-y)\W*$",
                   re.I)  # fmt: skip
NAME = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
PATH = re.compile(r"^(?!.*\.\.)[A-Za-z0-9_][A-Za-z0-9_./-]{0,80}$")
PACKAGE = re.compile(r"^[A-Za-z0-9_.@/\[\]=<>!~^-]{1,60}$")
IMAGES = {"python": re.compile(r"^python:3\.(?:9|1[0-3])(?:-slim)?$"),
          "javascript": re.compile(r"^node:(?:1[89]|2[0-4])(?:-slim)?$")}  # fmt: skip
DEFAULT_IMAGE = {"python": "python:3.12-slim", "javascript": "node:22-slim"}
DEFAULT_TESTS = {"python": "python -m pytest -q", "javascript": "npm test"}
MAX_FILES = 12
REPAIR_ROUNDS = 2  # fix rounds before the first commit (then a Coder task, on a branch)
CLOUD_CHARS, LOCAL_CHARS = 16_000, 4_000  # project files shown to the model when writing
FILE_BLOCK = re.compile(r"^=== ([^\n=]+?) ===\n(.*?)\n=== end ===", re.DOTALL | re.MULTILINE)

TEXT = {
    "en": {
        "decide": "You decide",
        "name": "What should the project be called? (its folder in Desktop\\Projects)",
        "public": "Public or private? Public: free cloud models may read and write its code "
        "(better results). Private: its code stays on this PC (slower, weaker).",
        "pub": ["Public", "Private"],
        "what": "What should it do, in a sentence or two?",
        "start": "Let's build it. A few questions first ({n}); answer with a button or in "
        "your own words, or say “cancel”.",
        "plan_q": "Build it?",
        "plan_c": ["Build it", "Change something", "Cancel"],
        "change": "What should change?",
        "cancelled": "Cancelled: nothing was created.",
        "no_plan": "I couldn't write a plan that passes the checks ({e}). Say what to change, "
        "or “cancel”.",
        "building": "Building **{name}** in `{path}`. It takes a few minutes (the first test "
        "run also prepares its Docker image). Each step shows below as it happens.",
        "progress": "Still building **{name}**: {step}.",
        "stopped": "Building **{name}** stopped (Vision restarted). What was written is in "
        "`{path}`; delete that folder and ask again to start over.",
        "exists": "There is already a folder or project named {name}. Pick another name "
        "(“change the name to …”).",
        "files": "Files",
        "folder": "Folder",
        "language": "Language",
        "packages": "Packages",
        "tests": "Tests",
        "run": "Run it",
        "model": "Model",
        "cloud": "free cloud models (public project)",
        "local": "this PC only (private project)",
        "none": "none",
        "guides": "Guides",
        "how": "**How it was built, step by step** (learner mode):",
        "how_plan": "Planned {n} files and the packages: {packages}.",
        "how_file": "Wrote `{path}`: {purpose}",
        "how_deps": "Wrote `{deps}` from the packages, so Docker can install them.",
        "how_tests": "Ran the tests in Docker (`{command}`){repairs}: {result}.",
        "how_repairs": ", then repaired the code {n} time(s)",
        "how_read": "Each file starts with a comment saying what it is for: read them in this "
        "order.",
        "pass": "they pass",
        "fail": "they still fail",
        "off": "Docker was off",
    },
    "fr": {
        "decide": "À toi de voir",
        "name": "Comment s'appelle le projet ? (son dossier dans Desktop\\Projects)",
        "public": "Public ou privé ? Public : des modèles cloud gratuits peuvent lire et écrire "
        "son code (meilleur résultat). Privé : son code reste sur ce PC (plus lent, plus faible).",
        "pub": ["Public", "Privé"],
        "what": "Que doit-il faire, en une ou deux phrases ?",
        "start": "On le construit. D'abord quelques questions ({n}) : réponds avec un bouton "
        "ou avec tes mots, ou dis « annule ».",
        "plan_q": "Je le construis ?",
        "plan_c": ["Construis-le", "Changer quelque chose", "Annuler"],
        "change": "Qu'est-ce qui doit changer ?",
        "cancelled": "Annulé : rien n'a été créé.",
        "no_plan": "Je n'ai pas pu écrire un plan qui passe les vérifications ({e}). Dis ce "
        "qu'il faut changer, ou « annule ».",
        "building": "Je construis **{name}** dans `{path}`. Ça prend quelques minutes (le "
        "premier test prépare aussi son image Docker). Chaque étape s'affiche ci-dessous.",
        "progress": "Toujours en construction (**{name}**) : {step}.",
        "stopped": "La construction de **{name}** s'est arrêtée (Vision a redémarré). Ce qui a "
        "été écrit est dans `{path}` ; supprime ce dossier et redemande pour recommencer.",
        "exists": "Il existe déjà un dossier ou un projet {name}. Choisis un autre nom "
        "(« change le nom en … »).",
        "files": "Fichiers",
        "folder": "Dossier",
        "language": "Langage",
        "packages": "Paquets",
        "tests": "Tests",
        "run": "Lancer",
        "model": "Modèle",
        "cloud": "modèles cloud gratuits (projet public)",
        "local": "ce PC seulement (projet privé)",
        "none": "aucun",
        "guides": "Guides",
        "how": "**Comment il a été construit, étape par étape** (mode apprentissage) :",
        "how_plan": "Planifié {n} fichiers et les paquets : {packages}.",
        "how_file": "Écrit `{path}` : {purpose}",
        "how_deps": "Écrit `{deps}` à partir des paquets, pour que Docker les installe.",
        "how_tests": "Lancé les tests dans Docker (`{command}`){repairs} : {result}.",
        "how_repairs": ", puis réparé le code {n} fois",
        "how_read": "Chaque fichier commence par un commentaire qui dit à quoi il sert : lis-les "
        "dans cet ordre.",
        "pass": "ils passent",
        "fail": "ils échouent encore",
        "off": "Docker était éteint",
    },
}

QUESTIONS_PROMPT = """The user wants a new software project built for them:
{request}

Before planning it, a good developer asks a few short questions whose answers change what gets
built: what it should do, its main features, the language or framework (only if not given),
the user's level, how it is used. Ask 3 to 5 such questions, each with 2 to 4 short answer
choices. Do not ask for the project's name or whether it is public. Write in {language}.
Also give a short folder name for the project: lowercase letters, digits and dashes.

Return JSON {{"name": "folder name", "questions": [{{"question": "...", "choices": ["..."]}}]}}"""

QUESTIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "choices": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["question", "choices"],
            },
        },
    },
    "required": ["name", "questions"],
}

PLAN_PROMPT = """Plan a small new software project for the user. Keep it simple and runnable:
the fewest files that do the job well, and at least one test file whose tests run offline
(no network, no paid service, no trained model files) with the test command.
{guide}
The user's request: {request}
Their answers:
{answers}

Language: "python" or "javascript". Docker image for the tests: {image} (already on this PC)
unless a package needs another version; otherwise a python:3.X-slim or node:NN-slim image.
Packages: what to install (pip or npm names, with a version only when needed), including the
test runner. Files: each file to write, with
what it holds (not requirements.txt or package.json: those are written from the packages).
Write the summary and each file's purpose in {language}.

Return JSON {{"summary": "one or two sentences", "language": "python or javascript",
"base_image": "...", "packages": ["..."], "files": [{{"path": "...", "purpose": "..."}}],
"test_command": "...", "run_command": "how the user runs it"}}"""

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "language": {"type": "string", "enum": ["python", "javascript"]},
        "base_image": {"type": "string"},
        "packages": {"type": "array", "items": {"type": "string"}},
        "files": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "purpose": {"type": "string"}},
                "required": ["path", "purpose"],
            },
        },
        "test_command": {"type": "string"},
        "run_command": {"type": "string"},
    },
    "required": ["summary", "language", "base_image", "packages", "files", "test_command"],
}

FILE_PROMPT = """You are writing one file of a new {language} project.
{guide}
Project: {summary}
The user's request: {request}
Their answers:
{answers}
Packages installed: {packages}
Tests run with: {test_command}
All files of the project:
{files}
{written}
Write the complete content of `{path}` ({purpose}). Code that runs as it is, simple and
readable, with short comments where they help a learner. Only the file's content: no Markdown
fence, no explanation before or after."""

REPAIR_PROMPT = """The tests of a new project fail. Fix the code (or a test that is wrong about
what the plan asks), without removing tests or features.
{guide}
Project: {summary}
Tests run with: {test_command}

Files:
{files}

Test output:
{output}

Return every file that must change, whole, each as:
=== path/of/file ===
(the complete new content)
=== end ===
Nothing else: no Markdown fence, no explanation."""

FIX_TASK = """This project was just created from a plan and its tests fail. Make the tests pass
without removing tests or features. Plan: {summary}"""


def wants_new_project(text: str) -> bool:
    """A request for a new project (not a change to an existing one, not a tool/skill)."""
    if any(names(text, name) for name in load_projects()):
        return False
    return bool(NEW_PROJECT.search(text))


names = named_in  # kept for core/coder.py


def projects_dir() -> Path:
    raw = load_config().get("builder", {}).get("projects_dir", "~/Desktop/Projects")
    return Path(raw).expanduser()


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-")
    return s if NAME.match(s) else ""


def check_questions(data: dict, lang: str) -> list[dict]:
    """3 to 5 questions with 2 to 4 short choices each, plus "You decide" (checked in code:
    models only "try" to follow a schema)."""
    out = []
    for q in data.get("questions") or []:
        text = str(q.get("question", "")).strip()[:300]
        choices = [str(c).strip()[:80] for c in q.get("choices") or [] if str(c).strip()][:4]
        if text and len(choices) >= 2:
            out.append({"question": text, "choices": [*choices, TEXT[lang]["decide"]]})
    return out[:5]


def in_folder(command, name: str = "") -> str:
    """A command run inside the project folder: without a leading "cd <folder> &&", nor the
    project's own folder in its paths (`pytest quiz/test_quiz.py` for the project `quiz`)."""
    command = re.sub(r"^\s*cd\s+[^&;]+(?:&&|;)\s*", "", str(command or "")).strip()[:200]
    return re.sub(rf"(?<![\w/-]){re.escape(name)}/", "", command) if name else command


def check_plan(plan: dict, name: str = "") -> dict:
    """The plan as code accepts it, or ValueError saying what is wrong. Paths and commands are
    relative to the project folder: a leading "<name>/" or "cd <folder> &&" is dropped."""
    lang = plan.get("language")
    if lang not in IMAGES:
        raise ValueError("language must be python or javascript")
    image = str(plan.get("base_image", "")).strip()
    if not IMAGES[lang].match(image):
        image = DEFAULT_IMAGE[lang]
    packages = [str(p).strip() for p in plan.get("packages") or [] if str(p).strip()]
    bad = [p for p in packages if not PACKAGE.match(p)]
    if bad or len(packages) > 15:
        raise ValueError(f"unusual package names: {', '.join(bad[:3]) or 'too many'}")
    skip = {"requirements.txt", "package.json", ".gitignore"}
    files, seen = [], set()
    for f in plan.get("files") or []:
        path = str(f.get("path", "")).strip().replace("\\", "/").removeprefix("./")
        if name:
            path = path.removeprefix(f"{name}/")
        if path in skip or path in seen:
            continue
        if not PATH.match(path):  # relative, no "..", no hidden file (so never .git)
            raise ValueError(f"unsafe file path: {path[:60]}")
        seen.add(path)
        files.append({"path": path, "purpose": str(f.get("purpose", "")).strip()[:300]})
    if not 2 <= len(files) <= MAX_FILES:
        raise ValueError(f"{len(files)} files (2 to {MAX_FILES} expected)")
    if not any("test" in f["path"].lower() for f in files):
        raise ValueError("no test file")
    tests = in_folder(plan.get("test_command", ""), name) or DEFAULT_TESTS[lang]
    if (
        lang == "python"
        and "pytest" in tests
        and not any(p.lower().startswith("pytest") for p in packages)
    ):
        packages.append("pytest")
    return {
        "summary": str(plan.get("summary", "")).strip()[:600],
        "language": lang,
        "base_image": image,
        "packages": packages,
        "files": files,
        "test_command": tests,
        "run_command": in_folder(plan.get("run_command", ""), name),
    }


def dependency_files(plan: dict, name: str) -> dict[str, str]:
    """requirements.txt or package.json, and .gitignore: written by code, from the plan."""
    if plan["language"] == "python":
        return {
            "requirements.txt": "".join(f"{p}\n" for p in plan["packages"]),
            ".gitignore": "__pycache__/\n.venv/\n.pytest_cache/\n*.pyc\n",
        }
    deps = {}
    for p in plan["packages"]:
        at = p.rfind("@")
        pkg, version = (p[:at], p[at + 1 :]) if at > 0 else (p, "*")
        deps[pkg] = version
    test = plan["test_command"].removeprefix("npm test") or "jest"
    package = {"name": name, "version": "0.1.0", "private": True,
               "scripts": {"test": test.strip() or "jest"}, "dependencies": deps}  # fmt: skip
    return {"package.json": json.dumps(package, indent=2) + "\n", ".gitignore": "node_modules/\n"}


def file_content(reply: str) -> str:
    """The model's file, without a Markdown fence around it."""
    text = reply.strip("\n")
    fence = re.match(r"^```[\w+-]*\n(.*)\n```\s*$", text, re.DOTALL)
    return (fence.group(1) if fence else text).rstrip() + "\n"


def whole_files(files: dict[str, str], budget: int) -> str:
    """The files written so far, each whole while they fit (the latest ones first)."""
    out, used = [], 0
    for path, content in reversed(files.items()):
        block = f"--- {path} ---\n{content}"
        if used + len(block) > budget:
            block = f"--- {path} --- (too long to show)"
        out.append(block)
        used += len(block)
    return "\n".join(reversed(out))


def parse_files(reply: str) -> dict[str, str]:
    """{path: content} from "=== path ===" blocks."""
    return {m.group(1).strip(): file_content(m.group(2)) for m in FILE_BLOCK.finditer(reply)}


def put_files(folder: Path, files: dict[str, str]) -> None:
    for path, content in files.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def plan_text(d: dict, lang: str) -> str:
    t, plan, name = TEXT[lang], d["plan"], d["name"]
    files = "\n".join(f"  - `{f['path']}`: {f['purpose']}" for f in plan["files"])
    lines = [
        f"**{name}**: {plan['summary']}",
        "",
        f"- {t['folder']}: `{projects_dir() / name}`",
        f"- {t['language']}: {plan['language']} (`{plan['base_image']}`)",
        f"- {t['packages']}: {', '.join(plan['packages']) or t['none']}",
        f"- {t['files']}:\n{files}",
        f"- {t['tests']}: `{plan['test_command']}`",
    ]
    if plan["run_command"]:
        lines.append(f"- {t['run']}: `{plan['run_command']}`")
    lines.append(f"- {t['model']}: {t['cloud'] if d['public'] else t['local']}")
    if d.get("guide_titles"):
        lines.append(f"- {t['guides']}: {', '.join(d['guide_titles'])}")
    return "\n".join(lines) + f"\n\n{t['plan_q']}"


def learner_steps(d: dict, rounds: int, result) -> str:
    """Learner mode (the "Explain as I build" guide): each step and file, built in code from
    the plan, after the build."""
    t, plan = TEXT[d["lang"]], d["plan"]
    deps = "requirements.txt" if plan["language"] == "python" else "package.json"
    packages = ", ".join(plan["packages"]) or t["none"]
    steps = [t["how_plan"].format(n=len(plan["files"]), packages=packages)]
    steps += [t["how_file"].format(**f) for f in plan["files"]]
    steps.append(t["how_deps"].format(deps=deps))
    repairs = t["how_repairs"].format(n=rounds) if rounds else ""
    outcome = t["off"] if result is None else t["pass"] if result.ok else t["fail"]
    steps.append(t["how_tests"].format(command=plan["test_command"], repairs=repairs,
                                       result=outcome))  # fmt: skip
    body = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    return f"\n\n{t['how']}\n{body}\n\n{t['how_read']}"


class Drafts(SQLiteStore):
    """One new-project draft per conversation (memory/vision.db)."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS project_drafts (
        conversation_id TEXT PRIMARY KEY,
        data TEXT NOT NULL,
        status TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """

    def get(self, conversation_id: str) -> dict | None:
        row = self._one(
            "SELECT data FROM project_drafts WHERE conversation_id = ? AND status != 'closed'",
            (conversation_id,),
        )
        return json.loads(row["data"]) if row else None

    def save(self, conversation_id: str, data: dict, status: str = "open") -> None:
        self._exec(
            "INSERT OR REPLACE INTO project_drafts (conversation_id, data, status, updated_at)"
            " VALUES (?, ?, ?, ?)",
            (conversation_id, json.dumps(data), status, now_str()),
        )


class Builder:
    def __init__(self, router, coder: Coder, drafts: Drafts, store=None, notify=None,
                 guides: Guides | None = None):  # fmt: skip
        self.router = router
        self.guides = guides  # Phase 19: e.g. "Explain as I build" for a project to learn
        self.coder = coder
        self.drafts = drafts
        self.store = store  # conversations: the build's result is added as a message
        self.notify = notify  # (title, body): a phone notification when a build ends
        self.jobs: dict[str, asyncio.Task] = {}

    async def _ask(self, prompt: str, schema: dict | None, cloud: bool, profile: str) -> str:
        res = await ask(self.router, prompt, schema, profile=profile, allow_cloud=cloud,
                        temperature=0.2, max_tokens=4000)  # fmt: skip
        return res.content

    # ---------- the conversation ----------
    async def turn(
        self, conversation_id: str, text: str, cloud_ok: bool
    ) -> tuple[str, list[str]] | None:
        """(reply, button choices) for a message of a new-project conversation; None when
        the message is not about a new project."""
        d = await asyncio.to_thread(self.drafts.get, conversation_id)
        if d is None:
            if not wants_new_project(text):
                return None
            return await self._start(conversation_id, text, cloud_ok)
        t = TEXT[d["lang"]]
        if d["step"] == "building":
            if conversation_id not in self.jobs:  # Vision restarted during the build
                await asyncio.to_thread(self.drafts.save, conversation_id, d, "closed")
                return t["stopped"].format(name=d["name"], path=projects_dir() / d["name"]), []
            return t["progress"].format(name=d["name"], step=d.get("progress", "…")), []
        if CANCEL.search(text) or text.strip() in ("Cancel", "Annuler"):
            await asyncio.to_thread(self.drafts.save, conversation_id, d, "closed")
            return t["cancelled"], []
        if d["step"] == "asking":
            return await self._answer(conversation_id, d, text)
        # the plan is shown: build it, or change it
        if BUILD.search(text) or text.strip() == t["plan_c"][0]:
            return await self._build(conversation_id, d)
        if text.strip() == t["plan_c"][1]:
            return t["change"], []
        d["answers"].append({"question": t["change"], "answer": text.strip()[:800]})
        rename = re.search(r"(?:name|nom)\b.*?\b(?:to|en|:)\s*([\w-]+)\s*$", text, re.I)
        if rename and slug(rename.group(1)):
            d["name"] = slug(rename.group(1))
        return await self._plan(conversation_id, d)

    async def _start(self, conversation_id: str, text: str, cloud_ok: bool):
        lang = "fr" if reply_language(text) == "fr" else "en"
        t = TEXT[lang]
        try:
            prompt = QUESTIONS_PROMPT.format(
                request=text[:1500], language="French" if lang == "fr" else "English"
            )
            data = json.loads(await self._ask(prompt, QUESTIONS_SCHEMA, cloud_ok, "reason"))
        except Exception as e:  # no questions from the model: ask the basic one
            log_event("builder_questions_error", error=repr(e))
            data = {}
        questions = check_questions(data, lang) or [
            {"question": t["what"], "choices": [t["decide"]]}
        ]
        name = slug(str(data.get("name", ""))) or slug(text)[:20] or "new-project"
        questions.append({"question": t["name"], "choices": [name, t["decide"]], "key": "name"})
        if cloud_ok:
            questions.append({"question": t["public"], "choices": t["pub"], "key": "public"})
        d = {"request": text[:1500], "lang": lang, "cloud_ok": cloud_ok, "name": name,
             "public": False, "questions": questions, "answers": [], "step": "asking"}  # fmt: skip
        await asyncio.to_thread(self.drafts.save, conversation_id, d)
        log_event("builder_started", questions=len(questions), cloud=cloud_ok)
        first = questions[0]
        return f"{t['start'].format(n=len(questions))}\n\n{first['question']}", first["choices"]

    async def _answer(self, conversation_id: str, d: dict, text: str):
        t = TEXT[d["lang"]]
        q = d["questions"][len(d["answers"])]
        answer = text.strip()[:800]
        decided = answer == t["decide"]
        if q.get("key") == "name" and not decided:
            d["name"] = slug(answer) or d["name"]
        elif q.get("key") == "public":
            d["public"] = answer.lower().startswith("pub")
        d["answers"].append({"question": q["question"], "answer": answer})
        if len(d["answers"]) < len(d["questions"]):
            await asyncio.to_thread(self.drafts.save, conversation_id, d)
            nxt = d["questions"][len(d["answers"])]
            return nxt["question"], nxt["choices"]
        return await self._plan(conversation_id, d)

    async def _plan(self, conversation_id: str, d: dict):
        t = TEXT[d["lang"]]
        image = load_config()["coder"]["sandbox"].get("base_image", DEFAULT_IMAGE["python"])
        language = "French" if d["lang"] == "fr" else "English"
        self._choose_guides(d)
        prompt = PLAN_PROMPT.format(
            request=d["request"], answers=self._answers(d), image=image, language=language,
            guide=d.get("guide", ""),
        )  # fmt: skip
        try:
            raw = await self._ask(prompt, PLAN_SCHEMA, d["cloud_ok"] and d["public"], "reason")
            d["plan"] = check_plan(json.loads(raw), d["name"])
        except Exception as e:
            log_event("builder_plan_error", error=repr(e))
            d["step"] = "plan"
            await asyncio.to_thread(self.drafts.save, conversation_id, d)
            return t["no_plan"].format(e=str(e)[:200]), t["plan_c"][1:]
        d["step"] = "plan"
        await asyncio.to_thread(self.drafts.save, conversation_id, d)
        return plan_text(d, d["lang"]), t["plan_c"]

    def _choose_guides(self, d: dict) -> None:
        """The build's guides, picked in code from the request and the answers."""
        if self.guides is None:
            return
        text = f"{d['request']}\n{self._answers(d)}"
        chosen = self.guides.choose(build_kinds(text), text)
        d["guide"], d["guide_titles"] = render_guides(chosen), [g.title for g in chosen]
        d["learner"] = any(g.use_for == "learn" for g in chosen)

    @staticmethod
    def _answers(d: dict) -> str:
        return "\n".join(f"- {a['question']} {a['answer']}" for a in d["answers"])

    # ---------- the build ----------
    async def _build(self, conversation_id: str, d: dict):
        t = TEXT[d["lang"]]
        folder = projects_dir() / d["name"]
        if folder.exists() or d["name"] in load_projects():
            return t["exists"].format(name=d["name"]), [t["plan_c"][2]]
        d["step"], d["progress"], d["started"], d["steps"] = "building", "…", time.time(), []
        await asyncio.to_thread(self.drafts.save, conversation_id, d)
        self.jobs[conversation_id] = asyncio.create_task(self._run(conversation_id, d, folder))
        return t["building"].format(name=d["name"], path=folder), []

    async def _progress(self, conversation_id: str, d: dict, step: str) -> None:
        """The current step, and every step so far (shown live in the chat)."""
        d["progress"] = step
        d.setdefault("steps", []).append({"at": time.time(), "step": step})
        await asyncio.to_thread(self.drafts.save, conversation_id, d)

    def status(self, conversation_id: str) -> dict:
        """The build of this conversation, for the chat's progress card."""
        d = self.drafts.get(conversation_id)
        if d is None or d.get("step") != "building" or conversation_id not in self.jobs:
            return {"building": False}
        return {"building": True, "name": d["name"], "started": d.get("started", 0),
                "steps": d.get("steps", [])}  # fmt: skip

    async def _run(self, conversation_id: str, d: dict, folder: Path) -> None:
        try:
            result = await self.build(d, folder, lambda s: self._progress(conversation_id, d, s))
        except Exception as e:
            log_event("builder_error", project=d["name"], error=repr(e))
            result = f"Building {d['name']} failed: {e}"
        await asyncio.to_thread(self.drafts.save, conversation_id, d, "closed")
        meta = None
        if d["name"] in load_projects() and run_info(d["name"]).get("run_command"):
            how = instructions(load_projects()[d["name"]], run_info(d["name"]), d["lang"])
            result += f"\n\n{how}"
            meta = {"choices": [RUN_TEXT[d["lang"]]["button"]]}
        if self.store is not None:
            await asyncio.to_thread(
                self.store.add_message, conversation_id, "assistant", result, meta=meta
            )
        if self.notify is not None:
            await asyncio.to_thread(self.notify, f"Project {d['name']}", result.replace("**", ""))
        self.jobs.pop(conversation_id, None)

    async def build(self, d: dict, folder: Path, progress) -> str:
        """Create the folder and repo, write every file, run the tests in Docker and repair
        them (up to REPAIR_ROUNDS, each file seen whole), commit, register the project.
        Tests still failing start a Coder task. Returns the result message."""
        plan, name = d["plan"], d["name"]
        cloud = d["cloud_ok"] and d["public"]
        await asyncio.to_thread(folder.mkdir, parents=True)
        await asyncio.to_thread(run_git, folder, "init", "-q", "-b", "main")
        await asyncio.to_thread(put_files, folder, dependency_files(plan, name))
        files: dict[str, str] = {}
        for i, f in enumerate(plan["files"], 1):
            await progress(f"writing {f['path']} ({i}/{len(plan['files'])})")
            files[f["path"]] = await self._write_file(d, f, files, cloud)
            await asyncio.to_thread(put_files, folder, {f["path"]: files[f["path"]]})
        project = Project(name, folder, plan["test_command"], "main", cloud=cloud,
                          base_image=plan["base_image"])  # fmt: skip
        ws = CodeWorkspace.read_only(project)
        await progress("running the tests in Docker (the first run prepares the image)")
        result = await self.coder.run_tests(ws, _quiet, None)
        first_failure, rounds = "" if result is None or result.ok else result.output, 0
        for i in range(1, REPAIR_ROUNDS + 1):
            if result is None or result.ok:
                break
            rounds = i
            await progress(f"tests fail: repairing them (round {i} of {REPAIR_ROUNDS})")
            changed = await self._repair(d, files, result.output, cloud)
            if not changed:
                break
            await asyncio.to_thread(put_files, folder, changed)
            files.update(changed)
            result = await self.coder.run_tests(ws, _quiet, None)
        await asyncio.to_thread(run_git, folder, "add", "-A")
        await asyncio.to_thread(run_git, folder, "commit", "-q", "-m", "First version (Vision)")
        register_project(name, {"path": str(folder), "test_command": plan["test_command"],
                                "base_branch": "main", "cloud": cloud,
                                "base_image": plan["base_image"],
                                "run_command": plan["run_command"],
                                "language": plan["language"],
                                "packages": plan["packages"]})  # fmt: skip
        log_event("builder_written", project=name, files=len(files), cloud=cloud,
                  tests="off" if result is None else "pass" if result.ok else "fail")  # fmt: skip
        head = f"**{name}** is created in `{folder}` ({len(files)} files, its own git repo)."
        how = learner_steps(d, rounds, result) if d.get("learner") else ""
        if result is None:
            return head + " Docker is off, so its tests did not run." + how
        if result.ok:
            if rounds and self.guides is not None:  # hard, then passed: a guide may be learned
                worked = f"whole files rewritten from the test output, {rounds} round(s)"
                self.guides.after_hard_task("build", d["request"], rounds + 1,
                                            tail(first_failure, 900), worked)  # fmt: skip
            return f"{head} Its tests pass in Docker ({result.seconds} s).{how}"
        await progress("tests still fail: a Coder task works on them")
        task = await self.coder.fix(
            FIX_TASK.format(summary=plan["summary"]), name, _quiet, None, cloud
        )
        log_event("builder_fix_task", project=name, status=task["status"])
        if task["status"] == "ready":
            return (
                f"{head} Its tests still failed after {REPAIR_ROUNDS} repairs, so a Coder task "
                f"fixed them on branch `{task['branch']}`: on the Code page, open that task, "
                "check the change and click **Merge into main**." + how
            )
        return (
            f"{head} Its tests still fail: a Coder task tried to fix them (status "
            f"**{task['status']}**, branch `{task['branch']}`). See it on the Code page." + how
        )

    def _budget(self, cloud: bool) -> int:
        """Characters of the project's files shown to the model (the local one has a small
        context)."""
        return CLOUD_CHARS if cloud else LOCAL_CHARS

    async def _write_file(self, d, f, files: dict[str, str], cloud: bool) -> str:
        plan = d["plan"]
        listing = "\n".join(f"- {x['path']}: {x['purpose']}" for x in plan["files"])
        so_far = whole_files(files, self._budget(cloud))
        prompt = FILE_PROMPT.format(
            language=plan["language"], summary=plan["summary"], request=d["request"],
            answers=self._answers(d), packages=", ".join(plan["packages"]),
            test_command=plan["test_command"], files=listing, guide=d.get("guide", ""),
            written=f"Files written so far (match their names and output exactly):\n{so_far}\n"
            if so_far else "",
            path=f["path"], purpose=f["purpose"],
        )  # fmt: skip
        content = file_content(await self._ask(prompt, None, cloud, "code"))
        try:
            check_syntax(f["path"], content)
        except ValueError as e:  # one more try, told what is wrong
            content = file_content(
                await self._ask(f"{prompt}\n\nYour last version had a {e}.", None, cloud, "code")
            )
        return content

    async def _repair(self, d, files: dict[str, str], output: str, cloud: bool) -> dict:
        """Whole corrected files for failing tests (only the plan's files may change)."""
        prompt = REPAIR_PROMPT.format(
            summary=d["plan"]["summary"], test_command=d["plan"]["test_command"],
            guide=d.get("guide", ""), files=whole_files(files, self._budget(cloud)),
            output=tail(output, 3000),
        )  # fmt: skip
        changed = {}
        for path, content in parse_files(await self._ask(prompt, None, cloud, "code")).items():
            if path not in files:
                continue
            try:
                check_syntax(path, content)
            except ValueError:
                continue
            changed[path] = content
        log_event("builder_repair", files=sorted(changed))
        return changed


async def _quiet(_event: dict) -> None:
    """Steps of a background build are not streamed anywhere."""
