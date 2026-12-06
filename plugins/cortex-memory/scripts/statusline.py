#!/usr/bin/env python3
"""
Cortex 2.0 Strictly Opt-In Antigravity CLI Status Line.

Design:
- NEVER auto-installed on SessionStart (avoids colliding with custom status bars or other plugins).
- Opt-in management:
    python3 scripts/statusline.py install
    python3 scripts/statusline.py uninstall
    python3 scripts/statusline.py status [--json]
- When invoked by `agy` CLI (no subcommand), reads session JSON from stdin (<400ms timeout),
  performs ZERO SQLite queries, and prints settled monotonic counts from cached per-conversation
  state (~/.gemini/cortex/.recall_state/<hash>.json) plus last_worker_notice.json.
- Uses an uninstall-safe launcher shim (~/.gemini/cortex/statusline_launcher.py) so removing the
  plugin directory leaves the CLI status bar clean instead of broken.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_runtime

cortex_runtime.configure_utf8_stdio()

INPUT_TIMEOUT_SEC = 0.4


def cli_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


def cli_settings_file() -> Path:
    return cli_dir() / "settings.json"


def launcher_file(cortex_dir: Path) -> Path:
    return cortex_dir / "statusline_launcher.py"


def marker_file(cortex_dir: Path) -> Path:
    return cortex_dir / "statusline-installed.json"


def statusline_command(cortex_dir: Path) -> str:
    py = sys.executable or "python3"
    lf = launcher_file(cortex_dir)
    if os.name == "nt":
        return f'"{py}" -X utf8 "{lf}"'
    return f'"{py}" "{lf}"'


def _read_cli_settings() -> Dict[str, Any]:
    sf = cli_settings_file()
    if not sf.is_file():
        return {}
    try:
        data = json.loads(sf.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(data, dict):
            raise ValueError("settings.json root is not a JSON object")
        return data
    except Exception as exc:
        raise RuntimeError(f"{sf} is not valid JSON ({exc}). Fix it and rerun; nothing was changed.") from exc


def _read_marker(cortex_dir: Path) -> Optional[Dict[str, Any]]:
    mf = marker_file(cortex_dir)
    if not mf.is_file():
        return None
    try:
        data = json.loads(mf.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _is_ours(command: str, cortex_dir: Path, marker: Optional[Dict[str, Any]]) -> bool:
    if not command:
        return False
    lf_str = str(launcher_file(cortex_dir))
    if command == statusline_command(cortex_dir):
        return True
    if lf_str in command or "statusline_launcher.py" in command:
        return True
    if marker and marker.get("command") and command == marker.get("command"):
        return True
    return False


def _write_launcher(cortex_dir: Path) -> None:
    target = str(Path(__file__).resolve())
    source = (
        "# Written by cortex-memory (opt-in Antigravity CLI status line).\n"
        "# Runs the plugin's statusline.py while installed and prints nothing if uninstalled.\n"
        "import importlib.util\n"
        "from pathlib import Path\n"
        f"TARGET = Path({target!r})\n"
        "if TARGET.is_file():\n"
        "    spec = importlib.util.spec_from_file_location('cortex_statusline', str(TARGET))\n"
        "    if spec and spec.loader:\n"
        "        mod = importlib.util.module_from_spec(spec)\n"
        "        spec.loader.exec_module(mod)\n"
        "        mod.render_from_stdin()\n"
    )
    lf = launcher_file(cortex_dir)
    try:
        if lf.is_file() and lf.read_text(encoding="utf-8") == source:
            return
    except Exception:
        pass
    cortex_runtime.atomic_write_text(lf, source)


def statusline_state(cortex_dir: Optional[Path] = None) -> str:
    cdir = cortex_dir or cortex_runtime.get_cortex_dir()
    if not cli_dir().is_dir():
        return "cli_not_setup"
    try:
        settings = _read_cli_settings()
    except Exception:
        return "unreadable_settings"
    sl = settings.get("statusLine")
    cmd = str(sl.get("command") or "") if isinstance(sl, dict) else ""
    marker = _read_marker(cdir)
    if cmd:
        return "on" if _is_ours(cmd, cdir, marker) else "custom"
    return "off"


def install_statusline(cortex_dir: Optional[Path] = None, force_create_cli_dir: bool = False) -> Dict[str, Any]:
    cdir = cortex_dir or cortex_runtime.get_cortex_dir()
    if not cli_dir().is_dir() and not force_create_cli_dir:
        return {"ok": False, "status": "cli_not_setup", "message": f"{cli_dir()} does not exist yet."}
    settings = _read_cli_settings()
    marker = _read_marker(cdir)
    existing = settings.get("statusLine")
    existing_cmd = str(existing.get("command") or "") if isinstance(existing, dict) else ""
    if existing_cmd and not _is_ours(existing_cmd, cdir, marker):
        return {
            "ok": False,
            "status": "custom",
            "custom": existing_cmd,
            "message": "Existing custom statusLine preserved; remove it manually before installing Cortex statusline.",
        }
    _write_launcher(cdir)
    cmd = statusline_command(cdir)
    settings["statusLine"] = {
        "type": "command",
        "command": cmd,
        "stack_with_default": True,
    }
    cortex_runtime.atomic_write_json(cli_settings_file(), settings, indent=2)
    cortex_runtime.atomic_write_json(
        marker_file(cdir),
        {
            "command": cmd,
            "installedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        indent=2,
    )
    return {"ok": True, "status": "on", "command": cmd, "settings_file": str(cli_settings_file())}


def uninstall_statusline(cortex_dir: Optional[Path] = None) -> Dict[str, Any]:
    cdir = cortex_dir or cortex_runtime.get_cortex_dir()
    settings = _read_cli_settings()
    marker = _read_marker(cdir)
    existing = settings.get("statusLine")
    existing_cmd = str(existing.get("command") or "") if isinstance(existing, dict) else ""
    removed = False
    if existing_cmd and _is_ours(existing_cmd, cdir, marker):
        settings.pop("statusLine", None)
        cortex_runtime.atomic_write_json(cli_settings_file(), settings, indent=2)
        removed = True
    cortex_runtime.atomic_write_json(
        marker_file(cdir),
        {
            "command": (marker or {}).get("command") or statusline_command(cdir),
            "removedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        indent=2,
    )
    return {"ok": True, "removed": removed, "status": statusline_state(cdir)}


def render_statusline(conv_id: str, cortex_dir: Optional[Path] = None, no_color: Optional[bool] = None) -> str:
    cdir = cortex_dir or cortex_runtime.get_cortex_dir()
    use_color = (not bool(os.environ.get("NO_COLOR"))) if no_color is None else (not no_color)

    def paint(code: str, text: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if use_color else text

    brand = f"{paint('1;38;2;99;179;237', '◈')} {paint('1', 'cortex')}"
    dot = paint("38;5;245", " · ")

    state = cortex_runtime.load_conv_state(cdir, conv_id) if conv_id else {}
    worker_err = cortex_runtime.read_worker_notice(cdir, consume=False)
    if worker_err or state.get("last_capture_ok") is False:
        return f"{brand}{dot}{paint('31', 'last index/sync failed')}"

    parts: List[str] = []
    vault_mems = int(state.get("vault_memories") or 0)
    boot_loaded = int(state.get("boot_loaded") or 0)
    recalled = int(state.get("recalled_memories") or 0) + int(state.get("recalled_reports") or 0)
    saved = int(state.get("saved_turns") or 0)

    if vault_mems > 0:
        parts.append(f"{vault_mems} mem")
    if boot_loaded > 0:
        parts.append(f"{boot_loaded} boot")
    if recalled > 0:
        parts.append(f"{recalled} recalled")
    if saved > 0:
        parts.append(f"{saved} indexed")

    if parts:
        return f"{brand}{dot}{dot.join(parts)}"
    return f"{brand}{dot}ready" if state.get("status") == "ready" else brand


def render_from_stdin(cortex_dir: Optional[Path] = None) -> None:
    payload = cortex_runtime.read_hook_stdin(timeout_sec=INPUT_TIMEOUT_SEC)
    cid = str(
        payload.get("conversation_id")
        or payload.get("conversationId")
        or payload.get("session_id")
        or ""
    ).strip()
    sys.stdout.write(render_statusline(cid, cortex_dir=cortex_dir) + "\n")
    sys.stdout.flush()


def main() -> int:
    parser = argparse.ArgumentParser(description="Cortex 2.0 Opt-In Antigravity CLI Status Line")
    parser.add_argument("--cortex-dir", default=None)
    sub = parser.add_subparsers(dest="cmd")
    p_ins = sub.add_parser("install", help="Opt-in install Cortex line into ~/.gemini/antigravity-cli/settings.json")
    p_ins.add_argument("--create-dir", action="store_true", help="Create antigravity-cli dir if missing")
    sub.add_parser("uninstall", help="Remove Cortex status line from ~/.gemini/antigravity-cli/settings.json")
    p_st = sub.add_parser("status", help="Show current opt-in statusline state")
    p_st.add_argument("--json", action="store_true")
    p_rnd = sub.add_parser("render", help="Render status line for a conversation ID")
    p_rnd.add_argument("--conversation-id", default="")

    args = parser.parse_args()
    cdir = cortex_runtime.get_cortex_dir(args.cortex_dir)

    if args.cmd == "install":
        res = install_statusline(cdir, force_create_cli_dir=args.create_dir)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.cmd == "uninstall":
        res = uninstall_statusline(cdir)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "status":
        st = statusline_state(cdir)
        if args.json:
            print(json.dumps({"status": st, "settings_file": str(cli_settings_file())}, indent=2))
        else:
            print(f"Cortex CLI statusline: {st}")
        return 0
    if args.cmd == "render":
        print(render_statusline(args.conversation_id, cortex_dir=cdir))
        return 0

    render_from_stdin(cdir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
