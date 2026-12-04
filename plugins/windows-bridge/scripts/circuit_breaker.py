#!/usr/bin/env python3
"""Deterministic ~3ms Windows 11 Catastrophic Circuit Breaker (PreToolUse).

Hard-denies irreversible disk/volume/bootloader/BitLocker/registry/root-wipe
commands and unconfirmed shutdown/restart commands, forces explicit human
confirmation before touching Antigravity safety hooks or dumping raw
credentials, and cleanly allows normal development commands.
"""
from __future__ import annotations

import json
import re
import sys
from typing import Optional, Tuple

# Protected Windows & POSIX root targets where recursive deletion is catastrophic.
# Matches only the root itself (or root\*), NOT deeper project subdirectories.
PROTECTED_ROOT_TARGET = (
    r"""["']?"""
    r"""(?:"""
    r"""[A-Za-z]:[\\/]+(?:\*)?"""
    r"""|[A-Za-z]:[\\/]+(?:Windows|Users|Users[\\/]+Mischa|Program Files|Program Files \(x86\)|ProgramData|Recovery|Boot|System Volume Information)(?:[\\/]+\*?|[\\/]+)?"""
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

POWER_CMD_RE = re.compile(
    r"(?:^|[;&|\n]\s*)(?:Stop-Computer|Restart-Computer)\b"
    r"|(?:^|[;&|\n]\s*)shutdown(?:\.exe)?\b[^\n;&|]*(?:\s[-/](?:s|r|p|h|g)\b)",
    re.IGNORECASE,
)
POWER_ALLOW_FLAG_RE = re.compile(
    r"(?:-WhatIf\b|--allow-power-action\b|ALLOW_POWER_ACTION\s*=\s*1|#\s*ALLOW_POWER_ACTION\b)",
    re.IGNORECASE,
)

FORCE_ASK_CMD = [
    (
        re.compile(r"(?:\.gemini[\\/]config[\\/].*hooks|safety_guard\.py|circuit_breaker\.py|beeper_guard\.py)", re.IGNORECASE),
        "Modifying Antigravity safety hooks requires explicit human confirmation.",
    ),
    (
        re.compile(r"\breg(?:\.exe)?\s+delete\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\SOFTWARE\\", re.IGNORECASE),
        "Deleting a registry key under HKLM\\SOFTWARE requires explicit human confirmation.",
    ),
    (
        re.compile(r"\bbcdedit(?:\.exe)?\b[^\n;&|]*(?:/set\b|/bootsequence\b|/default\b)", re.IGNORECASE),
        "Modifying bootloader settings via bcdedit requires explicit human confirmation.",
    ),
    (
        re.compile(r"\bSet-MpPreference\b[^\n;&|]*-DisableRealtimeMonitoring\s+\$true\b", re.IGNORECASE),
        "Disabling Windows Defender real-time monitoring requires explicit human confirmation.",
    ),
    (
        re.compile(r"\bnetsh\s+advfirewall\s+set\s+(?:allprofiles|domainprofile|privateprofile|publicprofile)\s+state\s+off\b", re.IGNORECASE),
        "Disabling Windows Defender Firewall requires explicit human confirmation.",
    ),
    (
        re.compile(r"\bnetsh\s+wlan\s+show\s+profile\b[^\n;&|]*\bkey=clear\b", re.IGNORECASE),
        "Dumping plaintext Wi-Fi passwords requires explicit human confirmation.",
    ),
    (
        re.compile(r"\breg(?:\.exe)?\s+save\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\(?:SAM|SYSTEM|SECURITY)\b", re.IGNORECASE),
        "Dumping Windows credential registry hives requires explicit human confirmation.",
    ),
    (
        re.compile(
            r"(?:Get-Content|gc|type|more|cat|head|tail|base64)\s+[^\n;&|]*(?:\.ssh[\\/]id_|aws[\\/]credentials|"
            r"\.netrc|antigravity-mesh[\\/]token|antigravity-bridge[\\/](?:token|webhook_secrets\.json)|"
            r"life-os[\\/]plaid_secrets\.json|bookcast[\\/]token|op[\\/]bot-service-token)",
            re.IGNORECASE,
        ),
        "Reading raw private keys or mesh/cloud/Plaid/1Password tokens requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:Write-Host|Write-Output|echo|print)\b[^\n;&|]*OP_SERVICE_ACCOUNT_TOKEN", re.IGNORECASE),
        "Printing OP_SERVICE_ACCOUNT_TOKEN requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:^|[;&|\n]\s*)(?:powershell|pwsh)(?:\.exe)?\b[^\n;&|]*\s-(?:e|en|enc|encodedcommand)\b", re.IGNORECASE),
        "Encoded PowerShell execution (-EncodedCommand) requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:^|[;&|\n]\s*)(?:iex|Invoke-Expression)\b", re.IGNORECASE),
        "Dynamic PowerShell execution (Invoke-Expression/iex) requires explicit human confirmation.",
    ),
]

