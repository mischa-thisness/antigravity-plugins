#!/usr/bin/env python3
"""Catastrophic Circuit Breaker for Beeper Desktop (macOS / Windows / Linux).

Operating Philosophy:
- ALLOW (zero prompts): All autonomous reads, searches, contact lookups, attachment downloads,
  drafts, reactions, reminders, archiving, chat creation, edits, and outbound message sends.
- HARD DENY:
  1. Direct SQLite mutations (INSERT/UPDATE/DELETE/DROP/ALTER/VACUUM) on BeeperTexts/*.db
     (prevents WAL & Olm/Megolm E2EE ratchet corruption).
  2. Raw shell dumps of BeeperTexts/account.db cryptographic ratchet tables.
- FORCE_ASK (uncached human confirmation):
  1. Permanent destructive message deletion (`beeper_delete_message`, `delete_message`,
     `beeper messages delete`, `DELETE /v1/chats/.../messages/...`) or `bbctl delete`
     (prevents accidental permanent history loss & prompt-injection cover-ups).
  2. Direct modification of `beeper_guard.py`, its rules or a `hooks.json`.

The rules live in guard_rules.py (scope "beeper"), vendored from shared/guard_rules.py.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_rules  # noqa: E402
from guard_rules import FILE_EDIT_TOOLS, extract_tool_call  # noqa: E402,F401  (re-exported for importers)

SCOPES = ("beeper",)


def evaluate_tool_call(name: str, args: dict):
    return guard_rules.evaluate_tool_call(name, args, SCOPES)


def main() -> None:
    guard_rules.run_hook(SCOPES)


if __name__ == "__main__":
    main()
