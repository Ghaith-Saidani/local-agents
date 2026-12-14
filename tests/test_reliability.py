"""Phase 8: backups, restore, retention, logs, health alerts, update rollback (offline)."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import reliability as rel
from core.scheduler import Scheduler


@pytest.fixture
def home(tmp_path):
    """A fake Vision folder: memory (live WAL database, skills, finetune), config, .env."""
    project, memory = tmp_path / "project", tmp_path / "project" / "memory"
    (memory / "skills" / "adder").mkdir(parents=True)
    (memory / "skills" / "adder" / "skill.py").write_text("def run(): return 1\n")
    (memory / "finetune").mkdir()
    (memory / "finetune" / "data.jsonl").write_text('{"a": 1}\n')
    (project / "config.yaml").write_text("user: {}\n")
    (project / ".env").write_text("NTFY_TOPIC=secret\n")
    db = sqlite3.connect(memory / "vision.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE notes (text TEXT)")
    db.executemany("INSERT INTO notes VALUES (?)", [("one",), ("two",)])
    db.commit()  # still open: the rows live in vision.db-wal, as while Vision runs
    yield SimpleNamespace(project=project, memory=memory, root=tmp_path / "backups", db=db)
    db.close()


def notes(path):
    with closing(sqlite3.connect(path)) as db:
        return [r[0] for r in db.execute("SELECT text FROM notes ORDER BY rowid")]


def test_backup_then_restore_gives_back_the_original(home):
    info = rel.make_backup(home.root, home.memory, home.project, keep=14)
    saved = home.root / info["date"]
    assert notes(saved / "vision.db") == ["one", "two"]  # the WAL content is in the copy
    assert info["env"] and (saved / ".env").read_text() == "NTFY_TOPIC=secret\n"
    assert json.loads((saved / "manifest.json").read_text())["date"] == info["date"]

    # things change after the backup...
    home.db.execute("INSERT INTO notes VALUES ('three')")
    home.db.commit()
    home.db.close()
    (home.memory / "skills" / "adder" / "skill.py").write_text("broken")
    (home.project / ".env").write_text("NTFY_TOPIC=changed\n")

    out = rel.restore_backup(info["date"], home.root, home.memory, home.project)
    assert notes(home.memory / "vision.db") == ["one", "two"]
    assert (home.memory / "skills" / "adder" / "skill.py").read_text() == "def run(): return 1\n"
    assert (home.project / ".env").read_text() == "NTFY_TOPIC=secret\n"
    assert not (home.memory / "vision.db-wal").exists()
    # ...and the state before the restore was kept
    assert notes(Path(out["safety"]) / "vision.db") == ["one", "two", "three"]
    assert rel.list_backups(home.root)[0]["date"] == info["date"]  # safety copy not listed


def test_restore_refuses_a_missing_backup(home):
    with pytest.raises(FileNotFoundError):
        rel.restore_backup("2020-01-01", home.root, home.memory, home.project)
    with pytest.raises(FileNotFoundError):
        rel.restore_backup("../escape", home.root, home.memory, home.project)


def test_retention_keeps_the_newest_14(home):
    start = datetime(2026, 11, 1, 3, 0)
    for day in range(16):
        rel.make_backup(home.root, home.memory, home.project, keep=14, now=start + timedelta(day))
    dates = [b["date"] for b in rel.list_backups(home.root)]
    assert len(dates) == 14 and dates[0] == "2026-11-16" and dates[-1] == "2026-11-03"
    assert not list(home.root.glob(".*partial"))


def test_same_day_backup_replaces_the_first(home):
    rel.make_backup(home.root, home.memory, home.project, keep=14)
    rel.make_backup(home.root, home.memory, home.project, keep=14)
    assert len(rel.list_backups(home.root)) == 1


def test_env_never_goes_to_a_cloud_synced_folder(home, tmp_path):
    cloud = tmp_path / "OneDrive" / "VisionBackup"
    assert rel.cloud_synced(cloud) and not rel.cloud_synced(home.root)
    info = rel.make_backup(cloud, home.memory, home.project, keep=14)
    assert not info["env"] and not (cloud / info["date"] / ".env").exists()


def test_log_cleanup_keeps_30_days(tmp_path):
    for name in ("2026-10-01.jsonl", "2026-11-20.jsonl", "2026-12-08.jsonl", "notes.jsonl"):
        (tmp_path / name).write_text("{}\n")
    removed = rel.clean_logs(tmp_path, days=30, now=datetime(2026, 12, 8))
    assert removed == ["2026-10-01.jsonl"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "2026-11-20.jsonl", "2026-12-08.jsonl", "notes.jsonl",
    ]  # fmt: skip


def test_tray_log_rotates(tmp_path):
    log = rel.RotatingLog(tmp_path / "tray.log", max_bytes=100, backups=3)
    for i in range(30):
        log.write(f"line {i:02d} " + "x" * 20 + "\n")
    log.f.close()
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["tray.log", "tray.log.1", "tray.log.2", "tray.log.3"]
    assert "line 29" in (tmp_path / "tray.log").read_text()


@pytest.fixture
def rstore(tmp_path):
    with closing(rel.ReliabilityStore(tmp_path)) as s:
        yield s


def test_health_alerts_once_a_day(tmp_path, rstore):
    sched = Scheduler(tmp_path)
    bad = [
        {"name": "Docker running", "ok": False, "detail": "not running", "seconds": 0},
        {"name": "Ollama server reachable", "ok": True, "detail": "", "seconds": 0},
    ]
    first = rel.run_health(sched, rstore, bad)
    again = rel.run_health(sched, rstore, bad)
    assert first["alerted"] == ["Docker running"] and again["alerted"] == []
    titles = [n["title"] for n in sched.notifications()]
    assert titles == ["⚠ Vision needs a look"]  # one push, not two
    assert "Docker running: not running" in sched.notifications()[0]["body"]
    assert rstore.new_alerts(["Docker running"], day="2099-01-01") == ["Docker running"]
    ok = [{"name": "Docker running", "ok": True, "detail": "", "seconds": 0}]
    assert rel.run_health(sched, rstore, ok)["failed"] == 0  # all good: nothing sent
    assert len(sched.notifications()) == 1
    assert rstore.last_health()["failed"] == 0
    sched.close()


def test_start_after_a_crash_is_counted(rstore, tmp_path):
    assert rstore.mark_start() is False  # first start ever
    assert rstore.mark_start() is True  # no clean stop in between: it had died
    rstore.record("stop", reason="quit")
    assert rstore.mark_start() is False
    rstore.save_health([{"name": "Disk space", "ok": False, "detail": "low", "seconds": 0}])
    week = rstore.summary(7, root=tmp_path / "none")
    assert week["starts"] == 3 and week["restarts_after_crash"] == 1
    failure = week["health_failures"][0]
    assert (failure["name"], failure["count"], failure["last_detail"]) == ("Disk space", 1, "low")
    assert week["last_backup"] is None


def test_approved_restore_is_used_once(rstore, store, tmp_path):
    rstore.close()
    s = rel.ReliabilityStore(tmp_path)  # same vision.db as the memory store (approvals)
    aid = store.create_approval(
        tool="restore_backup", args={"date": "2026-12-07"}, tier=3, agent="reliability",
        conversation_id=None,
    )  # fmt: skip
    assert rel.approved_restore(s, "2026-12-07") is None  # still pending
    store.set_approval(aid, "approved")
    assert rel.approved_restore(s, "2026-12-06") is None  # another date
    assert rel.approved_restore(s, "2026-12-07") == aid
    s.record("restore", date="2026-12-07", approval=aid)
    assert rel.approved_restore(s, "2026-12-07") is None  # already used
    s.close()


class FakeShell:
    """Scripted command results: the first matching prefix decides."""

    def __init__(self, script):
        self.script, self.calls = script, []

    def __call__(self, cmd, timeout=0):
        self.calls.append(cmd)
        line = " ".join(map(str, cmd))
        for prefix, (code, out) in self.script.items():
            if prefix in line:
                return SimpleNamespace(returncode=code, stdout=out, stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _heads():
    heads = iter(["aaa111", "bbb222"])
    return lambda: (0, next(heads))


def test_failed_update_rolls_back(rstore):
    head = _heads()

    class Shell(FakeShell):
        def __call__(self, cmd, timeout=0):
            if cmd[:2] == ["git", "rev-parse"]:
                self.calls.append(cmd)
                code, out = head()
                return SimpleNamespace(returncode=code, stdout=out, stderr="")
            return super().__call__(cmd, timeout)

    sh = Shell({
        "git diff --name-only": (0, "core/x.py\nrequirements.txt\n"),
        "pytest": (1, "FAILED tests/test_x.py\n1 failed, 167 passed\n"),
    })  # fmt: skip
    r = rel.update(run=sh, say=lambda _: None, restart=False, store=rstore)
    assert not r["ok"] and "1 failed" in r["reason"]
    lines = [" ".join(map(str, c)) for c in sh.calls]
    assert "git reset --hard aaa111" in lines
    assert sum("pip install" in line for line in lines) == 2  # new, then the old again
    assert not any("npm" in line for line in lines)  # web/ unchanged: no rebuild
    assert rstore.events("update")[0]["detail"]["ok"] is False


def test_update_refuses_local_changes():
    sh = FakeShell({"git status": (0, " M core/x.py\n")})
    r = rel.update(run=sh, say=lambda _: None, restart=False)
    assert not r["ok"] and "uncommitted" in r["reason"]
    assert len(sh.calls) == 1  # nothing pulled


def test_update_already_up_to_date():
    sh = FakeShell({"git rev-parse": (0, "aaa111")})
    r = rel.update(run=sh, say=lambda _: None, restart=False)
    assert r == {"ok": True, "changed": False, "from": "aaa111", "to": "aaa111"}


def test_system_jobs_exist_once_and_backup_runs_first(tmp_path):
    sched = Scheduler(tmp_path)
    job = sched.ensure_daily("backup", "Nightly backup", "03:00", run_now=True)
    assert sched.due_jobs()[0]["id"] == job["id"]  # the first backup does not wait a night
    assert sched.ensure_daily("backup", "Nightly backup", "03:00")["id"] == job["id"]
    sched.ensure_daily("health", "Morning health check", "07:50")
    assert sorted(j["kind"] for j in sched.list_jobs()) == ["backup", "health"]
    sched.close()


def test_reliability_api(tmp_path, monkeypatch, store):
    from fastapi.testclient import TestClient

    from core.approvals import ApprovalManager
    from server import app as api

    monkeypatch.setenv("VISION_BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setattr(rel, "task_installed", lambda: True)
    monkeypatch.setattr(rel, "disk_layout", lambda: {"same_disk": False, "detail": "D: other"})
    (tmp_path / "backups" / "2026-12-07").mkdir(parents=True)
    sched, rs = Scheduler(tmp_path), rel.ReliabilityStore(tmp_path)
    saved = dict(api.state)
    api.state.clear()
    api.state.update(
        store=store, reliability=rs, approvals=ApprovalManager(store, timeout=1),
        vision=SimpleNamespace(scheduler=sched),
    )  # fmt: skip
    try:
        client = TestClient(api.app, base_url="http://127.0.0.1:8765")
        body = client.get("/api/reliability").json()
        assert body["watchdog"] is True and body["backups"][0]["date"] == "2026-12-07"
        assert body["week"]["starts"] == 0 and body["health"] is None
        assert client.post("/api/backups/restore", json={"date": "2026-01-01"}).status_code == 404
        assert client.post("/api/backups/restore", json={"date": "../x"}).status_code == 422
    finally:
        api.state.clear()
        api.state.update(saved)
        sched.close()
        rs.close()
