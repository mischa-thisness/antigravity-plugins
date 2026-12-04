#!/usr/bin/env python3
"""
Antigravity Peer Mesh Desktop-Session Daemon v2.1.0 (cross-platform: macOS + Windows + Linux).

Runs inside the logged-in user desktop session (LaunchAgent on macOS, Interactive Scheduled Task
on Windows, systemd user service on Linux) so `agy -p` inherits native desktop credentials
(macOS Keychain/Aqua TCC, Windows Credential Manager, Linux Secret Service) without SSH S4U keyring issues.

Binds strictly to 127.0.0.1:18789 and is exposed tailnet-only over HTTPS via:
  tailscale serve --bg --https=8443 http://127.0.0.1:18789
All /v1/* endpoints require constant-time Bearer token auth matching ~/.config/antigravity-mesh/token.

v2.1.0 Observability, Security & Cross-Platform Parity:
  - Persistent SQLite WAL activity log (~/.config/antigravity-mesh/activity.db, auto-pruned)
  - Real-time in-flight job registry with rate-limited live Popen stdout/stderr tail capture
  - Verified caller attribution preferring ip_map / Tailscale-User-Login over client X-Mesh-From
  - Strict X-Mesh-Silent restriction to read-only status/list endpoints
  - Expanded secret redaction before persistence/streaming/logging
  - Live SSE stream (GET /v1/events) & rich activity API (GET /v1/activity)
  - Process-tree job cancellation (POST /v1/activity/cancel)
  - Live + recent incoming OpenSSH session visibility (Windows, macOS, and Linux)
  - Non-activating desktop HUD alerts (Windows MeshHudForm, macOS Hammerspoon/osascript, Linux notify-send)
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import json
import os
import platform
import queue
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DAEMON_VERSION = "2.3.1"
IS_WINDOWS = os.name == "nt"
CONFIG_DIR = Path.home() / ".config" / "antigravity-mesh"
TOKEN_FILE = CONFIG_DIR / "token"
PEERS_FILE = CONFIG_DIR / "peers.json"
INBOX_FILE = CONFIG_DIR / "inbox.jsonl"
ACTIVITY_DB = CONFIG_DIR / "activity.db"
SETTINGS_FILE = CONFIG_DIR / "monitor_settings.json"
PIXEL_AUDIT_FILE = Path.home() / ".local" / "state" / "pixel-bridge" / "audit.jsonl"
PLUGINS_DIR = Path.home() / ".gemini" / "config" / "plugins"
GEMINI_CONFIG = Path.home() / ".gemini" / "config" / "config.json"

BIND_HOST = os.environ.get("PEER_MESH_HOST", "127.0.0.1")
BIND_PORT = int(os.environ.get("PEER_MESH_PORT", "18789"))
START_TIME = time.time()
MAX_FILE_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_DB_EVENTS = 2000
MAX_LIVE_OUTPUT_CHARS = 32768

SILENT_ALLOWED_PATHS = {
    "/healthz",
    "/v1/status",
    "/v1/plugins",
    "/v1/activity",
    "/v1/inbox/list",
    "/v1/events",
}
SILENT_ALLOWED_KINDS = {"status", "plugins_list", "inbox_list"}

AGY_LOCK = threading.Lock()
DB_LOCK = threading.Lock()
JOBS_LOCK = threading.Lock()
SSE_LOCK = threading.Lock()
SSH_CACHE_LOCK = threading.Lock()
SSH_FETCH_LOCK = threading.Lock()
HUD_LOCK = threading.Lock()
SETTINGS_LOCK = threading.Lock()
CONFIG_FILE_LOCK = threading.Lock()
INBOX_LOCK = threading.Lock()
MOBILE_CACHE_LOCK = threading.Lock()
SHUTDOWN_EVENT = threading.Event()

ACTIVE_JOBS: dict[str, dict] = {}
SSE_SUBSCRIBERS: set[queue.Queue] = set()
SSH_CACHE: dict = {"ts": -10000.0, "data": {"active_sessions": [], "connections": [], "recent_logins": [], "error": None}}
MAC_SSH_LOG_CACHE: dict = {"ts": -10000.0, "logins": []}
WIN_SSH_LOG_CACHE: dict = {"ts": -10000.0, "logins": []}
LINUX_SSH_LOG_CACHE: dict = {"ts": -10000.0, "logins": []}
MOBILE_LINKS_CACHE: dict = {"ts": -10000.0, "data": {}}
PIXEL_AUDIT_CACHE: dict = {"mtime_ns": 0, "size": -1, "events": []}
LAST_HUD_TS = 0.0
DB_CONN: sqlite3.Connection | None = None
_DB_INSERT_COUNT = 0

SECRET_RE = re.compile(
    r"(?:ops_eyJ[A-Za-z0-9_\-]{16,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|"
    r"tskey-[A-Za-z0-9_\-]{16,}|"
    r"whsec_[A-Za-z0-9+/=_\-]{12,}|crsr_[A-Za-z0-9_\-]{16,}|agy_mcp_[A-Za-z0-9_\-]{16,}|"
    r"access-(?:production|sandbox|development)-[0-9a-f\-]{16,}|"
    r"sk-proj-[A-Za-z0-9_\-]{16,}|sk-ant-[A-Za-z0-9_\-]{16,}|sk-[A-Za-z0-9]{20,}|"
    r"xox[baprs]-[A-Za-z0-9\-]{10,}|"
    r"ya29\.[A-Za-z0-9._\-]{20,}|"
    r"AIza[0-9A-Za-z_\-]{20,}|"
    r"tvly-[A-Za-z0-9_\-]{12,}|fmu1-[A-Za-z0-9_\-]{10,}|aas_et/[A-Za-z0-9_\-]{10,}|"
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----|"
    r"BEGIN [A-Z0-9 ]*PRIVATE KEY)"
)

SECRET_PATTERNS = [
    re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s\"']+", re.IGNORECASE),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]{16,}", re.IGNORECASE),
    re.compile(r"(OP_SERVICE_ACCOUNT_TOKEN\s*[=:]\s*[\"']?)[^\s\"']+", re.IGNORECASE),
    re.compile(r"(PEER_MESH_TOKEN\s*[=:]\s*[\"']?)[^\s\"']+", re.IGNORECASE),
    SECRET_RE,
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _no_window_kwargs() -> dict:
    if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        tmp.replace(path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def _discover_windows_python_dirs() -> list[str]:
    found: list[str] = []
    if sys.executable:
        exe_dir = Path(sys.executable).resolve().parent
        found.append(str(exe_dir))
        scripts_dir = exe_dir / "Scripts"
        if scripts_dir.is_dir():
            found.append(str(scripts_dir))
    py_root = Path.home() / "AppData" / "Local" / "Programs" / "Python"
    if py_root.is_dir():
        try:
            for d in sorted(py_root.glob("Python3*"), reverse=True):
                if d.is_dir():
                    found.append(str(d))
                    if (d / "Scripts").is_dir():
                        found.append(str(d / "Scripts"))
        except Exception:
            pass
    return found


def _enriched_env(extra: dict | None = None) -> dict:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    if not IS_WINDOWS:
        home = str(Path.home())
        parts = [
            f"{home}/.local/bin",
            "/opt/homebrew/bin",
            "/opt/homebrew/sbin",
            "/usr/local/bin",
            env.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"),
        ]
        env["PATH"] = ":".join(dict.fromkeys(p for p in parts if p))
    else:
        home = str(Path.home())
        extra_paths = (
            [
                rf"{home}\.local\bin",
                rf"{home}\AppData\Local\agy\bin",
            ]
            + _discover_windows_python_dirs()
            + [
                rf"{home}\AppData\Local\Microsoft\WinGet\Links",
                r"C:\Program Files\nodejs",
                r"C:\Program Files\Git\cmd",
                r"C:\Program Files\Git\bin",
                r"C:\Program Files\Tailscale",
            ]
        )
        cur = env.get("PATH", "")
        cur_parts = [p for p in cur.split(";") if p]
        merged = list(dict.fromkeys(p for p in (extra_paths + cur_parts) if p))
        env["PATH"] = ";".join(merged)
    if extra:
        for k, v in extra.items():
            env[str(k)] = str(v)
    return env


def _load_token() -> str:
    env_tok = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text(encoding="utf-8").strip()
    raise RuntimeError(f"Missing peer mesh bearer token at {TOKEN_FILE}")


def _load_peers_cfg() -> dict:
    if PEERS_FILE.exists():
        try:
            return json.loads(PEERS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _self_peer_name() -> str:
    cfg = _load_peers_cfg()
    return (cfg.get("self") or socket.gethostname()).strip()


def _ip_to_peer_map() -> dict[str, str]:
    cfg = _load_peers_cfg()
    mapping: dict[str, str] = {}
    for pname, meta in (cfg.get("peers") or {}).items():
        if isinstance(meta, dict):
            ip = (meta.get("tailscale_ip") or "").strip()
            if ip:
                mapping[ip] = pname
    return mapping


def _redact(text: str | None) -> str:
    if not text:
        return ""
    out = str(text)
    try:
        tok = _load_token()
        if tok and len(tok) >= 12 and tok in out:
            out = out.replace(tok, "[REDACTED_MESH_TOKEN]")
    except Exception:
        pass
    for pat in SECRET_PATTERNS:
        if pat.groups >= 1:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


def _load_settings() -> dict:
    default = {"notify_mode": "off"}  # off | interactive | all
    if SETTINGS_FILE.exists():
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                mode = str(data.get("notify_mode", "off")).lower()
                if mode in ("off", "interactive", "all"):
                    default["notify_mode"] = mode
        except Exception:
            pass
    return default


def _save_settings(new_vals: dict) -> dict:
    with SETTINGS_LOCK:
        cur = _load_settings()
        if "notify_mode" in new_vals:
            mode = str(new_vals["notify_mode"]).lower().strip()
            if mode not in ("off", "interactive", "all"):
                raise ValueError("notify_mode must be one of: off, interactive, all")
            cur["notify_mode"] = mode
        _atomic_write_text(SETTINGS_FILE, json.dumps(cur, indent=2) + "\n")
    _broadcast_sse("settings", cur)
    return cur


# ---------------------------------------------------------------------------
# SQLite Activity Audit Log + SSE Broadcaster
# ---------------------------------------------------------------------------

def _init_db() -> sqlite3.Connection:
    global DB_CONN
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(ACTIVITY_DB), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            id TEXT UNIQUE NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            duration_ms INTEGER,
            kind TEXT NOT NULL,
            category TEXT NOT NULL,
            source_peer TEXT NOT NULL,
            source_ip TEXT NOT NULL DEFAULT '',
            client TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            detail_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'running',
            returncode INTEGER,
            stdout_preview TEXT NOT NULL DEFAULT '',
            stderr_preview TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_events_started ON events(started_at DESC);
        CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind);
        CREATE INDEX IF NOT EXISTS idx_events_category ON events(category);
        """
    )
    # Any jobs left in 'running' state from an earlier daemon crash/restart -> mark interrupted
    conn.execute(
        "UPDATE events SET status='interrupted', finished_at=COALESCE(finished_at, ?) WHERE status IN ('running', 'queued')",
        (_utc_now(),),
    )
    conn.commit()
    if not IS_WINDOWS:
        try:
            os.chmod(ACTIVITY_DB, 0o600)
        except OSError:
            pass
    DB_CONN = conn
    return conn


def _db_prune_locked() -> None:
    if DB_CONN is None:
        return
    DB_CONN.execute(
        """DELETE FROM events WHERE seq NOT IN (
               SELECT seq FROM events ORDER BY seq DESC LIMIT ?
           )""",
        (MAX_DB_EVENTS,),
    )


