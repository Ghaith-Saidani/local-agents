"""Voice text handling, utterance recording, and phone pushes (offline: no microphone,
models or network)."""

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from core import phone
from core.approvals import ApprovalManager
from core.voice import (
    CHUNK,
    Utterance,
    after_wake_word,
    decode,
    speak_parts,
    speakable,
    strip_wake_word,
)


def test_speakable_removes_links_citations_and_markdown():
    answer = (
        "**Antonelli** won the Qatar GP [1]. He started from pole [2]! "
        "Third sentence here.\n\nSources:\n[1] Yahoo — https://sports.yahoo.com/x"
    )
    assert speakable(answer) == "Antonelli won the Qatar GP. He started from pole!"
    full = speakable(answer, short=False)
    assert "Third sentence" in full and "http" not in full and "Sources" not in full
    # each line ends like a sentence, so list items and headings get a pause
    assert speakable("Steps\n- item one\n- item two", short=False) == "Steps. item one. item two."


def test_full_answers_are_spoken_in_sentence_parts():
    answer = "Short. " + " ".join(f"Sentence number {i} is long enough here." for i in range(12))
    parts = speak_parts(speakable(answer, short=False))
    assert len(parts) == 12  # nothing is cut: every sentence is said
    assert parts[0].startswith("Short. Sentence number 0")  # a very short one joins the next
    assert parts[-1] == "Sentence number 11 is long enough here."
    assert speak_parts("") == []


class FakeSoundDevice:
    def __init__(self):
        self.played: list[int] = []

    def play(self, audio, rate):
        self.played.append(len(audio))

    def wait(self):
        pass

    def stop(self):
        pass


def test_speaker_says_every_part_and_stops_when_asked(monkeypatch):
    import sys
    import threading

    from core.voice import Speaker

    sd = FakeSoundDevice()
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    speaker = Speaker.__new__(Speaker)
    stop = threading.Event()
    voiced: list[str] = []

    def synthesize(text, lang):
        voiced.append(text)
        if len(voiced) == 2:
            stop.set()  # the hotkey is pressed while the second sentence is voiced
        return np.ones(len(text), dtype=np.int16), 22_050

    speaker.synthesize = synthesize
    text = "First sentence is here and long. Second one is also long enough. Third one, too!"
    speaker.say(text, "en")
    assert len(sd.played) == 3
    sd.played.clear()
    voiced.clear()
    stop.clear()
    speaker.say(text, "en", stop=stop)
    assert sd.played == [len("First sentence is here and long.")]


def test_voice_settings_accept_a_path_or_a_speaker():
    from core.voice import voice_settings

    simple = voice_settings("piper/en_GB-alan-medium.onnx")
    assert simple["path"].name == "en_GB-alan-medium.onnx" and simple["speaker"] is None
    multi = voice_settings({"model": "piper/fr_FR-upmc-medium.onnx", "speaker": 0, "speed": 1.15})
    assert multi["speaker"] == 0 and multi["speed"] == 1.15


def test_wake_word_is_removed_from_the_question():
    assert strip_wake_word("Vision, quel temps fait-il ?") == "quel temps fait-il ?"
    assert strip_wake_word("visions what's on today") == "what's on today"
    assert strip_wake_word("Television is on") == "Television is on"  # not the wake word


def test_browser_audio_is_decoded_to_16k_mono():
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:  # 0.5 s of 44.1 kHz stereo, like a phone might send
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44_100)
        w.writeframes(np.zeros(44_100, dtype=np.int16).tobytes())
    audio = decode(buf.getvalue())
    assert audio.dtype == np.int16 and abs(len(audio) - 8000) < 200


def tone(level: float, chunks: int = 1) -> list[np.ndarray]:
    return [np.full(CHUNK, level, dtype=np.int16) for _ in range(chunks)]


def test_utterance_ends_after_silence():
    utt = Utterance(noise=50, silence_s=0.3, max_s=15, preroll=[])
    assert not any(utt.add(c) for c in tone(2000, 5))  # speaking
    done = [utt.add(c) for c in tone(10, 3)]  # 0.3 s of quiet
    assert done == [False, False, True]
    assert len(utt.audio()) == 8 * CHUNK


