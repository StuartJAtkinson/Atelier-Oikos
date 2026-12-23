# Project Instructions (Atelier Style Standard)

## Architecture
Follow the **Waterfall Hand-Over Deterministic Stepped** pattern: explicit ordered stages, persisted state/artifact handoffs between stages, human review gates between automated phases, and paired status-grid + reason-log views.

## Web Layout
Use the full available screen width (`h-screen overflow-hidden` shell). On desktop, arrange related sections side by side instead of centering a narrow vertical stack. Collapse to fewer columns only when the viewport is too narrow. Use the dark slate palette (`#0f1117` canvas, `#13151f` panels, `#1a1d27` nav/modals, `#2d3148` borders, `#4f46e5` primary accent) from `tokens/tokens.json`.

## TUI Layout
Follow `TUI-SPEC.md`: `36`-col left rail + main pane + `5`-row contextual hotkey box + transient status line, truecolor `#00BCD4` accent chrome, frozen primary name columns, and `up`/`down` + `space` navigation.
