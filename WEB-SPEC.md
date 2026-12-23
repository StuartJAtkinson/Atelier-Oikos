# Web UI Specification (`homelab-designer` Archetype)

Synthesized from `homelab-designer`, `socialMediaArchiver`, and `traintenance`.

## 1. Stack & Structure

- **Shell:** Single-page-per-stage HTML files served by FastAPI (`frontend/*.html`), styled with **Tailwind CSS** + shared `base.css` (or `tokens/web.css`), **Alpine.js** (`x-data="page()"`) for reactive state, and a single `nav.js` mounting `#app-nav` and `#app-nav-actions`.
- **Viewport:** `class="flex flex-col h-screen overflow-hidden"` on `<body>`. Panels inside scroll independently (`flex-1 overflow-auto`).

## 2. Color Palette

| Role | Value | Usage |
| :--- | :--- | :--- |
| Well | `#0d0f18` | Code blocks, Provision host sidebar, Clean details drawer |
| Page Canvas | `#0f1117` | Main `body` background and deepest table cells |
| Inset Panel / Band | `#13151f` | Toolbars, sidebars, sticky headers, inspector panels |
| Drawer Surface | `#161926` | Expandable import/config drawers |
| Nav / Modal / Card | `#1a1d27` | `#app-nav` bar, dropdowns, modals, cards |
| Row Divider | `#1e2030` | Row dividers inside tables and lists |
| Border / Scrollbar | `#2d3148` | Primary 1px structural borders and `6px` scrollbar thumbs |
| Hover Border | `#3d4160` | Hover border on Select cards and chips |
| Body Text | `#e2e8f0` | Default body text (`#f8fafc` for headings/strong) |
| Muted Text (2 steps only) | `#94a3b8` / `#64748b` | Labels/values (`slate-400`) and counts/hints (`slate-500`). Nothing darker is legible on `#0f1117`. |
| Primary Action | `#4f46e5` / `#6366f1` | Filled indigo primary button (`bg-indigo-600 hover:bg-indigo-500 text-white`), focus ring, drag-over highlight |
| Sortable Header | `#818cf8` / `#a5b4fc` | Active sorted header / hover header |
| Destructive / Cancel | Red / Amber outline | `border-red-900/50 text-red-400` (Clear) · `border-amber-900/50 text-amber-400` (Cancel) |

## 3. Typography & Controls

- **Scale:** `text-sm` (nav tabs & centred title), `text-xs` (buttons & labels), then dense micro-scale: `text-[11px]`, `text-[10px]` (stats, `saving…`, section headers `text-[10px] font-bold uppercase tracking-wider text-slate-500`), `text-[9px]` (badges/chips), `text-[8px]` (dense host-card bars).
- **Nav Order:** Tabs left (`px-2 py-1 rounded`), centred `font-semibold` title, right-aligned cluster (`gap-1.5`): **status → primary action → Export → Clear**.
- **Export Menu:** `w-48 rounded-lg shadow-xl` dropdown with green `▦` (CSV) and amber `{ }` (JSON).
- **Auto-Save & Spinners:** Interactive config/select pages auto-save (`400 ms` debounce) with a `saving…` hint instead of a Save button; long-running buttons swap label (`Running…`, `Merging…`) with `animate-spin h-3 w-3`.
- **Modal Backdrop:** `bg-black/60 backdrop-blur-sm`.
- **Chips & Clamping:** `.chip` (`border-radius: 99px`, `11px`) for tags and source pills; `.clamp` (`-webkit-line-clamp`) instead of single-line truncation where row height allows.

## 4. Top Navigation & Progress Rings (`nav.js`)

- Left side renders ordered stage tabs with `12x12` SVG rings (`viewBox="0 0 16 16"`, `-rotate-90`): `pct >= 100` solid `#22c55e`, `stale` amber `#f59e0b`, in-progress dashed `currentColor`.
- Sub-views (e.g. `Grid | Wiring Graph`) live as segmented toggles in `#app-nav-actions` rather than adding extra top-level tabs.

## 5. Layout Rules

- Always use full available screen width (`w-full` / `flex-1`).
- Place primary workspace and secondary inspector/preview side-by-side (`flex-col lg:flex-row`), collapsing only when the viewport is too narrow.
