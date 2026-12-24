#!/usr/bin/env python3
"""
Homelab — Ubiquiti UniFi Switch & Cable Modem Telemetry/Configuration Engine (`unifi_switch_core.py` v2.6.0).

Pure Python 3.10+ stdlib (zero third-party dependencies). Integrates a Ubiquiti UniFi
managed switch (e.g. USW-Flex-2.5G-5 Router-on-a-Stick) via a local self-hosted UniFi
Network Server REST API plus optional direct read-only DOCSIS cable modem RF telemetry
(Hitron CODA/EN2251 JSON endpoints).

Architecture & Security Guarantees:
  - 100% config-driven (`unifi_switch` in `~/.config/homelab/config.json`) — zero personal
    IPs, hostnames, MACs, or credentials hardcoded in plugin source.
  - Credential resolution order: env vars (`UNIFI_USERNAME`/`UNIFI_PASSWORD`) ->
    owner-only creds file (`~/.config/homelab/unifi_creds.json`) -> 1Password `op-cached`
    / `op` CLI via `op_item_id`.
  - Safe mutations: protects active trunk/uplink ports from accidental lockout (requires
    `confirm=true` to disable an active uplink/trunk port, restart the switch, delete an
    in-use VLAN, or stop the UniFi controller LXC).
"""
from __future__ import annotations

import concurrent.futures
import http.cookiejar
import json
import os
import re
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import homelab_config as hcfg
import netops_core as core

_LOCK = threading.RLock()
_SNAP_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_SNAP_TTL = 8.0
_PORT_PREV: Dict[int, Tuple[float, int, int]] = {}
_IFACE_PREV: Dict[str, Tuple[float, int, int, int, int]] = {}

_AUTH_LOCK = threading.RLock()
_CLIENT_STATE: Dict[str, Any] = {"base_url": "", "cj": None, "logged_in_ts": 0.0}
# The dashboard sends three requests at once. After a failed login the others get the same answer for this long,
# instead of each waiting for a controller that is offline or trying a wrong password again.
_LOGIN_RETRY_S = 10.0

_SSL_UNVERIFIED = ssl.create_default_context()
_SSL_UNVERIFIED.check_hostname = False
_SSL_UNVERIFIED.verify_mode = ssl.CERT_NONE

_MAC_RE = re.compile(r"^[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}$")
_SAFE_IFACE_RE = re.compile(r"^[a-zA-Z0-9._-]{1,32}$")
_SAFE_IP_RE = re.compile(r"^[0-9a-fA-F:.]{3,45}$")

_COMMON_PORTS: Dict[int, str] = {
    22: "SSH",
    53: "DNS",
    67: "DHCP",
    68: "DHCP",
    80: "HTTP",
    123: "NTP",
    443: "HTTPS",
    500: "IKEv2",
    853: "DoT",
    993: "IMAPS",
    1935: "RTMP",
    3478: "STUN",
    4500: "IPsec",
    5222: "XMPP",
    5223: "APNs",
    5228: "FCM",
    5353: "mDNS",
    8080: "HTTP-Alt",
    8443: "HTTPS-Alt",
    41641: "Tailscale",
}

MODEL_AND_APP = {"ui": {"visibility": ["model", "app"]}}
APP_ONLY = {"ui": {"visibility": ["app"]}}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _us_cfg() -> Dict[str, Any]:
    return hcfg.get_unifi_switch_cfg()


def is_enabled() -> bool:
    return bool(_us_cfg().get("enabled", False))


def _resolve_creds(cfg: Optional[Dict[str, Any]] = None, force_refresh: bool = False) -> Tuple[str, str]:
    c = cfg if cfg is not None else _us_cfg()
    user_env = str(c.get("username_env") or "UNIFI_USERNAME").strip()
    pass_env = str(c.get("password_env") or "UNIFI_PASSWORD").strip()
    default_user = str(c.get("username") or "admin").strip()
    creds_path = hcfg.expand_path(str(c.get("creds_file") or "~/.config/homelab/unifi_creds.json"))
    op_id = str(c.get("op_item_id") or "").strip()
    try:
        loaded = core._load_service_creds(
            env_map={"username": user_env, "password": pass_env},
            cache_path=creds_path,
            op_item_id=op_id,
            keys=["username", "password"],
            required_keys=["password"],
            force_refresh=force_refresh,
        )
        return str(loaded.get("username") or default_user).strip(), str(loaded.get("password") or "").strip()
    except Exception:
        return default_user, ""


def _build_opener(cj: http.cookiejar.CookieJar, verify_tls: bool) -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context() if verify_tls else _SSL_UNVERIFIED
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        urllib.request.HTTPCookieProcessor(cj),
    )


def _unifi_request(
    path: str,
    data: Optional[Dict[str, Any]] = None,
    method: Optional[str] = None,
    timeout: float = 8.0,
    cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Any]:
    c = cfg if cfg is not None else _us_cfg()
    base = str(c.get("controller_url") or c.get("web_url") or "").strip().rstrip("/")
    if not base:
        return 0, {"error": "unifi_switch.controller_url not configured"}
    verify_tls = bool(c.get("verify_tls", False))

    def _raw_call(opener: urllib.request.OpenerDirector, cj: http.cookiejar.CookieJar, p: str, body_obj: Any, meth: Optional[str]) -> Tuple[int, Any]:
        csrf = next((ck.value for ck in cj if ck.name == "csrf_token"), None)
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if csrf:
            headers["X-Csrf-Token"] = csrf
        raw_body = json.dumps(body_obj).encode("utf-8") if body_obj is not None else None
        req = urllib.request.Request(
            base + p,
            data=raw_body,
            headers=headers,
            method=meth or ("POST" if body_obj is not None else "GET"),
        )
        try:
            with opener.open(req, timeout=timeout) as resp:
                txt = resp.read().decode("utf-8", errors="replace")
                try:
                    return resp.status, json.loads(txt) if txt else {}
                except json.JSONDecodeError:
                    return resp.status, txt
        except urllib.error.HTTPError as e:
            err_txt = ""
            try:
                err_txt = e.read().decode("utf-8", errors="replace")
                return e.code, json.loads(err_txt) if err_txt else {"error": str(e)}
            except Exception:
                return e.code, {"error": err_txt or str(e)}
        except Exception as exc:
            return 0, {"error": str(exc)}

    def _login(opener: urllib.request.OpenerDirector, cj: http.cookiejar.CookieJar, u: str, pw: str) -> Tuple[int, Any]:
        code, res = _raw_call(opener, cj, "/api/stat/sysinfo", None, "GET")
        if code:  # 0: nothing answered, so do not wait for the login as well
            code, res = _raw_call(opener, cj, "/api/login", {"username": u, "password": pw, "remember": True}, "POST")
        if code != 200:
            _CLIENT_STATE["login_failed"] = (base, time.monotonic(), code, res)
        return code, res

    with _AUTH_LOCK:
        need_login = (
            _CLIENT_STATE["cj"] is None
            or _CLIENT_STATE["base_url"] != base
            or (time.monotonic() - float(_CLIENT_STATE["logged_in_ts"] or 0.0)) > 900.0
        )
        if need_login:
            failed = _CLIENT_STATE.get("login_failed")
            if failed and failed[0] == base and time.monotonic() - failed[1] < _LOGIN_RETRY_S:
                return failed[2], {"error": f"UniFi login failed ({failed[2]})", "detail": failed[3]}
            cj = http.cookiejar.CookieJar()
            opener = _build_opener(cj, verify_tls)
            u, pw = _resolve_creds(c)
            if not pw:
                return 0, {"error": "Missing UniFi credentials (set UNIFI_PASSWORD, creds_file, or op_item_id)"}
            lc, lr = _login(opener, cj, u, pw)
            if lc != 200:
                return lc, {"error": f"UniFi login failed ({lc})", "detail": lr}
            _CLIENT_STATE["base_url"] = base
            _CLIENT_STATE["cj"] = cj
            _CLIENT_STATE["logged_in_ts"] = time.monotonic()

        cj = _CLIENT_STATE["cj"]
        opener = _build_opener(cj, verify_tls)
        code, res = _raw_call(opener, cj, path, data, method)
        if code in (401, 403):
            # Session expired -> re-authenticate once
            cj = http.cookiejar.CookieJar()
            opener = _build_opener(cj, verify_tls)
            u, pw = _resolve_creds(c)
            if not pw:
                return code, res
            lc, lr = _login(opener, cj, u, pw)
            if lc != 200:
                _CLIENT_STATE["cj"] = None
                return lc, {"error": f"UniFi re-login failed ({lc})", "detail": lr}
            _CLIENT_STATE["base_url"] = base
            _CLIENT_STATE["cj"] = cj
            _CLIENT_STATE["logged_in_ts"] = time.monotonic()
            code, res = _raw_call(opener, cj, path, data, method)
        return code, res