def test_utterance_gives_up_when_nobody_speaks_and_caps_length():
    quiet = Utterance(noise=50, silence_s=0.3, max_s=15, preroll=[])
    steps = [quiet.add(c) for c in tone(10, 50)]
    assert steps.index(True) == 49  # 5 s without speech
    long = Utterance(noise=50, silence_s=0.3, max_s=1, preroll=[])
    assert [long.add(c) for c in tone(3000, 10)][-1] is True  # 1 s maximum


@pytest.fixture
def pushes(monkeypatch):
    """Capture pushes instead of sending them (and run them inline)."""
    sent = []
    monkeypatch.setenv("NTFY_TOPIC", "vision-test-topic")
    monkeypatch.setattr(phone.PhonePush, "_post", lambda self, body: sent.append(body))

    class Inline:
        def __init__(self, target, args=(), daemon=None):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    monkeypatch.setattr(phone.threading, "Thread", Inline)
    return sent


def test_approval_push_has_buttons_that_call_the_pc_and_no_details(pushes):
    p = phone.PhonePush()
    p.url = "https://my-pc.tail1234.ts.net"
    p.approval({"id": "abc123", "tool": "organize_folder", "tier": 2, "agent": "operator"})
    body = pushes[-1]
    assert body["topic"] == "vision-test-topic"
    labels = {a["label"]: a for a in body["actions"]}
    assert labels["Approve"]["url"] == "https://my-pc.tail1234.ts.net/api/approvals/abc123"
    assert labels["Approve"]["body"] == '{"approved": true}'
    assert labels["Deny"]["body"] == '{"approved": false}'
    # only the tool's name: its arguments (paths, texts...) are never given to the push
    assert body["message"] == (
        "operator wants to run organize_folder (tier 2). Details are in the dashboard."
    )


def test_without_tailscale_the_push_has_no_buttons(pushes):
    p = phone.PhonePush()
    p.url = ""
    p.approval({"id": "x", "tool": "push_code", "tier": 3, "agent": "vision"})
    assert "actions" not in pushes[-1]


def test_notification_details_can_be_hidden(pushes):
    p = phone.PhonePush()
    p.details = False
    p.notification({"title": "⏰ Bank", "body": "call the bank about the loan"})
    assert "loan" not in pushes[-1]["message"]


def test_no_topic_no_push(monkeypatch):
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    sent = []
    monkeypatch.setattr(phone.PhonePush, "_post", lambda self, body: sent.append(body))
    phone.PhonePush().send("t", "m")
    assert sent == []


def test_approval_requests_reach_listeners(store):
    approvals = ApprovalManager(store, timeout=0.05)
    seen = []
    approvals.listeners.append(seen.append)

    async def no_emit(e):
        return None

    ok = asyncio.run(
        approvals.request(
            tool="push_code", args={}, tier=3, agent="vision", conversation_id=None, emit=no_emit
        )
    )
    assert not ok  # unanswered -> denied
    assert seen[0]["tool"] == "push_code" and seen[0]["tier"] == 3


def test_tailscale_missing_is_reported(monkeypatch):
    monkeypatch.setattr(phone, "tailscale_exe", lambda: None)
    assert phone.tailscale_status() == {"installed": False, "online": False, "url": ""}


class FakeWhisper:
    """Guesses the top language of `probs`; writes `texts[lang]` with `confidence[lang]`."""

    def __init__(self, probs, texts, confidence):
        self.probs, self.texts, self.confidence = probs, texts, confidence
        self.languages: list[str | None] = []

    def transcribe(self, audio, language=None, **kwargs):
        self.languages.append(language)
        guess, p = max(self.probs.items(), key=lambda kv: kv[1])
        lang = language or guess
        seg = SimpleNamespace(
            text=self.texts.get(lang, "?"), avg_logprob=self.confidence.get(lang, -2)
        )
        return iter([seg]), SimpleNamespace(language=guess, language_probability=p)


