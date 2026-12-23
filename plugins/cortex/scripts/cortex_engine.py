#!/usr/bin/env python3
"""
Cortex 2.0 Core Engine — Schema v4, Bi-Temporal CRUD, Hybrid RRF Recall
(SQLite FTS5 BM25 + Local Semantic Sketch/Dense Vectors + HippoRAG 2-Hop PPR),
Transcript FTS5 Indexing, and Portable JSON API (MCP / Peer Mesh / Android-ready).

100% Python 3.9+ stdlib core (automatically accelerates dense vectors with numpy if installed).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

# Cap OpenBLAS/OMP thread arenas before importing numpy (prevents ~768 MB virtual commit on 24-core Windows CPUs)
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

try:
    import numpy as _np  # type: ignore
except Exception:
    _np = None

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_artifacts
from private_files import private_file

CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))
BRAIN_DIR = Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR", os.path.expanduser("~/.gemini/antigravity/brain")))
DEFAULT_VAULT_DIR = Path(os.environ.get("CORTEX_VAULT_DIR", os.path.expanduser("~/Documents/Cortex-Vault")))

SCHEMA_VERSION = 4

VALID_CATEGORIES = ("preference", "decision", "fact", "lesson", "episode", "architecture")
VALID_TIERS = ("core", "project", "working", "episodic")

ENTITY_TYPE_CANONICAL: Dict[str, str] = {
    "repo": "repository",
    "github_repo": "repository",
    "git_repo": "repository",
    "repository": "repository",
    "app": "software",
    "application": "software",
    "software": "software",
    "tool": "tool",
    "cli": "tool",
    "plugin": "plugin",
    "mcp": "plugin",
    "skill": "plugin",
    "hardware": "hardware",
    "host": "hardware",
    "device": "hardware",
    "machine": "hardware",
    "workstation": "hardware",
    "server": "hardware",
    "infrastructure": "infrastructure",
    "network": "infrastructure",
    "router": "infrastructure",
    "service": "service",
    "cloud": "service",
    "platform": "service",
    "project": "project",
    "system": "system",
    "report": "report",
    "audit": "report",
    "blueprint": "report",
    "dossier": "report",
    "research": "report",
    "artifact": "report",
    "document": "report",
    "person": "person",
    "user": "person",
    "principal": "person",
    "organization": "organization",
    "org": "organization",
    "concept": "concept",
    "entity": "entity",
}

STOPWORDS: Set[str] = {
    "a", "about", "above", "actually", "after", "afternoon", "again", "agreed", "ahead", "all",
    "already", "also", "am", "an", "and", "any", "are", "as", "at", "awesome", "back", "be",
    "because", "been", "before", "being", "between", "both", "but", "by", "can", "cheers", "come",
    "coming", "cool", "could", "did", "do", "does", "doing", "done", "down", "during", "each",
    "evening", "few", "fine", "first", "for", "from", "further", "get", "give", "go", "going",
    "good", "got", "great", "had", "has", "have", "having", "he", "hello", "helpful", "her", "here",
    "hers", "hey", "hi", "him", "his", "how", "i", "if", "in", "into", "is", "it", "its", "just",
    "keep", "know", "last", "let", "lets", "like", "look", "looks", "make", "may", "maybe", "me",
    "might", "more", "morning", "most", "my", "need", "next", "nice", "no", "nope", "nor", "not",
    "now", "of", "off", "ok", "okay", "on", "once", "only", "or", "other", "our", "out", "over",
    "own", "perfect", "please", "probably", "really", "right", "same", "see", "she", "should", "so",
    "some", "sound", "sounds", "start", "still", "such", "super", "sure", "take", "tell", "than",
    "thank", "thanks", "that", "the", "their", "them", "then", "there", "these", "they", "thing",
    "things", "think", "this", "those", "through", "to", "too", "try", "under", "until", "up", "us",
    "use", "using", "very", "want", "was", "way", "we", "well", "were", "what", "when", "where",
    "which", "while", "who", "why", "will", "with", "work", "worked", "works", "would", "yeah",
    "yep", "yes", "you", "your", "yup",
}

# Lightweight domain synonym bridges for pure-stdlib semantic recall
SYNONYM_GROUPS: Tuple[Tuple[str, ...], ...] = (
    ("city", "townsend", "pra", "foia", "nextrequest", "cityhall", "municipal"),
    ("password", "1password", "op", "vault", "credential", "passkey", "yubikey", "secret"),
    ("mac", "macos", "mbook", "macbook", "darwin", "homebrew"),
    ("win", "windows", "legion", "rtx", "win11", "powershell"),
    ("phone", "pixel", "android", "scrcpy", "adb", "mobile", "termux", "tasker"),
    ("network", "tailscale", "tailnet", "lan", "wifi", "router", "openwrt", "zima", "mullvad", "vpn", "dns"),
    ("audio", "sonos", "beam", "spdif", "airpods", "headphones", "bluetooth", "a2dp"),
    ("privacy", "ccpa", "cpra", "drop", "broker", "spam", "deletion", "dsar", "fdcpa", "fcra", "debt"),
    ("cloud", "colab", "gcp", "gcloud", "gpu", "credits", "billing", "cap"),
    ("lean", "mathlib", "physproof", "proof", "sorry", "formal"),
    ("memory", "cortex", "vault", "obsidian", "markdown", "graph", "dream", "recall", "knowledge"),
    ("email", "gmail", "fastmail", "jmap", "inbox", "beeper", "sms", "rcs", "message"),
    ("media", "mediahub", "torrent", "transmission", "prowlarr", "jellyfin", "movies"),
    ("money", "finance", "plaid", "venmo", "robinhood", "chime", "bank", "card"),
    ("grok", "grokbot", "webhook", "routine", "bridge", "call", "outbound"),
    ("vallecitos", "retreat", "facilities", "operations", "memo"),
    ("kvm", "nanokvm", "nano", "proxmox", "pve", "homelab", "roomlab", "slate"),
)

_SYNONYM_MAP: Dict[str, Set[str]] = {}
for _grp in SYNONYM_GROUPS:
    _gset = set(_grp)
    for _w in _grp:
        _SYNONYM_MAP.setdefault(_w, set()).update(_gset - {_w})

PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\"|'|<\|end\|>|$)",
    re.IGNORECASE,
)

PRIVATE_TAG_CLOSED_RE = re.compile(r"<private\b[^>]*>[\s\S]*?</private>", re.IGNORECASE)
PRIVATE_TAG_UNCLOSED_RE = re.compile(r"<private\b[^>]*>[\s\S]*$", re.IGNORECASE)

URL_CREDS_RE = re.compile(
    r"\b([a-z][a-z0-9+.\-]*://)([^\s:/@\"'<>]+):([^\s/@\"'<>]+)@",
    re.IGNORECASE,
)

CREDENTIAL_ASSIGN_RE = re.compile(
    r"\b((?:[A-Z][A-Z0-9_]*_)?(?:API_KEY|ACCESS_KEY_ID|SECRET_ACCESS_KEY|ACCESS_TOKEN|AUTH_TOKEN|"
    r"TOKEN|PASSWORD|PASSWD|SECRET|CLIENT_SECRET|PRIVATE_KEY))\s*([:=])\s*([\"']?)([^\s\"'`,;}{)\]]{8,})\3",
    re.IGNORECASE,
)

_PLACEHOLDER_VALUE_RE = re.compile(
    r"^(?:\[REDACTED[^\]]*\]|<[^>]+>|\$\{[^}]+\}|\{\{[^}]+\}\}|\$[A-Z_][A-Z0-9_]*|"
    r"\*{3,}|\.{3,}|x{4,}|(?:your|example|placeholder|changeme|dummy|sample|test|fake|redacted)[a-z0-9_.\-]*)$",
    re.IGNORECASE,
)

SECRET_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])"
    r"(?:ops_eyJ[A-Za-z0-9_\-.+/=]{20,}|ops_[A-Za-z0-9_\-.+/=]{16,}|"
    r"sk-proj-[A-Za-z0-9_\-]{20,}|sk-ant-[A-Za-z0-9_\-]{20,}|sk-[A-Za-z0-9_\-]{20,}|sm_[A-Za-z0-9_\-]{16,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"(?:AKIA|ASIA)[0-9A-Z]{16}|"
    r"xox[baprs]-[A-Za-z0-9\-]{10,}|xapp-[A-Za-z0-9\-]{10,}|"
    r"4/0[A-Za-z0-9_\-]{20,}|ya29\.[A-Za-z0-9._\-]{20,}|AIza[0-9A-Za-z_\-]{20,}|"
    r"(?i:Bearer|Basic)\s+[A-Za-z0-9._\-+/=]{16,}|fmu1-[A-Za-z0-9_\-]{10,}|"
    r"tskey-[A-Za-z0-9_\-]{10,}|tvly-[A-Za-z0-9_\-]{15,}|aas_et/[A-Za-z0-9_\-]{10,}|"
    r"access-(?:production|sandbox|development)-[0-9a-fA-F\-]{20,}|"
    r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}|"
    r"crsr_[0-9a-fA-F]{24,}|whsec_[A-Za-z0-9+/=_\-]{16,}|agy_mcp_[A-Za-z0-9_\-]{20,})"
)

SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
ALLOWED_ARTIFACT_EXTS = {".md", ".markdown"}


def safe_subpath(root: Path, rel: str, require_md: bool = False) -> Optional[Path]:
    """Safely resolve a relative path strictly inside root (blocks .., abs paths, and symlink escapes)."""
    raw = (rel or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or "\x00" in raw or re.match(r"^[A-Za-z]:", raw):
        return None
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    root_res = root.resolve()
    cand = (root_res / Path(*parts)).resolve()
    try:
        cand.relative_to(root_res)
    except ValueError:
        return None
    if require_md and cand.suffix.lower() not in ALLOWED_ARTIFACT_EXTS:
        return None
    return cand


def is_allowed_artifact_file(path: Path, cortex_dir: Path = CORTEX_DIR) -> Optional[Path]:
    """Confine arbitrary file reads to .md/.markdown files strictly inside trusted Cortex/Brain/Reports/Vault roots."""
    try:
        res = path.expanduser().resolve()
    except Exception:
        return None
    if not res.is_file() or res.suffix.lower() not in ALLOWED_ARTIFACT_EXTS:
        return None
    allowed_roots = [
        cortex_artifacts.DEFAULT_MIRROR_DIR.resolve(),
        BRAIN_DIR.resolve(),
        DEFAULT_VAULT_DIR.resolve(),
        cortex_dir.resolve(),
    ]
    for root in allowed_roots:
        try:
            res.relative_to(root)
            return res
        except ValueError:
            continue
    return None

CORE_DIRECTIVE_RE = re.compile(
    r"\b(?:hard\s+stop|hard\s+directive|hard\s+preference|mandate|zero[- ]prompt|"
    r"first[- ]name[- ]only|net\s+cap|kill[- ]switch|always\s+use|never\s+write|"
    r"convention|posture|operating\s+rule|autonomous\s+computer\s+use|"
    r"outbound\s+phone|auto[- ]login|no\s+more\s+requests)\b",
    re.IGNORECASE,
)

# Personal repo hints live in private ~/.gemini/cortex/settings.json (`workspace_entity_hints`)
# and per-repo `<repo>/.agents/cortex.json` — kept empty here so public exports contain zero personal repos.
WORKSPACE_ENTITY_HINTS: Dict[str, List[str]] = {}
_HINTS_CACHE: Dict[str, Any] = {"mtime": -1.0, "hints": {}, "aliases": {}}


def _load_runtime_workspace_maps() -> Tuple[Dict[str, List[str]], Dict[str, str]]:
    merged_hints: Dict[str, List[str]] = {k.lower(): list(v) for k, v in WORKSPACE_ENTITY_HINTS.items()}
    aliases: Dict[str, str] = {}
    sp = Path(os.environ.get("CORTEX_DIR", str(CORTEX_DIR))) / "settings.json"
    try:
        if sp.is_file():
            mt = sp.stat().st_mtime
            if _HINTS_CACHE["mtime"] != mt:
                data = json.loads(sp.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, dict):
                    raw_h = data.get("workspace_entity_hints") or {}
                    raw_a = data.get("workspace_aliases") or {}
                    _HINTS_CACHE["hints"] = {
                        str(k).lower(): [str(x) for x in v if str(x).strip()]
                        for k, v in raw_h.items()
                        if isinstance(v, list)
                    } if isinstance(raw_h, dict) else {}
                    _HINTS_CACHE["aliases"] = {
                        str(k).strip().lower(): str(v).strip().lower()
                        for k, v in raw_a.items()
                        if str(k).strip() and str(v).strip()
                    } if isinstance(raw_a, dict) else {}
                _HINTS_CACHE["mtime"] = mt
            merged_hints.update(_HINTS_CACHE["hints"])
            aliases.update(_HINTS_CACHE["aliases"])
    except Exception:
        pass
    return merged_hints, aliases


def utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _is_placeholder_secret(value: str) -> bool:
    v = (value or "").strip()
    if not v:
        return True
    if v.startswith("[REDACTED"):
        return True
    if _PLACEHOLDER_VALUE_RE.match(v):
        return True
    low = v.lower()
    if low in ("true", "false", "null", "none", "undefined", "localhost", "127.0.0.1"):
        return True
    return False


def strip_private_tags(text: str) -> str:
    """Strip <private>...</private> and fail-closed unclosed <private>...$ blocks."""
    cleaned = PRIVATE_TAG_CLOSED_RE.sub("[REDACTED]", text or "")
    return PRIVATE_TAG_UNCLOSED_RE.sub("[REDACTED]", cleaned)


def redact_secrets(text: str) -> str:
    """Multi-pass secret & <private> redactor (PEM, <private>, URL creds, KEY=value, provider tokens, JWTs)."""
    cleaned = PEM_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", text or "")
    cleaned = strip_private_tags(cleaned)

    def _sub_url(m: re.Match) -> str:
        if _is_placeholder_secret(m.group(3)):
            return m.group(0)
        return f"{m.group(1)}[REDACTED_URL_CREDENTIALS]@"

    cleaned = URL_CREDS_RE.sub(_sub_url, cleaned)

    def _sub_kv(m: re.Match) -> str:
        val = m.group(4)
        if _is_placeholder_secret(val):
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED_CREDENTIAL]{m.group(3)}"

    cleaned = CREDENTIAL_ASSIGN_RE.sub(_sub_kv, cleaned)
    return SECRET_RE.sub("[REDACTED_SECRET]", cleaned)


def norm_key(s: str) -> str:
    return " ".join((s or "").strip().lower().split())


def stable_memory_uuid(title: str, created_at: str = "") -> str:
    seed = f"cortex-mem::{norm_key(title)}::{created_at[:19]}"
    h = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return f"{h[:8]}-{h[8:12]}-5{h[13:16]}-a{h[17:20]}-{h[20:32]}"


def canonical_entity_type(etype: str) -> str:
    raw = (etype or "entity").strip().lower()
    return ENTITY_TYPE_CANONICAL.get(raw, raw or "entity")


def infer_memory_tier(category: str, title: str, content: str, pinned: int, importance: int) -> str:
    cat = (category or "fact").strip().lower()
    blob = f"{title} {content[:240]}"
    if cat == "episode":
        return "episodic"
    if pinned and (cat == "preference" or CORE_DIRECTIVE_RE.search(blob)):
        return "core"
    if cat == "preference" and importance >= 4 and CORE_DIRECTIVE_RE.search(blob):
        return "core"
    if pinned and importance >= 5 and re.search(r"\b(?:cap|policy|firewall|hardening|isolation|convention)\b", title, re.I):
        return "core"
    return "project"


def infer_workspace_hint(title: str, content: str, tags: str) -> str:
    blob = f"{title} {tags} {content[:300]}".lower()
    hints_map, aliases = _load_runtime_workspace_maps()
    for ws, hints in hints_map.items():
        if ws in blob or any(h.lower() in blob for h in hints[:3]):
            return aliases.get(ws, ws)
    return ""


CORE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'fact',
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    importance INTEGER NOT NULL DEFAULT 3,
    pinned INTEGER NOT NULL DEFAULT 0,
    superseded_by INTEGER DEFAULT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    title, content, tags, category,
    content='memories', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, title, content, tags, category)
    VALUES (new.id, new.title, new.content, new.tags, new.category);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, title, content, tags, category)
    VALUES ('delete', old.id, old.title, old.content, old.tags, old.category);
END;
CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, title, content, tags, category)
    VALUES ('delete', old.id, old.title, old.content, old.tags, old.category);
    INSERT INTO memories_fts(rowid, title, content, tags, category)
    VALUES (new.id, new.title, new.content, new.tags, new.category);
END;
CREATE TABLE IF NOT EXISTS entities (
    name TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL DEFAULT 'concept',
    summary TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT NOT NULL,
    predicate TEXT NOT NULL,
    object TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(subject, predicate, object)
);
CREATE TABLE IF NOT EXISTS standing_intents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    directive TEXT NOT NULL,
    cadence_hint TEXT NOT NULL DEFAULT 'continuous',
    status TEXT NOT NULL DEFAULT 'active',
    priority INTEGER NOT NULL DEFAULT 3,
    last_checked_at TEXT DEFAULT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS routines (
    slug TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    parameters_json TEXT NOT NULL DEFAULT '[]',
    steps_markdown TEXT NOT NULL,
    verification TEXT NOT NULL DEFAULT '',
    schedule_hint TEXT NOT NULL DEFAULT '',
    run_count INTEGER NOT NULL DEFAULT 0,
    last_run_at TEXT DEFAULT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS transcripts_index (
    conversation_id TEXT PRIMARY KEY,
    host TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    user_text TEXT NOT NULL DEFAULT '',
    assistant_text TEXT NOT NULL DEFAULT '',
    artifacts_list TEXT NOT NULL DEFAULT '',
    step_count INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    mtime REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS transcripts_fts USING fts5(
    conversation_id, host, title, user_text, assistant_text, artifacts_list,
    content='transcripts_index', content_rowid='rowid'
);
CREATE TRIGGER IF NOT EXISTS transcripts_ai AFTER INSERT ON transcripts_index BEGIN
    INSERT INTO transcripts_fts(rowid, conversation_id, host, title, user_text, assistant_text, artifacts_list)
    VALUES (new.rowid, new.conversation_id, new.host, new.title, new.user_text, new.assistant_text, new.artifacts_list);
END;
CREATE TRIGGER IF NOT EXISTS transcripts_ad AFTER DELETE ON transcripts_index BEGIN
    INSERT INTO transcripts_fts(transcripts_fts, rowid, conversation_id, host, title, user_text, assistant_text, artifacts_list)
    VALUES ('delete', old.rowid, old.conversation_id, old.host, old.title, old.user_text, old.assistant_text, old.artifacts_list);
END;
CREATE TRIGGER IF NOT EXISTS transcripts_au AFTER UPDATE ON transcripts_index BEGIN
    INSERT INTO transcripts_fts(transcripts_fts, rowid, conversation_id, host, title, user_text, assistant_text, artifacts_list)
    VALUES ('delete', old.rowid, old.conversation_id, old.host, old.title, old.user_text, old.assistant_text, old.artifacts_list);
    INSERT INTO transcripts_fts(rowid, conversation_id, host, title, user_text, assistant_text, artifacts_list)
    VALUES (new.rowid, new.conversation_id, new.host, new.title, new.user_text, new.assistant_text, new.artifacts_list);
END;
CREATE TABLE IF NOT EXISTS memory_vectors (
    memory_id INTEGER PRIMARY KEY,
    content_sha TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT 'sketch-v1',
    dims INTEGER NOT NULL DEFAULT 0,
    vec_blob BLOB DEFAULT NULL,
    sparse_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS intent_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id INTEGER NOT NULL,
    event_type TEXT NOT NULL DEFAULT 'note',
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'logged',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS dream_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    host TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at TEXT NOT NULL DEFAULT (datetime('now')),
    summary_json TEXT NOT NULL DEFAULT '{}',
    vault_commit TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS cortex_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def _add_column_if_missing(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> bool:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        return True
    return False


def init_cortex_db(cortex_dir: Path = CORTEX_DIR, readonly: bool = False, timeout: float = 15.0) -> sqlite3.Connection:
    db_path = cortex_dir / "cortex.db"
    if readonly and db_path.exists():
        uri = db_path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=min(timeout, 2.0))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=1500")
        return conn

    cortex_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(private_file(db_path), timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")

    # Fast-path: if already migrated to current SCHEMA_VERSION, skip DDL & write lock!
    try:
        ver_row = conn.execute("SELECT value FROM cortex_meta WHERE key = 'schema_version'").fetchone()
        if ver_row and str(ver_row["value"]) == str(SCHEMA_VERSION):
            return conn
    except sqlite3.OperationalError:
        pass

    conn.executescript(CORE_SCHEMA_SQL + cortex_artifacts.ARTIFACTS_SCHEMA_SQL)

    # Idempotent additive v4 column migrations
    added_mem_uuid = _add_column_if_missing(conn, "memories", "uuid", "TEXT NOT NULL DEFAULT ''")
    added_tier = _add_column_if_missing(conn, "memories", "memory_tier", "TEXT NOT NULL DEFAULT 'project'")
    _add_column_if_missing(conn, "memories", "valid_from", "TEXT DEFAULT NULL")
    _add_column_if_missing(conn, "memories", "valid_until", "TEXT DEFAULT NULL")
    _add_column_if_missing(conn, "memories", "confidence", "REAL NOT NULL DEFAULT 1.0")
    _add_column_if_missing(conn, "memories", "recall_count", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "memories", "last_recalled_at", "TEXT DEFAULT NULL")
    added_ws = _add_column_if_missing(conn, "memories", "workspace_hint", "TEXT NOT NULL DEFAULT ''")

    _add_column_if_missing(conn, "entities", "aliases", "TEXT NOT NULL DEFAULT ''")

    _add_column_if_missing(conn, "relations", "valid_from", "TEXT DEFAULT NULL")
    _add_column_if_missing(conn, "relations", "valid_until", "TEXT DEFAULT NULL")
    _add_column_if_missing(conn, "relations", "weight", "REAL NOT NULL DEFAULT 1.0")
    _add_column_if_missing(conn, "relations", "source_memory_id", "INTEGER DEFAULT NULL")

    _add_column_if_missing(conn, "standing_intents", "updated_at", "TEXT DEFAULT NULL")
    conn.execute(
        "UPDATE standing_intents SET updated_at = COALESCE(last_checked_at, created_at, datetime('now')) "
        "WHERE updated_at IS NULL"
    )
    _add_column_if_missing(conn, "standing_intents", "linked_entities", "TEXT NOT NULL DEFAULT ''")

    # Helpful indexes
    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_memories_active_rank ON memories(superseded_by, memory_tier, pinned, importance, updated_at);
        CREATE INDEX IF NOT EXISTS idx_memories_uuid ON memories(uuid);
        CREATE INDEX IF NOT EXISTS idx_relations_subj ON relations(subject);
        CREATE INDEX IF NOT EXISTS idx_relations_obj ON relations(object);
        CREATE INDEX IF NOT EXISTS idx_relations_valid ON relations(valid_until);
        CREATE INDEX IF NOT EXISTS idx_intent_events_intent ON intent_events(intent_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_transcripts_mtime ON transcripts_index(mtime DESC);
        """
    )

    # Backfill uuid / memory_tier / workspace_hint for existing active rows once
    if added_mem_uuid or added_tier or added_ws:
        rows = conn.execute(
            "SELECT id, category, title, content, tags, importance, pinned, created_at, uuid, memory_tier, workspace_hint "
            "FROM memories"
        ).fetchall()
        updates = []
        for r in rows:
            u = r["uuid"] or stable_memory_uuid(r["title"], r["created_at"] or "")
            t = r["memory_tier"]
            if added_tier or not t:
                t = infer_memory_tier(r["category"], r["title"], r["content"], int(r["pinned"] or 0), int(r["importance"] or 3))
            ws = r["workspace_hint"] or infer_workspace_hint(r["title"], r["content"], r["tags"] or "")
            updates.append((u, t, ws, r["id"]))
        if updates:
            conn.executemany(
                "UPDATE memories SET uuid = ?, memory_tier = ?, workspace_hint = ? WHERE id = ?",
                updates,
            )

    conn.execute(
        "INSERT INTO cortex_meta(key, value, updated_at) VALUES('schema_version', ?, datetime('now')) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=datetime('now')",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# Tokenization, Smart FTS5 Query Builder & Local Semantic Sketch Vectorizer
# ---------------------------------------------------------------------------

_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-\.]{1,40}")


