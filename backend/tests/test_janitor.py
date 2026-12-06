"""Tests for SQLite-tracked Janitor (immune to Jan-2020 mtimes) and hardened DateSync."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone

import httpx

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.services.automation import AutomationService
from watchhub.core.services.date_sync import (
    DateSyncService,
    WINDOW_END_EPOCH,
    WINDOW_START_EPOCH,
    clean_sort_name,
    compute_episode_timestamp,
    compute_title_timestamp,
    escape_like,
)
from watchhub.core.services.downloader import DownloadManager
from watchhub.core.services.fetcher import MediaFetcherService
from watchhub.core.services.jellyfin import JellyfinClient
from watchhub.core.services.scrapers import StreamScraper
from watchhub.core.services.strm_manager import StrmManager
from watchhub.core.services.tmdb import TMDBClient, ensure_media_unit, upsert_media_item
from watchhub.core.services.torbox import TorBoxClient
from watchhub.db.database import Database


def test_date_sync_sort_names_like_escaping_and_season_zero_spacing() -> None:
    # Only leading articles stripped; mid-title 'the' / 'a' preserved!
    assert clean_sort_name("The Dark Knight (2008)") == "dark knight"
    assert clean_sort_name("A Clockwork Orange (1971)") == "clockwork orange"
    assert clean_sort_name("Back to the Future (1985)") == "back to the future"
    assert clean_sort_name("An American Werewolf in London (1981)") == "american werewolf in london"

    assert escape_like("100% _test\\") == "100\\% \\_test\\\\"

    base = 1577836800.0
    # Season 0 Episode 65 must NEVER collide with Season 1 Episode 5
    ts_s0_e65 = compute_episode_timestamp(base, 0, 65)
    ts_s1_e5 = compute_episode_timestamp(base, 1, 5)
    assert ts_s0_e65 < ts_s1_e5
    assert ts_s1_e5 - ts_s0_e65 == 940.0

    # Deterministic A->Z title timestamps (A = newest in 2020, Z = oldest in 2015)
    ordered_titles = [
        "(500) Days of Summer (2009)",
        "10 Things I Hate About You (1999)",
        "After Hours (1985)",
        "Blue Heron (2026)",
        "The Dark Knight (2008)",
        "Zodiac (2007)",
    ]
    stamps = [compute_title_timestamp(t) for t in ordered_titles]
    for ts in stamps:
        assert WINDOW_START_EPOCH <= ts <= WINDOW_END_EPOCH
    assert stamps == sorted(stamps, reverse=True)
    assert len(set(stamps)) == len(stamps)


async def test_deterministic_date_sync_never_reshuffles_and_stamps_on_write(
    settings_repo: SettingsRepository, test_settings: AppSettings
) -> None:
    strm_mgr = StrmManager(
        test_settings.movies_dir,
        test_settings.shows_dir,
        test_settings.fast_play_public_host,
    )
    after_hours = strm_mgr.write_strm("movie", "After Hours", 1985, "movie_1")
    zodiac = strm_mgr.write_strm("movie", "Zodiac", 2007, "movie_2")

    # Newly written .strm files are born with their deterministic 2015..2020 mtimes
    ah_mtime = after_hours.stat().st_mtime
    zo_mtime = zodiac.stat().st_mtime
    assert abs(ah_mtime - compute_title_timestamp("After Hours")) <= 1.5
    assert abs(zo_mtime - compute_title_timestamp("Zodiac")) <= 1.5
    assert ah_mtime > zo_mtime

    async with httpx.AsyncClient() as http_client:
        jf = JellyfinClient(http_client, "", "")
        svc = DateSyncService(
            movies_dir=test_settings.movies_dir,
            shows_dir=test_settings.shows_dir,
            jellyfin_data_dir=test_settings.jellyfin_data_dir,
            settings_repo=settings_repo,
            jellyfin_client=jf,
        )
        # Already stamped before publish -> 0 files touched
        res1 = svc._sync_blocking()
        assert res1["files_updated"] == 0

        # Add a new movie right in the middle alphabetically
        blue_heron = strm_mgr.write_strm("movie", "Blue Heron", 2026, "movie_3")
        bh_mtime = blue_heron.stat().st_mtime
        assert ah_mtime > bh_mtime > zo_mtime

        # Sync touches 0 files and never shifts After Hours or Zodiac
        res2 = svc._sync_blocking()
        assert res2["files_updated"] == 0
        assert after_hours.stat().st_mtime == ah_mtime
        assert zodiac.stat().st_mtime == zo_mtime


async def test_janitor_ignores_2020_mtime_and_purges_via_sqlite_timestamps(
    db: Database, settings_repo: SettingsRepository, test_settings: AppSettings
) -> None:
    await settings_repo.patch_section(
        "janitor",
        {"enabled": True, "unwatched_retention_days": 30, "completed_retention_days": 7},
    )

    strm_mgr = StrmManager(
        test_settings.movies_dir,
        test_settings.shows_dir,
        test_settings.fast_play_public_host,
    )

    now = time.time()
    jan_2020 = datetime(2020, 1, 5, tzinfo=timezone.utc).timestamp()

    async def _seed_downloaded_movie(
        tmdb_id: int,
        title: str,
        *,
        downloaded_at: float,
        last_played_at: float | None,
        watch_completed: int,
    ):
        item_id = await upsert_media_item(
            db,
            {"media_type": "movie", "tmdb_id": tmdb_id, "title": title, "year": 2024},
            in_watchlist=True,
            watchlist_source="manual",
        )
        unit = await ensure_media_unit(
            db, media_item_id=item_id, media_type="movie", tmdb_id=tmdb_id
        )
        strm_p = strm_mgr.write_strm("movie", title, 2024, unit["stream_key"])
        hidden_p = strm_mgr.hide_strm(strm_p)
        vid_p = strm_mgr.video_file_path("movie", title, 2024)
        vid_p.parent.mkdir(parents=True, exist_ok=True)
        vid_p.write_bytes(b"VIDEO_CONTENT")
        # Force Jan-2020 file mtime just like media_date_sync.py!
        os.utime(vid_p, (jan_2020, jan_2020))

        await db.execute(
            """
            UPDATE media_units
            SET local_video_path = ?,
                local_video_size_bytes = ?,
                downloaded_at = ?,
                last_played_at = ?,
                watch_completed = ?,
                strm_path = ?,
                strm_hidden = 1
            WHERE id = ?
            """,
            (
                str(vid_p),
                13,
                downloaded_at,
                last_played_at,
                watch_completed,
                str(strm_p),
                unit["id"],
            ),
        )
        return unit["id"], vid_p, strm_p, hidden_p

    # 1) Fresh download (2 hours old) WITH Jan-2020 st_mtime -> MUST NOT be purged!
    u_fresh, vid_fresh, _, _ = await _seed_downloaded_movie(
        101,
        "Nightcrawler",
        downloaded_at=now - 7200,
        last_played_at=None,
        watch_completed=0,
    )
    # 2) Unwatched for 31 days -> MUST be purged and .strm restored
    u_old_unwatched, vid_unwatched, strm_unwatched, hidden_unwatched = (
        await _seed_downloaded_movie(
            102,
            "Old Unwatched",
            downloaded_at=now - (31 * 86400),
            last_played_at=None,
            watch_completed=0,
        )
    )
    # 3) Watched 8 days ago -> MUST be purged and .strm restored
    u_old_watched, vid_watched, strm_watched, _ = await _seed_downloaded_movie(
        103,
        "Old Watched",
        downloaded_at=now - (15 * 86400),
        last_played_at=now - (8 * 86400),
        watch_completed=1,
    )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[]))
    ) as client:
        tmdb = TMDBClient(client, test_settings.tmdb_api_key, db=db)
        tb = TorBoxClient(client, test_settings.torbox_api_key)
        dm = DownloadManager(
            db=db,
            settings=test_settings,
            torbox_client=tb,
            strm_manager=strm_mgr,
            http_client=client,
        )
        fetcher = MediaFetcherService(
            db=db,
            settings=test_settings,
            settings_repo=settings_repo,
            tmdb_client=tmdb,
            scraper=StreamScraper(client),
            torbox_client=tb,
            strm_manager=strm_mgr,
            http_client=client,
        )
        auto = AutomationService(
            db=db,
            settings=test_settings,
            settings_repo=settings_repo,
            tmdb_client=tmdb,
            fetcher=fetcher,
            download_manager=dm,
            jellyfin_client=JellyfinClient(client, "", ""),
            http_client=client,
        )
        res = await auto.run_janitor(force=False)

    assert res["purged"] == 2
    assert res["freed_bytes"] == 26

    # Fresh download with 2020 mtime survived!
    assert vid_fresh.is_file()
    # Both expired downloads purged and .strm restored cleanly!
    assert not vid_unwatched.exists()
    assert strm_unwatched.is_file()
    assert not hidden_unwatched.exists()
    assert not vid_watched.exists()
    assert strm_watched.is_file()

    # in_watchlist remains 1 even after local video purge
    row = await db.fetchone("SELECT in_watchlist FROM media_items WHERE tmdb_id = 102")
    assert row is not None and row["in_watchlist"] == 1
