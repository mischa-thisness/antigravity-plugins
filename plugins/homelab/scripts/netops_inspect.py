#!/usr/bin/env python3
"""
Homelab Deep Packet & Flow Examination + Threat Intelligence Engine (`netops_inspect.py`).

Pure Python 3.10+ stdlib:
  - Conntrack flow parser + AdGuard Home DNS answer correlation + cached ASN/Org/Country enrichment
  - Bounded RAM-only binary PCAP streamer (`tcpdump -w -` over SSH stdout -> 0 bytes written to router flash!)
  - Native binary dissector: PCAP + Ethernet/Linux-SLL/SLL2 + IPv4/IPv6 + TCP/UDP/ICMP/ARP +
    TLS ClientHello SNI & Version + DNS Query/Response QNAME/QTYPE/RCODE + HTTP Method/Host/Path
  - 8 Deterministic DFIR Threat Detectors (Unexpected Listeners, Direct-IP without DNS,
    Asymmetric Exfil Upload, Risky/Cleartext Ports, High-Entropy DGA/Tunnel DNS,
    Port Scan / Lateral Probing, Periodic Beaconing, IoT VLAN & Unknown Device Drift)
  - Structured Forensic Bundle generator for Antigravity AI deep reasoning.
"""
from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import math
import os
import re
import shlex
import socket
import struct
import subprocess
import threading
import time
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import homelab_config as hcfg
import netops_core as core

IP_CACHE_PATH = core.CACHE_DIR / "ip_intel_cache.json"
CAPTURES_DIR = core.CACHE_DIR / "captures"
IP_CACHE_TTL = 86400.0  # 24h

_INTEL_LOCK = threading.RLock()
_IP_CACHE: Dict[str, Dict[str, Any]] = {}
_IP_CACHE_LOADED = False

_BEACON_LOCK = threading.RLock()
# Maps (src_ip, dst_ip, dport) -> {"sports": [(ts, sport), ...], "last_sport": int}
_BEACON_HISTORY: Dict[Tuple[str, str, int], List[Tuple[float, int]]] = defaultdict(list)
_BEACON_LAST_ACTIVE: Dict[Tuple[str, str, int], set] = {}

WELL_KNOWN_PORTS: Dict[int, str] = {
    20: "FTP-Data", 21: "FTP", 22: "SSH", 23: "TELNET", 25: "SMTP", 53: "DNS",
    67: "DHCP", 68: "DHCP", 80: "HTTP", 110: "POP3", 123: "NTP", 137: "NetBIOS",
    139: "SMB", 143: "IMAP", 161: "SNMP", 443: "HTTPS/QUIC", 445: "SMB",
    465: "SMTPS", 500: "IKE/IPsec", 587: "SMTP-Sub", 853: "DoT", 993: "IMAPS",
    1080: "SOCKS", 1400: "Sonos-UPnP", 1883: "MQTT", 3000: "AdGuard-UI",
    3389: "RDP", 3478: "STUN/DERP", 4500: "IPsec-NAT", 5060: "SIP",
    5222: "XMPP", 5223: "Apple-Push", 5228: "Google-Push", 5353: "mDNS",
    5900: "VNC", 6667: "IRC", 6697: "IRC-TLS", 8006: "Proxmox-UI",
    8022: "Termux-SSH", 8080: "HTTP-Alt", 8443: "Peer-Mesh/HTTPS",
    9050: "Tor-SOCKS", 9150: "Tor-Browser", 18420: "Beam-API",
    18422: "BeamLink-PCM", 18423: "BeamLink-Ctrl", 18433: "WarpKM",
    18434: "Pixel-App", 18791: "Antigravity-MCP", 19302: "WebRTC-STUN",
    41641: "Tailscale-WG", 51820: "WireGuard/Mullvad", 51821: "WireGuard",
}

# Fast local CIDR fallback for major cloud/CDN orgs so findings never show "(unknown org)" when rate-limited
_MAJOR_CIDR_HINTS: List[Tuple[ipaddress.IPv4Network, str, str]] = [
    (ipaddress.IPv4Network("74.125.0.0/16"), "Google LLC", "US"),
    (ipaddress.IPv4Network("142.250.0.0/15"), "Google LLC", "US"),
    (ipaddress.IPv4Network("172.217.0.0/16"), "Google LLC", "US"),
    (ipaddress.IPv4Network("172.253.0.0/16"), "Google LLC", "US"),
    (ipaddress.IPv4Network("216.58.192.0/19"), "Google LLC", "US"),
    (ipaddress.IPv4Network("34.0.0.0/9"), "Google Cloud", "US"),
    (ipaddress.IPv4Network("35.184.0.0/13"), "Google Cloud", "US"),
    (ipaddress.IPv4Network("104.19.0.0/16"), "Cloudflare / Fastly CDN", "US"),
    (ipaddress.IPv4Network("104.16.0.0/13"), "Cloudflare, Inc.", "US"),
    (ipaddress.IPv4Network("172.64.0.0/13"), "Cloudflare, Inc.", "US"),
    (ipaddress.IPv4Network("20.0.0.0/8"), "Microsoft Corporation", "US"),
    (ipaddress.IPv4Network("13.64.0.0/11"), "Microsoft Corporation", "US"),
    (ipaddress.IPv4Network("40.64.0.0/10"), "Microsoft Corporation", "US"),
    (ipaddress.IPv4Network("52.96.0.0/12"), "Microsoft Corporation", "US"),
    (ipaddress.IPv4Network("17.0.0.0/8"), "Apple Inc.", "US"),
    (ipaddress.IPv4Network("151.101.0.0/16"), "Fastly, Inc.", "US"),
    (ipaddress.IPv4Network("199.232.0.0/16"), "Fastly, Inc.", "US"),
    (ipaddress.IPv4Network("192.73.240.0/20"), "NetActuate, Inc", "US"),
    (ipaddress.IPv4Network("98.80.0.0/12"), "Amazon AWS", "US"),
    (ipaddress.IPv4Network("52.0.0.0/11"), "Amazon AWS", "US"),
    (ipaddress.IPv4Network("54.64.0.0/11"), "Amazon AWS", "US"),
]

DETECTOR_META: Dict[str, Dict[str, str]] = {
    "direct_ip": {
        "label": "Direct IP (No DNS)",
        "what": "Device connected directly to a public IP without a recent AdGuard DNS lookup — normal for WireGuard/Mullvad VPNs, P2P/Tailscale peers, or cached IPs; watch if unknown org or non-standard port.",
    },
    "beaconing": {
        "label": "Periodic Beaconing",
        "what": "Device opened repeated new connections to the same external IP:port on a remarkably regular timer (low jitter) — could be app polling/sync or command-and-control check-ins.",
    },
    "dns_entropy": {
        "label": "High-Entropy DNS",
        "what": "Domain name contains a long random-looking subdomain (high Shannon entropy) — common in telemetry/CDN tokens, but also used by DGA malware or DNS tunneling.",
    },
    "dns_nxdomain_burst": {
        "label": "NXDOMAIN Burst",
        "what": "High count of failed ('not found') DNS lookups from one client — often stale app endpoints or aggressive ad/tracker retries, or a DGA scan.",
    },
    "dns_txt_burst": {
        "label": "DNS TXT Burst",
        "what": "Unusually high volume of DNS TXT/NULL queries — used legitimately by email/service verification, or abused for covert DNS data tunneling.",
    },
    "unexpected_listener": {
        "label": "Unexpected Open Port",
        "what": "A homelab node is listening on a TCP/UDP port outside the hardened baseline (for example, a stray benchmark server or unapproved daemon).",
    },
    "suspicious_port": {
        "label": "High-Risk Port",
        "what": "Traffic observed on a port commonly associated with unencrypted admin protocols, SMB/RDP exposure, proxies/Tor, or reverse shells.",
    },
    "cleartext_http": {
        "label": "Cleartext HTTP Upload",
        "what": "Substantial outbound data sent unencrypted over TCP port 80 (visible on the wire without TLS).",
    },
    "upload_asymmetry": {
        "label": "Heavy Upload Ratio",
        "what": "Outbound traffic greatly exceeds inbound download (>20 MB and >=3x ratio) — normal for cloud backups/video calls, but worth verifying to rule out exfiltration.",
    },
    "iot_boundary": {
        "label": "IoT VLAN Crossing",
        "what": "A device on your isolated IoT VLAN attempted to initiate traffic toward your trusted LAN or upstream network.",
    },
    "port_scan": {
        "label": "Multi-Port Sweep",
        "what": "One host holds concurrent flows to 8+ distinct ports on a single target (classic port scanning fingerprint).",
    },
    "lateral_scan": {
        "label": "LAN Host Sweep",
        "what": "A non-admin host probed 6+ distinct internal LAN devices simultaneously.",
    },
    "unknown_device": {
        "label": "Unrecognized Device",
        "what": "An unknown MAC address pulled a LAN DHCP lease outside your configured device inventory.",
    },
}


def _cidr_org_hint(ip_str: str) -> Tuple[str, str]:
    try:
        ip = ipaddress.IPv4Address(ip_str)
    except ValueError:
        return "", ""
    for net, org, cc in _MAJOR_CIDR_HINTS:
        if ip in net:
            return org, cc
    return "", ""


