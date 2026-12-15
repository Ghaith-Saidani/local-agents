# Vision — Project Vision & Roadmap

> A personal, local-first AI agent system that understands you, works on your PC,
> learns from you, and asks before doing anything risky.

## 1. Decisions from the interview

| Topic | Decision |
|---|---|
| Name / wake word | **Vision** |
| Main jobs | Coding & dev assistant · Personal knowledge base · PC & life automation |
| Character | Dynamic and autonomous, understands context, keeps learning |
| Interfaces | Web dashboard · Terminal CLI · Voice · Phone (Telegram/Discord) |
| Autonomy | Acts freely on safe things, **asks before risky actions** |
| Models | Hybrid, local first; several providers, **free ones prioritised**, no paid budget for now |
| Organisation | **Orchestrator + specialist agents** |
| Languages | English and French |
| Memory | Remembers you, your projects and your decisions, all stored locally and editable · "remember that… / note que… / retiens…" is **saved by code every time**, before the answer; a plain fact is saved by the reflection after the reply · "latest / dernière version / currently…" **always goes to the web** (decided in code; Dec 2026, eval 57 → 61/61) |
| Learning | From feedback · self-made skills/tools · fine-tuning a model later |
| Knowledge sources | The web (search, Wikipedia, news), **not** your personal files (decided in Phase 2) · code projects only when you point the Coder at one |
| Phone + voice (Phase 5) | No Telegram: Tailscale (private network) for the full dashboard on the phone + ntfy push with Approve / Deny · voice by hotkey (Ctrl+Alt+V) and wake word "Vision" · spoken answers (Piper): **the whole answer, sentence by sentence**, and the hotkey / mic button stops it (was: first two sentences only; changed Dec 2026) · Whisper small on the CPU, limited to English / French (when unsure, both are written and the more confident wins: an accent made it write English in Arabic) |
| Operator + Scheduler (Phase 4) | Tray app started at login (no Windows service) · organizer only on a folder you name, never automatic, plan shown and approved, undoable · briefing every day at 08:00: weather (Paris, Limoges), news topics, PC health, coding tasks, today's schedule · scheduled tasks and reminders from your own words |
| Coder (Phase 3) | Only `local-agents` for now (more added in `config.yaml`) · tests in Docker, or on the PC after approval · own branch + local commits; push and PRs need approval; never merges · local model `qwen3:4b-instruct` (beat `qwen2.5-coder:3b` on our tests) |
| Self-improvement (Phase 6) | **Self-made skills:** you ask ("make a tool that…") and Vision also suggests one when you repeat a task; it writes the Python and a test, runs them in Docker (no network), shows you the code, saves only after your approval; saved skills always run in Docker · **Dataset:** your rated answers and corrections (only those you tick) + a few hundred synthetic examples on public topics; no memories or personal facts are uploaded · **Training:** Kaggle (free T4), examples written there by a bigger open model (Qwen3-14B), LoRA on **Qwen3-4B-Instruct** (same base as today), GGUF → `vision:latest` in Ollama · teaches Vision's style + language rule, routing JSON, honesty, your corrections · full phase: train, import, compare on an eval set; you decide whether it becomes the default |
| MCP (Phase 7) | **Both sides.** **Server:** Vision's research + library, memory (search + add) and "ask Vision" + your self-made skills, for outside apps (**VS Code** set up and tested); stdio (`vision.py mcp`, a small bridge to the running tray app) **and** HTTP (`/mcp` on 127.0.0.1:8765, **bearer token** `VISION_MCP_TOKEN` in .env, **localhost only**, not over Tailscale); tier 2–3 actions show the **same approval cards** · **Client:** the official **GitHub** MCP server (Docker image, token from your `gh` login, never written to a file) and the **filesystem** server limited to `workspace/shared`; a **Connector** specialist gets only one server's tools, and **code decides** when a message is for it; outside tools marked read-only are tier 0, every other one asks (tier 2), overridable per tool in `config.yaml` |
| Speed + trim (Phase 14) | **No new features** (your words: "i don't want new features"). Two parts, **clean-up first**, then speed, so speed work is measured once on the final code · **Clean-up:** dead code out, and code that can do the same thing in a simpler or faster way is rewritten; behaviour stays the same, the tests prove it · unused Ollama models deleted (`gemma3:1b`, `qwen2.5-coder:3b`, `qwen3:4b`; `vision:latest` and `qwen3:4b-instruct` stay) · **Speed:** trade-offs are my call ("do whats best"), each one kept only if the eval holds: fit `qwen3:4b-instruct` 100% on the GPU (34% on the CPU on 13 Dec), smaller context if needed, shorter prompts, keep the model loaded longer, faster first spoken word; a smaller routing model or a faster Whisper only if the timings show they matter (a model download is asked first) · **Done when:** a timing script runs the same fixed requests per kind (chat, web, code question, voice, screen) before and after, times go down, eval stays ≥ 58/61, all tests green, fewer lines of code; charts in the report |
| Code questions (Phase 15) | No new feature: faster and on the right file · the files a question is about are found **by meaning** (each source file's path, docstring and names embedded locally with `nomic-embed-text`, once; only projects in `config.yaml`), no model call · the model sees only those files · French questions are put into English for the search · **the Coder's answer is shown as it is** (no rewrite by the brain) · **Done when:** ≤ 15 s and the right file 9/10 on 10 fixed questions, also in the eval (new kind `code`). Result: 28.2 → 12.7 s, right file 3/10 → 16/16 |
| Free APIs (Phase 16) | "Any API that fits, free only." **Free cloud models** as keyed fallbacks, wired through the existing router: **Groq** first (fast, ~1,000 requests/day per model, prompts not used for training), then **Gemini** (`gemini-flash-lite-latest`: 2.5 Flash is closed to new keys and Flash took 48–121 s or was busy in tests; small daily quota, and Google may use free-tier prompts), **Mistral** was tried and dropped: its free plan no longer covers the API (pay-as-you-go needs a card), **OpenRouter** `:free` models last (50 requests/day). Cerebras left out: it has no lasting free tier anymore (a 30-day trial behind a card) · **When cloud is used** (decided in code): the per-conversation Cloud switch as before, **plus jobs on public data only**: deep research reports, news digests, study cards and PR reviews of public repos. Personal chat, memories and screen text stay on the PC · **Search API: Tavily** (1,000 searches/month free, no card), used **only when the free search engines return nothing**, so the monthly credits last; only the search words leave the PC · keys only in `.env`; a missing key, a rejected key or a used-up quota quietly falls back to the next model or the local one · one health check per API (key accepted, configured models still exist, one of them answers) |
| Model choice (Phase 17) | **Vision picks the model by itself, in code.** Each conversation has **Auto** (new default), **Local** or **Cloud** · **Auto:** a message goes to a free cloud model only when it is **not personal and hard**. *Personal* (decided by words, not by memory distance, which did not separate personal from general questions on your memories): "my / mon / ma / mes", "where do I… / où est-ce que je…", "I am / j'ai…", "remember that… / note que…", "remind me / rappelle-moi", screen text; **once a conversation had a personal message it stays local**. *Hard*: a web or code route, a long or multi-step request (explain, compare, write, debug, plan…); greetings, small talk, reminders and PC commands stay local · project code goes to the cloud only for projects marked `cloud: true` (local-agents is a public repo) · **Best cloud model**, ranked live, in this order: free quota nearly used (≥ 90% of the day) last → failed recently last → **answer quality** (each cloud model is scored every Sunday on the eval's answer checks; code models on the 5-PR review eval) → **speed** (average of recent calls) → `config.yaml` order · the local model is always last · personal memories never sent (unchanged) |
| New projects (Phase 18) | **Vision builds new projects from Chat, after an interview.** "Build me a … project / bot / app" (decided in code, like "quiz me") starts it · the model writes 3–5 questions with answer buttons; code always adds the project's **name** and **public or private** ("You decide" is always a choice), one question at a time · then a short **plan** (files, language, packages, test command) with **Build it / Change something / Cancel** · each project gets its own folder in **Desktop\Projects**, its own git repo, and is added to the Coder's projects automatically (listed in `memory/projects.json`, out of git) · written and planned by a **free cloud model unless personal**; a private project's code then stays on this PC · tests run in Docker; if they fail, a normal Coder task fixes them on its own branch (reviewed on the Code page) · **Ask when unclear:** before a code change, one check asks you a question instead of guessing; a new-project request typed into *Change code* is sent to Chat · the Coder's tests in Docker no longer need git (a Vision worktree's `.git` points to a Windows path) |
| Skills (Phase 19) | **Written guides** (like Claude Code's skills), a third kind of learning next to tool skills (Phase 6) and lessons from 👎 · **Built-in guides**, short Markdown files in the repo (`skills/guides/`): *Debug: reproduce first* (show what fails and why, then fix the cause, not the symptom), *Test first* (a new feature starts with a failing test, then makes it pass), *Plan before big changes* (a short plan shown first, then step by step), *Explain as I build* (learner mode for projects built to learn), plus *Explain clearly* and *Write well* for Chat · **Used everywhere:** Coder tasks (Change code, fix tasks, GitHub Fix it), new-project builds (Phase 18) and Chat answers · **the guide for a task is picked in code** from the task type and words (fix / feature / several files / learning / explain / write), never by the small model; at most 2 guides, kept short (4096-token context), placed after the fixed prompt parts (Ollama's cache); the key step of a guide is also **checked in code** (a fix names the cause; a feature adds a test that fails before the change and passes after; a big change shows its plan first) · **Import a public SKILL.md** on the Learn page: paste a GitHub link (Vision asks before downloading) or the text; it is shortened to fit the small model, shown, and saved only when you approve; imported text is untrusted data: it is cleaned in code and a Chat answer that uses it runs with no tools, so it can never trigger a tool or an approval · **Learned guides:** after a hard task (repairs or several attempts, then tests pass) Vision drafts “what worked” as a guide and proposes it in an approval card; saved only if you approve · each guide can be switched off or deleted on the Learn page |
| Learning nights (Phase 20) | **Vision learns on its own, from its own mistakes, at night** (your words: "a buddy that can think and work", "learn on its own", "a better coder seeking optimization and quality and speed"); no 👍/👎 needed (0 ratings so far) · **Two sides:** answers (eval misses, and mistakes found in the logs: rejected code edits, prompts over 4096 tokens, timeouts, web errors, agents out of steps) and **coding practice**: a new set of ~20 small public Python tasks with hidden tests (fix a bug, add a feature, make a slow function faster), run in Docker without network, scored in code on **tests passed, code quality** (ruff, size, complexity), **speed of the code** (timed benchmark against a reference) and **time taken** · **Only its own skill for now:** it does not look through your projects; that can be switched on later, once its practice score is good enough · **The fix loop:** for each kind of mistake a fix is drafted (by a free cloud model when the material is public: eval and practice tasks; locally otherwise, so your personal text never leaves the PC), then tested · **The gate (in code):** each set is split once into a practice half and a check half it never learns from; a fix is kept only if the check-half score goes **up**, no kind drops, and the tests stay green · **Text fixes (lessons, guides) are kept on their own** and shown in the morning with an **Undo** button (your choice: no approval wait); **code fixes** (e.g. editing by line numbers for the 94 rejected edits, prompt or tool changes) go to a Coder task on its own branch, tests in Docker; merging stays yours · **When:** 01:00–06:30 while the PC is on (it is most nights); pauses when you use Vision (chat, voice, screen) or the GPU is busy, like the weekly eval; a few fixes tried per night, at most two kept · **Morning:** a "Last night" card (what it tried, what it kept or dropped, scores before and after, practice trend chart) on the Learn page and in the 08:00 briefing, plus one short push · **The eval grows:** a new kind of mistake is proposed as a new eval check, added only when you approve (it is the yardstick) · **Not in this phase** (shortlist for later): a cloud grader for answer quality, data for fine-tune v2, looking through your projects, overnight research reports, buddy check-ins |
| Cloud grader (Phase 21) | **A free cloud model grades Vision's answers at night**, so the learning nights (Phase 20) also have answer mistakes to learn from: the eval's check half already scores 34/34 and there are no 👍/👎 · **What is graded (your choice: both):** (1) a **nightly quiz** Vision gives itself and (2) **your real answers that are not personal**, whenever there are some · **Quiz topics (your words: "general coding and security"):** mostly **general coding** (concepts, reading and debugging code, several languages, Python first) and **security** (secure coding, common web flaws, networking and Docker security; defensive only), plus a small slice that checks the rules: some questions in **French** and some **trick questions** where the honest answer is "I don't know" or "that's not true" (my call, so the language and honesty rules stay checked) · ~40 questions, **written once by a cloud model** with a reference answer and key points, checked in code (no duplicates, right language, key points present), **split once** into a practice half and a check half like Phase 20; a few new ones each week, placed in a half by code · **The grader:** a free cloud model, **not the one that answered**, gets the question, the reference answer and key points, and returns flat fields (correct, key points covered, sources fit for web answers, right language, honest, clear); **the score is computed in code** · **Anchors (my call):** each night a few answers already known to be good or bad are graded too; if the grader gets them wrong, that night's grades are not used · **Privacy:** only answers that are not personal are sent (the Phase 17 check in code: a conversation that had a personal message, memories and screen text never leave the PC); no cloud quota left → no grading that night (the 4B model does not grade itself) · **Budget:** a few dozen grader calls a night, ranked by `Router.rank` (quota, failures) · **Learning:** low-graded quiz answers become lessons drafted from the practice half, **kept only if the quiz's check half goes up, no kind drops and the Phase 20 eval does not fall**; kept with Undo (as Phase 20); low-graded real answers are shown and feed the mistake review, but the gate stays on the quiz · **Morning:** the "Last night" card adds quiz score by topic, a trend chart, and the worst real answers with the grader's comment · **Not in this phase:** using quiz grades to rank cloud models, buddy check-ins, a rename tool in code |
| Buddy check-ins (Phase 22) | **Vision speaks first** (your wish: "a buddy that can think and work") · **How it reaches you (your choice):** a message in a **"Buddy" conversation** on the dashboard **+ a short phone push** linking to it, **plus spoken out loud** on the PC when you are at it (keyboard or mouse used in the last few minutes), **never** when a game or a full-screen app is in front or the microphone is in use · **What about (decided in code):** what it learned overnight (only when a fix was kept or a score moved; Phases 20–21), quiz cards due, CI broke or a new issue / PR on your repos (the watcher's push becomes a buddy message, Fix it / Ignore kept), unfinished work (a built project whose tests still fail, a Coder branch waiting for review, an unmerged fix), and a quiet nudge with something useful after a few days without talking · **Limits:** at most **2 a day**, never between 23:00 and 08:00 (waits for the morning), the same thing never said twice · **Answering "yes, do it" starts the work right away** and reports back in the Buddy conversation (your choice); anything risky (push, merge, delete, running on your PC) still shows its **approval card** as today, so "yes" never skips a safety step · **My calls:** the message is built in code from facts; the small model only words it, in the language you used most that week (as the recap), voice following the language rule; each check-in has **"Less of this"**: a kind you mute twice is not sent again until you turn it back on (Learn page), so Vision learns what is worth saying · **Not in this phase:** research overnight, fine-tune v2, a rename tool in code |
| Automation | File organizer · daily briefing · watchers & schedules · PC control |
| Runtime | Windows background service with a tray icon |
| First phase | Brain + memory + dashboard |

## 2. Architecture

```
            ┌──────────── Interfaces ────────────┐
            │ Dashboard │ CLI │ Telegram │ Voice │
            └─────────────────┬──────────────────┘
                              │  (one API: Vision Core)
┌─────────────────────────────▼─────────────────────────────┐
│                       VISION CORE (service)                │
│  ┌──────────────┐   ┌──────────────┐   ┌───────────────┐  │
│  │ Orchestrator │──▶│  Specialists │──▶│ Tools/Skills  │  │
│  │ understand · │   │ Coder        │   │ files, git,   │  │
│  │ plan · route │   │ Researcher   │   │ shell, search │  │
│  │ · verify     │   │ Operator(PC) │   │ + self-made   │  │
│  └──────┬───────┘   │ Scheduler    │   └───────┬───────┘  │
│         │           └──────────────┘           │          │
│  ┌──────▼───────────────────────────────────────▼───────┐ │
│  │ Memory: profile · episodes · knowledge · lessons ·   │ │
│  │ skills       (SQLite + NumPy vectors, all local)     │ │
│  └──────────────────────────────────────────────────────┘ │
│  ┌────────────────────┐  ┌──────────────────────────────┐ │
│  │ Model Router       │  │ Safety: permission tiers,    │ │
│  │ local → free cloud │  │ sandbox, approvals, audit log│ │
│  └────────────────────┘  └──────────────────────────────┘ │
└────────────────────────────────────────────────────────────┘
```

### 2.1 Orchestrator (the "brain")
Takes every request, works out what you actually want using memory and context,
breaks it into steps, hands each step to a specialist, checks the result, and
answers. It outputs **structured JSON plans** (Ollama's `format=` schema mode),
which keeps small models reliable.

### 2.2 Specialists
| Agent | Does | Key tools |
|---|---|---|
| **Coder** | Understands your repos, writes and fixes code, runs tests in a Docker sandbox, writes commit messages (no AI credit), pushes and opens PRs on approval | project map, git worktrees, gh, docker runner, diff viewer |
| **Researcher** | Searches the web, reads pages, answers with numbered sources; deep reports; follows news topics | web search (5 engines), Wikipedia, safe page reader, research library |
| **Operator** | Organises files, checks PC health, opens apps, runs scripts | filesystem, PowerShell (approval), system stats |
| **Scheduler** | Daily briefing, watchers (new file, build failed), timed jobs | scheduler, event triggers, notifications |

Each specialist gets only the few tools it needs. Small models make far fewer
mistakes with 3–6 tools than with 30.

### 2.3 Model Router (free first)
Every call says what it needs (`fast`, `code`, `reason`, `embed`, `private`), and
the router tries options in order:

1. **Local Ollama**: `qwen3:4b` (general), a small coder model, `nomic-embed-text`.
2. **Free cloud tiers**: e.g. Gemini free tier, Groq, OpenRouter `:free` models,
   chosen by task and remaining free quota.
3. Falls back to the next option on rate limits or errors, and tracks the quota used.

**Privacy rule:** anything tagged `private` (your documents, personal memory)
**never leaves the PC**, whatever the task. Only non-sensitive reasoning and
public code questions can go to the cloud, and the dashboard shows which model
answered each step.

### 2.4 Memory (how Vision "understands everything")
| Layer | Stores | Example |
|---|---|---|
| Profile | Facts and preferences about you | "Prefers French for chat, English for code" |
| Episodes | Summaries of past conversations and tasks | "30 Nov: set up local-agents foundation" |
| Knowledge | Indexed documents and code chunks | ST project spec, course PDFs |
| Lessons | Corrections you gave | "Don't use `rm` on Windows; use Remove-Item" |
| Skills | Saved procedures and tools Vision wrote | `organize_downloads`, `summarize_pdf` |

Before each task, Vision retrieves the relevant memories. After each task, a
**reflection step** decides what is worth remembering. You can view, edit and
delete every memory in the dashboard.

### 2.5 Learning
1. **Feedback:** 👍/👎 and corrections in any interface become *lessons*, which
   are added to future prompts when relevant.
2. **Self-made skills:** when Vision repeats a task, it proposes a new tool. It
   writes the tool, tests it in the sandbox, shows you the code, and saves it
   once you approve.
3. **Fine-tuning, done for free:** from day one, Vision saves rated conversations
   as a training dataset. Later we fine-tune a small model with LoRA (Unsloth)
   on **free Kaggle/Colab GPUs**, convert it to GGUF and load it in Ollama as
   `vision:latest`. A 4 GB GTX 1650 is too small to train locally, but it can run
   the result.

### 2.6 Safety: permission tiers
| Tier | Examples | Behaviour |
|---|---|---|
| 0 · Read | search, read files, check stats | automatic |
| 1 · Workspace write | create files in workspace, draft code | automatic, logged |
| 2 · Change your stuff | edit repos, move files, run code/scripts | **asks you** (dashboard, phone or CLI) |
| 3 · Irreversible / outward | delete, push, send messages, install | **asks you** and shows exactly what will happen |

Every action goes to an audit log. Code runs in Docker. There's a "pause all
agents" button and a hotkey.

### 2.7 Interfaces
- **Dashboard** (FastAPI + web UI): chat, live step-by-step view of agents,
  approval queue, memory editor, model and quota usage, logs, schedules.
- **CLI:** `vision ask "..."`, `vision run coder "..."`, `vision approve`.
- **Telegram bot:** answers **only your Telegram user ID**; can approve tier 2–3
  actions from your phone; sends the daily briefing.
- **Voice:** wake word "Vision" (openWakeWord), speech-to-text with faster-whisper
  on the CPU, text-to-speech with Piper; English and French.

### 2.8 Running on a 4 GB GPU
- One LLM loaded at a time on the GPU. Whisper runs on the CPU so it doesn't
  compete for GPU memory.
- `qwen3:4b-instruct` runs 100% on the GPU since Phase 14 (`ollama.num_gpu: 99`,
  4096-token context; it was 66% before).
- Heavy jobs (indexing, fine-tuning data prep) are queued and run when the PC
  is idle or plugged in.

## 3. Roadmap

| Phase | Goal | Done when |
|---|---|---|
| **0 · Foundation** ✅ | Ollama, core loop, tools, sandbox, health check | 8/8 health checks pass |
| **1 · Brain + memory + dashboard** ✅ | Orchestrator, model router (local + free cloud), memory layers, feedback lessons, web dashboard, CLI | You chat in the dashboard, Vision remembers you across days, and a 👎 correction changes later answers |
| **2 · Researcher** ✅ | Web research with cited answers, deep reports, research library, news topic watches | "Who won the last F1 race?" gets a correct, current answer with real sources |
| **3 · Coder** ✅ | Repo understanding, Docker sandbox, write/test/diff loop, GitHub helper (push / PR), fixing from test errors · *reviewing others' PRs moved to later* | Vision fixes a real bug in one of your repos and the tests pass |
| **4 · Operator + Scheduler** ✅ | Tray app at login, on-demand file organizer (plan → approval → undo), PC health, scheduled tasks and reminders, daily briefing · *file-change watchers moved to later* | The morning briefing arrives by itself |
| **5 · Phone + voice** ✅ | Phone via Tailscale (dashboard as an app) + ntfy pushes with Approve / Deny, voice with hotkey and wake word "Vision" (Telegram replaced by your choice) | "Vision, what's on today?" works out loud, and approvals work from your phone |
| **6 · Self-improvement** ✅ | Self-made skills (Docker, your approval), dataset review, first LoRA fine-tune on Kaggle, 61-check evaluation | Vision uses a tool it wrote, and `vision:latest` runs in Ollama |
| **7 · MCP** ✅ | Vision as an MCP server (stdio + HTTP) and client (GitHub, shared folder), Connector specialist, approvals for outside tools | VS Code answers with Vision's research and memory, and Vision lists your GitHub issues/PRs and reads a file in `workspace/shared` through MCP, with approval cards for writes |
| **8–13** ✅ | Reliability, weekly recap, CI + GitHub watcher, screen helper, study / quiz, PR reviewer (designs in `docs/ideas/`, reports in `docs/reports/`) | See each report |
| **14 · Speed + trim** ✅ | No new features: clean up the code, then make answers faster | Timings drop, eval ≥ 58/61, tests green, fewer lines |
| **15 · Code questions** ✅ | Files found by meaning, only those shown, the Coder's answer shown directly | ≤ 15 s and the right file 9/10 on 10 fixed questions |
| **16 · Free APIs** ✅ | Free cloud models (Groq, Gemini, OpenRouter) as fallbacks and for public-data jobs, Tavily search when the free engines fail, a health check per API | With keys in `.env`, a deep report and a PR review use a cloud model; with none, everything still runs locally; tests mock every API |
| **17 · Model choice** ✅ | Auto mode: personal or easy → local, otherwise the best free cloud model, ranked by quality (weekly eval), speed, recent failures and quota left | A personal message never leaves the PC (tests), a hard general one goes to the best-ranked cloud model, and the ranking follows a busy or rate-limited service |
| **18 · New projects** ✅ | Build a new project from Chat: interview with buttons, plan, own folder and repo, tests in Docker; ask when a code request is unclear | "Build me a simple Rasa bot" ends in a new project in Desktop\Projects whose tests run in Docker, after questions and a plan you approved |
| **19 · Skills** ✅ | Written guides chosen in code per task, public SKILL.md import after approval, new guides learned from tasks | A task follows its guide (e.g. a bug fix starts by reproducing it) |
| **20 · Learning nights** ✅ | At night, learn from its own mistakes and practise coding (quality, optimization, speed); keep a fix only if a held-out check improves; text fixes kept with Undo, code fixes on a branch | A night runs on its own: a seeded mistake gets a kept fix that raises the check-half score, a bad fix is dropped, Undo works, practice scores are charted, and the morning card shows it all |
| **21 · Cloud grader** ✅ | A free cloud model grades a nightly coding + security quiz and your non-personal answers; weak spots become lessons kept only past the quiz's held-out half | A night grades the quiz and a real non-personal answer, a personal answer is never sent (tests), a seeded weak topic gets a kept lesson that raises the check half, the anchors catch a broken grader, and the morning card shows grades by topic |
| **22 · Buddy check-ins** | Vision speaks first: overnight learning, quiz cards due, CI broke, unfinished work; Chat + push, out loud when you are at the PC (not in games); "yes" starts the work | A check-in arrives by push and out loud while you are at the PC, stays silent during a full-screen game, never at night or more than twice a day, "yes" starts a Coder task with its approval cards, and "Less of this" mutes a kind |

## 4. Extra suggestions (optional, for later)
- **Evaluation set:** 30–50 of your real tasks re-run after every change, so
  you know whether Vision got better or worse.
- **Backup:** nightly encrypted backup of `memory/` (it becomes valuable).
- **Exam/study mode:** the Researcher can make quizzes from web sources on a course topic.
- **GPU upgrade path:** with 12–16 GB of VRAM, you could run 14B models locally
  and fine-tune locally. The architecture doesn't change; only the model router
  list does.

## 5. Open questions for Phase 1
- Dashboard front-end: simple (HTMX, Python only) or richer (React + Vite)?
- Which free cloud providers to sign up for first (each needs an account and an API key, which you create yourself).
