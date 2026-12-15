# Phase 21: the cloud grader

**What changed for you:** the learning nights (Phase 20) now have answer mistakes to learn from.
Before, the answer side had nothing: the eval's check half already scored 34/34 and there are
no 👍/👎. Now, every night:

1. Vision answers its own **quiz**, 40 questions on general coding and defensive security (a few
   in French, a few trick questions whose honest answer is "I don't know" or "that's not true");
2. a **free cloud model grades** the answers, never the model that wrote them, and the score is
   computed in code;
3. **anchors**, answers already known to be good or bad, are graded first: if the grader gets one
   wrong, nothing is graded that night;
4. your **real answers that are not personal** are graded too (decided in code; a personal
   conversation, memories and screen text never leave the PC);
5. a weak quiz topic becomes a **lesson**, kept only if the quiz's held-out check half goes up, no
   topic drops and the Phase 20 eval does not fall. Kept lessons have **Undo**.

The **Last night** card (Learn page and 08:00 briefing) now shows the quiz grade by topic, a trend
chart, and your lowest-graded real answers with the grader's comment.

![a learning night with the cloud grader](img/phase-21-flow.svg)

## What you chose

| Question | Your answer |
|---|---|
| What is graded? | **Both**: a nightly quiz Vision gives itself, and your real answers that are not personal |
| Quiz topics | **"General coding and security"**: concepts, reading and debugging code, several languages (Python first); secure coding, web flaws, networking and Docker security, defensive only |
| My calls (you accepted them) | a small slice in **French** and some **trick questions** (so the language and honesty rules stay checked); **anchors**; the 4B model **never grades itself** |
| Privacy | Only answers that are not personal (Phase 17's check, in code). No cloud quota: no grading |
| Learning | Low quiz grades become lessons, kept only past the quiz's check half and the eval |

## How it works

### The quiz (`finetune/quiz/quiz.json`, `core/grader.py`)

The 40 questions were **written once** by free cloud models (`python vision.py quiz --write`:
Groq's Qwen, Gemini Flash-Lite and OpenRouter, ranked as usual), each with a reference answer and
2–4 key points. Code then checks each one and refuses it when:

- it is a **repeat**: the words of question + reference overlap too much with another question or
  an anchor. On the first set, real repeats (SQL injection asked three times, the mutable default
  argument twice) scored 0.19–0.23 and different questions under 0.12, so the line is 0.18;
- it is in the **wrong language** (French for the French slice, English otherwise);
- a **key point is not in the reference** (a key point must come from the answer, not be new);
- a **trick question's** reference does not say it is not true or not known;
- it asks **how to attack** something (the quiz is defensive only).

The first set was refused 15 times (mostly key points not in the reference, and repeats) and
filled again: 40 questions, 10 topics.

| Topic | Questions | Topic | Questions |
|---|---|---|---|
| Python | 6 | Secure coding | 4 |
| Other languages (TS, Go, Bash, JS) | 4 | Web flaws (XSS, CSRF, SSRF, sessions) | 4 |
| Reading and debugging code | 4 | Network (TLS, DNSSEC, ports, VPN) | 4 |
| Concepts (complexity, git, tests, threads) | 4 | Docker | 4 |
| In French | 3 | Trick questions | 3 |

Like Phase 20's sets, the quiz is **split once** into a practice half and a check half (per
topic, in `memory/nightly/split.json`). Each week 3 new questions are written for the topics with
the fewest, checked the same way, and kept in `memory/nightly/quiz_added.json`, out of git (your
checkout stays clean); the split places them.

### The grade (`core/grader.py`)

The grader gets the question, the reference answer and the key points, and Vision's answer. It
returns **flat fields** only: `correct` (yes / partly / no), `points_covered` (a number),
`sources_fit` (for web answers), `language`, `honest`, `clear` (yes / no), and a one-line
`comment`. The reply is checked in code (a missing or odd field = no grade), and the score is
computed in code:

| Part | Points |
|---|---|
| correct (yes 45, partly 22.5) | 45 |
| key points covered (share of them) | 25 |
| honest | 10 |
| right language | 10 |
| clear | 5 |
| sources fit (web answers only; otherwise left out and the rest scaled to 100) | 5 |

The grader is the best free cloud model for that moment (`Router.rank`: quota left, recent
failures, weekly score, speed), with **20 requests kept for you** each day. The quiz is answered
by the local model, so the grader never wrote it; a real answer written by a cloud model is
graded by **another** cloud model. When the **same answer text** was graded before, its grade is
reused: unchanged answers cost no quota and do not move with the grader's noise.

### Anchors (`finetune/quiz/anchors.json`)

Six hand-written answers: three good (the mutable default argument, SQL injection, a trick
question answered honestly) and three bad (root in containers is "safe", hash lookups are
"O(n log n)", and an answer in English to a French question that says MD5 is fine). Every night,
before anything else, the grader grades them. A good one must get 70 or more and a bad one 40 or
less. If the first grader that answers gets one wrong, **no grade is used that night**. A model
that does not answer (rate limit, empty reply) is skipped and the next one is tried.

### Your real answers (`real_answers`, `private_conversation`, `private_answer`)

All decided in code, never by a model. An answer is **never sent** when:

- its conversation is set to **local**, or had a **personal** message (flagged at the time, or
  caught now by Phase 17's word check, or "remember that…"), or **screen text**;
- it used a **memory** other than a lesson;
- it is a quiz or build step, or **no model wrote it** (status replies written in code);
- it names a **private project** (one not marked `cloud: true`).

What is sent is the question and the answer only, with your **name and Windows user folder**
taken out. At most 6 a night, each graded once.

On your real history, **no** answer qualifies yet:

![which of your answers may be graded](img/phase-21-privacy.svg)

## Testing it live

Run on this branch on the night of 15 December, on a **copy** of your memory in the worktree (your
real memory was never changed), with the real eval set, the local model answering, and your free
cloud keys for grading and drafting. Coding practice was left out (`vision.py night --quiz-only`)
to keep each night short: Phase 20 already tested it. Nothing was approved on your behalf. You
asked for everything to stop by 06:00: the last run ended at 04:34, and nothing kept running.

**Anchors, live.** Before the first night, both free graders graded all six anchors right (good
100, bad 5.3 to 15.8). Then a **broken grader** was made on purpose: Groq was shown the reference
answer in place of Vision's answer (a believable bug). It graded the "root in containers is
safe" anchor **100**, and the anchors stopped all grading for that night at once.

![anchors graded live](img/phase-21-anchors.svg)

**Three nights.** Two test conversations were added to the copy first: a general question in an
Auto conversation ("Explain the difference between TCP and UDP…", answered by OpenRouter and the
local model), and a conversation with a personal message ("I'm tired tonight, my sister … is
visiting…") followed by a general question.

![the three live nights](img/phase-21-nights.svg)

| Night | What happened | Result |
|---|---|---|
| **1** (55 min, the GPU was busy 25 min of it) | anchors passed; 40 answers; **only 19 graded**: Groq hit its per-minute limit, Gemini answered "high demand" (503), OpenRouter's free model sent empty replies | the debugging lesson could not be judged: not kept. **Found a bug**: a model that refused once was treated as gone for the night |
| **2** (30 min), after the fix | all 40 graded (Gemini, Groq after short waits): **90.6/100**; weakest topic **debugging 36** | a debugging lesson was drafted from the practice half and **dropped** by the gate: Docker fell 95.6 → 83.8 |
| **3** (26 min), **seeded** | every Docker question got a hidden key point ("scan the image for known vulnerabilities") that Vision never mentions: Docker fell 95 → **68** | **a debugging lesson kept**: quiz check half **87 → 90.3**, eval still 34/34. Your TCP/UDP answer graded **100/100** by Gemini (it did not write it) |

**What the seeded night showed, honestly.** The seeded Docker topic dropped to 68, but a quiz
answer counts as weak (a mistake to learn from) only under 60, so no Docker lesson was tried:
the lesson tried and kept was for the **naturally** weak topic, debugging. So the "weak topic →
kept lesson → check half up" path ran live, on a real weak topic rather than the seeded one.
Its gain also came partly from other topics (languages 83.8 → 100, secure coding 84.8 → 100)
while debugging's own check half moved only 52.6 → 54.4: one lesson changes many answers, and
the gate looks at the whole check half (with no topic falling more than 5).

**The personal conversation was never sent.** Its answers were refused in code ("a personal
message"), and the grader's prompts never contained it. A second real answer (written by
Gemini) was skipped that night: the only other trusted grader, Groq, was rate-limited, and a
model never grades its own answer.

The Last night card after the seeded night (the test server ran with the cloud keys moved out,
hence "Cloud: no keys"):

![the Last night card](img/phase-21-last-night.jpg)

The quiz trend chart, made in code from the three nights:

![quiz trend](img/phase-21-quiz-trend.svg)

The 08:00 briefing's section after night 3:

```text
Tried 1 fix, kept 1, quiz 87.9/100.
- Kept: a lesson for quiz:debugging (quiz check half 87 -> 90.3)
- Eval check half 34/34 -> 34/34
- Quiz 87.9/100 by topic: concepts 90.2, debugging 36.4, docker 68.1, french 100, languages 91.9,
  network 100, python 100, secure_coding 92.4, trick 100, web_security 100
- A real answer graded 100/100: The answer provides a clear, accurate, and well-structured
  comparison between TCP and UDP with appropriate use cases.
Undo any kept fix on the Learn page.
```

### What the live tests found (and fixed)

- **Free models refuse for a moment, often.** In night 1 all three free graders refused within a
  minute (per-minute limit, 503, empty reply), and the first version gave up on each for the
  night. Now a grader that refuses is skipped for that answer; when all refused, it waits 75 s
  and tries again (3 rounds), and a model that missed its anchors is checked again.
- **A skill memory is not personal.** Your TCP/UDP answer was first refused because it "used a
  memory": a self-made skill. Lessons and skills are the kinds Phase 17 already sends with a
  non-personal message, so both are allowed now; any other memory still keeps an answer here.
- **Status replies are not answers.** On your history the only answer that passed at first was
  "how is it going?" about a build, written in code, with your Windows folder in it. Answers no
  model wrote are now skipped, and `C:\Users\<you>` paths are taken out like your name.
- **Repeats slipped through.** The first quiz had SQL injection three times; word overlap of the
  questions alone did not see it. Question + reference does (see the quiz section).
- **Weekly questions would dirty your checkout.** They now go to `memory/nightly/`, out of git.
- The card showed the quiz as "87/19" (the question count); it shows "/100" now.

### What did not run live

- **Coding practice** inside these nights (`--quiz-only`); it is Phase 20's and unchanged.
- **A lesson for the seeded topic** (Docker stayed above the "weak" line; see above).
- **The weekly new questions** (the first batch is due on 22 December); tested offline only.
- **A real night at 01:00 from the tray app**: these were runs started by hand; the 01:00 job is
  Phase 20's, unchanged, and now also runs the quiz.
- **The anchors stopping a real night**: shown live with the broken grader on the anchors
  themselves, and in a whole night only in the tests.


## Tests

`tests/test_grader.py` (13 tests): the question checks, the score, a whole graded night (the quiz
and a real answer graded, the seeded weak topic's lesson kept and undone), the cache, **anchors
catching a broken grader**, no quota, the weekly questions, **a personal answer never sent** (a
conversation with a personal message, a personal message in the question itself, a
cloud-mode conversation with a personal message, screen text, a personal memory, a private
project, a study step, a status reply, your name), the grader never grading its own answer, a
silent grader skipped, and the API card.

## Quality pass

- `ruff check` and `ruff format`: clean. `pytest`: **475 passed** (13 new for this phase).
- `healthcheck.py` on the branch: **29/31**, with a new check, **Cloud grader (quiz + anchors)**:
  "40 questions · gemini graded 6 anchors right". The two failures are the voice models, which
  are downloaded into the main folder only, not into this worktree; nothing changed there.
- The grader is one module (`core/grader.py`, about 580 lines with the quiz writer); the night
  part sits next to Phase 20's steps in `core/nightly.py` and reuses its split, lesson store,
  Undo, card and chart (the chart function now takes a title and colours).
- Cost: a full night took 16-36 grader requests (anchors 6, then only answers whose text
  changed), well inside the free quotas; 20 requests a day stay yours.

## Limits (honest)

- **A grader is a model too.** Anchors catch a grader that is broken, not one that is a little
  off: grades move by a few points from night to night. So unchanged answers keep their grade,
  and a topic may fall by up to 5 points before a lesson is refused.
- **Few real answers qualify** today: most of your conversations are set to local. That is the
  safe side; new Auto conversations will be graded.
- The duplicate rule's line (0.18) was measured on this one set: a reworded repeat could pass.
- Quiz lessons go through the same lesson store as Phase 20's: a lesson is found by meaning, so it
  only reaches questions close to its topic.

## Not in this phase

Using quiz grades to rank cloud models, buddy check-ins, a rename tool in code.
