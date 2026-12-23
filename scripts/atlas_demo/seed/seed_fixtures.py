#!/usr/bin/env python3
"""Regenerate the synthetic Atlas demo fixtures (scripts/atlas_demo/fixtures/*.json).

    python3 scripts/atlas_demo/seed/seed_fixtures.py [app ...]

Each app is filled through its real MCP server inside a temporary HOME, so no real data can enter a fixture.
"""
from __future__ import annotations

import importlib
import json
import re
import socket
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
OUT = HERE.parent / "fixtures"
APPS = ["cortex", "council", "research", "command", "life", "homelab", "bitflux", "bridge"]


def layout(value: object, depth: int = 0) -> str:
    """Compact JSON with one entry per line for the first levels: small to download, still readable in a diff."""
    if depth == 4 or not value or not isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, dict):
        rows, ends = [f"{json.dumps(k, ensure_ascii=False)}:{layout(v, depth + 1)}" for k, v in value.items()], "{}"
    else:
        rows, ends = [layout(v, depth + 1) for v in value], "[]"
    return ends[0] + "\n" + ",\n".join(rows) + "\n" + ends[1] + ("" if depth else "\n")


def main(argv: list) -> int:
    for app in argv or APPS:
        with tempfile.TemporaryDirectory(prefix="atlas-demo-") as tmp:
            home = Path(tmp).resolve() / "home"
            data = importlib.import_module(app).build(home)
            text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            text = text.replace(str(home), "~").replace(str(HERE.parents[2]), "~/antigravity-plugins")
        # Replace this machine's name with an invented one.
        text = re.sub(rf"(?<![\w-]){re.escape(socket.gethostname().split('.')[0])}(?![\w-])", "studio-mac", text)
        # Command shows the real skill texts, which name their author. The demo's person is Alex.
        for name, stand_in in (("mischa-thisness", "alex-demo"), ("MISCHA", "ALEX"), ("Mischa", "Alex"), ("mischa", "alex")):
            text = text.replace(name, stand_in)
        now = datetime.now(timezone.utc)
        # The page clock starts here, at midday, so relative dates never go stale and few visitors cross midnight.
        epoch = now.replace(hour=17, minute=0, second=0, microsecond=0)
        body = {"epoch": int(epoch.timestamp() * 1000), "data": json.loads(text)}
        path = OUT / f"{app}.json"
        path.write_text(layout(body), encoding="utf-8", newline="\n")
        print(f"{app}: {path.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
