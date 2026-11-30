# Phase 1 report: brain, memory and dashboard

**Date:** 30 November 2026 · **Status:** ✅ complete · **Tests:** 26 passed ·
**Health check:** 8/8 · **Lint:** clean

## In one paragraph

Vision now has a **brain** that plans and delegates, a **memory** that remembers you
across conversations, a way to **learn** from your corrections, and a **web dashboard**
where you chat, watch every step live, approve risky actions and edit what Vision
knows. A **model router** picks a model for each task: fast and local by default, with
free cloud models only when you allow them. Your personal memories never leave the PC.

### Goals and results

| Goal ("done when…") | Result |
|---|---|
| You chat in the dashboard | ✅ |
| Vision remembers you across days | ✅ recalled your languages in a brand-new conversation |
| A 👎 correction changes later answers | ✅ the lesson was applied in the next conversation |

![Recall in a new conversation, answered in 1.1 s](img/p1-recall.jpg)

---

## How it fits together

![Phase 1 architecture](img/p1-architecture.svg)

![What happens when you send a message](img/p1-message-flow.svg)

---

## Step 1: Model router (the right model for each task)

**Why:** one model can't be best at everything. Small local models are fast and
private, while free cloud models are smarter but have limits and privacy costs.

Each request names a **profile**. The router tries that profile's models in order and
skips any that are not allowed, have no API key, or are rate-limited:

| Profile | Used for | Models, in order |
|---|---|---|
| `fast` | memory and lessons | local `qwen3:4b-instruct` |
| `general` | chat, cloud off | local `qwen3:4b-instruct` |
| `reason` | chat, cloud on | Gemini Flash → Groq Llama 70B → OpenRouter free → local |
| `deep` | hard problems (later) | Gemini Pro → Groq Qwen3 32B → local `qwen3:4b` (thinking) |
| `code` | coding agent (Phase 3) | Groq Qwen3 32B → Gemini Flash → OpenRouter coder → local |

**Privacy rule:** when ☁ Cloud is on for a conversation, the prompt only includes
*lessons*, never facts about you. Reflection and learning always run locally.

## Step 2: Memory

**Why:** "understands you" means remembering what matters, and letting you control it.

| Kind | Example | Comes from |
|---|---|---|
| profile | "The user codes mostly in Qt/QML and Python." | you, or Vision's reflection |
| episode | "2026-11-30: set up Vision." | reflection |
| lesson | "Show the content of any file before deleting it." | your 👎 corrections |
| skill | saved procedures | Phase 6 |

Each memory is stored with a **meaning vector**, so "which languages do I use?" finds
"codes in Qt/QML and Python" even with no shared words.

**Design change:** ChromaDB (a vector database) was planned, but **Windows Application
Control blocked one of its DLLs**. Rather than weaken a security setting, we store the
vectors in SQLite and search them with NumPy. For personal memory (hundreds to
thousands of facts) that is just as fast, with far fewer dependencies.

![The memory editor: everything is visible, editable and deletable](img/p1-memory.jpg)

## Step 3: Approvals (ask before risky actions)

Every tool has a **permission tier**:

| Tier | Meaning | Example | Behaviour |
|---|---|---|---|
| 0 | read | list or read files | automatic |
| 1 | workspace write | write a file in `workspace/` | automatic, logged |
| 2 | changes your things | (later: edit a repo) | **asks you** |
| 3 | irreversible | delete a file | **asks you** |

Unanswered requests are **denied after 5 minutes**, never approved by default.

![Live approval inside the chat](img/p1-approval-live.jpg)

![The Approvals page with history](img/p1-approvals-page.jpg)

## Step 4: The brain (orchestrator) and specialists

- The orchestrator receives your message plus the relevant memories and lessons.
- For actions, it **delegates** to a specialist. Phase 1 has the **workspace agent**
  (files); Phases 2–4 add the Librarian, Coder and Operator in exactly the same way.
- Every step (model used, tool called, result, approval) is streamed live to the
  dashboard.

## Step 5: Learning

1. **Reflection:** after each answer, the local model extracts at most 3 *new* lasting
   facts. It's told what is already known, and skips small talk and routine tasks.
2. **Feedback:** 👎 plus a correction becomes a short, general **lesson**, which is
   added to future prompts when relevant.
