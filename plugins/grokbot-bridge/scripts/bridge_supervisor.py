#!/usr/bin/env python3
"""
Persistent supervisor for:
  1. antigravity_mcp.py --http --host 127.0.0.1 --port 18791
  2. cloudflared tunnel run (reading TUNNEL_TOKEN from ~/.config/antigravity-bridge/cf_tunnel_token via env, never argv)

Designed to run via Windows Interactive Scheduled Task (`pythonw.exe`) with zero visible console windows
and automatic crash-restart with backoff.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from private_files import open_private, private_dir  # noqa: E402

IS_WINDOWS = os.name == "nt"
BRIDGE_DIR = Path(os.environ.get("ANTIGRAVITY_BRIDGE_DIR", str(Path.home() / ".config" / "antigravity-bridge")))
LOG_FILE = BRIDGE_DIR / "supervisor.log"
PID_FILE = BRIDGE_DIR / "supervisor.pid"
CF_TOKEN_FILE = BRIDGE_DIR / "cf_tunnel_token"
MCP_HOST = os.environ.get("ANTIGRAVITY_MCP_HOST", "127.0.0.1").strip() or "127.0.0.1"
MCP_PORT = os.environ.get("ANTIGRAVITY_MCP_PORT", "18791").strip() or "18791"
_LOCAL_MCP_SCRIPT = Path(__file__).resolve().parent / "antigravity_mcp.py"
MCP_SCRIPT = (
    _LOCAL_MCP_SCRIPT
    if _LOCAL_MCP_SCRIPT.exists()
    else (Path.home() / ".gemini" / "config" / "plugins" / "grokbot-bridge" / "scripts" / "antigravity_mcp.py")
)


def _log(msg: str) -> None:
    private_dir(BRIDGE_DIR)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    with open_private(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"[{ts}] {msg}\n")


def _no_win() -> dict:
    if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _find_cloudflared() -> str | None:
    candidates = [
        shutil.which("cloudflared"),
        r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
        r"C:\Program Files\cloudflared\cloudflared.exe",
        str(Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Links" / "cloudflared.exe"),
        "/opt/homebrew/bin/cloudflared",
        "/usr/local/bin/cloudflared",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    return None


def _python_console() -> str:
    exe = Path(sys.executable)
    if IS_WINDOWS and exe.name.lower() == "pythonw.exe":
        py = exe.with_name("python.exe")
        if py.exists():
            return str(py)
    return str(exe)


def main() -> int:
    private_dir(BRIDGE_DIR)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    _log(f"Supervisor starting (pid={os.getpid()})")

    mcp_proc: subprocess.Popen | None = None
    cf_proc: subprocess.Popen | None = None
    mcp_log = open_private(BRIDGE_DIR / "antigravity_mcp.log", "a", encoding="utf-8")
    cf_log = open_private(BRIDGE_DIR / "cloudflared.log", "a", encoding="utf-8")

    try:
        while True:
            # 1. Ensure antigravity_mcp HTTP server is running
            if mcp_proc is None or mcp_proc.poll() is not None:
                if mcp_proc is not None:
                    _log(f"antigravity_mcp exited with rc={mcp_proc.returncode}; restarting")
                env = os.environ.copy()
                env["PYTHONUTF8"] = "1"
                mcp_proc = subprocess.Popen(
                    [_python_console(), str(MCP_SCRIPT), "--http", "--host", MCP_HOST, "--port", MCP_PORT],
                    stdout=mcp_log,
                    stderr=mcp_log,
                    stdin=subprocess.DEVNULL,
                    env=env,
                    **_no_win(),
                )
                _log(f"Started antigravity_mcp (pid={mcp_proc.pid}) on {MCP_HOST}:{MCP_PORT}")

            # 2. Ensure cloudflared tunnel is running (if token file exists)
            if CF_TOKEN_FILE.exists():
                cf_bin = _find_cloudflared()
                if cf_bin and (cf_proc is None or cf_proc.poll() is not None):
                    if cf_proc is not None:
                        _log(f"cloudflared exited with rc={cf_proc.returncode}; restarting")
                    tok = CF_TOKEN_FILE.read_text(encoding="utf-8").strip()
                    if tok:
                        cf_env = os.environ.copy()
                        cf_env["TUNNEL_TOKEN"] = tok
                        cf_proc = subprocess.Popen(
                            [cf_bin, "tunnel", "--no-autoupdate", "--protocol", "http2", "run"],
                            stdout=cf_log,
                            stderr=cf_log,
                            stdin=subprocess.DEVNULL,
                            env=cf_env,
                            **_no_win(),
                        )
                        _log(f"Started cloudflared tunnel (pid={cf_proc.pid})")
            time.sleep(5.0)
    except KeyboardInterrupt:
        pass
    finally:
        for p in (cf_proc, mcp_proc):
            if p and p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
        mcp_log.close()
        cf_log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
