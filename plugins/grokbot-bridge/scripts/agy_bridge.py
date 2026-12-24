#!/usr/bin/env python3
"""
Antigravity <-> Grok Bot Sovereign Bridge Core & CLI (`agy-bridge` v1.0.0).

Pure Python 3.9+ stdlib (zero external dependencies), 100% cross-platform (Windows 11 + macOS).
Provides:
  - ask             : Run Antigravity (`agy -p`) locally or on a mesh peer via Peer Mesh daemon (:18789/:8443)
                      with full 45-plugin & custom-skill loading, multi-turn conversation_id, and optional --async.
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
import ipaddress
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
from private_files import private_file  # noqa: E402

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

BRIDGE_VERSION = "2.1.0"
IS_WINDOWS = os.name == "nt"
IS_MACOS = sys.platform == "darwin"

BRIDGE_DIR = Path(os.environ.get("ANTIGRAVITY_BRIDGE_DIR", str(Path.home() / ".config" / "antigravity-bridge")))
JOBS_DB = BRIDGE_DIR / "jobs.db"
WEBHOOKS_FILE = BRIDGE_DIR / "webhooks.json"
WEBHOOK_SECRETS_FILE = BRIDGE_DIR / "webhook_secrets.json"
BRIDGE_CONFIG_FILE = BRIDGE_DIR / "config.json"
TOKEN_FILE = BRIDGE_DIR / "token"
REPORTS_DIR = BRIDGE_DIR / "reports"
MESH_MAX_TIMEOUT_S = 580  # the Peer Mesh daemon stops an agent run at 600 s
DEAD_WORKER_GRACE_S = 20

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
    re.compile(r"(OP_SERVICE_ACCOUNT_TOKEN\s*[=:]\s*[\"']?)[^\s\"']+", re.IGNORECASE),
    re.compile(
        r"(?:\b(?:ops_eyJ[A-Za-z0-9_\-]{16,}|whsec_[A-Za-z0-9+/=_\-]{12,}|crsr_[A-Za-z0-9_\-]{16,}|"
        r"agy_mcp_[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{25,}|gh[pousr]_[A-Za-z0-9]{16,}|"
        r"sk-proj-[A-Za-z0-9_\-]{16,}|sk-ant-[A-Za-z0-9_\-]{16,}|sk-[A-Za-z0-9_\-]{20,}|"
        r"tskey-[A-Za-z0-9_\-]{16,}|tvly-[A-Za-z0-9_\-]{12,}|fmu1-[A-Za-z0-9_\-]{10,}|"
        r"ya29\.[A-Za-z0-9._\-]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,}|"
        r"access-(?:production|sandbox|development)-[0-9a-f\-]{16,})|"
        r"aas_et/[A-Za-z0-9_\-]{10,}|"
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----|"
        r"BEGIN [A-Z0-9 ]*PRIVATE KEY)"
    ),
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
    for tok_path in (TOKEN_FILE, MESH_TOKEN_FILE):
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


def redact_obj(obj: Any) -> Any:
    """Recursively redact secrets across JSON-serializable dicts/lists/strings."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, tuple):
        return [redact_obj(v) for v in obj]
    return obj


def _op_read_cached(ref: str, timeout: int = 15) -> str:
    """Read an op:// reference via shared ~/.config/op/op_cache.py TTL cache first,
    then op-cached CLI, then raw `op read` (with bot-service-token injected).
    Prevents 1Password rate-limit failures and HTTP 401 webhook drops."""
    clean_ref = (ref or "").strip()
    if not clean_ref:
        return ""
    # 1. Direct Python import of ~/.config/op/op_cache.py (TTL + stale-while-revalidate)
    op_cache_py = Path.home() / ".config" / "op" / "op_cache.py"
    if op_cache_py.is_file():
        try:
            op_dir_str = str(op_cache_py.parent)
            if op_dir_str not in sys.path:
                sys.path.insert(0, op_dir_str)
            import op_cache  # type: ignore

            val = str(op_cache.read_ref(clean_ref) or "").strip()
            if val:
                return val
        except Exception:
            pass

    env = enriched_env()
    tok_file = Path.home() / ".config" / "op" / "bot-service-token"
    if not env.get("OP_SERVICE_ACCOUNT_TOKEN") and tok_file.exists():
        try:
            env["OP_SERVICE_ACCOUNT_TOKEN"] = tok_file.read_text(encoding="utf-8").strip()
        except Exception:
            pass

    # 2. CLI fallback: op-cached -> op
    for bin_name, argv in (("op-cached", ["read", clean_ref]), ("op", ["read", clean_ref])):
        exe = find_bin(bin_name, env)
        if not exe:
            if bin_name == "op":
                exe = "op"
            else:
                continue
        try:
            r = subprocess.run(
                [exe] + argv,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                timeout=timeout,
                **no_window_kwargs(),
            )
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except Exception:
            pass
    return ""


