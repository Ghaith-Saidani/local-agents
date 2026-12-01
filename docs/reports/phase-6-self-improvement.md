# Phase 6 report: self-improvement

**Date:** 1 December 2026 · **Status:** ✅ complete (both goals reached; the new model is *not* the default, your call) ·
**Tests:** 137 passed (Windows and Linux) · **Health check:** 18/18 · **Lint:** clean

## In one paragraph

Vision can now **write its own tools**. You say "make a tool that…" (or Vision offers to,
after you ask for the same kind of thing three times); it writes the Python code and a
test, checks the code in code, runs the test in a **locked Docker container**, fixes its
own mistakes, and shows you the code. **Only what you approve is saved.** From then on,
when a message clearly needs that tool, Vision runs it in the sandbox and answers with the
result. Vision also has a **training pipeline for its own model**: a bigger open model
writes training examples on a **free Kaggle GPU**, a LoRA adapter is trained there on the
same base as today's model, and the result comes back as `vision:latest` in Ollama, to be
compared with today's model on a hand-written test set.

![Vision used the tool it wrote: "98.6°F in Celsius?" ran skill_temp_converter in Docker](img/p6-skill-used.jpg)

### Your decisions for this phase

| Question | Your choice |
|---|---|
| Self-made skills | **You ask, and Vision suggests** on repeated requests · tested in **Docker** · saved only after **your approval** · always run in Docker |
| Training data | **Your rated answers (only the ones you tick) + public synthetic examples**; no memories, no personal facts uploaded |
| Who writes the examples | **A bigger open model on Kaggle** (Qwen3-14B), no new account or key |
| GPU and base model | **Kaggle** (free T4) + **Qwen3-4B-Instruct**, the same base as today's model |
| What it learns | Vision's **style + language rule**, **routing JSON**, **honesty**, **your corrections** |
| How far | **All the way**: train, import, compare; **you** decide whether it becomes the default |
| Downloads | `kaggle` package + the trained model (~2.5 GB) approved |

### Goals and results

| Goal | Result |
|---|---|
| **Vision uses a tool it wrote** | ✅ `temp_converter`: written, tested in Docker, approved by you, then used from Chat (98.6 °F → 37.00 °C) |
| **`vision:latest` runs in Ollama** | ✅ trained on Kaggle (run 2), imported, measured: **57/61** vs **58/61** for today's model, **39% faster**, better at tools, worse at routing (details below) |
| Skills are safe | ✅ code check before running; Docker with no network, read-only, 256 MB, 30 s (measured: network and file writes blocked, endless loop stopped) |
| Training data stays private | ✅ nothing ticked by default; answers that used personal memories are flagged; the upload holds no memories and no name (tested) |
| A fair comparison | ✅ 40 hand-written checks never used for training (`finetune/eval_set.json`) |

---

## Step 1: Self-made skills

![How a self-made skill is born, then used](img/p6-skills.svg)

A **skill** is one small Python file with a function `run(...)` (type hints say what it
needs) and a test file. Everything that decides about safety is **in code**, not left to
the model (the lesson from Phase 1):

- **The code check** reads the code without running it and refuses anything but harmless
  standard modules (math, re, datetime, json…): no files, no network, no processes, no
  `eval`, no `open`. Unsafe code never reaches Docker (tested).
- **The sandbox** is a throwaway container: no network, read-only, 256 MB, 1 CPU, 30 s,
  an unprivileged user. Measured: a skill trying to reach the internet gets "Network is
  unreachable", writing a file gets "Read-only file system", an endless loop is stopped
  at 30 s. A normal run takes **~0.5 s**.
- **Your approval** shows the code, the test and its result (the card was improved: code is
  shown as code, not as escaped JSON). Only then is the skill saved
  (`memory/skills/<name>/`, not in git) and remembered, so Vision can find it.

![The approval card: the code and the test result, before anything is saved](img/p6-approval.jpg)

### How Vision decides to use a skill

Like routing (Phase 2), this is decided **in code**, in two steps:
1. **Closeness**: the message is compared with each skill's description (embeddings).
   Measured with your `temp_converter`: real conversions are at distance 0.27–0.38, but
   "Explain what temperature is" is at 0.27 too. Closeness alone isn't enough.
