"""API tests for TV Season 0 Specials, orthogonal watchlist removal, and airing queue."""

from __future__ import annotations

import time

import httpx

from watchhub.config import AppSettings
from watchhub.core.app import create_core_app
from watchhub.core.services.strm_manager import StrmManager
from watchhub.core.services.tmdb import ensure_media_unit, upsert_media_item
from watchhub.db.database import Database


async def test_season_zero_endpoint_orthogonal_watchlist_and_airing_separation(
    test_settings: AppSettings,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/tv/83867/season/0" in url:
            return httpx.Response(
                200,
                json={
                    "episodes": [
                        {
                            "episode_number": 1,
                            "name": "Special Look",
                            "air_date": "2022-09-14",
                            "runtime": 12,
                        }
                    ]
                },
            )
        if "/tv/83867" in url:
            return httpx.Response(
                200,
                json={
                    "id": 83867,
                    "name": "Andor",
                    "original_language": "en",
                    "first_air_date": "2022-09-21",
                    "external_ids": {"imdb_id": "tt9253284"},
                    "seasons": [
                        {"season_number": 0, "name": "Specials", "episode_count": 1},
                        {"season_number": 1, "name": "Season 1", "episode_count": 12},
                    ],
                },
            )
        return httpx.Response(200, json={})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = create_core_app(
        test_settings,
        http_client=mock_client,
        enable_background_workers=False,
    )

    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        strm_mgr: StrmManager = app.state.strm_manager

        # Seed show with Season 0 unit + local video file on disk
        item_id = await upsert_media_item(
            db,
            {
                "media_type": "tv",
                "tmdb_id": 83867,
                "imdb_id": "tt9253284",
                "title": "Andor",
                "year": 2022,
                "runtime_minutes": 45,
            },
            in_watchlist=True,
            watchlist_source="manual",
        )
        u0 = await ensure_media_unit(
            db,
            media_item_id=item_id,
            media_type="tv",
            tmdb_id=83867,
            season=0,
            episode=1,
        )
        u1 = await ensure_media_unit(
            db,
            media_item_id=item_id,
            media_type="tv",
            tmdb_id=83867,
            season=1,
            episode=1,
        )
        u2 = await ensure_media_unit(
            db,
            media_item_id=item_id,
            media_type="tv",
            tmdb_id=83867,
            season=1,
            episode=2,
        )

        vid_p = strm_mgr.video_file_path("tv", "Andor", 2022, season=0, episode=1)
        vid_p.parent.mkdir(parents=True, exist_ok=True)
        vid_p.write_bytes(b"SPECIAL")
        now = time.time()
        await db.execute(
            "UPDATE media_units SET local_video_path = ?, local_video_size_bytes = 7, downloaded_at = ? WHERE id = ?",
            (str(vid_p), now, u0["id"]),
        )

        # Airing queue: 1 genuinely upcoming ('scheduled'), 1 already fetched ('fetched')
        await db.execute(
            """
            INSERT INTO airing_queue (media_unit_id, air_date, scheduled_fetch_at, status, updated_at)
            VALUES (?, '2026-12-20', ?, 'scheduled', ?),
                   (?, '2026-10-01', ?, 'fetched', ?)
            """,
            (u2["id"], now + 864000, now, u1["id"], now - 86400, now),
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://core"
        ) as client:
            # 1) Season 0 Specials returns S00E01 with local_video flag!
            s0_resp = await client.get("/api/media/tv/83867/season/0")
            assert s0_resp.status_code == 200
            eps = s0_resp.json()["episodes"]
            assert len(eps) == 1
            assert eps[0]["stream_key"] == "tv_83867_s00e01"
            assert eps[0]["has_local_video"] is True

            # 2) Remove from Watchlist sets in_watchlist=False even though local video exists!
            rem = await client.post(
                "/api/watchlist/remove",
                json={"media_type": "tv", "tmdb_id": 83867},
            )
            assert rem.status_code == 200
            assert rem.json()["in_watchlist"] is False
            assert rem.json()["preserved_local_videos"] == 1
            assert vid_p.is_file()

            # Watchlist filter no longer includes Andor, while Downloaded filter DOES!
            wl_lib = (await client.get("/api/library?filter=watchlist")).json()
            assert wl_lib["total"] == 0
            dl_lib = (await client.get("/api/library?filter=downloaded")).json()
            assert dl_lib["total"] == 1
            assert dl_lib["items"][0]["in_watchlist"] is False

            # 3) Airing queue strictly separates upcoming vs recent fetched
            act = (await client.get("/api/activity")).json()
            upcoming = act["airing"]["upcoming"]
            recent = act["airing"]["recent"]
            assert len(upcoming) == 1
            assert upcoming[0]["episode"] == 2
            assert upcoming[0]["status"] == "scheduled"
            assert len(recent) == 1
            assert recent[0]["episode"] == 1
            assert recent[0]["status"] == "fetched"

    await mock_client.aclose()
