"""Tests for TMDB Season 0, clean STRM files, Download honoring Make Primary, and cancel safety."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx
import pytest

from watchhub.config import AppSettings
from watchhub.core.services.downloader import (
    Aria2Runner,
    DownloadAlreadyCompletedError,
    DownloadManager,
)
from watchhub.core.services.strm_manager import StrmManager
from watchhub.core.services.tmdb import TMDBClient, ensure_media_unit, upsert_media_item
from watchhub.core.services.torbox import TorBoxClient
from watchhub.db.database import Database
from watchhub.db.models import StreamCandidate

HASH_PRIMARY = "a" * 40
HASH_OTHER = "b" * 40


async def test_tmdb_season_zero_and_clean_strm_files(
    db: Database, test_settings: AppSettings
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
                            "name": "Andor Special Look",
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
                    "original_name": "Andor",
                    "original_language": "en",
                    "first_air_date": "2022-09-21",
                    "episode_run_time": [45],
                    "number_of_seasons": 2,
                    "number_of_episodes": 24,
                    "external_ids": {"imdb_id": "tt9253284"},
                    "seasons": [
                        {"season_number": 0, "name": "Specials", "episode_count": 1},
                        {"season_number": 1, "name": "Season 1", "episode_count": 12},
                    ],
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        tmdb = TMDBClient(client, test_settings.tmdb_api_key, db=db)
        details = await tmdb.get_tv_details(83867)
        assert [s["season_number"] for s in details["seasons"]] == [0, 1]

        s0_eps = await tmdb.get_tv_season(83867, 0)
        assert len(s0_eps) == 1
        assert s0_eps[0]["season"] == 0
        assert s0_eps[0]["episode"] == 1

    item_id = await upsert_media_item(
        db, details, in_watchlist=True, watchlist_source="manual"
    )
    unit = await ensure_media_unit(
        db,
        media_item_id=item_id,
        media_type="tv",
        tmdb_id=83867,
        season=0,
        episode=1,
        episode_title=s0_eps[0]["episode_title"],
        air_date=s0_eps[0]["air_date"],
        runtime_minutes=s0_eps[0]["runtime_minutes"],
    )
    assert unit["stream_key"] == "tv_83867_s00e01"

    strm_mgr = StrmManager(
        test_settings.movies_dir,
        test_settings.shows_dir,
        test_settings.fast_play_public_host,
    )
    strm_path = strm_mgr.write_strm(
        "tv",
        "Andor",
        2022,
        unit["stream_key"],
        season=0,
        episode=1,
        source_badge="WEB-DL",
    )
    assert "Season 00" in str(strm_path)
    assert (
        strm_path.read_text(encoding="utf-8").strip()
        == "http://192.168.2.30:8899/stream/tv_83867_s00e01.mkv"
    )
    # Zero .cache or .meta.json inside SHOWS_DIR
    assert list(test_settings.shows_dir.rglob("*.cache")) == []
    assert list(test_settings.shows_dir.rglob("*.meta.json")) == []


def test_aria2_command_never_embeds_cdn_url() -> None:
    cmd = Aria2Runner.build_command(Path("/media/movies/Test"), "Test.mkv.part")
    assert "--input-file=-" in cmd
    assert not any(arg.startswith("--out=") for arg in cmd)
    assert all("http" not in arg and "token" not in arg for arg in cmd)

    payload = Aria2Runner.build_stdin_payload(
        "https://cdn.example.com/weird%20remote%20name.mkv?token=abc",
        Path("/media/movies/Test"),
        "Test (2012).mkv.part",
    )
    assert payload == (
        "https://cdn.example.com/weird%20remote%20name.mkv?token=abc\n"
        "  dir=/media/movies/Test\n"
        "  out=Test (2012).mkv.part\n"
    )


async def test_aria2_runner_real_download_writes_exact_out_name(tmp_path: Path) -> None:
    """Verify real aria2c with --input-file=- honors indented out= rather than remote filename."""
    body = b"watchhub-aria2-test-payload-" * 512

    async def handle_client(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            await reader.read(4096)
            header = (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: application/octet-stream\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(header + body)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    dest_dir = tmp_path / "The Perks of Being a Wallflower (2012)"
    out_name = "The Perks of Being a Wallflower (2012).mkv.part"

    async def _noop_progress(*_args: object) -> None:
        return None

    try:
        runner = Aria2Runner()
        await runner.download(
            cdn_url=f"http://127.0.0.1:{port}/Remote.Release.Name.1080p.mkv",
            dest_dir=dest_dir,
            out_name=out_name,
            on_progress=_noop_progress,
            register_proc=lambda _p: None,
        )
    finally:
        server.close()
        await server.wait_closed()

    assert (dest_dir / out_name).is_file()
    assert (dest_dir / out_name).read_bytes() == body
    assert not (dest_dir / "Remote.Release.Name.1080p.mkv").exists()


async def _seed_movie_with_primary(
    db: Database, strm_mgr: StrmManager
) -> tuple[int, int, Path]:
    now = time.time()
    item_id = await upsert_media_item(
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
        watchlist_source="manual",
    )
    unit = await ensure_media_unit(
        db, media_item_id=item_id, media_type="movie", tmdb_id=27205
    )
    strm_path = strm_mgr.write_strm(
        "movie", "Inception", 2010, unit["stream_key"], source_badge="BluRay"
    )
    release = "Inception.2010.1080p.4K.Remaster.BluRay.DTS-HD.MA.mkv"
    await db.execute(
        """
        UPDATE media_units
        SET active_info_hash = ?,
            active_file_id = 1,
            active_release_name = ?,
            active_size_bytes = 2048,
            active_resolution = '1080p',
            active_source_badge = 'BluRay',
            manual_override = 1,
            strm_path = ?
        WHERE id = ?
        """,
        (HASH_PRIMARY, release, str(strm_path), unit["id"]),
    )
    return item_id, int(unit["id"]), strm_path


async def test_download_honors_make_primary_and_safe_cancel_and_409(
    db: Database, test_settings: AppSettings
) -> None:
    invalidated_keys: list[str] = []
    started_event = asyncio.Event()
    allow_finish = asyncio.Event()

    class FakeProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.terminated = False

        def terminate(self) -> None:
            self.terminated = True
            self.returncode = -15
            allow_finish.set()

        def kill(self) -> None:
            self.returncode = -9
            allow_finish.set()

        async def wait(self) -> int:
            return self.returncode or 0

    class ControllableRunner:
        def __init__(self) -> None:
            self.last_cdn_url: str | None = None
            self.should_write_part = True

        async def download(
            self, *, cdn_url, dest_dir, out_name, on_progress, register_proc
        ) -> None:
            self.last_cdn_url = cdn_url
            proc = FakeProc()
            register_proc(proc)
            part = dest_dir / out_name
            if self.should_write_part:
                part.write_bytes(b"VIDEO_BYTES_" * 10)
                part.with_name(f"{out_name}.aria2").write_bytes(b"ctrl")
            await on_progress(50.0, 120, 240, 1000, 1)
            started_event.set()
            await allow_finish.wait()
            if proc.terminated:
                raise RuntimeError("terminated")

    def http_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/torrents/mylist" in url:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "id": 99,
                            "hash": HASH_PRIMARY,
                            "files": [
                                {"id": 1, "short_name": "Inception.1080p.mkv", "size": 120}
                            ],
                        }
                    ],
                },
            )
        if "/torrents/requestdl" in url:
            return httpx.Response(
                200, json={"success": True, "data": "https://cdn.test/primary_token"}
            )
        if "/internal/invalidate/" in url:
            invalidated_keys.append(url.rsplit("/", 1)[-1])
            return httpx.Response(200, json={"invalidated": True})
        return httpx.Response(404)

    strm_mgr = StrmManager(
        test_settings.movies_dir,
        test_settings.shows_dir,
        test_settings.fast_play_public_host,
    )
    runner = ControllableRunner()
    async with httpx.AsyncClient(transport=httpx.MockTransport(http_handler)) as client:
        tb = TorBoxClient(client, test_settings.torbox_api_key)
        dm = DownloadManager(
            db=db,
            settings=test_settings,
            torbox_client=tb,
            strm_manager=strm_mgr,
            http_client=client,
            runner=runner,
        )
        _, unit_id, strm_path = await _seed_movie_with_primary(db, strm_mgr)

        # 1) Start download without explicit candidate -> honors Make Primary (HASH_PRIMARY) + 1080p label!
        task1 = await dm.start_download(unit_id)
        assert task1.info_hash == HASH_PRIMARY
        assert task1.quality_label == "1080p"  # Not mislabeled [4K] despite "4K.Remaster"!
        await asyncio.wait_for(started_event.wait(), timeout=2.0)

        # Cancel mid-download -> cleans .part + .aria2, no .mkv left, restores .strm, notifies fastplay
        cancelled = await dm.cancel_download(task1.id)
        assert cancelled.status == "cancelled"
        assert not Path(task1.temp_path).exists()
        assert not Path(f"{task1.temp_path}.aria2").exists()
        assert not Path(task1.dest_path).exists()
        assert strm_path.is_file()
        assert "movie_27205" in invalidated_keys

        # 2) Complete a download -> hides .strm -> .strm.hidden, sets downloaded_at, cancel raises 409
        started_event.clear()
        allow_finish.set()
        task2 = await dm.start_download(unit_id)
        # Wait for completion
        for _ in range(50):
            row = await db.fetchone("SELECT status FROM downloads WHERE id = ?", (task2.id,))
            if row and row["status"] == "completed":
                break
            await asyncio.sleep(0.02)
        else:
            pytest.fail("Download did not complete in time")

        assert Path(task2.dest_path).is_file()
        assert not strm_path.exists()
        assert strm_path.with_name(f"{strm_path.name}.hidden").is_file()

        unit_after = await db.fetchone("SELECT * FROM media_units WHERE id = ?", (unit_id,))
        assert unit_after is not None
        assert unit_after["downloaded_at"] is not None
        assert unit_after["local_video_path"] == task2.dest_path

        with pytest.raises(DownloadAlreadyCompletedError):
            await dm.cancel_download(task2.id)
        assert Path(task2.dest_path).is_file()

        # 3) Delete local video -> deletes file, restores .strm, keeps in_watchlist == 1
        assert await dm.delete_local_video(unit_id) is True
        assert not Path(task2.dest_path).exists()
        assert strm_path.is_file()
        item_after = await db.fetchone(
            "SELECT in_watchlist FROM media_items WHERE tmdb_id = 27205"
        )
        assert item_after is not None
        assert item_after["in_watchlist"] == 1
        await dm.shutdown()


async def test_cancel_during_finalizing_race_leaves_no_video_on_disk(
    db: Database, test_settings: AppSettings
) -> None:
    about_to_return = asyncio.Event()

    class RacyRunner:
        async def download(
            self, *, cdn_url, dest_dir, out_name, on_progress, register_proc
        ) -> None:
            register_proc(None)
            (dest_dir / out_name).write_bytes(b"DATA")
            about_to_return.set()
            await asyncio.sleep(0.02)

    def http_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/torrents/mylist" in url:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "id": 99,
                            "hash": HASH_PRIMARY,
                            "files": [{"id": 1, "short_name": "Inception.mkv", "size": 4}],
                        }
                    ],
                },
            )
        if "/torrents/requestdl" in url:
            return httpx.Response(
                200, json={"success": True, "data": "https://cdn.test/tok"}
            )
        return httpx.Response(200)

    strm_mgr = StrmManager(
        test_settings.movies_dir,
        test_settings.shows_dir,
        test_settings.fast_play_public_host,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(http_handler)) as client:
        dm = DownloadManager(
            db=db,
            settings=test_settings,
            torbox_client=TorBoxClient(client, test_settings.torbox_api_key),
            strm_manager=strm_mgr,
            http_client=client,
            runner=RacyRunner(),
        )
        _, unit_id, _ = await _seed_movie_with_primary(db, strm_mgr)
        cand = StreamCandidate(
            info_hash=HASH_PRIMARY,
            file_id=1,
            release_name="Inception.2010.2160p.WEB-DL.mkv",
            size_bytes=4,
            is_cached=True,
        )
        task = await dm.start_download(unit_id, candidate=cand)
        await asyncio.wait_for(about_to_return.wait(), timeout=2.0)
        res = await dm.cancel_download(task.id)
        await asyncio.sleep(0.05)
        assert res.status == "cancelled"
        assert not Path(task.dest_path).exists()
        assert not Path(task.temp_path).exists()
        await dm.shutdown()
