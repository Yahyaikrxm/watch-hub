"""Content-addressed head+tail cache engine and LRU quota manager for Fast-Play."""

from __future__ import annotations

import asyncio
import mimetypes
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

import httpx

from watchhub.config import SettingsRepository
from watchhub.core.services.log_store import StructuredLogStore
from watchhub.db.database import Database

HASH_RE = re.compile(r"^[0-9a-fA-F]{40,64}$")
VIDEO_EXTENSIONS = (".mkv", ".mp4", ".avi", ".m4v", ".ts", ".webm")
TORBOX_API_BASE = "https://api.torbox.app/v1/api"
STREAM_CHUNK_SIZE = 256 * 1024
DEFAULT_CDN_TTL_SECONDS = 1800.0


def validate_info_hash(info_hash: str) -> str:
    """Normalize and validate an info_hash against path traversal."""
    cleaned = (info_hash or "").strip().lower()
    if not HASH_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid info_hash: {info_hash!r}")
    return cleaned


def guess_content_type(filename: str | None) -> str:
    """Determine MIME content-type for video streaming."""
    name = (filename or "").lower()
    if name.endswith((".mp4", ".m4v")):
        return "video/mp4"
    if name.endswith(".avi"):
        return "video/x-msvideo"
    if name.endswith(".ts"):
        return "video/mp2t"
    if name.endswith(".webm"):
        return "video/webm"
    if name.endswith(".mkv"):
        return "video/x-matroska"
    guessed, _ = mimetypes.guess_type(name)
    if guessed and guessed.startswith("video/"):
        return guessed
    return "video/x-matroska"


def compute_head_tail_sizes(
    total_size: int,
    runtime_minutes: int | None,
    fp_settings: dict[str, Any],
) -> tuple[int, int, int]:
    """Compute non-overlapping (head_bytes, tail_bytes, tail_start_byte)."""
    if total_size <= 0:
        return (0, 0, 0)

    head_seconds = float(fp_settings.get("head_seconds", 30))
    safety_margin = float(fp_settings.get("safety_margin", 1.25))
    min_head_bytes = int(float(fp_settings.get("min_head_mb", 50)) * 1024 * 1024)
    max_head_bytes = int(float(fp_settings.get("max_head_mb", 250)) * 1024 * 1024)
    tail_cap_bytes = int(float(fp_settings.get("tail_mb", 5)) * 1024 * 1024)

    est_duration = max(600, int(runtime_minutes or 100) * 60)
    target_head = int((total_size / est_duration) * head_seconds * safety_margin)
    clamped_head = max(min_head_bytes, min(max_head_bytes, target_head))
    head_bytes = min(total_size, clamped_head)

    remaining = max(0, total_size - head_bytes)
    tail_bytes = min(tail_cap_bytes, remaining)
    tail_start_byte = total_size - tail_bytes if tail_bytes > 0 else total_size
    return (head_bytes, tail_bytes, tail_start_byte)


def _pick_video_file_from_torrent(
    torrent: dict[str, Any],
    *,
    file_id: int | None = None,
    season: int | None = None,
    episode: int | None = None,
) -> dict[str, Any] | None:
    files = torrent.get("files") or []
    if not files:
        return None

    if file_id is not None:
        for f in files:
            if f.get("id") == file_id:
                return f

    vids = []
    for f in files:
        fname = (f.get("short_name") or f.get("name") or "").lower()
        if "sample" in fname:
            continue
        if fname.endswith(VIDEO_EXTENSIONS):
            vids.append(f)

    if not vids:
        return None

    if season is not None and episode is not None:
        s_num = int(season)
        e_num = int(episode)
        patterns = [
            re.compile(rf"[sS]0*{s_num}[.\s_\-]*[eE]0*{e_num}\b"),
            re.compile(rf"\b{s_num}x0*{e_num}\b"),
        ]
        if s_num == 1:
            patterns.append(re.compile(rf"\b[eE]0*{e_num}\b"))
        for pat in patterns:
            matched = [
                v
                for v in vids
                if pat.search(v.get("short_name") or "") or pat.search(v.get("name") or "")
            ]
            if matched:
                return max(matched, key=lambda item: int(item.get("size") or 0))

    return max(vids, key=lambda item: int(item.get("size") or 0))


