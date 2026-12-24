#!/usr/bin/env python3
"""
Antigravity Peer Mesh Engine (`peer_mesh_core.py` — embedded inside `homelab_netops` v2.2.0).

Exposes first-class MCP tools & interactive UI telemetry for coordinating and observing
workstations & Android mobile edge peers across a Tailscale Peer Mesh.
Pure Python 3 stdlib — zero external dependencies.
"""
from __future__ import annotations

import base64
import concurrent.futures
import errno
import http.client
import json
import os
import platform
import re
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")

SERVER_VERSION = "2.4.0"
APP_URI = "ui://homelab/dashboard.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}
IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"
CONFIG_DIR = Path.home() / ".config" / "antigravity-mesh"
TOKEN_FILE = CONFIG_DIR / "token"
PEERS_FILE = CONFIG_DIR / "peers.json"
PIXEL_CFG_FILE = Path.home() / ".config" / "pixel-bridge" / "config.json"
PIXEL_SECRETS_FILE = Path.home() / ".config" / "pixel-bridge" / "secrets.json"
import homelab_config as hcfg

LOCAL_PLUGINS_DIR = Path.home() / ".gemini" / "config" / "plugins"
UI_HTML_PATH = Path(__file__).resolve().parent / "dashboard_ui.html"

_MOBILE_CACHE_LOCK = threading.Lock()
_TS_STATUS_CACHE: dict = {"ts": 0.0, "by_ip": {}}
_MOBILE_EP_CACHE: dict[str, dict] = {}
_MOBILE_TEL_CACHE: dict[str, dict] = {}


def _load_config() -> tuple[dict, str]:
    cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
    token = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if not token:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    return cfg, token


class PeerUnreachable(RuntimeError):
    """The daemon was never reached, so it cannot have acted on the request."""


CONNECT_TIMEOUT = 10.0  # A sleeping peer never answers; do not wait a whole command timeout for it.


class _ConnectTimeout(OSError):
    """No connection was opened in time, so nothing was sent."""


def _connect_quickly(conn: http.client.HTTPConnection, connect) -> None:
    full = conn.timeout
    if isinstance(full, (int, float)):
        conn.timeout = min(full, CONNECT_TIMEOUT)
    limit = conn.timeout
    try:
        connect()
    except socket.timeout as exc:
        raise _ConnectTimeout(f"no answer within {limit:g}s (asleep or offline?)") from exc
    finally:
        conn.timeout = full
    conn.sock.settimeout(full)


class _HTTPConnection(http.client.HTTPConnection):
    def connect(self) -> None:
        _connect_quickly(self, super().connect)


class _HTTPSConnection(http.client.HTTPSConnection):
    def connect(self) -> None:
        _connect_quickly(self, super().connect)


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_HTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_HTTPSConnection, req, context=self._context)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Peers never redirect, and following one would hand the bearer token to another host."""

    def redirect_request(self, *_args, **_kwargs):
        return None


def _open_url(req: urllib.request.Request, timeout: float):
    """urlopen for requests that carry a token."""
    https = _HTTPSHandler(context=ssl.create_default_context())
    return urllib.request.build_opener(_HTTPHandler, https, _NoRedirect).open(req, timeout=timeout)


def _resolve_peer(cfg: dict, peer: str) -> tuple[str, dict]:
    """Find a peer by its exact name; case may differ. A partial name is an error, never a guess."""
    peers = cfg.get("peers") or {}
    wanted = str(peer or "").strip()
    if wanted in peers:
        return wanted, peers[wanted]
    low = wanted.lower()
    same = [name for name in peers if name.lower() == low]
    if low and len(same) == 1:
        return same[0], peers[same[0]]
    close = same or [name for name in sorted(peers) if low and low in name.lower()]
    hint = f" Did you mean: {', '.join(close)}?" if close else ""
    raise ValueError(f"Unknown peer '{peer}'.{hint} Available peers: {', '.join(sorted(peers))}")


def _peer_base_url(cfg: dict, peer_name: str, peer_meta: dict) -> str:
    self_name = (cfg.get("self") or "").strip()
    if peer_name == self_name:
        port = int(cfg.get("port") or 18789)
        return f"http://127.0.0.1:{port}"
    url = (peer_meta.get("url") or "").strip()
    if not url:
        raise PeerUnreachable(f"Peer '{peer_name}' has no daemon 'url' configured")
    return url.rstrip("/")


def _http_call(
    peer_meta: dict,
    token: str,
    method: str,
    path: str,
    payload: dict | None = None,
    timeout: int = 30,
    *,
    base_url_override: str | None = None,
    self_name: str = "",
    client: str = "peer-mesh-mcp",
    reason: str = "",
    silent: bool = False,
) -> dict:
    base = (base_url_override or peer_meta.get("url") or "").strip()
    if not base:
        raise ValueError("Missing peer daemon URL")
    url = base.rstrip("/") + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "X-Mesh-Client": client,
    }
    if self_name:
        headers["X-Mesh-From"] = self_name
    if reason:
        headers["X-Mesh-Reason"] = reason[:200]
    if silent:
        headers["X-Mesh-Silent"] = "1"
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _open_url(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {body[:1000]}") from exc
    except urllib.error.URLError as exc:
        error = PeerUnreachable if _never_connected(exc.reason) else RuntimeError
        raise error(f"Connection failed to {url}: {exc.reason}") from exc


def _never_connected(reason: object) -> bool:
    """True only when no connection was opened. A timeout or a dropped connection stays False,
    because the daemon may already have received the request."""
    if isinstance(reason, (ConnectionRefusedError, socket.gaierror, _ConnectTimeout)):
        return True
    return isinstance(reason, OSError) and reason.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EHOSTDOWN)


def _build_ssh_command(peer_meta: dict, command: str, cwd: str = "", shell: str = "auto") -> str:
    """Remote command line for running over SSH, honouring cwd and shell like the daemon's /v1/exec."""
    shell = (shell or "auto").lower()
    if (peer_meta.get("os") or "").lower() == "windows":
        if shell not in ("auto", "powershell", "pwsh"):
            raise ValueError(f"shell='{shell}' is not available over SSH on a Windows peer (use auto, powershell or pwsh)")
        script = "$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        if cwd:
            quoted = cwd.replace("'", "''")
            script += f"Set-Location -LiteralPath '{quoted}' -ErrorAction Stop; "
        encoded = base64.b64encode((script + command).encode("utf-16le")).decode("ascii")
        return f"{'pwsh' if shell == 'pwsh' else 'powershell'} -NoProfile -NonInteractive -EncodedCommand {encoded}"
    script = command
    if cwd:
        # Leave a leading ~ unquoted so the remote shell still expands it.
        home, rest = ("~/", cwd[2:]) if cwd.startswith("~/") else ("", cwd)
        target = "~" if cwd == "~" else home + (shlex.quote(rest) if rest else "")
        script = f"cd {target} || exit 1\n{command}"
    if shell == "auto":
        return script
    if shell in ("bash", "zsh"):
        return f"{shell} -lc {shlex.quote(script)}"
    if shell == "sh":
        return f"/bin/sh -c {shlex.quote(script)}"
    raise ValueError(f"shell='{shell}' is not available over SSH on a macOS or Linux peer")


def _ssh_exec(peer_meta: dict, command: str, timeout: int = 60, *, cwd: str = "", shell: str = "auto") -> dict:
    ssh_host = peer_meta.get("ssh")
    if not ssh_host:
        raise RuntimeError("No SSH host configured for this peer")
    remote_cmd = _build_ssh_command(peer_meta, command, cwd, shell)
    extra_kw: dict = {}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        extra_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    t0 = time.time()
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", ssh_host, remote_cmd],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **extra_kw,
    )
    return {
        "ok": proc.returncode == 0,
        "transport": "ssh",
        "returncode": proc.returncode,
        "duration_ms": int((time.time() - t0) * 1000),
        "stdout": (proc.stdout or "")[:1000000],
        "stderr": (proc.stderr or "")[:32000],
    }


def _is_executable_file(fp: Path, raw: bytes) -> bool:
    """Cross-platform executable bit detection (avoids Windows os.access X_OK returning True for all files)."""
    if os.name == "nt":
        if fp.suffix.lower() in (".sh", ".bash", ".zsh", ".command"):
            return True
        return raw.startswith(b"#!")
    return os.access(fp, os.X_OK)


def _validate_plugin_name(plugin_name: str) -> str:
    p = (plugin_name or "").strip()
    if (
        not p
        or p in (".", "..")
        or ".." in p
        or "/" in p
        or "\\" in p
        or "\x00" in p
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", p)
    ):
        raise ValueError(f"Invalid plugin_name: {plugin_name}")
    return p


