"""Voice: talk to Vision on the PC (hotkey or "Vision, ...") and hear short answers.

Everything runs on this PC:
    wake word   Vosk, two small models (English + French), full vocabulary, so that
                "television" or "division" are heard as themselves; it triggers only when
                "Vision" is the FIRST word of what you say
    speech      faster-whisper "small" on the CPU (int8), French or English
    answers     Piper voices chosen by the language of the answer (core/language.py):
                English -> Alan, French -> Jessica

The Transcriber and Speaker are also used by the dashboard's microphone button (and so
from the phone): audio is recorded in the browser and sent to this PC, never elsewhere.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from io import BytesIO
from pathlib import Path

import numpy as np

from .config import load_config, project_path, weather_cities
from .language import language_of, requested_language
from .logger import log_event

RATE = 16_000  # Hz, mono int16: what Vosk and Whisper expect
CHUNK = 1_600  # 0.1 s
WAKE = re.compile(r"^\W*(vision|visions)\b[\s,.!?:]*", re.IGNORECASE)


def models_dir() -> Path:
    return project_path(load_config()["paths"].get("models_dir", "models"))


# ---------- text for speaking ----------

_MD = [
    (re.compile(r"\n\s*(sources?|références?)\s*:.*", re.IGNORECASE | re.DOTALL), ""),
    (re.compile(r"https?://\S+"), ""),
    (re.compile(r"\s*\[\d+\]"), ""),
    (re.compile(r"`{1,3}[^`]*`{1,3}"), ""),
    (re.compile(r"[*_#>|]+"), ""),
    (re.compile(r"^\s*[-•]\s*", re.MULTILINE), ""),
]


def speakable(text: str, short: bool = True, limit: int = 300) -> str:
    """Plain sentences without links, citations or markdown; the first two if short."""
    for pattern, repl in _MD:
        text = pattern.sub(repl, text)
    text = re.sub(r"\s+", " ", text).strip()
    if not short:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    out = ""
    for s in sentences[:2]:
        if out and len(out) + len(s) > limit:
            break
        out = f"{out} {s}".strip()
    return out[:limit]


def strip_wake_word(text: str) -> str:
    return WAKE.sub("", text, count=1).strip()


# ---------- speech to text ----------


def decode(data: bytes) -> np.ndarray:
    """Any audio file the browser records (webm, ogg, mp4, wav) -> 16 kHz mono int16.
    (Decoded with PyAV directly: faster-whisper's helper broke with newer PyAV.)"""
    import av

    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    parts = []
    with av.open(BytesIO(data)) as container:
        for frame in container.decode(audio=0):
            parts += [f.to_ndarray().reshape(-1) for f in resampler.resample(frame)]
        parts += [f.to_ndarray().reshape(-1) for f in resampler.resample(None)]
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.int16)


class Transcriber:
    """Whisper, loaded on first use (~10 s, ~500 MB of memory)."""

    def __init__(self):
        cfg = load_config()["voice"]
        self.path = models_dir() / cfg.get("whisper_model", "whisper-small")
        self.hints = ", ".join([cfg.get("hints") or "Vision", *weather_cities()])
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(str(self.path), device="cpu", compute_type="int8")
        return self._model

    def transcribe(self, audio) -> tuple[str, str]:
        """audio: int16/float32 samples at 16 kHz, or an audio file (bytes or path).
        Returns (text, "fr" | "en")."""
        model = self._load()
        if isinstance(audio, bytes | bytearray):
            audio = decode(bytes(audio))
        if isinstance(audio, np.ndarray) and audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768
        start = time.perf_counter()
        segments, info = model.transcribe(
            audio, beam_size=1, vad_filter=True, initial_prompt=self.hints
        )
        text = " ".join(s.text.strip() for s in segments).strip()
        lang = info.language
        if lang not in ("fr", "en"):  # we only speak these two: take the likelier one
            probs = dict(info.all_language_probs or [])
            lang = "fr" if probs.get("fr", 0) >= probs.get("en", 0) else "en"
        log_event("voice_transcribe", seconds=round(time.perf_counter() - start, 1), lang=lang)
        return text, lang


# ---------- text to speech ----------


