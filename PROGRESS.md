# Watch Hub (`watch-hub`) Progress Tracker

Quota log:
- Started Phase 1 at **65% remaining** → **59% remaining** after Phase 1 (~6% used).
- Started Phase 2 at **59% remaining** → **52% remaining** after Phase 2 (~7% used).
- Started Phase 3 + Phase 4 at **52% remaining** → **40% remaining** after Phases 3 + 4 (~12% used).
- Completed **Phase 5 + Phase 6**, GitHub push, legacy cleanup, and **Infuse Obsidian** UI redesign.

## Phases
- [x] **Phase 1**: Foundation, SQLite WAL schema, config/logging, and isolated Fast-Play proxy (`:8899`)
- [x] **Phase 2**: TMDB client, parallel scrapers, balanced 4K HDR/DV scorer, TorBox client, STRM manager, and state-machine downloader
- [x] **Phase 3**: Letterboxd two-way sync, background fetcher, Jellyfin client, automation/Janitor, hardened A→Z date sync, and Core FastAPI routes
- [x] **Phase 4**: Impeccable visual direction lock, frontend scaffold, 3-tab navigation, and Library view
- [x] **Phase 5**: Media Detail Sheet, Stream Picker, Activity view, Settings view, Toasts, Playwright & Impeccable verification, and `DESIGN.md`
- [x] **Phase 6**: Production Dockerfile & compose, legacy migration (`migrate_legacy.py`), live cutover on `:3000`/`:8899`, legacy cleanup, and GitHub push (`Yahyaikrxm/watch-hub`)
- [x] **UI Polish & Deduplication**: Adopted user-selected **Infuse Obsidian** direction (`#000000` OLED ground, single Warm Ember `#ff7a1a` accent, floating top capsule without logo/`Idle`/progressive blur, borderless posters without `FAST`/`STRM` pills, overflow-checked `Read more`, strict truncation), removed live DB duplicates (`CODA`, `Coda KORK`, negative synthetic IDs), and patched `migrate_legacy.py`.

## Verification Highlights
- **Backend suite**: **30 passed in 12.28s** across all 11 test modules + re-verified `test_migration.py` after dedup fix (`1 passed`).
- **Frontend**: `tsc --noEmit` (0 errors), `vite build` clean (`483.80 kB` / `144.08 kB` gzip), `impeccable detect --json frontend/src` (`[]` zero findings), Playwright E2E passed across `1280×800`, `390×844`, and `375×667`.
- **Live `:3000` + `:8899`**: `watch-core` and `watch-fastplay` both `healthy`; `156` library items with `0` duplicates (`CODA` = 1 row) and `0` missing posters.
