# Phase 2 report: web researcher and news

**Date:** 30 November 2026 · **Status:** ✅ complete · **Tests:** 45 passed ·
**Health check:** 10/10 · **Lint:** clean

## In one paragraph

Vision can now **research the web**. It searches, reads pages and answers with numbered
sources you can click. It also writes **deep reports** on bigger topics, keeps every
result in a searchable **Library**, and **follows news topics** for you, reporting only
articles you haven't seen. In chat, Vision decides **by itself** when a question needs
fresh information. Web pages are treated as untrusted from start to finish.

![A chat question answered from the web in 35 s, with every step visible](img/p2-chat.jpg)

### Goals and results

| Goal | Result |
|---|---|
| Quick answers with sources | ✅ ~35–90 s, numbered citations that link to the page |
| Deep research reports | ✅ ~2–3 min, 4 sections + key findings, 5–8 sources |
| Saved research library | ✅ every result saved, searchable instantly (accents ignored) |
| Topic watch / news digest | ✅ scheduled checks, only new articles, unread badge |
| Your personal files | ✅ **not** indexed, as you decided |

---

## Step 0: A change of plan, based on measurements

The original Phase 2 was a "Librarian" that would index your documents. We measured first:

| Measurement | Result |
|---|---|
| Files on Desktop / Documents / Downloads | ~250,000 / ~70,000 / ~1,450 |
| Embedding speed on the GTX 1650 | **~4 chunks per second** |
| Time to index all code on the Desktop | **days** |

With those numbers in front of you, you chose a different direction: **a web research
agent, not indexing of your files**. Git projects wait for the Coder (Phase 3).

## Step 1: Web access, safe by design

| Part | How it works | Why |
|---|---|---|
| Search | 5 free engines (Yahoo, DuckDuckGo, Google, Bing, Brave) **tried in turn**, plus Wikipedia | No account or key needed; each engine alone is unreliable |
| News | news search with a time limit (day or week) | For digests and current events |
| Page reader | downloads a page and keeps the main text; PDFs too | Readable text for the model |
| Address check | only **public internet** addresses; never `localhost`, your home network or `file://`; every redirect re-checked | A malicious page can't make Vision call Ollama, the dashboard or your router |
| Limits | 15 s timeout, 3 MB per page | One slow or huge page can't block a run |

![Search reliability: one engine vs. all five in turn](img/p2-search.svg)

## Step 2: The research pipeline

A small model makes mistakes if it has to drive a long research process alone. So the
**steps run in code**, and the model is only used for planning searches and for writing.

![The research pipeline](img/p2-pipeline.svg)

- **Quick answer:** 1–3 searches, ~4 pages, the best 4 passages, an answer with [n] citations.
- **Deep report:** 4 sub-questions, each with its own short keyword query; one section
  each; then a summary of the key findings.
- **News digest:** the latest articles on a topic, keeping only ones not seen before;
  3–6 cited bullets plus a "Why it matters" line.

![A deep report being researched live](img/p2-live.jpg)

![The finished report in the Library, with clickable citations](img/p2-report.jpg)

## Step 3: Library and news watches

- Every answer, report and digest is saved with its sources. A **full-text index**
  (SQLite FTS5, accent-insensitive) makes past research instant to find, and Vision
  checks it in chat before searching again.
- **Watches:** you follow a topic and choose how often (6 h, twice a day, daily, weekly).
  A background scheduler checks once a minute for due topics, and "Check now" runs one
  immediately. The News tab shows an **unread** badge.

![News: followed topics and a digest](img/p2-news.jpg)

## Step 4: Connecting it to chat, safely

![How a chat message reaches the web, safely](img/p2-routing.svg)

1. **Routing in code:** a quick check decides whether a message needs the web.
   On 5 test messages it chose correctly every time: no web for a greeting, an
   explanation or a haiku; web for the Bitcoin price and the latest Qt version.
2. **Untrusted runs:** once web text is in a run, saving a memory or writing a file
   needs your approval, and reflection learns only from **your** message.
3. **Invented sources are removed:** if Vision writes a source list without having
   searched, it's stripped and you're told.

---

## Problems found while testing, and the fixes

### 1. Vision invented an answer and its sources ⚠
The first chat test, "Who won the most recent F1 race?", got **0 tool calls** and an
invented answer with **two fake URLs**. The small model ignored the instruction to use
the research tool. **Fix:** the code decides when to research (step 4 above), and
unbacked source lists are removed. After the fix, the same question was researched and
answered correctly, with a real Yahoo Sports source.

### 2. Too slow
![Quick answer time](img/p2-speed.svg)

- Long prompts slow down writing on this GPU: a 2,300-token prompt wrote at 7.6 words/s
  against ~22 for short ones. **Fix:** 4 passages of ~900 characters instead of 6 of 1,200,
  plus a cap on answer length.
- The embedding model stayed on the GPU and squeezed the chat model. **Fix:** embeddings
  now run on the processor, which takes **61 ms**, faster than the GPU's 104 ms.

### 3. Searches returning nothing
Engines return nothing to bursts of parallel queries, and each engine alone failed
often. **Fix:** queries run one after another with a short pause, a shorter retry, and
five engines tried in turn: **6 of 6** test queries answered.

### 4. Answer quality

| Problem | Fix |
|---|---|
| Correct answer but no [n] citations | Rules moved **after** the sources (small models follow the end of a prompt best); if still none, every page given to the model is listed |
| A French report had a section in English | The writer is told the language explicitly (detected from your question) |
| "Latest Qt version" answered **6.5 (2023)**, which is outdated | For "latest/current" questions the plan adds the current year to a query → **6.12.1 (Nov 2026)**, correct |
| Unrelated pages (NFL, elections) read for a Qt question | News search only for real news; results sharing no words with the question are dropped |
| Garbled page titles | The search engine's clean title is used |

### 5. A small race condition
Adding a topic and the scheduler could both start the same check at once. **Fix:** the
topic is marked as running before the check is launched.

---

## Quality pass

| Area | Result |
|---|---|
| Tests | **45** offline tests (was 26): web safety (7 blocked address types), ranking, citations, digests, library, watches, routing, invented-source removal, approvals after web content |
| Lint / format | `ruff` clean, one consistent style |
| Health check | **10/10** with two new checks: web search works, and local addresses are blocked |
| Dashboard | type-checked build, no errors |

During the final health check, **a game was running on the GPU**, so its speed number
(10.9 tokens/s) is lower than usual (~20–22).

## Known limits

- **Speed:** a web answer takes 35–90 s locally. With a free cloud key and ☁ on, the
  writing step would be much faster (not tested yet: no keys).
- **Free search** relies on scraping public engines (via the `ddgs` library), which can
  break when an engine changes. Five engines in turn reduce the risk.
- The routing check adds **~2–6 s** to every chat message.
- Address checks happen before each download. A DNS trick that changes an address
  *during* a download is theoretically possible; it's a low risk for a personal tool.

## Next: Phase 3, the Coder

Point Vision at one of your Git projects to understand it, write and test code in a
Docker sandbox, review pull requests and diagnose errors. It reuses this phase's
routing, research (for documentation) and approvals.

## Files added or changed

`core/web.py` · `core/research.py` · `core/library.py` · `core/orchestrator.py` (routing,
research tools, safety) · `core/agent.py` (untrusted runs) · `core/router.py` (answer
length cap) · `core/memory.py` (CPU embeddings) · `server/app.py` (research, library,
watches, scheduler) · `vision.py` (research, library, watch, news) · `web/` (Library,
News, rich text with citations) · `tests/test_research.py` · `healthcheck.py` · `config.yaml`
