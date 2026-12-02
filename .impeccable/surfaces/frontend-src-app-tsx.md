---
version: 1
slug: "frontend-src-app-tsx"
primary_target: "frontend/src/App.tsx"
related_targets: []
---

# Surface Brief: Watch Web App (`frontend/src/App.tsx`)

- **Mode:** Operate
- **Audience & Scene:** Yahya + household/friends browsing from an iPhone Safari / Home Screen PWA on the couch in a dim living room alongside Apple TV / Infuse, plus desktop browser management.
- **Primary Job:** Browse and search local library + TMDB, filter orthogonally by Watchlist vs Downloaded vs Fast-Cached, inspect titles, pick 4K HDR/DV streams (`Make Primary`), download locally, monitor live Fast-Play streams & airing TV, and tune settings/logs.

## Direction contract

THESIS: A quiet, Apple TV / Infuse-native media library and control cockpit where poster art carries the visual weight and translucent dark chrome organizes search, orthogonal storage/watchlist state, and stream control without SaaS dashboard clutter or fake neon telemetry.

OWN-WORLD: Apple TV / Infuse Dark Glass — `#0B0C0E` obsidian canvas, `#14161B` elevated surfaces, `rgba(26, 28, 34, 0.74)` `backdrop-filter: blur(24px) saturate(180%)` navigation/header chrome with `1px solid rgba(255, 255, 255, 0.10)` edge highlights, `#F5F5F7` primary / `#9E9EA8` secondary ink, Apple system sans (`font-optical-sizing: auto`, `tabular-nums`), and Apple system semantic colors (`#0A84FF` primary/active, `#30D158` `DL`, `#5AC8FA` `FAST`, `#FF9F0A` active/airing, `#FF453A` destructive).

STORY: The user lands straight in their Library, immediately reads whether each film or series is in their Watchlist and how it plays (`DL` local, `FAST` cached, `STRM` proxy), filters or hits `/` to search TMDB instantaneously, taps any poster into a physical drag-to-dismiss detail sheet (or desktop centered modal), picks streams or downloads in one tap, and checks live Activity or Settings without ever seeing credentials or losing orientation.

FIRST VIEWPORT: Sticky translucent Spotlight header (`/` search + clean working filter pills + sort) over a responsive 2–6 column 2:3 poster grid with crisp hairline frames and compact storage/watchlist badges, anchored by a mobile safe-area translucent bottom tab bar (`Library`, `Activity`, `Settings`) or desktop top bar with spring-gliding active tab pill.

FORM: Canon — Apple TV / Infuse Dark Glass (`seed:a07ddc3a5735b53f`).

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
