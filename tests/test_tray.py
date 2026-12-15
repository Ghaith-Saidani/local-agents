import subprocess
import sys

import pytest

pytest.importorskip("pystray")
from server.tray import hide_consoles


@pytest.mark.skipif(sys.platform != "win32", reason="console windows exist only on Windows")
def test_programs_started_from_the_tray_open_no_window(monkeypatch):
    seen = []
    monkeypatch.setattr(subprocess.Popen, "__init__", lambda self, *a, **kw: seen.append(kw))
    monkeypatch.setattr(subprocess.Popen, "_no_window", False, raising=False)
    hide_consoles()
    hide_consoles()  # twice: wrapped once
    subprocess.Popen(["nvidia-smi"])
    subprocess.Popen(["x"], creationflags=subprocess.DETACHED_PROCESS)  # its own flags stay
    assert seen == [
        {"creationflags": subprocess.CREATE_NO_WINDOW},
        {"creationflags": subprocess.DETACHED_PROCESS},
    ]
