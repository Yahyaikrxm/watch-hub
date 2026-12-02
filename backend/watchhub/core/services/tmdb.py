"""Async TMDB API client and SQLite media item/unit persistence helpers."""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from watchhub.db.database import Database

TMDB_API_BASE = "https://api.themoviedb.org/3"
_YEAR_PREFIX_RE = re.compile(r"^(\d{4})\b")
_PROVIDER_CATEGORIES = ("flatrate", "buy", "rent", "free", "ads")


def make_stream_key(
    media_type: str, tmdb_id: int, season: int = 0, episode: int = 0
) -> str:
    """Build deterministic, collision-free stream_key supporting Season 0 Specials."""
    if media_type == "movie":
        return f"movie_{int(tmdb_id)}"
    if media_type == "tv":
        return f"tv_{int(tmdb_id)}_s{int(season):02d}e{int(episode):02d}"
    raise ValueError(f"Unsupported media_type: {media_type!r}")


def extract_year(date_str: str | None) -> int | None:
    """Safely extract 4-digit year from an ISO date string."""
    if not date_str:
        return None
    match = _YEAR_PREFIX_RE.match(str(date_str).strip())
    if not match:
        return None
    return int(match.group(1))


def has_streaming_providers(
    providers_payload: dict[str, Any] | None, region: str = "US"
) -> bool:
    """Return True if TMDB watch/providers contains digital/streaming availability."""
    results = (providers_payload or {}).get("results") or {}
    if not isinstance(results, dict):
        return False

    reg = (region or "US").strip().upper()
    if reg == "ANY":
        for region_data in results.values():
            if isinstance(region_data, dict) and any(
                bool(region_data.get(cat)) for cat in _PROVIDER_CATEGORIES
            ):
                return True
        return False

    region_data = results.get(reg)
    if not isinstance(region_data, dict):
        return False
    return any(bool(region_data.get(cat)) for cat in _PROVIDER_CATEGORIES)


def _normalize_summary(
    raw: dict[str, Any], media_type: str | None = None
) -> dict[str, Any]:
    mtype = media_type or raw.get("media_type")
    release_date = raw.get("release_date") or raw.get("first_air_date") or None
    title = raw.get("title") or raw.get("name") or ""
    original_title = raw.get("original_title") or raw.get("original_name") or title
    vote_raw = raw.get("vote_average")
    return {
        "media_type": mtype,
        "tmdb_id": int(raw["id"]),
        "title": title,
        "original_title": original_title,
        "original_language": raw.get("original_language"),
        "year": extract_year(release_date),
        "release_date": release_date,
        "poster_path": raw.get("poster_path"),
        "backdrop_path": raw.get("backdrop_path"),
        "vote_average": float(vote_raw) if vote_raw is not None else None,
        "overview": raw.get("overview"),
    }


