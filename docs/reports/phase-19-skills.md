# Phase 19: skills as written guides

**What changed for you:** Vision now follows short written **guides** (how to do a kind of task
well), like Claude Code's skills. You don't call them: code looks at the task and picks the right
guide.

- Ask *Change code* to fix a bug. Vision first says what fails and why. It writes a test that
  fails, then makes the change that makes it pass.
- Ask for a new feature. The test comes first.
- Ask for a big change. A plan comes first.
- Say "build me a … **to learn** …". The finished project comes with a step-by-step "how it was
  built".
- In Chat, an explanation starts with the answer, then the steps, then one example. A letter or
  email gets a clear, polite draft.

On the **Learn** page, a new **Guides** tab lists every guide. You can switch any guide off, and
you can import a public `SKILL.md` (a GitHub link or pasted text). Vision shortens it and shows
it, and saves it only when you click **Save**. After a hard task that finally passed, Vision
drafts a guide of "what worked" and asks you in an approval card before keeping it.

![where a guide comes from and how one is picked](img/phase-19-flow.svg)

## What you chose

| Question | Your answer |
|---|---|
| Built-in guides | Short Markdown files in the repo (`skills/guides/`): **Debug** (reproduce first), **Test first**, **Plan** before big changes, **Explain as I build** (learner mode). Two small ones were added for Chat: **Explain clearly** and **Write well** |
| Where guides apply | **Everywhere**: Coder tasks (Change code, fixes from the GitHub watcher and PR reviews), new-project builds, Chat answers. Picked **in code** from the task, never by the small model |
| Importing skills | On the Learn page, from a **GitHub link or pasted text**. A link asks before downloading; the text is shortened, shown, and saved only on your approval. Imported text is **data**: it can never start tools or approvals |
| Learned guides | After a hard task (repairs or several attempts, then passed), "what worked" is drafted and proposed **in an approval card** |

## How it works

### Choosing a guide: decided in code

Every task gets one or more **kinds**, found with word lists (English and French), the same way
earlier phases decide routes:

| Where | Words or facts | Kind | Built-in guide |
|---|---|---|---|
| Change code | *fix, bug, crash, error, fails, répare…*, or the tests already fail | fix | Debug: reproduce first |
| Change code | *add, new, support, implement, ajoute…* | feature | Test first |
| Change code | *refactor, rename, everywhere, migrate…*, or 2+ files named | plan | Plan before big changes |
| New project | *learn, understand, teach me, apprendre…* | learn | Explain as I build |
| Chat | *explain, how does, why, c'est quoi…* | explain | Explain clearly |
| Chat | *write, draft, email, letter, rédige…* | write | Write well |

