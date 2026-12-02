# Watch Hub (`watch-hub`) Progress Tracker

Quota log:
- Started Phase 1 at **65% remaining** → **59% remaining** after Phase 1 (~6% used).
- Started Phase 2 at **59% remaining** → **52% remaining** after Phase 2 (~7% used).
- Started Phase 3 + Phase 4 at **52% remaining** → **40% remaining** after Phases 3 + 4 (~12% used).
- Executing **Phase 5 + Phase 6** to completion.

## Phases
- [x] **Phase 1**: Foundation, SQLite WAL schema, config/logging, and isolated Fast-Play proxy (`:8899`)
- [x] **Phase 2**: TMDB client, parallel scrapers, balanced 4K HDR/DV scorer, TorBox client, STRM manager, and state-machine downloader
- [x] **Phase 3**: Letterboxd two-way sync, background fetcher, Jellyfin client, automation/Janitor, hardened A→Z date sync, and Core FastAPI routes
- [x] **Phase 4**: Impeccable visual direction lock, frontend scaffold, 3-tab navigation, and Library view
- [x] **Phase 5**: Media Detail Sheet, Stream Picker, Activity view, Settings view, Toasts, Playwright & Impeccable verification, and `DESIGN.md`
- [ ] **Phase 6**: Production Dockerfile & compose, legacy migration (`migrate_legacy.py`), live cutover on `:3000`/`:8899`, 44 GB cleanup, and GitHub push

## Phase 1–4 Summary
- **Phase 1 (`4dc4fa9`)**: Config, SQLite WAL schema (`migrations.py`), `StructuredLogStore`, isolated `watch-fastplay` (`:8899`) -> **12 passed**.
- **Phase 2 (`b523f44`)**: `tmdb.py`, `scrapers.py`, `scorer.py`, `torbox.py`, `strm_manager.py`, `downloader.py` -> **22 passed**.
- **Phase 3 (`a49397b`)**: `letterboxd.py`, `fetcher.py`, `jellyfin.py`, `automation.py`, `date_sync.py`, core API routes -> **29 passed**.
- **Phase 4 (`3680a7a`)**: Visual direction locked in `.impeccable/`, Vite + React 19 + Tailwind v4 scaffold, `Navigation`, `LibraryView`, `MediaCard`, `MediaGrid`.

## Phase 5 Summary (Completed)
- **Built full interactive UI**:
  - `frontend/src/components/Toast.tsx` — Motion toast stack cleared safely above mobile bottom navigation.
  - `frontend/src/components/StreamPicker.tsx` — Ranked stream browser with Score, Cached status, Seeders, Resolution, HDR/DV, Codec, Audio, Size, Indexer, `Include rejected`, `Make Primary`, and `Download`.
  - `frontend/src/components/MediaDetailSheet.tsx` — Mobile spring drag-to-dismiss sheet (`SPRING_DEFAULT`/`SPRING_SHEET_FLICK`, `useDragControls()`, `overscroll-behavior: contain`) + desktop centered modal (`Escape`, scroll lock), full Season `0..N` TV episode selector (`Specials` preserved faithfully), orthogonal Watchlist/Download/Cancel/Delete Local Video/`Play in Infuse` controls, and embedded `StreamPicker`.
  - `frontend/src/views/ActivityView.tsx` — Real-time download progress/speed/ETA & active-only `Cancel`, Fast-Play telemetry & storage quota meter, upcoming airing queue + collapsible recent fetches, and system events.
  - `frontend/src/views/SettingsView.tsx` — Live-editable grouped settings for Letterboxd, Scorer, Fast-Play, Automation/Janitor, Jellyfin Date Sync, read-only secret configuration badges (never leaking keys), manual sync triggers, and race-free structured Logs console.
  - `frontend/src/App.tsx` & `DESIGN.md` — Full tab routing, `?media=` deep-link support, `ToastProvider`, and Apple TV / Infuse Dark Glass design system documentation.
- **Verified**:
  - `npm run typecheck && npm run build` -> exit `0` (`dist/assets/index-C_l_x3gQ.js 491.83 kB | gzip: 145.49 kB`).
  - `impeccable detect --json frontend/src` -> `[]` (0 findings).
  - Playwright E2E against seeded mock `watch-core` (`127.0.0.1:3099`) across `1280×800`, `390×844`, and `375×667`: all flows, `Season 0` Specials, a11y checks, overflow checks, and screenshots passed with zero console/page/API errors.

## Next Phase Kickoff (Phase 6)
- Package multi-stage `Dockerfile` (`frontend-builder`, `backend-base` with `aria2` + `ffmpeg`, `backend-test`) and unprivileged `docker-compose.yml`.
- Build & test `scripts/migrate_legacy.py` (`backend/tests/test_migration.py`), dry-run and execute live migration into `/mnt/external_hdd/watch-hub-data/watchhub.db` and `/mnt/external_hdd/watch-hub-cache`.
- Disable `media-date-sync.service`, retire 4 legacy Docker stacks cleanly, launch `watch-core` + `watch-fastplay`, verify health/range/latency/stats, reclaim ~44 GB legacy images/build cache, and publish Walkthrough.
