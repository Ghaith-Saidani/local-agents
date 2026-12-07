# Phase 7 report: MCP (Model Context Protocol)

**Date:** 7 December 2026 · **Status:** ✅ complete (both live goals reached) ·
**Tests:** 155 passed (Windows and Linux) · **Health check:** 19/20 (the miss is the GPU, see
*Known limits*) · **Lint:** clean

## In one paragraph

MCP is a common language that lets AI apps share tools. Vision now speaks it **both
ways**. **Other apps use Vision:** in VS Code, Copilot can now search Vision's memory, run
Vision's web research, or hand a whole request to Vision, through a small bridge
(`vision.py mcp`) or the `/mcp` address of the running Vision (with a secret token, and only
from this PC). **Vision uses other apps:** it talks to GitHub's official MCP server and to
the official filesystem server, which only sees one folder, `workspace/shared`. When your
message names GitHub or the shared folder, Vision hands the task to a small specialist that
has only those tools. Reading happens freely. **Anything that changes something waits for
your approval card**, as before.

![Copilot in VS Code answering from Vision's memory, through MCP](img/p7-vscode.jpg)

### Your decisions for this phase

| Question | Your choice |
|---|---|
| Which direction | **Both**: Vision as a server and as a client |
| What other apps may use | **Research + library**, **memory** (search + add), **ask Vision + your skills**. Reminders and PC health stay inside Vision |
| How they connect | **stdio and HTTP**. HTTP needs a **token** and works **only from this PC** (not over Tailscale) |
| Risky actions from other apps | **The same approval cards** (dashboard and phone) |
| Outside servers | **GitHub** (official Docker image, token from your **`gh` login**, never written to a file) and **filesystem** limited to **`workspace/shared`** |
| How Vision picks an outside tool | A **specialist per server**, and **code decides** when a message is for it |
| Tiers for outside tools | **Read-only tools run freely; all others ask you** (tier 2); one tool can be changed in `config.yaml` |
| Apps to set up | **VS Code** |
| Downloads | Python `mcp` SDK, filesystem server (npx), GitHub image (**73 MB**, more than the ~30 MB I estimated) |

### Goals and results

| Goal | Result |
|---|---|
| **VS Code uses Vision's tools** | ✅ Copilot (Agent mode) called `search_memory` and listed what Vision remembers; `research` checked over the same stdio bridge (answer with sources, 207 s) |
| **Vision lists your GitHub issues / PRs** | ✅ "No open issues or pull requests in local-agents", the same as `gh issue list` / `gh pr list` |
| **Vision reads a file in `workspace/shared`** | ✅ read `phase7-note.txt` word for word |
| **Writes need approval** | ✅ `create_directory` and `write_file` each showed a card; you approved both; `hello.txt` was written |
| Locked to this PC | ✅ no token → 401, wrong token → 401, an address from elsewhere → 403 (tests + health check) |

---

## Step 1: Vision as an MCP server

![The two directions](img/p7-mcp.svg)

`core/mcp_server.py` builds one MCP server with **7 tools**: `research`, `search_library`,
`search_memory`, `remember`, `ask_vision`, `list_skills`, `run_skill`. Each tool is marked
**read-only** or not, so apps that show this (VS Code does) can ask before using the others.

**Two ways in, one Vision:**
- **HTTP**: `/mcp` on the running Vision (`127.0.0.1:8765`). A small gate in front, written
  in code, checks three things: a token exists (otherwise 503: "run `vision.py mcp setup`"),
  the request comes from this PC (otherwise 403, so your phone on Tailscale can't use it), and
  the token matches (otherwise 401). Every call is written to the audit log.
- **stdio**: VS Code starts `python vision.py mcp`. This bridge doesn't run a second
  Vision. It passes every request on to `/mcp` and reads the token from `.env` itself, so
  **VS Code's config holds no secret** and approvals, memory and logs stay those of the
  running Vision.

`python vision.py mcp setup` makes the token (saved in `.env`, out of git, since the repo is
public) and adds Vision to VS Code's `mcp.json` (other servers in that file are kept).

`ask_vision` sends a message through the whole brain, as if you typed it in Chat. It opens a
conversation named "MCP: …" so you can see it in the dashboard. If that request leads to
something risky, the usual approval card appears.

A detail found while testing: when a tool failed, the SDK only said "Error executing tool".
The real cause was that **Ollama wasn't running** (memory search needs its embeddings). Tools
now return the real error and a hint: "Is Ollama running?".

## Step 2: Vision as an MCP client

`core/mcp_client.py` turns each server listed under `mcp.servers` in `config.yaml` into a
**connector**:
- **Started on first use** (Docker or npx, ~2–5 s) and kept running; its own messages go to
  `logs/mcp-<name>.log`.
- **Secrets never sit in `config.yaml`:** `${GITHUB_TOKEN}` is read from `.env`, and when it's
  missing, from `gh auth token` (your choice). The token only exists in memory and in the
  container's environment.
- **Tiers from the server's own hints:** tools marked read-only are tier 0, every other one
  is tier 2, which means an approval card.
- **Outside results are untrusted**, like web pages: after a connector ran, any later write in
  that run needs approval.

### How a message reaches GitHub

![Who decides what](img/p7-route.svg)

The lesson from Phase 1 still holds: the 4B model is good at **filling in a choice** and bad
at **picking among many tools**. So:
1. **Code** checks whether the message names a connector ("github", "issue", "PR", "shared
   folder", "dossier partagé"…). If not, routing is **exactly as before**. The route prompt
   is unchanged, character for character (tested), so the fine-tuned model and the eval set
   still match.
2. If yes, the router's fixed list of answers gets one more choice (e.g. `github`).
3. **Code** decides which tools the specialist gets: **read tools only**, unless the task
   asks for a change ("open a new issue", "comment", "écris", "crée"…). It also passes your
   GitHub login, which it asked the server for once at start, kept in memory only.
4. The specialist calls the tools. A write tool shows an approval card.

### Three problems found live, and the fixes

| What happened | Why | Fix |
|---|---|---|
| "github is not available: unhandled errors in a TaskGroup" | The SDK first probes for a newer protocol version. When the PC was busy, GitHub's server saw a **"duplicate initialize request"** and quit | Connect with the classic handshake (`mode="legacy"`); show the real error instead of "TaskGroup" |
| "request (5095 tokens) exceeds the available context size (4096)" | GitHub's 11 tools as given took **~20,000 characters** | Compact descriptions in code, fewer tools, read tools only for read tasks; results capped at 3,000 characters (figure below) |
| Vision looked for `local-agents/local-agents` | The model called `get_me` but **didn't use your login** as the owner | Code asks `get_me` once at start and writes "the user's GitHub login is …" into the specialist's instructions → correct owner on the next try |

![Schema sizes](img/p7-schema.svg)

(The 9,455 figure was measured with 8 tools. `search_issues` was then removed too, because
the model wrote search queries GitHub refused, so the final list is 7 tools: 5 read, 2 write.)

### The approval cards, live

The request "Create a file hello.txt in my shared folder…" went to the `files` specialist.
It first asked to create the folder (unnecessary: it exists, and its instructions now say so),
then to write the file. **You approved both cards**; the file holds exactly
"Hello from Vision, Phase 7.".

![The approval card for an outside tool](img/p7-approval.jpg)

![The answer after your approvals](img/p7-written.jpg)

### Not a memory: tasks done through connectors

My live tests showed that reflection turned connector tasks into "facts": *"The user has a
file named phase7-note.txt in their shared folder containing web content."* Phase 6 had the
same problem with skills. **A task isn't a fact about you**, so reflection is now skipped
after a connector run (tested).

## Step 3: The Connections page

A new **Connections** page shows whether the server is on (token set, address), and for each
connector whether it's connected, with its tools and tiers ("free" or "asks you"). There's
also a "Connect now" button. In the terminal: `python vision.py mcp status`.

![The Connections page](img/p7-connections.jpg)

## Quality pass

| Area | Result |
|---|---|
| Tests | **155** offline tests (was 137), 18 new: the server's tools and hints, memory search/add over MCP, `ask_vision` opens a conversation, unknown skill refused, **token / local-only / no-token gate**, the gate guards only `/mcp`, VS Code setup keeps other servers and writes no token, tiers from hints and overrides, secrets from `.env` then the command, missing secret reported, results marked untrusted, **routing offers a connector only when named**, **outside writes wait for approval** (and don't run when expired), read-only tools for read tasks, login context, readable tool errors, default route prompt unchanged |
| Linux (sandbox) | all 155 pass in Docker |
| Lint / format | `ruff` clean |
| Health check | **19/20**, two new and passing: MCP server (7 tools over HTTP, no token → 401) and MCP connectors (github 7 tools, 5 free · files 6 tools, 4 free). The miss: the model ran **0% on the GPU** (see below) |
| Dashboard | type-checked build; new **Connections** page |

## How to use it

```powershell
python vision.py mcp setup     # token in .env + Vision added to VS Code; then restart Vision
python vision.py mcp status    # what's connected, with tiers
```
- **VS Code:** Copilot Chat → Agent mode → ask "Use the vision tools to …".
- **In Vision's Chat:** "Which issues are open on my GitHub repo local-agents?", "What does
  notes.txt in my shared folder say?", "Écris … dans un fichier du dossier partagé" (approval).
- **Another outside server:** add it under `mcp.servers` in `config.yaml` (`command`, `args`,
  `words`, `description`; secrets as `${NAME}` from `.env`).

## Known limits

- **Slow on this PC today:** the GitHub question took ~2 minutes; the first specialist step
  alone took 89 s. The health check shows why: **Ollama ran the model 0% on the GPU**
  (2.1 tokens/s), even after a restart, and its log says "inference compute … cpu". Earlier
  phases ran 66% on the GPU. This happened outside Phase 7's code (a driver or Ollama update
  problem) and needs its own look.
- `research` over MCP can take minutes (207 s here). Some apps may give up waiting first.
  Its answer said Ollama's latest was v0.40.20-rc0, while v0.40.21 is installed here: the web
  source was behind.
- Write-intent words are a simple list (EN + FR). A read question with "added" also gets the
  write tools: harmless (they still ask you), just slower.
- The `files` specialist sometimes takes an extra step (it created the existing folder). Its
  instructions now say the folder exists.
- VS Code needs **Copilot** (free plan) signed in to call MCP tools. Other apps can use the
  same stdio command or the HTTP address.

## Files added or changed

| File | Change |
|---|---|
| `core/mcp_server.py` | **New**: Vision's MCP server, HTTP gate (token, local only), stdio bridge, token + VS Code setup |
| `core/mcp_client.py` | **New**: connectors (start on use, secrets, tiers, compact schemas, read-only unless a change is asked, login context, capped results) |
| `core/orchestrator.py` | Connector route (offered only when named), `route_template`, specialist run, no reflection after a connector task |
| `core/evals.py`, `core/finetune.py` | Use `route_template()` (same prompt as before) |
| `server/app.py` | `/mcp` behind the gate, session manager, `/api/mcp` status + connect |
| `vision.py` | `mcp` (stdio), `mcp setup`, `mcp status` |
| `healthcheck.py` | MCP server and connectors checks |
| `config.yaml` | `mcp:` section (GitHub, files) |
| `requirements.txt` | `mcp==2.3.0` |
| `web/src/pages/Connections.tsx`, `App.tsx`, `api.ts`, `styles.css` | Connections page |
| `tests/test_mcp.py` | **New**: 18 tests |
| `README.md`, `CLAUDE.md`, `docs/VISION.md` | MCP usage, safety rules, lessons, decisions |
