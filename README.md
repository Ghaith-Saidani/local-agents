# Vision

A personal, local-first AI agent system: it runs on this PC with Ollama, remembers you,
learns from your corrections, researches the web with real sources, follows the news,
works on your code in a safe copy with tests in Docker, and asks before doing anything risky.
See [docs/VISION.md](docs/VISION.md) for the full vision and roadmap.

**Status:** Phase 0 (foundation) ✅ · Phase 1 (brain + memory + dashboard) ✅ ·
Phase 2 (web researcher + news) ✅ · Phase 3 (coder) ✅ · Phase 4 (operator + scheduler) ✅ ·
Phase 5 (phone + voice) ✅ · Phase 6 (self-improvement) ✅ · Phase 7 (MCP) ✅ ·
Phase 8 (reliability) ✅ · Phase 9 (weekly recap) ✅ · Phase 10 (CI + GitHub watcher) ✅ ·
Phase 11 (screen helper) ✅ · Phase 12 (study / quiz) ✅ · Phase 13 (PR reviewer) ✅ ·
Phase 14 (speed + trim) ✅ · Phase 15 (code questions) ✅

**Phase reports:** [Phase 0: foundation](docs/reports/phase-0-foundation.md) ·
[Phase 1: brain, memory and dashboard](docs/reports/phase-1-brain-memory-dashboard.md) ·
[Phase 2: web researcher and news](docs/reports/phase-2-researcher.md) ·
[Phase 3: the Coder](docs/reports/phase-3-coder.md) ·
[Phase 4: Operator and Scheduler](docs/reports/phase-4-operator.md) ·
[Phase 5: phone and voice](docs/reports/phase-5-phone-voice.md) ·
[Phase 6: self-improvement](docs/reports/phase-6-self-improvement.md) ·
[Phase 7: MCP](docs/reports/phase-7-mcp.md) ·
[Visual update: bold red](docs/reports/visuals-bold-red.md) ·
[Code audit](docs/reports/audit-2026-12-08.md) ·
[Phase 8: reliability](docs/reports/phase-8-reliability.md) ·
[Phase 9: weekly recap](docs/reports/phase-9-weekly-recap.md) ·
[Phase 10: CI + GitHub watcher](docs/reports/phase-10-github-watcher.md) ·
[Phase 11: screen helper](docs/reports/phase-11-screen-helper.md) ·
[Phase 12: study / quiz](docs/reports/phase-12-study.md) ·
[Phase 13: PR reviewer](docs/reports/phase-13-pr-reviewer.md) ·
[Phase 14: speed + trim](docs/reports/phase-14-speed-and-trim.md) ·
[Phase 15: code questions](docs/reports/phase-15-code-questions.md) ·
[Fix: eval misses](docs/reports/fix-eval-misses.md) ·
[Fix: full spoken answers](docs/reports/fix-full-spoken-answers.md) ·
[Fix: wake word](docs/reports/fix-wake-word.md) ·
[Second audit](docs/reports/audit-2.md)

