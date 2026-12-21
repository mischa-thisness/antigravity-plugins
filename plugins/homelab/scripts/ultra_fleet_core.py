#!/usr/bin/env python3
"""Sanctioned 4-Node Ultra Account Switcher backend for Homelab MCP App.

App-only tool (`ultra_fleet_control`) powering zero-paste, 100%-official OAuth
account switching across win-host, mac-host, homelab-host, and android-phone + NanoKVM-Pro HUD:
  - Auto-opens the official Google OAuth URL directly in the desktop browser.
  - Watches the local clipboard strictly while an auth session is active for the
    Google OAuth callback code (`4/0...` or `https://antigravity.google/oauth-callback?...`),
    auto-submitting the moment you click Google's "Copy" button.
  - Supports 1-click sequential `auto_sync_fleet` across all out-of-sync / signed-out
    nodes (automatically advancing from homelab-host -> android-phone -> etc., restarting daemons
    and waking NanoKVM-Pro HUD on completion).

Strictly uses official documented CLI flows only (`agy logout`, `agy login [--no-browser]`,
`agy login --status`, `agy usage --json`, SovereignDeck `:1822/agy/*`, and `hud_feeder.py`).
Never copies, injects, or shares private auth tokens across devices.
Zero personal emails or secrets are stored in this module.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from typing import Any, Dict, List

HOME = Path.home()
IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"
NO_WIN = 0x08000000 if IS_WIN else 0

ULTRA_SWITCH_SCRIPT = HOME / ".local" / "bin" / "ultra-switch.py"
MESH_PEERS_PATH = HOME / ".config" / "antigravity-mesh" / "peers.json"
MESH_TOKEN_PATH = HOME / ".config" / "antigravity-mesh" / "token"
PIXEL_SECRETS_PATH = HOME / ".config" / "pixel-bridge" / "secrets.json"
PIXEL_CFG_PATH = HOME / ".config" / "pixel-bridge" / "config.json"
PIXEL_CFG_FALLBACK = HOME / ".config" / "pixel" / "config.json"

URL_RE = re.compile(r"(https://[A-Za-z0-9._~:/?#\[\]@!$&'*+,;=%-]+)")
OAUTH_CODE_RE = re.compile(r"^4/[0-9A-Za-z_-]{20,}$")
OAUTH_CALLBACK_RE = re.compile(r"^https://antigravity\.google/oauth-callback\?[^\s]*\bcode=[^\s]+$", re.IGNORECASE)

_SESSIONS_LOCK = threading.Lock()
_SESSIONS: Dict[str, Dict[str, Any]] = {}
_QUEUES_LOCK = threading.Lock()
_QUEUES: Dict[str, Dict[str, Any]] = {}


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            raw = path.read_text(encoding="utf-8-sig", errors="replace").strip()
            if raw:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    return obj
    except Exception:
        pass
    return {}


def _read_clipboard_text() -> str:
    """Zero-flash, zero-dependency clipboard read (Win32 ctypes on Windows, pbpaste on macOS)."""
    if IS_WIN:
        try:
            u32 = ctypes.windll.user32
            k32 = ctypes.windll.kernel32
            u32.OpenClipboard.argtypes = [ctypes.c_void_p]
            u32.OpenClipboard.restype = ctypes.c_int
            u32.GetClipboardData.argtypes = [ctypes.c_uint]
            u32.GetClipboardData.restype = ctypes.c_void_p
            u32.CloseClipboard.argtypes = []
            u32.CloseClipboard.restype = ctypes.c_int
            k32.GlobalLock.argtypes = [ctypes.c_void_p]
            k32.GlobalLock.restype = ctypes.c_void_p
            k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            k32.GlobalUnlock.restype = ctypes.c_int
            if not u32.OpenClipboard(None):
                return ""
            try:
                handle = u32.GetClipboardData(13)  # CF_UNICODETEXT
                if not handle:
                    return ""
                ptr = k32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr) or ""
                finally:
                    k32.GlobalUnlock(handle)
            finally:
                u32.CloseClipboard()
        except Exception:
            return ""
    if IS_MAC:
        try:
            p = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=2)
            return p.stdout or ""
        except Exception:
            return ""
    for clip_cmd in (["wl-paste", "-n"], ["xclip", "-o", "-selection", "clipboard"], ["xsel", "-ob"]):
        try:
            if shutil.which(clip_cmd[0]):
                p = subprocess.run(clip_cmd, capture_output=True, text=True, timeout=2)
                return p.stdout or ""
        except Exception:
            continue
    return ""


def _is_google_oauth_code(text: str) -> bool:
    s = (text or "").strip()
    if not s or len(s) > 2048 or "\n" in s or "\r" in s:
        return False
    return bool(OAUTH_CODE_RE.match(s) or OAUTH_CALLBACK_RE.match(s))


def _open_url_in_browser(url: str) -> bool:
    u = (url or "").strip()
    if not u.startswith("https://"):
        return False
    try:
        if IS_WIN:
            os.startfile(u)  # type: ignore[attr-defined]
            return True
        if IS_MAC:
            subprocess.Popen(["open", u])
            return True
        return bool(webbrowser.open(u, new=2))
    except Exception:
        try:
            return bool(webbrowser.open(u, new=2))
        except Exception:
            return False


def _pixel_creds() -> tuple[str, str, int]:
    sec = _read_json(PIXEL_SECRETS_PATH)
    tok = str(sec.get("bridge_token") or sec.get("tasker_token") or "").strip()
    pcfg = _read_json(PIXEL_CFG_PATH) or _read_json(PIXEL_CFG_FALLBACK)
    host = str(sec.get("tailscale_ip") or pcfg.get("tailscale_ip") or "").strip()
    port = int(sec.get("bridge_port") or pcfg.get("bridge_port") or 1822)
    return tok, host, port


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: Dict[str, Any] | None = None,
    headers: Dict[str, str] | None = None,
    timeout: float = 15.0,
) -> tuple[int, Dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    ctx = ssl._create_unverified_context() if url.startswith("https://") else None
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace").strip()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", errors="replace").strip()
            return e.code, (json.loads(raw) if raw else {"error": str(e)})
        except Exception:
            return e.code, {"error": str(e)}
    except Exception as e:
        return 0, {"error": str(e)}


def _mesh_token() -> str:
    try:
        if MESH_TOKEN_PATH.is_file():
            return MESH_TOKEN_PATH.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    return ""


def _mesh_peer_exec(peer_url: str, command: str, shell: str = "bash", timeout: int = 25) -> Dict[str, Any]:
    tok = _mesh_token()
    if not tok or not peer_url:
        return {"ok": False, "error": "missing_mesh_token_or_url"}
    st, d = _http_json(
        f"{peer_url.rstrip('/')}/v1/exec",
        method="POST",
        body={"command": command, "shell": shell, "timeout": timeout},
        headers={"Authorization": f"Bearer {tok}", "X-Mesh-From": platform.node(), "X-Mesh-Reason": "ultra_fleet_oauth"},
        timeout=float(timeout + 6),
    )
    if st != 200:
        return {"ok": False, "http_status": st, "error": d.get("error", f"HTTP {st}")}
    return d


def _find_python() -> str:
    """Return the exact running Python interpreter (never a bare 'python3' Windows Store stub)."""
    if sys.executable and Path(sys.executable).is_file():
        return sys.executable
    for cand in ("python", "python3"):
        found = shutil.which(cand)
        if found and "windowsapps" not in found.lower():
            return found
    return sys.executable or "python"


def _find_ssh() -> str:
    """Resolve OpenSSH binary reliably even when MCP server PATH is minimal on Windows."""
    if IS_WIN:
        for cand in (
            r"C:\Program Files\OpenSSH\ssh.exe",
            r"C:\Windows\System32\OpenSSH\ssh.exe",
        ):
            if Path(cand).is_file():
                return cand
    found = shutil.which("ssh")
    if found:
        return found
    for cand in ("/usr/bin/ssh", "/usr/local/bin/ssh"):
        if Path(cand).is_file():
            return cand
    return "ssh"


def _find_agy() -> str:
    found = shutil.which("agy")
    if found:
        return found
    if IS_WIN:
        for cand in (
            HOME / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
            HOME / ".local" / "bin" / "agy.exe",
        ):
            if cand.is_file():
                return str(cand)
    else:
        for cand in (HOME / ".local" / "bin" / "agy", Path("/usr/local/bin/agy")):
            if cand.is_file():
                return str(cand)
    return "agy"


def _run_ultra_switch(args: list[str], timeout: float = 28.0) -> Dict[str, Any]:
    if not ULTRA_SWITCH_SCRIPT.is_file():
        return {"ok": False, "error": f"missing_ultra_switch_script: {ULTRA_SWITCH_SCRIPT}"}
    py = _find_python()
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    if IS_WIN:
        extra = [
            r"C:\Program Files\OpenSSH",
            r"C:\Windows\System32\OpenSSH",
            str(HOME / "AppData" / "Local" / "agy" / "bin"),
            str(HOME / ".local" / "bin"),
        ]
        cur_p = env.get("PATH", "")
        env["PATH"] = ";".join([d for d in extra if Path(d).is_dir() and d.lower() not in cur_p.lower()] + ([cur_p] if cur_p else []))
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    try:
        p = subprocess.run(
            [py, "-X", "utf8", str(ULTRA_SWITCH_SCRIPT), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=NO_WIN,
            env=env,
        )
        out = (p.stdout or "").strip()
        err = (p.stderr or "").strip()
        if out.startswith("{"):
            return json.loads(out)
        return {"ok": p.returncode == 0, "returncode": p.returncode, "stdout": out, "stderr": err}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _load_peers_registry() -> tuple[str, Dict[str, Dict[str, Any]]]:
    """Load peer names, URLs, and OS metadata dynamically from ~/.config/antigravity-mesh/peers.json."""
    raw = _read_json(MESH_PEERS_PATH)
    peers = raw.get("peers") if isinstance(raw.get("peers"), dict) else {}
    clean: Dict[str, Dict[str, Any]] = {
        str(k): dict(v) for k, v in peers.items() if isinstance(v, dict)
    }
    self_name = str(raw.get("self") or "").strip()
    if not self_name:
        sys_l = platform.system().lower()
        for k, v in clean.items():
            vos = str(v.get("os") or "").lower()
            if (sys_l == "windows" and vos == "windows") or (sys_l == "darwin" and vos in ("darwin", "macos")) or (sys_l == "linux" and vos == "linux"):
                self_name = k
                break
    if not self_name:
        self_name = "win-host" if IS_WIN else ("mac-host" if IS_MAC else "homelab-host")
    return self_name, clean


def _self_node_name() -> str:
    self_name, _ = _load_peers_registry()
    return self_name


def _peer_url_from_meta(name: str, meta: Dict[str, Any]) -> str:
    url = str(meta.get("url") or meta.get("daemon_url") or "").strip()
    if url:
        return url
    host = str(meta.get("tailscale_host") or meta.get("host") or "").strip()
    if host:
        return f"https://{host}:{int(meta.get('port', 8443))}"
    return ""


def _resolve_node_info(raw_node: str) -> Dict[str, Any]:
    """Resolve canonical peer name, OS, SSH host, Peer Mesh URL, and role from peers.json."""
    self_name, peers = _load_peers_registry()
    req = (raw_node or self_name).strip()
    req_l = req.lower()

    def _pack(k: str, v: Dict[str, Any], fallback_os: str = "") -> Dict[str, Any]:
        os_l = str(v.get("os") or fallback_os).lower()
        return {
            "name": k,
            "ssh_host": str(v.get("ssh_host") or k),
            "peer_url": _peer_url_from_meta(k, v),
            "os": os_l,
            "is_self": k.lower() == self_name.lower(),
            "is_mobile": os_l == "android" or "pixel" in k.lower(),
            "is_linux_server": os_l == "linux",
            "is_windows": os_l == "windows",
            "is_macos": os_l in ("darwin", "macos"),
        }

    for k, v in peers.items():
        if k.lower() == req_l:
            return _pack(k, v)

    want_os = ""
    if req_l in ("android-phone", "pixel", "phone") or "pixel" in req_l:
        want_os = "android"
    elif req_l.endswith("-om") or "omarchy" in req_l or req_l in ("homelab-host", "server", "linux") or "zima" in req_l:
        want_os = "linux"
    elif req_l in ("win-host", "workstation-win", "windows") or "win" in req_l or "legion" in req_l:
        want_os = "windows"
    elif req_l in ("mac-host", "workstation-mac", "mac", "macos") or "book" in req_l:
        want_os = "darwin"

    if want_os:
        for k, v in peers.items():
            os_l = str(v.get("os") or "").lower()
            if (want_os == "darwin" and os_l in ("darwin", "macos")) or os_l == want_os or (want_os == "android" and "pixel" in k.lower()):
                return _pack(k, v, want_os)

    os_guess = want_os or ("windows" if IS_WIN else ("darwin" if IS_MAC else "linux"))
    return _pack(req, {}, os_guess)


def _prune_old_sessions() -> None:
    now = time.time()
    with _SESSIONS_LOCK:
        stale = [sid for sid, s in _SESSIONS.items() if now - float(s.get("created_at", 0)) > 600]
        for sid in stale:
            ev = _SESSIONS[sid].get("stop_watch")
            if ev is not None:
                ev.set()
            proc = _SESSIONS[sid].get("proc")
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            _SESSIONS.pop(sid, None)


def _extract_urls(lines: list[str]) -> tuple[str, str]:
    auth_url = ""
    verify_url = ""
    for ln in lines:
        for m in URL_RE.finditer(ln):
            u = m.group(1).rstrip(").,;\"'")
            if "oauth2/auth" in u or "antigravity.google/oauth" in u:
                auth_url = u
            elif "accounts.google.com" in u or "antigravity.google" in u:
                if "v3/signin" in u or "age-verification" in u or "Error:" in ln:
                    verify_url = u
                elif not auth_url:
                    auth_url = u
    return auth_url, verify_url


def _start_clipboard_watcher(session_id: str, node: str, baseline_clip: str) -> None:
    """Watch local clipboard while an interactive OAuth session waits, auto-submitting on Google 'Copy'."""
    with _SESSIONS_LOCK:
        sess = _SESSIONS.get(session_id)
    if not sess:
        return
    stop_ev: threading.Event = sess["stop_watch"]

    def _watch() -> None:
        deadline = time.time() + 240.0
        last_seen = baseline_clip.strip()
        while not stop_ev.is_set() and time.time() < deadline:
            time.sleep(0.45)
            if stop_ev.is_set() or sess.get("submitted"):
                return
            clip = _read_clipboard_text().strip()
            if not clip or clip == last_seen:
                continue
            last_seen = clip
            if _is_google_oauth_code(clip):
                sess["auto_caught"] = True
                _submit_interactive_code(node, session_id, clip)
                return

    threading.Thread(target=_watch, name=f"clip-watch-{session_id}", daemon=True).start()


def _start_interactive_agy_switch(
    node: str,
    mode: str = "no_browser",
    auto_open: bool = True,
    watch_clipboard: bool = True,
    target_slot: str = "",
) -> Dict[str, Any]:
    _prune_old_sessions()
    info = _resolve_node_info(node)
    canon_node = info["name"]
    ssh_host = info["ssh_host"]
    peer_url = info["peer_url"]
    is_self = bool(info["is_self"])
    is_mobile = bool(info["is_mobile"])
    is_linux_server = bool(info["is_linux_server"])
    is_win_target = bool(info["is_windows"])
    is_mac_target = bool(info["is_macos"])
    baseline_clip = _read_clipboard_text().strip() if watch_clipboard else ""

    # Stop any older clipboard watchers so only the active node catches the next Copy click
    with _SESSIONS_LOCK:
        for old in _SESSIONS.values():
            ev = old.get("stop_watch")
            if ev is not None:
                ev.set()

    if is_mobile:
        tok, host, port = _pixel_creds()
        if not tok or not host:
            return {"ok": False, "node": canon_node, "error": "missing_pixel_bridge_config"}
        st, d = _http_json(
            f"http://{host}:{port}/agy/switch",
            method="POST",
            body={},
            headers={"Authorization": f"Bearer {tok}"},
            timeout=25.0,
        )
        logs = [str(x) for x in (d.get("recent_logs") or [])]
        log_auth, verify_url = _extract_urls(logs[-8:])
        raw_url = str(d.get("auth_url", "")).rstrip(").,;\"'")
        auth_url = raw_url if ("oauth2/auth" in raw_url) else (log_auth or raw_url)

        sid = f"pixel-{uuid.uuid4().hex[:8]}"
        stop_ev = threading.Event()
        sess: Dict[str, Any] = {
            "id": sid,
            "node": canon_node,
            "ssh_host": ssh_host,
            "peer_url": peer_url,
            "is_pixel": True,
            "is_mac_mesh": False,
            "is_linux_server": False,
            "target_slot": target_slot,
            "proc": None,
            "lines": logs[-12:],
            "created_at": time.time(),
            "done": False,
            "submitted": False,
            "auto_caught": False,
            "result": None,
            "auth_url": auth_url,
            "verify_url": verify_url,
            "stop_watch": stop_ev,
        }
        with _SESSIONS_LOCK:
            _SESSIONS[sid] = sess

        opened = _open_url_in_browser(auth_url) if (auto_open and auth_url) else False
        if watch_clipboard and auth_url:
            _start_clipboard_watcher(sid, canon_node, baseline_clip)

        return {
            "ok": st == 200 and bool(auth_url),
            "node": canon_node,
            "session_id": sid,
            "mode": "no_browser",
            "auth_url": auth_url,
            "browser_opened": opened,
            "clipboard_watching": bool(watch_clipboard and auth_url),
            "verify_url": verify_url,
            "recent_logs": logs[-10:],
            "error": d.get("error", "") if st != 200 else ("" if auth_url else "no_oauth_url_returned"),
        }

    # Remote macOS peer via Peer Mesh Aqua GUI session so Login Keychain stays unlocked!
    if (not is_self) and is_mac_target and peer_url and _mesh_token():
        sid = f"macmesh-{uuid.uuid4().hex[:8]}"
        sess_dir = f"/tmp/agy-oauth-{sid}"
        py_src = (
            "import json, os, shutil, subprocess, time\n"
            f"d = {sess_dir!r}\n"
            "shutil.rmtree(d, ignore_errors=True)\n"
            "os.makedirs(d, mode=0o700, exist_ok=True)\n"
            "fifo = os.path.join(d, 'in.fifo')\n"
            "logp = os.path.join(d, 'out.log')\n"
            "pidp = os.path.join(d, 'pid')\n"
            "os.mkfifo(fifo, 0o600)\n"
            "env = os.environ.copy()\n"
            "env['PATH'] = os.path.expanduser('~/.local/bin') + ':/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:' + env.get('PATH', '')\n"
            "env['AGY_CLI_DISABLE_AUTO_UPDATE'] = 'true'\n"
            "agy = shutil.which('agy', path=env['PATH']) or os.path.expanduser('~/.local/bin/agy')\n"
            "subprocess.run([agy, 'logout'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, timeout=15)\n"
            "sh_cmd = f'exec 3<>{fifo}; exec \"{agy}\" login --no-browser <&3 >\"{logp}\" 2>&1'\n"
            "p = subprocess.Popen(['/bin/bash', '-c', sh_cmd], env=env, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            "open(pidp, 'w').write(str(p.pid))\n"
            "txt = ''\n"
            "t0 = time.time()\n"
            "while time.time() - t0 < 12:\n"
            "    try:\n"
            "        txt = open(logp, 'r', errors='replace').read()\n"
            "    except Exception:\n"
            "        pass\n"
            "    if 'accounts.google.com' in txt or 'oauth' in txt:\n"
            "        break\n"
            "    time.sleep(0.25)\n"
            "print(json.dumps({'ok': True, 'pid': p.pid, 'lines': txt.splitlines()[-15:]}))\n"
        )
        b64 = base64.b64encode(py_src.encode("utf-8")).decode("ascii")
        start_py = f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'"
        mres = _mesh_peer_exec(peer_url, start_py, shell="bash", timeout=24)
        lines: List[str] = []
        if mres.get("ok"):
            raw_out = str(mres.get("stdout") or "").strip()
            if raw_out.startswith("{"):
                try:
                    lines = [str(x) for x in (json.loads(raw_out).get("lines") or [])]
                except Exception:
                    pass
        auth_url, verify_url = _extract_urls(lines)
        stop_ev = threading.Event()
        sess = {
            "id": sid,
            "node": canon_node,
            "ssh_host": ssh_host,
            "peer_url": peer_url,
            "sess_dir": sess_dir,
            "is_pixel": False,
            "is_mac_mesh": True,
            "is_linux_server": False,
            "target_slot": target_slot,
            "proc": None,
            "lines": lines[-12:],
            "created_at": time.time(),
            "done": False,
            "submitted": False,
            "auto_caught": False,
            "result": None,
            "auth_url": auth_url,
            "verify_url": verify_url,
            "stop_watch": stop_ev,
        }
        with _SESSIONS_LOCK:
            _SESSIONS[sid] = sess
        opened = _open_url_in_browser(auth_url) if (auto_open and auth_url) else False
        if watch_clipboard and auth_url:
            _start_clipboard_watcher(sid, canon_node, baseline_clip)
        return {
            "ok": bool(auth_url),
            "node": canon_node,
            "session_id": sid,
            "mode": "no_browser_aqua_mesh",
            "auth_url": auth_url,
            "browser_opened": opened,
            "clipboard_watching": bool(watch_clipboard and auth_url),
            "verify_url": verify_url,
            "recent_logs": lines[-10:],
            "error": "" if auth_url else (mres.get("error") or "no_oauth_url_returned_from_mac_mesh"),
        }

    # Desktop quick loopback browser flow for local machine when explicitly requested
    if is_self and mode == "browser":
        agy = _find_agy()
        env = os.environ.copy()
        env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
        r_lo = subprocess.run([agy, "logout"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN, env=env)
        if r_lo.returncode != 0:
            return {"ok": False, "node": canon_node, "error": f"agy logout failed: {(r_lo.stderr or r_lo.stdout).strip()}"}
        subprocess.Popen([agy, "login"], creationflags=NO_WIN, env=env)
        return {
            "ok": True,
            "node": canon_node,
            "mode": "browser",
            "browser_opened": True,
            "message": f"Logged out {canon_node} and opened your browser for 1-click official Google sign-in.",
        }

    # Managed interactive `agy logout && agy login --no-browser` session (local or OS-aware SSH)
    if is_self:
        agy = _find_agy()
        env = os.environ.copy()
        env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
        r_lo = subprocess.run([agy, "logout"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN, env=env)
        if r_lo.returncode != 0:
            return {"ok": False, "node": canon_node, "error": f"agy logout failed: {(r_lo.stderr or r_lo.stdout).strip()}"}
        cmd = [agy, "login", "--no-browser"]
    else:
        ssh_bin = _find_ssh()
        if is_win_target:
            remote_cmd = (
                'powershell -NoProfile -Command "'
                '$env:AGY_CLI_DISABLE_AUTO_UPDATE=\'true\'; '
                'agy logout 2>$null; '
                'agy login --no-browser"'
            )
        elif is_linux_server:
            remote_cmd = (
                "export PATH=\"$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin\" "
                "XDG_RUNTIME_DIR=\"/run/user/$(id -u)\" "
                "AGY_CLI_DISABLE_AUTO_UPDATE=true; "
                "systemctl --user stop antigravity-cli-daemon.service 2>/dev/null || true; "
                "AGY_BIN=$(command -v agy || echo \"$HOME/.local/bin/agy\"); "
                "\"$AGY_BIN\" logout 2>/dev/null || true; "
                "exec \"$AGY_BIN\" login --no-browser"
            )
        else:
            remote_cmd = (
                "export PATH=\"$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin\" "
                "AGY_CLI_DISABLE_AUTO_UPDATE=true; "
                "\"$HOME/.local/bin/agy\" logout 2>/dev/null || true; "
                "exec \"$HOME/.local/bin/agy\" login --no-browser"
            )
        cmd = [
            ssh_bin,
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=6",
            "-o", "StrictHostKeyChecking=accept-new",
            ssh_host,
            remote_cmd,
        ]

    env = os.environ.copy()
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            creationflags=NO_WIN,
            env=env,
        )
    except Exception as e:
        return {"ok": False, "node": canon_node, "error": f"spawn_failed: {e}"}

    sid = f"agy-{canon_node}-{uuid.uuid4().hex[:8]}"
    stop_ev = threading.Event()
    sess = {
        "id": sid,
        "node": canon_node,
        "ssh_host": ssh_host,
        "peer_url": peer_url,
        "is_pixel": False,
        "is_mac_mesh": False,
        "is_linux_server": is_linux_server,
        "target_slot": target_slot,
        "proc": proc,
        "lines": [],
        "created_at": time.time(),
        "done": False,
        "submitted": False,
        "auto_caught": False,
        "result": None,
        "returncode": None,
        "auth_url": "",
        "verify_url": "",
        "stop_watch": stop_ev,
    }
    with _SESSIONS_LOCK:
        _SESSIONS[sid] = sess

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                ln = line.rstrip("\r\n")
                if ln:
                    sess["lines"].append(ln)
        except Exception:
            pass
        finally:
            try:
                sess["returncode"] = proc.wait(timeout=2)
            except Exception:
                sess["returncode"] = proc.poll()
            sess["done"] = True

    threading.Thread(target=_reader, daemon=True).start()

    deadline = time.time() + 12.0
    auth_url = ""
    verify_url = ""
    while time.time() < deadline:
        auth_url, verify_url = _extract_urls(list(sess["lines"]))
        if auth_url or sess["done"]:
            break
        time.sleep(0.2)

    sess["auth_url"] = auth_url
    sess["verify_url"] = verify_url
    opened = _open_url_in_browser(auth_url) if (auto_open and auth_url) else False
    if watch_clipboard and auth_url:
        _start_clipboard_watcher(sid, canon_node, baseline_clip)

    return {
        "ok": bool(auth_url),
        "node": canon_node,
        "session_id": sid,
        "mode": "no_browser",
        "auth_url": auth_url,
        "browser_opened": opened,
        "clipboard_watching": bool(watch_clipboard and auth_url),
        "verify_url": verify_url,
        "recent_logs": list(sess["lines"])[-12:],
        "error": "" if auth_url else ("process_exited_early" if sess["done"] else "oauth_url_timeout"),
    }


def _submit_interactive_code(node: str, session_id: str, code: str) -> Dict[str, Any]:
    clean_code = (code or "").strip()
    if not clean_code:
        return {"ok": False, "node": node, "error": "code_required"}

    with _SESSIONS_LOCK:
        sess = _SESSIONS.get(session_id)
    if sess:
        if sess.get("submitted"):
            return sess.get("result") or {"ok": True, "node": node, "already_submitted": True}
        sess["submitted"] = True
        ev = sess.get("stop_watch")
        if ev is not None:
            ev.set()

    if node == "android-phone" or "pixel" in node or (sess and sess.get("is_pixel")) or session_id == "pixel-direct":
        tok, host, port = _pixel_creds()
        if not tok or not host:
            res = {"ok": False, "node": node, "error": "missing_pixel_bridge_config"}
            if sess:
                sess["done"] = True
                sess["result"] = res
            return res
        st, d = _http_json(
            f"http://{host}:{port}/agy/auth/code",
            method="POST",
            body={"code": clean_code},
            headers={"Authorization": f"Bearer {tok}"},
            timeout=25.0,
        )
        logs = [str(x) for x in (d.get("recent_logs") or [])]
        _, verify_url = _extract_urls(logs[-8:])
        err_lines = [ln for ln in logs[-8:] if "Error:" in ln]
        ok = bool(st == 200 and d.get("ok"))
        if ok:
            # Ensure always-on daemon is running and pull fresh account/usage
            _http_json(f"http://{host}:{port}/agy/remote-control", method="POST", body={"action": "start"}, headers={"Authorization": f"Bearer {tok}"}, timeout=12.0)
            _http_json(f"http://{host}:{port}/agy/usage", method="GET", headers={"Authorization": f"Bearer {tok}"}, timeout=15.0)
            _run_ultra_switch(["refresh-hud", "--json"], timeout=8.0)
        res = {
            "ok": ok,
            "node": "android-phone",
            "authenticated": bool(d.get("authenticated", ok)),
            "auto_caught": bool(sess and sess.get("auto_caught")),
            "verify_url": verify_url,
            "error": err_lines[-1] if (not ok and err_lines) else d.get("error", ""),
            "recent_logs": logs[-10:],
        }
        if sess:
            sess["done"] = True
            sess["result"] = res
        return res

    if sess and sess.get("is_mac_mesh"):
        peer_url = str(sess.get("peer_url") or "")
        sess_dir = str(sess.get("sess_dir") or "")
        py_src = (
            "import json, os, shutil, subprocess, time\n"
            f"d = {sess_dir!r}\n"
            "fifo = os.path.join(d, 'in.fifo')\n"
            "logp = os.path.join(d, 'out.log')\n"
            "pidp = os.path.join(d, 'pid')\n"
            f"code = {clean_code!r}\n"
            "fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)\n"
            "os.write(fd, (code + '\\n').encode('utf-8'))\n"
            "os.close(fd)\n"
            "pid = int(open(pidp).read().strip()) if os.path.isfile(pidp) else 0\n"
            "t0 = time.time()\n"
            "while time.time() - t0 < 20:\n"
            "    try:\n"
            "        os.kill(pid, 0)\n"
            "    except Exception:\n"
            "        break\n"
            "    time.sleep(0.3)\n"
            "logs = open(logp, 'r', errors='replace').read().splitlines()[-15:] if os.path.isfile(logp) else []\n"
            "shutil.rmtree(d, ignore_errors=True)\n"
            "env = os.environ.copy()\n"
            "env['PATH'] = os.path.expanduser('~/.local/bin') + ':/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:' + env.get('PATH', '')\n"
            "agy = shutil.which('agy', path=env['PATH']) or os.path.expanduser('~/.local/bin/agy')\n"
            "st = subprocess.run([agy, 'login', '--status'], capture_output=True, text=True, env=env, timeout=10)\n"
            "st_out = (st.stdout or st.stderr or '').strip()\n"
            "ok = (st.returncode == 0 and 'signed in as' in st_out.lower())\n"
            "print(json.dumps({'ok': ok, 'status': st_out, 'logs': logs}))\n"
        )
        b64 = base64.b64encode(py_src.encode("utf-8")).decode("ascii")
        submit_py = f"python3 -c 'import base64; exec(base64.b64decode(\"{b64}\").decode())'"
        mres = _mesh_peer_exec(peer_url, submit_py, shell="bash", timeout=30)
        parsed_m: Dict[str, Any] = {}
        raw_m = str(mres.get("stdout") or "").strip()
        if raw_m.startswith("{"):
            try:
                parsed_m = json.loads(raw_m)
            except Exception:
                pass
        ok = bool(parsed_m.get("ok"))
        logs = [str(x) for x in (parsed_m.get("logs") or [])]
        _, verify_url = _extract_urls(logs[-8:])
        if ok:
            _run_ultra_switch(["refresh-hud", "--json"], timeout=8.0)
        res = {
            "ok": ok,
            "node": sess.get("node") or node,
            "authenticated": ok,
            "status_line": str(parsed_m.get("status") or ""),
            "auto_caught": bool(sess.get("auto_caught")),
            "verify_url": verify_url,
            "error": "" if ok else (mres.get("error") or str(parsed_m.get("status") or "mac_oauth_failed")),
            "recent_logs": logs[-10:],
        }
        sess["done"] = True
        sess["result"] = res
        return res

    if not sess:
        return {"ok": False, "node": node, "error": "session_not_found_or_expired"}

    proc = sess.get("proc")
    if proc is None or proc.poll() is not None or proc.stdin is None:
        res = {
            "ok": False,
            "node": node,
            "error": "auth_session_already_closed",
            "recent_logs": list(sess.get("lines") or [])[-12:],
        }
        sess["done"] = True
        sess["result"] = res
        return res

    try:
        proc.stdin.write(clean_code + "\n")
        proc.stdin.flush()
    except Exception as e:
        res = {"ok": False, "node": node, "error": f"stdin_write_failed: {e}"}
        sess["done"] = True
        sess["result"] = res
        return res

    deadline = time.time() + 20.0
    while time.time() < deadline and not sess.get("done"):
        time.sleep(0.25)

    rc = sess.get("returncode")
    logs = list(sess.get("lines") or [])
    _, verify_url = _extract_urls(logs[-10:])
    err_lines = [ln for ln in logs[-10:] if "Error:" in ln]
    ok = bool(sess.get("done") and rc == 0)

    # Automatically restart always-on Linux server daemon after clean sign-in
    daemon_restarted = False
    is_linux_srv = bool(sess.get("is_linux_server")) or _resolve_node_info(node).get("is_linux_server")
    ssh_host = str(sess.get("ssh_host") or _resolve_node_info(node).get("ssh_host") or node)
    if ok and is_linux_srv:
        ssh_bin = _find_ssh()
        r_d = subprocess.run(
            [
                ssh_bin,
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=6",
                ssh_host,
                "export XDG_RUNTIME_DIR=\"/run/user/$(id -u)\"; systemctl --user start antigravity-cli-daemon.service && systemctl --user is-active antigravity-cli-daemon.service",
            ],
            capture_output=True,
            text=True,
            timeout=14,
            creationflags=NO_WIN,
        )
        daemon_restarted = r_d.returncode == 0 and "active" in (r_d.stdout or "")

    verified_slot = ""
    slot_matched = None
    target_slot = str(sess.get("target_slot") or "").strip().lower()
    if ok:
        _run_ultra_switch(["refresh-hud", "--json"], timeout=8.0)
        if target_slot:
            try:
                st_after = _run_ultra_switch(["status", "--json"], timeout=20.0)
                n_after = (st_after.get("nodes") or {}).get(sess.get("node") or node) or {}
                verified_slot = str(n_after.get("slot") or "")
                if verified_slot:
                    slot_matched = verified_slot == target_slot
            except Exception:
                pass

    res = {
        "ok": ok,
        "node": sess.get("node") or node,
        "returncode": rc,
        "daemon_restarted": daemon_restarted,
        "auto_caught": bool(sess.get("auto_caught")),
        "verify_url": verify_url,
        "verified_slot": verified_slot,
        "slot_matched": slot_matched,
        "error": err_lines[-1] if (not ok and err_lines) else ("" if ok else f"login_failed_rc_{rc}"),
        "recent_logs": logs[-12:],
    }
    sess["result"] = res
    return res


def _cancel_session(session_id: str) -> Dict[str, Any]:
    with _SESSIONS_LOCK:
        sess = _SESSIONS.pop(session_id, None) if session_id else None
    if not sess:
        return {"ok": True, "cancelled": False, "note": "no_active_session"}
    ev = sess.get("stop_watch")
    if ev is not None:
        ev.set()
    proc = sess.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass
    if sess.get("is_mac_mesh") and sess.get("peer_url") and sess.get("sess_dir"):
        sd = str(sess["sess_dir"])
        _mesh_peer_exec(
            str(sess["peer_url"]),
            f"if [ -f '{sd}/pid' ]; then kill $(cat '{sd}/pid') 2>/dev/null || true; fi; rm -rf '{sd}'",
            shell="bash",
            timeout=8,
        )
    if sess.get("is_linux_server") and sess.get("ssh_host"):
        try:
            ssh_bin = _find_ssh()
            subprocess.run(
                [
                    ssh_bin,
                    "-o", "BatchMode=yes",
                    "-o", "ConnectTimeout=5",
                    str(sess["ssh_host"]),
                    "export XDG_RUNTIME_DIR=\"/run/user/$(id -u)\"; \"$HOME/.local/bin/agy\" login --status >/dev/null 2>&1 && systemctl --user start antigravity-cli-daemon.service || true",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=NO_WIN,
            )
        except Exception:
            pass
    return {"ok": True, "cancelled": True, "node": sess.get("node", "")}


def _poll_session(session_id: str) -> Dict[str, Any]:
    with _SESSIONS_LOCK:
        sess = _SESSIONS.get(session_id)
    if not sess:
        return {"ok": False, "state": "expired", "error": "session_not_found"}
    if sess.get("result") is not None:
        r = dict(sess["result"])
        r["state"] = "completed" if r.get("ok") else "failed"
        r["session_id"] = session_id
        return r
    if sess.get("submitted"):
        return {"ok": True, "state": "submitting", "node": sess.get("node"), "session_id": session_id, "auto_caught": bool(sess.get("auto_caught"))}
    return {
        "ok": True,
        "state": "waiting",
        "node": sess.get("node"),
        "session_id": session_id,
        "auth_url": sess.get("auth_url", ""),
        "clipboard_watching": not sess["stop_watch"].is_set(),
    }


def _start_auto_sync_fleet(target: str = "secondary") -> Dict[str, Any]:
    """Identify every node not currently on `target` slot and start sequential auto-open + clipboard-catch wizard."""
    st = _run_ultra_switch(["status", "--json"], timeout=28.0)
    if not st.get("ok"):
        return {"ok": False, "error": st.get("error", "status_probe_failed")}
    nodes = st.get("nodes") or {}

    def _rank(nm: str) -> int:
        inf = _resolve_node_info(nm)
        if inf["is_linux_server"]:
            return 0
        if inf["is_mobile"]:
            return 1
        if inf["is_macos"]:
            return 2
        if inf["is_windows"]:
            return 3
        return 4

    ordered = sorted(nodes.keys(), key=_rank)
    pending: List[str] = []
    aligned_nodes: List[str] = []
    skipped_offline: List[str] = []
    for nm in ordered:
        info = nodes.get(nm) or {}
        if info.get("sleeping"):
            skipped_offline.append(nm)
            continue
        if info.get("ok") and info.get("authenticated") and info.get("slot") == target:
            aligned_nodes.append(nm)
        else:
            pending.append(nm)
    if not pending:
        _run_ultra_switch(["refresh-hud", "--json"], timeout=8.0)
        return {
            "ok": True,
            "already_aligned": True,
            "target": target,
            "queue": [],
            "aligned_nodes": aligned_nodes,
            "skipped_offline": skipped_offline,
            "message": f"All reachable nodes ({len(aligned_nodes)}) are already signed into {target}!",
        }

    first_node = ""
    first_res: Dict[str, Any] = {}
    remaining_queue: List[str] = []
    failed_start: List[Dict[str, Any]] = []
    for idx, cand in enumerate(pending):
        r = _start_interactive_agy_switch(cand, mode="no_browser", auto_open=True, watch_clipboard=True, target_slot=target)
        if r.get("ok") and r.get("auth_url"):
            first_node = cand
            first_res = r
            remaining_queue = [cand] + pending[idx + 1:]
            break
        failed_start.append({"node": cand, "error": r.get("error", "start_failed")})

    if not first_node:
        return {
            "ok": False,
            "target": target,
            "queue": [],
            "aligned_nodes": aligned_nodes,
            "skipped_offline": skipped_offline,
            "failed_start": failed_start,
            "error": failed_start[0]["error"] if failed_start else "no_node_started",
        }

    return {
        "ok": True,
        "target": target,
        "queue": remaining_queue,
        "aligned_nodes": aligned_nodes,
        "skipped_offline": skipped_offline,
        "failed_start": failed_start,
        "current_index": 0,
        "current_node": first_node,
        "session": first_res,
        "error": "",
    }


def _toggle_ai_credits(node: str, enabled: bool) -> Dict[str, Any]:
    state_arg = "on" if enabled else "off"
    if node in ("all", "fleet"):
        return _run_ultra_switch(["ai-credits", state_arg, "--fleet", "--json"], timeout=22.0)
    info = _resolve_node_info(node)
    if info["is_self"]:
        return _run_ultra_switch(["ai-credits", state_arg, "--json"], timeout=10.0)
    ssh_bin = _find_ssh()
    if info["is_windows"]:
        remote_cmd = f'powershell -NoProfile -Command "python -X utf8 \\"$env:USERPROFILE\\.local\\bin\\ultra-switch.py\\" ai-credits {state_arg} --json"'
    else:
        remote_cmd = f"python3 ~/.local/bin/ultra-switch.py ai-credits {state_arg} --json"
    r = subprocess.run(
        [ssh_bin, "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", info["ssh_host"], remote_cmd],
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=NO_WIN,
    )
    out = (r.stdout or "").strip()
    if out.startswith("{"):
        try:
            d = json.loads(out)
            d["node"] = info["name"]
            return d
        except Exception:
            pass
    return {"ok": r.returncode == 0, "node": info["name"], "stdout": out, "stderr": (r.stderr or "").strip()}


def handle_ultra_fleet_control(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action") or "status").strip().lower()
    node = str(args.get("node") or _self_node_name()).strip().lower()

    if action == "status":
        res = _run_ultra_switch(["status", "--json"], timeout=28.0)
    elif action == "start_switch":
        mode = str(args.get("mode") or "no_browser").strip().lower()
        auto_open = args.get("auto_open", True) is not False
        watch_clip = args.get("watch_clipboard", True) is not False
        target_slot = str(args.get("target") or "").strip().lower()
        res = _start_interactive_agy_switch(node, mode=mode, auto_open=auto_open, watch_clipboard=watch_clip, target_slot=target_slot)
    elif action == "submit_code":
        res = _submit_interactive_code(node, str(args.get("session_id") or ""), str(args.get("code") or ""))
    elif action == "poll_session":
        res = _poll_session(str(args.get("session_id") or ""))
    elif action == "cancel_session":
        res = _cancel_session(str(args.get("session_id") or ""))
    elif action == "auto_sync_fleet":
        target = str(args.get("target") or "secondary").strip().lower()
        res = _start_auto_sync_fleet(target=target)
    elif action == "toggle_ai_credits":
        res = _toggle_ai_credits(node, bool(args.get("enabled", False)))
    elif action == "refresh_hud":
        res = _run_ultra_switch(["refresh-hud", "--json"], timeout=10.0)
    else:
        res = {"ok": False, "error": f"unknown_action: {action}"}

    return {
        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
        "structuredContent": res,
        "isError": res.get("ok") is False,
    }