FORCE_ASK_PATH = [
    (
        re.compile(r"(?:\.gemini[\\/]config[\\/].*(?:hooks\.json|safety_guard\.py|circuit_breaker\.py|beeper_guard\.py))$", re.IGNORECASE),
        "Modifying Antigravity safety hooks requires explicit human confirmation.",
    ),
    (
        re.compile(r"^[A-Za-z]:[\\/]Windows[\\/]", re.IGNORECASE),
        "Writing directly inside C:\\Windows requires explicit human confirmation.",
    ),
    (
        re.compile(r"op[\\/]bot-service-token$", re.IGNORECASE),
        "Accessing or modifying the 1Password Bot Service Account token requires explicit human confirmation.",
    ),
    (
        re.compile(r"antigravity-mesh[\\/]token$", re.IGNORECASE),
        "Accessing or modifying the Peer Mesh authentication token requires explicit human confirmation.",
    ),
    (
        re.compile(r"antigravity-bridge[\\/](?:token|webhook_secrets\.json)$", re.IGNORECASE),
        "Accessing or modifying Grok Bot bridge secrets requires explicit human confirmation.",
    ),
    (
        re.compile(r"life-os[\\/]plaid_secrets\.json$", re.IGNORECASE),
        "Accessing or modifying Plaid financial secrets requires explicit human confirmation.",
    ),
    (
        re.compile(r"bookcast[\\/]token$", re.IGNORECASE),
        "Accessing or modifying the BookCast token requires explicit human confirmation.",
    ),
    (
        re.compile(r"\.ssh[\\/]id_(?:ed25519|rsa|ecdsa)(?!\.pub$)", re.IGNORECASE),
        "Accessing or modifying raw SSH private keys requires explicit human confirmation.",
    ),
]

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
    if CMD_RD_RECURSIVE_RE.search(s) and PROTECTED_ROOT_RE.search(s):
        return "Blocked catastrophic CMD recursive deletion targeting a system or user root directory."
    if PS_DELETE_CMD_RE.search(s) and PS_RECURSIVE_FLAG_RE.search(s):
        # Strip command verb + flags so we check path arguments cleanly
        after_cmd = PS_DELETE_CMD_RE.sub("", s, count=1)
        if PROTECTED_ROOT_RE.search(after_cmd):
            return "Blocked catastrophic recursive Remove-Item/delete targeting a drive, system, or user root directory."
    return None


def _eval_shell_command(cmd: str) -> Tuple[str, Optional[str]]:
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

    # 3. Power/reboot commands require real human approval (never self-approvable via inline comment!)
    if POWER_CMD_RE.search(cmd) and not re.search(r"-WhatIf\b", cmd, re.IGNORECASE):
        return (
            "force_ask",
            "System shutdown/reboot command (Stop-Computer/Restart-Computer/shutdown) requires explicit human confirmation.",
        )

    # 4. Force-ask patterns
    for pat, reason in FORCE_ASK_CMD:
        if pat.search(cmd):
            return ("force_ask", reason)

    return ("allow", None)


def evaluate_tool_call(name: str, args: dict) -> Tuple[str, Optional[str]]:
    """Return (decision, reason) where decision is 'allow', 'deny', or 'force_ask'."""
    if name == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or args.get("command_line") or "")
        return _eval_shell_command(cmd)

    if name == "call_mcp_tool":
        tname = str(args.get("ToolName") or "")
        targs = args.get("Arguments") or {}
        if tname == "peer_exec" and isinstance(targs, dict):
            return _eval_shell_command(str(targs.get("command") or ""))
        if tname in ("peer_read_file", "peer_write_file") and isinstance(targs, dict):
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
        # P2 Fail-Closed: Never silently allow on hook parse/runtime errors
        sys.stdout.write(json.dumps({"decision": "force_ask", "reason": "Circuit breaker encountered a runtime/parse error (fail-closed)."}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
