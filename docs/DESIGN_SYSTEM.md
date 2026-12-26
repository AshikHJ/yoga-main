# KI.AI Design System & Visual Guidelines

## 1. Brand Identity & Theme Tokens

KI.AI preserves its original obsidian-rose dark theme and warm ivory light theme without rebranding.

| Token | Obsidian Dark (`:root`) | Warm Ivory Light (`:root[data-theme="light"]`) | Purpose |
| :--- | :--- | :--- | :--- |
| `--bg` | `#191719` | `#F8F4EC` | Page canvas background |
| `--bg-deep` | `#100F11` | `#EFE9DC` | Recessed track & HUD background |
| `--surface` | `#242225` | `#FFFDF8` | Primary surface / card container |
| `--surface-2` | `#2B292E` | `#F4EDE0` | Secondary surface / controls |
| `--surface-3` | `#353237` | `#EAE0CF` | Inputs & interactive hover fills |
| `--text` | `#F5F1F3` | `#2D241F` | Primary readable body & headings |
| `--muted` | `#B7AEB8` | `#5C4F47` | Secondary copy & labels |
| `--pink` | `#E85A9D` | `#B85241` | Primary brand accent & CTA |
| `--teal` | `#5CE8D3` | `#2E6F5E` | Secondary confirmation / tracking accent |
| `--sage` | `#A6B8A0` | `#5E755B` | Calm wellness indicator |
| `--border` | `#39353A` | `rgba(74, 52, 37, 0.16)` | Structural container hairlines |

> Practice Mode HUD intentionally preserves `#39FF14` high-contrast skeletal landmark strokes and status pills against the live camera canvas.

## 2. Typography & Scale

- **Display headings (`--font-display`):** `Bricolage Grotesque`, fallback `Plus Jakarta Sans`, `system-ui`, `sans-serif`
- **Editorial italic accent (`--font-serif`):** `Instrument Serif`, fallback `Playfair Display`, `Georgia`, `serif`
- **Body & UI controls (`--font-sans`):** `Space Grotesk`, fallback `Plus Jakarta Sans`, `system-ui`, `sans-serif`
- **Hero scaling:** `clamp(36px, 5.1vw, 72px)` (`clamp(30px, 8.8vw, 44px)` below `480px`) so the primary `START YOUR PRACTICE` CTA sits comfortably above the fold on `1440x900` and `375x812`.

## 3. Spacing, Grid & Responsive Breakpoints

- **Container width:** `max-width: 1320px` header; zero horizontal overflow (`overflow-x: clip` + `min-width: 0` across all CSS Grid tracks and containers).
- **Verified zero-overflow breakpoints:** `320px`, `375px`, `768px`, `1024px`, `1440px`.
- **Navigation adaptation:** Desktop pill navigation collapses cleanly to the compact hamburger menu below `1120px` to prevent tablet wrapping (`1024px`, `768px`).
- **Information Architecture:**
  - `Overview` (Hero + Today's Practice + Recent Activity + Curated Studio Showcase)
  - `Practice` (Guided AI session studio & live skeletal HUD)
  - `Explore` (24-pose catalog with Difficulty chips, Category dropdown, and instant search)
  - `Progress` (Lazy-loaded Chart.js performance trends & honest empty state)
  - `Teachers` / `Messages` / `Settings` (grouped into `Profile & Mobility`, `Security & Devices`, and `Practice Preferences`)

## 4. Zero-Emoji Iconography (`static/js/icons.js`)

All decorative emojis were removed across customer views (`templates/index.html`, `static/js/production_app.js`) and the admin console (`templates/admin.html`, `static/js/admin_production.js`).
- Crisp Lucide-style outline SVG icons (`1.75px` stroke width, rounded caps/joins) via `window.kiIcon(name, size)`.
- Original `KI` rounded mark and inline Kiki SVG assistant avatar preserved.

## 5. Motion & Reduced-Motion Support

- View transitions and panel reveals use `cubic-bezier(0.22, 1, 0.36, 1)` over `350ms–450ms`.
- `@media (prefers-reduced-motion: reduce)` honored across transitions and ambient effects.
