#!/usr/bin/env python3
"""Sovereign Safety Firewall for PreToolUse (portable: macOS, Windows, Linux).

Denies catastrophic machine-wiping commands, forces explicit confirmation on raw credential dumps
and on edits to the guards themselves, and answers {"decision": "allow"} for everything else so
Antigravity's default policy applies. The rules live in guard_rules.py, vendored from
shared/guard_rules.py; this hook enforces the rules of every OS.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_rules  # noqa: E402
from guard_rules import extract_tool_call  # noqa: E402,F401  (re-exported for importers)

SCOPES = ("any", "posix", "macos", "windows", "self")


def evaluate_command(cmd: str) -> dict:
    decision, reason = guard_rules.evaluate_command(cmd, SCOPES)
    return {"decision": decision, "reason": reason} if reason else {"decision": decision}


def evaluate_tool_call(name: str, args: dict):
    return guard_rules.evaluate_tool_call(name, args, SCOPES)


def main() -> None:
    guard_rules.run_hook(SCOPES)


if __name__ == "__main__":
    main()
