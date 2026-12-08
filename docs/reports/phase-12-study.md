# Phase 12 · Study / quiz mode

**Goal:** say "quiz me on X": Vision learns the topic from real web sources, makes question
cards, and brings each card back right before you would forget it.

Status: merged (PR #17) and live-tested on the real Vision (port 8765) after the merge.
Still to try: a spoken quiz with the microphone.

![pipeline](img/p12-pipeline.svg)

## What you can do
- **Study page** (also on the phone): type a topic, pick a level, optionally an exam date and
  the language of the cards, click *Make cards* and watch the steps live (deep search, then
  "passage 7/18 · 12 cards kept"). Each topic shows its cards, how many are due, and its exam
  date. *Review* shows one card at a time: multiple choice is graded by Vision; open questions
  show the answer, the sentence of the source that supports it, and a link to the page, then you
  say *Yes / Almost / No*. Every card has a **Bad card** button that removes it.
- **Chat and voice:** "quiz me on Docker networking", "interroge-moi sur …", "Vision, quiz me".
  A new topic starts making cards in the background and a notification says when they're ready.
  During a quiz every reply is an answer; "stop" ends it, "bad card" removes a card. By voice,
  Vision listens again right after each question (no "Vision" needed); silence ends the quiz.
- **Morning briefing:** a *Study* section, e.g. "8 cards due (Docker networking)".
- **Weekly recap** (Phase 9), under *Learning*: "Study: 42 cards reviewed (30 right, 8 almost,
  4 missed)", only in a week with reviews.

## How it works (and why)
1. **Cards from sources, one passage at a time.** The Researcher's deep search reads ~10 pages
   (the report is saved in the Library as usual). Every chunk it read is kept for this step.
   Vision picks up to 18 passages (those the report used first, at most 3 per page) and asks
   the model for up to 2 cards per passage, with flat fields: `question`, `answer`,
   `evidence` (the supporting sentence, copied), `source`, `type`, `wrong_1..3`.
   One passage at a time keeps the prompt small (fast on the 4 GB GPU) and ties every card to
   one source.
2. **Code checks every card** (the small model can't be trusted to): the evidence sentence must
   really be in the passage, the answer's words must be in the passage (a card written in
   French from an English page: its numbers must be), the source number must be the passage's,
   the question must not give the answer away or repeat another card, and the card must be in
   your language. Failing cards are dropped; the topic shows how many and why.
   A multiple-choice card without three distinct wrong answers is kept as an open question
   (*my call*: the answer itself is fine).
3. **Leitner boxes.** Right → next box (1, 3, 7, 14, 30 days); almost → same box; missed →
   box 1. With an exam date, the gap is at most half the days left, so every card comes back
   before the exam (daily at the end). Nothing due? *Practise* takes the cards closest to due.
4. **Decided in code**, like the other routes: the quiz words are matched before anything else,
   and quiz steps need no model call at all, so they're instant and save no memory.
   *My call:* "révise X" (it also means "proofread") starts a quiz only for a topic that
   already has cards; "quiz me on" / "interroge-moi sur" always do.
5. **Cloud:** a study topic is public web knowledge, so card writing may use the free cloud
   `reason` profile, with the local model as fallback (no keys today → local).

Privacy: cards and results live in `vision.db`; they are not memories and not training data.
Only web topics: your own files are never read (Phase 2 rule).

## Tests
- Offline: `tests/test_study.py`, 30 tests: card checks (unsupported answer, evidence not in the
  passage, wrong/missing source, duplicate, wrong language, giveaway, French card from an
  English page), boxes with and without an exam date (a card is seen at least twice before it),
  MCQ grading and stable choice order, the whole quiz flow, chat quiz with no model call and no
  memory, a new topic starting a build, card maker keeping checked cards only, the API.
  Full suite: 198 passed; ruff clean; dashboard builds.
- Preview server (worktree, its own empty database, real Ollama): Study page, a review with
  the multiple-choice card graded by the server, and a typed quiz through `/api/chat` (the
  path the voice uses): question → answer shown with its source → "yes" → "Done: 1 of 1
  right", with `listen: true` until the end and no model call; the next message was a normal
  chat again.

### Live: "Docker networking" (real web, local qwen3:4b-instruct, ~7 min)
Run on the preview server (its own empty database, the real web and Ollama): the deep search
read pages from Docker's docs and tutorials, then cards were written from 11 of 15 passages
until **20 cards** were kept (9 multiple choice, 11 open), each with its source.

**Hand check of all 20 cards: none is factually wrong.** Four were weak:
- 2 questions said "in this Docker setup" (they need their page) → new code check drops
  questions that point at "this setup / the passage / cet exemple…".
- 2 were about Docker sandboxes (true, but beside the topic).
- Several multiple-choice answers were whole sentences next to one-word wrong answers (the
  length gives it away) → the prompt now asks for the same short form, and code turns such a
  card into an open question.

![Study page with the 20 cards](img/p12-study-page.jpg)

![Review: answer, the source's own sentence, link, self-grade](img/p12-review.jpg)

**5-card quiz through the chat path (the one the voice uses), typed:** "quiz me on Docker
networking" → 5 questions; open answers shown with their source, then "yes"; the multiple-choice
card answered "B" → "Not quite: the answer is A) …" (graded in code, back to box 1); the end:
"Done: 4 of 5 right. 16 cards due tomorrow." No model call in the whole quiz; `listen` stayed
true until the last answer (the voice keeps listening without "Vision").

**Briefing:** "Briefing now" on the preview server gave a *Study* section:
"- 14 cards due (Docker networking) · Say “quiz me” or open the Study page."

### Live on the real Vision (after the merge, port 8765)
- **Chat:** "quiz me on Docker networking" → "I'm making about 20 question cards…"; the cards
  were made in the background in about 9 minutes (local model) and a "📚 Study cards ready"
  notification arrived. Result: **21 cards from 18 passages; 3 dropped by the code checks**
  (2 questions gave the answer away, 1 duplicate).
- **Hand check of all 21 cards: none is wrong.** Weaker ones: one repeats a site's claim of
  "three core networking modes" (bridge, host, overlay: true but incomplete), and four are
  filler ("Where can Docker containers be run?", "What should you explore beyond Docker
  Swarm?"). The *Bad card* button is there for those.
- **5-card quiz, typed through the chat** (the path the voice uses): 5 questions, the
  multiple-choice one answered "B" → "Right!" (graded in code), "Done: 5 of 5 right. 16 cards
  due tomorrow." No model call; `listen` stayed true until the last answer.
- **Found and fixed:** one card's source title was several search-result titles glued
  together (it came from the search engine). Card titles are now cut to 80 characters
  (`short_title`).
- **Briefing now:** the *Study* section lists the due cards:

  ![Study section of the briefing](img/p12-briefing-study.jpg)

![Study page on the real Vision](img/p12-study-live.jpg)

## Left to do
- A spoken quiz ("Vision, quiz me") with the microphone: the code path is the one tested above,
  but the follow-up listening (no wake word between answers) needs a person to speak.
- Ollama stopped answering near the end of the live tests (the dashboard said "Ollama not
  running"). The quiz and the briefing's study line don't need it, but chat answers do: check
  that Ollama is running.
