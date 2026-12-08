# Phase 8 · Reliability

**Goal:** Vision is always on, comes back by itself after a crash, warns only when something
is wrong, never loses its memory, and updates in one command.

## Approaches considered
- **Windows Task Scheduler (chosen):** built into Windows, per-user task, no admin, no new process.
- Small launcher script that restarts the tray: simple, but nothing watches the launcher.
- Windows service: ruled out (Phase 4 decision; a service has no desktop session, so no
  voice, tray icon or notifications).

## Findings that shaped it
- Today the server runs in a daemon thread inside the tray process (`server/tray.py`): if the
  thread dies the icon stays but nothing answers; if the process dies nothing restarts it
  until next login (Startup-folder shortcut).
- Task Scheduler's "restart on failure" is unreliable for a process that crashes later, so the
  task **starts at logon and repeats every 5 minutes** with *MultipleInstances = IgnoreNew*.
- `run_tray()` opens the browser when Vision already runs: the scheduled start needs a
  **quiet flag** so no tab opens every 5 minutes.
- `memory/vision.db` is in WAL mode (`vision.db-wal` ~4 MB): a file copy can be inconsistent.
  Backups use the **SQLite backup API**.

## Design
1. **Watchdog:** task "Vision" (current user) replaces the Startup shortcut; the tray's
   "Start at login" toggles the task. If the uvicorn thread dies, the tray exits non-zero so
   the next 5-minute run restarts it.
2. **Health alerts:** the checks in `healthcheck.py` become callable from code; run at startup
   and at 07:50 (before the 08:00 briefing). **Push only on failure**, the same failure at most
   once a day. Dashboard card with the last result. Includes "gh logged in" (needed by Phase 10).
3. **`vision.py update`:** git pull, pip install -r requirements.txt, `npm run build`, offline
   tests; green → restart through the task; red → go back to the previous commit and say why.
4. **Backup:** 03:00 nightly to `D:\VisionBackup\<date>\`: vision.db (backup API),
   `memory/skills`, `memory/finetune`, `config.yaml`, `.env`. Keep 14. `vision.py restore <date>`
   is tier 3: stop Vision, keep a safety copy of the current state, restore, start. Check
   whether D: is a different physical disk than C: and tell the user if not. Never copy `.env`
   to a cloud-synced folder.
5. **Logs:** delete daily `logs/*.jsonl` older than 30 days; `tray.log` rotating 5 MB × 3.

## Files
New `core/reliability.py` (task setup, backup/restore, log cleanup, scheduled health).
Changed `server/tray.py`, `core/scheduler.py` (backup + health jobs like `ensure_briefing`),
`healthcheck.py`, `vision.py` (`update`, `restore`), dashboard health/backup card.

## Tests
Offline: backup → restore round trip equals original; retention keeps 14; log cleanup;
health alerts de-duplicated; failed update rolls back. Live: kill Vision → back within
5 minutes; stop Docker → phone push; a real update; a real restore (approval card).

**Done when:** a killed Vision comes back by itself, a failing check reaches the phone, and
last night's backup can be restored.