def extract_terms(raw: str, keep_short: bool = False) -> List[str]:
    tokens = _WORD_RE.findall(raw or "")
    out: List[str] = []
    seen: Set[str] = set()
    for tok in tokens:
        t = tok.strip("._-").lower()
        if not t:
            continue
        if not keep_short and len(t) < 2:
            continue
        if t in STOPWORDS:
            continue
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _fts_token(term: str) -> str:
    """Disable FTS5 prefix '*' wildcard on <=4-char tokens to prevent 6x-12x short-acronym blowup."""
    t = term.replace('"', "").strip()
    if not t:
        return ""
    return f'"{t}"*' if len(t) >= 5 else f'"{t}"'


def build_smart_fts_queries(raw: str) -> List[str]:
    """Return ordered list of FTS5 queries from strict (AND) to broad (weighted OR)."""
    terms = extract_terms(raw)
    if not terms:
        # Fall back to raw non-empty tokens if everything was a stopword
        raw_toks = [t.replace('"', "").strip("._-") for t in re.findall(r"[^\W_]+", raw or "") if t]
        if not raw_toks:
            return []
        return [" OR ".join(_fts_token(t) for t in raw_toks[:8] if _fts_token(t))]

    # Sort distinctive terms FIRST (longest / rarest proxies) before slicing so long prompts keep key entities
    ranked = sorted([t.replace('"', "") for t in terms], key=lambda s: (-len(s), s))
    safe = ranked[:10]
    queries: List[str] = []
    if len(safe) >= 2:
        top_and = safe[:5]
        queries.append(" AND ".join(_fts_token(t) for t in top_and))
    queries.append(" OR ".join(_fts_token(t) for t in safe))
    return queries


