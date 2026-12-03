---
version: 2
slug: "frontend-src-app-tsx"
primary_target: "frontend/src/App.tsx"
related_targets:
  - "frontend/src/styles/tokens.css"
  - "frontend/src/components/Navigation.tsx"
  - "frontend/src/views/LibraryView.tsx"
  - "frontend/src/components/MediaCard.tsx"
  - "frontend/src/components/MediaDetailSheet.tsx"
  - "frontend/src/components/StreamPicker.tsx"
  - "frontend/src/views/ActivityView.tsx"
  - "frontend/src/views/SettingsView.tsx"
---

# Surface Brief: Watch Web App (`frontend/src/App.tsx`)

- **Mode:** Operate
- **Audience & Scene:** Yahya browsing on iPhone Safari / installed Home Screen PWA on the couch alongside Apple TV / Infuse, plus desktop browser media management.
- **Primary Job:** Browse and search local library + TMDB cleanly with zero visual clutter, inspect titles in an Infuse-style dark slide-over sheet, pick 4K HDR/DV streams (`Make Primary`), download locally, and monitor Activity or Settings.

## Direction contract

THESIS: An OLED obsidian cinema browser inspired by Infuse where film posters carry the color, a single floating top capsule (or iOS bottom capsule) handles navigation without logos or status noise, and one Warm Ember accent guides primary actions cleanly.

OWN-WORLD: Infuse Obsidian — `#000000` OLED ground, `#0B0B0D` modal/sheet surface, `#121215` row surface, subtle hairline borders (`rgba(255, 255, 255, 0.08)`), `#F5F5F7` primary / `#8E8E98` secondary / `#5F5F68` muted ink, Apple SF system sans (`font-optical-sizing: auto`, `tabular-nums`), and single **Warm Ember `#FF7A1A`** accent (`#FF453A` reserved strictly for destructive confirm/errors).

STORY: The user lands straight in their dark cinema library without harsh progressive top blur, brand logos, or noisy `FAST`/`Idle` tags; scans borderless posters; searches or switches scopes via hairline underline tabs; opens any title in a theatrical slide-over sheet (desktop) or drag-to-dismiss spring sheet (mobile); and manages streams or settings in total calm.

FIRST VIEWPORT: Clean non-blurred header with centered floating capsule (`Library · Activity · Settings`), rounded obsidian search bar, underline scope tabs (`All · Movies · Shows · Watchlist · Downloaded`), and a crisp borderless 2:3 poster grid.

FORM: Pick — Infuse Obsidian (`seed:105e50cd5c1257c8`).

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and verified Playwright high-DPI screenshots.
