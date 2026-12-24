#!/usr/bin/env python3
"""
Executive Council & Decision Ledger — Pure Python 3.9+ stdlib SQLite WAL + FTS5 Engine (Schema v4).

Stores structured multi-agent council deliberations, cross-family Gemini + Claude seat
trajectories, Borda peer rankings, Phase 0 + Deep Research hydrated evidence dossiers,
Co-STORM moderator cruxes, fault-line arbitration rulings, Protected Minority Dissents,
executable pre-mortem & kill-criteria gates, pre-registered Brier forecasts, and honest
anti-conformity calibration analytics in ~/.config/council/ledger.db (override via
COUNCIL_DIR or COUNCIL_DB_PATH). Zero external dependencies and zero network imports.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from private_files import _narrow, private_dir, private_file  # noqa: E402

SCHEMA_VERSION = 4

VALID_TIERS = ("quick", "standard", "deep", "swarm")
VALID_ENGINES = ("run_workflow", "swarm", "hybrid", "claude", "bicameral")
VALID_TOPOLOGIES = ("roundtable", "tribunal", "delphi", "two_house", "triad_vote")
VALID_MODEL_FAMILIES = ("gemini", "claude", "native", "other")
VALID_SEAT_KINDS = ("core", "specialist", "claude")
VALID_PHASES = (
    "convened",
    "phase0_evidence",
    "round1_blind",
    "tie_breaker",
    "round2_crossexam",
    "arbiter_synthesis",
    "decided",
    "archived",
)
VALID_SESSION_STATUSES = ("active", "decided", "revisit_due", "reversed", "superseded", "archived")
VALID_DOOR_TYPES = ("type1_irreversible", "type2_reversible", "hybrid")
VALID_STANCES = (
    "",
    "APPROVE",
    "APPROVE_WITH_GATES",
    "REJECT",
    "PIVOT",
    "DEFER_FOR_TEST",
    "SPLIT",
    "OPTION_A",
    "OPTION_B",
)
VALID_SEAT_STATUSES = ("pending", "deliberating", "r1_done", "r2_done", "error")
VALID_EVIDENCE_KINDS = ("cortex", "local_code", "deep_research", "tie_breaker", "user_constraint")
VALID_VERIFICATIONS = ("verified", "partial", "contested", "unverified")
VALID_SEVERITIES = ("critical", "high", "medium", "low")
VALID_GATE_KINDS = ("premortem", "kill_criterion", "go_gate", "dissent_trigger")
VALID_GATE_STATUSES = ("armed", "passed", "triggered", "mitigated")

# Hindsight outcome of a ruling. "unclear" closes a review without counting toward any score.
OUTCOME_VALUES: Dict[str, float] = {"right": 1.0, "mixed": 0.5, "wrong": 0.0}
VALID_OUTCOME_VERDICTS = ("", *OUTCOME_VALUES, "unclear")
VALID_ADOPTED_OPTIONS = ("", "OPTION_A", "OPTION_B")
# Below this many scored decisions a seat's track record is too thin to compare with others.
MIN_TRACK_RECORD = 5
UNKNOWN_HOST = "unknown"

_DR_SESSION_RE = re.compile(r"\b(DR-\d{8}-[A-Z0-9]{4})\b")

ROSTER_CATALOG: List[Dict[str, Any]] = [
    {
        "key": "architect",
        "label": "First-Principles Architect",
        "short": "ARCHITECT",
        "kind": "core",
        "model_family": "gemini",
        "color": "#22d3ee",
        "focus": "Structural invariants, state boundaries, scalability, clean seams, long-term compounding.",
        "question": "Which invariant breaks at 10x scale or after 2 years of state evolution?",
    },
    {
        "key": "operator",
        "label": "Pragmatic Operator",
        "short": "OPERATOR",
        "kind": "core",
        "model_family": "gemini",
        "color": "#10b981",
        "focus": "Shipping velocity, operational simplicity, TCO, strangler-fig migrations, rollback speed.",
        "question": "What 20%-effort baseline captures 80% of value this week with zero new daemons?",
    },
    {
        "key": "contrarian",
        "label": "Red-Team Contrarian",
        "short": "RED-TEAM",
        "kind": "core",
        "model_family": "gemini",
        "color": "#f43f5e",
        "focus": "Fatal premise falsification, historical regressions, lock-in traps, zero-compromise pre-mortems.",
        "question": "Assume catastrophic failure in 6 months — which exact unchallenged premise killed it?",
    },
    {
        "key": "auditor",
        "label": "Epistemic & Evidence Auditor",
        "short": "EVIDENCE",
        "kind": "core",
        "model_family": "gemini",
        "color": "#f59e0b",
        "focus": "Primary-source verification, reference-class base rates, door boundary audits, falsifiable tests.",
        "question": "What is the historical base rate, which premise lacks primary proof, and what disproves it?",
    },
    {
        "key": "advocate",
        "label": "Principal & Human Advocate",
        "short": "ADVOCATE",
        "kind": "core",
        "model_family": "gemini",
        "color": "#a855f7",
        "focus": "Human ergonomics, cognitive load, workflow friction, day-to-day clarity over clever machinery.",
        "question": "Does this cut daily cognitive friction, or burden the human with new ceremony?",
    },
    {
        "key": "capital",
        "label": "Capital & ROI Allocator",
        "short": "CAPITAL",
        "kind": "specialist",
        "model_family": "gemini",
        "color": "#38bdf8",
        "focus": "Unit economics, quota/compute burn, capital preservation, asymmetric expected value.",
        "question": "What is the risk-adjusted ROI versus the best alternative use of quota, time, and capital?",
    },
    {
        "key": "statutory",
        "label": "Statutory & Privacy Counsel",
        "short": "STATUTORY",
        "kind": "specialist",
        "model_family": "gemini",
        "color": "#fb7185",
        "focus": "Legal compliance, CCPA/CPRA, contracts, PII/secret exposure, licensing, statutory liability.",
        "question": "What statutory, contractual, or privacy boundary creates irreversible exposure?",
    },
    {
        "key": "security",
        "label": "Security Threat Modeler",
        "short": "SECURITY",
        "kind": "specialist",
        "model_family": "gemini",
        "color": "#ef4444",
        "focus": "Trust boundaries, capability confinement, credential hygiene, injection/traversal blast radius.",
        "question": "How can untrusted input or a compromised leaf component escalate privilege across this seam?",
    },
    {
        "key": "scientific",
        "label": "Formal & Scientific Auditor",
        "short": "FORMAL",
        "kind": "specialist",
        "model_family": "gemini",
        "color": "#818cf8",
        "focus": "Mathematical soundness, formal proof hygiene, negative controls, non-vacuity, reproducibility.",
        "question": "Are the formal or empirical claims non-vacuous and backed by deterministic negative controls?",
    },
    {
        "key": "strategist",
        "label": "Second-Order Strategist",
        "short": "STRATEGY",
        "kind": "specialist",
        "model_family": "gemini",
        "color": "#c084fc",
        "focus": "Multi-year optionality, irreversible path-dependency, second-order ecosystem lock-in.",
        "question": "What doors does this open or permanently close 12 to 36 months from now?",
    },
    {
        "key": "claude-falsifier",
        "label": "Claude Falsifier (Prosecutor)",
        "short": "CL-FALSIFY",
        "kind": "claude",
        "model_family": "claude",
        "color": "#fb923c",
        "focus": "70% base-rate migration skepticism; line-level counterexamples; zero credit for gate-padded approval.",
        "question": "Which exact file:line coupling or <=50-LOC baseline falsifies the need for this proposal?",
    },
    {
        "key": "claude-code-surgeon",
        "label": "Claude Code Surgeon",
        "short": "CL-SURGEON",
        "kind": "claude",
        "model_family": "claude",
        "color": "#f97316",
        "focus": "Direct symbol-table, call-graph, and error-path verification via Read/Grep/Glob over prose claims.",
        "question": "Where do the live call graph, types, and error paths contradict the architectural summary?",
    },
    {
        "key": "claude-minimalist",
        "label": "Claude Subtractive Minimalist",
        "short": "CL-MINIMAL",
        "kind": "claude",
        "model_family": "claude",
        "color": "#34d399",
        "focus": "Net LOC/component deletion, operational tax reduction across dual hosts, deletion-first designs.",
        "question": "What can we delete or collapse instead of adding another table, flag, or daemon?",
    },
    {
        "key": "claude-formal-guardian",
        "label": "Claude Formal & TCB Guardian",
        "short": "CL-GUARDIAN",
        "kind": "claude",
        "model_family": "claude",
        "color": "#60a5fa",
        "focus": "Fail-closed types, OS/process sandboxes, path confinement, TCB minimization over prompt prose.",
        "question": "Which safety claim relies on prompt etiquette instead of a fail-closed code or OS boundary?",
    },
    {
        "key": "claude-shadow-arbiter",
        "label": "Claude Shadow Dissent Judge",
        "short": "CL-SHADOW",
        "kind": "claude",
        "model_family": "claude",
        "color": "#e879f9",
        "focus": "Cross-family Chairman bias check; audits anonymized R2 briefs + Borda scores for unrefuted dissent.",
        "question": "Which minority objection remained empirically unrefuted despite majority convergence?",
    },
]
ROSTER_BY_KEY: Dict[str, Dict[str, Any]] = {r["key"]: r for r in ROSTER_CATALOG}

# Secret redaction (constructed dynamically to avoid self-matching CI secret scanners)
_PRIV_KEY_PAT = "BEGIN " + "(?:OPENSSH|RSA|EC|DSA|PRIVATE)" + " PRIVATE KEY"
_SECRET_PATTERNS = [
    re.compile(r"ops_eyJ[A-Za-z0-9_-]{20,}"),
    re.compile(r"gh[opusr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"fmu1-[A-Za-z0-9_-]{10,}"),
    re.compile(r"aas_et/[A-Za-z0-9_-]{10,}"),
    re.compile(r"tskey-[A-Za-z0-9_-]{10,}"),
    re.compile(r"sk-(?:proj-|ant-[A-Za-z0-9_-]+-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"crsr_[0-9a-fA-F]{32,}"),
    re.compile(r"whsec_[A-Za-z0-9+/=_-]{20,}"),
    re.compile(r"agy_mcp_[A-Za-z0-9_-]{24,}"),
    re.compile(_PRIV_KEY_PAT + r"[\s\S]*?END [A-Z ]+PRIVATE KEY"),
]
_PRIVATE_TAG_RE = re.compile(r"<private>[\s\S]*?</private>", re.IGNORECASE)


def redact_secrets(text: str) -> str:
    if not text:
        return ""
    out = _PRIVATE_TAG_RE.sub("[REDACTED_PRIVATE]", str(text))
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED_SECRET]", out)
    return out


def utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def utc_date_compact() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d")


def _parse_utc_ts(ts_str: str) -> Optional[datetime]:
    s = str(ts_str or "").strip()
    if not s:
        return None
    s_clean = s.replace("T", " ").rstrip("Z")
    if "+" in s_clean[10:]:
        s_clean = s_clean[: s_clean.rfind("+")].strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s_clean[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def is_stale_active_session(status: str, updated_at: str, *, stale_after_hours: float = 6.0) -> bool:
    if str(status or "").strip().lower() != "active":
        return False
    dt = _parse_utc_ts(updated_at)
    if dt is None:
        return False
    age_hours = (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0
    return age_hours >= float(stale_after_hours)


def default_council_dir() -> Path:
    env_dir = os.environ.get("COUNCIL_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return (Path.home() / ".config" / "council").resolve()


def default_db_path(council_dir: Optional[Path] = None) -> Path:
    env_db = os.environ.get("COUNCIL_DB_PATH", "").strip()
    if env_db and council_dir is None:
        return Path(env_db).expanduser().resolve()
    base = council_dir or default_council_dir()
    return base / "ledger.db"


def detect_local_host() -> str:
    env_h = os.environ.get("COUNCIL_HOST", "").strip()
    if env_h:
        return env_h[:64]
    try:
        hn = socket.gethostname().split(".")[0].strip()
        if hn:
            return hn[:64]
    except Exception:
        pass
    return "local"


def stable_child_uid(prefix: str, session_id: str, seed_text: str) -> str:
    norm = re.sub(r"\s+", " ", (seed_text or "").strip().lower())
    digest = hashlib.sha256(f"{prefix}:{session_id}:{norm}".encode("utf-8")).hexdigest()[:12].upper()
    return f"{prefix}-{digest}"


def generate_session_id(title: str = "") -> str:
    seed = f"{title}:{uuid.uuid4().hex}".encode("utf-8")
    short = hashlib.sha256(seed).hexdigest()[:4].upper()
    return f"CNL-{utc_date_compact()}-{short}"


def _norm_enum(val: Any, valid: Tuple[str, ...], default: str) -> str:
    s = str(val or "").strip()
    if s in valid:
        return s
    low = s.lower()
    for v in valid:
        if v.lower() == low:
            return v
    return default


def _clamp_conf(val: Any) -> int:
    try:
        n = int(round(float(val)))
    except Exception:
        return 0
    return max(0, min(100, n))


def _clamp_prob(val: Any, default: float = 0.5) -> float:
    try:
        f = float(val)
    except Exception:
        f = default
    if f > 1.0:
        f = f / 100.0
    return round(max(0.01, min(0.99, f)), 4)


def _clamp_borda(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
    except Exception:
        return default
    return round(max(0.0, min(10.0, f)), 4)


def _json_str_list(val: Any) -> str:
    if isinstance(val, str):
        val_s = val.strip()
        if val_s.startswith("["):
            try:
                parsed = json.loads(val_s)
                if isinstance(parsed, list):
                    return json.dumps([redact_secrets(str(x)) for x in parsed if str(x).strip()], ensure_ascii=False)
            except Exception:
                pass
        return json.dumps([redact_secrets(val_s)] if val_s else [], ensure_ascii=False)
    if isinstance(val, (list, tuple)):
        return json.dumps([redact_secrets(str(x)) for x in val if str(x).strip()], ensure_ascii=False)
    return "[]"


def _parse_json_list(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x) for x in parsed if str(x).strip()]
        except Exception:
            pass
    return []


def extract_research_ids(*texts_or_lists: Any) -> List[str]:
    seen: List[str] = []
    for item in texts_or_lists:
        if not item:
            continue
        if isinstance(item, (list, tuple)):
            for sub in item:
                for m in _DR_SESSION_RE.findall(str(sub or "").upper()):
                    if m not in seen:
                        seen.append(m)
        else:
            s = str(item)
            if s.strip().startswith("["):
                for sub in _parse_json_list(s):
                    for m in _DR_SESSION_RE.findall(sub.upper()):
                        if m not in seen:
                            seen.append(m)
            else:
                for m in _DR_SESSION_RE.findall(s.upper()):
                    if m not in seen:
                        seen.append(m)
    return seen


def _conn_db_file(conn: sqlite3.Connection) -> Optional[Path]:
    try:
        for row in conn.execute("PRAGMA database_list").fetchall():
            if row[1] == "main" and row[2]:
                return Path(str(row[2])).resolve()
    except Exception:
        pass
    return None


def _default_deep_research_db_for_conn(conn: sqlite3.Connection) -> Optional[Path]:
    env_dr = os.environ.get("DEEP_RESEARCH_DB_PATH", "").strip()
    if env_dr:
        return Path(env_dr).expanduser().resolve()
    main_db = _conn_db_file(conn)
    if main_db is not None:
        # In production: ~/.config/council/ledger.db -> ~/.config/deep-research/ledger.db
        # In temp unit tests: <tmp>/council/ledger.db -> <tmp>/deep-research/ledger.db (zero prod leak)
        return main_db.parent.parent / "deep-research" / "ledger.db"
    return None


def _own_db_file(path: Path) -> str:
    """Owner-only database file. An existing one is never reopened: closing that handle would drop SQLite's locks."""
    if not path.exists():
        return private_file(path)
    for suffix in ("", "-wal", "-shm", "-journal"):
        _narrow(f"{path}{suffix}", 0o600)
    return str(path)


