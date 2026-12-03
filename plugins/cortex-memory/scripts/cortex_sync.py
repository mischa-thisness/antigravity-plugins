#!/usr/bin/env python3
"""
Bidirectional, lossless CRDT-style Cortex sync across Antigravity peers.
Merges SQLite tables (memories, entities, relations, artifacts, standing_intents) and profile docs
(SOUL.md, USER.md, HEARTBEAT.md) over the authenticated Tailscale Peer Mesh HTTPS daemon.
100% Python 3 stdlib; safe to run repeatedly (fully idempotent, never drops unique rows).
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import http.client
import json
import os
import shlex
import socket
import sqlite3
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from mesh_peer_policy import find_mesh_credential, mesh_credential_configured, require_mesh_peer_url  # noqa: E402
from private_files import connect_private, private_dir, write_private_bytes  # noqa: E402

CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))
MESH_DIR = Path.home() / ".config" / "antigravity-mesh"
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"
PROFILE_DOCS = ("SOUL.md", "USER.md", "HEARTBEAT.md")
SNAPSHOT_KEYS = ("memories", "entities", "relations", "artifacts", "standing_intents", "routines", "docs")
SYNC_PROTO = 2  # 1 = legacy full JSON snapshot; 2 = per-section deltas, gzip transport, remote self-cleanup
DAEMON_MAX_FILE_BYTES = 5 * 1024 * 1024  # peer_daemon.MAX_FILE_BYTES: larger writes/reads are refused
DELTA_OVERLAP_S = 120  # re-send rows this close to the mark (writes committing while the export ran)
STALE_TEMP_S = 15 * 60  # proto-2 peers delete leftover sync temp files older than this
LEGACY_REPROBE_S = 24 * 3600  # how long to remember that a peer only speaks the legacy protocol

ROUTINES_SCHEMA_SQL = """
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
"""


# Origin tagging. origin_host '' = written on this machine; otherwise the peer the row came from (a peer can
# never claim to be this machine: merge_snapshot rewrites that to 'peer'). origin_actor '' or 'local' = the user
# or a local tool; 'bridge' = the Grok bridge. Only rows written here by a local actor are loaded into the
# SessionStart systemMessage (session_boot.py); everything else is data.
ORIGIN_TABLES = ("memories", "standing_intents", "routines")
BRIDGE_ORIGIN_TAG = "origin:grokbot-bridge"
MAX_CLOCK_SKEW_S = 300  # incoming rows stamped further in the future than this never override local rows
PENDING_DOCS_DIRNAME = "incoming"  # peer copies of SOUL/USER/HEARTBEAT wait here for --accept-docs


def ensure_origin_columns(conn: sqlite3.Connection, tables: Tuple[str, ...] = ORIGIN_TABLES) -> None:
    for table in tables:
        if not _table_exists(conn, table):
            continue
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for col in ("origin_host", "origin_actor"):
            if col in cols:
                continue
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError as exc:  # another process added it first
                if "duplicate column" not in str(exc).lower():
                    raise


def local_self_name() -> str:
    try:
        if PEERS_FILE.exists():
            s = (json.loads(PEERS_FILE.read_text(encoding="utf-8")).get("self") or "").strip()
            if s:
                return s
    except Exception:
        pass
    return socket.gethostname().split(".")[0].strip() or "local"


def _clean_label(val: Any, max_len: int = 64) -> str:
    return "".join(ch for ch in str(val or "") if ch.isalnum() or ch in "._-")[:max_len]


def _incoming_origin(row: Dict[str, Any], snapshot_self: str, local_self: str) -> Tuple[str, str]:
    """(origin_host, origin_actor) to store for a row merged from a peer. Never '' / this machine."""
    host = _clean_label(row.get("origin_host")) or _clean_label(snapshot_self)
    if not host or host.lower() == local_self.lower():
        host = "peer"
    actor = _clean_label(row.get("origin_actor"), 16).lower() or "local"
    if BRIDGE_ORIGIN_TAG in str(row.get("tags") or ""):
        actor = "bridge"
    return host, actor


def _future_limit() -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=MAX_CLOCK_SKEW_S)).strftime("%Y-%m-%d %H:%M:%S")


def _is_future(val: Any, limit: str) -> bool:
    return _norm_ts(val)[:19] > limit


def _clamp_ts(val: Any, limit: str) -> Any:
    """A timestamp no later than now: future stamps from a peer are replaced by the current time."""
    if val and _is_future(val, limit):
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return val


def _ensure_standing_intents_updated_at(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(standing_intents)").fetchall()}
    if "updated_at" not in cols:
        conn.execute("ALTER TABLE standing_intents ADD COLUMN updated_at TEXT DEFAULT NULL")
        conn.execute(
            "UPDATE standing_intents SET updated_at = COALESCE(last_checked_at, created_at, datetime('now')) "
            "WHERE updated_at IS NULL"
        )


def ensure_db(cortex_dir: Path) -> sqlite3.Connection:
    private_dir(cortex_dir)
    conn = connect_private(cortex_dir / "cortex.db", timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.executescript(
        """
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
        CREATE TABLE IF NOT EXISTS artifacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            host TEXT NOT NULL,
            file_path TEXT NOT NULL,
            filename TEXT NOT NULL DEFAULT '',
            conversation_id TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            doc_type TEXT NOT NULL DEFAULT 'report',
            headings TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            mirror_path TEXT NOT NULL DEFAULT '',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            sha256 TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'brain',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(host, file_path)
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS artifacts_fts USING fts5(
            title, summary, headings, tags, doc_type, host, filename, file_path,
            content='artifacts', content_rowid='id'
        );
        CREATE TRIGGER IF NOT EXISTS artifacts_ai AFTER INSERT ON artifacts BEGIN
            INSERT INTO artifacts_fts(rowid, title, summary, headings, tags, doc_type, host, filename, file_path)
            VALUES (new.id, new.title, new.summary, new.headings, new.tags, new.doc_type, new.host, new.filename, new.file_path);
        END;
        CREATE TRIGGER IF NOT EXISTS artifacts_ad AFTER DELETE ON artifacts BEGIN
            INSERT INTO artifacts_fts(artifacts_fts, rowid, title, summary, headings, tags, doc_type, host, filename, file_path)
            VALUES ('delete', old.id, old.title, old.summary, old.headings, old.tags, old.doc_type, old.host, old.filename, old.file_path);
        END;
        CREATE TRIGGER IF NOT EXISTS artifacts_au AFTER UPDATE ON artifacts BEGIN
            INSERT INTO artifacts_fts(artifacts_fts, rowid, title, summary, headings, tags, doc_type, host, filename, file_path)
            VALUES ('delete', old.id, old.title, old.summary, old.headings, old.tags, old.doc_type, old.host, old.filename, old.file_path);
            INSERT INTO artifacts_fts(rowid, title, summary, headings, tags, doc_type, host, filename, file_path)
            VALUES (new.id, new.title, new.summary, new.headings, new.tags, new.doc_type, new.host, new.filename, new.file_path);
        END;
        """
    )
    _ensure_standing_intents_updated_at(conn)
    ensure_origin_columns(conn)
    conn.commit()
    return conn


def _norm_key(s: str) -> str:
    return " ".join((s or "").strip().lower().split())


def _content_sha(content: str) -> str:
    return hashlib.sha256(_norm_key(content).encode("utf-8")).hexdigest()[:16]


def _norm_ts(val: Optional[str]) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    s = s.replace("T", " ")
    if s.endswith("Z"):
        s = s[:-1]
    elif "+" in s[10:]:
        s = s[: s.rfind("+")]
    return s.strip()


def _norm_artifact_key(host: str, file_path: str) -> Tuple[str, str]:
    return (host.strip().lower(), file_path.strip().replace("\\", "/").lower())


def _canonical_lf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _chg(*vals: Any) -> str:
    """Comparable 'YYYY-MM-DD HH:MM:SS' change stamp: the newest of the given timestamp values."""
    return max((_norm_ts(v)[:19] for v in vals), default="")


def _ts_minus(mark: str, seconds: float) -> Optional[str]:
    try:
        dt = datetime.strptime(_chg(mark), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return (dt - timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")


def export_snapshot(cortex_dir: Path = CORTEX_DIR, since: Optional[Dict[str, str]] = None, overlap_s: Optional[float] = None) -> Dict[str, Any]:
    """Export the Cortex snapshot. since=None exports everything; with {section: mark} a section that has a
    mark only carries rows changed after (mark - overlap_s), plus what merge_snapshot needs to apply them."""
    overlap = DELTA_OVERLAP_S if overlap_s is None else overlap_s
    exported = datetime.now(timezone.utc)
    now_mark = exported.strftime("%Y-%m-%d %H:%M:%S")

    def bound(key: str) -> Optional[str]:
        mark = (since or {}).get(key)
        return _ts_minus(mark, overlap) if mark else None

    self_name = local_self_name()
    conn = ensure_db(cortex_dir)
    try:
        all_mem_rows = conn.execute(
            "SELECT id, category, title, content, tags, importance, pinned, superseded_by, created_at, updated_at, "
            "origin_host, origin_actor FROM memories ORDER BY id ASC"
        ).fetchall()
        id_to_key: Dict[int, str] = {r["id"]: _norm_key(r["title"]) for r in all_mem_rows}

        memories: List[Dict[str, Any]] = []
        superseded_memories: List[Dict[str, Any]] = []
        for r in all_mem_rows:
            d = dict(r)
            dkey = _norm_key(d["title"])
            csha = _content_sha(d["content"])
            if d["superseded_by"] is None:
                memories.append(
                    {
                        "dedupe_key": dkey,
                        "content_sha": csha,
                        "category": d["category"],
                        "title": d["title"],
                        "content": d["content"],
                        "tags": d["tags"],
                        "importance": d["importance"],
                        "pinned": d["pinned"],
                        "superseded_by": None,
                        "created_at": d["created_at"],
                        "updated_at": d["updated_at"],
                        "origin_host": d["origin_host"] or self_name,
                        "origin_actor": d["origin_actor"] or "local",
                    }
                )
            else:
                superseded_memories.append(
                    {
                        "dedupe_key": dkey,
                        "content_sha": csha,
                        "category": d["category"],
                        "title": d["title"],
                        "superseded_by": d["superseded_by"],
                        "superseded_by_key": id_to_key.get(d["superseded_by"]),
                        "created_at": d["created_at"],
                        "updated_at": d["updated_at"],
                    }
                )

        entities = [
            dict(r)
            for r in conn.execute(
                "SELECT name, entity_type, summary, updated_at FROM entities ORDER BY name ASC"
            ).fetchall()
        ]
        relations = [
            dict(r)
            for r in conn.execute(
                "SELECT subject, predicate, object, notes, created_at FROM relations ORDER BY id ASC"
            ).fetchall()
        ]
        artifacts = [
            dict(r)
            for r in conn.execute(
                "SELECT host, file_path, filename, conversation_id, title, doc_type, headings, summary, "
                "tags, mirror_path, size_bytes, sha256, source, created_at, updated_at "
                "FROM artifacts ORDER BY id ASC"
            ).fetchall()
        ]
        intents = [
            dict(r)
            for r in conn.execute(
                "SELECT title, directive, cadence_hint, status, priority, last_checked_at, created_at, updated_at, "
                "origin_host, origin_actor FROM standing_intents ORDER BY id ASC"
            ).fetchall()
        ]
        routines: List[Dict[str, Any]] = []
        if _table_exists(conn, "routines"):
            routines = [
                dict(r)
                for r in conn.execute(
                    "SELECT slug, title, description, parameters_json, steps_markdown, verification, "
                    "schedule_hint, run_count, last_run_at, updated_at, origin_host, origin_actor "
                    "FROM routines ORDER BY slug ASC"
                ).fetchall()
            ]
    finally:
        conn.close()

    docs: Dict[str, Any] = {}
    for doc_name in PROFILE_DOCS:
        fp = cortex_dir / doc_name
        if fp.exists():
            mtime = fp.stat().st_mtime
            if bound("docs") is not None and _chg(datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")) <= bound("docs"):
                continue
            txt = _canonical_lf(fp.read_text(encoding="utf-8", errors="replace"))
            docs[doc_name] = {
                "content": txt,
                "mtime": mtime,
                "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest(),
            }

    for row in intents + routines:
        row["origin_host"] = row.get("origin_host") or self_name
        row["origin_actor"] = row.get("origin_actor") or "local"

    if since is not None:
        b = bound("memories")
        if b is not None:
            # A tombstone travels with the active rows it refers to: merge_snapshot uses them to tell a same-title
            # replacement from a plain supersession, exactly as it does with a full snapshot.
            superseded_memories = [t for t in superseded_memories if _chg(t["updated_at"], t["created_at"]) > b]
            keep = {t["dedupe_key"] for t in superseded_memories} | {t["superseded_by_key"] for t in superseded_memories if t.get("superseded_by_key")}
            memories = [m for m in memories if _chg(m["updated_at"], m["created_at"]) > b or m["dedupe_key"] in keep]
        b = bound("entities")
        if b is not None:
            entities = [e for e in entities if _chg(e["updated_at"]) > b]
        b = bound("relations")
        if b is not None:
            # Relations carry no updated_at; a notes change (kg_upsert_relation) bumps both endpoint entities.
            touched = {e["name"] for e in entities} if bound("entities") is not None else set()
            relations = [r for r in relations if _chg(r["created_at"]) > b or r["subject"] in touched or r["object"] in touched]
        b = bound("artifacts")
        if b is not None:
            artifacts = [a for a in artifacts if _chg(a["updated_at"], a["created_at"]) > b]
        b = bound("standing_intents")
        if b is not None:
            intents = [i for i in intents if _chg(i["updated_at"], i["last_checked_at"], i["created_at"]) > b]
        b = bound("routines")
        if b is not None:
            routines = [r for r in routines if _chg(r["updated_at"], r["last_run_at"]) > b]

    return {
        "schema_version": 3,
        "proto": SYNC_PROTO,
        "delta": since is not None,
        "exported_utc": exported.isoformat(),
        "origin_self": self_name,
        # Marks the receiver hands back for the next delta: this exporter's clock at export time, the same
        # clock that stamps its own writes. Older peers ignore these keys.
        "high_water": {k: now_mark for k in SNAPSHOT_KEYS},
        "memories": memories,
        "superseded_memories": superseded_memories,
        "entities": entities,
        "relations": relations,
        "artifacts": artifacts,
        "standing_intents": intents,
        "routines": routines,
        "docs": docs,
    }


def snapshot_row_count(snap: Dict[str, Any]) -> int:
    return sum(len(snap.get(k) or []) for k in ("memories", "superseded_memories", "entities", "relations", "artifacts", "standing_intents", "routines", "docs"))


def merge_snapshot(incoming: Dict[str, Any], cortex_dir: Path = CORTEX_DIR) -> Dict[str, Any]:
    conn = ensure_db(cortex_dir)
    local_self = local_self_name()
    snap_self = str(incoming.get("origin_self") or "")
    limit = _future_limit()
    now_s = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def origin_of(row: Dict[str, Any]) -> Tuple[str, str]:
        return _incoming_origin(row, snap_self, local_self)

    stats = {
        "memories_added": 0,
        "memories_updated": 0,
        "memories_superseded": 0,
        "entities_upserted": 0,
        "relations_upserted": 0,
        "artifacts_added": 0,
        "artifacts_updated": 0,
        "intents_added": 0,
        "intents_updated": 0,
        "routines_added": 0,
        "routines_updated": 0,
        "future_dated_skipped": 0,
        "docs_updated": [],
        "docs_pending": [],
    }
    try:
        # 1. Merge active memories + superseded tombstones so supersessions propagate and never resurrect
        existing_mems: Dict[str, sqlite3.Row] = {}
        local_tombstones_by_key: Dict[str, str] = {}
        local_tombstones_exact: Dict[Tuple[str, str], str] = {}

        for row in conn.execute("SELECT * FROM memories ORDER BY id ASC").fetchall():
            rkey = _norm_key(row["title"])
            rupd = _norm_ts(row["updated_at"] or row["created_at"])
            if row["superseded_by"] is None:
                existing_mems[rkey] = row
            else:
                if rupd >= local_tombstones_by_key.get(rkey, ""):
                    local_tombstones_by_key[rkey] = rupd
                rcsha = _content_sha(row["content"])
                if rupd >= local_tombstones_exact.get((rkey, rcsha), ""):
                    local_tombstones_exact[(rkey, rcsha)] = rupd

        incoming_active: List[Dict[str, Any]] = []
        incoming_tombstones: List[Dict[str, Any]] = list(incoming.get("superseded_memories") or [])
        for m in incoming.get("memories") or []:
            if not isinstance(m, dict):
                continue
            if m.get("superseded_by") is not None:
                incoming_tombstones.append(m)
            else:
                incoming_active.append(m)

        incoming_active_ts: Dict[str, str] = {}
        for m in incoming_active:
            title = (m.get("title") or "").strip()
            if not title:
                continue
            k = (m.get("dedupe_key") or _norm_key(title)).strip()
            ts = _norm_ts(m.get("updated_at") or m.get("created_at"))
            if ts >= incoming_active_ts.get(k, ""):
                incoming_active_ts[k] = ts

        for m in incoming_active:
            title = (m.get("title") or "").strip()
            content = (m.get("content") or "").strip()
            if not title or not content:
                continue
            key = (m.get("dedupe_key") or _norm_key(title)).strip()
            csha = m.get("content_sha") or _content_sha(content)
            inc_upd_raw = str(m.get("updated_at") or m.get("created_at") or "")
            future = _is_future(inc_upd_raw, limit)
            inc_upd_raw = str(_clamp_ts(inc_upd_raw, limit) or "")
            inc_upd = _norm_ts(inc_upd_raw)
            inc_crt = str(_clamp_ts(m.get("created_at"), limit) or inc_upd_raw or now_s)

            # Never resurrect a memory already superseded locally at the same or newer timestamp
            exact_tomb_ts = local_tombstones_exact.get((key, csha), "")
            if exact_tomb_ts and exact_tomb_ts >= inc_upd:
                continue
            key_tomb_ts = local_tombstones_by_key.get(key, "")
            if key_tomb_ts and key not in existing_mems and key_tomb_ts >= inc_upd:
                continue

            cur = existing_mems.get(key)
            if cur is None:
                o_host, o_actor = origin_of(m)
                cur_exec = conn.execute(
                    """INSERT INTO memories (category, title, content, tags, importance, pinned, created_at, updated_at,
                                             origin_host, origin_actor)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        m.get("category", "fact"),
                        title,
                        content,
                        m.get("tags", ""),
                        int(m.get("importance", 3)),
                        1 if m.get("pinned") else 0,
                        inc_crt,
                        inc_upd_raw or inc_crt,
                        o_host,
                        o_actor,
                    ),
                )
                new_row = conn.execute("SELECT * FROM memories WHERE id = ?", (cur_exec.lastrowid,)).fetchone()
                if new_row is not None:
                    existing_mems[key] = new_row
                stats["memories_added"] += 1
            else:
                cur_upd = _norm_ts(cur["updated_at"] or cur["created_at"])
                if future:
                    # A peer stamping rows in the future must not win every later merge.
                    stats["future_dated_skipped"] += 1
                    continue
                if inc_upd > cur_upd and (
                    cur["content"].strip() != content
                    or (cur["tags"] or "") != (m.get("tags") or "")
                    or int(cur["importance"]) != int(m.get("importance", cur["importance"]))
                    or int(cur["pinned"]) != (1 if m.get("pinned") else 0)
                ):
                    # The row becomes the peer's once its text changes; tag/importance-only edits keep its origin.
                    # Dropping the bridge tag is not a tag-only edit: rows written before the origin columns
                    # existed are marked as bridge rows only by that tag, so a peer must not strip it.
                    bridge_tag_dropped = BRIDGE_ORIGIN_TAG in (cur["tags"] or "") and BRIDGE_ORIGIN_TAG not in str(
                        m.get("tags") or ""
                    )
                    if (
                        cur["content"].strip() != content
                        or m.get("category", cur["category"]) != cur["category"]
                        or bridge_tag_dropped
                    ):
                        o_host, o_actor = origin_of(m)
                    else:
                        o_host, o_actor = cur["origin_host"], cur["origin_actor"]
                    conn.execute(
                        """UPDATE memories
                           SET category = ?, content = ?, tags = ?, importance = ?, pinned = ?, updated_at = ?,
                               origin_host = ?, origin_actor = ?
                           WHERE id = ?""",
                        (
                            m.get("category", cur["category"]),
                            content,
                            m.get("tags", cur["tags"]),
                            int(m.get("importance", cur["importance"])),
                            1 if m.get("pinned") else 0,
                            inc_upd_raw,
                            o_host,
                            o_actor,
                            cur["id"],
                        ),
                    )
                    refreshed = conn.execute("SELECT * FROM memories WHERE id = ?", (cur["id"],)).fetchone()
                    if refreshed is not None:
                        existing_mems[key] = refreshed
                    stats["memories_updated"] += 1

        # Apply incoming superseded tombstones so supersessions propagate across peers
        for t in incoming_tombstones:
            if not isinstance(t, dict):
                continue
            title = (t.get("title") or "").strip()
            key = (t.get("dedupe_key") or _norm_key(title)).strip()
            if not key:
                continue
            tomb_upd_raw = str(t.get("updated_at") or t.get("created_at") or now_s)
            if _is_future(tomb_upd_raw, limit):
                stats["future_dated_skipped"] += 1
                continue
            tomb_upd = _norm_ts(tomb_upd_raw)
            tomb_csha = (t.get("content_sha") or "").strip()
            sup_by_key = (t.get("superseded_by_key") or "").strip()
            sup_by_id = existing_mems[sup_by_key]["id"] if sup_by_key and sup_by_key in existing_mems else -1

            cur = existing_mems.get(key)
            same_title_replacement = bool(incoming_active_ts.get(key)) or (sup_by_key == key)
            if cur is not None:
                cur_upd = _norm_ts(cur["updated_at"] or cur["created_at"])
                cur_csha = _content_sha(cur["content"])
                exact_match = bool(tomb_csha) and tomb_csha == cur_csha and tomb_upd >= cur_upd
                should_supersede_cur = exact_match or (not same_title_replacement and tomb_upd >= cur_upd)
                if should_supersede_cur:
                    best_ts = tomb_upd_raw if tomb_upd >= cur_upd else str(cur["updated_at"] or tomb_upd_raw)
                    conn.execute(
                        "UPDATE memories SET superseded_by = ?, updated_at = ? WHERE id = ?",
                        (sup_by_id, best_ts, cur["id"]),
                    )
                    del existing_mems[key]
                    local_tombstones_by_key[key] = max(local_tombstones_by_key.get(key, ""), _norm_ts(best_ts))
                    local_tombstones_exact[(key, cur_csha)] = max(
                        local_tombstones_exact.get((key, cur_csha), ""), _norm_ts(best_ts)
                    )
                    stats["memories_superseded"] += 1
                elif tomb_csha and (key, tomb_csha) not in local_tombstones_exact:
                    # Active row is the newer same-title replacement; persist tombstone for old content_sha
                    # so stale peers never resurrect the superseded version.
                    conn.execute(
                        """INSERT INTO memories (category, title, content, tags, importance, pinned, superseded_by, created_at, updated_at)
                           VALUES (?, ?, ?, '', 1, 0, ?, ?, ?)""",
                        (
                            t.get("category", "fact"),
                            title or key,
                            t.get("content") or f"[superseded:{tomb_csha}]",
                            cur["id"] if sup_by_key == key else sup_by_id,
                            str(t.get("created_at") or tomb_upd_raw),
                            tomb_upd_raw,
                        ),
                    )
                    local_tombstones_by_key[key] = max(local_tombstones_by_key.get(key, ""), tomb_upd)
                    local_tombstones_exact[(key, tomb_csha)] = tomb_upd
                    stats["memories_superseded"] += 1
            elif (
                (tomb_csha and (key, tomb_csha) not in local_tombstones_exact)
                or key not in local_tombstones_by_key
                or tomb_upd > local_tombstones_by_key[key]
            ):
                # Persist lightweight tombstone so 3+ peer syncs also never resurrect this key
                conn.execute(
                    """INSERT INTO memories (category, title, content, tags, importance, pinned, superseded_by, created_at, updated_at)
                       VALUES (?, ?, ?, '', 1, 0, ?, ?, ?)""",
                    (
                        t.get("category", "fact"),
                        title or key,
                        t.get("content") or f"[superseded:{tomb_csha}]",
                        sup_by_id,
                        str(t.get("created_at") or tomb_upd_raw),
                        tomb_upd_raw,
                    ),
                )
                local_tombstones_by_key[key] = max(local_tombstones_by_key.get(key, ""), tomb_upd)
                if tomb_csha:
                    local_tombstones_exact[(key, tomb_csha)] = tomb_upd
                stats["memories_superseded"] += 1

        # 2. Merge entities
        for e in incoming.get("entities") or []:
            name = (e.get("name") or "").strip()
            if not name:
                continue
            cur = conn.execute("SELECT * FROM entities WHERE name = ?", (name,)).fetchone()
            inc_upd = str(_clamp_ts(e.get("updated_at"), limit) or "")
            inc_sum = (e.get("summary") or "").strip()
            if cur is None:
                conn.execute(
                    "INSERT INTO entities(name, entity_type, summary, updated_at) VALUES(?, ?, ?, ?)",
                    (name, e.get("entity_type", "concept"), inc_sum, inc_upd or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")),
                )
                stats["entities_upserted"] += 1
            else:
                best_sum = inc_sum if len(inc_sum) > len(cur["summary"] or "") else (cur["summary"] or "")
                best_upd = max(str(cur["updated_at"] or ""), inc_upd)
                if best_sum != (cur["summary"] or "") or best_upd != str(cur["updated_at"] or ""):
                    conn.execute(
                        "UPDATE entities SET entity_type = ?, summary = ?, updated_at = ? WHERE name = ?",
                        (e.get("entity_type") or cur["entity_type"], best_sum, best_upd, name),
                    )
                    stats["entities_upserted"] += 1

        # 3. Merge relations (UNIQUE subject, predicate, object)
        for r in incoming.get("relations") or []:
            s = (r.get("subject") or "").strip()
            p = (r.get("predicate") or "").strip()
            o = (r.get("object") or "").strip()
            if not (s and p and o):
                continue
            inc_notes = (r.get("notes") or "").strip()
            cur = conn.execute(
                "SELECT id, notes FROM relations WHERE subject = ? AND predicate = ? AND object = ?",
                (s, p, o),
            ).fetchone()
            if cur is None:
                conn.execute(
                    "INSERT INTO relations(subject, predicate, object, notes, created_at) VALUES(?, ?, ?, ?, ?)",
                    (s, p, o, inc_notes, _clamp_ts(r.get("created_at"), limit) or now_s),
                )
                stats["relations_upserted"] += 1
            elif len(inc_notes) > len((cur["notes"] or "").strip()):
                conn.execute("UPDATE relations SET notes = ? WHERE id = ?", (inc_notes, cur["id"]))
                stats["relations_upserted"] += 1

        # 4. Merge artifacts keyed by normalized (host, file_path)
        existing_arts: Dict[Tuple[str, str], sqlite3.Row] = {}
        for row in conn.execute("SELECT * FROM artifacts").fetchall():
            existing_arts[_norm_artifact_key(row["host"], row["file_path"])] = row

        for a in incoming.get("artifacts") or []:
            host = (a.get("host") or "").strip()
            fp = (a.get("file_path") or "").strip()
            title = (a.get("title") or "").strip()
            if not (host and fp and title):
                continue
            key = _norm_artifact_key(host, fp)
            inc_upd = str(a.get("updated_at") or a.get("created_at") or "")
            future = _is_future(inc_upd, limit)
            inc_upd = str(_clamp_ts(inc_upd, limit) or "")
            inc_crt = str(_clamp_ts(a.get("created_at"), limit) or inc_upd or now_s)
            cur = existing_arts.get(key)
            if cur is not None and future:
                stats["future_dated_skipped"] += 1
                continue
            if cur is None:
                conn.execute(
                    """INSERT INTO artifacts
                       (host, file_path, filename, conversation_id, title, doc_type, headings, summary, tags,
                        mirror_path, size_bytes, sha256, source, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        host,
                        fp,
                        a.get("filename", ""),
                        a.get("conversation_id", ""),
                        title,
                        a.get("doc_type", "report"),
                        a.get("headings", ""),
                        a.get("summary", ""),
                        a.get("tags", ""),
                        a.get("mirror_path", ""),
                        int(a.get("size_bytes", 0)),
                        a.get("sha256", ""),
                        a.get("source", "brain"),
                        inc_crt,
                        inc_upd or inc_crt,
                    ),
                )
                stats["artifacts_added"] += 1
            else:
                cur_upd = str(cur["updated_at"] or cur["created_at"] or "")
                inc_sha = a.get("sha256", "")
                if (inc_upd > cur_upd) or (
                    inc_upd == cur_upd
                    and (
                        (inc_sha and inc_sha != (cur["sha256"] or ""))
                        or len(a.get("summary") or "") > len(cur["summary"] or "")
                        or (bool(a.get("mirror_path")) and not cur["mirror_path"])
                    )
                ):
                    conn.execute(
                        """UPDATE artifacts
                           SET filename = ?, conversation_id = ?, title = ?, doc_type = ?, headings = ?,
                               summary = ?, tags = ?, mirror_path = ?, size_bytes = ?, sha256 = ?,
                               source = ?, updated_at = ?
                           WHERE id = ?""",
                        (
                            a.get("filename") or cur["filename"],
                            a.get("conversation_id") or cur["conversation_id"],
                            title,
                            a.get("doc_type") or cur["doc_type"],
                            a.get("headings") or cur["headings"],
                            a.get("summary") or cur["summary"],
                            a.get("tags") or cur["tags"],
                            a.get("mirror_path") or cur["mirror_path"],
                            int(a.get("size_bytes") or cur["size_bytes"]),
                            inc_sha or cur["sha256"],
                            a.get("source") or cur["source"],
                            max(cur_upd, inc_upd),
                            cur["id"],
                        ),
                    )
                    stats["artifacts_updated"] += 1

        # 5. Merge standing intents keyed by normalized title using max(updated_at, last_checked_at)
        existing_intents: Dict[str, sqlite3.Row] = {}
        for row in conn.execute("SELECT * FROM standing_intents").fetchall():
            existing_intents[_norm_key(row["title"])] = row

        for it in incoming.get("standing_intents") or []:
            title = (it.get("title") or "").strip()
            if not title:
                continue
            key = _norm_key(title)
            cur = existing_intents.get(key)
            future = _is_future(it.get("updated_at"), limit) or _is_future(it.get("last_checked_at"), limit)
            if future and cur is not None:
                stats["future_dated_skipped"] += 1
                continue
            it = dict(it)
            for ts_key in ("created_at", "updated_at", "last_checked_at"):
                it[ts_key] = _clamp_ts(it.get(ts_key), limit)
            inc_crt = it.get("created_at") or now_s
            inc_upd_raw = it.get("updated_at") or it.get("last_checked_at") or inc_crt
            if cur is None:
                o_host, o_actor = origin_of(it)
                conn.execute(
                    """INSERT INTO standing_intents
                       (title, directive, cadence_hint, status, priority, last_checked_at, created_at, updated_at,
                        origin_host, origin_actor)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        title,
                        it.get("directive", ""),
                        it.get("cadence_hint", "continuous"),
                        it.get("status", "active"),
                        int(it.get("priority", 3)),
                        it.get("last_checked_at"),
                        inc_crt,
                        inc_upd_raw,
                        o_host,
                        o_actor,
                    ),
                )
                stats["intents_added"] += 1
            else:
                inc_ver = max(_norm_ts(it.get("updated_at")), _norm_ts(it.get("last_checked_at")))
                cur_ver = max(_norm_ts(cur["updated_at"]), _norm_ts(cur["last_checked_at"]))
                if inc_ver > cur_ver:
                    best_chk = it.get("last_checked_at") if _norm_ts(it.get("last_checked_at")) >= _norm_ts(cur["last_checked_at"]) else cur["last_checked_at"]
                    best_upd = it.get("updated_at") or it.get("last_checked_at") or cur["updated_at"]
                    new_directive = it.get("directive") or cur["directive"]
                    # A peer that rewrites the directive takes ownership (so it stops loading at SessionStart);
                    # heartbeat and status changes keep the row's origin.
                    if new_directive != cur["directive"]:
                        o_host, o_actor = origin_of(it)
                    else:
                        o_host, o_actor = cur["origin_host"], cur["origin_actor"]
                    conn.execute(
                        """UPDATE standing_intents
                           SET directive = ?, cadence_hint = ?, status = ?, priority = ?, last_checked_at = ?, updated_at = ?,
                               origin_host = ?, origin_actor = ?
                           WHERE id = ?""",
                        (
                            new_directive,
                            it.get("cadence_hint") or cur["cadence_hint"],
                            it.get("status") or cur["status"],
                            int(it.get("priority", cur["priority"])),
                            best_chk,
                            best_upd,
                            o_host,
                            o_actor,
                            cur["id"],
                        ),
                    )
                    stats["intents_updated"] += 1

        # 6. Merge Agency Engine routines table (if present in incoming snapshot)
        incoming_routines = incoming.get("routines") or []
        if incoming_routines:
            conn.executescript(ROUTINES_SCHEMA_SQL)
            ensure_origin_columns(conn, ("routines",))
            existing_routines: Dict[str, sqlite3.Row] = {
                row["slug"]: row for row in conn.execute("SELECT * FROM routines").fetchall()
            }
            for rt in incoming_routines:
                if not isinstance(rt, dict):
                    continue
                slug = (rt.get("slug") or "").strip()
                if not slug:
                    continue
                cur = existing_routines.get(slug)
                if cur is not None and (_is_future(rt.get("updated_at"), limit) or _is_future(rt.get("last_run_at"), limit)):
                    stats["future_dated_skipped"] += 1
                    continue
                inc_upd_raw = str(_clamp_ts(rt.get("updated_at"), limit) or now_s)
                if cur is None:
                    o_host, o_actor = origin_of(rt)
                    conn.execute(
                        """INSERT INTO routines
                           (slug, title, description, parameters_json, steps_markdown, verification,
                            schedule_hint, run_count, last_run_at, updated_at, origin_host, origin_actor)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            slug,
                            rt.get("title") or slug,
                            rt.get("description") or "",
                            rt.get("parameters_json") or "[]",
                            rt.get("steps_markdown") or "",
                            rt.get("verification") or "",
                            rt.get("schedule_hint") or "",
                            int(rt.get("run_count") or 0),
                            _clamp_ts(rt.get("last_run_at"), limit),
                            inc_upd_raw,
                            o_host,
                            o_actor,
                        ),
                    )
                    stats["routines_added"] += 1
                else:
                    inc_upd = _norm_ts(inc_upd_raw)
                    cur_upd = _norm_ts(cur["updated_at"])
                    best_runs = max(int(cur["run_count"] or 0), int(rt.get("run_count") or 0))
                    inc_last_run = rt.get("last_run_at")
                    cur_last_run = cur["last_run_at"]
                    best_last_run = inc_last_run if _norm_ts(inc_last_run) > _norm_ts(cur_last_run) else cur_last_run
                    # Routines are playbooks an agent may promote to a skill: a peer never rewrites one saved on
                    # this machine (only run counters merge); copies that came from a peer follow newer edits.
                    playbook_newer = inc_upd > cur_upd and bool(cur["origin_host"])
                    o_host, o_actor = origin_of(rt) if playbook_newer else (cur["origin_host"], cur["origin_actor"])
                    counters_changed = (best_runs != int(cur["run_count"] or 0)) or (best_last_run != cur_last_run)
                    if playbook_newer or counters_changed:
                        conn.execute(
                            """UPDATE routines
                               SET title = ?, description = ?, parameters_json = ?, steps_markdown = ?,
                                   verification = ?, schedule_hint = ?, run_count = ?, last_run_at = ?, updated_at = ?,
                                   origin_host = ?, origin_actor = ?
                               WHERE slug = ?""",
                            (
                                (rt.get("title") or cur["title"]) if playbook_newer else cur["title"],
                                (rt.get("description") if rt.get("description") is not None else cur["description"]) if playbook_newer else cur["description"],
                                (rt.get("parameters_json") or cur["parameters_json"]) if playbook_newer else cur["parameters_json"],
                                (rt.get("steps_markdown") if rt.get("steps_markdown") is not None else cur["steps_markdown"]) if playbook_newer else cur["steps_markdown"],
                                (rt.get("verification") if rt.get("verification") is not None else cur["verification"]) if playbook_newer else cur["verification"],
                                (rt.get("schedule_hint") if rt.get("schedule_hint") is not None else cur["schedule_hint"]) if playbook_newer else cur["schedule_hint"],
                                best_runs,
                                best_last_run,
                                inc_upd_raw if playbook_newer else cur["updated_at"],
                                o_host,
                                o_actor,
                                slug,
                            ),
                        )
                        stats["routines_updated"] += 1

        conn.commit()

        routines_total = (
            conn.execute("SELECT COUNT(*) FROM routines").fetchone()[0]
            if _table_exists(conn, "routines")
            else 0
        )
        totals = {
            "memories": conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL").fetchone()[0],
            "entities": conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0],
            "relations": conn.execute("SELECT COUNT(*) FROM relations").fetchone()[0],
            "artifacts": conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0],
            "standing_intents": conn.execute("SELECT COUNT(*) FROM standing_intents").fetchone()[0],
            "routines": routines_total,
        }
    finally:
        conn.close()

    # 7. Profile docs are loaded verbatim into every session's systemMessage, so a peer's copy is staged under
    # <cortex_dir>/incoming/ for `cortex_sync.py --accept-docs` unless CORTEX_SYNC_PROFILE_DOCS=1 opts back in
    # to automatic newest-mtime-wins (future mtimes never win; .bak kept before replacing; LF-normalized).
    auto_docs = _auto_apply_profile_docs()
    now_epoch = time.time()
    for doc_name, meta in (incoming.get("docs") or {}).items():
        if doc_name not in PROFILE_DOCS or not isinstance(meta, dict):
            continue
        inc_txt = meta.get("content")
        try:
            inc_mtime = float(meta.get("mtime") or 0)
        except (TypeError, ValueError):
            inc_mtime = 0.0
        if not isinstance(inc_txt, str) or not inc_txt.strip():
            continue
        inc_norm = _canonical_lf(inc_txt)
        fp = cortex_dir / doc_name
        if inc_mtime > now_epoch + MAX_CLOCK_SKEW_S:
            stats["future_dated_skipped"] += 1
            continue
        if not auto_docs:
            cur_norm = _canonical_lf(fp.read_text(encoding="utf-8", errors="replace")) if fp.exists() else None
            pending = cortex_dir / PENDING_DOCS_DIRNAME / doc_name
            if cur_norm == inc_norm:
                if pending.exists():
                    pending.unlink()
                continue
            if fp.exists() and inc_mtime <= fp.stat().st_mtime + 1.0:
                continue
            private_dir(pending.parent)
            write_private_bytes(pending, inc_norm.encode("utf-8"))
            if inc_mtime > 0:
                os.utime(pending, (inc_mtime, inc_mtime))
            stats["docs_pending"].append(doc_name)
            continue
        if not fp.exists():
            fp.write_bytes(inc_norm.encode("utf-8"))
            os.utime(fp, (inc_mtime or time.time(), inc_mtime or time.time()))
            stats["docs_updated"].append(doc_name)
        else:
            cur_norm = _canonical_lf(fp.read_text(encoding="utf-8", errors="replace"))
            cur_mtime = fp.stat().st_mtime
            if cur_norm != inc_norm and inc_mtime > cur_mtime + 1.0:
                (cortex_dir / f"{doc_name}.bak").write_bytes(cur_norm.encode("utf-8"))
                fp.write_bytes(inc_norm.encode("utf-8"))
                os.utime(fp, (inc_mtime, inc_mtime))
                stats["docs_updated"].append(doc_name)

    stats["totals"] = totals
    return stats


def _auto_apply_profile_docs() -> bool:
    return os.environ.get("CORTEX_SYNC_PROFILE_DOCS", "").strip().lower() in ("1", "true", "yes", "auto")


def accept_pending_docs(cortex_dir: Path = CORTEX_DIR, names: Optional[List[str]] = None) -> Dict[str, Any]:
    """Apply staged peer copies of the profile docs (keeping <doc>.bak of the current one)."""
    pending_dir = cortex_dir / PENDING_DOCS_DIRNAME
    accepted: List[str] = []
    for doc_name in PROFILE_DOCS:
        if names and doc_name not in names:
            continue
        src = pending_dir / doc_name
        if not src.is_file():
            continue
        fp = cortex_dir / doc_name
        if fp.exists():
            (cortex_dir / f"{doc_name}.bak").write_bytes(fp.read_bytes())
        fp.write_bytes(_canonical_lf(src.read_text(encoding="utf-8", errors="replace")).encode("utf-8"))
        src.unlink()
        accepted.append(doc_name)
    return {"ok": True, "accepted": accepted}


def pending_review(cortex_dir: Path = CORTEX_DIR) -> Dict[str, Any]:
    """What a peer or the bridge wrote that is not trusted at SessionStart until the user adopts it."""
    pending_dir = cortex_dir / PENDING_DOCS_DIRNAME
    out: Dict[str, Any] = {
        "pending_docs": [d for d in PROFILE_DOCS if (pending_dir / d).is_file()],
        "standing_intents": [],
        "memories": [],
    }
    conn = ensure_db(cortex_dir)
    try:
        untrusted = (
            "(origin_host != '' OR origin_actor NOT IN ('', 'local'))"
        )
        out["standing_intents"] = [
            dict(r)
            for r in conn.execute(
                f"SELECT id, title, directive, status, origin_host, origin_actor FROM standing_intents WHERE {untrusted} ORDER BY id"
            ).fetchall()
        ]
        out["memories"] = [
            dict(r)
            for r in conn.execute(
                f"SELECT id, title, category, pinned, origin_host, origin_actor FROM memories "
                f"WHERE superseded_by IS NULL AND ({untrusted} OR tags LIKE ?) ORDER BY id",
                (f"%{BRIDGE_ORIGIN_TAG}%",),
            ).fetchall()
        ]
    finally:
        conn.close()
    return out


def adopt_rows(cortex_dir: Path, table: str, ids: List[int]) -> Dict[str, Any]:
    """Mark reviewed rows as this machine's own so session_boot loads them (a human-run CLI step)."""
    if table not in ("standing_intents", "memories"):
        raise ValueError(f"cannot adopt rows of {table}")
    conn = ensure_db(cortex_dir)
    try:
        changed = 0
        for row_id in ids:
            cur = conn.execute(
                f"UPDATE {table} SET origin_host = '', origin_actor = '' WHERE id = ?", (int(row_id),)
            )
            changed += cur.rowcount
            if table == "memories":
                row = conn.execute("SELECT tags FROM memories WHERE id = ?", (int(row_id),)).fetchone()
                if row is not None and BRIDGE_ORIGIN_TAG in (row["tags"] or ""):
                    tags = ",".join(t for t in (row["tags"] or "").split(",") if t.strip() and t.strip() != BRIDGE_ORIGIN_TAG)
                    conn.execute("UPDATE memories SET tags = ? WHERE id = ?", (tags, int(row_id)))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "table": table, "adopted": changed}


