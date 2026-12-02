# Watch Design System (`DESIGN.md`)

Watch (`https://watch.yxhyai.com`) uses the **Apple TV / Infuse Dark Glass** direction (`seed:a07ddc3a5735b53f`). Every surface pairs low-luminance slate layers with subtle hairline borders, frosted translucent navigation chrome, physical spring sheets on touch devices, and dense scannable media badges.

---

## 1. Color Tokens & Surfaces (`frontend/src/styles/tokens.css`)

| Token | Value | Role |
| :--- | :--- | :--- |
| `--color-canvas` | `#0b0c0e` | Primary deep-slate viewport canvas |
| `--color-surface` | `#14161b` | Cards, detail sheets, settings groups |
| `--color-surface-elevated` | `#1b1e25` | Nested action panels, stream cards, storage meters |
| `--color-ink` | `#f5f5f7` | Primary foreground typography |
| `--color-ink-secondary` | `#9e9ea8` | Secondary metadata, descriptions, inactive tabs |
| `--color-ink-tertiary` | `#757580` | Subtle timestamps, counts, keyboard hint keys |
| `--color-accent` | `#0a84ff` | Active filters, download/action CTAs, switches, focus rings |
| `--color-ready-dl` | `#30d158` | Local downloaded video status (`DL`) & configured key status |
| `--color-ready-fast` | `#5ac8fa` | Fast-Play head+tail cached state (`FAST`) & info logs |
| `--color-amber` | `#ff9f0a` | HDR/Dolby Vision highlight tags, warnings, airing indicator |
| `--color-danger` | `#ff453a` | Cancel download, delete local video, error logs |
| `--glass-bg` / `--glass-bg-strong` | `rgba(24,26,32,0.74)` / `rgba(20,22,27,0.88)` | Frosted navigation & sticky spotlight headers (`backdrop-filter: blur(24-28px) saturate(180-190%)`) |

Accessibility contrast & reduced-transparency overrides (`@media (prefers-reduced-transparency: reduce)` and `@media (prefers-contrast: more)`) automatically solidify glass chrome backgrounds and strengthen border opacity.

---

## 2. Typography & Numerical Alignment

- **Font stack**: `-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", system-ui, sans-serif` with `font-optical-sizing: auto` and `text-rendering: optimizeLegibility`.
- **Scale**:
  - Page heading (`h1`): `22px` mobile / `24px` desktop, weight `600`, `-0.025em` tracking.
  - Detail modal title (`h2`): `20px` mobile / `24px` desktop, weight `600`, `-0.025em` tracking.
  - Section headers (`h2`): `16px`, weight `600`, `-0.015em` tracking.
  - Card title: `14px`, weight `500`, single-line truncated.
  - Card metadata & pills: `11px`–`13px`.
  - Inputs & selects: **`16px` minimum on mobile** to prevent iOS Safari focus zoom.
- **No eyebrow kickers**: Section headers begin directly with clean titles.
- **Tabular figures**: `.tabular-nums` (`font-variant-numeric: tabular-nums`) is applied to years, counts, torrent scores, GB sizes, download speeds, ETAs, airing dates, and log timestamps.

---

## 3. Navigation & Layout Architecture

The shell stays focused on **3 primary destinations**:
1. **Library** (`/`) — Unified collection + live TMDB Search (`debounced 220ms`, `/` instant keyboard focus) + sort (`title`, `added`, `year`, `rating`) + horizontally scrollable storage/media filter pills (`All`, `Movies`, `TV`, `Watchlist`, `Downloaded`, `Fast-Cached`). Poster grid uses responsive `2:3` aspect frames (`2 cols` mobile -> `6 cols` XL desktop).
2. **Activity** (`/activity`) — Real-time download progress/speed/ETA & active-only `Cancel`, Fast-Play proxy health + active streams + cache LRU quota bar, strictly upcoming TV Airing Queue (with collapsible recent history), and chronological system events.
3. **Settings** (`/settings`) — Grouped editable forms for Letterboxd Sync, Scorer Profile (`max_gb_per_hour`, `only_cached`, `prefer_original_language`), Fast-Play Head/Tail & LRU quota, Playback Automation & SQLite Janitor, Jellyfin Date Sync & read-only credential status pills (zero secrets ever transmitted or rendered), and a race-free subsystem-filtered `Live System Logs` console.

Responsive chrome:
- **Desktop (`>=768px`)**: Fixed top glass header (`h-16`) with sliding spring pill (`layoutId="desktop-nav-pill"`) and live activity counter.
- **Mobile (`<768px`)**: Fixed translucent bottom tab bar with `env(safe-area-inset-bottom)` clearance (`min-h-[46px]` touch targets).

---

## 4. Motion Choreography (`frontend/src/lib/motion.ts`)

| Constant | Spec | Usage |
| :--- | :--- | :--- |
| `SPRING_DEFAULT` | `{ type: "spring", bounce: 0, duration: 0.35 }` | Bottom sheet open/close, desktop nav pill slide, toast enter/exit |
| `SPRING_SHEET_FLICK` | `{ type: "spring", bounce: 0.2, duration: 0.35 }` | Bottom sheet release snap-back after drag cancellation |
| `TRANSITION_MODAL` | `{ duration: 0.2, ease: [0.23, 1, 0.32, 1] }` | Desktop centered modal enter/exit (`scale(0.96) + opacity`) |

- **Gesture-driven mobile sheet**: `MediaDetailSheet` separates the drag handle (`useDragControls()`) from the vertically scrollable sheet body (`overscroll-behavior: contain`) so scrolling episodes/streams never collides with flick-to-dismiss (`offset.y + velocity.y * 0.2 > 140 || velocity.y > 600`).
- **Reduced motion**: Wrapped in `<MotionConfig reducedMotion="user">` alongside `@media (prefers-reduced-motion: reduce)` CSS transitions.

---

## 5. Mobile-Native Craft Rules

- `100dvh` viewport height (never `100vh`) and `overflow-x: clip` on root shell.
- `-webkit-tap-highlight-color: transparent`, `-webkit-text-size-adjust: 100%`, and `overscroll-behavior: none` on `html, body`.
- `touch-action: manipulation`, `user-select: none`, and `-webkit-touch-callout: none` on buttons/tabs to avoid double-tap delay and stray long-press text selection.
- Hover transforms and background shifts strictly gated inside `@media (hover: hover) and (pointer: fine)` so touch devices never experience sticky hover states.
- Bottom safe-area clearance on the fixed mobile tab bar, detail bottom sheet, and floating toasts (`bottom-[calc(4.75rem+env(safe-area-inset-bottom,0px))]`).
- Installable PWA manifest (`public/manifest.webmanifest` + `apple-mobile-web-app-status-bar-style="black-translucent"` matching `#0b0c0e`).
