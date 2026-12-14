"""JSON-lines logging of every model call and tool call (one file per day)."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from functools import cache

from .config import logs_dir

_logs_dir = cache(logs_dir)  # resolved and created once, not on every line
# one writer at a time: on Windows two threads appending at once cut each other's lines
# (39 broken lines in the logs before audit 2)
_lock = threading.Lock()


def log_event(kind: str, **data) -> None:
    now = datetime.now()
    record = {"time": now.isoformat(timespec="seconds"), "kind": kind, **data}
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    path = _logs_dir() / f"{now:%Y-%m-%d}.jsonl"
    with _lock, open(path, "a", encoding="utf-8") as f:
        f.write(line)
