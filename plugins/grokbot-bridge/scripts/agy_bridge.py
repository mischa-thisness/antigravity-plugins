#!/usr/bin/env python3
"""
Antigravity <-> Grok Bot Sovereign Bridge Core & CLI (`agy-bridge` v1.0.0).

Pure Python 3.9+ stdlib (zero external dependencies), 100% cross-platform (Windows 11 + macOS).
Provides:
  - ask             : Run Antigravity (`agy -p`) locally or on a mesh peer via Peer Mesh daemon (:18789/:8443)
                      with full installed plugin & custom-skill loading, multi-turn conversation_id, and optional --async.
  - skill           : Invoke any installed Antigravity custom skill by name (`deep-research`, `council`, `life-os`, etc.).
  - deep-research   : Run Antigravity `/deep-research`, Google `gemini-api` managed Deep Research
                      (`deep-research-max-preview-04-2026` / `deep-research-preview-04-2026`), or `both`,
                      with detached async execution, SQLite job tracking, Cortex artifact indexing, and
                      automatic Standard Webhooks HMAC-SHA256 push callback to Grok Bot on completion.
  - open            : Open an interactive Antigravity conversation (Remote Control URL, local terminal tab, or desktop app).
  - jobs / job-status / job-cancel : Inspect or terminate async Antigravity / Deep Research jobs.
  - catalog         : Live inventory of all installed plugins, custom skills, MCP servers, and models.
  - cortex          : Fast direct FTS5 search, memory store (with peer sync), and artifact search on shared cortex.db.
  - life            : Fast direct briefing, FTS5 search, and action upsert on shared life_os.db.
  - notify-grokbot  : Send a Standard Webhooks (HMAC-SHA256) payload to a configured Grok Bot Webhook Routine.
  - open-grokbot    : Launch a `grokbot://app/v1/prompt` deep link locally or on a mesh peer.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from mesh_peer_policy import find_mesh_credential, require_mesh_peer_url, resolve_peer_name  # noqa: E402
from private_files import connect_private, open_private, private_dir, write_private_text  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

BRIDGE_VERSION = "1.0.0"
IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"

BRIDGE_DIR = Path(os.environ.get("ANTIGRAVITY_BRIDGE_DIR", str(Path.home() / ".config" / "antigravity-bridge")))
JOBS_DB = BRIDGE_DIR / "jobs.db"
WEBHOOKS_FILE = BRIDGE_DIR / "webhooks.json"
WEBHOOK_SECRETS_FILE = BRIDGE_DIR / "webhook_secrets.json"
BRIDGE_CONFIG_FILE = BRIDGE_DIR / "config.json"
TOKEN_FILE = BRIDGE_DIR / "token"
READ_TOKEN_FILE = BRIDGE_DIR / "read_token"
REPORTS_DIR = BRIDGE_DIR / "reports"

MESH_DIR = Path.home() / ".config" / "antigravity-mesh"
MESH_PEERS_FILE = MESH_DIR / "peers.json"
MESH_TOKEN_FILE = MESH_DIR / "token"

GEMINI_CONFIG_DIR = Path.home() / ".gemini" / "config"
PLUGINS_DIR = GEMINI_CONFIG_DIR / "plugins"
SKILLS_DIR = GEMINI_CONFIG_DIR / "skills"
CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", str(Path.home() / ".gemini" / "cortex")))
CORTEX_DB = CORTEX_DIR / "cortex.db"
LIFE_OS_DB = CORTEX_DIR / "life_os.db"

SECRET_PATTERNS = [
    re.compile(r"(Authorization\s*:\s*Bearer\s+)[^\s\"']+", re.IGNORECASE),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]{16,}", re.IGNORECASE),
    re.compile(r"\b(?:ops_eyJ[A-Za-z0-9_\-]{16,}|whsec_[A-Za-z0-9+/=_\-]{12,}|crsr_[0-9a-fA-F]{24,}|agy_mcp_[A-Za-z0-9_\-]{20,}|AIza[0-9A-Za-z_\-]{25,}|gh[pousr]_[A-Za-z0-9]{16,}|sk-[A-Za-z0-9_\-]{20,}|tskey-[A-Za-z0-9_\-]{16,})"),
]


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_bridge_config() -> Dict[str, Any]:
    """Load optional per-machine runtime config from ~/.config/antigravity-bridge/config.json."""
    cfg: Dict[str, Any] = {}
    if BRIDGE_CONFIG_FILE.exists():
        try:
            loaded = json.loads(BRIDGE_CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception:
            pass
    if os.environ.get("ANTIGRAVITY_BRIDGE_PRIMARY_URL"):
        cfg["primary_funnel_url"] = os.environ["ANTIGRAVITY_BRIDGE_PRIMARY_URL"].strip().rstrip("/")
    if os.environ.get("ANTIGRAVITY_BRIDGE_SECONDARY_URL"):
        cfg["secondary_custom_url"] = os.environ["ANTIGRAVITY_BRIDGE_SECONDARY_URL"].strip().rstrip("/")
    if os.environ.get("ANTIGRAVITY_BRIDGE_PRIMARY_NODE"):
        cfg["primary_node"] = os.environ["ANTIGRAVITY_BRIDGE_PRIMARY_NODE"].strip()
    if os.environ.get("ANTIGRAVITY_BRIDGE_GROK_CLI_NODE"):
        cfg["grok_cli_node"] = os.environ["ANTIGRAVITY_BRIDGE_GROK_CLI_NODE"].strip()
    return cfg


# ---------------------------------------------------------------------------
# Agent permission & approval policy
# ---------------------------------------------------------------------------
# Requests that reach the bridge through antigravity-mcp come from another assistant (Grok Bot),
# which reads web pages and posts and can be steered by them. Agent runs started that way always
# keep the host's permission checks. Only runs typed into the local `agy-bridge` CLI may bypass
# them, and only after an explicit opt-in.

SKIP_PERMISSIONS_FLAG = "--dangerously-skip-permissions"
ORIGIN_CLI = "cli"
ORIGIN_MCP_STDIO = "mcp-stdio"
ORIGIN_MCP_HTTP = "mcp-http"
PENDING_APPROVAL = "pending_approval"
APPROVAL_TTL_SECONDS = 24 * 3600
MESH_PERMISSION_FEATURE = "agy_permission_mode"


def cli_skip_permissions_enabled() -> bool:
    """True only when the user opted in to permission bypass for runs typed into the local CLI."""
    env_val = os.environ.get("AGY_BRIDGE_SKIP_PERMISSIONS", "").strip().lower()
    if env_val:
        return env_val == "cli"
    return load_bridge_config().get("cli_skip_permissions") is True


def skip_permissions_for_origin(origin: str) -> bool:
    """Bridge-originated (MCP) runs never bypass permission checks; CLI runs only with the opt-in."""
    return origin == ORIGIN_CLI and cli_skip_permissions_enabled()


def remote_agent_approval_required() -> bool:
    """Agent tools called over the HTTP transport wait for local approval unless switched off."""
    env_val = os.environ.get("ANTIGRAVITY_BRIDGE_AGENT_APPROVAL", "").strip().lower()
    val = env_val or str(load_bridge_config().get("remote_agent_approval") or "required").strip().lower()
    return val not in ("off", "false", "0", "none", "disabled")


def agent_over_funnel_allowed() -> bool:
    """Agent-scope access through a public Tailscale Funnel stays off unless explicitly enabled."""
    return load_bridge_config().get("allow_agent_over_funnel") is True


def cors_allowed_origins() -> frozenset:
    """Browser origins allowed to call the HTTP transport (none by default; "*" is never honoured)."""
    env_val = os.environ.get("ANTIGRAVITY_BRIDGE_CORS_ORIGINS", "").strip()
    if env_val:
        raw: Any = env_val.split(",")
    else:
        raw = load_bridge_config().get("cors_allowed_origins") or []
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, (list, tuple)):
        return frozenset()
    return frozenset(o for o in (str(x).strip().rstrip("/") for x in raw) if o and o != "*")


def agent_rate_limit_per_hour() -> int:
    """Max agent launches per hour accepted from MCP clients (0 disables the limit)."""
    try:
        return max(0, int(load_bridge_config().get("agent_rate_limit_per_hour", 20)))
    except (TypeError, ValueError):
        return 20


def self_host() -> str:
    if MESH_PEERS_FILE.exists():
        try:
            d = json.loads(MESH_PEERS_FILE.read_text(encoding="utf-8"))
            if d.get("self"):
                return str(d["self"]).strip()
        except Exception:
            pass
    return socket.gethostname().split(".")[0].lower()


def redact(text: Optional[str]) -> str:
    if not text:
        return ""
    out = str(text)
    for tok_path in (TOKEN_FILE, MESH_TOKEN_FILE, MESH_TOKEN_FILE.with_name("client_key")):
        try:
            if tok_path.exists():
                t = tok_path.read_text(encoding="utf-8").strip()
                if t and len(t) >= 12 and t in out:
                    out = out.replace(t, "[REDACTED_TOKEN]")
        except Exception:
            pass
    for pat in SECRET_PATTERNS:
        if pat.groups >= 1:
            out = pat.sub(r"\1[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


def enriched_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    home = str(Path.home())
    if IS_WINDOWS:
        py_dir = str(Path(sys.executable).resolve().parent)
        prepend = [
            rf"{home}\.local\bin",
            rf"{home}\AppData\Local\agy\bin",
            py_dir,
            rf"{py_dir}\Scripts",
            rf"{home}\AppData\Local\Microsoft\WinGet\Links",
            r"C:\Program Files\nodejs",
            r"C:\Program Files\Git\cmd",
            r"C:\Program Files\Tailscale",
        ]
        cur = [p for p in env.get("PATH", "").split(";") if p]
        env["PATH"] = ";".join(dict.fromkeys(prepend + cur))
    else:
        prepend = [
            f"{home}/.local/bin",
            "/opt/homebrew/bin",
            "/opt/homebrew/sbin",
            "/usr/local/bin",
        ]
        cur = [p for p in env.get("PATH", "/usr/bin:/bin").split(":") if p]
        env["PATH"] = ":".join(dict.fromkeys(prepend + cur))
    if extra:
        for k, v in extra.items():
            env[str(k)] = str(v)
    return env


def find_bin(name: str, env: Optional[Dict[str, str]] = None) -> Optional[str]:
    e = env or enriched_env()
    found = shutil.which(name, path=e.get("PATH"))
    if found:
        return found
    home = Path.home()
    candidates: List[Path] = []
    if IS_WINDOWS:
        candidates = [
            home / ".local" / "bin" / f"{name}.exe",
            home / ".local" / "bin" / f"{name}.cmd",
            home / "AppData" / "Local" / "agy" / "bin" / f"{name}.exe",
            home / ".gemini" / "bin" / f"{name}.exe",
        ]
    else:
        candidates = [
            home / ".local" / "bin" / name,
            Path("/opt/homebrew/bin") / name,
            Path("/usr/local/bin") / name,
        ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def no_window_kwargs() -> Dict[str, Any]:
    if IS_WINDOWS and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def detached_kwargs() -> Dict[str, Any]:
    if IS_WINDOWS:
        flags = 0
        for attr in ("CREATE_NO_WINDOW", "DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP"):
            flags |= getattr(subprocess, attr, 0)
        return {"creationflags": flags}
    return {"start_new_session": True}


# ---------------------------------------------------------------------------
# SQLite Jobs Store
# ---------------------------------------------------------------------------

def init_jobs_db() -> sqlite3.Connection:
    private_dir(BRIDGE_DIR)
    private_dir(REPORTS_DIR)
    conn = connect_private(JOBS_DB, timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            engine TEXT NOT NULL DEFAULT 'agy',
            node TEXT NOT NULL DEFAULT '',
            prompt TEXT NOT NULL DEFAULT '',
            skill TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            effort TEXT NOT NULL DEFAULT '',
            conversation_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            finished_at TEXT DEFAULT NULL,
            duration_ms INTEGER DEFAULT NULL,
            report_path TEXT NOT NULL DEFAULT '',
            remote_url TEXT NOT NULL DEFAULT '',
            response TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            webhook_routine TEXT NOT NULL DEFAULT '',
            webhook_sent INTEGER NOT NULL DEFAULT 0,
            pid INTEGER DEFAULT NULL,
            meta_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
        CREATE TABLE IF NOT EXISTS bridge_events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            direction TEXT NOT NULL,
            channel TEXT NOT NULL,
            action TEXT NOT NULL,
            status TEXT NOT NULL,
            duration_ms INTEGER DEFAULT NULL,
            actor TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            detail_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_bridge_events_ts ON bridge_events(ts DESC);
        """
    )
    conn.commit()
    return conn


