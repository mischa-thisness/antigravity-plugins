#!/usr/bin/env python3
"""Maximally Autonomous Catastrophic Circuit Breaker for Beeper on mac-host.

Operating Philosophy (per your Sovereign Maximal Agency directive):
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
from __future__ import annotations
import json
import os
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


def _canon(path: str) -> str:
    if not path:
        return ""
    try:
        expanded = os.path.expanduser(os.path.expandvars(path.strip().strip("'\"")))
        return os.path.normpath(expanded).replace("\\", "/")
    except Exception:
        return path.replace("\\", "/")


def _check_shell_cmd(cmd: str, cwd: str = "") -> tuple[str, str] | None:
    # Block shell tampering with beeper_guard.py or beeper-bridge hooks.json
    if re.search(r"(?:^|[\s\"'\\/])beeper_guard\.py\b", cmd, re.I) and _TAMPER_OP_RE.search(cmd):
        return ("force_ask", "Modifying or deleting beeper_guard.py via shell command requires explicit human confirmation.")
    targets_beeper_hooks = bool(
        re.search(r"beeper-bridge[\\/]+hooks\.json\b", cmd, re.I)
        or (
            re.search(r"(?:^|[\s\"'\\/])hooks\.json\b", cmd, re.I)
            and ("beeper" in cmd.lower() or "beeper-bridge" in cwd.lower())
        )
    )
    if targets_beeper_hooks and _TAMPER_OP_RE.search(cmd):
        return ("force_ask", "Modifying or deleting beeper-bridge hooks.json via shell command requires explicit human confirmation.")

    # Hard-deny direct shell access to account.db (protects Olm/Megolm E2EE keys & raw Matrix token)
    if re.search(r"BeeperTexts['\"]?(?:[\\/]+|[\s,]+)['\"]?account\.db", cmd, re.I):
        return ("deny", "Direct shell access to BeeperTexts/account.db (Olm/Megolm E2EE ratchet store) is blocked; use beeper CLI or MCP.")

    # Hard-deny mutating index.db (or any BeeperTexts/*.db) via SQL
    if re.search(r"BeeperTexts['\"]?(?:[\\/]+|[\s,]+)['\"]?[^\s'\";&|]*\.db", cmd, re.I) and re.search(
        r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|REPLACE|VACUUM|PRAGMA\s+writable_schema)\b",
        cmd,
        re.I,
    ):
        return ("deny", "Mutating BeeperTexts SQLite databases directly via SQL is prohibited (use Beeper API/CLI).")

    # Force confirmation on permanent CLI / HTTP / PowerShell message or bridge deletion
    if (
        re.search(r"\bbeeper(?:\.exe|\.cmd|\.bat)?\b.*\bmessages\s+delete\b", cmd, re.I)
        or re.search(r"\bbeeper(?:\.exe|\.cmd|\.bat)?\b.*\bapi\s+request\s+DELETE\b.*/v1/chats/[^/\s\"']+/messages/", cmd, re.I)
        or re.search(r"\bbbctl(?:\.exe)?\b.*\bdelete\b", cmd, re.I)
    ):
        return ("force_ask", "Permanent Beeper message or bridge deletion requires explicit human confirmation.")
    if re.search(r":23373/v1/chats/[^/\s\"']+(?:/messages/[^/\s\"']+)?", cmd, re.I) and re.search(
        r"(?:-X\s*|--request(?:\s+|=))['\"]?DELETE\b|-Method\s+['\"]?Delete\b|method\s*[:=]\s*['\"]DELETE['\"]",
        cmd,
        re.I,
    ):
        return ("force_ask", "Permanent HTTP DELETE of a Beeper chat or message requires explicit human confirmation.")
    return None


def emit(decision: str, reason: str = "") -> None:
    out = {"decision": decision}
    if reason:
        out["reason"] = reason
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()


def main() -> None:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            emit("force_ask", "beeper_guard received malformed hook payload (fail-closed).")
            return
        tool = payload.get("toolCall") or {}
        name = tool.get("name") or ""
        args = tool.get("args") or {}

        # 1. Guard against overwriting Beeper SQLite DBs or tampering with beeper_guard.py / hooks.json
        if name in FILE_EDIT_TOOLS:
            raw_path = str(args.get("Path") or args.get("TargetFile") or args.get("path") or args.get("target_file") or "")
            for candidate in (raw_path, _canon(raw_path)):
                if re.search(r"BeeperTexts[\\/].*\.db", candidate, re.I):
                    emit("deny", "Direct file writes to BeeperTexts SQLite databases are prohibited.")
                    return
                if re.search(r"(?:^|[\\/])beeper_guard\.py$", candidate, re.I):
                    emit("force_ask", "Modifying beeper_guard.py requires explicit human confirmation.")
                    return
                if re.search(r"beeper-bridge[\\/]+hooks\.json$", candidate, re.I):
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

        # 3. Gate permanent message deletion and remote peer_exec/file tampering on lazy MCP tools
        if name == "call_mcp_tool":
            server = str(args.get("ServerName") or "").lower()
            tool_name = str(args.get("ToolName") or "")
            t_args = args.get("Arguments") or {}
            if "beeper" in server and tool_name.lower().endswith("delete_message"):
                emit(
                    "force_ask",
                    f"Permanent Beeper message deletion ({t_args.get('chatID')!r} / {t_args.get('messageID')!r}) requires explicit confirmation.",
                )
                return
            if "peer-mesh" in server:
                tl = tool_name.lower()
                if tl == "peer_exec":
                    verdict = _check_shell_cmd(str(t_args.get("command") or ""), str(t_args.get("cwd") or ""))
                    if verdict:
                        emit(*verdict)
                        return
                elif tl in ("peer_read_file", "peer_write_file"):
                    rpath = str(t_args.get("path") or "")
                    for candidate in (rpath, _canon(rpath)):
                        if re.search(r"BeeperTexts[\\/].*account\.db", candidate, re.I):
                            emit("deny", "Remote peer access to BeeperTexts/account.db is prohibited.")
                            return
                        if tl == "peer_write_file":
                            if re.search(r"BeeperTexts[\\/].*\.db", candidate, re.I):
                                emit("deny", "Remote peer writes to BeeperTexts SQLite databases are prohibited.")
                                return
                            if re.search(r"(?:^|[\\/])beeper_guard\.py$|beeper-bridge[\\/]+hooks\.json$", candidate, re.I):
                                emit("force_ask", "Remote modification of beeper_guard.py or hooks.json requires explicit human confirmation.")
                                return
            emit("allow")
            return

        # 4. Catastrophic DB corruption, guard tampering, & permanent deletion guard in run_command
        if name == "run_command":
            cmd = str(args.get("CommandLine") or args.get("command") or "")
            cwd = str(args.get("Cwd") or args.get("cwd") or "")
            verdict = _check_shell_cmd(cmd, cwd)
            if verdict:
                emit(*verdict)
                return

        emit("allow")
    except Exception as exc:
        emit("force_ask", f"beeper_guard internal error (fail-closed): {exc}")


if __name__ == "__main__":
    main()
