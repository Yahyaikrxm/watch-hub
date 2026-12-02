# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Python 3.12 (FastAPI, async httpx, SQLite WAL) for Watch Core + Watch Fast-Play; React 19, TypeScript, Vite, Tailwind CSS v4, Motion, TanStack Query frontend (served as static assets by watch-core).

## Users

Primary user (Yahya) + household/friends via tracked Letterboxd watchlists (`xeldevv`, `alinaygo`), browsing on iPhone Safari/installed Home Screen PWA on the couch in a dim living room alongside Apple TV/Infuse, plus desktop browser for deeper management.

## Product Purpose

Unified, fast, rock-solid home media control center ("Watch") managing Letterboxd two-way sync, balanced 4K HDR/DV TorBox stream discovery/selection, content-addressed Fast-Play head+tail caching for instant Infuse/Jellyfin playback, local downloads, and SQLite-tracked automation/Janitor.

## Positioning

Combines instant local-speed playback (Fast-Play head+tail proxy) with automated two-way Letterboxd curation, transparent stream quality selection, and Jellyfin/Infuse A→Z integration in a 2-container unprivileged ~120 MiB footprint.

## Operating Context

Hosted on home Ubuntu server behind Caddy + Cloudflare Tunnel (`watch.yxhyai.com`), externally protected (no in-app login), serving Jellyfin (`:8096`) and Infuse on LAN Ethernet (`192.168.2.30:8899`). Three top-level views: Library, Activity, Settings.

## Capabilities and Constraints

Strictly unprivileged (`UID 1000:1000`), no `docker.sock`, no Nextcloud shares, no host/Docker hardware monitor, no raw OS file browser. Full TV Season 0 (Specials) through Season N support. Orthogonal watchlist vs download state. Zero secrets in API payloads. Preserves Jan-2020 A→Z Jellyfin/Infuse sorting decoupled from Janitor timestamps.

## Brand Commitments

App name **Watch**, repo `Yahyaikrxm/watch-hub`. Phone-first native-feeling PWA (`mobile-native`, `apple-design`, `animate`) with full desktop layout.
- Committed visual world (canon): Apple TV / Infuse Dark Glass — pure Apple HIG dark translucent glass & system accents executed at full craft fidelity alongside Apple TV and Infuse.

## Evidence on Hand

Real live library (~139 movies, ~13 TV shows, 8 local videos, 25 manual stream overrides, Letterboxd watchlists `xeldevv` & `alinaygo`) to be migrated in Phase 6.

## Product Principles

- Focus over sprawl
- Instant tactile feedback
- Transparent stream quality
- Orthogonal non-destructive state
- Zero leaked secrets

## Accessibility & Inclusion

Full keyboard navigation (`/` search, `Esc` closes modals/sheets), focus trapping/restoration, semantic buttons with complete `aria-label`s, 16px+ inputs without disabling pinch zoom, `prefers-reduced-motion` / `prefers-reduced-transparency` / `prefers-contrast`.
