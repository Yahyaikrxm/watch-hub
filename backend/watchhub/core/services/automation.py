"""Automation engine: watch-triggered downloads, TV airing queue, and SQLite-tracked Janitor."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.services.downloader import (
    DownloadConflictError,
    DownloadManager,
    NoActiveStreamError,
)
from watchhub.core.services.fetcher import MediaFetcherService
from watchhub.core.services.jellyfin import JellyfinClient
from watchhub.core.services.log_store import StructuredLogStore
from watchhub.core.services.tmdb import TMDBClient, ensure_media_unit
from watchhub.db.database import Database


def _scheduled_air_epoch(air_date_str: str, delay_hours: float) -> float:
    d = date.fromisoformat(str(air_date_str).strip()[:10])
    dt = datetime(d.year, d.month, d.day, 20, 0, 0, tzinfo=timezone.utc)
    return dt.timestamp() + float(delay_hours) * 3600.0


class AutomationService:
    """Handles playback-triggered downloads, upcoming TV airing queue, and SQLite Janitor."""

    def __init__(
        self,
        *,
        db: Database,
        settings: AppSettings,
        settings_repo: SettingsRepository,
        tmdb_client: TMDBClient,
        fetcher: MediaFetcherService,
        download_manager: DownloadManager,
        jellyfin_client: JellyfinClient,
        http_client: httpx.AsyncClient,
        log_store: StructuredLogStore | None = None,
        date_sync: Any | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.settings_repo = settings_repo
        self.tmdb_client = tmdb_client
        self.fetcher = fetcher
        self.download_manager = download_manager
        self.jellyfin_client = jellyfin_client
        self.http_client = http_client
        self.log_store = log_store
        self.date_sync = date_sync

    def _log(self, level: str, msg: str, ctx: dict[str, Any] | None = None) -> None:
        if self.log_store is not None:
            self.log_store.log("automation", level, msg, ctx)

    async def _resolve_unit_id(
        self,
        *,
        media_type: str,
        tmdb_id: int | None = None,
        imdb_id: str | None = None,
        season: int = 0,
        episode: int = 0,
    ) -> int | None:
        item_row = None
        if tmdb_id is not None:
            item_row = await self.db.fetchone(
                "SELECT id FROM media_items WHERE media_type = ? AND tmdb_id = ?",
                (media_type, int(tmdb_id)),
            )
        elif imdb_id:
            item_row = await self.db.fetchone(
                "SELECT id FROM media_items WHERE media_type = ? AND imdb_id = ?",
                (media_type, imdb_id),
            )
        if item_row is None:
            return None

        eff_s = 0 if media_type == "movie" else int(season)
        eff_e = 0 if media_type == "movie" else int(episode)
        unit_row = await self.db.fetchone(
            "SELECT id FROM media_units WHERE media_item_id = ? AND season = ? AND episode = ?",
            (int(item_row["id"]), eff_s, eff_e),
        )
        return int(unit_row["id"]) if unit_row is not None else None

    async def check_active_playback(self) -> dict[str, Any]:
        """Detect live Fast-Play & Jellyfin playback and trigger current/next downloads."""
        auto_cfg = await self.settings_repo.get_section("automation")
        now = time.time()
        playing_unit_ids: set[int] = set()

        # 1) Fast-Play /status telemetry
        fp_base = self.settings.fast_play_internal_url.strip().rstrip("/")
        if fp_base:
            try:
                resp = await self.http_client.get(f"{fp_base}/status", timeout=2.5)
                if resp.status_code == 200:
                    payload = resp.json()
                    for stream in payload.get("active_streams") or []:
                        uid = stream.get("media_unit_id")
                        if uid is not None:
                            playing_unit_ids.add(int(uid))
                        elif stream.get("stream_key"):
                            row = await self.db.fetchone(
                                "SELECT id FROM media_units WHERE stream_key = ?",
                                (str(stream["stream_key"]),),
                            )
                            if row is not None:
                                playing_unit_ids.add(int(row["id"]))
            except Exception:
                pass

        # 2) Jellyfin /Sessions
        for sess in await self.jellyfin_client.get_sessions():
            uid = await self._resolve_unit_id(
                media_type=sess["media_type"],
                tmdb_id=sess.get("tmdb_id"),
                imdb_id=sess.get("imdb_id"),
                season=int(sess.get("season") or 0),
                episode=int(sess.get("episode") or 0),
            )
            if uid is not None:
                playing_unit_ids.add(uid)

        queued_downloads: list[str] = []
        for uid in sorted(playing_unit_ids):
            await self.db.execute(
                "UPDATE media_units SET last_played_at = ?, updated_at = ? WHERE id = ?",
                (now, now, uid),
            )
            if not auto_cfg.get("enabled", True):
                continue

            unit = await self.db.fetchone(
                """
                SELECT u.*, i.media_type, i.tmdb_id, i.title
                FROM media_units u
                JOIN media_items i ON i.id = u.media_item_id
                WHERE u.id = ?
                """,
                (uid,),
            )
            if unit is None:
                continue

            if (
                auto_cfg.get("download_current_episode", True)
                and not unit["local_video_path"]
                and unit["active_info_hash"]
            ):
                try:
                    task = await self.download_manager.start_download(
                        uid, trigger_source="auto_watch"
                    )
                    queued_downloads.append(task.id)
                except (DownloadConflictError, NoActiveStreamError):
                    pass

            if (
                auto_cfg.get("download_next_episode", True)
                and unit["media_type"] == "tv"
            ):
                next_unit = await self.db.fetchone(
                    """
                    SELECT * FROM media_units
                    WHERE media_item_id = ? AND season = ? AND episode = ?
                    """,
                    (
                        int(unit["media_item_id"]),
                        int(unit["season"]),
                        int(unit["episode"]) + 1,
                    ),
                )
                if next_unit is not None and not next_unit["local_video_path"]:
                    next_id = int(next_unit["id"])
                    if not next_unit["active_info_hash"]:
                        await self.fetcher.fetch_best_for_unit(next_id)
                    try:
                        task = await self.download_manager.start_download(
                            next_id, trigger_source="auto_watch"
                        )
                        queued_downloads.append(task.id)
                    except (DownloadConflictError, NoActiveStreamError):
                        pass

        return {"playing_units": len(playing_unit_ids), "queued_downloads": queued_downloads}

    async def refresh_airing_queue(self) -> dict[str, int]:
        """Scan tracked continuing TV shows for upcoming episodes and schedule fetches."""
        auto_cfg = await self.settings_repo.get_section("automation")
        delay_hours = float(auto_cfg.get("airing_delay_hours", 8))
        cutoff_date = (datetime.now(timezone.utc).date() - timedelta(days=2)).isoformat()
        now = time.time()

        shows = await self.db.fetchall(
            """
            SELECT * FROM media_items
            WHERE media_type = 'tv'
              AND in_watchlist = 1
              AND COALESCE(status, '') NOT IN ('Ended', 'Canceled')
            """
        )
        scheduled = 0
        for show in shows:
            tmdb_id = int(show["tmdb_id"])
            item_id = int(show["id"])
            try:
                details = await self.tmdb_client.get_tv_details(tmdb_id)
            except Exception:
                continue

            seasons = [
                s for s in (details.get("seasons") or []) if int(s["season_number"]) >= 1
            ]
            if not seasons:
                continue
            latest_season = max(seasons, key=lambda s: int(s["season_number"]))
            try:
                episodes = await self.tmdb_client.get_tv_season(
                    tmdb_id, int(latest_season["season_number"])
                )
            except Exception:
                continue

            for ep in episodes:
                air_date = ep.get("air_date")
                if not air_date or str(air_date)[:10] < cutoff_date:
                    continue
                unit = await ensure_media_unit(
                    self.db,
                    media_item_id=item_id,
                    media_type="tv",
                    tmdb_id=tmdb_id,
                    season=int(ep["season"]),
                    episode=int(ep["episode"]),
                    episode_title=ep.get("episode_title"),
                    air_date=str(air_date)[:10],
                    runtime_minutes=ep.get("runtime_minutes") or show["runtime_minutes"],
                )
                if unit["local_video_path"]:
                    continue

                fetch_at = _scheduled_air_epoch(str(air_date), delay_hours)
                await self.db.execute(
                    """
                    INSERT INTO airing_queue (media_unit_id, air_date, scheduled_fetch_at, status, updated_at)
                    VALUES (?, ?, ?, 'scheduled', ?)
                    ON CONFLICT(media_unit_id) DO UPDATE SET
                        air_date = excluded.air_date,
                        scheduled_fetch_at = excluded.scheduled_fetch_at,
                        updated_at = excluded.updated_at
                    WHERE airing_queue.status = 'scheduled'
                    """,
                    (int(unit["id"]), str(air_date)[:10], fetch_at, now),
                )
                scheduled += 1

        return {"shows_checked": len(shows), "scheduled": scheduled}

    async def process_due_airing(self) -> dict[str, int]:
        """Process scheduled airing episodes whose air_date + delay has elapsed."""
        auto_cfg = await self.settings_repo.get_section("automation")
        now = time.time()
        due_rows = await self.db.fetchall(
            """
            SELECT aq.*, u.active_info_hash, u.local_video_path, u.stream_key, i.title
            FROM airing_queue aq
            JOIN media_units u ON u.id = aq.media_unit_id
            JOIN media_items i ON i.id = u.media_item_id
            WHERE aq.status = 'scheduled' AND aq.scheduled_fetch_at <= ?
            ORDER BY aq.scheduled_fetch_at ASC
            """,
            (now,),
        )

        fetched = 0
        skipped = 0
        for row in due_rows:
            unit_id = int(row["media_unit_id"])
            if not auto_cfg.get("enabled", True) or not auto_cfg.get(
                "schedule_airing_shows", True
            ):
                await self.db.execute(
                    "UPDATE airing_queue SET status = 'skipped', updated_at = ? WHERE id = ?",
                    (now, int(row["id"])),
                )
                skipped += 1
                continue

            if not row["active_info_hash"]:
                await self.fetcher.fetch_best_for_unit(unit_id)

            refreshed = await self.db.fetchone(
                "SELECT active_info_hash, local_video_path FROM media_units WHERE id = ?",
                (unit_id,),
            )
            if refreshed is None or not refreshed["active_info_hash"]:
                await self.db.execute(
                    "UPDATE airing_queue SET status = 'skipped', updated_at = ? WHERE id = ?",
                    (now, int(row["id"])),
                )
                skipped += 1
                continue

            if not refreshed["local_video_path"]:
                try:
                    await self.download_manager.start_download(
                        unit_id, trigger_source="airing_queue"
                    )
                except (DownloadConflictError, NoActiveStreamError):
                    pass

            await self.db.execute(
                "UPDATE airing_queue SET status = 'fetched', updated_at = ? WHERE id = ?",
                (now, int(row["id"])),
            )
            fetched += 1

        # Prune old completed/skipped airing history (>14 days)
        prune_cutoff = now - (14 * 86400)
        await self.db.execute(
            """
            DELETE FROM airing_queue
            WHERE status IN ('fetched', 'skipped', 'failed')
              AND updated_at < ?
            """,
            (prune_cutoff,),
        )
        return {"processed": len(due_rows), "fetched": fetched, "skipped": skipped}

    async def get_airing_queue(self) -> dict[str, list[dict[str, Any]]]:
        """Return strictly separated upcoming vs recent airing episodes."""
        base_sql = """
            SELECT aq.id, aq.media_unit_id, aq.air_date, aq.scheduled_fetch_at, aq.status, aq.updated_at,
                   u.season, u.episode, u.episode_title, u.stream_key,
                   i.tmdb_id, i.title, i.year, i.poster_path
            FROM airing_queue aq
            JOIN media_units u ON u.id = aq.media_unit_id
            JOIN media_items i ON i.id = u.media_item_id
        """
        upcoming = await self.db.fetchall(
            f"{base_sql} WHERE aq.status = 'scheduled' ORDER BY aq.scheduled_fetch_at ASC"
        )
        recent = await self.db.fetchall(
            f"{base_sql} WHERE aq.status != 'scheduled' ORDER BY aq.updated_at DESC LIMIT 20"
        )
        return {
            "upcoming": [dict(r) for r in upcoming],
            "recent": [dict(r) for r in recent],
        }

    async def sync_jellyfin_watched_state(self) -> int:
        """Pull played timestamps from Jellyfin users into media_units."""
        users = await self.jellyfin_client.get_users()
        updated = 0
        now = time.time()
        for user in users:
            uid_str = str(user.get("Id") or "").strip()
            if not uid_str:
                continue
            played_items = await self.jellyfin_client.get_played_items(uid_str)
            for item in played_items:
                unit_id = await self._resolve_unit_id(
                    media_type=item["media_type"],
                    tmdb_id=item.get("tmdb_id"),
                    imdb_id=item.get("imdb_id"),
                    season=int(item.get("season") or 0),
                    episode=int(item.get("episode") or 0),
                )
                if unit_id is None:
                    continue
                played_ts = item.get("last_played_at")
                await self.db.execute(
                    """
                    UPDATE media_units
                    SET watch_completed = CASE WHEN ? THEN 1 ELSE watch_completed END,
                        last_played_at = CASE
                            WHEN ? IS NOT NULL THEN MAX(COALESCE(last_played_at, 0), ?)
                            ELSE last_played_at
                        END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        1 if item.get("played") else 0,
                        played_ts,
                        played_ts or 0.0,
                        now,
                        unit_id,
                    ),
                )
                updated += 1
        return updated

    async def run_janitor(self, *, force: bool = False) -> dict[str, Any]:
        """Purge expired local downloads strictly via SQLite timestamps (immune to Jan-2020 mtime)."""
        jan_cfg = await self.settings_repo.get_section("janitor")
        if not jan_cfg.get("enabled", True) and not force:
            return {"skipped": True, "purged": 0, "freed_bytes": 0}

        unwatched_sec = float(jan_cfg.get("unwatched_retention_days", 30)) * 86400.0
        completed_sec = float(jan_cfg.get("completed_retention_days", 7)) * 86400.0

        await self.sync_jellyfin_watched_state()

        now = time.time()
        rows = await self.db.fetchall(
            """
            SELECT u.*, i.title, i.media_type
            FROM media_units u
            JOIN media_items i ON i.id = u.media_item_id
            WHERE u.local_video_path IS NOT NULL
            """
        )

        purged = 0
        freed_bytes = 0
        for row in rows:
            unit_id = int(row["id"])
            downloaded_at = row["downloaded_at"]
            if downloaded_at is None:
                # Safety guard: initialize missing SQLite timestamp instead of guessing from mtime
                await self.db.execute(
                    "UPDATE media_units SET downloaded_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, unit_id),
                )
                continue

            last_played = row["last_played_at"]
            watch_completed = int(row["watch_completed"] or 0)

            reason: str | None = None
            if (
                watch_completed == 1
                and last_played is not None
                and (now - float(last_played)) >= completed_sec
            ):
                days = round((now - float(last_played)) / 86400.0, 1)
                reason = f"Watched {days}d ago (limit {int(completed_sec // 86400)}d)"
            elif last_played is None and (now - float(downloaded_at)) >= unwatched_sec:
                days = round((now - float(downloaded_at)) / 86400.0, 1)
                reason = f"Unwatched for {days}d (limit {int(unwatched_sec // 86400)}d)"

            if reason is None:
                continue

            size_before = int(row["local_video_size_bytes"] or 0)
            deleted = await self.download_manager.delete_local_video(unit_id)
            if deleted:
                freed_bytes += size_before
            purged += 1

            label = (
                f"{row['title']} S{int(row['season']):02d}E{int(row['episode']):02d}"
                if row["media_type"] == "tv"
                else str(row["title"])
            )
            await self.db.execute(
                """
                INSERT INTO activity_events (category, action, title, detail, metadata_json, created_at)
                VALUES ('janitor', 'purge', ?, ?, ?, ?)
                """,
                (
                    label,
                    reason,
                    json.dumps(
                        {"stream_key": row["stream_key"], "freed_bytes": size_before}
                    ),
                    now,
                ),
            )
            self._log(
                "INFO",
                "Janitor purged local video",
                {"stream_key": row["stream_key"], "reason": reason, "freed_bytes": size_before},
            )

        if purged > 0 and self.date_sync is not None:
            self.date_sync.schedule_sync()

        return {
            "skipped": False,
            "purged": purged,
            "freed_bytes": freed_bytes,
            "freed_gb": round(freed_bytes / (1024**3), 2),
        }