def classify_destination(
    domain: str = "",
    org: str = "",
    ptr: str = "",
    dport: int = 0,
    proto: str = "",
    src_name: str = "",
) -> Dict[str, str]:
    """Return human-friendly service label, category, and plain-English explanation for a destination."""
    dom = (domain or "").lower()
    org_l = (org or "").lower()
    ptr_l = (ptr or "").lower()
    hay = f"{dom} {org_l} {ptr_l}"

    if dport in (51820, 51821) or "mullvad" in hay or ("datacamp" in org_l and dport in (51820, 51821, 0)):
        return {"service_label": "WireGuard / Mullvad VPN", "category": "VPN", "explanation": "Encrypted WireGuard VPN tunnel (Mullvad frequently hosts exit nodes on Datacamp Limited)."}
    if "tailscale" in hay or dport in (41641, 3478):
        return {"service_label": "Tailscale Mesh / DERP", "category": "VPN", "explanation": "Encrypted Tailscale peer-to-peer WireGuard or DERP relay traffic."}
    if "twimg.com" in dom or "x.com" in dom or "twitter.com" in dom:
        kind = "Video CDN" if "video." in dom else ("Images / Media CDN" if "pbs." in dom else "Platform API")
        return {"service_label": f"X / Twitter ({kind})", "category": "Social", "explanation": f"Media and content delivery served by X (formerly Twitter) — {dom}."}
    if "gvt1.com" in dom or "googlevideo.com" in dom or "ggpht.com" in dom or "ytimg.com" in dom:
        return {"service_label": "Google / YouTube CDN", "category": "Media", "explanation": "Google edge media cache (YouTube streams, Play updates, or app assets)."}
    if "colab.dev" in dom or "colab.research.google.com" in dom:
        return {"service_label": "Google Colab Runtime", "category": "AI/Compute", "explanation": "Google Colab cloud GPU/CPU runtime session endpoint."}
    if "cloudcode-pa.googleapis.com" in dom or "generativelanguage.googleapis.com" in dom:
        return {"service_label": "Antigravity / Gemini AI API", "category": "AI", "explanation": "Google Cloud Code / Gemini API backend powering Antigravity."}
    if "googleapis.com" in dom or "google.com" in dom or "google" in org_l:
        return {"service_label": "Google Cloud & Services", "category": "Cloud", "explanation": "Google APIs, Android/Chrome services, or Google Cloud infrastructure."}
    if "robinhood.com" in dom:
        return {"service_label": "Robinhood App / API", "category": "Finance", "explanation": "Robinhood brokerage app API, market quotes, and CDN."}
    if "beeper" in hay:
        return {"service_label": "Beeper Messaging", "category": "Messaging", "explanation": "Beeper Matrix/SMS/RCS unified messaging bridge."}
    if "datadoghq.com" in dom or "sentry.io" in dom or "braze.com" in dom or "bitdrift.io" in dom:
        return {"service_label": "App Telemetry / Crash Logs", "category": "Telemetry", "explanation": "Third-party SDK telemetry or error reporting (often blocked by AdGuard)."}
    if "sonos" in hay:
        return {"service_label": "Sonos Cloud Control", "category": "Audio/IoT", "explanation": "Sonos encrypted HTTPS/QUIC control, firmware, or streaming service."}
    if "netactuate" in org_l:
        return {"service_label": "NetActuate Anycast Edge", "category": "CDN/Infra", "explanation": "Anycast edge transit used by DNS, VPN control planes, and mobile push/API services."}
    if "github" in hay:
        return {"service_label": "GitHub", "category": "Dev", "explanation": "GitHub code hosting, Actions, or releases."}
    if "apple" in hay or "icloud" in hay:
        return {"service_label": "Apple / iCloud", "category": "Cloud", "explanation": "macOS/iCloud sync, push notifications, or Apple CDN."}
    if "microsoft" in hay or "azure" in hay or "msedge" in hay:
        return {"service_label": "Microsoft / Windows", "category": "Cloud", "explanation": "Windows 11 services, Azure endpoints, or Microsoft CDN."}
    if "cloudflare" in hay:
        return {"service_label": "Cloudflare Edge / CDN", "category": "CDN/Infra", "explanation": "Cloudflare CDN, DoH, or proxied web application."}
    if "fastly" in hay or "akamai" in hay:
        return {"service_label": "Edge CDN (Fastly/Akamai)", "category": "CDN/Infra", "explanation": "Global web/media content delivery network."}
    if "amazon" in org_l or "aws" in org_l or "cloudfront" in dom:
        return {"service_label": "Amazon AWS / CloudFront", "category": "Cloud", "explanation": "AWS cloud-hosted application backend or CloudFront CDN."}
    if any(isp in org_l for isp in ("wave broadband", "astound", "comcast", "xfinity", "verizon", "t-mobile", "at&t", "charter", "spectrum", "cox")) and proto == "udp":
        return {"service_label": "Direct P2P / Tailscale / WebRTC Peer", "category": "P2P", "explanation": "Direct UDP session to a residential/mobile ISP IP — typical for Tailscale NAT traversal, WebRTC calls, or P2P sync."}
    if dport == 443:
        return {"service_label": f"{org or 'External'} HTTPS/QUIC", "category": "Web", "explanation": "Encrypted HTTPS or HTTP/3 QUIC connection."}
    return {"service_label": org or (f"{proto.upper()}/{dport}" if dport else "External Host"), "category": "External", "explanation": "Direct outbound network connection."}

SUSPICIOUS_PORTS = {23, 445, 1080, 1433, 3389, 4444, 5900, 6667, 6697, 9001, 9050, 9150, 31337}

BENIGN_DNS_PATTERNS = (
    ".in-addr.arpa", ".ip6.arpa", ".home.arpa", ".ts.net",
    ".local", "googleapis.com", "googleusercontent.com", "gstatic.com",
    "google.com", "gvt1.com", "gvt2.com", "run.app", "usercontent.goog",
    "icloud.com", "apple.com", "icloud-content.com", "akadns.net", "akamai.net",
    "cloudfront.net", "amazonaws.com", "cloudflare.com", "cloudflare-dns.com",
    "github.com", "githubusercontent.com", "tailscale.com", "microsoft.com",
    "windowsupdate.com", "msedge.net", "fastly.net", "1password.com",
    ".colab.dev", ".research.google.com", ".googlezip.net", ".twimg.com",
    ".ves.io", ".edgekey.net", ".edgesuite.net", ".trafficmanager.net",
)

UUID_LABEL_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)

SAFE_BPF_RE = re.compile(r"^[A-Za-z0-9 .:/_()!=<>&|\[\]-]{1,180}$")

BPF_PRESETS: Dict[str, str] = {
    "all": "",
    "suspicious": "not port 443 and not port 53 and not port 41641 and not port 3478 and not port 22",
    "dns": "port 53 or port 853",
    "tls_sni": "tcp[((tcp[12:1] & 0xf0) >> 2):1] = 0x16",
    "http": "tcp port 80 or tcp port 8080",
    "iot": "",  # resolved dynamically from config stack.iot_cidr
    "syn_scans": "tcp[tcpflags] & (tcp-syn|tcp-ack) == tcp-syn",
    "tailscale": "udp port 41641 or udp port 3478",
}


def _allowed_interfaces() -> Dict[str, set]:
    rt = hcfg.get_node_cfg("router")
    ap = hcfg.get_node_cfg("ap")
    rt_set = set(rt.get("capture_interfaces") or []) | {x for x in (rt.get("wan_if"), rt.get("lan_if"), rt.get("iot_if"), rt.get("tailscale_if"), "any") if x}
    ap_set = set(ap.get("capture_interfaces") or ["br-lan", "br-iot", "mld0", "eth0", "eth0.20", "wlan12", "wlan02", "wlan06", "any"])
    return {"zima": rt_set, "router": rt_set, "slate": ap_set, "ap": ap_set}


