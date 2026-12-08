"""Phase 8 · Reliability: Vision stays on, warns only when something is wrong, never loses
its memory, and updates in one command.

- Watchdog: a Windows Task Scheduler task "Vision" (this user, no admin) starts the tray at
  logon and again every 5 minutes (a second trigger repeats from install time: a logon
  trigger's repetition only begins at the next logon). "IgnoreNew" means it does nothing
  while Vision runs, so a Vision that died is back within 5 minutes.
- Health: the quick checks of core/health.py run at startup and every morning; a failing
  check is pushed to the phone at most once a day.
- Backup: every night memory/vision.db (SQLite backup API: safe while Vision writes),
  memory/skills, memory/finetune, config.yaml and .env go to D:\\VisionBackup\\<date>\\;
  the newest 14 are kept. `vision.py restore <date>` needs your approval (tier 3) and keeps
  a safety copy of the current state first.
- Update: `vision.py update` pulls, installs, rebuilds and tests; red tests roll it back.
- Logs: daily logs older than 30 days are deleted; tray.log rotates at 5 MB (3 kept).

What happened is recorded in memory/vision.db (`reliability_events`, `health_runs`);
`ReliabilityStore.summary()` is what the weekly recap reads.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path

from .config import PROJECT_ROOT, load_config, logs_dir, project_path
from .db import TIME_FMT, SQLiteStore, new_id, now_str
from .health import NO_WINDOW, run_checks, run_quiet
from .logger import log_event

TASK_NAME = "Vision"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SAFETY_PREFIX = "before-restore-"
CLOUD_FOLDERS = ("onedrive", "dropbox", "google drive", "googledrive", "icloud")


def settings() -> dict:
    return load_config()["reliability"]


def memory_path() -> Path:
    return project_path(load_config()["paths"]["memory_dir"])


# ---------- what happened (memory/vision.db) ----------

SCHEMA = """
CREATE TABLE IF NOT EXISTS reliability_events (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS reliability_events_kind ON reliability_events (kind, created_at);
CREATE TABLE IF NOT EXISTS health_runs (
    id TEXT PRIMARY KEY, results TEXT NOT NULL, failed INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS health_alerts (
    check_name TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY (check_name, day));
"""

# kinds of reliability_events and their detail fields
#   start          after_crash (bool: the previous run never stopped cleanly)
#   stop           reason (quit, update, restore)
#   server_died    the API thread ended while the tray kept running (the tray then exits 1)
#   backup         date, path, size_mb, seconds, env (bool: .env copied)
#   backup_error   error
#   health_alert   checks (names pushed to the phone)
#   update         ok, from, to, reason
#   restore        date, safety (path of the copy of the state before), approval


class ReliabilityStore(SQLiteStore):
    SCHEMA = SCHEMA
    KEEP_RUNS = 500

    def record(self, kind: str, **detail) -> dict:
        event = {"id": new_id(), "kind": kind, "detail": detail, "created_at": now_str()}
        self._exec(
            "INSERT INTO reliability_events VALUES (?,?,?,?)",
            (event["id"], kind, json.dumps(detail, default=str), event["created_at"]),
        )
        return event

    def events(self, kind: str | None = None, since: str = "", limit: int = 500) -> list[dict]:
        sql = "SELECT * FROM reliability_events WHERE created_at>=?"
        params: tuple = (since,)
        if kind:
            sql += " AND kind=?"
            params += (kind,)
        rows = self._all(sql + " ORDER BY created_at DESC, rowid DESC LIMIT ?", (*params, limit))
        for r in rows:
            r["detail"] = json.loads(r["detail"])
        return rows

    def mark_start(self, **detail) -> bool:
        """Record a start; True when the previous run ended without a clean stop."""
        last = self._one(
            "SELECT kind FROM reliability_events WHERE kind IN ('start', 'stop') "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1"
        )
        after_crash = bool(last and last["kind"] == "start")
        self.record("start", after_crash=after_crash, **detail)
        return after_crash

    # ---------- health ----------
    def save_health(self, results: list[dict]) -> dict:
        run = {
            "id": new_id(),
            "results": results,
            "failed": sum(not r["ok"] for r in results),
            "created_at": now_str(),
        }
        self._write(
            (
                "INSERT INTO health_runs VALUES (?,?,?,?)",
                (run["id"], json.dumps(results), run["failed"], run["created_at"]),
            ),
            (
                "DELETE FROM health_runs WHERE id NOT IN "
                "(SELECT id FROM health_runs ORDER BY created_at DESC LIMIT ?)",
                (self.KEEP_RUNS,),
            ),
        )
        return run

    def health_runs(self, since: str = "", limit: int = 200) -> list[dict]:
        rows = self._all(
            "SELECT * FROM health_runs WHERE created_at>=? ORDER BY created_at DESC, rowid DESC "
            "LIMIT ?",
            (since, limit),
        )
        for r in rows:
            r["results"] = json.loads(r["results"])
        return rows

    def last_health(self) -> dict | None:
        runs = self.health_runs(limit=1)
        return runs[0] if runs else None

    def new_alerts(self, names: list[str], day: str | None = None) -> list[str]:
        """The failing checks not yet pushed today (and remember them as pushed)."""
        day = day or time.strftime("%Y-%m-%d")
        fresh = []
        for name in names:
            if self._exec("INSERT OR IGNORE INTO health_alerts VALUES (?,?)", (name, day)):
                fresh.append(name)
        return fresh

    # ---------- for the dashboard and the weekly recap ----------
    def summary(self, days: int = 7, root: Path | None = None) -> dict:
        """What happened in the last `days` days: restarts, health failures, backups."""
        since = (datetime.now() - timedelta(days=days)).strftime(TIME_FMT)
        starts = self.events("start", since)
        failures: dict[str, dict] = {}
        runs = self.health_runs(since, limit=10_000)
        for run in reversed(runs):  # oldest first: "last" ends up the newest
            for r in run["results"]:
                if not r["ok"]:
                    f = failures.setdefault(r["name"], {"name": r["name"], "count": 0})
                    f["count"] += 1
                    f.update(last_detail=r["detail"], last_at=run["created_at"])
        backups = list_backups(root)
        updates = self.events("update", since)
        return {
            "since": since,
            "starts": len(starts),
            "restarts_after_crash": sum(bool(e["detail"].get("after_crash")) for e in starts),
            "server_deaths": len(self.events("server_died", since)),
            "health_runs": len(runs),
            "health_failures": sorted(failures.values(), key=lambda f: -f["count"]),
            "alerts_sent": len(self.events("health_alert", since)),
            "backups_made": len(self.events("backup", since)),
            "backup_errors": [e["detail"] for e in self.events("backup_error", since)],
            "last_backup": backups[0] if backups else None,
            "updates": [e["detail"] | {"at": e["created_at"]} for e in updates],
        }


# ---------- health alerts ----------


def run_health(scheduler, store: ReliabilityStore, results: list[dict] | None = None) -> dict:
    """Run the quick checks, save the result, and notify (tray + phone) only about failures
    not already reported today."""
    results = run_checks(quick=True) if results is None else results
    run = store.save_health(results)
    failed = [r for r in results if not r["ok"]]
    fresh = store.new_alerts([r["name"] for r in failed])
    if fresh:
        lines = [f"✗ {r['name']}: {r['detail']}" for r in failed if r["name"] in fresh]
        scheduler.notify("⚠ Vision needs a look", "\n".join(lines))
        store.record("health_alert", checks=fresh)
    log_event("health_run", failed=[r["name"] for r in failed], alerted=fresh)
    return run | {"alerted": fresh}


# ---------- backups ----------


def backup_root() -> Path:
    return Path(os.getenv("VISION_BACKUP_DIR") or settings()["backup_dir"])


def cloud_synced(path: Path) -> bool:
    """A folder a sync app uploads (OneDrive, Dropbox...): .env must never go there."""
    return any(p.lower().startswith(CLOUD_FOLDERS) for p in Path(path).parts)


def sqlite_copy(src: Path, dst: Path) -> None:
    """A consistent copy of a live database (WAL included), checked after."""
    with closing(sqlite3.connect(src)) as s, closing(sqlite3.connect(dst)) as d:
        s.backup(d)
        check = d.execute("PRAGMA integrity_check").fetchone()[0]
    if check != "ok":
        raise RuntimeError(f"backup copy of {src.name} failed its integrity check: {check}")


def _folder_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def _copy_state(dest: Path, memory_dir: Path, project_root: Path, env: bool) -> list[str]:
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    if (memory_dir / "vision.db").exists():
        sqlite_copy(memory_dir / "vision.db", dest / "vision.db")
        copied.append("vision.db")
    for name in ("skills", "finetune"):
        if (memory_dir / name).is_dir():
            ignore = shutil.ignore_patterns("__pycache__", "_health")
            shutil.copytree(memory_dir / name, dest / name, ignore=ignore)
            copied.append(name)
    for name in ("config.yaml", ".env") if env else ("config.yaml",):
        if (project_root / name).is_file():
            shutil.copy2(project_root / name, dest / name)
            copied.append(name)
    return copied


def make_backup(
    root: Path | None = None,
    memory_dir: Path | None = None,
    project_root: Path = PROJECT_ROOT,
    keep: int | None = None,
    now: datetime | None = None,
) -> dict:
    """Back up Vision's state to <root>/<YYYY-MM-DD>/ (a second one the same day replaces
    the first), then keep only the newest `keep`."""
    start = time.perf_counter()
    root = Path(root or backup_root())
    memory_dir = Path(memory_dir or memory_path())
    day = (now or datetime.now()).strftime("%Y-%m-%d")
    root.mkdir(parents=True, exist_ok=True)
    partial = root / f".{day}.partial"  # a half-written backup never looks like a real one
    shutil.rmtree(partial, ignore_errors=True)
    env = not cloud_synced(root)
    copied = _copy_state(partial, memory_dir, project_root, env)
    info = {
        "date": day,
        "created_at": now_str(),
        "files": copied,
        "env": ".env" in copied,
        "size_mb": round(_folder_size(partial) / 1e6, 1),
        "seconds": round(time.perf_counter() - start, 1),
    }
    (partial / "manifest.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    final = root / day
    if final.exists():
        shutil.rmtree(final)
    partial.rename(final)
    prune(root, settings()["keep_backups"] if keep is None else keep)
    return info | {"path": str(final)}


def list_backups(root: Path | None = None) -> list[dict]:
    """Backups, newest first: {date, path, size_mb, created_at, mtime}."""
    root = Path(root or backup_root())
    if not root.is_dir():
        return []
    out = []
    for d in root.iterdir():
        if not (d.is_dir() and DATE_RE.match(d.name)):
            continue
        manifest = {}
        if (d / "manifest.json").is_file():
            manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        out.append({
            "date": d.name,
            "path": str(d),
            "size_mb": manifest.get("size_mb", round(_folder_size(d) / 1e6, 1)),
            "created_at": manifest.get("created_at", ""),
            "mtime": d.stat().st_mtime,
        })  # fmt: skip
    return sorted(out, key=lambda b: b["date"], reverse=True)


def prune(root: Path, keep: int, safety_keep: int = 3) -> list[str]:
    """Delete all but the newest `keep` backups (and all but 3 safety copies)."""
    removed = [b["path"] for b in list_backups(root)[keep:]]
    safety = sorted(root.glob(SAFETY_PREFIX + "*"), reverse=True)[safety_keep:]
    for path in [*removed, *map(str, safety)]:
        shutil.rmtree(path, ignore_errors=True)
    return removed


def restore_backup(
    date: str,
    root: Path | None = None,
    memory_dir: Path | None = None,
    project_root: Path = PROJECT_ROOT,
) -> dict:
    """Put a backup back. Vision must be stopped. The current state is copied first to
    <root>/before-restore-<time>/. config.yaml is not put back: it is in git and must match
    the code; the backup keeps it for reference."""
    root = Path(root or backup_root())
    memory_dir = Path(memory_dir or memory_path())
    src = root / date
    if not (DATE_RE.match(date) and (src / "vision.db").is_file()):
        raise FileNotFoundError(f"no backup for {date} in {root}")
    with closing(sqlite3.connect(src / "vision.db")) as db:  # check before touching anything
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"the backup of {date} is damaged")
    safety = root / f"{SAFETY_PREFIX}{time.strftime('%Y-%m-%d_%H%M%S')}"
    _copy_state(safety, memory_dir, project_root, env=not cloud_synced(root))
    # vision.db first: if anything still holds it open, this fails before any change
    (memory_dir / "vision.db").unlink(missing_ok=True)
    for extra in ("vision.db-wal", "vision.db-shm"):
        (memory_dir / extra).unlink(missing_ok=True)
    shutil.copy2(src / "vision.db", memory_dir / "vision.db")
    restored = ["vision.db"]
    for name in ("skills", "finetune"):
        if (src / name).is_dir():
            shutil.rmtree(memory_dir / name, ignore_errors=True)
            shutil.copytree(src / name, memory_dir / name)
            restored.append(name)
    if (src / ".env").is_file():
        shutil.copy2(src / ".env", project_root / ".env")
        restored.append(".env")
    return {"date": date, "restored": restored, "safety": str(safety)}


@cache
def disk_layout(backup_drive: str = "") -> dict:
    """Are the backups on another physical disk than C:? (a dead C: disk must not take the
    backups with it)."""
    drive = (backup_drive or backup_root().drive).rstrip(":")
    if sys.platform != "win32" or not drive:
        return {"same_disk": None, "detail": "unknown"}
    script = (
        "$c = (Get-Partition -DriveLetter C).DiskNumber; "
        f"$d = (Get-Partition -DriveLetter {drive[0]}).DiskNumber; "
        '$n = (Get-Disk -Number $d).FriendlyName; Write-Output "$c|$d|$n"'
    )
    try:
        r = run_quiet(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], 30)
        c, d, name = r.stdout.strip().split("|", 2)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"same_disk": None, "detail": f"could not read the disk of {drive}:"}
    if c == d:
        where = "C: itself" if drive[0].upper() == "C" else "the same disk as C:"
        return {"same_disk": True, "detail": f"the backups are on {where}"}
    return {"same_disk": False, "detail": f"{drive}: is another disk than C: ({name.strip()})"}


# ---------- logs ----------


def clean_logs(folder: Path | None = None, days: int | None = None, now=None) -> list[str]:
    """Delete daily logs (YYYY-MM-DD.jsonl) older than `days`."""
    folder = Path(folder or logs_dir())
    days = settings()["log_days"] if days is None else days
    cutoff = ((now or datetime.now()) - timedelta(days=days)).strftime("%Y-%m-%d")
    removed = []
    for f in folder.glob("*.jsonl"):
        if DATE_RE.match(f.stem) and f.stem < cutoff:
            f.unlink(missing_ok=True)
            removed.append(f.name)
    return removed


class RotatingLog(io.TextIOBase):
    """A text stream for sys.stdout/stderr that starts a new file past `max_bytes`,
    keeping `backups` old ones (tray.log.1 … tray.log.3)."""

    def __init__(self, path: Path, max_bytes: int = 5_000_000, backups: int = 3):
        self.path, self.max_bytes, self.backups = Path(path), max_bytes, backups
        self.lock = threading.Lock()
        self.f = open(self.path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115

    def _rotate(self) -> None:
        self.f.close()
        for i in range(self.backups - 1, 0, -1):
            older = self.path.with_name(f"{self.path.name}.{i}")
            if older.exists():
                os.replace(older, self.path.with_name(f"{self.path.name}.{i + 1}"))
        os.replace(self.path, self.path.with_name(f"{self.path.name}.1"))
        self.f = open(self.path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115

    def write(self, s: str) -> int:
        with self.lock:
            if self.f.tell() > self.max_bytes:
                try:
                    self._rotate()
                except OSError:  # something holds the old file: keep writing where we are
                    if self.f.closed:
                        self.f = open(self.path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
            return self.f.write(s)

    def flush(self) -> None:
        with self.lock:
            self.f.flush()

    def writable(self) -> bool:
        return True


def nightly(store: ReliabilityStore) -> dict:
    """The 03:00 job: backup, then old logs. A failure is recorded and raised (the
    scheduler then notifies you)."""
    try:
        info = make_backup()
    except Exception as e:
        store.record("backup_error", error=str(e)[:300])
        raise
    store.record("backup", **{k: info[k] for k in ("date", "path", "size_mb", "seconds", "env")})
    info["logs_removed"] = clean_logs()
    log_event("backup", **info)
    return info


# ---------- the watchdog task ----------

TASK_SCRIPT = """
$u = "$env:USERDOMAIN\\$env:USERNAME"
$a = New-ScheduledTaskAction -Execute $env:VISION_EXE -Argument $env:VISION_ARGS `
     -WorkingDirectory $env:VISION_DIR
$t = New-ScheduledTaskTrigger -AtLogOn -User $u
$t.Repetition = (New-ScheduledTaskTrigger -Once -At (Get-Date) `
     -RepetitionInterval (New-TimeSpan -Minutes 5)).Repetition
