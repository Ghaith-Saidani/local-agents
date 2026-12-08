# Next phases (designed 8 Dec 2026)

Designs agreed with the user in a brainstorming session. "Production" means **a reliable
everyday app for the user** (not an app for others, not a hosted service). Calendar / email
was considered and **dropped for now**: it would reverse the Phase 2 rule "never touch my
personal files".

| Phase | Design | Depends on | Size |
|---|---|---|---|
| 8 | [Reliability](phase-8-reliability.md) | — | Medium |
| 9 | [Weekly recap](phase-9-weekly-recap.md) | 8 (reliability section) | Small |
| 10 | [CI + GitHub watcher](phase-10-github-watcher.md) | — | Medium |
| 11 | [Screen helper](phase-11-screen-helper.md) | — | Medium |
| 12 | [Study / quiz mode](phase-12-study.md) | 9 (one stats line, optional) | Medium–large |
| 13 | [PR reviewer](phase-13-pr-reviewer.md) | 10 ("Review it" button) | Medium–large |

Rules shared by all of them (from earlier phases):
- Decisions that matter are made **in code**; the small model only fills **flat JSON fields**.
- Outside text (web pages, screen text, strangers' PRs, CI logs) is **untrusted**: writes need
  approval and reflection ignores it.
- Anything that posts, pushes, restores or sends asks the user (tier 3). Approval cards are
  the user's decision.
- Nothing personal goes to cloud models. Free providers only.
- Reply language follows the user (`core/language.py`).