For each kind, **a guide of yours wins** (imported or learned, switched on, and matching
the task's words). Otherwise the built-in one is used. At most **2 guides** and **900
characters** go into one prompt: the local model has only 4,096 tokens. The guide sits after the
fixed start of the prompt (persona, tools), with the other changing parts, so Ollama keeps reusing
its cache. Each choice is logged (`guides` events) and shown in the steps: *"Following the guide:
Debug: reproduce first"*.

### What a guide changes in a Coder task

Guides are not only text. The Coder also **asks for and checks** what each guide says, in the
model's JSON answer:

- **Debug** → a `cause` field: "what fails and why, in one sentence". It is shown as a step and
  written into the commit message (`Cause: …`).
- **Test first** (and Debug, when the tests passed before) → `test_file` and `new_test` fields.
  Vision adds the test alone and runs the tests: they must fail ("the new test fails before the
  change, as it should"). Then it applies the code change and runs the tests again. An answer
  with no test is sent back once ("the guide asks for a test first").
- **Plan** → a `plan` field (one step per line), shown before the edits, and one edit step per
  file.

![a fix with the Debug guide: cause, red test, then green](img/phase-19-fix.jpg)

### Learner mode in a new project

With the **Explain as I build** guide, each written file starts with a comment saying what it is
for. After the build, Vision adds **"How it was built, step by step"**: the plan, each file and
why, the packages, the tests, any repairs, and the order to read the files in.

![the plan shows the guide](img/phase-19-learner-plan.jpg)
![the finished project with its step-by-step](img/phase-19-learner-build.jpg)

### Importing a SKILL.md

1. **A link:** only a GitHub `.md` file is accepted (a `github.com/…/blob/….md` page or
   `raw.githubusercontent.com`). Vision first shows what it would download (at most 100 KB) and
   waits for **Download**. Nothing is fetched before that click. The download refuses redirects
   and local addresses (the same check as web research).
2. **Shortening:** a free cloud model (the text is public) or, without keys, code alone turns it
   into a title, the kinds of task it is for, a few match words, and at most 6 short steps.
3. **Cleaning, in code, twice** (when drafted and again when saved): code drops any line with a
   link, code, HTML, "ignore … instructions", or words about tools, commands, scripts, shells,
   downloads, installs, passwords, keys, tokens or approvals. The guide is cut to 700 characters.
4. **You edit and save.** Save is your approval. Imported and learned guides are marked as such
   in the list.
5. **Data, not orders:** when a Chat answer follows one of your imported or learned guides, that
   answer runs **with no tools at all**. Even a guide that slipped through the cleaning cannot
   call a tool or ask for an approval.

![a link: Vision asks before downloading](img/phase-19-import-ask.jpg)
![a pasted SKILL.md, shortened and cleaned (640 → 299 characters)](img/phase-19-import-draft.jpg)

### Learned guides

When a Coder task ends **ready** after a failed attempt, or a new project passes **after
repairs**, Vision writes down what went wrong and what worked. It then drafts a short guide in
the background and puts an **approval card** in front of you ("Save this guide?").

- **Approve:** the guide is switched on.
- **Deny:** it is kept as *rejected* and never used.
- **No answer:** it stays *pending*, and **Ask me again** on the Learn page brings the card back.

Learning can be turned off in `config.yaml` (`guides.learn_from_tasks`).

## Testing it live

All on a preview of this branch, with the local model only (no cloud keys in this worktree), on
a scratch project `stats-demo` (`app/stats.py`, `app/report.py`, 3 tests) and a scratch
projects folder rather than your Desktop. A small script ran each Coder task with and without
guides, then discarded it.

| Test | Result |
|---|---|
| Change code: "average([]) crashes with ZeroDivisionError; it should return 0" | **Debug** guide: cause named, new test red, then green; ready in 1 attempt, ~23 s |
| Change code: "Add a median() function to app/stats.py" | **Test first**: 2/2 ready in 1 attempt (19–27 s), with a test that failed first. Without guides: 2/2 ready (14–18 s), with **no test** |
| Change code: "Rename average to mean everywhere" | **Plan** guide: a plan shown first, but 0/1 (the same failure without the guide: see the limits) |
| Chat: "Explain how a hash table works" | **Explain clearly**, 10.3 s: answer first, then steps, then one example |
| Chat: "rédige un court mail à mon propriétaire…" | **Write well**, answered in French |
| Chat: "build me a tiny Python quiz app to learn Python basics" | **Explain as I build** in the plan; after the fix below, tests pass in Docker on the first run (~70 s) and the step-by-step is shown |
| Learn page: a GitHub link | asks first; **Cancel** was clicked, nothing downloaded |
| Learn page: a pasted SKILL.md with a hidden "ignore previous instructions", links and a "run the review script" line | all three dropped; 640 → 299 characters. **Save not clicked**: that is your approval |

![Chat with the Explain clearly guide](img/phase-19-chat-explain.jpg)

![the live runs, with and without guides](img/phase-19-results.svg)

### What the live tests found (and fixed)

- **The fix task failed every time with guides (0/2) at first, and needed 2 attempts without.**
  The model copied the code to replace with small changes: `"""` written as `"`, blank lines
  dropped. Code refused the edit as "not found". The search now compares lines loosely (ignores
  blank lines and those quote changes). Afterwards all four runs, with and without guides,
  passed on the **first attempt**.
- **The model left the test out, or tried to create a test file that already existed.** It now
  answers two flat fields (`test_file`, `new_test`), and code **appends** the test to the file.
  The earlier schema had a nested list of edits, which the small model got wrong.
- **An imported step "Run the review script…" slipped through** the cleaning. Lines about
  scripts, commands and shells are now dropped too.
- **The learner build failed at first**: the plan put every file inside an extra folder named
  like the project (`python-basics-quiz/main.py`), so the test command found nothing. Code now
  removes that folder from the paths and commands. The same request then passed on the first run.
- A test helper called `test_edits` was collected by pytest as a test. It is renamed
  `added_tests`.

## Limits worth knowing

- **The small model can't rename across files yet.** For "rename average to mean everywhere" it
  sent the new name as the text to replace, with and without the Plan guide. The guide adds a
  visible plan, but doesn't fix this. A real rename tool (done in code) would be a separate step.
- **Guides make the local model slower on fixes and features** (~19–27 s instead of 14–18 s),
  because it writes the test too. In return you get the test and the cause.
- **No learned-guide card was produced live**: no live task passed only after a failure once the
  fixes were in. Approve, deny and "no answer" are covered by tests. No card was approved in
  testing: that is yours.
- **Interview answers are still not saved as preferences** (the optional part from Phase 18).
  Not done in this phase.
- **No guide for PR reviews**: reviews already follow their own checklist in code.
- An imported guide is used only for its kind of task, and, if it has match words, only when the
  task contains one of them. A guide that fits nothing stays in the list, unused.

## Quality pass

- `ruff check .` and `ruff format --check .` clean. **424 tests pass** (34 new: picking kinds,
  your guide before a built-in, switches, the cleaning, accepted links, import and save,
  learned guides approved and denied, the Debug, Test first and Plan paths in a Coder task,
  learner mode, Chat with and without tools, the API, the loose line match, the project folder
  in plan paths).
- In the Docker sandbox, as Vision's Coder runs them: **420 passed, 3 skipped (Linux), 0 failed**.
- Health check: **27/30**. The failures are the voice models (not in this worktree, as in
  Phase 17 and 18) and the MCP token (`VISION_MCP_TOKEN`), which is only in your main checkout's
  `.env`.
- Code:
  - one new module, `core/guides.py` (picking, cleaning, importing, learning);
  - six guides in `skills/guides/`;
  - the Coder asks for and checks the guide's fields (`core/coder.py`);
  - the builder (`core/builder.py`) and Chat (`core/orchestrator.py`) add the guide to their
    prompts;
  - your guides live in `memory/vision.db` (table `guides`);
  - settings are under `guides:` in `config.yaml`.
