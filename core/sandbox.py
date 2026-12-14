"""Runs project commands (tests, scripts) away from your PC.

Docker first: each run uses a throwaway container that sees ONLY the task's project copy
(mounted at /work), has no network, and is capped in memory, CPU and time. The image is
built once per project from its requirements.txt and rebuilt when that file changes.

If Docker is not running, the caller decides: commands can run directly in the project
copy on this PC, but only after the user approves each one.
"""

from __future__ import annotations

import hashlib
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .config import load_config
from .logger import log_event

OUTPUT_LIMIT = 6_000  # characters kept from the end of a command's output


@dataclass
class RunResult:
    command: str
    exit_code: int
    output: str
    seconds: float
    where: str  # "docker" or "host"

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


def tail(text: str, limit: int = OUTPUT_LIMIT) -> str:
    return text if len(text) <= limit else "...[earlier output cut]\n" + text[-limit:]


def _run(cmd: list[str], timeout: float, cwd: Path | None = None, stdin: str | None = None):
    return subprocess.run(
        cmd,
        cwd=cwd,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


class Sandbox:
    def __init__(self):
        cfg = load_config()["coder"]["sandbox"]
        self.base_image = cfg.get("base_image", "python:3.12-slim")
        self.memory = cfg.get("memory", "2g")
        self.cpus = str(cfg.get("cpus", 2))
        self.timeout = cfg.get("timeout_seconds", 300)
        self._docker_checked = 0.0
        self._docker_ok = False

    # ---------- docker ----------
    def docker_ok(self) -> bool:
        """Is the Docker engine running? (cached for 30 s)"""
        if time.time() - self._docker_checked > 30:
            try:
                r = _run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=45)
                self._docker_ok = r.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                self._docker_ok = False
            self._docker_checked = time.time()
        return self._docker_ok

    def image_for(self, project_dir: Path, name: str, base_image: str = "") -> str:
        """Image with the project's dependencies; rebuilt only when its dependency file or
        this recipe change (both are part of the image tag). Python projects install
        requirements.txt; Node ones (a `node:` image) package.json, outside /work."""
        base = base_image or self.base_image
        node = base.startswith("node:")
        dep_file = "package.json" if node else "requirements.txt"
        req = project_dir / dep_file
        reqs = req.read_text(encoding="utf-8") if req.is_file() else ("{}" if node else "")
        install = (
            "WORKDIR /deps\nCOPY package.json /deps/package.json\nRUN npm install --silent\n"
            "ENV NODE_PATH=/deps/node_modules PATH=/deps/node_modules/.bin:$PATH\n"
            if node
            else "COPY requirements.txt /tmp/requirements.txt\n"
            "RUN pip install -q -r /tmp/requirements.txt\n"
        )
        dockerfile = (
            f"FROM {base}\n"
            "ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1\n"
            # git: many projects' tests use it (this one's do)
            "RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends git"
            " > /dev/null && rm -rf /var/lib/apt/lists/*\n"
            f"{install}"
            "WORKDIR /work\n"
        )
        digest = hashlib.sha256(f"{dockerfile}\n{reqs}".encode()).hexdigest()[:12]
        tag = f"vision-sandbox-{name.lower()}:{digest}"
        if _run(["docker", "image", "inspect", tag], timeout=120).returncode == 0:
            return tag
        log_event("sandbox_build", image=tag)
        with tempfile.TemporaryDirectory() as ctx:
            Path(ctx, dep_file).write_text(reqs, encoding="utf-8")
            r = _run(["docker", "build", "-q", "-t", tag, "-f", "-", ctx], 900, stdin=dockerfile)
        if r.returncode != 0:
            raise RuntimeError(f"Docker image build failed: {tail(r.stderr, 1500)}")
        return tag

    def run_docker(
        self,
        project_dir: Path,
        name: str,
        command: str,
        image_dir: Path | None = None,
        base_image: str = "",
    ) -> RunResult:
        """`image_dir`: whose requirements.txt builds the image (default: `project_dir`);
        a pull request's code is tested with the project's own dependencies, so a stranger
        can't make the image build install packages."""
        image = self.image_for(image_dir or project_dir, name, base_image)
        cmd = [
            "docker", "run", "--rm",
            "--network", "none",
            "--memory", self.memory, "--cpus", self.cpus, "--pids-limit", "256",
            "--security-opt", "no-new-privileges",
            "-v", f"{project_dir}:/work",
            "-w", "/work",
            image, "sh", "-c", command,
        ]  # fmt: skip
        return self._execute(cmd, command, "docker")

    def self_test(self) -> RunResult:
        """Start a bare container without network (for the health check)."""
        cmd = ["docker", "run", "--rm", "--network", "none", self.base_image]
        return self._execute([*cmd, "python", "-c", "print('ok')"], "self test", "docker")

    # ---------- host (only after approval) ----------
    def run_host(self, project_dir: Path, command: str, venv: Path | None = None) -> RunResult:
        """Run in the project copy on this PC. The caller MUST have the user's approval."""
        shell = ["powershell", "-NoProfile", "-NonInteractive", "-Command"]
        prefix = ""
        if venv and (venv / "Scripts" / "python.exe").is_file():
            prefix = f"$env:PATH = '{venv / 'Scripts'};' + $env:PATH; "
        return self._execute([*shell, prefix + command], command, "host", cwd=project_dir)

    def _execute(self, cmd: list[str], command: str, where: str, cwd: Path | None = None):
        start = time.perf_counter()
        try:
            r = _run(cmd, self.timeout, cwd=cwd)
            code, out = r.returncode, (r.stdout or "") + (r.stderr or "")
        except subprocess.TimeoutExpired as e:
            partial = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else e.stdout
            code, out = 124, f"{partial or ''}\n[stopped: took longer than {self.timeout} s]"
        seconds = round(time.perf_counter() - start, 1)
        res = RunResult(command, code, tail(out.strip()), seconds, where)
        log_event("sandbox_run", where=where, command=command, exit=code, seconds=res.seconds)
        return res
