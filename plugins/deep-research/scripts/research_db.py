#!/usr/bin/env python3
"""
Deep Research & Evidence Ledger v3.5 — Pure Python 3.9+ stdlib SQLite WAL + FTS5 Engine.

Stores structured multi-agent deep-research investigations, parallel scout/skeptic/empirical/
lateral/auditor tracks, deduplicated primary & secondary sources (with OpenAlex 1-hop lineage),
claim-level verification & Quote-Drift Microscope audits, contradiction matrices, unresolved gaps,
pre-registered proper-scoring `claim_forecasts` (SmoothECE + dual-gated L2 recalibration),
zero-token `watchtower_alerts` (host-local `watchtower_cursors`), Schema v3 CRDT sync snapshots,
and 5-rung cross-OS artifact path self-healing in ~/.config/deep-research/ledger.db.
Zero external dependencies.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import os
import random
import re
import socket
import sqlite3
import sys
import unicodedata
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from private_files import _narrow, private_dir, private_file  # noqa: E402

SCHEMA_VERSION = 3

VALID_TIERS = ("quick", "deep", "swarm")
VALID_MODES = ("web", "repo", "academic", "hybrid")
VALID_ENGINES = ("run_workflow", "swarm", "hybrid", "subagents")
VALID_OUTPUT_PROFILES = ("decision", "formal_spec", "fact_check", "literature_review", "statutory")
VALID_PHASES = (
    "scoped",
    "phase0_internal",
    "phase1_scouts",
    "phase2_skeptic_gaps",
    "phase3_audit",
    "synthesizing",
    "completed",
    "archived",
)
VALID_SESSION_STATUSES = ("active", "completed", "stale", "archived")
VALID_GRADES = ("", "A", "B", "C", "D", "UNGRADED")
GRADE_RANK = {"A": 4, "B": 3, "C": 2, "D": 1, "UNGRADED": 0, "": 0}
GRADE_CONF_CAP = {"A": 92, "B": 82, "C": 68, "D": 49, "UNGRADED": 49, "": 49}

VALID_TRACK_ROLES = (
    "scout",
    "skeptic",
    "primary_reader",
    "repo_inspector",
    "academic",
    "empirical",
    "lateral_scout",
    "auditor",
    "synthesizer",
)
VALID_TOOL_LANES = (
    "search_web",
    "browser",
    "local_repo",
    "academic_api",
    "empirical_exec",
    "cortex",
    "hybrid",
)
VALID_TRACK_STATUSES = ("pending", "running", "done", "stalled_cancelled", "error")

VALID_SOURCE_TIERS = ("primary", "academic", "local_code", "internal_cortex", "secondary", "community")
VALID_FETCH_METHODS = (
    "primary_read",
    "browser_read",
    "repo_read",
    "academic_api",
    "empirical_probe",
    "cortex_recall",
    "search_snippet",
)
VALID_RELIABILITIES = ("high", "medium", "low", "suspect")

VALID_CLAIM_CATEGORIES = (
    "fact",
    "metric",
    "architecture",
    "benchmark",
    "counter_evidence",
    "risk",
    "recommendation",
)
EMPIRICAL_CLAIM_CATEGORIES = frozenset({"fact", "metric", "architecture", "benchmark", "counter_evidence"})
VALID_CLAIM_TYPES = ("empirical", "prescriptive", "analogy")
VALID_QUOTE_DRIFT_STATUSES = ("", "exact", "near", "quote_drift", "fabricated", "unverifiable_no_fulltext")
VALID_FORECAST_STATES = ("pending", "resolved_true", "resolved_false", "ambiguous_censored")
VALID_FORECAST_COHORTS = ("pre_registered_blind", "watchtower_incident")
VALID_ALERT_STATUSES = ("open", "acked", "resolved")
VALID_VERIFICATIONS = ("verified", "corroborated", "single_source", "contested", "refuted", "unverified")
VALID_ENTAILMENTS = ("", "entailed", "overstated", "unsupported")
VALID_SEVERITIES = ("critical", "high", "medium", "low")
VALID_IMPACTS = ("high", "medium", "low")
VALID_GAP_STATUSES = ("open", "resolved", "deferred")

PRIMARY_EQUIV_TIERS = frozenset({"primary", "academic", "local_code", "internal_cortex"})
PRIMARY_FETCH_METHODS = frozenset(
    {"primary_read", "browser_read", "repo_read", "academic_api", "empirical_probe", "cortex_recall"}
)
DEFAULT_TTL_DAYS = {"90d": 30, "current": 90, "all_time": 730}

ROLE_CATALOG: List[Dict[str, str]] = [
    {
        "key": "scout",
        "label": "Primary-Source Scout",
        "short": "SCOUT",
        "color": "#22d3ee",
        "focus": "Parallel angle discovery, primary docs, exact metrics, and verbatim quotes.",
    },
    {
        "key": "skeptic",
        "label": "Disconfirmation Skeptic",
        "short": "SKEPTIC",
        "color": "#f43f5e",
        "focus": "Counter-evidence, regressions, criticisms, edge cases, and failure studies.",
    },
    {
        "key": "primary_reader",
        "label": "Primary Page & CDP Reader",
        "short": "PRIMARY",
        "color": "#a855f7",
        "focus": "Direct HTML/API and isolated ephemeral CDP verification of live or JS-rendered pages.",
    },
    {
        "key": "repo_inspector",
        "label": "Code & Repo Inspector",
        "short": "REPO",
        "color": "#10b981",
        "focus": "Direct git/source/commit/PR inspection, OSV advisories, and local codebase comparison.",
    },
    {
        "key": "academic",
        "label": "Scholarly Literature Scout",
        "short": "ACADEMIC",
        "color": "#38bdf8",
        "focus": "Zero-key primary literature (arXiv LaTeXML HTML, 0-credit OpenAlex, Crossref, NCBI PMC).",
    },
    {
        "key": "empirical",
        "label": "Empirical Falsifier & Compute",
        "short": "EMPIRICAL",
        "color": "#eab308",
        "focus": "Deterministic Python probes, GRIM/GRIMMER, SPDX firewall, benchmarks, and API checks.",
    },
    {
        "key": "lateral_scout",
        "label": "Lateral Isomorphism Scout",
        "short": "LATERAL",
        "color": "#ec4899",
        "focus": "Cross-discipline structural primitives & orthogonal analogies (strictly claim_type='analogy').",
    },
    {
        "key": "auditor",
        "label": "Citation & Provenance Auditor",
        "short": "AUDITOR",
        "color": "#f59e0b",
        "focus": "Deterministic pre-audit, quote-to-claim entailment, anti-laundering, and calibrated grading.",
    },
    {
        "key": "synthesizer",
        "label": "Executive Research Editor",
        "short": "EDITOR",
        "color": "#6366f1",
        "focus": "Domain-adapted Simplified Technical English dossier with zero-invention citation linting.",
    },
]
ROLE_MAP: Dict[str, Dict[str, str]] = {r["key"]: r for r in ROLE_CATALOG}

_SECRET_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"<private>[\s\S]*?</private>", re.IGNORECASE), "[REDACTED_PRIVATE]"),
    (
        re.compile(r"-----BEGIN [A-Z0-9 ]+PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]+PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"\b(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{16,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{24,}\b"), "[REDACTED_GH_PAT]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bops_[A-Za-z0-9_-]{20,}\b"), "[REDACTED_OP_TOKEN]"),
    (re.compile(r"\b(?:whsec|crsr)_[A-Za-z0-9_-]{16,}\b"), "[REDACTED_WEBHOOK_SECRET]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}\b", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[REDACTED_JWT]"),
)

_TRACKING_QUERY_KEYS = frozenset(
    {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "fbclid", "gclid", "mc_cid", "mc_eid"}
)
_LINE_ANCHOR_RE = re.compile(r"#L\d+(?:-L?\d+)?$", re.IGNORECASE)
_WIN_BRAIN_RE = re.compile(
    r"^(?:file:///)?(?:[A-Za-z]:)?[\\/](?:Users|home)[\\/][^\\/]+[\\/]\.gemini[\\/]antigravity[\\/]brain[\\/]([^\\/]+)[\\/](.+)$",
    re.IGNORECASE,
)
_WIN_PROJECTS_RE = re.compile(
    r"^(?:file:///)?(?:[A-Za-z]:)?[\\/](?:Users|home)[\\/][^\\/]+[\\/]Projects[\\/](.+)$",
    re.IGNORECASE,
)


def redact_secrets(text: Any) -> str:
    if text is None:
        return ""
    out = str(text)
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def compute_stale_after(as_of_date: str, ttl_days: int) -> str:
    base_str = (as_of_date or today_iso()).strip()[:10]
    try:
        dt = datetime.strptime(base_str, "%Y-%m-%d")
    except ValueError:
        dt = datetime.now(timezone.utc).replace(tzinfo=None)
    return (dt + timedelta(days=max(1, int(ttl_days)))).strftime("%Y-%m-%d")


def current_host() -> str:
    override = os.environ.get("ANTIGRAVITY_HOST", "").strip()
    if override:
        return override[:64]
    try:
        return socket.gethostname().split(".")[0][:64]
    except Exception:
        return "local"


def default_research_dir() -> Path:
    override = os.environ.get("DEEP_RESEARCH_DB_PATH", "").strip()
    if override:
        return Path(override).expanduser().resolve().parent
    base = os.environ.get("DEEP_RESEARCH_DIR", "").strip()
    if base:
        return Path(base).expanduser().resolve()
    return (Path.home() / ".config" / "deep-research").resolve()


def default_db_path() -> Path:
    override = os.environ.get("DEEP_RESEARCH_DB_PATH", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return default_research_dir() / "ledger.db"


def generate_session_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    suffix = uuid.uuid4().hex[:4].upper()
    return f"DR-{stamp}-{suffix}"


def stable_child_uid(prefix: str, session_id: str, seed_text: str) -> str:
    digest = hashlib.sha256(f"{session_id}|{prefix}|{seed_text}".encode("utf-8", errors="replace")).hexdigest()[:12]
    return f"{prefix}-{digest.upper()}"


def _norm_enum(val: Any, allowed: Tuple[str, ...], default: str) -> str:
    s = str(val or "").strip()
    if s in allowed:
        return s
    sl = s.lower()
    for a in allowed:
        if a.lower() == sl:
            return a
    return default


def _clamp_int(val: Any, lo: int = 0, hi: int = 100, default: int = 0) -> int:
    try:
        n = int(round(float(val)))
    except Exception:
        return default
    return max(lo, min(hi, n))


def _extract_domain(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        try:
            host = (urllib.parse.urlparse(raw).hostname or "").lower()
            if host.startswith("www."):
                host = host[4:]
            return host
        except Exception:
            return ""
    if raw.startswith("file://") or raw.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", raw):
        return "local-repo"
    return ""


def canonicalize_url(url: str, *, strip_line_fragment: bool = False) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if strip_line_fragment:
        raw = _LINE_ANCHOR_RE.sub("", raw)
    if raw.startswith(("http://", "https://")):
        try:
            p = urllib.parse.urlparse(raw)
            scheme = p.scheme.lower()
            host = (p.hostname or "").lower()
            if host.startswith("www."):
                host = host[4:]
            port = p.port
            netloc = host
            if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
                netloc = f"{host}:{port}"
            path = re.sub(r"/{2,}", "/", p.path or "")
            if len(path) > 1 and path.endswith("/"):
                path = path[:-1]
            if p.query:
                q_pairs = [
                    (k, v)
                    for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
                    if k.lower() not in _TRACKING_QUERY_KEYS
                ]
                query = urllib.parse.urlencode(q_pairs)
            else:
                query = ""
            frag = "" if strip_line_fragment else (p.fragment or "")
            return urllib.parse.urlunparse((scheme, netloc, path, "", query, frag))
        except Exception:
            return raw.lower().rstrip("/")
    norm = raw.replace("\\", "/")
    if strip_line_fragment and "#" in norm:
        norm = norm.split("#", 1)[0]
    return norm.lower().rstrip("/")


def _safe_json_list(val: Any) -> List[str]:
    if isinstance(val, list):
        return [redact_secrets(x).strip() for x in val if str(x or "").strip()]
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return [redact_secrets(x).strip() for x in parsed if str(x or "").strip()]
        except Exception:
            return [redact_secrets(val).strip()]
    return []


def _safe_json_obj(val: Any, default: Any) -> Any:
    if isinstance(val, (dict, list)):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            if isinstance(parsed, type(default)):
                return parsed
        except Exception:
            return default
    return default

def _own_db_file(path: Path) -> str:
    """Owner-only database file. An existing one is never reopened: closing that handle would drop SQLite's locks."""
    if not path.exists():
        return private_file(path)
    for suffix in ("", "-wal", "-shm", "-journal"):
        _narrow(f"{path}{suffix}", 0o600)
    return str(path)


def connect_db(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = (db_path or default_db_path()).expanduser().resolve()
    if path.parent == (Path.home() / ".config" / "deep-research").resolve():
        private_dir(path.parent)
    conn = sqlite3.connect(_own_db_file(path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    init_schema(conn)
    return conn


def _table_columns(conn: sqlite3.Connection, table: str) -> Set[str]:
    return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl_suffix: str) -> None:
    if col not in _table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl_suffix}")


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Idempotent Schema v1 -> v2 -> v3 upgrade. Never mutates historical grades or confidence."""
    _ensure_column(conn, "sessions", "origin_host", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sessions", "cortex_memory_uuid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sessions", "repo_doc_path", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sessions", "artifact_mirror_rel", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sessions", "artifact_sha256", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sessions", "output_profile", "TEXT NOT NULL DEFAULT 'decision'")
    _ensure_column(conn, "sessions", "ttl_days", "INTEGER NOT NULL DEFAULT 90")
    _ensure_column(conn, "sessions", "stale_after", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sessions", "hypotheses_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "sessions", "kg_candidates_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "sessions", "audit_metrics_json", "TEXT NOT NULL DEFAULT '{}'")
    _ensure_column(conn, "sessions", "parent_session_id", "TEXT NOT NULL DEFAULT ''")

    _ensure_column(conn, "tracks", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sources", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sources", "updated_at", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sources", "retracted", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "sources", "contextual_digest", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sources", "openalex_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sources", "referenced_works_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "sources", "cited_by_count", "INTEGER")
    _ensure_column(conn, "sources", "publication_year", "INTEGER")

    _ensure_column(conn, "claims", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "claims", "updated_at", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "claims", "entailment", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "claims", "falsifying_condition", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "claims", "hypothesis_ids_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "claims", "k_origins", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "claims", "cross_model_split", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "claims", "claim_type", "TEXT NOT NULL DEFAULT 'empirical'")
    _ensure_column(conn, "claims", "raw_probability", "REAL")
    _ensure_column(conn, "claims", "quote_drift_status", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "claims", "hedge_warning", "INTEGER NOT NULL DEFAULT 0")

    _ensure_column(conn, "conflicts", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "conflicts", "updated_at", "TEXT NOT NULL DEFAULT ''")

    _ensure_column(conn, "gaps", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "gaps", "updated_at", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "gaps", "resolved_by_session_id", "TEXT NOT NULL DEFAULT ''")

    # Schema v3 CI-10: Immutable pre-registered claim forecasts (decoupled raw_probability vs display_confidence)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS claim_forecasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uid TEXT NOT NULL UNIQUE,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            claim_uid TEXT NOT NULL DEFAULT '',
            claim_text TEXT NOT NULL,
            falsifying_condition TEXT NOT NULL DEFAULT '',
            raw_probability REAL NOT NULL,
            display_confidence INTEGER NOT NULL DEFAULT 80,
            mode TEXT NOT NULL DEFAULT 'hybrid',
            source_tier TEXT NOT NULL DEFAULT 'primary',
            output_profile TEXT NOT NULL DEFAULT 'decision',
            model_family TEXT NOT NULL DEFAULT 'inherit',
            sampling_cohort TEXT NOT NULL DEFAULT 'pre_registered_blind',
            horizon_date TEXT NOT NULL DEFAULT '',
            resolution_state TEXT NOT NULL DEFAULT 'pending',
            outcome INTEGER,
            resolution_source TEXT NOT NULL DEFAULT '',
            resolution_notes TEXT NOT NULL DEFAULT '',
            brier_component REAL,
            resolved_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )

    # Schema v3 CI-14: Zero-token Epistemic Watchtower alerts (CRDT append-only; never bumps sessions.updated_at)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watchtower_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uid TEXT NOT NULL UNIQUE,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            lane TEXT NOT NULL,
            alert_kind TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'high',
            identifier TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            source_url TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )

    # Schema v3 CI-14: Strictly host-local Watchtower sweep cursors (NEVER exported in CRDT snapshots)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watchtower_cursors (
            lane TEXT PRIMARY KEY,
            cursor_value TEXT NOT NULL DEFAULT '',
            last_run_utc TEXT NOT NULL DEFAULT '',
            last_duration_ms REAL NOT NULL DEFAULT 0.0,
            checked_count INTEGER NOT NULL DEFAULT 0,
            alerts_found INTEGER NOT NULL DEFAULT 0
        )
        """
    )

    conn.execute("CREATE INDEX IF NOT EXISTS idx_dr_sessions_stale ON sessions(stale_after)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dr_sessions_conv ON sessions(conversation_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dr_forecasts_session ON claim_forecasts(session_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dr_forecasts_cohort ON claim_forecasts(sampling_cohort, resolution_state)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dr_watchtower_session ON watchtower_alerts(session_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dr_watchtower_status ON watchtower_alerts(status, severity)")
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS claims_fts USING fts5(
            claim_id UNINDEXED,
            session_id UNINDEXED,
            verification UNINDEXED,
            laundering_flag UNINDEXED,
            workspace,
            claim_text,
            evidence_quote,
            auditor_note,
            source_urls,
            tokenize='porter unicode61'
        )
        """
    )

    # Backfill claims_fts once on upgrade if claims already exist
    has_claims = conn.execute("SELECT 1 FROM claims LIMIT 1").fetchone()
    if has_claims and not conn.execute("SELECT 1 FROM claims_fts LIMIT 1").fetchone():
        conn.execute(
            """
            INSERT INTO claims_fts(
                claim_id, session_id, verification, laundering_flag, workspace,
                claim_text, evidence_quote, auditor_note, source_urls
            )
            SELECT c.id, c.session_id, c.verification, c.laundering_flag,
                   COALESCE(s.workspace, ''), c.claim_text, c.evidence_quote,
                   c.auditor_note, c.source_urls_json
            FROM claims c
            LEFT JOIN sessions s ON s.id = c.session_id
            """
        )


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            question TEXT NOT NULL DEFAULT '',
            workspace TEXT NOT NULL DEFAULT '',
            tier TEXT NOT NULL DEFAULT 'deep',
            mode TEXT NOT NULL DEFAULT 'web',
            engine TEXT NOT NULL DEFAULT 'run_workflow',
            phase TEXT NOT NULL DEFAULT 'scoped',
            status TEXT NOT NULL DEFAULT 'active',
            model_policy TEXT NOT NULL DEFAULT 'inherit',
            as_of_date TEXT NOT NULL DEFAULT '',
            executive_summary TEXT NOT NULL DEFAULT '',
            evidence_grade TEXT NOT NULL DEFAULT '',
            confidence INTEGER NOT NULL DEFAULT 0,
            primary_source_ratio INTEGER NOT NULL DEFAULT 0,
            artifact_path TEXT NOT NULL DEFAULT '',
            cortex_logged INTEGER NOT NULL DEFAULT 0,
            cortex_memory_id INTEGER,
            council_session_id TEXT NOT NULL DEFAULT '',
            conversation_id TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            track_key TEXT NOT NULL,
            track_label TEXT NOT NULL DEFAULT '',
            role_kind TEXT NOT NULL DEFAULT 'scout',
            tool_lane TEXT NOT NULL DEFAULT 'search_web',
            status TEXT NOT NULL DEFAULT 'pending',
            sub_question TEXT NOT NULL DEFAULT '',
            budget_used INTEGER NOT NULL DEFAULT 0,
            budget_max INTEGER NOT NULL DEFAULT 10,
            findings_summary TEXT NOT NULL DEFAULT '',
            primary_sources_found INTEGER NOT NULL DEFAULT 0,
            gaps_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL,
            UNIQUE(session_id, track_key)
        );

        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            track_key TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            domain TEXT NOT NULL DEFAULT '',
            source_tier TEXT NOT NULL DEFAULT 'primary',
            fetch_method TEXT NOT NULL DEFAULT 'primary_read',
            published_date TEXT NOT NULL DEFAULT '',
            retrieved_date TEXT NOT NULL DEFAULT '',
            reliability TEXT NOT NULL DEFAULT 'high',
            quote_excerpt TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            dedup_key TEXT NOT NULL DEFAULT '',
            UNIQUE(session_id, dedup_key)
        );

        CREATE TABLE IF NOT EXISTS claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            track_key TEXT NOT NULL DEFAULT '',
            claim_text TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'fact',
            verification TEXT NOT NULL DEFAULT 'verified',
            confidence INTEGER NOT NULL DEFAULT 80,
            evidence_quote TEXT NOT NULL DEFAULT '',
            source_urls_json TEXT NOT NULL DEFAULT '[]',
            source_tier TEXT NOT NULL DEFAULT 'primary',
            as_of_date TEXT NOT NULL DEFAULT '',
            laundering_flag INTEGER NOT NULL DEFAULT 0,
            auditor_note TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS conflicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            topic TEXT NOT NULL,
            position_a TEXT NOT NULL DEFAULT '',
            sources_a TEXT NOT NULL DEFAULT '',
            position_b TEXT NOT NULL DEFAULT '',
            sources_b TEXT NOT NULL DEFAULT '',
            resolution TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL DEFAULT 'medium',
            resolved INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS gaps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            question TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            impact TEXT NOT NULL DEFAULT 'medium',
            suggested_next_step TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open'
        );

        CREATE INDEX IF NOT EXISTS idx_dr_sessions_updated ON sessions(updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_dr_sessions_workspace ON sessions(workspace);
        CREATE INDEX IF NOT EXISTS idx_dr_sessions_status ON sessions(status);
        CREATE INDEX IF NOT EXISTS idx_dr_tracks_session ON tracks(session_id);
        CREATE INDEX IF NOT EXISTS idx_dr_sources_session ON sources(session_id);
        CREATE INDEX IF NOT EXISTS idx_dr_claims_session ON claims(session_id);
        CREATE INDEX IF NOT EXISTS idx_dr_conflicts_session ON conflicts(session_id);
        CREATE INDEX IF NOT EXISTS idx_dr_gaps_session ON gaps(session_id);

        CREATE VIRTUAL TABLE IF NOT EXISTS sessions_fts USING fts5(
            session_id UNINDEXED,
            title,
            question,
            executive_summary,
            tags,
            workspace,
            mode,
            claims_blob,
            sources_blob,
            tokenize='porter unicode61'
        );
        """
    )
    _migrate_schema(conn)
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if row is None or row[0] != str(SCHEMA_VERSION):
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
    conn.commit()


# ---------------------------------------------------------------------------
# CI-9: Deterministic Quote-Drift Microscope & 1-Hop Citation-Lineage Collapse
# ---------------------------------------------------------------------------

_NUM_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])-?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?%?(?:\s*/\s*-?\d+(?:,\d{3})*(?:\.\d+)?)?"
)
_NEGATION_RE = re.compile(r"\b(?:not|no|never|neither|nor|none|zero|without|fails?|failed|failing|cannot|can't|won't|didn't|doesn't|refutes?|refuted|falsifies?|falsified)\b", re.IGNORECASE)
_HEDGE_RE = re.compile(
    r"\b(?:may|might|could|suggests?|suggested|preliminary|only|under\s+certain|in\s+vitro|synthetic|"
    r"limited\s+to|excluding|beta|approximate(?:ly)?|up\s+to|small\s+sample|preprint|observational|"
    r"correlational|does\s+not\s+prove|under\s+controlled|tentative(?:ly)?|possibly|partially)\b",
    re.IGNORECASE,
)
_BOOSTER_RE = re.compile(
    r"\b(?:proves?|proved|proven|always|guaranteed|eliminates?|universally|definitively|conclusively|100%\s+certain)\b",
    re.IGNORECASE,
)
_OA_WORK_ID_RE = re.compile(r"(W\d{5,})", re.IGNORECASE)


