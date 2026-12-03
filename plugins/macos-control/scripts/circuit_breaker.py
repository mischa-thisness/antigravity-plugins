#!/usr/bin/env python3
"""Deterministic ~3ms macOS Catastrophic Circuit Breaker (PreToolUse).

Hard-denies irreversible disk/APFS/SIP/root-wipe/raw-device/backup destruction
and unconfirmed shutdown/restart commands, forces explicit human approval before
modifying sudoers, PAM, Gatekeeper/Firewall, Antigravity safety hooks, or dumping
keychain/credentials/tokens, and cleanly allows normal development commands.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Optional, Tuple

_HOME_POSIX = Path.home().as_posix().rstrip("/")
_HOME_BRANCH = (
    r"|" + re.escape(_HOME_POSIX) + r"(?:/+\*?|/)?"
    if _HOME_POSIX and _HOME_POSIX != "/"
    else ""
)

# Protected macOS & POSIX root targets where recursive deletion is catastrophic.
# Matches only the root itself (or root/*), NOT deeper project subdirectories.
PROTECTED_ROOT_TARGET = (
    r"""["']?"""
    r"""(?:"""
    r"""/+(?:\*)?"""
    r"""|/(?:Users|Users/[^/\s;&|"'`]+|Applications|System|Library|etc|usr|var|private|Volumes)(?:/+\*?|/)?"""
    + _HOME_BRANCH
    + r"""|~(?:/+\*?|/)?"""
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

POWER_CMD_RE = re.compile(
    r"(?:^|[;&|\n]\s*)(?:sudo(?:\s+-[a-zA-Z]+)*\s+)?(?:/sbin/)?(?:shutdown|reboot|halt|poweroff)\b"
    r"|\bosascript\b[^\n;&|]*\b(?:shut\s+down|restart)\b",
    re.IGNORECASE,
)
POWER_ALLOW_FLAG_RE = re.compile(
    r"(?:--allow-power-action\b|ALLOW_POWER_ACTION\s*=\s*1|#\s*ALLOW_POWER_ACTION\b|--dry-run\b)",
    re.IGNORECASE,
)

FORCE_ASK_CMD = [
    (
        re.compile(r"(?:/etc/sudoers|/etc/pam\.d)"),
        "Modifying sudoers or PAM authentication requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:\.gemini/config/.*hooks|(?:safety_guard|circuit_breaker|[a-z0-9_-]+_guard)\.py)", re.IGNORECASE),
        "Modifying Antigravity safety hooks requires explicit human confirmation.",
    ),
    (
        re.compile(r"\bsecurity\s+(?:dump-keychain|find-(?:generic|internet)-password\b[^\n;&|]*\s-w\b)"),
        "Keychain credential dump requires explicit human confirmation.",
    ),
    (
        re.compile(r"\bspctl\s+--master-disable\b"),
        "Disabling macOS Gatekeeper requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:\bpfctl\s+-d\b|socketfilterfw\b[^\n;&|]*--setglobalstate\s+off\b)"),
        "Disabling the macOS firewall requires explicit human confirmation.",
    ),
    (
        re.compile(
            r"(?:cat|head|tail|less|more|base64|sed)\s+[^\n;&|]*(?:\.ssh/id_|aws/credentials|\.netrc|"
            r"antigravity[^/\s]*/(?:token|client_key)|op/[^/\s]*token)",
            re.IGNORECASE,
        ),
        "Reading raw private keys or service/cloud/1Password tokens requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:echo|printf|print|env)\b[^\n;&|]*OP_SERVICE_ACCOUNT_TOKEN"),
        "Printing OP_SERVICE_ACCOUNT_TOKEN requires explicit human confirmation.",
    ),
]

FORCE_ASK_PATH = [
    (
        re.compile(r"^/etc/(?:sudoers|pam\.d)"),
        "Writing directly to /etc/sudoers or /etc/pam.d requires explicit human confirmation.",
    ),
    (
        re.compile(r"^/(?:System|Library/LaunchDaemons)/"),
        "Writing directly inside /System or /Library/LaunchDaemons requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:\.gemini/config/.*(?:hooks\.json|(?:safety_guard|circuit_breaker|[a-z0-9_-]+_guard)\.py))$", re.IGNORECASE),
        "Modifying Antigravity safety hooks requires explicit human confirmation.",
    ),
    (
        re.compile(r"op/[^/\s]*token$", re.IGNORECASE),
        "Overwriting a 1Password service account token requires explicit human confirmation.",
    ),
    (
        re.compile(r"antigravity[^/\s]*/token$", re.IGNORECASE),
        "Modifying an Antigravity authentication token requires explicit human confirmation.",
    ),
]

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


def evaluate_tool_call(name: str, args: dict) -> Tuple[str, Optional[str]]:
    """Return (decision, reason) where decision is 'allow', 'deny', or 'force_ask'."""
    if name == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or args.get("command_line") or "")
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

        # 3. Unconfirmed power/reboot commands
        if POWER_CMD_RE.search(cmd) and not POWER_ALLOW_FLAG_RE.search(cmd):
            return (
                "deny",
                "Blocked unattended shutdown/reboot/halt without explicit confirmation flag "
                "('# ALLOW_POWER_ACTION' or '--allow-power-action').",
            )

        # 4. Force-ask patterns
        for pat, reason in FORCE_ASK_CMD:
            if pat.search(cmd):
                return ("force_ask", reason)

        return ("allow", None)

    if name in FILE_EDIT_TOOLS:
        path = str(args.get("Path") or args.get("TargetFile") or args.get("path") or "")
        for pat, reason in FORCE_ASK_PATH:
            if pat.search(path):
                return ("force_ask", reason)
        return ("allow", None)

    return ("allow", None)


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
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        name, args = extract_tool_call(payload)
        decision, reason = evaluate_tool_call(name, args)
        out = {"decision": decision}
        if reason:
            out["reason"] = reason
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
        return
    except Exception:
        pass

    sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
