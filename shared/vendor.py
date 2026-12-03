#!/usr/bin/env python3
"""Copy the shared modules in shared/ into the plugins that use them, or check the copies.

Plugins install as standalone folders (install.py copies plugins/<name>/ on its own, and
peer_sync_plugin ships one plugin at a time), so a plugin cannot import from shared/ at runtime.
Each shared module is therefore vendored: a byte-identical copy is checked in under the plugin.
The copy in shared/ is the only one to edit.

    python3 shared/vendor.py           # refresh every vendored copy from shared/
    python3 shared/vendor.py --check   # exit 1 if any copy is missing or differs (CI, tests)
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Tuple

SHARED_DIR = Path(__file__).resolve().parent
REPO_ROOT = SHARED_DIR.parent

# shared module -> plugin-relative destinations
VENDORED: Dict[str, Tuple[str, ...]] = {
    "guard_rules.py": (
        "agency-engine/scripts/guard_rules.py",
        "beeper-bridge/scripts/guard_rules.py",
        "macos-control/scripts/guard_rules.py",
        "windows-control/scripts/guard_rules.py",
    ),
    "op_item.mjs": (
        "beeper-bridge/scripts/op_item.mjs",
        "fastmail-bridge/scripts/op_item.mjs",
    ),
    "private_files.py": (
        "agency-engine/scripts/private_files.py",
        "cortex-memory/scripts/private_files.py",
        "grokbot-bridge/scripts/private_files.py",
        "life-os/scripts/private_files.py",
        "peer-mesh/scripts/private_files.py",
        "privacy-counsel/scripts/private_files.py",
    ),
}


def vendored_pairs() -> List[Tuple[Path, Path]]:
    return [
        (SHARED_DIR / module, REPO_ROOT / "plugins" / dest)
        for module, dests in sorted(VENDORED.items())
        for dest in dests
    ]


def drifted() -> List[Path]:
    """Vendored copies that are missing or differ from their shared/ source."""
    return [dst for src, dst in vendored_pairs() if not dst.is_file() or dst.read_bytes() != src.read_bytes()]


def main(argv: List[str]) -> int:
    if "--check" in argv:
        bad = drifted()
        for dst in bad:
            print(f"out of date: {dst.relative_to(REPO_ROOT).as_posix()}", file=sys.stderr)
        if bad:
            print("run: python3 shared/vendor.py", file=sys.stderr)
            return 1
        print(f"vendored copies OK ({len(vendored_pairs())} files)")
        return 0
    for src, dst in vendored_pairs():
        data = src.read_bytes()
        if not dst.is_file() or dst.read_bytes() != data:
            dst.write_bytes(data)
            print(f"updated {dst.relative_to(REPO_ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
