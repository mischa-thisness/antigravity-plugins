#!/usr/bin/env python3
"""
pixel_mcp.py — Universal Zero-Dependency MCP, REST, OpenAPI 3.1 & SSE Server for Pixel Suite (v2.0.0).

Pure Python 3.9+ stdlib (zero pip packages required). Works on macOS, Windows, and Linux:
  1. Fast Path (Live Desktop App): In stdio mode, proxies the 12 core desktop tools to the embedded
     Streamable HTTP MCP endpoint inside Pixel.app (macOS) or PixelWin.exe (Windows) at
     http://127.0.0.1:18434/mcp (override via PIXEL_MCP_URL and optional PIXEL_MCP_TOKEN).
  2. Unified :1822 Pixel Mesh / UID 2000 / Accessibility / AirPods / ADB / Termux Tools:
     Directly orchestrates the Android Pixel Mesh companion HTTP bridge (:1822), embedded UID 2000
     telemetry & posture inspection, first-party PolicyGate Accessibility UI trees & zero-popup
     screenshots (:1822 -> android-cli -> uiautomator), AirPods handoff, guardrailed ADB/Termux
     shells, Beam audio HTTP (:18420), and standalone fallback when the desktop tray app is closed
     or when run with --http.

Usage:
  python3 mcp/pixel_mcp.py                                # Start MCP stdio server
  python3 mcp/pixel_mcp.py --http --port 18434            # Start Streamable HTTP MCP + REST + SSE
  python3 mcp/pixel_mcp.py --print-config [http|stdio|claude|cursor|antigravity|codex|vscode]
  python3 mcp/pixel_mcp.py --self-test                    # Isolated self-test (zero user mutation)
"""
from __future__ import annotations

import argparse
import base64
import hmac
import http.server
import ipaddress
import json
import os
import re
import shlex
import shutil
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SERVER_NAME = "pixel"
SERVER_TITLE = "Pixel Companion Suite (ADB, scrcpy, :1822 Homelab Bridge, Shizuku & Mesh Control)"
SERVER_VERSION = "2.0.0"
DEFAULT_MCP_PORT = 18434
DEFAULT_BRIDGE_PORT = 1822
AUDIT_MAX_BYTES = 5_000_000
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

DESKTOP_PROXY_TOOLS = {
    "pixel_status",
    "pixel_sessions",
    "pixel_adb_connection",
    "pixel_notifications",
    "pixel_clipboard",
    "pixel_apps",
    "pixel_input",
    "pixel_capture",
    "pixel_files",
    "pixel_system",
    "pixel_mesh_command",
    "pixel_config",
}

SHIZUKU_INSPECT_TARGETS = (
    "status",
    "system_perf",
    "security_posture",
    "reliability_logs",
    "live_logs",
    "tmobile_cellular",
    "bluetooth_full",
    "wifi_network",
    "calls_comms_sensors",
    "telemetry_catalog",
    "storage",
    "battery",
    "top",
    "drivesync",
    "linux_vm",
)

SECRET_KEY_MARKERS = ("token", "secret", "password", "passwd", "api_key", "apikey", "private_key")
PKG_RE = re.compile(r"^[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+$")
KEYCODE_RE = re.compile(r"^(?:[0-9]{1,3}|KEYCODE_[A-Z0-9_]+)$")
SAFE_TAG_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
SAFE_BITRATE_RE = re.compile(r"^[0-9]{1,3}[MKmk]?$")
SAFE_RES_RE = re.compile(r"^[0-9]{3,4}x[0-9]{3,4}(?:/[0-9]{2,3})?$")
SAFE_HOST_RE = re.compile(r"^[a-zA-Z0-9._:-]{1,253}$")

ALLOWED_CONFIG_KEYS = {
    "device_serial",
    "usb_serial",
    "lan_ip",
    "tailscale_ip",
    "tailscale_dns",
    "adb_port",
    "bridge_port",
    "tasker_port",
    "termux_ssh_port",
    "termux_user",
    "airpods_mac",
    "airpods_name",
    "studio_mic_name",
    "default_scrcpy_codec",
    "unredacted_notifications",
    "warpkm_peers",
    "agent_mcp_enabled",
    "agent_mcp_port",
    "agent_allow_input",
    "agent_allow_shell",
    "agent_allow_file_transfer",
    "mesh_hosts",
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "device_serial": "",
    "usb_serial": "",
    "lan_ip": "",
    "tailscale_ip": "",
    "tailscale_dns": "",
    "adb_port": 5555,
    "bridge_port": DEFAULT_BRIDGE_PORT,
    "tasker_port": DEFAULT_BRIDGE_PORT,
    "termux_ssh_port": 8022,
    "termux_user": "",
    "default_scrcpy_codec": "av1" if os.name == "nt" else "h264",
    "unredacted_notifications": True,
    "warpkm_peers": "",
    "agent_mcp_enabled": True,
    "agent_mcp_port": DEFAULT_MCP_PORT,
    "agent_remote_token": "",
    "agent_allow_input": True,
    "agent_allow_shell": False,
    "agent_allow_file_transfer": True,
    "mesh_hosts": {},
}

_SESSION_LOCK = threading.Lock()
_SCRCPY_PROC: Optional[subprocess.Popen] = None
_ACTIVE_MIRROR_MODE: Optional[str] = None
_SESSION_ID = f"pixel-py-{os.getpid()}"


# ---------------------------------------------------------------------------
# Configuration & Secret Hygiene
# ---------------------------------------------------------------------------