def _rewrite_plugin_for_target(rel_path: str, raw: bytes, target_os: str, target_meta: dict, plugin_name: str = "") -> bytes:
    """Normalize mcp_config.json and hooks.json paths cleanly for Windows, macOS (darwin), and Linux targets."""
    if rel_path not in ("mcp_config.json", "hooks.json"):
        return raw
    try:
        text = raw.decode("utf-8")
        obj = json.loads(text)
    except Exception:
        return raw

    os_low = (target_os or "").lower()
    is_win = os_low == "windows"
    is_linux = os_low == "linux"
    is_posix = not is_win

    default_user = os.environ.get("USERNAME" if is_win else "USER") or "user"
    user = (target_meta.get("user") or default_user).strip()
    if is_win:
        target_py = target_meta.get("python") or rf"C:\Users\{user}\AppData\Local\Programs\Python\Python313\python.exe"
        target_node = target_meta.get("node") or r"C:\Program Files\nodejs\node.exe"
        target_npx = target_meta.get("npx") or r"C:\Program Files\nodejs\npx.cmd"
        target_cortex = target_meta.get("cortex_dir") or rf"C:\Users\{user}\.gemini\cortex"
        target_plugins_dir = (target_meta.get("plugins_dir") or rf"C:\Users\{user}\.gemini\config\plugins").rstrip("/\\")
        target_path = (
            rf"C:\Users\{user}\.local\bin;"
            rf"C:\Users\{user}\AppData\Local\agy\bin;"
            rf"C:\Users\{user}\AppData\Local\Microsoft\WinGet\Links;"
            r"C:\Program Files\nodejs;"
            r"C:\Program Files\Tailscale;"
            r"C:\Program Files\Git\cmd;"
            r"C:\Windows\System32;"
            r"C:\Windows\System32\OpenSSH"
        )
    elif is_linux:
        target_py = target_meta.get("python") or "/usr/bin/python3"
        target_node = target_meta.get("node") or "/usr/bin/node"
        target_npx = target_meta.get("npx") or "/usr/bin/npx"
        target_cortex = target_meta.get("cortex_dir") or f"/home/{user}/.gemini/cortex"
        target_plugins_dir = (target_meta.get("plugins_dir") or f"/home/{user}/.gemini/config/plugins").rstrip("/\\")
        target_path = f"/home/{user}/.local/bin:/usr/local/bin:/usr/bin:/bin"
    else:
        target_py = target_meta.get("python") or "/opt/homebrew/bin/python3"
        target_node = target_meta.get("node") or "/opt/homebrew/bin/node"
        target_npx = target_meta.get("npx") or "/opt/homebrew/bin/npx"
        target_cortex = target_meta.get("cortex_dir") or f"/Users/{user}/.gemini/cortex"
        target_plugins_dir = (target_meta.get("plugins_dir") or f"/Users/{user}/.gemini/config/plugins").rstrip("/\\")
        target_path = f"/opt/homebrew/bin:/opt/homebrew/sbin:/Users/{user}/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

    stripped_py = target_py.strip('"')
    win_py_shell = f'"{stripped_py}"'
    posix_py_shell = f'"{stripped_py}"' if " " in stripped_py else stripped_py

    def _norm_str(s: str, *, is_shell_cmd: bool = False) -> str:
        low = s.lower()
        # Preserve/normalize per-plugin .venv interpreters BEFORE generic python.exe checks
        if ".venv\\scripts\\python.exe" in low or ".venv/scripts/python.exe" in low:
            if is_win:
                return rf"{target_plugins_dir}\{plugin_name}\.venv\Scripts\python.exe" if plugin_name else s
            return f"{target_plugins_dir}/{plugin_name}/.venv/bin/python" if plugin_name else s
        if ".venv/bin/python" in low:
            if is_win:
                return rf"{target_plugins_dir}\{plugin_name}\.venv\Scripts\python.exe" if plugin_name else s
            return f"{target_plugins_dir}/{plugin_name}/.venv/bin/python" if plugin_name else s

        if low in ("/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "python3", "python") or low.endswith(r"\python.exe"):
            return target_py
        if low in ("/opt/homebrew/bin/node", "/usr/local/bin/node", "/usr/bin/node", "node") or low.endswith(r"\node.exe"):
            return target_node
        if low in ("/opt/homebrew/bin/npx", "/usr/local/bin/npx", "/usr/bin/npx", "npx") or low.endswith(r"\npx.cmd"):
            return target_npx
        if low.endswith("/.gemini/cortex") or low.endswith(r"\.gemini\cortex"):
            return target_cortex
        if is_posix and s.startswith("${PLUGIN_ROOT}\\"):
            return s.replace("\\", "/")

        if is_shell_cmd:
            for prefix in ("/usr/bin/python3 ", "/opt/homebrew/bin/python3 ", "/usr/local/bin/python3 ", "python3 "):
                if prefix in s:
                    rep = f"{win_py_shell} -X utf8 " if is_win else f"{posix_py_shell} "
                    return s.replace(prefix, rep)
            if r"\python.exe" in low:
                rep = f"{win_py_shell} -X utf8 " if is_win else f"{posix_py_shell} "
                return re.sub(
                    r'(?:"[A-Za-z]:\\[^"]*python\.exe"|[A-Za-z]:\\[^\s"]*python\.exe)(?:\s+-X\s+utf8)?\s+',
                    lambda _: rep,
                    s,
                    flags=re.IGNORECASE,
                )
        return s

    if rel_path == "mcp_config.json" and isinstance(obj.get("mcpServers"), dict):
        for srv in obj["mcpServers"].values():
            if not isinstance(srv, dict):
                continue
            cmd = str(srv.get("command", ""))
            args = [str(a) for a in (srv.get("args") or [])]
            cmd_low = cmd.lower()

            # keep-bridge / generic .venv POSIX -> Windows
            if is_win and cmd == "/bin/sh" and any(".venv/bin/python" in a for a in args):
                script_name = "keep_mcp.py"
                for a in args:
                    if "/scripts/" in a:
                        part = a.split("/scripts/", 1)[1].split('"')[0].split("'")[0].strip()
                        if part:
                            script_name = part
                srv["command"] = rf"{target_plugins_dir}\{plugin_name}\.venv\Scripts\python.exe"
                srv["args"] = [rf"${{PLUGIN_ROOT}}\scripts\{script_name}"]
            # keep-bridge / generic .venv Windows -> POSIX (macOS/Linux)
            elif is_posix and cmd_low.endswith(r"\.venv\scripts\python.exe"):
                script_name = "keep_mcp.py"
                for a in args:
                    if "scripts" in a.lower():
                        script_name = Path(a.replace("\\", "/")).name
                srv["command"] = "/bin/sh"
                srv["args"] = ["-c", f'exec "$1/.venv/bin/python" "$1/scripts/{script_name}"', "--", "${PLUGIN_ROOT}"]
            # google-photos-bridge launch_photos_mcp.sh -> .py on Windows
            elif is_win and ((cmd == "/bin/bash" and any("launch_photos_mcp.sh" in a for a in args)) or cmd.endswith("launch_photos_mcp.sh")):
                srv["command"] = target_py
                srv["args"] = ["-X", "utf8", "${PLUGIN_ROOT}/scripts/launch_photos_mcp.py"]
            # google-photos-bridge launch_photos_mcp.py -> .sh on POSIX
            elif is_posix and any("launch_photos_mcp.py" in a for a in args):
                srv["command"] = "/bin/bash"
                srv["args"] = ["${PLUGIN_ROOT}/scripts/launch_photos_mcp.sh"]
            else:
                if "command" in srv:
                    srv["command"] = _norm_str(cmd, is_shell_cmd=False)
                if isinstance(srv.get("args"), list):
                    srv["args"] = [_norm_str(a, is_shell_cmd=False) for a in args]
            srv.setdefault("env", {})
            srv["env"]["PYTHONUTF8"] = "1"
            if "PATH" in srv["env"]:
                srv["env"]["PATH"] = target_path
    elif rel_path == "hooks.json":
        for hook_group in obj.values():
            if not isinstance(hook_group, dict):
                continue
            for ev_list in hook_group.values():
                if not isinstance(ev_list, list):
                    continue
                for entry in ev_list:
                    if not isinstance(entry, dict):
                        continue
                    if "command" in entry:
                        entry["command"] = _norm_str(str(entry["command"]), is_shell_cmd=True)
                    for h in entry.get("hooks", []):
                        if isinstance(h, dict) and "command" in h:
                            h["command"] = _norm_str(str(h["command"]), is_shell_cmd=True)

    return (json.dumps(obj, indent=2) + "\n").encode("utf-8")


def _daemon_peers(cfg: dict) -> list[tuple[str, dict]]:
    self_name = (cfg.get("self") or "").strip()
    out = []
    for pname, meta in (cfg.get("peers") or {}).items():
        if not isinstance(meta, dict):
            continue
        if (meta.get("os") or "").lower() not in ("windows", "darwin", "linux"):
            continue
        if pname != self_name and not (meta.get("url") or "").strip():
            continue
        out.append((pname, meta))
    return out


def _mobile_peers(cfg: dict) -> list[tuple[str, dict]]:
    out = []
    for pname, meta in (cfg.get("peers") or {}).items():
        if not isinstance(meta, dict):
            continue
        if (meta.get("os") or "").lower() == "android":
            out.append((pname, meta))
    return out


def _no_window_kwargs() -> dict:
    if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _load_pixel_cfg() -> dict:
    if PIXEL_CFG_FILE.exists():
        try:
            return json.loads(PIXEL_CFG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _load_pixel_secrets() -> dict:
    for cand in (PIXEL_SECRETS_FILE, Path.home() / ".config" / "pixel-bridge-secrets.json"):
        if cand.exists():
            try:
                return json.loads(cand.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


def _resolve_pinned_adb() -> str | None:
    if IS_WINDOWS:
        local_app = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
        candidates = [
            Path(local_app) / "Microsoft" / "WinGet" / "Links" / "adb.exe",
            Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe",
        ]
        wg_pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if wg_pkgs.is_dir():
            for hit in wg_pkgs.glob("Google.PlatformTools*/platform-tools/adb.exe"):
                if hit.is_file():
                    candidates.insert(1, hit)
                    break
        for c in candidates:
            if c.is_file():
                return str(c)
        return shutil.which("adb.exe") or shutil.which("adb")
    if IS_MACOS and Path("/opt/homebrew/bin/adb").is_file():
        return "/opt/homebrew/bin/adb"
    return shutil.which("adb")


def _resolve_scrcpy() -> str | None:
    if IS_WINDOWS:
        local_app = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
        cands = [Path(local_app) / "Microsoft" / "WinGet" / "Links" / "scrcpy.exe"]
        wg_pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if wg_pkgs.is_dir():
            for hit in wg_pkgs.glob("Genymobile.scrcpy*/scrcpy*/scrcpy.exe"):
                if hit.is_file():
                    cands.append(hit)
                    break
        for c in cands:
            if c.is_file():
                return str(c)
        return shutil.which("scrcpy.exe") or shutil.which("scrcpy")
    if IS_MACOS and Path("/opt/homebrew/bin/scrcpy").is_file():
        return "/opt/homebrew/bin/scrcpy"
    return shutil.which("scrcpy")


def _resolve_tailscale_bin() -> str | None:
    if IS_WINDOWS:
        cand = Path(r"C:\Program Files\Tailscale\tailscale.exe")
        if cand.is_file():
            return str(cand)
        return shutil.which("tailscale.exe") or shutil.which("tailscale")
    if IS_MACOS:
        for p in ("/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/opt/homebrew/bin/tailscale"):
            if Path(p).is_file():
                return p
    return shutil.which("tailscale")


def _get_tailscale_by_ip(force: bool = False) -> dict[str, dict]:
    now = time.time()
    with _MOBILE_CACHE_LOCK:
        if not force and (now - _TS_STATUS_CACHE["ts"]) < 30.0:
            return dict(_TS_STATUS_CACHE["by_ip"])
    ts_bin = _resolve_tailscale_bin()
    by_ip: dict[str, dict] = {}
    if ts_bin:
        try:
            proc = subprocess.run(
                [ts_bin, "status", "--json"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3.0,
                encoding="utf-8",
                errors="replace",
                **_no_window_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                for peer_obj in (data.get("Peer") or {}).values():
                    if not isinstance(peer_obj, dict):
                        continue
                    cur_addr = (peer_obj.get("CurAddr") or "").strip()
                    relay = (peer_obj.get("Relay") or "").strip()
                    info = {
                        "online": bool(peer_obj.get("Online", False)),
                        "cur_addr": cur_addr,
                        "direct": bool(cur_addr),
                        "relay": relay,
                        "last_seen": peer_obj.get("LastSeen") or "",
                        "dns_name": (peer_obj.get("DNSName") or "").rstrip("."),
                        "os": peer_obj.get("OS") or "",
                    }
                    for ip in peer_obj.get("TailscaleIPs") or []:
                        if ip:
                            by_ip[str(ip)] = info
        except Exception:
            pass
    with _MOBILE_CACHE_LOCK:
        _TS_STATUS_CACHE["ts"] = now
        _TS_STATUS_CACHE["by_ip"] = dict(by_ip)
    return by_ip


def _mobile_host_and_ports(meta: dict) -> tuple[str, int, int, int]:
    px_cfg = _load_pixel_cfg()
    host = (meta.get("tailscale_ip") or px_cfg.get("tailscale_ip") or meta.get("lan_ip") or px_cfg.get("lan_ip") or "").strip()
    ssh_port = int(meta.get("ssh_port") or px_cfg.get("termux_ssh_port") or 8022)
    status_port = int(meta.get("status_port") or meta.get("tasker_port") or px_cfg.get("bridge_port") or px_cfg.get("tasker_port") or 1822)
    url_raw = (meta.get("url") or "").strip()
    if url_raw:
        try:
            parsed = urllib.parse.urlparse(url_raw)
            if parsed.port:
                status_port = int(parsed.port)
        except Exception:
            pass
    portal_port = int(meta.get("portal_http_port") or px_cfg.get("portal_http_port") or 8080)
    return host, ssh_port, status_port, portal_port


def _mobile_http_headers(mesh_token: str) -> dict[str, str]:
    # P1.3 Security: NEVER transmit workstation master mesh_token to Android HTTP :1822!
    sec = _load_pixel_secrets()
    tok = (sec.get("tasker_token") or sec.get("bridge_token") or "").strip()
    hdrs = {"Accept": "application/json", "X-Mesh-Client": "mesh-monitor"}
    if tok:
        hdrs["Authorization"] = f"Bearer {tok}"
        hdrs["X-Token"] = tok
    return hdrs


def _mobile_bridge_request(
    meta: dict,
    mesh_token: str,
    method: str,
    path: str,
    payload: dict | None = None,
    timeout: float = 8.0,
) -> tuple[int, dict | None, int | None, str | None]:
    """Authenticated HTTP call to Android SovereignDeck bridge (:1822) using pixel-bridge secret only."""
    host, _, status_port, _ = _mobile_host_and_ports(meta)
    if not host:
        return 0, None, None, "No tailscale_ip or lan_ip configured for Android peer"
    hdrs = _mobile_http_headers(mesh_token)
    data = None
    if payload is not None:
        hdrs["Content-Type"] = "application/json; charset=utf-8"
        data = json.dumps(payload).encode("utf-8")
    url = f"http://{host}:{status_port}{path}"
    t0 = time.time()
    try:
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
        with _open_url(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            rtt = int((time.time() - t0) * 1000)
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except Exception:
                parsed = {"raw": raw[:400]}
            return int(resp.status), parsed if isinstance(parsed, dict) else {"data": parsed}, rtt, None
    except urllib.error.HTTPError as he:
        rtt = int((time.time() - t0) * 1000)
        body = ""
        try:
            body = he.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        parsed = None
        try:
            parsed = json.loads(body) if body.strip().startswith("{") else None
        except Exception:
            parsed = None
        return int(he.code), parsed, rtt, f"HTTP {he.code}: {body or he.reason}"
    except Exception as exc:
        return 0, None, None, str(exc)


def _clean_agy_version(raw: str | None) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    if "ERROR:" in txt or "logging before" in txt or "server_zerog" in txt:
        m = re.search(r"\b(\d+\.\d+\.\d+(?:[-+][A-Za-z0-9._-]+)?)\b", txt)
        return m.group(1) if m else ""
    return txt.splitlines()[0].strip()[:48]


def _probe_mobile_endpoints(pname: str, meta: dict, mesh_token: str, force: bool = False) -> dict:
    """Battery-safe cached (60s TTL) lightweight endpoint probe: TCP :8022, HTTP :1822/status + /agy/status, HTTP :8080/ping."""
    now = time.time()
    with _MOBILE_CACHE_LOCK:
        cached = _MOBILE_EP_CACHE.get(pname)
        if not force and cached and (now - cached["ts"]) < 60.0:
            return dict(cached["data"])

    host, ssh_port, status_port, portal_port = _mobile_host_and_ports(meta)
    result = {
        "host": host,
        "ssh_port": ssh_port,
        "status_port": status_port,
        "portal_port": portal_port,
        "ssh_ok": False,
        "ssh_rtt_ms": None,
        "status_http_ok": False,
        "status_rtt_ms": None,
        "status_service": None,
        "status_payload": None,
        "agy_payload": None,
        "portal_ok": False,
        "probed_at": datetime.now(timezone.utc).isoformat(),
    }
    if not host:
        return result

    def _check_tcp_ssh() -> tuple[bool, int | None]:
        t0 = time.time()
        try:
            with socket.create_connection((host, ssh_port), timeout=1.1):
                return True, int((time.time() - t0) * 1000)
        except Exception:
            return False, None

    def _check_status_http() -> tuple[bool, int | None, str | None, dict | None]:
        hdrs = _mobile_http_headers(mesh_token)
        # Try authenticated /status first (gives instant battery/wifi/DeskBeacon/agy telemetry in ~40ms)
        for path in ("/status", "/ping"):
            t0 = time.time()
            try:
                req = urllib.request.Request(f"http://{host}:{status_port}{path}", headers=hdrs, method="GET")
                with _open_url(req, timeout=2.8) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    rtt = int((time.time() - t0) * 1000)
                    parsed = None
                    try:
                        parsed = json.loads(raw)
                    except Exception:
                        parsed = {"raw": raw[:200]}
                    svc = parsed.get("service") if isinstance(parsed, dict) else None
                    if not svc and isinstance(parsed, dict) and ("bridge_port" in parsed or "sleep_mode" in parsed or "advertising" in parsed):
                        svc = "sovereigndeck"
                    return True, rtt, svc or ("status-http" if path == "/status" else "tasker-http"), parsed if (path == "/status" and isinstance(parsed, dict)) else None
            except urllib.error.HTTPError as he:
                # 401/403/404 still proves listener is up; try /ping on 404
                if he.code == 404 and path == "/status":
                    continue
                if he.code in (401, 403):
                    # P1.3 Security: Do NOT fall back to desktop master mesh_token on Android :1822
                    return True, int((time.time() - t0) * 1000), f"auth-required ({he.code})", None
            except Exception:
                return False, None, None, None
        return False, None, None, None

    def _check_agy_http() -> dict | None:
        code, parsed, _, _ = _mobile_bridge_request(meta, mesh_token, "GET", "/agy/status", timeout=2.8)
        if code == 200 and isinstance(parsed, dict):
            cleaned = dict(parsed)
            cleaned["version"] = _clean_agy_version(cleaned.get("version"))
            return cleaned
        return None

    def _check_portal_http() -> bool:
        try:
            req = urllib.request.Request(f"http://{host}:{portal_port}/ping", headers={"Accept": "application/json"}, method="GET")
            with _open_url(req, timeout=0.9) as resp:
                return 200 <= resp.status < 500
        except urllib.error.HTTPError as he:
            return he.code in (401, 403, 404)
        except Exception:
            return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        f_ssh = pool.submit(_check_tcp_ssh)
        f_st = pool.submit(_check_status_http)
        f_agy = pool.submit(_check_agy_http)
        f_pt = pool.submit(_check_portal_http)
        result["ssh_ok"], result["ssh_rtt_ms"] = f_ssh.result()
        result["status_http_ok"], result["status_rtt_ms"], result["status_service"], result["status_payload"] = f_st.result()
        result["agy_payload"] = f_agy.result()
        result["portal_ok"] = f_pt.result()

    # If /status or /agy/status returned live telemetry, seed/refresh the telemetry cache too
    st_pay = result.get("status_payload")
    agy_pay = result.get("agy_payload")
    if (isinstance(st_pay, dict) and (st_pay.get("battery") or st_pay.get("wifi") or st_pay.get("battery_level") is not None)) or isinstance(agy_pay, dict):
        with _MOBILE_CACHE_LOCK:
            prev = dict((_MOBILE_TEL_CACHE.get(pname) or {}).get("data") or {})
            if isinstance(st_pay, dict):
                prev.update(_normalize_status_http_telemetry(st_pay))
            if isinstance(agy_pay, dict):
                prev["agy"] = {
                    "binary_present": bool(agy_pay.get("binary_present")),
                    "version": _clean_agy_version(agy_pay.get("version")),
                    "authenticated": bool(agy_pay.get("authenticated")),
                    "daemon_running": bool(agy_pay.get("daemon_running")),
                    "autostart": bool(agy_pay.get("autostart")),
                    "daemon_uptime_s": agy_pay.get("daemon_uptime_s"),
                    "last_error": agy_pay.get("last_error") or "",
                }
            prev["probed_at"] = result["probed_at"]
            prev["source"] = (st_pay.get("service") if isinstance(st_pay, dict) else None) or result.get("status_service") or "status_http"
            _MOBILE_TEL_CACHE[pname] = {"ts": now, "data": prev}

    with _MOBILE_CACHE_LOCK:
        _MOBILE_EP_CACHE[pname] = {"ts": now, "data": dict(result)}
    return result


def _normalize_status_http_telemetry(pay: dict) -> dict:
    tel: dict = {}
    bat = pay.get("battery")
    if isinstance(bat, dict):
        lvl = bat.get("percentage") if bat.get("percentage") is not None else bat.get("level")
        if lvl is not None:
            tel["battery_level"] = int(lvl)
        plugged = str(bat.get("plugged") or "").upper()
        tel["plugged"] = plugged or None
        tel["charging"] = (
            str(bat.get("status") or "").upper() in ("CHARGING", "FULL")
            or ("PLUGGED" in plugged and "UNPLUGGED" not in plugged)
        )
        if bat.get("temperature") is not None:
            tel["temp_c"] = round(float(bat["temperature"]), 1)
    wifi = pay.get("wifi")
    if isinstance(wifi, dict):
        if wifi.get("ssid"):
            tel["wifi_ssid"] = str(wifi["ssid"]).strip('"')
        if wifi.get("ip"):
            tel["lan_ip"] = str(wifi["ip"])
        if wifi.get("rssi") is not None:
            tel["wifi_rssi"] = wifi["rssi"]
    if pay.get("ssh_sessions") is not None:
        tel["ssh_sessions"] = int(pay["ssh_sessions"])
    if pay.get("model"):
        tel["model"] = str(pay["model"])
    if pay.get("android_version"):
        tel["android_version"] = str(pay["android_version"])
    if pay.get("uptime_seconds") is not None:
        tel["uptime_seconds"] = float(pay["uptime_seconds"])
    if isinstance(pay.get("deskbeacon"), dict):
        tel["deskbeacon"] = pay["deskbeacon"]
    elif "wireless_docked" in pay or "sleep_mode" in pay:
        ble_peers = {}
        for k in ("mac", "windows"):
            if isinstance(pay.get(k), dict) and "ema_rssi" in pay[k]:
                ble_peers[k] = {
                    "proximal": bool(pay[k].get("proximal")),
                    "ema_rssi": pay[k].get("ema_rssi"),
                }
        tel["deskbeacon"] = {
            "wireless_docked": bool(pay.get("wireless_docked")),
            "screen_on": bool(pay.get("screen_on")),
            "device_unlocked": bool(pay.get("device_unlocked")),
            "sleep_mode": bool(pay.get("sleep_mode")),
            "ble": ble_peers,
        }
    if pay.get("wakefulness"):
        tel["wakefulness"] = str(pay["wakefulness"])
    if pay.get("adb_tls_port") is not None and int(pay.get("adb_tls_port") or 0) > 0:
        tel["adb_tls_port"] = int(pay["adb_tls_port"])
    if isinstance(pay.get("agy"), dict):
        agy_obj = dict(pay["agy"])
        agy_obj["version"] = _clean_agy_version(agy_obj.get("version"))
        tel["agy"] = agy_obj
    return tel


def _resolve_local_adb_serial_for_peer(meta: dict) -> tuple[str | None, bool]:
    """Return (serial, is_usb) if the Android peer is reachable on local adb."""
    adb_bin = _resolve_pinned_adb()
    if not adb_bin:
        return None, False
    try:
        proc = subprocess.run(
            [adb_bin, "devices"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3.0,
            encoding="utf-8",
            errors="replace",
            **_no_window_kwargs(),
        )
        if proc.returncode != 0:
            return None, False
        online = []
        for ln in (proc.stdout or "").splitlines()[1:]:
            parts = ln.strip().split()
            if len(parts) >= 2 and parts[1] == "device":
                online.append(parts[0])
    except Exception:
        return None, False

    usb_ser = (meta.get("usb_serial") or "").strip()
    ts_ip = (meta.get("tailscale_ip") or "").strip()
    lan_ip = (meta.get("lan_ip") or "").strip()
    if usb_ser and usb_ser in online:
        return usb_ser, True
    if ts_ip:
        for ser in online:
            if ser.startswith(f"{ts_ip}:"):
                return ser, False
    if lan_ip:
        for ser in online:
            if ser.startswith(f"{lan_ip}:"):
                return ser, False
    if online:
        return online[0], (":" not in online[0])
    return None, False


def _deep_probe_mobile(cfg: dict, mesh_token: str, pname: str, meta: dict, force: bool = True) -> dict:
    """On-demand deep telemetry probe: HTTP :1822/status -> local ADB dumpsys+Homelab -> Termux SSH fallback."""
    now = time.time()
    with _MOBILE_CACHE_LOCK:
        cached = _MOBILE_TEL_CACHE.get(pname)
        if not force and cached and (now - cached["ts"]) < 180.0:
            return dict(cached["data"])

    ep = _probe_mobile_endpoints(pname, meta, mesh_token, force=force)
    tel: dict = {}
    if isinstance(ep.get("status_payload"), dict):
        tel.update(_normalize_status_http_telemetry(ep["status_payload"]))
        tel["source"] = ep.get("status_service") or "status_http"

    # Enrich with local ADB if attached (gives wakefulness, foreground app, DeskBeacon BLE RSSI & wireless dock)
    adb_bin = _resolve_pinned_adb()
    serial, is_usb = _resolve_local_adb_serial_for_peer(meta)
    if adb_bin and serial:
        shell_script = (
            "echo '===MODEL==='; echo \"$(getprop ro.product.model)|Android $(getprop ro.build.version.release)|SDK $(getprop ro.build.version.sdk)\"; "
            "echo '===BAT==='; dumpsys battery | grep -E 'level:|status:|temperature:|powered:'; "
            "echo '===PWR==='; dumpsys power | grep -m1 'mWakefulness='; "
            "echo '===FG==='; dumpsys activity activities 2>/dev/null | grep -m1 -E 'mResumedActivity|topResumedActivity' || true; "
            "echo '===DB==='; cat /sdcard/Android/data/us.thisness.sovereigndeck/files/status.json 2>/dev/null || true"
        )
        try:
            proc = subprocess.run(
                [adb_bin, "-s", serial, "shell", shell_script],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5.5,
                encoding="utf-8",
                errors="replace",
                **_no_window_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout:
                out = proc.stdout
                secs: dict[str, str] = {}
                cur_k = ""
                for ln in out.splitlines():
                    if ln.startswith("===") and ln.endswith("==="):
                        cur_k = ln.strip("=")
                        secs[cur_k] = ""
                    elif cur_k:
                        secs[cur_k] += ln + "\n"

                m_line = secs.get("MODEL", "").strip()
                if m_line and "|" in m_line:
                    parts = [x.strip() for x in m_line.split("|")]
                    if parts[0]:
                        tel["model"] = parts[0]
                    if len(parts) > 1 and parts[1]:
                        tel["android_version"] = " ".join(parts[1:])

                bat_txt = secs.get("BAT", "")
                if bat_txt:
                    m_lvl = re.search(r"level:\s*(\d+)", bat_txt)
                    if m_lvl:
                        tel["battery_level"] = int(m_lvl.group(1))
                    m_tmp = re.search(r"temperature:\s*(\d+)", bat_txt)
                    if m_tmp:
                        tel["temp_c"] = round(int(m_tmp.group(1)) / 10.0, 1)
                    wireless_p = "Wireless powered: true" in bat_txt
                    usb_p = "USB powered: true" in bat_txt
                    ac_p = "AC powered: true" in bat_txt
                    if wireless_p:
                        tel["plugged"] = "WIRELESS"
                        tel["charging"] = True
                    elif usb_p:
                        tel["plugged"] = "USB"
                        tel["charging"] = True
                    elif ac_p:
                        tel["plugged"] = "AC"
                        tel["charging"] = True
                    else:
                        tel.setdefault("charging", False)

                pwr_txt = secs.get("PWR", "")
                m_wk = re.search(r"mWakefulness=(\w+)", pwr_txt)
                if m_wk:
                    tel["wakefulness"] = m_wk.group(1)

                fg_txt = secs.get("FG", "")
                m_fg = re.search(r"([a-zA-Z0-9_.]+\/[a-zA-Z0-9_.$-]+)", fg_txt)
                if m_fg:
                    tel["foreground"] = m_fg.group(1)

                db_txt = secs.get("DB", "").strip()
                if db_txt.startswith("{"):
                    try:
                        db_obj = json.loads(db_txt)
                        ble_peers = {}
                        for k, v in db_obj.items():
                            if isinstance(v, dict) and "ema_rssi" in v:
                                ble_peers[k] = {
                                    "proximal": bool(v.get("proximal")),
                                    "ema_rssi": v.get("ema_rssi"),
                                }
                        tel["deskbeacon"] = {
                            "wireless_docked": bool(db_obj.get("wireless_docked")),
                            "screen_on": bool(db_obj.get("screen_on")),
                            "device_unlocked": bool(db_obj.get("device_unlocked")),
                            "ble": ble_peers,
                        }
                    except Exception:
                        pass

                tel["adb_serial"] = serial
                tel["adb_transport"] = "usb" if is_usb else "wireless"
                tel["source"] = (tel.get("source") + "+adb") if tel.get("source") else "adb"
        except Exception:
            pass

    # Fallback to Termux SSH if neither HTTP /status nor ADB returned battery
    if tel.get("battery_level") is None and ep.get("ssh_ok"):
        host, ssh_port, _, _ = _mobile_host_and_ports(meta)
        px_cfg = _load_pixel_cfg()
        user = (meta.get("termux_user") or px_cfg.get("termux_user") or "").strip()
        ssh_target = f"{user}@{host}" if user else (meta.get("ssh") or host)
        ssh_cmd = [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=4",
            "-p", str(ssh_port),
        ]
        mesh_key = Path.home() / ".ssh" / "id_ed25519_mesh"
        if mesh_key.exists():
            ssh_cmd.extend(["-i", str(mesh_key)])
        ssh_cmd.extend([
            ssh_target,
            "termux-battery-status 2>/dev/null; echo '---WIFI---'; termux-wifi-connectioninfo 2>/dev/null",
        ])
        try:
            proc = subprocess.run(
                ssh_cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=6.0,
                encoding="utf-8",
                errors="replace",
                **_no_window_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout:
                parts = proc.stdout.split("---WIFI---")
                pay: dict = {}
                try:
                    pay["battery"] = json.loads(parts[0].strip())
                except Exception:
                    pass
                if len(parts) > 1:
                    try:
                        pay["wifi"] = json.loads(parts[1].strip())
                    except Exception:
                        pass
                tel.update(_normalize_status_http_telemetry(pay))
                tel["source"] = "termux_ssh"
        except Exception:
            pass

    tel["probed_at"] = datetime.now(timezone.utc).isoformat()
    with _MOBILE_CACHE_LOCK:
        _MOBILE_TEL_CACHE[pname] = {"ts": time.time(), "data": dict(tel)}
    return tel


def _build_mobile_peer_snapshot(
    cfg: dict,
    mesh_token: str,
    pname: str,
    meta: dict,
    desktop_peers: dict[str, dict],
    ts_by_ip: dict[str, dict],
    force_endpoints: bool = False,
) -> dict:
    host, ssh_port, status_port, portal_port = _mobile_host_and_ports(meta)
    ts_ip = (meta.get("tailscale_ip") or host or "").strip()
    ts_info = ts_by_ip.get(ts_ip) or {}
    ep = _probe_mobile_endpoints(pname, meta, mesh_token, force=force_endpoints)

    usb_hosts: list[str] = []
    wireless_adb_hosts: list[str] = []
    scrcpy_hosts: list[str] = []
    for dname, dp in desktop_peers.items():
        mlinks = (dp.get("mobile_links") or {}).get(pname)
        if not isinstance(mlinks, dict):
            continue
        if mlinks.get("usb_attached"):
            usb_hosts.append(dname)
        if mlinks.get("wireless_adb"):
            wireless_adb_hosts.append(dname)
        if mlinks.get("scrcpy_active"):
            scrcpy_hosts.append(dname)

    with _MOBILE_CACHE_LOCK:
        tel = dict((_MOBILE_TEL_CACHE.get(pname) or {}).get("data") or {})

    # Count bidirectional events across desktop peers (without duplicating events in snap["peers"])
    cut_1h = datetime.fromtimestamp(time.time() - 3600, tz=timezone.utc).isoformat()
    cut_24h = datetime.fromtimestamp(time.time() - 86400, tz=timezone.utc).isoformat()
    inbound_24h = 0
    outbound_24h = 0
    last_hour = 0
    errors_24h = 0
    for dp in desktop_peers.values():
        for ev in dp.get("recent") or []:
            src = (ev.get("source_peer") or "").lower()
            dst = (ev.get("target_peer") or "").lower()
            if src != pname.lower() and dst != pname.lower():
                continue
            ts_str = str(ev.get("started_at") or "")
            if ts_str >= cut_1h:
                last_hour += 1
            if ts_str >= cut_24h:
                if src == pname.lower():
                    inbound_24h += 1
                if dst == pname.lower():
                    outbound_24h += 1
                if ev.get("status") in ("error", "timeout", "killed"):
                    errors_24h += 1

    online = bool(
        usb_hosts
        or wireless_adb_hosts
        or ts_info.get("online")
        or ep.get("ssh_ok")
        or ep.get("status_http_ok")
        or ep.get("portal_ok")
    )
    rtt_ms = ep.get("status_rtt_ms") if ep.get("status_rtt_ms") is not None else ep.get("ssh_rtt_ms")

    agy_info = ep.get("agy_payload") or tel.get("agy") or {}
    agy_ver = _clean_agy_version(agy_info.get("version")) if isinstance(agy_info, dict) else ""

    return {
        "peer": pname,
        "peer_type": "mobile",
        "is_self": False,
        "online": online,
        "legacy": False,
        "rtt_ms": rtt_ms,
        "os": "android",
        "model": tel.get("model") or meta.get("model") or "Android",
        "android_version": tel.get("android_version") or "",
        "tailscale_ip": ts_ip,
        "tailscale_dns": meta.get("tailscale_dns") or ts_info.get("dns_name") or "",
        "ssh_alias": meta.get("ssh") or pname,
        "daemon_version": ep.get("status_service") or "sovereigndeck",
        "agy_version": agy_ver or None,
        "agy": agy_info if isinstance(agy_info, dict) else {},
        "uptime_seconds": tel.get("uptime_seconds"),
        "tailscale": ts_info,
        "transports": {
            "usb_hosts": sorted(usb_hosts),
            "wireless_adb_hosts": sorted(wireless_adb_hosts),
            "scrcpy_hosts": sorted(scrcpy_hosts),
            "ssh": bool(ep.get("ssh_ok")),
            "ssh_port": ssh_port,
            "status_http": bool(ep.get("status_http_ok")),
            "status_port": status_port,
            "status_service": ep.get("status_service"),
            "portal": bool(ep.get("portal_ok")),
            "portal_port": portal_port,
        },
        "telemetry": tel,
        "settings": {},
        "active": [],
        "recent": [],
        "stats": {
            "last_hour": last_hour,
            "inbound_24h": inbound_24h,
            "outbound_24h": outbound_24h,
            "errors_24h": errors_24h,
        },
        "ssh": {
            "active_sessions": [],
            "connections": [],
            "recent_logins": [],
            "termux_sessions": tel.get("ssh_sessions"),
        },
        "inbox": [],
    }


def _run_mobile_action(cfg: dict, mesh_token: str, self_name: str, pname: str, meta: dict, args: dict) -> dict:
    action = (args.get("action") or "").strip().lower()
    host, ssh_port, status_port, _ = _mobile_host_and_ports(meta)
    px_cfg = _load_pixel_cfg()

    if action in ("flex_display", "full_mirror"):
        scrcpy_bin = _resolve_scrcpy()
        adb_bin = _resolve_pinned_adb()
        if not scrcpy_bin:
            return {"ok": False, "error": "scrcpy not found on this workstation"}
        serial, _ = _resolve_local_adb_serial_for_peer(meta)
        cmd = [scrcpy_bin]
        if serial:
            cmd.extend(["-s", serial])
        if IS_MACOS:
            # PG32UCDP 240Hz OLED flicker-free pipeline on macOS
            cmd.extend(["--video-codec=h264", "--hwdec=disabled", "--render-driver=opengl"])
        elif IS_WINDOWS:
            cmd.extend(["--video-codec=av1"])
        else:
            cmd.extend(["--video-codec=h264"])
        if action == "flex_display":
            cmd.extend(["--new-display=1920x1080/320", "--no-audio"])
            pkg = (args.get("app_package") or "").strip()
            if pkg:
                cmd.append(f"--start-app={pkg}")
        else:
            if args.get("screen_off", True):
                cmd.append("--turn-screen-off")
            cmd.append("--stay-awake")
        env = os.environ.copy()
        if adb_bin:
            env["ADB"] = adb_bin
        popen_kw: dict = {
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if IS_WINDOWS:
            popen_kw["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        else:
            popen_kw["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kw)
        return {"ok": True, "action": action, "peer": pname, "pid": proc.pid, "serial": serial or "auto", "host": self_name}

    if action == "ping_notify":
        title = (args.get("title") or "Peer Mesh Ping").strip()[:80]
        body = (args.get("body") or f"Ping from {self_name} Mesh Monitor ({datetime.now().strftime('%H:%M:%S')})").strip()[:240]
        # 1. Try authenticated SovereignDeck HTTP :1822/notify first (zero ADB, works over 5G Tailscale WAN; NEVER sends desktop mesh_token)
        if host:
            code, parsed, _, _ = _mobile_bridge_request(
                meta,
                mesh_token,
                "POST",
                "/notify",
                payload={"title": title, "body": body, "tag": "mesh-monitor"},
                timeout=3.0,
            )
            if 200 <= code < 300:
                return {"ok": True, "action": action, "transport": "sovereigndeck_http", "status": code, "title": title, "body": body}
        # 2. Fallback to local ADB cmd notification post
        adb_bin = _resolve_pinned_adb()
        serial, _ = _resolve_local_adb_serial_for_peer(meta)
        if adb_bin and serial:
            shell_cmd = f"cmd notification post -S bigtext -t {shlex.quote(title)} mesh-monitor {shlex.quote(body)}"
            proc = subprocess.run(
                [adb_bin, "-s", serial, "shell", shell_cmd],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=6.0,
                encoding="utf-8",
                errors="replace",
                **_no_window_kwargs(),
            )
            if proc.returncode == 0:
                return {"ok": True, "action": action, "transport": "adb", "serial": serial, "title": title, "body": body}
        # 3. Fallback to Termux SSH termux-notification
        if host:
            user = (meta.get("termux_user") or px_cfg.get("termux_user") or "").strip()
            ssh_target = f"{user}@{host}" if user else (meta.get("ssh") or host)
            ssh_cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-p", str(ssh_port)]
            mesh_key = Path.home() / ".ssh" / "id_ed25519_mesh"
            if mesh_key.exists():
                ssh_cmd.extend(["-i", str(mesh_key)])
            ssh_cmd.extend([ssh_target, f"termux-notification --id meshping --title {shlex.quote(title)} --content {shlex.quote(body)}"])
            proc = subprocess.run(ssh_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8.0, encoding="utf-8", errors="replace", **_no_window_kwargs())
            if proc.returncode == 0:
                return {"ok": True, "action": action, "transport": "termux_ssh", "title": title, "body": body}
        return {"ok": False, "action": action, "error": "Unable to deliver notification via HTTP :1821, ADB, or Termux SSH"}

    if action == "adb_usb_lockdown":
        adb_bin = _resolve_pinned_adb()
        serial, _ = _resolve_local_adb_serial_for_peer(meta)
        if not adb_bin or not serial:
            return {"ok": False, "action": action, "error": "No local ADB connection to lock down"}
        proc = subprocess.run(
            [adb_bin, "-s", serial, "usb"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=6.0,
            encoding="utf-8",
            errors="replace",
            **_no_window_kwargs(),
        )
        return {"ok": proc.returncode == 0, "action": action, "serial": serial, "output": (proc.stdout or proc.stderr or "").strip()}

    if action == "airpods_to_mac":
        mac_cmd = (
            '/opt/homebrew/bin/SwitchAudioSource -t input -s "MacBook Pro Microphone" >/dev/null 2>&1; '
            'MAC=$(/opt/homebrew/bin/blueutil --paired | grep -i "AirPods" | head -n1 | awk -F"address: |," \'{print $2}\'); '
            'if [ -n "$MAC" ]; then /opt/homebrew/bin/blueutil --connect "$MAC" && echo "Connected $MAC"; else echo "No paired AirPods found"; fi'
        )
        if IS_MACOS:
            proc = subprocess.run(["/bin/bash", "-lc", mac_cmd], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=12.0)
            return {"ok": proc.returncode == 0, "action": action, "host": self_name, "output": (proc.stdout or proc.stderr or "").strip()}
        # Delegate to darwin peer over Peer Mesh
        darwin_peers = [(n, m) for n, m in _daemon_peers(cfg) if (m.get("os") or "").lower() == "darwin"]
        if not darwin_peers:
            return {"ok": False, "action": action, "error": "No macOS peer configured in peers.json"}
        dname, dmeta = darwin_peers[0]
        res = _http_call(
            dmeta,
            mesh_token,
            "POST",
            "/v1/exec",
            payload={"command": mac_cmd, "timeout": 15},
            timeout=20,
            base_url_override=_peer_base_url(cfg, dname, dmeta),
            self_name=self_name,
            client="mesh-monitor",
            reason="airpods_to_mac",
        )
        return {"ok": bool(res.get("ok")), "action": action, "delegated_to": dname, "output": (res.get("stdout") or res.get("stderr") or "").strip()}

    if action == "airpods_to_pixel":
        if not host:
            return {"ok": False, "action": action, "error": "No host configured for Android peer"}
        hdrs = _mobile_http_headers(mesh_token)
        hdrs["Content-Type"] = "application/json; charset=utf-8"
        try:
            req = urllib.request.Request(
                f"http://{host}:{status_port}/airpods",
                data=json.dumps({"action": "connect"}).encode("utf-8"),
                headers=hdrs,
                method="POST",
            )
            with _open_url(req, timeout=4.0) as resp:
                return {"ok": True, "action": action, "status": resp.status, "output": resp.read().decode("utf-8", errors="replace")[:300]}
        except Exception as exc:
            return {"ok": False, "action": action, "error": f"Tasker HTTP :1821 /airpods unavailable ({exc})"}

    if action in ("sleep_screen", "wake_screen"):
        adb_bin = _resolve_pinned_adb()
        serial, _ = _resolve_local_adb_serial_for_peer(meta)
        if not adb_bin or not serial:
            return {"ok": False, "action": action, "error": "No local ADB connection"}
        kc = "223" if action == "sleep_screen" else "224"
        proc = subprocess.run(
            [adb_bin, "-s", serial, "shell", "input", "keyevent", kc],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5.0,
            encoding="utf-8",
            errors="replace",
            **_no_window_kwargs(),
        )
        return {"ok": proc.returncode == 0, "action": action, "serial": serial}

    if action == "agy_status":
        code, parsed, rtt_ms, err = _mobile_bridge_request(meta, mesh_token, "GET", "/agy/status", timeout=5.0)
        if code == 200 and isinstance(parsed, dict):
            parsed["version"] = _clean_agy_version(parsed.get("version"))
            return {"ok": True, "action": action, "peer": pname, "rtt_ms": rtt_ms, "agy": parsed}
        return {"ok": False, "action": action, "peer": pname, "status": code, "error": err or "agy status unavailable"}

    if action in ("agy_start", "agy_stop"):
        op = "start" if action == "agy_start" else "stop"
        code, parsed, rtt_ms, err = _mobile_bridge_request(
            meta,
            mesh_token,
            "POST",
            "/agy/remote-control",
            payload={"action": op},
            timeout=10.0,
        )
        if code == 200 and isinstance(parsed, dict):
            # Invalidate mobile endpoint cache so UI reflects new daemon state immediately
            with _MOBILE_CACHE_LOCK:
                _MOBILE_EP_CACHE.pop(pname, None)
            return {"ok": bool(parsed.get("ok", True)), "action": action, "peer": pname, "rtt_ms": rtt_ms, "result": parsed}
        return {"ok": False, "action": action, "peer": pname, "status": code, "error": err or f"agy {op} failed"}

    if action == "location":
        code, parsed, rtt_ms, err = _mobile_bridge_request(meta, mesh_token, "GET", "/location", timeout=8.0)
        if code == 200 and isinstance(parsed, dict):
            return {"ok": bool(parsed.get("ok", True)), "action": action, "peer": pname, "rtt_ms": rtt_ms, "location": parsed}
        return {"ok": False, "action": action, "peer": pname, "status": code, "error": err or "location unavailable"}

    if action == "tts_speak":
        text = str(args.get("text") or args.get("body") or "").strip()
        if not text:
            return {"ok": False, "action": action, "error": "text (or body) is required for tts_speak"}
        code, parsed, rtt_ms, err = _mobile_bridge_request(
            meta,
            mesh_token,
            "POST",
            "/tts/speak",
            payload={"text": text[:500]},
            timeout=8.0,
        )
        if code == 200 and isinstance(parsed, dict):
            return {"ok": bool(parsed.get("ok", True)), "action": action, "peer": pname, "rtt_ms": rtt_ms, "result": parsed}
        return {"ok": False, "action": action, "peer": pname, "status": code, "error": err or "tts_speak failed"}

    raise ValueError(f"Unsupported mobile action '{action}'")


def _run_peer_displays(cfg: dict, token: str, self_name: str, args: dict) -> dict:
    """Turn off or wake desktop mesh displays while keeping machines awake (remote-first anti-race order)."""
    action = (args.get("action") or "off").strip().lower()
    target = (args.get("target") or "all").strip().lower()
    keep_awake = bool(args.get("keep_awake", True))
    mute = bool(args.get("mute", False))
    dry_run = bool(args.get("dry_run", False))

    desktop = _daemon_peers(cfg)
    if target not in ("all", "both"):
        pname, pmeta = _resolve_peer(cfg, target)
        if (pmeta.get("os") or "").lower() == "android":
            raise ValueError("peer_displays only targets desktop peers; use peer_mobile_action for Android screens")
        targets = [(pname, pmeta)]
    else:
        # Exclude headless Linux servers (e.g. homelab-host LXC) from display sleep/wake fanout;
        # remote desktop peers first, self last (prevents PG32UCDP auto-input-switch wake race)
        display_peers = [
            x for x in desktop
            if not x[1].get("headless")
            and x[0] != "homelab-host"
            and (x[1].get("os") or "").lower() in ("windows", "darwin", "linux")
        ]
        targets = [x for x in display_peers if x[0] != self_name] + [x for x in display_peers if x[0] == self_name]

    def _cmd_for_os(os_name: str) -> str:
        low = (os_name or "").lower()
        if low == "windows":
            if action == "wake":
                return r'& "$env:USERPROFILE\.local\bin\display-off.exe" --wake'
            if action == "status":
                return r'& "$env:USERPROFILE\.local\bin\display-off.exe" --status'
            flags = ["--delay"]
            if keep_awake:
                flags.append("--keep-awake")
            if dry_run:
                flags.append("--dry-run")
            return r'& "$env:USERPROFILE\.local\bin\display-off.exe" ' + " ".join(flags)
        if low == "linux":
            if action == "wake":
                return "~/.local/bin/display-off --wake --json 2>/dev/null || hyprctl dispatch dpms on"
            if action == "status":
                return "~/.local/bin/display-off --status --json 2>/dev/null || hyprctl monitors -j | head -c 400"
            flags = ["--now"]
            if keep_awake:
                flags.append("--keep-awake")
            else:
                flags.append("--no-keep-awake")
            if dry_run:
                flags.extend(["--dry-run", "--json"])
                return (
                    "if [ -x ~/.local/bin/display-off ]; then "
                    "~/.local/bin/display-off " + " ".join(flags) + "; "
                    "else echo dry-run:hyprctl-dpms-off; fi"
                )
            mute_part = "wpctl set-mute @DEFAULT_AUDIO_SINK@ 1 2>/dev/null || true; " if mute else ""
            return (
                f"{mute_part}if [ -x ~/.local/bin/display-off ]; then "
                "~/.local/bin/display-off " + " ".join(flags) + "; "
                "else hyprctl dispatch dpms off; fi"
            )
        # macOS
        if action == "wake":
            return "~/.local/bin/display-off-kbd --wake 2>/dev/null || caffeinate -u -t 2"
        if action == "status":
            return "~/.local/bin/display-off-kbd --status 2>/dev/null || echo ok"
        flags = ["--no-legion", "--delay", "250", "--json"]
        if keep_awake:
            flags.append("--keep-awake")
        if not mute:
            flags.append("--no-mute")
        if dry_run:
            flags.append("--dry-run")
        return "~/.local/bin/desk-off " + " ".join(flags)

    def _send(pname: str, meta: dict) -> dict:
        cmd = _cmd_for_os(meta.get("os") or "")
        try:
            res = _http_call(
                meta,
                token,
                "POST",
                "/v1/exec",
                payload={"command": cmd, "timeout": 20},
                timeout=25,
                base_url_override=_peer_base_url(cfg, pname, meta),
                self_name=self_name,
                client="desk-off",
                reason=f"peer_displays:{action}",
            )
            return {
                "ok": bool(res.get("ok")),
                "returncode": res.get("returncode"),
                "stdout": (res.get("stdout") or "").strip()[:500],
                "stderr": (res.get("stderr") or "").strip()[:300],
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # Remote peers together, so one that sleeps does not delay the rest; this machine still goes last.
    remote = [x for x in targets if x[0] != self_name]
    results = {}
    if remote:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(remote)) as pool:
            results.update(zip([n for n, _ in remote], pool.map(lambda x: _send(*x), remote)))
    for pname, meta in targets:
        if pname == self_name:
            results[pname] = _send(pname, meta)
    return {"ok": any(r.get("ok") for r in results.values()), "action": action, "target": target, "keep_awake": keep_awake, "results": results}


def _fetch_peer_snapshot(
    cfg: dict,
    token: str,
    pname: str,
    meta: dict,
    limit: int = 60,
    include_ssh: bool = True,
    category: str = "",
    hide_noise: bool = False,
) -> dict:
    self_name = cfg.get("self") or socket.gethostname()
    base = _peer_base_url(cfg, pname, meta)
    t0 = time.time()
    try:
        q_params: dict = {
            "limit": limit,
            "include_ssh": "1" if include_ssh else "0",
        }
        if category:
            q_params["category"] = category
        if hide_noise:
            q_params["hide_noise"] = "1"
        q = urllib.parse.urlencode(q_params)
        act = _http_call(
            meta,
            token,
            "GET",
            f"/v1/activity?{q}",
            timeout=6,
            base_url_override=base,
            self_name=self_name,
            client="mesh-monitor",
            silent=True,
        )
        rtt = int((time.time() - t0) * 1000)
        inbox_msgs = []
        try:
            ib = _http_call(
                meta,
                token,
                "GET",
                "/v1/inbox/list?limit=15",
                timeout=4,
                base_url_override=base,
                self_name=self_name,
                client="mesh-monitor",
                silent=True,
            )
            inbox_msgs = ib.get("messages") or []
        except Exception:
            pass

        # Trim previews to stay comfortably below 1 MiB trajectory cap
        recent = []
        for ev in act.get("recent") or []:
            ev_copy = dict(ev)
            ev_copy["target_peer"] = ev_copy.get("target_peer") or pname
            if len(ev_copy.get("stdout_preview") or "") > 2500:
                ev_copy["stdout_preview"] = ev_copy["stdout_preview"][:2500] + "\n...[truncated in preview]"
            if len(ev_copy.get("stderr_preview") or "") > 1500:
                ev_copy["stderr_preview"] = ev_copy["stderr_preview"][:1500] + "\n...[truncated in preview]"
            recent.append(ev_copy)
        active = []
        for job in act.get("active") or []:
            j_copy = dict(job)
            j_copy["target_peer"] = j_copy.get("target_peer") or pname
            active.append(j_copy)

        return {
            "peer": pname,
            "peer_type": "desktop",
            "is_self": pname == self_name,
            "online": True,
            "legacy": False,
            "rtt_ms": rtt,
            "os": act.get("os") or meta.get("os"),
            "daemon_version": act.get("daemon_version", SERVER_VERSION),
            "pid": act.get("pid"),
            "uptime_seconds": act.get("uptime_seconds"),
            "settings": act.get("settings") or {"notify_mode": "off"},
            "active": active,
            "recent": recent,
            "stats": act.get("stats") or {},
            "ssh": act.get("ssh") or {"active_sessions": [], "connections": [], "recent_logins": []},
            "mobile_links": act.get("mobile_links") or {},
            "inbox": inbox_msgs,
        }
    except Exception as exc:
        # Check if legacy v1.0 daemon is running (/v1/status works, /v1/activity 404s)
        if "HTTP 404" in str(exc):
            try:
                st = _http_call(
                    meta,
                    token,
                    "GET",
                    "/v1/status",
                    timeout=5,
                    base_url_override=base,
                    self_name=self_name,
                    client="mesh-monitor",
                    silent=True,
                )
                return {
                    "peer": pname,
                    "peer_type": "desktop",
                    "is_self": pname == self_name,
                    "online": True,
                    "legacy": True,
                    "rtt_ms": int((time.time() - t0) * 1000),
                    "os": st.get("os") or meta.get("os"),
                    "daemon_version": "1.0.0 (upgrade pending)",
                    "pid": st.get("pid"),
                    "uptime_seconds": st.get("uptime_seconds"),
                    "settings": {"notify_mode": "off"},
                    "active": [],
                    "recent": [],
                    "stats": {},
                    "ssh": {"active_sessions": [], "connections": [], "recent_logins": []},
                    "mobile_links": st.get("mobile_links") or {},
                    "inbox": [],
                }
            except Exception:
                pass
        return {
            "peer": pname,
            "peer_type": "desktop",
            "is_self": pname == self_name,
            "online": False,
            "legacy": False,
            "os": meta.get("os"),
            "error": str(exc),
            "active": [],
            "recent": [],
            "stats": {},
            "ssh": {"active_sessions": [], "connections": [], "recent_logins": []},
            "mobile_links": {},
            "inbox": [],
        }


def build_monitor_snapshot(
    cfg: dict,
    token: str,
    target: str = "all",
    limit: int = 60,
    include_ssh: bool = True,
    category: str = "",
    hide_noise: bool = False,
    force_mobile: bool = False,
) -> dict:
    self_name = cfg.get("self") or socket.gethostname()
    desktop_list = _daemon_peers(cfg)
    mobile_list = _mobile_peers(cfg)

    selected_desktop = desktop_list
    selected_mobile = mobile_list
    if target and target not in ("all", "both"):
        pname, meta = _resolve_peer(cfg, target)
        if (meta.get("os") or "").lower() == "android":
            # Keep desktop_list so mobile peer gets aggregated USB links & bidirectional activity
            selected_desktop = desktop_list
            selected_mobile = [(pname, meta)]
        else:
            selected_desktop = [(pname, meta)]
            selected_mobile = []

    desktop_data: dict[str, dict] = {}
    ts_by_ip: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(selected_desktop) + 1)) as pool:
        futs = {
            pool.submit(
                _fetch_peer_snapshot,
                cfg,
                token,
                pname,
                meta,
                limit,
                include_ssh,
                category,
                hide_noise,
            ): pname
            for pname, meta in selected_desktop
        }
        ts_fut = pool.submit(_get_tailscale_by_ip, force_mobile) if selected_mobile else None
        for fut in concurrent.futures.as_completed(futs):
            pname = futs[fut]
            try:
                desktop_data[pname] = fut.result()
            except Exception as exc:
                desktop_data[pname] = {"peer": pname, "peer_type": "desktop", "online": False, "error": str(exc), "active": [], "recent": [], "mobile_links": {}}
        if ts_fut is not None:
            try:
                ts_by_ip = ts_fut.result()
            except Exception:
                ts_by_ip = {}

    mobile_data: dict[str, dict] = {}
    if selected_mobile:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(selected_mobile))) as pool:
            mfuts = {
                pool.submit(
                    _build_mobile_peer_snapshot,
                    cfg,
                    token,
                    pname,
                    meta,
                    desktop_data,
                    ts_by_ip,
                    force_mobile,
                ): pname
                for pname, meta in selected_mobile
            }
            for fut in concurrent.futures.as_completed(mfuts):
                pname = mfuts[fut]
                try:
                    mobile_data[pname] = fut.result()
                except Exception as exc:
                    mobile_data[pname] = {
                        "peer": pname,
                        "peer_type": "mobile",
                        "os": "android",
                        "online": False,
                        "error": str(exc),
                        "active": [],
                        "recent": [],
                        "transports": {},
                        "telemetry": {},
                        "stats": {},
                        "ssh": {"active_sessions": [], "connections": [], "recent_logins": []},
                        "inbox": [],
                    }

    # Order: self desktop first, other desktop peers alphabetical, then mobile edge peers alphabetical
    ordered: dict[str, dict] = {}
    if self_name in desktop_data:
        ordered[self_name] = desktop_data[self_name]
    for k in sorted(desktop_data.keys()):
        if k not in ordered:
            ordered[k] = desktop_data[k]
    for k in sorted(mobile_data.keys()):
        ordered[k] = mobile_data[k]

    peers_cfg = cfg.get("peers") or {}
    cfg_lan_ips = hcfg.get_peer_lan_ips()
    for pname, pobj in ordered.items():
        pmeta = peers_cfg.get(pname) or {}
        tel_ip = ((pobj.get("telemetry") or {}).get("lan_ip") or "").strip()
        cfg_ip = (pmeta.get("lan_ip") or cfg_lan_ips.get(pname) or "").strip()
        pobj["lan_ip"] = tel_ip or cfg_ip
        if not pobj.get("tailscale_ip") and pmeta.get("tailscale_ip"):
            pobj["tailscale_ip"] = pmeta.get("tailscale_ip")

    total_active = sum(len(p.get("active") or []) for p in ordered.values())
    total_ssh = sum(len((p.get("ssh") or {}).get("active_sessions") or []) for p in ordered.values())
    peers_online = sum(1 for p in ordered.values() if p.get("online"))
    return {
        "ok": True,
        "configured": True,
        "self": self_name,
        "server_version": SERVER_VERSION,
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "peers_online": peers_online,
        "peers_total": len(ordered),
        "total_active_jobs": total_active,
        "total_active_ssh": total_ssh,
        "peers": ordered,
    }


def get_safe_mesh_snapshot(
    target: str = "all",
    limit: int = 60,
    include_ssh: bool = True,
    category: str = "",
    hide_noise: bool = False,
    force_mobile: bool = False,
) -> dict:
    try:
        cfg, token = _load_config()
        return build_monitor_snapshot(
            cfg,
            token,
            target=target,
            limit=limit,
            include_ssh=include_ssh,
            category=category,
            hide_noise=hide_noise,
            force_mobile=force_mobile,
        )
    except Exception as exc:
        return {
            "ok": False,
            "configured": False,
            "error": str(exc),
            "self": socket.gethostname(),
            "server_version": SERVER_VERSION,
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "peers_online": 0,
            "peers_total": 0,
            "total_active_jobs": 0,
            "total_active_ssh": 0,
            "peers": {},
        }


def format_mesh_summary_lines(snap: dict) -> list[str]:
    lines: list[str] = []
    for pname, pinfo in (snap.get("peers") or {}).items():
        if pinfo.get("peer_type") == "mobile":
            tr = pinfo.get("transports") or {}
            tel = pinfo.get("telemetry") or {}
            chips = []
            if tr.get("usb_hosts"):
                chips.append("USB@" + ",".join(tr["usb_hosts"]))
            if tr.get("ssh"):
                chips.append("SSH")
            if tr.get("status_http"):
                chips.append(f":{tr.get('status_port', 1822)}")
            if tr.get("portal"):
                chips.append("Portal")
            agy = pinfo.get("agy") or tel.get("agy") or {}
            if isinstance(agy, dict) and agy.get("binary_present"):
                aver = _clean_agy_version(agy.get("version"))
                ast = "active" if agy.get("daemon_running") else ("ready" if agy.get("authenticated") else "sign-in")
                chips.append(f"agy{(' v' + aver) if aver else ''} ({ast})")
            bat = f", {tel['battery_level']}%" if tel.get("battery_level") is not None else ""
            rtt_s = f", {pinfo['rtt_ms']}ms" if pinfo.get("rtt_ms") is not None else ""
            state = "online" if pinfo.get("online") else "offline"
            lines.append(f"{pname} (Android {state}{rtt_s}{bat}): {' · '.join(chips) or 'passive'}")
        elif not pinfo.get("online"):
            lines.append(f"{pname}: offline ({pinfo.get('error', 'unreachable')})")
        else:
            lines.append(
                f"{pname} (v{pinfo.get('daemon_version')}, {pinfo.get('rtt_ms')}ms): "
                f"{len(pinfo.get('active') or [])} running, "
                f"{len((pinfo.get('ssh') or {}).get('active_sessions') or [])} active SSH, "
                f"{len(pinfo.get('recent') or [])} recent events"
            )
    return lines


TOOLS = [
    {
        "name": "open_mesh_monitor",
        "description": "Open the Peer Mesh Live Monitor view inside Homelab (side pane or sidebar) to inspect live in-flight commands, agy prompts, file reads/writes, streaming terminal output, mobile edge peers, active SSH sessions, and audit history across all mesh peers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Optional peer filter: 'all' (default), or any configured peer name (desktop or Android mobile peer)."},
                "limit": {"type": "integer", "description": "Max recent events per peer (default 60)."},
                "force_mobile": {"type": "boolean", "description": "Bypass 60s endpoint cache for mobile edge peers (default false)."},
            },
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
        },
    },
    {
        "name": "mesh_snapshot",
        "description": "App-only fast live refresh snapshot for the Peer Mesh Monitor view inside Homelab.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "limit": {"type": "integer"},
                "force_mobile": {"type": "boolean"},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "peer_activity",
        "description": "Inspect what is currently running and what recently ran over the Antigravity Peer Mesh and OpenSSH on a peer machine (defaults to local machine if peer omitted, or 'all' for all configured daemon peers).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name from peers.json (e.g. 'win-host', 'mac-host', 'linux-host', or 'all'). Defaults to local host."},
                "limit": {"type": "integer", "description": "Max recent events to return (default 30)."},
                "category": {"type": "string", "description": "Optional category filter: agent-exec, agent-ask, plugin-sync, display-desk, cortex-sync, file-io, handoff, health."},
                "hide_noise": {"type": "boolean", "description": "Hide background cortex-sync & health checks (default false)."},
                "include_ssh": {"type": "boolean", "description": "Include live SSH sessions and recent OpenSSH peer logins (default true)."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_cancel_job",
        "description": "Terminate/cancel a currently running remote command or agy job on a mesh peer by its job ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer where the job is running (e.g. 'win-host', 'mac-host', 'linux-host')."},
                "job_id": {"type": "string", "description": "Active job ID (e.g. 'job-a1b2c3d4e5')."},
            },
            "required": ["peer", "job_id"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_monitor_settings",
        "description": "Get or update Peer Mesh Monitor settings on a peer (e.g. non-activating desktop HUD notification mode: 'off', 'interactive', or 'all').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer (defaults to local machine)."},
                "notify_mode": {"type": "string", "enum": ["off", "interactive", "all"], "description": "Optional new desktop HUD alert mode."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_list",
        "description": "List all configured Antigravity mesh peers and check live reachability, RTT, OS, daemon version, active job count, and agy version.",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_status",
        "description": "Fetch live health, OS, agy version, runtimes, plugins count, active jobs, and project paths from any mesh peer (desktop/server e.g. 'win-host', 'mac-host', 'homelab-host', or Android mobile peer 'android-phone' via SovereignDeck :1822).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name (e.g. 'win-host', 'mac-host', 'homelab-host', 'android-phone')."},
            },
            "required": ["peer"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_ask",
        "description": "Delegate a prompt or coordinate directly with a peer machine's Antigravity agent (`agy -p`) across Windows, macOS, Linux (`homelab-host`), or Android (`android-phone` native embedded SovereignDeck `libagy.so`). Supports multi-turn threads via conversation_id on desktop/server peers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name (e.g. 'win-host', 'mac-host', 'homelab-host', 'android-phone')."},
                "prompt": {"type": "string", "description": "Task or question for the peer Antigravity agent."},
                "cwd": {"type": "string", "description": "Optional working directory path on the peer machine."},
                "conversation_id": {"type": "string", "description": "Optional conversation ID to resume a multi-turn coordination thread."},
                "model": {"type": "string", "description": "Optional model override on the peer."},
                "effort": {"type": "string", "description": "Optional reasoning effort (low|medium|high|xhigh|max)."},
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 180, max 600)."},
            },
            "required": ["peer", "prompt"],
        },
    },
    {
        "name": "peer_exec",
        "description": "Execute a command on a peer machine inside its interactive desktop session (falls back to SSH only when the daemon could not be contacted at all; a command that may have started is never repeated).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name."},
                "command": {"type": "string", "description": "Shell command to run on the peer."},
                "cwd": {"type": "string", "description": "Optional working directory on the peer."},
                "shell": {
                    "type": "string",
                    "enum": ["auto", "powershell", "pwsh", "bash", "cmd", "zsh", "sh"],
                    "description": "Optional shell: auto, powershell, pwsh, bash, cmd, zsh, sh.",
                },
                "transport": {
                    "type": "string",
                    "enum": ["auto", "ssh"],
                    "description": "auto (default): mesh daemon first. ssh: skip the daemon, for example when it is down behind tailscale serve.",
                },
                "timeout": {"type": "integer", "description": "Timeout in seconds (default 60, max 300)."},
            },
            "required": ["peer", "command"],
        },
    },
    {
        "name": "peer_read_file",
        "description": "Read a file or list a directory on a peer machine.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name."},
                "path": {"type": "string", "description": "Absolute or ~-relative path on the peer."},
            },
            "required": ["peer", "path"],
        },
    },
    {
        "name": "peer_write_file",
        "description": "Create or overwrite a text file on a peer machine (parent directories created automatically).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name."},
                "path": {"type": "string", "description": "Destination file path on the peer."},
                "content": {"type": "string", "description": "UTF-8 file contents."},
            },
            "required": ["peer", "path", "content"],
        },
    },
    {
        "name": "peer_plugins",
        "description": "List all Antigravity plugins installed on a peer machine with version and enabled state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name."},
            },
            "required": ["peer"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_sync_plugin",
        "description": "Push a local Antigravity plugin to a peer machine, auto-normalizing mcp_config.json and hooks.json for macOS/Windows/Linux and optionally enabling it in config.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "plugin_name": {"type": "string", "description": "Folder name under local ~/.gemini/config/plugins/."},
                "target_peer": {"type": "string", "description": "Destination peer name."},
                "enable": {"type": "boolean", "description": "Enable plugin in target config.json (default true)."},
            },
            "required": ["plugin_name", "target_peer"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_handoff",
        "description": "Post or read async project coordination handoff notes on a peer machine's inbox.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name."},
                "action": {"type": "string", "enum": ["post", "list"], "description": "Post a new handoff note or list recent notes."},
                "project": {"type": "string", "description": "Project tag (e.g. PhysProof, ClaudeUsageWin, mesh)."},
                "title": {"type": "string", "description": "Short note title (for action=post)."},
                "body": {"type": "string", "description": "Handoff details (for action=post)."},
                "conversation_id": {"type": "string", "description": "Optional related conversation ID."},
            },
            "required": ["peer", "action"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_displays",
        "description": "Turn off or wake desktop mesh displays while keeping machines awake (OS system-awake assertions, audio unmuted by default), or inspect guard status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["off", "wake", "status"], "description": "Display action (default 'off')."},
                "target": {"type": "string", "description": "Mesh target: 'all' (default, remote-first), or a desktop peer name."},
                "keep_awake": {"type": "boolean", "description": "Keep machines awake while displays stay off (default true)."},
                "mute": {"type": "boolean", "description": "Also mute desk audio when turning off displays (default false)."},
                "dry_run": {"type": "boolean", "description": "Dry-run check without sleeping displays (default false)."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_mobile_probe",
        "description": "Run an on-demand battery-safe deep telemetry probe on an Android mobile edge peer: checks Tailscale, USB/wireless ADB, SSH :8022, HTTP :1822 /status, battery %, charging/dock state, Wi-Fi SSID, wakefulness, foreground app, and BLE proximity.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Android peer name from peers.json (defaults to first configured Android peer)."},
                "force": {"type": "boolean", "description": "Bypass cache and perform a live probe now (default true)."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_mobile_action",
        "description": "Execute a quick Mesh Monitor action for an Android mobile edge peer: flex_display, full_mirror, ping_notify, adb_usb_lockdown, airpods_to_mac, airpods_to_pixel, sleep_screen, wake_screen, agy_status, agy_start, agy_stop, location, or tts_speak.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Android peer name from peers.json (defaults to first configured Android peer)."},
                "action": {
                    "type": "string",
                    "enum": [
                        "flex_display", "full_mirror", "ping_notify", "adb_usb_lockdown",
                        "airpods_to_mac", "airpods_to_pixel", "sleep_screen", "wake_screen",
                        "agy_status", "agy_start", "agy_stop", "location", "tts_speak",
                    ],
                    "description": "Quick mobile action to run.",
                },
                "title": {"type": "string", "description": "Optional notification title for ping_notify."},
                "body": {"type": "string", "description": "Optional notification body for ping_notify (or text for tts_speak)."},
                "text": {"type": "string", "description": "Text to speak aloud on Pixel for tts_speak."},
                "app_package": {"type": "string", "description": "Optional Android package name for flex_display."},
                "screen_off": {"type": "boolean", "description": "Keep phone screen off during full_mirror (default true)."},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
]


