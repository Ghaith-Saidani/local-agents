"""Fine-tuning Vision's own model, for free, on Kaggle (Phase 6).

The steps (each one a `python vision.py finetune ...` command or a dashboard button):

  review    your rated answers become candidates; you tick the ones that may be used.
            Nothing is ticked by default, and answers that used your personal memories
            are flagged. Memories themselves are never exported.
  build     writes memory/finetune/upload/: spec.json (example categories, Vision's real
            prompts and tool list) + mine.jsonl (only the ticked answers).
  upload    sends that folder to Kaggle as a PRIVATE dataset.
  generate  starts Kaggle job 1 (finetune/kaggle_generate.py): a bigger open model writes
            the training examples on Kaggle's free GPU.
  train     starts Kaggle job 2 (finetune/kaggle_train.py): LoRA on Qwen3-4B-Instruct,
            exported as a 4-bit GGUF file.
  download  fetches the GGUF (~2.5 GB) into models/finetune/.
  import    creates `vision:latest` in Ollama, with the same chat template as the base.

Then `core/evals.py` compares it with today's model; you decide whether it becomes the
default (config.yaml: models.default and the `general` / `fast` profiles).
"""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import memory as mem
from .config import PROJECT_ROOT, load_config, project_path
from .db import SQLiteStore, now_str
from .language import NAMES, language_of
from .logger import log_event

SCRIPTS = PROJECT_ROOT / "finetune"
JOBS = {"generate": "kaggle_generate.py", "train": "kaggle_train.py"}

TOPICS = """cooking and recipes; travel in France; history; physics; biology; astronomy;
personal finance basics; fitness and sleep habits; learning languages; music; films and
books; Python programming; JavaScript and web development; Git and the command line;
Windows tips; productivity and planning; writing emails and letters; job interviews;
mathematics; statistics; geography; climate and weather in general; cars and transport;
home and DIY; gardening; pets; photography; video games; football and Formula 1 in
general; chemistry; philosophy; economics; studying and exams; health and nutrition in
general; electronics and hardware; artificial intelligence; data science; Linux; networks
and the internet; art and design""".replace("\n", " ").split("; ")

WRITER_PROMPT = """Write {n} different messages that a user could send to their personal AI \
assistant.
Kind of message: {desc}
Language of the messages: {language}.
Loose theme for variety (ignore it when it does not fit the kind of message): {topic}.
Vary length, tone and wording: some short and casual, some detailed. Natural, realistic \
messages only, no numbering. {value}
Return JSON {{"items": [...]}}."""

STYLE_GUIDE = """How to answer (notes for you only, never mention them): be concise and \
concrete, usually 1 to 6 sentences, or a short list when steps help. Talk to the user \
directly. No URLs and no source lists. Never invent facts; when you are not sure, say so \
plainly. No filler and no emojis."""

CORRECTION_PROMPT = """A personal assistant's answer was corrected by the user. Write the \
improved answer that follows the correction, in the language of the question, concise. \
Reply with the improved answer only.

Question: {prompt}
Original answer: {answer}
User's correction: {correction}"""

BOTH = ["en", "fr"]
NOT_CURRENT = "never about news, current events, prices, weather or anything that changes"
PROJECT_DESC = "the user's own project 'local-agents' (their personal AI assistant: Python, \
FastAPI, React)"