def enriched_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    home = str(Path.home())
    if IS_WINDOWS:
        prepend = [
            rf"{home}\.local\bin",
            rf"{home}\AppData\Local\agy\bin",
            rf"{home}\AppData\Local\Programs\Python\Python313",
            rf"{home}\AppData\Local\Programs\Python\Python313\Scripts",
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
            Path("/usr/bin") / name,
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
    BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(private_file(JOBS_DB), timeout=20.0)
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
    if not IS_WINDOWS:
        try:
            os.chmod(JOBS_DB, 0o600)
        except OSError:
            pass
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
            WHERE source_peer LIKE 'grokbot%' OR client IN ('agy-bridge', 'grokbot-mcp')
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
        j = _reap_if_dead(j)
        if j.get("status") in ("running", "queued"):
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


def _prompt_file(job_id: str) -> Path:
    return BRIDGE_DIR / "prompts" / f"{job_id}.prompt"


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
) -> str:
    job_id = f"agyjob-{uuid.uuid4().hex[:10]}"
    now = utc_now()
    shown_prompt = redact(prompt)[:8000]
    if shown_prompt != prompt:
        # The jobs table keeps a short, redacted copy for display. The agent needs the real text, so it
        # waits in an owner-only file that _execute_job_inline deletes when the job starts.
        Path(private_file(_prompt_file(job_id))).write_text(prompt, encoding="utf-8")
    conn = init_jobs_db()
    try:
        conn.execute(
            """
            INSERT INTO jobs (id, kind, engine, node, prompt, skill, model, effort, conversation_id,
                              status, created_at, updated_at, webhook_routine, meta_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)
            """,
            (
                job_id,
                kind,
                engine,
                node or self_host(),
                shown_prompt,
                skill,
                model,
                effort,
                conversation_id,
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
    # "cancelled" is final: a worker that finishes late must not flip it back.
    guard = " AND status != 'cancelled'" if "status" in fields else ""
    conn = init_jobs_db()
    try:
        conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?{guard}", vals)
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
        for r in conn.execute("SELECT * FROM jobs WHERE status IN ('running', 'queued') ORDER BY created_at DESC LIMIT 20").fetchall():
            _reap_if_dead(dict(r))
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


def _pid_is_worker(pid: int, job_id: str) -> bool:
    """True when `pid` is this job's own detached worker, not the MCP server or a reused PID."""
    if pid <= 0 or pid == os.getpid():
        return False
    if IS_WINDOWS:
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
               f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"]
    else:
        cmd = ["ps", "-ww", "-o", "command=", "-p", str(pid)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, **no_window_kwargs())
    except Exception:
        return False
    return "_worker" in (r.stdout or "") and job_id in (r.stdout or "")


def _reap_if_dead(row: Dict[str, Any]) -> Dict[str, Any]:
    """Mark a job failed when its worker is gone (crash, reboot) instead of showing it as running forever."""
    if row.get("status") not in ("running", "queued"):
        return row
    row["pid_alive"] = _pid_is_alive(row.get("pid"))
    try:
        idle_s = time.time() - datetime.strptime(row["updated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return row
    if row["pid_alive"] or idle_s < DEAD_WORKER_GRACE_S:
        return row
    err = "The background worker stopped before it reported a result (crash, restart or shutdown)."
    job_update(row["id"], status="failed", finished_at=utc_now(), error=err)
    return {**row, "status": "failed", "error": err}


def job_cancel(job_id: str) -> Dict[str, Any]:
    row = job_get(job_id)
    if not row:
        return {"ok": False, "error": f"Job not found: {job_id}"}
    if row["status"] in ("completed", "failed", "cancelled"):
        return {"ok": True, "already_terminal": True, "status": row["status"], "job_id": job_id}
    pid = row.get("pid")
    killed = False
    if pid and _pid_is_worker(int(pid), job_id):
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
    out: Dict[str, Any] = {"ok": True, "job_id": job_id, "killed": killed, "status": "cancelled"}
    if pid and not killed:
        out["note"] = "No separate worker process was found to stop. A run that is already in progress ends by itself; its result is ignored."
    return out


# ---------------------------------------------------------------------------
# Peer Mesh Client Helper
# ---------------------------------------------------------------------------

def _mesh_token() -> str:
    env_tok = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if env_tok:
        return env_tok
    if MESH_TOKEN_FILE.exists():
        return MESH_TOKEN_FILE.read_text(encoding="utf-8").strip()
    return ""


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


def _peer_is_linux(peer_name: str) -> bool:
    peers = (_mesh_peers().get("peers") or {})
    meta = peers.get(peer_name) or {}
    return str(meta.get("os") or "").lower() == "linux"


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
    peer_meta = peers.get(target)
    if not peer_meta:
        for pname, pmeta in peers.items():
            if pname.lower() == target.lower():
                target, peer_meta = pname, pmeta
                break
    if not peer_meta or not peer_meta.get("url"):
        raise ValueError(f"Unknown mesh peer '{node}'. Known peers: {list(peers.keys())}")
    return target, str(peer_meta["url"]).rstrip("/"), False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def open_no_redirect(req: urllib.request.Request, timeout: float) -> Any:
    """urlopen() that refuses redirects: urllib would re-send the Authorization header to the new host."""
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    return opener.open(req, timeout=timeout)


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
    try:
        with open_no_redirect(req, timeout) as resp:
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
        out: Dict[str, Any] = {"ok": False, "error": str(e)}
        if isinstance(getattr(e, "reason", None), (ConnectionRefusedError, socket.gaierror)):
            out["not_sent"] = True  # nobody received the request, so doing the work another way is safe
        return out


def mesh_post(node: str, path: str, body: Dict[str, Any], timeout: int = 240, client: str = "agy-bridge") -> Dict[str, Any]:
    cname, base, _ = _resolve_node_endpoint(node)
    tok = _mesh_token()
    if not tok:
        return {"ok": False, "not_sent": True, "error": f"Peer Mesh token missing at {MESH_TOKEN_FILE}"}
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
) -> Dict[str, Any]:
    env = enriched_env()
    child_depth = os.environ.get("AGENT_BRIDGE_CHILD_DEPTH", "").strip()
    if child_depth:
        env["AGENT_BRIDGE_DEPTH"] = child_depth
    child_origin = os.environ.get("AGENT_BRIDGE_CHILD_ORIGIN", "").strip()
    if child_origin:
        env["AGENT_BRIDGE_ORIGIN"] = child_origin
    agy_bin = find_bin("agy", env)
    if not agy_bin:
        return {"ok": False, "error": "agy binary not found in PATH"}
    cmd = [agy_bin, "-p", prompt, "--output-format", "json", "--sandbox"]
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
) -> Dict[str, Any]:
    cname, _, is_local = _resolve_node_endpoint(node)
    # When invoked from a depth-guarded peer bridge (e.g. Claude --toolset claude), run local agy directly
    # so AGENT_BRIDGE_DEPTH=1 propagates cleanly into the child process (guaranteed 1-hop recursion immunity).
    if is_local and os.environ.get("AGENT_BRIDGE_CHILD_DEPTH", "").strip():
        prefer_mesh = False
    # Another machine can only be reached through its daemon, so long jobs there run with the daemon's limit.
    if not is_local or (prefer_mesh and timeout <= MESH_MAX_TIMEOUT_S):
        body: Dict[str, Any] = {
            "prompt": prompt,
            "timeout": min(max(timeout, 15), MESH_MAX_TIMEOUT_S),
            "sandbox": True,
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
        # Run it directly only if the daemon clearly did not take the job; after a timeout or a dropped
        # connection the agent may already be working, and a second run would do everything twice.
        status = int(res.get("http_status") or 0)
        not_taken = bool(res.get("not_sent")) or 400 <= status < 500 or status == 503
        if res.get("ok") or not is_local or "job_id" in res or not not_taken:
            parsed = res.get("parsed") if isinstance(res.get("parsed"), dict) else None
            unclear = "" if res.get("ok") or "job_id" in res or not_taken else " (the agent may still be running; check Peer Mesh activity before you try again)"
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
                "error": str(res.get("error") or "") + unclear,
                "stderr": redact(str(res.get("stderr") or "")[-2000:]) if not res.get("ok") else "",
            }
    return _run_agy_direct(
        prompt,
        model=model,
        effort=effort,
        conversation_id=conversation_id,
        continue_last=continue_last,
        cwd=cwd,
        add_dirs=add_dirs,
        timeout=timeout,
    )


_MULTIMODAL_MIME_EXT: Dict[str, str] = {
    "image/webp": ".webp",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "audio/webm": ".webm",
    "audio/webm;codecs=opus": ".webm",
    "audio/mp4": ".m4a",
    "audio/m4a": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/ogg;codecs=opus": ".ogg",
}


def run_multimodal(
    prompt: str,
    *,
    media: Optional[List[Dict[str, Any]]] = None,
    model: str = "gemini-4-neon-xhigh",
    effort: str = "",
    json_schema: Optional[Dict[str, Any]] = None,
    allow_web_search: bool = False,
    timeout: int = 180,
) -> Dict[str, Any]:
    """Run Antigravity (`agy -p`) over ephemeral staged image/audio media with optional strict JSON Schema.

    Executes strictly inside an isolated temporary directory (`--sandbox --disable-slash-commands`)
    so remote callers (e.g. Cloudflare Workers) can invoke your subscription vision/audio models
    without arbitrary filesystem or shell access.
    """
    import tempfile

    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        return {"ok": False, "error": "prompt is required"}
    media_list = media if isinstance(media, list) else []
    if len(media_list) > 4:
        return {"ok": False, "error": "At most 4 media attachments allowed per request"}

    env = enriched_env()
    child_depth = os.environ.get("AGENT_BRIDGE_CHILD_DEPTH", "").strip()
    if child_depth:
        env["AGENT_BRIDGE_DEPTH"] = child_depth
    child_origin = os.environ.get("AGENT_BRIDGE_CHILD_ORIGIN", "").strip()
    if child_origin:
        env["AGENT_BRIDGE_ORIGIN"] = child_origin
    agy_bin = find_bin("agy", env)
    if not agy_bin:
        return {"ok": False, "error": "agy binary not found in PATH"}

    model_name = (model or "gemini-4-neon-xhigh").strip()
    eff = effective_effort(model_name, effort)
    run_timeout = max(20, min(int(timeout or 180), 300))

    t0 = time.time()
    try:
        with tempfile.TemporaryDirectory(prefix="agy_mm_") as tmpdir:
            tmp_path = Path(tmpdir)
            staged_paths: List[str] = []
            total_bytes = 0
            for idx, item in enumerate(media_list):
                if not isinstance(item, dict):
                    continue
                mime_raw = str(item.get("mime") or "").strip().lower()
                mime_base = mime_raw.split(";")[0].strip()
                ext = _MULTIMODAL_MIME_EXT.get(mime_raw) or _MULTIMODAL_MIME_EXT.get(mime_base)
                if not ext:
                    return {"ok": False, "error": f"Unsupported media mime type: {mime_raw or 'empty'}"}
                b64_data = str(item.get("b64") or "").strip()
                if not b64_data:
                    continue
                if "," in b64_data[:64] and b64_data.startswith("data:"):
                    b64_data = b64_data.split(",", 1)[1]
                try:
                    raw_bytes = base64.b64decode(b64_data, validate=False)
                except Exception as e:
                    return {"ok": False, "error": f"Invalid base64 in media[{idx}]: {e}"}
                total_bytes += len(raw_bytes)
                if total_bytes > 8 * 1024 * 1024:
                    return {"ok": False, "error": "Total decoded media exceeds 8 MB limit"}
                fpath = tmp_path / f"media_{idx}{ext}"
                fpath.write_bytes(raw_bytes)
                staged_paths.append(str(fpath))

            schema_path: Optional[Path] = None
            if isinstance(json_schema, dict) and json_schema:
                schema_path = tmp_path / "schema.json"
                schema_path.write_text(json.dumps(json_schema), encoding="utf-8")

            if staged_paths:
                files_str = ", ".join(staged_paths)
                if allow_web_search:
                    full_prompt = (
                        f"Use read_file to inspect ONLY the attached media file(s): {files_str}\n"
                        f"You may use search_web for live web/market research and must cite ONLY URLs actually returned by search_web.\n"
                        f"Do not run shell commands and do not access any other local files.\n\n"
                        f"{clean_prompt}"
                    )
                else:
                    full_prompt = (
                        f"Use read_file to inspect ONLY the attached media file(s): {files_str}\n"
                        f"Do not run shell commands, do not search the web, and do not access any other files.\n\n"
                        f"{clean_prompt}"
                    )
            else:
                if allow_web_search:
                    full_prompt = (
                        "You may use search_web for live web/market research and must cite ONLY URLs actually returned by search_web.\n"
                        "Do not run shell commands and do not access any local files.\n\n"
                        f"{clean_prompt}"
                    )
                else:
                    full_prompt = (
                        "Do not run shell commands, do not search the web, and do not access any local files.\n\n"
                        f"{clean_prompt}"
                    )

            cmd = [
                agy_bin,
                "--model",
                model_name,
                "--output-format",
                "json",
                "--disable-slash-commands",
                "--sandbox",
                "--dangerously-skip-permissions",
                "--add-dir",
                tmpdir,
            ]
            if eff:
                cmd.extend(["--effort", eff])
            if schema_path is not None:
                cmd.extend(["--json-schema", str(schema_path)])
            cmd.extend(["-p", full_prompt])

            proc = subprocess.run(
                cmd,
                cwd=tmpdir,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=run_timeout,
                **no_window_kwargs(),
            )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "node": self_host(),
            "model": model_name,
            "error": f"agy multimodal timed out after {run_timeout}s",
            "duration_ms": int((time.time() - t0) * 1000),
        }
    except Exception as e:
        return {
            "ok": False,
            "node": self_host(),
            "model": model_name,
            "error": redact(str(e)),
            "duration_ms": int((time.time() - t0) * 1000),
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
        structured = parsed.get("structured_output")
        resp_text = str(parsed.get("response") or parsed.get("result") or "")
        if structured is None and resp_text:
            m = re.search(r"\{[\s\S]*\}", resp_text)
            if m:
                try:
                    structured = json.loads(m.group(0))
                except Exception:
                    structured = None
        ok = proc.returncode == 0 and str(parsed.get("status", "SUCCESS")).upper() == "SUCCESS"
        return {
            "ok": ok,
            "node": self_host(),
            "model": model_name,
            "conversation_id": str(parsed.get("conversation_id") or ""),
            "structured_output": redact_obj(structured) if structured is not None else None,
            "response": redact(resp_text),
            "duration_ms": dur_ms,
            "usage": parsed.get("usage"),
            "stderr": redact(stderr_s[-1500:]) if not ok else "",
        }

    return {
        "ok": False,
        "node": self_host(),
        "model": model_name,
        "error": redact(stderr_s[-1500:] or stdout_s[-1500:] or f"agy exited with rc={proc.returncode}"),
        "duration_ms": dur_ms,
    }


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
    cortex_scripts = PLUGINS_DIR / "cortex" / "scripts"
    if not cortex_scripts.exists():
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

        conn = sqlite3.connect(str(CORTEX_DB), timeout=15.0)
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
    # Guard against runaway paid Gemini API spend (max 5 managed deep-research calls/hour)
    try:
        conn = init_jobs_db()
        try:
            cutoff = datetime.fromtimestamp(time.time() - 3600, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            recent_n = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE engine IN ('gemini-api', 'both') AND created_at >= ?",
                (cutoff,),
            ).fetchone()[0]
        finally:
            conn.close()
        if int(recent_n) > 5:
            return {"ok": False, "engine": "gemini-api", "error": "Rate limit exceeded: max 5 paid gemini-api deep-research runs per hour."}
    except Exception:
        pass
    env = enriched_env()
    bin_path = find_bin("gemini-api", env)
    if not bin_path:
        return {"ok": False, "error": "gemini-api CLI is not installed"}

    # Auto-resolve GEMINI_API_KEY from optional 1Password ref in config.json if not already in env
    gemini_op_ref = str(load_bridge_config().get("gemini_api_op_ref") or "").strip()
    if not env.get("GEMINI_API_KEY") and gemini_op_ref:
        try:
            op_env = dict(env)
            tok_file = Path.home() / ".config" / "op" / "bot-service-token"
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
    start_cmd = [bin_path, "agent", "run", topic, "--agent", agent_id, "--background", "-o", "json"]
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
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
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
    Path(private_file(report_path)).write_text(header + (content or "_No content returned._") + "\n", encoding="utf-8")
    idx = _index_report_in_cortex(report_path, f"Deep Research: {topic}", conversation_id=conversation_id)
    return report_path, idx


def _register_research_ledger(
    *,
    session_id: str = "",
    topic: str,
    conversation_id: str = "",
    artifact_path: str = "",
    phase: str = "phase0_internal",
    finalize: bool = False,
    summary: str = "",
) -> str:
    """Optional bridge hook: register/update headless deep-research jobs inside ~/.config/deep-research/ledger.db."""
    dr_scripts = PLUGINS_DIR / "deep-research" / "scripts"
    if not dr_scripts.is_dir():
        return session_id
    try:
        if str(dr_scripts) not in sys.path:
            sys.path.insert(0, str(dr_scripts))
        import research_db  # type: ignore

        conn = research_db.connect_db()
        try:
            if not finalize:
                b = research_db.upsert_session(
                    conn,
                    session_id=session_id or None,
                    title=topic[:180],
                    question=topic,
                    tier="deep",
                    mode="hybrid",
                    engine="run_workflow",
                    phase=phase,
                    conversation_id=conversation_id,
                    tags="grokbot-bridge,headless",
                )
                return str(b["session"]["id"])
            if session_id:
                research_db.update_dossier_lifecycle(
                    conn,
                    session_id=session_id,
                    status="completed",
                    artifact_path=artifact_path or None,
                    notes=(summary[:400] if summary else None),
                )
            return session_id
        finally:
            conn.close()
    except Exception:
        return session_id


def _execute_job_inline(job_id: str) -> Dict[str, Any]:
    """Execute a queued job synchronously (called either directly or inside a detached worker process)."""
    row = job_get(job_id)
    if not row:
        return {"ok": False, "error": f"Job not found: {job_id}"}
    meta = json.loads(row.get("meta_json") or "{}")
    if row["status"] == "cancelled":
        return {"ok": False, "job_id": job_id, "status": "cancelled", "error": "Cancelled before it started"}
    job_update(job_id, status="running", pid=os.getpid())
    t0 = time.time()

    kind = row["kind"]
    engine = row["engine"]
    node = row["node"]
    prompt = row["prompt"]
    full_prompt = _prompt_file(job_id)
    if full_prompt.exists():
        prompt = full_prompt.read_text(encoding="utf-8")
        full_prompt.unlink()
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

            if engine in ("gemini-api", "both"):
                errors.append(
                    f"Forbidden engine='{engine}': paid gemini-api deep-research is disabled by the Subscription-Only policy; use engine='antigravity'."
                )

            dr_session_id = ""
            if engine == "antigravity":
                dr_session_id = _register_research_ledger(topic=prompt, conversation_id=conv_id, phase="phase0_internal")
                dr_prompt = f"[session_id={dr_session_id}] {prompt}" if dr_session_id else prompt
                sk_prompt, _ = build_skill_prompt("deep-research", dr_prompt)
                dr_model = model or "gemini-4-neon-xhigh"
                agy_res = run_ask(
                    sk_prompt,
                    node=node,
                    model=dr_model,
                    effort=effective_effort(dr_model, effort),
                    conversation_id=conv_id,
                    timeout=int(meta.get("timeout", 1800)),
                    prefer_mesh=(int(meta.get("timeout", 1800)) <= 580),
                )
                if agy_res.get("conversation_id"):
                    out_conv = agy_res["conversation_id"]
                if agy_res.get("ok"):
                    ok_any = True
                    sections.append("## Antigravity Multi-Agent Deep Research\n\n" + (agy_res.get("response") or ""))
                else:
                    errors.append(f"antigravity: {agy_res.get('error') or agy_res.get('stderr')}")

            combined = "\n\n---\n\n".join(sections).strip()
            report_path, idx = _save_research_report(job_id, prompt, engine, combined or "\n".join(errors), conversation_id=out_conv)
            if dr_session_id and ok_any:
                _register_research_ledger(
                    session_id=dr_session_id,
                    topic=prompt,
                    conversation_id=out_conv,
                    artifact_path=str(report_path),
                    finalize=True,
                    summary=f"Headless grokbot-bridge job {job_id} saved to {report_path.name}",
                )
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
        if webhook_routine and (job_get(job_id) or {}).get("status") != "cancelled":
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
    BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
    worker_env = enriched_env()
    child_depth = os.environ.get("AGENT_BRIDGE_CHILD_DEPTH", "").strip()
    if child_depth:
        worker_env["AGENT_BRIDGE_DEPTH"] = child_depth
    child_origin = os.environ.get("AGENT_BRIDGE_CHILD_ORIGIN", "").strip()
    if child_origin:
        worker_env["AGENT_BRIDGE_ORIGIN"] = child_origin
    with open(private_file(log_path), "a", encoding="utf-8") as lf:
        proc = subprocess.Popen(
            cmd,
            stdout=lf,
            stderr=lf,
            stdin=subprocess.DEVNULL,
            env=worker_env,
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


def open_antigravity_conversation(
    *,
    prompt: str = "",
    conversation_id: str = "",
    mode: str = "remote",
    node: str = "",
    cwd: str = "",
    model: str = "",
    plugin_name: str = "",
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
            elif _peer_is_linux(cname):
                cmd = f"xdg-open {shlex.quote(uri)} >/dev/null 2>&1 &"
                r = mesh_post(cname, "/v1/exec", {"command": cmd}, timeout=20)
            else:
                cmd = f"Start-Process {_ps_single_quote(uri)}"
                r = mesh_post(cname, "/v1/exec", {"command": cmd, "shell": "powershell"}, timeout=20)
            return {"ok": bool(r.get("ok")), "mode": "app", "node": cname, "uri": uri, "detail": r}
        if IS_WINDOWS:
            os.startfile(uri)  # type: ignore[attr-defined]
        elif IS_MACOS:
            subprocess.Popen(["open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            return {"ok": False, "mode": "app", "node": cname, "uri": uri, "error": "xdg-open not found on Linux"}
        return {"ok": True, "mode": "app", "node": cname, "uri": uri}

    if mode == "terminal":
        agy_args = ["agy", "--remote-control"]
        if conversation_id:
            agy_args.extend(["--resume", conversation_id])
        elif prompt:
            agy_args.extend(["-i", prompt])
        if model:
            agy_args.extend(["--model", model])
        run_cwd = cwd or str(Path.home())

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
            elif _peer_is_linux(cname):
                linux_term = (
                    f'for t in ghostty alacritty kitty foot xdg-terminal-exec; do '
                    f'if command -v "$t" >/dev/null 2>&1; then nohup "$t" -e bash -lc {shlex.quote(posix_shell_cmd + "; exec bash")} >/dev/null 2>&1 & exit 0; fi; '
                    f'done; exit 1'
                )
                r = mesh_post(cname, "/v1/exec", {"command": linux_term}, timeout=25)
                return {"ok": bool(r.get("ok")), "mode": "terminal", "node": cname, "command": posix_shell_cmd, "detail": r}
            else:
                cmd = (
                    "Start-Process wt.exe -ArgumentList @("
                    "'-w','0','new-tab','-d',"
                    f"{_ps_single_quote(run_cwd)},"
                    "'--','powershell.exe','-NoExit','-EncodedCommand',"
                    f"{_ps_single_quote(ps_encoded)})"
                )
                r = mesh_post(cname, "/v1/exec", {"command": cmd, "shell": "powershell"}, timeout=25)
                return {"ok": bool(r.get("ok")), "mode": "terminal", "node": cname, "detail": r}

        if IS_WINDOWS:
            wt = shutil.which("wt.exe") or shutil.which("wt")
            if wt:
                subprocess.Popen(
                    [wt, "-w", "0", "new-tab", "-d", run_cwd, "--", "powershell.exe", "-NoExit", "-EncodedCommand", ps_encoded],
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
            for term in ("ghostty", "alacritty", "kitty", "foot", "xdg-terminal-exec"):
                tb = shutil.which(term)
                if tb:
                    subprocess.Popen(
                        [tb, "-e", "bash", "-lc", f"{posix_shell_cmd}; exec bash"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    launcher = term
                    break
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
        seed_resp = run_ask(prompt, node=cname, model=model, cwd=cwd, timeout=240)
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
# Direct Shared Cortex, Life OS & Homelab Stack Operations (Zero-Hop)
# ---------------------------------------------------------------------------

_MODULE_LOAD_LOCK = threading.Lock()
_CORTEX_MODULES_CACHE: Optional[Tuple[Any, Any]] = None
_HOMELAB_MODULE_CACHE: Optional[Any] = None

LIFE_MUTATING_TOOLS = {
    "life_correspondence_triage",
    "life_finance_manage",
    "life_finance_sync",
    "life_sync_local",
    "life_agent_run",
    "life_agent_cancel",
    "life_agent_dismiss",
    "ccpa_upsert_case",
    "broker_registry_update",
    "account_upsert",
    "account_select_for_deletion",
    "account_update_security",
    "spam_upsert_sender",
    "data_sharing_upsert",
    "osint_record_finding",
    "debt_case_upsert",
}


def _resolve_plugin_scripts_dir(plugin_name: str, marker_file: str) -> Optional[Path]:
    for cand in (
        Path(__file__).resolve().parents[2] / plugin_name / "scripts",
        PLUGINS_DIR / plugin_name / "scripts",
    ):
        if (cand / marker_file).is_file():
            return cand
    return None


def _load_cortex_modules() -> Optional[Tuple[Any, Any]]:
    global _CORTEX_MODULES_CACHE
    with _MODULE_LOAD_LOCK:
        if _CORTEX_MODULES_CACHE is not None:
            return _CORTEX_MODULES_CACHE
        sdir = _resolve_plugin_scripts_dir("cortex", "cortex_mcp.py") or _resolve_plugin_scripts_dir("cortex-memory", "cortex_mcp.py")
        if not sdir:
            return None
        try:
            if str(sdir) not in sys.path:
                sys.path.insert(0, str(sdir))
            import cortex_engine as ce  # type: ignore
            import cortex_mcp as cm  # type: ignore

            _CORTEX_MODULES_CACHE = (cm, ce)
            return _CORTEX_MODULES_CACHE
        except Exception:
            return None


def _load_homelab_module() -> Optional[Any]:
    global _HOMELAB_MODULE_CACHE
    with _MODULE_LOAD_LOCK:
        if _HOMELAB_MODULE_CACHE is not None:
            return _HOMELAB_MODULE_CACHE
        sdir = _resolve_plugin_scripts_dir("homelab", "homelab_hub_mcp.py") or _resolve_plugin_scripts_dir("homelab-hub", "homelab_hub_mcp.py")
        if not sdir:
            return None
        try:
            if str(sdir) not in sys.path:
                sys.path.insert(0, str(sdir))
            import homelab_hub_mcp as hm  # type: ignore

            _HOMELAB_MODULE_CACHE = hm
            return _HOMELAB_MODULE_CACHE
        except Exception:
            return None


def _normalize_mcp_response(raw: Any) -> Dict[str, Any]:
    """Normalize a sibling MCP server's handle_tool() return dict into a redacted JSON-ready dict."""
    if not isinstance(raw, dict):
        return {"ok": True, "result": redact_obj(raw)}
    is_err = bool(raw.get("isError"))
    structured = raw.get("structuredContent")
    content_blocks = raw.get("content") if isinstance(raw.get("content"), list) else []
    images = [b for b in content_blocks if isinstance(b, dict) and b.get("type") == "image"]
    text_parts = [str(b.get("text") or "") for b in content_blocks if isinstance(b, dict) and b.get("type") == "text"]
    joined_text = "\n".join(p for p in text_parts if p).strip()

    out: Dict[str, Any]
    if isinstance(structured, dict):
        out = dict(redact_obj(structured))
        if "ok" not in out:
            out["ok"] = not is_err
        if joined_text and "summary_text" not in out and not joined_text.lstrip().startswith("{"):
            out["summary_text"] = redact(joined_text)[:4000]
    elif joined_text:
        parsed: Any = None
        if joined_text.startswith(("{", "[")):
            try:
                parsed = json.loads(joined_text)
            except Exception:
                parsed = None
        if isinstance(parsed, dict):
            out = dict(redact_obj(parsed))
            if "ok" not in out:
                out["ok"] = not is_err
        elif isinstance(parsed, list):
            out = {"ok": not is_err, "count": len(parsed), "items": redact_obj(parsed)}
        else:
            out = {"ok": not is_err, "error" if is_err else "text": redact(joined_text)}
    else:
        out = {"ok": not is_err}

    if is_err and out.get("ok") is not False:
        out["ok"] = False
    if images:
        out["_mcp_images"] = images
    return out


def discover_sibling_tool_schemas(
    *,
    life_names: Optional[set] = None,
    homelab_names: Optional[set] = None,
    cortex_names: Optional[set] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Discover exact MCP tool schemas from installed sibling plugins (life-os, homelab-hub, cortex)."""
    discovered: Dict[str, List[Dict[str, Any]]] = {"life": [], "homelab": [], "cortex": []}

    def _clean_schema(t: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "name": str(t["name"]),
            "description": str(t.get("description") or ""),
            "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}},
        }

    if life_names:
        try:
            lm, _ = _load_life_modules()
            for t in getattr(lm, "TOOLS", []):
                if t.get("name") in life_names:
                    discovered["life"].append(_clean_schema(t))
        except Exception:
            pass

    if homelab_names:
        hm = _load_homelab_module()
        if hm is not None:
            for t in getattr(hm, "TOOLS", []):
                if t.get("name") in homelab_names:
                    discovered["homelab"].append(_clean_schema(t))

    if cortex_names:
        mods = _load_cortex_modules()
        if mods is not None:
            cm, _ = mods
            for t in getattr(cm, "TOOLS", []):
                if t.get("name") in cortex_names:
                    discovered["cortex"].append(_clean_schema(t))

    return discovered


def cortex_dispatch(
    tool_name: str,
    args: Dict[str, Any],
    *,
    cortex_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Execute a Cortex 2.0 Hub MCP tool directly via cortex_mcp.handle_tool()."""
    mods = _load_cortex_modules()
    if mods is None:
        return {"ok": False, "error": "cortex plugin not installed on this workstation"}
    cm, ce = mods
    cdir = Path(cortex_dir) if cortex_dir is not None else CORTEX_DIR
    conn = ce.init_cortex_db(cdir)
    try:
        raw = cm.handle_tool(tool_name, args or {}, cdir, conn)
        out = _normalize_mcp_response(raw)
        out.setdefault("host", self_host())
        return out
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return {"ok": False, "host": self_host(), "error": redact(str(exc))}
    finally:
        conn.close()


def life_dispatch(
    tool_name: str,
    args: Dict[str, Any],
    *,
    data_dir: Optional[Path] = None,
    auto_sync_writes: bool = True,
) -> Dict[str, Any]:
    """Execute a Life OS MCP tool directly via life_mcp.handle_tool() with automatic peer sync on writes."""
    try:
        lm, _ = _load_life_modules()
    except Exception as exc:
        return {"ok": False, "error": f"life-os plugin not available: {redact(str(exc))}"}
    ddir = _resolve_life_data_dir(data_dir)
    conn = lm.init_db(ddir)
    try:
        raw = lm.handle_tool(tool_name, args or {}, conn, ddir)
        out = _normalize_mcp_response(raw)
        out.setdefault("host", self_host())
        if auto_sync_writes and out.get("ok") is not False and tool_name in LIFE_MUTATING_TOOLS:
            out["peer_sync"] = _trigger_life_peer_sync(ddir, mode="thread", timeout=5.0)
        return out
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        return {"ok": False, "host": self_host(), "error": redact(str(exc))}
    finally:
        conn.close()


def homelab_dispatch(tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Execute a Homelab Stack / Smart Home / Peer Mesh / Tailscale tool directly via homelab_hub_mcp.handle_tool()."""
    hm = _load_homelab_module()
    if hm is None:
        return {"ok": False, "error": "homelab-hub plugin not installed on this workstation"}
    try:
        raw = hm.handle_tool(tool_name, args or {})
        out = _normalize_mcp_response(raw)
        out.setdefault("host", self_host())
        return out
    except Exception as exc:
        return {"ok": False, "host": self_host(), "error": redact(str(exc))}


def cortex_search(
    query: str = "",
    category: str = "",
    limit: int = 12,
    tier: str = "",
    include_superseded: bool = False,
) -> Dict[str, Any]:
    if _load_cortex_modules() is not None and CORTEX_DB.exists():
        res = cortex_dispatch(
            "memory_search",
            {
                "query": query,
                "category": category,
                "tier": tier,
                "limit": max(1, min(int(limit), 50)),
                "include_superseded": include_superseded,
            },
        )
        if res.get("ok") is not False:
            items = res.get("items") if isinstance(res.get("items"), list) else res.get("memories", [])
            return {"ok": True, "host": self_host(), "count": len(items), "memories": items}
    if not CORTEX_DB.exists():
        return {"ok": False, "error": f"Cortex DB not found at {CORTEX_DB}"}
    conn = sqlite3.connect(str(CORTEX_DB), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        lim = max(1, min(int(limit), 50))
        if query.strip():
            tokens = re.findall(r"[A-Za-z0-9_.\-]+", query)
            safe_q = query.replace('"', '""')
            fts_q = " OR ".join(f'"{t}"' for t in tokens[:10]) if tokens else f'"{safe_q}"'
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


def cortex_store(
    title: str,
    content: str,
    category: str = "fact",
    tags: str = "",
    importance: int = 3,
    pinned: bool = False,
    memory_tier: str = "",
    supersedes_id: Optional[int] = None,
    valid_until: Optional[str] = None,
    workspace_hint: str = "",
) -> Dict[str, Any]:
    if _load_cortex_modules() is not None and CORTEX_DB.exists():
        payload: Dict[str, Any] = {
            "title": title.strip(),
            "content": redact(content.strip()),
            "category": category or "fact",
            "tags": tags.strip() or "grokbot",
            "importance": max(1, min(int(importance), 5)),
            "pinned": bool(pinned),
        }
        if memory_tier:
            payload["memory_tier"] = memory_tier
        if supersedes_id is not None:
            payload["supersedes_id"] = int(supersedes_id)
        if valid_until:
            payload["valid_until"] = valid_until
        if workspace_hint:
            payload["workspace_hint"] = workspace_hint
        res = cortex_dispatch("memory_store", payload)
        if res.get("ok") is not False:
            return {
                "ok": True,
                "id": res.get("stored_id"),
                "uuid": res.get("uuid"),
                "memory_tier": res.get("memory_tier"),
                "superseded": res.get("superseded"),
                "title": title,
                "category": category,
                "peer_synced": True,
            }
    if not CORTEX_DB.exists():
        return {"ok": False, "error": f"Cortex DB not found at {CORTEX_DB}"}
    conn = sqlite3.connect(str(CORTEX_DB), timeout=15.0)
    try:
        cur = conn.execute(
            """
            INSERT INTO memories (category, title, content, tags, importance, pinned, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
            """,
            (category, title.strip(), redact(content.strip()), tags.strip(), max(1, min(int(importance), 5)), 1 if pinned else 0),
        )
        mem_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    sync_ok = False
    try:
        cortex_scripts = PLUGINS_DIR / "cortex" / "scripts"
        if not cortex_scripts.exists():
            cortex_scripts = PLUGINS_DIR / "cortex-memory" / "scripts"
        if str(cortex_scripts) not in sys.path:
            sys.path.insert(0, str(cortex_scripts))
        import cortex_sync  # type: ignore

        cortex_sync.sync_with_peers(cortex_dir=CORTEX_DIR, timeout=6.0)
        sync_ok = True
    except Exception:
        pass
    return {"ok": True, "id": mem_id, "title": title, "category": category, "peer_synced": sync_ok}


def cortex_artifacts_search(query: str = "", limit: int = 15, host: str = "", doc_type: str = "") -> Dict[str, Any]:
    if _load_cortex_modules() is not None and CORTEX_DB.exists():
        res = cortex_dispatch(
            "artifact_search",
            {"query": query, "host": host, "doc_type": doc_type, "limit": max(1, min(int(limit), 50))},
        )
        if res.get("ok") is not False:
            items = res.get("items") if isinstance(res.get("items"), list) else res.get("artifacts", [])
            return {"ok": True, "count": len(items), "artifacts": items}
    if not CORTEX_DB.exists():
        return {"ok": False, "error": f"Cortex DB not found at {CORTEX_DB}"}
    conn = sqlite3.connect(str(CORTEX_DB), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        lim = max(1, min(int(limit), 50))
        if query.strip():
            tokens = re.findall(r"[A-Za-z0-9_.\-]+", query)
            safe_q = query.replace('"', '""')
            fts_q = " OR ".join(f'"{t}"' for t in tokens[:10]) if tokens else f'"{safe_q}"'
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
    rich: Dict[str, Any] = {}
    try:
        res = life_dispatch("life_briefing", {}, auto_sync_writes=False)
        if res.get("ok") is not False:
            rich = res
    except Exception:
        rich = {}

    conn = sqlite3.connect(str(LIFE_OS_DB), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        actions = [
            dict(r)
            for r in conn.execute(
                """
                SELECT slug, title, domain, priority, status, due_date, amount_usd, next_step, owner, updated_at
                FROM action_items
                WHERE status IN ('open', 'in_progress', 'waiting', 'blocked')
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
        vault_dates = [
            dict(r)
            for r in conn.execute(
                """
                SELECT slug, category, name, identifier, status, key_date, portal_url
                FROM obligations_and_accounts
                WHERE key_date != ''
                ORDER BY key_date ASC
                LIMIT 20
                """
            ).fetchall()
        ]
        out: Dict[str, Any] = dict(rich)
        out["ok"] = True
        out["host"] = self_host()
        out["status_counts"] = counts
        out["open_actions"] = actions
        out["vault_key_dates"] = vault_dates
        return out
    finally:
        conn.close()


def life_search(query: str, limit: int = 15) -> Dict[str, Any]:
    if not LIFE_OS_DB.exists():
        return {"ok": False, "error": f"Life OS DB not found at {LIFE_OS_DB}"}
    lim = max(1, min(int(limit), 50))
    try:
        res = life_dispatch("life_search", {"query": query, "limit": lim}, auto_sync_writes=False)
        if res.get("ok") is not False:
            res.setdefault("query", query)
            if "actions" in res and "action_items" not in res:
                res["action_items"] = res["actions"]
            res.setdefault("count", len(res.get("action_items") or []))
            return res
    except Exception:
        pass
    conn = sqlite3.connect(str(LIFE_OS_DB), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        like = f"%{query.strip()}%"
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
# Scoped Life OS Write-Back Helpers (Allowlisted; Reuses life_mcp + Async Sync)
# ---------------------------------------------------------------------------

ALLOWED_LIFE_ACTION_STATUSES = {"open", "in_progress", "waiting", "blocked", "snoozed", "done", "dismissed"}
ALLOWED_LIFE_PRIORITIES = {"P0", "P1", "P2", "P3"}
ALLOWED_LIFE_OWNERS = {"mischa", "agent", "external"}
ALLOWED_LIFE_RUN_STATUSES = {"completed", "needs_input", "failed"}
ALLOWED_ACTION_UPSERT_KEYS = {
    "slug", "title", "domain", "priority", "status", "due_date", "amount_usd",
    "summary", "next_step", "owner", "tags", "source_refs", "snooze_until",
    "event_note", "merge_refs",
}
ALLOWED_OBLIGATION_UPSERT_KEYS = {
    "slug", "category", "name", "identifier", "status", "key_date",
    "portal_url", "drive_file_id", "contact_info", "details", "event_note",
}
FORBIDDEN_LIFE_SCOPE_PATTERNS = (
    "plaid_secrets",
    "bot-service-token",
    "webhook_secrets",
    "op_service_account_token",
    "secret.hex",
    "bridge_token",
)

_LIFE_SYNC_LOCK = threading.Lock()
_LIFE_SYNC_RUNNING = False
_LIFE_SYNC_PENDING = False
_LIFE_SYNC_LAST: Dict[str, Any] = {}


def _resolve_life_scripts_dir() -> Path:
    sibling = Path(__file__).resolve().parents[2] / "life-os" / "scripts"
    if (sibling / "life_mcp.py").exists():
        return sibling
    installed = PLUGINS_DIR / "life-os" / "scripts"
    if (installed / "life_mcp.py").exists():
        return installed
    raise FileNotFoundError(f"life-os plugin scripts not found (checked {sibling} and {installed})")


def _load_life_modules() -> Tuple[Any, Any]:
    sdir = _resolve_life_scripts_dir()
    if str(sdir) not in sys.path:
        sys.path.insert(0, str(sdir))
    import life_mcp as lm  # type: ignore
    import life_sync as ls  # type: ignore
    return lm, ls


def _resolve_life_data_dir(data_dir: Optional[Path] = None) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    env_dir = (os.environ.get("LIFE_OS_DATA_DIR") or "").strip()
    if env_dir:
        return Path(env_dir)
    return CORTEX_DIR


def _assert_safe_life_scope(payload: Any) -> Optional[str]:
    """Server-side scope guard blocking inbox cleaner, Plaid/finance, life_agent_run, or secrets."""
    def _walk(obj: Any) -> Optional[str]:
        if isinstance(obj, str):
            low = obj.lower()
            for pat in FORBIDDEN_LIFE_SCOPE_PATTERNS:
                if pat in low:
                    return f"Forbidden: input references blocked Life OS scope ('{pat}')."
        elif isinstance(obj, dict):
            for k, v in obj.items():
                err = _walk(str(k)) or _walk(v)
                if err:
                    return err
        elif isinstance(obj, (list, tuple)):
            for item in obj:
                err = _walk(item)
                if err:
                    return err
        return None
    return _walk(payload)


def _prefix_grok_note(note: str, actor: str, default_text: str) -> str:
    txt = (note or "").strip() or default_text
    if actor.lower() in ("grok-bot", "grokbot") and not txt.lower().startswith("grok bot:"):
        return f"Grok Bot: {txt}"
    return txt


def _trigger_life_peer_sync(
    data_dir: Path,
    *,
    mode: str = "thread",
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Run Life OS peer sync without blocking MCP responses (coalescing background thread or detached CLI)."""
    global _LIFE_SYNC_RUNNING, _LIFE_SYNC_PENDING, _LIFE_SYNC_LAST
    req_timeout = max(2, int(round(timeout or 5.0)))

    if mode == "none":
        return {"scheduled": False, "mode": "none"}

    if mode == "wait":
        try:
            _, ls = _load_life_modules()
            res = ls.sync_with_peer(data_dir, timeout=req_timeout)
            _LIFE_SYNC_LAST = {"ts": utc_now(), "result": res}
            return {"scheduled": True, "mode": "wait", "result": res}
        except Exception as exc:
            return {"scheduled": False, "mode": "wait", "error": redact(str(exc))}

    if mode == "detached":
        try:
            sync_script = _resolve_life_scripts_dir() / "life_sync.py"
            cmd = [
                sys.executable,
                "-X",
                "utf8",
                str(sync_script),
                "--data-dir",
                str(data_dir),
                "--timeout",
                str(req_timeout),
                "--json",
            ]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=enriched_env(),
                **detached_kwargs(),
            )
            return {"scheduled": True, "mode": "detached", "pid": proc.pid, "timeout_sec": req_timeout}
        except Exception as exc:
            return {"scheduled": False, "mode": "detached", "error": redact(str(exc))}

    # Default: coalescing daemon background thread for long-lived HTTP MCP server
    with _LIFE_SYNC_LOCK:
        if _LIFE_SYNC_RUNNING:
            _LIFE_SYNC_PENDING = True
            return {"scheduled": True, "mode": "thread", "coalesced": True, "timeout_sec": req_timeout}
        _LIFE_SYNC_RUNNING = True
        _LIFE_SYNC_PENDING = False

    def _bg_worker() -> None:
        global _LIFE_SYNC_RUNNING, _LIFE_SYNC_PENDING, _LIFE_SYNC_LAST
        try:
            _, ls = _load_life_modules()
            while True:
                try:
                    res = ls.sync_with_peer(data_dir, timeout=req_timeout)
                    _LIFE_SYNC_LAST = {"ts": utc_now(), "ok": bool(res.get("ok")), "peer": res.get("peer", "")}
                except Exception as exc:
                    _LIFE_SYNC_LAST = {"ts": utc_now(), "ok": False, "error": redact(str(exc))}
                with _LIFE_SYNC_LOCK:
                    if _LIFE_SYNC_PENDING:
                        _LIFE_SYNC_PENDING = False
                        continue
                    _LIFE_SYNC_RUNNING = False
                    break
        except Exception:
            with _LIFE_SYNC_LOCK:
                _LIFE_SYNC_RUNNING = False
                _LIFE_SYNC_PENDING = False

    t = threading.Thread(target=_bg_worker, name="life-os-peer-sync", daemon=True)
    t.start()
    return {"scheduled": True, "mode": "thread", "coalesced": False, "timeout_sec": req_timeout}


def life_action_upsert(
    data: Dict[str, Any],
    *,
    actor: str = "grok-bot",
    idempotency_key: str = "",
    require_idempotency_key: bool = False,
    data_dir: Optional[Path] = None,
    sync_mode: str = "thread",
    sync_timeout: float = 5.0,
) -> Dict[str, Any]:
    if not isinstance(data, dict):
        return {"ok": False, "error": "Payload must be a JSON object"}
    scope_err = _assert_safe_life_scope(data)
    if scope_err:
        return {"ok": False, "error": scope_err, "rejected": True}

    ikey = (idempotency_key or str(data.get("idempotency_key") or "")).strip()
    if require_idempotency_key and not ikey:
        return {"ok": False, "error": "idempotency_key is required for Life OS write operations"}

    lm, _ = _load_life_modules()
    clean: Dict[str, Any] = {k: v for k, v in data.items() if k in ALLOWED_ACTION_UPSERT_KEYS}

    if "status" in clean and clean["status"] is not None and str(clean["status"]).strip():
        st = str(clean["status"]).strip().lower()
        if st not in ALLOWED_LIFE_ACTION_STATUSES:
            return {"ok": False, "error": f"Invalid status '{st}'. Allowed: {sorted(ALLOWED_LIFE_ACTION_STATUSES)}"}
        clean["status"] = st
    if "priority" in clean and clean["priority"] is not None and str(clean["priority"]).strip():
        pr = str(clean["priority"]).strip().upper()
        if pr not in ALLOWED_LIFE_PRIORITIES:
            return {"ok": False, "error": f"Invalid priority '{pr}'. Allowed: {sorted(ALLOWED_LIFE_PRIORITIES)}"}
        clean["priority"] = pr
    if "domain" in clean and clean["domain"] is not None and str(clean["domain"]).strip():
        dom = str(clean["domain"]).strip()
        if dom not in lm.DOMAINS:
            return {"ok": False, "error": f"Invalid domain '{dom}'. Allowed: {lm.DOMAINS}"}
        clean["domain"] = dom
    if "owner" in clean and clean["owner"] is not None and str(clean["owner"]).strip():
        own = str(clean["owner"]).strip().lower()
        if own not in ALLOWED_LIFE_OWNERS:
            return {"ok": False, "error": f"Invalid owner '{own}'. Allowed: {sorted(ALLOWED_LIFE_OWNERS)}"}
        clean["owner"] = own

    actor_val = (actor or "grok-bot").strip() or "grok-bot"
    clean["actor"] = actor_val
    clean["event_note"] = _prefix_grok_note(
        str(clean.get("event_note") or ""),
        actor_val,
        f"Upserted action '{clean.get('title') or clean.get('slug') or ''}'",
    )
    if ikey:
        clean["idempotency_key"] = ikey
        clean["event_id"] = lm.derive_idempotent_id("ev-act-upsert", ikey)

    ddir = _resolve_life_data_dir(data_dir)
    conn = lm.init_db(ddir)
    try:
        row = lm.upsert_action_item(conn, clean)
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc))}
    finally:
        conn.close()

    sync_info = (
        {"scheduled": False, "reason": "idempotent_replay"}
        if row.get("idempotent_replay")
        else _trigger_life_peer_sync(ddir, mode=sync_mode, timeout=sync_timeout)
    )
    return {
        "ok": True,
        "host": self_host(),
        "actor": actor_val,
        "idempotency_key": ikey,
        "event_id": row.get("event_id", ""),
        "idempotent_replay": bool(row.get("idempotent_replay", False)),
        "action_item": row,
        "peer_sync": sync_info,
    }


def life_action_complete(
    slug: str,
    *,
    status: str = "done",
    note: str = "",
    snooze_until: str = "",
    actor: str = "grok-bot",
    idempotency_key: str = "",
    require_idempotency_key: bool = False,
    data_dir: Optional[Path] = None,
    sync_mode: str = "thread",
    sync_timeout: float = 5.0,
) -> Dict[str, Any]:
    slug_clean = (slug or "").strip()
    if not slug_clean:
        return {"ok": False, "error": "slug is required"}
    scope_err = _assert_safe_life_scope({"slug": slug_clean, "status": status, "note": note, "snooze_until": snooze_until})
    if scope_err:
        return {"ok": False, "error": scope_err, "rejected": True}

    ikey = (idempotency_key or "").strip()
    if require_idempotency_key and not ikey:
        return {"ok": False, "error": "idempotency_key is required for Life OS write operations"}

    st = (status or "done").strip().lower()
    if st not in ALLOWED_LIFE_ACTION_STATUSES:
        return {"ok": False, "error": f"Invalid status '{st}'. Allowed: {sorted(ALLOWED_LIFE_ACTION_STATUSES)}"}

    lm, _ = _load_life_modules()
    ddir = _resolve_life_data_dir(data_dir)
    actor_val = (actor or "grok-bot").strip() or "grok-bot"
    ev_note = _prefix_grok_note(note, actor_val, f"Marked {st}")

    conn = lm.init_db(ddir)
    try:
        exists = conn.execute("SELECT slug FROM action_items WHERE slug = ?", (slug_clean,)).fetchone()
        if not exists:
            return {"ok": False, "error": f"Action item not found: {slug_clean}"}
        payload: Dict[str, Any] = {
            "slug": slug_clean,
            "status": st,
            "snooze_until": (snooze_until or "").strip(),
            "event_note": ev_note,
            "actor": actor_val,
        }
        if ikey:
            payload["idempotency_key"] = ikey
            payload["event_id"] = lm.derive_idempotent_id("ev-act-complete", ikey)
        row = lm.upsert_action_item(conn, payload)
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc))}
    finally:
        conn.close()

    sync_info = (
        {"scheduled": False, "reason": "idempotent_replay"}
        if row.get("idempotent_replay")
        else _trigger_life_peer_sync(ddir, mode=sync_mode, timeout=sync_timeout)
    )
    return {
        "ok": True,
        "host": self_host(),
        "actor": actor_val,
        "idempotency_key": ikey,
        "event_id": row.get("event_id", ""),
        "idempotent_replay": bool(row.get("idempotent_replay", False)),
        "action_item": row,
        "peer_sync": sync_info,
    }


def life_obligation_upsert(
    data: Dict[str, Any],
    *,
    actor: str = "grok-bot",
    idempotency_key: str = "",
    require_idempotency_key: bool = False,
    data_dir: Optional[Path] = None,
    sync_mode: str = "thread",
    sync_timeout: float = 5.0,
) -> Dict[str, Any]:
    if not isinstance(data, dict):
        return {"ok": False, "error": "Payload must be a JSON object"}
    scope_err = _assert_safe_life_scope(data)
    if scope_err:
        return {"ok": False, "error": scope_err, "rejected": True}

    ikey = (idempotency_key or str(data.get("idempotency_key") or "")).strip()
    if require_idempotency_key and not ikey:
        return {"ok": False, "error": "idempotency_key is required for Life OS write operations"}

    lm, _ = _load_life_modules()
    clean: Dict[str, Any] = {k: v for k, v in data.items() if k in ALLOWED_OBLIGATION_UPSERT_KEYS}
    actor_val = (actor or "grok-bot").strip() or "grok-bot"
    clean["actor"] = actor_val
    clean["event_note"] = _prefix_grok_note(
        str(clean.get("event_note") or ""),
        actor_val,
        f"Upserted vault card '{clean.get('name') or clean.get('slug') or ''}'",
    )
    if ikey:
        clean["idempotency_key"] = ikey
        clean["event_id"] = lm.derive_idempotent_id("ev-obl", ikey)

    ddir = _resolve_life_data_dir(data_dir)
    conn = lm.init_db(ddir)
    try:
        row = lm.upsert_obligation(conn, clean)
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc))}
    finally:
        conn.close()

    sync_info = (
        {"scheduled": False, "reason": "idempotent_replay"}
        if row.get("idempotent_replay")
        else _trigger_life_peer_sync(ddir, mode=sync_mode, timeout=sync_timeout)
    )
    return {
        "ok": True,
        "host": self_host(),
        "actor": actor_val,
        "idempotency_key": ikey,
        "event_id": row.get("event_id", ""),
        "idempotent_replay": bool(row.get("idempotent_replay", False)),
        "obligation": row,
        "peer_sync": sync_info,
    }


def life_log_run(
    action_slug: str,
    note: str,
    *,
    action_title: str = "",
    handoff_md: str = "",
    status: str = "completed",
    conversation_id: str = "",
    duration_ms: Optional[int] = None,
    idempotency_key: str = "",
    require_idempotency_key: bool = False,
    data_dir: Optional[Path] = None,
    sync_mode: str = "thread",
    sync_timeout: float = 5.0,
) -> Dict[str, Any]:
    slug_clean = (action_slug or "").strip()
    note_clean = (note or "").strip()
    if not slug_clean or not note_clean:
        return {"ok": False, "error": "action_slug and note are required"}

    scope_err = _assert_safe_life_scope(
        {"action_slug": slug_clean, "note": note_clean, "action_title": action_title, "handoff_md": handoff_md}
    )
    if scope_err:
        return {"ok": False, "error": scope_err, "rejected": True}

    ikey = (idempotency_key or "").strip()
    if require_idempotency_key and not ikey:
        return {"ok": False, "error": "idempotency_key is required for Life OS write operations"}

    st = (status or "completed").strip().lower()
    if st not in ALLOWED_LIFE_RUN_STATUSES:
        return {"ok": False, "error": f"Invalid run status '{st}'. Allowed: {sorted(ALLOWED_LIFE_RUN_STATUSES)}"}

    lm, _ = _load_life_modules()
    ddir = _resolve_life_data_dir(data_dir)
    conn = lm.init_db(ddir)
    try:
        row = lm.log_agent_run(
            conn,
            {
                "action_slug": slug_clean,
                "action_title": (action_title or "").strip(),
                "result_md": redact(note_clean),
                "handoff_md": redact((handoff_md or "").strip()),
                "host": "grok-bot",
                "playbook": "grok",
                "execution_mode": "chat",
                "status": st,
                "conversation_id": (conversation_id or "").strip(),
                "duration_ms": duration_ms,
                "idempotency_key": ikey,
            },
        )
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc))}
    finally:
        conn.close()

    sync_info = (
        {"scheduled": False, "reason": "idempotent_replay"}
        if row.get("idempotent_replay")
        else _trigger_life_peer_sync(ddir, mode=sync_mode, timeout=sync_timeout)
    )
    return {
        "ok": True,
        "host": self_host(),
        "run_host": "grok-bot",
        "idempotency_key": ikey,
        "run_id": row.get("run_id", ""),
        "event_id": row.get("event_id", ""),
        "idempotent_replay": bool(row.get("idempotent_replay", False)),
        "agent_run": row,
        "peer_sync": sync_info,
    }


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


def _is_non_public_ip(ip_obj: Any) -> bool:
    mapped = getattr(ip_obj, "ipv4_mapped", None)
    if mapped is not None:
        ip_obj = mapped
    return (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def _validate_webhook_url(raw_url: str) -> Optional[str]:
    u = (raw_url or "").strip()
    parsed = urllib.parse.urlparse(u)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return "Webhook URL must use https:// with a valid public hostname."
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in ("localhost", "ip6-localhost") or host.endswith((".local", ".internal", ".arpa", ".ts.net")):
        return f"Refusing private/internal webhook host: {host}"
    try:
        ip_obj = ipaddress.ip_address(host)
        if _is_non_public_ip(ip_obj):
            return f"Refusing non-public webhook IP: {host}"
    except ValueError:
        try:
            for info in socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM):
                addr = info[4][0]
                ip_obj = ipaddress.ip_address(addr.split("%", 1)[0])
                if _is_non_public_ip(ip_obj):
                    return f"Refusing webhook host resolving to non-public IP: {host} -> {addr}"
        except Exception:
            pass
    return None


def _write_secret_file_0600(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if IS_WINDOWS:
        path.write_text(text, encoding="utf-8")
        return
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except Exception:
            pass
        raise


def save_webhook_routine(
    name: str,
    url: str,
    *,
    secret: str = "",
    op_ref: str = "",
    bearer_token: str = "",
    set_default: bool = False,
) -> Dict[str, Any]:
    url_err = _validate_webhook_url(url)
    if url_err:
        return {"ok": False, "error": url_err}
    BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_webhooks_config()
    entry: Dict[str, Any] = {"url": url.strip(), "updated_at": utc_now()}
    if op_ref:
        entry["secret_op_ref"] = op_ref.strip()
    old_url = str(((cfg.get("routines") or {}).get(name) or {}).get("url") or "")
    new_host = bool(old_url) and urllib.parse.urlparse(old_url).netloc.lower() != urllib.parse.urlparse(url.strip()).netloc.lower()
    secrets_map: Dict[str, Any] = {}
    if WEBHOOK_SECRETS_FILE.exists():
        try:
            secrets_map = json.loads(WEBHOOK_SECRETS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    if new_host and name in secrets_map and not (secret or bearer_token):
        # The stored secret belongs to the old host; do not hand it to the new one.
        del secrets_map[name]
        _write_secret_file_0600(WEBHOOK_SECRETS_FILE, json.dumps(secrets_map, indent=2) + "\n")
    if secret or bearer_token:
        secrets_map[name] = {}
        if secret:
            secrets_map[name]["signing_secret"] = secret.strip()
        if bearer_token:
            secrets_map[name]["bearer_token"] = bearer_token.strip()
        _write_secret_file_0600(WEBHOOK_SECRETS_FILE, json.dumps(secrets_map, indent=2) + "\n")
        entry["has_local_secret"] = True
    cfg.setdefault("routines", {})[name] = entry
    if set_default or not cfg.get("default"):
        cfg["default"] = name
    _write_secret_file_0600(WEBHOOKS_FILE, json.dumps(cfg, indent=2) + "\n")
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
        return _op_read_cached(ref, timeout=15)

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
    url_err = _validate_webhook_url(url)
    if url_err:
        return {"ok": False, "routine": rname, "error": url_err}
    signing_secret, bearer_token = _resolve_webhook_secrets(rname, entry)
    expects_auth = bool(entry.get("secret_op_ref") or entry.get("bearer_op_ref") or entry.get("has_local_secret"))
    if expects_auth and not (signing_secret or bearer_token):
        out = {
            "ok": False,
            "routine": rname,
            "error": (
                "Webhook secret resolution returned empty (op_cache / op read failed); "
                "aborted send instead of transmitting an unauthenticated request."
            ),
        }
        log_bridge_event(
            "antigravity->grokbot",
            "webhook",
            f"webhook:{rname}",
            "error",
            actor=self_host(),
            summary=f"{title} (secret resolution failed)",
            detail=out,
        )
        return out
    msg_id = f"msg_{uuid.uuid4().hex}"
    ts = str(int(time.time()))
    envelope = {
        "source": "antigravity",
        "host": self_host(),
        "event_type": event_type,
        "timestamp": utc_now(),
        "title": redact(title),
        "summary": redact(summary),
        "payload": redact_obj(payload or {}),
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
        with open_no_redirect(req, 25) as resp:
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
        if _peer_is_darwin(cname):
            cmd = f"open {shlex.quote(uri)}"
            r = mesh_post(cname, "/v1/exec", {"command": cmd}, timeout=20)
        elif _peer_is_linux(cname):
            cmd = f"xdg-open {shlex.quote(uri)} >/dev/null 2>&1 &"
            r = mesh_post(cname, "/v1/exec", {"command": cmd}, timeout=20)
        else:
            cmd = f"Start-Process {_ps_single_quote(uri)}"
            r = mesh_post(cname, "/v1/exec", {"command": cmd, "shell": "powershell"}, timeout=20)
        return {"ok": bool(r.get("ok")), "node": cname, "uri": uri, "truncated": truncated, "detail": r}
    if IS_WINDOWS:
        os.startfile(uri)  # type: ignore[attr-defined]
    elif IS_MACOS:
        subprocess.Popen(["open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        return {"ok": False, "error": "Unsupported OS for grokbot:// deep link (xdg-open missing)", "uri": uri}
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
    p_ask = sub.add_parser("ask", help="Run an Antigravity prompt with all 45 plugins & custom skills")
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
    p_sk.add_argument("skill_name", help="Skill name (e.g. deep-research, council, health-brief, life-os, lean-audit)")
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
    p_dr.add_argument("--notify-routine", default="inbox", help="Grok Bot webhook routine to ping when done (empty to disable)")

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
    p_lf = sub.add_parser("life", help="Direct Life OS access (briefing, search, allowlisted writes)")
    lf_sub = p_lf.add_subparsers(dest="lf_cmd", required=True)
    p_lfb = lf_sub.add_parser("briefing")
    p_lfb.add_argument("--limit", type=int, default=20)
    p_lfs = lf_sub.add_parser("search")
    p_lfs.add_argument("query")
    p_lfs.add_argument("--limit", type=int, default=15)

    def _add_life_common_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--json", dest="json_payload", default="", help="JSON object payload (merged with CLI flags)")
        sp.add_argument("--json-file", default="", help="Path to JSON object payload file")
        sp.add_argument("--idempotency-key", default="", help="Client idempotency key (auto-generated UUID if omitted)")
        sp.add_argument("--actor", default="grok-bot", help="Audit actor tag (default grok-bot)")
        sp.add_argument("--data-dir", default="", help="Optional override for life_os.db directory")
        sp.add_argument("--sync-wait", action="store_true", help="Wait synchronously for peer sync instead of detached background")
        sp.add_argument("--no-sync", action="store_true", help="Skip background peer sync")

    p_lfau = lf_sub.add_parser("action-upsert", help="Create or update a Life OS action item")
    _add_life_common_args(p_lfau)
    p_lfau.add_argument("--slug", default="")
    p_lfau.add_argument("--title", default="")
    p_lfau.add_argument("--domain", default="")
    p_lfau.add_argument("--priority", default="")
    p_lfau.add_argument("--status", default="")
    p_lfau.add_argument("--due-date", default="")
    p_lfau.add_argument("--amount-usd", type=float, default=None)
    p_lfau.add_argument("--summary", default="")
    p_lfau.add_argument("--next-step", default="")
    p_lfau.add_argument("--owner", default="")
    p_lfau.add_argument("--tags", default="")
    p_lfau.add_argument("--snooze-until", default="")
    p_lfau.add_argument("--event-note", default="")

    p_lfac = lf_sub.add_parser("action-complete", help="Update an existing Life OS action item status and log audit note")
    _add_life_common_args(p_lfac)
    p_lfac.add_argument("slug_pos", nargs="?", default="", help="Action item slug")
    p_lfac.add_argument("--slug", default="")
    p_lfac.add_argument("--status", default="done")
    p_lfac.add_argument("--note", default="")
    p_lfac.add_argument("--snooze-until", default="")

    p_lfou = lf_sub.add_parser("obligation-upsert", help="Create or update a Life Vault card (logs to action_events)")
    _add_life_common_args(p_lfou)
    p_lfou.add_argument("--slug", default="")
    p_lfou.add_argument("--category", default="")
    p_lfou.add_argument("--name", default="")
    p_lfou.add_argument("--identifier", default="")
    p_lfou.add_argument("--status", default="")
    p_lfou.add_argument("--key-date", default="")
    p_lfou.add_argument("--portal-url", default="")
    p_lfou.add_argument("--drive-file-id", default="")
    p_lfou.add_argument("--contact-info", default="")
    p_lfou.add_argument("--details", default="")
    p_lfou.add_argument("--event-note", default="")

    p_lflr = lf_sub.add_parser("log-run", help="Record a completed agent_runs activity trace row")
    _add_life_common_args(p_lflr)
    p_lflr.add_argument("slug_pos", nargs="?", default="", help="Target action_slug")
    p_lflr.add_argument("--slug", default="")
    p_lflr.add_argument("--note", default="")
    p_lflr.add_argument("--title", default="")
    p_lflr.add_argument("--handoff", default="")
    p_lflr.add_argument("--status", default="completed")
    p_lflr.add_argument("--conversation-id", default="")
    p_lflr.add_argument("--duration-ms", type=int, default=None)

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

    # status
    sub.add_parser("status", help="Show bridge health & status")

    # internal worker
    p_wk = sub.add_parser("_worker", help=argparse.SUPPRESS)
    p_wk.add_argument("job_id")

    args = parser.parse_args(argv)

    if args.cmd == "_worker":
        _execute_job_inline(args.job_id)
        return 0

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
                meta={"cwd": args.cwd, "add_dirs": args.add_dir, "timeout": args.timeout},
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
                meta={"timeout": args.timeout},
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
        )
        res["skill"] = args.skill_name
        res["skill_path"] = sk_path
        _print_json(res)
        return 0 if res.get("ok") else 1

    if args.cmd == "deep-research":
        # Only set webhook_routine if actually configured (avoid spurious errors if user hasn't registered one yet)
        wh_cfg = load_webhooks_config()
        eff_routine = args.notify_routine if args.notify_routine in (wh_cfg.get("routines") or {}) else ""
        jid = job_create(
            "deep-research",
            args.topic,
            engine=args.engine,
            node=args.node or self_host(),
            skill="deep-research",
            model=args.model,
            effort=args.effort,
            webhook_routine=eff_routine,
            meta={"timeout": args.timeout, "gemini_agent": args.gemini_agent},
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
        )
        _print_json(res)
        return 0 if res.get("ok") else 1

    if args.cmd == "jobs":
        _print_json({"ok": True, "jobs": jobs_list(limit=args.limit, status=args.status)})
        return 0

    if args.cmd == "job-status":
        row = job_get(args.job_id)
        row = _reap_if_dead(row) if row else None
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
            _print_json(cortex_store(args.title, args.content, args.category, args.tags, args.importance, args.pinned))
        elif args.cx_cmd == "artifacts":
            _print_json(cortex_artifacts_search(args.query, args.limit))
        return 0

    if args.cmd == "life":
        if args.lf_cmd == "briefing":
            _print_json(life_briefing(args.limit))
            return 0
        if args.lf_cmd == "search":
            _print_json(life_search(args.query, args.limit))
            return 0

        payload: Dict[str, Any] = {}
        if getattr(args, "json_file", ""):
            payload.update(json.loads(Path(args.json_file).read_text(encoding="utf-8")))
        if getattr(args, "json_payload", ""):
            payload.update(json.loads(args.json_payload))

        smode = "none" if getattr(args, "no_sync", False) else ("wait" if getattr(args, "sync_wait", False) else "detached")
        ddir = Path(args.data_dir) if getattr(args, "data_dir", "") else None
        ikey = (getattr(args, "idempotency_key", "") or str(payload.get("idempotency_key") or "")).strip() or f"cli-{uuid.uuid4().hex[:16]}"
        actor = getattr(args, "actor", "grok-bot") or "grok-bot"

        if args.lf_cmd == "action-upsert":
            for arg_name, key in (
                ("slug", "slug"), ("title", "title"), ("domain", "domain"), ("priority", "priority"),
                ("status", "status"), ("due_date", "due_date"), ("summary", "summary"),
                ("next_step", "next_step"), ("owner", "owner"), ("tags", "tags"),
                ("snooze_until", "snooze_until"), ("event_note", "event_note"),
            ):
                val = getattr(args, arg_name, "")
                if val:
                    payload[key] = val
            if args.amount_usd is not None:
                payload["amount_usd"] = args.amount_usd
            res = life_action_upsert(payload, actor=actor, idempotency_key=ikey, data_dir=ddir, sync_mode=smode)
            _print_json(res)
            return 0 if res.get("ok") else 1

        if args.lf_cmd == "action-complete":
            slug = (args.slug or args.slug_pos or str(payload.get("slug") or "")).strip()
            status = (args.status if args.status != "done" or "status" not in payload else str(payload.get("status") or "done"))
            note = args.note or str(payload.get("note") or "")
            snooze = args.snooze_until or str(payload.get("snooze_until") or "")
            res = life_action_complete(slug, status=status, note=note, snooze_until=snooze, actor=actor, idempotency_key=ikey, data_dir=ddir, sync_mode=smode)
            _print_json(res)
            return 0 if res.get("ok") else 1

        if args.lf_cmd == "obligation-upsert":
            for arg_name, key in (
                ("slug", "slug"), ("category", "category"), ("name", "name"),
                ("identifier", "identifier"), ("status", "status"), ("key_date", "key_date"),
                ("portal_url", "portal_url"), ("drive_file_id", "drive_file_id"),
                ("contact_info", "contact_info"), ("details", "details"), ("event_note", "event_note"),
            ):
                val = getattr(args, arg_name, "")
                if val:
                    payload[key] = val
            res = life_obligation_upsert(payload, actor=actor, idempotency_key=ikey, data_dir=ddir, sync_mode=smode)
            _print_json(res)
            return 0 if res.get("ok") else 1

        if args.lf_cmd == "log-run":
            slug = (args.slug or args.slug_pos or str(payload.get("action_slug") or payload.get("slug") or "")).strip()
            note = args.note or str(payload.get("note") or payload.get("result_md") or "")
            title = args.title or str(payload.get("action_title") or payload.get("title") or "")
            handoff = args.handoff or str(payload.get("handoff_md") or "")
            status = (args.status if args.status != "completed" or "status" not in payload else str(payload.get("status") or "completed"))
            conv_id = args.conversation_id or str(payload.get("conversation_id") or "")
            dur_ms = args.duration_ms if args.duration_ms is not None else payload.get("duration_ms")
            res = life_log_run(
                slug, note, action_title=title, handoff_md=handoff, status=status,
                conversation_id=conv_id, duration_ms=dur_ms, idempotency_key=ikey,
                data_dir=ddir, sync_mode=smode,
            )
            _print_json(res)
            return 0 if res.get("ok") else 1
        return 1

    if args.cmd == "webhook-set":
        _print_json(save_webhook_routine(args.name, args.url, secret=args.secret, op_ref=args.op_ref, bearer_token=args.bearer, set_default=args.set_default))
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
