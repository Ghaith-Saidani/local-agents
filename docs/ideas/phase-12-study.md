# Phase 12 · Study / quiz mode

**Goal:** "Quiz me on X": Vision learns the topic from real web sources, makes question cards,
and brings each card back right before it would be forgotten.

## Scope decision
**Web topics only.** The user's own course files are out (Phase 2 rule). The exam date is
**optional**: without one, cards come back at growing gaps.

## Design
1. **Start:** chat words decided in code ("quiz me on…", "interroge-moi sur…", "révise…"), or
   the new **Study** page (topic, level beginner/intermediate/advanced, optional exam date).
2. **Build cards** (background, a few minutes): the Researcher does a deep search (sources saved
   to the Library as usual), then the model writes cards **one source passage at a time** with
   flat fields `question`, `answer`, `source`, `type` (open | mcq). **Code checks** each card:
   answer supported by its passage (word overlap), source number exists, no duplicates, in the
   user's language. Failing cards are dropped. Target ~20 cards. Public topics → free cloud
   models allowed (`reason` profile), local fallback.
3. **Review (Leitner boxes):** right → next box (1, 3, 7, 14, 30 days); missed → box 1. With an
   exam date, gaps shrink so every card is seen at least twice before it. MCQ graded in code;
   open questions: Vision shows the answer + source, **the user self-grades** (yes / almost /
   no). Every card has a **"bad card"** button that removes it.
4. **Where:** the Study page (works on the phone via Tailscale); voice: "Vision, quiz me" (reads
   the question, the user answers aloud, reads the answer, the user says yes/no, buttons as
   fallback); morning briefing line "8 cards due (Docker)"; weekly recap stats (Phase 9 — add
   the line only if `core/recap.py` exists).

## Privacy
Cards and results live in `vision.db`; they are not memories and not training data unless ticked.

## Files
New `core/study.py` (topics, cards, checks, boxes), `web/` Study page. Changed
`core/orchestrator.py` (study route in code), `core/voice.py` (quiz flow), `core/briefing.py`,
`core/recap.py` (if present), `server/app.py` (study endpoints).

## Risks
Wrong cards are the main risk → passage support check, source shown on every card, "bad card"
button. Voice yes/no relies on Whisper (short words are fine; buttons as fallback).

## Tests
Offline: card checks (unsupported answer, missing source, duplicate, wrong language), box
schedule with and without exam date, MCQ grading. Live: "quiz me on Docker networking" →
~20 sourced cards; a 5-card voice quiz; due cards in tomorrow's briefing.

**Done when:** a real topic studied for a week brings back the missed cards, with no wrong cards seen.
