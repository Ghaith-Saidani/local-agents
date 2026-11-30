"""The Operator: looks after the PC.

- pc_health():  CPU, memory, disks, GPU, battery, uptime, busiest programs (read-only)
- weather():    today's forecast for your cities (Open-Meteo: free, no account; only the
                city name and its coordinates are sent)
- Organizer:    sorts the loose files of ONE folder you name into subfolders by type.
                It only plans; moving needs your approval, every move is recorded, and
                a plan can be undone. Files are never deleted or overwritten.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path

import httpx
import psutil

from .db import SQLiteStore, new_id, now_str

# ---------- PC health ----------


def _gb(n: float) -> float:
    return round(n / 1024**3, 1)


def gpu_status() -> dict | None:
    """NVIDIA GPU load, memory and temperature (None without nvidia-smi)."""
    fields = "name,temperature.gpu,utilization.gpu,memory.used,memory.total"
    try:
        r = subprocess.run(
            ["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    name, temp, util, used, total = (x.strip() for x in r.stdout.splitlines()[0].split(","))
    return {
        "name": name,
        "temperature_c": round(float(temp)),
        "load_percent": round(float(util)),
        "memory_used_gb": round(float(used) / 1024, 1),
        "memory_total_gb": round(float(total) / 1024, 1),
    }


def pc_health() -> dict:
    """A snapshot of the PC, with warnings for anything that needs attention."""
    mem = psutil.virtual_memory()
    disks = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or not part.fstype:
            continue
        try:
            u = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        disks.append(
            {"drive": part.mountpoint, "free_gb": _gb(u.free), "total_gb": _gb(u.total),
             "used_percent": round(u.percent)}
        )  # fmt: skip
    procs = []
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            procs.append((p.info["memory_info"].rss, p.info["name"]))
        except (psutil.Error, AttributeError, TypeError):
            continue
    top = [{"name": n, "memory_gb": _gb(rss)} for rss, n in sorted(procs, reverse=True)[:5]]
    battery = psutil.sensors_battery()
    report = {
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "memory": {"used_gb": _gb(mem.used), "total_gb": _gb(mem.total), "percent": mem.percent},
        "disks": disks,
        "gpu": gpu_status(),
        "battery": (
            {"percent": round(battery.percent), "plugged_in": battery.power_plugged}
            if battery
            else None
        ),
        "uptime_hours": round((time.time() - psutil.boot_time()) / 3600, 1),
        "top_memory": top,
    }
    report["warnings"] = health_warnings(report)
    return report


def health_warnings(h: dict) -> list[str]:
    warn = []
    for d in h["disks"]:
        if d["used_percent"] >= 90 or d["free_gb"] < 15:
            warn.append(f"Disk {d['drive']} is almost full: {d['free_gb']} GB free")
    if h["memory"]["percent"] >= 90:
        warn.append(f"Memory is {h['memory']['percent']:.0f}% used")
    if h["gpu"] and h["gpu"]["temperature_c"] >= 85:
        warn.append(f"GPU is hot: {h['gpu']['temperature_c']} °C")
    if h["battery"] and not h["battery"]["plugged_in"] and h["battery"]["percent"] < 20:
        warn.append(f"Battery low: {h['battery']['percent']}%")
    if h["uptime_hours"] > 24 * 7:
        warn.append(f"No restart for {h['uptime_hours'] / 24:.0f} days")
    return warn


def health_text(h: dict) -> str:
    lines = [
        f"- CPU {h['cpu_percent']:.0f}% · memory {h['memory']['used_gb']}/"
        f"{h['memory']['total_gb']} GB ({h['memory']['percent']:.0f}%)",
        "- Disks: "
        + ", ".join(f"{d['drive']} {d['free_gb']} GB free of {d['total_gb']}" for d in h["disks"]),
    ]
    if h["gpu"]:
        g = h["gpu"]
        lines.append(
            f"- GPU {g['name']}: {g['load_percent']}% load, {g['temperature_c']} °C, "
            f"{g['memory_used_gb']}/{g['memory_total_gb']} GB"
        )
    if h["battery"]:
        b = h["battery"]
        lines.append(
            f"- Battery {b['percent']}% ({'plugged in' if b['plugged_in'] else 'on battery'})"
        )
    lines.append(f"- Up for {h['uptime_hours']:g} h")
    lines += [f"- ⚠ {w}" for w in h["warnings"]]
    return "\n".join(lines)


# ---------- weather (Open-Meteo) ----------

WEATHER_CODES = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog",
    48: "fog", 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain",
    63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow",
    73: "snow", 75: "heavy snow", 77: "snow grains", 80: "showers", 81: "showers",
    82: "violent showers", 85: "snow showers", 86: "snow showers", 95: "thunderstorm",
    96: "thunderstorm with hail", 99: "thunderstorm with hail",
}  # fmt: skip
_places: dict[str, dict] = {}  # city -> coordinates (looked up once)


def weather(cities: list[str], timeout: float = 15) -> list[dict]:
    """Today's forecast per city; a city that fails is reported, not fatal."""
    out = []
    with httpx.Client(timeout=timeout) as http:
        for city in cities:
            try:
                if city not in _places:
                    hits = (
                        http.get(
                            "https://geocoding-api.open-meteo.com/v1/search",
                            params={"name": city, "count": 1, "language": "fr"},
                        )
                        .json()
                        .get("results")
                        or []
                    )
                    if not hits:
                        raise ValueError("city not found")
                    _places[city] = hits[0]
                place = _places[city]
                daily = http.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": place["latitude"],
                        "longitude": place["longitude"],
                        "daily": "temperature_2m_max,temperature_2m_min,"
                        "precipitation_probability_max,weather_code",
                        "timezone": "auto",
                        "forecast_days": 1,
                    },
                ).json()["daily"]
                out.append(
                    {
                        "city": place["name"],
                        "min_c": round(daily["temperature_2m_min"][0]),
                        "max_c": round(daily["temperature_2m_max"][0]),
                        "rain_percent": daily["precipitation_probability_max"][0],
                        "sky": WEATHER_CODES.get(daily["weather_code"][0], "mixed"),
                    }
                )
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
                out.append({"city": city, "error": str(e)[:120]})
    return out


