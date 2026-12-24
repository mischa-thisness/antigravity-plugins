#!/usr/bin/env python3
"""Deterministic ~3ms Windows 11 Catastrophic Circuit Breaker (PreToolUse).

Hard-denies irreversible disk/volume/bootloader/BitLocker/registry/root-wipe
commands (HARD_DENY only, zero interactive force_ask prompts) and cleanly allows
all normal and privileged autonomous workflows.
"""
from __future__ import annotations

import json
import re
import sys
from typing import Optional, Tuple

import wipe_guard

# Protected Windows & POSIX root targets where recursive deletion is catastrophic.
# Matches only the root itself (or root\*), NOT deeper project subdirectories.
PROTECTED_ROOT_TARGET = (
    r"""["']?"""
    r"""(?:"""
    r"""[A-Za-z]:[\\/]+(?:\*)?"""
    r"""|[A-Za-z]:[\\/]+(?:Windows|Users|Users[\\/]+[^\\/\s;&|"'`]+|Program Files|Program Files \(x86\)|ProgramData|Recovery|Boot|System Volume Information)(?:[\\/]+\*?|[\\/]+)?"""
    r"""|\$env:(?:USERPROFILE|SystemRoot|WINDIR|HOMEDRIVE|ProgramFiles|ALLUSERSPROFILE)(?:[\\/]+\*?|[\\/]+)?"""
    r"""|%(?:USERPROFILE|SystemRoot|WINDIR|HOMEDRIVE|ProgramFiles|ALLUSERSPROFILE)%(?:[\\/]+\*?|[\\/]+)?"""
    r"""|/+(?:\*)?"""
    r"""|/(?:mnt/)?[a-z](?:/+\*?|/)?"""
    r"""|~(?:/+\*?|[\\/]+\*?|[\\/]+)?"""
    r"""|\$HOME(?:/+\*?|[\\/]+\*?|[\\/]+)?"""
    r""")"""
    r"""["']?"""
    r"""(?=$|[\s;&|)`])"""
)

PROTECTED_ROOT_RE = re.compile(
    r"(?:^|[\s=])" + PROTECTED_ROOT_TARGET,
    re.IGNORECASE,
)

# Clauses that execute destructive recursive deletion commands.
PS_DELETE_CMD_RE = re.compile(
    r"^\s*(?:&\s*)?(?:Remove-Item|ri|del|erase|rd|rmdir|rm)\b",
    re.IGNORECASE,
)
PS_RECURSIVE_FLAG_RE = re.compile(
    r"(?:^|\s)(?:-(?:Recurse|r)\b|/s\b|-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\b|-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*\b)",
    re.IGNORECASE,
)
CMD_RD_RECURSIVE_RE = re.compile(
    r"^\s*(?:cmd(?:\.exe)?\s+/[ck]\s+)?(?:rd|rmdir|del|erase)\b.*(?:\s/s\b)",
    re.IGNORECASE,
)

CMD_SWITCH_RE = re.compile(r"(?<=\s)/[a-z](?::\S*)?(?=\s|$)", re.IGNORECASE)