def _fetch_hitron_modem(mcfg: Dict[str, Any]) -> Dict[str, Any]:
    if not mcfg.get("enabled"):
        return {"enabled": False, "online": False}
    ip = str(mcfg.get("ip") or "192.168.100.1").strip()
    base = f"http://{ip}"
    t0 = time.monotonic()
    out: Dict[str, Any] = {
        "enabled": True,
        "online": False,
        "kind": str(mcfg.get("kind") or "hitron-docsis"),
        "label": str(mcfg.get("label") or "DOCSIS 3.1 Cable Modem"),
        "ip": ip,
        "web_url": str(mcfg.get("web_url") or base),
    }

    def _get_json(ep: str) -> Any:
        req = urllib.request.Request(f"{base}/data/{ep}", headers={"User-Agent": "HomelabNOC/2.10"})
        with urllib.request.urlopen(req, timeout=1.2) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    endpoints = ("getLinkStatus.asp", "getSysInfo.asp", "getCmDocsisWan.asp", "getCMInit.asp", "system_model.asp", "dsinfo.asp", "usinfo.asp", "dsofdminfo.asp")
    fetched: Dict[str, Any] = {}
    probe_via = "direct"
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = {ep: pool.submit(_get_json, ep) for ep in endpoints}
        for ep, fut in futs.items():
            try:
                fetched[ep] = fut.result(timeout=1.6)
            except Exception:
                fetched[ep] = None

    # Fallback via configured OpenWrt router when direct LAN route to 192.168.100.1 is
    # intercepted by a Tailscale exit node or remote WAN session.
    if not any(fetched.values()) and _SAFE_IP_RE.match(ip):
        rcfg = hcfg.get_node_cfg("router")
        rhost = str(mcfg.get("router_ssh_host") or (rcfg.get("ssh_host") if rcfg.get("enabled") else "") or "").strip()
        if rhost:
            ep_list = " ".join(endpoints)
            cmd = (
                f"for ep in {ep_list}; do "
                f"printf '===EP:%s===\\n' \"$ep\"; "
                f"(curl -sS --max-time 2 \"http://{ip}/data/$ep\" 2>/dev/null || wget -qO- -T 2 \"http://{ip}/data/$ep\" 2>/dev/null || true); "
                f"printf '\\n'; done"
            )
            sh = core.ssh_exec(rhost, cmd, timeout=8.0)
            if sh.get("ok") and sh.get("stdout"):
                probe_via = "router_ssh"
                cur_ep = None
                buf: List[str] = []
                for ln in sh["stdout"].splitlines():
                    if ln.startswith("===EP:") and ln.endswith("==="):
                        if cur_ep and buf:
                            raw_txt = "\n".join(buf).strip()
                            if raw_txt:
                                try:
                                    fetched[cur_ep] = json.loads(raw_txt)
                                except Exception:
                                    pass
                        cur_ep = ln[6:-3].strip()
                        buf = []
                    elif cur_ep is not None:
                        buf.append(ln)
                if cur_ep and buf:
                    raw_txt = "\n".join(buf).strip()
                    if raw_txt:
                        try:
                            fetched[cur_ep] = json.loads(raw_txt)
                        except Exception:
                            pass

    if not any(fetched.values()):
        out["probe_via"] = probe_via
        out["rtt_ms"] = round((time.monotonic() - t0) * 1000.0, 1)
        return out

    out["online"] = True
    out["probe_via"] = probe_via
    out["rtt_ms"] = round((time.monotonic() - t0) * 1000.0, 1)

    link_list = fetched.get("getLinkStatus.asp")
    if isinstance(link_list, list) and link_list:
        lk = link_list[0] or {}
        out["link_status"] = str(lk.get("LinkStatus") or "")
        out["link_duplex"] = str(lk.get("LinkDuplex") or "")
        out["link_speed"] = str(lk.get("LinkSpeed") or "")
        m_spd = re.search(r"(\d+)", out["link_speed"])
        out["link_speed_mbps"] = int(m_spd.group(1)) if m_spd else 0

    sys_list = fetched.get("getSysInfo.asp")
    if isinstance(sys_list, list) and sys_list:
        si = sys_list[0] or {}
        out["sw_version"] = str(si.get("swVersion") or "")
        out["hw_version"] = str(si.get("hwVersion") or "")
        out["uptime_str"] = str(si.get("systemUptime") or "")
        out["rf_mac"] = str(si.get("rfMac") or "")
        out["system_time"] = str(si.get("systemTime") or "")

    mod_doc = fetched.get("system_model.asp")
    if isinstance(mod_doc, dict):
        raw_model = str(mod_doc.get("modelName") or "").strip()
        if raw_model.upper() == "CODA" and out.get("link_speed_mbps", 0) >= 2500:
            out["model"] = "Hitron CODA56"
        elif raw_model:
            out["model"] = f"Hitron {raw_model}"

    init_list = fetched.get("getCMInit.asp")
    if isinstance(init_list, list) and init_list:
        ci = init_list[0] or {}
        out["bpi_status"] = str(ci.get("bpiStatus") or "")
        out["registration"] = str(ci.get("registration") or "")
        out["traffic_status"] = str(ci.get("trafficStatus") or "")

    wan_list = fetched.get("getCmDocsisWan.asp")
    if isinstance(wan_list, list) and wan_list:
        wi = wan_list[0] or {}
        out["network_access"] = str(wi.get("NetworkAccess") or "")
        out["docsis_profile"] = str(wi.get("Configname") or "")
        out["cm_ip"] = str(wi.get("CmIpAddress") or "")
        out["cm_gateway"] = str(wi.get("CmGateway") or "")
        out["lease_duration"] = str(wi.get("CmIpLeaseDuration") or "")

    ds_list = fetched.get("dsinfo.asp")
    if isinstance(ds_list, list) and ds_list:
        snrs: List[float] = []
        pwrs: List[float] = []
        freqs_mhz: List[float] = []
        corr = 0
        uncorr = 0
        ds_octets = 0
        for ch in ds_list:
            try:
                if ch.get("snr") not in (None, "", "NA"):
                    snrs.append(float(ch["snr"]))
            except (TypeError, ValueError):
                pass
            try:
                if ch.get("signalStrength") not in (None, "", "NA"):
                    pwrs.append(float(ch["signalStrength"]))
            except (TypeError, ValueError):
                pass
            try:
                if ch.get("frequency") not in (None, "", "NA"):
                    freqs_mhz.append(round(float(ch["frequency"]) / 1e6, 1))
            except (TypeError, ValueError):
                pass
            try:
                corr += int(ch.get("correcteds") or 0)
            except (TypeError, ValueError):
                pass
            try:
                uncorr += int(ch.get("uncorrect") or 0)
            except (TypeError, ValueError):
                pass
            try:
                ds_octets += int(ch.get("dsoctets") or 0)
            except (TypeError, ValueError):
                pass
        out["downstream"] = {
            "channels": len(ds_list),
            "snr_min_db": round(min(snrs), 1) if snrs else None,
            "snr_max_db": round(max(snrs), 1) if snrs else None,
            "power_min_dbmv": round(min(pwrs), 1) if pwrs else None,
            "power_max_dbmv": round(max(pwrs), 1) if pwrs else None,
            "freq_min_mhz": min(freqs_mhz) if freqs_mhz else None,
            "freq_max_mhz": max(freqs_mhz) if freqs_mhz else None,
            "correcteds": corr,
            "uncorrectables": uncorr,
            "total_gb": round(ds_octets / (1024 ** 3), 2),
        }

    us_list = fetched.get("usinfo.asp")
    if isinstance(us_list, list) and us_list:
        pwrs = []
        mods: List[str] = []
        us_detail: List[Dict[str, Any]] = []
        for ch in us_list:
            p_val = None
            try:
                if ch.get("signalStrength") not in (None, "", "NA"):
                    p_val = round(float(ch["signalStrength"]), 1)
                    pwrs.append(p_val)
            except (TypeError, ValueError):
                pass
            if ch.get("modtype"):
                mods.append(str(ch["modtype"]))
            f_mhz = None
            bw_mhz = None
            try:
                f_mhz = round(float(ch.get("frequency") or 0) / 1e6, 1)
                bw_mhz = round(float(ch.get("bandwidth") or 0) / 1e6, 1)
            except (TypeError, ValueError):
                pass
            us_detail.append({
                "ch_id": str(ch.get("channelId") or ch.get("portId") or ""),
                "freq_mhz": f_mhz,
                "bw_mhz": bw_mhz,
                "modtype": str(ch.get("modtype") or ""),
                "mode": str(ch.get("scdmaMode") or ""),
                "power_dbmv": p_val,
            })
        max_tx = round(max(pwrs), 1) if pwrs else None
        out["upstream"] = {
            "channels": len(us_list),
            "power_min_dbmv": round(min(pwrs), 1) if pwrs else None,
            "power_max_dbmv": max_tx,
            "modulations": mods,
            "channels_detail": us_detail,
            "tx_power_warn": bool(max_tx is not None and max_tx >= 50.5),
            "tx_power_crit": bool(max_tx is not None and max_tx >= 53.0),
        }

    ofdm_list = fetched.get("dsofdminfo.asp")
    if isinstance(ofdm_list, list):
        locked = sum(1 for ch in ofdm_list if str(ch.get("plclock") or "").upper() == "YES")
        out["ofdm_locked"] = locked
        out["ofdm_total"] = len(ofdm_list)

    return out


