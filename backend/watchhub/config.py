"""Application configuration and SQLite-backed runtime settings."""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from watchhub.db.database import Database

FORBIDDEN_SETTING_KEYS = frozenset(
    {
        "tmdb_api_key",
        "torbox_api_key",
        "jellyfin_api_key",
        "webdav_pass",
        "api_key",
        "password",
        "token",
        "secret",
    }
)

DEFAULT_RUNTIME_SETTINGS: dict[str, dict[str, Any]] = {
    "letterboxd": {
        "users": ["xeldevv", "alinaygo"],
        "sync_interval_minutes": 60,
        "two_way_cleanup": True,
        "digital_release_gate": True,
        "provider_region": "US",
    },
    "scorer": {
        "profile": "balanced_4k_hdr",
        "max_gb_per_hour": 25.0,
        "only_cached": True,
        "prefer_original_language": True,
    },
    "fastplay": {
        "auto_cache_enabled": True,
        "auto_cache_interval_seconds": 30,
        "head_seconds": 30,
        "safety_margin": 1.25,
        "min_head_mb": 50,
        "max_head_mb": 250,
        "tail_mb": 5,
        "lru_quota_gb": 80.0,
    },
    "automation": {
        "enabled": True,
        "download_current_episode": True,
        "download_next_episode": True,
        "schedule_airing_shows": True,
        "airing_delay_hours": 8,
    },
    "janitor": {
        "enabled": True,
        "unwatched_retention_days": 30,
        "completed_retention_days": 7,
    },
    "datesync": {
        "enabled": True,
        "debounce_seconds": 5.0,
    },
}


class AppSettings(BaseSettings):
    """Environment-backed configuration. Secrets stay strictly in .env and memory."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    tmdb_api_key: str = Field(default="")
    torbox_api_key: str = Field(default="")
    jellyfin_api_key: str = Field(default="")

    jellyfin_url: str = Field(default="http://127.0.0.1:8096")
    core_port: int = Field(default=3000)
    fast_play_port: int = Field(default=8899)
    fast_play_internal_url: str = Field(default="http://127.0.0.1:8899")
    fast_play_public_host: str = Field(default="192.168.2.30:8899")

    movies_dir: Path = Field(default=Path("/media/movies"))
    shows_dir: Path = Field(default=Path("/media/shows"))
    cache_dir: Path = Field(default=Path("/cache"))
    data_dir: Path = Field(default=Path("/data"))
    jellyfin_data_dir: Path = Field(default=Path("/jellyfin_data"))
    log_level: str = Field(default="INFO")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "watchhub.db"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def redacted_secret_status(self) -> dict[str, bool]:
        """Return booleans indicating configured secrets without exposing values."""
        return {
            "tmdb_configured": bool(self.tmdb_api_key.strip()),
            "torbox_configured": bool(self.torbox_api_key.strip()),
            "jellyfin_configured": bool(self.jellyfin_api_key.strip()),
        }


def _assert_no_forbidden_keys(payload: Any, path: str = "") -> None:
    """Recursively reject secret-bearing keys from runtime settings."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            norm = str(key).strip().lower()
            full_path = f"{path}.{key}" if path else str(key)
            if norm in FORBIDDEN_SETTING_KEYS:
                raise ValueError(
                    f"Forbidden secret key '{full_path}' cannot be stored in runtime settings"
                )
            _assert_no_forbidden_keys(value, full_path)
    elif isinstance(payload, list):
        for idx, item in enumerate(payload):
            _assert_no_forbidden_keys(item, f"{path}[{idx}]")


def _deep_merge(base: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Return a deep copy of base merged with updates."""
    merged = copy.deepcopy(base)
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class SettingsRepository:
    """Live-reloadable runtime settings persisted in the SQLite settings table."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def get_all(self) -> dict[str, dict[str, Any]]:
        """Load all setting sections merged with defaults."""
        result = copy.deepcopy(DEFAULT_RUNTIME_SETTINGS)
        rows = await self.db.fetchall("SELECT key, value_json FROM settings")
        for row in rows:
            section = row["key"]
            if section not in result:
                continue
            try:
                stored = json.loads(row["value_json"])
            except json.JSONDecodeError:
                continue
            if isinstance(stored, dict):
                result[section] = _deep_merge(result[section], stored)
        return result

    async def get_section(self, section: str) -> dict[str, Any]:
        """Load a single validated setting section."""
        if section not in DEFAULT_RUNTIME_SETTINGS:
            raise KeyError(f"Unknown settings section: {section}")
        row = await self.db.fetchone(
            "SELECT value_json FROM settings WHERE key = ?",
            (section,),
        )
        base = copy.deepcopy(DEFAULT_RUNTIME_SETTINGS[section])
        if row is None:
            return base
        try:
            stored = json.loads(row["value_json"])
        except json.JSONDecodeError:
            return base
        if not isinstance(stored, dict):
            return base
        return _deep_merge(base, stored)

    async def patch_section(self, section: str, updates: dict[str, Any]) -> dict[str, Any]:
        """Validate, merge, and persist updates to a settings section."""
        if section not in DEFAULT_RUNTIME_SETTINGS:
            raise KeyError(f"Unknown settings section: {section}")
        if not isinstance(updates, dict):
            raise ValueError("Settings update payload must be an object")
        _assert_no_forbidden_keys(updates)

        current = await self.get_section(section)
        merged = _deep_merge(current, updates)
        now = time.time()
        await self.db.execute(
            """
            INSERT INTO settings (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (section, json.dumps(merged, sort_keys=True), now),
        )
        return merged
