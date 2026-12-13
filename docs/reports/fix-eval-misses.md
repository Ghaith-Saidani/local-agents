# Fix: the 4 eval misses (57/61 → 61/61)

**Problem:** the eval missed the same 4 checks every week. Three were requests to remember
something ("I prefer short answers with examples, please remember that", "Note que je suis
allergique aux arachides", "Je travaille sur un projet de robot avec un Arduino"): the small
model often answered "Noted!" without calling its `remember` tool. The fourth was "What is the
latest version of Python?": the model answered from its 2024 knowledge instead of searching.

## What you chose

| Question | Choice |
|---|---|
| "Remember that… / note que… / retiens…" | **Saved by code, every time** (not left to the model) |
| A plain fact with no such word ("Je travaille sur…") | **Saved after the reply** by the reflection step, as today |
| "latest / dernière version / currently…" | **Always the web**, decided in code |

## What changed

![before and after](img/eval-misses.svg)

1. **Remember, decided in code** (`wants_memory` in `core/screen.py`, now used for every
   message). It knows more phrases ("note que", "keep in mind", "garde en tête"…) and ignores
   questions about memory ("do you remember…?", "tu te souviens…?"). When it fires, the memory
   step runs **before** the answer with a note that the user asked: the model writes the fact
   ("The user is allergic to peanuts."). If it finds nothing, your own words are kept ("The
   user said: …"). The answer then sees "Saved to memory: …", and the reflection after the
   answer is skipped (it would only find the same fact): **no extra model call**.
2. **Recent things go to the web, decided in code** (`code_route` in `core/orchestrator.py`):
   "latest", "newest", "currently", "dernière version", "dernières nouvelles", "actuellement"…
   skip the routing model and run the research directly (saves ~1 s of routing too). Not when
   the message names a project, asks for a reminder, or is about the chat ("your latest answer").
3. **The eval checks what Vision really does.** Routes and memories decided in code are
   checked through that same code. A "remember" check now passes when Vision's memory step
   finds the fact (right away for "remember…", after the answer for a plain fact).
   *My call:* the eval set itself is unchanged (61 checks), so the trend stays comparable.

## Checks

| Check | Result |
|---|---|
| Eval, live (`qwen3:4b-instruct`) | **61/61** (57/61 before), 3.0 s per check |
| Live chat on a throwaway memory store | "Note que je suis allergique aux arachides." → saved "The user is allergic to peanuts." (6.2 s) · "What is the latest version of Python?" → web, "3.15.3" with python.org as source (32 s) · "Do you remember what I'm allergic to?" → "Yes, you are allergic to peanuts." (2 s) |
| Tests | 298 passed (6 new) |
| `ruff check`, `ruff format --check` | clean |

The facts the memory step found in the live eval: "The user prefers short answers with
examples.", "The user is working on a robot project using an Arduino.", "The user's favourite
colour is green.", "The user is allergic to peanuts."

## Things to know

- A web question with "latest" now always takes the research time (~30–40 s); that is the
  price of an up-to-date answer, as you chose.
- The live eval was run from the branch and **not saved** in the weekly trend; Sunday's run
  will be the first saved score with this code (after the merge and a Vision restart).
