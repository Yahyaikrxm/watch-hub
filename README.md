# Watch Hub (`watch-hub`)

Unified media dashboard, stream selector, `aria2c` downloader, two-way Letterboxd sync, and isolated Fast-Play streaming proxy for Jellyfin & Infuse.

---

## Architecture

Two unprivileged (`UID 1000:1000`) FastAPI containers share one SQLite WAL database (`/data/watchhub.db`):

1. **`watch-core`** (`:3000`) — Core API, React 19 SPA (`frontend/dist`), Letterboxd two-way sync + digital release gate, TMDB client (Season `0..N`), multi-scraper release parser + balanced 4K HDR/DV scorer, TorBox client, `aria2c` downloader, playback automation, SQLite-timestamp Janitor, UID-1000 A→Z Jan-2020 Jellyfin date normalizer, and rotating secret-scrubbed logs.
2. **`watch-fastplay`** (`:8899`) — Isolated HTTP `Range` proxy (`RFC 7233` including suffix `bytes=-N`, strict `416`) serving:
   - Complete local downloads from `/media/movies` & `/media/shows` (`LOCAL_DISK`)
   - Content-addressed head+tail caches from `/cache/{info_hash}/` (`HEAD_CACHE`)
   - Live upstream TorBox CDN byte spans (`HYBRID` / `TORBOX_CDN`) with LRU quota eviction and automatic CDN URL refresh.

---

## Configuration (`.env`)

Copy `.env.example` (or generate `.env` via `scripts/migrate_legacy.py`) and restrict permissions (`chmod 600 .env`):

```env
TMDB_API_KEY=...
TORBOX_API_KEY=...
JELLYFIN_API_KEY=...
JELLYFIN_URL=http://127.0.0.1:8096
FAST_PLAY_PUBLIC_HOST=192.168.2.30:8899
FAST_PLAY_INTERNAL_URL=http://127.0.0.1:8899
```

Secrets never appear in `.strm` URLs, SQLite runtime settings, API payloads, structured logs, or CLI arguments (`aria2c` receives CDN URLs exclusively via `stdin`).

---

## Running & Testing

### Production Stack
```bash
docker compose build watch-core
docker compose up -d
```

### Backend Tests (30 tests)
```bash
docker build --target backend-test -t watch-hub-test .
docker run --rm --user 1000:1000 -e HOME=/tmp -v "$(pwd):/app" \
  watch-hub-test pytest -v -o cache_dir=/tmp/pytest_cache
```

### Frontend Typecheck & Build
```bash
docker run --rm --user 1000:1000 -e HOME=/tmp \
  -v "$(pwd)/frontend:/app" \
  -v /mnt/external_hdd/watch-hub-build/node_modules:/app/node_modules \
  -w /app node:22-slim sh -c "npm run typecheck && npm run build"
```

### Legacy Migration (Idempotent)
```bash
# Preview changes safely
python scripts/migrate_legacy.py --dry-run

# Execute migration + TMDB poster enrichment
python scripts/migrate_legacy.py --execute --enrich-tmdb
```

---

## Docs
- [PRODUCT.md](PRODUCT.md) — Architecture, invariants, and scope decisions
- [DESIGN.md](DESIGN.md) — Apple TV / Infuse Dark Glass design system tokens and mobile-native rules
- [PROGRESS.md](PROGRESS.md) — Phase implementation & verification log
