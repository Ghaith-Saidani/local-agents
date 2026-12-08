# Phase 10 report: CI + GitHub watcher

**Date:** 8 December 2026 · **Status:** ✅ merged ([PR #15](https://github.com/Ghaith-Saidani/local-agents/pull/15),
live-test fixes [PR #25](https://github.com/Ghaith-Saidani/local-agents/pull/25)), live-tested · **Tests:** 217 passed (19 new) · **CI:** green on GitHub · **Health check:** 26/26 · **Lint:** clean

## In one paragraph

Your repository now has **CI**: every push and pull request runs `ruff` and the offline
tests on GitHub's machines (free for a public repo, about 30–45 seconds). And Vision now
**watches GitHub for you**. Every 10 minutes, plain code (no model, no Docker) asks the `gh`
CLI you are already logged in to: did a CI run fail? Did someone open an issue or a PR? Were
you mentioned, asked for a review, or answered? Anything new reaches your phone **once**. At
night (23:00–07:00) it waits for the **GitHub** section of your morning briefing instead.
A failed run on **main or one of your own branches** comes with a **Fix it** button. The
Coder gets the failed log, works on its own branch, tests in Docker, and the pull request
waits for **your approval**. A stranger's PR is **reported only**: its text never reaches a
model.

![How the watcher works](img/p10-flow.svg)

### Your decisions (from the design)

| Question | Choice |
|---|---|
| Where tests run | **GitHub Actions** (free for a public repo; PRs show a ✓ or ✗) rather than Vision's Docker |
| How Vision watches | **Code + `gh`**, no model and no Docker (the GitHub MCP server starts a container per use: too heavy every 10 minutes) |
| What counts | failed CI runs, new issues and PRs by others, mentions / review requests / replies |
| Quiet hours | **23:00–07:00**: no push, a GitHub section in the morning briefing |
| Fix it | only for failures **on main or your own branches**; the PR is **tier 3** (your approval) |
| Strangers | **report only** (their logs could carry instructions for a model: prompt injection) |

### Goals and results

Live test on a throwaway branch `throwaway/phase10-broken-ci`: one commit adding
`add(a, b)` that returns `a - b`, and a test that expects `add(2, 3) == 5`. It ran during the
day, so quiet hours did not apply and nothing in the config was changed.

| Goal | Result |
|---|---|
| **CI is green on GitHub** | ✅ on every PR of this phase (28–44 s per run) |
| **A broken commit reaches the phone within 10 minutes** | ✅ pushed at **17:06:24**, CI failed at 17:06:56, Vision's check found it at **17:15:55**. ntfy received "GitHub · CI failed on throwaway/phase10-broken-ci", priority high, with **Fix it** and **Ignore** buttons (checked on ntfy's server) |
| No double start | ✅ a second Fix it press right after the first was refused: "'fix' is not available for this alert" |
| **Fix it → a working fix** | ❌ first try, then ✅ after a fix (below): the Coder started from the failed branch (`vision/fix-ci-13-c606c0`), changed `a - b` to `a + b` on its **first attempt**, and the tests passed in **Docker**. 77 seconds in total |
| **The PR waits for your approval** | ✅ tier-3 card "watcher wants to run open_pull_request" (below), also pushed to the phone with Approve / Deny. **I did not approve it**: approval cards are your decision (`CLAUDE.md`) |
| Clean up | ✅ throwaway branch deleted on GitHub and here, both Coder tasks discarded (worktrees and branches removed). No throwaway PR was ever opened |
| Health check | ✅ 26/26 (the new "GitHub watcher" check included) |

![The approval card for the fix's pull request](img/p10-approval.png)

### What the first Fix it showed, and the fixes ([PR #25](https://github.com/Ghaith-Saidani/local-agents/pull/25))

The first Fix it **failed** after 3 attempts. Every part of the chain worked (failed log, the
failed branch fetched, a new worktree, the failure reproduced in Docker), but the model sent
the line it wanted (`return a + b`) as the text to replace, 3 times. Looking at its prompt
showed why: **the broken file was not in it**. Pytest names only the test file
(`tests/test_throwaway_math.py:5`), so the Coder showed the model the test, never the code
being tested. It had to guess.

1. **The Coder now also shows the project modules that a named file imports.** A failing test
   imports the code it tests, and that's usually where the bug is. Offline with the same model,
   the fix then worked on the first attempt. This helps every coding task that starts from a
   failing test, not only Fix it.
2. An edit whose "old" and "new" texts are the same is refused with a clear message (it used to
   say "not found").
3. The CI log given to the model drops each step's header (the shell and ~10 lines of
   environment) and colour codes that `gh` prints as text (`^[[36;1m`).
4. If Vision restarts while a fix runs or its card waits, the alert offers Fix it again
   (before, it stayed stuck at "waiting for your approval" with no button).

### What is left for you

- **The approval card `816b6e862401`** (open a PR from `vision/fix-ci-13-c606c0` into the
  throwaway branch) is **moot**: the test is over, so its branch and task are already deleted.
  **Deny** it or let it expire (12 hours, or at Vision's next restart). Approving it would only
  fail with an error.
- The first alert stays on the GitHub card as "waiting for your approval" until then. After
  Vision restarts, it shows "fix not pushed" and you can **Ignore** it.

---

## Step 1: CI on GitHub

`.github/workflows/ci.yml` runs on **ubuntu** for every push and every PR: install
`requirements.txt`, `ruff check .`, `pytest -q`. The tests were already offline (no Ollama,
no internet, no Docker), and Windows-only packages already had `sys_platform` markers, so
nothing else had to change. A run takes **28–44 seconds** (pip cache on). A newer push to the
same branch cancels the older run.

## Step 2: the watcher (`core/watcher.py`)

Every 10 minutes, inside the server's background loop (paused with "Pause scheduled tasks"):

| Source | `gh api` path | Becomes an alert when |
|---|---|---|
| CI runs | `repos/<repo>/actions/runs` | a run **completed** as failure, timed out, or failed to start |
| Issues and PRs | `repos/<repo>/issues` (PRs are in it too) | opened by **someone else** (what you open yourself is no news) |
| Notifications | `notifications` (all your repos) | reason is a mention, review request, reply, or assignment. "Subscribed" noise is skipped; CI notifications too (the runs cover them) |

- **Never twice:** each alert has a key (`run:<repo>:<id>:<attempt>`, `pr:<repo>#12`,
  `notification:<id>:<time>`…) stored in SQLite with `INSERT OR IGNORE`. A re-run of the same
  CI run is a new attempt, so it can alert again; a new reply on the same thread too.
- **No flood on day one:** the first start is written down; anything older is not news.
- **Cheap:** each answer comes with an **ETag**. The next check sends it back, and GitHub
  answers **304 Not Modified** when nothing changed, which does not count against the rate
  limit. *(My call: the design said If-Modified-Since; GitHub gives no Last-Modified on an
  empty notification list, ETag works everywhere.)* A check takes about **3.5 s**, mostly
  starting `gh` 5 times.
- **No console window:** `gh` is started with Windows' `CREATE_NO_WINDOW`, so nothing flashes
  every 10 minutes when Vision runs in the background.
- **gh logged out:** the check fails quietly, the GitHub card shows the error, and Phase 8's
  "GitHub CLI logged in" health check warns you.

### Quiet hours

An alert found between 23:00 and 07:00 is stored as **held**: no push. The morning briefing
gets a **GitHub** section listing them (then they become ordinary alerts on the card).
`quiet_hours: ""` in `config.yaml` turns this off.

## Step 3: buttons, Fix it, and safety

Each alert carries its buttons. They are listed in **one place** (`ACTIONS` in
`core/watcher.py`), and each button says in code **when it is offered**. The same check runs
again when it is pressed, so a button URL called directly cannot do more than the push could.
The phone push uses ntfy's **http buttons**, which call this PC through Tailscale, like the
Approve / Deny buttons (`ntfy_details: false` hides titles from the push).

| Button | Offered when |
|---|---|
| **Fix it** | a failed CI run, in the repo itself, on the **default branch** or **pushed by you**, for a repo that is a Coder project (`local-agents`) |
| **Ignore** | any open alert |

**Fix it**, step by step:
1. `gh run view <id> --log-failed`, trimmed: timestamps and colours removed, the **last
   3000 characters** kept (errors and test summaries are at the end; the 4B model shares a
   4096-token context).
2. The **Coder** starts a worktree **from the failed branch** as it is on GitHub
   (`git fetch origin <branch>`), on its own branch `vision/fix-ci-<run number>-<id>`, and
   runs its usual edit → test loop in Docker.
3. Tests pass → an **approval card** "open_pull_request" (tier 3). It waits **12 hours**, not
   the usual 5 minutes, because nobody is watching it live *(my call)*.
4. Approved → the PR is opened **into the failed branch** (main, or your feature branch).
   Not approved, or the Coder failed → the card shows why, and **Fix it** can be pressed again.

Pressing Fix it twice does nothing the second time: the alert becomes "fixing" the moment the
button is pressed. Fix it waits for any other coding task first (one GPU, one model).

**Strangers:** a run from a fork, or a branch pushed by someone else, gets only **Ignore**.
Its log is **never read** (a test checks that `gh run view` is never called). New PRs and
issues are only shown, never given to a model. Phase 13 adds "Review it" for PRs, with its
own safety rules.

## Step 4: the GitHub card

The Today page has a **GitHub** card: what is watched, when it last checked, the alerts with
their state ("arrived during quiet hours", "the Coder is fixing it…", "waiting for your
approval", "pull request opened"…) and their buttons. ↻ checks now.

![The GitHub card during the live test](img/p10-card.png)

*(The status line then repeated itself, "waiting for your approval … Waiting for your
approval". It now shows the fix's branch instead.)*

## Tests

19 new offline tests, with recorded `gh` answers (2 of them added after the live test: the
Coder shows the code a failing test imports; a fix cut by a restart can start again):
- a failed run alerts **once**; green runs and runs from before the start never; the second
  check uses the ETag and gets the 304;
- Fix it only for main / your own branch; never for a collaborator's branch or a fork; refused
  in code even when called directly; a stranger's log is never read;
- issues and PRs by others alert, yours don't; notification reasons are filtered;
- quiet hours hold alerts and the briefing lists them once;
- Fix it gives the Coder the log, the right base branch and branch name; the PR needs a tier-3
  approval that waits 12 hours; no approval → no PR; a failed fix asks nothing;
- the push's buttons call the PC; titles hidden when details are off;
- the Coder can start from a GitHub branch and its PR goes back there (real git, local remote);
- the API refuses Fix it for a stranger and unknown buttons.

## Files

New: `.github/workflows/ci.yml`, `core/watcher.py`, `tests/test_watcher.py`.
Changed: `core/coder.py` and `core/projects.py` (start from a GitHub branch, `base` column,
PR into it), `core/approvals.py` (uses main's `wait`), `core/phone.py` (GitHub push),
`core/briefing.py` (GitHub section), `core/orchestrator.py`, `server/app.py` (poll + 3
endpoints), `core/health.py` (watcher check), `config.yaml` (`watch.github`), the Today page.

## Known limits

- A pending approval card is expired when Vision restarts (cards wait in memory). The alert
  then shows "fix not pushed · Vision restarted…" and offers **Fix it** again (fixed in the
  PR #25: before, it stayed stuck at "waiting for your approval" with no button).
- Issue titles pass through ntfy.sh in the push (public repo); `ntfy_details: false` hides them.
- Only `local-agents` can be fixed (the only Coder project); other repos are watched only.
