"""Per-task locked state-machine download manager using aria2c with stdin URL passing."""

from __future__ import annotations

import asyncio
import os
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

import httpx

from watchhub.config import AppSettings
from watchhub.core.services.log_store import StructuredLogStore
from watchhub.core.services.scrapers import parse_release
from watchhub.core.services.strm_manager import StrmManager, notify_fastplay_invalidate
from watchhub.core.services.torbox import TorBoxClient
from watchhub.db.database import Database
from watchhub.db.models import DownloadTask, StreamCandidate
from watchhub.fastplay.cache_engine import validate_info_hash
from watchhub.fastplay.range_proxy import resolve_safe_local_video

ACTIVE_DOWNLOAD_STATUSES = ("queued", "resolving", "downloading", "finalizing")

_ARIA2_SUMMARY_RE = re.compile(
    r"(\d+(?:\.\d+)?)(B|KiB|MiB|GiB)/(\d+(?:\.\d+)?)(B|KiB|MiB|GiB)\((\d+)%\)"
)
_ARIA2_SPEED_RE = re.compile(r"DL:(\d+(?:\.\d+)?)(B|KiB|MiB|GiB)")
_ARIA2_ETA_RE = re.compile(r"ETA:(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")


class DownloadAlreadyCompletedError(Exception):
    """Raised when cancelling a download that already finished (maps to HTTP 409)."""


class DownloadNotFoundError(Exception):
    """Raised when referencing a nonexistent download ID."""


class NoActiveStreamError(Exception):
    """Raised when starting download on a unit with no primary stream selected."""


class DownloadConflictError(Exception):
    """Raised when a unit already has an active download in progress."""


class DownloadRunner(Protocol):
    async def download(
        self,
        *,
        cdn_url: str,
        dest_dir: Path,
        out_name: str,
        on_progress: Callable[[float, int, int, int, int | None], Awaitable[None]],
        register_proc: Callable[[Any], None],
    ) -> None: ...


def _unit_to_bytes(value: float, unit: str) -> int:
    mult = {
        "B": 1,
        "KiB": 1024,
        "MiB": 1024**2,
        "GiB": 1024**3,
    }.get(unit, 1)
    return int(value * mult)


def _parse_aria2_progress(line: str) -> tuple[float, int, int, int, int | None] | None:
    m = _ARIA2_SUMMARY_RE.search(line)
    if not m:
        return None
    dl_bytes = _unit_to_bytes(float(m.group(1)), m.group(2))
    tot_bytes = _unit_to_bytes(float(m.group(3)), m.group(4))
    pct = float(m.group(5))
    speed_bps = 0
    sm = _ARIA2_SPEED_RE.search(line)
    if sm:
        speed_bps = _unit_to_bytes(float(sm.group(1)), sm.group(2))
    eta_sec: int | None = None
    em = _ARIA2_ETA_RE.search(line)
    if em and any(em.groups()):
        h = int(em.group(1) or 0)
        mins = int(em.group(2) or 0)
        secs = int(em.group(3) or 0)
        eta_sec = h * 3600 + mins * 60 + secs
    return pct, dl_bytes, tot_bytes, speed_bps, eta_sec


