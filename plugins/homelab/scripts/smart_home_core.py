#!/usr/bin/env python3
"""
Homelab — Smart Home & Home Assistant Control Engine (`smart_home_core.py` v2.3.0).

Pure Python 3.10+ stdlib (zero third-party dependencies). Connects to a local
Home Assistant instance via REST API + native RFC 6455 WebSocket API to provide
Home Assistant-level visibility, live control, power analytics, and full device
& entity registry configuration for smart bulbs, light groups, power-monitoring
smart plugs, and arbitrary HA entities.

Security & Privacy Guarantees:
  - Zero personal IPs, MACs, tokens, or hostnames hardcoded.
  - 3-tier credentials: env vars (`HA_URL`/`HA_TOKEN`), owner-only local JSON
    (`~/.config/homelab/ha_creds.json`), or optional headless 1Password `op`.
  - Redacts Bearer tokens / JWTs from all error outputs.
  - Shares non-secret user preferences (`~/.config/homelab/lights_prefs.json`)
    cleanly with companion desktop/mobile lighting utilities.
"""
from __future__ import annotations

import base64
import json
import os
import re
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import homelab_config as hcfg
import netops_core as core

_LOCK = threading.RLock()
_HISTORY_CACHE: Dict[str, Any] = {"ts": 0.0, "hours": 24, "buckets": 24, "data": {}}
_HISTORY_TTL = 45.0
_REGISTRY_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_REGISTRY_TTL = 20.0
_TIMERS: Dict[str, Dict[str, Any]] = {}
_REBOOTING: Dict[str, float] = {}

LIGHT_PRESETS: Dict[str, Dict[str, Any]] = {
    "night": {"id": "night", "label": "Night", "subtitle": "1% · 2800K", "brightness_pct": 1, "kelvin": 2800, "rgb": None},
    "dim": {"id": "dim", "label": "Dim", "subtitle": "10% · 2800K", "brightness_pct": 10, "kelvin": 2800, "rgb": None},
    "cozy": {"id": "cozy", "label": "Cozy", "subtitle": "45% · 2800K", "brightness_pct": 45, "kelvin": 2800, "rgb": None},
    "bright": {"id": "bright", "label": "Bright", "subtitle": "100% · 2800K", "brightness_pct": 100, "kelvin": 2800, "rgb": None},
    "daylight": {"id": "daylight", "label": "Daylight", "subtitle": "100% · 5000K", "brightness_pct": 100, "kelvin": 5000, "rgb": None},
    "ember": {"id": "ember", "label": "Ember", "subtitle": "18% · RGB", "brightness_pct": 18, "kelvin": None, "rgb": [255, 112, 20]},
}

COLOR_SWATCHES: Dict[str, Dict[str, Any]] = {
    "ember": {"label": "Ember RGB", "rgb": [255, 112, 20], "kelvin": None},
    "warm": {"label": "2800K Warm", "rgb": None, "kelvin": 2800},
    "soft": {"label": "3600K Soft", "rgb": None, "kelvin": 3600},
    "neutral": {"label": "4800K Neutral", "rgb": None, "kelvin": 4800},
    "cool": {"label": "6500K Cool", "rgb": None, "kelvin": 6500},
    "ruby": {"label": "Ruby Red", "rgb": [255, 42, 32], "kelvin": None},
    "ocean": {"label": "Ocean Blue", "rgb": [46, 152, 255], "kelvin": None},
}

_PLUG_MODEL_HINTS = ("plf12", "plf10", "plug", "outlet", "socket", "s31", "kp115", "kp125", "ep25", "hs110", "shellyplug")
_ENTITY_ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
_DOMAIN_RE = re.compile(r"^[a-z0-9_]{1,40}$")
_SERVICE_RE = re.compile(r"^[a-z0-9_]{1,64}$")
_IP_IN_URL_RE = re.compile(r"https?://(\d{1,3}(?:\.\d{1,3}){3})(?::\d+)?")


def _sh_cfg() -> Dict[str, Any]:
    return hcfg.get_smart_home_cfg()


def is_enabled() -> bool:
    return bool(_sh_cfg().get("enabled", False))


def _prefs_path() -> Path:
    raw = str(_sh_cfg().get("prefs_file") or "~/.config/homelab/lights_prefs.json").strip()
    return hcfg.expand_path(raw)


def load_prefs() -> Dict[str, Any]:
    cfg = _sh_cfg()
    default_rate = float(cfg.get("utility_rate_per_kwh") or 0.115)
    default_limit = float(cfg.get("circuit_limit_watts") or 1800.0)
    prefs: Dict[str, Any] = {
        "LockedPlugs": [],
        "UtilityRatePerKwh": default_rate,
        "CircuitLimitWatts": default_limit,
        "NightBlackoutPlugLeds": True,
    }
    p = _prefs_path()
    if p.is_file():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prefs.update(loaded)
        except Exception:
            pass
    locked = prefs.get("LockedPlugs")
    if not isinstance(locked, list):
        locked = []
    prefs["LockedPlugs"] = sorted({str(x).strip().lower() for x in locked if str(x).strip()})
    try:
        rate = float(prefs.get("UtilityRatePerKwh", default_rate))
        if rate <= 0 or rate > 5.0:
            rate = default_rate
    except (TypeError, ValueError):
        rate = default_rate
    try:
        limit = float(prefs.get("CircuitLimitWatts", default_limit))
        if limit < 500 or limit > 15000:
            limit = default_limit
    except (TypeError, ValueError):
        limit = default_limit
    prefs["UtilityRatePerKwh"] = round(rate, 4)
    prefs["CircuitLimitWatts"] = round(limit, 1)
    prefs["NightBlackoutPlugLeds"] = bool(prefs.get("NightBlackoutPlugLeds", True))
    return prefs


def save_prefs(prefs: Dict[str, Any]) -> Dict[str, Any]:
    cur = load_prefs()
    cur.update(prefs)
    if isinstance(cur.get("LockedPlugs"), (list, set, tuple)):
        cur["LockedPlugs"] = sorted({str(x).strip().lower() for x in cur["LockedPlugs"] if str(x).strip()})
    core._write_owner_only(_prefs_path(), json.dumps(cur, indent=2) + "\n")
    return cur


