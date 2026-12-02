"""Activity feed: downloads, Fast-Play live telemetry, airing queue, and automation events."""

from __future__ import annotations

import json
from typing import Any

import httpx
from fastapi import APIRouter, Request

from watchhub.config import AppSettings
from watchhub.core.services.automation import AutomationService
from watchhub.core.services.downloader import DownloadManager
from watchhub.db.database import Database

router = APIRouter(prefix="/api", tags=["activity"])


@router.get("/activity")
async def get_activity(request: Request) -> dict[str, Any]:
    db: Database = request.app.state.db
    settings: AppSettings = request.app.state.settings
    http_client: httpx.AsyncClient = request.app.state.http_client
    dm: DownloadManager = request.app.state.download_manager
    automation: AutomationService = request.app.state.automation

    downloads = [t.model_dump() for t in await dm.list_downloads(active_only=False)]

    fastplay_status: dict[str, Any] = {
        "online": False,
        "active_streams": [],
        "cache_used_gb": 0.0,
        "cache_quota_gb": 80.0,
        "cached_count": 0,
    }
    fp_base = settings.fast_play_internal_url.strip().rstrip("/")
    if fp_base:
        try:
            resp = await http_client.get(f"{fp_base}/status", timeout=2.0)
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, dict):
                    fastplay_status = {"online": True, **payload}
        except Exception:
            pass

    airing = await automation.get_airing_queue()

    event_rows = await db.fetchall(
        "SELECT * FROM activity_events ORDER BY created_at DESC LIMIT 50"
    )
    events: list[dict[str, Any]] = []
    for r in event_rows:
        try:
            meta = json.loads(str(r["metadata_json"] or "{}"))
        except json.JSONDecodeError:
            meta = {}
        events.append(
            {
                "id": int(r["id"]),
                "category": r["category"],
                "action": r["action"],
                "title": r["title"],
                "detail": r["detail"],
                "metadata": meta,
                "created_at": float(r["created_at"]),
            }
        )

    return {
        "downloads": downloads,
        "fastplay": fastplay_status,
        "airing": airing,
        "events": events,
    }
