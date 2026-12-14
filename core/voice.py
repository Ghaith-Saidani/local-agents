"""Voice: talk to Vision on the PC (hotkey or "Vision, ...") and hear the answers.

Everything runs on this PC:
    wake word   Vosk, two small models (English + French), full vocabulary, so that
                "television" or "division" are heard as themselves; it triggers only when
                "Vision" is the FIRST word of what you say
    speech      faster-whisper "small" on the CPU (int8), French or English
    answers     Piper voices chosen by the language of the answer (core/language.py):
                English -> Alan, French -> Jessica

Screen helper (Phase 11, core/screen.py): Ctrl+Alt+S (active window), Ctrl+Alt+Shift+S
(whole screen) or "Vision, look at my screen": the screen is read while you ask; 3 s of
silence asks the default question; the short answer is spoken, the full one is in the
"Screen" conversation.

The Transcriber and Speaker are also used by the dashboard's microphone button (and so
from the phone): audio is recorded in the browser and sent to this PC, never elsewhere.
"""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import numpy as np

from . import screen
from .config import load_config, project_path, weather_cities
from .language import language_of, requested_language
from .logger import log_event

RATE = 16_000  # Hz, mono int16: what Vosk and Whisper expect
CHUNK = 1_600  # 0.1 s
SURE_LANGUAGE = 0.95  # below this, speech is written in both English and French
WAKE = re.compile(r"^\W*(vision|visions)\b[\s,.!?:]*", re.IGNORECASE)
# after a wake-word trigger, Whisper must also hear "Vision" (or a close spelling) within the
# first words: the 1.5 s pre-roll can start with the end of what was said just before
HEARD_WAKE = re.compile(r"^\W*(?:[\w']+\W+){0,2}?vi[sz]ions?\b[\s,.!?:]*", re.IGNORECASE)


def models_dir() -> Path:
    return project_path(load_config()["paths"].get("models_dir", "models"))


# ---------- text for speaking ----------

_MD = [
    (re.compile(r"\n\s*(sources?|références?)\s*:.*", re.IGNORECASE | re.DOTALL), ""),
    (re.compile(r"https?://\S+"), ""),
    (re.compile(r"\s*\[\d+\]"), ""),
    (re.compile(r"```.*?```", re.DOTALL), ""),  # code blocks are not read aloud...
    (re.compile(r"`([^`\n]*)`"), r"\1"),  # ...but an inline `name` is a word of the sentence
    (re.compile(r"[*_#>|]+"), ""),
    (re.compile(r"^\s*[-•]\s*", re.MULTILINE), ""),
]


def is_emoji(ch: str) -> bool:
    """Emojis and their joiners / skin tones (Piper would read their names); "°" stays."""
    return (unicodedata.category(ch) == "So" and ch != "°") or (
        ch in "‍️" or "\U0001f3fb" <= ch <= "\U0001f3ff"
    )


def speakable(text: str, short: bool = True, limit: int = 300) -> str:
    """Plain sentences without links, citations, markdown or emojis; the first two if
    short."""
    text = "".join(ch for ch in text if not is_emoji(ch))
    for pattern, repl in _MD:
        text = pattern.sub(repl, text)
    # each line ends like a sentence, so headings and list items get a pause
    lines = [line.strip() for line in text.splitlines()]
    text = " ".join(line if line[-1] in ".!?:;," else f"{line}." for line in lines if line)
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


def speak_parts(text: str, min_length: int = 20) -> list[str]:
    """The sentences to voice one after another (a very short one joins the next), so
    speech starts after the first sentence instead of after the whole answer."""
    parts: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        if parts and len(parts[-1]) < min_length:
            parts[-1] = f"{parts[-1]} {sentence}"
        elif sentence:
            parts.append(sentence)
    return parts


def strip_wake_word(text: str) -> str:
    return WAKE.sub("", text, count=1).strip()