def transcriber_with(model):
    import threading

    from core.voice import Transcriber

    t = Transcriber.__new__(Transcriber)
    t.hints, t._model, t._lock = "Vision", model, threading.Lock()
    return t


def test_english_with_an_accent_is_not_written_in_another_language():
    # Whisper guessed Arabic, then French: both are tried only as English or French,
    # and the version Whisper is more confident about wins
    model = FakeWhisper(
        {"ar": 0.6, "fr": 0.3, "en": 0.1},
        {"en": "Explain how a rainbow forms", "fr": "Explainvez-vous à une belle forme."},
        {"en": -0.5, "fr": -1.2},
    )
    assert transcriber_with(model).transcribe(np.zeros(16_000, dtype=np.float32)) == (
        "Explain how a rainbow forms",
        "en",
    )
    assert model.languages == [None, "en", "fr"]  # the Arabic guess is never written


def test_a_clear_language_is_written_once():
    model = FakeWhisper({"fr": 0.99, "en": 0.01}, {"fr": "Bonjour"}, {"fr": -0.2})
    assert transcriber_with(model).transcribe(np.zeros(16_000, dtype=np.float32)) == (
        "Bonjour",
        "fr",
    )
    assert model.languages == [None]  # one pass, as before


def test_emojis_are_not_read_aloud():
    answer = "Hello, Ghaith! 😊 Great job 👍🏽✅\n- Rain 🌧️ tomorrow, 5 °C ❤️"
    assert speakable(answer, short=False) == "Hello, Ghaith! Great job. Rain tomorrow, 5 °C."


def test_whisper_must_hear_the_wake_word_after_a_wake_trigger():
    assert after_wake_word("Vision, what time is it?") == "what time is it?"
    assert after_wake_word("Visions quelle heure est-il ?") == "quelle heure est-il ?"
    assert after_wake_word("Vizion. What's on today") == "What's on today"
    assert after_wake_word("Hey Vision, what time is it?") == "what time is it?"
    assert after_wake_word("Vision") == ""  # the word alone: Vision answers "Yes?"
    assert after_wake_word("Let's go, it's gonna be cold I'm out of breath") is None
    assert after_wake_word("You know the room? It seemed like a pick up game") is None
    assert after_wake_word("Television is on") is None
    assert after_wake_word("C'est une division par zéro") is None
    assert after_wake_word("") is None


class SaidText:
    def __init__(self, text, lang="en"):
        self.text, self.lang = text, lang

    def transcribe(self, audio):
        return self.text, self.lang


def voice_with(text, monkeypatch):
    from core import voice

    events, asked = [], []
    monkeypatch.setattr(voice, "log_event", lambda kind, **data: events.append((kind, data)))
    speaker = SimpleNamespace(said=[])
    speaker.say = lambda text, lang, stop=None: speaker.said.append(text)
    va = voice.VoiceAssistant(
        lambda q: asked.append(q) or "It is noon.", transcriber=SaidText(text), speaker=speaker
    )
    return va, asked, events, speaker


def test_room_talk_after_a_wake_trigger_is_dropped_quietly(monkeypatch):
    talk = "Let's go, it's gonna be cold I'm out of breath"
    va, asked, events, speaker = voice_with(talk, monkeypatch)
    assert va._handle(np.zeros(CHUNK, np.int16), woke=True) is False
    assert asked == [] and speaker.said == []
    assert events == [("voice_wake_ignored", {"length": len(talk)})]  # never the text


def test_a_real_wake_call_is_asked(monkeypatch):
    va, asked, _, speaker = voice_with("Vision, what time is it?", monkeypatch)
    assert va._handle(np.zeros(CHUNK, np.int16), woke=True) is True
    assert asked == ["what time is it?"] and speaker.said == ["It is noon."]


def test_hotkey_and_quiz_answers_need_no_wake_word(monkeypatch):
    va, asked, events, _ = voice_with("what time is it?", monkeypatch)
    assert va._handle(np.zeros(CHUNK, np.int16)) is True  # hotkey / follow-up: woke=False
    assert asked == ["what time is it?"]
    assert not [e for e in events if e[0] == "voice_wake_ignored"]
