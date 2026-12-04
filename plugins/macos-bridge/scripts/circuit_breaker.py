#!/usr/bin/env python3
"""Deterministic ~3ms macOS Catastrophic Circuit Breaker (PreToolUse).

Hard-denies irreversible disk/APFS/SIP/root-wipe/raw-device/backup destruction
and unconfirmed shutdown/restart commands, forces explicit human approval before
modifying sudoers, PAM, PF/SSH/root scripts, LaunchAgents/Daemons, Gatekeeper/Firewall,
Antigravity safety hooks/config, or dumping keychain/credentials/tokens (locally or via
Peer Mesh), fails CLOSED on errors, and cleanly allows normal development commands.
"""
from __future__ import annotations

import json
import re
import sys
from typing import Optional, Tuple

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

_SECRET_PATH_FRAG = (
    r"(?:"
    r"\.ssh[\\/]id_(?:rsa|ed25519|ecdsa|dsa)[^\s\"'`;|&]*(?<!\.pub)(?=$|[\s\"'`;|&)])"
    r"|aws[\\/]credentials\b"
    r"|\.netrc\b"
    r"|antigravity-mesh[\\/]token\b"
    r"|antigravity-bridge[\\/](?:token|webhook_secrets\.json)\b"
    r"|life-os[\\/]plaid_secrets\.json\b"
    r"|bookcast[\\/]token\b"
    r"|op[\\/]bot-service-token\b"
    r"|BeeperTexts[\\/]account\.db\b"
    r")"
)

_SECRET_READER_VERBS = (
    r"(?<![-\w])(?:"
    r"cat|head|tail|less|more|base64|sed|awk|grep|egrep|fgrep|rg|cut|tr|nl|od|xxd|hexdump|strings|dd|"
    r"cp|scp|rsync|tar|zip|gzip|pbcopy|tee|curl|wget|nc|ncat|"
    r"python\d*(?:\.\d+)?|perl|ruby|node|jq|open\s*\(|read_text|readFileSync|"
    r"Get-Content|gc|type|Copy-Item|cpi|Invoke-WebRequest|iwr|irm|certutil"
    r")\b"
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
        re.compile(r"(?:\.gemini/config/.*hooks|safety_guard\.py|circuit_breaker\.py|beeper_guard\.py)", re.IGNORECASE),
        "Modifying Antigravity safety hooks requires explicit human confirmation.",
    ),
    (
        re.compile(
            r"jit_plugins\.py\b[^\n;&|]*\bdisable\b[^\n;&|]*(?:agency-engine|beeper-bridge|macos-control|peer-mesh)",
            re.IGNORECASE,
        ),
        "Disabling protected Antigravity security plugins requires explicit human confirmation.",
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
        re.compile(_SECRET_READER_VERBS + r"[^\n;&|]*" + _SECRET_PATH_FRAG, re.IGNORECASE),
        "Reading or copying raw private keys or mesh/cloud/Plaid/1Password tokens requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:echo|printf|print|printenv|env)\b[^\n;&|]*OP_SERVICE_ACCOUNT_TOKEN"),
        "Printing OP_SERVICE_ACCOUNT_TOKEN requires explicit human confirmation.",
    ),
]

FORCE_ASK_PATH = [
    (
        re.compile(r"^/etc/(?:sudoers|pam\.d|pf\.conf|pf\.anchors/|ssh/)"),
        "Writing directly to /etc/sudoers, /etc/pam.d, PF firewall, or SSH server config requires explicit human confirmation.",
    ),
    (
        re.compile(r"^/(?:System|Library/LaunchDaemons|usr/local/sbin)/"),
        "Writing directly inside /System, /Library/LaunchDaemons, or /usr/local/sbin requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:^|/Users/[^/]+)/Library/LaunchAgents/"),
        "Writing directly inside LaunchAgents requires explicit human confirmation.",
    ),
    (
        re.compile(r"(?:\.gemini[\\/]config[\\/].*(?:hooks\.json|safety_guard\.py|circuit_breaker\.py|beeper_guard\.py))$", re.IGNORECASE),
        "Modifying Antigravity safety hooks requires explicit human confirmation.",
    ),
    (
        re.compile(r"\.gemini[\\/]config[\\/]config\.json$", re.IGNORECASE),
        "Modifying Antigravity plugin configuration (config.json) requires explicit human confirmation.",
    ),
    (
        re.compile(r"op[\\/]bot-service-token$", re.IGNORECASE),
        "Accessing or overwriting the 1Password Bot Service Account token requires explicit human confirmation.",
    ),
    (
        re.compile(r"antigravity-mesh[\\/]token$", re.IGNORECASE),
        "Accessing or modifying the Peer Mesh authentication token requires explicit human confirmation.",
    ),
    (
        re.compile(r"antigravity-bridge[\\/](?:token|webhook_secrets\.json)$", re.IGNORECASE),
        "Accessing or modifying Grok Bot Bridge secrets requires explicit human confirmation.",
    ),
    (
        re.compile(r"life-os[\\/]plaid_secrets\.json$", re.IGNORECASE),
        "Accessing or modifying Life OS Plaid secrets requires explicit human confirmation.",
    ),
    (
        re.compile(r"\.ssh[\\/]id_(?:rsa|ed25519|ecdsa|dsa)[^\\/]*(?<!\.pub)$", re.IGNORECASE),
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


def _evaluate_command_str(cmd: str) -> Tuple[str, Optional[str]]:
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


def _evaluate_path_str(path: str) -> Tuple[str, Optional[str]]:
    if not path:
        return ("allow", None)
    for pat, reason in FORCE_ASK_PATH:
        if pat.search(path):
            return ("force_ask", reason)
    return ("allow", None)


def evaluate_tool_call(name: str, args: dict) -> Tuple[str, Optional[str]]:
    """Return (decision, reason) where decision is 'allow', 'deny', or 'force_ask'."""
    if name == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or args.get("command_line") or "")
        return _evaluate_command_str(cmd)

    if name in FILE_EDIT_TOOLS:
        path = str(args.get("Path") or args.get("TargetFile") or args.get("path") or "")
        return _evaluate_path_str(path)

    if name == "call_mcp_tool":
        tname = str(args.get("ToolName") or "")
        targs = args.get("Arguments")
        if isinstance(targs, dict):
            if tname == "peer_exec":
                cmd = str(targs.get("command") or targs.get("CommandLine") or "")
                return _evaluate_command_str(cmd)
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
        # Fail-CLOSED: never silently allow on hook parse or runtime error.
        sys.stdout.write(
            json.dumps(
                {
                    "decision": "force_ask",
                    "reason": "macOS catastrophic circuit breaker encountered a parse/runtime error (fail-closed).",
                }
            )
            + "\n"
        )
        sys.stdout.flush()


if __name__ == "__main__":
    main()
