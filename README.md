# Vision

A personal, local-first AI agent system: it runs on this PC with Ollama, remembers you,
learns from your corrections, and asks before doing anything risky.
See [docs/VISION.md](docs/VISION.md) for the full vision and roadmap.

**Status:** Phase 0 (foundation) ✅ · Phase 1 (brain + memory + dashboard) ✅

**Phase reports:** [Phase 0: foundation](docs/reports/phase-0-foundation.md) ·
[Phase 1: brain, memory and dashboard](docs/reports/phase-1-brain-memory-dashboard.md)

## Quick start
```powershell
.\.venv\Scripts\Activate.ps1
python vision.py serve            # dashboard at http://127.0.0.1:8765
```
Other commands:
```powershell
python vision.py chat             # chat in the terminal
python vision.py ask "question"   # one-off question
python vision.py memory           # list what Vision remembers
python vision.py remember "The user prefers French" --pin
python vision.py forget <id>
python healthcheck.py             # check everything works
python -m pytest -q tests         # offline tests (no Ollama needed)
```

## Free cloud models (optional)
Copy `.env.example` to `.env` and add any keys you have (Gemini, Groq, OpenRouter).
Cloud is only used in conversations where you switch **☁ Cloud** on, and your
personal memories are never sent; only lessons are.

## How it works
| Part | File | What it does |
|---|---|---|
| Orchestrator | `core/orchestrator.py` | Loads memories, answers, delegates to specialists, reflects, learns from feedback |
| Agent loop | `core/agent.py` | Think → tool → result → repeat; streams every step; asks approval for risky tools |
| Model router | `core/router.py` | Picks a model per task profile; local first, free cloud fallbacks, cooldown on rate limits |
| Memory | `core/memory.py` | SQLite + embedding vectors: conversations, memories, feedback, approvals, usage |
| Approvals | `core/approvals.py` | Permission tiers 0–3; tier 2+ waits for you (dashboard or terminal) |
| Tools | `tools/` | Workspace files (sandboxed) and memory tools |
| API | `server/app.py` | FastAPI + Server-Sent Events for live steps |
| Dashboard | `web/` | React + Vite: chat, live steps, 👍/👎 teaching, memory editor, approvals, model usage |

## Models (set in `config.yaml`)
| Profile | Used for | Models (in order) |
|---|---|---|
| `fast` | memory reflection, lessons | local `qwen3:4b-instruct` |
| `general` | chat with cloud off | local `qwen3:4b-instruct` |
| `reason` | chat with cloud on | Gemini Flash → Groq Llama 70B → OpenRouter free → local |
| `deep` | hard problems (later phases) | Gemini Pro → Groq Qwen3 32B → local `qwen3:4b` (thinking) |
| `code` | coding agent (phase 3) | Groq Qwen3 32B → Gemini Flash → OpenRouter coder → local |

Measured on the GTX 1650: the fast model answers in about 2–15 s per step. The thinking
model takes 30–90+ s per step, so it is reserved for `deep`.

## Developing the dashboard
```powershell
cd web; npm run dev        # hot-reload UI at http://localhost:5173 (needs `vision.py serve` running)
cd web; npm run build      # rebuild what `vision.py serve` serves
```

## Safety rules
- Agents only touch files inside `workspace/` (path escapes are blocked and tested).
- Tools have tiers: 0 read, 1 workspace write, 2 change your things, 3 irreversible.
  Tier 2+ needs your approval; unanswered requests are denied after 5 minutes.
- Ollama and the dashboard listen on `127.0.0.1` only.
- Every model call, tool call and approval is logged in `logs/`.

## Notes
- ChromaDB was dropped: Windows Application Control blocks its `grpc` DLL. Memory
  vectors live in SQLite and are searched with NumPy, which is plenty for personal memory.