def build_semantic_sketch(text: str, max_features: int = 96) -> Dict[str, float]:
    """
    Zero-dependency local semantic feature vector (normalized sparse dict):
    Combines word stems, synonym-bridge expansion, and character 4-grams.
    Catches conceptual synonyms + morphological inflections in pure Python stdlib.
    """
    terms = extract_terms(text)
    if not terms:
        return {}
    counts: Counter[str] = Counter()
    for tok in terms[:240]:
        counts[f"w:{tok}"] += 2.0
        # Simple prefix stem for morphological recall (e.g. "encrypting" ~ "encryption")
        if len(tok) >= 6:
            counts[f"p:{tok[:5]}"] += 1.0
        # Split compound identifiers (e.g. "win-host", "cortex_sync")
        parts = [p for p in re.split(r"[-_.]", tok) if len(p) >= 2 and p not in STOPWORDS]
        if len(parts) > 1:
            for p in parts:
                counts[f"w:{p}"] += 1.3
        # Synonym bridge boost
        for cand in [tok] + parts:
            syns = _SYNONYM_MAP.get(cand)
            if syns:
                for s in syns:
                    counts[f"s:{s}"] += 0.65
        # Character 4-grams for fuzzy/typo resilience
        clean = re.sub(r"[^a-z0-9]", "", tok)
        if len(clean) >= 5:
            for i in range(0, min(len(clean) - 3, 8)):
                counts[f"g:{clean[i:i+4]}"] += 0.35

    # Keep top max_features and L2-normalize
    top = counts.most_common(max_features)
    norm = math.sqrt(sum(v * v for _, v in top)) or 1.0
    return {k: round(v / norm, 4) for k, v in top}


