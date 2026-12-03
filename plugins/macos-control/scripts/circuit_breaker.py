#!/usr/bin/env python3
"""macOS Catastrophic Circuit Breaker (PreToolUse).

Denies irreversible disk/APFS/SIP/root-wipe/raw-device/backup destruction and unconfirmed
shutdown/restart commands, forces explicit human approval before modifying sudoers, PAM,
Gatekeeper/Firewall, Antigravity safety hooks, or dumping keychain/credentials/tokens, and allows
normal development commands. The rules live in guard_rules.py, vendored from
shared/guard_rules.py; this hook enforces the cross-platform, POSIX and macOS rules.
"""
from __future__ import annotations

import os
import sys
from typing import Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_rules  # noqa: E402
from guard_rules import FILE_EDIT_TOOLS, extract_tool_call  # noqa: E402,F401  (re-exported for importers)

SCOPES = ("any", "posix", "macos", "self")


def evaluate_tool_call(name: str, args: dict) -> Tuple[str, Optional[str]]:
    """Return (decision, reason) where decision is 'allow', 'deny', or 'force_ask'."""
    return guard_rules.evaluate_tool_call(name, args, SCOPES)


def main() -> None:
    guard_rules.run_hook(SCOPES)


if __name__ == "__main__":
    main()