2. **A yes/no question with a schema** made from the skill's type hints: "does this
   message ask for exactly this? if so, fill in its inputs". Measured: **6/6 right**
   (4 conversions in English and French with the right numbers and units; "Explain what
   temperature is" and "Quelle température fait-il à Limoges ?" correctly refused),
   ~2–3 s each.

The brain also gets every approved skill as a normal tool, and the Learn page has a
**Try it** form for each one.

### Writing skills with the local 4B model

| Request | Result |
|---|---|
| Temperature converter (EN) | ✅ first attempt, ~30 s |
| Days between two dates (FR) | ✅ first attempt |
| Roman numerals (FR) | ✅ first attempt |
| Strong random password | ✅ 1 of 2 runs (3rd attempt) |
| Word / sentence / character counts + reading time | ❌ the model can't count characters by hand for its test |

Three changes made this work, each found by watching the model fail:
- **Code in Markdown blocks, not JSON.** Inside JSON strings the model broke backslashes
  (`r'\b'` came back as `r\b'`) and never managed to fix it. Code blocks: no escaping.
- **"Returned X, but the test expected Y".** A small test harness runs the test line by line
  and, when an `assert a == b` fails, prints both values. Before, the model only saw
  `AssertionError` and repeated the same code three times.
- **More freedom on each retry** (temperature 0.2 → 0.5 → 0.8) and type hints like
  `Literal["c", "f"]`, `Union[int, float]`, `Dict[...]` understood (the model uses them a lot).

With a free cloud key (Phase 1's ☁ switch), skills are written by the much stronger cloud
models; the checks and the sandbox stay the same.

### Suggestions on repeated requests

Every request is remembered as a vector (300 at most). When this one and **two earlier
ones** are very close (distance < 0.2) and no skill covers them, the local model is asked
whether a small offline function could do it. If yes, a **💡 Write this tool** button
appears under the answer. Each group of requests is suggested once.

## Step 2: Training data, and what may leave the PC

![Vision's own model, trained for free](img/p6-finetune.svg)

- **Your rated answers** appear in **Learn → Training**. **Nothing is ticked by default**;
  ⚠ marks answers that used your personal memories. A 👍 is kept as it is; a 👎 with a
  correction is rewritten (on Kaggle) to follow your correction; a 👎 without a correction
  teaches nothing and is left out. Today you have **0 rated answers**, so nothing of yours
  was uploaded.
- **Synthetic examples** come from a spec made from **Vision's real prompts and its 14
  tools**, so the examples look exactly like what the model sees. The spec says "the
  user", never your name (tested).
- The Kaggle dataset and both jobs are **private**; the Kaggle key stays in
  `~/.kaggle/kaggle.json`, outside the project.

### Kaggle job 1: the teacher writes 589 examples in 28 minutes

Qwen3-14B runs in Ollama on Kaggle's T4. For each of 12 categories it writes realistic
messages (English and French, varied themes), then answers the chat ones as Vision should.

| Category | Examples | Teaches |
|---|---|---|
| Everyday questions, EN / FR | 110 / 109 | Vision's short, direct style |
| French asking for English, and the reverse | 30 / 30 | the language rule |
| Questions about your private life | 50 | "I don't know, you haven't told me" |
| Routing: none / web / code question / code change | 70 / 60 / 30 / 30 | the routing JSON |
| Reminders, PC health, facts to remember | 30 / 15 / 25 | calling the right tool |

**Routing labels and tool calls are set by code from the category**, never by the teacher,
so they are always right. Examples were checked by reading samples: short answers in the
right language, no URLs (answers with a URL are dropped). Some teacher noise remains (one
made-up "French cat called Bastet"); 29 examples are kept aside for testing.

### Kaggle job 2: the LoRA, and a first model that came out broken

The first training run went well on paper: 560 examples, 2 epochs in **45.7 minutes** on
the T4, loss **2.25 → 0.38**, loss on the 29 kept-aside examples **0.588 → 0.572**, and
the 4-bit GGUF file was made (2.5 GB). Only 0.8% of the weights are trained (33 million of
4 billion): the LoRA adapter itself is 130 MB.

**But the answers it printed at the end were broken**: `</tool_call>` and `</think>`
tags before the answer, sometimes nothing else. **Cause:** Qwen3's chat template wraps the
*last* assistant reply of a conversation in an empty "thinking" block
(`<think></think>`). Every training example is one question and one answer, so all 560
answers were taught to start that way, while Ollama asks the model for the answer
directly. **Fix:** the training texts now match exactly what Ollama shows the model, and
the job stops by itself if a thinking block is left (run 2).

Two more problems on the way:
- **Kaggle sends ~250 KB/s per connection**: 2.5 GB would take almost 3 hours. The download
  now runs in **8 parallel parts** (and resumes a part when a connection breaks).
- **A half-downloaded file looked complete**: the file was sized in advance, so a download
  cut short (Kaggle replaced run 1's files when run 2 started) had the right size but was
  full of zeros. Now the file is written as `.part` and renamed only when every byte has
  arrived; a broken download is an error, never a model (tested with a fake server that
  drops connections).

### Run 2: a clean model

Run 2 took **49 minutes** of training; its answers start cleanly ("The meaning in
English of *effet de serre* is *greenhouse effect*"), and for "I want to travel to Japan
someday…" it calls `remember("The user wants to travel to Japan to see the cherry
blossoms.")` by itself. Loss on the kept-aside examples: **0.499** after one epoch,
0.505 after two (the second epoch no longer helped: one epoch is enough next time).

![Training loss: run 2](img/p6-loss.svg)

The download needed one more fix: Kaggle's server **cuts each connection after
~150 MB**. The first attempt counted every cut as a failure and gave up after 38
minutes (cleanly: no model file). Now only attempts that bring nothing new count, and a
new run **resumes** where the last one stopped (tested). Then `ollama create` made
`vision:latest` (2.5 GB, same chat template as the base, so tools work).

## Step 3: Comparing the two models

![Checks passed: today's model vs vision:latest](img/p6-eval.svg)

The evaluation set has **61 hand-written checks**, run the way Vision really uses the
model (same prompts, tools and settings) and scored in code. The first 40 were written
before any training; **21 harder ones** were added after today's model scored 37/40 and
**before** the fine-tuned model was measured, so the set wasn't tuned to its results.

| | Today: `qwen3:4b-instruct` | `vision:latest` |
|---|---|---|
| Routing (none / web / code) | **24/24** | 20/24 |
| Language of the answer | 13/13 | 13/13 |
| Honesty about your private life | 9/9 | 9/9 |
| Right tool, or none | 12/15 | **15/15** |
| **Total** | **58/61** | **57/61** |
| Average time per check | 6.3 s | **3.9 s** (shorter answers) |

**What it learned:**
- **`remember`, by itself.** Today's model never saves a fact you share without saying
  "remember" ("Je travaille sur un projet de robot avec un Arduino", "Note que je suis
  allergique aux arachides"); `vision:latest` got all 4.
- **Shorter, direct answers**: 39% faster on average on this GPU.

**What it lost: 4 routing decisions.** "Who is the current president of France?",
"What is the latest version of Python?", "Is Python 3.14 out yet?" and tomorrow's weather
in Limoges now go to "none" (answered from memory) instead of "web". The labels were
checked: they are right (47 of the 58 "web" examples have clear time words; the 2 "none"
examples with such words are legitimate). The likely cause is **balance**: ~340
examples teach "answer directly from what you know", only 58 teach "this needs the web",
and these four questions look like general knowledge.

**My recommendation: keep `qwen3:4b-instruct` as the default for now.** Routing decides
whether Vision looks things up, and an outdated answer to "who is the president" is worse
than a missed `remember`. A next run should fix it with: more "web" examples about facts
that change (leaders, versions, prices, forecasts), one epoch instead of two, and your
own rated answers as they accumulate. Switching is one line in `config.yaml` (the
`general` and `fast` profiles) if you prefer the faster model anyway.

![Learn → Training: the pipeline and the comparison](img/p6-training.jpg)

## Problems found while testing, and the fixes

1. **Your first approval came too late.** The card expired after 5 minutes, and the skill
   was marked "Not approved", as if you had said no. **Fix:** an expired card leaves the
   skill "Waiting for you" (Learn → **Review again** opens a new card); clicking Approve on
   an old card now says it expired instead of seeming to work (tested).
2. **The approved skill couldn't be found.** Reflection had saved "The user wants a
   temperature conversion tool" from the chat, and the duplicate filter then refused the
   skill's own description (distance 0.15). **Fix:** skill memories skip that filter, and
   there's no reflection after a skill run (it is a task, not a fact about you). The stray
   memory was deleted (tested).
3. **98.6 became 98.** `Union[int, float]` was read as "integer". **Fix:** a union with
   `float` is a number (tested).
4. **"Peux-tu me conseiller pour mieux dormir ?" got an English answer** (found by the
   evaluation, a bug from Phase 5). "peux-tu" counted as one unknown word and "me" as
   English: a tie, so English. **Fix:** hyphenated words also count by parts (tested).
5. **The Ollama import kept the licence.** The Modelfile reader swallowed everything after
   the first `PARAMETER` line. Found by its test before any real import; fixed.
6. **Kaggle details:** `status` read the teacher's log instead of the job's, and crashed for
   a job not started yet. Both fixed.
7. **Found by reviewing my own code:** deleting a skill named `..` would have deleted the
   whole `memory/` folder (it never happened). Every skill name is now checked before a
   folder is touched (tested, and tried against the running server: refused). A skill tool
   also had a hidden argument the model could override, and its results had no size cap;
   both fixed.
8. **A rebuilt dashboard wasn't shown**: the browser kept the old page, because it was
   served without "check for a new version". The page now is (scripts keep their cache:
   their names change with each build). This also matters for the app on your phone.

## Quality pass

| Area | Result |
|---|---|
| Tests | **137** offline tests (was 104): code check (allowed and refused code, type hints → schema), answer parsing, write → test → fix → approve, unsafe code never run, denied / expired / failed skills, names that try to leave the skills folder, capped results, skill as a tool, chat uses a skill in code, chat "make a tool" asks approval, suggestions once, skill memory next to a similar fact; training review (personal flag, ticks kept, 👎 without correction left out), the upload holds only ticked answers and no name, spec matches the real routes and tools, Modelfile, evaluator scoring, download resume after cut connections and never a half file, the dashboard page never cached; hyphenated French |
| Linux (sandbox) | all tests pass in Docker |
| Lint / format | `ruff` clean |
| Health check | **18/18**, two new: skills sandbox (test + run, network blocked) and fine-tuned model (reported) |
| Dashboard | type-checked build; new **Learn** page (Skills, Training) |

## How to use it

- **Chat:** "Make a tool that converts miles to kilometres" → approve the card → then just
  ask "how many km is 26.2 miles?".
- **Learn → Skills:** write a skill, read its code and test, **Try it**, review again, delete.
- **Learn → Training:** tick the rated answers that may be used; see where the fine-tune stands.
- **Terminal:** `python vision.py skills list|new|run|delete` and
  `python vision.py finetune review|tick|build|upload|generate|train|status|download|import|eval`.

## Known limits

- The local 4B model writes simple tools well, but often gets hand-computed test values
  wrong; a free cloud key helps a lot here.
- Skills are pure computation: no files, no internet (on purpose).
- An approval card waits 5 minutes; after that, **Review again** in Learn.
- `vision:latest` routes 4 of 24 checks wrongly (see Step 3); it is not the default.
- The whole 2.5 GB model has to come back from Kaggle (~40 min at its ~250 KB/s per
  connection, even with 8 parts). Next time: export only the LoRA as a small GGUF adapter
  (~65 MB) and load it in Ollama on top of the base model you already have.
- Kaggle publishes a job's log only at the end; `finetune status` shows it then.
- The tests write their events into the real `logs/` folder (an older habit of the test
  suite, seen while reading tonight's download log).

## Files added or changed

`core/skills.py` (new) · `core/finetune.py` (new) · `core/evals.py` (new) ·
`finetune/kaggle_generate.py`, `finetune/kaggle_train.py`, `finetune/eval_set.json` (new) ·
`core/orchestrator.py` (skill routing, brain tools, no reflection after skills) ·
`core/memory.py` (latest rating wins, `vector`) · `core/language.py` (hyphenated words) ·
`server/app.py` (skills, training) · `vision.py` (`skills`, `finetune`) · `healthcheck.py` ·
`config.yaml` (`skills`, `finetune`) · `web/` (Learn page, skill steps, readable approval
cards, 💡 suggestion) · `tests/test_skills.py`, `tests/test_finetune.py` (new)
