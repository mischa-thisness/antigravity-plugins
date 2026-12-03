#!/usr/bin/env python3
"""Automated unit & SEP-1865 MCP App verification suite for grokbot-bridge."""
from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = TESTS_DIR.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
for _p in (TESTS_DIR, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

# Must run before agy_bridge is imported: it resolves its runtime paths from the home directory.
import hermetic_home  # noqa: E402
import agy_bridge  # noqa: E402


class HermeticSetupTests(unittest.TestCase):
    def test_runtime_paths_live_in_temp_home(self) -> None:
        for attr in ("BRIDGE_DIR", "JOBS_DB", "TOKEN_FILE", "MESH_TOKEN_FILE", "MESH_PEERS_FILE", "CORTEX_DB", "PLUGINS_DIR"):
            with self.subTest(attr=attr):
                hermetic_home.assert_isolated(str(getattr(agy_bridge, attr)))

    def test_inherited_credentials_are_scrubbed(self) -> None:
        for key in ("ANTIGRAVITY_BRIDGE_TOKEN", "PEER_MESH_TOKEN", "OP_SERVICE_ACCOUNT_TOKEN"):
            self.assertNotIn(key, hermetic_home.SUBPROCESS_ENV)


class BridgeUnitTests(unittest.TestCase):
    def test_effective_effort_strips_conflict(self) -> None:
        self.assertEqual(agy_bridge.effective_effort("gemini-4-neon-xhigh", "high"), "")
        self.assertEqual(agy_bridge.effective_effort("gemini-4-carbon-high", "medium"), "")
        self.assertEqual(agy_bridge.effective_effort("gemini-3.8-flash-low", "high"), "")
        self.assertEqual(agy_bridge.effective_effort("gemini-pro-orchestrator", "high"), "high")
        self.assertEqual(agy_bridge.effective_effort("", "high"), "high")

    def test_secret_redaction(self) -> None:
        tok_bearer = "super_secret_token_" + "value_123456"
        tok_whsec = "whsec_" + "abcdef1234567890abcdef"
        tok_aiza = "AIza" + "SyDummyKeyValue1234567890123456789"
        tok_ops = "ops_" + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        tok_crsr = "crsr_" + "0123456789abcdef0123456789abcdef"
        tok_mcp = "agy_mcp_" + "abcdef1234567890abcdef123456"
        sample = f"Authorization: Bearer {tok_bearer} {tok_whsec} {tok_aiza} {tok_ops} {tok_crsr} {tok_mcp}"
        red = agy_bridge.redact(sample)
        self.assertNotIn(tok_bearer, red)
        self.assertNotIn(tok_whsec, red)
        self.assertNotIn(tok_aiza, red)
        self.assertNotIn(tok_ops, red)
        self.assertNotIn(tok_crsr, red)
        self.assertNotIn(tok_mcp, red)

    def test_standard_webhook_hmac_signing(self) -> None:
        secret = "whsec_" + base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("ascii")
        sig = agy_bridge.sign_standard_webhook(secret, "msg_123", "1700000000", b'{"ok":true}')
        self.assertTrue(sig.startswith("v1,"))
        self.assertGreater(len(sig), 40)

    def test_monitor_html_self_contained(self) -> None:
        html = (SCRIPTS_DIR / "bridge_monitor_ui.html").read_text(encoding="utf-8")
        self.assertIn("Grok Bot Bridge Monitor", html)
        self.assertIn("ui/initialize", html)
        self.assertIn("com.google.antigravity/toggle-aux-pane", html)
        self.assertNotIn("<script src=", html)
        self.assertNotIn("<link rel=\"stylesheet\"", html)
        # Values from jobs and config go into data-* attributes, never into inline JS handlers.
        self.assertIsNone(re.search(r"\son[a-z]+=\"[^\"]*\$\{", html))
        self.assertIn('closest("[data-action]")', html)

    def test_antigravity_mcp_stdio_handshake(self) -> None:
        msgs = "\n".join(
            json.dumps(m)
            for m in [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
                },
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            ]
        ) + "\n"
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "antigravity_mcp.py"), "--stdio"],
            input=msgs,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=15,
            check=True,
            env=hermetic_home.SUBPROCESS_ENV,
        )
        resps = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(resps), 2)
        tools = [t["name"] for t in resps[1]["result"]["tools"]]
        self.assertEqual(len(tools), 13)
        self.assertIn("agy_ask", tools)
        self.assertIn("agy_deep_research", tools)

    def test_antigravity_mcp_stdio_answers_malformed_lines(self) -> None:
        msgs = "not json\n42\n" + json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}) + "\n"
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "antigravity_mcp.py"), "--stdio"],
            input=msgs,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=15,
            check=True,
            env=hermetic_home.SUBPROCESS_ENV,
        )
        resps = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual([r.get("error", {}).get("code") for r in resps], [-32700, -32600, None])
        self.assertEqual(resps[2], {"jsonrpc": "2.0", "id": 7, "result": {}})

    def test_grokbot_mcp_sep1865_protocol(self) -> None:
        msgs = "\n".join(
            json.dumps(m)
            for m in [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2026-01-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
                },
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {}},
                {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "ui://grokbot-bridge/monitor.html"}},
            ]
        ) + "\n"
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "grokbot_mcp.py")],
            input=msgs,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=15,
            check=True,
            env=hermetic_home.SUBPROCESS_ENV,
        )
        resps = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(resps), 4)
        tmap = {t["name"]: t for t in resps[1]["result"]["tools"]}
        self.assertIn("open_grokbot_bridge", tmap)
        self.assertEqual(tmap["open_grokbot_bridge"]["_meta"]["ui"]["resourceUri"], "ui://grokbot-bridge/monitor.html")
        eps = [e["type"] for e in tmap["open_grokbot_bridge"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]]
        self.assertEqual(eps, ["aux_pane", "global"])
        self.assertEqual(tmap["bridge_monitor_snapshot"]["_meta"]["ui"]["visibility"], ["app"])
        content = resps[3]["result"]["contents"][0]
        self.assertEqual(content["mimeType"], "text/html;profile=mcp-app")
        self.assertIn("Grok Bot Bridge Monitor", content["text"])

    def test_open_conversation_rejects_malicious_plugin_name(self) -> None:
        res = agy_bridge.open_antigravity_conversation(mode="app", plugin_name='x"; id; #')
        self.assertFalse(res.get("ok"))
        self.assertIn("Invalid plugin_name", res.get("error", ""))


if __name__ == "__main__":
    unittest.main()
