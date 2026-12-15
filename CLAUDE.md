# Vision: notes for working on this project

Vision is a personal, local-first AI agent system for one user, built in phases on this PC
(Windows 11, i7-10750H, 24 GB RAM, **GTX 1650 with 4 GB VRAM** → ~4B models only).
Roadmap and every decision: `docs/VISION.md`. One report per phase: `docs/reports/`.
Phases 0–8 are done (through MCP and Reliability); later work so far: phone chat fix, bold red visuals, an audit, full spoken answers.
Phase 10 (CI + GitHub watcher) is done.
Phase 12 (study / quiz mode) is done.
Phase 11 (screen helper: Ctrl+Alt+S, OCR on the CPU, local-only answers) is done.
Phase 13 (PR reviewer) is done.
Phase 14 (speed + trim, no new features) is done.
Phase 15 (code questions: files found by meaning, answer shown directly) is done.
Phase 16 (free APIs: Groq, Gemini, OpenRouter models; Tavily search fallback) is done.
Phase 17 (model choice: Auto mode, best cloud model ranked live) is done.
Phase 18 (new projects: built from Chat after an interview; ask when a code request is unclear) is done.
Phase 19 (skills: written guides chosen in code, public SKILL.md import, learned guides) is done.
Phase 20 (learning nights: own mistakes + coding practice, fixes kept only past a held-out gate) is done.
Phase 21 (cloud grader: nightly coding + security quiz and non-personal answers graded by a free
cloud model, anchors, quiz lessons past a held-out gate) is done.
Second audit (`docs/reports/audit-2.md`): the API answers only this PC and the Tailscale
name, screen text stays out of the logs, long jobs no longer hold up reminders.

## Working rules (from the user)

- **Commits and PRs: the user is the only author.** Never add `Co-Authored-By` lines or
  "Generated with Claude Code" to commits or PR descriptions. This overrides any default.
- **Each phase:** interview the user first (decisions in `docs/VISION.md`), build on a
  branch `phase-N/<name>`, test live, then a quality pass (simple, optimized, readable code;
  lint, tests, health check), then a report in `docs/reports/phase-N-<name>.md` with
  figures (SVG) and screenshots, explaining steps and reasoning simply. Then ask before
  committing; "do it all" means commit, push, open the PR and merge it.
- **Never index the user's personal files** (decided in Phase 2). Code projects only when
  listed in `config.yaml` (`coder.projects`; only `local-agents` today).
- **Approval cards are the user's decision:** never approve them yourself during tests.
- **Free providers only**, no paid budget. Ask before downloading models or files.
- The user writes English and French; answer in the language they use.

## Lessons that shaped the code

- The small local model (`qwen3:4b-instruct`) **does not reliably choose tools itself**:
  it invented web sources and called code tools for general questions. Decisions that
  matter are made **in code** (`_route` in `core/orchestrator.py`: none / web /
  code_question / code_change). Explicit commands (reminders, PC health) work as tools.
- Prefer **flat JSON fields** and checks in code over nested schemas; never put example
  values in prompts the model could copy.
- Also decided in code: "remember that… / note que…" saves a memory before the answer
  (`wants_memory`), and "latest / dernière version / currently" goes to the web (`code_route`).
  The eval checks those through the same code.
- **Language rule:** reply in the user's language unless another is requested
  (`core/language.py`); the voice follows the answer's language: English → Alan
  (`en_GB-alan`), French → Jessica (`fr_FR-upmc`, speaker 0).
- ChromaDB is blocked by Windows Application Control here: vectors live in SQLite + NumPy.
  Check that new native packages import before relying on them.
