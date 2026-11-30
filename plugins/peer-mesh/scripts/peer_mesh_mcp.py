#!/usr/bin/env python3
"""
Antigravity Peer Mesh MCP Server v2.1.0 + SEP-1865 Mesh Monitor App (cross-platform).

Exposes first-class MCP tools & interactive UI for coordinating and observing everything
running across your Tailscale mesh (macOS <-> Windows <-> Linux).
Pure Python 3 stdlib — zero external dependencies.
"""
from __future__ import annotations

import base64
import concurrent.futures
import getpass
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")

SERVER_VERSION = "2.1.0"
APP_URI = "ui://peer-mesh/monitor.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}
CONFIG_DIR = Path.home() / ".config" / "antigravity-mesh"
TOKEN_FILE = CONFIG_DIR / "token"
PEERS_FILE = CONFIG_DIR / "peers.json"
LOCAL_PLUGINS_DIR = Path.home() / ".gemini" / "config" / "plugins"
UI_HTML_PATH = Path(__file__).resolve().parent / "monitor_ui.html"


def _load_config() -> tuple[dict, str]:
    cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
    token = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if not token:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    return cfg, token


def _resolve_peer(cfg: dict, peer: str) -> tuple[str, dict]:
    peers = cfg.get("peers") or {}
    if peer in peers:
        return peer, peers[peer]
    low = peer.lower()
    for name, meta in peers.items():
        if name.lower() == low or low in name.lower():
            return name, meta
    raise ValueError(f"Unknown peer '{peer}'. Available peers: {', '.join(sorted(peers.keys()))}")


def _peer_base_url(cfg: dict, peer_name: str, peer_meta: dict) -> str:
    self_name = (cfg.get("self") or "").strip()
    if peer_name == self_name:
        port = int(cfg.get("port") or 18789)
        return f"http://127.0.0.1:{port}"
    url = (peer_meta.get("url") or "").strip()
    if not url:
        raise ValueError(f"Peer '{peer_name}' has no daemon 'url' configured")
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
    ctx = ssl.create_default_context() if url.startswith("https://") else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {body[:1000]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Connection failed to {url}: {exc.reason}") from exc


def _ssh_fallback_exec(peer_meta: dict, command: str, timeout: int = 60) -> dict:
    ssh_host = peer_meta.get("ssh")
    if not ssh_host:
        raise RuntimeError("No SSH host configured for fallback")
    is_win_target = (peer_meta.get("os") or "").lower() == "windows"
    if is_win_target:
        utf8_prefix = "$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        encoded = base64.b64encode((utf8_prefix + command).encode("utf-16le")).decode("ascii")
        remote_cmd = f"powershell -NoProfile -NonInteractive -EncodedCommand {encoded}"
    else:
        remote_cmd = command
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
        "transport": "ssh-fallback",
        "returncode": proc.returncode,
        "duration_ms": int((time.time() - t0) * 1000),
        "stdout": (proc.stdout or "")[:100000],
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

    user = (target_meta.get("user") or getpass.getuser()).strip()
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
            m_posix_py = re.match(
                r'^(?:/usr/bin/python3|/opt/homebrew/bin/python3|/usr/local/bin/python3|python3|python)(?:\s+-X\s+utf8)?\s+(.*)$',
                s,
                flags=re.IGNORECASE,
            )
            if m_posix_py:
                rep = f"{win_py_shell} -X utf8 " if is_win else f"{posix_py_shell} "
                return f"{rep}{m_posix_py.group(1)}"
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
            # google-photos-bridge legacy launch_photos_mcp.sh -> portable .py
            elif (cmd == "/bin/bash" and any("launch_photos_mcp.sh" in a for a in args)) or cmd.endswith("launch_photos_mcp.sh"):
                srv["command"] = target_py
                srv["args"] = (
                    ["-X", "utf8", "${PLUGIN_ROOT}/scripts/launch_photos_mcp.py"]
                    if is_win
                    else ["${PLUGIN_ROOT}/scripts/launch_photos_mcp.py"]
                )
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
            ev_copy["target_peer"] = pname
            if len(ev_copy.get("stdout_preview") or "") > 2500:
                ev_copy["stdout_preview"] = ev_copy["stdout_preview"][:2500] + "\n...[truncated in preview]"
            if len(ev_copy.get("stderr_preview") or "") > 1500:
                ev_copy["stderr_preview"] = ev_copy["stderr_preview"][:1500] + "\n...[truncated in preview]"
            recent.append(ev_copy)
        active = []
        for job in act.get("active") or []:
            j_copy = dict(job)
            j_copy["target_peer"] = pname
            active.append(j_copy)

        return {
            "peer": pname,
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
                    "inbox": [],
                }
            except Exception:
                pass
        return {
            "peer": pname,
            "is_self": pname == self_name,
            "online": False,
            "legacy": False,
            "os": meta.get("os"),
            "error": str(exc),
            "active": [],
            "recent": [],
            "stats": {},
            "ssh": {"active_sessions": [], "connections": [], "recent_logins": []},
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
) -> dict:
    self_name = cfg.get("self") or socket.gethostname()
    peers_list = _daemon_peers(cfg)
    selected = peers_list
    if target and target not in ("all", "both"):
        pname, meta = _resolve_peer(cfg, target)
        selected = [(pname, meta)]

    peers_data = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(selected))) as pool:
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
            for pname, meta in selected
        }
        for fut in concurrent.futures.as_completed(futs):
            pname = futs[fut]
            try:
                peers_data[pname] = fut.result()
            except Exception as exc:
                peers_data[pname] = {"peer": pname, "online": False, "error": str(exc), "active": [], "recent": []}

    # Order self first, then alphabetical
    ordered = {}
    if self_name in peers_data:
        ordered[self_name] = peers_data[self_name]
    for k in sorted(peers_data.keys()):
        if k not in ordered:
            ordered[k] = peers_data[k]

    total_active = sum(len(p.get("active") or []) for p in ordered.values())
    total_ssh = sum(len((p.get("ssh") or {}).get("active_sessions") or []) for p in ordered.values())
    return {
        "self": self_name,
        "server_version": SERVER_VERSION,
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total_active_jobs": total_active,
        "total_active_ssh": total_ssh,
        "peers": ordered,
    }


