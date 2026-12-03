#!/usr/bin/env python3
"""Shared rules engine for the PreToolUse guard hooks.

CANONICAL COPY: shared/guard_rules.py. Plugins install as standalone folders, so this module is
vendored byte-for-byte into every plugin whose hook imports it (the list is in shared/vendor.py).
Edit only this file, then run `python3 shared/vendor.py`; tests and CI fail when a vendored copy
differs from it.

One engine serves four hooks:

    agency-engine/scripts/safety_guard.py      scopes: any posix macos windows self mcp
    macos-control/scripts/circuit_breaker.py   scopes: any posix macos self mcp
    windows-control/scripts/circuit_breaker.py scopes: any posix windows self mcp
    beeper-bridge/scripts/beeper_guard.py      scopes: beeper self

Each hook picks the scopes it enforces. Every rule is one row in RULES (regexes over a shell
command, a file path or an MCP tool name) or one of the structural checks in _segment_findings
(recursive deletes, power actions, drive formats), which need the command split into clauses.
Commands handed to another interpreter (bash -c, powershell -Command / -EncodedCommand, cmd /c,
eval, `echo ... | sh`) are unwrapped and checked as well. The input contract (payload shapes and
argument keys) is documented in docs/HOOKS.md.

These are best-effort guardrails, not a sandbox: a determined or obfuscated command can still get
past regexes. They fail closed (an unreadable payload or an internal error is a deny).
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

SCOPES = ("any", "posix", "macos", "windows", "self", "mcp", "beeper")

SHELL_TOOLS = frozenset({"run_command"})
FILE_EDIT_TOOLS = frozenset(
    {"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"}
)
COMMAND_KEYS = ("CommandLine", "command", "command_line")
PATH_KEYS = ("Path", "TargetFile", "path", "target_file", "file_path")
CWD_KEYS = ("Cwd", "cwd", "WorkingDirectory", "working_directory")

Decision = Tuple[str, Optional[str]]


# Decisions of "tool" rules that check one argument of the MCP call as a shell command or a path.
INSPECT_COMMAND = "inspect-command"
INSPECT_PATH = "inspect-path"


class Rule(NamedTuple):
    id: str
    kind: str  # "command" (shell command text), "path" (file path) or "tool" (MCP "server:tool")
    scope: str
    decision: str  # allow | deny | force_ask, or INSPECT_COMMAND / INSPECT_PATH for "tool" rules
    patterns: Tuple["re.Pattern[str]", ...]  # every pattern must match
    reason: str
    inspect: Tuple[str, ...] = ()  # "tool" rules: argument keys holding the command or path to check
    when: Tuple[Tuple[str, str, str], ...] = ()  # "tool" rules: (argument, full-match regex, default)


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
    # ~, ~user, $HOME, ${HOME}, ${HOME:?}, ${HOME:-x}, and the same for $USERPROFILE (Git Bash).
    r"(?:~[a-z0-9_.-]*|\$(?:HOME|USERPROFILE)|\$\{(?:HOME|USERPROFILE)(?::?[-=?+][^}]*)?\})" + _TAIL,
    r"[a-z]:" + _TAIL,
    r"[a-z]:[\\/]+(?:Windows(?:[\\/]+(?:System32|SysWOW64))?|Users(?:[\\/]+[^\\/\s]+)?|Program Files(?: \(x86\))?"
    r"|ProgramData|Recovery|Boot|System Volume Information)" + _TAIL,
    r"(?:\$env:|\$\{env:)(?:USERPROFILE|SystemRoot|WINDIR|HOMEDRIVE|SystemDrive|ProgramFiles|ProgramData"
    r"|ALLUSERSPROFILE|HOME)\}?" + _TAIL,
    r"%(?:USERPROFILE|SystemRoot|WINDIR|HOMEDRIVE|SystemDrive|ProgramFiles|ProgramData|ALLUSERSPROFILE|HOMEPATH)%"
    + _TAIL,
    r"(?:/mnt)?/[a-z]" + _TAIL,  # Git Bash / WSL drive roots: /c, /mnt/c
    r"(?:/mnt)?/[a-z]/+(?:Windows(?:/+(?:System32|SysWOW64))?|Users(?:/+[^/\s]+)?|Program Files(?: \(x86\))?|ProgramData)"
    + _TAIL,
] + [h + _TAIL for h in _home_patterns()]
PROTECTED_TARGET_RE = re.compile(r"(?:" + "|".join(_PROTECTED_TARGETS) + r")", re.IGNORECASE)


def is_protected_target(token: str) -> bool:
    return bool(PROTECTED_TARGET_RE.fullmatch(_unquote(token)))


# The current directory and its contents (`.`, `./`, `*`, `./*`, `.*`): protected when the clause runs
# in a protected directory (after `cd ~`, or with a tool-call Cwd of `/`, `~` or `C:\`).
_HERE_RE = re.compile(r"(?:\.[\\/]*|\.?[\\/]*\*|\.\*)")
_CD_VERBS = frozenset({"cd", "chdir", "pushd", "set-location", "sl", "push-location"})


def _is_target(token: str, here_protected: bool) -> bool:
    return is_protected_target(token) or (here_protected and bool(_HERE_RE.fullmatch(_unquote(token))))


# --------------------------------------------------------------------------------------------
# Rule table. Scopes: any (every OS), posix, macos, windows, self (the guards' own files and
# config), mcp (MCP tools that execute commands, write files or change remote state), beeper
# (Beeper Desktop data and message deletion).
# --------------------------------------------------------------------------------------------

# The guards' own scripts: the unambiguous names anywhere, the generic ones (circuit_breaker.py,
# *_guard.py) only inside an installed plugin or one of the guard plugins, so a project's own
# auth_guard.py or circuit_breaker.py is not mistaken for one. The lookbehinds pin matches to the
# start of a name, keeping long inputs linear.
_GUARD_FILES = (
    r"(?:(?<![a-z0-9_-])(?:safety_guard|guard_rules|beeper_guard)\.py"
    r"|(?:\.gemini[\\/]+config|agency-engine|beeper-bridge|macos-control|windows-control)[\\/]"
    r"[^\s\"';&|]*?(?<![a-z0-9_-])(?:circuit_breaker|[a-z0-9_-]+_guard)\.py)"
)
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
        _rx(r"(?:(?:^|[\\/])hooks\.json|" + _GUARD_FILES + r")$"),
        "Modifying Antigravity safety hooks requires explicit human confirmation.",
    ),
    Rule(
        "agy-config-path", "path", "self", ASK,
        _rx(r"\.gemini[\\/]+config[\\/]+(?:config\.json|mcp_config\.json|plugins[\\/])"),
        "Changing Antigravity's plugin configuration or installed plugins requires explicit human confirmation.",
    ),
    Rule(
        "hooks-json-shell", "command", "self", ASK,
        _rx(r"(?:^|[\s\"'\\/])hooks\.json\b", _TAMPER_OP),
        "Modifying or deleting a hooks.json via shell command requires explicit human confirmation.",
    ),
    Rule(
        "agy-config-shell", "command", "self", ASK,
        _rx(r"\.gemini[\\/]+config[\\/]+(?:config\.json|mcp_config\.json|plugins\b)", _TAMPER_OP),
        "Changing Antigravity's plugin configuration or installed plugins requires explicit human confirmation.",
    ),
    Rule(
        "webhook-host-approve", "command", "self", ASK,
        _rx(r"\bagy[-_]bridge(?:\.py)?\b[^\n;&|]*\bwebhook-set\b"),
        "Adding a webhook destination host to the allowlist requires explicit human confirmation.",
    ),
    Rule(
        "webhook-config-path", "path", "self", ASK,
        _rx(r"antigravity-bridge[\\/]+webhooks\.json$"),
        "Changing the webhook routines or their host allowlist requires explicit human confirmation.",
    ),
    Rule(
        "plugin-uninstall-shell", "command", "self", ASK,
        _rx(r"\binstall\.py\b[^\n;&|]*\buninstall\b"),
        "Uninstalling plugins (which can remove safety hooks) requires explicit human confirmation.",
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
    # ---- MCP tools that execute, write or change remote state ----------------------------------
    Rule(
        "mcp-exec", "tool", "mcp", INSPECT_COMMAND,
        _rx(r"(?:^|[:_])(?:peer_exec|pixel_adb_shell|pixel_termux_exec)$"),
        "", inspect=COMMAND_KEYS,
    ),
    Rule("mcp-peer-write", "tool", "mcp", INSPECT_PATH, _rx(r"(?:^|[:_])peer_write_file$"), "", inspect=PATH_KEYS),
    Rule(
        "mcp-agent-run", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])life_agent_(?:run|batch)$"),
        "Starting an autonomous Life OS agent run requires explicit human confirmation.",
    ),
    Rule(
        "mcp-plugins-uninstall", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])plugins_uninstall$"),
        "Uninstalling plugins (which can remove safety hooks) requires explicit human confirmation.",
        when=(("dry_run", r"(?!true$).*", "false"),),  # the manager uses bool(): only true is a dry run
    ),
    Rule(
        "mcp-sms-send", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])pixel_sms_send$"),
        "Sending an SMS from the phone requires explicit human confirmation.",
    ),
    Rule(
        "mcp-file-send-offhost", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])pixel_file_transfer$"),
        "Sending a local file to another device over Taildrop or LocalSend requires explicit human confirmation.",
        when=(("method", r"taildrop|localsend", ""),),
    ),
    Rule(
        "mcp-webhook-config", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])grokbot_configure_webhook$"),
        "Registering or changing a webhook destination requires explicit human confirmation.",
    ),
    Rule(
        "ts-device-change", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])ts_(?:device_delete|device_update|dns_update)$"),
        "Changing or deleting Tailscale devices or DNS requires explicit human confirmation.",
    ),
    Rule(
        "ts-acl-apply", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])ts_acl_validate_or_set$"),
        "Applying a Tailscale ACL policy requires explicit human confirmation.",
        when=(("validate_only", r"false|0|no", "true"),),
    ),
    Rule(
        "ts-keys-change", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])ts_keys_manage$"),
        "Creating or deleting Tailscale keys requires explicit human confirmation.",
        when=(("action", r"create_auth_key|delete", "list"),),
    ),
    Rule(
        "ts-settings-change", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])ts_tailnet_settings$"),
        "Changing tailnet settings requires explicit human confirmation.",
        when=(("action", r"update_settings", "get_settings"),),
    ),
    Rule(
        "ts-api-write", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])ts_api_raw$"),
        "A raw Tailscale API call that changes state requires explicit human confirmation.",
        when=(("method", r"(?!get$).+", "GET"),),
    ),
    Rule(
        "ts-local-change", "tool", "mcp", ASK,
        _rx(r"(?:^|[:_])ts_local_control$"),
        "Taking Tailscale down or changing its routing, preferences or file transfers requires explicit human confirmation.",
        when=(("action", r"down|set_exit_node|set_prefs|file_send", ""),),
    ),
    # ---- Beeper Desktop ------------------------------------------------------------------------
    Rule("beeper-db-write", "path", "beeper", DENY, _rx(r"BeeperTexts[\\/].*\.db"), "Direct file writes to BeeperTexts SQLite databases are prohibited."),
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
        _rx(r"\bbeeper(?:\.exe|\.cmd|\.bat)?\b", r"\bmessages\s+delete\b"),
        "Permanent Beeper message deletion requires explicit human confirmation.",
    ),
    Rule(
        "beeper-cli-api-delete", "command", "beeper", ASK,
        _rx(r"\bbeeper(?:\.exe|\.cmd|\.bat)?\b", r"\bapi\s+request\s+DELETE\b[^\n]*/v1/chats/[^/\s\"']+/messages/"),
        "Permanent Beeper message deletion requires explicit human confirmation.",
    ),
    Rule(
        "bbctl-delete", "command", "beeper", ASK,
        _rx(r"\bbbctl(?:\.exe)?\b", r"\bdelete\b"),
        "Permanent Beeper bridge deletion requires explicit human confirmation.",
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
    Rule(
        "beeper-mcp-file-send", "tool", "beeper", ASK,
        _rx(r"^(?:[^:]*beeper[^:]*:.*|:mcp_.*beeper.*)(?:send_message|stage_draft)$"),
        "Sending or attaching a local file through Beeper requires explicit human confirmation.",
        when=(("filePath", r"(?s).*\S.*", ""),),
    ),
)


# --------------------------------------------------------------------------------------------
# Structural checks on individual shell clauses.
# --------------------------------------------------------------------------------------------

_SPLIT_RE = re.compile(r"(&&|\|\||;|\r?\n|\||&|`|\$\(|\(|\))")
_TOKEN_RE = re.compile(r"(?:\"[^\"]*\"?|'[^']*'?|[^\s\"'])+")  # a shell word: "r""m" is one token
_IFS_RE = re.compile(r"\$\{IFS\}|\$IFS\b")
_DELETE_VERBS = frozenset({"rm", "rmdir", "rd", "del", "erase", "remove-item", "ri"})
_CMD_DELETE_VERBS = frozenset({"rmdir", "rd", "del", "erase"})
_CMD_SWITCH_RE = re.compile(r"^/[a-z](?::\S*)?$", re.IGNORECASE)
_RECURSIVE_FLAG_RE = re.compile(r"^(?:--recursive|-[a-z]*r[a-z]*(?::\$?true)?|/s)$", re.IGNORECASE)
_POWER_VERBS = frozenset({"shutdown", "reboot", "halt", "poweroff", "stop-computer", "restart-computer"})
# Arguments that make a power command harmless: abort a pending shutdown, or a PowerShell dry run.
_POWER_NOOP_RE = re.compile(r"^(?:[/-]a|-WhatIf(?::\$?true)?)$", re.IGNORECASE)
_OSASCRIPT_POWER_RE = re.compile(r"\bosascript\b[^\n;&|]*\b(?:shut\s+down|restart)\b", re.IGNORECASE)
_POWER_REASON = "Shutting down or restarting the machine requires explicit human confirmation."

# Prefix commands that run the rest of the clause as a command of its own, with the options that
# take a separate argument. `\rm`, `command rm`, `sudo -u x rm`, `env A=1 nohup rm` all resolve to rm.
_WRAPPER_OPTS_WITH_ARG: Dict[str, frozenset] = {
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-r", "-t", "-U", "-D", "-C", "-T"}),
    "doas": frozenset({"-u", "-C"}),
    "run0": frozenset({"-u", "--user", "-D"}),
    "pkexec": frozenset({"--user"}),
    "env": frozenset({"-u", "-C", "--unset", "--chdir"}),
    "nice": frozenset({"-n"}),
    "ionice": frozenset({"-c", "-n", "-p"}),
    "xargs": frozenset({"-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "wsl": frozenset({"-d", "-u", "--distribution", "--user", "--cd"}),
}
_WRAPPERS = frozenset(_WRAPPER_OPTS_WITH_ARG) | frozenset(
    {"command", "builtin", "exec", "nohup", "time", "caffeinate", "busybox", "call",
     "then", "do", "else", "elif", "if", "while", "until", "!", "{"}
)
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_DURATION_RE = re.compile(r"^\d+(?:\.\d+)?[smhd]?$")
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "ash", "su"})
_POWERSHELLS = frozenset({"powershell", "pwsh", "powershell_ise"})
_EVALS = frozenset({"eval", "iex", "invoke-expression"})
_PS_ENCODED_RE = re.compile(r"^[-/]e(?:c|n(?:c\w*)?)?$", re.IGNORECASE)
_PS_COMMAND_RE = re.compile(r"^[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?$", re.IGNORECASE)
_PS_FILE_RE = re.compile(r"^[-/](?:f|file)$", re.IGNORECASE)
_PS_OPTS_WITH_ARG_RE = re.compile(
    r"^[-/](?:ExecutionPolicy|ep|ex|WindowStyle|w|InputFormat|if|OutputFormat|of|ConfigurationName|config"
    r"|WorkingDirectory|wd|Version|v|PSConsoleFile|CustomPipeName|SettingsFile|settings)$",
    re.IGNORECASE,
)
_MAX_DEPTH = 4
_UNREADABLE = object()


class _Tok(NamedTuple):
    text: str
    start: int


def _unquote(token: str) -> str:
    return token.replace('"', "").replace("'", "")


def _strip_outer_quotes(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    if text[:1] in ("'", '"'):
        return text[1:]
    return text


def _verb_names(token: str) -> Tuple[str, ...]:
    """Lower-case names a command token may resolve to.

    The basename (so /bin/rm, C:\\...\\rm.exe and \\rm are rm) and the token with every backslash,
    quote and cmd caret removed (so r\\m, r''m and r^d are rm / rd), each with .exe dropped.
    """
    t = _unquote(token).lstrip("(").replace("^", "")
    names = []
    for cand in (re.split(r"[\\/]", t)[-1], t.replace("\\", "")):
        cand = cand.lower()
        if cand.endswith(".exe"):
            cand = cand[:-4]
        if cand and cand not in names:
            names.append(cand)
    return tuple(names) or ("",)


def _tokens(segment: str) -> List[_Tok]:
    return [_Tok(m.group(0), m.start()) for m in _TOKEN_RE.finditer(segment)]


def _command_word(segment: str) -> Tuple[str, List[_Tok]]:
    """(verb, argument tokens) of one shell clause, after skipping wrappers such as sudo and env."""
    toks = _tokens(segment)
    i = 0
    wrapper = ""
    while i < len(toks):
        names = _verb_names(toks[i].text)
        if _ASSIGNMENT_RE.match(toks[i].text) or (wrapper == "timeout" and _DURATION_RE.match(toks[i].text)):
            i += 1
            continue
        found = next((n for n in names if n in _WRAPPERS), "")
        if not found:
            verb = next((n for n in names if n in _KNOWN_VERBS), names[0])
            return verb, toks[i + 1:]
        wrapper = found
        i += 1
        with_arg = _WRAPPER_OPTS_WITH_ARG.get(wrapper, frozenset())
        while i < len(toks) and toks[i].text.startswith("-"):
            if wrapper == "env" and toks[i].text in ("-S", "--split-string"):
                return "eval", toks[i + 1:]  # env -S "cmd args": the string is a command line
            i += 2 if toks[i].text in with_arg else 1
    return "", []


def _split(cmd: str, quoted: bool) -> List[Tuple[str, str]]:
    """(clause, separator before it). quoted=True keeps quoted strings intact; quoted=False splits
    on every separator, so text inside quotes is checked as well."""
    out: List[Tuple[str, str]] = []
    if not quoted:
        parts = _SPLIT_RE.split(cmd)
        sep = ""
        for idx, part in enumerate(parts):
            if idx % 2:
                sep = part
            elif part.strip():
                out.append((part.strip(), sep))
        return out
    cur: List[str] = []
    quote = ""
    sep = ""
    for ch in cmd:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
            cur.append(ch)
        elif ch in ";|&\r\n":
            if "".join(cur).strip():
                out.append(("".join(cur).strip(), sep))
                sep = ch
            else:
                sep = sep + ch if sep and sep[-1] == ch else ch
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        out.append(("".join(cur).strip(), sep))
    return out


def split_segments(cmd: str) -> List[str]:
    """Every clause of a command line, from both the quote-aware and the plain split."""
    seen: List[str] = []
    for quoted in (True, False):
        for seg, _ in _split(cmd, quoted):
            if seg not in seen:
                seen.append(seg)
    return seen


def _rest(segment: str, toks: Sequence[_Tok], index: int) -> str:
    return segment[toks[index].start:] if index < len(toks) else ""


def _decode_powershell(b64: str) -> Any:
    import base64
    import binascii

    try:
        raw = base64.b64decode(_unquote(b64).strip(), validate=True)
        text = raw.decode("utf-16-le")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return _UNREADABLE
    return text if text.strip() else _UNREADABLE


def _inner_commands(segment: str, verb: str, args: Sequence[_Tok], piped_from: str) -> List[Any]:
    """Command lines a clause hands to another interpreter (bash -c, powershell -Command, cmd /c,
    eval, `... | sh`). _UNREADABLE marks one that cannot be inspected (an undecodable -EncodedCommand)."""
    out: List[Any] = []
    if verb in _SHELLS:
        for i, tok in enumerate(args):
            if re.fullmatch(r"-[a-z]*c[a-z]*", tok.text, re.IGNORECASE):
                out.append(_strip_outer_quotes(_rest(segment, args, i + 1)))
                break
        else:
            if piped_from:
                out.append(piped_from)
    elif verb in _POWERSHELLS:
        i = 0
        while i < len(args):
            text = _unquote(args[i].text)
            if _PS_ENCODED_RE.match(text):
                out.append(_decode_powershell(args[i + 1].text) if i + 1 < len(args) else _UNREADABLE)
                break
            if _PS_COMMAND_RE.match(text):
                out.append(_strip_outer_quotes(_rest(segment, args, i + 1)))
                break
            if _PS_FILE_RE.match(text):
                break
            if text.startswith(("-", "/")):
                i += 2 if _PS_OPTS_WITH_ARG_RE.match(text) else 1
                continue
            out.append(_strip_outer_quotes(_rest(segment, args, i)))  # positional: -Command is the default
            break
        else:
            if piped_from:
                out.append(piped_from)
    elif verb == "cmd":
        for i, tok in enumerate(args):
            m = re.match(r"^/[ck](.*)$", tok.text, re.IGNORECASE | re.DOTALL)
            if m:
                out.append(_strip_outer_quotes(m.group(1) + " " + _rest(segment, args, i + 1)))
                break
    elif verb in _EVALS:
        out.append(_strip_outer_quotes(_rest(segment, args, 0)) if args else piped_from)
    return [c for c in out if c is _UNREADABLE or (isinstance(c, str) and c.strip())]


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


def _segment_findings(
    segment: str, prev: str, sep: str, scopes: Sequence[str], depth: int, here: bool = False
) -> List[Decision]:
    """Findings for one clause. here=True: the clause runs in a protected directory, so `.` and `*`
    count as protected targets."""
    out: List[Decision] = []
    verb, toks = _command_word(segment)
    args = [t.text for t in toks]
    piped_from = ""
    prev_args: List[str] = []
    if sep == "|" and prev:
        prev_verb, prev_toks = _command_word(prev)
        prev_args = [t.text for t in prev_toks]
        if prev_verb in ("echo", "printf", "write-output", "cat", "type") and prev_toks:
            piped_from = _strip_outer_quotes(_rest(prev, prev_toks, 0))
    for inner in _inner_commands(segment, verb, toks, piped_from):
        if inner is _UNREADABLE:
            out.append((ASK, "An encoded PowerShell command cannot be inspected; it requires explicit human confirmation."))
        elif depth >= _MAX_DEPTH:
            out.append((ASK, "A command nested this deeply cannot be inspected; it requires explicit human confirmation."))
        else:
            out.append(evaluate_command(inner, scopes, depth + 1, cwd_protected=here))
    if verb in _DELETE_VERBS:
        recursive, targets = _delete_targets(verb, args)
        # `ls ~ | xargs rm -rf`, `Get-ChildItem C:\ | Remove-Item -Recurse`: targets come down the pipe.
        if recursive and (
            any(_is_target(t, here) for t in targets)
            or (not targets and any(_is_target(a, here) for a in prev_args))
        ):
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
        if deletes and (any(_is_target(s, here) for s in starts) or (here and not starts)):
            out.append((DENY, "Blocked find -delete over a root, system or home directory."))
    elif verb == "rsync":
        plain = [a for a in args if not a.startswith("-")]
        if any(a.startswith("--delete") for a in args) and plain and _is_target(plain[-1], here):
            out.append((DENY, "Blocked rsync --delete into a root, system or home directory."))
    elif verb in ("format", "format.com"):
        if any(re.fullmatch(r"[a-z]:\\?", _unquote(a), re.IGNORECASE) for a in args):
            out.append((DENY, "Blocked Windows drive format command."))
    elif verb in _POWER_VERBS:
        if not any(_POWER_NOOP_RE.match(_unquote(a)) for a in args):
            out.append((ASK, _POWER_REASON))
    elif verb == "systemctl":
        if any(_unquote(a).lower() in ("poweroff", "reboot", "halt", "kexec") for a in args):
            out.append((ASK, _POWER_REASON))
    elif verb == "init":
        if any(_unquote(a) in ("0", "6") for a in args):
            out.append((ASK, _POWER_REASON))
    return out


_KNOWN_VERBS = (
    _DELETE_VERBS | _POWER_VERBS | _SHELLS | _POWERSHELLS | _EVALS
    | frozenset({"cmd", "find", "rsync", "format", "format.com", "systemctl", "init"})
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


def _cd_target(segment: str) -> Optional[str]:
    """The directory a cd / Set-Location / pushd clause changes to ("~" for a bare cd), else None."""
    verb, toks = _command_word(segment)
    if verb not in _CD_VERBS:
        return None
    for tok in toks:
        text = _unquote(tok.text)
        if text.startswith("-") and len(text) > 1 or text.lower() == "/d":
            continue  # cd -P, Set-Location -Path, cmd's cd /d
        return text
    return "~"


def evaluate_command(cmd: str, scopes: Iterable[str], _depth: int = 0, cwd_protected: bool = False) -> Decision:
    """cwd_protected: the command starts in a protected directory (root, a home or system folder)."""
    scopes = tuple(scopes)
    if not isinstance(cmd, str) or not cmd.strip():
        return (ALLOW, None)
    cmd = _IFS_RE.sub(" ", cmd)
    findings: List[Decision] = []
    if "any" in scopes:
        for quoted in (True, False):
            clauses = _split(cmd, quoted)
            here = cwd_protected
            for idx, (segment, sep) in enumerate(clauses):
                prev = clauses[idx - 1][0] if idx else ""
                findings.extend(_segment_findings(segment, prev, sep, scopes, _depth, here))
                target = _cd_target(segment)
                if target is not None:
                    here = is_protected_target(target)
        if _OSASCRIPT_POWER_RE.search(cmd):
            findings.append((ASK, _POWER_REASON))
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


def _all_strs(args: Dict[str, Any], keys: Sequence[str]) -> List[str]:
    """Every non-empty string under any of `keys`. All are checked, not just the first: a call carrying
    a harmless `CommandLine` next to the `command` the tool actually runs must not pass on the first."""
    return [args[k] for k in keys if isinstance(args.get(k), str) and args[k]]


def _check_commands(args: Dict[str, Any], keys: Sequence[str], scopes: Sequence[str]) -> Decision:
    here = any(is_protected_target(c) for c in _all_strs(args, CWD_KEYS))
    return _strongest(evaluate_command(c, scopes, cwd_protected=here) for c in _all_strs(args, keys))


def _check_paths(args: Dict[str, Any], keys: Sequence[str], scopes: Sequence[str]) -> Decision:
    return _strongest(evaluate_path(p, scopes) for p in _all_strs(args, keys))


def _as_args(val: Any) -> Optional[Dict[str, Any]]:
    """A tool-arguments object: a dict, a JSON string holding one, or {} when absent. None if unreadable."""
    if val is None:
        return {}
    if isinstance(val, dict):
        return val
    if isinstance(val, str):
        if not val.strip():
            return {}
        try:
            parsed = json.loads(val)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def mcp_target(name: str, args: Dict[str, Any]) -> Optional[Tuple[str, Optional[Dict[str, Any]]]]:
    """("server:tool", tool args or None if unreadable) for an MCP call: eager (mcp_<server>_<tool>,
    label ":mcp_<server>_<tool>") or lazy (call_mcp_tool, label "<ServerName>:<ToolName>")."""
    if name == "call_mcp_tool":
        return (
            "%s:%s" % (str(args.get("ServerName") or ""), str(args.get("ToolName") or "")),
            _as_args(args.get("Arguments")),
        )
    if name.startswith("mcp_"):
        return (":" + name, args)
    return None


def _when_matches(rule: Rule, args: Dict[str, Any]) -> bool:
    for key, pattern, default in rule.when:
        val = args.get(key, default)
        if isinstance(val, bool):
            val = "true" if val else "false"
        if not re.fullmatch(pattern, str(val), re.IGNORECASE):
            return False
    return True


def evaluate_mcp(label: str, args: Optional[Dict[str, Any]], scopes: Sequence[str]) -> Decision:
    findings: List[Decision] = []
    for rule in _rules("tool", scopes):
        if not all(p.search(label) for p in rule.patterns):
            continue
        if args is None:
            findings.append((ASK, "The arguments of this MCP tool call could not be read, so it requires explicit human confirmation."))
        elif not _when_matches(rule, args):
            continue
        elif rule.decision == INSPECT_COMMAND:
            findings.append(_check_commands(args, rule.inspect, scopes))
        elif rule.decision == INSPECT_PATH:
            findings.append(_check_paths(args, rule.inspect, scopes))
        else:
            findings.append((rule.decision, rule.reason))
    return _strongest(findings)


def evaluate_tool_call(name: str, args: Dict[str, Any], scopes: Iterable[str]) -> Decision:
    """(decision, reason) for one tool call under the given scopes."""
    scopes = tuple(scopes)
    args = args if isinstance(args, dict) else {}
    if name in SHELL_TOOLS:
        return _check_commands(args, COMMAND_KEYS, scopes)
    if name in FILE_EDIT_TOOLS:
        return _check_paths(args, PATH_KEYS, scopes)
    target = mcp_target(name, args)
    if target is not None:
        return evaluate_mcp(target[0], target[1], scopes)
    return (ALLOW, None)


# --------------------------------------------------------------------------------------------
# Host payload. The guards fail closed: a payload they cannot read, or any error while checking
# it, is answered with deny, never allow.
# --------------------------------------------------------------------------------------------


class PayloadError(ValueError):
    """The hook payload does not hold a readable tool call."""


def extract_tool_call(payload: Any) -> Tuple[str, Dict[str, Any]]:
    """(tool name, args dict) from any host payload shape: {"toolCall": {"name", "args"}},
    {"tool_name", "tool_input"}, or a bare {"name", "args"}. Lenient: ("", {}) when nothing fits;
    the hooks use the strict read_tool_call."""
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
    """(tool name, args) from the raw stdin payload; PayloadError when it holds no readable tool call."""
    if not isinstance(raw, str) or not raw.strip():
        raise PayloadError("empty payload")
    try:
        payload = json.loads(raw)
    except ValueError:
        raise PayloadError("payload is not JSON") from None
    if not isinstance(payload, dict):
        raise PayloadError("payload is not a JSON object")
    for container, name_key, args_key in (("toolCall", "name", "args"), ("", "tool_name", "tool_input"), ("", "name", "args")):
        src = payload.get(container) if container else payload
        if container and container in payload and not isinstance(src, dict):
            raise PayloadError("%s is not an object" % container)
        if not isinstance(src, dict) or name_key not in src:
            continue
        name = src.get(name_key)
        if not isinstance(name, str) or not name:
            raise PayloadError("%s is empty or not a string" % name_key)
        args = _as_args(src.get(args_key))
        if args is None:
            raise PayloadError("%s is not an object" % args_key)
        return name, args
    if _first_str(payload, COMMAND_KEYS):
        # Legacy bare {"command": "..."} payload: a shell command.
        return "run_command", payload
    raise PayloadError("payload names no tool call")


def emit(decision: str, reason: Optional[str] = None, stream: Any = None) -> None:
    out: Dict[str, str] = {"decision": decision}
    if reason:
        out["reason"] = reason
    stream = stream or sys.stdout
    stream.write(json.dumps(out) + "\n")
    stream.flush()


def run_hook(scopes: Sequence[str]) -> None:
    """Read one payload from stdin and write one decision line to stdout. Fails closed."""
    for stream, kwargs in ((sys.stdin, {"errors": "replace"}), (sys.stdout, {})):
        try:
            stream.reconfigure(encoding="utf-8", **kwargs)
        except Exception:
            pass
    try:
        name, args = read_tool_call(sys.stdin.read())
        decision, reason = evaluate_tool_call(name, args, scopes)
    except PayloadError as exc:
        decision, reason = DENY, "Safety guard could not read this tool call (%s), so it is refused." % exc
    except Exception as exc:  # a guard bug must never turn into an allow
        decision, reason = DENY, "Safety guard failed while checking this tool call (%s: %s), so it is refused." % (
            type(exc).__name__,
            exc,
        )
    emit(decision, reason)


if __name__ == "__main__":
    print("guard_rules is a library; run one of the guard hooks instead.", file=sys.stderr)
    sys.exit(2)
