# Fix: the Coder's rejected edits (38% → 17%)

**Problem:** the Coder's local model (`qwen3:4b-instruct`) changes code by copying the text to
replace (`old`) and writing its replacement (`new`). It often copies loosely, and the edit is
then refused: "the text to replace was not found … copy a few full lines exactly". That was
the top coding mistake in the logs (`code_edit_rejected`: 94 in the logs read on 14 Dec, 284
counted by the Phase 20 nights). Phase 19's loose comparison (indentation, blank lines,
triple quotes) caught some, not enough.

**The plan was** to show numbered lines and let the model name the lines to replace by
number. **It was measured, and it made things worse**, so it was dropped. What is kept
finds a loose copy in code instead, with the same checks, and the prompt stays as it was.

![before and after](img/line-number-edits.svg)

## How it was measured

`scripts/edit_bench.py` puts the 21 coding practice tasks (`finetune/practice/`) through the
Coder's own edit step: the same prompt, the same edit check, and the same retries, with a
rejected edit shown back to the model, up to 3 tries. Then it grades the final `solution.py`
the way a learning night does (hidden tests in Docker, then quality, speed and time, out of
100). Guides are left out because they change the fields asked for. It also runs the rename
case from the Phase 19 report: "rename average to mean everywhere" in a small 3-file
project. Local model only, temperature 0. Results go to `memory/edit_bench/`; the figures
are in `docs/reports/data/fix-line-number-edits.json`.

| Version | Edits rejected | Never applied | Practice score | Hidden tests |
|---|---|---|---|---|
| main (2 runs: 61.4, 61.5) | 11/29 (38%) | 3 of 21 | 61.5 | 56/61 |
| numbered lines, 3 variants (dropped) | 16–18/33–34 (51%) | 4.3 | 46.6 | 45/61 |
| **kept: loose copy placed in code** | **4/24 (17%)** | **1** | **67.8** | **60/61** |

Main gave the same result twice. The numbered versions varied from run to run (42.8 to
49.7) and were worse every time.

## What the numbers showed

- **Line numbers did remove every "not found" rejection** (7 per run on main, 0 after).
- **But numbered code ("12| code") made the model's indentation worse.** Syntax errors rose
  from 4 to 9–12 a run. In 4–7 edits a run, `new` was the same as the lines it replaced.
  The score fell by 12–19 points. Two prompt versions were tried: numbers alone, and numbers
  plus the copy. Both lost. The model writes `new` in the same frame as its own copy of
  `old`; without a copy, or with numbers in the way, it loses track of the indentation. The
  numbered version is kept as a patch in the session notes, not in the code.

## What changed

1. **A copy that matches nowhere is placed by likeness, in code** (`replace_near` in
   `core/projects.py`). When the exact and loose matches both fail, code looks for the
   lines most like the copy. All of these must hold, or the edit is refused as before:
   - only lines the model was shown (`CodeWorkspace.show`, called by the Coder for each
     try), as it saw them: a stale copy is refused;
   - at least 80% alike;
   - clearly the best place: 10 points ahead of any other place, so a line that appears
     twice is never guessed.

   `new` keeps the indentation the model gave its copy, shifted to where the lines really
   are. Each use writes `code_edit_near` in the log, so real nights show how often it helps.
2. **A copy of several lines cut short is no longer an exact match.** The model copied
   `return 0` from a line that reads `return 0.0`. That matched as part of the line and
   left `.0` behind (the rename case's syntax error on main). Now the last copied line must
   end where the file's line ends, or the loose and near steps take over. Single-line copies
   are unchanged.
3. **A rewrite longer than its copy is kept whole.** When `new` clearly rewrites past the
   copied lines, the replaced lines run to the shown line equal to `new`'s last line. This
   happens only when the longer stretch is more like `new`. Seen in the rename: 4 lines
   copied, 11 rewritten.
4. The prompt, the JSON fields and the other callers are unchanged. The Coder only calls
   `ws.show(context)` before each try.

Rules 2 and 3 came after the measured run. They were checked by replaying that run's saved
model answers against the new code, offline:
- **the rename:** `stats.py` and `report.py` now come out right; on main it was a syntax
  error;
- **bug-search:** its first answer, a copy cut short, now applies and is the correct fix;
- **the other 20 tasks:** the same answer applies as in the measured run.

## Checks

| Check | Result |
|---|---|
| `pytest -q` | 468 passed (new: placing a loose copy, refusals when unsure or not shown, a copy cut short, a longer rewrite, applying through `ws.show`) |
| `ruff check .` / `ruff format --check .` | clean |
| `healthcheck.py` | 30/30 |
| Practice bench, rejected edits | 38% → 17% |
| Practice bench, score | 61.5 → 67.8 (bug 59 → 78, feature 44 → 44, speed 81 → 81) |

## Limits worth knowing

- **The rename case still doesn't pass.** The model renamed the name everywhere except the
  test file's `from stats import average`, a line it never edited. A real rename tool, done
  in code, is still the fix for that, as Phase 19 said.
- **The kept version was measured once** (main twice). The model's answers vary a little
  even at temperature 0. The gap (17% vs 38% rejected, both main runs alike) is much larger
  than that. A second run was planned to confirm it and rules 2 and 3 live; it was skipped
  so the fix could land the same day. **Rules 2 and 3 were checked only by replaying the
  saved answers of the measured run** (see above), not in a live run.
- **Syntax errors from bad indentation remain**: 1 task never applied (bug-search, in the
  measured run). Code doesn't try to guess indentation: a guess that compiles can still be
  wrong.
- The bench leaves guides out. A learning night's practice asks for whole files, not edits,
  so its own scores don't change with this fix. The Coder's tasks (Chat, Fix it, the night's
  one Coder task) do.