class Aria2Runner:
    """Runs aria2c passing CDN URL and per-URI dir/out exclusively via stdin (--input-file=-)."""

    @staticmethod
    def build_command(dest_dir: Path, out_name: str) -> list[str]:
        del out_name  # aria2c ignores CLI --out when --input-file=- is used; passed in stdin payload
        return [
            "aria2c",
            "--input-file=-",
            f"--dir={dest_dir}",
            "--continue=true",
            "--max-connection-per-server=8",
            "--split=8",
            "--min-split-size=5M",
            "--summary-interval=1",
            "--console-log-level=warn",
            "--allow-overwrite=true",
            "--auto-file-renaming=false",
        ]

    @staticmethod
    def build_stdin_payload(cdn_url: str, dest_dir: Path, out_name: str) -> str:
        """Build aria2c --input-file=- entry with indented per-URI dir and out options."""
        return f"{cdn_url}\n  dir={dest_dir}\n  out={out_name}\n"

    async def download(
        self,
        *,
        cdn_url: str,
        dest_dir: Path,
        out_name: str,
        on_progress: Callable[[float, int, int, int, int | None], Awaitable[None]],
        register_proc: Callable[[Any], None],
    ) -> None:
        dest_dir.mkdir(parents=True, exist_ok=True)
        cmd = self.build_command(dest_dir, out_name)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        register_proc(proc)
        assert proc.stdin is not None
        payload = self.build_stdin_payload(cdn_url, dest_dir, out_name)
        proc.stdin.write(payload.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        assert proc.stdout is not None
        last_line = ""
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            text = raw_line.decode("utf-8", errors="replace").strip()
            if text:
                last_line = text
            parsed = _parse_aria2_progress(text)
            if parsed is not None:
                await on_progress(*parsed)

        rc = await proc.wait()
        if rc != 0:
            detail = f": {last_line}" if last_line else ""
            raise RuntimeError(f"aria2c exited with code {rc}{detail}")


async def _terminate_process(proc: Any) -> None:
    if proc is None:
        return
    returncode = getattr(proc, "returncode", None)
    if returncode is not None:
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=2.0)
    except asyncio.TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except ProcessLookupError:
            pass


def _row_to_task(row: Any) -> DownloadTask:
    return DownloadTask(
        id=str(row["id"]),
        media_unit_id=int(row["media_unit_id"]),
        info_hash=str(row["info_hash"]),
        release_name=str(row["release_name"]),
        quality_label=row["quality_label"],
        dest_path=str(row["dest_path"]),
        temp_path=str(row["temp_path"]),
        status=row["status"],
        progress_pct=float(row["progress_pct"] or 0.0),
        downloaded_bytes=int(row["downloaded_bytes"] or 0),
        total_bytes=int(row["total_bytes"] or 0),
        speed_bps=int(row["speed_bps"] or 0),
        eta_seconds=row["eta_seconds"],
        trigger_source=row["trigger_source"],
        error_message=row["error_message"],
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        finished_at=float(row["finished_at"]) if row["finished_at"] is not None else None,
    )


