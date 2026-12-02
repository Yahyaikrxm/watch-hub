"""Tests for BeautifulSoup Letterboxd sync, exact ID caching, digital gate, exclusions, and 2-way safety."""

from __future__ import annotations

import json
import time

import httpx

from watchhub.config import AppSettings, SettingsRepository
from watchhub.core.services.fetcher import MediaFetcherService
from watchhub.core.services.letterboxd import (
    ExclusionRepository,
    LetterboxdSyncService,
    normalize_title,
)
from watchhub.core.services.scrapers import StreamScraper
from watchhub.core.services.strm_manager import StrmManager
from watchhub.core.services.tmdb import TMDBClient, ensure_media_unit, upsert_media_item
from watchhub.core.services.torbox import TorBoxClient
from watchhub.db.database import Database

HASH_X = "a" * 40


def test_parse_watchlist_and_film_page_html() -> None:
    html = """
    <html><body>
      <ul>
        <li class="poster-container">
          <div class="film-poster" data-film-slug="inception" data-item-name="Inception (2010)">
            <a href="/film/inception/">Inception</a>
          </div>
        </li>
        <li class="poster-container">
          <div class="react-component" data-item-slug="spider-man-brand-new-day" data-item-full-display-name="Spider-Man: Brand New Day (2026)">
          </div>
        </li>
      </ul>
      <a class="next" href="/xeldevv/watchlist/page/2/">Older</a>
    </body></html>
    """
    items, has_next = LetterboxdSyncService.parse_watchlist_html(html)
    assert has_next is True
    assert items == [
        {"slug": "inception", "title": "Inception", "year": 2010},
        {
            "slug": "spider-man-brand-new-day",
            "title": "Spider-Man: Brand New Day",
            "year": 2026,
        },
    ]

    film_html = """
    <html><body>
      <a data-track-action="IMDb" href="https://www.imdb.com/title/tt1375666/maindetails">IMDb</a>
      <a data-track-action="TMDB" href="https://www.themoviedb.org/movie/27205/">TMDB</a>
    </body></html>
    """
    ids = LetterboxdSyncService.parse_film_page_ids(film_html)
    assert ids == {"tmdb_id": 27205, "media_type": "movie", "imdb_id": "tt1375666"}

    # Non-Latin titles must not collapse to empty string
    assert normalize_title("기생충") == "기생충"
    assert normalize_title("Spider-Man: Brand New Day") == "spider man brand new day"


async def test_exclusion_punctuation_normalization(db: Database) -> None:
    repo = ExclusionRepository(db)
    await repo.add_exclusion("movie", title="Spider-Man: Brand New Day", year=2026)
    assert await repo.is_excluded(title="Spider-Man Brand New Day", year=2026) is True
    assert await repo.is_excluded(title="Spider-Man Brand New Day", year=2020) is False