# a logon trigger only starts repeating at the NEXT logon: this one repeats from now on
$now = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
     -RepetitionInterval (New-TimeSpan -Minutes 5)
$s = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
     -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries `
     -DontStopIfGoingOnBatteries -StartWhenAvailable
$p = New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $env:VISION_TASK -Action $a -Trigger $t,$now -Settings $s `
     -Principal $p -Force `
     -Description 'Vision: starts at logon and again within 5 minutes if it stops' | Out-Null
"""


def pythonw() -> Path:
    venv = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    return venv if venv.exists() else Path(sys.executable).with_name("pythonw.exe")


def task_installed() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return run_quiet(["schtasks", "/Query", "/TN", TASK_NAME], 30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def install_task() -> None:
    """The watchdog task (current user, no admin): at logon, then every 5 minutes."""
    env = {
        **os.environ,
        "VISION_EXE": str(pythonw()),
        "VISION_ARGS": f'"{PROJECT_ROOT / "vision.py"}" tray --quiet',
        "VISION_DIR": str(PROJECT_ROOT),
        "VISION_TASK": TASK_NAME,
    }
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", TASK_SCRIPT],
        env=env, capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW,
    )  # fmt: skip
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[-400:] or "could not create the task")


def remove_task() -> None:
    run_quiet(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], 30)


# ---------- stop / start Vision (update, restore) ----------


def vision_pid(port: int | None = None) -> int | None:
    """The process serving Vision's port (the tray app or `vision.py serve`)."""
    import psutil

    port = port or load_config()["server"]["port"]
    for c in psutil.net_connections(kind="tcp"):
        if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port and c.pid:
            return c.pid
    return None


def stop_vision(reason: str, store: ReliabilityStore | None = None) -> bool:
    """Stop the running Vision; recorded as a clean stop (not a crash)."""
    import psutil

    pid = vision_pid()
    if not pid:
        return False
    own = store is None
    store = store or ReliabilityStore()
    try:
        store.record("stop", reason=reason, pid=pid)
    finally:
        if own:
            store.close()
    proc = psutil.Process(pid)
    proc.kill()
    proc.wait(30)
    return True


def start_vision() -> None:
    """Start the tray app: through the watchdog task when it exists, else directly."""
    if task_installed():
        run_quiet(["schtasks", "/Run", "/TN", TASK_NAME], 30)
        return
    spawn_detached([str(pythonw()), str(PROJECT_ROOT / "vision.py"), "tray", "--quiet"])


def spawn_detached(cmd: list[str]) -> None:
    """A process that outlives Vision (it may stop and restart Vision itself)."""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    try:  # leave the Task Scheduler's job, so stopping Vision does not stop this
        subprocess.Popen(cmd, cwd=PROJECT_ROOT, creationflags=flags | breakaway, close_fds=True)
    except OSError:
        subprocess.Popen(cmd, cwd=PROJECT_ROOT, creationflags=flags, close_fds=True)


# ---------- restore (tier 3: your approval) ----------


def approved_restore(store: ReliabilityStore, date: str, within_minutes: int = 15) -> str | None:
    """The id of an approved, not yet used restore of `date` (decided in the dashboard
    or on the phone in the last minutes)."""
    since = (datetime.now() - timedelta(minutes=within_minutes)).strftime(TIME_FMT)
    used = {e["detail"].get("approval") for e in store.events("restore")}
    for row in store._all(
        "SELECT id, args FROM approvals WHERE tool='restore_backup' AND status='approved' "
        "AND decided_at>=? ORDER BY decided_at DESC",
        (since,),
    ):
        if json.loads(row["args"]).get("date") == date and row["id"] not in used:
            return row["id"]
    return None


def run_restore(date: str, approval: str | None, say=print) -> dict:
    """Stop Vision, restore `date` (safety copy first), start Vision again."""
    with closing(ReliabilityStore()) as store:
        stop_vision("restore", store)
    try:
        info = restore_backup(date)  # no connection to vision.db may stay open here
        with closing(ReliabilityStore()) as store:
            # the stop recorded above went with the old database: record it again, so the
            # next start does not count as a crash
            store.record("stop", reason="restore")
            store.record("restore", date=date, safety=info["safety"], approval=approval)
        say(f"Restored {date} ({', '.join(info['restored'])}). Before: {info['safety']}")
        return info
    finally:
        start_vision()


# ---------- update ----------


class UpdateError(RuntimeError):
    pass


def update(
    project_root: Path = PROJECT_ROOT,
    run=None,
    say=print,
    restart: bool = True,
    store: ReliabilityStore | None = None,
) -> dict:
    """git pull, install, rebuild, offline tests. Red: back to the previous commit."""

    def default_run(cmd: list[str], timeout: float = 900):
        return run_quiet(cmd, timeout, cwd=project_root)

    run = run or default_run

    def step(label: str, cmd: list[str], timeout: float = 900) -> str:
        say(f"· {label}")
        r = run(cmd, timeout)
        out = (r.stdout or "") + (r.stderr or "")
        if r.returncode != 0:
            last = [line for line in out.strip().splitlines() if line.strip()][-1:] or ["failed"]
            raise UpdateError(f"{label}: {last[0][:300]}")
        return (r.stdout or "").strip()

    if step("Checking for local changes", ["git", "status", "--porcelain", "--untracked-files=no"]):
        return {"ok": False, "reason": "you have uncommitted changes: commit or stash them first"}
    old = step("Current version", ["git", "rev-parse", "HEAD"])
    try:
        step("Pulling", ["git", "pull", "--ff-only"], 300)
    except UpdateError as e:
        return {"ok": False, "reason": str(e)}
    new = step("New version", ["git", "rev-parse", "HEAD"])
    if new == old:
        say("Already up to date.")
        return {"ok": True, "changed": False, "from": old, "to": new}
    changed = step("Changed files", ["git", "diff", "--name-only", old, new]).splitlines()
    reqs = "requirements.txt" in changed
    web = any(f.startswith("web/") for f in changed)
    pip = [sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"]
    npm = [shutil.which("npm") or "npm", "--prefix", "web", "run", "build"]
    try:
        if reqs:
            step("Installing packages", pip)
        if web:
            step("Building the dashboard", npm)
        step("Running the offline tests", [sys.executable, "-m", "pytest", "-q"], 1800)
    except UpdateError as e:
        say(f"✗ {e}\nGoing back to {old[:7]}…")
        run(["git", "reset", "--hard", old], 120)
        for needed, cmd in ((reqs, pip), (web, npm)):
            if needed:
                run(cmd, 900)
        result = {"ok": False, "from": old, "to": new, "reason": str(e)}
    else:
        result = {"ok": True, "changed": True, "from": old, "to": new, "files": len(changed)}
    _record_update(result, store)
    if result["ok"] and restart and stop_vision("update"):
        start_vision()
        say("Vision restarted.")
    return result


def _record_update(result: dict, store: ReliabilityStore | None) -> None:
    detail = {k: result.get(k) for k in ("ok", "from", "to", "reason")}
    try:
        if store:
            store.record("update", **detail)
            return
        with closing(ReliabilityStore()) as own:
            own.record("update", **detail)
    except sqlite3.Error as e:
        log_event("update_record_error", error=repr(e))
