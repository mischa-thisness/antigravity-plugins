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

import json
import os
import sys
from typing import Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import guard_rules
    from guard_rules import FILE_EDIT_TOOLS, extract_tool_call  # noqa: F401  (re-exported for importers)

    _LOAD_ERROR = ""
except Exception as _exc:  # fail closed: a guard that cannot load its rules refuses every call
    guard_rules = None  # type: ignore[assignment]
    _LOAD_ERROR = "%s: %s" % (type(_exc).__name__, _exc)

SCOPES = ("any", "posix", "windows", "self", "mcp")


def evaluate_tool_call(name: str, args: dict) -> Tuple[str, Optional[str]]:
    """Return (decision, reason) where decision is 'allow', 'deny', or 'force_ask'."""
    return guard_rules.evaluate_tool_call(name, args, SCOPES)


def main() -> None:
    if guard_rules is None:
        reason = "Safety guard could not load guard_rules.py (%s), so the tool call is refused." % _LOAD_ERROR
        sys.stdout.write(json.dumps({"decision": "deny", "reason": reason}) + "\n")
        sys.stdout.flush()
        return
    guard_rules.run_hook(SCOPES)


if __name__ == "__main__":
    main()
