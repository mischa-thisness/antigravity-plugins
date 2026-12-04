#!/usr/bin/env python3
"""Unit tests for Homelab Stack, Peer Mesh & Tailscale (`homelab-hub` v2.2.0)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import homelab_config as hcfg  # noqa: E402
import netops_core as core  # noqa: E402
import netops_inspect as inspect_mod  # noqa: E402


class TestHomelabConfig(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_env = dict(os.environ)
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.cfg_path = self.tmp_dir / "config.json"
        os.environ["HOMELAB_CONFIG_PATH"] = str(self.cfg_path)
        for k in (
            "HOMELAB_STACK_NAME",
            "HOMELAB_PVE_HOST",
            "HOMELAB_ROUTER_HOST",
            "HOMELAB_AP_HOST",
            "NANO_HOST",
            "AGH_BASE_URL",
        ):
            os.environ.pop(k, None)
        hcfg.invalidate_cache()

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._orig_env)
        hcfg.invalidate_cache()
        self._tmp.cleanup()

    def test_unconfigured_defaults_disable_hardware_cleanly(self) -> None:
        cfg = hcfg.load_config(force=True)
        self.assertFalse(cfg["_meta"]["configured"])
        self.assertFalse(hcfg.is_node_enabled("hypervisor"))
        self.assertFalse(hcfg.is_node_enabled("router"))
        self.assertFalse(hcfg.is_node_enabled("ap"))
        self.assertFalse(hcfg.is_node_enabled("kvm"))
        ui = hcfg.get_public_ui_meta()
        self.assertFalse(ui["configured"])
        self.assertFalse(ui["any_hardware_enabled"])

    def test_scaffold_and_validate_example_config(self) -> None:
        res = hcfg.scaffold_config(self.cfg_path)
        self.assertTrue(res["ok"])
        self.assertTrue(res["created"])
        self.assertTrue(self.cfg_path.is_file())

        # Second scaffold without overwrite must be non-destructive
        res2 = hcfg.scaffold_config(self.cfg_path, overwrite=False)
        self.assertTrue(res2["ok"])
        self.assertFalse(res2["created"])

        val = hcfg.validate_config()
        self.assertTrue(val["ok"])
        self.assertTrue(val["configured"])
        self.assertIn("hypervisor", val["enabled_nodes"])
        self.assertIn("router", val["enabled_nodes"])

    def test_env_overrides_and_redaction(self) -> None:
        os.environ["HOMELAB_STACK_NAME"] = "Lab Alpha"
        os.environ["HOMELAB_PVE_HOST"] = "pve-alpha"
        hcfg.invalidate_cache()
        cfg = hcfg.load_config(force=True)
        self.assertEqual(cfg["stack"]["name"], "Lab Alpha")
        self.assertTrue(cfg["nodes"]["hypervisor"]["enabled"])
        self.assertEqual(cfg["nodes"]["hypervisor"]["ssh_host"], "pve-alpha")

        redacted = hcfg.redact_config({"token": "secret123", "nested": {"api_key": "abc"}, "safe": "ok"})
        self.assertEqual(redacted["token"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["api_key"], "[REDACTED]")
        self.assertEqual(redacted["safe"], "ok")

    def test_partial_stack_posture_ignores_disabled_nodes(self) -> None:
        self.cfg_path.write_text(
            json.dumps(
                {
                    "stack": {"name": "Mini Lab", "lan_cidr": "10.20.0.0/24", "iot_cidr": "10.20.1.0/24"},
                    "nodes": {
                        "hypervisor": {"enabled": True, "label": "PVE Mini", "ssh_host": "pve", "ip": "10.20.0.2"},
                        "router": {"enabled": False},
                        "ap": {"enabled": False},
                        "kvm": {"enabled": False},
                    },
                }
            ),
            encoding="utf-8",
        )
        hcfg.invalidate_cache()
        pve = {
            "enabled": True,
            "online": True,
            "rtt_ms": 1.2,
            "cpu": {"package_temp_c": 44.0},
            "flash_guards": {"zero_swap": True, "root_noatime": True, "ssd_noatime": True, "fstrim_timer": "active"},
            "security": {"pve_firewall_status": "Status: enabled/running", "pve_firewall_policy_in": "DROP", "vmbr0_has_ip": False, "sshd_password_auth": "no"},
            "nics": [{"iface": "nic0", "operstate": "up", "speed_mbps": 2500, "rx_errors": 0, "tx_errors": 0}],
            "listeners": [{"node": "pve", "port": 22, "expected": True}],
        }
        zima = {"enabled": False, "online": False}
        slate = {"enabled": False, "online": False}
        nano = {"enabled": False, "online": False}
        posture = core.evaluate_posture(pve, zima, slate, nano, [])
        self.assertEqual(posture["scores"]["reliability"]["score"], 100)
        self.assertEqual(posture["scores"]["security"]["score"], 100)
        self.assertEqual(posture["scores"]["performance"]["score"], 100)
        self.assertEqual(posture["scores"]["reliability"]["fail"], 0)

    def test_cidr_scope_classification_is_config_driven(self) -> None:
        self.cfg_path.write_text(
            json.dumps(
                {
                    "stack": {
                        "lan_cidr": "10.77.0.0/24",
                        "iot_cidr": "10.77.20.0/24",
                        "upstream_cidr": "192.168.99.0/24",
                    }
                }
            ),
            encoding="utf-8",
        )
        hcfg.invalidate_cache()
        self.assertEqual(inspect_mod.classify_ip_scope("10.77.0.15"), "homelab-lan")
        self.assertEqual(inspect_mod.classify_ip_scope("10.77.20.42"), "iot-vlan")
        self.assertEqual(inspect_mod.classify_ip_scope("192.168.99.1"), "upstream-lan")
        self.assertEqual(inspect_mod.classify_ip_scope("100.64.1.2"), "tailscale")
        self.assertEqual(inspect_mod.classify_ip_scope("1.1.1.1"), "public")


class TestMcpStdioProtocol(unittest.TestCase):
    def test_mcp_initialize_tools_and_config_tool(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ)
            env["HOMELAB_CONFIG_PATH"] = str(Path(td) / "config.json")
            env["PYTHONUTF8"] = "1"
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "homelab_config", "arguments": {"action": "validate"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "ui://homelab-hub/dashboard.html"}},
            ]
            stdin_data = "".join(json.dumps(r) + "\n" for r in reqs)
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "homelab_hub_mcp.py")],
                input=stdin_data,
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            resps = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            self.assertEqual(len(resps), 4)
            self.assertEqual(resps[0]["result"]["serverInfo"]["name"], "homelab-hub_netops")
            tools = {t["name"] for t in resps[1]["result"]["tools"]}
            self.assertIn("open_homelab_hub", tools)
            self.assertIn("homelab_config", tools)
            self.assertIn("peer_activity", tools)
            self.assertIn("ts_devices_list", tools)
            self.assertGreaterEqual(len(tools), 40)
            cfg_sc = resps[2]["result"]["structuredContent"]
            self.assertIn("enabled_nodes", cfg_sc)
            html = resps[3]["result"]["contents"][0]["text"]
            self.assertIn("<!doctype html>", html.lower())


if __name__ == "__main__":
    unittest.main()