def weather_text(items: list[dict]) -> str:
    lines = []
    for w in items:
        if "error" in w:
            lines.append(f"- {w['city']}: unavailable ({w['error']})")
        else:
            lines.append(
                f"- {w['city']}: {w['sky']}, {w['min_c']} to {w['max_c']} °C, "
                f"{w['rain_percent']}% chance of rain"
            )
    return "\n".join(lines)


# ---------- file organizer ----------

CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic", ".ico", ".tif",
               ".tiff", ".raw"},
    "Documents": {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".xls", ".xlsx",
                  ".csv", ".ods", ".ppt", ".pptx", ".odp", ".epub"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"},
    "Installers": {".exe", ".msi", ".msix", ".appx", ".apk"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".opus"},
    "Code": {".py", ".js", ".ts", ".java", ".c", ".cpp", ".cs", ".html", ".css", ".json",
             ".xml", ".yml", ".yaml", ".sql", ".ipynb", ".sh", ".ps1"},
}  # fmt: skip
PARTIAL = {".crdownload", ".part", ".tmp", ".download", ".partial"}
MIN_AGE_SECONDS = 300  # skip files changed in the last 5 minutes (downloads in progress)

SCHEMA = """
CREATE TABLE IF NOT EXISTS organize_plans (
    id TEXT PRIMARY KEY, folder TEXT NOT NULL, moves TEXT NOT NULL, status TEXT NOT NULL,
    created_at TEXT NOT NULL, done_at TEXT);
"""
# status: planned | done | undone | cancelled


class OrganizeError(ValueError):
    pass


def category_of(path: Path) -> str:
    ext = path.suffix.lower()
    return next((name for name, exts in CATEGORIES.items() if ext in exts), "Other")