class DownloadManager:
    """State-machine download orchestrator honoring Make Primary and safe cancels."""

    def __init__(
        self,
        *,
        db: Database,
        settings: AppSettings,
        torbox_client: TorBoxClient,
        strm_manager: StrmManager,
        http_client: httpx.AsyncClient,
        log_store: StructuredLogStore | None = None,
        runner: DownloadRunner | None = None,
        max_concurrent: int = 2,
    ) -> None:
        self.db = db
        self.settings = settings
        self.torbox_client = torbox_client
        self.strm_manager = strm_manager
        self.http_client = http_client
        self.log_store = log_store
        self.runner: DownloadRunner = runner or Aria2Runner()
        self._semaphore = asyncio.Semaphore(max(1, int(max_concurrent)))

        self._task_locks: dict[str, asyncio.Lock] = {}
        self._active_procs: dict[str, Any] = {}
        self._cancelled_ids: set[str] = set()
        self._bg_tasks: dict[str, asyncio.Task[None]] = {}

    def _log(self, level: str, msg: str, ctx: dict[str, Any] | None = None) -> None:
        if self.log_store is not None:
            self.log_store.log("core", level, msg, ctx)

    def _lock_for(self, download_id: str) -> asyncio.Lock:
        lock = self._task_locks.get(download_id)
        if lock is None:
            lock = asyncio.Lock()
            self._task_locks[download_id] = lock
        return lock

    async def _get_download_row(self, download_id: str) -> Any | None:
        return await self.db.fetchone(
            "SELECT * FROM downloads WHERE id = ?", (download_id,)
        )

    async def _update_download(self, download_id: str, **fields: Any) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{col} = ?" for col in fields)
        values = list(fields.values()) + [download_id]
        await self.db.execute(f"UPDATE downloads SET {assignments} WHERE id = ?", values)

    async def start_download(
        self,
        media_unit_id: int,
        *,
        candidate: StreamCandidate | None = None,
        trigger_source: str = "manual",
    ) -> DownloadTask:
        """Queue a server download using explicit candidate or the unit's Make Primary stream."""
        unit_row = await self.db.fetchone(
            """
            SELECT u.*, i.media_type, i.title, i.year
            FROM media_units u
            JOIN media_items i ON i.id = u.media_item_id
            WHERE u.id = ?
            """,
            (int(media_unit_id),),
        )
        if unit_row is None:
            raise LookupError(f"Unknown media_unit_id: {media_unit_id}")

        existing = await self.db.fetchone(
            """
            SELECT id FROM downloads
            WHERE media_unit_id = ?
              AND status IN ('queued', 'resolving', 'downloading', 'finalizing')
            """,
            (int(media_unit_id),),
        )
        if existing is not None:
            raise DownloadConflictError(
                f"Download {existing['id']} is already active for unit {media_unit_id}"
            )

        if candidate is not None:
            info_hash = validate_info_hash(candidate.info_hash)
            file_id = candidate.file_id
            release_name = candidate.release_name
            expected_bytes = int(candidate.size_bytes or 0)
            parsed = parse_release(release_name)
        else:
            raw_hash = unit_row["active_info_hash"]
            if not raw_hash:
                raise NoActiveStreamError(
                    f"No primary stream assigned for {unit_row['stream_key']}"
                )
            info_hash = validate_info_hash(raw_hash)
            file_id = unit_row["active_file_id"]
            release_name = str(
                unit_row["active_release_name"] or unit_row["stream_key"]
            )
            expected_bytes = int(unit_row["active_size_bytes"] or 0)
            parsed = parse_release(release_name)

        quality_label = (
            "4K"
            if parsed.resolution == "2160p"
            else (parsed.resolution or "SD")
        )
        ext = parsed.container or ".mkv"
        dest_path = self.strm_manager.video_file_path(
            str(unit_row["media_type"]),
            str(unit_row["title"]),
            unit_row["year"],
            season=int(unit_row["season"]),
            episode=int(unit_row["episode"]),
            extension=ext,
        )
        temp_path = dest_path.with_name(f"{dest_path.name}.part")

        download_id = f"dl_{uuid.uuid4().hex[:12]}"
        now = time.time()
        await self.db.execute(
            """
            INSERT INTO downloads (
                id, media_unit_id, info_hash, release_name, quality_label,
                dest_path, temp_path, status, progress_pct, downloaded_bytes,
                total_bytes, speed_bps, trigger_source, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', 0.0, 0, ?, 0, ?, ?, ?)
            """,
            (
                download_id,
                int(media_unit_id),
                info_hash,
                release_name,
                quality_label,
                str(dest_path),
                str(temp_path),
                expected_bytes,
                trigger_source,
                now,
                now,
            ),
        )
        self._lock_for(download_id)

        task = asyncio.create_task(
            self._run_download(
                download_id=download_id,
                unit_row=dict(unit_row),
                info_hash=info_hash,
                file_id=file_id,
                release_name=release_name,
                expected_bytes=expected_bytes,
                dest_path=dest_path,
                temp_path=temp_path,
                explicit_candidate=candidate,
            )
        )
        self._bg_tasks[download_id] = task
        task.add_done_callback(lambda _t, did=download_id: self._bg_tasks.pop(did, None))

        created = await self._get_download_row(download_id)
        assert created is not None
        return _row_to_task(created)

    async def _run_download(
        self,
        *,
        download_id: str,
        unit_row: dict[str, Any],
        info_hash: str,
        file_id: int | None,
        release_name: str,
        expected_bytes: int,
        dest_path: Path,
        temp_path: Path,
        explicit_candidate: StreamCandidate | None,
    ) -> None:
        lock = self._lock_for(download_id)
        media_unit_id = int(unit_row["id"])
        stream_key = str(unit_row["stream_key"])

        async with self._semaphore:
            try:
                async with lock:
                    row = await self._get_download_row(download_id)
                    if (
                        row is None
                        or row["status"] == "cancelled"
                        or download_id in self._cancelled_ids
                    ):
                        return
                    await self._update_download(
                        download_id, status="resolving", updated_at=time.time()
                    )

                link_info = await self.torbox_client.request_download_link(
                    info_hash,
                    file_id=file_id,
                    season=int(unit_row["season"]) if unit_row["media_type"] == "tv" else None,
                    episode=int(unit_row["episode"]) if unit_row["media_type"] == "tv" else None,
                )
                cdn_url = str(link_info["cdn_url"])
                resolved_size = max(expected_bytes, int(link_info.get("size_bytes") or 0))
                resolved_file_id = int(link_info.get("file_id")) if link_info.get("file_id") is not None else file_id

                if (
                    not parse_release(release_name).container
                    and link_info.get("file_name")
                ):
                    real_ext = Path(str(link_info["file_name"])).suffix.lower()
                    if real_ext in {".mkv", ".mp4", ".avi", ".m4v", ".ts"}:
                        dest_path = dest_path.with_suffix(real_ext)
                        temp_path = dest_path.with_name(f"{dest_path.name}.part")

                async with lock:
                    row = await self._get_download_row(download_id)
                    if (
                        row is None
                        or row["status"] == "cancelled"
                        or download_id in self._cancelled_ids
                    ):
                        return
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    await self._update_download(
                        download_id,
                        status="downloading",
                        dest_path=str(dest_path),
                        temp_path=str(temp_path),
                        total_bytes=resolved_size,
                        updated_at=time.time(),
                    )

                def _register_proc(proc: Any) -> None:
                    self._active_procs[download_id] = proc
                    if download_id in self._cancelled_ids:
                        asyncio.create_task(_terminate_process(proc))

                async def _on_progress(
                    pct: float,
                    dl_bytes: int,
                    tot_bytes: int,
                    speed_bps: int,
                    eta_sec: int | None,
                ) -> None:
                    if download_id in self._cancelled_ids:
                        return
                    await self._update_download(
                        download_id,
                        progress_pct=min(99.9, pct),
                        downloaded_bytes=dl_bytes,
                        total_bytes=max(resolved_size, tot_bytes),
                        speed_bps=speed_bps,
                        eta_seconds=eta_sec,
                        updated_at=time.time(),
                    )

                await self.runner.download(
                    cdn_url=cdn_url,
                    dest_dir=dest_path.parent,
                    out_name=temp_path.name,
                    on_progress=_on_progress,
                    register_proc=_register_proc,
                )

                async with lock:
                    self._active_procs.pop(download_id, None)
                    row = await self._get_download_row(download_id)
                    if (
                        row is None
                        or row["status"] == "cancelled"
                        or download_id in self._cancelled_ids
                    ):
                        self._cleanup_files(temp_path, dest_path)
                        return

                    await self._update_download(
                        download_id, status="finalizing", updated_at=time.time()
                    )
                    if not temp_path.is_file():
                        raise FileNotFoundError(f"Expected partial download missing: {temp_path}")

                    from watchhub.core.services.date_sync import stamp_path_deterministic

                    stamp_path_deterministic(
                        temp_path,
                        str(unit_row["title"]),
                        media_type=str(unit_row["media_type"]),
                        season=int(unit_row["season"]),
                        episode=int(unit_row["episode"]),
                    )
                    os.replace(temp_path, dest_path)
                    Path(f"{temp_path}.aria2").unlink(missing_ok=True)
                    actual_size = dest_path.stat().st_size
                    now = time.time()

                    self.strm_manager.hide_strm(unit_row.get("strm_path"))

                    parsed = parse_release(release_name)
                    if explicit_candidate is not None:
                        res = explicit_candidate.resolution or parsed.resolution
                        hdr = explicit_candidate.hdr or parsed.hdr
                        audio = explicit_candidate.audio or parsed.audio
                        codec = explicit_candidate.codec or parsed.codec
                        badge = explicit_candidate.source_badge or parsed.source_badge
                    else:
                        res = unit_row.get("active_resolution") or parsed.resolution
                        hdr = unit_row.get("active_hdr") or parsed.hdr
                        audio = unit_row.get("active_audio") or parsed.audio
                        codec = unit_row.get("active_codec") or parsed.codec
                        badge = unit_row.get("active_source_badge") or parsed.source_badge

                    await self.db.execute(
                        """
                        UPDATE media_units
                        SET active_info_hash = ?,
                            active_file_id = COALESCE(?, active_file_id),
                            active_release_name = ?,
                            active_size_bytes = CASE WHEN ? > 0 THEN ? ELSE active_size_bytes END,
                            active_resolution = COALESCE(?, active_resolution),
                            active_hdr = COALESCE(?, active_hdr),
                            active_audio = COALESCE(?, active_audio),
                            active_codec = COALESCE(?, active_codec),
                            active_source_badge = COALESCE(?, active_source_badge),
                            local_video_path = ?,
                            local_video_size_bytes = ?,
                            downloaded_at = ?,
                            strm_hidden = CASE WHEN strm_path IS NOT NULL THEN 1 ELSE 0 END,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            info_hash,
                            resolved_file_id,
                            release_name,
                            actual_size,
                            actual_size,
                            res or None,
                            hdr,
                            audio,
                            codec,
                            badge,
                            str(dest_path),
                            actual_size,
                            now,
                            now,
                            media_unit_id,
                        ),
                    )
                    await self._update_download(
                        download_id,
                        status="completed",
                        progress_pct=100.0,
                        downloaded_bytes=actual_size,
                        total_bytes=actual_size,
                        speed_bps=0,
                        eta_seconds=0,
                        updated_at=now,
                        finished_at=now,
                    )

                await notify_fastplay_invalidate(
                    self.http_client, self.settings.fast_play_internal_url, stream_key
                )
                self._log(
                    "INFO",
                    "Completed server download",
                    {"download_id": download_id, "stream_key": stream_key},
                )
            except Exception as exc:
                async with lock:
                    self._active_procs.pop(download_id, None)
                    row = await self._get_download_row(download_id)
                    if (
                        (row is not None and row["status"] == "cancelled")
                        or download_id in self._cancelled_ids
                    ):
                        self._cleanup_files(temp_path, dest_path)
                        now = time.time()
                        await self._update_download(
                            download_id,
                            status="cancelled",
                            speed_bps=0,
                            updated_at=now,
                            finished_at=now,
                        )
                        return
                    self._cleanup_files(temp_path, None)
                    now = time.time()
                    await self._update_download(
                        download_id,
                        status="failed",
                        error_message=str(exc),
                        speed_bps=0,
                        updated_at=now,
                        finished_at=now,
                    )
                self._log(
                    "ERROR",
                    "Server download failed",
                    {"download_id": download_id, "error": str(exc)},
                )

    @staticmethod
    def _cleanup_files(temp_path: Path, dest_path: Path | None) -> None:
        temp_path.unlink(missing_ok=True)
        Path(f"{temp_path}.aria2").unlink(missing_ok=True)
        if dest_path is not None:
            dest_path.unlink(missing_ok=True)

    async def cancel_download(self, download_id: str) -> DownloadTask:
        """Cancel an active download atomically; raises 409-mapped error if completed."""
        row_initial = await self._get_download_row(download_id)
        if row_initial is None:
            raise DownloadNotFoundError(f"Unknown download_id: {download_id}")

        self._cancelled_ids.add(download_id)
        proc = self._active_procs.get(download_id)
        if proc is not None:
            await _terminate_process(proc)

        lock = self._lock_for(download_id)
        stream_key_to_invalidate: str | None = None
        async with lock:
            row = await self._get_download_row(download_id)
            if row is None:
                raise DownloadNotFoundError(f"Unknown download_id: {download_id}")

            status = row["status"]
            if status == "completed":
                self._cancelled_ids.discard(download_id)
                raise DownloadAlreadyCompletedError(
                    "Download already completed; use Delete Local Video instead"
                )
            if status in ("cancelled", "failed"):
                return _row_to_task(row)

            proc = self._active_procs.pop(download_id, None)
            if proc is not None:
                await _terminate_process(proc)

            temp_path = Path(row["temp_path"])
            dest_path = Path(row["dest_path"])
            self._cleanup_files(temp_path, dest_path)

            now = time.time()
            await self._update_download(
                download_id,
                status="cancelled",
                speed_bps=0,
                updated_at=now,
                finished_at=now,
            )

            unit_row = await self.db.fetchone(
                "SELECT id, stream_key, strm_path FROM media_units WHERE id = ?",
                (int(row["media_unit_id"]),),
            )
            if unit_row is not None:
                stream_key_to_invalidate = str(unit_row["stream_key"])
                if unit_row["strm_path"]:
                    self.strm_manager.restore_strm(
                        unit_row["strm_path"], stream_key_to_invalidate
                    )
                    await self.db.execute(
                        "UPDATE media_units SET strm_hidden = 0, updated_at = ? WHERE id = ?",
                        (now, int(unit_row["id"])),
                    )

            updated = await self._get_download_row(download_id)
            assert updated is not None
            task_obj = _row_to_task(updated)

        if stream_key_to_invalidate:
            await notify_fastplay_invalidate(
                self.http_client,
                self.settings.fast_play_internal_url,
                stream_key_to_invalidate,
            )
        return task_obj

    async def delete_local_video(self, media_unit_id: int) -> bool:
        """Delete local downloaded video, restore .strm, and preserve in_watchlist."""
        unit_row = await self.db.fetchone(
            "SELECT * FROM media_units WHERE id = ?",
            (int(media_unit_id),),
        )
        if unit_row is None:
            raise LookupError(f"Unknown media_unit_id: {media_unit_id}")

        safe_path = resolve_safe_local_video(
            unit_row["local_video_path"],
            [self.settings.movies_dir, self.settings.shows_dir],
        )
        deleted = False
        if safe_path is not None:
            safe_path.unlink(missing_ok=True)
            deleted = True

        stream_key = str(unit_row["stream_key"])
        restored = self.strm_manager.restore_strm(unit_row["strm_path"], stream_key)
        now = time.time()
        await self.db.execute(
            """
            UPDATE media_units
            SET local_video_path = NULL,
                local_video_size_bytes = NULL,
                downloaded_at = NULL,
                strm_path = COALESCE(?, strm_path),
                strm_hidden = 0,
                updated_at = ?
            WHERE id = ?
            """,
            (str(restored) if restored is not None else None, now, int(media_unit_id)),
        )
        await notify_fastplay_invalidate(
            self.http_client, self.settings.fast_play_internal_url, stream_key
        )
        return deleted

    async def list_downloads(self, *, active_only: bool = False) -> list[DownloadTask]:
        if active_only:
            rows = await self.db.fetchall(
                """
                SELECT * FROM downloads
                WHERE status IN ('queued', 'resolving', 'downloading', 'finalizing')
                ORDER BY created_at DESC
                """
            )
        else:
            rows = await self.db.fetchall(
                "SELECT * FROM downloads ORDER BY created_at DESC LIMIT 100"
            )
        return [_row_to_task(r) for r in rows]

    async def shutdown(self) -> None:
        """Cancel in-flight download tasks cleanly on service shutdown."""
        for did, task in list(self._bg_tasks.items()):
            task.cancel()
            proc = self._active_procs.pop(did, None)
            if proc is not None:
                await _terminate_process(proc)
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks.values(), return_exceptions=True)
