# Phase 13 · PR reviewer

**Goal:** every PR on the user's repos gets a clear checklist and a useful draft review;
**nothing is posted on GitHub without the user's OK**.

## Approaches considered
- **Checks in code + free cloud review, local fallback (chosen).**
- Local only (qwen3:4b): private but shallow, sometimes wrong remarks.
- Code checks only: reliable checklist, not really a review.

## Findings
- qwen3:4b got 3/4 on code-edit tests (Phase 3); reviewing is harder and 4096 tokens hold ~150
  diff lines.
- The `code` profile already lists free 32B models (Groq qwen3-32b, Gemini Flash, OpenRouter
  qwen-2.5-coder-32b:free), but **no cloud API key is set in `.env` yet**: the user must create a
  free Groq or Gemini key. Until then everything falls back to local, labelled as such.
- `local-agents` is public → sending its diffs to a cloud model reveals nothing new.

## Design
1. **Trigger:** the Phase 10 watcher offers "Review it" for a new PR; chat "review PR 12"
   (decided in code); `reviewer.auto: true` (off by default) reviews own-repo PRs by itself.
2. **Checks in code** (Docker, no network, a Coder worktree on the PR branch): tests, `ruff`,
   diff size, code changed without tests, secrets (keys/tokens), new dependencies, changed config
   → ✓/✗ checklist at the top.
3. **AI review, one file at a time:** diff of one file + PR title → flat fields `line`, `kind`
   (bug | risk | unclear | style), `comment`. Code keeps only lines inside the changed hunks,
   drops duplicates, ≤ 2 style remarks per file, ≤ 20 files (rest listed "not reviewed").
   No key / quota used → local model, review labelled "local model, lower confidence".
   **Only public repos go to the cloud** (visibility checked with `gh`); private repos stay
   local unless allowed per repo in config.
4. **Draft → post:** a **Reviews** page shows checklist, summary and comments on their lines; the
   user edits or deletes each. **Post** is tier 3 (approval card shows exactly what will be
   posted), as a comment review. Vision **never approves and never merges** a PR.

## Safety
The reviewer has **no tools** (text in, text out); strangers' PRs are marked "outside
contributor"; their code runs only in the no-network Docker sandbox.

## Files
New `core/reviewer.py`, `web/` Reviews page. Changed `core/coder.py` (worktree + sandbox for PR
branches), `core/watcher.py` ("Review it"), `core/orchestrator.py` (review route),
`server/app.py`, `config.yaml` (`reviewer:` auto, max files, cloud per repo).

## Risks
Free-tier tokens per minute → files sent one by one with a pause. **Measure quality:** a small
review eval set of 5 PRs with planted bugs (bugs found, wrong comments).

## Tests
Offline: checks on fixture diffs (secret, missing test, new dependency); a comment outside the
hunks is dropped; fallback label; private repo never goes to cloud; posting needs approval; a
stranger's PR never gets tools. Live: a throwaway PR with a planted bug → a draft that finds it
→ posted only after the user's approval; close and delete the throwaway PR after.

**Done when:** a real PR gets a checklist and a draft that finds the planted bug, posted only
after approval.
