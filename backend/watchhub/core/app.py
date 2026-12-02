"""FastAPI core server (:3000) wiring services, routes, workers, and static SPA."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.routes import activity, downloads, library, settings as settings_routes, streams
from watchhub.core.services.automation import AutomationService
from watchhub.core.services.date_sync import DateSyncService
from watchhub.core.services.downloader import DownloadManager, DownloadRunner
from watchhub.core.services.fetcher import MediaFetcherService
from watchhub.core.services.jellyfin import JellyfinClient
from watchhub.core.services.letterboxd import LetterboxdSyncService
from watchhub.core.services.log_store import StructuredLogStore
from watchhub.core.services.scrapers import StreamScraper
from watchhub.core.services.strm_manager import StrmManager
from watchhub.core.services.tmdb import TMDBClient
from watchhub.core.services.torbox import TorBoxClient
from watchhub.db.database import Database
from watchhub.db.migrations import run_migrations


def _default_static_dir() -> Path | None:
    candidate = Path(__file__).resolve().parents[3] / "frontend" / "dist"
    if candidate.is_dir() and (candidate / "index.html").is_file():
        return candidate
    docker_candidate = Path("/app/frontend/dist")
    if docker_candidate.is_dir() and (docker_candidate / "index.html").is_file():
        return docker_candidate
    return None


def create_core_app(
    settings: AppSettings | None = None,
    *,
    http_client: httpx.AsyncClient | None = None,
    enable_background_workers: bool = True,
    download_runner: DownloadRunner | None = None,
    static_dir: Path | None = None,
) -> FastAPI:
    """Create the Watch Core FastAPI ASGI application."""
    cfg = settings or AppSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(cfg.db_path)
        await db.connect()
        await run_migrations(db)

        settings_repo = SettingsRepository(db)
        log_store = StructuredLogStore(
            cfg.logs_dir,
            extra_secrets=(cfg.tmdb_api_key, cfg.torbox_api_key, cfg.jellyfin_api_key),
        )
        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=15.0, pool=10.0),
            follow_redirects=True,
        )

        tmdb_client = TMDBClient(client, cfg.tmdb_api_key, db=db)
        scraper = StreamScraper(client)
        torbox_client = TorBoxClient(client, cfg.torbox_api_key)
        strm_manager = StrmManager(
            cfg.movies_dir, cfg.shows_dir, cfg.fast_play_public_host
        )
        jellyfin_client = JellyfinClient(
            client, cfg.jellyfin_url, cfg.jellyfin_api_key
        )
        date_sync = DateSyncService(
            movies_dir=cfg.movies_dir,
            shows_dir=cfg.shows_dir,
            jellyfin_data_dir=cfg.jellyfin_data_dir,
            settings_repo=settings_repo,
            jellyfin_client=jellyfin_client,
            log_store=log_store,
        )
        download_manager = DownloadManager(
            db=db,
            settings=cfg,
            torbox_client=torbox_client,
            strm_manager=strm_manager,
            http_client=client,
            log_store=log_store,
            runner=download_runner,
        )
        letterboxd = LetterboxdSyncService(
            db=db,
            http_client=client,
            tmdb_client=tmdb_client,
            strm_manager=strm_manager,
            settings_repo=settings_repo,
            settings=cfg,
            log_store=log_store,
            date_sync=date_sync,
        )
        fetcher = MediaFetcherService(
            db=db,
            settings=cfg,
            settings_repo=settings_repo,
            tmdb_client=tmdb_client,
            scraper=scraper,
            torbox_client=torbox_client,
            strm_manager=strm_manager,
            http_client=client,
            log_store=log_store,
            date_sync=date_sync,
        )
        automation = AutomationService(
            db=db,
            settings=cfg,
            settings_repo=settings_repo,
            tmdb_client=tmdb_client,
            fetcher=fetcher,
            download_manager=download_manager,
            jellyfin_client=jellyfin_client,
            http_client=client,
            log_store=log_store,
            date_sync=date_sync,
        )

        bg_tasks: set[asyncio.Task[Any]] = set()
        app.state.settings = cfg
        app.state.db = db
        app.state.settings_repo = settings_repo
        app.state.log_store = log_store
        app.state.http_client = client
        app.state.tmdb_client = tmdb_client
        app.state.scraper = scraper
        app.state.torbox_client = torbox_client
        app.state.strm_manager = strm_manager
        app.state.jellyfin_client = jellyfin_client
        app.state.date_sync = date_sync
        app.state.download_manager = download_manager
        app.state.letterboxd = letterboxd
        app.state.fetcher = fetcher
        app.state.automation = automation
        app.state.bg_tasks = bg_tasks

        worker_tasks: list[asyncio.Task[None]] = []
        if enable_background_workers:

            async def _playback_loop() -> None:
                while True:
                    await asyncio.sleep(45.0)
                    try:
                        await automation.check_active_playback()
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        log_store.log(
                            "automation",
                            "ERROR",
                            "Playback monitor failed",
                            {"error": str(exc)},
                        )

            async def _sync_loop() -> None:
                last_run = 0.0
                while True:
                    await asyncio.sleep(15.0)
                    try:
                        lb_cfg = await settings_repo.get_section("letterboxd")
                        interval_sec = max(
                            300.0, float(lb_cfg.get("sync_interval_minutes", 60)) * 60.0
                        )
                        if (time.time() - last_run) >= interval_sec:
                            last_run = time.time()
                            await letterboxd.sync_once()
                            await fetcher.sync_watchlist_streams()
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        log_store.log(
                            "letterboxd",
                            "ERROR",
                            "Periodic sync loop failed",
                            {"error": str(exc)},
                        )

            async def _janitor_and_airing_loop() -> None:
                last_janitor = 0.0
                last_airing_refresh = 0.0
                while True:
                    await asyncio.sleep(300.0)
                    now = time.time()
                    try:
                        if (now - last_airing_refresh) >= 6 * 3600.0:
                            last_airing_refresh = now
                            await automation.refresh_airing_queue()
                        await automation.process_due_airing()
                        if (now - last_janitor) >= 6 * 3600.0:
                            last_janitor = now
                            await automation.run_janitor(force=False)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        log_store.log(
                            "automation",
                            "ERROR",
                            "Janitor/airing loop failed",
                            {"error": str(exc)},
                        )

            worker_tasks.extend(
                [
                    asyncio.create_task(_playback_loop()),
                    asyncio.create_task(_sync_loop()),
                    asyncio.create_task(_janitor_and_airing_loop()),
                ]
            )

        try:
            yield
        finally:
            for wt in worker_tasks:
                wt.cancel()
            if worker_tasks:
                await asyncio.gather(*worker_tasks, return_exceptions=True)
            for bt in list(bg_tasks):
                bt.cancel()
            if bg_tasks:
                await asyncio.gather(*bg_tasks, return_exceptions=True)
            await download_manager.shutdown()
            await date_sync.shutdown()
            if owns_client:
                await client.aclose()
            log_store.close()
            await db.close()

    app = FastAPI(title="Watch Hub Core", lifespan=lifespan)

    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        client: httpx.AsyncClient = request.app.state.http_client
        jf: JellyfinClient = request.app.state.jellyfin_client
        fp_ok = False
        fp_base = cfg.fast_play_internal_url.strip().rstrip("/")
        if fp_base:
            try:
                resp = await client.get(f"{fp_base}/health", timeout=2.0)
                fp_ok = resp.status_code == 200
            except Exception:
                fp_ok = False
        jf_ok = await jf.check_health()
        return {"status": "ok", "fastplay_ok": fp_ok, "jellyfin_ok": jf_ok}

    app.include_router(library.router)
    app.include_router(streams.router)
    app.include_router(downloads.router)
    app.include_router(activity.router)
    app.include_router(settings_routes.router)

    dist = static_dir or _default_static_dir()
    if dist is not None and dist.is_dir():
        assets_dir = dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> Any:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            if full_path:
                candidate = (dist / full_path).resolve(strict=False)
                if candidate.is_file() and candidate.is_relative_to(
                    dist.resolve(strict=False)
                ):
                    return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app
