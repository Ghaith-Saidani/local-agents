"""Time the same fixed requests before and after a change (Phase 14: speed + trim).

    python scripts/timings.py before          # saves memory/timings/before.json
    python scripts/timings.py after --runs 3

Each request goes through Vision.handle exactly as the dashboard sends it, in a fresh,
empty memory (nothing personal is read or kept). Measured per request:
  answer   seconds until the answer is shown (what you wait for)
  total    seconds until everything is finished (reflection and the rest included)
  calls    model calls and the prompt tokens they read
Voice: Whisper transcribing two fixed clips (made with the Piper voices). Screen: OCR on a
fixed picture of an error, then the local answer. "cold" is the first chat after the model
was unloaded from memory (what you get when Vision was idle).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config import load_config, project_path  # noqa: E402

REQUESTS = {
    "chat": "Explain in two sentences what a hash map is.",
    "chat_fr": "Donne-moi trois idées de dîner rapide.",
    "code": "In local-agents, where does the router fall back to another model?",
    "web": "What is the latest stable version of Python?",
}
SPOKEN = {
    "en": "Vision, what is on my calendar tomorrow morning?",
    "fr": "Vision, rappelle-moi d'appeler le médecin demain à dix heures.",
}
# made-up notes, shaped like real ones (Vision picks the 6 closest to each message, so the
# prompt changes from one request to the next, as it does in real use)
MEMORIES = [
    ("profile", "The user is learning Rust in the evenings."),
    ("profile", "The user prefers short answers with examples."),
    ("profile", "The user works on a Python project called local-agents."),
    ("profile", "The user likes cooking Italian food."),
    ("profile", "The user runs every Saturday morning."),
    ("profile", "The user uses Windows 11 and VS Code."),
    ("profile", "The user speaks English and French."),
    ("episode", "On 2026-12-01 the user set up a daily briefing at 08:00."),
]
SCREEN_TEXT = """Traceback (most recent call last):
  File "app.py", line 12, in <module>
    total = sum(prices) / len(prices)
ZeroDivisionError: division by zero"""


def unload() -> None:
    model = load_config()["models"]["default"]
    subprocess.run(["ollama", "stop", model], capture_output=True)
    time.sleep(2)


async def one(vision, store, text: str, screen: dict | None = None) -> dict:
    calls: list[dict] = []
    chat = vision.router.chat

    async def counted(*a, **kw):
        res = await chat(*a, **kw)
        calls.append({"profile": kw.get("profile"), "prompt": res.tokens_in,
                      "out": res.tokens_out, "seconds": round(res.seconds, 2)})  # fmt: skip
        return res

    vision.router.chat = counted
    answered: list[float] = []
    start = time.perf_counter()

    async def emit(ev: dict) -> None:
        if ev.get("type") == "answer":
            answered.append(time.perf_counter() - start)

    cid = store.create_conversation("timing")["id"]
    try:
        result = await vision.handle(cid, text, emit, screen=screen)
    finally:
        vision.router.chat = chat
    total = time.perf_counter() - start
    return {"answer": round(answered[0] if answered else total, 2), "total": round(total, 2),
            "calls": calls, "reply": result["answer"][:300]}  # fmt: skip


def screen_case() -> tuple[dict, float]:
    from PIL import Image, ImageDraw, ImageFont

    from core import screen

    img = Image.new("RGB", (900, 160), "white")
    font = ImageFont.truetype("consola.ttf", 18) if sys.platform == "win32" else None
    ImageDraw.Draw(img).multiline_text((10, 10), SCREEN_TEXT, fill="black", font=font)
    reader = screen.Reader()
    reader.lines(img)  # load the OCR model once: loading is not what is timed
    start = time.perf_counter()
    lines = reader.lines(img)
    return {"text": "\n".join(lines), "title": "Terminal"}, time.perf_counter() - start


def voice_case(runs: int) -> dict:
    from core.voice import Speaker, Transcriber

    speaker, stt = Speaker(), Transcriber()
    out = {}
    for lang, text in SPOKEN.items():
        wav = speaker.wav(text, lang)
        stt.transcribe(wav)  # load Whisper once
        secs, heard = [], ""
        for _ in range(runs):
            t = time.perf_counter()
            heard, _ = stt.transcribe(wav)
            secs.append(time.perf_counter() - t)
        t = time.perf_counter()
        speaker.synthesize("Here is the first sentence of an answer.", lang)
        out[f"voice_{lang}"] = {"answer": round(statistics.median(secs), 2), "heard": heard,
                                "first_word": round(time.perf_counter() - t, 2)}  # fmt: skip
    return out


def ollama_ps() -> str:
    return subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout.strip()


async def main(label: str, runs: int, skip: set[str]) -> None:
    from core.memory import MemoryStore
    from core.orchestrator import Vision

    tmp = Path(tempfile.mkdtemp(prefix="vision-timing-"))
    store = MemoryStore(base_dir=tmp)
    for kind, content in MEMORIES:
        store.add_memory(kind, content, "user")
    vision = Vision(store)
    report: dict = {"label": label, "date": time.strftime("%Y-%m-%d %H:%M"), "runs": runs}

    unload()
    report["cold"] = await one(vision, store, REQUESTS["chat"])
    report["gpu"] = ollama_ps()
    print("cold", report["cold"]["answer"], "s\n" + report["gpu"])
    if hasattr(vision, "warm_up"):  # Phase 14: the chat box got focus, then you type ~10 s
        unload()
        start = time.perf_counter()
        await vision.warm_up()
        report["warm_up_seconds"] = round(time.perf_counter() - start, 2)
        vision._warmed = -60.0
        report["cold_warmed"] = await one(vision, store, REQUESTS["chat"])
        print(
            f"warm-up {report['warm_up_seconds']} s, then chat {report['cold_warmed']['answer']} s"
        )
    cases = {k: v for k, v in REQUESTS.items() if k not in skip}
    if "screen" not in skip:
        seen, ocr = screen_case()
        report["ocr_seconds"] = round(ocr, 2)
    for name, text in cases.items():
        n = 1 if name == "web" else runs  # web pages change and search engines rate-limit
        res = [await one(vision, store, text) for _ in range(n)]
        report[name] = {**res[-1], "answer": statistics.median(r["answer"] for r in res),
                        "total": statistics.median(r["total"] for r in res),
                        "all": [r["answer"] for r in res]}  # fmt: skip
        r = report[name]
        print(f"{name:8} answer {r['answer']:6.1f} s  total {r['total']:6.1f} s  "
              f"calls {len(r['calls'])}")  # fmt: skip
    if "screen" not in skip:
        res = [await one(vision, store, "What's wrong here?", seen) for _ in range(runs)]
        report["screen"] = {**res[-1], "answer": statistics.median(r["answer"] for r in res),
                            "ocr": report["ocr_seconds"]}  # fmt: skip
        print(f"screen   answer {report['screen']['answer']:6.1f} s (+ OCR {ocr:.1f} s)")
    if "voice" not in skip:
        report.update(voice_case(runs))
        for lang in SPOKEN:
            v = report[f"voice_{lang}"]
            print(f"voice_{lang} transcribe {v['answer']} s, first word {v['first_word']} s: "
                  f"{v['heard']!r}")  # fmt: skip
    out = project_path("memory/timings") / f"{label}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("Saved", out)
    store.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("label")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--skip", nargs="*", default=[])
    a = p.parse_args()
    asyncio.run(main(a.label, a.runs, set(a.skip)))
