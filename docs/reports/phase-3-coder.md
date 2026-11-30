# Phase 3 report: the Coder

**Date:** 30 November 2026 · **Status:** ✅ complete · **Tests:** 64 passed (on Windows
and on Linux in Docker) · **Health check:** 12/12 · **Lint:** clean

## In one paragraph

Vision can now **work on your code**. You describe a change ("this test fails on Linux,
fix it"), and Vision makes a separate copy of the project on its own branch, finds the
relevant code, edits it, runs the tests in a **Docker container**, retries if they fail,
and commits only when they pass. You review the diff in the new **Code** tab and decide
whether to push or open a pull request. It also **answers questions** about the code,
and in chat Vision decides by itself when a message is about your project.

![A real bug fixed in one attempt: copy, failing tests, project map, edit, tests pass](img/p3-live.jpg)

### Your decisions for this phase

| Question | Your choice |
|---|---|
| Which projects | **Only `local-agents` for now** (more can be added in `config.yaml`) |
| Where code runs | **Docker; if Docker is off, ask first** before running on the PC |
| Git powers | **Own branch + local commits; push and PRs need approval; never merges** |
| Coding model | **Add `qwen2.5-coder:3b` and keep the better one** after a benchmark |

### Goals and results

| Goal | Result |
|---|---|
| Fix a real bug, tests pass | ✅ a real Linux-only test failure, fixed in one attempt (~1 min); all tests pass in Docker |
| Never touch your files | ✅ one git worktree per task; your folder and branch are untouched (tested) |
| Safe test runs | ✅ container: no network, 2 GB, 2 CPUs, 5 min; PC only after approval |
| Answer questions about the code | ✅ answers with `file:line` references, in your language |
| Push / PR | ✅ only on your click (dashboard), command (terminal) or approval (chat) |
| Review other people's PRs | ⏭ moved to later (not needed yet with a single project) |

---

## Step 1: Choosing the coding model (measured, not guessed)

You asked to add a code-specialised model. I downloaded `qwen2.5-coder:3b` and tested
both models on 4 small tasks (fix a crash, fix a slug function, add a function, fix a
clamp bug). Each answer was applied and **executed** to check it.

![Coding model benchmark](img/p3-models.svg)

The code model is 3× faster (it fits fully on the GPU) but got fewer edits right.
A wrong edit costs a whole extra test round (~1 min), so **`qwen3:4b-instruct` stays the
coding model**. `qwen2.5-coder:3b` is installed but unused (1.9 GB; can be removed).

## Step 2: Three walls around the Coder

![Where the Coder can act](img/p3-isolation.svg)

1. **Only enabled projects.** The Coder sees projects listed in `config.yaml` and nothing else.
2. **A separate copy per task.** A *git worktree* is a second working folder of the same
   repository. Each task gets one, on a new branch `vision/<task>`. Your checkout, your
   branch and any uncommitted work are never edited. File paths can't leave the copy,
   and `.git` is off limits.
3. **Tests in a throwaway container.** The image is built once from `requirements.txt`
   (52 s, rebuilt only when it changes); each run takes ~4 s. The container sees only
   the task copy, has **no network**, and is capped in memory, CPU, processes and time.
   Verified: a download attempt from inside fails, and the rest of the disk is invisible.
   If Docker is off, Vision **asks before** running anything on the PC.

Git: commits use your own git identity, with no AI credit lines. Push and pull requests
are separate steps that need your OK. There is no merge function at all.

## Step 3: The coding loop

![How the Coder works on a task](img/p3-loop.svg)

As in Phase 2, **the steps run in code**: the small model only picks functions and writes
edits. Key design choices:

- **Search/replace edits**, not whole files: the model copies a few exact lines and gives
  their replacement. Edits apply **all together or not at all**, and Python edits must
  compile before any test runs.
- **Project map:** one line per file listing what it defines. The model picks the relevant
  functions from it, even when your words don't match the code's names. Lines named in
  error messages and keyword matches (BM25) fill the rest.
- **The tests decide**, not the model: a run before any edit (baseline), then after each
  attempt. The project's formatter (`ruff format`) runs first, so edits match its style.
- **Retry from clean code:** a failed attempt is undone; the model sees the test output and
  what it tried, then tries again (3 attempts max). Nothing is committed unless tests pass.

## Step 4: Code page, terminal and chat

![Reviewing a task: status, branch, commit, test run, and the colored diff](img/p3-diff.jpg)

- **Code tab:** "Change code" or "Ask about code", live steps, task list, colored diff,
  last test output, and Push / Open pull request / Discard buttons (each asks to confirm).
- **Terminal:** `code`, `code-ask`, `tasks`, `diff`, `push`, `pr`, `discard`.
- **Chat:** the routing check from Phase 2 now has four outcomes: none, web, code question,
  code change. On 8 test messages (EN + FR) it chose **8/8 correctly**, in 2–6 s each.

![A code question answered in French with file references](img/p3-ask.jpg)

---

## Problems found while testing, and the fixes

### 1. The first fixes were too narrow
The first live fix blocked only paths starting with `C:/`, and used another quote style.
**Fixes:** the prompt now asks to fix the cause for *every* similar input, and the project's
formatter runs before the tests. The style issue is gone; the "narrow fix" tendency is a
real limit of a 4B model (see Known limits), and is why you always see the diff first.

### 2. Edits rejected: "text not found"
Two causes, both found in the logs: the model escaped line breaks twice (`\\n` instead of a
new line), and it copied lines with the wrong indentation. **Fix:** both are repaired
automatically, but only when the edit as sent doesn't match (so real `\n` in code is safe).
Same task afterwards: **1 attempt instead of 3, 58 s instead of 160 s**.

### 3. Questions answered from the wrong code
"How does the Coder decide which code to show the model?" got "I can't see that" because
keyword search found the wrong files. **Fix:** the project map (Step 3). Same question
afterwards: a correct answer pointing to `core/coder.py`. Two follow-up bugs: the model's
pick list was cut off (answer limit raised), and it sometimes returns whole map lines
(both formats are now accepted).

### 4. Chat called the Coder for general questions ⚠
"How do I reverse a list in Python?" made the brain call the code tools itself: 159 s
wasted. Same lesson as Phase 2: **the code decides, not the small model**. Code questions
and changes now go through the routing check only, which must see the project named.

### 5. Mistakes piled up across attempts
On a harder task, a broken first attempt stayed in place, and the next attempts failed to
edit on top of it. **Fix:** each retry starts from clean code (tested).

### 6. Backslashes in code written as JSON
On the harder task, the model wrote `'\'` (broken Python): a backslash inside code inside
JSON is easy to get wrong. **Fix:** Python edits are compiled *before* the tests; a broken
edit is refused at once with the exact line and a hint, saving a test run. The model got
the hint 3 times and still repeated the mistake: that's the model's limit, not the loop's.

### 7. The real bug, finished by hand
The bug Vision found and fixed (paths like `C:/...` not blocked on Linux) is real, but its
fix only covered `C:` and `/`. The general fix is one line, written by hand:
`PureWindowsPath(path).anchor` catches every drive letter, UNC share and leading `/` or
`\` on every OS, and the test now checks 8 kinds of escaping paths instead of 3.

### 8. The sandbox had no `git`
Running the whole suite on Linux showed 10 errors: the new Coder tests use git, and the
slim Python image doesn't have it. **Fix:** git is installed in the image, and the image
name now includes the recipe, so changing it rebuilds the image automatically.

### 9. Smaller fixes
Docker can take 13 s to answer while it starts (timeouts raised) · the image build no
longer hides `pip` errors · the diff is computed from where the task started, so later
commits on `main` don't show up · a long diff line no longer widens the page · code
answers are written in the question's language · test output paths inside Docker
(`/work/core/x.py`) are recognised · the project map lists constants and skips tests.

---

## Quality pass

| Area | Result |
|---|---|
| Tests | **64** offline tests (was 45): edits (exact, indentation, CRLF, all-or-nothing, double escaping, syntax check), paths can't leave the copy, context selection, retry loop, clean retries, giving up, Docker off + denied, discard, chat routing, approval tiers, 8 escaping paths. They pass on Windows **and** on Linux in the sandbox |
| Lint / format | `ruff` clean |
| Health check | **12/12**, two new: enabled projects are valid git repos, and a container starts with no network. Speed was 12.5 tokens/s (usually ~20) with Docker Desktop running alongside |
| Dashboard | type-checked build, no errors |

## Known limits

- **A 4B model writes simple fixes well, not complex ones.** Clear, local bugs: usually
  1 attempt, ~1 min. A harder rewrite (handle every kind of absolute path with `pathlib`)
  failed in 3 runs of 3 attempts each (~3–4 min per run); the tests caught every broken
  version, so nothing bad was ever committed. A free cloud key (Groq or Gemini) with ☁ on would use a much stronger model for code.
- Tests only prove what they test: a fix can pass and still be too narrow, so **read the
  diff** before pushing (the Code tab shows it).
- Docker Desktop uses ~2 GB of RAM while running; start it when you code.
- Python projects only for the sandbox image for now (it installs `requirements.txt`).

## Next: Phase 4, Operator + Scheduler

A background service with a tray icon, a file organiser, PC health checks, watchers and
a daily briefing that arrives by itself.

## Files added or changed

`core/coder.py` · `core/projects.py` · `core/sandbox.py` · `core/orchestrator.py` (routing
with code, code tools) · `server/app.py` (projects, code tasks, push/PR/discard) ·
`vision.py` (code commands) · `healthcheck.py` · `config.yaml` (coder section) ·
`web/` (Code page, diff viewer, code steps) · `tests/test_coder.py` · `core/safety.py` +
`tests/test_foundation.py` (the real bug) · `pyproject.toml`
