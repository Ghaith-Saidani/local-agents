"""Loads config.yaml once and resolves project paths."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@lru_cache(maxsize=1)
def load_config() -> dict:
    with open(PROJECT_ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def project_path(relative: str) -> Path:
    """Resolve a path from config relative to the project root, creating it if needed."""
    p = (PROJECT_ROOT / relative).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def workspace_dir() -> Path:
    return project_path(load_config()["safety"]["workspace_dir"])


def logs_dir() -> Path:
    return project_path(load_config()["paths"]["logs_dir"])
