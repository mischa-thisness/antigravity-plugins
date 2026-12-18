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

_AUTH_LOCK = threading.RLock()
_CLIENT_STATE: Dict[str, Any] = {"base_url": "", "cj": None, "logged_in_ts": 0.0}

_SSL_UNVERIFIED = ssl.create_default_context()
_SSL_UNVERIFIED.check_hostname = False
_SSL_UNVERIFIED.verify_mode = ssl.CERT_NONE

_MAC_RE = re.compile(r"^[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}$")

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

    with _AUTH_LOCK:
        need_login = (
            _CLIENT_STATE["cj"] is None
            or _CLIENT_STATE["base_url"] != base
            or (time.monotonic() - float(_CLIENT_STATE["logged_in_ts"] or 0.0)) > 900.0
        )
        if need_login:
            cj = http.cookiejar.CookieJar()
            opener = _build_opener(cj, verify_tls)
            u, pw = _resolve_creds(c)
            if not pw:
                return 0, {"error": "Missing UniFi credentials (set UNIFI_PASSWORD, creds_file, or op_item_id)"}
            _raw_call(opener, cj, "/api/stat/sysinfo", None, "GET")
            lc, lr = _raw_call(opener, cj, "/api/login", {"username": u, "password": pw, "remember": True}, "POST")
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
            _raw_call(opener, cj, "/api/stat/sysinfo", None, "GET")
            lc, lr = _raw_call(opener, cj, "/api/login", {"username": u, "password": pw, "remember": True}, "POST")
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
        req = urllib.request.Request(f"{base}/data/{ep}", headers={"User-Agent": "HomelabNOC/2.6"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    endpoints = ("getLinkStatus.asp", "getSysInfo.asp", "getCmDocsisWan.asp", "getCMInit.asp", "system_model.asp", "dsinfo.asp", "usinfo.asp", "dsofdminfo.asp")
    fetched: Dict[str, Any] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = {ep: pool.submit(_get_json, ep) for ep in endpoints}
        for ep, fut in futs.items():
            try:
                fetched[ep] = fut.result(timeout=3.2)
            except Exception:
                fetched[ep] = None

    if not any(fetched.values()):
        out["rtt_ms"] = round((time.monotonic() - t0) * 1000.0, 1)
        return out

    out["online"] = True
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

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        f_dev = pool.submit(_unifi_request, f"/api/s/{site}/stat/device" + (f"/{mac}" if mac else ""), None, "GET", 8.0, cfg)
        f_net = pool.submit(_unifi_request, f"/api/s/{site}/rest/networkconf", None, "GET", 8.0, cfg)
        f_set = pool.submit(_unifi_request, f"/api/s/{site}/get/setting", None, "GET", 8.0, cfg)
        f_mod = pool.submit(_fetch_hitron_modem, mcfg)
        dev_code, dev_resp = f_dev.result()
        net_code, net_resp = f_net.result()
        set_code, set_resp = f_set.result()
        modem_data = f_mod.result()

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
        "downstream_router": {
            "enabled": bool(dcfg.get("enabled", False)),
            "label": str(dcfg.get("label") or "Downstream Router"),
            "ip": str(dcfg.get("ip") or ""),
            "vlan": int(dcfg.get("vlan") or 30),
            "iface": str(dcfg.get("iface") or "eth0.30"),
        },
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
