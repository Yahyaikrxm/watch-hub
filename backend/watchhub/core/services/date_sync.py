"""Hardened UID-1000 debounced A->Z Jan-2020 Jellyfin & Infuse date normalizer."""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from watchhub.config import SettingsRepository
from watchhub.core.services.jellyfin import JellyfinClient
from watchhub.core.services.log_store import StructuredLogStore

BASE_EPOCH = datetime(2020, 1, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp()
WINDOW_START_EPOCH = datetime(2015, 1, 1, 0, 0, 0, tzinfo=timezone.utc).timestamp()
WINDOW_END_EPOCH = datetime(2020, 12, 31, 0, 0, 0, tzinfo=timezone.utc).timestamp()
_SORT_ALPHABET = " 0123456789abcdefghijklmnopqrstuvwxyz"
_SORT_CHAR_MAP = {ch: idx for idx, ch in enumerate(_SORT_ALPHABET)}
_SORT_BASE = len(_SORT_ALPHABET)
_SORT_PREFIX_LEN = 10
_SORT_MAX_RANK = (_SORT_BASE**_SORT_PREFIX_LEN) - 1
_LEADING_ARTICLE_RE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)
_SEASON_DIR_RE = re.compile(r"^Season\s+(\d+)$", re.IGNORECASE)
_EPISODE_FILE_RE = re.compile(r"S(\d{1,2})E(\d{1,3})", re.IGNORECASE)


def clean_sort_name(name: str) -> str:
    """Strip leading articles ('The', 'A', 'An') only; preserve mid-title words."""
    stripped = str(name or "").strip()
    without_year = re.sub(r"\s*\(\d{4}\)\s*$", "", stripped).strip()
    no_article = _LEADING_ARTICLE_RE.sub("", without_year).strip()
    return no_article.lower()


def escape_like(value: str) -> str:
    """Escape SQL LIKE wildcards (\\, %, _) safely."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def compute_title_timestamp(name: str) -> float:
    """Deterministically map a title/sort-name into [2015-01-01, 2020-12-31] (A=newest, Z=oldest).

    Depends strictly on the item's own sort name — never on library size or rank —
    so adding/removing items never reshuffles timestamps of existing media.
    """
    norm = clean_sort_name(name)
    rank = 0
    for i in range(_SORT_PREFIX_LEN):
        ch = norm[i] if i < len(norm) else " "
        digit = _SORT_CHAR_MAP.get(ch, 0)
        rank = (rank * _SORT_BASE) + digit
    fraction = rank / _SORT_MAX_RANK
    span = WINDOW_END_EPOCH - WINDOW_START_EPOCH
    return float(int(round(WINDOW_END_EPOCH - (fraction * span))))


def compute_episode_timestamp(base_ts: float, season: int, episode: int) -> float:
    """Compute collision-free episode timestamp supporting Season 0 and >60-episode seasons."""
    return float(base_ts) + (int(season) * 1000) + int(episode)


def _utime_if_changed(path: Path, target_ts: float) -> bool:
    """Only call os.utime when mtime actually differs so Jellyfin inotify isn't flooded."""
    try:
        current_mtime = path.stat().st_mtime
        if abs(current_mtime - target_ts) <= 1.5:
            return False
        os.utime(path, (target_ts, target_ts))
        return True
    except OSError:
        return False


def stamp_path_deterministic(
    path: Path,
    title: str,
    *,
    media_type: str = "movie",
    season: int = 0,
    episode: int = 0,
) -> float:
    """Stamp a file (typically a .tmp/.part before atomic rename) with its permanent A->Z mtime."""
    base_ts = compute_title_timestamp(title)
    target_ts = (
        compute_episode_timestamp(base_ts, season, episode)
        if media_type == "tv" and (season > 0 or episode > 0)
        else base_ts
    )
    _utime_if_changed(path, target_ts)
    return target_ts