def _load_ha_creds(force_refresh: bool = False) -> Tuple[str, str, bool]:
    """Resolve (base_url, token, verify_tls) using 3-tier priority: env -> local JSON -> optional 1Password."""
    cfg = _sh_cfg()
    verify_tls = bool(cfg.get("verify_tls", True))
    url_env = str(cfg.get("url_env") or "HA_URL").strip()
    tok_env = str(cfg.get("token_env") or "HA_TOKEN").strip()

    env_url = os.environ.get(url_env, "").strip() or os.environ.get("HOMELAB_HA_URL", "").strip()
    env_tok = os.environ.get(tok_env, "").strip() or os.environ.get("HOMELAB_HA_TOKEN", "").strip()
    cfg_url = str(cfg.get("base_url") or cfg.get("web_url") or "").strip()

    if env_tok and (env_url or cfg_url):
        return (env_url or cfg_url).rstrip("/"), env_tok, verify_tls

    creds_path = hcfg.expand_path(str(cfg.get("creds_file") or "~/.config/homelab/ha_creds.json"))
    if not force_refresh and creds_path.is_file():
        try:
            raw = json.loads(creds_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                tok = (
                    env_tok
                    or str(raw.get("long_lived_token") or "").strip()
                    or str(raw.get("token") or "").strip()
                    or str(raw.get("access_token") or "").strip()
                )
                url = (
                    env_url
                    or cfg_url
                    or str(raw.get("url") or "").strip()
                    or str(raw.get("base_url") or "").strip()
                )
                if tok and url:
                    return url.rstrip("/"), tok, verify_tls
        except Exception:
            pass

    op_id = str(cfg.get("op_item_id") or "").strip()
    if op_id:
        loaded = core._load_service_creds(
            env_map={"token": tok_env, "url": url_env},
            cache_path=creds_path,
            op_item_id=op_id,
            keys=["long_lived_token", "token", "url"],
            required_keys=["long_lived_token"],
            force_refresh=force_refresh,
        )
        tok = (loaded.get("long_lived_token") or loaded.get("token") or "").strip()
        url = (env_url or cfg_url or loaded.get("url") or "").strip()
        if tok and url:
            return url.rstrip("/"), tok, verify_tls

    raise RuntimeError(
        f"Home Assistant credentials not configured. Set {url_env}/{tok_env}, create owner-only {creds_path} "
        "with {\"url\": \"http://...\", \"long_lived_token\": \"...\"}, or set smart_home.op_item_id in config.json."
    )


def _ssl_context(verify_tls: bool) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    if not verify_tls:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _ha_rest(
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 8.0,
) -> Any:
    url, token, verify_tls = _load_ha_creds()
    full_url = f"{url}{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    data_bytes = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(full_url, data=data_bytes, headers=headers, method=method.upper())
    ctx = _ssl_context(verify_tls) if full_url.lower().startswith("https://") else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return {}
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return raw
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        raise RuntimeError(f"HA HTTP {exc.code} on {method} {path}: {core.redact(body or str(exc))}") from exc
    except Exception as exc:
        raise RuntimeError(f"HA request failed ({method} {path}): {core.redact(str(exc))}") from exc


# ---------------------------------------------------------------------------
# Pure-Stdlib RFC 6455 WebSocket Client for Home Assistant Registry Admin APIs
# ---------------------------------------------------------------------------
def _ws_send_frame(sock: socket.socket, opcode: int, payload: bytes) -> None:
    mask = os.urandom(4)
    header = bytearray([0x80 | (opcode & 0x0F)])
    n = len(payload)
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", n))
    header.extend(mask)
    masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    sock.sendall(bytes(header) + masked)


def _ws_recv_msg(sock: socket.socket, buf: bytearray) -> Optional[Dict[str, Any]]:
    def _need(k: int) -> None:
        while len(buf) < k:
            chunk = sock.recv(65536)
            if not chunk:
                raise EOFError("WebSocket closed")
            buf.extend(chunk)

    fragments: List[bytes] = []
    while True:
        _need(2)
        b0, b1 = buf[0], buf[1]
        fin = bool(b0 & 0x80)
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        n = b1 & 0x7F
        pos = 2
        if n == 126:
            _need(4)
            n = struct.unpack("!H", buf[2:4])[0]
            pos = 4
        elif n == 127:
            _need(10)
            n = struct.unpack("!Q", buf[2:10])[0]
            pos = 10
        mkey = b""
        if masked:
            _need(pos + 4)
            mkey = bytes(buf[pos : pos + 4])
            pos += 4
        _need(pos + n)
        data = bytes(buf[pos : pos + n])
        del buf[: pos + n]
        if masked:
            data = bytes(b ^ mkey[i & 3] for i, b in enumerate(data))

        if opcode == 0x9:  # PING -> PONG
            _ws_send_frame(sock, 0xA, data)
            continue
        if opcode == 0xA:  # PONG
            continue
        if opcode == 0x8:  # CLOSE
            return None
        if opcode in (0x1, 0x2, 0x0):
            fragments.append(data)
            if fin:
                full = b"".join(fragments)
                return json.loads(full.decode("utf-8"))


def _ha_ws_batch(commands: List[Dict[str, Any]], timeout: float = 8.0) -> Dict[int, Dict[str, Any]]:
    """Execute one or more HA WebSocket commands on a single authenticated connection."""
    url, token, verify_tls = _load_ha_creds()
    parsed = urllib.parse.urlparse(url)
    is_tls = parsed.scheme.lower() == "https"
    host = parsed.hostname or ""
    if not host:
        raise RuntimeError("Invalid Home Assistant URL")
    port = parsed.port or (443 if is_tls else 80)
    base_path = (parsed.path or "").rstrip("/")
    ws_path = f"{base_path}/api/websocket"

    raw_sock = socket.create_connection((host, port), timeout=timeout)
    sock: socket.socket = raw_sock
    try:
        if is_tls:
            sock = _ssl_context(verify_tls).wrap_socket(raw_sock, server_hostname=host)
        sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        host_hdr = f"{host}:{port}" if parsed.port else host
        req = (
            f"GET {ws_path} HTTP/1.1\r\n"
            f"Host: {host_hdr}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        hdr_buf = b""
        while b"\r\n\r\n" not in hdr_buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("HA WebSocket handshake closed early")
            hdr_buf += chunk
            if len(hdr_buf) > 32768:
                raise RuntimeError("HA WebSocket handshake header too large")
        hdr_raw, rest = hdr_buf.split(b"\r\n\r\n", 1)
        status_line = hdr_raw.splitlines()[0].decode("latin-1", errors="replace")
        if "101" not in status_line:
            raise RuntimeError(f"HA WebSocket upgrade failed: {status_line}")

        buf = bytearray(rest)
        hello = _ws_recv_msg(sock, buf)
        if not hello or hello.get("type") != "auth_required":
            raise RuntimeError(f"Unexpected HA WS greeting: {hello}")
        _ws_send_frame(sock, 0x1, json.dumps({"type": "auth", "access_token": token}).encode("utf-8"))
        auth_rsp = _ws_recv_msg(sock, buf)
        if not auth_rsp or auth_rsp.get("type") != "auth_ok":
            raise RuntimeError(f"HA WebSocket authentication failed: {auth_rsp.get('message') if auth_rsp else 'closed'}")

        wanted_ids: set = set()
        for idx, cmd in enumerate(commands, start=1):
            msg = dict(cmd)
            msg["id"] = int(cmd.get("id") or idx)
            wanted_ids.add(msg["id"])
            _ws_send_frame(sock, 0x1, json.dumps(msg).encode("utf-8"))

        results: Dict[int, Dict[str, Any]] = {}
        deadline = time.monotonic() + timeout
        while len(results) < len(wanted_ids) and time.monotonic() < deadline:
            msg = _ws_recv_msg(sock, buf)
            if msg is None:
                break
            mid = msg.get("id")
            if mid in wanted_ids:
                results[int(mid)] = msg
        try:
            _ws_send_frame(sock, 0x8, b"")
        except Exception:
            pass
        return results
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _fetch_registries(force: bool = False) -> Dict[str, Any]:
    now = time.time()
    with _LOCK:
        if not force and _REGISTRY_CACHE["data"] is not None and (now - _REGISTRY_CACHE["ts"]) < _REGISTRY_TTL:
            return _REGISTRY_CACHE["data"]

    try:
        res = _ha_ws_batch(
            [
                {"id": 1, "type": "config/device_registry/list"},
                {"id": 2, "type": "config/entity_registry/list"},
                {"id": 3, "type": "config/area_registry/list"},
            ],
            timeout=8.0,
        )
        data = {
            "ws_ok": True,
            "devices": (res.get(1) or {}).get("result") or [],
            "entities": (res.get(2) or {}).get("result") or [],
            "areas": (res.get(3) or {}).get("result") or [],
        }
        with _LOCK:
            _REGISTRY_CACHE["ts"] = time.time()
            _REGISTRY_CACHE["data"] = data
        return data
    except Exception as exc:
        return {"ws_ok": False, "ws_error": core.redact(str(exc)), "devices": [], "entities": [], "areas": []}


def _invalidate_registry_cache() -> None:
    with _LOCK:
        _REGISTRY_CACHE["ts"] = 0.0
        _REGISTRY_CACHE["data"] = None


# ---------------------------------------------------------------------------
# Helpers: Formatting, Parsing, Power History & Network Enrichment
# ---------------------------------------------------------------------------
def _safe_float(val: Any, fallback: float = 0.0) -> float:
    try:
        v = float(val)
        if v != v or v in (float("inf"), float("-inf")):
            return fallback
        return v
    except (TypeError, ValueError):
        return fallback


def _pct_to_raw_brightness(pct: int) -> int:
    p = max(1, min(100, int(pct)))
    if p <= 1:
        return 1
    if p >= 100:
        return 255
    return max(1, min(255, int(round(p * 2.55))))


def _raw_to_pct_brightness(raw: Any, is_on: bool) -> int:
    if raw is None:
        return 100 if is_on else 0
    v = int(round(_safe_float(raw, 255.0 if is_on else 0.0)))
    if v <= 0:
        return 0
    if v == 1:
        return 1
    return max(1, min(100, int(round(v * 100.0 / 255.0))))


def _extract_mac(device: Dict[str, Any]) -> str:
    for conn in device.get("connections") or []:
        if isinstance(conn, (list, tuple)) and len(conn) >= 2 and str(conn[0]).lower() == "mac":
            return str(conn[1]).strip().lower()
    return ""


def _extract_ip(device: Dict[str, Any], entity_states: Dict[str, Dict[str, Any]], device_eids: List[str]) -> str:
    cfg_url = str(device.get("configuration_url") or "")
    m = _IP_IN_URL_RE.search(cfg_url)
    if m:
        return m.group(1)
    for eid in device_eids:
        if eid.endswith("_ip_address") and eid in entity_states:
            st = str(entity_states[eid].get("state") or "").strip()
            if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", st):
                return st
    return ""


def _parse_iso_utc(s: str) -> Optional[datetime]:
    txt = str(s or "").strip()
    if not txt:
        return None
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def fetch_power_history(
    sensor_ids: List[str],
    hours: int = 24,
    bucket_count: int = 24,
    force: bool = False,
) -> Dict[str, Dict[str, Any]]:
    ids = sorted({s.strip() for s in sensor_ids if s and s.strip()})
    if not ids:
        return {}
    hours = max(1, min(168, int(hours)))
    bucket_count = max(6, min(48, int(bucket_count)))
    cache_key = f"{hours}:{bucket_count}:{','.join(ids)}"
    now_ts = time.time()
    with _LOCK:
        if (
            not force
            and _HISTORY_CACHE.get("key") == cache_key
            and (now_ts - float(_HISTORY_CACHE.get("ts") or 0.0)) < _HISTORY_TTL
        ):
            return dict(_HISTORY_CACHE.get("data") or {})

    now_utc = datetime.now(timezone.utc)
    start_utc = now_utc - timedelta(hours=hours)
    start_iso = urllib.parse.quote(start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), safe="")
    filt = urllib.parse.quote(",".join(ids), safe="")
    path = f"/api/history/period/{start_iso}?filter_entity_id={filt}&minimal_response=1&no_attributes=1"
    raw = _ha_rest("GET", path, timeout=10.0)
    out: Dict[str, Dict[str, Any]] = {}
    if not isinstance(raw, list):
        return out

    total_sec = max(1.0, (now_utc - start_utc).total_seconds())
    for series in raw:
        if not isinstance(series, list) or not series:
            continue
        eid = str(series[0].get("entity_id") or "").strip()
        if not eid:
            continue
        events: List[Tuple[datetime, float]] = []
        peak = 0.0
        for pt in series:
            st = pt.get("state")
            ts = _parse_iso_utc(pt.get("last_changed") or pt.get("last_updated") or "")
            if ts is None or st in (None, "", "unknown", "unavailable"):
                continue
            val = _safe_float(st, -1.0)
            if val < 0:
                continue
            if val < 0.05:
                val = 0.0
            events.append((ts, val))
            if val > peak:
                peak = val

        events.sort(key=lambda x: x[0])
        buckets = [0.0] * bucket_count
        if events:
            ev_idx = 0
            cur_val = 0.0
            for b in range(bucket_count):
                bin_end = start_utc + timedelta(seconds=total_sec * (b + 1) / bucket_count)
                bin_max = cur_val
                saw = False
                while ev_idx < len(events) and events[ev_idx][0] <= bin_end:
                    cur_val = events[ev_idx][1]
                    if not saw or cur_val > bin_max:
                        bin_max = cur_val
                    saw = True
                    ev_idx += 1
                buckets[b] = round(bin_max if saw else cur_val, 2)

        out[eid] = {
            "entity_id": eid,
            "hours": hours,
            "buckets": buckets,
            "peak_w": round(peak, 2),
            "avg_w": round(sum(buckets) / max(1, len(buckets)), 2),
            "samples": len(events),
        }

    with _LOCK:
        _HISTORY_CACHE["key"] = cache_key
        _HISTORY_CACHE["ts"] = time.time()
        _HISTORY_CACHE["data"] = out
    return out


def _build_network_maps(
    slate: Optional[Dict[str, Any]] = None,
    zima: Optional[Dict[str, Any]] = None,
    flows: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Build MAC->Wi-Fi station and IP->network/flow lookup maps from live router & AP telemetry."""
    if slate is None or zima is None:
        cached = (core._LAST_SNAPSHOT or {}).get("data") or {}
        if slate is None:
            slate = cached.get("slate") or {}
        if zima is None:
            zima = cached.get("zima") or {}
        if flows is None:
            flows = ((cached.get("inspection") or {}).get("flows")) or []

    mac_wifi: Dict[str, Dict[str, Any]] = {}
    for st in (slate or {}).get("stations") or []:
        info = {
            "connected": True,
            "rssi_dbm": st.get("rssi_dbm"),
            "snr_db": st.get("snr") if st.get("snr") is not None else st.get("snr_db"),
            "channel": st.get("channel"),
            "tx_rate": st.get("tx_rate"),
            "rx_rate": st.get("rx_rate"),
            "phy_mode": st.get("phy_mode") or st.get("mode"),
            "band": st.get("band"),
            "iface": st.get("iface"),
            "assoc_time": st.get("assoc_time"),
        }
        for key in ("link_mac", "mld_mac", "mac"):
            mac = str(st.get(key) or "").strip().lower()
            if mac:
                mac_wifi[mac] = info

    cidrs = hcfg.get_network_cidrs()
    iot_net = cidrs.get("iot_net")
    iot_label = cidrs.get("iot_vlan_label") or "IoT VLAN"
    lan_net = cidrs.get("lan_net")

    ip_net: Dict[str, Dict[str, Any]] = {}
    for f in flows or []:
        sip = str(f.get("src_ip") or "").strip()
        dip = str(f.get("dst_ip") or "").strip()
        is_pub = f.get("dst_scope") == "public"
        if sip:
            ent = ip_net.setdefault(sip, {"lan_flows": 0, "wan_flows": 0})
            if is_pub:
                ent["wan_flows"] += 1
            else:
                ent["lan_flows"] += 1
        if dip and dip != sip:
            ent_d = ip_net.setdefault(dip, {"lan_flows": 0, "wan_flows": 0})
            if not is_pub:
                ent_d["lan_flows"] += 1

    # Also attach subnet label helper via closure-friendly dict
    meta_net = {"iot_net": iot_net, "iot_label": iot_label, "lan_net": lan_net, "flows_by_ip": ip_net}
    return mac_wifi, meta_net


def _enrich_device_network(ip: str, mac: str, mac_wifi: Dict[str, Dict[str, Any]], meta_net: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    wifi = mac_wifi.get(mac.lower()) if mac else None
    vlan = "LAN"
    if ip:
        try:
            import ipaddress
            addr = ipaddress.IPv4Address(ip)
            if meta_net.get("iot_net") and addr in meta_net["iot_net"]:
                vlan = str(meta_net.get("iot_label") or "IoT VLAN")
            elif meta_net.get("lan_net") and addr in meta_net["lan_net"]:
                vlan = "LAN"
        except Exception:
            pass
    finfo = (meta_net.get("flows_by_ip") or {}).get(ip, {"lan_flows": 0, "wan_flows": 0}) if ip else {"lan_flows": 0, "wan_flows": 0}
    net = {
        "ip": ip,
        "mac": mac,
        "vlan": vlan,
        "lan_flows": finfo["lan_flows"],
        "wan_flows": finfo["wan_flows"],
        "local_only": finfo["wan_flows"] == 0,
    }
    return wifi, net


def enrich_snapshot_network(
    sh: Dict[str, Any],
    slate: Optional[Dict[str, Any]] = None,
    zima: Optional[Dict[str, Any]] = None,
    flows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Attach live Wi-Fi RSSI/PHY and OpenWrt VLAN/WAN-flow correlation after parallel collection."""
    if not sh or not sh.get("online"):
        return sh
    mac_wifi, meta_net = _build_network_maps(slate=slate, zima=zima, flows=flows)
    all_local = True
    for group_key in ("bulbs", "plugs"):
        for dev in sh.get(group_key) or []:
            wifi_info, net_info = _enrich_device_network(dev.get("ip") or "", dev.get("mac") or "", mac_wifi, meta_net)
            if wifi_info is not None:
                dev["wifi"] = wifi_info
            dev["network"] = net_info
            if not net_info.get("local_only", True):
                all_local = False
    if isinstance(sh.get("summary"), dict):
        sh["summary"]["all_local_only"] = all_local
    return sh


def _compact_entity_record(
    eid: str,
    st_obj: Optional[Dict[str, Any]],
    reg_obj: Optional[Dict[str, Any]],
    device_name: str = "",
) -> Dict[str, Any]:
    domain = eid.split(".", 1)[0] if "." in eid else ""
    attrs = (st_obj or {}).get("attributes") or {}
    disabled_by = (reg_obj or {}).get("disabled_by")
    enabled = disabled_by is None
    raw_name = (
        (reg_obj or {}).get("name")
        or attrs.get("friendly_name")
        or (reg_obj or {}).get("original_name")
        or eid.split(".", 1)[-1].replace("_", " ").title()
    )
    short_label = str(raw_name)
    if device_name and short_label.lower().startswith(device_name.lower() + " "):
        short_label = short_label[len(device_name) + 1 :].strip()
    short_label = re.sub(r"^Kauf\s+Bulb\s+", "", short_label, flags=re.I).strip() or str(raw_name)

    keep_attrs: Dict[str, Any] = {}
    for k in (
        "min",
        "max",
        "step",
        "mode",
        "unit_of_measurement",
        "options",
        "device_class",
        "state_class",
        "supported_color_modes",
        "min_color_temp_kelvin",
        "max_color_temp_kelvin",
        "brightness",
        "color_temp_kelvin",
        "color_mode",
        "rgb_color",
        "effect",
        "effect_list",
        "installed_version",
        "latest_version",
    ):
        if k in attrs and attrs[k] is not None:
            keep_attrs[k] = attrs[k]

    state_val = (st_obj or {}).get("state") if st_obj is not None else ("disabled" if not enabled else "unknown")
    return {
        "entity_id": eid,
        "domain": domain,
        "name": str(raw_name),
        "short_label": short_label,
        "entity_category": (reg_obj or {}).get("entity_category"),
        "platform": (reg_obj or {}).get("platform"),
        "enabled": enabled,
        "disabled_by": disabled_by,
        "state": state_val,
        "available": enabled and state_val not in ("unavailable", "unknown", "disabled", None),
        "last_changed": (st_obj or {}).get("last_changed"),
        "attributes": keep_attrs,
    }


def _get_timer_remaining(entity_id: str) -> int:
    key = entity_id.strip().lower()
    with _LOCK:
        t = _TIMERS.get(key)
        if not t:
            return 0
        rem = int(round(t["ends_at"] - time.time()))
        if rem <= 0:
            _TIMERS.pop(key, None)
            return 0
        return rem


def _is_rebooting(entity_id: str) -> bool:
    key = entity_id.strip().lower()
    with _LOCK:
        until = _REBOOTING.get(key, 0.0)
        if until <= time.time():
            _REBOOTING.pop(key, None)
            return False
        return True


def _light_sort_key(item: Dict[str, Any]) -> Tuple[str, str]:
    return (str(item.get("area_name") or "zzz").lower(), str(item.get("name") or item.get("entity_id") or "").lower())


# ---------------------------------------------------------------------------
# Primary Snapshot Collector
# ---------------------------------------------------------------------------
def collect_smart_home(
    force: bool = False,
    include_history: bool = True,
    history_hours: int = 24,
    slate: Optional[Dict[str, Any]] = None,
    zima: Optional[Dict[str, Any]] = None,
    flows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    cfg = _sh_cfg()
    enabled = bool(cfg.get("enabled", False))
    prefs = load_prefs()
    base_url = str(cfg.get("base_url") or cfg.get("web_url") or "").rstrip("/")
    web_url = str(cfg.get("web_url") or base_url).rstrip("/")

    if not enabled:
        return {
            "enabled": False,
            "online": False,
            "label": str(cfg.get("label") or "Home Assistant · Smart Home"),
            "web_url": web_url,
            "summary": {
                "bulbs_on": 0,
                "bulbs_total": 0,
                "plugs_on": 0,
                "plugs_total": 0,
                "total_watts": 0.0,
                "total_amps": 0.0,
                "line_voltage": 0.0,
                "daily_kwh": 0.0,
                "daily_cost_usd": 0.0,
                "monthly_projected_usd": 0.0,
                "peak_24h_w": 0.0,
                "circuit_limit_watts": prefs["CircuitLimitWatts"],
                "circuit_load_pct": 0.0,
            },
            "bulbs": [],
            "light_groups": [],
            "plugs": [],
            "pending_devices": list(cfg.get("pending_devices") or []),
            "areas": [],
            "prefs": prefs,
            "presets": list(LIGHT_PRESETS.values()),
        }

    t0 = time.perf_counter()
    try:
        ha_cfg = _ha_rest("GET", "/api/config", timeout=6.0)
        states_list = _ha_rest("GET", "/api/states", timeout=8.0)
        rtt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    except Exception as exc:
        return {
            "enabled": True,
            "online": False,
            "label": str(cfg.get("label") or "Home Assistant · Smart Home"),
            "web_url": web_url,
            "error": core.redact(str(exc)),
            "summary": {
                "bulbs_on": 0,
                "bulbs_total": 0,
                "plugs_on": 0,
                "plugs_total": 0,
                "total_watts": 0.0,
                "total_amps": 0.0,
                "line_voltage": 0.0,
                "daily_kwh": 0.0,
                "daily_cost_usd": 0.0,
                "monthly_projected_usd": 0.0,
                "peak_24h_w": 0.0,
                "circuit_limit_watts": prefs["CircuitLimitWatts"],
                "circuit_load_pct": 0.0,
            },
            "bulbs": [],
            "light_groups": [],
            "plugs": [],
            "pending_devices": list(cfg.get("pending_devices") or []),
            "areas": [],
            "prefs": prefs,
            "presets": list(LIGHT_PRESETS.values()),
        }

    regs = _fetch_registries(force=force)
    mac_wifi, meta_net = _build_network_maps(slate=slate, zima=zima, flows=flows)

    states_by_id: Dict[str, Dict[str, Any]] = {}
    if isinstance(states_list, list):
        for st in states_list:
            eid = str(st.get("entity_id") or "").strip()
            if eid:
                states_by_id[eid] = st

    areas_by_id: Dict[str, Dict[str, Any]] = {}
    areas_list: List[Dict[str, Any]] = []
    for a in regs.get("areas") or []:
        aid = str(a.get("area_id") or "").strip()
        if aid:
            rec = {"area_id": aid, "name": str(a.get("name") or aid)}
            areas_by_id[aid] = rec
            areas_list.append(rec)
    areas_list.sort(key=lambda x: x["name"].lower())

    devices_by_id: Dict[str, Dict[str, Any]] = {}
    for d in regs.get("devices") or []:
        did = str(d.get("id") or "").strip()
        if did:
            devices_by_id[did] = d

    reg_by_eid: Dict[str, Dict[str, Any]] = {}
    eids_by_device: Dict[str, List[str]] = {}
    for e in regs.get("entities") or []:
        eid = str(e.get("entity_id") or "").strip()
        if not eid:
            continue
        reg_by_eid[eid] = e
        did = str(e.get("device_id") or "").strip()
        if did:
            eids_by_device.setdefault(did, []).append(eid)

    locked_set = set(prefs.get("LockedPlugs") or [])
    rate_kwh = float(prefs["UtilityRatePerKwh"])
    circuit_limit = float(prefs["CircuitLimitWatts"])

    bulbs: List[Dict[str, Any]] = []
    light_groups: List[Dict[str, Any]] = []
    plugs: List[Dict[str, Any]] = []
    claimed_devices: set = set()
    claimed_eids: set = set()

    # 1. Discover Light Groups first (HA light group entities list member entity_ids in attributes.entity_id)
    for eid, st in sorted(states_by_id.items()):
        if not eid.startswith("light."):
            continue
        attrs = st.get("attributes") or {}
        members = attrs.get("entity_id")
        if isinstance(members, list) and members:
            claimed_eids.add(eid)
            state_str = str(st.get("state") or "unavailable")
            is_on = state_str == "on"
            is_avail = state_str not in ("unavailable", "unknown")
            light_groups.append(
                {
                    "entity_id": eid,
                    "name": str(attrs.get("friendly_name") or eid[6:].replace("_", " ").title()),
                    "is_on": is_on,
                    "available": is_avail,
                    "brightness_pct": _raw_to_pct_brightness(attrs.get("brightness"), is_on),
                    "color_temp_kelvin": int(round(_safe_float(attrs.get("color_temp_kelvin"), 2800))),
                    "min_kelvin": int(round(_safe_float(attrs.get("min_color_temp_kelvin"), 2700))),
                    "max_kelvin": int(round(_safe_float(attrs.get("max_color_temp_kelvin"), 6500))),
                    "color_mode": str(attrs.get("color_mode") or "color_temp"),
                    "rgb_color": attrs.get("rgb_color"),
                    "members": [str(m) for m in members],
                }
            )

    # 2. Discover Physical Smart Bulbs & Smart Plugs from Device Registry (with full entity trees!)
    for did, dev in devices_by_id.items():
        dev_eids = sorted(set(eids_by_device.get(did) or []))
        if not dev_eids:
            continue

        # Identify primary light entities (not config sub-lights like Cold RGB / Warm RGB)
        primary_lights = [
            eid
            for eid in dev_eids
            if eid.startswith("light.")
            and eid not in claimed_eids
            and (reg_by_eid.get(eid) or {}).get("entity_category") is None
            and (reg_by_eid.get(eid) or {}).get("disabled_by") is None
        ]
        # Identify primary switch entities (not media_player companion switches like Sonos!)
        has_media_player = any(eid.startswith("media_player.") for eid in dev_eids)
        primary_switches = [
            eid
            for eid in dev_eids
            if eid.startswith("switch.")
            and (reg_by_eid.get(eid) or {}).get("entity_category") is None
            and (reg_by_eid.get(eid) or {}).get("disabled_by") is None
        ]
        has_power_sensor = any(
            eid.startswith("sensor.")
            and (
                eid.endswith("_power")
                or ((states_by_id.get(eid) or {}).get("attributes") or {}).get("device_class") == "power"
            )
            for eid in dev_eids
        )
        model_l = f"{dev.get('model') or ''} {dev.get('name') or ''}".lower()
        is_plug_device = (
            bool(primary_switches)
            and not has_media_player
            and not primary_lights
            and (
                has_power_sensor
                or any(h in model_l for h in _PLUG_MODEL_HINTS)
                or any(
                    ((states_by_id.get(sw) or {}).get("attributes") or {}).get("device_class") == "outlet"
                    for sw in primary_switches
                )
            )
        )

        dev_name = str(dev.get("name_by_user") or dev.get("name") or did)
        area_id = dev.get("area_id") or ""
        area_name = (areas_by_id.get(area_id) or {}).get("name") or ""
        mac = _extract_mac(dev)
        ip = _extract_ip(dev, states_by_id, dev_eids)
        wifi_info, net_info = _enrich_device_network(ip, mac, mac_wifi, meta_net)
        cfg_url = str(dev.get("configuration_url") or (f"http://{ip}" if ip else ""))
        ha_dev_url = f"{web_url}/config/devices/device/{did}" if web_url else ""

        if primary_lights:
            claimed_devices.add(did)
            primary_eid = primary_lights[0]
            claimed_eids.add(primary_eid)
            st = states_by_id.get(primary_eid) or {}
            attrs = st.get("attributes") or {}
            state_str = str(st.get("state") or "unavailable")
            is_on = state_str == "on"
            is_avail = state_str not in ("unavailable", "unknown")

            config_ents: List[Dict[str, Any]] = []
            diag_ents: List[Dict[str, Any]] = []
            for eid in dev_eids:
                if eid == primary_eid:
                    continue
                claimed_eids.add(eid)
                rec = _compact_entity_record(eid, states_by_id.get(eid), reg_by_eid.get(eid), device_name=dev_name)
                if rec["entity_category"] == "diagnostic" or rec["domain"] == "button" or eid.endswith(("_uptime", "_ip_address", "_4mib")):
                    diag_ents.append(rec)
                else:
                    config_ents.append(rec)
            config_ents.sort(key=lambda x: (not x["enabled"], x["short_label"].lower()))
            diag_ents.sort(key=lambda x: (not x["enabled"], x["short_label"].lower()))

            # Convenience quick-access fields for bulb hardware config
            fade_ent = next((e for e in config_ents if "fade" in e["entity_id"]), None)
            power_on_ent = next((e for e in config_ents if "power_on_state" in e["entity_id"]), None)
            effect_ent = next((e for e in config_ents if e["domain"] == "select" and "effect" in e["entity_id"]), None)

            bulbs.append(
                {
                    "device_id": did,
                    "entity_id": primary_eid,
                    "name": dev_name,
                    "orig_name": str(dev.get("name") or dev_name),
                    "manufacturer": str(dev.get("manufacturer") or ""),
                    "model": str(dev.get("model") or ""),
                    "sw_version": str(dev.get("sw_version") or ""),
                    "area_id": area_id,
                    "area_name": area_name,
                    "ip": ip,
                    "mac": mac,
                    "configuration_url": cfg_url,
                    "ha_device_url": ha_dev_url,
                    "wifi": wifi_info,
                    "network": net_info,
                    "is_on": is_on,
                    "available": is_avail,
                    "state": state_str,
                    "brightness_pct": _raw_to_pct_brightness(attrs.get("brightness"), is_on),
                    "color_temp_kelvin": int(round(_safe_float(attrs.get("color_temp_kelvin"), _safe_float(attrs.get("min_color_temp_kelvin"), 2800)))),
                    "min_kelvin": int(round(_safe_float(attrs.get("min_color_temp_kelvin"), 2800))),
                    "max_kelvin": int(round(_safe_float(attrs.get("max_color_temp_kelvin"), 6600))),
                    "color_mode": str(attrs.get("color_mode") or "color_temp"),
                    "supported_color_modes": list(attrs.get("supported_color_modes") or []),
                    "rgb_color": attrs.get("rgb_color"),
                    "hs_color": attrs.get("hs_color"),
                    "effect": attrs.get("effect") or (effect_ent["state"] if effect_ent and effect_ent["enabled"] else None),
                    "effect_list": attrs.get("effect_list") or ((effect_ent or {}).get("attributes") or {}).get("options") or [],
                    "last_changed": st.get("last_changed"),
                    "timer_remaining_s": _get_timer_remaining(primary_eid),
                    "default_fade_ms": _safe_float(fade_ent["state"], 0) if fade_ent and fade_ent["available"] else None,
                    "power_on_state": power_on_ent["state"] if power_on_ent and power_on_ent["available"] else None,
                    "config_entities": config_ents,
                    "diagnostic_entities": diag_ents,
                    "entities_enabled_count": 1 + sum(1 for x in config_ents + diag_ents if x["enabled"]),
                    "entities_total_count": 1 + len(config_ents) + len(diag_ents),
                }
            )

        elif is_plug_device:
            claimed_devices.add(did)
            primary_eid = primary_switches[0]
            claimed_eids.add(primary_eid)
            slug = primary_eid.split(".", 1)[1]
            st = states_by_id.get(primary_eid) or {}
            state_str = str(st.get("state") or "unavailable")
            is_on = state_str == "on"
            is_avail = state_str not in ("unavailable", "unknown")

            def _find_eid(prefix: str, suffix: str, dev_class: str = "") -> Optional[str]:
                cand = f"{prefix}.{slug}_{suffix}"
                if cand in dev_eids:
                    return cand
                for e in dev_eids:
                    if not e.startswith(prefix + "."):
                        continue
                    if e.endswith("_" + suffix):
                        return e
                    if dev_class and ((states_by_id.get(e) or {}).get("attributes") or {}).get("device_class") == dev_class:
                        return e
                return None

            power_eid = _find_eid("sensor", "power", "power")
            current_eid = _find_eid("sensor", "current", "current")
            voltage_eid = _find_eid("sensor", "voltage", "voltage")
            energy_eid = _find_eid("sensor", "total_daily_energy", "energy") or _find_eid("sensor", "energy", "energy")
            in_use_eid = _find_eid("binary_sensor", "device_in_use")
            button_eid = _find_eid("binary_sensor", "button")

            watts = max(0.0, _safe_float((states_by_id.get(power_eid or "") or {}).get("state"), 0.0))
            if watts < 0.05:
                watts = 0.0
            amps = max(0.0, _safe_float((states_by_id.get(current_eid or "") or {}).get("state"), 0.0))
            if amps < 0.005:
                amps = 0.0
            volts = max(0.0, _safe_float((states_by_id.get(voltage_eid or "") or {}).get("state"), 0.0))
            daily_kwh = max(0.0, _safe_float((states_by_id.get(energy_eid or "") or {}).get("state"), 0.0))
            va = volts * amps
            pf = round(min(1.0, watts / va), 2) if va >= 1.0 and watts >= 0.5 else None
            in_use = str((states_by_id.get(in_use_eid or "") or {}).get("state") or "").lower() == "on" or (is_on and watts >= 1.5)
            btn_pressed = str((states_by_id.get(button_eid or "") or {}).get("state") or "").lower() == "on"

            telemetry_eids = {x for x in (primary_eid, power_eid, current_eid, voltage_eid, energy_eid, in_use_eid, button_eid) if x}
            config_ents = []
            diag_ents = []
            for eid in dev_eids:
                claimed_eids.add(eid)
                if eid in telemetry_eids:
                    continue
                rec = _compact_entity_record(eid, states_by_id.get(eid), reg_by_eid.get(eid), device_name=dev_name)
                if rec["entity_category"] == "diagnostic" or rec["domain"] == "button" or eid.endswith(("_uptime", "_ip_address", "_button_press_duration")):
                    diag_ents.append(rec)
                else:
                    config_ents.append(rec)
            config_ents.sort(key=lambda x: (not x["enabled"], x["short_label"].lower()))
            diag_ents.sort(key=lambda x: (not x["enabled"], x["short_label"].lower()))

            blue_bri_ent = next((e for e in config_ents if "blue_led_brightness" in e["entity_id"]), None)
            blue_cfg_ent = next((e for e in config_ents if "blue_led_config" in e["entity_id"]), None)
            red_bri_ent = next((e for e in config_ents if "red_led_brightness" in e["entity_id"]), None)
            red_cfg_ent = next((e for e in config_ents if "red_led_config" in e["entity_id"]), None)
            boot_ent = next((e for e in config_ents if "boot_state" in e["entity_id"]), None)
            btn_cfg_ent = next((e for e in config_ents if "button_config" in e["entity_id"]), None)

            plugs.append(
                {
                    "device_id": did,
                    "entity_id": primary_eid,
                    "slug": slug,
                    "name": dev_name,
                    "orig_name": str(dev.get("name") or dev_name),
                    "manufacturer": str(dev.get("manufacturer") or ""),
                    "model": str(dev.get("model") or ""),
                    "sw_version": str(dev.get("sw_version") or ""),
                    "area_id": area_id,
                    "area_name": area_name,
                    "ip": ip,
                    "mac": mac,
                    "configuration_url": cfg_url,
                    "ha_device_url": ha_dev_url,
                    "wifi": wifi_info,
                    "network": net_info,
                    "is_on": is_on,
                    "available": is_avail,
                    "state": state_str,
                    "locked": primary_eid.lower() in locked_set,
                    "rebooting": _is_rebooting(primary_eid),
                    "timer_remaining_s": _get_timer_remaining(primary_eid) if is_on else 0,
                    "last_changed": st.get("last_changed"),
                    "power_w": round(watts, 2),
                    "current_a": round(amps, 3),
                    "voltage_v": round(volts, 1),
                    "power_factor": pf,
                    "daily_kwh": round(daily_kwh, 3),
                    "daily_cost_usd": round(daily_kwh * rate_kwh, 3),
                    "device_in_use": in_use,
                    "button_pressed": btn_pressed,
                    "power_sensor_id": power_eid,
                    "energy_sensor_id": energy_eid,
                    "boot_state": boot_ent["state"] if boot_ent and boot_ent["available"] else None,
                    "button_config": btn_cfg_ent["state"] if btn_cfg_ent and btn_cfg_ent["available"] else None,
                    "blue_led_config": blue_cfg_ent["state"] if blue_cfg_ent and blue_cfg_ent["available"] else None,
                    "blue_led_brightness": int(round(_safe_float(blue_bri_ent["state"], 75))) if blue_bri_ent and blue_bri_ent["available"] else None,
                    "red_led_config": red_cfg_ent["state"] if red_cfg_ent and red_cfg_ent["available"] else None,
                    "red_led_brightness": int(round(_safe_float(red_bri_ent["state"], 75))) if red_bri_ent and red_bri_ent["available"] else None,
                    "sparkline_24h": [0.0] * 24,
                    "peak_24h_w": round(watts, 2),
                    "avg_24h_w": 0.0,
                    "config_entities": config_ents,
                    "diagnostic_entities": diag_ents,
                    "entities_enabled_count": len(telemetry_eids) + sum(1 for x in config_ents + diag_ents if x["enabled"]),
                    "entities_total_count": len(dev_eids),
                }
            )

    # Fallback: if WebSocket registry failed, still auto-discover standalone lights & power-monitoring plugs from /api/states!
    if not regs.get("ws_ok"):
        for eid, st in sorted(states_by_id.items()):
            if eid in claimed_eids:
                continue
            attrs = st.get("attributes") or {}
            if eid.startswith("light."):
                state_str = str(st.get("state") or "unavailable")
                is_on = state_str == "on"
                bulbs.append(
                    {
                        "device_id": "",
                        "entity_id": eid,
                        "name": str(attrs.get("friendly_name") or eid[6:].replace("_", " ").title()),
                        "orig_name": eid,
                        "manufacturer": "",
                        "model": "Light",
                        "sw_version": "",
                        "area_id": "",
                        "area_name": "",
                        "ip": "",
                        "mac": "",
                        "configuration_url": "",
                        "ha_device_url": "",
                        "wifi": None,
                        "network": {"ip": "", "mac": "", "vlan": "LAN", "lan_flows": 0, "wan_flows": 0, "local_only": True},
                        "is_on": is_on,
                        "available": state_str not in ("unavailable", "unknown"),
                        "state": state_str,
                        "brightness_pct": _raw_to_pct_brightness(attrs.get("brightness"), is_on),
                        "color_temp_kelvin": int(round(_safe_float(attrs.get("color_temp_kelvin"), 2800))),
                        "min_kelvin": int(round(_safe_float(attrs.get("min_color_temp_kelvin"), 2800))),
                        "max_kelvin": int(round(_safe_float(attrs.get("max_color_temp_kelvin"), 6600))),
                        "color_mode": str(attrs.get("color_mode") or "color_temp"),
                        "supported_color_modes": list(attrs.get("supported_color_modes") or []),
                        "rgb_color": attrs.get("rgb_color"),
                        "hs_color": attrs.get("hs_color"),
                        "effect": attrs.get("effect"),
                        "effect_list": list(attrs.get("effect_list") or []),
                        "last_changed": st.get("last_changed"),
                        "timer_remaining_s": _get_timer_remaining(eid),
                        "config_entities": [],
                        "diagnostic_entities": [],
                        "entities_enabled_count": 1,
                        "entities_total_count": 1,
                    }
                )
            elif eid.startswith("switch."):
                slug = eid[7:]
                p_eid = f"sensor.{slug}_power"
                if p_eid in states_by_id:
                    state_str = str(st.get("state") or "unavailable")
                    is_on = state_str == "on"
                    watts = max(0.0, _safe_float((states_by_id.get(p_eid) or {}).get("state"), 0.0))
                    amps = max(0.0, _safe_float((states_by_id.get(f"sensor.{slug}_current") or {}).get("state"), 0.0))
                    volts = max(0.0, _safe_float((states_by_id.get(f"sensor.{slug}_voltage") or {}).get("state"), 0.0))
                    kwh = max(0.0, _safe_float((states_by_id.get(f"sensor.{slug}_total_daily_energy") or {}).get("state"), 0.0))
                    plugs.append(
                        {
                            "device_id": "",
                            "entity_id": eid,
                            "slug": slug,
                            "name": str(attrs.get("friendly_name") or slug.replace("_", " ").title()),
                            "orig_name": slug,
                            "manufacturer": "",
                            "model": "Smart Plug",
                            "sw_version": "",
                            "area_id": "",
                            "area_name": "",
                            "ip": "",
                            "mac": "",
                            "configuration_url": "",
                            "ha_device_url": "",
                            "wifi": None,
                            "network": {"ip": "", "mac": "", "vlan": "LAN", "lan_flows": 0, "wan_flows": 0, "local_only": True},
                            "is_on": is_on,
                            "available": state_str not in ("unavailable", "unknown"),
                            "state": state_str,
                            "locked": eid.lower() in locked_set,
                            "rebooting": _is_rebooting(eid),
                            "timer_remaining_s": _get_timer_remaining(eid) if is_on else 0,
                            "last_changed": st.get("last_changed"),
                            "power_w": round(0.0 if watts < 0.05 else watts, 2),
                            "current_a": round(0.0 if amps < 0.005 else amps, 3),
                            "voltage_v": round(volts, 1),
                            "power_factor": None,
                            "daily_kwh": round(kwh, 3),
                            "daily_cost_usd": round(kwh * rate_kwh, 3),
                            "device_in_use": is_on and watts >= 1.5,
                            "button_pressed": False,
                            "power_sensor_id": p_eid,
                            "energy_sensor_id": f"sensor.{slug}_total_daily_energy",
                            "sparkline_24h": [0.0] * 24,
                            "peak_24h_w": round(watts, 2),
                            "avg_24h_w": 0.0,
                            "config_entities": [],
                            "diagnostic_entities": [],
                            "entities_enabled_count": 1,
                            "entities_total_count": 1,
                        }
                    )

    bulbs.sort(key=_light_sort_key)
    light_groups.sort(key=lambda x: x["name"].lower())
    plugs.sort(key=lambda x: str(x.get("name") or x.get("entity_id")).lower())

    # 3. Power History Sparklines (24h cached 45s)
    room_sparkline = [0.0] * 24
    history_peak_w = 0.0
    if include_history and plugs:
        power_ids = [p["power_sensor_id"] for p in plugs if p.get("power_sensor_id")]
        try:
            hist_map = fetch_power_history(power_ids, hours=history_hours, bucket_count=24, force=force)
            for p in plugs:
                psid = p.get("power_sensor_id")
                if psid and psid in hist_map:
                    ser = hist_map[psid]
                    bks = list(ser["buckets"])
                    if bks and p["power_w"] > bks[-1]:
                        bks[-1] = p["power_w"]
                    p["sparkline_24h"] = bks
                    p["peak_24h_w"] = round(max(ser["peak_w"], p["power_w"]), 2)
                    p["avg_24h_w"] = ser["avg_w"]
                    for i, v in enumerate(bks[:24]):
                        room_sparkline[i] = round(room_sparkline[i] + v, 2)
            history_peak_w = max(room_sparkline) if room_sparkline else 0.0
        except Exception:
            pass

    # 4. Complete HA Entity Explorer list (compact, includes enabled & disabled across all HA devices)
    all_entity_ids = sorted(set(states_by_id.keys()) | set(reg_by_eid.keys()))
    all_entities: List[Dict[str, Any]] = []
    for eid in all_entity_ids:
        reg_obj = reg_by_eid.get(eid)
        did = str((reg_obj or {}).get("device_id") or "")
        dev = devices_by_id.get(did) or {}
        dname = str(dev.get("name_by_user") or dev.get("name") or "")
        rec = _compact_entity_record(eid, states_by_id.get(eid), reg_obj, device_name=dname)
        rec["device_id"] = did
        rec["device_name"] = dname
        rec["area_id"] = (reg_obj or {}).get("area_id") or dev.get("area_id") or ""
        rec["area_name"] = (areas_by_id.get(rec["area_id"]) or {}).get("name") or ""
        all_entities.append(rec)

    # 5. HA System Updates & Metadata
    updates = []
    for eid, st in sorted(states_by_id.items()):
        if eid.startswith("update."):
            attrs = st.get("attributes") or {}
            updates.append(
                {
                    "entity_id": eid,
                    "name": attrs.get("friendly_name") or eid,
                    "update_available": st.get("state") == "on",
                    "installed_version": attrs.get("installed_version"),
                    "latest_version": attrs.get("latest_version"),
                    "in_progress": bool(attrs.get("in_progress")),
                }
            )

    # 6. Pending Devices (filter out any that have now come online in HA by IP or MAC!)
    live_ips = {d["ip"] for d in bulbs + plugs if d.get("ip")}
    live_macs = {d["mac"].lower() for d in bulbs + plugs if d.get("mac")}
    pending_devices = []
    for pd in cfg.get("pending_devices") or []:
        if not isinstance(pd, dict):
            continue
        pip = str(pd.get("ip") or "").strip()
        pmac = str(pd.get("mac") or "").strip().lower()
        if (pip and pip in live_ips) or (pmac and pmac in live_macs):
            continue
        pending_devices.append(dict(pd))

    # 7. Aggregate Metrics & Lighting Summary
    total_w = round(sum(p["power_w"] for p in plugs), 2)
    total_a = round(sum(p["current_a"] for p in plugs), 3)
    volts_list = [p["voltage_v"] for p in plugs if p["available"] and p["voltage_v"] > 50.0]
    line_v = round(sum(volts_list) / len(volts_list), 1) if volts_list else 0.0
    daily_kwh = round(sum(p["daily_kwh"] for p in plugs), 3)
    daily_cost = round(daily_kwh * rate_kwh, 3)
    monthly_basis = daily_kwh if daily_kwh > 0.01 else (total_w / 1000.0 * 24.0)
    monthly_usd = round(monthly_basis * 30.0 * rate_kwh, 2)
    peak_w = round(max(history_peak_w, total_w), 2)
    if room_sparkline and total_w > room_sparkline[-1]:
        room_sparkline[-1] = total_w

    on_bulbs = [b for b in bulbs if b["is_on"]]
    master_bri = int(round(sum(b["brightness_pct"] for b in on_bulbs) / len(on_bulbs))) if on_bulbs else 10
    rgb_bulb = next((b for b in on_bulbs if b.get("color_mode") == "rgb" and b.get("rgb_color")), None)
    master_mode = "rgb" if rgb_bulb else "color_temp"
    master_kelvin = (
        int(round(sum(b["color_temp_kelvin"] for b in on_bulbs) / len(on_bulbs)))
        if on_bulbs and not rgb_bulb
        else 2800
    )
    master_rgb = rgb_bulb["rgb_color"] if rgb_bulb else None

    blue_leds = [p for p in plugs if p.get("blue_led_config") is not None or p.get("blue_led_brightness") is not None]
    plug_leds_blackout = bool(blue_leds) and all(
        (p.get("blue_led_config") == "No Automation" or (p.get("blue_led_brightness") or 75) <= 5) for p in blue_leds
    )

    return {
        "enabled": True,
        "online": True,
        "generated_at": core.utc_now_iso(),
        "rtt_ms": rtt_ms,
        "label": str(cfg.get("label") or "Home Assistant · Smart Home"),
        "web_url": web_url,
        "ws_registry_ok": bool(regs.get("ws_ok")),
        "ws_error": regs.get("ws_error", ""),
        "ha_info": {
            "version": ha_cfg.get("version") if isinstance(ha_cfg, dict) else "",
            "location_name": ha_cfg.get("location_name") if isinstance(ha_cfg, dict) else "",
            "time_zone": ha_cfg.get("time_zone") if isinstance(ha_cfg, dict) else "",
            "updates": updates,
            "total_entities": len(all_entities),
            "enabled_entities": sum(1 for e in all_entities if e["enabled"]),
            "disabled_entities": sum(1 for e in all_entities if not e["enabled"]),
            "total_devices": len(devices_by_id),
        },
        "summary": {
            "bulbs_on": len(on_bulbs),
            "bulbs_total": len(bulbs),
            "plugs_on": sum(1 for p in plugs if p["is_on"]),
            "plugs_total": len(plugs),
            "plugs_locked": sum(1 for p in plugs if p["locked"]),
            "plugs_in_use": sum(1 for p in plugs if p["device_in_use"]),
            "pending_total": len(pending_devices),
            "master_brightness_pct": master_bri,
            "master_kelvin": master_kelvin,
            "master_mode": master_mode,
            "master_rgb": master_rgb,
            "total_watts": total_w,
            "total_amps": total_a,
            "line_voltage": line_v,
            "daily_kwh": daily_kwh,
            "daily_cost_usd": daily_cost,
            "monthly_projected_usd": monthly_usd,
            "peak_24h_w": peak_w,
            "circuit_limit_watts": circuit_limit,
            "circuit_load_pct": round(min(100.0, (total_w / max(1.0, circuit_limit)) * 100.0), 1),
            "plug_leds_blackout": plug_leds_blackout,
            "all_local_only": all(
                (d.get("network") or {}).get("local_only", True) for d in (bulbs + plugs)
            ),
        },
        "room_sparkline_24h": room_sparkline,
        "bulbs": bulbs,
        "light_groups": light_groups,
        "plugs": plugs,
        "pending_devices": pending_devices,
        "areas": areas_list,
        "all_entities": all_entities,
        "prefs": prefs,
        "presets": list(LIGHT_PRESETS.values()),
    }


# ---------------------------------------------------------------------------
# Action Controllers: Lights, Plugs, Config & Registry
# ---------------------------------------------------------------------------
def _normalize_entity_ids(raw: Any, default_ids: List[str]) -> List[str]:
    if raw is None or raw == "" or raw == "all":
        return list(default_ids)
    if isinstance(raw, str):
        items = [x.strip() for x in raw.split(",") if x.strip()]
    elif isinstance(raw, list):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        return list(default_ids)
    if "all" in [x.lower() for x in items]:
        return list(default_ids)
    return [x for x in items if _ENTITY_ID_RE.match(x)]


def control_lights(action: str, **kwargs: Any) -> Dict[str, Any]:
    try:
        snap = collect_smart_home(force=False, include_history=False)
        if not snap.get("online"):
            return {"ok": False, "error": snap.get("error") or "Home Assistant offline"}

        all_bulb_ids = [b["entity_id"] for b in snap.get("bulbs") or []]
        targets = _normalize_entity_ids(kwargs.get("entity_ids") or kwargs.get("entity_id"), all_bulb_ids)
        if not targets and action not in ("all_off", "all_on", "preset"):
            return {"ok": False, "error": "No valid light entity_ids found"}

        transition = kwargs.get("transition")
        t_val = max(0.0, min(60.0, float(transition))) if transition is not None and str(transition) != "" else None

        if action in ("all_off", "turn_off"):
            t_ids = all_bulb_ids if action == "all_off" else targets
            payload: Dict[str, Any] = {"entity_id": t_ids}
            if t_val and t_val > 0:
                payload["transition"] = t_val
            _ha_rest("POST", "/api/services/light/turn_off", payload)
            return {"ok": True, "action": action, "entity_ids": t_ids}

        if action == "toggle":
            payload = {"entity_id": targets}
            if t_val and t_val > 0:
                payload["transition"] = t_val
            _ha_rest("POST", "/api/services/light/toggle", payload)
            return {"ok": True, "action": action, "entity_ids": targets}

        if action == "preset":
            pid = str(kwargs.get("preset") or "").strip().lower()
            preset = LIGHT_PRESETS.get(pid)
            if not preset:
                return {"ok": False, "error": f"Unknown preset '{pid}'. Valid: {', '.join(LIGHT_PRESETS)}"}
            t_ids = _normalize_entity_ids(kwargs.get("entity_ids") or kwargs.get("entity_id"), all_bulb_ids)
            payload = {
                "entity_id": t_ids,
                "brightness": _pct_to_raw_brightness(preset["brightness_pct"]),
            }
            if preset.get("rgb"):
                payload["rgb_color"] = preset["rgb"]
            elif preset.get("kelvin"):
                payload["color_temp_kelvin"] = preset["kelvin"]
            if t_val and t_val > 0:
                payload["transition"] = t_val
            _ha_rest("POST", "/api/services/light/turn_on", payload)

            led_note = ""
            prefs = load_prefs()
            sync_leds = kwargs.get("sync_plug_leds")
            if sync_leds is None:
                sync_leds = bool(prefs.get("NightBlackoutPlugLeds", True))
            if sync_leds and snap.get("plugs"):
                if pid == "night":
                    control_plugs("set_leds", led_mode="night_blackout")
                    led_note = " · plug LEDs blacked out"
                elif pid in ("bright", "daylight"):
                    control_plugs("set_leds", led_mode="restore")
                    led_note = " · plug LEDs restored (75%)"
            return {"ok": True, "action": "preset", "preset": pid, "entity_ids": t_ids, "note": f"{preset['label']} ({preset['subtitle']}){led_note}"}

        if action == "swatch":
            sw_id = str(kwargs.get("swatch") or "").strip().lower()
            sw = COLOR_SWATCHES.get(sw_id)
            if not sw:
                return {"ok": False, "error": f"Unknown swatch '{sw_id}'. Valid: {', '.join(COLOR_SWATCHES)}"}
            on_ids = [b["entity_id"] for b in snap.get("bulbs") or [] if b.get("is_on")]
            t_ids = _normalize_entity_ids(kwargs.get("entity_ids") or kwargs.get("entity_id"), on_ids or all_bulb_ids)
            payload = {"entity_id": t_ids}
            if kwargs.get("brightness_pct") is not None:
                payload["brightness"] = _pct_to_raw_brightness(int(kwargs["brightness_pct"]))
            if sw.get("rgb"):
                payload["rgb_color"] = sw["rgb"]
            elif sw.get("kelvin"):
                payload["color_temp_kelvin"] = sw["kelvin"]
            if t_val and t_val > 0:
                payload["transition"] = t_val
            _ha_rest("POST", "/api/services/light/turn_on", payload)
            return {"ok": True, "action": "swatch", "swatch": sw_id, "label": sw["label"], "entity_ids": t_ids}

        if action in ("all_on", "turn_on", "set_color", "set_effect"):
            t_ids = all_bulb_ids if action == "all_on" else targets
            payload = {"entity_id": t_ids}
            if kwargs.get("brightness_pct") is not None:
                payload["brightness"] = _pct_to_raw_brightness(int(kwargs["brightness_pct"]))
            rgb = kwargs.get("rgb") or kwargs.get("rgb_color")
            if isinstance(rgb, list) and len(rgb) == 3:
                payload["rgb_color"] = [max(0, min(255, int(c))) for c in rgb]
            elif kwargs.get("kelvin") is not None or kwargs.get("color_temp_kelvin") is not None:
                k_val = int(kwargs.get("kelvin") if kwargs.get("kelvin") is not None else kwargs["color_temp_kelvin"])
                payload["color_temp_kelvin"] = max(2000, min(7000, k_val))
            if kwargs.get("effect"):
                payload["effect"] = str(kwargs["effect"])
            if t_val and t_val > 0:
                payload["transition"] = t_val
            _ha_rest("POST", "/api/services/light/turn_on", payload)
            return {"ok": True, "action": action, "entity_ids": t_ids, "applied": {k: v for k, v in payload.items() if k != "entity_id"}}

        return {"ok": False, "error": f"Unknown light action: {action}"}
    except Exception as exc:
        return {"ok": False, "error": core.redact(str(exc))}


def _cancel_timer_unlocked(entity_id: str) -> None:
    key = entity_id.strip().lower()
    old = _TIMERS.pop(key, None)
    if old and old.get("timer"):
        try:
            old["timer"].cancel()
        except Exception:
            pass


def _schedule_auto_off(entity_id: str, minutes: int) -> Dict[str, Any]:
    mins = max(1, min(720, int(minutes)))
    secs = mins * 60
    key = entity_id.strip().lower()
    domain = "light" if key.startswith("light.") else "switch"

    def _fire() -> None:
        with _LOCK:
            _TIMERS.pop(key, None)
        try:
            _ha_rest("POST", f"/api/services/{domain}/turn_off", {"entity_id": [entity_id]}, timeout=8.0)
        except Exception:
            pass

    t = threading.Timer(secs, _fire)
    t.daemon = True
    with _LOCK:
        _cancel_timer_unlocked(entity_id)
        _TIMERS[key] = {"entity_id": entity_id, "ends_at": time.time() + secs, "duration_s": secs, "timer": t}
    t.start()
    return {"ok": True, "entity_id": entity_id, "minutes": mins, "ends_at_epoch": int(time.time() + secs)}


def control_plugs(action: str, **kwargs: Any) -> Dict[str, Any]:
    try:
        prefs = load_prefs()
        locked_set = set(prefs.get("LockedPlugs") or [])

        if action == "update_prefs":
            patch: Dict[str, Any] = {}
            if kwargs.get("utility_rate_per_kwh") is not None:
                rate = float(kwargs["utility_rate_per_kwh"])
                if not (0.01 <= rate <= 5.0):
                    return {"ok": False, "error": "utility_rate_per_kwh must be between 0.01 and 5.0"}
                patch["UtilityRatePerKwh"] = round(rate, 4)
            if kwargs.get("circuit_limit_watts") is not None:
                lim = float(kwargs["circuit_limit_watts"])
                if not (500 <= lim <= 15000):
                    return {"ok": False, "error": "circuit_limit_watts must be between 500 and 15000"}
                patch["CircuitLimitWatts"] = round(lim, 1)
            if kwargs.get("night_blackout_plug_leds") is not None:
                patch["NightBlackoutPlugLeds"] = bool(kwargs["night_blackout_plug_leds"])
            saved = save_prefs(patch)
            return {"ok": True, "action": "update_prefs", "prefs": saved}

        snap = collect_smart_home(force=False, include_history=False)
        if not snap.get("online"):
            return {"ok": False, "error": snap.get("error") or "Home Assistant offline"}

        plugs = snap.get("plugs") or []
        plug_by_id = {p["entity_id"].lower(): p for p in plugs}
        all_plug_ids = [p["entity_id"] for p in plugs]
        force = bool(kwargs.get("force", False))

        if action == "set_lock":
            t_ids = _normalize_entity_ids(kwargs.get("entity_ids") or kwargs.get("entity_id"), [])
            if not t_ids:
                return {"ok": False, "error": "Specify entity_id to lock/unlock"}
            locked = kwargs.get("locked")
            for eid in t_ids:
                k = eid.lower()
                next_l = (k not in locked_set) if locked is None else bool(locked)
                if next_l:
                    locked_set.add(k)
                    with _LOCK:
                        _cancel_timer_unlocked(eid)
                else:
                    locked_set.discard(k)
            saved = save_prefs({"LockedPlugs": sorted(locked_set)})
            return {"ok": True, "action": "set_lock", "locked_plugs": saved["LockedPlugs"]}

        if action == "set_timer":
            eid = str(kwargs.get("entity_id") or "").strip()
            if not eid or not _ENTITY_ID_RE.match(eid):
                return {"ok": False, "error": "Valid entity_id required"}
            if eid.lower() in locked_set and not force:
                return {"ok": False, "error": f"{eid} is Safety Locked — unlock before setting an Auto-Off timer"}
            mins = int(kwargs.get("minutes") or 30)
            return _schedule_auto_off(eid, mins)

        if action == "cancel_timer":
            eid = str(kwargs.get("entity_id") or "").strip()
            if not eid:
                return {"ok": False, "error": "entity_id required"}
            with _LOCK:
                _cancel_timer_unlocked(eid)
            return {"ok": True, "action": "cancel_timer", "entity_id": eid}

        if action == "vampire_off":
            thresh = max(0.1, min(100.0, float(kwargs.get("threshold_w") or 5.0)))
            victims = [
                p["entity_id"]
                for p in plugs
                if p.get("is_on") and not p.get("locked") and float(p.get("power_w") or 0.0) < thresh
            ]
            if not victims:
                return {"ok": True, "action": "vampire_off", "turned_off": [], "message": f"No unlocked ON plugs drawing < {thresh}W"}
            _ha_rest("POST", "/api/services/switch/turn_off", {"entity_id": victims})
            for eid in victims:
                with _LOCK:
                    _cancel_timer_unlocked(eid)
            return {"ok": True, "action": "vampire_off", "turned_off": victims, "threshold_w": thresh}

        if action == "set_leds":
            mode = str(kwargs.get("led_mode") or "").strip().lower()
            blue_bri = kwargs.get("blue_brightness")
            red_bri = kwargs.get("red_brightness")
            t_plugs = _normalize_entity_ids(kwargs.get("entity_ids") or kwargs.get("entity_id"), all_plug_ids)
            sel_plugs = [plug_by_id[eid.lower()] for eid in t_plugs if eid.lower() in plug_by_id]
            updated: List[str] = []

            for p in sel_plugs:
                cfg_ents = p.get("config_entities") or []
                blue_cfg = next((e for e in cfg_ents if "blue_led_config" in e["entity_id"] and e["enabled"]), None)
                red_cfg = next((e for e in cfg_ents if "red_led_config" in e["entity_id"] and e["enabled"]), None)
                blue_num = next((e for e in cfg_ents if "blue_led_brightness" in e["entity_id"] and e["enabled"]), None)
                red_num = next((e for e in cfg_ents if "red_led_brightness" in e["entity_id"] and e["enabled"]), None)

                if mode in ("off", "night_blackout"):
                    if blue_cfg and "No Automation" in ((blue_cfg.get("attributes") or {}).get("options") or []):
                        _ha_rest("POST", "/api/services/select/select_option", {"entity_id": blue_cfg["entity_id"], "option": "No Automation"})
                        updated.append(blue_cfg["entity_id"])
                    if red_cfg and mode == "off" and "No Automation" in ((red_cfg.get("attributes") or {}).get("options") or []):
                        _ha_rest("POST", "/api/services/select/select_option", {"entity_id": red_cfg["entity_id"], "option": "No Automation"})
                        updated.append(red_cfg["entity_id"])
                    if blue_num:
                        lo = float((blue_num.get("attributes") or {}).get("min") or 1.0)
                        _ha_rest("POST", "/api/services/number/set_value", {"entity_id": blue_num["entity_id"], "value": lo})
                        updated.append(blue_num["entity_id"])
                elif mode in ("on", "restore"):
                    if blue_cfg and "Power Status" in ((blue_cfg.get("attributes") or {}).get("options") or []):
                        _ha_rest("POST", "/api/services/select/select_option", {"entity_id": blue_cfg["entity_id"], "option": "Power Status"})
                        updated.append(blue_cfg["entity_id"])
                    if red_cfg and "Error Status" in ((red_cfg.get("attributes") or {}).get("options") or []):
                        _ha_rest("POST", "/api/services/select/select_option", {"entity_id": red_cfg["entity_id"], "option": "Error Status"})
                        updated.append(red_cfg["entity_id"])
                    if blue_num:
                        _ha_rest("POST", "/api/services/number/set_value", {"entity_id": blue_num["entity_id"], "value": float(blue_bri if blue_bri is not None else 75)})
                        updated.append(blue_num["entity_id"])
                elif mode == "dim":
                    if blue_cfg and "Power Status" in ((blue_cfg.get("attributes") or {}).get("options") or []):
                        _ha_rest("POST", "/api/services/select/select_option", {"entity_id": blue_cfg["entity_id"], "option": "Power Status"})
                    if blue_num:
                        _ha_rest("POST", "/api/services/number/set_value", {"entity_id": blue_num["entity_id"], "value": 10.0})
                        updated.append(blue_num["entity_id"])
                else:
                    if blue_bri is not None and blue_num:
                        lo = float((blue_num.get("attributes") or {}).get("min") or 1.0)
                        hi = float((blue_num.get("attributes") or {}).get("max") or 100.0)
                        val = max(lo, min(hi, float(blue_bri)))
                        _ha_rest("POST", "/api/services/number/set_value", {"entity_id": blue_num["entity_id"], "value": val})
                        updated.append(blue_num["entity_id"])
                    if red_bri is not None and red_num:
                        lo = float((red_num.get("attributes") or {}).get("min") or 1.0)
                        hi = float((red_num.get("attributes") or {}).get("max") or 100.0)
                        val = max(lo, min(hi, float(red_bri)))
                        _ha_rest("POST", "/api/services/number/set_value", {"entity_id": red_num["entity_id"], "value": val})
                        updated.append(red_num["entity_id"])

            return {"ok": True, "action": "set_leds", "mode": mode or "custom", "updated_entities": updated}

        if action == "power_cycle":
            t_ids = _normalize_entity_ids(kwargs.get("entity_ids") or kwargs.get("entity_id"), [])
            if not t_ids:
                return {"ok": False, "error": "Specify entity_id to power-cycle"}
            blocked = [eid for eid in t_ids if eid.lower() in locked_set and not force]
            if blocked:
                return {"ok": False, "error": f"Refusing to power-cycle Safety Locked plug(s): {', '.join(blocked)}. Unlock first or pass force=true."}
            delay_s = max(2, min(30, int(kwargs.get("delay_s") or 5)))
            _ha_rest("POST", "/api/services/switch/turn_off", {"entity_id": t_ids})
            until = time.time() + delay_s
            with _LOCK:
                for eid in t_ids:
                    _REBOOTING[eid.lower()] = until
                    _cancel_timer_unlocked(eid)

            def _resume() -> None:
                time.sleep(delay_s)
                try:
                    for attempt in range(5):
                        try:
                            _ha_rest("POST", "/api/services/switch/turn_on", {"entity_id": t_ids}, timeout=8.0)
                            break
                        except Exception:
                            if attempt < 4:
                                time.sleep(2 ** attempt)
                finally:
                    with _LOCK:
                        for eid in t_ids:
                            _REBOOTING.pop(eid.lower(), None)

            # Not a daemon thread: if the hub is closed meanwhile, it still turns the plug back on before it exits.
            threading.Thread(target=_resume, daemon=False).start()
            return {"ok": True, "action": "power_cycle", "entity_ids": t_ids, "delay_s": delay_s}

        if action in ("all_on", "all_off", "turn_on", "turn_off", "toggle"):
            t_ids = all_plug_ids if action in ("all_on", "all_off") else _normalize_entity_ids(kwargs.get("entity_ids") or kwargs.get("entity_id"), all_plug_ids)
            if not t_ids:
                return {"ok": False, "error": "No valid plug entity_ids"}
            # Safety lock guards any turn_off / toggle-to-off operation unless force=true
            safe_ids: List[str] = []
            skipped_locked: List[str] = []
            for eid in t_ids:
                p = plug_by_id.get(eid.lower())
                is_locked = eid.lower() in locked_set
                will_off = action in ("all_off", "turn_off") or (action == "toggle" and (p is None or p.get("is_on")))
                if is_locked and will_off and not force:
                    skipped_locked.append(eid)
                else:
                    safe_ids.append(eid)
            if not safe_ids:
                return {"ok": False, "error": f"Safety Lock active on {', '.join(skipped_locked)} — unlock first or pass force=true."}
            svc = "turn_on" if action in ("all_on", "turn_on") else ("turn_off" if action in ("all_off", "turn_off") else "toggle")
            _ha_rest("POST", f"/api/services/switch/{svc}", {"entity_id": safe_ids})
            if svc == "turn_off":
                with _LOCK:
                    for eid in safe_ids:
                        _cancel_timer_unlocked(eid)
            return {"ok": True, "action": action, "entity_ids": safe_ids, "skipped_locked": skipped_locked}

        return {"ok": False, "error": f"Unknown plug action: {action}"}
    except Exception as exc:
        return {"ok": False, "error": core.redact(str(exc))}


def configure_entity(action: str, **kwargs: Any) -> Dict[str, Any]:
    """Home Assistant-level hardware entity config, device/entity registry editing, history & logbook."""
    try:
        if action == "set_number":
            eid = str(kwargs.get("entity_id") or "").strip()
            if not eid.startswith("number.") or not _ENTITY_ID_RE.match(eid):
                return {"ok": False, "error": "Valid number.<id> entity_id required"}
            val = float(kwargs["value"])
            # Clamp cleanly to HA's reported min/max if available
            try:
                st = _ha_rest("GET", f"/api/states/{eid}", timeout=5.0)
                attrs = (st or {}).get("attributes") or {}
                if attrs.get("min") is not None:
                    val = max(float(attrs["min"]), val)
                if attrs.get("max") is not None:
                    val = min(float(attrs["max"]), val)
            except Exception:
                pass
            _ha_rest("POST", "/api/services/number/set_value", {"entity_id": eid, "value": val})
            return {"ok": True, "action": action, "entity_id": eid, "value": val}

        if action == "select_option":
            eid = str(kwargs.get("entity_id") or "").strip()
            opt = str(kwargs.get("option") or "").strip()
            if not eid.startswith("select.") or not _ENTITY_ID_RE.match(eid) or not opt:
                return {"ok": False, "error": "Valid select.<id> entity_id and option required"}
            _ha_rest("POST", "/api/services/select/select_option", {"entity_id": eid, "option": opt})
            return {"ok": True, "action": action, "entity_id": eid, "option": opt}

        if action == "set_switch":
            eid = str(kwargs.get("entity_id") or "").strip()
            if not eid.startswith("switch.") or not _ENTITY_ID_RE.match(eid):
                return {"ok": False, "error": "Valid switch.<id> entity_id required"}
            svc = "turn_on" if bool(kwargs.get("enabled", True)) else "turn_off"
            _ha_rest("POST", f"/api/services/switch/{svc}", {"entity_id": eid})
            return {"ok": True, "action": action, "entity_id": eid, "enabled": svc == "turn_on"}

        if action == "press_button":
            eid = str(kwargs.get("entity_id") or "").strip()
            if not eid.startswith("button.") or not _ENTITY_ID_RE.match(eid):
                return {"ok": False, "error": "Valid button.<id> entity_id required"}
            if ("restart" in eid or "reboot" in eid or "factory" in eid or "reset" in eid) and not bool(kwargs.get("confirm", False)):
                return {"ok": False, "error": f"Pressing {eid} restarts/resets device firmware; pass confirm=true to proceed."}
            _ha_rest("POST", "/api/services/button/press", {"entity_id": eid})
            return {"ok": True, "action": action, "entity_id": eid}

        if action == "update_device":
            did = str(kwargs.get("device_id") or "").strip()
            if not did:
                return {"ok": False, "error": "device_id required"}
            cmd: Dict[str, Any] = {"id": 1, "type": "config/device_registry/update", "device_id": did}
            if "name_by_user" in kwargs:
                nm = str(kwargs.get("name_by_user") or "").strip()
                cmd["name_by_user"] = nm if nm else None
            if "area_id" in kwargs:
                aid = str(kwargs.get("area_id") or "").strip()
                cmd["area_id"] = aid if aid else None
            rsp = _ha_ws_batch([cmd], timeout=8.0).get(1) or {}
            if not rsp.get("success"):
                return {"ok": False, "error": str((rsp.get("error") or {}).get("message") or "HA device update failed")}
            _invalidate_registry_cache()
            return {"ok": True, "action": action, "device": rsp.get("result")}

        if action == "update_entity":
            eid = str(kwargs.get("entity_id") or "").strip()
            if not eid or not _ENTITY_ID_RE.match(eid):
                return {"ok": False, "error": "Valid entity_id required"}
            cmd = {"id": 1, "type": "config/entity_registry/update", "entity_id": eid}
            if "enabled" in kwargs and kwargs["enabled"] is not None:
                cmd["disabled_by"] = None if bool(kwargs["enabled"]) else "user"
            if "name" in kwargs:
                nm = str(kwargs.get("name") or "").strip()
                cmd["name"] = nm if nm else None
            if "icon" in kwargs:
                ic = str(kwargs.get("icon") or "").strip()
                cmd["icon"] = ic if ic else None
            if "area_id" in kwargs:
                aid = str(kwargs.get("area_id") or "").strip()
                cmd["area_id"] = aid if aid else None
            rsp = _ha_ws_batch([cmd], timeout=8.0).get(1) or {}
            if not rsp.get("success"):
                return {"ok": False, "error": str((rsp.get("error") or {}).get("message") or "HA entity update failed")}
            _invalidate_registry_cache()
            return {"ok": True, "action": action, "entity": rsp.get("result")}

        if action == "call_service":
            domain = str(kwargs.get("domain") or "").strip().lower()
            service = str(kwargs.get("service") or "").strip().lower()
            if not _DOMAIN_RE.match(domain) or not _SERVICE_RE.match(service):
                return {"ok": False, "error": "Valid domain and service required"}
            # Guard destructive HA host actions
            if domain == "homeassistant" and service in ("stop", "restart") and not bool(kwargs.get("confirm", False)):
                return {"ok": False, "error": f"Calling {domain}.{service} requires confirm=true."}
            data = dict(kwargs.get("service_data") or {})
            if kwargs.get("entity_id") and "entity_id" not in data:
                data["entity_id"] = kwargs["entity_id"]
            res = _ha_rest("POST", f"/api/services/{domain}/{service}", data, timeout=12.0)
            return {"ok": True, "action": action, "domain": domain, "service": service, "result_count": len(res) if isinstance(res, list) else 1}

        if action == "bulk_apply_config":
            dtype = str(kwargs.get("device_type") or "").strip().lower()
            setting = str(kwargs.get("setting") or "").strip().lower()
            value = kwargs.get("value")
            if dtype not in ("bulbs", "plugs"):
                return {"ok": False, "error": "device_type must be 'bulbs' or 'plugs'"}
            snap = collect_smart_home(force=True, include_history=False)
            devs = snap.get(dtype) or []
            applied: List[Dict[str, Any]] = []
            errors: List[str] = []

            if setting == "enable_diagnostics":
                # Enable helpful diagnostic entities (ip_address, uptime, restart_firmware, use_threshold) across fleet
                suffixes = ("_ip_address", "_uptime", "_restart_firmware")
                if dtype == "plugs":
                    suffixes = suffixes + ("_use_threshold",)
                cmds = []
                idx = 1
                target_eids = []
                for d in devs:
                    for e in (d.get("config_entities") or []) + (d.get("diagnostic_entities") or []):
                        if not e.get("enabled") and any(e["entity_id"].endswith(s) for s in suffixes):
                            cmds.append({"id": idx, "type": "config/entity_registry/update", "entity_id": e["entity_id"], "disabled_by": None})
                            target_eids.append(e["entity_id"])
                            idx += 1
                if cmds:
                    rsps = _ha_ws_batch(cmds, timeout=12.0)
                    _invalidate_registry_cache()
                    for i, eid in enumerate(target_eids, start=1):
                        if (rsps.get(i) or {}).get("success"):
                            applied.append({"entity_id": eid, "enabled": True})
                        else:
                            errors.append(eid)
                return {"ok": len(errors) == 0, "action": action, "device_type": dtype, "setting": setting, "applied": applied, "errors": errors}

            for d in devs:
                all_d_ents = (d.get("config_entities") or []) + (d.get("diagnostic_entities") or [])
                match = next((e for e in all_d_ents if setting in e["entity_id"] and e.get("enabled")), None)
                if not match:
                    continue
                try:
                    if match["domain"] == "select":
                        _ha_rest("POST", "/api/services/select/select_option", {"entity_id": match["entity_id"], "option": str(value)})
                    elif match["domain"] == "number":
                        _ha_rest("POST", "/api/services/number/set_value", {"entity_id": match["entity_id"], "value": float(value)})
                    elif match["domain"] == "switch":
                        svc = "turn_on" if bool(value) else "turn_off"
                        _ha_rest("POST", f"/api/services/switch/{svc}", {"entity_id": match["entity_id"]})
                    applied.append({"device": d["name"], "entity_id": match["entity_id"], "value": value})
                except Exception as exc:
                    errors.append(f"{match['entity_id']}: {core.redact(str(exc))}")
            return {"ok": len(errors) == 0, "action": action, "device_type": dtype, "setting": setting, "applied": applied, "errors": errors}

        if action == "get_history":
            hours = max(1, min(168, int(kwargs.get("hours") or 24)))
            buckets = max(6, min(48, int(kwargs.get("buckets") or 24)))
            eids_raw = kwargs.get("entity_ids") or kwargs.get("entity_id")
            if eids_raw:
                eids = _normalize_entity_ids(eids_raw, [])
            else:
                snap = collect_smart_home(force=False, include_history=False)
                eids = [p["power_sensor_id"] for p in (snap.get("plugs") or []) if p.get("power_sensor_id")]
            series = fetch_power_history(eids, hours=hours, bucket_count=buckets, force=True)
            room = [0.0] * buckets
            for s in series.values():
                for i, v in enumerate(s["buckets"][:buckets]):
                    room[i] = round(room[i] + v, 2)
            return {"ok": True, "action": action, "hours": hours, "buckets": buckets, "series": series, "room_total": room}

        if action == "get_logbook":
            hours = max(1, min(168, int(kwargs.get("hours") or 24)))
            limit = max(10, min(200, int(kwargs.get("limit") or 80)))
            start_utc = datetime.now(timezone.utc) - timedelta(hours=hours)
            start_iso = urllib.parse.quote(start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), safe="")
            eid = str(kwargs.get("entity_id") or "").strip()
            q = f"?entity={urllib.parse.quote(eid)}" if eid and _ENTITY_ID_RE.match(eid) else ""
            raw = _ha_rest("GET", f"/api/logbook/{start_iso}{q}", timeout=10.0)
            entries = []
            if isinstance(raw, list):
                for item in reversed(raw[-limit:]):
                    entries.append(
                        {
                            "when": item.get("when"),
                            "entity_id": item.get("entity_id"),
                            "name": item.get("name"),
                            "state": item.get("state"),
                            "message": item.get("message") or "",
                        }
                    )
            return {"ok": True, "action": action, "hours": hours, "entity_id": eid or "all", "count": len(entries), "entries": entries}

        return {"ok": False, "error": f"Unknown entity config action: {action}"}
    except Exception as exc:
        return {"ok": False, "error": core.redact(str(exc))}


# ---------------------------------------------------------------------------
# Compact Text Formatter & MCP Tool Definitions
# ---------------------------------------------------------------------------
def format_smarthome_summary_line(sh: Dict[str, Any]) -> str:
    if not sh or not sh.get("enabled"):
        return ""
    if not sh.get("online"):
        return f"- Smart Home ({sh.get('label') or 'Home Assistant'}): DOWN ({sh.get('error') or 'unreachable'})"
    s = sh.get("summary") or {}
    ha_v = (sh.get("ha_info") or {}).get("version") or ""
    return (
        f"- Smart Home (HA {ha_v}, {sh.get('rtt_ms')}ms): "
        f"Bulbs {s.get('bulbs_on')}/{s.get('bulbs_total')} on · "
        f"Plugs {s.get('plugs_on')}/{s.get('plugs_total')} on · "
        f"{s.get('total_watts')}W ({s.get('line_voltage')}V, {s.get('daily_kwh')} kWh / ${s.get('daily_cost_usd'):.2f} today)"
    )


MODEL_AND_APP = {"ui": {"visibility": ["model", "app"]}}
APP_ONLY = {"ui": {"visibility": ["app"]}}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "smarthome_status",
        "description": (
            "Return live Home Assistant smart-home telemetry across all discovered smart bulbs, light groups, "
            "power-monitoring smart plugs, 24h power sparklines, 15A circuit headroom, Wi-Fi RSSI & local-only "
            "VLAN correlation, areas, and full per-device hardware configuration entities."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": False, "description": "Force fresh HA registry and 24h power history queries."},
                "include_history": {"type": "boolean", "default": True, "description": "Include 24h hourly power sparklines for smart plugs."},
                "history_hours": {"type": "integer", "minimum": 1, "maximum": 168, "default": 24},
            },
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "smarthome_snapshot",
        "description": "App-only fast (~150ms) Smart Home refresh snapshot for the Homelab Smart Home tab.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": False},
                "include_history": {"type": "boolean", "default": True},
                "history_hours": {"type": "integer", "default": 24},
            },
        },
        "_meta": APP_ONLY,
    },
    {
        "name": "smarthome_light_control",
        "description": (
            "Control Home Assistant smart bulbs and light groups: turn_on, turn_off, toggle, all_on, all_off, "
            "apply scene presets (night, dim, cozy, bright, daylight, ember) with optional Night LED blackout sync, "
            "color swatches, brightness (1–100%), color temp Kelvin (2800K–6600K), full RGB [r,g,b], transition seconds, or effects."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["turn_on", "turn_off", "toggle", "all_on", "all_off", "preset", "swatch", "set_color", "set_effect"],
                },
                "entity_ids": {"type": "array", "items": {"type": "string"}, "description": "List of light.* entity IDs (omit or ['all'] for all bulbs)."},
                "entity_id": {"type": "string", "description": "Single light.* entity ID."},
                "brightness_pct": {"type": "integer", "minimum": 1, "maximum": 100},
                "kelvin": {"type": "integer", "minimum": 2000, "maximum": 7000},
                "rgb": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 255}, "minItems": 3, "maxItems": 3},
                "transition": {"type": "number", "minimum": 0, "maximum": 60},
                "preset": {"type": "string", "enum": ["night", "dim", "cozy", "bright", "daylight", "ember"]},
                "swatch": {"type": "string", "enum": ["ember", "warm", "soft", "neutral", "cool", "ruby", "ocean"]},
                "effect": {"type": "string"},
                "sync_plug_leds": {"type": "boolean", "description": "Override Night LED Blackout auto-sync when applying night/bright/daylight presets."},
            },
            "required": ["action"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "smarthome_plug_control",
        "description": (
            "Control Home Assistant power-monitoring smart plugs: turn_on, turn_off, toggle, all_on, all_off, "
            "5s power_cycle reboot, vampire_off (shut off idle unlocked plugs below threshold_w), Safety Lock "
            "(synced with ~/.config/homelab/lights_prefs.json), server-side Auto-Off countdown timers, "
            "indicator LED modes/blackout, and utility rate / 15A circuit limit settings."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "turn_on", "turn_off", "toggle", "all_on", "all_off", "power_cycle",
                        "vampire_off", "set_lock", "set_timer", "cancel_timer", "set_leds", "update_prefs",
                    ],
                },
                "entity_ids": {"type": "array", "items": {"type": "string"}},
                "entity_id": {"type": "string"},
                "delay_s": {"type": "integer", "minimum": 2, "maximum": 30, "default": 5},
                "minutes": {"type": "integer", "minimum": 1, "maximum": 720, "default": 30},
                "locked": {"type": "boolean"},
                "threshold_w": {"type": "number", "minimum": 0.1, "maximum": 100, "default": 5.0},
                "led_mode": {"type": "string", "enum": ["on", "restore", "dim", "off", "night_blackout"]},
                "blue_brightness": {"type": "number", "minimum": 0, "maximum": 100},
                "red_brightness": {"type": "number", "minimum": 0, "maximum": 100},
                "utility_rate_per_kwh": {"type": "number", "minimum": 0.01, "maximum": 5.0},
                "circuit_limit_watts": {"type": "number", "minimum": 500, "maximum": 15000},
                "night_blackout_plug_leds": {"type": "boolean"},
                "force": {"type": "boolean", "default": False, "description": "Override Safety Lock protection."},
            },
            "required": ["action"],
        },
        "_meta": MODEL_AND_APP,
    },
    {
        "name": "smarthome_entity_config",
        "description": (
            "Full Home Assistant-level hardware & registry configuration for smart bulbs, smart plugs, and all HA entities: "
            "set_number (default fade, LED brightness, calibration scale, use threshold, debounce), select_option "
            "(power-on/boot state, button config, LED config, effect, update interval), set_switch, press_button "
            "(firmware restart with confirm=true), update_device (rename / assign Area), update_entity "
            "(enable/disable hidden diagnostic/calibration entities, rename, icon), bulk_apply_config across all bulbs/plugs, "
            "call_service, get_history, and get_logbook."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "set_number", "select_option", "set_switch", "press_button",
                        "update_device", "update_entity", "bulk_apply_config",
                        "call_service", "get_history", "get_logbook",
                    ],
                },
                "entity_id": {"type": "string"},
                "entity_ids": {"type": "array", "items": {"type": "string"}},
                "device_id": {"type": "string"},
                "device_type": {"type": "string", "enum": ["bulbs", "plugs"]},
                "setting": {"type": "string"},
                "value": {},
                "option": {"type": "string"},
                "enabled": {"type": "boolean"},
                "name_by_user": {"type": "string"},
                "name": {"type": "string"},
                "icon": {"type": "string"},
                "area_id": {"type": "string"},
                "domain": {"type": "string"},
                "service": {"type": "string"},
                "service_data": {"type": "object"},
                "hours": {"type": "integer", "minimum": 1, "maximum": 168, "default": 24},
                "buckets": {"type": "integer", "minimum": 6, "maximum": 48, "default": 24},
                "limit": {"type": "integer", "minimum": 10, "maximum": 200, "default": 80},
                "confirm": {"type": "boolean", "default": False},
            },
            "required": ["action"],
        },
        "_meta": MODEL_AND_APP,
    },
]