class CacheEngine:
    """Manages content-addressed Fast-Play caches, TorBox CDN resolution, and LRU eviction."""

    def __init__(
        self,
        *,
        db: Database,
        cache_dir: Path,
        settings_repo: SettingsRepository,
        http_client: httpx.AsyncClient,
        torbox_api_key: str,
        log_store: StructuredLogStore | None = None,
    ) -> None:
        self.db = db
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.settings_repo = settings_repo
        self.http_client = http_client
        self.torbox_api_key = torbox_api_key.strip()
        self.log_store = log_store

        self._hash_locks: dict[str, asyncio.Lock] = {}
        self._mylist_lock = asyncio.Lock()
        self._mylist_cache: list[dict[str, Any]] | None = None
        self._mylist_ts: float = 0.0
        self._failed_cooldown: dict[str, float] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def _log(self, level: str, msg: str, ctx: dict[str, Any] | None = None) -> None:
        if self.log_store is not None:
            self.log_store.log("fastplay", level, msg, ctx)

    def _lock_for(self, info_hash: str) -> asyncio.Lock:
        lock = self._hash_locks.get(info_hash)
        if lock is None:
            lock = asyncio.Lock()
            self._hash_locks[info_hash] = lock
        return lock

    def head_path(self, info_hash: str) -> Path:
        clean = validate_info_hash(info_hash)
        return self.cache_dir / clean / "head.bin"

    def tail_path(self, info_hash: str) -> Path:
        clean = validate_info_hash(info_hash)
        return self.cache_dir / clean / "tail.bin"

    async def get_cache_record(self, info_hash: str) -> dict[str, Any] | None:
        clean = validate_info_hash(info_hash)
        row = await self.db.fetchone(
            "SELECT * FROM fastplay_caches WHERE info_hash = ?",
            (clean,),
        )
        return dict(row) if row is not None else None

    async def _fetch_mylist(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        if not self.torbox_api_key:
            return []
        async with self._mylist_lock:
            now = time.time()
            if (
                not force_refresh
                and self._mylist_cache is not None
                and (now - self._mylist_ts) < 10.0
            ):
                return self._mylist_cache
            resp = await self.http_client.get(
                f"{TORBOX_API_BASE}/torrents/mylist",
                headers={"Authorization": f"Bearer {self.torbox_api_key}"},
                params={"bypass_cache": "true"},
            )
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data")
            if isinstance(data, list):
                self._mylist_cache = data
                self._mylist_ts = time.time()
                return data
            return self._mylist_cache or []

    async def _add_cached_torrent(self, info_hash: str) -> None:
        if not self.torbox_api_key:
            return
        resp = await self.http_client.post(
            f"{TORBOX_API_BASE}/torrents/createtorrent",
            headers={"Authorization": f"Bearer {self.torbox_api_key}"},
            data={
                "magnet": f"magnet:?xt=urn:btih:{info_hash}",
                "add_only_if_cached": "true",
            },
        )
        resp.raise_for_status()

    async def resolve_torbox_cdn(
        self,
        info_hash: str,
        *,
        file_id: int | None = None,
        season: int | None = None,
        episode: int | None = None,
    ) -> dict[str, Any]:
        """Resolve fresh TorBox CDN link + size for info_hash and persist in fastplay_caches."""
        clean_hash = validate_info_hash(info_hash)
        if not self.torbox_api_key:
            raise RuntimeError("TORBOX_API_KEY is not configured")

        torrents = await self._fetch_mylist()
        matched_t = next(
            (t for t in torrents if (t.get("hash") or "").strip().lower() == clean_hash),
            None,
        )
        if matched_t is None:
            await self._add_cached_torrent(clean_hash)
            torrents = await self._fetch_mylist(force_refresh=True)
            matched_t = next(
                (t for t in torrents if (t.get("hash") or "").strip().lower() == clean_hash),
                None,
            )

        if matched_t is None:
            raise LookupError(f"Torrent {clean_hash} not found in TorBox library")

        vf = _pick_video_file_from_torrent(
            matched_t, file_id=file_id, season=season, episode=episode
        )
        if vf is None:
            raise LookupError(f"No matching video file inside torrent {clean_hash}")

        resolved_file_id = int(vf["id"])
        total_size = int(vf.get("size") or 0)
        filename = vf.get("short_name") or vf.get("name") or ""
        content_type = guess_content_type(filename)

        dl_resp = await self.http_client.get(
            f"{TORBOX_API_BASE}/torrents/requestdl",
            params={
                "token": self.torbox_api_key,
                "torrent_id": int(matched_t["id"]),
                "file_id": resolved_file_id,
                "zip_link": "false",
            },
        )
        dl_resp.raise_for_status()
        dl_json = dl_resp.json()
        cdn_url = str(dl_json.get("data") or "").strip()
        if not dl_json.get("success") or not cdn_url:
            raise RuntimeError(f"TorBox requestdl returned no URL for {clean_hash}")

        if total_size <= 0:
            probe_resp = await self.http_client.get(
                cdn_url,
                headers={"Range": "bytes=0-0"},
            )
            if probe_resp.status_code in (200, 206):
                cr = probe_resp.headers.get("content-range", "")
                if "/" in cr:
                    tail_total = cr.split("/")[-1].strip()
                    if tail_total.isdigit():
                        total_size = int(tail_total)
                elif probe_resp.headers.get("content-length", "").isdigit():
                    total_size = int(probe_resp.headers["content-length"])

        now = time.time()
        expires_at = now + DEFAULT_CDN_TTL_SECONDS
        await self.db.execute(
            """
            INSERT INTO fastplay_caches (
                info_hash, file_id, total_size, content_type,
                remote_cdn_url, cdn_expires_at, status, last_accessed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
            ON CONFLICT(info_hash) DO UPDATE SET
                file_id = excluded.file_id,
                total_size = CASE
                    WHEN excluded.total_size > 0 THEN excluded.total_size
                    ELSE fastplay_caches.total_size
                END,
                content_type = excluded.content_type,
                remote_cdn_url = excluded.remote_cdn_url,
                cdn_expires_at = excluded.cdn_expires_at,
                last_accessed_at = excluded.last_accessed_at
            """,
            (
                clean_hash,
                resolved_file_id,
                total_size,
                content_type,
                cdn_url,
                expires_at,
                now,
            ),
        )
        record = await self.get_cache_record(clean_hash)
        assert record is not None
        return record

    async def _download_range_atomic(
        self, cdn_url: str, start: int, end: int, dest: Path
    ) -> int:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f"{dest.name}.tmp")
        written = 0
        try:
            async with self.http_client.stream(
                "GET",
                cdn_url,
                headers={"Range": f"bytes={start}-{end}"},
            ) as resp:
                resp.raise_for_status()
                expected_max = end - start + 1
                with tmp.open("wb") as fh:
                    async for chunk in resp.aiter_bytes():
                        if not chunk:
                            continue
                        remaining = expected_max - written
                        if remaining <= 0:
                            break
                        if len(chunk) > remaining:
                            chunk = chunk[:remaining]
                        fh.write(chunk)
                        written += len(chunk)
            if written == 0:
                raise RuntimeError(f"Upstream returned 0 bytes for range {start}-{end}")
            os.replace(tmp, dest)
            return written
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    async def evict_lru_if_needed(
        self, needed_bytes: int, active_hashes: set[str] | None = None
    ) -> list[str]:
        """Evict oldest unstreamed cache entries until disk usage fits under lru_quota_gb."""
        fp_settings = await self.settings_repo.get_section("fastplay")
        quota_bytes = int(float(fp_settings.get("lru_quota_gb", 80.0)) * 1024 * 1024 * 1024)
        protected = {h.lower() for h in (active_hashes or set())}

        stats = self.cache_disk_stats(quota_gb=float(fp_settings.get("lru_quota_gb", 80.0)))
        current_used = int(stats["used_bytes"])
        if current_used + needed_bytes <= quota_bytes:
            return []

        rows = await self.db.fetchall(
            """
            SELECT info_hash FROM fastplay_caches
            ORDER BY last_accessed_at ASC
            """
        )
        evicted: list[str] = []
        for row in rows:
            if current_used + needed_bytes <= quota_bytes:
                break
            info_hash = row["info_hash"]
            if info_hash in protected:
                continue
            target_dir = self.cache_dir / info_hash
            dir_bytes = self._dir_size(target_dir)
            shutil.rmtree(target_dir, ignore_errors=True)
            await self.db.execute(
                "DELETE FROM fastplay_caches WHERE info_hash = ?",
                (info_hash,),
            )
            current_used = max(0, current_used - dir_bytes)
            evicted.append(info_hash)
            self._log(
                "INFO",
                "Evicted LRU Fast-Play cache entry",
                {"info_hash": info_hash, "freed_bytes": dir_bytes},
            )
        return evicted

    async def ensure_cached(
        self,
        info_hash: str,
        *,
        file_id: int | None = None,
        runtime_minutes: int | None = None,
        season: int | None = None,
        episode: int | None = None,
        active_hashes: set[str] | None = None,
    ) -> dict[str, Any]:
        """Atomically cache head.bin and tail.bin for info_hash with singleflight locking."""
        clean_hash = validate_info_hash(info_hash)
        async with self._lock_for(clean_hash):
            record = await self.get_cache_record(clean_hash)
            h_path = self.head_path(clean_hash)
            t_path = self.tail_path(clean_hash)

            if (
                record is not None
                and record["status"] == "ready"
                and record["head_bytes"] > 0
                and h_path.is_file()
                and h_path.stat().st_size >= record["head_bytes"]
                and (
                    record["tail_bytes"] == 0
                    or (t_path.is_file() and t_path.stat().st_size >= record["tail_bytes"])
                )
            ):
                return record

            if (
                record is None
                or not record.get("remote_cdn_url")
                or int(record.get("total_size") or 0) <= 0
                or time.time() >= float(record.get("cdn_expires_at") or 0)
            ):
                record = await self.resolve_torbox_cdn(
                    clean_hash, file_id=file_id, season=season, episode=episode
                )

            total_size = int(record["total_size"])
            cdn_url = str(record["remote_cdn_url"])
            fp_settings = await self.settings_repo.get_section("fastplay")
            head_bytes, tail_bytes, tail_start_byte = compute_head_tail_sizes(
                total_size, runtime_minutes, fp_settings
            )

            await self.evict_lru_if_needed(
                head_bytes + tail_bytes,
                active_hashes=(active_hashes or set()) | {clean_hash},
            )

            await self.db.execute(
                "UPDATE fastplay_caches SET status = 'caching', error_message = NULL WHERE info_hash = ?",
                (clean_hash,),
            )

            try:
                actual_head = await self._download_range_atomic(
                    cdn_url, 0, head_bytes - 1, h_path
                )
                actual_tail = 0
                if tail_bytes > 0:
                    actual_tail = await self._download_range_atomic(
                        cdn_url, tail_start_byte, total_size - 1, t_path
                    )
                    actual_tail_start = total_size - actual_tail
                else:
                    t_path.unlink(missing_ok=True)
                    actual_tail_start = total_size

                now = time.time()
                await self.db.execute(
                    """
                    UPDATE fastplay_caches
                    SET head_bytes = ?,
                        tail_bytes = ?,
                        tail_start_byte = ?,
                        status = 'ready',
                        error_message = NULL,
                        cached_at = ?,
                        last_accessed_at = ?
                    WHERE info_hash = ?
                    """,
                    (actual_head, actual_tail, actual_tail_start, now, now, clean_hash),
                )
                self._failed_cooldown.pop(clean_hash, None)
                self._log(
                    "INFO",
                    "Cached Fast-Play head/tail buffers",
                    {
                        "info_hash": clean_hash,
                        "head_bytes": actual_head,
                        "tail_bytes": actual_tail,
                    },
                )
            except Exception as exc:
                self._failed_cooldown[clean_hash] = time.time()
                await self.db.execute(
                    """
                    UPDATE fastplay_caches
                    SET status = 'error', error_message = ?
                    WHERE info_hash = ?
                    """,
                    (str(exc), clean_hash),
                )
                self._log(
                    "ERROR",
                    "Fast-Play pre-caching failed",
                    {"info_hash": clean_hash, "error": str(exc)},
                )
                raise

            updated = await self.get_cache_record(clean_hash)
            assert updated is not None
            return updated

    def schedule_precache(
        self,
        info_hash: str,
        *,
        file_id: int | None = None,
        runtime_minutes: int | None = None,
        season: int | None = None,
        episode: int | None = None,
        active_hashes: set[str] | None = None,
    ) -> None:
        """Schedule background pre-caching without blocking the request path."""
        clean_hash = validate_info_hash(info_hash)

        async def _runner() -> None:
            try:
                await self.ensure_cached(
                    clean_hash,
                    file_id=file_id,
                    runtime_minutes=runtime_minutes,
                    season=season,
                    episode=episode,
                    active_hashes=active_hashes,
                )
            except Exception:
                pass

        task = asyncio.create_task(_runner())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def touch_access(self, info_hash: str) -> None:
        now = time.time()
        await self.db.execute(
            "UPDATE fastplay_caches SET last_accessed_at = ? WHERE info_hash = ?",
            (now, info_hash),
        )

    async def auto_cache_once(
        self, *, has_active_streams_fn: Any, active_hashes_fn: Any
    ) -> int:
        """Cache pending media_units sequentially, yielding while live playback runs."""
        fp_settings = await self.settings_repo.get_section("fastplay")
        if not fp_settings.get("auto_cache_enabled", True):
            return 0
        if has_active_streams_fn():
            return 0

        rows = await self.db.fetchall(
            """
            SELECT u.active_info_hash, u.active_file_id, u.season, u.episode,
                   COALESCE(u.runtime_minutes, i.runtime_minutes) AS runtime_minutes
            FROM media_units u
            JOIN media_items i ON i.id = u.media_item_id
            LEFT JOIN fastplay_caches c ON c.info_hash = LOWER(u.active_info_hash)
            WHERE u.active_info_hash IS NOT NULL
              AND u.local_video_path IS NULL
              AND (c.info_hash IS NULL OR c.status != 'ready')
            ORDER BY u.updated_at DESC
            """
        )

        now = time.time()
        cached_count = 0
        for row in rows:
            if has_active_streams_fn():
                break
            raw_hash = row["active_info_hash"]
            try:
                clean_hash = validate_info_hash(raw_hash)
            except ValueError:
                continue
            last_fail = self._failed_cooldown.get(clean_hash)
            if last_fail is not None and (now - last_fail) < 300.0:
                continue
            try:
                await self.ensure_cached(
                    clean_hash,
                    file_id=row["active_file_id"],
                    runtime_minutes=row["runtime_minutes"],
                    season=row["season"] if row["episode"] > 0 else None,
                    episode=row["episode"] if row["episode"] > 0 else None,
                    active_hashes=active_hashes_fn(),
                )
                cached_count += 1
            except Exception:
                continue
        return cached_count

    @staticmethod
    def _dir_size(path: Path) -> int:
        if not path.exists():
            return 0
        total = 0
        try:
            for item in path.rglob("*"):
                if item.is_file():
                    total += item.stat().st_size
        except OSError:
            pass
        return total

    def cache_disk_stats(self, quota_gb: float = 80.0) -> dict[str, Any]:
        """Compute total bytes and valid cached directory count inside cache_dir."""
        used = 0
        count = 0
        if self.cache_dir.exists():
            for entry in self.cache_dir.iterdir():
                if not entry.is_dir() or not HASH_RE.fullmatch(entry.name):
                    continue
                head = entry / "head.bin"
                if head.is_file():
                    count += 1
                used += self._dir_size(entry)
        return {
            "used_bytes": used,
            "quota_gb": quota_gb,
            "cached_count": count,
        }

    async def shutdown(self) -> None:
        """Cancel any pending background pre-cache tasks cleanly."""
        for task in list(self._bg_tasks):
            task.cancel()
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)