## Install (Windows)
Needs **Python 3.12**, **Node.js 20+**, **Git** and **[Ollama](https://ollama.com)**; a GPU
with 4 GB of VRAM is enough. Optional: **Docker Desktop** (the Coder's test sandbox) and
**Tailscale** (phone access).
```powershell
git clone https://github.com/Ghaith-Saidani/local-agents.git
cd local-agents
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
ollama pull qwen3:4b-instruct
ollama pull nomic-embed-text
cd web; npm install; npm run build; cd ..
copy .env.example .env            # then set WEATHER_CITIES (and API keys if you have any)
.\.venv\Scripts\python.exe healthcheck.py
```
Set your name in `config.yaml` (`user.name`). Voice needs extra models in `models/`
(Whisper small, Vosk small EN/FR, Piper voices); see the
[Phase 5 report](docs/reports/phase-5-phone-voice.md).

## Quick start
```powershell
.\.venv\Scripts\Activate.ps1
python vision.py serve            # dashboard at http://127.0.0.1:8765
python vision.py tray             # same, in the background with an icon next to the clock
python vision.py autostart on     # start the tray app when you log in
```
Other commands:
```powershell
python vision.py chat                       # chat in the terminal
python vision.py ask "question"             # one-off question
python vision.py research "question"        # web research with sources (--deep for a report)
python vision.py library ["search words"]   # list or search saved research
python vision.py watch "AI agents"          # follow news on a topic (--hours 24)
python vision.py news                       # check followed topics now
python vision.py code "fix the failing test" # change code in its own branch, tests run in Docker
python vision.py code-ask "how does X work?" # explain code from the project (read-only)
python vision.py tasks                      # list coding tasks; then: diff | push | pr | discard <id>
python vision.py voice                      # talk from the terminal (the tray app does it too)
python vision.py say "Bonjour"              # test the speakers
python vision.py phone setup                # phone access (after installing Tailscale)
python vision.py briefing                   # today's briefing now (it also runs daily at 08:00)
python vision.py schedule "every day at 18:30 remind me to drink water"
python vision.py jobs                       # scheduled tasks (unschedule <id> to delete)
python vision.py pc                         # PC health
python vision.py organize "C:\Users\me\Downloads"   # sort loose files (shows the plan first)
python vision.py memory                     # list what Vision remembers
python vision.py remember "The user prefers French" --pin
python healthcheck.py                       # check everything works (16 checks)
python -m pytest -q                         # offline tests (no Ollama or internet needed)
```

## Phone and voice
- **Voice on the PC** (tray app): press **Ctrl+Alt+V** or say **"Vision, …"**. Vision answers
  out loud (short version) in the language you spoke. Everything runs on the PC; the voice
  models (~720 MB) live in `models/`, outside git.
- **Phone:** install [Tailscale](https://tailscale.com/download) on this PC and your phone
  (same account; turn on MagicDNS and HTTPS in its admin page), then run
  `python vision.py phone setup`. Open the address it prints on the phone and *Add to home
  screen*. For pushes with Approve / Deny buttons, install the **ntfy** app and subscribe to
  the topic it prints (keep it private). The Today page shows what's set up.

## Self-improvement
- **Skills:** say "make a tool that…" in Chat (or use **Learn → Skills**). Vision writes the
  code and a test, runs them in Docker (no network, read-only), and saves the tool only
  after you approve its code. Skills always run in that sandbox.
- **Vision's own model:** rate answers with 👍 / 👎, tick the ones that may be used in
  **Learn → Training**, then `python vision.py finetune build`, `upload`, `generate`,
  `train`, `download`, `import`, `eval` (free Kaggle GPU; key in `~/.kaggle/kaggle.json`).
  Your memories are never uploaded; switching to `vision:latest` is your decision.

## Connections (MCP)
- **Other apps use Vision:** `python vision.py mcp setup` makes a token (in `.env`) and adds
  Vision to VS Code (`%APPDATA%\Code\User\mcp.json`); restart Vision. In Copilot Chat
  (Agent mode) the `vision` tools appear: web research, library, memory (search, add), ask
  Vision, your skills. Other apps: stdio `python vision.py mcp`, or HTTP
  `http://127.0.0.1:8765/mcp` with `Authorization: Bearer <token>` (this PC only).
- **Vision uses other apps:** GitHub (official MCP server in Docker, using your `gh` login)
  and the **shared folder** `workspace/shared` (official filesystem server via `npx`). Name
  them in Chat ("my open GitHub issues", "read notes.txt in my shared folder"). Reads run
  freely; every change shows an approval card. Status: **Connections** page or
  `python vision.py mcp status`. Add servers under `mcp.servers` in `config.yaml`.

## Free cloud models (optional)
Copy `.env.example` to `.env` and add any keys you have (Gemini, Groq, OpenRouter).
Cloud is only used in conversations where you switch **☁ Cloud** on, and your
personal memories are never sent; only lessons are.

## How it works
| Part | File | What it does |
|---|---|---|
| Orchestrator | `core/orchestrator.py` | Loads memories, decides if the web is needed, answers, delegates, reflects, learns |
| Agent loop | `core/agent.py` | Think → tool → result → repeat; streams every step; asks approval for risky tools |
| Model router | `core/router.py` | Picks a model per task profile; local first, free cloud fallbacks, cooldown on rate limits |
| Memory | `core/memory.py` | SQLite + embedding vectors: conversations, memories, feedback, approvals, usage |
| Researcher | `core/research.py` | Plan → search → filter → read → rank → write with [n] citations; deep reports; news digests |
| Web access | `core/web.py` | 5 search engines tried in turn, Wikipedia, safe page reader (public addresses only) |
| Library | `core/library.py` | Saved research (full-text search) and topic watches |
| Coder | `core/coder.py` | Finds the code (project map + BM25), edits, tests, retries, commits on its branch |
| Projects | `core/projects.py` | Enabled repos, one git worktree per task, safe edits, diff/commit/push/PR |
| Sandbox | `core/sandbox.py` | Tests in a throwaway Docker container (no network, capped); PC only with approval |
| Scheduler | `core/scheduler.py` | Scheduled jobs (briefing, reminders, your tasks), catch-up after the PC was off, notifications |
| Briefing | `core/briefing.py` | Daily briefing (weather, news topics, PC health, coding, today) and the job runner |
| Operator | `core/operator.py` | PC health, weather (Open-Meteo), folder organizer with plan, approval and undo |
| Tray | `server/tray.py` | Background server + icon by the clock, Windows notifications, start at login, voice |
| Voice | `core/voice.py` | Hotkey / wake word "Vision", Whisper (CPU), Piper voices; also the dashboard 🎙 |
| Phone | `core/phone.py` | Tailscale access to the dashboard, ntfy pushes with Approve / Deny buttons |
| MCP | `core/mcp_server.py`, `core/mcp_client.py` | Vision's tools for other apps (stdio + HTTP, token, this PC only); outside MCP servers as small specialists |
| Approvals | `core/approvals.py` | Permission tiers 0–3; tier 2+ waits for you (dashboard or terminal) |
| Tools | `tools/` | Workspace files (sandboxed) and memory tools |
| API | `server/app.py` | FastAPI + Server-Sent Events for live steps; news scheduler |
| Dashboard | `web/` | React + Vite: Today, chat, Code, Library, News, memory editor, approvals, model usage |

## Models (set in `config.yaml`)
| Profile | Used for | Models (in order) |
|---|---|---|
| `fast` | routing, planning, reflection, lessons | local `qwen3:4b-instruct` |
| `general` | chat and research writing, cloud off | local `qwen3:4b-instruct` |
| `reason` | chat and research writing, cloud on | Gemini Flash → Groq Llama 70B → OpenRouter free → local |
| `deep` | hard problems | Gemini Pro → Groq Qwen3 32B → local `qwen3:4b` (thinking) |
| `code` | the Coder, cloud on (cloud off: `general`) | Groq Qwen3 32B → Gemini Flash → OpenRouter coder → local |

On the GTX 1650: chat steps take about 2–15 s, a quick web answer about 35–90 s,
a deep report about 2–3 minutes, a coding task about 1–3 minutes. The embedding model
runs on the CPU (~60 ms) so the chat model keeps the GPU.

## Developing the dashboard
```powershell
cd web; npm run dev        # hot-reload UI at http://localhost:5173 (needs `vision.py serve` running)
cd web; npm run build      # rebuild what `vision.py serve` serves
```

## Safety rules
- Agents only touch files inside `workspace/` (path escapes are blocked and tested).
- Tools have tiers: 0 read, 1 workspace write, 2 change your things, 3 irreversible.
  Tier 2+ needs your approval; unanswered requests are denied after 5 minutes.
- **Web content is untrusted:** after research, any write action in that run needs your
  approval, reflection ignores web text, and pages are fenced as data in every prompt.
- Page fetching only reaches public internet addresses (never localhost, your network,
  or `file://`), with size and time limits.
- Source lists Vision writes without a real search are removed and flagged.
- **Code:** the Coder only sees projects listed in `config.yaml`, works in its own copy on
  a `vision/...` branch (never in your folder), and runs tests in Docker with no network.
  If Docker is off, running anything on the PC needs your approval. It commits only when
  the tests pass, as you (no AI credit lines). Pushing and pull requests happen only when
  you click or ask, and it never merges.
- **Your files:** the organizer works only on a folder you name, never automatically, and
  never on system folders, app data or code projects. It shows the full plan and waits for
  your approval; nothing is deleted or overwritten, and every run can be undone.
- Scheduled tasks you create can be paused all at once (tray menu or Today page).
- **Phone:** the server never listens beyond `127.0.0.1`; the phone reaches it only through
  your private Tailscale network. Push messages for approvals never include the action's
  details, and their buttons only work from inside that network.
- **Voice:** your speech is processed on this PC; the dashboard microphone sends audio only
  to your PC. The microphone is paused while Vision speaks.
- **MCP:** `/mcp` needs a bearer token and answers apps on this PC only (not over
  Tailscale). Outside MCP tools marked read-only run freely, all others need your approval;
  their results are untrusted (like web pages). Secrets come from `.env` or `gh`, never
  from `config.yaml`. Outside servers see only what you configure (e.g. one folder).
- Ollama and the dashboard listen on `127.0.0.1` only. Every step is logged in `logs/`.

## Notes
- ChromaDB was dropped: Windows Application Control blocks its `grpc` DLL. Memory
  vectors live in SQLite and are searched with NumPy, which is plenty for personal memory.
- Your personal files are **not** indexed (your decision in Phase 2).

## License
MIT: see [LICENSE](LICENSE).