TOOL_NAMES = {t["name"] for t in TOOLS}


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name in ("smarthome_status", "smarthome_snapshot"):
        snap = collect_smart_home(
            force=bool(args.get("force", False)),
            include_history=args.get("include_history", True) is not False,
            history_hours=int(args.get("history_hours") or 24),
        )
        if name == "smarthome_snapshot":
            return {
                "content": [{"type": "text", "text": json.dumps({"ok": snap.get("online", False), "generated_at": snap.get("generated_at")})}],
                "structuredContent": snap,
            }
        # Compact model-readable summary + full structuredContent
        summary_txt = format_smarthome_summary_line(snap) or "Smart Home disabled in config.json"
        compact = {k: v for k, v in snap.items() if k != "all_entities"}
        compact["all_entities_count"] = len(snap.get("all_entities") or [])
        return {
            "content": [{"type": "text", "text": summary_txt + "\n\n" + json.dumps(compact, indent=2, ensure_ascii=False)}],
            "structuredContent": snap,
            "isError": snap.get("enabled") and not snap.get("online"),
        }

    if name == "smarthome_light_control":
        action = str(args.get("action") or "")
        res = control_lights(action, **{k: v for k, v in args.items() if k != "action"})
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "smarthome_plug_control":
        action = str(args.get("action") or "")
        res = control_plugs(action, **{k: v for k, v in args.items() if k != "action"})
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    if name == "smarthome_entity_config":
        action = str(args.get("action") or "")
        res = configure_entity(action, **{k: v for k, v in args.items() if k != "action"})
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
            "isError": res.get("ok") is False,
        }

    raise ValueError(f"Unknown smart_home tool: {name}")
