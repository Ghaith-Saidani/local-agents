# Phase 10 · CI + GitHub watcher

**Goal:** hear about what matters on GitHub without opening it, and fix a broken build with
one tap (still approved before anything is pushed).

## Approaches considered
- **GitHub Actions CI + watcher (chosen):** tests run on GitHub's machines, free for a public repo.
- Vision as local CI (tests in its Docker sandbox on each new commit): uses the PC, needs
  Docker on, and PRs show no status on GitHub.
- Watcher only: misses the most useful alert ("your tests broke").

## Findings
- The repo has **no CI** today (no `.github/workflows`).
- The GitHub MCP server starts a Docker container per use: too heavy for a 10-minute poll.
- Watching is yes/no logic: **code + the `gh` CLI** (already logged in), no model, no Docker.

## Design
1. **CI:** `.github/workflows/ci.yml` runs `ruff check .` and `pytest -q` on ubuntu for every
   push and PR (tests are offline; Windows-only packages already carry `sys_platform` markers).
2. **Watcher** (`core/watcher.py`), every 10 minutes through `gh api` (If-Modified-Since):
   notifications (mentions, review requests, replies), CI runs, new issues and PRs for the
   repos in `config.yaml` → `watch.github.repos` (default: `local-agents`). Seen ids stored in
   SQLite → never the same alert twice. Quiet hours 23:00–07:00: those items go to a "GitHub"
   section of the morning briefing instead of a push.
3. **Fix it:** a CI failure push/dashboard item has "Fix it" and "Ignore" (ntfy http actions
   through Tailscale, like approval buttons). "Fix it" gives the Coder the failed log
   (`gh run view --log-failed`, trimmed) on branch `vision/fix-ci-<n>`, tests in Docker;
   push and PR stay tier 3.
4. **Safety:** "Fix it" only for failures on `main` or the user's own branches. Strangers' PR
   logs are untrusted (prompt injection): reported, never acted on.

Approvals: watching is tier 0; "Fix it" starts a Coder task (which asks before changes);
commenting/closing issues is never automatic.

## Files
New `.github/workflows/ci.yml`, `core/watcher.py`. Changed `core/scheduler.py`,
`core/briefing.py` (GitHub section), `core/phone.py` (Fix it / Ignore push), `server/app.py`
(fix endpoint), `config.yaml` (`watch.github`), dashboard GitHub card.

## Risks
`gh` logged out → watcher silent (Phase 8 health check alerts on it). Issue titles pass through
ntfy.sh (public repo; `ntfy_details: false` hides details).

## Tests
Offline with recorded `gh` answers: no duplicates, quiet hours, Fix it only on main/own
branches, strangers' PRs never reach the Coder. Live: a throwaway branch with a deliberately
broken commit → push within 10 minutes; Fix it → approval card for a working fix; delete the
throwaway branch after.

**Done when:** CI is green on GitHub, a broken commit reaches the phone, and Fix it ends in a
PR the user approved.
