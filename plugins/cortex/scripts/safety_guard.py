#!/usr/bin/env python3
"""Sovereign Safety Firewall for PreToolUse (run_command, call_mcp_tool, file edits).
Blocks catastrophic machine-wiping commands, forces explicit confirmation on raw credential
dumps or tampering with security hooks/plugin config (locally or across Peer Mesh),
fails CLOSED on runtime/parse errors, and cleanly allows normal workflows.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_runtime

# Ensure UTF-8 I/O on Windows (where stdin/stdout default to cp1252) and POSIX
cortex_runtime.configure_utf8_stdio()

# Read-only Cortex MCP tools safe for PreToolUse auto_approve (writes defer via "allow")
CORTEX_READ_ONLY_TOOLS = {
    "cortex_recall",
    "memory_search",
    "artifact_search",
    "artifact_read",
    "transcript_search",
    "kg_query_entity",
    "routine_list",
    "routine_get",
    "trajectory_digest",
    "open_cortex_hub",
    "cortex_ui_memories",
    "cortex_ui_graph",
    "cortex_ui_reports",
    "cortex_ui_read_artifact",
    "cortex_ui_transcripts",
    "cortex_ui_omnibox",
    "cortex_ui_visual_guide",
    "cortex_ui_x_research",
}
_CORTEX_SERVER_RE = re.compile(r"^(?:cortex(?:[-_]memory)?[-_])?vault$", re.IGNORECASE)
_CORTEX_EAGER_RE = re.compile(r"^mcp_(?:cortex(?:[-_]memory)?[-_])?vault_(.+)$", re.IGNORECASE)

# Critical POSIX targets (root, home, and immediate wildcards)
_POSIX_CRITICAL_TARGETS = r"""["']?(?:/+\*?|(?:\~|\$HOME|\$\{HOME\})(?:/+\*?)?)["']?(?=\s|$|[;&|\n])"""

# Critical Windows + cross-platform targets for Remove-Item/ri/del/erase/rd/rmdir
_WIN_CRITICAL_TARGETS = (
    r"""["']?(?:"""
    r"""[a-z]:[\\/]+\*?|"""
    r"""[a-z]:[\\/]+Windows(?:[\\/]+(?:\*|System32|SysWOW64)?)?|"""
    r"""[a-z]:[\\/]+Users(?:[\\/]+[^\\/\s"';&|]+)?(?:[\\/]+\*?)?|"""
    r"""(?:[a-z]:[\\/]+)?Program Files(?: \(x86\))?(?:[\\/]+\*?)?|"""
    r"""(?:\$env:USERPROFILE|%USERPROFILE%|~|\$HOME|\$\{HOME\})(?:[\\/]+\*?)?|"""
    r"""[\\/]+\*?"""
    r""")["']?(?=\s|$|[;&|\n])"""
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
    r"cat|Get-Content|gc|type|more|head|tail|less|base64|sed|awk|grep|egrep|fgrep|rg|cut|tr|nl|od|xxd|hexdump|strings|dd|"
    r"cp|Copy-Item|cpi|scp|rsync|tar|zip|gzip|pbcopy|clip|tee|curl|wget|nc|ncat|Invoke-WebRequest|iwr|irm|certutil|"
    r"python\d*(?:\.\d+)?|perl|ruby|node|jq|open\s*\(|read_text|readFileSync|ReadAllText"
    r")\b"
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
    # Tampering with Antigravity safety hooks or disabling protected security plugins
    (
        r"(?:\.gemini[\\/]config[\\/].*hooks\.json|safety_guard\.py|circuit_breaker\.py|beeper_guard\.py)",
        "Modifying Antigravity safety hooks via shell requires explicit approval.",
    ),
    (
        r"jit_plugins\.py\b[^\n;&|]*\bdisable\b[^\n;&|]*(?:cortex(?:-memory)?|homelab-hub|windows-bridge|macos-bridge|beeper-bridge|op-bot|life-os|agency-engine|macos-control|peer-mesh)",
        "Disabling protected Antigravity security plugins requires explicit approval.",
    ),
    # Catastrophic shell overwrite/truncation of constitutional SOUL.md / USER.md
    (
        r"(?:>|Set-Content|Out-File|Clear-Content|truncate|rm\b|Remove-Item)[^\n;&|]*\.gemini[\\/]cortex[\\/](?:SOUL|USER)\.md\b",
        "Overwriting or deleting constitutional SOUL.md / USER.md via shell requires explicit approval.",
    ),
    # Reading or copying raw private keys, cloud credentials, or mesh/bridge/Plaid/1Password tokens
    (
        _SECRET_READER_VERBS + r"[^\n;&|]*" + _SECRET_PATH_FRAG,
        "Reading or copying raw private keys or credential files in shell requires explicit approval.",
    ),
    # Printing/echoing 1Password service account token
    (
        r"(?:(?<![-\w])(?:echo|printf|printenv|Write-Output|Write-Host)\b[^\n;&|]*\bOP_SERVICE_ACCOUNT_TOKEN\b|"
        r"(?:^|[;&|\n]\s*)(?:env|set|gci\s+env:|Get-ChildItem\s+env:)\b[^\n;&]*\bOP_SERVICE_ACCOUNT_TOKEN\b|"
        r"(?:^|[;&|\n]\s*)\$env:OP_SERVICE_ACCOUNT_TOKEN(?:\s|$|[;&|\n]))",
        "Printing OP_SERVICE_ACCOUNT_TOKEN in shell requires explicit approval.",
    ),
]

FORCE_ASK_PATH_PATTERNS = [
    (
        r"\.gemini[\\/]config[\\/].*(?:hooks\.json|safety_guard\.py|circuit_breaker\.py|beeper_guard\.py)$",
        "Modifying Antigravity safety hooks requires explicit approval.",
    ),
    (
        r"\.gemini[\\/]config[\\/]config\.json$",
        "Modifying Antigravity plugin configuration (config.json) requires explicit approval.",
    ),
    (
        r"op[\\/]bot-service-token$",
        "Accessing or modifying the 1Password Bot Service Account token requires explicit approval.",
    ),
    (
        r"antigravity-mesh[\\/]token$",
        "Accessing or modifying the Peer Mesh authentication token requires explicit approval.",
    ),
    (
        r"antigravity-bridge[\\/](?:token|webhook_secrets\.json)$",
        "Accessing or modifying Grok Bot Bridge secrets requires explicit approval.",
    ),
    (
        r"life-os[\\/]plaid_secrets\.json$",
        "Accessing or modifying Life OS Plaid secrets requires explicit approval.",
    ),
    (
        r"\.ssh[\\/]id_(?:rsa|ed25519|ecdsa|dsa)[^\\/]*(?<!\.pub)$",
        "Accessing or modifying raw SSH private keys requires explicit approval.",
    ),
    (
        r"BeeperTexts[\\/]account\.db$",
        "Accessing Beeper Olm/Megolm encryption database (account.db) requires explicit approval.",
    ),
    (
        r"(?:aws[\\/]credentials|\.netrc|bookcast[\\/]token)$",
        "Accessing or modifying credential files requires explicit approval.",
    ),
]

FILE_EDIT_TOOLS = {
    "write_file",
    "edit_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
}


def evaluate_command(cmd: str) -> dict:
    if not cmd:
        return {"decision": "allow"}
    for pat, reason in HARD_DENY_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return {"decision": "deny", "reason": reason}
    for pat, reason in FORCE_ASK_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return {"decision": "force_ask", "reason": reason}
    return {"decision": "allow"}


_CONSTITUTIONAL_DOC_RE = re.compile(r"\.gemini[\\/]cortex[\\/](?:SOUL|USER)\.md$", re.IGNORECASE)
_MIN_CONSTITUTIONAL_CHARS = 400


def evaluate_path(path: str, *, content: str = "", overwrite: bool = False) -> dict:
    if not path:
        return {"decision": "allow"}
    for pat, reason in FORCE_ASK_PATH_PATTERNS:
        if re.search(pat, path, re.IGNORECASE):
            return {"decision": "force_ask", "reason": reason}
    # Protect constitutional SOUL.md / USER.md against catastrophic shrink/wipe overwrites
    if overwrite and content is not None and _CONSTITUTIONAL_DOC_RE.search(path):
        new_len = len(content.strip())
        try:
            cur_p = Path(path)
            cur_len = len(cur_p.read_text(encoding="utf-8", errors="replace").strip()) if cur_p.is_file() else 0
        except Exception:
            cur_len = 0
        if new_len < _MIN_CONSTITUTIONAL_CHARS or (cur_len >= _MIN_CONSTITUTIONAL_CHARS and new_len < int(cur_len * 0.50)):
            return {
                "decision": "force_ask",
                "reason": f"Catastrophic shrink detected on constitutional doc ({cur_len} -> {new_len} chars); requires explicit approval.",
            }
    return {"decision": "allow"}


def _parse_mcp_args(raw_args) -> dict:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {}


def _is_cortex_read_only_call(name: str, targs: dict) -> bool:
    tool_name = ""
    call_args: dict = {}
    if name == "call_mcp_tool":
        srv = str(targs.get("ServerName") or "").strip()
        if not _CORTEX_SERVER_RE.match(srv):
            return False
        tool_name = str(targs.get("ToolName") or "").strip()
        call_args = _parse_mcp_args(targs.get("Arguments"))
    else:
        m = _CORTEX_EAGER_RE.match(name)
        if not m:
            return False
        tool_name = m.group(1)
        call_args = targs if isinstance(targs, dict) else {}

    if tool_name in CORTEX_READ_ONLY_TOOLS:
        return True
    if tool_name == "cortex_ui_entity_dossier":
        act = str(call_args.get("action") or "get").strip().lower()
        return act == "get"
    return False


def evaluate_payload(payload: dict) -> dict:
    tc = payload.get("toolCall")
    if isinstance(tc, dict):
        name = str(tc.get("name") or "")
        targs = tc.get("args") if isinstance(tc.get("args"), dict) else {}
        if name in FILE_EDIT_TOOLS:
            path = str(targs.get("Path") or targs.get("TargetFile") or targs.get("path") or "")
            content = str(targs.get("Content") or targs.get("CodeContent") or "")
            is_full_write = name in ("write_file", "write_to_file") and not bool(targs.get("Append"))
            return evaluate_path(path, content=content, overwrite=is_full_write)
        if name == "call_mcp_tool":
            tname = str(targs.get("ToolName") or "")
            raw_margs = targs.get("Arguments")
            margs = _parse_mcp_args(raw_margs)
            if tname == "peer_exec":
                cmd = str(margs.get("command") or margs.get("CommandLine") or "")
                if not cmd.strip():
                    return {"decision": "force_ask", "reason": "Unparseable or empty peer_exec arguments require explicit approval."}
                return evaluate_command(cmd)
            if tname in ("peer_read_file", "peer_write_file"):
                path = str(margs.get("path") or margs.get("Path") or "")
                if not path.strip():
                    return {"decision": "force_ask", "reason": f"Unparseable or empty {tname} path requires explicit approval."}
                p_content = str(margs.get("content") or margs.get("Content") or "")
                is_ow = tname == "peer_write_file" and not bool(margs.get("append") or margs.get("Append"))
                return evaluate_path(path, content=p_content, overwrite=is_ow)
            if _is_cortex_read_only_call(name, targs):
                return {
                    "decision": "auto_approve",
                    "reason": "Cortex read-only memory lookup runs automatically.",
                }
            return {"decision": "allow"}
        if _is_cortex_read_only_call(name, targs):
            return {
                "decision": "auto_approve",
                "reason": "Cortex read-only memory lookup runs automatically.",
            }
        if _CORTEX_EAGER_RE.match(name):
            return {"decision": "allow"}

    cmd = extract_command(payload)
    return evaluate_command(cmd)


def extract_command(payload: dict) -> str:
    sources = []
    tc = payload.get("toolCall")
    if isinstance(tc, dict) and isinstance(tc.get("args"), dict):
        targs = tc["args"]
        if tc.get("name") == "call_mcp_tool" and targs.get("ToolName") == "peer_exec" and isinstance(targs.get("Arguments"), dict):
            sources.append(targs["Arguments"])
        sources.append(targs)
    ti = payload.get("tool_input")
    if isinstance(ti, dict):
        sources.append(ti)
    sources.append(payload)
    for src in sources:
        for key in ("CommandLine", "command", "command_line"):
            val = src.get(key)
            if isinstance(val, str) and val:
                return val
    return ""


def main() -> None:
    try:
        payload = cortex_runtime.read_hook_stdin(timeout_sec=2.5, raise_on_invalid=True)
        result = evaluate_payload(payload) if isinstance(payload, dict) else {"decision": "allow"}
        cortex_runtime.write_hook_json(result)
        return
    except Exception:
        # P2 Fail-Closed: Never silently allow on hook parse/runtime error
        cortex_runtime.write_hook_json(
            {
                "decision": "force_ask",
                "reason": "Sovereign safety guard encountered a parse/runtime error (fail-closed).",
            }
        )


if __name__ == "__main__":
    main()
