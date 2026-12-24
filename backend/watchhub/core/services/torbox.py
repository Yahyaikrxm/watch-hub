"""Async TorBox v1 REST API client (zero WebDAV credential URLs)."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

import httpx

from watchhub.fastplay.cache_engine import (
    _pick_video_file_from_torrent,
    validate_info_hash,
)

TORBOX_API_BASE = "https://api.torbox.app/v1/api"


class TorBoxClient:
    """Async TorBox v1 client for instant cache checks, magnet addition, and CDN links."""

    def __init__(self, http_client: httpx.AsyncClient, api_key: str) -> None:
        self.http_client = http_client
        self.api_key = (api_key or "").strip()

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise RuntimeError("TORBOX_API_KEY is not configured")
        return {"Authorization": f"Bearer {self.api_key}"}

    async def check_cached(self, hashes: list[str]) -> set[str]:
        """Return subset of info_hashes currently cached on TorBox."""
        if not hashes or not self.api_key:
            return set()

        valid_hashes: list[str] = []
        seen: set[str] = set()
        for raw in hashes:
            try:
                clean = validate_info_hash(raw)
            except ValueError:
                continue
            if clean not in seen:
                seen.add(clean)
                valid_hashes.append(clean)

        cached: set[str] = set()
        chunk_size = 50
        for idx in range(0, len(valid_hashes), chunk_size):
            chunk = valid_hashes[idx : idx + chunk_size]
            try:
                resp = await self.http_client.get(
                    f"{TORBOX_API_BASE}/torrents/checkcached",
                    headers=self._headers(),
                    params={"hash": ",".join(chunk), "format": "object"},
                    timeout=12.0,
                )
                if resp.status_code != 200:
                    continue
                data = resp.json().get("data")
                if isinstance(data, dict):
                    for key, val in data.items():
                        if val:
                            cached.add(str(key).strip().lower())
                elif isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict) and item.get("hash"):
                            cached.add(str(item["hash"]).strip().lower())
            except Exception:
                continue
        return cached

    async def get_my_torrents(self, *, bypass_cache: bool = True) -> list[dict[str, Any]]:
        """Retrieve user's active torrents from TorBox mylist."""
        if not self.api_key:
            return []
        resp = await self.http_client.get(
            f"{TORBOX_API_BASE}/torrents/mylist",
            headers=self._headers(),
            params={"bypass_cache": "true" if bypass_cache else "false"},
            timeout=15.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data")
        return data if isinstance(data, list) else []

    async def delete_torrent(self, torrent_id: int) -> bool:
        """Delete a torrent from TorBox account."""
        if not self.api_key:
            return False
        try:
            resp = await self.http_client.post(
                f"{TORBOX_API_BASE}/torrents/controltorrent",
                headers=self._headers(),
                json={"torrent_id": int(torrent_id), "operation": "delete"},
                timeout=10.0,
            )
            return resp.status_code == 200
        except Exception:
            return False

    async def add_torrent(
        self, info_hash: str, *, name: str = "", only_if_cached: bool = True
    ) -> dict[str, Any] | None:
        """Add magnet hash to TorBox; deletes and returns None if uncached when only_if_cached=True."""
        clean_hash = validate_info_hash(info_hash)
        headers = self._headers()
        magnet = f"magnet:?xt=urn:btih:{clean_hash}"
        if name:
            magnet += f"&dn={quote(name)}"

        form_data: dict[str, str] = {
            "magnet": magnet,
            "seed": "1",
            "allow_zip": "false",
            "add_only_if_cached": "true" if only_if_cached else "false",
        }
        if name:
            form_data["name"] = name

        for attempt in range(3):
            resp = await self.http_client.post(
                f"{TORBOX_API_BASE}/torrents/createtorrent",
                headers=headers,
                data=form_data,
                timeout=20.0,
            )
            if resp.status_code == 429 and attempt < 2:
                retry_after = float(resp.headers.get("Retry-After", "1.5"))
                await asyncio.sleep(min(retry_after, 5.0))
                continue
            if resp.status_code not in (200, 201):
                resp.raise_for_status()

            payload = resp.json()
            detail = str(payload.get("detail") or "")
            data = payload.get("data") or {}
            torrent_id = data.get("torrent_id")
            detail_lower = detail.lower()

            if only_if_cached and (
                "cached" not in detail_lower and "already" not in detail_lower
            ):
                if torrent_id is not None:
                    await self.delete_torrent(int(torrent_id))
                return None

            return {
                "torrent_id": int(torrent_id) if torrent_id is not None else None,
                "info_hash": clean_hash,
                "name": name,
                "detail": detail,
            }
        return None

    async def resolve_episode_file(
        self,
        info_hash: str,
        *,
        season: int,
        episode: int,
    ) -> dict[str, Any] | None:
        """Verify that info_hash on TorBox contains a video file matching (season, episode)."""
        clean_hash = validate_info_hash(info_hash)
        if not self.api_key:
            return None

        torrents = await self.get_my_torrents(bypass_cache=True)
        matched = next(
            (t for t in torrents if (t.get("hash") or "").strip().lower() == clean_hash),
            None,
        )
        if matched is None:
            return None

        vf = _pick_video_file_from_torrent(
            matched, file_id=None, season=season, episode=episode
        )
        if vf is None:
            return None

        return {
            "file_id": int(vf["id"]),
            "file_name": str(vf.get("short_name") or vf.get("name") or ""),
            "size_bytes": int(vf.get("size") or 0),
        }

    async def request_download_link(
        self,
        info_hash: str,
        *,
        file_id: int | None = None,
        season: int | None = None,
        episode: int | None = None,
    ) -> dict[str, Any]:
        """Resolve an ephemeral CDN download URL + file metadata for info_hash."""
        clean_hash = validate_info_hash(info_hash)
        if not self.api_key:
            raise RuntimeError("TORBOX_API_KEY is not configured")

        torrents = await self.get_my_torrents(bypass_cache=True)
        matched = next(
            (t for t in torrents if (t.get("hash") or "").strip().lower() == clean_hash),
            None,
        )
        if matched is None:
            added = await self.add_torrent(clean_hash, only_if_cached=True)
            if added is None:
                raise LookupError(f"Torrent {clean_hash} is not cached on TorBox")
            torrents = await self.get_my_torrents(bypass_cache=True)
            matched = next(
                (t for t in torrents if (t.get("hash") or "").strip().lower() == clean_hash),
                None,
            )

        if matched is None:
            raise LookupError(f"Torrent {clean_hash} unavailable in TorBox library")

        vf = _pick_video_file_from_torrent(
            matched, file_id=file_id, season=season, episode=episode
        )
        if vf is None:
            raise LookupError(f"No matching video file inside torrent {clean_hash}")

        torrent_id = int(matched["id"])
        resolved_file_id = int(vf["id"])
        file_name = str(vf.get("short_name") or vf.get("name") or "video.mkv")
        size_bytes = int(vf.get("size") or 0)

        resp = await self.http_client.get(
            f"{TORBOX_API_BASE}/torrents/requestdl",
            params={
                "token": self.api_key,
                "torrent_id": torrent_id,
                "file_id": resolved_file_id,
                "zip_link": "false",
            },
            timeout=12.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        cdn_url = str(payload.get("data") or "").strip()
        if not payload.get("success") or not cdn_url:
            raise RuntimeError(f"TorBox requestdl returned no URL for {clean_hash}")

        return {
            "cdn_url": cdn_url,
            "file_id": resolved_file_id,
            "file_name": file_name,
            "size_bytes": size_bytes,
            "torrent_id": torrent_id,
        }