def log_bridge_event(
    direction: str,
    channel: str,
    action: str,
    status: str,
    *,
    duration_ms: Optional[int] = None,
    actor: str = "",
    summary: str = "",
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        conn = init_jobs_db()
        try:
            conn.execute(
                """
                INSERT INTO bridge_events (ts, direction, channel, action, status, duration_ms, actor, summary, detail_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utc_now(),
                    direction,
                    channel,
                    action,
                    status,
                    duration_ms,
                    actor,
                    redact(summary)[:500],
                    redact(json.dumps(detail or {}, ensure_ascii=False))[:4000],
                ),
            )
            conn.execute(
                "DELETE FROM bridge_events WHERE seq NOT IN (SELECT seq FROM bridge_events ORDER BY seq DESC LIMIT 2000)"
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def list_bridge_events(limit: int = 40, direction: str = "") -> List[Dict[str, Any]]:
    conn = init_jobs_db()
    try:
        lim = max(1, min(int(limit), 200))
        if direction:
            rows = conn.execute(
                "SELECT * FROM bridge_events WHERE direction = ? ORDER BY seq DESC LIMIT ?",
                (direction, lim),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM bridge_events ORDER BY seq DESC LIMIT ?",
                (lim,),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _pid_is_alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        pid_int = int(pid)
        if pid_int <= 0:
            return False
        if IS_WINDOWS:
            r = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid_int}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=4,
                **no_window_kwargs(),
            )
            return f'"{pid_int}"' in (r.stdout or "")
        os.kill(pid_int, 0)
        return True
    except Exception:
        return False


def recent_mesh_grokbot_events(limit: int = 30) -> List[Dict[str, Any]]:
    """Read Grok Bot-originated Peer Mesh activity rows from local ~/.config/antigravity-mesh/activity.db."""
    mesh_db = MESH_DIR / "activity.db"
    if not mesh_db.exists():
        return []
    try:
        conn = sqlite3.connect(f"file:{mesh_db}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT seq, id, started_at, finished_at, duration_ms, kind, category, source_peer, client,
                   status, returncode, summary, stdout_preview, stderr_preview
            FROM events
            WHERE source_peer LIKE 'grokbot%' OR source_peer LIKE 'unverified:grokbot%' OR client IN ('agy-bridge', 'grokbot-mcp')
            ORDER BY seq DESC LIMIT ?
            """,
            (max(1, min(int(limit), 100)),),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []


def collect_local_monitor_data(event_limit: int = 80, job_limit: int = 40) -> Dict[str, Any]:
    """Fast local SQLite snapshot of jobs, bidirectional events, webhooks, and Peer Mesh Grok Bot rows."""
    conn = init_jobs_db()
    try:
        jobs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(job_limit), 100)),),
            ).fetchall()
        ]
        events = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM bridge_events ORDER BY seq DESC LIMIT ?",
                (max(1, min(int(event_limit), 200)),),
            ).fetchall()
        ]
        counts_rows = conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall()
        job_counts = {str(r[0]): int(r[1]) for r in counts_rows}
        dir_rows = conn.execute("SELECT direction, COUNT(*) FROM bridge_events GROUP BY direction").fetchall()
        event_counts = {str(r[0]): int(r[1]) for r in dir_rows}
    finally:
        conn.close()

    active_jobs: List[Dict[str, Any]] = []
    recent_jobs: List[Dict[str, Any]] = []
    for j in jobs:
        if j.get("status") in ("running", "queued"):
            j["pid_alive"] = _pid_is_alive(j.get("pid"))
            active_jobs.append(j)
        else:
            # Trim giant responses in snapshot while keeping generous preview
            if len(j.get("response") or "") > 12000:
                j["response"] = j["response"][:12000] + "\n...[truncated in monitor preview; see report file]"
            recent_jobs.append(j)

    wh_cfg = load_webhooks_config()
    routines = {
        k: {
            "url": v.get("url", ""),
            "has_secret": bool(v.get("has_local_secret") or v.get("secret_op_ref") or v.get("bearer_op_ref")),
            "op_ref": v.get("secret_op_ref") or v.get("bearer_op_ref") or "",
            "updated_at": v.get("updated_at", ""),
        }
        for k, v in (wh_cfg.get("routines") or {}).items()
    }

    return {
        "ok": True,
        "host": self_host(),
        "bridge_version": BRIDGE_VERSION,
        "fetched_at": utc_now(),
        "remote_control_instance": remote_control_instance_name("local"),
        "active_jobs": active_jobs,
        "recent_jobs": recent_jobs,
        "events": events,
        "mesh_grokbot_events": recent_mesh_grokbot_events(limit=30),
        "job_counts": job_counts,
        "event_counts": event_counts,
        "webhook_default": wh_cfg.get("default", "inbox"),
        "webhook_routines": routines,
    }


EFFORT_SUFFIX_RE = re.compile(r"-(?:low|medium|high|xhigh|max)$", re.IGNORECASE)


def effective_effort(model: str, effort: str) -> str:
    """Avoid `agy` CLI conflict when --model already encodes effort (e.g. gemini-4-neon-xhigh)."""
    m = (model or "").strip()
    e = (effort or "").strip()
    if m and EFFORT_SUFFIX_RE.search(m):
        return ""
    return e


