"""Async Jellyfin REST API client for playback state and library refreshes."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx


def _parse_jf_timestamp(raw: str | None) -> float | None:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _safe_int(val: Any) -> int | None:
    try:
        return int(val) if val is not None else None
    except (TypeError, ValueError):
        return None


class JellyfinClient:
    """Async REST client for Jellyfin sessions, user watched history, and refreshes."""

    def __init__(
        self, http_client: httpx.AsyncClient, base_url: str, api_key: str
    ) -> None:
        self.http_client = http_client
        self.base_url = (base_url or "").strip().rstrip("/")
        self.api_key = (api_key or "").strip()

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.api_key)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f'MediaBrowser Token="{self.api_key}"'}

    async def check_health(self) -> bool:
        if not self.base_url:
            return False
        try:
            resp = await self.http_client.get(
                f"{self.base_url}/System/Info/Public",
                timeout=2.5,
            )
            return resp.status_code == 200
        except Exception:
            return False

    async def get_sessions(self) -> list[dict[str, Any]]:
        if not self.is_configured:
            return []
        try:
            resp = await self.http_client.get(
                f"{self.base_url}/Sessions",
                headers=self._headers(),
                timeout=4.0,
            )
            if resp.status_code != 200:
                return []
            sessions = resp.json()
            if not isinstance(sessions, list):
                return []
        except Exception:
            return []

        playing: list[dict[str, Any]] = []
        for sess in sessions:
            item = sess.get("NowPlayingItem")
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("Type") or "")
            if item_type not in ("Movie", "Episode"):
                continue
            providers = item.get("ProviderIds") or {}
            media_type = "tv" if item_type == "Episode" else "movie"
            playing.append(
                {
                    "media_type": media_type,
                    "tmdb_id": _safe_int(providers.get("Tmdb")),
                    "imdb_id": providers.get("Imdb"),
                    "season": _safe_int(item.get("ParentIndexNumber")) or 0,
                    "episode": _safe_int(item.get("IndexNumber")) or 0,
                    "title": item.get("SeriesName") or item.get("Name") or "",
                }
            )
        return playing

    async def get_users(self) -> list[dict[str, Any]]:
        if not self.is_configured:
            return []
        try:
            resp = await self.http_client.get(
                f"{self.base_url}/Users",
                headers=self._headers(),
                timeout=4.0,
            )
            if resp.status_code != 200:
                return []
            data = resp.json()
            return data if isinstance(data, list) else []
        except Exception:
            return []

    async def get_played_items(self, user_id: str) -> list[dict[str, Any]]:
        if not self.is_configured or not user_id:
            return []
        try:
            resp = await self.http_client.get(
                f"{self.base_url}/Users/{user_id}/Items",
                headers=self._headers(),
                params={
                    "Recursive": "true",
                    "IncludeItemTypes": "Movie,Episode",
                    "Fields": "ProviderIds,UserData",
                    "Filters": "IsPlayed",
                },
                timeout=8.0,
            )
            if resp.status_code != 200:
                return []
            items = resp.json().get("Items") or []
        except Exception:
            return []

        results: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("Type") or "")
            if item_type not in ("Movie", "Episode"):
                continue
            providers = item.get("ProviderIds") or {}
            udata = item.get("UserData") or {}
            media_type = "tv" if item_type == "Episode" else "movie"
            results.append(
                {
                    "media_type": media_type,
                    "tmdb_id": _safe_int(providers.get("Tmdb")),
                    "imdb_id": providers.get("Imdb"),
                    "season": _safe_int(item.get("ParentIndexNumber")) or 0,
                    "episode": _safe_int(item.get("IndexNumber")) or 0,
                    "played": bool(udata.get("Played")),
                    "last_played_at": _parse_jf_timestamp(udata.get("LastPlayedDate")),
                }
            )
        return results

    async def trigger_library_refresh(self) -> bool:
        if not self.is_configured:
            return False
        try:
            resp = await self.http_client.post(
                f"{self.base_url}/Library/Refresh",
                headers=self._headers(),
                timeout=5.0,
            )
            return resp.status_code in (200, 204)
        except Exception:
            return False
