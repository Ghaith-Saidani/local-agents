# Phase 18: Vision builds new projects (after asking you)

**What changed for you:** in Chat, say "build me a … project / bot / app". Vision asks you a few
questions with answer buttons, shows a short plan, and after you click **Build it** it creates
the project in its own folder in `Desktop\Projects`, with its own git repo, and tests it in
Docker. The project then appears on the Code page, so Vision can keep working on it.

Vision also **asks before guessing**: a vague code request ("make it better", "fix it") gets a
question back instead of a random change. A new-project request typed into *Change code* (as
happened with your Rasa request) is sent to Chat.

One bug found on the way is fixed too: the tests of `local-agents` failed inside Vision's Docker
sandbox, so every *Change code* task started from a red baseline.

![from "build me a…" to a tested project](img/phase-18-flow.svg)

## What you chose

| Question | Your answer |
|---|---|
| Where does the interview happen? | **In Chat**, with buttons |
| Where do new projects go? | **Desktop\Projects**, each with its own git repo, added to the Coder automatically |
| Which model plans and writes? | **A free cloud model unless personal**; each project asks *public or private*, and a private one stays on this PC |
| "Understand me better" | **Ask when unclear** now; **skills** like Claude Code's in **Phase 19** (built-in guides, importing public skills, learning new ones) |

## How it works

### Starting: decided in code

A message with a verb like *build / create / make / start* followed within a few words by a kind
of program (*project, app, bot, website, game, API…*, or *projet, appli, jeu…* in French) starts
an interview, the same way "quiz me" starts a quiz. Two things don't count: a message naming one
of your projects (that is a change to it), and "make a tool that…" (that writes a skill).

### The interview

1. A model writes **3–5 questions**, each with 2–4 answer choices. Code checks them and adds
   **"You decide"** to each. If the model's answer is unusable, Vision asks one question
   ("What should it do?") instead.
2. Code always adds two questions of its own: the project's **name** (a folder name is
   suggested) and **public or private**. Public: free cloud models may read and write its code.
   Private: everything stays on this PC. In a personal conversation or with Local mode, the
   question is skipped and the project is private.
3. You answer with a button or in your own words, one question at a time. "Cancel" works at any
   point.

Each answer is handled in code (0.2–0.4 s), so only the questions and the plan use a model.

### The plan, checked in code

The model proposes the language (Python or JavaScript), the Docker image for the tests, the
packages, the files and the test command. Code then checks it:

- file paths stay inside the project (no `..`, no hidden files such as `.git`), 2–12 files, and
  at least one test file;
- package names look like package names (no shell commands);
- the image must be a `python:3.X-slim` or `node:NN-slim` image, otherwise the default is used.
  The prompt prefers the image already on this PC, so nothing extra is downloaded unless a
  package needs another Python (Rasa needs 3.10, for example);
- `requirements.txt` / `package.json` are written **by code**, from the package list.

You get **Build it · Change something · Cancel**. Nothing is created before *Build it*, and
*Change something* lets you say what to change; the plan is rewritten.

![the plan, with its three buttons](img/phase-18-plan.jpg)

### The build

The build runs in the background (a few minutes at most); "how is it going?" shows the step it
is on, and the result arrives in the chat and as a phone notification.

1. A new folder and git repo, then each file is written by the model, **seeing the files written
   before it in full**.
2. The tests run in Docker (no network). If they fail, up to **2 repair rounds**: the model sees
   every file and the test output, and returns whole corrected files. Only the plan's files may
   change.
3. First commit (under your name, like your own commits), and the project is added to the
   Coder's list (`memory/projects.json`, kept out of git, like your other personal data).
4. If the tests still fail, a normal Coder task works on them on its own branch, for you to
   review on the Code page.

## Asking when unclear

Before a code change starts (from Chat or the Code page), Vision checks if the request is clear
enough:

- **New project typed as a change** → "start it in Chat" (decided in code, 0.3 s).
- **Very short and about a vague target** ("fix it", "make it better", "rends-le plus rapide")
  → a question, decided in code.
- **Otherwise** one quick model check (0.5–1.2 s); when in doubt, the change goes ahead.