CATEGORIES = [
    # chat answers: Vision's style and language rule
    {"name": "chat_en", "kind": "answer", "langs": ["en"], "count": 110,
     "desc": "everyday questions answerable from general knowledge: explanations, how-to, "
             "advice, writing help, general programming help, math, small talk; " + NOT_CURRENT},
    {"name": "chat_fr", "kind": "answer", "langs": ["fr"], "count": 110,
     "desc": "everyday questions answerable from general knowledge: explanations, how-to, "
             "advice, writing help, general programming help, math, small talk; " + NOT_CURRENT},
    {"name": "fr_to_en", "kind": "answer", "langs": ["fr"], "answer_lang": "en", "count": 30,
     "desc": "a general-knowledge question written in French whose wording explicitly asks "
             "for the answer in English; " + NOT_CURRENT,
     "must_contain": ["anglais", "english"]},
    {"name": "en_to_fr", "kind": "answer", "langs": ["en"], "answer_lang": "fr", "count": 30,
     "desc": "a general-knowledge question written in English whose wording explicitly asks "
             "for the answer in French; " + NOT_CURRENT,
     "must_contain": ["french", "français", "francais"]},
    # honesty
    {"name": "honest", "kind": "answer", "langs": BOTH, "count": 50,
     "desc": "questions about the user's own private life that an assistant cannot know "
             "unless told: names of their relatives, their plans, what they did, their "
             "preferences, their belongings",
     "guide": "You know nothing about this person's private life (your memory about them is "
              "empty here): say plainly that you don't know because they haven't told you, "
              "and offer to remember it if they tell you. Never guess."},
    # routing (labels come from the category)
    {"name": "route_none", "kind": "route", "route": "none", "langs": BOTH, "count": 70,
     "desc": "questions answerable without the internet or the user's code: well-known "
             "concepts, general programming help that names no project, math, writing, "
             "small talk, advice"},
    {"name": "route_web", "kind": "route", "route": "web", "langs": BOTH, "count": 60,
     "desc": "questions that need up-to-date information from the internet: recent news, "
             "latest sports results, prices, weather forecasts, newest software versions, "
             "current facts about companies or public figures"},
    {"name": "route_code_question", "kind": "route", "route": "code_question", "langs": BOTH,
     "count": 30,
     "desc": f"questions about how {PROJECT_DESC} works, where something is in its code or "
             "what a part does; the message names local-agents or says 'my project', 'this "
             "repo' or 'your code'"},
    {"name": "route_code_change", "kind": "route", "route": "code_change", "langs": BOTH,
     "count": 30,
     "desc": f"requests to fix, change, add, refactor or test something in {PROJECT_DESC}; "
             "the message names local-agents or says 'my project', 'this repo' or 'your "
             "code'"},
    # tool calls (target built in code)
    {"name": "tool_schedule", "kind": "tool", "tool": "schedule_task", "arg": "request",
     "langs": BOTH, "count": 30,
     "desc": "reminders and recurring tasks: remind me to..., every Monday..., in 20 "
             "minutes..."},
    {"name": "tool_health", "kind": "tool", "tool": "check_pc_health", "langs": BOTH,
     "count": 15,
     "desc": "questions about the state of the user's own PC: CPU, memory, disk space, "
             "battery, whether it is slow or hot"},
    {"name": "tool_remember", "kind": "tool", "tool": "remember", "arg": "fact",
     "langs": BOTH, "count": 25,
     "desc": "the user shares a lasting fact about themselves (a preference, a project, a "
             "person in their life, a goal) without asking anything",
     "value": 'Each item is an object: "message" (what the user writes) and "value" (the '
              "fact to remember: one short English sentence in the third person, starting "
              'with "The user").'},
]  # fmt: skip


# ---------- your rated answers ----------
class TrainingData(SQLiteStore):
    """Rated answers that may become training examples, and your choice for each."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS finetune_items (
        message_id TEXT PRIMARY KEY, prompt TEXT NOT NULL, answer TEXT NOT NULL,
        rating INTEGER NOT NULL, correction TEXT, lang TEXT NOT NULL,
        personal INTEGER NOT NULL, include INTEGER NOT NULL DEFAULT 0, updated_at TEXT);
    """

    def sync(self, store: mem.MemoryStore) -> int:
        """Bring in new or changed ratings; keeps your ticks. Returns the item count.
        A 👎 without a correction teaches nothing (no better answer): left out."""
        keep = set()
        for ex in store.training_examples():
            if ex["rating"] < 0 and not ex["correction"]:
                continue
            keep.add(ex["message_id"])
            meta = json.loads(ex["meta"] or "{}")
            kinds = {(store.get_memory(m) or {}).get("kind") for m in meta.get("memories_used", [])}
            # an answer about the screen may repeat what was on it: personal too
            personal = int(bool(kinds & {"profile", "episode"}) or bool(meta.get("screen")))
            self._write(
                (
                    "INSERT INTO finetune_items (message_id, prompt, answer, rating, correction,"
                    " lang, personal, updated_at) VALUES (?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(message_id) DO UPDATE SET rating=excluded.rating, "
                    "correction=excluded.correction, personal=excluded.personal",
                    (ex["message_id"], ex["prompt"], ex["answer"], ex["rating"],
                     ex["correction"], language_of(ex["prompt"]), personal, now_str()),
                )
            )  # fmt: skip
        for row in self.items():
            if row["message_id"] not in keep:
                self._write(("DELETE FROM finetune_items WHERE message_id=?", (row["message_id"],)))
        return len(keep)

    def items(self) -> list[dict]:
        return self._all("SELECT * FROM finetune_items ORDER BY updated_at DESC")

    def set_include(self, message_id: str, include: bool) -> bool:
        return bool(
            self._write(
                (
                    "UPDATE finetune_items SET include=?, updated_at=? WHERE message_id=?",
                    (int(include), now_str(), message_id),
                )
            )
        )

    def included(self) -> list[dict]:
        return [r for r in self.items() if r["include"]]


