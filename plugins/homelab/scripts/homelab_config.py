#!/usr/bin/env python3
"""
Homelab Configuration Engine (`homelab_config.py` — v2.5.0).

Pure Python 3.10+ stdlib. Loads user-specific homelab topology, node SSH aliases,
IPs, NIC maps, known devices, expected listening ports, Peer Mesh LAN hints, and
credential sources from `~/.config/homelab/config.json` (override via
`HOMELAB_CONFIG_PATH`) + environment variables — keeping zero personal data or
secrets inside the plugin repository.

CLI usage:
  python3 scripts/homelab_config.py init [--force]
  python3 scripts/homelab_config.py validate
  python3 scripts/homelab_config.py status
"""
from __future__ import annotations

import argparse
import copy
import ipaddress
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

IS_WINDOWS = os.name == "nt"
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_CONFIG_PATH = PLUGIN_ROOT / "config.example.json"
DEFAULT_CONFIG_DIR = Path.home() / ".config" / "homelab"
DEFAULT_CONFIG_PATH = DEFAULT_CONFIG_DIR / "config.json"

_CFG_LOCK = threading.RLock()
_CFG_CACHE: Dict[str, Any] = {"path": "", "mtime": -1.0, "data": None}

_SENSITIVE_KEY_RE = re.compile(
    r"(?:password|passwd|secret|token|api[_-]?key|private[_-]?key|auth[_-]?header|bearer)",
    re.IGNORECASE,
)

