#!/usr/bin/env python3
"""Windows 11 Catastrophic Circuit Breaker (PreToolUse).

Denies irreversible disk/volume/bootloader/BitLocker/registry/root-wipe commands and unconfirmed
shutdown/restart commands, forces explicit human approval before writing into the Windows
directory, disabling Defender or the firewall, modifying Antigravity safety hooks, or dumping raw
credentials, and allows normal development commands. The rules live in guard_rules.py, vendored
from shared/guard_rules.py; this hook enforces the cross-platform, POSIX (Git Bash / WSL) and
Windows rules.
"""
from __future__ import annotations

import os
import sys
from typing import Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_rules  # noqa: E402
from guard_rules import FILE_EDIT_TOOLS, extract_tool_call  # noqa: E402,F401  (re-exported for importers)

SCOPES = ("any", "posix", "windows", "self")


def evaluate_tool_call(name: str, args: dict) -> Tuple[str, Optional[str]]:
    """Return (decision, reason) where decision is 'allow', 'deny', or 'force_ask'."""
    return guard_rules.evaluate_tool_call(name, args, SCOPES)


def main() -> None:
    guard_rules.run_hook(SCOPES)


if __name__ == "__main__":
    main()