def after_wake_word(text: str) -> str | None:
    """The question after "Vision" when Whisper heard the wake word, else None (room talk
    that the Vosk models mistook for "Vision")."""
    found = HEARD_WAKE.match(text)
    return text[found.end() :].strip() if found else None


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
        Returns (text, "fr" | "en").

        Whisper's own language guess is unreliable with an accent: English was written in
        Arabic, or "translated" into French. So it may only choose English or French, and
        when it is not sure, both are written and the one it is more confident about wins."""
        model = self._load()
        if isinstance(audio, bytes | bytearray):
            audio = decode(bytes(audio))
        if isinstance(audio, np.ndarray) and audio.dtype == np.int16:
            audio = audio.astype(np.float32) / 32768
        start = time.perf_counter()
        # Whisper guesses the language first; the text is only written when it is read
        segments, info = self._run(model, audio, None)
        sure = info.language in ("en", "fr") and info.language_probability >= SURE_LANGUAGE
        if sure:
            text, lang, _ = self._read(segments, info.language)
        else:
            tries = [self._read(self._run(model, audio, lang)[0], lang) for lang in ("en", "fr")]
            text, lang, _ = max(tries, key=lambda r: r[2])
            lang = language_of(text, default=lang)  # "fr" can win while writing English words
        log_event(
            "voice_transcribe",
            seconds=round(time.perf_counter() - start, 1),
            lang=lang,
            guess=f"{info.language} {info.language_probability:.2f}",
            both=not sure,
        )
        return text, lang

    def _run(self, model, audio, lang: str | None):
        return model.transcribe(
            audio, beam_size=1, vad_filter=True, language=lang, initial_prompt=self.hints
        )

    @staticmethod
    def _read(segments, lang: str) -> tuple[str, str, float]:
        """(text, language, Whisper's mean confidence in it)."""
        segments = list(segments)
        text = " ".join(s.text.strip() for s in segments).strip()
        confidence = (
            sum(s.avg_logprob for s in segments) / len(segments) if segments else float("-inf")
        )
        return text, lang, confidence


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

    def say(self, text: str, lang: str, stop: threading.Event | None = None) -> None:
        """Speak sentence by sentence: the next one is voiced while the current one plays.
        Setting `stop` (and calling sounddevice.stop) ends it early."""
        import sounddevice as sd

        for part in speak_parts(text):
            if stop and stop.is_set():
                break
            audio, rate = self.synthesize(part, lang)
            sd.wait()  # the previous sentence has finished
            if stop and stop.is_set():
                break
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

    def __init__(
        self,
        noise: float,
        silence_s: float,
        max_s: float,
        preroll: list[np.ndarray],
        wait_s: float = 5,
    ):
        self.threshold = max(noise * 3, 250.0)
        self.chunks = list(preroll)
        self.silence_needed = int(silence_s * RATE / CHUNK)
        self.max_chunks = int(max_s * RATE / CHUNK)
        self.wait_chunks = int(wait_s * RATE / CHUNK)  # give up if nobody speaks by then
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
AskScreen = Callable[[str, screen.Seen], str]  # question, screen text -> answer
FOLLOW_UPS = 30  # most answers heard in a row without the wake word (a quiz)


class VoiceAssistant:
    """Listens in the background: hotkey or wake word -> record -> transcribe -> ask ->
    speak the answer. `on_event(kind, data)` lets the tray show what happens.
    `keep_listening()`: True after an answer that waits for a reply (a quiz question): Vision
    then listens again right away, without the wake word."""

    def __init__(
        self,
        ask: Ask,
        on_event: Callable[[str, dict], None] | None = None,
        transcriber: Transcriber | None = None,
        speaker: Speaker | None = None,
        keep_listening: Callable[[], bool] | None = None,
        ask_screen: AskScreen | None = None,
    ):
        cfg = load_config()["voice"]
        self.cfg = cfg
        self.screen_cfg = screen.settings()
        self.ask_screen = ask_screen
        self._look: bool | None = None  # a screen look waiting: True = the whole screen
        self._reading = ThreadPoolExecutor(1, thread_name_prefix="vision-ocr")
        self.ask = ask
        self.on_event = on_event or (lambda kind, data: None)
        self.transcriber = transcriber or Transcriber()
        self.speaker = speaker or Speaker()
        self.keep_listening = keep_listening or (lambda: False)
        self.state = "off"  # off | idle | recording | thinking | speaking
        self.wake_enabled = bool(cfg.get("wake_word", True))
        self._trigger = threading.Event()
        self._hush = threading.Event()  # stop speaking now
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
        keys = self.hotkeys()
        if keys:
            from pynput import keyboard

            self._hotkeys = keyboard.GlobalHotKeys(keys)
            self._hotkeys.start()

    def hotkeys(self) -> dict[str, Callable[[], None]]:
        keys = {self.cfg["hotkey"]: self.trigger} if self.cfg.get("hotkey") else {}
        if self.ask_screen:
            for name, whole in (("hotkey_window", False), ("hotkey_screen", True)):
                if self.screen_cfg.get(name):
                    keys[self.screen_cfg[name]] = lambda whole=whole: self.look(whole)
        return keys

    def stop(self) -> None:
        self._stop.set()
        if self._hotkeys:
            self._hotkeys.stop()
            self._hotkeys = None
        self.state = "off"

    def trigger(self) -> None:
        """Start listening now (hotkey, tray menu); while Vision speaks, stop speaking."""
        if self.state == "speaking":
            import sounddevice as sd

            self._hush.set()
            sd.stop()
            return
        self._trigger.set()

    def look(self, whole: bool = False) -> None:
        """Ask about the screen (hotkey, tray menu). Ctrl+Alt+Shift+S also fires the
        Ctrl+Alt+S hotkey (pynput ignores the extra Shift): the whole screen then wins."""
        if self.state != "idle" or not self.ask_screen:
            return
        self._look = bool(self._look) or whole
        self._trigger.set()

    def status(self) -> dict:
        return {
            "state": self.state,
            "hotkey": self.cfg.get("hotkey"),
            "wake_word": self.wake_enabled,
            "screen_hotkeys": [self.screen_cfg.get(k) for k in ("hotkey_window", "hotkey_screen")]
            if self.ask_screen
            else [],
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
                look, self._look = self._look, None
                noise = float(np.median(levels)) if levels else 100.0
                try:
                    if look is not None:
                        self._screen(mic, noise, look)
                        continue  # (the finally below still runs)
                    # the wake word is already in the pre-roll; a hotkey starts fresh
                    self._listen(mic, noise, list(preroll) if woke else [], woke)
                    # a quiz waits for the answer: listen again, no wake word needed
                    for _ in range(FOLLOW_UPS):
                        if not self.keep_listening() or self._stop.is_set():
                            break
                        mic.start()
                        if not self._listen(mic, noise, [], False, follow_up=True):
                            self.ask("stop")  # nobody answered: end the quiz quietly
                            break
                finally:
                    preroll.clear()
                    if wake:
                        wake.reset()
                    mic.start()
                    self._set("idle")

    def _record(
        self, mic, noise: float, preroll: list[np.ndarray], woke: bool, wait_s: float = 5
    ) -> Utterance:
        """Beep, then record until the speaker stops (or nobody spoke within wait_s)."""
        utt = Utterance(
            noise,
            self.cfg.get("silence_seconds", 0.9),
            self.cfg.get("max_record_seconds", 15),
            preroll,
            wait_s,
        )
        self._set("recording", wake=woke)
        beep()
        while not self._stop.is_set() and not utt.add(mic.read(CHUNK)[0][:, 0].copy()):
            pass
        mic.stop()  # don't hear ourselves while thinking and speaking
        return utt

    def _listen(
        self, mic, noise: float, preroll: list[np.ndarray], woke: bool, follow_up: bool = False
    ) -> bool:
        """Record one utterance and handle it; False when nothing was said."""
        utt = self._record(mic, noise, preroll, woke)
        if follow_up and not utt.heard:
            return False
        return self._handle(utt.audio(), woke)

    # ---------- screen helper ----------
    def see(self, whole: bool) -> Future:
        """Start reading the screen now (the window in front at the moment of asking);
        the text is ready by the time the question has been said."""
        return self._reading.submit(screen.look, whole)

    def _screen(self, mic, noise: float, whole: bool) -> None:
        seen = self.see(whole)
        utt = self._record(mic, noise, [], False, self.screen_cfg.get("wait_seconds", 3))
        self._set("thinking")
        question, lang = "", None
        if utt.heard:
            text, lang = self.transcriber.transcribe(utt.audio())
            question = strip_wake_word(text)
        self.answer_screen(question, lang, seen.result())

    def answer_screen(self, question: str, lang: str | None, seen: screen.Seen) -> str:
        """Ask Vision about what was read on screen and speak a short answer. Also the
        entry point for tests that pass the question as text."""
        self._set("thinking")
        if seen.blocked:
            answer = (
                "Je ne regarde pas cette fenêtre (liste never)."
                if lang == "fr"
                else "I don't look at that window: it is on your never-capture list."
            )
        elif not seen.text:
            answer = (
                "Je ne vois aucun texte à lire." if lang == "fr" else "I can't read any text there."
            )
        else:
            question = question or screen.default_question(seen.text, lang)
            lang = lang or language_of(question)
            self.on_event("heard", {"text": question, "lang": lang, "screen": True})
            try:
                answer = self.ask_screen(question, seen)
            except Exception as e:
                log_event("screen_ask_error", error=repr(e))
                answer = (
                    "Je n'arrive pas à joindre Vision." if lang == "fr" else "I can't reach Vision."
                )
            self.on_event("answer", {"question": question, "answer": answer, "lang": lang})
        log_event(
            "screen_look",
            seconds=seen.seconds,
            lines=seen.lines,
            app=seen.window.app,
            blocked=seen.blocked,
        )
        self._speak(answer, question, lang or "en", self.screen_cfg.get("speak", "short"))
        return answer

    def _handle(self, audio: np.ndarray, woke: bool = False) -> bool:
        """Transcribe, ask, speak; False when no words were heard. After a wake-word
        trigger, speech without "Vision" is dropped quietly (only its length is logged)."""
        self._set("thinking")
        text, lang = self.transcriber.transcribe(audio)
        question = after_wake_word(text) if woke else strip_wake_word(text)
        if question is None:
            log_event("voice_wake_ignored", length=len(text))
            return False
        if len(question) < 2:
            self._set("speaking", text="")
            self.speaker.say("Oui ?" if lang == "fr" else "Yes?", lang)
            return False
        about_screen = screen.look_request(question)
        if about_screen is not None and self.ask_screen:  # "Vision, look at my screen, ..."
            self.answer_screen(about_screen, lang, screen.look(False))
            return True
        self.on_event("heard", {"text": question, "lang": lang})
        try:
            answer = self.ask(question)
        except Exception as e:
            log_event("voice_ask_error", error=repr(e))
            answer = (
                "Je n'arrive pas à joindre Vision." if lang == "fr" else "I can't reach Vision."
            )
        self.on_event("answer", {"question": question, "answer": answer, "lang": lang})
        self._speak(answer, question, lang, self.cfg.get("speak", "full"))
        return True

    def _speak(self, answer: str, question: str, lang: str, mode: str) -> None:
        if mode != "off":
            spoken = speakable(answer, short=mode == "short")
            self._hush.clear()
            self._set("speaking", text=spoken)
            if spoken:
                expected = requested_language(question) or lang
                voice = language_of(spoken, default=expected)  # one voice for the whole answer
                self.speaker.say(spoken, voice, stop=self._hush)