class DateSyncService:
    """Enforces A->Z reverse-chronological Jan-2020 mtimes + Jellyfin BaseItems dates as UID 1000."""

    def __init__(
        self,
        *,
        movies_dir: Path,
        shows_dir: Path,
        jellyfin_data_dir: Path,
        settings_repo: SettingsRepository,
        jellyfin_client: JellyfinClient,
        log_store: StructuredLogStore | None = None,
    ) -> None:
        self.movies_dir = Path(movies_dir)
        self.shows_dir = Path(shows_dir)
        self.jellyfin_data_dir = Path(jellyfin_data_dir)
        self.settings_repo = settings_repo
        self.jellyfin_client = jellyfin_client
        self.log_store = log_store

        self._sync_lock = asyncio.Lock()
        self._debounce_task: asyncio.Task[None] | None = None

    def _log(self, level: str, msg: str, ctx: dict[str, Any] | None = None) -> None:
        if self.log_store is not None:
            self.log_store.log("datesync", level, msg, ctx)

    def _read_db_sort_names(self, jf_db: Path) -> dict[tuple[str, str], str]:
        sort_map: dict[tuple[str, str], str] = {}
        if not jf_db.is_file():
            return sort_map
        try:
            with sqlite3.connect(f"file:{jf_db}?mode=ro", uri=True, timeout=10.0) as conn:
                cur = conn.execute(
                    "SELECT Path, SortName FROM BaseItems WHERE Type IN ('MediaBrowser.Controller.Entities.Movies.Movie', 'MediaBrowser.Controller.Entities.TV.Series') AND SortName IS NOT NULL"
                )
                for raw_path, sort_name in cur.fetchall():
                    if not raw_path or not sort_name:
                        continue
                    p = Path(str(raw_path))
                    low = str(raw_path).lower()
                    lib_type = "tv" if "/shows/" in low else "movie"
                    folder_name = p.parent.name if p.suffix else p.name
                    if folder_name:
                        sort_map[(lib_type, folder_name)] = str(sort_name).lower()
        except sqlite3.Error:
            pass
        return sort_map

    def _sync_blocking(self) -> dict[str, int]:
        jf_db = self.jellyfin_data_dir / "jellyfin.db"
        if not jf_db.is_file():
            alt_db = self.jellyfin_data_dir / "data" / "jellyfin.db"
            if alt_db.is_file():
                jf_db = alt_db

        db_sort_names = self._read_db_sort_names(jf_db)
        entries: list[tuple[str, str, Path]] = []

        for lib_type, root in (("movie", self.movies_dir), ("tv", self.shows_dir)):
            if not root.is_dir():
                continue
            for item in root.iterdir():
                if item.is_dir() and not item.name.startswith("."):
                    sort_key = db_sort_names.get(
                        (lib_type, item.name), clean_sort_name(item.name)
                    )
                    entries.append((sort_key, lib_type, item))

        entries.sort(key=lambda e: (e[0], e[2].name.lower()))
        total = len(entries)
        updated_files = 0
        db_updates: list[tuple[str, str, str]] = []

        for sort_key, lib_type, folder_path in entries:
            # Deterministic title-derived timestamp: A = late 2020 (newest), Z = 2015 (oldest)
            base_ts = compute_title_timestamp(sort_key)
            iso_base = datetime.fromtimestamp(base_ts, tz=timezone.utc).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            _utime_if_changed(folder_path, base_ts)

            for root_str, dirs, files in os.walk(folder_path):
                curr_dir = Path(root_str)
                dir_ts = base_ts
                sm = _SEASON_DIR_RE.match(curr_dir.name)
                if sm:
                    dir_ts = compute_episode_timestamp(base_ts, int(sm.group(1)), 0)
                if curr_dir != folder_path:
                    _utime_if_changed(curr_dir, dir_ts)

                for fname in files:
                    fpath = curr_dir / fname
                    ftarget = dir_ts
                    if lib_type == "tv":
                        em = _EPISODE_FILE_RE.search(fname)
                        if em:
                            ftarget = compute_episode_timestamp(
                                base_ts, int(em.group(1)), int(em.group(2))
                            )
                    if _utime_if_changed(fpath, ftarget):
                        updated_files += 1

            db_updates.append((iso_base, lib_type, folder_path.name))

        db_rows_updated = 0
        if jf_db.is_file() and db_updates:
            try:
                with sqlite3.connect(jf_db, timeout=10.0) as conn:
                    for iso_ts, lib_type, folder_name in db_updates:
                        escaped_folder = escape_like(folder_name)
                        lib_segment = "shows" if lib_type == "tv" else "movies"
                        pattern = f"%/{lib_segment}/{escaped_folder}%"
                        cur = conn.execute(
                            """
                            UPDATE BaseItems
                            SET DateCreated = ?, DateModified = ?
                            WHERE Path LIKE ? ESCAPE '\\'
                              AND (DateCreated IS NULL OR DateModified IS NULL OR DateCreated != ? OR DateModified != ?)
                            """,
                            (iso_ts, iso_ts, pattern, iso_ts, iso_ts),
                        )
                        db_rows_updated += max(0, cur.rowcount)
                    conn.commit()
            except sqlite3.Error as exc:
                self._log("WARNING", "Jellyfin DB date update skipped", {"error": str(exc)})

        return {
            "items": total,
            "files_updated": updated_files,
            "db_rows_updated": db_rows_updated,
        }

    async def sync_now(self) -> dict[str, Any]:
        """Run A->Z timestamp sync under serialization lock and refresh Jellyfin."""
        cfg = await self.settings_repo.get_section("datesync")
        if not cfg.get("enabled", True):
            return {"skipped": True, "items": 0, "files_updated": 0}

        async with self._sync_lock:
            stats = await asyncio.to_thread(self._sync_blocking)
            refreshed = await self.jellyfin_client.trigger_library_refresh()
            stats["jellyfin_refreshed"] = refreshed
            self._log("INFO", "Completed A->Z media date sync", stats)
            return stats

    def schedule_sync(self) -> None:
        """Schedule a debounced A->Z date sync coalescing rapid writes."""
        if self._debounce_task is not None and not self._debounce_task.done():
            self._debounce_task.cancel()

        async def _debounced() -> None:
            try:
                cfg = await self.settings_repo.get_section("datesync")
                delay = max(0.5, float(cfg.get("debounce_seconds", 5.0)))
                await asyncio.sleep(delay)
                await self.sync_now()
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                self._log("ERROR", "Debounced date sync failed", {"error": str(exc)})

        self._debounce_task = asyncio.create_task(_debounced())

    async def shutdown(self) -> None:
        if self._debounce_task is not None and not self._debounce_task.done():
            self._debounce_task.cancel()
            try:
                await self._debounce_task
            except asyncio.CancelledError:
                pass
