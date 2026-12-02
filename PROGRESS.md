# Watch Hub (`watch-hub`) Progress Tracker

Quota baseline: Started Phase 1 at 65% used / 35% remaining on 5h limit.

## Phases
- [x] **Phase 1**: Foundation, SQLite WAL schema, config/logging, and isolated Fast-Play proxy (`:8899`)
- [ ] **Phase 2**: TMDB client, parallel scrapers, balanced 4K HDR/DV scorer, TorBox client, STRM manager, and state-machine downloader
- [ ] **Phase 3**: Letterboxd two-way sync, background fetcher, Jellyfin client, automation/Janitor, hardened A→Z date sync, and Core FastAPI routes
- [ ] **Phase 4**: Impeccable visual direction lock, frontend scaffold, 3-tab navigation, and Library view
- [ ] **Phase 5**: Media Detail Sheet, Stream Picker, Activity view, Settings view, Toasts, Playwright & Impeccable verification, and `DESIGN.md`
- [ ] **Phase 6**: Production Dockerfile & compose, legacy migration (`migrate_legacy.py`), live cutover on `:3000`/`:8899`, 44 GB cleanup, and GitHub push

## Phase 1 Summary (Completed)
- **Files built**:
  - Repo & config: `.gitignore`, `.env.example`, `PRODUCT.md`, `PROGRESS.md`, `pyproject.toml`, `Dockerfile` (`backend-base` + `backend-test`)
  - Foundation: `backend/watchhub/__init__.py`, `backend/watchhub/config.py`, `backend/watchhub/db/{database,migrations,models}.py`, `backend/watchhub/core/services/log_store.py`
  - Fast-Play proxy: `backend/watchhub/fastplay/{telemetry,range_proxy,cache_engine,app}.py`
  - Tests: `backend/tests/{conftest,test_database_and_config,test_fastplay_range,test_cache_invalidation}.py`
- **Verified checks**:
  - `docker build --target backend-test -t watch-hub-test .` -> exit `0`
  - `docker run --rm --user 1000:1000 -e HOME=/tmp -v /home/yxhyai/watch-hub:/app watch-hub-test pytest -v -o cache_dir=/tmp/pytest_cache` -> **12 passed in 5.26s** (`0` warnings, `0` skipped)
- **Live server status**: Legacy containers and media directories untouched.

## Next Phase Kickoff (Phase 2)
- Build under `backend/watchhub/core/services/`:
  1. `tmdb.py` — async `httpx` client with SQLite/poster cache and full `Season 0 (Specials)` through `Season N` episode metadata.
  2. `scrapers.py` — parallel Torrentio + Comet async scraper, single shared release parser (`parse_release`), strict title/year/episode validation, and duplicate release collapsing.
  3. `scorer.py` — Balanced 4K HDR/DV scorer (word-boundary CAM/TS rejection fixing `"ts" in "dts"`, real TMDB runtime `max_gb_per_hour` cap, smooth target-bitrate curve, `original_language`-aware foreign-dub rejection).
  4. `torbox.py` — async TorBox v1 REST client (`checkcached`, `createtorrent`, `mylist`, `requestdl`, `controltorrent/delete`).
  5. `strm_manager.py` — clean `.strm`/`.strm.hidden` writer pointing to `http://{FAST_PLAY_PUBLIC_HOST}/stream/{stream_key}.mkv` with zero `.cache`/`.meta.json` clutter inside media directories.
  6. `downloader.py` — per-task `asyncio.Lock` `aria2c` state machine honoring `active_info_hash` (`Make Primary`), passing ephemeral CDN URLs via stdin (`--input-file=-`), safe cancel (`409` on completed), and writing `downloaded_at` to SQLite.
- Verify with `pytest -v` in `watch-hub-test` covering `test_scorer.py`, `test_scrapers.py`, and `test_downloader_cancel.py`.
