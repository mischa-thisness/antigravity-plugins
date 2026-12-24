#!/usr/bin/env python3
"""
Homelab Core Telemetry, Health Scoring & Control Engine (`netops_core.py` v2.2.0).

Pure Python 3.10+ stdlib. Collects live, verified operational state in parallel across
any enabled subset of homelab tiers configured in `~/.config/homelab/config.json`:
  - Hypervisor: Proxmox VE host (`nodes.hypervisor`)
  - Core Router & DNS: OpenWrt router (`nodes.router`) + AdGuard Home HTTPS API
  - Wi-Fi AP / Travel Router: GL.iNet / OpenWrt AP (`nodes.ap`)
  - Out-of-Band KVM: Sipeed NanoKVM-Pro (`nodes.kvm`)

Security & Privacy Guarantees:
  - Zero secrets or personal topology hardcoded in plugin/repo directories.
  - Credentials load via environment variables, owner-only local JSON files under
    `~/.config/homelab/`, or optional headless 1Password `op` Service Account.
  - All outputs redacted for tokens, passwords, and Tailscale login emails.
"""
from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import http.client
import ipaddress
import json
import os
import re
import shlex
import shutil
import socket
import ssl
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import homelab_config as hcfg

IS_WINDOWS = os.name == "nt"
CONFIG_DIR = Path.home() / ".config" / "homelab"
CACHE_DIR = Path.home() / ".cache" / "homelab"
NANO_CREDS_CACHE = CONFIG_DIR / "nano_creds.json"
AGH_CREDS_CACHE = CONFIG_DIR / "adguard_creds.json"


def _known_devices() -> Dict[str, Dict[str, str]]:
    return hcfg.get_known_devices()


def _expected_listeners(node: str) -> Dict[int, str]:
    return hcfg.get_expected_listeners(node)


def _pve_nic_meta() -> Dict[str, Dict[str, str]]:
    return hcfg.get_pve_nic_meta()


def _pve_nic_sensors() -> Dict[str, str]:
    return hcfg.get_pve_nic_sensors()


def _node_cfg(key: str) -> Dict[str, Any]:
    return hcfg.get_node_cfg(key)

_STATE_LOCK = threading.RLock()
_PREV_NETDEV: Dict[Tuple[str, str], Tuple[float, int, int, int, int]] = {}
_PREV_CPU: Dict[str, Tuple[int, int]] = {}
_THROUGHPUT_HISTORY: deque = deque(maxlen=60)
_LAST_SNAPSHOT: Dict[str, Any] = {"ts": 0.0, "data": None}
_SNAPSHOT_TTL = 4.0

