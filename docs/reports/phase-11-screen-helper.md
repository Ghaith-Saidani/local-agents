# Phase 11 · Screen helper

**Goal:** press a hotkey, ask about what is on screen ("what's wrong?", "translate this",
"summarize this email") and hear the answer, without copy-pasting.

Status: built and merged (PR #27), live-tested on the real Vision (port 8765) after the merge.
The live tests found four things to fix; they are in this report's PR.
Still to try by you: the **physical** hotkey and a **spoken** question (see the end).

![flow](img/p11-flow.svg)

## What you can do
- **Ctrl+Alt+S**: Vision looks at the **active window**. **Ctrl+Alt+Shift+S**: the **whole
  screen**. Also "Vision, look at my screen, what's wrong?" and the tray item
  *Ask about my screen* (whole screen: opening the tray menu makes the taskbar the active window).
- After the beep, ask your question. **3 s of silence** asks the default one:
  "Explain this, and if there's an error, what's wrong?" (in French if the screen is French).
- You hear a **short answer** (Alan or Jessica, by language); the full answer is in today's
  **Screen** conversation in the dashboard, with the text that was read folded under your question.

## How it works (and why)
1. **Capture.** The window in front is found with Win32 calls in "per-monitor DPI" mode, so its
   box is right at 125 % / 150 % display scaling (yours is 100 %, so only that was tested live).
   Since the live tests the window is drawn **on its own** (`PrintWindow`): a chat or a
   notification on top of it is never read. The picture stays in memory and is closed right after
   reading: it is **never saved**.
2. **Reading (OCR).** RapidOCR (`rapidocr-onnxruntime`, its models are inside the package) runs on
   the **CPU**, so the 4 GB GPU stays free for the model. Dark themes are inverted and small
   windows enlarged first. Boxes of words are joined into lines. Icons that the model "reads" as
   Chinese characters and toolbar lines made of symbols are dropped.
3. **Fitting the context.** About 1500 tokens are kept: around the **last error line**
   (Traceback / Error / Exception / erreur …, mostly the lines above it), else the middle.
4. **Answering, decided in code** (`handle(..., screen=...)` in `core/orchestrator.py`):
   - **local model only**, never the cloud, whatever the conversation allows;
   - the screen text is **untrusted** from the start (written by others): any write action it
     leads to needs your approval, and the model is told never to follow instructions in it;
   - routing is limited to *none / web / code question*: **never a code change** (that route runs
     without the untrusted-text check) and never an outside connector;
   - no history (each look is about the screen now), no skill suggestions, and **no memories**
     unless you say "remember this" / "retiens ça".
5. **Speed.** The OCR runs **while you ask** (after the beep), so most of its time is hidden.

## Live tests (real Vision, after the merge)
Test windows were made for the test only (a script that crashes, two documents typed in
LibreOffice); nothing personal was captured. The question was given as text through the same
code path as the hotkey (`screen.look` → `VoiceAssistant.answer_screen` → the tray's
`ask_screen` → `/api/screen`); the "3 s of silence" case ran the real voice loop with the
microphone.

| Test | Read (OCR) | Answer | Result |
|---|---|---|---|
| Python traceback in a terminal, "what's wrong?" | 9.7 s, 9 lines | "the list of scores is empty, leading to a division by zero" + a fix (`if not values`) | ✅ right |
| French page, "Résume cette page en deux phrases." | 9.1 s | two correct French sentences, accents back | ✅ right |
| English email, "Summarize this email: what changed and what do I need to do?" | 11.8 s | demo moved to Thursday 3 pm + the three tasks, **but** text from a window on top was mixed in | ⚠️ fixed |
| Email, nobody speaks (real voice loop: beep, 3 s, default question) | 11 s | described the reading noise instead of the email | ⚠️ fixed |
| Same, after the fixes | 7 s | the right summary of the email | ✅ right |
| French page, after the fixes | 9.4 s | two correct sentences, clean text | ✅ right |

![traceback](img/p11-traceback.jpg)
![French page](img/p11-french.jpg)
![English email](img/p11-email.jpg)

Answers took **55–146 s** on the local model (146 s for the first one, Ollama had just started).

### What the live tests changed (this PR)
1. **A window on top was read too.** The first capture took the screen area of the window, so the
   panel of another app lying on top of it got into the text (and into the answer). Now the
   window is drawn alone with `PrintWindow` (it also works for GPU-drawn apps: checked on Windows
   Terminal while it was *behind* another window). If Windows can't draw it, the old way is used.
   This is also better for privacy: other windows are never read.
2. **Toolbar noise.** The OCR read toolbar icons as "口", "三" and symbol strings, and with no
   question the model talked about that. Those lines are now dropped (a kept line needs a real
   word), and the model is told to ignore menus and toolbars and never comment on the reading.
3. **"…which results in a ."**: the voice dropped inline `code` words. Now code blocks are skipped
   but an inline `ZeroDivisionError` is said.
4. **Ollama was not running** at the start (Vision said so). It was started; worth knowing that the
   health alerts (Phase 8) cover it.

### Found but not a bug
- **Synthetic key presses can't trigger the hotkeys.** pynput's global hotkeys ignore injected key
  events on purpose (`if not injected:`), so the live test can't press Ctrl+Alt+S for you. The
  hotkey mapping is covered by offline tests; the real press is yours to try.

## Measurements
- OCR: 1.6–2.6 s on small test images, **7–12 s** on a full window. The recognizer costs about
  0.3 s per wide line of text on this CPU. *My call:* `det_limit_type="max"` (the default enlarged
  short windows to ~2900 px: detection 1.4–2.5 s → 0.2–0.3 s).
- French loses its accents in the OCR (the model is Chinese + English); the local model still
  understands and answers with accents.

## My calls
- The tray item looks at the whole screen (the menu takes the focus).
- One Screen conversation per day, local only; the API (`POST /api/screen`) **never captures**:
  only the PC does, from the hotkey, tray or wake phrase, so nothing on your tailnet can read
  your screen.
- Default question in the screen's language when you say nothing.
- No history for screen questions; spoken answer short (`screen.speak: short`).
- Screen answers count as personal in the fine-tuning data.

## Tests
- Offline: 19 tests in `tests/test_screen.py`, including OCR on three fixture images (light and
  dark tracebacks, a French page), trimming, the never-list, local-only answers with no memory,
  no unapproved write from screen text, the API, hotkeys, the default question, noise filtering
  and inline code in speech. `pytest -q` and `ruff` pass; GitHub CI (Linux) passes: the OCR tests
  are skipped there.

## For you to try
1. Open something with an error, press **Ctrl+Alt+S** yourself, and ask "what's wrong?" out loud.
2. Say "**Vision, look at my screen**" with a question.
3. Try **Ctrl+Alt+Shift+S** on two windows side by side.
4. Not re-run after the fixes: the traceback question (it was already right before them, and the
   new capture was checked on that terminal window).