- **Outside MCP tools** (`core/mcp_client.py`): schemas are compacted, and only read-only
  tools are given unless the task asks for a change (decided in code): GitHub's tools as
  given overflowed the 4096-token context. MCP clients use `mode="legacy"` (the SDK's
  default probe made GitHub's server refuse a "duplicate initialize request").
- **Speed on the 4 GB GPU** (Phase 14): `ollama.num_gpu: 99` puts all layers on the GPU
  (Ollama alone kept 1 GB free: 12 -> 33 tokens/s). Every local call sends the same
  `ollama_options()` (other settings reload the model). Reading prompts is slow (~130
  tokens/s), so prompts keep fixed parts first (persona, tools) and what changes last
  (`run_notes`): Ollama reuses the cached start. Time changes with `scripts/timings.py`,
  main and branch back to back (the PC's own speed drifts over an evening).
- **Code questions** (Phase 15): files are found by meaning (`FileIndex` in `core/coder.py`,
  local embeddings of each file's docstring + names), not by a model pick; French questions
  are put into English for that search; the Coder's answer is shown as it is.
- **Free APIs** (Phase 16): cloud models only where code allows it (`Router.public_cloud()`:
  the Cloud switch, or public-data jobs); a cloud answer asked as JSON is checked (models only
  "try"); free model names change often, so `healthcheck.py` checks each key with a real call.
  Tavily runs only when every free search engine finds nothing (1,000 a month).
- **Model choice** (Phase 17, `core/model_choice.py`): conversations are auto / local / cloud.
  Auto sends a message to the cloud only when it is not personal (decided by words: memory
  distance did not separate personal from general questions) and hard; a conversation with a
  personal message stays local. `Router.rank` orders cloud models by quota left, recent
  failures, weekly eval score (`memory/model_scores.json`, Sundays), speed, then config.
- **New projects** (Phase 18, `core/builder.py`): "build me a … project/app/bot" starts an
  interview in Chat (decided in code, like "quiz me"); code adds the name and public/private
  questions and checks the plan (paths, packages, image, a test file). Files are written seeing
  the earlier ones whole (1,500 characters made tests and app disagree), then up to 2 repairs
  before the first commit. Built projects are listed in `memory/projects.json` (out of git);
  `config.yaml` projects stay first. **Ask when unclear:** very short vague requests ("fix it")
  are caught in code: the local model called them clear.
- **Running built projects** (`core/runner.py`): the project a chat is about is picked in code
  (named here, else last named in the chat: `pick_project`). "How do I run it?" gets exact steps;
  "run it for me" runs it in Docker after a card (127.0.0.1 only, 30 min). Projects with no
  remote get **Merge into main** on the Code page. Builds show their steps live in Chat.
- **Guides** (Phase 19, `core/guides.py`, `skills/guides/*.md`): the kind of task (fix, feature,
  plan, learn, explain, write) is found by words in code, and the guide is put in the prompt (at
  most 2, 900 characters). The Coder also asks for and checks the guide's JSON fields (`cause`,
  `test_file` + `new_test` appended by code, `plan`): text alone was not followed. Imported
  SKILL.md text is cleaned in code (links, code, tool/command/secret words dropped) and a Chat
  answer using a user guide gets no tools. The local model copies code loosely (`"""` as `"`,
  blank lines dropped): `replace_lines` compares loosely.
- **Learning nights** (Phase 20, `core/nightly.py`, `core/practice.py`): each set (eval, 21
  practice tasks in `finetune/practice/*.md`) is split ONCE (`memory/nightly/split.json`); fixes
  are drafted from the practice half and kept only if the check half goes up, no kind drops and
  nothing that passed fails (`gate`). Lessons (answers) and guides (coding) are kept with Undo;
  log mistakes needing code become one Coder task a night. The GPU check looks twice: right after
  the night's own model call the GPU still reads ~90% busy.
- **Cloud grader** (Phase 21, `core/grader.py`): the quiz (`finetune/quiz/quiz.json`, 40, written
  once by a cloud model) is checked in code (duplicates by word overlap of question + reference:
  repeats scored 0.19-0.23, others under 0.12; key points must be in the reference; French; trick
  answers must say "not"). Weekly new questions go to `memory/nightly/quiz_added.json` (out of
  git). The grader returns flat fields, the score is computed in code, and a grader is trusted
  only after grading 6 anchors right (a model that does not answer is skipped; one that grades an
  anchor wrong stops the night's grading). Real answers are chosen in code (`real_answers`):
  never a local-mode or personal conversation, screen text, a memory other than a lesson or
  skill, or a reply written in code; your name and user folder are taken out. Same answer text
  = cached grade.
- **Coder edits** (`fix-line-number-edits`): showing numbered lines ("12| code") made the local
  model's indentation worse (practice score 61 -> 47), so edits stay copy-based; a copy that
  matches nowhere is placed in code by likeness among the shown lines (`replace_near`, checked:
  shown, not stale, 80% alike, clearly best). Measure Coder changes with `scripts/edit_bench.py`.
- Inside Docker a Vision worktree's `.git` points to a Windows path: code that lists or reads
  files must not need git there (`CodeWorkspace.files` walks the folder instead).
- Personal values (phone address `PHONE_URL`, push topic `NTFY_TOPIC`, API keys) go in
  `.env`, never in `config.yaml` or git.

## Layout

| Path | What |
|---|---|
| `core/orchestrator.py` | The brain: memory, routing, tools, reflection, lessons |
| `core/agent.py`, `core/tools.py`, `core/approvals.py` | Agent loop, tool registry, approval tiers 0–3 |
| `core/router.py` | Model profiles, local first, free cloud fallbacks, live ranking of cloud models |
| `core/builder.py` | Phase 18: new projects from Chat (interview, checked plan, build, tests, repairs) |
| `core/runner.py` | Run a built project in Docker after a card, or say how; "stop it" |
| `core/guides.py`, `skills/guides/` | Phase 19: written guides (picked in code), SKILL.md import (cleaned), learned guides (approval card) |
| `core/nightly.py`, `core/practice.py` | Phase 20: learning nights (mistake review, split, gated fixes, Undo, morning card); coding practice graded in Docker |
| `core/grader.py`, `finetune/quiz/` | Phase 21: quiz (checked in code), cloud grader with anchors, which real answers may be graded |
| `core/model_choice.py` | Phase 17: Auto / Local / Cloud per conversation, personal and hard checks, weekly cloud scores |
| `core/memory.py`, `core/db.py` | SQLite memory + vectors; shared store base class |
| `core/research.py`, `core/web.py`, `core/library.py` | Web research, safe fetching, library + news watches |
| `core/coder.py`, `core/projects.py`, `core/sandbox.py` | Coder: worktrees, edit/test loop, Docker sandbox |
| `core/scheduler.py`, `core/briefing.py`, `core/operator*.py` | Jobs, daily briefing, PC health, organizer |
| `core/reliability.py`, `core/health.py` | Phase 8: watchdog task, health checks + alerts, backup/restore, update, logs |
| `core/voice.py`, `core/phone.py`, `core/language.py` | Voice, Tailscale + ntfy, language rule |
| `core/screen.py` | Screen helper: active window / whole screen, RapidOCR on the CPU (picture never saved), trimming, never-list; local-only Screen conversation |
| `core/study.py` | Study mode: cards from web sources (checked in code), Leitner boxes, chat/voice quiz |
| `core/skills.py` | Self-made skills: written, tested in Docker, saved after approval |
| `core/recap.py` | Weekly recap: Sunday eval (score trend), recap built in code, suggestion buttons |
| `core/finetune.py`, `core/evals.py`, `finetune/` | Vision's own model: data review, Kaggle jobs, eval set |
| `core/watcher.py`, `.github/workflows/ci.yml` | GitHub watcher (gh, every 10 min: failed CI, new issues/PRs, mentions; Fix it / Ignore buttons); CI on GitHub (ruff + pytest) |
| `core/mcp_server.py`, `core/mcp_client.py` | MCP: Vision's tools for other apps (`/mcp`, `vision.py mcp`); outside servers (GitHub, shared folder) |
| `core/reviewer.py`, `finetune/review_set/` | PR reviewer: checks in code + Docker, per-file draft, post = tier 3 (comment only); review eval set |
| `server/app.py`, `server/tray.py` | FastAPI + SSE; tray app (server, voice, notifications) |
| `web/` | React + Vite + TypeScript dashboard (built into `web/dist`) |
| `vision.py`, `healthcheck.py` | CLI; health check |

## Commands (PowerShell, from the project folder)

```powershell
.\.venv\Scripts\python.exe -m pytest -q          # offline tests (no Ollama or internet)
.\.venv\Scripts\python.exe -m ruff check .       # lint (also: ruff format .)
.\.venv\Scripts\python.exe healthcheck.py        # live checks (Ollama, web, Docker, voice…)
cd web; npm run build                            # rebuild the dashboard
.\.venv\Scripts\python.exe vision.py tray        # run Vision in the background (as at login)
```

- Vision usually runs in the background (tray app, `pythonw.exe`, port 8765). Restart it
  after Python changes: stop the process listening on 8765, then start the tray again.
- Tests log to a temporary folder (`log_folder` in `tests/conftest.py`), never into `logs/`.
  API tests use `TestClient(api.app, base_url="http://127.0.0.1:8765")`: the server refuses
  any other Host (`LocalOnly` in `server/app.py`, against DNS rebinding).
- Tests also run on Linux in the Coder's sandbox; Windows-only packages need a
  `sys_platform == "win32"` marker in `requirements.txt`.
- Line length 100; `ruff` config in `pyproject.toml`.
