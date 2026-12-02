"""Two-way Letterboxd watchlist/list scraper, film-page TMDB/IMDb resolver, and exclusions."""

from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from bs4 import BeautifulSoup

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.services.log_store import StructuredLogStore
from watchhub.core.services.strm_manager import StrmManager, notify_fastplay_invalidate
from watchhub.core.services.tmdb import TMDBClient, upsert_media_item
from watchhub.db.database import Database

_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_TITLE_YEAR_RE = re.compile(r"^(.*?)\s*\((\d{4})\)\s*$")
_TMDB_LINK_RE = re.compile(r"themoviedb\.org/(movie|tv)/(\d+)", re.IGNORECASE)
_IMDB_LINK_RE = re.compile(r"imdb\.com/title/(tt\d+)", re.IGNORECASE)
_SLUG_PATH_RE = re.compile(r"/film/([^/?#]+)/?")


def normalize_title(title: str) -> str:
    """Normalize title into lowercase tokens while preserving non-Latin titles."""
    raw = str(title or "").strip()
    if not raw:
        return ""
    decomposed = unicodedata.normalize("NFKD", raw)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    latin_tokens = re.findall(r"[a-z0-9]+", ascii_only.lower())
    if latin_tokens:
        return " ".join(latin_tokens)
    unicode_tokens = re.findall(r"\w+", raw.lower())
    return " ".join(unicode_tokens)


def is_newly_released_movie(year: int | None, release_date: str | None) -> bool:
    """Return True if movie is unreleased, upcoming, or released within the last 365 days."""
    today = datetime.now(timezone.utc).date()
    if release_date:
        try:
            rel = date.fromisoformat(str(release_date).strip()[:10])
            return rel >= (today - timedelta(days=365))
        except ValueError:
            pass
    if year is not None:
        return int(year) >= (today.year - 1)
    return False


class ExclusionRepository:
    """Manages media exclusions preventing deleted items from being re-synced."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def add_exclusion(
        self,
        media_type: str,
        *,
        tmdb_id: int | None = None,
        imdb_id: str | None = None,
        title: str = "",
        year: int | None = None,
    ) -> None:
        norm = normalize_title(title)
        mtype = media_type if media_type in ("movie", "tv") else "unknown"
        if await self.is_excluded(
            tmdb_id=tmdb_id, imdb_id=imdb_id, title=title, year=year
        ):
            return
        await self.db.execute(
            """
            INSERT INTO exclusions (media_type, tmdb_id, imdb_id, normalized_title, year, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (mtype, tmdb_id, imdb_id, norm, year, time.time()),
        )

    async def remove_exclusion(
        self,
        media_type: str,
        *,
        tmdb_id: int | None = None,
        imdb_id: str | None = None,
        title: str = "",
    ) -> None:
        norm = normalize_title(title)
        if tmdb_id is not None:
            await self.db.execute(
                "DELETE FROM exclusions WHERE tmdb_id = ?", (int(tmdb_id),)
            )
        if imdb_id:
            await self.db.execute(
                "DELETE FROM exclusions WHERE imdb_id = ?", (imdb_id,)
            )
        if norm:
            await self.db.execute(
                "DELETE FROM exclusions WHERE normalized_title = ? AND (media_type = ? OR media_type = 'unknown')",
                (norm, media_type if media_type in ("movie", "tv") else "unknown"),
            )

    async def is_excluded(
        self,
        *,
        tmdb_id: int | None = None,
        imdb_id: str | None = None,
        title: str = "",
        year: int | None = None,
    ) -> bool:
        if tmdb_id is not None:
            row = await self.db.fetchone(
                "SELECT 1 FROM exclusions WHERE tmdb_id = ? LIMIT 1", (int(tmdb_id),)
            )
            if row is not None:
                return True
        if imdb_id:
            row = await self.db.fetchone(
                "SELECT 1 FROM exclusions WHERE imdb_id = ? LIMIT 1", (imdb_id,)
            )
            if row is not None:
                return True
        norm = normalize_title(title)
        if norm:
            rows = await self.db.fetchall(
                "SELECT year FROM exclusions WHERE normalized_title = ?", (norm,)
            )
            for row in rows:
                ex_year = row["year"]
                if ex_year is None or year is None or abs(int(ex_year) - int(year)) <= 1:
                    return True
        return False


