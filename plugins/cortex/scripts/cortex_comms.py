#!/usr/bin/env python3
"""
Cortex 2.7 Unified Comms Module (`cortex_comms.py`).
Pure Python 3.9+ stdlib — zero Node.js or third-party dependencies.

Unifies:
  1. Messages Mesh (16 tools + SEP-1865 OLED 3-pane Messages Hub UI):
     3-tier ladder: local messagesd (:18793) -> Tailscale peer (:8447) -> local SQLite FTS5 (?mode=ro).
  2. Fastmail JMAP (7 tools, RFC 8620/8621):
     Pure urllib.request JMAP client with local owner-only token cache (~/.config/fastmail-bridge/jmap_token),
     1Password CLI (`op://Bot/Fastmail/jmap_token`) fallback, 429 cooldown, and automatic 401 refresh.
  3. Unified Cross-Channel Comms Search (`cortex_comms_search` + `recall_comms` for `cortex_recall`):
     Searches SMS/MMS/RCS (`messages.db` + `messagesd`), Fastmail (`life_os.db` + live JMAP),
     and Gmail (`life_os.db` + read-only `gmail` CLI) in parallel with strict <2.5s timeout bounds
     and graceful offline degradation.

Preserves ALL runtime config/data paths untouched:
  - ~/.config/messages-mesh/config.json
  - ~/.local/share/messages-mesh/messages.db (macOS/Win platform equivalents)
  - ~/.config/fastmail-bridge/jmap_token
  - op://Bot/Fastmail/jmap_token
"""
from __future__ import annotations

import base64
import concurrent.futures
import html as html_mod
import json
import mimetypes
import os
import platform
import re
import shutil
import sqlite3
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
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_engine

IS_WIN = sys.platform == "win32"
NO_WIN = 0x08000000 if IS_WIN else 0

MESSAGES_APP_URI = "ui://cortex/messages.html"
LEGACY_MESSAGES_APP_URI = "ui://messages-mesh/app.html"
MESSAGES_UI_HTML_PATH = Path(
    os.environ.get("CORTEX_MESSAGES_UI_HTML", str(SCRIPT_DIR / "messages_hub_ui.html"))
)

DEFAULT_FASTMAIL_SESSION_URL = "https://api.fastmail.com/jmap/session"
FETCH_TIMEOUT_SEC = 20.0
OP_TIMEOUT_SEC = 15.0
DEFAULT_LIVE_SEARCH_TIMEOUT_SEC = 2.2
RECALL_LIVE_SEARCH_TIMEOUT_SEC = 1.8

_FM_LOCK = threading.Lock()
_FM_STATE: Dict[str, Any] = {
    "explicit_token_override": "",
    "cached_token": "",
    "cached_session": None,
    "op_cooldown_until": 0.0,
    "last_op_error": "",
}


def reset_fastmail_cache() -> None:
    """Reset in-memory Fastmail token/session/cooldown state (primarily for isolated tests)."""
    with _FM_LOCK:
        _FM_STATE["explicit_token_override"] = ""
        _FM_STATE["cached_token"] = ""
        _FM_STATE["cached_session"] = None
        _FM_STATE["op_cooldown_until"] = 0.0
        _FM_STATE["last_op_error"] = ""


def _bot_vault_id() -> str:
    return ((os.environ.get("OP_BOT_VAULT_ID") or "").strip()) or "Bot"


def _fastmail_session_url() -> str:
    return (os.environ.get("FASTMAIL_SESSION_URL") or DEFAULT_FASTMAIL_SESSION_URL).strip()


