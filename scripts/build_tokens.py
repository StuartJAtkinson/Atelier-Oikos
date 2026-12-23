#!/usr/bin/env python3
"""Compile W3C DTCG tokens/tokens.json into tokens/web.css and tokens/tui_brand.rs."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKENS_PATH = ROOT / "tokens" / "tokens.json"


def main() -> None:
    data = json.loads(TOKENS_PATH.read_text(encoding="utf-8"))
    web = data["color"]["web"]
    tui = data["color"]["tui"]
    status = data["color"]["status"]
    layout = data["layout"]

    css = f"""/* Generated from tokens/tokens.json — do not edit by hand */
:root {{
  color-scheme: dark;
  --well: {web['bg']['well']['$value']};
  --canvas: {web['bg']['canvas']['$value']};
  --band: {web['bg']['surface']['$value']};
  --drawer: {web['bg']['drawer']['$value']};
  --panel: {web['bg']['elevated']['$value']};
  --panel-hover: {web['bg']['panelHover']['$value']};
  --border-soft: {web['border']['subtle']['$value']};
  --border: {web['border']['default']['$value']};
  --border-hover: {web['border']['hover']['$value']};
  --heading: {web['text']['strong']['$value']};
  --text: {web['text']['primary']['$value']};
  --muted: {web['text']['secondary']['$value']};
  --faint: {web['text']['muted']['$value']};
  --accent-primary: {web['accent']['primary']['$value']};
  --accent-hover: {web['accent']['hover']['$value']};
  --accent: {web['accent']['sortable']['$value']};
  --accent-fg: {web['accent']['fg']['$value']};
  --status-done: {status['success']['$value']};
  --status-done-fg: {status['successFg']['$value']};
  --status-running: {status['warning']['$value']};
  --status-running-fg: {status['warningFg']['$value']};
  --status-error: {status['error']['$value']};
  --status-error-fg: {status['errorFg']['$value']};
}}

body {{ background: var(--canvas); color: var(--text); font-family: 'Inter', system-ui, sans-serif; }}
::-webkit-scrollbar {{ width: {layout['webScrollbarPx']['$value']}px; height: {layout['webScrollbarPx']['$value']}px; }}
::-webkit-scrollbar-thumb {{ background: var(--border); border-radius: 3px; }}
[x-cloak] {{ display: none !important; }}
.text-slate-700 {{ color: var(--faint) !important; }}
.text-slate-600 {{ color: var(--muted) !important; }}
"""
    (ROOT / "tokens" / "web.css").write_text(css, encoding="utf-8")

    def hex_rgb(h: str) -> str:
        h = h.lstrip("#")
        return f"({int(h[0:2], 16)}, {int(h[2:4], 16)}, {int(h[4:6], 16)})"

    rs = f"""// Generated from tokens/tokens.json — do not edit by hand
pub const ACCENT_RGB: (u8, u8, u8) = {hex_rgb(tui['accent']['$value'])};
pub const SELECTION_RGB: (u8, u8, u8) = {hex_rgb(tui['selection']['$value'])};
pub const COPY_FLASH_RGB: (u8, u8, u8) = {hex_rgb(tui['copyFlash']['$value'])};
pub const COMPLETE_RGB: (u8, u8, u8) = {hex_rgb(tui['complete']['$value'])};
pub const SIDEBAR_W: u16 = {layout['tuiSidebarWidthCols']['$value']};
pub const HOTKEY_ROWS: u16 = {layout['tuiHotkeyRows']['$value']};
"""
    (ROOT / "tokens" / "tui_brand.rs").write_text(rs, encoding="utf-8")
    print("Generated tokens/web.css and tokens/tui_brand.rs")


if __name__ == "__main__":
    main()