def _load_mesh() -> Tuple[Dict[str, Any], str]:
    cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
    # This machine's scoped client key (client_key / PEER_MESH_KEY) or the shared mesh token.
    token, _source = find_mesh_credential(TOKEN_FILE)
    return cfg, token


def _http_call(peer_meta: Dict[str, Any], token: str, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 12.0) -> Dict[str, Any]:
    base_url = require_mesh_peer_url(str(peer_meta.get("url") or ""), peer_meta)
    url = base_url + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    self_peer = ""
    try:
        self_peer = (json.loads(PEERS_FILE.read_text(encoding="utf-8")).get("self") or "").strip()
    except Exception:
        pass
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "X-Mesh-Client": "cortex-sync",
    }
    if self_peer:
        headers["X-Mesh-From"] = self_peer
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    parts = urllib.parse.urlsplit(base_url)
    host = parts.hostname or ""
    proxied = bool(urllib.request.getproxies().get(parts.scheme)) and not urllib.request.proxy_bypass(host)
    if proxied or parts.scheme not in ("http", "https"):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    # Calls of one sync share a keep-alive connection (one TLS handshake per peer); _close_connections() ends it.
    pool_key = f"{parts.scheme}://{parts.netloc}"
    req_path = parts.path.rstrip("/") + path
    for attempt in (0, 1):
        conn = _CONN_POOL.get(pool_key)
        reused = conn is not None
        if conn is None:
            if parts.scheme == "https":
                conn = http.client.HTTPSConnection(host, parts.port, timeout=timeout, context=ssl.create_default_context())
            else:
                conn = http.client.HTTPConnection(host, parts.port, timeout=timeout)
            _CONN_POOL[pool_key] = conn
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        try:
            conn.request(method, req_path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
        except (http.client.HTTPException, OSError):
            _CONN_POOL.pop(pool_key, None)
            conn.close()
            # A kept-alive connection the server already closed fails on first use. Only file reads/writes
            # are retried on a fresh connection: an exec may have run, so it is never replayed.
            if reused and attempt == 0 and path in ("/v1/file/read", "/v1/file/write"):
                continue
            raise
        if resp.will_close:
            _CONN_POOL.pop(pool_key, None)
            conn.close()
        if resp.status >= 400:
            raise RuntimeError(f"HTTP {resp.status} from {path}: {raw[:300].decode('utf-8', errors='replace')}")
        return json.loads(raw.decode("utf-8", errors="replace"))
    raise RuntimeError(f"mesh call to {path} failed")


_CONN_POOL: Dict[str, http.client.HTTPConnection] = {}


def _close_connections() -> None:
    for c in list(_CONN_POOL.values()):
        try:
            c.close()
        except Exception:
            pass
    _CONN_POOL.clear()


def _encode_payload(snap: Dict[str, Any]) -> bytes:
    return gzip.compress(json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), compresslevel=6)