def _load_ui_html() -> str:
    env_path = os.environ.get("PEER_MESH_MONITOR_HTML", "").strip()
    p = Path(env_path) if env_path else UI_HTML_PATH
    if p.exists():
        return p.read_text(encoding="utf-8", errors="replace")
    return "<!doctype html><html><body><h3>monitor_ui.html missing</h3></body></html>"


def _probe_peer_for_list(cfg: dict, token: str, self_name: str, pname: str, meta: dict) -> tuple[str, dict]:
    if not isinstance(meta, dict):
        return pname, {"online": False, "is_self": pname == self_name, "error": "invalid peer entry"}
    if (meta.get("os") or "").lower() == "android":
        ep = _probe_mobile_endpoints(pname, meta, token, force=False)
        ts_map = _get_tailscale_by_ip(force=False)
        ts_info = ts_map.get((meta.get("tailscale_ip") or "").strip()) or {}
        adb_ser, is_usb = _resolve_local_adb_serial_for_peer(meta)
        online = bool(adb_ser or ts_info.get("online") or ep.get("ssh_ok") or ep.get("status_http_ok") or ep.get("portal_ok"))
        agy_pay = ep.get("agy_payload") if isinstance(ep.get("agy_payload"), dict) else {}
        return pname, {
            "online": online,
            "peer_type": "mobile",
            "is_self": False,
            "os": "android",
            "model": meta.get("model") or "Android",
            "rtt_ms": ep.get("status_rtt_ms") if ep.get("status_rtt_ms") is not None else ep.get("ssh_rtt_ms"),
            "agy_version": _clean_agy_version(agy_pay.get("version")) or None,
            "agy_authenticated": bool(agy_pay.get("authenticated")) if agy_pay else None,
            "agy_daemon_running": bool(agy_pay.get("daemon_running")) if agy_pay else None,
            "transports": {
                "usb": is_usb,
                "adb_serial": adb_ser,
                "tailscale_online": bool(ts_info.get("online")),
                "tailscale_direct": bool(ts_info.get("direct")),
                "ssh": bool(ep.get("ssh_ok")),
                "status_http": bool(ep.get("status_http_ok")),
                "status_port": ep.get("status_port"),
                "portal": bool(ep.get("portal_ok")),
            },
        }
    if pname != self_name and not (meta.get("url") or "").strip():
        return pname, {
            "online": False,
            "is_self": False,
            "daemon": False,
            "os": meta.get("os"),
            "note": "Non-daemon peer (no daemon URL configured)",
        }
    t0 = time.time()
    try:
        st = _http_call(
            meta,
            token,
            "GET",
            "/v1/status",
            timeout=8,
            base_url_override=_peer_base_url(cfg, pname, meta),
            self_name=self_name,
            client="peer-mesh-mcp",
            silent=True,
        )
        return pname, {
            "online": True,
            "rtt_ms": int((time.time() - t0) * 1000),
            "is_self": pname == self_name,
            "os": st.get("os"),
            "daemon_version": st.get("daemon_version", "1.0.0"),
            "active_job_count": st.get("active_job_count", 0),
            "agy_version": st.get("agy_version"),
            "plugin_count": st.get("plugin_count"),
            "projects": st.get("projects"),
        }
    except Exception as exc:
        return pname, {"online": False, "is_self": pname == self_name, "os": meta.get("os"), "error": str(exc)}


