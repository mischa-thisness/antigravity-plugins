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
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TextIO

IS_WINDOWS = os.name == "nt"
BRIDGE_DIR = Path.home() / ".config" / "antigravity-bridge"
LOG_FILE = BRIDGE_DIR / "supervisor.log"
PID_FILE = BRIDGE_DIR / "supervisor.pid"
CF_TOKEN_FILE = BRIDGE_DIR / "cf_tunnel_token"
MCP_SCRIPT = Path.home() / ".gemini" / "config" / "plugins" / "grokbot-bridge" / "scripts" / "antigravity_mcp.py"


def _log(msg: str) -> None:
    BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    with open_log(LOG_FILE) as f:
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


MAX_LOG_BYTES = 10 * 1024 * 1024
STABLE_AFTER_S = 120.0


def open_log(path: Path, max_bytes: int = MAX_LOG_BYTES) -> TextIO:
    """Open a log for appending; one that grew past max_bytes is first moved to <name>.1."""
    try:
        if path.stat().st_size > max_bytes:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass
    return open(path, "a", encoding="utf-8")


def restart_delay(failures: int) -> float:
    """5 s after the first crash, doubling up to 5 minutes while the program keeps failing."""
    return 0.0 if failures <= 0 else min(300.0, 5.0 * 2 ** (failures - 1))


class Child:
    """One supervised program: started when it is missing, restarted with a growing delay when it fails."""

    def __init__(self, name: str, log_path: Path) -> None:
        self.name = name
        self.log_path = log_path
        self.proc: subprocess.Popen | None = None
        self.started = 0.0
        self.failures = 0
        self.next_start = 0.0

    def ensure(self, cmd: list[str], env: dict, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if self.proc is not None:
            if self.proc.poll() is None:
                return
            self.failures = 1 if now - self.started > STABLE_AFTER_S else self.failures + 1
            self.next_start = now + restart_delay(self.failures)
            _log(f"{self.name} exited with rc={self.proc.returncode}; restarting in {restart_delay(self.failures):.0f}s")
            self.proc = None
        if now < self.next_start:
            return
        try:
            with open_log(self.log_path) as log:
                self.proc = subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, env=env, **_no_win())
            self.started = now
            _log(f"Started {self.name} (pid={self.proc.pid})")
        except OSError as exc:
            self.failures += 1
            self.next_start = now + restart_delay(self.failures)
            _log(f"Could not start {self.name}: {exc}; retrying in {restart_delay(self.failures):.0f}s")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except OSError:
                pass


def main() -> int:
    BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    _log(f"Supervisor starting (pid={os.getpid()})")
    mcp = Child("antigravity_mcp", BRIDGE_DIR / "antigravity_mcp.log")
    tunnel = Child("cloudflared", BRIDGE_DIR / "cloudflared.log")

    # A plain kill must also stop the children, or the old server keeps the port when we come back.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        while True:
            # 1. Ensure antigravity_mcp HTTP server is running
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            mcp.ensure([_python_console(), str(MCP_SCRIPT), "--http", "--host", "127.0.0.1", "--port", "18791"], env)

            # 2. Ensure cloudflared tunnel is running (if token file exists)
            try:
                tok = CF_TOKEN_FILE.read_text(encoding="utf-8").strip()
            except OSError:
                tok = ""
            cf_bin = _find_cloudflared() if tok else None
            if cf_bin:
                cf_env = os.environ.copy()
                cf_env["TUNNEL_TOKEN"] = tok
                tunnel.ensure([cf_bin, "tunnel", "--no-autoupdate", "--protocol", "http2", "run"], cf_env)
            time.sleep(5.0)
    except KeyboardInterrupt:
        pass
    finally:
        tunnel.stop()
        mcp.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
