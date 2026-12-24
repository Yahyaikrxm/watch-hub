"""FastAPI streaming proxy application for Watch Fast-Play (:8899)."""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiofiles
import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.services.log_store import StructuredLogStore
from watchhub.db.database import Database
from watchhub.db.migrations import run_migrations
from watchhub.fastplay.cache_engine import (
    STREAM_CHUNK_SIZE,
    CacheEngine,
    build_cache_key,
    guess_content_type,
    validate_info_hash,
)
from watchhub.fastplay.range_proxy import (
    RangeNotSatisfiableError,
    parse_range_header,
    plan_stream_segments,
    resolve_safe_local_video,
)
from watchhub.fastplay.telemetry import FastPlayTelemetry

_STREAM_EXT_RE = re.compile(r"\.(?:mkv|mp4|avi|strm|m4v|ts)$", re.IGNORECASE)
_REFRESH_STATUS_CODES = frozenset({400, 401, 403, 404, 410})
_UNIT_TTL_SECONDS = 5.0
_LOCAL_DISK_CHUNK_SIZE = 1024 * 1024


class _UnitCache:
    """Short-lived TTL lookup cache for stream_key -> unit row with instant eviction."""

    def __init__(self, ttl: float = _UNIT_TTL_SECONDS) -> None:
        self._ttl = ttl
        self._items: dict[str, tuple[float, dict[str, Any]]] = {}

    def get(self, stream_key: str) -> dict[str, Any] | None:
        entry = self._items.get(stream_key)
        if entry is None:
            return None
        expires_at, row = entry
        if time.time() >= expires_at:
            self._items.pop(stream_key, None)
            return None
        return row

    def set(self, stream_key: str, row: dict[str, Any]) -> None:
        self._items[stream_key] = (time.time() + self._ttl, row)

    def invalidate(self, stream_key: str) -> None:
        self._items.pop(stream_key, None)


def _strip_stream_extension(raw_key: str) -> str:
    return _STREAM_EXT_RE.sub("", raw_key.strip())


def _is_loopback_request(request: Request, *, allow_testclient: bool) -> bool:
    if request.headers.get("x-forwarded-for"):
        return False
    host = request.client.host if request.client else ""
    if host in {"127.0.0.1", "::1"}:
        return True
    if allow_testclient and host == "testclient":
        return True
    return False


