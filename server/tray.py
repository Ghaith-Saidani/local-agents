"""Vision in the background: the API + dashboard server with an icon next to the clock.

    python vision.py tray          (pythonw.exe at login: no console window)

Menu: open the dashboard · briefing now · pause scheduled tasks · start at login · quit.
Notifications from scheduled jobs (briefing, reminders, your tasks) appear as Windows
notifications from the icon. A second start just opens the dashboard.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path

import httpx
import pystray
import uvicorn
from PIL import Image, ImageDraw

from core.config import PROJECT_ROOT, load_config, logs_dir
from core.logger import log_event
from core.scheduler import Scheduler

STARTUP_LINK = (
    Path.home() / "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup/Vision.lnk"
)


# ---------- start at login (a shortcut in the user's Startup folder; no admin needed) ----


def autostart_enabled() -> bool:
    return STARTUP_LINK.exists()


def set_autostart(enabled: bool) -> None:
    if not enabled:
        STARTUP_LINK.unlink(missing_ok=True)
        return
    pythonw = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK); "
        "$s.TargetPath = $env:TARGET; $s.Arguments = $env:ARGS; "
        "$s.WorkingDirectory = $env:WORKDIR; $s.Description = 'Vision assistant'; $s.Save()"
    )
    env = {
        **os.environ,
        "LINK": str(STARTUP_LINK),
        "TARGET": str(pythonw),
        "ARGS": f'"{PROJECT_ROOT / "vision.py"}" tray',
        "WORKDIR": str(PROJECT_ROOT),
    }
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        check=True,
        capture_output=True,
        timeout=30,
    )


# ---------- tray ----------


def icon_image(paused: bool = False, color: tuple | None = None) -> Image.Image:
    """A ring with a dot (the dashboard's ◉ logo); grey while paused; voice states color it
    (red: listening, amber: thinking, green: speaking)."""
    color = color or ((139, 147, 167) if paused else (124, 156, 255))
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), outline=color, width=7)
    d.ellipse((22, 22, 42, 42), fill=color)
    return img


def server_running(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


VOICE_COLORS = {
    "recording": (248, 113, 113),
    "thinking": (251, 191, 36),
    "speaking": (74, 222, 128),
}


def ask_vision(url: str, conversation: dict) -> Callable[[str], str]:
    """Send a spoken question to Vision's API (one voice conversation per day)."""

    def ask(question: str) -> str:
        today = time.strftime("%Y-%m-%d")
        if conversation.get("day") != today:
            conversation.clear()
            conversation["day"] = today
        answer = ""
        body = {"message": question, "conversation_id": conversation.get("id")}
        with httpx.stream("POST", f"{url}/api/chat", json=body, timeout=900) as r:
            for line in r.iter_lines():
                if not line.startswith("data: "):
                    continue
                ev = json.loads(line[6:])
                if ev["type"] == "conversation":
                    conversation["id"] = ev["id"]
                elif ev["type"] == "answer":
                    answer = ev["content"]
                elif ev["type"] == "error":
                    answer = ev["message"]
        return answer

    return ask


def start_voice(app, url: str, get_icon: Callable[[], pystray.Icon]):
    """Voice assistant (hotkey + wake word) sharing its models with the server."""
    if not load_config()["voice"].get("enabled", True):
        return None
    from core.voice import Speaker, Transcriber, VoiceAssistant

    transcriber, speaker = Transcriber(), Speaker()
    if not transcriber.path.exists():
        log_event("voice_off", reason="models missing (models/)")
        return None
    app.state.transcriber, app.state.speaker = transcriber, speaker

    def on_event(kind: str, data: dict) -> None:
        icon = get_icon()
        color = VOICE_COLORS.get(kind)
        icon.icon = icon_image(app.state.scheduler.paused, color)
        if kind == "answer":  # the full answer stays readable after it was spoken
            icon.notify(data["answer"][:250] or "(no answer)", data["question"][:60])

    voice = VoiceAssistant(ask_vision(url, {}), on_event, transcriber, speaker)
    app.state.voice = voice
    try:
        voice.start()
    except Exception as e:  # no microphone, hotkey refused...: the rest keeps working
        log_event("voice_start_error", error=repr(e))
        return None
    return voice


def run_tray() -> None:
    cfg = load_config()["server"]
    host, port = cfg["host"], cfg["port"]
    url = f"http://{host}:{port}"
    if server_running(host, port):  # already running: just show it
        webbrowser.open(url)
        return

    if sys.stdout is None:  # pythonw.exe has no console: keep server output in logs/
        out = open(logs_dir() / "tray.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stderr = out

    from server.app import app  # imported late: the console redirect must come first

    scheduler = Scheduler()
    app.state.scheduler = scheduler
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
    threading.Thread(target=server.run, name="vision-server", daemon=True).start()

    def open_dashboard(icon, item):
        webbrowser.open(url)

    def briefing_now(icon, item):
        def go():
            try:  # the server saves it and the scheduler notifies; we only trigger it
                httpx.post(f"{url}/api/briefing", timeout=900)
                icon.notify("Your briefing is ready in the Library.", "Vision")
            except httpx.HTTPError as e:
                icon.notify(f"Briefing failed: {e}", "Vision")

        threading.Thread(target=go, daemon=True).start()

    def toggle_pause(icon, item):
        scheduler.paused = not scheduler.paused
        icon.icon = icon_image(scheduler.paused)
        log_event("tray_pause", paused=scheduler.paused)

    def toggle_autostart(icon, item):
        try:
            set_autostart(not autostart_enabled())
        except (OSError, subprocess.SubprocessError) as e:
            icon.notify(f"Could not change start at login: {e}", "Vision")

    voice = start_voice(app, url, lambda: icon)

    def talk(icon, item):
        if voice:
            voice.trigger()

    def toggle_wake(icon, item):
        if voice:
            voice.wake_enabled = not voice.wake_enabled

    def quit_app(icon, item):
        if voice:
            voice.stop()
        server.should_exit = True
        icon.stop()

    hotkey = load_config()["voice"].get("hotkey", "").replace("<", "").replace(">", "").title()
    icon = pystray.Icon(
        "vision",
        icon_image(),
        "Vision",
        menu=pystray.Menu(
            pystray.MenuItem("Open dashboard", open_dashboard, default=True),
            pystray.MenuItem(f"Talk to Vision ({hotkey})", talk, enabled=voice is not None),
            pystray.MenuItem(
                'Wake word "Vision"',
                toggle_wake,
                checked=lambda item: bool(voice and voice.wake_enabled),
                enabled=voice is not None,
            ),
            pystray.MenuItem("Briefing now", briefing_now),
            pystray.MenuItem(
                "Pause scheduled tasks", toggle_pause, checked=lambda item: scheduler.paused
            ),
            pystray.MenuItem(
                "Start at login", toggle_autostart, checked=lambda item: autostart_enabled()
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Vision", quit_app),
        ),
    )
    # Windows limits notification text; the dashboard keeps the full text
    scheduler.listeners.append(lambda n: icon.notify(n["body"][:250], n["title"][:60]))
    log_event("tray_start", url=url)
    icon.run()
