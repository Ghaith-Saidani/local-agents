# Phase 17: Vision picks the model by itself

**In one paragraph:** before this phase, every chat used the small local model unless you
switched Cloud on for that conversation. Now a new conversation is on **Auto**. For each
message, **the code** (not a model) decides:
- A **personal** message stays on this PC: "my / mon / mes", "where do I…", "I am",
  "remind me", "note que"…
- So does an **easy** one: "hello", "what is 2+2".
- A conversation that **had a personal message** stays local from then on.
- A **hard, general** message goes to the **best free cloud model right now**, without
  your personal memories.
- A short question that turns out to need **the web** or **the code of a public project** is
  upgraded on the way.

"Best right now" is a ranking redone for every message:
1. A model whose free quota is nearly used goes last.
2. Then one that failed recently.
3. Then the best **weekly eval score** (new: every Sunday, each cloud model takes the eval).
4. Then the fastest.

The local model is always the last fallback.

![how Auto decides](img/phase-17-auto.svg)

**Tests:** 362 passed (35 new, no network) · **Lint:** clean · **Health check:** 28/30 (the
two voice checks fail only in the worktree, where the voice models aren't)

## What you chose

| Question | Your choice |
|---|---|
| Privacy | **Auto, personal stays local** |
| What "best" means | **All four:** hard → cloud and easy → local · fastest healthy service · save free quotas · answer quality from the weekly eval |
| Scope | **Phase 17**, the full routine |

## How it works

| File | What changed |
|---|---|
| `core/model_choice.py` (new) | `personal()`, `hard()`, `choose()`: the rules in the figure above. Weekly scores in `memory/model_scores.json` |
| `core/orchestrator.py` | `handle` asks `choose()` and shows the reason as a step; `_route` may upgrade an Auto message before the web or code tool runs |
| `core/router.py` | `rank()` orders the cloud models for each call; `quota_left()`; `only(model)`, a copy that uses one model (for scoring); `ranking()` for the Models page |
| `core/memory.py` | each conversation has a `model_mode` (auto / local / cloud); `model_stats()` reads today's calls, failures and speed from the usage log |
| `core/evals.py`, `core/recap.py` | Sunday: after the local eval, each cloud model with a key takes the answer checks (37), and code models the 5-PR review eval |
| `server/app.py`, `web/` | Auto / Local / Cloud menu in the chat header (it replaces the Cloud checkbox); "Best cloud model now" on the Models page |
| `config.yaml` | `cloud.default_mode: auto`; free daily limits per service; `local-agents` marked `cloud: true` (public repo) |

### Personal or not: decided by words

I first tried using memory: if a message is close to a saved memory, it is personal. On your
9 memories it didn't separate them. "hello" was at distance 0.344 from a memory, and "what's
my name" at 0.52, which is the wrong way round. **Words work:** "my", "I am", "where do I",
"remind me" and their French versions. They are checked in code, and a message that saves a
memory ("remember that…", `wants_memory`) counts as personal too.

Once a conversation has a personal message, it **stays local**, because later messages lean
on it ("and what about her?"). The Screen chat is always local, as before.

### Hard or easy

A message is hard when it:
- needs the web or the Coder (decided in code by `_route`);
- is long (280+ characters);
- asks to explain, compare, write, debug, translate, summarize (or "explique", "pourquoi",
  "écris", "résume"…).

Everything else is easy, and the local model answers in a second or two.

### Which cloud model: the ranking

![what the ranking is built from](img/phase-17-ranking.svg)

The order is recomputed for every call, from the usage log (cached for 30 s) and the
weekly scores:

1. **Quota nearly used (90%+) → last.** Groq sends its own count with every answer
   (`x-ratelimit-remaining-requests`), so Vision uses that when it is fresh (it also counts
   your other apps). For Gemini and OpenRouter, Vision counts its own calls.
2. **Failed in the last 15 minutes with no success → after the healthy ones.**
3. **Weekly score**, in steps of 10%: chat models by the answer checks, code models by the
   review eval. A model not scored yet counts as the lowest measured score, so a new model
   never jumps ahead of one that has proved itself.
4. **Speed**: today's average, rounded to whole seconds (0.6 s and 0.9 s count as equal).
5. **Then the order in `config.yaml`.**

![Models page: best cloud model now](img/phase-17-models.jpg)

## Testing it live

Run on the preview server (port 8793) with your real keys, in new Auto conversations:

| Message | Decided | Answered by | Time |
|---|---|---|---|
| Explain how a transformer works in two sentences. | not personal, and hard | Gemini Flash-Lite (Groq was paused) | 5.3 s |
| What are my weather cities? | personal: stays local | local 4B | 3.7 s |
| Who won the latest Formula 1 race? | easy → **needs the web**, upgraded | research: Groq Qwen; answer: OpenRouter | 24.6 s |
| In local-agents, where does the router fall back to the local model? | easy → **needs the project's code**, upgraded | Coder: Groq gpt-oss-120b | 14.5 s |
| Où est-ce que je travaille ? | personal: stays local | local 4B | 7.2 s |
| Explique-moi la photosynthèse en deux phrases. | not personal, and hard | Groq Qwen 3.8 27B | 3.7 s |
| Compare SQLite and Postgres in one sentence. | not personal, and hard | Groq Qwen 3.8 27B | 2.9 s |

The F1 answer used three services because the weekly scoring was running at the same time
and had used up Groq's per-minute budget: the ranking moved on by itself, which is the point.

![Chat: Auto and the reason for each answer](img/phase-17-chat.jpg)

### What the live tests found (and fixed)

- **Groq's real limit is 100 requests a day per model**, and 8,000 tokens a minute (read
  from its answer headers), not the ~1,000 written in the Phase 16 report. `config.yaml` now
  says 100.
