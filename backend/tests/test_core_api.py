"""End-to-end Core FastAPI tests: filters, Make Primary, Download, 409 cancel, and zero secret leaks."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx

from watchhub.config import AppSettings
from watchhub.core.app import create_core_app
from watchhub.core.services.strm_manager import StrmManager
from watchhub.core.services.tmdb import ensure_media_unit, upsert_media_item
from watchhub.db.database import Database

HASH_A = "a" * 40
HASH_B = "b" * 40


async def test_core_api_library_streams_make_primary_download_and_zero_secret_leaks(
    test_settings: AppSettings,
) -> None:
    invalidated_keys: list[str] = []

    class QuickRunner:
        async def download(
            self, *, cdn_url, dest_dir, out_name, on_progress, register_proc
        ) -> None:
            register_proc(None)
            dest_dir.mkdir(parents=True, exist_ok=True)
            (dest_dir / out_name).write_bytes(b"MOVIE_DATA")
            await on_progress(100.0, 10, 10, 1000, 0)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "api.themoviedb.org/3/search/multi" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 27205,
                            "media_type": "movie",
                            "title": "Inception",
                            "original_title": "Inception",
                            "original_language": "en",
                            "release_date": "2010-07-16",
                        },
                        {
                            "id": 157336,
                            "media_type": "movie",
                            "title": "Interstellar",
                            "original_title": "Interstellar",
                            "original_language": "en",
                            "release_date": "2014-11-05",
                        },
                    ]
                },
            )
        if "api.themoviedb.org/3/movie/27205" in url:
            return httpx.Response(
                200,
                json={
                    "id": 27205,
                    "title": "Inception",
                    "original_language": "en",
                    "release_date": "2010-07-16",
                    "runtime": 148,
                    "external_ids": {"imdb_id": "tt1375666"},
                    "watch/providers": {"results": {"US": {"flatrate": [{"provider_id": 8}]}}},
                },
            )
        if "torrentio.strem.fun" in url:
            return httpx.Response(
                200,
                json={
                    "streams": [
                        {
                            "infoHash": HASH_A,
                            "title": "Inception.2010.2160p.WEB-DL.DV.HEVC-FLUX",
                            "description": "👤 150 💾 22.19 GB ⚙️ TorrentGalaxy",
                        },
                        {
                            "infoHash": HASH_B,
                            "title": "Inception.2010.1080p.BluRay.DTS-HD.MA.x264-GROUP",
                            "description": "👤 80 💾 14.20 GB ⚙️ 1337x",
                        },
                    ]
                },
            )
        if "api.torbox.app/v1/api/torrents/checkcached" in url:
            return httpx.Response(
                200, json={"success": True, "data": {HASH_A: True, HASH_B: True}}
            )
        if "api.torbox.app/v1/api/torrents/createtorrent" in url:
            return httpx.Response(
                200,
                json={"success": True, "detail": "Found Cached Torrent", "data": {"torrent_id": 7}},
            )
        if "api.torbox.app/v1/api/torrents/mylist" in url:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "id": 7,
                            "hash": HASH_B,
                            "files": [{"id": 1, "short_name": "Inception.1080p.mkv", "size": 10}],
                        }
                    ],
                },
            )
        if "api.torbox.app/v1/api/torrents/requestdl" in url:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": f"https://cdn.example/secret?token={test_settings.torbox_api_key}",
                },
            )
        if "/internal/invalidate/" in url:
            invalidated_keys.append(url.rsplit("/", 1)[-1])
            return httpx.Response(200, json={"invalidated": True})
        if ":8899/status" in url:
            return httpx.Response(200, json={"active_streams": [], "cache_used_gb": 1.2})
        return httpx.Response(200, json={})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = create_core_app(
        test_settings,
        http_client=mock_client,
        enable_background_workers=False,
        download_runner=QuickRunner(),
    )

    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        strm_mgr: StrmManager = app.state.strm_manager

        # Seed Inception (fast_cached, in_watchlist=1) + Interstellar (downloaded, in_watchlist=0)
        id1 = await upsert_media_item(
            db,
            {
                "media_type": "movie",
                "tmdb_id": 27205,
                "imdb_id": "tt1375666",
                "title": "Inception",
                "year": 2010,
                "runtime_minutes": 148,
            },
            in_watchlist=True,
            watchlist_source="letterboxd",
            letterboxd_users=["xeldevv"],
        )
        u1 = await ensure_media_unit(
            db, media_item_id=id1, media_type="movie", tmdb_id=27205
        )
        strm_p = strm_mgr.write_strm("movie", "Inception", 2010, u1["stream_key"])
        await db.execute(
            "UPDATE media_units SET active_info_hash = ?, strm_path = ? WHERE id = ?",
            (HASH_A, str(strm_p), u1["id"]),
        )
        await db.execute(
            """
            INSERT INTO fastplay_caches (cache_key, info_hash, total_size, head_bytes, status, last_accessed_at)
            VALUES (?, ?, 1000, 100, 'ready', ?)
            """,
            (HASH_A, HASH_A, time.time()),
        )

        id2 = await upsert_media_item(
            db,
            {"media_type": "movie", "tmdb_id": 157336, "title": "Interstellar", "year": 2014},
            in_watchlist=False,
        )
        u2 = await ensure_media_unit(
            db, media_item_id=id2, media_type="movie", tmdb_id=157336
        )
        await db.execute(
            "UPDATE media_units SET local_video_path = '/media/movies/Interstellar (2014)/Interstellar.mkv' WHERE id = ?",
            (u2["id"],),
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://core"
        ) as client:
            # 1) Distinct library filter pills!
            f_all = (await client.get("/api/library?filter=all")).json()
            f_wl = (await client.get("/api/library?filter=watchlist")).json()
            f_dl = (await client.get("/api/library?filter=downloaded")).json()
            f_fast = (await client.get("/api/library?filter=fast_cached")).json()
            assert f_all["total"] == 2
            assert [i["title"] for i in f_wl["items"]] == ["Inception"]
            assert [i["title"] for i in f_dl["items"]] == ["Interstellar"]
            assert [i["title"] for i in f_fast["items"]] == ["Inception"]

            # 2) Search results carry SQLite annotations
            sr = (await client.get("/api/search?q=in")).json()
            assert len(sr["items"]) == 2
            by_id = {i["tmdb_id"]: i for i in sr["items"]}
            assert by_id[27205]["storage_state"] == "fast_cached"
            assert by_id[27205]["letterboxd_users"] == ["xeldevv"]
            assert by_id[157336]["storage_state"] == "downloaded"
            assert by_id[157336]["in_watchlist"] is False

            # 3) Streams endpoint shows score/cached/seeders and ZERO secrets / direct_url
            st_resp = await client.get(
                "/api/streams?media_type=movie&tmdb_id=27205"
            )
            assert st_resp.status_code == 200
            cands = st_resp.json()["items"]
            assert len(cands) == 2
            assert cands[0]["is_primary"] is True
            assert cands[0]["score"] > 0
            assert cands[0]["seeders"] == 150
            assert cands[0]["is_cached"] is True

            # 4) Make Primary switches unit to HASH_B + invalidates Fast-Play + writes 192.168.2.30 .strm
            pick_b = next(c for c in cands if c["info_hash"] == HASH_B)
            sel = await client.post(
                "/api/streams/select",
                json={"media_type": "movie", "tmdb_id": 27205, "candidate": pick_b},
            )
            assert sel.status_code == 200
            assert sel.json()["unit"]["active_info_hash"] == HASH_B
            assert sel.json()["unit"]["manual_override"] == 1
            assert "movie_27205" in invalidated_keys
            strm_on_disk = Path(sel.json()["unit"]["strm_path"])
            assert (
                strm_on_disk.read_text(encoding="utf-8").strip()
                == "http://192.168.2.30:8899/stream/movie_27205.mkv"
            )

            # 5) Start Download with candidate=None MUST honor Make Primary (HASH_B)!
            dl_start = await client.post(
                "/api/downloads/start",
                json={"media_unit_id": u1["id"]},
            )
            assert dl_start.status_code == 200
            dl_obj = dl_start.json()["download"]
            assert dl_obj["info_hash"] == HASH_B
            assert dl_obj["quality_label"] == "1080p"

            for _ in range(50):
                dlist = (await client.get("/api/downloads")).json()["items"]
                if dlist and dlist[0]["status"] == "completed":
                    break
                await asyncio.sleep(0.02)

            # Cancelling a completed download returns 409 Conflict!
            c409 = await client.post(f"/api/downloads/{dl_obj['id']}/cancel")
            assert c409.status_code == 409

            # 6) Settings forbids secrets & ZERO secrets appear across any public API payload
            bad_patch = await client.patch(
                "/api/settings/scorer", json={"torbox_api_key": "steal_me"}
            )
            assert bad_patch.status_code == 400

            cfg_resp = await client.get("/api/settings")
            assert cfg_resp.status_code == 200
            assert cfg_resp.json()["secrets"] == {
                "tmdb_configured": True,
                "torbox_configured": True,
                "jellyfin_configured": True,
            }

            act_resp = await client.get("/api/activity")
            logs_resp = await client.get("/api/logs")
            combined_dump = json.dumps(
                [
                    cfg_resp.json(),
                    st_resp.json(),
                    act_resp.json(),
                    logs_resp.json(),
                ]
            )
            for secret in (
                test_settings.tmdb_api_key,
                test_settings.torbox_api_key,
                test_settings.jellyfin_api_key,
                "direct_url",
                "remote_cdn_url",
            ):
                assert secret not in combined_dump

    await mock_client.aclose()