def _normalize_ports(
    dev: Dict[str, Any],
    net_by_id: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    overrides = {int(o.get("port_idx")): o for o in (dev.get("port_overrides") or []) if o.get("port_idx") is not None}
    ports: List[Dict[str, Any]] = []
    for p in sorted(dev.get("port_table") or [], key=lambda x: int(x.get("port_idx") or 0)):
        idx = int(p.get("port_idx") or 0)
        ov = overrides.get(idx) or {}
        nat_id = str(p.get("native_networkconf_id") or ov.get("native_networkconf_id") or "")
        nat_net = net_by_id.get(nat_id) or {}
        nat_vlan = int(nat_net.get("vlan") or 1) if nat_net.get("vlan_enabled") else 1
        nat_name = str(nat_net.get("name") or ("Default" if nat_vlan == 1 else f"VLAN {nat_vlan}"))

        tagged_mode = str(p.get("tagged_vlan_mgmt") or ov.get("tagged_vlan_mgmt") or ("block_all" if p.get("forward") == "native" else "auto"))
        excl_ids = list(p.get("excluded_networkconf_ids") if p.get("excluded_networkconf_ids") is not None else (ov.get("excluded_networkconf_ids") or []))
        tagged_vlans: List[Dict[str, Any]] = []
        if tagged_mode != "block_all":
            for nid, nd in net_by_id.items():
                if nid == nat_id:
                    continue
                if tagged_mode == "custom" and nid in excl_ids:
                    continue
                vid = int(nd.get("vlan") or 1) if nd.get("vlan_enabled") else 1
                if vid == nat_vlan:
                    continue
                tagged_vlans.append({"id": nid, "vlan": vid, "name": str(nd.get("name") or f"VLAN {vid}")})
            tagged_vlans.sort(key=lambda x: x["vlan"])

        rx_bps = float(p.get("rx_bytes-r") or 0.0) * 8.0
        tx_bps = float(p.get("tx_bytes-r") or 0.0) * 8.0
        rx_b = int(p.get("rx_bytes") or 0)
        tx_b = int(p.get("tx_bytes") or 0)
        now_m = time.monotonic()
        with _LOCK:
            prev_p = _PORT_PREV.get(idx)
            _PORT_PREV[idx] = (now_m, rx_b, tx_b)
        rx_mbps = round(rx_bps / 1_000_000.0, 2)
        tx_mbps = round(tx_bps / 1_000_000.0, 2)
        if prev_p and 0.8 <= (now_m - prev_p[0]) <= 180.0:
            dt_p = now_m - prev_p[0]
            drx_m = round(max(0, rx_b - prev_p[1]) * 8.0 / (dt_p * 1_000_000.0), 2)
            dtx_m = round(max(0, tx_b - prev_p[2]) * 8.0 / (dt_p * 1_000_000.0), 2)
            if drx_m > 0 or rx_mbps == 0:
                rx_mbps = drx_m
            if dtx_m > 0 or tx_mbps == 0:
                tx_mbps = dtx_m
        ports.append({
            "port_idx": idx,
            "name": str(p.get("name") or ov.get("name") or f"Port {idx}"),
            "enabled": bool(p.get("enable", True)),
            "up": bool(p.get("up", False)),
            "speed_mbps": int(p.get("speed") or 0),
            "full_duplex": bool(p.get("full_duplex", False)),
            "media": str(p.get("media") or "2P5GE"),
            "is_uplink": bool(p.get("is_uplink", False)),
            "forward": str(p.get("forward") or ov.get("forward") or "all"),
            "native_networkconf_id": nat_id,
            "native_vlan": nat_vlan,
            "native_name": nat_name,
            "tagged_vlan_mgmt": tagged_mode,
            "excluded_networkconf_ids": excl_ids,
            "tagged_vlans": tagged_vlans,
            "is_trunk": bool(tagged_mode != "block_all" and len(tagged_vlans) > 0),
            "stp_port_mode": bool(p.get("stp_port_mode") if p.get("stp_port_mode") is not None else ov.get("stp_port_mode", True)),
            "stp_state": str(p.get("stp_state") or "disabled"),
            "lldpmed_enabled": bool(p.get("lldpmed_enabled") if p.get("lldpmed_enabled") is not None else ov.get("lldpmed_enabled", False)),
            "stormctrl_bcast_enabled": bool(p.get("stormctrl_bcast_enabled") if p.get("stormctrl_bcast_enabled") is not None else ov.get("stormctrl_bcast_enabled", False)),
            "stormctrl_bcast_rate": int(p.get("stormctrl_bcast_rate") or ov.get("stormctrl_bcast_rate") or 100),
            "stormctrl_mcast_enabled": bool(p.get("stormctrl_mcast_enabled") if p.get("stormctrl_mcast_enabled") is not None else ov.get("stormctrl_mcast_enabled", False)),
            "stormctrl_mcast_rate": int(p.get("stormctrl_mcast_rate") or ov.get("stormctrl_mcast_rate") or 100),
            "rx_bytes": rx_b,
            "tx_bytes": tx_b,
            "rx_mbps": rx_mbps,
            "tx_mbps": tx_mbps,
            "into_device_mbps": tx_mbps,
            "from_device_mbps": rx_mbps,
            "into_device_bytes": tx_b,
            "from_device_bytes": rx_b,
            "rx_packets": int(p.get("rx_packets") or 0),
            "tx_packets": int(p.get("tx_packets") or 0),
            "rx_errors": int(p.get("rx_errors") or 0),
            "tx_errors": int(p.get("tx_errors") or 0),
            "rx_dropped": int(p.get("rx_dropped") or 0),
            "tx_dropped": int(p.get("tx_dropped") or 0),
        })
    return ports


def _parse_ip_link_stats(raw: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not raw:
        return out
    m_hdr = re.search(r"mtu\s+(\d+)\s+qdisc\s+(\S+)\s+state\s+(\S+)", raw)
    if m_hdr:
        out["mtu"] = int(m_hdr.group(1))
        out["qdisc"] = m_hdr.group(2)
        out["operstate"] = m_hdr.group(3)
    m_rx = re.search(r"RX:\s+bytes\s+packets\s+errors\s+dropped[^\n]*\n\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", raw)
    if m_rx:
        out["rx_bytes"] = int(m_rx.group(1))
        out["rx_packets"] = int(m_rx.group(2))
        out["rx_errors"] = int(m_rx.group(3))
        out["rx_dropped"] = int(m_rx.group(4))
    m_tx = re.search(r"TX:\s+bytes\s+packets\s+errors\s+dropped[^\n]*\n\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)", raw)
    if m_tx:
        out["tx_bytes"] = int(m_tx.group(1))
        out["tx_packets"] = int(m_tx.group(2))
        out["tx_errors"] = int(m_tx.group(3))
        out["tx_dropped"] = int(m_tx.group(4))
    return out


def _parse_ping_stats(raw: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not raw:
        return out
    m_loss = re.search(r"(\d+)\s+packets transmitted,\s+(\d+)\s+(?:packets\s+)?received,\s+(\d+)%\s+packet loss", raw)
    if m_loss:
        out["tx_pkts"] = int(m_loss.group(1))
        out["rx_pkts"] = int(m_loss.group(2))
        out["packet_loss_pct"] = int(m_loss.group(3))
    m_rtt = re.search(r"round-trip\s+min/avg/max(?:/\S+)?\s*=\s*([0-9.]+)/([0-9.]+)/([0-9.]+)", raw)
    if not m_rtt:
        m_rtt = re.search(r"rtt\s+min/avg/max/\S+\s*=\s*([0-9.]+)/([0-9.]+)/([0-9.]+)", raw)
    if m_rtt:
        rmin = round(float(m_rtt.group(1)), 2)
        ravg = round(float(m_rtt.group(2)), 2)
        rmax = round(float(m_rtt.group(3)), 2)
        out["rtt_min_ms"] = rmin
        out["rtt_avg_ms"] = ravg
        out["rtt_max_ms"] = rmax
        out["jitter_ms"] = round(max(0.0, rmax - rmin), 2)
    return out


def _parse_cake_qdisc(raw: str) -> Dict[str, Any]:
    if not raw or "qdisc cake" not in raw:
        return {"enabled": False}
    out: Dict[str, Any] = {"enabled": True, "qdisc": "cake"}
    m_bw = re.search(r"bandwidth\s+(\S+)", raw)
    if m_bw:
        out["bandwidth"] = m_bw.group(1)
    m_sent = re.search(r"Sent\s+(\d+)\s+bytes\s+(\d+)\s+pkt\s+\(dropped\s+(\d+),\s+overlimits\s+(\d+)", raw)
    if m_sent:
        out["sent_bytes"] = int(m_sent.group(1))
        out["sent_pkts"] = int(m_sent.group(2))
        out["drops"] = int(m_sent.group(3))
        out["overlimits"] = int(m_sent.group(4))
    m_bl = re.search(r"backlog\s+(\d+)b\s+(\d+)p", raw)
    if m_bl:
        out["backlog_bytes"] = int(m_bl.group(1))
        out["backlog_pkts"] = int(m_bl.group(2))
    m_pk = re.search(r"pk_delay\s+([0-9.]+)(us|ms|s)", raw)
    if m_pk:
        v = float(m_pk.group(1))
        unit = m_pk.group(2)
        out["pk_delay_ms"] = round(v / 1000.0 if unit == "us" else (v * 1000.0 if unit == "s" else v), 2)
    m_av = re.search(r"av_delay\s+([0-9.]+)(us|ms|s)", raw)
    if m_av:
        v = float(m_av.group(1))
        unit = m_av.group(2)
        out["av_delay_ms"] = round(v / 1000.0 if unit == "us" else (v * 1000.0 if unit == "s" else v), 2)
    return out


def _parse_router_edge_telemetry(
    raw: str,
    wan_if: str,
    dr_if: str,
    dr_ip: str,
    now_wall: Optional[float] = None,
    now_mono: Optional[float] = None,
) -> Dict[str, Any]:
    """Parse batched OpenWrt WAN (`eth0.10`) + downstream router (`eth0.30`) telemetry."""
    secs: Dict[str, str] = {}
    cur = None
    buf: List[str] = []
    for ln in (raw or "").splitlines():
        if ln.startswith("===SEC:") and ln.endswith("==="):
            if cur is not None:
                secs[cur] = "\n".join(buf).strip()
            cur = ln[7:-3].strip()
            buf = []
        elif cur is not None:
            buf.append(ln)
    if cur is not None:
        secs[cur] = "\n".join(buf).strip()

    now_w = float(now_wall if now_wall is not None else time.time())
    now_m = float(now_mono if now_mono is not None else time.monotonic())

    def _iface_rates(key: str, rx_b: int, tx_b: int, rx_p: int, tx_p: int) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
        with _LOCK:
            prev = _IFACE_PREV.get(key)
            _IFACE_PREV[key] = (now_m, rx_b, tx_b, rx_p, tx_p)
        if prev and 0.8 <= (now_m - prev[0]) <= 180.0:
            dt = now_m - prev[0]
            rx_m = round(max(0, rx_b - prev[1]) * 8.0 / (dt * 1_000_000.0), 2)
            tx_m = round(max(0, tx_b - prev[2]) * 8.0 / (dt * 1_000_000.0), 2)
            rx_pps = round(max(0, rx_p - prev[3]) / dt, 1)
            tx_pps = round(max(0, tx_p - prev[4]) / dt, 1)
            return rx_m, tx_m, rx_pps, tx_pps
        return None, None, None, None

    # --- 1. Internet / ISP WAN uplink ---
    wan_link = _parse_ip_link_stats(secs.get("WAN_LINK", ""))
    wan_ping = _parse_ping_stats(secs.get("WAN_PING", ""))
    wan_cake = _parse_cake_qdisc(secs.get("WAN_CAKE", ""))
    wan_ip = ""
    m_wip = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?)\b", secs.get("WAN_ADDR", ""))
    if m_wip:
        wan_ip = m_wip.group(1)
    wan_gw = ""
    m_wgw = re.search(r"default\s+via\s+(\S+)", secs.get("WAN_ROUTE", ""))
    if m_wgw:
        wan_gw = m_wgw.group(1)
    wan_rx_m = wan_tx_m = wan_rx_pps = wan_tx_pps = None
    if "rx_bytes" in wan_link and "tx_bytes" in wan_link:
        wan_rx_m, wan_tx_m, wan_rx_pps, wan_tx_pps = _iface_rates(
            f"wan:{wan_if}",
            wan_link["rx_bytes"],
            wan_link["tx_bytes"],
            wan_link.get("rx_packets", 0),
            wan_link.get("tx_packets", 0),
        )
    wan_oper = str(wan_link.get("operstate") or "")
    wan_online = bool(
        (wan_ping.get("rx_pkts", 0) > 0)
        or (wan_oper == "UP" and bool(wan_gw))
    )
    internet_uplink: Dict[str, Any] = {
        "online": wan_online,
        "iface": wan_if,
        "operstate": wan_oper or ("UP" if wan_online else "UNKNOWN"),
        "mtu": wan_link.get("mtu"),
        "wan_ip": wan_ip,
        "gateway_ip": wan_gw,
        "ping_target": "1.1.1.1",
        "rtt_min_ms": wan_ping.get("rtt_min_ms"),
        "rtt_avg_ms": wan_ping.get("rtt_avg_ms"),
        "rtt_max_ms": wan_ping.get("rtt_max_ms"),
        "jitter_ms": wan_ping.get("jitter_ms"),
        "packet_loss_pct": wan_ping.get("packet_loss_pct"),
        "rx_bytes": wan_link.get("rx_bytes"),
        "tx_bytes": wan_link.get("tx_bytes"),
        "rx_packets": wan_link.get("rx_packets"),
        "tx_packets": wan_link.get("tx_packets"),
        "rx_errors": wan_link.get("rx_errors", 0),
        "tx_errors": wan_link.get("tx_errors", 0),
        "rx_dropped": wan_link.get("rx_dropped", 0),
        "tx_dropped": wan_link.get("tx_dropped", 0),
        "rx_mbps": wan_rx_m,
        "tx_mbps": wan_tx_m,
        "rx_pps": wan_rx_pps,
        "tx_pps": wan_tx_pps,
        "sqm_cake": wan_cake,
    }

    # --- 2. Downstream home router connection (e.g. VLAN 30 / eth0.30) ---
    dr_link = _parse_ip_link_stats(secs.get("DR_LINK", ""))
    dr_ping = _parse_ping_stats(secs.get("DR_PING", ""))
    dr_gw = ""
    m_dgw = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3})(?:/\d{1,2})?\b", secs.get("DR_ADDR", ""))
    if m_dgw:
        dr_gw = m_dgw.group(1)

    dr_mac = ""
    dr_arp_state = ""
    resolved_dr_ip = dr_ip
    for nln in (secs.get("DR_NEIGH", "") or "").splitlines():
        parts = nln.split()
        if not parts:
            continue
        nip = parts[0]
        if dr_ip and nip != dr_ip:
            continue
        if not resolved_dr_ip and re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", nip):
            resolved_dr_ip = nip
        if "lladdr" in parts:
            li = parts.index("lladdr")
            if li + 1 < len(parts):
                dr_mac = parts[li + 1].lower()
        dr_arp_state = parts[-1].upper()
        break

    dhcp_hostname = ""
    dhcp_exp_s: Optional[int] = None
    for dln in (secs.get("DR_DHCP", "") or "").splitlines():
        parts = dln.split()
        if len(parts) >= 4:
            exp_ts, lmac, lip, hname = parts[0], parts[1].lower(), parts[2], parts[3]
            if (resolved_dr_ip and lip == resolved_dr_ip) or (dr_mac and lmac == dr_mac):
                dhcp_hostname = "" if hname == "*" else hname
                if not dr_mac:
                    dr_mac = lmac
                try:
                    exp_int = int(exp_ts)
                    dhcp_exp_s = max(0, int(exp_int - now_w)) if exp_int > 0 else None
                except ValueError:
                    pass
                break

    # On router iface eth0.30: router TX -> into downstream router (DL for downstream);
    # router RX <- from downstream router (UL from downstream).
    dr_ul_m = dr_dl_m = dr_ul_pps = dr_dl_pps = None
    if "rx_bytes" in dr_link and "tx_bytes" in dr_link:
        dr_ul_m, dr_dl_m, dr_ul_pps, dr_dl_pps = _iface_rates(
            f"dr:{dr_if}",
            dr_link["rx_bytes"],
            dr_link["tx_bytes"],
            dr_link.get("rx_packets", 0),
            dr_link.get("tx_packets", 0),
        )

    # Active conntrack flows from downstream router IP
    ct_lines = [ln for ln in (secs.get("DR_CT", "") or "").splitlines() if ln.strip()]
    tcp_n = udp_n = icmp_n = other_n = est_n = 0
    port_counts: Dict[int, int] = {}
    for ln in ct_lines:
        low = ln.lower()
        if " tcp " in f" {low} " or low.startswith("tcp "):
            tcp_n += 1
        elif " udp " in f" {low} " or low.startswith("udp "):
            udp_n += 1
        elif " icmp" in f" {low} " or low.startswith("icmp"):
            icmp_n += 1
        else:
            other_n += 1
        if "established" in low or "[assured]" in low:
            est_n += 1
        m_dp = re.search(r"\bdport=(\d+)\b", ln)
        if m_dp:
            dp = int(m_dp.group(1))
            port_counts[dp] = port_counts.get(dp, 0) + 1

    top_ports = [
        {"port": pt, "service": _COMMON_PORTS.get(pt, f"Port {pt}"), "count": cnt}
        for pt, cnt in sorted(port_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]
    ]
    total_ct = None
    m_ct_tot = re.search(r"\d+", secs.get("CT_TOTAL", ""))
    if m_ct_tot:
        total_ct = int(m_ct_tot.group(0))
    active_flows = len(ct_lines)
    flows_share_pct = round((active_flows / total_ct) * 100.0, 1) if (total_ct and total_ct > 0) else None

    # Parse nftables isolation firewall counters
    nft_raw = secs.get("NFT_EERO", "")
    fw_stats: Dict[str, Any] = {
        "isolation_verified": False,
        "rfc1918_blocked_pkts": 0,
        "rfc1918_blocked_bytes": 0,
        "input_dropped_pkts": 0,
        "input_dropped_bytes": 0,
        "lan_to_eero_blocked_pkts": 0,
        "lan_to_eero_blocked_bytes": 0,
        "dhcp_allowed_pkts": 0,
        "icmp_allowed_pkts": 0,
    }
    for ln in nft_raw.splitlines():
        m_cnt = re.search(r"counter\s+packets\s+(\d+)\s+bytes\s+(\d+)", ln)
        if not m_cnt:
            continue
        pkts, bts = int(m_cnt.group(1)), int(m_cnt.group(2))
        if "Drop-Eero-to-RFC1918" in ln or ("RFC1918" in ln and "drop_to_wan" in ln and "LAN" not in ln):
            fw_stats["isolation_verified"] = True
            fw_stats["rfc1918_blocked_pkts"] += pkts
            fw_stats["rfc1918_blocked_bytes"] += bts
        elif "Drop-LAN-to-HouseEero-RFC1918" in ln or ("LAN" in ln and "Eero" in ln and "RFC1918" in ln):
            fw_stats["lan_to_eero_blocked_pkts"] += pkts
            fw_stats["lan_to_eero_blocked_bytes"] += bts
        elif f'iifname "{dr_if}"' in ln and " drop " in f" {ln} ":
            fw_stats["input_dropped_pkts"] += pkts
            fw_stats["input_dropped_bytes"] += bts
        elif "Allow-Eero-DHCP" in ln:
            fw_stats["dhcp_allowed_pkts"] += pkts
        elif "Allow-Eero-ICMP" in ln:
            fw_stats["icmp_allowed_pkts"] += pkts

    dr_edge: Dict[str, Any] = {
        "online": bool((dr_ping.get("rx_pkts", 0) > 0) or dr_arp_state in ("REACHABLE", "DELAY", "PROBE")),
        "ip": resolved_dr_ip,
        "gateway_ip": dr_gw,
        "mac": dr_mac,
        "arp_state": dr_arp_state or ("UNKNOWN" if not dr_mac else "REACHABLE"),
        "dhcp_hostname": dhcp_hostname,
        "dhcp_lease_expires_in_s": dhcp_exp_s,
        "operstate": str(dr_link.get("operstate") or ""),
        "mtu": dr_link.get("mtu"),
        "rtt_min_ms": dr_ping.get("rtt_min_ms"),
        "rtt_avg_ms": dr_ping.get("rtt_avg_ms"),
        "rtt_max_ms": dr_ping.get("rtt_max_ms"),
        "jitter_ms": dr_ping.get("jitter_ms"),
        "packet_loss_pct": dr_ping.get("packet_loss_pct"),
        "iface_dl_bytes": dr_link.get("tx_bytes"),
        "iface_ul_bytes": dr_link.get("rx_bytes"),
        "iface_dl_packets": dr_link.get("tx_packets"),
        "iface_ul_packets": dr_link.get("rx_packets"),
        "iface_rx_errors": dr_link.get("rx_errors", 0),
        "iface_tx_errors": dr_link.get("tx_errors", 0),
        "iface_rx_dropped": dr_link.get("rx_dropped", 0),
        "iface_tx_dropped": dr_link.get("tx_dropped", 0),
        "iface_dl_mbps": dr_dl_m,
        "iface_ul_mbps": dr_ul_m,
        "dl_pps": dr_dl_pps,
        "ul_pps": dr_ul_pps,
        "active_flows": active_flows,
        "total_router_flows": total_ct,
        "flows_share_pct": flows_share_pct,
        "tcp_flows": tcp_n,
        "udp_flows": udp_n,
        "icmp_flows": icmp_n,
        "other_flows": other_n,
        "established_flows": est_n,
        "top_ports": top_ports,
        **fw_stats,
    }
    return {"ok": True, "internet_uplink": internet_uplink, "downstream_edge": dr_edge}


