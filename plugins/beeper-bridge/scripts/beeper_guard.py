#!/usr/bin/env python3
"""Catastrophic Circuit Breaker for Beeper Desktop (macOS / Windows / Linux).

Operating Philosophy:
- ALLOW (zero prompts): All autonomous reads, searches, contact lookups, attachment downloads,
  drafts, reactions, reminders, archiving, chat creation, edits, and outbound text message sends.
- HARD DENY:
  1. Direct SQLite mutations (INSERT/UPDATE/DELETE/DROP/ALTER/VACUUM) on BeeperTexts/*.db
     (prevents WAL & Olm/Megolm E2EE ratchet corruption).
  2. Raw shell dumps of BeeperTexts/account.db cryptographic ratchet tables.
- FORCE_ASK (uncached human confirmation):
  1. Permanent destructive message deletion (`beeper_delete_message`, `delete_message`,
     `beeper messages delete`, `DELETE /v1/chats/.../messages/...`) or `bbctl delete`
     (prevents accidental permanent history loss & prompt-injection cover-ups).
  2. Direct modification of `beeper_guard.py`, its rules or a `hooks.json`.
  3. `beeper_send_message` / `beeper_stage_draft` with a local `filePath` attachment (a file can
     carry secrets off the machine; the MCP server also limits attachments to the outbox folder).

The rules live in guard_rules.py (scope "beeper"), vendored from shared/guard_rules.py.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import guard_rules
    from guard_rules import FILE_EDIT_TOOLS, extract_tool_call  # noqa: F401  (re-exported for importers)

    _LOAD_ERROR = ""
except Exception as _exc:  # fail closed: a guard that cannot load its rules refuses every call
    guard_rules = None  # type: ignore[assignment]
    _LOAD_ERROR = "%s: %s" % (type(_exc).__name__, _exc)

SCOPES = ("beeper", "self")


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
