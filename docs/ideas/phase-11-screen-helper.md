# Phase 11 · Screen helper

**Goal:** press a hotkey, ask about what is on screen ("what's wrong?", "translate this",
"summarize this email") and hear the answer, without copy-pasting.

## Approaches considered
- **Text reading on the CPU (OCR) + the current qwen3 (chosen):** 1–2 s, no GPU change,
  great for errors, code, mail, pages, French and English. Doesn't "see" images or layout.
- Small vision model (e.g. `qwen2.5vl:3b`, ~3 GB): understands images, but evicts qwen3 from the
  4 GB GPU (5–10 s per swap), reads dense text worse, big download. **Later, not now** — keep
  the code open to a "look at the image" path.

## Findings
Pillow (installed) can capture the screen; `pynput` already handles the voice hotkey;
`onnxruntime` 1.32 is installed, so **RapidOCR** (`rapidocr-onnxruntime`) fits. No vision model
is installed. The user approved installing `rapidocr-onnxruntime`; check that it imports under
Windows Application Control before relying on it.

## Design
1. **Trigger:** Ctrl+Alt+S = active window only; Ctrl+Alt+Shift+S = whole screen; also
   "Vision, look at my screen" (decided in code) and a tray item "Ask about my screen".
2. Beep, then the spoken question. 3 s of silence → "explain this, and if there's an error,
   what's wrong".
3. OCR on the CPU (upscale small text, invert dark themes), then the normal routing in code
   (`_route`: code_question / web / none).
4. Short spoken answer (Alan / Jessica by language) + full answer in a "Screen" conversation.
5. **Context fit:** OCR text capped ~1500 tokens; keep the region around
   Traceback / Error / Exception / erreur, else the middle of the window.

## Privacy
Image never saved (only the OCR text in that conversation, deletable). Screen conversations
are **local-only** (never cloud). **No reflection** (no memories) unless "remember this".
Never-capture list: password managers + window titles in `config.yaml` → `screen.never`.
Screen text is **untrusted** context (the existing mode: writes need approval).

## Files
New `core/screen.py` (Win32 foreground window rect, DPI aware; capture; OCR; never-list;
trimming). Changed `core/voice.py` (second hotkey + default question), `core/orchestrator.py`
(screen context: untrusted, local-only, no reflection), `server/tray.py` (menu item),
`config.yaml` (`screen:`), `requirements.txt` (`rapidocr-onnxruntime`, win32 marker if needed —
tests also run on Linux in the sandbox).

## Risks
Display scaling (125 % / 150 %) can offset the capture box → DPI awareness, tested at the
user's scaling. OCR weaker on tiny text and dark themes → preprocessing.

## Tests
Offline: OCR on fixture images (English traceback, French paragraph, dark mode); trimming keeps
the error; never-list; screen conversations never use cloud and save no memory; screen text
cannot trigger an unapproved write. Live: a real Python error in a terminal → Ctrl+Alt+S →
"what's wrong?" → correct spoken answer.

**Done when:** a real error, a French page and an English email on screen get right spoken
answers, with nothing saved except that conversation.