def job_create(
    kind: str,
    prompt: str,
    *,
    engine: str = "agy",
    node: str = "",
    skill: str = "",
    model: str = "",
    effort: str = "",
    conversation_id: str = "",
    webhook_routine: str = "",
    meta: Optional[Dict[str, Any]] = None,
    status: str = "queued",
) -> str:
    job_id = f"agyjob-{uuid.uuid4().hex[:10]}"
    now = utc_now()
    conn = init_jobs_db()
    try:
        conn.execute(
            """
            INSERT INTO jobs (id, kind, engine, node, prompt, skill, model, effort, conversation_id,
                              status, created_at, updated_at, webhook_routine, meta_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                kind,
                engine,
                node or self_host(),
                redact(prompt)[:8000],
                skill,
                model,
                effort,
                conversation_id,
                status if status in ("queued", PENDING_APPROVAL) else "queued",
                now,
                now,
                webhook_routine,
                json.dumps(meta or {}, ensure_ascii=False),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return job_id


def job_update(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = utc_now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [job_id]
    conn = init_jobs_db()
    try:
        conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", vals)
        conn.commit()
    finally:
        conn.close()


def job_get(job_id: str) -> Optional[Dict[str, Any]]:
    conn = init_jobs_db()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def jobs_list(limit: int = 20, status: str = "") -> List[Dict[str, Any]]:
    conn = init_jobs_db()
    try:
        if status:
            rows = conn.execute(
                "SELECT id, kind, engine, node, skill, model, conversation_id, status, created_at, finished_at, duration_ms, report_path, remote_url, webhook_sent, substr(prompt,1,160) AS prompt_preview, substr(error,1,200) AS error_preview FROM jobs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, max(1, min(limit, 100))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, kind, engine, node, skill, model, conversation_id, status, created_at, finished_at, duration_ms, report_path, remote_url, webhook_sent, substr(prompt,1,160) AS prompt_preview, substr(error,1,200) AS error_preview FROM jobs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def job_cancel(job_id: str) -> Dict[str, Any]:
    row = job_get(job_id)
    if not row:
        return {"ok": False, "error": f"Job not found: {job_id}"}
    if row["status"] in ("completed", "failed", "cancelled"):
        return {"ok": True, "already_terminal": True, "status": row["status"], "job_id": job_id}
    pid = row.get("pid")
    killed = False
    if pid:
        try:
            if IS_WINDOWS:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True,
                    timeout=10,
                    **no_window_kwargs(),
                )
                killed = True
            else:
                os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
                killed = True
        except Exception:
            try:
                os.kill(int(pid), signal.SIGTERM)
                killed = True
            except Exception:
                pass
    job_update(job_id, status="cancelled", finished_at=utc_now(), error="Cancelled by user")
    return {"ok": True, "job_id": job_id, "killed": killed, "status": "cancelled"}


def _job_age_seconds(row: Dict[str, Any]) -> float:
    try:
        created = datetime.strptime(str(row.get("created_at") or ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return float("inf")
    return (datetime.now(timezone.utc) - created).total_seconds()


def pending_approvals(limit: int = 50) -> List[Dict[str, Any]]:
    """Jobs waiting for approval, with the FULL prompt and target: approving runs all of it, not a preview."""
    out: List[Dict[str, Any]] = []
    for j in jobs_list(limit=limit, status=PENDING_APPROVAL):
        full = job_get(str(j.get("id") or "")) or {}
        try:
            meta = json.loads(full.get("meta_json") or "{}")
        except ValueError:
            meta = {}
        j.pop("prompt_preview", None)
        j["prompt"] = full.get("prompt") or ""
        j["prompt_chars"] = len(j["prompt"])
        j["cwd"] = str(meta.get("cwd") or "") if isinstance(meta, dict) else ""
        j["origin"] = str(meta.get("origin") or "") if isinstance(meta, dict) else ""
        out.append(j)
    return out


def job_approve(job_id: str) -> Dict[str, Any]:
    """Local, out-of-band approval of an agent job requested over the remote MCP transport."""
    row = job_get(job_id)
    if not row:
        return {"ok": False, "error": f"Job not found: {job_id}"}
    if row["status"] != PENDING_APPROVAL:
        return {"ok": False, "job_id": job_id, "status": row["status"], "error": "Job is not waiting for approval"}
    if _job_age_seconds(row) > APPROVAL_TTL_SECONDS:
        job_update(job_id, status="cancelled", finished_at=utc_now(), error="Approval request expired")
        return {"ok": False, "job_id": job_id, "status": "cancelled", "error": "Approval request expired (older than 24h)"}
    job_update(job_id, status="queued")
    log_bridge_event("local", "agy-bridge", "job_approve", "ok", actor="user", summary=f"Approved {row['kind']} job {job_id}")
    out = spawn_async_job(job_id)
    out["approved"] = True
    return out


def job_deny(job_id: str) -> Dict[str, Any]:
    row = job_get(job_id)
    if not row:
        return {"ok": False, "error": f"Job not found: {job_id}"}
    if row["status"] != PENDING_APPROVAL:
        return {"ok": False, "job_id": job_id, "status": row["status"], "error": "Job is not waiting for approval"}
    job_update(job_id, status="cancelled", finished_at=utc_now(), error="Denied by user")
    log_bridge_event("local", "agy-bridge", "job_deny", "ok", actor="user", summary=f"Denied {row['kind']} job {job_id}")
    return {"ok": True, "job_id": job_id, "status": "cancelled", "denied": True}


# ---------------------------------------------------------------------------
# Peer Mesh Client Helper
# ---------------------------------------------------------------------------

def _mesh_token() -> str:
    """This machine's scoped mesh client key (client_key / PEER_MESH_KEY) or the shared mesh token."""
    return find_mesh_credential(MESH_TOKEN_FILE)[0]


def _mesh_peers() -> Dict[str, Any]:
    if MESH_PEERS_FILE.exists():
        try:
            return json.loads(MESH_PEERS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"self": self_host(), "port": 18789, "peers": {}}


def _peer_is_darwin(peer_name: str) -> bool:
    peers = (_mesh_peers().get("peers") or {})
    meta = peers.get(peer_name) or {}
    return str(meta.get("os") or "").lower() in ("darwin", "macos", "mac")


def _resolve_node_endpoint(node: str) -> Tuple[str, str, bool]:
    """Return (canonical_node_name, base_url, is_local)."""
    cfg = _mesh_peers()
    bcfg = load_bridge_config()
    me = cfg.get("self") or self_host()
    target = (node or "").strip().lower()
    if not target or target in ("local", "self", me.lower()):
        port = int(cfg.get("port", 18789))
        return me, f"http://127.0.0.1:{port}", True
    aliases = {str(k).lower(): str(v) for k, v in (bcfg.get("node_aliases") or {}).items()}
    if target in aliases:
        target = aliases[target]
    if target.lower() == me.lower():
        port = int(cfg.get("port", 18789))
        return me, f"http://127.0.0.1:{port}", True
    peers = cfg.get("peers") or {}
    # Same rule as the Peer Mesh MCP and mesh-watch: exact (case-insensitive) names, never a substring.
    target = resolve_peer_name(peers, target)
    peer_meta = peers.get(target)
    if not isinstance(peer_meta, dict) or not peer_meta.get("url"):
        raise ValueError(f"Mesh peer '{target}' has no daemon url. Known peers: {list(peers.keys())}")
    return target, require_mesh_peer_url(str(peer_meta["url"]), peer_meta, target), False


def _http_json(
    url: str,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 120,
) -> Dict[str, Any]:
    req_headers = {"Accept": "application/json", "User-Agent": f"agy-bridge/{BRIDGE_VERSION}"}
    if headers:
        req_headers.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {"ok": True}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            err_obj = json.loads(raw)
        except Exception:
            err_obj = {"raw": raw[:2000]}
        return {"ok": False, "http_status": e.code, "error": f"HTTP {e.code}: {e.reason}", "detail": err_obj}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def mesh_post(node: str, path: str, body: Dict[str, Any], timeout: int = 240, client: str = "agy-bridge") -> Dict[str, Any]:
    cname, base, _ = _resolve_node_endpoint(node)
    tok = _mesh_token()
    if not tok:
        return {"ok": False, "error": f"Peer Mesh token missing at {MESH_TOKEN_FILE}"}
    headers = {
        "Authorization": f"Bearer {tok}",
        "X-Mesh-From": f"grokbot@{self_host()}",
        "X-Mesh-Client": client,
    }
    res = _http_json(f"{base}{path}", method="POST", body=body, headers=headers, timeout=timeout)
    res.setdefault("node", cname)
    return res


def mesh_get(node: str, path: str, timeout: int = 15) -> Dict[str, Any]:
    cname, base, _ = _resolve_node_endpoint(node)
    tok = _mesh_token()
    headers = {"X-Mesh-From": f"grokbot@{self_host()}", "X-Mesh-Client": "agy-bridge"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    res = _http_json(f"{base}{path}", method="GET", headers=headers, timeout=timeout)
    res.setdefault("node", cname)
    return res


_PERMISSION_FEATURE_CACHE: Dict[str, float] = {}


def peer_honors_permission_mode(node: str) -> bool:
    """True when the node's Peer Mesh daemon advertises that /v1/agy honours "skip_permissions": false."""
    cname, _, _ = _resolve_node_endpoint(node)
    if _PERMISSION_FEATURE_CACHE.get(cname, 0.0) > time.time():
        return True
    res = mesh_get(cname, "/healthz", timeout=6)
    feats = res.get("features")
    if isinstance(feats, list) and MESH_PERMISSION_FEATURE in feats:
        _PERMISSION_FEATURE_CACHE[cname] = time.time() + 300.0
        return True
    return False


# ---------------------------------------------------------------------------
# Remote Control Instance Name & Links
# ---------------------------------------------------------------------------

def remote_control_instance_name(node: str = "") -> str:
    cname, _, is_local = _resolve_node_endpoint(node)
    if is_local:
        cfg_path = GEMINI_CONFIG_DIR / "config.json"
        if cfg_path.exists():
            try:
                d = json.loads(cfg_path.read_text(encoding="utf-8"))
                name = (d.get("userSettings") or {}).get("cliRemoteControlHostname")
                if name:
                    return str(name)
            except Exception:
                pass
    return f"{cname}-cli" if _peer_is_darwin(cname) else cname


def remote_control_hint(node: str = "", conversation_id: str = "") -> Dict[str, str]:
    inst = remote_control_instance_name(node)
    return {
        "instance_name": inst,
        "dashboard_url": "https://antigravity.google.com",
        "resume_command": f"agy --resume {conversation_id}" if conversation_id else "agy --continue",
        "note": f"Open https://antigravity.google.com and select instance '{inst}' to view/continue this CLI conversation live.",
    }


# ---------------------------------------------------------------------------
# Core Antigravity Invocation (`ask` & `skill`)
# ---------------------------------------------------------------------------

def build_agy_command(agy_bin: str, prompt: str, *, skip_permissions: bool = False) -> List[str]:
    """Base `agy` argv. The permission bypass flag is added only when the caller's policy allows it."""
    cmd = [agy_bin, "-p", prompt, "--output-format", "json"]
    if skip_permissions:
        cmd.append(SKIP_PERMISSIONS_FLAG)
    return cmd


def _run_agy_direct(
    prompt: str,
    *,
    model: str = "",
    effort: str = "",
    conversation_id: str = "",
    continue_last: bool = False,
    cwd: str = "",
    add_dirs: Optional[List[str]] = None,
    timeout: int = 600,
    skip_permissions: bool = False,
) -> Dict[str, Any]:
    env = enriched_env()
    agy_bin = find_bin("agy", env)
    if not agy_bin:
        return {"ok": False, "error": "agy binary not found in PATH"}
    cmd = build_agy_command(agy_bin, prompt, skip_permissions=skip_permissions)
    if conversation_id:
        cmd.extend(["--conversation", conversation_id])
    elif continue_last:
        cmd.append("--continue")
    if model:
        cmd.extend(["--model", model])
    eff = effective_effort(model, effort)
    if eff:
        cmd.extend(["--effort", eff])
    for d in add_dirs or []:
        if d:
            cmd.extend(["--add-dir", str(d)])
    run_cwd = cwd or str(Path.home())
    if not os.path.isdir(run_cwd):
        return {"ok": False, "error": f"cwd does not exist: {run_cwd}"}

    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=run_cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **no_window_kwargs(),
        )
    except subprocess.TimeoutExpired as e:
        return {
            "ok": False,
            "error": f"agy timed out after {timeout}s",
            "duration_ms": int((time.time() - t0) * 1000),
            "stdout": redact((e.stdout or "")[-4000:] if isinstance(e.stdout, str) else ""),
        }

    dur_ms = int((time.time() - t0) * 1000)
    stdout_s = (proc.stdout or "").strip()
    stderr_s = (proc.stderr or "").strip()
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

    if isinstance(parsed, dict):
        conv = str(parsed.get("conversation_id") or conversation_id or "")
        resp_text = str(parsed.get("response") or parsed.get("result") or "")
        return {
            "ok": proc.returncode == 0 and str(parsed.get("status", "SUCCESS")).upper() == "SUCCESS",
            "node": self_host(),
            "via": "direct-agy",
            "conversation_id": conv,
            "status": parsed.get("status", "SUCCESS" if proc.returncode == 0 else "ERROR"),
            "response": redact(resp_text),
            "duration_ms": dur_ms,
            "usage": parsed.get("usage"),
            "remote_control": remote_control_hint(self_host(), conv),
            "stderr": redact(stderr_s[-2000:]) if proc.returncode != 0 else "",
        }
    return {
        "ok": proc.returncode == 0,
        "node": self_host(),
        "via": "direct-agy",
        "conversation_id": conversation_id,
        "response": redact(stdout_s),
        "duration_ms": dur_ms,
        "stderr": redact(stderr_s[-2000:]) if stderr_s else "",
    }


def run_ask(
    prompt: str,
    *,
    node: str = "",
    model: str = "",
    effort: str = "",
    conversation_id: str = "",
    continue_last: bool = False,
    cwd: str = "",
    add_dirs: Optional[List[str]] = None,
    timeout: int = 300,
    prefer_mesh: bool = True,
    skip_permissions: bool = False,
) -> Dict[str, Any]:
    """
    Run an Antigravity agent prompt on `node`. `skip_permissions` defaults to False: the agent keeps
    the host's permission checks unless the caller's policy (see skip_permissions_for_origin)
    explicitly allows the bypass.
    """
    cname, _, is_local = _resolve_node_endpoint(node)
    use_mesh = prefer_mesh and timeout <= 580
    if use_mesh and not skip_permissions and not peer_honors_permission_mode(cname):
        # An older Peer Mesh daemon would ignore the request and bypass permissions anyway.
        if not is_local:
            return {
                "ok": False,
                "node": cname,
                "error": (
                    f"Peer Mesh daemon on '{cname}' is unreachable or too old to run agents with permission checks on. "
                    "Update the peer-mesh plugin on that node."
                ),
            }
        use_mesh = False
    if use_mesh:
        body: Dict[str, Any] = {
            "prompt": prompt,
            "timeout": min(max(timeout, 15), 580),
            "skip_permissions": bool(skip_permissions),
        }
        if model:
            body["model"] = model
        eff = effective_effort(model, effort)
        if eff:
            body["effort"] = eff
        if conversation_id:
            body["conversation_id"] = conversation_id
        elif continue_last:
            body["continue_last"] = True
        if cwd:
            body["cwd"] = cwd
        if add_dirs:
            body["add_dirs"] = add_dirs
        res = mesh_post(cname, "/v1/agy", body, timeout=body["timeout"] + 30)
        if res.get("ok") or not is_local or "job_id" in res:
            parsed = res.get("parsed") if isinstance(res.get("parsed"), dict) else None
            conv = str((parsed or {}).get("conversation_id") or conversation_id or "")
            resp_text = str((parsed or {}).get("response") or (parsed or {}).get("result") or res.get("stdout") or "")
            return {
                "ok": bool(res.get("ok")),
                "node": cname,
                "via": "peer-mesh",
                "mesh_job_id": res.get("job_id", ""),
                "conversation_id": conv,
                "status": (parsed or {}).get("status", "SUCCESS" if res.get("ok") else "ERROR"),
                "response": redact(resp_text),
                "duration_ms": res.get("duration_ms"),
                "usage": (parsed or {}).get("usage"),
                "remote_control": remote_control_hint(cname, conv),
                "error": res.get("error", ""),
                "stderr": redact(str(res.get("stderr") or "")[-2000:]) if not res.get("ok") else "",
            }
    if not is_local:
        return {"ok": False, "error": f"Peer Mesh daemon unreachable for remote node '{cname}'"}
    return _run_agy_direct(
        prompt,
        model=model,
        effort=effort,
        conversation_id=conversation_id,
        continue_last=continue_last,
        cwd=cwd,
        add_dirs=add_dirs,
        timeout=timeout,
        skip_permissions=skip_permissions,
    )


def find_skill_path(skill_name: str) -> Optional[Path]:
    target = skill_name.strip().lstrip("/").lower()
    if not target:
        return None
    # Check global skills dir first
    if SKILLS_DIR.exists():
        for p in SKILLS_DIR.iterdir():
            if p.is_dir() and p.name.lower() == target and (p / "SKILL.md").exists():
                return p / "SKILL.md"
    # Check all installed plugins
    if PLUGINS_DIR.exists():
        for plugin_dir in sorted(PLUGINS_DIR.iterdir()):
            sdir = plugin_dir / "skills"
            if not sdir.is_dir():
                continue
            for sk in sdir.rglob("SKILL.md"):
                parent_name = sk.parent.name.lower()
                if parent_name == target or parent_name.replace("_", "-") == target.replace("_", "-"):
                    return sk
    return None


def build_skill_prompt(skill_name: str, user_prompt: str) -> Tuple[str, Optional[str]]:
    sk_path = find_skill_path(skill_name)
    if sk_path:
        prompt = (
            f"Read and execute the Antigravity skill '{skill_name}' defined at `{sk_path}`.\n\n"
            f"User request:\n{user_prompt}\n\n"
            f"Return a concise, complete, verified result in Markdown. If you write any report or artifact file, include its exact absolute file path."
        )
        return prompt, str(sk_path)
    prompt = (
        f"Execute the Antigravity skill or slash mode `/{skill_name.lstrip('/')}` for the following request:\n\n"
        f"{user_prompt}\n\n"
        f"Return a concise, complete, verified result in Markdown."
    )
    return prompt, None


# ---------------------------------------------------------------------------
# Deep Research (Antigravity /deep-research + Google gemini-api Managed Agent)
# ---------------------------------------------------------------------------

def _index_report_in_cortex(report_path: Path, title: str, conversation_id: str = "", tags: str = "deep-research,grokbot") -> Dict[str, Any]:
    out: Dict[str, Any] = {"indexed": False}
    cortex_scripts = PLUGINS_DIR / "cortex-memory" / "scripts"
    if not cortex_scripts.exists():
        return out
    try:
        if str(cortex_scripts) not in sys.path:
            sys.path.insert(0, str(cortex_scripts))
        import cortex_artifacts  # type: ignore

        text = report_path.read_text(encoding="utf-8", errors="replace")
        summary = ""
        for para in text.split("\n\n"):
            p = para.strip()
            if p and not p.startswith("#") and not p.startswith("---"):
                summary = re.sub(r"\s+", " ", p)[:600]
                break
        headings = " | ".join(re.findall(r"^#{1,3}\s+(.+)$", text, flags=re.MULTILINE)[:20])
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        host = self_host()

        # Mirror into ~/Documents/Antigravity-Reports/<host>/
        mirror_dir = Path(os.environ.get("ANTIGRAVITY_REPORTS_DIR", str(Path.home() / "Documents" / "Antigravity-Reports"))) / host
        mirror_dir.mkdir(parents=True, exist_ok=True)
        mirror_path = mirror_dir / report_path.name
        shutil.copy2(report_path, mirror_path)

        conn = connect_private(CORTEX_DB, timeout=15.0)
        conn.executescript(cortex_artifacts.ARTIFACTS_SCHEMA_SQL)
        conn.execute(
            """
            INSERT INTO artifacts (host, file_path, filename, conversation_id, title, doc_type,
                                   headings, summary, tags, mirror_path, size_bytes, sha256, source, updated_at)
            VALUES (?, ?, ?, ?, ?, 'deep-research', ?, ?, ?, ?, ?, ?, 'grokbot-bridge', datetime('now'))
            ON CONFLICT(host, file_path) DO UPDATE SET
                title=excluded.title, headings=excluded.headings, summary=excluded.summary,
                tags=excluded.tags, mirror_path=excluded.mirror_path, size_bytes=excluded.size_bytes,
                sha256=excluded.sha256, updated_at=datetime('now')
            """,
            (
                host,
                str(report_path),
                report_path.name,
                conversation_id,
                title[:240],
                headings[:1200],
                summary,
                tags,
                str(mirror_path),
                report_path.stat().st_size,
                sha,
            ),
        )
        conn.commit()
        conn.close()
        out = {"indexed": True, "mirror_path": str(mirror_path)}
    except Exception as e:
        out = {"indexed": False, "error": str(e)}
    return out


def _run_gemini_api_deep_research(
    topic: str,
    *,
    agent_id: str = "deep-research-max-preview-04-2026",
    poll_interval: int = 10,
    timeout: int = 1500,
) -> Dict[str, Any]:
    env = enriched_env()
    bin_path = find_bin("gemini-api", env)
    if not bin_path:
        return {"ok": False, "error": "gemini-api CLI is not installed"}

    # Auto-resolve GEMINI_API_KEY from optional 1Password ref in config.json if not already in env
    gemini_op_ref = str(load_bridge_config().get("gemini_api_op_ref") or "").strip()
    if not env.get("GEMINI_API_KEY") and gemini_op_ref:
        try:
            op_env = dict(env)
            tok_file = Path(os.environ.get("OP_SERVICE_ACCOUNT_TOKEN_FILE", str(Path.home() / ".config" / "op" / "bot-service-token")))
            if not op_env.get("OP_SERVICE_ACCOUNT_TOKEN") and tok_file.exists():
                op_env["OP_SERVICE_ACCOUNT_TOKEN"] = tok_file.read_text(encoding="utf-8").strip()
            op_bin = find_bin("op", op_env) or "op"
            r = subprocess.run(
                [op_bin, "read", gemini_op_ref],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=op_env,
                timeout=12,
                **no_window_kwargs(),
            )
            if r.returncode == 0 and r.stdout.strip().startswith("AIza"):
                env["GEMINI_API_KEY"] = r.stdout.strip()
        except Exception:
            pass

    t0 = time.time()
    # Options first and the free-text topic last, after `--` when it starts with '-', so a topic can
    # never be parsed as a gemini-api option.
    topic_args = ["--", topic] if topic.startswith("-") else [topic]
    start_cmd = [bin_path, "agent", "run", "--agent", agent_id, "--background", "-o", "json", *topic_args]
    proc = subprocess.run(
        start_cmd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        **no_window_kwargs(),
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        return {
            "ok": False,
            "engine": "gemini-api",
            "agent_id": agent_id,
            "error": redact(err or f"gemini-api exited with {proc.returncode}"),
            "hint": "If credentials are unset, run: gemini-api configure --api-key <YOUR_GEMINI_API_KEY>",
        }

    try:
        start_obj = json.loads(proc.stdout)
    except Exception:
        return {"ok": False, "engine": "gemini-api", "error": f"Unexpected output: {redact(proc.stdout[:1000])}"}

    run_id = str(start_obj.get("id") or "")
    if not run_id:
        return {"ok": False, "engine": "gemini-api", "error": "Missing run ID from gemini-api", "raw": start_obj}

    terminal_states = {"completed", "failed", "cancelled", "incomplete", "budget_exceeded"}
    last_obj = start_obj
    while time.time() - t0 < timeout:
        st_proc = subprocess.run(
            [bin_path, "agent", "status", run_id, "-o", "json"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            **no_window_kwargs(),
        )
        if st_proc.returncode == 0 and st_proc.stdout.strip():
            try:
                last_obj = json.loads(st_proc.stdout)
            except Exception:
                pass
            st = str(last_obj.get("status") or "").lower()
            if st in terminal_states:
                parts: List[str] = []
                for step in last_obj.get("steps") or []:
                    if step.get("type") == "model_output":
                        for c in step.get("content") or []:
                            if c.get("type") == "text" and c.get("text"):
                                parts.append(str(c["text"]))
                text = "\n".join(parts).strip()
                return {
                    "ok": st == "completed",
                    "engine": "gemini-api",
                    "agent_id": agent_id,
                    "run_id": run_id,
                    "status": st,
                    "response": redact(text),
                    "duration_ms": int((time.time() - t0) * 1000),
                    "usage": last_obj.get("usage"),
                    "error": "" if st == "completed" else f"gemini-api run ended with status '{st}'",
                }
        time.sleep(poll_interval)

    return {
        "ok": False,
        "engine": "gemini-api",
        "agent_id": agent_id,
        "run_id": run_id,
        "status": "timeout",
        "error": f"Timed out after {timeout}s (still running remotely; check with: gemini-api agent status {run_id})",
        "duration_ms": int((time.time() - t0) * 1000),
    }


def _save_research_report(job_id: str, topic: str, engine: str, content: str, conversation_id: str = "") -> Tuple[Path, Dict[str, Any]]:
    private_dir(REPORTS_DIR)
    slug = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")[:55] or "research"
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    report_path = REPORTS_DIR / f"{stamp}_{slug}_{job_id}.md"
    header = (
        f"# Deep Research: {topic}\n\n"
        f"- **Job ID**: `{job_id}`\n"
        f"- **Engine**: `{engine}`\n"
        f"- **Host**: `{self_host()}`\n"
        f"- **Generated (UTC)**: `{utc_now()}`\n"
        + (f"- **Antigravity Conversation ID**: `{conversation_id}`\n" if conversation_id else "")
        + "\n---\n\n"
    )
    write_private_text(report_path, header + (content or "_No content returned._") + "\n")  # copy2 keeps 0600 on the mirror
    idx = _index_report_in_cortex(report_path, f"Deep Research: {topic}", conversation_id=conversation_id)
    return report_path, idx


def _execute_job_inline(job_id: str) -> Dict[str, Any]:
    """Execute a queued job synchronously (called either directly or inside a detached worker process)."""
    row = job_get(job_id)
    if not row:
        return {"ok": False, "error": f"Job not found: {job_id}"}
    if row["status"] == PENDING_APPROVAL:
        return {"ok": False, "job_id": job_id, "status": PENDING_APPROVAL, "error": f"Job needs local approval first: agy-bridge approve {job_id}"}
    if row["status"] in ("completed", "failed", "cancelled"):
        return {"ok": False, "job_id": job_id, "status": row["status"], "error": "Job already finished"}
    meta = json.loads(row.get("meta_json") or "{}")
    # Jobs without a recorded origin (older rows, MCP-created jobs) keep permission checks on.
    skip_permissions = skip_permissions_for_origin(str(meta.get("origin") or ""))
    job_update(job_id, status="running", pid=os.getpid())
    t0 = time.time()

    kind = row["kind"]
    engine = row["engine"]
    node = row["node"]
    prompt = row["prompt"]
    skill = row["skill"]
    model = row["model"]
    effort = row["effort"]
    conv_id = row["conversation_id"]
    webhook_routine = row["webhook_routine"]

    try:
        if kind == "deep-research":
            sections: List[str] = []
            ok_any = False
            errors: List[str] = []
            out_conv = conv_id

            if engine in ("antigravity", "both"):
                sk_prompt, _ = build_skill_prompt("deep-research", prompt)
                dr_model = model or "gemini-4-neon-xhigh"
                agy_res = run_ask(
                    sk_prompt,
                    node=node,
                    model=dr_model,
                    effort=effective_effort(dr_model, effort),
                    conversation_id=conv_id,
                    timeout=int(meta.get("timeout", 1800)),
                    prefer_mesh=(int(meta.get("timeout", 1800)) <= 580),
                    skip_permissions=skip_permissions,
                )
                if agy_res.get("conversation_id"):
                    out_conv = agy_res["conversation_id"]
                if agy_res.get("ok"):
                    ok_any = True
                    sections.append("## Antigravity Multi-Agent Deep Research\n\n" + (agy_res.get("response") or ""))
                else:
                    errors.append(f"antigravity: {agy_res.get('error') or agy_res.get('stderr')}")

            if engine in ("gemini-api", "both"):
                g_agent = str(meta.get("gemini_agent") or "deep-research-max-preview-04-2026")
                g_res = _run_gemini_api_deep_research(
                    prompt,
                    agent_id=g_agent,
                    timeout=int(meta.get("timeout", 1500)),
                )
                if g_res.get("ok"):
                    ok_any = True
                    sections.append(f"## Google Managed Deep Research (`{g_agent}`)\n\n" + (g_res.get("response") or ""))
                else:
                    errors.append(f"gemini-api: {g_res.get('error')}")

            combined = "\n\n---\n\n".join(sections).strip()
            report_path, idx = _save_research_report(job_id, prompt, engine, combined or "\n".join(errors), conversation_id=out_conv)
            dur_ms = int((time.time() - t0) * 1000)
            rc_hint = remote_control_hint(node, out_conv)
            final_status = "completed" if ok_any else "failed"
            job_update(
                job_id,
                status=final_status,
                finished_at=utc_now(),
                duration_ms=dur_ms,
                conversation_id=out_conv,
                report_path=str(report_path),
                remote_url=rc_hint["dashboard_url"],
                response=combined[:60000],
                error="; ".join(errors)[:4000],
                meta_json=json.dumps({**meta, "cortex_index": idx, "remote_control": rc_hint}, ensure_ascii=False),
            )
            result = {
                "ok": ok_any,
                "job_id": job_id,
                "status": final_status,
                "engine": engine,
                "node": node,
                "conversation_id": out_conv,
                "report_path": str(report_path),
                "cortex_index": idx,
                "remote_control": rc_hint,
                "duration_ms": dur_ms,
                "response": combined[:24000],
                "error": "; ".join(errors),
            }
        else:
            run_prompt = prompt
            if kind == "skill" and skill:
                run_prompt, _ = build_skill_prompt(skill, prompt)
            job_timeout = int(meta.get("timeout", 1800))
            agy_res = run_ask(
                run_prompt,
                node=node,
                model=model,
                effort=effective_effort(model, effort),
                conversation_id=conv_id,
                cwd=str(meta.get("cwd") or ""),
                add_dirs=meta.get("add_dirs"),
                timeout=job_timeout,
                prefer_mesh=(job_timeout <= 580),
                skip_permissions=skip_permissions,
            )
            dur_ms = int((time.time() - t0) * 1000)
            out_conv = str(agy_res.get("conversation_id") or conv_id)
            rc_hint = agy_res.get("remote_control") or remote_control_hint(node, out_conv)
            final_status = "completed" if agy_res.get("ok") else "failed"
            job_update(
                job_id,
                status=final_status,
                finished_at=utc_now(),
                duration_ms=dur_ms,
                conversation_id=out_conv,
                remote_url=rc_hint.get("dashboard_url", ""),
                response=str(agy_res.get("response") or "")[:60000],
                error=str(agy_res.get("error") or agy_res.get("stderr") or "")[:4000],
            )
            result = {**agy_res, "job_id": job_id, "status": final_status}

        # Optional Grok Bot webhook callback
        if webhook_routine:
            wh_res = send_grokbot_webhook(
                routine=webhook_routine,
                event_type=f"antigravity.{kind}.{result.get('status', 'done')}",
                title=f"Antigravity {kind}: {prompt[:90]}",
                summary=str(result.get("response") or result.get("error") or "")[:3000],
                payload={
                    "job_id": job_id,
                    "kind": kind,
                    "engine": engine,
                    "node": node,
                    "status": result.get("status"),
                    "conversation_id": result.get("conversation_id", ""),
                    "report_path": result.get("report_path", ""),
                    "remote_control": result.get("remote_control"),
                    "duration_ms": result.get("duration_ms"),
                },
            )
            if wh_res.get("ok"):
                job_update(job_id, webhook_sent=1)
            result["webhook_callback"] = wh_res
        return result
    except Exception as e:
        dur_ms = int((time.time() - t0) * 1000)
        job_update(job_id, status="failed", finished_at=utc_now(), duration_ms=dur_ms, error=redact(str(e)))
        return {"ok": False, "job_id": job_id, "status": "failed", "error": redact(str(e))}


def spawn_async_job(job_id: str) -> Dict[str, Any]:
    cmd = [sys.executable, str(Path(__file__).resolve()), "_worker", job_id]
    log_path = BRIDGE_DIR / "worker.log"
    private_dir(BRIDGE_DIR)
    with open_private(log_path, "a", encoding="utf-8") as lf:
        proc = subprocess.Popen(
            cmd,
            stdout=lf,
            stderr=lf,
            stdin=subprocess.DEVNULL,
            env=enriched_env(),
            **detached_kwargs(),
        )
    job_update(job_id, pid=proc.pid)
    return {
        "ok": True,
        "async": True,
        "job_id": job_id,
        "pid": proc.pid,
        "status": "queued",
        "check_command": f"agy-bridge job-status {job_id}",
        "cancel_command": f"agy-bridge job-cancel {job_id}",
    }


# ---------------------------------------------------------------------------
# Open Interactive Antigravity Conversation
# ---------------------------------------------------------------------------

def _ps_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _ps_encoded_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def wt_cwd_arg(cwd: str) -> str:
    """`cwd` made safe for Windows Terminal's `-d`, or ValueError. wt.exe splits its own command line
    on ';' (even inside quotes) and Start-Process joins -ArgumentList elements unquoted, so a
    directory holding ';', '"', control characters or a leading '-' could add wt subcommands."""
    value = str(cwd or "").strip()
    if not value or value.startswith("-") or any(c in ';"' or ord(c) < 32 for c in value):
        raise ValueError("cwd must not be empty, start with '-', or contain ';', '\"' or control characters")
    # A trailing backslash would escape the closing quote of "-d \"...\"" in the CRT parser.
    return value + "." if value.endswith("\\") else value


def open_antigravity_conversation(
    *,
    prompt: str = "",
    conversation_id: str = "",
    mode: str = "remote",
    node: str = "",
    cwd: str = "",
    model: str = "",
    plugin_name: str = "",
    skip_permissions: bool = False,
) -> Dict[str, Any]:
    cname, _, is_local = _resolve_node_endpoint(node)
    mode = (mode or "remote").lower().strip()

    if mode == "app":
        plugin_clean = (plugin_name or "").strip()
        if plugin_clean and not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", plugin_clean):
            return {"ok": False, "mode": "app", "node": cname, "error": "Invalid plugin_name (allowed: A-Za-z0-9._-, max 64 chars)"}
        uri = f"antigravity://plugin/{plugin_clean}" if plugin_clean else "antigravity://customizations/marketplaces"
        if not is_local:
            if _peer_is_darwin(cname):
                cmd = f"open {shlex.quote(uri)}"
                r = mesh_post(cname, "/v1/exec", {"command": cmd}, timeout=20)
            else:
                cmd = f"Start-Process {_ps_single_quote(uri)}"
                r = mesh_post(cname, "/v1/exec", {"command": cmd, "shell": "powershell"}, timeout=20)
            return {"ok": bool(r.get("ok")), "mode": "app", "node": cname, "uri": uri, "detail": r}
        if IS_WINDOWS:
            os.startfile(uri)  # type: ignore[attr-defined]
        elif IS_MACOS:
            subprocess.Popen(["open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "mode": "app", "node": cname, "uri": uri}

    if mode == "terminal":
        for label, value in (("conversation_id", conversation_id), ("model", model)):
            if value and (value.startswith("-") or any(ord(c) < 32 for c in value)):
                return {"ok": False, "mode": "terminal", "node": cname, "error": f"Invalid {label}: must not start with '-'"}
        agy_args = ["agy", "--remote-control"]
        if conversation_id:
            agy_args.extend(["--resume", conversation_id])
        elif prompt:
            agy_args.extend(["-i", prompt])
        if model:
            agy_args.extend(["--model", model])
        run_cwd = cwd or str(Path.home())
        wt_dir = run_cwd
        if (IS_WINDOWS if is_local else not _peer_is_darwin(cname)):
            try:
                wt_dir = wt_cwd_arg(run_cwd)
            except ValueError as exc:
                return {"ok": False, "mode": "terminal", "node": cname, "error": f"Invalid cwd: {exc}"}

        # Safe PowerShell invocation encoded as UTF-16LE base64 (immune to $() / quote / backtick injection)
        ps_call = "& " + " ".join(_ps_single_quote(a) for a in agy_args)
        ps_encoded = _ps_encoded_command(ps_call)
        posix_shell_cmd = f"cd {shlex.quote(run_cwd)} && " + " ".join(shlex.quote(a) for a in agy_args)
        osa_argv = [
            "osascript",
            "-e",
            "on run argv",
            "-e",
            'tell application "Terminal" to do script (item 1 of argv)',
            "-e",
            'tell application "Terminal" to activate',
            "-e",
            "end run",
            "--",
            posix_shell_cmd,
        ]

        if not is_local:
            if _peer_is_darwin(cname):
                osa = " ".join(shlex.quote(part) for part in osa_argv)
                r = mesh_post(cname, "/v1/exec", {"command": osa}, timeout=25)
                return {"ok": bool(r.get("ok")), "mode": "terminal", "node": cname, "command": posix_shell_cmd, "detail": r}
            else:
                # One pre-quoted argument string: Windows PowerShell joins -ArgumentList array
                # elements without quoting them, which would split a cwd containing spaces.
                wt_line = f'-w 0 new-tab -d "{wt_dir}" -- powershell.exe -NoExit -EncodedCommand {ps_encoded}'
                cmd = f"Start-Process wt.exe -ArgumentList {_ps_single_quote(wt_line)}"
                r = mesh_post(cname, "/v1/exec", {"command": cmd, "shell": "powershell"}, timeout=25)
                return {"ok": bool(r.get("ok")), "mode": "terminal", "node": cname, "detail": r}

        if IS_WINDOWS:
            wt = shutil.which("wt.exe") or shutil.which("wt")
            if wt:
                subprocess.Popen(
                    [wt, "-w", "0", "new-tab", "-d", wt_dir, "--", "powershell.exe", "-NoExit", "-EncodedCommand", ps_encoded],
                    **detached_kwargs(),
                )
                launcher = "Windows Terminal"
            else:
                subprocess.Popen(agy_args, cwd=run_cwd, creationflags=subprocess.CREATE_NEW_CONSOLE)
                launcher = "conhost"
        elif IS_MACOS:
            subprocess.Popen(osa_argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            launcher = "Terminal.app"
        else:
            launcher = "unsupported"
        return {
            "ok": True,
            "mode": "terminal",
            "launcher": launcher,
            "node": cname,
            "conversation_id": conversation_id,
            "remote_control": remote_control_hint(cname, conversation_id),
        }

    # Default mode == "remote": seed a conversation if prompt given without conv_id, and return Remote Control info
    seeded_conv = conversation_id
    seed_resp = None
    if prompt and not conversation_id:
        seed_resp = run_ask(prompt, node=cname, model=model, cwd=cwd, timeout=240, skip_permissions=skip_permissions)
        seeded_conv = str(seed_resp.get("conversation_id") or "")
    return {
        "ok": True if (seed_resp is None or seed_resp.get("ok")) else False,
        "mode": "remote",
        "node": cname,
        "conversation_id": seeded_conv,
        "remote_control": remote_control_hint(cname, seeded_conv),
        "initial_response": (seed_resp or {}).get("response", "")[:4000] if seed_resp else "",
        "error": (seed_resp or {}).get("error", "") if seed_resp else "",
    }


# ---------------------------------------------------------------------------
# Capabilities Catalog (Plugins, Custom Skills, MCP Servers, Models)
# ---------------------------------------------------------------------------

def build_catalog(query: str = "") -> Dict[str, Any]:
    q = (query or "").strip().lower()
    cfg_enabled: Dict[str, bool] = {}
    cfg_path = GEMINI_CONFIG_DIR / "config.json"
    if cfg_path.exists():
        try:
            d = json.loads(cfg_path.read_text(encoding="utf-8"))
            for k, v in (d.get("plugins") or {}).items():
                if isinstance(v, dict):
                    cfg_enabled[k] = bool(v.get("enabled", True))
        except Exception:
            pass

    plugins_out: List[Dict[str, Any]] = []
    skills_out: List[Dict[str, Any]] = []

    if SKILLS_DIR.exists():
        for sd in sorted(SKILLS_DIR.iterdir()):
            sm = sd / "SKILL.md"
            if sm.exists():
                desc = _extract_frontmatter_desc(sm)
                item = {"name": sd.name, "plugin": "global", "path": str(sm), "description": desc}
                if not q or q in json.dumps(item).lower():
                    skills_out.append(item)

    if PLUGINS_DIR.exists():
        for pdir in sorted(PLUGINS_DIR.iterdir()):
            if not pdir.is_dir():
                continue
            pname = pdir.name
            enabled = cfg_enabled.get(pname, True)
            pmeta: Dict[str, Any] = {"name": pname, "enabled": enabled, "skills": [], "mcp_servers": [], "description": ""}
            pj = pdir / "plugin.json"
            if pj.exists():
                try:
                    pd = json.loads(pj.read_text(encoding="utf-8"))
                    pmeta["displayName"] = pd.get("displayName", pname)
                    pmeta["description"] = str(pd.get("description", ""))[:220]
                    pmeta["version"] = pd.get("version", "")
                except Exception:
                    pass
            mc = pdir / "mcp_config.json"
            if mc.exists():
                try:
                    md = json.loads(mc.read_text(encoding="utf-8"))
                    pmeta["mcp_servers"] = list((md.get("mcpServers") or {}).keys())
                except Exception:
                    pass
            sdir = pdir / "skills"
            if sdir.is_dir():
                for sm in sorted(sdir.rglob("SKILL.md")):
                    sname = sm.parent.name
                    sdesc = _extract_frontmatter_desc(sm)
                    pmeta["skills"].append(sname)
                    s_item = {"name": sname, "plugin": pname, "enabled": enabled, "path": str(sm), "description": sdesc}
                    if not q or q in json.dumps(s_item).lower():
                        skills_out.append(s_item)
            if not q or q in json.dumps(pmeta).lower():
                plugins_out.append(pmeta)

    return {
        "ok": True,
        "host": self_host(),
        "query": query,
        "plugin_count": len(plugins_out),
        "skill_count": len(skills_out),
        "plugins": plugins_out,
        "skills": skills_out[:80],
    }


def _extract_frontmatter_desc(skill_md: Path) -> str:
    try:
        txt = skill_md.read_text(encoding="utf-8", errors="replace")[:2000]
        m = re.search(r"^description:\s*>?-?\s*\n?(.+?)(?:\n[a-zA-Z_-]+:|\n---)", txt, flags=re.MULTILINE | re.DOTALL)
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()[:220]
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------------------
# Direct Shared Cortex & Life OS Operations (Zero-Hop)
# ---------------------------------------------------------------------------

def cortex_search(query: str = "", category: str = "", limit: int = 12) -> Dict[str, Any]:
    if not CORTEX_DB.exists():
        return {"ok": False, "error": f"Cortex DB not found at {CORTEX_DB}"}
    conn = connect_private(CORTEX_DB, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        lim = max(1, min(int(limit), 50))
        if query.strip():
            # Sanitize FTS5 query tokens cleanly
            tokens = re.findall(r"[A-Za-z0-9_.\-]+", query)
            fts_q = " OR ".join(f'"{t}"' for t in tokens[:10]) if tokens else f'"{query}"'
            sql = """
                SELECT m.id, m.category, m.title, m.content, m.tags, m.importance, m.pinned, m.updated_at
                FROM memories_fts f JOIN memories m ON m.id = f.rowid
                WHERE memories_fts MATCH ? AND m.superseded_by IS NULL
            """
            params: List[Any] = [fts_q]
            if category:
                sql += " AND m.category = ?"
                params.append(category)
            sql += " ORDER BY bm25(memories_fts), m.importance DESC LIMIT ?"
            params.append(lim)
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        else:
            sql = "SELECT id, category, title, content, tags, importance, pinned, updated_at FROM memories WHERE superseded_by IS NULL"
            params = []
            if category:
                sql += " AND category = ?"
                params.append(category)
            sql += " ORDER BY pinned DESC, importance DESC, updated_at DESC LIMIT ?"
            params.append(lim)
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return {"ok": True, "host": self_host(), "count": len(rows), "memories": rows}
    finally:
        conn.close()


BRIDGE_ORIGIN_TAG = "origin:grokbot-bridge"


_CORTEX_SYNC_LOCK = threading.Lock()
_CORTEX_SYNC_STATE = {"running": False, "pending": False}


def _run_cortex_sync() -> bool:
    cortex_scripts = PLUGINS_DIR / "cortex-memory" / "scripts"
    if str(cortex_scripts) not in sys.path:
        sys.path.insert(0, str(cortex_scripts))
    import cortex_sync  # type: ignore

    return bool(cortex_sync.sync_with_peers(cortex_dir=CORTEX_DIR, timeout=6.0).get("ok"))


def _schedule_cortex_sync() -> None:
    """Run the peer sync on a background thread so the caller's request does not wait for every peer.
    Stores that arrive while a sync is running are coalesced into one follow-up sync."""
    with _CORTEX_SYNC_LOCK:
        if _CORTEX_SYNC_STATE["running"]:
            _CORTEX_SYNC_STATE["pending"] = True
            return
        _CORTEX_SYNC_STATE["running"] = True
        _CORTEX_SYNC_STATE["pending"] = False

    def _worker() -> None:
        while True:
            try:
                _run_cortex_sync()
            except Exception:
                pass
            with _CORTEX_SYNC_LOCK:
                if not _CORTEX_SYNC_STATE["pending"]:
                    _CORTEX_SYNC_STATE["running"] = False
                    return
                _CORTEX_SYNC_STATE["pending"] = False

    threading.Thread(target=_worker, name="cortex-peer-sync", daemon=True).start()


def cortex_store(
    title: str,
    content: str,
    category: str = "fact",
    tags: str = "",
    importance: int = 3,
    pinned: bool = False,
    origin: str = ORIGIN_CLI,
    sync: str = "background",
) -> Dict[str, Any]:
    """Store a memory. sync="background" (servers) schedules the peer sync and returns at once;
    sync="inline" (the one-shot CLI, whose process would exit before a background sync ran) waits for it."""
    if not CORTEX_DB.exists():
        return {"ok": False, "error": f"Cortex DB not found at {CORTEX_DB}"}
    if origin != ORIGIN_CLI:
        # Written on behalf of a remote assistant: never pinned into session snapshots, capped
        # importance, and tagged so readers can tell it apart from memories the user stored.
        pinned = False
        importance = min(int(importance), 3)
        tag_list = [t.strip() for t in tags.split(",") if t.strip() and not t.strip().lower().startswith("origin:")]
        tag_list.append(BRIDGE_ORIGIN_TAG)
        tags = ",".join(tag_list)
    conn = connect_private(CORTEX_DB, timeout=15.0)
    try:
        cur = conn.execute(
            """
            INSERT INTO memories (category, title, content, tags, importance, pinned, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
            """,
            (category, title.strip(), redact(content.strip()), tags.strip(), max(1, min(int(importance), 5)), 1 if pinned else 0),
        )
        mem_id = cur.lastrowid
        if origin != ORIGIN_CLI:
            # Cortex's origin columns (added by cortex-memory): session_boot never loads bridge rows as instructions.
            cols = {r[1] for r in conn.execute("PRAGMA table_info(memories)").fetchall()}
            if "origin_actor" in cols:
                conn.execute("UPDATE memories SET origin_actor = 'bridge' WHERE id = ?", (mem_id,))
        conn.commit()
    finally:
        conn.close()

    # Best-effort peer sync
    if sync != "inline":
        _schedule_cortex_sync()
        return {"ok": True, "id": mem_id, "title": title, "category": category, "peer_sync": "scheduled"}
    sync_ok = False
    try:
        sync_ok = _run_cortex_sync()
    except Exception:
        pass
    return {"ok": True, "id": mem_id, "title": title, "category": category, "peer_synced": sync_ok}


def cortex_artifacts_search(query: str = "", limit: int = 15) -> Dict[str, Any]:
    if not CORTEX_DB.exists():
        return {"ok": False, "error": f"Cortex DB not found at {CORTEX_DB}"}
    conn = connect_private(CORTEX_DB, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        lim = max(1, min(int(limit), 50))
        if query.strip():
            tokens = re.findall(r"[A-Za-z0-9_.\-]+", query)
            fts_q = " OR ".join(f'"{t}"' for t in tokens[:10]) if tokens else f'"{query}"'
            rows = conn.execute(
                """
                SELECT a.id, a.host, a.title, a.doc_type, a.file_path, a.mirror_path, a.summary, a.tags, a.updated_at
                FROM artifacts_fts f JOIN artifacts a ON a.id = f.rowid
                WHERE artifacts_fts MATCH ?
                ORDER BY bm25(artifacts_fts), a.updated_at DESC LIMIT ?
                """,
                (fts_q, lim),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, host, title, doc_type, file_path, mirror_path, summary, tags, updated_at FROM artifacts ORDER BY updated_at DESC LIMIT ?",
                (lim,),
            ).fetchall()
        return {"ok": True, "count": len(rows), "artifacts": [dict(r) for r in rows]}
    finally:
        conn.close()


def life_briefing(limit: int = 20) -> Dict[str, Any]:
    if not LIFE_OS_DB.exists():
        return {"ok": False, "error": f"Life OS DB not found at {LIFE_OS_DB}"}
    conn = connect_private(LIFE_OS_DB, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        actions = [
            dict(r)
            for r in conn.execute(
                """
                SELECT slug, title, domain, priority, status, due_date, amount_usd, next_step, updated_at
                FROM action_items
                WHERE status IN ('open', 'in_progress', 'waiting')
                ORDER BY CASE priority WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 ELSE 3 END,
                         CASE WHEN due_date = '' THEN '9999-12-31' ELSE due_date END ASC
                LIMIT ?
                """,
                (max(1, min(int(limit), 50)),),
            ).fetchall()
        ]
        counts = dict(
            conn.execute(
                "SELECT status, COUNT(*) FROM action_items GROUP BY status"
            ).fetchall()
        )
        return {"ok": True, "host": self_host(), "status_counts": counts, "open_actions": actions}
    finally:
        conn.close()


def life_search(query: str, limit: int = 15) -> Dict[str, Any]:
    if not LIFE_OS_DB.exists():
        return {"ok": False, "error": f"Life OS DB not found at {LIFE_OS_DB}"}
    conn = connect_private(LIFE_OS_DB, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        like = f"%{query.strip()}%"
        lim = max(1, min(int(limit), 50))
        actions = [
            dict(r)
            for r in conn.execute(
                """
                SELECT slug, title, domain, priority, status, due_date, summary, next_step
                FROM action_items
                WHERE title LIKE ? OR summary LIKE ? OR next_step LIKE ? OR tags LIKE ?
                ORDER BY updated_at DESC LIMIT ?
                """,
                (like, like, like, like, lim),
            ).fetchall()
        ]
        return {"ok": True, "query": query, "count": len(actions), "action_items": actions}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Grok Bot Webhooks (Standard Webhooks HMAC-SHA256) & `grokbot://` Deep Links
# ---------------------------------------------------------------------------

def load_webhooks_config() -> Dict[str, Any]:
    if WEBHOOKS_FILE.exists():
        try:
            return json.loads(WEBHOOKS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"default": "inbox", "routines": {}}


# Webhook destinations are limited to an allowlist of hosts: `allowed_hosts` in webhooks.json plus
# the comma-separated AGY_WEBHOOK_ALLOWED_HOSTS. `agy-bridge webhook-set`, run by the user in a
# terminal, adds its URL's host; MCP callers (grokbot_configure_webhook) can only point a routine
# at a host that is already allowed. A webhooks.json written before the allowlist existed has no
# `allowed_hosts` key: the hosts of its routines are treated as allowed, so existing routines keep
# working, and the first save writes them out.
WEBHOOK_HOSTS_ENV = "AGY_WEBHOOK_ALLOWED_HOSTS"
# Job results (up to 3000 characters of the agent's answer) only leave the machine for a webhook when the
# run names a routine. Setting this to a routine name restores the old "ping it after every async job" default.
DEFAULT_NOTIFY_ENV = "AGY_BRIDGE_DEFAULT_NOTIFY_ROUTINE"


def default_notify_routine() -> str:
    return os.environ.get(DEFAULT_NOTIFY_ENV, "").strip()


def _webhook_host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(str(url).strip()).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def webhook_url_error(url: str) -> str:
    """Why `url` cannot be a webhook destination, or "" when it can (https, or http to loopback)."""
    raw = str(url or "").strip()
    try:
        parts = urllib.parse.urlsplit(raw)
        host = (parts.hostname or "").lower()
        parts.port  # noqa: B018  (raises ValueError on a malformed port)
    except ValueError:
        return "Webhook URL is malformed."
    if not host:
        return "Webhook URL needs a host."
    if parts.username or parts.password:
        return "Webhook URL must not embed credentials; pass them as secret, bearer_token or op_ref."
    if parts.scheme == "https":
        return ""
    if parts.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        return ""
    return "Webhook URL must use https:// (plain http is allowed only to localhost)."


def _norm_host(host: Any) -> str:
    return str(host or "").strip().lower().rstrip(".")


def _stored_webhook_hosts(cfg: Dict[str, Any]) -> set:
    """Hosts allowed by webhooks.json itself (legacy files: the hosts of their routines)."""
    if "allowed_hosts" in cfg:
        hosts = {_norm_host(h) for h in (cfg.get("allowed_hosts") or [])}
    else:
        hosts = {_webhook_host(r.get("url", "")) for r in (cfg.get("routines") or {}).values() if isinstance(r, dict)}
    hosts.discard("")
    return hosts


def webhook_allowed_hosts(cfg: Optional[Dict[str, Any]] = None) -> List[str]:
    cfg = load_webhooks_config() if cfg is None else cfg
    hosts = _stored_webhook_hosts(cfg) | {_norm_host(h) for h in os.environ.get(WEBHOOK_HOSTS_ENV, "").split(",")}
    hosts.discard("")
    return sorted(hosts)


def save_webhook_routine(
    name: str,
    url: str,
    *,
    secret: str = "",
    op_ref: str = "",
    bearer_token: str = "",
    set_default: bool = False,
    approve_host: bool = False,
) -> Dict[str, Any]:
    """Store a routine. approve_host=True (the user's own `agy-bridge webhook-set`) adds the URL's
    host to the allowlist; otherwise the host must already be on it."""
    err = webhook_url_error(url)
    if err:
        return {"ok": False, "routine": name, "error": err}
    host = _webhook_host(url)
    cfg = load_webhooks_config()
    allowed = webhook_allowed_hosts(cfg)
    if host not in allowed and not approve_host:
        return {
            "ok": False,
            "routine": name,
            "error": f"Webhook host '{host}' is not on the allowlist.",
            "allowed_hosts": allowed,
            "setup_hint": f"Run `agy-bridge webhook-set {name} <URL>` yourself in a terminal, or add the host to {WEBHOOK_HOSTS_ENV}.",
        }
    private_dir(BRIDGE_DIR)
    stored = _stored_webhook_hosts(cfg)
    if approve_host:
        stored.add(host)
    cfg["allowed_hosts"] = sorted(stored)
    entry: Dict[str, Any] = {"url": url.strip(), "updated_at": utc_now()}
    if op_ref:
        entry["secret_op_ref"] = op_ref.strip()
    if secret or bearer_token:
        secrets_map: Dict[str, Any] = {}
        if WEBHOOK_SECRETS_FILE.exists():
            try:
                secrets_map = json.loads(WEBHOOK_SECRETS_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass
        secrets_map[name] = {}
        if secret:
            secrets_map[name]["signing_secret"] = secret.strip()
        if bearer_token:
            secrets_map[name]["bearer_token"] = bearer_token.strip()
        write_private_text(WEBHOOK_SECRETS_FILE, json.dumps(secrets_map, indent=2) + "\n")
        entry["has_local_secret"] = True
    cfg.setdefault("routines", {})[name] = entry
    if set_default or not cfg.get("default"):
        cfg["default"] = name
    write_private_text(WEBHOOKS_FILE, json.dumps(cfg, indent=2) + "\n")
    return {"ok": True, "routine": name, "url": url.strip(), "default": cfg["default"], "has_secret": bool(secret or op_ref or bearer_token)}


def _resolve_webhook_secrets(name: str, entry: Dict[str, Any]) -> Tuple[str, str]:
    signing_secret = ""
    bearer_token = ""
    if WEBHOOK_SECRETS_FILE.exists():
        try:
            smap = json.loads(WEBHOOK_SECRETS_FILE.read_text(encoding="utf-8"))
            row = smap.get(name) or {}
            signing_secret = str(row.get("signing_secret") or "")
            bearer_token = str(row.get("bearer_token") or "")
        except Exception:
            pass
    op_ref = str(entry.get("secret_op_ref") or "").strip()
    bearer_op_ref = str(entry.get("bearer_op_ref") or "").strip()

    def _op_read(ref: str) -> str:
        try:
            env = enriched_env()
            tok_file = Path(os.environ.get("OP_SERVICE_ACCOUNT_TOKEN_FILE", str(Path.home() / ".config" / "op" / "bot-service-token")))
            if not env.get("OP_SERVICE_ACCOUNT_TOKEN") and tok_file.exists():
                env["OP_SERVICE_ACCOUNT_TOKEN"] = tok_file.read_text(encoding="utf-8").strip()
            op_bin = find_bin("op", env) or "op"
            r = subprocess.run(
                [op_bin, "read", ref],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=15,
                **no_window_kwargs(),
            )
            if r.returncode == 0:
                return r.stdout.strip()
        except Exception:
            pass
        return ""

    if not bearer_token and bearer_op_ref:
        bearer_token = _op_read(bearer_op_ref)
    if not signing_secret and op_ref:
        resolved = _op_read(op_ref)
        if resolved:
            # Cursor / Grok Bot webhooks (`crsr_...`) authenticate via Authorization: Bearer <key>;
            # Standard Webhooks (`whsec_...`) authenticate via HMAC-SHA256 webhook-signature.
            if resolved.startswith("crsr_") or str(entry.get("auth_mode") or "").lower() == "bearer":
                bearer_token = bearer_token or resolved
            else:
                signing_secret = resolved
    return signing_secret, bearer_token


def sign_standard_webhook(secret: str, msg_id: str, timestamp: str, raw_body: bytes) -> str:
    """Compute Standard Webhooks v1 HMAC-SHA256 signature (`v1,<base64>`)."""
    raw_secret = secret.strip()
    if raw_secret.startswith("whsec_"):
        key_bytes = base64.b64decode(raw_secret[len("whsec_"):])
    else:
        try:
            key_bytes = base64.b64decode(raw_secret, validate=True)
        except Exception:
            key_bytes = raw_secret.encode("utf-8")
    to_sign = f"{msg_id}.{timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(key_bytes, to_sign, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode("ascii")


def send_grokbot_webhook(
    *,
    routine: str = "",
    event_type: str = "antigravity.handoff",
    title: str = "",
    summary: str = "",
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    cfg = load_webhooks_config()
    routines = cfg.get("routines") or {}
    rname = routine.strip() or cfg.get("default") or "inbox"
    entry = routines.get(rname)
    if not entry or not entry.get("url"):
        return {
            "ok": False,
            "error": f"No Grok Bot webhook routine configured for '{rname}'.",
            "configured_routines": list(routines.keys()),
            "setup_hint": "Create a Webhook-triggered Routine in Grok Bot, then run: agy-bridge webhook-set inbox <URL> --secret <whsec_...>",
        }

    url = str(entry["url"])
    url_err = webhook_url_error(url)
    if not url_err and _webhook_host(url) not in webhook_allowed_hosts(cfg):
        url_err = f"Webhook host '{_webhook_host(url)}' is not on the allowlist."
    if url_err:
        return {
            "ok": False,
            "routine": rname,
            "error": url_err,
            "setup_hint": f"Re-register the routine with `agy-bridge webhook-set {rname} <URL>` in a terminal, or add the host to {WEBHOOK_HOSTS_ENV}.",
        }
    signing_secret, bearer_token = _resolve_webhook_secrets(rname, entry)
    msg_id = f"msg_{uuid.uuid4().hex}"
    ts = str(int(time.time()))
    envelope = {
        "source": "antigravity",
        "host": self_host(),
        "event_type": event_type,
        "timestamp": utc_now(),
        "title": title,
        "summary": redact(summary),
        "payload": payload or {},
    }
    raw_body = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": f"agy-bridge/{BRIDGE_VERSION}",
        "webhook-id": msg_id,
        "webhook-timestamp": ts,
    }
    if signing_secret:
        headers["webhook-signature"] = sign_standard_webhook(signing_secret, msg_id, ts, raw_body)
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"

    t0 = time.time()
    req = urllib.request.Request(url, data=raw_body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=25, context=ssl.create_default_context()) as resp:
            body_txt = resp.read().decode("utf-8", errors="replace")[:1000]
            out = {
                "ok": 200 <= resp.status < 300,
                "routine": rname,
                "http_status": resp.status,
                "webhook_id": msg_id,
                "auth_mode": "bearer" if bearer_token else ("hmac" if signing_secret else "none"),
                "response": body_txt,
            }
            log_bridge_event("antigravity->grokbot", "webhook", f"webhook:{rname}", "ok" if out["ok"] else "error", duration_ms=int((time.time() - t0) * 1000), actor=self_host(), summary=f"{title} ({event_type})", detail=out)
            return out
    except urllib.error.HTTPError as e:
        out = {
            "ok": False,
            "routine": rname,
            "http_status": e.code,
            "webhook_id": msg_id,
            "error": f"HTTP {e.code}: {e.reason}",
            "response": e.read().decode("utf-8", errors="replace")[:1000],
        }
        log_bridge_event("antigravity->grokbot", "webhook", f"webhook:{rname}", "error", duration_ms=int((time.time() - t0) * 1000), actor=self_host(), summary=f"{title} ({e.code})", detail=out)
        return out
    except Exception as e:
        out = {"ok": False, "routine": rname, "webhook_id": msg_id, "error": str(e)}
        log_bridge_event("antigravity->grokbot", "webhook", f"webhook:{rname}", "error", duration_ms=int((time.time() - t0) * 1000), actor=self_host(), summary=f"{title} ({e})", detail=out)
        return out


def open_grokbot_chat(text: str, bot_id: str = "", node: str = "") -> Dict[str, Any]:
    """Open `grokbot://app/v1/prompt` deep link (pre-fills up to 1,000 chars without auto-sending)."""
    trimmed = redact(text).strip()
    truncated = len(trimmed) > 990
    if truncated:
        trimmed = trimmed[:987] + "..."
    params: Dict[str, str] = {"text": trimmed}
    if bot_id.strip():
        params["id"] = bot_id.strip()
    uri = "grokbot://app/v1/prompt?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    cname, _, is_local = _resolve_node_endpoint(node)
    if not is_local:
        cmd = f'open "{uri}"' if _peer_is_darwin(cname) else f'Start-Process "{uri}"'
        r = mesh_post(cname, "/v1/exec", {"command": cmd}, timeout=20)
        return {"ok": bool(r.get("ok")), "node": cname, "uri": uri, "truncated": truncated, "detail": r}
    if IS_WINDOWS:
        os.startfile(uri)  # type: ignore[attr-defined]
    elif IS_MACOS:
        subprocess.Popen(["open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        return {"ok": False, "error": "Unsupported OS for grokbot:// deep link", "uri": uri}
    log_bridge_event("antigravity->grokbot", "deeplink", "grokbot_open_chat", "ok", actor=self_host(), summary=trimmed[:180], detail={"node": cname, "bot_id": bot_id, "truncated": truncated})
    return {"ok": True, "node": cname, "uri": uri, "truncated": truncated}


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def _print_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="agy-bridge", description="Antigravity <-> Grok Bot Sovereign Bridge CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # ask
    p_ask = sub.add_parser("ask", help="Run an Antigravity prompt with all installed plugins & custom skills")
    p_ask.add_argument("prompt", help="Prompt text")
    p_ask.add_argument("--node", default="", help="Target node: local or configured Peer Mesh hostname")
    p_ask.add_argument("--model", default="", help="Model override (e.g. gemini-4-neon-xhigh)")
    p_ask.add_argument("--effort", default="", help="Effort: low|medium|high|xhigh|max")
    p_ask.add_argument("--conv", default="", help="Resume existing Antigravity conversation ID")
    p_ask.add_argument("--continue", dest="cont", action="store_true", help="Continue latest CLI conversation")
    p_ask.add_argument("--cwd", default="", help="Working directory")
    p_ask.add_argument("--add-dir", action="append", default=[], help="Extra workspace directory")
    p_ask.add_argument("--timeout", type=int, default=300)
    p_ask.add_argument("--async", dest="is_async", action="store_true", help="Run detached in background and return job_id immediately")
    p_ask.add_argument("--notify-routine", default="", help="Grok Bot webhook routine to notify when done")

    # skill
    p_sk = sub.add_parser("skill", help="Invoke a named Antigravity custom skill")
    p_sk.add_argument("skill_name", help="Skill name (e.g. council, life-os, privacy-sweep, routine)")
    p_sk.add_argument("prompt", help="Prompt/request for the skill")
    p_sk.add_argument("--node", default="")
    p_sk.add_argument("--model", default="")
    p_sk.add_argument("--effort", default="")
    p_sk.add_argument("--conv", default="")
    p_sk.add_argument("--timeout", type=int, default=480)
    p_sk.add_argument("--async", dest="is_async", action="store_true")
    p_sk.add_argument("--notify-routine", default="")

    # deep-research
    p_dr = sub.add_parser("deep-research", help="Run Antigravity /deep-research and/or Google gemini-api Deep Research")
    p_dr.add_argument("topic", help="Research question or topic")
    p_dr.add_argument("--engine", choices=["antigravity", "gemini-api", "both"], default="antigravity")
    p_dr.add_argument("--gemini-agent", default="deep-research-max-preview-04-2026")
    p_dr.add_argument("--node", default="")
    p_dr.add_argument("--model", default="gemini-4-neon-xhigh")
    p_dr.add_argument("--effort", default="")
    p_dr.add_argument("--timeout", type=int, default=1800)
    p_dr.add_argument("--sync", action="store_true", help="Wait synchronously instead of backgrounding (default is async)")
    p_dr.add_argument("--notify-routine", default=None, help=f"Grok Bot webhook routine to send the summary to when done (default: none, or ${DEFAULT_NOTIFY_ENV})")

    # open
    p_open = sub.add_parser("open", help="Open an interactive Antigravity conversation")
    p_open.add_argument("prompt", nargs="?", default="", help="Optional initial prompt")
    p_open.add_argument("--conv", default="", help="Existing conversation ID to resume")
    p_open.add_argument("--mode", choices=["remote", "terminal", "app"], default="remote")
    p_open.add_argument("--node", default="")
    p_open.add_argument("--cwd", default="")
    p_open.add_argument("--model", default="")
    p_open.add_argument("--plugin", default="", help="Plugin name for --mode app")

    # jobs
    p_jl = sub.add_parser("jobs", help="List bridge jobs")
    p_jl.add_argument("--limit", type=int, default=20)
    p_jl.add_argument("--status", default="")

    p_js = sub.add_parser("job-status", help="Inspect a bridge job")
    p_js.add_argument("job_id")

    p_jc = sub.add_parser("job-cancel", help="Cancel a running bridge job")
    p_jc.add_argument("job_id")

    # catalog
    p_cat = sub.add_parser("catalog", help="List installed Antigravity plugins, skills, and MCP servers")
    p_cat.add_argument("query", nargs="?", default="")

    # cortex
    p_cx = sub.add_parser("cortex", help="Direct Cortex Memory access")
    cx_sub = p_cx.add_subparsers(dest="cx_cmd", required=True)
    p_cxs = cx_sub.add_parser("search")
    p_cxs.add_argument("query", nargs="?", default="")
    p_cxs.add_argument("--category", default="")
    p_cxs.add_argument("--limit", type=int, default=12)
    p_cxw = cx_sub.add_parser("store")
    p_cxw.add_argument("title")
    p_cxw.add_argument("content")
    p_cxw.add_argument("--category", default="fact")
    p_cxw.add_argument("--tags", default="grokbot")
    p_cxw.add_argument("--importance", type=int, default=3)
    p_cxw.add_argument("--pinned", action="store_true")
    p_cxa = cx_sub.add_parser("artifacts")
    p_cxa.add_argument("query", nargs="?", default="")
    p_cxa.add_argument("--limit", type=int, default=15)

    # life
    p_lf = sub.add_parser("life", help="Direct Life OS access")
    lf_sub = p_lf.add_subparsers(dest="lf_cmd", required=True)
    p_lfb = lf_sub.add_parser("briefing")
    p_lfb.add_argument("--limit", type=int, default=20)
    p_lfs = lf_sub.add_parser("search")
    p_lfs.add_argument("query")
    p_lfs.add_argument("--limit", type=int, default=15)

    # webhook-set / notify-grokbot / open-grokbot
    p_ws = sub.add_parser("webhook-set", help="Register a Grok Bot Webhook Routine")
    p_ws.add_argument("name")
    p_ws.add_argument("url")
    p_ws.add_argument("--secret", default="")
    p_ws.add_argument("--op-ref", default="")
    p_ws.add_argument("--bearer", default="")
    p_ws.add_argument("--default", dest="set_default", action="store_true")

    p_ng = sub.add_parser("notify-grokbot", help="Send a signed webhook event to Grok Bot")
    p_ng.add_argument("title")
    p_ng.add_argument("summary")
    p_ng.add_argument("--routine", default="")
    p_ng.add_argument("--event-type", default="antigravity.handoff")

    p_og = sub.add_parser("open-grokbot", help="Open grokbot:// deep link with pre-filled prompt")
    p_og.add_argument("text")
    p_og.add_argument("--bot-id", default="")
    p_og.add_argument("--node", default="")

    # local approval of agent jobs requested over the remote MCP transport
    sub.add_parser("pending", help="List agent jobs waiting for your approval")
    p_ap = sub.add_parser("approve", help="Approve and start an agent job requested over remote MCP")
    p_ap.add_argument("job_id")
    p_dn = sub.add_parser("deny", help="Deny an agent job requested over remote MCP")
    p_dn.add_argument("job_id")

    # status
    sub.add_parser("status", help="Show bridge health & status")

    # internal worker
    p_wk = sub.add_parser("_worker", help=argparse.SUPPRESS)
    p_wk.add_argument("job_id")

    args = parser.parse_args(argv)

    if args.cmd == "_worker":
        _execute_job_inline(args.job_id)
        return 0

    if args.cmd == "pending":
        _print_json({"ok": True, "jobs": pending_approvals(limit=50)})
        return 0

    if args.cmd in ("approve", "deny"):
        res = job_approve(args.job_id) if args.cmd == "approve" else job_deny(args.job_id)
        _print_json(res)
        return 0 if res.get("ok") else 1

    cli_skip = skip_permissions_for_origin(ORIGIN_CLI)

    if args.cmd == "status":
        env = enriched_env()
        wh_cfg = load_webhooks_config()
        mesh_ok = mesh_get("local", "/healthz", timeout=5)
        _print_json({
            "ok": True,
            "bridge_version": BRIDGE_VERSION,
            "host": self_host(),
            "agy_bin": find_bin("agy", env),
            "gemini_api_bin": find_bin("gemini-api", env),
            "grok_bin": find_bin("grok", env),
            "grokbot_cli_bin": find_bin("grokbot", env),
            "peer_mesh_local": mesh_ok,
            "remote_control_instance": remote_control_instance_name("local"),
            "cortex_db_exists": CORTEX_DB.exists(),
            "life_os_db_exists": LIFE_OS_DB.exists(),
            "mcp_token_configured": TOKEN_FILE.exists(),
            "mcp_read_token_configured": READ_TOKEN_FILE.exists(),
            "cli_skip_permissions": skip_permissions_for_origin(ORIGIN_CLI),
            "remote_agent_approval_required": remote_agent_approval_required(),
            "pending_approvals": len(jobs_list(limit=50, status=PENDING_APPROVAL)),
            "webhook_routines": list((wh_cfg.get("routines") or {}).keys()),
            "recent_jobs_count": len(jobs_list(limit=50)),
        })
        return 0

    if args.cmd == "ask":
        if args.is_async:
            jid = job_create(
                "ask",
                args.prompt,
                node=args.node or self_host(),
                model=args.model,
                effort=args.effort,
                conversation_id=args.conv,
                webhook_routine=args.notify_routine,
                meta={"cwd": args.cwd, "add_dirs": args.add_dir, "timeout": args.timeout, "origin": ORIGIN_CLI},
            )
            _print_json(spawn_async_job(jid))
            return 0
        res = run_ask(
            args.prompt,
            node=args.node,
            model=args.model,
            effort=args.effort,
            conversation_id=args.conv,
            continue_last=args.cont,
            cwd=args.cwd,
            add_dirs=args.add_dir,
            timeout=args.timeout,
            skip_permissions=cli_skip,
        )
        if args.notify_routine:
            res["webhook_callback"] = send_grokbot_webhook(
                routine=args.notify_routine,
                event_type="antigravity.ask.completed",
                title=f"Antigravity: {args.prompt[:80]}",
                summary=str(res.get("response") or res.get("error") or "")[:3000],
                payload={"conversation_id": res.get("conversation_id", ""), "node": res.get("node", "")},
            )
        _print_json(res)
        return 0 if res.get("ok") else 1

    if args.cmd == "skill":
        if args.is_async:
            jid = job_create(
                "skill",
                args.prompt,
                node=args.node or self_host(),
                skill=args.skill_name,
                model=args.model,
                effort=args.effort,
                conversation_id=args.conv,
                webhook_routine=args.notify_routine,
                meta={"timeout": args.timeout, "origin": ORIGIN_CLI},
            )
            _print_json(spawn_async_job(jid))
            return 0
        full_prompt, sk_path = build_skill_prompt(args.skill_name, args.prompt)
        res = run_ask(
            full_prompt,
            node=args.node,
            model=args.model,
            effort=args.effort,
            conversation_id=args.conv,
            timeout=args.timeout,
            skip_permissions=cli_skip,
        )
        res["skill"] = args.skill_name
        res["skill_path"] = sk_path
        _print_json(res)
        return 0 if res.get("ok") else 1

    if args.cmd == "deep-research":
        # Only set webhook_routine if actually configured (avoid spurious errors if user hasn't registered one yet)
        wh_cfg = load_webhooks_config()
        req_routine = default_notify_routine() if args.notify_routine is None else args.notify_routine.strip()
        eff_routine = req_routine if req_routine in (wh_cfg.get("routines") or {}) else ""
        jid = job_create(
            "deep-research",
            args.topic,
            engine=args.engine,
            node=args.node or self_host(),
            skill="deep-research",
            model=args.model,
            effort=args.effort,
            webhook_routine=eff_routine,
            meta={"timeout": args.timeout, "gemini_agent": args.gemini_agent, "origin": ORIGIN_CLI},
        )
        if args.sync:
            res = _execute_job_inline(jid)
            _print_json(res)
            return 0 if res.get("ok") else 1
        out = spawn_async_job(jid)
        out["engine"] = args.engine
        out["webhook_callback_configured"] = bool(eff_routine)
        _print_json(out)
        return 0

    if args.cmd == "open":
        res = open_antigravity_conversation(
            prompt=args.prompt,
            conversation_id=args.conv,
            mode=args.mode,
            node=args.node,
            cwd=args.cwd,
            model=args.model,
            plugin_name=args.plugin,
            skip_permissions=cli_skip,
        )
        _print_json(res)
        return 0 if res.get("ok") else 1

    if args.cmd == "jobs":
        _print_json({"ok": True, "jobs": jobs_list(limit=args.limit, status=args.status)})
        return 0

    if args.cmd == "job-status":
        row = job_get(args.job_id)
        _print_json({"ok": bool(row), "job": row} if row else {"ok": False, "error": f"Job not found: {args.job_id}"})
        return 0 if row else 1

    if args.cmd == "job-cancel":
        res = job_cancel(args.job_id)
        _print_json(res)
        return 0 if res.get("ok") else 1

    if args.cmd == "catalog":
        _print_json(build_catalog(args.query))
        return 0

    if args.cmd == "cortex":
        if args.cx_cmd == "search":
            _print_json(cortex_search(args.query, args.category, args.limit))
        elif args.cx_cmd == "store":
            _print_json(cortex_store(args.title, args.content, args.category, args.tags, args.importance, args.pinned, sync="inline"))
        elif args.cx_cmd == "artifacts":
            _print_json(cortex_artifacts_search(args.query, args.limit))
        return 0

    if args.cmd == "life":
        if args.lf_cmd == "briefing":
            _print_json(life_briefing(args.limit))
        elif args.lf_cmd == "search":
            _print_json(life_search(args.query, args.limit))
        return 0

    if args.cmd == "webhook-set":
        _print_json(save_webhook_routine(args.name, args.url, secret=args.secret, op_ref=args.op_ref, bearer_token=args.bearer, set_default=args.set_default, approve_host=True))
        return 0

    if args.cmd == "notify-grokbot":
        res = send_grokbot_webhook(routine=args.routine, event_type=args.event_type, title=args.title, summary=args.summary)
        _print_json(res)
        return 0 if res.get("ok") else 1

    if args.cmd == "open-grokbot":
        res = open_grokbot_chat(args.text, bot_id=args.bot_id, node=args.node)
        _print_json(res)
        return 0 if res.get("ok") else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