def _fetch_router_edge_telemetry(cfg: Dict[str, Any], dcfg: Dict[str, Any]) -> Dict[str, Any]:
    rcfg = hcfg.get_node_cfg("router")
    rhost = str(cfg.get("router_ssh_host") or (rcfg.get("ssh_host") if rcfg.get("enabled") else "") or "").strip()
    if not rhost:
        return {"ok": False}
    wan_if = str(rcfg.get("wan_if") or "eth0.10").strip()
    dr_if = str(dcfg.get("iface") or "eth0.30").strip()
    dr_ip = str(dcfg.get("ip") or "").strip()
    if not _SAFE_IFACE_RE.match(wan_if):
        wan_if = "eth0.10"
    if not _SAFE_IFACE_RE.match(dr_if):
        dr_if = "eth0.30"
    if dr_ip and not _SAFE_IP_RE.match(dr_ip):
        dr_ip = ""

    parts = [
        f"echo '===SEC:WAN_ADDR==='; ip -br addr show dev {wan_if} 2>/dev/null || true",
        f"echo '===SEC:WAN_LINK==='; ip -s link show dev {wan_if} 2>/dev/null || true",
        "echo '===SEC:WAN_ROUTE==='; ip route show default 2>/dev/null || true",
        "echo '===SEC:WAN_PING==='; ping -c 2 -W 1 -q 1.1.1.1 2>/dev/null || true",
        f"echo '===SEC:WAN_CAKE==='; tc -s qdisc show dev {wan_if} 2>/dev/null | head -n 20 || true",
        "echo '===SEC:CT_TOTAL==='; cat /proc/sys/net/netfilter/nf_conntrack_count 2>/dev/null || conntrack -C 2>/dev/null || true",
    ]
    if dcfg.get("enabled"):
        parts.extend([
            f"echo '===SEC:DR_ADDR==='; ip -br addr show dev {dr_if} 2>/dev/null || true",
            f"echo '===SEC:DR_LINK==='; ip -s link show dev {dr_if} 2>/dev/null || true",
            f"echo '===SEC:DR_NEIGH==='; ip neigh show dev {dr_if} 2>/dev/null || true",
            "echo '===SEC:DR_DHCP==='; cat /tmp/dhcp.leases 2>/dev/null || true",
            f"echo '===SEC:NFT_EERO==='; nft list ruleset 2>/dev/null | grep -iE 'eero|{dr_if}|RFC1918' | head -n 40 || true",
        ])
        if dr_ip:
            parts.extend([
                f"echo '===SEC:DR_PING==='; ping -c 2 -W 1 -q {dr_ip} 2>/dev/null || true",
                f"echo '===SEC:DR_CT==='; grep 'src={dr_ip} ' /proc/net/nf_conntrack 2>/dev/null || conntrack -L -s {dr_ip} 2>/dev/null || true",
            ])
    sh = core.ssh_exec(rhost, "\n".join(parts), timeout=8.0)
    if not sh.get("ok") or not sh.get("stdout"):
        return {"ok": False}
    return _parse_router_edge_telemetry(sh["stdout"], wan_if=wan_if, dr_if=dr_if, dr_ip=dr_ip)


