#!/usr/bin/env python3
"""
Deep Research & Evidence Ledger — Pure Python 3.9+ stdlib SQLite WAL + FTS5 Engine.

Stores structured multi-agent deep-research investigations, parallel scout/skeptic/auditor
tracks, deduplicated primary & secondary sources, claim-level verification & laundering audits,
contradiction matrices, unresolved gaps, and source-hygiene analytics in
~/.config/deep-research/ledger.db (override via DEEP_RESEARCH_DIR or DEEP_RESEARCH_DB_PATH).
Zero external dependencies.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = 1

VALID_TIERS = ("quick", "deep", "swarm")
VALID_MODES = ("web", "repo", "academic", "hybrid")
VALID_ENGINES = ("run_workflow", "swarm", "hybrid", "subagents")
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

VALID_TRACK_ROLES = ("scout", "skeptic", "primary_reader", "repo_inspector", "academic", "auditor", "synthesizer")
VALID_TOOL_LANES = ("search_web", "browser", "local_repo", "academic_api", "cortex", "hybrid")
VALID_TRACK_STATUSES = ("pending", "running", "done", "stalled_cancelled", "error")

VALID_SOURCE_TIERS = ("primary", "academic", "local_code", "internal_cortex", "secondary", "community")
VALID_FETCH_METHODS = ("primary_read", "browser_read", "repo_read", "academic_api", "cortex_recall", "search_snippet")
VALID_RELIABILITIES = ("high", "medium", "low", "suspect")

VALID_CLAIM_CATEGORIES = ("fact", "metric", "architecture", "benchmark", "counter_evidence", "risk", "recommendation")
VALID_VERIFICATIONS = ("verified", "corroborated", "single_source", "contested", "refuted", "unverified")
VALID_SEVERITIES = ("critical", "high", "medium", "low")
VALID_IMPACTS = ("high", "medium", "low")
VALID_GAP_STATUSES = ("open", "resolved", "deferred")

PRIMARY_EQUIV_TIERS = frozenset({"primary", "academic", "local_code", "internal_cortex"})
PRIMARY_FETCH_METHODS = frozenset({"primary_read", "browser_read", "repo_read", "academic_api", "cortex_recall"})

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
        "label": "Browser Primary Reader",
        "short": "BROWSER",
        "color": "#a855f7",
        "focus": "Full-page verification of live, JS-rendered, or authenticated primary pages.",
    },
    {
        "key": "repo_inspector",
        "label": "Code & Repo Inspector",
        "short": "REPO",
        "color": "#10b981",
        "focus": "Direct git/source/commit/PR inspection and local codebase comparison.",
    },
    {
        "key": "academic",
        "label": "Scholarly Literature Scout",
        "short": "ACADEMIC",
        "color": "#38bdf8",
        "focus": "Free primary literature APIs (arXiv, OpenAlex, PubMed, Europe PMC, bioRxiv).",
    },
    {
        "key": "auditor",
        "label": "Citation & Provenance Auditor",
        "short": "AUDITOR",
        "color": "#f59e0b",
        "focus": "Anti-laundering check, freshness verification, contradiction mapping, grading.",
    },
    {
        "key": "synthesizer",
        "label": "Executive Research Editor",
        "short": "EDITOR",
        "color": "#6366f1",
        "focus": "Simplified Technical English dossier with inline clickable primary citations.",
    },
]
ROLE_MAP: Dict[str, Dict[str, str]] = {r["key"]: r for r in ROLE_CATALOG}

_SECRET_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"<private>[\s\S]*?</private>", re.IGNORECASE), "[REDACTED_PRIVATE]"),
    (re.compile(r"-----BEGIN [A-Z0-9 ]+PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]+PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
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


def default_db_path() -> Path:
    override = os.environ.get("DEEP_RESEARCH_DB_PATH", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    base = os.environ.get("DEEP_RESEARCH_DIR", "").strip()
    if base:
        return (Path(base).expanduser().resolve() / "ledger.db")
    return Path.home() / ".config" / "deep-research" / "ledger.db"


def generate_session_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    suffix = uuid.uuid4().hex[:4].upper()
    return f"DR-{stamp}-{suffix}"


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
    return ""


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
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


def _recompute_primary_ratio(conn: sqlite3.Connection, session_id: str) -> int:
    rows = conn.execute(
        "SELECT source_tier, fetch_method FROM sources WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    if not rows:
        ratio = 0
    else:
        primary_hits = sum(
            1
            for r in rows
            if (r["source_tier"] in PRIMARY_EQUIV_TIERS and r["fetch_method"] != "search_snippet")
        )
        ratio = int(round((primary_hits / len(rows)) * 100))
    conn.execute("UPDATE sessions SET primary_source_ratio = ? WHERE id = ?", (ratio, session_id))
    return ratio


def _rebuild_fts_for_session(conn: sqlite3.Connection, session_id: str) -> None:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (session_id,))
    if not row:
        return
    claims = conn.execute(
        "SELECT claim_text, evidence_quote, auditor_note FROM claims WHERE session_id = ?",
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


def _upsert_tracks(conn: sqlite3.Connection, session_id: str, tracks: List[Dict[str, Any]]) -> None:
    now = utc_now()
    for idx, t in enumerate(tracks):
        if not isinstance(t, dict):
            continue
        tkey = redact_secrets(t.get("track_key") or f"track_{idx + 1}").strip().lower()
        tkey = re.sub(r"[^a-z0-9_-]+", "_", tkey)[:48] or f"track_{idx + 1}"
        role_kind = _norm_enum(t.get("role_kind"), VALID_TRACK_ROLES, "scout")
        role_meta = ROLE_MAP.get(role_kind, ROLE_MAP["scout"])
        label = redact_secrets(t.get("track_label") or role_meta["label"]).strip()
        tool_lane = _norm_enum(t.get("tool_lane"), VALID_TOOL_LANES, "search_web")
        status = _norm_enum(t.get("status"), VALID_TRACK_STATUSES, "pending")
        sub_q = redact_secrets(t.get("sub_question") or "").strip()
        budget_used = _clamp_int(t.get("budget_used"), 0, 200, 0)
        budget_max = _clamp_int(t.get("budget_max"), 1, 200, 10)
        findings = redact_secrets(t.get("findings_summary") or "").strip()
        prim_found = _clamp_int(t.get("primary_sources_found"), 0, 500, 0)
        gaps_list = _safe_json_list(t.get("gaps") if "gaps" in t else t.get("gaps_json"))

        existing = conn.execute(
            "SELECT * FROM tracks WHERE session_id = ? AND track_key = ?",
            (session_id, tkey),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE tracks SET
                    track_label = ?, role_kind = ?, tool_lane = ?, status = ?,
                    sub_question = ?, budget_used = ?, budget_max = ?,
                    findings_summary = ?, primary_sources_found = ?, gaps_json = ?, updated_at = ?
                WHERE session_id = ? AND track_key = ?
                """,
                (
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
                    session_id, track_key, track_label, role_kind, tool_lane, status,
                    sub_question, budget_used, budget_max, findings_summary,
                    primary_sources_found, gaps_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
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
        dedup_key = (url.lower() if url else f"title:{title.lower()[:120]}:{idx}")[:400]

        conn.execute(
            """
            INSERT INTO sources(
                session_id, track_key, title, url, domain, source_tier, fetch_method,
                published_date, retrieved_date, reliability, quote_excerpt, notes, dedup_key
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, dedup_key) DO UPDATE SET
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
                notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE sources.notes END
            """,
            (session_id, tkey, title or domain or url, url, domain, tier, method, pub_date, ret_date, rel, quote, notes, dedup_key),
        )


def _upsert_claims(
    conn: sqlite3.Connection,
    session_id: str,
    claims: List[Dict[str, Any]],
    *,
    replace: bool = False,
) -> None:
    if replace:
        conn.execute("DELETE FROM claims WHERE session_id = ?", (session_id,))
    today = today_iso()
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
        conn.execute(
            """
            INSERT INTO claims(
                session_id, track_key, claim_text, category, verification, confidence,
                evidence_quote, source_urls_json, source_tier, as_of_date, laundering_flag, auditor_note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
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
    for item in conflicts:
        if not isinstance(item, dict):
            continue
        topic = redact_secrets(item.get("topic") or "").strip()
        if not topic:
            continue
        conn.execute(
            """
            INSERT INTO conflicts(
                session_id, topic, position_a, sources_a, position_b, sources_b, resolution, severity, resolved
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                topic,
                redact_secrets(item.get("position_a") or "").strip(),
                redact_secrets(item.get("sources_a") or "").strip(),
                redact_secrets(item.get("position_b") or "").strip(),
                redact_secrets(item.get("sources_b") or "").strip(),
                redact_secrets(item.get("resolution") or "").strip(),
                _norm_enum(item.get("severity"), VALID_SEVERITIES, "medium"),
                1 if bool(item.get("resolved")) else 0,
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
    for item in gaps:
        if isinstance(item, str):
            q = redact_secrets(item).strip()
            if not q:
                continue
            conn.execute(
                "INSERT INTO gaps(session_id, question, reason, impact, suggested_next_step, status) VALUES (?, ?, '', 'medium', '', 'open')",
                (session_id, q),
            )
            continue
        if not isinstance(item, dict):
            continue
        q = redact_secrets(item.get("question") or item.get("gap") or "").strip()
        if not q:
            continue
        conn.execute(
            """
            INSERT INTO gaps(session_id, question, reason, impact, suggested_next_step, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                q,
                redact_secrets(item.get("reason") or "").strip(),
                _norm_enum(item.get("impact"), VALID_IMPACTS, "medium"),
                redact_secrets(item.get("suggested_next_step") or "").strip(),
                _norm_enum(item.get("status"), VALID_GAP_STATUSES, "open"),
            ),
        )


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

    if existing:
        conn.execute(
            """
            UPDATE sessions SET
                title = ?, question = ?, workspace = ?, tier = ?, mode = ?, engine = ?,
                phase = ?, status = ?, model_policy = ?, as_of_date = ?,
                conversation_id = ?, tags = ?, notes = ?, updated_at = ?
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
                redact_secrets(as_of_date).strip()[:32] if as_of_date is not None else existing["as_of_date"],
                redact_secrets(conversation_id).strip() if conversation_id is not None else existing["conversation_id"],
                redact_secrets(tags).strip() if tags is not None else existing["tags"],
                redact_secrets(notes).strip() if notes is not None else existing["notes"],
                now,
                sid,
            ),
        )
    else:
        t_val = _norm_enum(tier, VALID_TIERS, "deep")
        e_default = "swarm" if t_val == "swarm" else "run_workflow"
        conn.execute(
            """
            INSERT INTO sessions(
                id, title, question, workspace, tier, mode, engine, phase, status,
                model_policy, as_of_date, conversation_id, tags, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                redact_secrets(as_of_date or today_iso()).strip()[:32],
                redact_secrets(conversation_id or "").strip(),
                redact_secrets(tags or "").strip(),
                redact_secrets(notes or "").strip(),
                now,
                now,
            ),
        )

    if tracks:
        _upsert_tracks(conn, sid, tracks)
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
    tracks: Optional[List[Dict[str, Any]]] = None,
    sources: Optional[List[Dict[str, Any]]] = None,
    claims: Optional[List[Dict[str, Any]]] = None,
    conflicts: Optional[List[Dict[str, Any]]] = None,
    gaps: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    sid = redact_secrets(session_id or "").strip()
    if not sid:
        raise ValueError("session_id is required")
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    if not existing:
        upsert_session(conn, session_id=sid, title=title or "Deep Research Dossier")
        existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()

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
            tags = ?,
            phase = 'completed',
            status = 'completed',
            updated_at = ?
        WHERE id = ?
        """,
        (
            redact_secrets(title).strip() if title else existing["title"],
            redact_secrets(executive_summary).strip(),
            _norm_enum(evidence_grade, VALID_GRADES, "B"),
            _clamp_int(confidence, 0, 100, 80),
            redact_secrets(as_of_date).strip()[:32] if as_of_date else (existing["as_of_date"] or today_iso()),
            redact_secrets(artifact_path).strip() if artifact_path is not None else existing["artifact_path"],
            redact_secrets(tags).strip() if tags is not None else existing["tags"],
            now,
            sid,
        ),
    )

    if tracks:
        _upsert_tracks(conn, sid, tracks)
    if sources is not None:
        _upsert_sources(conn, sid, sources, replace=True)
    if claims is not None:
        _upsert_claims(conn, sid, claims, replace=True)
    if conflicts is not None:
        _upsert_conflicts(conn, sid, conflicts, replace=True)
    if gaps is not None:
        _upsert_gaps(conn, sid, gaps, replace=True)

    _recompute_primary_ratio(conn, sid)
    _rebuild_fts_for_session(conn, sid)
    conn.commit()
    return get_session_bundle(conn, sid)


def update_dossier_lifecycle(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    status: Optional[str] = None,
    cortex_logged: Optional[bool] = None,
    cortex_memory_id: Optional[int] = None,
    council_session_id: Optional[str] = None,
    artifact_path: Optional[str] = None,
    notes: Optional[str] = None,
    gap_id: Optional[int] = None,
    gap_status: Optional[str] = None,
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
            council_session_id = ?,
            artifact_path = ?,
            notes = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (
            _norm_enum(status, VALID_SESSION_STATUSES, existing["status"]) if status is not None else existing["status"],
            (1 if cortex_logged else 0) if cortex_logged is not None else existing["cortex_logged"],
            int(cortex_memory_id) if cortex_memory_id is not None else existing["cortex_memory_id"],
            redact_secrets(council_session_id).strip() if council_session_id is not None else existing["council_session_id"],
            redact_secrets(artifact_path).strip() if artifact_path is not None else existing["artifact_path"],
            redact_secrets(notes).strip() if notes is not None else existing["notes"],
            now,
            sid,
        ),
    )

    if gap_id is not None and gap_status is not None:
        gs = _norm_enum(gap_status, VALID_GAP_STATUSES, "open")
        conn.execute(
            "UPDATE gaps SET status = ? WHERE id = ? AND session_id = ?",
            (gs, int(gap_id), sid),
        )

    if claim_id is not None and claim_verification is not None:
        cv = _norm_enum(claim_verification, VALID_VERIFICATIONS, "verified")
        conn.execute(
            "UPDATE claims SET verification = ? WHERE id = ? AND session_id = ?",
            (cv, int(claim_id), sid),
        )

    _rebuild_fts_for_session(conn, sid)
    conn.commit()
    return get_session_bundle(conn, sid)


def delete_session(conn: sqlite3.Connection, session_id: str) -> bool:
    sid = redact_secrets(session_id or "").strip()
    cur = conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
    conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (sid,))
    conn.commit()
    return cur.rowcount > 0


def get_session_bundle(conn: sqlite3.Connection, session_id: str) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not row:
        raise ValueError(f"Unknown deep-research session: {session_id}")
    sess = dict(row)
    sess["cortex_logged"] = bool(sess["cortex_logged"])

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
        dict(r)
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
        cd["laundering_flag"] = bool(cd["laundering_flag"])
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
        1 for s in sources if (s["source_tier"] in PRIMARY_EQUIV_TIERS and s["fetch_method"] != "search_snippet")
    )
    snippet_only_count = sum(1 for s in sources if s["fetch_method"] == "search_snippet")
    verified_claims = sum(1 for c in claims if c["verification"] in ("verified", "corroborated"))
    contested_claims = sum(1 for c in claims if c["verification"] == "contested")
    refuted_claims = sum(1 for c in claims if c["verification"] == "refuted")
    unverified_claims = sum(1 for c in claims if c["verification"] in ("unverified", "single_source"))
    laundering_flags = sum(1 for c in claims if c["laundering_flag"])
    mean_claim_conf = int(round(sum(c["confidence"] for c in claims) / len(claims))) if claims else sess["confidence"]

    telemetry = {
        "track_count": len(tracks),
        "tracks_done": sum(1 for t in tracks if t["status"] == "done"),
        "tracks_running": sum(1 for t in tracks if t["status"] == "running"),
        "source_count": len(sources),
        "primary_source_count": primary_src_count,
        "snippet_only_count": snippet_only_count,
        "primary_ratio_pct": sess["primary_source_ratio"],
        "claim_count": len(claims),
        "verified_claims": verified_claims,
        "contested_claims": contested_claims,
        "refuted_claims": refuted_claims,
        "unverified_claims": unverified_claims,
        "laundering_flags": laundering_flags,
        "conflict_count": len(conflicts),
        "open_conflicts": sum(1 for cf in conflicts if not cf["resolved"]),
        "gap_count": len(gaps),
        "open_gaps": sum(1 for g in gaps if g["status"] == "open"),
        "mean_claim_confidence": mean_claim_conf,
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


def _build_fts_query(raw: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_.-]+", raw)
    cleaned = [t.replace('"', "") for t in tokens if t]
    if not cleaned:
        return ""
    return " AND ".join(f'"{t}"*' for t in cleaned[:10])


def query_sessions(
    conn: sqlite3.Connection,
    *,
    query: str = "",
    workspace: str = "",
    status: str = "",
    tier: str = "",
    mode: str = "",
    uncommitted_only: bool = False,
    limit: int = 30,
    offset: int = 0,
) -> Dict[str, Any]:
    where: List[str] = []
    params: List[Any] = []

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

    q = (query or "").strip()
    rows: List[sqlite3.Row] = []
    total = 0

    if q:
        fts_q = _build_fts_query(q)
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
                w_clause = " AND ".join(["(s.title LIKE ? OR s.question LIKE ? OR s.executive_summary LIKE ? OR s.tags LIKE ?)", *where])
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
        items.append(d)
    return {"total": int(total), "items": items}


def get_research_analytics(conn: sqlite3.Connection) -> Dict[str, Any]:
    total_sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    completed = conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'completed'").fetchone()[0]
    active = conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'active'").fetchone()[0]
    uncommitted = conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'completed' AND cortex_logged = 0").fetchone()[0]
    escalated = conn.execute("SELECT COUNT(*) FROM sessions WHERE council_session_id != ''").fetchone()[0]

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

    total_sources = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    open_gaps = conn.execute("SELECT COUNT(*) FROM gaps WHERE status = 'open'").fetchone()[0]

    by_tier = {
        r["tier"]: r["c"]
        for r in conn.execute("SELECT tier, COUNT(*) AS c FROM sessions GROUP BY tier").fetchall()
    }
    by_mode = {
        r["mode"]: r["c"]
        for r in conn.execute("SELECT mode, COUNT(*) AS c FROM sessions GROUP BY mode").fetchall()
    }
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
        "total_sessions": int(total_sessions),
        "completed_sessions": int(completed),
        "active_sessions": int(active),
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
        "total_sources": int(total_sources),
        "open_gaps": int(open_gaps),
        "by_tier": by_tier,
        "by_mode": by_mode,
        "by_grade": by_grade,
        "by_source_tier": by_source_tier,
        "by_fetch_method": by_fetch_method,
        "top_domains": top_domains,
    }
