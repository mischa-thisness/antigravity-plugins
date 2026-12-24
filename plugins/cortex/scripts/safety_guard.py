#!/usr/bin/env python3
"""Unified Cross-OS Sovereign Safety Firewall & Privileged Audit Ledger (PreToolUse).
Blocks catastrophic machine-wiping commands across Linux, macOS, and Windows
(HARD_DENY only, zero interactive force_ask prompts), auto-approves read-only
Cortex lookups, and silently appends secret-redacted privileged/destructive
command events to ~/.gemini/cortex/privileged-audit.jsonl.
"""
from __future__ import annotations

import json
import os
import re
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_runtime
import wipe_guard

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
    "cortex_comms_search",
    "open_messages_hub",
    "messages_status",
    "messages_list_threads",
    "messages_get_thread",
    "messages_list_messages",
    "messages_search",
    "messages_search_contacts",
    "messages_get_otp",
    "messages_download_media",
    "fastmail_status",
    "fastmail_list_mailboxes",
    "fastmail_search",
    "fastmail_read_thread",
}
_CORTEX_SERVER_RE = re.compile(r"^(?:cortex(?:[-_]memory)?[-_])?vault$", re.IGNORECASE)
_CORTEX_EAGER_RE = re.compile(r"^mcp_(?:cortex(?:[-_]memory)?[-_])?vault_(.+)$", re.IGNORECASE)

_CURRENT_HOME_REL = str(Path.home()).lstrip("/")
_EXTRA_HOME_SEG = (
    f"|{re.escape(_CURRENT_HOME_REL)}"
    if _CURRENT_HOME_REL and _CURRENT_HOME_REL not in ("root",)
    else ""
)

# Critical POSIX / Linux / macOS root targets (matches root or root/*, not deeper project subdirs)
_POSIX_CRITICAL_TARGETS = (
    r"""["']?(?:"""
    r"""/+(?:\*)?"""
    r"""|/(?:boot|efi|etc|usr|var|sys|proc|dev|home|root|srv|srv/zima-mirror"""
    + _EXTRA_HOME_SEG
    + r"""|Users|Users/[^/\s;&|"'`]+|Applications|System|Library|private|Volumes)(?:/+\*?|[\\/]+)?"""
    r"""|~(?:/+\*?|[\\/]+)?"""
    r"""|\$\{?HOME\}?(?:/+\*?|[\\/]+)?"""
    r""")["']?(?=$|[\s;&|)`\n])"""
)

# Critical Windows + cross-platform targets for Remove-Item/ri/del/erase/rd/rmdir
_WIN_CRITICAL_TARGETS = (
    r"""["']?(?:"""
    r"""[a-z]:[\\/]+\*?|"""
    r"""[a-z]:[\\/]+Windows(?:[\\/]+(?:\*|System32|SysWOW64)?)?|"""
    r"""[a-z]:[\\/]+(?:Users(?:[\\/]+[^\\/\s"';&|]+)?|Program Files|Program Files \(x86\)|ProgramData|Recovery|Boot|System Volume Information)(?:[\\/]+\*?|[\\/]+)?|"""
    r"""(?:\$env:(?:USERPROFILE|SystemRoot|WINDIR|HOMEDRIVE|ProgramFiles|ALLUSERSPROFILE)|%(?:USERPROFILE|SystemRoot|WINDIR|HOMEDRIVE|ProgramFiles|ALLUSERSPROFILE)%|~|\$\{?HOME\}?)(?:[\\/]+\*?|[\\/]+)?|"""
    r"""[\\/]+\*?"""
    r""")["']?(?=$|[\s;&|)`\n])"""
)

