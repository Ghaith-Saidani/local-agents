# Phase 9 · Weekly recap

**Goal:** once a week, see in two minutes whether Vision got better or worse, and what to do.
Design: `docs/ideas/phase-9-weekly-recap.md` (approved). Built overnight on 2026-12-08.

**Status:** merged (PR #22, main `27f9bff`, after Phase 8) and live-tested on the real
Vision: a real eval scored **58/61** and the recap reached the Library and the phone.
`healthcheck.py` on main: 25/25 checks passed (198 unit tests).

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
     `ReliabilityStore.summary(7)`. If that data can't be read, the section says "not
     available" and the rest of the recap is still built.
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
`tests/test_recap.py`, 15 tests: counts from a test database, language of the week, scores
saved and read back, the trend chart, strict repeat grouping, idle lessons, eval drop only
after an update, suggestions capped / ordered / never repeated / skipped when a skill covers
them, full recap in English and French, push text, intro fallback, jobs created once,
postponed while busy (voice, GPU), recap waits for the eval, eval skipped after 6 hours,
a postponed job is not marked as run, the API and the suggestion buttons, and the
reliability section with a fake summary and with the real Phase 8 store.

## Live test (2026-12-08, main at `27f9bff`)
`python vision.py recap --eval` on the running Vision: 7 min 20 s, no errors.

![Real recap in the Library](img/p9-recap-live.jpg)

- **Eval: 58/61** on `qwen3:4b-instruct` (7.0 s per check), saved as the first real point of
  the trend. By kind: routing 24, language 13, honesty 9, tools 12. The 3 misses are all
  "remember this" requests (a preference, a project, an allergy) where the model did not call
  `remember`.
- **Recap** saved in the Library (Recap tab), every section filled from real data:
  20 conversations, 30 messages, 4 quick answers, 116 model calls on this PC and 0 in the
  cloud, 2 approvals, 4 new memories. The intro from the 4B model was correct ("I helped you
  with 20 conversations…"), facts only.
- **Push sent:** `Recap: 58/61, 1 suggestion`.
- **Reliability** (Phase 8's data): 6 starts, 5 counted "after a crash", 5 health runs with
  "Docker running" failed twice, last backup 2026-12-08 (6.2 MB). The 5 "crashes" are most
  likely the forced restarts (stopping the process on port 8765) done for the live tests of
  Phases 8 to 10 that night, not real crashes.
- **1 suggestion:** you asked 4 times which GitHub issues and pull requests are open →
  "Make it a skill?". Not clicked: that is your call (it starts the skill flow and an
  approval card).
- Today shows the two new jobs: Weekly eval (Sundays 19:00) and Weekly recap (Sundays 20:00).

## Waiting for you / next
- The skill suggestion in the recap: "Write this tool" or "Not now".
- The first automatic run is Sunday 2026-12-13 (eval at 19:00, recap at 20:00).
- The 3 eval misses (no `remember` call for personal facts) are a target for the next
  fine-tune.