def sparse_cosine(a: Dict[str, float], b: Dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    s = 0.0
    for k, v in a.items():
        bv = b.get(k)
        if bv is not None:
            s += v * bv
    return s


def dense_cosine(vec_a: Sequence[float], blob_b: bytes) -> float:
    """Standardized float32 dense cosine similarity (numpy-accelerated when installed, pure stdlib fallback)."""
    if not blob_b or not vec_a:
        return 0.0
    n = len(vec_a)
    if len(blob_b) != 4 * n:
        return 0.0
    if _np is not None:
        arr_b = _np.frombuffer(blob_b, dtype=_np.float32)
        arr_a = _np.asarray(vec_a, dtype=_np.float32)
        denom = float(_np.linalg.norm(arr_a) * _np.linalg.norm(arr_b))
        return float(_np.dot(arr_a, arr_b) / denom) if denom > 0 else 0.0
    b_vals = struct.unpack(f"<{n}f", blob_b)
    dot = sum(x * y for x, y in zip(vec_a, b_vals))
    na = math.sqrt(sum(x * x for x in vec_a))
    nb = math.sqrt(sum(y * y for y in b_vals))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def upsert_memory_sketch(conn: sqlite3.Connection, memory_id: int, title: str, content: str, tags: str) -> None:
    blob_text = f"{title} {title} {tags} {content}"
    csha = hashlib.sha256(blob_text.encode("utf-8", errors="ignore")).hexdigest()[:16]
    row = conn.execute("SELECT content_sha FROM memory_vectors WHERE memory_id = ?", (memory_id,)).fetchone()
    if row and row["content_sha"] == csha:
        return
    sketch = build_semantic_sketch(blob_text)
    conn.execute(
        """INSERT INTO memory_vectors(memory_id, content_sha, model, dims, sparse_json, updated_at)
           VALUES(?, ?, 'sketch-v1', ?, ?, datetime('now'))
           ON CONFLICT(memory_id) DO UPDATE SET
               content_sha=excluded.content_sha,
               sparse_json=excluded.sparse_json,
               dims=excluded.dims,
               updated_at=datetime('now')""",
        (memory_id, csha, len(sketch), json.dumps(sketch, separators=(",", ":"))),
    )


def ensure_all_memory_sketches(conn: sqlite3.Connection) -> int:
    """Incrementally ensure every active memory has an up-to-date local semantic sketch."""
    rows = conn.execute(
        """SELECT m.id, m.title, m.content, m.tags, v.content_sha
           FROM memories m
           LEFT JOIN memory_vectors v ON v.memory_id = m.id
           WHERE m.superseded_by IS NULL"""
    ).fetchall()
    updated = 0
    for r in rows:
        blob_text = f"{r['title']} {r['title']} {r['tags']} {r['content']}"
        csha = hashlib.sha256(blob_text.encode("utf-8", errors="ignore")).hexdigest()[:16]
        if r["content_sha"] == csha:
            continue
        sketch = build_semantic_sketch(blob_text)
        conn.execute(
            """INSERT INTO memory_vectors(memory_id, content_sha, model, dims, sparse_json, updated_at)
               VALUES(?, ?, 'sketch-v1', ?, ?, datetime('now'))
               ON CONFLICT(memory_id) DO UPDATE SET
                   content_sha=excluded.content_sha,
                   sparse_json=excluded.sparse_json,
                   dims=excluded.dims,
                   updated_at=datetime('now')""",
            (r["id"], csha, len(sketch), json.dumps(sketch, separators=(",", ":"))),
        )
        updated += 1
    if updated:
        conn.commit()
    return updated


# ---------------------------------------------------------------------------
# HippoRAG-Style 2-Hop Personalized PageRank (PPR) over Cortex Knowledge Graph
# ---------------------------------------------------------------------------

def graph_ppr(
    conn: sqlite3.Connection,
    seed_terms: Sequence[str],
    alpha: float = 0.25,
    iterations: int = 8,
    include_historical: bool = False,
) -> Tuple[Dict[str, float], List[Dict[str, Any]]]:
    """
    Runs lightweight Personalized PageRank over the Knowledge Graph seeded by entities
    matching seed_terms. Returns (entity_scores, top_matching_edges).
    Executes in ~1-3ms for 300-2,000 nodes in pure Python.
    """
    if not seed_terms:
        return {}, []
    sql = "SELECT id, subject, predicate, object, notes, valid_from, valid_until, weight, created_at FROM relations"
    if not include_historical:
        sql += " WHERE valid_until IS NULL OR valid_until = ''"
    edges = [dict(r) for r in conn.execute(sql).fetchall()]
    if not edges:
        return {}, []

    adj: Dict[str, List[Tuple[str, float]]] = defaultdict(list)
    nodes: Set[str] = set()
    for e in edges:
        s, o = e["subject"], e["object"]
        raw_w = e.get("weight")
        try:
            w = float(raw_w) if raw_w is not None else 1.0
        except Exception:
            w = 1.0
        if not math.isfinite(w) or w < 0.05:
            w = 0.05
        adj[s].append((o, w))
        adj[o].append((s, w))
        nodes.add(s)
        nodes.add(o)

    # Identify seed entities with word-boundary precision for short names
    seed_weights: Dict[str, float] = {}
    q_terms = [t.lower() for t in seed_terms if len(t) >= 2]
    q_term_set = set(q_terms)
    q_joined = " ".join(q_terms)
    for n in nodes:
        nl = n.lower()
        n_tokens = set(re.findall(r"[a-z0-9]+", nl))
        score = 0.0
        if nl == q_joined:
            score += 5.0
        elif len(nl) >= 5 and re.search(rf"(?<![a-z0-9]){re.escape(nl)}(?![a-z0-9])", q_joined):
            score += 3.5
        else:
            for t in q_terms:
                if t == nl:
                    score += 4.0
                elif t in n_tokens and len(t) >= 3:
                    score += 2.2
                elif len(t) >= 5 and len(nl) >= 5 and (t in nl or nl in t):
                    score += 1.0
        if score >= 1.5:
            seed_weights[n] = score

    if not seed_weights:
        return {}, []

    total_seed = sum(seed_weights.values()) or 1.0
    # Confidence-scale total PPR mass so weak single-seed matches don't inflate to 1.0
    conf_scale = min(1.0, total_seed / 4.0)
    p0 = {n: (w / total_seed) * conf_scale for n, w in seed_weights.items()}
    ranks = dict(p0)

    for _ in range(iterations):
        nxt: Dict[str, float] = {n: alpha * w for n, w in p0.items()}
        for u, r_val in ranks.items():
            nbrs = adj.get(u)
            if not nbrs or r_val < 1e-6:
                continue
            out_w = sum(w for _, w in nbrs) or 1.0
            share = (1.0 - alpha) * r_val / out_w
            for v, w in nbrs:
                nxt[v] = nxt.get(v, 0.0) + share * w
        ranks = nxt

    # Score edges by endpoint PPR mass
    scored_edges: List[Tuple[float, Dict[str, Any]]] = []
    for e in edges:
        sc = ranks.get(e["subject"], 0.0) + ranks.get(e["object"], 0.0)
        if sc > 0.01:
            e_copy = dict(e)
            e_copy["ppr_score"] = round(sc, 4)
            scored_edges.append((sc, e_copy))
    scored_edges.sort(key=lambda x: x[0], reverse=True)
    return ranks, [e for _, e in scored_edges[:16]]


# ---------------------------------------------------------------------------
# Hybrid RRF Recall (BM25 + Local Semantic Sketch + HippoRAG PPR + Recency)
# ---------------------------------------------------------------------------

def _days_since(ts_str: Optional[str]) -> float:
    if not ts_str:
        return 30.0
    s = str(ts_str).strip().replace("T", " ").rstrip("Z")[:19]
    try:
        dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        delta = (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0
        return max(0.0, delta)
    except Exception:
        return 30.0


def hybrid_memory_search(
    conn: sqlite3.Connection,
    query: str,
    category: str = "",
    tier: str = "",
    limit: int = 10,
    include_superseded: bool = False,
    record_recall: bool = False,
    workspace_hint: str = "",
    precomputed_ppr: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    q = (query or "").strip()
    cat = (category or "").strip()
    tr = (tier or "").strip()

    active_expiry_clause = " AND (m.valid_until IS NULL OR m.valid_until = '' OR date(m.valid_until) >= date('now'))"
    active_expiry_bare = " AND (valid_until IS NULL OR valid_until = '' OR date(valid_until) >= date('now'))"

    if not q:
        sql = "SELECT * FROM memories WHERE content NOT LIKE '[superseded:%'"
        params: List[Any] = []
        if not include_superseded:
            sql += " AND superseded_by IS NULL" + active_expiry_bare
        if cat:
            sql += " AND category = ?"
            params.append(cat)
        if tr:
            sql += " AND memory_tier = ?"
            params.append(tr)
        if workspace_hint:
            sql += " AND (workspace_hint = ? OR lower(tags) LIKE ? OR lower(title) LIKE ?)"
            wl = workspace_hint.lower()
            params.extend([wl, f"%{wl}%", f"%{wl}%"])
        sql += " ORDER BY CASE memory_tier WHEN 'core' THEN 0 WHEN 'project' THEN 1 WHEN 'working' THEN 2 ELSE 3 END, pinned DESC, importance DESC, updated_at DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

    # 1. BM25 FTS5 ranking (strict AND first, then broad OR)
    bm25_ranks: Dict[int, int] = {}
    bm25_raw: Dict[int, float] = {}
    seen_order = 1
    for fts_q in build_smart_fts_queries(q):
        sql = """
            SELECT m.id, bm25(memories_fts, 4.0, 1.0, 3.0, 1.5) AS rank
            FROM memories_fts
            JOIN memories m ON m.id = memories_fts.rowid
            WHERE memories_fts MATCH ? AND m.content NOT LIKE '[superseded:%'
        """
        params = [fts_q]
        if not include_superseded:
            sql += " AND m.superseded_by IS NULL" + active_expiry_clause
        if cat:
            sql += " AND m.category = ?"
            params.append(cat)
        if tr:
            sql += " AND m.memory_tier = ?"
            params.append(tr)
        sql += " ORDER BY rank LIMIT 60"
        try:
            for r in conn.execute(sql, params).fetchall():
                mid = int(r["id"])
                if mid not in bm25_ranks:
                    bm25_ranks[mid] = seen_order
                    bm25_raw[mid] = float(r["rank"])
                    seen_order += 1
        except sqlite3.OperationalError:
            continue

    # 2. Local Semantic Sketch cosine ranking
    q_sketch = build_semantic_sketch(q)
    sem_scores: List[Tuple[float, int]] = []
    if q_sketch:
        vec_sql = """
            SELECT v.memory_id, v.sparse_json
            FROM memory_vectors v
            JOIN memories m ON m.id = v.memory_id
            WHERE m.content NOT LIKE '[superseded:%'
        """
        v_params: List[Any] = []
        if not include_superseded:
            vec_sql += " AND m.superseded_by IS NULL" + active_expiry_clause
        if cat:
            vec_sql += " AND m.category = ?"
            v_params.append(cat)
        if tr:
            vec_sql += " AND m.memory_tier = ?"
            v_params.append(tr)
        for r in conn.execute(vec_sql, v_params).fetchall():
            try:
                sp = json.loads(r["sparse_json"] or "{}")
            except Exception:
                continue
            sc = sparse_cosine(q_sketch, sp)
            if sc >= 0.08:
                sem_scores.append((sc, int(r["memory_id"])))
    sem_scores.sort(key=lambda x: x[0], reverse=True)
    sem_ranks: Dict[int, int] = {mid: idx for idx, (_, mid) in enumerate(sem_scores[:60], 1)}
    sem_val: Dict[int, float] = {mid: sc for sc, mid in sem_scores[:60]}

    # 3. HippoRAG 2-hop Knowledge Graph PPR bridge (reuse precomputed PPR when called from unified_recall!)
    q_terms = extract_terms(q)
    if precomputed_ppr is not None:
        entity_ranks = precomputed_ppr
    else:
        entity_ranks, _ = graph_ppr(conn, q_terms)
    top_entities = [e for e, sc in sorted(entity_ranks.items(), key=lambda x: x[1], reverse=True)[:10] if sc >= 0.03]

    candidate_ids = set(bm25_ranks.keys()) | set(sem_ranks.keys())
    if not candidate_ids and top_entities:
        # Pure associative graph bridge — strictly enforcing category/tier/expiry/superseded filters!
        for ent in top_entities[:5]:
            like = f"%{ent}%"
            gsql = "SELECT id FROM memories WHERE content NOT LIKE '[superseded:%' AND (title LIKE ? OR tags LIKE ? OR content LIKE ?)"
            gparams: List[Any] = [like, like, like]
            if not include_superseded:
                gsql += " AND superseded_by IS NULL" + active_expiry_bare
            if cat:
                gsql += " AND category = ?"
                gparams.append(cat)
            if tr:
                gsql += " AND memory_tier = ?"
                gparams.append(tr)
            gsql += " LIMIT 15"
            for r in conn.execute(gsql, gparams).fetchall():
                candidate_ids.add(int(r["id"]))

    if not candidate_ids:
        return []

    placeholders = ",".join("?" for _ in candidate_ids)
    rows = conn.execute(f"SELECT * FROM memories WHERE id IN ({placeholders})", list(candidate_ids)).fetchall()

    # 4. Reciprocal Rank Fusion (RRF) + Importance / Recency / Graph / Workspace Boost
    k = 30.0
    scored: List[Tuple[float, Dict[str, Any]]] = []
    ent_lowers = [(e.lower(), entity_ranks.get(e, 0.0)) for e in top_entities if len(e) >= 3]
    ws_l = workspace_hint.lower().strip()

    for r in rows:
        d = dict(r)
        mid = int(d["id"])
        rrf = 0.0
        if mid in bm25_ranks:
            rrf += 1.35 / (k + bm25_ranks[mid])
        if mid in sem_ranks:
            rrf += 1.05 / (k + sem_ranks[mid]) + 0.03 * sem_val.get(mid, 0.0)

        # Graph associative boost + full-content lexical term coverage
        hay = f"{d['title']} {d['tags']} {d['content']}".lower()
        ppr_boost = 0.0
        for el, esc in ent_lowers:
            if el in hay:
                ppr_boost += min(0.025, esc * 0.06)
        rrf += min(0.05, ppr_boost)

        matched_terms = sum(1 for t in q_terms if t in hay)
        denom_terms = max(1, min(len(q_terms), 5))
        coverage = min(1.0, matched_terms / denom_terms)
        if len(q_terms) >= 3 and matched_terms <= 1 and ppr_boost < 0.02:
            # Penalize single-word accidental collisions on multi-word prompts
            rrf *= 0.30
        else:
            rrf *= (0.45 + 0.55 * coverage)

        # Workspace affinity boost
        if ws_l and (d.get("workspace_hint", "").lower() == ws_l or ws_l in hay):
            rrf *= 1.15

        # Importance, tier & recency multiplier
        imp = int(d.get("importance") or 3)
        days = _days_since(d.get("updated_at") or d.get("created_at"))
        recency = math.exp(-days / 45.0)
        tier_mult = 1.12 if d.get("memory_tier") == "core" else (0.94 if d.get("memory_tier") == "episodic" and days > 14 else 1.0)
        final_score = rrf * (1.0 + 0.08 * imp + 0.14 * recency) * tier_mult

        d["hybrid_score"] = round(final_score, 5)
        d["match_signals"] = {
            "bm25_rank": bm25_ranks.get(mid),
            "bm25_raw": round(bm25_raw[mid], 3) if mid in bm25_raw else None,
            "semantic_cos": round(sem_val.get(mid, 0.0), 3) if mid in sem_val else None,
            "graph_boost": round(ppr_boost, 4) if ppr_boost > 0 else None,
            "matched_terms": matched_terms,
            "coverage": round(coverage, 2),
        }
        scored.append((final_score, d))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_results = [d for _, d in scored[:limit]]

    if record_recall and top_results:
        try:
            ids = [int(d["id"]) for d in top_results]
            conn.executemany(
                "UPDATE memories SET recall_count = COALESCE(recall_count, 0) + 1, last_recalled_at = datetime('now') WHERE id = ?",
                [(i,) for i in ids],
            )
            conn.commit()
        except Exception:
            pass

    return top_results


def unified_recall(
    conn: sqlite3.Connection,
    query: str,
    limit_memories: int = 8,
    limit_artifacts: int = 5,
    limit_edges: int = 8,
    limit_transcripts: int = 4,
    workspace_hint: str = "",
    record_recall: bool = False,
) -> Dict[str, Any]:
    """Single-call unified recall across Memories + Knowledge Graph (PPR) + Reports + Transcripts + Routines."""
    q = (query or "").strip()
    terms = extract_terms(q)
    entity_ranks, kg_edges = graph_ppr(conn, terms)
    memories = hybrid_memory_search(
        conn,
        q,
        limit=limit_memories,
        workspace_hint=workspace_hint,
        record_recall=record_recall,
        precomputed_ppr=entity_ranks,
    )
    top_entities = [
        {"name": e, "ppr": round(sc, 4)}
        for e, sc in sorted(entity_ranks.items(), key=lambda x: x[1], reverse=True)[:8]
        if sc >= 0.02
    ]

    artifacts: List[Dict[str, Any]] = []
    transcripts: List[Dict[str, Any]] = []
    routines: List[Dict[str, Any]] = []

    if q:
        for fts_q in build_smart_fts_queries(q):
            try:
                rows = conn.execute(
                    """SELECT a.*, bm25(artifacts_fts) AS rank
                       FROM artifacts_fts
                       JOIN artifacts a ON a.id = artifacts_fts.rowid
                       WHERE artifacts_fts MATCH ?
                       ORDER BY rank LIMIT ?""",
                    (fts_q, limit_artifacts),
                ).fetchall()
                if rows:
                    artifacts = [dict(r) for r in rows]
                    break
            except sqlite3.OperationalError:
                continue

        for fts_q in build_smart_fts_queries(q):
            try:
                rows = conn.execute(
                    """SELECT t.conversation_id, t.host, t.title, t.artifacts_list, t.step_count, t.updated_at,
                              snippet(transcripts_fts, 3, '«', '»', '…', 24) AS user_snippet,
                              snippet(transcripts_fts, 4, '«', '»', '…', 24) AS reply_snippet,
                              bm25(transcripts_fts) AS rank
                       FROM transcripts_fts
                       JOIN transcripts_index t ON t.rowid = transcripts_fts.rowid
                       WHERE transcripts_fts MATCH ?
                       ORDER BY rank LIMIT ?""",
                    (fts_q, limit_transcripts),
                ).fetchall()
                if rows:
                    transcripts = [dict(r) for r in rows]
                    break
            except sqlite3.OperationalError:
                continue

        like_terms = terms[:4]
        if like_terms:
            for rt in conn.execute("SELECT slug, title, description, schedule_hint, run_count FROM routines").fetchall():
                hay = f"{rt['slug']} {rt['title']} {rt['description']}".lower()
                if any(t in hay for t in like_terms):
                    routines.append(dict(rt))

    return {
        "query": q,
        "memories": memories,
        "entities": top_entities,
        "relations": kg_edges[:limit_edges],
        "artifacts": artifacts,
        "transcripts": transcripts,
        "routines": routines[:5],
    }


# ---------------------------------------------------------------------------
# Incremental Transcript FTS5 Indexer (Replaces 40-file Brute-Force Scan)
# ---------------------------------------------------------------------------

_HOOK_TAG_RE = re.compile(
    r"<(?:cortex_memory_snapshot|cortex_active_recall|supermemory-context|supermemory-recall|system-reminder)>"
    r"[\s\S]*?</(?:cortex_memory_snapshot|cortex_active_recall|supermemory-context|supermemory-recall|system-reminder)>",
    re.IGNORECASE,
)
_USER_META_TAIL_RE = re.compile(r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>[\s\S]*$", re.IGNORECASE)


def clean_transcript_user_text(raw: str) -> str:
    s = (raw or "").strip()
    if "<USER_REQUEST>" in s and "</USER_REQUEST>" in s:
        s = s.split("<USER_REQUEST>", 1)[1].split("</USER_REQUEST>", 1)[0]
    s = _USER_META_TAIL_RE.sub("", s)
    s = _HOOK_TAG_RE.sub("", s)
    return redact_secrets(s).strip()


def clean_transcript_assistant_text(raw: str) -> str:
    s = _HOOK_TAG_RE.sub("", raw or "")
    return redact_secrets(s).strip()


def index_local_transcripts(
    conn: sqlite3.Connection,
    brain_dir: Path = BRAIN_DIR,
    host: Optional[str] = None,
    max_files: int = 500,
) -> Dict[str, Any]:
    host_name = host or cortex_artifacts.detect_host()
    if not brain_dir.exists():
        return {"ok": True, "host": host_name, "indexed": 0, "skipped": 0, "total": 0}

    existing = {
        r["conversation_id"]: (float(r["mtime"] or 0), int(r["size_bytes"] or 0))
        for r in conn.execute("SELECT conversation_id, mtime, size_bytes FROM transcripts_index").fetchall()
    }

    # Prefer transcript_full.jsonl when present alongside transcript.jsonl
    by_conv: Dict[str, Path] = {}
    for pattern in ("*/.system_generated/logs/transcript.jsonl", "*/.system_generated/logs/transcript_full.jsonl"):
        for tp in brain_dir.glob(pattern):
            cid = tp.parent.parent.parent.name
            by_conv[cid] = tp

    paths = sorted(
        by_conv.values(),
        key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
        reverse=True,
    )[:max_files]

    indexed = 0
    skipped = 0
    for tp in paths:
        cid = tp.parent.parent.parent.name
        try:
            st = tp.stat()
        except Exception:
            continue
        prev = existing.get(cid)
        if prev and abs(prev[0] - st.st_mtime) < 1.0 and prev[1] == st.st_size:
            skipped += 1
            continue

        user_parts: List[str] = []
        reply_parts: List[str] = []
        created_at = ""
        step_count = 0
        try:
            with tp.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    step_count += 1
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    if not created_at and obj.get("created_at"):
                        created_at = str(obj["created_at"])[:19].replace("T", " ")
                    t = str(obj.get("type") or "").replace("CORTEX_STEP_TYPE_", "")
                    src = str(obj.get("source") or "").replace("CORTEX_STEP_SOURCE_", "")
                    status = str(obj.get("status") or "")
                    if re.search(r"PENDING|RUNNING|ACTIVE|GENERATING|CANCEL", status, re.IGNORECASE):
                        continue
                    content = str(obj.get("content") or "").strip()
                    if not content:
                        continue
                    if t == "USER_INPUT":
                        if src and src != "USER_EXPLICIT":
                            continue
                        clean = clean_transcript_user_text(content)
                        if clean:
                            user_parts.append(clean[:600])
                    elif t == "PLANNER_RESPONSE" and not obj.get("tool_calls"):
                        clean = clean_transcript_assistant_text(content)
                        if clean:
                            reply_parts.append(clean[:700])
        except Exception:
            continue

        conv_dir = tp.parent.parent.parent
        md_names = [f.name for f in sorted(conv_dir.glob("*.md")) if f.is_file()]
        title = (user_parts[0].splitlines()[0][:120] if user_parts else (md_names[0] if md_names else cid[:12]))
        user_blob = "\n---\n".join(user_parts[-40:])[:24000]
        reply_blob = "\n---\n".join(reply_parts[-20:])[:16000]
        upd_str = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        if not created_at:
            created_at = upd_str

        conn.execute(
            """INSERT INTO transcripts_index
               (conversation_id, host, title, user_text, assistant_text, artifacts_list, step_count, size_bytes, mtime, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(conversation_id) DO UPDATE SET
                   host=excluded.host,
                   title=excluded.title,
                   user_text=excluded.user_text,
                   assistant_text=excluded.assistant_text,
                   artifacts_list=excluded.artifacts_list,
                   step_count=excluded.step_count,
                   size_bytes=excluded.size_bytes,
                   mtime=excluded.mtime,
                   updated_at=excluded.updated_at""",
            (cid, host_name, title, user_blob, reply_blob, ", ".join(md_names), step_count, st.st_size, st.st_mtime, created_at, upd_str),
        )
        indexed += 1

    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM transcripts_index").fetchone()[0]
    return {"ok": True, "host": host_name, "indexed": indexed, "skipped": skipped, "total": total}


def search_transcripts_fts(conn: sqlite3.Connection, query: str, limit: int = 20, offset: int = 0) -> Dict[str, Any]:
    q = (query or "").strip()
    total = conn.execute("SELECT COUNT(*) FROM transcripts_index").fetchone()[0]
    if not q:
        rows = [
            dict(r)
            for r in conn.execute(
                """SELECT conversation_id, host, title, substr(user_text, 1, 280) AS user_snippet,
                          substr(assistant_text, 1, 280) AS reply_snippet, artifacts_list,
                          step_count, size_bytes, created_at, updated_at
                   FROM transcripts_index ORDER BY mtime DESC LIMIT ? OFFSET ?""",
                (limit, offset),
            ).fetchall()
        ]
        return {"total": total, "matched": total, "items": rows}

    for fts_q in build_smart_fts_queries(q):
        try:
            matched = conn.execute(
                "SELECT COUNT(*) FROM transcripts_fts WHERE transcripts_fts MATCH ?", (fts_q,)
            ).fetchone()[0]
            if matched == 0:
                continue
            rows = [
                dict(r)
                for r in conn.execute(
                    """SELECT t.conversation_id, t.host, t.title, t.artifacts_list,
                              t.step_count, t.size_bytes, t.created_at, t.updated_at,
                              snippet(transcripts_fts, 3, '«', '»', '…', 28) AS user_snippet,
                              snippet(transcripts_fts, 4, '«', '»', '…', 28) AS reply_snippet,
                              bm25(transcripts_fts) AS rank
                       FROM transcripts_fts
                       JOIN transcripts_index t ON t.rowid = transcripts_fts.rowid
                       WHERE transcripts_fts MATCH ?
                       ORDER BY rank LIMIT ? OFFSET ?""",
                    (fts_q, limit, offset),
                ).fetchall()
            ]
            return {"total": total, "matched": matched, "items": rows}
        except sqlite3.OperationalError:
            continue
    return {"total": total, "matched": 0, "items": []}


# ---------------------------------------------------------------------------
# True Database Stats, Context Budget Telemetry & Graph Export (No 200 Cap!)
# ---------------------------------------------------------------------------

def get_true_stats(cortex_dir: Path, conn: sqlite3.Connection) -> Dict[str, Any]:
    active_mem = conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL").fetchone()[0]
    sup_mem = conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NOT NULL").fetchone()[0]
    pinned_mem = conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL AND pinned = 1").fetchone()[0]
    core_mem = conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL AND memory_tier = 'core'").fetchone()[0]
    entities_cnt = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    rels_active = conn.execute("SELECT COUNT(*) FROM relations WHERE valid_until IS NULL OR valid_until = ''").fetchone()[0]
    rels_hist = conn.execute("SELECT COUNT(*) FROM relations WHERE valid_until IS NOT NULL AND valid_until != ''").fetchone()[0]
    arts_cnt = conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
    intents_active = conn.execute("SELECT COUNT(*) FROM standing_intents WHERE status = 'active'").fetchone()[0]
    intents_total = conn.execute("SELECT COUNT(*) FROM standing_intents").fetchone()[0]
    routines_cnt = conn.execute("SELECT COUNT(*) FROM routines").fetchone()[0]
    tx_cnt = conn.execute("SELECT COUNT(*) FROM transcripts_index").fetchone()[0]
    vec_cnt = conn.execute("SELECT COUNT(*) FROM memory_vectors").fetchone()[0]

    import cortex_runtime as _rt

    live_settings = _rt.load_settings(cortex_dir)
    soul_cap = max(200, int(live_settings.get("inject_soul_chars", 1800)))
    user_cap = max(200, int(live_settings.get("inject_user_chars", 2500)))
    min_soul = max(120, int(live_settings.get("min_soul_chars", 600)))
    min_user = max(120, int(live_settings.get("min_user_chars", 800)))
    tier0_cap = max(0, int(live_settings.get("tier0_cap", 5)))
    boot_max = max(500, int(live_settings.get("session_boot_max_chars", 12000)))
    boot_caps = {"SOUL.md": soul_cap, "USER.md": user_cap}
    boot_floors = {"SOUL.md": min_soul, "USER.md": min_user}

    docs_chars: Dict[str, int] = {}
    docs_meta: Dict[str, Dict[str, Any]] = {}
    for d in ("SOUL.md", "USER.md"):
        p = cortex_dir / d
        raw_txt = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        stripped = _rt.canonical_lf_text(raw_txt).strip()
        dlen = len(stripped)
        cap = boot_caps[d]
        floor = boot_floors[d]
        _, will_trim, omitted = _rt.trim_head_tail_75_25(raw_txt, cap, doc_name=d) if stripped else ("", False, 0)
        pct = round((dlen / max(1, cap)) * 100.0, 1)
        docs_chars[d] = dlen
        docs_meta[d] = {
            "chars": dlen,
            "raw_chars": len(raw_txt),
            "cap": cap,
            "floor": floor,
            "pct": pct,
            "near_cap": pct >= 90.0 and not will_trim,
            "will_trim": will_trim,
            "omitted_if_trimmed": omitted,
            "etag": _rt.compute_etag(raw_txt),
        }

    sync_state = {}
    ss = cortex_dir / "sync_state.json"
    if ss.exists():
        try:
            sync_state = json.loads(ss.read_text(encoding="utf-8"))
        except Exception:
            pass

    last_dream = conn.execute("SELECT * FROM dream_runs ORDER BY id DESC LIMIT 1").fetchone()
    top_hubs = [
        {"name": r["n"], "degree": r["deg"]}
        for r in conn.execute(
            """SELECT n, COUNT(*) AS deg FROM (
                   SELECT subject AS n FROM relations WHERE valid_until IS NULL OR valid_until = ''
                   UNION ALL
                   SELECT object AS n FROM relations WHERE valid_until IS NULL OR valid_until = ''
               ) GROUP BY n ORDER BY deg DESC LIMIT 12"""
        ).fetchall()
    ]
    tier_counts = {
        r["memory_tier"]: r["c"]
        for r in conn.execute("SELECT memory_tier, COUNT(*) AS c FROM memories WHERE superseded_by IS NULL GROUP BY memory_tier").fetchall()
    }
    cat_counts = {
        r["category"]: r["c"]
        for r in conn.execute("SELECT category, COUNT(*) AS c FROM memories WHERE superseded_by IS NULL GROUP BY category").fetchall()
    }
    vault_dir = DEFAULT_VAULT_DIR
    vault_ready = (vault_dir / ".git").exists()
    vis_rules = live_settings.get("repo_visibility_rules") or {}

    return {
        "schema_version": SCHEMA_VERSION,
        "host_self": cortex_artifacts.detect_host(),
        "mirror_root": str(cortex_artifacts.DEFAULT_MIRROR_DIR),
        "vault_dir": str(vault_dir),
        "vault_git_ready": vault_ready,
        "numpy_accel": _np is not None,
        "counts": {
            "memories_active": active_mem,
            "memories_superseded": sup_mem,
            "memories_pinned": pinned_mem,
            "memories_core": core_mem,
            "memory_vectors": vec_cnt,
            "entities": entities_cnt,
            "relations_active": rels_active,
            "relations_historical": rels_hist,
            "artifacts": arts_cnt,
            "intents_active": intents_active,
            "intents_total": intents_total,
            "routines": routines_cnt,
            "transcripts_indexed": tx_cnt,
        },
        "tier_counts": tier_counts,
        "category_counts": cat_counts,
        "docs_chars": docs_chars,
        "docs_meta": docs_meta,
        "boot_caps": boot_caps,
        "boot_floors": boot_floors,
        "tier0_cap": tier0_cap,
        "session_boot_max_chars": boot_max,
        "visibility_default": str(live_settings.get("default_unknown_repo_visibility") or "restricted"),
        "visibility_rules_count": len(vis_rules) if isinstance(vis_rules, dict) else 0,
        "top_hubs": top_hubs,
        "sync_state": sync_state,
        "last_dream": dict(last_dream) if last_dream else None,
    }


def get_graph_payload(
    conn: sqlite3.Connection,
    include_historical: bool = False,
    collapse_reports: bool = False,
    entity_type: str = "",
    predicate: str = "",
    focus_entity: str = "",
    hops: int = 2,
    min_degree: int = 0,
) -> Dict[str, Any]:
    """Return full or ego-filtered Knowledge Graph nodes + edges + rich node telemetry (no 200 cap!)."""
    ent_map: Dict[str, Dict[str, Any]] = {}
    for r in conn.execute("SELECT name, entity_type, summary, aliases, updated_at FROM entities").fetchall():
        ent_map[r["name"]] = {
            "id": r["name"],
            "type": canonical_entity_type(r["entity_type"]),
            "raw_type": r["entity_type"],
            "summary": r["summary"] or "",
            "aliases": r["aliases"] or "",
            "updated_at": r["updated_at"] or "",
            "degree": 0,
            "in_degree": 0,
            "out_degree": 0,
            "report_count": 0,
            "top_predicates": [],
            "neighbors_preview": [],
        }

    sql = "SELECT id, subject, predicate, object, notes, valid_from, valid_until, weight, created_at FROM relations"
    if not include_historical:
        sql += " WHERE valid_until IS NULL OR valid_until = ''"
    sql += " ORDER BY id DESC"
    all_edges = [dict(r) for r in conn.execute(sql).fetchall()]

    node_preds: Dict[str, Counter] = defaultdict(Counter)
    node_nbrs: Dict[str, Set[str]] = defaultdict(set)

    # Ensure every endpoint exists in ent_map and compute directional degree + predicate profiles
    for e in all_edges:
        s_name, o_name, pred_name = e["subject"], e["object"], e["predicate"]
        for end in (s_name, o_name):
            if end not in ent_map:
                ent_map[end] = {
                    "id": end,
                    "type": "entity",
                    "raw_type": "entity",
                    "summary": "",
                    "aliases": "",
                    "updated_at": e.get("created_at") or "",
                    "degree": 0,
                    "in_degree": 0,
                    "out_degree": 0,
                    "report_count": 0,
                    "top_predicates": [],
                    "neighbors_preview": [],
                }
        ent_map[s_name]["degree"] += 1
        ent_map[s_name]["out_degree"] += 1
        ent_map[o_name]["degree"] += 1
        ent_map[o_name]["in_degree"] += 1
        node_preds[s_name][pred_name] += 1
        node_preds[o_name][pred_name] += 1
        if s_name != o_name:
            node_nbrs[s_name].add(o_name)
            node_nbrs[o_name].add(s_name)
        if ent_map[o_name]["type"] == "report":
            ent_map[s_name]["report_count"] += 1

    for nm, nd in ent_map.items():
        if node_preds.get(nm):
            nd["top_predicates"] = [p for p, _ in node_preds[nm].most_common(3)]
        if node_nbrs.get(nm):
            ranked_nbrs = sorted(node_nbrs[nm], key=lambda x: (-ent_map[x]["degree"], x.lower()))
            nd["neighbors_preview"] = ranked_nbrs[:4]

    # Filter edges
    filtered_edges = []
    for e in all_edges:
        if predicate and e["predicate"] != predicate:
            continue
        if collapse_reports and (ent_map[e["object"]]["type"] == "report" or ent_map[e["subject"]]["type"] == "report"):
            continue
        if entity_type and ent_map[e["subject"]]["type"] != entity_type and ent_map[e["object"]]["type"] != entity_type:
            continue
        filtered_edges.append(e)

    # Optional ego-network BFS expansion (if focus_entity matches 0 entities, return empty subgraph cleanly)
    matched_focus = True
    if focus_entity:
        fl = focus_entity.strip().lower()
        seeds = {n for n in ent_map if fl == n.lower() or fl in n.lower()}
        if not seeds:
            matched_focus = False
            filtered_edges = []
        else:
            adj: Dict[str, Set[str]] = defaultdict(set)
            for e in filtered_edges:
                adj[e["subject"]].add(e["object"])
                adj[e["object"]].add(e["subject"])
            keep = set(seeds)
            frontier = set(seeds)
            for _ in range(max(1, min(hops, 3))):
                nxt: Set[str] = set()
                for u in frontier:
                    nxt.update(adj.get(u, set()) - keep)
                keep.update(nxt)
                frontier = nxt
            filtered_edges = [e for e in filtered_edges if e["subject"] in keep and e["object"] in keep]

    # Track pre-density candidate node count so the UI can explain hidden single-link leaves cleanly
    cand_nodes: Set[str] = set()
    for e in filtered_edges:
        cand_nodes.add(e["subject"])
        cand_nodes.add(e["object"])

    # Optional minimum-degree backbone filter (disabled during explicit entity focus so all leaves show)
    req_min_deg = max(0, int(min_degree or 0))
    effective_min_deg = 0
    if req_min_deg > 1 and not focus_entity and len(cand_nodes) > 0:
        kept_core = {n for n in cand_nodes if ent_map[n]["degree"] >= req_min_deg}
        core_edges = [e for e in filtered_edges if e["subject"] in kept_core and e["object"] in kept_core]
        if len(kept_core) >= 4 and len(core_edges) >= 2:
            filtered_edges = core_edges
            effective_min_deg = req_min_deg

    used_nodes: Set[str] = set()
    for e in filtered_edges:
        used_nodes.add(e["subject"])
        used_nodes.add(e["object"])
    # Preserve exact focus seed nodes even if isolated or when their only edges are collapsed reports
    if focus_entity and matched_focus:
        fl = focus_entity.strip().lower()
        for n in ent_map:
            if fl == n.lower() or fl in n.lower():
                used_nodes.add(n)

    hidden_leaf_count = max(0, len(cand_nodes) - len(used_nodes)) if effective_min_deg > 1 else 0

    # Sort visible nodes by degree desc
    nodes_out = [ent_map[n] for n in sorted(used_nodes, key=lambda k: (-ent_map[k]["degree"], k.lower()))]
    pred_counts = Counter(e["predicate"] for e in all_edges)
    type_counts = Counter(n["type"] for n in ent_map.values())

    # Top hubs & full lightweight entity index for instant search-as-you-type autocomplete
    all_ranked = sorted(
        (n for n in ent_map.values() if n["degree"] > 0 or n["summary"]),
        key=lambda x: (-x["degree"], x["id"].lower()),
    )
    top_hubs = [
        {"id": n["id"], "type": n["type"], "degree": n["degree"]}
        for n in all_ranked
        if (not collapse_reports or n["type"] != "report")
    ][:14]
    entity_index = [
        {"id": n["id"], "type": n["type"], "degree": n["degree"], "summary": (n["summary"] or "")[:90]}
        for n in all_ranked[:900]
    ]

    return {
        "total_nodes": len(ent_map),
        "total_edges": len(all_edges),
        "candidate_nodes": len(cand_nodes),
        "shown_nodes": len(nodes_out),
        "shown_edges": len(filtered_edges),
        "effective_min_degree": effective_min_deg,
        "hidden_leaf_count": hidden_leaf_count,
        "predicates": [{"name": k, "count": v} for k, v in pred_counts.most_common(40)],
        "entity_types": [{"name": k, "count": v} for k, v in type_counts.most_common(30)],
        "top_hubs": top_hubs,
        "entity_index": entity_index,
        "nodes": nodes_out,
        "edges": filtered_edges,
    }


def get_entity_dossier(conn: sqlite3.Connection, entity_name: str) -> Dict[str, Any]:
    """Complete inspector payload for a single KG entity: summary, incoming/outgoing edges, linked memories & reports."""
    name = (entity_name or "").strip()
    ent = conn.execute("SELECT * FROM entities WHERE name = ?", (name,)).fetchone()
    outgoing = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM relations WHERE subject = ? ORDER BY valid_until IS NOT NULL, id DESC", (name,)
        ).fetchall()
    ]
    incoming = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM relations WHERE object = ? ORDER BY valid_until IS NOT NULL, id DESC", (name,)
        ).fetchall()
    ]
    related_memories = hybrid_memory_search(conn, name, limit=12)
    related_reports: List[Dict[str, Any]] = []
    for fts_q in build_smart_fts_queries(name):
        try:
            rows = conn.execute(
                """SELECT a.*, bm25(artifacts_fts) AS rank
                   FROM artifacts_fts
                   JOIN artifacts a ON a.id = artifacts_fts.rowid
                   WHERE artifacts_fts MATCH ?
                   ORDER BY rank LIMIT 10""",
                (fts_q,),
            ).fetchall()
            if rows:
                related_reports = [dict(r) for r in rows]
                break
        except sqlite3.OperationalError:
            continue
    return {
        "entity": dict(ent) if ent else {"name": name, "entity_type": "entity", "summary": "", "aliases": ""},
        "outgoing": outgoing,
        "incoming": incoming,
        "related_memories": related_memories,
        "related_reports": related_reports,
    }