# ---------------------------------------------------------------------------
# Cached IP -> ASN / Org / Country / PTR Intelligence (Non-Blocking & Local-First)
# ---------------------------------------------------------------------------
def _load_ip_cache() -> None:
    global _IP_CACHE_LOADED
    with _INTEL_LOCK:
        if _IP_CACHE_LOADED:
            return
        _IP_CACHE_LOADED = True
        try:
            if IP_CACHE_PATH.exists():
                raw = json.loads(IP_CACHE_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    _IP_CACHE.update(raw)
        except Exception:
            pass


def _save_ip_cache() -> None:
    with _INTEL_LOCK:
        try:
            IP_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            # Keep cache bounded at 1500 entries
            if len(_IP_CACHE) > 1500:
                items = sorted(_IP_CACHE.items(), key=lambda kv: kv[1].get("ts", 0), reverse=True)[:1200]
                _IP_CACHE.clear()
                _IP_CACHE.update(items)
            core._write_owner_only(IP_CACHE_PATH, json.dumps(_IP_CACHE, separators=(",", ":")))
        except Exception:
            pass


def classify_ip_scope(ip_str: str) -> str:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return "unknown"
    if ip.is_loopback:
        return "loopback"
    if ip.is_multicast:
        return "multicast"
    if ip.is_link_local:
        return "link-local"
    if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"):
        return "tailscale"
    nets = hcfg.get_network_cidrs()
    if ip.version == 4 and nets["lan_net"] is not None and ip in nets["lan_net"]:
        return "homelab-lan"
    if ip.version == 4 and nets["iot_net"] is not None and ip in nets["iot_net"]:
        return "iot-vlan"
    if ip.version == 4 and nets["upstream_net"] is not None and ip in nets["upstream_net"]:
        return "upstream-lan"
    if ip.is_private:
        return "private"
    return "public"


_LOOKUPS_PAUSED_UNTIL = 0.0  # time.monotonic(); set when ipwho.is answers nothing, so each refresh does not wait for it


def enrich_public_ips(ips: List[str], max_lookup: int = 24) -> Dict[str, Dict[str, Any]]:
    global _LOOKUPS_PAUSED_UNTIL
    _load_ip_cache()
    now = time.time()
    result: Dict[str, Dict[str, Any]] = {}
    to_query: List[str] = []

    with _INTEL_LOCK:
        for ip in ips:
            scope = classify_ip_scope(ip)
            if scope != "public":
                result[ip] = {"scope": scope, "org": scope, "country": "LOCAL", "asn": ""}
                continue
            hit = _IP_CACHE.get(ip)
            if hit and (now - float(hit.get("ts", 0))) < IP_CACHE_TTL:
                result[ip] = hit
            elif ip not in to_query and len(to_query) < max_lookup:
                to_query.append(ip)

    if to_query and time.monotonic() >= _LOOKUPS_PAUSED_UNTIL:
        # Query HTTPS-only ipwho.is concurrently (zero cleartext HTTP over WAN, capped at 10 uncached IPs/call, 24h local cache)
        def _lookup_one(qip: str) -> Tuple[str, Optional[Dict[str, Any]]]:
            try:
                req = urllib.request.Request(
                    f"https://ipwho.is/{qip}",
                    headers={"User-Agent": "homelab/1.0", "Accept": "application/json"},
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=2.5) as resp:
                    r = json.loads(resp.read().decode("utf-8", errors="replace"))
                if isinstance(r, dict) and r.get("success"):
                    conn = r.get("connection") or {}
                    asn_num = conn.get("asn")
                    org = conn.get("org") or conn.get("isp") or ""
                    return qip, {
                        "scope": "public",
                        "country": r.get("country_code") or "",
                        "city": r.get("city") or "",
                        "org": org,
                        "isp": conn.get("isp") or "",
                        "asn": f"AS{asn_num} {org}".strip() if asn_num else "",
                        "ptr": conn.get("domain") or "",
                        "ts": now,
                    }
            except Exception:
                pass
            return qip, None

        batch = to_query[:10]
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(batch))) as ex:
            fetched = list(ex.map(_lookup_one, batch))
        changed = False
        with _INTEL_LOCK:
            for qip, entry in fetched:
                if entry:
                    _IP_CACHE[qip] = entry
                    result[qip] = entry
                    changed = True
        if changed:
            _save_ip_cache()
        else:
            _LOOKUPS_PAUSED_UNTIL = time.monotonic() + 60.0

    for ip in ips:
        if ip not in result:
            scope = classify_ip_scope(ip)
            hint_org, hint_cc = _cidr_org_hint(ip) if scope == "public" else ("", "")
            result[ip] = {"scope": scope, "org": hint_org, "country": hint_cc, "asn": "", "ptr": ""}
    return result


# ---------------------------------------------------------------------------
# Conntrack Flow Parser & Correlator
# ---------------------------------------------------------------------------
def parse_conntrack_lines(
    raw_lines: List[str],
    dhcp_leases: List[Dict[str, Any]],
    ip_to_domain: Dict[str, str],
    enrich_asn: bool = True,
) -> List[Dict[str, Any]]:
    lease_map = {l["ip"]: l.get("hostname") or l["ip"] for l in (dhcp_leases or []) if l.get("ip")}

    known_devices = hcfg.get_known_devices()

    def _friendly(ip: str) -> str:
        if ip in known_devices:
            return known_devices[ip]["name"]
        if ip in lease_map and lease_map[ip] != "*":
            return lease_map[ip]
        return ip

    parsed: List[Dict[str, Any]] = []
    public_dsts: List[str] = []

    for line in raw_lines:
        parts = line.split()
        if len(parts) < 8:
            continue
        proto = parts[2].lower()
        ttl = int(parts[4]) if parts[4].isdigit() else 0
        state = ""
        kv_start = 5
        if proto == "tcp" and not ("=" in parts[5]):
            state = parts[5]
            kv_start = 6

        # Conntrack has two tuples: original (first occurrence of src/dst/sport/dport/packets/bytes) and reply (second)
        orig: Dict[str, str] = {}
        reply: Dict[str, str] = {}
        seen_second = False
        flags: List[str] = []

        for tok in parts[kv_start:]:
            if tok.startswith("[") and tok.endswith("]"):
                flags.append(tok.strip("[]"))
                continue
            if "=" not in tok:
                continue
            k, v = tok.split("=", 1)
            if k == "src" and "src" in orig:
                seen_second = True
            target = reply if seen_second else orig
            if k not in target:
                target[k] = v

        src_ip = orig.get("src", "")
        dst_ip = orig.get("dst", "")
        if not src_ip or not dst_ip:
            continue
        sport = int(orig.get("sport", "0") or 0)
        dport = int(orig.get("dport", "0") or 0)
        pkts_out = int(orig.get("packets", "0") or 0)
        bytes_out = int(orig.get("bytes", "0") or 0)
        pkts_in = int(reply.get("packets", "0") or 0)
        bytes_in = int(reply.get("bytes", "0") or 0)

        src_scope = classify_ip_scope(src_ip)
        dst_scope = classify_ip_scope(dst_ip)
        if dst_scope == "public":
            public_dsts.append(dst_ip)
        if src_scope == "public":
            public_dsts.append(src_ip)

        direction = f"{src_scope} -> {dst_scope}"
        service = WELL_KNOWN_PORTS.get(dport) or (WELL_KNOWN_PORTS.get(sport) if sport in (53, 80, 123, 443, 853, 1400, 3478, 5353, 41641, 51820) else None) or f"{proto.upper()}/{dport}"
        domain = ip_to_domain.get(dst_ip) or ip_to_domain.get(src_ip) or ""

        parsed.append({
            "proto": proto,
            "state": state or ("ASSURED" if "ASSURED" in flags else ("UNREPLIED" if "UNREPLIED" in flags else "ACTIVE")),
            "ttl_s": ttl,
            "src_ip": src_ip,
            "src_name": _friendly(src_ip),
            "src_scope": src_scope,
            "sport": sport,
            "dst_ip": dst_ip,
            "dst_name": _friendly(dst_ip) if dst_scope != "public" else (domain or dst_ip),
            "dst_domain": domain,
            "dst_scope": dst_scope,
            "dport": dport,
            "service": service,
            "direction": direction,
            "packets_out": pkts_out,
            "packets_in": pkts_in,
            "bytes_out": bytes_out,
            "bytes_in": bytes_in,
            "total_bytes": bytes_out + bytes_in,
            "upload_ratio": round(bytes_out / max(1, bytes_in), 2),
            "nat_reply_dst": reply.get("dst", ""),
            "flags": flags,
            "org": "",
            "asn": "",
            "country": "",
            "ptr": "",
            "risk": "normal",
            "risk_reasons": [],
        })

    # Enrich top public IPs by traffic volume so the most interesting flows always get org/country/ASN
    if enrich_asn and public_dsts:
        # Order unique IPs by total bytes descending
        ip_vol: Dict[str, int] = defaultdict(int)
        for fl in parsed:
            if fl["dst_scope"] == "public":
                ip_vol[fl["dst_ip"]] += fl["total_bytes"]
            if fl["src_scope"] == "public":
                ip_vol[fl["src_ip"]] += fl["total_bytes"]
        ranked_ips = [ip for ip, _ in sorted(ip_vol.items(), key=lambda x: x[1], reverse=True)]
        intel = enrich_public_ips(ranked_ips[:40], max_lookup=24)
        for fl in parsed:
            target_ip = fl["dst_ip"] if fl["dst_scope"] == "public" else (fl["src_ip"] if fl["src_scope"] == "public" else "")
            if target_ip:
                info = intel.get(target_ip) or {}
                org_v = info.get("org") or ""
                cc_v = info.get("country") or ""
                if not org_v:
                    org_v, cc_h = _cidr_org_hint(target_ip)
                    cc_v = cc_v or cc_h
                fl["org"] = org_v
                fl["asn"] = info.get("asn") or ""
                fl["country"] = cc_v
                fl["ptr"] = info.get("ptr") or ""
                if not fl["dst_domain"] and fl["ptr"] and fl["dst_scope"] == "public":
                    fl["dst_name"] = fl["ptr"]
            cls = classify_destination(
                domain=fl["dst_domain"], org=fl["org"], ptr=fl["ptr"], dport=fl["dport"], proto=fl["proto"], src_name=fl["src_name"]
            )
            fl["service_label"] = cls["service_label"]
            fl["category"] = cls["category"]
            fl["explanation"] = cls["explanation"]

    parsed.sort(key=lambda f: f["total_bytes"], reverse=True)
    return parsed


