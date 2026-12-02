"""Download queue, cancel, and local-video deletion routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from watchhub.core.services.downloader import (
    DownloadAlreadyCompletedError,
    DownloadConflictError,
    DownloadManager,
    DownloadNotFoundError,
    NoActiveStreamError,
)
from watchhub.core.services.fetcher import MediaFetcherService
from watchhub.core.services.tmdb import TMDBClient, ensure_media_unit, upsert_media_item
from watchhub.db.database import Database
from watchhub.db.models import StreamCandidate

router = APIRouter(prefix="/api", tags=["downloads"])


class DownloadStartRequest(BaseModel):
    media_unit_id: int | None = None
    media_type: str | None = None
    tmdb_id: int | None = None
    season: int = 0
    episode: int = 0
    candidate: StreamCandidate | None = None


@router.get("/downloads")
async def list_downloads(
    request: Request,
    active_only: bool = Query(False),
) -> dict[str, Any]:
    dm: DownloadManager = request.app.state.download_manager
    tasks = await dm.list_downloads(active_only=active_only)
    return {"items": [t.model_dump() for t in tasks], "total": len(tasks)}


@router.post("/downloads/start")
async def start_download(body: DownloadStartRequest, request: Request) -> dict[str, Any]:
    db: Database = request.app.state.db
    tmdb: TMDBClient = request.app.state.tmdb_client
    fetcher: MediaFetcherService = request.app.state.fetcher
    dm: DownloadManager = request.app.state.download_manager

    unit_id = body.media_unit_id
    if unit_id is None:
        if body.media_type not in ("movie", "tv") or not body.tmdb_id:
            raise HTTPException(
                status_code=400,
                detail="Provide media_unit_id or (media_type, tmdb_id)",
            )
        row = await db.fetchone(
            "SELECT * FROM media_items WHERE media_type = ? AND tmdb_id = ?",
            (body.media_type, int(body.tmdb_id)),
        )
        if row is None or not row["imdb_id"]:
            details = (
                await tmdb.get_tv_details(int(body.tmdb_id))
                if body.media_type == "tv"
                else await tmdb.get_movie_details(int(body.tmdb_id))
            )
            item_id = await upsert_media_item(db, details)
            row = await db.fetchone("SELECT * FROM media_items WHERE id = ?", (item_id,))
        assert row is not None
        unit = await ensure_media_unit(
            db,
            media_item_id=int(row["id"]),
            media_type=body.media_type,
            tmdb_id=int(body.tmdb_id),
            season=0 if body.media_type == "movie" else int(body.season),
            episode=0 if body.media_type == "movie" else int(body.episode),
            runtime_minutes=row["runtime_minutes"],
        )
        unit_id = int(unit["id"])

    # Honor Make Primary when candidate is omitted; auto-pick ONLY if no primary exists yet
    if body.candidate is None:
        u_row = await db.fetchone(
            "SELECT active_info_hash FROM media_units WHERE id = ?", (unit_id,)
        )
        if u_row is None:
            raise HTTPException(status_code=404, detail="Media unit not found")
        if not u_row["active_info_hash"]:
            await fetcher.fetch_best_for_unit(unit_id, respect_manual_override=False)

    try:
        task = await dm.start_download(unit_id, candidate=body.candidate)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DownloadConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except NoActiveStreamError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"ok": True, "download": task.model_dump()}


@router.post("/downloads/{download_id}/cancel")
async def cancel_download(download_id: str, request: Request) -> dict[str, Any]:
    dm: DownloadManager = request.app.state.download_manager
    try:
        task = await dm.cancel_download(download_id)
    except DownloadNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DownloadAlreadyCompletedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True, "download": task.model_dump()}


@router.delete("/media/local-video/{media_unit_id}")
async def delete_local_video(media_unit_id: int, request: Request) -> dict[str, Any]:
    dm: DownloadManager = request.app.state.download_manager
    try:
        deleted = await dm.delete_local_video(int(media_unit_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "deleted": deleted, "media_unit_id": int(media_unit_id)}