# Zero-PII baseline schema used when ~/.config/homelab/config.json does not exist yet
DEFAULT_CONFIG: Dict[str, Any] = {
    "stack": {
        "name": "Homelab",
        "lan_cidr": "192.168.1.0/24",
        "iot_cidr": "",
        "iot_vlan_label": "IoT VLAN",
        "upstream_cidr": "",
        "upstream_label": "Upstream WAN",
        "local_domain": "home.arpa",
        "admin_ips": [],
        "bench_script_path": "",
    },
    "auth": {
        "op_vault": "Bot",
        "prefer_1password": False,
        "ssh_identity_file": "",
    },
    "nodes": {
        "hypervisor": {
            "enabled": False,
            "kind": "proxmox",
            "label": "Proxmox VE Host",
            "tab_label": "Hypervisor",
            "ssh_host": "pve",
            "ssh_fallbacks": [],
            "ip": "",
            "web_url": "",
            "router_vmid": 100,
            "router_vm_label": "router",
            "fstrim_mount": "/",
            "fast_nic_ifaces": [],
            "nic_meta": {},
            "nic_thermal_sensors": {},
            "expected_listeners": {
                "22": "sshd",
                "85": "pvedaemon-lo",
                "111": "rpcbind",
                "323": "chronyd-lo",
                "3128": "spiceproxy",
                "8006": "pveproxy",
            },
        },
        "router": {
            "enabled": False,
            "kind": "openwrt",
            "label": "OpenWrt Router",
            "ssh_host": "router",
            "ssh_fallbacks": [],
            "ip": "",
            "web_url": "",
            "wan_if": "eth0",
            "lan_if": "eth1",
            "iot_if": "",
            "tailscale_if": "tailscale0",
            "capture_interfaces": ["eth0", "eth1", "tailscale0", "any"],
            "adguard": {
                "enabled": False,
                "base_url": "",
                "username_env": "ADGUARD_USERNAME",
                "password_env": "ADGUARD_PASSWORD",
                "creds_file": "~/.config/homelab/adguard_creds.json",
                "op_item_id": "",
            },
            "expected_listeners": {
                "22": "dropbear",
                "53": "dns",
                "67": "dnsmasq-dhcp",
                "123": "ntpd",
                "443": "uhttpd",
                "3000": "AdGuardHome-HTTPS",
                "3080": "AdGuardHome-HTTP",
                "5353": "dnsmasq",
                "41641": "tailscaled",
            },
        },
        "ap": {
            "enabled": False,
            "kind": "glinet",
            "label": "Wi-Fi AP / Travel Router",
            "tab_label": "Wi-Fi AP",
            "ssh_host": "ap",
            "ssh_fallbacks": [],
            "ip": "",
            "travel_ip": "192.168.8.1",
            "web_url": "",
            "has_pwm_fan": True,
            "has_lcd_hud": False,
            "wifi_ifaces": {"5g": "wlan12", "2g": "wlan02", "iot": "wlan06"},
            "capture_interfaces": ["br-lan", "eth0", "any"],
            "expected_listeners": {
                "22": "dropbear",
                "53": "dnsmasq",
                "68": "udhcpc",
                "80": "nginx",
                "123": "chronyd",
                "443": "nginx",
                "5353": "avahi",
                "41641": "tailscaled",
            },
        },
        "kvm": {
            "enabled": False,
            "kind": "nanokvm-pro",
            "label": "NanoKVM-Pro OOB",
            "tab_label": "NanoKVM",
            "ssh_host": "kvm",
            "ssh_fallbacks": [],
            "primary_host": "",
            "fallback_host": "10.41.30.1",
            "web_url": "",
            "oob_isolated": True,
            "oob_network_label": "OOB Wi-Fi + Tailscale",
            "target_label": "Hypervisor Console",
            "username_env": "NANOKVM_USERNAME",
            "password_env": "NANOKVM_PASSWORD",
            "api_key_env": "NANOKVM_API_KEY",
            "creds_file": "~/.config/homelab/nano_creds.json",
            "op_item_id": "",
            "expected_listeners": {
                "22": "sshd",
                "53": "systemd-resolved",
                "68": "dhclient",
                "80": "nanokvm-redir",
                "443": "nanokvm-https",
                "41641": "tailscaled",
                "65501": "kvm_ui-ipc",
                "65502": "kvm_ui-ipc",
            },
        },
    },
    "mesh": {
        "enabled": True,
        "peers_file": "~/.config/antigravity-mesh/peers.json",
        "token_file": "~/.config/antigravity-mesh/token",
        "peer_lan_ips": {},
    },
    "tailscale": {
        "enabled": True,
        "tailnet": "-",
        "tailnet_domain": "",
        "creds_file": "~/.config/homelab/tailscale_oauth.json",
        "op_item_name": "Tailscale OAuth",
        "protected_devices": [],
    },
    "smart_home": {
        "enabled": False,
        "provider": "home_assistant",
        "label": "Home Assistant · Smart Home",
        "tab_label": "Smart Home",
        "base_url": "",
        "web_url": "",
        "url_env": "HA_URL",
        "token_env": "HA_TOKEN",
        "creds_file": "~/.config/homelab/ha_creds.json",
        "prefs_file": "~/.config/homelab/lights_prefs.json",
        "op_item_id": "",
        "utility_rate_per_kwh": 0.115,
        "circuit_limit_watts": 1800.0,
        "verify_tls": True,
        "pending_devices": [],
    },
    "net_sensor": {
        "enabled": False,
        "label": "Deep Network Analytics Sensor",
        "tab_label": "Deep Analytics",
        "host": "net-sensor",
        "ip": "",
        "ctid": 104,
        "pve_ssh_host": "",
        "ssh_host": "",
        "span_src_iface": "tap100i1",
        "span_dst_iface": "veth104i1",
        "span_script": "/usr/local/sbin/net-sensor-span.sh",
        "api_url": "",
        "vlogs_url": "",
        "grafana_url": "",
        "ntopng_url": "",
        "mitmproxy_url": "",
        "pcap_cap_gb": 80,
        "retention_days": 90,
        "default_window_hours": 24,
        "pixel_peer_label": "Mobile Edge",
    },
    "unifi_switch": {
        "enabled": False,
        "label": "Ubiquiti UniFi Flex Mini 2.5G",
        "tab_label": "UniFi Switch",
        "controller_url": "",
        "web_url": "",
        "site": "default",
        "switch_mac": "",
        "switch_ip": "",
        "ctid": 105,
        "pve_ssh_host": "",
        "username": "admin",
        "username_env": "UNIFI_USERNAME",
        "password_env": "UNIFI_PASSWORD",
        "creds_file": "~/.config/homelab/unifi_creds.json",
        "op_item_id": "",
        "verify_tls": False,
        "cable_modem": {
            "enabled": False,
            "kind": "hitron-docsis",
            "label": "DOCSIS 3.1 Cable Modem",
            "ip": "192.168.100.1",
            "web_url": "http://192.168.100.1",
        },
        "downstream_router": {
            "enabled": False,
            "label": "House Wi-Fi Router",
            "ip": "",
            "vlan": 30,
            "iface": "eth0.30",
        },
    },
    "known_devices": {},
    "ai": {
        "snapshot_vm_before_fw_edit": True,
    },
}

# Map legacy internal node keys <-> canonical config keys
NODE_KEY_TO_ROLE = {
    "pve": "hypervisor",
    "hypervisor": "hypervisor",
    "zima": "router",
    "router": "router",
    "slate": "ap",
    "ap": "ap",
    "nano": "kvm",
    "kvm": "kvm",
}


