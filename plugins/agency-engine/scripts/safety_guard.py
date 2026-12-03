#!/usr/bin/env python3
"""Sovereign Safety Firewall for PreToolUse(run_command).
Blocks catastrophic machine-wiping commands, forces explicit confirmation on raw credential dumps,
and cleanly delegates everything else via {"decision": "allow"} to Antigravity's default policy.
"""
import json
import os
import re
import sys
from pathlib import Path

# Ensure UTF-8 I/O on Windows (where stdin/stdout default to cp1252) and POSIX
try:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def _build_dynamic_home_patterns() -> tuple[str, str]:
    """Build escaped regex fragments protecting the current user's home directory on any OS."""
    home_str = os.path.expanduser("~")
    try:
        home_name = Path.home().name
    except Exception:
        home_name = Path(home_str).name if home_str and home_str != "~" else ""
    parts = [re.escape(p) for p in re.split(r"[\\/]+", home_str.rstrip("\\/")) if p]
    full_home_re = ""
    if parts and home_str != "~":
        prefix = r"[\\/]+" if home_str.startswith(("/", "\\")) else ""
        full_home_re = prefix + r"[\\/]+".join(parts)
    escaped_name = re.escape(home_name) if home_name else ""
    return full_home_re, escaped_name


_FULL_HOME_RE, _HOME_USER_RE = _build_dynamic_home_patterns()
_POSIX_USER_HOME_BRANCH = (
    rf"|/+(?:Users|home)(?:/+{_HOME_USER_RE})?(?:/+\*?)?"
    if _HOME_USER_RE
    else r"|/+(?:Users|home)(?:/+\*?)?"
)
_FULL_HOME_POSIX_BRANCH = rf"|{_FULL_HOME_RE}(?:[\\/]+\*?)?" if _FULL_HOME_RE else ""
_WIN_USERS_BRANCH = (
    rf"[a-z]:[\\/]+Users(?:[\\/]+{_HOME_USER_RE})?(?:[\\/]+\*?)?|"
    if _HOME_USER_RE
    else r"[a-z]:[\\/]+Users(?:[\\/]+\*?)?|"
)
_FULL_HOME_WIN_BRANCH = rf"{_FULL_HOME_RE}(?:[\\/]+\*?)?|" if _FULL_HOME_RE else ""

# Critical POSIX targets (root, /Users, /home, current user home, and immediate wildcards)
_POSIX_CRITICAL_TARGETS = (
    r"""["']?(?:/+\*?|(?:\~|\$HOME|\$\{HOME\})(?:/+\*?)?"""
    + _POSIX_USER_HOME_BRANCH
    + _FULL_HOME_POSIX_BRANCH
    + r""")["']?(?=\s|$|[;&|\n])"""
)

# Critical Windows + cross-platform targets for Remove-Item/ri/del/erase/rd/rmdir
_WIN_CRITICAL_TARGETS = (
    r"""["']?(?:"""
    r"""[a-z]:[\\/]+\*?|"""
    r"""[a-z]:[\\/]+Windows(?:[\\/]+(?:\*|System32|SysWOW64)?)?|"""
    + _WIN_USERS_BRANCH
    + _FULL_HOME_WIN_BRANCH
    + r"""(?:[a-z]:[\\/]+)?Program Files(?: \(x86\))?(?:[\\/]+\*?)?|"""
    r"""(?:\$env:USERPROFILE|%USERPROFILE%|~|\$HOME|\$\{HOME\})(?:[\\/]+\*?)?|"""
    r"""[\\/]+\*?"""
    r""")["']?(?=\s|$|[;&|\n])"""
)

