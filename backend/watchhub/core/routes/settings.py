"""Settings, manual sync triggers, and race-free structured logs routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.services.automation import AutomationService
from watchhub.core.services.date_sync import DateSyncService
from watchhub.core.services.fetcher import MediaFetcherService
from watchhub.core.services.letterboxd import LetterboxdSyncService
from watchhub.core.services.log_store import StructuredLogStore

router = APIRouter(prefix="/api", tags=["settings"])


@router.get("/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    settings_repo: SettingsRepository = request.app.state.settings_repo
    settings: AppSettings = request.app.state.settings
    return {
        "settings": await settings_repo.get_all(),
        "secrets": settings.redacted_secret_status(),
        "fast_play_public_host": settings.fast_play_public_host,
    }


@router.patch("/settings/{section}")
async def patch_settings(
    section: str, updates: dict[str, Any], request: Request
) -> dict[str, Any]:
    settings_repo: SettingsRepository = request.app.state.settings_repo
    try:
        updated = await settings_repo.patch_section(section, updates)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "section": section, "settings": updated}


@router.post("/sync/trigger/{target}")
async def trigger_sync(target: str, request: Request) -> dict[str, Any]:
    letterboxd: LetterboxdSyncService = request.app.state.letterboxd
    fetcher: MediaFetcherService = request.app.state.fetcher
    automation: AutomationService = request.app.state.automation
    date_sync: DateSyncService = request.app.state.date_sync

    if target == "letterboxd":
        result = await letterboxd.sync_once()
    elif target == "fetcher":
        result = await fetcher.sync_watchlist_streams()
    elif target == "janitor":
        result = await automation.run_janitor(force=True)
    elif target == "airing":
        refreshed = await automation.refresh_airing_queue()
        processed = await automation.process_due_airing()
        result = {"refresh": refreshed, "processed": processed}
    elif target == "datesync":
        result = await date_sync.sync_now()
    elif target == "playback":
        result = await automation.check_active_playback()
    else:
        raise HTTPException(status_code=404, detail=f"Unknown sync target: {target}")

    return {"ok": True, "target": target, "result": result}


@router.get("/logs")
async def get_logs(
    request: Request,
    subsystem: str = Query("all"),
    limit: int = Query(200, ge=1, le=500),
    level: str | None = Query(None),
) -> dict[str, Any]:
    log_store: StructuredLogStore = request.app.state.log_store
    entries = log_store.read_entries(subsystem=subsystem, limit=limit, level=level)
    return {
        "subsystem": subsystem,
        "entries": [e.model_dump() for e in entries],
        "total": len(entries),
    }