def _split_display_name(raw_name: str) -> tuple[str, int | None]:
    text = str(raw_name or "").strip()
    m = _TITLE_YEAR_RE.match(text)
    if m:
        return m.group(1).strip(), int(m.group(2))
    return text, None


class LetterboxdSyncService:
    """Scrapes Letterboxd watchlists/lists with BeautifulSoup and syncs safely to SQLite."""

    def __init__(
        self,
        *,
        db: Database,
        http_client: httpx.AsyncClient,
        tmdb_client: TMDBClient,
        strm_manager: StrmManager,
        settings_repo: SettingsRepository,
        settings: AppSettings,
        log_store: StructuredLogStore | None = None,
        date_sync: Any | None = None,
    ) -> None:
        self.db = db
        self.http_client = http_client
        self.tmdb_client = tmdb_client
        self.strm_manager = strm_manager
        self.settings_repo = settings_repo
        self.settings = settings
        self.log_store = log_store
        self.date_sync = date_sync
        self.exclusions = ExclusionRepository(db)

    def _log(self, level: str, msg: str, ctx: dict[str, Any] | None = None) -> None:
        if self.log_store is not None:
            self.log_store.log("letterboxd", level, msg, ctx)

    @staticmethod
    def parse_watchlist_html(html: str) -> tuple[list[dict[str, Any]], bool]:
        """Parse Letterboxd watchlist/list HTML using BeautifulSoup (no raw regex HTML)."""
        soup = BeautifulSoup(html, "lxml")
        items: list[dict[str, Any]] = []
        seen_slugs: set[str] = set()

        containers = soup.select("[data-film-slug], [data-item-slug]")
        if not containers:
            containers = soup.select("li.poster-container, li.posteritem")

        for el in containers:
            slug = str(
                el.get("data-film-slug") or el.get("data-item-slug") or ""
            ).strip().strip("/")
            if not slug:
                link = el.select_one('a[href*="/film/"]')
                if link and link.get("href"):
                    m = _SLUG_PATH_RE.search(str(link["href"]))
                    if m:
                        slug = m.group(1).strip("/")
            if not slug or slug in seen_slugs:
                continue

            raw_name = (
                el.get("data-item-name")
                or el.get("data-item-full-display-name")
                or el.get("data-film-name")
                or ""
            )
            if not raw_name:
                img = el.select_one("img[alt]")
                if img and img.get("alt"):
                    raw_name = str(img["alt"])
            if not raw_name:
                link = el.select_one("a[title]")
                if link and link.get("title"):
                    raw_name = str(link["title"])

            title, year = _split_display_name(str(raw_name))
            if year is None and el.get("data-film-release-year"):
                raw_yr = str(el.get("data-film-release-year")).strip()
                if raw_yr.isdigit():
                    year = int(raw_yr)
            if not title:
                title = slug.replace("-", " ").title()

            seen_slugs.add(slug)
            items.append({"slug": slug, "title": title, "year": year})

        has_next = bool(soup.select_one("a.next"))
        return items, has_next

    @staticmethod
    def parse_film_page_ids(html: str) -> dict[str, Any]:
        """Extract official TMDB and IMDb identifiers from a Letterboxd film page."""
        soup = BeautifulSoup(html, "lxml")
        result: dict[str, Any] = {
            "tmdb_id": None,
            "media_type": None,
            "imdb_id": None,
        }
        for a in soup.select("a[href]"):
            href = str(a.get("href") or "")
            if result["tmdb_id"] is None:
                tm = _TMDB_LINK_RE.search(href)
                if tm:
                    result["media_type"] = tm.group(1).lower()
                    result["tmdb_id"] = int(tm.group(2))
            if result["imdb_id"] is None:
                im = _IMDB_LINK_RE.search(href)
                if im:
                    result["imdb_id"] = im.group(1)
        return result

    async def _scrape_target(
        self, target: str, *, max_pages: int = 50
    ) -> tuple[bool, list[dict[str, Any]]]:
        clean = target.strip().strip("/")
        if not clean:
            return True, []
        base_path = clean if "/list/" in clean else f"{clean}/watchlist"
        collected: list[dict[str, Any]] = []
        seen: set[str] = set()

        for page in range(1, max_pages + 1):
            url = f"https://letterboxd.com/{base_path}/page/{page}/"
            try:
                resp = await self.http_client.get(
                    url,
                    headers={"User-Agent": _USER_AGENT},
                    timeout=12.0,
                    follow_redirects=True,
                )
            except Exception as exc:
                self._log(
                    "WARNING",
                    "Letterboxd page request failed",
                    {"target": target, "page": page, "error": str(exc)},
                )
                return False, []

            if resp.status_code != 200:
                self._log(
                    "WARNING",
                    "Letterboxd returned non-200 status",
                    {"target": target, "page": page, "status": resp.status_code},
                )
                return False, []

            page_items, has_next = self.parse_watchlist_html(resp.text)
            for item in page_items:
                if item["slug"] not in seen:
                    seen.add(item["slug"])
                    collected.append(item)

            if not has_next or not page_items:
                break
            await asyncio.sleep(0.05)

        return True, collected

    async def resolve_film_slug(
        self, slug: str, title: str, year: int | None
    ) -> dict[str, Any] | None:
        """Resolve Letterboxd film slug to authoritative (media_type, tmdb_id, imdb_id)."""
        cached = await self.db.fetchone(
            "SELECT * FROM letterboxd_film_cache WHERE slug = ?",
            (slug,),
        )
        if cached is not None and cached["tmdb_id"] and cached["media_type"]:
            return {
                "media_type": cached["media_type"],
                "tmdb_id": int(cached["tmdb_id"]),
                "imdb_id": cached["imdb_id"],
                "title": cached["title"] or title,
                "year": cached["year"] if cached["year"] is not None else year,
            }

        ids: dict[str, Any] = {"tmdb_id": None, "media_type": None, "imdb_id": None}
        try:
            resp = await self.http_client.get(
                f"https://letterboxd.com/film/{slug}/",
                headers={"User-Agent": _USER_AGENT},
                timeout=12.0,
                follow_redirects=True,
            )
            if resp.status_code == 200:
                ids = self.parse_film_page_ids(resp.text)
        except Exception:
            pass

        resolved: dict[str, Any] | None = None
        if ids["tmdb_id"] and ids["media_type"]:
            if ids["media_type"] == "tv":
                resolved = await self.tmdb_client.get_tv_details(int(ids["tmdb_id"]))
            else:
                resolved = await self.tmdb_client.get_movie_details(int(ids["tmdb_id"]))
        elif ids["imdb_id"]:
            found = await self.tmdb_client.find_by_imdb(str(ids["imdb_id"]))
            if found:
                if found["media_type"] == "tv":
                    resolved = await self.tmdb_client.get_tv_details(int(found["tmdb_id"]))
                else:
                    resolved = await self.tmdb_client.get_movie_details(int(found["tmdb_id"]))

        if resolved is None:
            # Strict fallback only: require exact normalized title match and +/-1 year
            norm_req = normalize_title(title)
            candidates = await self.tmdb_client.search_multi(title)
            strict_matches: list[dict[str, Any]] = []
            for cand in candidates:
                cand_titles = {
                    normalize_title(cand.get("title") or ""),
                    normalize_title(cand.get("original_title") or ""),
                }
                if norm_req not in cand_titles:
                    continue
                cand_yr = cand.get("year")
                if year is not None and cand_yr is not None and abs(int(cand_yr) - int(year)) > 1:
                    continue
                strict_matches.append(cand)

            if strict_matches:
                best = strict_matches[0]
                if best["media_type"] == "tv":
                    resolved = await self.tmdb_client.get_tv_details(int(best["tmdb_id"]))
                else:
                    resolved = await self.tmdb_client.get_movie_details(int(best["tmdb_id"]))

        if resolved is None:
            return None

        await self.db.execute(
            """
            INSERT INTO letterboxd_film_cache (slug, tmdb_id, imdb_id, media_type, title, year, cached_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                tmdb_id = excluded.tmdb_id,
                imdb_id = excluded.imdb_id,
                media_type = excluded.media_type,
                title = excluded.title,
                year = excluded.year,
                cached_at = excluded.cached_at
            """,
            (
                slug,
                int(resolved["tmdb_id"]),
                resolved.get("imdb_id") or ids.get("imdb_id"),
                resolved["media_type"],
                resolved["title"],
                resolved.get("year"),
                time.time(),
            ),
        )
        return resolved

    async def sync_once(self) -> dict[str, Any]:
        """Run a full guarded two-way Letterboxd watchlist sync."""
        lb_cfg = await self.settings_repo.get_section("letterboxd")
        targets = [str(u).strip() for u in (lb_cfg.get("users") or []) if str(u).strip()]
        two_way_cleanup = bool(lb_cfg.get("two_way_cleanup", True))
        digital_gate = bool(lb_cfg.get("digital_release_gate", True))
        provider_region = str(lb_cfg.get("provider_region", "US"))

        if not targets:
            return {"targets": 0, "added": 0, "updated": 0, "removed": 0, "all_targets_ok": True}

        all_targets_ok = True
        slug_users: dict[str, set[str]] = {}
        slug_meta: dict[str, dict[str, Any]] = {}

        for target in targets:
            ok, entries = await self._scrape_target(target)
            if not ok:
                all_targets_ok = False
                continue
            label = target.strip().strip("/").split("/")[0]
            for entry in entries:
                slug = entry["slug"]
                slug_users.setdefault(slug, set()).add(label)
                slug_meta.setdefault(slug, entry)

        seen_keys: dict[tuple[str, int], set[str]] = {}
        seen_details: dict[tuple[str, int], dict[str, Any]] = {}

        for slug, users in slug_users.items():
            meta = slug_meta[slug]
            if await self.exclusions.is_excluded(title=meta["title"], year=meta["year"]):
                continue
            resolved = await self.resolve_film_slug(slug, meta["title"], meta["year"])
            if resolved is None:
                continue
            key = (str(resolved["media_type"]), int(resolved["tmdb_id"]))
            if await self.exclusions.is_excluded(
                tmdb_id=key[1],
                imdb_id=resolved.get("imdb_id"),
                title=resolved.get("title", ""),
                year=resolved.get("year"),
            ):
                continue
            seen_keys.setdefault(key, set()).update(users)
            seen_details[key] = resolved

        added = 0
        updated = 0
        removed = 0
        strm_changed = False

        for key, users in seen_keys.items():
            mtype, tmdb_id = key
            existing = await self.db.fetchone(
                "SELECT * FROM media_items WHERE media_type = ? AND tmdb_id = ?",
                (mtype, tmdb_id),
            )
            detail = seen_details[key]

            if existing is None:
                # Freshly resolved item: ensure full details + watch/providers
                if "overview" not in detail:
                    detail = (
                        await self.tmdb_client.get_tv_details(tmdb_id)
                        if mtype == "tv"
                        else await self.tmdb_client.get_movie_details(
                            tmdb_id, provider_region=provider_region
                        )
                    )
                await upsert_media_item(
                    self.db,
                    detail,
                    in_watchlist=True,
                    watchlist_source="letterboxd",
                    letterboxd_users=sorted(users),
                )
                added += 1
            else:
                prev_source = existing["watchlist_source"]
                prev_in_wl = int(existing["in_watchlist"])
                new_source = (
                    "both"
                    if prev_in_wl == 1 and prev_source in ("manual", "both")
                    else "letterboxd"
                )
                # Refresh digital availability for newly released waiting movies
                streaming_avail = bool(existing["streaming_available"])
                checked_at = existing["streaming_checked_at"]
                if (
                    digital_gate
                    and mtype == "movie"
                    and not streaming_avail
                    and is_newly_released_movie(existing["year"], existing["release_date"])
                ):
                    ok_chk, avail_now = await self.tmdb_client.check_movie_streaming_available(
                        tmdb_id, region=provider_region
                    )
                    if ok_chk:
                        streaming_avail = avail_now
                        checked_at = time.time()

                await self.db.execute(
                    """
                    UPDATE media_items
                    SET in_watchlist = 1,
                        watchlist_source = ?,
                        letterboxd_users = ?,
                        streaming_available = ?,
                        streaming_checked_at = COALESCE(?, streaming_checked_at),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_source,
                        json.dumps(sorted(users)),
                        1 if streaming_avail else 0,
                        checked_at,
                        time.time(),
                        int(existing["id"]),
                    ),
                )
                updated += 1

        # Safe two-way removal ONLY if EVERY target scraped cleanly
        if two_way_cleanup and all_targets_ok:
            tracked_rows = await self.db.fetchall(
                """
                SELECT * FROM media_items
                WHERE in_watchlist = 1
                  AND watchlist_source IN ('letterboxd', 'both')
                """
            )
            now = time.time()
            for row in tracked_rows:
                key = (str(row["media_type"]), int(row["tmdb_id"]))
                if key in seen_keys:
                    continue
                item_id = int(row["id"])
                if row["watchlist_source"] == "both":
                    await self.db.execute(
                        """
                        UPDATE media_items
                        SET watchlist_source = 'manual',
                            letterboxd_users = '[]',
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (now, item_id),
                    )
                else:
                    await self.db.execute(
                        """
                        UPDATE media_items
                        SET in_watchlist = 0,
                            watchlist_source = NULL,
                            letterboxd_users = '[]',
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (now, item_id),
                    )
                    units = await self.db.fetchall(
                        "SELECT id, stream_key, strm_path, local_video_path FROM media_units WHERE media_item_id = ?",
                        (item_id,),
                    )
                    for u in units:
                        if not u["local_video_path"]:
                            if u["strm_path"]:
                                self.strm_manager.remove_strm(u["strm_path"])
                                strm_changed = True
                            await self.db.execute(
                                """
                                UPDATE media_units
                                SET strm_path = NULL, strm_hidden = 0, updated_at = ?
                                WHERE id = ?
                                """,
                                (now, int(u["id"])),
                            )
                            await notify_fastplay_invalidate(
                                self.http_client,
                                self.settings.fast_play_internal_url,
                                str(u["stream_key"]),
                            )
                removed += 1

        await self.db.execute(
            """
            INSERT INTO activity_events (category, action, title, detail, metadata_json, created_at)
            VALUES ('letterboxd', 'sync', 'Letterboxd Sync', ?, ?, ?)
            """,
            (
                f"Added {added}, updated {updated}, removed {removed}",
                json.dumps(
                    {
                        "added": added,
                        "updated": updated,
                        "removed": removed,
                        "all_targets_ok": all_targets_ok,
                    }
                ),
                time.time(),
            ),
        )
        self._log(
            "INFO",
            "Completed Letterboxd sync",
            {
                "added": added,
                "updated": updated,
                "removed": removed,
                "all_targets_ok": all_targets_ok,
            },
        )
        if strm_changed and self.date_sync is not None:
            self.date_sync.schedule_sync()

        return {
            "targets": len(targets),
            "added": added,
            "updated": updated,
            "removed": removed,
            "all_targets_ok": all_targets_ok,
        }
