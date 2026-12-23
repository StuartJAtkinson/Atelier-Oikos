# Application Philosophy: Waterfall Hand-Over Deterministic Stepped

Both `homelab-designer` (web) and `Atelier-Harness` (TUI) share the same operational model: complex workflows are broken into **explicit, ordered, resumable steps** where each stage hands off a concrete, persisted artifact to the next.

## 1. Core Principles

- **Deterministic Stepped Stages:** Never hide a multi-step workflow behind one opaque "do everything" button. Name each stage in order (e.g. `Run → Crawl → Group → Clean → Score → Select → Provision → Config → Deploy → Matrix` in `homelab-designer`, or `PHASE_ORDER` in `Atelier-Harness`).
- **Persisted Artifact Handoff:** Every stage reads the previous stage's persisted output (`data/*.json`, `~/.project-agent/*.json`) and writes its own state file. Server restarts, crashes, or partial runs resume cleanly without losing upstream decisions.
- **Human-in-the-Loop Gates:** Automated stages (scraping, deduping, probing) alternate with explicit review/decision stages (`Group`, `Select`, `Provision`, `Launch Configurator`).
- **Explicit Choices Over Magic Defaults:** Force named selections where ambiguity causes drift (for example, `Atelier-Harness` always names the model rather than `(unchanged)`).
- **Grid Says What; Log Says Why:** Show compact status across stages/items in a matrix, rail, or table, and pair it with a live log or inspector pane explaining transitions, errors, and instructions.
- **Idempotent & Re-runnable:** Clearing or re-running a downstream stage preserves upstream mappings, selections, and host definitions.

## 2. Layout Philosophy (Web & TUI)

- **Use the Full Viewport:** Apps fill `100vh` / full terminal height with internal scroll regions (`overflow-hidden` outer shell, scrollable panes inside).
- **Side-by-Side on Desktop, Never a Narrow Centered Stack:** Arrange primary views alongside their inspector, log, or action pane (e.g. main table/graph on the left, inspector/controls on the right; or 36-col rail on the left, main pane + hotkey box on the right). Collapse to fewer columns only when the viewport is too narrow.
- **One Top-Level Navigation Bar:** Keep primary navigation in a single bar with live completion indicators (SVG progress rings on web; lit tabs + chord hints on TUI). Only pages with nowhere else to live get a top-level tab; sub-views (like `Matrix | Wiring Graph`) live as segmented toggles inside their parent page.