def collect_unifi_switch(force: bool = False) -> Dict[str, Any]:
    cfg = _us_cfg()
    if not cfg.get("enabled", False):
        return {
            "enabled": False,
            "online": False,
            "label": str(cfg.get("label") or "Ubiquiti UniFi Switch"),
            "tab_label": str(cfg.get("tab_label") or "UniFi Switch"),
        }

    now = time.monotonic()
    with _LOCK:
        if not force and _SNAP_CACHE["data"] is not None and (now - _SNAP_CACHE["ts"]) < _SNAP_TTL:
            return _SNAP_CACHE["data"]

    t0 = time.monotonic()
    site = str(cfg.get("site") or "default").strip()
    mac = str(cfg.get("switch_mac") or "").strip().lower()
    controller_url = str(cfg.get("controller_url") or "").strip().rstrip("/")
    web_url = str(cfg.get("web_url") or controller_url).strip().rstrip("/")
    mcfg = dict(cfg.get("cable_modem") or {})
    dcfg = dict(cfg.get("downstream_router") or {})

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        f_dev = pool.submit(_unifi_request, f"/api/s/{site}/stat/device" + (f"/{mac}" if mac else ""), None, "GET", 8.0, cfg)
        f_net = pool.submit(_unifi_request, f"/api/s/{site}/rest/networkconf", None, "GET", 8.0, cfg)
        f_set = pool.submit(_unifi_request, f"/api/s/{site}/get/setting", None, "GET", 8.0, cfg)
        f_mod = pool.submit(_fetch_hitron_modem, mcfg)
        f_edge = pool.submit(_fetch_router_edge_telemetry, cfg, dcfg)
        dev_code, dev_resp = f_dev.result()
        net_code, net_resp = f_net.result()
        set_code, set_resp = f_set.result()
        modem_data = f_mod.result()
        edge_data = f_edge.result()

    rtt_ms = round((time.monotonic() - t0) * 1000.0, 1)
    controller_online = dev_code == 200 and isinstance(dev_resp, dict)

    networks: List[Dict[str, Any]] = []
    net_by_id: Dict[str, Dict[str, Any]] = {}
    if net_code == 200 and isinstance(net_resp, dict):
        for n in net_resp.get("data") or []:
            nid = str(n.get("_id") or "")
            if not nid:
                continue
            vid = int(n.get("vlan") or 1) if n.get("vlan_enabled") else 1
            item = {
                "_id": nid,
                "name": str(n.get("name") or f"VLAN {vid}"),
                "vlan": vid,
                "vlan_enabled": bool(n.get("vlan_enabled", False)),
                "purpose": str(n.get("purpose") or "corporate"),
                "is_default": bool(n.get("attr_hidden_id") == "LAN" or vid == 1),
            }
            networks.append(item)
            net_by_id[nid] = item
        networks.sort(key=lambda x: x["vlan"])

    site_settings: Dict[str, Any] = {}
    if set_code == 200 and isinstance(set_resp, dict):
        for s in set_resp.get("data") or []:
            k = s.get("key")
            if k == "mgmt":
                site_settings["auto_upgrade"] = bool(s.get("auto_upgrade", False))
                site_settings["ssh_enabled"] = bool(s.get("x_ssh_enabled", False))
            elif k == "super_mgmt":
                site_settings["override_inform_host"] = bool(s.get("override_inform_host", False))
                site_settings["override_inform_host_location"] = str(s.get("override_inform_host_location") or "")

    dev: Optional[Dict[str, Any]] = None
    if controller_online:
        dlist = dev_resp.get("data") or []
        if mac:
            dev = next((d for d in dlist if str(d.get("mac") or "").lower() == mac), dlist[0] if dlist else None)
        else:
            dev = next((d for d in dlist if d.get("type") == "usw"), dlist[0] if dlist else None)

    ports = _normalize_ports(dev, net_by_id) if dev else []
    up_ports = [p for p in ports if p["up"]]
    total_rx_b = sum(p["rx_bytes"] for p in ports)
    total_tx_b = sum(p["tx_bytes"] for p in ports)
    total_err = sum(p["rx_errors"] + p["tx_errors"] for p in ports)
    total_drop = sum(p["rx_dropped"] + p["tx_dropped"] for p in ports)
    max_speed = max((p["speed_mbps"] for p in up_ports), default=0)

    switch_online = bool(dev and int(dev.get("state") or 0) == 1)

    # Correlate switch ports with live OpenWrt Internet uplink & downstream router stats
    wan_port = next((p for p in ports if int(p.get("native_vlan") or 0) == 10), None)
    trunk_port = next((p for p in ports if p.get("is_trunk") and p.get("up")), None) or next((p for p in ports if p.get("is_trunk")), None)
    dr_vlan = int(dcfg.get("vlan") or 30)
    dr_port = next((p for p in ports if int(p.get("native_vlan") or 0) == dr_vlan), None)

    internet_uplink: Dict[str, Any] = dict((edge_data.get("internet_uplink") if isinstance(edge_data, dict) else None) or {})
    if wan_port:
        internet_uplink["wan_port_idx"] = wan_port["port_idx"]
        internet_uplink["wan_port_speed_mbps"] = wan_port["speed_mbps"]
        internet_uplink["wan_port_up"] = wan_port["up"]
        internet_uplink["wan_port_rx_bytes"] = wan_port["rx_bytes"]
        internet_uplink["wan_port_tx_bytes"] = wan_port["tx_bytes"]
        if internet_uplink.get("rx_mbps") is None:
            internet_uplink["rx_mbps"] = wan_port["rx_mbps"]
        if internet_uplink.get("tx_mbps") is None:
            internet_uplink["tx_mbps"] = wan_port["tx_mbps"]
    if trunk_port:
        internet_uplink["trunk_port_idx"] = trunk_port["port_idx"]
        internet_uplink["trunk_speed_mbps"] = trunk_port["speed_mbps"]
        internet_uplink["trunk_up"] = trunk_port["up"]
        internet_uplink["trunk_vlans"] = [trunk_port["native_vlan"]] + [int(t["vlan"]) for t in (trunk_port.get("tagged_vlans") or [])]
    if not internet_uplink.get("online") and bool(wan_port and wan_port.get("up") and modem_data.get("online")):
        internet_uplink["online"] = True

    dr_edge: Dict[str, Any] = dict((edge_data.get("downstream_edge") if isinstance(edge_data, dict) else None) or {})
    dr_out: Dict[str, Any] = {
        "enabled": bool(dcfg.get("enabled", False)),
        "label": str(dcfg.get("label") or "Downstream Router"),
        "ip": str(dr_edge.get("ip") or dcfg.get("ip") or ""),
        "vlan": dr_vlan,
        "iface": str(dcfg.get("iface") or "eth0.30"),
    }
    if dr_out["enabled"]:
        dr_out.update(dr_edge)
        dr_out["enabled"] = True
        dr_out["label"] = str(dcfg.get("label") or "Downstream Router")
        dr_out["vlan"] = dr_vlan
        dr_out["iface"] = str(dcfg.get("iface") or "eth0.30")
        if dr_port:
            dr_out["port_idx"] = dr_port["port_idx"]
            dr_out["speed_mbps"] = dr_port["speed_mbps"]
            dr_out["full_duplex"] = dr_port["full_duplex"]
            dr_out["up"] = dr_port["up"]
            dr_out["stp_port_mode"] = dr_port["stp_port_mode"]
            dr_out["stormctrl_bcast_enabled"] = dr_port["stormctrl_bcast_enabled"]
            dr_out["stormctrl_bcast_rate"] = dr_port["stormctrl_bcast_rate"]
            dr_out["port_rx_errors"] = dr_port["rx_errors"]
            dr_out["port_tx_errors"] = dr_port["tx_errors"]
            dr_out["port_rx_dropped"] = dr_port["rx_dropped"]
            dr_out["port_tx_dropped"] = dr_port["tx_dropped"]
            # Prefer non-zero live rate between switch port and router iface
            p_dl = float(dr_port.get("into_device_mbps") or 0.0)
            p_ul = float(dr_port.get("from_device_mbps") or 0.0)
            i_dl = float(dr_edge.get("iface_dl_mbps") or 0.0)
            i_ul = float(dr_edge.get("iface_ul_mbps") or 0.0)
            dr_out["dl_mbps"] = round(max(p_dl, i_dl), 2)
            dr_out["ul_mbps"] = round(max(p_ul, i_ul), 2)
            dr_out["dl_bytes"] = dr_port["into_device_bytes"]
            dr_out["ul_bytes"] = dr_port["from_device_bytes"]
            dr_out["dl_packets"] = dr_port["tx_packets"]
            dr_out["ul_packets"] = dr_port["rx_packets"]
        else:
            dr_out["dl_mbps"] = dr_edge.get("iface_dl_mbps") or 0.0
            dr_out["ul_mbps"] = dr_edge.get("iface_ul_mbps") or 0.0
            dr_out["dl_bytes"] = dr_edge.get("iface_dl_bytes") or 0
            dr_out["ul_bytes"] = dr_edge.get("iface_ul_bytes") or 0
            dr_out["dl_packets"] = dr_edge.get("iface_dl_packets") or 0
            dr_out["ul_packets"] = dr_edge.get("iface_ul_packets") or 0

        # Compute directional & combined share of whole-house WAN volume
        wan_dl_b = int((wan_port.get("rx_bytes") if wan_port else 0) or internet_uplink.get("rx_bytes") or 0)
        wan_ul_b = int((wan_port.get("tx_bytes") if wan_port else 0) or internet_uplink.get("tx_bytes") or 0)
        dr_dl_b = int(dr_out.get("dl_bytes") or 0)
        dr_ul_b = int(dr_out.get("ul_bytes") or 0)
        dr_out["wan_dl_share_pct"] = min(100, round((dr_dl_b / wan_dl_b) * 100)) if wan_dl_b > 0 else None
        dr_out["wan_ul_share_pct"] = min(100, round((dr_ul_b / wan_ul_b) * 100)) if wan_ul_b > 0 else None
        wan_tot_b = wan_dl_b + wan_ul_b
        dr_out["wan_total_share_pct"] = min(100, round(((dr_dl_b + dr_ul_b) / wan_tot_b) * 100)) if wan_tot_b > 0 else None
        dr_out["online"] = bool(dr_out.get("online") or (dr_port and dr_port.get("up")))

    result: Dict[str, Any] = {
        "enabled": True,
        "online": switch_online,
        "controller_online": controller_online,
        "generated_at": _now_iso(),
        "rtt_ms": rtt_ms,
        "label": str(cfg.get("label") or "Ubiquiti UniFi Switch"),
        "tab_label": str(cfg.get("tab_label") or "UniFi Switch"),
        "controller_url": controller_url,
        "web_url": web_url,
        "ctid": cfg.get("ctid"),
        "site": site,
        "error": "" if controller_online else str((dev_resp or {}).get("error") if isinstance(dev_resp, dict) else dev_resp),
        "switch": {
            "_id": str(dev.get("_id") or "") if dev else "",
            "name": str(dev.get("name") or cfg.get("label") or "UniFi Switch") if dev else str(cfg.get("label") or "UniFi Switch"),
            "model": str(dev.get("model") or "USW-Flex-2.5G-5") if dev else "USW-Flex-2.5G-5",
            "shortname": str(dev.get("shortname") or "USM25G5") if dev else "USM25G5",
            "mac": str(dev.get("mac") or mac) if dev else mac,
            "ip": str(dev.get("ip") or cfg.get("switch_ip") or "") if dev else str(cfg.get("switch_ip") or ""),
            "version": str(dev.get("version") or "") if dev else "",
            "upgradable": bool(dev.get("upgradable", False)) if dev else False,
            "upgrade_to_firmware": dev.get("upgrade_to_firmware") if dev else None,
            "state": int(dev.get("state") or 0) if dev else 0,
            "adopted": bool(dev.get("adopted", False)) if dev else False,
            "uptime_s": int(dev.get("uptime") or 0) if dev else 0,
            "cfgversion": str(dev.get("cfgversion") or "") if dev else "",
            "inform_url": str(dev.get("inform_url") or "") if dev else "",
            "locating": bool(dev.get("locating", False)) if dev else False,
            "flowctrl_enabled": bool(dev.get("flowctrl_enabled", False)) if dev else False,
            "jumboframe_enabled": bool(dev.get("jumboframe_enabled", False)) if dev else False,
            "stp_version": str(dev.get("stp_version") or "rstp") if dev else "rstp",
            "stp_priority": str(dev.get("stp_priority") or "32768") if dev else "32768",
            "led_override": str(dev.get("led_override") or "default") if dev else "default",
            "last_seen": dev.get("last_seen") if dev else None,
        },
        "ports": ports,
        "networks": networks,
        "site_settings": site_settings,
        "cable_modem": modem_data,
        "internet_uplink": internet_uplink,
        "downstream_router": dr_out,
        "summary": {
            "ports_up": len(up_ports),
            "ports_total": len(ports),
            "max_speed_mbps": max_speed,
            "all_active_25g": bool(up_ports and all(p["speed_mbps"] >= 2500 for p in up_ports)),
            "total_rx_bytes": total_rx_b,
            "total_tx_bytes": total_tx_b,
            "total_errors": total_err,
            "total_dropped": total_drop,
            "vlan_count": len(networks),
            "modem_online": bool(modem_data.get("online")),
            "modem_speed_mbps": int(modem_data.get("link_speed_mbps") or 0),
            "modem_us_power_warn": bool((modem_data.get("upstream") or {}).get("tx_power_warn")),
            "internet_online": bool(internet_uplink.get("online")),
            "internet_rtt_ms": internet_uplink.get("rtt_avg_ms"),
            "downstream_online": bool(dr_out.get("online")) if dr_out.get("enabled") else False,
            "downstream_rtt_ms": dr_out.get("rtt_avg_ms") if dr_out.get("enabled") else None,
            "downstream_flows": dr_out.get("active_flows") if dr_out.get("enabled") else 0,
        },
    }

    with _LOCK:
        _SNAP_CACHE["ts"] = time.monotonic()
        _SNAP_CACHE["data"] = result
    return result