- **Refused calls looked like wrong answers.** The first scoring gave gpt-oss-120b 6/37. Then
  it got 23/37, and then **37/37** once calls waited out the per-minute limit. Now a scoring
  call waits up to 2 minutes for a short pause, and a run that still had refused calls is
  **not saved**: the model keeps last week's score. That is why Groq Qwen has no score yet:
  its run today had 3 refused calls.
- **An unscored model was counted as the average** of the others. That would have put
  OpenRouter (never scored, 4.5 s) ahead of Gemini for code. Now it counts as the lowest
  measured score.
- **Two scores saved in the same instant** lost one (a cache keyed on the file's time). The
  cache is now updated by the save itself.
- The code score showed "5/7"; it now says "5/5 + 2 extra remarks".

## What the weekly scoring costs

Every Sunday after the local eval (19:00):
- **Chat models:** each one with a key answers the 37 answer checks.
- **Code models** (gpt-oss, Gemini): also the 5-PR review eval, about 15 more calls.

Scoring is **skipped** for a model with fewer than *needed + 20* free requests left that
day, so you always keep at least 20. In practice:
- **Groq:** about 52 of gpt-oss-120b's 100 for that day.
- **Gemini:** about 52 of its daily quota.
- **OpenRouter:** never scored. Its 50 a day for all free models is too few, so it stays
  ranked as "not scored" (lowest).

## Your existing conversations

They keep behaving as before. A conversation that had Cloud on is now **Cloud**, and one that
had it off is now **Local**. Only new conversations start on **Auto**. To go back to "local
unless I say so" for new ones, set `cloud.default_mode: local` in `config.yaml`.

## Limits worth knowing

- **Personal is decided by words.** A personal message without "my / I / mon / je"
  ("how is Sarah doing?") is treated as general. If it is also hard, it may go to the
  cloud. Your **memories are never sent** in that case either. Only the message itself
  is sent.
- **"Easy" stays local even when the cloud would be better**, e.g. a short factual question
  the 4B model gets wrong. You can set that conversation to Cloud.
- Scores start empty in your real Vision. The first Sunday run (20 Dec) fills them. Until
  then the ranking uses failures, speed and config order.

## Quality pass

- `ruff check .` clean, `ruff format` applied.
- `pytest`: **362 passed**. That includes 34 new tests in `tests/test_model_choice.py`
  (personal and hard, modes, sticky personal, upgrades, ranking, quota, scoring) and 1 in
  `tests/test_apis.py` (the requests-left header).
- `healthcheck.py`: 28/30. Every API check passes (Groq, Gemini, OpenRouter, Tavily);
  generation 38.9 tokens/s, model 100% on the GPU. The two voice checks fail only because
  the voice models live in the main folder, not in this worktree (as in Phase 16).
- Simple where possible: the whole decision is one function (`choose`) with one reason per
  outcome. The ranking is one sort key. Scoring reuses the existing Evaluator and review eval
  through a small adapter, and no new provider code was needed.