_REDACT_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}", re.I),
    re.compile(r"(Basic\s+)[A-Za-z0-9+/=]{8,}", re.I),
    re.compile(r"(?<![A-Za-z0-9_])(nap_mcp_|hl_mcp_|ops_|tskey-|crsr_|whsec_)[A-Za-z0-9._-]{8,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),
    re.compile(r"(nano-kvm-token=)[^;\s\"']+", re.I),
    re.compile(r"([?&](?:token|key|api_key|apikey|secret|auth|password|sig)=)[^&\s\"']+", re.I),
    re.compile(r"(-u\s+\S+:)\S+"),
    re.compile(r"(--password(?:=|\s+))\S+", re.I),
    re.compile(r'("(?:password|token|secret|mcp_api_key|api_key|Authorization)"\s*:\s*")[^"]+(")', re.I),
    re.compile(r"\b[A-Za-z0-9._%+-]+@(?!tagged-devices\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def redact(text: str) -> str:
    s = str(text or "")
    for pat in _REDACT_PATTERNS:
        if pat.groups >= 2:
            s = pat.sub(r"\1[REDACTED]\2", s)
        elif pat.groups == 1:
            s = pat.sub(r"\1[REDACTED]", s)
        else:
            s = pat.sub("[REDACTED]", s)
    return s


def _sanitize_ts_user(val: str) -> str:
    v = str(val or "").strip()
    if "@" in v:
        if "tagged-devices" in v:
            return "tagged-devices"
        return "tailnet-user"
    return v


def _subproc_kw() -> Dict[str, Any]:
    kw: Dict[str, Any] = {}
    if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kw


def _write_owner_only(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}.{threading.get_ident()}")
    raw = data.encode("utf-8")
    if IS_WINDOWS:
        tmp.write_bytes(raw)
        try:
            user = os.environ.get("USERNAME", "")
            if user:
                subprocess.run(
                    ["icacls", str(tmp), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    **_subproc_kw(),
                )
        except Exception:
            pass
        os.replace(tmp, path)
    else:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, raw)
        finally:
            os.close(fd)
        os.replace(tmp, path)


def _resolve_op_env_and_bin() -> Tuple[str, Dict[str, str]]:
    """Enforce zero-prompt headless Service Account op CLI (never triggers 1Password Desktop / Windows Hello / Touch ID)."""
    env = dict(os.environ)
    if not IS_WINDOWS:
        local_op = Path.home() / ".local" / "bin" / "op"
        if local_op.is_file() and os.access(local_op, os.X_OK):
            return str(local_op), env
        if os.path.exists("/opt/homebrew/bin/op-bot"):
            return "/opt/homebrew/bin/op-bot", env
        tok_file = Path.home() / ".config" / "op" / "bot-service-token"
        if not env.get("OP_SERVICE_ACCOUNT_TOKEN") and tok_file.is_file():
            try:
                tok = tok_file.read_text(encoding="utf-8").strip()
                if tok:
                    env["OP_SERVICE_ACCOUNT_TOKEN"] = tok
            except Exception:
                pass
        op_bin = shutil.which("op") or ("/opt/homebrew/bin/op" if os.path.exists("/opt/homebrew/bin/op") else "op")
        if not env.get("OP_SERVICE_ACCOUNT_TOKEN"):
            raise RuntimeError("Headless OP_SERVICE_ACCOUNT_TOKEN missing and ~/.local/bin/op or /opt/homebrew/bin/op-bot not found (refusing interactive 1Password prompt).")
        return op_bin, env

    # Windows: prefer zero-prompt ~/.local/bin/op.exe SA wrapper before requiring ambient env
    local_op = Path.home() / ".local" / "bin" / "op.exe"
    if local_op.is_file():
        return str(local_op), env

    # Windows fallback: check ambient env, then HKCU\Environment for OP_SERVICE_ACCOUNT_TOKEN
    if not env.get("OP_SERVICE_ACCOUNT_TOKEN"):
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
                tok, _ = winreg.QueryValueEx(k, "OP_SERVICE_ACCOUNT_TOKEN")
                if tok:
                    env["OP_SERVICE_ACCOUNT_TOKEN"] = str(tok).strip()
        except Exception:
            pass
    if not env.get("OP_SERVICE_ACCOUNT_TOKEN"):
        raise RuntimeError("OP_SERVICE_ACCOUNT_TOKEN not set in process or user env (refusing interactive 1Password Desktop prompt).")

    winget_op = Path(env.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "op.exe"
    op_bin = shutil.which("op") or (str(winget_op) if winget_op.exists() else "op")
    return op_bin, env


def _load_service_creds(
    *,
    env_map: Dict[str, str],
    cache_path: Path,
    op_item_id: str,
    keys: List[str],
    required_keys: Optional[List[str]] = None,
    force_refresh: bool = False,
) -> Dict[str, str]:
    """Load credentials in priority order: (1) env vars, (2) local owner-only JSON file, (3) optional headless 1Password op."""
    req = required_keys or keys

    # 1. Environment variables (highest priority, zero external tooling required)
    env_out: Dict[str, str] = {}
    for k, env_name in env_map.items():
        if env_name:
            v = os.environ.get(env_name, "").strip()
            if v:
                env_out[k] = v
    if env_out and all(env_out.get(k) for k in req):
        if "username" in keys and not env_out.get("username"):
            env_out["username"] = "admin"
        return env_out

    # 2. Local owner-only JSON credentials file
    if not force_refresh and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and all(cached.get(k) for k in req):
                merged = dict(cached)
                merged.update(env_out)
                if "username" in keys and not merged.get("username"):
                    merged["username"] = "admin"
                return merged
        except Exception:
            pass

    # 3. Optional headless 1Password Service Account lookup (only when op_item_id is configured)
    item_id = str(op_item_id or "").strip()
    if not item_id:
        env_hints = ", ".join(v for v in env_map.values() if v)
        raise RuntimeError(
            f"Credentials not configured. Set env vars ({env_hints}), create owner-only {cache_path}, "
            "or set op_item_id in ~/.config/homelab/config.json."
        )

    op_bin, op_env = _resolve_op_env_and_bin()
    cmd = [op_bin, "item", "get", item_id, "--vault", hcfg.get_op_vault(), "--format", "json"]
    last_err: Optional[Exception] = None
    raw = ""
    for _ in range(2):
        try:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=25,
                env=op_env,
                **_subproc_kw(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = proc.stdout
                break
            last_err = RuntimeError(proc.stderr.strip() or f"rc={proc.returncode}")
        except Exception as exc:
            last_err = exc
    if not raw:
        raise RuntimeError(f"1Password lookup failed for {item_id}: {redact(str(last_err))}")
    item = json.loads(raw)
    out: Dict[str, str] = {}
    for f in item.get("fields", []):
        fid = (f.get("id") or "").lower()
        lbl = (f.get("label") or "").lower()
        val = f.get("value") or ""
        for k in keys:
            if fid == k or lbl == k:
                out[k] = val
    out.update(env_out)
    if "username" in keys and not out.get("username"):
        out["username"] = "admin"
    try:
        _write_owner_only(cache_path, json.dumps(out, indent=2) + "\n")
    except Exception:
        pass
    return out


def _find_ssh() -> str:
    """Resolve OpenSSH binary reliably across Windows, macOS, and Linux even with minimal MCP PATH."""
    if os.name == "nt":
        for cand in (
            r"C:\Program Files\OpenSSH\ssh.exe",
            r"C:\Windows\System32\OpenSSH\ssh.exe",
        ):
            if os.path.isfile(cand):
                return cand
    found = shutil.which("ssh")
    if found:
        return found
    for cand in ("/usr/bin/ssh", "/usr/local/bin/ssh"):
        if os.path.isfile(cand):
            return cand
    return "ssh"


def ssh_exec(host: str, script: str, timeout: float = 10.0, shell: str = "sh", fallbacks: Optional[List[str]] = None) -> Dict[str, Any]:
    """Run an LF-normalized script over batch key-only SSH using raw UTF-8 binary stdin (prevents Windows CRLF injection into BusyBox ash).

    `fallbacks` are other routes to the same machine. They are tried only while no connection was made: a script that ran
    and failed, or that was still running at the timeout, must not run there a second time (snapshots, backups, reboots).
    """
    candidates = [host] + [h for h in (fallbacks or []) if h and h != host]
    payload_bytes = (script.replace("\r\n", "\n").rstrip("\n") + "\n").encode("utf-8")
    infra_key = hcfg.get_ssh_identity_file()
    ssh_bin = _find_ssh()
    last_err = ""
    for h in candidates:
        t0 = time.perf_counter()
        try:
            cmd = [
                ssh_bin,
                "-o", "ConnectTimeout=4",
                "-o", "BatchMode=yes",
                "-o", "LogLevel=ERROR",
                "-o", "StrictHostKeyChecking=accept-new",
            ]
            # For raw IP/Tailscale fallbacks (e.g. root@100.64.x.x), optionally pass configured SSH identity file
            if "@" in h and infra_key is not None and infra_key.exists():
                cmd += ["-i", str(infra_key), "-o", "IdentitiesOnly=yes"]
            cmd += [h, f"{shell} -s"]
            proc = subprocess.run(
                cmd,
                input=payload_bytes,
                capture_output=True,
                timeout=timeout,
                **_subproc_kw(),
            )
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            out_s = (proc.stdout or b"").decode("utf-8", errors="replace")
            err_s = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            if proc.returncode == 0:
                return {"ok": True, "host": h, "rtt_ms": dt_ms, "stdout": out_s, "stderr": err_s}
            last_err = err_s or f"rc={proc.returncode}"
            if proc.returncode != 255 or out_s:  # 255 is ssh's own failure
                break
        except subprocess.TimeoutExpired:
            last_err = f"SSH timeout ({timeout}s) to {h}"
            break  # connecting gives up after 4s by itself, so the script had started
        except Exception as exc:
            last_err = str(exc)
    return {"ok": False, "host": host, "rtt_ms": None, "stdout": "", "stderr": redact(last_err)}


def _calc_net_rates(
    node: str,
    iface: str,
    rx_bytes: int,
    tx_bytes: int,
    now: float,
    rx_packets: int = 0,
    tx_packets: int = 0,
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    key = (node, iface)
    with _STATE_LOCK:
        prev = _PREV_NETDEV.get(key)
        _PREV_NETDEV[key] = (now, rx_bytes, tx_bytes, rx_packets, tx_packets)
    if not prev:
        return None, None, None, None
    dt = now - prev[0]
    if dt < 0.4 or dt > 300.0:
        return None, None, None, None
    drx = max(0, rx_bytes - prev[1])
    dtx = max(0, tx_bytes - prev[2])
    drxp = max(0, rx_packets - prev[3])
    dtxp = max(0, tx_packets - prev[4])
    rx_mbps = round((drx * 8.0) / (dt * 1_000_000.0), 3)
    tx_mbps = round((dtx * 8.0) / (dt * 1_000_000.0), 3)
    rx_pps = round(drxp / dt, 1)
    tx_pps = round(dtxp / dt, 1)
    return rx_mbps, tx_mbps, rx_pps, tx_pps


def _calc_cpu_pct(node: str, stat_line: str) -> Optional[float]:
    parts = stat_line.strip().split()
    if len(parts) < 5 or parts[0] != "cpu":
        return None
    try:
        vals = [int(x) for x in parts[1:9]]
    except ValueError:
        return None
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    total = sum(vals)
    with _STATE_LOCK:
        prev = _PREV_CPU.get(node)
        _PREV_CPU[node] = (idle, total)
    if not prev:
        return None
    dt = total - prev[1]
    if dt <= 0:
        return None
    di = idle - prev[0]
    return round(max(0.0, min(100.0, (1.0 - (di / dt)) * 100.0)), 1)


def _split_sections(text: str) -> Dict[str, str]:
    sections: Dict[str, List[str]] = {}
    cur = "_root"
    sections[cur] = []
    for line in text.splitlines():
        if line.startswith("===") and line.endswith("===") and len(line) > 6:
            cur = line[3:-3].strip()
            sections[cur] = []
        else:
            sections.setdefault(cur, []).append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def _parse_netdev(raw: str, node: str, now: float, allow: Optional[set] = None) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for line in raw.splitlines():
        if ":" not in line:
            continue
        iface, rest = line.split(":", 1)
        iface = iface.strip()
        if allow is not None and iface not in allow:
            continue
        cols = rest.split()
        if len(cols) < 16:
            continue
        try:
            rx_b, rx_p, rx_e, rx_d = int(cols[0]), int(cols[1]), int(cols[2]), int(cols[3])
            tx_b, tx_p, tx_e, tx_d = int(cols[8]), int(cols[9]), int(cols[10]), int(cols[11])
        except ValueError:
            continue
        rx_mbps, tx_mbps, rx_pps, tx_pps = _calc_net_rates(node, iface, rx_b, tx_b, now, rx_p, tx_p)
        out.append({
            "iface": iface,
            "rx_bytes": rx_b,
            "tx_bytes": tx_b,
            "rx_packets": rx_p,
            "tx_packets": tx_p,
            "rx_errors": rx_e,
            "tx_errors": tx_e,
            "rx_drops": rx_d,
            "tx_drops": tx_d,
            "rx_mbps": rx_mbps,
            "tx_mbps": tx_mbps,
            "rx_pps": rx_pps,
            "tx_pps": tx_pps,
        })
    return out


def _parse_listeners(raw: str, node: str) -> List[Dict[str, Any]]:
    expected = _expected_listeners(node)
    seen = set()
    rows: List[Dict[str, Any]] = []
    for line in raw.splitlines():
        line_s = line.strip()
        if not line_s or line_s.startswith(("Proto", "Active", "Netid")):
            continue
        cols = line_s.split()
        if len(cols) < 4:
            continue
        proto = cols[0].lower()
        if not proto.startswith(("tcp", "udp")):
            continue
        # Handle both netstat (`tcp 0 0 192.168.1.1:22 ... LISTEN 5547/dropbear`) and ss (`tcp LISTEN 0 128 192.168.1.1:22 ... users:(("sshd",pid=1,fd=3))`)
        local_addr = ""
        proc_name = ""
        if cols[1].upper() in ("LISTEN", "UNCONN"):
            # ss format
            local_addr = cols[4] if len(cols) > 4 else ""
            m_proc = re.search(r'"([^"]+)"', line_s)
            proc_name = m_proc.group(1) if m_proc else ""
        else:
            local_addr = cols[3]
            proc_name = cols[-1] if "/" in cols[-1] else ""
        if ":" not in local_addr:
            continue
        bind, port_s = local_addr.rsplit(":", 1)
        try:
            port = int(port_s)
        except ValueError:
            continue
        key = (proto[:3], bind, port)
        if key in seen:
            continue
        seen.add(key)
        is_tailscale_ephem = (bind.startswith("100.") or bind.startswith("fd7a:") or bind.startswith("[fd7a:")) and "tailscale" in proc_name.lower()
        is_lo_only = bind in ("127.0.0.1", "::1", "[::1]")
        lo_required_ports = {25, 85, 323, 5053, 5054, 9900, 9902}
        if port in lo_required_ports:
            is_expected = is_lo_only and (port in expected)
        else:
            is_expected = (port in expected) or is_tailscale_ephem
        rows.append({
            "node": node,
            "proto": proto,
            "bind": bind,
            "port": port,
            "process": proc_name,
            "expected": is_expected,
            "expected_label": expected.get(port, "tailscaled-peer" if is_tailscale_ephem else ("loopback" if is_lo_only else "unexpected")),
        })
    rows.sort(key=lambda r: (r["expected"], r["port"], r["bind"]))
    return rows


def _parse_ps_busybox(raw: str, node: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("PID "):
            continue
        parts = s.split(None, 4)
        if len(parts) < 5:
            continue
        pid_s, _user, vsz, stat, cmd = parts
        if cmd.startswith("[") and cmd.endswith("]"):
            continue
        if any(skip in cmd for skip in ("ash -c", "sh -s", "ps w", "awk ", "head -n")):
            continue
        try:
            pid = int(pid_s)
        except ValueError:
            continue
        out.append({"node": node, "pid": pid, "vsz": vsz, "stat": stat, "command": redact(cmd[:140])})
    return out


# ---------------------------------------------------------------------------
# AdGuard Home HTTPS Client (config-driven)
# ---------------------------------------------------------------------------
class AdGuardClient:
    def __init__(self, base_url: Optional[str] = None):
        self._explicit_base_url = base_url.rstrip("/") if base_url else ""
        self._lock = threading.RLock()
        self._creds: Optional[Dict[str, str]] = None
        self._ctx = ssl._create_unverified_context()

    def _cfg(self) -> Dict[str, Any]:
        rt = _node_cfg("router")
        agh = dict(rt.get("adguard") or {})
        if self._explicit_base_url:
            agh["base_url"] = self._explicit_base_url
        elif not agh.get("base_url") and rt.get("ip"):
            agh["base_url"] = f"https://{rt['ip']}:3000"
        return agh

    @property
    def base_url(self) -> str:
        return str(self._cfg().get("base_url") or "").rstrip("/")

    def _get_creds(self, force: bool = False) -> Dict[str, str]:
        with self._lock:
            if self._creds is None or force:
                agh = self._cfg()
                cache_path = hcfg.expand_path(agh.get("creds_file") or str(AGH_CREDS_CACHE))
                self._creds = _load_service_creds(
                    env_map={
                        "username": str(agh.get("username_env") or "ADGUARD_USERNAME"),
                        "password": str(agh.get("password_env") or "ADGUARD_PASSWORD"),
                    },
                    cache_path=cache_path,
                    op_item_id=str(agh.get("op_item_id") or ""),
                    keys=["username", "password"],
                    force_refresh=force,
                )
            return self._creds

    def request(self, method: str, path: str, payload: Any = None, timeout: float = 6.0) -> Any:
        url_base = self.base_url
        if not url_base:
            raise RuntimeError("AdGuard Home base_url is not configured in ~/.config/homelab/config.json.")

        def _do(creds: Dict[str, str]) -> Any:
            auth = base64.b64encode(f"{creds['username']}:{creds['password']}".encode("utf-8")).decode("ascii")
            headers = {"Authorization": f"Basic {auth}", "Accept": "application/json"}
            data = None
            if payload is not None:
                data = json.dumps(payload).encode("utf-8")
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(f"{url_base}{path}", data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=timeout, context=self._ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                if not raw:
                    return {"ok": True}
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    return {"ok": True, "text": raw}

        creds = self._get_creds()
        try:
            return _do(creds)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                with self._lock:
                    creds = self._get_creds(force=True)
                return _do(creds)
            raise RuntimeError(f"AdGuard HTTP {exc.code} on {path}") from exc


ADGUARD = AdGuardClient()


# ---------------------------------------------------------------------------
# NanoKVM-Pro Client (Persistent Keep-Alive HTTPS REST + Native 1.2.16 MCP)
# ---------------------------------------------------------------------------
def _frame_fingerprint(jpeg_bytes: bytes) -> Tuple[str, int, Tuple[int, ...]]:
    sha = hashlib.sha256(jpeg_bytes).hexdigest()[:16]
    n = len(jpeg_bytes)
    if n < 512:
        return sha, n, (0,) * 32
    body = jpeg_bytes[min(400, n // 4):]
    step = max(1, len(body) // 2048)
    buckets = [0] * 32
    for b in body[::step]:
        buckets[b >> 3] += 1
    return sha, n, tuple(buckets)


def _frames_differ(fp_a: Tuple[str, int, Tuple[int, ...]], fp_b: Tuple[str, int, Tuple[int, ...]], threshold: float = 0.03) -> bool:
    if fp_a[0] == fp_b[0]:
        return False
    size_delta = abs(max(1, fp_a[1]) - max(1, fp_b[1])) / max(1, fp_a[1], fp_b[1])
    if size_delta >= threshold:
        return True
    total = max(1, sum(fp_a[2]))
    l1 = sum(abs(x - y) for x, y in zip(fp_a[2], fp_b[2])) / (2.0 * total)
    return l1 >= threshold


class NanoKVMClient:
    def __init__(self, primary_host: Optional[str] = None, fallback_host: Optional[str] = None):
        self._explicit_primary = primary_host or ""
        self._explicit_fallback = fallback_host or ""
        self.active_host = ""
        self._lock = threading.RLock()
        self._creds: Optional[Dict[str, str]] = None
        self._jwt: Optional[str] = None
        self._jwt_time: float = 0.0
        self._mcp_session_id: Optional[str] = None
        self._mcp_req_id: int = 0
        self._conn: Optional[http.client.HTTPSConnection] = None
        self._conn_host: Optional[str] = None
        self._tls_strict = ssl.create_default_context()
        self._tls_insecure = ssl._create_unverified_context()

    def _cfg(self) -> Dict[str, Any]:
        return _node_cfg("kvm")

    @property
    def primary_host(self) -> str:
        return self._explicit_primary or str(self._cfg().get("primary_host") or "").strip()

    @property
    def fallback_host(self) -> str:
        return self._explicit_fallback or str(self._cfg().get("fallback_host") or "10.41.30.1").strip()

    def _get_creds(self, force: bool = False) -> Dict[str, str]:
        if self._creds is None or force:
            kc = self._cfg()
            cache_path = hcfg.expand_path(kc.get("creds_file") or str(NANO_CREDS_CACHE))
            self._creds = _load_service_creds(
                env_map={
                    "username": str(kc.get("username_env") or "NANOKVM_USERNAME"),
                    "password": str(kc.get("password_env") or "NANOKVM_PASSWORD"),
                    "mcp_api_key": str(kc.get("api_key_env") or "NANOKVM_API_KEY"),
                },
                cache_path=cache_path,
                op_item_id=str(kc.get("op_item_id") or ""),
                keys=["username", "password", "mcp_api_key"],
                required_keys=["username", "password"],
                force_refresh=force,
            )
        return self._creds

    def _close_conn(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
            self._conn_host = None

    def _ensure_conn(self, host: str, timeout: float = 8.0) -> http.client.HTTPSConnection:
        if self._conn is not None and self._conn_host == host:
            self._conn.timeout = timeout
            if self._conn.sock is not None:
                self._conn.sock.settimeout(timeout)
            return self._conn
        self._close_conn()
        ctx = self._tls_insecure if host == self.fallback_host else self._tls_strict
        conn = http.client.HTTPSConnection(host, 443, timeout=timeout, context=ctx)
        self._conn = conn
        self._conn_host = host
        return conn

    def _raw_request(self, method: str, path: str, headers: Dict[str, str], body: Optional[bytes] = None, timeout: float = 8.0, attempts: int = 2) -> Tuple[int, Dict[str, str], bytes]:
        primary = self.primary_host
        fallback = self.fallback_host
        cur = self.active_host or primary or fallback
        hosts = [h for h in [cur, primary, fallback] if h]
        # Preserve order while deduplicating
        hosts = list(dict.fromkeys(hosts))
        if not hosts:
            raise RuntimeError("NanoKVM host is not configured in ~/.config/homelab/config.json.")
        last_err: Optional[Exception] = None
        for h in hosts:
            for attempt in range(max(1, attempts)):
                try:
                    conn = self._ensure_conn(h, timeout=timeout)
                    req_h = dict(headers)
                    req_h.setdefault("Connection", "keep-alive")
                    conn.request(method, path, body=body, headers=req_h)
                    resp = conn.getresponse()
                    data = resp.read()
                    rh = {k.lower(): v for k, v in resp.getheaders()}
                    if rh.get("connection", "").lower() == "close":
                        self._close_conn()
                    self.active_host = h
                    return resp.status, rh, data
                except (http.client.HTTPException, OSError, ssl.SSLError) as exc:
                    last_err = exc
                    self._close_conn()
                    if attempt == 0 and attempts > 1:
                        continue
            self._mcp_session_id = None
        raise RuntimeError(f"NanoKVM unreachable on {hosts}: {redact(str(last_err))}")

    def _ensure_jwt(self, force: bool = False, timeout: float = 8.0, attempts: int = 2) -> str:
        with self._lock:
            if not force and self._jwt and (time.monotonic() - self._jwt_time) < 3500:
                return self._jwt
            creds = self._get_creds(force=force)
            body = json.dumps({"username": creds["username"], "password": creds["password"]}).encode("utf-8")
            status, _, raw = self._raw_request("POST", "/api/auth/login", {"Content-Type": "application/json"}, body, timeout=timeout, attempts=attempts)
            if status != 200:
                raise RuntimeError(f"Nano REST login HTTP {status}")
            doc = json.loads(raw.decode("utf-8", "replace"))
            token = (doc.get("data") or {}).get("token")
            if doc.get("code") != 0 or not token:
                raise RuntimeError(f"Nano REST login failed: code={doc.get('code')}")
            self._jwt = token
            self._jwt_time = time.monotonic()
            return token

    def rest(self, method: str, path: str, payload: Any = None, timeout: float = 12.0, attempts: int = 2) -> Dict[str, Any]:
        with self._lock:
            for retry in range(2):
                tok = self._ensure_jwt(force=(retry == 1), timeout=min(timeout, 8.0), attempts=attempts)
                headers = {
                    "Content-Type": "application/json",
                    "Cookie": f"nano-kvm-token={tok}",
                    "Authorization": f"Bearer {tok}",
                }
                body = json.dumps(payload).encode("utf-8") if payload is not None else None
                status, _, raw = self._raw_request(method, path, headers, body, timeout=timeout, attempts=attempts)
                if status == 401 and retry == 0:
                    self._jwt = None
                    continue
                if status != 200:
                    raise RuntimeError(f"Nano REST {method} {path} HTTP {status}")
                doc = json.loads(raw.decode("utf-8", "replace"))
                if doc.get("code") in (-1, 401) and "token" in str(doc.get("msg", "")).lower() and retry == 0:
                    self._jwt = None
                    continue
                return doc
            raise RuntimeError(f"Nano REST {method} {path} auth retry exhausted")

    def _parse_mcp_body(self, raw: bytes) -> Dict[str, Any]:
        txt = raw.decode("utf-8", "replace").strip()
        if not txt:
            return {}
        if txt.startswith("{"):
            return json.loads(txt)
        last: Dict[str, Any] = {}
        for line in txt.splitlines():
            if line.startswith("data:"):
                part = line[5:].strip()
                if part:
                    try:
                        last = json.loads(part)
                    except json.JSONDecodeError:
                        pass
        return last

    def _mcp_init(self) -> str:
        creds = self._get_creds()
        self._mcp_req_id += 1
        body = json.dumps({
            "jsonrpc": "2.0",
            "id": self._mcp_req_id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "homelab", "version": "1.0.0"},
            },
        }).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {creds['mcp_api_key']}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        status, rh, _ = self._raw_request("POST", "/api/mcp", headers, body, timeout=10.0)
        if status != 200:
            raise RuntimeError(f"Nano MCP init HTTP {status}")
        sid = rh.get("mcp-session-id")
        if not sid:
            raise RuntimeError("Nano MCP missing Mcp-Session-Id")
        self._mcp_session_id = sid
        nh = dict(headers)
        nh["Mcp-Session-Id"] = sid
        try:
            self._raw_request("POST", "/api/mcp", nh, b'{"jsonrpc":"2.0","method":"notifications/initialized"}', timeout=4.0)
        except Exception:
            pass
        return sid

    def mcp_call(self, tool_name: str, arguments: Dict[str, Any], timeout: float = 25.0) -> Dict[str, Any]:
        with self._lock:
            force_creds = False
            for retry in range(2):
                creds = self._get_creds(force=force_creds)
                sid = self._mcp_session_id or self._mcp_init()
                self._mcp_req_id += 1
                body = json.dumps({
                    "jsonrpc": "2.0",
                    "id": self._mcp_req_id,
                    "method": "tools/call",
                    "params": {"name": tool_name, "arguments": arguments},
                }).encode("utf-8")
                headers = {
                    "Authorization": f"Bearer {creds['mcp_api_key']}",
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                    "Mcp-Session-Id": sid,
                }
                status, _, raw = self._raw_request("POST", "/api/mcp", headers, body, timeout=timeout)
                if status in (400, 401, 403, 404) and retry == 0:
                    self._mcp_session_id = None
                    force_creds = status in (401, 403)
                    continue
                if status != 200:
                    raise RuntimeError(f"Nano MCP {tool_name} HTTP {status}")
                parsed = self._parse_mcp_body(raw)
                if "error" in parsed:
                    if "session" in str(parsed["error"]).lower() and retry == 0:
                        self._mcp_session_id = None
                        continue
                    raise RuntimeError(f"Nano MCP {tool_name} error: {parsed['error']}")
                return parsed.get("result", {})
            raise RuntimeError(f"Nano MCP {tool_name} failed")

    def capture_screenshot(self, quality: int = 78, timeout_ms: int = 1800) -> Dict[str, Any]:
        t0 = time.perf_counter()
        res = self.mcp_call("screenshot", {"quality": quality, "timeoutMs": timeout_ms}, timeout=max(10.0, timeout_ms / 1000.0 + 6.0))
        elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
        img_b64 = ""
        msgs: List[str] = []
        for c in res.get("content", []):
            if c.get("type") == "image":
                img_b64 = c.get("data", "")
            elif c.get("type") == "text":
                msgs.append(c.get("text", ""))
        if res.get("isError") or not img_b64:
            return {"ok": False, "elapsed_ms": elapsed, "error": "; ".join(msgs) or "No HDMI image captured"}
        try:
            clean_in = re.sub(r"\s+", "", img_b64)
            raw = base64.b64decode(clean_in, validate=True)
            if len(raw) < 16 or raw[:2] != b"\xff\xd8":
                return {"ok": False, "elapsed_ms": elapsed, "error": "Invalid JPEG payload returned by KVM"}
            canonical_b64 = base64.b64encode(raw).decode("ascii")
        except Exception:
            return {"ok": False, "elapsed_ms": elapsed, "error": "Invalid base64 image returned by KVM"}
        fp = _frame_fingerprint(raw)
        return {
            "ok": True,
            "elapsed_ms": elapsed,
            "size_bytes": len(raw),
            "size_kb": round(len(raw) / 1024.0, 1),
            "sha256_16": fp[0],
            "fingerprint": fp,
            "image_b64": canonical_b64,
            "captured_at": utc_now_iso(),
        }


NANO = NanoKVMClient()


# ---------------------------------------------------------------------------
# Node Collectors (Run Concurrently via ThreadPoolExecutor)
# ---------------------------------------------------------------------------
PVE_COLLECT_PY = r"""
python3 - <<'PY'
import json, os, re, subprocess, time
from pathlib import Path

def rd(p, d=""):
    try: return Path(p).read_text(errors="ignore").strip()
    except OSError: return d

def run(cmd, timeout=4):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception:
        return ""

# Memory
mem = {}
for line in rd("/proc/meminfo").splitlines():
    if ":" in line:
        k, v = line.split(":", 1)
        try: mem[k] = int(v.strip().split()[0]) * 1024
        except Exception: pass

# Load & uptime
up_s = float((rd("/proc/uptime", "0").split() or ["0"])[0])
la = (rd("/proc/loadavg", "0 0 0").split() + ["0", "0", "0"])[:3]
cpu_stat = (rd("/proc/stat").splitlines() or [""])[0]

# CPU info
lscpu = run(["lscpu"])
cpu_model = ""
cpu_mhz = None
for line in lscpu.splitlines():
    if line.startswith("Model name:"):
        cpu_model = line.split(":", 1)[1].strip()
    elif "CPU MHz:" in line or "CPU(s) scaling MHz:" in line:
        cpu_mhz = line.split(":", 1)[1].strip()

# NICs (auto-discover physical NICs and vmbr* bridges; capture t0 counters for zero-delay cold-start rate delta)
import time as _time
_nic_t0 = _time.monotonic()
nics = []
_skip_pfx = ("lo", "tap", "fwbr", "fwpr", "fwln", "veth", "docker", "br-", "virbr")
_net_names = sorted(
    n for n in os.listdir("/sys/class/net")
    if n not in ("lo",) and not any(n.startswith(p) for p in _skip_pfx)
    and (os.path.exists(f"/sys/class/net/{n}/device") or n.startswith("vmbr"))
)
for n in _net_names[:20]:
    base = Path(f"/sys/class/net/{n}")
    if not base.exists():
        continue
    def _i(sub, d=0):
        try: return int(rd(base / sub, str(d)))
        except Exception: return d
    nics.append({
        "iface": n,
        "operstate": rd(base / "operstate", "unknown"),
        "speed_mbps": _i("speed", -1),
        "duplex": rd(base / "duplex", ""),
        "mtu": _i("mtu", 1500),
        "rx_bytes": _i("statistics/rx_bytes"),
        "tx_bytes": _i("statistics/tx_bytes"),
        "rx_packets": _i("statistics/rx_packets"),
        "tx_packets": _i("statistics/tx_packets"),
        "rx_errors": _i("statistics/rx_errors"),
        "tx_errors": _i("statistics/tx_errors"),
        "rx_drops": _i("statistics/rx_dropped"),
        "tx_drops": _i("statistics/tx_dropped"),
    })

# Sensors
sensors_raw = run(["sensors", "-j"])
sensors_parsed = {}
try:
    sdoc = json.loads(sensors_raw)
    for chip, body in sdoc.items():
        if not isinstance(body, dict): continue
        for feat, vals in body.items():
            if not isinstance(vals, dict): continue
            for k, v in vals.items():
                if k.endswith("_input") and isinstance(v, (int, float)):
                    sensors_parsed[f"{chip}/{feat}"] = round(float(v), 1)
except Exception:
    pass

# Storage & SMART (auto-detect root + /mnt/pve/* mounts and primary block device)
disks = []
mount_targets = [("/", "Root Filesystem")]
if os.path.isdir("/mnt/pve"):
    for name in sorted(os.listdir("/mnt/pve")):
        mp = os.path.join("/mnt/pve", name)
        if os.path.ismount(mp):
            mount_targets.append((mp, f"Data Storage ({name})"))
mounts = rd("/proc/mounts")
mount_dev_map = {}
for ml in mounts.splitlines():
    mparts = ml.split()
    if len(mparts) >= 2:
        mount_dev_map[mparts[1]] = mparts[0]
for mp, label in mount_targets:
    if os.path.exists(mp):
        st = os.statvfs(mp)
        tot = st.f_blocks * st.f_frsize
        avail = st.f_bavail * st.f_frsize
        used = tot - avail
        disks.append({
            "label": label, "mount": mp, "dev": mount_dev_map.get(mp, ""),
            "total_gb": round(tot / (1024**3), 2),
            "used_gb": round(used / (1024**3), 2),
            "avail_gb": round(avail / (1024**3), 2),
            "use_pct": round((used / max(1, tot)) * 100.0, 1),
        })

root_noatime = any((" / " in l and "noatime" in l) for l in mounts.splitlines())
extra_mps = [mp for mp, _ in mount_targets if mp != "/"]
ssd_noatime = all(any((f" {mp} " in l and "noatime" in l) for l in mounts.splitlines()) for mp in extra_mps) if extra_mps else True

smart_dev = next((d for d in ("/dev/sda", "/dev/nvme0n1", "/dev/vda") if os.path.exists(d)), "")
smart_out = run(["smartctl", "-i", "-H", "-A", smart_dev]) if smart_dev else ""
smart = {"health": "UNKNOWN", "device": smart_dev}
if "PASSED" in smart_out: smart["health"] = "PASSED"
elif "FAILED" in smart_out: smart["health"] = "FAILED"
for line in smart_out.splitlines():
    if line.startswith(("Device Model:", "Model Number:")):
        smart["model"] = line.split(":", 1)[1].strip()
        break
def _pint(s, d=0):
    try: return int(str(s).split()[0])
    except Exception: return d

for line in smart_out.splitlines():
    parts = line.split()
    if len(parts) >= 10 and parts[0].isdigit():
        aid, name, val, rawv = parts[0], parts[1], parts[3], parts[9]
        if aid == "5": smart["reallocated_sectors"] = _pint(rawv)
        elif aid == "9": smart["power_on_hours"] = _pint(rawv)
        elif aid == "177":
            smart["wear_leveling_pct_remaining"] = _pint(val)
            smart["wear_leveling_count"] = _pint(rawv)
        elif aid in ("190", "194"): smart["temp_c"] = _pint(rawv)
        elif aid == "241": smart["tbw_tb"] = round((_pint(rawv) * 512) / 1e12, 2)

# VMs & LXCs + detailed hardware configs & snapshots (fast single pvesh + direct /etc/pve/*.conf read = <1.5s total)
pve_node = (run(["hostname", "-s"]) or "pve").strip()
vms, lxcs = [], []
guest_configs, guest_snapshots = {}, {}
try:
    _all_res = json.loads(run(["pvesh", "get", "/cluster/resources", "--type", "vm", "--output-format", "json"], timeout=6) or "[]")
    for _g in _all_res:
        if _g.get("type") == "qemu":
            vms.append(_g)
        elif _g.get("type") == "lxc":
            lxcs.append(_g)
except Exception:
    try: vms = json.loads(run(["pvesh", "get", f"/nodes/{pve_node}/qemu", "--output-format", "json"], timeout=6) or "[]")
    except Exception: pass
    try: lxcs = json.loads(run(["pvesh", "get", f"/nodes/{pve_node}/lxc", "--output-format", "json"], timeout=6) or "[]")
    except Exception: pass

def _parse_conf_and_snaps(conf_path):
    raw_cfg = rd(conf_path)
    cfg = {}
    snaps = []
    in_section = False
    for ln in raw_cfg.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("[") and s.endswith("]"):
            sec = s[1:-1].strip()
            in_section = True
            if sec and sec.upper() != "PENDING":
                snaps.append(sec)
            continue
        if in_section:
            continue
        if ":" in s:
            k, v = s.split(":", 1)
            k = k.strip()
            if k in ("bios", "machine", "cpu", "cores", "memory", "boot", "onboot", "startup", "scsihw", "vga", "ostype", "scsi0", "virtio0", "rootfs", "net0", "net1", "net2", "efidisk0", "unprivileged", "features"):
                cfg[k] = v.strip()
    return cfg, snaps

for v in vms[:12]:
    vid = v.get("vmid")
    if vid is not None:
        c_obj, s_list = _parse_conf_and_snaps(f"/etc/pve/qemu-server/{vid}.conf")
        guest_configs[f"qemu:{vid}"] = c_obj
        guest_snapshots[f"qemu:{vid}"] = s_list
for c in lxcs[:12]:
    vid = c.get("vmid")
    if vid is not None:
        c_obj, s_list = _parse_conf_and_snaps(f"/etc/pve/lxc/{vid}.conf")
        guest_configs[f"lxc:{vid}"] = c_obj
        guest_snapshots[f"lxc:{vid}"] = s_list

storage_pools = []
for ln in run(["pvesm", "status"]).splitlines()[1:]:
    p = ln.split()
    if len(p) >= 7:
        try:
            tot_k, used_k, avail_k = int(p[3]), int(p[4]), int(p[5])
            storage_pools.append({
                "name": p[0], "type": p[1], "status": p[2],
                "total_gb": round(tot_k / (1024**2), 2),
                "used_gb": round(used_k / (1024**2), 2),
                "avail_gb": round(avail_k / (1024**2), 2),
                "use_pct": float(p[6].rstrip("%")),
            })
        except Exception:
            pass

# Proxmox vzdump backups on /mnt/pve/*/dump/ and /var/lib/vz/dump/
import glob as _glob
from datetime import datetime as _dt, timezone as _tz
vzdump_backups = []
_now_ts = time.time()
for _ddir in sorted(set(_glob.glob("/mnt/pve/*/dump") + ["/var/lib/vz/dump"])):
    if not os.path.isdir(_ddir):
        continue
    for _fn in sorted(os.listdir(_ddir)):
        if not _fn.startswith("vzdump-"):
            continue
        if not _fn.endswith((".vma.zst", ".vma.gz", ".vma.lzo", ".tar.zst", ".tar.gz")):
            continue
        _fp = os.path.join(_ddir, _fn)
        try:
            _st = os.stat(_fp)
            _m = re.match(r"vzdump-(qemu|lxc)-(\d+)-", _fn)
            vzdump_backups.append({
                "file": _fn,
                "storage_dir": _ddir,
                "guest_type": _m.group(1) if _m else "",
                "vmid": int(_m.group(2)) if _m else 0,
                "size_mb": round(_st.st_size / (1024 * 1024), 1),
                "mtime_utc": _dt.fromtimestamp(_st.st_mtime, _tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "age_hours": round(max(0.0, (_now_ts - _st.st_mtime) / 3600.0), 1),
            })
        except OSError:
            pass
vzdump_backups.sort(key=lambda x: x["mtime_utc"], reverse=True)
auto_snap_timer = run(["systemctl", "is-active", "pve-auto-snapshots.timer"])

# Always-On Brain (homelab-host) telemetry directly from host data mount (zero SSH, zero flash wear)
mzima_brain = {"present": False}
for _mdir in sorted(_glob.glob("/mnt/pve/*/homelab-host")):
    if not os.path.isdir(_mdir):
        continue
    mzima_brain["present"] = True
    mzima_brain["data_dir"] = _mdir
    _wd_fp = os.path.join(_mdir, "state", "watchdog_state.json")
    if os.path.isfile(_wd_fp):
        try:
            _wd = json.loads(rd(_wd_fp))
            _lr = _wd.get("last_results") or {}
            _passed = sum(1 for _v in _lr.values() if isinstance(_v, dict) and _v.get("ok"))
            _failed = [str(_k) for _k, _v in _lr.items() if isinstance(_v, dict) and not _v.get("ok")]
            _wd_st = os.stat(_wd_fp)
            mzima_brain["watchdog"] = {
                "last_run_utc": _wd.get("last_run_utc", ""),
                "age_minutes": round(max(0.0, (_now_ts - _wd_st.st_mtime) / 60.0), 1),
                "passed": _passed,
                "total": len(_lr),
                "failing": _failed,
            }
        except Exception:
            pass
    _sync_fp = os.path.join(_mdir, "state", "mzima-sync.log")
    if os.path.isfile(_sync_fp):
        try:
            _lines = [l.strip() for l in rd(_sync_fp).splitlines() if l.strip()]
            _st_sync = os.stat(_sync_fp)
            mzima_brain["sync"] = {
                "last_mtime_utc": _dt.fromtimestamp(_st_sync.st_mtime, _tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "age_minutes": round(max(0.0, (_now_ts - _st_sync.st_mtime) / 60.0), 1),
                "tail": _lines[-4:],
                "has_error": any("rc=0" not in l and "rc=" in l for l in _lines[-4:]),
            }
        except Exception:
            pass
    _restic_snaps = os.path.join(_mdir, "backups", "restic", "snapshots")
    if os.path.isdir(_restic_snaps):
        try:
            _sn_files = []
            for _sfn in os.listdir(_restic_snaps):
                _sfp = os.path.join(_restic_snaps, _sfn)
                if os.path.isfile(_sfp):
                    _sn_files.append((_sfn, os.stat(_sfp).st_mtime))
            _sn_files.sort(key=lambda x: x[1], reverse=True)
            mzima_brain["restic"] = {
                "snapshot_count": len(_sn_files),
                "latest_id": _sn_files[0][0][:8] if _sn_files else "",
                "latest_utc": _dt.fromtimestamp(_sn_files[0][1], _tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if _sn_files else "",
                "age_hours": round(max(0.0, (_now_ts - _sn_files[0][1]) / 3600.0), 1) if _sn_files else None,
            }
        except Exception:
            pass
    break

# Security & sysctl
fw_status = run(["pve-firewall", "status"])
fw_cfg = rd("/etc/pve/firewall/cluster.fw")
vmbr0_ips = run(["ip", "-o", "addr", "show", "dev", "vmbr0"])
cmdline = rd("/proc/cmdline")
sysctls = {}
for k in ("net.ipv4.ip_forward", "net.ipv4.conf.all.rp_filter", "net.ipv4.conf.all.arp_ignore", "net.core.default_qdisc"):
    sysctls[k] = rd(f"/proc/sys/{k.replace('.', '/')}")

sshd_cfg = run(["sshd", "-T"])
sshd_pw = "no" if "passwordauthentication no" in sshd_cfg.lower() else "unknown"
fstrim_active = run(["systemctl", "is-active", "fstrim.timer"])
journal_usage = run(["journalctl", "--disk-usage"])
listeners = run(["ss", "-tulnp"])
services = [l.split()[0] for l in run(["systemctl", "list-units", "--type=service", "--state=running", "--no-pager", "--no-legend"]).splitlines() if l.strip()]

# Compute zero-delay in-probe NIC rate delta using elapsed time since _nic_t0 (~0.5-1.2s natural probe window)
_nic_dt = _time.monotonic() - _nic_t0
if _nic_dt >= 0.25:
    for _n in nics:
        _b = Path(f"/sys/class/net/{_n['iface']}")
        try:
            _rx2 = int(rd(_b / "statistics/rx_bytes", str(_n["rx_bytes"])))
            _tx2 = int(rd(_b / "statistics/tx_bytes", str(_n["tx_bytes"])))
            _rxp2 = int(rd(_b / "statistics/rx_packets", str(_n["rx_packets"])))
            _txp2 = int(rd(_b / "statistics/tx_packets", str(_n["tx_packets"])))
            _n["sample_rx_mbps"] = round(max(0, _rx2 - _n["rx_bytes"]) * 8.0 / (_nic_dt * 1_000_000.0), 3)
            _n["sample_tx_mbps"] = round(max(0, _tx2 - _n["tx_bytes"]) * 8.0 / (_nic_dt * 1_000_000.0), 3)
            _n["sample_rx_pps"] = round(max(0, _rxp2 - _n["rx_packets"]) / _nic_dt, 1)
            _n["sample_tx_pps"] = round(max(0, _txp2 - _n["tx_packets"]) / _nic_dt, 1)
            _n["rx_bytes"], _n["tx_bytes"] = _rx2, _tx2
            _n["rx_packets"], _n["tx_packets"] = _rxp2, _txp2
        except Exception:
            pass

print(json.dumps({
    "hostname": run(["hostname"]),
    "kernel": run(["uname", "-r"]),
    "uptime_s": int(up_s),
    "loadavg": [float(x) for x in la],
    "cpu_model": cpu_model or "Intel N150",
    "cpu_count": os.cpu_count() or 4,
    "cpu_mhz": cpu_mhz,
    "cpu_stat": cpu_stat,
    "mem": {
        "total_bytes": mem.get("MemTotal", 0),
        "available_bytes": mem.get("MemAvailable", 0),
        "used_bytes": max(0, mem.get("MemTotal", 0) - mem.get("MemAvailable", 0)),
        "swap_total_bytes": mem.get("SwapTotal", 0),
        "swap_used_bytes": max(0, mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)),
    },
    "nics": nics,
    "sensors": sensors_parsed,
    "disks": disks,
    "smart_ssd": smart,
    "root_noatime": root_noatime,
    "ssd_noatime": ssd_noatime,
    "fstrim_timer": fstrim_active,
    "journal_usage": journal_usage,
    "vms": vms,
    "lxcs": lxcs,
    "guest_configs": guest_configs,
    "guest_snapshots": guest_snapshots,
    "vzdump_backups": vzdump_backups[:30],
    "auto_snapshots_timer": auto_snap_timer,
    "mzima_brain": mzima_brain,
    "storage_pools": storage_pools,
    "pve_firewall_status": fw_status,
    "pve_firewall_policy_in": "DROP" if "policy_in: DROP" in fw_cfg else "OTHER",
    "pve_firewall_rules": [l.strip() for l in fw_cfg.splitlines() if l.strip().startswith(("IN ", "OUT "))],
    "vmbr0_has_ip": bool(re.search(r"\binet6?\s+", vmbr0_ips)),
    "pcie_aspm_off": "pcie_aspm=off" in cmdline,
    "iommu_on": "intel_iommu=on" in cmdline,
    "sysctls": sysctls,
    "sshd_password_auth": sshd_pw,
    "listeners_raw": listeners,
    "services": services,
}))
PY
"""


def collect_pve() -> Dict[str, Any]:
    nc = _node_cfg("hypervisor")
    ssh_host = str(nc.get("ssh_host") or "pve")
    ip_addr = str(nc.get("ip") or "")
    label = str(nc.get("label") or "Proxmox VE Host")
    if not nc.get("enabled"):
        return {"enabled": False, "online": False, "host": ssh_host, "label": label, "ip": ip_addr}

    now = time.time()
    res = ssh_exec(ssh_host, PVE_COLLECT_PY, timeout=15.0, shell="bash", fallbacks=list(nc.get("ssh_fallbacks") or []))
    if not res["ok"]:
        return {"enabled": True, "online": False, "host": ssh_host, "label": label, "ip": ip_addr, "error": res["stderr"], "rtt_ms": res["rtt_ms"]}
    try:
        raw_lines = [l for l in res["stdout"].splitlines() if l.strip().startswith("{")]
        d = json.loads(raw_lines[-1])
    except Exception as exc:
        return {"enabled": True, "online": False, "host": ssh_host, "label": label, "ip": ip_addr, "error": f"Parse error: {exc}", "rtt_ms": res["rtt_ms"]}

    cpu_pct = _calc_cpu_pct("pve", d.get("cpu_stat", ""))
    sensors = d.get("sensors") or {}
    nic_sensor_map = _pve_nic_sensors()
    nic_meta_map = _pve_nic_meta()
    nic_temps: Dict[str, float] = {}
    cpu_pkg_temp = None
    core_temps: Dict[str, float] = {}
    acpi_temp = None
    for k, v in sensors.items():
        chip = k.split("/", 1)[0]
        feat = k.split("/", 1)[1] if "/" in k else k
        if chip in nic_sensor_map:
            nic_temps[nic_sensor_map[chip]] = v
        elif "coretemp" in chip or "k10temp" in chip:
            if "Package" in feat or "Tctl" in feat:
                cpu_pkg_temp = v
            else:
                core_temps[feat] = v
        elif "acpitz" in chip:
            acpi_temp = v

    enriched_nics = []
    # Preserve configured NIC order first, then any auto-discovered NICs
    raw_nics = list(d.get("nics") or [])
    order_keys = list(nic_meta_map.keys())
    raw_nics.sort(key=lambda item: (order_keys.index(item["iface"]) if item["iface"] in order_keys else 999, item["iface"]))
    for n in raw_nics:
        ifname = n["iface"]
        meta = nic_meta_map.get(ifname, {})
        rx_m, tx_m, rx_p, tx_p = _calc_net_rates(
            "pve", ifname, int(n["rx_bytes"]), int(n["tx_bytes"]), now, int(n.get("rx_packets") or 0), int(n.get("tx_packets") or 0)
        )
        if rx_m is None and n.get("sample_rx_mbps") is not None:
            rx_m = n.get("sample_rx_mbps")
            tx_m = n.get("sample_tx_mbps")
            rx_p = n.get("sample_rx_pps")
            tx_p = n.get("sample_tx_pps")
        enriched_nics.append({
            **n,
            "port_label": meta.get("port", ifname),
            "chip": meta.get("chip", ""),
            "driver": meta.get("driver", ""),
            "bridge": meta.get("bridge", ""),
            "peer": meta.get("peer", ""),
            "temp_c": nic_temps.get(ifname),
            "rx_mbps": rx_m,
            "tx_mbps": tx_m,
            "rx_pps": rx_p,
            "tx_pps": tx_p,
        })

    g_cfgs = d.get("guest_configs") or {}
    g_snaps = d.get("guest_snapshots") or {}
    vzdump_list = d.get("vzdump_backups") or []
    backups_by_vmid: Dict[int, List[Dict[str, Any]]] = {}
    for bk in vzdump_list:
        bvid = bk.get("vmid")
        if bvid:
            backups_by_vmid.setdefault(int(bvid), []).append(bk)
    vms = []
    for v in d.get("vms") or []:
        vid = v.get("vmid")
        vms.append({
            "vmid": vid,
            "name": v.get("name"),
            "type": "qemu",
            "status": v.get("status"),
            "cpu_pct": round(float(v.get("cpu") or 0) * 100.0, 1),
            "cpus": v.get("cpus"),
            "mem_mb": round(float(v.get("mem") or 0) / (1024 * 1024), 1),
            "maxmem_mb": round(float(v.get("maxmem") or 0) / (1024 * 1024), 1),
            "uptime_s": v.get("uptime", 0),
            "netin_mb": round(float(v.get("netin") or 0) / (1024 * 1024), 1),
            "netout_mb": round(float(v.get("netout") or 0) / (1024 * 1024), 1),
            "config": g_cfgs.get(f"qemu:{vid}") or {},
            "snapshots": g_snaps.get(f"qemu:{vid}") or [],
            "backups": backups_by_vmid.get(int(vid), []) if vid is not None else [],
        })
    for c in d.get("lxcs") or []:
        vid = c.get("vmid")
        vms.append({
            "vmid": vid,
            "name": c.get("name"),
            "type": "lxc",
            "status": c.get("status"),
            "cpu_pct": round(float(c.get("cpu") or 0) * 100.0, 1),
            "cpus": c.get("cpus"),
            "mem_mb": round(float(c.get("mem") or 0) / (1024 * 1024), 1),
            "maxmem_mb": round(float(c.get("maxmem") or 0) / (1024 * 1024), 1),
            "uptime_s": c.get("uptime", 0),
            "config": g_cfgs.get(f"lxc:{vid}") or {},
            "snapshots": g_snaps.get(f"lxc:{vid}") or [],
            "backups": backups_by_vmid.get(int(vid), []) if vid is not None else [],
        })

    mem = d.get("mem") or {}
    mem_tot_gb = round(mem.get("total_bytes", 0) / (1024**3), 2)
    mem_used_gb = round(mem.get("used_bytes", 0) / (1024**3), 2)
    mem_pct = round((mem.get("used_bytes", 0) / max(1, mem.get("total_bytes", 1))) * 100.0, 1)

    return {
        "enabled": True,
        "online": True,
        "host": res["host"],
        "label": label,
        "ip": ip_addr,
        "web_url": str(nc.get("web_url") or (f"https://{ip_addr}:8006" if ip_addr else "")),
        "rtt_ms": res["rtt_ms"],
        "hostname": d.get("hostname"),
        "kernel": d.get("kernel"),
        "uptime_s": d.get("uptime_s"),
        "loadavg": d.get("loadavg"),
        "cpu": {
            "model": d.get("cpu_model"),
            "cores": d.get("cpu_count"),
            "mhz": d.get("cpu_mhz"),
            "usage_pct": cpu_pct,
            "package_temp_c": cpu_pkg_temp,
            "core_temps_c": core_temps,
            "acpi_temp_c": acpi_temp,
        },
        "mem": {
            "total_gb": mem_tot_gb,
            "used_gb": mem_used_gb,
            "avail_gb": round(mem.get("available_bytes", 0) / (1024**3), 2),
            "use_pct": mem_pct,
            "swap_total_bytes": mem.get("swap_total_bytes", 0),
        },
        "nics": enriched_nics,
        "peak_nic_temp_c": max(nic_temps.values()) if nic_temps else None,
        "disks": d.get("disks") or [],
        "storage_pools": d.get("storage_pools") or [],
        "smart_ssd": d.get("smart_ssd") or {},
        "flash_guards": {
            "root_noatime": d.get("root_noatime"),
            "ssd_noatime": d.get("ssd_noatime"),
            "zero_swap": mem.get("swap_total_bytes", 1) == 0,
            "fstrim_timer": d.get("fstrim_timer"),
            "journal_usage": d.get("journal_usage"),
        },
        "guests": vms,
        "vzdump_backups": vzdump_list,
        "auto_snapshots_timer": d.get("auto_snapshots_timer") or "",
        "mzima_brain": d.get("mzima_brain") or {"present": False},
        "security": {
            "pve_firewall_status": d.get("pve_firewall_status"),
            "pve_firewall_policy_in": d.get("pve_firewall_policy_in"),
            "pve_firewall_rules": d.get("pve_firewall_rules") or [],
            "vmbr0_has_ip": d.get("vmbr0_has_ip"),
            "pcie_aspm_off": d.get("pcie_aspm_off"),
            "iommu_on": d.get("iommu_on"),
            "sysctls": d.get("sysctls") or {},
            "sshd_password_auth": d.get("sshd_password_auth"),
        },
        "listeners": _parse_listeners(d.get("listeners_raw", ""), "pve"),
        "services": d.get("services") or [],
    }


ZIMA_COLLECT_SH = r"""
echo "===META==="
uname -r
cat /proc/uptime
cat /proc/loadavg
head -n 1 /proc/stat
cat /etc/openwrt_release 2>/dev/null | grep -E "DISTRIB_RELEASE|DISTRIB_DESCRIPTION"
echo "===MEM==="
cat /proc/meminfo | head -n 8
echo "===DF==="
df -h / /tmp 2>/dev/null
echo "===NETDEV==="
cat /proc/net/dev
echo "===CT_COUNT==="
cat /proc/sys/net/netfilter/nf_conntrack_count 2>/dev/null
cat /proc/sys/net/netfilter/nf_conntrack_max 2>/dev/null
echo "===CONNTRACK==="
conntrack -L -o extended 2>/dev/null | head -n 450
echo "===DHCP==="
cat /tmp/dhcp.leases 2>/dev/null
echo "===ARP==="
ip neigh show 2>/dev/null
echo "===FW_UCI==="
uci show firewall 2>/dev/null | grep -E "defaults|zone|rule|redirect|forwarding" | head -n 160
echo "===SSH_UCI==="
uci show dropbear 2>/dev/null | grep -E "PasswordAuth|RootPasswordAuth|Interface|Port"
echo "===NET_UCI==="
uci show network 2>/dev/null | grep -E "=interface|=device|\.device=|\.proto=|\.ipaddr=|\.netmask=|\.gateway=|\.vid=|\.ifname=|packet_steering" | head -n 60
echo "===DHCP_UCI==="
uci show dhcp 2>/dev/null | grep -E "=dnsmasq|=dhcp|=host|=domain|\.name=|\.ip=|\.mac=|\.start=|\.limit=|\.leasetime=|\.domain=|\.port=|\.server=|\.cachesize=|\.rebind_protection=|\.dhcp_option=" | head -n 90
echo "===SQM_UCI==="
uci show sqm 2>/dev/null | head -n 40
echo "===DOH_UCI==="
uci show https-dns-proxy 2>/dev/null | head -n 40
echo "===SYSCTL==="
sysctl net.ipv4.tcp_congestion_control net.core.default_qdisc net.netfilter.nf_conntrack_max 2>/dev/null
echo "===NFT_COUNTERS==="
nft -a list table inet fw4 2>/dev/null | grep -E "comment|policy|counter packets" | head -n 100
echo "===TS==="
tailscale status --json 2>/dev/null
echo ""
echo "===LISTEN==="
netstat -tulnp 2>/dev/null || ss -tulnp 2>/dev/null
echo "===PS==="
ps w 2>/dev/null
"""


def collect_adguard(querylog_limit: int = 350) -> Dict[str, Any]:
    rt_cfg = _node_cfg("router")
    agh_cfg = rt_cfg.get("adguard") or {}
    if not agh_cfg.get("enabled"):
        return {"enabled": False, "online": False, "ip_to_domain": {}, "recent_queries": []}
    known_devices = _known_devices()
    t0 = time.perf_counter()
    try:
        def _safe_get(path: str, default: Any) -> Any:
            try:
                return ADGUARD.request("GET", path)
            except Exception:
                return default

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            f_status = ex.submit(ADGUARD.request, "GET", "/control/status")
            f_stats = ex.submit(ADGUARD.request, "GET", "/control/stats")
            f_filt = ex.submit(ADGUARD.request, "GET", "/control/filtering/status")
            f_qlog = ex.submit(ADGUARD.request, "GET", f"/control/querylog?limit={int(querylog_limit)}")
            f_dnsinfo = ex.submit(_safe_get, "/control/dns_info", {})
            f_sb = ex.submit(_safe_get, "/control/safebrowsing/status", {})
            f_par = ex.submit(_safe_get, "/control/parental/status", {})
            f_ss = ex.submit(_safe_get, "/control/safesearch/status", {})
            f_rw = ex.submit(_safe_get, "/control/rewrite/list", [])
            f_bsvc = ex.submit(_safe_get, "/control/blocked_services/get", {})
            st = f_status.result()
            stats = f_stats.result()
            filt = f_filt.result()
            qlog = f_qlog.result()
            dns_info = f_dnsinfo.result() or {}
            sb = f_sb.result() or {}
            par = f_par.result() or {}
            ss = f_ss.result() or {}
            rewrites = f_rw.result() if isinstance(f_rw.result(), list) else []
            blocked_svcs = f_bsvc.result() or {}
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        total_q = int(stats.get("num_dns_queries") or 0)
        blocked_q = int(stats.get("num_blocked_filtering") or 0)
        block_pct = round((blocked_q / max(1, total_q)) * 100.0, 1)
        avg_ms = round(float(stats.get("avg_processing_time") or 0.0) * 1000.0, 2)

        def _top_list(items: Any, limit: int = 12, map_clients: bool = False) -> List[Dict[str, Any]]:
            out = []
            for entry in (items or [])[:limit]:
                if isinstance(entry, dict):
                    for k, v in entry.items():
                        row = {"name": k, "count": v}
                        if map_clients:
                            known = known_devices.get(k)
                            row["label"] = known["name"] if known else k
                        out.append(row)
            return out

        filters = [
            {
                "id": f.get("id"),
                "url": f.get("url"),
                "name": f.get("name"),
                "enabled": bool(f.get("enabled")),
                "rules_count": int(f.get("rules_count") or 0),
                "last_updated": f.get("last_updated"),
            }
            for f in (filt.get("filters") or [])
        ]

        queries_compact = []
        ip_to_domain: Dict[str, str] = {}
        for q in (qlog.get("data") or []):
            qinfo = q.get("question") or {}
            qname = str(qinfo.get("name") or "").rstrip(".")
            qtype = str(qinfo.get("type") or "")
            client = str(q.get("client") or "")
            client_name = (known_devices.get(client) or {}).get("name") or ""
            reason = str(q.get("reason") or "")
            blocked = reason.startswith("Filtered")
            elapsed_ms = None
            try:
                elapsed_ms = round(float(q.get("elapsedMs") or 0.0), 2)
            except Exception:
                pass
            answers: List[str] = []
            for ans in (q.get("answer") or []):
                val = str(ans.get("value") or "")
                atype = str(ans.get("type") or "")
                if val:
                    answers.append(val)
                    if atype in ("A", "AAAA") and qname and val not in ip_to_domain:
                        ip_to_domain[val] = qname
            queries_compact.append({
                "time": q.get("time"),
                "client": client,
                "client_name": client_name,
                "domain": qname,
                "qtype": qtype,
                "reason": reason,
                "blocked": blocked,
                "status": q.get("status"),
                "elapsed_ms": elapsed_ms,
                "answers": answers[:6],
                "upstream": q.get("upstream"),
            })

        cache_bytes = int(dns_info.get("cache_size") or 0)
        return {
            "enabled": True,
            "online": True,
            "base_url": ADGUARD.base_url,
            "rtt_ms": dt_ms,
            "version": st.get("version"),
            "running": bool(st.get("running")),
            "protection_enabled": bool(st.get("protection_enabled")),
            "filtering_enabled": bool(filt.get("enabled")),
            "num_dns_queries_24h": total_q,
            "num_blocked_24h": blocked_q,
            "block_pct": block_pct,
            "avg_processing_ms": avg_ms,
            "hourly_queries": stats.get("dns_queries") or [],
            "hourly_blocked": stats.get("blocked_filtering") or [],
            "top_queried": _top_list(stats.get("top_queried_domains"), 10),
            "top_blocked": _top_list(stats.get("top_blocked_domains"), 10),
            "top_clients": _top_list(stats.get("top_clients"), 10, map_clients=True),
            "filters": filters,
            "total_filter_rules": sum(f["rules_count"] for f in filters if f["enabled"]),
            "user_rules": filt.get("user_rules") or [],
            "config": {
                "upstream_dns": dns_info.get("upstream_dns") or [],
                "bootstrap_dns": dns_info.get("bootstrap_dns") or [],
                "fallback_dns": dns_info.get("fallback_dns") or [],
                "upstream_mode": dns_info.get("upstream_mode") or "load_balance",
                "dnssec_enabled": bool(dns_info.get("dnssec_enabled")),
                "ratelimit": int(dns_info.get("ratelimit") or 0),
                "blocking_mode": dns_info.get("blocking_mode") or "default",
                "cache_enabled": bool(dns_info.get("cache_enabled", True)),
                "cache_size_mb": round(cache_bytes / (1024 * 1024), 1) if cache_bytes else 0,
                "cache_ttl_min": int(dns_info.get("cache_ttl_min") or 0),
                "cache_ttl_max": int(dns_info.get("cache_ttl_max") or 0),
                "cache_optimistic": bool(dns_info.get("cache_optimistic")),
                "edns_cs_enabled": bool(dns_info.get("edns_cs_enabled")),
                "resolve_clients": bool(dns_info.get("resolve_clients")),
                "safebrowsing_enabled": bool(sb.get("enabled")),
                "parental_enabled": bool(par.get("enabled")),
                "safesearch_enabled": bool(ss.get("enabled")),
                "blocked_services": blocked_svcs.get("ids") or [],
                "rewrites": [{"domain": r.get("domain", ""), "answer": r.get("answer", "")} for r in rewrites if isinstance(r, dict)][:30],
                "filter_interval_h": int(filt.get("interval") or 24),
            },
            "recent_queries": queries_compact[:200],
            "ip_to_domain": ip_to_domain,
        }
    except Exception as exc:
        return {"enabled": True, "online": False, "base_url": ADGUARD.base_url, "error": redact(str(exc)), "ip_to_domain": {}, "recent_queries": []}


def _parse_tailscale_json(raw: str) -> Dict[str, Any]:
    if not raw.strip().startswith("{"):
        return {"online": False}
    try:
        doc = json.loads(raw)
    except Exception:
        return {"online": False}
    self_n = doc.get("Self") or {}
    peers_out = []
    for p in (doc.get("Peer") or {}).values():
        peers_out.append({
            "hostname": p.get("HostName"),
            "dns_name": (p.get("DNSName") or "").rstrip("."),
            "ips": p.get("TailscaleIPs") or [],
            "os": p.get("OS"),
            "online": bool(p.get("Online")),
            "active": bool(p.get("Active")),
            "cur_addr": p.get("CurAddr") or "",
            "relay": p.get("Relay") or "",
            "exit_node": bool(p.get("ExitNode")),
            "exit_node_option": bool(p.get("ExitNodeOption")),
            "rx_bytes": p.get("RxBytes", 0),
            "tx_bytes": p.get("TxBytes", 0),
            "tags": p.get("Tags") or [],
        })
    peers_out.sort(key=lambda x: (not x["online"], not x["active"], str(x["hostname"])))
    exit_node_status = doc.get("ExitNodeStatus") or {}
    return {
        "online": doc.get("BackendState") == "Running",
        "backend_state": doc.get("BackendState"),
        "version": doc.get("Version"),
        "hostname": self_n.get("HostName"),
        "dns_name": (self_n.get("DNSName") or "").rstrip("."),
        "ips": self_n.get("TailscaleIPs") or [],
        "tags": self_n.get("Tags") or [],
        "advertised_routes": self_n.get("PrimaryRoutes") or self_n.get("AllowedIPs") or [],
        "exit_node_active": bool(exit_node_status.get("Online")),
        "exit_node_ips": exit_node_status.get("TailscaleIPs") or [],
        "health": [redact(h) for h in (doc.get("Health") or [])],
        "peers_online": sum(1 for p in peers_out if p["online"]),
        "peers_total": len(peers_out),
        "peers": [p for p in peers_out if not p["exit_node_option"] or p["exit_node"] or p["active"]][:25],
    }


def collect_zima() -> Dict[str, Any]:
    nc = _node_cfg("router")
    ssh_host = str(nc.get("ssh_host") or "router")
    ip_addr = str(nc.get("ip") or "")
    label = str(nc.get("label") or "OpenWrt Router")
    if not nc.get("enabled"):
        return {"enabled": False, "online": False, "host": ssh_host, "label": label, "ip": ip_addr, "adguard": {"enabled": False, "online": False, "ip_to_domain": {}, "recent_queries": []}}

    now = time.time()
    fallbacks = list(nc.get("ssh_fallbacks") or [])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        f_ssh = ex.submit(ssh_exec, ssh_host, ZIMA_COLLECT_SH, 10.0, "sh", fallbacks)
        f_agh = ex.submit(collect_adguard, 350)
        res = f_ssh.result()
        agh = f_agh.result()

    if not res["ok"]:
        return {"enabled": True, "online": False, "host": ssh_host, "label": label, "ip": ip_addr, "error": res["stderr"], "rtt_ms": res["rtt_ms"], "adguard": agh}

    sec = _split_sections(res["stdout"])
    meta_lines = sec.get("META", "").splitlines()
    kernel = meta_lines[0].strip() if len(meta_lines) > 0 else ""
    uptime_s = int(float((meta_lines[1].split() or ["0"])[0])) if len(meta_lines) > 1 else 0
    la = [float(x) for x in (meta_lines[2].split() + ["0", "0", "0"])[:3]] if len(meta_lines) > 2 else [0.0, 0.0, 0.0]
    cpu_pct = _calc_cpu_pct("zima", meta_lines[3]) if len(meta_lines) > 3 else None
    owrt_rel = " ".join(meta_lines[4:]).replace("'", "")

    mem: Dict[str, int] = {}
    for l in sec.get("MEM", "").splitlines():
        if ":" in l:
            k, v = l.split(":", 1)
            try:
                mem[k.strip()] = int(v.strip().split()[0]) * 1024
            except ValueError:
                pass
    mem_tot = mem.get("MemTotal", 0)
    mem_avail = mem.get("MemAvailable", mem.get("MemFree", 0))
    mem_used = max(0, mem_tot - mem_avail)

    ct_lines = sec.get("CT_COUNT", "").splitlines()
    ct_count = int(ct_lines[0]) if ct_lines and ct_lines[0].isdigit() else 0
    ct_max = int(ct_lines[1]) if len(ct_lines) > 1 and ct_lines[1].isdigit() else 131072

    dhcp_leases = []
    for l in sec.get("DHCP", "").splitlines():
        p = l.split()
        if len(p) >= 4:
            dhcp_leases.append({"expires": int(p[0]) if p[0].isdigit() else 0, "mac": p[1].lower(), "ip": p[2], "hostname": p[3]})

    arp_entries = []
    for l in sec.get("ARP", "").splitlines():
        p = l.split()
        if len(p) >= 4 and ":" not in p[0]:  # IPv4 neighbors
            dev = p[2] if p[1] == "dev" else ""
            mac = p[4].lower() if len(p) >= 5 and p[3] == "lladdr" else ""
            state = p[-1]
            arp_entries.append({"ip": p[0], "dev": dev, "mac": mac, "state": state})

    # Parse firewall UCI summary (strict defaults/rule matching)
    fw_uci = sec.get("FW_UCI", "")
    flow_offloading = bool(re.search(r"firewall\.[^=]+\.flow_offloading='1'", fw_uci))
    flow_offloading_hw = bool(re.search(r"firewall\.[^=]+\.flow_offloading_hw='1'", fw_uci))
    syn_flood = bool(re.search(r"firewall\.[^=]+\.syn_flood='1'", fw_uci))
    drop_invalid = bool(re.search(r"firewall\.[^=]+\.drop_invalid='1'", fw_uci))
    # Identify defaults section name (usually @defaults[0] or cfg01e63d)
    def_m = re.search(r"(firewall\.[^=.]+)=defaults", fw_uci)
    def_pfx = def_m.group(1) if def_m else "firewall.@defaults[0]"
    input_policy = "DROP" if f"{def_pfx}.input='DROP'" in fw_uci else "ACCEPT"
    fwd_policy = "DROP" if f"{def_pfx}.forward='DROP'" in fw_uci else "ACCEPT"
    rogue_dns_dnat = ("Redirect-LAN-Rogue-DNS" in fw_uci) or bool(re.search(r"redirect\..*dest_port='53'", fw_uci))
    drop_upstream_rfc1918 = bool(re.search(r"RFC1918", fw_uci, re.I))
    drop_nonadmin_dot = ("Drop-LAN-NonAdmin-DoT" in fw_uci) or bool(re.search(r"dest_port='853'", fw_uci))
    fw_rule_names = re.findall(r"\.name='([^']+)'", fw_uci)

    ssh_uci = sec.get("SSH_UCI", "")
    ssh_pw_off = ("PasswordAuth='off'" in ssh_uci or "PasswordAuth='0'" in ssh_uci) and ("RootPasswordAuth='off'" in ssh_uci or "RootPasswordAuth='0'" in ssh_uci)

    allow_ifaces = {x for x in (nc.get("wan_if"), nc.get("lan_if"), nc.get("iot_if"), nc.get("tailscale_if")) if x}
    if not allow_ifaces:
        allow_ifaces = {"eth0", "eth1", "eth1.20", "tailscale0"}
    # Also include Router-on-a-Stick downstream VLAN interface (e.g. eth0.30) & management eth0 when present
    uf_down_if = str(((hcfg.get_unifi_switch_cfg().get("downstream_router") or {}).get("iface") or "")).strip()
    if uf_down_if:
        allow_ifaces.add(uf_down_if)
    allow_ifaces.add("eth0")
    ifaces = _parse_netdev(sec.get("NETDEV", ""), "zima", now, allow=allow_ifaces)
    ts = _parse_tailscale_json(sec.get("TS", ""))
    listeners = _parse_listeners(sec.get("LISTEN", ""), "zima")
    procs = _parse_ps_busybox(sec.get("PS", ""), "zima")

    # Parse OpenWrt deep configuration (network interfaces, DHCP pool/static hosts, SQM CAKE, DoH proxies, sysctls, nft hits)
    def _parse_uci_sections(raw_uci: str) -> Dict[str, Dict[str, str]]:
        secs: Dict[str, Dict[str, str]] = {}
        for ln in (raw_uci or "").splitlines():
            if "=" not in ln:
                continue
            lhs, rhs = ln.split("=", 1)
            val = rhs.strip().strip("'")
            parts = lhs.strip().split(".")
            if len(parts) == 2:
                secs.setdefault(parts[1], {})["_type"] = val
            elif len(parts) >= 3:
                secs.setdefault(parts[1], {})[parts[2]] = val
        return secs

    net_secs = _parse_uci_sections(sec.get("NET_UCI", ""))
    interfaces_uci = []
    for sname in ("wan", "lan", "iot"):
        s = net_secs.get(sname)
        if s:
            interfaces_uci.append({
                "name": sname,
                "device": s.get("device", ""),
                "proto": s.get("proto", ""),
                "ipaddr": s.get("ipaddr", ""),
                "netmask": s.get("netmask", ""),
                "gateway": s.get("gateway", ""),
            })
    packet_steering = (net_secs.get("globals") or {}).get("packet_steering", "")

    dhcp_secs = _parse_uci_sections(sec.get("DHCP_UCI", ""))
    dnsmasq_cfg = next((v for k, v in dhcp_secs.items() if v.get("_type") == "dnsmasq"), {})
    lan_dhcp = dhcp_secs.get("lan") or {}
    static_hosts = []
    for k, v in dhcp_secs.items():
        if v.get("_type") == "host" and (v.get("name") or v.get("ip")):
            static_hosts.append({"name": v.get("name", ""), "ip": v.get("ip", ""), "mac": v.get("mac", "")})
    static_hosts.sort(key=lambda x: tuple(int(p) for p in x["ip"].split(".")) if x["ip"].count(".") == 3 else (999,))

    sqm_secs = _parse_uci_sections(sec.get("SQM_UCI", ""))
    sqm_cfg: Dict[str, Any] = {}
    for k, v in sqm_secs.items():
        if v.get("_type") == "queue":
            sqm_cfg = {
                "name": k,
                "enabled": v.get("enabled") == "1",
                "interface": v.get("interface", ""),
                "qdisc": v.get("qdisc", ""),
                "script": v.get("script", ""),
                "download_kbps": int(v.get("download") or 0) if str(v.get("download", "")).isdigit() else 0,
                "upload_kbps": int(v.get("upload") or 0) if str(v.get("upload", "")).isdigit() else 0,
                "ingress_ecn": v.get("ingress_ecn", ""),
                "egress_ecn": v.get("egress_ecn", ""),
                "overhead": v.get("overhead", ""),
                "iqdisc_opts": v.get("iqdisc_opts", ""),
                "eqdisc_opts": v.get("eqdisc_opts", ""),
            }
            break

    doh_secs = _parse_uci_sections(sec.get("DOH_UCI", ""))
    doh_proxies = []
    for k, v in doh_secs.items():
        if v.get("_type") == "https-dns-proxy":
            doh_proxies.append({
                "name": k,
                "resolver_url": v.get("resolver_url", ""),
                "listen_addr": v.get("listen_addr", "127.0.0.1"),
                "listen_port": v.get("listen_port", ""),
                "bootstrap_dns": v.get("bootstrap_dns", ""),
            })

    sysctl_map: Dict[str, str] = {}
    for ln in sec.get("SYSCTL", "").splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            sysctl_map[k.strip()] = v.strip()

    nft_rule_hits = []
    for ln in sec.get("NFT_COUNTERS", "").splitlines():
        m_c = re.search(r"counter packets (\d+) bytes (\d+)", ln)
        m_cm = re.search(r'comment "([^"]+)"', ln)
        if m_c and m_cm:
            nft_rule_hits.append({
                "comment": m_cm.group(1).replace("!fw4: ", ""),
                "packets": int(m_c.group(1)),
                "bytes": int(m_c.group(2)),
            })
    nft_rule_hits.sort(key=lambda x: x["packets"], reverse=True)

    # Parse disks
    disks = []
    for l in sec.get("DF", "").splitlines()[1:]:
        p = l.split()
        if len(p) >= 6:
            disks.append({"fs": p[0], "size": p[1], "used": p[2], "avail": p[3], "use_pct": p[4], "mount": p[5]})

    local_dom = hcfg.get_network_cidrs()["local_domain"]
    return {
        "enabled": True,
        "online": True,
        "host": res["host"],
        "label": label,
        "ip": ip_addr or (next((i["ipaddr"] for i in interfaces_uci if i["name"] == "lan" and i["ipaddr"]), "")),
        "web_url": str(nc.get("web_url") or (f"https://{ip_addr}" if ip_addr else "")),
        "rtt_ms": res["rtt_ms"],
        "kernel": kernel,
        "release": owrt_rel or "OpenWrt",
        "uptime_s": uptime_s,
        "loadavg": la,
        "cpu_pct": cpu_pct,
        "mem": {
            "total_mb": round(mem_tot / (1024 * 1024), 1),
            "used_mb": round(mem_used / (1024 * 1024), 1),
            "avail_mb": round(mem_avail / (1024 * 1024), 1),
            "use_pct": round((mem_used / max(1, mem_tot)) * 100.0, 1),
        },
        "disks": disks,
        "interfaces": ifaces,
        "conntrack": {
            "count": ct_count,
            "max": ct_max,
            "use_pct": round((ct_count / max(1, ct_max)) * 100.0, 2),
            "raw_lines": [l for l in sec.get("CONNTRACK", "").splitlines() if l.strip()],
        },
        "dhcp_leases": dhcp_leases,
        "arp": arp_entries,
        "firewall": {
            "input_policy": input_policy,
            "forward_policy": fwd_policy,
            "flow_offloading": flow_offloading,
            "flow_offloading_hw": flow_offloading_hw,
            "syn_flood": syn_flood,
            "drop_invalid": drop_invalid,
            "rogue_dns_dnat": rogue_dns_dnat,
            "drop_upstream_rfc1918": drop_upstream_rfc1918,
            "drop_nonadmin_dot": drop_nonadmin_dot,
            "rule_names": fw_rule_names,
            "nft_summary_lines": sec.get("NFT_COUNTERS", "").splitlines()[:40],
            "nft_rule_hits": nft_rule_hits[:24],
        },
        "config": {
            "interfaces_uci": interfaces_uci,
            "packet_steering": packet_steering,
            "dhcp_pool": {
                "domain": dnsmasq_cfg.get("domain", local_dom),
                "dns_port": dnsmasq_cfg.get("port", "5353"),
                "cachesize": dnsmasq_cfg.get("cachesize", "0"),
                "rebind_protection": dnsmasq_cfg.get("rebind_protection", "1") == "1",
                "start": lan_dhcp.get("start", "100"),
                "limit": lan_dhcp.get("limit", "101"),
                "leasetime": lan_dhcp.get("leasetime", "12h"),
                "dhcp_option": lan_dhcp.get("dhcp_option", ""),
            },
            "static_hosts": static_hosts,
            "sqm": sqm_cfg,
            "doh_proxies": doh_proxies,
            "sysctl": {
                "tcp_cc": sysctl_map.get("net.ipv4.tcp_congestion_control", ""),
                "qdisc": sysctl_map.get("net.core.default_qdisc", ""),
                "conntrack_max": sysctl_map.get("net.netfilter.nf_conntrack_max", ""),
            },
        },
        "security": {
            "ssh_key_only": ssh_pw_off,
        },
        "adguard": agh,
        "tailscale": ts,
        "listeners": listeners,
        "processes": procs,
    }


SLATE_COLLECT_SH = r"""
echo "===META==="
echo "KERNEL=$(uname -r)"
echo "UPTIME=$(cat /proc/uptime)"
echo "LOADAVG=$(cat /proc/loadavg)"
echo "CPUSTAT=$(head -n 1 /proc/stat)"
echo "GLVER=$(tr -d '\r\n' < /etc/glversion 2>/dev/null)"
echo "MODE=$(uci get glconfig.general.mode 2>/dev/null || echo unknown)"
echo "BRLAN_IP=$(ip -4 -o addr show dev br-lan 2>/dev/null | awk '{print $4; exit}')"
echo "BRIOT_IP=$(ip -o addr show dev br-iot 2>/dev/null | awk '{print $4; exit}')"
echo "===MEM==="
cat /proc/meminfo | head -n 8
echo "===DF==="
df -h /overlay /tmp /mnt/slate-vault 2>/dev/null
echo "===THERM==="
for z in /sys/class/thermal/thermal_zone*; do
  [ -f "$z/temp" ] && echo "$(basename $z)|$(cat $z/type 2>/dev/null)|$(cat $z/temp 2>/dev/null)"
done
echo "===FAN==="
cat /sys/class/thermal/cooling_device0/cur_state 2>/dev/null || echo 0
cat /sys/class/thermal/cooling_device0/max_state 2>/dev/null || echo 255
cat /etc/config/glfan 2>/dev/null
echo "===LCD==="
cat /sys/class/backlight/soc:backlight/brightness 2>/dev/null || echo -1
cat /sys/devices/platform/soc/78b5000.spi/spi_master/spi0/spi0.0/graphics/fb0/blank 2>/dev/null || echo -1
echo "===ECM==="
cat /sys/kernel/debug/ecm/ecm_db/connection_count_simple 2>/dev/null || echo "unavailable"
lsmod 2>/dev/null | grep -E "^(ecm|qca_nss_ppe|qca_nss_sfe|ath12k|qca_ol)" | awk '{print $1}' | tr '\n' ' '; echo
echo "===BRIDGE==="
brctl show 2>/dev/null
echo "===IW==="
iw dev 2>/dev/null
echo "===STA_5G==="
wlanconfig wlan12 list sta 2>/dev/null
echo "===STA_2G==="
wlanconfig wlan02 list sta 2>/dev/null
echo "===STA_IOT==="
wlanconfig wlan06 list sta 2>/dev/null
echo "===HOSTAPD_5G==="
hostapd_cli -p /var/run/hostapd-wifi1 -i wlan12 all_sta 2>/dev/null
echo "===NETDEV==="
cat /proc/net/dev
echo "===SSH_UCI==="
uci show dropbear 2>/dev/null | grep -E "PasswordAuth|RootPasswordAuth|Interface|Port"
echo "===HOTPLUG==="
grep -c "glconfig.general.mode" /etc/hotplug.d/iface/19-tailscale-iface 2>/dev/null || echo 0
echo "===TS==="
tailscale status --json 2>/dev/null
echo ""
echo "===LISTEN==="
netstat -tulnp 2>/dev/null
echo "===PS==="
ps w 2>/dev/null
"""


def _parse_wlanconfig_sta(raw: str, iface: str, band: str) -> List[Dict[str, Any]]:
    stations: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    mac_re = re.compile(r"^([0-9a-f]{2}(?::[0-9a-f]{2}){5})\s+(\d+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)", re.I)
    for line in raw.splitlines():
        m = mac_re.match(line.strip())
        if m:
            if cur:
                stations.append(cur)
            # Extract MODE and ASSOCTIME from tail of summary row (skip leading 17-char MAC so all-digit MAC octets never match HH:MM:SS!)
            mode_m = re.search(r"(IEEE80211_MODE_\S+)", line)
            tail_str = line[18:]
            assoc_m = re.search(r"(?:^|\s)(\d{1,4}:\d{2}:\d{2})(?:\s|$)", tail_str)
            cur = {
                "iface": iface,
                "band": band,
                "link_mac": m.group(1).lower(),
                "mld_mac": "",
                "aid": int(m.group(2)),
                "channel": int(m.group(3)),
                "tx_rate": m.group(4),
                "rx_rate": m.group(5),
                "rssi_dbm": int(m.group(6)),
                "min_rssi_dbm": int(m.group(7)),
                "max_rssi_dbm": int(m.group(8)),
                "mode": mode_m.group(1).replace("IEEE80211_MODE_", "") if mode_m else "",
                "assoc_time": assoc_m.group(1) if assoc_m else "",
                "snr": None,
                "mlo": False,
                "str_capable": False,
                "partner_links": [],
            }
        elif cur:
            s = line.strip()
            if s.startswith("SNR"):
                try: cur["snr"] = int(s.split(":", 1)[1].strip())
                except Exception: pass
            elif s.startswith("MLO"):
                cur["mlo"] = "yes" in s.lower()
            elif s.startswith("MLD Addr"):
                cur["mld_mac"] = s.split(":", 1)[1].strip().lower()
            elif s.startswith("STR capable"):
                cur["str_capable"] = "yes" in s.lower()
            elif "Partner link" in s:
                cur["partner_links"].append(s)
    if cur:
        stations.append(cur)
    return stations


def _parse_iw_radios(raw: str) -> List[Dict[str, Any]]:
    radios: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("Interface "):
            if cur and cur.get("ssid"):
                radios.append(cur)
            cur = {"iface": s.split()[1], "ssid": "", "channel": "", "width": "", "txpower": "", "addr": "", "mld_addr": ""}
        elif cur:
            if s.startswith("ssid "): cur["ssid"] = s[5:].strip()
            elif s.startswith("channel "):
                cur["channel"] = s.split(",")[0].replace("channel ", "").strip()
                wm = re.search(r"width:\s*([^,]+)", s)
                if wm: cur["width"] = wm.group(1).strip()
            elif s.startswith("txpower "): cur["txpower"] = s[8:].strip()
            elif s.startswith("addr "): cur["addr"] = s[5:].strip()
            elif s.startswith("mld_addr "): cur["mld_addr"] = s[9:].strip()
    if cur and cur.get("ssid"):
        radios.append(cur)
    return radios


def collect_slate() -> Dict[str, Any]:
    nc = _node_cfg("ap")
    ssh_host = str(nc.get("ssh_host") or "ap")
    ip_addr = str(nc.get("ip") or "")
    label = str(nc.get("label") or "Wi-Fi AP")
    if not nc.get("enabled"):
        return {"enabled": False, "online": False, "host": ssh_host, "label": label, "ip": ip_addr}

    now = time.time()
    fallbacks = list(nc.get("ssh_fallbacks") or [])
    travel_ip = str(nc.get("travel_ip") or "").strip()
    if travel_ip and travel_ip not in fallbacks:
        fallbacks.append(travel_ip)
    res = ssh_exec(ssh_host, SLATE_COLLECT_SH, timeout=10.0, shell="sh", fallbacks=fallbacks)
    if not res["ok"]:
        return {"enabled": True, "online": False, "host": ssh_host, "label": label, "ip": ip_addr, "error": res["stderr"], "rtt_ms": res["rtt_ms"]}

    sec = _split_sections(res["stdout"])
    meta_kv: Dict[str, str] = {}
    for line in sec.get("META", "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            meta_kv[k.strip()] = v.strip()
    kernel = meta_kv.get("KERNEL", "")
    uptime_s = int(float((meta_kv.get("UPTIME", "0").split() or ["0"])[0]))
    la = [float(x) for x in (meta_kv.get("LOADAVG", "0 0 0").split() + ["0", "0", "0"])[:3]]
    cpu_pct = _calc_cpu_pct("slate", meta_kv.get("CPUSTAT", ""))
    gl_ver = meta_kv.get("GLVER", "")
    mode = meta_kv.get("MODE", "unknown")
    br_lan_ip = meta_kv.get("BRLAN_IP", "")
    br_iot_ip = meta_kv.get("BRIOT_IP", "")

    mem: Dict[str, int] = {}
    for l in sec.get("MEM", "").splitlines():
        if ":" in l:
            k, v = l.split(":", 1)
            try: mem[k.strip()] = int(v.strip().split()[0]) * 1024
            except ValueError: pass
    mem_tot = mem.get("MemTotal", 0)
    mem_avail = mem.get("MemAvailable", mem.get("MemFree", 0))
    mem_used = max(0, mem_tot - mem_avail)

    therms = []
    for l in sec.get("THERM", "").splitlines():
        p = l.split("|")
        if len(p) == 3 and p[2].lstrip("-").isdigit():
            therms.append({"zone": p[0], "sensor": p[1], "temp_c": round(int(p[2]) / 1000.0, 1)})
    peak_temp = max((t["temp_c"] for t in therms), default=None)

    fan_lines = sec.get("FAN", "").splitlines()
    fan_cur = int(fan_lines[0]) if fan_lines and fan_lines[0].isdigit() else 0
    fan_max = int(fan_lines[1]) if len(fan_lines) > 1 and fan_lines[1].isdigit() else 255
    fan_cfg_raw = "\n".join(fan_lines[2:])
    fan_cfg: Dict[str, Any] = {}
    for opt in ("enabled", "temperature", "warn_temperature", "minimum_temperature"):
        m = re.search(rf"option\s+{opt}\s+'([^']+)'", fan_cfg_raw)
        if m:
            fan_cfg[opt] = int(m.group(1)) if m.group(1).isdigit() else m.group(1)

    lcd_lines = sec.get("LCD", "").splitlines()
    lcd_bright = int(lcd_lines[0]) if lcd_lines and lcd_lines[0].lstrip("-").isdigit() else -1
    lcd_blank = int(lcd_lines[1]) if len(lcd_lines) > 1 and lcd_lines[1].lstrip("-").isdigit() else -1

    ecm_lines = sec.get("ECM", "").splitlines()
    ecm_str = ecm_lines[0] if ecm_lines else ""
    ecm_mods = ecm_lines[1].split() if len(ecm_lines) > 1 else []
    ecm_counts: Dict[str, int] = {}
    for k in ("tcp", "udp", "other", "total"):
        m = re.search(rf"\b{k}\s+(\d+)", ecm_str)
        if m:
            ecm_counts[k] = int(m.group(1))

    # Stations across 5 GHz, 2.4 GHz, and IoT
    stations = (
        _parse_wlanconfig_sta(sec.get("STA_5G", ""), "wlan12", "5 GHz EHT160")
        + _parse_wlanconfig_sta(sec.get("STA_2G", ""), "wlan02", "2.4 GHz EHT20")
        + _parse_wlanconfig_sta(sec.get("STA_IOT", ""), "wlan06", "2.4 GHz IoT VLAN 20")
    )
    hapd_raw = sec.get("HOSTAPD_5G", "")
    for st in stations:
        if st["link_mac"] in hapd_raw.lower():
            st["wpa3_sae"] = "00-0f-ac-8" in hapd_raw
            st["mfp"] = "[MFP]" in hapd_raw
            st["eht"] = "[EHT]" in hapd_raw

    disks = []
    nand_pct = None
    for l in sec.get("DF", "").splitlines()[1:]:
        p = l.split()
        if len(p) >= 6:
            disks.append({"fs": p[0], "size": p[1], "used": p[2], "avail": p[3], "use_pct": p[4], "mount": p[5]})
            if p[5] == "/overlay":
                try: nand_pct = float(p[4].rstrip("%"))
                except Exception: pass

    ssh_uci = sec.get("SSH_UCI", "")
    ssh_key_only = ("PasswordAuth='off'" in ssh_uci or "PasswordAuth='0'" in ssh_uci) and ("RootPasswordAuth='off'" in ssh_uci or "RootPasswordAuth='0'" in ssh_uci)
    ap_ts_hotplug = (sec.get("HOTPLUG", "0").strip() != "0")

    ifaces = _parse_netdev(sec.get("NETDEV", ""), "slate", now, allow={"eth0", "eth1", "mld0", "wlan12", "wlan02", "wlan06", "br-lan", "br-iot", "tailscale0"})

    return {
        "enabled": True,
        "online": True,
        "host": res["host"],
        "label": label,
        "ip": br_lan_ip.split("/")[0] if br_lan_ip else ip_addr,
        "web_url": str(nc.get("web_url") or (f"http://{br_lan_ip.split('/')[0]}" if br_lan_ip else (f"http://{ip_addr}" if ip_addr else ""))),
        "rtt_ms": res["rtt_ms"],
        "kernel": kernel,
        "gl_version": gl_ver,
        "mode": mode,
        "personality": "Docked Wi-Fi 7 MLO AP + VLAN 20 IoT" if mode == "ap" else f"Router Mode ({mode})",
        "uptime_s": uptime_s,
        "loadavg": la,
        "cpu_pct": cpu_pct,
        "mem": {
            "total_mb": round(mem_tot / (1024 * 1024), 1),
            "used_mb": round(mem_used / (1024 * 1024), 1),
            "avail_mb": round(mem_avail / (1024 * 1024), 1),
            "use_pct": round((mem_used / max(1, mem_tot)) * 100.0, 1),
        },
        "disks": disks,
        "nand_overlay_pct": nand_pct,
        "thermals": therms,
        "peak_temp_c": peak_temp,
        "fan": {
            "cur_state": fan_cur,
            "max_state": fan_max,
            "duty_pct": round((fan_cur / max(1, fan_max)) * 100.0, 1),
            "config": fan_cfg,
        },
        "lcd": {"brightness": lcd_bright, "max_brightness": 11, "blanked": lcd_blank == 1},
        "nss_ecm": {
            "active": "ecm" in ecm_mods,
            "modules": ecm_mods,
            "connections": ecm_counts,
        },
        "bridges_raw": sec.get("BRIDGE", ""),
        "br_iot_zero_ip": not bool(br_iot_ip.strip()),
        "radios": _parse_iw_radios(sec.get("IW", "")),
        "stations": stations,
        "interfaces": ifaces,
        "security": {
            "ssh_key_only": ssh_key_only,
            "ap_ts_hotplug_safe": ap_ts_hotplug,
            "br_iot_zero_ip": not bool(br_iot_ip.strip()),
        },
        "tailscale": _parse_tailscale_json(sec.get("TS", "")),
        "listeners": _parse_listeners(sec.get("LISTEN", ""), "slate"),
        "processes": _parse_ps_busybox(sec.get("PS", ""), "slate"),
    }


NANO_COLLECT_PY = r"""
python3 - <<'PY'
import json, os, re, subprocess
from pathlib import Path

def rd(p, d=""):
    try: return Path(p).read_text(errors="ignore").strip()
    except OSError: return d

def run(cmd, timeout=3):
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception:
        return ""

up_s = int(float((rd("/proc/uptime", "0").split() or ["0"])[0]))
la = [float(x) for x in (rd("/proc/loadavg", "0 0 0").split() + ["0", "0", "0"])[:3]]
mem = {}
for l in rd("/proc/meminfo").splitlines():
    if ":" in l:
        k, v = l.split(":", 1)
        try: mem[k] = int(v.strip().split()[0]) * 1024
        except Exception: pass

wifi = run(["iw", "dev", "wlan0", "link"])
ps = run(["iw", "dev", "wlan0", "get", "power_save"])
m_sig = re.search(r"signal:\s*(-?\d+)\s*dBm", wifi)
m_ssid = re.search(r"SSID:\s*(.+)", wifi)
m_freq = re.search(r"freq:\s*(\d+)", wifi)
m_tx = re.search(r"tx bitrate:\s*([^\n]+)", wifi)
m_rx = re.search(r"rx bitrate:\s*([^\n]+)", wifi)

st = os.statvfs("/data") if os.path.exists("/data") else os.statvfs("/")
isos = []
if os.path.isdir("/data"):
    for fn in sorted(os.listdir("/data")):
        fp = os.path.join("/data", fn)
        if os.path.isfile(fp) and fn.lower().endswith((".iso", ".img")):
            isos.append({"name": fn, "path": fp, "size_mb": round(os.path.getsize(fp) / (1024 * 1024), 1)})

ipt_in = run(["iptables", "-S", "INPUT"])
ipt_policy = "DROP" if "-P INPUT DROP" in ipt_in else "ACCEPT"

tls_days = None
for cert_p in ("/etc/kvm/server.crt", "/etc/kvm/tls/server.crt", "/etc/ssl/nanokvm/fullchain.pem"):
    if os.path.exists(cert_p):
        end_txt = run(["openssl", "x509", "-in", cert_p, "-noout", "-enddate"])
        if "=" in end_txt:
            tls_days = end_txt.split("=", 1)[1].strip()
            break

wlan_ip = run(["ip", "-4", "-o", "addr", "show", "dev", "wlan0"])
m_wip = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", wlan_ip)
ts_ip = run(["ip", "-4", "-o", "addr", "show", "dev", "tailscale0"])
m_tip = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", ts_ip)

pve_target = os.environ.get("HOMELAB_PVE_IP", "").strip()
gw_target = os.environ.get("HOMELAB_ROUTER_IP", "").strip()
zima_pve_up = bool(pve_target) and (subprocess.call(["ping", "-c", "1", "-W", "1", pve_target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0)
zima_gw_up = bool(gw_target) and (subprocess.call(["ping", "-c", "1", "-W", "1", gw_target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0)
listeners = run(["ss", "-tulnp"])
services = [l.split()[0] for l in run(["systemctl", "list-units", "--type=service", "--state=running", "--no-pager", "--no-legend"]).splitlines() if l.strip()]

print(json.dumps({
    "hostname": run(["hostname"]),
    "kernel": run(["uname", "-r"]),
    "uptime_s": up_s,
    "loadavg": la,
    "soc_temp_c": round(int(rd("/sys/class/thermal/thermal_zone0/temp", "0") or 0) / 1000.0, 1),
    "mem_total_mb": round(mem.get("MemTotal", 0) / (1024 * 1024), 1),
    "mem_avail_mb": round(mem.get("MemAvailable", 0) / (1024 * 1024), 1),
    "hdmi": {
        "width": int(rd("/proc/lt6911_info/width", "0") or 0),
        "height": int(rd("/proc/lt6911_info/height", "0") or 0),
        "fps": int(rd("/proc/lt6911_info/fps", "0") or 0),
        "rx_status": rd("/proc/lt6911_info/hdmi_rx_status"),
        "power": rd("/proc/lt6911_info/hdmi_power"),
        "loopout_power": rd("/proc/lt6911_info/loopout_power"),
    },
    "usb_ncm_enabled": os.path.exists("/boot/usb.ncm"),
    "wifi": {
        "ssid": m_ssid.group(1).strip() if m_ssid else None,
        "freq_mhz": int(m_freq.group(1)) if m_freq else None,
        "signal_dbm": int(m_sig.group(1)) if m_sig else None,
        "tx_bitrate": m_tx.group(1).strip() if m_tx else None,
        "rx_bitrate": m_rx.group(1).strip() if m_rx else None,
        "power_save": ps,
        "wlan_ip": m_wip.group(1) if m_wip else None,
    },
    "tailscale_ip": m_tip.group(1) if m_tip else None,
    "data_total_gb": round((st.f_blocks * st.f_frsize) / (1024**3), 2),
    "data_free_gb": round((st.f_bavail * st.f_frsize) / (1024**3), 2),
    "isos": isos,
    "iptables_input_policy": ipt_policy,
    "tls_not_after": tls_days,
    "oob_reachability": {"hypervisor": zima_pve_up, "router": zima_gw_up},
    "listeners_raw": listeners,
    "services": services,
}))
PY
"""


def collect_nano() -> Dict[str, Any]:
    nc = _node_cfg("kvm")
    ssh_host = str(nc.get("ssh_host") or "kvm")
    primary_host = str(nc.get("primary_host") or NANO.primary_host)
    label = str(nc.get("label") or "NanoKVM-Pro OOB")
    if not nc.get("enabled"):
        return {"enabled": False, "online": False, "host": ssh_host, "label": label, "fqdn": primary_host}

    hv_ip = str(_node_cfg("hypervisor").get("ip") or "")
    rt_ip = str(_node_cfg("router").get("ip") or "")
    env_prefix = ""
    if hv_ip and re.fullmatch(r"[0-9.]+", hv_ip):
        env_prefix += f"HOMELAB_PVE_IP={shlex.quote(hv_ip)} "
    if rt_ip and re.fullmatch(r"[0-9.]+", rt_ip):
        env_prefix += f"HOMELAB_ROUTER_IP={shlex.quote(rt_ip)} "
    nano_script = (f"export {env_prefix}\n" if env_prefix else "") + NANO_COLLECT_PY
    fallbacks = list(nc.get("ssh_fallbacks") or [])

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        f_ssh = ex.submit(ssh_exec, ssh_host, nano_script, 10.0, "bash", fallbacks)
        def _rest_probe() -> Dict[str, Any]:
            try:
                info = NANO.rest("GET", "/api/vm/info", timeout=3.0, attempts=1).get("data", {})
                mounted = NANO.rest("GET", "/api/storage/image/mounted", timeout=3.0, attempts=1).get("data", {})
                edid = NANO.rest("GET", "/api/vm/edid", timeout=3.0, attempts=1).get("data", {})
                vdev = NANO.rest("GET", "/api/vm/device/virtual", timeout=3.0, attempts=1).get("data", {})
                return {"ok": True, "active_host": NANO.active_host, "info": info, "mounted": mounted, "edid": edid.get("edid"), "virtual_devices": vdev}
            except Exception as exc:
                return {"ok": False, "error": redact(str(exc))}
        f_rest = ex.submit(_rest_probe)
        s_res = f_ssh.result()
        r_res = f_rest.result()

    if not s_res["ok"] and not r_res.get("ok"):
        return {
            "enabled": True,
            "online": False,
            "host": ssh_host,
            "label": label,
            "fqdn": primary_host,
            "error": s_res["stderr"] or r_res.get("error"),
            "rtt_ms": s_res["rtt_ms"],
        }

    sys_d: Dict[str, Any] = {}
    if s_res["ok"]:
        try:
            raw_lines = [l for l in s_res["stdout"].splitlines() if l.strip().startswith("{")]
            sys_d = json.loads(raw_lines[-1])
        except Exception:
            sys_d = {}

    hdmi = sys_d.get("hdmi") or {}
    mem_tot = float(sys_d.get("mem_total_mb") or 0)
    mem_avail = float(sys_d.get("mem_avail_mb") or 0)
    mem_used = round(max(0.0, mem_tot - mem_avail), 1)
    mounted = r_res.get("mounted") or {}

    wlan_ip = str((sys_d.get("wifi") or {}).get("wlan_ip") or "").strip()
    lan_net = hcfg.get_network_cidrs().get("lan_net")
    oob_isolated = True
    if wlan_ip and lan_net is not None:
        try:
            oob_isolated = ipaddress.IPv4Address(wlan_ip) not in lan_net
        except ValueError:
            oob_isolated = True

    active_fqdn = r_res.get("active_host") or primary_host
    web_url = str(nc.get("web_url") or (f"https://{active_fqdn}" if active_fqdn else ""))
    return {
        "enabled": True,
        "online": True,
        "host": s_res.get("host") or ssh_host,
        "label": label,
        "fqdn": active_fqdn,
        "web_url": web_url,
        "rtt_ms": s_res["rtt_ms"],
        "rest_ok": bool(r_res.get("ok")),
        "rest_error": r_res.get("error"),
        "app_version": (r_res.get("info") or {}).get("application"),
        "os_image": (r_res.get("info") or {}).get("image"),
        "kernel": sys_d.get("kernel"),
        "uptime_s": sys_d.get("uptime_s"),
        "loadavg": sys_d.get("loadavg"),
        "soc_temp_c": sys_d.get("soc_temp_c"),
        "mem": {
            "total_mb": mem_tot,
            "used_mb": mem_used,
            "avail_mb": mem_avail,
            "use_pct": round((mem_used / max(1.0, mem_tot)) * 100.0, 1) if mem_tot else None,
        },
        "hdmi": {
            **hdmi,
            "locked": bool(hdmi.get("width", 0) > 0 and hdmi.get("height", 0) > 0),
            "edid": r_res.get("edid"),
        },
        "storage": {
            "data_total_gb": sys_d.get("data_total_gb"),
            "data_free_gb": sys_d.get("data_free_gb"),
            "isos": sys_d.get("isos") or [],
            "mounted": mounted,
        },
        "virtual_devices": {
            **(r_res.get("virtual_devices") or {}),
            "usb_ncm_enabled": bool(sys_d.get("usb_ncm_enabled")),
        },
        "wifi": sys_d.get("wifi") or {},
        "tailscale_ip": sys_d.get("tailscale_ip"),
        "oob_reachability": sys_d.get("oob_reachability") or {},
        "security": {
            "iptables_input_policy": sys_d.get("iptables_input_policy"),
            "tls_not_after": sys_d.get("tls_not_after"),
            "oob_isolated": oob_isolated,
        },
        "listeners": _parse_listeners(sys_d.get("listeners_raw", ""), "nano"),
        "services": sys_d.get("services") or [],
    }


# ---------------------------------------------------------------------------
# Security / Performance / Reliability Scorer & Tuning Recommendations
# ---------------------------------------------------------------------------
def evaluate_posture(
    pve: Dict[str, Any],
    zima: Dict[str, Any],
    slate: Dict[str, Any],
    nano: Dict[str, Any],
    findings: List[Dict[str, Any]],
    net_sensor: Optional[Dict[str, Any]] = None,
    unifi_switch: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []
    recommendations: List[Dict[str, Any]] = []
    hv_cfg = _node_cfg("hypervisor")
    rt_cfg = _node_cfg("router")
    ap_cfg = _node_cfg("ap")
    kvm_cfg = _node_cfg("kvm")

    def add_check(cid: str, pillar: str, node: str, status: str, title: str, detail: str, weight: int = 10, tune: Optional[Dict[str, Any]] = None) -> None:
        checks.append({"id": cid, "pillar": pillar, "node": node, "status": status, "title": title, "detail": detail, "weight": weight, "tune": tune})
        if status in ("warn", "fail") and tune:
            recommendations.append({"id": cid, "pillar": pillar, "node": node, "severity": "HIGH" if status == "fail" else "MEDIUM", "title": title, "detail": detail, "tune": tune})

    # --- RELIABILITY (evaluate enabled nodes only so partial stacks score cleanly) ---
    node_specs = [
        ("pve", str(hv_cfg.get("label") or "Proxmox VE Host"), pve),
        ("zima", str(rt_cfg.get("label") or "OpenWrt Router"), zima),
        ("slate", str(ap_cfg.get("label") or "Wi-Fi AP"), slate),
        ("nano", str(kvm_cfg.get("label") or "NanoKVM-Pro OOB"), nano),
    ]
    enabled_specs = [(k, lbl, obj) for (k, lbl, obj) in node_specs if obj.get("enabled", True)]
    for key, label, obj in enabled_specs:
        add_check(
            f"rel_online_{key}", "reliability", key,
            "pass" if obj.get("online") else "fail",
            f"{label} Reachable",
            f"Online ({obj.get('rtt_ms')} ms RTT)" if obj.get("online") else f"UNREACHABLE: {obj.get('error', 'offline')}",
            weight=15,
        )

    def _tf(val_c: Any) -> str:
        try:
            if val_c is None:
                return "—"
            c = float(val_c)
            f = c * 9.0 / 5.0 + 32.0
            return f"{f:.0f}°F ({c:.1f}°C)"
        except (TypeError, ValueError):
            return str(val_c)

    if pve.get("online"):
        smart = pve.get("smart_ssd") or {}
        if smart.get("health") in ("PASSED", "FAILED"):
            wear = smart.get("wear_leveling_pct_remaining")
            model = smart.get("model") or "Storage Drive"
            add_check(
                "rel_ssd_smart", "reliability", "pve",
                "pass" if smart.get("health") == "PASSED" else "fail",
                f"{model} SMART",
                f"Health={smart.get('health')}, wear remaining={wear}%, temp={_tf(smart.get('temp_c'))}, TBW={smart.get('tbw_tb')} TB",
                weight=12,
            )
        fg = pve.get("flash_guards") or {}
        add_check(
            "rel_pve_flash", "reliability", "pve",
            "pass" if (fg.get("zero_swap") and fg.get("root_noatime") and fg.get("ssd_noatime")) else "warn",
            "Flash Wear Guardrails",
            f"0B swap={fg.get('zero_swap')}, root noatime={fg.get('root_noatime')}, data noatime={fg.get('ssd_noatime')}, fstrim={fg.get('fstrim_timer')}",
            weight=10,
        )
        pkg_t = (pve.get("cpu") or {}).get("package_temp_c")
        nic_t = pve.get("peak_nic_temp_c")
        if pkg_t is not None:
            st_t = "pass" if pkg_t < 72 else ("warn" if pkg_t < 85 else "fail")
            nic_note = f" (peak NIC die {_tf(nic_t)})" if nic_t is not None else ""
            add_check("rel_pve_cpu_temp", "reliability", "pve", st_t, "Hypervisor Thermal Headroom", f"CPU Package {_tf(pkg_t)}{nic_note}", weight=10)
        if nic_t is not None and nic_t >= 75:
            add_check("rel_nic_temp", "reliability", "pve", "warn" if nic_t < 85 else "fail", "PCIe NIC Die Thermal", f"Peak NIC temp {_tf(nic_t)} (verify airflow)", weight=8)
        vzd = pve.get("vzdump_backups") or []
        if vzd:
            newest_h = min(float(b.get("age_hours", 9999.0)) for b in vzd)
            timer_st = pve.get("auto_snapshots_timer") or "unknown"
            add_check(
                "rel_pve_backups", "reliability", "pve",
                "pass" if newest_h <= 216.0 else "warn",
                "Proxmox vzdump VM Backups",
                f"{len(vzd)} zstd archive(s), newest {newest_h:.1f}h ago (weekly timer: {timer_st})",
                weight=8,
            )
        mzb = pve.get("mzima_brain") or {}
        if mzb.get("present") and isinstance(mzb.get("watchdog"), dict):
            wd = mzb["watchdog"]
            wd_tot = int(wd.get("total") or 0)
            wd_pass = int(wd.get("passed") or 0)
            wd_fail = wd.get("failing") or []
            wd_age = float(wd.get("age_minutes") or 0.0)
            wd_ok = (wd_tot > 0 and not wd_fail and wd_age <= 30.0)
            restic_s = ""
            if isinstance(mzb.get("restic"), dict) and mzb["restic"].get("snapshot_count"):
                restic_s = f", Restic {mzb['restic']['snapshot_count']} snap ({mzb['restic'].get('latest_id')})"
            add_check(
                "rel_mzima_watchdog", "reliability", "pve",
                "pass" if wd_ok else ("warn" if not wd_fail else "fail"),
                "homelab-host Always-On Watchdog & Backups",
                f"Watchdog {wd_pass}/{wd_tot} ({wd_age:.0f}m ago{', failing: ' + ','.join(wd_fail) if wd_fail else ''}){restic_s}",
                weight=10,
            )

    if slate.get("online"):
        st_temp = slate.get("peak_temp_c")
        fan = slate.get("fan") or {}
        fan_target = (fan.get("config") or {}).get("temperature", 75)
        ap_lbl = str(ap_cfg.get("label") or "Wi-Fi AP")
        if st_temp is not None:
            if ap_cfg.get("has_pwm_fan", True) and st_temp >= 74 and fan.get("cur_state", 0) == 0:
                add_check(
                    "rel_slate_thermal", "reliability", "slate", "warn",
                    f"{ap_lbl} Thermal / Fan Curve Headroom",
                    f"Peak TSENS is {_tf(st_temp)} while PWM fan is idle (target={_tf(fan_target)}). Lowering target to 154°F (68°C) engages quiet active cooling.",
                    weight=10,
                    tune={"tool": "netops_slate_tune", "label": "Set AP Fan Target -> 154°F (Balanced)", "args": {"action": "fan_curve", "preset": "balanced"}},
                )
            else:
                add_check("rel_slate_thermal", "reliability", "slate", "pass" if st_temp < 78 else "warn", f"{ap_lbl} Thermals & Cooling", f"Peak TSENS {_tf(st_temp)}, PWM fan {fan.get('cur_state')}/{fan.get('max_state')} (target {_tf(fan_target)})", weight=10)
        nand_p = slate.get("nand_overlay_pct")
        if nand_p is not None:
            add_check("rel_slate_nand", "reliability", "slate", "pass" if nand_p < 40 else "warn", f"{ap_lbl} NAND /overlay Wear Margin", f"/overlay usage {nand_p}% (strict RAM-only telemetry guardrail)", weight=10)

    if nano.get("online"):
        hdmi = nano.get("hdmi") or {}
        wifi = nano.get("wifi") or {}
        sig = wifi.get("signal_dbm")
        add_check("rel_nano_hdmi", "reliability", "nano", "pass" if hdmi.get("locked") else "warn", "OOB KVM HDMI Video Lock", f"{hdmi.get('width')}x{hdmi.get('height')}@{hdmi.get('fps')}Hz ({hdmi.get('rx_status')})", weight=8)
        if sig is not None:
            add_check("rel_nano_wifi", "reliability", "nano", "pass" if sig >= -68 else "warn", "OOB KVM Wi-Fi Signal", f"{sig} dBm ({wifi.get('tx_bitrate')}, {wifi.get('power_save')})", weight=8)

    # --- SECURITY ---
    if enabled_specs and not any(obj.get("online") for _k, _l, obj in enabled_specs):
        add_check("sec_fleet_offline", "security", "fleet", "fail", "No Configured Homelab Nodes Reachable", f"Cannot verify firewall, SSH, DNS, or socket posture while all {len(enabled_specs)} enabled node(s) are offline.", weight=80)
    if pve.get("online"):
        sec = pve.get("security") or {}
        add_check("sec_pve_fw", "security", "pve", "pass" if ("running" in str(sec.get("pve_firewall_status")).lower() and sec.get("pve_firewall_policy_in") == "DROP") else "fail", "Proxmox Fail-Closed Firewall", f"Status={sec.get('pve_firewall_status')}, policy_in={sec.get('pve_firewall_policy_in')}", weight=14)
        add_check("sec_vmbr0_zero_ip", "security", "pve", "pass" if not sec.get("vmbr0_has_ip") else "warn", "Hypervisor WAN Bridge Isolation", "vmbr0 has 0 host IPs (strict L2 passthrough to router)" if not sec.get("vmbr0_has_ip") else "vmbr0 holds a host IP (normal if single-NIC Proxmox; isolate on dual-NIC router setups)", weight=12)
        add_check("sec_pve_ssh", "security", "pve", "pass" if sec.get("sshd_password_auth") == "no" else "fail", "Proxmox Key-Only SSH", f"PasswordAuthentication={sec.get('sshd_password_auth')}", weight=10)

    if zima.get("online"):
        fw = zima.get("firewall") or {}
        agh = zima.get("adguard") or {}
        strict_fw = (fw.get("input_policy") == "DROP" and fw.get("forward_policy") == "DROP")
        add_check("sec_zima_fw", "security", "zima", "pass" if strict_fw else "warn", "OpenWrt Stealth DROP Firewall", f"input={fw.get('input_policy')}, forward={fw.get('forward_policy')}, upstream-rfc1918-drop={fw.get('drop_upstream_rfc1918')}", weight=15)
        if (rt_cfg.get("adguard") or {}).get("enabled"):
            add_check("sec_zima_dns_guard", "security", "zima", "pass" if (agh.get("protection_enabled") and agh.get("filtering_enabled")) else "warn", "AdGuard Home DNS Protection & Filtering", f"AGH protection={agh.get('protection_enabled')}, block={agh.get('block_pct')}%, rogue-53 DNAT={fw.get('rogue_dns_dnat')}", weight=14)
        add_check("sec_zima_ssh", "security", "zima", "pass" if (zima.get("security") or {}).get("ssh_key_only") else "fail", "OpenWrt Key-Only Dropbear SSH", f"Key-only={(zima.get('security') or {}).get('ssh_key_only')}", weight=10)

    if slate.get("online"):
        ssec = slate.get("security") or {}
        ap_lbl = str(ap_cfg.get("label") or "Wi-Fi AP")
        add_check("sec_slate_iot", "security", "slate", "pass" if ssec.get("br_iot_zero_ip") else "fail", f"{ap_lbl} Zero-IP L2 IoT Bridge Isolation", "br-iot has zero L3 IP (pure L2 VLAN trunk)" if ssec.get("br_iot_zero_ip") else "WARNING: br-iot has an L3 IP!", weight=12)
        add_check("sec_slate_ssh", "security", "slate", "pass" if ssec.get("ssh_key_only") else "warn", f"{ap_lbl} Key-Only SSH", f"Key-only={ssec.get('ssh_key_only')}", weight=8)

    if nano.get("online"):
        nsec = nano.get("security") or {}
        add_check("sec_nano_oob", "security", "nano", "pass" if (nsec.get("iptables_input_policy") == "DROP" and nsec.get("oob_isolated")) else "warn", "OOB KVM Isolation & Firewall", f"iptables INPUT={nsec.get('iptables_input_policy')}, OOB-isolated={nsec.get('oob_isolated')}, TLS until {nsec.get('tls_not_after')}", weight=10)
        if (nano.get("virtual_devices") or {}).get("usb_ncm_enabled"):
            add_check("sec_nano_usb_ncm", "security", "nano", "warn", "NanoKVM USB-NCM Virtual NIC Active", "USB-NCM is enabled (/boot/usb.ncm). Disable when attached to a production hypervisor so only physical NICs appear.", weight=6, tune={"tool": "netops_nano_control", "label": "Disable USB-NCM on KVM", "args": {"action": "usb_ncm", "usb_ncm_action": "disable"}})

    # Unexpected listeners across enabled nodes
    if enabled_specs:
        unexpected = []
        for _k, _l, nobj in enabled_specs:
            for l in (nobj.get("listeners") or []):
                if not l.get("expected"):
                    unexpected.append(l)
        if unexpected:
            desc = ", ".join(f"{u['node']}:{u['port']} ({u['process'] or u['proto']})" for u in unexpected[:5])
            tune_obj = None
            for u in unexpected:
                if u["node"] == "zima" and "iperf3" in (u.get("process") or "").lower():
                    tune_obj = {"tool": "netops_zima_tune", "label": "Stop Stray iperf3 Listener on Router", "args": {"action": "stop_stray_process", "process": "iperf3"}}
                    break
            add_check("sec_unexpected_listeners", "security", "fleet", "warn", f"Unexpected Listening Port(s) ({len(unexpected)})", desc, weight=10, tune=tune_obj)
        else:
            add_check("sec_unexpected_listeners", "security", "fleet", "pass", "Baseline Listening Ports Clean", "All open sockets across enabled nodes match your configured baseline.", weight=10)

    # High-severity threat findings impact Security score
    if zima.get("online"):
        high_threats = [f for f in findings if f.get("severity") in ("CRITICAL", "HIGH")]
        med_threats = [f for f in findings if f.get("severity") == "MEDIUM"]
        if high_threats:
            add_check("sec_live_threats", "security", "inspect", "fail", f"Live High-Severity Traffic Anomalies ({len(high_threats)})", high_threats[0].get("summary", ""), weight=16)
        elif med_threats:
            add_check("sec_live_threats", "security", "inspect", "warn", f"Traffic Watch Items ({len(med_threats)})", med_threats[0].get("summary", ""), weight=10)
        else:
            add_check("sec_live_threats", "security", "inspect", "pass", "Live Flow & DNS Threat Posture Clean", "Zero critical or high-severity flow/DNS anomalies detected.", weight=12)

    # --- PERFORMANCE ---
    if pve.get("online"):
        sec = pve.get("security") or {}
        if _pve_nic_sensors() or any("r8169" in (n.get("driver") or "") for n in (pve.get("nics") or [])):
            add_check("perf_pcie_aspm", "performance", "pve", "pass" if sec.get("pcie_aspm_off") else "warn", "PCIe ASPM Disabled (NIC Stability)", f"pcie_aspm=off verified={sec.get('pcie_aspm_off')}, qdisc={(sec.get('sysctls') or {}).get('net.core.default_qdisc')}", weight=14)
        nics_by_name = {n["iface"]: n for n in (pve.get("nics") or [])}
        cfg_fast = list(hv_cfg.get("fast_nic_ifaces") or [])
        if cfg_fast:
            fast_ports = [n for k in cfg_fast if (n := nics_by_name.get(k)) and n.get("operstate") == "up"]
            bad_speed = [n["iface"] for n in fast_ports if int(n.get("speed_mbps") or 0) < 2500]
            if fast_ports:
                add_check(
                    "perf_25gbe_links", "performance", "pve",
                    "pass" if not bad_speed else "warn",
                    "Multi-Gig Wired Backbone Links",
                    f"All {len(fast_ports)} active high-speed port(s) at >=2.5GbE" if not bad_speed else f"Degraded speed on: {', '.join(bad_speed)}",
                    weight=16,
                )
        tx_errs = sum(int(n.get("tx_errors") or 0) + int(n.get("rx_errors") or 0) for n in (pve.get("nics") or []))
        add_check("perf_nic_errors", "performance", "pve", "pass" if tx_errs < 50 else "warn", "Physical NIC Hardware Error Counters", f"Cumulative rx/tx errors across {len(pve.get('nics') or [])} interfaces: {tx_errs}", weight=10)

    if zima.get("online"):
        agh = zima.get("adguard") or {}
        ct = zima.get("conntrack") or {}
        fw = zima.get("firewall") or {}
        avg_dns = agh.get("avg_processing_ms")
        if avg_dns is not None:
            add_check("perf_dns_latency", "performance", "zima", "pass" if avg_dns < 25 else "warn", "AdGuard Home DNS Latency", f"24h avg {avg_dns} ms", weight=12)
        add_check("perf_conntrack", "performance", "zima", "pass" if ct.get("use_pct", 0) < 50 else "warn", "Conntrack Table Headroom", f"{ct.get('count')} / {ct.get('max')} active flows ({ct.get('use_pct')}%)", weight=10)
        fo = fw.get("flow_offloading")
        add_check(
            "perf_flow_offload", "performance", "zima", "pass",
            "OpenWrt L3 Forwarding Visibility",
            f"flow_offloading={'ON (kernel fastpath)' if fo else 'OFF (100% full packet/conntrack visibility)'}",
            weight=10,
        )

    if slate.get("online"):
        ecm = slate.get("nss_ecm") or {}
        radios = slate.get("radios") or []
        has_eht160 = any("160" in (r.get("width") or "") for r in radios)
        if radios:
            add_check("perf_wifi7_mlo", "performance", "slate", "pass" if has_eht160 else "warn", "Wi-Fi Wide Channel / EHT160", "160 MHz channel active" if has_eht160 else "160 MHz channel width not active", weight=14)
        if ecm.get("modules"):
            add_check("perf_slate_ecm", "performance", "slate", "pass" if ecm.get("active") else "warn", "Hardware Packet Acceleration (NSS/ECM)", f"ECM active={ecm.get('active')} ({(ecm.get('connections') or {}).get('total', 0)} accelerated flows)", weight=10)

    if nano.get("online"):
        ps = str((nano.get("wifi") or {}).get("power_save") or "").lower()
        if ps:
            add_check("perf_nano_ps", "performance", "nano", "pass" if "off" in ps else "warn", "OOB KVM Wi-Fi Power-Save Disabled", f"{ps} (keeps OOB ping responsive)", weight=8)

    # --- DEEP NETWORK ANALYTICS SENSOR (Passive SPAN, Zeek/JA4+, PCAP Ring, IOCs, mitmproxy) ---
    if isinstance(net_sensor, dict) and net_sensor.get("enabled"):
        ns_lbl = str(net_sensor.get("label") or "Deep Analytics Sensor")
        if not net_sensor.get("online"):
            add_check(
                "rel_sensor_online", "reliability", "sensor", "fail",
                f"{ns_lbl} Reachable",
                f"UNREACHABLE: {net_sensor.get('error') or 'offline'}",
                weight=12,
            )
        else:
            ns_sum = net_sensor.get("summary") or {}
            svcs_up = int(ns_sum.get("services_up") or 0)
            svcs_tot = int(ns_sum.get("services_total") or 8)
            svcs_map = net_sensor.get("services") or {}
            down_svcs = [k for k, v in svcs_map.items() if k != "net-mitmproxy" and v != "active"]
            add_check(
                "rel_sensor_online", "reliability", "sensor",
                "pass" if svcs_up >= svcs_tot else ("warn" if svcs_up >= max(1, svcs_tot - 1) else "fail"),
                f"{ns_lbl} Core Pipeline ({svcs_up}/{svcs_tot})",
                f"Online ({net_sensor.get('rtt_ms')} ms) · all {svcs_tot} capture/DPI/lake services active" if not down_svcs else f"Degraded services: {', '.join(down_svcs)}",
                weight=12,
                tune={"tool": "netops_sensor_control", "label": f"Restart {down_svcs[0]}", "args": {"action": "service_action", "service": down_svcs[0], "op": "restart"}} if down_svcs else None,
            )
            drops = int(ns_sum.get("rx_dropped") or 0)
            rx_pkts = int(ns_sum.get("rx_packets") or 0)
            add_check(
                "rel_sensor_span", "reliability", "sensor",
                "pass" if (rx_pkts > 0 and drops == 0) else "warn",
                "Passive SPAN Zero-Drop Capture",
                f"{rx_pkts:,} packets captured ({ns_sum.get('eth1_pps', 0)} pps / {ns_sum.get('eth1_mbps', 0)} Mbps), {drops} drops" if rx_pkts > 0 else "0 SPAN packets observed — verify Proxmox tc act_mirred mirror",
                weight=10,
                tune={"tool": "netops_sensor_control", "label": "Re-Apply PVE SPAN Mirror", "args": {"action": "span_reapply"}} if (rx_pkts == 0 or drops > 0) else None,
            )
            ssd_free = float(ns_sum.get("ssd_free_gb") or 0.0)
            pcap_gb = float(ns_sum.get("pcap_gb") or 0.0)
            pcap_cap = float(ns_sum.get("pcap_cap_gb") or 80.0)
            add_check(
                "rel_sensor_storage", "reliability", "sensor",
                "pass" if (ssd_free >= 100.0 and pcap_gb <= pcap_cap * 1.15) else "warn",
                "Rolling Time-Machine PCAP & SSD Headroom",
                f"PCAP ring {pcap_gb:.1f}/{pcap_cap:.0f} GB ({ns_sum.get('pcap_retention_hours', 0)}h, {ns_sum.get('pcap_files', 0)} slices) · SSD {ssd_free:.1f} GB free",
                weight=8,
            )
            ioc_hits = int(ns_sum.get("ioc_hits_count") or 0)
            base_inf = net_sensor.get("baseline") or {}
            add_check(
                "sec_sensor_ioc", "security", "sensor",
                "fail" if ioc_hits > 0 else "pass",
                "Threat Intel IOC Feeds (Feodo + Spamhaus DROP)",
                f"ACTIVE IOC MATCH: {ioc_hits} flow(s) hit known C2/DROP feeds!" if ioc_hits > 0 else f"0 IOC hits across {base_inf.get('ioc_cidrs', 0)} DROP CIDRs + {base_inf.get('ioc_ips', 0)} Feodo IPs",
                weight=14,
            )
            if ns_sum.get("mitmproxy_active"):
                add_check(
                    "sec_sensor_mitmproxy", "security", "sensor", "warn",
                    "On-Demand mitmproxy TLS Lab Running",
                    "net-mitmproxy (:8080 proxy / :8081 UI) is active. Stop it when finished inspecting HTTPS bodies.",
                    weight=8,
                    tune={"tool": "netops_sensor_control", "label": "Stop mitmproxy TLS Lab", "args": {"action": "mitmproxy_stop"}},
                )

    # --- UBIQUITI UNIFI SWITCH & CABLE MODEM (when configured) ---
    if unifi_switch and unifi_switch.get("enabled"):
        us_sw = unifi_switch.get("switch") or {}
        us_sm = unifi_switch.get("summary") or {}
        us_lbl = str(us_sw.get("name") or unifi_switch.get("label") or "UniFi Switch")
        add_check(
            "rel_unifi_online", "reliability", "unifi",
            "pass" if unifi_switch.get("online") else "fail",
            f"{us_lbl} Reachable",
            f"Connected v{us_sw.get('version') or '?'} ({us_sw.get('ip')}) · {us_sm.get('ports_up', 0)}/{us_sm.get('ports_total', 0)} ports UP ({unifi_switch.get('rtt_ms')} ms)"
            if unifi_switch.get("online")
            else f"UNREACHABLE: {unifi_switch.get('error') or 'controller/switch offline'}",
            weight=12,
        )
        if unifi_switch.get("online"):
            tot_err = int(us_sm.get("total_errors") or 0) + int(us_sm.get("total_dropped") or 0)
            add_check(
                "perf_unifi_errors", "performance", "unifi",
                "pass" if tot_err == 0 else "warn",
                f"{us_lbl} Port Errors & 2.5GbE Links",
                f"{us_sm.get('ports_up', 0)} active port(s) @ up to {us_sm.get('max_speed_mbps', 0)}M · {us_sm.get('total_errors', 0)} errors / {us_sm.get('total_dropped', 0)} drops",
                weight=10,
            )
            auto_up = bool((unifi_switch.get("site_settings") or {}).get("auto_upgrade", False))
            add_check(
                "rel_unifi_auto_upgrade", "reliability", "unifi",
                "warn" if auto_up else "pass",
                "UniFi Switch Auto-Upgrade Guard",
                "Auto-upgrade is ON — disable so WAN/modem switch never reboots unexpectedly at night." if auto_up else "Auto-upgrade OFF (manual maintenance window only)",
                weight=6,
                tune={"tool": "netops_unifi_control", "label": "Disable Auto-Upgrade", "args": {"action": "set_auto_upgrade", "enabled": False}} if auto_up else None,
            )
        cm = unifi_switch.get("cable_modem") or {}
        if cm.get("enabled"):
            if cm.get("online"):
                ds = cm.get("downstream") or {}
                us_rf = cm.get("upstream") or {}
                uncorr = int(ds.get("uncorrectables") or 0)
                add_check(
                    "rel_modem_rf_ds", "reliability", "unifi",
                    "pass" if uncorr == 0 else "warn",
                    f"{cm.get('label') or 'Cable Modem'} Downstream RF",
                    f"{cm.get('link_speed') or '?'} {cm.get('link_duplex') or ''} · {ds.get('channels', 0)}ch SNR {ds.get('snr_min_db')}–{ds.get('snr_max_db')} dB · {uncorr} uncorrectables",
                    weight=8,
                )
                us_warn = bool(us_rf.get("tx_power_warn"))
                add_check(
                    "perf_modem_rf_us", "performance", "unifi",
                    "warn" if us_warn else "pass",
                    f"{cm.get('label') or 'Cable Modem'} Upstream TX Power",
                    f"{us_rf.get('channels', 0)}ch @ {us_rf.get('power_max_dbmv')} dBmV"
                    + (" (high >=50.5 dBmV — check/remove unused coax splitters)" if us_warn else " (healthy DOCSIS return range)"),
                    weight=8,
                )
            else:
                add_check(
                    "rel_modem_online", "reliability", "unifi", "warn",
                    f"{cm.get('label') or 'Cable Modem'} Diagnostics",
                    f"Modem telemetry at {cm.get('ip')} did not respond.",
                    weight=6,
                )

    # Calculate 0-100 scores per pillar (None if no checks exist for that pillar when hardware is unconfigured)
    scores: Dict[str, Any] = {}
    for pillar in ("security", "performance", "reliability"):
        p_checks = [c for c in checks if c["pillar"] == pillar]
        if not p_checks:
            scores[pillar] = {"score": None, "pass": 0, "warn": 0, "fail": 0, "total": 0}
            continue
        tot_w = sum(c["weight"] for c in p_checks) or 1
        earned = sum(c["weight"] * (1.0 if c["status"] == "pass" else (0.55 if c["status"] == "warn" else 0.0)) for c in p_checks)
        scores[pillar] = {
            "score": round((earned / tot_w) * 100),
            "pass": sum(1 for c in p_checks if c["status"] == "pass"),
            "warn": sum(1 for c in p_checks if c["status"] == "warn"),
            "fail": sum(1 for c in p_checks if c["status"] == "fail"),
            "total": len(p_checks),
        }

    return {"scores": scores, "checks": checks, "recommendations": recommendations}


# ---------------------------------------------------------------------------
# Unified Connected Devices & Running Services Aggregators
# ---------------------------------------------------------------------------
def build_connected_devices(zima: Dict[str, Any], slate: Dict[str, Any], flows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_ip: Dict[str, Dict[str, Any]] = {}
    mac_to_ip: Dict[str, str] = {}
    known_devices = _known_devices()
    nets = hcfg.get_network_cidrs()
    lan_net = nets["lan_net"]
    iot_net = nets["iot_net"]
    up_net = nets["upstream_net"]
    iot_lbl = nets["iot_vlan_label"] or "IoT VLAN"
    stack_lan_lbl = f"{hcfg.load_config()['stack'].get('name') or 'Homelab'} LAN"

    def _ip_in(ip_s: str, net: Optional[ipaddress.IPv4Network]) -> bool:
        if net is None:
            return False
        try:
            return ipaddress.IPv4Address(ip_s) in net
        except ValueError:
            return False

    def _vlan_for(ip_s: str) -> str:
        if _ip_in(ip_s, iot_net):
            return iot_lbl
        if _ip_in(ip_s, up_net):
            return "WAN Upstream"
        return stack_lan_lbl

    # Seed from DHCP leases
    for l in (zima.get("dhcp_leases") or []):
        ip = l["ip"]
        mac = l["mac"].lower()
        mac_to_ip[mac] = ip
        known = known_devices.get(ip, {})
        is_iot = _ip_in(ip, iot_net)
        by_ip[ip] = {
            "ip": ip,
            "name": known.get("name") or l.get("hostname") or ip,
            "role": known.get("role") or (iot_lbl if is_iot else "LAN Client"),
            "mac": mac,
            "vlan": _vlan_for(ip),
            "medium": known.get("medium") or "LAN",
            "state": "DHCP",
            "wifi": None,
            "active_flows": 0,
            "tx_bytes": 0,
            "rx_bytes": 0,
        }

    # Merge ARP table on LAN / IoT / Upstream gateway
    for a in (zima.get("arp") or []):
        ip = a["ip"]
        if not (_ip_in(ip, lan_net) or _ip_in(ip, iot_net) or ip in known_devices):
            continue
        mac = a.get("mac", "").lower()
        if mac:
            mac_to_ip.setdefault(mac, ip)
        if ip not in by_ip:
            known = known_devices.get(ip, {})
            by_ip[ip] = {
                "ip": ip,
                "name": known.get("name") or ip,
                "role": known.get("role") or ("Upstream Gateway" if _ip_in(ip, up_net) else "LAN Host"),
                "mac": mac,
                "vlan": _vlan_for(ip),
                "medium": known.get("medium") or "Wired",
                "state": a.get("state", ""),
                "wifi": None,
                "active_flows": 0,
                "tx_bytes": 0,
                "rx_bytes": 0,
            }
        else:
            by_ip[ip]["state"] = a.get("state", by_ip[ip]["state"])

    # Attach Wi-Fi AP station telemetry
    for st in (slate.get("stations") or []):
        mld = st.get("mld_mac") or st.get("link_mac")
        ip = mac_to_ip.get(mld) or mac_to_ip.get(st.get("link_mac", ""))
        if ip and ip in by_ip:
            dev = by_ip[ip]
            dev["medium"] = "Wi-Fi 7 MLO" if st.get("mlo") else f"Wi-Fi ({st.get('band')})"
            if not dev["wifi"] or "5 GHz" in st.get("band", ""):
                dev["wifi"] = {
                    "band": st.get("band"),
                    "tx_rate": st.get("tx_rate"),
                    "rx_rate": st.get("rx_rate"),
                    "rssi_dbm": st.get("rssi_dbm"),
                    "snr": st.get("snr"),
                    "mlo": st.get("mlo"),
                    "wpa3_sae": st.get("wpa3_sae"),
                }

    # Aggregate active flow counts & bytes
    for fl in flows:
        sip = fl.get("src_ip")
        if sip in by_ip:
            by_ip[sip]["active_flows"] += 1
            by_ip[sip]["tx_bytes"] += int(fl.get("bytes_out") or 0)
            by_ip[sip]["rx_bytes"] += int(fl.get("bytes_in") or 0)

    out = list(by_ip.values())
    out.sort(key=lambda d: (0 if _ip_in(d["ip"], lan_net) else (1 if _ip_in(d["ip"], iot_net) else 2), tuple(int(x) for x in d["ip"].split(".")) if d["ip"].count(".") == 3 else (999,)))
    return out


# ---------------------------------------------------------------------------
# Safe Reversible Tuning & Control Actions
# ---------------------------------------------------------------------------
def control_adguard(action: str, **kwargs: Any) -> Dict[str, Any]:
    if action == "set_protection":
        enabled = bool(kwargs.get("enabled", True))
        try:
            ADGUARD.request("POST", "/control/protection", {"enabled": enabled})
        except Exception:
            ADGUARD.request("POST", "/control/dns_config", {"protection_enabled": enabled})
        return {"ok": True, "action": action, "protection_enabled": enabled}
    if action == "set_filtering":
        enabled = bool(kwargs.get("enabled", True))
        filt = ADGUARD.request("GET", "/control/filtering/status")
        ADGUARD.request("POST", "/control/filtering/config", {"enabled": enabled, "interval": int(filt.get("interval") or 24)})
        return {"ok": True, "action": action, "filtering_enabled": enabled}
    if action == "flush_cache":
        ADGUARD.request("POST", "/control/cache_clear", {})
        return {"ok": True, "action": action, "message": "AdGuard Home DNS cache cleared"}
    if action == "add_block_domain":
        domain = str(kwargs.get("domain") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,252}", domain):
            return {"ok": False, "error": "Invalid domain name"}
        filt = ADGUARD.request("GET", "/control/filtering/status")
        rules = list(filt.get("user_rules") or [])
        rule = f"||{domain}^"
        if rule not in rules:
            rules.append(rule)
        ADGUARD.request("POST", "/control/filtering/set_rules", {"rules": rules})
        return {"ok": True, "action": action, "rule": rule, "total_user_rules": len(rules)}
    if action == "remove_block_domain":
        domain = str(kwargs.get("domain") or "").strip().lower()
        filt = ADGUARD.request("GET", "/control/filtering/status")
        rules = [r for r in (filt.get("user_rules") or []) if r.strip() not in (domain, f"||{domain}^")]
        ADGUARD.request("POST", "/control/filtering/set_rules", {"rules": rules})
        return {"ok": True, "action": action, "removed": domain, "total_user_rules": len(rules)}
    if action == "add_allow_domain":
        domain = str(kwargs.get("domain") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,252}", domain):
            return {"ok": False, "error": "Invalid domain name"}
        filt = ADGUARD.request("GET", "/control/filtering/status")
        rules = list(filt.get("user_rules") or [])
        rule = f"@@||{domain}^"
        if rule not in rules:
            rules.append(rule)
        ADGUARD.request("POST", "/control/filtering/set_rules", {"rules": rules})
        return {"ok": True, "action": action, "rule": rule, "total_user_rules": len(rules)}
    if action == "remove_user_rule":
        target = str(kwargs.get("rule") or "").strip()
        if not target:
            return {"ok": False, "error": "Missing rule string"}
        filt = ADGUARD.request("GET", "/control/filtering/status")
        rules = [r for r in (filt.get("user_rules") or []) if r.strip() != target]
        ADGUARD.request("POST", "/control/filtering/set_rules", {"rules": rules})
        return {"ok": True, "action": action, "removed": target, "total_user_rules": len(rules)}
    if action == "set_dnssec":
        enabled = bool(kwargs.get("enabled", True))
        ADGUARD.request("POST", "/control/dns_config", {"dnssec_enabled": enabled})
        return {"ok": True, "action": action, "dnssec_enabled": enabled}
    if action == "set_safebrowsing":
        enabled = bool(kwargs.get("enabled", True))
        ADGUARD.request("POST", "/control/safebrowsing/enable" if enabled else "/control/safebrowsing/disable", {})
        return {"ok": True, "action": action, "safebrowsing_enabled": enabled}
    if action == "set_parental":
        enabled = bool(kwargs.get("enabled", False))
        ADGUARD.request("POST", "/control/parental/enable" if enabled else "/control/parental/disable", {})
        return {"ok": True, "action": action, "parental_enabled": enabled}
    if action == "set_safesearch":
        enabled = bool(kwargs.get("enabled", False))
        cur = ADGUARD.request("GET", "/control/safesearch/status") or {}
        payload = {
            "enabled": enabled,
            "bing": bool(cur.get("bing", True)),
            "duckduckgo": bool(cur.get("duckduckgo", True)),
            "ecosia": bool(cur.get("ecosia", True)),
            "google": bool(cur.get("google", True)),
            "pixabay": bool(cur.get("pixabay", True)),
            "yandex": bool(cur.get("yandex", True)),
            "youtube": bool(cur.get("youtube", True)),
        }
        ADGUARD.request("PUT", "/control/safesearch/settings", payload)
        return {"ok": True, "action": action, "safesearch_enabled": enabled}
    if action == "toggle_filter":
        url = str(kwargs.get("url") or "").strip()
        name = str(kwargs.get("name") or "").strip()
        enabled = bool(kwargs.get("enabled", True))
        if not url.startswith(("https://", "http://")):
            return {"ok": False, "error": "Invalid filter list URL"}
        ADGUARD.request("POST", "/control/filtering/set_url", {"url": url, "data": {"name": name or url, "url": url, "enabled": enabled}, "whitelist": False})
        return {"ok": True, "action": action, "name": name, "enabled": enabled}
    if action == "refresh_filters":
        ADGUARD.request("POST", "/control/filtering/refresh", {"whitelist": False}, timeout=25.0)
        return {"ok": True, "action": action, "message": "AdGuard blocklists refreshed"}
    if action == "add_rewrite":
        domain = str(kwargs.get("domain") or "").strip().lower()
        answer = str(kwargs.get("answer") or "").strip()
        if not re.fullmatch(r"[a-z0-9*][a-z0-9.*-]{1,252}", domain):
            return {"ok": False, "error": "Invalid rewrite domain"}
        if not re.fullmatch(r"[A-Za-z0-9.:_-]{1,253}", answer):
            return {"ok": False, "error": "Invalid rewrite answer"}
        ADGUARD.request("POST", "/control/rewrite/add", {"domain": domain, "answer": answer})
        return {"ok": True, "action": action, "domain": domain, "answer": answer}
    if action == "delete_rewrite":
        domain = str(kwargs.get("domain") or "").strip().lower()
        answer = str(kwargs.get("answer") or "").strip()
        if not domain or not answer:
            return {"ok": False, "error": "Missing domain or answer"}
        ADGUARD.request("POST", "/control/rewrite/delete", {"domain": domain, "answer": answer})
        return {"ok": True, "action": action, "deleted": domain}
    if action == "querylog":
        limit = max(10, min(500, int(kwargs.get("limit") or 100)))
        search = str(kwargs.get("search") or "").strip()
        qs = f"/control/querylog?limit={limit}"
        if search:
            import urllib.parse
            qs += "&search=" + urllib.parse.quote(search)
        if kwargs.get("blocked_only"):
            qs += "&response_status=filtered"
        data = ADGUARD.request("GET", qs)
        rows = []
        for q in (data.get("data") or []):
            qinfo = q.get("question") or {}
            rows.append({
                "time": q.get("time"),
                "client": q.get("client"),
                "domain": str(qinfo.get("name") or "").rstrip("."),
                "qtype": qinfo.get("type"),
                "reason": q.get("reason"),
                "blocked": str(q.get("reason") or "").startswith("Filtered"),
                "elapsed_ms": q.get("elapsedMs"),
                "answers": [a.get("value") for a in (q.get("answer") or [])[:5]],
            })
        return {"ok": True, "count": len(rows), "queries": rows}
    return {"ok": False, "error": f"Unknown AdGuard action: {action}"}


def tune_zima(action: str, **kwargs: Any) -> Dict[str, Any]:
    rt_cfg = _node_cfg("router")
    hv_cfg = _node_cfg("hypervisor")
    rt_host = str(rt_cfg.get("ssh_host") or "router")
    rt_fb = list(rt_cfg.get("ssh_fallbacks") or [])
    hv_host = str(hv_cfg.get("ssh_host") or "pve")
    hv_fb = list(hv_cfg.get("ssh_fallbacks") or [])
    default_vmid = int(hv_cfg.get("router_vmid") or 100)

    if action == "set_flow_offloading":
        if "enabled" not in kwargs or kwargs["enabled"] is None:
            return {"ok": False, "error": "Explicit boolean 'enabled' is required."}
        val = "1" if bool(kwargs["enabled"]) else "0"
        script = f"""
OLD=$(uci -q get firewall.@defaults[0].flow_offloading || echo 0)
uci set firewall.@defaults[0].flow_offloading='{val}'
uci commit firewall
if ! /etc/init.d/firewall reload; then
  uci set firewall.@defaults[0].flow_offloading="$OLD"
  uci commit firewall
  /etc/init.d/firewall reload || true
  echo "REVERTED_TO=$OLD"
  exit 1
fi
uci get firewall.@defaults[0].flow_offloading
"""
        r = ssh_exec(rt_host, script, timeout=15.0, fallbacks=rt_fb)
        return {"ok": r["ok"], "action": action, "flow_offloading": val == "1", "output": r["stdout"].strip(), "error": r["stderr"]}

    if action == "stop_stray_process":
        proc = str(kwargs.get("process") or "").strip()
        # Strict allowlist of non-critical stray processes safe to terminate
        if proc not in ("iperf3", "tcpdump"):
            return {"ok": False, "error": f"Process '{proc}' is not in the safe stop allowlist (iperf3, tcpdump)."}
        r = ssh_exec(rt_host, f"killall {proc} 2>/dev/null || true; sleep 0.3; pgrep -a {proc} || echo stopped", timeout=8.0, fallbacks=rt_fb)
        return {"ok": r["ok"], "action": action, "process": proc, "output": r["stdout"].strip(), "error": r["stderr"]}

    if action == "block_ip_temp":
        if not bool(kwargs.get("confirm", False)):
            return {"ok": False, "error": "Adding a live firewall block requires confirm=true."}
        ip_s = str(kwargs.get("ip") or "").strip()
        mins = max(1, min(1440, int(kwargs.get("minutes") or 60)))
        try:
            ip_obj = ipaddress.IPv4Address(ip_s)
        except ValueError:
            return {"ok": False, "error": f"Invalid IPv4 address: {redact(ip_s)}"}
        cgnat_net = ipaddress.IPv4Network("100.64.0.0/10")
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_multicast
            or ip_obj.is_link_local
            or ip_obj.is_reserved
            or ip_obj in cgnat_net
        ):
            return {"ok": False, "error": "Refusing to block private, loopback, multicast, reserved, or Tailscale CGNAT IP."}
        clean_ip = str(ip_obj)
        script = f"""
nft add table inet homelab_guard 2>/dev/null || true
nft 'add set inet homelab_guard temp_block {{ type ipv4_addr; flags timeout; }}' 2>/dev/null || true
nft 'add chain inet homelab_guard forward {{ type filter hook forward priority -5; policy accept; }}' 2>/dev/null || true
nft list chain inet homelab_guard forward | grep -q 'ip daddr @temp_block' || nft add rule inet homelab_guard forward ip daddr @temp_block counter drop
nft list chain inet homelab_guard forward | grep -q 'ip saddr @temp_block' || nft add rule inet homelab_guard forward ip saddr @temp_block counter drop
nft add element inet homelab_guard temp_block '{{ {clean_ip} timeout {mins}m }}'
nft list set inet homelab_guard temp_block
"""
        r = ssh_exec(rt_host, script, timeout=10.0, fallbacks=rt_fb)
        return {"ok": r["ok"], "action": action, "ip": clean_ip, "minutes": mins, "output": r["stdout"].strip(), "error": r["stderr"]}

    if action == "unblock_ip":
        ip_s = str(kwargs.get("ip") or "").strip()
        try:
            ip_obj = ipaddress.IPv4Address(ip_s)
        except ValueError:
            return {"ok": False, "error": f"Invalid IPv4 address: {redact(ip_s)}"}
        clean_ip = str(ip_obj)
        r = ssh_exec(rt_host, f"nft delete element inet homelab_guard temp_block '{{ {clean_ip} }}' 2>/dev/null || true; nft list set inet homelab_guard temp_block 2>/dev/null || echo empty", timeout=8.0, fallbacks=rt_fb)
        return {"ok": r["ok"], "action": action, "ip": clean_ip, "output": r["stdout"].strip()}

    if action == "list_temp_blocks":
        r = ssh_exec(rt_host, "nft list set inet homelab_guard temp_block 2>/dev/null || echo none", timeout=8.0, fallbacks=rt_fb)
        return {"ok": r["ok"], "output": r["stdout"].strip()}

    if action == "pve_fstrim":
        mount = str(hv_cfg.get("fstrim_mount") or "/").strip()
        if not re.fullmatch(r"/[A-Za-z0-9._/-]{0,120}", mount) or ".." in mount:
            return {"ok": False, "error": f"Invalid fstrim mount path: {mount}"}
        r = ssh_exec(hv_host, f"fstrim -v {shlex.quote(mount)}", timeout=25.0, shell="bash", fallbacks=hv_fb)
        return {"ok": r["ok"], "action": action, "mount": mount, "output": r["stdout"].strip(), "error": r["stderr"]}

    if action == "pve_nic_ethtool":
        iface = str(kwargs.get("iface") or "nic0").strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,20}", iface):
            return {"ok": False, "error": "Invalid network interface name"}
        q_if = shlex.quote(iface)
        r = ssh_exec(hv_host, f"ethtool {q_if}; echo '---EEE---'; ethtool --show-eee {q_if} 2>/dev/null; echo '---COALESCE---'; ethtool -c {q_if} 2>/dev/null", timeout=8.0, shell="bash", fallbacks=hv_fb)
        return {"ok": r["ok"], "iface": iface, "output": r["stdout"].strip(), "error": r["stderr"]}

    if action == "pve_vm_snapshot":
        vmid = int(kwargs.get("vmid") or default_vmid)
        if vmid < 100 or vmid > 999999999:
            return {"ok": False, "error": "vmid must be between 100 and 999999999"}
        guest_type = str(kwargs.get("guest_type") or "qemu").lower().strip()
        if guest_type not in ("qemu", "lxc"):
            return {"ok": False, "error": "guest_type must be 'qemu' or 'lxc'"}
        raw_name = str(kwargs.get("name") or f"snap_{int(time.time())}").strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", raw_name):
            return {"ok": False, "error": "Snapshot name must match ^[A-Za-z][A-Za-z0-9_-]{0,31}$"}
        cli = "pct" if guest_type == "lxc" else "qm"
        r = ssh_exec(hv_host, f"{cli} snapshot {vmid} {raw_name} --description 'Homelab snapshot'", timeout=30.0, shell="bash", fallbacks=hv_fb)
        return {"ok": r["ok"], "vmid": vmid, "guest_type": guest_type, "snapshot": raw_name, "output": r["stdout"].strip(), "error": r["stderr"]}

    if action == "pve_vzdump":
        vmid = int(kwargs.get("vmid") or default_vmid)
        if vmid < 100 or vmid > 999999999:
            return {"ok": False, "error": "vmid must be between 100 and 999999999"}
        storage = str(kwargs.get("storage") or "data-ssd").strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", storage):
            return {"ok": False, "error": "Invalid storage pool name"}
        cmd = f"vzdump {vmid} --mode snapshot --compress zstd --storage {shlex.quote(storage)} --prune-backups keep-last=3"
        r = ssh_exec(hv_host, cmd, timeout=180.0, shell="bash", fallbacks=hv_fb)
        return {"ok": r["ok"], "vmid": vmid, "storage": storage, "output": r["stdout"].strip()[-3000:], "error": r["stderr"].strip()[-1000:]}

    if action == "pve_vm_action":
        vmid = int(kwargs.get("vmid") or default_vmid)
        if vmid < 100 or vmid > 999999999:
            return {"ok": False, "error": "vmid must be between 100 and 999999999"}
        guest_type = str(kwargs.get("guest_type") or "qemu").lower().strip()
        if guest_type not in ("qemu", "lxc"):
            return {"ok": False, "error": "guest_type must be 'qemu' or 'lxc'"}
        op = str(kwargs.get("op") or "status").strip()
        confirm = bool(kwargs.get("confirm", False))
        if op not in ("status", "start", "shutdown", "reboot"):
            return {"ok": False, "error": "op must be status, start, shutdown, or reboot"}
        if op in ("shutdown", "reboot") and not confirm:
            return {"ok": False, "error": f"Refusing to {op} {guest_type} {vmid} without confirm=true."}
        cli = "pct" if guest_type == "lxc" else "qm"
        r = ssh_exec(hv_host, f"{cli} {op} {vmid}", timeout=20.0, shell="bash", fallbacks=hv_fb)
        return {"ok": r["ok"], "vmid": vmid, "guest_type": guest_type, "op": op, "output": r["stdout"].strip(), "error": r["stderr"]}

    if action == "run_bench_audit":
        mode = str(kwargs.get("mode") or "security").strip()
        if mode not in ("quick", "security"):
            return {"ok": False, "error": "Dashboard audit supports 'quick' or 'security' mode."}
        raw_bench = str((hcfg.load_config().get("stack") or {}).get("bench_script_path") or "").strip()
        if not raw_bench:
            return {"ok": False, "error": "No custom bench_script_path configured in ~/.config/homelab/config.json (stack.bench_script_path)."}
        bench_path = hcfg.expand_path(raw_bench)
        if not bench_path.exists():
            return {"ok": False, "error": f"Bench script not found at {bench_path}"}
        proc = subprocess.run(
            [sys.executable, str(bench_path), "--mode", mode],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            **_subproc_kw(),
        )
        return {"ok": proc.returncode == 0, "mode": mode, "output": redact(proc.stdout[-8000:]), "stderr": redact(proc.stderr[-2000:])}

    return {"ok": False, "error": f"Unknown router/hypervisor tune action: {action}"}


def tune_slate(action: str, **kwargs: Any) -> Dict[str, Any]:
    ap_cfg = _node_cfg("ap")
    ap_host = str(ap_cfg.get("ssh_host") or "ap")
    ap_fb = list(ap_cfg.get("ssh_fallbacks") or [])
    travel_ip = str(ap_cfg.get("travel_ip") or "").strip()
    if travel_ip and travel_ip not in ap_fb:
        ap_fb.append(travel_ip)

    if action == "fan_curve":
        presets = {"cool": (58, 62, 70), "balanced": (64, 68, 74), "quiet": (70, 75, 78)}
        preset = str(kwargs.get("preset") or "").lower()
        if preset in presets:
            min_t, tgt_t, warn_t = presets[preset]
        else:
            tgt_t = max(55, min(80, int(kwargs.get("target_c") or 68)))
            min_t = max(50, min(tgt_t - 3, int(kwargs.get("min_c") or (tgt_t - 4))))
            warn_t = max(tgt_t + 2, min(84, int(kwargs.get("warn_c") or (tgt_t + 6))))
        script = f"""
uci set glfan.globals.enabled='1'
uci set glfan.globals.minimum_temperature='{min_t}'
uci set glfan.globals.temperature='{tgt_t}'
uci set glfan.globals.warn_temperature='{warn_t}'
uci commit glfan
/etc/init.d/gl_fan restart
sleep 1
echo "cur_state=$(cat /sys/class/thermal/cooling_device0/cur_state 2>/dev/null)"
cat /etc/config/glfan
"""
        r = ssh_exec(ap_host, script, timeout=12.0, fallbacks=ap_fb)
        return {"ok": r["ok"], "action": action, "min_c": min_t, "target_c": tgt_t, "warn_c": warn_t, "output": r["stdout"].strip(), "error": r["stderr"]}

    if action == "lcd_control":
        bright = kwargs.get("brightness")
        blank = kwargs.get("blank")
        cmds = []
        if bright is not None:
            b = max(0, min(11, int(bright)))
            cmds.append(f"echo {b} > /sys/class/backlight/soc:backlight/brightness")
        if blank is not None:
            bl = 1 if bool(blank) else 0
            cmds.append(f"echo {bl} > /sys/devices/platform/soc/78b5000.spi/spi_master/spi0/spi0.0/graphics/fb0/blank")
        if not cmds:
            return {"ok": False, "error": "Specify brightness (0..11) and/or blank (true/false)."}
        cmds.append("echo bright=$(cat /sys/class/backlight/soc:backlight/brightness 2>/dev/null) blank=$(cat /sys/devices/platform/soc/78b5000.spi/spi_master/spi0/spi0.0/graphics/fb0/blank 2>/dev/null)")
        r = ssh_exec(ap_host, "\n".join(cmds), timeout=8.0, fallbacks=ap_fb)
        return {"ok": r["ok"], "action": action, "output": r["stdout"].strip(), "error": r["stderr"]}

    if action == "wifi_detail":
        wif = ap_cfg.get("wifi_ifaces") or {}
        if5 = shlex.quote(str(wif.get("5g") or "wlan12"))
        if2 = shlex.quote(str(wif.get("2g") or "wlan02"))
        ifi = shlex.quote(str(wif.get("iot") or "wlan06"))
        script = f"""
echo "===WLAN_5G==="
wlanconfig {if5} list sta 2>/dev/null
echo "===WLAN_2G==="
wlanconfig {if2} list sta 2>/dev/null
echo "===WLAN_IOT==="
wlanconfig {ifi} list sta 2>/dev/null
echo "===CHAN_SURVEY==="
iw dev {if5} survey dump 2>/dev/null | head -n 40
"""
        r = ssh_exec(ap_host, script, timeout=10.0, fallbacks=ap_fb)
        return {"ok": r["ok"], "output": r["stdout"].strip(), "error": r["stderr"]}

    return {"ok": False, "error": f"Unknown AP tune action: {action}"}


def control_nano(action: str, **kwargs: Any) -> Dict[str, Any]:
    try:
        if action == "screenshot":
            q = max(20, min(95, int(kwargs.get("quality") or 78)))
            return NANO.capture_screenshot(quality=q, timeout_ms=int(kwargs.get("timeout_ms") or 1800))

        if action == "iso_list":
            imgs = NANO.rest("GET", "/api/storage/image").get("data", {})
            mounted = NANO.rest("GET", "/api/storage/image/mounted").get("data", {})
            return {"ok": True, "files": imgs.get("files", []), "mounted": mounted}

        if action == "iso_mount":
            f = str(kwargs.get("file") or "").strip()
            if not f:
                return {"ok": False, "error": "Missing file name"}
            if not f.startswith("/"):
                f = f"/data/{f}"
            if ".." in f or not f.startswith("/data/"):
                return {"ok": False, "error": "ISO path must be inside /data/"}
            cdrom = bool(kwargs.get("cdrom", False))  # Default False = 512B USB Flash Drive (safe for ZimaBoard AMI UEFI!)
            ro = bool(kwargs.get("read_only", True))
            rsp = NANO.rest("POST", "/api/storage/image/mount", {"file": f, "cdrom": cdrom, "readOnly": ro}, timeout=25.0)
            mounted = NANO.rest("GET", "/api/storage/image/mounted").get("data", {})
            return {"ok": rsp.get("code") == 0, "file": f, "cdrom": cdrom, "mounted": mounted}

        if action == "iso_unmount":
            rsp = NANO.rest("POST", "/api/storage/image/mount", {"file": ""}, timeout=20.0)
            mounted = NANO.rest("GET", "/api/storage/image/mounted").get("data", {})
            return {"ok": rsp.get("code") == 0, "mounted": mounted}

        if action == "edid_set":
            edid = str(kwargs.get("edid") or "").strip().removesuffix(".bin")
            if not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", edid):
                return {"ok": False, "error": "Invalid EDID name"}
            rsp = NANO.rest("POST", "/api/vm/edid", {"edid": edid})
            cur = NANO.rest("GET", "/api/vm/edid").get("data", {})
            return {"ok": rsp.get("code") == 0, "active_edid": cur.get("edid")}

        if action == "usb_ncm":
            kvm_cfg = _node_cfg("kvm")
            kvm_host = str(kvm_cfg.get("ssh_host") or "kvm")
            kvm_fb = list(kvm_cfg.get("ssh_fallbacks") or [])
            sub = str(kwargs.get("usb_ncm_action") or "status").strip()
            if sub == "status":
                r = ssh_exec(kvm_host, "test -f /boot/usb.ncm && echo enabled || echo disabled", timeout=8.0, shell="bash", fallbacks=kvm_fb)
                return {"ok": r["ok"], "usb_ncm": r["stdout"].strip()}
            if sub in ("enable", "disable") and not bool(kwargs.get("confirm", False)):
                return {"ok": False, "error": f"Toggling USB-NCM ({sub}) restarts the NanoKVM USB gadget; pass confirm=true to proceed."}
            if sub == "enable":
                r = ssh_exec(kvm_host, "touch /boot/usb.ncm && sync && (/dev/shm/kvmapp/scripts/usbdev.sh restart || /kvmapp/scripts/usbdev.sh restart)", timeout=20.0, shell="bash", fallbacks=kvm_fb)
                return {"ok": r["ok"], "usb_ncm": "enabled", "error": r["stderr"]}
            elif sub == "disable":
                r = ssh_exec(kvm_host, "rm -f /boot/usb.ncm && sync && (/dev/shm/kvmapp/scripts/usbdev.sh restart || /kvmapp/scripts/usbdev.sh restart)", timeout=20.0, shell="bash", fallbacks=kvm_fb)
                return {"ok": r["ok"], "usb_ncm": "disabled", "error": r["stderr"]}
            return {"ok": False, "error": "usb_ncm_action must be status, enable, or disable"}

        if action == "hid_reset":
            res: Dict[str, Any] = {}
            if kwargs.get("mode") in ("normal", "hid-only"):
                res["mode_response"] = NANO.rest("POST", "/api/hid/mode", {"mode": kwargs["mode"]})
            rr = NANO.rest("POST", "/api/hid/reset", {})
            res["ok"] = rr.get("code") == 0
            return res

        if action == "type_text":
            txt = str(kwargs.get("text") or "")
            if not txt:
                return {"ok": False, "error": "Empty text"}
            delay_ms = max(0, min(200, int(kwargs.get("delay_ms") or 20)))
            press_enter = bool(kwargs.get("press_enter", False))
            for i in range(0, len(txt), 60):
                NANO.mcp_call("type_text", {"text": txt[i:i + 60], "delayMs": delay_ms})
            if press_enter:
                NANO.mcp_call("press_keys", {"keys": ["Enter"], "holdMs": 40})
            return {"ok": True, "typed_len": len(txt), "enter_sent": press_enter}

        if action == "press_keys":
            keys = list(kwargs.get("keys") or [])
            if not keys:
                return {"ok": False, "error": "No keys provided"}
            # Require explicit confirm for any Ctrl+Alt+Delete combo variant
            low = {str(k).strip().lower() for k in keys}
            has_ctrl = any(k in low for k in ("controlleft", "controlright", "control", "ctrl"))
            has_alt = any(k in low for k in ("altleft", "altright", "alt"))
            has_del = any(k in low for k in ("delete", "del", "numpaddecimal"))
            if has_ctrl and has_alt and has_del and not bool(kwargs.get("confirm", False)):
                return {"ok": False, "error": "Sending Ctrl+Alt+Del requires confirm=true."}
            r = NANO.mcp_call("press_keys", {"keys": keys, "holdMs": int(kwargs.get("hold_ms") or 50)})
            return {"ok": not r.get("isError", False), "keys": keys}

        if action == "bios_spam":
            key = str(kwargs.get("key") or "Delete")
            duration_s = max(1.0, min(15.0, float(kwargs.get("duration_s") or 5.0)))
            base = NANO.capture_screenshot(quality=60, timeout_ms=800)
            base_fp = base.get("fingerprint") if base.get("ok") else None
            t0 = time.monotonic()
            presses = 0
            changed = False
            last_shot = None
            while (time.monotonic() - t0) < duration_s:
                NANO.mcp_call("press_keys", {"keys": [key], "holdMs": 40})
                presses += 1
                if presses % 4 == 0:
                    probe = NANO.capture_screenshot(quality=60, timeout_ms=700)
                    if probe.get("ok") and base_fp and _frames_differ(base_fp, probe["fingerprint"], 0.04):
                        changed = True
                        last_shot = probe
                        break
                time.sleep(0.2)
            if last_shot is None:
                last_shot = NANO.capture_screenshot(quality=75, timeout_ms=1200)
            return {
                "ok": True,
                "key": key,
                "presses": presses,
                "screen_changed": changed,
                "elapsed_s": round(time.monotonic() - t0, 2),
                "image_b64": last_shot.get("image_b64") if last_shot and last_shot.get("ok") else None,
            }

        if action == "benchmark":
            iters = max(1, min(8, int(kwargs.get("iterations") or 4)))
            with NANO._lock:
                NANO._close_conn()
                NANO._jwt = None
                t0 = time.perf_counter()
                NANO._ensure_jwt(force=True)
                cold_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                rest_ms = []
                for _ in range(iters):
                    t1 = time.perf_counter()
                    NANO.rest("GET", "/api/vm/edid")
                    rest_ms.append((time.perf_counter() - t1) * 1000.0)
                shot_ms = []
                for _ in range(min(3, iters)):
                    cap = NANO.capture_screenshot(quality=75, timeout_ms=1200)
                    if cap.get("ok"):
                        shot_ms.append(cap["elapsed_ms"])
            return {
                "ok": True,
                "host": NANO.active_host,
                "cold_tls_login_ms": cold_ms,
                "warm_rest_median_ms": round(statistics.median(rest_ms), 1) if rest_ms else None,
                "screenshot_median_ms": round(statistics.median(shot_ms), 1) if shot_ms else None,
            }

        return {"ok": False, "error": f"Unknown Nano action: {action}"}
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc))}


# ---------------------------------------------------------------------------
# Full Fleet Snapshot Builder (With Short TTL Cache)
# ---------------------------------------------------------------------------
def build_full_snapshot(force: bool = False, include_asn: bool = True) -> Dict[str, Any]:
    now = time.time()
    with _STATE_LOCK:
        if not force and _LAST_SNAPSHOT["data"] is not None and (now - _LAST_SNAPSHOT["ts"]) < _SNAPSHOT_TTL:
            return _LAST_SNAPSHOT["data"]

    t0 = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        f_pve = ex.submit(collect_pve)
        f_zima = ex.submit(collect_zima)
        f_slate = ex.submit(collect_slate)
        f_nano = ex.submit(collect_nano)
        pve = f_pve.result()
        zima = f_zima.result()
        slate = f_slate.result()
        nano = f_nano.result()

    # Lazy import netops_inspect to correlate flows & run deterministic threat scoring
    import netops_inspect as inspect_mod  # noqa: E402

    inspection = inspect_mod.analyze_live_network(pve=pve, zima=zima, slate=slate, nano=nano, enrich_asn=include_asn)
    posture = evaluate_posture(pve, zima, slate, nano, inspection.get("findings") or [])
    devices = build_connected_devices(zima, slate, inspection.get("flows") or [])

    # Strip raw conntrack text from snapshot payload to stay lean (<250KB)
    if zima.get("online") and "conntrack" in zima:
        zima_ct = dict(zima["conntrack"])
        zima_ct.pop("raw_lines", None)
        zima["conntrack"] = zima_ct
    if zima.get("online") and isinstance(zima.get("adguard"), dict):
        agh_clean = dict(zima["adguard"])
        agh_clean.pop("ip_to_domain", None)
        zima["adguard"] = agh_clean

    # Aggregate listeners & running units across all 4 nodes
    all_listeners = (
        (pve.get("listeners") or [])
        + (zima.get("listeners") or [])
        + (slate.get("listeners") or [])
        + (nano.get("listeners") or [])
    )

    # Aggregate live throughput summary dynamically across discovered/configured physical NICs
    pve_nics = {n["iface"]: n for n in (pve.get("nics") or [])}
    wan_nic_key = next(
        (k for k, m in _pve_nic_meta().items() if m.get("bridge") == "vmbr0" and not k.startswith("vmbr") and k in pve_nics),
        next((n["iface"] for n in (pve.get("nics") or []) if not n["iface"].startswith("vmbr")), ""),
    )
    wan_nic = pve_nics.get(wan_nic_key) or {}
    lan_ports = [n for n in (pve.get("nics") or []) if not n["iface"].startswith("vmbr") and n["iface"] != wan_nic_key]
    lan_rx_vals = [float(n["rx_mbps"]) for n in lan_ports if n.get("rx_mbps") is not None]
    lan_tx_vals = [float(n["tx_mbps"]) for n in lan_ports if n.get("tx_mbps") is not None]
    lan_mbps_rx = round(sum(lan_rx_vals), 2) if lan_rx_vals else None
    lan_mbps_tx = round(sum(lan_tx_vals), 2) if lan_tx_vals else None

    # Record rolling RAM-only throughput history sample (0 bytes written to flash)
    if pve.get("online") and (wan_nic.get("rx_mbps") is not None or lan_mbps_rx is not None):
        nic_rates = {}
        for ni in (pve.get("nics") or []):
            nk = ni["iface"]
            if not nk.startswith("vmbr") and ni.get("rx_mbps") is not None:
                nic_rates[nk] = [round(float(ni["rx_mbps"]), 2), round(float(ni.get("tx_mbps") or 0.0), 2)]
        with _STATE_LOCK:
            _THROUGHPUT_HISTORY.append({
                "ts": utc_now_iso(),
                "t": datetime.now().strftime("%H:%M:%S"),
                "wan_rx": round(float(wan_nic.get("rx_mbps") or 0.0), 2),
                "wan_tx": round(float(wan_nic.get("tx_mbps") or 0.0), 2),
                "lan_rx": round(float(lan_mbps_rx or 0.0), 2),
                "lan_tx": round(float(lan_mbps_tx or 0.0), 2),
                "flows": (zima.get("conntrack") or {}).get("count", 0),
                "nics": nic_rates,
            })

    with _STATE_LOCK:
        tp_history = list(_THROUGHPUT_HISTORY)

    nodes_enabled = sum(1 for x in (pve, zima, slate, nano) if x.get("enabled", True))
    snap = {
        "ok": True,
        "generated_at": utc_now_iso(),
        "collect_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "self_host": socket.gethostname(),
        "meta": hcfg.get_public_ui_meta(),
        "throughput_history": tp_history,
        "summary": {
            "nodes_online": sum(1 for x in (pve, zima, slate, nano) if x.get("online")),
            "nodes_total": nodes_enabled,
            "nodes_enabled": nodes_enabled,
            "wan_rx_mbps": wan_nic.get("rx_mbps"),
            "wan_tx_mbps": wan_nic.get("tx_mbps"),
            "lan_rx_mbps": lan_mbps_rx,
            "lan_tx_mbps": lan_mbps_tx,
            "active_flows": (zima.get("conntrack") or {}).get("count", 0),
            "connected_devices": len(devices),
            "wifi7_stations": len(slate.get("stations") or []),
            "findings_total": len(inspection.get("findings") or []),
            "findings_high": sum(1 for f in (inspection.get("findings") or []) if f.get("severity") in ("CRITICAL", "HIGH")),
            "unexpected_listeners": sum(1 for l in all_listeners if not l.get("expected")),
        },
        "posture": posture,
        "pve": pve,
        "zima": zima,
        "slate": slate,
        "nano": nano,
        "devices": devices,
        "inspection": inspection,
        "all_listeners": all_listeners,
    }

    with _STATE_LOCK:
        _LAST_SNAPSHOT["ts"] = time.time()
        _LAST_SNAPSHOT["data"] = snap
    return snap
