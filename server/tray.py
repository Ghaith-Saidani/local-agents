"""Vision in the background: the API + dashboard server with an icon next to the clock.

    python vision.py tray          (pythonw.exe at login: no console window)

Menu: open the dashboard · talk · ask about my screen · briefing now · pause scheduled
tasks · start at login · quit.
Notifications from scheduled jobs (briefing, reminders, your tasks) appear as Windows
notifications from the icon. A second start just opens the dashboard (`--quiet`: does
nothing, for the watchdog task that tries every 5 minutes).

Start at login is the watchdog task "Vision" (core/reliability.py): at logon, then every
5 minutes it starts the tray if it is not running. If the server thread dies, the tray
exits with code 1, so the watchdog starts a fresh one.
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
from contextlib import closing, suppress
from pathlib import Path

import httpx
import pystray
import uvicorn
from PIL import Image, ImageDraw, ImageFilter

from core import reliability
from core.config import load_config, logs_dir
from core.logger import log_event
from core.scheduler import Scheduler

# the Startup-folder shortcut used before Phase 8 (the watchdog task replaces it)
STARTUP_LINK = (
    Path.home() / "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup/Vision.lnk"
)


# ---------- start at login (the watchdog task; no admin needed) ----------


def autostart_enabled() -> bool:
    return reliability.task_installed()


def set_autostart(enabled: bool) -> None:
    STARTUP_LINK.unlink(missing_ok=True)  # the task starts Vision now: never both
    if enabled:
        reliability.install_task()
    else:
        reliability.remove_task()


def watch_server(thread: threading.Thread, quitting: threading.Event, icon) -> None:
    """When the server thread ends without "Quit", exit with code 1: the watchdog task
    then starts a fresh Vision (an icon with nothing behind it helps nobody)."""
    thread.join()
    if quitting.is_set():
        return
    log_event("server_died")
    try:
        with closing(reliability.ReliabilityStore()) as store:
            store.record("server_died")
    except Exception:
        pass
    try:
        icon.stop()
    finally:
        os._exit(1)


# ---------- tray ----------


ACCENT = ((255, 46, 77), (255, 122, 61))  # the dashboard's red → orange


def draw_iris(size: int, colors: tuple = ACCENT, background: bool = False) -> Image.Image:
    """Vision's mark (the dashboard logo): a segmented ring and a pupil in a diagonal
    gradient. With `background`, a dark glowing square for the phone app icon."""
    s = size * 4  # drawn large, then scaled down: smooth edges
    c, scale = s / 2, (0.30 if background else 0.40) * s  # ring radius; the phone crops icons
    width = scale * (0.24 if background else 0.30)
    ramp = Image.linear_gradient("L").rotate(45, expand=True).resize((s, s))

    def solid(color: tuple) -> Image.Image:
        return Image.new("RGBA", (s, s), color)

    paint = Image.composite(solid(colors[1]), solid(colors[0]), ramp)

    mask = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(mask)
    box = (c - scale, c - scale, c + scale, c + scale)
    for start, end in ((-150, 117), (144, 184)):  # a long arc and a short one, as in the logo
        d.arc(box, start, end, fill=255, width=int(width))
    pupil = scale * 0.40
    d.ellipse((c - pupil, c - pupil, c + pupil, c + pupil), fill=255)

    img = solid((5, 6, 8, 255) if background else (0, 0, 0, 0))
    if background:
        haze = Image.new("L", (s, s), 0)
        ImageDraw.Draw(haze).ellipse((s * 0.15, s * 0.1, s * 0.85, s * 0.8), fill=70)
        img.paste(solid(colors[0]), (0, 0), haze.filter(ImageFilter.GaussianBlur(s / 8)))
        glow = solid((0, 0, 0, 0))
        glow.paste(paint, (0, 0), mask)
        img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(s / 40)))
    img.paste(paint, (0, 0), mask)
    shine, at = pupil * 0.32, c - pupil * 0.35
    shine_box = (at - shine, at - shine, at + shine, at + shine)
    ImageDraw.Draw(img).ellipse(shine_box, fill=(255, 255, 255, 215))
    return img.resize((size, size), Image.LANCZOS)


def icon_image(paused: bool = False, color: tuple | None = None) -> Image.Image:
    """The tray icon: the iris in red → orange; grey while paused; voice states color it
    (cyan: listening, amber: thinking, green: speaking)."""
    if color or paused:
        color = color or (133, 140, 156)
        return draw_iris(64, (color, color))
    return draw_iris(64)


def server_running(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


VOICE_COLORS = {
    "recording": (56, 189, 248),
    "thinking": (251, 191, 36),
    "speaking": (74, 222, 128),
}


def stream_answer(url: str, body: dict, conversation: dict | None = None) -> str:
    """POST to one of Vision's streaming endpoints and return the final answer."""
    answer = ""
    with httpx.stream("POST", url, json=body, timeout=900) as r:
        for line in r.iter_lines():
            if not line.startswith("data: "):
                continue
            ev = json.loads(line[6:])
            if ev["type"] == "conversation" and conversation is not None:
                conversation["id"] = ev["id"]
            elif ev["type"] == "answer":
                answer = ev["content"]
                if conversation is not None:  # a quiz waits for a reply
                    conversation["listen"] = bool(ev.get("listen"))
            elif ev["type"] == "error":
                answer = ev["message"]
    return answer