def invalidate_cache() -> None:
    with _LOCK:
        _SNAP_CACHE["ts"] = 0.0
        _SNAP_CACHE["data"] = None


def format_unifi_summary_line(data: Dict[str, Any]) -> str:
    if not data or not data.get("enabled"):
        return ""
    sw = data.get("switch") or {}
    sm = data.get("summary") or {}
    cm = data.get("cable_modem") or {}
    ports = data.get("ports") or []
    port_bits = [f"P{p['port_idx']}:{p['speed_mbps']}M" for p in ports if p.get("up")]
    pstr = ", ".join(port_bits) if port_bits else "no links"
    mstr = ""
    if cm.get("enabled"):
        if cm.get("online"):
            ds = cm.get("downstream") or {}
            us = cm.get("upstream") or {}
            mstr = (
                f" | Modem {cm.get('link_speed') or '?'} "
                f"(DS {ds.get('channels', 0)}ch SNR {ds.get('snr_min_db')}–{ds.get('snr_max_db')}dB uncorr={ds.get('uncorrectables', 0)}, "
                f"US {us.get('channels', 0)}ch {us.get('power_max_dbmv')}dBmV{' WARN' if us.get('tx_power_warn') else ''})"
            )
        else:
            mstr = " | Modem DOWN"
    return (
        f"- {sw.get('name') or data.get('label')} ({sw.get('ip') or '?'}): "
        f"{'UP' if data.get('online') else 'DOWN'} v{sw.get('version') or '?'} | "
        f"Ports {sm.get('ports_up', 0)}/{sm.get('ports_total', 0)} ({pstr}) | "
        f"Err/Drop {sm.get('total_errors', 0)}/{sm.get('total_dropped', 0)}{mstr}"
    )


