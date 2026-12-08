"""Reaching Vision from your phone.

1. Tailscale (free) links your phone and this PC in a private, encrypted network. Then
   `tailscale serve` publishes the dashboard at https://<your-pc>.<tailnet>.ts.net, which
   only your own devices can open. The server itself still listens on 127.0.0.1 only.
2. ntfy sends push notifications to the ntfy app on your phone: reminders, briefings, and
   approval requests with Approve / Deny buttons, GitHub alerts with Fix it / Ignore. The
   buttons call this PC through Tailscale, so the ntfy server can deliver a request but can
   never approve one.
   The topic name is a long random secret (in .env); anyone who knows it could read the
   pushes, which is why approval pushes never include the action's details.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import threading
from pathlib import Path

import httpx
from dotenv import set_key

from .config import PROJECT_ROOT, load_config
from .logger import log_event

ENV_FILE = PROJECT_ROOT / ".env"  # PHONE_URL and NTFY_TOPIC (loaded by core/config.py)
TAILSCALE_PATHS = [r"C:\Program Files\Tailscale\tailscale.exe"]


# ---------- Tailscale ----------


def tailscale_exe() -> str | None:
    found = shutil.which("tailscale")
    return found or next((p for p in TAILSCALE_PATHS if Path(p).exists()), None)


def _tailscale(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    exe = tailscale_exe()
    if not exe:
        raise FileNotFoundError("Tailscale is not installed")
    return subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout)


def tailscale_status() -> dict:
    """installed / logged in / this PC's private https address."""
    if not tailscale_exe():
        return {"installed": False, "online": False, "url": ""}
    r = _tailscale("status", "--json")
    if r.returncode != 0:
        return {"installed": True, "online": False, "url": "", "error": r.stderr.strip()[:200]}
    data = json.loads(r.stdout)
    me = data.get("Self") or {}
    dns = (me.get("DNSName") or "").rstrip(".")
    return {
        "installed": True,
        "online": data.get("BackendState") == "Running",
        "url": f"https://{dns}" if dns else "",
    }


def serve_dashboard(port: int) -> str:
    """Publish the dashboard on the tailnet (https, your devices only); returns the URL."""
    r = _tailscale("serve", "--bg", str(port), timeout=60)
    if r.returncode != 0:
        raise RuntimeError(
            (r.stderr or r.stdout).strip()[:400]
            or "tailscale serve failed (is HTTPS enabled for your tailnet?)"
        )
    return tailscale_status()["url"]


# ---------- ntfy ----------


def ntfy_topic() -> str:
    return os.getenv("NTFY_TOPIC", "").strip()


def phone_url() -> str:
    """This PC's Tailscale address (in .env, not in git: it names your PC and network)."""
    return os.getenv("PHONE_URL", "").strip().rstrip("/")


def save_phone_url(url: str) -> None:
    set_key(str(ENV_FILE), "PHONE_URL", url)
    os.environ["PHONE_URL"] = url


def create_topic() -> str:
    """A long random topic name, saved in .env (it works like a password)."""
    topic = ntfy_topic()
    if not topic:
        topic = "vision-" + secrets.token_urlsafe(18)
        set_key(str(ENV_FILE), "NTFY_TOPIC", topic)
        os.environ["NTFY_TOPIC"] = topic
    return topic


class PhonePush:
    """Sends pushes in the background; a failed push is logged, never raised."""

    def __init__(self, background: bool = True):
        cfg = load_config()["phone"]
        self.background = background  # False: wait for the push (the CLI exits right after)
        self.server = cfg.get("ntfy_server", "https://ntfy.sh").rstrip("/")
        self.details = cfg.get("ntfy_details", True)
        self.url = phone_url()

    @property
    def enabled(self) -> bool:
        return bool(ntfy_topic())

    def _post(self, body: dict) -> None:
        try:
            r = httpx.post(self.server, json=body, timeout=15)
            if r.status_code >= 400:  # refused (rate limit, bad topic...): keep a trace
                log_event("phone_push_error", status=r.status_code, error=r.text[:200])
        except httpx.HTTPError as e:
            log_event("phone_push_error", error=str(e))

    def send(self, title: str, message: str, **extra) -> None:
        if not self.enabled:
            return
        body = {"topic": ntfy_topic(), "title": title[:120], "message": message[:1000] or title}
        body.update(extra)
        if self.background:
            threading.Thread(target=self._post, args=(body,), daemon=True).start()
        else:
            self._post(body)

    # ---------- what Vision pushes ----------
    def test(self) -> None:
        """A test push, sent now (the dashboard's "Send a test" button)."""
        self._post({
            "topic": ntfy_topic(), "title": "Vision test",
            "message": "If you can read this on your phone, push notifications work.",
            "tags": ["white_check_mark"],
        })  # fmt: skip

    def notification(self, note: dict) -> None:
        """Scheduler listener: reminders, briefings, scheduled tasks."""
        message = note["body"] if self.details else "Open Vision to read it."
        extra = {"click": f"{self.url}/"} if self.url else {}
        self.send(note["title"], message, tags=["bell"], **extra)

    def approval(self, req: dict) -> None:
        """Approval request with Approve / Deny buttons (they call the PC via Tailscale)."""
        if not self.url:  # without Tailscale the buttons could not reach the PC
            self.send("Vision needs your approval", f"{req['agent']} wants to run {req['tool']}.")
            return
        endpoint = f"{self.url}/api/approvals/{req['id']}"
        action = {"action": "http", "method": "POST", "url": endpoint, "clear": True,
                  "headers": {"Content-Type": "application/json"}}  # fmt: skip
        self.send(
            "Vision needs your approval",
            f"{req['agent']} wants to run {req['tool']} (tier {req['tier']}). "
            "Details are in the dashboard.",
            priority=4,
            tags=["shield"],
            click=f"{self.url}/",
            actions=[
                {**action, "label": "Approve", "body": '{"approved": true}'},
                {**action, "label": "Deny", "body": '{"approved": false}'},
            ],
        )

    def github(self, alert: dict) -> None:
        """A GitHub alert (core/watcher.py) with its buttons (Fix it, Ignore...): like the
        approval buttons, they call this PC through Tailscale."""
        message = "Open Vision to read it."
        if self.details:
            message = f"{alert['title']}\n{alert['repo']}"
        extra: dict = {}
        if self.url:
            extra["click"] = f"{self.url}/"
            extra["actions"] = [
                {"action": "http", "method": "POST", "label": a["label"], "clear": True,
                 "url": f"{self.url}/api/github/alerts/{alert['id']}/{a['name']}"}
                for a in alert["actions"][:3]  # ntfy shows at most 3 buttons
            ]  # fmt: skip
        if self.details and alert.get("url"):
            extra["click"] = alert["url"]
        failed = alert["kind"] == "ci_failed"
        self.send(
            f"GitHub · {alert['headline']}",
            message,
            priority=4 if failed else 3,
            tags=["x" if failed else "octopus"],
            **extra,
        )
