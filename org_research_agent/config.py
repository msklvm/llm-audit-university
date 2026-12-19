"""Загрузка конфигурации приложения и изменяемых справочников."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./data/research.sqlite3")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")


def load_yaml_catalog(filename: str, key: str) -> list[dict[str, Any]]:
    path = PROJECT_ROOT / "config" / filename
    with path.open(encoding="utf-8") as file:
        value = yaml.safe_load(file) or {}
    records = value.get(key, [])
    if not isinstance(records, list):
        raise ValueError(f"В {path} поле {key!r} должно быть списком")
    return records


def settings() -> Settings:
    return Settings()