class TMDBClient:
    """Async TMDB v3 client preserving Season 0 Specials and real runtimes."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        api_key: str,
        db: Database | None = None,
    ) -> None:
        self.http_client = http_client
        self.api_key = (api_key or "").strip()
        self.db = db

    async def _get(
        self, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not self.api_key:
            raise RuntimeError("TMDB_API_KEY is not configured")
        merged_params = {"api_key": self.api_key, **(params or {})}
        resp = await self.http_client.get(
            f"{TMDB_API_BASE}{path}", params=merged_params
        )
        resp.raise_for_status()
        payload = resp.json()
        return payload if isinstance(payload, dict) else {}

    async def search_multi(self, query: str, page: int = 1) -> list[dict[str, Any]]:
        cleaned = (query or "").strip()
        if not cleaned:
            return []
        data = await self._get(
            "/search/multi",
            {"query": cleaned, "page": max(1, int(page)), "include_adult": "false"},
        )
        results: list[dict[str, Any]] = []
        for item in data.get("results") or []:
            if item.get("media_type") in ("movie", "tv") and item.get("id"):
                results.append(_normalize_summary(item))
        return results

    async def get_trending(self, window: str = "day") -> list[dict[str, Any]]:
        win = window if window in ("day", "week") else "day"
        data = await self._get(f"/trending/all/{win}")
        results: list[dict[str, Any]] = []
        for item in data.get("results") or []:
            if item.get("media_type") in ("movie", "tv") and item.get("id"):
                results.append(_normalize_summary(item))
        return results

    async def get_movie_details(
        self, tmdb_id: int, *, provider_region: str = "US"
    ) -> dict[str, Any]:
        data = await self._get(
            f"/movie/{int(tmdb_id)}",
            {"append_to_response": "external_ids,watch/providers"},
        )
        summary = _normalize_summary(data, media_type="movie")
        ext = data.get("external_ids") or {}
        imdb_id = ext.get("imdb_id") or data.get("imdb_id")
        runtime_raw = data.get("runtime")
        providers = data.get("watch/providers")
        streaming_avail = has_streaming_providers(providers, region=provider_region)
        summary.update(
            {
                "imdb_id": imdb_id or None,
                "runtime_minutes": int(runtime_raw) if runtime_raw else None,
                "status": data.get("status"),
                "streaming_available": streaming_avail,
                "streaming_checked_at": time.time(),
                "num_seasons": None,
                "num_episodes": None,
            }
        )
        return summary

    async def get_tv_details(self, tmdb_id: int) -> dict[str, Any]:
        data = await self._get(
            f"/tv/{int(tmdb_id)}",
            {"append_to_response": "external_ids"},
        )
        summary = _normalize_summary(data, media_type="tv")
        ext = data.get("external_ids") or {}
        ep_runtimes = data.get("episode_run_time") or []
        last_ep = data.get("last_episode_to_air") or {}
        runtime_minutes = (
            int(ep_runtimes[0])
            if ep_runtimes and ep_runtimes[0]
            else (int(last_ep["runtime"]) if last_ep.get("runtime") else None)
        )

        seasons: list[dict[str, Any]] = []
        for s in data.get("seasons") or []:
            s_num = s.get("season_number")
            if s_num is None:
                continue
            seasons.append(
                {
                    "season_number": int(s_num),
                    "name": s.get("name") or ("Specials" if int(s_num) == 0 else f"Season {int(s_num)}"),
                    "episode_count": int(s.get("episode_count") or 0),
                    "air_date": s.get("air_date"),
                    "poster_path": s.get("poster_path"),
                }
            )
        seasons.sort(key=lambda s: s["season_number"])

        summary.update(
            {
                "imdb_id": ext.get("imdb_id") or None,
                "runtime_minutes": runtime_minutes,
                "status": data.get("status"),
                "num_seasons": data.get("number_of_seasons"),
                "num_episodes": data.get("number_of_episodes"),
                "seasons": seasons,
            }
        )
        return summary

    async def get_tv_season(
        self, tmdb_id: int, season_number: int
    ) -> list[dict[str, Any]]:
        s_num = int(season_number)
        data = await self._get(f"/tv/{int(tmdb_id)}/season/{s_num}")
        episodes: list[dict[str, Any]] = []
        for ep in data.get("episodes") or []:
            ep_num = ep.get("episode_number")
            if ep_num is None:
                continue
            runtime_raw = ep.get("runtime")
            episodes.append(
                {
                    "season": s_num,
                    "episode": int(ep_num),
                    "episode_title": ep.get("name"),
                    "air_date": ep.get("air_date"),
                    "runtime_minutes": int(runtime_raw) if runtime_raw else None,
                    "overview": ep.get("overview"),
                    "still_path": ep.get("still_path"),
                }
            )
        episodes.sort(key=lambda e: e["episode"])
        return episodes

    async def find_by_imdb(self, imdb_id: str) -> dict[str, Any] | None:
        cleaned = (imdb_id or "").strip()
        if not cleaned:
            return None
        data = await self._get(f"/find/{cleaned}", {"external_source": "imdb_id"})
        movies = data.get("movie_results") or []
        if movies:
            return _normalize_summary(movies[0], media_type="movie")
        shows = data.get("tv_results") or []
        if shows:
            return _normalize_summary(shows[0], media_type="tv")
        return None

    async def check_movie_streaming_available(
        self, tmdb_id: int, *, region: str = "US"
    ) -> tuple[bool, bool]:
        try:
            data = await self._get(f"/movie/{int(tmdb_id)}/watch/providers")
        except Exception:
            return (False, False)
        return (True, has_streaming_providers(data, region=region))


async def upsert_media_item(
    db: Database,
    item: dict[str, Any],
    *,
    in_watchlist: bool | None = None,
    watchlist_source: str | None = None,
    letterboxd_users: list[str] | None = None,
) -> int:
    """Insert or update a canonical media_items row without clobbering omitted watchlist fields."""
    now = time.time()
    media_type = str(item["media_type"])
    tmdb_id = int(item["tmdb_id"])

    async with db.transaction():
        existing = await db.fetchone(
            "SELECT id, in_watchlist, watchlist_source, letterboxd_users FROM media_items WHERE media_type = ? AND tmdb_id = ?",
            (media_type, tmdb_id),
        )

        if in_watchlist is None:
            eff_watchlist = int(existing["in_watchlist"]) if existing is not None else 0
        else:
            eff_watchlist = 1 if in_watchlist else 0

        if watchlist_source is None:
            eff_source = existing["watchlist_source"] if existing is not None else None
        else:
            eff_source = watchlist_source

        if letterboxd_users is None:
            eff_users_json = (
                str(existing["letterboxd_users"])
                if existing is not None and existing["letterboxd_users"]
                else "[]"
            )
        else:
            eff_users_json = json.dumps(sorted(set(letterboxd_users)))

        await db.execute(
            """
            INSERT INTO media_items (
                media_type, tmdb_id, imdb_id, title, original_title, original_language,
                year, release_date, runtime_minutes, overview, poster_path, backdrop_path,
                vote_average, status, num_seasons, num_episodes,
                streaming_available, streaming_checked_at,
                in_watchlist, watchlist_source, letterboxd_users, added_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(media_type, tmdb_id) DO UPDATE SET
                imdb_id = COALESCE(excluded.imdb_id, media_items.imdb_id),
                title = excluded.title,
                original_title = COALESCE(excluded.original_title, media_items.original_title),
                original_language = COALESCE(excluded.original_language, media_items.original_language),
                year = COALESCE(excluded.year, media_items.year),
                release_date = COALESCE(excluded.release_date, media_items.release_date),
                runtime_minutes = COALESCE(excluded.runtime_minutes, media_items.runtime_minutes),
                overview = COALESCE(excluded.overview, media_items.overview),
                poster_path = COALESCE(excluded.poster_path, media_items.poster_path),
                backdrop_path = COALESCE(excluded.backdrop_path, media_items.backdrop_path),
                vote_average = COALESCE(excluded.vote_average, media_items.vote_average),
                status = COALESCE(excluded.status, media_items.status),
                num_seasons = COALESCE(excluded.num_seasons, media_items.num_seasons),
                num_episodes = COALESCE(excluded.num_episodes, media_items.num_episodes),
                streaming_available = CASE
                    WHEN excluded.streaming_checked_at IS NOT NULL THEN excluded.streaming_available
                    ELSE media_items.streaming_available
                END,
                streaming_checked_at = COALESCE(excluded.streaming_checked_at, media_items.streaming_checked_at),
                in_watchlist = excluded.in_watchlist,
                watchlist_source = excluded.watchlist_source,
                letterboxd_users = excluded.letterboxd_users,
                updated_at = excluded.updated_at
            """,
            (
                media_type,
                tmdb_id,
                item.get("imdb_id"),
                item["title"],
                item.get("original_title"),
                item.get("original_language"),
                item.get("year"),
                item.get("release_date"),
                item.get("runtime_minutes"),
                item.get("overview"),
                item.get("poster_path"),
                item.get("backdrop_path"),
                item.get("vote_average"),
                item.get("status"),
                item.get("num_seasons"),
                item.get("num_episodes"),
                1 if item.get("streaming_available") else 0,
                item.get("streaming_checked_at"),
                eff_watchlist,
                eff_source,
                eff_users_json,
                now,
                now,
            ),
        )

        row = await db.fetchone(
            "SELECT id FROM media_items WHERE media_type = ? AND tmdb_id = ?",
            (media_type, tmdb_id),
        )
        assert row is not None
        return int(row["id"])


async def ensure_media_unit(
    db: Database,
    *,
    media_item_id: int,
    media_type: str,
    tmdb_id: int,
    season: int = 0,
    episode: int = 0,
    episode_title: str | None = None,
    air_date: str | None = None,
    runtime_minutes: int | None = None,
) -> dict[str, Any]:
    """Idempotently insert or update a playable media_units row (movies or TV S0..N)."""
    eff_season = 0 if media_type == "movie" else int(season)
    eff_episode = 0 if media_type == "movie" else int(episode)
    stream_key = make_stream_key(media_type, tmdb_id, season=eff_season, episode=eff_episode)
    now = time.time()

    await db.execute(
        """
        INSERT INTO media_units (
            media_item_id, stream_key, season, episode,
            episode_title, air_date, runtime_minutes, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(media_item_id, season, episode) DO UPDATE SET
            episode_title = COALESCE(excluded.episode_title, media_units.episode_title),
            air_date = COALESCE(excluded.air_date, media_units.air_date),
            runtime_minutes = COALESCE(excluded.runtime_minutes, media_units.runtime_minutes),
            updated_at = excluded.updated_at
        """,
        (
            int(media_item_id),
            stream_key,
            eff_season,
            eff_episode,
            episode_title,
            air_date,
            runtime_minutes,
            now,
        ),
    )
    row = await db.fetchone(
        "SELECT * FROM media_units WHERE media_item_id = ? AND season = ? AND episode = ?",
        (int(media_item_id), eff_season, eff_episode),
    )
    assert row is not None
    return dict(row)