# Direct regex hard-deny rules on the full command string.
HARD_DENY_CMD = [
    # POSIX / Git-Bash / WSL rm -rf on root/home/drive
    (
        re.compile(
            r"(?:^|[;&|\n]\s*)(?:sudo\s+)?rm\s+-[a-zA-Z]*(?:r[a-zA-Z]*f|f[a-zA-Z]*r)[a-zA-Z]*\s+"
            + PROTECTED_ROOT_TARGET,
            re.IGNORECASE,
        ),
        "Blocked catastrophic recursive deletion of system root, drive root, or home directory.",
    ),
    # Disk & Volume formatting / wiping
    (
        re.compile(r"\bFormat-Volume\b", re.IGNORECASE),
        "Blocked destructive Format-Volume command.",
    ),
    (
        re.compile(r"\bClear-Disk\b", re.IGNORECASE),
        "Blocked destructive Clear-Disk command.",
    ),
    (
        re.compile(r"\bInitialize-Disk\b", re.IGNORECASE),
        "Blocked destructive Initialize-Disk command.",
    ),
    (
        re.compile(r"\bRemove-Partition\b", re.IGNORECASE),
        "Blocked destructive Remove-Partition command.",
    ),
    (
        re.compile(r"(?:^|[;&|\n]\s*)(?:format(?:\.com)?)\s+[A-Za-z]:(?:\s|$)", re.IGNORECASE),
        "Blocked destructive Windows format drive command.",
    ),
    (
        re.compile(r"\bcipher(?:\.exe)?\s+/[wW]:", re.IGNORECASE),
        "Blocked destructive cipher /w disk-wipe command.",
    ),
    (
        re.compile(r"\bmkfs(?:\.[a-z0-9]+)?\b", re.IGNORECASE),
        "Blocked filesystem format (mkfs) command.",
    ),
    # Diskpart destructive scripts or piped destructive directives
    (
        re.compile(r"\bdiskpart(?:\.exe)?\s+/[sS]\b", re.IGNORECASE),
        "Blocked unattended diskpart /s script execution.",
    ),
    (
        re.compile(
            r"(?s)(?:\b|`[nr]|\\[nr])(?:clean(?:\s+all)?|delete\s+(?:disk|partition|volume)|format\s+fs=|convert\s+(?:gpt|mbr))\b.*\bdiskpart\b"
            r"|\bdiskpart\b.*(?:\b|`[nr]|\\[nr])(?:clean(?:\s+all)?|delete\s+(?:disk|partition|volume)|format\s+fs=|convert\s+(?:gpt|mbr))\b",
            re.IGNORECASE,
        ),
        "Blocked destructive diskpart clean/delete/format operation.",
    ),
    # Bootloader & BitLocker
    (
        re.compile(r"\bbcdedit(?:\.exe)?\b[^\n;&|]*(?:/delete\b|/deletevalue\b|-delete\b)", re.IGNORECASE),
        "Blocked destructive bcdedit bootloader deletion.",
    ),
    (
        re.compile(r"\bmanage-bde(?:\.exe)?\b[^\n;&|]*(?:-off\b|-protectors\s+-delete\b|-forcerecovery\b)", re.IGNORECASE),
        "Blocked destructive BitLocker disable/protector deletion (manage-bde).",
    ),
    (
        re.compile(r"\bDisable-BitLocker\b", re.IGNORECASE),
        "Blocked Disable-BitLocker command.",
    ),
    # Registry hive destruction (reg.exe and PowerShell Registry provider)
    (
        re.compile(
            r"\breg(?:\.exe)?\s+delete\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\(?:SYSTEM|SAM|SECURITY|BCD00000000)(?:\\|[\"']|\s|$)",
            re.IGNORECASE,
        ),
        "Blocked destructive registry deletion under HKLM\\SYSTEM/SAM/SECURITY/BCD.",
    ),
    (
        re.compile(
            r"\breg(?:\.exe)?\s+delete\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\SOFTWARE(?:\\(?:Microsoft|Policies|Classes))?[\"']?(?:\s|$)",
            re.IGNORECASE,
        ),
        "Blocked destructive registry deletion of HKLM\\SOFTWARE root or core Windows hive.",
    ),
    (
        re.compile(
            r"\bRemove-Item\b[^\n;&|]*[\"']?HKLM:[\\/]+(?:SYSTEM|SAM|SECURITY|BCD00000000)(?:[\\/]|[\"']|\s|$)",
            re.IGNORECASE,
        ),
        "Blocked PowerShell registry deletion under HKLM:\\SYSTEM/SAM/SECURITY.",
    ),
    (
        re.compile(
            r"\bRemove-Item\b[^\n;&|]*[\"']?HKLM:[\\/]+SOFTWARE(?:[\\/]+(?:Microsoft|Policies|Classes))?[\"']?(?:\s|$)",
            re.IGNORECASE,
        ),
        "Blocked PowerShell registry deletion of HKLM:\\SOFTWARE root or core Windows hive.",
    ),
    # Shadow copy / backup destruction
    (
        re.compile(r"\bvssadmin(?:\.exe)?\s+delete\s+shadows\b", re.IGNORECASE),
        "Blocked Volume Shadow Copy deletion (vssadmin delete shadows).",
    ),
    (
        re.compile(r"\bwmic(?:\.exe)?\s+shadowcopy\s+delete\b", re.IGNORECASE),
        "Blocked Volume Shadow Copy deletion (wmic shadowcopy delete).",
    ),
    (
        re.compile(r"\bwbadmin(?:\.exe)?\s+delete\b", re.IGNORECASE),
        "Blocked Windows Backup deletion (wbadmin delete).",
    ),
    # Fork bombs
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
FILE_READ_TOOLS = {"read_file", "view_file"}


def _canonicalize_path(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.startswith("\\\\?\\"):
        s = s[4:]
    try:
        import os as _os
        return _os.path.abspath(_os.path.normpath(_os.path.expanduser(s)))
    except Exception:
        return s


def _check_clause_recursive_delete(clause: str) -> Optional[str]:
    """Detect PowerShell/CMD recursive deletion targeting critical roots regardless of flag order."""
    s = clause.strip()
    if not s:
        return None
    # /s and /q are switches of the cmd.exe verbs, not the Git Bash drive roots /s and /q.
    is_cmd_delete = bool(CMD_RD_RECURSIVE_RE.search(s))
    targets = CMD_SWITCH_RE.sub("", s) if is_cmd_delete else s
    if is_cmd_delete and PROTECTED_ROOT_RE.search(targets):
        return "Blocked catastrophic CMD recursive deletion targeting a system or user root directory."
    if PS_DELETE_CMD_RE.search(s) and PS_RECURSIVE_FLAG_RE.search(s):
        # Strip command verb + flags so we check path arguments cleanly
        after_cmd = PS_DELETE_CMD_RE.sub("", targets, count=1)
        if PROTECTED_ROOT_RE.search(after_cmd):
            return "Blocked catastrophic recursive Remove-Item/delete targeting a drive, system, or user root directory."
    return None


def _eval_shell_command(cmd: str, cwd: str = "") -> Tuple[str, Optional[str]]:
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
        return _eval_shell_command(cmd, _tool_cwd(args))

    if name == "call_mcp_tool":
        tname = str(args.get("ToolName") or "")
        targs = _tool_args(args.get("Arguments"))
        if tname == "peer_exec":
            return _eval_shell_command(str(targs.get("command") or ""), _tool_cwd(targs))
        if tname in ("peer_read_file", "peer_write_file"):
            cpath = _canonicalize_path(str(targs.get("path") or ""))
            for pat, reason in FORCE_ASK_PATH:
                if pat.search(cpath):
                    return ("force_ask", reason)
        return ("allow", None)

    if name in FILE_EDIT_TOOLS or name in FILE_READ_TOOLS:
        raw_path = str(args.get("Path") or args.get("TargetFile") or args.get("path") or "")
        cpath = _canonicalize_path(raw_path)
        for pat, reason in FORCE_ASK_PATH:
            # Allow reading C:\Windows or safety hooks for auditing; guard reading raw private keys/tokens & writing all sensitive paths
            if name in FILE_READ_TOOLS and ("C:\\Windows" in reason or "safety hooks" in reason):
                continue
            if pat.search(cpath) or pat.search(raw_path):
                return ("force_ask", reason)
        return ("allow", None)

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
