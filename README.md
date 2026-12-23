# Atelier Style & Architecture Standard

A GitHub-template-ready design system and application philosophy reference unifying **Stuart's two primary app archetypes**:

- **Web App Archetype (`homelab-designer`)** — Full-width dark-slate workspace, top stepped-pipeline nav with SVG progress rings, side-by-side desktop panels, and zero-build HTML/Tailwind/Alpine.js ergonomics.
- **TUI App Archetype (`Atelier-Harness`)** — `ratatui` alt-screen workspace with a 36-column left rail, main pane, 5-row contextual hotkey box, transient status line, and Material Cyan (`#00BCD4`) truecolor chrome.
- **Shared Core Philosophy** — **Waterfall Hand-Over Deterministic Stepped** execution: explicit ordered stages, persisted JSON/artifact handoffs between steps, human-in-the-loop review gates, and *"the grid says what is happening; the log says why."*

## Repository Structure

```text
atelier-style-guide/
├── README.md          # Overview & template usage
├── PHILOSOPHY.md      # Waterfall hand-over deterministic stepped workflow & layout rules
├── WEB-SPEC.md        # homelab-designer web layout, CSS, nav rings, and component rules
├── TUI-SPEC.md        # Atelier-Harness ratatui layout, truecolor palette, and table rules
├── AGENTS.md          # Drop-in agent rules for projects using this standard
└── tokens/
    └── tokens.json    # W3C DTCG-formatted design tokens (Web + TUI)
```

## Using This as a GitHub Template Repository

1. Push this repo to GitHub and enable **Settings → General → Template repository**.
2. Click **Use this template** when starting or refactoring an app (such as `multitudes`).
3. Keep `tokens/tokens.json` as the single source of truth for colors/spacing/radii (compatible with **Style Dictionary** to emit CSS variables, Tailwind theme extensions, or Rust `brand.rs` / Python constants).
4. Copy or extend `AGENTS.md` in the target repo so coding agents enforce full-width side-by-side layouts and deterministic stepped handoffs automatically.
