# Phase 20: learning nights

**What changed for you:** while you sleep, Vision now practises and learns from its own mistakes,
with no 👍/👎 needed. Every night from 01:00 to 06:30 it:

1. counts its mistakes in the logs (rejected code edits, prompts over 4096 tokens, timeouts, web
   errors, agents out of steps) and runs its two yardsticks: the eval set and a new **coding
   practice** set of 21 small Python tasks;
2. drafts a fix for the weakest kind (a **lesson** for answers, a **guide** for coding) and keeps it
   **only if a held-out half of the set gets better**, no kind gets worse and nothing that passed
   fails. A few fixes are tried; at most two are kept;
3. turns a log mistake that needs code into **one Coder task** on its own branch (merging stays
   yours), and proposes a **new kind of mistake** as a new check in an approval card.

In the morning a **Last night** card on the Learn page (also in the 08:00 briefing, plus one
short push) shows what was tried, kept and dropped, the scores before and after, and the
practice trend. Every kept fix has an **Undo** button.

![a learning night](img/phase-20-flow.svg)

## What you chose

| Question | Your answer |
|---|---|
| How should Vision learn on its own? | From **its own mistakes**, with no ratings needed (there are 0 so far) |
| Coding | Practise to become a better coder (**quality, optimization, speed**), on its own skill only: it does not look through your projects |
| Text fixes (lessons, guides) | **Kept automatically**, shown in the morning with **Undo** (no approval wait) |
| Code fixes | A Coder task on its own branch, tests in Docker; **merging stays yours** |
| A new kind of mistake | Proposed as a new check, added **only if you approve** (it is the yardstick) |
| When | 01:00–06:30 while the PC is on; pauses when you use Vision (chat, voice, screen) or the GPU is busy |

## How it works

### The coding practice set (`core/practice.py`, `finetune/practice/*.md`)

21 small public tasks, 7 of each kind: **fix a bug** (e.g. a binary search that crashes), **add a
feature** (e.g. `from_roman` next to `to_roman`) and **make slow code faster** (e.g. counting
primes with a sieve). Each task is one Markdown file with three code blocks: the starting code
Vision sees, **hidden tests** it never sees, and a reference solution.

Vision solves a task the way its Coder works: the local model (`qwen3:4b-instruct`), the guide
picked in code for that kind of task, temperature 0. All the answers of a run are then graded
together in **one Docker container with no network**; the model's code never runs on your PC.
The score is computed in code, out of 100:

| Part | Points | How |
|---|---|---|
| Tests | 60 | hidden tests passed |
| Quality | 20 | ruff clean (10), size against the reference (5), branchiness of the most complex function (5) |
| Speed | 15 | timed against the reference (up to 1.25× slower: full points; 5× slower: none) |
| Time | 5 | seconds the model took (30 s or less: full points) |

Quality, speed and time count only when every test passes: fast wrong code is worth nothing.
Before using the set, every reference solution was graded (all 100/100) and every starting
version too (all fail a test or are slow).

### The split, made once

Each set is split **once** into a practice half and a check half (`memory/nightly/split.json`,
about half of every kind in each). Fixes are drafted **only** from the practice half's mistakes
and judged **only** on the check half. So a fix that just repeats the examples it saw cannot get
through. New items keep the halves even and never move old ones.

### The gate (in code)

A fix is put in use, the check half is scored again, and it is **kept only if**:

- the score goes up by at least `min_gain` (1 check, or 1 practice point),
- **no kind drops** (e.g. a speed guide must not make bug tasks worse),
- **nothing that passed fails now**.

Otherwise it is taken out at once. A kept fix raises the bar for the next one. Dropped fixes are
listed in the next draft ("these did NOT help, write something different").

### Who writes a fix, and where it goes

| Mistake | Fix | Drafted by |
|---|---|---|
| Eval misses (language, honest, tool) | a **lesson** (a memory, added to answers the way your lessons are) | a free cloud model: eval items are public |
| Practice points lost (bug, feature, speed) | a **guide** for that kind of coding task (`source: nightly`) | a free cloud model: practice tasks are public |
| Log mistakes that need code | **one Coder task** a night on branch `vision/nightly-…`; the text is written in code, never from log text | the Coder (local) |

Nothing from your logs leaves the PC: only the kind and the count of each mistake are read.
Drafted lessons are checked in code (no links, code, markup, or words about approvals, secrets
or overriding instructions); guides go through Phase 19's cleaning.

### When it runs

The `nightly` job starts at 01:00. Before every model call it checks that you haven't used
Vision for 10 minutes, that no voice conversation is going on and that the GPU is not busy. If
not, it waits, and it stops after 45 minutes of waiting or at 06:30. If the PC was off at 01:00, the
missed job does **not** run in the day: it waits for the next night. "Run now" on the Learn
page (or `python vision.py night`) starts one at once.

## Testing it live

Three full nights ran on their own on this branch, with real logs (the last 30 days), the real eval
set, the 21 tasks in Docker, the local model for answers and practice, and your free cloud keys
for drafting (read from `.env` into the test process only). Nothing was approved on your behalf.