async def test_letterboxd_two_way_sync_error_guard_local_preservation_and_digital_gate(
    db: Database, settings_repo: SettingsRepository, test_settings: AppSettings
) -> None:
    await settings_repo.patch_section(
        "letterboxd",
        {
            "users": ["xeldevv", "alinaygo"],
            "two_way_cleanup": True,
            "digital_release_gate": True,
            "provider_region": "US",
        },
    )

    state = {
        "xeldevv_fail": False,
        "xeldevv_slugs": ["inception"],
        "alinaygo_slugs": ["inception", "new-movie"],
        "new_movie_streaming": False,
        "film_page_hits": 0,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "letterboxd.com/xeldevv/watchlist/" in url:
            if state["xeldevv_fail"]:
                return httpx.Response(429, text="Rate limited")
            lis = "".join(
                f'<li class="poster-container"><div class="film-poster" data-film-slug="{s}" data-item-name="{s.title()} (2026)"></div></li>'
                for s in state["xeldevv_slugs"]
            )
            return httpx.Response(200, text=f"<html><body><ul>{lis}</ul></body></html>")

        if "letterboxd.com/alinaygo/watchlist/" in url:
            lis = "".join(
                f'<li class="poster-container"><div class="film-poster" data-film-slug="{s}" data-item-name="{s.title()} (2026)"></div></li>'
                for s in state["alinaygo_slugs"]
            )
            return httpx.Response(200, text=f"<html><body><ul>{lis}</ul></body></html>")

        if "letterboxd.com/film/inception/" in url:
            state["film_page_hits"] += 1
            return httpx.Response(
                200,
                text='<a href="https://www.themoviedb.org/movie/27205/">TMDB</a><a href="https://www.imdb.com/title/tt1375666/">IMDb</a>',
            )
        if "letterboxd.com/film/new-movie/" in url:
            state["film_page_hits"] += 1
            return httpx.Response(
                200,
                text='<a href="https://www.themoviedb.org/movie/999001/">TMDB</a><a href="https://www.imdb.com/title/tt9990001/">IMDb</a>',
            )

        if "api.themoviedb.org/3/movie/27205" in url:
            return httpx.Response(
                200,
                json={
                    "id": 27205,
                    "title": "Inception",
                    "original_language": "en",
                    "release_date": "2010-07-16",
                    "runtime": 148,
                    "external_ids": {"imdb_id": "tt1375666"},
                    "watch/providers": {"results": {"US": {"flatrate": [{"provider_id": 8}]}}},
                },
            )
        if "api.themoviedb.org/3/movie/999001/watch/providers" in url:
            providers = {"US": {"buy": [{"provider_id": 2}]}} if state["new_movie_streaming"] else {}
            return httpx.Response(200, json={"results": providers})
        if "api.themoviedb.org/3/movie/999001" in url:
            providers = {"US": {"buy": [{"provider_id": 2}]}} if state["new_movie_streaming"] else {}
            return httpx.Response(
                200,
                json={
                    "id": 999001,
                    "title": "New Movie",
                    "original_language": "en",
                    "release_date": "2026-12-01",
                    "runtime": 115,
                    "external_ids": {"imdb_id": "tt9990001"},
                    "watch/providers": {"results": providers},
                },
            )
        if "torrentio.strem.fun" in url:
            return httpx.Response(
                200,
                json={
                    "streams": [
                        {
                            "infoHash": HASH_X,
                            "title": "New.Movie.2026.2160p.WEB-DL.HEVC.mkv",
                            "description": "👤 50 💾 12.0 GB",
                        }
                    ]
                },
            )
        if "api.torbox.app/v1/api/torrents/checkcached" in url:
            return httpx.Response(200, json={"success": True, "data": {HASH_X: True}})
        if "api.torbox.app/v1/api/torrents/createtorrent" in url:
            return httpx.Response(
                200,
                json={"success": True, "detail": "Found Cached Torrent", "data": {"torrent_id": 5}},
            )
        return httpx.Response(200, json={})

    strm_mgr = StrmManager(
        test_settings.movies_dir,
        test_settings.shows_dir,
        test_settings.fast_play_public_host,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        tmdb = TMDBClient(client, test_settings.tmdb_api_key, db=db)
        lb = LetterboxdSyncService(
            db=db,
            http_client=client,
            tmdb_client=tmdb,
            strm_manager=strm_mgr,
            settings_repo=settings_repo,
            settings=test_settings,
        )
        fetcher = MediaFetcherService(
            db=db,
            settings=test_settings,
            settings_repo=settings_repo,
            tmdb_client=tmdb,
            scraper=StreamScraper(client, comet_enabled=False),
            torbox_client=TorBoxClient(client, test_settings.torbox_api_key),
            strm_manager=strm_mgr,
            http_client=client,
        )

        # 1) Initial sync: caches film pages, attributes both users to Inception, sets digital gate on New Movie
        res1 = await lb.sync_once()
        assert res1["added"] == 2
        assert state["film_page_hits"] == 2

        inc = await db.fetchone("SELECT * FROM media_items WHERE tmdb_id = 27205")
        assert inc is not None
        assert json.loads(inc["letterboxd_users"]) == ["alinaygo", "xeldevv"]

        # Digital release gate holds New Movie until streaming_available == 1
        new_m = await db.fetchone("SELECT * FROM media_items WHERE tmdb_id = 999001")
        assert new_m is not None
        assert new_m["streaming_available"] == 0
        await fetcher.sync_watchlist_streams()
        new_unit = await db.fetchone(
            "SELECT * FROM media_units WHERE media_item_id = ?", (new_m["id"],)
        )
        assert new_unit is None  # skipped by gate!

        # 2) Film flips to streaming_available -> next sync unlocks fetch
        state["new_movie_streaming"] = True
        await lb.sync_once()
        assert state["film_page_hits"] == 2  # cached in letterboxd_film_cache!
        await fetcher.sync_watchlist_streams()
        new_unit2 = await db.fetchone(
            "SELECT * FROM media_units WHERE media_item_id = ?", (new_m["id"],)
        )
        assert new_unit2 is not None
        assert new_unit2["active_info_hash"] == HASH_X

        # 3) Failed scrape on xeldevv (429) MUST NOT remove items!
        state["xeldevv_fail"] = True
        state["alinaygo_slugs"] = []
        res_err = await lb.sync_once()
        assert res_err["all_targets_ok"] is False
        assert res_err["removed"] == 0
        still_there = await db.fetchone("SELECT in_watchlist FROM media_items WHERE tmdb_id = 27205")
        assert still_there is not None and still_there["in_watchlist"] == 1

        # 4) Seed local video on New Movie AND mark a third manual item; drop both from Letterboxd cleanly
        local_vid = test_settings.movies_dir / "New Movie (2026)" / "New Movie (2026).mkv"
        local_vid.parent.mkdir(parents=True, exist_ok=True)
        local_vid.write_bytes(b"VIDEO")
        await db.execute(
            "UPDATE media_units SET local_video_path = ? WHERE id = ?",
            (str(local_vid), new_unit2["id"]),
        )
        await upsert_media_item(
            db,
            {"media_type": "movie", "tmdb_id": 603, "title": "The Matrix", "year": 1999},
            in_watchlist=True,
            watchlist_source="both",
            letterboxd_users=["xeldevv"],
        )

        # Inception has a .strm with NO local video; New Movie HAS local video; The Matrix is 'both'
        inc_unit = await ensure_media_unit(
            db, media_item_id=int(inc["id"]), media_type="movie", tmdb_id=27205
        )
        inc_strm = strm_mgr.write_strm("movie", "Inception", 2010, inc_unit["stream_key"])
        await db.execute(
            "UPDATE media_units SET strm_path = ? WHERE id = ?",
            (str(inc_strm), inc_unit["id"]),
        )

        state["xeldevv_fail"] = False
        state["xeldevv_slugs"] = []
        state["alinaygo_slugs"] = []
        res_clean = await lb.sync_once()
        assert res_clean["all_targets_ok"] is True
        assert res_clean["removed"] == 3

        # Inception .strm deleted, in_watchlist=0
        assert not inc_strm.exists()
        inc_after = await db.fetchone("SELECT in_watchlist FROM media_items WHERE tmdb_id = 27205")
        assert inc_after is not None and inc_after["in_watchlist"] == 0

        # New Movie local video PRESERVED while in_watchlist=0
        assert local_vid.is_file()
        new_after = await db.fetchone("SELECT in_watchlist FROM media_items WHERE tmdb_id = 999001")
        assert new_after is not None and new_after["in_watchlist"] == 0

        # The Matrix ('both') demoted cleanly to 'manual', still in_watchlist=1!
        mat_after = await db.fetchone(
            "SELECT in_watchlist, watchlist_source FROM media_items WHERE tmdb_id = 603"
        )
        assert mat_after is not None
        assert mat_after["in_watchlist"] == 1
        assert mat_after["watchlist_source"] == "manual"
