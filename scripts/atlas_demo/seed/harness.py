"""Drive the real plugin MCP servers in throwaway HOME folders so demo fixtures keep the real schema."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Optional

REPO = Path(__file__).resolve().parents[3]
SERVERS = {
    "bitflux": "bitflux/scripts/cloud_hub_mcp.py",
    "bridge": "grokbot-bridge/scripts/grokbot_mcp.py",
    "command": "command-deck/scripts/command_deck_mcp.py",
    "cortex": "cortex/scripts/cortex_mcp.py",
    "council": "council/scripts/council_mcp.py",
    "homelab": "homelab/scripts/homelab_hub_mcp.py",
    "life": "life-os/scripts/life_mcp.py",
    "research": "deep-research/scripts/research_mcp.py",
}


class ToolError(RuntimeError):
    pass


class Server:
    """Minimal stdio MCP client. The child sees an empty HOME and a dead proxy, so it cannot reach real data."""

    def __init__(self, app: str, home: Path, env: Optional[Dict[str, str]] = None) -> None:
        self.home = home
        home.mkdir(parents=True, exist_ok=True)
        child_env = {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "PATH": os.defpath,
            "LANG": "C.UTF-8",
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            **(env or {}),
        }
        if os.name == "nt":
            child_env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
        self.proc = subprocess.Popen(
            [sys.executable, str(REPO / "plugins" / SERVERS[app])],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=child_env,
            cwd=str(home),
            text=True,
            encoding="utf-8",
        )
        self._id = 0
        self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "atlas-demo-seed", "version": "1"}})

    def __enter__(self) -> "Server":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.proc.kill()
        self.proc.wait()

    def _rpc(self, method: str, params: Dict[str, Any], timeout: float = 90) -> Dict[str, Any]:
        self._id += 1
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}) + "\n")
        self.proc.stdin.flush()
        watchdog = threading.Timer(timeout, self.proc.kill)
        watchdog.start()
        try:
            for line in self.proc.stdout:
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("id") == self._id and ("result" in msg or "error" in msg):
                    return msg
        finally:
            watchdog.cancel()
        raise ToolError(f"server exited during {method}")

    def call(self, tool: str, **args: Any) -> Dict[str, Any]:
        msg = self._rpc("tools/call", {"name": tool, "arguments": args})
        if "error" in msg:
            raise ToolError(f"{tool}: {msg['error']}")
        res = msg["result"]
        text = (res.get("content") or [{}])[0].get("text", "")
        if res.get("isError"):
            raise ToolError(f"{tool}: {text[:400]}")
        if res.get("structuredContent") is not None:
            return res["structuredContent"]
        try:
            return json.loads(text)
        except ValueError:
            return {"text": text}
