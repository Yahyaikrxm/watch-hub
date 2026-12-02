# Watch Hub (`watch-hub`) Progress Tracker

Quota log:
- Started Phase 1 at **65% remaining** → **59% remaining** after Phase 1 (~6% used).
- Started Phase 2 at **59% remaining** → **52% remaining** after Phase 2 (~7% used).
- Started Phase 3 + Phase 4 at **52% remaining**.

## Phases
- [x] **Phase 1**: Foundation, SQLite WAL schema, config/logging, and isolated Fast-Play proxy (`:8899`)
- [x] **Phase 2**: TMDB client, parallel scrapers, balanced 4K HDR/DV scorer, TorBox client, STRM manager, and state-machine downloader
- [x] **Phase 3**: Letterboxd two-way sync, background fetcher, Jellyfin client, automation/Janitor, hardened A→Z date sync, and Core FastAPI routes
- [ ] **Phase 4**: Impeccable visual direction lock, frontend scaffold, 3-tab navigation, and Library view
- [ ] **Phase 5**: Media Detail Sheet, Stream Picker, Activity view, Settings view, Toasts, Playwright & Impeccable verification, and `DESIGN.md`
- [ ] **Phase 6**: Production Dockerfile & compose, legacy migration (`migrate_legacy.py`), live cutover on `:3000`/`:8899`, 44 GB cleanup, and GitHub push

## Phase 1 Summary (Commit `4dc4fa9`)
- Built config (`AppSettings`, `SettingsRepository`), SQLite WAL schema/migrations, rotating secret-scrubbed `StructuredLogStore`, and isolated `watch-fastplay` (`:8899`) proxy.
- Verified: **12 passed in 5.26s**.

## Phase 2 Summary (Commit `b523f44`)
- Built `tmdb.py`, `scrapers.py`, `scorer.py`, `torbox.py`, `strm_manager.py`, and `downloader.py`.
- Verified: **22 passed in 6.50s**.

## Phase 3 Summary (Completed)
- **Files built**:
  - `backend/watchhub/core/services/letterboxd.py` (`LetterboxdSyncService`, `ExclusionRepository`, BeautifulSoup scraping, `letterboxd_film_cache`, digital-release gate, error-safe 2-way cleanup)
  - `backend/watchhub/core/services/fetcher.py` (`MediaFetcherService` with `select_and_install_stream`, `fetch_streams_for_unit`, `fetch_best_for_unit`, `sync_watchlist_streams`)
  - `backend/watchhub/core/services/jellyfin.py` (`JellyfinClient`)
  - `backend/watchhub/core/services/automation.py` (`AutomationService`: watch-triggered downloads, upcoming TV airing queue separated from recent, SQLite-timestamp Janitor)
  - `backend/watchhub/core/services/date_sync.py` (`DateSyncService`: debounced `UID 1000` A→Z Jan-2020 sync, leading-article-only sort, escaped SQL `LIKE`)
  - `backend/watchhub/core/routes/{library,streams,downloads,activity,settings}.py` & `backend/watchhub/core/app.py` (Core FastAPI `:3000`)
  - Tests: `backend/tests/{test_letterboxd,test_janitor,test_tv_seasons,test_core_api}.py`
- **Verified checks**:
  - `docker run --rm --user 1000:1000 -e HOME=/tmp -v /home/yxhyai/watch-hub:/app watch-hub-test pytest -v -o cache_dir=/tmp/pytest_cache` -> **29 passed in 9.20s** (`0` warnings, `0` skipped)

## Next Phase Kickoff (Phase 4 — Active)
- Locked visual direction: **Apple TV / Infuse Dark Glass** (`seed:a07ddc3a5735b53f`, `canon`).
- Record Impeccable surface brief, scaffold `frontend/`, build `Navigation`, `MediaGrid`, `MediaCard`, and `LibraryView`, verify with `npm run typecheck && npm run build`.
