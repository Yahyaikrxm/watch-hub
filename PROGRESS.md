# Watch Hub (`watch-hub`) Progress Tracker

Quota log:
- Started Phase 1 at **65% remaining** → **59% remaining** after Phase 1 (~6% used).
- Started Phase 2 at **59% remaining**.

## Phases
- [x] **Phase 1**: Foundation, SQLite WAL schema, config/logging, and isolated Fast-Play proxy (`:8899`)
- [x] **Phase 2**: TMDB client, parallel scrapers, balanced 4K HDR/DV scorer, TorBox client, STRM manager, and state-machine downloader
- [ ] **Phase 3**: Letterboxd two-way sync, background fetcher, Jellyfin client, automation/Janitor, hardened A→Z date sync, and Core FastAPI routes
- [ ] **Phase 4**: Impeccable visual direction lock, frontend scaffold, 3-tab navigation, and Library view
- [ ] **Phase 5**: Media Detail Sheet, Stream Picker, Activity view, Settings view, Toasts, Playwright & Impeccable verification, and `DESIGN.md`
- [ ] **Phase 6**: Production Dockerfile & compose, legacy migration (`migrate_legacy.py`), live cutover on `:3000`/`:8899`, 44 GB cleanup, and GitHub push

## Phase 1 Summary (Commit `4dc4fa9`)
- Built config (`AppSettings`, `SettingsRepository`), SQLite WAL schema/migrations (`9` domain tables + `schema_version`), rotating secret-scrubbed `StructuredLogStore`, and isolated `watch-fastplay` (`:8899`) proxy.
- Verified: **12 passed in 5.26s**.

## Phase 2 Summary (Completed)
- **Files built**:
  - `backend/watchhub/core/services/tmdb.py` (`TMDBClient`, `make_stream_key`, `upsert_media_item`, `ensure_media_unit`, full `Season 0` Specials through `Season N`)
  - `backend/watchhub/core/services/scrapers.py` (`parse_release`, `is_relevant_release`, parallel `StreamScraper` for Torrentio + Comet with deduplication)
  - `backend/watchhub/core/services/scorer.py` (`score_candidates`, `pick_best_candidate`, Balanced 4K HDR/DV weights, real TMDB runtime cap, `original_language`-aware foreign-dub rejection, zero `"ts" in "dts"` bug)
  - `backend/watchhub/core/services/torbox.py` (`TorBoxClient` with `check_cached`, `add_torrent`, `get_my_torrents`, `delete_torrent`, `request_download_link`, zero WebDAV password URLs)
  - `backend/watchhub/core/services/strm_manager.py` (`StrmManager` writing clean `.strm`/`.strm.hidden` pointing to `192.168.2.30:8899/stream/{stream_key}.mkv` + `notify_fastplay_invalidate`)
  - `backend/watchhub/core/services/downloader.py` (`DownloadManager`, `Aria2Runner` passing CDN URLs via stdin `--input-file=-`, per-task locks, `Make Primary` honoring, race-free cancel + `409` on completed, `delete_local_video`)
  - Tests: `backend/tests/{test_scrapers,test_scorer,test_downloader_cancel}.py`
- **Verified checks**:
  - `docker run --rm --user 1000:1000 -e HOME=/tmp -v /home/yxhyai/watch-hub:/app watch-hub-test pytest -v -o cache_dir=/tmp/pytest_cache` -> **22 passed in 6.50s** (`0` warnings, `0` skipped)
- **Live server status**: Legacy containers and `/mnt/external_hdd` media directories untouched.

## Next Phase Kickoff (Phase 3)
- Build under `backend/watchhub/core/`:
  1. `services/letterboxd.py` — BeautifulSoup watchlist/list scraper, `letterboxd_film_cache` exact TMDB/IMDb resolver, user attribution, digital-release gate, safe two-way removal (only when all scrapes succeed cleanly; preserves manual items & local downloads).
  2. `services/fetcher.py` — Background stream resolver for watchlist movies and multi-season TV (`Season 0..N` or `1..N`), writing `.strm` + triggering Fast-Play pre-cache.
  3. `services/jellyfin.py` — Async Jellyfin REST client (`/Sessions`, `/Users`, `/Users/{uid}/Items`, `/Library/Refresh`).
  4. `services/automation.py` — Watch-triggered auto-downloads (polling Jellyfin `/Sessions` + Fast-Play `/status`), upcoming TV airing queue (`scheduled` vs `fetched` separated), and SQLite-timestamp Janitor (`downloaded_at` / `last_played_at` — immune to Jan-2020 `st_mtime`).
  5. `services/date_sync.py` — Debounced `UID 1000:1000` A→Z Jan-2020 mtime + Jellyfin `BaseItems` sync (leading articles only, SQL `LIKE` escaped, safe `season * 1000 + episode` spacing).
  6. `routes/{library,streams,downloads,activity,settings}.py` & `core/app.py` — Full FastAPI `:3000` API + lifespan workers + zero leaked secrets.
- Verify with full backend `pytest -v` (`test_letterboxd.py`, `test_janitor.py`, `test_tv_seasons.py`, `test_core_api.py`).
