"""Stream discovery, Make Primary selection, and orthogonal Watchlist add/remove routes."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from watchhub.config import AppSettings
from watchhub.core.services.date_sync import DateSyncService
from watchhub.core.services.fetcher import MediaFetcherService
from watchhub.core.services.letterboxd import ExclusionRepository
from watchhub.core.services.strm_manager import StrmManager, notify_fastplay_invalidate
from watchhub.core.services.tmdb import TMDBClient, ensure_media_unit, upsert_media_item
from watchhub.db.database import Database
from watchhub.db.models import StreamCandidate

router = APIRouter(prefix="/api", tags=["streams"])


class SelectStreamRequest(BaseModel):
    media_type: str
    tmdb_id: int
    season: int = 0
    episode: int = 0
    candidate: StreamCandidate


class WatchlistMutationRequest(BaseModel):
    media_type: str
    tmdb_id: int


async def _ensure_item_row(
    db: Database, tmdb: TMDBClient, media_type: str, tmdb_id: int
) -> dict[str, Any]:
    row = await db.fetchone(
        "SELECT * FROM media_items WHERE media_type = ? AND tmdb_id = ?",
        (media_type, int(tmdb_id)),
    )
    if row is not None and row["imdb_id"]:
        return dict(row)

    details = (
        await tmdb.get_tv_details(int(tmdb_id))
        if media_type == "tv"
        else await tmdb.get_movie_details(int(tmdb_id))
    )
    item_id = await upsert_media_item(db, details)
    refreshed = await db.fetchone("SELECT * FROM media_items WHERE id = ?", (item_id,))
    assert refreshed is not None
    return dict(refreshed)


@router.get("/streams")
async def list_streams(
    request: Request,
    media_type: str = Query(..., pattern="^(movie|tv)$"),
    tmdb_id: int = Query(..., ge=1),
    season: int = Query(0, ge=0),
    episode: int = Query(0, ge=0),
    include_rejected: bool = Query(False),
) -> dict[str, Any]:
    fetcher: MediaFetcherService = request.app.state.fetcher
    candidates = await fetcher.fetch_streams_for_unit(
        media_type,
        int(tmdb_id),
        season=int(season),
        episode=int(episode),
        include_rejected=include_rejected,
    )
    return {
        "items": [c.model_dump() for c in candidates],
        "total": len(candidates),
    }


@router.post("/streams/select")
async def select_primary_stream(
    body: SelectStreamRequest, request: Request
) -> dict[str, Any]:
    if body.media_type not in ("movie", "tv"):
        raise HTTPException(status_code=400, detail="media_type must be 'movie' or 'tv'")

    db: Database = request.app.state.db
    tmdb: TMDBClient = request.app.state.tmdb_client
    fetcher: MediaFetcherService = request.app.state.fetcher

    item = await _ensure_item_row(db, tmdb, body.media_type, body.tmdb_id)
    unit = await ensure_media_unit(
        db,
        media_item_id=int(item["id"]),
        media_type=body.media_type,
        tmdb_id=body.tmdb_id,
        season=0 if body.media_type == "movie" else int(body.season),
        episode=0 if body.media_type == "movie" else int(body.episode),
        runtime_minutes=item.get("runtime_minutes"),
    )
    updated_unit = await fetcher.select_and_install_stream(
        int(unit["id"]), body.candidate, manual_override=True
    )
    return {"ok": True, "unit": updated_unit}


@router.post("/watchlist/add")
async def add_to_watchlist(
    body: WatchlistMutationRequest, request: Request
) -> dict[str, Any]:
    if body.media_type not in ("movie", "tv"):
        raise HTTPException(status_code=400, detail="media_type must be 'movie' or 'tv'")

    db: Database = request.app.state.db
    tmdb: TMDBClient = request.app.state.tmdb_client
    fetcher: MediaFetcherService = request.app.state.fetcher
    exclusions = ExclusionRepository(db)

    existing = await db.fetchone(
        "SELECT * FROM media_items WHERE media_type = ? AND tmdb_id = ?",
        (body.media_type, int(body.tmdb_id)),
    )
    details = (
        await tmdb.get_tv_details(int(body.tmdb_id))
        if body.media_type == "tv"
        else await tmdb.get_movie_details(int(body.tmdb_id))
    )
    await exclusions.remove_exclusion(
        body.media_type,
        tmdb_id=int(body.tmdb_id),
        imdb_id=details.get("imdb_id"),
        title=str(details.get("title") or ""),
    )

    prev_source = existing["watchlist_source"] if existing is not None else None
    new_source = (
        "both"
        if existing is not None
        and int(existing["in_watchlist"]) == 1
        and prev_source in ("letterboxd", "both")
        else "manual"
    )
    item_id = await upsert_media_item(
        db,
        details,
        in_watchlist=True,
        watchlist_source=new_source,
    )

    async def _run_bg(coro: Any) -> None:
        try:
            await coro
        except Exception:
            pass

    if body.media_type == "movie":
        unit = await ensure_media_unit(
            db,
            media_item_id=item_id,
            media_type="movie",
            tmdb_id=int(body.tmdb_id),
            runtime_minutes=details.get("runtime_minutes"),
        )
        if not unit["active_info_hash"]:
            task = asyncio.create_task(_run_bg(fetcher.fetch_best_for_unit(int(unit["id"]))))
            bg_tasks: set[asyncio.Task[Any]] = request.app.state.bg_tasks
            bg_tasks.add(task)
            task.add_done_callback(bg_tasks.discard)
    else:
        task = asyncio.create_task(_run_bg(fetcher.sync_watchlist_streams()))
        bg_tasks = request.app.state.bg_tasks
        bg_tasks.add(task)
        task.add_done_callback(bg_tasks.discard)

    return {
        "ok": True,
        "media_item_id": item_id,
        "in_watchlist": True,
        "watchlist_source": new_source,
    }


@router.post("/watchlist/remove")
async def remove_from_watchlist(
    body: WatchlistMutationRequest, request: Request
) -> dict[str, Any]:
    if body.media_type not in ("movie", "tv"):
        raise HTTPException(status_code=400, detail="media_type must be 'movie' or 'tv'")

    db: Database = request.app.state.db
    strm_manager: StrmManager = request.app.state.strm_manager
    settings: AppSettings = request.app.state.settings
    http_client: httpx.AsyncClient = request.app.state.http_client
    date_sync: DateSyncService = request.app.state.date_sync
    exclusions = ExclusionRepository(db)

    row = await db.fetchone(
        "SELECT * FROM media_items WHERE media_type = ? AND tmdb_id = ?",
        (body.media_type, int(body.tmdb_id)),
    )
    if row is None:
        return {"ok": True, "in_watchlist": False, "preserved_local_videos": 0}

    item_id = int(row["id"])
    await exclusions.add_exclusion(
        body.media_type,
        tmdb_id=int(row["tmdb_id"]),
        imdb_id=row["imdb_id"],
        title=str(row["title"]),
        year=row["year"],
    )

    now = time.time()
    await db.execute(
        """
        UPDATE media_items
        SET in_watchlist = 0,
            watchlist_source = NULL,
            letterboxd_users = '[]',
            updated_at = ?
        WHERE id = ?
        """,
        (now, item_id),
    )

    units = await db.fetchall(
        "SELECT id, stream_key, strm_path, local_video_path FROM media_units WHERE media_item_id = ?",
        (item_id,),
    )
    preserved_local = 0
    strm_removed = False
    for u in units:
        if u["local_video_path"]:
            preserved_local += 1
            continue
        if u["strm_path"]:
            strm_manager.remove_strm(u["strm_path"])
            strm_removed = True
        await db.execute(
            "UPDATE media_units SET strm_path = NULL, strm_hidden = 0, updated_at = ? WHERE id = ?",
            (now, int(u["id"])),
        )
        await notify_fastplay_invalidate(
            http_client, settings.fast_play_internal_url, str(u["stream_key"])
        )

    if strm_removed:
        date_sync.schedule_sync()

    return {
        "ok": True,
        "in_watchlist": False,
        "preserved_local_videos": preserved_local,
    }
