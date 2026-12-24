#!/usr/bin/env python3
"""
Bidirectional, lossless CRDT-style Cortex sync across Antigravity peers (win-host <-> mac-host).
Merges SQLite tables (memories, entities, relations, artifacts, standing_intents) and profile docs
(SOUL.md, USER.md) over the authenticated Tailscale Peer Mesh HTTPS daemon.
100% Python 3 stdlib; safe to run repeatedly (fully idempotent, never drops unique rows).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import shlex
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_engine
import cortex_runtime

CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))
MESH_DIR = Path(os.environ.get("ANTIGRAVITY_MESH_DIR", str(Path.home() / ".config" / "antigravity-mesh")))
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"
PROFILE_DOCS = ("SOUL.md", "USER.md")
SYNCED_CONFIG_DOCS = ("settings.json",)
MIN_PROFILE_DOC_CHARS: Dict[str, int] = {"SOUL.md": 400, "USER.md": 400}
MAX_PROFILE_SHRINK_RATIO = 0.50
TINY_PEER_LOCAL_THRESHOLD = 50
TINY_PEER_INCOMING_THRESHOLD = 10


def _mesh_paths() -> Tuple[Path, Path]:
    env_dir = os.environ.get("ANTIGRAVITY_MESH_DIR", "").strip()
    if env_dir:
        mdir = Path(os.path.expanduser(env_dir))
        return mdir / "peers.json", mdir / "token"
    return PEERS_FILE, TOKEN_FILE


def _write_rotating_bak(cortex_dir: Path, doc_name: str, content: str, keep_history: int = 3) -> None:
    """Delegate rotating atomic .bak writes to shared cortex_runtime helper."""
    cortex_runtime.write_rotating_bak(cortex_dir, doc_name, content, keep_history=keep_history)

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


def _ensure_standing_intents_updated_at(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(standing_intents)").fetchall()}
    if "updated_at" not in cols:
        conn.execute("ALTER TABLE standing_intents ADD COLUMN updated_at TEXT DEFAULT NULL")
        conn.execute(
            "UPDATE standing_intents SET updated_at = COALESCE(last_checked_at, created_at, datetime('now')) "
            "WHERE updated_at IS NULL"
        )


def ensure_db(cortex_dir: Path) -> sqlite3.Connection:
    return cortex_engine.init_cortex_db(cortex_dir)


def _norm_key(s: str) -> str:
    return " ".join((s or "").strip().lower().split())


_TOMBSTONE_CONTENT_RE = re.compile(r"^\[superseded:([0-9a-f]{16,64})\]$", re.IGNORECASE)


def _content_sha(content: str) -> str:
    s = (content or "").strip()
    m = _TOMBSTONE_CONTENT_RE.match(s)
    if m:
        return m.group(1).lower()
    return hashlib.sha256(_norm_key(s).encode("utf-8")).hexdigest()[:16]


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


PEER_FILE_SOFT_CAP_BYTES = 4_200_000
MAX_DECOMPRESSED_SNAPSHOT_BYTES = 64 * 1024 * 1024


def _encode_transport_json(payload: Dict[str, Any], *, compress_threshold: int = PEER_FILE_SOFT_CAP_BYTES) -> str:
    """Keep Peer Mesh /v1/file/{read,write} payloads comfortably under the 5 MiB RPC limit."""
    raw = json.dumps(payload, ensure_ascii=False)
    if len(raw.encode("utf-8")) <= compress_threshold:
        return raw
    compressed = zlib.compress(raw.encode("utf-8"), level=6)
    return json.dumps(
        {
            "_cortex_zlib_b64": base64.b64encode(compressed).decode("ascii"),
            "schema_version": payload.get("schema_version", 4),
        },
        ensure_ascii=False,
    )


def _decode_transport_json(raw_text: str, *, max_decompressed_bytes: int = MAX_DECOMPRESSED_SNAPSHOT_BYTES) -> Dict[str, Any]:
    parsed = json.loads(raw_text)
    if isinstance(parsed, dict) and isinstance(parsed.get("_cortex_zlib_b64"), str):
        decomp = zlib.decompressobj()
        raw_bytes = decomp.decompress(
            base64.b64decode(parsed["_cortex_zlib_b64"]),
            max_decompressed_bytes,
        )
        if decomp.unconsumed_tail:
            raise ValueError("Compressed Cortex sync snapshot exceeds maximum allowed decompressed size")
        inner = json.loads(raw_bytes.decode("utf-8"))
        if isinstance(inner, dict):
            return inner
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object in Cortex sync snapshot")
    return parsed


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _council_sync_allowed(cortex_dir: Path) -> bool:
    """Strictly guard against test-to-production ledger leaks during non-canonical tempdir tests."""
    if os.environ.get("CORTEX_NO_SYNC", "").strip() == "1":
        return False
    if os.environ.get("COUNCIL_DB_PATH", "").strip() or os.environ.get("COUNCIL_DIR", "").strip():
        return True
    try:
        return cortex_dir.expanduser().resolve() == (Path.home() / ".gemini" / "cortex").resolve()
    except Exception:
        return False


def _council_db_script_path() -> Optional[Path]:
    cand = SCRIPT_DIR.parent.parent / "council" / "scripts" / "council_db.py"
    return cand if cand.is_file() else None


def _export_optional_council_ledger(cortex_dir: Path) -> Optional[Dict[str, Any]]:
    if not _council_sync_allowed(cortex_dir):
        return None
    script = _council_db_script_path()
    if script is None:
        return None
    try:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(script), "--export-snapshot"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10.0,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = json.loads(proc.stdout)
            if isinstance(parsed, dict) and isinstance(parsed.get("sessions"), list):
                return parsed
    except Exception:
        pass
    return None


def _merge_optional_council_ledger(payload: Any, cortex_dir: Path) -> Optional[Dict[str, Any]]:
    if not isinstance(payload, dict) or not _council_sync_allowed(cortex_dir):
        return None
    script = _council_db_script_path()
    if script is None:
        return None
    tmp_path = cortex_dir / f".council_sync_{os.getpid()}_{uuid.uuid4().hex[:8]}.json"
    try:
        cortex_dir.mkdir(parents=True, exist_ok=True)
        cortex_runtime.atomic_write_text(tmp_path, json.dumps(payload, ensure_ascii=False))
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(script), "--merge-snapshot", str(tmp_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12.0,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout)
    except Exception:
        pass
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
    return None


def export_snapshot(cortex_dir: Path = CORTEX_DIR) -> Dict[str, Any]:
    conn = ensure_db(cortex_dir)
    try:
        all_mem_rows = conn.execute(
            "SELECT id, uuid, category, memory_tier, title, content, tags, importance, pinned, "
            "superseded_by, valid_from, valid_until, confidence, recall_count, last_recalled_at, "
            "workspace_hint, created_at, updated_at "
            "FROM memories ORDER BY id ASC"
        ).fetchall()
        id_to_key: Dict[int, str] = {r["id"]: _norm_key(r["title"]) for r in all_mem_rows}

        memories: List[Dict[str, Any]] = []
        superseded_by_pair: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for r in all_mem_rows:
            d = dict(r)
            dkey = _norm_key(d["title"])
            csha = _content_sha(d["content"])
            if d["superseded_by"] is None:
                memories.append(
                    {
                        "dedupe_key": dkey,
                        "content_sha": csha,
                        "uuid": d.get("uuid") or cortex_engine.stable_memory_uuid(d["title"], d.get("created_at") or ""),
                        "category": d["category"],
                        "memory_tier": d.get("memory_tier") or "project",
                        "title": d["title"],
                        "content": d["content"],
                        "tags": d["tags"],
                        "importance": d["importance"],
                        "pinned": d["pinned"],
                        "superseded_by": None,
                        "valid_from": d.get("valid_from"),
                        "valid_until": d.get("valid_until"),
                        "confidence": d.get("confidence", 1.0),
                        "recall_count": int(d.get("recall_count") or 0),
                        "last_recalled_at": d.get("last_recalled_at"),
                        "workspace_hint": d.get("workspace_hint") or "",
                        "created_at": d["created_at"],
                        "updated_at": d["updated_at"],
                    }
                )
            else:
                pair = (dkey, csha)
                cand = {
                    "dedupe_key": dkey,
                    "content_sha": csha,
                    "category": d["category"],
                    "title": d["title"],
                    "superseded_by": d["superseded_by"],
                    "superseded_by_key": id_to_key.get(d["superseded_by"]),
                    "created_at": d["created_at"],
                    "updated_at": d["updated_at"],
                }
                prev = superseded_by_pair.get(pair)
                if prev is None or _norm_ts(cand["updated_at"]) >= _norm_ts(prev["updated_at"]):
                    superseded_by_pair[pair] = cand
        superseded_memories: List[Dict[str, Any]] = list(superseded_by_pair.values())

        entities = [
            dict(r)
            for r in conn.execute(
                "SELECT name, entity_type, summary, aliases, updated_at FROM entities ORDER BY name ASC"
            ).fetchall()
        ]
        relations = [
            dict(r)
            for r in conn.execute(
                "SELECT subject, predicate, object, notes, valid_from, valid_until, weight, created_at "
                "FROM relations ORDER BY id ASC"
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
                "SELECT id, title, directive, cadence_hint, status, priority, linked_entities, "
                "last_checked_at, created_at, updated_at FROM standing_intents ORDER BY id ASC"
            ).fetchall()
        ]
        intent_id_to_title = {r["id"]: r["title"] for r in intents}
        intent_events: List[Dict[str, Any]] = []
        if _table_exists(conn, "intent_events"):
            for r in conn.execute(
                "SELECT intent_id, event_type, summary, status, created_at FROM intent_events ORDER BY id ASC"
            ).fetchall():
                ititle = intent_id_to_title.get(r["intent_id"])
                if ititle:
                    intent_events.append(
                        {
                            "intent_title": ititle,
                            "event_type": r["event_type"],
                            "summary": r["summary"],
                            "status": r["status"],
                            "created_at": r["created_at"],
                        }
                    )
        entity_merges: Dict[str, str] = {}
        if _table_exists(conn, "cortex_meta"):
            mrow = conn.execute("SELECT value FROM cortex_meta WHERE key = 'entity_merges'").fetchone()
            if mrow:
                try:
                    entity_merges = json.loads(mrow["value"] or "{}")
                except Exception:
                    entity_merges = {}
        routines: List[Dict[str, Any]] = []
        if _table_exists(conn, "routines"):
            routines = [
                dict(r)
                for r in conn.execute(
                    "SELECT slug, title, description, parameters_json, steps_markdown, verification, "
                    "schedule_hint, run_count, last_run_at, updated_at FROM routines ORDER BY slug ASC"
                ).fetchall()
            ]
    finally:
        conn.close()

    docs: Dict[str, Any] = {}
    for doc_name in PROFILE_DOCS:
        fp = cortex_dir / doc_name
        if fp.exists():
            txt = _canonical_lf(fp.read_text(encoding="utf-8", errors="replace"))
            docs[doc_name] = {
                "content": txt,
                "mtime": fp.stat().st_mtime,
                "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest(),
            }

    config_docs: Dict[str, Any] = {}
    for cfg_name in SYNCED_CONFIG_DOCS:
        fp = cortex_dir / cfg_name
        if fp.exists():
            txt = _canonical_lf(fp.read_text(encoding="utf-8", errors="replace"))
            try:
                parsed = json.loads(txt)
                if isinstance(parsed, dict):
                    config_docs[cfg_name] = {
                        "content": txt,
                        "mtime": fp.stat().st_mtime,
                        "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest(),
                    }
            except Exception:
                pass

    snap_out: Dict[str, Any] = {
        "schema_version": 4,
        "exported_utc": datetime.now(timezone.utc).isoformat(),
        "memories": memories,
        "superseded_memories": superseded_memories,
        "entities": entities,
        "relations": relations,
        "entity_merges": entity_merges,
        "artifacts": artifacts,
        "standing_intents": intents,
        "intent_events": intent_events,
        "routines": routines,
        "docs": docs,
        "config_docs": config_docs,
    }
    council_snap = _export_optional_council_ledger(cortex_dir)
    if council_snap is not None:
        snap_out["council_ledger"] = council_snap
    return snap_out


def merge_snapshot(
    incoming: Dict[str, Any],
    cortex_dir: Path = CORTEX_DIR,
    *,
    allow_doc_shrink: bool = False,
    allow_tiny_peer: bool = False,
) -> Dict[str, Any]:
    conn = ensure_db(cortex_dir)
    stats: Dict[str, Any] = {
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
        "docs_updated": [],
        "docs_rejected": [],
        "config_docs_updated": [],
    }
    try:
        # 0. Anti-test-poisoning circuit breaker: reject tiny incoming DBs (<10 memories) into established prod vaults (>=50)
        local_active_cnt = conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL").fetchone()[0]
        inc_active_cnt = sum(
            1
            for m in (incoming.get("memories") or [])
            if isinstance(m, dict) and m.get("superseded_by") is None and (m.get("title") or "").strip()
        )
        if (
            not allow_tiny_peer
            and local_active_cnt >= TINY_PEER_LOCAL_THRESHOLD
            and inc_active_cnt < TINY_PEER_INCOMING_THRESHOLD
        ):
            stats["rejected"] = "tiny_peer_guard"
            stats["reason"] = (
                f"Refused merging tiny incoming snapshot ({inc_active_cnt} memories) into established vault "
                f"({local_active_cnt} memories); pass --allow-tiny-peer to override."
            )
            return stats
        if incoming.get("routines"):
            conn.executescript(ROUTINES_SCHEMA_SQL)  # commits, so it has to run before the transaction
        # One write transaction from the first read on: no other writer slips in between, and an error undoes everything.
        conn.execute("BEGIN IMMEDIATE")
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
            inc_upd = _norm_ts(inc_upd_raw)
            inc_crt = str(m.get("created_at") or inc_upd_raw or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))

            # Never resurrect a memory already superseded locally at the same or newer timestamp
            exact_tomb_ts = local_tombstones_exact.get((key, csha), "")
            if exact_tomb_ts and exact_tomb_ts >= inc_upd:
                continue
            key_tomb_ts = local_tombstones_by_key.get(key, "")
            if key_tomb_ts and key not in existing_mems and key_tomb_ts >= inc_upd:
                continue

            cur = existing_mems.get(key)
            has_tier = "memory_tier" in m and m.get("memory_tier") is not None
            has_valid_until = "valid_until" in m
            has_valid_from = "valid_from" in m
            inc_cat = (m.get("category") or (cur["category"] if cur else "fact") or "fact")
            inc_tags = m.get("tags") if m.get("tags") is not None else (cur["tags"] if cur else "")
            inc_imp = int(m["importance"]) if m.get("importance") is not None else (int(cur["importance"]) if cur else 3)
            inc_pin = 1 if m.get("pinned") else 0
            inc_conf = float(m["confidence"]) if m.get("confidence") is not None else (
                float(cur["confidence"]) if (cur and cur["confidence"] is not None) else 1.0
            )
            inc_tier = (
                str(m["memory_tier"])
                if has_tier
                else (
                    cur["memory_tier"]
                    if (cur and cur["memory_tier"])
                    else cortex_engine.infer_memory_tier(inc_cat, title, content, inc_pin, inc_imp)
                )
            )
            inc_uuid = (m.get("uuid") or "") or (cur["uuid"] if cur else "") or cortex_engine.stable_memory_uuid(title, inc_crt)
            inc_ws = (m.get("workspace_hint") or "") or (cur["workspace_hint"] if cur else "") or cortex_engine.infer_workspace_hint(title, content, inc_tags)
            inc_recalls = int(m.get("recall_count") or 0)
            if cur is None:
                cur_exec = conn.execute(
                    """INSERT INTO memories
                       (uuid, category, memory_tier, title, content, tags, importance, pinned,
                        valid_from, valid_until, confidence, recall_count, last_recalled_at,
                        workspace_hint, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        inc_uuid,
                        inc_cat,
                        inc_tier,
                        title,
                        content,
                        inc_tags,
                        inc_imp,
                        inc_pin,
                        m.get("valid_from"),
                        m.get("valid_until"),
                        inc_conf,
                        inc_recalls,
                        m.get("last_recalled_at"),
                        inc_ws,
                        inc_crt,
                        inc_upd_raw or inc_crt,
                    ),
                )
                new_row = conn.execute("SELECT * FROM memories WHERE id = ?", (cur_exec.lastrowid,)).fetchone()
                if new_row is not None:
                    existing_mems[key] = new_row
                stats["memories_added"] += 1
            else:
                cur_upd = _norm_ts(cur["updated_at"] or cur["created_at"])
                best_recalls = max(int(cur["recall_count"] or 0), inc_recalls)
                best_last_rec = (
                    m.get("last_recalled_at")
                    if _norm_ts(m.get("last_recalled_at")) > _norm_ts(cur["last_recalled_at"])
                    else cur["last_recalled_at"]
                )
                new_vu = m.get("valid_until") if has_valid_until else cur["valid_until"]
                new_vf = m.get("valid_from") if has_valid_from else cur["valid_from"]
                cur_conf = float(cur["confidence"]) if cur["confidence"] is not None else 1.0
                if inc_upd > cur_upd and (
                    cur["content"].strip() != content
                    or (cur["category"] or "") != inc_cat
                    or (cur["tags"] or "") != inc_tags
                    or int(cur["importance"]) != inc_imp
                    or int(cur["pinned"]) != inc_pin
                    or (cur["memory_tier"] or "project") != inc_tier
                    or (cur["valid_from"] or "") != (new_vf or "")
                    or (cur["valid_until"] or "") != (new_vu or "")
                    or abs(cur_conf - inc_conf) > 1e-6
                    or (cur["workspace_hint"] or "") != inc_ws
                ):
                    conn.execute(
                        """UPDATE memories
                           SET category = ?, memory_tier = ?, content = ?, tags = ?, importance = ?, pinned = ?,
                               valid_from = ?, valid_until = ?,
                               confidence = ?, recall_count = ?, last_recalled_at = ?,
                               workspace_hint = ?, updated_at = ?
                           WHERE id = ?""",
                        (
                            inc_cat,
                            inc_tier,
                            content,
                            inc_tags,
                            inc_imp,
                            inc_pin,
                            new_vf,
                            new_vu,
                            inc_conf,
                            best_recalls,
                            best_last_rec,
                            inc_ws,
                            inc_upd_raw,
                            cur["id"],
                        ),
                    )
                    refreshed = conn.execute("SELECT * FROM memories WHERE id = ?", (cur["id"],)).fetchone()
                    if refreshed is not None:
                        existing_mems[key] = refreshed
                    stats["memories_updated"] += 1
                elif best_recalls > int(cur["recall_count"] or 0):
                    conn.execute(
                        "UPDATE memories SET recall_count = ?, last_recalled_at = ? WHERE id = ?",
                        (best_recalls, best_last_rec, cur["id"]),
                    )

        # Apply incoming superseded tombstones so supersessions propagate across peers
        for t in incoming_tombstones:
            if not isinstance(t, dict):
                continue
            title = (t.get("title") or "").strip()
            key = (t.get("dedupe_key") or _norm_key(title)).strip()
            if not key:
                continue
            tomb_upd_raw = str(t.get("updated_at") or t.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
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

        # 2. Merge entity_merges redirects (cycle-free, transitive-collapsed, string-validated)
        local_merges: Dict[str, str] = {}
        mrow = conn.execute("SELECT value FROM cortex_meta WHERE key = 'entity_merges'").fetchone()
        if mrow:
            try:
                raw_lm = json.loads(mrow["value"] or "{}")
                if isinstance(raw_lm, dict):
                    local_merges = {str(k).strip(): str(v).strip() for k, v in raw_lm.items() if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip() and k.strip() != v.strip()}
            except Exception:
                local_merges = {}

        def _would_cycle(src_k: str, dst_v: str, mapping: Dict[str, str]) -> bool:
            cur_n = dst_v
            seen_c: set = {src_k}
            while cur_n in mapping:
                if cur_n in seen_c:
                    return True
                seen_c.add(cur_n)
                cur_n = mapping[cur_n]
            return cur_n in seen_c

        inc_merges = incoming.get("entity_merges") or {}
        if isinstance(inc_merges, dict):
            merged_changed = False
            for raw_src, raw_dst in inc_merges.items():
                if not isinstance(raw_src, str) or not isinstance(raw_dst, str):
                    continue
                src_ent, dst_ent = raw_src.strip(), raw_dst.strip()
                if not src_ent or not dst_ent or src_ent == dst_ent:
                    continue
                if _would_cycle(src_ent, dst_ent, local_merges):
                    continue
                if local_merges.get(src_ent) != dst_ent:
                    local_merges[src_ent] = dst_ent
                    merged_changed = True
            if merged_changed:
                conn.execute(
                    "INSERT INTO cortex_meta(key, value, updated_at) VALUES('entity_merges', ?, datetime('now')) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=datetime('now')",
                    (json.dumps(local_merges, ensure_ascii=False),),
                )

        def _resolve_ent(ename: str) -> str:
            seen_chain: set = set()
            cur_n = ename
            while cur_n in local_merges and cur_n not in seen_chain:
                seen_chain.add(cur_n)
                cur_n = local_merges[cur_n]
            return cur_n

        # Collapse transitive chains & sweep both entities AND orphaned relations cleanly
        for src_ent in list(local_merges.keys()):
            final_dst = _resolve_ent(src_ent)
            if not final_dst or final_dst == src_ent:
                continue
            has_ent = conn.execute("SELECT 1 FROM entities WHERE name = ?", (src_ent,)).fetchone()
            orphan_rels = conn.execute("SELECT * FROM relations WHERE subject = ? OR object = ?", (src_ent, src_ent)).fetchall()
            if has_ent or orphan_rels:
                conn.execute(
                    "INSERT INTO entities(name, entity_type) VALUES(?, 'entity') ON CONFLICT(name) DO NOTHING",
                    (final_dst,),
                )
                for rr in orphan_rels:
                    ns = _resolve_ent(rr["subject"])
                    no = _resolve_ent(rr["object"])
                    if ns != no:
                        conn.execute(
                            """INSERT INTO relations(subject, predicate, object, notes, valid_from, valid_until, weight, created_at)
                               VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                               ON CONFLICT(subject, predicate, object) DO NOTHING""",
                            (ns, rr["predicate"], no, rr["notes"], rr["valid_from"], rr["valid_until"], rr["weight"], rr["created_at"]),
                        )
                    conn.execute("DELETE FROM relations WHERE id = ?", (rr["id"],))
                if has_ent:
                    conn.execute("DELETE FROM entities WHERE name = ?", (src_ent,))

        # 2b. Merge entities
        for e in incoming.get("entities") or []:
            raw_name = (e.get("name") or "").strip()
            if not raw_name:
                continue
            name = _resolve_ent(raw_name)
            cur = conn.execute("SELECT * FROM entities WHERE name = ?", (name,)).fetchone()
            inc_upd = str(e.get("updated_at") or "")
            inc_sum = (e.get("summary") or "").strip()
            inc_type = cortex_engine.canonical_entity_type(e.get("entity_type", "concept"))
            inc_aliases = (e.get("aliases") or "").strip()
            if cur is None:
                conn.execute(
                    "INSERT INTO entities(name, entity_type, summary, aliases, updated_at) VALUES(?, ?, ?, ?, ?)",
                    (name, inc_type, inc_sum, inc_aliases, inc_upd or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")),
                )
                stats["entities_upserted"] += 1
            else:
                best_sum = inc_sum if len(inc_sum) > len(cur["summary"] or "") else (cur["summary"] or "")
                best_upd = max(str(cur["updated_at"] or ""), inc_upd)
                cur_type = cortex_engine.canonical_entity_type(cur["entity_type"])
                best_type = inc_type if (cur_type in ("entity", "concept") and inc_type not in ("entity", "concept")) else cur_type
                alias_set = {a.strip() for a in f"{cur['aliases'] or ''},{inc_aliases}".split(",") if a.strip()}
                best_aliases = ", ".join(sorted(alias_set))
                if (
                    best_sum != (cur["summary"] or "")
                    or best_upd != str(cur["updated_at"] or "")
                    or best_type != (cur["entity_type"] or "")
                    or best_aliases != (cur["aliases"] or "")
                ):
                    conn.execute(
                        "UPDATE entities SET entity_type = ?, summary = ?, aliases = ?, updated_at = ? WHERE name = ?",
                        (best_type, best_sum, best_aliases, best_upd, name),
                    )
                    stats["entities_upserted"] += 1

        # 3. Merge relations (UNIQUE subject, predicate, object) with bi-temporal fields
        for r in incoming.get("relations") or []:
            s = _resolve_ent((r.get("subject") or "").strip())
            p = (r.get("predicate") or "").strip()
            o = _resolve_ent((r.get("object") or "").strip())
            if not (s and p and o) or s == o:
                continue
            inc_notes = (r.get("notes") or "").strip()
            inc_vf = r.get("valid_from")
            inc_vu = r.get("valid_until")
            inc_w = float(r.get("weight") if r.get("weight") is not None else 1.0)
            cur = conn.execute(
                "SELECT id, notes, valid_from, valid_until, weight FROM relations WHERE subject = ? AND predicate = ? AND object = ?",
                (s, p, o),
            ).fetchone()
            if cur is None:
                conn.execute(
                    "INSERT INTO relations(subject, predicate, object, notes, valid_from, valid_until, weight, created_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                    (s, p, o, inc_notes, inc_vf, inc_vu, inc_w, r.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")),
                )
                stats["relations_upserted"] += 1
            else:
                new_notes = inc_notes if len(inc_notes) > len((cur["notes"] or "").strip()) else cur["notes"]
                new_vf = cur["valid_from"] or inc_vf
                new_vu = cur["valid_until"] or inc_vu
                if bool(cur["valid_until"]) != bool(inc_vu):
                    # Retired on one side, open on the other: open wins only if it was re-opened after the retirement.
                    open_vf = inc_vf if cur["valid_until"] else cur["valid_from"]
                    if open_vf and _norm_ts(open_vf) >= _norm_ts(new_vu):
                        new_vf, new_vu = open_vf, None
                new_w = max(float(cur["weight"] or 1.0), inc_w)
                if new_notes != cur["notes"] or new_vf != cur["valid_from"] or new_vu != cur["valid_until"] or new_w != float(cur["weight"] or 1.0):
                    conn.execute(
                        "UPDATE relations SET notes = ?, valid_from = ?, valid_until = ?, weight = ? WHERE id = ?",
                        (new_notes, new_vf, new_vu, new_w, cur["id"]),
                    )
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
            inc_crt = str(a.get("created_at") or inc_upd or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
            cur = existing_arts.get(key)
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
                cur_upd = _norm_ts(cur["updated_at"] or cur["created_at"] or "")
                inc_upd_n = _norm_ts(inc_upd)
                inc_sha = a.get("sha256", "")
                if (inc_upd_n > cur_upd) or (
                    inc_upd_n == cur_upd
                    and (
                        (inc_sha and inc_sha != (cur["sha256"] or ""))
                        or len(a.get("summary") or "") > len(cur["summary"] or "")
                        # Longer also covers a report whose owner moved it to its own "--<hash>" mirror file.
                        or len(a.get("mirror_path") or "") > len(cur["mirror_path"] or "")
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
            now_utc_s = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            inc_crt = it.get("created_at") or now_utc_s
            inc_upd_raw = it.get("updated_at") or it.get("last_checked_at") or inc_crt
            if cur is None:
                conn.execute(
                    """INSERT INTO standing_intents
                       (title, directive, cadence_hint, status, priority, linked_entities, last_checked_at, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        title,
                        it.get("directive", ""),
                        it.get("cadence_hint", "continuous"),
                        it.get("status", "active"),
                        int(it["priority"]) if it.get("priority") is not None else 3,
                        str(it.get("linked_entities") or ""),
                        it.get("last_checked_at"),
                        inc_crt,
                        inc_upd_raw,
                    ),
                )
                stats["intents_added"] += 1
            else:
                inc_ver = max(_norm_ts(it.get("updated_at")), _norm_ts(it.get("last_checked_at")))
                cur_ver = max(_norm_ts(cur["updated_at"]), _norm_ts(cur["last_checked_at"]))
                if inc_ver > cur_ver:
                    best_chk = it.get("last_checked_at") if _norm_ts(it.get("last_checked_at")) >= _norm_ts(cur["last_checked_at"]) else cur["last_checked_at"]
                    best_upd = it.get("updated_at") or it.get("last_checked_at") or cur["updated_at"]
                    best_linked = str(it["linked_entities"]) if it.get("linked_entities") is not None else (cur["linked_entities"] or "")
                    conn.execute(
                        """UPDATE standing_intents
                           SET directive = ?, cadence_hint = ?, status = ?, priority = ?, linked_entities = ?, last_checked_at = ?, updated_at = ?
                           WHERE id = ?""",
                        (
                            it.get("directive") or cur["directive"],
                            it.get("cadence_hint") or cur["cadence_hint"],
                            it.get("status") or cur["status"],
                            int(it["priority"]) if it.get("priority") is not None else cur["priority"],
                            best_linked,
                            best_chk,
                            best_upd,
                            cur["id"],
                        ),
                    )
                    stats["intents_updated"] += 1

        # 5b. Merge standing intent timeline events (deduped by intent_id + created_at + summary)
        inc_events = incoming.get("intent_events") or []
        if inc_events and _table_exists(conn, "intent_events"):
            intent_key_to_id = {
                _norm_key(r["title"]): r["id"]
                for r in conn.execute("SELECT id, title FROM standing_intents").fetchall()
            }
            existing_ev_keys = {
                (int(r["intent_id"]), str(r["created_at"] or "")[:19], _norm_key(r["summary"]))
                for r in conn.execute("SELECT intent_id, created_at, summary FROM intent_events").fetchall()
            }
            for ev in inc_events:
                if not isinstance(ev, dict):
                    continue
                iid = intent_key_to_id.get(_norm_key(ev.get("intent_title") or ""))
                summ = (ev.get("summary") or "").strip()
                cts = str(ev.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
                if not iid or not summ:
                    continue
                ek = (iid, cts[:19], _norm_key(summ))
                if ek not in existing_ev_keys:
                    conn.execute(
                        "INSERT INTO intent_events(intent_id, event_type, summary, status, created_at) VALUES(?, ?, ?, ?, ?)",
                        (iid, ev.get("event_type") or "note", summ, ev.get("status") or "logged", cts),
                    )
                    existing_ev_keys.add(ek)

        # 6. Merge Agency Engine routines table (if present in incoming snapshot)
        incoming_routines = incoming.get("routines") or []
        if incoming_routines:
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
                inc_upd_raw = str(rt.get("updated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
                if cur is None:
                    conn.execute(
                        """INSERT INTO routines
                           (slug, title, description, parameters_json, steps_markdown, verification,
                            schedule_hint, run_count, last_run_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            slug,
                            rt.get("title") or slug,
                            rt.get("description") or "",
                            rt.get("parameters_json") or "[]",
                            rt.get("steps_markdown") or "",
                            rt.get("verification") or "",
                            rt.get("schedule_hint") or "",
                            int(rt.get("run_count") or 0),
                            rt.get("last_run_at"),
                            inc_upd_raw,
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
                    playbook_newer = inc_upd > cur_upd
                    counters_changed = (best_runs != int(cur["run_count"] or 0)) or (best_last_run != cur_last_run)
                    if playbook_newer or counters_changed:
                        conn.execute(
                            """UPDATE routines
                               SET title = ?, description = ?, parameters_json = ?, steps_markdown = ?,
                                   verification = ?, schedule_hint = ?, run_count = ?, last_run_at = ?, updated_at = ?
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
                                slug,
                            ),
                        )
                        stats["routines_updated"] += 1

        conn.commit()
        if stats["memories_added"] or stats["memories_updated"]:
            try:
                cortex_engine.ensure_all_memory_sketches(conn)
            except Exception:
                pass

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

    # 7. Merge constitutional markdown docs (shared file_lock + atomic_write_text + rotating .bak + shrink-guard)
    for doc_name, meta in (incoming.get("docs") or {}).items():
        if doc_name not in PROFILE_DOCS or not isinstance(meta, dict):
            continue
        inc_txt = meta.get("content")
        inc_mtime = float(meta.get("mtime") or 0)
        if not isinstance(inc_txt, str) or not inc_txt.strip():
            continue
        inc_norm = _canonical_lf(inc_txt)
        inc_len = len(inc_norm.strip())
        min_floor = MIN_PROFILE_DOC_CHARS.get(doc_name, 400)
        fp = cortex_dir / doc_name
        with cortex_runtime.file_lock(cortex_dir / f".{doc_name}.lock", wait_sec=10.0) as locked:
            if not locked:
                stats["docs_rejected"].append({"doc": doc_name, "reason": "lock_timeout"})
                continue
            if not fp.exists():
                cortex_runtime.atomic_write_text(fp, inc_norm)
                os.utime(fp, (inc_mtime or time.time(), inc_mtime or time.time()))
                stats["docs_updated"].append(doc_name)
            else:
                cur_norm = _canonical_lf(fp.read_text(encoding="utf-8", errors="replace"))
                cur_len = len(cur_norm.strip())
                cur_mtime = fp.stat().st_mtime
                if cur_norm != inc_norm and inc_mtime > cur_mtime + 1.0:
                    if not allow_doc_shrink and cur_len >= min_floor and (
                        inc_len < min_floor or inc_len < int(cur_len * MAX_PROFILE_SHRINK_RATIO)
                    ):
                        stats["docs_rejected"].append(
                            {
                                "doc": doc_name,
                                "reason": "shrink_guard",
                                "current_chars": cur_len,
                                "incoming_chars": inc_len,
                                "min_floor": min_floor,
                            }
                        )
                        continue
                    _write_rotating_bak(cortex_dir, doc_name, cur_norm)
                    cortex_runtime.atomic_write_text(fp, inc_norm)
                    os.utime(fp, (inc_mtime, inc_mtime))
                    stats["docs_updated"].append(doc_name)

    # 8. Merge synced JSON config docs (e.g. settings.json; shared lock + atomic write + rotating .bak)
    for cfg_name, meta in (incoming.get("config_docs") or {}).items():
        if cfg_name not in SYNCED_CONFIG_DOCS or not isinstance(meta, dict):
            continue
        inc_txt = meta.get("content")
        inc_mtime = float(meta.get("mtime") or 0)
        if not isinstance(inc_txt, str) or not inc_txt.strip():
            continue
        try:
            parsed = json.loads(inc_txt)
            if not isinstance(parsed, dict):
                continue
        except Exception:
            continue
        inc_norm = _canonical_lf(inc_txt)
        fp = cortex_dir / cfg_name
        with cortex_runtime.file_lock(cortex_dir / f".{cfg_name}.lock", wait_sec=10.0) as locked:
            if not locked:
                continue
            if not fp.exists():
                cortex_runtime.atomic_write_text(fp, inc_norm)
                os.utime(fp, (inc_mtime or time.time(), inc_mtime or time.time()))
                stats["config_docs_updated"].append(cfg_name)
            else:
                cur_norm = _canonical_lf(fp.read_text(encoding="utf-8", errors="replace"))
                cur_mtime = fp.stat().st_mtime
                if cur_norm != inc_norm and inc_mtime > cur_mtime + 1.0:
                    _write_rotating_bak(cortex_dir, cfg_name, cur_norm)
                    cortex_runtime.atomic_write_text(fp, inc_norm)
                    os.utime(fp, (inc_mtime, inc_mtime))
                    stats["config_docs_updated"].append(cfg_name)

    council_merge = _merge_optional_council_ledger(incoming.get("council_ledger"), cortex_dir)
    if council_merge is not None:
        stats["council_ledger"] = council_merge

    stats["totals"] = totals
    return stats


def _load_mesh() -> Tuple[Dict[str, Any], str]:
    peers_file, token_file = _mesh_paths()
    cfg = json.loads(peers_file.read_text(encoding="utf-8"))
    token = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if not token:
        token = token_file.read_text(encoding="utf-8").strip()
    return cfg, token


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _http_call(peer_meta: Dict[str, Any], token: str, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 12.0) -> Dict[str, Any]:
    url = peer_meta["url"].rstrip("/") + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    self_peer = ""
    try:
        peers_file, _ = _mesh_paths()
        self_peer = (json.loads(peers_file.read_text(encoding="utf-8")).get("self") or "").strip()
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
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    # No redirects: urllib would re-send the mesh token to the new host
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _remote_python_bin(peer_meta: Dict[str, Any]) -> str:
    if peer_meta.get("python"):
        return str(peer_meta["python"])
    os_name = (peer_meta.get("os") or "").lower()
    if os_name == "windows":
        return "python"
    if os_name == "linux":
        return "python3"
    return "/opt/homebrew/bin/python3"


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


def sync_with_peer(peer_name: str, peer_meta: Dict[str, Any], token: str, cortex_dir: Path = CORTEX_DIR, timeout: float = 12.0) -> Dict[str, Any]:
    remote_cortex = peer_meta["cortex_dir"].rstrip("/\\")
    remote_plugins = peer_meta["plugins_dir"].rstrip("/\\")
    is_win = (peer_meta.get("os") or "").lower() == "windows"
    sep = "\\" if is_win else "/"
    py_bin = _remote_python_bin(peer_meta)

    tag = f"{os.getpid()}_{uuid.uuid4().hex[:10]}"
    in_path = f"{remote_cortex}{sep}.cortex_sync_in_{tag}.json"
    out_path = f"{remote_cortex}{sep}.cortex_sync_out_{tag}.json"
    remote_script = f"{remote_plugins}{sep}cortex{sep}scripts{sep}cortex_sync.py"
    legacy_script = f"{remote_plugins}{sep}cortex-memory{sep}scripts{sep}cortex_sync.py"

    try:
        # 1. Export local snapshot and stage to peer (keep plain JSON when <4.8MB for legacy-peer compat)
        local_snap = export_snapshot(cortex_dir)
        in_content = _encode_transport_json(local_snap, compress_threshold=4_800_000)
        write_res = _http_call(
            peer_meta,
            token,
            "POST",
            "/v1/file/write",
            {"path": in_path, "content": in_content},
            timeout=timeout,
        )
        if not write_res.get("ok"):
            raise RuntimeError(f"Failed staging sync bundle to {peer_name}: {write_res}")

        # 2. Run lossless merge on peer and have peer write post-merge snapshot (fallback to legacy cortex-memory path if peer not yet migrated)
        cmd = _remote_py_cmd(
            is_win,
            py_bin,
            remote_script,
            ["--cortex-dir", remote_cortex, "--merge-file", in_path, "--out", out_path],
        )
        exec_res = _http_call(
            peer_meta,
            token,
            "POST",
            "/v1/exec",
            {"command": cmd, "timeout": int(timeout) + 5},
            timeout=timeout + 10,
        )
        if (not exec_res.get("ok") or exec_res.get("returncode", 1) != 0) and "No such file" in str(exec_res.get("stderr") or ""):
            cmd_legacy = _remote_py_cmd(
                is_win,
                py_bin,
                legacy_script,
                ["--cortex-dir", remote_cortex, "--merge-file", in_path, "--out", out_path],
            )
            exec_res = _http_call(
                peer_meta,
                token,
                "POST",
                "/v1/exec",
                {"command": cmd_legacy, "timeout": int(timeout) + 5},
                timeout=timeout + 10,
            )
        remote_stats: Dict[str, Any] = {}
        if exec_res.get("ok") and exec_res.get("returncode", 1) == 0:
            try:
                remote_stats = json.loads((exec_res.get("stdout") or "").strip())
            except Exception:
                remote_stats = {"raw": (exec_res.get("stdout") or "").strip()[:300]}

        needs_legacy_retry = (
            not exec_res.get("ok")
            or exec_res.get("returncode", 1) != 0
            or (
                isinstance(remote_stats, dict)
                and remote_stats.get("rejected") == "tiny_peer_guard"
                and len(local_snap.get("memories") or []) >= 10
            )
        )
        if needs_legacy_retry and '"_cortex_zlib_b64"' in in_content and "council_ledger" in local_snap:
            # Legacy peer fallback: if peer hasn't updated cortex_sync.py yet and snapshot >4.8MB triggered zlib envelope
            # (causing old cortex_sync.py to see 0 top-level memories and trip tiny_peer_guard), retry once without
            # optional council_ledger payload so core Cortex memories still sync cleanly.
            slim_snap = {k: v for k, v in local_snap.items() if k != "council_ledger"}
            slim_raw = json.dumps(slim_snap, ensure_ascii=False)
            if len(slim_raw.encode("utf-8")) <= 5_100_000:
                w2 = _http_call(peer_meta, token, "POST", "/v1/file/write", {"path": in_path, "content": slim_raw}, timeout=timeout)
                if w2.get("ok"):
                    exec_res = _http_call(peer_meta, token, "POST", "/v1/exec", {"command": cmd, "timeout": int(timeout) + 5}, timeout=timeout + 10)
                    if exec_res.get("ok") and exec_res.get("returncode", 1) == 0:
                        try:
                            remote_stats = json.loads((exec_res.get("stdout") or "").strip())
                        except Exception:
                            remote_stats = {"raw": (exec_res.get("stdout") or "").strip()[:300]}
        if not exec_res.get("ok") or exec_res.get("returncode", 1) != 0:
            raise RuntimeError(f"Remote merge failed on {peer_name}: {exec_res.get('stderr') or exec_res.get('stdout') or exec_res}")

        # 3. Read peer's post-merge snapshot back and merge into local Cortex
        read_res = _http_call(peer_meta, token, "POST", "/v1/file/read", {"path": out_path}, timeout=timeout)
        if not read_res.get("ok"):
            raise RuntimeError(f"Failed reading post-merge snapshot from {peer_name}: {read_res}")
        remote_snap = _decode_transport_json(read_res["content"])
        local_stats = merge_snapshot(remote_snap, cortex_dir)
        if local_stats.get("rejected"):
            raise RuntimeError(f"Nothing merged from {peer_name}: {local_stats.get('reason')}")

        # 4. Record sync timestamp atomically
        state_path = cortex_dir / "sync_state.json"
        cortex_runtime.atomic_write_text(
            state_path,
            json.dumps(
                {
                    "last_sync_utc": datetime.now(timezone.utc).isoformat(),
                    "peer": peer_name,
                    "totals": local_stats.get("totals"),
                },
                indent=2,
            ),
        )

        return {
            "ok": True,
            "peer": peer_name,
            "remote_merge": remote_stats,
            "local_merge": local_stats,
        }
    finally:
        # Always clean up remote staging/output temp files so they never leak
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


def _tailscale_peer_online_map() -> Dict[str, bool]:
    """Read local tailscaled peer Online status with zero network packets (fail-open {})."""
    raw = ""
    sock_path = "/run/tailscale/tailscaled.sock"
    if os.path.exists(sock_path):
        try:
            class _UnixHTTP(http.client.HTTPConnection):
                def connect(self) -> None:
                    self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self.sock.settimeout(1.0)
                    self.sock.connect(sock_path)
            conn = _UnixHTTP("local-tailscaled.sock", timeout=1.0)
            conn.request("GET", "/localapi/v0/status")
            resp = conn.getresponse()
            if resp.status == 200:
                raw = resp.read().decode("utf-8", errors="ignore")
            conn.close()
        except Exception:
            raw = ""
    if not raw:
        try:
            p = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2.0)
            if p.returncode == 0:
                raw = p.stdout
        except Exception:
            return {}
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    out: Dict[str, bool] = {}
    for peer in (data.get("Peer") or {}).values():
        if not isinstance(peer, dict):
            continue
        online = bool(peer.get("Online", False))
        dn = str(peer.get("DNSName") or "").strip().rstrip(".").lower()
        hn = str(peer.get("HostName") or "").strip().lower()
        if dn:
            out[dn] = online
        if hn:
            out[hn] = online
        for ip in peer.get("TailscaleIPs") or []:
            ips = str(ip).strip().lower()
            if ips:
                out[ips] = online
    return out


def _is_peer_offline_in_tailscale(ts_map: Dict[str, bool], meta: Dict[str, Any]) -> bool:
    if not ts_map:
        return False
    checks: List[str] = []
    url_val = str(meta.get("url") or "")
    if url_val:
        try:
            host = (urllib.parse.urlparse(url_val).hostname or "").strip().rstrip(".").lower()
            if host:
                checks.append(host)
        except Exception:
            pass
    for k in ("tailscale_dns", "tailscale_ip"):
        v = str(meta.get(k) or "").strip().rstrip(".").lower()
        if v:
            checks.append(v)
    for key in checks:
        if key in ts_map:
            return not ts_map[key]
    return False


def sync_with_peers(target_peer: Optional[str] = None, cortex_dir: Path = CORTEX_DIR, timeout: float = 12.0) -> Dict[str, Any]:
    if os.environ.get("CORTEX_NO_SYNC", "").strip().lower() in ("1", "true", "yes", "on"):
        return {"ok": True, "skipped": "CORTEX_NO_SYNC", "results": []}
    peers_file, token_file = _mesh_paths()
    env_token = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if not peers_file.exists() or (not env_token and not token_file.exists()):
        return {"ok": False, "error": "Antigravity peer mesh config not found"}
    cfg, token = _load_mesh()
    self_name = (cfg.get("self") or "").strip()
    ts_online_map = {} if target_peer else _tailscale_peer_online_map()
    results = []
    for pname, meta in (cfg.get("peers") or {}).items():
        if pname == self_name:
            continue
        if target_peer and pname.lower() != target_peer.lower():
            continue
        if not meta.get("cortex_dir") or not meta.get("plugins_dir"):
            continue
        if not target_peer and _is_peer_offline_in_tailscale(ts_online_map, meta):
            results.append({"ok": False, "peer": pname, "sleeping": True, "error": "tailscale_offline"})
            continue
        try:
            results.append(sync_with_peer(pname, meta, token, cortex_dir=cortex_dir, timeout=timeout))
        except Exception as exc:
            results.append({"ok": False, "peer": pname, "error": str(exc)})
    if not results:
        if target_peer:
            return {"ok": False, "self": self_name, "error": f"Peer not found: {target_peer}", "results": []}
        return {"ok": True, "self": self_name, "note": "No remote Cortex peers configured.", "results": []}
    ok_count = sum(1 for r in results if r.get("ok"))
    all_ok = all(r.get("ok") for r in results)
    # In multi-peer fleet sync (target_peer is None), sleeping dual-boot siblings
    # (e.g. mac-host/win-host when Omarchy is booted) should not fail the run
    # when at least one reachable peer synced cleanly.
    overall_ok = all_ok if target_peer else (ok_count > 0)
    return {
        "ok": overall_ok,
        "all_ok": all_ok,
        "synced_count": ok_count,
        "total_peers": len(results),
        "self": self_name,
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Bidirectional lossless Cortex sync across Antigravity peers")
    parser.add_argument("--cortex-dir", default=str(CORTEX_DIR))
    parser.add_argument("--export", metavar="FILE", help="Export local Cortex snapshot JSON (or '-' for stdout)")
    parser.add_argument("--merge-file", metavar="FILE", help="Merge snapshot JSON file into local Cortex and delete input file")
    parser.add_argument("--out", metavar="FILE", help="When used with --merge-file, write post-merge snapshot JSON here")
    parser.add_argument("--sync", action="store_true", help="Bidirectionally sync with configured Cortex peer(s)")
    parser.add_argument("--peer", help="Optional specific peer name (e.g. mac-host or win-host)")
    parser.add_argument("--timeout", type=float, default=12.0)
    parser.add_argument("--allow-doc-shrink", action="store_true", help="Allow >50%% shrink or <400-char SOUL.md/USER.md replacement")
    parser.add_argument("--allow-tiny-peer", action="store_true", help="Allow merging a <10-memory snapshot into a >=50-memory vault")
    parser.add_argument("--status", action="store_true", help="Print local Cortex counts and last sync timestamp")
    args = parser.parse_args()

    cdir = Path(args.cortex_dir)

    if args.export:
        snap = export_snapshot(cdir)
        text = json.dumps(snap, ensure_ascii=False, indent=2)
        if args.export == "-":
            print(text)
        else:
            cortex_runtime.atomic_write_text(Path(args.export), text)
        return 0

    if args.merge_file:
        in_p = Path(args.merge_file)
        incoming = _decode_transport_json(in_p.read_text(encoding="utf-8"))
        stats = merge_snapshot(
            incoming,
            cdir,
            allow_doc_shrink=args.allow_doc_shrink,
            allow_tiny_peer=args.allow_tiny_peer,
        )
        try:
            in_p.unlink(missing_ok=True)
        except Exception:
            pass
        if args.out:
            cortex_runtime.atomic_write_text(Path(args.out), _encode_transport_json(export_snapshot(cdir)))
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
    res = sync_with_peers(target_peer=args.peer, cortex_dir=cdir, timeout=args.timeout)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
