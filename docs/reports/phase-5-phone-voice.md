# Phase 5 report: phone and voice

**Date:** 1 December 2026 · **Status:** ✅ complete, tested on the PC and on your phone ·
**Tests:** 104 passed · **Health check:** 16/16 · **Lint:** clean

## In one paragraph

You can now **talk to Vision**: press **Ctrl+Alt+V** or say **"Vision, …"**, ask your
question in French or English, and Vision **answers out loud** (a short version; the full
text stays on screen). Everything is processed on your PC. On the **phone**, the whole
dashboard works as an app through **Tailscale**, a private network between your own
devices, with a 🎙 button too. **ntfy** sends push notifications for reminders, briefings
and approval requests, with **Approve / Deny** buttons.

### Your decisions for this phase

| Question | Your choice |
|---|---|
| Phone channel | **Tailscale + ntfy** instead of Telegram (full dashboard, private) |
| How voice starts | **Both**: hotkey and wake word "Vision" |
| Spoken answers | **Yes, short** (first sentences; the full answer on screen) |
| Speech recognition | **Whisper small** on the CPU (balanced speed / accuracy) |
| Model downloads | **Approved**: Whisper small, 2 Vosk wake-word models, 2 Piper voices (~720 MB) |

### Alternatives considered for the phone

| Option | Why (not) |
|---|---|
| Telegram / Discord bot | Easy, but every message goes through their servers |
| **Tailscale + dashboard app** | ✅ everything you already have, through a private encrypted link; no port opened |
| **ntfy** | ✅ instant pushes with buttons; a secret topic, and can be self-hosted later |
| Signal | Very private, but needs a second phone number and a Java tool |
| WhatsApp | Official API is paid; unofficial ones break its rules |

---

## Step 1: Voice on the PC

![Talking to Vision: everything stays on the PC](img/p5-voice.svg)

### The wake word, measured before building

Small "keyword only" detectors confused **"télévision"** and **"division"** with "Vision".
I measured 7 synthetic sentences (spoken by the Piper voices) with each option:

| Wake-word setup | Correct (of 7) | Problem |
|---|---|---|
| English model, keyword only | 6 | "I watched television" triggered |
| French model, keyword only | 4 | "télévision", "division" triggered; missed English |
| **Both models, full vocabulary, "Vision" must be the first word** | **7** | none |

So Vosk hears every word (so "television" stays "television") and only an utterance that
**starts** with "Vision" triggers. Your own voice and accent are the real test (see below).

### Speech and answers

- **Whisper small**, int8 on the CPU: ~4 s for a short English question, ~6–7 s for French,
  with hints for the words you use ("Vision, Paris, Limoges").
- **Piper** speaks in the language you used, in about 1 s. You chose the voices by ear from
  9 samples (same sentence, 6 voices, some slowed down): **Jessica** (French, female) and
  **Alan** (British English, male: calm and clear, in the spirit of Marvel's Vision; an
  actor's real voice can't be copied). Any Piper voice can be set in `config.yaml`.
- **Your rule: the language decides the voice** (`core/language.py`). Vision answers in the
  language you use, unless you ask for another ("réponds en anglais", "answer in French",
  "can you speak French?"); the voice then follows the language of the answer: **English →
  Alan, French → Jessica**. Tested live: a French request for English got an English answer
  read by Alan; an English request for French got a French answer read by Jessica. Links, [n] citations and markdown are removed; only the first sentences are
  spoken. The microphone pauses while Vision speaks, so it never hears itself.
- The tray icon shows the state: **red** listening, **amber** thinking, **green** speaking.
  The tray menu has "Talk to Vision" and a wake-word on/off switch.

**Tested end to end** (a spoken question → text → Vision → spoken answer):

| Spoken question | Heard as | Vision did | Answer |
|---|---|---|---|
| "Vision, comment va mon ordinateur ?" | exact, French, 6.6 s | `check_pc_health` | in French, spoken in 0.9 s |
| "Vision, what reminders do I have?" | exact, English, 4.2 s | `list_scheduled_tasks` | in English, spoken in 1.4 s |

## Step 2: The phone

![Vision on your phone](img/p5-phone.svg)

- **Tailscale** links your phone and PC privately. `python vision.py phone setup` runs
  `tailscale serve`, which gives the dashboard an `https://…ts.net` address that only your
  devices can open. Vision itself still listens on `127.0.0.1` only; no port is opened on
  your router.
- The dashboard is now an **installable app** (manifest, icons, a service worker that
  caches nothing) and has a **phone layout**: navigation at the bottom, one column.
- The **🎙 button** in Chat works on the PC and on the phone: the browser records, your PC
  transcribes and answers, and the answer is spoken back.
