#!/usr/bin/env python3
"""
Executive Council & Decision Ledger — Pure Python 3.9+ stdlib SQLite WAL + FTS5 Engine.

Stores structured multi-agent council deliberations, seat R1->R2 belief trajectories,
Phase 0 evidence dossiers, fault-line arbitration rulings, pre-mortem & kill-criteria
gates, and calibration analytics in ~/.config/council/ledger.db (override via COUNCIL_DIR
or COUNCIL_DB_PATH). Zero external dependencies.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = 2

VALID_TIERS = ("quick", "deep", "swarm")
VALID_ENGINES = ("run_workflow", "swarm", "hybrid")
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
)
VALID_SEAT_STATUSES = ("pending", "deliberating", "r1_done", "r2_done", "error")
VALID_EVIDENCE_KINDS = ("cortex", "local_code", "deep_research", "tie_breaker", "user_constraint")
VALID_VERIFICATIONS = ("verified", "partial", "contested", "unverified")
VALID_SEVERITIES = ("critical", "high", "medium", "low")
VALID_GATE_KINDS = ("premortem", "kill_criterion", "go_gate", "dissent_trigger")
VALID_GATE_STATUSES = ("armed", "passed", "triggered", "mitigated")

ROSTER_CATALOG: List[Dict[str, Any]] = [
    {
        "key": "architect",
        "label": "First-Principles Architect",
        "short": "ARCHITECT",
        "kind": "core",
        "color": "#22d3ee",
        "focus": "Structural invariants, scalability, clean abstractions, long-term compounding.",
        "question": "What breaks at 10x scale or after 2 years of compounding?",
    },
    {
        "key": "operator",
        "label": "Pragmatic Operator",
        "short": "OPERATOR",
        "kind": "core",
        "color": "#10b981",
        "focus": "Shipping velocity, simplicity, leverage, TCO and maintenance burden.",
        "question": "What is the 20% move that captures 80% of value this week?",
    },
    {
        "key": "contrarian",
        "label": "Red-Team Contrarian",
        "short": "RED-TEAM",
        "kind": "core",
        "color": "#f43f5e",
        "focus": "Pre-mortem failure modes, adversarial security, lock-in traps, hidden costs.",
        "question": "Assume this failed catastrophically in 6 months — what killed it?",
    },
    {
        "key": "auditor",
        "label": "Epistemic & Evidence Auditor",
        "short": "EVIDENCE",
        "kind": "core",
        "color": "#f59e0b",
        "focus": "Primary-source verification, base rates, falsifiability, opportunity cost.",
        "question": "Which premise is unverified, and what empirical test would disprove it?",
    },
    {
        "key": "advocate",
        "label": "Principal & Human Advocate",
        "short": "ADVOCATE",
        "kind": "core",
        "color": "#a855f7",
        "focus": "Human ergonomics, cognitive load, alignment with actual goals and joy of use.",
        "question": "Will the principal actually enjoy living with this, or is it clever over-engineering?",
    },
    {
        "key": "capital",
        "label": "Capital & ROI Allocator",
        "short": "CAPITAL",
        "kind": "specialist",
        "color": "#38bdf8",
        "focus": "Unit economics, compute burn, capital preservation, asymmetric expected value.",
        "question": "What is the risk-adjusted ROI versus the best alternative use of time and capital?",
    },
    {
        "key": "statutory",
        "label": "Statutory & Privacy Counsel",
        "short": "STATUTORY",
        "kind": "specialist",
        "color": "#fb7185",
        "focus": "Legal compliance, CCPA/CPRA, contracts, PII exposure, licensing, liability.",
        "question": "What legal, contractual, or privacy boundary could bite back later?",
    },
    {
        "key": "security",
        "label": "Security Threat Modeler",
        "short": "SECURITY",
        "kind": "specialist",
        "color": "#ef4444",
        "focus": "Trust boundaries, auth surfaces, credential hygiene, blast radius containment.",
        "question": "How would a motivated adversary exploit or pivot through this design?",
    },
    {
        "key": "scientific",
        "label": "Formal & Scientific Auditor",
        "short": "FORMAL",
        "kind": "specialist",
        "color": "#818cf8",
        "focus": "Mathematical soundness, formal proof hygiene, experimental controls, reproducibility.",
        "question": "Are the claims formally sound, non-vacuous, and backed by negative controls?",
    },
    {
        "key": "strategist",
        "label": "Second-Order Strategist",
        "short": "STRATEGY",
        "kind": "specialist",
        "color": "#c084fc",
        "focus": "Multi-year optionality, irreversible path-dependency, second-order ecosystem effects.",
        "question": "What doors does this open or permanently close 12 to 36 months from now?",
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
    if isinstance(val, list):
        return json.dumps([redact_secrets(str(x)) for x in val if str(x).strip()], ensure_ascii=False)
    return "[]"


def _parse_json_list(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw]
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except Exception:
            pass
    return []


def connect_db(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = db_path or default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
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
            tier TEXT NOT NULL DEFAULT 'deep',
            engine TEXT NOT NULL DEFAULT 'run_workflow',
            phase TEXT NOT NULL DEFAULT 'convened',
            status TEXT NOT NULL DEFAULT 'active',
            door_type TEXT NOT NULL DEFAULT 'type2_reversible',
            model_policy TEXT NOT NULL DEFAULT 'inherit',
            verdict_headline TEXT NOT NULL DEFAULT '',
            verdict_stance TEXT NOT NULL DEFAULT '',
            confidence INTEGER NOT NULL DEFAULT 0,
            consensus_ratio TEXT NOT NULL DEFAULT '',
            runner_up_steelman TEXT NOT NULL DEFAULT '',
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
            status TEXT NOT NULL DEFAULT 'pending',
            r1_stance TEXT NOT NULL DEFAULT '',
            r1_confidence INTEGER NOT NULL DEFAULT 0,
            r1_thesis TEXT NOT NULL DEFAULT '',
            r1_brief_md TEXT NOT NULL DEFAULT '',
            r1_assumptions_json TEXT NOT NULL DEFAULT '[]',
            r1_premortem TEXT NOT NULL DEFAULT '',
            r1_evidence_json TEXT NOT NULL DEFAULT '[]',
            r2_stance TEXT NOT NULL DEFAULT '',
            r2_confidence INTEGER NOT NULL DEFAULT 0,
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
            status TEXT NOT NULL DEFAULT 'armed',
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
        """
    )
    # Idempotent additive local-hygiene migration for pre-v2 databases (zero tombstones / zero network state)
    _additive_cols = [
        ("sessions", "origin_host", "TEXT NOT NULL DEFAULT ''"),
        ("sessions", "cortex_memory_uuid", "TEXT NOT NULL DEFAULT ''"),
        ("evidence", "uid", "TEXT NOT NULL DEFAULT ''"),
        ("evidence", "updated_at", "TEXT NOT NULL DEFAULT ''"),
        ("fault_lines", "uid", "TEXT NOT NULL DEFAULT ''"),
        ("fault_lines", "updated_at", "TEXT NOT NULL DEFAULT ''"),
        ("kill_criteria", "uid", "TEXT NOT NULL DEFAULT ''"),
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
    conn.execute(
        "UPDATE sessions SET origin_host = ? WHERE origin_host = ''",
        (detect_local_host(),),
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


def _upsert_seat_row(conn: sqlite3.Connection, session_id: str, seat: Dict[str, Any], now: str) -> None:
    key = str(seat.get("seat_key") or seat.get("key") or "").strip().lower()
    if not key:
        return
    meta = ROSTER_BY_KEY.get(key, {})
    label = redact_secrets(str(seat.get("seat_label") or seat.get("label") or meta.get("label") or key.title()))
    kind = str(seat.get("seat_kind") or seat.get("kind") or meta.get("kind") or "core").strip().lower()
    if kind not in ("core", "specialist"):
        kind = "specialist"

    existing = conn.execute(
        "SELECT * FROM seats WHERE session_id = ? AND seat_key = ?",
        (session_id, key),
    ).fetchone()

    def pick_str(field: str, alt: Optional[str] = None, default: str = "") -> str:
        if field in seat and seat[field] is not None:
            return redact_secrets(str(seat[field]))
        if alt and alt in seat and seat[alt] is not None:
            return redact_secrets(str(seat[alt]))
        if existing is not None:
            return str(existing[field])
        return default

    def pick_int(field: str, default: int = 0) -> int:
        if field in seat and seat[field] is not None:
            return _clamp_conf(seat[field])
        if existing is not None:
            return int(existing[field])
        return default

    r1_stance = _norm_enum(pick_str("r1_stance"), VALID_STANCES, "")
    r2_stance = _norm_enum(pick_str("r2_stance"), VALID_STANCES, "")
    r1_conf = pick_int("r1_confidence", 0)
    r2_conf = pick_int("r2_confidence", 0)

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

    conn.execute(
        """
        INSERT INTO seats (
            session_id, seat_key, seat_label, seat_kind, status,
            r1_stance, r1_confidence, r1_thesis, r1_brief_md, r1_assumptions_json, r1_premortem, r1_evidence_json,
            r2_stance, r2_confidence, r2_strongest_attack, r2_concession, r2_flip_condition, r2_brief_md,
            updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(session_id, seat_key) DO UPDATE SET
            seat_label=excluded.seat_label,
            seat_kind=excluded.seat_kind,
            status=excluded.status,
            r1_stance=excluded.r1_stance,
            r1_confidence=excluded.r1_confidence,
            r1_thesis=excluded.r1_thesis,
            r1_brief_md=excluded.r1_brief_md,
            r1_assumptions_json=excluded.r1_assumptions_json,
            r1_premortem=excluded.r1_premortem,
            r1_evidence_json=excluded.r1_evidence_json,
            r2_stance=excluded.r2_stance,
            r2_confidence=excluded.r2_confidence,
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
            status,
            r1_stance,
            r1_conf,
            pick_str("r1_thesis"),
            pick_str("r1_brief_md"),
            r1_assump,
            pick_str("r1_premortem"),
            r1_ev,
            r2_stance,
            r2_conf,
            pick_str("r2_strongest_attack"),
            pick_str("r2_concession"),
            pick_str("r2_flip_condition"),
            pick_str("r2_brief_md"),
            now,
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
    engine: Optional[str] = None,
    phase: Optional[str] = None,
    status: Optional[str] = None,
    door_type: Optional[str] = None,
    model_policy: Optional[str] = None,
    conversation_id: Optional[str] = None,
    tags: Optional[str] = None,
    seats: Optional[List[Dict[str, Any]]] = None,
    evidence: Optional[List[Dict[str, Any]]] = None,
    replace_evidence: bool = False,
) -> Dict[str, Any]:
    now = utc_now_str()
    sid = str(session_id or "").strip()
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone() if sid else None

    if existing is None:
        clean_title = redact_secrets(str(title or "").strip())
        clean_q = redact_secrets(str(question or "").strip())
        if not clean_title:
            clean_title = (clean_q[:78] + "...") if len(clean_q) > 80 else (clean_q or "Untitled Council Deliberation")
        if not sid:
            sid = generate_session_id(clean_title)
        t_val = _norm_enum(tier, VALID_TIERS, "deep")
        e_val = _norm_enum(engine, VALID_ENGINES, "swarm" if t_val == "swarm" else "run_workflow")
        p_val = _norm_enum(phase, VALID_PHASES, "phase0_evidence")
        st_val = _norm_enum(status, VALID_SESSION_STATUSES, "active")
        d_val = _norm_enum(door_type, VALID_DOOR_TYPES, "type2_reversible")
        mp_val = redact_secrets(str(model_policy or "inherit").strip() or "inherit")
        ws_val = redact_secrets(str(workspace or "").strip())
        cid_val = redact_secrets(str(conversation_id or "").strip())
        tags_val = redact_secrets(str(tags or "").strip())
        conn.execute(
            """
            INSERT INTO sessions (
                id, title, question, workspace, tier, engine, phase, status, door_type,
                model_policy, conversation_id, origin_host, tags, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (sid, clean_title, clean_q, ws_val, t_val, e_val, p_val, st_val, d_val, mp_val, cid_val, detect_local_host(), tags_val, now, now),
        )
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

        cols = ", ".join(f"{k} = ?" for k in updates.keys())
        conn.execute(f"UPDATE sessions SET {cols} WHERE id = ?", (*updates.values(), sid))

    if seats:
        for seat in seats:
            if isinstance(seat, dict):
                _upsert_seat_row(conn, sid, seat, now)
            elif isinstance(seat, str) and seat.strip():
                _upsert_seat_row(conn, sid, {"seat_key": seat.strip()}, now)

    if evidence is not None:
        if replace_evidence:
            conn.execute("DELETE FROM evidence WHERE session_id = ?", (sid,))
        for ev in evidence:
            if not isinstance(ev, dict):
                continue
            ev_title = redact_secrets(str(ev.get("title") or "").strip())
            ev_claim = redact_secrets(str(ev.get("claim") or "").strip())
            if not ev_title and not ev_claim:
                continue
            ev_uid = str(ev.get("uid") or "").strip() or stable_child_uid("EV", sid, f"{ev_title}|{ev_claim}")
            conn.execute(
                """
                INSERT INTO evidence (session_id, uid, source_kind, title, claim, verification, citation, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    ev_uid,
                    _norm_enum(ev.get("source_kind"), VALID_EVIDENCE_KINDS, "local_code"),
                    ev_title or ev_claim[:72],
                    ev_claim or ev_title,
                    _norm_enum(ev.get("verification"), VALID_VERIFICATIONS, "verified"),
                    redact_secrets(str(ev.get("citation") or "").strip()),
                    now,
                    now,
                ),
            )

    _sync_session_fts(conn, sid)
    conn.commit()
    return get_session_bundle(conn, sid)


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
    runner_up_steelman: str = "",
    execution_plan_md: str = "",
    artifact_path: str = "",
    review_date: str = "",
    tags: Optional[str] = None,
    seats: Optional[List[Dict[str, Any]]] = None,
    evidence: Optional[List[Dict[str, Any]]] = None,
    fault_lines: Optional[List[Dict[str, Any]]] = None,
    kill_criteria: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    now = utc_now_str()
    sid = str(session_id or "").strip()
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    if existing is None:
        upsert_session(
            conn,
            session_id=sid or None,
            title=title or verdict_headline[:80],
            phase="decided",
            status="decided",
            door_type=door_type or "type2_reversible",
        )
        if not sid:
            row = conn.execute("SELECT id FROM sessions ORDER BY created_at DESC LIMIT 1").fetchone()
            sid = str(row["id"])
        existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()

    stance_val = _norm_enum(verdict_stance, VALID_STANCES, "APPROVE_WITH_GATES")
    conf_val = _clamp_conf(confidence)
    door_val = _norm_enum(door_type, VALID_DOOR_TYPES, existing["door_type"]) if door_type else existing["door_type"]
    clean_title = redact_secrets(str(title).strip()) if title else existing["title"]
    clean_tags = redact_secrets(str(tags).strip()) if tags is not None else existing["tags"]

    conn.execute(
        """
        UPDATE sessions SET
            title = ?,
            phase = 'decided',
            status = 'decided',
            door_type = ?,
            verdict_headline = ?,
            verdict_stance = ?,
            confidence = ?,
            consensus_ratio = ?,
            runner_up_steelman = ?,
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
            redact_secrets(str(verdict_headline).strip()),
            stance_val,
            conf_val,
            redact_secrets(str(consensus_ratio or "").strip()),
            redact_secrets(str(runner_up_steelman or "").strip()),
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
                _upsert_seat_row(conn, sid, seat, now)

    if evidence:
        for ev in evidence:
            if not isinstance(ev, dict):
                continue
            ev_title = redact_secrets(str(ev.get("title") or "").strip())
            ev_claim = redact_secrets(str(ev.get("claim") or "").strip())
            if not ev_title and not ev_claim:
                continue
            ev_uid = str(ev.get("uid") or "").strip() or stable_child_uid("EV", sid, f"{ev_title}|{ev_claim}")
            conn.execute(
                """
                INSERT INTO evidence (session_id, uid, source_kind, title, claim, verification, citation, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    ev_uid,
                    _norm_enum(ev.get("source_kind"), VALID_EVIDENCE_KINDS, "deep_research"),
                    ev_title or ev_claim[:72],
                    ev_claim or ev_title,
                    _norm_enum(ev.get("verification"), VALID_VERIFICATIONS, "verified"),
                    redact_secrets(str(ev.get("citation") or "").strip()),
                    now,
                    now,
                ),
            )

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
            conn.execute(
                """
                INSERT INTO kill_criteria (session_id, uid, kind, owner_seat, condition_text, mitigation_text, status, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    kc_uid,
                    kc_kind,
                    redact_secrets(str(kc.get("owner_seat") or "contrarian").strip().lower()),
                    cond,
                    redact_secrets(str(kc.get("mitigation_text") or kc.get("mitigation") or "").strip()),
                    _norm_enum(kc.get("status"), VALID_GATE_STATUSES, "armed"),
                    now,
                ),
            )

    _sync_session_fts(conn, sid)
    conn.commit()
    return get_session_bundle(conn, sid)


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
    gate_id: Optional[int] = None,
    gate_uid: Optional[str] = None,
    gate_status: Optional[str] = None,
) -> Dict[str, Any]:
    now = utc_now_str()
    existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if existing is None:
        raise ValueError(f"Unknown council session_id: {session_id}")

    updates: Dict[str, Any] = {"updated_at": now}
    if status is not None:
        updates["status"] = _norm_enum(status, VALID_SESSION_STATUSES, existing["status"])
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

    cols = ", ".join(f"{k} = ?" for k in updates.keys())
    conn.execute(f"UPDATE sessions SET {cols} WHERE id = ?", (*updates.values(), session_id))

    if gate_status is not None:
        gs = _norm_enum(gate_status, VALID_GATE_STATUSES, "armed")
        if gate_uid and str(gate_uid).strip():
            conn.execute(
                "UPDATE kill_criteria SET status = ?, updated_at = ? WHERE uid = ? AND session_id = ?",
                (gs, now, str(gate_uid).strip(), session_id),
            )
        elif gate_id is not None:
            conn.execute(
                "UPDATE kill_criteria SET status = ?, updated_at = ? WHERE id = ? AND session_id = ?",
                (gs, now, int(gate_id), session_id),
            )

    _sync_session_fts(conn, session_id)
    conn.commit()
    return get_session_bundle(conn, session_id)


def delete_session(conn: sqlite3.Connection, session_id: str) -> bool:
    cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.execute("DELETE FROM sessions_fts WHERE session_id = ?", (session_id,))
    conn.commit()
    return cur.rowcount > 0


def _enrich_seat(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    meta = ROSTER_BY_KEY.get(d["seat_key"], {})
    d["short"] = meta.get("short", d["seat_key"].upper()[:10])
    d["color"] = meta.get("color", "#6366f1")
    d["r1_assumptions"] = _parse_json_list(d.pop("r1_assumptions_json", "[]"))
    d["r1_evidence"] = _parse_json_list(d.pop("r1_evidence_json", "[]"))
    has_r2 = bool(d.get("r2_stance") or d.get("r2_confidence") or d.get("r2_concession"))
    d["has_r2"] = has_r2
    d["final_stance"] = d["r2_stance"] if d.get("r2_stance") else d.get("r1_stance", "")
    d["final_confidence"] = int(d["r2_confidence"]) if has_r2 and int(d.get("r2_confidence") or 0) > 0 else int(d.get("r1_confidence") or 0)
    d["confidence_delta"] = (int(d["r2_confidence"]) - int(d["r1_confidence"])) if (has_r2 and int(d.get("r1_confidence") or 0) > 0 and int(d.get("r2_confidence") or 0) > 0) else 0
    d["stance_shifted"] = bool(d.get("r1_stance") and d.get("r2_stance") and d["r1_stance"] != d["r2_stance"])
    return d


def get_session_bundle(conn: sqlite3.Connection, session_id: str) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        raise ValueError(f"Session not found: {session_id}")
    sess = dict(row)
    sess["cortex_logged"] = bool(sess["cortex_logged"])

    seats = [
        _enrich_seat(r)
        for r in conn.execute(
            "SELECT * FROM seats WHERE session_id = ? ORDER BY CASE seat_kind WHEN 'core' THEN 0 ELSE 1 END, id ASC",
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

    r2_seats = [s for s in seats if s["has_r2"]]
    shifted = [s for s in r2_seats if s["stance_shifted"] or abs(s["confidence_delta"]) >= 5]
    mean_conf = (
        round(sum(s["final_confidence"] for s in seats if s["final_confidence"] > 0) / max(1, sum(1 for s in seats if s["final_confidence"] > 0)))
        if seats
        else 0
    )

    return {
        "session": sess,
        "seats": seats,
        "evidence": evidence,
        "fault_lines": faults,
        "kill_criteria": gates,
        "telemetry": {
            "seat_count": len(seats),
            "core_count": sum(1 for s in seats if s["seat_kind"] == "core"),
            "specialist_count": sum(1 for s in seats if s["seat_kind"] == "specialist"),
            "evidence_count": len(evidence),
            "verified_evidence": sum(1 for e in evidence if e["verification"] == "verified"),
            "fault_count": len(faults),
            "gate_count": len(gates),
            "armed_gates": sum(1 for g in gates if g["status"] == "armed"),
            "triggered_gates": sum(1 for g in gates if g["status"] == "triggered"),
            "belief_shifts": len(shifted),
            "mean_seat_confidence": mean_conf,
        },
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
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            where.append("(lower(s.status) = 'revisit_due' OR (lower(s.status) = 'decided' AND s.review_date != '' AND s.review_date <= ?))")
            params.append(today)
        else:
            where.append("lower(s.status) = lower(?)")
            params.append(status.strip())
    if tier.strip():
        where.append("lower(s.tier) = lower(?)")
        params.append(tier.strip())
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
            (SELECT COUNT(*) FROM evidence ev WHERE ev.session_id = s.id) AS evidence_count,
            (SELECT COUNT(*) FROM fault_lines fl WHERE fl.session_id = s.id) AS fault_count,
            (SELECT COUNT(*) FROM kill_criteria kc WHERE kc.session_id = s.id) AS gate_count,
            (SELECT COUNT(*) FROM kill_criteria kc WHERE kc.session_id = s.id AND kc.status = 'triggered') AS triggered_gates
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
        items.append(d)

    return {"total": total, "limit": lim, "offset": off, "items": items}


def get_calibration_stats(conn: sqlite3.Connection) -> Dict[str, Any]:
    total = int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
    decided = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'decided'").fetchone()[0])
    active = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'active'").fetchone()[0])
    type1 = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE door_type = 'type1_irreversible'").fetchone()[0])
    type2 = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE door_type = 'type2_reversible'").fetchone()[0])
    uncommitted = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE status = 'decided' AND cortex_logged = 0").fetchone()[0])
    cortex_logged = int(conn.execute("SELECT COUNT(*) FROM sessions WHERE cortex_logged = 1").fetchone()[0])
    avg_conf_row = conn.execute("SELECT AVG(confidence) FROM sessions WHERE confidence > 0").fetchone()
    avg_conf = round(float(avg_conf_row[0]), 1) if avg_conf_row and avg_conf_row[0] is not None else 0.0

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    revisit_due = int(
        conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE (status = 'revisit_due') OR (status = 'decided' AND review_date != '' AND review_date <= ?)",
            (today,),
        ).fetchone()[0]
    )

    tiers = {r[0]: int(r[1]) for r in conn.execute("SELECT tier, COUNT(*) FROM sessions GROUP BY tier").fetchall()}
    stances = {
        r[0]: int(r[1])
        for r in conn.execute("SELECT verdict_stance, COUNT(*) FROM sessions WHERE verdict_stance != '' GROUP BY verdict_stance").fetchall()
    }
    workspaces = [
        {"workspace": r[0] or "(global)", "count": int(r[1])}
        for r in conn.execute("SELECT workspace, COUNT(*) FROM sessions GROUP BY workspace ORDER BY COUNT(*) DESC LIMIT 12").fetchall()
    ]

    r2_total = int(conn.execute("SELECT COUNT(*) FROM seats WHERE r2_confidence > 0 OR r2_stance != ''").fetchone()[0])
    r2_shifted = int(
        conn.execute(
            "SELECT COUNT(*) FROM seats WHERE (r1_stance != '' AND r2_stance != '' AND r1_stance != r2_stance) "
            "OR (r1_confidence > 0 AND r2_confidence > 0 AND ABS(r2_confidence - r1_confidence) >= 5)"
        ).fetchone()[0]
    )
    belief_shift_pct = round((r2_shifted / r2_total) * 100.0, 1) if r2_total > 0 else 0.0

    seat_activity = [
        {
            "seat_key": r["seat_key"],
            "seat_label": r["seat_label"],
            "runs": int(r["runs"]),
            "avg_conf": round(float(r["avg_conf"] or 0), 1),
            "avg_delta": round(float(r["avg_delta"] or 0), 1),
        }
        for r in conn.execute(
            """
            SELECT seat_key, MAX(seat_label) AS seat_label, COUNT(*) AS runs,
                   AVG(CASE WHEN r2_confidence > 0 THEN r2_confidence ELSE r1_confidence END) AS avg_conf,
                   AVG(CASE WHEN r1_confidence > 0 AND r2_confidence > 0 THEN r2_confidence - r1_confidence ELSE 0 END) AS avg_delta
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

    return {
        "total_sessions": total,
        "decided_sessions": decided,
        "active_sessions": active,
        "type1_count": type1,
        "type2_count": type2,
        "uncommitted_cortex": uncommitted,
        "cortex_logged": cortex_logged,
        "revisit_due": revisit_due,
        "avg_confidence": avg_conf,
        "belief_shift_pct": belief_shift_pct,
        "r2_seats_evaluated": r2_total,
        "r2_seats_shifted": r2_shifted,
        "tiers": tiers,
        "stances": stances,
        "workspaces": workspaces,
        "seat_activity": seat_activity,
        "gates": gates_summary,
    }
