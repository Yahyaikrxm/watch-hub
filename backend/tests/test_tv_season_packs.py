"""Tests for TV season-pack episode matching, per-episode cache isolation, and wrong-show filtering."""

from __future__ import annotations

import time
from typing import Any

import httpx

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.services.fetcher import MediaFetcherService
from watchhub.core.services.scrapers import StreamScraper, is_relevant_release, parse_release
from watchhub.core.services.strm_manager import StrmManager
from watchhub.core.services.tmdb import TMDBClient, ensure_media_unit, upsert_media_item
from watchhub.core.services.torbox import TorBoxClient
from watchhub.db.database import Database
from watchhub.fastplay.cache_engine import (
    _pick_video_file_from_torrent,
    build_cache_key,
)

PACK_HASH = "fbd5371295904b75ca0f933b66d382144c9f803a"
PACK_HASH_2 = "3d81eddc52f74162f73e60f0b41846ed7df1a822"


def test_pick_video_file_ignores_wrong_torrentio_file_id_and_never_falls_back_randomly() -> None:
    # Mirrors real TorBox file numbering for The Office S02 where id=5 is S02E15, not S02E05
    torrent = {
        "id": 999,
        "hash": PACK_HASH,
        "files": [
            {"id": 0, "short_name": "The.Office.US.S02E12.1080p.BluRay.REMUX.mkv", "size": 5_000},
            {"id": 1, "short_name": "The.Office.US.S02E01.1080p.BluRay.REMUX.mkv", "size": 5_000},
            {"id": 5, "short_name": "The.Office.US.S02E15.1080p.BluRay.REMUX.mkv", "size": 5_000},
            {"id": 6, "short_name": "The.Office.US.S02E02.1080p.BluRay.REMUX.mkv", "size": 5_000},
            {"id": 14, "short_name": "The.Office.US.S02E05.1080p.BluRay.REMUX.mkv", "size": 5_000},
            {"id": 22, "short_name": "The.Office.US.S02E22-E23.1080p.BluRay.REMUX.mkv", "size": 9_000},
        ],
    }

    # Stale Torrentio fileIdx=5 must NOT return id=5 (S02E15) when S02E05 is requested!
    picked = _pick_video_file_from_torrent(torrent, file_id=5, season=2, episode=5)
    assert picked is not None
    assert picked["id"] == 14
    assert "S02E05" in picked["short_name"]

    # Multi-episode file S02E22-E23 matches both E22 and E23
    picked_23 = _pick_video_file_from_torrent(torrent, file_id=None, season=2, episode=23)
    assert picked_23 is not None
    assert picked_23["id"] == 22

    # Missing episode in a multi-file pack MUST return None (never the largest random file!)
    missing = _pick_video_file_from_torrent(torrent, file_id=None, season=2, episode=99)
    assert missing is None

    # Folder-season naming (e.g. "Season 02/05 - Halloween.mkv")
    folder_pack = {
        "id": 1000,
        "hash": PACK_HASH,
        "files": [
            {"id": 10, "name": "The Office/Season 02/04 - The Fire.mkv", "short_name": "04 - The Fire.mkv", "size": 4_000},
            {"id": 11, "name": "The Office/Season 02/05 - Halloween.mkv", "short_name": "05 - Halloween.mkv", "size": 4_000},
        ],
    }
    picked_folder = _pick_video_file_from_torrent(folder_pack, file_id=None, season=2, episode=5)
    assert picked_folder is not None
    assert picked_folder["id"] == 11


def test_is_relevant_release_rejects_wrong_show_with_matching_episode_subtitle() -> None:
    wrong_show = parse_release(
        "Platonic S02E07 The Office Party 2160p ATVP WEB-DL DDP5 1 Atmos HDR H 265-STC.mkv"
    )
    ok, reason = is_relevant_release(
        wrong_show,
        media_type="tv",
        title="The Office",
        year=2005,
        season=2,
        episode=7,
    )
    assert not ok
    assert reason == "title_mismatch"

    real_ep = parse_release(
        "The.Office.US.S02E07.The.Client.1080p.BluRay.Remux.DTS-HD.MA5.1.AVC-BTN.mkv"
    )
    ok2, reason2 = is_relevant_release(
        real_ep,
        media_type="tv",
        title="The Office",
        year=2005,
        season=2,
        episode=7,
    )
    assert ok2 and reason2 is None

    season_pack = parse_release(
        "The.Office.US.S02.1080p.BluRay.REMUX.AVC.DTS-HD.MA.5.1-NOGRP[rartv]"
    )
    ok3, reason3 = is_relevant_release(
        season_pack,
        media_type="tv",
        title="The Office",
        year=2005,
        season=2,
        episode=7,
    )
    assert ok3 and reason3 is None