def _norm_quote_text(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = re.sub(r"([A-Za-z])-[^\S\n]*\n\s*([A-Za-z])", r"\1\2", s)
    s = s.translate(
        str.maketrans(
            {
                "\u2018": "'",
                "\u2019": "'",
                "\u201c": '"',
                "\u201d": '"',
                "\u2013": "-",
                "\u2014": "-",
                "\u2212": "-",
                "\u00a0": " ",
                "\u200b": "",
            }
        )
    )
    return re.sub(r"\s+", " ", s).strip()


def _extract_numeric_tokens(text: str) -> Set[str]:
    out: Set[str] = set()
    for m in _NUM_TOKEN_RE.findall(str(text or "")):
        norm = re.sub(r"\s+", "", m).replace(",", "")
        out.add(norm)
    return out


def _get_doc_word_index(doc_low: str, doc_cache: Optional[Dict[str, Any]]) -> Tuple[List[Tuple[str, int, int]], Dict[str, List[int]]]:
    """Lazily tokenize a document once per session and build an inverted word->positions index."""
    if doc_cache is not None:
        idx_map = doc_cache.setdefault("word_indexes", {})
        cached = idx_map.get(id(doc_low))
        if cached is not None:
            return cached
    doc_toks = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[a-z0-9]+", doc_low)]
    word_post: Dict[str, List[int]] = {}
    for pos_i, (tok, _, _) in enumerate(doc_toks):
        word_post.setdefault(tok, []).append(pos_i)
    result = (doc_toks, word_post)
    if doc_cache is not None:
        doc_cache.setdefault("word_indexes", {})[id(doc_low)] = result
    return result


def _best_shingle_window(
    q_low: str,
    doc_low: str,
    doc_orig: str,
    *,
    doc_cache: Optional[Dict[str, Any]] = None,
) -> Tuple[float, int, int, str]:
    """Lazy indexed shingle / anchor window finder + SequenceMatcher (Tier-2 miss only, <1 ms warm)."""
    q_words = re.findall(r"[a-z0-9]+", q_low)
    if len(q_words) < 3:
        return 0.0, -1, -1, ""
    k = 4 if len(q_words) >= 5 else 3
    doc_toks, word_post = _get_doc_word_index(doc_low, doc_cache)
    n_doc = len(doc_toks)
    if n_doc < k:
        return 0.0, -1, -1, ""

    # Use rarest query words in the inverted index to locate exact k-gram shingles & drifted anchors in O(|q|)
    anchor_votes: Dict[int, int] = {}
    win_half = max(len(q_words) // 2 + 2, 6)
    bucket_size = max(4, len(q_words) // 2)
    q_uniq_ranked = sorted(
        [(w, q_idx) for q_idx, w in enumerate(q_words) if len(w) >= 2 and w in word_post],
        key=lambda x: (len(word_post[x[0]]), -len(x[0])),
    )
    if not q_uniq_ranked:
        return 0.0, -1, -1, ""

    # First check exact k-gram shingles seeded by rarest words (fast O(|hits|))
    q_shingles = {tuple(q_words[i : i + k]): i for i in range(len(q_words) - k + 1)}
    hit_centers: List[Tuple[int, int]] = []
    seen_words: Set[str] = set()
    for w, q_idx in q_uniq_ranked[:6]:
        if w in seen_words:
            continue
        seen_words.add(w)
        postings = word_post[w]
        # Skip ultra-common words once discriminative rare anchors have already voted
        if len(postings) > 200 and anchor_votes:
            continue
        for p in postings[:200]:
            est_start = max(0, p - q_idx)
            bkt = est_start // bucket_size
            anchor_votes[bkt] = anchor_votes.get(bkt, 0) + 1
            # Bonus weight if a k-gram starting near p matches a query shingle
            if len(postings) <= 60:
                sh_s = max(0, p - (k - 1))
                for cand_s in range(sh_s, min(p + 1, n_doc - k + 1)):
                    sh = tuple(doc_toks[j][0] for j in range(cand_s, cand_s + k))
                    if sh in q_shingles:
                        sh_est = max(0, cand_s - q_shingles[sh])
                        sbkt = sh_est // bucket_size
                        anchor_votes[sbkt] = anchor_votes.get(sbkt, 0) + 5
                        break

    if not anchor_votes:
        return 0.0, -1, -1, ""

    top_bkts = sorted(anchor_votes.items(), key=lambda x: -x[1])[:6]
    win_tok_len = max(len(q_words) + 8, 16)
    for bkt, score in top_bkts:
        if score < 2 and len(q_words) >= 5:
            continue
        st_idx = max(0, bkt * bucket_size - 4)
        hit_centers.append((score, st_idx))
    if not hit_centers:
        hit_centers = [(top_bkts[0][1], max(0, top_bkts[0][0] * bucket_size - win_half))]

    best_ratio = 0.0
    best_span = (-1, -1, "")
    for _, st_idx in hit_centers[:6]:
        end_idx = min(n_doc - 1, st_idx + win_tok_len)
        c_start = doc_toks[st_idx][1]
        c_end = doc_toks[end_idx][2]
        cand_low = doc_low[c_start:c_end]
        sm = difflib.SequenceMatcher(None, q_low, cand_low)
        if sm.quick_ratio() <= best_ratio:
            continue
        blocks = [b for b in sm.get_matching_blocks() if b.size > 0]
        if blocks:
            b_lo = blocks[0].b
            b_hi = blocks[-1].b + blocks[-1].size
            tight_low = cand_low[b_lo:b_hi]
            ratio = difflib.SequenceMatcher(None, q_low, tight_low).ratio()
            abs_s = c_start + b_lo
            abs_e = c_start + b_hi
        else:
            ratio = sm.ratio()
            abs_s, abs_e = c_start, c_end
        if ratio > best_ratio:
            best_ratio = ratio
            best_span = (abs_s, abs_e, doc_orig[abs_s:abs_e])
    return best_ratio, best_span[0], best_span[1], best_span[2]


def inspect_quote_drift(
    claim_text: str,
    evidence_quote: str,
    matched_sources: Sequence[Dict[str, Any]],
    *,
    check_cache: bool = False,
    context_radius: int = 120,
    doc_cache: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    CI-9 Quote-Drift Microscope (<15 ms warm):
      - Tier 1: C-speed `str.find` against dual-normalized `(norm_unicode, norm_tex)` full text.
      - Tier 2: Lazy indexed word/4-gram windowing + `difflib.SequenceMatcher` on misses only.
      - Deterministic numeric/denominator/negation drift -> `deterministic_drift=True` (clamps conf).
      - `±120`-char source-window lexical hedge drop / booster insertion -> strictly non-mutating
        `missing_hedge=True` advisory flag (per DR-20261223-3784 C9 / Gap 2).
      - Emits non-penalizing `unverifiable_no_fulltext` when PDFs/metadata-only DOIs lack fulltext.
    """
    quote = _norm_quote_text(evidence_quote)
    if len(quote) < 16 or not matched_sources:
        return {
            "status": "unverifiable_no_fulltext",
            "similarity": 0.0,
            "deterministic_drift": False,
            "missing_hedge": False,
            "detail": "",
        }

    # Collect dual-normalized texts (with session-scoped URL & lower-case memoization!)
    candidate_docs: List[Tuple[str, str]] = []
    had_uncached_source = False
    pf_mod: Any = None
    if check_cache:
        if doc_cache is not None and "_pf_mod" in doc_cache:
            pf_mod = doc_cache["_pf_mod"]
        else:
            try:
                import primary_fetch as _pf

                pf_mod = _pf
            except Exception:
                pf_mod = None
            if doc_cache is not None:
                doc_cache["_pf_mod"] = pf_mod

    url_cache = doc_cache.setdefault("url_hits", {}) if doc_cache is not None else None
    lower_cache = doc_cache.setdefault("lower_docs", {}) if doc_cache is not None else None

    def _get_lower(doc_s: str) -> str:
        if lower_cache is not None:
            k = id(doc_s)
            hit_l = lower_cache.get(k)
            if hit_l is not None:
                return hit_l
            val_l = doc_s.lower()
            lower_cache[k] = val_l
            return val_l
        return doc_s.lower()

    for s in matched_sources:
        inline_ft = str(s.get("fulltext") or s.get("cached_text") or "").strip()
        if inline_ft:
            if doc_cache is not None:
                inline_map = doc_cache.setdefault("inline_norm", {})
                ik = id(inline_ft)
                nt = inline_map.get(ik)
                if nt is None:
                    nt = _norm_quote_text(inline_ft)
                    inline_map[ik] = nt
            else:
                nt = _norm_quote_text(inline_ft)
            if len(nt) >= 40:
                candidate_docs.append((nt, nt))
                continue
        if pf_mod is not None:
            url = str(s.get("url") or "").strip()
            if url.startswith(("http://", "https://")) and not url.lower().endswith(".pdf"):
                if url_cache is not None and url in url_cache:
                    hit = url_cache[url]
                else:
                    hit = pf_mod.lookup_cached_fulltext(url)
                    if url_cache is not None:
                        url_cache[url] = hit
                if hit.get("found") and hit.get("is_fulltext"):
                    candidate_docs.append((str(hit.get("norm_unicode") or ""), str(hit.get("norm_tex") or "")))
                    continue
        had_uncached_source = True

    if not candidate_docs:
        return {
            "status": "unverifiable_no_fulltext",
            "similarity": 0.0,
            "deterministic_drift": False,
            "missing_hedge": False,
            "detail": "No cached fulltext available (PDF/metadata-only/uncached).",
        }

    q_low = quote.lower()
    best_status = "fabricated"
    best_sim = 0.0
    best_span_text = ""
    best_ctx_window = ""

    # Tier 1: C-speed exact substring check across both Unicode & TeX normalized forms
    for doc_uni, doc_tex in candidate_docs:
        variants = (doc_uni,) if (not doc_tex or doc_tex == doc_uni) else (doc_uni, doc_tex)
        for doc in variants:
            if not doc:
                continue
            d_low = _get_lower(doc)
            pos = d_low.find(q_low)
            if pos >= 0:
                end_pos = pos + len(quote)
                best_status = "exact"
                best_sim = 1.0
                best_span_text = doc[pos:end_pos]
                ctx_lo = max(0, pos - context_radius)
                ctx_hi = min(len(doc), end_pos + context_radius)
                best_ctx_window = doc[ctx_lo:ctx_hi]
                break
        if best_status == "exact":
            break

    # Tier 2: Lazy indexed shingle windowing + SequenceMatcher on Tier-1 miss
    if best_status != "exact":
        for doc_uni, doc_tex in candidate_docs:
            variants = (doc_uni,) if (not doc_tex or doc_tex == doc_uni) else (doc_uni, doc_tex)
            for doc in variants:
                if not doc:
                    continue
                d_low = _get_lower(doc)
                sim, abs_s, abs_e, span_txt = _best_shingle_window(q_low, d_low, doc, doc_cache=doc_cache)
                if sim > best_sim:
                    best_sim = sim
                    best_span_text = span_txt
                    if abs_s >= 0:
                        ctx_lo = max(0, abs_s - context_radius)
                        ctx_hi = min(len(doc), abs_e + context_radius)
                        best_ctx_window = doc[ctx_lo:ctx_hi]
        if best_sim >= 0.90:
            best_status = "near"
        elif best_sim >= 0.62:
            best_status = "quote_drift"
        elif had_uncached_source:
            # Quote may have come from a co-cited PDF/metadata-only source without cached fulltext!
            return {
                "status": "unverifiable_no_fulltext",
                "similarity": round(best_sim, 3),
                "deterministic_drift": False,
                "missing_hedge": False,
                "detail": "Quote absent from cached source(s), but co-cited source lacks cached fulltext.",
            }
        else:
            best_status = "fabricated"

    # Deterministic numeric / denominator / negation drift verification
    deterministic_drift = False
    drift_reasons: List[str] = []
    if best_status in ("quote_drift", "fabricated"):
        deterministic_drift = True
        drift_reasons.append(f"span_mismatch(sim={best_sim:.2f})")

    claim_neg_advisory = ""
    if best_span_text:
        q_nums = _extract_numeric_tokens(quote)
        s_nums = _extract_numeric_tokens(best_span_text)
        # Numbers present in quote that do NOT exist in matched source span -> fabricated/altered figure
        invented_nums = q_nums - s_nums
        if invented_nums:
            deterministic_drift = True
            best_status = "quote_drift"
            drift_reasons.append(f"altered_numbers={sorted(invented_nums)[:4]}")
        # Deterministic negation flip strictly between matched source span and quote!
        span_neg = bool(_NEGATION_RE.search(best_span_text))
        quote_neg = bool(_NEGATION_RE.search(quote))
        claim_neg = bool(_NEGATION_RE.search(claim_text or ""))
        if span_neg != quote_neg:
            deterministic_drift = True
            best_status = "quote_drift"
            drift_reasons.append("quote_negation_flip")
        elif span_neg and not claim_neg and re.search(r"\b(?:does\s+not|did\s+not|failed\s+to|no\s+significant|cannot)\b", best_span_text, re.I):
            # Non-mutating advisory (positive paraphrases like "never fails" -> "always succeeds" are valid)
            claim_neg_advisory = "claim_omits_explicit_negation"

    # Non-mutating lexical hedge-drop / booster-insertion advisory on ±120-char context window
    missing_hedge = False
    hedge_detail = ""
    if best_ctx_window:
        ctx_hedges = {m.group(0).lower() for m in _HEDGE_RE.finditer(best_ctx_window)}
        claim_hedges = {m.group(0).lower() for m in _HEDGE_RE.finditer(claim_text or "")}
        claim_boosters = {m.group(0).lower() for m in _BOOSTER_RE.finditer(claim_text or "")}
        ctx_boosters = {m.group(0).lower() for m in _BOOSTER_RE.finditer(best_ctx_window)}
        dropped_hedges = sorted(ctx_hedges - claim_hedges)
        added_boosters = sorted(claim_boosters - ctx_boosters)
        if (dropped_hedges and not claim_hedges) or (added_boosters and ctx_hedges) or claim_neg_advisory:
            missing_hedge = True
            parts = []
            if dropped_hedges:
                parts.append(f"dropped_hedges={dropped_hedges[:4]}")
            if added_boosters:
                parts.append(f"added_boosters={added_boosters[:3]}")
            if claim_neg_advisory:
                parts.append(claim_neg_advisory)
            hedge_detail = "; ".join(parts)

    return {
        "status": best_status,
        "similarity": round(best_sim, 3),
        "deterministic_drift": deterministic_drift,
        "missing_hedge": missing_hedge,
        "detail": "; ".join(drift_reasons) if drift_reasons else hedge_detail,
        "hedge_detail": hedge_detail,
    }


def _norm_openalex_wid(raw: str) -> str:
    m = _OA_WORK_ID_RE.search(str(raw or "").strip())
    return m.group(1).upper() if m else ""


def collapse_citation_lineage(
    sources: Sequence[Dict[str, Any]],
    *,
    current_year: Optional[int] = None,
    work_meta_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    CI-9 1-Hop OpenAlex Citation-Lineage Collapse (DR-20261223-3784 C10):
      - Excludes seminal anchors via age-normalized velocity filter:
          cited_by_count >= 5,000 OR cited_by_count / max(1, age_yr) >= 750
          OR session corpus DF > 35% (when >= 4 scholarly sources have refs).
      - Union-Find hard-collapses two sources into 1 origin component iff:
          1. Direct 1-hop citation: W_A in R_B or W_B in R_A; OR
          2. IDF-weighted bibliographic coupling S_IDF-BC(A, B) >= 0.35.
      - Emits non-mutating advisory warnings for pairs in [0.20, 0.35).
    Returns `{"origin_overrides": {src_idx: "lineage:<root>"}, "collapsed_pairs": [...], "advisory_pairs": [...]}`.
    """
    yr = int(current_year or datetime.now(timezone.utc).year)
    meta_map: Dict[str, Dict[str, Any]] = dict(work_meta_map or {})

    # Gather scholarly nodes carrying openalex_id or referenced_works & auto-seed meta_map
    nodes: List[Dict[str, Any]] = []
    for idx, s in enumerate(sources):
        if not isinstance(s, dict):
            continue
        wid = _norm_openalex_wid(str(s.get("openalex_id") or ""))
        if wid and wid not in meta_map and (s.get("cited_by_count") is not None or s.get("publication_year") is not None):
            meta_map[wid] = {
                "cited_by_count": s.get("cited_by_count"),
                "publication_year": s.get("publication_year"),
            }
        refs_raw = s.get("referenced_works")
        if refs_raw is None:
            refs_raw = _safe_json_list(s.get("referenced_works_json"))
        refs = {_norm_openalex_wid(r) for r in (refs_raw or []) if _norm_openalex_wid(r)}
        if wid or refs:
            nodes.append({"idx": idx, "wid": wid, "refs": refs, "title": str(s.get("title") or "")[:60]})

    if len(nodes) < 2:
        return {"origin_overrides": {}, "collapsed_pairs": [], "advisory_pairs": [], "pairwise_edges": []}

    # Compute session-corpus DF for each referenced work
    df: Dict[str, int] = {}
    ref_docs = [nd for nd in nodes if nd["refs"]]
    n_ref_docs = len(ref_docs)
    for nd in ref_docs:
        for rw in nd["refs"]:
            df[rw] = df.get(rw, 0) + 1

    # Filter seminal anchors using age-normalized velocity + corpus DF > 35% (only when corpus >= 6 & freq >= 3)
    seminal: Set[str] = set()
    for rw, freq in df.items():
        if n_ref_docs >= 6 and freq >= 3 and (freq / n_ref_docs) > 0.35:
            seminal.add(rw)
            continue
        wm = meta_map.get(rw) or meta_map.get(f"https://openalex.org/{rw}")
        if isinstance(wm, dict):
            cites = wm.get("cited_by_count")
            pyear = wm.get("publication_year")
            if cites is not None:
                c_val = int(cites)
                vel_hit = (pyear is not None) and ((c_val / max(1, yr - int(pyear))) >= 750.0)
                if c_val >= 5000 or vel_hit:
                    seminal.add(rw)

    # Precompute IDF weights for surviving referenced works
    idf_sq: Dict[str, float] = {}
    for rw, freq in df.items():
        if rw not in seminal:
            w = math.log((n_ref_docs + 1.0) / (freq + 1.0)) + 1.0
            idf_sq[rw] = w * w

    parent = {nd["idx"]: nd["idx"] for nd in nodes}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    collapsed_pairs: List[Dict[str, Any]] = []
    advisory_pairs: List[Dict[str, Any]] = []
    pairwise_edges: List[Tuple[int, int]] = []

    for i in range(len(nodes)):
        na = nodes[i]
        filt_a = {r for r in na["refs"] if r not in seminal}
        norm_a = math.sqrt(sum(idf_sq.get(r, 1.0) for r in filt_a)) if filt_a else 0.0
        for j in range(i + 1, len(nodes)):
            nb = nodes[j]
            direct = bool((na["wid"] and na["wid"] in nb["refs"]) or (nb["wid"] and nb["wid"] in na["refs"]))
            if direct:
                union(na["idx"], nb["idx"])
                pairwise_edges.append((na["idx"], nb["idx"]))
                collapsed_pairs.append({"a_idx": na["idx"], "b_idx": nb["idx"], "reason": "direct_1hop_citation", "score": 1.0})
                continue
            filt_b = {r for r in nb["refs"] if r not in seminal}
            if not filt_a or not filt_b:
                continue
            shared = filt_a & filt_b
            if not shared:
                continue
            norm_b = math.sqrt(sum(idf_sq.get(r, 1.0) for r in filt_b))
            if norm_a <= 0 or norm_b <= 0:
                continue
            dot = sum(idf_sq.get(r, 1.0) for r in shared)
            s_idf_bc = dot / (norm_a * norm_b)
            if s_idf_bc >= 0.35:
                union(na["idx"], nb["idx"])
                pairwise_edges.append((na["idx"], nb["idx"]))
                collapsed_pairs.append({"a_idx": na["idx"], "b_idx": nb["idx"], "reason": "idf_bc_collapse", "score": round(s_idf_bc, 4)})
            elif s_idf_bc >= 0.20:
                advisory_pairs.append({"a_idx": na["idx"], "b_idx": nb["idx"], "score": round(s_idf_bc, 4)})

    # Only assign lineage override to components with >= 2 merged sources
    comp_members: Dict[int, List[int]] = {}
    for nd in nodes:
        r = find(nd["idx"])
        comp_members.setdefault(r, []).append(nd["idx"])

    origin_overrides: Dict[int, str] = {}
    for root, members in comp_members.items():
        if len(members) >= 2:
            tag = f"lineage:{root}"
            for m_idx in members:
                origin_overrides[m_idx] = tag

    return {
        "origin_overrides": origin_overrides,
        "collapsed_pairs": collapsed_pairs,
        "advisory_pairs": advisory_pairs,
        "pairwise_edges": pairwise_edges,
    }


def _claim_lineage_overrides(
    claim_src_idxs: Sequence[int],
    pairwise_edges: Sequence[Tuple[int, int]],
) -> Dict[int, str]:
    """
    Compute Union-Find lineage components strictly over a single claim's backing sources so an
    uncited survey hub S3 (`S1 <- S3 -> S2`) never transitively collapses independent papers S1 & S2!
    """
    idx_set = set(claim_src_idxs)
    if len(idx_set) < 2 or not pairwise_edges:
        return {}
    parent = {i: i for i in idx_set}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairwise_edges:
        if a in idx_set and b in idx_set:
            ra, rb = find(a), find(b)
            if ra != rb:
                if ra < rb:
                    parent[rb] = ra
                else:
                    parent[ra] = rb

    comps: Dict[int, List[int]] = {}
    for i in idx_set:
        comps.setdefault(find(i), []).append(i)
    overrides: Dict[int, str] = {}
    for root, members in comps.items():
        if len(members) >= 2:
            tag = f"lineage:{root}"
            for m in members:
                overrides[m] = tag
    return overrides


# ---------------------------------------------------------------------------
# Deterministic Prospective Epistemic Firewall & k=1 Cut-Vertex Scoring
# ---------------------------------------------------------------------------


def _source_origin_key(src: Dict[str, Any], mode: str, lineage_tag: str = "") -> str:
    if lineage_tag:
        return lineage_tag
    url = str(src.get("url") or "").strip()
    dom = str(src.get("domain") or _extract_domain(url)).strip().lower()
    method = str(src.get("fetch_method") or "primary_read").strip().lower()
    if mode in ("repo", "hybrid") and (dom in ("", "local-repo", "local", "local_file") or url.startswith("file://")):
        base = canonicalize_url(url, strip_line_fragment=True)
        fname = base.rsplit("/", 1)[-1] if "/" in base else (str(src.get("title") or "")[:40].lower())
        return f"repo:{method}:{fname}"
    if dom:
        return f"domain:{dom}"
    title = str(src.get("title") or "").strip().lower()[:60]
    return f"title:{title}"


def verify_evidence_pack(
    sources: Sequence[Dict[str, Any]],
    claims: Sequence[Dict[str, Any]],
    conflicts: Optional[Sequence[Dict[str, Any]]] = None,
    gaps: Optional[Sequence[Dict[str, Any]]] = None,
    *,
    mode: str = "hybrid",
    tier: str = "deep",
    as_of_date: str = "",
    freshness: str = "current",
    enforce_mutations: bool = True,
    check_quote_cache: bool = False,
    work_meta_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Deterministic, <15 ms warm prospective epistemic pre-audit & hard invariant gate (v3.5).

    Enforces:
      - CI-9 Quote-Drift Microscope (exact/shingle alignment + deterministic numeric/negation drift
        clamp + non-mutating ±120-char hedge-drop advisory + non-penalizing UNVERIFIABLE_NO_FULLTEXT)
      - CI-9 1-Hop OpenAlex Citation-Lineage Collapse (velocity-filtered S_IDF-BC >= 0.35 Union-Find)
      - CI-10 Decoupled `raw_probability` preserved pre-firewall before any display clamping
      - CI-13 `claim_type='analogy'` isolation so lateral analogies never pollute VeriScore precision
      - Never mutates historical database rows — runs strictly prospectively on new/updated packs.
    """
    conflicts_list = list(conflicts or [])
    gaps_list = list(gaps or [])
    eff_date = (as_of_date or today_iso()).strip()[:10]
    try:
        as_of_dt = datetime.strptime(eff_date, "%Y-%m-%d")
    except ValueError:
        as_of_dt = datetime.now(timezone.utc).replace(tzinfo=None)

    # CI-9 1-Hop OpenAlex Citation-Lineage Collapse across session sources
    lineage_info = collapse_citation_lineage(sources, current_year=as_of_dt.year, work_meta_map=work_meta_map)
    origin_overrides: Dict[int, str] = lineage_info["origin_overrides"]
    pairwise_edges: List[Tuple[int, int]] = lineage_info.get("pairwise_edges") or []

    src_by_exact: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    src_by_base: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    for s_idx, src in enumerate(sources):
        if not isinstance(src, dict):
            continue
        url = str(src.get("url") or "").strip()
        if url:
            src_by_exact[canonicalize_url(url, strip_line_fragment=False)] = (s_idx, src)
            src_by_base[canonicalize_url(url, strip_line_fragment=True)] = (s_idx, src)

    # Identify CI-13 lateral-only sources (never cited by any empirical/prescriptive claim) so `--creative`
    # never dilutes primary_ratio_pct or Grade A structural ceilings!
    empirical_cited_src_idxs: Set[int] = set()
    for raw_c in claims:
        if not isinstance(raw_c, dict):
            continue
        tk_l = str(raw_c.get("track_key") or "").strip().lower()
        ct_l = str(raw_c.get("claim_type") or "").strip().lower()
        if ct_l == "analogy" or "lateral" in tk_l:
            continue
        for u in _safe_json_list(raw_c.get("source_urls") if "source_urls" in raw_c else raw_c.get("source_urls_json")):
            hit = src_by_exact.get(canonicalize_url(u, strip_line_fragment=False)) or src_by_base.get(
                canonicalize_url(u, strip_line_fragment=True)
            )
            if hit is not None:
                empirical_cited_src_idxs.add(hit[0])

    lateral_only_src_idxs: Set[int] = set()
    all_primary_origins: Set[str] = set()
    primary_source_count = 0
    scored_source_count = 0

    for s_idx, src in enumerate(sources):
        if not isinstance(src, dict):
            continue
        stier = _norm_enum(src.get("source_tier"), VALID_SOURCE_TIERS, "primary")
        fmethod = _norm_enum(src.get("fetch_method"), VALID_FETCH_METHODS, "primary_read")
        src_tk = str(src.get("track_key") or "").strip().lower()
        if "lateral" in src_tk and s_idx not in empirical_cited_src_idxs:
            lateral_only_src_idxs.add(s_idx)
            continue
        scored_source_count += 1
        if stier in PRIMARY_EQUIV_TIERS and fmethod != "search_snippet" and not bool(src.get("retracted")):
            primary_source_count += 1
            all_primary_origins.add(_source_origin_key(src, mode, origin_overrides.get(s_idx, "")))

    qd_cache: Dict[str, Any] = {}

    alerts: List[str] = []
    for adv in lineage_info["advisory_pairs"][:6]:
        alerts.append(f"LINEAGE_ADVISORY: sources #{adv['a_idx']+1} & #{adv['b_idx']+1} share moderate coupling (S_IDF-BC={adv['score']}).")

    out_claims: List[Dict[str, Any]] = []
    verifiable_total = 0
    verifiable_verified = 0
    unremediated_laundering = 0
    k1_fragile_claims = 0
    counter_evidence_count = 0
    cross_model_splits = 0
    quote_drift_catches = 0
    hedge_warnings = 0
    lineage_collapses = len(lineage_info["collapsed_pairs"])
    analogy_claims = 0

    for idx, raw_c in enumerate(claims):
        if not isinstance(raw_c, dict):
            continue
        c = dict(raw_c)
        cid = f"C{idx + 1}"
        cat = _norm_enum(c.get("category"), VALID_CLAIM_CATEGORIES, "fact")
        ver = _norm_enum(c.get("verification"), VALID_VERIFICATIONS, "verified")
        conf = _clamp_int(c.get("confidence"), 0, 100, 80)

        # CI-10: Freeze unclamped raw_probability [0.0, 1.0] BEFORE any firewall clamping!
        if c.get("raw_probability") is not None:
            try:
                raw_p = max(0.0, min(1.0, float(c["raw_probability"])))
            except Exception:
                raw_p = round(conf / 100.0, 4)
        else:
            raw_p = round(conf / 100.0, 4)
        c["raw_probability"] = raw_p

        # CI-13: Claim type isolation (`analogy` NEVER pollutes empirical VeriScore precision!)
        tkey_low = str(c.get("track_key") or "").strip().lower()
        if str(c.get("claim_type") or "").strip().lower() == "analogy" or "lateral" in tkey_low:
            ctype = "analogy"
        elif c.get("claim_type"):
            ctype = _norm_enum(c.get("claim_type"), VALID_CLAIM_TYPES, "empirical")
        else:
            ctype = "empirical" if cat in EMPIRICAL_CLAIM_CATEGORIES else "prescriptive"
        c["claim_type"] = ctype

        laund = bool(c.get("laundering_flag"))
        split = bool(c.get("cross_model_split"))
        quote = str(c.get("evidence_quote") or c.get("quote") or "").strip()
        note = str(c.get("auditor_note") or "").strip()
        urls = _safe_json_list(c.get("source_urls") if "source_urls" in c else c.get("source_urls_json"))
        is_emp = (ctype == "empirical") and (cat in EMPIRICAL_CLAIM_CATEGORIES)

        if ctype == "analogy":
            analogy_claims += 1
        if cat == "counter_evidence" and ctype != "analogy":
            counter_evidence_count += 1
        if split:
            cross_model_splits += 1

        matched_pairs: List[Tuple[int, Dict[str, Any]]] = []
        orphan_urls: List[str] = []
        for u in urls:
            ce = canonicalize_url(u, strip_line_fragment=False)
            cb = canonicalize_url(u, strip_line_fragment=True)
            hit = src_by_exact.get(ce) or src_by_base.get(cb)
            if hit is not None:
                matched_pairs.append(hit)
            else:
                orphan_urls.append(u)

        matched_sources = [s for _, s in matched_pairs]

        # Compute distinct non-snippet origins (honoring CI-9 1-hop citation-lineage collapse!)
        non_snippet_pairs = [
            (s_idx, s)
            for s_idx, s in matched_pairs
            if _norm_enum(s.get("fetch_method"), VALID_FETCH_METHODS, "primary_read") != "search_snippet"
            and not bool(s.get("retracted"))
        ]
        non_snippet_matched = [s for _, s in non_snippet_pairs]
        raw_domain_origins = {_source_origin_key(s, mode, "") for _, s in non_snippet_pairs}
        claim_overrides = _claim_lineage_overrides([s_idx for s_idx, _ in non_snippet_pairs], pairwise_edges)
        origins = {_source_origin_key(s, mode, claim_overrides.get(s_idx, "")) for s_idx, s in non_snippet_pairs}
        k_origins = len(origins)
        lineage_collapsed_this_claim = len(raw_domain_origins) >= 2 and k_origins < len(raw_domain_origins)
        c["k_origins"] = k_origins

        notes_added: List[str] = []

        # 1. Retraction shield
        if any(bool(s.get("retracted")) for s in matched_sources):
            alerts.append(f"{cid}: cites retracted source — clamped to contested/refuted (<=25%).")
            if enforce_mutations:
                laund = True
                ver = "contested" if cat == "counter_evidence" else "refuted"
                conf = min(conf, 25)
                notes_added.append("[FIREWALL:retracted_source]")

        # 2. Hard anti-laundering lattice (forbid verified/corroborated when laundering_flag=True)
        if laund and ver in ("verified", "corroborated"):
            alerts.append(f"{cid}: laundering_flag=True incompatible with verification='{ver}' — clamped to contested (<=45%).")
            if enforce_mutations:
                ver = "contested"
                conf = min(conf, 45)
                notes_added.append("[FIREWALL:laundering_cap]")
        if laund:
            unremediated_laundering += 1

        # 3. Cross-model entailment split guard
        if split and ver in ("verified", "corroborated"):
            alerts.append(f"{cid}: cross-model entailment split — clamped to contested (<=72%).")
            if enforce_mutations:
                ver = "contested"
                conf = min(conf, 72)
                notes_added.append("[FIREWALL:cross_model_split]")

        # 4. Deterministic snippet-only cap
        if matched_sources and not non_snippet_matched and ctype != "analogy":
            alerts.append(f"{cid}: backed exclusively by search_snippet sources — capped at single_source/unverified (<=55%).")
            if enforce_mutations:
                if ver in ("verified", "corroborated"):
                    ver = "unverified" if cat in ("metric", "benchmark") else "single_source"
                conf = min(conf, 55)
                notes_added.append("[FIREWALL:snippet_cap]")

        # 5. Referential integrity (orphan URLs on empirical claims)
        if urls and not matched_sources and is_emp:
            alerts.append(f"{cid}: {len(orphan_urls)} orphan source URL(s) absent from sources table.")
            if enforce_mutations and ver in ("verified", "corroborated"):
                ver = "unverified"
                conf = min(conf, 45)
                notes_added.append("[FIREWALL:orphan_url]")

        # 6. Mode-aware + 1-hop lineage corroboration gate (corroborated requires k_origins >= 2)
        if ver == "corroborated" and matched_sources and k_origins < 2:
            if lineage_collapsed_this_claim:
                alerts.append(f"{cid}: 1-hop OpenAlex citation lineage collapsed distinct domains to k_origins={k_origins}.")
            if enforce_mutations:
                has_primary = any(
                    _norm_enum(s.get("source_tier"), VALID_SOURCE_TIERS, "primary") in PRIMARY_EQUIV_TIERS
                    for s in non_snippet_matched
                )
                ver = "verified" if has_primary else "single_source"
                notes_added.append("[FIREWALL:lineage_collapse]" if lineage_collapsed_this_claim else "[FIREWALL:single_origin_downgrade]")

        # 7. CI-9 Quote-Drift Microscope (deterministic numeric/span/negation drift clamp + non-mutating hedge advisory)
        qd = inspect_quote_drift(
            str(c.get("claim_text") or c.get("claim") or ""),
            quote,
            non_snippet_matched or matched_sources,
            check_cache=check_quote_cache,
            doc_cache=qd_cache,
        )
        prior_qd = str(c.get("quote_drift_status") or "").strip()
        prior_hw = bool(c.get("hedge_warning"))
        if qd["status"] == "unverifiable_no_fulltext" and not check_quote_cache and prior_qd:
            c["quote_drift_status"] = prior_qd
            c["hedge_warning"] = prior_hw
        else:
            c["quote_drift_status"] = qd["status"]
            c["hedge_warning"] = bool(qd["missing_hedge"])
        if qd["deterministic_drift"] and ctype != "analogy":
            quote_drift_catches += 1
            alerts.append(f"{cid}: QUOTE_DRIFT ({qd['status']}: {qd['detail']}) — clamped to contested (<=55%).")
            if enforce_mutations:
                if ver in ("verified", "corroborated", "single_source"):
                    ver = "contested"
                conf = min(conf, 55)
                notes_added.append(f"[FIREWALL:quote_drift:{qd['status']}]")
        if qd["missing_hedge"]:
            hedge_warnings += 1
            alerts.append(f"{cid}: MISSING_HEDGE advisory ({qd['hedge_detail'] or 'scope qualifier dropped in ±120-char window'}).")
            # Strictly non-mutating advisory per DR-20261223-3784 C9 / Gap 2!
            if "[ADVISORY:missing_hedge]" not in note:
                notes_added.append("[ADVISORY:missing_hedge]")

        # 8. Freshness advisory on 90d window
        if freshness == "90d" and matched_sources and cat in ("metric", "benchmark"):
            all_old = True
            any_dated = False
            for s in matched_sources:
                pd = str(s.get("published_date") or "").strip()[:10]
                if re.match(r"^\d{4}-\d{2}-\d{2}$", pd):
                    any_dated = True
                    try:
                        if (as_of_dt - datetime.strptime(pd, "%Y-%m-%d")).days <= 120:
                            all_old = False
                    except ValueError:
                        all_old = False
                else:
                    all_old = False
            if any_dated and all_old:
                notes_added.append("[STALE_SOURCE_90D]")

        # Track cut-vertex fragility (k=1 single-point-of-failure; analogies excluded)
        if ctype != "analogy" and ver in ("verified", "single_source") and k_origins <= 1 and (is_emp or cat == "recommendation"):
            k1_fragile_claims += 1

        if is_emp:
            verifiable_total += 1
            if ver in ("verified", "corroborated"):
                verifiable_verified += 1

        if enforce_mutations:
            c["verification"] = ver
            c["confidence"] = conf
            c["laundering_flag"] = laund
            if notes_added:
                c["auditor_note"] = f"{note} {' '.join(notes_added)}".strip()
        elif notes_added:
            # Preserve strictly non-mutating advisories even in pre-audit read mode
            adv_only = [n for n in notes_added if n.startswith("[ADVISORY:")]
            if adv_only:
                c["auditor_note"] = f"{note} {' '.join(adv_only)}".strip()
        out_claims.append(c)

    source_count = scored_source_count
    primary_ratio_pct = int(round((primary_source_count / source_count) * 100)) if source_count else 0
    verified_verifiable_pct = int(round((verifiable_verified / verifiable_total) * 100)) if verifiable_total else 0

    open_critical_conflicts = sum(
        1
        for cf in conflicts_list
        if isinstance(cf, dict) and not bool(cf.get("resolved")) and str(cf.get("severity") or "").lower() == "critical"
    )
    open_high_or_crit_conflicts = sum(
        1
        for cf in conflicts_list
        if isinstance(cf, dict)
        and not bool(cf.get("resolved"))
        and str(cf.get("severity") or "").lower() in ("critical", "high")
    )
    high_impact_open_gaps = sum(
        1
        for g in gaps_list
        if isinstance(g, dict)
        and str(g.get("status") or "open").lower() == "open"
        and str(g.get("impact") or "").lower() == "high"
    )

    min_origins_for_a = 2 if mode in ("repo", "hybrid") else 3
    if source_count == 0 or len(out_claims) == 0:
        grade_ceiling = "D"
    elif tier == "quick":
        if primary_ratio_pct >= 75 and verified_verifiable_pct >= 65 and open_critical_conflicts == 0:
            grade_ceiling = "B"
        elif primary_ratio_pct >= 35 and verified_verifiable_pct >= 25:
            grade_ceiling = "C"
        else:
            grade_ceiling = "D"
    elif (
        primary_ratio_pct >= 80
        and verified_verifiable_pct >= 75
        and open_high_or_crit_conflicts == 0
        and high_impact_open_gaps <= 1
        and len(all_primary_origins) >= min_origins_for_a
        and (counter_evidence_count >= 1 or len(conflicts_list) >= 1)
    ):
        grade_ceiling = "A"
    elif primary_ratio_pct >= 60 and verified_verifiable_pct >= 50 and open_critical_conflicts == 0:
        grade_ceiling = "B"
    elif primary_ratio_pct >= 35 and verified_verifiable_pct >= 25:
        grade_ceiling = "C"
    else:
        grade_ceiling = "D"

    conf_cap = 80 if (tier == "quick" and grade_ceiling == "B") else GRADE_CONF_CAP[grade_ceiling]
    conf_cap = max(30, conf_cap - (open_high_or_crit_conflicts * 8) - (max(0, high_impact_open_gaps - 1) * 4))

    return {
        "claims": out_claims,
        "alerts": alerts,
        "lineage": lineage_info,
        "metrics": {
            "source_count": source_count,
            "primary_source_count": primary_source_count,
            "primary_ratio_pct": primary_ratio_pct,
            "distinct_primary_origins": len(all_primary_origins),
            "verifiable_claims": verifiable_total,
            "verified_verifiable_claims": verifiable_verified,
            "verified_verifiable_pct": verified_verifiable_pct,
            "analogy_claims": analogy_claims,
            "laundering_claims": unremediated_laundering,
            "cross_model_splits": cross_model_splits,
            "quote_drift_catches": quote_drift_catches,
            "hedge_warnings": hedge_warnings,
            "lineage_collapses": lineage_collapses,
            "k1_fragile_claims": k1_fragile_claims,
            "open_critical_conflicts": open_critical_conflicts,
            "open_high_or_crit_conflicts": open_high_or_crit_conflicts,
            "high_impact_open_gaps": high_impact_open_gaps,
            "structural_grade_ceiling": grade_ceiling,
            "confidence_cap": conf_cap,
            "alert_count": len(alerts),
        },
    }


def clamp_grade_to_ceiling(requested_grade: str, ceiling_grade: str) -> str:
    req = _norm_enum(requested_grade, VALID_GRADES, "B")
    ceil = _norm_enum(ceiling_grade, VALID_GRADES, "B")
    if not req or req == "UNGRADED":
        return ceil
    if GRADE_RANK.get(req, 0) > GRADE_RANK.get(ceil, 0):
        return ceil
    return req


# ---------------------------------------------------------------------------
# Internal Upsert, FTS, and Telemetry Helpers
# ---------------------------------------------------------------------------


def _recompute_primary_ratio(conn: sqlite3.Connection, session_id: str) -> int:
    rows = conn.execute(
        "SELECT url, track_key, source_tier, fetch_method, retracted FROM sources WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    if not rows:
        ratio = 0
    else:
        emp_urls: Set[str] = set()
        for cr in conn.execute(
            "SELECT source_urls_json FROM claims WHERE session_id = ? AND COALESCE(claim_type, 'empirical') != 'analogy'",
            (session_id,),
        ).fetchall():
            for u in _safe_json_list(cr["source_urls_json"]):
                emp_urls.add(canonicalize_url(u, strip_line_fragment=False))
                emp_urls.add(canonicalize_url(u, strip_line_fragment=True))
        scored = [
            r
            for r in rows
            if not (
                "lateral" in str(r["track_key"] or "").lower()
                and canonicalize_url(str(r["url"] or ""), strip_line_fragment=False) not in emp_urls
                and canonicalize_url(str(r["url"] or ""), strip_line_fragment=True) not in emp_urls
            )
        ]
        if not scored:
            ratio = 0
        else:
            primary_hits = sum(
                1
                for r in scored
                if (
                    r["source_tier"] in PRIMARY_EQUIV_TIERS
                    and r["fetch_method"] != "search_snippet"
                    and not bool(r["retracted"])
                )
            )
            ratio = int(round((primary_hits / len(scored)) * 100))
    conn.execute("UPDATE sessions SET primary_source_ratio = ? WHERE id = ?", (ratio, session_id))
    return ratio


def _rebuild_fts_for_session(conn: sqlite3.Connection, session_id: str, *, is_new: bool = False) -> None:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not is_new:
        # session_id is UNINDEXED in both tables, so each DELETE scans the whole index: skip it for new dossiers.
        conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM claims_fts WHERE session_id = ?", (session_id,))
    if not row:
        return
    claims = conn.execute(
        "SELECT id, claim_text, evidence_quote, auditor_note, verification, laundering_flag, source_urls_json FROM claims WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    sources = conn.execute(
        "SELECT title, domain, url, quote_excerpt FROM sources WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    claims_blob = " | ".join(
        f"{c['claim_text']} {c['evidence_quote']} {c['auditor_note']}".strip() for c in claims
    )[:60_000]
    sources_blob = " | ".join(
        f"{s['title']} {s['domain']} {s['quote_excerpt']}".strip() for s in sources
    )[:40_000]
    conn.execute(
        """
        INSERT INTO sessions_fts(
            session_id, title, question, executive_summary, tags, workspace, mode, claims_blob, sources_blob
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            row["title"],
            row["question"],
            row["executive_summary"],
            row["tags"],
            row["workspace"],
            row["mode"],
            claims_blob,
            sources_blob,
        ),
    )
    ws = row["workspace"] or ""
    for c in claims:
        conn.execute(
            """
            INSERT INTO claims_fts(
                claim_id, session_id, verification, laundering_flag, workspace,
                claim_text, evidence_quote, auditor_note, source_urls
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                c["id"],
                session_id,
                c["verification"],
                int(c["laundering_flag"]),
                ws,
                c["claim_text"],
                c["evidence_quote"],
                c["auditor_note"],
                c["source_urls_json"],
            ),
        )


def _upsert_tracks(
    conn: sqlite3.Connection,
    session_id: str,
    tracks: List[Dict[str, Any]],
    *,
    reconcile_terminal: bool = False,
) -> None:
    now = utc_now()
    seen_keys: Set[str] = set()
    for idx, t in enumerate(tracks):
        if not isinstance(t, dict):
            continue
        tkey = redact_secrets(t.get("track_key") or f"track_{idx + 1}").strip().lower()
        tkey = re.sub(r"[^a-z0-9_-]+", "_", tkey)[:48] or f"track_{idx + 1}"
        seen_keys.add(tkey)
        role_kind = _norm_enum(t.get("role_kind"), VALID_TRACK_ROLES, "scout")
        role_meta = ROLE_MAP.get(role_kind, ROLE_MAP["scout"])
        label = redact_secrets(t.get("track_label") or role_meta["label"]).strip()
        tool_lane = _norm_enum(t.get("tool_lane"), VALID_TOOL_LANES, "search_web")
        status = _norm_enum(t.get("status"), VALID_TRACK_STATUSES, "done" if reconcile_terminal else "pending")
        sub_q = redact_secrets(t.get("sub_question") or "").strip()
        budget_used = _clamp_int(t.get("budget_used"), 0, 200, 0)
        budget_max = _clamp_int(t.get("budget_max"), 1, 200, 10)
        findings = redact_secrets(t.get("findings_summary") or "").strip()
        prim_found = _clamp_int(t.get("primary_sources_found"), 0, 500, 0)
        gaps_list = _safe_json_list(t.get("gaps") if "gaps" in t else t.get("gaps_json"))
        uid = str(t.get("uid") or "").strip() or stable_child_uid("TRK", session_id, tkey)

        existing = conn.execute(
            "SELECT * FROM tracks WHERE session_id = ? AND track_key = ?",
            (session_id, tkey),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE tracks SET
                    uid = ?, track_label = ?, role_kind = ?, tool_lane = ?, status = ?,
                    sub_question = ?, budget_used = ?, budget_max = ?,
                    findings_summary = ?, primary_sources_found = ?, gaps_json = ?, updated_at = ?
                WHERE session_id = ? AND track_key = ?
                """,
                (
                    existing["uid"] or uid,
                    label or existing["track_label"],
                    role_kind if "role_kind" in t else existing["role_kind"],
                    tool_lane if "tool_lane" in t else existing["tool_lane"],
                    status if "status" in t else existing["status"],
                    sub_q if "sub_question" in t else existing["sub_question"],
                    budget_used if "budget_used" in t else existing["budget_used"],
                    budget_max if "budget_max" in t else existing["budget_max"],
                    findings if "findings_summary" in t else existing["findings_summary"],
                    prim_found if "primary_sources_found" in t else existing["primary_sources_found"],
                    json.dumps(gaps_list, ensure_ascii=False)
                    if ("gaps" in t or "gaps_json" in t)
                    else existing["gaps_json"],
                    now,
                    session_id,
                    tkey,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO tracks(
                    session_id, uid, track_key, track_label, role_kind, tool_lane, status,
                    sub_question, budget_used, budget_max, findings_summary,
                    primary_sources_found, gaps_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    uid,
                    tkey,
                    label,
                    role_kind,
                    tool_lane,
                    status,
                    sub_q,
                    budget_used,
                    budget_max,
                    findings,
                    prim_found,
                    json.dumps(gaps_list, ensure_ascii=False),
                    now,
                ),
            )

    if reconcile_terminal:
        # Prevent zombie running/pending Phase-0 tracks from surviving in completed dossiers
        rows = conn.execute(
            "SELECT track_key, status FROM tracks WHERE session_id = ?",
            (session_id,),
        ).fetchall()
        for r in rows:
            if r["track_key"] not in seen_keys and r["status"] in ("pending", "running"):
                conn.execute(
                    "UPDATE tracks SET status = 'stalled_cancelled', updated_at = ? WHERE session_id = ? AND track_key = ?",
                    (now, session_id, r["track_key"]),
                )


def _upsert_sources(
    conn: sqlite3.Connection,
    session_id: str,
    sources: List[Dict[str, Any]],
    *,
    replace: bool = False,
) -> None:
    if replace:
        conn.execute("DELETE FROM sources WHERE session_id = ?", (session_id,))
    today = today_iso()
    now = utc_now()
    for idx, src in enumerate(sources):
        if not isinstance(src, dict):
            continue
        title = redact_secrets(src.get("title") or "").strip()
        url = redact_secrets(src.get("url") or "").strip()
        if not title and not url:
            continue
        domain = redact_secrets(src.get("domain") or _extract_domain(url)).strip().lower()
        tier = _norm_enum(src.get("source_tier"), VALID_SOURCE_TIERS, "primary")
        method = _norm_enum(src.get("fetch_method"), VALID_FETCH_METHODS, "primary_read")
        pub_date = redact_secrets(src.get("published_date") or "").strip()[:32]
        ret_date = redact_secrets(src.get("retrieved_date") or today).strip()[:32]
        rel = _norm_enum(src.get("reliability"), VALID_RELIABILITIES, "high" if tier in PRIMARY_EQUIV_TIERS else "medium")
        quote = redact_secrets(src.get("quote_excerpt") or "").strip()
        notes = redact_secrets(src.get("notes") or "").strip()
        tkey = redact_secrets(src.get("track_key") or "").strip().lower()
        retracted = 1 if bool(src.get("retracted")) else 0
        digest = redact_secrets(src.get("contextual_digest") or "").strip()[:600]
        oa_id = redact_secrets(src.get("openalex_id") or "").strip()[:120]
        refs_in = src.get("referenced_works") if "referenced_works" in src else src.get("referenced_works_json")
        refs_list = _safe_json_list(refs_in)[:500]
        cites_val = src.get("cited_by_count")
        cites_int = int(cites_val) if cites_val is not None and str(cites_val).lstrip("-").isdigit() else None
        pyear_val = src.get("publication_year")
        pyear_int = int(pyear_val) if pyear_val is not None and str(pyear_val).isdigit() else None
        dedup_key = (canonicalize_url(url, strip_line_fragment=False) if url else f"title:{title.lower()[:120]}:{idx}")[:400]
        uid = str(src.get("uid") or "").strip() or stable_child_uid("SRC", session_id, dedup_key)

        conn.execute(
            """
            INSERT INTO sources(
                session_id, uid, track_key, title, url, domain, source_tier, fetch_method,
                published_date, retrieved_date, reliability, quote_excerpt, notes,
                retracted, contextual_digest, openalex_id, referenced_works_json,
                cited_by_count, publication_year, dedup_key, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, dedup_key) DO UPDATE SET
                uid = CASE WHEN sources.uid != '' THEN sources.uid ELSE excluded.uid END,
                track_key = CASE WHEN excluded.track_key != '' THEN excluded.track_key ELSE sources.track_key END,
                title = CASE WHEN excluded.title != '' THEN excluded.title ELSE sources.title END,
                domain = CASE WHEN excluded.domain != '' THEN excluded.domain ELSE sources.domain END,
                source_tier = excluded.source_tier,
                fetch_method = CASE
                    WHEN excluded.fetch_method != 'search_snippet' THEN excluded.fetch_method
                    ELSE sources.fetch_method
                END,
                published_date = CASE WHEN excluded.published_date != '' THEN excluded.published_date ELSE sources.published_date END,
                retrieved_date = excluded.retrieved_date,
                reliability = excluded.reliability,
                quote_excerpt = CASE WHEN excluded.quote_excerpt != '' THEN excluded.quote_excerpt ELSE sources.quote_excerpt END,
                notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE sources.notes END,
                retracted = MAX(sources.retracted, excluded.retracted),
                contextual_digest = CASE WHEN excluded.contextual_digest != '' THEN excluded.contextual_digest ELSE sources.contextual_digest END,
                openalex_id = CASE WHEN excluded.openalex_id != '' THEN excluded.openalex_id ELSE sources.openalex_id END,
                referenced_works_json = CASE WHEN excluded.referenced_works_json != '[]' THEN excluded.referenced_works_json ELSE sources.referenced_works_json END,
                cited_by_count = COALESCE(excluded.cited_by_count, sources.cited_by_count),
                publication_year = COALESCE(excluded.publication_year, sources.publication_year),
                updated_at = excluded.updated_at
            """,
            (
                session_id,
                uid,
                tkey,
                title or domain or url,
                url,
                domain,
                tier,
                method,
                pub_date,
                ret_date,
                rel,
                quote,
                notes,
                retracted,
                digest,
                oa_id,
                json.dumps(refs_list, ensure_ascii=False),
                cites_int,
                pyear_int,
                dedup_key,
                now,
            ),
        )


def _upsert_claims(
    conn: sqlite3.Connection,
    session_id: str,
    claims: List[Dict[str, Any]],
    *,
    replace: bool = False,
    enforce_claim_invariants: bool = True,
) -> None:
    if replace:
        conn.execute("DELETE FROM claims WHERE session_id = ?", (session_id,))
    today = today_iso()
    now = utc_now()
    for c in claims:
        if not isinstance(c, dict):
            continue
        text = redact_secrets(c.get("claim_text") or c.get("claim") or "").strip()
        if not text:
            continue
        tkey = redact_secrets(c.get("track_key") or "").strip().lower()
        cat = _norm_enum(c.get("category"), VALID_CLAIM_CATEGORIES, "fact")
        ver = _norm_enum(c.get("verification"), VALID_VERIFICATIONS, "verified")
        conf = _clamp_int(c.get("confidence"), 0, 100, 80)
        quote = redact_secrets(c.get("evidence_quote") or c.get("quote") or "").strip()
        urls = _safe_json_list(c.get("source_urls") if "source_urls" in c else c.get("source_urls_json"))
        stier = _norm_enum(c.get("source_tier"), VALID_SOURCE_TIERS, "primary")
        as_of = redact_secrets(c.get("as_of_date") or today).strip()[:32]
        laundering = 1 if bool(c.get("laundering_flag")) else 0
        anote = redact_secrets(c.get("auditor_note") or "").strip()
        entail = _norm_enum(c.get("entailment"), VALID_ENTAILMENTS, "")
        falsifier = redact_secrets(c.get("falsifying_condition") or "").strip()[:500]
        h_ids = _safe_json_list(c.get("hypothesis_ids") if "hypothesis_ids" in c else c.get("hypothesis_ids_json"))
        k_orig = _clamp_int(c.get("k_origins"), 0, 100, 0)
        cm_split = 1 if bool(c.get("cross_model_split")) else 0
        ctype = _norm_enum(
            c.get("claim_type") or ("analogy" if "lateral" in tkey else ("empirical" if cat in EMPIRICAL_CLAIM_CATEGORIES else "prescriptive")),
            VALID_CLAIM_TYPES,
            "empirical",
        )
        raw_p_in = c.get("raw_probability")
        raw_p_val: Optional[float] = None
        if raw_p_in is not None:
            try:
                raw_p_val = round(max(0.0, min(1.0, float(raw_p_in))), 4)
            except Exception:
                raw_p_val = None
        qd_status = _norm_enum(c.get("quote_drift_status"), VALID_QUOTE_DRIFT_STATUSES, "")
        hedge_w = 1 if bool(c.get("hedge_warning")) else 0

        # Prospective hard impossible-state guard
        if enforce_claim_invariants and laundering and ver in ("verified", "corroborated"):
            ver = "contested"
            conf = min(conf, 45)
            if "[FIREWALL:laundering_cap]" not in anote:
                anote = f"{anote} [FIREWALL:laundering_cap]".strip()

        uid = str(c.get("uid") or "").strip() or stable_child_uid("CLM", session_id, f"{tkey}|{text[:180]}")
        conn.execute(
            """
            INSERT INTO claims(
                session_id, uid, track_key, claim_text, category, verification, confidence,
                evidence_quote, source_urls_json, source_tier, as_of_date, laundering_flag,
                auditor_note, entailment, falsifying_condition, hypothesis_ids_json,
                k_origins, cross_model_split, claim_type, raw_probability,
                quote_drift_status, hedge_warning, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                uid,
                tkey,
                text,
                cat,
                ver,
                conf,
                quote,
                json.dumps(urls, ensure_ascii=False),
                stier,
                as_of,
                laundering,
                anote,
                entail,
                falsifier,
                json.dumps(h_ids, ensure_ascii=False),
                k_orig,
                cm_split,
                ctype,
                raw_p_val,
                qd_status,
                hedge_w,
                now,
            ),
        )


def _upsert_conflicts(
    conn: sqlite3.Connection,
    session_id: str,
    conflicts: List[Dict[str, Any]],
    *,
    replace: bool = False,
) -> None:
    if replace:
        conn.execute("DELETE FROM conflicts WHERE session_id = ?", (session_id,))
    now = utc_now()
    for item in conflicts:
        if not isinstance(item, dict):
            continue
        topic = redact_secrets(item.get("topic") or "").strip()
        if not topic:
            continue
        uid = str(item.get("uid") or "").strip() or stable_child_uid("CNF", session_id, topic[:160])
        conn.execute(
            """
            INSERT INTO conflicts(
                session_id, uid, topic, position_a, sources_a, position_b, sources_b,
                resolution, severity, resolved, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                uid,
                topic,
                redact_secrets(item.get("position_a") or "").strip(),
                redact_secrets(item.get("sources_a") or "").strip(),
                redact_secrets(item.get("position_b") or "").strip(),
                redact_secrets(item.get("sources_b") or "").strip(),
                redact_secrets(item.get("resolution") or "").strip(),
                _norm_enum(item.get("severity"), VALID_SEVERITIES, "medium"),
                1 if bool(item.get("resolved")) else 0,
                now,
            ),
        )


def _upsert_gaps(
    conn: sqlite3.Connection,
    session_id: str,
    gaps: List[Dict[str, Any]],
    *,
    replace: bool = False,
) -> None:
    if replace:
        conn.execute("DELETE FROM gaps WHERE session_id = ?", (session_id,))
    now = utc_now()
    for item in gaps:
        if isinstance(item, str):
            q = redact_secrets(item).strip()
            if not q:
                continue
            uid = stable_child_uid("GAP", session_id, q[:160])
            conn.execute(
                "INSERT INTO gaps(session_id, uid, question, reason, impact, suggested_next_step, status, updated_at) VALUES (?, ?, ?, '', 'medium', '', 'open', ?)",
                (session_id, uid, q, now),
            )
            continue
        if not isinstance(item, dict):
            continue
        q = redact_secrets(item.get("question") or item.get("gap") or "").strip()
        if not q:
            continue
        uid = str(item.get("uid") or "").strip() or stable_child_uid("GAP", session_id, q[:160])
        conn.execute(
            """
            INSERT INTO gaps(
                session_id, uid, question, reason, impact, suggested_next_step, status,
                resolved_by_session_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                uid,
                q,
                redact_secrets(item.get("reason") or "").strip(),
                _norm_enum(item.get("impact"), VALID_IMPACTS, "medium"),
                redact_secrets(item.get("suggested_next_step") or "").strip(),
                _norm_enum(item.get("status"), VALID_GAP_STATUSES, "open"),
                redact_secrets(item.get("resolved_by_session_id") or "").strip(),
                now,
            ),
        )


# ---------------------------------------------------------------------------
# Session CRUD & Dossier Recording
# ---------------------------------------------------------------------------


def upsert_session(
    conn: sqlite3.Connection,
    *,
    session_id: Optional[str] = None,
    title: Optional[str] = None,
    question: Optional[str] = None,
    workspace: Optional[str] = None,
    tier: Optional[str] = None,
    mode: Optional[str] = None,
    engine: Optional[str] = None,
    phase: Optional[str] = None,
    status: Optional[str] = None,
    model_policy: Optional[str] = None,
    as_of_date: Optional[str] = None,
    conversation_id: Optional[str] = None,
    tags: Optional[str] = None,
    notes: Optional[str] = None,
    output_profile: Optional[str] = None,
    ttl_days: Optional[int] = None,
    parent_session_id: Optional[str] = None,
    hypotheses: Optional[List[Any]] = None,
    kg_candidates: Optional[List[Dict[str, Any]]] = None,
    audit_metrics: Optional[Dict[str, Any]] = None,
    tracks: Optional[List[Dict[str, Any]]] = None,
    sources: Optional[List[Dict[str, Any]]] = None,
    claims: Optional[List[Dict[str, Any]]] = None,
    conflicts: Optional[List[Dict[str, Any]]] = None,
    gaps: Optional[List[Dict[str, Any]]] = None,
    replace_sources: bool = False,
    replace_claims: bool = False,
    replace_conflicts: bool = False,
    replace_gaps: bool = False,
    finalize: bool = True,
) -> Dict[str, Any]:
    """Create or update a dossier. finalize=False leaves the transaction open (no index, no commit) for the caller."""
    now = utc_now()
    sid = redact_secrets(session_id or "").strip()
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone() if sid else None
    while not sid:
        # Only 65,536 ids exist per day: never let a new dossier overwrite one that already has the id.
        candidate = generate_session_id()
        if not conn.execute("SELECT 1 FROM sessions WHERE id = ?", (candidate,)).fetchone():
            sid = candidate
    host = current_host()

    if existing:
        eff_as_of = redact_secrets(as_of_date).strip()[:32] if as_of_date is not None else existing["as_of_date"]
        eff_ttl = _clamp_int(ttl_days, 1, 3650, existing["ttl_days"] or 90) if ttl_days is not None else (existing["ttl_days"] or 90)
        eff_stale = compute_stale_after(eff_as_of, eff_ttl) if (ttl_days is not None or as_of_date is not None or not existing["stale_after"]) else existing["stale_after"]
        conn.execute(
            """
            UPDATE sessions SET
                title = ?, question = ?, workspace = ?, tier = ?, mode = ?, engine = ?,
                phase = ?, status = ?, model_policy = ?, as_of_date = ?,
                conversation_id = ?, tags = ?, notes = ?,
                origin_host = CASE WHEN origin_host = '' THEN ? ELSE origin_host END,
                output_profile = ?, ttl_days = ?, stale_after = ?, parent_session_id = ?,
                hypotheses_json = ?, kg_candidates_json = ?, audit_metrics_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                redact_secrets(title).strip() if title is not None else existing["title"],
                redact_secrets(question).strip() if question is not None else existing["question"],
                redact_secrets(workspace).strip() if workspace is not None else existing["workspace"],
                _norm_enum(tier, VALID_TIERS, existing["tier"]) if tier is not None else existing["tier"],
                _norm_enum(mode, VALID_MODES, existing["mode"]) if mode is not None else existing["mode"],
                _norm_enum(engine, VALID_ENGINES, existing["engine"]) if engine is not None else existing["engine"],
                _norm_enum(phase, VALID_PHASES, existing["phase"]) if phase is not None else existing["phase"],
                _norm_enum(status, VALID_SESSION_STATUSES, existing["status"]) if status is not None else existing["status"],
                redact_secrets(model_policy).strip() if model_policy is not None else existing["model_policy"],
                eff_as_of,
                redact_secrets(conversation_id).strip() if conversation_id is not None else existing["conversation_id"],
                redact_secrets(tags).strip() if tags is not None else existing["tags"],
                redact_secrets(notes).strip() if notes is not None else existing["notes"],
                host,
                _norm_enum(output_profile, VALID_OUTPUT_PROFILES, existing["output_profile"] or "decision")
                if output_profile is not None
                else (existing["output_profile"] or "decision"),
                eff_ttl,
                eff_stale,
                redact_secrets(parent_session_id).strip() if parent_session_id is not None else (existing["parent_session_id"] or ""),
                json.dumps(hypotheses, ensure_ascii=False) if hypotheses is not None else existing["hypotheses_json"],
                json.dumps(kg_candidates, ensure_ascii=False) if kg_candidates is not None else existing["kg_candidates_json"],
                json.dumps(audit_metrics, ensure_ascii=False) if audit_metrics is not None else existing["audit_metrics_json"],
                now,
                sid,
            ),
        )
    else:
        t_val = _norm_enum(tier, VALID_TIERS, "deep")
        e_default = "swarm" if t_val == "swarm" else "run_workflow"
        eff_as_of = redact_secrets(as_of_date or today_iso()).strip()[:32]
        eff_ttl = _clamp_int(ttl_days, 1, 3650, 90) if ttl_days is not None else 90
        eff_stale = compute_stale_after(eff_as_of, eff_ttl)
        conn.execute(
            """
            INSERT INTO sessions(
                id, title, question, workspace, tier, mode, engine, phase, status,
                model_policy, as_of_date, conversation_id, tags, notes,
                origin_host, output_profile, ttl_days, stale_after, parent_session_id,
                hypotheses_json, kg_candidates_json, audit_metrics_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                redact_secrets(title or question or "Untitled Investigation").strip()[:220],
                redact_secrets(question or title or "").strip(),
                redact_secrets(workspace or "").strip(),
                t_val,
                _norm_enum(mode, VALID_MODES, "web"),
                _norm_enum(engine, VALID_ENGINES, e_default),
                _norm_enum(phase, VALID_PHASES, "scoped"),
                _norm_enum(status, VALID_SESSION_STATUSES, "active"),
                redact_secrets(model_policy or "inherit").strip() or "inherit",
                eff_as_of,
                redact_secrets(conversation_id or "").strip(),
                redact_secrets(tags or "").strip(),
                redact_secrets(notes or "").strip(),
                host,
                _norm_enum(output_profile, VALID_OUTPUT_PROFILES, "decision"),
                eff_ttl,
                eff_stale,
                redact_secrets(parent_session_id or "").strip(),
                json.dumps(hypotheses or [], ensure_ascii=False),
                json.dumps(kg_candidates or [], ensure_ascii=False),
                json.dumps(audit_metrics or {}, ensure_ascii=False),
                now,
                now,
            ),
        )

    if tracks:
        _upsert_tracks(conn, sid, tracks, reconcile_terminal=False)
    if sources is not None:
        _upsert_sources(conn, sid, sources, replace=replace_sources)
    if claims is not None:
        _upsert_claims(conn, sid, claims, replace=replace_claims)
    if conflicts is not None:
        _upsert_conflicts(conn, sid, conflicts, replace=replace_conflicts)
    if gaps is not None:
        _upsert_gaps(conn, sid, gaps, replace=replace_gaps)

    if not finalize:
        return {}
    _recompute_primary_ratio(conn, sid)
    _rebuild_fts_for_session(conn, sid, is_new=existing is None)
    conn.commit()
    return get_session_bundle(conn, sid)


def record_dossier(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    title: Optional[str] = None,
    executive_summary: str,
    evidence_grade: str = "B",
    confidence: int = 80,
    as_of_date: Optional[str] = None,
    artifact_path: Optional[str] = None,
    tags: Optional[str] = None,
    output_profile: Optional[str] = None,
    ttl_days: Optional[int] = None,
    parent_session_id: Optional[str] = None,
    hypotheses: Optional[List[Any]] = None,
    kg_candidates: Optional[List[Dict[str, Any]]] = None,
    audit_metrics: Optional[Dict[str, Any]] = None,
    tracks: Optional[List[Dict[str, Any]]] = None,
    sources: Optional[List[Dict[str, Any]]] = None,
    claims: Optional[List[Dict[str, Any]]] = None,
    conflicts: Optional[List[Dict[str, Any]]] = None,
    gaps: Optional[List[Dict[str, Any]]] = None,
    enforce_grade_ceiling: bool = False,
    auto_register_forecasts: Optional[bool] = None,
    check_quote_cache: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Atomically record a completed dossier. Strictly prospective:
      - Always reconciles terminal tracks (eliminating zombie pending/running Phase-0 tracks).
      - Always enforces claim-level impossible-state guards (laundering_flag=1 != verified).
      - Computes deterministic structural `audit_metrics` (ceiling, k=1 fragility, alerts).
      - When `enforce_grade_ceiling=True` (used by `research_lib.py` v3.0 pipelines), clamps
        session `evidence_grade` and `confidence` to deterministic proper-scoring ceilings.
    """
    sid = redact_secrets(session_id or "").strip()
    if not sid:
        raise ValueError("session_id is required")
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    if not existing:
        upsert_session(conn, session_id=sid, title=title or "Deep Research Dossier")
        existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()

    if tracks is not None:
        _upsert_tracks(conn, sid, tracks, reconcile_terminal=True)
    else:
        # Still clear any orphaned pending/running tracks if tracks were pre-registered
        conn.execute(
            "UPDATE tracks SET status = 'stalled_cancelled', updated_at = ? WHERE session_id = ? AND status IN ('pending', 'running')",
            (utc_now(), sid),
        )
    if sources is not None:
        _upsert_sources(conn, sid, sources, replace=True)
    if conflicts is not None:
        _upsert_conflicts(conn, sid, conflicts, replace=True)
    if gaps is not None:
        _upsert_gaps(conn, sid, gaps, replace=True)

    # Fetch effective persisted sources/conflicts/gaps for deterministic prospective verification
    eff_sources = [dict(r) for r in conn.execute("SELECT * FROM sources WHERE session_id = ?", (sid,)).fetchall()]
    eff_conflicts = [dict(r) for r in conn.execute("SELECT * FROM conflicts WHERE session_id = ?", (sid,)).fetchall()]
    eff_gaps = [dict(r) for r in conn.execute("SELECT * FROM gaps WHERE session_id = ?", (sid,)).fetchall()]
    eff_as_of = redact_secrets(as_of_date).strip()[:32] if as_of_date else (existing["as_of_date"] or today_iso())
    eff_mode = existing["mode"] or "hybrid"
    eff_tier = existing["tier"] or "deep"

    eff_claims_in = claims
    if eff_claims_in is None:
        eff_claims_in = [dict(r) for r in conn.execute("SELECT * FROM claims WHERE session_id = ?", (sid,)).fetchall()]

    eff_check_quote = bool(check_quote_cache) if check_quote_cache is not None else bool(enforce_grade_ceiling)
    fw = verify_evidence_pack(
        eff_sources,
        eff_claims_in,
        eff_conflicts,
        eff_gaps,
        mode=eff_mode,
        tier=eff_tier,
        as_of_date=eff_as_of,
        enforce_mutations=bool(enforce_grade_ceiling),
        check_quote_cache=eff_check_quote,
    )

    if claims is not None:
        _upsert_claims(conn, sid, fw["claims"], replace=True, enforce_claim_invariants=True)
    elif enforce_grade_ceiling and fw["claims"]:
        _upsert_claims(conn, sid, fw["claims"], replace=True, enforce_claim_invariants=True)
    else:
        # Populate k_origins (and quote_drift_status/hedge_warning when checked) non-destructively
        for cl in fw["claims"]:
            if cl.get("id"):
                conn.execute(
                    "UPDATE claims SET k_origins = ?, quote_drift_status = CASE WHEN ? != '' THEN ? ELSE quote_drift_status END, hedge_warning = MAX(hedge_warning, ?) WHERE id = ? AND session_id = ?",
                    (
                        int(cl.get("k_origins") or 0),
                        str(cl.get("quote_drift_status") or ""),
                        str(cl.get("quote_drift_status") or ""),
                        1 if cl.get("hedge_warning") else 0,
                        int(cl["id"]),
                        sid,
                    ),
                )

    final_grade = _norm_enum(evidence_grade, VALID_GRADES, "B")
    final_conf = _clamp_int(confidence, 0, 100, 80)
    if enforce_grade_ceiling:
        final_grade = clamp_grade_to_ceiling(final_grade, fw["metrics"]["structural_grade_ceiling"])
        final_conf = min(final_conf, int(fw["metrics"]["confidence_cap"]))

    merged_metrics = dict(fw["metrics"])
    if isinstance(audit_metrics, dict):
        merged_metrics.update(audit_metrics)
    if fw["alerts"]:
        merged_metrics["pre_audit_alerts"] = fw["alerts"][:25]

    eff_ttl = _clamp_int(ttl_days, 1, 3650, existing["ttl_days"] or 90) if ttl_days is not None else (existing["ttl_days"] or 90)
    eff_stale = compute_stale_after(eff_as_of, eff_ttl)

    eff_ap = redact_secrets(artifact_path).strip() if artifact_path is not None else existing["artifact_path"]
    art_sha = existing["artifact_sha256"] or ""
    if eff_ap:
        try:
            ap_p = Path(eff_ap).expanduser()
            if ap_p.is_file():
                art_sha = hashlib.sha256(ap_p.read_bytes()).hexdigest()[:32]
        except Exception:
            pass

    now = utc_now()
    conn.execute(
        """
        UPDATE sessions SET
            title = ?,
            executive_summary = ?,
            evidence_grade = ?,
            confidence = ?,
            as_of_date = ?,
            artifact_path = ?,
            artifact_sha256 = ?,
            tags = ?,
            origin_host = CASE WHEN origin_host = '' THEN ? ELSE origin_host END,
            output_profile = ?,
            ttl_days = ?,
            stale_after = ?,
            parent_session_id = ?,
            hypotheses_json = ?,
            kg_candidates_json = ?,
            audit_metrics_json = ?,
            phase = 'completed',
            status = 'completed',
            updated_at = ?
        WHERE id = ?
        """,
        (
            redact_secrets(title).strip() if title else existing["title"],
            redact_secrets(executive_summary).strip(),
            final_grade,
            final_conf,
            eff_as_of,
            eff_ap,
            art_sha,
            redact_secrets(tags).strip() if tags is not None else existing["tags"],
            current_host(),
            _norm_enum(output_profile, VALID_OUTPUT_PROFILES, existing["output_profile"] or "decision")
            if output_profile is not None
            else (existing["output_profile"] or "decision"),
            eff_ttl,
            eff_stale,
            redact_secrets(parent_session_id).strip() if parent_session_id is not None else (existing["parent_session_id"] or ""),
            json.dumps(hypotheses, ensure_ascii=False) if hypotheses is not None else existing["hypotheses_json"],
            json.dumps(kg_candidates, ensure_ascii=False) if kg_candidates is not None else existing["kg_candidates_json"],
            json.dumps(merged_metrics, ensure_ascii=False),
            now,
            sid,
        ),
    )

    _recompute_primary_ratio(conn, sid)
    _rebuild_fts_for_session(conn, sid)
    should_reg = bool(auto_register_forecasts) if auto_register_forecasts is not None else bool(enforce_grade_ceiling)
    if should_reg:
        auto_register_session_forecasts(conn, sid, max_per_session=2)
    conn.commit()
    try:
        conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    except Exception:
        pass
    return get_session_bundle(conn, sid)


def update_dossier_lifecycle(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    status: Optional[str] = None,
    cortex_logged: Optional[bool] = None,
    cortex_memory_id: Optional[int] = None,
    cortex_memory_uuid: Optional[str] = None,
    council_session_id: Optional[str] = None,
    artifact_path: Optional[str] = None,
    repo_doc_path: Optional[str] = None,
    artifact_mirror_rel: Optional[str] = None,
    notes: Optional[str] = None,
    gap_id: Optional[int] = None,
    gap_status: Optional[str] = None,
    resolved_by_session_id: Optional[str] = None,
    claim_id: Optional[int] = None,
    claim_verification: Optional[str] = None,
) -> Dict[str, Any]:
    sid = redact_secrets(session_id or "").strip()
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    if not existing:
        raise ValueError(f"Unknown deep-research session: {sid}")

    now = utc_now()
    conn.execute(
        """
        UPDATE sessions SET
            status = ?,
            cortex_logged = ?,
            cortex_memory_id = ?,
            cortex_memory_uuid = ?,
            council_session_id = ?,
            artifact_path = ?,
            repo_doc_path = ?,
            artifact_mirror_rel = ?,
            notes = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (
            _norm_enum(status, VALID_SESSION_STATUSES, existing["status"]) if status is not None else existing["status"],
            (1 if cortex_logged else 0) if cortex_logged is not None else existing["cortex_logged"],
            int(cortex_memory_id) if cortex_memory_id is not None else existing["cortex_memory_id"],
            redact_secrets(cortex_memory_uuid).strip() if cortex_memory_uuid is not None else existing["cortex_memory_uuid"],
            redact_secrets(council_session_id).strip() if council_session_id is not None else existing["council_session_id"],
            redact_secrets(artifact_path).strip() if artifact_path is not None else existing["artifact_path"],
            redact_secrets(repo_doc_path).strip() if repo_doc_path is not None else existing["repo_doc_path"],
            redact_secrets(artifact_mirror_rel).strip() if artifact_mirror_rel is not None else existing["artifact_mirror_rel"],
            redact_secrets(notes).strip() if notes is not None else existing["notes"],
            now,
            sid,
        ),
    )

    if gap_id is not None and gap_status is not None:
        gs = _norm_enum(gap_status, VALID_GAP_STATUSES, "open")
        rbs = redact_secrets(resolved_by_session_id or "").strip()
        conn.execute(
            "UPDATE gaps SET status = ?, resolved_by_session_id = CASE WHEN ? != '' THEN ? ELSE resolved_by_session_id END, updated_at = ? WHERE id = ? AND session_id = ?",
            (gs, rbs, rbs, now, int(gap_id), sid),
        )

    if claim_id is not None and claim_verification is not None:
        cv = _norm_enum(claim_verification, VALID_VERIFICATIONS, "verified")
        conn.execute(
            "UPDATE claims SET verification = ?, updated_at = ? WHERE id = ? AND session_id = ?",
            (cv, now, int(claim_id), sid),
        )

    _rebuild_fts_for_session(conn, sid)
    conn.commit()
    return get_session_bundle(conn, sid)


def delete_session(conn: sqlite3.Connection, session_id: str) -> bool:
    sid = redact_secrets(session_id or "").strip()
    cur = conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
    conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (sid,))
    conn.execute("DELETE FROM claims_fts WHERE session_id = ?", (sid,))
    conn.commit()
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Cross-OS 5-Rung Artifact Path Resolution & Confinement
# ---------------------------------------------------------------------------


def allowed_artifact_roots(
    extra_roots: Optional[Sequence[Path]] = None,
    db_path: Optional[Path] = None,
) -> List[Path]:
    """Approved roots for safe_artifact_path() confinement (zero path traversal)."""
    home = Path.home()
    roots: List[Path] = [
        Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR") or (home / ".gemini" / "antigravity" / "brain")),
        Path(os.environ.get("ANTIGRAVITY_REPORTS_DIR") or (home / "Documents" / "Antigravity-Reports")),
        Path(os.environ.get("CORTEX_VAULT_DIR") or (home / "Documents" / "Cortex-Vault")),
        home / "Projects",
        default_research_dir(),
    ]
    if db_path is not None:
        roots.append(Path(db_path).expanduser().resolve().parent)
    env_extra = os.environ.get("DEEP_RESEARCH_ALLOWED_ARTIFACT_ROOTS", "").strip()
    if env_extra:
        for seg in env_extra.split(os.pathsep):
            if seg.strip():
                roots.append(Path(seg.strip()))
    if extra_roots:
        roots.extend(extra_roots)
    resolved: List[Path] = []
    seen: Set[str] = set()
    for r in roots:
        try:
            rp = r.expanduser().resolve()
            key = str(rp)
            if key not in seen:
                seen.add(key)
                resolved.append(rp)
        except Exception:
            continue
    return resolved


def safe_artifact_path(
    path_str: str,
    *,
    extra_roots: Optional[Sequence[Path]] = None,
    db_path: Optional[Path] = None,
) -> Optional[Path]:
    """Resolve an artifact strictly inside approved roots (blocks .., escaping symlinks, non-MD/TXT)."""
    raw = str(path_str or "").strip()
    if not raw or "\x00" in raw:
        return None
    parts = [seg for seg in raw.replace("\\", "/").split("/") if seg]
    if ".." in parts:
        return None
    try:
        cand = Path(raw).expanduser().resolve()
    except Exception:
        return None
    if cand.suffix.lower() not in (".md", ".markdown", ".txt"):
        return None
    for root in allowed_artifact_roots(extra_roots=extra_roots, db_path=db_path):
        try:
            cand.relative_to(root)
            return cand
        except ValueError:
            continue
    return None


def _lookup_cortex_mirror_meta(conversation_id: str, filename: str) -> Optional[Dict[str, str]]:
    """Optional read-only lookup in ~/.gemini/cortex/cortex.db for cross-host artifact mirrors."""
    cdb = Path(os.environ.get("CORTEX_DB_PATH") or (Path.home() / ".gemini" / "cortex" / "cortex.db")).expanduser()
    if not cdb.is_file():
        return None
    try:
        cc = sqlite3.connect(f"{cdb.resolve().as_uri()}?mode=ro", uri=True, timeout=2.0)
        cc.row_factory = sqlite3.Row
        try:
            row = None
            if conversation_id and filename:
                row = cc.execute(
                    "SELECT mirror_path, file_path, summary, headings FROM artifacts WHERE conversation_id = ? AND filename = ? ORDER BY updated_at DESC LIMIT 1",
                    (conversation_id, filename),
                ).fetchone()
            if row is None and filename:
                row = cc.execute(
                    "SELECT mirror_path, file_path, summary, headings FROM artifacts WHERE filename = ? ORDER BY updated_at DESC LIMIT 1",
                    (filename,),
                ).fetchone()
            return dict(row) if row else None
        finally:
            cc.close()
    except Exception:
        return None


def resolve_and_heal_artifact_path(
    conn: sqlite3.Connection,
    session_row: Dict[str, Any],
    *,
    extra_roots: Optional[Sequence[Path]] = None,
    db_path: Optional[Path] = None,
    persist_heal: bool = True,
) -> Dict[str, Any]:
    """
    5-rung deterministic cross-OS artifact path resolver (strictly confined by safe_artifact_path):
      Rung 1: Direct local safe path (`repo_doc_path` or `artifact_path`).
      Rung 2: Cross-OS Brain / Projects path translation (`C:\\Users\\...` -> `~/...`).
      Rung 3: Local `~/Projects/<workspace>/docs/research/` scan matching session ID or stripped stem.
      Rung 4: Optional RO `~/.gemini/cortex/cortex.db` `artifacts.mirror_path` -> `Antigravity-Reports` / `Cortex-Vault`.
      Rung 5: Optional non-destructive writeback of `repo_doc_path` / `artifact_mirror_rel` (never mutates grades).
    """
    sid = str(session_row.get("id") or "")
    ap = str(session_row.get("artifact_path") or "").strip()
    rdp = str(session_row.get("repo_doc_path") or "").strip()
    mrel = str(session_row.get("artifact_mirror_rel") or "").strip()
    ws = str(session_row.get("workspace") or "").strip()
    cid = str(session_row.get("conversation_id") or "").strip()

    home = Path.home()
    reports_dir = Path(os.environ.get("ANTIGRAVITY_REPORTS_DIR") or (home / "Documents" / "Antigravity-Reports"))
    vault_dir = Path(os.environ.get("CORTEX_VAULT_DIR") or (home / "Documents" / "Cortex-Vault"))
    brain_dir = Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR") or (home / ".gemini" / "antigravity" / "brain"))

    # Rung 1: Direct safe path (prefer published repo_doc_path if valid, else artifact_path)
    for cand_str, rung_lbl in ((ap, "direct"), (rdp, "repo_doc")):
        if not cand_str:
            continue
        sp = safe_artifact_path(cand_str, extra_roots=extra_roots, db_path=db_path)
        if sp is not None and sp.is_file():
            return {"exists": True, "resolved_path": str(sp), "file_uri": sp.as_uri(), "rung": rung_lbl, "mirror_pending": ""}

    # Rung 2: Cross-OS Brain or Projects translation
    if ap:
        m_brain = _WIN_BRAIN_RE.match(ap)
        if m_brain:
            cand = brain_dir / m_brain.group(1) / Path(m_brain.group(2).replace("\\", "/")).name
            sp = safe_artifact_path(str(cand), extra_roots=extra_roots, db_path=db_path)
            if sp is not None and sp.is_file():
                return {"exists": True, "resolved_path": str(sp), "file_uri": sp.as_uri(), "rung": "brain_translate", "mirror_pending": ""}
        m_proj = _WIN_PROJECTS_RE.match(ap)
        if m_proj:
            rel = m_proj.group(1).replace("\\", "/")
            cand = home / "Projects" / rel
            sp = safe_artifact_path(str(cand), extra_roots=extra_roots, db_path=db_path)
            if sp is not None and sp.is_file():
                if persist_heal and sid and str(sp) != rdp:
                    conn.execute("UPDATE sessions SET repo_doc_path = ? WHERE id = ?", (str(sp), sid))
                    conn.commit()
                return {"exists": True, "resolved_path": str(sp), "file_uri": sp.as_uri(), "rung": "projects_translate", "mirror_pending": ""}

    # Extract basename safely across Windows/POSIX separators
    fn = ap.replace("\\", "/").rsplit("/", 1)[-1] if ap else ""
    stem_stripped = re.sub(r"^deep_research_", "", Path(fn).stem, flags=re.IGNORECASE) if fn else ""

    # Rung 3: Local ~/Projects/<workspace>/docs/research/ lookup
    proj_root = home / "Projects"
    if proj_root.is_dir():
        search_dirs: List[Path] = []
        if ws and (proj_root / ws / "docs").is_dir():
            search_dirs.append(proj_root / ws / "docs")
        if sid:
            for pdir in sorted(proj_root.iterdir()):
                ddir = pdir / "docs" / "research"
                if ddir.is_dir() and ddir not in search_dirs:
                    search_dirs.append(ddir)
        for d in search_dirs:
            try:
                for cand in d.rglob("*.md"):
                    cname = cand.name
                    if (sid and sid in cname) or (fn and cname == fn) or (stem_stripped and stem_stripped in cname.lower()):
                        sp = safe_artifact_path(str(cand), extra_roots=extra_roots, db_path=db_path)
                        if sp is not None and sp.is_file():
                            if persist_heal and sid and str(sp) != rdp:
                                conn.execute("UPDATE sessions SET repo_doc_path = ? WHERE id = ?", (str(sp), sid))
                                conn.commit()
                            return {"exists": True, "resolved_path": str(sp), "file_uri": sp.as_uri(), "rung": "workspace_docs", "mirror_pending": ""}
            except Exception:
                continue

    # Rung 4: Existing artifact_mirror_rel or optional read-only Cortex artifacts registry
    mirror_rel = mrel
    if not mirror_rel and (cid or fn):
        meta = _lookup_cortex_mirror_meta(cid, fn)
        if meta and meta.get("mirror_path"):
            mirror_rel = str(meta["mirror_path"]).replace("\\", "/").lstrip("/")
            if persist_heal and sid and mirror_rel != mrel:
                conn.execute("UPDATE sessions SET artifact_mirror_rel = ? WHERE id = ?", (mirror_rel, sid))
                conn.commit()
    if mirror_rel:
        for base_dir in (reports_dir, vault_dir):
            cand = base_dir / mirror_rel
            sp = safe_artifact_path(str(cand), extra_roots=extra_roots, db_path=db_path)
            if sp is not None and sp.is_file():
                return {"exists": True, "resolved_path": str(sp), "file_uri": sp.as_uri(), "rung": "cortex_mirror", "mirror_pending": ""}
        return {"exists": False, "resolved_path": "", "file_uri": "", "rung": "mirror_pending", "mirror_pending": mirror_rel}

    return {"exists": False, "resolved_path": "", "file_uri": "", "rung": "missing", "mirror_pending": ""}


def repair_all_artifact_paths(
    conn: sqlite3.Connection,
    *,
    extra_roots: Optional[Sequence[Path]] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Non-destructively run 5-rung artifact path healing across all sessions (never mutates grades)."""
    rows = [dict(r) for r in conn.execute("SELECT * FROM sessions ORDER BY updated_at DESC").fetchall()]
    counts: Dict[str, int] = {"total": len(rows), "direct": 0, "healed_local": 0, "mirror_pending": 0, "missing": 0}
    for row in rows:
        res = resolve_and_heal_artifact_path(conn, row, extra_roots=extra_roots, db_path=db_path, persist_heal=True)
        rung = res["rung"]
        if rung == "direct":
            counts["direct"] += 1
        elif res["exists"]:
            counts["healed_local"] += 1
        elif rung == "mirror_pending":
            counts["mirror_pending"] += 1
        else:
            counts["missing"] += 1
    return counts


# ---------------------------------------------------------------------------
# Cross-Dossier Epistemic Preflight Grounding (claims_fts + Poison-Well + x_research)
# ---------------------------------------------------------------------------


def _build_fts_query(raw: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_.-]+", raw)
    cleaned = [t.replace('"', "") for t in tokens if len(t) >= 2]
    if not cleaned:
        return ""
    return " OR ".join(f'"{t}"*' for t in cleaned[:8])


def _build_fts_and_query(raw: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_.-]+", raw)
    cleaned = [t.replace('"', "") for t in tokens if t]
    if not cleaned:
        return ""
    return " AND ".join(f'"{t}"*' for t in cleaned[:10])


def preflight_grounding(
    conn: sqlite3.Connection,
    query: str,
    *,
    workspace: str = "",
    limit: int = 6,
    include_x_research: bool = True,
    cross_workspace: bool = False,
) -> Dict[str, Any]:
    """
    <10 ms Phase-0 Cross-Dossier Epistemic Memory Bank lookup:
      - verified_priors: top corroborated/verified claims from prior completed dossiers
      - poison_well_tombstones: prior refuted or laundering_flag=1 traps to avoid repeating
      - matching_open_gaps: unresolved historical gaps this investigation can close
      - x_research_leads: optional RO lookup in ~/.gemini/cortex/x_research.db (Lane 0.5)
      - When `cross_workspace=True` (CI-13 Lateral Scout), boosts orthogonal workspaces != `workspace`.
    """
    fts_q = _build_fts_query(query)
    verified_priors: List[Dict[str, Any]] = []
    poison_well: List[Dict[str, Any]] = []
    open_gaps: List[Dict[str, Any]] = []
    x_leads: List[Dict[str, Any]] = []

    if fts_q:
        try:
            ws_order = (
                "(CASE WHEN s.workspace != ? AND s.workspace != '' AND ? != '' THEN -5.0 ELSE 0.0 END)"
                if cross_workspace
                else "(CASE WHEN s.workspace = ? AND ? != '' THEN -5.0 ELSE 0.0 END)"
            )
            rows = conn.execute(
                f"""
                SELECT c.id, c.session_id, c.claim_text, c.verification, c.confidence,
                       c.laundering_flag, c.auditor_note, c.as_of_date, c.source_urls_json,
                       s.title AS session_title, s.workspace
                FROM claims_fts f
                JOIN claims c ON c.id = f.claim_id
                JOIN sessions s ON s.id = c.session_id
                WHERE claims_fts MATCH ? AND s.status = 'completed' AND COALESCE(c.claim_type, 'empirical') != 'analogy'
                ORDER BY {ws_order} + bm25(claims_fts) ASC
                LIMIT ?
                """,
                (fts_q, workspace, workspace, max(limit * 3, 18)),
            ).fetchall()
            for r in rows:
                item = {
                    "claim_id": r["id"],
                    "session_id": r["session_id"],
                    "session_title": r["session_title"],
                    "claim_text": r["claim_text"],
                    "verification": r["verification"],
                    "confidence": r["confidence"],
                    "as_of_date": r["as_of_date"],
                    "auditor_note": r["auditor_note"],
                    "source_urls": _safe_json_list(r["source_urls_json"])[:3],
                }
                if bool(r["laundering_flag"]) or r["verification"] == "refuted":
                    if len(poison_well) < limit:
                        poison_well.append(item)
                elif r["verification"] in ("verified", "corroborated") and len(verified_priors) < limit:
                    verified_priors.append(item)
        except sqlite3.OperationalError:
            pass

        # Matching historical open gaps
        tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_.-]{3,}", query)[:6]]
        if tokens:
            like_clauses = " OR ".join(["LOWER(g.question) LIKE ?" for _ in tokens])
            params = [f"%{t}%" for t in tokens]
            g_rows = conn.execute(
                f"""
                SELECT g.id, g.session_id, g.question, g.impact, g.suggested_next_step, s.title AS session_title
                FROM gaps g JOIN sessions s ON s.id = g.session_id
                WHERE g.status = 'open' AND s.status = 'completed' AND ({like_clauses})
                ORDER BY CASE g.impact WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, g.id DESC
                LIMIT ?
                """,
                [*params, limit],
            ).fetchall()
            open_gaps = [dict(r) for r in g_rows]

    # Optional RO Lane 0.5 x_research.db frontier leads (zero-hardcode Path.home(), graceful no-op)
    if include_x_research and fts_q:
        xdb = Path(os.environ.get("X_RESEARCH_DB_PATH") or (Path.home() / ".gemini" / "cortex" / "x_research.db")).expanduser()
        if xdb.is_file():
            try:
                xc = sqlite3.connect(f"{xdb.resolve().as_uri()}?mode=ro", uri=True, timeout=1.5)
                xc.row_factory = sqlite3.Row
                try:
                    xrows = xc.execute(
                        """
                        SELECT i.tweet_id, i.author_handle, i.url, i.created_at, i.text, i.my_note,
                               i.signal_score, i.card_url, i.expanded_urls_json
                        FROM items_fts f
                        JOIN items i ON i.rowid = f.rowid
                        WHERE items_fts MATCH ?
                        ORDER BY i.signal_score DESC, bm25(items_fts) ASC
                        LIMIT ?
                        """,
                        (fts_q, min(limit, 5)),
                    ).fetchall()
                    for xr in xrows:
                        x_leads.append(
                            {
                                "author": f"@{xr['author_handle']}" if xr["author_handle"] else "",
                                "url": xr["url"],
                                "created_at": xr["created_at"],
                                "signal_score": xr["signal_score"],
                                "my_note": (xr["my_note"] or "")[:200],
                                "text": (xr["text"] or "")[:240],
                                "expanded_urls": _safe_json_list(xr["expanded_urls_json"])[:4],
                                "card_url": xr["card_url"] or "",
                                "source_tier": "community",
                            }
                        )
                finally:
                    xc.close()
            except Exception:
                pass

    return {
        "verified_priors": verified_priors,
        "poison_well_tombstones": poison_well,
        "matching_open_gaps": open_gaps,
        "x_research_leads": x_leads,
    }


def derive_kg_candidates(bundle: Dict[str, Any], *, limit: int = 5) -> List[Dict[str, Any]]:
    """Return up to `limit` high-confidence (>=85%, non-laundered) bi-temporal KG triples for opt-in Cortex projection."""
    s = bundle.get("session") or {}
    explicit = s.get("kg_candidates") or []
    out: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str, str]] = set()
    as_of = str(s.get("as_of_date") or today_iso())

    for item in explicit:
        if not isinstance(item, dict):
            continue
        subj = redact_secrets(str(item.get("subject") or "")).strip()[:120]
        pred = redact_secrets(str(item.get("predicate") or "")).strip()[:80]
        obj = redact_secrets(str(item.get("object") or "")).strip()[:180]
        if not (subj and pred and obj):
            continue
        key = (subj.lower(), pred.lower(), obj.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "subject": subj,
                "predicate": pred,
                "object": obj,
                "valid_from": str(item.get("valid_from") or as_of)[:32],
                "confidence": _clamp_int(item.get("confidence"), 0, 100, 90),
                "notes": redact_secrets(str(item.get("notes") or f"From dossier {s.get('id', '')}")).strip()[:240],
                "source_url": str(item.get("source_url") or ""),
                "origin": "explicit",
            }
        )
        if len(out) >= limit:
            return out

    # Deterministically derive clean opt-in triples from top verified/corroborated >=85% claims
    pred_map = {
        "architecture": "uses_architecture",
        "benchmark": "benchmarked_at",
        "metric": "measured_metric",
        "recommendation": "recommends",
        "fact": "verified_finding",
        "counter_evidence": "bounded_by",
        "risk": "mitigates_risk",
    }
    subject_default = (str(s.get("workspace") or "").strip() or str(s.get("title") or "").split(":")[0].strip() or str(s.get("id") or ""))[:96]
    ranked = sorted(
        [
            c
            for c in (bundle.get("claims") or [])
            if c.get("claim_type") != "analogy"
            and c.get("verification") in ("verified", "corroborated")
            and not c.get("laundering_flag")
            and int(c.get("confidence") or 0) >= 85
            and str(c.get("claim_text") or "").strip()
        ],
        key=lambda c: (-int(c.get("confidence") or 0), -(int(c.get("k_origins") or 0)), int(c.get("id") or 0)),
    )
    for c in ranked:
        if len(out) >= limit:
            break
        pred = pred_map.get(str(c.get("category") or "fact"), "verified_finding")
        obj = redact_secrets(str(c.get("claim_text") or "").strip())
        if len(obj) > 160:
            obj = obj[:157].rstrip() + "..."
        key = (subject_default.lower(), pred.lower(), obj.lower())
        if key in seen:
            continue
        seen.add(key)
        urls = c.get("source_urls") or []
        out.append(
            {
                "subject": subject_default,
                "predicate": pred,
                "object": obj,
                "valid_from": str(c.get("as_of_date") or as_of)[:32],
                "confidence": int(c.get("confidence") or 85),
                "notes": f"Dossier {s.get('id', '')} ({c.get('verification')}, {c.get('confidence')}%)",
                "source_url": str(urls[0]) if urls else "",
                "origin": "derived",
            }
        )
    return out


def export_council_pack(conn: sqlite3.Connection, session_id: str) -> Dict[str, Any]:
    """Convert a completed Deep Research dossier into ready-to-ingest /council Phase-0 evidence & kill criteria."""
    bundle = get_session_bundle(conn, session_id)
    s = bundle["session"]
    evidence: List[Dict[str, Any]] = []
    empirical_claims = [c for c in bundle["claims"] if c.get("claim_type") != "analogy"]
    for c in empirical_claims[:25]:
        ver_map = {
            "verified": "verified",
            "corroborated": "verified",
            "single_source": "partial",
            "contested": "contested",
            "refuted": "contested",
            "unverified": "unverified",
        }
        evidence.append(
            {
                "source_kind": "deep_research",
                "title": f"[{s['id']}] {c['category'].upper()} ({c['confidence']}%)",
                "claim": c["claim_text"],
                "verification": ver_map.get(c["verification"], "partial"),
                "citation": (c["source_urls"][0] if c["source_urls"] else s.get("artifact_path") or s["id"]),
            }
        )
    kill_candidates: List[Dict[str, str]] = []
    for c in empirical_claims:
        if c.get("falsifying_condition") or (c.get("k_origins", 0) == 1 and c["verification"] in ("verified", "single_source")):
            kill_candidates.append(
                {
                    "claim": c["claim_text"][:200],
                    "falsifying_condition": c.get("falsifying_condition") or f"Single-origin k=1 fragility on: {c['claim_text'][:120]}",
                }
            )
    empirical_to_verify = [
        g["question"] for g in bundle["gaps"] if g["status"] == "open" and g["impact"] in ("high", "medium")
    ][:6]
    return {
        "source_session_id": s["id"],
        "title": s["title"],
        "evidence_grade": s["evidence_grade"],
        "confidence": s["confidence"],
        "primary_source_ratio": s["primary_source_ratio"],
        "executive_summary": s["executive_summary"],
        "evidence": evidence,
        "conflicts": bundle["conflicts"],
        "kill_criterion_candidates": kill_candidates[:8],
        "empirical_claims_to_verify": empirical_to_verify,
        "kg_candidates": derive_kg_candidates(bundle),
    }


# ---------------------------------------------------------------------------
# CI-10: Pre-Registered Claim Forecasts, SmoothECE & Dual-Gated Recalibration
# ---------------------------------------------------------------------------


def _logit(p: float) -> float:
    pc = max(1e-5, min(1.0 - 1e-5, float(p)))
    return math.log(pc / (1.0 - pc))


def _sigmoid(z: float) -> float:
    if z >= 0:
        ez = math.exp(-min(z, 60.0))
        return 1.0 / (1.0 + ez)
    ez = math.exp(max(z, -60.0))
    return ez / (1.0 + ez)


def compute_smooth_ece(
    probs: Sequence[float],
    outcomes: Sequence[int],
    *,
    bandwidth: Optional[float] = None,
) -> float:
    """
    Pure-stdlib Reflected-Kernel Gaussian SmoothECE (Błasiok & Nakkiran ICLR 2024).
    Avoids >5 pp finite-sample upward bias of fixed/adaptive binned ECE at N <= 200.
    """
    n = len(probs)
    if n == 0 or n != len(outcomes):
        return 0.0
    ps = [max(0.0, min(1.0, float(p))) for p in probs]
    ys = [1.0 if int(y) else 0.0 for y in outcomes]
    if bandwidth is not None and bandwidth > 0:
        sigma = float(bandwidth)
    else:
        mean_p = sum(ps) / n
        var_p = sum((p - mean_p) ** 2 for p in ps) / max(1, n - 1) if n > 1 else 0.04
        std_p = max(0.05, math.sqrt(max(var_p, 1e-6)))
        # Silverman rule-of-thumb bounded in [0.06, 0.25] for stable reflected kernel smoothing
        sigma = max(0.06, min(0.25, 1.06 * std_p * (n ** (-0.2))))
    inv_2s2 = 1.0 / (2.0 * sigma * sigma)
    # Forecasts share few distinct probabilities, so work on those instead of on every pair of forecasts.
    groups: Dict[float, List[float]] = {}
    for p, y in zip(ps, ys):
        g = groups.setdefault(p, [0.0, 0.0])
        g[0] += 1.0
        g[1] += y
    points = sorted((p, cnt, pos) for p, (cnt, pos) in groups.items())
    abs_bias_sum = 0.0
    for ti, ti_count, _ in points:
        w_sum = 0.0
        r_sum = 0.0
        for pj, cnt, pos in points:
            d0 = ti - pj
            d1 = ti + pj
            d2 = 2.0 - ti - pj
            k = math.exp(-d0 * d0 * inv_2s2) + math.exp(-d1 * d1 * inv_2s2) + math.exp(-d2 * d2 * inv_2s2)
            w_sum += k * cnt
            r_sum += k * (pos - cnt * pj)
        if w_sum > 0:
            abs_bias_sum += ti_count * abs(r_sum / w_sum)
    return round(abs_bias_sum / n, 6)


def fit_shift_1p_l2(
    probs: Sequence[float],
    outcomes: Sequence[int],
    *,
    l2: float = 0.25,
    max_iter: int = 30,
) -> float:
    """L2-regularized 1-parameter logit-shift recalibrator: p_cal = sigmoid(logit(p) + delta)."""
    zs = [_logit(p) for p in probs]
    ys = [1.0 if int(y) else 0.0 for y in outcomes]
    delta = 0.0
    for _ in range(max_iter):
        g = l2 * delta
        h = l2
        for z, y in zip(zs, ys):
            q = _sigmoid(z + delta)
            g += (q - y)
            h += q * (1.0 - q)
        if h <= 1e-12:
            break
        step = g / h
        delta -= max(-2.0, min(2.0, step))
        if abs(step) < 1e-6:
            break
    return round(delta, 6)


def fit_platt_l2(
    probs: Sequence[float],
    outcomes: Sequence[int],
    *,
    l2_a: float = 1.0,
    l2_b: float = 0.25,
    max_iter: int = 35,
) -> Tuple[float, float]:
    """Identity-shrunk L2 Platt recalibrator: p_cal = sigmoid(a * logit(p) + b), shrunk toward (1, 0)."""
    zs = [_logit(p) for p in probs]
    ys = [1.0 if int(y) else 0.0 for y in outcomes]
    a, b = 1.0, 0.0
    for _ in range(max_iter):
        ga = l2_a * (a - 1.0)
        gb = l2_b * b
        haa = l2_a
        hbb = l2_b
        hab = 0.0
        for z, y in zip(zs, ys):
            q = _sigmoid(a * z + b)
            w = q * (1.0 - q)
            err = q - y
            ga += err * z
            gb += err
            haa += w * z * z
            hbb += w
            hab += w * z
        det = haa * hbb - hab * hab
        if abs(det) <= 1e-12:
            break
        da = (hbb * ga - hab * gb) / det
        db = (-hab * ga + haa * gb) / det
        a = max(0.1, min(5.0, a - max(-1.5, min(1.5, da))))
        b = max(-5.0, min(5.0, b - max(-1.5, min(1.5, db))))
        if abs(da) < 1e-6 and abs(db) < 1e-6:
            break
    return round(a, 6), round(b, 6)


def _wilson_ci_95(k_pos: int, n: int) -> List[float]:
    if n <= 0:
        return [0.0, 1.0]
    z = 1.959964
    phat = k_pos / n
    denom = 1.0 + (z * z) / n
    center = (phat + (z * z) / (2.0 * n)) / denom
    margin = (z / denom) * math.sqrt((phat * (1.0 - phat)) / n + (z * z) / (4.0 * n * n))
    return [round(max(0.0, center - margin), 4), round(min(1.0, center + margin), 4)]


def register_claim_forecast(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    claim_text: str,
    raw_probability: float,
    display_confidence: int = 80,
    claim_uid: str = "",
    falsifying_condition: str = "",
    mode: str = "hybrid",
    source_tier: str = "primary",
    output_profile: str = "decision",
    model_family: str = "inherit",
    sampling_cohort: str = "pre_registered_blind",
    horizon_date: str = "",
    uid: str = "",
) -> Dict[str, Any]:
    """Persist an immutable pre-registered claim forecast with unclamped raw_probability [0, 1]."""
    sid = redact_secrets(session_id or "").strip()
    ctext = redact_secrets(claim_text or "").strip()
    if not sid or not ctext:
        raise ValueError("session_id and claim_text are required for claim_forecast")
    raw_p = round(max(0.0, min(1.0, float(raw_probability))), 4)
    disp_c = _clamp_int(display_confidence, 0, 100, int(round(raw_p * 100)))
    cohort = _norm_enum(sampling_cohort, VALID_FORECAST_COHORTS, "pre_registered_blind")
    f_uid = str(uid or "").strip() or stable_child_uid("FCT", sid, f"{claim_uid}|{ctext[:160]}")
    now = utc_now()
    conn.execute(
        """
        INSERT OR IGNORE INTO claim_forecasts(
            uid, session_id, claim_uid, claim_text, falsifying_condition,
            raw_probability, display_confidence, mode, source_tier, output_profile,
            model_family, sampling_cohort, horizon_date, resolution_state,
            outcome, resolution_source, resolution_notes, brier_component,
            resolved_at, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, '', '', NULL, '', ?, ?)
        """,
        (
            f_uid,
            sid,
            redact_secrets(claim_uid or "").strip()[:64],
            ctext,
            redact_secrets(falsifying_condition or "").strip()[:500],
            raw_p,
            disp_c,
            _norm_enum(mode, VALID_MODES, "hybrid"),
            _norm_enum(source_tier, VALID_SOURCE_TIERS, "primary"),
            _norm_enum(output_profile, VALID_OUTPUT_PROFILES, "decision"),
            redact_secrets(model_family or "inherit").strip()[:64],
            cohort,
            redact_secrets(horizon_date or compute_stale_after(today_iso(), 90)).strip()[:32],
            now,
            now,
        ),
    )
    row = conn.execute("SELECT * FROM claim_forecasts WHERE uid = ?", (f_uid,)).fetchone()
    return dict(row) if row else {"uid": f_uid}


def auto_register_session_forecasts(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    max_per_session: int = 2,
) -> List[Dict[str, Any]]:
    """
    CI-10 prospective auto-registration on completed decision/fact_check/current dossiers:
    deterministically samples <= 2 claims/session (keeping Kish DEFF near 1.0), preferring
    k=1 fragile claims with Minimum Falsifying Observations, freezing unclamped raw_probability.
    """
    s = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not s:
        return []
    profile = str(s["output_profile"] or "decision")
    ttl_days = int(s["ttl_days"] or 90)
    if profile not in ("decision", "fact_check") and ttl_days > 90:
        return []

    existing_cnt = conn.execute(
        "SELECT COUNT(*) FROM claim_forecasts WHERE session_id = ? AND sampling_cohort = 'pre_registered_blind'",
        (session_id,),
    ).fetchone()[0]
    if existing_cnt >= max_per_session:
        return []

    rows = conn.execute(
        "SELECT * FROM claims WHERE session_id = ? AND claim_type != 'analogy' AND verification NOT IN ('refuted', 'unverified')",
        (session_id,),
    ).fetchall()
    if not rows:
        return []

    # Deterministic priority: k=1 with explicit falsifying_condition first, then stable hash tie-breaker
    def _rank_key(r: sqlite3.Row) -> Tuple[int, int, str]:
        has_f = 0 if str(r["falsifying_condition"] or "").strip() else 1
        is_k1 = 0 if int(r["k_origins"] or 0) == 1 else 1
        h = hashlib.sha256(f"{session_id}|{r['uid'] or r['id']}".encode("utf-8")).hexdigest()[:12]
        return (has_f, is_k1, h)

    selected = sorted(rows, key=_rank_key)[: max(0, max_per_session - existing_cnt)]
    created: List[Dict[str, Any]] = []
    for r in selected:
        raw_p = r["raw_probability"] if r["raw_probability"] is not None else round(int(r["confidence"] or 80) / 100.0, 4)
        rec = register_claim_forecast(
            conn,
            session_id=session_id,
            claim_text=str(r["claim_text"]),
            raw_probability=float(raw_p),
            display_confidence=int(r["confidence"] or 80),
            claim_uid=str(r["uid"] or ""),
            falsifying_condition=str(r["falsifying_condition"] or ""),
            mode=str(s["mode"] or "hybrid"),
            source_tier=str(r["source_tier"] or "primary"),
            output_profile=profile,
            model_family=str(s["model_policy"] or "inherit"),
            sampling_cohort="pre_registered_blind",
            horizon_date=str(s["stale_after"] or compute_stale_after(str(s["as_of_date"] or today_iso()), ttl_days)),
        )
        created.append(rec)
    return created


def resolve_claim_forecast(
    conn: sqlite3.Connection,
    *,
    forecast_uid: str = "",
    forecast_id: Optional[int] = None,
    resolution_state: str,
    resolution_source: str = "exogenous_user",
    resolution_notes: str = "",
) -> Dict[str, Any]:
    """Resolve a pre-registered claim forecast using an exogenous outcome and compute exact unclamped Brier."""
    state = _norm_enum(resolution_state, VALID_FORECAST_STATES, "")
    if not state:
        raise ValueError(f"Invalid resolution_state '{resolution_state}'")
    if forecast_uid:
        row = conn.execute("SELECT * FROM claim_forecasts WHERE uid = ?", (forecast_uid.strip(),)).fetchone()
    elif forecast_id is not None:
        row = conn.execute("SELECT * FROM claim_forecasts WHERE id = ?", (int(forecast_id),)).fetchone()
    else:
        raise ValueError("forecast_uid or forecast_id is required")
    if not row:
        raise ValueError(f"Unknown claim_forecast: {forecast_uid or forecast_id}")

    raw_p = max(0.0, min(1.0, float(row["raw_probability"])))
    outcome: Optional[int] = None
    brier: Optional[float] = None
    now = utc_now()
    resolved_at = now
    if state == "resolved_true":
        outcome = 1
        brier = round((raw_p - 1.0) ** 2, 6)
    elif state == "resolved_false":
        outcome = 0
        brier = round((raw_p - 0.0) ** 2, 6)
    elif state == "pending":
        resolved_at = ""

    src_clean = redact_secrets(resolution_source or "exogenous_user").strip()[:80]
    notes_clean = redact_secrets(resolution_notes or "").strip()[:500]
    conn.execute(
        """
        UPDATE claim_forecasts SET
            resolution_state = ?, outcome = ?, resolution_source = ?,
            resolution_notes = ?, brier_component = ?, resolved_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (state, outcome, src_clean, notes_clean, brier, resolved_at, now, int(row["id"])),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM claim_forecasts WHERE id = ?", (int(row["id"]),)).fetchone())


def list_claim_forecasts(
    conn: sqlite3.Connection,
    *,
    session_id: str = "",
    resolution_state: str = "",
    cohort: str = "",
    limit: int = 50,
) -> List[Dict[str, Any]]:
    where: List[str] = []
    params: List[Any] = []
    if session_id:
        where.append("session_id = ?")
        params.append(session_id.strip())
    if resolution_state:
        where.append("resolution_state = ?")
        params.append(resolution_state.strip())
    if cohort:
        where.append("sampling_cohort = ?")
        params.append(cohort.strip())
    w_sql = ("WHERE " + " AND ".join(where)) if where else ""
    rows = conn.execute(
        f"SELECT * FROM claim_forecasts {w_sql} ORDER BY CASE resolution_state WHEN 'pending' THEN 1 ELSE 2 END, updated_at DESC LIMIT ?",
        [*params, max(1, min(200, int(limit)))],
    ).fetchall()
    return [dict(r) for r in rows]


def _murphy_decomposition(probs: Sequence[float], outcomes: Sequence[int]) -> Dict[str, float]:
    """10-bin reliability/resolution/uncertainty decomposition (diagnostic companion to SmoothECE)."""
    n = len(probs)
    if n == 0:
        return {"uncertainty": 0.0, "reliability": 0.0, "resolution": 0.0}
    y_bar = sum(outcomes) / n
    unc = y_bar * (1.0 - y_bar)
    bins: Dict[int, List[Tuple[float, int]]] = {}
    for p, y in zip(probs, outcomes):
        b = min(9, max(0, int(p * 10)))
        bins.setdefault(b, []).append((p, y))
    rel = 0.0
    res = 0.0
    for items in bins.values():
        nb = len(items)
        p_k = sum(x[0] for x in items) / nb
        y_k = sum(x[1] for x in items) / nb
        rel += (nb / n) * ((p_k - y_k) ** 2)
        res += (nb / n) * ((y_k - y_bar) ** 2)
    return {"uncertainty": round(unc, 6), "reliability": round(rel, 6), "resolution": round(res, 6)}


def _session_grouped_cv_gain(
    rows: Sequence[Dict[str, Any]],
    method: str = "shift_1p",
    *,
    folds: int = 5,
    n_boot: int = 400,
    seed: int = 42,
) -> Dict[str, Any]:
    """Session-grouped 5-fold CV + deterministic bootstrap 95% CI on OOS Brier improvement."""
    by_sess: Dict[str, List[Tuple[float, int]]] = {}
    for r in rows:
        sid = str(r["session_id"])
        by_sess.setdefault(sid, []).append((float(r["raw_probability"]), int(r["outcome"])))
    # Session ids are random, so ordering folds by id made the gate's verdict a coin toss on
    # borderline data (it differed between runs and machines). Order by content instead:
    # outcome-stratified folds, with ties only between sessions that hold identical data.
    for pairs in by_sess.values():
        pairs.sort()
    sids = sorted(by_sess, key=lambda s: (sum(y for _, y in by_sess[s]) / len(by_sess[s]), by_sess[s]))
    if len(sids) < folds:
        return {"ok": False, "reason": "insufficient_sessions_for_5fold_cv", "mean_gain": 0.0, "ci_95": [0.0, 0.0]}

    raw_losses: List[float] = []
    cal_losses: List[float] = []
    sess_clusters: List[Tuple[float, int]] = []
    for f_idx in range(folds):
        test_sids = {sids[i] for i in range(len(sids)) if (i % folds) == f_idx}
        train_p: List[float] = []
        train_y: List[int] = []
        test_by_sid: Dict[str, List[Tuple[float, int]]] = {}
        for sid in sids:
            pairs = by_sess[sid]
            if sid in test_sids:
                test_by_sid[sid] = pairs
            else:
                for p, y in pairs:
                    train_p.append(p)
                    train_y.append(y)
        if not train_p or not test_by_sid:
            continue
        if method == "platt_l2":
            a, b = fit_platt_l2(train_p, train_y)
            cal_fn = lambda p, _a=a, _b=b: _sigmoid(_a * _logit(p) + _b)
        else:
            delta = fit_shift_1p_l2(train_p, train_y)
            cal_fn = lambda p, _d=delta: _sigmoid(_logit(p) + _d)
        for sid, pairs in test_by_sid.items():
            c_diff = 0.0
            for p, y in pairs:
                rl = (p - y) ** 2
                cl = (cal_fn(p) - y) ** 2
                raw_losses.append(rl)
                cal_losses.append(cl)
                c_diff += rl - cl
            sess_clusters.append((c_diff, len(pairs)))

    if not raw_losses or not sess_clusters:
        return {"ok": False, "reason": "empty_cv", "mean_gain": 0.0, "ci_95": [0.0, 0.0]}
    n = len(raw_losses)
    mean_gain = sum(c[0] for c in sess_clusters) / n
    # Session-cluster bootstrap (respects intra-session correlation!)
    rng = random.Random(seed)
    n_cl = len(sess_clusters)
    boots: List[float] = []
    for _ in range(n_boot):
        s_diff = 0.0
        s_cnt = 0
        for _ in range(n_cl):
            d_i, k_i = sess_clusters[rng.randrange(n_cl)]
            s_diff += d_i
            s_cnt += k_i
        boots.append(s_diff / max(1, s_cnt))
    boots.sort()
    lo = boots[max(0, int(0.025 * len(boots)))]
    hi = boots[min(len(boots) - 1, int(0.975 * len(boots)))]
    return {
        "ok": True,
        "method": method,
        "raw_cv_brier": round(sum(raw_losses) / n, 6),
        "cal_cv_brier": round(sum(cal_losses) / n, 6),
        "mean_gain": round(mean_gain, 6),
        "ci_95": [round(lo, 6), round(hi, 6)],
        "significant_positive": lo > 0.0,
    }


def compute_calibration_diagnostics(conn: sqlite3.Connection) -> Dict[str, Any]:
    """
    CI-10 Proper Brier / SmoothECE Calibration Diagnostics & Dual-Gated Recalibration Engine.
    Strictly scores ONLY `sampling_cohort='pre_registered_blind'` with exogenous resolution
    (`resolution_source != 'self_graded'`). Stays `diagnostic_only` until ALL gates pass:
      - Kish N_eff >= 50 AND min(n_pos, n_neg) >= 15 (100 / 25 for Platt_L2)
      - Session-grouped 5-fold CV OOS Brier gain lower 95% CI > 0.
    """
    all_rows = [dict(r) for r in conn.execute("SELECT * FROM claim_forecasts").fetchall()]
    pending_cnt = sum(1 for r in all_rows if r["resolution_state"] == "pending")
    attrition_cnt = sum(1 for r in all_rows if r["resolution_state"] == "ambiguous_censored")
    wt_incident_cnt = sum(1 for r in all_rows if r["sampling_cohort"] == "watchtower_incident")

    eligible = [
        r
        for r in all_rows
        if r["sampling_cohort"] == "pre_registered_blind"
        and r["resolution_state"] in ("resolved_true", "resolved_false")
        and r["outcome"] is not None
        and str(r["resolution_source"] or "").lower() != "self_graded"
    ]
    n = len(eligible)
    if n == 0:
        return {
            "status": "diagnostic_only",
            "active_recalibrator": None,
            "n_total_forecasts": len(all_rows),
            "n_resolved": 0,
            "n_pos": 0,
            "n_neg": 0,
            "min_class": 0,
            "pending_count": pending_cnt,
            "attrition_censored": attrition_cnt,
            "watchtower_incident_count": wt_incident_cnt,
            "kish_deff": 1.0,
            "n_eff": 0.0,
            "unclamped_brier": None,
            "climatology_brier": None,
            "brier_skill_score": None,
            "smooth_ece": None,
            "mean_raw_probability": None,
            "empirical_accuracy": None,
            "calibration_offset_pp": None,
            "wilson_ci_95": [0.0, 1.0],
            "murphy": {"uncertainty": 0.0, "reliability": 0.0, "resolution": 0.0},
            "by_mode": {},
            "by_source_tier": {},
            "by_model_family": {},
            "gate_check": {"n_eff_ge_50": False, "min_class_ge_15": False, "cv_gain_positive": False},
        }

    probs = [max(0.0, min(1.0, float(r["raw_probability"]))) for r in eligible]
    outs = [1 if int(r["outcome"]) else 0 for r in eligible]
    n_pos = sum(outs)
    n_neg = n - n_pos
    min_class = min(n_pos, n_neg)
    mean_p = sum(probs) / n
    emp_acc = n_pos / n
    brier = sum((p - y) ** 2 for p, y in zip(probs, outs)) / n
    clim = emp_acc * (1.0 - emp_acc)
    bss = (1.0 - (brier / clim)) if clim > 1e-9 else None
    smooth_ece = compute_smooth_ece(probs, outs)
    murphy = _murphy_decomposition(probs, outs)

    # Kish effective sample size under session clustering
    sess_counts: Dict[str, int] = {}
    for r in eligible:
        sid = str(r["session_id"])
        sess_counts[sid] = sess_counts.get(sid, 0) + 1
    sum_m = sum(sess_counts.values())
    sum_m2 = sum(m * m for m in sess_counts.values())
    kish_n_eff = (sum_m * sum_m) / sum_m2 if sum_m2 > 0 else float(n)
    kish_deff = (sum_m / kish_n_eff) if kish_n_eff > 0 else 1.0

    def _group_breakdown(key_name: str) -> Dict[str, Dict[str, Any]]:
        buckets: Dict[str, List[Tuple[float, int]]] = {}
        for r in eligible:
            k = str(r.get(key_name) or "unknown")
            buckets.setdefault(k, []).append((float(r["raw_probability"]), int(r["outcome"])))
        out_b: Dict[str, Dict[str, Any]] = {}
        for k, pairs in sorted(buckets.items()):
            bp = [x[0] for x in pairs]
            by = [x[1] for x in pairs]
            nb = len(pairs)
            out_b[k] = {
                "n": nb,
                "brier": round(sum((p - y) ** 2 for p, y in pairs) / nb, 4),
                "smooth_ece": round(compute_smooth_ece(bp, by), 4),
                "mean_prob": round(sum(bp) / nb, 4),
                "accuracy": round(sum(by) / nb, 4),
            }
        return out_b

    # Dual activation gate evaluation (Shift_1P and Platt_L2)
    shift_cv = _session_grouped_cv_gain(eligible, method="shift_1p") if n >= 15 else {"ok": False, "significant_positive": False, "mean_gain": 0.0, "ci_95": [0.0, 0.0]}
    platt_cv = _session_grouped_cv_gain(eligible, method="platt_l2") if n >= 30 else {"ok": False, "significant_positive": False, "mean_gain": 0.0, "ci_95": [0.0, 0.0]}

    gate_n_eff = kish_n_eff >= 50.0
    gate_min_cls = min_class >= 15
    gate_shift_ok = gate_n_eff and gate_min_cls and bool(shift_cv.get("significant_positive"))
    gate_platt_ok = (kish_n_eff >= 100.0) and (min_class >= 25) and bool(platt_cv.get("significant_positive"))

    active_recal: Optional[Dict[str, Any]] = None
    status = "diagnostic_only"
    if gate_platt_ok and (not gate_shift_ok or float(platt_cv.get("mean_gain") or 0.0) > float(shift_cv.get("mean_gain") or 0.0)):
        a, b = fit_platt_l2(probs, outs)
        status = "active"
        active_recal = {"method": "Platt_L2", "a": a, "b": b, "cv_gain": platt_cv["mean_gain"], "cv_ci_95": platt_cv["ci_95"]}
    elif gate_shift_ok:
        delta = fit_shift_1p_l2(probs, outs)
        status = "active"
        active_recal = {"method": "Shift_1P", "delta": delta, "cv_gain": shift_cv["mean_gain"], "cv_ci_95": shift_cv["ci_95"]}

    return {
        "status": status,
        "active_recalibrator": active_recal,
        "n_total_forecasts": len(all_rows),
        "n_resolved": n,
        "n_pos": n_pos,
        "n_neg": n_neg,
        "min_class": min_class,
        "pending_count": pending_cnt,
        "attrition_censored": attrition_cnt,
        "watchtower_incident_count": wt_incident_cnt,
        "kish_deff": round(kish_deff, 3),
        "n_eff": round(kish_n_eff, 2),
        "unclamped_brier": round(brier, 5),
        "climatology_brier": round(clim, 5),
        "brier_skill_score": round(bss, 5) if bss is not None else None,
        "smooth_ece": round(smooth_ece, 5),
        "mean_raw_probability": round(mean_p, 4),
        "empirical_accuracy": round(emp_acc, 4),
        "calibration_offset_pp": round((mean_p - emp_acc) * 100.0, 2),
        "wilson_ci_95": _wilson_ci_95(n_pos, n),
        "murphy": murphy,
        "by_mode": _group_breakdown("mode"),
        "by_source_tier": _group_breakdown("source_tier"),
        "by_model_family": _group_breakdown("model_family"),
        "cv_shift_1p": shift_cv,
        "cv_platt_l2": platt_cv,
        "gate_check": {
            "n_eff_ge_50": gate_n_eff,
            "min_class_ge_15": gate_min_cls,
            "cv_gain_positive": bool(shift_cv.get("significant_positive") or platt_cv.get("significant_positive")),
        },
    }


def calibration_auditor_prompt_block(conn: sqlite3.Connection, *, mode: str = "") -> str:
    """
    Build a concise, anti-Goodhart calibration context block for Barrier 4 Auditor prompt.
    Injected read-only once >= 10 exogenous pre-registered forecasts exist; never instructs
    clamping raw_probability or hedging toward 50%.
    """
    cal = compute_calibration_diagnostics(conn)
    if int(cal.get("n_resolved") or 0) < 10:
        return ""
    offset = cal.get("calibration_offset_pp")
    mode_line = ""
    if mode and isinstance(cal.get("by_mode"), dict) and mode in cal["by_mode"]:
        bm = cal["by_mode"][mode]
        mode_line = f" | Mode `{mode}`: Brier={bm['brier']}, SmoothECE={bm['smooth_ece']} (n={bm['n']})"
    gate_lbl = (
        f"ACTIVE ({cal['active_recalibrator']['method']})"
        if cal.get("status") == "active" and cal.get("active_recalibrator")
        else "DIAGNOSTIC_ONLY (dual CV gate not yet met — do NOT force blanket confidence shifts)"
    )
    return (
        f"\n## Historical Pre-Registered Calibration Context (CI-10 · {gate_lbl})\n"
        f"- Exogenous blind cohort: n={cal['n_resolved']} (N_eff={cal['n_eff']}, min_class={cal['min_class']}), "
        f"Unclamped Brier={cal['unclamped_brier']}, SmoothECE={cal['smooth_ece']}, "
        f"mean_prob={round(float(cal['mean_raw_probability']) * 100, 1)}% vs accuracy={round(float(cal['empirical_accuracy']) * 100, 1)}% "
        f"(offset={offset:+.1f} pp){mode_line}.\n"
        "- Anti-Goodhart rule: emit honest unclamped claim probabilities (`0–100`) reflecting true epistemic likelihood; "
        "NEVER artificially hedge well-supported claims toward 50% just to lower Brier."
    )


# ---------------------------------------------------------------------------
# CI-11: Side-by-Side Delta-Refresh Version Diff Engine
# ---------------------------------------------------------------------------


def diff_sessions(conn: sqlite3.Connection, base_session_id: str, target_session_id: str) -> Dict[str, Any]:
    """Compute a structured side-by-side diff between two dossiers (e.g. baseline vs `--refresh`)."""
    b_base = get_session_bundle(conn, base_session_id)
    b_new = get_session_bundle(conn, target_session_id)
    sb, sn = b_base["session"], b_new["session"]

    def _skey(src: Dict[str, Any]) -> str:
        u = str(src.get("url") or "").strip()
        return canonicalize_url(u, strip_line_fragment=True) if u else str(src.get("title") or "").strip().lower()[:100]

    base_smap = {_skey(s): s for s in b_base["sources"]}
    new_smap = {_skey(s): s for s in b_new["sources"]}
    added_sources = [s for k, s in new_smap.items() if k not in base_smap]
    removed_sources = [s for k, s in base_smap.items() if k not in new_smap]
    newly_retracted = [
        s for k, s in new_smap.items() if s.get("retracted") and (k not in base_smap or not base_smap[k].get("retracted"))
    ]

    def _ckey(cl: Dict[str, Any]) -> str:
        norm_c = re.sub(r"\s+", " ", str(cl.get("claim_text") or "").strip().lower())
        return hashlib.sha256(norm_c.encode("utf-8")).hexdigest()

    base_cmap = {_ckey(c): c for c in b_base["claims"]}
    new_cmap = {_ckey(c): c for c in b_new["claims"]}
    added_claims = [c for k, c in new_cmap.items() if k not in base_cmap]
    removed_claims = [c for k, c in base_cmap.items() if k not in new_cmap]
    shifted_claims: List[Dict[str, Any]] = []
    for k, nc in new_cmap.items():
        if k in base_cmap:
            bc = base_cmap[k]
            if bc.get("verification") != nc.get("verification") or abs(int(bc.get("confidence") or 0) - int(nc.get("confidence") or 0)) >= 5:
                shifted_claims.append(
                    {
                        "claim_text": nc["claim_text"],
                        "old_verification": bc.get("verification"),
                        "new_verification": nc.get("verification"),
                        "old_confidence": int(bc.get("confidence") or 0),
                        "new_confidence": int(nc.get("confidence") or 0),
                        "confidence_delta": int(nc.get("confidence") or 0) - int(bc.get("confidence") or 0),
                    }
                )

    base_open_gaps = {str(g.get("question") or "").strip().lower(): g for g in b_base["gaps"] if g.get("status") == "open"}
    new_all_gaps = {str(g.get("question") or "").strip().lower(): g for g in b_new["gaps"]}
    new_open_gaps = {k: g for k, g in new_all_gaps.items() if g.get("status") == "open"}
    deferred_gaps = [g for k, g in base_open_gaps.items() if k in new_all_gaps and new_all_gaps[k].get("status") == "deferred"]
    resolved_gaps = [
        g
        for k, g in base_open_gaps.items()
        if k not in new_open_gaps and not (k in new_all_gaps and new_all_gaps[k].get("status") == "deferred")
    ]
    new_gaps = [g for k, g in new_open_gaps.items() if k not in base_open_gaps]

    return {
        "base_session": {
            "id": sb["id"],
            "title": sb["title"],
            "as_of_date": sb["as_of_date"],
            "evidence_grade": sb["evidence_grade"],
            "confidence": sb["confidence"],
            "primary_source_ratio": sb["primary_source_ratio"],
        },
        "target_session": {
            "id": sn["id"],
            "title": sn["title"],
            "as_of_date": sn["as_of_date"],
            "evidence_grade": sn["evidence_grade"],
            "confidence": sn["confidence"],
            "primary_source_ratio": sn["primary_source_ratio"],
        },
        "deltas": {
            "grade_change": f"{sb['evidence_grade'] or '—'} -> {sn['evidence_grade'] or '—'}",
            "confidence_delta": int(sn["confidence"] or 0) - int(sb["confidence"] or 0),
            "primary_ratio_delta": int(sn["primary_source_ratio"] or 0) - int(sb["primary_source_ratio"] or 0),
            "added_sources_count": len(added_sources),
            "removed_sources_count": len(removed_sources),
            "newly_retracted_count": len(newly_retracted),
            "added_claims_count": len(added_claims),
            "removed_claims_count": len(removed_claims),
            "shifted_claims_count": len(shifted_claims),
            "resolved_gaps_count": len(resolved_gaps),
            "deferred_gaps_count": len(deferred_gaps),
            "new_gaps_count": len(new_gaps),
        },
        "added_sources": added_sources[:30],
        "removed_sources": removed_sources[:30],
        "newly_retracted_sources": newly_retracted[:20],
        "added_claims": added_claims[:30],
        "removed_claims": removed_claims[:30],
        "shifted_claims": shifted_claims[:30],
        "resolved_gaps": resolved_gaps[:20],
        "deferred_gaps": deferred_gaps[:20],
        "new_gaps": new_gaps[:20],
    }


# ---------------------------------------------------------------------------
# CI-14: Zero-Token Epistemic Watchtower Alerts & Host-Local Cursors
# ---------------------------------------------------------------------------


def upsert_watchtower_alert(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    lane: str,
    alert_kind: str,
    identifier: str,
    title: str,
    detail: str = "",
    source_url: str = "",
    severity: str = "high",
    status: str = "open",
    uid: str = "",
    commit: bool = True,
) -> Tuple[Dict[str, Any], bool]:
    """
    Idempotently record a Watchtower alert using a deterministic UID.
    HARD INVARIANT: NEVER touches `sessions.updated_at` (zero cross-host LWW ping-pong!).
    Returns `(alert_dict, is_newly_created)`.
    """
    sid = redact_secrets(session_id or "").strip()
    if not sid:
        raise ValueError("session_id is required for watchtower_alert")
    a_uid = str(uid or "").strip() or stable_child_uid("WTA", sid, f"{lane}|{alert_kind}|{identifier}")
    existing = conn.execute("SELECT * FROM watchtower_alerts WHERE uid = ?", (a_uid,)).fetchone()
    now = utc_now()
    sev = _norm_enum(severity, VALID_SEVERITIES, "high")
    st = _norm_enum(status, VALID_ALERT_STATUSES, "open")
    if existing:
        # Preserve acked/resolved status on repeated sweeps unless caller explicitly sets higher status
        return dict(existing), False
    conn.execute(
        """
        INSERT INTO watchtower_alerts(
            uid, session_id, lane, alert_kind, severity, identifier,
            title, detail, source_url, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            a_uid,
            sid,
            redact_secrets(lane).strip()[:48],
            redact_secrets(alert_kind).strip()[:64],
            sev,
            redact_secrets(identifier).strip()[:200],
            redact_secrets(title).strip()[:240],
            redact_secrets(detail).strip()[:800],
            redact_secrets(source_url).strip()[:400],
            st,
            now,
            now,
        ),
    )
    if commit:
        conn.commit()
    return dict(conn.execute("SELECT * FROM watchtower_alerts WHERE uid = ?", (a_uid,)).fetchone()), True


def list_watchtower_alerts(
    conn: sqlite3.Connection,
    *,
    session_id: str = "",
    status: str = "",
    limit: int = 50,
) -> List[Dict[str, Any]]:
    where: List[str] = []
    params: List[Any] = []
    if session_id:
        where.append("w.session_id = ?")
        params.append(session_id.strip())
    if status:
        where.append("w.status = ?")
        params.append(status.strip())
    w_sql = ("WHERE " + " AND ".join(where)) if where else ""
    rows = conn.execute(
        f"""
        SELECT w.*, s.title AS session_title, s.evidence_grade
        FROM watchtower_alerts w
        LEFT JOIN sessions s ON s.id = w.session_id
        {w_sql}
        ORDER BY CASE w.status WHEN 'open' THEN 1 WHEN 'acked' THEN 2 ELSE 3 END,
                 CASE w.severity WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END,
                 w.updated_at DESC
        LIMIT ?
        """,
        [*params, max(1, min(200, int(limit)))],
    ).fetchall()
    return [dict(r) for r in rows]


def ack_watchtower_alert(
    conn: sqlite3.Connection,
    *,
    alert_uid: str = "",
    alert_id: Optional[int] = None,
    status: str = "acked",
) -> Dict[str, Any]:
    """Update Watchtower alert status without touching `sessions.updated_at`."""
    st = _norm_enum(status, VALID_ALERT_STATUSES, "acked")
    now = utc_now()
    if alert_uid:
        cur = conn.execute("UPDATE watchtower_alerts SET status = ?, updated_at = ? WHERE uid = ?", (st, now, alert_uid.strip()))
        row = conn.execute("SELECT * FROM watchtower_alerts WHERE uid = ?", (alert_uid.strip(),)).fetchone()
    elif alert_id is not None:
        cur = conn.execute("UPDATE watchtower_alerts SET status = ?, updated_at = ? WHERE id = ?", (st, now, int(alert_id)))
        row = conn.execute("SELECT * FROM watchtower_alerts WHERE id = ?", (int(alert_id),)).fetchone()
    else:
        raise ValueError("alert_uid or alert_id is required")
    if cur.rowcount == 0 or not row:
        raise ValueError(f"Unknown watchtower_alert: {alert_uid or alert_id}")
    conn.commit()
    return dict(row)


def update_watchtower_cursor(
    conn: sqlite3.Connection,
    lane: str,
    *,
    cursor_value: str = "",
    duration_ms: float = 0.0,
    checked_count: int = 0,
    alerts_found: int = 0,
) -> None:
    """Persist strictly host-local Watchtower sweep cursor (never exported to CRDT peers)."""
    conn.execute(
        """
        INSERT INTO watchtower_cursors(lane, cursor_value, last_run_utc, last_duration_ms, checked_count, alerts_found)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(lane) DO UPDATE SET
            cursor_value = CASE WHEN excluded.cursor_value != '' THEN excluded.cursor_value ELSE watchtower_cursors.cursor_value END,
            last_run_utc = excluded.last_run_utc,
            last_duration_ms = excluded.last_duration_ms,
            checked_count = excluded.checked_count,
            alerts_found = excluded.alerts_found
        """,
        (lane.strip(), str(cursor_value or ""), utc_now(), round(float(duration_ms), 2), int(checked_count), int(alerts_found)),
    )
    conn.commit()


def list_watchtower_cursors(conn: sqlite3.Connection) -> Dict[str, Dict[str, Any]]:
    return {
        str(r["lane"]): dict(r)
        for r in conn.execute("SELECT * FROM watchtower_cursors ORDER BY lane ASC").fetchall()
    }


# ---------------------------------------------------------------------------
# Schema v3 LWW CRDT Snapshot Export & Merge (Cross-Host Peer Ledger Sync)
# ---------------------------------------------------------------------------


def export_sync_snapshot(conn: sqlite3.Connection, *, since_utc: str = "") -> Dict[str, Any]:
    """
    Export lossless Schema v3 JSON snapshot for Peer Mesh ledger sync (never bloats cortex.db).
    Includes deterministic-UID `claim_forecasts` and `watchtower_alerts`; keeps `watchtower_cursors`
    strictly host-local!
    """
    where = "WHERE updated_at >= ?" if since_utc else ""
    params = (since_utc,) if since_utc else ()
    sessions = [dict(r) for r in conn.execute(f"SELECT * FROM sessions {where} ORDER BY updated_at ASC", params).fetchall()]
    bundles = []
    for s in sessions:
        sid = s["id"]
        bundles.append(
            {
                "session": s,
                "tracks": [dict(r) for r in conn.execute("SELECT * FROM tracks WHERE session_id = ?", (sid,)).fetchall()],
                "sources": [dict(r) for r in conn.execute("SELECT * FROM sources WHERE session_id = ?", (sid,)).fetchall()],
                "claims": [dict(r) for r in conn.execute("SELECT * FROM claims WHERE session_id = ?", (sid,)).fetchall()],
                "conflicts": [dict(r) for r in conn.execute("SELECT * FROM conflicts WHERE session_id = ?", (sid,)).fetchall()],
                "gaps": [dict(r) for r in conn.execute("SELECT * FROM gaps WHERE session_id = ?", (sid,)).fetchall()],
            }
        )
    forecasts = [dict(r) for r in conn.execute(f"SELECT * FROM claim_forecasts {where} ORDER BY updated_at ASC", params).fetchall()]
    wt_alerts = [dict(r) for r in conn.execute(f"SELECT * FROM watchtower_alerts {where} ORDER BY updated_at ASC", params).fetchall()]
    return {
        "schema_version": SCHEMA_VERSION,
        "host": current_host(),
        "exported_utc": utc_now(),
        "session_count": len(bundles),
        "bundles": bundles,
        "claim_forecasts": forecasts,
        "watchtower_alerts": wt_alerts,
    }


def _merge_peer_bundle(
    conn: sqlite3.Connection, sid: str, s: Dict[str, Any], item: Dict[str, Any], db_path: Optional[Path]
) -> Optional[bool]:
    """Write one newer peer dossier into the open transaction. None when the local copy is as new or newer."""
    existing = conn.execute(
        "SELECT updated_at, artifact_path, repo_doc_path FROM sessions WHERE id = ?",
        (sid,),
    ).fetchone()
    if existing and str(existing["updated_at"]) >= str(s.get("updated_at") or ""):
        return None

    # Preserve valid local host paths so cross-OS sync never overwrites a working local path
    keep_local_ap = ""
    if existing and existing["artifact_path"]:
        sp = safe_artifact_path(existing["artifact_path"], db_path=db_path)
        if sp is not None and sp.is_file():
            keep_local_ap = str(existing["artifact_path"])
    keep_local_rdp = ""
    if existing and existing["repo_doc_path"]:
        sp = safe_artifact_path(existing["repo_doc_path"], db_path=db_path)
        if sp is not None and sp.is_file():
            keep_local_rdp = str(existing["repo_doc_path"])

    upsert_session(
        conn,
        session_id=sid,
        title=s.get("title"),
        question=s.get("question"),
        workspace=s.get("workspace"),
        tier=s.get("tier"),
        mode=s.get("mode"),
        engine=s.get("engine"),
        phase=s.get("phase"),
        status=s.get("status"),
        model_policy=s.get("model_policy"),
        as_of_date=s.get("as_of_date"),
        conversation_id=s.get("conversation_id"),
        tags=s.get("tags"),
        notes=s.get("notes"),
        output_profile=s.get("output_profile"),
        ttl_days=s.get("ttl_days"),
        parent_session_id=s.get("parent_session_id"),
        hypotheses=_safe_json_obj(s.get("hypotheses_json"), []),
        kg_candidates=_safe_json_obj(s.get("kg_candidates_json"), []),
        audit_metrics=_safe_json_obj(s.get("audit_metrics_json"), {}),
        sources=item.get("sources"),
        conflicts=item.get("conflicts"),
        gaps=item.get("gaps"),
        replace_sources=True,
        replace_conflicts=True,
        replace_gaps=True,
        finalize=False,
    )
    # Replace tracks and replay peer claims verbatim (preserving historical grades/rows prospectively)
    conn.execute("DELETE FROM tracks WHERE session_id = ?", (sid,))
    if item.get("tracks"):
        _upsert_tracks(conn, sid, item.get("tracks") or [], reconcile_terminal=False)
    _upsert_claims(conn, sid, item.get("claims") or [], replace=True, enforce_claim_invariants=False)

    eff_ap = keep_local_ap or redact_secrets(s.get("artifact_path") or "")
    eff_rdp = keep_local_rdp or redact_secrets(s.get("repo_doc_path") or "")
    eff_stale = str(s.get("stale_after") or "") or compute_stale_after(
        str(s.get("as_of_date") or today_iso()), _clamp_int(s.get("ttl_days"), 1, 3650, 90)
    )
    # Preserve peer's exact recorded grade/summary/timestamps without mutating historical values
    conn.execute(
        """
        UPDATE sessions SET
            executive_summary = ?, evidence_grade = ?, confidence = ?, primary_source_ratio = ?,
            artifact_path = ?, repo_doc_path = ?, artifact_mirror_rel = ?, artifact_sha256 = ?,
            cortex_logged = ?, cortex_memory_id = ?, cortex_memory_uuid = ?,
            council_session_id = ?, origin_host = ?, ttl_days = ?, stale_after = ?,
            parent_session_id = ?, created_at = COALESCE(NULLIF(?, ''), created_at), updated_at = ?
        WHERE id = ?
        """,
        (
            redact_secrets(s.get("executive_summary") or ""),
            _norm_enum(s.get("evidence_grade"), VALID_GRADES, ""),
            _clamp_int(s.get("confidence"), 0, 100, 0),
            _clamp_int(s.get("primary_source_ratio"), 0, 100, 0),
            eff_ap,
            eff_rdp,
            redact_secrets(s.get("artifact_mirror_rel") or ""),
            redact_secrets(s.get("artifact_sha256") or ""),
            1 if s.get("cortex_logged") else 0,
            s.get("cortex_memory_id"),
            redact_secrets(s.get("cortex_memory_uuid") or ""),
            redact_secrets(s.get("council_session_id") or ""),
            redact_secrets(s.get("origin_host") or ""),
            _clamp_int(s.get("ttl_days"), 1, 3650, 90),
            eff_stale,
            redact_secrets(s.get("parent_session_id") or ""),
            str(s.get("created_at") or ""),
            str(s.get("updated_at") or utc_now()),
            sid,
        ),
    )
    _rebuild_fts_for_session(conn, sid, is_new=existing is None)
    return True


def merge_sync_snapshot(
    conn: sqlite3.Connection,
    snapshot: Dict[str, Any],
    *,
    heal_paths: bool = True,
    db_path: Optional[Path] = None,
) -> Dict[str, int]:
    """
    Merge a peer Schema v2/v3 snapshot via deterministic ping-pong-free LWW-by-updated_at.
    Merges `claim_forecasts` and `watchtower_alerts` by deterministic `uid` WITHOUT mutating
    `sessions.updated_at` (zero LWW ping-pong!).
    """
    imported = 0
    skipped = 0
    healed = 0
    forecasts_imported = 0
    alerts_imported = 0
    failed = 0
    for item in snapshot.get("bundles") or []:
        s = item.get("session") if isinstance(item, dict) else None
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "").strip()
        if not sid:
            continue
        # One transaction per dossier: nobody ever sees or syncs a half-written one, and a bad one cannot block the rest.
        try:
            if _merge_peer_bundle(conn, sid, s, item, db_path) is None:
                skipped += 1
                continue
            conn.commit()
        except (TypeError, ValueError, AttributeError, sqlite3.IntegrityError, sqlite3.ProgrammingError, sqlite3.InterfaceError):
            conn.rollback()
            failed += 1
            continue
        if heal_paths:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
            if row:
                res = resolve_and_heal_artifact_path(conn, dict(row), db_path=db_path, persist_heal=True)
                if res.get("exists") and res.get("rung") != "direct":
                    healed += 1
        imported += 1

    # Schema v3 deterministic-UID monotonic CRDT merge for claim_forecasts (never bumps sessions.updated_at)
    _fc_rank = {"pending": 0, "ambiguous_censored": 1, "resolved_false": 2, "resolved_true": 2}
    for fc in snapshot.get("claim_forecasts") or []:
        if not isinstance(fc, dict):
            continue
        f_uid = str(fc.get("uid") or "").strip()
        f_sid = str(fc.get("session_id") or "").strip()
        if not f_uid or not f_sid:
            continue
        if not conn.execute("SELECT 1 FROM sessions WHERE id = ?", (f_sid,)).fetchone():
            continue
        in_state = _norm_enum(fc.get("resolution_state"), VALID_FORECAST_STATES, "pending")
        ex_f = conn.execute("SELECT resolution_state, updated_at FROM claim_forecasts WHERE uid = ?", (f_uid,)).fetchone()
        if ex_f:
            loc_r = _fc_rank.get(str(ex_f["resolution_state"] or "pending"), 0)
            in_r = _fc_rank.get(in_state, 0)
            if loc_r > in_r:
                continue
            if loc_r == in_r and str(ex_f["updated_at"]) >= str(fc.get("updated_at") or ""):
                continue
        raw_p_val = fc.get("raw_probability")
        raw_p_clamped = max(0.0, min(1.0, float(raw_p_val))) if raw_p_val is not None else 0.5
        conn.execute(
            """
            INSERT INTO claim_forecasts(
                uid, session_id, claim_uid, claim_text, falsifying_condition,
                raw_probability, display_confidence, mode, source_tier, output_profile,
                model_family, sampling_cohort, horizon_date, resolution_state,
                outcome, resolution_source, resolution_notes, brier_component,
                resolved_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(uid) DO UPDATE SET
                resolution_state = excluded.resolution_state,
                outcome = excluded.outcome,
                resolution_source = excluded.resolution_source,
                resolution_notes = excluded.resolution_notes,
                brier_component = excluded.brier_component,
                resolved_at = excluded.resolved_at,
                updated_at = excluded.updated_at
            """,
            (
                f_uid,
                f_sid,
                redact_secrets(fc.get("claim_uid") or ""),
                redact_secrets(fc.get("claim_text") or ""),
                redact_secrets(fc.get("falsifying_condition") or ""),
                raw_p_clamped,
                _clamp_int(fc.get("display_confidence"), 0, 100, 80),
                _norm_enum(fc.get("mode"), VALID_MODES, "hybrid"),
                _norm_enum(fc.get("source_tier"), VALID_SOURCE_TIERS, "primary"),
                _norm_enum(fc.get("output_profile"), VALID_OUTPUT_PROFILES, "decision"),
                redact_secrets(fc.get("model_family") or "inherit"),
                _norm_enum(fc.get("sampling_cohort"), VALID_FORECAST_COHORTS, "pre_registered_blind"),
                redact_secrets(fc.get("horizon_date") or ""),
                in_state,
                fc.get("outcome"),
                redact_secrets(fc.get("resolution_source") or ""),
                redact_secrets(fc.get("resolution_notes") or ""),
                fc.get("brier_component"),
                str(fc.get("resolved_at") or ""),
                str(fc.get("created_at") or utc_now()),
                str(fc.get("updated_at") or utc_now()),
            ),
        )
        forecasts_imported += 1

    # Schema v3 deterministic-UID monotonic CRDT merge for watchtower_alerts (never bumps sessions.updated_at)
    _al_rank = {"open": 0, "acked": 1, "resolved": 2}
    for al in snapshot.get("watchtower_alerts") or []:
        if not isinstance(al, dict):
            continue
        a_uid = str(al.get("uid") or "").strip()
        a_sid = str(al.get("session_id") or "").strip()
        if not a_uid or not a_sid:
            continue
        if not conn.execute("SELECT 1 FROM sessions WHERE id = ?", (a_sid,)).fetchone():
            continue
        in_al_st = _norm_enum(al.get("status"), VALID_ALERT_STATUSES, "open")
        ex_a = conn.execute("SELECT status, updated_at FROM watchtower_alerts WHERE uid = ?", (a_uid,)).fetchone()
        if ex_a:
            loc_r = _al_rank.get(str(ex_a["status"] or "open"), 0)
            in_r = _al_rank.get(in_al_st, 0)
            if loc_r > in_r:
                continue
            if loc_r == in_r and str(ex_a["updated_at"]) >= str(al.get("updated_at") or ""):
                continue
        conn.execute(
            """
            INSERT INTO watchtower_alerts(
                uid, session_id, lane, alert_kind, severity, identifier,
                title, detail, source_url, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(uid) DO UPDATE SET
                status = excluded.status,
                detail = excluded.detail,
                updated_at = excluded.updated_at
            """,
            (
                a_uid,
                a_sid,
                redact_secrets(al.get("lane") or ""),
                redact_secrets(al.get("alert_kind") or ""),
                _norm_enum(al.get("severity"), VALID_SEVERITIES, "high"),
                redact_secrets(al.get("identifier") or ""),
                redact_secrets(al.get("title") or ""),
                redact_secrets(al.get("detail") or ""),
                redact_secrets(al.get("source_url") or ""),
                in_al_st,
                str(al.get("created_at") or utc_now()),
                str(al.get("updated_at") or utc_now()),
            ),
        )
        alerts_imported += 1

    if forecasts_imported > 0 or alerts_imported > 0:
        conn.commit()
    if imported > 0 or forecasts_imported > 0 or alerts_imported > 0:
        try:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.OperationalError:
            pass
    return {
        "imported": imported,
        "skipped": skipped,
        "healed": healed,
        "failed": failed,
        "forecasts_imported": forecasts_imported,
        "alerts_imported": alerts_imported,
    }


# ---------------------------------------------------------------------------
# Bundle Read, Query, and Aggregate Analytics
# ---------------------------------------------------------------------------


def get_session_bundle(conn: sqlite3.Connection, session_id: str) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not row:
        raise ValueError(f"Unknown deep-research session: {session_id}")
    sess = dict(row)
    sess["cortex_logged"] = bool(sess["cortex_logged"])
    sess["hypotheses"] = _safe_json_obj(sess.pop("hypotheses_json", "[]"), [])
    sess["kg_candidates"] = _safe_json_obj(sess.pop("kg_candidates_json", "[]"), [])
    sess["audit_metrics"] = _safe_json_obj(sess.pop("audit_metrics_json", "{}"), {})
    today = today_iso()
    stale_after = str(sess.get("stale_after") or "").strip()
    sess["is_stale"] = bool(
        sess.get("status") == "completed" and stale_after and stale_after < today
    )

    tracks_raw = conn.execute(
        "SELECT * FROM tracks WHERE session_id = ? ORDER BY id ASC",
        (session_id,),
    ).fetchall()
    tracks: List[Dict[str, Any]] = []
    for r in tracks_raw:
        td = dict(r)
        rm = ROLE_MAP.get(td["role_kind"], ROLE_MAP["scout"])
        td["color"] = rm["color"]
        td["short"] = rm["short"]
        td["gaps"] = _safe_json_list(td.pop("gaps_json", "[]"))
        tracks.append(td)

    sources = [
        {
            **{k: r[k] for k in r.keys() if k != "referenced_works_json"},
            "retracted": bool(r["retracted"]),
            "referenced_works": _safe_json_list(r["referenced_works_json"]),
        }
        for r in conn.execute(
            "SELECT * FROM sources WHERE session_id = ? ORDER BY CASE source_tier WHEN 'primary' THEN 1 WHEN 'academic' THEN 2 WHEN 'local_code' THEN 3 WHEN 'internal_cortex' THEN 4 WHEN 'secondary' THEN 5 ELSE 6 END, id ASC",
            (session_id,),
        ).fetchall()
    ]

    claims_raw = conn.execute(
        "SELECT * FROM claims WHERE session_id = ? ORDER BY CASE verification WHEN 'contested' THEN 1 WHEN 'refuted' THEN 2 WHEN 'verified' THEN 3 WHEN 'corroborated' THEN 4 WHEN 'single_source' THEN 5 ELSE 6 END, confidence DESC, id ASC",
        (session_id,),
    ).fetchall()
    claims: List[Dict[str, Any]] = []
    for r in claims_raw:
        cd = dict(r)
        cd["source_urls"] = _safe_json_list(cd.pop("source_urls_json", "[]"))
        cd["hypothesis_ids"] = _safe_json_list(cd.pop("hypothesis_ids_json", "[]"))
        cd["laundering_flag"] = bool(cd["laundering_flag"])
        cd["cross_model_split"] = bool(cd.get("cross_model_split"))
        cd["hedge_warning"] = bool(cd.get("hedge_warning"))
        claims.append(cd)

    conflicts = [
        {**dict(r), "resolved": bool(r["resolved"])}
        for r in conn.execute(
            "SELECT * FROM conflicts WHERE session_id = ? ORDER BY resolved ASC, id ASC",
            (session_id,),
        ).fetchall()
    ]
    gaps = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM gaps WHERE session_id = ? ORDER BY CASE status WHEN 'open' THEN 1 WHEN 'deferred' THEN 2 ELSE 3 END, CASE impact WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, id ASC",
            (session_id,),
        ).fetchall()
    ]
    forecasts = list_claim_forecasts(conn, session_id=session_id, limit=20)
    wt_alerts = list_watchtower_alerts(conn, session_id=session_id, limit=20)

    primary_src_count = sum(
        1
        for s in sources
        if (s["source_tier"] in PRIMARY_EQUIV_TIERS and s["fetch_method"] != "search_snippet" and not s["retracted"])
    )
    snippet_only_count = sum(1 for s in sources if s["fetch_method"] == "search_snippet")
    retracted_count = sum(1 for s in sources if s["retracted"])
    verified_claims = sum(
        1 for c in claims if c.get("claim_type") != "analogy" and c["verification"] in ("verified", "corroborated")
    )
    contested_claims = sum(1 for c in claims if c["verification"] == "contested")
    refuted_claims = sum(1 for c in claims if c["verification"] == "refuted")
    unverified_claims = sum(1 for c in claims if c["verification"] in ("unverified", "single_source"))
    laundering_flags = sum(1 for c in claims if c["laundering_flag"])
    cross_model_splits = sum(1 for c in claims if c["cross_model_split"])
    quote_drift_catches = sum(1 for c in claims if c.get("quote_drift_status") in ("quote_drift", "fabricated"))
    hedge_warnings = sum(1 for c in claims if c.get("hedge_warning"))
    analogy_claims = sum(1 for c in claims if c.get("claim_type") == "analogy")
    k1_fragile_claims = sum(
        1 for c in claims if c.get("claim_type") != "analogy" and c.get("k_origins", 0) == 1 and c["verification"] in ("verified", "single_source")
    )
    mean_claim_conf = int(round(sum(c["confidence"] for c in claims) / len(claims))) if claims else sess["confidence"]

    telemetry = {
        "track_count": len(tracks),
        "tracks_done": sum(1 for t in tracks if t["status"] == "done"),
        "tracks_running": sum(1 for t in tracks if t["status"] == "running"),
        "source_count": len(sources),
        "primary_source_count": primary_src_count,
        "snippet_only_count": snippet_only_count,
        "retracted_source_count": retracted_count,
        "primary_ratio_pct": sess["primary_source_ratio"],
        "claim_count": len(claims),
        "verified_claims": verified_claims,
        "contested_claims": contested_claims,
        "refuted_claims": refuted_claims,
        "unverified_claims": unverified_claims,
        "laundering_flags": laundering_flags,
        "cross_model_splits": cross_model_splits,
        "quote_drift_catches": quote_drift_catches,
        "hedge_warnings": hedge_warnings,
        "analogy_claims": analogy_claims,
        "k1_fragile_claims": k1_fragile_claims,
        "conflict_count": len(conflicts),
        "open_conflicts": sum(1 for cf in conflicts if not cf["resolved"]),
        "gap_count": len(gaps),
        "open_gaps": sum(1 for g in gaps if g["status"] == "open"),
        "watchtower_open_alerts": sum(1 for a in wt_alerts if a["status"] == "open"),
        "forecast_count": len(forecasts),
        "mean_claim_confidence": mean_claim_conf,
        "structural_grade_ceiling": sess["audit_metrics"].get("structural_grade_ceiling", ""),
    }

    return {
        "session": sess,
        "tracks": tracks,
        "sources": sources,
        "claims": claims,
        "conflicts": conflicts,
        "gaps": gaps,
        "forecasts": forecasts,
        "watchtower_alerts": wt_alerts,
        "telemetry": telemetry,
    }