# ---------------------------------------------------------------------------
# Deterministic DFIR Threat & Suspicious Traffic Engine
# ---------------------------------------------------------------------------
def _shannon_entropy(s: str) -> float:
    if not s:
        return 0.0
    counts = Counter(s)
    n = float(len(s))
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def analyze_live_network(
    pve: Dict[str, Any],
    zima: Dict[str, Any],
    slate: Dict[str, Any],
    nano: Dict[str, Any],
    enrich_asn: bool = True,
) -> Dict[str, Any]:
    agh = zima.get("adguard") or {}
    ip_to_domain = agh.get("ip_to_domain") or {}
    raw_ct = (zima.get("conntrack") or {}).get("raw_lines") or []
    flows = parse_conntrack_lines(raw_ct, zima.get("dhcp_leases") or [], ip_to_domain, enrich_asn=enrich_asn)

    findings: List[Dict[str, Any]] = []
    now = time.time()

    def add_finding(
        sev: str,
        detector: str,
        title: str,
        summary: str,
        src: str = "",
        dst: str = "",
        evidence: Optional[Dict[str, Any]] = None,
        action: Optional[Dict[str, Any]] = None,
        likely_identity: str = "",
        capture_where: str = "",
    ) -> None:
        meta = DETECTOR_META.get(detector, {})
        findings.append({
            "id": f"{detector}:{len(findings) + 1}",
            "severity": sev,
            "detector": detector,
            "detector_label": meta.get("label") or detector.replace("_", " ").title(),
            "what_it_means": meta.get("what") or "",
            "likely_identity": likely_identity,
            "capture_where": capture_where,
            "title": title,
            "summary": summary,
            "src": src,
            "dst": dst,
            "evidence": evidence or {},
            "action": action,
        })

    # 1. Unexpected Listening Ports across entire 4-node fleet
    for node_key, nobj in (("pve", pve), ("zima", zima), ("slate", slate), ("nano", nano)):
        for l in (nobj.get("listeners") or []):
            if not l.get("expected"):
                proc = l.get("process") or "unknown"
                act = None
                if node_key == "zima" and "iperf3" in proc.lower():
                    act = {"tool": "netops_zima_tune", "label": "Stop Stray iperf3", "args": {"action": "stop_stray_process", "process": "iperf3"}}
                add_finding(
                    "MEDIUM",
                    "unexpected_listener",
                    f"Unexpected Open Socket on {node_key}:{l['port']}",
                    f"{node_key} is listening on {l['proto']} {l['bind']}:{l['port']} ({proc}), which is outside the hardened service baseline.",
                    src=node_key,
                    dst=f"{l['bind']}:{l['port']}",
                    evidence=l,
                    action=act,
                )

    # 2. Per-Flow Threat Scoring (Risky ports, Exfil upload asymmetry, Direct-IP w/o DNS, IoT policy, Beaconing)
    host_dst_ports: Dict[Tuple[str, str], set] = defaultdict(set)
    host_lan_peers: Dict[str, set] = defaultdict(set)
    direct_ip_flows: List[Dict[str, Any]] = []

    for fl in flows:
        sip, dip, dport = fl["src_ip"], fl["dst_ip"], fl["dport"]
        host_dst_ports[(sip, dip)].add(dport)
        if fl["src_scope"] in ("homelab-lan", "iot-vlan") and fl["dst_scope"] in ("homelab-lan", "upstream-lan"):
            host_lan_peers[sip].add(dip)

        # Risky / Cleartext ports
        if dport in SUSPICIOUS_PORTS:
            fl["risk"] = "high"
            fl["risk_reasons"].append(f"High-risk port {dport} ({fl['service']})")
            add_finding(
                "HIGH", "suspicious_port",
                f"High-Risk Port {dport} ({fl['service']}) from {fl['src_name']}",
                f"{fl['src_name']} ({sip}) -> {fl['dst_name']} ({dip}:{dport}) [{fl['org'] or fl['dst_scope']}], {fl['bytes_out']}B out / {fl['bytes_in']}B in.",
                src=f"{fl['src_name']} ({sip})", dst=f"{fl['dst_name']}:{dport}",
                evidence={"flow": fl},
                action={"tool": "netops_zima_tune", "label": f"Temp-Block {dip} (60m)", "args": {"action": "block_ip_temp", "ip": dip, "minutes": 60}} if fl["dst_scope"] == "public" else None,
            )

        # Cleartext HTTP upload check (exclude Tailscale Noise-over-HTTP encrypted control/DERP upgrade on :80)
        is_tailscale_infra = "tailscale" in (fl["org"] + " " + fl["ptr"] + " " + fl["dst_name"]).lower()
        if dport == 80 and is_tailscale_infra:
            fl["service"] = "Tailscale-Noise/DERP"
        if dport == 80 and fl["dst_scope"] == "public" and not is_tailscale_infra and fl["bytes_out"] >= 250_000:
            fl["risk"] = "medium"
            fl["risk_reasons"].append(f"Cleartext HTTP upload ({round(fl['bytes_out']/1024, 1)} KB)")
            add_finding(
                "MEDIUM", "cleartext_http",
                f"Large Cleartext HTTP Upload from {fl['src_name']}",
                f"{fl['src_name']} uploaded {round(fl['bytes_out']/1024, 1)} KB over unencrypted port 80 to {fl['dst_name']} ({dip}, {fl['org']}).",
                src=fl["src_name"], dst=f"{fl['dst_name']}:80",
                evidence={"bytes_out": fl["bytes_out"], "org": fl["org"]},
            )

        # Asymmetric Upload / Potential Exfiltration
        if fl["dst_scope"] == "public" and fl["bytes_out"] >= 20_000_000 and fl["upload_ratio"] >= 3.0:
            is_major_cloud = any(k in (fl["org"] + " " + fl["dst_name"]).lower() for k in ("google", "apple", "icloud", "github", "microsoft", "cloudflare", "amazon", "backblaze", "tailscale"))
            sev = "LOW" if is_major_cloud else "HIGH"
            fl["risk"] = "watch" if is_major_cloud else "high"
            fl["risk_reasons"].append(f"Upload-heavy flow ({round(fl['bytes_out']/1e6, 1)} MB out, {fl['upload_ratio']}x TX/RX)")
            add_finding(
                sev, "upload_asymmetry",
                f"High Upload Asymmetry ({round(fl['bytes_out']/1e6, 1)} MB) from {fl['src_name']}",
                f"{fl['src_name']} sent {round(fl['bytes_out']/1e6, 1)} MB vs {round(fl['bytes_in']/1e6, 1)} MB recv ({fl['upload_ratio']}x) to {fl['dst_name']} ({dip}, {fl['org']} / {fl['country']}).",
                src=fl["src_name"], dst=f"{fl['dst_name']}:{dport}",
                evidence={"bytes_out": fl["bytes_out"], "bytes_in": fl["bytes_in"], "org": fl["org"], "country": fl["country"]},
            )

        # Direct-IP Outbound without matching DNS query
        if (
            fl["src_scope"] in ("homelab-lan", "iot-vlan")
            and fl["dst_scope"] == "public"
            and not fl["dst_domain"]
            and dport not in (3478, 41641, 51820, 51821, 123, 53, 853)
            and dip not in ("1.1.1.1", "1.0.0.1", "9.9.9.9", "8.8.8.8", "8.8.4.4")
            and fl["total_bytes"] >= 1500
        ):
            # Ignore known major cloud/VPN/anycast infra on standard ports
            org_low = (fl["org"] + " " + fl["ptr"]).lower()
            is_known_infra = any(k in org_low for k in ("google", "cloudflare", "apple", "github", "fastly", "akamai", "amazon", "aws", "microsoft", "tailscale", "mullvad", "netactuate", "datacamp"))
            is_known_svc_port = (dport == 443) or (dport == 5228 and "google" in org_low) or (dport == 80 and "tailscale" in org_low)
            if not (is_known_infra and is_known_svc_port):
                fl["risk"] = "medium" if fl["risk"] == "normal" else fl["risk"]
                fl["risk_reasons"].append("Direct public IP (no recent AdGuard DNS match)")
                direct_ip_flows.append(fl)

        # IoT VLAN unexpected destination check
        if fl["src_scope"] == "iot-vlan" and fl["dst_scope"] in ("homelab-lan", "upstream-lan"):
            fl["risk"] = "high"
            fl["risk_reasons"].append("IoT VLAN crossing toward trusted LAN/Upstream")
            add_finding(
                "HIGH", "iot_boundary",
                f"IoT Device {fl['src_name']} Probing {fl['dst_scope']}",
                f"IoT VLAN host {sip} initiated flow to {dip}:{dport} ({fl['service']}). Verify firewall isolation!",
                src=sip, dst=f"{dip}:{dport}", evidence={"flow": fl},
            )

        # Update bounded beaconing tracker ONLY on genuinely NEW ephemeral connections (new sport or re-appeared flow),
        # never on the same long-lived TCP/HTTPS socket polled on a 10s dashboard refresh!
        if fl["dst_scope"] == "public" and dport not in (3478, 41641, 51820, 53, 123):
            bkey = (sip, dip, dport)
            sport = int(fl.get("sport") or 0)
            with _BEACON_LOCK:
                if len(_BEACON_HISTORY) > 500 and bkey not in _BEACON_HISTORY:
                    oldest = sorted(_BEACON_HISTORY.items(), key=lambda kv: kv[1][-1][0] if kv[1] else 0.0)[:100]
                    for ok_key, _ in oldest:
                        _BEACON_HISTORY.pop(ok_key, None)
                        _BEACON_LAST_ACTIVE.pop(ok_key, None)
                prev_sports = _BEACON_LAST_ACTIVE.get(bkey, set())
                is_new_conn = (sport > 0 and sport not in prev_sports)
                if is_new_conn:
                    hist = _BEACON_HISTORY[bkey]
                    if not hist or (now - hist[-1][0]) >= 5.0:
                        hist.append((now, sport))
                        if len(hist) > 20:
                            del hist[:-20]

    # Update active sport snapshot for next poll's new-connection comparison
    cur_active_sports: Dict[Tuple[str, str, int], set] = defaultdict(set)
    for fl in flows:
        if fl["dst_scope"] == "public" and fl.get("sport"):
            cur_active_sports[(fl["src_ip"], fl["dst_ip"], fl["dport"])].add(int(fl["sport"]))
    with _BEACON_LOCK:
        _BEACON_LAST_ACTIVE.clear()
        _BEACON_LAST_ACTIVE.update(cur_active_sports)
        beacon_snap = {k: list(v) for k, v in _BEACON_HISTORY.items() if len(v) >= 5}

    flow_by_key = {(f["src_ip"], f["dst_ip"], f["dport"]): f for f in flows}
    for bkey, entries in beacon_snap.items():
        times = [t for t, _sp in entries]
        distinct_sports = len({sp for _t, sp in entries})
        if distinct_sports < 4 or (now - times[-1]) > 600.0:
            continue
        deltas = [times[i] - times[i - 1] for i in range(1, len(times))]
        mean_dt = sum(deltas) / len(deltas)
        if 10.0 <= mean_dt <= 600.0:
            var = sum((d - mean_dt) ** 2 for d in deltas) / len(deltas)
            cv = (math.sqrt(var) / mean_dt) if mean_dt > 0 else 1.0
            if cv <= 0.18:
                fl = flow_by_key.get(bkey)
                org_txt = (fl.get("org") or "") if fl else ""
                if not org_txt:
                    org_txt, _ = _cidr_org_hint(bkey[1])
                if not any(k in org_txt.lower() for k in ("google", "apple", "cloudflare", "microsoft", "tailscale", "github", "amazon", "fastly", "akamai")):
                    cls = classify_destination(org=org_txt, dport=bkey[2], proto=(fl.get("proto") if fl else "tcp"), src_name=(fl["src_name"] if fl else ""))
                    add_finding(
                        "MEDIUM", "beaconing",
                        f"Periodic New-Connection Beaconing: {fl['src_name'] if fl else bkey[0]} -> {bkey[1]}:{bkey[2]}",
                        f"{len(times)} distinct new connections ({distinct_sports} ephemeral ports) every ~{mean_dt:.1f}s (jitter CV={cv:.2f}) to {bkey[1]}:{bkey[2]} ({org_txt or 'unattributed org'}).",
                        src=fl["src_name"] if fl else bkey[0], dst=f"{bkey[1]}:{bkey[2]}",
                        evidence={"sightings": len(times), "distinct_ports": distinct_sports, "mean_interval_s": round(mean_dt, 1), "cv": round(cv, 3), "org": org_txt},
                        action={"tool": "netops_packet_capture", "label": f"Capture on zima (eth0) · {bkey[1]}", "args": {"vantage": "zima", "interface": "eth0", "bpf_filter": f"host {bkey[1]}", "max_packets": 60, "duration_s": 5}},
                        likely_identity=f"{cls['service_label']} — {cls['explanation']}",
                        capture_where="zima (OpenWrt Router) · eth0 (WAN)",
                    )

    # Summarize Direct-IP flows cleanly (top 5 so we don't spam)
    for fl in direct_ip_flows[:5]:
        cls = classify_destination(
            domain=fl.get("dst_domain", ""), org=fl.get("org", ""), ptr=fl.get("ptr", ""), dport=fl["dport"], proto=fl["proto"], src_name=fl["src_name"]
        )
        sev = "LOW" if (fl["dport"] in (443, 51820, 51821) or cls["category"] in ("VPN", "Cloud", "CDN/Infra")) else "MEDIUM"
        vol_txt = f"{round(fl['total_bytes']/1e6, 2)} MB" if fl["total_bytes"] >= 1_000_000 else f"{round(fl['total_bytes']/1024, 1)} KB"
        add_finding(
            sev, "direct_ip",
            f"Direct-IP Flow: {fl['src_name']} -> {fl['dst_ip']}:{fl['dport']} ({cls['service_label']})",
            f"No recent AdGuard DNS lookup matched {fl['dst_ip']} ({fl['org'] or 'unattributed org'}, {fl['country'] or '?'}) on {fl['service']} ({vol_txt} total).",
            src=f"{fl['src_name']} ({fl['src_ip']})",
            dst=f"{fl['dst_ip']}:{fl['dport']}",
            evidence={"org": fl["org"], "asn": fl["asn"], "country": fl["country"], "service": fl["service"], "bytes": fl["total_bytes"], "bytes_out": fl["bytes_out"], "bytes_in": fl["bytes_in"]},
            action={"tool": "netops_packet_capture", "label": f"Capture on zima (eth0) · {fl['dst_ip']}", "args": {"vantage": "zima", "interface": "eth0", "bpf_filter": f"host {fl['dst_ip']}", "max_packets": 60, "duration_s": 5}},
            likely_identity=f"{cls['service_label']} — {cls['explanation']}",
            capture_where="zima (OpenWrt Router) · eth0 (WAN)",
        )

    # 3. Port Scan & Lateral LAN Probing
    for (sip, dip), ports in host_dst_ports.items():
        if len(ports) >= 8:
            add_finding(
                "HIGH", "port_scan",
                f"Multi-Port Sweep Detected: {sip} -> {dip} ({len(ports)} ports)",
                f"Source {sip} holds concurrent flows to {len(ports)} distinct ports on {dip}: {sorted(ports)[:12]}",
                src=sip, dst=dip, evidence={"ports": sorted(ports)[:20]},
            )
    nets = hcfg.get_network_cidrs()
    admin_ips = nets["admin_ips"]
    known_devices = hcfg.get_known_devices()
    for sip, peers in host_lan_peers.items():
        if len(peers) >= 6 and sip not in admin_ips:
            add_finding(
                "HIGH", "lateral_scan",
                f"Lateral Internal Host Sweep from {sip} ({len(peers)} peers)",
                f"Host {sip} initiated active flows to {len(peers)} distinct internal LAN/Upstream IPs: {sorted(peers)[:10]}",
                src=sip, evidence={"peers": sorted(peers)[:15]},
            )

    # 4. DNS Entropy / DGA / NXDOMAIN Burst Detector (AdGuard Home querylog)
    nx_by_client: Counter = Counter()
    txt_by_client: Counter = Counter()
    high_entropy_domains: List[Dict[str, Any]] = []
    seen_ent = set()
    extra_benign = [f".{nets['local_domain']}"] if nets["local_domain"] else []
    benign_suffixes = BENIGN_DNS_PATTERNS + tuple(extra_benign)
    for q in (agh.get("recent_queries") or []):
        dom = (q.get("domain") or "").lower()
        cli = q.get("client") or ""
        if q.get("status") == "NXDOMAIN":
            nx_by_client[cli] += 1
        if q.get("qtype") in ("TXT", "NULL"):
            txt_by_client[cli] += 1
        if dom and dom not in seen_ent and not any(dom.endswith(b) for b in benign_suffixes):
            left = dom.split(".")[0]
            if len(left) >= 16 and not left.startswith(("_", "xn--")) and not UUID_LABEL_RE.search(left):
                ent = round(_shannon_entropy(left), 2)
                if ent >= 3.85:
                    seen_ent.add(dom)
                    high_entropy_domains.append({"client": cli, "domain": dom, "entropy": ent, "blocked": q.get("blocked")})

    for item in high_entropy_domains[:4]:
        cli_friendly = (known_devices.get(item["client"]) or {}).get("name") or item["client"]
        cls = classify_destination(domain=item["domain"])
        status_note = "Already blocked by AdGuard Home." if item["blocked"] else "Allowed — inspect or block if unwanted."
        add_finding(
            "MEDIUM" if not item["blocked"] else "LOW",
            "dns_entropy",
            f"High-Entropy DNS: {cli_friendly} -> {item['domain']} ({item['entropy']} bits)",
            f"Client {cli_friendly} ({item['client']}) queried {item['domain']} (left-label entropy {item['entropy']} bits). {status_note}",
            src=f"{cli_friendly} ({item['client']})", dst=item["domain"],
            evidence=item,
            action={"tool": "netops_adguard_control", "label": f"Block {item['domain']}", "args": {"action": "add_block_domain", "domain": item["domain"]}} if not item["blocked"] else None,
            likely_identity=f"{cls['service_label']} — {cls['explanation']}",
        )

    for cli, cnt in nx_by_client.items():
        if cnt >= 18:
            add_finding("MEDIUM", "dns_nxdomain_burst", f"NXDOMAIN Burst from {cli} ({cnt} in recent log)", f"Client {cli} generated {cnt} NXDOMAIN lookups in the last 200 queries (possible DGA, stale telemetry, or misconfigured resolver).", src=cli, evidence={"nxdomain_count": cnt})
    for cli, cnt in txt_by_client.items():
        if cnt >= 15:
            add_finding("MEDIUM", "dns_txt_burst", f"Elevated DNS TXT/NULL Volume from {cli} ({cnt} queries)", f"Client {cli} issued {cnt} TXT/NULL DNS queries in recent logs (inspect for DNS tunneling or heavy SPF/DMARC/verification bursts).", src=cli, evidence={"txt_count": cnt})

    # 5. Unknown Device Watchdog (active only when user maintains a known_devices inventory)
    lan_net = nets["lan_net"]
    if known_devices and lan_net is not None:
        for l in (zima.get("dhcp_leases") or []):
            ip = l.get("ip", "")
            try:
                in_lan = ipaddress.IPv4Address(ip) in lan_net
            except ValueError:
                in_lan = False
            if in_lan and ip not in known_devices:
                add_finding(
                    "MEDIUM", "unknown_device",
                    f"Unrecognized LAN Device: {l.get('hostname') or ip}",
                    f"MAC {l.get('mac')} pulled DHCP lease {ip} ({l.get('hostname')}), not present in your configured known_devices inventory.",
                    src=f"{l.get('hostname')} ({ip})", evidence=l,
                )

    # Sort findings by severity
    sev_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}
    findings.sort(key=lambda f: (sev_order.get(f["severity"], 9), f["detector"]))

    # Aggregate top talkers & top destinations with full client/service/port context
    talker_bytes: Dict[str, Dict[str, Any]] = {}
    talker_dests: Dict[str, Counter] = defaultdict(Counter)
    dst_bytes: Dict[str, Dict[str, Any]] = {}
    dst_clients: Dict[str, Counter] = defaultdict(Counter)
    dst_ports: Dict[str, Counter] = defaultdict(Counter)
    proto_counts: Counter = Counter()
    for fl in flows:
        proto_counts[fl["service"]] += 1
        sk = fl["src_name"]
        tb = talker_bytes.setdefault(sk, {"name": sk, "ip": fl["src_ip"], "flows": 0, "bytes_out": 0, "bytes_in": 0})
        tb["flows"] += 1
        tb["bytes_out"] += fl["bytes_out"]
        tb["bytes_in"] += fl["bytes_in"]
        if fl["dst_scope"] == "public":
            dk = fl["dst_domain"] or fl["org"] or fl["dst_ip"]
            talker_dests[sk][dk] += fl["total_bytes"]
            db = dst_bytes.setdefault(dk, {
                "dest": dk,
                "ip": fl["dst_ip"],
                "org": fl["org"],
                "country": fl["country"],
                "service_label": fl.get("service_label") or "",
                "category": fl.get("category") or "",
                "explanation": fl.get("explanation") or "",
                "flows": 0,
                "bytes_out": 0,
                "bytes_in": 0,
            })
            db["flows"] += 1
            db["bytes_out"] += fl["bytes_out"]
            db["bytes_in"] += fl["bytes_in"]
            dst_clients[dk][sk] += fl["total_bytes"]
            dst_ports[dk][f"{fl['service']} ({fl['proto'].upper()}/{fl['dport']})"] += 1

    for sk, tb in talker_bytes.items():
        tb["top_dests"] = [d for d, _ in talker_dests[sk].most_common(3)]
    for dk, db in dst_bytes.items():
        db["clients"] = [c for c, _ in dst_clients[dk].most_common(4)]
        db["ports"] = [p for p, _ in dst_ports[dk].most_common(3)]

    top_talkers = sorted(talker_bytes.values(), key=lambda x: x["bytes_out"] + x["bytes_in"], reverse=True)[:10]
    top_destinations = sorted(dst_bytes.values(), key=lambda x: x["bytes_out"] + x["bytes_in"], reverse=True)[:12]

    return {
        "flows_total": len(flows),
        "flows": flows[:160],
        "findings": findings,
        "top_talkers": top_talkers,
        "top_destinations": top_destinations,
        "service_breakdown": [{"service": k, "count": v} for k, v in proto_counts.most_common(12)],
    }