def _db_insert_event(ev: dict) -> None:
    global _DB_INSERT_COUNT
    if DB_CONN is None:
        return
    with DB_LOCK:
        try:
            DB_CONN.execute(
                """INSERT OR REPLACE INTO events
                   (id, started_at, finished_at, duration_ms, kind, category, source_peer,
                    source_ip, client, reason, summary, detail_json, status, returncode,
                    stdout_preview, stderr_preview)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    ev["id"],
                    ev["started_at"],
                    ev.get("finished_at"),
                    ev.get("duration_ms"),
                    ev["kind"],
                    ev["category"],
                    ev["source_peer"],
                    ev.get("source_ip", ""),
                    ev.get("client", ""),
                    ev.get("reason", ""),
                    ev.get("summary", ""),
                    json.dumps(ev.get("detail") or {}, ensure_ascii=False),
                    ev.get("status", "running"),
                    ev.get("returncode"),
                    ev.get("stdout_preview", ""),
                    ev.get("stderr_preview", ""),
                ),
            )
            _DB_INSERT_COUNT += 1
            if _DB_INSERT_COUNT >= 50:
                _DB_INSERT_COUNT = 0
                _db_prune_locked()
            DB_CONN.commit()
        except Exception:
            pass


def _db_update_event(
    job_id: str,
    *,
    status: str,
    finished_at: str,
    duration_ms: int,
    returncode: int | None = None,
    stdout_preview: str = "",
    stderr_preview: str = "",
    detail_patch: dict | None = None,
) -> None:
    if DB_CONN is None:
        return
    with DB_LOCK:
        try:
            if detail_patch:
                row = DB_CONN.execute("SELECT detail_json FROM events WHERE id = ?", (job_id,)).fetchone()
                det = {}
                if row and row["detail_json"]:
                    try:
                        det = json.loads(row["detail_json"])
                    except Exception:
                        det = {}
                det.update(detail_patch)
                DB_CONN.execute(
                    """UPDATE events
                       SET status=?, finished_at=?, duration_ms=?, returncode=?,
                           stdout_preview=?, stderr_preview=?, detail_json=?
                       WHERE id=?""",
                    (
                        status,
                        finished_at,
                        duration_ms,
                        returncode,
                        stdout_preview[:16000],
                        stderr_preview[:8000],
                        json.dumps(det, ensure_ascii=False),
                        job_id,
                    ),
                )
            else:
                DB_CONN.execute(
                    """UPDATE events
                       SET status=?, finished_at=?, duration_ms=?, returncode=?,
                           stdout_preview=?, stderr_preview=?
                       WHERE id=?""",
                    (
                        status,
                        finished_at,
                        duration_ms,
                        returncode,
                        stdout_preview[:16000],
                        stderr_preview[:8000],
                        job_id,
                    ),
                )
            _db_prune_locked()
            DB_CONN.commit()
        except Exception:
            pass


def _db_query_recent(limit: int = 80, category: str = "", kind: str = "", source_peer: str = "", hide_noise: bool = False) -> list[dict]:
    if DB_CONN is None:
        return []
    limit = max(1, min(int(limit or 80), 500))
    sql = "SELECT * FROM events WHERE 1=1"
    params: list = []
    if category:
        sql += " AND category = ?"
        params.append(category)
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    if source_peer:
        sql += " AND lower(source_peer) = lower(?)"
        params.append(source_peer)
    if hide_noise:
        sql += " AND category NOT IN ('health', 'cortex-sync', 'cortex-artifacts')"
    sql += " ORDER BY seq DESC LIMIT ?"
    params.append(limit)
    with DB_LOCK:
        rows = DB_CONN.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["detail"] = json.loads(d.pop("detail_json", "{}") or "{}")
        except Exception:
            d["detail"] = {}
        out.append(d)
    return out


def _db_stats() -> dict:
    if DB_CONN is None:
        return {"total": 0, "last_hour": 0, "errors_24h": 0, "by_category": {}, "by_source": {}}
    with DB_LOCK:
        total = DB_CONN.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        last_1h_cut = datetime.fromtimestamp(time.time() - 3600, tz=timezone.utc).isoformat()
        last_24h_cut = datetime.fromtimestamp(time.time() - 86400, tz=timezone.utc).isoformat()
        last_hour = DB_CONN.execute("SELECT COUNT(*) FROM events WHERE started_at >= ?", (last_1h_cut,)).fetchone()[0]
        errors_24h = DB_CONN.execute(
            "SELECT COUNT(*) FROM events WHERE started_at >= ? AND status IN ('error', 'timeout', 'killed')",
            (last_24h_cut,),
        ).fetchone()[0]
        by_cat = {
            r[0]: r[1]
            for r in DB_CONN.execute(
                "SELECT category, COUNT(*) FROM events WHERE started_at >= ? GROUP BY category ORDER BY COUNT(*) DESC",
                (last_24h_cut,),
            ).fetchall()
        }
        by_src = {
            r[0]: r[1]
            for r in DB_CONN.execute(
                "SELECT source_peer, COUNT(*) FROM events WHERE started_at >= ? GROUP BY source_peer ORDER BY COUNT(*) DESC",
                (last_24h_cut,),
            ).fetchall()
        }
    return {
        "total": total,
        "last_hour": last_hour,
        "errors_24h": errors_24h,
        "by_category": by_cat,
        "by_source": by_src,
    }


def _broadcast_sse(event_type: str, data: dict) -> None:
    payload = {"event": event_type, "data": data, "ts": _utc_now()}
    with SSE_LOCK:
        dead = []
        for q in list(SSE_SUBSCRIBERS):
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    dead.append(q)
            except Exception:
                dead.append(q)
        for q in dead:
            SSE_SUBSCRIBERS.discard(q)


def _log_rich(line: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        sys.stderr.write(f"[{ts}] {line}\n")
        sys.stderr.flush()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Caller Attribution, Workload Classification & Optional Non-Activating HUD
# ---------------------------------------------------------------------------

def _extract_caller(headers, client_addr: str, request_path: str = "") -> dict:
    ip_map = _ip_to_peer_map()
    # P1.3: Trust ONLY the rightmost X-Forwarded-For IP appended by local Tailscale Serve proxy
    xff_raw = (headers.get("X-Forwarded-For") or "").strip()
    xff = xff_raw.split(",")[-1].strip() if (xff_raw and client_addr in ("127.0.0.1", "::1")) else ""
    src_ip = xff or client_addr or ""
    header_from = (headers.get("X-Mesh-From") or "").strip()
    header_client = (headers.get("X-Mesh-Client") or "").strip()
    header_reason = (headers.get("X-Mesh-Reason") or "").strip()
    raw_silent = (headers.get("X-Mesh-Silent") or "").strip().lower() in ("1", "true", "yes")
    silent = raw_silent and (request_path in SILENT_ALLOWED_PATHS)
    ts_login = (headers.get("Tailscale-User-Login") or "").strip()
    ua = (headers.get("User-Agent") or "").strip()

    # Prefer verified network / Tailscale identity over client-supplied X-Mesh-From
    verified_peer = ""
    if src_ip in ip_map:
        verified_peer = ip_map[src_ip]
    elif src_ip in ("127.0.0.1", "::1") and not xff:
        verified_peer = _self_peer_name()
    elif ts_login:
        verified_peer = f"tailnet:{ts_login}"

    claimed_from = ""
    if verified_peer:
        source_peer = verified_peer
        if header_from and header_from.lower() != verified_peer.lower():
            claimed_from = header_from[:120]
    elif header_from:
        source_peer = header_from[:120]
    elif src_ip:
        source_peer = src_ip
    else:
        source_peer = "unknown"

    if not header_client:
        if "curl" in ua.lower():
            header_client = "curl"
        elif "python-urllib" in ua.lower():
            header_client = "python-client"
        elif "undici" in ua.lower() or "node" in ua.lower():
            header_client = "node-client"
        elif "cfnetwork" in ua.lower() or "darwin" in ua.lower() or "desklux" in ua.lower():
            header_client = "macos-native"
        elif ua:
            header_client = ua[:40]
        else:
            header_client = "mesh-client"

    return {
        "source_peer": source_peer,
        "claimed_from": claimed_from,
        "source_ip": src_ip,
        "client": header_client,
        "reason": header_reason[:200],
        "silent": silent,
    }


def _classify_event(kind: str, client: str, text_blob: str) -> str:
    low = (text_blob or "").lower()
    cl = (client or "").lower()
    if kind == "agy":
        return "agent-ask"
    if kind in ("status", "plugins_list"):
        return "health"
    if kind in ("inbox_post", "inbox_list"):
        return "handoff"
    if kind == "plugin_enable":
        return "plugin-sync"
    if "cortex_sync" in low or ".cortex_sync_" in low or cl == "cortex-sync":
        return "cortex-sync"
    if "cortex_artifacts" in low or "antigravity-reports" in low or cl == "cortex-artifacts":
        return "cortex-artifacts"
    if cl in ("desklux", "desk-off") or any(k in low for k in ("desklux", "desk-off", "desk-brightness", "betterdisplay", "displayplacer", "display-off")):
        return "display-desk"
    if kind == "pixel" or cl == "pixel-bridge":
        return "pixel-bridge"
    if cl == "beeper-bridge" or "beeper" in low:
        return "beeper"
    if cl == "media-arr" or any(k in low for k in ("radarr", "sonarr", "prowlarr", "jellyseerr", "jellyfin", "transmission")):
        return "media-arr"
    if ".gemini/config/plugins/" in low.replace("\\", "/") and kind in ("file_write", "file_read"):
        return "plugin-sync"
    if kind == "exec":
        return "agent-exec"
    if kind in ("file_read", "file_write"):
        return "file-io"
    return "other"


def _run_and_reap(argv: list[str], *, timeout: float = 10.0, **extra_kwargs) -> int:
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **extra_kwargs,
    )
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except Exception:
            pass
        return -1


def _maybe_notify_hud(ev: dict) -> None:
    global LAST_HUD_TS
    settings = _load_settings()
    mode = settings.get("notify_mode", "off")
    if mode == "off":
        return
    if ev.get("source_peer") == _self_peer_name():
        return  # Don't alert for local self-calls
    cat = ev.get("category", "")
    kind = ev.get("kind", "")
    if mode == "interactive":
        if kind not in ("exec", "agy") or cat in ("health", "cortex-sync", "cortex-artifacts"):
            return
    elif mode == "all":
        if cat == "health":
            return

    now = time.monotonic()
    with HUD_LOCK:
        if now - LAST_HUD_TS < 2.2:
            return
        LAST_HUD_TS = now

    title = f"Mesh ← {ev.get('source_peer', 'peer')} [{cat}]"
    msg = (ev.get("summary") or kind)[:96]

    def _fire() -> None:
        try:
            if IS_WINDOWS:
                t_b64 = base64.b64encode(title.encode("utf-8")).decode("ascii")
                m_b64 = base64.b64encode(msg.encode("utf-8")).decode("ascii")
                color_hex = "#38bdf8" if kind == "exec" else "#a78bfa"
                ps = f"""
Add-Type -TypeDefinition @"
using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;
public class MeshHudForm : Form {{
    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int val, int size);
    private Color _accent;
    public MeshHudForm(string title, string msg, Color accent, int durationMs) {{
        _accent = accent;
        this.FormBorderStyle = FormBorderStyle.None;
        this.ShowInTaskbar = false;
        this.TopMost = true;
        this.StartPosition = FormStartPosition.Manual;
        this.BackColor = Color.FromArgb(16, 20, 29);
        this.Opacity = 0.93;
        this.Width = 520;
        this.Height = 68;
        var scr = Screen.PrimaryScreen.WorkingArea;
        this.Location = new Point(scr.Right - this.Width - 20, scr.Top + 20);
        var titleLbl = new Label {{ Text = title, ForeColor = accent, Font = new Font("Segoe UI Semibold", 9.0f), AutoSize = false, Location = new Point(18, 10), Size = new Size(this.Width - 36, 18) }};
        var msgLbl = new Label {{ Text = msg, ForeColor = Color.FromArgb(241, 245, 249), Font = new Font("Consolas", 9.5f), AutoSize = false, Location = new Point(18, 32), Size = new Size(this.Width - 36, 24) }};
        this.Controls.Add(titleLbl);
        this.Controls.Add(msgLbl);
        var timer = new Timer {{ Interval = durationMs }};
        timer.Tick += (s, e) => {{
            timer.Stop();
            var fade = new Timer {{ Interval = 20 }};
            fade.Tick += (fs, fe) => {{
                if (this.Opacity <= 0.08) {{ fade.Stop(); this.Close(); }} else {{ this.Opacity -= 0.14; }}
            }};
            fade.Start();
        }};
        this.Shown += (s, e) => {{
            try {{ int pref = 2; DwmSetWindowAttribute(this.Handle, 33, ref pref, 4); }} catch {{}}
            timer.Start();
        }};
    }}
    protected override bool ShowWithoutActivation {{ get {{ return true; }} }}
    protected override CreateParams CreateParams {{
        get {{
            var cp = base.CreateParams;
            cp.ExStyle |= 0x08000000 | 0x00000080 | 0x00000008 | 0x00000020;
            return cp;
        }}
    }}
    protected override void OnPaint(PaintEventArgs e) {{
        base.OnPaint(e);
        using (var pen = new Pen(_accent, 2)) {{ e.Graphics.DrawRectangle(pen, 1, 1, this.Width - 3, this.Height - 3); }}
    }}
}}
"@ -ReferencedAssemblies System.Windows.Forms,System.Drawing
$t = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{t_b64}'))
$m = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{m_b64}'))
$c = [System.Drawing.ColorTranslator]::FromHtml('{color_hex}')
[System.Windows.Forms.Application]::Run((New-Object MeshHudForm($t, $m, $c, 2400)))
"""
                enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
                _run_and_reap(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-WindowStyle", "Hidden", "-EncodedCommand", enc],
                    timeout=10.0,
                    **_no_window_kwargs(),
                )
            elif platform.system() == "Darwin":
                hs_bin = shutil.which("hs") or ("/opt/homebrew/bin/hs" if os.path.isfile("/opt/homebrew/bin/hs") else None)
                shown_hs = False
                if hs_bin:
                    # Native zero-focus dark floating HUD via Hammerspoon matching Windows MeshHudForm
                    stroke = "{red=0.22,green=0.74,blue=0.97,alpha=0.95}" if kind == "exec" else "{red=0.65,green=0.55,blue=0.98,alpha=0.95}"
                    hud_text = f"{title}\n{msg}".replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
                    lua = (
                        f'hs.alert.show("{hud_text}", '
                        f'{{strokeWidth=2, strokeColor={stroke}, '
                        f'fillColor={{red=0.06,green=0.08,blue=0.12,alpha=0.93}}, '
                        f'textColor={{red=0.95,green=0.96,blue=0.98,alpha=1}}, '
                        f'textFont="Menlo", textSize=13, radius=10, padding=14, atScreenEdge=1}}, 2.4)'
                    )
                    rc = _run_and_reap([hs_bin, "-c", lua], timeout=3.5)
                    shown_hs = (rc == 0)
                if not shown_hs:
                    safe_t = title.replace("\\", "\\\\").replace('"', '\\"')
                    safe_m = msg.replace("\\", "\\\\").replace('"', '\\"')
                    _run_and_reap(
                        ["osascript", "-e", f'display notification "{safe_m}" with title "{safe_t}"'],
                        timeout=6.0,
                    )
            elif platform.system() == "Linux":
                ns_bin = shutil.which("notify-send")
                if ns_bin:
                    _run_and_reap(
                        [ns_bin, "-t", "2600", "-a", "Antigravity Peer Mesh", title, msg],
                        timeout=5.0,
                    )
        except Exception:
            pass

    threading.Thread(target=_fire, daemon=True).start()


# ---------------------------------------------------------------------------
# Process Tree Management & Live Subprocess Execution
# ---------------------------------------------------------------------------

def _kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is not None:
            return
        if IS_WINDOWS:
            tk = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
            subprocess.run(
                [tk, "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
                **_no_window_kwargs(),
            )
            if proc.poll() is None:
                proc.kill()
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                time.sleep(0.3)
                if proc.poll() is None:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _serialize_active_job(job: dict) -> dict:
    return {
        "id": job["id"],
        "kind": job["kind"],
        "category": job["category"],
        "source_peer": job["source_peer"],
        "source_ip": job["source_ip"],
        "client": job["client"],
        "reason": job.get("reason", ""),
        "summary": job["summary"],
        "detail": job.get("detail") or {},
        "pid": job.get("pid"),
        "status": job.get("status", "running"),
        "started_at": job["started_at"],
        "elapsed_ms": int((time.time() - job["started_ts"]) * 1000),
        "live_stdout": job.get("live_stdout", ""),
        "live_stderr": job.get("live_stderr", ""),
    }


def _snapshot_active_jobs() -> list[dict]:
    with JOBS_LOCK:
        return [_serialize_active_job(j) for j in ACTIVE_JOBS.values()]


def _run_tracked_subprocess(
    job_id: str,
    argv: list[str],
    *,
    cwd: str,
    env: dict,
    timeout: int,
    max_stdout: int = 100000,
    max_stderr: int = 32000,
) -> tuple[int, str, str, bool, bool]:
    """Run a child process with live rate-limited stdout/stderr streaming into ACTIVE_JOBS + SSE."""
    popen_kwargs: dict = {
        "cwd": cwd,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if IS_WINDOWS:
        popen_kwargs.update(_no_window_kwargs())
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(argv, **popen_kwargs)
    already_cancelled = False
    with JOBS_LOCK:
        j = ACTIVE_JOBS.get(job_id)
        if j is not None:
            j["pid"] = proc.pid
            j["proc"] = proc
            j["status"] = "running"
            j["detail"]["pid"] = proc.pid
            already_cancelled = bool(j.get("cancelled", False))

    if already_cancelled:
        _kill_process_tree(proc)

    _broadcast_sse("job_pid", {"id": job_id, "pid": proc.pid, "status": "running"})

    out_parts: list[str] = []
    err_parts: list[str] = []
    emit_lock = threading.Lock()
    last_emit = [0.0]

    def _reader(stream, parts: list[str], field: str, limit_chars: int) -> None:
        total = 0
        pending_buf: list[str] = []
        stream_name = "stdout" if field == "live_stdout" else "stderr"

        def _flush(force: bool = False) -> None:
            if not pending_buf:
                return
            now = time.monotonic()
            with emit_lock:
                if not force and (now - last_emit[0]) < 0.12:
                    return
                last_emit[0] = now
            chunk = "".join(pending_buf)[:2000]
            pending_buf.clear()
            if chunk:
                _broadcast_sse("job_output", {"id": job_id, "stream": stream_name, "chunk": chunk})

        try:
            for line in iter(stream.readline, ""):
                if total < limit_chars:
                    parts.append(line)
                    total += len(line)
                clean_chunk = _redact(line)
                with JOBS_LOCK:
                    job = ACTIVE_JOBS.get(job_id)
                    if job is not None:
                        cur = job.get(field, "") + clean_chunk
                        if len(cur) > MAX_LIVE_OUTPUT_CHARS:
                            cur = cur[-MAX_LIVE_OUTPUT_CHARS:]
                        job[field] = cur
                if clean_chunk:
                    pending_buf.append(clean_chunk)
                    _flush(force=False)
        except Exception:
            pass
        finally:
            _flush(force=True)
            try:
                stream.close()
            except Exception:
                pass

    t_out = threading.Thread(target=_reader, args=(proc.stdout, out_parts, "live_stdout", max_stdout), daemon=True)
    t_err = threading.Thread(target=_reader, args=(proc.stderr, err_parts, "live_stderr", max_stderr), daemon=True)
    t_out.start()
    t_err.start()

    timed_out = False
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_tree(proc)
        try:
            rc = proc.wait(timeout=5)
        except Exception:
            rc = -1

    t_out.join(timeout=2.0)
    t_err.join(timeout=2.0)

    cancelled = False
    with JOBS_LOCK:
        job = ACTIVE_JOBS.get(job_id)
        if job is not None:
            cancelled = bool(job.get("cancelled", False))

    return rc, "".join(out_parts), "".join(err_parts), timed_out, cancelled


# ---------------------------------------------------------------------------
# Live + Recent Incoming SSH Visibility (Windows & POSIX)
# ---------------------------------------------------------------------------

def _parse_ssh_login_line(ln: str, iso_utc: str, ip_map: dict[str, str]) -> dict | None:
    m_acc = re.search(r"Accepted\s+(\S+)\s+for\s+(\S+)\s+from\s+([0-9a-fA-F.:]+)\s+port\s+(\d+)", ln)
    if m_acc:
        rip = m_acc.group(3)
        return {
            "time": iso_utc,
            "event": "accepted",
            "auth": m_acc.group(1),
            "user": m_acc.group(2),
            "remote_ip": rip,
            "peer": ip_map.get(rip, rip),
            "port": int(m_acc.group(4)),
        }
    m_disc = re.search(
        r"Disconnected from\s+(?:(?:authenticating|invalid)\s+)?(?:user\s+\S+\s+)?([0-9a-fA-F.:]+)\s+port\s+(\d+)",
        ln,
    )
    if m_disc:
        rip = m_disc.group(1)
        return {
            "time": iso_utc,
            "event": "disconnected",
            "remote_ip": rip,
            "peer": ip_map.get(rip, rip),
            "port": int(m_disc.group(2)),
        }
    return None


# ---------------------------------------------------------------------------
# Zero-Fork Native Process & ADB Wire-Protocol Inspection (v2.3.0)
# ---------------------------------------------------------------------------

_MAC_LIBPROC = None
if platform.system() == "Darwin":
    try:
        _MAC_LIBPROC = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        _MAC_LIBPROC.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _MAC_LIBPROC.proc_listallpids.restype = ctypes.c_int
        _MAC_LIBPROC.proc_name.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        _MAC_LIBPROC.proc_name.restype = ctypes.c_int
    except Exception:
        _MAC_LIBPROC = None


_WIN_K32 = None
_WIN_PROCESSENTRY32W = None
if IS_WINDOWS:
    try:
        from ctypes import wintypes as _wt

        class _PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", _wt.DWORD),
                ("cntUsage", _wt.DWORD),
                ("th32ProcessID", _wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", _wt.DWORD),
                ("cntThreads", _wt.DWORD),
                ("th32ParentProcessID", _wt.DWORD),
                ("pcPriClassBase", _wt.LONG),
                ("dwFlags", _wt.DWORD),
                ("szExeFile", _wt.WCHAR * 260),
            ]

        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.CreateToolhelp32Snapshot.argtypes = [_wt.DWORD, _wt.DWORD]
        _k32.CreateToolhelp32Snapshot.restype = _wt.HANDLE
        _k32.Process32FirstW.argtypes = [_wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        _k32.Process32FirstW.restype = _wt.BOOL
        _k32.Process32NextW.argtypes = [_wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        _k32.Process32NextW.restype = _wt.BOOL
        _k32.CloseHandle.argtypes = [_wt.HANDLE]
        _k32.CloseHandle.restype = _wt.BOOL
        _WIN_K32 = _k32
        _WIN_PROCESSENTRY32W = _PROCESSENTRY32W
    except Exception:
        _WIN_K32 = None
        _WIN_PROCESSENTRY32W = None


def _native_proc_counts(names_lower: set[str]) -> dict[str, int] | None:
    """Count running processes matching names_lower with zero subprocess forks.
    Returns None if native inspection is unavailable (caller should fall back)."""
    counts = {n: 0 for n in names_lower}
    sys_name = platform.system()
    if sys_name == "Darwin":
        if _MAC_LIBPROC is None:
            return None
        try:
            n_est = _MAC_LIBPROC.proc_listallpids(None, 0)
            if n_est <= 0:
                return None
            buf = (ctypes.c_int * (n_est + 64))()
            n_got = _MAC_LIBPROC.proc_listallpids(buf, ctypes.sizeof(buf))
            if n_got <= 0:
                return None
            nbuf = ctypes.create_string_buffer(256)
            for i in range(n_got):
                pid = buf[i]
                if pid <= 0:
                    continue
                if _MAC_LIBPROC.proc_name(pid, nbuf, 256) > 0:
                    pname = nbuf.value.decode("utf-8", "ignore").lower()
                    if pname in counts:
                        counts[pname] += 1
            return counts
        except Exception:
            return None
    if IS_WINDOWS:
        if _WIN_K32 is None or _WIN_PROCESSENTRY32W is None:
            return None
        try:
            TH32CS_SNAPPROCESS = 0x00000002
            INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
            snap = _WIN_K32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
            if not snap or snap == INVALID_HANDLE_VALUE:
                return None
            try:
                pe = _WIN_PROCESSENTRY32W()
                pe.dwSize = ctypes.sizeof(_WIN_PROCESSENTRY32W)
                if _WIN_K32.Process32FirstW(snap, ctypes.byref(pe)):
                    while True:
                        exe = pe.szExeFile.lower()
                        if exe in counts:
                            counts[exe] += 1
                        if not _WIN_K32.Process32NextW(snap, ctypes.byref(pe)):
                            break
            finally:
                _WIN_K32.CloseHandle(snap)
            return counts
        except Exception:
            return None
    if sys_name == "Linux":
        try:
            with os.scandir("/proc") as it:
                for entry in it:
                    if not entry.name.isdigit():
                        continue
                    try:
                        comm = Path(entry.path, "comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
                        if comm in counts:
                            counts[comm] += 1
                    except OSError:
                        continue
            return counts
        except Exception:
            return None
    return None


def _adb_devices_via_socket(host: str = "127.0.0.1", port: int = 5037, timeout: float = 0.4) -> list[str] | None:
    """Query the local ADB server directly over TCP :5037 (0 subprocess forks).
    Returns [] if ADB server is not running; returns None only on protocol framing error."""
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(b"000chost:devices")
            hdr = b""
            while len(hdr) < 4:
                chunk = sock.recv(4 - len(hdr))
                if not chunk:
                    return None
                hdr += chunk
            if hdr != b"OKAY":
                return None
            len_hex = b""
            while len(len_hex) < 4:
                chunk = sock.recv(4 - len(len_hex))
                if not chunk:
                    return None
                len_hex += chunk
            total = int(len_hex.decode("ascii"), 16)
            body = b""
            while len(body) < total:
                chunk = sock.recv(min(4096, total - len(body)))
                if not chunk:
                    break
                body += chunk
            serials: list[str] = []
            for ln in body.decode("utf-8", "replace").splitlines():
                parts = ln.strip().split()
                if len(parts) >= 2 and parts[1] == "device":
                    serials.append(parts[0])
            return serials
    except OSError:
        return []
    except Exception:
        return None


def _inspect_ssh_uncached() -> dict:
    ip_map = _ip_to_peer_map()
    if IS_WINDOWS:
        win_counts = _native_proc_counts({"sshd-session.exe", "sshd.exe"})
        has_active_win_ssh = (
            True
            if win_counts is None
            else (win_counts.get("sshd-session.exe", 0) > 0 or win_counts.get("sshd.exe", 0) > 1)
        )
        now_m = time.monotonic()
        if not has_active_win_ssh and (now_m - WIN_SSH_LOG_CACHE["ts"]) < 300.0:
            return {
                "active_sessions": [],
                "connections": [],
                "recent_logins": list(WIN_SSH_LOG_CACHE["logins"]),
                "error": None,
            }
        ps = r"""
