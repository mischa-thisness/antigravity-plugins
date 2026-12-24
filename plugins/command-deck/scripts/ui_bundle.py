#!/usr/bin/env python3
"""
Pure-stdlib mtime_ns-cached single-HTML assembler for Command Deck's SEP-1865 MCP App.

SEP-1865 sandboxed iframes block external file:// <script src> and <link> loads via CSP,
so this module assembles modular `scripts/ui/{styles.css,shell.html,js/*.js}` source files
in memory (<1.5 ms cold / ~0.02 ms cached) into one self-contained HTML string.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

UI_DIR = Path(__file__).resolve().parent / "ui"
_CACHE: Dict[str, Any] = {"sig": None, "html": ""}


def list_js_files(ui_dir: Path | None = None) -> List[Path]:
    root = ui_dir or UI_DIR
    js_dir = root / "js"
    if not js_dir.is_dir():
        return []
    return sorted(js_dir.glob("*.js"), key=lambda p: p.name)


def get_atlas_html(ui_dir: Path | None = None) -> str:
    root = ui_dir or UI_DIR
    css_file = root / "styles.css"
    shell_file = root / "shell.html"
    js_files = list_js_files(root)
    tracked = [css_file, shell_file, *js_files]

    sig = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in tracked if p.is_file())
    if ui_dir is None and _CACHE["sig"] == sig and _CACHE["html"]:
        return _CACHE["html"]

    shell = shell_file.read_text(encoding="utf-8")
    css = css_file.read_text(encoding="utf-8")
    js_chunks = []
    for jf in js_files:
        body = jf.read_text(encoding="utf-8")
        js_chunks.append(f"// --- {jf.name} ---\n{body}")
    js = "\n;\n".join(js_chunks)

    # Literal replacement (never str.format) so JS/CSS braces & template literals stay untouched.
    html = shell.replace("/*__COMMAND_DECK_CSS__*/", css, 1).replace("/*__COMMAND_DECK_JS__*/", js, 1)

    if ui_dir is None:
        _CACHE["sig"] = sig
        _CACHE["html"] = html
    return html


if __name__ == "__main__":
    assembled = get_atlas_html()
    print(f"Assembled Command Deck UI: {len(assembled):,} bytes from {len(list_js_files())} JS modules.")