3. **Training data for later:** every rated answer is kept, ready for fine-tuning in
   Phase 6.

| Teaching Vision | What it learned |
|---|---|
| ![Writing a correction](img/p1-teach.jpg) | ![Lesson saved](img/p1-learned.jpg) |

## Step 6: Dashboard and terminal

- **Dashboard** (React + Vite, served by FastAPI at `http://127.0.0.1:8765`): Chat,
  Memory, Approvals and Models pages.
- **Terminal:** `vision.py chat`, `ask`, `memory`, `remember`, `forget`.

![Models page: provider status and usage](img/p1-models.jpg)

---

## Problems found while testing, and how we fixed them

### 1. The "thinking" model was far too slow

`qwen3:4b` always reasons before it answers, and can't be told not to. On the GTX 1650
it wrote 1,000+ hidden words per step, and one memory step **timed out after 5
minutes**. We switched the default to **`qwen3:4b-instruct`**: same size, no hidden
reasoning. The thinking model stays available for the `deep` profile.

![Speed comparison](img/p1-speed.svg)

### 2. Context window vs. GPU memory

A bigger context window needs more GPU memory, which pushes part of the model into
slower RAM. We measured three sizes and chose **4,096 tokens**: the smallest size that
fits Vision's prompts (memories, 12 history messages and tool descriptions). 8,192
tokens was clearly slower; small differences between runs are normal on a laptop GPU.

![Context window vs GPU share](img/p1-context.svg)

### 3. The same fact saved three times

Vision saved one fact in French, then twice more reworded in English. We measured the
real distances between memories (below) and fixed it in three ways:
- **all memories are written in English**, so translations match;
- **the duplicate threshold was raised to 0.18**, which catches rewordings while
  keeping different facts;
- **reflection is told what's already known**, so it doesn't repeat it.

![Memory distances and the duplicate threshold](img/p1-dedupe.svg)

### 4. Smaller fixes

| Problem | Fix |
|---|---|
| A folder was dropped when delegating (`notes/todo.txt` → `todo.txt`) | The brain is told to copy paths exactly |
| Answers said "The user uses…" instead of "You use…" | Memories are labelled as notes about the person being spoken to |
| Routine file tasks were stored as facts about you | Reflection now ignores routine actions |

---

## Quality pass before committing

| Area | What we did | Why it matters |
|---|---|---|
| **Linting** | Added `ruff` with strict rules; **0 warnings** | Catches bugs and outdated patterns automatically |
| **Formatting** | One consistent style for all Python files | Easier to read and review |
| **Thread safety** | Memory search and saving now use a lock | Prevents a crash when two requests save memories at once (new test, 40 parallel saves) |
| **Transactions** | Multi-step writes (delete a conversation, add a message) are all-or-nothing | No half-deleted data after an error |
| **Database speed** | SQLite WAL mode | Faster writes; reads never wait for writes |
| **Connections** | The health endpoint reuses one Ollama client | No new connection every 4 seconds |
| **Simpler code** | Removed unused parameters; simplified chat event handling | Less code to maintain |

### Final numbers

| Check | Result |
|---|---|
| Offline tests | **26 passed**, 5 runs in a row |
| Health check | **8/8** |
| Speed | **21.9 tokens/s** |
| Typical model call | **about 3 s** (26 calls, 100% success) |
| End-to-end agent task | **5.2 s** (was 38.8 s in Phase 0) |

---

## Known limits

- **Cloud models are untested** until you add free API keys to `.env`. If a model name
  has changed at a provider, the router skips it and moves to the next.
- A **4B local model** is good at chat and tools but can still make mistakes, which the
  step view and 👎 lessons help catch.
- The **step view** of past answers is only kept while the page is open.

## Next: Phase 2, the Librarian

Index your Documents, OneDrive and code projects, and answer questions with links to
the source files. It reuses this phase's memory vectors, router and dashboard.

## Files added or changed

`core/router.py` · `core/memory.py` · `core/approvals.py` · `core/agent.py` ·
`core/orchestrator.py` · `tools/memory_tools.py` · `server/app.py` · `vision.py` ·
`web/` (dashboard) · `tests/` (26 tests) · `config.yaml` · `pyproject.toml`