def slice_lines_bounded(
    text: str,
    from_line: int = 1,
    lines: int = 120,
    max_chars: int = 12000,
) -> Dict[str, Any]:
    """
    1-indexed whole-line prefix-sum slicer with >=1-line forward-progress guarantee and next_from cursor.
    Always expects caller to have already applied full-file redact_secrets() before slicing.
    """
    norm = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    all_lines = norm.split("\n")
    total_lines = len(all_lines) if norm else 0
    start = max(1, int(from_line))
    line_limit = max(1, min(500, int(lines)))
    char_limit = max(256, min(120000, int(max_chars)))

    if total_lines == 0 or start > total_lines:
        return {
            "content": "",
            "from_line": start,
            "to_line": start - 1,
            "total_lines": total_lines,
            "lines_returned": 0,
            "chars": 0,
            "truncated": False,
            "next_from": None,
            "citation_suffix": "",
        }

    picked: List[str] = []
    acc_chars = 0
    idx = start - 1
    end_idx = min(total_lines, idx + line_limit)

    while idx < end_idx:
        ln = all_lines[idx]
        add_len = len(ln) + (1 if picked else 0)
        if picked and acc_chars + add_len > char_limit:
            break
        if not picked and len(ln) > char_limit:
            # >=1-line forward progress guarantee: clip pathological single line rather than returning 0 lines
            ln = ln[:char_limit]
            add_len = len(ln)
        picked.append(ln)
        acc_chars += add_len
        idx += 1

    to_line = start + len(picked) - 1
    truncated = to_line < total_lines
    next_from = (to_line + 1) if truncated else None
    return {
        "content": "\n".join(picked),
        "from_line": start,
        "to_line": to_line,
        "total_lines": total_lines,
        "lines_returned": len(picked),
        "chars": len("\n".join(picked)),
        "truncated": truncated,
        "next_from": next_from,
        "citation_suffix": f"#L{start}-L{to_line}",
    }