# ---------------------------------------------------------------------------
# Pure-Stdlib Binary PCAP & L2/L3/L4/L7 Dissector (TLS SNI, DNS, HTTP)
# ---------------------------------------------------------------------------
def _parse_dns_name(buf: bytes, off: int, depth: int = 0) -> Tuple[str, int]:
    if depth > 6 or off >= len(buf):
        return "", off
    labels: List[str] = []
    cur = off
    jumped = False
    end_off = off
    while cur < len(buf):
        length = buf[cur]
        if length == 0:
            cur += 1
            if not jumped:
                end_off = cur
            break
        if (length & 0xC0) == 0xC0:
            if cur + 1 >= len(buf):
                break
            ptr = ((length & 0x3F) << 8) | buf[cur + 1]
            if not jumped:
                end_off = cur + 2
                jumped = True
            sub, _ = _parse_dns_name(buf, ptr, depth + 1)
            if sub:
                labels.append(sub)
            break
        cur += 1
        if cur + length > len(buf):
            break
        labels.append(buf[cur:cur + length].decode("ascii", errors="replace"))
        cur += length
        if not jumped:
            end_off = cur
    return ".".join(labels), end_off


def _extract_dns_info(payload: bytes) -> Optional[str]:
    if len(payload) < 12:
        return None
    _txid, flags, qdcount, ancount, _ns, _ar = struct.unpack("!HHHHHH", payload[:12])
    is_resp = bool(flags & 0x8000)
    rcode = flags & 0x000F
    rcode_map = {0: "NOERROR", 2: "SERVFAIL", 3: "NXDOMAIN", 5: "REFUSED"}
    if qdcount < 1 or qdcount > 10:
        return None
    qname, off = _parse_dns_name(payload, 12)
    qtype = 0
    if off + 4 <= len(payload):
        qtype, _qclass = struct.unpack("!HH", payload[off:off + 4])
    qtype_map = {1: "A", 2: "NS", 5: "CNAME", 12: "PTR", 15: "MX", 16: "TXT", 28: "AAAA", 33: "SRV", 65: "HTTPS"}
    qt = qtype_map.get(qtype, str(qtype))
    if not qname:
        return None
    if is_resp:
        return f"DNS RESP {qt} {qname} ({rcode_map.get(rcode, str(rcode))}, {ancount} ans)"
    return f"DNS QUERY {qt}? {qname}"


