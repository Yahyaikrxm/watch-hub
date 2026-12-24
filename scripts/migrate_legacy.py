#!/usr/bin/env python3
"""Idempotent legacy migration tool importing old Watch services into Watch Hub."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from watchhub.config import SettingsRepository
from watchhub.core.services.scrapers import parse_release
from watchhub.core.services.tmdb import TMDBClient, make_stream_key, upsert_media_item
from watchhub.db.database import Database
from watchhub.db.migrations import run_migrations
from watchhub.fastplay.cache_engine import validate_info_hash

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".ts", ".webm"}
MIN_VIDEO_BYTES = 30 * 1024 * 1024
_TITLE_YEAR_DIR_RE = re.compile(r"^(?P<title>.+?)\s*\((?P<year>\d{4})\)$")
_SEASON_EP_RE = re.compile(r"S(?P<season>\d{1,2})E(?P<episode>\d{1,3})", re.IGNORECASE)
_ALT_SEASON_EP_RE = re.compile(r"s(?P<season>\d{1,2})e(?P<episode>\d{1,3})", re.IGNORECASE)


@dataclass
class MigrationStats:
    mode: str = "dry-run"
    backups_copied: int = 0
    env_written: bool = False
    settings_imported: int = 0
    exclusions_imported: int = 0
    media_items_imported: int = 0
    media_items_enriched: int = 0
    media_units_imported: int = 0
    manual_overrides_preserved: int = 0
    local_videos_protected: int = 0
    strm_rewritten: int = 0
    caches_migrated: int = 0
    scattered_files_cleaned: int = 0
    duplicate_dirs_merged: int = 0
    permission_warnings: list[str] = field(default_factory=list)


def _norm_title(title: str | None) -> str:
    cleaned = re.sub(r"\s*\(\d{4}\)\s*$", "", str(title or "").strip())
    return re.sub(r"[^a-z0-9]+", "", cleaned.lower())


def _safe_int_year(raw: Any) -> int | None:
    if raw is None:
        return None
    m = re.match(r"^\s*(\d{4})", str(raw))
    return int(m.group(1)) if m else None


def _synthetic_tmdb_id(media_type: str, title: str, year: int | None) -> int:
    seed = f"{media_type}:{_norm_title(title)}:{year or 0}".encode("utf-8")
    return -(100000 + (zlib.crc32(seed) % 900_000_000))


def _parse_dir_title_year(folder_name: str) -> tuple[str, int | None]:
    m = _TITLE_YEAR_DIR_RE.match(folder_name.strip())
    if m:
        return m.group("title").strip(), int(m.group("year"))
    return folder_name.strip(), None


def _container_media_path(path: Path, host_root: Path, container_prefix: str) -> str:
    rel = path.relative_to(host_root).as_posix()
    return f"{container_prefix.rstrip('/')}/{rel}"


def _extract_env_secrets(legacy_root: Path, probe_script_root: Path | None = None) -> dict[str, str]:
    """Silently gather API keys from legacy compose/json configs without printing them."""
    found = {"TMDB_API_KEY": "", "TORBOX_API_KEY": "", "JELLYFIN_API_KEY": ""}

    # 1. JSON configs
    lb_cfg = legacy_root / "letterboxd-sync" / "data" / "config.json"
    if lb_cfg.is_file():
        try:
            data = json.loads(lb_cfg.read_text(encoding="utf-8"))
            if data.get("tmdb_api_key"):
                found["TMDB_API_KEY"] = str(data["tmdb_api_key"]).strip()
        except Exception:
            pass

    tf_cfg = legacy_root / "torrent-fetcher" / "data" / "config.json"
    if tf_cfg.is_file():
        try:
            data = json.loads(tf_cfg.read_text(encoding="utf-8"))
            if data.get("torbox_api_key"):
                found["TORBOX_API_KEY"] = str(data["torbox_api_key"]).strip()
            if not found["TMDB_API_KEY"] and data.get("tmdb_api_key"):
                found["TMDB_API_KEY"] = str(data["tmdb_api_key"]).strip()
        except Exception:
            pass

    # 2. web-dashboard docker-compose.yml environment lines
    wd_compose = legacy_root / "web-dashboard" / "docker-compose.yml"
    if wd_compose.is_file():
        try:
            text = wd_compose.read_text(encoding="utf-8")
            for key in tuple(found):
                if found[key]:
                    continue
                m = re.search(rf"{key}\s*=\s*['\"]?([^'\"\s#]+)", text)
                if m:
                    found[key] = m.group(1).strip()
        except Exception:
            pass

    # 3. media_date_sync.py fallback
    script_candidates = []
    if probe_script_root is not None:
        script_candidates.append(probe_script_root / "scripts" / "media_date_sync.py")
    script_candidates.append(legacy_root / "scripts" / "media_date_sync.py")
    for sp in script_candidates:
        if sp.is_file() and not found["JELLYFIN_API_KEY"]:
            try:
                text = sp.read_text(encoding="utf-8")
                m = re.search(
                    r'JELLYFIN_API_KEY\s*=\s*os\.getenv\([^,]+,\s*["\']([^"\']+)["\']',
                    text,
                )
                if m:
                    found["JELLYFIN_API_KEY"] = m.group(1).strip()
            except Exception:
                pass

    return found


def _write_env_file(env_out: Path, secrets_map: dict[str, str], fast_play_host: str) -> None:
    lines = [
        f"TMDB_API_KEY={secrets_map.get('TMDB_API_KEY', '')}",
        f"TORBOX_API_KEY={secrets_map.get('TORBOX_API_KEY', '')}",
        f"JELLYFIN_API_KEY={secrets_map.get('JELLYFIN_API_KEY', '')}",
        "JELLYFIN_URL=http://127.0.0.1:8096",
        f"FAST_PLAY_PUBLIC_HOST={fast_play_host.strip().rstrip('/')}",
        "FAST_PLAY_INTERNAL_URL=http://127.0.0.1:8899",
        "CORE_PORT=3000",
        "FAST_PLAY_PORT=8899",
        "LOG_LEVEL=INFO",
    ]
    env_out.parent.mkdir(parents=True, exist_ok=True)
    tmp = env_out.with_name(f".{env_out.name}.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, env_out)
    os.chmod(env_out, 0o600)


def _merge_duplicate_show_dir(
    shows_dir: Path, stats: MigrationStats
) -> None:
    src = shows_dir / "Dead-End Job"
    dst = shows_dir / "Dead-End Job (2026)"
    if not (src.is_dir() and dst.is_dir()):
        return

    moved_any = False
    for child in list(src.rglob("*")):
        rel = child.relative_to(src)
        target = dst / rel
        if child.is_dir():
            if not target.exists():
                try:
                    target.mkdir(parents=True, exist_ok=True)
                except PermissionError:
                    stats.permission_warnings.append(str(child))
            continue
        if target.exists():
            # Keep target if already present, remove duplicate source strm/junk if possible
            try:
                child.unlink()
            except PermissionError:
                stats.permission_warnings.append(str(child))
        else:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(child), str(target))
                moved_any = True
            except PermissionError:
                stats.permission_warnings.append(str(child))

    # Clean empty dirs bottom-up
    for sub in sorted(src.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if sub.is_dir():
            try:
                if not any(sub.iterdir()):
                    sub.rmdir()
            except PermissionError:
                stats.permission_warnings.append(str(sub))
    try:
        if src.exists() and not any(src.iterdir()):
            src.rmdir()
            moved_any = True
    except PermissionError:
        stats.permission_warnings.append(str(src))
    if moved_any:
        stats.duplicate_dirs_merged += 1


def _load_media_probes(probes_db: Path) -> dict[tuple[str, int | None, int, int], dict[str, Any]]:
    probes: dict[tuple[str, int | None, int, int], dict[str, Any]] = {}
    if not probes_db.is_file():
        return probes
    try:
        with sqlite3.connect(f"file:{probes_db}?mode=ro", uri=True, timeout=5.0) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT * FROM media_probes").fetchall()
            for r in rows:
                norm_t = _norm_title(r["title"])
                yr = _safe_int_year(r["year"])
                s = int(r["season"] or 0)
                e = int(r["episode"] or 0)
                hdr = r["hdr_format"]
                if r["is_dolby_vision"]:
                    hdr = "DV/HDR10" if r["is_hdr"] else "DV"
                audio = r["audio_codec"]
                if r["is_atmos"] and audio:
                    audio = f"{audio} Atmos"
                size_bytes = None
                if r["raw_info"]:
                    try:
                        raw = json.loads(str(r["raw_info"]))
                        size_val = (raw.get("format") or {}).get("size")
                        if size_val:
                            size_bytes = int(size_val)
                    except Exception:
                        pass
                res = r["resolution"]
                if res == "4K UHD":
                    res = "2160p"
                probes[(norm_t, yr, s, e)] = {
                    "info_hash": r["info_hash"],
                    "codec": r["video_codec"],
                    "resolution": res,
                    "hdr": hdr,
                    "audio": audio,
                    "size_bytes": size_bytes,
                }
    except sqlite3.Error:
        pass
    return probes


async def run_migration(
    *,
    execute: bool,
    enrich_tmdb: bool,
    legacy_root: Path,
    movies_dir: Path,
    shows_dir: Path,
    cache_dir: Path,
    data_dir: Path,
    env_out: Path,
    fast_play_host: str,
    db_movies_prefix: str,
    db_shows_prefix: str,
    probes_db_path: Path | None = None,
) -> MigrationStats:
    stats = MigrationStats(mode="execute" if execute else "dry-run")

    docs_dir = legacy_root / "Documents"
    watchlist_file = docs_dir / "watchlist.json"
    excluded_file = docs_dir / "excluded_media.json"
    synced_file = legacy_root / "torrent-fetcher" / "data" / "synced_history.json"
    auto_file = legacy_root / "web-dashboard" / "backend" / "data" / "automation_config.json"
    airing_file = legacy_root / "web-dashboard" / "backend" / "data" / "airing_schedule.json"
    lb_cfg_file = legacy_root / "letterboxd-sync" / "data" / "config.json"
    tf_cfg_file = legacy_root / "torrent-fetcher" / "data" / "config.json"
    fp_cfg_file = legacy_root / "fast-play" / "config.json"

    watchlist_data = (
        json.loads(watchlist_file.read_text(encoding="utf-8"))
        if watchlist_file.is_file()
        else {"movies": [], "shows": []}
    )
    excluded_data = (
        json.loads(excluded_file.read_text(encoding="utf-8"))
        if excluded_file.is_file()
        else {"titles": [], "imdb_ids": [], "tmdb_ids": []}
    )
    synced_data = (
        json.loads(synced_file.read_text(encoding="utf-8"))
        if synced_file.is_file()
        else {"synced_items": {}}
    )
    synced_items: dict[str, Any] = synced_data.get("synced_items") or {}

    probe_root = probes_db_path.parent if probes_db_path else movies_dir.parent
    secrets_map = _extract_env_secrets(legacy_root, probe_script_root=probe_root)
    probes = _load_media_probes(probes_db_path or (movies_dir.parent / ".media_probes.db"))

    # Compute dry-run estimate cleanly before writing anything
    wl_movies = watchlist_data.get("movies") or []
    wl_shows = watchlist_data.get("shows") or []
    if not execute:
        stats.backups_copied = sum(
            1
            for p in (
                watchlist_file,
                excluded_file,
                synced_file,
                auto_file,
                airing_file,
                lb_cfg_file,
                fp_cfg_file,
            )
            if p.is_file()
        )
        stats.media_items_imported = len(wl_movies) + len(wl_shows)
        stats.exclusions_imported = (
            len(excluded_data.get("titles") or [])
            + len(excluded_data.get("imdb_ids") or [])
            + len(excluded_data.get("tmdb_ids") or [])
        )
        unit_est = 0
        manual_est = 0
        for entry in synced_items.values():
            eps = entry.get("episodes")
            if isinstance(eps, dict) and eps:
                for ep_entry in eps.values():
                    unit_est += 1
                    if ep_entry.get("manual_override"):
                        manual_est += 1
            else:
                unit_est += 1
                if entry.get("manual_override"):
                    manual_est += 1
        stats.media_units_imported = unit_est
        stats.manual_overrides_preserved = manual_est
        for root in (movies_dir, shows_dir):
            if not root.is_dir():
                continue
            for p in root.rglob("*"):
                if not p.is_file():
                    continue
                low = p.name.lower()
                if p.suffix.lower() in VIDEO_EXTENSIONS and p.stat().st_size >= MIN_VIDEO_BYTES:
                    stats.local_videos_protected += 1
                elif low.endswith(".strm") or low.endswith(".strm.hidden"):
                    stats.strm_rewritten += 1
                elif (
                    low.endswith(".cache")
                    or low.endswith(".tail.cache")
                    or low.endswith(".meta.json")
                    or p.name == ".fast_cache_stash.json"
                ):
                    stats.scattered_files_cleaned += 1
                    if low.endswith(".cache") and not low.endswith(".tail.cache"):
                        stats.caches_migrated += 1
        return stats

    # --- EXECUTE MODE ---
    data_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    # 1. Backups
    backup_dir = data_dir / "legacy_backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for src_p, dest_name in (
        (watchlist_file, "watchlist.json"),
        (excluded_file, "excluded_media.json"),
        (synced_file, "synced_history.json"),
        (auto_file, "automation_config.json"),
        (airing_file, "airing_schedule.json"),
        (lb_cfg_file, "letterboxd_config.json"),
        (fp_cfg_file, "fastplay_config.json"),
    ):
        if src_p.is_file():
            shutil.copy2(src_p, backup_dir / dest_name)
            stats.backups_copied += 1

    # 2. Write .env (chmod 600, silent)
    _write_env_file(env_out, secrets_map, fast_play_host)
    stats.env_written = True

    # 3. Merge duplicate show dir if both exist
    if shows_dir.is_dir():
        _merge_duplicate_show_dir(shows_dir, stats)

    # 4. Open SQLite DB & run migrations
    db = Database(data_dir / "watchhub.db")
    await db.connect()
    try:
        await run_migrations(db)
        settings_repo = SettingsRepository(db)

        # Import settings safely (strictly non-secret fields)
        if lb_cfg_file.is_file():
            lb_raw = json.loads(lb_cfg_file.read_text(encoding="utf-8"))
            users = lb_raw.get("letterboxd_users") or []
            if isinstance(users, list) and users:
                val = int(lb_raw.get("frequency_value") or 1)
                unit = str(lb_raw.get("frequency_unit") or "hours").lower()
                mins = val * 60 if "hour" in unit else val
                await settings_repo.patch_section(
                    "letterboxd",
                    {"users": [str(u) for u in users], "sync_interval_minutes": max(5, mins)},
                )
                stats.settings_imported += 1

        if tf_cfg_file.is_file():
            tf_raw = json.loads(tf_cfg_file.read_text(encoding="utf-8"))
            await settings_repo.patch_section(
                "scorer",
                {
                    "max_gb_per_hour": float(tf_raw.get("max_gb_per_hour") or 25.0),
                    "only_cached": bool(tf_raw.get("only_cached_torrents", True)),
                },
            )
            stats.settings_imported += 1

        if fp_cfg_file.is_file():
            fp_raw = json.loads(fp_cfg_file.read_text(encoding="utf-8"))
            cache_sec = fp_raw.get("cache") or {}
            ac_sec = fp_raw.get("auto_cache") or {}
            await settings_repo.patch_section(
                "fastplay",
                {
                    "head_seconds": int(cache_sec.get("default_cache_seconds") or 30),
                    "auto_cache_enabled": bool(ac_sec.get("enabled", True)),
                },
            )
            stats.settings_imported += 1

        if auto_file.is_file():
            auto_raw = json.loads(auto_file.read_text(encoding="utf-8"))
            ad = auto_raw.get("auto_downloader") or {}
            jn = auto_raw.get("janitor") or {}
            await settings_repo.patch_section(
                "automation",
                {
                    "enabled": bool(ad.get("enabled", True)),
                    "download_current_episode": bool(ad.get("download_current_episode", True)),
                },
            )
            await settings_repo.patch_section(
                "janitor",
                {
                    "enabled": bool(jn.get("enabled", True)),
                    "unwatched_retention_days": int(jn.get("unwatched_retention_days") or 30),
                },
            )
            stats.settings_imported += 2

        now = time.time()

        # Import exclusions (idempotent check)
        for title in excluded_data.get("titles") or []:
            norm_t = _norm_title(str(title))
            if not norm_t:
                continue
            exists = await db.fetchone(
                "SELECT id FROM exclusions WHERE normalized_title = ? AND tmdb_id IS NULL",
                (norm_t,),
            )
            if exists is None:
                await db.execute(
                    "INSERT INTO exclusions (media_type, tmdb_id, imdb_id, normalized_title, year, created_at) VALUES ('unknown', NULL, NULL, ?, NULL, ?)",
                    (norm_t, now),
                )
                stats.exclusions_imported += 1

        for imdb_id in excluded_data.get("imdb_ids") or []:
            exists = await db.fetchone("SELECT id FROM exclusions WHERE imdb_id = ?", (str(imdb_id),))
            if exists is None:
                await db.execute(
                    "INSERT INTO exclusions (media_type, tmdb_id, imdb_id, normalized_title, year, created_at) VALUES ('unknown', NULL, ?, ?, NULL, ?)",
                    (str(imdb_id), str(imdb_id).lower(), now),
                )
                stats.exclusions_imported += 1

        for tid in excluded_data.get("tmdb_ids") or []:
            exists = await db.fetchone("SELECT id FROM exclusions WHERE tmdb_id = ?", (int(tid),))
            if exists is None:
                await db.execute(
                    "INSERT INTO exclusions (media_type, tmdb_id, imdb_id, normalized_title, year, created_at) VALUES ('unknown', ?, NULL, ?, NULL, ?)",
                    (int(tid), f"tmdb_{tid}", now),
                )
                stats.exclusions_imported += 1

        # Helper for resolving TMDB metadata when enrich_tmdb is enabled
        tmdb_key = secrets_map.get("TMDB_API_KEY", "").strip()
        client: httpx.AsyncClient | None = None
        tmdb_client: TMDBClient | None = None
        if enrich_tmdb and tmdb_key:
            client = httpx.AsyncClient(timeout=httpx.Timeout(12.0), follow_redirects=True)
            tmdb_client = TMDBClient(client, tmdb_key, db=db)

        try:
            async def resolve_tmdb_summary(
                mtype: str,
                *,
                tmdb_id: int | None,
                imdb_id: str | None,
                title: str,
                year: int | None,
            ) -> dict[str, Any]:
                if tmdb_client is not None:
                    resolved_id = tmdb_id if (tmdb_id and tmdb_id > 0) else None
                    if resolved_id is None and imdb_id:
                        try:
                            found = await tmdb_client.find_by_imdb(imdb_id)
                            if found and found.get("tmdb_id"):
                                resolved_id = int(found["tmdb_id"])
                                mtype = str(found["media_type"])
                        except Exception:
                            pass
                    if resolved_id is None and title:
                        try:
                            hits = await tmdb_client.search_multi(title)
                            for h in hits:
                                if h.get("media_type") == mtype and (
                                    year is None or h.get("year") in (year, year - 1, year + 1)
                                ):
                                    resolved_id = int(h["tmdb_id"])
                                    break
                            if resolved_id is None and hits:
                                for h in hits:
                                    if h.get("media_type") == mtype:
                                        resolved_id = int(h["tmdb_id"])
                                        break
                        except Exception:
                            pass
                    if resolved_id:
                        try:
                            full = (
                                await tmdb_client.get_tv_details(resolved_id)
                                if mtype == "tv"
                                else await tmdb_client.get_movie_details(resolved_id)
                            )
                            stats.media_items_enriched += 1
                            return full
                        except Exception:
                            pass
                return {
                    "media_type": mtype,
                    "tmdb_id": (tmdb_id if (tmdb_id and tmdb_id > 0) else _synthetic_tmdb_id(mtype, title, year)),
                    "imdb_id": imdb_id,
                    "title": title,
                    "year": year,
                }

            # Lookups of media_items in DB
            by_imdb: dict[str, dict[str, Any]] = {}
            by_title_year: dict[tuple[str, str, int | None], dict[str, Any]] = {}
            by_title_only: dict[tuple[str, str], dict[str, Any]] = {}

            def _index_item(row_dict: dict[str, Any]) -> None:
                mtype = str(row_dict["media_type"])
                nt = _norm_title(row_dict["title"])
                yr = row_dict.get("year")
                if row_dict.get("imdb_id"):
                    by_imdb[str(row_dict["imdb_id"])] = row_dict
                by_title_year[(mtype, nt, yr)] = row_dict
                by_title_only[(mtype, nt)] = row_dict

            async def ensure_item_from_spec(
                mtype: str,
                *,
                tmdb_id: int | None,
                imdb_id: str | None,
                title: str,
                year: int | None,
                in_watchlist: bool,
                watchlist_source: str | None,
            ) -> dict[str, Any]:
                # Existing check in-memory first
                if imdb_id and imdb_id in by_imdb:
                    existing = by_imdb[imdb_id]
                    if in_watchlist and not existing.get("in_watchlist"):
                        await db.execute(
                            "UPDATE media_items SET in_watchlist = 1, watchlist_source = COALESCE(watchlist_source, ?), updated_at = ? WHERE id = ?",
                            (watchlist_source, time.time(), int(existing["id"])),
                        )
                        existing["in_watchlist"] = 1
                    return existing
                nt = _norm_title(title)
                if (mtype, nt, year) in by_title_year:
                    return by_title_year[(mtype, nt, year)]
                if (mtype, nt) in by_title_only:
                    return by_title_only[(mtype, nt)]

                details = await resolve_tmdb_summary(
                    mtype, tmdb_id=tmdb_id, imdb_id=imdb_id, title=title, year=year
                )
                item_id = await upsert_media_item(
                    db,
                    details,
                    in_watchlist=in_watchlist,
                    watchlist_source=watchlist_source,
                )
                row = await db.fetchone("SELECT * FROM media_items WHERE id = ?", (item_id,))
                assert row is not None
                row_d = dict(row)
                _index_item(row_d)
                stats.media_items_imported += 1
                return row_d

            # Load any pre-existing items first (for idempotency)
            for r in await db.fetchall("SELECT * FROM media_items"):
                _index_item(dict(r))

            # 5. Import watchlist.json (prefetch TMDB metadata concurrently over HTTP, then upsert cleanly)
            sem = asyncio.Semaphore(8)

            async def _fetch_wl_spec(raw: dict[str, Any], mtype: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
                async with sem:
                    tmdb_id_val = int(raw["tmdb_id"]) if raw.get("tmdb_id") else None
                    imdb_val = raw.get("imdb_id")
                    title_val = str(raw.get("title") or "Untitled")
                    year_val = _safe_int_year(raw.get("year"))
                    nt = _norm_title(title_val)
                    existing = (
                        (by_imdb.get(str(imdb_val)) if imdb_val else None)
                        or by_title_year.get((mtype, nt, year_val))
                        or by_title_only.get((mtype, nt))
                    )
                    if existing is not None and int(existing.get("tmdb_id") or 0) > 0 and not enrich_tmdb:
                        return (mtype, raw, {**dict(existing)})
                    if tmdb_id_val is None and existing is not None and int(existing.get("tmdb_id") or 0) > 0:
                        tmdb_id_val = int(existing["tmdb_id"])
                    details = await resolve_tmdb_summary(
                        mtype,
                        tmdb_id=tmdb_id_val,
                        imdb_id=imdb_val,
                        title=title_val,
                        year=year_val,
                    )
                    if int(details.get("tmdb_id") or 0) < 0 and existing is not None and int(existing.get("tmdb_id") or 0) > 0:
                        details["tmdb_id"] = int(existing["tmdb_id"])
                    return (mtype, raw, details)

            wl_specs = await asyncio.gather(
                *([_fetch_wl_spec(m, "movie") for m in wl_movies] + [_fetch_wl_spec(s, "tv") for s in wl_shows])
            )
            for mtype, raw, details in wl_specs:
                source_tag = "letterboxd" if raw.get("source") == "letterboxd_sync" else "manual"
                nt = _norm_title(details.get("title"))
                yr = details.get("year")
                key_imdb = details.get("imdb_id")
                existing = (
                    (by_imdb.get(str(key_imdb)) if key_imdb else None)
                    or by_title_year.get((details["media_type"], nt, yr))
                    or by_title_only.get((details["media_type"], nt))
                )
                if existing is not None:
                    if int(details.get("tmdb_id") or 0) < 0 and int(existing.get("tmdb_id") or 0) > 0:
                        details["tmdb_id"] = int(existing["tmdb_id"])
                    # Update metadata cleanly while keeping in_watchlist=1
                    await upsert_media_item(
                        db,
                        details,
                        in_watchlist=True,
                        watchlist_source=source_tag,
                    )
                else:
                    item_id = await upsert_media_item(
                        db,
                        details,
                        in_watchlist=True,
                        watchlist_source=source_tag,
                    )
                    row = await db.fetchone("SELECT * FROM media_items WHERE id = ?", (item_id,))
                    assert row is not None
                    _index_item(dict(row))
                    stats.media_items_imported += 1

            # 6. Import synced_history.json -> media_units (NEVER persisting direct_url!)
            for hist_key, entry in synced_items.items():
                if not isinstance(entry, dict):
                    continue
                strm_s = str(entry.get("strm_path") or "")
                low_key = str(hist_key).lower()
                is_tv = (
                    low_key.startswith(("show_", "tv_"))
                    or isinstance(entry.get("episodes"), dict)
                    or bool(_SEASON_EP_RE.search(strm_s))
                    or "/shows/" in strm_s.lower()
                    or "/tv shows/" in strm_s.lower()
                )
                is_movie = not is_tv
                mtype = "movie" if is_movie else "tv"
                title = str(entry.get("title") or "Untitled")
                year = _safe_int_year(entry.get("year"))
                imdb_id = entry.get("imdb_id")

                item_d = await ensure_item_from_spec(
                    mtype,
                    tmdb_id=None,
                    imdb_id=imdb_id,
                    title=title,
                    year=year,
                    in_watchlist=False,
                    watchlist_source=None,
                )
                item_id = int(item_d["id"])
                tmdb_id = int(item_d["tmdb_id"])

                unit_records: list[tuple[int, int, dict[str, Any]]] = []
                eps = entry.get("episodes")
                if not is_movie and isinstance(eps, dict) and eps:
                    for ep_key, ep_val in eps.items():
                        if not isinstance(ep_val, dict):
                            continue
                        m_ep = _ALT_SEASON_EP_RE.search(ep_key) or _SEASON_EP_RE.search(
                            str(ep_val.get("strm_path") or "")
                        )
                        s_num = int(m_ep.group("season")) if m_ep else 1
                        e_num = int(m_ep.group("episode")) if m_ep else 1
                        unit_records.append((s_num, e_num, ep_val))
                else:
                    s_num, e_num = 0, 0
                    if not is_movie:
                        m_ep = _SEASON_EP_RE.search(str(entry.get("strm_path") or ""))
                        s_num = int(m_ep.group("season")) if m_ep else 1
                        e_num = int(m_ep.group("episode")) if m_ep else 1
                    unit_records.append((s_num, e_num, entry))

                for s_num, e_num, rec in unit_records:
                    raw_hash = rec.get("hash")
                    clean_hash: str | None = None
                    if raw_hash:
                        try:
                            clean_hash = validate_info_hash(str(raw_hash))
                        except ValueError:
                            clean_hash = None

                    rel_name = rec.get("name")
                    parsed = parse_release(str(rel_name)) if rel_name else None
                    res = (
                        rec.get("resolution")
                        or ("2160p" if rec.get("quality_tag") == "4K" else rec.get("quality_tag"))
                        or (parsed.resolution if parsed else None)
                    )
                    hdr = rec.get("hdr") or (parsed.hdr if parsed else None)
                    audio = rec.get("audio") or (parsed.audio if parsed else None)
                    codec = parsed.codec if parsed else None
                    badge = rec.get("source_badge") or (parsed.source_badge if parsed else None)
                    size_bytes = (
                        int(float(rec["size_gb"]) * 1024**3)
                        if rec.get("size_gb")
                        else None
                    )
                    probe = probes.get((_norm_title(title), year, s_num, e_num))
                    if probe:
                        res = res or probe.get("resolution")
                        hdr = hdr or probe.get("hdr")
                        audio = audio or probe.get("audio")
                        codec = codec or probe.get("codec")
                        size_bytes = size_bytes or probe.get("size_bytes")

                    is_manual = 1 if rec.get("manual_override") else 0
                    stream_key = make_stream_key(mtype, tmdb_id, s_num, e_num)

                    existing_u = await db.fetchone(
                        "SELECT id, manual_override FROM media_units WHERE media_item_id = ? AND season = ? AND episode = ?",
                        (item_id, s_num, e_num),
                    )
                    if existing_u is None:
                        await db.execute(
                            """
                            INSERT INTO media_units (
                                media_item_id, stream_key, season, episode, runtime_minutes,
                                active_info_hash, active_release_name, active_size_bytes,
                                active_resolution, active_hdr, active_audio, active_codec,
                                active_source_badge, manual_override, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                item_id,
                                stream_key,
                                s_num,
                                e_num,
                                item_d.get("runtime_minutes"),
                                clean_hash,
                                rel_name,
                                size_bytes,
                                res,
                                hdr,
                                audio,
                                codec,
                                badge,
                                is_manual,
                                now,
                            ),
                        )
                        stats.media_units_imported += 1
                    else:
                        await db.execute(
                            """
                            UPDATE media_units
                            SET active_info_hash = COALESCE(active_info_hash, ?),
                                active_release_name = COALESCE(active_release_name, ?),
                                active_size_bytes = COALESCE(active_size_bytes, ?),
                                active_resolution = COALESCE(active_resolution, ?),
                                active_hdr = COALESCE(active_hdr, ?),
                                active_audio = COALESCE(active_audio, ?),
                                active_codec = COALESCE(active_codec, ?),
                                active_source_badge = COALESCE(active_source_badge, ?),
                                manual_override = MAX(manual_override, ?),
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                clean_hash,
                                rel_name,
                                size_bytes,
                                res,
                                hdr,
                                audio,
                                codec,
                                badge,
                                is_manual,
                                now,
                                int(existing_u["id"]),
                            ),
                        )
                    if is_manual:
                        stats.manual_overrides_preserved += 1

            # 7. Disk Reconciliation (/movies and /shows)
            async def reconcile_unit_dir(
                mtype: str,
                folder_dir: Path,
                host_root: Path,
                container_prefix: str,
                item_d: dict[str, Any],
                *,
                season: int,
                episode: int,
                files_in_scope: list[Path],
            ) -> None:
                tmdb_id = int(item_d["tmdb_id"])
                item_id = int(item_d["id"])
                stream_key = make_stream_key(mtype, tmdb_id, season, episode)
                u_row = await db.fetchone(
                    "SELECT * FROM media_units WHERE media_item_id = ? AND season = ? AND episode = ?",
                    (item_id, season, episode),
                )
                if u_row is None:
                    await db.execute(
                        """
                        INSERT INTO media_units (
                            media_item_id, stream_key, season, episode, runtime_minutes, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (item_id, stream_key, season, episode, item_d.get("runtime_minutes"), now),
                    )
                    u_row = await db.fetchone(
                        "SELECT * FROM media_units WHERE media_item_id = ? AND season = ? AND episode = ?",
                        (item_id, season, episode),
                    )
                assert u_row is not None
                unit_id = int(u_row["id"])
                active_hash = u_row["active_info_hash"]

                video_path: Path | None = None
                strm_path: Path | None = None
                strm_hidden = 0
                head_cache_file: Path | None = None
                tail_cache_file: Path | None = None
                meta_info: dict[str, Any] = {}
                junk_files: list[Path] = []

                for f in files_in_scope:
                    if not f.is_file():
                        continue
                    low = f.name.lower()
                    if f.suffix.lower() in VIDEO_EXTENSIONS and f.stat().st_size >= MIN_VIDEO_BYTES:
                        if video_path is None or f.stat().st_size > video_path.stat().st_size:
                            video_path = f
                    elif low.endswith(".strm.hidden"):
                        strm_path = f
                        strm_hidden = 1
                    elif low.endswith(".strm"):
                        strm_path = f
                        strm_hidden = 0
                    elif low.endswith(".tail.cache"):
                        tail_cache_file = f
                        junk_files.append(f)
                    elif low.endswith(".cache"):
                        head_cache_file = f
                        junk_files.append(f)
                    elif low.endswith(".meta.json"):
                        try:
                            meta_info = json.loads(f.read_text(encoding="utf-8"))
                        except Exception:
                            meta_info = {}
                        junk_files.append(f)
                    elif f.name == ".fast_cache_stash.json":
                        junk_files.append(f)

                # Local video protection (set downloaded_at if null)
                db_video_path: str | None = None
                db_video_size: int | None = None
                if video_path is not None:
                    db_video_path = _container_media_path(video_path, host_root, container_prefix)
                    db_video_size = int(video_path.stat().st_size)
                    existing_dl_at = u_row["downloaded_at"]
                    await db.execute(
                        """
                        UPDATE media_units
                        SET local_video_path = ?,
                            local_video_size_bytes = ?,
                            downloaded_at = COALESCE(downloaded_at, ?),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (db_video_path, db_video_size, now, now, unit_id),
                    )
                    if existing_dl_at is None:
                        stats.local_videos_protected += 1

                # Rewrite .strm / .strm.hidden -> clean Gigabit LAN fast-play URL
                if strm_path is not None:
                    new_url = f"http://{fast_play_host.strip().rstrip('/')}/stream/{stream_key}.mkv\n"
                    try:
                        current = strm_path.read_text(encoding="utf-8", errors="ignore")
                        if current != new_url:
                            tmp_s = strm_path.with_name(f".{strm_path.name}.tmp")
                            tmp_s.write_text(new_url, encoding="utf-8")
                            os.replace(tmp_s, strm_path)
                        stats.strm_rewritten += 1
                    except PermissionError:
                        stats.permission_warnings.append(str(strm_path))
                    await db.execute(
                        "UPDATE media_units SET strm_path = ?, strm_hidden = ?, updated_at = ? WHERE id = ?",
                        (
                            _container_media_path(strm_path, host_root, container_prefix),
                            strm_hidden,
                            now,
                            unit_id,
                        ),
                    )

                # Migrate scattered head+tail caches into content-addressed {cache_dir}/{info_hash}/
                if head_cache_file is not None and active_hash:
                    try:
                        valid_hash = validate_info_hash(str(active_hash))
                        target_dir = cache_dir / valid_hash
                        target_dir.mkdir(parents=True, exist_ok=True)
                        head_dest = target_dir / "head.bin"
                        tail_dest = target_dir / "tail.bin"
                        if not head_dest.exists():
                            shutil.copy2(head_cache_file, head_dest)
                        head_bytes = int(head_dest.stat().st_size)

                        tail_bytes = 0
                        if tail_cache_file is not None and tail_cache_file.is_file():
                            if not tail_dest.exists():
                                shutil.copy2(tail_cache_file, tail_dest)
                            tail_bytes = int(tail_dest.stat().st_size)

                        total_sz = int(
                            meta_info.get("total_size")
                            or u_row["active_size_bytes"]
                            or head_bytes
                        )
                        tail_start = (
                            int(meta_info["tail_start_byte"])
                            if meta_info.get("tail_start_byte") is not None
                            else max(0, total_sz - tail_bytes)
                        )
                        ctype = str(meta_info.get("content_type") or "video/x-matroska")
                        # NEVER migrate remote_url from legacy meta.json (contains WebDAV password)
                        await db.execute(
                            """
                            INSERT INTO fastplay_caches (
                                cache_key, info_hash, file_id, total_size, head_bytes, tail_bytes,
                                tail_start_byte, content_type, remote_cdn_url, cdn_expires_at,
                                status, cached_at, last_accessed_at
                            ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, NULL, NULL, 'ready', ?, ?)
                            ON CONFLICT(cache_key) DO UPDATE SET
                                head_bytes = MAX(fastplay_caches.head_bytes, excluded.head_bytes),
                                tail_bytes = MAX(fastplay_caches.tail_bytes, excluded.tail_bytes),
                                total_size = MAX(fastplay_caches.total_size, excluded.total_size),
                                status = 'ready',
                                remote_cdn_url = NULL
                            """,
                            (valid_hash, valid_hash, total_sz, head_bytes, tail_bytes, tail_start, ctype, now, now),
                        )
                        stats.caches_migrated += 1
                    except Exception:
                        pass

                # Delete scattered cache/meta/stash files from media directory
                for jf in junk_files:
                    try:
                        if jf.exists():
                            jf.unlink()
                            stats.scattered_files_cleaned += 1
                    except PermissionError:
                        stats.permission_warnings.append(str(jf))

            # Scan movie directories
            if movies_dir.is_dir():
                for folder in sorted(movies_dir.iterdir()):
                    if not folder.is_dir() or folder.name.startswith("."):
                        continue
                    title, year = _parse_dir_title_year(folder.name)
                    item_d = await ensure_item_from_spec(
                        "movie",
                        tmdb_id=None,
                        imdb_id=None,
                        title=title,
                        year=year,
                        in_watchlist=False,
                        watchlist_source=None,
                    )
                    files = [p for p in folder.iterdir() if p.is_file()]
                    await reconcile_unit_dir(
                        "movie",
                        folder,
                        movies_dir,
                        db_movies_prefix,
                        item_d,
                        season=0,
                        episode=0,
                        files_in_scope=files,
                    )

            # Scan show directories
            if shows_dir.is_dir():
                for show_folder in sorted(shows_dir.iterdir()):
                    if not show_folder.is_dir() or show_folder.name.startswith("."):
                        continue
                    title, year = _parse_dir_title_year(show_folder.name)
                    item_d = await ensure_item_from_spec(
                        "tv",
                        tmdb_id=None,
                        imdb_id=None,
                        title=title,
                        year=year,
                        in_watchlist=False,
                        watchlist_source=None,
                    )

                    # Clean root-level stash files inside show_folder
                    for rf in show_folder.iterdir():
                        if rf.is_file() and (
                            rf.name == ".fast_cache_stash.json"
                            or rf.name.endswith(".meta.json")
                            or rf.name.endswith(".cache")
                        ):
                            try:
                                rf.unlink()
                                stats.scattered_files_cleaned += 1
                            except PermissionError:
                                stats.permission_warnings.append(str(rf))

                    # Group files inside Season XX (or root) by (season, episode)
                    ep_buckets: dict[tuple[int, int], list[Path]] = {}
                    for candidate_file in show_folder.rglob("*"):
                        if not candidate_file.is_file():
                            continue
                        low = candidate_file.name.lower()
                        if candidate_file.name == ".fast_cache_stash.json":
                            continue
                        if not (
                            low.endswith((".strm", ".strm.hidden", ".cache", ".tail.cache", ".meta.json"))
                            or (
                                candidate_file.suffix.lower() in VIDEO_EXTENSIONS
                                and candidate_file.stat().st_size >= MIN_VIDEO_BYTES
                            )
                        ):
                            continue
                        m_ep = _SEASON_EP_RE.search(candidate_file.name)
                        if m_ep:
                            s_num = int(m_ep.group("season"))
                            e_num = int(m_ep.group("episode"))
                        else:
                            # fallback Season folder or S01E01
                            s_num = 1
                            e_num = 1
                            m_s = re.search(r"Season\s+(\d+)", str(candidate_file.parent), re.IGNORECASE)
                            if m_s:
                                s_num = int(m_s.group(1))
                        ep_buckets.setdefault((s_num, e_num), []).append(candidate_file)

                    for (s_num, e_num), ep_files in sorted(ep_buckets.items()):
                        await reconcile_unit_dir(
                            "tv",
                            show_folder,
                            shows_dir,
                            db_shows_prefix,
                            item_d,
                            season=s_num,
                            episode=e_num,
                            files_in_scope=ep_files,
                        )
        finally:
            if client is not None:
                await client.aclose()
    finally:
        await db.close()

    return stats


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Idempotent legacy migration tool for Watch Hub"
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview migration counts without writing files (default)",
    )
    mode_group.add_argument(
        "--execute",
        action="store_true",
        help="Execute migration, write .env, populate SQLite DB, rewrite .strm files, and relocate caches",
    )
    parser.add_argument(
        "--enrich-tmdb",
        action="store_true",
        help="Fetch full TMDB posters/backdrops/runtimes during --execute when TMDB_API_KEY is available",
    )
    parser.add_argument("--legacy-root", type=Path, default=Path("/home/yxhyai"))
    parser.add_argument("--movies-dir", type=Path, default=Path("/mnt/external_hdd/movies"))
    parser.add_argument("--shows-dir", type=Path, default=Path("/mnt/external_hdd/shows"))
    parser.add_argument("--cache-dir", type=Path, default=Path("/mnt/external_hdd/watch-hub-cache"))
    parser.add_argument("--data-dir", type=Path, default=Path("/mnt/external_hdd/watch-hub-data"))
    parser.add_argument("--env-out", type=Path, default=REPO_ROOT / ".env")
    parser.add_argument("--fast-play-host", type=str, default="192.168.2.30:8899")
    parser.add_argument("--db-movies-prefix", type=str, default="/media/movies")
    parser.add_argument("--db-shows-prefix", type=str, default="/media/shows")
    parser.add_argument("--probes-db", type=Path, default=None)

    args = parser.parse_args()
    stats = asyncio.run(
        run_migration(
            execute=bool(args.execute),
            enrich_tmdb=bool(args.enrich_tmdb),
            legacy_root=args.legacy_root,
            movies_dir=args.movies_dir,
            shows_dir=args.shows_dir,
            cache_dir=args.cache_dir,
            data_dir=args.data_dir,
            env_out=args.env_out,
            fast_play_host=args.fast_play_host,
            db_movies_prefix=args.db_movies_prefix,
            db_shows_prefix=args.db_shows_prefix,
            probes_db_path=args.probes_db,
        )
    )
    print(
        json.dumps(
            {
                "mode": stats.mode,
                "backups_copied": stats.backups_copied,
                "env_written": stats.env_written,
                "settings_imported": stats.settings_imported,
                "exclusions_imported": stats.exclusions_imported,
                "media_items_imported": stats.media_items_imported,
                "media_items_enriched": stats.media_items_enriched,
                "media_units_imported": stats.media_units_imported,
                "manual_overrides_preserved": stats.manual_overrides_preserved,
                "local_videos_protected": stats.local_videos_protected,
                "strm_rewritten": stats.strm_rewritten,
                "caches_migrated": stats.caches_migrated,
                "scattered_files_cleaned": stats.scattered_files_cleaned,
                "duplicate_dirs_merged": stats.duplicate_dirs_merged,
                "permission_warnings": stats.permission_warnings,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