def read_artifact_content(
    conn: sqlite3.Connection,
    artifact_id: int,
    max_chars: int = 120000,
    cortex_dir: Path = CORTEX_DIR,
    from_line: Optional[int] = None,
    lines: Optional[int] = None,
) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
    if not row:
        return {"ok": False, "error": f"Artifact #{artifact_id} not found"}
    a = dict(row)
    candidates: List[Path] = []
    if a.get("mirror_path"):
        safe_m = safe_subpath(cortex_artifacts.DEFAULT_MIRROR_DIR, str(a["mirror_path"]), require_md=True)
        if safe_m is not None:
            candidates.append(safe_m)
    if a.get("file_path"):
        safe_f = is_allowed_artifact_file(Path(str(a["file_path"])), cortex_dir=cortex_dir)
        if safe_f is not None:
            candidates.append(safe_f)
    for p in candidates:
        if p.exists() and p.is_file():
            # Security invariant: ALWAYS redact & strip <private>/PEM blocks across the FULL raw file BEFORE slicing!
            raw_txt = p.read_text(encoding="utf-8", errors="replace")
            txt = redact_secrets(raw_txt)
            loc = str(a.get("mirror_path") or p.name)
            if from_line is not None or lines is not None:
                sliced = slice_lines_bounded(
                    txt,
                    from_line=1 if from_line is None else int(from_line),
                    lines=120 if lines is None else int(lines),
                    max_chars=max_chars,
                )
                return {
                    "ok": True,
                    "artifact": a,
                    "resolved_path": str(p),
                    "file_uri": p.resolve().as_uri(),
                    "citation": f"{loc}{sliced['citation_suffix']}" if sliced["citation_suffix"] else loc,
                    **sliced,
                }
            truncated = len(txt) > max_chars
            total_lines = len(txt.replace("\r\n", "\n").replace("\r", "\n").split("\n")) if txt else 0
            return {
                "ok": True,
                "artifact": a,
                "resolved_path": str(p),
                "file_uri": p.resolve().as_uri(),
                "citation": loc,
                "total_lines": total_lines,
                "content": txt[:max_chars],
                "truncated": truncated,
            }
    return {
        "ok": False,
        "artifact": a,
        "error": "Allowed local Markdown file or mirror not found on this host (run Sync Mirrors to pull from peer).",
    }