- **ntfy** pushes reminders, briefings, scheduled-task results and approval requests. An
  approval push says only *which* tool wants to run, never its details; its Approve / Deny
  buttons call your PC through Tailscale, so the push service can't approve anything.

![The Today page on a phone screen, with the new "Phone and voice" card](img/p5-phone-today.jpg)

---

## Problems found while testing, and the fixes

### 1. "Télévision" woke Vision up
See the wake-word table above: keyword-only detection was wrong in 1–3 of 7 sentences.
**Fix:** full vocabulary, both languages, "Vision" as the first word: 7/7.

### 2. Phone audio couldn't be read
faster-whisper's audio helper uses an option that the installed PyAV version removed, so
every recording from the browser failed. **Fix:** audio is decoded with PyAV directly
(WAV and the WebM/Opus that phones record were both tested).

### 3. Spaces left by removed citations
"…from pole [2]!" was spoken as "from pole !". **Fix:** the citation and the space before it
are removed together (tested).

### 4. The coding sandbox stopped building
The hotkey library (`pynput`) can't be installed on Linux without compiling, so the Docker
image for the Coder's tests failed to build. **Fix:** it's marked Windows-only in
`requirements.txt` (only the Windows tray uses it); all 90 tests then passed on Linux.

### 5. Smaller ones
The phone push's secret topic is now added where the message is built (tested); the app
manifest is served with its proper type, without which phones don't offer to install it.

---

## Quality pass

| Area | Result |
|---|---|
| Tests | **104** offline tests (was 79): the language rule (detection, explicit requests, the brain is told), voice settings, spoken text cleanup, wake-word removal, end of speech after silence, give up without speech, length cap, browser audio decoding, approval pushes (buttons, no details, no buttons without Tailscale), hidden details option, no topic → no push, approval listeners, Tailscale missing |
| Lint / format | `ruff` clean |
| Health check | **16/16**, two new: voice (models, microphone, speakers, a test sentence) and phone access (reported, not required) |
| Linux (sandbox) | **104/104** pass in Docker (after making the hotkey library Windows-only) |
| Dashboard | type-checked build; checked on a 375 px phone screen |

## Tested live with your phone

You installed Tailscale on the PC and your Pixel 10a and ran `phone setup`. Then:

| Check | Result |
|---|---|
| Phone on the private network | ✅ Pixel 10a online |
| Dashboard at the private https address | ✅ reachable, "tailnet only" (your devices) |
| Push notification | ✅ "Vision test" delivered and seen in ntfy |
| **Approve button on the phone** | ✅ request at 02:31:46 → **approved from the phone at 02:31:53** → Vision sorted the 3 test files and answered in French |

Problems found on the way, all fixed:
- **"In 1 minute" reminders failed**: the time was computed before the model read the
  request (~20 s), so it had already passed when saved. Now computed afterwards and
  rounded up to the next minute (tested).
- **The phone didn't get pushes**: `phone setup` printed the full address
  `https://ntfy.sh/vision-…`, but ntfy's "Topic name" field wants only `vision-…`. It now
  prints the topic name alone, and the Today page has **Subscribe in ntfy** (opens the
  app with the exact topic), **Copy topic** and **Send a test push** buttons.
- A push refused by the ntfy server was not logged; it is now.
- `phone setup` wrote your PC's private address into `config.yaml` (tracked by git). It now
  goes to `.env` (not in git), like the push topic.

Still to try yourself: the 🎙 button on the phone and voice on the PC (**Ctrl+Alt+V** or
"Vision, …"). If the wake word misses you or triggers by itself, it can be tuned or switched
off in the tray menu.

## Known limits

- Whisper on the CPU takes a few seconds; a long question takes longer.
- Wake-word accuracy was measured on synthetic voices, not yet on yours.
- Pushes go through the public ntfy.sh server (titles and bodies of reminders are visible to
  whoever knows the topic). `phone.ntfy_details: false` hides them, or ntfy can be self-hosted.
- The phone needs the PC on and Vision running (the tray app at login covers the second).

## Next: Phase 6, self-improvement

Self-made skills (tools Vision writes, tests and you approve), dataset curation from your
ratings, and a first LoRA fine-tune on free GPUs.

## Files added or changed

`core/voice.py` · `core/phone.py` · `server/tray.py` (voice, icon states) · `server/app.py`
(voice, phone) · `core/approvals.py` (listeners) · `vision.py` (phone, voice, say) ·
`healthcheck.py` · `config.yaml` · `requirements.txt` · `.gitignore` (models/) ·
`web/` (Mic button, phone layout, installable app, Phone card) · `tests/test_voice_phone.py`