async def test_fastplay_season_pack_episodes_have_isolated_caches(
    test_settings: AppSettings, make_fastplay_app
) -> None:
    ep5_bytes = b"E5" * 200  # 400 bytes
    ep6_bytes = b"E6" * 250  # 500 bytes

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/torrents/mylist" in url:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "id": 77,
                            "hash": PACK_HASH,
                            "files": [
                                {"id": 5, "short_name": "The.Office.US.S02E15.mkv", "size": 999},
                                {"id": 14, "short_name": "The.Office.US.S02E05.mkv", "size": len(ep5_bytes)},
                                {"id": 4, "short_name": "The.Office.US.S02E06.mkv", "size": len(ep6_bytes)},
                            ],
                        }
                    ],
                },
            )
        if "/torrents/requestdl" in url:
            fid = request.url.params.get("file_id")
            if fid == "14":
                return httpx.Response(200, json={"success": True, "data": "https://cdn.test/ep5"})
            if fid == "4":
                return httpx.Response(200, json={"success": True, "data": "https://cdn.test/ep6"})
            return httpx.Response(404)
        if url == "https://cdn.test/ep5":
            return httpx.Response(206, content=ep5_bytes)
        if url == "https://cdn.test/ep6":
            return httpx.Response(206, content=ep6_bytes)
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = make_fastplay_app(mock_client)

    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        item_id = await upsert_media_item(
            db,
            {"media_type": "tv", "tmdb_id": 2316, "title": "The Office", "year": 2005},
            in_watchlist=True,
        )
        u5 = await ensure_media_unit(
            db, media_item_id=item_id, media_type="tv", tmdb_id=2316, season=2, episode=5
        )
        u6 = await ensure_media_unit(
            db, media_item_id=item_id, media_type="tv", tmdb_id=2316, season=2, episode=6
        )
        # Deliberately seed wrong stale Torrentio fileIdx=5 on S02E05 and 6 on S02E06
        await db.execute(
            "UPDATE media_units SET active_info_hash = ?, active_file_id = 5 WHERE id = ?",
            (PACK_HASH, u5["id"]),
        )
        await db.execute(
            "UPDATE media_units SET active_info_hash = ?, active_file_id = 6 WHERE id = ?",
            (PACK_HASH, u6["id"]),
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fastplay"
        ) as client:
            r5 = await client.get("/stream/tv_2316_s02e05.mkv", headers={"Range": "bytes=0-399"})
            assert r5.status_code == 206
            assert r5.content == ep5_bytes

            r6 = await client.get("/stream/tv_2316_s02e06.mkv", headers={"Range": "bytes=0-499"})
            assert r6.status_code == 206
            assert r6.content == ep6_bytes

        # Both episodes must have separate rows in fastplay_caches with verified file_ids
        ck5 = build_cache_key(PACK_HASH, media_type="tv", season=2, episode=5)
        ck6 = build_cache_key(PACK_HASH, media_type="tv", season=2, episode=6)
        row5 = await db.fetchone("SELECT * FROM fastplay_caches WHERE cache_key = ?", (ck5,))
        row6 = await db.fetchone("SELECT * FROM fastplay_caches WHERE cache_key = ?", (ck6,))
        assert row5 is not None and row5["file_id"] == 14
        assert row6 is not None and row6["file_id"] == 4


async def test_fetcher_falls_back_when_top_pack_missing_episode_on_torbox(
    db: Database, settings_repo: SettingsRepository, test_settings: AppSettings
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "torrentio.strem.fun" in url:
            return httpx.Response(
                200,
                json={
                    "streams": [
                        {
                            "infoHash": PACK_HASH,
                            "fileIdx": 5,
                            "title": "The.Office.US.S02.2160p.BluRay.REMUX\n👤 50 💾 90 GB",
                        },
                        {
                            "infoHash": PACK_HASH_2,
                            "fileIdx": 7,
                            "title": "The.Office.US.S02E05.1080p.BluRay.REMUX.mkv\n👤 20 💾 5 GB",
                        },
                    ]
                },
            )
        if "/torrents/checkcached" in url:
            return httpx.Response(
                200, json={"success": True, "data": {PACK_HASH: True, PACK_HASH_2: True}}
            )
        if "/torrents/createtorrent" in url:
            return httpx.Response(
                200, json={"success": True, "detail": "Cached torrent added", "data": {"torrent_id": 1}}
            )
        if "/torrents/mylist" in url:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "id": 1,
                            "hash": PACK_HASH,
                            # Pack 1 is missing S02E05!
                            "files": [
                                {"id": 1, "short_name": "The.Office.US.S02E01.mkv", "size": 5_000},
                                {"id": 2, "short_name": "The.Office.US.S02E02.mkv", "size": 5_000},
                            ],
                        },
                        {
                            "id": 2,
                            "hash": PACK_HASH_2,
                            "files": [
                                {"id": 42, "short_name": "The.Office.US.S02E05.mkv", "size": 5_000},
                            ],
                        },
                    ],
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        item_id = await upsert_media_item(
            db,
            {
                "media_type": "tv",
                "tmdb_id": 2316,
                "imdb_id": "tt0386676",
                "title": "The Office",
                "year": 2005,
                "runtime_minutes": 22,
            },
            in_watchlist=True,
        )
        unit = await ensure_media_unit(
            db, media_item_id=item_id, media_type="tv", tmdb_id=2316, season=2, episode=5
        )
        fetcher = MediaFetcherService(
            db=db,
            settings=test_settings,
            settings_repo=settings_repo,
            tmdb_client=TMDBClient(http_client, ""),
            scraper=StreamScraper(http_client, comet_enabled=False),
            torbox_client=TorBoxClient(http_client, "tb_key"),
            strm_manager=StrmManager(
                test_settings.movies_dir,
                test_settings.shows_dir,
                test_settings.fast_play_public_host,
            ),
            http_client=http_client,
        )
        chosen = await fetcher.fetch_best_for_unit(int(unit["id"]))
        assert chosen is not None
        assert chosen.info_hash == PACK_HASH_2

        refreshed = await db.fetchone("SELECT * FROM media_units WHERE id = ?", (unit["id"],))
        assert refreshed is not None
        assert refreshed["active_info_hash"] == PACK_HASH_2
        # Verified TorBox file_id=42 (NOT Torrentio fileIdx=7!)
        assert refreshed["active_file_id"] == 42
