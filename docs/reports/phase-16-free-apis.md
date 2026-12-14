# Phase 16: free APIs

**In one paragraph:** Vision could already call free cloud models, but no key was set, so
everything ran on the small local model. Now three free model services (Groq, Gemini,
OpenRouter) and one search API (Tavily) are wired in, with your keys in `.env`.
**The code decides** when the cloud may be used: when you switch Cloud on in a conversation,
as before, and now also **by itself for jobs on public data only** (deep reports, news
digests, study cards, reviews of public repos). Your chat, memories and screen text stay on
this PC. A missing key, a rejected key, a used-up quota, a busy model or an answer that is
not valid JSON or empty all fall through to the next model, and the local model is always
last. With Groq first, each written part of a deep report took **0.8 s instead of 11.8 s**,
a cloud chat answer 0.7 s, and the PR-review eval **6 s instead of 63 s**, still finding 5/5
planted bugs.

![who may answer](img/phase-16-routing.svg)

**Tests:** 327 passed (19 new, every API mocked) · **Lint:** clean ·
**Health check:** every API check passes (the two voice checks fail only in the worktree,
where the voice models aren't)

## What you chose

| Question | Your choice |
|---|---|
| What "adding APIs" means | Free cloud models, plus **"any API you find fit"** |
| Which model services | Groq, Gemini, Mistral, OpenRouter (Mistral later dropped: not free anymore), plus **"any you find fit and free"** |
| When the cloud may be used | **The Cloud switch + public-data jobs** (decided in code) |

*My calls* on "any API that fits":
- **Tavily**, a search API (1,000 searches a month, no card). On 11 Dec, 10 page fetches and
  4 Wikipedia calls failed and the free search engines sometimes return nothing. Tavily is
  used **only when every free engine finds nothing**, so the monthly searches last.
- **Not Cerebras**: it no longer has a lasting free tier (a 30-day trial behind a card).
- **Nothing else** (currency, translation, maps…): no feature of Vision needs them today, and
  each would be one more key to look after.

## What each service gets, and its limits

Limits as of December 2026, read from each console when the key is in:

| Service | Used for | Free limit | What leaves this PC | Your key |
|---|---|---|---|---|
| **Groq** | first cloud choice | 100 requests a day per model, 8,000 tokens a minute (corrected in Phase 17) | the prompt; not used for training | ✅ works (after a sign-in problem on its site) |
| **Gemini** | second | small daily quota (Flash-Lite) | the prompt; Google may use free-tier prompts | ✅ works |
| **OpenRouter** | last cloud choice | 50 requests a day on `:free` models | the prompt; the free model's host may log it | ✅ works |
| **Tavily** | search, only when the free engines find nothing | 1,000 searches a month | only the search words | ✅ works |

**Your OpenRouter settings are fine.** A **$0 credit limit** still lets the free models
answer (tested: `openrouter/free` replied), and it makes sure the key can never spend money.

**Mistral was tried, then dropped.** Its key was accepted, but every call answered *"You
need a subscription"* (HTTP 402). Your console showed why: the Free plan now covers only its
Vibe app, and the API needs pay-as-you-go, which means a card and a bill. That breaks the
"free only" rule, so Mistral is out of `config.yaml` and `.env.example`. The code needed no
change: a service is just a few lines of config.

## How it works

| File | What changed |
|---|---|
| `config.yaml` | Groq first; current model names (`qwen/qwen3.8-27b` and `openai/gpt-oss-120b` on Groq, `gemini-flash-lite-latest`, `openrouter/free`); short reasoning for gpt-oss; `cloud.public_jobs: true`; cloud answers over 60 s go to the next model |
| `core/router.py` | `public_cloud()`: may a public-data job use the cloud? A rejected key (401/402/403) pauses that service for an hour. An answer that should be JSON and is not, or an empty one, counts as a failure. `model_options` sends extra fields per model. `models()` lists what a key may use, for the health check. `status()` says why a service is paused |
| `core/research.py` | Deep reports and news digests use `public_cloud()` (study cards and public PR reviews already could) |
| `core/web.py` | `Tavily`: search and news when every free engine finds nothing; a used-up month pauses it for 6 hours; `usage()` for the health check |
| `core/health.py` | One check per API: no key → "skipped" (fine), else the key is accepted, every configured model still exists, and one of them answers |
| `.env.example` | The four keys, where to get each, and what each sees |
| `tests/test_apis.py` | 19 offline tests with mocked answers |
| `web/src/pages/Usage.tsx` | The Models page explains where the cloud may be used, and shows why a service is paused |

### Where the cloud may be used: decided in code

The small local model does not choose tools reliably (the Phase 1 lesson), so it never decides
this. `Router.public_cloud()` is true only when a key is set and `cloud.public_jobs` is on.
The jobs that call it work only on public data: web pages for a deep report, news articles for
a digest, a public repo's diff for a review. Chat stays local unless you switch Cloud on, and
even then personal memories are not sent (unchanged since Phase 1).

### When a service fails

| What happens | What Vision does |
|---|---|
| No key | that service is skipped |
| 401 / 402 / 403 (key or plan refused) | skipped for an hour |
| 429 (too fast, or the day's quota used up) | skipped for as long as the service asks (Retry-After), else a minute |
| 503 busy, timeout over 60 s, any other error | the next model is tried at once |
| Asked for JSON, got a sentence | the JSON inside the sentence is used; if there is none, the next model |
| Empty answer (a reasoning model spent every token thinking) | the next model |
| Every cloud model fails | the local model answers, as before |

## Testing it live

All live runs used the worktree's own empty memory store (none of your data), with your keys.

**1. Each key, through the new health checks.** The first run found two real problems:
- Gemini's `gemini-2.5-flash` is listed but closed to new keys (*"no longer available to new
  users"*). `gemini-flash-latest` was overloaded (48 s, 121 s, or a 503), so Vision uses
  **`gemini-flash-lite-latest`**, which answered in 1–2 s. The `-latest` names follow
  Google's renames.
- Mistral: the key was accepted, but every call was refused with 402 (no free API anymore,
  see above), so it was dropped.

- Groq (added last): the key works, but `llama-3.3-70b-versatile` and `qwen/qwen3-32b` are
  gone. It now offers `qwen/qwen3.8-27b`, which answers at once (0.4 s), and
  `openai/gpt-oss-120b`, which reasons first: with a small token cap it answered **nothing**,
  having spent the tokens thinking. Vision asks it for short reasoning
  (`reasoning_effort: low`, 0.6 s for a JSON answer), and an empty answer now counts as a
  failure. Chat uses Qwen; code, reviews and hard questions use gpt-oss.

Since a model can be listed and still refuse, the check now also asks each service for a
short answer (with room to think: the empty-answer rule caught the check's own 5-token cap
on OpenRouter's reasoning model).

**2. A deep report with Cloud off** ("What changed in Python 3.14?"): planning stayed on the
local model, and the three sections and the summary were written by Gemini Flash-Lite by
itself, since it is public web data: **34 s** in all. The same question on the local model
only: **65 s**; with Groq first: **30 s**. The runs read different pages (2 to 4 sections
kept), and most of the time is now spent reading the web, so the fair comparison is per
written part: **0.8 s on Groq, 1.3 s on Gemini, 11.8 s locally**. Outputs:
`docs/reports/data/p16-deep-report-groq.txt` and `-gemini.txt`.

![deep report and review eval: local vs cloud](img/phase-16-speed.svg)

**3. A chat with Cloud on**: routing stayed local (1.6 s), the answer came from Groq's Qwen in
**0.7 s** (Gemini Flash-Lite, before Groq: 1.5 s). 4.5 s for the whole command.

**4. The PR-review eval on cloud models** (`vision.py review eval --cloud`):

The first run **crashed**: Gemini Flash was overloaded, so the review went to
OpenRouter's free router, whose model answered in prose instead of the JSON asked for, and
nothing checked it. Ollama enforces JSON, but cloud models only "try". Fixed in the router (a
non-JSON answer is a failure, and the next model is tried; JSON wrapped in a sentence is
used), with a test.

| Run | Bugs found | Other bug/risk remarks | Time (5 PRs) |
|---|---|---|---|
| Local model (Phase 13, run 2) | 5/5 | 0 | 63 s |
| Cloud: Gemini Flash-Lite | 5/5 | 1 weak | 8 s |
| **Cloud: Groq gpt-oss-120b** (what Vision uses now) | **5/5** | 1 wrong | **6 s** |

Both cloud runs **explain the `retry-loop` bug correctly** (*"attempt == retries is never
true"*), which the local model got wrong in Phase 13. Checked by hand:
- Gemini's extra remark is weak: in the clean decoy file it warns that `status` could be
  `None`, but `status` is typed `str` and the old code also called `.title()`.
- Groq's extra remark is wrong: it says `Forbidden` is not imported, but the diff's own hunk
  header shows `class Forbidden` defined in the same file. The eval didn't count it as
  "other" because it sits next to the planted bug. As before, read each remark before posting.

Full outputs: `docs/reports/data/p16-review-eval-groq.txt` and `-gemini.txt`.

**5. Search fallback**: with the free engines made to find nothing, Tavily returned 3 results
in 1.8 s (Python docs and python.org), and news with dates. The dates came as
"Wed, 09 Dec 2026…" and were cut wrongly: fixed and tested.

**6. The Models page** (preview server from the worktree, port 8793, after a code question
with Cloud on, before Mistral was dropped): Mistral, tried first for code, refused with 402, so
it shows **paused 60 min, "key rejected (HTTP 402)"** in place of a bare "ready", and Gemini
answered in 1.2 s. The page's
text now says where the cloud may be used.

![Models page](img/phase-16-models.jpg)

## Quality pass

- `ruff check .` clean, `ruff format` applied.
- `pytest`: 327 passed.
- `healthcheck.py`: 28/31 on the first full run. The three failures were Mistral (since
  dropped), plus "Voice models" and "Voice", because the voice models are only in the main
  folder, not in this worktree (they pass there). After dropping Mistral, every API check
  passes: Tavily, Groq, Gemini and OpenRouter all answer. Generation speed 37.1 tokens/s,
  model 100% on the GPU.
- Simpler where possible: no new provider class (every service speaks the same format),
  the 429 handling became one small function, and the health check is one function per
  service, made from `config.yaml`.

## What's left for you

1. **Mistral:** nothing. Don't enable pay-as-you-go; you can delete its "Vision" key.
2. **Restart Vision** after the merge so it loads the new keys (done with "do it all").
3. The cloud is on for public-data jobs. To keep everything local except when you switch Cloud
   on, set `cloud.public_jobs: false` in `config.yaml`.
