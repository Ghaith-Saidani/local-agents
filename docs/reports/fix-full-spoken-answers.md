# Fix: Vision speaks the whole answer (and hears English as English)

**Problem you saw:** when you talk to Vision, it says one or two sentences of the answer and
then stops. It never speaks the full answer.

## Why it happened

It was not a crash. In Phase 5 we chose "short spoken answers", and two places applied it:

| Where | What cut the answer |
|---|---|
| PC voice (Ctrl+Alt+V or "Vision, ...") | `config.yaml` had `speak: short` |
| Dashboard / phone mic button | `/api/voice/speak` used `full=false` unless told otherwise |

Both called `speakable(short=True)`, which keeps **the first two sentences, at most 300
characters**. On a typical answer, that is about 5 seconds out of 29.

## What you chose

| Question | Choice |
|---|---|
| Where to fix | both: PC voice and dashboard / phone |
| Long answers | the whole answer, **sentence by sentence** (speech starts after the first sentence) |
| Interrupting | yes: the hotkey stops it on the PC; the mic button (shown as ■) stops it on the dashboard |

## What changed

![before and after](img/voice-full-answers.svg)

1. **The whole answer is spoken.** `speak: full` is the new setting (`short` and `off`
   still exist). Links, `[1]` citations, markdown and the "Sources" list are still left out.
2. **Sentence by sentence.** `speak_parts()` splits the text into sentences (a very short
   one, like "Okay.", joins the next). The PC voices the next sentence while the current
   one plays, so the first sound comes after **0.07 s** instead of 1.2 s for the whole text.
3. **One voice per answer.** The language is decided once for the whole answer (English →
   Alan, French → Jessica), so a short sentence with a foreign name can't switch voices
   halfway.
4. **Lists and headings get a pause.** Each line now ends like a sentence, so list
   items are no longer run together.
5. **Stopping.** Pressing Ctrl+Alt+V while Vision speaks stops it (instead of starting a new
   recording). On the dashboard the mic button turns into ■ while it reads; clicking it stops.
6. **Dashboard / phone.** `/api/voice/speak` now takes `part` and returns one sentence part
   plus an `X-Parts` header. The page plays part 1 while it fetches part 2, and so on.

Files: `core/voice.py`, `server/app.py`, `config.yaml`, `web/src/api.ts`,
`web/src/components/Mic.tsx`, tests in `tests/test_voice_phone.py` and `tests/test_api.py`.

## Tests

| Check | Result |
|---|---|
| New tests: every sentence spoken, stop works, API parts and voice | written first, failed, then passed |
| `pytest` on Windows | 165 passed |
| `pytest` in the Linux Docker sandbox | 165 passed |
| `ruff check` / `ruff format` | clean |
| `npm run build` | ok |
| `healthcheck.py` | 20 / 20 |
| Measured with the real voices (long English answer) | before: 4.9 s spoken out of 28.6 s; after: all 28.6 s |
| Live API on the running Vision | 4 parts returned (first 1.8 s with the voice loading, then ~0.15 s each); part 5 → 404 |
| You, live, on the PC | full answer spoken, and Ctrl+Alt+V stopped it |

## Also fixed: English heard as Arabic or French

**Problem you saw:** when you spoke English, the text Vision received was in another
language, or translated.

**Why:** Whisper guesses the language from the first seconds of audio, and with an accent
it guessed wrong, then *wrote your English in that language*. Your chat history shows it:
"Explain how a rainbow forms" arrived as "أخبركم كيف يقوم بعمل رейمبو" (Arabic). Our code
only limited the *voice* to English / French afterwards, when the text was already wrong.
English read by the French voice reproduced it: "Explainvez-vous à une belle forme."

**Fix** (`Transcriber.transcribe` in `core/voice.py`):

1. Whisper may only write **English or French**, never another language.
2. If its guess is English or French and at least 95 % sure, the text is written once,
   as before (same speed, about 4.5 s).
3. Otherwise the text is written **in both** and the version Whisper is more confident
   about wins (its mean `avg_logprob`). This costs 2–3 s more, only on unclear audio.

| Spoken | Whisper's guess | Before | After |
|---|---|---|---|
| your English (live) | Arabic 56 % | Arabic text | English text |
| English, French accent | French 64 % | "Or, can you tell me what I'm?" | "What can you tell me about me?" |
| French | French 99 % | correct | correct, one pass |
| English | English 97–100 % | correct | correct, one pass |

## Also fixed: emojis were read aloud

Piper read an emoji's name ("😊" added 2.2 s of speech to a 3 s sentence). Emojis, their
skin tones and joiners are now removed from what is spoken; "°" in "5 °C" stays.

## Tests (after all three fixes)

`pytest` 168 passed on Windows and in the Linux sandbox · `ruff` clean · `npm run build` ok ·
`healthcheck.py` 20 / 20 · you, live: English stays English, French stays French.

**Not checked live:** hearing it through the dashboard / phone mic. The endpoint was tested
live and the page was rebuilt, but nobody listened to it in the browser.