def get_cortex_status(cortex_dir: Path, conn: sqlite3.Connection) -> Dict[str, Any]:
    """Self-contained health & hygiene diagnostic (--status --json)."""
    stats = get_true_stats(cortex_dir, conn)
    try:
        qc = conn.execute("PRAGMA quick_check").fetchone()
        integrity = str(qc[0]) if qc else "unknown"
    except Exception as exc:
        integrity = f"error: {exc}"

    unredacted_ids: List[int] = []
    for row in conn.execute("SELECT id, title, content FROM memories WHERE superseded_by IS NULL").fetchall():
        blob = f"{row['title']}\n{row['content']}"
        if redact_secrets(blob) != blob:
            unredacted_ids.append(int(row["id"]))

    pending_dir = cortex_dir / ".capture_pending"
    pending_jobs = len(list(pending_dir.glob("*.json"))) if pending_dir.is_dir() else 0
    trackers_dir = cortex_dir / ".capture_trackers"
    tracked_convs = len(list(trackers_dir.glob("*.json"))) if trackers_dir.is_dir() else 0

    worker_notice = None
    statusline_state = "unknown"
    try:
        import cortex_runtime
        worker_notice = cortex_runtime.read_worker_notice(cortex_dir, consume=False)
    except Exception:
        pass
    try:
        import statusline as _sl
        statusline_state = _sl.statusline_state(cortex_dir)
    except Exception:
        pass

    return {
        "ok": integrity == "ok" and not worker_notice,
        "cortex_dir": str(cortex_dir),
        "db_integrity": integrity,
        "counts": stats.get("counts", {}),
        "last_dream": stats.get("last_dream"),
        "pending_capture_jobs": pending_jobs,
        "tracked_conversations": tracked_convs,
        "unredacted_active_memories": len(unredacted_ids),
        "unredacted_memory_ids": unredacted_ids[:20],
        "worker_notice": worker_notice,
        "statusline": statusline_state,
    }


