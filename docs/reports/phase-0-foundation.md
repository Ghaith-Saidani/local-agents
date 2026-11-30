# Phase 0 report: the foundation

**Date:** 30 November 2026 · **Status:** ✅ complete · **Health check:** 8/8 passed

## In one paragraph

Before building any agents, we set up a solid, tested base on your PC: a local model
server (Ollama), two AI models, an isolated Python environment, a clean project
layout, and the core code every future agent reuses: a model client, a tool system
and an agent loop. Safety rules came from day one: agents can only write in one
folder, and every step is logged. A health check proves it all works, and the project
lives in its own private GitHub repository.

![The foundation, layer by layer](img/p0-stack.svg)

---

## Step 1: Check the hardware

The size of model you can run depends mostly on the graphics card's memory (VRAM),
so we measured the PC first.

| Part | Found | What it means |
|---|---|---|
| CPU | Intel i7-10750H (6 cores) | Fine for running tools and the server |
| RAM | 24 GB | Enough to hold the part of a model that doesn't fit on the GPU |
| GPU | GTX 1650, **4 GB VRAM** | **The real limit:** models of about 4B parameters fit best |
| Disk | 131 GB free | Plenty for models (2–3 GB each) |
| Software | Python 3.12, Node, Docker, Git | Already installed, nothing to add |

**Decision:** stay with models of about 4B parameters. Bigger ones would mostly run on
the CPU and be very slow.

## Step 2: Choose the building blocks

| Choice | Why |
|---|---|
| **Ollama** to run models | One-click install, uses the GPU automatically, gives a simple local API |
| **qwen3:4b** as the model | Fits in 4 GB, good at *tool calling* (choosing and using tools) |
| **nomic-embed-text** | Small model that turns text into "meaning vectors" for memory search later |
| **Python** for the agents | Best ecosystem for AI; easy to read |
| **No big framework** (LangChain, CrewAI…) | A small hand-written core is easier to understand, debug and control |

## Step 3: Install

1. Installed **Ollama 0.40.19** with `winget` and checked that it uses the GTX 1650.
2. Downloaded the two models: `qwen3:4b` (2.5 GB) and `nomic-embed-text` (274 MB).
3. Created an isolated Python environment (`.venv`) so the project never conflicts
   with other Python projects on the PC.

## Step 4: Project layout

```
local-agents/
├── config.yaml     ← one place for every setting (models, limits, safety)
├── core/           ← shared code: config, model client, tools, agent loop, safety
├── tools/          ← the actions agents can take (files for now)
├── agents/         ← one file per agent (filled in later phases)
├── workspace/      ← the ONLY folder agents may write to
├── logs/           ← one line per model call and tool call, per day
├── memory/         ← long-term memory (used from Phase 1)
└── tests/          ← automatic checks
```

**Why:** every part has one clear home, so adding a new agent or tool never means
touching unrelated code.

## Step 5: The core code

Three small pieces that every agent reuses:

- **Model client:** talks to Ollama, retries on errors, logs every call.
- **Tool registry:** any Python function becomes a tool with a `@tool` label. Its
  description and parameters are read from the code, so the model knows how to use it.
- **Agent loop:** the "think → act → observe" cycle below, capped at 10 steps so an
  agent can never loop forever.

![The agent loop](img/p0-agent-loop.svg)

## Step 6: Safety from day one

| Rule | How it's enforced |
|---|---|
| Agents only write in `workspace/` | Every path is checked; `../`, `C:/Windows`, etc. are **blocked and tested** |
| Risky tools need a "yes" | Tools can be marked dangerous and must be confirmed |
| Local only | Ollama listens on `127.0.0.1`, so nothing is reachable from the network |
| Everything is traceable | Each model call and tool call is written to `logs/` |

## Step 7: Health check

One script (`healthcheck.py`) checks the whole stack, from tests to a real agent run:

| Check | Result |
|---|---|
| Offline tests | 6 passed |
| Ollama server | running |
| Models installed | ✅ both |
| Speed | 19.7 tokens/second |
| GPU use | 66% of the model in GPU memory |
| Embeddings | working (768-number vectors) |
| End-to-end agent | the agent used `write_file` on its own, in 38.8 s |

## Step 8: Git and GitHub

- **Problem found:** your whole user folder (`C:\Users\Utilisateur`) had been turned
  into a Git repository by accident, linked to another project (PennyWise). Any
  `git add .` could have uploaded personal files.
- **Fix:** we checked that nothing would be lost (all 18 branches were safely on
  GitHub), removed that accidental repository, and gave this project its own.
- **Result:** a private repository, `github.com/Ghaith-Saidani/local-agents`.
  Commits show only you as the author.

---

## Lessons learned

1. **Measure before choosing.** The 4 GB GPU decided the model size, not taste.
2. **Small and explicit beats big frameworks** for a project you want to understand.
3. **Safety is cheapest at the start.** The sandbox and its tests were 30 lines of code.

## What changed later (Phase 1)

Phase 1 replaced or upgraded some Phase 0 pieces:
- the model client became a **model router** (several models, free cloud fallbacks),
- the agent loop became **asynchronous**, with live step reporting and approval tiers,
- `qwen3:4b` was swapped for **`qwen3:4b-instruct`** as the default (5–10× faster chat).

See the [Phase 1 report](phase-1-brain-memory-dashboard.md).