def _decode_payload(data: bytes) -> Dict[str, Any]:
    """Accepts gzip (proto 2) as well as the plain JSON snapshots legacy peers write."""
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    obj = json.loads(data.decode("utf-8"))
    return obj if isinstance(obj, dict) else {}


def _encode_marks(marks: Dict[str, str]) -> str:
    return base64.urlsafe_b64encode(json.dumps(marks, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")


def _decode_marks(raw: str) -> Optional[Dict[str, str]]:
    try:
        obj = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    return {str(k): str(v) for k, v in obj.items() if k in SNAPSHOT_KEYS and isinstance(v, str)}


def _merge_marks(old: Dict[str, str], new: Dict[str, Any]) -> Dict[str, str]:
    out = {k: v for k, v in (old or {}).items() if k in SNAPSHOT_KEYS and isinstance(v, str)}
    for k, v in (new or {}).items():
        if k in SNAPSHOT_KEYS and isinstance(v, str) and v > out.get(k, ""):
            out[k] = v
    return out


def _marks_path(cortex_dir: Path) -> Path:
    return cortex_dir / "sync_peers.json"


def _load_marks(cortex_dir: Path, peer: str) -> Dict[str, Any]:
    """Per-peer sync bookkeeping (local only, never exported): protocol, marks, last full exchange."""
    out: Dict[str, Any] = {"proto": 0, "sent": {}, "recv": {}, "last_full": 0.0, "proto_checked": 0.0}
    try:
        data = json.loads(_marks_path(cortex_dir).read_text(encoding="utf-8"))
        rec = data.get(peer) if isinstance(data, dict) else None
    except (OSError, ValueError):
        rec = None
    if isinstance(rec, dict):
        out["proto"] = int(rec.get("proto") or 0)
        out["last_full"] = float(rec.get("last_full") or 0)
        out["proto_checked"] = float(rec.get("proto_checked") or 0)
        out["sent"] = _merge_marks({}, rec.get("sent") if isinstance(rec.get("sent"), dict) else {})
        out["recv"] = _merge_marks({}, rec.get("recv") if isinstance(rec.get("recv"), dict) else {})
    return out


def _save_marks(cortex_dir: Path, peer: str, marks: Dict[str, Any]) -> None:
    path = _marks_path(cortex_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[peer] = dict(marks, updated_utc=datetime.now(timezone.utc).isoformat())
    write_private_bytes(path, json.dumps(data, indent=2).encode("utf-8"))


def _full_resync_seconds() -> float:
    """A full exchange still runs periodically as a safety net for rows a delta can miss (for example rows relayed
    from a third peer with old timestamps). CORTEX_PEER_FULL_SYNC_HOURS, default 24."""
    try:
        return max(float(os.environ.get("CORTEX_PEER_FULL_SYNC_HOURS", "24")), 0.0) * 3600
    except ValueError:
        return 24 * 3600.0


def _sweep_stale_temp(dirs: List[Path]) -> None:
    """Remove sync temp files an initiator left behind (for example when its cleanup call failed)."""
    cutoff = time.time() - STALE_TEMP_S
    for d in {p.resolve() for p in dirs if p}:
        try:
            for f in list(d.glob(".cortex_sync_in_*.json")) + list(d.glob(".cortex_sync_out_*.json")):
                try:
                    if f.stat().st_mtime < cutoff:
                        f.unlink()
                except OSError:
                    pass
        except OSError:
            pass


def _last_json_line(text: str) -> Dict[str, Any]:
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                return obj if isinstance(obj, dict) else {}
            except ValueError:
                continue
    return {}


def _is_legacy_rejection(exec_res: Dict[str, Any]) -> bool:
    """An old cortex_sync.py rejects the proto-2 flags through argparse (exit 2, 'unrecognized arguments')."""
    return int(exec_res.get("returncode", 0) or 0) == 2 and "unrecognized arguments" in str(exec_res.get("stderr") or "")


def _remote_python_bin(peer_meta: Dict[str, Any]) -> str:
    if peer_meta.get("python"):
        return str(peer_meta["python"])
    os_name = (peer_meta.get("os") or "").lower()
    if os_name == "windows":
        return "python"
    return "python3"


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _remote_py_cmd(is_win: bool, py_bin: str, script: str, args: List[str]) -> str:
    if is_win:
        parts = [f"& {_ps_quote(py_bin)}", "-X", "utf8", _ps_quote(script)] + [_ps_quote(a) for a in args]
        return " ".join(parts)
    parts = [shlex.quote(py_bin), "-X", "utf8", shlex.quote(script)] + [shlex.quote(a) for a in args]
    return " ".join(parts)


def _remote_cleanup_cmd(is_win: bool, py_bin: str, paths: List[str]) -> str:
    code = "import pathlib,sys;[pathlib.Path(p).unlink(missing_ok=True) for p in sys.argv[1:]]"
    if is_win:
        parts = [f"& {_ps_quote(py_bin)}", "-c", _ps_quote(code)] + [_ps_quote(p) for p in paths]
        return " ".join(parts)
    parts = [shlex.quote(py_bin), "-c", shlex.quote(code)] + [shlex.quote(p) for p in paths]
    return " ".join(parts)


def _require_ok(res: Any, what: str) -> Dict[str, Any]:
    """The mesh daemon answers HTTP 200 {"ok": false} when it refuses a file operation (for example a payload
    over its 5 MiB cap), so the body must be checked, not just the status."""
    if not isinstance(res, dict) or not res.get("ok"):
        detail = res.get("error") if isinstance(res, dict) else res
        raise RuntimeError(f"{what}: {str(detail or res)[:300]}")
    return res


def sync_with_peer(peer_name: str, peer_meta: Dict[str, Any], token: str, cortex_dir: Path = CORTEX_DIR, timeout: float = 12.0, full: bool = False) -> Dict[str, Any]:
    remote_cortex = peer_meta["cortex_dir"].rstrip("/\\")
    remote_plugins = peer_meta["plugins_dir"].rstrip("/\\")
    is_win = (peer_meta.get("os") or "").lower() == "windows"
    sep = "\\" if is_win else "/"
    py_bin = _remote_python_bin(peer_meta)

    tag = f"{os.getpid()}_{uuid.uuid4().hex[:10]}"
    in_path = f"{remote_cortex}{sep}.cortex_sync_in_{tag}.json"
    out_path = f"{remote_cortex}{sep}.cortex_sync_out_{tag}.json"
    remote_script = f"{remote_plugins}{sep}cortex-memory{sep}scripts{sep}cortex_sync.py"

    def _exec(args: List[str]) -> Dict[str, Any]:
        cmd = _remote_py_cmd(is_win, py_bin, remote_script, args)
        return _http_call(peer_meta, token, "POST", "/v1/exec", {"command": cmd, "timeout": int(timeout) + 5}, timeout=timeout + 10)

    def _check_exec(exec_res: Dict[str, Any]) -> None:
        if not exec_res.get("ok") or exec_res.get("returncode", 1) != 0:
            raise RuntimeError(f"Remote merge failed on {peer_name}: {exec_res.get('stderr') or exec_res.get('stdout') or exec_res}")

    now = time.time()
    marks = _load_marks(cortex_dir, peer_name)
    do_full = full or marks["last_full"] <= 0 or (now - marks["last_full"]) >= _full_resync_seconds()
    use_legacy = marks["proto"] == 1 and (now - marks["proto_checked"]) < LEGACY_REPROBE_S
    probed = not use_legacy  # this run offers proto 2 and learns what the peer speaks
    need_cleanup = True

    try:
        # 1. Only what changed since the last exchange with this peer travels (everything on a full resync).
        local_snap = export_snapshot(cortex_dir, since=None if do_full else marks["sent"])
        local_rows = snapshot_row_count(local_snap)
        remote_snap: Dict[str, Any] = {}
        remote_stats: Dict[str, Any] = {}
        proto_used = SYNC_PROTO

        if not use_legacy:
            # Proto 2: gzip snapshot via the write endpoint's base64 field (skipped when nothing changed), then one
            # exec that merges, deletes its input and exports the peer's own delta (no file when it is empty).
            staged = False
            if local_rows:
                payload = _encode_payload(local_snap)
                if len(payload) > DAEMON_MAX_FILE_BYTES:
                    raise RuntimeError(f"Compressed snapshot is {len(payload)} bytes, over the peer daemon's {DAEMON_MAX_FILE_BYTES}-byte file limit")
                _require_ok(
                    _http_call(peer_meta, token, "POST", "/v1/file/write", {"path": in_path, "base64": base64.b64encode(payload).decode("ascii")}, timeout=timeout),
                    f"Failed staging the local snapshot on {peer_name}",
                )
                staged = True
            args = ["--cortex-dir", remote_cortex, "--sync-proto", str(SYNC_PROTO), "--out", out_path]
            if staged:
                args += ["--merge-file", in_path]
            if not do_full:
                args += ["--since", _encode_marks(marks["recv"])]
            exec_res = _exec(args)
            if _is_legacy_rejection(exec_res):
                use_legacy = True
            else:
                _check_exec(exec_res)
                info = _last_json_line(exec_res.get("stdout") or "")
                remote_stats = info.get("merged") or {}
                if info.get("exported"):
                    read_res = _require_ok(
                        _http_call(peer_meta, token, "POST", "/v1/file/read", {"path": out_path, "base64": True}, timeout=timeout),
                        f"Failed reading post-merge snapshot from {peer_name}",
                    )
                    remote_snap = _decode_payload(base64.b64decode(read_res.get("base64") or ""))
                # The peer already removed its input; only an exported output file still needs the cleanup call.
                need_cleanup = bool(info.get("exported"))

        if use_legacy:
            # Peer still runs the legacy script: plain JSON in (it requires an input file), full snapshot back.
            proto_used = 1
            _require_ok(
                _http_call(peer_meta, token, "POST", "/v1/file/write", {"path": in_path, "content": json.dumps(local_snap, ensure_ascii=False)}, timeout=timeout),
                f"Failed staging the local snapshot on {peer_name}",
            )
            exec_res = _exec(["--cortex-dir", remote_cortex, "--merge-file", in_path, "--out", out_path])
            _check_exec(exec_res)
            try:
                remote_stats = json.loads((exec_res.get("stdout") or "").strip())
            except Exception:
                remote_stats = {"raw": (exec_res.get("stdout") or "").strip()[:300]}
            read_res = _require_ok(
                _http_call(peer_meta, token, "POST", "/v1/file/read", {"path": out_path}, timeout=timeout),
                f"Failed reading post-merge snapshot from {peer_name}",
            )
            remote_snap = json.loads(read_res["content"])

        # 2. Merge what came back (an empty delta is a no-op), then advance marks only after both directions succeeded.
        local_stats = merge_snapshot(remote_snap, cortex_dir)
        marks["sent"] = _merge_marks(marks["sent"], local_snap.get("high_water") or {})
        marks["recv"] = _merge_marks(marks["recv"], remote_snap.get("high_water") or {})
        if probed:
            marks["proto_checked"] = now
        marks["proto"] = proto_used
        if do_full:
            marks["last_full"] = now
        _save_marks(cortex_dir, peer_name, marks)

        # 3. Record sync timestamp
        state_path = cortex_dir / "sync_state.json"
        state_path.write_bytes(
            json.dumps(
                {
                    "last_sync_utc": datetime.now(timezone.utc).isoformat(),
                    "peer": peer_name,
                    "totals": local_stats.get("totals"),
                },
                indent=2,
            ).encode("utf-8")
        )

        return {
            "ok": True,
            "peer": peer_name,
            "mode": "full" if do_full else "delta",
            "proto": proto_used,
            "sent_rows": local_rows,
            "received_rows": snapshot_row_count(remote_snap),
            "remote_merge": remote_stats,
            "local_merge": local_stats,
        }
    finally:
        # Clean up remote staging/output temp files (legacy peers, exported deltas and failed exchanges)
        if need_cleanup:
            try:
                clean_cmd = _remote_cleanup_cmd(is_win, py_bin, [in_path, out_path])
                _http_call(
                    peer_meta,
                    token,
                    "POST",
                    "/v1/exec",
                    {"command": clean_cmd, "timeout": 10},
                    timeout=12.0,
                )
            except Exception:
                pass
        _close_connections()


def sync_with_peers(target_peer: Optional[str] = None, cortex_dir: Path = CORTEX_DIR, timeout: float = 12.0, full: bool = False) -> Dict[str, Any]:
    if not PEERS_FILE.exists() or not mesh_credential_configured(TOKEN_FILE):
        return {"ok": False, "error": "Antigravity peer mesh config not found"}
    cfg, token = _load_mesh()
    self_name = (cfg.get("self") or "").strip()
    results = []
    for pname, meta in (cfg.get("peers") or {}).items():
        if pname == self_name:
            continue
        if target_peer and pname.lower() != target_peer.lower():
            continue
        if not meta.get("cortex_dir") or not meta.get("plugins_dir"):
            continue
        try:
            results.append(sync_with_peer(pname, meta, token, cortex_dir=cortex_dir, timeout=timeout, full=full))
        except Exception as exc:
            results.append({"ok": False, "peer": pname, "error": str(exc)})
    if not results:
        if target_peer:
            return {"ok": False, "self": self_name, "error": f"Peer not found: {target_peer}", "results": []}
        return {"ok": True, "self": self_name, "note": "No remote Cortex peers configured.", "results": []}
    return {
        "ok": all(r.get("ok") for r in results),
        "self": self_name,
        "results": results,
    }


def _expand_path(raw: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw))
    if "${HOME}" in expanded or "$HOME" in expanded:
        home = os.path.expanduser("~")
        expanded = expanded.replace("${HOME}", home).replace("$HOME", home)
    return Path(os.path.expanduser(expanded))


def _serve_peer_request(cdir: Path, merge_file: str, out: str, since_raw: str) -> int:
    """Peer side of a proto-2 exchange: export our own delta, then merge the initiator's (gzip) delta and delete it.

    Exporting first keeps the initiator's just-merged rows from being echoed straight back to it; conflicting
    rows are still resolved identically on both sides by merge_snapshot's per-row rules.
    """
    res: Dict[str, Any] = {"ok": True, "proto": SYNC_PROTO}
    _sweep_stale_temp([Path(p).parent for p in (merge_file, out) if p])
    in_p = Path(merge_file) if merge_file else None
    if in_p is not None and not in_p.is_file():
        print(json.dumps({"ok": False, "proto": SYNC_PROTO, "error": f"merge snapshot not found: {in_p}"}), file=sys.stderr)
        return 1
    out_data = b""
    if out:
        since = _decode_marks(since_raw) if since_raw else None
        snap = export_snapshot(cdir, since=since)
        rows = snapshot_row_count(snap)
        res.update({"mode": "full" if since is None else "delta", "rows": rows, "exported": None})
        if rows:
            out_data = _encode_payload(snap)
            if len(out_data) > DAEMON_MAX_FILE_BYTES:
                print(json.dumps({"ok": False, "proto": SYNC_PROTO, "error": f"compressed snapshot is {len(out_data)} bytes, over the {DAEMON_MAX_FILE_BYTES}-byte daemon file limit"}), file=sys.stderr)
                return 1
    if in_p is not None:
        stats = merge_snapshot(_decode_payload(in_p.read_bytes()), cdir)
        res["merged"] = {k: v for k, v in stats.items() if k != "totals"}
        try:
            in_p.unlink()
        except OSError:
            pass
    if out_data:
        outp = Path(out)
        outp.parent.mkdir(parents=True, exist_ok=True)
        write_private_bytes(outp, out_data)  # staged snapshot of personal rows: owner-only
        res.update({"exported": str(outp), "bytes": len(out_data)})
    print(json.dumps(res, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Bidirectional lossless Cortex sync across Antigravity peers")
    parser.add_argument("--cortex-dir", default=str(CORTEX_DIR))
    parser.add_argument("--export", metavar="FILE", help="Export local Cortex snapshot JSON (or '-' for stdout)")
    parser.add_argument("--merge-file", metavar="FILE", help="Merge snapshot JSON file into local Cortex and delete input file")
    parser.add_argument("--out", metavar="FILE", help="When used with --merge-file, write post-merge snapshot JSON here")
    parser.add_argument("--sync", action="store_true", help="Bidirectionally sync with configured Cortex peer(s)")
    parser.add_argument("--peer", help="Optional specific peer name (e.g. mac-studio or dev-desktop)")
    parser.add_argument("--timeout", type=float, default=12.0)
    parser.add_argument("--status", action="store_true", help="Print local Cortex counts and last sync timestamp")
    parser.add_argument("--full", action="store_true", help="With --sync: force a full exchange instead of a delta")
    parser.add_argument("--sync-proto", type=int, default=1, help="Internal: sync protocol spoken by the initiating peer")
    parser.add_argument("--since", default="", help="Internal: base64url JSON {section: mark}; export only changes after them")
    parser.add_argument("--review", action="store_true", help="List staged profile docs and peer/bridge-written intents and memories")
    parser.add_argument("--accept-docs", nargs="*", metavar="DOC", help="Apply staged peer copies of SOUL.md/USER.md/HEARTBEAT.md (all if none named)")
    parser.add_argument("--adopt-intent", type=int, nargs="+", metavar="ID", help="Trust reviewed standing intents written by a peer or the bridge")
    parser.add_argument("--adopt-memory", type=int, nargs="+", metavar="ID", help="Trust reviewed memories written by a peer or the bridge")
    args = parser.parse_args()

    cdir = _expand_path(args.cortex_dir)

    if args.review:
        print(json.dumps(pending_review(cdir), indent=2, ensure_ascii=False))
        return 0
    if args.accept_docs is not None or args.adopt_intent or args.adopt_memory:
        out: Dict[str, Any] = {"ok": True}
        if args.accept_docs is not None:
            out["docs"] = accept_pending_docs(cdir, args.accept_docs or None)
        if args.adopt_intent:
            out["standing_intents"] = adopt_rows(cdir, "standing_intents", args.adopt_intent)
        if args.adopt_memory:
            out["memories"] = adopt_rows(cdir, "memories", args.adopt_memory)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    if args.sync_proto >= 2 and (args.merge_file or args.out):
        return _serve_peer_request(cdir, args.merge_file or "", args.out or "", args.since)

    if args.export:
        snap = export_snapshot(cdir)
        text = json.dumps(snap, ensure_ascii=False, indent=2)
        if args.export == "-":
            print(text)
        else:
            write_private_bytes(args.export, text.encode("utf-8"))
        return 0

    if args.merge_file:
        in_p = Path(args.merge_file)
        if not in_p.is_file():
            print(json.dumps({"ok": False, "error": f"merge snapshot not found: {in_p}"}), file=sys.stderr)
            return 1
        incoming = _decode_payload(in_p.read_bytes())
        stats = merge_snapshot(incoming, cdir)
        try:
            in_p.unlink(missing_ok=True)
        except Exception:
            pass
        if args.out:
            write_private_bytes(args.out, json.dumps(export_snapshot(cdir), ensure_ascii=False).encode("utf-8"))
        print(json.dumps(stats, ensure_ascii=False))
        return 0

    if args.status:
        snap = export_snapshot(cdir)
        st_file = cdir / "sync_state.json"
        last_sync = json.loads(st_file.read_text(encoding="utf-8")) if st_file.exists() else None
        print(
            json.dumps(
                {
                    "cortex_dir": str(cdir),
                    "counts": {
                        "memories": len(snap["memories"]),
                        "superseded_memories": len(snap.get("superseded_memories") or []),
                        "entities": len(snap["entities"]),
                        "relations": len(snap["relations"]),
                        "artifacts": len(snap["artifacts"]),
                        "standing_intents": len(snap["standing_intents"]),
                        "routines": len(snap.get("routines") or []),
                    },
                    "last_sync": last_sync,
                },
                indent=2,
            )
        )
        return 0

    # Default action: --sync
    res = sync_with_peers(target_peer=args.peer, cortex_dir=cdir, timeout=args.timeout, full=args.full)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
