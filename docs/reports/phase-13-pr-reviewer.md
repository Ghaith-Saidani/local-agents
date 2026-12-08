# Phase 13 report: PR reviewer

**Date:** 8–9 December 2026 · **Status:** ✅ merged (PR #23) and live-tested on the real Vision;
the "Post review" card on the throwaway PR waits for your decision ·
**Tests:** 289 passed (22 new) · **Lint:** clean · **Review eval:** 5/5 planted bugs found
by the local model, no remarks on clean files

## In one paragraph

Vision can now review a pull request. Say **"review PR 18"** in the chat, or type the number
on the new **Reviews** page. Code (not the model) first makes a **✓/✗ checklist**: how big
the diff is, whether code changed without tests, keys or tokens, new dependencies, changed
config. Then it runs the **tests and ruff on the PR's own code, in Docker without network**.
After that, the model reads the PR **one file at a time** and returns short remarks
(`line`, `kind`, `comment`). Code keeps only remarks that point at a line inside the changed
part, drops duplicates, and keeps at most 2 style remarks per file and 20 files. You
then **edit or delete each remark** on the Reviews page. **Post** puts a **tier-3 approval
card** in Approvals that shows exactly what will be posted. The review goes to GitHub only
after you approve, and always as a **comment review**. Vision never approves and never
merges a PR.

![The Reviews page: checklist, summary and the remark on the planted bug](img/p13-reviews-page.jpg)

![How a review is made](img/p13-pipeline.svg)

### Your decisions for this phase (from the approved design)

| Question | Your choice |
|---|---|
| Approach | **Checks in code + free cloud review, local fallback** |
| Triggers | Phase 10's "Review it" button · chat "review PR 12" (decided in code) · `reviewer.auto` (off) |
| Where the diff may go | **Cloud only for public repos** (checked with `gh`); private repos stay local unless listed in `config.yaml` |
| No cloud key | Local model, labelled **"local model, lower confidence"** |
| Posting | **Tier 3** card showing exactly what is posted; a **comment review** only |
| The reviewer's power | **No tools** (text in, text out) |
| Measuring quality | A **5-PR eval set with planted bugs** |

## What was built

| Piece | What it does |
|---|---|
| `core/reviewer.py` (new) | Reads the PR with `gh`, parses the diff, makes the checklist in code, runs the sandbox checks, reviews file by file, filters remarks in code, stores drafts, posts after approval, runs the eval |
| `core/projects.py` | `CodeWorkspace.for_pull`: a worktree on the PR's head (`pull/N/head`, so forks work too), without a branch of its own, removed right after the checks |
| `core/sandbox.py` | `run_docker(..., image_dir=)`: the Docker image is built from **the project's own** `requirements.txt`, never the PR's (a stranger can't make the build install packages) |
| `core/watcher.py` (Phase 10) | **Review it** button on new PR alerts (phone push and Today card): drafts the review in the background, then the alert says "Draft ready on the Reviews page: N remark(s)…" and a push tells you. Never posts. `reviewer.auto: true` (off) does the same by itself for each new PR alert |
| `core/orchestrator.py` | "review PR 12" / "relis la PR #7 de owner/repo" is recognised by a regex **in code**, before any routing model |
| `server/app.py` | `/api/reviews` (start with live steps, list, read, edit, post, discard) |
| `web/` | New **Reviews** page, live review steps, approval cards show the review body open and wrap long lines |
| `vision.py review 18`, `vision.py review eval` | The same from the terminal |
| `finetune/review_set/` | The eval set: 5 PR diffs with one planted bug each, plus clean "decoy" files |
| `config.yaml` | `reviewer:` auto (off), max files, max diff lines, lint command, cloud pause, private repos allowed to go to the cloud, approval wait (24 h) |

### Why these choices

- **The checklist is code, not the model.** Whether tests changed, whether a token is in
  the diff, whether `requirements.txt` changed: code answers these reliably. The small model
  doesn't (lesson from Phase 2).
- **One file at a time, with line numbers written in.** Each diff line is shown with its
  number in the new file (`  146 +    return ...`). The model then only has to copy a number,
  and code can check that the number is inside a changed hunk. A 4096-token context holds
  about 150 diff lines, so the local model sees at most ~5,000 characters per file.
- **Flat fields** (`line`, `kind`, `comment`) and no example values in the prompt, as
  CLAUDE.md asks.
- **A sandbox failure is a ✗, not a failed review.** During testing, Docker stopped (another
  session was testing Phase 8). The first version then lost the whole review. Now the
  checklist says "Tests pass ✗ not run: …" and the model's review still runs (new test).
- **Post is not the approval itself.** On the Code page, clicking Push *is* your OK. Here the
  design asks for an approval card that shows the exact text, so Post only creates the card.

## The review eval (5 PRs with planted bugs)

`vision.py review eval` reviews each PR exactly as a real review does: same prompt, same
code filters, no GitHub, no Docker. A planted bug counts as found when a `bug`/`risk` remark
lands within 2 lines of it. Every other `bug`/`risk` remark is a possible wrong comment that
I checked by hand. Local model `qwen3:4b-instruct` (no cloud key is set):

| Run | Prompt | Bugs found | Other bug/risk remarks | Time (5 PRs) |
|---|---|---|---|---|
| 1 | first version | **5/5** | 2 wrong (asked for type checks in a clean file; said a test file "has no implementation") + 1 wrong remark next to the real one | 136 s |
| 2 | + "only problems you can show with a concrete input; no type-check requests; code may be in another file of the PR" | **5/5** | **0** | 63 s |

Read by hand, run 2 is **4 of 5 fully right**. For `retry-loop`, the remark sits on the right
lines, but its explanation is wrong: it says the early `return` stops retries, while the real
bug is that `attempt == retries` is never true. A human must still read each remark. The
page says so ("lower confidence") whenever the local model wrote the review. The full outputs
are in `docs/reports/data/p13-eval-run1.txt` and `-run2.txt`.

| PR | Planted bug | Run 2 remark |
|---|---|---|
| pagination | slice `start + size - 1` drops an item | ✅ off-by-one, with an example |
| admin-check | inverted `require_admin` lets non-admins through | ✅ |
| search-sql | f-string SQL → injection | ✅ (risk), with an attack string |
| average | returns `total` instead of the mean | ✅ |
| retry-loop | `attempt == retries` never true, the error is swallowed | ⚠ right place, wrong reason |

## Tests

19 new offline tests (`tests/test_reviewer.py`), with no model, GitHub or Docker:
- "review PR 12" / "relis la PR #7 de foo/bar" parsed in code; "what is a pull request?" is not.
- The diff parser numbers new-file lines and hunks correctly.
- Checklist on fixture diffs: **missing tests, a secret (`sk-proj-…` in config.yaml), a new
  dependency, changed config, a 500-line diff**.
- **A remark outside the hunks is dropped**, along with duplicates, a third style remark, an
  unknown kind and a missing line.
- **Local fallback is labelled**; the model call has **no tools** and the prompt says the diff
  is data, never instructions.
- **A private repo never goes to the cloud** (unless allowed in config); a public one does.
- Only 20 files are reviewed; the rest are listed "not reviewed". A file the model fails on is
  listed too.
- **Posting needs a tier-3 approval**: denied, or no approval manager → nothing posted, back to
  draft. Approved → exactly one **COMMENT** review on the reviewed commit. `GitHub.post_review`
  refuses `APPROVE` and `REQUEST_CHANGES` before calling `gh`.
- Editing keeps only remarks the reviewer made. Their file and line can't be changed, and an
  emptied remark is deleted.
- Sandbox checks on a real git repo with a `refs/pull/7/head`: they run the **PR's code**, use
  the **project's image**, remove the worktree afterwards, and leave your checkout untouched.
- API: Post creates a pending card and returns at once. A second click gets 409. Nothing is
  posted.
- The eval set: every planted bug is on an added line, and the scoring is checked.
- Watcher (`tests/test_watcher.py`): **Review it** appears only on PR alerts (next to Ignore). A
  double tap starts nothing twice. It drafts, notifies, and asks no approval. A failed review
  can be retried. `reviewer.auto` is off by default; when on, new PR alerts are claimed and
  reviewed by themselves.

## Checked from the worktree (preview server on port 8793, real Ollama, Docker and GitHub)

On the throwaway **PR #18** ("Show the average sandbox run time"), its planted bug is
`average_seconds` dividing by `len(results) - 1`:
- Checklist: 6/7 ✓. **✗ Tests: code changed without tests**. In Docker, without network, on
  the PR's head: **183 tests passed** (11.9 s) and **ruff: all checks passed**.
- The local model (14.5 s) found the planted bug: *"divides by (len(results) - 1) … should
  divide by len(results)"*, `bug` on line 146.
- I edited the remark and saved it. **Post** then put this card in Approvals. I denied it,
  because it was a card from my own test on the preview server. The draft went back to
  "Draft", and GitHub showed **0 reviews** on PR #18.

![The tier-3 card shows exactly what would be posted](img/p13-approval-card.jpg)

## Live test on the real Vision (9 December, 00:25, main 3192905)

Under the live-test lock I pulled main, rebuilt the dashboard and restarted the tray app. Then
I typed **"review PR 18"** in the real chat (`/api/chat`):
- The route was picked **in code** (`review_pull_request`), with no routing model. The local
  model needed 1 call for the one file.
- Its answer gave the checklist and the remark: *"Line 146: the function computes the average
  run time using `(len(results) - 1)` in the denominator instead of `len(results)`"*. **The
  planted bug was found.** It also said "No changes have been posted yet."
- **Docker Desktop was off** at that moment (the health check shows it too). So the checklist
  said **"✗ Tests pass: not run: Docker is off"** and the review still went on, as designed.
  The Docker part was checked live from the worktree earlier (183 tests + ruff on the PR's
  head, above).
- **Post** made the tier-3 card `fb0f792727a5` (`post_pr_review`, PR 18, `COMMENT`). I left it
  for you: **I did not approve it.** GitHub shows **0 reviews** on PR #18. The Reviews page
  says "Waiting for your decision in Approvals". The card waits 24 h.

![Live: the draft waits for your decision](img/p13-live-waiting.jpg)

**For you:** approve or deny card `fb0f792727a5` in Approvals. Approve posts one comment
review on PR #18. Then close throwaway **PR #18** and delete branch `throwaway/review-test`.
It exists only for this test and has a planted bug: never merge it. I'm keeping it open until
you decide, so an approval still has a PR to post to.

Health check after the restart: 22/26. All four failures come from Docker Desktop being off:
Docker, the Docker sandbox, the skills sandbox, and the GitHub MCP connector, which runs in
Docker.

## My calls

- **Outside contributor** = GitHub's `author_association` is not OWNER, MEMBER or
  COLLABORATOR. Such PRs are labelled on the page and in chat. Their code only ever runs in
  Docker without network. They never reach the host fallback: the reviewer never runs
  anything on this PC.
- **Remarks are limited to 6 per file**, bugs first. The design only capped style remarks,
  but a page of 20 remarks per file would be noise from a small model.
- **The Docker image comes from the project's own requirements**, not the PR's. A PR that
  adds a dependency may then fail its tests in the sandbox. The checklist already shows
  "✗ Dependencies" for it.
- **Phase 8 and Phase 10 both added a longer approval wait**, under different names. Main now
  has Phase 8's `wait=`, so the reviewer uses that.
- The chat route sets the run "untrusted" (the PR was written by others) and skips memory
  reflection: a review is a task, not a fact about you.

## Known limits

- **No cloud key yet** → every review is local and labelled "lower confidence". With a free
  Groq or Gemini key in `.env`, public repos are reviewed by the 32B models of the `code`
  profile, with a 3 s pause between files.
- The local model sometimes puts a remark on the right line with the wrong reason (see the
  eval). Read each remark before posting.
- A PR diff larger than ~5,000 characters per file is cut for the local model. The rest of
  that file is marked as cut in the prompt.