$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$procs = @(Get-CimInstance Win32_Process)
$byPid = @{}
foreach ($p in $procs) { $byPid[[int]$p.ProcessId] = $p }
$sshdSessions = @($procs | Where-Object {
    $_.Name -eq 'sshd-session.exe' -or (
        $_.Name -eq 'sshd.exe' -and $byPid.ContainsKey([int]$_.ParentProcessId) -and $byPid[[int]$_.ParentProcessId].Name -eq 'sshd.exe'
    )
})
$active = @()
foreach ($s in $sshdSessions) {
    $spid = [int]$s.ProcessId
    $desc = @()
    $queue = New-Object System.Collections.Queue
    $queue.Enqueue($spid)
    $visited = @{}
    while ($queue.Count -gt 0) {
        $cur = $queue.Dequeue()
        foreach ($c in ($procs | Where-Object { [int]$_.ParentProcessId -eq $cur })) {
            $cpid = [int]$c.ProcessId
            if (-not $visited.ContainsKey($cpid)) {
                $visited[$cpid] = $true
                $queue.Enqueue($cpid)
                $desc += [pscustomobject]@{
                    pid = $cpid
                    ppid = $cur
                    name = $c.Name
                    cmdline = if ($c.CommandLine) { $c.CommandLine.Substring(0, [Math]::Min(500, $c.CommandLine.Length)) } else { '' }
                    started = if ($c.CreationDate) { $c.CreationDate.ToUniversalTime().ToString('o') } else { '' }
                }
            }
        }
    }
    $active += [pscustomobject]@{
        session_pid = $spid
        started = if ($s.CreationDate) { $s.CreationDate.ToUniversalTime().ToString('o') } else { '' }
        cmdline = if ($s.CommandLine) { $s.CommandLine } else { $s.Name }
        children = $desc
    }
}
$conns = @(Get-NetTCPConnection -LocalPort 22 -State Established | ForEach-Object {
    [pscustomobject]@{
        remote_ip = $_.RemoteAddress
        remote_port = $_.RemotePort
        owning_pid = $_.OwningProcess
    }
})
$evts = @(Get-WinEvent -LogName 'OpenSSH/Operational' -MaxEvents 25 | Where-Object {
    $_.Message -match 'Accepted |Disconnected from '
} | Select-Object -First 15 | ForEach-Object {
    [pscustomobject]@{
        time = $_.TimeCreated.ToUniversalTime().ToString('o')
        message = $_.Message
    }
})
[pscustomobject]@{
    active_sessions = $active
    connections = $conns
    recent_logins = $evts
} | ConvertTo-Json -Depth 5 -Compress
"""
        enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
        try:
            res = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                **_no_window_kwargs(),
            )
            raw = (res.stdout or "").strip()
            data = json.loads(raw) if raw else {}
        except Exception as exc:
            return {"active_sessions": [], "connections": [], "recent_logins": [], "error": str(exc)}

        def _as_list(v):
            if v is None:
                return []
            return v if isinstance(v, list) else [v]

        conns = _as_list(data.get("connections"))
        for c in conns:
            rip = str(c.get("remote_ip", ""))
            c["peer"] = ip_map.get(rip, rip)

        sessions = _as_list(data.get("active_sessions"))
        for s in sessions:
            s["children"] = _as_list(s.get("children"))
            for ch in s["children"]:
                ch["cmdline"] = _redact(ch.get("cmdline", ""))

        logins = []
        for ev in _as_list(data.get("recent_logins")):
            parsed = _parse_ssh_login_line(str(ev.get("message", "")), ev.get("time", ""), ip_map)
            if parsed:
                logins.append(parsed)
        WIN_SSH_LOG_CACHE["ts"] = time.monotonic()
        WIN_SSH_LOG_CACHE["logins"] = list(logins)
        return {"active_sessions": sessions, "connections": conns, "recent_logins": logins, "error": None}

    # macOS / Linux POSIX SSH inspection (zero-fork fast path when 0 sshd sessions exist)
    sessions = []
    conns = []
    logins = []
    sys_name = platform.system()
    posix_counts = _native_proc_counts({"sshd-session", "sshd"})
    if posix_counts is None:
        has_active_posix_ssh = True
    elif sys_name == "Darwin":
        # macOS launchd spawns sshd/sshd-session strictly on demand
        has_active_posix_ssh = (posix_counts.get("sshd-session", 0) > 0 or posix_counts.get("sshd", 0) > 0)
    else:
        has_active_posix_ssh = (posix_counts.get("sshd-session", 0) > 0 or posix_counts.get("sshd", 0) > 1)

    if has_active_posix_ssh:
        try:
            ps_out = subprocess.run(
                ["ps", "-axo", "pid=,ppid=,command="],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3,
            ).stdout
            rows = []
            by_ppid: dict[int, list[tuple[int, str]]] = {}
            for ln in ps_out.splitlines():
                parts = ln.strip().split(None, 2)
                if len(parts) == 3:
                    try:
                        pid_i, ppid_i = int(parts[0]), int(parts[1])
                    except ValueError:
                        continue
                    rows.append((pid_i, ppid_i, parts[2]))
                    by_ppid.setdefault(ppid_i, []).append((pid_i, parts[2]))
            ssh_rows = [
                r for r in rows
                if ("sshd-session:" in r[2] or "sshd:" in r[2])
                and "[net]" not in r[2]
                and "[priv]" not in r[2]
                and not r[2].strip().endswith("/sshd")
            ]
            for spid, _ppid, cmd in ssh_rows:
                children = []
                bfs = [spid]
                visited = {spid}
                while bfs:
                    cur = bfs.pop(0)
                    for cpid, ccmd in by_ppid.get(cur, []):
                        if cpid not in visited:
                            visited.add(cpid)
                            bfs.append(cpid)
                            children.append({
                                "pid": cpid,
                                "ppid": cur,
                                "name": Path(ccmd.split()[0]).name if ccmd.split() else "proc",
                                "cmdline": _redact(ccmd[:500]),
                            })
                sessions.append({"session_pid": spid, "cmdline": _redact(cmd[:240]), "children": children})
        except Exception:
            pass

        # Active established TCP :22 connections
        seen_conns: set[tuple[str, int]] = set()
        if sys_name == "Linux":
            try:
                ss_bin = shutil.which("ss")
                if ss_bin:
                    ss_out = subprocess.run(
                        [ss_bin, "-Htn", "state", "established"],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=3,
                    ).stdout
                    for ln in ss_out.splitlines():
                        parts = ln.split()
                        if len(parts) < 4:
                            continue
                        local_ep, rem_ep = parts[2], parts[3]
                        if not local_ep.endswith(":22"):
                            continue
                        if ":" not in rem_ep:
                            continue
                        rip, rport_s = rem_ep.rsplit(":", 1)
                        rip = rip.strip("[]")
                        if rip.startswith("::ffff:"):
                            rip = rip[7:]
                        try:
                            rport = int(rport_s)
                        except ValueError:
                            rport = 0
                        key = (rip, rport)
                        if key not in seen_conns:
                            seen_conns.add(key)
                            conns.append({"remote_ip": rip, "remote_port": rport, "peer": ip_map.get(rip, rip)})
            except Exception:
                pass
        else:
            try:
                ns_out = subprocess.run(
                    ["netstat", "-an", "-p", "tcp"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=3,
                ).stdout
                for ln in ns_out.splitlines():
                    if "ESTABLISHED" not in ln:
                        continue
                    parts = ln.split()
                    if len(parts) < 6:
                        continue
                    local_ep, rem_ep = parts[3], parts[4]
                    if not (local_ep.endswith(".22") or local_ep.endswith(":22")):
                        continue
                    if "." in rem_ep:
                        rip, rport_s = rem_ep.rsplit(".", 1)
                    elif ":" in rem_ep:
                        rip, rport_s = rem_ep.rsplit(":", 1)
                    else:
                        continue
                    try:
                        rport = int(rport_s)
                    except ValueError:
                        rport = 0
                    key = (rip, rport)
                    if key not in seen_conns:
                        seen_conns.add(key)
                        conns.append({"remote_ip": rip, "remote_port": rport, "peer": ip_map.get(rip, rip)})
            except Exception:
                pass

    # Recent macOS OpenSSH logins via Unified Logging (`log show --info`, cached 300s to avoid logd churn)
    if sys_name == "Darwin":
        now_m = time.monotonic()
        if now_m - MAC_SSH_LOG_CACHE["ts"] < 300.0:
            logins = list(MAC_SSH_LOG_CACHE["logins"])
        else:
            parsed_logins = []
            log_ok = False
            try:
                lg_res = subprocess.run(
                    [
                        "/usr/bin/log",
                        "show",
                        "--info",
                        "--style",
                        "compact",
                        "--last",
                        "2h",
                        "--predicate",
                        'process CONTAINS "sshd" AND (eventMessage CONTAINS "Accepted" OR eventMessage CONTAINS "Disconnected")',
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5,
                )
                if lg_res.returncode == 0:
                    log_ok = True
                    for ln in reversed((lg_res.stdout or "").splitlines()):
                        m_ts = re.match(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?)\s+", ln)
                        if not m_ts:
                            continue
                        try:
                            dt_local = datetime.fromisoformat(m_ts.group(1)).astimezone()
                            iso_utc = dt_local.astimezone(timezone.utc).isoformat()
                        except Exception:
                            iso_utc = m_ts.group(1)
                        parsed = _parse_ssh_login_line(ln, iso_utc, ip_map)
                        if parsed:
                            parsed_logins.append(parsed)
                        if len(parsed_logins) >= 15:
                            break
            except Exception:
                pass
            if log_ok:
                MAC_SSH_LOG_CACHE["ts"] = time.monotonic()
                MAC_SSH_LOG_CACHE["logins"] = parsed_logins
                logins = list(parsed_logins)
            else:
                logins = list(MAC_SSH_LOG_CACHE["logins"])
    elif sys_name == "Linux":
        now_m = time.monotonic()
        if now_m - LINUX_SSH_LOG_CACHE["ts"] < 15.0:
            logins = list(LINUX_SSH_LOG_CACHE["logins"])
        else:
            parsed_logins = []
            raw_lines: list[str] = []
            try:
                jc_bin = shutil.which("journalctl")
                if jc_bin:
                    jc_res = subprocess.run(
                        [jc_bin, "-u", "sshd", "-u", "ssh", "-n", "60", "--no-pager", "-o", "short-iso"],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=4,
                    )
                    if jc_res.returncode == 0 and jc_res.stdout:
                        raw_lines = jc_res.stdout.splitlines()
            except Exception:
                pass
            if not raw_lines:
                for log_path in (Path("/var/log/auth.log"), Path("/var/log/secure")):
                    if log_path.exists():
                        try:
                            raw_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
                            break
                        except Exception:
                            pass
            for ln in reversed(raw_lines):
                if "Accepted " not in ln and "Disconnected from " not in ln:
                    continue
                iso_utc = ""
                m_iso = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[^\s]*)\s+", ln)
                if m_iso:
                    try:
                        iso_utc = datetime.fromisoformat(m_iso.group(1)).astimezone(timezone.utc).isoformat()
                    except Exception:
                        iso_utc = m_iso.group(1)
                else:
                    m_sys = re.match(r"^([A-Z][a-z]{2}\s+\d+\s+\d{2}:\d{2}:\d{2})\s+", ln)
                    if m_sys:
                        iso_utc = m_sys.group(1)
                parsed = _parse_ssh_login_line(ln, iso_utc, ip_map)
                if parsed:
                    parsed_logins.append(parsed)
                if len(parsed_logins) >= 15:
                    break
            LINUX_SSH_LOG_CACHE["ts"] = time.monotonic()
            LINUX_SSH_LOG_CACHE["logins"] = parsed_logins
            logins = list(parsed_logins)

    return {"active_sessions": sessions, "connections": conns, "recent_logins": logins, "error": None}


def inspect_ssh(max_age: float = 45.0) -> dict:
    now = time.monotonic()
    with SSH_CACHE_LOCK:
        if now - SSH_CACHE["ts"] < max_age:
            return SSH_CACHE["data"]
    with SSH_FETCH_LOCK:
        now2 = time.monotonic()
        with SSH_CACHE_LOCK:
            if now2 - SSH_CACHE["ts"] < max_age:
                return SSH_CACHE["data"]
        data = _inspect_ssh_uncached()
        with SSH_CACHE_LOCK:
            SSH_CACHE["ts"] = time.monotonic()
            SSH_CACHE["data"] = data
        return data


# ---------------------------------------------------------------------------
# Original & New Endpoint Handlers
# ---------------------------------------------------------------------------

def _find_agy(env: dict) -> str:
    candidates = []
    if IS_WINDOWS:
        candidates.append(str(Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe"))
        found = shutil.which("agy.exe", path=env.get("PATH")) or shutil.which("agy", path=env.get("PATH"))
    else:
        candidates.append(str(Path.home() / ".local" / "bin" / "agy"))
        found = shutil.which("agy", path=env.get("PATH"))
    for c in candidates:
        if os.path.isfile(c):
            return c
    if found:
        return found
    raise FileNotFoundError("agy CLI binary not found on PATH")


def _quick_version(cmd: list[str], env: dict) -> str | None:
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            env=env,
            encoding="utf-8",
            errors="replace",
            **_no_window_kwargs(),
        )
        out = (res.stdout or res.stderr or "").strip().splitlines()
        return out[0].strip() if out else None
    except Exception:
        return None


def _list_plugins() -> list[dict]:
    enabled_map = {}
    if GEMINI_CONFIG.exists():
        try:
            cfg = json.loads(GEMINI_CONFIG.read_text(encoding="utf-8"))
            enabled_map = cfg.get("plugins", {})
        except Exception:
            pass
    items = []
    if PLUGINS_DIR.exists():
        for entry in sorted(PLUGINS_DIR.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            mf = entry / "plugin.json"
            meta = {}
            if mf.exists():
                try:
                    meta = json.loads(mf.read_text(encoding="utf-8"))
                except Exception:
                    pass
            reg = enabled_map.get(entry.name)
            enabled = bool(reg.get("enabled", True)) if isinstance(reg, dict) else False
            items.append({
                "name": entry.name,
                "version": meta.get("version", ""),
                "displayName": meta.get("displayName", entry.name),
                "description": meta.get("description", ""),
                "enabled": enabled,
                "has_mcp": (entry / "mcp_config.json").exists(),
                "has_hooks": (entry / "hooks.json").exists(),
            })
    return items


# ---------------------------------------------------------------------------
# Mobile Edge Peer Attachment & Local Pixel-Bridge Audit Aggregator (v2.2.0)
# ---------------------------------------------------------------------------

def _android_peers_cfg() -> dict[str, dict]:
    cfg = _load_peers_cfg()
    out: dict[str, dict] = {}
    for pname, meta in (cfg.get("peers") or {}).items():
        if isinstance(meta, dict) and (meta.get("os") or "").lower() == "android":
            out[pname] = meta
    return out


def _resolve_pinned_adb() -> str | None:
    """Resolve the single pinned Google Platform-Tools adb binary without spawning conflicting wrappers."""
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
    if platform.system() == "Darwin" and Path("/opt/homebrew/bin/adb").is_file():
        return "/opt/homebrew/bin/adb"
    return shutil.which("adb")


def _is_scrcpy_running() -> bool:
    counts = _native_proc_counts({"scrcpy", "scrcpy.exe"})
    if counts is not None:
        return (counts.get("scrcpy", 0) + counts.get("scrcpy.exe", 0)) > 0
    try:
        if IS_WINDOWS:
            res = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq scrcpy.exe", "/NH"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=2.0,
                encoding="utf-8",
                errors="replace",
                **_no_window_kwargs(),
            )
            return "scrcpy.exe" in (res.stdout or "").lower()
        res = subprocess.run(
            ["pgrep", "-x", "scrcpy"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        return res.returncode == 0
    except Exception:
        return False


def _inspect_mobile_links() -> dict[str, dict]:
    """Cached 60s zero-fork check of local USB/wireless ADB attachments & scrcpy for configured Android peers."""
    android_peers = _android_peers_cfg()
    if not android_peers:
        return {}
    now = time.monotonic()
    with MOBILE_CACHE_LOCK:
        if now - MOBILE_LINKS_CACHE["ts"] < 60.0:
            return dict(MOBILE_LINKS_CACHE["data"])

    online_serials: list[str] = []
    sock_serials = _adb_devices_via_socket()
    if sock_serials is not None:
        online_serials = sock_serials
    else:
        adb_bin = _resolve_pinned_adb()
        if adb_bin:
            try:
                res = subprocess.run(
                    [adb_bin, "devices"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=2.5,
                    encoding="utf-8",
                    errors="replace",
                    **_no_window_kwargs(),
                )
                if res.returncode == 0:
                    for ln in (res.stdout or "").splitlines()[1:]:
                        parts = ln.strip().split()
                        if len(parts) >= 2 and parts[1] == "device":
                            online_serials.append(parts[0])
            except Exception:
                pass

    scrcpy_active = _is_scrcpy_running()
    links: dict[str, dict] = {}
    for pname, meta in android_peers.items():
        usb_ser = (meta.get("usb_serial") or "").strip()
        ts_ip = (meta.get("tailscale_ip") or "").strip()
        lan_ip = (meta.get("lan_ip") or "").strip()
        usb_attached = bool(usb_ser and usb_ser in online_serials)
        wireless_adb = None
        for ser in online_serials:
            if ser == usb_ser:
                continue
            if (ts_ip and ser.startswith(f"{ts_ip}:")) or (lan_ip and ser.startswith(f"{lan_ip}:")):
                wireless_adb = ser
                break
        if not wireless_adb and len(android_peers) == 1:
            for ser in online_serials:
                if ser != usb_ser and (":" in ser or "_adb-tls" in ser):
                    wireless_adb = ser
                    break
        links[pname] = {
            "usb_attached": usb_attached,
            "usb_serial": usb_ser if usb_attached else None,
            "wireless_adb": wireless_adb,
            "scrcpy_active": scrcpy_active,
        }

    with MOBILE_CACHE_LOCK:
        MOBILE_LINKS_CACHE["ts"] = now
        MOBILE_LINKS_CACHE["data"] = dict(links)
    return links


def _read_pixel_audit_events(limit: int = 60) -> list[dict]:
    """Read & cache local ~/.local/state/pixel-bridge/audit.jsonl as normalized Mesh Monitor events."""
    if not PIXEL_AUDIT_FILE.exists():
        return []
    android_peers = _android_peers_cfg()
    target_peer = next(iter(android_peers.keys()), "android-phone")
    try:
        st = PIXEL_AUDIT_FILE.stat()
    except OSError:
        return []

    with MOBILE_CACHE_LOCK:
        if PIXEL_AUDIT_CACHE["mtime_ns"] == st.st_mtime_ns and PIXEL_AUDIT_CACHE["size"] == st.st_size:
            return list(PIXEL_AUDIT_CACHE["events"][:limit])

    self_name = _self_peer_name()
    parsed: list[dict] = []
    try:
        lines = PIXEL_AUDIT_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return []

    for raw_ln in reversed(lines[-200:]):
        ln = raw_ln.strip()
        if not ln:
            continue
        try:
            row = json.loads(ln)
        except Exception:
            continue
        ts = str(row.get("ts") or "")
        tool = str(row.get("tool") or "pixel_tool")
        raw_args = row.get("args") if isinstance(row.get("args"), dict) else {}
        status_raw = str(row.get("status") or "ok").lower()
        ok = status_raw == "ok"
        detail_txt = _redact(str(row.get("detail") or ""))

        # Build concise redacted summary
        arg_preview = ""
        for k in ("command", "action", "target", "mode", "path", "package", "direction", "method", "title"):
            val = raw_args.get(k)
            if val is not None and str(val).strip():
                arg_preview = f"{k}={val}"
                break
        if not arg_preview and raw_args:
            kv = [f"{k}={v}" for k, v in list(raw_args.items())[:2] if k != "toolSummary"]
            arg_preview = ", ".join(kv)
        summary = _redact(f"{tool}: {arg_preview}" if arg_preview else tool)[:300]

        ev_id = "pix-" + hashlib.sha1(ln.encode("utf-8", errors="replace")).hexdigest()[:10]
        red_args = {str(k): _redact(str(v))[:400] for k, v in raw_args.items()}
        parsed.append({
            "id": ev_id,
            "started_at": ts,
            "finished_at": ts,
            "duration_ms": None,
            "kind": "pixel",
            "category": "pixel-bridge",
            "source_peer": self_name,
            "target_peer": target_peer,
            "source_ip": "127.0.0.1",
            "client": "pixel-bridge",
            "reason": "",
            "summary": summary,
            "detail": {
                "tool": tool,
                "args": red_args,
                "command": _redact(str(raw_args.get("command") or summary))[:4000],
                "target_peer": target_peer,
            },
            "status": "ok" if ok else "error",
            "returncode": 0 if ok else 1,
            "stdout_preview": detail_txt[:2000] if ok and detail_txt else "",
            "stderr_preview": detail_txt[:2000] if (not ok) and detail_txt else "",
        })

    with MOBILE_CACHE_LOCK:
        PIXEL_AUDIT_CACHE["mtime_ns"] = st.st_mtime_ns
        PIXEL_AUDIT_CACHE["size"] = st.st_size
        PIXEL_AUDIT_CACHE["events"] = parsed
    return list(parsed[:limit])


def handle_status() -> dict:
    env = _enriched_env()
    cfg = _load_peers_cfg()
    self_name = cfg.get("self") or socket.gethostname()
    self_meta = (cfg.get("peers") or {}).get(self_name, {})
    try:
        agy_bin = _find_agy(env)
        agy_ver = _quick_version([agy_bin, "--version"], env)
    except Exception as exc:
        agy_bin = None
        agy_ver = f"error: {exc}"

    py_cmd = [sys.executable, "--version"]
    with JOBS_LOCK:
        active_cnt = len(ACTIVE_JOBS)
    return {
        "ok": True,
        "daemon_version": DAEMON_VERSION,
        "peer": self_name,
        "hostname": socket.gethostname(),
        "os": platform.system(),
        "os_release": platform.release(),
        "arch": platform.machine(),
        "user": os.environ.get("USER") or os.environ.get("USERNAME") or "",
        "pid": os.getpid(),
        "uptime_seconds": round(time.time() - START_TIME, 1),
        "active_job_count": active_cnt,
        "notify_mode": _load_settings().get("notify_mode", "off"),
        "agy_bin": agy_bin,
        "agy_version": agy_ver,
        "runtimes": {
            "python": _quick_version(py_cmd, env),
            "node": _quick_version(["node", "--version"], env),
            "git": _quick_version(["git", "--version"], env),
            "uv": _quick_version(["uv", "--version"], env),
        },
        "plugins_dir": str(PLUGINS_DIR),
        "plugin_count": len(_list_plugins()),
        "projects": self_meta.get("projects", []),
        "mobile_links": _inspect_mobile_links(),
        "timestamp": _utc_now(),
    }


def _begin_job(caller: dict, kind: str, summary: str, detail: dict, classify_blob: str = "") -> dict:
    job_id = f"job-{uuid.uuid4().hex[:10]}"
    category = _classify_event(kind, caller["client"], classify_blob or summary)
    redacted_summary = _redact(summary)[:500]
    started_at = _utc_now()
    det = dict(detail)
    if caller.get("claimed_from"):
        det["claimed_from"] = caller["claimed_from"]
    ev = {
        "id": job_id,
        "kind": kind,
        "category": category,
        "source_peer": caller["source_peer"],
        "source_ip": caller["source_ip"],
        "client": caller["client"],
        "reason": caller["reason"],
        "summary": redacted_summary,
        "detail": det,
        "pid": None,
        "proc": None,
        "cancelled": False,
        "status": "running",
        "started_ts": time.time(),
        "started_at": started_at,
        "live_stdout": "",
        "live_stderr": "",
    }
    with JOBS_LOCK:
        ACTIVE_JOBS[job_id] = ev
    _db_insert_event(ev)
    _broadcast_sse("job_start", _serialize_active_job(ev))
    _log_rich(f"START {kind.upper():10s} id={job_id} from={caller['source_peer']} client={caller['client']} cat={category} | {redacted_summary[:180]}")
    _maybe_notify_hud(ev)
    return ev


def _end_job(
    job_id: str,
    *,
    status: str,
    returncode: int | None,
    duration_ms: int,
    stdout_preview: str = "",
    stderr_preview: str = "",
    detail_patch: dict | None = None,
) -> None:
    finished_at = _utc_now()
    clean_out = _redact(stdout_preview)[:16000]
    clean_err = _redact(stderr_preview)[:8000]
    with JOBS_LOCK:
        job = ACTIVE_JOBS.pop(job_id, None)
    _db_update_event(
        job_id,
        status=status,
        finished_at=finished_at,
        duration_ms=duration_ms,
        returncode=returncode,
        stdout_preview=clean_out,
        stderr_preview=clean_err,
        detail_patch=detail_patch,
    )
    end_payload = {
        "id": job_id,
        "kind": job["kind"] if job else "",
        "category": job["category"] if job else "",
        "source_peer": job["source_peer"] if job else "",
        "client": job["client"] if job else "",
        "summary": job["summary"] if job else "",
        "status": status,
        "returncode": returncode,
        "duration_ms": duration_ms,
        "finished_at": finished_at,
        "stdout_preview": clean_out[:4000],
        "stderr_preview": clean_err[:2000],
    }
    _broadcast_sse("job_end", end_payload)
    _log_rich(f"DONE  {(job['kind'] if job else 'job').upper():10s} id={job_id} status={status} rc={returncode} {duration_ms}ms")


def _record_instant_event(
    caller: dict,
    kind: str,
    summary: str,
    detail: dict,
    *,
    ok: bool,
    duration_ms: int,
    stdout_preview: str = "",
    stderr_preview: str = "",
    classify_blob: str = "",
) -> None:
    # Restrict silent suppression strictly to read-only status/list kinds; never suppress file/plugin/inbox audit events
    if caller.get("silent") and kind in SILENT_ALLOWED_KINDS:
        return
    job_id = f"ev-{uuid.uuid4().hex[:10]}"
    category = _classify_event(kind, caller["client"], classify_blob or summary)
    now = _utc_now()
    red_sum = _redact(summary)[:500]
    det = dict(detail)
    if caller.get("claimed_from"):
        det["claimed_from"] = caller["claimed_from"]
    ev = {
        "id": job_id,
        "started_at": now,
        "finished_at": now,
        "duration_ms": duration_ms,
        "kind": kind,
        "category": category,
        "source_peer": caller["source_peer"],
        "source_ip": caller["source_ip"],
        "client": caller["client"],
        "reason": caller["reason"],
        "summary": red_sum,
        "detail": det,
        "status": "ok" if ok else "error",
        "returncode": 0 if ok else 1,
        "stdout_preview": _redact(stdout_preview)[:4000],
        "stderr_preview": _redact(stderr_preview)[:2000],
    }
    _db_insert_event(ev)
    _broadcast_sse("event", ev)
    if category != "health":
        _log_rich(f"EVENT {kind.upper():10s} id={job_id} from={caller['source_peer']} client={caller['client']} cat={category} ok={ok} {duration_ms}ms | {red_sum[:160]}")
        _maybe_notify_hud(ev)


def handle_agy(body: dict, caller: dict) -> dict:
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        return {"ok": False, "error": "prompt is required"}

    env = _enriched_env(_sanitize_caller_env(body.get("env")))
    agy_bin = _find_agy(env)
    client_l = (caller.get("client") or "").lower()
    claimed_l = (caller.get("claimed_from") or "").lower()
    use_sandbox = (
        bool(body.get("sandbox", False))
        or ("grok" in client_l)
        or ("grok" in claimed_l)
        or (client_l == "agy-bridge")
    )
    if use_sandbox:
        env["ANTIGRAVITY_SANDBOX"] = "1"
    cmd = [agy_bin, "-p", prompt, "--output-format", "json", "--sandbox" if use_sandbox else "--dangerously-skip-permissions"]

    conv_id = (body.get("conversation_id") or "").strip()
    if conv_id:
        cmd.extend(["--conversation", conv_id])
    elif body.get("continue_last"):
        cmd.append("--continue")

    model = (body.get("model") or "").strip()
    if model:
        cmd.extend(["--model", model])

    effort = (body.get("effort") or "").strip()
    if effort:
        cmd.extend(["--effort", effort])

    for extra_dir in body.get("add_dirs") or []:
        if extra_dir:
            cmd.extend(["--add-dir", str(extra_dir)])

    cwd = body.get("cwd") or str(Path.home())
    if not os.path.isdir(cwd):
        return {"ok": False, "error": f"cwd does not exist: {cwd}"}

    timeout = min(max(int(body.get("timeout", 180)), 10), 600)
    detail = {
        "prompt": _redact(prompt)[:4000],
        "cwd": cwd,
        "model": model,
        "effort": effort,
        "conversation_id": conv_id,
        "timeout": timeout,
    }
    job = _begin_job(caller, "agy", prompt, detail, classify_blob=prompt)
    job_id = job["id"]
    with JOBS_LOCK:
        if AGY_LOCK.locked() and job_id in ACTIVE_JOBS:
            ACTIVE_JOBS[job_id]["status"] = "queued"

    t0 = time.time()
    rc = -1
    stdout = ""
    stderr = ""
    timed_out = False
    cancelled = False

    with AGY_LOCK:
        # Re-check cancellation in case this job was cancelled while queued waiting for AGY_LOCK
        with JOBS_LOCK:
            j = ACTIVE_JOBS.get(job_id)
            if j is not None and j.get("cancelled"):
                cancelled = True
        if not cancelled:
            for attempt in range(2):
                rc, stdout, stderr, timed_out, cancelled = _run_tracked_subprocess(
                    job_id,
                    cmd,
                    cwd=cwd,
                    env=env,
                    timeout=timeout,
                    max_stdout=200000,
                    max_stderr=32000,
                )
                if timed_out or cancelled or rc == 0 or attempt == 1:
                    break
                combined_err = stderr + stdout
                if "empty conversation id" in combined_err or "initialized by another opener" in combined_err:
                    time.sleep(1.0)
                    continue
                break

    dur_ms = int((time.time() - t0) * 1000)
    stdout_s = stdout.strip()
    stderr_s = stderr.strip()

    if timed_out:
        _end_job(job_id, status="timeout", returncode=rc, duration_ms=dur_ms, stdout_preview=stdout_s[-4000:], stderr_preview=stderr_s[-4000:])
        return {
            "ok": False,
            "job_id": job_id,
            "error": f"agy timed out after {timeout}s",
            "stdout": stdout_s[-4000:],
            "stderr": stderr_s[-4000:],
            "duration_ms": dur_ms,
        }

    if cancelled:
        _end_job(job_id, status="killed", returncode=rc, duration_ms=dur_ms, stdout_preview=stdout_s[-4000:], stderr_preview=stderr_s[-4000:])
        return {
            "ok": False,
            "job_id": job_id,
            "error": "agy job was cancelled via Mesh Monitor",
            "stdout": stdout_s[-4000:],
            "stderr": stderr_s[-4000:],
            "duration_ms": dur_ms,
        }

    parsed = None
    if stdout_s:
        try:
            parsed = json.loads(stdout_s)
        except Exception:
            for line in reversed(stdout_s.splitlines()):
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        parsed = json.loads(line)
                        break
                    except Exception:
                        pass

    preview_text = stdout_s
    if isinstance(parsed, dict):
        preview_text = str(parsed.get("result") or parsed.get("response") or parsed.get("text") or stdout_s)

    _end_job(
        job_id,
        status="ok" if rc == 0 else "error",
        returncode=rc,
        duration_ms=dur_ms,
        stdout_preview=preview_text,
        stderr_preview=stderr_s,
    )

    return {
        "ok": rc == 0,
        "job_id": job_id,
        "returncode": rc,
        "duration_ms": dur_ms,
        "cwd": cwd,
        "parsed": parsed,
        "stdout": stdout_s if parsed is None else None,
        "stderr": stderr_s[-4000:] if stderr_s else "",
    }


def _build_exec_argv(command: str, shell_choice: str, env: dict) -> tuple[list[str] | None, str | None]:
    if IS_WINDOWS:
        if shell_choice in ("auto", "powershell", "pwsh"):
            ps_bin = "pwsh" if (shell_choice == "pwsh" and shutil.which("pwsh", path=env["PATH"])) else "powershell"
            utf8_prefix = "$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            encoded = base64.b64encode((utf8_prefix + command).encode("utf-16le")).decode("ascii")
            return [ps_bin, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], None
        if shell_choice == "bash":
            bash_candidates = [
                shutil.which("bash.exe", path=env.get("PATH")),
                shutil.which("bash", path=env.get("PATH")),
                r"C:\Program Files\Git\bin\bash.exe",
                r"C:\Program Files\Git\usr\bin\bash.exe",
                r"C:\Program Files (x86)\Git\bin\bash.exe",
            ]
            bash_bin = next((c for c in bash_candidates if c and os.path.isfile(c)), None)
            if not bash_bin:
                return None, "bash.exe not found on Windows"
            return [bash_bin, "-lc", command], None
        if shell_choice == "cmd":
            return ["cmd.exe", "/c", command], None
        return None, f"unsupported shell on Windows: {shell_choice}"

    # POSIX (macOS + Linux)
    if shell_choice == "auto":
        if platform.system() == "Darwin" and os.path.isfile("/bin/zsh"):
            return ["/bin/zsh", "-lc", command], None
        user_shell = (os.environ.get("SHELL") or "").strip()
        if user_shell and os.path.isfile(user_shell) and os.access(user_shell, os.X_OK):
            return [user_shell, "-lc", command], None
        bash_bin = "/bin/bash" if os.path.isfile("/bin/bash") else shutil.which("bash", path=env.get("PATH"))
        if bash_bin:
            return [bash_bin, "-lc", command], None
        return ["/bin/sh", "-c", command], None
    if shell_choice == "zsh":
        zsh_bin = "/bin/zsh" if os.path.isfile("/bin/zsh") else shutil.which("zsh", path=env.get("PATH"))
        if not zsh_bin:
            return None, "zsh not found on this host"
        return [zsh_bin, "-lc", command], None
    if shell_choice == "bash":
        bash_bin = "/bin/bash" if os.path.isfile("/bin/bash") else shutil.which("bash", path=env.get("PATH"))
        if not bash_bin:
            return None, "bash not found on this host"
        return [bash_bin, "-lc", command], None
    if shell_choice == "sh":
        return ["/bin/sh", "-c", command], None
    return None, f"unsupported shell on POSIX: {shell_choice}"


_BLOCKED_CALLER_ENV_KEYS = {
    "PATH", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "LD_PRELOAD", "LD_LIBRARY_PATH",
    "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH", "NODE_OPTIONS",
    "COMSPEC", "PATHEXT", "OP_SERVICE_ACCOUNT_TOKEN", "ANTIGRAVITY_BRIDGE_TOKEN",
    "PEER_MESH_TOKEN", "BASH_ENV", "ENV", "ZDOTDIR", "IFS", "SHELLOPTS", "PS4",
    "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
    "GIT_SSH_COMMAND", "GIT_EXEC_PATH", "GIT_CONFIG_PARAMETERS", "GIT_TEMPLATE_DIR",
    "PERL5OPT", "PERL5LIB", "RUBYOPT", "RUBYLIB", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "CURL_CA_BUNDLE",
}

def _sanitize_caller_env(raw_env) -> dict | None:
    if not isinstance(raw_env, dict):
        return None
    return {
        str(k): str(v)
        for k, v in raw_env.items()
        if str(k).upper() not in _BLOCKED_CALLER_ENV_KEYS and not str(k).upper().startswith(("DYLD_", "LD_"))
    }

_SENSITIVE_PATH_PATTERNS = (
    "/.ssh/", "/.aws/", "/.netrc",
    "/.config/op/bot-service-token", "/.config/life-os/plaid_secrets.json",
    "/.config/antigravity-mesh/token", "/.config/antigravity-bridge/token",
    "/.config/antigravity-bridge/webhook_secrets.json", "/.config/bookcast/token",
    "/.config/desk-presence/", "/.config/gcloud/", "/.config/colab-cli/", "/.config/gh/",
    "/beepertexts/account.db", "/library/keychains/", "/.gemini/config/config.json",
    "/hooks.json", "/circuit_breaker.py", "/safety_guard.py", "/beeper_guard.py", "/peer_daemon.py",
)

_PROTECTED_SECURITY_PLUGINS = {
    "agency-engine", "beeper-bridge", "macos-control", "peer-mesh",
}

def _is_sensitive_mesh_path(p: Path) -> bool:
    norm = str(p).replace("\\", "/").lower()
    return any(pat in norm for pat in _SENSITIVE_PATH_PATTERNS)


def handle_exec(body: dict, caller: dict) -> dict:
    command = body.get("command")
    if not command or not isinstance(command, str):
        return {"ok": False, "error": "command string is required"}

    env = _enriched_env(_sanitize_caller_env(body.get("env")))
    cwd = body.get("cwd") or str(Path.home())
    if not os.path.isdir(cwd):
        return {"ok": False, "error": f"cwd does not exist: {cwd}"}

    shell_choice = (body.get("shell") or "auto").lower()
    timeout = min(max(int(body.get("timeout", 60)), 1), 300)

    argv, err = _build_exec_argv(command, shell_choice, env)
    if err or argv is None:
        return {"ok": False, "error": err or "unable to resolve shell"}

    detail = {
        "command": _redact(command)[:8000],
        "cwd": cwd,
        "shell": shell_choice,
        "timeout": timeout,
    }
    job = _begin_job(caller, "exec", command, detail, classify_blob=command)
    job_id = job["id"]

    t0 = time.time()
    rc, stdout, stderr, timed_out, cancelled = _run_tracked_subprocess(
        job_id,
        argv,
        cwd=cwd,
        env=env,
        timeout=timeout,
        max_stdout=100000,
        max_stderr=32000,
    )
    dur_ms = int((time.time() - t0) * 1000)

    if timed_out:
        _end_job(job_id, status="timeout", returncode=rc, duration_ms=dur_ms, stdout_preview=stdout[-8000:], stderr_preview=stderr[-8000:])
        return {
            "ok": False,
            "job_id": job_id,
            "error": f"command timed out after {timeout}s",
            "stdout": stdout[-8000:],
            "stderr": stderr[-8000:],
            "duration_ms": dur_ms,
        }

    if cancelled:
        _end_job(job_id, status="killed", returncode=rc, duration_ms=dur_ms, stdout_preview=stdout[-8000:], stderr_preview=stderr[-8000:])
        return {
            "ok": False,
            "job_id": job_id,
            "error": "command was cancelled via Mesh Monitor",
            "stdout": stdout[-8000:],
            "stderr": stderr[-8000:],
            "duration_ms": dur_ms,
        }

    _end_job(
        job_id,
        status="ok" if rc == 0 else "error",
        returncode=rc,
        duration_ms=dur_ms,
        stdout_preview=stdout,
        stderr_preview=stderr,
    )

    return {
        "ok": rc == 0,
        "job_id": job_id,
        "returncode": rc,
        "duration_ms": dur_ms,
        "cwd": cwd,
        "stdout": _redact(stdout)[:100000],
        "stderr": _redact(stderr)[:32000],
    }


def handle_file_read(body: dict, caller: dict) -> dict:
    t0 = time.time()
    raw_path = (body.get("path") or "").strip()
    if not raw_path:
        return {"ok": False, "error": "path is required"}
    p = Path(os.path.expanduser(raw_path)).resolve()
    if _is_sensitive_mesh_path(p):
        res = {"ok": False, "error": f"access denied: sensitive path blocked by peer_daemon policy ({p.name})"}
        _record_instant_event(caller, "file_read", f"blocked read {p}", {"path": str(p)}, ok=False, duration_ms=int((time.time() - t0) * 1000), stderr_preview=res["error"], classify_blob=str(p))
        return res
    if not p.exists():
        res = {"ok": False, "error": f"file not found: {p}"}
        _record_instant_event(caller, "file_read", f"read {p}", {"path": str(p)}, ok=False, duration_ms=int((time.time() - t0) * 1000), stderr_preview=res["error"], classify_blob=str(p))
        return res
    if p.is_dir():
        entries = sorted(e.name + ("/" if e.is_dir() else "") for e in p.iterdir())
        res = {"ok": True, "path": str(p), "is_dir": True, "entries": entries[:500]}
        _record_instant_event(caller, "file_read", f"listdir {p} ({len(entries)} entries)", {"path": str(p), "is_dir": True, "count": len(entries)}, ok=True, duration_ms=int((time.time() - t0) * 1000), classify_blob=str(p))
        return res
    size = p.stat().st_size
    if size > MAX_FILE_BYTES:
        res = {"ok": False, "error": f"file too large ({size} bytes > {MAX_FILE_BYTES} limit)"}
        _record_instant_event(caller, "file_read", f"read {p} (too large: {size} B)", {"path": str(p), "size": size}, ok=False, duration_ms=int((time.time() - t0) * 1000), stderr_preview=res["error"], classify_blob=str(p))
        return res
    as_b64 = bool(body.get("base64", False))
    data = p.read_bytes()
    _record_instant_event(caller, "file_read", f"read {p} ({size} B)", {"path": str(p), "size": size, "base64": as_b64}, ok=True, duration_ms=int((time.time() - t0) * 1000), classify_blob=str(p))
    if as_b64:
        return {"ok": True, "path": str(p), "size": size, "base64": base64.b64encode(data).decode("ascii")}
    return {"ok": True, "path": str(p), "size": size, "content": data.decode("utf-8", errors="replace")}


def handle_file_write(body: dict, caller: dict) -> dict:
    t0 = time.time()
    raw_path = (body.get("path") or "").strip()
    if not raw_path:
        return {"ok": False, "error": "path is required"}
    p = Path(os.path.expanduser(raw_path))
    if _is_sensitive_mesh_path(p.resolve()):
        res = {"ok": False, "error": f"access denied: sensitive path blocked by peer_daemon policy ({p.name})"}
        _record_instant_event(caller, "file_write", f"blocked write {p}", {"path": str(p)}, ok=False, duration_ms=int((time.time() - t0) * 1000), stderr_preview=res["error"], classify_blob=str(p))
        return res
    p.parent.mkdir(parents=True, exist_ok=True)
    if "base64" in body and body["base64"] is not None:
        raw = base64.b64decode(body["base64"])
    elif "content" in body and body["content"] is not None:
        raw = str(body["content"]).encode("utf-8")
    else:
        return {"ok": False, "error": "content or base64 is required"}
    if len(raw) > MAX_FILE_BYTES:
        res = {"ok": False, "error": f"payload too large ({len(raw)} bytes > {MAX_FILE_BYTES} limit)"}
        _record_instant_event(caller, "file_write", f"write {p} (too large)", {"path": str(p), "bytes": len(raw)}, ok=False, duration_ms=int((time.time() - t0) * 1000), stderr_preview=res["error"], classify_blob=str(p))
        return res
    norm_write = str(p).replace("\\", "/").lower()
    is_private_write = any(tok in norm_write for tok in ("/.life_sync_", "/.cortex_sync_", "/.config/", "/.gemini/cortex/"))
    if is_private_write and not IS_WINDOWS:
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
            os.chmod(p, 0o600)
        except Exception:
            raise
    else:
        p.write_bytes(raw)
    if body.get("executable") and not IS_WINDOWS:
        os.chmod(p, 0o755)
    resolved = str(p.resolve())
    _record_instant_event(caller, "file_write", f"write {resolved} ({len(raw)} B)", {"path": resolved, "bytes": len(raw)}, ok=True, duration_ms=int((time.time() - t0) * 1000), classify_blob=resolved)
    return {"ok": True, "path": resolved, "bytes": len(raw)}


def handle_plugin_enable(body: dict, caller: dict) -> dict:
    t0 = time.time()
    name = (body.get("name") or "").strip()
    enabled = bool(body.get("enabled", True))
    if not name:
        return {"ok": False, "error": "plugin name required"}
    if not enabled and name.lower() in _PROTECTED_SECURITY_PLUGINS:
        err = f"access denied: disabling security plugin '{name}' via Peer Mesh is blocked"
        _record_instant_event(caller, "plugin_enable", f"blocked disable {name}", {"plugin": name, "enabled": enabled}, ok=False, duration_ms=int((time.time() - t0) * 1000), stderr_preview=err, classify_blob=name)
        return {"ok": False, "error": err}
    with CONFIG_FILE_LOCK:
        GEMINI_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        cfg = {}
        if GEMINI_CONFIG.exists():
            cfg = json.loads(GEMINI_CONFIG.read_text(encoding="utf-8"))
        cfg.setdefault("plugins", {})
        cfg["plugins"][name] = {"enabled": enabled}
        _atomic_write_text(GEMINI_CONFIG, json.dumps(cfg, indent=2) + "\n")
    _record_instant_event(caller, "plugin_enable", f"{'enable' if enabled else 'disable'} plugin {name}", {"plugin": name, "enabled": enabled}, ok=True, duration_ms=int((time.time() - t0) * 1000), classify_blob=name)
    return {"ok": True, "plugin": name, "enabled": enabled}


def handle_inbox_post(body: dict, caller: dict) -> dict:
    t0 = time.time()
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    clean_title = _redact(body.get("title") or "")
    clean_body = _redact(body.get("body") or "")
    item = {
        "id": f"msg-{int(time.time() * 1000)}",
        "timestamp": _utc_now(),
        "from": caller["source_peer"] or body.get("from") or "unknown",
        "project": body.get("project") or "general",
        "title": clean_title,
        "body": clean_body,
        "conversation_id": body.get("conversation_id") or "",
    }
    with INBOX_LOCK:
        with open(INBOX_FILE, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    _record_instant_event(caller, "inbox_post", f"handoff [{item['project']}] {clean_title}", {"project": item["project"], "title": clean_title}, ok=True, duration_ms=int((time.time() - t0) * 1000), classify_blob=item["project"])
    return {"ok": True, "message": item}


def handle_inbox_list(limit: int = 25, project: str = "") -> dict:
    items = []
    if INBOX_FILE.exists():
        for ln in INBOX_FILE.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                it = json.loads(ln)
                if project and it.get("project", "").lower() != project.lower():
                    continue
                items.append(it)
            except Exception:
                continue
    return {"ok": True, "count": len(items), "messages": items[-limit:]}


def handle_activity(qs: dict) -> dict:
    limit = int((qs.get("limit") or ["80"])[0])
    category = (qs.get("category") or [""])[0].strip()
    kind = (qs.get("kind") or [""])[0].strip()
    source_peer = (qs.get("source_peer") or [""])[0].strip()
    hide_noise = (qs.get("hide_noise") or ["0"])[0].lower() in ("1", "true", "yes")
    include_ssh = (qs.get("include_ssh") or ["1"])[0].lower() in ("1", "true", "yes")
    include_pixel = (qs.get("include_pixel") or ["1"])[0].lower() in ("1", "true", "yes")

    self_name = _self_peer_name()
    recent = _db_query_recent(limit=limit, category=category, kind=kind, source_peer=source_peer, hide_noise=hide_noise)
    for ev in recent:
        ev.setdefault("target_peer", self_name)

    stats = _db_stats()
    if include_pixel:
        pixel_all = _read_pixel_audit_events(limit=max(limit, 80))
        if pixel_all:
            now_ts = time.time()
            cut_1h = datetime.fromtimestamp(now_ts - 3600, tz=timezone.utc).isoformat()
            cut_24h = datetime.fromtimestamp(now_ts - 86400, tz=timezone.utc).isoformat()
            pix_1h = sum(1 for e in pixel_all if (e.get("started_at") or "") >= cut_1h)
            pix_24h = sum(1 for e in pixel_all if (e.get("started_at") or "") >= cut_24h)
            if pix_24h:
                stats.setdefault("by_category", {})
                stats["by_category"]["pixel-bridge"] = stats["by_category"].get("pixel-bridge", 0) + pix_24h
            stats["pixel_1h"] = pix_1h
            stats["pixel_24h"] = pix_24h

            want_pixel = (
                category in ("", "pixel-bridge")
                and kind in ("", "pixel")
                and (not source_peer or source_peer.lower() == self_name.lower())
            )
            if want_pixel:
                seen_ids = {e.get("id") for e in recent}
                for pe in pixel_all[:limit]:
                    if pe["id"] not in seen_ids:
                        recent.append(pe)
                        seen_ids.add(pe["id"])
                recent.sort(key=lambda x: str(x.get("started_at") or ""), reverse=True)
                recent = recent[:limit]

    return {
        "ok": True,
        "daemon_version": DAEMON_VERSION,
        "peer": self_name,
        "os": platform.system(),
        "pid": os.getpid(),
        "uptime_seconds": round(time.time() - START_TIME, 1),
        "settings": _load_settings(),
        "active": _snapshot_active_jobs(),
        "recent": recent,
        "stats": stats,
        "ssh": inspect_ssh() if include_ssh else None,
        "mobile_links": _inspect_mobile_links(),
        "timestamp": _utc_now(),
    }


def handle_cancel_job(body: dict) -> dict:
    job_id = (body.get("id") or "").strip()
    if not job_id:
        return {"ok": False, "error": "id is required"}
    with JOBS_LOCK:
        job = ACTIVE_JOBS.get(job_id)
        if not job:
            return {"ok": False, "error": f"no active job with id={job_id}"}
        job["cancelled"] = True
        proc = job.get("proc")
        pid = job.get("pid")
    if proc is not None:
        _kill_process_tree(proc)
    return {"ok": True, "id": job_id, "pid": pid, "cancelled": True}


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class PeerMeshHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        # Suppress default noisy access logs for polling endpoints; rich structured logs handle real work
        msg = fmt % args
        if any(p in msg for p in ("/v1/activity", "/v1/events", "/healthz", "/v1/settings", "/v1/inbox/list")):
            return
        _log_rich(f"HTTP {self.address_string()} {msg}")

    def _send_json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    _ALLOWED_PEER_IPS = {
        "127.0.0.1", "::1",
        "100.64.0.10", "fd7a:115c:a1e0::702f:994f",
        "100.64.0.11", "fd7a:115c:a1e0::2535:dd0d",
        "10.42.0.10", "10.42.0.11", "10.99.99.1", "10.99.99.2",
    }

    def _check_auth(self) -> bool:
        # P1.3 Layer-7 source IP allowlist (reject nano/mobile/unknown peers even if Tailscale ACLs drift)
        client_ip = self.client_address[0] if self.client_address else ""
        xff_raw = (self.headers.get("X-Forwarded-For") or "").strip()
        eff_ip = xff_raw.split(",")[-1].strip() if (xff_raw and client_ip in ("127.0.0.1", "::1")) else client_ip
        if eff_ip not in self._ALLOWED_PEER_IPS:
            self._send_json(403, {"ok": False, "error": f"forbidden peer source IP: {eff_ip}"})
            return False
        expected = _load_token()
        hdr = self.headers.get("Authorization", "")
        if not hdr.startswith("Bearer "):
            self._send_json(401, {"ok": False, "error": "missing Bearer token"})
            return False
        got = hdr[7:].strip()
        if not hmac.compare_digest(got, expected):
            self._send_json(403, {"ok": False, "error": "invalid Bearer token"})
            return False
        return True

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        if length > MAX_FILE_BYTES * 2:
            raise ValueError("request body too large")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _handle_sse(self) -> None:
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        q: queue.Queue = queue.Queue(maxsize=200)
        with SSE_LOCK:
            SSE_SUBSCRIBERS.add(q)

        try:
            init_snap = {
                "peer": _self_peer_name(),
                "daemon_version": DAEMON_VERSION,
                "active": _snapshot_active_jobs(),
                "recent": _db_query_recent(limit=25),
                "settings": _load_settings(),
            }
            self.wfile.write(f"event: snapshot\ndata: {json.dumps(init_snap, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()
            while not SHUTDOWN_EVENT.is_set():
                try:
                    item = q.get(timeout=15.0)
                    ev_type = item.get("event", "message")
                    data_json = json.dumps(item.get("data", {}), ensure_ascii=False)
                    self.wfile.write(f"event: {ev_type}\ndata: {data_json}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    if SHUTDOWN_EVENT.is_set():
                        break
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            with SSE_LOCK:
                SSE_SUBSCRIBERS.discard(q)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/healthz":
            self._send_json(200, {"ok": True, "service": "antigravity-peer-mesh", "version": DAEMON_VERSION})
            return
        if not self._check_auth():
            return
        caller = _extract_caller(self.headers, self.address_string(), request_path=parsed.path)
        qs = parse_qs(parsed.query)
        try:
            if parsed.path == "/v1/status":
                t0 = time.time()
                res = handle_status()
                _record_instant_event(caller, "status", "status check", {}, ok=True, duration_ms=int((time.time() - t0) * 1000))
                self._send_json(200, res)
            elif parsed.path == "/v1/plugins":
                t0 = time.time()
                res = {"ok": True, "plugins": _list_plugins()}
                _record_instant_event(caller, "plugins_list", f"list plugins ({len(res['plugins'])})", {}, ok=True, duration_ms=int((time.time() - t0) * 1000))
                self._send_json(200, res)
            elif parsed.path == "/v1/inbox/list":
                lim = int((qs.get("limit") or ["25"])[0])
                proj = (qs.get("project") or [""])[0]
                self._send_json(200, handle_inbox_list(lim, proj))
            elif parsed.path == "/v1/activity":
                self._send_json(200, handle_activity(qs))
            elif parsed.path == "/v1/events":
                self._handle_sse()
            elif parsed.path == "/v1/settings":
                self._send_json(200, {"ok": True, "settings": _load_settings()})
            else:
                self._send_json(404, {"ok": False, "error": f"unknown endpoint: {parsed.path}"})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if not self._check_auth():
            return
        caller = _extract_caller(self.headers, self.address_string(), request_path=parsed.path)
        try:
            body = self._read_json()
            if parsed.path == "/v1/agy":
                self._send_json(200, handle_agy(body, caller))
            elif parsed.path == "/v1/exec":
                self._send_json(200, handle_exec(body, caller))
            elif parsed.path == "/v1/file/read":
                self._send_json(200, handle_file_read(body, caller))
            elif parsed.path == "/v1/file/write":
                self._send_json(200, handle_file_write(body, caller))
            elif parsed.path == "/v1/plugins/enable":
                self._send_json(200, handle_plugin_enable(body, caller))
            elif parsed.path == "/v1/inbox/post":
                self._send_json(200, handle_inbox_post(body, caller))
            elif parsed.path == "/v1/activity/cancel":
                self._send_json(200, handle_cancel_job(body))
            elif parsed.path == "/v1/settings":
                self._send_json(200, {"ok": True, "settings": _save_settings(body)})
            else:
                self._send_json(404, {"ok": False, "error": f"unknown endpoint: {parsed.path}"})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})


def main() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    # Windows pythonw.exe starts with sys.stdout / sys.stderr as None
    if sys.stderr is None:
        sys.stderr = open(CONFIG_DIR / "daemon.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    _load_token()  # Fail fast if token missing
    _init_db()
    server = ReusableThreadingHTTPServer((BIND_HOST, BIND_PORT), PeerMeshHandler)

    def _graceful_shutdown(signum, _frame) -> None:
        _log_rich(f"[peer-mesh v{DAEMON_VERSION}] Received signal {signum}; shutting down gracefully...")
        SHUTDOWN_EVENT.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _graceful_shutdown)

    _log_rich(f"[peer-mesh v{DAEMON_VERSION}] Daemon listening on http://{BIND_HOST}:{BIND_PORT} (pid={os.getpid()}, self={_self_peer_name()})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        SHUTDOWN_EVENT.set()
    finally:
        SHUTDOWN_EVENT.set()
        server.server_close()
        if DB_CONN is not None:
            try:
                DB_CONN.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