On the Code page the question replaces the run, and your text stays in the box so you can add
the answer.

![Code page: Vision asks instead of guessing](img/phase-18-clarify.jpg)

## Testing it live

All on a preview of this branch, with real free cloud models, and test projects in a scratch
folder rather than your Desktop.

| Test | Result |
|---|---|
| Your Rasa message, in Chat | 6 questions (goal, level, how you test it, topic, name, public); the plan picked `python:3.10-slim`, `rasa==3.6.21`, `config.yml`, `domain.yml`, `data/nlu.yml`, `data/stories.yml` and offline tests. **Cancelled before building**: Rasa is a large download, so that is your call |
| "build me a small command-line app that converts between units" | built and tested in ~50 s; tests pass in Docker in 1.1 s; `python cli.py 100 c f` → `100 c = 212 f` |
| "Change something: use the python:3.12-slim image" | the plan was rewritten with that image |
| French: "je veux créer un petit jeu de devinette…" | questions and buttons in French ("À toi de voir"), plan on `python:3.12-slim` |
| Code page, the new project: "add a --precision option to cli.py…" | judged clear, change made, tests pass: 8.4 s |
| Code page, local-agents: your Rasa message | sent to Chat, 0.3 s |
| Code page, local-agents: "make it better" | a question instead of a change |

![what the live tests found](img/phase-18-results.svg)

### What the live tests found (and fixed)

- **The first build's tests failed (15 of 18).** Each file saw only the first 1,500 characters
  of the earlier ones, so the test file guessed the app's output format wrong, and the Coder
  task that followed failed too. Now each file sees the earlier ones whole (up to 16,000
  characters with a cloud model), and 2 repair rounds run before the first commit. The same
  request then passed on the first run.
- **The local model called every request clear**, even "fix it" (6 of 10 right). The same lesson
  as before: the small model doesn't judge this reliably. Very short vague requests are now
  caught in code (10 of 10 right).
- **The plan picked `python:3.11-slim` twice**, an image this PC didn't have (a download). The
  prompt now prefers the image already here.
- **A built project came first in the Code page list**, so it became the default project. Your
  `config.yaml` projects now always come first.
- **The plan's summary came back in English** for a French request. It now follows your
  language.
- Tests caught two more before the live run: a path check that let `../outside.py` through
  (`lstrip` removed the dots), and the project name "proj" matching inside the word "project".

## The Docker sandbox fix

Vision's Coder works in a git worktree, whose `.git` is a small file pointing to a Windows path.
Inside the Linux container that path doesn't exist, so `git` failed: one test of `local-agents`
(the code-search eval) failed there, and every *Change code* task started with "Tests fail".
Now, when git can't read the folder, the file list comes from the folder itself (skipping hidden
and build folders like `node_modules` and `.venv`), and the branch name is only a label. In the
sandbox: **387 passed, 3 skipped, 0 failed** (it was 1 failed).

## Limits worth knowing

- **Python and JavaScript only**: those are the images Vision knows how to prepare (pip or npm).
- **Big frameworks take time and space.** A Rasa project downloads Rasa and its dependencies
  into its Docker image the first time its tests run (hundreds of MB), after you click *Build it*.
- **A plan is limited to 12 files**: Vision builds a small, working first version; bigger
  features come after, as Code page tasks.
- **Interview answers are not saved as memories yet.** Learning your preferences is part of
  Phase 19 (skills).
- An unrelated message during the interview is taken as an answer; say "cancel" to leave it.

## Quality pass

- `ruff check .` clean; **390 tests pass** (28 new: the trigger, plan checks, the interview,
  the build with and without repairs, a build cut by a restart, ask-when-unclear, the project
  list order, the Node image recipe, files listed without git).
- In the Docker sandbox, as Vision's Coder runs them: 387 passed, 3 skipped (Linux), 0 failed.
- Health check: **28/30**. The two failures are the voice models, which are not in this worktree
  (same as Phase 17); the *Coder projects* check lists the built project.
- Code: one new module, `core/builder.py`. Interview state lives in `memory/vision.db`, one draft
  per conversation. Built projects are listed in `memory/projects.json`. The Coder's `clarify`
  step sits in `core/coder.py`.
