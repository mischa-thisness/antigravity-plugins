#!/usr/bin/env python3
"""Unit tests for omarchy-bridge (circuit_breaker + omarchy_bridge_mcp)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import circuit_breaker  # noqa: E402
import omarchy_bridge_mcp  # noqa: E402


class TestOmarchyCircuitBreaker(unittest.TestCase):
    def test_denies_catastrophic_commands(self) -> None:
        home_str = str(Path.home())
        dangerous = [
            "rm -rf /",
            "sudo rm -rf /boot",
            "rm -rf ~",
            "rm -rf $HOME",
            f"rm -rf {home_str}",  # C:\\Users\\... on the Windows runner
            "rm -rf /home/someone",
            "rm -rf C:\\Users\\someone",
            "bash -c 'rm -rf ~'",
            "cd ~ && rm -rf *",
            "dd if=/dev/zero of=/dev/nvme0n1 bs=4M",
            "mkfs.btrfs /dev/nvme0n1p2",
            "cryptsetup luksFormat /dev/nvme0n1p2",
            "sbctl reset",
        ]
        for cmd in dangerous:
            dec, reason = circuit_breaker.evaluate_tool_call("run_command", {"CommandLine": cmd})
            self.assertEqual(dec, "deny", f"Expected deny for: {cmd}")
            self.assertTrue(reason, f"Expected non-empty reason for: {cmd}")

    def test_denies_remote_peer_exec_catastrophic_command(self) -> None:
        dec, _ = circuit_breaker.evaluate_tool_call(
            "call_mcp_tool",
            {"ToolName": "peer_exec", "Arguments": {"command": "wipefs -a /dev/sda"}},
        )
        self.assertEqual(dec, "deny")

    def test_allows_safe_commands(self) -> None:
        safe = [
            "rm -rf /tmp/build-cache",
            "git status --short",
            "hyprctl monitors -j",
            "wpctl status",
            "python3 -m unittest discover",
        ]
        for cmd in safe:
            dec, reason = circuit_breaker.evaluate_tool_call("run_command", {"CommandLine": cmd})
            self.assertEqual(dec, "allow", f"Expected allow for: {cmd} (got {dec}: {reason})")


class TestOmarchyBridgeMCP(unittest.TestCase):
    def test_tools_catalog_matches_handlers(self) -> None:
        self.assertEqual(len(omarchy_bridge_mcp.TOOLS), 8)
        tool_names = {t["name"] for t in omarchy_bridge_mcp.TOOLS}
        self.assertEqual(tool_names, set(omarchy_bridge_mcp.HANDLERS.keys()))

    def test_search_files_finds_temp_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "hypr_widget_probe.txt"
            sample.write_text("omarchy-wayland-bridge-probe\n", encoding="utf-8")
            res = omarchy_bridge_mcp.tool_search_files({"query": "hypr_widget_probe", "path": tmp, "mode": "filename"})
            self.assertTrue(res["ok"])
            self.assertGreaterEqual(res["count"], 1)
            self.assertTrue(any("hypr_widget_probe.txt" in m for m in res["matches"]))

    def test_handle_tool_returns_mcp_text_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "alpha_probe.py").write_text("print(1)\n", encoding="utf-8")
            res = omarchy_bridge_mcp.handle_tool("omarchy_search_files", {"query": "alpha_probe", "path": tmp})
            self.assertIn("content", res)
            parsed = json.loads(res["content"][0]["text"])
            self.assertTrue(parsed["ok"])
            self.assertGreaterEqual(parsed["count"], 1)


if __name__ == "__main__":
    unittest.main()