TOOLS = [
    {
        "name": "open_mesh_monitor",
        "description": "Open the interactive Peer Mesh Monitor in the side pane or sidebar to see live in-flight commands, agy prompts, file reads/writes, streaming terminal output, active SSH sessions, and audit history across all mesh peers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Optional peer filter: 'all' (default), 'mac-workstation', 'win-workstation', or 'linux-server'."},
                "limit": {"type": "integer", "description": "Max recent events per peer (default 60)."},
            },
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Mesh Monitor"},
                    {"type": "global", "title": "Mesh Monitor"},
                ]
            },
        },
    },
    {
        "name": "peer_activity",
        "description": "Inspect what is currently running and what recently ran over the Antigravity Peer Mesh and OpenSSH on a peer machine (defaults to local machine if peer omitted, or 'all' for all configured daemon peers).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer ('mac-workstation', 'win-workstation', 'linux-server', or 'all'). Defaults to local host."},
                "limit": {"type": "integer", "description": "Max recent events to return (default 30)."},
                "category": {"type": "string", "description": "Optional category filter: agent-exec, agent-ask, plugin-sync, utility, cortex-sync, file-io, handoff, health."},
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
                "peer": {"type": "string", "description": "Target peer where the job is running (e.g. 'mac-workstation', 'win-workstation', 'linux-server')."},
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
        "description": "Fetch live health, OS, agy version, runtimes, plugins count, active jobs, and project paths from a peer Antigravity machine (e.g. 'mac-workstation', 'win-workstation', or 'linux-server').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name (e.g. 'mac-workstation', 'win-workstation', 'linux-server')."},
            },
            "required": ["peer"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "peer_ask",
        "description": "Delegate a prompt or coordinate directly with a peer machine's Antigravity agent (`agy -p`) inside its authenticated desktop session. Supports multi-turn threads via conversation_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name (e.g. 'mac-workstation', 'win-workstation', 'linux-server')."},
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
        "description": "Execute a command on a peer machine inside its interactive desktop session (automatically falls back to SSH if daemon is unreachable).",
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
    },
    {
        "name": "peer_handoff",
        "description": "Post or read async project coordination handoff notes on a peer machine's inbox.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Target peer name."},
                "action": {"type": "string", "enum": ["post", "list"], "description": "Post a new handoff note or list recent notes."},
                "project": {"type": "string", "description": "Project tag (e.g. frontend, backend, infra, mesh)."},
                "title": {"type": "string", "description": "Short note title (for action=post)."},
                "body": {"type": "string", "description": "Handoff details (for action=post)."},
                "conversation_id": {"type": "string", "description": "Optional related conversation ID."},
            },
            "required": ["peer", "action"],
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


