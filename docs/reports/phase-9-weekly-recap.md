# Phase 9 · Weekly recap

**Goal:** once a week, see in two minutes whether Vision got better or worse, and what to do.
Design: `docs/ideas/phase-9-weekly-recap.md` (approved). Built overnight on 2026-12-08.

**Status:** built and tested offline (182 tests, ruff clean), and checked in a preview
dashboard with demo data. **Not merged yet:** Phase 9 merges only after Phase 8 is in main.
The live tests (`vision.py recap` → page + push, a real eval run saved to the trend) come
after the merge.

![Sunday flow](img/p9-weekly-flow.svg)

## What was built
1. **Eval scores are kept.** Each run of the 61-check eval set is saved in `memory/vision.db`
   (table `eval_runs`) with its date, model, score per kind, the checks that failed, and the
   git commit it ran on. `vision.py finetune eval` now saves too.
2. **Sunday 19:00: the eval runs by itself** on the default model (`qwen3:4b-instruct`), with
   the same prompts and tools as a real chat. It waits 15 minutes at a time while the GPU is
   busy (≥ 40% load) or a voice conversation is going on. If it is still blocked 6 hours
   later it is skipped for that week (it never takes the GPU from you).
3. **Sunday 20:00: the recap is built in code** from what is already stored. It waits for
   an eval that is due, so it shows this week's score. Sections:
   - **Activity:** conversations, your messages, research, code tasks, approvals, model calls
     on this PC vs in the cloud.
   - **Learning:** new lessons, skills and memories.
   - **Quality:** eval score and change since the last run, your 👍/👎, the 3 answers you rated
     down (those with a correction first).
   - **Reliability:** starts and crashes, health check failures, last backup, from Phase 8's
     `ReliabilityStore.summary(7)`. Until Phase 8 is in main it says "not available".
4. **The small model writes only the intro** (2–3 sentences from the facts). If it fails, the
   recap is complete without it.
5. **Up to 3 suggestion buttons**, decided by rules in code, never shown twice:
   - an eval drop of 2+ checks after the code changed → lists the checks that now fail;
   - a request repeated 4+ times in 30 days, very close in meaning, that no skill covers →
     "Write this tool" (the normal skill flow: Docker test, then your approval);
   - a lesson neither added nor used for 30 days (pinned ones excluded) → Keep it / Delete it.
6. **Delivery:** a Library item (new "Recap" tab) with the trend chart and the buttons, plus a
   short push: `Recap: 55/61 (-3), 2 suggestions`. The language is the one you mostly used
   that week (English or French). "Read my recap" works in chat and voice through a new
   read-only tool, `weekly_recap`.
7. **`python vision.py recap [--eval]`** builds it now (`--eval` runs the eval first).

![Recap page (preview with demo data)](img/p9-recap-page.jpg)

*Preview on a test server with demo data (6 eval runs, an unused lesson). The intro in this
picture came from an earlier prompt that let the model say "from me" instead of "from you";
the prompt now tells it to say "I" for Vision and "you" for you, and that the facts cover
7 days.*

## My calls
- Recaps, eval runs and suggestion choices live in three new tables in `vision.db`
  (`core/recap.py`, `RecapStore`); the recap text itself is a normal Library item, so search,
  chat and voice can use it.
- "Repeated task": 4 times in **30 days** at cosine distance **≤ 0.15** (the chat's own
  suggestion uses 3 times at 0.2). Strict on purpose: in the preview, four "convert N euros to
  dollars" requests did not count.
- Eval drop: **2 checks or more**, and only if the git commit changed between the two runs.
- The eval and recap jobs show in Today like the briefing: they can be switched off, not
  deleted (they would come back at the next start).
- The trend chart is drawn for the dashboard's dark panels and zooms in (lowest score minus
  10%), so a 2-check change is visible.

## Tests (offline)
`tests/test_recap.py`, 14 tests: counts from a test database, language of the week, scores
saved and read back, the trend chart, strict repeat grouping, idle lessons, eval drop only
after an update, suggestions capped / ordered / never repeated / skipped when a skill covers
them, full recap in English and French, push text, intro fallback, jobs created once,
postponed while busy (voice, GPU), recap waits for the eval, eval skipped after 6 hours,
a postponed job is not marked as run, the API and the suggestion buttons, and the
reliability section with Phase 8's summary.

## Waiting for you / next
- Merge after Phase 8 (then rerun the tests on main).
- Live tests: `vision.py recap --eval` → Library page + phone push, and a real eval in the trend.
