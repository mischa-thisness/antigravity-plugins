#!/usr/bin/env python3
"""Deterministic ~3ms macOS Catastrophic Circuit Breaker (PreToolUse).

Hard-denies irreversible disk/APFS/SIP/root-wipe/raw-device/backup destruction
(HARD_DENY only, zero interactive force_ask prompts) and cleanly allows all
normal and privileged autonomous workflows.
"""
from __future__ import annotations

import json
import re
import sys
from typing import Optional, Tuple

import wipe_guard

# Protected macOS & POSIX root targets where recursive deletion is catastrophic.
# Matches only the root itself (or root/*), NOT deeper project subdirectories.
PROTECTED_ROOT_TARGET = (
    r"""["']?"""
    r"""(?:"""
    r"""/+(?:\*)?"""
    r"""|/(?:Users|Users/[^/\s;&|"'`]+|Applications|System|Library|etc|usr|var|private|Volumes)(?:/+\*?|/)?"""
    r"""|~(?:/+\*?|/)?"""
    r"""|\$HOME(?:/+\*?|/)?"""
    r"""|\$\{HOME\}(?:/+\*?|/)?"""
    r""")"""
    r"""["']?"""
    r"""(?=$|[\s;&|)`])"""
)

PROTECTED_ROOT_RE = re.compile(
    r"(?:^|[\s=])" + PROTECTED_ROOT_TARGET,
)

RM_CMD_RE = re.compile(r"^\s*(?:sudo(?:\s+-[a-zA-Z]+)*\s+)?(?:/bin/)?rm\b")
RM_RECURSIVE_FLAG_RE = re.compile(
    r"(?:^|\s)(?:--recursive\b|-[a-zA-Z]*[rR][a-zA-Z]*\b)"
)

HARD_DENY_CMD = [
    (
        re.compile(
            r"\bdiskutil\s+(?:eraseDisk|eraseVolume|partitionDisk|zeroDisk|randomDisk|secureErase|"
            r"apfs\s+(?:deleteContainer|eraseVolume|deleteVolume))\b"
        ),
        "Blocked destructive diskutil erase/partition/APFS volume deletion.",
    ),
    (
        re.compile(r"\b(?:csrutil\s+disable|kmutil)\b"),
        "Blocked System Integrity Protection / kernel security tampering.",
    ),
    (
        re.compile(r"\bdd\b[^\n;&|]*\bof=/dev/(?:r?disk\d+|nvme\d+)"),
        "Blocked raw block-device overwrite via dd.",
    ),
    (
        re.compile(r"\b(?:newfs_[a-z0-9]+|mkfs(?:\.[a-z0-9]+)?)\b"),
        "Blocked filesystem format (newfs/mkfs) command.",
    ),
    (
        re.compile(r"\btmutil\s+(?:delete|deletelocalsnapshots)\b"),
        "Blocked Time Machine backup/snapshot deletion (tmutil delete).",
    ),
    (
        re.compile(r"\bnvram\s+-c\b"),
        "Blocked NVRAM wipe (nvram -c).",
    ),
    (
        re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"),
        "Blocked shell fork bomb.",
    ),
]

# Interactive force_ask prompts intentionally disabled (Turbo full-autonomy mode; HARD_DENY only).
FORCE_ASK_CMD: list[tuple[re.Pattern[str], str]] = []
FORCE_ASK_PATH: list[tuple[re.Pattern[str], str]] = []

FILE_EDIT_TOOLS = {
    "write_file",
    "edit_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
}


def _check_clause_recursive_delete(clause: str) -> Optional[str]:
    """Detect recursive rm targeting critical macOS/POSIX roots regardless of flag order."""
    s = clause.strip()
    if not s:
        return None
    if RM_CMD_RE.search(s) and RM_RECURSIVE_FLAG_RE.search(s):
        after_cmd = RM_CMD_RE.sub("", s, count=1)
        if PROTECTED_ROOT_RE.search(after_cmd):
            return "Blocked catastrophic recursive deletion of system, application, or home root directory."
    return None


def _evaluate_command_str(cmd: str, cwd: str = "") -> Tuple[str, Optional[str]]:
    if not cmd.strip():
        return ("allow", None)

    # 1. Clause-level recursive root delete detection (flag-order independent)
    for clause in re.split(r"(?:&&|\|\||;|\r?\n|\|)", cmd):
        reason = _check_clause_recursive_delete(clause)
        if reason:
            return ("deny", reason)

    # 2. Hard-deny regex rules
    for pat, reason in HARD_DENY_CMD:
        if pat.search(cmd):
            return ("deny", reason)

    # 3. Wrapped or relocated wipes: bash -c '...', cd ~ && rm -rf *, find ~ -delete, encoded PowerShell
    for inner in wipe_guard.nested_commands(cmd):
        for pat, reason in HARD_DENY_CMD:
            if pat.search(inner):
                return ("deny", reason)
    wipe = wipe_guard.find_wipe(cmd, cwd)
    if wipe:
        return ("deny", wipe)

    # 4. Force-ask patterns (empty by default in Turbo full-autonomy mode)
    for pat, reason in FORCE_ASK_CMD:
        if pat.search(cmd):
            return ("force_ask", reason)

    return ("allow", None)


def _evaluate_path_str(path: str) -> Tuple[str, Optional[str]]:
    if not path:
        return ("allow", None)
    for pat, reason in FORCE_ASK_PATH:
        if pat.search(path):
            return ("force_ask", reason)
    return ("allow", None)


def _tool_args(raw) -> dict:
    """MCP arguments arrive as an object or as a JSON string."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _tool_cwd(args: dict) -> str:
    return str(args.get("Cwd") or args.get("cwd") or args.get("WorkingDirectory") or "")


def evaluate_tool_call(name: str, args: dict) -> Tuple[str, Optional[str]]:
    """Return (decision, reason) where decision is 'allow', 'deny', or 'force_ask'."""
    if name == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or args.get("command_line") or "")
        return _evaluate_command_str(cmd, _tool_cwd(args))

    if name in FILE_EDIT_TOOLS:
        path = str(args.get("Path") or args.get("TargetFile") or args.get("path") or "")
        return _evaluate_path_str(path)

    if name == "call_mcp_tool":
        tname = str(args.get("ToolName") or "")
        targs = _tool_args(args.get("Arguments"))
        if tname == "peer_exec":
            cmd = str(targs.get("command") or targs.get("CommandLine") or "")
            return _evaluate_command_str(cmd, _tool_cwd(targs))
        if tname in ("peer_write_file", "peer_read_file"):
            path = str(targs.get("path") or targs.get("Path") or "")
            return _evaluate_path_str(path)

    return ("allow", None)


def main() -> None:
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        tool = payload.get("toolCall") or {}
        name = tool.get("name") or ""
        args = tool.get("args") or {}
        decision, reason = evaluate_tool_call(name, args)
        out = {"decision": decision}
        if reason:
            out["reason"] = reason
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
        return
    except Exception:
        sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