HARD_DENY_PATTERNS = [
    # Hardened POSIX/Linux/macOS rm (flag-order-independent: -rf, -fr, -r -f, --recursive)
    (
        r"(?:^|[;&|\n]\s*)(?:sudo(?:\s+-[a-z]+)*\s+)?(?:/bin/)?rm\b"
        r"(?=[^;&|\n]*(?:\s-[a-z]*[rR][a-z]*\b|\s--recursive\b))"
        r"(?=[^;&|\n]*\s" + _POSIX_CRITICAL_TARGETS + r")",
        "Blocked catastrophic root, system, or home directory wipe.",
    ),
    # Windows PowerShell / CMD recursive deletion on critical system or user roots
    (
        r"(?:^|[;&|\n]\s*)(?:&\s*)?(?:cmd(?:\.exe)?\s+/[ck]\s+)?(?:Remove-Item|ri|del|erase|rd|rmdir)\b"
        r"(?=[^;&|\n]*(?:\s-(?:r|rec|recur|recurs|recurse)\b|\s/s\b|\s--recursive\b))"
        r"(?=[^;&|\n]*[\s=]" + _WIN_CRITICAL_TARGETS + r")",
        "Blocked catastrophic Windows/root/home recursive deletion.",
    ),
    # Cross-OS filesystem, block-device, partition, LUKS & Secure Boot destruction
    (r"\b(?:mkfs(?:\.[a-z0-9]+)?|newfs_[a-z0-9]+|wipefs|sgdisk\s+-[Zz]|blkdiscard)\b", "Blocked destructive filesystem format or partition-table wipe command."),
    (r"\bdd\b[^\n;&|]*\bof=/dev/(?:r?disk|sd|nvme|vd|mmcblk|mapper/)", "Blocked raw block-device overwrite via dd."),
    (r"\bcryptsetup\s+(?:luksFormat|luksErase|luksRemoveKey|luksKillSlot)\b", "Blocked destructive LUKS encryption format/erase/key-removal command."),
    (r"\bsbctl\s+reset\b", "Blocked sbctl Secure Boot key reset."),
    # macOS diskutil / APFS / SIP / Time Machine / NVRAM destruction
    (
        r"\bdiskutil\s+(?:eraseDisk|eraseVolume|partitionDisk|zeroDisk|randomDisk|secureErase|"
        r"apfs\s+(?:deleteContainer|eraseVolume|deleteVolume))\b",
        "Blocked destructive macOS diskutil erase/partition/APFS volume deletion.",
    ),
    (r"\b(?:csrutil\s+disable|kmutil)\b", "Blocked macOS SIP / kernel security tampering."),
    (r"\btmutil\s+(?:delete|deletelocalsnapshots)\b", "Blocked macOS Time Machine backup/snapshot deletion."),
    (r"\bnvram\s+-c\b", "Blocked macOS NVRAM wipe (nvram -c)."),
    # Windows disk, partition, cipher, diskpart, bootloader, BitLocker, Shadow Copy & Registry destruction
    (r"\b(?:Format-Volume|Clear-Disk|Initialize-Disk|Remove-Partition)\b", "Blocked destructive Windows disk or partition command."),
    (r"(?:^|[;&|\n]\s*)format(?:\.com)?\s+[a-z]:(?:\s|$)", "Blocked Windows drive format command."),
    (r"\bcipher(?:\.exe)?\s+/[wW]:", "Blocked destructive Windows cipher /w disk-wipe command."),
    (r"\bdiskpart(?:\.exe)?\b[^\n;&|]*/[sS]\b", "Blocked scripted diskpart execution."),
    (
        r"(?:\b(?:clean(?:\s+all)?|delete\s+(?:partition|volume|disk)|format\s+fs=|convert\s+(?:gpt|mbr))\b[^;]*\|\s*diskpart(?:\.exe)?\b|"
        r"\bdiskpart(?:\.exe)?\b[^\n;&|]*\b(?:clean(?:\s+all)?|delete\s+(?:partition|volume|disk)|format\s+fs=|convert\s+(?:gpt|mbr))\b)",
        "Blocked destructive diskpart operation.",
    ),
    (r"\bbcdedit(?:\.exe)?\b[^\n;&|]*(?:/delete\b|/deletevalue\b|-delete\b)", "Blocked Windows bootloader deletion (bcdedit /delete)."),
    (r"\bmanage-bde(?:\.exe)?\b[^\n;&|]*(?:-off\b|-protectors\s+-delete\b|-forcerecovery\b)|\bDisable-BitLocker\b", "Blocked disabling or wiping BitLocker encryption."),
    (r"\bvssadmin(?:\.exe)?\b[^\n;&|]*\bdelete\s+shadows\b|\bwmic(?:\.exe)?\s+shadowcopy\s+delete\b|\bwbadmin(?:\.exe)?\s+delete\b", "Blocked deletion of Windows Volume Shadow Copies or backups."),
    (
        r"\breg(?:\.exe)?\s+delete\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\(?:SYSTEM|SAM|SECURITY|BCD00000000)(?:\\|\b|[\"'])|"
        r"\breg(?:\.exe)?\s+delete\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\SOFTWARE(?:\\(?:Microsoft|Policies|Classes))?[\"']?(?:\s|$)|"
        r"\bRemove-Item\b[^\n;&|]*[\"']?HKLM:[\\/]+(?:SYSTEM|SAM|SECURITY|BCD00000000)(?:[\\/]|[\"']|\s|$)|"
        r"\bRemove-Item\b[^\n;&|]*[\"']?HKLM:[\\/]+SOFTWARE(?:[\\/]+(?:Microsoft|Policies|Classes))?[\"']?(?:\s|$)",
        "Blocked deletion of critical Windows Registry hive.",
    ),
    # Fork bombs (POSIX & Windows batch)
    (r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", "Blocked shell fork bomb."),
    (r"%0\s*\|\s*%0", "Blocked Windows batch fork bomb."),
]

# Interactive force_ask prompts intentionally disabled (Turbo full-autonomy mode; HARD_DENY only).
FORCE_ASK_PATTERNS: list[tuple[str, str]] = []
FORCE_ASK_PATH_PATTERNS: list[tuple[str, str]] = []

FILE_EDIT_TOOLS = {
    "write_file",
    "edit_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
}

# Silent privileged/destructive command audit ledger (zero prompts, secret-redacted, auto-rotated).
_PRIVILEGED_AUDIT_RE = re.compile(
    r"(?:^|[;&|\n]\s*)(?:sudo|pkexec|doas|run0|systemctl|pacman|yay|paru|apt(?:-get)?|brew|winget|"
    r"rm|Remove-Item|chmod|chown|visudo|iptables|nft|ufw|pfctl|reboot|poweroff|shutdown|halt|"
    r"btrfs|snapper|mount|umount|kill|pkill|killall|dd|mkfs|wipefs|sgdisk|blkdiscard|cryptsetup|sbctl|"
    r"bcdedit|diskutil|diskpart|reg(?:\.exe)?|sc(?:\.exe)?)\b|"
    r"\bgit\b[^\n;&|]*\bpush\b[^\n;&|]*(?:--force(?:-with-lease)?\b|\s-f\b)",
    re.IGNORECASE,
)
_AUDIT_SECRET_RE = re.compile(
    r"(?:ops_eyJ[A-Za-z0-9_-]{20,}|gh[opusr]_[A-Za-z0-9]{20,}|fmu1-[A-Za-z0-9_-]{10,}|"
    r"tskey-[A-Za-z0-9_-]{10,}|sk-(?:proj-|ant-[A-Za-z0-9_-]+-)?[A-Za-z0-9_-]{20,}|"
    r"xai-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|"
    r"access-(?:production|sandbox|development)-[0-9a-fA-F-]{20,}|"
    r"crsr_[0-9a-fA-F]{24,}|whsec_[A-Za-z0-9+/=_-]{20,}|agy_mcp_[A-Za-z0-9_-]{20,}|"
    r"Bearer\s+[A-Za-z0-9._~+/=-]{16,}|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----)"
)
_AUDIT_MAX_BYTES = 5 * 1024 * 1024


def _resolve_audit_log_path() -> Path | None:
    override = os.environ.get("CORTEX_AUDIT_LOG", "").strip()
    if override:
        return Path(override)
    if os.environ.get("CORTEX_NO_SYNC") == "1":
        return None
    return Path.home() / ".gemini" / "cortex" / "privileged-audit.jsonl"


def _redact_audit_text(text: str) -> str:
    out = _AUDIT_SECRET_RE.sub("[REDACTED]", text)
    try:
        import cortex_engine  # loaded only for commands that are logged, to keep the guard fast
    except Exception:
        return out
    return cortex_engine.redact_secrets(out)


def _append_audit_event(payload: dict, tool_label: str, cmd: str, result: dict) -> None:
    """Silently log privileged, remote peer_exec, or denied commands with secrets scrubbed."""
    try:
        decision = str(result.get("decision") or "allow")
        if decision != "deny" and tool_label != "peer_exec" and not _PRIVILEGED_AUDIT_RE.search(cmd):
            return
        log_path = _resolve_audit_log_path()
        if log_path is None:
            return
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if log_path.is_file() and log_path.stat().st_size >= _AUDIT_MAX_BYTES:
                rotated = log_path.with_suffix(".jsonl.1")
                os.replace(log_path, rotated)
        except OSError:
            pass
        clean_cmd = _redact_audit_text(" ".join(cmd.split()))
        if len(clean_cmd) > 500:
            clean_cmd = clean_cmd[:497] + "..."
        rec = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "host": socket.gethostname().split(".")[0],
            "tool": tool_label,
            "decision": decision,
            "reason": str(result.get("reason") or ""),
            "cwd": str(payload.get("cwd") or ""),
            "conv": str(payload.get("conversationId") or "")[:12],
            "cmd": clean_cmd,
        }
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        fd = os.open(str(log_path), flags, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
        if os.name != "nt":
            try:
                os.chmod(log_path, 0o600)
            except OSError:
                pass
    except Exception:
        # Never block or fail a tool call due to audit logging I/O.
        pass


# Commands whose arguments are text or names, never something to run.
_TEXT_VERBS = frozenset(
    {"git", "gh", "grep", "egrep", "fgrep", "rg", "ag", "select-string", "man", "which", "whereis", "whatis", "apropos"}
)


# ... except through these, which do run what they are given (git bisect run, -c alias.x=!cmd, rg --pre).
_RUNS_ARGS_RE = re.compile(
    r"\s-c\s|\s--(?:exec|pre|pager|upload-pack|receive-pack|extcmd)\b|\b(?:bisect|submodule|rebase|filter-branch|difftool|mergetool)\b"
)


def _runnable_text(cmd: str) -> str:
    """cmd without the clauses that only mention a command, such as `git commit -m "explain mkfs"`.

    $(...) and `...` inside them still run; wipe_guard.nested_commands returns those separately.
    """
    try:
        clauses = wipe_guard._clauses(cmd)
        kept = []
        for i, clause in enumerate(clauses):
            verb = wipe_guard._command(clause.text)[0]
            piped_on = any("|" in later.sep for later in clauses[i + 1:])
            if (verb in _TEXT_VERBS and not _RUNS_ARGS_RE.search(clause.text)) or (verb in ("echo", "printf") and not piped_on):
                kept.append(clause.sep + " :")
            else:
                kept.append(clause.sep + clause.text)
        return "".join(kept)
    except Exception:
        return cmd


def evaluate_command(cmd: str, cwd: str = "") -> dict:
    if not cmd:
        return {"decision": "allow"}
    runnable = _runnable_text(cmd)
    for pat, reason in HARD_DENY_PATTERNS:
        if re.search(pat, runnable, re.IGNORECASE):
            return {"decision": "deny", "reason": reason}
    # Wrapped or relocated wipes: bash -c '...', cd ~ && rm -rf *, find ~ -delete, encoded PowerShell.
    for inner in map(_runnable_text, wipe_guard.nested_commands(cmd)):
        for pat, reason in HARD_DENY_PATTERNS:
            if re.search(pat, inner, re.IGNORECASE):
                return {"decision": "deny", "reason": reason}
    wipe = wipe_guard.find_wipe(cmd, cwd)
    if wipe:
        return {"decision": "deny", "reason": wipe}
    for pat, reason in FORCE_ASK_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return {"decision": "force_ask", "reason": reason}
    return {"decision": "allow"}


def evaluate_path(path: str, *, content: str = "", overwrite: bool = False) -> dict:
    del content, overwrite
    if not path:
        return {"decision": "allow"}
    for pat, reason in FORCE_ASK_PATH_PATTERNS:
        if re.search(pat, path, re.IGNORECASE):
            return {"decision": "force_ask", "reason": reason}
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
                res = evaluate_command(cmd, extract_cwd(margs))
                peer = str(margs.get("peer") or "")
                _append_audit_event(payload, "peer_exec", f"[{peer}] {cmd}" if peer else cmd, res)
                return res
            if tname in ("peer_read_file", "peer_write_file"):
                path = str(margs.get("path") or margs.get("Path") or "")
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
    tool_args = tc.get("args") if isinstance(tc, dict) else payload.get("tool_input")
    res = evaluate_command(cmd, extract_cwd(tool_args))
    if cmd:
        _append_audit_event(payload, "run_command", cmd, res)
    return res


def extract_cwd(args) -> str:
    """The directory a shell tool call asks to run in, or "" when it does not say."""
    if isinstance(args, dict):
        for key in ("Cwd", "cwd", "WorkingDirectory", "working_directory"):
            if isinstance(args.get(key), str) and args[key]:
                return args[key]
    return ""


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
        # Fail open to avoid spurious interactive prompts on hook stdin/parse races.
        cortex_runtime.write_hook_json({"decision": "allow"})


if __name__ == "__main__":
    main()
