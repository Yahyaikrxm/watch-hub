"""Background and on-demand stream selection and .strm installation service."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.services.letterboxd import is_newly_released_movie
from watchhub.core.services.log_store import StructuredLogStore
from watchhub.core.services.scorer import pick_best_candidate, score_candidates
from watchhub.core.services.scrapers import StreamScraper, parse_release
from watchhub.core.services.strm_manager import StrmManager, notify_fastplay_invalidate
from watchhub.core.services.tmdb import TMDBClient, ensure_media_unit, upsert_media_item
from watchhub.core.services.torbox import TorBoxClient
from watchhub.db.database import Database
from watchhub.db.models import StreamCandidate
from watchhub.fastplay.cache_engine import validate_info_hash


class MediaFetcherService:
    """Connects TMDB, parallel scrapers, scorer, TorBox, STRM files, and Fast-Play."""

    def __init__(
        self,
        *,
        db: Database,
        settings: AppSettings,
        settings_repo: SettingsRepository,
        tmdb_client: TMDBClient,
        scraper: StreamScraper,
        torbox_client: TorBoxClient,
        strm_manager: StrmManager,
        http_client: httpx.AsyncClient,
        log_store: StructuredLogStore | None = None,
        date_sync: Any | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.settings_repo = settings_repo
        self.tmdb_client = tmdb_client
        self.scraper = scraper
        self.torbox_client = torbox_client
        self.strm_manager = strm_manager
        self.http_client = http_client
        self.log_store = log_store
        self.date_sync = date_sync

    def _log(self, level: str, msg: str, ctx: dict[str, Any] | None = None) -> None:
        if self.log_store is not None:
            self.log_store.log("fetcher", level, msg, ctx)

    async def select_and_install_stream(
        self,
        media_unit_id: int,
        candidate: StreamCandidate,
        *,
        manual_override: bool = False,
    ) -> dict[str, Any]:
        """Install selected candidate as primary stream, write clean .strm, and invalidate Fast-Play."""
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

        clean_hash = validate_info_hash(candidate.info_hash)
        scorer_cfg = await self.settings_repo.get_section("scorer")
        only_cached = bool(scorer_cfg.get("only_cached", True))
        enforce_cached = False if (manual_override and not candidate.is_cached) else only_cached

        resolved_file_id = candidate.file_id
        resolved_size_bytes = int(candidate.size_bytes or 0)
        if self.settings.torbox_api_key.strip():
            added = await self.torbox_client.add_torrent(
                clean_hash,
                name=str(unit_row["title"]),
                only_if_cached=enforce_cached,
            )
            if added is None:
                raise RuntimeError(f"TorBox rejected uncached torrent {clean_hash}")
            if str(unit_row["media_type"]) == "tv":
                ep_file = await self.torbox_client.resolve_episode_file(
                    clean_hash,
                    season=int(unit_row["season"]),
                    episode=int(unit_row["episode"]),
                )
                if ep_file is None:
                    raise LookupError(
                        f"Torrent {clean_hash} does not contain S{int(unit_row['season']):02d}E{int(unit_row['episode']):02d}"
                    )
                resolved_file_id = int(ep_file["file_id"])
                if int(ep_file.get("size_bytes") or 0) > 0:
                    resolved_size_bytes = int(ep_file["size_bytes"])

        parsed = parse_release(candidate.release_name)
        resolution = candidate.resolution or parsed.resolution
        hdr = candidate.hdr or parsed.hdr
        audio = candidate.audio or parsed.audio
        codec = candidate.codec or parsed.codec
        source_badge = candidate.source_badge or parsed.source_badge

        strm_path = self.strm_manager.write_strm(
            str(unit_row["media_type"]),
            str(unit_row["title"]),
            unit_row["year"],
            str(unit_row["stream_key"]),
            season=int(unit_row["season"]),
            episode=int(unit_row["episode"]),
            source_badge=source_badge,
            previous_strm_path=unit_row["strm_path"],
        )
        strm_hidden = 0
        if unit_row["local_video_path"]:
            self.strm_manager.hide_strm(strm_path)
            strm_hidden = 1

        now = time.time()
        await self.db.execute(
            """
            UPDATE media_units
            SET active_info_hash = ?,
                active_file_id = ?,
                active_release_name = ?,
                active_size_bytes = CASE WHEN ? > 0 THEN ? ELSE active_size_bytes END,
                active_resolution = ?,
                active_hdr = ?,
                active_audio = ?,
                active_codec = ?,
                active_source_badge = ?,
                manual_override = ?,
                strm_path = ?,
                strm_hidden = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                clean_hash,
                resolved_file_id,
                candidate.release_name,
                resolved_size_bytes,
                resolved_size_bytes,
                resolution or None,
                hdr,
                audio,
                codec,
                source_badge,
                1 if manual_override else int(unit_row["manual_override"]),
                str(strm_path),
                strm_hidden,
                now,
                int(media_unit_id),
            ),
        )

        await notify_fastplay_invalidate(
            self.http_client,
            self.settings.fast_play_internal_url,
            str(unit_row["stream_key"]),
        )
        if self.date_sync is not None:
            self.date_sync.schedule_sync()

        await self.db.execute(
            """
            INSERT INTO activity_events (category, action, title, detail, metadata_json, created_at)
            VALUES ('fetcher', 'select_stream', ?, ?, ?, ?)
            """,
            (
                str(unit_row["title"]),
                f"{'Pinned' if manual_override else 'Selected'} {resolution or 'stream'} ({source_badge or 'Stream'})",
                json.dumps(
                    {
                        "stream_key": unit_row["stream_key"],
                        "info_hash": clean_hash,
                        "manual_override": manual_override,
                    }
                ),
                now,
            ),
        )

        updated = await self.db.fetchone(
            "SELECT * FROM media_units WHERE id = ?", (int(media_unit_id),)
        )
        assert updated is not None
        return dict(updated)

    async def fetch_streams_for_unit(
        self,
        media_type: str,
        tmdb_id: int,
        *,
        season: int = 0,
        episode: int = 0,
        include_rejected: bool = False,
    ) -> list[StreamCandidate]:
        """Scrape, check TorBox cache, score, and return ranked StreamCandidates."""
        item_row = await self.db.fetchone(
            "SELECT * FROM media_items WHERE media_type = ? AND tmdb_id = ?",
            (media_type, int(tmdb_id)),
        )
        if item_row is None or not item_row["imdb_id"] or item_row["runtime_minutes"] is None:
            details = (
                await self.tmdb_client.get_tv_details(int(tmdb_id))
                if media_type == "tv"
                else await self.tmdb_client.get_movie_details(int(tmdb_id))
            )
            item_id = await upsert_media_item(self.db, details)
            item_row = await self.db.fetchone(
                "SELECT * FROM media_items WHERE id = ?", (item_id,)
            )
        assert item_row is not None

        imdb_id = item_row["imdb_id"]
        if not imdb_id:
            return []

        eff_season = 0 if media_type == "movie" else int(season)
        eff_episode = 0 if media_type == "movie" else int(episode)
        unit_row = await self.db.fetchone(
            """
            SELECT active_info_hash, runtime_minutes FROM media_units
            WHERE media_item_id = ? AND season = ? AND episode = ?
            """,
            (int(item_row["id"]), eff_season, eff_episode),
        )
        active_hash = unit_row["active_info_hash"] if unit_row is not None else None
        runtime_min = (
            unit_row["runtime_minutes"]
            if unit_row is not None and unit_row["runtime_minutes"]
            else item_row["runtime_minutes"]
        )

        raw_candidates = await self.scraper.fetch_candidates(
            str(imdb_id),
            media_type=media_type,
            title=str(item_row["title"]),
            original_title=item_row["original_title"],
            year=item_row["year"],
            season=eff_season if media_type == "tv" else None,
            episode=eff_episode if media_type == "tv" else None,
            torbox_api_key=self.settings.torbox_api_key,
        )
        if not raw_candidates:
            return []

        cached_hashes = await self.torbox_client.check_cached(
            [c.info_hash for c in raw_candidates]
        )
        scorer_cfg = await self.settings_repo.get_section("scorer")
        scored = score_candidates(
            raw_candidates,
            cached_hashes=cached_hashes,
            media_type=media_type,
            title=str(item_row["title"]),
            original_title=item_row["original_title"],
            original_language=item_row["original_language"],
            year=item_row["year"],
            runtime_minutes=runtime_min,
            season=eff_season if media_type == "tv" else None,
            episode=eff_episode if media_type == "tv" else None,
            scorer_settings=scorer_cfg,
            active_info_hash=active_hash,
        )
        if include_rejected:
            return scored
        return [c for c in scored if c.rejected_reason in (None, "not_cached")]

    async def fetch_best_for_unit(
        self, media_unit_id: int, *, respect_manual_override: bool = True
    ) -> StreamCandidate | None:
        """Pick and install the best stream for a media_unit."""
        row = await self.db.fetchone(
            """
            SELECT u.*, i.media_type, i.tmdb_id
            FROM media_units u
            JOIN media_items i ON i.id = u.media_item_id
            WHERE u.id = ?
            """,
            (int(media_unit_id),),
        )
        if row is None:
            return None
        if respect_manual_override and int(row["manual_override"]) == 1:
            return None

        candidates = await self.fetch_streams_for_unit(
            str(row["media_type"]),
            int(row["tmdb_id"]),
            season=int(row["season"]),
            episode=int(row["episode"]),
            include_rejected=False,
        )
        eligible = [c for c in candidates if c.rejected_reason is None]
        if not eligible:
            best = pick_best_candidate(candidates)
            if best is None:
                return None
            eligible = [best]

        for cand in eligible[:5]:
            try:
                await self.select_and_install_stream(
                    int(media_unit_id), cand, manual_override=False
                )
                return cand
            except Exception as exc:
                self._log(
                    "WARNING",
                    "Candidate install failed, trying next eligible stream",
                    {"media_unit_id": media_unit_id, "info_hash": cand.info_hash, "error": str(exc)},
                )
        return None

    async def sync_watchlist_streams(self) -> dict[str, int]:
        """Ensure all active watchlist movies and aired TV episodes have valid streams."""
        lb_cfg = await self.settings_repo.get_section("letterboxd")
        digital_gate = bool(lb_cfg.get("digital_release_gate", True))
        today_iso = datetime.now(timezone.utc).date().isoformat()

        items = await self.db.fetchall(
            "SELECT * FROM media_items WHERE in_watchlist = 1 ORDER BY added_at DESC"
        )
        fetched = 0
        skipped = 0

        for item in items:
            mtype = str(item["media_type"])
            tmdb_id = int(item["tmdb_id"])
            item_id = int(item["id"])

            if mtype == "movie":
                if (
                    digital_gate
                    and item["watchlist_source"] == "letterboxd"
                    and is_newly_released_movie(item["year"], item["release_date"])
                    and not int(item["streaming_available"])
                ):
                    skipped += 1
                    continue

                unit = await ensure_media_unit(
                    self.db,
                    media_item_id=item_id,
                    media_type="movie",
                    tmdb_id=tmdb_id,
                    runtime_minutes=item["runtime_minutes"],
                )
                needs_stream = not unit["active_info_hash"] or (
                    not unit["local_video_path"]
                    and (not unit["strm_path"] or not Path(unit["strm_path"]).is_file())
                )
                if needs_stream:
                    chosen = await self.fetch_best_for_unit(int(unit["id"]))
                    if chosen is not None:
                        fetched += 1
                continue

            # TV Show: iterate regular aired seasons (Season 0 handled on-demand via API)
            try:
                details = await self.tmdb_client.get_tv_details(tmdb_id)
                await upsert_media_item(self.db, details)
            except Exception:
                continue

            for season_meta in details.get("seasons") or []:
                s_num = int(season_meta["season_number"])
                if s_num <= 0:
                    continue
                try:
                    episodes = await self.tmdb_client.get_tv_season(tmdb_id, s_num)
                except Exception:
                    continue
                for ep in episodes:
                    air_date = ep.get("air_date")
                    if air_date and str(air_date)[:10] > today_iso:
                        continue
                    unit = await ensure_media_unit(
                        self.db,
                        media_item_id=item_id,
                        media_type="tv",
                        tmdb_id=tmdb_id,
                        season=s_num,
                        episode=int(ep["episode"]),
                        episode_title=ep.get("episode_title"),
                        air_date=air_date,
                        runtime_minutes=ep.get("runtime_minutes") or item["runtime_minutes"],
                    )
                    needs_stream = not unit["active_info_hash"] or (
                        not unit["local_video_path"]
                        and (not unit["strm_path"] or not Path(unit["strm_path"]).is_file())
                    )
                    if needs_stream:
                        chosen = await self.fetch_best_for_unit(int(unit["id"]))
                        if chosen is not None:
                            fetched += 1

        return {"items": len(items), "fetched": fetched, "skipped": skipped}
