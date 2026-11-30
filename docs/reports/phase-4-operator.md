# Phase 4 report: Operator and Scheduler

**Date:** 1 December 2026 · **Status:** ✅ complete · **Tests:** 79 passed (Windows and Linux) ·
**Health check:** 14/14 · **Lint:** clean

## In one paragraph

Vision now **runs in the background** with an icon next to the clock, starts when you log
in, and **works on a schedule**: every morning at 08:00 it prepares a **briefing**
(weather in Paris and Limoges, news on your topics, PC health, coding tasks, today's
schedule) and announces it with a Windows notification. You can add **reminders and
recurring tasks in your own words** ("rappelle-moi demain à 14h…", "every Monday at 9
check the news on Qt"). It checks the **PC's health** and, only when you ask, **sorts a
folder** after showing you the plan.

![The Today page: scheduled tasks, PC health, notifications and the briefing](img/p4-today.jpg)

### Your decisions for this phase

| Question | Your choice |
|---|---|
| Running in the background | **Tray app started at login** (no Windows service, no admin) |
| File organizer | **Only when you ask**, for a folder you name; nothing automatic |
| PC actions | **Show the plan, you approve**; every move recorded and undoable |
| Briefing | **08:00**: news topics, PC health, weather (**Paris, Limoges**), coding tasks + reminders, and tasks you add later |

### Goals and results

| Goal | Result |
|---|---|
| The morning briefing arrives by itself | ✅ daily job at 08:00 (runs at startup if the PC was off), saved + notified |
| Reminders and tasks from your own words | ✅ 8/8 test requests understood (English and French) |
| Background app + tray + start at login | ✅ icon menu, Windows notifications, pause, login shortcut |
| PC health | ✅ CPU, memory, disks, GPU temperature, battery, warnings |
| Organizer, safely | ✅ plan → your approval → move → undo; risky folders refused |
| File-change watchers | ⏭ moved to later (not needed with the organizer on demand) |

---

## Step 1: Running in the background

![Vision in the background](img/p4-background.svg)

- `python vision.py tray` starts the server and the dashboard in the background and puts
  an icon next to the clock: **open dashboard, briefing now, pause scheduled tasks, start at
  login, quit**. Starting it a second time just opens the dashboard.
- **Start at login** is a shortcut in your own Startup folder (`vision.py autostart on`,
  or the tray menu): no admin rights, nothing to install, removed in one click.
- At login it runs with `pythonw.exe` (no console window); its output goes to `logs/`.

## Step 2: Scheduled jobs

A job has a **schedule** (once, daily, weekly, every N hours) and does one thing:
**briefing**, **reminder** (shows your text) or **prompt** (Vision does something and
reports back, like a chat message you'd have typed at that time).

- One loop checks every minute for due jobs, then for due news topics.
- **If the PC was off** at the scheduled time, the job runs once when Vision starts, then
  continues on its normal schedule (missed runs are not repeated).
- **Pause** stops everything scheduled at once (tray or Today page).
- Results become **notifications**: a Windows notification from the tray icon, and a list
  on the Today page with an unread badge.

### From your words to a schedule

The model turns your sentence into fields, then **code checks them** (valid time, weekday,
not in the past). Relative times ("in 20 minutes", "dans 2 heures") are computed in code.

| Request | Understood as |
|---|---|
| remind me in 2 minutes to stretch | reminder · once, today at the exact minute |
| every Monday at 9 check the news about Qt and summarize it | **task for Vision** · every Monday at 09:00 |
| rappelle-moi demain à 14h d'appeler la banque | reminder · tomorrow at 14:00 |
| every day at 18:30 remind me to drink water | reminder · every day at 18:30 |
| every 3 hours remind me to take a break | reminder · every 3 hours |
| on Friday at 17:00 summarize what I did this week | reminder · Friday 4 Dec at 17:00 |
| chaque mercredi à 20h vérifie les nouvelles sur Mistral AI | **task for Vision** · every Wednesday at 20:00 |
| remind me on December 24 at 10:00 to buy gifts | reminder · 24 Dec at 10:00 |

## Step 3: The daily briefing

Assembled **in code** (fast and predictable): weather from Open-Meteo (free, no account;
only the city names are sent), new digests on your news topics (topics not checked in the
last hour are checked first), PC health with warnings, coding tasks waiting for review,
and what's scheduled for the rest of the day. It's saved in the Library (filter
"Briefing") and the notification shows the weather and any PC warning.

## Step 4: PC health and the organizer

**PC health** reads CPU, memory, every disk, the GPU (load, memory, temperature through
`nvidia-smi`), battery and uptime, and warns about a nearly full disk, high memory, a hot
GPU, low battery or no restart for a week.

![The organizer: nothing moves until you say so](img/p4-organizer.svg)

![In chat: the approval card shows every file and where it would go](img/p4-organize.jpg)

## Step 5: Chat, dashboard and terminal

- **Chat** got 7 new tools. Unlike web and code (Phases 2–3), the model **did call them
  correctly by itself**: a French reminder, "How is my PC doing?", "What reminders do I
  have?" and "Range le dossier …" each used the right tool on the first try.
- **Today page** (now the start page): scheduled tasks (add in your words, on/off, run
  now, delete), PC health meters, notifications, the latest briefing, pause, briefing now.
- **Terminal:** `tray`, `autostart on|off`, `briefing`, `schedule "…"`, `jobs`,
  `unschedule`, `pc`, `organize "<folder>"`, `undo-organize`.

---

## Problems found while testing, and the fixes

### 1. Schedules misunderstood, and an example copied ⚠
The first version asked the model for a nested schedule. It put the date inside the time
field and, for "every Monday at 9 check the news about Qt", it answered **"remind me to call
Sam"**, copied from the example in my prompt. **Fix:** flat fields, a prompt with no example
values, relative times computed in code, and every schedule validated in code. Result:
**8/8** requests right.

### 2. Every scheduled job would have "failed"
A test caught it: a log call used a parameter name already used by the logger, so the job
crashed after doing its work and reported a failure. **Fix:** renamed; covered by tests.

### 3. French requests, English answers
"Rappelle-moi…" got "I'll remind you…": the English tool results pull the small model
toward English. **Fix:** when your message is in French, Vision is told explicitly to answer
in French (the same fix as for research in Phase 2).

### 4. Repeated database code
Three stores (library, coding tasks, scheduler) had the same SQLite setup copied. **Fix:**
one small shared base class (`core/db.py`); the library and coding tasks now use it too.

### 5. Approvals stay yours
During the live test (8 dummy files in a test folder on the Desktop), the approval card was
left for you rather than clicked by the test: approving Vision's actions is your decision.
It was approved from the dashboard, and Vision sorted the 8 files into 7 folders correctly
and answered in French, offering to undo. Undo is covered by the offline tests with real
files in a temporary folder; the test folder was deleted afterwards.

---

## Quality pass

| Area | Result |
|---|---|
| Tests | **79** offline tests (was 64): schedules (each kind, validation, relative times), due jobs and catch-up, pause, one-off jobs, notifications, organizer (plan, name clashes, partial and recent files, undo, risky folders), health warnings, briefing sections, job runner (reminder, prompt, failure), organizer denied |
| Lint / format | `ruff` clean |
| Health check | **14/14**, two new: PC health + weather, and the tray icon |
| Dashboard | type-checked build, no errors |
| Linux (sandbox) | 79/79 pass in Docker (one test depended on the time of day near midnight UTC; fixed) |

## Known limits

- Scheduled jobs run only while Vision is running (the tray app at login covers that).
- News relevance depends on the free search: for "Qt framework" one digest was about Qt
  Group's share price.
- Windows notifications are short; the full text is on the Today page.
- Pending Windows updates are not in the PC health yet (the check takes about a minute).

## Next: Phase 5, Phone and voice

A Telegram bot that answers only you and lets you approve actions from your phone, and
voice with the wake word "Vision".

## Files added or changed

`core/scheduler.py` · `core/briefing.py` · `core/operator.py` · `core/operator_tools.py` ·
`core/db.py` · `server/tray.py` · `core/orchestrator.py` · `core/library.py` and
`core/coder.py` (shared database code) · `server/app.py` (today, jobs, briefing, PC, pause)
· `vision.py` · `healthcheck.py` · `config.yaml` · `requirements.txt` · `web/` (Today page)
· `tests/test_operator.py`
