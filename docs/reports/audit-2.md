# Second code audit (December 2026)

**Goal:** go through the whole project again after Phases 8–15 and the wake-word fix, to
find bugs, privacy or security gaps, and stale docs, then fix them **without changing
what Vision does for you**.
**Branch:** `audit/hardening`. The first audit, after Phase 7, is
[audit-2026-12-08.md](audit-2026-12-08.md).

## In short

- The code was in good shape: **305 tests passed**, `ruff check` and `ruff format --check`
  were clean, the dashboard built with no TypeScript error, and the health check passed
  **26/26**. `pip check` found no broken dependency, and every package in
  `requirements.txt` is used.
- I found **8 things to fix**: 1 high, 4 medium, 3 low. You chose to fix all of them.
- **The main fix:** a website open in your browser could, with a trick called DNS
  rebinding, read your memories and press Approve on an approval card. The server now
  answers only this PC and your Tailscale name.
- **Screen text no longer goes into the logs**, and long jobs (the Sunday eval, the
  briefing) no longer hold up reminders.
- **3 new tests**, and one test made stricter. There are now **308 tests**.

![What was found and what each fix stops](img/audit-2-findings.svg)

## How the audit was done

1. **Read first, change nothing.** I read the parts that guard you (approvals, the agent
   loop, routing, the API, the MCP gate, web fetching, the screen helper, the scheduler)
   and skimmed the rest. Then I ran the automatic checks: tests, ruff (lint and format),
   the TypeScript check and dashboard build, `pip check`, an import check for every
   package, a search of the whole git history for keys and personal addresses, and the
   live health check.
2. **Read the logs.** I counted every kind of event in `logs/` since 30 November, and
   looked at errors, broken lines and anything that held personal text.
3. **You chose what to fix.** I showed you a short list ranked by severity. You picked
   "all of them".
4. **Small steps, each one checked.** Every bug fix has a test. I checked that each test
   fails on the old code, then passes on the new one.

## What changed and why

### 1 · Other websites can't use Vision's API (high)

The dashboard API listens only on `127.0.0.1`, so other computers can't reach it. But
**your own browser can**, and any page you visit runs in it. A page can make its own
domain point at `127.0.0.1` for a moment (this is called *DNS rebinding*). The browser then
treats Vision's API as part of that page's site, so the page could read your memories
and conversations, list waiting approval cards and press Approve on them.

The fix is a small check in front of every request (`LocalOnly` in `server/app.py`):

- the address the request was sent to (its `Host`) must be this PC (`127.0.0.1`,
  `localhost`) or your Tailscale name (`….ts.net`, or the one in `PHONE_URL`);
- a request that changes something (POST, PATCH, DELETE) and comes from a page of another
  site (its `Origin`) is refused too.

The dashboard, the tray, the voice assistant, the MCP clients and the phone's push
buttons all still work: they use these names, and the push buttons send no `Origin`.
Every refused request is logged as `api_refused`.

### 2 · Screen text stays out of the logs (medium)

The screen helper never saves the picture, and the text it reads is meant to stay only in
that day's Screen conversation. But the agent loop wrote the start of every question to
the logs, **with up to ~200 characters of the screen text** (seen on 9 December: the text
of an email). Logs are kept 30 days, and deleting the Screen conversation did not remove
them. Now a screen question is logged only as `(screen question)`.

### 3 · Long jobs no longer hold up reminders (medium)

One loop runs every scheduled job, every topic watch and the GitHub check, **one after the
other**. So while the Sunday eval ran (71 checks) or the morning briefing searched the
web, a reminder due at that time waited until it was over, and so did the GitHub check.

Now reminders still run at once inside the loop, and the long jobs and topic watches run
in the background, **still one at a time** (one GPU, one model, as before). A job is
marked as running as soon as it is queued, so it is never started twice.

### 4 · Log lines are no longer cut in two (medium)

On Windows, two threads that add a line to the same file at the same time can write over
each other. The logs had **39 broken lines**. Writing a line now takes a lock.

### 5 · Tests no longer write into your logs (medium)

The tests (and the health check, which runs them) wrote their made-up events into the
real `logs/` folder: about **21,000** fake `download_retry` lines, plus fake errors such as
`job_error`, `github_poll_error` and `mcp_refused`. That made the real logs hard to read.
Every test now logs to its own temporary folder (`log_folder` in `tests/conftest.py`).

### 6–8 · Docs and CI (low)

- **README:** the status line and report links stopped at Phase 7. They now list
  Phases 8–15, the three fixes since, and this report.
- **`docs/VISION.md`:** section 2.8 still said the model ran 66% on the GPU. It is 100%
  since Phase 14.
- **CI** (`.github/workflows/ci.yml`) now also runs `ruff format --check .`, so formatting
  can't drift.
- **`CLAUDE.md`** notes the audit, the test log folder, and that API tests must use
  `base_url="http://127.0.0.1:8765"`.

## Found, but not changed

- **The web fetcher checks a page's address, then connects again.** In between, a
  hostile site could switch its address to a local one. The risk is low: pages are only
  read, and the redirect and size checks still apply.
- **Memory was 98% used** during the health check (Vision, Ollama, Docker and the voice
  models together). Nothing failed, but it is close to the limit on a 24 GB PC.
- **`voice_wake_ignored` had not appeared yet:** the wake-word fix had run only about 20
  minutes when the logs were read. Sunday's recap is a good time to look again.
- **The ntfy topic is the only secret on push messages.** Whoever knows it sees the
  pushes, but the Approve / Deny buttons work only through your tailnet.

## Checks

| Check | Result |
|---|---|
| `ruff check .` and `ruff format --check .` | clean |
| `pytest -q` (Windows) | 308 passed (305 before) |
| `logs/` after a full test run | no new line (was ~230 per run) |
| `npm run build` (with `tsc --noEmit`) | OK |
| `healthcheck.py` (before the fixes) | 26/26 |
| `pip check` | no broken requirements |

After the merge, Vision is restarted on this code, and the health check and the phone
address (through Tailscale) are checked live.