def voice_settings(value: str | dict) -> dict:
    """A voice in config.yaml: a model path, or {model, speaker, speed} for multi-speaker
    models (e.g. Jessica in fr_FR-upmc) or a slower pace."""
    v = {"model": value} if isinstance(value, str) else dict(value)
    return {"path": models_dir() / v["model"], "speaker": v.get("speaker"),
            "speed": float(v.get("speed", 1.0))}  # fmt: skip


class Speaker:
    def __init__(self):
        voices = load_config()["voice"].get("voices") or {}
        self.voices = {lang: voice_settings(v) for lang, v in voices.items()}
        self._loaded: dict = {}
        self._lock = threading.Lock()

    @property
    def paths(self) -> dict:
        return {lang: v["path"] for lang, v in self.voices.items()}

    def _voice(self, lang: str):
        lang = lang if lang in self.voices else next(iter(self.voices))
        with self._lock:
            if lang not in self._loaded:
                from piper import PiperVoice

                self._loaded[lang] = PiperVoice.load(str(self.voices[lang]["path"]))
        return self._loaded[lang], self.voices[lang]

    def synthesize(self, text: str, lang: str) -> tuple[np.ndarray, int]:
        from piper import SynthesisConfig

        voice, v = self._voice(lang)
        config = SynthesisConfig(speaker_id=v["speaker"], length_scale=v["speed"])
        chunks = list(voice.synthesize(text, syn_config=config))
        if not chunks:
            return np.zeros(0, dtype=np.int16), RATE
        return np.concatenate([c.audio_int16_array for c in chunks]), chunks[0].sample_rate

    def wav(self, text: str, lang: str) -> bytes:
        import wave

        audio, rate = self.synthesize(text, lang)
        buf = BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(audio.tobytes())
        return buf.getvalue()

    def say(self, text: str, lang: str) -> None:
        import sounddevice as sd

        audio, rate = self.synthesize(text, lang)
        if len(audio):
            sd.play(audio, rate)
            sd.wait()


# ---------- wake word ----------


class WakeWord:
    """Feeds 16 kHz audio to the Vosk models; True when an utterance starts with 'Vision'."""

    def __init__(self, model_dirs: list[Path]):
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)
        self.recognizers = [KaldiRecognizer(Model(str(d)), RATE) for d in model_dirs]

    def feed(self, chunk: bytes) -> bool:
        hit = False
        for rec in self.recognizers:
            if rec.AcceptWaveform(chunk):
                text = json.loads(rec.Result()).get("text", "")
            else:
                text = json.loads(rec.PartialResult()).get("partial", "")
            if WAKE.match(text):
                hit = True
        if hit:
            self.reset()
        return hit

    def reset(self) -> None:
        for rec in self.recognizers:
            rec.Reset()


# ---------- recording an utterance ----------


def rms(chunk: np.ndarray) -> float:
    return float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) if len(chunk) else 0.0


class Utterance:
    """Collects audio after a trigger until the speaker stops (energy-based)."""

    def __init__(self, noise: float, silence_s: float, max_s: float, preroll: list[np.ndarray]):
        self.threshold = max(noise * 3, 250.0)
        self.chunks = list(preroll)
        self.silence_needed = int(silence_s * RATE / CHUNK)
        self.max_chunks = int(max_s * RATE / CHUNK)
        self.wait_chunks = int(5 * RATE / CHUNK)  # give up if nobody speaks within 5 s
        self.heard = any(rms(c) > self.threshold for c in preroll)
        self.quiet = 0
        self.count = 0

    def add(self, chunk: np.ndarray) -> bool:
        """Returns True when the utterance is complete."""
        self.chunks.append(chunk)
        self.count += 1
        if rms(chunk) > self.threshold:
            self.heard, self.quiet = True, 0
        else:
            self.quiet += 1
        if self.count >= self.max_chunks:
            return True
        if not self.heard:
            return self.count >= self.wait_chunks
        return self.quiet >= self.silence_needed

    def audio(self) -> np.ndarray:
        return np.concatenate(self.chunks) if self.chunks else np.zeros(0, dtype=np.int16)


def beep(freq: float = 880, seconds: float = 0.12) -> None:
    import sounddevice as sd

    t = np.linspace(0, seconds, int(22_050 * seconds), endpoint=False)
    tone = (0.25 * np.sin(2 * np.pi * freq * t) * np.hanning(len(t))).astype(np.float32)
    sd.play(tone, 22_050)
    sd.wait()


# ---------- the assistant ----------

