# Phase 15: faster code questions

**In one paragraph:** a question about the code ("in local-agents, where does the router fall
back to another model?") took **28 s on average and showed the model the right file 3 times
in 10**. Now it takes **12.7 s and finds the right file every time (16/16)**. Three changes:
the files are found **by meaning** with the local embedding model instead of a model call, the
model sees **only those files**, and **the Coder's answer is shown as it is** instead of being
rewritten by Vision's brain. No new feature.

![before and after](img/phase-15-code-questions.svg)

## What you chose

| Question | Your choice |
|---|---|
| Who writes the answer | **The Coder's answer is shown directly** (no rewrite) |
| How files are found | **Search in code**: each file's description embedded once, no model call |
| Done when | **≤ 15 s, right file 9/10** on a fixed set of 10 questions, also added to the eval |
| Where | Built here, now |

## Step 1: measure first

Ten fixed questions (6 English, 4 French), each with the file it is about, run through
`Vision.handle` on a throwaway memory store, on main:

- **28.2 s** on average, **4 to 7 model calls**: routing, the model picking functions from a
  ~1,300-token list of every function, the Coder's answer, then the brain rewriting it. Three
  times out of ten the brain went looking again (`ask_workspace`, `list_files`).
- **Right file in what the model saw: 3/10.** "Where does the router fall back?" showed
  `core/evals.py`; "cartes de révision" (study cards) showed the PR *review* code.

## Step 2: find files by meaning

`FileIndex` (`core/coder.py`) describes each source file of the projects in `config.yaml` with
its path, the start of its docstring and the names it defines, and embeds it with
`nomic-embed-text` (the model memories already use). A question is embedded too, and the 3
closest files win. A file is embedded again only when its description changes, and the index
is built when Vision warms up, so the first question doesn't wait.

Before wiring it in, I tried it alone on the 10 questions (right file among the top 3):

| Search | Right file |
|---|---|
| By meaning (embeddings) | **9/10** |
| By keywords (BM25 on the same descriptions) | 6/10 |
| Both mixed | 6/10 |

*My calls*, from what the timings showed:
- **Only the files found** go to the model for a question, in a smaller budget
  (`coder.question_chars: 3500`, a code change keeps 5000). Filling the rest with keyword
  matches from anywhere added `core/agent.py` to most questions (the word "agents" in
  "local-agents"), so the project's own name is also taken out of the search.
- **French questions are put into English first** (one short local call, ~1 s): the code and
  its docstrings are in English. Without it, "sauvegarde de nuit" and "cartes de révision"
  missed. The answer is still written in French.
- I tried a bigger budget (4500) with two excerpts of the best file: **slower (19.8 s) and no
  better**, so it was not kept.

The model's pick from the function list is gone (prompt, schema and project map: dead code).
A code *change* uses the same file search (one model call fewer per task).

## Step 3: show the Coder's answer

The `code_question` result is now the answer (`ctx.flags["final_answer"]`); the brain no longer
reads it again and rewrites it. That removed the detours and 5–15 s.

## Step 4: checks

| Check | Before | After |
|---|---|---|
| 10 questions: average time | 28.2 s | **12.7 s** (16 questions: 10 + 6 new ones) |
| Right file in what the model saw | 3/10 | **16/16** |
| 6 new questions (not used while tuning) | — | 6/6 right file, 16.6 s alone |
| Model calls per question | 4–7 | 2 (3 in French) |
| Eval, live (`qwen3:4b-instruct`) | 61/61 | **70/71** (61/61 + code 9/10) |
| Live code change (comment in `core/language.py`, Docker tests) | — | ready in 1 attempt, then discarded |
| Tests | 298 passed | 301 passed |
| `ruff check`, `ruff format --check` | clean | clean |
| `healthcheck.py` | 26/26 | 26/26 in the project folder (the branch's own folder has no voice models or `.env`: 23/26 there, for that reason only) |

**The eval has a new kind, `code`** (10 checks: the file is among the 3 found). The recap now
compares **failed checks**, not scores, so a grown set (61 → 71) is not shown as "+10" and
doesn't trigger a false "eval dropped" suggestion. The one miss in the live eval was the
French "sauvegarde de nuit": the English the model wrote that time led to other files. The
same question found `core/reliability.py` in the timing runs.

## Things to know

- **The small model still reads badly sometimes.** For "where does the router fall back?" it
  saw `core/router.py` (including the line "any error falls through to the next entry") and
  still answered "the excerpts do not specify". The file is right now; the answer quality is
  the 4B model's limit.
- Times vary a lot from run to run on this PC (the same question: 6 s to 20 s), so the
  averages above are over 10–16 questions, main and branch measured the same evening.
- The live eval was run from the branch and not saved; Sunday's run will be the first saved
  score with 71 checks.