def connect_db(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = db_path or default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent == Path.home() / ".config" / "council":
        private_dir(path.parent)
    _own_db_file(path)
    conn = sqlite3.connect(str(path), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    ensure_schema(conn)
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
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
            tier TEXT NOT NULL DEFAULT 'standard',
            engine TEXT NOT NULL DEFAULT 'run_workflow',
            topology TEXT NOT NULL DEFAULT 'roundtable',
            phase TEXT NOT NULL DEFAULT 'convened',
            status TEXT NOT NULL DEFAULT 'active',
            door_type TEXT NOT NULL DEFAULT 'type2_reversible',
            model_policy TEXT NOT NULL DEFAULT 'inherit',
            verdict_headline TEXT NOT NULL DEFAULT '',
            verdict_stance TEXT NOT NULL DEFAULT '',
            confidence INTEGER NOT NULL DEFAULT 0,
            consensus_ratio TEXT NOT NULL DEFAULT '',
            runner_up_steelman TEXT NOT NULL DEFAULT '',
            minority_dissent_md TEXT NOT NULL DEFAULT '',
            moderator_cruxes_json TEXT NOT NULL DEFAULT '[]',
            research_session_ids_json TEXT NOT NULL DEFAULT '[]',
            execution_plan_md TEXT NOT NULL DEFAULT '',
            artifact_path TEXT NOT NULL DEFAULT '',
            conversation_id TEXT NOT NULL DEFAULT '',
            origin_host TEXT NOT NULL DEFAULT '',
            cortex_logged INTEGER NOT NULL DEFAULT 0,
            cortex_memory_id INTEGER DEFAULT NULL,
            cortex_memory_uuid TEXT NOT NULL DEFAULT '',
            review_date TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            outcome_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS seats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            seat_key TEXT NOT NULL,
            seat_label TEXT NOT NULL,
            seat_kind TEXT NOT NULL DEFAULT 'core',
            model_family TEXT NOT NULL DEFAULT 'gemini',
            status TEXT NOT NULL DEFAULT 'pending',
            borda_score REAL NOT NULL DEFAULT 0.0,
            r1_stance TEXT NOT NULL DEFAULT '',
            r1_confidence INTEGER NOT NULL DEFAULT 0,
            r1_conf_low INTEGER NOT NULL DEFAULT 0,
            r1_conf_high INTEGER NOT NULL DEFAULT 0,
            r1_thesis TEXT NOT NULL DEFAULT '',
            r1_brief_md TEXT NOT NULL DEFAULT '',
            r1_assumptions_json TEXT NOT NULL DEFAULT '[]',
            r1_premortem TEXT NOT NULL DEFAULT '',
            r1_evidence_json TEXT NOT NULL DEFAULT '[]',
            r2_stance TEXT NOT NULL DEFAULT '',
            r2_confidence INTEGER NOT NULL DEFAULT 0,
            r2_conf_low INTEGER NOT NULL DEFAULT 0,
            r2_conf_high INTEGER NOT NULL DEFAULT 0,
            r2_rankings_json TEXT NOT NULL DEFAULT '[]',
            r2_strongest_attack TEXT NOT NULL DEFAULT '',
            r2_concession TEXT NOT NULL DEFAULT '',
            r2_flip_condition TEXT NOT NULL DEFAULT '',
            r2_brief_md TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            UNIQUE(session_id, seat_key)
        );

        CREATE TABLE IF NOT EXISTS evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            uid TEXT NOT NULL DEFAULT '',
            source_kind TEXT NOT NULL DEFAULT 'local_code',
            title TEXT NOT NULL,
            claim TEXT NOT NULL,
            verification TEXT NOT NULL DEFAULT 'verified',
            citation TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS fault_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            uid TEXT NOT NULL DEFAULT '',
            topic TEXT NOT NULL,
            side_a_seats TEXT NOT NULL DEFAULT '',
            side_a_position TEXT NOT NULL DEFAULT '',
            side_b_seats TEXT NOT NULL DEFAULT '',
            side_b_position TEXT NOT NULL DEFAULT '',
            arbiter_ruling TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL DEFAULT 'high',
            resolved INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS kill_criteria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            uid TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'kill_criterion',
            owner_seat TEXT NOT NULL DEFAULT 'contrarian',
            condition_text TEXT NOT NULL,
            mitigation_text TEXT NOT NULL DEFAULT '',
            verify_cmd TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'armed',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS forecasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            uid TEXT NOT NULL DEFAULT '',
            event_text TEXT NOT NULL,
            probability REAL NOT NULL DEFAULT 0.5,
            conf_low REAL NOT NULL DEFAULT 0.0,
            conf_high REAL NOT NULL DEFAULT 0.0,
            horizon_date TEXT NOT NULL DEFAULT '',
            outcome INTEGER DEFAULT NULL,
            outcome_notes TEXT NOT NULL DEFAULT '',
            resolved_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS sessions_fts USING fts5(
            session_id UNINDEXED,
            title,
            question,
            verdict_headline,
            runner_up_steelman,
            execution_plan_md,
            tags,
            workspace,
            tokenize = 'porter unicode61'
        );

        CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_sessions_workspace ON sessions(workspace);
        CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);
        CREATE INDEX IF NOT EXISTS idx_seats_session ON seats(session_id);
        CREATE INDEX IF NOT EXISTS idx_evidence_session ON evidence(session_id);
        CREATE INDEX IF NOT EXISTS idx_faults_session ON fault_lines(session_id);
        CREATE INDEX IF NOT EXISTS idx_gates_session ON kill_criteria(session_id);
        CREATE INDEX IF NOT EXISTS idx_forecasts_session ON forecasts(session_id);
        """
    )
    # Idempotent additive Schema v2 -> v4 migrations (zero tombstones / zero network state)
    _additive_cols = [
        ("sessions", "origin_host", "TEXT NOT NULL DEFAULT ''"),
        ("sessions", "cortex_memory_uuid", "TEXT NOT NULL DEFAULT ''"),
        ("sessions", "topology", "TEXT NOT NULL DEFAULT 'roundtable'"),
        ("sessions", "research_session_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("sessions", "minority_dissent_md", "TEXT NOT NULL DEFAULT ''"),
        ("sessions", "moderator_cruxes_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("seats", "model_family", "TEXT NOT NULL DEFAULT 'gemini'"),
        ("seats", "borda_score", "REAL NOT NULL DEFAULT 0.0"),
        ("seats", "r1_conf_low", "INTEGER NOT NULL DEFAULT 0"),
        ("seats", "r1_conf_high", "INTEGER NOT NULL DEFAULT 0"),
        ("seats", "r2_conf_low", "INTEGER NOT NULL DEFAULT 0"),
        ("seats", "r2_conf_high", "INTEGER NOT NULL DEFAULT 0"),
        ("seats", "r2_rankings_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("evidence", "uid", "TEXT NOT NULL DEFAULT ''"),
        ("evidence", "updated_at", "TEXT NOT NULL DEFAULT ''"),
        ("fault_lines", "uid", "TEXT NOT NULL DEFAULT ''"),
        ("fault_lines", "updated_at", "TEXT NOT NULL DEFAULT ''"),
        ("kill_criteria", "uid", "TEXT NOT NULL DEFAULT ''"),
        ("kill_criteria", "verify_cmd", "TEXT NOT NULL DEFAULT ''"),
        # Schema v3 -> v4: hindsight scoring + provenance of each runnable command
        ("kill_criteria", "verify_cmd_host", "TEXT NOT NULL DEFAULT ''"),
        ("sessions", "outcome_verdict", "TEXT NOT NULL DEFAULT ''"),
        ("sessions", "outcome_scored_at", "TEXT NOT NULL DEFAULT ''"),
        ("sessions", "adopted_option", "TEXT NOT NULL DEFAULT ''"),
    ]
    for tbl, col, decl in _additive_cols:
        existing_cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {decl}")

    # Backfill empty child UIDs deterministically on existing rows
    now = utc_now_str()
    for r in conn.execute("SELECT id, session_id, title, claim FROM evidence WHERE uid = ''").fetchall():
        conn.execute(
            "UPDATE evidence SET uid = ?, updated_at = CASE WHEN updated_at = '' THEN ? ELSE updated_at END WHERE id = ?",
            (stable_child_uid("EV", r["session_id"], f"{r['title']}|{r['claim']}"), now, r["id"]),
        )
    for r in conn.execute("SELECT id, session_id, topic FROM fault_lines WHERE uid = ''").fetchall():
        conn.execute(
            "UPDATE fault_lines SET uid = ?, updated_at = CASE WHEN updated_at = '' THEN ? ELSE updated_at END WHERE id = ?",
            (stable_child_uid("FL", r["session_id"], r["topic"]), now, r["id"]),
        )
    for r in conn.execute("SELECT id, session_id, kind, condition_text FROM kill_criteria WHERE uid = ''").fetchall():
        conn.execute(
            "UPDATE kill_criteria SET uid = ? WHERE id = ?",
            (stable_child_uid("KC", r["session_id"], f"{r['kind']}|{r['condition_text']}"), r["id"]),
        )
    for r in conn.execute("SELECT id, session_id, event_text FROM forecasts WHERE uid = ''").fetchall():
        conn.execute(
            "UPDATE forecasts SET uid = ? WHERE id = ?",
            (stable_child_uid("FC", r["session_id"], r["event_text"]), r["id"]),
        )

    conn.execute(
        "UPDATE sessions SET origin_host = ? WHERE origin_host = ''",
        (detect_local_host(),),
    )
    conn.execute("UPDATE sessions SET topology = 'triad_vote' WHERE topology = '' AND tier = 'quick'")
    conn.execute("UPDATE sessions SET topology = 'roundtable' WHERE topology = ''")
    conn.execute(
        "UPDATE seats SET model_family = 'claude' WHERE (model_family = '' OR model_family = 'gemini') AND seat_key LIKE 'claude-%'"
    )
    conn.execute(
        "UPDATE seats SET model_family = 'claude' WHERE model_family = '' AND session_id IN (SELECT id FROM sessions WHERE engine = 'claude')"
    )
    conn.execute("UPDATE seats SET model_family = 'gemini' WHERE model_family = ''")

    # Auto-backfill DR-YYYYMMDD-XXXX references cited in existing session prompts
    for r in conn.execute(
        "SELECT id, title, question FROM sessions WHERE research_session_ids_json = '[]' AND (question LIKE '%DR-20%' OR title LIKE '%DR-20%')"
    ).fetchall():
        dr_ids = extract_research_ids(r["title"], r["question"])
        if dr_ids:
            conn.execute(
                "UPDATE sessions SET research_session_ids_json = ? WHERE id = ?",
                (json.dumps(dr_ids, ensure_ascii=False), r["id"]),
            )

    conn.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


def _sync_session_fts(conn: sqlite3.Connection, session_id: str) -> None:
    row = conn.execute(
        "SELECT id, title, question, verdict_headline, runner_up_steelman, execution_plan_md, tags, workspace "
        "FROM sessions WHERE id = ?",
        (session_id,),
    ).fetchone()
    conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (session_id,))
    if row is not None:
        conn.execute(
            "INSERT INTO sessions_fts (session_id, title, question, verdict_headline, runner_up_steelman, execution_plan_md, tags, workspace) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                row["title"],
                row["question"],
                row["verdict_headline"],
                row["runner_up_steelman"],
                row["execution_plan_md"],
                row["tags"],
                row["workspace"],
            ),
        )


def _infer_model_family(seat_key: str, explicit_family: Any, session_engine: str = "") -> str:
    if explicit_family is not None and str(explicit_family).strip():
        return _norm_enum(explicit_family, VALID_MODEL_FAMILIES, "gemini")
    meta = ROSTER_BY_KEY.get(seat_key, {})
    if seat_key.startswith("claude-") or meta.get("model_family") == "claude":
        return "claude"
    if str(session_engine or "").strip().lower() == "claude":
        return "claude"
    return str(meta.get("model_family") or "gemini")


def _upsert_seat_row(
    conn: sqlite3.Connection,
    session_id: str,
    seat: Dict[str, Any],
    now: str,
    *,
    session_engine: str = "",
) -> None:
    key = str(seat.get("seat_key") or seat.get("key") or "").strip().lower()
    if not key:
        return
    meta = ROSTER_BY_KEY.get(key, {})
    label = redact_secrets(str(seat.get("seat_label") or seat.get("label") or meta.get("label") or key.title()))
    default_kind = "claude" if key.startswith("claude-") else "core"
    kind = _norm_enum(seat.get("seat_kind") or seat.get("kind") or meta.get("kind") or default_kind, VALID_SEAT_KINDS, "specialist")

    existing = conn.execute(
        "SELECT * FROM seats WHERE session_id = ? AND seat_key = ?",
        (session_id, key),
    ).fetchone()

    def pick_str(field: str, alt: Optional[str] = None, default: str = "") -> str:
        if field in seat and seat[field] is not None:
            return redact_secrets(str(seat[field]))
        if alt and alt in seat and seat[alt] is not None:
            return redact_secrets(str(seat[alt]))
        if existing is not None and field in existing.keys():
            return str(existing[field])
        return default

    def pick_int(field: str, default: int = 0) -> int:
        if field in seat and seat[field] is not None:
            return _clamp_conf(seat[field])
        if existing is not None and field in existing.keys():
            return int(existing[field] or 0)
        return default

    if "model_family" in seat and seat["model_family"] is not None:
        model_family = _infer_model_family(key, seat["model_family"], session_engine)
    elif existing is not None and existing["model_family"]:
        model_family = str(existing["model_family"])
    else:
        model_family = _infer_model_family(key, None, session_engine)

    if "borda_score" in seat and seat["borda_score"] is not None:
        borda_score = _clamp_borda(seat["borda_score"])
    elif existing is not None:
        borda_score = float(existing["borda_score"] or 0.0)
    else:
        borda_score = 0.0

    r1_stance = _norm_enum(pick_str("r1_stance"), VALID_STANCES, "")
    r2_stance = _norm_enum(pick_str("r2_stance"), VALID_STANCES, "")
    r1_conf = pick_int("r1_confidence", 0)
    r2_conf = pick_int("r2_confidence", 0)
    r1_conf_low = pick_int("r1_conf_low", 0)
    r1_conf_high = pick_int("r1_conf_high", 0)
    r2_conf_low = pick_int("r2_conf_low", 0)
    r2_conf_high = pick_int("r2_conf_high", 0)

    raw_status = seat.get("status")
    if raw_status:
        status = _norm_enum(raw_status, VALID_SEAT_STATUSES, "pending")
    elif r2_stance or pick_str("r2_concession") or pick_str("r2_strongest_attack"):
        status = "r2_done"
    elif r1_stance or pick_str("r1_thesis"):
        status = "r1_done"
    elif existing is not None:
        status = str(existing["status"])
    else:
        status = "pending"

    r1_assump = (
        _json_str_list(seat.get("r1_assumptions") if "r1_assumptions" in seat else seat.get("r1_assumptions_json"))
        if ("r1_assumptions" in seat or "r1_assumptions_json" in seat)
        else (str(existing["r1_assumptions_json"]) if existing is not None else "[]")
    )
    r1_ev = (
        _json_str_list(seat.get("r1_evidence") if "r1_evidence" in seat else seat.get("r1_evidence_json"))
        if ("r1_evidence" in seat or "r1_evidence_json" in seat)
        else (str(existing["r1_evidence_json"]) if existing is not None else "[]")
    )
    r2_rank = (
        _json_str_list(seat.get("r2_rankings") if "r2_rankings" in seat else seat.get("r2_rankings_json"))
        if ("r2_rankings" in seat or "r2_rankings_json" in seat)
        else (str(existing["r2_rankings_json"]) if existing is not None else "[]")
    )

    conn.execute(
        """
        INSERT INTO seats (
            session_id, seat_key, seat_label, seat_kind, model_family, status, borda_score,
            r1_stance, r1_confidence, r1_conf_low, r1_conf_high, r1_thesis, r1_brief_md, r1_assumptions_json, r1_premortem, r1_evidence_json,
            r2_stance, r2_confidence, r2_conf_low, r2_conf_high, r2_rankings_json, r2_strongest_attack, r2_concession, r2_flip_condition, r2_brief_md,
            updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(session_id, seat_key) DO UPDATE SET
            seat_label=excluded.seat_label,
            seat_kind=excluded.seat_kind,
            model_family=excluded.model_family,
            status=excluded.status,
            borda_score=excluded.borda_score,
            r1_stance=excluded.r1_stance,
            r1_confidence=excluded.r1_confidence,
            r1_conf_low=excluded.r1_conf_low,
            r1_conf_high=excluded.r1_conf_high,
            r1_thesis=excluded.r1_thesis,
            r1_brief_md=excluded.r1_brief_md,
            r1_assumptions_json=excluded.r1_assumptions_json,
            r1_premortem=excluded.r1_premortem,
            r1_evidence_json=excluded.r1_evidence_json,
            r2_stance=excluded.r2_stance,
            r2_confidence=excluded.r2_confidence,
            r2_conf_low=excluded.r2_conf_low,
            r2_conf_high=excluded.r2_conf_high,
            r2_rankings_json=excluded.r2_rankings_json,
            r2_strongest_attack=excluded.r2_strongest_attack,
            r2_concession=excluded.r2_concession,
            r2_flip_condition=excluded.r2_flip_condition,
            r2_brief_md=excluded.r2_brief_md,
            updated_at=excluded.updated_at
        """,
        (
            session_id,
            key,
            label,
            kind,
            model_family,
            status,
            borda_score,
            r1_stance,
            r1_conf,
            r1_conf_low,
            r1_conf_high,
            pick_str("r1_thesis"),
            pick_str("r1_brief_md"),
            r1_assump,
            pick_str("r1_premortem"),
            r1_ev,
            r2_stance,
            r2_conf,
            r2_conf_low,
            r2_conf_high,
            r2_rank,
            pick_str("r2_strongest_attack"),
            pick_str("r2_concession"),
            pick_str("r2_flip_condition"),
            pick_str("r2_brief_md"),
            now,
        ),
    )


def _upsert_evidence_row(
    conn: sqlite3.Connection,
    session_id: str,
    ev: Dict[str, Any],
    now: str,
    *,
    default_kind: str = "local_code",
) -> bool:
    ev_title = redact_secrets(str(ev.get("title") or "").strip())
    ev_claim = redact_secrets(str(ev.get("claim") or "").strip())
    if not ev_title and not ev_claim:
        return False
    ev_uid = str(ev.get("uid") or "").strip() or stable_child_uid("EV", session_id, f"{ev_title}|{ev_claim}")
    kind = _norm_enum(ev.get("source_kind"), VALID_EVIDENCE_KINDS, default_kind)
    ver = _norm_enum(ev.get("verification"), VALID_VERIFICATIONS, "verified")
    cite = redact_secrets(str(ev.get("citation") or "").strip())
    created = str(ev.get("created_at") or now)
    updated = str(ev.get("updated_at") or now)

    existing = conn.execute(
        "SELECT id, updated_at FROM evidence WHERE session_id = ? AND uid = ?",
        (session_id, ev_uid),
    ).fetchone()
    if existing is not None:
        conn.execute(
            """
            UPDATE evidence
               SET source_kind = ?, title = ?, claim = ?, verification = ?, citation = ?, updated_at = ?
             WHERE id = ?
            """,
            (kind, ev_title or ev_claim[:72], ev_claim or ev_title, ver, cite, updated, existing["id"]),
        )
        return False
    conn.execute(
        """
        INSERT INTO evidence (session_id, uid, source_kind, title, claim, verification, citation, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (session_id, ev_uid, kind, ev_title or ev_claim[:72], ev_claim or ev_title, ver, cite, created, updated),
    )
    return True


def _upsert_forecast_row(
    conn: sqlite3.Connection,
    session_id: str,
    fc: Dict[str, Any],
    now: str,
) -> None:
    event_text = redact_secrets(str(fc.get("event_text") or fc.get("event") or "").strip())
    if not event_text:
        return
    fc_uid = str(fc.get("uid") or "").strip() or stable_child_uid("FC", session_id, event_text)
    prob = _clamp_prob(fc.get("probability", 0.5))
    conf_low = _clamp_prob(fc["conf_low"], prob) if fc.get("conf_low") is not None and float(fc.get("conf_low") or 0) > 0 else 0.0
    conf_high = _clamp_prob(fc["conf_high"], prob) if fc.get("conf_high") is not None and float(fc.get("conf_high") or 0) > 0 else 0.0
    horizon = redact_secrets(str(fc.get("horizon_date") or fc.get("due_date") or "").strip())
    raw_outcome = fc.get("outcome")
    outcome: Optional[int]
    if raw_outcome is None or raw_outcome == "":
        outcome = None
    elif isinstance(raw_outcome, bool):
        outcome = 1 if raw_outcome else 0
    else:
        try:
            oi = int(raw_outcome)
            outcome = 1 if oi >= 1 else (0 if oi == 0 else None)
        except Exception:
            outcome = None
    notes = redact_secrets(str(fc.get("outcome_notes") or "").strip())
    resolved_at = str(fc.get("resolved_at") or (now if outcome is not None else ""))

    existing = conn.execute(
        "SELECT * FROM forecasts WHERE session_id = ? AND uid = ?",
        (session_id, fc_uid),
    ).fetchone()
    if existing is not None:
        if existing["outcome"] is not None:
            # Once the answer is known, the original prediction is frozen so it cannot be improved in hindsight.
            event_text, horizon = existing["event_text"], existing["horizon_date"]
            prob, conf_low, conf_high = existing["probability"], existing["conf_low"], existing["conf_high"]
        conn.execute(
            """
            UPDATE forecasts
               SET event_text = ?, probability = ?, conf_low = ?, conf_high = ?, horizon_date = ?,
                   outcome = COALESCE(?, outcome), outcome_notes = CASE WHEN ? != '' THEN ? ELSE outcome_notes END,
                   resolved_at = CASE WHEN ? != '' THEN ? ELSE resolved_at END, updated_at = ?
             WHERE id = ?
            """,
            (event_text, prob, conf_low, conf_high, horizon, outcome, notes, notes, resolved_at, resolved_at, now, existing["id"]),
        )
    else:
        conn.execute(
            """
            INSERT INTO forecasts
                (session_id, uid, event_text, probability, conf_low, conf_high, horizon_date, outcome, outcome_notes, resolved_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, fc_uid, event_text, prob, conf_low, conf_high, horizon, outcome, notes, resolved_at, now, now),
        )


def hydrate_from_deep_research(
    conn: sqlite3.Connection,
    session_id: str,
    research_ids: Sequence[str],
    *,
    dr_db_path: Optional[Path] = None,
    max_claims_per_session: int = 16,
) -> Dict[str, int]:
    """
    Pure-local SQLite hydration from ~/.config/deep-research/ledger.db (Seam 1).
    Imports Grade A/B primary/academic/local_code claims, counter-evidence/risk claims,
    and unresolved conflicts into Council evidence[], and writes back council_session_id.
    Zero network calls.
    """
    clean_ids = extract_research_ids(list(research_ids))
    stats = {"sessions_matched": 0, "claims_imported": 0, "conflicts_imported": 0, "linked_back": 0}
    if not clean_ids:
        return stats
    path = dr_db_path or _default_deep_research_db_for_conn(conn)
    if path is None or not path.is_file():
        return stats

    now = utc_now_str()
    try:
        dr_conn = sqlite3.connect(str(path), timeout=5.0)
        dr_conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return stats

    try:
        tables = {r[0] for r in dr_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "sessions" not in tables:
            return stats
        for dr_id in clean_ids:
            s_row = dr_conn.execute("SELECT * FROM sessions WHERE id = ?", (dr_id,)).fetchone()
            if s_row is None:
                continue
            stats["sessions_matched"] += 1
            s_dict = dict(s_row)
            exec_sum = str(s_dict.get("executive_summary") or "").strip()
            if exec_sum:
                grade = str(s_dict.get("evidence_grade") or "A").strip()
                conf = int(s_dict.get("confidence") or 0)
                added = _upsert_evidence_row(
                    conn,
                    session_id,
                    {
                        "uid": stable_child_uid("EV", session_id, f"{dr_id}:summary"),
                        "source_kind": "deep_research",
                        "title": f"[{dr_id}] Dossier Summary (Grade {grade}, {conf}%)",
                        "claim": exec_sum[:1200],
                        "verification": "verified",
                        "citation": dr_id,
                    },
                    now,
                    default_kind="deep_research",
                )
                if added:
                    stats["claims_imported"] += 1

            if "claims" in tables:
                claim_rows = dr_conn.execute(
                    """
                    SELECT * FROM claims
                     WHERE session_id = ?
                       AND verification IN ('verified', 'contested', 'partial')
                       AND laundering_flag = 0
                     ORDER BY
                       CASE WHEN category IN ('counter_evidence', 'risk', 'contradiction') OR verification = 'contested' THEN 0 ELSE 1 END,
                       CASE WHEN source_tier IN ('primary', 'academic', 'local_code', 'official_docs') THEN 0 ELSE 1 END,
                       confidence DESC,
                       id ASC
                     LIMIT ?
                    """,
                    (dr_id, max(1, int(max_claims_per_session))),
                ).fetchall()
                for cr in claim_rows:
                    cd = dict(cr)
                    ctext = str(cd.get("claim_text") or "").strip()
                    if not ctext:
                        continue
                    cat = str(cd.get("category") or "fact").strip().lower()
                    urls = _parse_json_list(cd.get("source_urls_json"))
                    cite = urls[0] if urls else f"{dr_id}:{cd.get('track_key') or cd.get('source_tier') or 'claim'}"
                    ver = str(cd.get("verification") or "verified").lower()
                    if cat in ("counter_evidence", "risk") and ver == "verified":
                        title_prefix = f"[{dr_id} · COUNTER-EVIDENCE]"
                    else:
                        title_prefix = f"[{dr_id} · {cat.upper()}]"
                    c_uid_seed = str(cd.get("uid") or "") or ctext[:160]
                    added = _upsert_evidence_row(
                        conn,
                        session_id,
                        {
                            "uid": stable_child_uid("EV", session_id, f"{dr_id}:claim:{c_uid_seed}"),
                            "source_kind": "deep_research",
                            "title": f"{title_prefix} {ctext[:88]}",
                            "claim": ctext,
                            "verification": ver if ver in VALID_VERIFICATIONS else "verified",
                            "citation": cite,
                        },
                        now,
                        default_kind="deep_research",
                    )
                    if added:
                        stats["claims_imported"] += 1

            if "conflicts" in tables:
                conf_rows = dr_conn.execute(
                    "SELECT * FROM conflicts WHERE session_id = ? ORDER BY resolved ASC, id ASC LIMIT 8",
                    (dr_id,),
                ).fetchall()
                for cfr in conf_rows:
                    cfd = dict(cfr)
                    topic = str(cfd.get("topic") or "").strip()
                    if not topic:
                        continue
                    pos_a = str(cfd.get("position_a") or "").strip()
                    pos_b = str(cfd.get("position_b") or "").strip()
                    res_txt = str(cfd.get("resolution") or "").strip()
                    claim_body = f"Side A: {pos_a} | Side B: {pos_b}" + (f" | Resolution: {res_txt}" if res_txt else "")
                    added = _upsert_evidence_row(
                        conn,
                        session_id,
                        {
                            "uid": stable_child_uid("EV", session_id, f"{dr_id}:conflict:{topic}"),
                            "source_kind": "deep_research",
                            "title": f"[{dr_id} · CONFLICT] {topic[:88]}",
                            "claim": claim_body[:1200],
                            "verification": "verified" if cfd.get("resolved") else "contested",
                            "citation": f"{dr_id}#conflict",
                        },
                        now,
                        default_kind="deep_research",
                    )
                    if added:
                        stats["conflicts_imported"] += 1

            if "council_session_id" in s_dict.keys() and not str(s_dict.get("council_session_id") or "").strip():
                try:
                    cur = dr_conn.execute(
                        "UPDATE sessions SET council_session_id = ? WHERE id = ? AND (council_session_id = '' OR council_session_id IS NULL)",
                        (session_id, dr_id),
                    )
                    dr_conn.commit()
                    if cur.rowcount > 0:
                        stats["linked_back"] += 1
                except sqlite3.Error:
                    pass
    finally:
        dr_conn.close()
    return stats


def upsert_session(
    conn: sqlite3.Connection,
    *,
    session_id: Optional[str] = None,
    title: Optional[str] = None,
    question: Optional[str] = None,
    workspace: Optional[str] = None,
    tier: Optional[str] = None,
    engine: Optional[str] = None,
    topology: Optional[str] = None,
    phase: Optional[str] = None,
    status: Optional[str] = None,
    door_type: Optional[str] = None,
    model_policy: Optional[str] = None,
    conversation_id: Optional[str] = None,
    tags: Optional[str] = None,
    research_session_ids: Optional[Sequence[str]] = None,
    moderator_cruxes: Optional[Sequence[str]] = None,
    minority_dissent_md: Optional[str] = None,
    seats: Optional[List[Dict[str, Any]]] = None,
    evidence: Optional[List[Dict[str, Any]]] = None,
    replace_evidence: bool = False,
    hydrate_research: bool = True,
    dr_db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    now = utc_now_str()
    sid = str(session_id or "").strip()
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone() if sid else None
    if existing is not None and seats:
        _refuse_if_scored(existing)

    if existing is None:
        clean_title = redact_secrets(str(title or "").strip())
        clean_q = redact_secrets(str(question or "").strip())
        if not clean_title:
            clean_title = (clean_q[:78] + "...") if len(clean_q) > 80 else (clean_q or "Untitled Council Deliberation")
        if not sid:
            sid = generate_session_id(clean_title)
            while conn.execute("SELECT 1 FROM sessions WHERE id = ?", (sid,)).fetchone():
                sid = generate_session_id(clean_title)
        t_val = _norm_enum(tier, VALID_TIERS, "standard")
        default_engine = "swarm" if t_val == "swarm" else "run_workflow"
        e_val = _norm_enum(engine, VALID_ENGINES, default_engine)
        default_topo = "triad_vote" if t_val == "quick" else "roundtable"
        topo_val = _norm_enum(topology, VALID_TOPOLOGIES, default_topo)
        p_val = _norm_enum(phase, VALID_PHASES, "phase0_evidence")
        st_val = _norm_enum(status, VALID_SESSION_STATUSES, "active")
        d_val = _norm_enum(door_type, VALID_DOOR_TYPES, "type2_reversible")
        mp_val = redact_secrets(str(model_policy or "inherit").strip() or "inherit")
        ws_val = redact_secrets(str(workspace or "").strip())
        cid_val = redact_secrets(str(conversation_id or "").strip())
        tags_val = redact_secrets(str(tags or "").strip())
        dr_ids = extract_research_ids(research_session_ids, clean_title, clean_q)
        cruxes_json = _json_str_list(moderator_cruxes) if moderator_cruxes is not None else "[]"
        dissent_val = redact_secrets(str(minority_dissent_md or "").strip())
        conn.execute(
            """
            INSERT INTO sessions (
                id, title, question, workspace, tier, engine, topology, phase, status, door_type,
                model_policy, minority_dissent_md, moderator_cruxes_json, research_session_ids_json,
                conversation_id, origin_host, tags, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                clean_title,
                clean_q,
                ws_val,
                t_val,
                e_val,
                topo_val,
                p_val,
                st_val,
                d_val,
                mp_val,
                dissent_val,
                cruxes_json,
                json.dumps(dr_ids, ensure_ascii=False),
                cid_val,
                detect_local_host(),
                tags_val,
                now,
                now,
            ),
        )
        active_engine = e_val
    else:
        updates: Dict[str, Any] = {"updated_at": now}
        if title is not None and str(title).strip():
            updates["title"] = redact_secrets(str(title).strip())
        if question is not None:
            updates["question"] = redact_secrets(str(question).strip())
        if workspace is not None:
            updates["workspace"] = redact_secrets(str(workspace).strip())
        if tier is not None:
            updates["tier"] = _norm_enum(tier, VALID_TIERS, existing["tier"])
        if engine is not None:
            updates["engine"] = _norm_enum(engine, VALID_ENGINES, existing["engine"])
        if topology is not None:
            updates["topology"] = _norm_enum(topology, VALID_TOPOLOGIES, existing["topology"] or "roundtable")
        if phase is not None:
            updates["phase"] = _norm_enum(phase, VALID_PHASES, existing["phase"])
        if status is not None:
            updates["status"] = _norm_enum(status, VALID_SESSION_STATUSES, existing["status"])
        if door_type is not None:
            updates["door_type"] = _norm_enum(door_type, VALID_DOOR_TYPES, existing["door_type"])
        if model_policy is not None:
            updates["model_policy"] = redact_secrets(str(model_policy).strip() or existing["model_policy"])
        if conversation_id is not None:
            updates["conversation_id"] = redact_secrets(str(conversation_id).strip())
        if tags is not None:
            updates["tags"] = redact_secrets(str(tags).strip())
        if moderator_cruxes is not None:
            updates["moderator_cruxes_json"] = _json_str_list(moderator_cruxes)
        if minority_dissent_md is not None:
            updates["minority_dissent_md"] = redact_secrets(str(minority_dissent_md).strip())

        dr_ids = extract_research_ids(
            existing["research_session_ids_json"],
            research_session_ids,
            updates.get("title", existing["title"]),
            updates.get("question", existing["question"]),
        )
        if dr_ids:
            updates["research_session_ids_json"] = json.dumps(dr_ids, ensure_ascii=False)

        cols = ", ".join(f"{k} = ?" for k in updates.keys())
        conn.execute(f"UPDATE sessions SET {cols} WHERE id = ?", (*updates.values(), sid))
        active_engine = str(updates.get("engine") or existing["engine"])

    if seats:
        for seat in seats:
            if isinstance(seat, dict):
                _upsert_seat_row(conn, sid, seat, now, session_engine=active_engine)
            elif isinstance(seat, str) and seat.strip():
                _upsert_seat_row(conn, sid, {"seat_key": seat.strip()}, now, session_engine=active_engine)

    # Auto-upgrade engine provenance to 'bicameral' if both Gemini and Claude seats participate on run_workflow
    fams = {
        str(r[0])
        for r in conn.execute("SELECT DISTINCT model_family FROM seats WHERE session_id = ?", (sid,)).fetchall()
        if r[0]
    }
    if "claude" in fams and "gemini" in fams and active_engine == "run_workflow" and engine is None:
        conn.execute("UPDATE sessions SET engine = 'bicameral' WHERE id = ?", (sid,))

    if evidence is not None:
        if replace_evidence:
            conn.execute("DELETE FROM evidence WHERE session_id = ?", (sid,))
        for ev in evidence:
            if isinstance(ev, dict):
                _upsert_evidence_row(conn, sid, ev, now, default_kind="local_code")

    if hydrate_research and dr_ids:
        hydrate_from_deep_research(conn, sid, dr_ids, dr_db_path=dr_db_path)

    _sync_session_fts(conn, sid)
    conn.commit()
    return get_session_bundle(conn, sid)


def _refuse_if_scored(session_row: sqlite3.Row) -> None:
    """A scored ruling is history: rewriting its verdict, confidence or votes would falsify the score."""
    if session_row["outcome_verdict"]:
        raise ValueError(
            f"{session_row['id']} is already scored '{session_row['outcome_verdict']}'. Convene a new session, "
            "or clear outcome_verdict first if the score itself was a mistake."
        )


def record_verdict(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    title: Optional[str] = None,
    verdict_headline: str,
    verdict_stance: str,
    confidence: int,
    consensus_ratio: str = "",
    door_type: Optional[str] = None,
    topology: Optional[str] = None,
    engine: Optional[str] = None,
    runner_up_steelman: str = "",
    minority_dissent_md: str = "",
    moderator_cruxes: Optional[Sequence[str]] = None,
    research_session_ids: Optional[Sequence[str]] = None,
    execution_plan_md: str = "",
    artifact_path: str = "",
    review_date: str = "",
    tags: Optional[str] = None,
    seats: Optional[List[Dict[str, Any]]] = None,
    evidence: Optional[List[Dict[str, Any]]] = None,
    fault_lines: Optional[List[Dict[str, Any]]] = None,
    kill_criteria: Optional[List[Dict[str, Any]]] = None,
    forecasts: Optional[List[Dict[str, Any]]] = None,
    hydrate_research: bool = True,
    dr_db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    now = utc_now_str()
    sid = str(session_id or "").strip()
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    if existing is None:
        created = upsert_session(
            conn,
            session_id=sid or None,
            title=title or verdict_headline[:80],
            phase="decided",
            status="decided",
            door_type=door_type or "type2_reversible",
            topology=topology,
            engine=engine,
            research_session_ids=research_session_ids,
            hydrate_research=False,
        )
        sid = str(created["session"]["id"])
        existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    _refuse_if_scored(existing)

    stance_val = _norm_enum(verdict_stance, VALID_STANCES, "APPROVE_WITH_GATES")
    conf_val = _clamp_conf(confidence)
    door_val = _norm_enum(door_type, VALID_DOOR_TYPES, existing["door_type"]) if door_type else existing["door_type"]
    topo_val = _norm_enum(topology, VALID_TOPOLOGIES, existing["topology"] or "roundtable") if topology else (existing["topology"] or "roundtable")
    eng_val = _norm_enum(engine, VALID_ENGINES, existing["engine"]) if engine else existing["engine"]
    clean_title = redact_secrets(str(title).strip()) if title else existing["title"]
    clean_tags = redact_secrets(str(tags).strip()) if tags is not None else existing["tags"]
    dissent_val = (
        redact_secrets(str(minority_dissent_md).strip())
        if minority_dissent_md
        else str(existing["minority_dissent_md"] or "")
    )
    cruxes_val = (
        _json_str_list(moderator_cruxes)
        if moderator_cruxes is not None
        else str(existing["moderator_cruxes_json"] or "[]")
    )
    dr_ids = extract_research_ids(
        existing["research_session_ids_json"],
        research_session_ids,
        clean_title,
        existing["question"],
    )

    conn.execute(
        """
        UPDATE sessions SET
            title = ?,
            phase = 'decided',
            status = 'decided',
            door_type = ?,
            topology = ?,
            engine = ?,
            verdict_headline = ?,
            verdict_stance = ?,
            confidence = ?,
            consensus_ratio = ?,
            runner_up_steelman = ?,
            minority_dissent_md = ?,
            moderator_cruxes_json = ?,
            research_session_ids_json = ?,
            execution_plan_md = ?,
            artifact_path = ?,
            review_date = ?,
            tags = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (
            clean_title,
            door_val,
            topo_val,
            eng_val,
            redact_secrets(str(verdict_headline).strip()),
            stance_val,
            conf_val,
            redact_secrets(str(consensus_ratio or "").strip()),
            redact_secrets(str(runner_up_steelman or "").strip()),
            dissent_val,
            cruxes_val,
            json.dumps(dr_ids, ensure_ascii=False),
            redact_secrets(str(execution_plan_md or "").strip()),
            redact_secrets(str(artifact_path or "").strip()),
            redact_secrets(str(review_date or "").strip()),
            clean_tags,
            now,
            sid,
        ),
    )

    if seats:
        for seat in seats:
            if isinstance(seat, dict):
                _upsert_seat_row(conn, sid, seat, now, session_engine=eng_val)

    fams = {
        str(r[0])
        for r in conn.execute("SELECT DISTINCT model_family FROM seats WHERE session_id = ?", (sid,)).fetchall()
        if r[0]
    }
    if "claude" in fams and "gemini" in fams and eng_val == "run_workflow" and engine is None:
        conn.execute("UPDATE sessions SET engine = 'bicameral' WHERE id = ?", (sid,))

    if evidence:
        for ev in evidence:
            if isinstance(ev, dict):
                _upsert_evidence_row(conn, sid, ev, now, default_kind="deep_research")

    if hydrate_research and dr_ids:
        hydrate_from_deep_research(conn, sid, dr_ids, dr_db_path=dr_db_path)

    if fault_lines is not None:
        conn.execute("DELETE FROM fault_lines WHERE session_id = ?", (sid,))
        for fl in fault_lines:
            if not isinstance(fl, dict):
                continue
            topic = redact_secrets(str(fl.get("topic") or "").strip())
            if not topic:
                continue
            fl_uid = str(fl.get("uid") or "").strip() or stable_child_uid("FL", sid, topic)
            conn.execute(
                """
                INSERT INTO fault_lines
                    (session_id, uid, topic, side_a_seats, side_a_position, side_b_seats, side_b_position, arbiter_ruling, severity, resolved, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    fl_uid,
                    topic,
                    redact_secrets(str(fl.get("side_a_seats") or "").strip()),
                    redact_secrets(str(fl.get("side_a_position") or "").strip()),
                    redact_secrets(str(fl.get("side_b_seats") or "").strip()),
                    redact_secrets(str(fl.get("side_b_position") or "").strip()),
                    redact_secrets(str(fl.get("arbiter_ruling") or "").strip()),
                    _norm_enum(fl.get("severity"), VALID_SEVERITIES, "high"),
                    1 if fl.get("resolved", True) else 0,
                    now,
                ),
            )

    if kill_criteria is not None:
        conn.execute("DELETE FROM kill_criteria WHERE session_id = ?", (sid,))
        for kc in kill_criteria:
            if not isinstance(kc, dict):
                continue
            cond = redact_secrets(str(kc.get("condition_text") or kc.get("condition") or "").strip())
            if not cond:
                continue
            kc_kind = _norm_enum(kc.get("kind"), VALID_GATE_KINDS, "kill_criterion")
            kc_uid = str(kc.get("uid") or "").strip() or stable_child_uid("KC", sid, f"{kc_kind}|{cond}")
            verify_cmd = redact_secrets(str(kc.get("verify_cmd") or "").strip())
            conn.execute(
                """
                INSERT INTO kill_criteria (session_id, uid, kind, owner_seat, condition_text, mitigation_text, verify_cmd, verify_cmd_host, status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    kc_uid,
                    kc_kind,
                    redact_secrets(str(kc.get("owner_seat") or "contrarian").strip().lower()),
                    cond,
                    redact_secrets(str(kc.get("mitigation_text") or kc.get("mitigation") or "").strip()),
                    verify_cmd,
                    detect_local_host() if verify_cmd else "",
                    _norm_enum(kc.get("status"), VALID_GATE_STATUSES, "armed"),
                    now,
                ),
            )

    if forecasts is not None:
        for fc in forecasts:
            if isinstance(fc, dict):
                _upsert_forecast_row(conn, sid, fc, now)

    _sync_session_fts(conn, sid)
    conn.commit()
    return get_session_bundle(conn, sid)


def _update_child_row(
    conn: sqlite3.Connection,
    table: str,
    label: str,
    session_id: str,
    uid: Optional[str],
    row_id: Optional[int],
    sets: List[str],
    params: List[Any],
) -> None:
    """Update one gate or forecast by uid (preferred) or id, and fail loudly when nothing matches."""
    if uid and str(uid).strip():
        key, val = "uid", str(uid).strip()
    elif row_id is not None:
        key, val = "id", int(row_id)
    else:
        raise ValueError(f"{label}_uid is required to update a {label}")
    cur = conn.execute(
        f"UPDATE {table} SET {', '.join(sets)} WHERE {key} = ? AND session_id = ?",
        (*params, val, session_id),
    )
    if cur.rowcount == 0:
        conn.rollback()
        raise ValueError(f"No {label} {val} in session {session_id}")


def update_decision(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    status: Optional[str] = None,
    cortex_logged: Optional[bool] = None,
    cortex_memory_id: Optional[int] = None,
    cortex_memory_uuid: Optional[str] = None,
    review_date: Optional[str] = None,
    outcome_notes: Optional[str] = None,
    artifact_path: Optional[str] = None,
    minority_dissent_md: Optional[str] = None,
    gate_id: Optional[int] = None,
    gate_uid: Optional[str] = None,
    gate_status: Optional[str] = None,
    gate_verify_cmd: Optional[str] = None,
    forecast_id: Optional[int] = None,
    forecast_uid: Optional[str] = None,
    forecast_outcome: Optional[int] = None,
    clear_forecast_outcome: bool = False,
    forecast_notes: Optional[str] = None,
    void_forecast: bool = False,
    outcome_verdict: Optional[str] = None,
    adopted_option: Optional[str] = None,
) -> Dict[str, Any]:
    now = utc_now_str()
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if existing is None:
        raise ValueError(f"Unknown council session_id: {session_id}")

    updates: Dict[str, Any] = {"updated_at": now}
    if status is not None:
        st_norm = _norm_enum(status, VALID_SESSION_STATUSES, existing["status"])
        updates["status"] = st_norm
        if st_norm == "archived" and existing["phase"] != "decided":
            updates["phase"] = "archived"
    if cortex_logged is not None:
        updates["cortex_logged"] = 1 if cortex_logged else 0
    if cortex_memory_id is not None:
        updates["cortex_memory_id"] = int(cortex_memory_id)
        updates["cortex_logged"] = 1
    if cortex_memory_uuid is not None:
        updates["cortex_memory_uuid"] = redact_secrets(str(cortex_memory_uuid).strip())
        if updates["cortex_memory_uuid"]:
            updates["cortex_logged"] = 1
    if review_date is not None:
        updates["review_date"] = redact_secrets(str(review_date).strip())
    if outcome_notes is not None:
        updates["outcome_notes"] = redact_secrets(str(outcome_notes).strip())
    if artifact_path is not None:
        updates["artifact_path"] = redact_secrets(str(artifact_path).strip())
    if minority_dissent_md is not None:
        updates["minority_dissent_md"] = redact_secrets(str(minority_dissent_md).strip())

    if adopted_option is not None:
        option = str(adopted_option).strip().upper()
        if option not in VALID_ADOPTED_OPTIONS:
            raise ValueError(f"adopted_option must be OPTION_A or OPTION_B, not {adopted_option!r}")
        updates["adopted_option"] = option
    if outcome_verdict is not None:
        outcome = str(outcome_verdict).strip().lower()
        if outcome not in VALID_OUTCOME_VERDICTS:
            raise ValueError(f"outcome_verdict must be right, mixed, wrong or unclear, not {outcome_verdict!r}")
        if outcome and not existing["verdict_stance"]:
            raise ValueError(f"{session_id} has no recorded verdict to score")
        updates["outcome_verdict"] = outcome
        updates["outcome_scored_at"] = now
        if outcome and updates.get("status", existing["status"]) == "revisit_due":
            updates["status"] = "decided"

    cols = ", ".join(f"{k} = ?" for k in updates.keys())
    conn.execute(f"UPDATE sessions SET {cols} WHERE id = ?", (*updates.values(), session_id))

    if gate_status is not None or gate_verify_cmd is not None:
        g_sets: List[str] = ["updated_at = ?"]
        g_params: List[Any] = [now]
        if gate_status is not None:
            g_sets.append("status = ?")
            g_params.append(_norm_enum(gate_status, VALID_GATE_STATUSES, "armed"))
        if gate_verify_cmd is not None:
            g_sets.extend(["verify_cmd = ?", "verify_cmd_host = ?"])
            g_params.extend([redact_secrets(str(gate_verify_cmd).strip()), detect_local_host()])
        _update_child_row(conn, "kill_criteria", "gate", session_id, gate_uid, gate_id, g_sets, g_params)

    if forecast_outcome is not None or clear_forecast_outcome or void_forecast or forecast_notes is not None:
        f_sets: List[str] = ["updated_at = ?"]
        f_params: List[Any] = [now]
        if void_forecast:
            # Closed without an answer: resolved_at is set but outcome stays NULL, so it never enters a Brier score.
            f_sets.extend(["outcome = NULL", "resolved_at = ?"])
            f_params.append(now)
        elif clear_forecast_outcome:
            f_sets.extend(["outcome = NULL", "resolved_at = ''"])
        elif forecast_outcome is not None:
            oi = 1 if int(forecast_outcome) >= 1 else 0
            f_sets.extend(["outcome = ?", "resolved_at = ?"])
            f_params.extend([oi, now])
        if forecast_notes is not None:
            f_sets.append("outcome_notes = ?")
            f_params.append(redact_secrets(str(forecast_notes).strip()))
        _update_child_row(conn, "forecasts", "forecast", session_id, forecast_uid, forecast_id, f_sets, f_params)

    _sync_session_fts(conn, session_id)
    conn.commit()
    return get_session_bundle(conn, session_id)


def recover_stale_sessions(conn: sqlite3.Connection, *, stale_after_hours: float = 6.0) -> List[str]:
    """Mark orphaned active sessions older than stale_after_hours as archived so they never pollute active counts."""
    now = utc_now_str()
    recovered: List[str] = []
    for r in conn.execute("SELECT id, status, updated_at, outcome_notes FROM sessions WHERE status = 'active'").fetchall():
        if is_stale_active_session(r["status"], r["updated_at"], stale_after_hours=stale_after_hours):
            note = str(r["outcome_notes"] or "").strip()
            auto_note = f"[Auto-recovered stale active session after >={stale_after_hours:g}h idle on {now}]"
            merged_note = f"{note}\n{auto_note}".strip() if note else auto_note
            conn.execute(
                "UPDATE sessions SET status = 'archived', phase = 'archived', outcome_notes = ?, updated_at = ? WHERE id = ?",
                (merged_note, now, r["id"]),
            )
            recovered.append(str(r["id"]))
    if recovered:
        conn.commit()
    return recovered


def delete_session(conn: sqlite3.Connection, session_id: str) -> bool:
    cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (session_id,))
    conn.commit()
    return cur.rowcount > 0


def _enrich_seat(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    meta = ROSTER_BY_KEY.get(d["seat_key"], {})
    d["short"] = meta.get("short", d["seat_key"].upper()[:10])
    d["color"] = meta.get("color", "#fb923c" if d.get("model_family") == "claude" else "#6366f1")
    d["model_family"] = d.get("model_family") or meta.get("model_family") or ("claude" if d["seat_key"].startswith("claude-") else "gemini")
    d["borda_score"] = round(float(d.get("borda_score") or 0.0), 3)
    d["r1_assumptions"] = _parse_json_list(d.pop("r1_assumptions_json", "[]"))
    d["r1_evidence"] = _parse_json_list(d.pop("r1_evidence_json", "[]"))
    d["r2_rankings"] = _parse_json_list(d.pop("r2_rankings_json", "[]"))
    has_r2 = bool(d.get("r2_stance") or d.get("r2_confidence") or d.get("r2_concession"))
    d["has_r2"] = has_r2
    d["final_stance"] = d["r2_stance"] if d.get("r2_stance") else d.get("r1_stance", "")
    d["final_confidence"] = int(d["r2_confidence"]) if has_r2 and int(d.get("r2_confidence") or 0) > 0 else int(d.get("r1_confidence") or 0)
    d["final_conf_low"] = int(d.get("r2_conf_low") or 0) if has_r2 and int(d.get("r2_conf_low") or 0) > 0 else int(d.get("r1_conf_low") or 0)
    d["final_conf_high"] = int(d.get("r2_conf_high") or 0) if has_r2 and int(d.get("r2_conf_high") or 0) > 0 else int(d.get("r1_conf_high") or 0)
    d["confidence_delta"] = (
        (int(d["r2_confidence"]) - int(d["r1_confidence"]))
        if (has_r2 and int(d.get("r1_confidence") or 0) > 0 and int(d.get("r2_confidence") or 0) > 0)
        else 0
    )
    d["stance_shifted"] = bool(d.get("r1_stance") and d.get("r2_stance") and d["r1_stance"] != d["r2_stance"])
    return d


def _enrich_forecast(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    prob = float(d.get("probability") or 0.5)
    d["probability"] = round(prob, 4)
    if d.get("outcome") in (0, 1):
        d["outcome"] = int(d["outcome"])
        d["brier_component"] = round((prob - float(d["outcome"])) ** 2, 4)
    else:
        d["outcome"] = None
        d["brier_component"] = None
    d["voided"] = d["outcome"] is None and bool(d.get("resolved_at"))
    return d


def get_session_bundle(conn: sqlite3.Connection, session_id: str) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        raise ValueError(f"Session not found: {session_id}")
    sess = dict(row)
    sess["cortex_logged"] = bool(sess["cortex_logged"])
    sess["research_session_ids"] = _parse_json_list(sess.get("research_session_ids_json", "[]"))
    sess["moderator_cruxes"] = _parse_json_list(sess.get("moderator_cruxes_json", "[]"))
    sess["is_stale_active"] = is_stale_active_session(sess.get("status", ""), sess.get("updated_at", ""))

    seats = [
        _enrich_seat(r)
        for r in conn.execute(
            "SELECT * FROM seats WHERE session_id = ? ORDER BY CASE seat_kind WHEN 'core' THEN 0 WHEN 'claude' THEN 1 ELSE 2 END, id ASC",
            (session_id,),
        ).fetchall()
    ]
    evidence = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM evidence WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        ).fetchall()
    ]
    faults = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM fault_lines WHERE session_id = ? ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, id ASC",
            (session_id,),
        ).fetchall()
    ]
    for fl in faults:
        fl["resolved"] = bool(fl["resolved"])
    gates = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM kill_criteria WHERE session_id = ? ORDER BY CASE status WHEN 'triggered' THEN 0 WHEN 'armed' THEN 1 WHEN 'mitigated' THEN 2 ELSE 3 END, id ASC",
            (session_id,),
        ).fetchall()
    ]
    forecasts = [
        _enrich_forecast(r)
        for r in conn.execute(
            "SELECT * FROM forecasts WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        ).fetchall()
    ]

    r2_seats = [s for s in seats if s["has_r2"]]
    stance_flips = [s for s in r2_seats if s["stance_shifted"]]
    shifted = [s for s in r2_seats if s["stance_shifted"] or abs(s["confidence_delta"]) >= 5]
    mean_conf = (
        round(sum(s["final_confidence"] for s in seats if s["final_confidence"] > 0) / max(1, sum(1 for s in seats if s["final_confidence"] > 0)))
        if seats
        else 0
    )
    mean_delta = (
        round(sum(s["confidence_delta"] for s in r2_seats) / len(r2_seats), 2)
        if r2_seats
        else 0.0
    )
    borda_seats = [s for s in seats if float(s.get("borda_score") or 0.0) > 0]
    borda_leader = max(borda_seats, key=lambda x: float(x["borda_score"]))["seat_key"] if borda_seats else ""
    claude_cnt = sum(1 for s in seats if s.get("model_family") == "claude")
    gemini_cnt = sum(1 for s in seats if s.get("model_family") == "gemini")
    resolved_fcs = [f for f in forecasts if f["brier_component"] is not None]
    sess_brier = (
        round(sum(float(f["brier_component"]) for f in resolved_fcs) / len(resolved_fcs), 4)
        if resolved_fcs
        else None
    )
    has_dissent = bool(
        str(sess.get("minority_dissent_md") or "").strip()
        or any(g["kind"] == "dissent_trigger" for g in gates)
        or any(
            s["final_stance"] in ("REJECT", "PIVOT") and s["final_stance"] != sess.get("verdict_stance")
            for s in seats
            if s["final_stance"]
        )
    )

    return {
        "session": sess,
        "seats": seats,
        "evidence": evidence,
        "fault_lines": faults,
        "kill_criteria": gates,
        "forecasts": forecasts,
        "telemetry": {
            "seat_count": len(seats),
            "core_count": sum(1 for s in seats if s["seat_kind"] == "core"),
            "specialist_count": sum(1 for s in seats if s["seat_kind"] == "specialist"),
            "claude_seat_count": claude_cnt,
            "gemini_seat_count": gemini_cnt,
            "is_bicameral": bool(claude_cnt > 0 and gemini_cnt > 0),
            "evidence_count": len(evidence),
            "verified_evidence": sum(1 for e in evidence if e["verification"] == "verified"),
            "fault_count": len(faults),
            "gate_count": len(gates),
            "armed_gates": sum(1 for g in gates if g["status"] == "armed"),
            "triggered_gates": sum(1 for g in gates if g["status"] == "triggered"),
            "executable_gates": sum(1 for g in gates if str(g.get("verify_cmd") or "").strip()),
            "stance_flips": len(stance_flips),
            "belief_shifts": len(shifted),
            "mean_seat_confidence": mean_conf,
            "mean_confidence_delta": mean_delta,
            "borda_leader": borda_leader,
            "forecast_count": len(forecasts),
            "resolved_forecasts": len(resolved_fcs),
            "session_brier_score": sess_brier,
            "has_protected_dissent": has_dissent,
        },
    }


def _utc_today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# A decision is due when its revisit date has passed unscored, or a forecast deadline has passed unanswered.
# Reversed and superseded rulings stay in scope: skipping them would hide exactly the ones that went wrong.
_DUE_FORECAST_SQL = "f.outcome IS NULL AND f.resolved_at = '' AND f.horizon_date != '' AND f.horizon_date <= ?"
_DUE_SQL = f"""(
    s.status = 'revisit_due'
    OR (s.status IN ('decided', 'reversed', 'superseded') AND (
        (s.review_date != '' AND s.review_date <= ?
         AND (s.outcome_verdict = '' OR substr(s.outcome_scored_at, 1, 10) < s.review_date))
        OR EXISTS (SELECT 1 FROM forecasts f WHERE f.session_id = s.id AND {_DUE_FORECAST_SQL})
    ))
)"""


def count_reviews_due(conn: sqlite3.Connection) -> int:
    today = _utc_today()
    return int(conn.execute(f"SELECT COUNT(*) FROM sessions s WHERE {_DUE_SQL}", (today, today)).fetchone()[0])


def review_queue(conn: sqlite3.Connection, *, workspace: str = "", limit: int = 20) -> List[Dict[str, Any]]:
    """Past decisions that are ready to be scored, oldest obligation first, with everything needed to judge them."""
    today = _utc_today()
    local_host = detect_local_host()
    ws = workspace.strip()
    rows = conn.execute(
        f"""
        SELECT s.* FROM sessions s
         WHERE {_DUE_SQL} AND (? = '' OR lower(s.workspace) = lower(?))
         ORDER BY CASE WHEN s.review_date = '' THEN '9999' ELSE s.review_date END, s.created_at
         LIMIT ?
        """,
        (today, today, ws, ws, max(1, min(200, int(limit)))),
    ).fetchall()
    queue: List[Dict[str, Any]] = []
    for s in rows:
        due_forecasts = [
            {k: f[k] for k in ("uid", "event_text", "probability", "horizon_date")}
            for f in conn.execute(
                f"SELECT f.* FROM forecasts f WHERE f.session_id = ? AND {_DUE_FORECAST_SQL} ORDER BY f.horizon_date, f.id",
                (s["id"], today),
            ).fetchall()
        ]
        gates = []
        for g in conn.execute("SELECT * FROM kill_criteria WHERE session_id = ? ORDER BY id", (s["id"],)).fetchall():
            gate = {k: g[k] for k in ("uid", "kind", "condition_text", "status", "verify_cmd")}
            if g["verify_cmd"]:
                gate["verify_cmd_host"] = g["verify_cmd_host"] or UNKNOWN_HOST
                gate["written_on_this_machine"] = g["verify_cmd_host"] == local_host
            gates.append(gate)
        voted_options = conn.execute(
            "SELECT 1 FROM seats WHERE session_id = ? AND COALESCE(NULLIF(r2_stance, ''), r1_stance) LIKE 'OPTION_%' LIMIT 1",
            (s["id"],),
        ).fetchone()
        queue.append(
            {
                "session_id": s["id"],
                "title": s["title"],
                "workspace": s["workspace"],
                "status": s["status"],
                "verdict_headline": s["verdict_headline"],
                "verdict_stance": s["verdict_stance"],
                "confidence": s["confidence"],
                "decided_at": s["created_at"],
                "review_date": s["review_date"],
                "outcome_verdict": s["outcome_verdict"],
                "needs_adopted_option": bool(
                    voted_options and not s["adopted_option"] and not s["verdict_stance"].startswith("OPTION_")
                ),
                "due_forecasts": due_forecasts,
                "gates": gates,
            }
        )
    return queue


def _backed_ruling(seat_stance: str, verdict_stance: str, adopted_option: str = "") -> Optional[bool]:
    """Did this seat vote for what the council went on to do? None when the two votes are not comparable."""
    def norm(stance: str) -> str:
        return "APPROVE" if stance == "APPROVE_WITH_GATES" else stance

    go, stop = ("APPROVE", "OPTION_A", "OPTION_B"), ("REJECT", "PIVOT")
    seat = norm(seat_stance)
    rulings = [norm(v) for v in (adopted_option, verdict_stance) if v]
    if not seat or not rulings:
        return None
    if seat in rulings:
        return True
    for ruling in rulings:
        if (seat in go and ruling in stop) or (seat in stop and ruling in go):
            return False
        if seat.startswith("OPTION_") and ruling.startswith("OPTION_"):
            return False
    return None


def get_track_record(conn: sqlite3.Connection) -> Dict[str, Any]:
    """
    Score past rulings, and every seat's vote on them, against what actually happened.

    A ruling's confidence is read as the probability it was right. A seat that backed the ruling is held to its own
    confidence, and a seat that opposed it to the complement, so a confident dissenter gains when the ruling fails.
    """
    scored = conn.execute(
        "SELECT id, verdict_stance, confidence, adopted_option, outcome_verdict FROM sessions WHERE outcome_verdict != ''"
    ).fetchall()
    counts = {o: sum(1 for s in scored if s["outcome_verdict"] == o) for o in (*OUTCOME_VALUES, "unclear")}
    rated = {s["id"]: s for s in scored if s["outcome_verdict"] in OUTCOME_VALUES}
    with_conf = [(s["confidence"] / 100.0, OUTCOME_VALUES[s["outcome_verdict"]]) for s in rated.values() if s["confidence"] > 0]

    seats: Dict[str, Dict[str, Any]] = {}
    uncomparable = 0
    for row in conn.execute("SELECT * FROM seats").fetchall():
        ruling = rated.get(row["session_id"])
        if ruling is None:
            continue
        seat = _enrich_seat(row)
        backed = _backed_ruling(seat["final_stance"], ruling["verdict_stance"], ruling["adopted_option"])
        if backed is None or seat["final_confidence"] <= 0:
            uncomparable += 1
            continue
        actual = OUTCOME_VALUES[ruling["outcome_verdict"]]
        p_right = seat["final_confidence"] / 100.0 if backed else 1.0 - seat["final_confidence"] / 100.0
        rec = seats.setdefault(seat["seat_key"], {"scored_votes": 0, "clear_votes": 0, "correct_votes": 0, "_brier": 0.0})
        rec["scored_votes"] += 1
        rec["_brier"] += (p_right - actual) ** 2
        if actual != 0.5:
            rec["clear_votes"] += 1
            rec["correct_votes"] += int(backed == (actual == 1.0))
    for rec in seats.values():
        rec["vote_brier"] = round(rec.pop("_brier") / rec["scored_votes"], 4)
        rec["enough_history"] = rec["scored_votes"] >= MIN_TRACK_RECORD

    n = len(with_conf)
    stated = round(100.0 * sum(p for p, _ in with_conf) / n, 1) if n else None
    actual_pct = round(100.0 * sum(o for _, o in with_conf) / n, 1) if n else None
    return {
        "scored_decisions": len(rated),
        "outcomes": counts,
        "stated_confidence_pct": stated,
        "actual_success_pct": actual_pct,
        "overconfidence_pts": round(stated - actual_pct, 1) if n else None,
        "decision_brier": round(sum((p - o) ** 2 for p, o in with_conf) / n, 4) if n else None,
        "uncomparable_votes": uncomparable,
        "min_votes_to_compare": MIN_TRACK_RECORD,
        "seats": seats,
    }


def _build_fts_query(q: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]+", q.strip())
    if not tokens:
        return ""
    return " ".join(f'"{t}"*' for t in tokens[:10])


def query_sessions(
    conn: sqlite3.Connection,
    *,
    query: str = "",
    workspace: str = "",
    status: str = "",
    tier: str = "",
    topology: str = "",
    door_type: str = "",
    uncommitted_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> Dict[str, Any]:
    lim = max(1, min(200, int(limit)))
    off = max(0, int(offset))
    where: List[str] = []
    params: List[Any] = []

    fts_q = _build_fts_query(query)
    if fts_q:
        join_sql = "JOIN sessions_fts ON sessions_fts.session_id = s.id"
        where.append("sessions_fts MATCH ?")
        params.append(fts_q)
        order_sql = "ORDER BY bm25(sessions_fts), s.updated_at DESC"
    else:
        join_sql = ""
        order_sql = "ORDER BY s.updated_at DESC"

    if workspace.strip():
        where.append("lower(s.workspace) = lower(?)")
        params.append(workspace.strip())
    if status.strip():
        st_low = status.strip().lower()
        if st_low == "revisit_due":
            where.append(_DUE_SQL)
            params.extend([_utc_today()] * 2)
        else:
            where.append("lower(s.status) = lower(?)")
            params.append(status.strip())
    if tier.strip():
        where.append("lower(s.tier) = lower(?)")
        params.append(tier.strip())
    if topology.strip():
        where.append("lower(s.topology) = lower(?)")
        params.append(topology.strip())
    if door_type.strip():
        where.append("lower(s.door_type) = lower(?)")
        params.append(door_type.strip())
    if uncommitted_only:
        where.append("s.status = 'decided' AND s.cortex_logged = 0")

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    total = int(
        conn.execute(f"SELECT COUNT(*) FROM sessions s {join_sql} {where_sql}", params).fetchone()[0]
    )
    rows = conn.execute(
        f"""
        SELECT s.*,
            (SELECT COUNT(*) FROM seats st WHERE st.session_id = s.id) AS seat_count,
            (SELECT COUNT(*) FROM seats st WHERE st.session_id = s.id AND st.model_family = 'claude') AS claude_seat_count,
            (SELECT COUNT(*) FROM evidence ev WHERE ev.session_id = s.id) AS evidence_count,
            (SELECT COUNT(*) FROM fault_lines fl WHERE fl.session_id = s.id) AS fault_count,
            (SELECT COUNT(*) FROM kill_criteria kc WHERE kc.session_id = s.id) AS gate_count,
            (SELECT COUNT(*) FROM kill_criteria kc WHERE kc.session_id = s.id AND kc.status = 'triggered') AS triggered_gates,
            (SELECT COUNT(*) FROM forecasts fc WHERE fc.session_id = s.id) AS forecast_count
        FROM sessions s
        {join_sql}
        {where_sql}
        {order_sql}
        LIMIT ? OFFSET ?
        """,
        (*params, lim, off),
    ).fetchall()

    items = []
    for r in rows:
        d = dict(r)
        d["cortex_logged"] = bool(d["cortex_logged"])
        d["research_session_ids"] = _parse_json_list(d.get("research_session_ids_json", "[]"))
        d["is_stale_active"] = is_stale_active_session(d.get("status", ""), d.get("updated_at", ""))
        items.append(d)

    return {"total": total, "limit": lim, "offset": off, "items": items}


def get_calibration_stats(conn: sqlite3.Connection) -> Dict[str, Any]:
    total = int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
    decided = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'decided'").fetchone()[0])
    active = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'active'").fetchone()[0])
    type1 = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE door_type = 'type1_irreversible'").fetchone()[0])
    type2 = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE door_type = 'type2_reversible'").fetchone()[0])
    hybrid_cnt = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE door_type = 'hybrid'").fetchone()[0])
    uncommitted = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'decided' AND cortex_logged = 0").fetchone()[0])
    cortex_logged = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE cortex_logged = 1").fetchone()[0])
    avg_conf_row = conn.execute("SELECT AVG(confidence) FROM sessions WHERE confidence > 0").fetchone()
    avg_conf = round(float(avg_conf_row[0]), 1) if avg_conf_row and avg_conf_row[0] is not None else 0.0

    stale_active = sum(
        1
        for r in conn.execute("SELECT status, updated_at FROM sessions WHERE status = 'active'").fetchall()
        if is_stale_active_session(r["status"], r["updated_at"])
    )

    revisit_due = count_reviews_due(conn)

    tiers = {r[0]: int(r[1]) for r in conn.execute("SELECT tier, COUNT(*) FROM sessions GROUP BY tier").fetchall()}
    topologies = {r[0]: int(r[1]) for r in conn.execute("SELECT topology, COUNT(*) FROM sessions GROUP BY topology").fetchall()}
    engines = {r[0]: int(r[1]) for r in conn.execute("SELECT engine, COUNT(*) FROM sessions GROUP BY engine").fetchall()}
    stances = {
        r[0]: int(r[1])
        for r in conn.execute("SELECT verdict_stance, COUNT(*) FROM sessions WHERE verdict_stance != '' GROUP BY verdict_stance").fetchall()
    }
    workspaces = [
        {"workspace": r[0] or "(global)", "count": int(r[1])}
        for r in conn.execute("SELECT workspace, COUNT(*) FROM sessions GROUP BY workspace ORDER BY COUNT(*) DESC LIMIT 12").fetchall()
    ]

    r2_total = int(conn.execute("SELECT COUNT(*) FROM seats WHERE r2_confidence > 0 OR r2_stance != ''").fetchone()[0])
    r2_stance_flips = int(
        conn.execute(
            "SELECT COUNT(*) FROM seats WHERE r1_stance != '' AND r2_stance != '' AND r1_stance != r2_stance"
        ).fetchone()[0]
    )
    r2_shifted_legacy = int(
        conn.execute(
            "SELECT COUNT(*) FROM seats WHERE (r1_stance != '' AND r2_stance != '' AND r1_stance != r2_stance) "
            "OR (r1_confidence > 0 AND r2_confidence > 0 AND ABS(r2_confidence - r1_confidence) >= 5)"
        ).fetchone()[0]
    )
    stance_flip_pct = round((r2_stance_flips / r2_total) * 100.0, 1) if r2_total > 0 else 0.0
    belief_shift_pct = round((r2_shifted_legacy / r2_total) * 100.0, 1) if r2_total > 0 else 0.0

    inf_row = conn.execute(
        "SELECT AVG(r2_confidence - r1_confidence) FROM seats WHERE r1_confidence > 0 AND r2_confidence > 0"
    ).fetchone()
    mean_conf_inflation = round(float(inf_row[0]), 2) if inf_row and inf_row[0] is not None else 0.0

    unch_inf_row = conn.execute(
        "SELECT AVG(r2_confidence - r1_confidence) FROM seats "
        "WHERE r1_confidence > 0 AND r2_confidence > 0 AND r1_stance != '' AND r1_stance = r2_stance"
    ).fetchone()
    unchanged_stance_inflation = round(float(unch_inf_row[0]), 2) if unch_inf_row and unch_inf_row[0] is not None else 0.0
    conformity_warning = bool(r2_total >= 5 and unchanged_stance_inflation > 3.0 and stance_flip_pct < 20.0)

    # Dissent preservation: share of R1 non-unanimous decided sessions that preserved minority_dissent_md or a dissent_trigger gate
    non_unanimous_sessions = conn.execute(
        """
        SELECT s.id, s.minority_dissent_md,
               (SELECT COUNT(DISTINCT st.r1_stance) FROM seats st WHERE st.session_id = s.id AND st.r1_stance != '') AS r1_distinct,
               (SELECT COUNT(*) FROM kill_criteria kc WHERE kc.session_id = s.id AND kc.kind = 'dissent_trigger') AS dissent_gates
          FROM sessions s
         WHERE s.status = 'decided'
        """
    ).fetchall()
    contested_r1 = [r for r in non_unanimous_sessions if int(r["r1_distinct"] or 0) > 1]
    preserved_dissent = [
        r for r in contested_r1 if str(r["minority_dissent_md"] or "").strip() or int(r["dissent_gates"] or 0) > 0
    ]
    dissent_preservation_pct = (
        round((len(preserved_dissent) / len(contested_r1)) * 100.0, 1) if contested_r1 else 100.0
    )

    # Cross-family Gemini vs Claude divergence telemetry
    bicameral_rows = conn.execute(
        """
        SELECT session_id,
               GROUP_CONCAT(DISTINCT CASE WHEN model_family = 'gemini' THEN COALESCE(NULLIF(r2_stance,''), r1_stance) END) AS gem_stances,
               GROUP_CONCAT(DISTINCT CASE WHEN model_family = 'claude' THEN COALESCE(NULLIF(r2_stance,''), r1_stance) END) AS cl_stances
          FROM seats
         GROUP BY session_id
        HAVING SUM(CASE WHEN model_family = 'claude' THEN 1 ELSE 0 END) > 0
           AND SUM(CASE WHEN model_family = 'gemini' THEN 1 ELSE 0 END) > 0
        """
    ).fetchall()
    cross_family_sessions = len(bicameral_rows)
    diverged_bicameral = 0
    for br in bicameral_rows:
        g_set = {x for x in str(br["gem_stances"] or "").split(",") if x}
        c_set = {x for x in str(br["cl_stances"] or "").split(",") if x}
        if g_set and c_set and g_set != c_set:
            diverged_bicameral += 1
    cross_family_divergence_pct = (
        round((diverged_bicameral / cross_family_sessions) * 100.0, 1) if cross_family_sessions > 0 else 0.0
    )

    seat_activity = [
        {
            "seat_key": r["seat_key"],
            "seat_label": r["seat_label"],
            "model_family": r["model_family"] or ("claude" if str(r["seat_key"]).startswith("claude-") else "gemini"),
            "runs": int(r["runs"]),
            "avg_conf": round(float(r["avg_conf"] or 0), 1),
            "avg_delta": round(float(r["avg_delta"] or 0), 1),
            "avg_borda": round(float(r["avg_borda"] or 0), 3),
            "flip_rate_pct": round((int(r["flips"] or 0) / max(1, int(r["r2_runs"] or 0))) * 100.0, 1)
            if int(r["r2_runs"] or 0) > 0
            else 0.0,
        }
        for r in conn.execute(
            """
            SELECT seat_key,
                   MAX(seat_label) AS seat_label,
                   MAX(model_family) AS model_family,
                   COUNT(*) AS runs,
                   SUM(CASE WHEN r2_stance != '' OR r2_confidence > 0 THEN 1 ELSE 0 END) AS r2_runs,
                   SUM(CASE WHEN r1_stance != '' AND r2_stance != '' AND r1_stance != r2_stance THEN 1 ELSE 0 END) AS flips,
                   AVG(CASE WHEN r2_confidence > 0 THEN r2_confidence ELSE r1_confidence END) AS avg_conf,
                   AVG(CASE WHEN r1_confidence > 0 AND r2_confidence > 0 THEN r2_confidence - r1_confidence ELSE 0 END) AS avg_delta,
                   AVG(CASE WHEN borda_score > 0 THEN borda_score ELSE NULL END) AS avg_borda
            FROM seats
            GROUP BY seat_key
            ORDER BY runs DESC
            """
        ).fetchall()
    ]

    gates_summary = {
        r[0]: int(r[1])
        for r in conn.execute("SELECT status, COUNT(*) FROM kill_criteria GROUP BY status").fetchall()
    }
    total_gates = sum(gates_summary.values())
    armed_gates = int(gates_summary.get("armed", 0))
    armed_gate_ratio_pct = round((armed_gates / total_gates) * 100.0, 1) if total_gates > 0 else 0.0
    exec_gates_cnt = int(
        conn.execute("SELECT COUNT(*) FROM kill_criteria WHERE TRIM(verify_cmd) != ''").fetchone()[0]
    )

    # Brier calibration telemetry
    fc_rows = conn.execute("SELECT probability, outcome, resolved_at FROM forecasts").fetchall()
    forecasts_voided = sum(1 for r in fc_rows if r["outcome"] is None and r["resolved_at"])
    forecasts_total = len(fc_rows)
    resolved_fc = [(float(r["probability"]), int(r["outcome"])) for r in fc_rows if r["outcome"] in (0, 1)]
    forecasts_resolved = len(resolved_fc)
    brier_score = (
        round(sum((p - float(o)) ** 2 for p, o in resolved_fc) / forecasts_resolved, 4)
        if forecasts_resolved > 0
        else None
    )
    bucket_defs = [
        ("0-20%", 0.0, 0.2),
        ("20-40%", 0.2, 0.4),
        ("40-60%", 0.4, 0.6),
        ("60-80%", 0.6, 0.8),
        ("80-100%", 0.8, 1.01),
    ]
    brier_buckets: List[Dict[str, Any]] = []
    for label, lo, hi in bucket_defs:
        pts = [(p, o) for p, o in resolved_fc if lo <= p < hi]
        brier_buckets.append(
            {
                "bucket": label,
                "count": len(pts),
                "mean_pred_pct": round((sum(p for p, _ in pts) / len(pts)) * 100.0, 1) if pts else None,
                "actual_rate_pct": round((sum(o for _, o in pts) / len(pts)) * 100.0, 1) if pts else None,
            }
        )

    return {
        "total_sessions": total,
        "decided_sessions": decided,
        "active_sessions": active,
        "stale_active_sessions": stale_active,
        "type1_count": type1,
        "type2_count": type2,
        "hybrid_count": hybrid_cnt,
        "uncommitted_cortex": uncommitted,
        "cortex_logged": cortex_logged,
        "revisit_due": revisit_due,
        "avg_confidence": avg_conf,
        "belief_shift_pct": belief_shift_pct,
        "stance_flip_pct": stance_flip_pct,
        "r2_seats_evaluated": r2_total,
        "r2_seats_shifted": r2_shifted_legacy,
        "r2_stance_flips": r2_stance_flips,
        "mean_confidence_inflation": mean_conf_inflation,
        "unchanged_stance_inflation": unchanged_stance_inflation,
        "conformity_warning": conformity_warning,
        "dissent_preservation_pct": dissent_preservation_pct,
        "cross_family_sessions": cross_family_sessions,
        "cross_family_divergence_pct": cross_family_divergence_pct,
        "tiers": tiers,
        "topologies": topologies,
        "engines": engines,
        "stances": stances,
        "workspaces": workspaces,
        "seat_activity": seat_activity,
        "gates": gates_summary,
        "armed_gate_ratio_pct": armed_gate_ratio_pct,
        "executable_gates_count": exec_gates_cnt,
        "forecasts_total": forecasts_total,
        "forecasts_resolved": forecasts_resolved,
        "forecasts_voided": forecasts_voided,
        "brier_score": brier_score,
        "brier_buckets": brier_buckets,
        "track_record": get_track_record(conn),
    }


def export_snapshot(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Pure-local CRDT-friendly JSON snapshot exporter (invoked by cortex_sync.py; zero network code)."""
    sessions = [dict(r) for r in conn.execute("SELECT * FROM sessions ORDER BY created_at ASC, id ASC").fetchall()]
    seats = [dict(r) for r in conn.execute("SELECT * FROM seats ORDER BY session_id ASC, id ASC").fetchall()]
    evidence = [dict(r) for r in conn.execute("SELECT * FROM evidence ORDER BY session_id ASC, id ASC").fetchall()]
    fault_lines = [dict(r) for r in conn.execute("SELECT * FROM fault_lines ORDER BY session_id ASC, id ASC").fetchall()]
    kill_criteria = [dict(r) for r in conn.execute("SELECT * FROM kill_criteria ORDER BY session_id ASC, id ASC").fetchall()]
    forecasts = [dict(r) for r in conn.execute("SELECT * FROM forecasts ORDER BY session_id ASC, id ASC").fetchall()]
    for tbl_rows in (seats, evidence, fault_lines, kill_criteria, forecasts):
        for row in tbl_rows:
            row.pop("id", None)
    return {
        "schema_version": SCHEMA_VERSION,
        "exported_at": utc_now_str(),
        "origin_host": detect_local_host(),
        "sessions": sessions,
        "seats": seats,
        "evidence": evidence,
        "fault_lines": fault_lines,
        "kill_criteria": kill_criteria,
        "forecasts": forecasts,
    }


_SEAT_STATUS_RANK = {"error": 0, "pending": 1, "deliberating": 2, "r1_done": 3, "r2_done": 4}
_SESSION_STATUS_RANK = {"active": 1, "archived": 2, "revisit_due": 3, "decided": 4, "superseded": 4, "reversed": 4}


def _session_rank(row: Any) -> int:
    """Archiving or flagging a recorded ruling is a later edit of it, so it ranks with `decided` and the newest wins."""
    status = str(row["status"])
    if status in ("archived", "revisit_due") and str(row["verdict_stance"] or ""):
        status = "decided"
    return _SESSION_STATUS_RANK.get(status, 0)


def _synced_cmd_host(gate: Dict[str, Any], payload: Dict[str, Any]) -> str:
    """Label a verify_cmd that arrived by sync. A snapshot can never vouch that a command was written on this machine."""
    host = redact_secrets(str(gate.get("verify_cmd_host") or payload.get("origin_host") or "").strip())[:64]
    return host if host and host != detect_local_host() else UNKNOWN_HOST


def merge_snapshot(conn: sqlite3.Connection, payload: Dict[str, Any]) -> Dict[str, int]:
    """Lossless, idempotent CRDT-style merge of an exported Council ledger snapshot (zero network code)."""
    stats = {
        "sessions_added": 0,
        "sessions_updated": 0,
        "seats_upserted": 0,
        "evidence_upserted": 0,
        "fault_lines_upserted": 0,
        "gates_upserted": 0,
        "forecasts_upserted": 0,
    }
    if not isinstance(payload, dict):
        return stats

    touched_sessions: set[str] = set()
    for s in payload.get("sessions") or []:
        if not isinstance(s, dict):
            continue
        sid = str(s.get("id") or "").strip()
        title = redact_secrets(str(s.get("title") or "").strip())
        if not sid or not title:
            continue
        cur = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        inc_upd = str(s.get("updated_at") or s.get("created_at") or utc_now_str())
        inc_crt = str(s.get("created_at") or inc_upd)
        if cur is None:
            conn.execute(
                """
                INSERT INTO sessions (
                    id, title, question, workspace, tier, engine, topology, phase, status, door_type,
                    model_policy, verdict_headline, verdict_stance, confidence, consensus_ratio,
                    runner_up_steelman, minority_dissent_md, moderator_cruxes_json, research_session_ids_json,
                    execution_plan_md, artifact_path, conversation_id, origin_host,
                    cortex_logged, cortex_memory_id, cortex_memory_uuid, review_date, tags, outcome_notes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    title,
                    redact_secrets(str(s.get("question") or "")),
                    redact_secrets(str(s.get("workspace") or "")),
                    _norm_enum(s.get("tier"), VALID_TIERS, "standard"),
                    _norm_enum(s.get("engine"), VALID_ENGINES, "run_workflow"),
                    _norm_enum(s.get("topology"), VALID_TOPOLOGIES, "roundtable"),
                    _norm_enum(s.get("phase"), VALID_PHASES, "convened"),
                    _norm_enum(s.get("status"), VALID_SESSION_STATUSES, "active"),
                    _norm_enum(s.get("door_type"), VALID_DOOR_TYPES, "type2_reversible"),
                    redact_secrets(str(s.get("model_policy") or "inherit")),
                    redact_secrets(str(s.get("verdict_headline") or "")),
                    _norm_enum(s.get("verdict_stance"), VALID_STANCES, ""),
                    _clamp_conf(s.get("confidence", 0)),
                    redact_secrets(str(s.get("consensus_ratio") or "")),
                    redact_secrets(str(s.get("runner_up_steelman") or "")),
                    redact_secrets(str(s.get("minority_dissent_md") or "")),
                    _json_str_list(s.get("moderator_cruxes_json") or "[]"),
                    _json_str_list(s.get("research_session_ids_json") or "[]"),
                    redact_secrets(str(s.get("execution_plan_md") or "")),
                    redact_secrets(str(s.get("artifact_path") or "")),
                    redact_secrets(str(s.get("conversation_id") or "")),
                    redact_secrets(str(s.get("origin_host") or detect_local_host())),
                    1 if s.get("cortex_logged") else 0,
                    int(s["cortex_memory_id"]) if s.get("cortex_memory_id") is not None else None,
                    redact_secrets(str(s.get("cortex_memory_uuid") or "")),
                    redact_secrets(str(s.get("review_date") or "")),
                    redact_secrets(str(s.get("tags") or "")),
                    redact_secrets(str(s.get("outcome_notes") or "")),
                    inc_crt,
                    inc_upd,
                ),
            )
            stats["sessions_added"] += 1
            touched_sessions.add(sid)
        else:
            cur_rank = _session_rank(cur)
            inc_status = _norm_enum(s.get("status"), VALID_SESSION_STATUSES, cur["status"])
            inc_rank = _session_rank({"status": inc_status, "verdict_stance": s.get("verdict_stance")})
            # Never regress a decided session back to active; prefer decided over orphaned active, else newer updated_at
            inc_wins = (inc_rank > cur_rank) or (inc_rank == cur_rank and inc_upd > str(cur["updated_at"] or ""))
            merged_cortex = 1 if (cur["cortex_logged"] or s.get("cortex_logged")) else 0
            merged_mem_id = cur["cortex_memory_id"] if cur["cortex_memory_id"] is not None else s.get("cortex_memory_id")
            merged_mem_uuid = str(cur["cortex_memory_uuid"] or s.get("cortex_memory_uuid") or "")
            inc_notes = redact_secrets(str(s.get("outcome_notes") or ""))
            best_notes = inc_notes if len(inc_notes) > len(str(cur["outcome_notes"] or "")) else str(cur["outcome_notes"] or "")
            if inc_wins or merged_cortex != int(cur["cortex_logged"]) or best_notes != str(cur["outcome_notes"] or ""):
                win = s if inc_wins else dict(cur)
                conn.execute(
                    """
                    UPDATE sessions SET
                        title = ?, question = ?, workspace = ?, tier = ?, engine = ?, topology = ?,
                        phase = ?, status = ?, door_type = ?, model_policy = ?,
                        verdict_headline = ?, verdict_stance = ?, confidence = ?, consensus_ratio = ?,
                        runner_up_steelman = ?, minority_dissent_md = ?, moderator_cruxes_json = ?,
                        research_session_ids_json = ?, execution_plan_md = ?, artifact_path = ?,
                        cortex_logged = ?, cortex_memory_id = ?, cortex_memory_uuid = ?,
                        review_date = ?, tags = ?, outcome_notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        redact_secrets(str(win.get("title") or cur["title"])),
                        redact_secrets(str(win.get("question") or cur["question"])),
                        redact_secrets(str(win.get("workspace") or cur["workspace"])),
                        _norm_enum(win.get("tier"), VALID_TIERS, cur["tier"]),
                        _norm_enum(win.get("engine"), VALID_ENGINES, cur["engine"]),
                        _norm_enum(win.get("topology"), VALID_TOPOLOGIES, cur["topology"] or "roundtable"),
                        _norm_enum(win.get("phase"), VALID_PHASES, cur["phase"]),
                        _norm_enum(win.get("status"), VALID_SESSION_STATUSES, cur["status"]),
                        _norm_enum(win.get("door_type"), VALID_DOOR_TYPES, cur["door_type"]),
                        redact_secrets(str(win.get("model_policy") or cur["model_policy"])),
                        redact_secrets(str(win.get("verdict_headline") or cur["verdict_headline"])),
                        _norm_enum(win.get("verdict_stance"), VALID_STANCES, cur["verdict_stance"]),
                        _clamp_conf(win.get("confidence") or cur["confidence"]),
                        redact_secrets(str(win.get("consensus_ratio") or cur["consensus_ratio"])),
                        redact_secrets(str(win.get("runner_up_steelman") or cur["runner_up_steelman"])),
                        redact_secrets(str(win.get("minority_dissent_md") or cur["minority_dissent_md"])),
                        _json_str_list(win.get("moderator_cruxes_json") or cur["moderator_cruxes_json"]),
                        _json_str_list(
                            extract_research_ids(cur["research_session_ids_json"], s.get("research_session_ids_json"))
                        ),
                        redact_secrets(str(win.get("execution_plan_md") or cur["execution_plan_md"])),
                        redact_secrets(str(win.get("artifact_path") or cur["artifact_path"])),
                        merged_cortex,
                        int(merged_mem_id) if merged_mem_id is not None else None,
                        redact_secrets(merged_mem_uuid),
                        redact_secrets(str(win.get("review_date") or cur["review_date"])),
                        redact_secrets(str(win.get("tags") or cur["tags"])),
                        best_notes,
                        max(str(cur["updated_at"] or ""), inc_upd),
                        sid,
                    ),
                )
                stats["sessions_updated"] += 1
                touched_sessions.add(sid)

        # Hindsight scoring merges on its own clock: the latest score (or un-score) wins on every host.
        inc_scored_at = str(s.get("outcome_scored_at") or "")
        inc_outcome = str(s.get("outcome_verdict") or "")
        if inc_scored_at and inc_outcome in VALID_OUTCOME_VERDICTS:
            scored = conn.execute(
                "UPDATE sessions SET outcome_verdict = ?, outcome_scored_at = ? WHERE id = ? AND outcome_scored_at < ?",
                (inc_outcome, inc_scored_at, sid, inc_scored_at),
            )
            if scored.rowcount and sid not in touched_sessions:
                stats["sessions_updated"] += 1
                touched_sessions.add(sid)
        inc_option = _norm_enum(s.get("adopted_option"), VALID_ADOPTED_OPTIONS, "")
        if inc_option:
            conn.execute(
                "UPDATE sessions SET adopted_option = ? WHERE id = ? AND (adopted_option = '' OR outcome_scored_at = ?)",
                (inc_option, sid, inc_scored_at or "-"),
            )

    known_sids = {str(r[0]) for r in conn.execute("SELECT id FROM sessions").fetchall()}

    for st in payload.get("seats") or []:
        if not isinstance(st, dict):
            continue
        sid = str(st.get("session_id") or "").strip()
        skey = str(st.get("seat_key") or "").strip().lower()
        if sid not in known_sids or not skey:
            continue
        cur_st = conn.execute("SELECT status, updated_at FROM seats WHERE session_id = ? AND seat_key = ?", (sid, skey)).fetchone()
        inc_st_rank = _SEAT_STATUS_RANK.get(str(st.get("status") or ""), 0)
        cur_st_rank = _SEAT_STATUS_RANK.get(str(cur_st["status"]), 0) if cur_st else -1
        inc_upd = str(st.get("updated_at") or utc_now_str())
        if cur_st is None or inc_st_rank > cur_st_rank or (inc_st_rank == cur_st_rank and inc_upd > str(cur_st["updated_at"] or "")):
            _upsert_seat_row(conn, sid, st, inc_upd)
            stats["seats_upserted"] += 1

    for ev in payload.get("evidence") or []:
        if not isinstance(ev, dict):
            continue
        sid = str(ev.get("session_id") or "").strip()
        if sid not in known_sids:
            continue
        ev_uid = str(ev.get("uid") or "").strip() or stable_child_uid("EV", sid, f"{ev.get('title','')}|{ev.get('claim','')}")
        cur_ev = conn.execute("SELECT updated_at FROM evidence WHERE session_id = ? AND uid = ?", (sid, ev_uid)).fetchone()
        inc_upd = str(ev.get("updated_at") or ev.get("created_at") or utc_now_str())
        if cur_ev is None or inc_upd > str(cur_ev["updated_at"] or ""):
            ev_copy = dict(ev, uid=ev_uid)
            _upsert_evidence_row(conn, sid, ev_copy, inc_upd)
            stats["evidence_upserted"] += 1

    for fl in payload.get("fault_lines") or []:
        if not isinstance(fl, dict):
            continue
        sid = str(fl.get("session_id") or "").strip()
        topic = redact_secrets(str(fl.get("topic") or "").strip())
        if sid not in known_sids or not topic:
            continue
        fl_uid = str(fl.get("uid") or "").strip() or stable_child_uid("FL", sid, topic)
        inc_upd = str(fl.get("updated_at") or utc_now_str())
        cur_fl = conn.execute("SELECT id, updated_at FROM fault_lines WHERE session_id = ? AND uid = ?", (sid, fl_uid)).fetchone()
        if cur_fl is None:
            conn.execute(
                """
                INSERT INTO fault_lines
                    (session_id, uid, topic, side_a_seats, side_a_position, side_b_seats, side_b_position, arbiter_ruling, severity, resolved, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    fl_uid,
                    topic,
                    redact_secrets(str(fl.get("side_a_seats") or "")),
                    redact_secrets(str(fl.get("side_a_position") or "")),
                    redact_secrets(str(fl.get("side_b_seats") or "")),
                    redact_secrets(str(fl.get("side_b_position") or "")),
                    redact_secrets(str(fl.get("arbiter_ruling") or "")),
                    _norm_enum(fl.get("severity"), VALID_SEVERITIES, "high"),
                    1 if fl.get("resolved", True) else 0,
                    inc_upd,
                ),
            )
            stats["fault_lines_upserted"] += 1
        elif inc_upd > str(cur_fl["updated_at"] or ""):
            conn.execute(
                """
                UPDATE fault_lines
                   SET topic = ?, side_a_seats = ?, side_a_position = ?, side_b_seats = ?, side_b_position = ?,
                       arbiter_ruling = ?, severity = ?, resolved = ?, updated_at = ?
                 WHERE id = ?
                """,
                (
                    topic,
                    redact_secrets(str(fl.get("side_a_seats") or "")),
                    redact_secrets(str(fl.get("side_a_position") or "")),
                    redact_secrets(str(fl.get("side_b_seats") or "")),
                    redact_secrets(str(fl.get("side_b_position") or "")),
                    redact_secrets(str(fl.get("arbiter_ruling") or "")),
                    _norm_enum(fl.get("severity"), VALID_SEVERITIES, "high"),
                    1 if fl.get("resolved", True) else 0,
                    inc_upd,
                    cur_fl["id"],
                ),
            )
            stats["fault_lines_upserted"] += 1

    for kc in payload.get("kill_criteria") or []:
        if not isinstance(kc, dict):
            continue
        sid = str(kc.get("session_id") or "").strip()
        cond = redact_secrets(str(kc.get("condition_text") or "").strip())
        if sid not in known_sids or not cond:
            continue
        kc_kind = _norm_enum(kc.get("kind"), VALID_GATE_KINDS, "kill_criterion")
        kc_uid = str(kc.get("uid") or "").strip() or stable_child_uid("KC", sid, f"{kc_kind}|{cond}")
        inc_upd = str(kc.get("updated_at") or utc_now_str())
        cur_kc = conn.execute("SELECT id, updated_at, verify_cmd, verify_cmd_host FROM kill_criteria WHERE session_id = ? AND uid = ?", (sid, kc_uid)).fetchone()
        vcmd = redact_secrets(str(kc.get("verify_cmd") or "").strip())
        if cur_kc is None:
            conn.execute(
                """
                INSERT INTO kill_criteria (session_id, uid, kind, owner_seat, condition_text, mitigation_text, verify_cmd, verify_cmd_host, status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    kc_uid,
                    kc_kind,
                    redact_secrets(str(kc.get("owner_seat") or "contrarian").lower()),
                    cond,
                    redact_secrets(str(kc.get("mitigation_text") or "")),
                    vcmd,
                    _synced_cmd_host(kc, payload) if vcmd else "",
                    _norm_enum(kc.get("status"), VALID_GATE_STATUSES, "armed"),
                    inc_upd,
                ),
            )
            stats["gates_upserted"] += 1
        elif inc_upd <= str(cur_kc["updated_at"] or ""):
            # An older copy may supply a missing command, but never undo a newer status or wording.
            if vcmd and not str(cur_kc["verify_cmd"] or ""):
                conn.execute(
                    "UPDATE kill_criteria SET verify_cmd = ?, verify_cmd_host = ? WHERE id = ?",
                    (vcmd, _synced_cmd_host(kc, payload), cur_kc["id"]),
                )
                stats["gates_upserted"] += 1
        else:
            cmd_changed = bool(vcmd) and vcmd != str(cur_kc["verify_cmd"] or "")
            conn.execute(
                """
                UPDATE kill_criteria
                   SET kind = ?, owner_seat = ?, condition_text = ?, mitigation_text = ?,
                       verify_cmd = CASE WHEN ? != '' THEN ? ELSE verify_cmd END,
                       verify_cmd_host = ?,
                       status = ?, updated_at = ?
                 WHERE id = ?
                """,
                (
                    kc_kind,
                    redact_secrets(str(kc.get("owner_seat") or "contrarian").lower()),
                    cond,
                    redact_secrets(str(kc.get("mitigation_text") or "")),
                    vcmd,
                    vcmd,
                    _synced_cmd_host(kc, payload) if cmd_changed else cur_kc["verify_cmd_host"],
                    _norm_enum(kc.get("status"), VALID_GATE_STATUSES, "armed"),
                    max(str(cur_kc["updated_at"] or ""), inc_upd),
                    cur_kc["id"],
                ),
            )
            stats["gates_upserted"] += 1

    for fc in payload.get("forecasts") or []:
        if not isinstance(fc, dict):
            continue
        sid = str(fc.get("session_id") or "").strip()
        if sid not in known_sids:
            continue
        fc_uid = str(fc.get("uid") or "").strip() or stable_child_uid("FC", sid, str(fc.get("event_text") or ""))
        inc_upd = str(fc.get("updated_at") or fc.get("created_at") or utc_now_str())
        cur_fc = conn.execute(
            "SELECT updated_at, outcome, resolved_at FROM forecasts WHERE session_id = ? AND uid = ?", (sid, fc_uid)
        ).fetchone()
        newer = cur_fc is None or inc_upd > str(cur_fc["updated_at"] or "")
        # A set `resolved_at` without an outcome means "voided"; an older answer must not bring the forecast back.
        unanswered = cur_fc is not None and cur_fc["outcome"] is None and not cur_fc["resolved_at"]
        if newer or (unanswered and fc.get("outcome") in (0, 1)):
            _upsert_forecast_row(conn, sid, dict(fc, uid=fc_uid), inc_upd)
            if fc.get("outcome") is None and fc.get("resolved_at"):
                conn.execute("UPDATE forecasts SET outcome = NULL WHERE session_id = ? AND uid = ?", (sid, fc_uid))
            stats["forecasts_upserted"] += 1

    for sid in touched_sessions:
        _sync_session_fts(conn, sid)
    conn.commit()
    return stats


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Council Decision Ledger local SQLite maintenance & snapshot CLI.")
    parser.add_argument("--db", default=None, help="Optional override path for ledger.db.")
    parser.add_argument("--export-snapshot", action="store_true", help="Export full ledger snapshot as JSON.")
    parser.add_argument("--merge-snapshot", metavar="FILE", default=None, help="Merge JSON snapshot file into ledger.db.")
    parser.add_argument("--out", metavar="FILE", default=None, help="Output file path for --export-snapshot (default stdout).")
    parser.add_argument("--recover-stale", type=float, nargs="?", const=6.0, default=None, help="Archive active sessions idle >= HOURS (default 6).")
    ns = parser.parse_args(argv)

    db_path = Path(ns.db).expanduser().resolve() if ns.db else None
    conn = connect_db(db_path)
    try:
        if ns.recover_stale is not None:
            recovered = recover_stale_sessions(conn, stale_after_hours=float(ns.recover_stale))
            print(json.dumps({"ok": True, "recovered": recovered}, ensure_ascii=False))
            return 0
        if ns.merge_snapshot:
            in_path = Path(ns.merge_snapshot).expanduser().resolve()
            payload = json.loads(in_path.read_text(encoding="utf-8"))
            res = merge_snapshot(conn, payload)
            print(json.dumps({"ok": True, **res}, ensure_ascii=False))
            return 0
        if ns.export_snapshot:
            snap = export_snapshot(conn)
            raw = json.dumps(snap, ensure_ascii=False)
            if ns.out:
                Path(ns.out).expanduser().resolve().write_text(raw + "\n", encoding="utf-8")
            else:
                sys.stdout.write(raw + "\n")
            return 0
        print(json.dumps(get_calibration_stats(conn), indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
