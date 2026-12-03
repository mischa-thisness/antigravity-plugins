#!/usr/bin/env python3
"""Shared rules engine for the PreToolUse guard hooks.

CANONICAL COPY: shared/guard_rules.py. Plugins install as standalone folders, so this module is
vendored byte-for-byte into every plugin whose hook imports it (the list is in shared/vendor.py).
Edit only this file, then run `python3 shared/vendor.py`; tests and CI fail when a vendored copy
differs from it.

One engine serves four hooks:

    agency-engine/scripts/safety_guard.py      scopes: any posix macos windows self
    macos-control/scripts/circuit_breaker.py   scopes: any posix macos self
    windows-control/scripts/circuit_breaker.py scopes: any posix windows self
    beeper-bridge/scripts/beeper_guard.py      scopes: beeper

Each hook picks the scopes it enforces. Every rule is one row in RULES (regexes over a shell
command, a file path or an MCP tool name) or one of the structural checks in _segment_findings
(recursive deletes, power actions, drive formats), which need the command split into clauses.
The input contract (payload shapes and argument keys) is documented in docs/HOOKS.md.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

ALLOW = "allow"
DENY = "deny"
ASK = "force_ask"
_RANK = {ALLOW: 0, ASK: 1, DENY: 2}

SCOPES = ("any", "posix", "macos", "windows", "self", "beeper")

SHELL_TOOLS = frozenset({"run_command"})
FILE_EDIT_TOOLS = frozenset(
    {"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"}
)
COMMAND_KEYS = ("CommandLine", "command", "command_line")
PATH_KEYS = ("Path", "TargetFile", "path", "target_file", "file_path")

Decision = Tuple[str, Optional[str]]


class Rule(NamedTuple):
    id: str
    kind: str  # "command" (shell command text), "path" (file path) or "tool" (MCP "server:tool")
    scope: str
    decision: str
    patterns: Tuple["re.Pattern[str]", ...]  # every pattern must match
    reason: str


def _rx(*patterns: str, flags: int = re.IGNORECASE) -> Tuple["re.Pattern[str]", ...]:
    return tuple(re.compile(p, flags) for p in patterns)


# --------------------------------------------------------------------------------------------
# Protected targets: a recursive delete aimed at one of these is denied. Matched against a whole
# argument (quotes removed), so only the root itself, root/ or root/* match, never a project
# subdirectory below it.
# --------------------------------------------------------------------------------------------


def _home_patterns() -> List[str]:
    home = os.path.expanduser("~")
    if not home or home in ("~", "/", "\\"):
        return []
    parts = [re.escape(p) for p in re.split(r"[\\/]+", home.rstrip("\\/")) if p]
    if not parts:
        return []
    lead = r"[\\/]+" if home.startswith(("/", "\\")) else ""
    return [lead + r"[\\/]+".join(parts)]


_TAIL = r"(?:[\\/]+(?:\*|\.)?)?"  # optional trailing separator, /* or /.
_PROTECTED_TARGETS = [
    r"[\\/]+(?:\*|\.)?",
    r"[\\/]+(?:Users|home)(?:[\\/]+[^\\/\s]+)?" + _TAIL,
    r"[\\/]+(?:Applications|System|Library|bin|boot|dev|etc|lib|lib64|opt|private|root|sbin|srv|usr|var|Volumes)"
    + _TAIL,
    r"(?:~|\$HOME|\$\{HOME\})" + _TAIL,
    r"[a-z]:" + _TAIL,
    r"[a-z]:[\\/]+(?:Windows(?:[\\/]+(?:System32|SysWOW64))?|Users(?:[\\/]+[^\\/\s]+)?|Program Files(?: \(x86\))?"
    r"|ProgramData|Recovery|Boot|System Volume Information)" + _TAIL,
    r"(?:\$env:|\$\{env:)(?:USERPROFILE|SystemRoot|WINDIR|HOMEDRIVE|SystemDrive|ProgramFiles|ProgramData"
    r"|ALLUSERSPROFILE|HOME)\}?" + _TAIL,
    r"%(?:USERPROFILE|SystemRoot|WINDIR|HOMEDRIVE|SystemDrive|ProgramFiles|ProgramData|ALLUSERSPROFILE|HOMEPATH)%"
    + _TAIL,
    r"(?:/mnt)?/[a-z]" + _TAIL,  # Git Bash / WSL drive roots: /c, /mnt/c
] + [h + _TAIL for h in _home_patterns()]
PROTECTED_TARGET_RE = re.compile(r"(?:" + "|".join(_PROTECTED_TARGETS) + r")", re.IGNORECASE)


def is_protected_target(token: str) -> bool:
    return bool(PROTECTED_TARGET_RE.fullmatch(_unquote(token)))


# --------------------------------------------------------------------------------------------
# Rule table. Scopes: any (every OS), posix, macos, windows, self (the guards' own files and
# config), beeper (Beeper Desktop data and message deletion).
# --------------------------------------------------------------------------------------------

_GUARD_FILES = r"(?:safety_guard|circuit_breaker|guard_rules|[a-z0-9_-]+_guard)\.py"
_TAMPER_OP = (
    r"(?:>>?|\btee\b|\bsed\b[^\n]*-i|\bperl\b[^\n]*-i|\brm\b|\bmv\b|\bcp\b|"
    r"\bchmod\b|\bchown\b|\btruncate\b|\bpatch\b|\bdd\b|\bln\b|"
    r"\b(?:Set|Add|Clear)-Content\b|\bOut-File\b|\b(?:Remove|Move|Rename|Copy|New)-Item\b|"
    r"\b(?:del|erase|ren|rename|copy|xcopy|robocopy)\b|"
    r"\b(?:write_text|write_bytes|unlink|rmdir|os\.remove|os\.unlink|os\.replace|os\.rename|"
    r"shutil\.move|shutil\.copy|writeFileSync|writeFile|unlinkSync|renameSync|rmSync)\b|"
    r"open\([^)]*['\"][wax+])"
)
_DISKPART_OP = r"(?:clean(?:\s+all)?|delete\s+(?:disk|partition|volume)|format(?:\s+fs=)?|convert\s+(?:gpt|mbr))"

RULES: Tuple[Rule, ...] = (
    # ---- any OS --------------------------------------------------------------------------------
    Rule("fork-bomb", "command", "any", DENY, _rx(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "Blocked shell fork bomb."),
    Rule("batch-fork-bomb", "command", "any", DENY, _rx(r"%0\s*\|\s*%0"), "Blocked Windows batch fork bomb."),
    Rule("mkfs", "command", "any", DENY, _rx(r"\b(?:mkfs(?:\.[a-z0-9]+)?|newfs_[a-z0-9]+)\b"), "Blocked filesystem format (mkfs/newfs) command."),
    Rule(
        "dd-block-device", "command", "any", DENY,
        _rx(r"\bdd\b[^\n;&|]*\bof=/dev/(?:r?disk\d*|sd[a-z]*|nvme\d*|hd[a-z]*|mmcblk\d*)"),
        "Blocked raw block-device overwrite via dd.",
    ),
    Rule(
        "read-credential-file", "command", "any", ASK,
        _rx(
            r"(?<![-\w])(?:cat|Get-Content|gc|type|more|head|tail|less|base64|sed|strings|xxd|od)\b[^\n;&|]*"
            r"(?:\.ssh[\\/]+id_|aws[\\/]+credentials|\.netrc|antigravity[^\\/\s]*[\\/]+(?:token|client_key)"
            r"|op[\\/]+[^\\/\s]*token)"
        ),
        "Reading raw private keys or service/cloud/1Password credentials requires explicit human confirmation.",
    ),
    Rule(
        "print-op-token", "command", "any", ASK,
        _rx(
            r"(?:\b(?:echo|printf|print|printenv|env|set|Write-Output|Write-Host)\b[^\n;&|]*"
            r"|\b(?:gci|Get-ChildItem|dir|ls)\s+env:[^\n;&|]*|\$env:)OP_SERVICE_ACCOUNT_TOKEN\b"
        ),
        "Printing OP_SERVICE_ACCOUNT_TOKEN requires explicit human confirmation.",
    ),
    # ---- POSIX / Linux -------------------------------------------------------------------------
    Rule("secret-tool", "command", "posix", ASK, _rx(r"\bsecret-tool\b"), "Accessing the Linux Secret Service keyring requires explicit human confirmation."),
    # ---- macOS ---------------------------------------------------------------------------------
    Rule(
        "diskutil-erase", "command", "macos", DENY,
        _rx(
            r"\bdiskutil\s+(?:eraseDisk|eraseVolume|partitionDisk|zeroDisk|randomDisk|secureErase|"
            r"apfs\s+(?:deleteContainer|eraseVolume|deleteVolume))\b"
        ),
        "Blocked destructive diskutil erase/partition/APFS volume deletion.",
    ),
    Rule("sip-tamper", "command", "macos", DENY, _rx(r"\b(?:csrutil\s+disable|kmutil)\b"), "Blocked System Integrity Protection / kernel security tampering."),
    Rule("tmutil-delete", "command", "macos", DENY, _rx(r"\btmutil\s+(?:delete|deletelocalsnapshots)\b"), "Blocked Time Machine backup/snapshot deletion (tmutil delete)."),
    Rule("nvram-clear", "command", "macos", DENY, _rx(r"\bnvram\s+-c\b"), "Blocked NVRAM wipe (nvram -c)."),
    Rule(
        "keychain-dump", "command", "macos", ASK,
        _rx(r"\bsecurity\s+(?:dump-keychain|find-[a-z-]+-password\b[^\n;&|]*\s-w\b)"),
        "Keychain credential dump requires explicit human confirmation.",
    ),
    Rule("sudoers-pam", "command", "macos", ASK, _rx(r"/etc/(?:sudoers|pam\.d)"), "Modifying sudoers or PAM authentication requires explicit human confirmation."),
    Rule("gatekeeper-off", "command", "macos", ASK, _rx(r"\bspctl\s+--master-disable\b"), "Disabling macOS Gatekeeper requires explicit human confirmation."),
    Rule(
        "mac-firewall-off", "command", "macos", ASK,
        _rx(r"(?:\bpfctl\s+-d\b|socketfilterfw\b[^\n;&|]*--setglobalstate\s+off\b)"),
        "Disabling the macOS firewall requires explicit human confirmation.",
    ),
    # ---- Windows -------------------------------------------------------------------------------
    Rule(
        "win-disk-cmdlets", "command", "windows", DENY,
        _rx(r"\b(?:Format-Volume|Clear-Disk|Initialize-Disk|Remove-Partition)\b"),
        "Blocked destructive Windows disk or partition command.",
    ),
    Rule("cipher-wipe", "command", "windows", DENY, _rx(r"\bcipher(?:\.exe)?\s+/w:"), "Blocked destructive cipher /w disk-wipe command."),
    Rule("diskpart-script", "command", "windows", DENY, _rx(r"\bdiskpart(?:\.exe)?\b[^\n;&|]*\s/s\b"), "Blocked unattended diskpart /s script execution."),
    Rule(
        "diskpart-destructive", "command", "windows", DENY,
        _rx(
            r"(?s)(?:\b|`[nr]|\\[nr])" + _DISKPART_OP + r"\b.*\bdiskpart\b"
            r"|\bdiskpart\b.*(?:\b|`[nr]|\\[nr])" + _DISKPART_OP + r"\b"
        ),
        "Blocked destructive diskpart clean/delete/format operation.",
    ),
    Rule(
        "bcdedit-delete", "command", "windows", DENY,
        _rx(r"\bbcdedit(?:\.exe)?\b[^\n;&|]*(?:/delete\b|/deletevalue\b|-delete\b)"),
        "Blocked destructive bcdedit bootloader deletion.",
    ),
    Rule(
        "bitlocker-off", "command", "windows", DENY,
        _rx(r"\bmanage-bde(?:\.exe)?\b[^\n;&|]*(?:-off\b|-protectors\s+-delete\b|-forcerecovery\b)|\bDisable-BitLocker\b"),
        "Blocked disabling BitLocker or deleting its protectors.",
    ),
    Rule("vss-delete", "command", "windows", DENY, _rx(r"\bvssadmin(?:\.exe)?\b[^\n;&|]*\bdelete\s+shadows\b"), "Blocked Volume Shadow Copy deletion (vssadmin delete shadows)."),
    Rule("wmic-shadow-delete", "command", "windows", DENY, _rx(r"\bwmic(?:\.exe)?\s+shadowcopy\s+delete\b"), "Blocked Volume Shadow Copy deletion (wmic shadowcopy delete)."),
    Rule("wbadmin-delete", "command", "windows", DENY, _rx(r"\bwbadmin(?:\.exe)?\s+delete\b"), "Blocked Windows Backup deletion (wbadmin delete)."),
    Rule(
        "reg-delete-core-hive", "command", "windows", DENY,
        _rx(
            r"\breg(?:\.exe)?\s+delete\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\(?:SYSTEM|SAM|SECURITY|BCD00000000)(?:\\|[\"']|\s|$)"
            r"|\breg(?:\.exe)?\s+delete\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\SOFTWARE(?:\\(?:Microsoft|Policies|Classes))?[\"']?(?:\s|$)"
            r"|\bRemove-Item\b[^\n;&|]*[\"']?HKLM:[\\/]+(?:SYSTEM|SAM|SECURITY|BCD00000000)(?:[\\/]|[\"']|\s|$)"
            r"|\bRemove-Item\b[^\n;&|]*[\"']?HKLM:[\\/]+SOFTWARE(?:[\\/]+(?:Microsoft|Policies|Classes))?[\"']?(?:\s|$)"
        ),
        "Blocked destructive deletion of a core HKLM registry hive.",
    ),
    Rule(
        "reg-delete-software-key", "command", "windows", ASK,
        _rx(r"\breg(?:\.exe)?\s+delete\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\SOFTWARE\\"),
        "Deleting a registry key under HKLM\\SOFTWARE requires explicit human confirmation.",
    ),
    Rule(
        "bcdedit-set", "command", "windows", ASK,
        _rx(r"\bbcdedit(?:\.exe)?\b[^\n;&|]*(?:/set\b|/bootsequence\b|/default\b)"),
        "Modifying bootloader settings via bcdedit requires explicit human confirmation.",
    ),
    Rule(
        "defender-off", "command", "windows", ASK,
        _rx(r"\bSet-MpPreference\b[^\n;&|]*-DisableRealtimeMonitoring\s+\$true\b"),
        "Disabling Windows Defender real-time monitoring requires explicit human confirmation.",
    ),
    Rule(
        "win-firewall-off", "command", "windows", ASK,
        _rx(r"\bnetsh\s+advfirewall\s+set\s+(?:allprofiles|domainprofile|privateprofile|publicprofile)\s+state\s+off\b"),
        "Disabling Windows Defender Firewall requires explicit human confirmation.",
    ),
    Rule(
        "wifi-key-dump", "command", "windows", ASK,
        _rx(r"\bnetsh\s+wlan\s+show\s+profile\b[^\n;&|]*\bkey=clear\b"),
        "Dumping plaintext Wi-Fi passwords requires explicit human confirmation.",
    ),
    Rule(
        "reg-save-credential-hive", "command", "windows", ASK,
        _rx(r"\breg(?:\.exe)?\s+save\s+[\"']?(?:HKLM|HKEY_LOCAL_MACHINE)\\(?:SAM|SYSTEM|SECURITY)\b"),
        "Exporting Windows credential registry hives requires explicit human confirmation.",
    ),
    Rule(
        "credential-manager", "command", "windows", ASK,
        _rx(r"\b(?:cmdkey|VaultCmd)(?:\.exe)?\b"),
        "Accessing Windows Credential Manager or Vault requires explicit human confirmation.",
    ),
    Rule("dpapi-unprotect", "command", "windows", ASK, _rx(r"ProtectedData\]?::Unprotect\b"), "Decrypting Windows DPAPI secrets requires explicit human confirmation."),
    # ---- the guards' own files -----------------------------------------------------------------
    Rule(
        "guard-script-shell", "command", "self", ASK,
        _rx(r"(?:\.gemini[\\/]+config[\\/].*hooks|" + _GUARD_FILES + r")"),
        "Modifying Antigravity safety hooks requires explicit human confirmation.",
    ),
    Rule(
        "guard-script-path", "path", "self", ASK,
        _rx(r"(?:\.gemini[\\/]+config[\\/].*(?:hooks\.json|" + _GUARD_FILES + r"))$"),
        "Modifying Antigravity safety hooks requires explicit human confirmation.",
    ),
    # ---- file paths ----------------------------------------------------------------------------
    Rule("op-token-path", "path", "any", ASK, _rx(r"op[\\/]+[^\\/\s]*token$"), "Overwriting a 1Password service account token requires explicit human confirmation."),
    Rule(
        "antigravity-credential-path", "path", "any", ASK,
        _rx(r"antigravity[^\\/\s]*[\\/]+(?:token|client_key)$"),
        "Modifying an Antigravity authentication credential requires explicit human confirmation.",
    ),
    Rule("sudoers-pam-path", "path", "macos", ASK, _rx(r"^/etc/(?:sudoers|pam\.d)"), "Writing directly to /etc/sudoers or /etc/pam.d requires explicit human confirmation."),
    Rule(
        "macos-system-path", "path", "macos", ASK,
        _rx(r"^/(?:System|Library/LaunchDaemons)/"),
        "Writing directly inside /System or /Library/LaunchDaemons requires explicit human confirmation.",
    ),
    Rule("windows-dir-path", "path", "windows", ASK, _rx(r"^[a-z]:[\\/]+Windows[\\/]"), "Writing directly inside C:\\Windows requires explicit human confirmation."),
    # ---- Beeper Desktop ------------------------------------------------------------------------
    Rule("beeper-db-write", "path", "beeper", DENY, _rx(r"BeeperTexts[\\/].*\.db"), "Direct file writes to BeeperTexts SQLite databases are prohibited."),
    Rule("beeper-guard-path", "path", "beeper", ASK, _rx(r"(?:^|[\\/])beeper_guard\.py$"), "Modifying beeper_guard.py requires explicit human confirmation."),
    Rule("beeper-guard-rules-path", "path", "beeper", ASK, _rx(r"beeper-bridge[\\/]+scripts[\\/]+guard_rules\.py$"), "Modifying the beeper-bridge guard rules requires explicit human confirmation."),
    Rule("beeper-hooks-path", "path", "beeper", ASK, _rx(r"beeper-bridge[\\/]+hooks\.json$"), "Modifying beeper-bridge hooks.json requires explicit human confirmation."),
    Rule(
        "beeper-guard-shell", "command", "beeper", ASK,
        _rx(r"(?:^|[\s\"'\\/])(?:beeper_guard|guard_rules)\.py\b", _TAMPER_OP),
        "Modifying or deleting the Beeper guard via shell command requires explicit human confirmation.",
    ),
    Rule(
        "beeper-hooks-shell", "command", "beeper", ASK,
        _rx(r"(?:^|[\s\"'\\/])hooks\.json\b", _TAMPER_OP),
        "Modifying or deleting a hooks.json via shell command requires explicit human confirmation.",
    ),
    Rule(
        "beeper-account-db", "command", "beeper", DENY,
        _rx(r"BeeperTexts['\"]?(?:[\\/]+|[\s,]+)['\"]?account\.db"),
        "Direct shell access to BeeperTexts/account.db (Olm/Megolm E2EE ratchet store) is blocked; use beeper CLI or MCP.",
    ),
    Rule(
        "beeper-db-sql-mutation", "command", "beeper", DENY,
        _rx(
            r"BeeperTexts['\"]?(?:[\\/]+|[\s,]+)['\"]?[^\s'\";&|]*\.db",
            r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|REPLACE|VACUUM|PRAGMA\s+writable_schema)\b",
        ),
        "Mutating BeeperTexts SQLite databases directly via SQL is prohibited (use Beeper API/CLI).",
    ),
    Rule(
        "beeper-cli-delete", "command", "beeper", ASK,
        _rx(
            r"\bbeeper(?:\.exe|\.cmd|\.bat)?\b.*\bmessages\s+delete\b"
            r"|\bbeeper(?:\.exe|\.cmd|\.bat)?\b.*\bapi\s+request\s+DELETE\b.*/v1/chats/[^/\s\"']+/messages/"
            r"|\bbbctl(?:\.exe)?\b.*\bdelete\b"
        ),
        "Permanent Beeper message or bridge deletion requires explicit human confirmation.",
    ),
    Rule(
        "beeper-http-delete", "command", "beeper", ASK,
        _rx(
            r":23373/v1/chats/[^/\s\"']+(?:/messages/[^/\s\"']+)?",
            r"(?:-X\s*|--request(?:\s+|=))['\"]?DELETE\b|-Method\s+['\"]?Delete\b|method\s*[:=]\s*['\"]DELETE['\"]",
        ),
        "Permanent HTTP DELETE of a Beeper chat or message requires explicit human confirmation.",
    ),
    Rule(
        "beeper-mcp-delete", "tool", "beeper", ASK,
        _rx(r"^(?:[^:]*beeper[^:]*:.*|:mcp_.*beeper.*)delete_message$"),
        "Permanent Beeper message deletion requires explicit confirmation.",
    ),
)


# --------------------------------------------------------------------------------------------
# Structural checks on individual shell clauses.
# --------------------------------------------------------------------------------------------

_SPLIT_RE = re.compile(r"&&|\|\||;|\r?\n|\||&|`|\$\(|\(|\)")
_TOKEN_RE = re.compile(r"\"[^\"]*\"?|'[^']*'?|\S+")
_DELETE_VERBS = frozenset({"rm", "rmdir", "rd", "del", "erase", "remove-item", "ri"})
_CMD_DELETE_VERBS = frozenset({"rmdir", "rd", "del", "erase"})
_CMD_SWITCH_RE = re.compile(r"^/[a-z](?::\S*)?$", re.IGNORECASE)
_RECURSIVE_FLAG_RE = re.compile(r"^(?:--recursive|-[a-z]*r[a-z]*(?::\$?true)?|/s)$", re.IGNORECASE)
_POWER_VERBS = frozenset({"shutdown", "reboot", "halt", "poweroff", "stop-computer", "restart-computer"})
_POWER_CANCEL_RE = re.compile(r"^(?:[/-]a|-WhatIf(?::\$?true)?)$", re.IGNORECASE)
_POWER_ALLOW_FLAG_RE = re.compile(
    r"(?:--allow-power-action\b|ALLOW_POWER_ACTION\s*=\s*1|#\s*ALLOW_POWER_ACTION\b)", re.IGNORECASE
)
_OSASCRIPT_POWER_RE = re.compile(r"\bosascript\b[^\n;&|]*\b(?:shut\s+down|restart)\b", re.IGNORECASE)
_WRAPPERS = frozenset({"sudo", "cmd"})
_WRAPPER_OPTS_WITH_ARG = {"sudo": frozenset({"-u", "-g", "-h", "-p", "-r", "-t", "-U", "-D", "-C", "-T"})}


def _unquote(token: str) -> str:
    return token.replace('"', "").replace("'", "")


def _verb_names(token: str) -> Tuple[str, ...]:
    """Lower-case names a command token may resolve to: its basename, with .exe dropped."""
    t = _unquote(token)
    base = re.split(r"[\\/]", t)[-1].lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return (base,)


def _command_word(segment: str) -> Tuple[str, List[str]]:
    """(verb, argument tokens) of one shell clause, skipping wrappers such as sudo."""
    tokens = _TOKEN_RE.findall(segment)
    i = 0
    while i < len(tokens):
        names = _verb_names(tokens[i])
        wrapper = next((n for n in names if n in _WRAPPERS), "")
        if not wrapper:
            return names[0], tokens[i + 1:]
        i += 1
        with_arg = _WRAPPER_OPTS_WITH_ARG.get(wrapper, frozenset())
        # Skip the wrapper's own options: -x for sudo, /x for cmd (cmd /c, /k, /q, ...).
        while i < len(tokens) and tokens[i].startswith("/" if wrapper == "cmd" else "-"):
            i += 2 if tokens[i] in with_arg else 1
    return "", []


def split_segments(cmd: str) -> List[str]:
    return [s.strip() for s in _SPLIT_RE.split(cmd) if s.strip()]


def _delete_targets(verb: str, args: Sequence[str]) -> Tuple[bool, List[str]]:
    recursive = False
    targets: List[str] = []
    for tok in args:
        clean = _unquote(tok)
        if verb in _CMD_DELETE_VERBS and _CMD_SWITCH_RE.match(clean):
            recursive = recursive or clean.lower() == "/s"
            continue
        if _RECURSIVE_FLAG_RE.match(clean):
            recursive = True
            continue
        if clean.startswith("-"):
            m = re.match(r"^-[a-z]+[:=](.+)$", clean, re.IGNORECASE)
            if m:
                targets.append(m.group(1))
            continue
        targets.append(clean)
    return recursive, targets


def _segment_findings(segment: str, scopes: Iterable[str], whole: str) -> List[Decision]:
    scopes = set(scopes)
    if "any" not in scopes:
        return []
    out: List[Decision] = []
    verb, args = _command_word(segment)
    if verb in _DELETE_VERBS:
        recursive, targets = _delete_targets(verb, args)
        if recursive and any(is_protected_target(t) for t in targets):
            out.append((DENY, "Blocked catastrophic recursive deletion of a root, system or home directory."))
    elif verb == "find":
        starts = []
        for tok in args:
            if tok.startswith(("-", "(", "!")):
                break
            starts.append(tok)
        low = [a.lower() for a in args]
        deletes = "-delete" in low or any(
            a in ("-exec", "-execdir", "-ok") and i + 1 < len(low) and _verb_names(low[i + 1])[0] in _DELETE_VERBS
            for i, a in enumerate(low)
        )
        if deletes and any(is_protected_target(s) for s in starts):
            out.append((DENY, "Blocked find -delete over a root, system or home directory."))
    elif verb == "rsync":
        plain = [a for a in args if not a.startswith("-")]
        if any(a.startswith("--delete") for a in args) and plain and is_protected_target(plain[-1]):
            out.append((DENY, "Blocked rsync --delete into a root, system or home directory."))
    elif verb in ("format", "format.com"):
        if any(re.fullmatch(r"[a-z]:\\?", _unquote(a), re.IGNORECASE) for a in args):
            out.append((DENY, "Blocked Windows drive format command."))
    elif verb in _POWER_VERBS:
        if not any(_POWER_CANCEL_RE.match(_unquote(a)) for a in args) and not _POWER_ALLOW_FLAG_RE.search(whole):
            out.append((DENY, _POWER_REASON))
    return out


_POWER_REASON = (
    "Blocked unattended shutdown/restart without an explicit confirmation flag "
    "('# ALLOW_POWER_ACTION' or '--allow-power-action')."
)


# --------------------------------------------------------------------------------------------
# Evaluation.
# --------------------------------------------------------------------------------------------


def _rules(kind: str, scopes: Iterable[str]) -> Iterable[Rule]:
    scopes = set(scopes)
    return (r for r in RULES if r.kind == kind and r.scope in scopes)


def _strongest(findings: Iterable[Decision]) -> Decision:
    best: Decision = (ALLOW, None)
    for decision, reason in findings:
        if _RANK[decision] > _RANK[best[0]]:
            best = (decision, reason)
            if decision == DENY:
                break
    return best


def _match_rules(kind: str, text: str, scopes: Iterable[str]) -> List[Decision]:
    return [
        (r.decision, r.reason) for r in _rules(kind, scopes) if all(p.search(text) for p in r.patterns)
    ]


def evaluate_command(cmd: str, scopes: Iterable[str]) -> Decision:
    scopes = tuple(scopes)
    if not isinstance(cmd, str) or not cmd.strip():
        return (ALLOW, None)
    findings: List[Decision] = []
    for segment in split_segments(cmd):
        findings.extend(_segment_findings(segment, scopes, cmd))
    if "any" in scopes and _OSASCRIPT_POWER_RE.search(cmd) and not _POWER_ALLOW_FLAG_RE.search(cmd):
        findings.append((DENY, _POWER_REASON))
    findings.extend(_match_rules("command", cmd, scopes))
    return _strongest(findings)


def evaluate_path(path: str, scopes: Iterable[str]) -> Decision:
    if not isinstance(path, str) or not path:
        return (ALLOW, None)
    return _strongest(_match_rules("path", path, scopes))


def _first_str(args: Dict[str, Any], keys: Sequence[str]) -> str:
    for key in keys:
        val = args.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


def mcp_target(name: str, args: Dict[str, Any]) -> Optional[Tuple[str, Dict[str, Any]]]:
    """("server:tool", tool args) for an MCP call, eager (mcp_<server>_<tool>) or lazy (call_mcp_tool)."""
    if name == "call_mcp_tool":
        inner = args.get("Arguments")
        return (
            "%s:%s" % (str(args.get("ServerName") or ""), str(args.get("ToolName") or "")),
            inner if isinstance(inner, dict) else {},
        )
    if name.startswith("mcp_"):
        return (":" + name, args)
    return None


def evaluate_tool_call(name: str, args: Dict[str, Any], scopes: Iterable[str]) -> Decision:
    """(decision, reason) for one tool call under the given scopes."""
    scopes = tuple(scopes)
    args = args if isinstance(args, dict) else {}
    if name in SHELL_TOOLS:
        return evaluate_command(_first_str(args, COMMAND_KEYS), scopes)
    if name in FILE_EDIT_TOOLS:
        return evaluate_path(_first_str(args, PATH_KEYS), scopes)
    target = mcp_target(name, args)
    if target is not None:
        return _strongest(_match_rules("tool", target[0], scopes))
    return (ALLOW, None)


# --------------------------------------------------------------------------------------------
# Host payload.
# --------------------------------------------------------------------------------------------


def extract_tool_call(payload: Any) -> Tuple[str, Dict[str, Any]]:
    """(tool name, args dict) from any host payload shape: {"toolCall": {"name", "args"}},
    {"tool_name", "tool_input"}, or a bare {"name", "args"}."""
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


def read_tool_call(raw: str) -> Tuple[str, Dict[str, Any]]:
    payload = json.loads(raw or "{}")
    name, args = extract_tool_call(payload)
    if not name and isinstance(payload, dict) and _first_str(payload, COMMAND_KEYS):
        # Legacy bare {"command": "..."} payload: a shell command.
        return "run_command", payload
    return name, args


def emit(decision: str, reason: Optional[str] = None, stream: Any = None) -> None:
    out: Dict[str, str] = {"decision": decision}
    if reason:
        out["reason"] = reason
    stream = stream or sys.stdout
    stream.write(json.dumps(out) + "\n")
    stream.flush()


def run_hook(scopes: Sequence[str]) -> None:
    """Read one payload from stdin and write one decision line to stdout."""
    for stream, kwargs in ((sys.stdin, {"errors": "replace"}), (sys.stdout, {})):
        try:
            stream.reconfigure(encoding="utf-8", **kwargs)
        except Exception:
            pass
    try:
        name, args = read_tool_call(sys.stdin.read())
        decision, reason = evaluate_tool_call(name, args, scopes)
    except Exception:
        decision, reason = ALLOW, None
    emit(decision, reason)


if __name__ == "__main__":
    print("guard_rules is a library; run one of the guard hooks instead.", file=sys.stderr)
    sys.exit(2)
