# TUI Specification (`Atelier-Harness` Archetype)

## 1. Framework & Chrome

- **Engine:** Rust `ratatui` in alt-screen mode with truecolor RGB (`brand.rs` wrapped in `tui/mod.rs`).
- **Accent Chrome:** `#00BCD4` (Material Cyan 500) for titles, active borders, highlights, and chord hints — truecolor so terminal themes never drift it.
- **Selection & Feedback:** Drag-select `#264F78`; copy flash `#2E8A4A` (250 ms).

## 2. Geometry & Panes

1. **Top Row:** Left border title `Projects (N)` on the rail; right-aligned clickable tabs with `Alt+` chords (narrow windows drop `Alt+`, then the letter).
2. **Left Rail (`SIDEBAR_W = 36` columns):** Row 0 to above the status line.
   - First inner row: pinned controller row (grey band `Indexed(236)` across full inner width).
   - Scrolling project/group list below with inline glyph progress bars (`█` filled in item color, `░` empty) running from the name to the rail edge.
   - Bottom border: status/backup badge with chord.
3. **Right Main Pane + Hotkey Box:**
   - Main pane displays the active table, auto-phase grid (`PHASE_ORDER` columns line-for-line with the rail + live log underneath), or launch configurator.
   - Bottom of main pane: bordered **Key Box** (`HOTKEY_ROWS = 5`), showing only keys for the currently focused pane (`Hotkeys · Alt+H` top-left, active context top-right, `Alt+W regen · Ctrl+Q quit` bottom-right).
4. **Bottom Status Line (1 row):** Transient event messages (auto-cleared after 8 s) and update notices. Nothing standing.

## 3. Status & Table Rules

- **Status Glyphs (ANSI named):** `✓` / `●` green (ok/done/live), spinner / `◆` yellow (in progress / needs attention), `✖` red (failed/benched), `○` gray (idle < 15m), `◌` dark gray (idle longer / muted).
- **Context / Meter Thresholds:** Yellow from `75%`, red from `90%`.
- **Responsive Tables:** Freeze fixed-width primary name columns so resizing never squashes labels; drop extra metadata columns cleanly on narrow/portrait (`80x24`) terminals instead of clipping.
- **Keyboard First:** `up`/`down` + `space` everywhere as the baseline navigation loop.
