#!/usr/bin/env python3
"""
Shared cross-platform 1Password CLI (`op` / `op.exe`) and subprocess helper
for privacy-counsel (Windows / macOS / Linux, Python 3.9+ stdlib only).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_OP_TIMEOUT = 20


def subprocess_kwargs() -> Dict[str, Any]:
    """Return platform-specific subprocess kwargs (suppress console flash on Windows)."""
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def build_op_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Return an environment dict with OP_SERVICE_ACCOUNT_TOKEN loaded if configured."""
    env = dict(base_env if base_env is not None else os.environ)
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


def find_op_bin(preferred: Optional[str] = None) -> Optional[str]:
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

    # macOS / Linux: prefer standard `op` when service-account token is available,
    # otherwise allow legacy `op-bot` wrapper before falling back to `op`.
    has_token = bool(build_op_env().get("OP_SERVICE_ACCOUNT_TOKEN"))
    if not has_token:
        op_bot = shutil.which("op-bot")
        if op_bot:
            return op_bot

    for unix_cand in (Path("/opt/homebrew/bin/op"), Path("/usr/local/bin/op")):
        if unix_cand.is_file():
            return str(unix_cand)

    return shutil.which("op") or shutil.which("op-bot")


def run_op(
    args: List[str],
    *,
    op_bin: Optional[str] = None,
    timeout: int = DEFAULT_OP_TIMEOUT,
) -> Tuple[Optional[str], Optional[subprocess.CompletedProcess], Optional[str]]:
    """Execute 1Password CLI non-interactively with UTF-8 decoding and timeout."""
    chosen = find_op_bin(op_bin)
    if not chosen:
        return None, None, "1Password CLI (op / op.exe) not found in standard paths or PATH."

    env = build_op_env()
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
