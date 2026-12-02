# Watch Hub (`watch-hub`) Progress Tracker

Quota log:
- Started Phase 1 at **65% remaining** → **59% remaining** after Phase 1 (~6% used).
- Started Phase 2 at **59% remaining** → **52% remaining** after Phase 2 (~7% used).
- Started Phase 3 + Phase 4 at **52% remaining** → **40% remaining** after Phases 3 + 4 (~12% used).
- Completed **Phase 5 + Phase 6** cleanly within quota.

## Phases
- [x] **Phase 1**: Foundation, SQLite WAL schema, config/logging, and isolated Fast-Play proxy (`:8899`)
- [x] **Phase 2**: TMDB client, parallel scrapers, balanced 4K HDR/DV scorer, TorBox client, STRM manager, and state-machine downloader
- [x] **Phase 3**: Letterboxd two-way sync, background fetcher, Jellyfin client, automation/Janitor, hardened A→Z date sync, and Core FastAPI routes
- [x] **Phase 4**: Impeccable visual direction lock, frontend scaffold, 3-tab navigation, and Library view
- [x] **Phase 5**: Media Detail Sheet, Stream Picker, Activity view, Settings view, Toasts, Playwright & Impeccable verification, and `DESIGN.md`
- [x] **Phase 6**: Production Dockerfile & compose, legacy migration (`migrate_legacy.py`), live cutover on `:3000`/`:8899`, legacy cleanup, and walkthrough

## Verification Highlights
- **Backend suite**: **30 passed in 12.28s** across all 11 test modules (Phases 1–3 + migration idempotency).
- **Frontend**: `tsc --noEmit` (0 errors), `vite build` clean (`491.83 kB` / `145.49 kB` gzip), `impeccable detect --json frontend/src` (`[]` zero findings), Playwright E2E passed across `1280×800`, `390×844`, and `375×667`.
- **Live Cutover**:
  - Disabled `media-date-sync.service` and stopped all 4 legacy Compose stacks while keeping `jellyfin`, `nextcloud-server`, `adguardhome`, `stealth-vpn`, `caddy`, and `cloudflared` online.
  - Migrated legacy state idempotently (`161` media items, `157` enriched with TMDB posters/metadata, `29` manual overrides preserved, `8` local videos protected, `206` `.strm` files pointed to `192.168.2.30:8899`, `130` content-addressed Fast-Play caches ready, zero WebDAV URLs in SQLite/disk).
  - Verified live `:3000` + `:8899` containers healthy (`~142 MiB` combined RAM), `GET /api/library` in `133.5 ms`, and real Fast-Play `HEAD`/`206 Partial Content` range responses.
