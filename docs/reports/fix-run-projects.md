# Fix: run the projects Vision builds

**The problem.** Vision built a birthday counter, but couldn't say how to run it or run it.
"How do I test it?" and "can you run it for me?" were answered about **local-agents**: the chat's
code routes never said which project, so the default one was used. The build's fix also sat on
a branch that could not be pushed (the project has no GitHub repo), and the chat showed nothing
while a build ran.

![flow](img/run-projects-flow.svg)

## What changed

| Step | How (decided in code) |
|---|---|
| Which project | `pick_project` (`core/projects.py`): the project named in the message, else the one named most recently in the chat, else the default. Used for code questions, code changes and the cloud check. |
| "How do I run / test it?" | `core/runner.py`: exact PowerShell steps from what the build recorded (`run_command`, `language`, `packages` in `memory/projects.json`), plus a **Run it for me** button. Every build result ends with these steps. |
| Run it for me | An approval card (`run_project`, tier 2); then Docker on the project's test image (already has its packages), port on **127.0.0.1 only**, 1 GB / 1 CPU, stops after 30 min or on "stop it". Flask is started with `--host 0.0.0.0` (`app.run()` is unreachable from outside a container). A command-line app runs once, without network. |
| Merge into main | Code page: for a project with no remote, **Merge into main** replaces Push / Open PR. Refused if your checkout is on another branch or has uncommitted changes. |
| Live progress | While a build runs, the chat shows a card: spinner, timer, each step ticked as it ends; the result appears by itself. |
| Also | "build me a … web page / counter / tracker" now starts the interview (it went to local-agents). Plans' `name/` path prefixes and `cd folder &&` are dropped in code. Chat shows code blocks, `code` and link ports (`127.0.0.1:5000`). |

## Live test (preview, scratch folder; your projects untouched)

1. "build me a small flask web page that shows how many days until my next birthday": the interview
   started; the progress card showed each step:

   ![progress](img/run-projects-progress.png)
2. The result arrived by itself with the run steps and **Run it for me**. Clicking it showed the
   card below; I clicked **Deny** ("Not started (you declined)."), never Approve:

   ![card](img/run-projects-card.jpg)
3. The Docker start was tested by calling the runner from a script (no card): the page answered on a
   127.0.0.1 port, "stop it" removed the container.

   ![app](img/run-projects-app.jpg)

## Checks

ruff clean · 408 tests pass (Windows) · 405 pass in the Docker sandbox (3 Windows-only skipped) ·
health check 28/30 (voice models are not in this worktree, as before).

## Still weak

This build was private ("my birthday"), so only the small local model wrote it: its tests still
failed after 2 repairs and the Coder fix failed too, though the app itself works. Public projects
use the cloud models, which did better in Phase 18.
