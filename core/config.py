"""Loads config.yaml once and resolves project paths."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")  # personal values (keys, cities, phone) live there


@lru_cache(maxsize=1)
def load_config() -> dict:
    with open(PROJECT_ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def weather_cities() -> list[str]:
    """Your cities for the briefing: WEATHER_CITIES in .env (personal, kept out of git),
    else the example in config.yaml."""
    from_env = [c.strip() for c in os.getenv("WEATHER_CITIES", "").split(",") if c.strip()]
    return from_env or list(load_config()["user"].get("weather_cities") or [])


def project_path(relative: str) -> Path:
    """Resolve a path from config relative to the project root, creating it if needed."""
    p = (PROJECT_ROOT / relative).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def workspace_dir() -> Path:
    return project_path(load_config()["safety"]["workspace_dir"])


def logs_dir() -> Path:
    return project_path(load_config()["paths"]["logs_dir"])
