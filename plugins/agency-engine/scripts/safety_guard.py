#!/usr/bin/env python3
"""Sovereign Safety Firewall for PreToolUse (portable: macOS, Windows, Linux).

Denies catastrophic machine-wiping commands, forces explicit confirmation on raw credential dumps
and on edits to the guards themselves, and answers {"decision": "allow"} for everything else so
Antigravity's default policy applies. The rules live in guard_rules.py, vendored from
shared/guard_rules.py; this hook enforces the rules of every OS.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import guard_rules
    from guard_rules import extract_tool_call  # noqa: F401  (re-exported for importers)

    _LOAD_ERROR = ""
except Exception as _exc:  # fail closed: a guard that cannot load its rules refuses every call
    guard_rules = None  # type: ignore[assignment]
    _LOAD_ERROR = "%s: %s" % (type(_exc).__name__, _exc)

SCOPES = ("any", "posix", "macos", "windows", "self", "mcp")


def evaluate_command(cmd: str) -> dict:
    decision, reason = guard_rules.evaluate_command(cmd, SCOPES)
    return {"decision": decision, "reason": reason} if reason else {"decision": decision}


def evaluate_tool_call(name: str, args: dict):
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