HARD_DENY_PATTERNS = [
    # Hardened POSIX rm (flag-order-independent: -rf, -fr, -r -f, --recursive --force, quoted paths, ~/*, $HOME/*)
    (
        r"(?:^|[;&|\n]\s*)(?:sudo\s+)?rm\b"
        r"(?=[^;&|\n]*(?:\s-[a-z]*r[a-z]*\b|\s--recursive\b))"
        r"(?=[^;&|\n]*\s" + _POSIX_CRITICAL_TARGETS + r")",
        "Blocked catastrophic root or home directory wipe.",
    ),
    # Windows PowerShell / CMD recursive deletion on critical system or user roots
    (
        r"(?:^|[;&|\n]\s*)(?:Remove-Item|ri|del|erase|rd|rmdir)\b"
        r"(?=[^;&|\n]*(?:\s-(?:r|rec|recur|recurs|recurse)\b|\s/s\b|\s--recursive\b))"
        r"(?=[^;&|\n]*[\s=]" + _WIN_CRITICAL_TARGETS + r")",
        "Blocked catastrophic Windows/root/home recursive deletion.",
    ),
    # Filesystem / disk / partition destruction (POSIX & Windows)
    (r"\bmkfs(?:\.[a-z0-9]+)?\b", "Blocked filesystem format command."),
    (r"\bdd\b[^\n;&|]*\bof=/dev/(?:r?disk|sd|nvme)", "Blocked raw block-device overwrite."),
    (r"\b(?:Format-Volume|Clear-Disk|Initialize-Disk|Remove-Partition)\b", "Blocked destructive Windows disk or partition command."),
    (r"(?:^|[;&|\n]\s*)format(?:\.com)?\s+[a-z]:", "Blocked Windows drive format command."),
    (r"\bdiskpart(?:\.exe)?\b[^\n;&|]*/s\b", "Blocked scripted diskpart execution."),
    (r"(?:\b(?:clean|delete\s+(?:partition|volume|disk)|format)\b[^;]*\|\s*diskpart(?:\.exe)?\b|\bdiskpart(?:\.exe)?\b[^\n;&|]*\b(?:clean|delete\s+(?:partition|volume|disk)|format)\b)", "Blocked destructive diskpart operation."),
    # Bootloader, BitLocker, Volume Shadow Copies, critical Registry hives
    (r"\bbcdedit(?:\.exe)?\b[^\n;&|]*/delete\b", "Blocked Windows bootloader deletion (bcdedit /delete)."),
    (r"\bmanage-bde(?:\.exe)?\b[^\n;&|]*-off\b|\bDisable-BitLocker\b", "Blocked disabling BitLocker encryption."),
    (r"\bvssadmin(?:\.exe)?\b[^\n;&|]*\bdelete\s+shadows\b", "Blocked deletion of Windows Volume Shadow Copies."),
    (r"\breg(?:\.exe)?\s+delete\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\(?:SYSTEM|SAM|SECURITY)(?:\\|\b|[\"'])", "Blocked deletion of critical Windows Registry hive."),
    # Fork bombs (POSIX & Windows batch)
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "Blocked shell fork bomb."),
    (r"%0\s*\|\s*%0", "Blocked Windows batch fork bomb."),
]

FORCE_ASK_PATTERNS = [
    # macOS Keychain
    (r"\bsecurity\s+dump-keychain\b", "Dumping macOS Keychain requires explicit approval."),
    (r"\bsecurity\s+find-[a-z-]+-password\b[^\n;&|]*-w\b", "Accessing plaintext passwords from macOS Keychain requires explicit approval."),
    # Windows Credential Manager / DPAPI / Registry SAM-SYSTEM-SECURITY hive dumps
    (r"\b(?:cmdkey|VaultCmd)(?:\.exe)?\b", "Accessing Windows Credential Manager or Vault requires explicit approval."),
    (r"ProtectedData\]?::Unprotect\b", "Decrypting Windows DPAPI secrets requires explicit approval."),
    (r"\breg(?:\.exe)?\s+save\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\(?:SAM|SYSTEM|SECURITY)\b", "Exporting Windows credential registry hives requires explicit approval."),
    # Linux Secret Service
    (r"\bsecret-tool\b", "Accessing Linux Secret Service keyring requires explicit approval."),
    # Reading raw private keys, cloud credentials, or mesh/1Password tokens
    (
        r"(?<![-\w])(?:cat|Get-Content|gc|type|more|head|tail|less|base64|sed)\b[^\n;&|]*"
        r"(?:\.ssh[\\/]id_|aws[\\/]credentials|\.netrc|antigravity-mesh[\\/](?:token|client_key)|op[\\/]bot-service-token)",
        "Reading raw private keys or credential files in shell requires explicit approval.",
    ),
    # Printing/echoing 1Password service account token
    (
        r"(?:(?<![-\w])(?:echo|printf|printenv|Write-Output|Write-Host)\b[^\n;&|]*\bOP_SERVICE_ACCOUNT_TOKEN\b|"
        r"(?:^|[;&|\n]\s*)(?:env|set|gci\s+env:|Get-ChildItem\s+env:)\b[^\n;&]*\bOP_SERVICE_ACCOUNT_TOKEN\b|"
        r"(?:^|[;&|\n]\s*)\$env:OP_SERVICE_ACCOUNT_TOKEN(?:\s|$|[;&|\n]))",
        "Printing OP_SERVICE_ACCOUNT_TOKEN in shell requires explicit approval.",
    ),
]


def evaluate_command(cmd: str) -> dict:
    for pat, reason in HARD_DENY_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return {"decision": "deny", "reason": reason}
    for pat, reason in FORCE_ASK_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return {"decision": "force_ask", "reason": reason}
    return {"decision": "allow"}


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


def extract_command(payload: dict) -> str:
    _, args = extract_tool_call(payload)
    # A bare {"command": ...} payload is accepted too, as before.
    for src in (args, payload):
        for key in ("CommandLine", "command", "command_line"):
            val = src.get(key)
            if isinstance(val, str) and val:
                return val
    return ""


def main() -> None:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        cmd = extract_command(payload) if isinstance(payload, dict) else ""
        result = evaluate_command(cmd)
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()
        return
    except Exception:
        pass
    sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
