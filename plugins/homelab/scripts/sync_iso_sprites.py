#!/usr/bin/env python3
"""Encode transparent isometric hardware sprites in assets/sprites/*.png as compact
alpha WebP data URIs and inject them into scripts/dashboard_ui.html between
/* @ISO_SPRITES_START */ and /* @ISO_SPRITES_END */.
"""
from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path
from PIL import Image

PLUGIN_DIR = Path(__file__).resolve().parent.parent
SPRITES_DIR = PLUGIN_DIR / "assets" / "sprites"
UI_HTML = PLUGIN_DIR / "scripts" / "dashboard_ui.html"
MARKER_RE = re.compile(r"/\* @ISO_SPRITES_START \*/.*?/\* @ISO_SPRITES_END \*/", re.S)


def build_sprite_map(size: int = 300, quality: int = 90) -> dict[str, str]:
    sprites: dict[str, str] = {}
    for p in sorted(SPRITES_DIR.glob("*.png")):
        im = Image.open(p).convert("RGBA")
        if im.size != (size, size):
            im = im.resize((size, size), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="WEBP", quality=quality, method=6)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        sprites[p.stem] = f"data:image/webp;base64,{b64}"
    return sprites


def main() -> int:
    if not SPRITES_DIR.is_dir():
        raise SystemExit(f"Sprites directory not found: {SPRITES_DIR}")
    sprites = build_sprite_map()
    if not sprites:
        raise SystemExit(f"No PNG sprites found in {SPRITES_DIR}")
    html = UI_HTML.read_text(encoding="utf-8")
    if not MARKER_RE.search(html):
        raise SystemExit("Missing /* @ISO_SPRITES_START */.../* @ISO_SPRITES_END */ markers in dashboard_ui.html")
    payload = "/* @ISO_SPRITES_START */" + json.dumps(sprites, separators=(",", ":")) + "/* @ISO_SPRITES_END */"
    updated = MARKER_RE.sub(lambda _: payload, html, count=1)
    UI_HTML.write_text(updated, encoding="utf-8")
    total_kb = sum(len(v) for v in sprites.values()) / 1024.0
    print(f"Injected {len(sprites)} isometric sprites ({total_kb:.1f} KB WebP base64) into {UI_HTML}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