def handle_tool(name: str, args: dict) -> dict:
    cfg, token = _load_config()
    self_name = cfg.get("self") or socket.gethostname()

    if name == "open_mesh_monitor":
        target = (args.get("target") or "all").strip()
        limit = max(10, min(int(args.get("limit") or 60), 150))
        snap = build_monitor_snapshot(cfg, token, target=target, limit=limit, include_ssh=True)
        lines = []
        for pname, pinfo in snap["peers"].items():
            if not pinfo.get("online"):
                lines.append(f"{pname}: offline ({pinfo.get('error', 'unreachable')})")
            else:
                lines.append(
                    f"{pname} (v{pinfo.get('daemon_version')}, {pinfo.get('rtt_ms')}ms): "
                    f"{len(pinfo.get('active') or [])} running, "
                    f"{len((pinfo.get('ssh') or {}).get('active_sessions') or [])} active SSH, "
                    f"{len(pinfo.get('recent') or [])} recent events"
                )
        return {
            "content": [{"type": "text", "text": "Mesh Monitor live snapshot:\n" + "\n".join(lines)}],
            "structuredContent": snap,
        }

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
            return {"content": [{"type": "text", "text": json.dumps(snap, indent=2, ensure_ascii=False)}]}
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
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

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
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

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
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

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
        return {"content": [{"type": "text", "text": json.dumps({"self": self_name, "peers": ordered}, indent=2, ensure_ascii=False)}]}

    if name == "peer_status":
        pname, meta = _resolve_peer(cfg, args["peer"])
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
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

    if name == "peer_ask":
        pname, meta = _resolve_peer(cfg, args["peer"])
        timeout = min(max(int(args.get("timeout", 180)), 10), 600)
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
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

    if name == "peer_exec":
        pname, meta = _resolve_peer(cfg, args["peer"])
        timeout = min(max(int(args.get("timeout", 60)), 1), 300)
        try:
            res = _http_call(
                meta,
                token,
                "POST",
                "/v1/exec",
                payload={
                    "command": args["command"],
                    "cwd": args.get("cwd"),
                    "shell": args.get("shell", "auto"),
                    "timeout": timeout,
                },
                timeout=timeout + 15,
                base_url_override=_peer_base_url(cfg, pname, meta),
                self_name=self_name,
                client="peer-mesh-mcp",
            )
            return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}
        except Exception as http_err:
            fb = _ssh_fallback_exec(meta, args["command"], timeout=timeout)
            fb["daemon_error"] = str(http_err)
            return {"content": [{"type": "text", "text": json.dumps(fb, indent=2, ensure_ascii=False)}]}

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
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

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
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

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
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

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
        target_base = meta["plugins_dir"].rstrip("/\\")
        sep = "\\" if (meta.get("os") or "").lower() == "windows" else "/"
        transferred = []
        skipped = []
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
                _http_call(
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
                transferred.append(rel)
        enable = bool(args.get("enable", True))
        if enable:
            _http_call(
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
        res = {
            "ok": True,
            "plugin": plugin_name,
            "target_peer": pname,
            "files_synced": len(transferred),
            "skipped": skipped,
            "enabled": enable,
        }
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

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
            return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}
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
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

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
