#!/usr/bin/env python3
"""
Homelab — Deep Network Analytics & Passive Packet Sensor Engine (`net_sensor_core.py` v2.5.0).

Pure Python 3.10+ stdlib (zero third-party dependencies). Connects to a passive SPAN
network analytics appliance / LXC container running Zeek LTS + FoxIO JA4+, ntopng + nDPI,
VictoriaLogs (90-day log lake), Vector, Grafana OSS, rolling zstd Time-Machine PCAP ring
buffer, RITA-style beacon / IOC / first-seen intelligence, and optional on-demand mitmproxy
TLS lab.

Architecture & Security Guarantees:
  - 100% config-driven (`net_sensor` in `~/.config/homelab/config.json`) — zero personal
    IPs, hostnames, credentials, or MACs hardcoded in plugin source.
  - Blazing-fast read path: read-only LAN HTTP against the sensor Forensic API (`:9440`)
    and VictoriaLogs native LogsQL `| stats` (`:9428`) in parallel (~60-200 ms).
  - Hardened write / control path: every mutation (`systemctl`, `net-intel`, SPAN mirror
    re-apply, PCAP prune, device inventory sync, Zeek reload, mitmproxy start/stop) runs
    strictly over key-only authenticated SSH (Proxmox `pct exec <ctid>` or direct SSH host)
    with explicit allowlists and `confirm=true` safety gates for disruptive actions.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shlex
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import homelab_config as hcfg
import netops_core as core

_LOCK = threading.RLock()
_SNAP_CACHE: Dict[str, Any] = {"ts": 0.0, "hours": 24, "data": None}
_SNAP_TTL = 12.0

_PREV_SPAN: Dict[str, Any] = {"ts": 0.0, "rx_pkts": 0, "rx_bytes": 0}

ALLOWED_SERVICES = (
    "zeek",
    "ntopng",
    "victorialogs",
    "vector",
    "grafana-server",
    "net-pcap",
    "net-collectors",
    "net-api",
    "net-mitmproxy",
)
CORE_SERVICES = (
    "zeek",
    "victorialogs",
    "vector",
    "grafana-server",
    "net-pcap",
    "net-collectors",
    "net-api",
)

SAFE_BPF_RE = re.compile(r"^[A-Za-z0-9 .:/_()!=<>&|\[\]-]{1,220}$")
SAFE_DEVICE_RE = re.compile(r"^[A-Za-z0-9._:@() -]{1,80}$")

PCAP_PRESETS: Dict[str, str] = {
    "all": "",
    "tls_sni": "tcp port 443 and (tcp[((tcp[12:1] & 0xf0) >> 2):1] = 0x16)",
    "dns": "port 53 or port 853",
    "http": "tcp port 80 or tcp port 8080",
    "quic": "udp port 443",
    "ssh": "tcp port 22",
    "syn_scans": "tcp[tcpflags] & (tcp-syn|tcp-ack) == tcp-syn",
    "iot": "",  # resolved dynamically from stack.iot_cidr
    "tailscale": "udp port 41641 or udp port 3478",
}

LOGSQL_PRESETS: Dict[str, Dict[str, str]] = {
    "zeek_conn": {
        "label": "Zeek Connections (conn.log)",
        "query": "stream:zeek-conn",
    },
    "zeek_ssl": {
        "label": "TLS & JA4+ Handshakes (ssl.log)",
        "query": "stream:zeek-ssl",
    },
    "adguard_blocked": {
        "label": "Blocked DNS Trackers (LAN + Tailscale)",
        "query": "stream:adguard blocked:true",
    },
    "adguard_all": {
        "label": "All AdGuard DNS Queries (LAN + Tailscale)",
        "query": "stream:adguard",
    },
    "zeek_dns": {
        "label": "Raw Wire DNS (zeek-dns)",
        "query": "stream:zeek-dns",
    },
    "zeek_ja4ssh": {
        "label": "SSH & JA4SSH Fingerprints",
        "query": "stream:in(zeek-ja4ssh, zeek-ssh)",
    },
    "zeek_http": {
        "label": "Cleartext HTTP Transactions",
        "query": "stream:zeek-http",
    },
    "zeek_quic": {
        "label": "QUIC / HTTP3 Sessions",
        "query": "stream:zeek-quic",
    },
    "zeek_files": {
        "label": "Extracted File Metadata & Hashes",
        "query": "stream:zeek-files",
    },
    "zeek_weird": {
        "label": "Zeek Weird, Notice & X.509 Anomalies",
        "query": "stream:in(zeek-weird, zeek-notice, zeek-x509)",
    },
    "net_alerts": {
        "label": "Threat, Beacon, IOC & First-Seen Alerts",
        "query": "stream:net-alerts",
    },
    "pixel_telemetry": {
        "label": "Mobile Edge Unified Telemetry Fusion",
        "query": "stream:pixel-telemetry",
    },
    "s0_blocked": {
        "label": "Unanswered / Blocked SYN Attempts (S0)",
        "query": "stream:zeek-conn conn_state:S0",
    },
    "sensor_health": {
        "label": "Sensor SPAN Health Time-Series",
        "query": "stream:sensor-health",
    },
}

_SSL_UNVERIFIED = ssl.create_default_context()
_SSL_UNVERIFIED.check_hostname = False
_SSL_UNVERIFIED.verify_mode = ssl.CERT_NONE


def _ns_cfg() -> Dict[str, Any]:
    return hcfg.get_net_sensor_cfg()


def is_enabled() -> bool:
    return bool(_ns_cfg().get("enabled", False))


def _resolve_urls(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    c = cfg if cfg is not None else _ns_cfg()
    ip = str(c.get("ip") or "").strip()
    api_url = str(c.get("api_url") or (f"http://{ip}:9440" if ip else "")).strip().rstrip("/")
    vlogs_url = str(c.get("vlogs_url") or (f"http://{ip}:9428" if ip else "")).strip().rstrip("/")
    grafana_url = str(c.get("grafana_url") or (f"http://{ip}:3000" if ip else "")).strip().rstrip("/")
    ntopng_url = str(c.get("ntopng_url") or (f"https://{ip}:3001" if ip else "")).strip().rstrip("/")
    mitm_url = str(c.get("mitmproxy_url") or (f"http://{ip}:8081" if ip else "")).strip().rstrip("/")
    return {
        "api": api_url,
        "vlogs": vlogs_url,
        "vlogs_vmui": f"{vlogs_url}/select/vmui/" if vlogs_url else "",
        "grafana": grafana_url,
        "grafana_dashboards": {
            "overview": f"{grafana_url}/dashboards" if grafana_url else "",
            "forensics": f"{grafana_url}/dashboards" if grafana_url else "",
            "threats": f"{grafana_url}/dashboards" if grafana_url else "",
            "pixel": f"{grafana_url}/dashboards" if grafana_url else "",
        },
        "ntopng": ntopng_url,
        "forensic_api": f"{api_url}/summary" if api_url else "",
        "mitmproxy_web": mitm_url,
    }


def _http_get_json(url: str, timeout: float = 8.0) -> Tuple[bool, Any, str]:
    if not url:
        return False, None, "Sensor URL not configured"
    try:
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "homelab/2.5"},
            method="GET",
        )
        ctx = _SSL_UNVERIFIED if url.lower().startswith("https://") else None
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return True, json.loads(raw), ""
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        return False, None, f"HTTP {exc.code}: {body or exc.reason}"
    except Exception as exc:
        return False, None, core.redact(str(exc))


def _vlogs_query(
    query: str,
    limit: int = 200,
    timeout: float = 8.0,
    vlogs_base: Optional[str] = None,
) -> Tuple[bool, List[Dict[str, Any]], str]:
    base = (vlogs_base if vlogs_base is not None else _resolve_urls()["vlogs"]).rstrip("/")
    if not base:
        return False, [], "VictoriaLogs URL not configured"
    try:
        data = urllib.parse.urlencode({"query": query, "limit": str(limit)}).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/select/logsql/query",
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "homelab/2.5"},
            method="POST",
        )
        ctx = _SSL_UNVERIFIED if base.lower().startswith("https://") else None
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            rows: List[Dict[str, Any]] = []
            for ln in resp.read().decode("utf-8", errors="replace").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    obj = json.loads(ln)
                    if isinstance(obj, dict):
                        rows.append(obj)
                except Exception:
                    continue
            return True, rows, ""
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")[:260]
        except Exception:
            pass
        return False, [], f"VictoriaLogs HTTP {exc.code}: {body or exc.reason}"
    except Exception as exc:
        return False, [], core.redact(str(exc))


def _friendly_device(ip_or_name: str, known: Optional[Dict[str, Dict[str, str]]] = None) -> str:
    val = str(ip_or_name or "").strip()
    if not val:
        return "unknown"
    kd = known if known is not None else hcfg.get_known_devices()
    if val in kd:
        return str(kd[val].get("name") or val)
    return val


def _to_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _sensor_exec(script: str, timeout: float = 25.0) -> Tuple[bool, str, str, int]:
    """Execute an allowlisted command inside the sensor container/host over key-only SSH."""
    cfg = _ns_cfg()
    direct_host = str(cfg.get("ssh_host") or "").strip()
    if direct_host:
        res = core.ssh_exec(direct_host, script, timeout=timeout, shell="bash")
        ok = bool(res.get("ok"))
        return ok, str(res.get("stdout") or ""), str(res.get("stderr") or ""), (0 if ok else 1)

    hv = hcfg.get_node_cfg("hypervisor")
    pve_host = str(cfg.get("pve_ssh_host") or hv.get("ssh_host") or "").strip()
    ctid = _to_int(cfg.get("ctid"), 104)
    if not pve_host:
        return False, "", "Neither net_sensor.ssh_host nor net_sensor.pve_ssh_host is configured", 1
    if ctid <= 0 or ctid > 999999:
        return False, "", f"Invalid net_sensor.ctid: {ctid}", 1

    wrapped = f"pct exec {ctid} -- bash -lc {shlex.quote(script)}"
    res = core.ssh_exec(pve_host, wrapped, timeout=timeout, shell="sh", fallbacks=hv.get("ssh_fallbacks") or [])
    ok = bool(res.get("ok"))
    return ok, str(res.get("stdout") or ""), str(res.get("stderr") or ""), (0 if ok else 1)


def _pve_host_exec(script: str, timeout: float = 15.0) -> Tuple[bool, str, str, int]:
    """Execute a read/reapply SPAN command on the Proxmox hypervisor host over key-only SSH."""
    cfg = _ns_cfg()
    hv = hcfg.get_node_cfg("hypervisor")
    pve_host = str(cfg.get("pve_ssh_host") or hv.get("ssh_host") or "").strip()
    if not pve_host:
        return False, "", "Proxmox hypervisor SSH host not configured (net_sensor.pve_ssh_host)", 1
    res = core.ssh_exec(pve_host, script, timeout=timeout, shell="sh", fallbacks=hv.get("ssh_fallbacks") or [])
    ok = bool(res.get("ok"))
    return ok, str(res.get("stdout") or ""), str(res.get("stderr") or ""), (0 if ok else 1)


def _parse_tshark_lines(lines: List[str]) -> List[Dict[str, Any]]:
    parsed: List[Dict[str, Any]] = []
    for idx, ln in enumerate(lines, 1):
        cols = ln.split("\t")
        if len(cols) >= 4:
            parsed.append({
                "idx": idx,
                "rel_time": cols[0].strip() if len(cols) > 0 else "",
                "src": cols[1].strip() if len(cols) > 1 else "",
                "dst": cols[2].strip() if len(cols) > 2 else "",
                "proto": cols[3].strip() if len(cols) > 3 else "",
                "length": _to_int(cols[4], 0) if len(cols) > 4 else 0,
                "tls_sni": cols[5].strip() if len(cols) > 5 else "",
                "dns_qname": cols[6].strip() if len(cols) > 6 else "",
                "info": cols[7].strip() if len(cols) > 7 else "",
            })
        elif ln.strip():
            parsed.append({
                "idx": idx,
                "rel_time": "",
                "src": "",
                "dst": "",
                "proto": "INFO",
                "length": 0,
                "tls_sni": "",
                "dns_qname": "",
                "info": ln.strip(),
            })
    return parsed


# ---------------------------------------------------------------------------
# Fast Parallel Telemetry Collector
# ---------------------------------------------------------------------------
def collect_net_sensor(force: bool = False, hours: Optional[int] = None) -> Dict[str, Any]:
    cfg = _ns_cfg()
    win_h = max(1, min(168, _to_int(hours if hours is not None else cfg.get("default_window_hours"), 24)))
    urls = _resolve_urls(cfg)
    label = str(cfg.get("label") or "Deep Network Analytics Sensor")
    tab_label = str(cfg.get("tab_label") or "Deep Analytics")
    host = str(cfg.get("host") or "net-sensor")
    ip = str(cfg.get("ip") or "")

    if not cfg.get("enabled", False):
        return {
            "enabled": False,
            "online": False,
            "label": label,
            "tab_label": tab_label,
            "host": host,
            "ip": ip,
            "window_hours": win_h,
            "urls": urls,
            "summary": {},
        }

    now = time.time()
    with _LOCK:
        if (
            not force
            and _SNAP_CACHE["data"] is not None
            and _SNAP_CACHE["hours"] == win_h
            and (now - _SNAP_CACHE["ts"]) < _SNAP_TTL
        ):
            return _SNAP_CACHE["data"]

    t0 = time.perf_counter()
    known = hcfg.get_known_devices()

    api_base = urls["api"]
    vlogs_base = urls["vlogs"]

    # Launch health + intel + 13 fast VictoriaLogs LogsQL queries in parallel (~60-200ms total!)
    vl_specs: Dict[str, Tuple[str, int]] = {
        "streams": (f"_time:{win_h}h | stats by (stream) count() as events | sort by (events) desc", 40),
        "devices": (
            f"_time:{win_h}h stream:zeek-conn | stats by (id.orig_h) count() as flows, sum(orig_bytes) as tx_bytes, sum(resp_bytes) as rx_bytes | sort by (flows) desc",
            25,
        ),
        "services": (
            f"_time:{win_h}h stream:zeek-conn | stats by (service, proto) count() as flows | sort by (flows) desc",
            18,
        ),
        "snis": (
            f"_time:{win_h}h stream:zeek-ssl server_name:* | stats by (server_name) count() as hits | sort by (hits) desc",
            25,
        ),
        "ja4": (
            f"_time:{win_h}h stream:zeek-ssl ja4:* | stats by (ja4, id.orig_h) count() as hits | sort by (hits) desc",
            25,
        ),
        "ja4_sni": (
            f"_time:{win_h}h stream:zeek-ssl ja4:* server_name:* | stats by (ja4, server_name) count() as hits | sort by (hits) desc",
            40,
        ),
        "ja4ssh": (
            f"_time:{win_h}h stream:zeek-ja4ssh ja4ssh:* | stats by (ja4ssh, id.orig_h, id.resp_h) count() as hits | sort by (hits) desc",
            18,
        ),
        "dns_top": (
            f"_time:{win_h}h stream:adguard domain:* | stats by (domain) count() as hits | sort by (hits) desc",
            25,
        ),
        "dns_blocked": (
            f"_time:{win_h}h stream:adguard blocked:true domain:* | stats by (device, domain) count() as hits | sort by (hits) desc",
            25,
        ),
        "dns_blocked_dev": (
            f"_time:{win_h}h stream:adguard blocked:true | stats by (device) count() as hits | sort by (hits) desc",
            15,
        ),
        "s0_scans": (
            f"_time:{win_h}h stream:zeek-conn conn_state:S0 | stats by (id.orig_h, id.resp_h, id.resp_p) count() as attempts | sort by (attempts) desc",
            20,
        ),
        "alerts": (f"_time:{win_h}h stream:net-alerts", 60),
        "weird": (f"_time:{win_h}h stream:in(zeek-weird, zeek-notice)", 30),
        "health_hist": ("_time:2h stream:sensor-health", 60),
        "pixel_kinds": (f"_time:{win_h}h stream:pixel-telemetry | stats by (kind) count() as events | sort by (events) desc", 15),
        "pixel_recent": (f"_time:{win_h}h stream:pixel-telemetry", 40),
        "pixel_thermal": ("_time:24h stream:pixel-telemetry kind:health_thermal", 1),
        "pixel_rf": ("_time:24h stream:pixel-telemetry kind:rf_samples", 1),
        "pixel_net": ("_time:24h stream:pixel-telemetry kind:net_wifi_lan", 1),
        "pixel_anomalies": (f"_time:{win_h}h stream:pixel-telemetry kind:anomalies", 15),
    }

    answered, silent = threading.Event(), threading.Event()

    def _ask(fn: Any, *fn_args: Any) -> Tuple[bool, Any, str]:
        """Skip what is still queued once a request ran into its timeout and nothing at all has answered."""
        if silent.is_set() and not answered.is_set():
            return False, None, "sensor offline"
        started = time.monotonic()
        res = fn(*fn_args)
        if res[0]:
            answered.set()
        elif time.monotonic() - started > 4.0:
            silent.set()
        return res

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        f_health = ex.submit(_ask, _http_get_json, f"{api_base}/health", 5.0) if api_base else None
        f_intel = ex.submit(_ask, _http_get_json, f"{api_base}/intel", 5.0) if api_base else None
        f_vl = {k: ex.submit(_ask, _vlogs_query, q, lim, 7.0, vlogs_base) for k, (q, lim) in vl_specs.items()}

        h_ok, h_data, h_err = f_health.result() if f_health else (False, None, "api_url not configured")
        i_ok, i_data, _i_err = f_intel.result() if f_intel else (False, None, "")
        vl_res = {k: fut.result() for k, fut in f_vl.items()}

    # Graceful fallback for older net-api builds without /intel
    intel_report: Dict[str, Any] = {}
    baseline_info: Dict[str, Any] = {}
    if i_ok and isinstance(i_data, dict):
        intel_report = i_data.get("intel") if isinstance(i_data.get("intel"), dict) else {}
        baseline_info = i_data.get("baseline") if isinstance(i_data.get("baseline"), dict) else {}
    elif h_ok and api_base:
        s_ok, s_data, _ = _http_get_json(f"{api_base}/summary?hours=1", 8.0)
        if s_ok and isinstance(s_data, dict) and isinstance(s_data.get("latest_intel"), dict):
            intel_report = s_data["latest_intel"]

    rtt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    vl_any_ok = any(ok for ok, _rows, _err in vl_res.values())
    online = bool(h_ok or vl_any_ok)
    if not online:
        snap_err = {
            "enabled": True,
            "online": False,
            "rtt_ms": rtt_ms,
            "error": h_err or "Sensor API and VictoriaLogs unreachable",
            "label": label,
            "tab_label": tab_label,
            "host": host,
            "ip": ip,
            "ctid": cfg.get("ctid"),
            "window_hours": win_h,
            "generated_at": core.utc_now_iso(),
            "urls": urls,
            "services": {},
            "summary": {"online": False},
        }
        with _LOCK:  # remembered like a good answer, or every poll waits for the timeouts again
            _SNAP_CACHE.update(ts=time.time(), hours=win_h, data=snap_err)
        return snap_err

    hd = h_data if isinstance(h_data, dict) else {}
    svcs_raw = hd.get("services") if isinstance(hd.get("services"), dict) else {}
    services: Dict[str, str] = {s: str(svcs_raw.get(s) or "unknown") for s in ALLOWED_SERVICES}
    core_up = sum(1 for s in CORE_SERVICES if services.get(s) == "active")
    mitm_active = services.get("net-mitmproxy") == "active"

    # Merge API URLs with config URLs (prefer config URLs if specified)
    api_urls = hd.get("urls") if isinstance(hd.get("urls"), dict) else {}
    merged_urls = dict(urls)
    for k in ("grafana", "ntopng", "victorialogs", "forensic_api", "mitmproxy_web"):
        if not merged_urls.get(k) and api_urls.get(k):
            merged_urls[k] = api_urls[k]
    if not merged_urls.get("vlogs_vmui") and api_urls.get("victorialogs"):
        merged_urls["vlogs_vmui"] = api_urls["victorialogs"]
    if isinstance(api_urls.get("grafana_dashboards"), dict):
        gd = dict(merged_urls.get("grafana_dashboards") or {})
        for dk, dv in api_urls["grafana_dashboards"].items():
            if dv:
                gd[dk] = dv
        merged_urls["grafana_dashboards"] = gd

    # Parse health history (reverse so oldest -> newest for sparklines)
    hhist_rows = vl_res["health_hist"][1] if vl_res["health_hist"][0] else []
    health_history: List[Dict[str, Any]] = []
    for r in reversed(hhist_rows):
        t_raw = str(r.get("_time") or "")
        health_history.append({
            "time": t_raw,
            "pps": round(_to_float(r.get("eth1_pps")), 1),
            "mbps": round(_to_float(r.get("eth1_mbps")), 3),
            "drops": _to_int(r.get("eth1_rx_drops")),
            "mem_mb": _to_int(r.get("mem_used_mb")),
            "pcap_mb": round(_to_float(r.get("pcap_mb")), 1),
            "pcap_files": _to_int(r.get("pcap_files")),
        })

    # Live SPAN rates (compute delta from previous poll, fallback to latest sensor-health sample)
    span_raw = hd.get("eth1_span") if isinstance(hd.get("eth1_span"), dict) else {}
    rx_pkts = _to_int(span_raw.get("rx_packets"))
    rx_bytes = _to_int(span_raw.get("rx_bytes"))
    rx_drops = _to_int(span_raw.get("rx_dropped"))
    live_pps = health_history[-1]["pps"] if health_history else 0.0
    live_mbps = health_history[-1]["mbps"] if health_history else 0.0
    with _LOCK:
        prev_ts = float(_PREV_SPAN["ts"])
        if prev_ts > 0 and rx_pkts >= _PREV_SPAN["rx_pkts"] and (now - prev_ts) >= 2.0:
            dt = now - prev_ts
            live_pps = round((rx_pkts - _PREV_SPAN["rx_pkts"]) / dt, 1)
            live_mbps = round((rx_bytes - _PREV_SPAN["rx_bytes"]) * 8.0 / (dt * 1_000_000.0), 3)
        if rx_pkts > 0:
            _PREV_SPAN["ts"] = now
            _PREV_SPAN["rx_pkts"] = rx_pkts
            _PREV_SPAN["rx_bytes"] = rx_bytes

    eth1_span = {
        "src_iface": str(cfg.get("span_src_iface") or "tap100i1"),
        "dst_iface": str(cfg.get("span_dst_iface") or "veth104i1"),
        "rx_packets": rx_pkts,
        "rx_bytes": rx_bytes,
        "rx_dropped": rx_drops,
        "pps": live_pps,
        "mbps": live_mbps,
    }

    pcap_raw = hd.get("pcap_ring") if isinstance(hd.get("pcap_ring"), dict) else {}
    pcap_mb = round(_to_float(pcap_raw.get("size_mb")), 2)
    pcap_gb = round(pcap_mb / 1024.0, 2)
    pcap_cap_gb = max(1, _to_int(pcap_raw.get("cap_gb") or cfg.get("pcap_cap_gb"), 80))
    pcap_ring = {
        "files": _to_int(pcap_raw.get("files")),
        "size_mb": pcap_mb,
        "size_gb": pcap_gb,
        "cap_gb": pcap_cap_gb,
        "use_pct": round(min(100.0, (pcap_gb / pcap_cap_gb) * 100.0), 1),
        "retention_hours": round(_to_float(pcap_raw.get("retention_hours")), 2),
        "slices": pcap_raw.get("slices") if isinstance(pcap_raw.get("slices"), list) else [],
    }

    res_raw = hd.get("resources") if isinstance(hd.get("resources"), dict) else {}
    mem_used = _to_int(res_raw.get("mem_used_mb"))
    mem_tot = _to_int(res_raw.get("mem_total_mb"))
    resources = {
        "mem_used_mb": mem_used,
        "mem_total_mb": mem_tot,
        "mem_pct": round((mem_used / mem_tot) * 100.0, 1) if mem_tot > 0 else 0.0,
        "data_ssd_free_gb": round(_to_float(res_raw.get("data_ssd_free_gb")), 1),
        "uptime_s": round(_to_float(hd.get("uptime_s")), 1),
        "loadavg": hd.get("loadavg") if isinstance(hd.get("loadavg"), list) else [],
    }

    # Streams inventory
    streams_list = [
        {"stream": str(r.get("stream") or ""), "events": _to_int(r.get("events"))}
        for r in (vl_res["streams"][1] if vl_res["streams"][0] else [])
        if r.get("stream")
    ]
    streams_map = {s["stream"]: s["events"] for s in streams_list}
    total_events = sum(s["events"] for s in streams_list)

    # JA4 -> top sample SNIs lookup
    ja4_sni_map: Dict[str, List[str]] = {}
    for r in (vl_res["ja4_sni"][1] if vl_res["ja4_sni"][0] else []):
        j = str(r.get("ja4") or "")
        sni = str(r.get("server_name") or "")
        if j and sni:
            lst = ja4_sni_map.setdefault(j, [])
            if sni not in lst and len(lst) < 3:
                lst.append(sni)

    top_devices = []
    for r in (vl_res["devices"][1] if vl_res["devices"][0] else []):
        dip = str(r.get("id.orig_h") or "")
        if not dip:
            continue
        txb = _to_int(r.get("tx_bytes"))
        rxb = _to_int(r.get("rx_bytes"))
        top_devices.append({
            "ip": dip,
            "device": _friendly_device(dip, known),
            "flows": _to_int(r.get("flows")),
            "tx_bytes": txb,
            "rx_bytes": rxb,
            "tx_mb": round(txb / 1048576.0, 2),
            "rx_mb": round(rxb / 1048576.0, 2),
        })

    top_services = [
        {
            "service": str(r.get("service") or r.get("proto") or "other"),
            "proto": str(r.get("proto") or ""),
            "flows": _to_int(r.get("flows")),
        }
        for r in (vl_res["services"][1] if vl_res["services"][0] else [])
    ]

    top_snis = [
        {"sni": str(r.get("server_name") or ""), "hits": _to_int(r.get("hits"))}
        for r in (vl_res["snis"][1] if vl_res["snis"][0] else [])
        if r.get("server_name")
    ]

    top_ja4 = [
        {
            "ja4": str(r.get("ja4") or ""),
            "ip": str(r.get("id.orig_h") or ""),
            "device": _friendly_device(str(r.get("id.orig_h") or ""), known),
            "hits": _to_int(r.get("hits")),
            "sample_snis": ja4_sni_map.get(str(r.get("ja4") or ""), []),
        }
        for r in (vl_res["ja4"][1] if vl_res["ja4"][0] else [])
        if r.get("ja4")
    ]

    top_ja4ssh = [
        {
            "ja4ssh": str(r.get("ja4ssh") or ""),
            "src_ip": str(r.get("id.orig_h") or ""),
            "src_device": _friendly_device(str(r.get("id.orig_h") or ""), known),
            "dst_ip": str(r.get("id.resp_h") or ""),
            "dst_device": _friendly_device(str(r.get("id.resp_h") or ""), known),
            "hits": _to_int(r.get("hits")),
        }
        for r in (vl_res["ja4ssh"][1] if vl_res["ja4ssh"][0] else [])
        if r.get("ja4ssh")
    ]

    top_dns_domains = [
        {"domain": str(r.get("domain") or ""), "hits": _to_int(r.get("hits"))}
        for r in (vl_res["dns_top"][1] if vl_res["dns_top"][0] else [])
        if r.get("domain")
    ]

    top_blocked_domains = [
        {
            "device": str(r.get("device") or ""),
            "domain": str(r.get("domain") or ""),
            "hits": _to_int(r.get("hits")),
        }
        for r in (vl_res["dns_blocked"][1] if vl_res["dns_blocked"][0] else [])
        if r.get("domain")
    ]

    blocked_by_device = [
        {"device": str(r.get("device") or "unknown"), "hits": _to_int(r.get("hits"))}
        for r in (vl_res["dns_blocked_dev"][1] if vl_res["dns_blocked_dev"][0] else [])
    ]

    top_s0_attempts = [
        {
            "src_ip": str(r.get("id.orig_h") or ""),
            "src_device": _friendly_device(str(r.get("id.orig_h") or ""), known),
            "dst_ip": str(r.get("id.resp_h") or ""),
            "dst_device": _friendly_device(str(r.get("id.resp_h") or ""), known),
            "dport": str(r.get("id.resp_p") or ""),
            "attempts": _to_int(r.get("attempts")),
        }
        for r in (vl_res["s0_scans"][1] if vl_res["s0_scans"][0] else [])
    ]

    recent_alerts = [
        {
            "time": str(r.get("_time") or ""),
            "severity": str(r.get("severity") or "INFO"),
            "detector": str(r.get("detector") or "alert"),
            "device": str(r.get("device") or ""),
            "target": str(r.get("target") or ""),
            "beacon_score": _to_float(r.get("beacon_score")) if r.get("beacon_score") is not None else None,
            "count": _to_int(r.get("count")) if r.get("count") is not None else None,
            "msg": str(r.get("_msg") or ""),
        }
        for r in (vl_res["alerts"][1] if vl_res["alerts"][0] else [])
    ]

    recent_weird = [
        {
            "time": str(r.get("_time") or ""),
            "stream": str(r.get("stream") or ""),
            "name": str(r.get("name") or r.get("note") or ""),
            "src_ip": str(r.get("id.orig_h") or ""),
            "src_device": _friendly_device(str(r.get("id.orig_h") or ""), known),
            "dst_ip": str(r.get("id.resp_h") or ""),
            "dport": str(r.get("id.resp_p") or ""),
            "msg": str(r.get("_msg") or r.get("msg") or ""),
        }
        for r in (vl_res["weird"][1] if vl_res["weird"][0] else [])
    ]

    # Pixel / Mobile Edge Telemetry Fusion (all thermals in °F!)
    px_breakdown = {
        str(r.get("kind") or "event"): _to_int(r.get("events"))
        for r in (vl_res["pixel_kinds"][1] if vl_res["pixel_kinds"][0] else [])
        if r.get("kind")
    }
    px_therm_row = (vl_res["pixel_thermal"][1] or [{}])[0] if vl_res["pixel_thermal"][0] else {}
    px_rf_row = (vl_res["pixel_rf"][1] or [{}])[0] if vl_res["pixel_rf"][0] else {}
    px_net_row = (vl_res["pixel_net"][1] or [{}])[0] if vl_res["pixel_net"][0] else {}
    px_anoms = [
        {
            "time": str(r.get("_time") or ""),
            "severity": str(r.get("severity") or "WARN"),
            "category": str(r.get("category") or ""),
            "title": str(r.get("title") or ""),
            "msg": str(r.get("_msg") or ""),
        }
        for r in (vl_res["pixel_anomalies"][1] if vl_res["pixel_anomalies"][0] else [])
    ]
    px_recent = [
        {
            "time": str(r.get("_time") or ""),
            "kind": str(r.get("kind") or ""),
            "peer": str(r.get("peer") or ""),
            "msg": str(r.get("_msg") or ""),
        }
        for r in (vl_res["pixel_recent"][1] if vl_res["pixel_recent"][0] else [])
    ]
    pixel_fusion = {
        "peer_label": str(cfg.get("pixel_peer_label") or "Mobile Edge"),
        "total_events": sum(px_breakdown.values()),
        "breakdown": px_breakdown,
        "latest_thermal": {
            "time": str(px_therm_row.get("_time") or ""),
            "skin_f": round(_to_float(px_therm_row.get("skin_f")), 1) if px_therm_row.get("skin_f") is not None else None,
            "soc_f": round(_to_float(px_therm_row.get("soc_f")), 1) if px_therm_row.get("soc_f") is not None else None,
            "rfpa_f": round(_to_float(px_therm_row.get("rfpa_f")), 1) if px_therm_row.get("rfpa_f") is not None else None,
            "batt_f": round(_to_float(px_therm_row.get("batt_f")), 1) if px_therm_row.get("batt_f") is not None else None,
            "batt_pct": _to_int(px_therm_row.get("batt_pct")) if px_therm_row.get("batt_pct") is not None else None,
            "plugged": str(px_therm_row.get("plugged") or "") == "1",
            "mem_avail_mb": _to_int(px_therm_row.get("mem_avail_mb")) if px_therm_row.get("mem_avail_mb") is not None else None,
        } if px_therm_row else {},
        "latest_rf": {
            "time": str(px_rf_row.get("_time") or ""),
            "rat": str(px_rf_row.get("rat") or ""),
            "band": str(px_rf_row.get("band") or ""),
            "rsrp": _to_int(px_rf_row.get("rsrp")) if px_rf_row.get("rsrp") is not None else None,
            "rsrq": _to_int(px_rf_row.get("rsrq")) if px_rf_row.get("rsrq") is not None else None,
            "pci": str(px_rf_row.get("pci") or ""),
            "vonr": str(px_rf_row.get("vonr") or "") == "1",
            "iwlan": str(px_rf_row.get("iwlan") or "") == "1",
        } if px_rf_row else {},
        "latest_net": {
            "time": str(px_net_row.get("_time") or ""),
            "msg": str(px_net_row.get("_msg") or ""),
        } if px_net_row else {},
        "recent_anomalies": px_anoms,
        "recent_events": px_recent[:30],
    }

    # Baseline & IOC counts (merge /health baseline with /intel)
    hd_base = hd.get("baseline") if isinstance(hd.get("baseline"), dict) else {}
    baseline = {
        "domains": _to_int(hd_base.get("domains") or baseline_info.get("domains")),
        "ja4s": _to_int(hd_base.get("ja4s") or baseline_info.get("ja4s")),
        "warmed_up": bool(hd_base.get("warmed_up", intel_report.get("warmed_up", False))),
        "ioc_ips": _to_int(hd_base.get("ioc_ips") or (intel_report.get("ioc_feeds") or {}).get("ips")),
        "ioc_cidrs": _to_int(hd_base.get("ioc_cidrs") or (intel_report.get("ioc_feeds") or {}).get("cidrs")),
        "ioc_last_refresh": str(hd_base.get("ioc_last_refresh") or baseline_info.get("ioc_last_refresh") or ""),
    }

    intel_counts = intel_report.get("counts") if isinstance(intel_report.get("counts"), dict) else {}
    ioc_hits = intel_report.get("ioc_hits") if isinstance(intel_report.get("ioc_hits"), list) else []
    top_beacons = intel_report.get("top_beacons") if isinstance(intel_report.get("top_beacons"), list) else []
    exfil_cands = intel_report.get("exfil_candidates") if isinstance(intel_report.get("exfil_candidates"), list) else []
    fs_domains = intel_report.get("first_seen_domains") if isinstance(intel_report.get("first_seen_domains"), list) else []
    fs_ja4s = intel_report.get("first_seen_ja4s") if isinstance(intel_report.get("first_seen_ja4s"), list) else []
    top_direct_ip = intel_report.get("top_direct_ip") if isinstance(intel_report.get("top_direct_ip"), list) else []

    # Synthetic baseline listeners for All Running tab
    bind_ip = ip or str(hd.get("ip") or host)
    sensor_listeners = [
        {"node": "sensor", "proto": "TCP", "bind": bind_ip, "port": 3000, "process": "grafana-server", "expected": True, "expected_label": "Grafana OSS"},
        {"node": "sensor", "proto": "TCP", "bind": bind_ip, "port": 3001, "process": "ntopng", "expected": True, "expected_label": "ntopng + nDPI"},
        {"node": "sensor", "proto": "TCP", "bind": bind_ip, "port": 9428, "process": "victoria-logs-prod", "expected": True, "expected_label": "VictoriaLogs 90d Lake"},
        {"node": "sensor", "proto": "TCP", "bind": bind_ip, "port": 9440, "process": "net-api (python3)", "expected": True, "expected_label": "Forensic HTTP API"},
    ]
    if mitm_active:
        sensor_listeners.extend([
            {"node": "sensor", "proto": "TCP", "bind": bind_ip, "port": 8080, "process": "mitmweb (proxy)", "expected": False, "expected_label": "On-Demand TLS Lab Proxy"},
            {"node": "sensor", "proto": "TCP", "bind": bind_ip, "port": 8081, "process": "mitmweb (ui)", "expected": False, "expected_label": "On-Demand TLS Lab UI"},
        ])

    summary = {
        "online": True,
        "services_up": core_up,
        "services_total": len(CORE_SERVICES),
        "mitmproxy_active": mitm_active,
        "eth1_pps": live_pps,
        "eth1_mbps": live_mbps,
        "rx_packets": rx_pkts,
        "rx_bytes": rx_bytes,
        "rx_dropped": rx_drops,
        "pcap_files": pcap_ring["files"],
        "pcap_gb": pcap_gb,
        "pcap_cap_gb": pcap_cap_gb,
        "pcap_retention_hours": pcap_ring["retention_hours"],
        "mem_used_mb": mem_used,
        "mem_total_mb": mem_tot,
        "ssd_free_gb": resources["data_ssd_free_gb"],
        "total_events_window": total_events,
        "zeek_flows": streams_map.get("zeek-conn", 0),
        "tls_sessions": streams_map.get("zeek-ssl", 0),
        "dns_queries": streams_map.get("adguard", 0),
        "dns_blocked": sum(b["hits"] for b in blocked_by_device),
        "beacons_count": _to_int(intel_counts.get("beacons"), len(top_beacons)),
        "high_score_beacons": sum(1 for b in top_beacons if _to_float(b.get("score")) >= 0.7),
        "ioc_hits_count": _to_int(intel_counts.get("ioc_hits"), len(ioc_hits)),
        "exfil_count": _to_int(intel_counts.get("exfil_candidates"), len(exfil_cands)),
        "first_seen_domains_count": _to_int(intel_counts.get("first_seen_domains"), len(fs_domains)),
        "first_seen_ja4s_count": _to_int(intel_counts.get("first_seen_ja4s"), len(fs_ja4s)),
        "alerts_count": streams_map.get("net-alerts", len(recent_alerts)),
        "pixel_events_count": pixel_fusion["total_events"],
    }

    snap: Dict[str, Any] = {
        "enabled": True,
        "online": True,
        "rtt_ms": rtt_ms,
        "generated_at": core.utc_now_iso(),
        "label": label,
        "tab_label": tab_label,
        "host": str(hd.get("host") or host),
        "ip": bind_ip,
        "ctid": cfg.get("ctid"),
        "window_hours": win_h,
        "retention_days": _to_int(cfg.get("retention_days"), 90),
        "services": services,
        "intel_timer": hd.get("intel_timer") if isinstance(hd.get("intel_timer"), dict) else {},
        "zeek_logs": hd.get("zeek_logs") if isinstance(hd.get("zeek_logs"), dict) else {},
        "baseline": baseline,
        "eth1_span": eth1_span,
        "pcap_ring": pcap_ring,
        "resources": resources,
        "urls": merged_urls,
        "streams": streams_list,
        "health_history": health_history,
        "analytics": {
            "top_devices": top_devices,
            "top_services": top_services,
            "top_tls_snis": top_snis,
            "top_ja4": top_ja4,
            "top_ja4ssh": top_ja4ssh,
            "top_dns_domains": top_dns_domains,
            "top_blocked_domains": top_blocked_domains,
            "blocked_by_device": blocked_by_device,
            "top_s0_attempts": top_s0_attempts,
        },
        "intel": {
            "generated_at": str(intel_report.get("generated_at") or ""),
            "window_hours": _to_int(intel_report.get("window_hours"), 1),
            "warmed_up": baseline["warmed_up"],
            "counts": intel_counts,
            "ioc_feeds": {
                "ips": baseline["ioc_ips"],
                "cidrs": baseline["ioc_cidrs"],
                "last_refresh": baseline["ioc_last_refresh"],
            },
            "top_beacons": top_beacons,
            "ioc_hits": ioc_hits,
            "exfil_candidates": exfil_cands,
            "first_seen_domains": fs_domains,
            "first_seen_ja4s": fs_ja4s,
            "top_direct_ip": top_direct_ip,
        },
        "recent_alerts": recent_alerts,
        "recent_weird": recent_weird,
        "pixel_fusion": pixel_fusion,
        "listeners": sensor_listeners,
        "summary": summary,
    }

    with _LOCK:
        _SNAP_CACHE["ts"] = time.time()
        _SNAP_CACHE["hours"] = win_h
        _SNAP_CACHE["data"] = snap
    return snap


# ---------------------------------------------------------------------------
# Forensic Dossier, Time-Machine PCAP & LogsQL Workbench
# ---------------------------------------------------------------------------
def get_device_dossier(device: str, hours: int = 24) -> Dict[str, Any]:
    if not is_enabled():
        return {"ok": False, "error": "net_sensor is disabled in ~/.config/homelab/config.json"}
    q = str(device or "").strip()
    if not q or not SAFE_DEVICE_RE.match(q):
        return {"ok": False, "error": "Provide a valid device name or IP address"}
    win_h = max(1, min(168, _to_int(hours, 24)))
    urls = _resolve_urls()
    known = hcfg.get_known_devices()

    # Resolve all matching LAN + Tailscale IPs for this device name
    q_low = q.lower()
    matched_ips: List[str] = []
    for ip_k, meta in known.items():
        nm = str(meta.get("name") or "").lower()
        if q_low == ip_k.lower() or q_low in nm or nm.replace(" (ts)", "") == q_low:
            if ip_k not in matched_ips:
                matched_ips.append(ip_k)
    if not matched_ips:
        matched_ips = [q]

    # Parallel: call /device API AND fast VictoriaLogs stats so counts are exact even over >15k flows
    ip_clause = " OR ".join(f'"{ip_x}"' for ip_x in matched_ips)
    vlogs_base = urls["vlogs"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        f_api = (
            ex.submit(
                _http_get_json,
                f"{urls['api']}/device?{urllib.parse.urlencode({'q': q, 'hours': str(win_h)})}",
                12.0,
            )
            if urls["api"]
            else None
        )
        f_conn_tot = ex.submit(
            _vlogs_query,
            f"_time:{win_h}h stream:zeek-conn id.orig_h:({ip_clause}) | stats count() as flows, sum(orig_bytes) as tx_bytes, sum(resp_bytes) as rx_bytes",
            5,
            8.0,
            vlogs_base,
        )
        f_dst = ex.submit(
            _vlogs_query,
            f"_time:{win_h}h stream:zeek-conn id.orig_h:({ip_clause}) | stats by (id.resp_h, id.resp_p, service) count() as flows, sum(orig_bytes) as tx_bytes, sum(resp_bytes) as rx_bytes | sort by (flows) desc",
            25,
            8.0,
            vlogs_base,
        )
        f_sni = ex.submit(
            _vlogs_query,
            f"_time:{win_h}h stream:zeek-ssl id.orig_h:({ip_clause}) server_name:* | stats by (server_name) count() as hits | sort by (hits) desc",
            25,
            8.0,
            vlogs_base,
        )
        f_ja4 = ex.submit(
            _vlogs_query,
            f"_time:{win_h}h stream:zeek-ssl id.orig_h:({ip_clause}) ja4:* | stats by (ja4) count() as hits | sort by (hits) desc",
            15,
            8.0,
            vlogs_base,
        )
        f_dns = ex.submit(
            _vlogs_query,
            f"_time:{win_h}h stream:adguard client_ip:({ip_clause}) domain:* | stats by (domain, blocked) count() as hits | sort by (hits) desc",
            40,
            8.0,
            vlogs_base,
        )
        f_alerts = ex.submit(
            _vlogs_query,
            f'_time:{win_h}h stream:net-alerts device:"{q}"',
            25,
            8.0,
            vlogs_base,
        )
        f_weird = ex.submit(
            _vlogs_query,
            f"_time:{win_h}h stream:in(zeek-weird, zeek-notice) id.orig_h:({ip_clause})",
            20,
            8.0,
            vlogs_base,
        )

        api_ok, api_data, api_err = f_api.result() if f_api else (False, None, "")
        ct_ok, ct_rows, _ = f_conn_tot.result()
        dst_ok, dst_rows, _ = f_dst.result()
        sni_ok, sni_rows, _ = f_sni.result()
        ja4_ok, ja4_rows, _ = f_ja4.result()
        dns_ok, dns_rows, _ = f_dns.result()
        al_ok, al_rows, _ = f_alerts.result()
        wd_ok, wd_rows, _ = f_weird.result()

    ad = api_data if (api_ok and isinstance(api_data, dict)) else {}
    # Merge API matched IPs if sensor knew additional Tailscale IPs
    for ip_x in (ad.get("matched_ips") or []):
        if ip_x not in matched_ips:
            matched_ips.append(ip_x)

    if not api_ok and not ct_ok and not dns_ok:
        return {"ok": False, "error": api_err or "Could not query sensor API or VictoriaLogs"}

    tot_row = ct_rows[0] if (ct_ok and ct_rows) else {}
    flows = _to_int(tot_row.get("flows"), _to_int(ad.get("flows")))
    tx_bytes = _to_int(tot_row.get("tx_bytes"))
    rx_bytes = _to_int(tot_row.get("rx_bytes"))
    tx_mb = round(tx_bytes / 1048576.0, 2) if tx_bytes else _to_float(ad.get("tx_mb"))
    rx_mb = round(rx_bytes / 1048576.0, 2) if rx_bytes else _to_float(ad.get("rx_mb"))

    top_domains: List[Dict[str, Any]] = []
    top_blocked: List[Dict[str, Any]] = []
    if dns_ok and dns_rows:
        for r in dns_rows:
            dom = str(r.get("domain") or "")
            hits = _to_int(r.get("hits"))
            blk = str(r.get("blocked") or "").lower() == "true"
            if dom:
                if blk:
                    top_blocked.append({"domain": dom, "hits": hits})
                else:
                    top_domains.append({"domain": dom, "hits": hits})
    else:
        top_domains = [{"domain": d[0], "hits": d[1]} for d in (ad.get("top_domains") or [])]
        top_blocked = [{"domain": d[0], "hits": d[1]} for d in (ad.get("top_blocked") or [])]

    top_snis = (
        [{"sni": str(r.get("server_name") or ""), "hits": _to_int(r.get("hits"))} for r in sni_rows if r.get("server_name")]
        if (sni_ok and sni_rows)
        else [{"sni": s[0], "hits": s[1]} for s in (ad.get("top_tls_snis") or [])]
    )
    top_ja4s = (
        [{"ja4": str(r.get("ja4") or ""), "hits": _to_int(r.get("hits"))} for r in ja4_rows if r.get("ja4")]
        if (ja4_ok and ja4_rows)
        else [{"ja4": j[0], "hits": j[1]} for j in (ad.get("top_ja4s") or [])]
    )
    top_destinations = [
        {
            "ip": str(r.get("id.resp_h") or ""),
            "name": _friendly_device(str(r.get("id.resp_h") or ""), known),
            "dport": str(r.get("id.resp_p") or ""),
            "service": str(r.get("service") or ""),
            "flows": _to_int(r.get("flows")),
            "tx_mb": round(_to_int(r.get("tx_bytes")) / 1048576.0, 2),
            "rx_mb": round(_to_int(r.get("rx_bytes")) / 1048576.0, 2),
        }
        for r in (dst_rows if dst_ok else [])
        if r.get("id.resp_h")
    ]
    if not top_destinations and ad.get("top_external_ips"):
        top_destinations = [
            {"ip": ip_v, "name": _friendly_device(ip_v, known), "dport": "", "service": "", "flows": cnt, "tx_mb": 0.0, "rx_mb": 0.0}
            for ip_v, cnt in ad["top_external_ips"]
        ]

    return {
        "ok": True,
        "query": q,
        "matched_ips": matched_ips,
        "window_hours": win_h,
        "flows": flows,
        "tx_mb": tx_mb,
        "rx_mb": rx_mb,
        "dns_total": _to_int(ad.get("dns_total"), sum(x["hits"] for x in top_domains) + sum(x["hits"] for x in top_blocked)),
        "dns_blocked": _to_int(ad.get("dns_blocked"), sum(x["hits"] for x in top_blocked)),
        "top_domains": top_domains[:25],
        "top_blocked": top_blocked[:25],
        "top_tls_snis": top_snis[:25],
        "top_ja4s": top_ja4s[:15],
        "top_destinations": top_destinations[:25],
        "recent_alerts": [
            {"time": str(r.get("_time") or ""), "severity": str(r.get("severity") or ""), "detector": str(r.get("detector") or ""), "target": str(r.get("target") or ""), "msg": str(r.get("_msg") or "")}
            for r in (al_rows if al_ok else [])
        ],
        "recent_weird": [
            {"time": str(r.get("_time") or ""), "name": str(r.get("name") or r.get("note") or ""), "dst_ip": str(r.get("id.resp_h") or ""), "msg": str(r.get("_msg") or "")}
            for r in (wd_rows if wd_ok else [])
        ],
    }


def extract_time_machine_pcap(
    minutes: int = 60,
    preset: str = "all",
    bpf_filter: str = "",
    device: str = "",
    limit: int = 80,
    save_pcap: bool = False,
) -> Dict[str, Any]:
    if not is_enabled():
        return {"ok": False, "error": "net_sensor is disabled in ~/.config/homelab/config.json"}

    mins = max(1, min(720, _to_int(minutes, 60)))
    lim = max(10, min(200, _to_int(limit, 80)))
    p_key = str(preset or "all").strip().lower()
    custom_bpf = str(bpf_filter or "").strip()
    dev_q = str(device or "").strip()

    # Build safe BPF expression
    parts: List[str] = []
    if dev_q:
        if not SAFE_DEVICE_RE.match(dev_q):
            return {"ok": False, "error": "Invalid device filter"}
        known = hcfg.get_known_devices()
        dev_ip = dev_q
        if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", dev_q):
            low = dev_q.lower()
            for ip_k, meta in known.items():
                if low == str(meta.get("name") or "").lower() or low in str(meta.get("name") or "").lower():
                    if not ip_k.startswith("100."):
                        dev_ip = ip_k
                        break
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", dev_ip):
            parts.append(f"host {dev_ip}")
        else:
            return {"ok": False, "error": f"Could not resolve device '{dev_q}' to an IPv4 address for BPF"}

    if custom_bpf:
        if not SAFE_BPF_RE.match(custom_bpf):
            return {"ok": False, "error": "BPF filter contains disallowed characters"}
        parts.append(f"({custom_bpf})" if parts else custom_bpf)
    elif p_key in PCAP_PRESETS:
        if p_key == "iot":
            iot_cidr = str(hcfg.get_network_cidrs().get("iot_cidr") or "").strip()
            if iot_cidr:
                parts.append(f"net {iot_cidr}")
        elif PCAP_PRESETS[p_key]:
            expr = PCAP_PRESETS[p_key]
            parts.append(f"({expr})" if parts else expr)

    final_bpf = " and ".join(parts)
    if final_bpf and not SAFE_BPF_RE.match(final_bpf):
        return {"ok": False, "error": "Constructed BPF expression failed validation"}

    t0 = time.perf_counter()
    saved_remote_path = ""
    raw_lines: List[str] = []
    parsed_packets: List[Dict[str, Any]] = []

    if save_pcap:
        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        saved_remote_path = f"/data/pcap/exports/extract_{ts_tag}.pcap"
        cmd_parts = [
            "mkdir -p /data/pcap/exports &&",
            "/usr/local/bin/pcap-extract",
            "--minutes", str(mins),
            "--limit", str(lim),
            "--out", shlex.quote(saved_remote_path),
        ]
        if final_bpf:
            cmd_parts += ["--bpf", shlex.quote(final_bpf)]
        ok, out, err, _rc = _sensor_exec(" ".join(cmd_parts), timeout=35.0)
        if not ok:
            return {"ok": False, "bpf_applied": final_bpf, "minutes": mins, "error": err or out or "pcap-extract failed"}
        raw_lines = [ln for ln in out.splitlines() if ln.strip() and not ln.startswith("Saved filtered PCAP")]
        parsed_packets = _parse_tshark_lines(raw_lines)
    else:
        urls = _resolve_urls()
        qs = urllib.parse.urlencode({"minutes": str(mins), "limit": str(lim), "bpf": final_bpf})
        ok, data, err = _http_get_json(f"{urls['api']}/pcap/inspect?{qs}", timeout=32.0)
        if not ok or not isinstance(data, dict) or data.get("ok") is False:
            return {
                "ok": False,
                "bpf_applied": final_bpf,
                "minutes": mins,
                "error": (data.get("error") if isinstance(data, dict) else None) or err or "PCAP inspect failed",
            }
        raw_lines = data.get("packets") if isinstance(data.get("packets"), list) else []
        if isinstance(data.get("parsed_packets"), list):
            parsed_packets = data["parsed_packets"]
        else:
            parsed_packets = _parse_tshark_lines(raw_lines)

    # Summarize decoded protocols, TLS SNIs, and DNS QNAMEs
    known = hcfg.get_known_devices()
    protos: Dict[str, int] = {}
    snis: Dict[str, int] = {}
    dns_q: Dict[str, int] = {}
    for p in parsed_packets:
        p["src_label"] = _friendly_device(p.get("src", ""), known)
        p["dst_label"] = _friendly_device(p.get("dst", ""), known)
        pr = str(p.get("proto") or "OTHER")
        protos[pr] = protos.get(pr, 0) + 1
        if p.get("tls_sni"):
            s = str(p["tls_sni"])
            snis[s] = snis.get(s, 0) + 1
        if p.get("dns_qname"):
            d = str(p["dns_qname"])
            dns_q[d] = dns_q.get(d, 0) + 1

    return {
        "ok": True,
        "source": "time_machine_ring",
        "minutes": mins,
        "limit": lim,
        "bpf_applied": final_bpf or "(all traffic)",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "count": len(parsed_packets),
        "saved_pcap_path": saved_remote_path or None,
        "summary": {
            "protocols": dict(sorted(protos.items(), key=lambda kv: -kv[1])[:12]),
            "tls_snis": [{"sni": k, "count": v} for k, v in sorted(snis.items(), key=lambda kv: -kv[1])[:15]],
            "dns_queries": [{"domain": k, "count": v} for k, v in sorted(dns_q.items(), key=lambda kv: -kv[1])[:15]],
        },
        "packets": parsed_packets,
    }


def query_logsql(
    query: str = "",
    preset: str = "",
    stream: str = "",
    hours: int = 6,
    limit: int = 100,
) -> Dict[str, Any]:
    if not is_enabled():
        return {"ok": False, "error": "net_sensor is disabled in ~/.config/homelab/config.json"}

    win_h = max(1, min(168, _to_int(hours, 6)))
    lim = max(10, min(500, _to_int(limit, 100)))
    q = str(query or "").strip()
    pr = str(preset or "").strip().lower()
    st = str(stream or "").strip()

    if not q and pr in LOGSQL_PRESETS:
        q = LOGSQL_PRESETS[pr]["query"]
    if not q and st:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", st):
            return {"ok": False, "error": "Invalid stream name"}
        q = f"stream:{st}"
    if not q:
        q = "stream:zeek-conn"

    # Prepend _time window if not explicitly specified in the LogsQL query
    if "_time:" not in q:
        q = f"_time:{win_h}h {q}"

    t0 = time.perf_counter()
    ok, rows, err = _vlogs_query(q, limit=lim, timeout=15.0)
    if not ok:
        return {"ok": False, "query": q, "error": err}

    return {
        "ok": True,
        "query": q,
        "window_hours": win_h,
        "limit": lim,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "count": len(rows),
        "rows": rows,
        "presets": {k: v["label"] for k, v in LOGSQL_PRESETS.items()},
    }


# ---------------------------------------------------------------------------
# Authenticated Controllability (Allowlisted & Confirmation-Gated)
# ---------------------------------------------------------------------------
def control_sensor(action: str, **kwargs: Any) -> Dict[str, Any]:
    if not is_enabled():
        return {"ok": False, "error": "net_sensor is disabled in ~/.config/homelab/config.json"}

    act = str(action or "").strip().lower()
    confirm = bool(kwargs.get("confirm", False))
    cfg = _ns_cfg()

    def _invalidate() -> None:
        with _LOCK:
            _SNAP_CACHE["ts"] = 0.0
            _SNAP_CACHE["data"] = None

    if act == "run_intel_now":
        hrs = max(1, min(24, _to_int(kwargs.get("hours"), 1)))
        ok, out, err, _rc = _sensor_exec(
            f"python3 /opt/net-sensor/net_intel_and_api.py --mode analyze --hours {hrs}",
            timeout=45.0,
        )
        _invalidate()
        counts = {}
        for ln in reversed(out.splitlines()):
            ln = ln.strip()
            if ln.startswith("{") and ln.endswith("}"):
                try:
                    counts = json.loads(ln)
                    break
                except Exception:
                    pass
        return {
            "ok": ok,
            "action": act,
            "hours": hrs,
            "counts": counts,
            "output": out.strip()[-600:],
            "error": err.strip() if not ok else "",
        }

    if act == "refresh_iocs":
        py_cmd = (
            "python3 -c \""
            "import sys; sys.path.insert(0, '/opt/net-sensor'); "
            "import net_intel_and_api as m; "
            "_, ic = m.init_dbs(); "
            "ic.execute(\\\"DELETE FROM meta WHERE k='last_refresh'\\\"); ic.commit(); "
            "import json; print(json.dumps(m.refresh_iocs_if_stale(ic))); ic.close()"
            "\""
        )
        ok, out, err, _rc = _sensor_exec(py_cmd, timeout=35.0)
        _invalidate()
        parsed = {}
        try:
            parsed = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        except Exception:
            pass
        return {"ok": ok, "action": act, "ioc_feeds": parsed, "output": out.strip(), "error": err.strip() if not ok else ""}

    if act == "mitmproxy_start":
        if not confirm:
            return {
                "ok": False,
                "action": act,
                "error": "Starting the on-demand TLS inspection lab (mitmweb :8080 / UI :8081) requires confirm=true.",
            }
        ok, out, err, _rc = _sensor_exec(
            "systemctl start net-mitmproxy.service && sleep 1 && systemctl is-active net-mitmproxy.service",
            timeout=15.0,
        )
        _invalidate()
        urls = _resolve_urls(cfg)
        return {
            "ok": ok and "active" in out,
            "action": act,
            "state": out.strip() or "unknown",
            "proxy": f"{cfg.get('ip') or 'net-sensor'}:8080",
            "web_url": urls["mitmproxy_web"],
            "warning": "Stop net-mitmproxy when finished inspecting HTTPS traffic!",
            "error": err.strip() if not ok else "",
        }

    if act == "mitmproxy_stop":
        ok, out, err, _rc = _sensor_exec(
            "systemctl stop net-mitmproxy.service && (systemctl is-active net-mitmproxy.service || true)",
            timeout=15.0,
        )
        _invalidate()
        return {"ok": ok, "action": act, "state": out.strip() or "inactive", "error": err.strip() if not ok else ""}

    if act == "service_action":
        svc = str(kwargs.get("service") or "").strip()
        op = str(kwargs.get("op") or "restart").strip().lower()
        if svc not in ALLOWED_SERVICES:
            return {"ok": False, "error": f"Service '{svc}' not in allowlist: {', '.join(ALLOWED_SERVICES)}"}
        if op not in ("start", "stop", "restart", "status"):
            return {"ok": False, "error": "op must be one of: start, stop, restart, status"}
        if op == "stop" and svc in CORE_SERVICES and not confirm:
            return {"ok": False, "error": f"Stopping core sensor service '{svc}' requires confirm=true."}
        if op == "status":
            ok, out, err, _rc = _sensor_exec(
                f"systemctl is-active {shlex.quote(svc)} || true; systemctl status {shlex.quote(svc)} --no-pager -n 12 || true",
                timeout=10.0,
            )
            return {"ok": True, "action": act, "service": svc, "op": op, "output": out.strip()[-1500:]}
        ok, out, err, _rc = _sensor_exec(
            f"systemctl {op} {shlex.quote(svc)} && sleep 1 && (systemctl is-active {shlex.quote(svc)} || true)",
            timeout=25.0,
        )
        _invalidate()
        return {
            "ok": ok,
            "action": act,
            "service": svc,
            "op": op,
            "state": out.strip().splitlines()[-1] if out.strip() else "unknown",
            "error": err.strip() if not ok else "",
        }

    if act in ("span_verify", "span_reapply"):
        src_if = str(cfg.get("span_src_iface") or "tap100i1").strip()
        dst_if = str(cfg.get("span_dst_iface") or "veth104i1").strip()
        span_script = str(cfg.get("span_script") or "/usr/local/sbin/net-sensor-span.sh").strip()
        if not re.fullmatch(r"[a-zA-Z0-9._-]{2,32}", src_if) or not re.fullmatch(r"[a-zA-Z0-9._-]{2,32}", dst_if):
            return {"ok": False, "error": "Invalid span_src_iface or span_dst_iface in config"}
        if not re.fullmatch(r"/[a-zA-Z0-9/_.-]{3,120}", span_script):
            return {"ok": False, "error": "Invalid span_script path in config"}
        if act == "span_reapply":
            cmd = (
                f"bash {shlex.quote(span_script)} && echo '---INGRESS---' && "
                f"tc filter show dev {shlex.quote(src_if)} ingress && echo '---EGRESS---' && "
                f"tc filter show dev {shlex.quote(src_if)} egress"
            )
        else:
            cmd = (
                f"echo '---INGRESS---' && tc filter show dev {shlex.quote(src_if)} ingress && "
                f"echo '---EGRESS---' && tc filter show dev {shlex.quote(src_if)} egress && "
                f"echo '---TIMER---' && (systemctl is-active net-sensor-span.timer || true)"
            )
        ok, out, err, _rc = _pve_host_exec(cmd, timeout=15.0)
        ingress_ok = f"to device {dst_if}" in (out.split("---EGRESS---")[0] if "---EGRESS---" in out else out)
        egress_ok = f"to device {dst_if}" in (out.split("---EGRESS---")[1] if "---EGRESS---" in out else "")
        _invalidate()
        return {
            "ok": ok,
            "action": act,
            "src_iface": src_if,
            "dst_iface": dst_if,
            "ingress_mirrored": ingress_ok,
            "egress_mirrored": egress_ok,
            "span_healthy": bool(ingress_ok and egress_ok),
            "output": out.strip()[-1500:],
            "error": err.strip() if not ok else "",
        }

    if act == "pcap_prune":
        if not confirm:
            return {"ok": False, "action": act, "error": "Pruning archived PCAP ring slices requires confirm=true."}
        target_gb = max(1, min(200, _to_int(kwargs.get("target_gb"), 20)))
        script = (
            f"MAX=$(( {target_gb} * 1024 * 1024 * 1024 )); REMOVED=0; "
            "while true; do "
            "CUR=$(du -sb /data/pcap 2>/dev/null | awk '{print $1}'); "
            "[ -z \"$CUR\" ] || [ \"$CUR\" -le \"$MAX\" ] && break; "
            "OLDEST=$(ls -1t /data/pcap/*.pcap* 2>/dev/null | tail -n +2 | tail -n 1 || true); "
            "[ -z \"$OLDEST\" ] && break; "
            "rm -f \"$OLDEST\"; REMOVED=$((REMOVED+1)); "
            "done; "
            "echo \"REMOVED=$REMOVED SIZE_MB=$(du -sm /data/pcap | awk '{print $1}')\""
        )
        ok, out, err, _rc = _sensor_exec(script, timeout=20.0)
        _invalidate()
        return {"ok": ok, "action": act, "target_gb": target_gb, "output": out.strip(), "error": err.strip() if not ok else ""}

    if act == "sync_devices":
        known = hcfg.get_known_devices()
        mapping = {ip_k: str(meta.get("name") or ip_k) for ip_k, meta in known.items() if ip_k and isinstance(meta, dict)}
        if not mapping:
            return {"ok": False, "action": act, "error": "No known_devices entries in ~/.config/homelab/config.json"}
        payload = json.dumps(mapping, indent=2, sort_keys=True) + "\n"
        cmd = (
            "mkdir -p /etc/net-sensor && "
            f"printf '%s' {shlex.quote(payload)} > /etc/net-sensor/devices.json && "
            "wc -l /etc/net-sensor/devices.json"
        )
        ok, out, err, _rc = _sensor_exec(cmd, timeout=15.0)
        _invalidate()
        return {"ok": ok, "action": act, "synced_count": len(mapping), "output": out.strip(), "error": err.strip() if not ok else ""}

    if act in ("zeek_status", "zeek_deploy"):
        if act == "zeek_status":
            script = (
                "/opt/zeek/bin/zeekctl status || true; "
                "echo '---CAPTURE_LOSS---'; tail -n 3 /data/zeek/logs/current/capture_loss.log 2>/dev/null || true; "
                "echo '---ZKG---'; /opt/zeek/bin/zkg list installed 2>/dev/null || true"
            )
            ok, out, err, _rc = _sensor_exec(script, timeout=15.0)
            return {"ok": ok, "action": act, "output": out.strip()[-2000:], "error": err.strip() if not ok else ""}
        ok, out, err, _rc = _sensor_exec("/opt/zeek/bin/zeekctl deploy && /opt/zeek/bin/zeekctl status", timeout=35.0)
        _invalidate()
        return {"ok": ok, "action": act, "output": out.strip()[-2000:], "error": err.strip() if not ok else ""}

    return {
        "ok": False,
        "error": (
            f"Unknown netops_sensor_control action '{action}'. Valid: run_intel_now, refresh_iocs, "
            "mitmproxy_start, mitmproxy_stop, service_action, span_verify, span_reapply, pcap_prune, "
            "sync_devices, zeek_status, zeek_deploy"
        ),
    }


def format_sensor_summary_line(snap: Dict[str, Any]) -> str:
    if not snap or not snap.get("enabled"):
        return ""
    lbl = snap.get("label") or "Deep Analytics Sensor"
    if not snap.get("online"):
        return f"- {lbl} ({snap.get('ip') or snap.get('host')}): DOWN ({snap.get('error') or 'unreachable'})"
    s = snap.get("summary") or {}
    mitm = " · MITMPROXY ACTIVE!" if s.get("mitmproxy_active") else ""
    return (
        f"- {lbl} ({snap.get('ip')}): UP ({s.get('services_up')}/{s.get('services_total')} core svcs{mitm}) | "
        f"SPAN {s.get('eth1_pps', 0)} pps / {s.get('eth1_mbps', 0)} Mbps ({s.get('rx_dropped', 0)} drops, "
        f"{s.get('rx_packets', 0):,} pkts) | PCAP Ring {s.get('pcap_gb', 0)}/{s.get('pcap_cap_gb', 80)} GB "
        f"({s.get('pcap_retention_hours', 0)}h, {s.get('pcap_files', 0)} slices) | "
        f"Lake {s.get('total_events_window', 0):,} events/{snap.get('window_hours', 24)}h | "
        f"Beacons {s.get('beacons_count', 0)}, IOC hits {s.get('ioc_hits_count', 0)}, "
        f"First-Seen {s.get('first_seen_domains_count', 0)} dom / {s.get('first_seen_ja4s_count', 0)} JA4+"
    )


# ---------------------------------------------------------------------------
# MCP Tool Definitions & Router
# ---------------------------------------------------------------------------
MODEL_AND_APP = {"ui": {"visibility": ["model", "app"]}}
APP_ONLY = {"ui": {"visibility": ["app"]}}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "netops_sensor_status",
        "description": (
            "Return live operational metrics and deep network analytics from your configured passive SPAN sensor "
            "(Zeek LTS + FoxIO JA4+, ntopng + nDPI, VictoriaLogs 90-day lake, Grafana OSS, rolling 80GB zstd "
            "Time-Machine PCAP ring buffer, RITA-style beaconing / Abuse.ch Feodo + Spamhaus DROP IOCs / "
            "first-seen domains & JA4+ / exfil candidates, and unified mobile telemetry fusion)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "minimum": 1, "maximum": 168, "default": 24, "description": "Analytics aggregation window in hours (1-168, default 24)."},
                "force": {"type": "boolean", "default": False, "description": "Bypass 12s cache and probe live."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_sensor_snapshot",
        "description": "App-only fast live refresh for the Deep Analytics tab in Homelab.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "minimum": 1, "maximum": 168, "default": 24},
                "force": {"type": "boolean", "default": False},
            },
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "netops_sensor_device",
        "description": (
            "Pull a complete 360-degree forensic dossier for any LAN or Tailscale device from the passive analytics "
            "sensor: merged LAN + Tailscale IPs, total Zeek flows, TX/RX MB, AdGuard DNS totals & blocked trackers, "
            "top TLS SNIs, top FoxIO JA4+ client fingerprints, top destinations, and device-specific alerts/weird events."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "device": {"type": "string", "description": "Device friendly name or IP (e.g. 'workstation', 'android-phone', '192.168.1.12')."},
                "hours": {"type": "integer", "minimum": 1, "maximum": 168, "default": 24},
            },
            "required": ["device"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_sensor_pcap",
        "description": (
            "Retroactively extract and dissect full packets from the sensor's rolling zstd Time-Machine PCAP ring "
            "buffer (/data/pcap, up to 12 hours lookback) by BPF expression, preset, or device name — returning "
            "decoded tshark packets (TLS SNI, DNS QNAME, protocol, info) with optional filtered .pcap export."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "minimum": 1, "maximum": 720, "default": 60, "description": "Retroactive lookback window in minutes (1-720)."},
                "preset": {"type": "string", "enum": ["all", "tls_sni", "dns", "http", "quic", "ssh", "syn_scans", "iot", "tailscale"], "default": "all"},
                "bpf_filter": {"type": "string", "description": "Optional validated BPF filter expression (e.g. 'host 192.168.1.50 and port 443')."},
                "device": {"type": "string", "description": "Optional known device name or IPv4 address (automatically adds 'host <ip>')."},
                "limit": {"type": "integer", "minimum": 10, "maximum": 200, "default": 80},
                "save_pcap": {"type": "boolean", "default": False, "description": "Export merged filtered .pcap to /data/pcap/exports/ on SSD."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_sensor_query",
        "description": (
            "Execute a read-only VictoriaLogs LogsQL query across all passive network analytics streams "
            "(zeek-conn, zeek-ssl, zeek-dns, zeek-http, zeek-quic, zeek-ssh, zeek-ja4ssh, zeek-files, "
            "zeek-x509, zeek-weird, zeek-notice, adguard, net-alerts, pixel-telemetry, sensor-health)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Raw LogsQL query (e.g. 'stream:zeek-ssl ja4:* | limit 50')."},
                "preset": {
                    "type": "string",
                    "enum": list(LOGSQL_PRESETS.keys()),
                    "description": "Optional built-in forensic LogsQL preset when query is omitted.",
                },
                "stream": {"type": "string", "description": "Optional stream filter (e.g. 'zeek-conn', 'adguard', 'net-alerts')."},
                "hours": {"type": "integer", "minimum": 1, "maximum": 168, "default": 6},
                "limit": {"type": "integer", "minimum": 10, "maximum": 500, "default": 100},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_sensor_control",
        "description": (
            "Safe, allowlisted, confirmation-gated operational controls for the passive deep analytics sensor: "
            "trigger immediate beacon/IOC/first-seen analysis (`run_intel_now`), refresh Abuse.ch/Spamhaus IOC feeds "
            "(`refresh_iocs`), start/stop on-demand mitmproxy TLS lab (`mitmproxy_start`/`mitmproxy_stop`), manage "
            "allowlisted sensor systemd services (`service_action`), verify or re-attach Proxmox host tc SPAN mirror "
            "(`span_verify`/`span_reapply`), prune rolling PCAP slices (`pcap_prune`), sync known_devices inventory "
            "(`sync_devices`), or inspect/deploy Zeek (`zeek_status`/`zeek_deploy`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "run_intel_now",
                        "refresh_iocs",
                        "mitmproxy_start",
                        "mitmproxy_stop",
                        "service_action",
                        "span_verify",
                        "span_reapply",
                        "pcap_prune",
                        "sync_devices",
                        "zeek_status",
                        "zeek_deploy",
                    ],
                },
                "service": {"type": "string", "enum": list(ALLOWED_SERVICES), "description": "Target systemd service for service_action."},
                "op": {"type": "string", "enum": ["start", "stop", "restart", "status"], "default": "restart"},
                "hours": {"type": "integer", "minimum": 1, "maximum": 24, "default": 1},
                "target_gb": {"type": "integer", "minimum": 1, "maximum": 200, "default": 20},
                "confirm": {"type": "boolean", "default": False, "description": "Required true for mitmproxy_start, pcap_prune, or stopping core sensor services."},
            },
            "required": ["action"],
        },
        "_meta": MODEL_AND_APP,
    },
]

TOOL_NAMES = {t["name"] for t in TOOLS}


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name in ("netops_sensor_status", "netops_sensor_snapshot"):
        snap = collect_net_sensor(
            force=bool(args.get("force", False)),
            hours=args.get("hours"),
        )
        if name == "netops_sensor_snapshot":
            return {
                "content": [{"type": "text", "text": json.dumps({"ok": snap.get("online", False), "generated_at": snap.get("generated_at")})}],
                "structuredContent": snap,
            }
        line = format_sensor_summary_line(snap)
        # Keep model text compact while passing full rich payload in structuredContent
        compact = {
            "enabled": snap.get("enabled"),
            "online": snap.get("online"),
            "rtt_ms": snap.get("rtt_ms"),
            "window_hours": snap.get("window_hours"),
            "summary": snap.get("summary"),
            "services": snap.get("services"),
            "eth1_span": snap.get("eth1_span"),
            "pcap_ring": {k: v for k, v in (snap.get("pcap_ring") or {}).items() if k != "slices"},
            "resources": snap.get("resources"),
            "baseline": snap.get("baseline"),
            "streams": (snap.get("streams") or [])[:15],
            "top_devices": ((snap.get("analytics") or {}).get("top_devices") or [])[:10],
            "top_beacons": ((snap.get("intel") or {}).get("top_beacons") or [])[:10],
            "ioc_hits": (snap.get("intel") or {}).get("ioc_hits") or [],
            "exfil_candidates": (snap.get("intel") or {}).get("exfil_candidates") or [],
            "top_s0_attempts": ((snap.get("analytics") or {}).get("top_s0_attempts") or [])[:8],
            "pixel_fusion": {
                "total_events": (snap.get("pixel_fusion") or {}).get("total_events"),
                "breakdown": (snap.get("pixel_fusion") or {}).get("breakdown"),
                "latest_thermal": (snap.get("pixel_fusion") or {}).get("latest_thermal"),
                "latest_rf": (snap.get("pixel_fusion") or {}).get("latest_rf"),
            },
            "urls": snap.get("urls"),
        }
        return {
            "content": [{"type": "text", "text": (line + "\n\n" if line else "") + json.dumps(compact, indent=2, ensure_ascii=False)}],
            "structuredContent": snap,
            "isError": bool(snap.get("enabled") and not snap.get("online")),
        }

    if name == "netops_sensor_device":
        res = get_device_dossier(
            device=str(args.get("device") or ""),
            hours=_to_int(args.get("hours"), 24),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "netops_sensor_pcap":
        res = extract_time_machine_pcap(
            minutes=_to_int(args.get("minutes"), 60),
            preset=str(args.get("preset") or "all"),
            bpf_filter=str(args.get("bpf_filter") or ""),
            device=str(args.get("device") or ""),
            limit=_to_int(args.get("limit"), 80),
            save_pcap=bool(args.get("save_pcap", False)),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "netops_sensor_query":
        res = query_logsql(
            query=str(args.get("query") or ""),
            preset=str(args.get("preset") or ""),
            stream=str(args.get("stream") or ""),
            hours=_to_int(args.get("hours"), 6),
            limit=_to_int(args.get("limit"), 100),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "netops_sensor_control":
        act = str(args.get("action") or "")
        res = control_sensor(act, **{k: v for k, v in args.items() if k != "action"})
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    raise ValueError(f"Unknown net_sensor tool: {name}")
