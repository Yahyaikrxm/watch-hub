# Watch Hub (`watch-hub`) Progress Tracker

Quota log:
- Started Phase 1 at **65% remaining** → **59% remaining** after Phase 1 (~6% used).
- Started Phase 2 at **59% remaining** → **52% remaining** after Phase 2 (~7% used).
- Started Phase 3 + Phase 4 at **52% remaining**.

## Phases
- [x] **Phase 1**: Foundation, SQLite WAL schema, config/logging, and isolated Fast-Play proxy (`:8899`)
- [x] **Phase 2**: TMDB client, parallel scrapers, balanced 4K HDR/DV scorer, TorBox client, STRM manager, and state-machine downloader
- [x] **Phase 3**: Letterboxd two-way sync, background fetcher, Jellyfin client, automation/Janitor, hardened A→Z date sync, and Core FastAPI routes
- [x] **Phase 4**: Impeccable visual direction lock, frontend scaffold, 3-tab navigation, and Library view
- [ ] **Phase 5**: Media Detail Sheet, Stream Picker, Activity view, Settings view, Toasts, Playwright & Impeccable verification, and `DESIGN.md`
- [ ] **Phase 6**: Production Dockerfile & compose, legacy migration (`migrate_legacy.py`), live cutover on `:3000`/`:8899`, 44 GB cleanup, and GitHub push

## Phase 1 Summary (Commit `4dc4fa9`)
- Built config (`AppSettings`, `SettingsRepository`), SQLite WAL schema/migrations, rotating secret-scrubbed `StructuredLogStore`, and isolated `watch-fastplay` (`:8899`) proxy.
- Verified: **12 passed in 5.26s**.

## Phase 2 Summary (Commit `b523f44`)
- Built `tmdb.py`, `scrapers.py`, `scorer.py`, `torbox.py`, `strm_manager.py`, and `downloader.py`.
- Verified: **22 passed in 6.50s**.

## Phase 3 Summary (Commit `a49397b`)
- Built `letterboxd.py`, `fetcher.py`, `jellyfin.py`, `automation.py`, `date_sync.py`, and `core/routes/{library,streams,downloads,activity,settings}.py` + `core/app.py`.
- Verified: **29 passed in 9.20s**.

## Phase 4 Summary (Completed)
- **Visual Direction & Contracts**:
  - Locked **Apple TV / Infuse Dark Glass** (`seed:a07ddc3a5735b53f`, `canon`) in `PRODUCT.md`, `.impeccable/config.json`, and `.impeccable/surfaces/frontend-src-app-tsx.md`.
- **Files built**:
  - `frontend/{package.json,package-lock.json,tsconfig.json,vite.config.ts,index.html}` + `public/{manifest.webmanifest,favicon.svg}`
  - `frontend/src/styles/tokens.css` (Tailwind v4 + `mobile-native` + `apple-design` + `animate` tokens & media queries)
  - `frontend/src/lib/{motion,types,api,queryClient}.ts`
  - `frontend/src/components/{Navigation,MediaCard,MediaGrid}.tsx`
  - `frontend/src/views/LibraryView.tsx`
  - `frontend/src/{App,main}.tsx`
- **Verified checks**:
  - `npm install && npm run typecheck && npm run build` (`node:22-slim`, `node_modules` isolated on `/mnt/external_hdd/watch-hub-build/node_modules`) -> exit `0` (`dist/assets/index-DYSONCfW.js 414.34 kB | gzip: 129.32 kB`, built in `3.92s`)
  - Backend `pytest -v` re-verified across Phases 1–3 (`29 passed`).
- **Live server status**: Legacy containers and `/mnt/external_hdd` media directories untouched.

## Next Phase Kickoff (Phase 5)
- Build full interactive views & sheets under `frontend/src/`:
  1. `components/Toast.tsx` — non-blocking feedback toasts (`success`, `error`, `info`) with undo/cancel affordances.
  2. `components/StreamPicker.tsx` — ranked streams displaying Score, Cached badge, Seeders, Resolution, HDR/DV, Codec, Audio, Size, and Indexer, with `Make Primary` and `Download This` actions + optional `Show rejected` toggle.
  3. `components/MediaDetailSheet.tsx` — phone interruptible drag-to-dismiss spring sheet (`SPRING_DEFAULT` / `SPRING_SHEET_FLICK`, `overscroll-behavior: contain`, `safe-area-inset-bottom`) + desktop centered modal (`Escape`, focus trap/restoration), full Season `0..N` episode picker, orthogonal Watchlist / Download / Cancel / Delete Local Video / `Play in Infuse` controls, and embedded `StreamPicker`.
  4. `views/ActivityView.tsx` — Active downloads with progress/ETA/cancel, Live Fast-Play streams & cache LRU usage bar, strictly upcoming TV airing queue (plus collapsible recent), and recent activity feed.
  5. `views/SettingsView.tsx` — Live-editable grouped settings cards for Letterboxd, Stream Quality, Fast-Play, Automation/Janitor, Jellyfin Date Sync (never showing secret values), manual sync triggers, and race-free structured `Logs` viewer.
- Run `/home/yxhyai/.gemini/config/skills/impeccable/scripts/impeccable detect --json frontend/src`, Playwright E2E/visual verification at `390×844` & `1280×800` against live mock/FastAPI server, and author `DESIGN.md` from the built system.
