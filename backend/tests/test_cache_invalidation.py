"""Tests for Make Primary cache invalidation, LRU eviction, hash validation, and loopback auth."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest

from watchhub.config import AppSettings, SettingsRepository
from watchhub.db.database import Database
from watchhub.fastplay.cache_engine import CacheEngine, validate_info_hash

HASH_A = "a" * 40
HASH_B = "b" * 40
HASH_C = "c" * 40


async def test_make_primary_invalidation_never_splices_old_bytes(
    test_settings: AppSettings, make_fastplay_app
) -> None:
    bytes_a = b"A" * 500
    bytes_b = b"B" * 500

    def handler(request: httpx.Request) -> httpx.Response:
        if "cdn.test/b" in str(request.url):
            return httpx.Response(206, content=bytes_b[200:])
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    app = make_fastplay_app(mock_client)

    async with app.router.lifespan_context(app):
        db: Database = app.state.db
        now = time.time()
        await db.execute(
            """
            INSERT INTO media_items (media_type, tmdb_id, title, year, added_at, updated_at)
            VALUES ('movie', 155, 'The Dark Knight', 2008, ?, ?)
            """,
            (now, now),
        )
        item = await db.fetchone("SELECT id FROM media_items WHERE tmdb_id = 155")
        assert item is not None
        await db.execute(
            """
            INSERT INTO media_units (
                media_item_id, stream_key, season, episode, active_info_hash, updated_at
            )
            VALUES (?, 'movie_155', 0, 0, ?, ?)
            """,
            (item["id"], HASH_A, now),
        )

        # Populate content-addressed caches for both HASH_A and HASH_B
        for h, data in ((HASH_A, bytes_a), (HASH_B, bytes_b)):
            d = test_settings.cache_dir / h
            d.mkdir(parents=True, exist_ok=True)
            (d / "head.bin").write_bytes(data[:200])
            (d / "tail.bin").write_bytes(data[400:])
            await db.execute(
                """
                INSERT INTO fastplay_caches (
                    cache_key, info_hash, file_id, total_size, head_bytes, tail_bytes, tail_start_byte,
                    content_type, remote_cdn_url, cdn_expires_at, status, cached_at, last_accessed_at
                )
                VALUES (?, ?, 1, 500, 200, 100, 400, 'video/x-matroska', ?, ?, 'ready', ?, ?)
                """,
                (
                    h,
                    h,
                    "https://cdn.test/a" if h == HASH_A else "https://cdn.test/b",
                    now + 600,
                    now,
                    now,
                ),
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fastplay"
        ) as client:
            # First read returns A bytes and populates 5s unit TTL cache
            r1 = await client.get("/stream/movie_155.mkv", headers={"Range": "bytes=0-199"})
            assert r1.status_code == 206
            assert r1.content == bytes_a[:200]

            # Simulate Make Primary switching unit to HASH_B in SQLite + calling /internal/invalidate
            await db.execute(
                "UPDATE media_units SET active_info_hash = ? WHERE stream_key = 'movie_155'",
                (HASH_B,),
            )
            inv = await client.post("/internal/invalidate/movie_155")
            assert inv.status_code == 200
            assert inv.json()["active_info_hash"] == HASH_B

            # Immediate follow-up stream (before 5s TTL expires) MUST return strictly B bytes
            r2 = await client.get("/stream/movie_155.mkv", headers={"Range": "bytes=0-499"})
            assert r2.status_code == 206
            assert r2.content == bytes_b
            assert b"A" not in r2.content


async def test_lru_eviction_respects_active_streams(
    db: Database, settings_repo: SettingsRepository, test_settings: AppSettings
) -> None:
    # Set tiny quota so adding a new item forces LRU eviction (~1000 bytes quota)
    quota_gb = 1000.0 / (1024.0**3)
    await settings_repo.patch_section("fastplay", {"lru_quota_gb": quota_gb})

    mock_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200))
    )
    engine = CacheEngine(
        db=db,
        cache_dir=test_settings.cache_dir,
        settings_repo=settings_repo,
        http_client=mock_client,
        torbox_api_key="test_key",
    )

    # Seed 3 entries: HASH_A (oldest, active!), HASH_B (second oldest, idle), HASH_C (newest)
    # Total = 500 + 600 + 250 = 1350 > 1000; evicting HASH_B leaves 750 + 200 = 950 <= 1000
    for h, age, sz in ((HASH_A, 100.0, 500), (HASH_B, 200.0, 600), (HASH_C, 300.0, 250)):
        d = test_settings.cache_dir / h
        d.mkdir(parents=True, exist_ok=True)
        (d / "head.bin").write_bytes(b"X" * sz)
        await db.execute(
            """
            INSERT INTO fastplay_caches (
                cache_key, info_hash, total_size, head_bytes, tail_bytes, tail_start_byte,
                status, last_accessed_at
            )
            VALUES (?, ?, ?, ?, 0, ?, 'ready', ?)
            """,
            (h, h, sz, sz, sz, age),
        )

    # Need 200 more bytes (1500 + 200 = 1700 > 1000): HASH_A is active -> must evict HASH_B!
    evicted = await engine.evict_lru_if_needed(200, active_hashes={HASH_A})
    assert evicted == [HASH_B]
    assert (test_settings.cache_dir / HASH_A / "head.bin").exists()
    assert not (test_settings.cache_dir / HASH_B).exists()
    assert (test_settings.cache_dir / HASH_C / "head.bin").exists()
    await mock_client.aclose()


async def test_path_traversal_and_non_loopback_internal_rejection(
    test_settings: AppSettings, make_fastplay_app
) -> None:
    with pytest.raises(ValueError):
        validate_info_hash("../etc/passwd")
    with pytest.raises(ValueError):
        validate_info_hash("not_hex_hash")

    mock_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200))
    )
    app = make_fastplay_app(mock_client)

    async with app.router.lifespan_context(app):
        # Non-loopback client calling /internal/invalidate or /internal/precache must get 403
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.168.1.50", 5555)),
            base_url="http://fastplay",
        ) as remote_client:
            resp = await remote_client.post("/internal/invalidate/movie_155")
            assert resp.status_code == 403

            resp2 = await remote_client.post(f"/internal/precache/{HASH_A}")
            assert resp2.status_code == 403

        # Spoofed X-Forwarded-For from Caddy/proxy must also get 403
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5555)),
            base_url="http://fastplay",
        ) as proxied_client:
            resp3 = await proxied_client.post(
                "/internal/invalidate/movie_155",
                headers={"X-Forwarded-For": "203.0.113.10"},
            )
            assert resp3.status_code == 403


async def test_ensure_cached_atomic_write_and_tail_failure_cleanup(
    db: Database, settings_repo: SettingsRepository, test_settings: AppSettings
) -> None:
    from watchhub.fastplay.range_proxy import parse_range_header

    payload = b"0123456789" * 100  # 1000 bytes
    mb = 1024 * 1024
    await settings_repo.patch_section(
        "fastplay",
        {
            "min_head_mb": 400 / mb,
            "max_head_mb": 400 / mb,
            "tail_mb": 200 / mb,
            "lru_quota_gb": 1.0,
        },
    )

    fail_tail = {"enabled": False}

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
                            "hash": HASH_A,
                            "files": [{"id": 3, "short_name": "Test.2024.mkv", "size": len(payload)}],
                        }
                    ],
                },
            )
        if "/torrents/requestdl" in url:
            return httpx.Response(200, json={"success": True, "data": "https://cdn.test/file"})
        if "cdn.test/file" in url:
            br = parse_range_header(request.headers.get("range"), len(payload))
            if fail_tail["enabled"] and br.start >= 500:
                return httpx.Response(503, text="Upstream tail failure")
            return httpx.Response(
                206,
                content=payload[br.start : br.end + 1],
                headers={"Content-Range": f"bytes {br.start}-{br.end}/{len(payload)}"},
            )
        return httpx.Response(404)

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    engine = CacheEngine(
        db=db,
        cache_dir=test_settings.cache_dir,
        settings_repo=settings_repo,
        http_client=mock_client,
        torbox_api_key="test_key",
    )

    # First verify failed tail marks status='error' with zero leftover .tmp files
    fail_tail["enabled"] = True
    with pytest.raises(httpx.HTTPStatusError):
        await engine.ensure_cached(HASH_A)
    rec_err = await engine.get_cache_record(HASH_A)
    assert rec_err is not None
    assert rec_err["status"] == "error"
    assert not (test_settings.cache_dir / HASH_A / "tail.bin.tmp").exists()

    # Now allow tail to succeed and verify atomic ready state
    fail_tail["enabled"] = False
    rec_ok = await engine.ensure_cached(HASH_A)
    assert rec_ok["status"] == "ready"
    assert rec_ok["head_bytes"] == 400
    assert rec_ok["tail_bytes"] == 200
    assert rec_ok["tail_start_byte"] == 800
    assert engine.head_path(HASH_A).read_bytes() == payload[:400]
    assert engine.tail_path(HASH_A).read_bytes() == payload[800:]
    await mock_client.aclose()