Ask = Callable[[str], str]  # question -> answer (the tray sends it to Vision's API)


class VoiceAssistant:
    """Listens in the background: hotkey or wake word -> record -> transcribe -> ask ->
    speak a short answer. `on_event(kind, data)` lets the tray show what happens."""

    def __init__(
        self,
        ask: Ask,
        on_event: Callable[[str, dict], None] | None = None,
        transcriber: Transcriber | None = None,
        speaker: Speaker | None = None,
    ):
        cfg = load_config()["voice"]
        self.cfg = cfg
        self.ask = ask
        self.on_event = on_event or (lambda kind, data: None)
        self.transcriber = transcriber or Transcriber()
        self.speaker = speaker or Speaker()
        self.state = "off"  # off | idle | recording | thinking | speaking
        self.wake_enabled = bool(cfg.get("wake_word", True))
        self._trigger = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hotkeys = None

    # ---------- control ----------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="vision-voice", daemon=True)
        self._thread.start()
        if self.cfg.get("hotkey"):
            from pynput import keyboard

            self._hotkeys = keyboard.GlobalHotKeys({self.cfg["hotkey"]: self.trigger})
            self._hotkeys.start()

    def stop(self) -> None:
        self._stop.set()
        if self._hotkeys:
            self._hotkeys.stop()
            self._hotkeys = None
        self.state = "off"

    def trigger(self) -> None:
        """Start listening now (hotkey, tray menu)."""
        self._trigger.set()

    def status(self) -> dict:
        return {
            "state": self.state,
            "hotkey": self.cfg.get("hotkey"),
            "wake_word": self.wake_enabled,
        }

    def _set(self, state: str, **data) -> None:
        self.state = state
        self.on_event(state, data)

    # ---------- main loop ----------
    def _run(self) -> None:
        import sounddevice as sd

        try:
            wake = (
                WakeWord([models_dir() / d for d in self.cfg.get("wake_models", [])])
                if self.wake_enabled
                else None
            )
        except Exception as e:  # missing models: hotkey only
            log_event("voice_wake_error", error=repr(e))
            wake = None
        preroll: deque[np.ndarray] = deque(maxlen=int(1.5 * RATE / CHUNK))
        levels: deque[float] = deque(maxlen=50)
        self._set("idle")
        with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=CHUNK) as mic:
            while not self._stop.is_set():
                chunk = mic.read(CHUNK)[0][:, 0].copy()
                preroll.append(chunk)
                levels.append(rms(chunk))
                woke = wake is not None and self.wake_enabled and wake.feed(chunk.tobytes())
                if not (woke or self._trigger.is_set()):
                    continue
                self._trigger.clear()
                noise = float(np.median(levels)) if levels else 100.0
                # the wake word is already in the pre-roll; a hotkey starts fresh
                utt = Utterance(
                    noise,
                    self.cfg.get("silence_seconds", 0.9),
                    self.cfg.get("max_record_seconds", 15),
                    list(preroll) if woke else [],
                )
                self._set("recording", wake=woke)
                beep()
                while not self._stop.is_set() and not utt.add(mic.read(CHUNK)[0][:, 0].copy()):
                    pass
                mic.stop()  # don't hear ourselves while thinking and speaking
                try:
                    self._handle(utt.audio())
                finally:
                    preroll.clear()
                    if wake:
                        wake.reset()
                    mic.start()
                    self._set("idle")

    def _handle(self, audio: np.ndarray) -> None:
        self._set("thinking")
        text, lang = self.transcriber.transcribe(audio)
        question = strip_wake_word(text)
        if len(question) < 2:
            self._set("speaking", text="")
            self.speaker.say("Oui ?" if lang == "fr" else "Yes?", lang)
            return
        self.on_event("heard", {"text": question, "lang": lang})
        try:
            answer = self.ask(question)
        except Exception as e:
            log_event("voice_ask_error", error=repr(e))
            answer = (
                "Je n'arrive pas à joindre Vision." if lang == "fr" else "I can't reach Vision."
            )
        self.on_event("answer", {"question": question, "answer": answer, "lang": lang})
        mode = self.cfg.get("speak", "short")
        if mode != "off":
            spoken = speakable(answer, short=mode == "short")
            self._set("speaking", text=spoken)
            if spoken:
                expected = requested_language(question) or lang
                self.speaker.say(spoken, language_of(spoken, default=expected))