def _extract_tls_sni(payload: bytes) -> Optional[str]:
    # TLS Record: ContentType=22 (Handshake), Version=0x0301..0x0304
    if len(payload) < 43 or payload[0] != 0x16 or payload[1] != 0x03:
        return None
    if payload[5] != 0x01:  # HandshakeType == ClientHello
        return None
    try:
        off = 5 + 4 + 2 + 32  # Handshake header (4) + ClientVersion (2) + Random (32)
        if off >= len(payload):
            return None
        sid_len = payload[off]
        off += 1 + sid_len
        if off + 2 > len(payload):
            return None
        cs_len = struct.unpack("!H", payload[off:off + 2])[0]
        off += 2 + cs_len
        if off + 1 > len(payload):
            return None
        comp_len = payload[off]
        off += 1 + comp_len
        if off + 2 > len(payload):
            return None
        ext_end = off + 2 + struct.unpack("!H", payload[off:off + 2])[0]
        off += 2
        while off + 4 <= min(ext_end, len(payload)):
            etype, elen = struct.unpack("!HH", payload[off:off + 4])
            off += 4
            if etype == 0x0000 and off + 5 <= len(payload):  # server_name extension
                sname_len = struct.unpack("!H", payload[off + 3:off + 5])[0]
                if off + 5 + sname_len <= len(payload):
                    sni = payload[off + 5:off + 5 + sname_len].decode("ascii", errors="replace")
                    return f"TLS ClientHello SNI: {sni}"
            off += elen
    except Exception:
        return None
    return "TLS ClientHello"


def _extract_http_info(payload: bytes) -> Optional[str]:
    if len(payload) < 8:
        return None
    for prefix in (b"GET ", b"POST ", b"PUT ", b"DELETE ", b"HEAD ", b"PATCH ", b"OPTIONS ", b"HTTP/1."):
        if payload.startswith(prefix):
            txt = payload[:240].decode("latin-1", errors="replace")
            lines = txt.splitlines()
            first = lines[0][:90] if lines else ""
            host = ""
            for l in lines[1:8]:
                if l.lower().startswith("host:"):
                    host = l.split(":", 1)[1].strip()[:60]
                    break
            return f"HTTP {first}" + (f" [Host: {host}]" if host else "")
    return None


def _tcp_flags_str(flags: int) -> str:
    bits = [("F", 0x01), ("S", 0x02), ("R", 0x04), ("P", 0x08), ("A", 0x10), ("U", 0x20)]
    return "".join(ch for ch, mask in bits if flags & mask) or "."