def query_sessions(
    conn: sqlite3.Connection,
    *,
    query: str = "",
    workspace: str = "",
    status: str = "",
    tier: str = "",
    mode: str = "",
    uncommitted_only: bool = False,
    stale_only: bool = False,
    limit: int = 30,
    offset: int = 0,
) -> Dict[str, Any]:
    where: List[str] = []
    params: List[Any] = []
    today = today_iso()

    if workspace:
        where.append("s.workspace = ?")
        params.append(workspace.strip())
    if status:
        where.append("s.status = ?")
        params.append(status.strip())
    if tier:
        where.append("s.tier = ?")
        params.append(tier.strip())
    if mode:
        where.append("s.mode = ?")
        params.append(mode.strip())
    if uncommitted_only:
        where.append("s.status = 'completed' AND s.cortex_logged = 0")
    if stale_only:
        where.append("s.status = 'completed' AND s.stale_after != '' AND s.stale_after < ?")
        params.append(today)

    q = (query or "").strip()
    rows: List[sqlite3.Row] = []
    total = 0

    if q:
        fts_q = _build_fts_and_query(q)
        if fts_q:
            try:
                w_sql = (" AND " + " AND ".join(where)) if where else ""
                total = conn.execute(
                    f"SELECT COUNT(*) FROM sessions s JOIN sessions_fts f ON f.session_id = s.id WHERE sessions_fts MATCH ?{w_sql}",
                    [fts_q, *params],
                ).fetchone()[0]
                rows = conn.execute(
                    f"""
                    SELECT s.*, bm25(sessions_fts) AS rank_score,
                           (SELECT COUNT(*) FROM sources src WHERE src.session_id = s.id) AS source_count,
                           (SELECT COUNT(*) FROM claims cl WHERE cl.session_id = s.id) AS claim_count,
                           (SELECT COUNT(*) FROM gaps g WHERE g.session_id = s.id AND g.status = 'open') AS open_gaps
                    FROM sessions s
                    JOIN sessions_fts f ON f.session_id = s.id
                    WHERE sessions_fts MATCH ?{w_sql}
                    ORDER BY rank_score ASC, s.updated_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    [fts_q, *params, max(1, min(100, int(limit))), max(0, int(offset))],
                ).fetchall()
            except sqlite3.OperationalError:
                q_like = f"%{q}%"
                w_clause = " AND ".join(
                    ["(s.title LIKE ? OR s.question LIKE ? OR s.executive_summary LIKE ? OR s.tags LIKE ?)", *where]
                )
                total = conn.execute(
                    f"SELECT COUNT(*) FROM sessions s WHERE {w_clause}",
                    [q_like, q_like, q_like, q_like, *params],
                ).fetchone()[0]
                rows = conn.execute(
                    f"""
                    SELECT s.*,
                           (SELECT COUNT(*) FROM sources src WHERE src.session_id = s.id) AS source_count,
                           (SELECT COUNT(*) FROM claims cl WHERE cl.session_id = s.id) AS claim_count,
                           (SELECT COUNT(*) FROM gaps g WHERE g.session_id = s.id AND g.status = 'open') AS open_gaps
                    FROM sessions s WHERE {w_clause}
                    ORDER BY s.updated_at DESC LIMIT ? OFFSET ?
                    """,
                    [q_like, q_like, q_like, q_like, *params, max(1, min(100, int(limit))), max(0, int(offset))],
                ).fetchall()
    else:
        w_sql = ("WHERE " + " AND ".join(where)) if where else ""
        total = conn.execute(f"SELECT COUNT(*) FROM sessions s {w_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT s.*,
                   (SELECT COUNT(*) FROM sources src WHERE src.session_id = s.id) AS source_count,
                   (SELECT COUNT(*) FROM claims cl WHERE cl.session_id = s.id) AS claim_count,
                   (SELECT COUNT(*) FROM gaps g WHERE g.session_id = s.id AND g.status = 'open') AS open_gaps
            FROM sessions s {w_sql}
            ORDER BY s.updated_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, max(1, min(100, int(limit))), max(0, int(offset))],
        ).fetchall()

    items = []
    for r in rows:
        d = dict(r)
        d["cortex_logged"] = bool(d["cortex_logged"])
        sa = str(d.get("stale_after") or "").strip()
        d["is_stale"] = bool(d.get("status") == "completed" and sa and sa < today)
        items.append(d)
    return {"total": int(total), "items": items}


def get_research_analytics(conn: sqlite3.Connection, *, include_calibration: bool = True) -> Dict[str, Any]:
    today = today_iso()
    total_sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    completed = conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'completed'").fetchone()[0]
    active = conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'active'").fetchone()[0]
    uncommitted = conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'completed' AND cortex_logged = 0").fetchone()[0]
    escalated = conn.execute("SELECT COUNT(*) FROM sessions WHERE council_session_id != ''").fetchone()[0]
    stale_sessions = conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE status = 'completed' AND stale_after != '' AND stale_after < ?",
        (today,),
    ).fetchone()[0]

    avg_conf_row = conn.execute("SELECT AVG(confidence), AVG(primary_source_ratio) FROM sessions WHERE status = 'completed'").fetchone()
    mean_conf = int(round(avg_conf_row[0] or 0))
    mean_prim = int(round(avg_conf_row[1] or 0))

    total_claims = conn.execute("SELECT COUNT(*) FROM claims WHERE COALESCE(claim_type, 'empirical') != 'analogy'").fetchone()[0]
    analogy_claims = conn.execute("SELECT COUNT(*) FROM claims WHERE claim_type = 'analogy'").fetchone()[0]
    verified_claims = conn.execute(
        "SELECT COUNT(*) FROM claims WHERE COALESCE(claim_type, 'empirical') != 'analogy' AND verification IN ('verified', 'corroborated')"
    ).fetchone()[0]
    contested_claims = conn.execute("SELECT COUNT(*) FROM claims WHERE verification = 'contested'").fetchone()[0]
    refuted_claims = conn.execute("SELECT COUNT(*) FROM claims WHERE verification = 'refuted'").fetchone()[0]
    laundering_catches = conn.execute("SELECT COUNT(*) FROM claims WHERE laundering_flag = 1").fetchone()[0]
    cross_model_splits = conn.execute("SELECT COUNT(*) FROM claims WHERE cross_model_split = 1").fetchone()[0]

    total_sources = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    retracted_sources = conn.execute("SELECT COUNT(*) FROM sources WHERE retracted = 1").fetchone()[0]
    open_gaps = conn.execute("SELECT COUNT(*) FROM gaps WHERE status = 'open'").fetchone()[0]
    quote_drift_catches = conn.execute("SELECT COUNT(*) FROM claims WHERE quote_drift_status IN ('quote_drift', 'fabricated')").fetchone()[0]
    open_wt_alerts = conn.execute("SELECT COUNT(*) FROM watchtower_alerts WHERE status = 'open'").fetchone()[0]
    cal_diag = compute_calibration_diagnostics(conn) if include_calibration else None

    by_tier = {r["tier"]: r["c"] for r in conn.execute("SELECT tier, COUNT(*) AS c FROM sessions GROUP BY tier").fetchall()}
    by_mode = {r["mode"]: r["c"] for r in conn.execute("SELECT mode, COUNT(*) AS c FROM sessions GROUP BY mode").fetchall()}
    by_grade = {
        (r["evidence_grade"] or "UNGRADED"): r["c"]
        for r in conn.execute("SELECT evidence_grade, COUNT(*) AS c FROM sessions WHERE status = 'completed' GROUP BY evidence_grade").fetchall()
    }
    by_source_tier = {
        r["source_tier"]: r["c"]
        for r in conn.execute("SELECT source_tier, COUNT(*) AS c FROM sources GROUP BY source_tier").fetchall()
    }
    by_fetch_method = {
        r["fetch_method"]: r["c"]
        for r in conn.execute("SELECT fetch_method, COUNT(*) AS c FROM sources GROUP BY fetch_method").fetchall()
    }
    top_domains = [
        {"domain": r["domain"], "count": r["c"]}
        for r in conn.execute(
            "SELECT domain, COUNT(*) AS c FROM sources WHERE domain != '' GROUP BY domain ORDER BY c DESC LIMIT 10"
        ).fetchall()
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "total_sessions": int(total_sessions),
        "completed_sessions": int(completed),
        "active_sessions": int(active),
        "stale_sessions": int(stale_sessions),
        "uncommitted_cortex": int(uncommitted),
        "council_escalated": int(escalated),
        "mean_confidence": mean_conf,
        "mean_primary_ratio": mean_prim,
        "total_claims": int(total_claims),
        "analogy_claims": int(analogy_claims),
        "verified_claims": int(verified_claims),
        "contested_claims": int(contested_claims),
        "refuted_claims": int(refuted_claims),
        "verified_claim_rate": int(round((verified_claims / total_claims) * 100)) if total_claims else 0,
        "laundering_catches": int(laundering_catches),
        "cross_model_splits": int(cross_model_splits),
        "quote_drift_catches": int(quote_drift_catches),
        "total_sources": int(total_sources),
        "retracted_sources": int(retracted_sources),
        "open_gaps": int(open_gaps),
        "open_watchtower_alerts": int(open_wt_alerts),
        "calibration": cal_diag,
        "by_tier": by_tier,
        "by_mode": by_mode,
        "by_grade": by_grade,
        "by_source_tier": by_source_tier,
        "by_fetch_method": by_fetch_method,
        "top_domains": top_domains,
    }
