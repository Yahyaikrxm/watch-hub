"""Library, TMDB search/trending, media details, and TV Season 0..N routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from watchhub.config import AppSettings
from watchhub.core.services.date_sync import clean_sort_name
from watchhub.core.services.downloader import ACTIVE_DOWNLOAD_STATUSES
from watchhub.core.services.tmdb import TMDBClient, upsert_media_item
from watchhub.db.database import Database

router = APIRouter(prefix="/api", tags=["library"])


def _compute_storage_state(
    *, has_local_video: bool, has_fast_cache: bool, has_strm: bool
) -> str:
    if has_local_video:
        return "downloaded"
    if has_fast_cache:
        return "fast_cached"
    if has_strm:
        return "strm"
    return "none"


def _parse_users(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(u) for u in raw]
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
        return [str(u) for u in parsed] if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def _build_infuse_url(public_host: str, stream_key: str) -> str:
    host = public_host.strip().rstrip("/")
    base = host if host.startswith(("http://", "https://")) else f"http://{host}"
    return f"infuse://x-callback-url/play?url={base}/stream/{stream_key}.mkv"


@router.get("/library")
async def get_library(
    request: Request,
    media_type: str = Query("all", pattern="^(all|movie|tv)$"),
    filter: str = Query(
        "all", pattern="^(all|movies|tv|watchlist|downloaded|fast_cached)$"
    ),
    sort: str = Query("title", pattern="^(title|added|year|rating)$"),
    q: str = Query(""),
) -> dict[str, Any]:
    db: Database = request.app.state.db
    rows = await db.fetchall(
        """
        SELECT i.*,
               COUNT(u.id) AS unit_count,
               SUM(CASE WHEN u.local_video_path IS NOT NULL THEN 1 ELSE 0 END) AS downloaded_count,
               SUM(CASE WHEN c.status = 'ready' THEN 1 ELSE 0 END) AS cached_count,
               SUM(CASE WHEN u.strm_path IS NOT NULL THEN 1 ELSE 0 END) AS strm_count,
               MAX(u.active_resolution) AS active_resolution,
               MAX(u.active_hdr) AS active_hdr,
               MAX(u.active_audio) AS active_audio
        FROM media_items i
        LEFT JOIN media_units u ON u.media_item_id = i.id
        LEFT JOIN fastplay_caches c
          ON c.cache_key = CASE
               WHEN i.media_type = 'tv' THEN LOWER(u.active_info_hash) || '_s' || printf('%02d', u.season) || 'e' || printf('%02d', u.episode)
               ELSE LOWER(u.active_info_hash)
             END
        GROUP BY i.id
        """
    )

    needle = q.strip().lower()
    items: list[dict[str, Any]] = []
    for row in rows:
        in_wl = bool(row["in_watchlist"])
        has_dl = int(row["downloaded_count"] or 0) > 0
        has_fast = int(row["cached_count"] or 0) > 0
        has_strm = int(row["strm_count"] or 0) > 0
        if not (in_wl or has_dl or has_fast or has_strm):
            continue

        row_mtype = str(row["media_type"])
        if media_type != "all" and row_mtype != media_type:
            continue

        if filter == "movies" and row_mtype != "movie":
            continue
        elif filter == "tv" and row_mtype != "tv":
            continue
        elif filter == "watchlist" and not in_wl:
            continue
        elif filter == "downloaded" and not has_dl:
            continue
        elif filter == "fast_cached" and not has_fast:
            continue

        title = str(row["title"])
        orig_title = str(row["original_title"] or "")
        if needle and needle not in title.lower() and needle not in orig_title.lower():
            continue

        items.append(
            {
                "id": int(row["id"]),
                "media_type": row_mtype,
                "tmdb_id": int(row["tmdb_id"]),
                "imdb_id": row["imdb_id"],
                "title": title,
                "original_title": row["original_title"],
                "original_language": row["original_language"],
                "year": row["year"],
                "release_date": row["release_date"],
                "runtime_minutes": row["runtime_minutes"],
                "poster_path": row["poster_path"],
                "backdrop_path": row["backdrop_path"],
                "vote_average": row["vote_average"],
                "status": row["status"],
                "num_seasons": row["num_seasons"],
                "num_episodes": row["num_episodes"],
                "streaming_available": bool(row["streaming_available"]),
                "in_watchlist": in_wl,
                "watchlist_source": row["watchlist_source"],
                "letterboxd_users": _parse_users(row["letterboxd_users"]),
                "has_local_video": has_dl,
                "has_fast_cache": has_fast,
                "has_strm": has_strm,
                "storage_state": _compute_storage_state(
                    has_local_video=has_dl,
                    has_fast_cache=has_fast,
                    has_strm=has_strm,
                ),
                "active_resolution": row["active_resolution"],
                "active_hdr": row["active_hdr"],
                "active_audio": row["active_audio"],
                "added_at": float(row["added_at"]),
            }
        )

    if sort == "title":
        items.sort(key=lambda x: (clean_sort_name(x["title"]), x["title"].lower()))
    elif sort == "added":
        items.sort(key=lambda x: x["added_at"], reverse=True)
    elif sort == "year":
        items.sort(key=lambda x: (int(x["year"] or 0), x["title"].lower()), reverse=True)
    elif sort == "rating":
        items.sort(
            key=lambda x: (float(x["vote_average"] or 0.0), x["title"].lower()),
            reverse=True,
        )

    return {"items": items, "total": len(items)}


async def _annotate_tmdb_results(
    db: Database, results: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not results:
        return []
    tmdb_ids = sorted({int(r["tmdb_id"]) for r in results})
    placeholders = ",".join("?" for _ in tmdb_ids)
    rows = await db.fetchall(
        f"""
        SELECT i.media_type, i.tmdb_id, i.in_watchlist, i.watchlist_source, i.letterboxd_users,
               SUM(CASE WHEN u.local_video_path IS NOT NULL THEN 1 ELSE 0 END) AS downloaded_count,
               SUM(CASE WHEN c.status = 'ready' THEN 1 ELSE 0 END) AS cached_count,
               SUM(CASE WHEN u.strm_path IS NOT NULL THEN 1 ELSE 0 END) AS strm_count
        FROM media_items i
        LEFT JOIN media_units u ON u.media_item_id = i.id
        LEFT JOIN fastplay_caches c
          ON c.cache_key = CASE
               WHEN i.media_type = 'tv' THEN LOWER(u.active_info_hash) || '_s' || printf('%02d', u.season) || 'e' || printf('%02d', u.episode)
               ELSE LOWER(u.active_info_hash)
             END
        WHERE i.tmdb_id IN ({placeholders})
        GROUP BY i.id
        """,
        tmdb_ids,
    )
    by_key = {(str(r["media_type"]), int(r["tmdb_id"])): r for r in rows}

    annotated: list[dict[str, Any]] = []
    for item in results:
        key = (str(item["media_type"]), int(item["tmdb_id"]))
        match = by_key.get(key)
        if match is None:
            annotated.append(
                {
                    **item,
                    "in_watchlist": False,
                    "watchlist_source": None,
                    "letterboxd_users": [],
                    "has_local_video": False,
                    "has_fast_cache": False,
                    "has_strm": False,
                    "storage_state": "none",
                }
            )
        else:
            has_dl = int(match["downloaded_count"] or 0) > 0
            has_fast = int(match["cached_count"] or 0) > 0
            has_strm = int(match["strm_count"] or 0) > 0
            annotated.append(
                {
                    **item,
                    "in_watchlist": bool(match["in_watchlist"]),
                    "watchlist_source": match["watchlist_source"],
                    "letterboxd_users": _parse_users(match["letterboxd_users"]),
                    "has_local_video": has_dl,
                    "has_fast_cache": has_fast,
                    "has_strm": has_strm,
                    "storage_state": _compute_storage_state(
                        has_local_video=has_dl,
                        has_fast_cache=has_fast,
                        has_strm=has_strm,
                    ),
                }
            )
    return annotated


@router.get("/search")
async def search_tmdb(
    request: Request,
    q: str = Query("", min_length=0),
    page: int = Query(1, ge=1, le=20),
) -> dict[str, Any]:
    tmdb: TMDBClient = request.app.state.tmdb_client
    db: Database = request.app.state.db
    cleaned = q.strip()
    if not cleaned:
        return {"items": [], "total": 0}
    raw = await tmdb.search_multi(cleaned, page=page)
    annotated = await _annotate_tmdb_results(db, raw)
    return {"items": annotated, "total": len(annotated)}


@router.get("/trending")
async def get_trending(request: Request) -> dict[str, Any]:
    tmdb: TMDBClient = request.app.state.tmdb_client
    db: Database = request.app.state.db
    raw = await tmdb.get_trending()
    annotated = await _annotate_tmdb_results(db, raw)
    return {"items": annotated, "total": len(annotated)}


@router.get("/media/{media_type}/{tmdb_id}")
async def get_media_details(
    media_type: str, tmdb_id: int, request: Request
) -> dict[str, Any]:
    if media_type not in ("movie", "tv"):
        raise HTTPException(status_code=400, detail="media_type must be 'movie' or 'tv'")

    db: Database = request.app.state.db
    tmdb: TMDBClient = request.app.state.tmdb_client
    settings: AppSettings = request.app.state.settings

    row = await db.fetchone(
        "SELECT * FROM media_items WHERE media_type = ? AND tmdb_id = ?",
        (media_type, int(tmdb_id)),
    )

    seasons: list[dict[str, Any]] = []
    if media_type == "tv":
        details = await tmdb.get_tv_details(int(tmdb_id))
        seasons = details.get("seasons") or []
        item_id = await upsert_media_item(db, details)
        row = await db.fetchone("SELECT * FROM media_items WHERE id = ?", (item_id,))
    elif row is None or not row["imdb_id"] or row["runtime_minutes"] is None:
        details = await tmdb.get_movie_details(int(tmdb_id))
        item_id = await upsert_media_item(db, details)
        row = await db.fetchone("SELECT * FROM media_items WHERE id = ?", (item_id,))

    assert row is not None
    item_id = int(row["id"])

    units_rows = await db.fetchall(
        """
        SELECT u.*, c.status AS cache_status, c.head_bytes AS cache_head_bytes,
               c.tail_bytes AS cache_tail_bytes
        FROM media_units u
        JOIN media_items i ON i.id = u.media_item_id
        LEFT JOIN fastplay_caches c
          ON c.cache_key = CASE
               WHEN i.media_type = 'tv' THEN LOWER(u.active_info_hash) || '_s' || printf('%02d', u.season) || 'e' || printf('%02d', u.episode)
               ELSE LOWER(u.active_info_hash)
             END
        WHERE u.media_item_id = ?
        ORDER BY u.season ASC, u.episode ASC
        """,
        (item_id,),
    )
    active_dls = await db.fetchall(
        """
        SELECT d.* FROM downloads d
        JOIN media_units u ON u.id = d.media_unit_id
        WHERE u.media_item_id = ?
          AND d.status IN ('queued', 'resolving', 'downloading', 'finalizing')
        """,
        (item_id,),
    )
    dl_by_unit = {int(d["media_unit_id"]): dict(d) for d in active_dls}

    units: list[dict[str, Any]] = []
    for u in units_rows:
        has_dl = bool(u["local_video_path"])
        has_fast = u["cache_status"] == "ready"
        has_strm = bool(u["strm_path"])
        stream_key = str(u["stream_key"])
        units.append(
            {
                **dict(u),
                "has_local_video": has_dl,
                "has_fast_cache": has_fast,
                "has_strm": has_strm,
                "storage_state": _compute_storage_state(
                    has_local_video=has_dl, has_fast_cache=has_fast, has_strm=has_strm
                ),
                "active_download": dl_by_unit.get(int(u["id"])),
                "infuse_url": (
                    _build_infuse_url(settings.fast_play_public_host, stream_key)
                    if (has_dl or u["active_info_hash"] or has_strm)
                    else None
                ),
            }
        )

    item_dict = {
        **dict(row),
        "streaming_available": bool(row["streaming_available"]),
        "in_watchlist": bool(row["in_watchlist"]),
        "letterboxd_users": _parse_users(row["letterboxd_users"]),
        "seasons": seasons,
        "units": units,
    }
    return item_dict


@router.get("/media/tv/{tmdb_id}/season/{season_number}")
async def get_tv_season_episodes(
    tmdb_id: int, season_number: int, request: Request
) -> dict[str, Any]:
    if season_number < 0:
        raise HTTPException(status_code=400, detail="season_number must be >= 0")

    db: Database = request.app.state.db
    tmdb: TMDBClient = request.app.state.tmdb_client
    settings: AppSettings = request.app.state.settings

    episodes = await tmdb.get_tv_season(int(tmdb_id), int(season_number))
    item_row = await db.fetchone(
        "SELECT id FROM media_items WHERE media_type = 'tv' AND tmdb_id = ?",
        (int(tmdb_id),),
    )

    units_by_ep: dict[int, dict[str, Any]] = {}
    dl_by_unit: dict[int, dict[str, Any]] = {}
    if item_row is not None:
        item_id = int(item_row["id"])
        urows = await db.fetchall(
            """
            SELECT u.*, c.status AS cache_status
            FROM media_units u
            LEFT JOIN fastplay_caches c
              ON c.cache_key = LOWER(u.active_info_hash) || '_s' || printf('%02d', u.season) || 'e' || printf('%02d', u.episode)
            WHERE u.media_item_id = ? AND u.season = ?
            """,
            (item_id, int(season_number)),
        )
        units_by_ep = {int(u["episode"]): dict(u) for u in urows}

        drows = await db.fetchall(
            """
            SELECT d.* FROM downloads d
            JOIN media_units u ON u.id = d.media_unit_id
            WHERE u.media_item_id = ? AND u.season = ?
              AND d.status IN ('queued', 'resolving', 'downloading', 'finalizing')
            """,
            (item_id, int(season_number)),
        )
        dl_by_unit = {int(d["media_unit_id"]): dict(d) for d in drows}

    enriched: list[dict[str, Any]] = []
    for ep in episodes:
        ep_num = int(ep["episode"])
        u = units_by_ep.get(ep_num)
        stream_key = f"tv_{int(tmdb_id)}_s{int(season_number):02d}e{ep_num:02d}"
        if u is None:
            enriched.append(
                {
                    **ep,
                    "media_unit_id": None,
                    "stream_key": stream_key,
                    "has_local_video": False,
                    "has_fast_cache": False,
                    "has_strm": False,
                    "storage_state": "none",
                    "active_info_hash": None,
                    "active_release_name": None,
                    "active_resolution": None,
                    "active_hdr": None,
                    "active_audio": None,
                    "active_source_badge": None,
                    "manual_override": False,
                    "active_download": None,
                    "infuse_url": None,
                }
            )
        else:
            has_dl = bool(u["local_video_path"])
            has_fast = u["cache_status"] == "ready"
            has_strm = bool(u["strm_path"])
            enriched.append(
                {
                    **ep,
                    "media_unit_id": int(u["id"]),
                    "stream_key": stream_key,
                    "has_local_video": has_dl,
                    "has_fast_cache": has_fast,
                    "has_strm": has_strm,
                    "storage_state": _compute_storage_state(
                        has_local_video=has_dl, has_fast_cache=has_fast, has_strm=has_strm
                    ),
                    "active_info_hash": u["active_info_hash"],
                    "active_release_name": u["active_release_name"],
                    "active_resolution": u["active_resolution"],
                    "active_hdr": u["active_hdr"],
                    "active_audio": u["active_audio"],
                    "active_source_badge": u["active_source_badge"],
                    "manual_override": bool(u["manual_override"]),
                    "active_download": dl_by_unit.get(int(u["id"])),
                    "infuse_url": (
                        _build_infuse_url(settings.fast_play_public_host, stream_key)
                        if (has_dl or u["active_info_hash"] or has_strm)
                        else None
                    ),
                }
            )

    return {
        "tmdb_id": int(tmdb_id),
        "season_number": int(season_number),
        "episodes": enriched,
    }
