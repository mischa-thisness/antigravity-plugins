#!/usr/bin/env python3
"""
Homelab — Unified Network Command, UniFi VLAN Switch, Deep Analytics Sensor, Smart Home, Peer Mesh Monitor & Tailscale MCP App Server (`homelab_netops` v2.9.0 — SEP-1865).

Pure Python 3.10+ stdlib stdio MCP server supporting both newline-delimited JSON-RPC
and Content-Length framed transport. Exposes an interactive side-pane + global sidebar
dashboard (`ui://homelab/dashboard.html`) uniting config-driven homelab telemetry
(Proxmox VE, OpenWrt + AdGuard Home, GL.iNet Wi-Fi AP, NanoKVM-Pro OOB KVM, RAM-only
packet dissector, inline Antigravity AI) with Peer Mesh Live Monitor & Tailscale Control Plane.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stdin, "reconfigure"):
    try:
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import homelab_config as hcfg  # noqa: E402
import net_sensor_core as ns_mod  # noqa: E402
import netops_ai as ai_mod  # noqa: E402
import netops_core as core  # noqa: E402
import netops_inspect as inspect_mod  # noqa: E402
import peer_mesh_core as mesh_mod  # noqa: E402
import smart_home_core as sh_mod  # noqa: E402
import tailscale_core as ts_mod  # noqa: E402
import ultra_fleet_core as ultra_mod  # noqa: E402
import unifi_switch_core as unifi_mod  # noqa: E402

SERVER_NAME = "homelab_netops"
SERVER_VERSION = "2.9.0"
APP_URI = "ui://homelab/dashboard.html"
UI_HTML_PATH = Path(os.environ.get("HOMELAB_HUB_UI_HTML") or (SCRIPT_DIR / "dashboard_ui.html"))
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

PANE_META = {
    "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Homelab"},
            {"type": "global", "title": "Homelab"},
        ]
    },
}
MODEL_AND_APP = {"ui": {"visibility": ["model", "app"]}}
APP_ONLY = {"ui": {"visibility": ["app"]}}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "open_homelab_hub",
        "description": (
            "Open the unified Homelab, Smart Home, Peer Mesh & Tailscale NOC dashboard in the side pane or sidebar: "
            "live topology, security/performance/reliability scoring, Home Assistant-level smart bulb & smart plug "
            "control/configuration/24h power analytics, Peer Mesh live remote jobs/SSH/mobile edge controls, "
            "Proxmox VE + OpenWrt + AdGuard Home telemetry, GL.iNet Wi-Fi AP & thermal/fan controls, "
            "NanoKVM-Pro OOB live screenshot & ISO/HID cockpit, live flow/DNS correlation, RAM-only packet "
            "capture dissector, and inline Antigravity AI."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tab": {
                    "type": "string",
                    "enum": ["overview", "home", "mesh", "zima", "unifi", "slate", "nano", "sensor", "inspect", "tune", "services"],
                    "description": "Optional initial tab (default: overview; use 'unifi' for Ubiquiti Flex Mini 2.5G switch & Cable Modem, 'sensor' for Deep Analytics SPAN/Zeek/JA4+/Time-Machine PCAP/LogsQL, 'home' for Smart Home bulbs/plugs, 'mesh' for Peer Mesh Live Monitor).",
                },
                "mesh_peer": {
                    "type": "string",
                    "description": "Optional initial peer filter when opening the 'mesh' tab (e.g. 'all', 'mac-host', 'win-host').",
                },
                "force": {
                    "type": "boolean",
                    "description": "Bypass short TTL cache and force fresh live probes across configured nodes and mesh peers.",
                },
            },
        },
        "_meta": PANE_META,
    },
    {
        "name": "homelab_status",
        "description": (
            "Return a concise live operational status across all enabled homelab nodes (Proxmox VE hypervisor, "
            "OpenWrt router + AdGuard Home, GL.iNet Wi-Fi AP, Sipeed NanoKVM-Pro OOB KVM) and Peer Mesh: "
            "online health, Security/Performance/Reliability scores, thermals, NICs, active flows, Wi-Fi stations, "
            "findings, and actionable tuning recommendations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "description": "Force fresh live SSH & API probes."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "homelab_config",
        "description": (
            "Inspect (secrets redacted), validate, or scaffold `~/.config/homelab/config.json` from "
            "`config.example.json` so any user can customize their Proxmox, OpenWrt, AdGuard Home, Wi-Fi AP, "
            "NanoKVM-Pro, Peer Mesh, and Tailscale topology."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["get", "validate", "scaffold"],
                    "default": "get",
                    "description": "'get' returns redacted active config, 'validate' checks CIDRs/SSH/auth readiness, 'scaffold' creates ~/.config/homelab/config.json from config.example.json.",
                },
                "overwrite": {
                    "type": "boolean",
                    "default": False,
                    "description": "Only used with action='scaffold' to overwrite an existing config.json.",
                },
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_threat_hunt",
        "description": (
            "Run a comprehensive Antigravity AI Threat Hunt across your configured homelab network stack: "
            "correlates live OpenWrt conntrack flows with AdGuard Home DNS answers and ASN/Org/Country "
            "ownership, captures & dissects live bounded RAM-only packets (TLS ClientHello SNI, DNS, HTTP, "
            "TCP flags), scans unexpected open sockets across enabled nodes, and runs deterministic DFIR "
            "anomaly detectors to deliver a structured forensic bundle for AI threat classification."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "capture_seconds": {"type": "integer", "minimum": 0, "maximum": 12, "default": 4, "description": "Seconds of live RAM-only packet capture (0 to skip live capture)."},
                "max_packets": {"type": "integer", "minimum": 20, "maximum": 400, "default": 120, "description": "Maximum packets to capture and dissect."},
                "interface": {"type": "string", "default": "any", "description": "Router interface to capture on (e.g. 'any', 'eth0', 'eth1', 'tailscale0')."},
                "bpf_filter": {"type": "string", "description": "Optional validated BPF filter expression (e.g. 'host 192.168.1.50')."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_snapshot",
        "description": "App-only live refresh snapshot for the Homelab Network Command UI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean"},
                "include_asn": {"type": "boolean"},
            },
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "netops_packet_capture",
        "description": (
            "Run a bounded, zero-flash-wear live packet capture on your configured OpenWrt router (`zima`) or Wi-Fi AP (`slate`), "
            "streaming binary PCAP over stdout and dissecting Ethernet/IPv4/IPv6/TCP/UDP/ICMP/ARP + "
            "TLS ClientHello SNI, DNS QNAME/RCODE, HTTP Host/Method, top talkers, and optional local PCAP save."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "vantage": {"type": "string", "enum": ["zima", "slate"], "default": "zima"},
                "interface": {"type": "string", "default": "eth0", "description": "zima: eth0|eth1|eth1.20|tailscale0|any; slate: br-lan|br-iot|mld0|eth0|wlan12|wlan02|wlan06|any"},
                "preset": {"type": "string", "enum": ["all", "suspicious", "dns", "tls_sni", "http", "iot", "syn_scans", "tailscale"], "default": "all"},
                "bpf_filter": {"type": "string", "description": "Optional custom validated BPF filter (overrides preset)."},
                "max_packets": {"type": "integer", "minimum": 10, "maximum": 500, "default": 120},
                "duration_s": {"type": "integer", "minimum": 1, "maximum": 15, "default": 5},
                "save_pcap": {"type": "boolean", "default": False, "description": "Save raw .pcap locally under ~/.cache/homelab/captures/."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_flows_detail",
        "description": (
            "Query live correlated conntrack flows on your configured OpenWrt router with AdGuard DNS resolution and ASN/Country "
            "enrichment, optionally filtered by source device, destination, port, protocol, or suspicious-only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "search": {"type": "string", "description": "Substring filter on device name, IP, domain, org, or service."},
                "suspicious_only": {"type": "boolean", "default": False},
                "public_only": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "minimum": 10, "maximum": 250, "default": 80},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_adguard_control",
        "description": (
            "Inspect or adjust AdGuard Home on your configured router: toggle protection, filtering, DNSSEC, "
            "Safe Browsing, Parental Control, Safe Search, individual blocklists, refresh lists, flush DNS cache, "
            "manage custom allow/block rules & DNS rewrites, or search the live DNS query log."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "set_protection", "set_filtering", "set_dnssec", "set_safebrowsing",
                        "set_parental", "set_safesearch", "toggle_filter", "refresh_filters",
                        "flush_cache", "add_block_domain", "remove_block_domain", "add_allow_domain",
                        "remove_user_rule", "add_rewrite", "delete_rewrite", "querylog",
                    ],
                },
                "enabled": {"type": "boolean"},
                "domain": {"type": "string"},
                "rule": {"type": "string"},
                "url": {"type": "string"},
                "name": {"type": "string"},
                "answer": {"type": "string"},
                "search": {"type": "string"},
                "blocked_only": {"type": "boolean"},
                "limit": {"type": "integer", "default": 100},
            },
            "required": ["action"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_zima_tune",
        "description": (
            "Safe, reversible tuning & operational controls for your configured Proxmox VE hypervisor and OpenWrt router: "
            "toggle `flow_offloading`, stop allowlisted stray processes (`iperf3`/`tcpdump`), add/remove timed "
            "nftables IP blocks, list temp blocks, run storage `fstrim`, inspect NIC `ethtool`, snapshot or manage "
            "Proxmox VMs/LXCs, or run an optional configured benchmark script (`quick` or `security`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "set_flow_offloading", "stop_stray_process", "block_ip_temp", "unblock_ip",
                        "list_temp_blocks", "pve_fstrim", "pve_nic_ethtool", "pve_vm_snapshot",
                        "pve_vzdump", "pve_vm_action", "run_bench_audit",
                    ],
                },
                "enabled": {"type": "boolean"},
                "process": {"type": "string"},
                "ip": {"type": "string"},
                "minutes": {"type": "integer", "default": 60},
                "iface": {"type": "string"},
                "vmid": {"type": "integer", "default": 100},
                "storage": {"type": "string", "default": "data-ssd", "description": "Proxmox backup storage pool for pve_vzdump (default data-ssd)."},
                "guest_type": {"type": "string", "enum": ["qemu", "lxc"], "default": "qemu"},
                "name": {"type": "string"},
                "op": {"type": "string", "enum": ["status", "start", "shutdown", "reboot"]},
                "confirm": {"type": "boolean", "default": False, "description": "Required true for destructive/connectivity-impacting operations (shutdown, reboot, block_ip_temp)."},
                "mode": {"type": "string", "enum": ["quick", "security"], "default": "security"},
            },
            "required": ["action"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_slate_tune",
        "description": (
            "Safe, reversible tuning & RF inspection for a configured GL.iNet / OpenWrt Wi-Fi AP: adjust `gl_fan` PWM thermal "
            "curve (`cool` 62°C / `balanced` 68°C / `quiet` 75°C or custom `target_c`), adjust LCD backlight (`0`–`11`) "
            "or stealth blanking, or pull full Wi-Fi station (`wlanconfig`) & channel survey details."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["fan_curve", "lcd_control", "wifi_detail"]},
                "preset": {"type": "string", "enum": ["cool", "balanced", "quiet"]},
                "target_c": {"type": "integer", "minimum": 55, "maximum": 80},
                "min_c": {"type": "integer", "minimum": 50, "maximum": 75},
                "warn_c": {"type": "integer", "minimum": 60, "maximum": 84},
                "brightness": {"type": "integer", "minimum": 0, "maximum": 11},
                "blank": {"type": "boolean"},
            },
            "required": ["action"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_nano_control",
        "description": (
            "Full Out-of-Band Sipeed NanoKVM-Pro control: live HDMI screenshot (inline JPEG), "
            "virtual `/data` ISO vault list/mount (defaults to 512B USB Flash Drive for UEFI safety)/unmount, "
            "EDID hot-swap, USB-NCM toggle, HID reset, type text, press keys, BIOS POST spam macro, and live benchmark."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "screenshot", "iso_list", "iso_mount", "iso_unmount", "edid_set",
                        "usb_ncm", "hid_reset", "type_text", "press_keys", "bios_spam", "benchmark",
                    ],
                },
                "quality": {"type": "integer", "minimum": 20, "maximum": 95, "default": 78},
                "file": {"type": "string"},
                "cdrom": {"type": "boolean", "default": False},
                "read_only": {"type": "boolean", "default": True},
                "edid": {"type": "string"},
                "usb_ncm_action": {"type": "string", "enum": ["status", "enable", "disable"]},
                "mode": {"type": "string", "enum": ["normal", "hid-only"]},
                "text": {"type": "string"},
                "press_enter": {"type": "boolean", "default": False},
                "keys": {"type": "array", "items": {"type": "string"}},
                "key": {"type": "string", "default": "Delete"},
                "duration_s": {"type": "number", "default": 5.0},
                "iterations": {"type": "integer", "default": 4},
                "confirm": {"type": "boolean", "default": False},
            },
            "required": ["action"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_security_audit",
        "description": (
            "Run a live Security, Performance & Reliability posture audit across all configured homelab nodes "
            "(Proxmox VE, OpenWrt + AdGuard Home, Wi-Fi AP, and NanoKVM-Pro), returning every pass/warn/fail check, "
            "unexpected sockets, and concrete tuning recommendations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": True},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_ai_investigate",
        "description": "App-only inline Antigravity AI investigator running directly inside the Homelab Network Command dashboard (supports Read-Only Analyst and Snapshot-Guarded Executor modes plus validated 1-click Action Chips).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "prompt": {"type": "string"},
                "context_kind": {"type": "string"},
                "conversation_id": {"type": "string"},
                "effort": {"type": "string", "enum": ["low", "medium", "high"]},
                "mode": {"type": "string", "enum": ["readonly", "executor"], "default": "readonly"},
            },
            "required": ["prompt"],
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "netops_ai_playbook",
        "description": "App-only 1-click Agentic Playbook launcher (heal_warnings, fix_blocked_app, why_slow, inspect_nano_hdmi, audit_mesh_ssh, audit_deep_analytics).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "playbook": {"type": "string", "enum": ["heal_warnings", "fix_blocked_app", "why_slow", "inspect_nano_hdmi", "audit_mesh_ssh", "audit_deep_analytics"]},
                "device": {"type": "string"},
                "hint": {"type": "string"},
                "mode": {"type": "string", "enum": ["readonly", "executor"]},
                "effort": {"type": "string", "enum": ["low", "medium", "high"]},
            },
            "required": ["playbook"],
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "netops_ai_job_status",
        "description": "App-only polling endpoint for streaming inline Antigravity AI investigation progress and verdict.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
            },
            "required": ["job_id"],
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "netops_ai_job_cancel",
        "description": "App-only cancellation endpoint for an in-flight inline Antigravity AI investigation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
            },
            "required": ["job_id"],
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "ultra_fleet_control",
        "description": "App-only 4-node Ultra account switcher (status, auto-open + clipboard-catch OAuth switch, fleet auto-sync, AI credits toggle, Nano HUD refresh).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["status", "start_switch", "submit_code", "poll_session", "auto_sync_fleet", "toggle_ai_credits", "refresh_hud"]},
                "node": {"type": "string"},
                "target": {"type": "string", "enum": ["primary", "secondary", "tertiary"]},
                "mode": {"type": "string", "enum": ["no_browser", "browser"]},
                "auto_open": {"type": "boolean"},
                "watch_clipboard": {"type": "boolean"},
                "session_id": {"type": "string"},
                "code": {"type": "string"},
                "enabled": {"type": "boolean"},
            },
            "required": ["action"],
        },
        "_meta": APP_ONLY,
    },
] + unifi_mod.TOOLS + ns_mod.TOOLS + sh_mod.TOOLS + mesh_mod.TOOLS + ts_mod.TOOLS

UNIFI_TOOL_NAMES = set(unifi_mod.TOOL_NAMES)
NS_TOOL_NAMES = set(ns_mod.TOOL_NAMES)
SH_TOOL_NAMES = set(sh_mod.TOOL_NAMES)
MESH_TOOL_NAMES = {t["name"] for t in mesh_mod.TOOLS}
TS_TOOL_NAMES = set(ts_mod.TOOL_NAMES)


def _result_or_offline(fut: "concurrent.futures.Future[Dict[str, Any]]") -> Dict[str, Any]:
    """A collector that breaks on unexpected data shows as offline instead of failing the whole dashboard."""
    try:
        return fut.result()
    except Exception as exc:
        return {"enabled": True, "online": False, "error": core.redact(f"{type(exc).__name__}: {exc}"), "summary": {}}


def _collect_unified_snapshot(
    force: bool = False,
    include_asn: bool = True,
    mesh_target: str = "all",
    mesh_limit: int = 60,
    force_mobile: bool = False,
) -> Dict[str, Any]:
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        f_hl = pool.submit(core.build_full_snapshot, force, include_asn)
        f_mesh = pool.submit(
            mesh_mod.get_safe_mesh_snapshot,
            mesh_target,
            mesh_limit,
            True,
            "",
            False,
            force_mobile,
        )
        f_sh = pool.submit(sh_mod.collect_smart_home, force, True, 24)
        f_ns = pool.submit(ns_mod.collect_net_sensor, force, None)
        f_us = pool.submit(unifi_mod.collect_unifi_switch, force)
        snap = dict(f_hl.result())
        snap["mesh"] = f_mesh.result()
        sh_data = _result_or_offline(f_sh)
        snap["smart_home"] = sh_mod.enrich_snapshot_network(
            sh_data,
            slate=snap.get("slate"),
            zima=snap.get("zima"),
            flows=(snap.get("inspection") or {}).get("flows"),
        )
        ns_data = _result_or_offline(f_ns)
        snap["net_sensor"] = ns_data
        us_data = dict(_result_or_offline(f_us))  # copied: the collector's cache may be in use by another call
        if isinstance(us_data.get("downstream_router"), dict):
            us_data["downstream_router"] = dict(us_data["downstream_router"])
        # Cross-correlate UniFi downstream router (e.g. VLAN 30 eero) with OpenWrt interface counters & backstop WAN Mbps
        if us_data and us_data.get("enabled"):
            dr = us_data.get("downstream_router")
            z_ifaces = {i.get("iface"): i for i in ((snap.get("zima") or {}).get("interfaces") or []) if i.get("iface")}
            if isinstance(dr, dict) and dr.get("enabled"):
                dif = z_ifaces.get(dr.get("iface") or "eth0.30")
                p2 = next((p for p in (us_data.get("ports") or []) if int(p.get("native_vlan") or 0) == int(dr.get("vlan") or 30)), None)
                if p2:
                    dr["port_idx"] = p2.get("port_idx")
                    dr["speed_mbps"] = p2.get("speed_mbps")
                    dr["up"] = p2.get("up")
                    dr["dl_mbps"] = p2.get("into_device_mbps")
                    dr["ul_mbps"] = p2.get("from_device_mbps")
                    dr["dl_bytes"] = p2.get("into_device_bytes")
                    dr["ul_bytes"] = p2.get("from_device_bytes")
                if dif:
                    dr["router_iface_rx_bytes"] = dif.get("rx_bytes")
                    dr["router_iface_tx_bytes"] = dif.get("tx_bytes")
                    if dif.get("tx_mbps") is not None and not dr.get("dl_mbps"):
                        dr["dl_mbps"] = dif.get("tx_mbps")
                    if dif.get("rx_mbps") is not None and not dr.get("ul_mbps"):
                        dr["ul_mbps"] = dif.get("rx_mbps")
            p1 = next((p for p in (us_data.get("ports") or []) if int(p.get("native_vlan") or 0) == 10), None)
            if p1 and isinstance(snap.get("summary"), dict):
                if snap["summary"].get("wan_rx_mbps") is None:
                    snap["summary"]["wan_rx_mbps"] = p1.get("rx_mbps")
                if snap["summary"].get("wan_tx_mbps") is None:
                    snap["summary"]["wan_tx_mbps"] = p1.get("tx_mbps")
        snap["unifi_switch"] = us_data
        if (ns_data and ns_data.get("enabled")) or (us_data and us_data.get("enabled")):
            snap["posture"] = core.evaluate_posture(
                snap.get("pve") or {},
                snap.get("zima") or {},
                snap.get("slate") or {},
                snap.get("nano") or {},
                (snap.get("inspection") or {}).get("findings") or [],
                net_sensor=ns_data,
                unifi_switch=us_data,
            )
            if ns_data and ns_data.get("listeners"):
                base_listeners = [l for l in (snap.get("all_listeners") or []) if l.get("node") != "sensor"]
                snap["all_listeners"] = base_listeners + list(ns_data["listeners"])
    return snap


def _load_ui_html() -> str:
    if UI_HTML_PATH.exists():
        return UI_HTML_PATH.read_text(encoding="utf-8")
    return "<!doctype html><html><body><h3>Homelab Network Command UI missing</h3></body></html>"


def _compact_status_text(snap: Dict[str, Any]) -> str:
    s = snap.get("summary") or {}
    sc = (snap.get("posture") or {}).get("scores") or {}
    meta = snap.get("meta") or {}
    pve = snap.get("pve") or {}
    zima = snap.get("zima") or {}
    slate = snap.get("slate") or {}
    nano = snap.get("nano") or {}
    agh = zima.get("adguard") or {}

    stack_name = meta.get("stack_name") or "Homelab"
    lines = [
        f"{stack_name} ({snap.get('generated_at')}, collected in {snap.get('collect_ms')}ms)",
        f"Fleet: {s.get('nodes_online')}/{s.get('nodes_total')} enabled nodes online | "
        f"Scores -> Security {sc.get('security', {}).get('score')}/100, "
        f"Performance {sc.get('performance', {}).get('score')}/100, "
        f"Reliability {sc.get('reliability', {}).get('score')}/100",
    ]
    def _tf(val_c: Any) -> str:
        try:
            if val_c is None:
                return "—"
            c = float(val_c)
            return f"{c * 9.0 / 5.0 + 32.0:.0f}°F ({c:.1f}°C)"
        except (TypeError, ValueError):
            return str(val_c)

    if pve.get("enabled", True):
        vzd_cnt = len(pve.get("vzdump_backups") or [])
        mzb = pve.get("mzima_brain") or {}
        mzb_bits = []
        if mzb.get("present"):
            wd = mzb.get("watchdog") or {}
            if wd.get("total"):
                mzb_bits.append(f"Watchdog {wd.get('passed')}/{wd.get('total')}")
            rst = mzb.get("restic") or {}
            if rst.get("snapshot_count"):
                mzb_bits.append(f"Restic {rst.get('snapshot_count')} snap")
        if vzd_cnt:
            mzb_bits.append(f"vzdump {vzd_cnt}")
        mzb_str = f", Brain/Backups: {' · '.join(mzb_bits)}" if mzb_bits else ""
        lines.append(
            f"- {pve.get('label') or 'Proxmox VE'} ({pve.get('ip') or pve.get('host')}): {'UP' if pve.get('online') else 'DOWN'} | "
            f"CPU {_tf((pve.get('cpu') or {}).get('package_temp_c'))}, peak NIC {_tf(pve.get('peak_nic_temp_c'))}, "
            f"RAM {(pve.get('mem') or {}).get('used_gb')}/{(pve.get('mem') or {}).get('total_gb')} GB, "
            f"SMART {(pve.get('smart_ssd') or {}).get('health')}, Guests: {len(pve.get('guests') or [])}{mzb_str}"
        )
    if zima.get("enabled", True):
        lines.append(
            f"- {zima.get('label') or 'OpenWrt Router'} ({zima.get('ip') or zima.get('host')}): {'UP' if zima.get('online') else 'DOWN'} | "
            f"Flows {(zima.get('conntrack') or {}).get('count')}/{(zima.get('conntrack') or {}).get('max')}, "
            f"AdGuard 24h {agh.get('num_dns_queries_24h')} queries ({agh.get('block_pct')}% blocked, avg {agh.get('avg_processing_ms')} ms), "
            f"Flow Offload {'ON' if (zima.get('firewall') or {}).get('flow_offloading') else 'OFF (Full Visibility)'}"
        )
    if slate.get("enabled", True):
        lines.append(
            f"- {slate.get('label') or 'Wi-Fi AP'} ({slate.get('ip') or slate.get('host')}): {'UP' if slate.get('online') else 'DOWN'} | "
            f"{slate.get('personality')}, Peak TSENS {_tf(slate.get('peak_temp_c'))}, "
            f"Fan {(slate.get('fan') or {}).get('cur_state')}/{(slate.get('fan') or {}).get('max_state')}, "
            f"Disk /overlay {slate.get('nand_overlay_pct')}%, Wi-Fi stations: {len(slate.get('stations') or [])}"
        )
    if nano.get("enabled", True):
        lines.append(
            f"- {nano.get('label') or 'NanoKVM-Pro OOB'} ({nano.get('fqdn') or nano.get('host')}): {'UP' if nano.get('online') else 'DOWN'} | "
            f"HDMI {(nano.get('hdmi') or {}).get('width')}x{(nano.get('hdmi') or {}).get('height')}@{(nano.get('hdmi') or {}).get('fps')}Hz, "
            f"Wi-Fi {(nano.get('wifi') or {}).get('signal_dbm')} dBm, SoC {_tf(nano.get('soc_temp_c'))}, "
            f"ISOs: {len((nano.get('storage') or {}).get('isos') or [])}"
        )
    if not meta.get("configured"):
        lines.append(
            f"- Setup: Config file not found at {meta.get('config_path')}. Call homelab_config(action='scaffold') to generate a starter config."
        )
    ms = snap.get("mesh") or {}
    if ms.get("configured"):
        mlines = mesh_mod.format_mesh_summary_lines(ms)
        lines.append(
            f"- Peer Mesh ({ms.get('peers_online')}/{ms.get('peers_total')} peers online): "
            f"{ms.get('total_active_jobs')} running jobs, {ms.get('total_active_ssh')} active SSH | "
            + " ; ".join(mlines)
        )
    sh_line = sh_mod.format_smarthome_summary_line(snap.get("smart_home") or {})
    if sh_line:
        lines.append(sh_line)
    ns_line = ns_mod.format_sensor_summary_line(snap.get("net_sensor") or {})
    if ns_line:
        lines.append(ns_line)
    us_line = unifi_mod.format_unifi_summary_line(snap.get("unifi_switch") or {})
    if us_line:
        lines.append(us_line)
    lines.append(
        f"Findings: {s.get('findings_total')} total ({s.get('findings_high')} high), Unexpected listeners: {s.get('unexpected_listeners')}"
    )
    recs = (snap.get("posture") or {}).get("recommendations") or []
    if recs:
        lines.append("Actionable Tuning Recommendations:")
        for r in recs[:5]:
            lines.append(f"  * [{r['severity']}] {r['title']}: {r['detail']}")
    return "\n".join(lines)


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "open_homelab_hub":
        force = bool(args.get("force", False))
        snap = _collect_unified_snapshot(force=force, include_asn=True)
        snap["initial_tab"] = str(args.get("tab") or "overview")
        if args.get("mesh_peer"):
            snap["initial_mesh_peer"] = str(args.get("mesh_peer"))
        return {
            "content": [{"type": "text", "text": _compact_status_text(snap)}],
            "structuredContent": snap,
        }

    if name == "open_mesh_monitor":
        target = str(args.get("target") or "all").strip()
        limit = max(10, min(int(args.get("limit") or 60), 150))
        force_mobile = bool(args.get("force_mobile", False))
        snap = _collect_unified_snapshot(
            force=False,
            include_asn=False,
            mesh_target="all",
            mesh_limit=limit,
            force_mobile=force_mobile,
        )
        snap["initial_tab"] = "mesh"
        snap["initial_mesh_peer"] = target
        ms = snap.get("mesh") or {}
        mlines = mesh_mod.format_mesh_summary_lines(ms)
        return {
            "content": [{"type": "text", "text": "Homelab — Peer Mesh Live Monitor:\n" + "\n".join(mlines)}],
            "structuredContent": snap,
        }

    if name == "netops_snapshot":
        force = bool(args.get("force", False))
        include_asn = args.get("include_asn", True) is not False
        snap = _collect_unified_snapshot(force=force, include_asn=include_asn)
        return {
            "content": [{"type": "text", "text": json.dumps({"ok": True, "generated_at": snap.get("generated_at")})}],
            "structuredContent": snap,
        }

    if name == "homelab_status":
        force = bool(args.get("force", False))
        snap = _collect_unified_snapshot(force=force, include_asn=True)
        ms = snap.get("mesh") or {}
        compact = {
            "ok": True,
            "generated_at": snap.get("generated_at"),
            "collect_ms": snap.get("collect_ms"),
            "summary": snap.get("summary"),
            "scores": (snap.get("posture") or {}).get("scores"),
            "recommendations": (snap.get("posture") or {}).get("recommendations"),
            "pve": {k: snap["pve"].get(k) for k in ("online", "ip", "rtt_ms", "uptime_s", "loadavg", "cpu", "mem", "peak_nic_temp_c", "smart_ssd", "guests", "vzdump_backups", "auto_snapshots_timer", "mzima_brain", "nics") if k in snap.get("pve", {})},
            "zima": {k: snap["zima"].get(k) for k in ("online", "ip", "rtt_ms", "uptime_s", "loadavg", "mem", "conntrack", "firewall", "tailscale") if k in snap.get("zima", {})},
            "adguard": {k: (snap.get("zima", {}).get("adguard") or {}).get(k) for k in ("online", "protection_enabled", "filtering_enabled", "num_dns_queries_24h", "num_blocked_24h", "block_pct", "avg_processing_ms", "total_filter_rules")},
            "slate": {k: snap["slate"].get(k) for k in ("online", "ip", "rtt_ms", "personality", "uptime_s", "peak_temp_c", "fan", "nand_overlay_pct", "nss_ecm", "stations", "radios") if k in snap.get("slate", {})},
            "nano": {k: snap["nano"].get(k) for k in ("online", "fqdn", "rtt_ms", "app_version", "soc_temp_c", "hdmi", "wifi", "storage", "virtual_devices", "oob_reachability") if k in snap.get("nano", {})},
            "mesh": {
                "self": ms.get("self"),
                "peers_online": ms.get("peers_online"),
                "peers_total": ms.get("peers_total"),
                "total_active_jobs": ms.get("total_active_jobs"),
                "total_active_ssh": ms.get("total_active_ssh"),
                "peers": {
                    pk: {
                        "online": pv.get("online"),
                        "peer_type": pv.get("peer_type"),
                        "os": pv.get("os"),
                        "rtt_ms": pv.get("rtt_ms"),
                        "lan_ip": pv.get("lan_ip"),
                        "agy_version": pv.get("agy_version"),
                        "agy": pv.get("agy") if pv.get("peer_type") == "mobile" else None,
                        "active_jobs": len(pv.get("active") or []),
                        "active_ssh": len((pv.get("ssh") or {}).get("active_sessions") or []),
                    }
                    for pk, pv in (ms.get("peers") or {}).items()
                },
            },
            "smart_home": {
                "enabled": bool((snap.get("smart_home") or {}).get("enabled")),
                "online": bool((snap.get("smart_home") or {}).get("online")),
                "rtt_ms": (snap.get("smart_home") or {}).get("rtt_ms"),
                "ha_version": ((snap.get("smart_home") or {}).get("ha_info") or {}).get("version"),
                "summary": (snap.get("smart_home") or {}).get("summary"),
            },
            "net_sensor": {
                "enabled": bool((snap.get("net_sensor") or {}).get("enabled")),
                "online": bool((snap.get("net_sensor") or {}).get("online")),
                "ip": (snap.get("net_sensor") or {}).get("ip"),
                "rtt_ms": (snap.get("net_sensor") or {}).get("rtt_ms"),
                "services": (snap.get("net_sensor") or {}).get("services"),
                "summary": (snap.get("net_sensor") or {}).get("summary"),
                "urls": (snap.get("net_sensor") or {}).get("urls"),
            },
            "unifi_switch": {
                "enabled": bool((snap.get("unifi_switch") or {}).get("enabled")),
                "online": bool((snap.get("unifi_switch") or {}).get("online")),
                "rtt_ms": (snap.get("unifi_switch") or {}).get("rtt_ms"),
                "switch": (snap.get("unifi_switch") or {}).get("switch"),
                "ports": (snap.get("unifi_switch") or {}).get("ports"),
                "summary": (snap.get("unifi_switch") or {}).get("summary"),
                "cable_modem": (snap.get("unifi_switch") or {}).get("cable_modem"),
                "internet_uplink": (snap.get("unifi_switch") or {}).get("internet_uplink"),
                "downstream_router": (snap.get("unifi_switch") or {}).get("downstream_router"),
            },
            "findings": (snap.get("inspection") or {}).get("findings") or [],
        }
        return {
            "content": [{"type": "text", "text": _compact_status_text(snap) + "\n\n" + json.dumps(compact, indent=2, ensure_ascii=False)}],
            "structuredContent": compact,
        }

    if name == "netops_threat_hunt":
        res = inspect_mod.run_threat_hunt(
            capture_seconds=int(args.get("capture_seconds", 4)),
            max_packets=int(args.get("max_packets", 120)),
            interface=str(args.get("interface") or "any"),
            bpf_filter=str(args.get("bpf_filter") or ""),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
        }

    if name == "netops_packet_capture":
        res = inspect_mod.run_packet_capture(
            vantage=str(args.get("vantage") or "zima"),
            interface=str(args.get("interface") or "eth0"),
            preset=str(args.get("preset") or "all"),
            bpf_filter=str(args.get("bpf_filter") or ""),
            max_packets=int(args.get("max_packets") or 120),
            duration_s=int(args.get("duration_s") or 5),
            save_pcap=bool(args.get("save_pcap", False)),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": not res.get("ok", True),
        }

    if name == "netops_flows_detail":
        snap = core.build_full_snapshot(force=True, include_asn=True)
        flows = list((snap.get("inspection") or {}).get("flows") or [])
        search = str(args.get("search") or "").strip().lower()
        if args.get("suspicious_only"):
            flows = [f for f in flows if f.get("risk") != "normal"]
        if args.get("public_only"):
            flows = [f for f in flows if f.get("dst_scope") == "public"]
        if search:
            flows = [
                f for f in flows
                if search in f"{f.get('src_name')} {f.get('src_ip')} {f.get('dst_name')} {f.get('dst_ip')} {f.get('dst_domain')} {f.get('org')} {f.get('service')} {f.get('dport')}".lower()
            ]
        lim = max(10, min(250, int(args.get("limit") or 80)))
        payload = {"ok": True, "matched": len(flows), "flows": flows[:lim], "findings": (snap.get("inspection") or {}).get("findings") or []}
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "structuredContent": payload,
        }

    if name == "netops_adguard_control":
        action = str(args.get("action") or "")
        res = core.control_adguard(action, **{k: v for k, v in args.items() if k != "action"})
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "netops_zima_tune":
        action = str(args.get("action") or "")
        res = core.tune_zima(action, **{k: v for k, v in args.items() if k != "action"})
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "netops_slate_tune":
        action = str(args.get("action") or "")
        res = core.tune_slate(action, **{k: v for k, v in args.items() if k != "action"})
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "netops_nano_control":
        action = str(args.get("action") or "")
        res = core.control_nano(action, **{k: v for k, v in args.items() if k != "action"})
        img_b64 = res.get("image_b64")
        # Strip non-JSON-serializable fingerprint tuple if present
        clean = {k: v for k, v in res.items() if k != "fingerprint"}
        content: List[Dict[str, Any]] = []
        if img_b64:
            content.append({"type": "image", "data": img_b64, "mimeType": "image/jpeg"})
        meta_txt = {k: v for k, v in clean.items() if k != "image_b64"}
        content.append({"type": "text", "text": json.dumps(meta_txt, indent=2, ensure_ascii=False)})
        return {
            "content": content,
            "structuredContent": clean,
            "isError": clean.get("ok") is False,
        }

    if name == "netops_security_audit":
        snap = _collect_unified_snapshot(force=bool(args.get("force", True)), include_asn=True)
        payload = {
            "ok": True,
            "generated_at": snap.get("generated_at"),
            "scores": (snap.get("posture") or {}).get("scores"),
            "checks": (snap.get("posture") or {}).get("checks"),
            "recommendations": (snap.get("posture") or {}).get("recommendations"),
            "unexpected_listeners": [l for l in (snap.get("all_listeners") or []) if not l.get("expected")],
            "smart_home": {
                "enabled": bool((snap.get("smart_home") or {}).get("enabled")),
                "online": bool((snap.get("smart_home") or {}).get("online")),
                "rtt_ms": (snap.get("smart_home") or {}).get("rtt_ms"),
                "ha_version": ((snap.get("smart_home") or {}).get("ha_info") or {}).get("version"),
                "summary": (snap.get("smart_home") or {}).get("summary"),
            },
            "net_sensor": {
                "enabled": bool((snap.get("net_sensor") or {}).get("enabled")),
                "online": bool((snap.get("net_sensor") or {}).get("online")),
                "ip": (snap.get("net_sensor") or {}).get("ip"),
                "rtt_ms": (snap.get("net_sensor") or {}).get("rtt_ms"),
                "services": (snap.get("net_sensor") or {}).get("services"),
                "summary": (snap.get("net_sensor") or {}).get("summary"),
                "urls": (snap.get("net_sensor") or {}).get("urls"),
            },
            "unifi_switch": {
                "enabled": bool((snap.get("unifi_switch") or {}).get("enabled")),
                "online": bool((snap.get("unifi_switch") or {}).get("online")),
                "rtt_ms": (snap.get("unifi_switch") or {}).get("rtt_ms"),
                "switch": (snap.get("unifi_switch") or {}).get("switch"),
                "ports": (snap.get("unifi_switch") or {}).get("ports"),
                "summary": (snap.get("unifi_switch") or {}).get("summary"),
                "cable_modem": (snap.get("unifi_switch") or {}).get("cable_modem"),
                "internet_uplink": (snap.get("unifi_switch") or {}).get("internet_uplink"),
                "downstream_router": (snap.get("unifi_switch") or {}).get("downstream_router"),
            },
            "findings": (snap.get("inspection") or {}).get("findings") or [],
        }
        return {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
            "structuredContent": payload,
        }

    if name == "netops_ai_investigate":
        res = ai_mod.start_investigation(
            title=str(args.get("title") or "Homelab AI Investigation"),
            prompt=str(args.get("prompt") or ""),
            context_kind=str(args.get("context_kind") or "general"),
            conversation_id=str(args.get("conversation_id") or ""),
            effort=str(args.get("effort") or "low"),
            mode=str(args.get("mode") or "readonly"),
        )
        return {
            "content": [{"type": "text", "text": json.dumps({k: v for k, v in res.items() if k != "preview_image_b64"}, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "netops_ai_playbook":
        res = ai_mod.start_playbook(
            playbook=str(args.get("playbook") or ""),
            device=str(args.get("device") or ""),
            hint=str(args.get("hint") or ""),
            mode=str(args.get("mode") or ""),
            effort=str(args.get("effort") or "medium"),
        )
        return {
            "content": [{"type": "text", "text": json.dumps({k: v for k, v in res.items() if k != "preview_image_b64"}, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "netops_ai_job_status":
        res = ai_mod.get_job_status(str(args.get("job_id") or ""))
        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "netops_ai_job_cancel":
        res = ai_mod.cancel_job(str(args.get("job_id") or ""))
        return {
            "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "ultra_fleet_control":
        return ultra_mod.handle_ultra_fleet_control(args)

    if name == "homelab_config":
        action = str(args.get("action") or "get").strip().lower()
        if action == "scaffold":
            res = hcfg.scaffold_config(overwrite=bool(args.get("overwrite", False)))
        elif action == "validate":
            res = hcfg.validate_config()
        else:
            res = {
                "ok": True,
                "config": hcfg.redact_config(hcfg.load_config(force=True)),
                "ui_meta": hcfg.get_public_ui_meta(),
            }
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name in UNIFI_TOOL_NAMES:
        return unifi_mod.handle_tool(name, args)

    if name in NS_TOOL_NAMES:
        return ns_mod.handle_tool(name, args)

    if name in SH_TOOL_NAMES:
        return sh_mod.handle_tool(name, args)

    if name in MESH_TOOL_NAMES:
        return mesh_mod.handle_tool(name, args)

    if name in TS_TOOL_NAMES:
        return ts_mod.handle_tool(name, args)

    raise ValueError(f"Unknown tool: {name}")


_WRITE_LOCK = threading.Lock()

# What the open dashboard polls. These get their own thread, so a peer_ask that runs for minutes
# does not freeze it. All other tools share one thread and keep running one at a time, in order.
DASHBOARD_POLLS = {"netops_snapshot", "netops_unifi_snapshot", "netops_sensor_snapshot", "smarthome_snapshot", "mesh_snapshot"}
# Quick calls that must get through while a tool is running.
IMMEDIATE = {"netops_ai_job_status", "netops_ai_job_cancel", "peer_cancel_job"}


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    head = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") if use_cl else b""
    with _WRITE_LOCK:
        sys.stdout.buffer.write(head + encoded + (b"" if use_cl else b"\n"))
        sys.stdout.buffer.flush()


def _answer_tool_call(req_id: Any, name: str, args: Dict[str, Any], use_cl: bool) -> None:
    try:
        result = handle_tool(name, args)
    except Exception as exc:
        err_obj = {"ok": False, "error": core.redact(str(exc))}
        result = {
            "isError": True,
            "content": [{"type": "text", "text": json.dumps(err_obj)}],
            "structuredContent": err_obj,
        }
    try:
        _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
    except Exception as exc:
        _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": core.redact(str(exc))}}, use_cl)


def main() -> int:
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as polls, concurrent.futures.ThreadPoolExecutor(
        max_workers=1
    ) as actions:
        return _serve(polls, actions)


def _serve(polls: concurrent.futures.Executor, actions: concurrent.futures.Executor) -> int:
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        if raw.lower().startswith(b"content-length:"):
            use_cl = True
            try:
                length = int(raw.split(b":", 1)[1].strip())
                if length < 0 or length > 50_000_000:
                    continue
                while True:
                    sep = sys.stdin.buffer.readline()
                    if sep in (b"\r\n", b"\n", b""):
                        break
                body = sys.stdin.buffer.read(length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            except Exception:
                continue
        else:
            try:
                msg = json.loads(raw.decode("utf-8"))
            except Exception:
                continue

        if not isinstance(msg, dict):
            continue
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if req_id is None:
            continue

        try:
            if method == "initialize":
                proto = str(params.get("protocolVersion") or "2025-03-26")
                if proto not in SUPPORTED_PROTOCOLS:
                    proto = "2025-03-26"
                result: Any = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                        "extensions": {"io.modelcontextprotocol/ui": {}},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": (
                        "Homelab (Network Command + Peer Mesh Live Monitor + Tailscale Control Plane): unified telemetry, "
                        "security/performance/reliability auditing, RAM-only packet capture & L7 dissection, "
                        "Antigravity AI threat hunting, safe tuning controls across configured Proxmox VE, OpenWrt + AdGuard Home, "
                        "GL.iNet Wi-Fi AP, and Sipeed NanoKVM-Pro nodes, plus bidirectional Tailscale Peer Mesh orchestration & live job/SSH monitoring."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                name = str(params.get("name") or "")
                call = (req_id, name, params.get("arguments") or {}, use_cl)
                if name in IMMEDIATE:
                    _answer_tool_call(*call)
                else:
                    (polls if name in DASHBOARD_POLLS else actions).submit(_answer_tool_call, *call)
                continue
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Homelab",
                            "description": "Config-driven sovereign network NOC, Peer Mesh Live Monitor, packet dissector & AI threat-hunting dashboard.",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
            elif method == "resources/read":
                uri = str(params.get("uri") or "")
                if uri == APP_URI:
                    result = {
                        "contents": [
                            {
                                "uri": APP_URI,
                                "mimeType": "text/html;profile=mcp-app",
                                "text": _load_ui_html(),
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                _write_msg(
                    {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}},
                    use_cl,
                )
                continue

            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg(
                {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": core.redact(str(exc))}},
                use_cl,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