def get_config_path() -> Path:
    override = os.environ.get("HOMELAB_CONFIG_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    return DEFAULT_CONFIG_PATH


def expand_path(val: str) -> Path:
    return Path(os.path.expandvars(str(val or ""))).expanduser()


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            # For user-supplied maps (nic_meta, known_devices, expected_listeners, peer_lan_ips, nic_thermal_sensors),
            # replace empty defaults cleanly or merge keys as appropriate.
            if k in ("nic_meta", "nic_thermal_sensors", "known_devices", "peer_lan_ips", "expected_listeners"):
                out[k] = copy.deepcopy(v)
            else:
                out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _apply_env_overrides(cfg: Dict[str, Any]) -> Dict[str, Any]:
    env = os.environ
    if env.get("HOMELAB_STACK_NAME"):
        cfg["stack"]["name"] = env["HOMELAB_STACK_NAME"].strip()
    if env.get("HOMELAB_OP_VAULT"):
        cfg["auth"]["op_vault"] = env["HOMELAB_OP_VAULT"].strip()
    if env.get("HOMELAB_SSH_KEY"):
        cfg["auth"]["ssh_identity_file"] = env["HOMELAB_SSH_KEY"].strip()

    hv = cfg["nodes"]["hypervisor"]
    if env.get("HOMELAB_PVE_HOST"):
        hv["ssh_host"] = env["HOMELAB_PVE_HOST"].strip()
        hv["enabled"] = True
    if env.get("HOMELAB_PVE_IP"):
        hv["ip"] = env["HOMELAB_PVE_IP"].strip()

    rt = cfg["nodes"]["router"]
    if env.get("HOMELAB_ROUTER_HOST"):
        rt["ssh_host"] = env["HOMELAB_ROUTER_HOST"].strip()
        rt["enabled"] = True
    if env.get("HOMELAB_ROUTER_IP"):
        rt["ip"] = env["HOMELAB_ROUTER_IP"].strip()
    if env.get("AGH_BASE_URL"):
        rt["adguard"]["base_url"] = env["AGH_BASE_URL"].strip()
        rt["adguard"]["enabled"] = True
    if env.get("AGH_OP_ITEM_ID"):
        rt["adguard"]["op_item_id"] = env["AGH_OP_ITEM_ID"].strip()

    ap = cfg["nodes"]["ap"]
    if env.get("HOMELAB_AP_HOST"):
        ap["ssh_host"] = env["HOMELAB_AP_HOST"].strip()
        ap["enabled"] = True
    if env.get("HOMELAB_AP_IP"):
        ap["ip"] = env["HOMELAB_AP_IP"].strip()

    kvm = cfg["nodes"]["kvm"]
    if env.get("NANO_HOST"):
        kvm["primary_host"] = env["NANO_HOST"].strip()
        kvm["enabled"] = True
    if env.get("NANO_FALLBACK_HOST"):
        kvm["fallback_host"] = env["NANO_FALLBACK_HOST"].strip()
    if env.get("NANO_OP_ITEM_ID"):
        kvm["op_item_id"] = env["NANO_OP_ITEM_ID"].strip()

    ts = cfg["tailscale"]
    if env.get("TAILSCALE_TAILNET"):
        ts["tailnet"] = env["TAILSCALE_TAILNET"].strip()
    if env.get("TAILSCALE_TAILNET_DOMAIN"):
        ts["tailnet_domain"] = env["TAILSCALE_TAILNET_DOMAIN"].strip()

    sh = cfg["smart_home"]
    ha_url_env = env.get("HOMELAB_HA_URL") or env.get("HA_URL")
    if ha_url_env:
        sh["base_url"] = ha_url_env.strip().rstrip("/")
        if not sh.get("web_url"):
            sh["web_url"] = sh["base_url"]
        sh["enabled"] = True
    if env.get("HOMELAB_HA_TOKEN") or env.get("HA_TOKEN"):
        if sh.get("base_url") or sh.get("web_url"):
            sh["enabled"] = True
    if env.get("HA_OP_ITEM_ID"):
        sh["op_item_id"] = env["HA_OP_ITEM_ID"].strip()

    ns = cfg["net_sensor"]
    if env.get("HOMELAB_SENSOR_URL"):
        ns["api_url"] = env["HOMELAB_SENSOR_URL"].strip().rstrip("/")
        ns["enabled"] = True
    if env.get("HOMELAB_SENSOR_VLOGS_URL"):
        ns["vlogs_url"] = env["HOMELAB_SENSOR_VLOGS_URL"].strip().rstrip("/")
        ns["enabled"] = True
    if env.get("HOMELAB_SENSOR_IP"):
        ns["ip"] = env["HOMELAB_SENSOR_IP"].strip()
        ns["enabled"] = True

    us = cfg["unifi_switch"]
    if env.get("HOMELAB_UNIFI_URL") or env.get("UNIFI_CONTROLLER_URL"):
        us["controller_url"] = (env.get("HOMELAB_UNIFI_URL") or env.get("UNIFI_CONTROLLER_URL") or "").strip().rstrip("/")
        if not us.get("web_url"):
            us["web_url"] = us["controller_url"]
        us["enabled"] = True
    if env.get("UNIFI_OP_ITEM_ID"):
        us["op_item_id"] = env["UNIFI_OP_ITEM_ID"].strip()

    return cfg


def load_config(force: bool = False) -> Dict[str, Any]:
    cfg_path = get_config_path()
    path_str = str(cfg_path)
    exists = cfg_path.is_file()
    mtime = cfg_path.stat().st_mtime if exists else -1.0

    with _CFG_LOCK:
        if (
            not force
            and _CFG_CACHE["data"] is not None
            and _CFG_CACHE["path"] == path_str
            and _CFG_CACHE["mtime"] == mtime
        ):
            return _CFG_CACHE["data"]

        raw_user: Dict[str, Any] = {}
        parse_error = ""
        if exists:
            try:
                loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw_user = loaded
                else:
                    parse_error = "Config root must be a JSON object"
            except Exception as exc:
                parse_error = f"JSON parse error: {exc}"

        merged = _deep_merge(DEFAULT_CONFIG, raw_user)
        merged = _apply_env_overrides(merged)
        merged["_meta"] = {
            "config_path": path_str,
            "configured": exists and not parse_error,
            "parse_error": parse_error,
        }

        _CFG_CACHE["path"] = path_str
        _CFG_CACHE["mtime"] = mtime
        _CFG_CACHE["data"] = merged
        return merged


def invalidate_cache() -> None:
    with _CFG_LOCK:
        _CFG_CACHE["data"] = None
        _CFG_CACHE["mtime"] = -1.0


def get_node_cfg(key: str) -> Dict[str, Any]:
    cfg = load_config()
    role = NODE_KEY_TO_ROLE.get(key, key)
    return (cfg.get("nodes") or {}).get(role) or {}


def is_node_enabled(key: str) -> bool:
    return bool(get_node_cfg(key).get("enabled", False))


def get_known_devices() -> Dict[str, Dict[str, str]]:
    cfg = load_config()
    kd = cfg.get("known_devices") or {}
    return kd if isinstance(kd, dict) else {}


def get_expected_listeners(node_key: str) -> Dict[int, str]:
    nc = get_node_cfg(node_key)
    raw = nc.get("expected_listeners") or {}
    out: Dict[int, str] = {}
    for k, v in raw.items():
        try:
            out[int(k)] = str(v)
        except (TypeError, ValueError):
            continue
    return out


def get_pve_nic_meta() -> Dict[str, Dict[str, str]]:
    return dict(get_node_cfg("hypervisor").get("nic_meta") or {})


def get_pve_nic_sensors() -> Dict[str, str]:
    return dict(get_node_cfg("hypervisor").get("nic_thermal_sensors") or {})


def get_peer_lan_ips() -> Dict[str, str]:
    cfg = load_config()
    return dict((cfg.get("mesh") or {}).get("peer_lan_ips") or {})


def get_smart_home_cfg() -> Dict[str, Any]:
    cfg = load_config()
    return dict(cfg.get("smart_home") or {})


def get_net_sensor_cfg() -> Dict[str, Any]:
    cfg = load_config()
    return dict(cfg.get("net_sensor") or {})


def get_unifi_switch_cfg() -> Dict[str, Any]:
    cfg = load_config()
    return dict(cfg.get("unifi_switch") or {})


def get_ssh_identity_file() -> Optional[Path]:
    cfg = load_config()
    raw = str((cfg.get("auth") or {}).get("ssh_identity_file") or "").strip()
    if not raw:
        return None
    p = expand_path(raw)
    return p if p.is_file() else None


def get_op_vault() -> str:
    cfg = load_config()
    return str((cfg.get("auth") or {}).get("op_vault") or "Bot").strip()


def _parse_net(cidr: str) -> Optional[ipaddress.IPv4Network]:
    s = str(cidr or "").strip()
    if not s:
        return None
    try:
        net = ipaddress.ip_network(s, strict=False)
        return net if isinstance(net, ipaddress.IPv4Network) else None
    except ValueError:
        return None


def get_network_cidrs() -> Dict[str, Any]:
    cfg = load_config()
    st = cfg.get("stack") or {}
    lan_cidr = str(st.get("lan_cidr") or "192.168.1.0/24").strip()
    iot_cidr = str(st.get("iot_cidr") or "").strip()
    up_cidr = str(st.get("upstream_cidr") or "").strip()
    admin_ips = set(str(x).strip() for x in (st.get("admin_ips") or []) if str(x).strip())
    # Automatically treat configured Peer Mesh LAN IPs as trusted admin workstations
    for ip in get_peer_lan_ips().values():
        if ip:
            admin_ips.add(str(ip).strip())
    return {
        "lan_cidr": lan_cidr,
        "lan_net": _parse_net(lan_cidr),
        "iot_cidr": iot_cidr,
        "iot_net": _parse_net(iot_cidr),
        "iot_vlan_label": str(st.get("iot_vlan_label") or "IoT VLAN").strip(),
        "upstream_cidr": up_cidr,
        "upstream_net": _parse_net(up_cidr),
        "upstream_label": str(st.get("upstream_label") or "Upstream WAN").strip(),
        "local_domain": str(st.get("local_domain") or "home.arpa").strip().lstrip("."),
        "admin_ips": admin_ips,
    }


def get_public_ui_meta() -> Dict[str, Any]:
    """Return non-secret topology metadata consumed by dashboard_ui.html."""
    cfg = load_config()
    st = cfg.get("stack") or {}
    hv = get_node_cfg("hypervisor")
    rt = get_node_cfg("router")
    ap = get_node_cfg("ap")
    kvm = get_node_cfg("kvm")
    agh = rt.get("adguard") or {}
    ts = cfg.get("tailscale") or {}
    sh = cfg.get("smart_home") or {}
    ns = cfg.get("net_sensor") or {}
    us = cfg.get("unifi_switch") or {}
    meta = cfg.get("_meta") or {}

    hv_ip = str(hv.get("ip") or "")
    rt_ip = str(rt.get("ip") or "")
    ap_ip = str(ap.get("ip") or "")
    kvm_host = str(kvm.get("primary_host") or "")
    agh_url = str(agh.get("base_url") or (f"https://{rt_ip}:3000" if rt_ip else ""))
    kvm_url = str(kvm.get("web_url") or (f"https://{kvm_host}" if kvm_host else ""))

    rt_cap = list(rt.get("capture_interfaces") or [])
    if not rt_cap:
        rt_cap = [x for x in (rt.get("wan_if"), rt.get("lan_if"), rt.get("iot_if"), rt.get("tailscale_if"), "any") if x]

    ap_cap = list(ap.get("capture_interfaces") or ["br-lan", "eth0", "any"])

    pills = []
    if st.get("lan_cidr"):
        pills.append(str(st["lan_cidr"]))
    if st.get("iot_cidr"):
        pills.append(str(st.get("iot_vlan_label") or "IoT VLAN"))
    if kvm.get("enabled"):
        pills.append(str(kvm.get("oob_network_label") or "OOB KVM"))
    elif ts.get("enabled"):
        pills.append("Tailscale")

    return {
        "configured": bool(meta.get("configured")),
        "config_path": str(meta.get("config_path") or DEFAULT_CONFIG_PATH),
        "parse_error": str(meta.get("parse_error") or ""),
        "stack_name": str(st.get("name") or "Homelab"),
        "lan_cidr": str(st.get("lan_cidr") or ""),
        "iot_cidr": str(st.get("iot_cidr") or ""),
        "iot_vlan_label": str(st.get("iot_vlan_label") or "IoT VLAN"),
        "upstream_label": str(st.get("upstream_label") or "Upstream WAN"),
        "local_domain": str(st.get("local_domain") or "home.arpa"),
        "topology_pill": " · ".join(pills) if pills else "Configure ~/.config/homelab/config.json",
        "nodes": {
            "pve": {
                "enabled": bool(hv.get("enabled")),
                "label": str(hv.get("label") or "Proxmox VE Host"),
                "tab_label": str(hv.get("tab_label") or "Hypervisor"),
                "ssh_host": str(hv.get("ssh_host") or "pve"),
                "ip": hv_ip,
                "web_url": str(hv.get("web_url") or (f"https://{hv_ip}:8006" if hv_ip else "")),
                "router_vmid": int(hv.get("router_vmid") or 100),
                "router_vm_label": str(hv.get("router_vm_label") or rt.get("ssh_host") or "router"),
            },
            "zima": {
                "enabled": bool(rt.get("enabled")),
                "label": str(rt.get("label") or "OpenWrt Router"),
                "ssh_host": str(rt.get("ssh_host") or "router"),
                "ip": rt_ip,
                "web_url": str(rt.get("web_url") or (f"https://{rt_ip}" if rt_ip else "")),
                "wan_if": str(rt.get("wan_if") or "eth0"),
                "lan_if": str(rt.get("lan_if") or "eth1"),
                "iot_if": str(rt.get("iot_if") or ""),
                "tailscale_if": str(rt.get("tailscale_if") or "tailscale0"),
                "capture_interfaces": rt_cap,
                "adguard_enabled": bool(agh.get("enabled")),
                "adguard_url": agh_url,
            },
            "slate": {
                "enabled": bool(ap.get("enabled")),
                "label": str(ap.get("label") or "Wi-Fi AP"),
                "tab_label": str(ap.get("tab_label") or "Wi-Fi AP"),
                "ssh_host": str(ap.get("ssh_host") or "ap"),
                "ip": ap_ip,
                "travel_ip": str(ap.get("travel_ip") or "192.168.8.1"),
                "web_url": str(ap.get("web_url") or (f"http://{ap_ip}" if ap_ip else "")),
                "has_pwm_fan": bool(ap.get("has_pwm_fan", True)),
                "has_lcd_hud": bool(ap.get("has_lcd_hud", False)),
                "capture_interfaces": ap_cap,
            },
            "nano": {
                "enabled": bool(kvm.get("enabled")),
                "label": str(kvm.get("label") or "NanoKVM-Pro OOB"),
                "tab_label": str(kvm.get("tab_label") or "NanoKVM"),
                "ssh_host": str(kvm.get("ssh_host") or "kvm"),
                "primary_host": kvm_host,
                "fallback_host": str(kvm.get("fallback_host") or "10.41.30.1"),
                "web_url": kvm_url,
                "oob_network_label": str(kvm.get("oob_network_label") or "OOB Wi-Fi + Tailscale"),
                "target_label": str(kvm.get("target_label") or "Hypervisor Console"),
            },
        },
        "mesh_enabled": bool((cfg.get("mesh") or {}).get("enabled", True)),
        "tailscale_enabled": bool(ts.get("enabled", True)),
        "smart_home": {
            "enabled": bool(sh.get("enabled", False)),
            "provider": str(sh.get("provider") or "home_assistant"),
            "label": str(sh.get("label") or "Home Assistant · Smart Home"),
            "tab_label": str(sh.get("tab_label") or "Smart Home"),
            "web_url": str(sh.get("web_url") or sh.get("base_url") or ""),
            "utility_rate_per_kwh": float(sh.get("utility_rate_per_kwh") or 0.115),
            "circuit_limit_watts": float(sh.get("circuit_limit_watts") or 1800.0),
        },
        "net_sensor": {
            "enabled": bool(ns.get("enabled", False)),
            "label": str(ns.get("label") or "Deep Network Analytics Sensor"),
            "tab_label": str(ns.get("tab_label") or "Deep Analytics"),
            "host": str(ns.get("host") or "net-sensor"),
            "ip": str(ns.get("ip") or ""),
            "ctid": ns.get("ctid"),
            "api_url": str(ns.get("api_url") or (f"http://{ns.get('ip')}:9440" if ns.get("ip") else "")),
            "vlogs_url": str(ns.get("vlogs_url") or (f"http://{ns.get('ip')}:9428" if ns.get("ip") else "")),
            "grafana_url": str(ns.get("grafana_url") or (f"http://{ns.get('ip')}:3000" if ns.get("ip") else "")),
            "ntopng_url": str(ns.get("ntopng_url") or (f"https://{ns.get('ip')}:3001" if ns.get("ip") else "")),
            "mitmproxy_url": str(ns.get("mitmproxy_url") or (f"http://{ns.get('ip')}:8081" if ns.get("ip") else "")),
            "pcap_cap_gb": int(ns.get("pcap_cap_gb") or 80),
            "retention_days": int(ns.get("retention_days") or 90),
            "span_src_iface": str(ns.get("span_src_iface") or "tap100i1"),
            "span_dst_iface": str(ns.get("span_dst_iface") or "veth104i1"),
            "pixel_peer_label": str(ns.get("pixel_peer_label") or "Mobile Edge"),
        },
        "unifi_switch": {
            "enabled": bool(us.get("enabled", False)),
            "label": str(us.get("label") or "Ubiquiti UniFi Flex Mini 2.5G"),
            "tab_label": str(us.get("tab_label") or "UniFi Switch"),
            "controller_url": str(us.get("controller_url") or ""),
            "web_url": str(us.get("web_url") or us.get("controller_url") or ""),
            "switch_ip": str(us.get("switch_ip") or ""),
            "switch_mac": str(us.get("switch_mac") or ""),
            "ctid": us.get("ctid"),
            "cable_modem_enabled": bool((us.get("cable_modem") or {}).get("enabled", False)),
            "cable_modem_label": str((us.get("cable_modem") or {}).get("label") or "DOCSIS 3.1 Cable Modem"),
            "cable_modem_url": str((us.get("cable_modem") or {}).get("web_url") or ""),
            "downstream_router_label": str((us.get("downstream_router") or {}).get("label") or "House Wi-Fi Router"),
        },
        "any_hardware_enabled": any(bool(x.get("enabled")) for x in (hv, rt, ap, kvm)) or bool(sh.get("enabled")) or bool(ns.get("enabled")) or bool(us.get("enabled")),
    }


def redact_config(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            if _SENSITIVE_KEY_RE.search(str(k)) and isinstance(v, str) and v:
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_config(v)
        return out
    if isinstance(obj, list):
        return [redact_config(x) for x in obj]
    return obj


def _write_owner_only(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    raw = text.encode("utf-8")
    if IS_WINDOWS:
        tmp.write_bytes(raw)
        try:
            user = os.environ.get("USERNAME", "")
            if user:
                kw: Dict[str, Any] = {}
                if hasattr(subprocess, "CREATE_NO_WINDOW"):
                    kw["creationflags"] = subprocess.CREATE_NO_WINDOW
                subprocess.run(
                    ["icacls", str(tmp), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    **kw,
                )
        except Exception:
            pass
        os.replace(tmp, path)
    else:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
        try:
            os.write(fd, raw)
        finally:
            os.close(fd)
        os.replace(tmp, path)


def scaffold_config(target: Optional[Path] = None, overwrite: bool = False) -> Dict[str, Any]:
    dst = (target or get_config_path()).expanduser()
    if dst.exists() and not overwrite:
        return {
            "ok": True,
            "created": False,
            "path": str(dst),
            "message": f"Config already exists at {dst}. Pass overwrite=true to replace it.",
        }
    backup = ""
    if dst.exists():
        backup = str(dst) + time.strftime(".%Y%m%d-%H%M%S.bak")
        _write_owner_only(Path(backup), dst.read_text(encoding="utf-8", errors="replace"))
    if EXAMPLE_CONFIG_PATH.is_file():
        content = EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8")
    else:
        content = json.dumps(DEFAULT_CONFIG, indent=2) + "\n"
    _write_owner_only(dst, content)
    invalidate_cache()
    return {
        "ok": True,
        "created": True,
        "path": str(dst),
        "backup": backup,
        "message": f"Scaffolded {dst} from config.example.json (owner-only permissions). Edit your SSH hosts, IPs, and enabled nodes."
        + (f" The previous config is in {backup}." if backup else ""),
    }


def validate_config(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    c = cfg if cfg is not None else load_config(force=True)
    meta = c.get("_meta") or {}
    checks: List[Dict[str, Any]] = []
    errors: List[str] = []
    warnings: List[str] = []

    def rec(name: str, ok: bool, detail: str, level: str = "warn") -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})
        if not ok:
            if level == "error":
                errors.append(f"{name}: {detail}")
            else:
                warnings.append(f"{name}: {detail}")

    if meta.get("parse_error"):
        rec("config_json", False, meta["parse_error"], level="error")
    elif meta.get("configured"):
        rec("config_json", True, f"Loaded {meta['config_path']}")
    else:
        rec(
            "config_json",
            False,
            f"Not found at {meta.get('config_path')} (run `homelab_config(action='scaffold')` or copy config.example.json)",
            level="warn",
        )

    st = c.get("stack") or {}
    for field in ("lan_cidr", "iot_cidr", "upstream_cidr"):
        val = str(st.get(field) or "").strip()
        if val:
            ok = _parse_net(val) is not None
            rec(f"cidr_{field}", ok, val if ok else f"Invalid IPv4 CIDR: {val}", level="error")

    enabled_nodes = []
    for role in ("hypervisor", "router", "ap", "kvm"):
        nc = (c.get("nodes") or {}).get(role) or {}
        if nc.get("enabled"):
            enabled_nodes.append(role)
            ssh_h = str(nc.get("ssh_host") or "").strip()
            rec(f"node_{role}_ssh", bool(ssh_h), f"ssh_host={ssh_h}" if ssh_h else "Missing ssh_host", level="error")
            if role == "router" and (nc.get("adguard") or {}).get("enabled"):
                agh = nc["adguard"]
                has_env = bool(os.environ.get(agh.get("username_env", "ADGUARD_USERNAME")) and os.environ.get(agh.get("password_env", "ADGUARD_PASSWORD")))
                has_file = expand_path(agh.get("creds_file", "")).is_file()
                has_op = bool(agh.get("op_item_id"))
                rec(
                    "adguard_auth",
                    has_env or has_file or has_op,
                    "env" if has_env else ("creds_file" if has_file else ("1password" if has_op else "Set ADGUARD_USERNAME/ADGUARD_PASSWORD, creds_file, or op_item_id")),
                    level="warn",
                )
            if role == "kvm":
                has_host = bool(nc.get("primary_host") or nc.get("fallback_host"))
                rec("kvm_host", has_host, nc.get("primary_host") or nc.get("fallback_host") or "Missing primary_host", level="error")
                has_env = bool(os.environ.get(nc.get("password_env", "NANOKVM_PASSWORD")) or os.environ.get(nc.get("api_key_env", "NANOKVM_API_KEY")))
                has_file = expand_path(nc.get("creds_file", "")).is_file()
                has_op = bool(nc.get("op_item_id"))
                rec(
                    "kvm_auth",
                    has_env or has_file or has_op,
                    "env" if has_env else ("creds_file" if has_file else ("1password" if has_op else "Set NANOKVM_PASSWORD / NANOKVM_API_KEY, creds_file, or op_item_id")),
                    level="warn",
                )

    mesh = c.get("mesh") or {}
    if mesh.get("enabled"):
        pf = expand_path(mesh.get("peers_file", "~/.config/antigravity-mesh/peers.json"))
        rec("mesh_peers", pf.is_file(), str(pf) if pf.is_file() else f"Optional Peer Mesh file not found: {pf}", level="warn")

    ts = c.get("tailscale") or {}
    if ts.get("enabled"):
        has_ts_env = bool(os.environ.get("TAILSCALE_OAUTH_CLIENT_ID") and os.environ.get("TAILSCALE_OAUTH_CLIENT_SECRET"))
        has_ts_file = expand_path(ts.get("creds_file", "")).is_file()
        has_ts_bin = bool(shutil.which("tailscale") or shutil.which("tailscale.exe"))
        rec(
            "tailscale_ready",
            has_ts_env or has_ts_file or has_ts_bin,
            "oauth/cli ready" if (has_ts_env or has_ts_file or has_ts_bin) else "Install Tailscale CLI or set TAILSCALE_OAUTH_CLIENT_ID/SECRET",
            level="warn",
        )

    sh = c.get("smart_home") or {}
    if sh.get("enabled"):
        has_url = bool(sh.get("base_url") or sh.get("web_url") or os.environ.get(sh.get("url_env", "HA_URL")))
        has_env = bool(os.environ.get(sh.get("token_env", "HA_TOKEN")) or os.environ.get("HOMELAB_HA_TOKEN"))
        has_file = expand_path(sh.get("creds_file", "")).is_file()
        has_op = bool(sh.get("op_item_id"))
        rec("smart_home_url", has_url or has_file, sh.get("base_url") or sh.get("web_url") or ("from creds_file" if has_file else "Missing smart_home.base_url"), level="error")
        rec(
            "smart_home_auth",
            has_env or has_file or has_op,
            "env" if has_env else ("creds_file" if has_file else ("1password" if has_op else "Set HA_TOKEN, creds_file, or smart_home.op_item_id")),
            level="warn",
        )

    ns = c.get("net_sensor") or {}
    if ns.get("enabled"):
        has_ns_ep = bool(ns.get("api_url") or ns.get("vlogs_url") or ns.get("ip"))
        rec(
            "net_sensor_endpoint",
            has_ns_ep,
            str(ns.get("api_url") or ns.get("ip") or "Missing net_sensor.api_url or net_sensor.ip"),
            level="error",
        )
        has_ctrl = bool(ns.get("ssh_host") or ns.get("pve_ssh_host") or ((c.get("nodes") or {}).get("hypervisor") or {}).get("ssh_host"))
        rec(
            "net_sensor_control",
            has_ctrl,
            f"pve/ctid={ns.get('ctid')}" if (ns.get("pve_ssh_host") or not ns.get("ssh_host")) else f"ssh={ns.get('ssh_host')}",
            level="warn",
        )

    us = c.get("unifi_switch") or {}
    if us.get("enabled"):
        has_url = bool(us.get("controller_url") or us.get("web_url"))
        has_env = bool(os.environ.get(us.get("password_env", "UNIFI_PASSWORD")))
        has_file = expand_path(us.get("creds_file", "")).is_file()
        has_op = bool(us.get("op_item_id"))
        rec("unifi_controller_url", has_url, str(us.get("controller_url") or "Missing unifi_switch.controller_url"), level="error")
        rec(
            "unifi_auth",
            has_env or has_file or has_op,
            "env" if has_env else ("creds_file" if has_file else ("1password" if has_op else "Set UNIFI_PASSWORD, creds_file, or unifi_switch.op_item_id")),
            level="warn",
        )

    return {
        "ok": len(errors) == 0,
        "configured": bool(meta.get("configured")),
        "config_path": meta.get("config_path"),
        "enabled_nodes": enabled_nodes,
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Homelab configuration manager (zero-dep stdlib).")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser("init", help="Scaffold ~/.config/homelab/config.json from config.example.json")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config.json")
    p_init.add_argument("--path", default="", help="Custom config file path")
    sub.add_parser("validate", help="Validate current Homelab configuration")
    sub.add_parser("status", help="Print redacted active configuration summary")
    args = parser.parse_args(argv)

    if args.cmd == "init":
        res = scaffold_config(Path(args.path) if args.path else None, overwrite=bool(args.force))
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.cmd == "validate":
        res = validate_config()
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1
    if args.cmd == "status":
        cfg = redact_config(load_config(force=True))
        print(json.dumps(cfg, indent=2))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