def primary_config_path() -> Path:
    override = os.environ.get("PIXEL_CONFIG_PATH", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".config" / "pixel" / "config.json"


def legacy_bridge_config_path() -> Path:
    return Path.home() / ".config" / "pixel-bridge" / "config.json"


def mesh_env_path() -> Path:
    override = os.environ.get("PIXEL_MESH_ENV", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".config" / "pixel-mesh" / "config.env"


def load_config() -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    cfg["mesh_hosts"] = {}
    primary = primary_config_path()
    legacy = legacy_bridge_config_path()
    # Read legacy bridge config first only when PIXEL_CONFIG_PATH is not isolated
    if not os.environ.get("PIXEL_CONFIG_PATH") and legacy.exists():
        try:
            raw = json.loads(legacy.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    if primary.exists():
        try:
            raw = json.loads(primary.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    env_serial = os.environ.get("PIXEL_ADB_SERIAL", "").strip()
    if env_serial:
        cfg["device_serial"] = env_serial
        cfg["usb_serial"] = env_serial
    elif cfg.get("device_serial") and not cfg.get("usb_serial"):
        cfg["usb_serial"] = cfg["device_serial"]
    elif cfg.get("usb_serial") and not cfg.get("device_serial"):
        cfg["device_serial"] = cfg["usb_serial"]
    env_port = os.environ.get("PIXEL_MCP_PORT", "").strip()
    if env_port.isdigit():
        cfg["agent_mcp_port"] = int(env_port)
    if not isinstance(cfg.get("mesh_hosts"), dict):
        cfg["mesh_hosts"] = {}
    return cfg


def _as_bool(value: Any, default: bool = False) -> bool:
    """Agents and hand-edited files send "false" as text; plain bool() would read that as True."""
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def save_config(cfg: Dict[str, Any]) -> Path:
    path = primary_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            # load_config() ignored it, so saving over it would lose the user's settings.
            os.replace(path, path.with_suffix(".json.corrupt"))
    tmp = path.with_suffix(".json.tmp")
    tmp.unlink(missing_ok=True)
    # The file can hold agent_remote_token, so it is private from the first byte.
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(cfg, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)
    return path


def redact_secrets(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(marker in kl for marker in SECRET_KEY_MARKERS):
                out[k] = "***REDACTED***" if v else ""
            else:
                out[k] = redact_secrets(v)
        return out
    if isinstance(obj, list):
        return [redact_secrets(x) for x in obj]
    return obj


def constant_time_eq(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def configured_token(cfg: Optional[Dict[str, Any]] = None) -> str:
    env_tok = os.environ.get("PIXEL_MCP_TOKEN", "").strip()
    if env_tok:
        return env_tok
    c = cfg if cfg is not None else load_config()
    return str(c.get("agent_remote_token", "")).strip()


def resolve_bridge_port(cfg: Optional[Dict[str, Any]] = None) -> int:
    c = cfg if cfg is not None else load_config()
    raw = c.get("bridge_port") or c.get("tasker_port") or DEFAULT_BRIDGE_PORT
    try:
        p = int(raw)
        if p == 1821:
            return DEFAULT_BRIDGE_PORT
        return p if 1 <= p <= 65535 else DEFAULT_BRIDGE_PORT
    except Exception:
        return DEFAULT_BRIDGE_PORT


def load_tasker_token() -> str:
    env_tok = os.environ.get("PIXEL_BRIDGE_TOKEN", "").strip()
    if env_tok:
        return env_tok
    for p in (
        Path.home() / ".config" / "pixel" / "secrets.json",
        Path.home() / ".config" / "pixel-bridge" / "secrets.json",
    ):
        if p.exists():
            try:
                doc = json.loads(p.read_text(encoding="utf-8"))
                tok = str(doc.get("bridge_token") or doc.get("tasker_token") or "").strip()
                if tok:
                    return tok
            except Exception:
                pass
    return ""


def _audit_log(tool: str, args: Dict[str, Any], status: str, detail: str = "") -> None:
    if os.environ.get("PIXEL_SELFTEST_OFFLINE") == "1":
        return
    try:
        audit_path = Path.home() / ".local" / "state" / "pixel-bridge" / "audit.jsonl"
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        if audit_path.exists() and audit_path.stat().st_size > AUDIT_MAX_BYTES:
            os.replace(audit_path, audit_path.with_suffix(".jsonl.1"))
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "tool": tool,
            "args": redact_secrets(args),
            "status": status,
            "detail": detail[:400],
        }
        with audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        if os.name != "nt":
            os.chmod(audit_path, 0o600)
    except Exception:
        pass


class _TokenRedirectHandler(urllib.request.HTTPRedirectHandler):
    """urllib repeats every header after a redirect; a bearer token must not follow it to another origin."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            old_u, new_u = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
            if (old_u.scheme, old_u.netloc) != (new_u.scheme, new_u.netloc):
                for h in ("Authorization", "X-token"):
                    new.remove_header(h)
        return new


def _open_with_token(req: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.build_opener(_TokenRedirectHandler()).open(req, timeout=timeout)


def _mesh_token_allowed(url: str, owner_configured: bool) -> bool:
    """The mesh token goes to this machine, the tailnet and the local network.

    Any other host needs https and an entry in the owner's config.env: an agent can add
    hosts with set_host but cannot write that file.
    """
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10"):
            return True
    except ValueError:
        if host == "localhost" or host.endswith((".ts.net", ".local")) or (host and "." not in host):
            return True
    return owner_configured and parsed.scheme == "https"


def _resolve_bridge_host(cfg: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    ts_ip = str(cfg.get("tailscale_ip") or "").strip()
    if ts_ip:
        return ts_ip, None
    lan_ip = str(cfg.get("lan_ip") or "").strip()
    if lan_ip:
        return lan_ip, f"Falling back to LAN HTTP ({lan_ip}); configure tailscale_ip for Tailscale encryption."
    return "", "Neither tailscale_ip nor lan_ip is configured in ~/.config/pixel/config.json"


def bridge_request(
    path: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 6.0,
    cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, Any, Optional[str]]:
    if os.environ.get("PIXEL_SELFTEST_OFFLINE") == "1":
        return False, {"ok": False, "error": "offline_selftest_mode"}, None
    c = cfg if cfg is not None else load_config()
    host, warn = _resolve_bridge_host(c)
    if not host:
        return False, {"ok": False, "error": warn or "bridge_host_unconfigured"}, None
    port = resolve_bridge_port(c)
    tok = load_tasker_token()
    clean_path = path if path.startswith("/") else f"/{path}"
    url = f"http://{host}:{port}{clean_path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
        headers["X-Token"] = tok
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with _open_with_token(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return True, json.loads(raw), warn
            except Exception:
                return True, raw, warn
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            err_body = json.loads(raw)
        except Exception:
            err_body = raw[:400]
        return False, {"ok": False, "http_status": e.code, "error": err_body}, warn
    except Exception as e:
        return False, {"ok": False, "error": str(e)}, warn


def _truncate_json_tree(source: str, tree: Any, max_chars: int = 38000, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base: Dict[str, Any] = {"ok": True, "source": source, **(extra or {}), "tree": tree}
    if len(json.dumps(base)) <= max_chars:
        return base
    if isinstance(tree, list):
        lo, hi = 0, len(tree)
        best = tree[:0]
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = {"ok": True, "source": source, **(extra or {}), "truncated": True, "total_nodes": len(tree), "returned_nodes": mid, "tree": tree[:mid]}
            if len(json.dumps(cand)) <= max_chars:
                best = tree[:mid]
                lo = mid + 1
            else:
                hi = mid - 1
        return {"ok": True, "source": source, **(extra or {}), "truncated": True, "total_nodes": len(tree), "returned_nodes": len(best), "tree": best}
    raw_str = json.dumps(tree) if not isinstance(tree, str) else tree
    return {"ok": True, "source": source, **(extra or {}), "truncated": True, "tree_preview": raw_str[: max(1000, max_chars - 512)]}


def load_mesh_hosts(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    c = cfg if cfg is not None else load_config()
    hosts: Dict[str, str] = {}
    env_p = mesh_env_path()
    if env_p.exists():
        try:
            env_map: Dict[str, str] = {}
            for raw in env_p.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip().removeprefix("export ").strip()
                v = v.strip().strip('"').strip("'")
                env_map[k] = v
            for env_k, alias in (
                ("PIXEL_PRIMARY_URL", "primary"),
                ("PIXEL_SECONDARY_URL", "secondary"),
                ("PIXEL_BOOKCAST_URL", "bookcast"),
                ("PIXEL_APOLLO_URL", "apollo"),
            ):
                if env_map.get(env_k):
                    hosts[alias] = env_map[env_k]
        except Exception:
            pass
    for k, v in (c.get("mesh_hosts") or {}).items():
        if v:
            hosts[str(k).lower()] = str(v)
    return hosts


# ---------------------------------------------------------------------------
# Binary Resolution & Safe Process Helpers
# ---------------------------------------------------------------------------

_FOUND_BINARIES: Dict[str, str] = {}  # Windows only: finding adb walks the WinGet tree, twice per command.


def resolve_binary(name: str) -> str:
    env_key = "ADB" if name == "adb" else ("SCRCPY" if name == "scrcpy" else "")
    if env_key and os.environ.get(env_key):
        cand = os.environ[env_key]
        if Path(cand).exists():
            return cand

    if os.name == "nt":
        found_before = _FOUND_BINARIES.get(name, "")
        if found_before and Path(found_before).is_file():
            return found_before
        exe = f"{name}.exe"
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            Path(local_app) / "Microsoft" / "WinGet" / "Links" / exe if local_app else Path(),
        ]
        if local_app:
            pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
            prefix = "Google.PlatformTools*" if name == "adb" else "Genymobile.scrcpy*"
            if pkgs.exists():
                for d in pkgs.glob(prefix):
                    for found in d.rglob(exe):
                        candidates.append(found)
        for c in candidates:
            if c and c.is_file():
                _FOUND_BINARIES[name] = str(c)
                return str(c)
        return shutil.which(exe) or shutil.which(name) or exe

    for cand in (
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        str(Path.home() / ".local" / "bin" / name),
    ):
        if os.access(cand, os.X_OK):
            return cand
    return shutil.which(name) or name


def run_cmd(args: List[str], timeout: float = 8.0, stdin_text: Optional[str] = None) -> Tuple[int, str, str]:
    env = os.environ.copy()
    adb_bin = resolve_binary("adb")
    if Path(adb_bin).exists():
        env["ADB"] = adb_bin
    try:
        res = subprocess.run(
            args,
            # Without this, adb and ssh inherit and drain the MCP client's request stream.
            **({"input": stdin_text} if stdin_text is not None else {"stdin": subprocess.DEVNULL}),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
        return res.returncode, res.stdout.rstrip("\r\n"), res.stderr.rstrip("\r\n")
    except subprocess.TimeoutExpired:
        return -2, "", "command timed out"
    except FileNotFoundError:
        return -1, "", f"executable not found: {args[0]}"
    except Exception as e:
        return -1, "", str(e)


def run_adb(args: List[str], timeout: float = 7.0) -> Tuple[int, str, str]:
    if os.environ.get("PIXEL_SELFTEST_OFFLINE") == "1":
        return -1, "", "offline self-test mode"
    return run_cmd([resolve_binary("adb"), *args], timeout=timeout)


def list_adb_devices_detailed() -> Tuple[List[Dict[str, str]], List[str]]:
    rc, out, _ = run_adb(["devices", "-l"], timeout=4.0)
    devices: List[Dict[str, str]] = []
    stale_offline: List[str] = []
    if rc != 0:
        return devices, stale_offline
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        meta: Dict[str, str] = {}
        for token in parts[2:]:
            if ":" in token:
                k, v = token.split(":", 1)
                meta[k] = v
        if state == "offline" and ":" in serial:
            stale_offline.append(serial)
        devices.append({
            "serial": serial,
            "state": state,
            "transport": classify_transport(serial),
            "model": meta.get("model", ""),
            "device": meta.get("device", ""),
            "transport_id": meta.get("transport_id", ""),
        })
    return devices, stale_offline


def classify_transport(serial: str, cfg: Optional[Dict[str, Any]] = None) -> str:
    if not serial:
        return "Offline"
    c = cfg if cfg is not None else load_config()
    pinned = str(c.get("device_serial") or c.get("usb_serial") or "").strip()
    ts_ip = str(c.get("tailscale_ip") or "").strip()
    if (pinned and serial.lower() == pinned.lower() and ":" not in serial) or ":" not in serial:
        return "USB"
    if (ts_ip and serial.startswith(ts_ip + ":")) or serial.startswith("100."):
        return "Tailscale"
    return "Wi-Fi LAN"


def pick_preferred_serial(devices: List[Dict[str, str]], cfg: Optional[Dict[str, Any]] = None) -> Optional[str]:
    online = [d["serial"] for d in devices if d.get("state") == "device"]
    if not online:
        return None
    c = cfg if cfg is not None else load_config()
    pinned = str(c.get("device_serial") or c.get("usb_serial") or "").strip()
    lan_ip = str(c.get("lan_ip") or "").strip()
    ts_ip = str(c.get("tailscale_ip") or "").strip()
    if pinned:
        for s in online:
            if s.lower() == pinned.lower():
                return s
    for s in online:
        if ":" not in s:
            return s
    if lan_ip:
        for s in online:
            if s.startswith(lan_ip + ":"):
                return s
    if ts_ip:
        for s in online:
            if s.startswith(ts_ip + ":"):
                return s
    return online[0]


def resolve_or_reconnect_adb(allow_discovery: bool = False) -> Optional[str]:
    cfg = load_config()
    devices, stale = list_adb_devices_detailed()
    picked = pick_preferred_serial(devices, cfg)
    if picked or not allow_discovery:
        return picked

    for s in stale:
        run_adb(["disconnect", s], timeout=2.0)

    targets: List[str] = []
    pinned = str(cfg.get("device_serial") or cfg.get("usb_serial") or "").strip()
    lan_ip = str(cfg.get("lan_ip") or "").strip()
    ts_ip = str(cfg.get("tailscale_ip") or "").strip()
    adb_port = int(cfg.get("adb_port") or 5555)

    def add_unique(t: str) -> None:
        if t and not t.startswith(":") and t not in targets:
            targets.append(t)

    _, mdns_out, _ = run_adb(["mdns", "services"], timeout=3.5)
    for line in mdns_out.splitlines():
        if "_adb-tls-connect._tcp" not in line:
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        svc, endpoint = parts[0], parts[-1]
        if ":" in endpoint:
            port_s = endpoint.rsplit(":", 1)[1]
            if port_s.isdigit():
                if pinned and pinned.lower() in svc.lower():
                    if endpoint not in targets:
                        targets.insert(0, endpoint)
                elif not pinned or ":" in pinned:
                    add_unique(endpoint)
                if lan_ip:
                    add_unique(f"{lan_ip}:{port_s}")
                if ts_ip:
                    add_unique(f"{ts_ip}:{port_s}")

    if lan_ip:
        add_unique(f"{lan_ip}:{adb_port}")
    if ts_ip:
        add_unique(f"{ts_ip}:{adb_port}")

    for target in targets:
        rc, out, _ = run_adb(["connect", target], timeout=2.5)
        if rc == 0 and ("connected to" in out.lower() or "already connected" in out.lower()):
            devs2, _ = list_adb_devices_detailed()
            found = pick_preferred_serial(devs2, cfg)
            if found:
                return found

    if os.environ.get("PIXEL_SELFTEST_OFFLINE") != "1":
        healed = _try_heal_via_desk_bridge(cfg)
        if healed:
            return healed

    devs3, _ = list_adb_devices_detailed()
    return pick_preferred_serial(devs3, cfg)


def _same_ipv4_prefix24(a: str, b: str) -> bool:
    pa = a.strip().split(".")
    pb = b.strip().split(".")
    return len(pa) == 4 and len(pb) == 4 and pa[:3] == pb[:3]


def _try_heal_via_desk_bridge(cfg: Dict[str, Any]) -> Optional[str]:
    token = load_tasker_token()
    if not token:
        return None
    ts_ip = str(cfg.get("tailscale_ip") or "").strip()
    lan_ip = str(cfg.get("lan_ip") or "").strip()
    port = resolve_bridge_port(cfg)
    hosts = [h for h in (ts_ip, lan_ip) if h]
    if not hosts:
        return None

    headers = {"Authorization": f"Bearer {token}", "X-Token": token, "Accept": "application/json"}
    bridge_host = ""
    docked = False
    rep_lan = ""
    quick_tls = -1

    for h in hosts:
        try:
            req = urllib.request.Request(f"http://{h}:{port}/status", headers=headers, method="GET")
            with _open_with_token(req, timeout=1.5) as resp:
                doc = json.loads(resp.read().decode("utf-8", errors="replace"))
            bridge_host = h
            docked = bool(doc.get("wireless_docked"))
            rep_lan = str(doc.get("lan_ip") or "")
            quick_tls = int(doc.get("adb_tls_port") or -1)
            break
        except Exception:
            continue

    if not bridge_host:
        return None

    def _connect_tls(tls_p: int, cur_lan: str) -> Optional[str]:
        if tls_p <= 0 or tls_p > 65535:
            return None
        cands: List[str] = []
        if lan_ip and (not cur_lan or _same_ipv4_prefix24(lan_ip, cur_lan)):
            cands.append(f"{lan_ip}:{tls_p}")
        if ts_ip and f"{ts_ip}:{tls_p}" not in cands:
            cands.append(f"{ts_ip}:{tls_p}")
        for c in cands:
            rc, out, _ = run_adb(["connect", c], timeout=2.5)
            if rc == 0 and ("connected to" in out.lower() or "already connected" in out.lower()):
                devs, _ = list_adb_devices_detailed()
                found = pick_preferred_serial(devs, cfg)
                if found:
                    return found
        return None

    wrong_wifi = docked and bool(lan_ip) and bool(rep_lan) and not _same_ipv4_prefix24(lan_ip, rep_lan)
    if not wrong_wifi and quick_tls > 0:
        hit = _connect_tls(quick_tls, rep_lan)
        if hit:
            return hit

    if wrong_wifi and ts_ip:
        ssh_bin = shutil.which("ssh") or "ssh"
        termux_user = str(cfg.get("termux_user") or "").strip()
        ssh_port = int(cfg.get("termux_ssh_port") or 8022)
        target = f"{termux_user}@{ts_ip}" if termux_user else ts_ip
        ssh_args = [ssh_bin, "-p", str(ssh_port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=3"]
        mesh_key = Path.home() / ".ssh" / "id_ed25519_mesh"
        if mesh_key.exists():
            ssh_args.extend(["-i", str(mesh_key), "-o", "IdentitiesOnly=yes"])
        ssh_args.extend([target, "nohup sh -c 'termux-wifi-enable false; sleep 3; termux-wifi-enable true' >/dev/null 2>&1 &"])
        rc, _, _ = run_cmd(ssh_args, timeout=5.0)
        if rc == 0:
            time.sleep(6.5)
            rep_lan = ""

    try:
        req = urllib.request.Request(
            f"http://{bridge_host}:{port}/adb/enable",
            data=b"{}",
            headers={**headers, "Content-Type": "application/json"},
            method="POST",
        )
        with _open_with_token(req, timeout=6.5) as resp:
            doc = json.loads(resp.read().decode("utf-8", errors="replace"))
        tls_port = int(doc.get("tls_port") or -1)
        new_lan = str(doc.get("lan_ip") or rep_lan)
        if tls_port > 0:
            return _connect_tls(tls_port, new_lan)
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Beam Audio Bridge & Notification Parsing
# ---------------------------------------------------------------------------

def probe_beam_audio(timeout: float = 0.5) -> Dict[str, Any]:
    if os.environ.get("PIXEL_SELFTEST_OFFLINE") == "1":
        return {"reachable": False, "streaming": False, "connecting": False, "route": "", "status": ""}
    try:
        req = urllib.request.Request("http://127.0.0.1:18420/pixel-audio", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            doc = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {
                "reachable": True,
                "streaming": bool(doc.get("streaming")),
                "connecting": bool(doc.get("connecting")),
                "route": str(doc.get("output_route") or ""),
                "status": str(doc.get("status") or ""),
            }
    except Exception:
        return {"reachable": False, "streaming": False, "connecting": False, "route": "", "status": ""}


def request_beam_audio_action(action: str) -> Dict[str, Any]:
    path = {"start": "/pixel-audio/start", "stop": "/pixel-audio/stop", "toggle": "/pixel-audio/toggle"}.get(action, "/pixel-audio")
    method = "GET" if path == "/pixel-audio" else "POST"
    try:
        req = urllib.request.Request(f"http://127.0.0.1:18420{path}", method=method, data=b"" if method == "POST" else None)
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            doc = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {"ok": True, "reachable": True, **doc}
    except Exception as e:
        return {"ok": False, "reachable": False, "error": f"Beam audio bridge unreachable on :18420 ({e})"}


def _extract_extra_value(line: str, marker: str) -> str:
    idx = line.find(marker)
    if idx < 0:
        return ""
    val = line[idx + len(marker):].strip()
    op = val.find("(")
    if op >= 0:
        if val.endswith(")"):
            val = val[op + 1:-1]
        else:
            prefix = val[:op].strip()
            if prefix and all(ch.isalnum() or ch in ".$" for ch in prefix):
                val = val[op + 1:]
    val = val.strip()
    if not val or val.lower() in ("null", "contents hidden") or val == "String ()":
        return ""
    return val


def parse_notifications(lines: List[str], max_items: int = 25) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    seen = set()
    cur = {"pkg": "", "app": "", "key": "", "title": "", "text": "", "big": ""}
    skip_rec = False
    in_rec = False

    def flush() -> None:
        if not in_rec or skip_rec or not cur["pkg"]:
            return
        body = cur["big"] or cur["text"]
        if not cur["title"] and not body:
            return
        title = cur["title"] or cur["app"]
        dedupe = f"{cur['app']}|{title}|{body}"
        if dedupe in seen:
            return
        seen.add(dedupe)
        items.append({
            "id": cur["key"] or f"{cur['pkg']}|{title}",
            "key": cur["key"],
            "package": cur["pkg"],
            "app": cur["app"],
            "title": title,
            "text": body,
        })

    for raw in lines:
        ln = raw.strip()
        if "NotificationRecord(" in ln:
            flush()
            if len(items) >= max_items:
                break
            in_rec = True
            cur = {"pkg": "", "app": "", "key": "", "title": "", "text": "", "big": ""}
            skip_rec = ("GROUP_SUMMARY" in ln) or ("AUTOGROUP_SUMMARY" in ln)
            pm = re.search(r"pkg=([^\s]+)", ln)
            if pm:
                cur["pkg"] = pm.group(1)
            km = re.search(r"key=([^\s]+?)(?::\s+Notification\(|\s|$)", ln)
            if km:
                cur["key"] = km.group(1).rstrip(":")
            wm = re.search(r"groupKey=Web:([^\s)]+)", ln)
            if wm:
                cur["app"] = wm.group(1)
            elif cur["pkg"]:
                cur["app"] = cur["pkg"].split(".")[-1]
            continue
        if not in_rec or skip_rec:
            continue
        if not cur["title"] and "android.title=" in ln:
            cur["title"] = _extract_extra_value(ln, "android.title=")
        elif not cur["text"] and "android.text=" in ln:
            cur["text"] = _extract_extra_value(ln, "android.text=")
        elif not cur["big"] and "android.bigText=" in ln:
            cur["big"] = _extract_extra_value(ln, "android.bigText=")

    if len(items) < max_items:
        flush()
    return items


def parse_foreground_app(raw: str) -> str:
    for pat in (
        r"mResumedActivity:.*?\s+([a-zA-Z0-9_.]+\/[a-zA-Z0-9_.$-]+)",
        r"topResumedActivity=.*?\s+([a-zA-Z0-9_.]+\/[a-zA-Z0-9_.$-]+)",
        r"mCurrentFocus=Window\{[^\}]*\s+([a-zA-Z0-9_.]+\/[a-zA-Z0-9_.$-]+)",
    ):
        m = re.search(pat, raw)
        if m:
            return m.group(1)
    return ""


def get_active_mirror_state() -> Dict[str, Any]:
    global _SCRCPY_PROC, _ACTIVE_MIRROR_MODE
    with _SESSION_LOCK:
        if _SCRCPY_PROC is not None and _SCRCPY_PROC.poll() is not None:
            _SCRCPY_PROC = None
            _ACTIVE_MIRROR_MODE = None
        return {
            "active_mirror": _ACTIVE_MIRROR_MODE,
            "pid": _SCRCPY_PROC.pid if _SCRCPY_PROC is not None else None,
        }


def build_status_snapshot(refresh: bool = True, include_notifications: bool = False) -> Dict[str, Any]:
    cfg = load_config()
    beam = probe_beam_audio()
    mir = get_active_mirror_state()
    serial = resolve_or_reconnect_adb(allow_discovery=refresh) if refresh else resolve_or_reconnect_adb(allow_discovery=False)

    telemetry: Dict[str, Any] = {
        "connected": False,
        "serial": "",
        "transport": "Offline",
        "battery_percent": -1,
        "charging": "",
        "temp_c": 0.0,
        "screen_on": False,
        "locked": False,
        "foreground_app": "",
        "device_ip": "",
        "warp_peer_running": False,
        "notification_count": 0,
    }
    notifications: List[Dict[str, str]] = []

    if serial:
        notif_flag = " --noredact" if _as_bool(cfg.get("unredacted_notifications"), True) else ""
        probe = (
            "echo ===BAT===; dumpsys battery | grep -E 'level:|temperature:|AC powered:|USB powered:|Wireless powered:'; "
            "echo ===PWR===; dumpsys power | grep -E 'mWakefulness=' | head -n 1; "
            "echo ===KEY===; dumpsys window policy | grep -E 'showing=|isStatusBarKeyguard' | head -n 2; "
            "echo ===FG===; dumpsys activity activities | grep -E 'topResumedActivity=|mResumedActivity:' | head -n 2; "
            "echo ===IP===; ip -4 addr show wlan0 2>/dev/null | grep -oE 'inet [0-9.]+' | head -n 1; "
            "echo ===WARP===; ps -A | grep -q '[w]arpkm-android' && echo RUNNING || echo STOPPED; "
            f"echo ===NOTIF===; dumpsys notification{notif_flag} | grep -E 'NotificationRecord\\(|android\\.title=|android\\.text=|android\\.bigText=' | head -n 200"
        )
        rc, out, _ = run_adb(["-s", serial, "shell", probe], timeout=7.0)
        if rc == 0 or out:
            telemetry["connected"] = True
            telemetry["serial"] = serial
            telemetry["transport"] = classify_transport(serial, cfg)
            sec = ""
            notif_lines: List[str] = []
            fg_lines: List[str] = []
            for raw_ln in out.splitlines():
                ln = raw_ln.strip()
                if ln.startswith("===") and ln.endswith("==="):
                    sec = ln
                    continue
                if sec == "===BAT===":
                    if ln.lower().startswith("level:"):
                        try:
                            telemetry["battery_percent"] = int(ln.split(":", 1)[1].strip())
                        except Exception:
                            pass
                    elif ln.lower().startswith("temperature:"):
                        try:
                            telemetry["temp_c"] = round(float(ln.split(":", 1)[1].strip()) / 10.0, 1)
                        except Exception:
                            pass
                    elif ln.lower() == "wireless powered: true":
                        telemetry["charging"] = "Wireless"
                    elif ln.lower() == "usb powered: true":
                        telemetry["charging"] = "USB"
                    elif ln.lower() == "ac powered: true":
                        telemetry["charging"] = "AC"
                elif sec == "===PWR===" and "awake" in ln.lower():
                    telemetry["screen_on"] = True
                elif sec == "===KEY===" and "true" in ln.lower():
                    telemetry["locked"] = True
                elif sec == "===FG===":
                    fg_lines.append(ln)
                elif sec == "===IP===" and ln.startswith("inet "):
                    telemetry["device_ip"] = ln.split()[1]
                elif sec == "===WARP===" and ln == "RUNNING":
                    telemetry["warp_peer_running"] = True
                elif sec == "===NOTIF===":
                    notif_lines.append(raw_ln)
            telemetry["foreground_app"] = parse_foreground_app("\n".join(fg_lines))
            notifications = parse_notifications(notif_lines, max_items=25)
            telemetry["notification_count"] = len(notifications)
    else:
        ok_b, bstat, _ = bridge_request("/status", timeout=4.0, cfg=cfg)
        if ok_b and isinstance(bstat, dict) and bstat.get("ok"):
            telemetry["connected"] = True
            telemetry["serial"] = str(cfg.get("device_serial") or bstat.get("peer") or "bridge-1822")
            telemetry["transport"] = f"Tailscale HTTP :{resolve_bridge_port(cfg)}"
            try:
                telemetry["battery_percent"] = int(bstat.get("battery_level", -1))
            except Exception:
                pass
            plugged_raw = str(bstat.get("plugged") or "").upper()
            if "WIRELESS" in plugged_raw:
                telemetry["charging"] = "Wireless"
            elif "USB" in plugged_raw:
                telemetry["charging"] = "USB"
            elif "AC" in plugged_raw:
                telemetry["charging"] = "AC"
            try:
                telemetry["temp_c"] = round(float(bstat.get("battery_temp_c", 0.0)), 1)
            except Exception:
                pass
            telemetry["screen_on"] = bool(bstat.get("screen_on", False))
            if "device_unlocked" in bstat:
                telemetry["locked"] = not bool(bstat.get("device_unlocked"))
            telemetry["device_ip"] = str(bstat.get("lan_ip") or bstat.get("tailscale_ip") or "")
            telemetry["companion_version"] = str(bstat.get("version") or "")
            telemetry["wireless_docked"] = bool(bstat.get("wireless_docked", False))
            telemetry["sleep_mode"] = bool(bstat.get("sleep_mode", False))
            if include_notifications:
                ok_n, nresp, _ = bridge_request("/notifications", timeout=4.0, cfg=cfg)
                if ok_n and isinstance(nresp, dict) and isinstance(nresp.get("notifications"), list):
                    for item in nresp["notifications"][:25]:
                        if isinstance(item, dict):
                            pkg = str(item.get("package") or "")
                            notifications.append({
                                "id": str(item.get("key") or f"{pkg}|{item.get('title', '')}"),
                                "key": str(item.get("key") or ""),
                                "package": pkg,
                                "app": pkg.split(".")[-1] if pkg else "",
                                "title": str(item.get("title") or ""),
                                "text": str(item.get("text") or ""),
                            })
                    telemetry["notification_count"] = len(notifications)

    payload: Dict[str, Any] = {
        "ok": True,
        "mode": "standalone_python",
        "version": SERVER_VERSION,
        "platform": sys.platform,
        "ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **telemetry,
        "lan_ip": str(cfg.get("lan_ip") or ""),
        "tailscale_ip": str(cfg.get("tailscale_ip") or ""),
        "sessions": {
            "active_mirror": mir["active_mirror"],
            "mirror_pid": mir["pid"],
            "video_codec": str(cfg.get("default_scrcpy_codec") or ("av1" if os.name == "nt" else "h264")),
            "beam_audio": beam,
        },
        "agent_guardrails": {
            "agent_mcp_enabled": _as_bool(cfg.get("agent_mcp_enabled"), True),
            "agent_mcp_port": int(cfg.get("agent_mcp_port") or DEFAULT_MCP_PORT),
            "agent_allow_input": _as_bool(cfg.get("agent_allow_input"), True),
            "agent_allow_shell": _as_bool(cfg.get("agent_allow_shell"), False),
            "agent_allow_file_transfer": _as_bool(cfg.get("agent_allow_file_transfer"), True),
        },
    }
    if include_notifications:
        payload["notifications"] = notifications
    return payload


# ---------------------------------------------------------------------------
# Tool Definitions (12 Read/Write Intent-Shaped Tools)
# ---------------------------------------------------------------------------

def _tool(
    name: str,
    title: str,
    desc: str,
    props: Dict[str, Any],
    required: Optional[List[str]] = None,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = True,
    open_world: bool = False,
) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return {
        "name": name,
        "title": title,
        "description": desc,
        "inputSchema": schema,
        "annotations": {
            "title": title,
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
            "openWorldHint": open_world,
        },
    }


TOOLS_SPEC: List[Dict[str, Any]] = [
    _tool(
        "pixel_status",
        "Get Live Pixel Device & Session Status",
        "Read unified Android/Pixel ADB connection state, battery %, charging, thermal °C, screen/lock state, foreground app, IP/Tailscale IP, active scrcpy/Flex/Webcam/audio sessions, and safety guardrails.",
        {
            "refresh": {"type": "boolean", "description": "Trigger fresh ADB/discovery probe (default true)."},
            "include_notifications": {"type": "boolean", "description": "Include active notification items in the response (default false)."},
        },
        read_only=True,
        idempotent=True,
    ),
    _tool(
        "pixel_sessions",
        "Manage Mirror, Flex Display, Webcam & Audio Bridge Sessions",
        "Start, stop, toggle, or inspect scrcpy mirroring sessions (mirror, screen_off_mirror, flex_display, webcam) and Beam raw-PCM audio_bridge.",
        {
            "action": {"type": "string", "enum": ["status", "start", "stop", "toggle"]},
            "session": {"type": "string", "enum": ["mirror", "screen_off_mirror", "flex_display", "webcam", "audio_bridge"]},
            "codec": {"type": "string", "enum": ["av1", "h265", "h264"]},
            "bitrate": {"type": "string", "description": "Video bitrate e.g. '12M' or '16M'."},
            "resolution": {"type": "string", "description": "Flex display WxH/DPI (e.g. '1280x960/240') or webcam WxH (e.g. '1920x1080')."},
            "max_fps": {"type": "integer", "minimum": 15, "maximum": 120},
            "include_audio": {"type": "boolean"},
        },
        required=["action"],
        read_only=False,
        idempotent=False,
    ),
    _tool(
        "pixel_adb_connection",
        "Manage ADB USB & Wireless Connections",
        "List connected ADB devices, connect over wireless LAN/Tailscale, switch to USB, run auto-reconnect discovery, or pin device_serial in config.",
        {
            "action": {"type": "string", "enum": ["list_devices", "connect_wireless", "switch_usb", "reconnect", "pin_serial"]},
            "host": {"type": "string", "description": "IP or hostname for connect_wireless (defaults to configured lan_ip/tailscale_ip)."},
            "port": {"type": "integer", "minimum": 1, "maximum": 65535},
            "serial": {"type": "string", "description": "Device serial for pin_serial or switch_usb."},
        },
        required=["action"],
        read_only=False,
        idempotent=True,
    ),
    _tool(
        "pixel_notifications",
        "Read, Post & Dismiss Android Notifications",
        "List active Android notifications (respecting unredacted_notifications config), post a local notification, or dismiss/snooze a notification by key.",
        {
            "action": {"type": "string", "enum": ["list", "post", "dismiss"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "package": {"type": "string", "description": "Optional package substring filter for list."},
            "title": {"type": "string", "description": "Notification title (for post)."},
            "text": {"type": "string", "description": "Notification body text (for post)."},
            "tag": {"type": "string", "description": "Notification tag identifier (for post, default 'pixel-agent')."},
            "key": {"type": "string", "description": "Notification key from list output (for dismiss)."},
        },
        required=["action"],
        read_only=False,
        idempotent=False,
    ),
    _tool(
        "pixel_clipboard",
        "Read or Write Android Clipboard",
        "Get or set the Android device clipboard using Pixel Mesh HTTP (:1822) with ADB fallback.",
        {
            "action": {"type": "string", "enum": ["get", "set"]},
            "text": {"type": "string", "description": "UTF-8 text to write to device clipboard (required for set)."},
        },
        required=["action"],
        read_only=False,
        idempotent=True,
    ),
    _tool(
        "pixel_apps",
        "Inspect, Launch, Stop Apps & Open URLs",
        "List installed Android packages, check foreground activity, launch an app by package name, force-stop a package, or open an http/https URL.",
        {
            "action": {"type": "string", "enum": ["list_installed", "foreground", "launch", "force_stop", "open_url"]},
            "package": {"type": "string", "description": "Android package name e.g. 'com.android.settings'."},
            "url": {"type": "string", "description": "http:// or https:// URL to open on device."},
            "filter": {"type": "string", "description": "Case-insensitive package substring filter for list_installed."},
            "third_party_only": {"type": "boolean", "description": "Only list user-installed apps (default false)."},
        },
        required=["action"],
        read_only=False,
        idempotent=False,
    ),
    _tool(
        "pixel_input",
        "Inject Touch, Swipe, Text & Keyevent Input",
        "Send tap, swipe, text, or Android keyevent input over ADB (gated by agent_allow_input in ~/.config/pixel/config.json).",
        {
            "action": {"type": "string", "enum": ["tap", "swipe", "text", "keyevent"]},
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "x2": {"type": "integer"},
            "y2": {"type": "integer"},
            "duration_ms": {"type": "integer", "minimum": 10, "maximum": 5000},
            "text": {"type": "string"},
            "keycode": {"type": ["string", "integer"], "description": "Android keycode number (e.g. 3=HOME, 4=BACK) or KEYCODE_* name."},
            "long_press": {"type": "boolean"},
        },
        required=["action"],
        read_only=False,
        idempotent=False,
    ),
    _tool(
        "pixel_capture",
        "Capture Device Screenshot or UI XML Hierarchy",
        "Capture a PNG screenshot via first-party :1822 AccessibilityService.takeScreenshot() (PolicyGate-protected, zero-popup, works over Tailscale without ADB) with ADB screencap fallback, or dump the live UI accessibility tree XML via uiautomator dump.",
        {
            "mode": {"type": "string", "enum": ["screenshot", "ui_xml"]},
            "output_path": {"type": "string", "description": "Optional local destination file path (defaults to temp directory)."},
            "include_xml": {"type": "boolean", "description": "Include XML content inline for ui_xml mode (default true, capped at 32 KB)."},
        },
        required=["mode"],
        read_only=True,
        idempotent=True,
    ),
    _tool(
        "pixel_files",
        "List, Push & Pull Files on /sdcard/",
        "Safely list, push, or pull files strictly under /sdcard/ or /storage/emulated/0/ (rejects path traversal and unsafe characters).",
        {
            "action": {"type": "string", "enum": ["list", "push", "pull"]},
            "remote_path": {"type": "string", "description": "Android path under /sdcard/ or /storage/emulated/0/."},
            "local_path": {"type": "string", "description": "Local file path (required for push; optional for pull)."},
        },
        required=["action"],
        read_only=False,
        idempotent=False,
    ),
    _tool(
        "pixel_system",
        "Control Device System Toggles, Brightness, Power & Volume",
        "Control Wi-Fi, Bluetooth, Do Not Disturb, screen brightness, stay_awake, wake, sleep, and volume streams over ADB.",
        {
            "action": {"type": "string", "enum": ["wifi", "bluetooth", "dnd", "brightness", "stay_awake", "wake", "sleep", "volume"]},
            "enabled": {"type": "boolean"},
            "value": {"type": "integer", "description": "Brightness 0..255 or volume level 0..25."},
            "mode": {"type": "string", "description": "DND mode (off|priority|total|alarms), brightness 'auto', stay_awake (usb|ac|true|false), or volume (up|down|mute|set)."},
            "stream": {"type": "string", "enum": ["media", "ring", "alarm", "notification"]},
        },
        required=["action"],
        read_only=False,
        idempotent=True,
    ),
    _tool(
        "pixel_mesh_command",
        "Inspect & Configure Termux Mesh Hosts and Probe Status",
        "List, update, or remove configured peer mesh endpoints (primary/secondary/bookcast/apollo) and run non-destructive HTTP /v1/status health checks.",
        {
            "action": {"type": "string", "enum": ["list_hosts", "set_host", "remove_host", "probe_status"]},
            "alias": {"type": "string", "description": "Host alias e.g. 'primary', 'secondary', 'bookcast', 'apollo'."},
            "url": {"type": "string", "description": "Endpoint URL (http:// or https://) for set_host."},
        },
        required=["action"],
        read_only=False,
        idempotent=True,
        open_world=True,
    ),
    _tool(
        "pixel_config",
        "Read or Update ~/.config/pixel/config.json Settings & Guardrails",
        "Get current configuration (with all secret tokens redacted) or update non-secret device endpoints and agent safety guardrails.",
        {
            "action": {"type": "string", "enum": ["get", "set"]},
            "updates": {"type": "object", "description": "Key-value pairs to update in ~/.config/pixel/config.json (for set)."},
        },
        required=["action"],
        read_only=False,
        idempotent=True,
    ),
    _tool(
        "pixel_ui_tree",
        "Fetch Fast Structured UI / Accessibility Tree",
        "Fetch structured UI/Accessibility tree of the Android screen: tries first-party Pixel Mesh :1822 /ui/tree (indexed elements + phone_state, PolicyGate-protected) -> android-cli -> uiautomator fallback.",
        {
            "backend": {"type": "string", "enum": ["auto", "bridge", "android_cli", "uiautomator"], "default": "auto"},
            "flat": {"type": "boolean", "default": True},
            "full": {"type": "boolean", "default": False},
        },
        read_only=True,
        idempotent=True,
    ),
    _tool(
        "pixel_bridge_call",
        "Call Authenticated Homelab Android Bridge (:1822) REST Endpoint",
        "Call any authenticated REST endpoint on the Android Homelab companion HTTP bridge (:1822) over Tailscale or LAN (e.g. /status, /shizuku/status, /shizuku/action, /telemetry/sync, /notify, /bt/devices, /location).",
        {
            "path": {"type": "string", "description": "Endpoint path starting with '/', e.g. '/status' or '/shizuku/status'."},
            "method": {"type": "string", "enum": ["GET", "POST"], "default": "GET"},
            "payload": {"type": "object", "description": "Optional JSON request body for POST."},
            "timeout": {"type": "number", "minimum": 1, "maximum": 60, "default": 10},
        },
        required=["path"],
        read_only=False,
        idempotent=False,
    ),
    _tool(
        "pixel_shizuku_inspect",
        "Inspect Read-Only UID 2000 Shizuku Telemetry & Security Posture",
        "Run a read-only UID 2000 Shizuku telemetry, thermal, cellular RF, Bluetooth, Wi-Fi, crash-log, or security posture audit via the Android Homelab bridge (:1822).",
        {
            "target": {"type": "string", "enum": list(SHIZUKU_INSPECT_TARGETS), "default": "status"},
            "raw": {"type": "boolean", "default": False, "description": "Fetch raw text output (/shizuku/inspect-raw/<target>) instead of JSON summary."},
        },
        read_only=True,
        idempotent=True,
    ),
    _tool(
        "pixel_airpods_handoff",
        "Deterministic Bidirectional AirPods Handoff (macOS <-> Pixel)",
        "Switch AirPods between macOS (blueutil + SwitchAudioSource pinning local mic) and Android/Pixel via the Homelab :1822 bridge (/airpods/connect and /airpods/disconnect).",
        {
            "direction": {"type": "string", "enum": ["to_mac", "to_pixel"]},
            "airpods_mac": {"type": "string", "description": "Optional Bluetooth MAC address override."},
        },
        required=["direction"],
        read_only=False,
        idempotent=True,
    ),
    _tool(
        "pixel_adb_shell",
        "Run Guardrailed ADB Shell Command",
        "Execute an adb shell command on the connected Android device (requires agent_allow_shell=true in ~/.config/pixel/config.json; audited to audit.jsonl).",
        {
            "command": {"type": "string", "description": "Shell command to run via adb shell."},
            "timeout": {"type": "number", "minimum": 1, "maximum": 60, "default": 15},
        },
        required=["command"],
        read_only=False,
        destructive=True,
        idempotent=False,
    ),
    _tool(
        "pixel_termux_exec",
        "Run Guardrailed Termux SSH (:8022) Command",
        "Execute a command on Android Termux over Tailscale/LAN OpenSSH (:8022) (requires agent_allow_shell=true in ~/.config/pixel/config.json; audited to audit.jsonl).",
        {
            "command": {"type": "string", "description": "Command to execute over Termux SSH."},
            "timeout": {"type": "number", "minimum": 1, "maximum": 60, "default": 15},
        },
        required=["command"],
        read_only=False,
        destructive=True,
        idempotent=False,
    ),
]

RESOURCES_SPEC: List[Dict[str, Any]] = [
    {"uri": "pixel://status", "name": "Live Device Status", "description": "Unified ADB, battery, thermal, screen, foreground app, and session snapshot.", "mimeType": "application/json"},
    {"uri": "pixel://sessions", "name": "Active Sessions", "description": "Active scrcpy mirror/Flex/Webcam and Beam raw-PCM audio bridge state.", "mimeType": "application/json"},
    {"uri": "pixel://devices", "name": "ADB Devices", "description": "Connected ADB USB and wireless endpoints with transport classification.", "mimeType": "application/json"},
    {"uri": "pixel://config", "name": "Pixel Configuration", "description": "Current ~/.config/pixel/config.json settings and guardrails (tokens redacted).", "mimeType": "application/json"},
]

PROMPTS_SPEC: List[Dict[str, Any]] = [
    {
        "name": "start-flex-workspace",
        "description": "Verify ADB connectivity, start a scrcpy Flex virtual display workspace, and optionally enable Beam raw-PCM audio.",
        "arguments": [
            {"name": "codec", "description": "Video codec: av1, h265, or h264", "required": False},
            {"name": "resolution", "description": "Virtual display WxH/DPI (default 1280x960/240)", "required": False},
            {"name": "enable_audio", "description": "true/false to start Beam audio bridge", "required": False},
        ],
    },
    {
        "name": "diagnose-adb-and-scrcpy",
        "description": "Diagnose offline or flaky ADB/scrcpy connections across USB, LAN mDNS, and Tailscale.",
        "arguments": [],
    },
    {
        "name": "capture-and-triage-phone",
        "description": "Inspect live Android notifications, foreground app, and optional screenshot/UI tree to triage pending items.",
        "arguments": [
            {"name": "include_screenshot", "description": "true/false to capture a screenshot", "required": False},
        ],
    },
]


# ---------------------------------------------------------------------------
# Tool Execution Engine (Real ADB, scrcpy, Beam, Clipboard, Mesh, Config)
# ---------------------------------------------------------------------------

def _validate_sdcard_path(remote_path: str) -> Tuple[bool, str]:
    p = remote_path.strip()
    if not p:
        return False, "remote_path is required"
    if not (p == "/sdcard" or p.startswith("/sdcard/") or p == "/storage/emulated/0" or p.startswith("/storage/emulated/0/")):
        return False, "remote_path must stay strictly under /sdcard/ or /storage/emulated/0/"
    if ".." in p.split("/") or any(ch in p for ch in (";", "|", "`", "$", "\n", "\r", "\x00")):
        return False, "remote_path contains forbidden traversal or shell metacharacters"
    return True, p


def _stop_standalone_scrcpy() -> Tuple[bool, str]:
    global _SCRCPY_PROC, _ACTIVE_MIRROR_MODE
    stopped = False
    with _SESSION_LOCK:
        proc = _SCRCPY_PROC
        _SCRCPY_PROC = None
        _ACTIVE_MIRROR_MODE = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        stopped = True
    return stopped, ("Stopped active scrcpy session." if stopped else "No active standalone scrcpy session.")


def _start_standalone_scrcpy(session: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    global _SCRCPY_PROC, _ACTIVE_MIRROR_MODE
    _stop_standalone_scrcpy()
    serial = resolve_or_reconnect_adb(allow_discovery=True)
    if not serial:
        return False, {"ok": False, "error": "device_offline", "hint": "Connect USB or run pixel_adb_connection(action='reconnect')."}

    cfg = load_config()
    codec = str(args.get("codec") or cfg.get("default_scrcpy_codec") or ("av1" if os.name == "nt" else "h264")).lower()
    if codec not in ("av1", "h265", "h264"):
        codec = "h264"
    bitrate = str(args.get("bitrate") or ("12M" if session == "flex_display" else "16M")).strip()
    if not SAFE_BITRATE_RE.match(bitrate):
        return False, {"ok": False, "error": "invalid_bitrate"}
    max_fps = int(args.get("max_fps") or (120 if os.name == "nt" else 60))
    max_fps = max(15, min(120, max_fps))
    beam = probe_beam_audio()
    include_audio = _as_bool(args.get("include_audio"), False) and not beam.get("streaming")

    cmd = [resolve_binary("scrcpy"), "-s", serial]
    if os.name == "nt":
        cmd.append("--hwdec=auto")
    elif sys.platform == "darwin":
        cmd.extend(["--hwdec=disabled", "--render-driver=opengl"])

    if session == "screen_off_mirror":
        cmd.extend([
            f"--video-codec={codec}", f"--video-bit-rate={bitrate}", f"--max-fps={max_fps}",
            "--keyboard=uhid", "--turn-screen-off", "--power-off-on-close", "--keep-active", "--window-title=Pixel Mirror",
        ])
    elif session == "mirror":
        cmd.extend([
            f"--video-codec={codec}", f"--video-bit-rate={bitrate}", f"--max-fps={max_fps}",
            "--keyboard=uhid", "--keep-active", "--window-title=Pixel Mirror",
        ])
    elif session == "flex_display":
        res = str(args.get("resolution") or "1280x960/240").strip()
        if not SAFE_RES_RE.match(res):
            return False, {"ok": False, "error": "invalid_resolution", "expected": "WxH/DPI e.g. 1280x960/240"}
        cmd.extend([
            f"--new-display={res}", "--flex-display", "--no-vd-destroy-content",
            f"--video-codec={codec}", f"--video-bit-rate={bitrate}", f"--max-fps={max_fps}",
            "--keyboard=uhid", "--turn-screen-off", "--keep-active", "--window-title=Pixel Flex Display",
        ])
    elif session == "webcam":
        res = str(args.get("resolution") or "1920x1080").strip()
        if not re.match(r"^[0-9]{3,4}x[0-9]{3,4}$", res):
            return False, {"ok": False, "error": "invalid_resolution", "expected": "WxH e.g. 1920x1080"}
        cmd.extend([
            "--video-source=camera", "--camera-facing=back", f"--camera-size={res}",
            f"--camera-fps={min(60, max_fps)}", "--window-title=Pixel Camera",
        ])
    else:
        return False, {"ok": False, "error": f"unsupported_session: {session}"}

    if not include_audio:
        cmd.append("--no-audio")

    env = os.environ.copy()
    adb_bin = resolve_binary("adb")
    if Path(adb_bin).exists():
        env["ADB"] = adb_bin

    # A file, not a pipe: nobody reads stderr during a long session, and a full pipe freezes scrcpy.
    with tempfile.TemporaryFile() as err_fh:
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err_fh, stdin=subprocess.DEVNULL, env=env)
        except Exception as e:
            return False, {"ok": False, "error": f"scrcpy_launch_failed: {e}"}
        time.sleep(0.35)
        exited = proc.poll() is not None
        err_txt = ""
        if exited:
            err_fh.seek(0)
            err_txt = err_fh.read().decode("utf-8", errors="replace").strip()
    if exited:
        return False, {"ok": False, "error": "scrcpy_exited_immediately", "exit_code": proc.returncode, "stderr": err_txt[-400:]}

    with _SESSION_LOCK:
        _SCRCPY_PROC = proc
        _ACTIVE_MIRROR_MODE = session
    return True, {"ok": True, "session": session, "serial": serial, "codec": codec, "pid": proc.pid, "include_audio": include_audio}


def _clipboard_set(text: str) -> Tuple[bool, Dict[str, Any]]:
    cfg = load_config()
    hosts = [h for h in (str(cfg.get("tailscale_ip") or ""), str(cfg.get("lan_ip") or "")) if h]
    tasker_port = resolve_bridge_port(cfg)
    tok = load_tasker_token()
    for host in hosts:
        try:
            headers = {"Content-Type": "application/json"}
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
                headers["X-Token"] = tok
            req = urllib.request.Request(
                f"http://{host}:{tasker_port}/clipboard/set",
                data=json.dumps({"text": text}).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with _open_with_token(req, timeout=1.5) as resp:
                if 200 <= resp.status < 300:
                    return True, {"ok": True, "tier": "bridge_1822", "chars": len(text)}
        except Exception:
            pass

    serial = resolve_or_reconnect_adb(allow_discovery=True)
    if serial:
        escaped = text.replace("'", "'\"'\"'")
        rc2, _, _ = run_adb(["-s", serial, "shell", f"cmd clipboard set '{escaped}'"], timeout=4.0)
        if rc2 == 0:
            return True, {"ok": True, "tier": "adb_cmd", "chars": len(text)}

    return False, {"ok": False, "error": "clipboard_set_failed", "hint": "Ensure Pixel Mesh bridge (:1822) or ADB is reachable."}


def _clipboard_get() -> Tuple[bool, Dict[str, Any]]:
    cfg = load_config()
    hosts = [h for h in (str(cfg.get("tailscale_ip") or ""), str(cfg.get("lan_ip") or "")) if h]
    tasker_port = resolve_bridge_port(cfg)
    tok = load_tasker_token()
    for host in hosts:
        try:
            headers: Dict[str, str] = {}
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
                headers["X-Token"] = tok
            req = urllib.request.Request(f"http://{host}:{tasker_port}/clipboard/get", headers=headers, method="GET")
            with _open_with_token(req, timeout=1.5) as resp:
                if 200 <= resp.status < 300:
                    raw = resp.read().decode("utf-8", errors="replace").rstrip("\r\n")
                    if raw.lstrip().startswith("{"):
                        doc = json.loads(raw)
                        val = str(doc.get("text") or doc.get("clipboard") or "")
                    else:
                        val = raw
                    return True, {"ok": True, "tier": "bridge_1822", "text": val, "chars": len(val)}
        except Exception:
            pass

    return False, {"ok": False, "error": "clipboard_get_failed", "hint": "Device offline or Android 17 background clipboard read requires Pixel Mesh bridge (:1822)."}


def execute_tool(name: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    """Runs a tool; a bad argument or a failed write becomes an error reply, not a dead server."""
    try:
        return _execute_tool(name, args)
    except (ValueError, TypeError, OverflowError) as e:
        return False, {"ok": False, "error": "invalid_argument", "detail": str(e)[:300]}
    except Exception as e:
        return False, {"ok": False, "error": "tool_failed", "detail": f"{type(e).__name__}: {e}"[:300]}


def _execute_tool(name: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    cfg = load_config()
    if not isinstance(args, dict):
        args = {}

    if name == "pixel_status":
        refresh = _as_bool(args.get("refresh"), True)
        inc_notif = _as_bool(args.get("include_notifications"), False)
        return True, build_status_snapshot(refresh=refresh, include_notifications=inc_notif)

    if name == "pixel_sessions":
        action = str(args.get("action") or "status").lower()
        session = str(args.get("session") or "screen_off_mirror").lower()
        if action == "status":
            return True, {"ok": True, "mirror": get_active_mirror_state(), "beam_audio": probe_beam_audio()}
        if session == "audio_bridge":
            res = request_beam_audio_action(action)
            return bool(res.get("ok")), res
        if action == "stop":
            stopped, msg = _stop_standalone_scrcpy()
            return True, {"ok": True, "stopped": stopped, "message": msg}
        if action == "toggle":
            cur = get_active_mirror_state()["active_mirror"]
            if cur == session:
                stopped, msg = _stop_standalone_scrcpy()
                return True, {"ok": True, "stopped": stopped, "message": msg}
            return _start_standalone_scrcpy(session, args)
        if action == "start":
            return _start_standalone_scrcpy(session, args)
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_adb_connection":
        action = str(args.get("action") or "list_devices").lower()
        if action == "list_devices":
            devs, stale = list_adb_devices_detailed()
            return True, {"ok": True, "devices": devs, "stale_offline": stale, "preferred": pick_preferred_serial(devs, cfg)}
        if action == "reconnect":
            serial = resolve_or_reconnect_adb(allow_discovery=True)
            if serial:
                return True, {"ok": True, "connected": True, "serial": serial, "transport": classify_transport(serial, cfg)}
            return False, {"ok": False, "connected": False, "error": "no_device_found"}
        if action == "connect_wireless":
            host = str(args.get("host") or cfg.get("lan_ip") or cfg.get("tailscale_ip") or "").strip()
            port = int(args.get("port") or cfg.get("adb_port") or 5555)
            if not host or not SAFE_HOST_RE.match(host):
                return False, {"ok": False, "error": "invalid_or_missing_host"}
            target = host if ":" in host else f"{host}:{port}"
            rc, out, err = run_adb(["connect", target], timeout=5.0)
            ok = rc == 0 and ("connected" in out.lower())
            return ok, {"ok": ok, "target": target, "stdout": out, "stderr": err}
        if action == "switch_usb":
            serial = str(args.get("serial") or "").strip() or resolve_or_reconnect_adb(allow_discovery=False)
            if not serial:
                return False, {"ok": False, "error": "device_offline"}
            rc, out, err = run_adb(["-s", serial, "usb"], timeout=5.0)
            return rc == 0, {"ok": rc == 0, "serial": serial, "stdout": out, "stderr": err}
        if action == "pin_serial":
            serial = str(args.get("serial") or "").strip()
            if serial and not SAFE_HOST_RE.match(serial):
                return False, {"ok": False, "error": "invalid_serial"}
            cfg["device_serial"] = serial
            cfg["usb_serial"] = serial
            save_config(cfg)
            return True, {"ok": True, "device_serial": serial, "note": "Empty string enables automatic first-device detection."}
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_notifications":
        action = str(args.get("action") or "list").lower()
        serial = resolve_or_reconnect_adb(allow_discovery=True)
        if not serial:
            return False, {"ok": False, "error": "device_offline"}
        if action == "list":
            limit = max(1, min(100, int(args.get("limit") or 25)))
            pkg_filter = str(args.get("package") or "").strip().lower()
            flag = " --noredact" if _as_bool(cfg.get("unredacted_notifications"), True) else ""
            rc, out, err = run_adb(["-s", serial, "shell", f"dumpsys notification{flag} | grep -E 'NotificationRecord\\(|android\\.title=|android\\.text=|android\\.bigText=' | head -n 400"], timeout=7.0)
            if rc != 0 and not out:
                return False, {"ok": False, "error": f"dumpsys_failed: {err}"}
            items = parse_notifications(out.splitlines(), max_items=limit)
            if pkg_filter:
                items = [it for it in items if pkg_filter in it["package"].lower() or pkg_filter in it["app"].lower()]
            return True, {"ok": True, "count": len(items), "unredacted": _as_bool(cfg.get("unredacted_notifications"), True), "notifications": items}
        if action == "post":
            title = str(args.get("title") or "Pixel Agent").strip()[:120]
            text = str(args.get("text") or "").strip()[:500]
            tag = str(args.get("tag") or "pixel-agent").strip()
            if not text:
                return False, {"ok": False, "error": "text is required for post"}
            if not SAFE_TAG_RE.match(tag):
                return False, {"ok": False, "error": "invalid_tag"}
            t_esc = title.replace("'", "'\"'\"'")
            b_esc = text.replace("'", "'\"'\"'")
            rc, out, err = run_adb(["-s", serial, "shell", f"cmd notification post -t '{t_esc}' '{tag}' '{b_esc}'"], timeout=5.0)
            return rc == 0, {"ok": rc == 0, "tag": tag, "title": title, "stdout": out, "stderr": err}
        if action == "dismiss":
            key = str(args.get("key") or "").strip()
            if not key or "\n" in key or "\r" in key:
                return False, {"ok": False, "error": "valid notification key is required"}
            k_esc = key.replace("'", "'\"'\"'")
            rc, out, err = run_adb(["-s", serial, "shell", f"cmd notification snooze --for 86400000 '{k_esc}'"], timeout=5.0)
            ok = rc == 0 and "exception" not in (out + err).lower()
            return ok, {"ok": ok, "key": key, "stdout": out, "stderr": err}
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_clipboard":
        action = str(args.get("action") or "get").lower()
        if action == "get":
            return _clipboard_get()
        if action == "set":
            text = args.get("text")
            if not isinstance(text, str):
                return False, {"ok": False, "error": "text string is required"}
            return _clipboard_set(text)
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_apps":
        action = str(args.get("action") or "foreground").lower()
        serial = resolve_or_reconnect_adb(allow_discovery=True)
        if not serial:
            return False, {"ok": False, "error": "device_offline"}
        if action == "list_installed":
            cmd = ["-s", serial, "shell", "pm", "list", "packages"]
            if _as_bool(args.get("third_party_only")):
                cmd.append("-3")
            rc, out, err = run_adb(cmd, timeout=8.0)
            if rc != 0:
                return False, {"ok": False, "error": err or "pm list failed"}
            flt = str(args.get("filter") or "").strip().lower()
            pkgs = sorted([ln.removeprefix("package:").strip() for ln in out.splitlines() if ln.startswith("package:")])
            if flt:
                pkgs = [p for p in pkgs if flt in p.lower()]
            return True, {"ok": True, "count": len(pkgs), "packages": pkgs[:300]}
        if action == "foreground":
            rc, out, err = run_adb(["-s", serial, "shell", "dumpsys activity activities | grep -E 'topResumedActivity=|mResumedActivity:' | head -n 4"], timeout=5.0)
            fg = parse_foreground_app(out)
            pkg = fg.split("/", 1)[0] if "/" in fg else fg
            return rc == 0, {"ok": rc == 0, "foreground_activity": fg, "package": pkg, "stderr": err}
        if action == "launch":
            pkg = str(args.get("package") or "").strip()
            if not PKG_RE.match(pkg):
                return False, {"ok": False, "error": "invalid_package_name"}
            rc, out, err = run_adb(["-s", serial, "shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"], timeout=6.0)
            return rc == 0, {"ok": rc == 0, "package": pkg, "stdout": out, "stderr": err}
        if action == "force_stop":
            pkg = str(args.get("package") or "").strip()
            if not PKG_RE.match(pkg):
                return False, {"ok": False, "error": "invalid_package_name"}
            rc, out, err = run_adb(["-s", serial, "shell", "am", "force-stop", pkg], timeout=5.0)
            return rc == 0, {"ok": rc == 0, "package": pkg, "stdout": out, "stderr": err}
        if action == "open_url":
            url = str(args.get("url") or "").strip()
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                return False, {"ok": False, "error": "url must use http:// or https://"}
            u_esc = url.replace("'", "'\"'\"'")
            rc, out, err = run_adb(["-s", serial, "shell", f"am start -a android.intent.action.VIEW -d '{u_esc}'"], timeout=6.0)
            return rc == 0, {"ok": rc == 0, "url": url, "stdout": out, "stderr": err}
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_input":
        if not _as_bool(cfg.get("agent_allow_input"), True):
            return False, {
                "ok": False,
                "error": "agent_input_disabled",
                "hint": "Set agent_allow_input=true in ~/.config/pixel/config.json to allow synthetic input injection.",
            }
        action = str(args.get("action") or "").lower()
        serial = resolve_or_reconnect_adb(allow_discovery=True)
        if not serial:
            return False, {"ok": False, "error": "device_offline"}
        if action == "tap":
            if "x" not in args or "y" not in args:
                return False, {"ok": False, "error": "x and y coordinates are required"}
            x, y = int(args["x"]), int(args["y"])
            rc, out, err = run_adb(["-s", serial, "shell", "input", "tap", str(x), str(y)], timeout=4.0)
            return rc == 0, {"ok": rc == 0, "action": "tap", "x": x, "y": y, "stderr": err}
        if action == "swipe":
            for k in ("x", "y", "x2", "y2"):
                if k not in args:
                    return False, {"ok": False, "error": f"{k} is required for swipe"}
            x, y, x2, y2 = int(args["x"]), int(args["y"]), int(args["x2"]), int(args["y2"])
            dur = max(10, min(5000, int(args.get("duration_ms") or 300)))
            rc, _, err = run_adb(["-s", serial, "shell", "input", "swipe", str(x), str(y), str(x2), str(y2), str(dur)], timeout=6.0)
            return rc == 0, {"ok": rc == 0, "action": "swipe", "from": [x, y], "to": [x2, y2], "duration_ms": dur, "stderr": err}
        if action == "text":
            txt = str(args.get("text") or "")
            if not txt or len(txt) > 500:
                return False, {"ok": False, "error": "text must be 1..500 characters"}
            safe_txt = re.sub(r"[^a-zA-Z0-9._:@/+\- ]", "", txt).replace(" ", "%s")
            if not safe_txt:
                return False, {"ok": False, "error": "text contains only unsupported characters for ADB input text; use pixel_clipboard instead"}
            rc, _, err = run_adb(["-s", serial, "shell", "input", "text", safe_txt], timeout=5.0)
            return rc == 0, {"ok": rc == 0, "action": "text", "chars": len(txt), "stderr": err}
        if action == "keyevent":
            kc = str(args.get("keycode") or "").strip()
            if not KEYCODE_RE.match(kc):
                return False, {"ok": False, "error": "invalid_keycode (use integer 0..999 or KEYCODE_*)"}
            cmd = ["-s", serial, "shell", "input", "keyevent"]
            if _as_bool(args.get("long_press")):
                cmd.append("--longpress")
            cmd.append(kc)
            rc, _, err = run_adb(cmd, timeout=4.0)
            return rc == 0, {"ok": rc == 0, "action": "keyevent", "keycode": kc, "stderr": err}
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_capture":
        mode = str(args.get("mode") or "screenshot").lower()
        out_dir = Path(tempfile.gettempdir()) / "pixel-captures"
        out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if mode == "screenshot":
            dest = Path(str(args.get("output_path") or (out_dir / f"pixel-{stamp}.png"))).expanduser()
            dest.parent.mkdir(parents=True, exist_ok=True)
            if os.environ.get("PIXEL_SELFTEST_OFFLINE") != "1":
                ok_b, res_b, warn_b = bridge_request(
                    "/ui/screenshot",
                    method="POST",
                    payload={"format": "png", "max_width": 0, "include_base64": True},
                    timeout=8.0,
                    cfg=cfg,
                )
                if isinstance(res_b, dict):
                    err_b = str(res_b.get("error") or "")
                    if err_b.startswith("policy_gate_blocked"):
                        return False, res_b
                    if ok_b and res_b.get("base64"):
                        raw_bytes = base64.b64decode(str(res_b["base64"]))
                        dest.write_bytes(raw_bytes)
                        res_obj: Dict[str, Any] = {
                            "ok": True,
                            "mode": "screenshot",
                            "backend": str(res_b.get("backend") or "accessibility_take_screenshot"),
                            "path": str(dest),
                            "bytes": len(raw_bytes),
                            "width": int(res_b.get("width") or 0),
                            "height": int(res_b.get("height") or 0),
                            "foreground_package": str(res_b.get("foreground_package") or ""),
                        }
                        if warn_b:
                            res_obj["transport_warning"] = warn_b
                        return True, res_obj
            serial = resolve_or_reconnect_adb(allow_discovery=True)
            if not serial:
                return False, {"ok": False, "error": "device_offline"}
            remote_tmp = "/data/local/tmp/pixel_mcp_cap.png"
            rc1, _, err1 = run_adb(["-s", serial, "shell", "screencap", "-p", remote_tmp], timeout=8.0)
            if rc1 != 0:
                return False, {"ok": False, "error": f"screencap_failed: {err1}"}
            rc2, _, err2 = run_adb(["-s", serial, "pull", remote_tmp, str(dest)], timeout=10.0)
            run_adb(["-s", serial, "shell", "rm", "-f", remote_tmp], timeout=3.0)
            if rc2 != 0 or not dest.exists():
                return False, {"ok": False, "error": f"pull_failed: {err2}"}
            raw_bytes = dest.read_bytes()
            w, h = 0, 0
            if len(raw_bytes) >= 24 and raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
                w, h = struct.unpack(">II", raw_bytes[16:24])
            return True, {"ok": True, "mode": "screenshot", "backend": "adb_screencap", "path": str(dest), "bytes": len(raw_bytes), "width": w, "height": h}
        serial = resolve_or_reconnect_adb(allow_discovery=True)
        if not serial:
            return False, {"ok": False, "error": "device_offline"}
        if mode == "ui_xml":
            dest = Path(str(args.get("output_path") or (out_dir / f"pixel-ui-{stamp}.xml"))).expanduser()
            dest.parent.mkdir(parents=True, exist_ok=True)
            remote_tmp = "/data/local/tmp/pixel_mcp_ui.xml"
            rc1, _, err1 = run_adb(["-s", serial, "shell", "uiautomator", "dump", remote_tmp], timeout=12.0)
            if rc1 != 0:
                return False, {"ok": False, "error": f"uiautomator_dump_failed: {err1}"}
            rc2, _, err2 = run_adb(["-s", serial, "pull", remote_tmp, str(dest)], timeout=8.0)
            run_adb(["-s", serial, "shell", "rm", "-f", remote_tmp], timeout=3.0)
            if rc2 != 0 or not dest.exists():
                return False, {"ok": False, "error": f"pull_failed: {err2}"}
            xml_text = dest.read_text(encoding="utf-8", errors="replace")
            node_count = xml_text.count("<node ")
            res_obj: Dict[str, Any] = {"ok": True, "mode": "ui_xml", "path": str(dest), "bytes": len(xml_text.encode("utf-8")), "node_count": node_count}
            if _as_bool(args.get("include_xml"), True):
                res_obj["xml"] = xml_text[:32768]
                res_obj["truncated"] = len(xml_text) > 32768
            return True, res_obj
        return False, {"ok": False, "error": f"invalid_mode: {mode}"}

    if name == "pixel_files":
        if not _as_bool(cfg.get("agent_allow_file_transfer"), True):
            return False, {"ok": False, "error": "agent_file_transfer_disabled"}
        action = str(args.get("action") or "list").lower()
        remote = str(args.get("remote_path") or "/sdcard/Download")
        valid, clean_remote = _validate_sdcard_path(remote)
        if not valid:
            return False, {"ok": False, "error": "invalid_remote_path", "detail": clean_remote}
        serial = resolve_or_reconnect_adb(allow_discovery=True)
        if not serial:
            return False, {"ok": False, "error": "device_offline"}
        if action == "list":
            rc, out, err = run_adb(["-s", serial, "shell", f"ls -la {shlex.quote(clean_remote)}"], timeout=6.0)
            entries = [ln for ln in out.splitlines() if ln.strip()][:200]
            return rc == 0, {"ok": rc == 0, "remote_path": clean_remote, "entries": entries, "stderr": err}
        if action == "push":
            local = str(args.get("local_path") or "").strip()
            if not local or not Path(local).expanduser().exists():
                return False, {"ok": False, "error": "local_path does not exist"}
            rc, out, err = run_adb(["-s", serial, "push", str(Path(local).expanduser()), clean_remote], timeout=30.0)
            return rc == 0, {"ok": rc == 0, "local_path": local, "remote_path": clean_remote, "stdout": out, "stderr": err}
        if action == "pull":
            local = str(args.get("local_path") or (Path(tempfile.gettempdir()) / Path(clean_remote).name)).strip()
            dest = Path(local).expanduser()
            dest.parent.mkdir(parents=True, exist_ok=True)
            rc, out, err = run_adb(["-s", serial, "pull", clean_remote, str(dest)], timeout=30.0)
            return rc == 0, {"ok": rc == 0, "remote_path": clean_remote, "local_path": str(dest), "stdout": out, "stderr": err}
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_system":
        action = str(args.get("action") or "").lower()
        serial = resolve_or_reconnect_adb(allow_discovery=True)
        if not serial:
            return False, {"ok": False, "error": "device_offline"}
        if action == "wifi":
            on = _as_bool(args.get("enabled"), True)
            rc, out, err = run_adb(["-s", serial, "shell", "svc", "wifi", "enable" if on else "disable"], timeout=5.0)
            return rc == 0, {"ok": rc == 0, "wifi": on, "stdout": out, "stderr": err}
        if action == "bluetooth":
            on = _as_bool(args.get("enabled"), True)
            rc, out, err = run_adb(["-s", serial, "shell", "svc", "bluetooth", "enable" if on else "disable"], timeout=5.0)
            return rc == 0, {"ok": rc == 0, "bluetooth": on, "stdout": out, "stderr": err}
        if action == "dnd":
            mode = str(args.get("mode") or ("priority" if _as_bool(args.get("enabled"), True) else "off")).lower()
            mapped = {"off": "off", "false": "off", "priority": "priority", "on": "on", "total": "on", "alarms": "alarms"}.get(mode)
            if not mapped:
                return False, {"ok": False, "error": "invalid_dnd_mode (off|priority|total|alarms)"}
            rc, out, err = run_adb(["-s", serial, "shell", "cmd", "notification", "set_dnd", mapped], timeout=5.0)
            return rc == 0, {"ok": rc == 0, "dnd": mapped, "stdout": out, "stderr": err}
        if action == "brightness":
            if str(args.get("mode") or "").lower() == "auto":
                rc, _, err = run_adb(["-s", serial, "shell", "settings", "put", "system", "screen_brightness_mode", "1"], timeout=4.0)
                return rc == 0, {"ok": rc == 0, "brightness_mode": "auto", "stderr": err}
            if "value" not in args:
                return False, {"ok": False, "error": "value (0..255) or mode='auto' is required"}
            val = max(0, min(255, int(args["value"])))
            run_adb(["-s", serial, "shell", "settings", "put", "system", "screen_brightness_mode", "0"], timeout=4.0)
            rc, _, err = run_adb(["-s", serial, "shell", "settings", "put", "system", "screen_brightness", str(val)], timeout=4.0)
            return rc == 0, {"ok": rc == 0, "brightness": val, "stderr": err}
        if action == "stay_awake":
            mode = str(args.get("mode") or ("usb" if _as_bool(args.get("enabled"), True) else "false")).lower()
            if mode not in ("true", "false", "usb", "ac", "wireless"):
                return False, {"ok": False, "error": "invalid stay_awake mode (true|false|usb|ac|wireless)"}
            rc, out, err = run_adb(["-s", serial, "shell", "svc", "power", "stayon", mode], timeout=4.0)
            return rc == 0, {"ok": rc == 0, "stay_awake": mode, "stdout": out, "stderr": err}
        if action == "wake":
            rc, _, err = run_adb(["-s", serial, "shell", "input", "keyevent", "224"], timeout=4.0)
            return rc == 0, {"ok": rc == 0, "action": "wake", "stderr": err}
        if action == "sleep":
            rc, _, err = run_adb(["-s", serial, "shell", "input", "keyevent", "223"], timeout=4.0)
            return rc == 0, {"ok": rc == 0, "action": "sleep", "stderr": err}
        if action == "volume":
            mode = str(args.get("mode") or ("set" if "value" in args else "up")).lower()
            if mode == "up":
                rc, _, err = run_adb(["-s", serial, "shell", "input", "keyevent", "24"], timeout=4.0)
                return rc == 0, {"ok": rc == 0, "volume": "up", "stderr": err}
            if mode == "down":
                rc, _, err = run_adb(["-s", serial, "shell", "input", "keyevent", "25"], timeout=4.0)
                return rc == 0, {"ok": rc == 0, "volume": "down", "stderr": err}
            if mode == "mute":
                rc, _, err = run_adb(["-s", serial, "shell", "input", "keyevent", "164"], timeout=4.0)
                return rc == 0, {"ok": rc == 0, "volume": "mute_toggle", "stderr": err}
            if mode == "set" and "value" in args:
                stream_map = {"media": "3", "ring": "2", "alarm": "4", "notification": "5"}
                stream = stream_map.get(str(args.get("stream") or "media").lower(), "3")
                val = max(0, min(25, int(args["value"])))
                rc, out, err = run_adb(["-s", serial, "shell", "cmd", "media_session", "volume", "--stream", stream, "--set", str(val)], timeout=4.0)
                return rc == 0, {"ok": rc == 0, "stream": stream, "volume": val, "stdout": out, "stderr": err}
            return False, {"ok": False, "error": "invalid volume parameters"}
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_mesh_command":
        action = str(args.get("action") or "list_hosts").lower()
        hosts = load_mesh_hosts(cfg)
        if action == "list_hosts":
            return True, {"ok": True, "hosts": hosts, "env_file": str(mesh_env_path()), "config_file": str(primary_config_path())}
        if action == "set_host":
            alias = str(args.get("alias") or "").strip().lower()
            url = str(args.get("url") or "").strip()
            if not alias or not re.match(r"^[a-z0-9_-]{1,32}$", alias):
                return False, {"ok": False, "error": "invalid_alias"}
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                return False, {"ok": False, "error": "url must use http:// or https://"}
            mh = dict(cfg.get("mesh_hosts") or {})
            mh[alias] = url.rstrip("/")
            cfg["mesh_hosts"] = mh
            save_config(cfg)
            return True, {"ok": True, "alias": alias, "url": mh[alias], "hosts": load_mesh_hosts(cfg)}
        if action == "remove_host":
            alias = str(args.get("alias") or "").strip().lower()
            mh = dict(cfg.get("mesh_hosts") or {})
            removed = mh.pop(alias, None) is not None
            cfg["mesh_hosts"] = mh
            save_config(cfg)
            return True, {"ok": True, "alias": alias, "removed": removed, "hosts": load_mesh_hosts(cfg)}
        if action == "probe_status":
            alias_filter = str(args.get("alias") or "").strip().lower()
            targets = {k: v for k, v in hosts.items() if (not alias_filter or k == alias_filter)}
            if not targets:
                return True, {"ok": True, "results": {}, "note": "No mesh hosts configured."}
            tok_path = Path.home() / ".config" / "antigravity-mesh" / "token"
            mesh_tok = tok_path.read_text(encoding="utf-8").strip() if tok_path.exists() else ""
            results: Dict[str, Any] = {}
            owner_urls = set(load_mesh_hosts({"mesh_hosts": {}}).values())
            for k, url in targets.items():
                if os.environ.get("PIXEL_SELFTEST_OFFLINE") == "1":
                    results[k] = {"ok": False, "error": "offline_selftest_mode"}
                    continue
                probe_path = "/api/status" if k == "bookcast" else "/v1/status"
                hdrs = {"Accept": "application/json"}
                withheld = bool(mesh_tok) and not _mesh_token_allowed(url, url in owner_urls)
                if mesh_tok and not withheld:
                    hdrs["Authorization"] = f"Bearer {mesh_tok}"
                try:
                    req = urllib.request.Request(url.rstrip("/") + probe_path, headers=hdrs, method="GET")
                    with _open_with_token(req, timeout=3.5) as resp:
                        body = json.loads(resp.read().decode("utf-8", errors="replace"))
                        results[k] = {"ok": True, "status_code": resp.status, "summary": redact_secrets(body)}
                except Exception as e:
                    results[k] = {"ok": False, "error": str(e)}
                if withheld:
                    results[k]["token_withheld"] = "Not a local, tailnet or owner-configured https host; list it in the mesh config.env to send the token."
            return True, {"ok": True, "results": results}
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_config":
        action = str(args.get("action") or "get").lower()
        if action == "get":
            return True, {"ok": True, "path": str(primary_config_path()), "config": redact_secrets(cfg)}
        if action == "set":
            updates = args.get("updates")
            if not isinstance(updates, dict) or not updates:
                return False, {"ok": False, "error": "updates object is required"}
            applied: Dict[str, Any] = {}
            rejected: List[str] = []
            for k, v in updates.items():
                if k not in ALLOWED_CONFIG_KEYS:
                    rejected.append(str(k))
                    continue
                if k == "agent_mcp_port":
                    pv = int(v)
                    if not (1024 <= pv <= 65535):
                        rejected.append(k)
                        continue
                    cfg[k] = pv
                elif k in ("adb_port", "bridge_port", "tasker_port", "termux_ssh_port"):
                    pv = int(v)
                    if not (1 <= pv <= 65535):
                        rejected.append(k)
                        continue
                    cfg[k] = pv
                    if k == "bridge_port":
                        cfg["tasker_port"] = pv
                elif k in ("unredacted_notifications", "agent_mcp_enabled", "agent_allow_input", "agent_allow_shell", "agent_allow_file_transfer"):
                    cfg[k] = _as_bool(v)
                elif k == "mesh_hosts":
                    if not isinstance(v, dict):
                        rejected.append(k)
                        continue
                    cfg[k] = {str(hk).lower(): str(hv) for hk, hv in v.items() if hv}
                else:
                    cfg[k] = str(v)
                    if k == "device_serial":
                        cfg["usb_serial"] = str(v)
                    elif k == "usb_serial":
                        cfg["device_serial"] = str(v)
                applied[k] = cfg[k]
            saved = save_config(cfg)
            return True, {"ok": True, "path": str(saved), "applied": redact_secrets(applied), "rejected": rejected, "config": redact_secrets(cfg)}
        return False, {"ok": False, "error": f"invalid_action: {action}"}

    if name == "pixel_ui_tree":
        backend = str(args.get("backend") or "auto").lower()
        if backend in ("auto", "bridge"):
            ok_b, res_b, warn_b = bridge_request("/ui/tree", method="GET", timeout=5.0, cfg=cfg)
            if isinstance(res_b, dict) and str(res_b.get("error") or "").startswith("policy_gate_blocked"):
                return False, res_b
            if ok_b:
                extra = {"transport_warning": warn_b} if warn_b else None
                return True, _truncate_json_tree("homelab_bridge_1822", res_b, extra=extra)
            if backend == "bridge":
                return False, res_b if isinstance(res_b, dict) else {"ok": False, "error": str(res_b)}

        if backend in ("auto", "android_cli") and os.environ.get("PIXEL_SELFTEST_OFFLINE") != "1":
            acli = shutil.which("android") or str(Path.home() / ".local" / "bin" / ("android.exe" if os.name == "nt" else "android"))
            if acli and Path(acli).exists():
                cmd = [acli, "layout", "--no-idle"]
                serial = resolve_or_reconnect_adb(allow_discovery=False)
                if serial:
                    cmd.extend(["--device", serial])
                if _as_bool(args.get("flat"), True):
                    cmd.append("--flat")
                if _as_bool(args.get("full"), False):
                    cmd.append("--full")
                rc, out, err = run_cmd(cmd, timeout=15.0)
                if rc == 0 and out:
                    try:
                        parsed_tree = json.loads(out)
                    except Exception:
                        parsed_tree = out
                    return True, _truncate_json_tree("android_cli", parsed_tree)
                if backend == "android_cli":
                    return False, {"ok": False, "error": err or "android_cli_failed"}

        return execute_tool("pixel_capture", {"mode": "ui_xml", "include_xml": True})

    if name == "pixel_bridge_call":
        path = str(args.get("path") or "").strip()
        if not path.startswith("/") or any(c in path for c in ("\r", "\n", " ")):
            return False, {"ok": False, "error": "invalid_path (must start with '/')"}
        method = str(args.get("method") or "GET").upper()
        if method not in ("GET", "POST"):
            return False, {"ok": False, "error": "method must be GET or POST"}
        payload = args.get("payload") if isinstance(args.get("payload"), dict) else None
        timeout = max(1.0, min(60.0, float(args.get("timeout") or 10.0)))
        ok_b, res_b, warn_b = bridge_request(path, method=method, payload=payload, timeout=timeout, cfg=cfg)
        _audit_log(name, {"path": path, "method": method}, "ok" if ok_b else "error")
        out_obj: Dict[str, Any] = res_b if isinstance(res_b, dict) else {"ok": ok_b, "result": res_b}
        if warn_b:
            out_obj["transport_warning"] = warn_b
        return ok_b, out_obj

    if name == "pixel_shizuku_inspect":
        target = str(args.get("target") or "status").strip()
        if target not in SHIZUKU_INSPECT_TARGETS:
            return False, {"ok": False, "error": f"invalid_target (allowed: {', '.join(SHIZUKU_INSPECT_TARGETS)})"}
        raw_mode = _as_bool(args.get("raw"), False)
        if target == "status":
            ep = "/shizuku/status"
        else:
            ep = f"/shizuku/inspect-raw/{target}" if raw_mode else f"/shizuku/inspect/{target}"
        ok_b, res_b, warn_b = bridge_request(ep, method="GET", timeout=30.0, cfg=cfg)
        out_obj = res_b if isinstance(res_b, dict) else {"ok": ok_b, "target": target, "output": str(res_b)[:32000]}
        if warn_b:
            out_obj["transport_warning"] = warn_b
        return ok_b, out_obj

    if name == "pixel_airpods_handoff":
        direction = str(args.get("direction") or "").lower()
        if direction not in ("to_mac", "to_pixel"):
            return False, {"ok": False, "error": "direction must be 'to_mac' or 'to_pixel'"}
        if direction == "to_mac":
            if sys.platform != "darwin":
                return False, {"ok": False, "error": "to_mac_requires_macos", "hint": "Invoke pixel_airpods_handoff(direction='to_mac') on the macOS host."}
            mac = str(args.get("airpods_mac") or cfg.get("airpods_mac") or "").strip()
            if not mac:
                return False, {"ok": False, "error": "airpods_mac not configured in ~/.config/pixel/config.json"}
            blueutil = shutil.which("blueutil") or "/opt/homebrew/bin/blueutil"
            switch_audio = shutil.which("SwitchAudioSource") or "/opt/homebrew/bin/SwitchAudioSource"
            res_map: Dict[str, Any] = {"ok": True, "direction": direction, "airpods_mac": mac}
            ok_disc, disc_res, _ = bridge_request("/airpods/disconnect", method="POST", payload={}, timeout=2.5, cfg=cfg)
            res_map["pixel_disconnect"] = "sent" if ok_disc else f"skipped ({disc_res})"
            rc, out, err = run_cmd([blueutil, "--connect", mac], timeout=10.0)
            if rc != 0:
                return False, {"ok": False, "error": f"blueutil connect failed: {err or out}"}
            time.sleep(0.8)
            mic_name = str(cfg.get("studio_mic_name") or "MacBook Pro Microphone")
            rc_m, _, err_m = run_cmd([switch_audio, "-t", "input", "-s", mic_name], timeout=5.0)
            res_map["mic_pinned"] = mic_name if rc_m == 0 else f"failed ({err_m})"
            _audit_log(name, {"direction": direction}, "ok")
            return True, res_map

        res_map = {"ok": True, "direction": direction}
        if sys.platform == "darwin":
            mac = str(args.get("airpods_mac") or cfg.get("airpods_mac") or "").strip()
            if mac:
                blueutil = shutil.which("blueutil") or "/opt/homebrew/bin/blueutil"
                run_cmd([blueutil, "--disconnect", mac], timeout=8.0)
                time.sleep(0.4)
        ok_c, conn_res, warn_c = bridge_request("/airpods/connect", method="POST", payload={}, timeout=5.0, cfg=cfg)
        res_map["ok"] = ok_c
        res_map["pixel_connect"] = conn_res
        if warn_c:
            res_map["transport_warning"] = warn_c
        _audit_log(name, {"direction": direction}, "ok" if ok_c else "error")
        return ok_c, res_map

    if name == "pixel_adb_shell":
        if not _as_bool(cfg.get("agent_allow_shell"), False):
            return False, {
                "ok": False,
                "error": "agent_shell_disabled",
                "hint": "Set agent_allow_shell=true in ~/.config/pixel/config.json to allow adb shell execution.",
            }
        command = str(args.get("command") or "").strip()
        if not command:
            return False, {"ok": False, "error": "command is required"}
        timeout = max(1.0, min(60.0, float(args.get("timeout") or 15.0)))
        serial = resolve_or_reconnect_adb(allow_discovery=True)
        if not serial:
            return False, {"ok": False, "error": "device_offline"}
        rc, out, err = run_adb(["-s", serial, "shell", command], timeout=timeout)
        _audit_log(name, {"command": "<redacted>", "chars": len(command)}, "ok" if rc == 0 else "error", f"rc={rc}")
        return rc == 0, {"ok": rc == 0, "returncode": rc, "stdout": out[:32000], "stderr": err[:4000]}

    if name == "pixel_termux_exec":
        if not _as_bool(cfg.get("agent_allow_shell"), False):
            return False, {
                "ok": False,
                "error": "agent_shell_disabled",
                "hint": "Set agent_allow_shell=true in ~/.config/pixel/config.json to allow Termux SSH execution.",
            }
        command = str(args.get("command") or "").strip()
        if not command:
            return False, {"ok": False, "error": "command is required"}
        host = str(cfg.get("tailscale_ip") or cfg.get("lan_ip") or "").strip()
        if not host:
            return False, {"ok": False, "error": "tailscale_ip or lan_ip not configured"}
        timeout = max(1.0, min(60.0, float(args.get("timeout") or 15.0)))
        user = str(cfg.get("termux_user") or "").strip()
        target = f"{user}@{host}" if user else host
        ssh_port = str(int(cfg.get("termux_ssh_port") or 8022))
        ssh_bin = shutil.which("ssh") or "ssh"
        ssh_args = [ssh_bin, "-p", ssh_port, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=accept-new"]
        mesh_key = Path.home() / ".ssh" / "id_ed25519_mesh"
        if mesh_key.exists():
            ssh_args.extend(["-i", str(mesh_key), "-o", "IdentitiesOnly=yes"])
        ssh_args.extend([target, command])
        rc, out, err = run_cmd(ssh_args, timeout=timeout)
        _audit_log(name, {"command": "<redacted>", "chars": len(command)}, "ok" if rc == 0 else "error", f"rc={rc}")
        return rc == 0, {"ok": rc == 0, "returncode": rc, "stdout": out[:32000], "stderr": err[:4000]}

    return False, {"ok": False, "error": f"unknown_tool: {name}"}


# ---------------------------------------------------------------------------
# Resources, Prompts, Discovery Manifest & OpenAPI 3.1
# ---------------------------------------------------------------------------

def read_resource(uri: str) -> Optional[Dict[str, Any]]:
    if uri == "pixel://status":
        data = build_status_snapshot(refresh=False, include_notifications=False)
    elif uri == "pixel://sessions":
        data = {"ok": True, "mirror": get_active_mirror_state(), "beam_audio": probe_beam_audio()}
    elif uri == "pixel://devices":
        devs, stale = list_adb_devices_detailed()
        data = {"ok": True, "devices": devs, "stale_offline": stale, "preferred": pick_preferred_serial(devs)}
    elif uri == "pixel://config":
        data = {"ok": True, "path": str(primary_config_path()), "config": redact_secrets(load_config())}
    else:
        return None
    return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(data, indent=2)}]}


def get_prompt(name: str, arguments: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if name == "start-flex-workspace":
        codec = arguments.get("codec", "av1" if os.name == "nt" else "h264")
        res = arguments.get("resolution", "1280x960/240")
        audio = str(arguments.get("enable_audio", "false")).lower() == "true"
        msg = (
            f"1. Call pixel_status(refresh=true) to confirm the Android device is online (if offline, call pixel_adb_connection(action='reconnect')).\n"
            f"2. Start the Flex Display session via pixel_sessions(action='start', session='flex_display', codec='{codec}', resolution='{res}').\n"
            + ("3. Start Beam audio routing via pixel_sessions(action='start', session='audio_bridge')." if audio else "3. Keep mirror audio muted unless requested.")
        )
        return {"description": "Launch scrcpy Flex Display workspace on Android/Pixel", "messages": [{"role": "user", "content": {"type": "text", "text": msg}}]}
    if name == "diagnose-adb-and-scrcpy":
        msg = (
            "1. Call pixel_adb_connection(action='list_devices') and read pixel://config.\n"
            "2. If no online device appears, call pixel_adb_connection(action='reconnect') to probe USB, LAN mDNS, and Tailscale.\n"
            "3. Call pixel_status(refresh=true) to inspect battery, transport, and active sessions, then summarize any actionable fix."
        )
        return {"description": "Diagnose ADB USB/wireless connectivity and scrcpy configuration", "messages": [{"role": "user", "content": {"type": "text", "text": msg}}]}
    if name == "capture-and-triage-phone":
        inc_shot = str(arguments.get("include_screenshot", "false")).lower() == "true"
        msg = (
            "1. Call pixel_status(refresh=true, include_notifications=true) and pixel_apps(action='foreground').\n"
            + ("2. Capture a screenshot via pixel_capture(mode='screenshot') and UI tree via pixel_capture(mode='ui_xml').\n" if inc_shot else "2. Optionally inspect pixel_notifications(action='list').\n")
            + "3. Group notifications by urgency and propose concrete next actions without dismissing anything unless asked."
        )
        return {"description": "Capture current phone state and triage active notifications", "messages": [{"role": "user", "content": {"type": "text", "text": msg}}]}
    return None


def build_agent_manifest(port: int) -> Dict[str, Any]:
    cfg = load_config()
    base = f"http://127.0.0.1:{port}"
    return {
        "schema_version": "1.0",
        "name": SERVER_NAME,
        "title": SERVER_TITLE,
        "version": SERVER_VERSION,
        "description": "Direct USB/LAN/Tailscale cross-platform Android/Pixel companion MCP, REST, OpenAPI 3.1, and SSE server.",
        "mcp": {
            "transport": "streamable-http",
            "endpoint": f"{base}/mcp",
            "protocol_versions": sorted(SUPPORTED_PROTOCOLS),
            "tools_count": len(TOOLS_SPEC),
            "resources_count": len(RESOURCES_SPEC),
            "prompts_count": len(PROMPTS_SPEC),
        },
        "rest": {
            "base_url": f"{base}/api/v1",
            "openapi": f"{base}/openapi.json",
            "events_sse": f"{base}/api/v1/events",
        },
        "security": {
            "loopback_only_default": True,
            "browser_origin_blocked": True,
            "bearer_auth_configured": bool(configured_token(cfg)),
            "agent_mcp_enabled": _as_bool(cfg.get("agent_mcp_enabled"), True),
            "agent_allow_input": _as_bool(cfg.get("agent_allow_input"), True),
            "agent_allow_shell": _as_bool(cfg.get("agent_allow_shell"), False),
            "agent_allow_file_transfer": _as_bool(cfg.get("agent_allow_file_transfer"), True),
        },
    }


def build_openapi_schema(port: int) -> Dict[str, Any]:
    paths: Dict[str, Any] = {
        "/.well-known/agent.json": {"get": {"summary": "Agent discovery manifest", "responses": {"200": {"description": "Manifest JSON"}}}},
        "/openapi.json": {"get": {"summary": "OpenAPI 3.1 schema", "responses": {"200": {"description": "OpenAPI JSON"}}}},
        "/mcp": {"post": {"summary": "Streamable HTTP MCP JSON-RPC 2.0", "responses": {"200": {"description": "JSON-RPC response"}}}},
        "/api/v1/status": {"get": {"summary": "Unified live device & session status", "responses": {"200": {"description": "Status JSON"}}}},
        "/api/v1/sessions": {
            "get": {"summary": "Active mirror & audio sessions", "responses": {"200": {"description": "Sessions JSON"}}},
            "post": {"summary": "Control mirror/Flex/Webcam/audio sessions (pixel_sessions)", "responses": {"200": {"description": "Result JSON"}}},
        },
        "/api/v1/devices": {"get": {"summary": "Connected ADB devices", "responses": {"200": {"description": "Devices JSON"}}}},
        "/api/v1/config": {
            "get": {"summary": "Redacted configuration", "responses": {"200": {"description": "Config JSON"}}},
            "post": {"summary": "Update configuration & guardrails (pixel_config)", "responses": {"200": {"description": "Result JSON"}}},
        },
        "/api/v1/events": {"get": {"summary": "Server-Sent Events live status stream", "responses": {"200": {"description": "text/event-stream"}}}},
    }
    route_map = {
        "/api/v1/adb": "pixel_adb_connection",
        "/api/v1/notifications": "pixel_notifications",
        "/api/v1/clipboard": "pixel_clipboard",
        "/api/v1/apps": "pixel_apps",
        "/api/v1/input": "pixel_input",
        "/api/v1/capture": "pixel_capture",
        "/api/v1/files": "pixel_files",
        "/api/v1/system": "pixel_system",
        "/api/v1/mesh": "pixel_mesh_command",
    }
    for path, tname in route_map.items():
        paths[path] = {"post": {"summary": f"Invoke {tname}", "responses": {"200": {"description": "Tool result JSON"}}}}
    for t in TOOLS_SPEC:
        paths[f"/api/v1/tool/{t['name']}"] = {
            "post": {
                "summary": t["title"],
                "description": t["description"],
                "requestBody": {"content": {"application/json": {"schema": t["inputSchema"]}}},
                "responses": {"200": {"description": "Tool result JSON"}},
            }
        }
    return {
        "openapi": "3.1.0",
        "info": {"title": SERVER_TITLE, "version": SERVER_VERSION},
        "servers": [{"url": f"http://127.0.0.1:{port}"}],
        "paths": paths,
    }


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 MCP Dispatcher
# ---------------------------------------------------------------------------

def handle_jsonrpc(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = str(req.get("method") or "")
    if "id" not in req or method.startswith("notifications/"):
        return None
    rid = req["id"]
    params = req.get("params") if isinstance(req.get("params"), dict) else {}

    if method == "initialize":
        req_ver = str(params.get("protocolVersion") or "2025-11-25")
        negotiated = req_ver if req_ver in SUPPORTED_PROTOCOLS else "2025-11-25"
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                    "prompts": {"listChanged": False},
                },
                "serverInfo": {"name": SERVER_NAME, "title": SERVER_TITLE, "version": SERVER_VERSION},
                "instructions": (
                    "Controls local Android/Pixel devices over USB/LAN/Tailscale ADB, scrcpy mirroring/Flex/Webcam, "
                    "Beam audio bridge (:18420), notifications, clipboard, apps, safe /sdcard/ files, and mesh hosts. "
                    "Call pixel_status first when state is unknown. Respect agent_allow_input and never bypass guardrails."
                ),
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS_SPEC}}
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"resources": RESOURCES_SPEC}}
    if method == "resources/read":
        uri = str(params.get("uri") or "")
        res = read_resource(uri)
        if res is None:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Unknown resource URI: {uri}"}}
        return {"jsonrpc": "2.0", "id": rid, "result": res}
    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"prompts": PROMPTS_SPEC}}
    if method == "prompts/get":
        pname = str(params.get("name") or "")
        pargs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        pr = get_prompt(pname, pargs)
        if pr is None:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Unknown prompt: {pname}"}}
        return {"jsonrpc": "2.0", "id": rid, "result": pr}
    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        ok, payload = execute_tool(tname, targs)
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload,
                "isError": not ok,
            },
        }
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


# ---------------------------------------------------------------------------
# Streamable HTTP MCP + REST API v1 + OpenAPI 3.1 + SSE Server
# ---------------------------------------------------------------------------

REST_POST_MAP = {
    "/api/v1/sessions": "pixel_sessions",
    "/api/v1/adb": "pixel_adb_connection",
    "/api/v1/notifications": "pixel_notifications",
    "/api/v1/clipboard": "pixel_clipboard",
    "/api/v1/apps": "pixel_apps",
    "/api/v1/input": "pixel_input",
    "/api/v1/capture": "pixel_capture",
    "/api/v1/files": "pixel_files",
    "/api/v1/system": "pixel_system",
    "/api/v1/mesh": "pixel_mesh_command",
    "/api/v1/config": "pixel_config",
}


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class PixelHTTPHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _send_json(self, code: int, obj: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _send_empty(self, code: int, extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()

    def _check_security(self, path: str) -> Optional[Tuple[int, Dict[str, Any]]]:
        # Block all browser Origin: headers (CSRF & DNS-rebinding defense)
        if self.headers.get("Origin"):
            return 403, {"ok": False, "error": "browser_origin_forbidden"}

        cfg = load_config()
        remote_ip = self.client_address[0]
        is_loopback = remote_ip in ("127.0.0.1", "::1")
        expected_tok = configured_token(cfg)
        auth_hdr = (self.headers.get("Authorization") or "").strip()
        provided_tok = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""

        if not is_loopback:
            if not expected_tok or not constant_time_eq(provided_tok, expected_tok):
                return 401, {"ok": False, "error": "unauthorized"}
        elif expected_tok and os.environ.get("PIXEL_MCP_TOKEN", "").strip():
            # When explicit env token is passed, require it on /mcp and /api/v1/* even on loopback
            if path not in ("/.well-known/agent.json", "/openapi.json") and not constant_time_eq(provided_tok, expected_tok):
                return 401, {"ok": False, "error": "unauthorized"}

        if path not in ("/.well-known/agent.json", "/openapi.json") and not _as_bool(cfg.get("agent_mcp_enabled"), True):
            return 503, {"ok": False, "error": "agent_mcp_disabled", "hint": "Set agent_mcp_enabled=true in ~/.config/pixel/config.json."}

        return None

    def _server_port(self) -> int:
        return int(self.server.server_address[1])

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_DELETE(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        denied = self._check_security(path)
        if denied:
            self._send_json(denied[0], denied[1])
            return
        if path == "/mcp":
            self._send_empty(204, {"Mcp-Session-Id": _SESSION_ID})
            return
        self._send_json(404, {"ok": False, "error": "not_found"})

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        denied = self._check_security(path)
        if denied:
            self._send_json(denied[0], denied[1])
            return

        port = self._server_port()
        if path == "/.well-known/agent.json":
            self._send_json(200, build_agent_manifest(port))
            return
        if path == "/openapi.json":
            self._send_json(200, build_openapi_schema(port))
            return
        if path == "/mcp":
            self._send_json(200, {
                "name": SERVER_NAME,
                "version": SERVER_VERSION,
                "transport": "streamable-http",
                "endpoint": f"http://127.0.0.1:{port}/mcp",
                "events_sse": f"http://127.0.0.1:{port}/api/v1/events",
                "openapi": f"http://127.0.0.1:{port}/openapi.json",
            }, {"Mcp-Session-Id": _SESSION_ID})
            return
        if path == "/api/v1/status":
            qs = urllib.parse.parse_qs(parsed.query)
            refresh = qs.get("refresh", ["true"])[0].lower() != "false"
            self._send_json(200, build_status_snapshot(refresh=refresh, include_notifications=False))
            return
        if path == "/api/v1/sessions":
            self._send_json(200, {"ok": True, "mirror": get_active_mirror_state(), "beam_audio": probe_beam_audio()})
            return
        if path == "/api/v1/devices":
            devs, stale = list_adb_devices_detailed()
            self._send_json(200, {"ok": True, "devices": devs, "stale_offline": stale, "preferred": pick_preferred_serial(devs)})
            return
        if path == "/api/v1/config":
            self._send_json(200, {"ok": True, "path": str(primary_config_path()), "config": redact_secrets(load_config())})
            return
        if path == "/api/v1/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            try:
                snap = json.dumps(build_status_snapshot(refresh=False), separators=(",", ":"))
                self.wfile.write(f"event: status\ndata: {snap}\n\n".encode("utf-8"))
                self.wfile.flush()
                for _ in range(12):
                    time.sleep(5.0)
                    snap = json.dumps(build_status_snapshot(refresh=False), separators=(",", ":"))
                    self.wfile.write(f"event: status\ndata: {snap}\n\n".encode("utf-8"))
                    self.wfile.flush()
            except Exception:
                pass
            return
        self._send_json(404, {"ok": False, "error": "not_found", "path": path})

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        denied = self._check_security(path)
        if denied:
            self._send_json(denied[0], denied[1])
            return

        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self.close_connection = True
            self._send_json(400, {"ok": False, "error": "invalid_content_length"})
            return
        if length < 0 or length > 2_097_152:
            self._send_json(413, {"ok": False, "error": "payload_too_large"})
            return
        raw_body = self.rfile.read(length) if length > 0 else b""

        if path == "/mcp":
            extra = {"Mcp-Session-Id": _SESSION_ID}
            if not raw_body:
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Empty body"}}, extra)
                return
            try:
                req = json.loads(raw_body.decode("utf-8"))
            except Exception as e:
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}, extra)
                return
            if not isinstance(req, dict):
                self._send_json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid JSON-RPC request"}}, extra)
                return
            resp = handle_jsonrpc(req)
            if resp is None:
                self._send_empty(202, extra)
                return
            self._send_json(200, resp, extra)
            return

        tool_name = REST_POST_MAP.get(path)
        if not tool_name and path.startswith("/api/v1/tool/"):
            tool_name = path[len("/api/v1/tool/"):]

        if tool_name:
            try:
                args = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                if not isinstance(args, dict):
                    raise ValueError("JSON body must be an object")
            except Exception as e:
                self._send_json(400, {"ok": False, "error": "invalid_json", "detail": str(e)})
                return
            ok, payload = execute_tool(tool_name, args)
            self._send_json(200 if ok else 400, payload)
            return

        self._send_json(404, {"ok": False, "error": "not_found", "path": path})


# ---------------------------------------------------------------------------
# Stdio Mode (Fast Proxy to Embedded Desktop MCP + Standalone Fallback)
# ---------------------------------------------------------------------------

def _reply_after_lost_answer(raw_line: str, reason: str) -> Optional[Tuple[int, str]]:
    """The desktop app received the call but no usable answer came back.

    It may have acted already, so only a harmless read may run again here (None). Anything
    else gets an error reply: repeating a tap, a toggle or a push would do it twice.
    """
    try:
        req = json.loads(raw_line)
        params = req.get("params") or {}
        if req.get("method") != "tools/call":
            return None
        args = params.get("arguments") or {}
        if params.get("name") in ("pixel_status", "pixel_capture") or str(args.get("action") or "status").lower() in ("status", "list", "get", "list_devices", "list_installed", "foreground", "list_hosts", "probe_status"):
            return None
        if "id" not in req:
            return 202, ""
        payload = {"ok": False, "error": "desktop_app_no_answer", "detail": reason, "hint": "It may still have been carried out. Check the state before trying again."}
        return 504, json.dumps({
            "jsonrpc": "2.0",
            "id": req["id"],
            "result": {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}], "structuredContent": payload, "isError": True},
        })
    except Exception:
        return None


def proxy_to_desktop_mcp(raw_line: str) -> Optional[Tuple[int, str]]:
    if os.environ.get("PIXEL_NO_PROXY") == "1" or os.environ.get("PIXEL_SELFTEST_OFFLINE") == "1":
        return None
    port = int(os.environ.get("PIXEL_MCP_PORT") or DEFAULT_MCP_PORT)
    base_url = os.environ.get("PIXEL_MCP_URL", f"http://127.0.0.1:{port}").rstrip("/")
    tok = configured_token()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(f"{base_url}/mcp", data=raw_line.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=12.0) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        if e.code in (400, 401, 403, 503):
            return e.code, body
        return _reply_after_lost_answer(raw_line, f"HTTP {e.code}") if e.code >= 500 else None
    except urllib.error.URLError:
        return None  # Never connected: the app is closed, so the standalone tools take over.
    except Exception as e:
        return _reply_after_lost_answer(raw_line, str(e) or type(e).__name__)


def _write_stdio_msg(payload: Any, use_cl: bool) -> None:
    encoded = (payload if isinstance(payload, str) else json.dumps(payload, separators=(",", ":"))).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def _read_exact(stream: Any, n: int) -> bytes:
    chunks: List[bytes] = []
    remaining = n
    while remaining > 0:
        part = stream.read(remaining)
        if not part:
            break
        chunks.append(part)
        remaining -= len(part)
    return b"".join(chunks)


def serve_stdio() -> int:
    stdin = sys.stdin.buffer
    while True:
        raw_line = stdin.readline()
        if not raw_line:
            break
        stripped = raw_line.strip()
        if not stripped:
            continue
        use_cl = False
        line = ""
        try:
            if stripped.lower().startswith(b"content-length:") or stripped.lower().startswith(b"content-type:"):
                use_cl = True
                headers: Dict[str, str] = {}
                cur = stripped
                while cur:
                    if b":" in cur:
                        k, v = cur.split(b":", 1)
                        headers[k.decode("ascii", errors="ignore").strip().lower()] = v.decode("ascii", errors="ignore").strip()
                    nxt = stdin.readline()
                    if not nxt or nxt in (b"\r\n", b"\n"):
                        break
                    cur = nxt.strip()
                length = int(headers.get("content-length", "0"))
                if length <= 0:
                    continue
                body = _read_exact(stdin, length)
                if len(body) < length:
                    break
                line = body.decode("utf-8")
            else:
                line = stripped.decode("utf-8")
        except Exception:
            continue

        try:
            req = json.loads(line)
        except Exception as e:
            _write_stdio_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}, use_cl)
            continue

        if not isinstance(req, dict):
            _write_stdio_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid JSON-RPC request"}}, use_cl)
            continue

        method = str(req.get("method") or "")
        should_proxy = False
        if method == "tools/call":
            tname = str((req.get("params") or {}).get("name") or "")
            should_proxy = tname in DESKTOP_PROXY_TOOLS
        elif method in ("resources/read",):
            should_proxy = True

        if should_proxy:
            proxied = proxy_to_desktop_mcp(line)
            if proxied is not None:
                status, body_str = proxied
                if status == 202 or not body_str.strip():
                    continue
                _write_stdio_msg(body_str.strip(), use_cl)
                continue

        resp = handle_jsonrpc(req)
        if resp is not None:
            _write_stdio_msg(resp, use_cl)
    return 0


def serve_http(host: str, port: int) -> int:
    if host not in ("127.0.0.1", "::1", "localhost") and not configured_token():
        print("ERROR: Refusing non-loopback bind without PIXEL_MCP_TOKEN or agent_remote_token configured.", file=sys.stderr)
        return 2
    httpd = ThreadingHTTPServer((host, port), PixelHTTPHandler)
    actual_port = httpd.server_address[1]
    print(f"[pixel-mcp] Streamable HTTP MCP + REST + SSE listening on http://{host}:{actual_port}/mcp", file=sys.stderr, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


# ---------------------------------------------------------------------------
# Client Config Generator & Isolated Self-Test
# ---------------------------------------------------------------------------

def print_client_config(client: str) -> None:
    script_path = str(Path(__file__).resolve())
    port = int(os.environ.get("PIXEL_MCP_PORT") or DEFAULT_MCP_PORT)
    url = f"http://127.0.0.1:{port}/mcp"
    c = client.lower()
    if c == "vscode":
        out = {"servers": {"pixel": {"type": "http", "url": url}}}
    elif c in ("claude", "stdio"):
        out = {"mcpServers": {"pixel": {"command": "python3", "args": [script_path]}}}
    else:
        out = {"mcpServers": {"pixel": {"url": url}}}
    print(json.dumps(out, indent=2))


def run_self_test() -> int:
    old_env = {k: os.environ.get(k) for k in ("PIXEL_CONFIG_PATH", "PIXEL_MESH_ENV", "PIXEL_SELFTEST_OFFLINE", "PIXEL_NO_PROXY", "PIXEL_MCP_TOKEN")}
    with tempfile.TemporaryDirectory(prefix="pixel-mcp-selftest-") as td:
        tmp_cfg = Path(td) / "config.json"
        tmp_env = Path(td) / "config.env"
        tmp_cfg.write_text(json.dumps({
            **DEFAULT_CONFIG,
            "lan_ip": "192.168.1.20",
            "tailscale_ip": "100.64.0.20",
            "agent_remote_token": "super-secret-test-token",
            "agent_allow_input": True,
        }, indent=2), encoding="utf-8")

        os.environ["PIXEL_CONFIG_PATH"] = str(tmp_cfg)
        os.environ["PIXEL_MESH_ENV"] = str(tmp_env)
        os.environ["PIXEL_SELFTEST_OFFLINE"] = "1"
        os.environ["PIXEL_NO_PROXY"] = "1"
        os.environ.pop("PIXEL_MCP_TOKEN", None)

        try:
            # 1. JSON-RPC protocol & schema checks
            init_r = handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-01-26"}})
            assert init_r and init_r["result"]["protocolVersion"] == "2026-01-26"
            assert handle_jsonrpc({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}) is None
            ping_r = handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "ping"})
            assert ping_r and ping_r["result"] == {}

            tools_r = handle_jsonrpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
            tools = tools_r["result"]["tools"]
            assert len(tools) == 18, f"Expected 18 unified tools, got {len(tools)}"
            tool_names = {t["name"] for t in tools}
            assert not any(n.startswith("pixel_sms_") for n in tool_names), "Retired pixel_sms_* tools must not be exposed!"
            assert {"pixel_ui_tree", "pixel_bridge_call", "pixel_shizuku_inspect", "pixel_airpods_handoff", "pixel_adb_shell", "pixel_termux_exec"}.issubset(tool_names)
            assert resolve_bridge_port() == 1822, f"Expected default bridge port 1822, got {resolve_bridge_port()}"
            for t in tools:
                assert "annotations" in t and "inputSchema" in t

            res_r = handle_jsonrpc({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
            assert len(res_r["result"]["resources"]) == 4
            for r in res_r["result"]["resources"]:
                rr = handle_jsonrpc({"jsonrpc": "2.0", "id": 40, "method": "resources/read", "params": {"uri": r["uri"]}})
                assert rr and "contents" in rr["result"]
                if r["uri"] == "pixel://config":
                    txt = rr["result"]["contents"][0]["text"]
                    assert "super-secret-test-token" not in txt, "Secret token leaked in pixel://config!"
                    assert "***REDACTED***" in txt

            pr_r = handle_jsonrpc({"jsonrpc": "2.0", "id": 5, "method": "prompts/list"})
            assert len(pr_r["result"]["prompts"]) == 3
            for p in pr_r["result"]["prompts"]:
                pg = handle_jsonrpc({"jsonrpc": "2.0", "id": 50, "method": "prompts/get", "params": {"name": p["name"], "arguments": {}}})
                assert pg and "messages" in pg["result"]

            # 2. Config write + guardrail tests (isolated temp file only)
            cfg_set = handle_jsonrpc({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "pixel_config", "arguments": {"action": "set", "updates": {"agent_allow_input": False}}}})
            assert cfg_set and not cfg_set["result"]["isError"]
            inp_blocked = handle_jsonrpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "pixel_input", "arguments": {"action": "tap", "x": 100, "y": 100}}})
            assert inp_blocked and inp_blocked["result"]["isError"]
            assert inp_blocked["result"]["structuredContent"]["error"] == "agent_input_disabled"

            # 2b. Shell guardrail tests (agent_allow_shell defaults to False)
            sh_blocked = handle_jsonrpc({"jsonrpc": "2.0", "id": 71, "method": "tools/call", "params": {"name": "pixel_adb_shell", "arguments": {"command": "id"}}})
            assert sh_blocked and sh_blocked["result"]["isError"]
            assert sh_blocked["result"]["structuredContent"]["error"] == "agent_shell_disabled"
            tx_blocked = handle_jsonrpc({"jsonrpc": "2.0", "id": 72, "method": "tools/call", "params": {"name": "pixel_termux_exec", "arguments": {"command": "id"}}})
            assert tx_blocked and tx_blocked["result"]["isError"]
            assert tx_blocked["result"]["structuredContent"]["error"] == "agent_shell_disabled"

            # 3. Safe /sdcard/ path traversal block
            trav = handle_jsonrpc({"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "pixel_files", "arguments": {"action": "list", "remote_path": "/sdcard/../../etc"}}})
            assert trav and trav["result"]["isError"]
            assert trav["result"]["structuredContent"]["error"] == "invalid_remote_path"

            # 4. Mesh host CRUD
            m_set = handle_jsonrpc({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "pixel_mesh_command", "arguments": {"action": "set_host", "alias": "primary", "url": "https://studio-mac.tailnet.ts.net:8443"}}})
            assert m_set and not m_set["result"]["isError"]
            m_list = handle_jsonrpc({"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "pixel_mesh_command", "arguments": {"action": "list_hosts"}}})
            assert m_list["result"]["structuredContent"]["hosts"]["primary"] == "https://studio-mac.tailnet.ts.net:8443"

            # 5. Live ephemeral HTTP MCP + REST + OpenAPI + CSRF Origin block + kill switch test
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), PixelHTTPHandler)
            port = httpd.server_address[1]
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(f"{base}/.well-known/agent.json", timeout=3) as r:
                    assert r.status == 200
                    assert r.headers.get("Cache-Control") == "no-store"
                    man = json.loads(r.read().decode("utf-8"))
                    assert man["mcp"]["tools_count"] == 18
                with urllib.request.urlopen(f"{base}/openapi.json", timeout=3) as r:
                    oa = json.loads(r.read().decode("utf-8"))
                    assert oa["openapi"] == "3.1.0"
                with urllib.request.urlopen(f"{base}/api/v1/status?refresh=false", timeout=3) as r:
                    st = json.loads(r.read().decode("utf-8"))
                    assert st["ok"] is True
                req_mcp = urllib.request.Request(
                    f"{base}/mcp",
                    data=json.dumps({"jsonrpc": "2.0", "id": 99, "method": "tools/list"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_mcp, timeout=3) as r:
                    assert r.headers.get("Mcp-Session-Id")
                    body = json.loads(r.read().decode("utf-8"))
                    assert len(body["result"]["tools"]) == 18

                # Origin header MUST be rejected with 403
                origin_blocked = False
                try:
                    req_csrf = urllib.request.Request(f"{base}/api/v1/status", headers={"Origin": "https://evil.example"})
                    urllib.request.urlopen(req_csrf, timeout=3)
                except urllib.error.HTTPError as e:
                    origin_blocked = (e.code == 403)
                assert origin_blocked, "Expected 403 for browser Origin header!"

                # Kill switch agent_mcp_enabled=false MUST return 503 on /mcp
                handle_jsonrpc({"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "pixel_config", "arguments": {"action": "set", "updates": {"agent_mcp_enabled": False}}}})
                kill_ok = False
                try:
                    urllib.request.urlopen(req_mcp, timeout=3)
                except urllib.error.HTTPError as e:
                    kill_ok = (e.code == 503)
                assert kill_ok, "Expected 503 when agent_mcp_enabled=false!"
            finally:
                httpd.shutdown()
                httpd.server_close()

            print("[PASS] initialize (2026-01-26), notifications/initialized, ping")
            print("[PASS] tools/list (18 unified tools with annotations & inputSchemas, :1822 bridge default, 0 retired SMS tools)")
            print("[PASS] resources/list & resources/read (4 resources, secret redaction verified)")
            print("[PASS] prompts/list & prompts/get (3 prompts)")
            print("[PASS] guardrails: agent_allow_input=false, /sdcard/ path validation, Origin: 403, kill switch 503")
            print("[PASS] HTTP endpoints: /.well-known/agent.json, /openapi.json, /api/v1/status, /mcp (isolated temp config)")
            return 0
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def main() -> None:
    parser = argparse.ArgumentParser(description="Pixel Companion Universal MCP, REST & SSE Server")
    parser.add_argument("--http", action="store_true", help="Run Streamable HTTP MCP + REST + SSE server")
    parser.add_argument("--host", default=os.environ.get("PIXEL_MCP_HOST", "127.0.0.1"), help="HTTP bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PIXEL_MCP_PORT") or DEFAULT_MCP_PORT), help="HTTP port (default 18434)")
    parser.add_argument("--print-config", choices=["http", "stdio", "claude", "cursor", "antigravity", "codex", "vscode"])
    parser.add_argument("--self-test", action="store_true", help="Run isolated self-test without mutating user config or touching real device")
    args = parser.parse_args()

    if args.print_config:
        print_client_config(args.print_config)
        return
    if args.self_test:
        sys.exit(run_self_test())
    if args.http:
        sys.exit(serve_http(args.host, args.port))
    sys.exit(serve_stdio())


if __name__ == "__main__":
    main()