| Night | What it found and did | Result |
|---|---|---|
| **1** · the real set, 16 min | eval 34/34 on its check half (practice half 36/37: the miss is a code check, the file search by meaning, which a lesson cannot change); practice **91.2/100** (bug 82.6, feature 97.6, speed 93.5) | 3 guides tried, **all 3 dropped**: two made their kind worse (bug 97.3 → 80.3, feature 100 → 78.7), one gained only 0.7 |
| **2** · a **seeded mistake**, 44 min | every feature task got one extra hidden test, a "house rule" never written in the task: each public function needs a docstring | the guide drafted from the practice half's failures says *"always add concise docstrings… to satisfy house rules"*: **check half 80.0 → 84.6, kept**. A bug guide (97.3 → 80.3) and a speed guide (+0.7) were dropped. A Coder task for the 284 rejected edits ran and **failed** (see limits) |
| **3** · seeded, kept guide in use, 30 min | practice 74.6 → **75.3** | 3 more guides, all dropped (no gain; bug 97.3 → 48.3; speed 94.2 → 94.1) |

Then **Undo** on the kept guide (Learn page): the guide was removed at once and the fix shows
"undone". The failed Coder task and its branch were discarded after the test.

![every fix tried, before and after](img/phase-20-trials.svg)

![the Last night card after the seeded night](img/phase-20-last-night.jpg)

![the practice trend and Undo for a fix kept on an earlier night](img/phase-20-trend-undo.jpg)

The practice trend chart, made in code from the two seeded nights:

![practice trend](img/phase-20-practice-trend.svg)

The 08:00 briefing gets a "Last night" section (here after night 3):

```text
Tried 3 fixes, kept 0, practice 75.3/100.
- Dropped: a guide for practice:feature (no gain on the check half (85.3 -> 85.3))
- Dropped: a guide for practice:bug (bug dropped (97.3 -> 48.3))
- Dropped: a guide for practice:speed (speed dropped (94.2 -> 94.1))
- Eval check half 34/34 -> 34/34; Practice check half 85.3 -> 85.3
Undo any kept fix on the Learn page.
```

### What the live tests found (and fixed)

- **The night paused itself.** Right after its own model call, the GPU still read 92% busy, so it
  waited 2 minutes before every check. It now looks a second time 5 seconds later: only another
  program keeping the GPU busy pauses it.
- **A night cut short hid the logs.** A stopped night counted as "the last night", so the next one
  read no mistakes. Now only a night that really read the logs counts.
- **A night card would have expired at 2 a.m.** Approval cards are denied after 5 minutes; the
  "new check" card now waits 24 hours (like the review and restore cards), and an expired one
  can be proposed again.
- **A kept fix from an earlier night had no Undo.** The card showed only the last night; kept fixes
  from earlier nights are now listed under it, each with Undo.
- The push said "1 code fix waiting" for a Coder task that had failed; it now says so only for a
  task that is ready or untested.
- A first draft cleaned lessons like imported guides, which dropped every line with the word
  "tool", so no lesson could ever help the "tool" checks. Lessons now have their own, narrower
  check.

## Limits (honest)

- **The small model follows guides only in part.** The docstring guide raised the feature tasks
  of the check half, but over all 21 tasks the feature score went only from 47.9 to 50.5 the next night.
  Most guides made things worse: that is exactly what the gate is for.
- **Timing noise.** Re-running the same answers moves a speed score by up to ~0.7 points, and
  "no kind drops" is strict: a 0.1 drop rejects a fix. This is on purpose (your rule), but it
  makes speed guides hard to keep. `min_gain` stays above that noise.
- **The answers side has little room today:** the eval passes 34/34 on its check half and 36/37 on
  its practice half (the miss is a file-search check), so no lesson was tried. When the eval grows (new checks you approve) or a model change causes misses,
  lessons will be tried the same way. The Sunday eval now adds lessons the way Vision's answers
  do, so a kept lesson also counts there.
- **The Coder task for line-number edits failed** with the local model (3 attempts, nothing
  committed). Mistakes that need code are probably beyond the 4B model; the task is still useful
  as a starting branch for you, and the same kind is not tried again for two weeks.
- The practice set is easy for the model (91/100 on the real set), so most headroom is in quality
  and speed. Harder tasks can be added as Markdown files; each keeps its half once split.

## Files

| File | What |
|---|---|
| `core/nightly.py` | The night: mistakes from logs, the split, candidates, drafts, the gate, Coder task, new checks, card, briefing section, push, Undo, trend chart |
| `core/practice.py`, `finetune/practice/*.md` | The 21 tasks; solving with the local model; grading in Docker; scoring in code |
| `core/evals.py` | Checks have a stable key; a run can keep one half, add lessons, and wait before each check |
| `core/orchestrator.py` | `vision.nights`; `last_active` (the night waits while you use Vision) |
| `core/scheduler.py`, `core/briefing.py`, `server/app.py` | The `nightly` job (01:00), the "Last night" briefing section, `/api/nightly` (card, trend, Run now, Undo) |
| `web/src/components/LastNight.tsx` | The Last night card on the Learn page |
| `vision.py` | `night [--hours]`, and `night --try eval:tool "a lesson"` to put one given fix through the gate |
| `config.yaml` | `nightly:` window, tries, kept, `min_gain`, Coder tasks |
| `tests/test_nightly.py` | 20 offline tests: log kinds, the split, the gate, scoring, the in-container grader, a whole night (good fix kept, bad one dropped, Undo), pauses, the window, the Coder task, new checks, API, briefing |

Checks: `pytest` 462 passed (20 new), `ruff` clean, dashboard built.
