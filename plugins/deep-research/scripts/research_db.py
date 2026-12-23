#!/usr/bin/env python3
"""
Deep Research & Evidence Ledger v3.0 — Pure Python 3.9+ stdlib SQLite WAL + FTS5 Engine.

Stores structured multi-agent deep-research investigations, parallel scout/skeptic/empirical/auditor
tracks, deduplicated primary & secondary sources, claim-level verification & laundering audits,
contradiction matrices, unresolved gaps, cross-dossier `claims_fts` epistemic memory, deterministic
prospective `verify_evidence_pack()` firewall, `k=1` cut-vertex fragility telemetry, Schema v2
CRDT sync snapshots, and 5-rung cross-OS artifact path self-healing in
~/.config/deep-research/ledger.db (override via DEEP_RESEARCH_DIR or DEEP_RESEARCH_DB_PATH).
Zero external dependencies.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sqlite3
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

SCHEMA_VERSION = 2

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
        "focus": "Deterministic Python probes, Monte Carlo falsification, DuckDB/API queries, and benchmarks.",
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


def connect_db(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = (db_path or default_db_path()).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0)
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
    """Idempotent Schema v1 -> v2 upgrade. Never mutates historical grades or confidence."""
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

    _ensure_column(conn, "tracks", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sources", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sources", "updated_at", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "sources", "retracted", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "sources", "contextual_digest", "TEXT NOT NULL DEFAULT ''")

    _ensure_column(conn, "claims", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "claims", "updated_at", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "claims", "entailment", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "claims", "falsifying_condition", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "claims", "hypothesis_ids_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "claims", "k_origins", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "claims", "cross_model_split", "INTEGER NOT NULL DEFAULT 0")

    _ensure_column(conn, "conflicts", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "conflicts", "updated_at", "TEXT NOT NULL DEFAULT ''")

    _ensure_column(conn, "gaps", "uid", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "gaps", "updated_at", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "gaps", "resolved_by_session_id", "TEXT NOT NULL DEFAULT ''")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_dr_sessions_stale ON sessions(stale_after)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_dr_sessions_conv ON sessions(conversation_id)")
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
    c_cnt = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
    fts_cnt = conn.execute("SELECT COUNT(*) FROM claims_fts").fetchone()[0]
    if c_cnt > 0 and fts_cnt == 0:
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
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Deterministic Prospective Epistemic Firewall & k=1 Cut-Vertex Scoring
# ---------------------------------------------------------------------------


def _source_origin_key(src: Dict[str, Any], mode: str) -> str:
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
) -> Dict[str, Any]:
    """
    Deterministic, <2 ms/session prospective epistemic pre-audit & hard invariant gate.

    Never mutates historical database rows — runs strictly prospectively on new/updated packs.
    Returns sanitized copies of claims, per-claim `k_origins` cut-vertex scores, deterministic
    `alerts[]`, and mode-aware `grade_ceiling` / `confidence_cap`.
    """
    conflicts_list = list(conflicts or [])
    gaps_list = list(gaps or [])
    eff_date = (as_of_date or today_iso()).strip()[:10]
    try:
        as_of_dt = datetime.strptime(eff_date, "%Y-%m-%d")
    except ValueError:
        as_of_dt = datetime.now(timezone.utc).replace(tzinfo=None)

    src_by_exact: Dict[str, Dict[str, Any]] = {}
    src_by_base: Dict[str, Dict[str, Any]] = {}
    all_primary_origins: Set[str] = set()
    primary_source_count = 0

    for src in sources:
        if not isinstance(src, dict):
            continue
        url = str(src.get("url") or "").strip()
        stier = _norm_enum(src.get("source_tier"), VALID_SOURCE_TIERS, "primary")
        fmethod = _norm_enum(src.get("fetch_method"), VALID_FETCH_METHODS, "primary_read")
        if url:
            src_by_exact[canonicalize_url(url, strip_line_fragment=False)] = src
            src_by_base[canonicalize_url(url, strip_line_fragment=True)] = src
        if stier in PRIMARY_EQUIV_TIERS and fmethod != "search_snippet" and not bool(src.get("retracted")):
            primary_source_count += 1
            all_primary_origins.add(_source_origin_key(src, mode))

    alerts: List[str] = []
    out_claims: List[Dict[str, Any]] = []
    verifiable_total = 0
    verifiable_verified = 0
    unremediated_laundering = 0
    k1_fragile_claims = 0
    counter_evidence_count = 0
    cross_model_splits = 0

    for idx, raw_c in enumerate(claims):
        if not isinstance(raw_c, dict):
            continue
        c = dict(raw_c)
        cid = f"C{idx + 1}"
        cat = _norm_enum(c.get("category"), VALID_CLAIM_CATEGORIES, "fact")
        ver = _norm_enum(c.get("verification"), VALID_VERIFICATIONS, "verified")
        conf = _clamp_int(c.get("confidence"), 0, 100, 80)
        laund = bool(c.get("laundering_flag"))
        split = bool(c.get("cross_model_split"))
        quote = str(c.get("evidence_quote") or c.get("quote") or "").strip()
        note = str(c.get("auditor_note") or "").strip()
        urls = _safe_json_list(c.get("source_urls") if "source_urls" in c else c.get("source_urls_json"))
        is_emp = cat in EMPIRICAL_CLAIM_CATEGORIES

        if cat == "counter_evidence":
            counter_evidence_count += 1
        if split:
            cross_model_splits += 1

        matched_sources: List[Dict[str, Any]] = []
        orphan_urls: List[str] = []
        for u in urls:
            ce = canonicalize_url(u, strip_line_fragment=False)
            cb = canonicalize_url(u, strip_line_fragment=True)
            hit = src_by_exact.get(ce) or src_by_base.get(cb)
            if hit is not None:
                matched_sources.append(hit)
            else:
                orphan_urls.append(u)

        # Compute distinct non-snippet origins backing this claim (k-origin cut-vertex score)
        non_snippet_matched = [
            s for s in matched_sources
            if _norm_enum(s.get("fetch_method"), VALID_FETCH_METHODS, "primary_read") != "search_snippet"
            and not bool(s.get("retracted"))
        ]
        origins = {_source_origin_key(s, mode) for s in non_snippet_matched}
        k_origins = len(origins)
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
        if matched_sources and not non_snippet_matched:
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

        # 6. Mode-aware corroboration gate (corroborated requires k_origins >= 2)
        if ver == "corroborated" and matched_sources and k_origins < 2:
            if enforce_mutations:
                has_primary = any(
                    _norm_enum(s.get("source_tier"), VALID_SOURCE_TIERS, "primary") in PRIMARY_EQUIV_TIERS
                    for s in non_snippet_matched
                )
                ver = "verified" if has_primary else "single_source"
                notes_added.append("[FIREWALL:single_origin_downgrade]")

        # 7. Freshness advisory on 90d window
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

        # Track cut-vertex fragility (k=1 single-point-of-failure)
        if ver in ("verified", "single_source") and k_origins <= 1 and (is_emp or cat == "recommendation"):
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
        out_claims.append(c)

    source_count = len([s for s in sources if isinstance(s, dict)])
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
        "metrics": {
            "source_count": source_count,
            "primary_source_count": primary_source_count,
            "primary_ratio_pct": primary_ratio_pct,
            "distinct_primary_origins": len(all_primary_origins),
            "verifiable_claims": verifiable_total,
            "verified_verifiable_claims": verifiable_verified,
            "verified_verifiable_pct": verified_verifiable_pct,
            "laundering_claims": unremediated_laundering,
            "cross_model_splits": cross_model_splits,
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
        "SELECT source_tier, fetch_method, retracted FROM sources WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    if not rows:
        ratio = 0
    else:
        primary_hits = sum(
            1
            for r in rows
            if (
                r["source_tier"] in PRIMARY_EQUIV_TIERS
                and r["fetch_method"] != "search_snippet"
                and not bool(r["retracted"])
            )
        )
        ratio = int(round((primary_hits / len(rows)) * 100))
    conn.execute("UPDATE sessions SET primary_source_ratio = ? WHERE id = ?", (ratio, session_id))
    return ratio


def _rebuild_fts_for_session(conn: sqlite3.Connection, session_id: str) -> None:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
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
        dedup_key = (canonicalize_url(url, strip_line_fragment=False) if url else f"title:{title.lower()[:120]}:{idx}")[:400]
        uid = str(src.get("uid") or "").strip() or stable_child_uid("SRC", session_id, dedup_key)

        conn.execute(
            """
            INSERT INTO sources(
                session_id, uid, track_key, title, url, domain, source_tier, fetch_method,
                published_date, retrieved_date, reliability, quote_excerpt, notes,
                retracted, contextual_digest, dedup_key, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                k_origins, cross_model_split, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
) -> Dict[str, Any]:
    now = utc_now()
    sid = redact_secrets(session_id or "").strip() or generate_session_id()
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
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
                output_profile = ?, ttl_days = ?, stale_after = ?,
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
                origin_host, output_profile, ttl_days, stale_after,
                hypotheses_json, kg_candidates_json, audit_metrics_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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

    _recompute_primary_ratio(conn, sid)
    _rebuild_fts_for_session(conn, sid)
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
    hypotheses: Optional[List[Any]] = None,
    kg_candidates: Optional[List[Dict[str, Any]]] = None,
    audit_metrics: Optional[Dict[str, Any]] = None,
    tracks: Optional[List[Dict[str, Any]]] = None,
    sources: Optional[List[Dict[str, Any]]] = None,
    claims: Optional[List[Dict[str, Any]]] = None,
    conflicts: Optional[List[Dict[str, Any]]] = None,
    gaps: Optional[List[Dict[str, Any]]] = None,
    enforce_grade_ceiling: bool = False,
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

    fw = verify_evidence_pack(
        eff_sources,
        eff_claims_in,
        eff_conflicts,
        eff_gaps,
        mode=eff_mode,
        tier=eff_tier,
        as_of_date=eff_as_of,
        enforce_mutations=bool(enforce_grade_ceiling),
    )

    if claims is not None:
        _upsert_claims(conn, sid, fw["claims"], replace=True, enforce_claim_invariants=True)
    elif enforce_grade_ceiling and fw["claims"]:
        _upsert_claims(conn, sid, fw["claims"], replace=True, enforce_claim_invariants=True)
    else:
        # Populate k_origins on existing claims non-destructively without altering verification
        for cl in fw["claims"]:
            if cl.get("id"):
                conn.execute("UPDATE claims SET k_origins = ? WHERE id = ? AND session_id = ?", (int(cl.get("k_origins") or 0), int(cl["id"]), sid))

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
            json.dumps(hypotheses, ensure_ascii=False) if hypotheses is not None else existing["hypotheses_json"],
            json.dumps(kg_candidates, ensure_ascii=False) if kg_candidates is not None else existing["kg_candidates_json"],
            json.dumps(merged_metrics, ensure_ascii=False),
            now,
            sid,
        ),
    )

    _recompute_primary_ratio(conn, sid)
    _rebuild_fts_for_session(conn, sid)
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
        cc = sqlite3.connect(f"file:{cdb}?mode=ro", uri=True, timeout=2.0)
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
) -> Dict[str, Any]:
    """
    <10 ms Phase-0 Cross-Dossier Epistemic Memory Bank lookup:
      - verified_priors: top corroborated/verified claims from prior completed dossiers
      - poison_well_tombstones: prior refuted or laundering_flag=1 traps to avoid repeating
      - matching_open_gaps: unresolved historical gaps this investigation can close
      - x_research_leads: optional RO lookup in ~/.gemini/cortex/x_research.db (Lane 0.5)
    """
    fts_q = _build_fts_query(query)
    verified_priors: List[Dict[str, Any]] = []
    poison_well: List[Dict[str, Any]] = []
    open_gaps: List[Dict[str, Any]] = []
    x_leads: List[Dict[str, Any]] = []

    if fts_q:
        try:
            rows = conn.execute(
                """
                SELECT c.id, c.session_id, c.claim_text, c.verification, c.confidence,
                       c.laundering_flag, c.auditor_note, c.as_of_date, c.source_urls_json,
                       s.title AS session_title, s.workspace
                FROM claims_fts f
                JOIN claims c ON c.id = f.claim_id
                JOIN sessions s ON s.id = c.session_id
                WHERE claims_fts MATCH ? AND s.status = 'completed'
                ORDER BY (CASE WHEN s.workspace = ? AND ? != '' THEN -5.0 ELSE 0.0 END) + bm25(claims_fts) ASC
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
                xc = sqlite3.connect(f"file:{xdb}?mode=ro", uri=True, timeout=1.5)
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
            if c.get("verification") in ("verified", "corroborated")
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
    for c in bundle["claims"][:25]:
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
    for c in bundle["claims"]:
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
# Schema v2 LWW CRDT Snapshot Export & Merge (Cross-Host Peer Ledger Sync)
# ---------------------------------------------------------------------------


def export_sync_snapshot(conn: sqlite3.Connection, *, since_utc: str = "") -> Dict[str, Any]:
    """Export lossless Schema v2 JSON snapshot for Peer Mesh ledger sync (never bloats cortex.db)."""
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
    return {
        "schema_version": SCHEMA_VERSION,
        "host": current_host(),
        "exported_utc": utc_now(),
        "session_count": len(bundles),
        "bundles": bundles,
    }


def merge_sync_snapshot(
    conn: sqlite3.Connection,
    snapshot: Dict[str, Any],
    *,
    heal_paths: bool = True,
    db_path: Optional[Path] = None,
) -> Dict[str, int]:
    """Merge a peer Schema v2 snapshot via deterministic ping-pong-free LWW-by-updated_at on session ID."""
    imported = 0
    skipped = 0
    healed = 0
    for item in snapshot.get("bundles") or []:
        s = item.get("session") or {}
        sid = str(s.get("id") or "").strip()
        if not sid:
            continue
        existing = conn.execute(
            "SELECT updated_at, artifact_path, repo_doc_path FROM sessions WHERE id = ?",
            (sid,),
        ).fetchone()
        if existing and str(existing["updated_at"]) >= str(s.get("updated_at") or ""):
            skipped += 1
            continue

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
            hypotheses=_safe_json_obj(s.get("hypotheses_json"), []),
            kg_candidates=_safe_json_obj(s.get("kg_candidates_json"), []),
            audit_metrics=_safe_json_obj(s.get("audit_metrics_json"), {}),
            sources=item.get("sources"),
            conflicts=item.get("conflicts"),
            gaps=item.get("gaps"),
            replace_sources=True,
            replace_conflicts=True,
            replace_gaps=True,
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
                created_at = COALESCE(NULLIF(?, ''), created_at), updated_at = ?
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
                str(s.get("created_at") or ""),
                str(s.get("updated_at") or utc_now()),
                sid,
            ),
        )
        _rebuild_fts_for_session(conn, sid)
        conn.commit()
        if heal_paths:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
            if row:
                res = resolve_and_heal_artifact_path(conn, dict(row), db_path=db_path, persist_heal=True)
                if res.get("exists") and res.get("rung") != "direct":
                    healed += 1
        imported += 1
    if imported > 0:
        try:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except sqlite3.OperationalError:
            pass
    return {"imported": imported, "skipped": skipped, "healed": healed}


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
        {**dict(r), "retracted": bool(r["retracted"])}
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

    primary_src_count = sum(
        1
        for s in sources
        if (s["source_tier"] in PRIMARY_EQUIV_TIERS and s["fetch_method"] != "search_snippet" and not s["retracted"])
    )
    snippet_only_count = sum(1 for s in sources if s["fetch_method"] == "search_snippet")
    retracted_count = sum(1 for s in sources if s["retracted"])
    verified_claims = sum(1 for c in claims if c["verification"] in ("verified", "corroborated"))
    contested_claims = sum(1 for c in claims if c["verification"] == "contested")
    refuted_claims = sum(1 for c in claims if c["verification"] == "refuted")
    unverified_claims = sum(1 for c in claims if c["verification"] in ("unverified", "single_source"))
    laundering_flags = sum(1 for c in claims if c["laundering_flag"])
    cross_model_splits = sum(1 for c in claims if c["cross_model_split"])
    k1_fragile_claims = sum(
        1 for c in claims if c.get("k_origins", 0) == 1 and c["verification"] in ("verified", "single_source")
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
        "k1_fragile_claims": k1_fragile_claims,
        "conflict_count": len(conflicts),
        "open_conflicts": sum(1 for cf in conflicts if not cf["resolved"]),
        "gap_count": len(gaps),
        "open_gaps": sum(1 for g in gaps if g["status"] == "open"),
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


def get_research_analytics(conn: sqlite3.Connection) -> Dict[str, Any]:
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

    total_claims = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
    verified_claims = conn.execute(
        "SELECT COUNT(*) FROM claims WHERE verification IN ('verified', 'corroborated')"
    ).fetchone()[0]
    contested_claims = conn.execute("SELECT COUNT(*) FROM claims WHERE verification = 'contested'").fetchone()[0]
    refuted_claims = conn.execute("SELECT COUNT(*) FROM claims WHERE verification = 'refuted'").fetchone()[0]
    laundering_catches = conn.execute("SELECT COUNT(*) FROM claims WHERE laundering_flag = 1").fetchone()[0]
    cross_model_splits = conn.execute("SELECT COUNT(*) FROM claims WHERE cross_model_split = 1").fetchone()[0]

    total_sources = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    retracted_sources = conn.execute("SELECT COUNT(*) FROM sources WHERE retracted = 1").fetchone()[0]
    open_gaps = conn.execute("SELECT COUNT(*) FROM gaps WHERE status = 'open'").fetchone()[0]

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
        "verified_claims": int(verified_claims),
        "contested_claims": int(contested_claims),
        "refuted_claims": int(refuted_claims),
        "verified_claim_rate": int(round((verified_claims / total_claims) * 100)) if total_claims else 0,
        "laundering_catches": int(laundering_catches),
        "cross_model_splits": int(cross_model_splits),
        "total_sources": int(total_sources),
        "retracted_sources": int(retracted_sources),
        "open_gaps": int(open_gaps),
        "by_tier": by_tier,
        "by_mode": by_mode,
        "by_grade": by_grade,
        "by_source_tier": by_source_tier,
        "by_fetch_method": by_fetch_method,
        "top_domains": top_domains,
    }
