"""Synthetic Homelab: invented probe output, read by the plugin's own parsers, threat detectors and scoring."""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from harness import REPO

NOW = datetime.now(timezone.utc).replace(hour=17, minute=0, second=0, microsecond=0)
GB = 1024**3
MAC, WIN, PHONE = "studio-mac", "studio-win", "studio-phone"
# Addresses reserved for documentation, so no flow points at a real server.
SITES = {
    "203.0.113.10": ("api.github.example", "GitHub", "US"),
    "203.0.113.22": ("video.stream.example", "Fastly", "US"),
    "203.0.113.31": ("sync.photos.example", "Google", "US"),
    "203.0.113.45": ("time.clock.example", "Cloudflare", "US"),
    "203.0.113.77": ("k9f2x8q4m7p1v3z6.telemetry-kit.example", "Telemetry Kit", "NL"),
    "198.51.100.42": ("", "Example VPN", "SE"),
    "198.51.100.90": ("", "Unknown Hosting", "NL"),
}


def t(hours: float) -> str:
    return (NOW + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def mac(n: int) -> str:
    return f"02:00:00:00:00:{n:02x}"


def _config() -> Dict[str, Any]:
    cfg = json.loads((REPO / "plugins/homelab/config.example.json").read_text(encoding="utf-8"))
    cfg["stack"].update(name="Sunroom Lab", admin_ips=["192.168.1.10", "192.168.1.11"])
    nodes = cfg["nodes"]
    nodes["hypervisor"].update(label="Proxmox server")
    nodes["router"].update(label="OpenWrt router")
    nodes["ap"].update(enabled=True, label="Wi-Fi 7 access point")
    nodes["kvm"].update(enabled=True, label="NanoKVM remote screen", primary_host="kvm.example.com", web_url="https://kvm.example.com")
    cfg["mesh"]["peer_lan_ips"] = {MAC: "192.168.1.10", WIN: "192.168.1.11", PHONE: "192.168.1.12"}
    cfg["tailscale"].update(tailnet_domain="example.com", protected_devices=[MAC, WIN, "router"])
    cfg["smart_home"].update(enabled=True, label="Smart home", pending_devices=[{"name": "Hall lamp plug", "ip": "192.168.20.29", "mac": mac(0x29), "type": "plug", "note": "Waiting to join the Wi-Fi"}])
    cfg["unifi_switch"].update(enabled=True, label="Desk switch", switch_mac=mac(0x40))
    known = cfg["known_devices"]
    for old, new, role in (("192.168.1.10", MAC, "Mac workstation"), ("192.168.1.11", WIN, "Windows workstation"), ("192.168.1.12", PHONE, "Phone")):
        known[old].update(name=new, role=role)
    known["192.168.1.3"] = {"name": "ap", "role": "Wi-Fi access point"}
    known["192.168.20.51"] = {"name": "air-sensor", "role": "Air quality sensor"}
    return cfg


def _pve() -> Dict[str, Any]:
    def nic(name: str, speed: int, rx: int, tx: int) -> Dict[str, Any]:
        return {"iface": name, "operstate": "up", "speed_mbps": speed, "duplex": "full", "mtu": 1500, "rx_bytes": rx * GB, "tx_bytes": tx * GB, "rx_packets": rx * 900000, "tx_packets": tx * 900000, "rx_errors": 0, "tx_errors": 0, "rx_drops": 0, "tx_drops": 0}

    def guest(vmid: int, name: str, cpu: float, mem: float, top: float, **extra: Any) -> Dict[str, Any]:
        return {"vmid": vmid, "name": name, "status": "running", "cpu": cpu, "cpus": 2, "mem": mem * GB, "maxmem": top * GB, "uptime": 1814400, "netin": 212 * GB, "netout": 88 * GB, **extra}

    listen = "\n".join(f'tcp LISTEN 0 128 {bind}:{port} 0.0.0.0:* users:(("{proc}",pid=1,fd=3))' for bind, port, proc in (("192.168.1.2", 22, "sshd"), ("127.0.0.1", 85, "pvedaemon"), ("192.168.1.2", 8006, "pveproxy"), ("192.168.1.2", 3128, "spiceproxy")))
    return {
        "hostname": "pve", "kernel": "6.14.8-2-pve", "uptime_s": 1814400, "loadavg": [0.42, 0.38, 0.35], "cpu_model": "Intel N150", "cpu_count": 4, "cpu_mhz": "38%", "cpu_stat": "pve",
        "mem": {"total_bytes": 16 * GB, "available_bytes": int(9.1 * GB), "used_bytes": int(6.9 * GB), "swap_total_bytes": 0, "swap_used_bytes": 0},
        "nics": [nic("nic0", 2500, 812, 164), nic("nic1", 2500, 402, 1188), nic("vmbr0", 2500, 810, 163), nic("vmbr1", 2500, 400, 1180)],
        "sensors": {"coretemp-isa-0000/Package id 0": 54.0, "coretemp-isa-0000/Core 0": 52.0, "coretemp-isa-0000/Core 1": 54.0, "acpitz-acpi-0/temp1": 47.0},
        "disks": [{"label": "Root Filesystem", "mount": "/", "dev": "/dev/mapper/pve-root", "total_gb": 58.0, "used_gb": 11.2, "avail_gb": 46.8, "use_pct": 19.3}, {"label": "Data Storage (data-ssd)", "mount": "/mnt/pve/data-ssd", "dev": "/dev/sda1", "total_gb": 931.0, "used_gb": 214.6, "avail_gb": 716.4, "use_pct": 23.0}],
        "smart_ssd": {"health": "PASSED", "device": "/dev/sda", "model": "Example SSD 1TB", "reallocated_sectors": 0, "power_on_hours": 6120, "wear_leveling_pct_remaining": 98, "wear_leveling_count": 21, "temp_c": 36, "tbw_tb": 14.2},
        "root_noatime": True, "ssd_noatime": True, "fstrim_timer": "active", "journal_usage": "Archived and active journals take up 48.0M in the file system.",
        "vms": [guest(100, "router", 0.031, 0.4, 1.0)],
        "lxcs": [guest(103, "home-assistant", 0.022, 1.1, 2.0), guest(105, "switch-controller", 0.014, 0.9, 2.0)],
        "guest_configs": {"qemu:100": {"cores": "2", "memory": "1024", "onboot": "1", "cpu": "host", "net0": "virtio,bridge=vmbr0", "net1": "virtio,bridge=vmbr1"}, "lxc:103": {"cores": "2", "memory": "2048", "onboot": "1", "unprivileged": "1"}, "lxc:105": {"cores": "2", "memory": "2048", "onboot": "1", "unprivileged": "1"}},
        "guest_snapshots": {"qemu:100": ["before-firewall-edit", "weekly"], "lxc:103": ["weekly"], "lxc:105": []},
        "vzdump_backups": [{"file": f"vzdump-{kind}-{vmid}-weekly.zst", "storage_dir": "/mnt/pve/data-ssd/dump", "guest_type": kind, "vmid": vmid, "size_mb": size, "mtime_utc": t(-62), "age_hours": 62.0} for kind, vmid, size in (("qemu", 100, 84.2), ("lxc", 103, 612.8), ("lxc", 105, 498.1))],
        "auto_snapshots_timer": "active", "mzima_brain": {"present": False},
        "storage_pools": [{"name": "local", "type": "dir", "status": "active", "total_gb": 58.0, "used_gb": 11.2, "avail_gb": 46.8, "use_pct": 19.3}, {"name": "data-ssd", "type": "dir", "status": "active", "total_gb": 931.0, "used_gb": 214.6, "avail_gb": 716.4, "use_pct": 23.0}],
        "pve_firewall_status": "Status: enabled/running", "pve_firewall_policy_in": "DROP", "pve_firewall_rules": ["IN ACCEPT -source 192.168.1.10 -p tcp -dport 22,8006", "IN ACCEPT -source 192.168.1.11 -p tcp -dport 22,8006"], "vmbr0_has_ip": False, "pcie_aspm_off": True, "iommu_on": True,
        "sysctls": {"net.ipv4.ip_forward": "0", "net.ipv4.conf.all.rp_filter": "1", "net.ipv4.conf.all.arp_ignore": "1", "net.core.default_qdisc": "fq_codel"}, "sshd_password_auth": "no", "listeners_raw": listen,
        "services": ["chrony.service", "pve-firewall.service", "pvedaemon.service", "pveproxy.service", "pvestatd.service", "ssh.service", "smartmontools.service"],
    }


def _meminfo(total: int, free: int) -> str:
    return f"MemTotal: {total} kB\nMemAvailable: {free} kB\n"


def _netdev(rows: Dict[str, List[int]]) -> str:
    return "\n".join(f"{name}: {rx * GB} {rx * 800000} 0 0 0 0 0 0 {tx * GB} {tx * 800000} 0 0 0 0 0 0" for name, (rx, tx) in rows.items())


def _netstat(rows: List[Any]) -> str:
    return "\n".join(f"{proto} 0 0 {bind}:{port} 0.0.0.0:* {'LISTEN ' if proto == 'tcp' else ''}{pid}/{proc}" for pid, (proto, bind, port, proc) in enumerate(rows, 1200))


def _ps(names: List[str]) -> str:
    return "\n".join(f"{1200 + i} root {4200 + i * 310} S {name}" for i, name in enumerate(names))


def _tailscale(name: str, ip: str) -> str:
    peers = {f"p{i}": {"HostName": n, "DNSName": f"{n}.example.com.", "TailscaleIPs": [f"100.64.0.{10 + i}"], "OS": os_, "Online": True, "Active": i < 2, "CurAddr": f"192.168.1.{10 + i}:41641", "Relay": "", "RxBytes": (9 - i) * GB, "TxBytes": (6 - i) * GB} for i, (n, os_) in enumerate(((MAC, "macOS"), (WIN, "windows"), (PHONE, "android")))}
    return json.dumps({"BackendState": "Running", "Version": "1.92.3", "Self": {"HostName": name, "DNSName": f"{name}.example.com.", "TailscaleIPs": [ip], "PrimaryRoutes": ["192.168.1.0/24"]}, "Peer": peers, "Health": []})


def _sections(parts: Dict[str, str]) -> str:
    return "\n".join(f"==={name}===\n{body}" for name, body in parts.items())


def _router() -> str:
    leases = (("192.168.1.10", MAC, 0x10), ("192.168.1.11", WIN, 0x11), ("192.168.1.12", PHONE, 0x12), ("192.168.1.3", "ap", 0x03), ("192.168.1.30", "living-room-tv", 0x30), ("192.168.20.21", "desk-lamp", 0x21), ("192.168.20.22", "shelf-light", 0x22), ("192.168.20.23", "corner-light", 0x23), ("192.168.20.25", "desk-plug", 0x25), ("192.168.20.26", "heater-plug", 0x26), ("192.168.20.51", "air-sensor", 0x51))

    def flow(proto: str, src: str, sport: int, dst: str, dport: int, out: int, back: int) -> str:
        num, state = (6, "ESTABLISHED ") if proto == "tcp" else (17, "")
        return f"ipv4 2 {proto} {num} 7000 {state}src={src} dst={dst} sport={sport} dport={dport} packets={out // 700 + 4} bytes={out} src={dst} dst=192.168.0.20 sport={dport} dport={sport} packets={back // 1200 + 4} bytes={back} [ASSURED] mark=0 use=1"

    flows = [
        flow("tcp", "192.168.1.30", 50210, "203.0.113.22", 443, 4_100_000, 612_000_000),
        flow("tcp", "192.168.1.10", 51844, "203.0.113.10", 443, 9_800_000, 88_000_000),
        flow("udp", "192.168.1.11", 51820, "198.51.100.42", 51820, 6_400_000, 41_000_000),
        flow("udp", "192.168.1.12", 40122, "203.0.113.31", 443, 26_000_000, 1_900_000),
        flow("tcp", "192.168.20.51", 49320, "203.0.113.77", 443, 410_000, 62_000),
        flow("tcp", "192.168.20.51", 49388, "198.51.100.90", 8883, 380_000, 21_000),
        flow("udp", "192.168.1.10", 123, "203.0.113.45", 123, 900, 900),
        flow("tcp", "192.168.1.10", 52110, "192.168.1.6", 8123, 1_200_000, 5_800_000),
        flow("tcp", "192.168.1.11", 61204, "192.168.1.2", 8006, 240_000, 2_100_000),
        flow("udp", "192.168.1.10", 41641, "192.168.1.11", 41641, 88_000_000, 140_000_000),
    ]
    rules = ["Allow-Admin-SSH", "Drop-IoT-to-LAN", "Drop-WAN-RFC1918", "Drop-LAN-NonAdmin-DoT", "Redirect-LAN-Rogue-DNS"]
    fw = "firewall.@defaults[0]=defaults\n" + "\n".join(f"firewall.@defaults[0].{k}='{v}'" for k, v in (("input", "DROP"), ("forward", "DROP"), ("syn_flood", "1"), ("drop_invalid", "1"), ("flow_offloading", "0"))) + "\n" + "\n".join(f"firewall.@rule[{i}].name='{r}'" for i, r in enumerate(rules))
    nft = "\n".join(f'counter packets {p} bytes {p * 64} comment "!fw4: {r}"' for r, p in zip(rules, (1840, 212, 96, 41, 1630)))
    hosts = "\n".join(f"dhcp.h{n}=host\ndhcp.h{n}.name='{name}'\ndhcp.h{n}.ip='{ip}'\ndhcp.h{n}.mac='{mac(n)}'" for ip, name, n in leases[:4])
    lease_end = int(NOW.timestamp()) + 30000
    return _sections({
        "META": "6.12.40\n1814400.0 0\n0.11 0.14 0.12 1/90 100\nzima\nDISTRIB_RELEASE='25.12.0'",
        "MEM": _meminfo(1000000, 640000),
        "DF": "Filesystem Size Used Available Use% Mounted\n/dev/root 480M 62M 408M 13% /\ntmpfs 488M 4M 484M 1% /tmp",
        "NETDEV": _netdev({"eth0": [812, 164], "eth1": [158, 790], "eth1.20": [2, 3], "tailscale0": [9, 14]}),
        "CT_COUNT": "268\n131072",
        "CONNTRACK": "\n".join(flows),
        "DHCP": "\n".join(f"{lease_end} {mac(n)} {ip} {name} *" for ip, name, n in leases),
        "ARP": "\n".join(f"{ip} dev {'eth1.20' if '.20.' in ip else 'eth1'} lladdr {mac(n)} REACHABLE" for ip, _name, n in leases),
        "FW_UCI": fw,
        "SSH_UCI": "dropbear.main.PasswordAuth='off'\ndropbear.main.RootPasswordAuth='off'",
        "NET_UCI": "network.globals.packet_steering='1'\nnetwork.wan=interface\nnetwork.wan.device='eth0'\nnetwork.wan.proto='dhcp'\nnetwork.lan=interface\nnetwork.lan.device='eth1'\nnetwork.lan.proto='static'\nnetwork.lan.ipaddr='192.168.1.1'\nnetwork.lan.netmask='255.255.255.0'\nnetwork.iot=interface\nnetwork.iot.device='eth1.20'\nnetwork.iot.proto='static'\nnetwork.iot.ipaddr='192.168.20.1'\nnetwork.iot.netmask='255.255.255.0'",
        "DHCP_UCI": "dhcp.main=dnsmasq\ndhcp.main.domain='homelab.home.arpa'\ndhcp.main.port='5353'\ndhcp.main.rebind_protection='1'\ndhcp.lan=dhcp\ndhcp.lan.start='100'\ndhcp.lan.limit='101'\ndhcp.lan.leasetime='12h'\n" + hosts,
        "SQM_UCI": "sqm.wan=queue\nsqm.wan.enabled='1'\nsqm.wan.interface='eth0'\nsqm.wan.qdisc='cake'\nsqm.wan.script='piece_of_cake.qos'\nsqm.wan.download='920000'\nsqm.wan.upload='38000'",
        "DOH_UCI": "https-dns-proxy.one=https-dns-proxy\nhttps-dns-proxy.one.resolver_url='https://dns.example/dns-query'\nhttps-dns-proxy.one.listen_addr='127.0.0.1'\nhttps-dns-proxy.one.listen_port='5053'",
        "SYSCTL": "net.ipv4.tcp_congestion_control = bbr\nnet.core.default_qdisc = fq_codel\nnet.netfilter.nf_conntrack_max = 131072",
        "NFT_COUNTERS": nft,
        "TS": _tailscale("router", "100.64.0.1"),
        "LISTEN": _netstat([("tcp", "192.168.1.1", 22, "dropbear"), ("udp", "192.168.1.1", 53, "AdGuardHome"), ("udp", "0.0.0.0", 67, "dnsmasq"), ("tcp", "192.168.1.1", 443, "uhttpd"), ("tcp", "192.168.1.1", 3000, "AdGuardHome"), ("udp", "0.0.0.0", 41641, "tailscaled"), ("tcp", "192.168.1.1", 5201, "iperf3")]),
        "PS": _ps(["/usr/sbin/dropbear -F", "/usr/bin/AdGuardHome", "/usr/sbin/dnsmasq", "/usr/sbin/uhttpd", "/usr/sbin/tailscaled", "/usr/bin/iperf3 -s"]),
    })


def _station(n: int, channel: int, tx: str, rx: str, rssi: int, mode: str) -> str:
    return f"{mac(n)} {n} {channel} {tx} {rx} {rssi} {rssi - 4} {rssi + 3} 0 0 0 IEEE80211_MODE_{mode} 18:42:07\nSNR : {rssi + 95}\n"


def _ap() -> str:
    return _sections({
        "META": "KERNEL=5.4.213\nUPTIME=950400.0 0\nLOADAVG=0.62 0.55 0.51 1/160 900\nCPUSTAT=slate\nGLVER=4.8.1\nMODE=ap\nBRLAN_IP=192.168.1.3/24\nBRIOT_IP=",
        "MEM": _meminfo(960000, 470000),
        "DF": "Filesystem Size Used Available Use% Mounted\n/dev/ubi0 380M 61M 319M 16% /overlay\ntmpfs 470M 12M 458M 3% /tmp",
        "THERM": "thermal_zone0|cpu|75000\nthermal_zone1|wifi-5g|71000\nthermal_zone2|wifi-2g|66000",
        "FAN": "0\n255\noption temperature '76'\noption warn_temperature '90'",
        "LCD": "6\n0",
        "ECM": "tcp 41 udp 28 other 0 total 69\necm qca_nss_ppe ath12k",
        "IW": "\n".join(f"Interface {i}\n addr {mac(n)}\n ssid {ssid}\n channel {ch} (5180 MHz), width: {w} MHz\n txpower {p} dBm" for i, n, ssid, ch, w, p in (("wlan12", 0x61, "Sunroom", 36, 160, 23), ("wlan02", 0x62, "Sunroom", 6, 20, 19), ("wlan06", 0x63, "Sunroom Things", 6, 20, 19))),
        "STA_5G": _station(0x12, 36, "2594M", "2161M", -48, "11BE_EHT160") + _station(0x30, 36, "1201M", "1080M", -57, "11AX_HE80"),
        "STA_IOT": "".join(_station(n, 6, "72M", "65M", rssi, "11NG_HT20") for n, rssi in ((0x21, -52), (0x22, -58), (0x23, -61), (0x25, -49), (0x26, -63), (0x51, -66))),
        "NETDEV": _netdev({"eth0": [402, 96], "wlan12": [88, 361], "wlan02": [1, 2], "wlan06": [2, 3], "br-lan": [90, 362], "br-iot": [2, 3]}),
        "SSH_UCI": "dropbear.main.PasswordAuth='off'\ndropbear.main.RootPasswordAuth='off'",
        "HOTPLUG": "1",
        "TS": _tailscale("ap", "100.64.0.3"),
        "LISTEN": _netstat([("tcp", "192.168.1.3", 22, "dropbear"), ("tcp", "192.168.1.3", 80, "nginx"), ("tcp", "192.168.1.3", 443, "nginx"), ("udp", "0.0.0.0", 41641, "tailscaled")]),
        "PS": _ps(["/usr/sbin/dropbear -F", "/usr/sbin/nginx", "/usr/sbin/hostapd", "/usr/sbin/tailscaled"]),
    })


def _kvm() -> Dict[str, Any]:
    listen = "\n".join(f'tcp LISTEN 0 128 0.0.0.0:{port} 0.0.0.0:* users:(("{proc}",pid=1,fd=3))' for port, proc in ((22, "sshd"), (80, "kvm"), (443, "kvm")))
    return {
        "hostname": "kvm", "kernel": "5.10.4", "uptime_s": 864000, "loadavg": [0.2, 0.18, 0.17], "soc_temp_c": 51.0, "mem_total_mb": 960.0, "mem_avail_mb": 610.0,
        "hdmi": {"width": 1920, "height": 1080, "fps": 60, "rx_status": "locked", "power": "on", "loopout_power": "on"}, "usb_ncm_enabled": False,
        "wifi": {"ssid": "Sunroom Backup", "freq_mhz": 5180, "signal_dbm": -54, "tx_bitrate": "286.7 MBit/s", "rx_bitrate": "258.0 MBit/s", "power_save": "off", "wlan_ip": "10.41.30.20"},
        "tailscale_ip": "100.64.0.4", "data_total_gb": 22.0, "data_free_gb": 15.4, "isos": [{"file": "/data/debian-13-netinst.iso", "name": "debian-13-netinst.iso", "size_mb": 783.0}, {"file": "/data/memtest86.iso", "name": "memtest86.iso", "size_mb": 32.0}],
        "iptables_input_policy": "DROP", "tls_not_after": t(24 * 80), "oob_reachability": {"hypervisor": True, "router": True}, "listeners_raw": listen, "services": ["nanokvm.service", "ssh.service", "tailscaled.service"],
    }


def _queries() -> List[Dict[str, Any]]:
    names = {v[0]: ip for ip, v in SITES.items() if v[0]}
    asked = [("192.168.1.10", "api.github.example"), ("192.168.1.30", "video.stream.example"), ("192.168.1.12", "sync.photos.example"), ("192.168.20.51", "k9f2x8q4m7p1v3z6.telemetry-kit.example"), ("192.168.1.10", "time.clock.example"), ("192.168.1.11", "docs.python.example"), ("192.168.1.30", "ads.tv-maker.example"), ("192.168.1.12", "tracker.shop.example"), ("192.168.1.11", "metrics.editor.example")]
    out = []
    for i in range(72):
        client, name = asked[(i * 5) % len(asked)]
        blocked = name.startswith(("ads.", "tracker.", "metrics."))
        ip = "0.0.0.0" if blocked else names.get(name, "203.0.113.80")
        out.append({"time": (NOW - timedelta(seconds=40 * i + 5)).strftime("%Y-%m-%dT%H:%M:%SZ"), "client": client, "question": {"name": name, "type": "A"}, "reason": "FilteredBlackList" if blocked else "NotFilteredNotFound", "status": "NOERROR", "elapsedMs": f"{0.2 if blocked else 4 + i % 9}", "upstream": "" if blocked else "https://dns.example/dns-query", "answer": [{"type": "A", "value": ip}]})
    return out


def _adguard(path: str) -> Any:
    hourly = [round(420 + 330 * math.sin((h - 4) / 24 * 2 * math.pi)) for h in range(24)]
    blocked = [round(v * (0.19 + (h % 5) / 100)) for h, v in enumerate(hourly)]
    lists = [("Main ad and tracker list", 148210), ("Phone and TV trackers", 39120), ("Known malware sites", 21480)]
    replies = {
        "status": {"version": "v0.107.71", "running": True, "protection_enabled": True},
        "stats": {"num_dns_queries": sum(hourly), "num_blocked_filtering": sum(blocked), "avg_processing_time": 0.0082, "dns_queries": hourly, "blocked_filtering": blocked, "top_queried_domains": [{"video.stream.example": 1810}, {"api.github.example": 1244}, {"sync.photos.example": 802}, {"docs.python.example": 391}], "top_blocked_domains": [{"ads.tv-maker.example": 1022}, {"tracker.shop.example": 611}, {"metrics.editor.example": 284}], "top_clients": [{"192.168.1.30": 3910}, {"192.168.1.10": 2480}, {"192.168.1.12": 1720}, {"192.168.1.11": 1310}, {"192.168.20.51": 240}]},
        "filtering/status": {"enabled": True, "interval": 24, "user_rules": ["||ads.tv-maker.example^", "@@||docs.python.example^"], "filters": [{"id": i, "url": f"https://lists.example/{i}.txt", "name": n, "enabled": True, "rules_count": c, "last_updated": t(-9)} for i, (n, c) in enumerate(lists, 1)]},
        "querylog": {"data": _queries()},
        "dns_info": {"upstream_dns": ["https://dns.example/dns-query"], "bootstrap_dns": ["192.0.2.53"], "upstream_mode": "parallel", "dnssec_enabled": True, "cache_size": 16 * 1024 * 1024, "cache_optimistic": True, "resolve_clients": True},
        "safebrowsing/status": {"enabled": True},
        "rewrite/list": [{"domain": "home.sunroom.example", "answer": "192.168.1.6"}],
        "blocked_services/get": {"ids": []},
    }
    return replies.get(path.split("?")[0].replace("/control/", ""), {})


def _smart_home(path: str) -> Any:
    """The three Home Assistant answers that the plugin reads."""
    if path == "/api/config":
        return {"version": "2026.12.2", "location_name": "Sunroom", "time_zone": "UTC"}
    states, _registry, history = _devices()
    return history if path.startswith("/api/history") else states


def _devices() -> Any:
    states: List[Dict[str, Any]] = []
    history: List[List[Dict[str, Any]]] = []
    devices, entities = [], []

    def add(device: str, eid: str, state: Any, category: Any = None, **attrs: Any) -> None:
        states.append({"entity_id": eid, "state": str(state), "last_changed": t(-3), "attributes": attrs})
        entities.append({"entity_id": eid, "device_id": device, "entity_category": category, "disabled_by": None, "platform": "esphome", "original_name": attrs.get("friendly_name", eid)})

    def device(did: str, name: str, area: str, model: str, n: int) -> None:
        devices.append({"id": did, "name": name, "area_id": area, "manufacturer": "Example Lighting", "model": model, "sw_version": "2026.11.1", "connections": [["mac", mac(n)]], "configuration_url": f"http://192.168.20.{n}"})

    lights = [("desk_lamp", "Desk lamp", "office", True, 140, 3200, 0x21, 21), ("shelf_light", "Shelf light", "office", True, 90, 2800, 0x22, 22), ("corner_light", "Corner light", "living", False, 0, 2700, 0x23, 23)]
    for slug, name, area, on, bright, kelvin, m, host in lights:
        did = f"dev-{slug}"
        device(did, name, area, "Colour bulb", m)
        devices[-1]["configuration_url"] = f"http://192.168.20.{host}"
        add(did, f"light.{slug}", "on" if on else "off", friendly_name=name, brightness=bright or None, color_temp_kelvin=kelvin, min_color_temp_kelvin=2700, max_color_temp_kelvin=6500, color_mode="color_temp", supported_color_modes=["color_temp", "rgb"])
        add(did, f"number.{slug}_default_fade", 400, "config", friendly_name=f"{name} default fade", min=0, max=5000, step=50, unit_of_measurement="ms")
        add(did, f"select.{slug}_power_on_state", "Restore", "config", friendly_name=f"{name} power on state", options=["Restore", "On", "Off"])
        add(did, f"sensor.{slug}_uptime", 412000, "diagnostic", friendly_name=f"{name} uptime", unit_of_measurement="s")
    states.append({"entity_id": "light.office", "state": "on", "last_changed": t(-3), "attributes": {"friendly_name": "Office lights", "entity_id": ["light.desk_lamp", "light.shelf_light"], "brightness": 115, "color_temp_kelvin": 3000}})
    plugs = [("desk_plug", "Desk plug", "office", True, 84.6, 1.31, 0x25, 25), ("heater_plug", "Heater plug", "living", True, 612.0, 3.84, 0x26, 26)]
    for slug, name, area, on, watts, kwh, m, host in plugs:
        did = f"dev-{slug}"
        device(did, name, area, "Smart plug", m)
        devices[-1]["configuration_url"] = f"http://192.168.20.{host}"
        add(did, f"switch.{slug}", "on" if on else "off", friendly_name=name, device_class="outlet")
        for suffix, value, unit in (("power", watts, "W"), ("current", round(watts / 119, 3), "A"), ("voltage", 119.4, "V"), ("total_daily_energy", kwh, "kWh")):
            add(did, f"sensor.{slug}_{suffix}", value, friendly_name=f"{name} {suffix.replace('_', ' ')}", unit_of_measurement=unit)
        add(did, f"number.{slug}_blue_led_brightness", 75, "config", friendly_name=f"{name} blue LED brightness", min=0, max=100, step=1)
        add(did, f"select.{slug}_blue_led_config", "Power Status", "config", friendly_name=f"{name} blue LED", options=["Power Status", "No Automation"])
        add(did, f"select.{slug}_boot_state", "Restore", "config", friendly_name=f"{name} boot state", options=["Restore", "On", "Off"])
        add(did, f"sensor.{slug}_uptime", 398000, "diagnostic", friendly_name=f"{name} uptime", unit_of_measurement="s")
        start = datetime.now(timezone.utc) - timedelta(hours=24)
        shape = [(1 + 0.35 * math.sin(h / 3)) if slug == "desk_plug" else (1.0 if h % 6 < 2 else 0.02) for h in range(49)]
        history.append([{"entity_id": f"sensor.{slug}_power", "state": str(round(watts * s, 1)), "last_changed": (start + timedelta(minutes=30 * h)).isoformat()} for h, s in enumerate(shape)])
    areas = [{"area_id": "office", "name": "Office"}, {"area_id": "living", "name": "Living room"}]
    return states, {"ws_ok": True, "devices": devices, "entities": entities, "areas": areas}, history


WAN_PROBE = """===SEC:WAN_ADDR===
eth0 UP 203.0.113.80/24
===SEC:WAN_LINK===
2: eth0: <UP> mtu 1500 qdisc cake state UP
    RX:  bytes packets errors dropped
    871880000000 612000000 0 0
    TX:  bytes packets errors dropped
    176090000000 188000000 0 0
===SEC:WAN_ROUTE===
default via 203.0.113.1 dev eth0
===SEC:WAN_PING===
2 packets transmitted, 2 packets received, 0% packet loss
round-trip min/avg/max = 8.1/8.6/9.1 ms
"""


def _unifi(path: str) -> Any:
    nets = [{"_id": "net-main", "name": "Main", "purpose": "corporate", "attr_hidden_id": "LAN"}, {"_id": "net-things", "name": "Things", "purpose": "corporate", "vlan_enabled": True, "vlan": 20}, {"_id": "net-wan", "name": "Internet", "purpose": "vlan-only", "vlan_enabled": True, "vlan": 10}]
    if path.endswith("networkconf"):
        return 200, {"data": nets}
    if path.endswith("setting"):
        return 200, {"data": [{"key": "mgmt", "auto_upgrade": True, "x_ssh_enabled": False}]}
    ports = []
    for i, (name, net, speed, rx, tx) in enumerate((("Modem", "net-wan", 2500, 812, 164), ("Server", "net-main", 2500, 402, 1188), (MAC, "net-main", 2500, 96, 310), (WIN, "net-main", 2500, 74, 288), ("Spare", "net-main", 0, 0, 0)), 1):
        ports.append({"port_idx": i, "name": name, "enable": True, "up": speed > 0, "speed": speed, "full_duplex": speed > 0, "media": "2P5GE", "is_uplink": i == 2, "forward": "all" if i == 2 else "native", "native_networkconf_id": net, "tagged_vlan_mgmt": "auto" if i == 2 else "block_all", "stp_state": "forwarding" if speed else "disabled", "rx_bytes": rx * GB, "tx_bytes": tx * GB, "rx_bytes-r": rx * 4200, "tx_bytes-r": tx * 4200, "rx_packets": rx * 800000, "tx_packets": tx * 800000})
    return 200, {"data": [{"_id": "switch-demo", "type": "usw", "name": "Desk switch", "model": "USW-Flex-2.5G-5", "mac": mac(0x40), "ip": "192.168.1.40", "version": "2.1.8", "state": 1, "adopted": True, "uptime": 1814400, "port_table": ports}]}


def _mesh_reply(meta: Any, _token: str, _method: str, path: str, *_a: Any, **_k: Any) -> Dict[str, Any]:
    on_mac = meta["ssh"] == MAC

    def job(n: int, hours: float, src: str, dst: str, kind: str, summary: str, ms: int, status: str = "ok", out: str = "", err: str = "") -> Dict[str, Any]:
        return {"id": f"job-demo-{n}", "started_at": t(-hours), "duration_ms": ms, "source_peer": src, "source_ip": "192.168.1.10" if src == MAC else "192.168.1.11", "target_peer": dst, "client": "agent", "kind": kind, "category": "agent_exec" if kind == "peer_exec" else "agent_file", "summary": summary, "detail": {"cwd": "~/projects/sunroom"}, "status": status, "returncode": 0 if status == "ok" else 1, "stdout_preview": out, "stderr_preview": err}

    if path.startswith("/v1/inbox"):
        note = {"id": "note-demo-1", "from": WIN, "project": "sunroom", "title": "Photo export is ready", "body": "The 1,840 leaf photos are in ~/projects/greenhouse/export.\nThe label check still needs a person.", "timestamp": t(-5)}
        return {"messages": [note] if on_mac else []}
    recent = [job(4, 1.2, WIN, MAC, "peer_read_file", "Read README.md", 38, out="# Sunroom"), job(3, 6, WIN, MAC, "peer_exec", "git status --short", 210, out=" M src/replay.ts")] if on_mac else [job(2, 0.7, MAC, WIN, "peer_exec", "npm run lint", 8400, out="0 problems"), job(1, 20, MAC, WIN, "peer_exec", "python label_check.py", 3100, "error", err="ValueError: 14 photos have no label")]
    active = [] if on_mac else [{"id": "job-demo-5", "started_at": t(-0.004), "elapsed_ms": 14400, "source_peer": MAC, "target_peer": WIN, "client": "agent", "kind": "peer_exec", "category": "agent_exec", "summary": "npm test", "detail": {"cwd": "~/projects/sunroom"}, "status": "running", "pid": 5120, "live_stdout": "42 of 214 tests passed\n43 of 214 tests passed", "live_stderr": ""}]
    ssh = {"active_sessions": [] if on_mac else [{"session_pid": 4110, "started": t(-0.5), "children": [{"pid": 4122, "name": "bash", "cmdline": "tail -f logs/server.log"}]}], "connections": [] if on_mac else [{"peer": MAC, "remote_ip": "192.168.1.10", "remote_port": 52210}], "recent_logins": [{"event": "accepted", "peer": MAC, "remote_ip": "192.168.1.10", "port": 52210, "user": "demo", "auth": "publickey", "time": t(-0.5)}]}
    return {"os": "darwin" if on_mac else "windows", "daemon_version": "2.4.0", "pid": 900, "uptime_seconds": 412000 if on_mac else 180000, "settings": {"notify_mode": "off"}, "active": active, "recent": recent, "stats": {"last_hour": 0 if on_mac else 1, "last_24h": 9, "errors_24h": 0 if on_mac else 1}, "ssh": ssh, "mobile_links": {PHONE: {"usb_attached": True}} if on_mac else {}}


def _packets() -> List[Dict[str, Any]]:
    names = {"192.168.1.10": MAC, "192.168.1.11": WIN, "192.168.1.12": PHONE, "192.168.1.30": "living-room-tv", "192.168.20.51": "air-sensor", "192.168.1.1": "router"}
    talk = [("192.168.1.10", 51844, "203.0.113.10", 443, "TCP", "PA", "TLS SNI: api.github.example"), ("192.168.1.30", 50210, "203.0.113.22", 443, "TCP", "A", "TCP [A] len=0"), ("192.168.20.51", 49320, "203.0.113.77", 443, "TCP", "PA", f"TLS SNI: {SITES['203.0.113.77'][0]}"), ("192.168.1.12", 40122, "192.168.1.1", 53, "UDP", "", "DNS Query: sync.photos.example"), ("192.168.1.11", 51820, "198.51.100.42", 51820, "UDP", "", "UDP len=148"), ("192.168.20.51", 49388, "198.51.100.90", 8883, "TCP", "PA", "TCP [PA] len=96")]
    out = []
    for i in range(48):
        src, sport, dst, dport, proto, flags, info = talk[(i * 7) % len(talk)]
        stamp = (NOW + timedelta(milliseconds=83 * i)).strftime("%H:%M:%S.%f")[:-3]
        out.append({"idx": i + 1, "time": stamp, "src_ip": src, "src_label": names[src], "sport": sport, "dst_ip": dst, "dst_label": names.get(dst) or SITES[dst][0] or dst, "dport": dport, "proto": proto, "flags": flags, "length": 66 + (i * 97) % 1300, "info": info})
    return out


def _child() -> None:
    """Runs inside the temporary HOME, where every network call is replaced."""
    sys.path.insert(0, str(REPO / "plugins/homelab/scripts"))
    import homelab_hub_mcp as hub
    import netops_inspect as inspect
    import peer_mesh_core as mesh
    import smart_home_core as home
    import unifi_switch_core as switch

    core = hub.core
    probes = {"pve": json.dumps(_pve()), "router": _router(), "ap": _ap(), "kvm": json.dumps(_kvm())}
    delay = {"pve": 0.9, "router": 0.6, "ap": 1.8, "kvm": 4.2}
    core.ssh_exec = lambda host, *_a, **_k: {"ok": True, "stdout": probes[host], "stderr": "", "rtt_ms": delay[host], "host": host}
    core.ADGUARD.request = lambda _method, path, *_a, **_k: _adguard(path)
    core.NANO.rest = lambda _method, path, *_a, **_k: {"data": {"application": "1.3.9", "image": "v1.2.0"} if path.endswith("info") else ({"edid": "1080p60"} if path.endswith("edid") else {})}
    cpu = {"pve": 7.4, "zima": 3.1, "slate": 11.8}
    core._calc_cpu_pct = lambda node, _line: cpu.get(node)
    rates = {"nic0": (184.2, 9.6), "nic1": (21.4, 212.8), "vmbr0": (184.0, 9.5), "vmbr1": (21.0, 212.0), "eth0": (184.1, 9.4), "eth1": (20.8, 191.0), "eth1.20": (0.1, 0.2), "tailscale0": (1.4, 2.2), "wlan12": (12.6, 96.4)}
    core._calc_net_rates = lambda _node, iface, *_a: (lambda r: (r[0], r[1], round(r[0] * 110), round(r[1] * 110)))(rates.get(iface, (0.3, 0.3)))
    for i in range(40):
        when = NOW - timedelta(seconds=10 * (40 - i))
        down = round(120 + 70 * math.sin(i / 4) + 22 * math.sin(i * 1.7), 2)
        core._THROUGHPUT_HISTORY.append({"ts": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "t": when.strftime("%H:%M:%S"), "wan_rx": down, "wan_tx": round(down / 16, 2), "lan_rx": round(down / 8, 2), "lan_tx": round(down * 1.1, 2), "flows": 250 + i % 20, "nics": {"nic0": [down, round(down / 16, 2)], "nic1": [round(down / 8, 2), round(down * 1.1, 2)]}})
    stamp = lambda: t(0)  # noqa: E731
    core.utc_now_iso = stamp
    switch._now_iso = stamp

    real_scope = inspect.classify_ip_scope
    inspect.classify_ip_scope = lambda ip: "public" if ip in SITES or ip == "203.0.113.80" else real_scope(ip)
    inspect.enrich_public_ips = lambda ips, **_k: {ip: {"scope": "public", "org": SITES[ip][1], "country": SITES[ip][2], "asn": "AS64500 " + SITES[ip][1], "ptr": ""} for ip in ips if ip in SITES}
    home._ha_rest = lambda _method, path, *_a, **_k: _smart_home(path)
    home._fetch_registries = lambda **_k: _devices()[1]
    switch._unifi_request = lambda path, *_a, **_k: _unifi(path)
    switch._fetch_router_edge_telemetry = lambda *_a: switch._parse_router_edge_telemetry(WAN_PROBE, wan_if="eth0", dr_if="", dr_ip="")
    mesh._http_call = _mesh_reply
    mesh._get_tailscale_by_ip = lambda *_a: {"100.64.0.12": {"online": True, "direct": True, "dns_name": f"{PHONE}.example.com"}}
    mesh._probe_mobile_endpoints = lambda *_a, **_k: {"ssh_ok": True, "ssh_rtt_ms": 9, "status_http_ok": True, "status_rtt_ms": 12, "status_service": "phone-bridge", "portal_ok": False}
    mesh._MOBILE_TEL_CACHE[PHONE] = {"ts": time.time(), "data": {"model": "Example Phone 11", "android_version": "Android 17", "battery_level": 83, "charging": True, "plugged": "USB", "temp_c": 31.4, "wifi_ssid": "Sunroom", "wifi_rssi": -48, "wakefulness": "Awake", "probed_at": t(-0.01), "source": "phone-bridge", "uptime_seconds": 302000}}

    core.build_full_snapshot(force=True)
    snapshot = hub._collect_unified_snapshot(force=True)
    snapshot["self_host"] = MAC
    snapshot["mesh"]["fetched_at"] = t(0)
    node = {"ok": True, "authenticated": True, "account": "primary@example.com", "slot": "primary", "badge": "U1", "weekly_left_pct": 58.0, "five_h_left_pct": 74.0, "use_ai_credits": False}
    fleet = {"ok": True, "self": MAC, "fleet_aligned": True, "active_slots": ["primary"], "nodes": {MAC: dict(node), WIN: dict(node)}}
    json.dump({"snapshot": snapshot, "fleet": fleet, "packets": _packets()}, sys.stdout)


def build(home: Path) -> Dict[str, Any]:
    conf = home / ".config/homelab"
    keys = home / ".config/antigravity-mesh"
    conf.mkdir(parents=True)
    keys.mkdir(parents=True)
    (conf / "config.json").write_text(json.dumps(_config()), encoding="utf-8")
    peers = {name: {"os": os_, "url": f"https://{name}.example.com:8443", "ssh": name, "lan_ip": ip} for name, os_, ip in ((MAC, "darwin", "192.168.1.10"), (WIN, "windows", "192.168.1.11"))}
    peers[PHONE] = {"os": "android", "kind": "mobile", "tailscale_ip": "100.64.0.12", "lan_ip": "192.168.1.12", "http_port": 1822, "ssh_port": 8022}
    (keys / "peers.json").write_text(json.dumps({"self": MAC, "port": 18789, "peers": peers}), encoding="utf-8")
    (keys / "token").write_text("demo", encoding="utf-8")
    env = {"HOME": str(home), "USERPROFILE": str(home), "PATH": os.defpath, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", "HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}
    out = subprocess.run([sys.executable, __file__], env=env, cwd=home, capture_output=True, text=True, timeout=120)
    if out.returncode:
        raise RuntimeError(out.stderr[-2000:])
    return json.loads(out.stdout)


if __name__ == "__main__":
    _child()
