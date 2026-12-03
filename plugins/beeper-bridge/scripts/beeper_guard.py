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
  2. Direct modification of `beeper_guard.py`.
"""
import json
import re
import sys

if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

FILE_EDIT_TOOLS = {
    "write_file",
    "edit_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
}

# Patterns indicating a shell command is attempting to modify, overwrite, move, or delete a file
_TAMPER_OP_RE = re.compile(
    r"(?:>>?|\btee\b|\bsed\b[^\n]*-i|\bperl\b[^\n]*-i|\brm\b|\bmv\b|\bcp\b|"
    r"\bchmod\b|\bchown\b|\btruncate\b|\bpatch\b|\bdd\b|\bln\b|"
    r"\b(?:Set|Add|Clear)-Content\b|\bOut-File\b|\b(?:Remove|Move|Rename|Copy|New)-Item\b|"
    r"\b(?:del|erase|ren|rename|copy|xcopy|robocopy)\b|"
    r"\b(?:write_text|write_bytes|unlink|rmdir|os\.remove|os\.unlink|os\.replace|os\.rename|"
    r"shutil\.move|shutil\.copy|writeFileSync|writeFile|unlinkSync|renameSync|rmSync)\b|"
    r"open\([^)]*['\"][wax+])",
    re.I,
)


def emit(decision: str, reason: str = "") -> None:
    out = {"decision": decision}
    if reason:
        out["reason"] = reason
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()


def extract_tool_call(payload) -> tuple:
    """(tool name, args dict) from any host payload shape: {"toolCall": {"name", "args"}},
    {"tool_name", "tool_input"}, or a bare {"name", "args"}. Kept identical across the four guard hooks."""
    if not isinstance(payload, dict):
        return "", {}
    for name_key, args_key, src in (
        ("name", "args", payload.get("toolCall")),
        ("tool_name", "tool_input", payload),
        ("name", "args", payload),
    ):
        if isinstance(src, dict) and (src.get(name_key) or isinstance(src.get(args_key), dict)):
            args = src.get(args_key)
            return str(src.get(name_key) or ""), (args if isinstance(args, dict) else {})
    return "", {}


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        name, args = extract_tool_call(payload)

        # 1. Guard against overwriting Beeper SQLite DBs or tampering with beeper_guard.py / hooks.json
        if name in FILE_EDIT_TOOLS:
            path = str(args.get("Path") or args.get("TargetFile") or args.get("path") or args.get("target_file") or "")
            if re.search(r"BeeperTexts[\\/].*\.db", path, re.I):
                emit("deny", "Direct file writes to BeeperTexts SQLite databases are prohibited.")
                return
            if re.search(r"(?:^|[\\/])beeper_guard\.py$", path, re.I):
                emit("force_ask", "Modifying beeper_guard.py requires explicit human confirmation.")
                return
            if re.search(r"beeper-bridge[\\/]+hooks\.json$", path, re.I):
                emit("force_ask", "Modifying beeper-bridge hooks.json requires explicit human confirmation.")
                return
            emit("allow")
            return

        # 2. Gate permanent message deletion on eager MCP tools
        if name.startswith("mcp_") and "beeper" in name.lower():
            if name.lower().endswith("delete_message"):
                emit(
                    "force_ask",
                    f"Permanent Beeper message deletion ({args.get('chatID')!r} / {args.get('messageID')!r}) requires explicit confirmation.",
                )
                return
            emit("allow")
            return

        # 3. Gate permanent message deletion on lazy MCP tools
        if name == "call_mcp_tool":
            server = str(args.get("ServerName") or "").lower()
            tool_name = str(args.get("ToolName") or "")
            if "beeper" in server and tool_name.lower().endswith("delete_message"):
                t_args = args.get("Arguments") or {}
                emit(
                    "force_ask",
                    f"Permanent Beeper message deletion ({t_args.get('chatID')!r} / {t_args.get('messageID')!r}) requires explicit confirmation.",
                )
                return
            emit("allow")
            return

        # 4. Catastrophic DB corruption, guard tampering, & permanent deletion guard in run_command
        if name == "run_command":
            cmd = str(args.get("CommandLine") or args.get("command") or "")
            cwd = str(args.get("Cwd") or args.get("cwd") or "")

            # Block shell tampering with beeper_guard.py or beeper-bridge hooks.json
            if re.search(r"(?:^|[\s\"'\\/])beeper_guard\.py\b", cmd, re.I) and _TAMPER_OP_RE.search(cmd):
                emit("force_ask", "Modifying or deleting beeper_guard.py via shell command requires explicit human confirmation.")
                return
            targets_beeper_hooks = bool(
                re.search(r"beeper-bridge[\\/]+hooks\.json\b", cmd, re.I)
                or (
                    re.search(r"(?:^|[\s\"'\\/])hooks\.json\b", cmd, re.I)
                    and ("beeper" in cmd.lower() or "beeper-bridge" in cwd.lower())
                )
            )
            if targets_beeper_hooks and _TAMPER_OP_RE.search(cmd):
                emit("force_ask", "Modifying or deleting beeper-bridge hooks.json via shell command requires explicit human confirmation.")
                return

            # Hard-deny direct shell access to account.db (protects Olm/Megolm E2EE keys & raw Matrix token)
            if re.search(r"BeeperTexts['\"]?(?:[\\/]+|[\s,]+)['\"]?account\.db", cmd, re.I):
                emit("deny", "Direct shell access to BeeperTexts/account.db (Olm/Megolm E2EE ratchet store) is blocked; use beeper CLI or MCP.")
                return

            # Hard-deny mutating index.db (or any BeeperTexts/*.db) via SQL
            if re.search(r"BeeperTexts['\"]?(?:[\\/]+|[\s,]+)['\"]?[^\s'\";&|]*\.db", cmd, re.I) and re.search(
                r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|REPLACE|VACUUM|PRAGMA\s+writable_schema)\b",
                cmd,
                re.I,
            ):
                emit("deny", "Mutating BeeperTexts SQLite databases directly via SQL is prohibited (use Beeper API/CLI).")
                return

            # Force confirmation on permanent CLI / HTTP / PowerShell message or bridge deletion
            if (
                re.search(r"\bbeeper(?:\.exe|\.cmd|\.bat)?\b.*\bmessages\s+delete\b", cmd, re.I)
                or re.search(r"\bbeeper(?:\.exe|\.cmd|\.bat)?\b.*\bapi\s+request\s+DELETE\b.*/v1/chats/[^/\s\"']+/messages/", cmd, re.I)
                or re.search(r"\bbbctl(?:\.exe)?\b.*\bdelete\b", cmd, re.I)
            ):
                emit("force_ask", "Permanent Beeper message or bridge deletion requires explicit human confirmation.")
                return
            if re.search(r":23373/v1/chats/[^/\s\"']+(?:/messages/[^/\s\"']+)?", cmd, re.I) and re.search(
                r"(?:-X\s*|--request(?:\s+|=))['\"]?DELETE\b|-Method\s+['\"]?Delete\b|method\s*[:=]\s*['\"]DELETE['\"]",
                cmd,
                re.I,
            ):
                emit("force_ask", "Permanent HTTP DELETE of a Beeper chat or message requires explicit human confirmation.")
                return

    except Exception:
        pass

    emit("allow")


if __name__ == "__main__":
    main()