def create_fastplay_app(
    settings: AppSettings | None = None,
    *,
    http_client: httpx.AsyncClient | None = None,
    enable_auto_cache_worker: bool = True,
    allow_testclient_internal: bool = False,
) -> FastAPI:
    """Create the isolated Fast-Play ASGI application."""
    cfg = settings or AppSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(cfg.db_path)
        await db.connect()
        await run_migrations(db)

        settings_repo = SettingsRepository(db)
        log_store = StructuredLogStore(
            cfg.logs_dir,
            extra_secrets=(cfg.torbox_api_key, cfg.tmdb_api_key, cfg.jellyfin_api_key),
        )
        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=15.0, pool=10.0),
            follow_redirects=True,
        )
        telemetry = FastPlayTelemetry()
        cache_engine = CacheEngine(
            db=db,
            cache_dir=cfg.cache_dir,
            settings_repo=settings_repo,
            http_client=client,
            torbox_api_key=cfg.torbox_api_key,
            log_store=log_store,
        )
        unit_cache = _UnitCache()

        app.state.settings = cfg
        app.state.db = db
        app.state.settings_repo = settings_repo
        app.state.log_store = log_store
        app.state.http_client = client
        app.state.telemetry = telemetry
        app.state.cache_engine = cache_engine
        app.state.unit_cache = unit_cache
        app.state.allow_testclient_internal = allow_testclient_internal

        worker_task: asyncio.Task[None] | None = None
        if enable_auto_cache_worker:

            async def _auto_cache_loop() -> None:
                while True:
                    interval = 30.0
                    try:
                        fp_cfg = await settings_repo.get_section("fastplay")
                        interval = max(
                            5.0, float(fp_cfg.get("auto_cache_interval_seconds", 30))
                        )
                        await cache_engine.auto_cache_once(
                            has_active_streams_fn=telemetry.has_active_streams,
                            active_hashes_fn=telemetry.active_info_hashes,
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        log_store.log(
                            "fastplay",
                            "ERROR",
                            "Auto-cache loop iteration failed",
                            {"error": str(exc)},
                        )
                    await asyncio.sleep(interval)

            worker_task = asyncio.create_task(_auto_cache_loop())

        try:
            yield
        finally:
            if worker_task is not None:
                worker_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker_task
            await cache_engine.shutdown()
            if owns_client:
                await client.aclose()
            log_store.close()
            await db.close()

    app = FastAPI(title="Watch Fast-Play", lifespan=lifespan)

    async def _fetch_unit(stream_key: str) -> dict[str, Any] | None:
        unit_cache: _UnitCache = app.state.unit_cache
        cached = unit_cache.get(stream_key)
        if cached is not None:
            return cached

        db: Database = app.state.db
        row = await db.fetchone(
            """
            SELECT u.*, i.title AS media_title, i.media_type, i.year,
                   COALESCE(u.runtime_minutes, i.runtime_minutes) AS eff_runtime
            FROM media_units u
            JOIN media_items i ON i.id = u.media_item_id
            WHERE u.stream_key = ?
            """,
            (stream_key,),
        )
        if row is None:
            return None
        data = dict(row)
        unit_cache.set(stream_key, data)
        return data

    def _display_title(unit: dict[str, Any]) -> str:
        title = unit.get("media_title") or unit["stream_key"]
        if unit.get("media_type") == "tv":
            return f"{title} S{int(unit['season']):02d}E{int(unit['episode']):02d}"
        if unit.get("year"):
            return f"{title} ({unit['year']})"
        return str(title)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/status")
    async def status() -> JSONResponse:
        settings_repo: SettingsRepository = app.state.settings_repo
        cache_engine: CacheEngine = app.state.cache_engine
        telemetry: FastPlayTelemetry = app.state.telemetry
        fp_cfg = await settings_repo.get_section("fastplay")
        disk_stats = cache_engine.cache_disk_stats(
            quota_gb=float(fp_cfg.get("lru_quota_gb", 80.0))
        )
        return JSONResponse(
            content=telemetry.snapshot(disk_stats),
            headers={"Access-Control-Allow-Origin": "*"},
        )

    @app.post("/internal/invalidate/{raw_key}")
    async def internal_invalidate(raw_key: str, request: Request) -> dict[str, Any]:
        if not _is_loopback_request(
            request, allow_testclient=app.state.allow_testclient_internal
        ):
            raise HTTPException(status_code=403, detail="Loopback access only")

        stream_key = _strip_stream_extension(raw_key)
        unit_cache: _UnitCache = app.state.unit_cache
        unit_cache.invalidate(stream_key)

        unit = await _fetch_unit(stream_key)
        scheduled = False
        active_hash: str | None = None
        if unit and unit.get("active_info_hash") and not unit.get("local_video_path"):
            try:
                active_hash = validate_info_hash(unit["active_info_hash"])
                cache_engine: CacheEngine = app.state.cache_engine
                telemetry: FastPlayTelemetry = app.state.telemetry
                cache_engine.schedule_precache(
                    active_hash,
                    file_id=unit.get("active_file_id"),
                    runtime_minutes=unit.get("eff_runtime"),
                    season=unit["season"] if unit.get("media_type") == "tv" else None,
                    episode=unit["episode"] if unit.get("media_type") == "tv" else None,
                    active_hashes=telemetry.active_info_hashes(),
                )
                scheduled = True
            except ValueError:
                active_hash = None

        return {
            "invalidated": True,
            "stream_key": stream_key,
            "active_info_hash": active_hash,
            "precache_scheduled": scheduled,
        }

    @app.post("/internal/precache/{info_hash}")
    async def internal_precache(info_hash: str, request: Request) -> dict[str, Any]:
        if not _is_loopback_request(
            request, allow_testclient=app.state.allow_testclient_internal
        ):
            raise HTTPException(status_code=403, detail="Loopback access only")
        try:
            clean_hash = validate_info_hash(info_hash)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        cache_engine: CacheEngine = app.state.cache_engine
        telemetry: FastPlayTelemetry = app.state.telemetry
        cache_engine.schedule_precache(
            clean_hash,
            active_hashes=telemetry.active_info_hashes(),
        )
        return {"scheduled": True, "info_hash": clean_hash}

    async def _open_cdn_stream(
        *,
        info_hash: str,
        unit: dict[str, Any],
        cache_record: dict[str, Any],
        cdn_start: int,
        cdn_end: int,
    ) -> tuple[httpx.Response, dict[str, Any]]:
        client: httpx.AsyncClient = app.state.http_client
        cache_engine: CacheEngine = app.state.cache_engine

        cdn_url = cache_record.get("remote_cdn_url")
        expires_at = float(cache_record.get("cdn_expires_at") or 0)
        if not cdn_url or time.time() >= expires_at:
            cache_record = await cache_engine.resolve_torbox_cdn(
                info_hash,
                file_id=unit.get("active_file_id"),
                season=unit["season"] if unit.get("media_type") == "tv" else None,
                episode=unit["episode"] if unit.get("media_type") == "tv" else None,
            )
            cdn_url = str(cache_record["remote_cdn_url"])

        range_hdr = {"Range": f"bytes={cdn_start}-{cdn_end}"}
        req = client.build_request("GET", str(cdn_url), headers=range_hdr)
        resp = await client.send(req, stream=True)

        if resp.status_code in _REFRESH_STATUS_CODES:
            await resp.aclose()
            cache_record = await cache_engine.resolve_torbox_cdn(
                info_hash,
                file_id=unit.get("active_file_id"),
                season=unit["season"] if unit.get("media_type") == "tv" else None,
                episode=unit["episode"] if unit.get("media_type") == "tv" else None,
            )
            refreshed_url = str(cache_record["remote_cdn_url"])
            retry_req = client.build_request("GET", refreshed_url, headers=range_hdr)
            resp = await client.send(retry_req, stream=True)

        if resp.status_code not in (200, 206):
            status_code = resp.status_code
            await resp.aclose()
            raise HTTPException(
                status_code=502,
                detail=f"Upstream TorBox CDN returned HTTP {status_code}",
            )
        return resp, cache_record

    @app.api_route("/stream/{raw_key}", methods=["GET", "HEAD"])
    async def stream_media(raw_key: str, request: Request) -> Response:
        stream_key = _strip_stream_extension(raw_key)
        unit = await _fetch_unit(stream_key)
        if unit is None:
            raise HTTPException(status_code=404, detail=f"Unknown stream key: {stream_key}")

        cfg_obj: AppSettings = app.state.settings
        telemetry: FastPlayTelemetry = app.state.telemetry
        cache_engine: CacheEngine = app.state.cache_engine
        title = _display_title(unit)
        range_header = request.headers.get("range")

        # Path A: Local Disk Passthrough
        local_path = resolve_safe_local_video(
            unit.get("local_video_path"), [cfg_obj.movies_dir, cfg_obj.shows_dir]
        )
        if local_path is not None:
            total_size = local_path.stat().st_size
            try:
                byte_range = parse_range_header(range_header, total_size)
            except RangeNotSatisfiableError as exc:
                return Response(
                    status_code=416,
                    headers={
                        "Content-Range": f"bytes */{exc.total_size}",
                        "Accept-Ranges": "bytes",
                        "Access-Control-Allow-Origin": "*",
                    },
                )

            status_code = 206 if byte_range.is_partial else 200
            headers = {
                "Content-Type": guess_content_type(local_path.name),
                "Content-Length": str(byte_range.length),
                "Accept-Ranges": "bytes",
                "Access-Control-Allow-Origin": "*",
                "X-Fast-Play-Source": "LOCAL_DISK",
            }
            if byte_range.is_partial:
                headers["Content-Range"] = (
                    f"bytes {byte_range.start}-{byte_range.end}/{total_size}"
                )

            if request.method == "HEAD":
                return Response(status_code=status_code, headers=headers)

            request_id = telemetry.register_stream(
                stream_key=stream_key,
                media_unit_id=int(unit["id"]),
                title=title,
                info_hash=unit.get("active_info_hash"),
                source="LOCAL_DISK",
            )

            async def _local_gen() -> AsyncIterator[bytes]:
                remaining = byte_range.length
                try:
                    async with aiofiles.open(local_path, "rb") as fh:
                        await fh.seek(byte_range.start)
                        while remaining > 0:
                            chunk = await fh.read(min(_LOCAL_DISK_CHUNK_SIZE, remaining))
                            if not chunk:
                                break
                            remaining -= len(chunk)
                            telemetry.add_bytes(request_id, "local", len(chunk))
                            yield chunk
                finally:
                    telemetry.unregister_stream(request_id)

            return StreamingResponse(
                _local_gen(), status_code=status_code, headers=headers
            )

        # Path B: Content-Addressed Head/Tail Cache + TorBox CDN
        raw_hash = unit.get("active_info_hash")
        if not raw_hash:
            raise HTTPException(
                status_code=404, detail=f"No active stream assigned for {stream_key}"
            )
        try:
            info_hash = validate_info_hash(raw_hash)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        is_tv = unit.get("media_type") == "tv"
        season_arg = unit["season"] if is_tv else None
        episode_arg = unit["episode"] if is_tv else None
        cache_key = build_cache_key(
            info_hash,
            media_type="tv" if is_tv else "movie",
            season=season_arg,
            episode=episode_arg,
        )

        cache_row = await cache_engine.get_cache_record(cache_key)
        if (
            cache_row is None
            or int(cache_row.get("total_size") or 0) <= 0
            or not cache_row.get("remote_cdn_url")
        ):
            try:
                cache_row = await cache_engine.resolve_torbox_cdn(
                    info_hash,
                    file_id=unit.get("active_file_id"),
                    season=season_arg,
                    episode=episode_arg,
                )
            except Exception as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

        total_size = int(cache_row["total_size"])
        try:
            byte_range = parse_range_header(range_header, total_size)
        except RangeNotSatisfiableError as exc:
            return Response(
                status_code=416,
                headers={
                    "Content-Range": f"bytes */{exc.total_size}",
                    "Accept-Ranges": "bytes",
                    "Access-Control-Allow-Origin": "*",
                },
            )

        head_file = cache_engine.head_path(cache_key)
        tail_file = cache_engine.tail_path(cache_key)
        head_bytes = int(cache_row.get("head_bytes") or 0)
        tail_bytes = int(cache_row.get("tail_bytes") or 0)
        tail_start_byte = int(cache_row.get("tail_start_byte") or 0)

        has_head = (
            head_bytes > 0
            and head_file.is_file()
            and head_file.stat().st_size >= head_bytes
        )
        has_tail = (
            tail_bytes > 0
            and tail_file.is_file()
            and tail_file.stat().st_size >= tail_bytes
        )

        if not has_head and request.method == "GET":
            cache_engine.schedule_precache(
                info_hash,
                file_id=unit.get("active_file_id"),
                runtime_minutes=unit.get("eff_runtime"),
                season=season_arg,
                episode=episode_arg,
                active_hashes=telemetry.active_info_hashes() | {cache_key, info_hash},
            )

        plan = plan_stream_segments(
            byte_range,
            total_size=total_size,
            head_bytes=head_bytes,
            tail_start_byte=tail_start_byte,
            tail_bytes=tail_bytes,
            has_head=has_head,
            has_tail=has_tail,
        )

        status_code = 206 if byte_range.is_partial else 200
        headers = {
            "Content-Type": str(cache_row.get("content_type") or "video/x-matroska"),
            "Content-Length": str(byte_range.length),
            "Accept-Ranges": "bytes",
            "Access-Control-Allow-Origin": "*",
            "X-Fast-Play-Source": plan.source,
        }
        if byte_range.is_partial:
            headers["Content-Range"] = (
                f"bytes {byte_range.start}-{byte_range.end}/{total_size}"
            )

        if request.method == "HEAD":
            return Response(status_code=status_code, headers=headers)

        await cache_engine.touch_access(cache_key)

        preopened_cdn: httpx.Response | None = None
        if plan.source == "TORBOX_CDN":
            cdn_seg = plan.segments[0]
            try:
                preopened_cdn, cache_row = await _open_cdn_stream(
                    info_hash=info_hash,
                    unit=unit,
                    cache_record=cache_row,
                    cdn_start=cdn_seg.start,
                    cdn_end=cdn_seg.end,
                )
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(
                    status_code=502, detail=f"Failed to open TorBox CDN stream: {exc}"
                ) from exc

        request_id = telemetry.register_stream(
            stream_key=stream_key,
            media_unit_id=int(unit["id"]),
            title=title,
            info_hash=info_hash,
            source=plan.source,
            cache_key=cache_key,
        )

        async def _stream_gen() -> AsyncIterator[bytes]:
            nonlocal preopened_cdn, cache_row
            active_cdn_resp: httpx.Response | None = preopened_cdn
            preopened_cdn = None
            try:
                for seg in plan.segments:
                    if seg.kind in {"head", "tail"}:
                        disk_path = head_file if seg.kind == "head" else tail_file
                        remaining = seg.length
                        async with aiofiles.open(disk_path, "rb") as fh:
                            await fh.seek(seg.start)
                            while remaining > 0:
                                chunk = await fh.read(min(STREAM_CHUNK_SIZE, remaining))
                                if not chunk:
                                    break
                                remaining -= len(chunk)
                                telemetry.add_bytes(request_id, seg.kind, len(chunk))
                                yield chunk
                    elif seg.kind == "cdn":
                        if active_cdn_resp is None:
                            active_cdn_resp, cache_row = await _open_cdn_stream(
                                info_hash=info_hash,
                                unit=unit,
                                cache_record=cache_row,
                                cdn_start=seg.start,
                                cdn_end=seg.end,
                            )
                        remaining = seg.length
                        try:
                            async for chunk in active_cdn_resp.aiter_bytes():
                                if not chunk:
                                    continue
                                if len(chunk) > remaining:
                                    chunk = chunk[:remaining]
                                remaining -= len(chunk)
                                telemetry.add_bytes(request_id, "cdn", len(chunk))
                                yield chunk
                                if remaining <= 0:
                                    break
                        finally:
                            await active_cdn_resp.aclose()
                            active_cdn_resp = None
            finally:
                if active_cdn_resp is not None:
                    await active_cdn_resp.aclose()
                telemetry.unregister_stream(request_id)

        return StreamingResponse(
            _stream_gen(), status_code=status_code, headers=headers
        )

    return app
