# Phase 9 · Weekly recap

**Goal:** once a week, see in two minutes whether Vision got better or worse, and what to do.

## Finding
Everything is already stored (conversations, 👍/👎 + corrections, lessons, skills, approvals,
model usage, daily logs) **except eval history**: the 61-check eval set (`core/evals.py`,
`finetune/eval_set.json`) only runs by hand and its scores are not kept.

## Design
1. **Sunday 19:00:** the eval set runs by itself on the default model; postponed if the GPU is
   busy or a voice conversation is active. Each score is saved with its date → trend.
2. **Sunday 20:00:** the recap is built **in code** (counts, comparisons, SVG trend chart);
   the 4B model writes only a short intro paragraph.
3. **Sections:** activity (chats, research, code tasks, approvals, local vs cloud) · learning
   (new lessons, skills, memories) · quality (eval score + trend, 👍/👎, the 3 worst-rated
   answers with corrections) · reliability (restarts, health failures, last backup — from
   Phase 8; show "not available" if Phase 8 data is missing).
4. **Up to 3 suggestion buttons:** a task repeated ≥ 4 times → "make it a skill?" (goes through
   the normal skill approval); a lesson unused for 30 days → "keep it?"; an eval drop after an
   update. Nothing happens without a click; the same suggestion is not repeated.
5. **Delivery:** a Library page + a short push ("Recap: 58/61 (+2), 3 suggestions"). Read
   aloud only on request ("Vision, read my recap"). Language = the one mostly used that week.

## Files
New `core/recap.py`. Changed `core/evals.py` (save scores), `core/scheduler.py` (eval + recap
jobs), `core/memory.py` (weekly count queries), dashboard recap page with buttons,
`vision.py recap` (run now).

## Risks
Eval run takes the GPU a few minutes. The "repeated task" similarity threshold must start
strict to avoid noise.

## Tests
Offline: counts from a fixture DB, trend saved and read back, suggestion rules, no repeated
suggestions. Live: `vision.py recap` → page + push.

**Done when:** a real recap reaches the phone with a correct eval trend, and a suggestion
button leads to the right action.