def _tool_resp(res: dict) -> dict:
    return {
        "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
        "structuredContent": res,
        "isError": res.get("ok") is False,
    }


def handle_tool(name: str, args: dict) -> dict:
    cfg, token = _load_config()
    self_name = cfg.get("self") or socket.gethostname()

    if name in ("open_mesh_monitor", "mesh_snapshot"):
        target = (args.get("target") or "all").strip()
        limit = max(10, min(int(args.get("limit") or 60), 150))
        force_mobile = bool(args.get("force_mobile", False))
        snap = build_monitor_snapshot(cfg, token, target="all" if name == "open_mesh_monitor" else target, limit=limit, include_ssh=True, force_mobile=force_mobile)
        if target and target not in ("all", "both"):
            snap["selected_peer"] = target
        lines = format_mesh_summary_lines(snap)
        return {
            "content": [{"type": "text", "text": "Mesh Monitor live snapshot:\n" + "\n".join(lines)}],
            "structuredContent": snap,
        }

    if name == "peer_displays":
        res = _run_peer_displays(cfg, token, self_name, args)
        return _tool_resp(res)

    if name == "peer_mobile_probe":
        mobiles = _mobile_peers(cfg)
        if not mobiles:
            raise ValueError("No Android mobile peer configured in ~/.config/antigravity-mesh/peers.json")
        req_peer = (args.get("peer") or "").strip()
        if req_peer:
            pname, meta = _resolve_peer(cfg, req_peer)
        else:
            pname, meta = mobiles[0]
        force = bool(args.get("force", True))
        tel = _deep_probe_mobile(cfg, token, pname, meta, force=force)
        snap = build_monitor_snapshot(cfg, token, target="all", limit=60, include_ssh=True, force_mobile=False)
        snap["probed_peer"] = pname
        snap["probed_telemetry"] = tel
        return {
            "content": [{"type": "text", "text": json.dumps({"ok": True, "peer": pname, "telemetry": tel}, indent=2, ensure_ascii=False)}],
            "structuredContent": snap,
        }

    if name == "peer_mobile_action":
        mobiles = _mobile_peers(cfg)
        if not mobiles:
            raise ValueError("No Android mobile peer configured in ~/.config/antigravity-mesh/peers.json")
        req_peer = (args.get("peer") or "").strip()
        if req_peer:
            pname, meta = _resolve_peer(cfg, req_peer)
        else:
            pname, meta = mobiles[0]
        res = _run_mobile_action(cfg, token, self_name, pname, meta, args)
        return _tool_resp(res)

    if name == "peer_activity":
        target = (args.get("peer") or self_name).strip()
        limit = max(1, min(int(args.get("limit") or 30), 200))
        include_ssh = bool(args.get("include_ssh", True))
        category = (args.get("category") or "").strip()
        hide_noise = bool(args.get("hide_noise", False))
        if target.lower() in ("all", "both"):
            snap = build_monitor_snapshot(
                cfg,
                token,
                target="all",
                limit=limit,
                include_ssh=include_ssh,
                category=category,
                hide_noise=hide_noise,
            )
            return _tool_resp(snap)
        pname, meta = _resolve_peer(cfg, target)
        q = urllib.parse.urlencode({
            "limit": limit,
            "category": category,
            "hide_noise": "1" if hide_noise else "0",
            "include_ssh": "1" if include_ssh else "0",
        })
        res = _http_call(
            meta,
            token,
            "GET",
            f"/v1/activity?{q}",
            timeout=10,
            base_url_override=_peer_base_url(cfg, pname, meta),
            self_name=self_name,
            client="mesh-monitor",
            silent=True,
        )
        return _tool_resp(res)

    if name == "peer_cancel_job":
        pname, meta = _resolve_peer(cfg, args["peer"])
        res = _http_call(
            meta,
            token,
            "POST",
            "/v1/activity/cancel",
            payload={"id": args["job_id"]},
            timeout=10,
            base_url_override=_peer_base_url(cfg, pname, meta),
            self_name=self_name,
            client="mesh-monitor",
        )
        return _tool_resp(res)

    if name == "peer_monitor_settings":
        target = (args.get("peer") or self_name).strip()
        pname, meta = _resolve_peer(cfg, target)
        base = _peer_base_url(cfg, pname, meta)
        if args.get("notify_mode"):
            res = _http_call(
                meta,
                token,
                "POST",
                "/v1/settings",
                payload={"notify_mode": args["notify_mode"]},
                timeout=8,
                base_url_override=base,
                self_name=self_name,
                client="mesh-monitor",
            )
        else:
            res = _http_call(
                meta,
                token,
                "GET",
                "/v1/settings",
                timeout=8,
                base_url_override=base,
                self_name=self_name,
                client="mesh-monitor",
                silent=True,
            )
        return _tool_resp(res)

    if name == "peer_list":
        peers_cfg = cfg.get("peers") or {}
        results_map: dict[str, dict] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(peers_cfg))) as pool:
            futs = [
                pool.submit(_probe_peer_for_list, cfg, token, self_name, pname, meta)
                for pname, meta in peers_cfg.items()
            ]
            for fut in concurrent.futures.as_completed(futs):
                pname, info = fut.result()
                results_map[pname] = info
        ordered = {k: results_map[k] for k in peers_cfg.keys() if k in results_map}
        return _tool_resp({"ok": True, "self": self_name, "peers": ordered})

    if name == "peer_status":
        pname, meta = _resolve_peer(cfg, args["peer"])
        if (meta.get("os") or "").lower() == "android":
            ep = _probe_mobile_endpoints(pname, meta, token, force=True)
            ts_map = _get_tailscale_by_ip(force=False)
            ts_ip = (meta.get("tailscale_ip") or ep.get("host") or "").strip()
            ts_info = ts_map.get(ts_ip) or {}
            adb_ser, is_usb = _resolve_local_adb_serial_for_peer(meta)
            st_pay = ep.get("status_payload") if isinstance(ep.get("status_payload"), dict) else {}
            agy_pay = ep.get("agy_payload") if isinstance(ep.get("agy_payload"), dict) else {}
            tel = _normalize_status_http_telemetry(st_pay) if st_pay else {}
            online = bool(ep.get("status_http_ok") or ts_info.get("online") or adb_ser or ep.get("ssh_ok"))
            return _tool_resp({
                "ok": online,
                "peer": pname,
                "peer_type": "mobile",
                "os": "android",
                "model": tel.get("model") or meta.get("model") or "Android",
                "service": ep.get("status_service") or "sovereigndeck",
                "rtt_ms": ep.get("status_rtt_ms"),
                "tailscale_ip": ts_ip,
                "tailscale": ts_info,
                "agy_version": _clean_agy_version(agy_pay.get("version")) or None,
                "agy": agy_pay,
                "telemetry": tel,
                "transports": {
                    "status_http": bool(ep.get("status_http_ok")),
                    "status_port": ep.get("status_port"),
                    "usb": is_usb,
                    "adb_serial": adb_ser,
                    "ssh": bool(ep.get("ssh_ok")),
                    "portal": bool(ep.get("portal_ok")),
                },
            })
        res = _http_call(
            meta,
            token,
            "GET",
            "/v1/status",
            timeout=15,
            base_url_override=_peer_base_url(cfg, pname, meta),
            self_name=self_name,
            client="peer-mesh-mcp",
        )
        return _tool_resp(res)

    if name == "peer_ask":
        pname, meta = _resolve_peer(cfg, args["peer"])
        timeout = min(max(int(args.get("timeout", 180)), 10), 600)
        if (meta.get("os") or "").lower() == "android":
            mob_timeout = min(timeout, 420)
            mob_payload: dict = {
                "prompt": args["prompt"],
                "timeout_s": mob_timeout,
            }
            if args.get("cwd"):
                mob_payload["cwd"] = args["cwd"]
            if args.get("model"):
                mob_payload["model"] = args["model"]
            if args.get("effort"):
                mob_payload["effort"] = args["effort"]
            code, parsed, rtt_ms, err = _mobile_bridge_request(
                meta,
                token,
                "POST",
                "/agy/prompt",
                payload=mob_payload,
                timeout=float(mob_timeout + 15),
            )
            if code == 200 and isinstance(parsed, dict):
                out_res = dict(parsed)
                out_res.setdefault("peer", pname)
                out_res.setdefault("transport", "sovereigndeck_native_agy")
                if rtt_ms is not None:
                    out_res.setdefault("rtt_ms", rtt_ms)
                return _tool_resp(out_res)
            return _tool_resp({
                "ok": False,
                "peer": pname,
                "transport": "sovereigndeck_native_agy",
                "status": code,
                "error": err or f"SovereignDeck /agy/prompt failed (HTTP {code})",
            })
        payload = {
            "prompt": args["prompt"],
            "cwd": args.get("cwd"),
            "conversation_id": args.get("conversation_id"),
            "model": args.get("model"),
            "effort": args.get("effort"),
            "timeout": timeout,
        }
        res = _http_call(
            meta,
            token,
            "POST",
            "/v1/agy",
            payload=payload,
            timeout=timeout + 20,
            base_url_override=_peer_base_url(cfg, pname, meta),
            self_name=self_name,
            client="peer-mesh-mcp",
        )
        return _tool_resp(res)

    if name == "peer_exec":
        pname, meta = _resolve_peer(cfg, args["peer"])
        timeout = min(max(int(args.get("timeout", 60)), 1), 300)
        cwd, shell = str(args.get("cwd") or ""), str(args.get("shell") or "auto")
        transport = str(args.get("transport") or "auto").lower()
        if transport not in ("auto", "ssh"):
            raise ValueError("transport must be 'auto' or 'ssh'")
        daemon_error = ""
        if transport == "auto":
            try:
                res = _http_call(
                    meta,
                    token,
                    "POST",
                    "/v1/exec",
                    payload={"command": args["command"], "cwd": args.get("cwd"), "shell": shell, "timeout": timeout},
                    timeout=timeout + 15,
                    base_url_override=_peer_base_url(cfg, pname, meta),
                    self_name=self_name,
                    client="peer-mesh-mcp",
                )
                return _tool_resp(res)
            except PeerUnreachable as exc:
                daemon_error = str(exc)  # nothing was sent, so SSH cannot run the command a second time
            except Exception as exc:
                return _tool_resp(
                    {
                        "ok": False,
                        "peer": pname,
                        "error": str(exc),
                        "may_have_run": True,
                        "hint": "The daemon answered with an error or the connection dropped, so the command may already "
                        "have run. It was not repeated. Check its effect first; to run it over SSH, call "
                        "peer_exec again with transport='ssh'.",
                    }
                )
        res = _ssh_exec(meta, args["command"], timeout=timeout, cwd=cwd, shell=shell)
        if daemon_error:
            res["daemon_error"] = daemon_error
        return _tool_resp(res)

    if name == "peer_read_file":
        pname, meta = _resolve_peer(cfg, args["peer"])
        res = _http_call(
            meta,
            token,
            "POST",
            "/v1/file/read",
            payload={"path": args["path"]},
            timeout=30,
            base_url_override=_peer_base_url(cfg, pname, meta),
            self_name=self_name,
            client="peer-mesh-mcp",
        )
        return _tool_resp(res)

    if name == "peer_write_file":
        pname, meta = _resolve_peer(cfg, args["peer"])
        res = _http_call(
            meta,
            token,
            "POST",
            "/v1/file/write",
            payload={"path": args["path"], "content": args["content"]},
            timeout=30,
            base_url_override=_peer_base_url(cfg, pname, meta),
            self_name=self_name,
            client="peer-mesh-mcp",
        )
        return _tool_resp(res)

    if name == "peer_plugins":
        pname, meta = _resolve_peer(cfg, args["peer"])
        res = _http_call(
            meta,
            token,
            "GET",
            "/v1/plugins",
            timeout=15,
            base_url_override=_peer_base_url(cfg, pname, meta),
            self_name=self_name,
            client="peer-mesh-mcp",
        )
        return _tool_resp(res)

    if name == "peer_sync_plugin":
        plugin_name = _validate_plugin_name(args["plugin_name"])
        pname, meta = _resolve_peer(cfg, args["target_peer"])
        plugins_root_resolved = LOCAL_PLUGINS_DIR.resolve()
        src_dir = (LOCAL_PLUGINS_DIR / plugin_name).resolve()
        try:
            src_dir.relative_to(plugins_root_resolved)
        except ValueError:
            raise ValueError(f"Invalid plugin_name (escapes plugins dir): {plugin_name}")
        if not src_dir.is_dir():
            raise ValueError(f"Local plugin not found: {src_dir}")
        if not meta.get("plugins_dir"):
            raise ValueError(f"Peer '{pname}' has no 'plugins_dir' in {PEERS_FILE}")
        target_base = meta["plugins_dir"].rstrip("/\\")
        sep = "\\" if (meta.get("os") or "").lower() == "windows" else "/"
        transferred = []
        skipped = []
        failed: dict[str, str] = {}
        base = _peer_base_url(cfg, pname, meta)
        for root, dirs, files in os.walk(src_dir):
            dirs[:] = [d for d in dirs if d not in (".venv", "__pycache__", "node_modules", ".git")]
            for fname in files:
                if fname == ".DS_Store" or fname.endswith(".pyc"):
                    continue
                fp = Path(root) / fname
                rel = fp.relative_to(src_dir).as_posix()
                raw = fp.read_bytes()
                if len(raw) > 4 * 1024 * 1024:
                    skipped.append(rel)
                    continue
                norm_raw = _rewrite_plugin_for_target(rel, raw, meta.get("os", ""), meta, plugin_name=plugin_name)
                dest_path = target_base + sep + plugin_name + sep + rel.replace("/", sep)
                wrote = _http_call(
                    meta,
                    token,
                    "POST",
                    "/v1/file/write",
                    payload={
                        "path": dest_path,
                        "base64": base64.b64encode(norm_raw).decode("ascii"),
                        "executable": _is_executable_file(fp, norm_raw),
                    },
                    timeout=30,
                    base_url_override=base,
                    self_name=self_name,
                    client="peer-sync-plugin",
                    reason=f"sync plugin {plugin_name}",
                )
                if wrote.get("ok"):
                    transferred.append(rel)
                else:
                    failed[rel] = str(wrote.get("error") or "refused by the peer")
        enable = bool(args.get("enable", True))
        if enable:
            enabled_res = _http_call(
                meta,
                token,
                "POST",
                "/v1/plugins/enable",
                payload={"name": plugin_name, "enabled": True},
                timeout=15,
                base_url_override=base,
                self_name=self_name,
                client="peer-sync-plugin",
            )
            enable = bool(enabled_res.get("ok"))
            if not enable:
                failed["(enable)"] = str(enabled_res.get("error") or "refused by the peer")
        res = {
            "ok": not failed,
            "plugin": plugin_name,
            "target_peer": pname,
            "files_synced": len(transferred),
            "skipped": skipped,
            "enabled": enable,
        }
        if failed:
            res["failed"] = failed
            res["error"] = f"{len(failed)} item(s) were refused by {pname}: {', '.join(sorted(failed)[:8])}"
        return _tool_resp(res)

    if name == "peer_handoff":
        pname, meta = _resolve_peer(cfg, args["peer"])
        base = _peer_base_url(cfg, pname, meta)
        if args["action"] == "post":
            res = _http_call(
                meta,
                token,
                "POST",
                "/v1/inbox/post",
                payload={
                    "from": self_name,
                    "project": args.get("project", "general"),
                    "title": args.get("title", ""),
                    "body": args.get("body", ""),
                    "conversation_id": args.get("conversation_id", ""),
                },
                timeout=15,
                base_url_override=base,
                self_name=self_name,
                client="peer-mesh-mcp",
            )
            return _tool_resp(res)
        q = urllib.parse.urlencode({"project": args.get("project", ""), "limit": 25})
        res = _http_call(
            meta,
            token,
            "GET",
            f"/v1/inbox/list?{q}",
            timeout=15,
            base_url_override=base,
            self_name=self_name,
            client="peer-mesh-mcp",
        )
        return _tool_resp(res)

    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: dict, use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def _read_exact(stream, length: int) -> bytes:
    buf = bytearray()
    while len(buf) < length:
        chunk = stream.read(length - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def main() -> None:
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        try:
            if raw.lower().startswith(b"content-length:"):
                use_cl = True
                length = int(raw.split(b":", 1)[1].strip())
                while True:
                    sep = sys.stdin.buffer.readline()
                    if sep in (b"\r\n", b"\n", b""):
                        break
                body = _read_exact(sys.stdin.buffer, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}, use_cl)
            continue

        if not isinstance(msg, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, use_cl)
            continue

        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if req_id is None:
            continue

        try:
            if method == "initialize":
                proto = params.get("protocolVersion", "2025-03-26")
                if proto not in SUPPORTED_PROTOCOLS:
                    proto = "2025-03-26"
                result = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                    },
                    "serverInfo": {"name": "peer-mesh", "version": SERVER_VERSION},
                    "instructions": "Bidirectional Tailscale Antigravity Peer Mesh & Live Mesh Monitor.",
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                tname = params.get("name", "")
                targs = params.get("arguments") or {}
                try:
                    result = handle_tool(tname, targs)
                except Exception as exc:
                    result = {
                        "isError": True,
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}],
                    }
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Peer Mesh Live Monitor",
                            "description": "Real-time visibility into commands, agy prompts, file I/O, and SSH sessions across all mesh peers.",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
            elif method == "resources/read":
                uri = params.get("uri", "")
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
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}, use_cl)
                continue

            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}, use_cl)


if __name__ == "__main__":
    main()
