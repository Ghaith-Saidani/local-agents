"""GitHub watcher: hear about what matters on GitHub without opening it.

Every 10 minutes (config `watch.github`), plain code asks the `gh` CLI (already logged in):
    CI runs            failed workflow runs on the watched repos
    issues and PRs     new ones opened by someone else on the watched repos
    notifications      mentions, review requests, replies (all your repos)
No model and no Docker: watching is yes/no logic. Conditional requests (ETag) make an
unchanged answer free. Each alert is stored once under its key, so the same thing never
alerts twice, and only things that happened after the watcher first started count. During
quiet hours an alert is held for the morning briefing ("GitHub" section) instead of a push.

Alerts carry action buttons (phone push and dashboard card), listed in ACTIONS:
    fix     a failed CI run on main or one of your own branches -> a Coder task with the
            failed log, on its own branch; its pull request waits for your approval (tier 3)
    ignore  dismiss the alert
A stranger's branch or PR is report-only: its logs and texts may carry instructions
(prompt injection), so they never reach the Coder or a model.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from .agent import _no_emit
from .config import load_config
from .db import SQLiteStore, new_id, now_str
from .logger import log_event
from .projects import load_projects
from .scheduler import _hhmm

if TYPE_CHECKING:
    from .orchestrator import Vision

SCHEMA = """
CREATE TABLE IF NOT EXISTS github_alerts (
    id TEXT PRIMARY KEY, key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, repo TEXT NOT NULL,
    headline TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '',
    run_id INTEGER NOT NULL DEFAULT 0, number INTEGER NOT NULL DEFAULT 0,
    own INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
    task_id TEXT NOT NULL DEFAULT '', happened_at TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS github_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# kind:   ci_failed | issue | pr | notification
# own:    1 = a run on the default branch or pushed by you, in the repo itself (Fix it allowed)
# status: new (pushed) | held (quiet hours, for the briefing) | ignored | fixing |
#         fix_ready (waiting for your PR approval) | fixed (PR opened) | fix_failed | not_pushed

FAILED = {"failure", "timed_out", "startup_failure"}
REASONS = {  # notification reasons worth a push (CI is covered by the runs themselves)
    "mention": "You were mentioned",
    "team_mention": "Your team was mentioned",
    "review_requested": "Review requested",
    "comment": "New reply",
    "author": "New activity on your thread",
    "assign": "Assigned to you",
}
LOG_CHARS = 3000  # failed log given to the Coder (its prompt shares a 4096-token context)
TIMESTAMP = re.compile(r"^﻿?\d{4}-\d\d-\d\dT[\d:.]+Z ?")
ANSI = re.compile(r"(\x1b|\^\[)\[[0-9;]*m")  # colours (gh may print ESC as "^[")
FIX_TASK = """The GitHub CI run "{workflow}" failed on branch {branch}. Make it pass:
fix the code (or the test, if the test is wrong). Failed log (trimmed):
```
{log}
```"""


class GhError(RuntimeError):
    pass


def run_gh(args: list[str], timeout: int = 60) -> tuple[int, str]:
    """Run the gh CLI (no shell, no console window); returns (exit code, output)."""
    exe = shutil.which("gh")
    if not exe:
        raise GhError("the GitHub CLI (gh) is not installed")
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    r = subprocess.run(
        [exe, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=flags,
    )
    return r.returncode, r.stdout if r.returncode == 0 else r.stdout + "\n" + r.stderr


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")  # GitHub's own format


def in_quiet_hours(spec: str, now: datetime) -> bool:
    """`spec` like "23:00-07:00" (may cross midnight); empty = never quiet."""
    if not spec:
        return False
    start, end = (_hhmm(x) for x in spec.split("-"))
    t = (now.hour, now.minute)
    return start <= t < end if start <= end else t >= start or t < end


def trim_log(raw: str, limit: int = LOG_CHARS) -> str:
    """`gh run view --log-failed` lines are "job<TAB>step<TAB>time text": keep the text,
    drop colours, empty lines and each step's header (its shell and environment: only the
    command is kept), and keep the end (where errors and summaries are)."""
    lines, header = [], False
    for line in raw.splitlines():
        text = ANSI.sub("", TIMESTAMP.sub("", line.split("\t")[-1])).rstrip()
        if text.startswith("##[group]"):
            header = True
            lines.append("$ " + text.removeprefix("##[group]").removeprefix("Run "))
        elif text.startswith("##[endgroup]"):
            header = False
        elif text.strip() and not header:
            lines.append(text.replace("##[error]", "ERROR: "))
    out = "\n".join(lines)
    return out if len(out) <= limit else "...[earlier lines cut]\n" + out[-limit:]


def html_url(api_url: str | None, repo: str) -> str:
    """API link of a notification's subject -> its page on github.com."""
    if not api_url:
        return f"https://github.com/{repo}"
    url = api_url.replace("https://api.github.com/repos/", "https://github.com/")
    return url.replace("/pulls/", "/pull/")


def project_for(repo: str) -> str | None:
    """The Coder project for a repo: same name (only projects in config.yaml)."""
    name = repo.split("/")[-1]
    return name if name in load_projects() else None


# ---------- actions (buttons on the push and the dashboard card) ----------


@dataclass(frozen=True)
class Action:
    """A button on an alert. `allowed` decides in code when it is offered (and checked
    again when it is pressed); `run` does it in the background. `busy` is the status set
    the moment it is pressed (so a double tap can't start it twice); `coder`: it uses the
    Coder, so it waits for any other coding task first (one GPU, one model)."""

    label: str
    allowed: Callable[[dict], bool]
    run: Callable[[Watcher, dict, Vision], Awaitable[None]]
    busy: str = ""
    coder: bool = False


OPEN = ("new", "held")
RETRY = ("fix_failed", "not_pushed")


def can_fix(alert: dict) -> bool:
    return (
        alert["kind"] == "ci_failed"
        and bool(alert["own"])  # never a stranger's branch or fork: its log is untrusted
        and alert["status"] in (*OPEN, *RETRY)
        and project_for(alert["repo"]) is not None
    )


async def fix(watcher: Watcher, alert: dict, vision: Vision) -> None:
    """Fix it: the Coder gets the failed log and works on its own branch from the failed
    one, tests in Docker; if the tests pass, the PR waits for your approval (tier 3)."""
    aid = alert["id"]
    try:
        log = await asyncio.to_thread(watcher.failed_log, alert)
        task = FIX_TASK.format(workflow=alert["title"], branch=alert["branch"], log=log)
        record = await vision.coder.fix(
            task,
            project_for(alert["repo"]),
            approve=vision.approver(_no_emit, agent="watcher"),
            name=f"fix-ci-{alert['number']}",
            base=alert["branch"],
        )
    except Exception as e:
        log_event("github_fix_error", id=aid, error=repr(e))
        watcher.update(aid, status="fix_failed", note=f"Could not start the fix: {e}"[:400])
        vision.scheduler.notify("GitHub · Fix it failed", f"{alert['title']}: {e}"[:500])
        return
    watcher.update(aid, task_id=record["id"])
    if record["status"] != "ready":
        note = f"The Coder could not make the tests pass ({record['status']}): see the Code tab."
        watcher.update(aid, status="fix_failed", note=note)
        vision.scheduler.notify("GitHub · Fix it failed", f"{alert['title']}\n{note}")
        return
    watcher.update(aid, status="fix_ready", note=f"branch {record['branch']}")
    details = {
        "task_id": record["id"],
        "branch": record["branch"],
        "into": alert["branch"],
        "summary": record["summary"],
        "changes": record["diff_stat"],
    }
    approved = vision.approvals is not None and await vision.approvals.request(
        tool="open_pull_request",
        args=details,
        tier=3,
        agent="watcher",
        conversation_id=None,
        emit=_no_emit,
        wait=watcher.approval_hours * 3600,
    )
    if not approved:
        note = "Pull request not opened (not approved). The fix is in the Code tab."
        watcher.update(aid, status="not_pushed", note=note)
        return
    try:
        url = await asyncio.to_thread(vision.coder.open_pr, record["id"])
    except Exception as e:
        watcher.update(aid, status="not_pushed", note=f"Opening the PR failed: {e}"[:400])
        return
    watcher.update(aid, status="fixed", note=url)
    vision.scheduler.notify("GitHub · Fix ready for review", f"{alert['title']}\n{url}")


REVIEWED = ("reviewed", "review_failed")


def can_review(alert: dict) -> bool:
    """Review it (Phase 13): any new PR alert; the reviewer has no tools, a stranger's code
    runs only in Docker without network, and nothing is posted without your approval."""
    return alert["kind"] == "pr" and alert["status"] in (*OPEN, "review_failed")


async def review(watcher: Watcher, alert: dict, vision: Vision) -> None:
    """Review it: checklist + draft review on the Reviews page (core/reviewer.py)."""
    aid = alert["id"]
    r = await vision.reviewer.review(alert["repo"], int(alert["number"]))
    if r["status"] != "draft":
        note = f"The review failed: {r.get('error') or r['status']}"[:400]
        watcher.update(aid, status="review_failed", note=note)
        vision.scheduler.notify("GitHub · Review failed", f"{alert['headline']}\n{note}")
        return
    failed = [c["name"] for c in r["checks"] if not c["ok"]]
    note = (
        f"Draft ready on the Reviews page: {len(r['comments'])} remark(s)"
        + (f", check {', '.join(failed)}" if failed else ", all checks pass")
        + (" (local model, lower confidence)." if r["local"] else ".")
    )
    watcher.update(aid, status="reviewed", note=note)
    vision.scheduler.notify("GitHub · Review draft ready", f"{alert['headline']}\n{note}")


async def ignore(watcher: Watcher, alert: dict, vision: Vision) -> None:
    watcher.update(alert["id"], status="ignored")


ACTIONS: dict[str, Action] = {
    "fix": Action("Fix it", can_fix, fix, busy="fixing", coder=True),
    "review": Action("Review it", can_review, review, busy="reviewing", coder=True),
    "ignore": Action("Ignore", lambda a: a["status"] in (*OPEN, *RETRY, *REVIEWED), ignore),
}


# ---------- the watcher ----------


class Watcher(SQLiteStore):
    """Polls GitHub through `gh` and keeps the alerts (memory/vision.db). `listeners` get
    each new alert that is not held for quiet hours (the phone push registers one)."""

    SCHEMA = SCHEMA

    def __init__(self, base_dir=None, gh: Callable[[list[str]], tuple[int, str]] = run_gh):
        super().__init__(base_dir)
        cfg = load_config().get("watch", {}).get("github") or {}
        self.enabled = cfg.get("enabled", True)
        self.every = float(cfg.get("every_minutes", 10)) * 60
        self.repo_names: list[str] = list(cfg.get("repos") or ["local-agents"])
        self.quiet = str(cfg.get("quiet_hours") or "")
        self.approval_hours = float(cfg.get("approval_hours", 12))
        self.gh = gh
        self.listeners: list[Callable[[dict], None]] = []
        self.login = ""
        self.etags: dict[str, str] = {}
        self.cache: dict[str, object] = {}  # last answer per path, reused on "304 unchanged"
        self.default_branch: dict[str, str] = {}
        self.last_poll = 0.0  # time.time() of the last check
        self.last_ok = ""
        self.last_error = ""
        # a fix (or its approval card) never survives a restart: offer Fix it again
        self._exec(
            "UPDATE github_alerts SET status='not_pushed', note=? "
            "WHERE status IN ('fixing', 'fix_ready')",
            ("Vision restarted before the fix finished: press Fix it again.",),
        )

    # ---------- gh ----------
    def api(self, path: str):
        """GET a GitHub API path; an unchanged answer (304) costs nothing and reuses the last."""
        args = ["api", "-i", path]
        if path in self.etags:
            args = ["api", "-i", "-H", f"If-None-Match: {self.etags[path]}", path]
        code, out = self.gh(args)
        head, _, body = out.replace("\r\n", "\n").partition("\n\n")
        status = head.split(" ", 2)[1] if head.startswith("HTTP") else ""
        if status == "304" and path in self.cache:
            return self.cache[path]
        if code != 0 or not status.startswith("2"):
            raise GhError(f"gh api {path}: {(body or head).strip()[:300] or 'failed'}")
        data = json.loads(body)
        etag = re.search(r"(?im)^etag:\s*(.+)$", head)
        if etag:
            self.etags[path], self.cache[path] = etag.group(1).strip(), data
        return data

    def me(self) -> str:
        if not self.login:
            self.login = self.api("user")["login"]
        return self.login

    def repos(self) -> list[str]:
        """Config names; a bare name is one of your own repos."""
        return [r if "/" in r else f"{self.me()}/{r}" for r in self.repo_names]

    def failed_log(self, alert: dict) -> str:
        code, out = self.gh(["run", "view", str(alert["run_id"]), "--repo", alert["repo"],
                             "--log-failed"])  # fmt: skip
        if code != 0:
            raise GhError(f"could not read the failed log: {out.strip()[:300]}")
        return trim_log(out)

    # ---------- what counts as an alert ----------
    def _runs(self, repo: str) -> list[dict]:
        if repo not in self.default_branch:
            self.default_branch[repo] = self.api(f"repos/{repo}")["default_branch"]
        out = []
        for r in self.api(f"repos/{repo}/actions/runs?per_page=20")["workflow_runs"]:
            if r.get("status") != "completed" or r.get("conclusion") not in FAILED:
                continue
            actor = (r.get("triggering_actor") or r.get("actor") or {}).get("login", "")
            same_repo = (r.get("head_repository") or {}).get("full_name") == repo
            branch = r.get("head_branch") or ""
            own = same_repo and (branch == self.default_branch[repo] or actor == self.me())
            out.append({
                "key": f"run:{repo}:{r['id']}:{r.get('run_attempt', 1)}",
                "kind": "ci_failed", "repo": repo, "headline": f"CI failed on {branch}",
                "title": r.get("name") or "CI", "url": r.get("html_url", ""),
                "branch": branch, "author": actor, "run_id": r["id"],
                "number": r.get("run_number", 0), "own": own, "at": r.get("updated_at", ""),
            })  # fmt: skip
        return out

    def _issues(self, repo: str) -> list[dict]:
        path = f"repos/{repo}/issues?state=all&sort=created&direction=desc&per_page=20"
        out = []
        for i in self.api(path):
            author = (i.get("user") or {}).get("login", "")
            if author == self.me():  # what you opened yourself is no news to you
                continue
            kind = "pr" if "pull_request" in i else "issue"
            out.append({
                "key": f"{kind}:{repo}#{i['number']}", "kind": kind, "repo": repo,
                "headline": "New pull request" if kind == "pr" else "New issue",
                "title": f"#{i['number']} {i.get('title', '')}", "url": i.get("html_url", ""),
                "author": author, "number": i["number"], "own": False,
                "at": i.get("created_at", ""),
            })  # fmt: skip
        return out

    def _notifications(self) -> list[dict]:
        out = []
        for n in self.api("notifications?per_page=30"):
            if n.get("reason") not in REASONS:
                continue
            repo = (n.get("repository") or {}).get("full_name", "")
            subject = n.get("subject") or {}
            out.append({
                "key": f"notification:{n['id']}:{n.get('updated_at', '')}",
                "kind": "notification", "repo": repo, "headline": REASONS[n["reason"]],
                "title": subject.get("title", ""), "url": html_url(subject.get("url"), repo),
                "own": False, "at": n.get("updated_at", ""),
            })  # fmt: skip
        return out

    # ---------- polling ----------
    def due(self) -> bool:
        return self.enabled and time.time() - self.last_poll >= self.every

    def started(self) -> str:
        """When watching began (UTC): older things are not news (no flood on day one)."""
        row = self._one("SELECT value FROM github_state WHERE key='started'")
        if row:
            return row["value"]
        now = utc_now()
        self._exec("INSERT INTO github_state VALUES ('started', ?)", (now,))
        return now

    def poll(self, now: datetime | None = None) -> list[dict]:
        """One check; returns the new alerts. Errors are kept for the dashboard, never raised."""
        self.last_poll = time.time()
        held = in_quiet_hours(self.quiet, now or datetime.now())
        try:
            since = self.started()
            found = []
            for repo in self.repos():
                found += self._runs(repo) + self._issues(repo)
            found += self._notifications()
        except (GhError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
            self.last_error = str(e)[:300]
            log_event("github_poll_error", error=self.last_error)
            return []
        self.last_error, self.last_ok = "", now_str()
        new = [a for a in found if a["at"] >= since and self._add(a, "held" if held else "new")]
        log_event("github_poll", found=len(found), new=len(new), held=held)
        alerts = [self.get_by_key(a["key"]) for a in new]
        if not held:
            for alert in alerts:
                for listener in list(self.listeners):
                    try:
                        listener(alert)
                    except Exception as e:  # a failed push must not stop the watcher
                        log_event("github_listener_error", error=repr(e))
        return alerts

    # ---------- store ----------
    def _add(self, a: dict, status: str) -> bool:
        """Store an alert; False if its key was seen before (never alert twice)."""
        values = (
            new_id(), a["key"], a["kind"], a["repo"], a["headline"], a["title"][:300],
            a.get("url", ""), a.get("branch", ""), a.get("author", ""), a.get("run_id", 0),
            a.get("number", 0), int(a["own"]), status, a["at"], now_str(), now_str(),
        )  # fmt: skip
        return bool(
            self._exec(
                "INSERT OR IGNORE INTO github_alerts (id, key, kind, repo, headline, title, url,"
                " branch, author, run_id, number, own, status, happened_at, created_at,"
                " updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                values,
            )
        )

    def _decode(self, row: dict | None) -> dict | None:
        if row is None:
            return None
        row["own"] = bool(row["own"])
        row["actions"] = [
            {"name": name, "label": a.label} for name, a in ACTIONS.items() if a.allowed(row)
        ]
        return row

    def get(self, aid: str) -> dict | None:
        return self._decode(self._one("SELECT * FROM github_alerts WHERE id=?", (aid,)))

    def get_by_key(self, key: str) -> dict | None:
        return self._decode(self._one("SELECT * FROM github_alerts WHERE key=?", (key,)))

    def recent(self, limit: int = 30) -> list[dict]:
        rows = self._all(
            "SELECT * FROM github_alerts WHERE status != 'ignored' "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (limit,),
        )
        return [self._decode(r) for r in rows]

    def update(self, aid: str, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)  # keys come from code, never from users
        self._exec(
            f"UPDATE github_alerts SET {cols}, updated_at=? WHERE id=?",
            (*fields.values(), now_str(), aid),
        )

    def claim(self, aid: str, name: str) -> dict:
        """Check a pressed button against the alert (in code) and mark it busy at once."""
        alert = self.get(aid)
        if alert is None:
            raise KeyError("no such alert")
        action = ACTIONS.get(name)
        if action is None or not action.allowed(alert):
            raise PermissionError(f"'{name}' is not available for this alert")
        if action.busy:
            self.update(aid, status=action.busy, note="")
            alert["status"] = action.busy
        return alert

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "login": self.login,
            "repos": self.repo_names,
            "every_minutes": self.every / 60,
            "quiet_hours": self.quiet,
            "last_ok": self.last_ok,
            "error": self.last_error,
        }

    # ---------- morning briefing ----------
    def briefing_section(self) -> str:
        """What arrived during quiet hours (then shown as normal alerts on the dashboard)."""
        held = self._all(
            "SELECT * FROM github_alerts WHERE status='held' ORDER BY created_at, rowid"
        )
        self._exec("UPDATE github_alerts SET status='new' WHERE status='held'")
        if not held:
            return "Nothing new on GitHub overnight."
        lines = []
        for a in held:
            line = f"- {a['headline']}: {a['title']} ({a['repo']})"
            if can_fix({**a, "status": "new"}):
                line += " · Fix it from the Today page"
            lines.append(line)
        return "\n".join(lines)
