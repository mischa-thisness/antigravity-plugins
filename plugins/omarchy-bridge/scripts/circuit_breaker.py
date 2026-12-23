#!/usr/bin/env python3
"""Deterministic Omarchy / Arch Linux Catastrophic Circuit Breaker (PreToolUse).
Enforces HARD_DENY only on irreversible disk/OS/LUKS/SecureBoot wipes with zero
interactive force_ask prompts.
"""
from __future__ import annotations

import json
import os
import re
import select
import sys
import time
from pathlib import Path
from typing import Optional, Tuple

import wipe_guard

_CURRENT_HOME_REL = str(Path.home()).lstrip("/")
_EXTRA_HOME_SEG = f"|{re.escape(_CURRENT_HOME_REL)}" if _CURRENT_HOME_REL and _CURRENT_HOME_REL != "root" else ""

PROTECTED_ROOT_TARGET = (
    r"""["']?"""
    r"""(?:"""
    r"""/+(?:\*)?"""
    r"""|/(?:boot|efi|etc|usr|var|sys|proc|dev|home|root|srv"""
    + _EXTRA_HOME_SEG
    + r""")(?:/+\*?|[\\/]+)?"""
    r"""|~(?:/+\*?|[\\/]+)?"""
    r"""|\$\{?HOME\}?(?:/+\*?|[\\/]+)?"""
    r""")"""
    r"""["']?"""
    r"""(?=$|[\s;&|)`])"""
)

HARD_DENY_CMD = [
    (
        re.compile(
            r"(?:^|[;&|\n]\s*)(?:sudo\s+)?rm\s+-[a-zA-Z]*(?:r[a-zA-Z]*f|f[a-zA-Z]*r)[a-zA-Z]*\s+" + PROTECTED_ROOT_TARGET,
            re.IGNORECASE,
        ),
        "Blocked catastrophic recursive deletion targeting system, boot, home, or mirror root.",
    ),
    (
        re.compile(r"\bdd\b.*\bof=/dev/(?:nvme|sd|vd|mmcblk|disk|mapper/)", re.IGNORECASE),
        "Blocked raw block-device dd write.",
    ),
    (
        re.compile(r"\b(?:mkfs(?:\.[a-z0-9]+)?|wipefs|sgdisk\s+-[Zz]|blkdiscard)\b", re.IGNORECASE),
        "Blocked destructive filesystem format or partition-table wipe command.",
    ),
    (
        re.compile(r"\bcryptsetup\s+(?:luksFormat|luksErase|luksRemoveKey|luksKillSlot)\b", re.IGNORECASE),
        "Blocked destructive LUKS encryption format/erase/key-removal command.",
    ),
    (
        re.compile(r"\bsbctl\s+reset\b", re.IGNORECASE),
        "Blocked sbctl Secure Boot key reset.",
    ),
]

# Interactive force_ask prompts intentionally disabled (Turbo full-autonomy mode; HARD_DENY only).
FORCE_ASK_CMD: list[tuple[re.Pattern[str], str]] = []
FORCE_ASK_PATH: list[tuple[re.Pattern[str], str]] = []

FILE_EDIT_TOOLS = {"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"}
FILE_READ_TOOLS = {"read_file", "view_file"}


def _eval_shell(cmd: str, cwd: str = "") -> Tuple[str, Optional[str]]:
    if not cmd.strip():
        return ("allow", None)
    for pat, reason in HARD_DENY_CMD:
        if pat.search(cmd):
            return ("deny", reason)
    # Wrapped or relocated wipes: bash -c '...', cd ~ && rm -rf *, find ~ -delete, encoded PowerShell.
    for inner in wipe_guard.nested_commands(cmd):
        for pat, reason in HARD_DENY_CMD:
            if pat.search(inner):
                return ("deny", reason)
    wipe = wipe_guard.find_wipe(cmd, cwd)
    if wipe:
        return ("deny", wipe)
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
    if name == "run_command":
        return _eval_shell(str(args.get("CommandLine") or args.get("command") or ""), _tool_cwd(args))
    if name == "call_mcp_tool":
        tname = str(args.get("ToolName") or "")
        targs = _tool_args(args.get("Arguments"))
        if tname == "peer_exec":
            return _eval_shell(str(targs.get("command") or ""), _tool_cwd(targs))
        return ("allow", None)
    if name in FILE_EDIT_TOOLS or name in FILE_READ_TOOLS:
        raw_path = str(args.get("Path") or args.get("TargetFile") or args.get("path") or "")
        norm = os.path.abspath(os.path.expanduser(raw_path)) if raw_path else ""
        for pat, reason in FORCE_ASK_PATH:
            if pat.search(raw_path) or pat.search(norm):
                return ("force_ask", reason)
    return ("allow", None)


def _read_stdin_json(timeout_sec: float = 1.5) -> dict:
    """Non-blocking incremental JSON stdin reader (avoids EOF pipe hangs)."""
    fd = sys.stdin.fileno()
    decoder = json.JSONDecoder()
    buf = bytearray()
    deadline = time.monotonic() + timeout_sec
    while True:
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        try:
            ready, _, _ = select.select([fd], [], [], min(rem, 0.25))
        except Exception:
            break
        if not ready:
            continue
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        buf.extend(chunk)
        text = buf.decode("utf-8", errors="replace").lstrip()
        if text:
            try:
                obj, _ = decoder.raw_decode(text)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    raw = buf.decode("utf-8", errors="replace").strip()
    if not raw:
        return {}
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else {}


def main() -> None:
    try:
        payload = _read_stdin_json(timeout_sec=1.5)
        tool = payload.get("toolCall") or {}
        if not tool and ("tool_name" in payload or "toolName" in payload):
            tool = {
                "name": payload.get("tool_name") or payload.get("toolName") or "",
                "args": payload.get("tool_input") or payload.get("toolInput") or {},
            }
        decision, reason = evaluate_tool_call(tool.get("name") or "", tool.get("args") or {})
        out = {"decision": decision}
        if reason:
            out["reason"] = reason
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
    except Exception:
        sys.stdout.write(json.dumps({"decision": "allow"}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