def check_folder(folder: str) -> Path:
    """Only a real folder inside your user folder; never system folders, app data or a
    code project (moving files there would break things)."""
    path = Path(folder).expanduser().resolve()
    home = Path.home().resolve()
    if not path.is_dir():
        raise OrganizeError(f"{folder} is not a folder")
    if path == home or home not in path.parents:
        raise OrganizeError("only folders inside your user folder (not the folder itself)")
    rel = [p.lower() for p in path.relative_to(home).parts]
    if rel[0] in {"appdata", ".ssh", ".config"} or any(p.startswith(".") for p in rel):
        raise OrganizeError("hidden and application folders are off limits")
    for parent in (path, *path.parents):
        if parent == home:
            break
        if (parent / ".git").exists():
            raise OrganizeError(
                "this folder is inside a code project; organizing it could break it"
            )
    return path


def _free_name(target: Path) -> Path:
    """'report.pdf' -> 'report (2).pdf' if the name is taken: never overwrite."""
    n = 2
    candidate = target
    while candidate.exists():
        candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
        n += 1
    return candidate


class Organizer(SQLiteStore):
    SCHEMA = SCHEMA

    def plan(self, folder: str) -> dict:
        """List the moves without doing anything."""
        root = check_folder(folder)
        now = time.time()
        moves = []
        for f in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not f.is_file() or f.name.startswith(".") or f.suffix.lower() in PARTIAL:
                continue
            if f.name.lower() in {"desktop.ini", "thumbs.db"}:
                continue
            try:
                if now - f.stat().st_mtime < MIN_AGE_SECONDS:
                    continue
            except OSError:
                continue
            moves.append({"file": f.name, "to": category_of(f)})
        pid = new_id()
        self._write(
            (
                "INSERT INTO organize_plans VALUES (?,?,?,?,?,NULL)",
                (pid, str(root), json.dumps(moves), "planned", now_str()),
            )
        )
        return self.get(pid)

    def get(self, pid: str) -> dict | None:
        rows = self._all("SELECT * FROM organize_plans WHERE id=?", (pid,))
        if not rows:
            return None
        plan = rows[0]
        plan["moves"] = json.loads(plan["moves"])
        plan["summary"] = summarize(plan["moves"])
        return plan

    def set_status(self, pid: str, status: str) -> None:
        self._write(("UPDATE organize_plans SET status=? WHERE id=?", (status, pid)))

    def apply(self, pid: str) -> dict:
        """Do the moves of an approved plan. Files that changed since are skipped."""
        plan = self.get(pid)
        if not plan or plan["status"] != "planned":
            raise OrganizeError("no plan waiting with that id")
        root = Path(plan["folder"])
        done, skipped = [], []
        for m in plan["moves"]:
            src = root / m["file"]
            if not src.is_file():
                skipped.append(m["file"])
                continue
            dest = _free_name(root / m["to"] / src.name)
            dest.parent.mkdir(exist_ok=True)
            shutil.move(src, dest)
            done.append({"file": m["file"], "to": m["to"], "saved_as": dest.name})
        self._write(
            (
                "UPDATE organize_plans SET moves=?, status='done', done_at=? WHERE id=?",
                (json.dumps(done), now_str(), pid),
            )
        )
        return {"moved": len(done), "skipped": skipped, "plan_id": pid}

    def undo(self, pid: str) -> dict:
        """Put every moved file back where it was (without overwriting anything)."""
        plan = self.get(pid)
        if not plan or plan["status"] != "done":
            raise OrganizeError("nothing to undo for that id")
        root = Path(plan["folder"])
        restored = 0
        for m in plan["moves"]:
            src = root / m["to"] / m["saved_as"]
            if src.is_file():
                shutil.move(src, _free_name(root / m["file"]))
                restored += 1
        for name in {m["to"] for m in plan["moves"]}:
            sub = root / name
            if sub.is_dir() and not any(sub.iterdir()):
                sub.rmdir()  # only folders the plan created and that are empty again
        self.set_status(pid, "undone")
        return {"restored": restored, "plan_id": pid}


def summarize(moves: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for m in moves:
        counts[m["to"]] = counts.get(m["to"], 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def today() -> str:
    return datetime.now().strftime("%A %d %B %Y")