def dissect_pcap_bytes(pcap_data: bytes, ip_to_domain: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    if len(pcap_data) < 24:
        return {"ok": True, "packets": [], "summary": {"total_packets": 0, "total_bytes": 0}}
    magic = pcap_data[:4]
    is_nano = False
    if magic == b"\xd4\xc3\xb2\xa1":
        endian = "<"
    elif magic == b"\xa1\xb2\xc3\xd4":
        endian = ">"
    elif magic == b"\x4d\x3c\xb2\xa1":
        endian = "<"
        is_nano = True
    elif magic == b"\xa1\xb2\x3c\x4d":
        endian = ">"
        is_nano = True
    else:
        return {"ok": False, "error": f"Unrecognized PCAP magic: {magic.hex()}", "packets": []}

    _m, _maj, _min, _tz, _sig, _snaplen, linktype = struct.unpack(endian + "IHHiIII", pcap_data[:24])
    off = 24
    packets: List[Dict[str, Any]] = []
    proto_counts: Counter = Counter()
    talker_counts: Counter = Counter()
    sni_seen: Counter = Counter()
    dns_seen: List[str] = []
    total_wire_bytes = 0
    ip_map = ip_to_domain or {}

    while off + 16 <= len(pcap_data):
        ts_sec, ts_usec, incl_len, orig_len = struct.unpack(endian + "IIII", pcap_data[off:off + 16])
        off += 16
        if off + incl_len > len(pcap_data):
            break
        pkt = pcap_data[off:off + incl_len]
        off += incl_len
        total_wire_bytes += orig_len

        # Strip L2 header depending on linktype (1=Ethernet, 113=Linux SLL, 276=Linux SLL2, 101=Raw IP)
        ethertype = None
        l3_off = 0
        if linktype == 1 and len(pkt) >= 14:
            ethertype = struct.unpack("!H", pkt[12:14])[0]
            l3_off = 14
            if ethertype == 0x8100 and len(pkt) >= 18:  # 802.1Q VLAN tag
                ethertype = struct.unpack("!H", pkt[16:18])[0]
                l3_off = 18
        elif linktype == 113 and len(pkt) >= 16:
            ethertype = struct.unpack("!H", pkt[14:16])[0]
            l3_off = 16
        elif linktype == 276 and len(pkt) >= 20:
            ethertype = struct.unpack("!H", pkt[0:2])[0]
            l3_off = 20
        elif linktype in (101, 12) and len(pkt) >= 1:
            ver = pkt[0] >> 4
            ethertype = 0x0800 if ver == 4 else (0x86DD if ver == 6 else None)
            l3_off = 0

        frac_ms = (ts_usec // 1_000_000) if is_nano else (ts_usec // 1000)
        ts_str = datetime.fromtimestamp(ts_sec, tz=timezone.utc).strftime("%H:%M:%S") + f".{frac_ms:03d}"
        src_ip, dst_ip, proto_name, sport, dport, flags_s, info = "", "", "OTHER", 0, 0, "", ""

        if ethertype == 0x0806 and len(pkt) >= l3_off + 28:
            proto_name = "ARP"
            arp_op = struct.unpack("!H", pkt[l3_off + 6:l3_off + 8])[0]
            src_ip = socket.inet_ntoa(pkt[l3_off + 14:l3_off + 18])
            dst_ip = socket.inet_ntoa(pkt[l3_off + 24:l3_off + 28])
            info = f"ARP {'Who has ' + dst_ip + '? Tell ' + src_ip if arp_op == 1 else src_ip + ' is-at reply'}"
        elif ethertype == 0x0800 and len(pkt) >= l3_off + 20:
            ihl = (pkt[l3_off] & 0x0F) * 4
            ip_proto = pkt[l3_off + 9]
            src_ip = socket.inet_ntoa(pkt[l3_off + 12:l3_off + 16])
            dst_ip = socket.inet_ntoa(pkt[l3_off + 16:l3_off + 20])
            l4 = pkt[l3_off + ihl:]
            if ip_proto == 6 and len(l4) >= 20:
                proto_name = "TCP"
                sport, dport, _seq, _ack, doff_fl = struct.unpack("!HHIIH", l4[:14])
                tcp_hlen = ((doff_fl >> 12) & 0x0F) * 4
                flags_s = _tcp_flags_str(doff_fl & 0x3F)
                app = l4[tcp_hlen:]
                info = _extract_tls_sni(app) or _extract_http_info(app) or (f"{WELL_KNOWN_PORTS.get(dport) or WELL_KNOWN_PORTS.get(sport) or 'TCP'} [{flags_s}] len={len(app)}")
                if info.startswith("TLS ClientHello SNI: "):
                    sni_seen[info.split(": ", 1)[1]] += 1
            elif ip_proto == 17 and len(l4) >= 8:
                proto_name = "UDP"
                sport, dport, _ulen, _csum = struct.unpack("!HHHH", l4[:8])
                app = l4[8:]
                if sport == 53 or dport == 53:
                    info = _extract_dns_info(app) or f"DNS len={len(app)}"
                    if info.startswith("DNS "):
                        dns_seen.append(info)
                elif dport == 443 or sport == 443:
                    info = f"QUIC/UDP len={len(app)}"
                elif dport == 41641 or sport == 41641:
                    info = f"Tailscale WireGuard len={len(app)}"
                elif dport == 3478 or sport == 3478:
                    info = f"STUN/DERP len={len(app)}"
                else:
                    info = f"{WELL_KNOWN_PORTS.get(dport) or WELL_KNOWN_PORTS.get(sport) or 'UDP'} len={len(app)}"
            elif ip_proto == 1 and len(l4) >= 2:
                proto_name = "ICMP"
                info = f"ICMP type={l4[0]} code={l4[1]}"
            else:
                proto_name = f"IP/{ip_proto}"
        elif ethertype == 0x86DD and len(pkt) >= l3_off + 40:
            nh = pkt[l3_off + 6]
            src_ip = socket.inet_ntop(socket.AF_INET6, pkt[l3_off + 8:l3_off + 24])
            dst_ip = socket.inet_ntop(socket.AF_INET6, pkt[l3_off + 24:l3_off + 40])
            l4 = pkt[l3_off + 40:]
            if nh == 6 and len(l4) >= 20:
                proto_name = "TCP6"
                sport, dport, _s, _a, doff_fl = struct.unpack("!HHIIH", l4[:14])
                flags_s = _tcp_flags_str(doff_fl & 0x3F)
                app = l4[((doff_fl >> 12) & 0x0F) * 4:]
                info = _extract_tls_sni(app) or _extract_http_info(app) or f"TCP6 [{flags_s}] len={len(app)}"
            elif nh == 17 and len(l4) >= 8:
                proto_name = "UDP6"
                sport, dport = struct.unpack("!HH", l4[:4])
                app = l4[8:]
                info = (_extract_dns_info(app) if (sport == 53 or dport == 53) else None) or f"UDP6 len={len(app)}"
            elif nh == 58:
                proto_name = "ICMPv6"
                info = f"ICMPv6 type={l4[0] if l4 else '?'}"

        proto_counts[proto_name] += 1
        known_devices = hcfg.get_known_devices()
        src_label = known_devices.get(src_ip, {}).get("name") or ip_map.get(src_ip) or src_ip
        dst_label = known_devices.get(dst_ip, {}).get("name") or ip_map.get(dst_ip) or dst_ip
        if src_label:
            talker_counts[f"{src_label} -> {dst_label}"] += 1

        packets.append({
            "idx": len(packets) + 1,
            "time": ts_str,
            "src_ip": src_ip,
            "src_label": src_label,
            "sport": sport,
            "dst_ip": dst_ip,
            "dst_label": dst_label,
            "dport": dport,
            "proto": proto_name,
            "flags": flags_s,
            "length": orig_len,
            "info": core.redact(info[:140]),
        })

    return {
        "ok": True,
        "packets": packets,
        "summary": {
            "total_packets": len(packets),
            "total_bytes": total_wire_bytes,
            "protocols": dict(proto_counts.most_common(10)),
            "top_pairs": [{"pair": k, "packets": v} for k, v in talker_counts.most_common(10)],
            "tls_snis": [{"sni": k, "count": v} for k, v in sni_seen.most_common(15)],
            "dns_events": dns_seen[:25],
        },
    }


def run_packet_capture(
    vantage: str = "zima",
    interface: str = "eth0",
    preset: str = "all",
    bpf_filter: str = "",
    max_packets: int = 120,
    duration_s: int = 5,
    save_pcap: bool = False,
) -> Dict[str, Any]:
    """Bounded RAM-only binary tcpdump capture streamed directly over SSH stdout (0 bytes written to router flash)."""
    vantage = vantage.lower().strip()
    allowed_map = _allowed_interfaces()
    if vantage not in allowed_map:
        return {"ok": False, "error": f"vantage must be one of {sorted(allowed_map.keys())}"}
    if interface not in allowed_map[vantage]:
        return {"ok": False, "error": f"interface '{interface}' not allowed on {vantage}; allowed: {sorted(allowed_map[vantage])}"}

    max_packets = max(10, min(500, int(max_packets)))
    duration_s = max(1, min(15, int(duration_s)))

    preset_key = preset.lower().strip()
    if bpf_filter.strip():
        expr = bpf_filter.strip()
    elif preset_key == "iot":
        iot_cidr = hcfg.get_network_cidrs().get("iot_cidr") or ""
        expr = f"net {iot_cidr}" if iot_cidr else ""
    else:
        expr = BPF_PRESETS.get(preset_key, "")
    if expr:
        if expr.lstrip().startswith("-") or not SAFE_BPF_RE.fullmatch(expr):
            return {"ok": False, "error": "Invalid or unsafe BPF filter expression."}

    # Build strict SSH command streaming binary PCAP to stdout with bounded duration & packet count.
    # Avoid capturing our own SSH management session on port 22 unless user explicitly asks for `port 22`.
    final_bpf = expr
    if not re.search(r"\bport\s+22\b", final_bpf):
        final_bpf = f"({final_bpf}) and not port 22" if final_bpf else "not port 22"

    quoted_bpf = shlex.quote(final_bpf)
    # Pure POSIX sh background timer (OpenWrt BusyBox has no `timeout` applet); `--` terminates tcpdump options to prevent flag injection.
    remote_cmd = (
        f"tcpdump -i {shlex.quote(interface)} -nn -s 512 -U -c {max_packets} -w - -- {quoted_bpf} & "
        f"P=$!; (sleep {duration_s}; kill -INT $P 2>/dev/null) & "
        f"T=$!; wait $P; RC=$?; kill $T 2>/dev/null || true; exit $RC"
    )

    role = "router" if vantage in ("zima", "router") else "ap"
    nc = hcfg.get_node_cfg(role)
    primary_ssh = str(nc.get("ssh_host") or vantage)
    fallbacks = list(nc.get("ssh_fallbacks") or [])
    if role == "ap" and nc.get("travel_ip") and nc["travel_ip"] not in fallbacks:
        fallbacks.append(str(nc["travel_ip"]))
    candidates = [primary_ssh] + [h for h in fallbacks if h and h != primary_ssh]
    infra_key = hcfg.get_ssh_identity_file()
    t0 = time.perf_counter()
    raw_bytes = b""
    stderr_txt = ""
    rc = -1
    used_host = primary_ssh
    for h in candidates:
        used_host = h
        try:
            cmd = [
                "ssh",
                "-o", "ConnectTimeout=4",
                "-o", "BatchMode=yes",
                "-o", "LogLevel=ERROR",
                "-o", "StrictHostKeyChecking=accept-new",
            ]
            if "@" in h and infra_key is not None and infra_key.exists():
                cmd += ["-i", str(infra_key), "-o", "IdentitiesOnly=yes"]
            cmd += [h, remote_cmd]
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=duration_s + 8,
                **core._subproc_kw(),
            )
            raw_bytes = proc.stdout or b""
            stderr_txt = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            rc = proc.returncode
            # Stop trying fallbacks if we got a valid PCAP header or a BPF syntax error (meaning SSH itself succeeded!)
            if len(raw_bytes) >= 24 or "syntax error" in stderr_txt.lower() or "listening on" in stderr_txt.lower():
                break
        except subprocess.TimeoutExpired as exc:
            raw_bytes = exc.stdout or b""
            stderr_txt = "Capture timed out"
            break
        except Exception as exc:
            stderr_txt = str(exc)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    if len(raw_bytes) < 24:
        err_msg = core.redact(stderr_txt) if stderr_txt else f"No PCAP data returned (rc={rc})"
        # Distinguish genuine SSH/BPF error from legitimate 0-packet clean capture ("listening on ...")
        if rc != 0 and "listening on" not in stderr_txt.lower():
            return {"ok": False, "vantage": used_host, "interface": interface, "bpf_applied": final_bpf, "error": err_msg, "packets": [], "summary": {}}
        if "syntax error" in stderr_txt.lower() or "not found" in stderr_txt.lower() or "no such device" in stderr_txt.lower():
            return {"ok": False, "vantage": used_host, "interface": interface, "bpf_applied": final_bpf, "error": err_msg, "packets": [], "summary": {}}

    # Pull recent AdGuard IP->domain map for friendly packet labeling
    ip_to_domain: Dict[str, str] = {}
    try:
        agh = core.collect_adguard(querylog_limit=200)
        ip_to_domain = agh.get("ip_to_domain") or {}
    except Exception:
        pass

    dissected = dissect_pcap_bytes(raw_bytes, ip_to_domain=ip_to_domain)

    saved_path = None
    if save_pcap and len(raw_bytes) >= 24:
        try:
            CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
            ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            fp = CAPTURES_DIR / f"capture_{vantage}_{interface}_{ts_tag}.pcap"
            fp.write_bytes(raw_bytes)
            saved_path = str(fp)
        except Exception:
            pass

    return {
        "ok": dissected.get("ok", True),
        "vantage": vantage,
        "interface": interface,
        "bpf_applied": final_bpf,
        "duration_s": duration_s,
        "max_packets": max_packets,
        "elapsed_ms": elapsed_ms,
        "pcap_bytes": len(raw_bytes),
        "saved_pcap_path": saved_path,
        "summary": dissected.get("summary") or {},
        "packets": (dissected.get("packets") or [])[:250],
        "error": dissected.get("error"),
    }


# ---------------------------------------------------------------------------
# Antigravity AI Deep Threat Hunt Bundle
# ---------------------------------------------------------------------------
def run_threat_hunt(
    capture_seconds: int = 4,
    max_packets: int = 120,
    interface: str = "any",
    bpf_filter: str = "",
) -> Dict[str, Any]:
    """Build a complete correlated DFIR forensic bundle (Flows + DNS + ASN + Live Packet Dissection + Deep Sensor Intel + Anomalies)."""
    import net_sensor_core as ns_mod  # noqa: E402

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        f_snap = ex.submit(core.build_full_snapshot, True, True)
        f_cap = ex.submit(run_packet_capture, "zima", interface, "all", bpf_filter, max_packets, capture_seconds, False) if capture_seconds > 0 else None
        f_ns = ex.submit(ns_mod.collect_net_sensor, False, 6) if ns_mod.is_enabled() else None
        snap = f_snap.result()
        cap = f_cap.result() if f_cap else None
        ns = f_ns.result() if f_ns else None

    insp = snap.get("inspection") or {}
    agh = (snap.get("zima") or {}).get("adguard") or {}

    # Identify top non-standard / high-volume / flagged flows for LLM scrutiny
    flows = insp.get("flows") or []
    flagged_flows = [f for f in flows if f.get("risk") != "normal"]
    top_external_flows = [f for f in flows if f.get("dst_scope") == "public"][:30]

    blocked_dns = [q for q in (agh.get("recent_queries") or []) if q.get("blocked")][:25]
    unusual_dns = [q for q in (agh.get("recent_queries") or []) if q.get("status") in ("NXDOMAIN", "SERVFAIL") or q.get("qtype") in ("TXT", "NULL")][:20]

    deep_sensor_intel = None
    if isinstance(ns, dict) and ns.get("enabled") and ns.get("online"):
        ns_intel = ns.get("intel") or {}
        ns_an = ns.get("analytics") or {}
        deep_sensor_intel = {
            "host": ns.get("host"),
            "ip": ns.get("ip"),
            "span_drops": (ns.get("eth1_span") or {}).get("rx_dropped"),
            "mitmproxy_active": (ns.get("summary") or {}).get("mitmproxy_active"),
            "ioc_hits": ns_intel.get("ioc_hits") or [],
            "top_beacons": (ns_intel.get("top_beacons") or [])[:10],
            "exfil_candidates": (ns_intel.get("exfil_candidates") or [])[:8],
            "first_seen_domains": (ns_intel.get("first_seen_domains") or [])[:15],
            "first_seen_ja4s": (ns_intel.get("first_seen_ja4s") or [])[:10],
            "top_direct_ip": (ns_intel.get("top_direct_ip") or [])[:10],
            "top_s0_attempts": (ns_an.get("top_s0_attempts") or [])[:10],
            "top_tls_snis": (ns_an.get("top_tls_snis") or [])[:12],
            "recent_alerts": (ns.get("recent_alerts") or [])[:15],
        }

    return {
        "ok": True,
        "generated_at": core.utc_now_iso(),
        "posture_scores": (snap.get("posture") or {}).get("scores"),
        "fleet_summary": snap.get("summary"),
        "deterministic_findings": insp.get("findings") or [],
        "unexpected_listeners": [l for l in (snap.get("all_listeners") or []) if not l.get("expected")],
        "flagged_flows": flagged_flows[:30],
        "top_external_flows": top_external_flows,
        "top_talkers": insp.get("top_talkers") or [],
        "top_destinations": insp.get("top_destinations") or [],
        "dns_forensics": {
            "queries_24h": agh.get("num_dns_queries_24h"),
            "blocked_24h": agh.get("num_blocked_24h"),
            "block_pct": agh.get("block_pct"),
            "recent_blocked": blocked_dns,
            "recent_nxdomain_or_txt": unusual_dns,
        },
        "deep_sensor_intel": deep_sensor_intel,
        "packet_capture": {
            "vantage": cap.get("vantage"),
            "interface": cap.get("interface"),
            "bpf_applied": cap.get("bpf_applied"),
            "summary": cap.get("summary"),
            "sample_packets": (cap.get("packets") or [])[:60],
        } if cap else None,
        "analyst_prompt_hint": (
            "Review deterministic_findings, unexpected_listeners, flagged_flows, top_external_flows, "
            "dns_forensics, deep_sensor_intel (Zeek JA4+, RITA beacons, Feodo/Spamhaus IOCs, S0 blocks, first-seen), "
            "and packet_capture TLS SNIs/DNS events. Classify each item as BENIGN, WATCH, "
            "SUSPICIOUS, or ACTION_NEEDED, explain the exact source device and destination owner/purpose, "
            "and recommend concrete tuning or containment actions via netops_* tools."
        ),
    }
