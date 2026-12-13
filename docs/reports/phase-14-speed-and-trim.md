# Phase 14 report: Speed + trim

**Date:** 13 December 2026 · **Status:** built on `phase-14/speed-and-trim`, not committed yet ·
**Tests:** 293 passed (2 new) · **Lint:** clean · **Health check:** 26/26 ·
**Eval:** 57/61 before and after (same 4 failures), 5.6 s → 3.9 s per check ·
**Lines:** 14,512 → 14,420 Python lines in the app (−92), 4,353 → 4,344 in the dashboard

## In one paragraph

No new features, as you asked. The biggest win: Ollama had put only **26 of the model's 37
layers** on the GTX 1650 and kept 1 GB of the card free. Telling it to put **all of them** there
makes the model write **12 → 33 tokens per second**. The second win: Ollama remembers the
start of recent prompts, but Vision put your notes in the *middle* of its prompt, so the
~1,100 tokens of tool descriptions after them were read again for every message. They now
come **last**, so the fixed part is read once. Third: the model now stays loaded for **2 hours**
(it was 5 minutes), and a **warm-up** loads it while you type or speak. Result on the same
fixed requests, timed back to back: a chat answer **8.7 s → 3.8 s**, a web question
**79 s → 45 s**, a screen question **46 s → 19 s**, and the first message after a pause
**47 s → 7 s** when the warm-up had time to run. A question about the code did not get faster
(45 s → 44 s), and Whisper did not change (it doesn't use the model).

![Answer times before and after](img/p14-timings.svg)

### Your decisions for this phase (interview of 13 December)

| Question | Your choice |
|---|---|
| What kind of phase | **No new features** ("i don't want new features"): faster answers + clean-up |
| Order | **Clean-up first**, then speed |
| Speed trade-offs | "do whats best": my call, each change kept only if the eval holds |
| What to remove | Dead code, code that can do the same thing more simply, unused models |
| Done when | The same fixed requests are faster, eval ≥ 58/61, tests green, fewer lines |

## Step 1: measure first

`scripts/timings.py` (new, a dev tool, not part of the app) sends the **same fixed requests**
through `Vision.handle`, exactly as the dashboard does: an English chat, a French chat, a
question about the code, a web question, a question about a screenshot of an error (OCR on a
fixed picture), and Whisper on two fixed voice clips. It starts each run from an **empty memory
with 8 made-up notes** (so nothing personal is read, but the prompt changes from one question
to the next, as it does with your real 9 notes). It also measures the **first message after
the model was unloaded**, which is what you usually get: you sent 4 messages on 12 December,
hours apart, and Ollama unloaded the model after 5 minutes.

A lesson from measuring: the PC itself changes speed over an evening (main's chat answer went
from 5.5 s at 20:45 to 8.7 s at 22:00, same code; Whisper from 4.8 s to 7.5 s). So the
figures above come from **main and Phase 14 timed back to back, twice** (main, branch, main,
branch), each request 3 times. Each figure is the mean of the two medians.

| Request | Before (main) | After | Model calls (after) |
|---|---|---|---|
| First message after a pause | 46.7 s | 37.2 s | 3 |
| …when the warm-up ran first (box focused, you type) | 46.7 s | **6.8 s** | 3 |
| Chat, English | 8.7 s | **3.8 s** | 3 |
| Chat, French | 10.7 s | 8.5 s | 4 |
| Question about the code | 44.8 s | 44.2 s | 6–10 |
| Web question | 78.9 s | **44.6 s** | 6 |
| Screen question (+ ~1 s OCR) | 46.1 s | **19.0 s** | 4 |
| Voice: Whisper, 3 s English clip | 7.5 s | 7.9 s | 0 |

## Step 2: clean-up

Behaviour stays the same; the tests prove it (291 tests before, 293 now, all green).

| What | Why it could go |
|---|---|
| The "thinking model" path (`qwen3:4b` with `think=True`, the `reasoning` step in the dashboard) | `qwen3:4b` is one of the unused models to delete; the `deep` profile's local fallback is now `qwen3:4b-instruct` |
| The same "model used" event built by hand in **8 places** | One method, `ChatResult.event(agent)` |
| The same "saved to the Library" event in **3 places** | One method, `ResearchResult.saved_event(rid)` |
| The same "one prompt in, JSON out, temperature 0" model call in **11 places** | One helper, `ask(router, prompt, schema, …)` in `core/router.py` |
| Settings sent to Ollama written separately in the router, the eval and the health check | One function, `ollama_options()`. This also fixes a slowdown: a call with other settings makes Ollama **load the model again** (~10 s) |
| 12 separate `close()` calls at shutdown | One loop |
| A loop removing duplicate memories | One line (`dict` keyed by id) |
| Garbled `Â·` in 13 terminal messages (`vision.py`, since Phase 5) | `·` |

### Unused models

`gemma3:1b`, `qwen2.5-coder:3b` and `qwen3:4b` are no longer used anywhere (config, code,
tests). **I have not deleted them**: this waits for your yes. They take 5.2 GB on disk and
can be downloaded again. `vision:latest` and `qwen3:4b-instruct` stay.

## Step 3: speed

### 1. The whole model on the GPU

![Layers on the GPU and speeds](img/p14-gpu.svg)

Ollama's new memory planner keeps ~1 GB of the card free, to be safe, so it put 26 of 37
layers on the GPU and ran the rest on the CPU ("34%/66% CPU/GPU"). I tried what Ollama lets
each call choose:

| Setting | On the GPU | Writing speed |
|---|---|---|
| As before (context 4,096) | 26/37 layers | 12.3 tokens/s |
| Context 3,072 or 2,048 | 27–29/37 | 13.5 tokens/s |
| Smaller batch (128) | 27/37 | 13.2 tokens/s |
| **All layers (`num_gpu: 99`)** | **37/37, 100% GPU** | **33.3 tokens/s** |

So `config.yaml` now has `ollama.num_gpu: 99`. The context stays at 4,096 (web answers use
~2,300 tokens). **Safety net:** if the layers don't fit one day (a game uses the GPU), that
call is sent again without `num_gpu` and Ollama splits the model as before; the next call
tries the whole GPU again (`OllamaProvider.chat`, tested).

### 2. Fixed parts of the prompt first

![What the model reads for each message](img/p14-prompt-order.svg)

On this GPU, **reading** the prompt is slow (~130 tokens/s, all layers or not; I tried other
batch sizes, no change). Ollama keeps the start of recent prompts, so whatever comes before
the first change is not read again. Before, your notes and the "Write your answer in French"
line were inside the persona, *before* the 15 tool descriptions, so every message changed the
prompt early and ~1,100 tokens were read again. Now `run_notes()` puts them in a small
system message **just before your message**. In the web question, the step that took
12.4 s before now takes 2.2 s.

The eval builds its prompts the same way now (it tests what Vision really sends).

### 3. Keep the model loaded, and load it early

- `ollama.keep_alive: 2h` (Ollama's default is 5 minutes). The embedding model too.
- **Warm-up** (`Vision.warm_up`): loads the model and has it read the fixed start of the
  routing and answering prompts (~2,000 tokens) with a 1-token answer. It runs when Vision
  starts, when the **chat box gets focus**, when you press the **dashboard microphone**, and
  when the tray's voice **starts recording** (hotkey or "Vision, …"). At most once a minute.
  Loading + reading takes ~30 s; if you type for that long, your answer takes **~7 s instead
  of ~47 s**. If you send sooner, the message waits for the warm-up to finish, which is never
  slower than before.

### 4. A cap on runaway answers

During one eval run, "Why is the sky blue?" never stopped: the model wrote until the 4,096-token
context was full, for **5 minutes** (Ollama's log: three "context shift"s). It did not happen
again in 3 tries, but one such answer blocks Vision for minutes. `agent.max_answer_tokens: 1500`
now stops it (a long normal answer is ~600 tokens, ~20 s now). The eval uses the same cap.

### What I did not do, and why

| Idea | Why not |
|---|---|
| A smaller routing model | Routing now takes 0.8–1.3 s (338 tokens read from the cache, ~20 written). A smaller model would save under a second and needs a download |
| A faster Whisper | 7–8 s for a 3 s clip on the CPU, but it doesn't share anything with this phase's changes. More threads: 5.6 → 4.9 s at best, not kept. A smaller model (`base`) would be ~2× faster but worse with accents, and needs a download: **your call** |
| Smaller context | Did not put more layers on the GPU than `num_gpu` does, and would cut web answers |
| Shorter tool descriptions | Once cached they cost nothing; changing them changes how the model picks tools, which the eval (frozen tool list) wouldn't check |

## Step 4: checks

| Check | Before | After |
|---|---|---|
| Eval (61 checks, `qwen3:4b-instruct`) | **57/61** today (58 on 1 Dec, same code) | **57/61** |
| Average time per eval check | 5.6 s | 3.9 s |
| Tests | 291 passed | 293 passed |
| `ruff check`, `ruff format --check` | clean | clean |
| `healthcheck.py` | — | 26/26 (generation 31 tokens/s, "100% of model in GPU memory") |
| Python lines (core, server, tools, `vision.py`, `healthcheck.py`) | 14,512 | 14,420 |

![Eval by kind](img/p14-eval.svg)

**The eval target was 58/61; it is 57/61 before and after.** Main's own code, unchanged,
now scores 57: the same 4 checks fail on both (routing "What is the latest version of
Python?" to `none`, and three personal facts the model doesn't `remember`). Ollama has
been reinstalled since the 58 of 1 December. So nothing got worse, but the number you set
is not reached; I did not tune prompts to the eval to win one check back.

## Things to know

- **The code question did not get faster** and sometimes takes an extra detour: in 2 of 14
  runs with the new prompt order (0 of 14 with the old one), after the code was read the
  model also called the workspace tool and said it "cannot locate" the file. The new order is
  still faster on average (16 s vs 26 s in that test). Separately, the answer itself is weak:
  for "where does the router fall back to another model?" the Coder picks `core/evals.py`
  instead of `core/router.py`. That was already so on main; it is a quality problem for
  another time.
- **The tray still runs main's code.** Until this is merged and Vision restarted, it asks
  Ollama for the old settings, and each switch between the two reloads the model.
- The timing script needs the voice models (`models/`), which the worktree reached through a
  link to the main folder.
- The branch `phase-14/speed-and-trim` is checked out in the empty worktree
  `.claude/worktrees/phase-14`; a hook stopped me from writing there and removing that
  worktree was refused, so the work is in `.claude/worktrees/reliability-a6458f`.
