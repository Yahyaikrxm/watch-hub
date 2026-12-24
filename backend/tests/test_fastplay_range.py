"""Tests for Fast-Play RFC 7233 ranges, caching, local disk passthrough, and telemetry."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx
import pytest

from watchhub.config import AppSettings
from watchhub.db.database import Database
from watchhub.fastplay.range_proxy import RangeNotSatisfiableError, parse_range_header

HASH_1 = "a" * 40


def test_parse_range_header_rfc7233() -> None:
    # Full body
    r = parse_range_header(None, 1000)
    assert (r.start, r.end, r.is_partial, r.length) == (0, 999, False, 1000)

    # Explicit bounded range
    r = parse_range_header("bytes=0-99", 1000)
    assert (r.start, r.end, r.is_partial, r.length) == (0, 99, True, 100)

    # Open-ended range
    r = parse_range_header("bytes=500-", 1000)
    assert (r.start, r.end, r.is_partial, r.length) == (500, 999, True, 500)

    # Suffix range (bytes=-N)
    r = parse_range_header("bytes=-50", 1000)
    assert (r.start, r.end, r.is_partial, r.length) == (950, 999, True, 50)

    # Suffix larger than file clamps to 0
    r = parse_range_header("bytes=-5000", 1000)
    assert (r.start, r.end, r.is_partial, r.length) == (0, 999, True, 1000)

    # Clamped upper bound
    r = parse_range_header("bytes=900-9999", 1000)
    assert (r.start, r.end, r.is_partial, r.length) == (900, 999, True, 100)

    # Invalid ranges raise 416
    for bad in ("bytes=100-50", "bytes=1000-", "bytes=-0", "bytes=0-10,20-30", "items=0-5"):
        with pytest.raises(RangeNotSatisfiableError) as exc_info:
            parse_range_header(bad, 1000)
        assert exc_info.value.total_size == 1000


async def _seed_movie_unit(
    db: Database,
    *,
    stream_key: str = "movie_27205",
    info_hash: str | None = HASH_1,
    local_video_path: str | None = None,
) -> int:
    now = time.time()
    await db.execute(
        """
        INSERT INTO media_items (media_type, tmdb_id, title, year, runtime_minutes, added_at, updated_at)
        VALUES ('movie', 27205, 'Inception', 2010, 148, ?, ?)
        """,
        (now, now),
    )
    item = await db.fetchone("SELECT id FROM media_items WHERE tmdb_id = 27205")
    assert item is not None
    await db.execute(
        """
        INSERT INTO media_units (
            media_item_id, stream_key, season, episode,
            active_info_hash, active_file_id, local_video_path, updated_at
        )
        VALUES (?, ?, 0, 0, ?, 1, ?, ?)
        """,
        (item["id"], stream_key, info_hash, local_video_path, now),
    )
    unit = await db.fetchone(
        "SELECT id FROM media_units WHERE stream_key = ?", (stream_key,)
    )
    assert unit is not None
    return int(unit["id"])


def _build_payload() -> bytes:
    # 1000 bytes: 0..299 head ('H'), 300..799 middle ('M'), 800..999 tail ('T')
    return (b"H" * 300) + (b"M" * 500) + (b"T" * 200)


async def test_fastplay_head_tail_hybrid_cdn_refresh_and_416(
    test_settings: AppSettings, make_fastplay_app
) -> None:
    payload = _build_payload()
    cdn_calls = {"token_1": 0, "token_2": 0, "requestdl": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/torrents/mylist" in url:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "id": 42,
                            "hash": HASH_1,
                            "files": [
                                {"id": 1, "short_name": "Inception.2010.mkv", "size": len(payload)}
                            ],
                        }
                    ],
                },
            )
        if "/torrents/requestdl" in url:
            cdn_calls["requestdl"] += 1
            return httpx.Response(200, json={"success": True, "data": "https://cdn.test/token_2"})

        if "cdn.test/" in url:
            if "token_1" in url:
                cdn_calls["token_1"] += 1
                return httpx.Response(403, text="Presigned URL expired")
            cdn_calls["token_2"] += 1
            rng = request.headers.get("range")
            br = parse_range_header(rng, len(payload))
            body = payload[br.start : br.end + 1]
            return httpx.Response(
                206 if br.is_partial else 200,
                content=body,
                headers={"Content-Range": f"bytes {br.start}-{br.end}/{len(payload)}"},
            )
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = make_fastplay_app(mock_client)

    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        unit_id = await _seed_movie_unit(db)

        # Write head.bin (300B) and tail.bin (200B) matching HASH_1
        cache_dir = test_settings.cache_dir / HASH_1
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "head.bin").write_bytes(payload[:300])
        (cache_dir / "tail.bin").write_bytes(payload[800:])
        now = time.time()
        await db.execute(
            """
            INSERT INTO fastplay_caches (
                cache_key, info_hash, file_id, total_size, head_bytes, tail_bytes, tail_start_byte,
                content_type, remote_cdn_url, cdn_expires_at, status, cached_at, last_accessed_at
            )
            VALUES (?, ?, 1, ?, 300, 200, 800, 'video/x-matroska', 'https://cdn.test/token_1', ?, 'ready', ?, ?)
            """,
            (HASH_1, HASH_1, len(payload), now + 600, now, now),
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fastplay"
        ) as client:
            # 1) HEAD does not create ghost streams and returns CORS + Accept-Ranges
            head_resp = await client.head("/stream/movie_27205.mkv")
            assert head_resp.status_code == 200
            assert head_resp.headers["content-length"] == "1000"
            assert head_resp.headers["accept-ranges"] == "bytes"
            assert head_resp.headers["access-control-allow-origin"] == "*"
            status_after_head = (await client.get("/status")).json()
            assert status_after_head["active_streams"] == []
            assert status_after_head["total_requests"] == 0

            # 2) HEAD_CACHE partial request
            r_head = await client.get(
                "/stream/movie_27205.mkv", headers={"Range": "bytes=0-199"}
            )
            assert r_head.status_code == 206
            assert r_head.headers["x-fast-play-source"] == "HEAD_CACHE"
            assert r_head.headers["content-range"] == "bytes 0-199/1000"
            assert r_head.content == payload[:200]

            # 3) TAIL_CACHE suffix range (bytes=-200 -> last 200 bytes)
            r_tail = await client.get(
                "/stream/movie_27205.mkv", headers={"Range": "bytes=-200"}
            )
            assert r_tail.status_code == 206
            assert r_tail.headers["x-fast-play-source"] == "TAIL_CACHE"
            assert r_tail.headers["content-range"] == "bytes 800-999/1000"
            assert r_tail.content == payload[800:]

            # 4) TORBOX_CDN request hits expired token_1 (403) -> refreshes via requestdl -> succeeds
            r_cdn = await client.get(
                "/stream/movie_27205.mkv", headers={"Range": "bytes=400-599"}
            )
            assert r_cdn.status_code == 206
            assert r_cdn.headers["x-fast-play-source"] == "TORBOX_CDN"
            assert r_cdn.content == payload[400:600]
            assert cdn_calls["token_1"] == 1
            assert cdn_calls["token_2"] == 1

            # 5) Full 200 OK HYBRID splice (head 0..299 + CDN 300..999)
            r_full = await client.get("/stream/movie_27205.mkv")
            assert r_full.status_code == 200
            assert r_full.headers["x-fast-play-source"] == "HYBRID"
            assert r_full.headers["access-control-allow-origin"] == "*"
            assert r_full.content == payload

            # 6) 416 Range Not Satisfiable includes mandatory Content-Range: bytes */total
            r_416 = await client.get(
                "/stream/movie_27205.mkv", headers={"Range": "bytes=5000-6000"}
            )
            assert r_416.status_code == 416
            assert r_416.headers["content-range"] == "bytes */1000"

            # 7) Telemetry accurately captured cache & CDN bytes and unit_id
            st = (await client.get("/status")).json()
            assert st["bytes_from_cache"] == 200 + 200 + 300
            assert st["bytes_from_cdn"] == 200 + 700
            assert st["cache_hits"] >= 3
            assert st["cdn_hits"] >= 2
            assert st["active_streams"] == []
            assert unit_id == 1


async def test_fastplay_active_streams_telemetry_during_live_read(
    test_settings: AppSettings, make_fastplay_app
) -> None:
    payload = b"X" * 600
    chunk_started = asyncio.Event()
    allow_finish = asyncio.Event()

    class PausedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield payload[:300]
            chunk_started.set()
            await allow_finish.wait()
            yield payload[300:]

    def handler(request: httpx.Request) -> httpx.Response:
        if "/cdn/live" in str(request.url):
            return httpx.Response(206, stream=PausedStream())
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = make_fastplay_app(mock_client)

    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        unit_id = await _seed_movie_unit(db)
        now = time.time()
        await db.execute(
            """
            INSERT INTO fastplay_caches (
                cache_key, info_hash, file_id, total_size, head_bytes, tail_bytes, tail_start_byte,
                content_type, remote_cdn_url, cdn_expires_at, status, last_accessed_at
            )
            VALUES (?, ?, 1, ?, 0, 0, 0, 'video/x-matroska', 'https://cdn.test/cdn/live', ?, 'pending', ?)
            """,
            (HASH_1, HASH_1, len(payload), now + 600, now),
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fastplay"
        ) as client:
            stream_task = asyncio.create_task(
                client.get("/stream/movie_27205.mkv", headers={"Range": "bytes=0-599"})
            )
            await asyncio.wait_for(chunk_started.wait(), timeout=3.0)

            st_during = (await client.get("/status")).json()
            assert len(st_during["active_streams"]) == 1
            active = st_during["active_streams"][0]
            assert active["stream_key"] == "movie_27205"
            assert active["media_unit_id"] == unit_id
            assert active["source"] == "TORBOX_CDN"
            assert active["bytes_sent"] >= 300

            allow_finish.set()
            resp = await stream_task
            assert resp.status_code == 206
            assert resp.content == payload

            st_after = (await client.get("/status")).json()
            assert st_after["active_streams"] == []


async def test_fastplay_local_disk_passthrough_and_path_safety(
    test_settings: AppSettings, make_fastplay_app
) -> None:
    video_dir = test_settings.movies_dir / "Inception (2010)"
    video_dir.mkdir(parents=True, exist_ok=True)
    local_file = video_dir / "Inception (2010).mkv"
    local_bytes = b"LOCALDISKDATA" * 100
    local_file.write_bytes(local_bytes)

    mock_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(500))
    )
    app = make_fastplay_app(mock_client)

    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        await _seed_movie_unit(
            db, info_hash=None, local_video_path=str(local_file)
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fastplay"
        ) as client:
            resp = await client.get(
                "/stream/movie_27205.mkv", headers={"Range": "bytes=-50"}
            )
            assert resp.status_code == 206
            assert resp.headers["x-fast-play-source"] == "LOCAL_DISK"
            assert resp.headers["access-control-allow-origin"] == "*"
            assert resp.content == local_bytes[-50:]

            # Path outside allowed roots must NOT be served as LOCAL_DISK
            outside = test_settings.data_dir / "secret.mkv"
            outside.write_bytes(b"SECRET")
            await db.execute(
                "UPDATE media_units SET local_video_path = ? WHERE stream_key = 'movie_27205'",
                (str(outside),),
            )
            app.state.unit_cache.invalidate("movie_27205")
            blocked = await client.get("/stream/movie_27205.mkv")
            assert blocked.status_code == 404
