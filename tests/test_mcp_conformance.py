#!/usr/bin/env python3
"""MCP stdio conformance for every shipped server (plugins' mcp_config.json plus the manager).

Each server is spawned exactly as its mcp_config.json says (with ${PLUGIN_ROOT} / ${HOME} expanded
to the repo and a temp home), sent initialize, tools/list, a malformed frame, a JSON-RPC batch and
a final tools/list. Only handshake and listing requests are sent: no tool is ever called, so nothing
reaches a device, account or network.

KNOWN_TRANSPORT_GAPS lists servers that today stop answering after a malformed frame or a batch.
The entry is strict: once the shared transport fixes a server, its entry must be removed.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

import install  # noqa: E402

# Servers that crash or go silent after a malformed line or a batch array (closed by the shared
# stdio transport work). Keys are "<plugin>/<server>".
KNOWN_TRANSPORT_GAPS: Dict[str, str] = {
    "colab-cloud-hub/cloud": "batch array: AttributeError on list.get, process exits",
    "grokbot-bridge/grokbot": "batch array: AttributeError on list.get, process exits",
    "life-os/hub": "malformed line: unhandled JSONDecodeError, process exits",
    "macos-bridge/os": "batch array: AttributeError on list.get (same loop as windows-bridge; macOS runners only)",
    "windows-bridge/win": "batch array: AttributeError on list.get, process exits",
}

HOST_OS = install.detect_platform("auto")


def _server_specs() -> List[Tuple[str, List[str], str]]:
    """(id, argv, plugin) for every local stdio server that can run on this OS."""
    specs: List[Tuple[str, List[str], str]] = []
    for pname in install.ALL_PLUGINS:
        if pname in install.MACOS_ONLY_PLUGINS and HOST_OS != "darwin":
            continue
        if pname in install.WINDOWS_ONLY_PLUGINS and HOST_OS != "windows":
            continue
        cfg_file = install.REPO_PLUGINS / pname / "mcp_config.json"
        if not cfg_file.is_file():
            continue
        plugin_root = str(install.REPO_PLUGINS / pname)
        for sname, srv in json.loads(cfg_file.read_text(encoding="utf-8"))["mcpServers"].items():
            cmd = str(srv.get("command", ""))
            args = [
                str(a).replace("${PLUGIN_ROOT}", plugin_root).replace("${HOME}", str(hermetic.TEST_HOME))
                for a in srv.get("args") or []
            ]
            if cmd in ("python3", "python"):
                argv = [sys.executable, *args]
            elif cmd == "node":
                node = shutil.which("node")
                if not node:
                    continue
                argv = [node, *args]
            else:
                continue  # npx-launched third-party servers are out of scope (and would download code)
            specs.append((f"{pname}/{sname}", argv, pname))
    specs.append(("manager/antigravity-plugins", [sys.executable, str(hermetic.REPO_ROOT / "mcp" / "antigravity_plugins_mcp.py")], "manager"))
    return specs


def _frame(obj: Any) -> str:
    return json.dumps(obj) + "\n"


def _session(argv: List[str]) -> Dict[str, Any]:
    msgs = (
        _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "conformance", "version": "1"}}})
        + _frame({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        + _frame({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        + "{this is not json\n"
        + _frame([{"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}}, {"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": {}}])
        + _frame({"jsonrpc": "2.0", "id": 99, "method": "tools/list", "params": {}})
    )
    try:
        proc = subprocess.run(
            argv,
            input=msgs,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env=hermetic.subprocess_env(),
            cwd=str(hermetic.TEST_HOME),
        )
        stdout, stderr, rc = proc.stdout, proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr, rc = "timeout", None
    by_id: Dict[Any, Dict[str, Any]] = {}
    batches: List[List[Any]] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith(("{", "[")):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, list):
            batches.append(obj)
            for item in obj:
                if isinstance(item, dict) and "id" in item:
                    by_id.setdefault(item["id"], item)
        elif isinstance(obj, dict) and "id" in obj:
            by_id.setdefault(obj["id"], obj)
    return {"by_id": by_id, "batches": batches, "stderr": stderr, "rc": rc}


class McpConformanceTests(unittest.TestCase):
    sessions: Dict[str, Dict[str, Any]] = {}

    @classmethod
    def setUpClass(cls) -> None:
        specs = _server_specs()
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda s: _session(s[1]), specs))
        cls.sessions = {spec[0]: res for spec, res in zip(specs, results)}

    def test_all_expected_servers_are_exercised(self) -> None:
        self.assertIn("manager/antigravity-plugins", self.sessions)
        self.assertGreaterEqual(len(self.sessions), 12, sorted(self.sessions))
        for name in KNOWN_TRANSPORT_GAPS:
            self.assertTrue(name.split("/")[0] in install.ALL_PLUGINS or name.startswith("manager/"), name)

    def test_initialize(self) -> None:
        for name, s in self.sessions.items():
            with self.subTest(server=name):
                resp = s["by_id"].get(1)
                self.assertIsNotNone(resp, f"no initialize response; stderr={s['stderr'][-300:]}")
                result = resp.get("result") or {}
                self.assertEqual(resp.get("jsonrpc"), "2.0")
                self.assertTrue(result.get("protocolVersion"))
                self.assertTrue((result.get("serverInfo") or {}).get("name"))
                self.assertIn("tools", result.get("capabilities") or {})

    def test_tools_list(self) -> None:
        for name, s in self.sessions.items():
            with self.subTest(server=name):
                resp = s["by_id"].get(2)
                self.assertIsNotNone(resp, f"no tools/list response; stderr={s['stderr'][-300:]}")
                tools = (resp.get("result") or {}).get("tools")
                self.assertIsInstance(tools, list)
                self.assertTrue(tools)
                names = [t.get("name") for t in tools]
                self.assertEqual(len(names), len(set(names)), "duplicate tool names")
                for tool in tools:
                    self.assertTrue(tool.get("name"))
                    self.assertIsInstance(tool.get("inputSchema"), dict, tool.get("name"))
                    self.assertEqual(tool["inputSchema"].get("type"), "object", tool.get("name"))

    def test_survives_malformed_frame_and_batch(self) -> None:
        for name, s in self.sessions.items():
            with self.subTest(server=name):
                survived = 99 in s["by_id"] and "result" in s["by_id"][99]
                if name in KNOWN_TRANSPORT_GAPS:
                    self.assertFalse(survived, f"{name} now survives; remove it from KNOWN_TRANSPORT_GAPS")
                else:
                    self.assertTrue(survived, f"stopped answering after a malformed frame or batch; stderr={s['stderr'][-300:]}")


if __name__ == "__main__":
    unittest.main()
