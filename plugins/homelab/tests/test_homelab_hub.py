#!/usr/bin/env python3
"""Unit tests for Homelab, UniFi VLAN Switch, Deep Analytics Sensor, Smart Home, Peer Mesh & Tailscale (`homelab` v2.8.0)."""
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
import net_sensor_core as ns_mod  # noqa: E402
import netops_core as core  # noqa: E402
import netops_inspect as inspect_mod  # noqa: E402
import smart_home_core as sh_mod  # noqa: E402
import unifi_switch_core as unifi_mod  # noqa: E402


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
            "HA_URL",
            "HOMELAB_HA_URL",
            "HA_TOKEN",
            "HOMELAB_HA_TOKEN",
            "HOMELAB_SENSOR_IP",
            "HOMELAB_SENSOR_URL",
            "HOMELAB_SENSOR_VLOGS_URL",
            "HOMELAB_UNIFI_URL",
            "UNIFI_CONTROLLER_URL",
            "UNIFI_USER",
            "UNIFI_PASS",
            "HOMELAB_MODEM_URL",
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

    def test_vzdump_and_mzima_brain_posture_checks(self) -> None:
        self.cfg_path.write_text(
            json.dumps(
                {
                    "stack": {"name": "Mini Lab", "lan_cidr": "10.20.0.0/24"},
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
            "vzdump_backups": [{"file": "vzdump-qemu-100-2026_12_12.vma.zst", "vmid": 100, "size_mb": 38.3, "age_hours": 2.0}],
            "auto_snapshots_timer": "active",
            "mzima_brain": {
                "present": True,
                "watchdog": {"passed": 10, "total": 10, "failing": [], "age_minutes": 3.0},
                "restic": {"snapshot_count": 1, "latest_id": "1c12e0ad", "age_hours": 1.5},
            },
        }
        posture = core.evaluate_posture(pve, {"enabled": False}, {"enabled": False}, {"enabled": False}, [])
        ids = {c["id"]: c["status"] for c in posture["checks"]}
        self.assertEqual(ids.get("rel_pve_backups"), "pass")
        self.assertEqual(ids.get("rel_mzima_watchdog"), "pass")
        self.assertEqual(posture["scores"]["reliability"]["score"], 100)

    def test_clean_agy_version_strips_glog_noise(self) -> None:
        import peer_mesh_core as pm
        self.assertEqual(pm._clean_agy_version("1.5.30"), "1.5.30")
        self.assertEqual(
            pm._clean_agy_version("ERROR: logging before google.Init: I1212 22:25:33.631987 1 server_zerog.go:66] Initialized Android"),
            "",
        )
        self.assertEqual(pm._clean_agy_version("ERROR: logging before google.Init\n1.5.30"), "1.5.30")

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

    def test_smart_home_disabled_default_and_prefs_and_network_enrichment(self) -> None:
        self.assertFalse(sh_mod.is_enabled())
        snap = sh_mod.collect_smart_home(force=True, include_history=False)
        self.assertFalse(snap["enabled"])
        self.assertFalse(snap["online"])

        # Enable smart_home with custom temp prefs file
        prefs_path = self.tmp_dir / "lights_prefs.json"
        self.cfg_path.write_text(
            json.dumps(
                {
                    "stack": {"lan_cidr": "10.50.0.0/24", "iot_cidr": "10.50.1.0/24", "iot_vlan_label": "VLAN 20 IoT"},
                    "smart_home": {
                        "enabled": True,
                        "base_url": "http://10.50.0.6",
                        "prefs_file": str(prefs_path),
                        "utility_rate_per_kwh": 0.14,
                        "circuit_limit_watts": 1800.0,
                    },
                }
            ),
            encoding="utf-8",
        )
        hcfg.invalidate_cache()
        self.assertTrue(sh_mod.is_enabled())
        saved = sh_mod.save_prefs({"LockedPlugs": ["switch.plug_a"], "UtilityRatePerKwh": 0.15})
        self.assertEqual(saved["LockedPlugs"], ["switch.plug_a"])
        self.assertEqual(saved["UtilityRatePerKwh"], 0.15)
        reloaded = sh_mod.load_prefs()
        self.assertEqual(reloaded["LockedPlugs"], ["switch.plug_a"])

        # Test Wi-Fi RSSI + OpenWrt local-only enrichment
        fake_sh = {
            "online": True,
            "summary": {},
            "bulbs": [{"ip": "10.50.1.50", "mac": "aa:bb:cc:dd:ee:01"}],
            "plugs": [{"ip": "10.50.1.54", "mac": "aa:bb:cc:dd:ee:02"}],
        }
        fake_slate = {
            "stations": [
                {"link_mac": "aa:bb:cc:dd:ee:01", "rssi_dbm": -42, "snr": 50, "mode": "11NG_HT20", "band": "2.4 GHz IoT"},
                {"link_mac": "aa:bb:cc:dd:ee:02", "rssi_dbm": -25, "snr": 67, "mode": "11NG_HT20", "band": "2.4 GHz IoT"},
            ]
        }
        fake_flows = [
            {"src_ip": "10.50.0.6", "dst_ip": "10.50.1.50", "dst_scope": "iot-vlan"},
            {"src_ip": "10.50.0.6", "dst_ip": "10.50.1.54", "dst_scope": "iot-vlan"},
        ]
        enriched = sh_mod.enrich_snapshot_network(fake_sh, slate=fake_slate, zima={}, flows=fake_flows)
        self.assertEqual(enriched["bulbs"][0]["wifi"]["rssi_dbm"], -42)
        self.assertEqual(enriched["plugs"][0]["wifi"]["rssi_dbm"], -25)
        self.assertEqual(enriched["bulbs"][0]["network"]["vlan"], "VLAN 20 IoT")
        self.assertTrue(enriched["summary"]["all_local_only"])

        # Confirm firmware restart button requires confirm=true
        res_guard = sh_mod.configure_entity("press_button", entity_id="button.plug_a_restart_firmware", confirm=False)
        self.assertFalse(res_guard["ok"])
        self.assertIn("confirm=true", res_guard["error"])

    def test_net_sensor_defaults_safety_gates_and_posture(self) -> None:
        self.assertFalse(ns_mod.is_enabled())
        snap = ns_mod.collect_net_sensor(force=True)
        self.assertFalse(snap["enabled"])
        self.assertFalse(snap["online"])

        self.cfg_path.write_text(
            json.dumps(
                {
                    "stack": {"name": "Lab Sensor", "lan_cidr": "10.60.0.0/24"},
                    "net_sensor": {
                        "enabled": True,
                        "label": "Passive SPAN Sensor",
                        "ip": "10.60.0.8",
                        "ctid": 104,
                        "pve_ssh_host": "pve",
                    },
                }
            ),
            encoding="utf-8",
        )
        hcfg.invalidate_cache()
        self.assertTrue(ns_mod.is_enabled())
        val = hcfg.validate_config()
        self.assertTrue(val["ok"])

        # Confirmation gates & allowlists must reject unconfirmed/disallowed mutations cleanly
        g_mitm = ns_mod.control_sensor("mitmproxy_start", confirm=False)
        self.assertFalse(g_mitm["ok"])
        self.assertIn("confirm=true", g_mitm["error"])

        g_prune = ns_mod.control_sensor("pcap_prune", target_gb=15, confirm=False)
        self.assertFalse(g_prune["ok"])
        self.assertIn("confirm=true", g_prune["error"])

        g_stop = ns_mod.control_sensor("service_action", service="zeek", op="stop", confirm=False)
        self.assertFalse(g_stop["ok"])
        self.assertIn("confirm=true", g_stop["error"])

        g_bad_svc = ns_mod.control_sensor("service_action", service="sshd", op="restart")
        self.assertFalse(g_bad_svc["ok"])
        self.assertIn("allowlist", g_bad_svc["error"])

        g_bad_bpf = ns_mod.extract_time_machine_pcap(bpf_filter="host 1.1.1.1; rm -rf /")
        self.assertFalse(g_bad_bpf["ok"])
        self.assertIn("disallowed", g_bad_bpf["error"])

        # Verify structured tshark line parser
        parsed = ns_mod._parse_tshark_lines(["0.012\t10.60.0.12\t1.1.1.1\tTLSv1.3\t517\texample.com\t\tClient Hello"])
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["tls_sni"], "example.com")
        self.assertEqual(parsed[0]["length"], 517)

        # Verify posture checks: healthy vs IOC hit fail + mitmproxy active warn
        healthy_ns = {
            "enabled": True,
            "online": True,
            "rtt_ms": 42.0,
            "label": "Passive SPAN Sensor",
            "services": {s: "active" for s in ns_mod.CORE_SERVICES},
            "baseline": {"ioc_ips": 5, "ioc_cidrs": 1700},
            "summary": {
                "services_up": len(ns_mod.CORE_SERVICES),
                "services_total": len(ns_mod.CORE_SERVICES),
                "rx_packets": 500000,
                "rx_dropped": 0,
                "eth1_pps": 320.0,
                "eth1_mbps": 2.4,
                "ssd_free_gb": 1500.0,
                "pcap_gb": 12.0,
                "pcap_cap_gb": 80.0,
                "pcap_retention_hours": 9.5,
                "pcap_files": 10,
                "ioc_hits_count": 0,
                "mitmproxy_active": False,
            },
        }
        p_ok = core.evaluate_posture({"enabled": False}, {"enabled": False}, {"enabled": False}, {"enabled": False}, [], net_sensor=healthy_ns)
        ids_ok = {c["id"]: c["status"] for c in p_ok["checks"]}
        self.assertEqual(ids_ok.get("rel_sensor_online"), "pass")
        self.assertEqual(ids_ok.get("rel_sensor_span"), "pass")
        self.assertEqual(ids_ok.get("sec_sensor_ioc"), "pass")
        self.assertNotIn("sec_sensor_mitmproxy", ids_ok)

        alert_ns = json.loads(json.dumps(healthy_ns))
        alert_ns["summary"]["ioc_hits_count"] = 2
        alert_ns["summary"]["mitmproxy_active"] = True
        p_bad = core.evaluate_posture({"enabled": False}, {"enabled": False}, {"enabled": False}, {"enabled": False}, [], net_sensor=alert_ns)
        ids_bad = {c["id"]: c["status"] for c in p_bad["checks"]}
        self.assertEqual(ids_bad.get("sec_sensor_ioc"), "fail")
        self.assertEqual(ids_bad.get("sec_sensor_mitmproxy"), "warn")

    def test_unifi_switch_defaults_safety_gates_and_posture(self) -> None:
        self.assertFalse(unifi_mod.is_enabled())
        snap = unifi_mod.collect_unifi_switch(force=True)
        self.assertFalse(snap["enabled"])
        self.assertFalse(snap["online"])

        self.cfg_path.write_text(
            json.dumps(
                {
                    "stack": {"name": "Lab Switch", "lan_cidr": "10.60.0.0/24"},
                    "unifi_switch": {
                        "enabled": True,
                        "label": "Modem-Room Flex 2.5G",
                        "controller_url": "https://10.60.0.9:8443",
                        "site": "default",
                        "switch_ip": "10.60.99.2",
                        "controller_ctid": 105,
                        "cable_modem": {"enabled": True, "url": "http://192.168.100.1"},
                    },
                }
            ),
            encoding="utf-8",
        )
        hcfg.invalidate_cache()
        self.assertTrue(unifi_mod.is_enabled())
        val = hcfg.validate_config()
        self.assertTrue(val["ok"])

        # Confirmation gates must reject unconfirmed destructive actions cleanly
        g_reboot = unifi_mod.control_unifi_switch("restart_switch", confirm=False)
        self.assertFalse(g_reboot["ok"])
        self.assertIn("confirm=true", g_reboot["error"])

        g_ctrl = unifi_mod.control_unifi_switch("controller_service", op="stop", confirm=False)
        self.assertFalse(g_ctrl["ok"])
        self.assertIn("confirm=true", g_ctrl["error"])

        g_del = unifi_mod.control_unifi_switch("delete_vlan", vlan=30, confirm=False)
        self.assertFalse(g_del["ok"])
        self.assertIn("confirm=true", g_del["error"])

        g_port_off = unifi_mod.control_unifi_switch("configure_port", port_idx=1, enable=False, confirm=False)
        self.assertFalse(g_port_off["ok"])
        self.assertIn("confirm=true", g_port_off["error"])

        # Posture checks: healthy vs upstream TX warning & auto-upgrade warning
        healthy_uf = {
            "enabled": True,
            "online": True,
            "controller_online": True,
            "rtt_ms": 14.2,
            "label": "Modem-Room Flex 2.5G",
            "switch": {"name": "Modem-Room-Flex-2.5G", "model": "USW-Flex-2.5G-5", "version": "2.1.8", "state": 1, "ip": "10.60.99.2"},
            "site_settings": {"auto_upgrade": False},
            "ports": [
                {"port_idx": 1, "name": "Modem WAN", "up": True, "speed_mbps": 2500, "rx_errors": 0, "tx_errors": 0, "rx_dropped": 0, "tx_dropped": 0},
                {"port_idx": 2, "name": "Downstream AP", "up": True, "speed_mbps": 2500, "rx_errors": 0, "tx_errors": 0, "rx_dropped": 0, "tx_dropped": 0},
                {"port_idx": 3, "name": "Router Trunk", "up": True, "speed_mbps": 2500, "rx_errors": 0, "tx_errors": 0, "rx_dropped": 0, "tx_dropped": 0},
            ],
            "summary": {"ports_up": 3, "ports_total": 5, "max_speed_mbps": 2500, "total_errors": 0, "total_dropped": 0},
            "cable_modem": {
                "enabled": True,
                "online": True,
                "label": "DOCSIS 3.1 Modem",
                "link_speed": "2500Mbps",
                "link_duplex": "Full",
                "downstream": {"channels": 32, "snr_min_db": 37.6, "snr_max_db": 39.0, "uncorrectables": 0},
                "upstream": {"channels": 4, "power_max_dbmv": 45.5, "tx_power_warn": False},
            },
        }
        p_ok = core.evaluate_posture({"enabled": False}, {"enabled": False}, {"enabled": False}, {"enabled": False}, [], unifi_switch=healthy_uf)
        ids_ok = {c["id"]: c["status"] for c in p_ok["checks"]}
        self.assertEqual(ids_ok.get("rel_unifi_online"), "pass")
        self.assertEqual(ids_ok.get("perf_unifi_errors"), "pass")
        self.assertEqual(ids_ok.get("rel_unifi_auto_upgrade"), "pass")
        self.assertEqual(ids_ok.get("rel_modem_rf_ds"), "pass")
        self.assertEqual(ids_ok.get("perf_modem_rf_us"), "pass")

        warn_uf = json.loads(json.dumps(healthy_uf))
        warn_uf["site_settings"]["auto_upgrade"] = True
        warn_uf["cable_modem"]["upstream"]["power_max_dbmv"] = 51.0
        warn_uf["cable_modem"]["upstream"]["tx_power_warn"] = True
        p_warn = core.evaluate_posture({"enabled": False}, {"enabled": False}, {"enabled": False}, {"enabled": False}, [], unifi_switch=warn_uf)
        ids_warn = {c["id"]: c["status"] for c in p_warn["checks"]}
        self.assertEqual(ids_warn.get("rel_unifi_auto_upgrade"), "warn")
        self.assertEqual(ids_warn.get("perf_modem_rf_us"), "warn")

    def test_parse_router_edge_telemetry_internet_and_downstream(self) -> None:
        raw = "\n".join([
            "===SEC:WAN_ADDR===",
            "eth0.10@eth0     UP             198.51.100.42/24",
            "===SEC:WAN_LINK===",
            "17: eth0.10@eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc cake state UP mode DEFAULT group default qlen 1000",
            "    RX:   bytes  packets errors dropped  missed   mcast",
            "    80000000000 45000000      0       0       0    1000",
            "    TX:   bytes  packets errors dropped carrier collsns",
            "    12000000000 25000000      0       0       0       0",
            "===SEC:WAN_ROUTE===",
            "default via 198.51.100.1 dev eth0.10 proto static metric 10",
            "===SEC:WAN_PING===",
            "2 packets transmitted, 2 packets received, 0% packet loss",
            "round-trip min/avg/max = 14.200/16.400/18.600 ms",
            "===SEC:WAN_CAKE===",
            "qdisc cake 800e: root refcnt 2 bandwidth 9500Kbit besteffort dual-srchost nat",
            " Sent 1000000 bytes 1000 pkt (dropped 12, overlimits 34 requeues 0)",
            " backlog 0b 0p requeues 0",
            "  pk_delay 6.25ms",
            "  av_delay 2.10ms",
            "===SEC:CT_TOTAL===",
            "200",
            "===SEC:DR_ADDR===",
            "eth0.30@eth0     UP             10.60.30.1/24",
            "===SEC:DR_LINK===",
            "18: eth0.30@eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group default qlen 1000",
            "    RX:   bytes  packets errors dropped  missed   mcast",
            "     4000000000  7000000      0       0       0     500",
            "    TX:   bytes  packets errors dropped carrier collsns",
            "    32000000000 15000000      0       0       0       0",
            "===SEC:DR_NEIGH===",
            "10.60.30.7 lladdr aa:bb:cc:dd:ee:ff REACHABLE",
            "===SEC:DR_DHCP===",
            "1700043200 aa:bb:cc:dd:ee:ff 10.60.30.7 eero *",
            "===SEC:DR_PING===",
            "2 packets transmitted, 2 packets received, 0% packet loss",
            "round-trip min/avg/max = 0.510/0.610/0.710 ms",
            "===SEC:DR_CT===",
            "ipv4 2 tcp 6 7000 ESTABLISHED src=10.60.30.7 dst=1.1.1.1 sport=50000 dport=443 [ASSURED]",
            "ipv4 2 tcp 6 7000 ESTABLISHED src=10.60.30.7 dst=8.8.8.8 sport=50001 dport=443 [ASSURED]",
            "ipv4 2 udp 17 120 src=10.60.30.7 dst=1.1.1.1 sport=50002 dport=53",
            "===SEC:NFT_EERO===",
            'ip daddr { 10.0.0.0/8 } counter packets 512 bytes 42000 jump drop_to_wan comment "!fw4: Drop-Eero-to-RFC1918"',
            'iifname "eth0.30" counter packets 200 bytes 18000 drop comment "!fw4: drop eero_feed"',
            'ip daddr { 10.0.0.0/8 } counter packets 999 bytes 88000 jump drop_to_wan comment "!fw4: Drop-LAN-to-HouseEero-RFC1918"',
            'udp sport 68 udp dport 67 counter packets 4 bytes 1200 accept comment "!fw4: Allow-Eero-DHCP"',
            'meta l4proto icmp counter packets 11 bytes 900 accept comment "!fw4: Allow-Eero-ICMP"',
        ])
        parsed = unifi_mod._parse_router_edge_telemetry(raw, "eth0.10", "eth0.30", "10.60.30.7", now_wall=1700000000.0, now_mono=100.0)
        self.assertTrue(parsed["ok"])
        inet = parsed["internet_uplink"]
        self.assertTrue(inet["online"])
        self.assertEqual(inet["wan_ip"], "198.51.100.42/24")
        self.assertEqual(inet["gateway_ip"], "198.51.100.1")
        self.assertEqual(inet["rtt_avg_ms"], 16.4)
        self.assertEqual(inet["jitter_ms"], 4.4)
        self.assertTrue(inet["sqm_cake"]["enabled"])
        self.assertEqual(inet["sqm_cake"]["bandwidth"], "9500Kbit")
        self.assertEqual(inet["sqm_cake"]["pk_delay_ms"], 6.25)

        dr = parsed["downstream_edge"]
        self.assertTrue(dr["online"])
        self.assertEqual(dr["mac"], "aa:bb:cc:dd:ee:ff")
        self.assertEqual(dr["arp_state"], "REACHABLE")
        self.assertEqual(dr["dhcp_hostname"], "eero")
        self.assertEqual(dr["dhcp_lease_expires_in_s"], 43200)
        self.assertEqual(dr["rtt_avg_ms"], 0.61)
        self.assertEqual(dr["active_flows"], 3)
        self.assertEqual(dr["tcp_flows"], 2)
        self.assertEqual(dr["udp_flows"], 1)
        self.assertEqual(dr["flows_share_pct"], 1.5)
        self.assertEqual(dr["top_ports"][0]["port"], 443)
        self.assertEqual(dr["top_ports"][0]["count"], 2)
        self.assertTrue(dr["isolation_verified"])
        self.assertEqual(dr["rfc1918_blocked_pkts"], 512)
        self.assertEqual(dr["input_dropped_pkts"], 200)
        self.assertEqual(dr["lan_to_eero_blocked_pkts"], 999)
        self.assertEqual(dr["dhcp_allowed_pkts"], 4)
        self.assertEqual(dr["icmp_allowed_pkts"], 11)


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
                {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "ui://homelab/dashboard.html"}},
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
            # Tool calls run on their own thread, so answers may arrive in any order.
            resps = sorted((json.loads(line) for line in proc.stdout.splitlines() if line.strip()), key=lambda r: r["id"])
            self.assertEqual(len(resps), 4)
            self.assertEqual(resps[0]["result"]["serverInfo"]["name"], "homelab_netops")
            tools = {t["name"] for t in resps[1]["result"]["tools"]}
            self.assertIn("open_homelab_hub", tools)
            self.assertIn("homelab_config", tools)
            self.assertIn("smarthome_status", tools)
            self.assertIn("smarthome_light_control", tools)
            self.assertIn("smarthome_plug_control", tools)
            self.assertIn("smarthome_entity_config", tools)
            self.assertIn("netops_sensor_status", tools)
            self.assertIn("netops_sensor_device", tools)
            self.assertIn("netops_sensor_pcap", tools)
            self.assertIn("netops_sensor_query", tools)
            self.assertIn("netops_sensor_control", tools)
            self.assertIn("netops_unifi_status", tools)
            self.assertIn("netops_unifi_control", tools)
            self.assertIn("peer_activity", tools)
            self.assertIn("ts_devices_list", tools)
            self.assertGreaterEqual(len(tools), 59)
            cfg_sc = resps[2]["result"]["structuredContent"]
            self.assertIn("enabled_nodes", cfg_sc)
            html = resps[3]["result"]["contents"][0]["text"]
            self.assertIn("<!doctype html>", html.lower())
            self.assertIn("pane-home", html)
            self.assertIn("pane-sensor", html)
            self.assertIn("pane-unifi", html)
            self.assertIn("hlGlossaryBackdrop", html)
            self.assertIn("hlSmartTip", html)
            self.assertIn("ovPatchPanel", html)
            self.assertIn("meshConstellationWrap", html)
            self.assertIn("deep_sensor", html)
            self.assertIn("dns_shield_prism", html)
            self.assertIn("unifi_flex_mini", html)
            self.assertIn("cable_modem", html)
            self.assertIn("wan_eero", html)
            self.assertIn("internet-modem", html)
            self.assertIn("uf-eero-panel", html)
            self.assertIn("nano-zima-hid", html)


if __name__ == "__main__":
    unittest.main()