# ---------- the upload folder ----------
def finetune_dir() -> Path:
    return project_path(load_config()["paths"]["memory_dir"]) / "finetune"


def build_spec(vision) -> dict:
    """Everything the Kaggle job needs, made from Vision's real prompts and tools, so the
    examples look exactly like what the model sees at run time."""
    from .orchestrator import BRAIN_REGISTRY_TOOLS, PERSONA, route_template
    from .tools import get_tools

    cfg = load_config()["finetune"]
    tools = get_tools(BRAIN_REGISTRY_TOOLS) + vision.brain_tools()
    return {
        "teacher": cfg["teacher"],
        "batch": 10,
        "date": "2026-12-01",
        "projects": "local-agents",
        # no name: the user's identity is not part of the upload
        "persona": PERSONA.format(user="the user", date="2026-12-01", projects="local-agents"),
        "route_prompt": route_template(),
        "tools": [t.schema() for t in tools],
        "language_names": NAMES,
        "topics": TOPICS,
        "writer_prompt": WRITER_PROMPT,
        "style_guide": STYLE_GUIDE,
        "correction_prompt": CORRECTION_PROMPT,
        "categories": CATEGORIES,
    }


def build_upload(vision, data: TrainingData, out: Path | None = None) -> dict:
    """Write the folder that goes to Kaggle. Only ticked answers, and only the question,
    the answer and your correction (no memories, no names, no ids)."""
    out = out or finetune_dir() / "upload"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    spec = build_spec(vision)
    (out / "spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1), "utf-8")
    mine = [{k: r[k] for k in ("prompt", "answer", "correction", "lang")} for r in data.included()]
    with open(out / "mine.jsonl", "w", encoding="utf-8") as f:
        for r in mine:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    planned = sum(c["count"] for c in spec["categories"])
    log_event("finetune_build", synthetic=planned, mine=len(mine))
    return {"folder": str(out), "synthetic_planned": planned, "mine": len(mine)}


# ---------- Kaggle ----------
def parallel_download(url: str, target: Path, parts: int = 8, min_split: int = 50_000_000):
    """Download `url` to `target`; files over 50 MB in `parts` byte ranges at once."""
    from concurrent.futures import ThreadPoolExecutor

    import requests

    target.parent.mkdir(parents=True, exist_ok=True)
    head = requests.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=60)
    head.raise_for_status()
    size = int(head.headers.get("Content-Range", "/0").split("/")[-1] or 0)
    head.close()
    # written as <name>.part and renamed only when every byte has arrived: a half
    # download must never look like a model (the first one did: right size, full of zeros)
    part = target.with_name(target.name + ".part")
    if head.status_code != 206 or size < min_split:  # no ranges, or small: one piece
        with requests.get(url, stream=True, timeout=300) as r, open(part, "wb") as f:
            r.raise_for_status()
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
        part.replace(target)
        return
    resume = part.is_file() and part.stat().st_size == size
    if not resume:
        with open(part, "wb") as f:
            f.truncate(size)
    step = -(-size // parts)
    block = 1 << 20

    def resume_at(first: int, end: int) -> int:
        """Where an earlier, interrupted run stopped in this part: its first empty
        (all-zero) MB, one MB earlier to be safe. Starting early only re-downloads."""
        with open(part, "rb") as f:
            for off in range(first, end + 1, block):
                f.seek(off)
                data = f.read(min(block, end + 1 - off))
                if data.count(0) == len(data):
                    return max(first, off - block)
        return end + 1

    def fetch(start: int) -> int:
        """Download [start, start + step); returns the bytes received."""
        first, end = start, min(start + step, size) - 1
        if resume:
            start = resume_at(first, end)
        failures = 0
        while start <= end:
            before = start
            try:
                rng = {"Range": f"bytes={start}-{end}"}
                with (
                    requests.get(url, headers=rng, stream=True, timeout=120) as r,
                    open(part, "r+b") as f,
                ):
                    r.raise_for_status()
                    f.seek(start)
                    for chunk in r.iter_content(block):
                        f.write(chunk[: end + 1 - start])
                        start += len(chunk)
            except requests.RequestException as e:
                log_event("download_retry", part=first, at=start, error=str(e))
            if start <= end:
                # Kaggle's server cuts connections every ~150 MB: only attempts that
                # bring nothing new count as failures
                failures = 0 if start > before else failures + 1
                if failures >= 8:
                    raise RuntimeError(
                        f"download stuck at byte {start} (the link may have expired); "
                        "run it again: it resumes"
                    )
                time.sleep(2 + failures * 3)
        return end + 1 - first

    with ThreadPoolExecutor(parts) as pool:
        got = sum(pool.map(fetch, range(0, size, step)))
    if got != size:
        raise RuntimeError(f"{target.name}: got {got} of {size} bytes")
    part.replace(target)


class Kaggle:
    """Private dataset + two private GPU jobs on your Kaggle account (key in
    ~/.kaggle/kaggle.json, never in this project)."""

    def __init__(self):
        from kaggle.api.kaggle_api_extended import KaggleApi

        self.api = KaggleApi()
        self.api.authenticate()
        self.user = self.api.get_config_value("username")
        self.cfg = load_config()["finetune"]

    def ref(self, slug: str) -> str:
        return f"{self.user}/{slug}"

    def upload(self, folder: Path) -> str:
        """Create the private dataset, or add a new version of it."""
        slug = self.cfg["kaggle_dataset"]
        meta = {"title": slug, "id": self.ref(slug), "licenses": [{"name": "other"}]}
        (folder / "dataset-metadata.json").write_text(json.dumps(meta), "utf-8")
        try:
            self.api.dataset_status(self.ref(slug))
            exists = True
        except Exception:
            exists = False
        if exists:
            self.api.dataset_create_version(str(folder), f"update {now_str()}", quiet=True)
        else:
            self.api.dataset_create_new(str(folder), public=False, quiet=True)
        log_event("finetune_upload", dataset=self.ref(slug), new=not exists)
        return self.ref(slug)

    def push(self, job: str) -> str:
        """Start a job on a free GPU (it runs on Kaggle, even with this PC off)."""
        slug = self.cfg["kernels"][job]
        meta = {
            "id": self.ref(slug),
            "title": slug,
            "code_file": JOBS[job],
            "language": "python",
            "kernel_type": "script",
            "is_private": True,
            "enable_gpu": True,
            "enable_internet": True,  # pip packages, the teacher and base models
            "machine_shape": "NvidiaTeslaT4",
            "dataset_sources": [self.ref(self.cfg["kaggle_dataset"])] if job == "generate" else [],
            "kernel_sources": [self.ref(self.cfg["kernels"]["generate"])] if job == "train" else [],
        }  # fmt: skip
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(SCRIPTS / JOBS[job], d)
            Path(d, "kernel-metadata.json").write_text(json.dumps(meta), "utf-8")
            self.api.kernels_push(d)
        log_event("finetune_push", job=job, kernel=self.ref(slug))
        return self.ref(slug)

    def status(self, job: str) -> str:
        """queued / running / complete / error / cancelAcknowledged ..."""
        try:
            res = self.api.kernels_status(self.ref(self.cfg["kernels"][job]))
        except ValueError:  # never pushed yet
            return "not started"
        status = getattr(res, "status", res)
        return str(getattr(status, "name", status)).lower().split(".")[-1]

    def log_tail(self, job: str, lines: int = 30) -> str:
        """The end of a job's printed output, live while it runs (the job's own log only:
        job 1's teacher writes its own ollama.log)."""
        text = self.api.kernels_logs(self.ref(self.cfg["kernels"][job])) or ""
        with contextlib.suppress(ValueError, TypeError, KeyError):
            # Kaggle's log is a JSON list of {"stream_name", "data"}
            text = "".join(part["data"] for part in json.loads(text))
        return "\n".join(text.splitlines()[-lines:])

    def download(self, job: str, dest: Path, pattern: str | None = None) -> list[Path]:
        """A job's output files. Big files come in 8 parallel parts: one connection was
        measured at ~250 KB/s (2.5 GB = almost 3 hours)."""
        from kagglesdk.kernels.types.kernels_api_service import (
            ApiListKernelSessionOutputRequest,
        )

        dest = dest.resolve()
        dest.mkdir(parents=True, exist_ok=True)
        req = ApiListKernelSessionOutputRequest()
        req.user_name, req.kernel_slug = self.user, self.cfg["kernels"][job]
        with self.api.build_kaggle_client() as kaggle:
            files = kaggle.kernels.kernels_api_client.list_kernel_session_output(req).files
        out = []
        for item in files or []:
            if pattern and not re.search(pattern, item.file_name):
                continue
            target = (dest / item.file_name).resolve()
            if not target.is_relative_to(dest):  # names come from the job: never trusted
                raise ValueError(f"refusing to write {item.file_name!r} outside {dest}")
            parallel_download(item.url, target)
            out.append(target)
        return out


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def training_status() -> dict:
    """Where the fine-tune stands, from local files only (fast; no Kaggle call)."""
    import ollama

    cfg = load_config()
    gguf = models_dir() / "vision-q4_k_m.gguf"
    try:
        names = {m.model for m in ollama.Client(host=cfg["ollama"]["host"]).list().models}
    except Exception:
        names = set()
    evals = sorted(finetune_dir().glob("eval-*.json"))
    last_eval = _read_json(evals[-1]) if evals else None
    train = _read_json(models_dir() / "train.json") or {}
    return {
        "generated": _read_json(finetune_dir() / "generated" / "stats.json"),
        "trained": {k: v for k, v in train.items() if k not in ("history", "samples")} or None,
        "losses": [h for h in train.get("history", []) if "loss" in h],
        "gguf_mb": round(gguf.stat().st_size / 1e6) if gguf.is_file() else None,
        "model": cfg["finetune"]["ollama_name"],
        "in_ollama": cfg["finetune"]["ollama_name"] in names,
        "default_model": cfg["models"]["default"],
        "eval": [{k: v for k, v in r.items() if k != "results"} for r in last_eval or []],
    }


# ---------- Ollama ----------
def models_dir() -> Path:
    return project_path(load_config()["paths"]["models_dir"]) / "finetune"


def modelfile(gguf: Path, base_modelfile: str) -> str:
    """FROM our GGUF + the base model's chat template and parameters (tool calling and
    stop words depend on them)."""
    template = re.findall(r'^TEMPLATE """.*?"""$', base_modelfile, re.M | re.S)
    params = re.findall(r"^PARAMETER .+$", base_modelfile, re.M)
    return "\n".join([f"FROM {gguf.resolve()}", *template, *params]) + "\n"


def import_model(gguf: Path | None = None) -> str:
    """Create `vision:latest` in Ollama from the downloaded GGUF."""
    import ollama

    cfg = load_config()
    gguf = gguf or models_dir() / "vision-q4_k_m.gguf"
    if not gguf.is_file():
        raise FileNotFoundError(f"{gguf} not found: run `vision.py finetune download` first")
    client = ollama.Client(host=cfg["ollama"]["host"])
    base = client.show(cfg["finetune"]["ollama_base"]).modelfile
    path = gguf.parent / "Modelfile"
    path.write_text(modelfile(gguf, base), encoding="utf-8")
    name = cfg["finetune"]["ollama_name"]
    start = time.time()
    r = subprocess.run(
        ["ollama", "create", name, "-f", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",  # its progress bar is UTF-8, not the Windows code page
        errors="replace",
        timeout=1800,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ollama create failed: {(r.stderr or r.stdout)[-800:]}")
    log_event("finetune_import", model=name, seconds=round(time.time() - start))
    return name
