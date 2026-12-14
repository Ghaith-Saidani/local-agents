# Fix: false wake-word triggers

**Problem:** on 12 December at 01:01 and 12:59, talk in the room started a chat. Vision
recorded it, Whisper took 27 s to write it ("Let's go, it's gonna be cold I'm out of
breath"…), and it was asked as a question. Neither sentence starts with "Vision".

**Why:** the wake word is decided by the small Vosk models on a *partial* result (what they
guess while you are still speaking). A partial can briefly read "vision" in room noise.
After that, nothing checked that Whisper, which is much better, also heard "Vision":
`strip_wake_word` only removed the word *if* it was there.

## What changed

![the new check](img/fix-wake-word.svg)

1. **A second check, after Whisper** (`after_wake_word` in `core/voice.py`). When the
   wake word started the recording, Whisper's text must have "Vision" (or "Visions",
   "Vizion") **within its first three words**. Not only the first word, because the
   recording keeps the 1.5 s *before* the wake word, which can hold the end of what was said
   just before, or "Hey Vision". "Television" and "division" don't count (whole word only).
2. **No "Vision": dropped quietly.** No chat, no answer, nothing spoken. Only a
   `voice_wake_ignored` event with the text's **length** is logged, never the text (it is
   room talk).
3. **Unchanged:** the hotkey (Ctrl+Alt+V), the screen helper (Ctrl+Alt+S) and quiz
   follow-ups don't need the wake word, so they never go through this check.

**Not done:** waiting for a "stable" Vosk partial before beeping. Without recordings of the
false hits I can't show it cuts them without missing real calls, and the check above
already stops the chat. The beep and Whisper's time still happen on a false hit.

## Checks

| Check | Result |
|---|---|
| New offline tests (`tests/test_voice_phone.py`): room talk after a wake trigger → nothing asked, only the length logged; "Vision, …" → asked; hotkey / quiz → asked | pass |
| `pytest -q` | 305 passed |
| `ruff check .` | clean |
| Real Vosk + Whisper on Piper speech (no mic, `ask` stubbed): "Vision, what time is it?", "Vision, quelle heure est-il ?", "Hey Vision, what's the weather tomorrow?" | asked |
| Same, two room-talk sentences like 12 Dec, and "La télévision est allumée…", pushed through as if Vosk had fired | dropped (`voice_wake_ignored`, length 48 / 59 / 40) |
| Live with the mic, tray restarted (14 Dec): "Vision, what time is it?" and plain talk | answered; plain talk ignored (Vosk did not fire, so no `voice_wake_ignored` yet) |

The wake word tests noted in `config.yaml` (7/7) are about Vosk, which this fix doesn't
change.