def _fastmail_local_token_file() -> Path:
    override = os.environ.get("FASTMAIL_TOKEN_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "fastmail-bridge" / "jmap_token"


def _op_token_file() -> Path:
    return Path.home() / ".config" / "op" / "bot-service-token"


def _life_os_db_path(cortex_dir: Path) -> Path:
    override = os.environ.get("LIFE_OS_DB", "").strip()
    if override:
        return Path(override).expanduser()
    return cortex_dir / "life_os.db"


def _resolve_gmail_bin() -> str:
    override = os.environ.get("GMAIL_CLI_BIN", "").strip()
    if override:
        if override.lower() in ("none", "off", "false", "disabled"):
            return ""
        p = Path(override).expanduser()
        return str(p) if p.is_file() else ""
    found = shutil.which("gmail")
    if found:
        return found
    plugin_bin = Path.home() / ".gemini" / "antigravity" / "plugin_bin" / "gmail" / ("gmail.exe" if IS_WIN else "gmail")
    if plugin_bin.is_file():
        return str(plugin_bin)
    return ""


def _allow_host_comms_defaults(cortex_dir: Path) -> bool:
    """Prevent isolated tempdir/CORTEX_NO_SYNC tests from touching host comms DBs or live endpoints."""
    if os.environ.get("CORTEX_COMMS_ALLOW_LIVE", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    if os.environ.get("CORTEX_NO_SYNC", "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    try:
        canonical = (Path.home() / ".gemini" / "cortex").resolve()
        return cortex_dir.resolve() == canonical
    except Exception:
        return False


def load_messages_hub_html() -> str:
    path = Path(os.environ.get("CORTEX_MESSAGES_UI_HTML", str(MESSAGES_UI_HTML_PATH)))
    if path.is_file():
        return path.read_text(encoding="utf-8", errors="replace")
    return "<!doctype html><html><body style='background:#000;color:#fff'>Messages Hub UI missing</body></html>"


# ===========================================================================
# 1. MESSAGES MESH (16 Tools — 3-Tier Zero-Downtime Ladder)
# ===========================================================================

def _default_messages_data_dir() -> Path:
    env = os.environ.get("MESSAGES_MESH_DATA_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    sys_name = platform.system().lower()
    home = Path.home()
    if sys_name.startswith("win"):
        la = os.environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        return Path(la) / "messages-mesh"
    if sys_name == "darwin":
        return home / "Library" / "Application Support" / "messages-mesh"
    if Path("/mnt/data").is_dir():
        return Path("/mnt/data/messages")
    return home / ".local" / "share" / "messages-mesh"


def load_messages_config() -> Dict[str, Any]:
    cfg_path = Path(
        os.environ.get("MESSAGES_MESH_CONFIG") or (Path.home() / ".config" / "messages-mesh" / "config.json")
    ).expanduser()
    cfg: Dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    tok = os.environ.get("MESSAGES_MESH_TOKEN", "").strip()
    if not tok:
        tf = Path(cfg.get("token_file") or (Path.home() / ".config" / "antigravity-mesh" / "token")).expanduser()
        if tf.is_file():
            try:
                tok = tf.read_text(encoding="utf-8").strip()
            except Exception:
                tok = ""
    cfg["_token"] = tok
    listen = str(cfg.get("listen_addr") or "127.0.0.1:18793").strip()
    if not listen.startswith("http"):
        listen = "http://" + listen
    cfg["_local_url"] = listen.rstrip("/")
    data_dir = Path(os.environ.get("MESSAGES_MESH_DATA_DIR") or cfg.get("data_dir") or _default_messages_data_dir()).expanduser()
    cfg["_db_path"] = data_dir / "messages.db"
    cfg["_media_dir"] = data_dir / "media"
    return cfg


def _messages_candidate_urls(cfg: Dict[str, Any], local_only: bool = False) -> List[Tuple[str, bool]]:
    urls: List[Tuple[str, bool]] = [(cfg["_local_url"], True)]
    if local_only:
        return urls
    peers = cfg.get("peers") or []
    sorted_peers = sorted(peers, key=lambda p: int(p.get("priority") or 99))
    node = str(cfg.get("node_name") or "").lower()
    for p in sorted_peers:
        u = str(p.get("url") or "").rstrip("/")
        if u and str(p.get("name") or "").lower() != node:
            urls.append((u, False))
    return urls


# Peers that did not answer a read are skipped for a while: each costs its full timeout, on every call.
_PEER_RETRY_AFTER_S = 30.0
_peer_down_until: Dict[str, float] = {}
_MAYBE_DONE = "The request may already have gone through: check the thread before trying again."


def _messages_http_json(
    cfg: Dict[str, Any],
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
    timeout: float = 12.0,
    local_timeout: float = 2.5,
    local_only: bool = False,
    once: bool = False,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Try the local daemon, then each peer.

    once=True is for requests that must not run twice (sending a text): the next node is tried only
    when this one certainly did not take the request, never after a timeout waiting for its answer.
    """
    last_err = ""
    raw = json.dumps(body).encode("utf-8") if body is not None else None
    ctx: Optional[ssl.SSLContext] = None
    for base, is_local in _messages_candidate_urls(cfg, local_only=local_only):
        url = base + path
        if method == "GET" and _peer_down_until.get(base, 0.0) > time.monotonic():
            last_err = last_err or f"{url} -> skipped (did not answer a moment ago)"
            continue
        if ctx is None and url.startswith("https"):
            ctx = ssl.create_default_context()
        headers = {"Accept": "application/json"}
        if cfg.get("_token"):
            headers["Authorization"] = f"Bearer {cfg['_token']}"
        if raw is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=raw, headers=headers, method=method)
        try:
            with urllib.request.urlopen(
                req,
                timeout=local_timeout if is_local and not once else timeout,
                context=ctx if url.startswith("https") else None,
            ) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                return data, ""
        except urllib.error.HTTPError as he:
            try:
                err_body = json.loads(he.read().decode("utf-8", errors="replace"))
                if isinstance(err_body, dict) and err_body.get("error"):
                    return err_body, str(err_body["error"])
            except Exception:
                pass
            finally:
                try:
                    he.close()
                except Exception:
                    pass
            last_err = f"{url} -> HTTP {he.code}"
            if once and he.code not in (404, 405, 502, 503):
                return None, f"{last_err}. {_MAYBE_DONE}"
        except Exception as exc:
            last_err = f"{url} -> {cortex_engine.redact_secrets(str(exc))}"
            # urllib raises URLError when it could not connect or hand the request over; anything
            # else happened after that, while waiting for the answer.
            if once and not isinstance(exc, urllib.error.URLError):
                return None, f"{last_err}. {_MAYBE_DONE}"
            if not is_local:
                _peer_down_until[base] = time.monotonic() + _PEER_RETRY_AFTER_S
    return None, last_err


def _open_ro_sqlite(db_path: Path, timeout: float = 5.0) -> Optional[sqlite3.Connection]:
    if not db_path.is_file():
        return None
    shm = Path(str(db_path) + "-shm")
    mode = "mode=ro" if shm.exists() else "mode=ro&immutable=1"
    uri = f"file:{db_path.resolve().as_posix()}?{mode}"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=timeout)
        conn.row_factory = sqlite3.Row
        return conn
    except Exception:
        return None


def _messages_sqlite_search(
    conn: sqlite3.Connection,
    query: str,
    *,
    thread_key: str = "",
    protocol: str = "",
    limit: int = 25,
) -> List[Dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []
    limit = max(1, min(limit, 100))

    extra_where: List[str] = ["m.is_deleted = 0"]
    extra_params: List[Any] = []
    if thread_key:
        extra_where.append("m.thread_key = ?")
        extra_params.append(thread_key)
    if protocol:
        extra_where.append("lower(m.protocol) = lower(?)")
        extra_params.append(protocol)
    extra_sql = " AND ".join(extra_where)

    has_fts = bool(
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages_fts'").fetchone()
    )
    if has_fts:
        # Try strict prefix-AND first (matching messages_mcp.py), then smart FTS fallback
        toks = [tok.replace('"', "").strip() for tok in q.split() if tok.replace('"', "").strip()]
        fts_candidates: List[str] = []
        if toks:
            fts_candidates.append(" AND ".join(f'"{tok}"*' for tok in toks[:8]))
        for fq in cortex_engine.build_smart_fts_queries(q):
            if fq and fq not in fts_candidates:
                fts_candidates.append(fq)

        for fts_q in fts_candidates:
            try:
                rows = conn.execute(
                    f"""
                    SELECT m.*, coalesce(t.display_name, '') AS thread_name
                    FROM messages_fts f
                    JOIN messages m ON f.msg_id = m.id
                    LEFT JOIN threads t ON m.thread_key = t.thread_key
                    WHERE messages_fts MATCH ? AND {extra_sql}
                    ORDER BY m.ts_ms DESC LIMIT ?
                    """,
                    [fts_q] + extra_params + [limit],
                ).fetchall()
                if rows:
                    return [dict(r) for r in rows]
            except sqlite3.OperationalError:
                continue

    # Fallback LIKE search when FTS table absent or punctuation-heavy query didn't match FTS tokens
    like = f"%{q}%"
    try:
        rows = conn.execute(
            f"""
            SELECT m.*, coalesce(t.display_name, '') AS thread_name
            FROM messages m
            LEFT JOIN threads t ON m.thread_key = t.thread_key
            WHERE {extra_sql}
              AND (m.body LIKE ? OR m.sender_name LIKE ? OR m.sender_e164 LIKE ? OR coalesce(t.display_name, '') LIKE ?)
            ORDER BY m.ts_ms DESC LIMIT ?
            """,
            extra_params + [like, like, like, like, limit],
        ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []


def _messages_offline_query(cfg: Dict[str, Any], name: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    conn = _open_ro_sqlite(cfg["_db_path"])
    if conn is None:
        return None
    try:
        if name == "messages_list_threads":
            bucket = str(args.get("bucket") or "people")
            limit = max(1, min(int(args.get("limit") or 40), 200))
            where = ["1=1"]
            params: List[Any] = []
            if bucket in ("people", "codes_bots", "archived"):
                where.append("bucket = ?")
                params.append(bucket)
            elif bucket == "drafts":
                where.append("trim(draft_text) != ''")
            if args.get("unread_only"):
                where.append("unread_count > 0")
            if args.get("protocol"):
                where.append("protocol_hint = ?")
                params.append(str(args["protocol"]))
            if args.get("query"):
                like = f"%{str(args['query']).strip()}%"
                where.append("(display_name LIKE ? OR last_preview LIKE ? OR participants_json LIKE ?)")
                params.extend([like, like, like])
            params.append(limit)
            rows = conn.execute(
                f"SELECT * FROM threads WHERE {' AND '.join(where)} ORDER BY pinned DESC, last_msg_ts_ms DESC LIMIT ?",
                params,
            ).fetchall()
            return {"ok": True, "offline_fallback": True, "count": len(rows), "threads": [dict(r) for r in rows]}

        if name == "messages_get_thread":
            tk = str(args.get("thread_key") or "")
            row = conn.execute("SELECT * FROM threads WHERE thread_key = ? OR gm_conv_id = ? LIMIT 1", (tk, tk)).fetchone()
            if not row:
                return {"ok": False, "error": "thread_not_found"}
            return {"ok": True, "offline_fallback": True, "thread": dict(row)}

        if name == "messages_list_messages":
            tk = str(args.get("thread_key") or "")
            limit = max(1, min(int(args.get("limit") or 30), 200))
            before_ts = int(args.get("before_ts_ms") or 0)
            if before_ts > 0:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE thread_key = ? AND is_deleted = 0 AND ts_ms < ? ORDER BY ts_ms DESC LIMIT ?",
                    (tk, before_ts, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE thread_key = ? AND is_deleted = 0 ORDER BY ts_ms DESC LIMIT ?",
                    (tk, limit),
                ).fetchall()
            trow = conn.execute("SELECT * FROM threads WHERE thread_key = ? LIMIT 1", (tk,)).fetchone()
            items = [dict(r) for r in reversed(rows)]
            res: Dict[str, Any] = {"ok": True, "offline_fallback": True, "count": len(items), "messages": items}
            if trow:
                td = dict(trow)
                try:
                    td["participants"] = json.loads(td.get("participants_json") or "[]")
                except Exception:
                    td["participants"] = []
                res["thread"] = td
            return res

        if name == "messages_search":
            q = str(args.get("query") or "").strip()
            limit = max(1, min(int(args.get("limit") or 25), 100))
            items = _messages_sqlite_search(
                conn,
                q,
                thread_key=str(args.get("thread_key") or "").strip(),
                protocol=str(args.get("protocol") or "").strip(),
                limit=limit,
            )
            return {"ok": True, "offline_fallback": True, "count": len(items), "messages": items}

        if name == "messages_search_contacts":
            q = str(args.get("query") or "").strip()
            limit = max(1, min(int(args.get("limit") or 25), 100))
            like = f"%{q}%"
            rows = conn.execute(
                """
                SELECT thread_key, display_name, participants_json, protocol_hint, last_msg_ts_ms
                FROM threads
                WHERE display_name LIKE ? OR participants_json LIKE ? OR thread_key LIKE ?
                ORDER BY last_msg_ts_ms DESC LIMIT ?
                """,
                (like, like, like, limit),
            ).fetchall()
            return {"ok": True, "offline_fallback": True, "count": len(rows), "contacts": [dict(r) for r in rows]}

        if name == "messages_get_otp":
            sender = str(args.get("sender") or "").strip()
            max_age_s = int(args.get("max_age_s") or 900)  # same default as the daemon
            where = ["is_otp = 1", "is_deleted = 0"]
            params = []
            if sender:
                like = f"%{sender}%"
                where.append("(sender_name LIKE ? OR sender_e164 LIKE ? OR body LIKE ?)")
                params.extend([like, like, like])
            if max_age_s > 0:
                cutoff_ms = int((time.time() - max_age_s) * 1000)
                where.append("ts_ms >= ?")
                params.append(cutoff_ms)
            row = conn.execute(
                f"SELECT * FROM messages WHERE {' AND '.join(where)} ORDER BY ts_ms DESC LIMIT 1",
                params,
            ).fetchone()
            if not row:
                return {"ok": True, "offline_fallback": True, "found": False}
            d = dict(row)
            return {"ok": True, "offline_fallback": True, "found": True, "otp_code": d.get("otp_code", ""), "message": d}

        if name == "messages_status":
            t_cnt = conn.execute("SELECT count(*) FROM threads").fetchone()[0]
            m_cnt = conn.execute("SELECT count(*) FROM messages WHERE is_deleted = 0").fetchone()[0]
            med_tot, med_sync = conn.execute("SELECT count(*), coalesce(sum(synced_local),0) FROM media").fetchone()
            return {
                "ok": True,
                "offline_fallback": True,
                "daemon_reachable": False,
                "stats": {
                    "threads_total": t_cnt,
                    "messages_total": m_cnt,
                    "media_total": med_tot,
                    "media_synced": med_sync,
                },
            }

        if name == "messages_download_media":
            sha = str(args.get("sha256") or "")
            row = conn.execute("SELECT * FROM media WHERE sha256 = ? LIMIT 1", (sha,)).fetchone()
            if not row:
                return {"ok": False, "error": "media_not_found"}
            d = dict(row)
            local_path = ""
            if d.get("local_relpath"):
                # The path comes from another computer's copy of the database, so keep it inside the media folder.
                media_dir = Path(cfg["_media_dir"]).resolve()
                found = (media_dir / str(d["local_relpath"])).resolve()
                if media_dir not in found.parents:
                    return {"ok": False, "error": "media_path_outside_media_folder"}
                local_path = str(found)
            return {"ok": True, "offline_fallback": True, "media": d, "local_path": local_path}
    finally:
        conn.close()
    return None


def dispatch_messages_tool(
    name: str,
    args: Dict[str, Any],
    cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], bool]:
    cfg = cfg if cfg is not None else load_messages_config()

    if name == "open_messages_hub":
        bucket = str(args.get("bucket") or "people")
        st, _ = _messages_http_json(cfg, "GET", "/v1/status")
        th, _ = _messages_http_json(cfg, "GET", f"/v1/threads?bucket={urllib.parse.quote(bucket)}&limit=60")
        if st is None:
            st = _messages_offline_query(cfg, "messages_status", {}) or {"ok": False}
        if th is None:
            th = _messages_offline_query(cfg, "messages_list_threads", {"bucket": bucket, "limit": 60}) or {"threads": []}
        payload = {
            "ok": True,
            "initial_bucket": bucket,
            "initial_thread_key": str(args.get("thread_key") or ""),
            "pwa_url": cfg["_local_url"],
            "status": st,
            "threads": th.get("threads", []),
            "stats": th.get("stats") or st.get("stats") or {},
        }
        return payload, False

    if name == "messages_status":
        res, err = _messages_http_json(cfg, "GET", "/v1/status")
        if res is not None:
            return res, False
        off = _messages_offline_query(cfg, name, args)
        return (off, False) if off else ({"ok": False, "error": err}, True)

    if name == "messages_list_threads":
        qs = urllib.parse.urlencode(
            {
                k: v
                for k, v in {
                    "bucket": args.get("bucket") or "people",
                    "unread": "1" if args.get("unread_only") else "",
                    "protocol": args.get("protocol") or "",
                    "q": args.get("query") or "",
                    "limit": str(args.get("limit") or 40),
                }.items()
                if v != ""
            }
        )
        res, err = _messages_http_json(cfg, "GET", "/v1/threads?" + qs)
        if res is not None:
            return res, not res.get("ok", True)
        off = _messages_offline_query(cfg, name, args)
        return (off, False) if off else ({"ok": False, "error": err}, True)

    if name == "messages_get_thread":
        tk = urllib.parse.quote(str(args.get("thread_key") or ""), safe="")
        res, err = _messages_http_json(cfg, "GET", f"/v1/threads/{tk}")
        if res is not None:
            return res, not res.get("ok", True)
        off = _messages_offline_query(cfg, name, args)
        return (off, False) if off else ({"ok": False, "error": err}, True)

    if name == "messages_list_messages":
        tk = urllib.parse.quote(str(args.get("thread_key") or ""), safe="")
        qs = urllib.parse.urlencode({"limit": str(args.get("limit") or 30), "before_ts": str(args.get("before_ts_ms") or 0)})
        res, err = _messages_http_json(cfg, "GET", f"/v1/threads/{tk}/messages?{qs}")
        if res is not None:
            return res, not res.get("ok", True)
        off = _messages_offline_query(cfg, name, args)
        return (off, False) if off else ({"ok": False, "error": err}, True)

    if name == "messages_search":
        qs = urllib.parse.urlencode(
            {
                k: v
                for k, v in {
                    "q": args.get("query") or "",
                    "thread_key": args.get("thread_key") or "",
                    "protocol": args.get("protocol") or "",
                    "limit": str(args.get("limit") or 25),
                }.items()
                if v != ""
            }
        )
        res, err = _messages_http_json(cfg, "GET", "/v1/search?" + qs)
        if res is not None:
            return res, not res.get("ok", True)
        off = _messages_offline_query(cfg, name, args)
        return (off, False) if off else ({"ok": False, "error": err}, True)

    if name == "messages_search_contacts":
        qs = urllib.parse.urlencode({"q": args.get("query") or "", "limit": str(args.get("limit") or 25)})
        res, err = _messages_http_json(cfg, "GET", "/v1/contacts?" + qs)
        if res is not None:
            return res, not res.get("ok", True)
        off = _messages_offline_query(cfg, name, args)
        return (off, False) if off else ({"ok": False, "error": err}, True)

    if name == "messages_get_otp":
        qs = urllib.parse.urlencode({"sender": args.get("sender") or "", "max_age_s": str(args.get("max_age_s") or 900)})
        res, err = _messages_http_json(cfg, "GET", "/v1/otp/latest?" + qs)
        if res is not None:
            return res, not res.get("ok", True)
        off = _messages_offline_query(cfg, name, args)
        return (off, False) if off else ({"ok": False, "error": err}, True)

    if name == "messages_send":
        body: Dict[str, Any] = {
            "thread_key": str(args.get("thread_key") or ""),
            "phone": str(args.get("phone") or ""),
            "text": str(args.get("text") or ""),
            "reply_to_id": str(args.get("reply_to_id") or ""),
        }
        fp = str(args.get("file_path") or "").strip()
        if fp:
            p = Path(fp).expanduser()
            if not p.is_file():
                return {"ok": False, "error": f"file_not_found: {fp}"}, True
            body["filename"] = p.name
            body["mime_type"] = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            body["file_base64"] = base64.b64encode(p.read_bytes()).decode("ascii")
        res, err = _messages_http_json(cfg, "POST", "/v1/send", body, timeout=25.0, once=True)
        return (res, not res.get("ok", False)) if res is not None else ({"ok": False, "error": err}, True)

    if name == "messages_stage_draft":
        body = {
            "thread_key": str(args.get("thread_key") or ""),
            "text": str(args.get("text") or ""),
            "source": "ai",
            "overwrite": bool(args.get("overwrite")),
            "clear": bool(args.get("clear")),
        }
        res, err = _messages_http_json(cfg, "POST", "/v1/draft", body)
        return (res, not res.get("ok", False)) if res is not None else ({"ok": False, "error": err}, True)

    if name == "messages_start_chat":
        body = {
            "phone": str(args.get("phone") or ""),
            "phones": args.get("phones") or [],
            "group_name": str(args.get("group_name") or ""),
        }
        res, err = _messages_http_json(cfg, "POST", "/v1/start-chat", body, once=True)
        return (res, not res.get("ok", False)) if res is not None else ({"ok": False, "error": err}, True)

    if name == "messages_react":
        body = {
            "message_id": str(args.get("message_id") or ""),
            "emoji": str(args.get("emoji") or ""),
            "remove": bool(args.get("remove")),
        }
        res, err = _messages_http_json(cfg, "POST", "/v1/react", body)
        return (res, not res.get("ok", False)) if res is not None else ({"ok": False, "error": err}, True)

    if name == "messages_update_thread":
        tk = urllib.parse.quote(str(args.get("thread_key") or ""), safe="")
        patch = {k: args[k] for k in ("mark_read", "archived", "bucket", "pinned", "muted") if k in args}
        res, err = _messages_http_json(cfg, "PATCH", f"/v1/threads/{tk}", patch)
        return (res, not res.get("ok", False)) if res is not None else ({"ok": False, "error": err}, True)

    if name == "messages_download_media":
        off = _messages_offline_query(cfg, name, args)
        return (off, not off.get("ok", False)) if off else ({"ok": False, "error": "media_not_found_locally"}, True)

    if name == "messages_sync_now":
        res, err = _messages_http_json(cfg, "POST", "/v1/sync/now", {}, timeout=30.0, local_timeout=30.0)
        return (res, not res.get("ok", False)) if res is not None else ({"ok": False, "error": err}, True)

    if name == "messages_failover_control":
        act = str(args.get("action") or "status").lower()
        if act == "promote":
            res, err = _messages_http_json(cfg, "POST", "/v1/lease/promote", {}, local_only=True)
        elif act == "yield":
            res, err = _messages_http_json(cfg, "POST", "/v1/lease/yield", {"by": "mcp"}, local_only=True)
        else:
            res, err = _messages_http_json(cfg, "GET", "/v1/lease/status")
        return (res, False if res is not None and res.get("ok", True) else True) if res is not None else ({"ok": False, "error": err}, True)

    return {"ok": False, "error": f"unknown_messages_tool: {name}"}, True


# ===========================================================================
# 2. FASTMAIL JMAP (7 Tools — Pure Python Stdlib RFC 8620 / RFC 8621)
# ===========================================================================

class _FastmailHTTPError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.http_status = status


def _fm_redact_secret(text: str, secret: str = "") -> str:
    out = str(text or "")
    if secret:
        out = out.replace(secret, "<REDACTED>")
    out = re.sub(r"jmap_token\[password\]=[^\s\"'`]+", "jmap_token[password]=<REDACTED>", out, flags=re.IGNORECASE)
    out = re.sub(r"fmu1-[A-Za-z0-9_-]+", "fmu1-<REDACTED>", out)
    return cortex_engine.redact_secrets(out)


def _fm_resolve_op_bin() -> str:
    override = os.environ.get("OP_BIN", "").strip()
    if override and Path(override).is_file():
        return override
    if IS_WIN:
        la = os.environ.get("LOCALAPPDATA", "")
        candidates = [
            str(Path.home() / ".local" / "bin" / "op.exe"),
            str(Path(la) / "Microsoft" / "WinGet" / "Links" / "op.exe") if la else "",
            r"C:\Program Files\1Password CLI\op.exe",
            r"C:\Program Files (x86)\1Password CLI\op.exe",
            shutil.which("op.exe") or "",
            shutil.which("op") or "",
        ]
    else:
        candidates = [
            str(Path.home() / ".local" / "bin" / "op"),
            "/usr/local/bin/op",
            "/opt/homebrew/bin/op",
            shutil.which("op") or "",
            "/opt/homebrew/bin/op-bot",
        ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return "op.exe" if IS_WIN else "op"


def _fm_op_env() -> Dict[str, str]:
    env = dict(os.environ)
    tok_file = _op_token_file()
    if not env.get("OP_SERVICE_ACCOUNT_TOKEN") and tok_file.is_file():
        try:
            tok = tok_file.read_text(encoding="utf-8", errors="replace").strip()
            if tok:
                env["OP_SERVICE_ACCOUNT_TOKEN"] = tok
        except OSError:
            pass
    return env


def _fm_read_local_token() -> str:
    tf = _fastmail_local_token_file()
    try:
        if tf.is_file():
            return tf.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        pass
    return ""


def _fm_write_local_token(tok: str) -> None:
    clean = str(tok or "").strip()
    if not clean:
        return
    tf = _fastmail_local_token_file()
    try:
        tf.parent.mkdir(parents=True, exist_ok=True)
        if not IS_WIN:
            try:
                os.chmod(tf.parent, 0o700)
            except OSError:
                pass
        tmp = tf.with_suffix(".tmp")
        tmp.write_text(clean + "\n", encoding="utf-8")
        if not IS_WIN:
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        os.replace(tmp, tf)
        if IS_WIN:
            user = (os.environ.get("USERNAME") or "").strip()
            if user:
                try:
                    subprocess.run(
                        ["icacls", str(tf), "/inheritance:r", "/grant:r", f"{user}:(R,W)"],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        timeout=8,
                        creationflags=NO_WIN,
                    )
                except Exception:
                    pass
        else:
            try:
                os.chmod(tf, 0o600)
            except OSError:
                pass
    except OSError:
        pass


def _fm_read_op_secret(ref: str) -> str:
    with _FM_LOCK:
        if time.time() < float(_FM_STATE["op_cooldown_until"] or 0.0):
            return ""
    op_bin = _fm_resolve_op_bin()
    try:
        proc = subprocess.run(
            [op_bin, "read", ref],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_fm_op_env(),
            timeout=OP_TIMEOUT_SEC,
            creationflags=NO_WIN,
        )
        if proc.returncode == 0:
            val = proc.stdout.strip()
            with _FM_LOCK:
                _FM_STATE["last_op_error"] = ""
            return val
        msg = f"{proc.stderr or ''} {proc.stdout or ''}".strip()
        low = msg.lower()
        with _FM_LOCK:
            if any(k in low for k in ("429", "too many requests", "rate limit", "maximum number")):
                _FM_STATE["op_cooldown_until"] = time.time() + 3600.0
                _FM_STATE["last_op_error"] = "1Password Service Account rate-limited (HTTP 429 / daily 1,000-request cap)"
            elif msg:
                _FM_STATE["last_op_error"] = _fm_redact_secret(msg)[:240]
        return ""
    except Exception as exc:
        with _FM_LOCK:
            _FM_STATE["last_op_error"] = _fm_redact_secret(str(exc))[:240]
        return ""


def _fm_get_token(force_refresh: bool = False, allow_op: bool = True) -> str:
    with _FM_LOCK:
        explicit = str(_FM_STATE["explicit_token_override"] or "")
        cached = str(_FM_STATE["cached_token"] or "")
    if explicit and not force_refresh:
        return explicit
    if not force_refresh and cached:
        return cached
    env_tok = (os.environ.get("FASTMAIL_API_TOKEN") or "").strip()
    if env_tok and not explicit and not force_refresh:
        with _FM_LOCK:
            _FM_STATE["cached_token"] = env_tok
        return env_tok
    if not force_refresh:
        local_tok = _fm_read_local_token()
        if local_tok:
            with _FM_LOCK:
                _FM_STATE["cached_token"] = local_tok
            return local_tok
    if allow_op:
        op_tok = _fm_read_op_secret(f"op://{_bot_vault_id()}/Fastmail/jmap_token")
        if op_tok:
            with _FM_LOCK:
                _FM_STATE["cached_token"] = op_tok
            _fm_write_local_token(op_tok)
            return op_tok
    if explicit:
        with _FM_LOCK:
            _FM_STATE["cached_token"] = explicit
        return explicit
    return ""


def _fm_fetch_jmap_session(token: str, timeout: float = FETCH_TIMEOUT_SEC) -> Dict[str, Any]:
    url = _fastmail_session_url()
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        method="GET",
    )
    ctx = ssl.create_default_context() if url.startswith("https") else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as he:
        code = he.code
        try:
            he.close()
        except Exception:
            pass
        raise _FastmailHTTPError(
            code,
            f"Fastmail JMAP session HTTP {code}: verify your fmu1- token has Mail scopes.",
        ) from he
    primary = data.get("primaryAccounts") or {}
    accounts = data.get("accounts") or {}
    account_id = primary.get("urn:ietf:params:jmap:mail") or (next(iter(accounts.keys()), None) if isinstance(accounts, dict) else None)
    if not data.get("apiUrl") or not account_id:
        raise RuntimeError("Fastmail JMAP session response missing apiUrl or mail accountId.")
    return {
        "token": token,
        "apiUrl": str(data["apiUrl"]),
        "accountId": str(account_id),
        "username": data.get("username"),
        "capabilities": list((data.get("capabilities") or {}).keys()),
    }


def _fm_get_jmap_session(
    force_refresh: bool = False,
    timeout: float = FETCH_TIMEOUT_SEC,
    allow_op: bool = True,
) -> Dict[str, Any]:
    with _FM_LOCK:
        cached_sess = _FM_STATE["cached_session"]
    if not force_refresh and isinstance(cached_sess, dict) and cached_sess.get("token"):
        return cached_sess

    token = _fm_get_token(force_refresh=force_refresh, allow_op=allow_op)
    if not token:
        with _FM_LOCK:
            cooldown_until = float(_FM_STATE["op_cooldown_until"] or 0.0)
            last_err = str(_FM_STATE["last_op_error"] or "")
        if time.time() < cooldown_until or re.search(r"429|rate.?limit", last_err, re.IGNORECASE):
            raise RuntimeError(
                f"Fastmail local token cache ({_fastmail_local_token_file()}) is missing and 1Password Service Account is currently rate-limited (HTTP 429). "
                "Populate the local token cache (via `op-desktop read op://Bot/Fastmail/jmap_token` or `fastmail_configure_token`) or retry once the 1Password 24h quota resets."
            )
        raise RuntimeError(
            "Fastmail JMAP API token (`jmap_token` starting with `fmu1-`) is not yet stored in 1Password Bot vault item 'Fastmail'. "
            "Generate a Mail-scoped API token in Fastmail (Settings -> Privacy & Security -> Integrations -> API tokens -> New API token) "
            "and call `fastmail_configure_token` (or store as `jmap_token` on item `Fastmail` in vault `Bot`)."
        )
    try:
        sess = _fm_fetch_jmap_session(token, timeout=timeout)
        with _FM_LOCK:
            _FM_STATE["cached_session"] = sess
        return sess
    except _FastmailHTTPError as err:
        if err.http_status == 401 and not force_refresh and allow_op:
            with _FM_LOCK:
                _FM_STATE["cached_session"] = None
                _FM_STATE["cached_token"] = ""
                _FM_STATE["explicit_token_override"] = ""
            fresh_tok = _fm_get_token(force_refresh=True, allow_op=True)
            if fresh_tok and fresh_tok != token:
                sess = _fm_fetch_jmap_session(fresh_tok, timeout=timeout)
                with _FM_LOCK:
                    _FM_STATE["cached_session"] = sess
                return sess
        raise


def _fm_assert_responses_ok(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get("methodResponses"), list):
        raise RuntimeError("Invalid JMAP response: missing methodResponses array.")
    for entry in data["methodResponses"]:
        if isinstance(entry, list) and len(entry) >= 2 and entry[0] == "error":
            details = entry[1] if isinstance(entry[1], dict) else {}
            etype = details.get("type") or "unknownError"
            desc = f": {details['description']}" if details.get("description") else ""
            call_id = entry[2] if len(entry) >= 3 else "?"
            raise RuntimeError(f"JMAP method error ({call_id}) [{etype}]{desc}")
    return data


def _fm_jmap_call(
    method_calls: List[Any],
    using: Optional[List[str]] = None,
    timeout: float = FETCH_TIMEOUT_SEC,
    allow_op: bool = True,
) -> Dict[str, Any]:
    use_caps = using or ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"]
    sess = _fm_get_jmap_session(force_refresh=False, timeout=timeout, allow_op=allow_op)
    raw_body = json.dumps({"using": use_caps, "methodCalls": method_calls}).encode("utf-8")

    for attempt in range(2):
        api_url = sess["apiUrl"]
        req = urllib.request.Request(
            api_url,
            data=raw_body,
            headers={
                "Authorization": f"Bearer {sess['token']}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        ctx = ssl.create_default_context() if api_url.startswith("https") else None
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            return _fm_assert_responses_ok(payload)
        except urllib.error.HTTPError as he:
            code = he.code
            try:
                he.close()
            except Exception:
                pass
            if code == 401 and attempt == 0 and allow_op:
                with _FM_LOCK:
                    _FM_STATE["cached_session"] = None
                    _FM_STATE["cached_token"] = ""
                sess = _fm_get_jmap_session(force_refresh=True, timeout=timeout, allow_op=True)
                continue
            raise RuntimeError(f"JMAP call failed: HTTP {code}") from he
    raise RuntimeError("JMAP call failed after token refresh retry.")


def _fm_html_to_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    s = str(raw_html)
    s = re.sub(r"<!--[\s\S]*?-->", " ", s)
    s = re.sub(r"<(script|style|head|noscript|template)\b[^>]*>[\s\S]*?</\1>", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<hr\s*/?>", "\n---\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<li\b[^>]*>", "\n- ", s, flags=re.IGNORECASE)
    s = re.sub(r"</(?:p|div|tr|li|h[1-6]|blockquote|section|article|header|footer|table)>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<td\b[^>]*>", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_mod.unescape(s).replace("\u00a0", " ")
    s = s.replace("\r\n", "\n")
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n[ \t]+", "\n", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _fm_format_address_list(arr: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for entry in arr or []:
        if isinstance(entry, str):
            trimmed = entry.strip()
            if trimmed:
                out.append({"email": trimmed})
        elif isinstance(entry, dict) and entry.get("email"):
            em = str(entry["email"]).strip()
            if em:
                if entry.get("name"):
                    out.append({"name": str(entry["name"]), "email": em})
                else:
                    out.append({"email": em})
    return out


def dispatch_fastmail_tool(name: str, args: Dict[str, Any]) -> Tuple[Any, bool]:
    if name == "fastmail_configure_token":
        tok = str(args.get("token") or "").strip()
        if not tok.startswith("fmu1-"):
            raise ValueError("Expected a Fastmail JMAP API token starting with 'fmu1-'.")
        verified_session = _fm_fetch_jmap_session(tok)
        op_bin = _fm_resolve_op_bin()
        vault_id = _bot_vault_id()
        env = _fm_op_env()

        item_exists = False
        try:
            chk = subprocess.run(
                [op_bin, "item", "get", "Fastmail", "--vault", vault_id, "--format", "json"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=OP_TIMEOUT_SEC,
                creationflags=NO_WIN,
            )
            item_exists = chk.returncode == 0
        except Exception:
            item_exists = False

        try:
            if item_exists:
                op_cmd = [op_bin, "item", "edit", "Fastmail", "--vault", vault_id, f"jmap_token[password]={tok}"]
            else:
                op_cmd = [
                    op_bin,
                    "item",
                    "create",
                    "--vault",
                    vault_id,
                    "--category",
                    "API Credential",
                    "--title",
                    "Fastmail",
                    f"jmap_token[password]={tok}",
                    f"username[text]={verified_session.get('username') or ''}",
                ]
            res_op = subprocess.run(
                op_cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=OP_TIMEOUT_SEC,
                creationflags=NO_WIN,
            )
            if res_op.returncode != 0:
                raw_err = (res_op.stderr or res_op.stdout or "1Password CLI error").strip()
                raise RuntimeError(
                    f"Failed to store Fastmail token in 1Password ({'item edit' if item_exists else 'item create'}): "
                    f"{_fm_redact_secret(raw_err, tok)[:400]}"
                )
        except RuntimeError:
            raise
        except Exception as op_exc:
            raise RuntimeError(
                f"Failed to store Fastmail token in 1Password ({'item edit' if item_exists else 'item create'}): "
                f"{_fm_redact_secret(str(op_exc), tok)[:400]}"
            ) from op_exc

        _fm_write_local_token(tok)
        with _FM_LOCK:
            _FM_STATE["explicit_token_override"] = tok
            _FM_STATE["cached_token"] = tok
            _FM_STATE["cached_session"] = verified_session
        return (
            {
                "configured": True,
                "onepasswordAction": "updated" if item_exists else "created",
                "vaultRef": "op://Bot/Fastmail/jmap_token",
                "username": verified_session.get("username"),
                "accountId": verified_session.get("accountId"),
            },
            False,
        )

    if name == "fastmail_status":
        sess = _fm_get_jmap_session(force_refresh=False)
        return (
            {
                "connected": True,
                "username": sess.get("username"),
                "accountId": sess.get("accountId"),
                "capabilities": sess.get("capabilities") or [],
            },
            False,
        )

    if name == "fastmail_list_mailboxes":
        sess = _fm_get_jmap_session(force_refresh=False)
        out = _fm_jmap_call([["Mailbox/get", {"accountId": sess["accountId"]}, "m0"]])
        raw_list = out["methodResponses"][0][1].get("list") or []
        mailboxes = [
            {
                "id": m.get("id"),
                "name": m.get("name"),
                "role": m.get("role"),
                "unreadEmails": m.get("unreadEmails"),
                "totalEmails": m.get("totalEmails"),
            }
            for m in raw_list
        ]
        return mailboxes, False

    if name == "fastmail_search":
        sess = _fm_get_jmap_session(force_refresh=False)
        filt: Dict[str, Any] = {}
        if args.get("text"):
            filt["text"] = str(args["text"])
        if args.get("from"):
            filt["from"] = str(args["from"])
        if args.get("to"):
            filt["to"] = str(args["to"])
        if args.get("subject"):
            filt["subject"] = str(args["subject"])
        if args.get("mailbox_id"):
            filt["inMailbox"] = str(args["mailbox_id"])
        if args.get("unread_only"):
            filt["notKeyword"] = "$seen"
        try:
            raw_lim = int(args.get("limit", 15))
        except Exception:
            raw_lim = 15
        limit = max(1, min(raw_lim, 50))
        out = _fm_jmap_call(
            [
                [
                    "Email/query",
                    {
                        "accountId": sess["accountId"],
                        "filter": filt,
                        "sort": [{"property": "receivedAt", "isAscending": False}],
                        "limit": limit,
                    },
                    "q0",
                ],
                [
                    "Email/get",
                    {
                        "accountId": sess["accountId"],
                        "#ids": {"resultOf": "q0", "name": "Email/query", "path": "/ids"},
                        "properties": [
                            "id",
                            "threadId",
                            "subject",
                            "from",
                            "to",
                            "cc",
                            "receivedAt",
                            "preview",
                            "keywords",
                            "mailboxIds",
                        ],
                    },
                    "g0",
                ],
            ]
        )
        emails = out["methodResponses"][1][1].get("list") or [] if len(out["methodResponses"]) > 1 else []
        return emails, False

    if name == "fastmail_read_thread":
        sess = _fm_get_jmap_session(force_refresh=False)
        email_ids: List[str] = [str(args["email_id"])] if args.get("email_id") else []
        if args.get("thread_id"):
            th = _fm_jmap_call([["Thread/get", {"accountId": sess["accountId"], "ids": [str(args["thread_id"])]}, "t0"]])
            tlist = th["methodResponses"][0][1].get("list") or []
            email_ids = list(tlist[0].get("emailIds") or []) if tlist else []
            if not email_ids:
                raise RuntimeError(f"Thread not found or empty: {args['thread_id']}")
        if not email_ids:
            raise ValueError("Provide email_id or thread_id.")
        out = _fm_jmap_call(
            [
                [
                    "Email/get",
                    {
                        "accountId": sess["accountId"],
                        "ids": email_ids,
                        "properties": [
                            "id",
                            "threadId",
                            "messageId",
                            "subject",
                            "from",
                            "to",
                            "cc",
                            "receivedAt",
                            "keywords",
                            "textBody",
                            "htmlBody",
                            "bodyValues",
                        ],
                        "fetchTextBodyValues": True,
                        "fetchHTMLBodyValues": True,
                    },
                    "e0",
                ]
            ]
        )
        items = []
        for e in out["methodResponses"][0][1].get("list") or []:
            body_vals = e.get("bodyValues") or {}
            text_parts = "\n\n".join(
                str((body_vals.get(p.get("partId")) or {}).get("value") or "")
                for p in (e.get("textBody") or [])
                if isinstance(p, dict)
            ).strip()
            body = text_parts
            body_source = "text"
            if not body:
                html_raw = "\n\n".join(
                    str((body_vals.get(p.get("partId")) or {}).get("value") or "")
                    for p in (e.get("htmlBody") or [])
                    if isinstance(p, dict)
                )
                body = _fm_html_to_text(html_raw)
                body_source = "html-stripped" if body else "empty"
            items.append(
                {
                    "id": e.get("id"),
                    "threadId": e.get("threadId"),
                    "messageId": e.get("messageId"),
                    "subject": e.get("subject"),
                    "from": e.get("from"),
                    "to": e.get("to"),
                    "cc": e.get("cc") or [],
                    "receivedAt": e.get("receivedAt"),
                    "keywords": e.get("keywords") or {},
                    "bodySource": body_source,
                    "body": body[:12000],
                }
            )
        return items, False

    if name == "fastmail_create_draft":
        sess = _fm_get_jmap_session(force_refresh=False)
        has_submission = "urn:ietf:params:jmap:submission" in (sess.get("capabilities") or [])
        calls: List[Any] = [["Mailbox/get", {"accountId": sess["accountId"]}, "m0"]]
        using = ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"]
        if has_submission:
            using.append("urn:ietf:params:jmap:submission")
            calls.append(["Identity/get", {"accountId": sess["accountId"]}, "i0"])
        meta_out = _fm_jmap_call(calls, using=using)
        mailboxes = meta_out["methodResponses"][0][1].get("list") or []
        drafts_mb = next((m for m in mailboxes if m.get("role") == "drafts"), None)
        if not drafts_mb:
            raise RuntimeError("Could not find Drafts mailbox in Fastmail.")

        identities = (
            (meta_out["methodResponses"][1][1].get("list") or [])
            if has_submission and len(meta_out["methodResponses"]) > 1
            else []
        )
        req_from = str(args.get("from") or "").strip()
        if req_from:
            match_id = next((i for i in identities if str(i.get("email") or "").lower() == req_from.lower()), None)
            from_addr = (
                [{"name": match_id["name"], "email": match_id["email"]}]
                if match_id and match_id.get("name")
                else [{"email": req_from}]
            )
        else:
            uname = str(sess.get("username") or "").lower()
            primary_id = next((i for i in identities if str(i.get("email") or "").lower() == uname), None) or (
                identities[0] if identities else None
            )
            if primary_id and primary_id.get("email"):
                from_addr = (
                    [{"name": primary_id["name"], "email": primary_id["email"]}]
                    if primary_id.get("name")
                    else [{"email": primary_id["email"]}]
                )
            else:
                from_addr = [{"email": sess.get("username") or ""}]

        to_list = _fm_format_address_list(args.get("to"))
        if not to_list:
            raise ValueError("Provide at least one recipient in `to`.")

        draft_obj: Dict[str, Any] = {
            "mailboxIds": {drafts_mb["id"]: True},
            "keywords": {"$draft": True, "$seen": True},
            "from": from_addr,
            "to": to_list,
            "subject": str(args.get("subject") or ""),
            "bodyStructure": {"type": "text/plain", "partId": "p1"},
            "bodyValues": {"p1": {"value": str(args.get("body_text") or "")}},
        }
        cc_list = _fm_format_address_list(args.get("cc"))
        if cc_list:
            draft_obj["cc"] = cc_list
        bcc_list = _fm_format_address_list(args.get("bcc"))
        if bcc_list:
            draft_obj["bcc"] = bcc_list
        if args.get("in_reply_to"):
            draft_obj["inReplyTo"] = [str(args["in_reply_to"])]
        if args.get("references"):
            raw_refs = args["references"]
            refs = [str(x) for x in raw_refs if x] if isinstance(raw_refs, list) else [str(raw_refs)]
            if refs:
                draft_obj["references"] = refs

        create_out = _fm_jmap_call([["Email/set", {"accountId": sess["accountId"], "create": {"d1": draft_obj}}, "c0"]])
        set_res = create_out["methodResponses"][0][1] or {}
        if isinstance(set_res.get("notCreated"), dict) and set_res["notCreated"].get("d1"):
            nc = set_res["notCreated"]["d1"]
            raise RuntimeError(f"Fastmail failed to create draft [{nc.get('type', 'error')}]: {nc.get('description') or json.dumps(nc)}")
        created_d1 = (set_res.get("created") or {}).get("d1") or {}
        return (
            {
                "created": True,
                "from": from_addr,
                "draftId": created_d1.get("id"),
                "threadId": created_d1.get("threadId"),
                "raw": set_res,
            },
            False,
        )

    if name == "fastmail_triage":
        sess = _fm_get_jmap_session(force_refresh=False)
        raw_ids = args.get("email_ids") if isinstance(args.get("email_ids"), list) else []
        email_ids = [str(x or "").strip() for x in raw_ids if str(x or "").strip()]
        if not email_ids:
            raise ValueError("Provide a non-empty array of `email_ids`.")
        raw_act = str(args.get("action") or "").strip().lower()
        action = {"mark_read": "read", "mark_unread": "unread"}.get(raw_act, raw_act)
        if action not in {"read", "unread", "flag", "unflag", "archive", "trash", "move"}:
            raise ValueError(f"Invalid triage action '{args.get('action')}'. Expected: read, unread, flag, unflag, archive, trash, move.")

        target_mb = None
        if action == "read":
            patch: Dict[str, Any] = {"keywords/$seen": True}
        elif action == "unread":
            patch = {"keywords/$seen": None}
        elif action == "flag":
            patch = {"keywords/$flagged": True}
        elif action == "unflag":
            patch = {"keywords/$flagged": None}
        else:
            mb_out = _fm_jmap_call([["Mailbox/get", {"accountId": sess["accountId"]}, "m0"]])
            mailboxes = mb_out["methodResponses"][0][1].get("list") or []
            if action in ("archive", "trash"):
                target_mb = next((m for m in mailboxes if m.get("role") == action), None)
                if not target_mb:
                    raise RuntimeError(f"Could not find '{action}' mailbox in Fastmail.")
            else:
                req_id = str(args.get("mailbox_id") or "").strip()
                req_name = str(args.get("mailbox_name") or "").strip()
                if not req_id and not req_name:
                    raise ValueError("Provide `mailbox_id` or `mailbox_name` when action is 'move'.")
                target_mb = (
                    next((m for m in mailboxes if m.get("id") == req_id), None)
                    if req_id
                    else next((m for m in mailboxes if str(m.get("name") or "").lower() == req_name.lower()), None)
                )
                if not target_mb:
                    raise RuntimeError(f"Destination mailbox not found: {req_id or req_name}")
            patch = {"mailboxIds": {target_mb["id"]: True}}

        update = {eid: patch for eid in email_ids}
        set_out = _fm_jmap_call([["Email/set", {"accountId": sess["accountId"], "update": update}, "u0"]])
        set_res = set_out["methodResponses"][0][1] or {}
        updated_ids = list((set_res.get("updated") or {}).keys())
        not_updated = set_res.get("notUpdated") or {}
        if not updated_ids and not_updated:
            raise RuntimeError(f"Fastmail triage failed for all messages: {json.dumps(not_updated)}")
        return (
            {
                "ok": len(not_updated) == 0,
                "action": action,
                "updatedCount": len(updated_ids),
                "updatedIds": updated_ids,
                "notUpdated": not_updated,
                "targetMailbox": (
                    {"id": target_mb["id"], "name": target_mb.get("name"), "role": target_mb.get("role")}
                    if target_mb
                    else None
                ),
            },
            False,
        )

    raise ValueError(f"Unknown Fastmail tool: {name}")


# ===========================================================================
# 3. UNIFIED CROSS-CHANNEL COMMS SEARCH (`cortex_comms_search` + `cortex_recall`)
# ===========================================================================

def _ms_to_iso(ts_ms: Any) -> str:
    try:
        v = int(ts_ms or 0)
        if v <= 0:
            return ""
        return datetime.fromtimestamp(v / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return ""


def _clip_clean(text: Any, limit: int = 300) -> str:
    s = cortex_engine.redact_secrets(re.sub(r"\s+", " ", str(text or "")).strip())
    return s[:limit]


def _format_jmap_sender(addr_list: Any) -> str:
    if not isinstance(addr_list, list) or not addr_list:
        return ""
    first = addr_list[0]
    if isinstance(first, dict):
        nm = str(first.get("name") or "").strip()
        em = str(first.get("email") or "").strip()
        return f"{nm} <{em}>" if nm and em else (em or nm)
    return str(first)


def _search_life_os_correspondence(
    db_path: Path,
    source: str,
    query: str,
    limit: int,
) -> Tuple[List[Dict[str, Any]], bool]:
    """Query local life_os.db (?mode=ro) correspondence FTS/index (or legacy emails table) for source."""
    conn = _open_ro_sqlite(db_path, timeout=2.0)
    if conn is None:
        return [], False
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        rows: List[Dict[str, Any]] = []
        if "correspondence_index" in tables:
            if "correspondence_fts" in tables:
                for fts_q in cortex_engine.build_smart_fts_queries(query):
                    try:
                        fetched = conn.execute(
                            """
                            SELECT c.external_id, c.thread_id, c.timestamp, c.sender_or_owner,
                                   c.recipients, c.title_or_subject, c.snippet_or_body,
                                   c.labels_or_path, c.url
                            FROM correspondence_fts f
                            JOIN correspondence_index c ON c.id = f.rowid
                            WHERE correspondence_fts MATCH ? AND lower(c.source) = lower(?)
                            ORDER BY bm25(correspondence_fts) ASC, c.timestamp DESC
                            LIMIT ?
                            """,
                            (fts_q, source, limit),
                        ).fetchall()
                        if fetched:
                            rows = [dict(r) for r in fetched]
                            break
                    except sqlite3.OperationalError:
                        continue
            if not rows:
                like = f"%{query}%"
                try:
                    fetched = conn.execute(
                        """
                        SELECT external_id, thread_id, timestamp, sender_or_owner,
                               recipients, title_or_subject, snippet_or_body,
                               labels_or_path, url
                        FROM correspondence_index
                        WHERE lower(source) = lower(?)
                          AND (title_or_subject LIKE ? OR snippet_or_body LIKE ? OR sender_or_owner LIKE ?)
                        ORDER BY timestamp DESC
                        LIMIT ?
                        """,
                        (source, like, like, like, limit),
                    ).fetchall()
                    rows = [dict(r) for r in fetched]
                except sqlite3.OperationalError:
                    rows = []
            items = [
                {
                    "channel": source,
                    "source": "life_os_db",
                    "id": str(r.get("external_id") or ""),
                    "thread_id": str(r.get("thread_id") or ""),
                    "timestamp": str(r.get("timestamp") or ""),
                    "sender": _clip_clean(r.get("sender_or_owner") or "", 140),
                    "subject": _clip_clean(r.get("title_or_subject") or "", 180),
                    "snippet": _clip_clean(r.get("snippet_or_body") or "", 300),
                    "url": str(r.get("url") or ""),
                }
                for r in rows
            ]
            return items, True

        if "emails" in tables:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(emails)").fetchall()}
            src_col = next((c for c in ("source", "provider", "channel") if c in cols), None)
            subj_col = next((c for c in ("subject", "title_or_subject", "title") if c in cols), None)
            body_col = next((c for c in ("snippet", "body", "snippet_or_body", "preview") if c in cols), None)
            from_col = next((c for c in ("sender", "from_addr", "sender_or_owner", "from_email") if c in cols), None)
            ts_col = next((c for c in ("timestamp", "received_at", "date", "created_at") if c in cols), None)
            id_col = next((c for c in ("external_id", "email_id", "id") if c in cols), None)
            th_col = next((c for c in ("thread_id", "threadId") if c in cols), None)

            like_clauses = []
            params: List[Any] = []
            for col in (subj_col, body_col, from_col):
                if col:
                    like_clauses.append(f"{col} LIKE ?")
                    params.append(f"%{query}%")
            if like_clauses:
                where = [f"({' OR '.join(like_clauses)})"]
                if src_col:
                    where.append(f"lower({src_col}) = lower(?)")
                    params.append(source)
                order = f"ORDER BY {ts_col} DESC" if ts_col else ""
                params.append(limit)
                fetched = conn.execute(
                    f"SELECT * FROM emails WHERE {' AND '.join(where)} {order} LIMIT ?",
                    params,
                ).fetchall()
                items = [
                    {
                        "channel": source,
                        "source": "life_os_db",
                        "id": str(dict(r).get(id_col or "id") or ""),
                        "thread_id": str(dict(r).get(th_col or "thread_id") or ""),
                        "timestamp": str(dict(r).get(ts_col or "timestamp") or ""),
                        "sender": _clip_clean(dict(r).get(from_col or "sender") or "", 140),
                        "subject": _clip_clean(dict(r).get(subj_col or "subject") or "", 180),
                        "snippet": _clip_clean(dict(r).get(body_col or "body") or "", 300),
                        "url": str(dict(r).get("url") or ""),
                    }
                    for r in fetched
                ]
                return items, True
        return [], True
    except Exception:
        return [], False
    finally:
        conn.close()


def _search_messages_channel(
    query: str,
    limit: int,
    *,
    live_fallback: bool,
    live_timeout: float,
    allow_host_defaults: bool,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    has_override = bool(os.environ.get("MESSAGES_MESH_DATA_DIR", "").strip() or os.environ.get("MESSAGES_MESH_CONFIG", "").strip())
    if not allow_host_defaults and not has_override:
        return [], {"ok": True, "source": "isolated_skip", "count": 0}

    cfg = load_messages_config()
    items: List[Dict[str, Any]] = []
    sources: List[str] = []

    conn = _open_ro_sqlite(cfg["_db_path"], timeout=2.0)
    if conn is not None:
        try:
            raw = _messages_sqlite_search(conn, query, limit=limit)
            sources.append("messages_db")
            for m in raw:
                items.append(
                    {
                        "channel": "messages",
                        "source": "messages_db",
                        "id": str(m.get("id") or ""),
                        "thread_key": str(m.get("thread_key") or ""),
                        "thread_name": _clip_clean(m.get("thread_name") or m.get("sender_name") or m.get("thread_key") or "", 100),
                        "sender": _clip_clean(m.get("sender_name") or m.get("sender_e164") or "", 100),
                        "direction": str(m.get("direction") or ""),
                        "protocol": str(m.get("protocol") or ""),
                        "timestamp": _ms_to_iso(m.get("ts_ms")),
                        "ts_ms": int(m.get("ts_ms") or 0),
                        "snippet": _clip_clean(m.get("body") or "", 300),
                    }
                )
        finally:
            conn.close()

    if not items and live_fallback:
        qs = urllib.parse.urlencode({"q": query, "limit": str(limit)})
        res, err = _messages_http_json(
            cfg,
            "GET",
            "/v1/search?" + qs,
            timeout=min(live_timeout, 1.8),
            local_timeout=min(live_timeout, 1.5),
            local_only=True,
        )
        if res and res.get("ok", True):
            sources.append("messagesd")
            for m in (res.get("messages") or [])[:limit]:
                items.append(
                    {
                        "channel": "messages",
                        "source": "messagesd",
                        "id": str(m.get("id") or ""),
                        "thread_key": str(m.get("thread_key") or ""),
                        "thread_name": _clip_clean(m.get("thread_name") or m.get("sender_name") or m.get("thread_key") or "", 100),
                        "sender": _clip_clean(m.get("sender_name") or m.get("sender_e164") or "", 100),
                        "direction": str(m.get("direction") or ""),
                        "protocol": str(m.get("protocol") or ""),
                        "timestamp": _ms_to_iso(m.get("ts_ms")),
                        "ts_ms": int(m.get("ts_ms") or 0),
                        "snippet": _clip_clean(m.get("body") or "", 300),
                    }
                )
        elif not sources:
            return [], {"ok": True, "source": "offline", "count": 0, "note": err[:160] if err else "messages.db and messagesd unavailable"}

    return items[:limit], {"ok": True, "sources": sources or ["none"], "count": len(items[:limit])}


def _search_fastmail_channel(
    cortex_dir: Path,
    query: str,
    limit: int,
    *,
    live_fallback: bool,
    live_timeout: float,
    allow_host_defaults: bool,
    fast_only: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    local_hits, db_present = _search_life_os_correspondence(_life_os_db_path(cortex_dir), "fastmail", query, limit)
    sources: List[str] = ["life_os_db"] if db_present else []
    live_status = "skipped"

    has_live_override = bool(
        os.environ.get("FASTMAIL_TOKEN_FILE", "").strip()
        or os.environ.get("FASTMAIL_API_TOKEN", "").strip()
        or os.environ.get("FASTMAIL_SESSION_URL", "").strip()
    )
    should_try_live = (
        live_fallback
        and (allow_host_defaults or has_live_override)
        and (not fast_only or len(local_hits) < limit)
    )
    live_hits: List[Dict[str, Any]] = []
    if should_try_live:
        tok = _fm_get_token(force_refresh=False, allow_op=False)
        if not tok:
            live_status = "unconfigured"
        else:
            try:
                t_bound = max(0.5, min(live_timeout, 2.2))
                sess = _fm_get_jmap_session(force_refresh=False, timeout=t_bound, allow_op=False)
                out = _fm_jmap_call(
                    [
                        [
                            "Email/query",
                            {
                                "accountId": sess["accountId"],
                                "filter": {"text": query},
                                "sort": [{"property": "receivedAt", "isAscending": False}],
                                "limit": limit,
                            },
                            "q0",
                        ],
                        [
                            "Email/get",
                            {
                                "accountId": sess["accountId"],
                                "#ids": {"resultOf": "q0", "name": "Email/query", "path": "/ids"},
                                "properties": ["id", "threadId", "subject", "from", "receivedAt", "preview"],
                            },
                            "g0",
                        ],
                    ],
                    timeout=t_bound,
                    allow_op=False,
                )
                raw_emails = out["methodResponses"][1][1].get("list") or [] if len(out["methodResponses"]) > 1 else []
                for e in raw_emails[:limit]:
                    live_hits.append(
                        {
                            "channel": "fastmail",
                            "source": "fastmail_jmap",
                            "id": str(e.get("id") or ""),
                            "thread_id": str(e.get("threadId") or ""),
                            "timestamp": str(e.get("receivedAt") or ""),
                            "sender": _clip_clean(_format_jmap_sender(e.get("from")), 140),
                            "subject": _clip_clean(e.get("subject") or "", 180),
                            "snippet": _clip_clean(e.get("preview") or "", 300),
                            "url": "",
                        }
                    )
                sources.append("fastmail_jmap")
                live_status = "ok"
            except Exception as exc:
                live_status = f"degraded: {_fm_redact_secret(str(exc))[:120]}"

    # Merge & deduplicate (prefer live JMAP metadata when same email id appears in both)
    merged: List[Dict[str, Any]] = []
    seen_ids = set()
    for item in live_hits + local_hits:
        key = item.get("id") or f"{item.get('subject')}|{item.get('timestamp')}"
        if key in seen_ids:
            continue
        seen_ids.add(key)
        merged.append(item)
        if len(merged) >= limit:
            break

    return merged, {"ok": True, "sources": sources or ["none"], "live_status": live_status, "count": len(merged)}


def _search_gmail_channel(
    cortex_dir: Path,
    query: str,
    limit: int,
    *,
    live_fallback: bool,
    live_timeout: float,
    allow_host_defaults: bool,
    fast_only: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    local_hits, db_present = _search_life_os_correspondence(_life_os_db_path(cortex_dir), "gmail", query, limit)
    sources: List[str] = ["life_os_db"] if db_present else []
    live_status = "skipped"

    has_live_override = bool(os.environ.get("GMAIL_CLI_BIN", "").strip())
    should_try_live = (
        live_fallback
        and (allow_host_defaults or has_live_override)
        and (not fast_only or len(local_hits) < limit)
    )
    live_hits: List[Dict[str, Any]] = []
    if should_try_live:
        gmail_bin = _resolve_gmail_bin()
        if not gmail_bin:
            live_status = "cli_unavailable"
        else:
            try:
                t_bound = max(0.5, min(live_timeout, 2.2))
                proc = subprocess.run(
                    [gmail_bin, "readonly", "threads", "--max", str(limit), "--json", "--", query],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=t_bound,
                    creationflags=NO_WIN,
                )
                if proc.returncode == 0 and (proc.stdout or "").strip():
                    raw = json.loads(proc.stdout)
                    if isinstance(raw, list):
                        entries = raw
                    elif isinstance(raw, dict):
                        entries = raw.get("threads") or raw.get("messages") or []
                    else:
                        entries = []
                    for entry in entries[:limit]:
                        if not isinstance(entry, dict):
                            continue
                        tid = str(entry.get("threadId") or entry.get("id") or "")
                        mid = str(entry.get("id") or tid)
                        snip = html_mod.unescape(str(entry.get("snippet") or entry.get("body") or ""))
                        subj = str(entry.get("subject") or snip[:90] or "")
                        live_hits.append(
                            {
                                "channel": "gmail",
                                "source": "gmail_cli",
                                "id": mid,
                                "thread_id": tid,
                                "timestamp": str(entry.get("date") or entry.get("timestamp") or ""),
                                "sender": _clip_clean(entry.get("from") or entry.get("sender") or "", 140),
                                "subject": _clip_clean(subj, 180),
                                "snippet": _clip_clean(snip, 300),
                                "url": f"https://mail.google.com/mail/u/0/#all/{tid}" if tid else "",
                            }
                        )
                    sources.append("gmail_cli")
                    live_status = "ok"
                else:
                    err_txt = (proc.stderr or proc.stdout or f"rc={proc.returncode}").strip()
                    live_status = f"unavailable: {_clip_clean(err_txt, 100)}"
            except subprocess.TimeoutExpired:
                live_status = "timeout"
            except Exception as exc:
                live_status = f"degraded: {_clip_clean(str(exc), 100)}"

    merged: List[Dict[str, Any]] = []
    seen_keys = set()
    for item in live_hits + local_hits:
        key = item.get("thread_id") or item.get("id") or f"{item.get('subject')}|{item.get('timestamp')}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        merged.append(item)
        if len(merged) >= limit:
            break

    return merged, {"ok": True, "sources": sources or ["none"], "live_status": live_status, "count": len(merged)}


def search_comms(
    cortex_dir: Path,
    query: str,
    *,
    channels: Optional[Sequence[str]] = None,
    limit: int = 8,
    live_fallback: bool = True,
    live_timeout: float = DEFAULT_LIVE_SEARCH_TIMEOUT_SEC,
    fast_only: bool = False,
) -> Dict[str, Any]:
    """Unified parallel cross-channel search across SMS/MMS/RCS, Fastmail, and Gmail."""
    t0 = time.perf_counter()
    q = (query or "").strip()
    lim = max(1, min(int(limit or 8), 30))
    valid_channels = ("messages", "fastmail", "gmail")
    if channels is None:
        req_channels = list(valid_channels)
    else:
        req_channels = [str(c).strip().lower() for c in channels if str(c).strip().lower() in valid_channels]
        if not req_channels:
            req_channels = list(valid_channels)

    out: Dict[str, Any] = {
        "query": q,
        "channels_requested": req_channels,
        "messages": [],
        "fastmail": [],
        "gmail": [],
        "total_hits": 0,
        "channel_status": {},
        "elapsed_ms": 0.0,
    }
    if not q:
        return out

    allow_host = _allow_host_comms_defaults(cortex_dir)
    t_bound = max(0.4, min(float(live_timeout), 2.4))

    def _run_channel(ch: str) -> Tuple[str, List[Dict[str, Any]], Dict[str, Any]]:
        try:
            if ch == "messages":
                items, st = _search_messages_channel(
                    q, lim, live_fallback=live_fallback, live_timeout=t_bound, allow_host_defaults=allow_host
                )
            elif ch == "fastmail":
                items, st = _search_fastmail_channel(
                    cortex_dir, q, lim, live_fallback=live_fallback, live_timeout=t_bound,
                    allow_host_defaults=allow_host, fast_only=fast_only
                )
            else:
                items, st = _search_gmail_channel(
                    cortex_dir, q, lim, live_fallback=live_fallback, live_timeout=t_bound,
                    allow_host_defaults=allow_host, fast_only=fast_only
                )
            return ch, items, st
        except Exception as exc:
            return ch, [], {"ok": False, "error": _clip_clean(str(exc), 140), "count": 0}

    if len(req_channels) == 1:
        ch, items, st = _run_channel(req_channels[0])
        out[ch] = items
        out["channel_status"][ch] = st
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(req_channels)) as pool:
            futs = [pool.submit(_run_channel, ch) for ch in req_channels]
            for fut in concurrent.futures.as_completed(futs):
                ch, items, st = fut.result()
                out[ch] = items
                out["channel_status"][ch] = st

    out["total_hits"] = len(out["messages"]) + len(out["fastmail"]) + len(out["gmail"])
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    return out


def recall_comms(cortex_dir: Path, query: str, limit_per_channel: int = 5) -> Dict[str, Any]:
    """Fast, timeout-bounded (<2s) comms recall helper embedded inside `cortex_recall`."""
    return search_comms(
        cortex_dir,
        query,
        channels=("messages", "fastmail", "gmail"),
        limit=max(1, min(int(limit_per_channel or 5), 15)),
        live_fallback=True,
        live_timeout=RECALL_LIVE_SEARCH_TIMEOUT_SEC,
        fast_only=True,
    )


# ===========================================================================
# 4. TOOL DEFINITIONS & UNIFIED DISPATCHER
# ===========================================================================

def _mk_tool(
    name: str,
    desc: str,
    props: Dict[str, Any],
    req: Optional[List[str]] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": props}
    if req:
        schema["required"] = req
    obj: Dict[str, Any] = {"name": name, "description": desc, "inputSchema": schema}
    obj["_meta"] = meta if meta is not None else {"ui": {"visibility": ["model", "app"]}}
    return obj


MESSAGES_TOOLS: List[Dict[str, Any]] = [
    _mk_tool(
        "open_messages_hub",
        "Open the interactive true #000000 OLED 3-pane Messages MCP App (Smart-Split People / Codes & Bots / Drafts / Archived, AI Draft banners, inline composer, and 4-node homelab-host/workstations/android-phone failover HUD).",
        {
            "bucket": {"type": "string", "enum": ["people", "codes_bots", "drafts", "archived", "all"]},
            "thread_key": {"type": "string", "description": "Optional thread_key to open immediately"},
        },
        meta={
            "ui": {"resourceUri": MESSAGES_APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Messages"},
                    {"type": "global", "title": "Messages"},
                ]
            },
        },
    ),
    _mk_tool(
        "messages_status",
        "Return live 4-node messages-mesh health, active libgm leader, SovereignDeck push freshness, and local SQLite/media mirror counts.",
        {},
    ),
    _mk_tool(
        "messages_list_threads",
        "List text threads by Smart-Split bucket (people, codes_bots, drafts, archived, all), unread state, protocol (rcs/sms/mms), or query.",
        {
            "bucket": {"type": "string", "enum": ["people", "codes_bots", "drafts", "archived", "all"]},
            "unread_only": {"type": "boolean"},
            "protocol": {"type": "string", "enum": ["rcs", "sms", "mms"]},
            "query": {"type": "string"},
            "limit": {"type": "integer"},
        },
    ),
    _mk_tool(
        "messages_get_thread",
        "Get metadata, participants, protocol, unread count, and active draft for a thread_key.",
        {"thread_key": {"type": "string"}},
        ["thread_key"],
    ),
    _mk_tool(
        "messages_list_messages",
        "Read chronological SMS/MMS/RCS message history (including reactions and mirrored media) for a thread_key.",
        {"thread_key": {"type": "string"}, "limit": {"type": "integer"}, "before_ts_ms": {"type": "integer"}},
        ["thread_key"],
    ),
    _mk_tool(
        "messages_search",
        "Sub-5ms FTS5 full-text search across all synced SMS, MMS, and RCS messages and contact names.",
        {"query": {"type": "string"}, "thread_key": {"type": "string"}, "protocol": {"type": "string"}, "limit": {"type": "integer"}},
        ["query"],
    ),
    _mk_tool(
        "messages_search_contacts",
        "Search contacts and known threads by display name or phone number.",
        {"query": {"type": "string"}, "limit": {"type": "integer"}},
        ["query"],
    ),
    _mk_tool(
        "messages_get_otp",
        "Grab the latest received 2FA/OTP verification code (optionally filtered by sender/service).",
        {"sender": {"type": "string"}, "max_age_s": {"type": "integer"}},
    ),
    _mk_tool(
        "messages_send",
        "Send an SMS, MMS, or RCS text (and optional local file attachment) via active libgm leader with automatic SovereignDeck fallback.",
        {"thread_key": {"type": "string"}, "phone": {"type": "string"}, "text": {"type": "string"}, "reply_to_id": {"type": "string"}, "file_path": {"type": "string"}},
    ),
    _mk_tool(
        "messages_stage_draft",
        "Stage a silent AI reply draft on a thread (visible in Drafts tab & inline orange AI Draft banner without sending).",
        {"thread_key": {"type": "string"}, "text": {"type": "string"}, "overwrite": {"type": "boolean"}, "clear": {"type": "boolean"}},
        ["thread_key"],
    ),
    _mk_tool(
        "messages_start_chat",
        "Start or resolve a 1:1 or RCS group conversation by E.164 phone number(s).",
        {"phone": {"type": "string"}, "phones": {"type": "array", "items": {"type": "string"}}, "group_name": {"type": "string"}},
    ),
    _mk_tool(
        "messages_react",
        "Add or remove an emoji reaction on an RCS/SMS message.",
        {"message_id": {"type": "string"}, "emoji": {"type": "string"}, "remove": {"type": "boolean"}},
        ["message_id", "emoji"],
    ),
    _mk_tool(
        "messages_update_thread",
        "Mark read/unread, move Smart-Split bucket (people/codes_bots/archived), pin, or mute a thread.",
        {
            "thread_key": {"type": "string"},
            "mark_read": {"type": "boolean"},
            "archived": {"type": "boolean"},
            "bucket": {"type": "string"},
            "pinned": {"type": "boolean"},
            "muted": {"type": "boolean"},
        },
        ["thread_key"],
    ),
    _mk_tool(
        "messages_download_media",
        "Resolve the locally mirrored file path and metadata for an attachment by SHA-256.",
        {"sha256": {"type": "string"}},
        ["sha256"],
    ),
    _mk_tool(
        "messages_sync_now",
        "Trigger immediate delta + SHA-256 media mirror sync across all configured mesh peers.",
        {},
    ),
    _mk_tool(
        "messages_failover_control",
        "Inspect, manually promote, or cleanly yield the active libgm failover lease on this node.",
        {"action": {"type": "string", "enum": ["status", "promote", "yield"]}},
        ["action"],
    ),
]

FASTMAIL_TOOLS: List[Dict[str, Any]] = [
    _mk_tool(
        "fastmail_status",
        "Check Fastmail JMAP connection status, primary account ID, username (you@example.com), and active JMAP capabilities.",
        {},
    ),
    _mk_tool(
        "fastmail_configure_token",
        "Verify a Fastmail JMAP API token (fmu1-...) against Fastmail first, then save it into 1Password Bot vault (`op://Bot/Fastmail/jmap_token`) without echoing the secret.",
        {"token": {"type": "string", "description": "Fastmail API token starting with fmu1-..."}},
        ["token"],
    ),
    _mk_tool(
        "fastmail_list_mailboxes",
        "List all Fastmail folders/mailboxes with unread and total email counts.",
        {},
    ),
    _mk_tool(
        "fastmail_search",
        "Search Fastmail messages via JMAP Email/query (text, from, to, subject, mailbox_id, unread_only).",
        {
            "text": {"type": "string", "description": "Full-text search across Fastmail."},
            "from": {"type": "string"},
            "to": {"type": "string"},
            "subject": {"type": "string"},
            "mailbox_id": {"type": "string", "description": "Optional JMAP mailbox ID."},
            "unread_only": {"type": "boolean", "default": False},
            "limit": {"type": "integer", "default": 15},
        },
    ),
    _mk_tool(
        "fastmail_read_thread",
        "Read full message bodies (plain text, or cleanly stripped HTML for HTML-only emails) of an email or entire thread in Fastmail by email_id or thread_id.",
        {"email_id": {"type": "string"}, "thread_id": {"type": "string"}},
    ),
    _mk_tool(
        "fastmail_create_draft",
        "Safely stage an email draft in Fastmail's Drafts mailbox using your Fastmail Identity (does not send externally).",
        {
            "to": {"type": "array", "items": {"type": "string"}, "description": "Recipient email addresses."},
            "subject": {"type": "string"},
            "body_text": {"type": "string"},
            "from": {"type": "string", "description": "Optional sender email address (defaults to primary Fastmail Identity)."},
            "cc": {"type": "array", "items": {"type": "string"}, "description": "Optional CC email addresses."},
            "bcc": {"type": "array", "items": {"type": "string"}, "description": "Optional BCC email addresses."},
            "in_reply_to": {"type": "string", "description": "Optional RFC Message-ID header when replying."},
            "references": {"type": "array", "items": {"type": "string"}, "description": "Optional RFC References Message-ID list for threading."},
        },
        ["to", "subject", "body_text"],
    ),
    _mk_tool(
        "fastmail_triage",
        "Triage one or more Fastmail messages: mark read/unread, flag/unflag, archive, trash, or move to a target mailbox.",
        {
            "email_ids": {"type": "array", "items": {"type": "string"}, "description": "List of JMAP email IDs to update."},
            "action": {"type": "string", "enum": ["read", "unread", "flag", "unflag", "archive", "trash", "move"], "description": "Triage operation to apply."},
            "mailbox_id": {"type": "string", "description": "Destination mailbox ID when action is 'move'."},
            "mailbox_name": {"type": "string", "description": "Optional destination mailbox name (case-insensitive) when action is 'move' and mailbox_id is omitted."},
        },
        ["email_ids", "action"],
    ),
]

COMMS_SEARCH_TOOLS: List[Dict[str, Any]] = [
    _mk_tool(
        "cortex_comms_search",
        "Unified cross-channel search across SMS/MMS/RCS texts (local messages.db FTS5 + messagesd), Fastmail (local life_os.db FTS + live JMAP), and Gmail (local life_os.db FTS + read-only gmail CLI) with <2.5s timeout bounds.",
        {
            "query": {"type": "string", "description": "Search keywords, sender, or topic."},
            "channels": {
                "type": "array",
                "items": {"type": "string", "enum": ["messages", "fastmail", "gmail"]},
                "default": ["messages", "fastmail", "gmail"],
                "description": "Channels to search (defaults to all three).",
            },
            "limit": {"type": "integer", "default": 8, "description": "Maximum hits per channel (1-30)."},
            "live_fallback": {
                "type": "boolean",
                "default": True,
                "description": "Allow timeout-bounded (<2.5s) live Fastmail JMAP / Gmail CLI / messagesd queries in addition to local SQLite FTS.",
            },
        },
        ["query"],
    ),
]

TOOLS: List[Dict[str, Any]] = MESSAGES_TOOLS + FASTMAIL_TOOLS + COMMS_SEARCH_TOOLS
MESSAGES_TOOL_NAMES = {t["name"] for t in MESSAGES_TOOLS}
FASTMAIL_TOOL_NAMES = {t["name"] for t in FASTMAIL_TOOLS}
COMMS_SEARCH_TOOL_NAMES = {t["name"] for t in COMMS_SEARCH_TOOLS}
TOOL_NAMES = MESSAGES_TOOL_NAMES | FASTMAIL_TOOL_NAMES | COMMS_SEARCH_TOOL_NAMES

READ_ONLY_TOOL_NAMES = {
    "cortex_comms_search",
    "open_messages_hub",
    "messages_status",
    "messages_list_threads",
    "messages_get_thread",
    "messages_list_messages",
    "messages_search",
    "messages_search_contacts",
    "messages_get_otp",
    "messages_download_media",
    "fastmail_status",
    "fastmail_list_mailboxes",
    "fastmail_search",
    "fastmail_read_thread",
}


def handle_tool(name: str, args: Dict[str, Any], cortex_dir: Path) -> Tuple[Any, bool]:
    if name in MESSAGES_TOOL_NAMES:
        return dispatch_messages_tool(name, args)
    if name in FASTMAIL_TOOL_NAMES:
        return dispatch_fastmail_tool(name, args)
    if name == "cortex_comms_search":
        res = search_comms(
            cortex_dir,
            str(args.get("query") or ""),
            channels=args.get("channels"),
            limit=int(args.get("limit", 8)),
            live_fallback=bool(args.get("live_fallback", True)),
        )
        return res, False
    raise ValueError(f"Unknown comms tool: {name}")
