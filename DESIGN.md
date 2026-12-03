# Watch Design System (`DESIGN.md`)

Watch (`https://watch.yxhyai.com`) uses the **Infuse Obsidian** direction (`seed:105e50cd5c1257c8`). The interface recedes to pure `#000000` OLED black so cinema artwork carries the visual color, anchored by a single floating dark-glass navigation capsule and one unified Warm Ember accent.

---

## 1. Color Tokens & Surfaces (`frontend/src/styles/tokens.css`)

| Token | Value | Role |
| :--- | :--- | :--- |
| `--color-canvas` | `#000000` | OLED pure-black primary canvas |
| `--color-surface` | `#0b0b0d` | Detail sheets, cards, mobile bottom dock |
| `--color-surface-elevated` | `#121215` | Search bars, episode lists, stream cards, inputs |
| `--color-ink` | `#f5f5f7` | Primary foreground typography |
| `--color-ink-secondary` | `#8e8e98` | Secondary metadata, descriptions, inactive tabs |
| `--color-ink-tertiary` | `#5f5f68` | Counts, timestamps, keyboard hint keys |
| `--color-accent` | `#ff7a1a` | Single cohesive accent: active underline/switches, primary CTAs, download indicator |
| `--color-danger` | `#ff453a` | Cancel download, delete confirmation, error state |
| `--glass-bg` / `--glass-bg-strong` | `rgba(14,14,17,0.84)` / `rgba(11,11,13,0.92)` | Translucent floating navigation capsule (`backdrop-filter: blur(20-24px)`) |

---

## 2. Structural Restraint & Typography

- **Font stack**: `-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", system-ui, sans-serif` with `font-optical-sizing: auto` and `.tabular-nums` (`font-variant-numeric: tabular-nums`) on years, counts, torrent scores, GB metrics, speeds, and timestamps.
- **No brand/status clutter**: No header logo/play badge, no `"Idle"` telemetry label, no harsh progressive top blur masking posters, no `"FAST"`/`"STRM"` badges over artwork, and no `@letterboxd` user pills inside detail sheets.
- **Honest clamping & truncation**: Release names, episode titles, and toast rows use crisp single-line `truncate`; overviews measure `scrollHeight > clientHeight + 2` via `ResizeObserver` so `"Read more"` appears only when genuinely overflowed.
- **Mobile inputs**: Minimum `16px` font size on `<input>` and `<select>` at mobile viewports prevents iOS Safari zoom.

---

## 3. Navigation & Layout

1. **Desktop (`>=768px`)**: Centered floating dark capsule (`Library`, `Activity`, `Settings`) with sliding pill indicator (`SPRING_DEFAULT`), flowing cleanly above an unmasked Library header (`Search`, `Sort`, and `#ff7a1a`-underlined scope tabs `All · Movies · Shows · Watchlist · Downloaded`).
2. **Mobile (`<768px`)**: Fixed dark translucent bottom dock bar with `env(safe-area-inset-bottom)` clearance (`min-h-[46px]` targets) and `100dvh` layout height.
3. **Detail Sheet (`MediaDetailSheet.tsx`)**:
   - **Desktop**: Right-anchored slide-over theatrical sheet (`w-[560px]`) with full backdrop gradient vignette fading smoothly into `#0b0b0d`.
   - **Mobile**: Spring drag-to-dismiss bottom sheet separating the handle (`useDragControls()`) from the `overscroll-behavior: contain` scrollable body.
