#!/usr/bin/env python3
"""
Shared cross-platform 1Password CLI (`op` / `op.exe`) and subprocess helper
for life-os Privacy Command Center (Windows / macOS / Linux, Python 3.9+ stdlib only).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_OP_TIMEOUT = 20
BOT_VAULT_ID = (os.environ.get("OP_BOT_VAULT_ID") or "").strip()


def resolve_vault_arg(vault: Optional[str]) -> Optional[str]:
    """Map human-readable 'Bot' vault name to its immutable UUID to save 1-2 API lookups per call."""
    v = (vault or "").strip()
    if not v:
        return None
    if v.lower() == "bot" and BOT_VAULT_ID:
        return BOT_VAULT_ID
    return v


def is_rate_limit_error(text: str) -> bool:
    low = (text or "").lower()
    return any(p in low for p in ("429", "too many requests", "rate limit", "maximum number of this type"))


def subprocess_kwargs() -> Dict[str, Any]:
    """Return platform-specific subprocess kwargs (suppress console flash on Windows)."""
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def build_op_env(
    base_env: Optional[Dict[str, str]] = None,
    *,
    auth_mode: str = "service_account",
) -> Dict[str, str]:
    """Return an environment dict for `op`.
    - auth_mode='service_account': ensures OP_SERVICE_ACCOUNT_TOKEN is populated.
    - auth_mode='desktop': clears OP_SERVICE_ACCOUNT_TOKEN so `op` uses local 1Password Desktop App
      integration (Windows Hello / Touch ID) and consumes ZERO Service Account daily quota.
    """
    env = dict(base_env if base_env is not None else os.environ)
    mode = (auth_mode or "service_account").strip().lower()
    if mode == "desktop":
        env.pop("OP_SERVICE_ACCOUNT_TOKEN", None)
        return env
    if not (env.get("OP_SERVICE_ACCOUNT_TOKEN") or "").strip():
        tok_file = Path.home() / ".config" / "op" / "bot-service-token"
        try:
            if tok_file.is_file():
                tok = tok_file.read_text(encoding="utf-8", errors="replace").strip()
                if tok:
                    env["OP_SERVICE_ACCOUNT_TOKEN"] = tok
        except OSError:
            pass
    return env


def find_op_bin(preferred: Optional[str] = None, *, auth_mode: str = "service_account") -> Optional[str]:
    """Locate 1Password CLI binary across Windows, macOS, and Linux standard paths."""
    if preferred:
        pref_path = Path(preferred)
        if pref_path.is_file():
            return str(pref_path)
        found_pref = shutil.which(preferred)
        if found_pref:
            return found_pref

    if os.name == "nt":
        win_candidates: List[Path] = []
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            win_candidates.append(
                Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / "op.exe"
            )
        prog_files = os.environ.get("ProgramFiles", "").strip()
        if prog_files:
            win_candidates.append(Path(prog_files) / "1Password CLI" / "op.exe")
        win_candidates.append(Path(r"C:\Program Files\1Password CLI\op.exe"))

        for cand in win_candidates:
            if cand.is_file():
                return str(cand)
        return shutil.which("op.exe") or shutil.which("op")

    # macOS / Linux: in desktop mode NEVER pick the `op-bot` wrapper (which forces OP_SERVICE_ACCOUNT_TOKEN)
    mode = (auth_mode or "service_account").strip().lower()
    if mode != "desktop":
        has_token = bool(build_op_env(auth_mode=mode).get("OP_SERVICE_ACCOUNT_TOKEN"))
        if not has_token:
            op_bot = shutil.which("op-bot")
            if op_bot:
                return op_bot

    for unix_cand in (Path("/opt/homebrew/bin/op"), Path("/usr/local/bin/op")):
        if unix_cand.is_file():
            return str(unix_cand)

    return shutil.which("op") or (None if mode == "desktop" else shutil.which("op-bot"))


def run_op(
    args: List[str],
    *,
    op_bin: Optional[str] = None,
    timeout: int = DEFAULT_OP_TIMEOUT,
    auth_mode: str = "service_account",
) -> Tuple[Optional[str], Optional[subprocess.CompletedProcess], Optional[str]]:
    """Execute 1Password CLI non-interactively with UTF-8 decoding and timeout."""
    chosen = find_op_bin(op_bin, auth_mode=auth_mode)
    if not chosen:
        return None, None, "1Password CLI (op / op.exe) not found in standard paths or PATH."

    env = build_op_env(auth_mode=auth_mode)
    try:
        proc = subprocess.run(
            [chosen, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout,
            **subprocess_kwargs(),
        )
        return chosen, proc, None
    except subprocess.TimeoutExpired:
        return chosen, None, f"1Password CLI timed out after {timeout}s ({chosen})."
    except OSError as exc:
        return chosen, None, f"Failed executing 1Password CLI ({chosen}): {exc}"


def get_service_account_ratelimit(op_bin: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Query `op service-account ratelimit --format json` and return account daily quota summary."""
    _, proc, err = run_op(["service-account", "ratelimit", "--format", "json"], op_bin=op_bin, timeout=15, auth_mode="service_account")
    if err is not None or proc is None or proc.returncode != 0 or not proc.stdout:
        return None
    try:
        rows = json.loads(proc.stdout)
        if not isinstance(rows, list):
            return None
        acct = next((r for r in rows if str(r.get("type") or "").lower() == "account"), None)
        if not acct:
            return None
        return {
            "limit": int(acct.get("limit") or 0),
            "used": int(acct.get("used") or 0),
            "remaining": int(acct.get("remaining") or 0),
            "reset": int(acct.get("reset") or 0),
        }
    except Exception:
        return None
