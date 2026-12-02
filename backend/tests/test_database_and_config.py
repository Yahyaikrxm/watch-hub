"""Tests for SQLite WAL schema, migrations, SettingsRepository, and StructuredLogStore."""

from __future__ import annotations

import json
import time

import pytest

from watchhub.config import FORBIDDEN_SETTING_KEYS, AppSettings, SettingsRepository
from watchhub.core.services.log_store import StructuredLogStore, scrub_secrets
from watchhub.db.database import Database
from watchhub.db.migrations import CURRENT_SCHEMA_VERSION, run_migrations

EXPECTED_TABLES = {
    "schema_version",
    "media_items",
    "media_units",
    "fastplay_caches",
    "downloads",
    "exclusions",
    "letterboxd_film_cache",
    "airing_queue",
    "activity_events",
    "settings",
}


async def test_wal_mode_foreign_keys_and_tables(db: Database) -> None:
    mode_row = await db.fetchone("PRAGMA journal_mode;")
    assert mode_row is not None
    assert str(mode_row[0]).lower() == "wal"

    fk_row = await db.fetchone("PRAGMA foreign_keys;")
    assert fk_row is not None
    assert int(fk_row[0]) == 1

    rows = await db.fetchall(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    )
    table_names = {row["name"] for row in rows}
    assert EXPECTED_TABLES.issubset(table_names)

    # Idempotent re-run keeps version stable
    ver = await run_migrations(db)
    assert ver == CURRENT_SCHEMA_VERSION


async def test_transaction_rollback_and_fk_enforcement(db: Database) -> None:
    with pytest.raises(Exception):
        await db.execute(
            """
            INSERT INTO media_units (media_item_id, stream_key, updated_at)
            VALUES (99999, 'movie_99999', ?)
            """,
            (time.time(),),
        )

    now = time.time()
    with pytest.raises(RuntimeError, match="abort"):
        async with db.transaction():
            await db.execute(
                """
                INSERT INTO media_items (media_type, tmdb_id, title, added_at, updated_at)
                VALUES ('movie', 27205, 'Inception', ?, ?)
                """,
                (now, now),
            )
            raise RuntimeError("abort")

    row = await db.fetchone("SELECT * FROM media_items WHERE tmdb_id = 27205")
    assert row is None


async def test_settings_repo_merge_and_rejects_secrets(
    settings_repo: SettingsRepository, test_settings: AppSettings
) -> None:
    all_cfg = await settings_repo.get_all()
    assert all_cfg["scorer"]["max_gb_per_hour"] == 25.0
    assert all_cfg["fastplay"]["lru_quota_gb"] == 80.0

    updated = await settings_repo.patch_section(
        "fastplay", {"lru_quota_gb": 120.0, "min_head_mb": 64}
    )
    assert updated["lru_quota_gb"] == 120.0
    assert updated["min_head_mb"] == 64
    assert updated["tail_mb"] == 5

    for forbidden in sorted(FORBIDDEN_SETTING_KEYS):
        with pytest.raises(ValueError, match="Forbidden secret key"):
            await settings_repo.patch_section("scorer", {forbidden: "leaked_value"})

    # Nested forbidden key must also be rejected
    with pytest.raises(ValueError, match="Forbidden secret key"):
        await settings_repo.patch_section("scorer", {"nested": {"api_key": "abc"}})

    # Redacted status exposes only booleans, never secret text
    status = test_settings.redacted_secret_status()
    assert status == {
        "tmdb_configured": True,
        "torbox_configured": True,
        "jellyfin_configured": True,
    }
    serialized = json.dumps(status)
    assert test_settings.tmdb_api_key not in serialized
    assert test_settings.torbox_api_key not in serialized
    assert test_settings.jellyfin_api_key not in serialized


def test_structured_log_store_scrubs_and_rotates(
    log_store: StructuredLogStore, test_settings: AppSettings
) -> None:
    raw = (
        f"Fetched https://torbox:supersecret@webdav.torbox.app/movie.mkv "
        f"?token={test_settings.torbox_api_key}&api_key=abc12345"
    )
    assert "supersecret" not in scrub_secrets(raw)
    assert test_settings.torbox_api_key not in scrub_secrets(
        raw, (test_settings.torbox_api_key,)
    )

    log_store.log(
        "fastplay",
        "INFO",
        f"Resolved https://cdn.example/dl?token={test_settings.torbox_api_key}",
        {"torbox_api_key": test_settings.torbox_api_key, "stream_key": "movie_27205"},
    )
    log_store.log("letterboxd", "WARNING", "Slow response", {"user": "xeldevv"})

    # Trigger rotation
    for idx in range(60):
        log_store.log("core", "INFO", f"Heartbeat event number {idx} " + ("x" * 120))

    fp_entries = log_store.read_entries("fastplay", limit=50)
    assert len(fp_entries) == 1
    assert test_settings.torbox_api_key not in fp_entries[0].message
    assert fp_entries[0].context["torbox_api_key"] == "[REDACTED]"
    assert fp_entries[0].context["stream_key"] == "movie_27205"

    assert (test_settings.logs_dir / "core.jsonl.1").exists()

    all_entries = log_store.read_entries("all", limit=200)
    assert len(all_entries) >= 20
    assert any(e.subsystem == "fastplay" for e in all_entries)
    assert any(e.subsystem == "letterboxd" for e in all_entries)
    assert any(e.subsystem == "core" for e in all_entries)
    assert all(
        all_entries[i].timestamp <= all_entries[i + 1].timestamp
        for i in range(len(all_entries) - 1)
    )