def _get_live_device_raw(cfg: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str]:
    site = str(cfg.get("site") or "default").strip()
    mac = str(cfg.get("switch_mac") or "").strip().lower()
    dc, dr = _unifi_request(f"/api/s/{site}/stat/device" + (f"/{mac}" if mac else ""), None, "GET", 8.0, cfg)
    if dc != 200 or not isinstance(dr, dict) or not dr.get("data"):
        return None, [], f"Switch not reachable via UniFi controller ({dc})"
    nc, nr = _unifi_request(f"/api/s/{site}/rest/networkconf", None, "GET", 8.0, cfg)
    nets = (nr.get("data") or []) if (nc == 200 and isinstance(nr, dict)) else []
    dev = dict(dr["data"][0])
    dev_id = str(dev.get("_id") or "")
    if dev_id:
        rc, rr = _unifi_request(f"/api/s/{site}/rest/device/{dev_id}", None, "GET", 8.0, cfg)
        if rc == 200 and isinstance(rr, dict) and rr.get("data"):
            rdev = rr["data"][0]
            if isinstance(rdev.get("port_overrides"), list):
                dev["port_overrides"] = rdev["port_overrides"]
    return dev, nets, ""


def control_unifi_switch(action: str, **kwargs: Any) -> Dict[str, Any]:
    cfg = _us_cfg()
    if not cfg.get("enabled"):
        return {"ok": False, "error": "unifi_switch is not enabled in ~/.config/homelab/config.json"}
    site = str(cfg.get("site") or "default").strip()
    confirm = bool(kwargs.get("confirm", False))

    if action == "controller_service":
        op = str(kwargs.get("op") or "status").strip().lower()
        if op not in ("status", "start", "stop", "restart"):
            return {"ok": False, "error": f"Unsupported op: {op}"}
        if op == "stop" and not confirm:
            return {"ok": False, "confirm_required": True, "error": "Stopping UniFi controller LXC requires confirm=true (switch keeps running from flash)."}
        ctid = int(cfg.get("ctid") or 105)
        pve_host = str(cfg.get("pve_ssh_host") or hcfg.get_node_cfg("hypervisor").get("ssh_host") or "pve").strip()
        cmd = f"pct {op} {ctid}" if op != "restart" else f"pct exec {ctid} -- systemctl restart unifi"
        sh = core.ssh_exec(pve_host, cmd, timeout=30.0)
        invalidate_cache()
        return {
            "ok": bool(sh.get("ok")),
            "action": action,
            "op": op,
            "ctid": ctid,
            "output": (sh.get("stdout") or sh.get("stderr") or "").strip(),
        }

    if action == "restart_switch" and not confirm:
        return {
            "ok": False,
            "confirm_required": True,
            "error": "Restarting the modem-room switch briefly drops WAN, downstream eero, and trunk connectivity. Pass confirm=true to proceed.",
        }

    if action == "delete_vlan" and not confirm:
        return {"ok": False, "confirm_required": True, "error": "Deleting a VLAN requires confirm=true."}

    if action == "configure_port" and kwargs.get("enable") is False and not confirm:
        return {
            "ok": False,
            "confirm_required": True,
            "error": "Disabling a switch port requires confirm=true.",
        }

    dev, nets, err = _get_live_device_raw(cfg)
    if not dev:
        return {"ok": False, "error": err}
    dev_id = str(dev.get("_id") or "")
    mac = str(dev.get("mac") or "").lower()

    if action == "locate":
        enabled = bool(kwargs.get("enabled", True))
        cmd = "set-locate" if enabled else "unset-locate"
        c, r = _unifi_request(f"/api/s/{site}/cmd/devmgr", {"cmd": cmd, "mac": mac}, "POST", 8.0, cfg)
        invalidate_cache()
        return {"ok": c == 200, "action": action, "locating": enabled, "status": c, "response": r}

    if action == "check_firmware":
        c, r = _unifi_request(f"/api/s/{site}/cmd/system", {"cmd": "check-firmware-update"}, "POST", 10.0, cfg)
        invalidate_cache()
        return {"ok": c == 200, "action": action, "status": c, "response": r}

    if action == "restart_switch":
        if not confirm:
            return {
                "ok": False,
                "confirm_required": True,
                "error": "Restarting the modem-room switch briefly drops WAN, downstream eero, and trunk connectivity. Pass confirm=true to proceed.",
            }
        c, r = _unifi_request(f"/api/s/{site}/cmd/devmgr", {"cmd": "restart", "mac": mac}, "POST", 10.0, cfg)
        invalidate_cache()
        return {"ok": c == 200, "action": action, "status": c, "response": r}

    if action == "set_auto_upgrade":
        enabled = bool(kwargs.get("enabled", False))
        c, r = _unifi_request(f"/api/s/{site}/set/setting/mgmt", {"auto_upgrade": enabled}, "POST", 8.0, cfg)
        invalidate_cache()
        return {"ok": c == 200, "action": action, "auto_upgrade": enabled, "status": c}

    if action == "set_switch_settings":
        payload: Dict[str, Any] = {}
        if kwargs.get("name") is not None:
            nm = str(kwargs["name"]).strip()[:64]
            if nm:
                payload["name"] = nm
        if kwargs.get("flowctrl_enabled") is not None:
            payload["flowctrl_enabled"] = bool(kwargs["flowctrl_enabled"])
        if kwargs.get("jumboframe_enabled") is not None:
            payload["jumboframe_enabled"] = bool(kwargs["jumboframe_enabled"])
        if kwargs.get("led_override") is not None:
            lo = str(kwargs["led_override"]).strip().lower()
            if lo not in ("default", "on", "off"):
                return {"ok": False, "error": "led_override must be default, on, or off"}
            payload["led_override"] = lo
        if kwargs.get("stp_version") is not None:
            sv = str(kwargs["stp_version"]).strip().lower()
            if sv not in ("rstp", "stp", "disabled"):
                return {"ok": False, "error": "stp_version must be rstp, stp, or disabled"}
            payload["stp_version"] = sv
        if not payload:
            return {"ok": False, "error": "No valid switch settings supplied"}
        c, r = _unifi_request(f"/api/s/{site}/rest/device/{dev_id}", payload, "PUT", 10.0, cfg)
        invalidate_cache()
        return {"ok": c == 200, "action": action, "updated": payload, "status": c, "meta": (r.get("meta") if isinstance(r, dict) else r)}

    if action == "create_vlan":
        name = str(kwargs.get("name") or "").strip()[:48]
        try:
            vid = int(kwargs.get("vlan"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "vlan must be an integer 2..4094"}
        if not name or vid < 2 or vid > 4094:
            return {"ok": False, "error": "Provide a valid VLAN name and vlan ID (2-4094)"}
        if any((int(n.get("vlan") or 1) == vid) for n in nets if n.get("vlan_enabled")):
            return {"ok": False, "error": f"VLAN {vid} already exists"}
        payload = {
            "name": name,
            "purpose": "vlan-only",
            "vlan_enabled": True,
            "vlan": vid,
            "igmp_snooping": False,
            "dhcpguard_enabled": False,
            "mdns_enabled": False,
        }
        c, r = _unifi_request(f"/api/s/{site}/rest/networkconf", payload, "POST", 10.0, cfg)
        invalidate_cache()
        return {"ok": c == 200, "action": action, "vlan": vid, "name": name, "status": c}

    if action == "delete_vlan":
        if not confirm:
            return {"ok": False, "confirm_required": True, "error": "Deleting a VLAN requires confirm=true."}
        nid = str(kwargs.get("network_id") or "").strip()
        vid = kwargs.get("vlan")
        target = None
        for n in nets:
            if nid and str(n.get("_id")) == nid:
                target = n
                break
            if vid is not None and n.get("vlan_enabled") and int(n.get("vlan") or 0) == int(vid):
                target = n
                break
        if not target:
            return {"ok": False, "error": "Target VLAN not found"}
        if target.get("attr_no_delete") or target.get("attr_hidden_id") == "LAN":
            return {"ok": False, "error": "Cannot delete Default management network"}
        c, r = _unifi_request(f"/api/s/{site}/rest/networkconf/{target['_id']}", None, "DELETE", 10.0, cfg)
        invalidate_cache()
        return {"ok": c == 200, "action": action, "deleted": target.get("name"), "status": c}

    if action == "configure_port":
        try:
            port_idx = int(kwargs.get("port_idx"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "port_idx (1-5) is required"}
        ptable = {int(p.get("port_idx")): p for p in (dev.get("port_table") or []) if p.get("port_idx") is not None}
        if port_idx not in ptable:
            return {"ok": False, "error": f"Invalid port_idx {port_idx}; valid ports: {sorted(ptable.keys())}"}

        # Guard against disabling or breaking an active trunk/management port without confirm=true
        cur_p = ptable[port_idx]
        existing_overrides = [dict(o) for o in (dev.get("port_overrides") or [])]
        by_idx = {int(o.get("port_idx")): o for o in existing_overrides if o.get("port_idx") is not None}
        ov = dict(by_idx.get(port_idx) or {"port_idx": port_idx, "setting_preference": "manual", "op_mode": "switch"})

        # Resolve native network ID by _id or VLAN ID
        def _resolve_net_id(val: Any) -> Optional[str]:
            if val is None or val == "":
                return None
            sval = str(val).strip()
            for n in nets:
                if str(n.get("_id")) == sval:
                    return sval
            try:
                iv = int(sval)
                for n in nets:
                    nv = int(n.get("vlan") or 1) if n.get("vlan_enabled") else 1
                    if nv == iv:
                        return str(n.get("_id"))
            except ValueError:
                pass
            return None

        if kwargs.get("enable") is False and cur_p.get("up") and not confirm:
            return {
                "ok": False,
                "confirm_required": True,
                "error": f"Port {port_idx} ({cur_p.get('name')}) is currently UP ({cur_p.get('speed')}M). Pass confirm=true to disable it.",
            }

        if kwargs.get("name") is not None:
            ov["name"] = str(kwargs["name"]).strip()[:64]
        if kwargs.get("enable") is not None:
            ov["op_mode"] = "switch" if bool(kwargs["enable"]) else "disabled"
        if kwargs.get("native_vlan") is not None or kwargs.get("native_networkconf_id") is not None:
            req_nat = kwargs.get("native_networkconf_id") if kwargs.get("native_networkconf_id") is not None else kwargs.get("native_vlan")
            nid = _resolve_net_id(req_nat)
            if not nid:
                return {"ok": False, "error": f"Unknown native VLAN/network: {req_nat}"}
            # Prevent changing active VLAN 1 trunk native network without confirm=true
            default_id = next((str(n["_id"]) for n in nets if n.get("attr_hidden_id") == "LAN" or not n.get("vlan_enabled")), "")
            if cur_p.get("up") and str(ov.get("native_networkconf_id")) == default_id and nid != default_id and not confirm:
                return {
                    "ok": False,
                    "confirm_required": True,
                    "error": f"Changing Native VLAN off Default (VLAN 1) on active uplink Port {port_idx} may drop controller reachability. Pass confirm=true.",
                }
            ov["native_networkconf_id"] = nid

        if kwargs.get("tagged_vlan_mgmt") is not None:
            tvm = str(kwargs["tagged_vlan_mgmt"]).strip().lower()
            if tvm not in ("block_all", "custom", "auto"):
                return {"ok": False, "error": "tagged_vlan_mgmt must be block_all, custom, or auto"}
            ov["tagged_vlan_mgmt"] = tvm
            if tvm == "block_all":
                ov["forward"] = "native"
                ov.pop("excluded_networkconf_ids", None)
            else:
                ov["forward"] = "customize"
                if tvm == "custom":
                    excl = kwargs.get("excluded_networkconf_ids")
                    if excl is None:
                        excl = ov.get("excluded_networkconf_ids") or []
                    ov["excluded_networkconf_ids"] = [str(x) for x in excl]
                else:
                    ov.pop("excluded_networkconf_ids", None)

        if kwargs.get("stp_port_mode") is not None:
            ov["stp_port_mode"] = bool(kwargs["stp_port_mode"])
        if kwargs.get("lldpmed_enabled") is not None:
            ov["lldpmed_enabled"] = bool(kwargs["lldpmed_enabled"])
        if kwargs.get("stormctrl_bcast_enabled") is not None:
            ov["stormctrl_bcast_enabled"] = bool(kwargs["stormctrl_bcast_enabled"])
        if kwargs.get("stormctrl_bcast_rate") is not None:
            ov["stormctrl_bcast_rate"] = max(10, min(14880000, int(kwargs["stormctrl_bcast_rate"])))
        if kwargs.get("stormctrl_mcast_enabled") is not None:
            ov["stormctrl_mcast_enabled"] = bool(kwargs["stormctrl_mcast_enabled"])
        if kwargs.get("stormctrl_mcast_rate") is not None:
            ov["stormctrl_mcast_rate"] = max(10, min(14880000, int(kwargs["stormctrl_mcast_rate"])))

        ov["setting_preference"] = "manual"
        by_idx[port_idx] = ov
        new_overrides = [by_idx[k] for k in sorted(by_idx.keys())]
        c, r = _unifi_request(f"/api/s/{site}/rest/device/{dev_id}", {"port_overrides": new_overrides}, "PUT", 12.0, cfg)
        invalidate_cache()
        return {
            "ok": c == 200,
            "action": action,
            "port_idx": port_idx,
            "applied": ov,
            "status": c,
            "meta": (r.get("meta") if isinstance(r, dict) else r),
        }

    return {"ok": False, "error": f"Unknown unifi_switch action: {action}"}


TOOLS: List[Dict[str, Any]] = [
    {
        "name": "netops_unifi_status",
        "description": (
            "Inspect live Ubiquiti UniFi Switch telemetry (e.g. USW-Flex-2.5G-5 Router-on-a-Stick) and optional "
            "DOCSIS Cable Modem RF diagnostics: per-port 2.5G/1G link speed, duplex, RX/TX throughput, errors/drops, "
            "Native & Tagged VLAN maps, STP state, firmware version, uptime, Hitron DOCSIS 3.1 SNR/power/uncorrectables, "
            "and downstream router VLAN status."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": False, "description": "Bypass 8s TTL cache for fresh live UniFi + Cable Modem probes."},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "netops_unifi_snapshot",
        "description": "App-only fast snapshot endpoint for the Homelab UniFi Switch UI tab.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": False},
            },
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "netops_unifi_control",
        "description": (
            "Safe, confirmation-gated configuration & control for your Ubiquiti UniFi managed switch and local UniFi "
            "Network Server: configure per-port label/VLANs/tagged policy/STP/storm control/enable (`configure_port`), "
            "create or delete VLAN-only networks (`create_vlan`/`delete_vlan`), toggle Flow Control/Jumbo Frames/LED/STP "
            "(`set_switch_settings`), toggle auto-upgrade guard (`set_auto_upgrade`), blink Locate LED (`locate`), "
            "check firmware updates (`check_firmware`), restart switch (`restart_switch`, confirm=true), or manage the "
            "UniFi controller LXC (`controller_service`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "configure_port",
                        "create_vlan",
                        "delete_vlan",
                        "set_switch_settings",
                        "set_auto_upgrade",
                        "locate",
                        "check_firmware",
                        "restart_switch",
                        "controller_service",
                    ],
                },
                "port_idx": {"type": "integer", "minimum": 1, "maximum": 48},
                "name": {"type": "string"},
                "enable": {"type": "boolean"},
                "native_vlan": {"type": "integer", "minimum": 1, "maximum": 4094},
                "native_networkconf_id": {"type": "string"},
                "tagged_vlan_mgmt": {"type": "string", "enum": ["block_all", "custom", "auto"]},
                "excluded_networkconf_ids": {"type": "array", "items": {"type": "string"}},
                "stp_port_mode": {"type": "boolean"},
                "lldpmed_enabled": {"type": "boolean"},
                "stormctrl_bcast_enabled": {"type": "boolean"},
                "stormctrl_bcast_rate": {"type": "integer"},
                "stormctrl_mcast_enabled": {"type": "boolean"},
                "stormctrl_mcast_rate": {"type": "integer"},
                "vlan": {"type": "integer", "minimum": 2, "maximum": 4094},
                "network_id": {"type": "string"},
                "flowctrl_enabled": {"type": "boolean"},
                "jumboframe_enabled": {"type": "boolean"},
                "led_override": {"type": "string", "enum": ["default", "on", "off"]},
                "stp_version": {"type": "string", "enum": ["rstp", "stp", "disabled"]},
                "enabled": {"type": "boolean"},
                "op": {"type": "string", "enum": ["status", "start", "stop", "restart"]},
                "confirm": {"type": "boolean", "default": False, "description": "Required true for disruptive operations (restart_switch, disabling an active port, delete_vlan, stopping controller LXC)."},
            },
            "required": ["action"],
        },
        "_meta": MODEL_AND_APP,
    },
]

TOOL_NAMES = {t["name"] for t in TOOLS}


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name in ("netops_unifi_status", "netops_unifi_snapshot"):
        snap = collect_unifi_switch(force=bool(args.get("force", False)))
        if name == "netops_unifi_snapshot":
            return {
                "content": [{"type": "text", "text": json.dumps({"ok": snap.get("online", False), "generated_at": snap.get("generated_at")})}],
                "structuredContent": snap,
            }
        line = format_unifi_summary_line(snap)
        return {
            "content": [{"type": "text", "text": (line + "\n\n" if line else "") + json.dumps(snap, indent=2, ensure_ascii=False)}],
            "structuredContent": snap,
            "isError": bool(snap.get("enabled") and not snap.get("online")),
        }

    if name == "netops_unifi_control":
        act = str(args.get("action") or "")
        res = control_unifi_switch(act, **{k: v for k, v in args.items() if k != "action"})
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    raise ValueError(f"Unknown unifi_switch tool: {name}")