# ---------------------------------------------------------------------------
# Portable JSON CLI (Used by Peer Mesh & Future Native Android App Client)
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Cortex 2.0 Portable JSON Engine CLI")
    parser.add_argument("--cortex-dir", default=str(CORTEX_DIR))
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("stats")
    sub.add_parser("status")
    p_rec = sub.add_parser("recall")
    p_rec.add_argument("query")
    p_rec.add_argument("--limit", type=int, default=8)
    p_rec.add_argument("--workspace", default="")
    p_gr = sub.add_parser("graph")
    p_gr.add_argument("--focus", default="")
    p_gr.add_argument("--collapse-reports", action="store_true")
    sub.add_parser("index-transcripts")
    sub.add_parser("rebuild-sketches")

    args = parser.parse_args()
    cdir = Path(args.cortex_dir)
    conn = init_cortex_db(cdir)
    try:
        if args.cmd == "stats":
            out = get_true_stats(cdir, conn)
        elif args.cmd == "status":
            out = get_cortex_status(cdir, conn)
        elif args.cmd == "recall":
            ensure_all_memory_sketches(conn)
            out = unified_recall(conn, args.query, limit_memories=args.limit, workspace_hint=args.workspace)
        elif args.cmd == "graph":
            out = get_graph_payload(conn, focus_entity=args.focus, collapse_reports=args.collapse_reports)
        elif args.cmd == "index-transcripts":
            out = index_local_transcripts(conn)
        elif args.cmd == "rebuild-sketches":
            n = ensure_all_memory_sketches(conn)
            out = {"ok": True, "sketches_updated": n}
        else:
            out = {"ok": False, "error": "unknown cmd"}
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
