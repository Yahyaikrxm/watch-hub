"""Shared pytest fixtures for Watch Hub Phase 1 tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.services.log_store import StructuredLogStore
from watchhub.db.database import Database
from watchhub.db.migrations import run_migrations
from watchhub.fastplay.app import create_fastplay_app


@pytest.fixture
def test_settings(tmp_path: Path) -> AppSettings:
    """Create isolated temp-dir AppSettings with dummy test keys."""
    movies = tmp_path / "movies"
    shows = tmp_path / "shows"
    cache = tmp_path / "cache"
    data = tmp_path / "data"
    jf_data = tmp_path / "jellyfin_data"
    for d in (movies, shows, cache, data, jf_data):
        d.mkdir(parents=True, exist_ok=True)

    return AppSettings(
        tmdb_api_key="test_tmdb_secret_key_1234",
        torbox_api_key="test_torbox_secret_key_5678",
        jellyfin_api_key="test_jellyfin_secret_key_9012",
        movies_dir=movies,
        shows_dir=shows,
        cache_dir=cache,
        data_dir=data,
        jellyfin_data_dir=jf_data,
    )


@pytest.fixture
async def db(test_settings: AppSettings) -> AsyncIterator[Database]:
    """Provide a migrated SQLite WAL database."""
    database = Database(test_settings.db_path)
    await database.connect()
    await run_migrations(database)
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def settings_repo(db: Database) -> SettingsRepository:
    return SettingsRepository(db)


@pytest.fixture
def log_store(test_settings: AppSettings) -> StructuredLogStore:
    store = StructuredLogStore(
        test_settings.logs_dir,
        max_bytes=4096,
        backup_count=2,
        extra_secrets=(
            test_settings.torbox_api_key,
            test_settings.tmdb_api_key,
            test_settings.jellyfin_api_key,
        ),
    )
    yield store
    store.close()


@pytest.fixture
def make_fastplay_app(test_settings: AppSettings):
    """Factory creating a lifespan-managed Fast-Play FastAPI app with mock httpx transport."""

    def _factory(mock_client: httpx.AsyncClient):
        return create_fastplay_app(
            test_settings,
            http_client=mock_client,
            enable_auto_cache_worker=False,
            allow_testclient_internal=True,
        )

    return _factory
