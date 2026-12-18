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

import ctypes
import json
import os
from pathlib import Path
import platform
import re
import shutil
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
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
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


def _self_node_name() -> str:
    sys_name = platform.system()
    if sys_name == "Windows":
        return "win-host"
    if sys_name == "Darwin":
        return "mac-host"
    return "homelab-host"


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
) -> Dict[str, Any]:
    _prune_old_sessions()
    self_node = _self_node_name()
    baseline_clip = _read_clipboard_text().strip() if watch_clipboard else ""

    # Stop any older clipboard watchers so only the active node catches the next Copy click
    with _SESSIONS_LOCK:
        for old in _SESSIONS.values():
            ev = old.get("stop_watch")
            if ev is not None:
                ev.set()

    if node == "android-phone" or "pixel" in node:
        tok, host, port = _pixel_creds()
        if not tok or not host:
            return {"ok": False, "node": node, "error": "missing_pixel_bridge_config"}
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
            "node": "android-phone",
            "is_pixel": True,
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
            _start_clipboard_watcher(sid, "android-phone", baseline_clip)

        return {
            "ok": st == 200 and bool(auth_url),
            "node": node,
            "session_id": sid,
            "mode": "no_browser",
            "auth_url": auth_url,
            "browser_opened": opened,
            "clipboard_watching": bool(watch_clipboard and auth_url),
            "verify_url": verify_url,
            "recent_logs": logs[-10:],
            "error": d.get("error", "") if st != 200 else ("" if auth_url else "no_oauth_url_returned"),
        }

    # Desktop quick loopback browser flow for local machine when explicitly requested
    if node == self_node and mode == "browser":
        agy = _find_agy()
        env = os.environ.copy()
        env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
        r_lo = subprocess.run([agy, "logout"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN, env=env)
        if r_lo.returncode != 0:
            return {"ok": False, "node": node, "error": f"agy logout failed: {(r_lo.stderr or r_lo.stdout).strip()}"}
        subprocess.Popen([agy, "login"], creationflags=NO_WIN, env=env)
        return {
            "ok": True,
            "node": node,
            "mode": "browser",
            "browser_opened": True,
            "message": f"Logged out {node} and opened your browser for 1-click official Google sign-in.",
        }

    # Managed interactive `agy logout && agy login --no-browser` session (local or over SSH)
    if node == self_node:
        agy = _find_agy()
        env = os.environ.copy()
        env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
        r_lo = subprocess.run([agy, "logout"], capture_output=True, text=True, timeout=15, creationflags=NO_WIN, env=env)
        if r_lo.returncode != 0:
            return {"ok": False, "node": node, "error": f"agy logout failed: {(r_lo.stderr or r_lo.stdout).strip()}"}
        cmd = [agy, "login", "--no-browser"]
    else:
        ssh_bin = _find_ssh()
        if node == "homelab-host":
            remote_cmd = (
                "export PATH=\"$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin\" "
                "XDG_RUNTIME_DIR=\"/run/user/$(id -u)\" "
                "AGY_CLI_DISABLE_AUTO_UPDATE=true; "
                "systemctl --user stop antigravity-cli-daemon.service 2>/dev/null || true; "
                "\"$HOME/.local/bin/agy\" logout 2>/dev/null || true; "
                "exec \"$HOME/.local/bin/agy\" login --no-browser"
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
            node,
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
        return {"ok": False, "node": node, "error": f"spawn_failed: {e}"}

    sid = f"agy-{node}-{uuid.uuid4().hex[:8]}"
    stop_ev = threading.Event()
    sess = {
        "id": sid,
        "node": node,
        "is_pixel": False,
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

    deadline = time.time() + 10.0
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
        _start_clipboard_watcher(sid, node, baseline_clip)

    return {
        "ok": bool(auth_url),
        "node": node,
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

    # Automatically restart homelab-host always-on remote-control daemon after clean sign-in
    daemon_restarted = False
    if ok and node == "homelab-host":
        ssh_bin = _find_ssh()
        r_d = subprocess.run(
            [
                ssh_bin,
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=6",
                "homelab-host",
                "export XDG_RUNTIME_DIR=\"/run/user/$(id -u)\"; systemctl --user start antigravity-cli-daemon.service && systemctl --user is-active antigravity-cli-daemon.service",
            ],
            capture_output=True,
            text=True,
            timeout=14,
            creationflags=NO_WIN,
        )
        daemon_restarted = r_d.returncode == 0 and "active" in (r_d.stdout or "")

    if ok:
        _run_ultra_switch(["refresh-hud", "--json"], timeout=8.0)

    res = {
        "ok": ok,
        "node": node,
        "returncode": rc,
        "daemon_restarted": daemon_restarted,
        "auto_caught": bool(sess.get("auto_caught")),
        "verify_url": verify_url,
        "error": err_lines[-1] if (not ok and err_lines) else ("" if ok else f"login_failed_rc_{rc}"),
        "recent_logs": logs[-12:],
    }
    sess["result"] = res
    return res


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
    order = ["homelab-host", "android-phone", "mac-host", "win-host"]
    pending: List[str] = []
    for nm in order:
        info = nodes.get(nm) or {}
        if not info.get("ok") or not info.get("authenticated") or info.get("slot") != target:
            pending.append(nm)
    if not pending:
        _run_ultra_switch(["refresh-hud", "--json"], timeout=8.0)
        return {"ok": True, "already_aligned": True, "target": target, "queue": [], "message": f"All 4 nodes are already signed into {target}!"}

    first_node = pending[0]
    first_res = _start_interactive_agy_switch(first_node, mode="no_browser", auto_open=True, watch_clipboard=True)
    return {
        "ok": bool(first_res.get("ok")),
        "target": target,
        "queue": pending,
        "current_index": 0,
        "current_node": first_node,
        "session": first_res,
        "error": first_res.get("error", ""),
    }


def _toggle_ai_credits(node: str, enabled: bool) -> Dict[str, Any]:
    state_arg = "on" if enabled else "off"
    if node == _self_node_name():
        return _run_ultra_switch(["ai-credits", state_arg, "--json"], timeout=10.0)
    ssh_bin = _find_ssh()
    r = subprocess.run(
        [ssh_bin, "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", node, f"python3 ~/.local/bin/ultra-switch.py ai-credits {state_arg} --json"],
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=NO_WIN,
    )
    out = (r.stdout or "").strip()
    if out.startswith("{"):
        try:
            d = json.loads(out)
            d["node"] = node
            return d
        except Exception:
            pass
    return {"ok": r.returncode == 0, "node": node, "stdout": out, "stderr": (r.stderr or "").strip()}


def handle_ultra_fleet_control(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action") or "status").strip().lower()
    node = str(args.get("node") or _self_node_name()).strip().lower()

    if action == "status":
        res = _run_ultra_switch(["status", "--json"], timeout=28.0)
    elif action == "start_switch":
        mode = str(args.get("mode") or "no_browser").strip().lower()
        auto_open = args.get("auto_open", True) is not False
        watch_clip = args.get("watch_clipboard", True) is not False
        res = _start_interactive_agy_switch(node, mode=mode, auto_open=auto_open, watch_clipboard=watch_clip)
    elif action == "submit_code":
        res = _submit_interactive_code(node, str(args.get("session_id") or ""), str(args.get("code") or ""))
    elif action == "poll_session":
        res = _poll_session(str(args.get("session_id") or ""))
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