def ask_vision(url: str, conversation: dict) -> Callable[[str], str]:
    """Send a spoken question to Vision's API (one voice conversation per day)."""

    def ask(question: str) -> str:
        today = time.strftime("%Y-%m-%d")
        if conversation.get("day") != today:
            conversation.clear()
            conversation["day"] = today
        body = {"message": question, "conversation_id": conversation.get("id")}
        return stream_answer(f"{url}/api/chat", body, conversation)

    return ask


def ask_screen(url: str):
    """A question about screen text (core/screen.py), answered in the Screen conversation."""

    def ask(question: str, seen) -> str:
        return stream_answer(f"{url}/api/screen", {"question": question, **seen.as_payload()})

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

    def warm() -> None:
        with suppress(httpx.HTTPError):
            httpx.post(f"{url}/api/warm", timeout=5)

    def on_event(kind: str, data: dict) -> None:
        if kind == "recording":  # the model loads while you speak
            threading.Thread(target=warm, daemon=True).start()
        icon = get_icon()
        color = VOICE_COLORS.get(kind)
        icon.icon = icon_image(app.state.scheduler.paused, color)
        if kind == "answer":  # the full answer stays readable after it was spoken
            icon.notify(data["answer"][:250] or "(no answer)", data["question"][:60])

    conversation: dict = {}
    voice = VoiceAssistant(
        ask_vision(url, conversation),
        on_event,
        transcriber,
        speaker,
        keep_listening=lambda: bool(conversation.get("listen")),
        ask_screen=ask_screen(url),
    )
    app.state.voice = voice
    try:
        voice.start()
    except Exception as e:  # no microphone, hotkey refused...: the rest keeps working
        log_event("voice_start_error", error=repr(e))
        return None
    return voice


def hide_consoles() -> None:
    """pythonw.exe has no console, so every program it starts (nvidia-smi for the night's GPU
    check, git, docker, ruff...) flashed a terminal window. Start them all with no window,
    unless a call sets its own flags."""
    if sys.platform != "win32" or getattr(subprocess.Popen, "_no_window", False):
        return
    start = subprocess.Popen.__init__

    def no_window(self, *args, **kwargs):
        if len(args) < 14 and not kwargs.get("creationflags"):  # args[13]: creationflags
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        start(self, *args, **kwargs)

    subprocess.Popen.__init__ = no_window
    subprocess.Popen._no_window = True


def run_tray(quiet: bool = False) -> None:
    """`quiet`: started by the watchdog task, so no browser tab when Vision already runs."""
    cfg = load_config()["server"]
    host, port = cfg["host"], cfg["port"]
    url = f"http://{host}:{port}"
    if server_running(host, port):  # already running: just show it
        if not quiet:
            webbrowser.open(url)
        return

    if sys.stdout is None:  # pythonw.exe has no console: keep server output in logs/
        sys.stdout = sys.stderr = reliability.RotatingLog(logs_dir() / "tray.log")
        hide_consoles()

    from server.app import app  # imported late: the console redirect must come first

    scheduler = Scheduler()
    app.state.scheduler = scheduler
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
    server_thread = threading.Thread(target=server.run, name="vision-server", daemon=True)
    server_thread.start()
    quitting = threading.Event()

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
        except Exception as e:  # PowerShell missing, refused, timed out...
            icon.notify(f"Could not change start at login: {e}", "Vision")

    voice = start_voice(app, url, lambda: icon)

    def talk(icon, item):
        if voice:
            voice.trigger()

    def look_at_screen(icon, item):
        # the whole screen: opening this menu made the taskbar the active window
        if voice:
            voice.look(whole=True)

    def toggle_wake(icon, item):
        if voice:
            voice.wake_enabled = not voice.wake_enabled

    def quit_app(icon, item):
        quitting.set()
        if voice:
            voice.stop()
        server.should_exit = True
        icon.stop()

    def key_name(combo: str) -> str:
        return combo.replace("<", "").replace(">", "").title()

    hotkey = key_name(load_config()["voice"].get("hotkey", ""))
    screen_key = key_name((load_config().get("screen") or {}).get("hotkey_screen", ""))
    icon = pystray.Icon(
        "vision",
        icon_image(),
        "Vision",
        menu=pystray.Menu(
            pystray.MenuItem("Open dashboard", open_dashboard, default=True),
            pystray.MenuItem(f"Talk to Vision ({hotkey})", talk, enabled=voice is not None),
            pystray.MenuItem(
                f"Ask about my screen ({screen_key})", look_at_screen, enabled=voice is not None
            ),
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
    log_event("tray_start", url=url, quiet=quiet)
    threading.Thread(target=watch_server, args=(server_thread, quitting, icon), daemon=True).start()
    icon.run()
