#!/usr/bin/env python3
"""
Cortex 2.0 MCP Server + SEP-1865 MCP App (Cortex Hub 2.0).
Pure Python 3.9+ stdlib core (delegating to cortex_engine, cortex_artifacts, cortex_dream, cortex_sync).
Hot-reloads scripts/cortex_hub_ui.html on every resources/read.
"""
from __future__ import annotations

import argparse
import json
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_artifacts
import cortex_comms
import cortex_dream
import cortex_engine
import cortex_runtime
import agency_mcp
import cortex_x_research_ext

APP_URI = "ui://cortex/hub.html"
MESSAGES_APP_URI = cortex_comms.MESSAGES_APP_URI
LEGACY_MESSAGES_APP_URI = cortex_comms.LEGACY_MESSAGES_APP_URI
UI_HTML_PATH = Path(os.environ.get("CORTEX_HUB_UI_HTML", str(SCRIPT_DIR / "cortex_hub_ui.html")))
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

_SYNC_LOCK = threading.Lock()
_SYNC_RUNNING = False
_SYNC_PENDING = False
_SYNC_DEBOUNCE_SEC = 1.5


def _is_background_sync_allowed(cortex_dir: Path) -> bool:
    """Prevent isolated/tempdir tests or CORTEX_NO_SYNC environments from ever pushing to production Peer Mesh."""
    if os.environ.get("CORTEX_NO_SYNC", "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    if os.environ.get("CORTEX_ALLOW_CUSTOM_DIR_SYNC", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    try:
        canonical = (Path.home() / ".gemini" / "cortex").resolve()
        return cortex_dir.resolve() == canonical
    except Exception:
        return False


def trigger_background_sync(cortex_dir: Path) -> None:
    """Coalesced, serialized best-effort bidirectional Cortex sync with configured mesh peer(s)."""
    if not _is_background_sync_allowed(cortex_dir):
        return
    global _SYNC_RUNNING, _SYNC_PENDING
    with _SYNC_LOCK:
        if _SYNC_RUNNING:
            _SYNC_PENDING = True
            return
        _SYNC_RUNNING = True
        _SYNC_PENDING = False

    def _worker() -> None:
        global _SYNC_RUNNING, _SYNC_PENDING
        try:
            while True:
                time.sleep(_SYNC_DEBOUNCE_SEC)
                with _SYNC_LOCK:
                    _SYNC_PENDING = False
                try:
                    import cortex_sync
                    cortex_sync.sync_with_peers(cortex_dir=cortex_dir, timeout=10.0)
                except Exception:
                    pass
                with _SYNC_LOCK:
                    if not _SYNC_PENDING:
                        _SYNC_RUNNING = False
                        return
        except Exception:
            with _SYNC_LOCK:
                _SYNC_RUNNING = False
                _SYNC_PENDING = False

    t = threading.Thread(target=_worker, daemon=True)
    t.start()


def load_hub_html() -> str:
    if UI_HTML_PATH.exists():
        base = UI_HTML_PATH.read_text(encoding="utf-8", errors="replace")
        return cortex_x_research_ext.inject_into_hub_html(base)
    return "<!doctype html><html><body><h3>cortex_hub_ui.html missing</h3></body></html>"


def build_bootstrap_snapshot(cortex_dir: Path, conn: sqlite3.Connection) -> Dict[str, Any]:
    """
    Compact (<60KB) initial Hub bootstrap payload — well below the 1 MiB trajectory cap.
    Lists & Knowledge Graph paginate/load via dedicated app-only server tools (ZERO 200-cap!).
    """
    stats = cortex_engine.get_true_stats(cortex_dir, conn)
    intents = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM standing_intents ORDER BY status ASC, priority DESC, id ASC LIMIT 100"
        ).fetchall()
    ]
    events_by_intent: Dict[int, List[Dict[str, Any]]] = {}
    for ev in conn.execute("SELECT * FROM intent_events ORDER BY created_at DESC LIMIT 200").fetchall():
        iid = int(ev["intent_id"])
        events_by_intent.setdefault(iid, []).append(dict(ev))
    for it in intents:
        it["events"] = events_by_intent.get(int(it["id"]), [])[:12]

    routines = [
        dict(r)
        for r in conn.execute(
            "SELECT slug, title, description, parameters_json, steps_markdown, verification, schedule_hint, run_count, last_run_at, updated_at "
            "FROM routines ORDER BY updated_at DESC"
        ).fetchall()
    ]
    dream_runs = [
        dict(r)
        for r in conn.execute("SELECT * FROM dream_runs ORDER BY id DESC LIMIT 12").fetchall()
    ]
    docs = {}
    doc_etags = {}
    for d in ("SOUL.md", "USER.md"):
        p = cortex_dir / d
        txt = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        docs[d] = txt
        doc_etags[d] = cortex_runtime.compute_etag(txt)

    return {
        "stats": stats,
        "intents": intents,
        "routines": routines,
        "dream_runs": dream_runs,
        "docs": docs,
        "doc_etags": doc_etags,
        "x_research": cortex_x_research_ext.get_bootstrap_summary(cortex_dir),
    }


TOOLS = [
    {
        "name": "cortex_recall",
        "description": "Unified hybrid recall across ALL Cortex layers in one call: Semantic Vault memories (FTS5 BM25 + Local Semantic Sketch + HippoRAG 2-Hop KG Personalized PageRank), Knowledge Graph entities/edges, indexed Markdown reports, FTS5 conversation transcripts, Routines, and cross-channel Comms (SMS/MMS/RCS texts, Fastmail, and Gmail).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language question, topic, entity, or keywords."},
                "limit_memories": {"type": "integer", "default": 8},
                "limit_artifacts": {"type": "integer", "default": 5},
                "limit_edges": {"type": "integer", "default": 8},
                "limit_transcripts": {"type": "integer", "default": 4},
                "include_comms": {"type": "boolean", "default": True, "description": "Include timeout-bounded SMS/MMS/RCS, Fastmail, and Gmail comms recall."},
                "limit_comms": {"type": "integer", "default": 5, "description": "Maximum comms hits per channel when include_comms is true."},
                "workspace": {"type": "string", "description": "Optional workspace/project name for affinity boost."},
            },
            "required": ["query"],
        },
        "_meta": {"antigravity/alwaysLoad": True, "ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "memory_store",
        "description": "Store a durable semantic fact, user preference, architectural decision, or procedural lesson in Cortex SQLite FTS5 + semantic memory. Optionally supersedes an outdated memory ID and assigns a bi-temporal tier.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short descriptive title."},
                "content": {"type": "string", "description": "Detailed memory content (Markdown supported)."},
                "category": {
                    "type": "string",
                    "enum": ["preference", "decision", "fact", "lesson", "episode", "architecture"],
                    "description": "Memory classification.",
                },
                "memory_tier": {
                    "type": "string",
                    "enum": ["core", "project", "working", "episodic"],
                    "description": "Lifecycle tier: 'core' (always injected in Tier-0 guardrails), 'project', 'working', or 'episodic'. Auto-inferred if omitted.",
                },
                "tags": {"type": "string", "description": "Comma-separated tags."},
                "importance": {"type": "integer", "minimum": 1, "maximum": 5, "description": "1 (low) to 5 (critical)."},
                "pinned": {"type": "boolean", "description": "Pin high-leverage memory."},
                "supersedes_id": {"type": "integer", "description": "Optional ID of older memory this replaces."},
                "valid_from": {"type": "string", "description": "Optional ISO date when fact became valid."},
                "valid_until": {"type": "string", "description": "Optional ISO date when temporary fact expires."},
                "workspace_hint": {"type": "string", "description": "Optional repo/project folder name for workspace-aware boot."},
            },
            "required": ["title", "content"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "memory_search",
        "description": "Search Cortex persistent memory using Hybrid RRF (SQLite FTS5 BM25 + Local Semantic Sketch + 2-Hop Knowledge Graph PPR) or list top memories by category/tier.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords or natural-language query (omit to list top memories)."},
                "category": {"type": "string", "description": "Optional category filter."},
                "tier": {"type": "string", "enum": ["core", "project", "working", "episodic"], "description": "Optional memory_tier filter."},
                "include_superseded": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 10},
            },
        },
        "_meta": {"antigravity/alwaysLoad": True, "ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "artifact_search",
        "description": "Search indexed Antigravity Markdown reports, audits, blueprints, research dossiers, and walkthroughs across all synced machines (mac-host + win-host) using SQLite FTS5 BM25.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "FTS5 search keywords (omit to list most recent reports)."},
                "host": {"type": "string", "description": "Optional host filter (e.g., mac-host, win-host)."},
                "doc_type": {"type": "string", "description": "Optional doc_type filter."},
                "limit": {"type": "integer", "default": 20},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "artifact_read",
        "description": "Read a line-bounded, redacted slice of an indexed Markdown report/audit/blueprint by artifact_id (returns content, #Lstart-Lend citation, total_lines, truncated, and next_from pagination cursor). Runs full-file secret & <private> redaction before slicing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "integer", "description": "Indexed artifact ID from artifact_search or cortex_recall."},
                "from_line": {"type": "integer", "default": 1, "description": "1-indexed starting line number."},
                "lines": {"type": "integer", "default": 120, "description": "Maximum whole lines to return (1-500)."},
                "max_chars": {"type": "integer", "default": 12000, "description": "Maximum characters per page (256-32000, whole-line bounded with >=1 line progress)."},
            },
            "required": ["artifact_id"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "artifact_upsert",
        "description": "Register or update a Markdown report/audit/blueprint in Cortex's cross-peer Reports Registry, optionally wiring a Knowledge Graph edge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Absolute path to the Markdown file."},
                "host": {"type": "string", "description": "Host name (defaults to local peer host)."},
                "title": {"type": "string", "description": "Optional override title."},
                "doc_type": {"type": "string", "description": "Optional doc_type override."},
                "summary": {"type": "string", "description": "Optional summary override."},
                "tags": {"type": "string", "description": "Optional comma-separated tags."},
                "conversation_id": {"type": "string", "description": "Optional Antigravity conversation ID."},
                "source": {"type": "string", "default": "brain"},
                "link_entity": {"type": "string", "description": "Optional core entity name to link in Knowledge Graph."},
                "link_predicate": {"type": "string", "default": "documented_in"},
            },
            "required": ["file_path"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "artifact_scan",
        "description": "Scan local ~/.gemini/antigravity/brain/<conv>/*.md reports into Cortex FTS5, optionally mirroring into ~/Documents/Antigravity-Reports and syncing across mesh peers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mirror": {"type": "boolean", "default": True},
                "sync_peers": {"type": "boolean", "default": False},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "transcript_search",
        "description": "Instant FTS5 time-travel search across ALL past Antigravity conversation transcripts (auto-indexes locally on first run).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords or phrase to locate across all indexed conversation logs."},
                "limit": {"type": "integer", "default": 12},
            },
            "required": ["query"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "kg_upsert_relation",
        "description": "Record or update a bi-temporal Entity-Relationship edge (subject -> predicate -> object) in the Cortex Knowledge Graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "predicate": {"type": "string"},
                "object": {"type": "string"},
                "subject_type": {"type": "string", "default": "entity"},
                "object_type": {"type": "string", "default": "entity"},
                "notes": {"type": "string", "default": ""},
                "valid_from": {"type": "string"},
                "valid_until": {"type": "string"},
                "weight": {"type": "number", "default": 1.0},
            },
            "required": ["subject", "predicate", "object"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "kg_query_entity",
        "description": "Query Knowledge Graph relationships (and 2-hop PPR neighbors) around an entity or keyword.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity": {"type": "string", "description": "Entity name or substring."},
                "include_historical": {"type": "boolean", "default": False},
            },
            "required": ["entity"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "intent_manage",
        "description": "Manage Standing Intents ('Dots' — ongoing multi-session goals, watch items, proactive timeline events, and duties).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "create", "update_status", "touch_checked", "log_event"]},
                "intent_id": {"type": "integer"},
                "title": {"type": "string"},
                "directive": {"type": "string"},
                "cadence_hint": {"type": "string", "default": "continuous"},
                "priority": {"type": "integer", "default": 3},
                "status": {"type": "string", "enum": ["active", "paused", "completed"]},
                "event_type": {"type": "string", "default": "checkin"},
                "summary": {"type": "string"},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "profile_doc",
        "description": "Read or update constitutional Markdown files in ~/.gemini/cortex/ (SOUL.md, USER.md). Returns canonical LF SHA-256 etag and % full budget metadata; supports optional optimistic if_match CAS and rotating .bak + shrink-guard protection.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "write", "append"]},
                "doc_name": {"type": "string", "enum": ["SOUL.md", "USER.md"]},
                "content": {"type": "string"},
                "if_match": {"type": "string", "description": "Optional SHA-256 base64url etag from prior read for optimistic CAS."},
                "allow_shrink": {"type": "boolean", "default": False, "description": "Explicitly bypass >50% / min_floor shrink guard (still writes rotating .bak)."},
            },
            "required": ["action", "doc_name"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "cortex_dream",
        "description": "Run Cortex Dreaming consolidation: incrementally index all transcripts into FTS5, refresh semantic sketches, canonicalize Knowledge Graph entities, audit memory overlaps/pins, import Obsidian Inbox notes, and export/git-commit the Obsidian-compatible Markdown Vault (~/Documents/Cortex-Vault/).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "export_vault": {"type": "boolean", "default": True},
                "demote_stale_pins": {"type": "boolean", "default": False},
                "sync_peers": {"type": "boolean", "default": False},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "cortex_sync",
        "description": "Bidirectionally merge Cortex (schema v4: memories, entities, relations, entity_merges, artifacts, standing_intents, intent_events, routines) and profile docs across configured Antigravity mesh peers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Optional target peer name."},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "open_cortex_hub",
        "title": "Cortex",
        "description": "Open the interactive Cortex MCP App (Overview, 60fps Knowledge Graph Network, Unlimited Semantic Vault, Reports Reader, Transcripts FTS5, X Research Vault, Watchlist & Playbooks, Charter & Health).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tab": {"type": "string", "enum": ["overview", "graph", "memories", "reports", "transcripts", "x_research", "intents", "docs"]},
                "focus": {"type": "string", "description": "Optional initial entity or query to focus."},
            },
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Cortex"},
                    {"type": "global", "title": "Cortex"},
                ]
            },
        },
    },
    # ---------------- APP-ONLY UI TOOLS (Hidden from model, zero trajectory bloat!) ----------------
    {
        "name": "cortex_ui_memories",
        "description": "App-only paginated server-side memory search & browse across all memories (no 200 cap).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "category": {"type": "string", "default": ""},
                "tier": {"type": "string", "default": ""},
                "workspace": {"type": "string", "default": ""},
                "sort": {"type": "string", "default": "default"},
                "pinned_only": {"type": "boolean", "default": False},
                "include_superseded": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 60},
                "offset": {"type": "integer", "default": 0},
                "memory_id": {"type": "integer", "description": "Optional specific memory ID to fetch full detail + lineage."},
                "memory_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Optional pair/list of memory IDs for side-by-side hygiene comparison.",
                },
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "cortex_ui_memory_mutate",
        "description": "App-only memory update, pin toggle, tier change, supersede, archive, or restore.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["update", "toggle_pin", "set_tier", "supersede", "archive", "restore"]},
                "memory_id": {"type": "integer"},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "category": {"type": "string"},
                "memory_tier": {"type": "string"},
                "tags": {"type": "string"},
                "importance": {"type": "integer"},
                "pinned": {"type": "boolean"},
                "valid_until": {"type": "string"},
                "workspace_hint": {"type": "string"},
            },
            "required": ["action", "memory_id"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "cortex_ui_graph",
        "description": "App-only full or filtered Knowledge Graph loader (all nodes + edges, no 200 cap).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_historical": {"type": "boolean", "default": False},
                "collapse_reports": {"type": "boolean", "default": False},
                "entity_type": {"type": "string", "default": ""},
                "predicate": {"type": "string", "default": ""},
                "focus_entity": {"type": "string", "default": ""},
                "hops": {"type": "integer", "default": 2},
                "min_degree": {"type": "integer", "default": 0},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "cortex_ui_entity_dossier",
        "description": "App-only deep entity dossier (summary, incoming/outgoing edges, related memories, linked reports) + optional entity/edge mutations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity": {"type": "string"},
                "action": {"type": "string", "enum": ["get", "update_entity", "invalidate_edge", "delete_edge"], "default": "get"},
                "entity_type": {"type": "string"},
                "summary": {"type": "string"},
                "aliases": {"type": "string"},
                "edge_id": {"type": "integer"},
            },
            "required": ["entity"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "cortex_ui_reports",
        "description": "App-only server-side FTS5 paginated Reports & Audits loader.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "host": {"type": "string", "default": ""},
                "doc_type": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 60},
                "offset": {"type": "integer", "default": 0},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "cortex_ui_read_artifact",
        "description": "App-only Markdown file reader for an indexed artifact (returns content + file_uri for native Antigravity fileView).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "artifact_id": {"type": "integer"},
            },
            "required": ["artifact_id"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "cortex_ui_transcripts",
        "description": "App-only server-side FTS5 paginated search across all indexed conversation transcripts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 40},
                "offset": {"type": "integer", "default": 0},
                "reindex": {"type": "boolean", "default": False},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "cortex_ui_omnibox",
        "description": "App-only Ctrl+K global unified search across Memories, Entities, Reports, Transcripts, Intents, and Routines.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
            },
            "required": ["query"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "cortex_ui_visual_guide",
        "description": "App-only lazy loader for Cortex Hub OLED Neon visual architecture & taxonomy guide diagrams.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
] + agency_mcp.TOOLS + cortex_x_research_ext.TOOLS + cortex_comms.TOOLS

AGENCY_TOOL_NAMES = {t["name"] for t in agency_mcp.TOOLS}
X_RESEARCH_TOOL_NAMES = cortex_x_research_ext.TOOL_NAMES
COMMS_TOOL_NAMES = cortex_comms.TOOL_NAMES


def _json_result(payload: Any, structured: bool = False) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}]
    }
    if structured and isinstance(payload, dict):
        out["structuredContent"] = payload
    return out


def _checked_date(conn: sqlite3.Connection, field: str, raw: Any) -> Optional[str]:
    """Refuse a date SQLite cannot read: such a memory would be treated as expired and never recalled."""
    val = str(raw or "").strip()
    if not val:
        return None
    if conn.execute("SELECT date(?)", (val,)).fetchone()[0] is None:
        raise ValueError(f"{field} must be a date like 2026-12-31, got {val!r}")
    return val


def handle_tool(
    name: str,
    args: Dict[str, Any],
    cortex_dir: Path,
    conn: sqlite3.Connection,
    default_workspace: str = "",
) -> Dict[str, Any]:
    if name == "cortex_recall":
        ws = str(args.get("workspace") or "").strip() or default_workspace
        q_str = str(args.get("query") or "")
        res = cortex_engine.unified_recall(
            conn,
            q_str,
            limit_memories=int(args.get("limit_memories", 8)),
            limit_artifacts=int(args.get("limit_artifacts", 5)),
            limit_edges=int(args.get("limit_edges", 8)),
            limit_transcripts=int(args.get("limit_transcripts", 4)),
            workspace_hint=ws,
            record_recall=True,
        )
        if bool(args.get("include_comms", True)) and q_str.strip():
            try:
                res["comms"] = cortex_comms.recall_comms(
                    cortex_dir,
                    q_str,
                    limit_per_channel=int(args.get("limit_comms", 5)),
                )
            except Exception as exc:
                res["comms"] = {
                    "query": q_str.strip(),
                    "messages": [],
                    "fastmail": [],
                    "gmail": [],
                    "total_hits": 0,
                    "error": cortex_engine.redact_secrets(str(exc)),
                }
        return _json_result(res, structured=True)

    if name == "memory_store":
        title = cortex_engine.redact_secrets(str(args["title"]).strip())
        content = cortex_engine.redact_secrets(str(args["content"]).strip())
        if not title or not content:
            raise ValueError("title and content must be non-empty")
        cat = str(args.get("category", "fact")).strip().lower()
        if cat not in cortex_engine.VALID_CATEGORIES:
            raise ValueError(f"Invalid category: {cat}")
        tags = cortex_engine.redact_secrets(str(args.get("tags", "")).strip())
        imp = max(1, min(5, int(args.get("importance", 3))))
        pinned = 1 if args.get("pinned") else 0
        tier = str(args.get("memory_tier") or "").strip().lower()
        if tier and tier not in cortex_engine.VALID_TIERS:
            raise ValueError(f"Invalid memory_tier: {tier}")
        if not tier:
            tier = cortex_engine.infer_memory_tier(cat, title, content, pinned, imp)
        sup_raw = args.get("supersedes_id")
        sup = int(sup_raw) if sup_raw is not None else None
        ws = (
            str(args.get("workspace_hint") or "").strip()
            or default_workspace
            or cortex_engine.infer_workspace_hint(title, content, tags)
        )
        now_s = cortex_engine.utc_now_str()
        u = cortex_engine.stable_memory_uuid(title, now_s)

        cur = conn.execute(
            """INSERT INTO memories
               (uuid, category, memory_tier, title, content, tags, importance, pinned,
                valid_from, valid_until, workspace_hint, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                u, cat, tier, title, content, tags, imp, pinned,
                _checked_date(conn, "valid_from", args.get("valid_from")),
                _checked_date(conn, "valid_until", args.get("valid_until")), ws, now_s, now_s,
            ),
        )
        new_id = int(cur.lastrowid)
        if sup:
            conn.execute(
                "UPDATE memories SET superseded_by = ?, updated_at = datetime('now') WHERE id = ?",
                (new_id, sup),
            )
        cortex_engine.upsert_memory_sketch(conn, new_id, title, content, tags)
        conn.commit()
        trigger_background_sync(cortex_dir)
        return _json_result({"stored_id": new_id, "uuid": u, "memory_tier": tier, "superseded": sup})

    if name == "memory_search":
        q_str = str(args.get("query") or "")
        ws_hint = str(args.get("workspace") or "").strip() or (default_workspace if q_str.strip() else "")
        rows = cortex_engine.hybrid_memory_search(
            conn,
            query=q_str,
            category=str(args.get("category") or ""),
            tier=str(args.get("tier") or ""),
            limit=int(args.get("limit", 10)),
            include_superseded=bool(args.get("include_superseded", False)),
            record_recall=bool(q_str.strip()),
            workspace_hint=ws_hint,
        )
        return _json_result(rows)

    if name == "artifact_search":
        q = str(args.get("query") or "").strip()
        host = str(args.get("host") or "").strip()
        dtype = str(args.get("doc_type") or "").strip()
        limit = int(args.get("limit", 20))
        rows: List[Dict[str, Any]] = []
        if q:
            for fts_q in cortex_engine.build_smart_fts_queries(q):
                sql = """
                    SELECT a.*, bm25(artifacts_fts) AS rank
                    FROM artifacts_fts
                    JOIN artifacts a ON a.id = artifacts_fts.rowid
                    WHERE artifacts_fts MATCH ?
                """
                params: List[Any] = [fts_q]
                if host:
                    sql += " AND lower(a.host) = lower(?)"
                    params.append(host)
                if dtype:
                    sql += " AND lower(a.doc_type) = lower(?)"
                    params.append(dtype)
                sql += " ORDER BY rank LIMIT ?"
                params.append(limit)
                try:
                    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
                    if rows:
                        break
                except sqlite3.OperationalError:
                    continue
        else:
            sql = "SELECT * FROM artifacts WHERE 1=1"
            params = []
            if host:
                sql += " AND lower(host) = lower(?)"
                params.append(host)
            if dtype:
                sql += " AND lower(doc_type) = lower(?)"
                params.append(dtype)
            sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
            params.append(limit)
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return _json_result(rows)

    if name == "artifact_read":
        aid = int(args["artifact_id"])
        from_line = max(1, int(args.get("from_line", 1)))
        lines = max(1, min(500, int(args.get("lines", 120))))
        max_chars = max(256, min(32000, int(args.get("max_chars", 12000))))
        res = cortex_engine.read_artifact_content(
            conn,
            aid,
            max_chars=max_chars,
            cortex_dir=cortex_dir,
            from_line=from_line,
            lines=lines,
        )
        return _json_result(res, structured=True)

    if name == "artifact_upsert":
        fp_str = str(args["file_path"]).strip()
        host = cortex_artifacts.sanitize_host_segment(str(args.get("host") or cortex_artifacts.detect_host()))
        p = Path(os.path.expanduser(fp_str))
        if p.exists() and p.is_file():
            if p.suffix.lower() not in cortex_engine.ALLOWED_ARTIFACT_EXTS:
                raise ValueError("artifact_upsert only indexes Markdown (.md/.markdown) files")
            meta = cortex_artifacts.parse_markdown_metadata(
                p,
                host=host,
                conversation_id=str(args.get("conversation_id", "")),
                source=str(args.get("source", "brain")),
            )
            for k in ("title", "doc_type", "summary", "tags"):
                if args.get(k):
                    meta[k] = args[k]
            meta["mirror_path"] = cortex_artifacts.unique_mirror_path(conn, host, meta["file_path"], meta["mirror_path"])
            if meta.get("mirror_path"):
                dest = cortex_artifacts.safe_mirror_target(cortex_artifacts.DEFAULT_MIRROR_DIR, meta["mirror_path"])
                try:
                    raw_md = cortex_engine.redact_secrets(p.read_text(encoding="utf-8", errors="replace"))
                    cortex_artifacts.write_utf8_lf(dest, raw_md)
                    st = p.stat()
                    os.utime(dest, (st.st_atime, st.st_mtime))
                except Exception:
                    pass
        else:
            now_s = cortex_engine.utc_now_str()
            meta = {
                "host": host,
                "file_path": fp_str,
                "filename": os.path.basename(fp_str.replace("\\", "/")),
                "conversation_id": str(args.get("conversation_id", "")),
                "title": str(args.get("title") or os.path.basename(fp_str)),
                "doc_type": str(args.get("doc_type") or "report"),
                "headings": "",
                "summary": str(args.get("summary", "")),
                "tags": str(args.get("tags", "")),
                "mirror_path": "",
                "size_bytes": 0,
                "sha256": "",
                "source": str(args.get("source", "workspace")),
                "created_at": now_s,
                "updated_at": now_s,
            }
        status = cortex_artifacts.upsert_artifact_row(conn, meta)
        edge_info = None
        if args.get("link_entity"):
            subj = str(args["link_entity"]).strip()
            pred = str(args.get("link_predicate") or "documented_in").strip()
            obj = meta["title"]
            notes = f"[{host}] {meta['file_path']}" + (f" (mirror: {meta['mirror_path']})" if meta.get("mirror_path") else "")
            conn.execute(
                "INSERT INTO entities(name, entity_type) VALUES(?, 'entity') ON CONFLICT(name) DO UPDATE SET updated_at=datetime('now')",
                (subj,),
            )
            conn.execute(
                "INSERT INTO entities(name, entity_type, summary) VALUES(?, 'report', ?) ON CONFLICT(name) DO UPDATE SET summary=excluded.summary, updated_at=datetime('now')",
                (obj, meta.get("summary", "")[:240]),
            )
            conn.execute(
                """INSERT INTO relations(subject, predicate, object, notes)
                   VALUES(?, ?, ?, ?)
                   ON CONFLICT(subject, predicate, object) DO UPDATE SET notes=excluded.notes""",
                (subj, pred, obj, notes),
            )
            edge_info = f"{subj} -[{pred}]-> {obj}"
        conn.commit()
        trigger_background_sync(cortex_dir)
        return _json_result({"status": status, "artifact": meta["title"], "host": host, "edge": edge_info})

    if name == "artifact_scan":
        mirror = bool(args.get("mirror", True))
        sync_peers = bool(args.get("sync_peers", False))
        if sync_peers:
            res = cortex_artifacts.sync_mirrors_with_peers(cortex_dir=cortex_dir)
        else:
            res = cortex_artifacts.scan_local_brain(
                cortex_dir=cortex_dir,
                mirror_dir=cortex_artifacts.DEFAULT_MIRROR_DIR if mirror else None,
            )
            res.pop("manifest", None)
            trigger_background_sync(cortex_dir)
        return _json_result(res)

    if name == "transcript_search":
        if conn.execute("SELECT COUNT(*) FROM transcripts_index").fetchone()[0] == 0:
            cortex_engine.index_local_transcripts(conn)
        res = cortex_engine.search_transcripts_fts(conn, str(args.get("query") or ""), limit=int(args.get("limit", 12)))
        for item in res["items"]:
            item["link"] = f"conversation://{item['conversation_id']}"
        return _json_result(res, structured=True)

    if name == "kg_upsert_relation":
        s, p, o = str(args["subject"]).strip(), str(args["predicate"]).strip(), str(args["object"]).strip()
        if not (s and p and o):
            raise ValueError("subject, predicate, and object must be non-empty")
        weight = max(0.05, min(100.0, float(args.get("weight", 1.0))))
        stype = cortex_engine.canonical_entity_type(str(args.get("subject_type", "entity")))
        otype = cortex_engine.canonical_entity_type(str(args.get("object_type", "entity")))
        conn.execute(
            "INSERT INTO entities(name, entity_type) VALUES(?, ?) "
            "ON CONFLICT(name) DO UPDATE SET entity_type=CASE WHEN entities.entity_type IN ('entity','concept') THEN excluded.entity_type ELSE entities.entity_type END, updated_at=datetime('now')",
            (s, stype),
        )
        conn.execute(
            "INSERT INTO entities(name, entity_type) VALUES(?, ?) "
            "ON CONFLICT(name) DO UPDATE SET entity_type=CASE WHEN entities.entity_type IN ('entity','concept') THEN excluded.entity_type ELSE entities.entity_type END, updated_at=datetime('now')",
            (o, otype),
        )
        conn.execute(
            """INSERT INTO relations(subject, predicate, object, notes, valid_from, valid_until, weight)
               VALUES(?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(subject, predicate, object) DO UPDATE SET
                   notes=CASE WHEN excluded.notes != '' THEN excluded.notes ELSE relations.notes END,
                   valid_from=CASE
                       WHEN excluded.valid_from IS NOT NULL THEN excluded.valid_from
                       -- Re-opening a retired link: date it now, so sync can tell it from a stale open copy.
                       WHEN COALESCE(relations.valid_until, '') != '' AND excluded.valid_until IS NULL THEN datetime('now')
                       ELSE relations.valid_from END,
                   valid_until=excluded.valid_until,
                   weight=excluded.weight""",
            (
                s,
                p,
                o,
                cortex_engine.redact_secrets(str(args.get("notes", ""))),
                _checked_date(conn, "valid_from", args.get("valid_from")),
                _checked_date(conn, "valid_until", args.get("valid_until")),
                weight,
            ),
        )
        conn.commit()
        trigger_background_sync(cortex_dir)
        return _json_result({"edge": f"{s} -[{p}]-> {o}"})

    if name == "kg_query_entity":
        raw_ent = str(args["entity"]).strip()
        ent = f"%{raw_ent}%"
        inc_hist = bool(args.get("include_historical", False))
        sql = "SELECT * FROM relations WHERE (subject LIKE ? OR object LIKE ?)"
        if not inc_hist:
            sql += " AND (valid_until IS NULL OR valid_until = '')"
        sql += " ORDER BY id DESC LIMIT 80"
        edges = [dict(r) for r in conn.execute(sql, (ent, ent)).fetchall()]
        ranks, ppr_edges = cortex_engine.graph_ppr(conn, cortex_engine.extract_terms(raw_ent), include_historical=inc_hist)
        return _json_result(
            {
                "entity": raw_ent,
                "direct_edges": edges,
                "ppr_neighbors": [{"name": k, "ppr": round(v, 4)} for k, v in sorted(ranks.items(), key=lambda x: x[1], reverse=True)[:12]],
                "ppr_edges": ppr_edges[:12],
            },
            structured=True,
        )

    if name == "intent_manage":
        act = str(args["action"])
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
        if act == "create":
            it_title = cortex_engine.redact_secrets(str(args.get("title", "Untitled Intent")))
            it_dir = cortex_engine.redact_secrets(str(args.get("directive", "")))
            cur = conn.execute(
                "INSERT INTO standing_intents(title, directive, cadence_hint, priority, status, updated_at) VALUES(?, ?, ?, ?, 'active', ?)",
                (
                    it_title,
                    it_dir,
                    str(args.get("cadence_hint", "continuous")),
                    int(args.get("priority", 3)),
                    now,
                ),
            )
            nid = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO intent_events(intent_id, event_type, summary, status) VALUES(?, 'created', ?, 'active')",
                (nid, f"Created Standing Intent: {it_title}"),
            )
            conn.commit()
            trigger_background_sync(cortex_dir)
            return _json_result({"created_intent_id": nid})
        if act == "update_status":
            iid = int(args["intent_id"])
            st = str(args.get("status", "active"))
            conn.execute(
                "UPDATE standing_intents SET status = ?, updated_at = ?, last_checked_at = ? WHERE id = ?",
                (st, now, now, iid),
            )
            conn.execute(
                "INSERT INTO intent_events(intent_id, event_type, summary, status) VALUES(?, 'status', ?, ?)",
                (iid, f"Status updated to {st}", st),
            )
            conn.commit()
            trigger_background_sync(cortex_dir)
        elif act == "touch_checked":
            iid = int(args["intent_id"])
            conn.execute(
                "UPDATE standing_intents SET last_checked_at = ?, updated_at = ? WHERE id = ?",
                (now, now, iid),
            )
            conn.commit()
            trigger_background_sync(cortex_dir)
        elif act == "log_event":
            iid = int(args["intent_id"])
            summ = cortex_engine.redact_secrets(str(args.get("summary") or "").strip())
            if summ:
                conn.execute(
                    "INSERT INTO intent_events(intent_id, event_type, summary, status) VALUES(?, ?, ?, ?)",
                    (iid, str(args.get("event_type") or "checkin"), summ, str(args.get("status") or "logged")),
                )
                conn.execute(
                    "UPDATE standing_intents SET last_checked_at = ?, updated_at = ? WHERE id = ?",
                    (now, now, iid),
                )
                conn.commit()
                trigger_background_sync(cortex_dir)
        rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM standing_intents ORDER BY status ASC, priority DESC, id ASC").fetchall()
        ]
        return _json_result(rows)

    if name == "profile_doc":
        doc_name = str(args["doc_name"])
        if doc_name not in {"SOUL.md", "USER.md"}:
            raise ValueError("Invalid doc_name")
        target = cortex_dir / doc_name
        act = str(args["action"])
        live_settings = cortex_runtime.load_settings(cortex_dir)
        cap_key = "inject_soul_chars" if doc_name == "SOUL.md" else "inject_user_chars"
        floor_key = "min_soul_chars" if doc_name == "SOUL.md" else "min_user_chars"
        doc_cap = max(200, int(live_settings.get(cap_key, 1800 if doc_name == "SOUL.md" else 2500)))
        doc_floor = max(120, int(live_settings.get(floor_key, 600 if doc_name == "SOUL.md" else 800)))

        if act == "read":
            txt = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
            norm_len = len(cortex_runtime.canonical_lf_text(txt).strip())
            pct_full = round((norm_len / max(1, doc_cap)) * 100.0, 1)
            etag = cortex_runtime.compute_etag(txt)
            return {
                "content": [{"type": "text", "text": txt}],
                "structuredContent": {
                    "ok": True,
                    "doc_name": doc_name,
                    "content": txt,
                    "etag": etag,
                    "chars": norm_len,
                    "cap": doc_cap,
                    "min_floor": doc_floor,
                    "pct_full": pct_full,
                    "near_cap": pct_full >= 90.0 and norm_len <= doc_cap,
                    "will_trim": norm_len > doc_cap,
                },
            }

        if act not in ("write", "append"):
            raise ValueError(f"Unknown profile_doc action: {act}")

        if_match = str(args.get("if_match") or "").strip()
        allow_shrink = bool(args.get("allow_shrink", False))
        with cortex_runtime.file_lock(cortex_dir / f".{doc_name}.lock", wait_sec=10.0) as locked:
            if not locked:
                err_payload = {
                    "ok": False,
                    "error_code": "LOCK_TIMEOUT",
                    "error": f"Could not acquire lock for {doc_name}",
                    "doc_name": doc_name,
                }
                return _json_result(err_payload, structured=True)

            existing = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
            cur_norm = cortex_runtime.canonical_lf_text(existing)
            cur_len = len(cur_norm.strip())
            cur_etag = cortex_runtime.compute_etag(cur_norm)

            if if_match and if_match != cur_etag:
                err_payload = {
                    "ok": False,
                    "error_code": "ETAG_MISMATCH",
                    "error": f"Concurrent edit conflict on {doc_name}: expected etag {if_match}, found {cur_etag}.",
                    "doc_name": doc_name,
                    "expected_etag": if_match,
                    "current_etag": cur_etag,
                    "current_content": cur_norm,
                    "current_chars": cur_len,
                    "cap": doc_cap,
                    "pct_full": round((cur_len / max(1, doc_cap)) * 100.0, 1),
                }
                return _json_result(err_payload, structured=True)

            if act == "write":
                new_txt = cortex_artifacts.canonical_lf_text(cortex_engine.redact_secrets(str(args.get("content", ""))))
            else:
                addition = cortex_artifacts.canonical_lf_text(
                    cortex_engine.redact_secrets(str(args.get("content", "")))
                ).lstrip("\n")
                new_txt = (cur_norm.rstrip("\n") + "\n" + addition) if existing.strip() else addition
                if new_txt and not new_txt.endswith("\n"):
                    new_txt += "\n"

            new_len = len(new_txt.strip())
            # Shrink guard with over-cap consolidation allowance:
            # Allow shrinking an already over-cap doc down toward cap as long as it stays >= min_floor!
            over_cap_consolidation = cur_len > doc_cap and new_len >= doc_floor
            if (
                not allow_shrink
                and not over_cap_consolidation
                and cur_len >= doc_floor
                and (new_len < doc_floor or new_len < int(cur_len * 0.50))
            ):
                err_payload = {
                    "ok": False,
                    "error_code": "SHRINK_GUARD_BLOCKED",
                    "error": (
                        f"Blocked catastrophic shrink on {doc_name} ({cur_len} -> {new_len} chars; "
                        f"min_floor={doc_floor}). Pass allow_shrink=true to override."
                    ),
                    "doc_name": doc_name,
                    "current_chars": cur_len,
                    "incoming_chars": new_len,
                    "min_floor": doc_floor,
                    "current_etag": cur_etag,
                }
                return _json_result(err_payload, structured=True)

            bak_written = False
            if target.exists() and cur_norm != new_txt:
                cortex_runtime.write_rotating_bak(cortex_dir, doc_name, cur_norm)
                bak_written = True
            cortex_artifacts.write_utf8_lf(target, new_txt)
            new_etag = cortex_runtime.compute_etag(new_txt)

        trigger_background_sync(cortex_dir)
        pct_full = round((new_len / max(1, doc_cap)) * 100.0, 1)
        return {
            "content": [
                {
                    "type": "text",
                    "text": f"Updated {target} ({new_len}/{doc_cap} chars, {pct_full}% full, etag={new_etag[:12]}...)",
                }
            ],
            "structuredContent": {
                "ok": True,
                "doc_name": doc_name,
                "etag": new_etag,
                "chars": new_len,
                "cap": doc_cap,
                "min_floor": doc_floor,
                "pct_full": pct_full,
                "near_cap": pct_full >= 90.0 and new_len <= doc_cap,
                "will_trim": new_len > doc_cap,
                "bak_written": bak_written,
            },
        }

    if name == "cortex_dream":
        res = cortex_dream.run_dream(
            cortex_dir=cortex_dir,
            export_vault=bool(args.get("export_vault", True)),
            demote_stale_pins=bool(args.get("demote_stale_pins", False)),
            sync_peers=bool(args.get("sync_peers", False)),
        )
        return _json_result(res, structured=True)

    if name == "cortex_sync":
        import cortex_sync
        res = cortex_sync.sync_with_peers(target_peer=args.get("peer"), cortex_dir=cortex_dir, timeout=15.0)
        return _json_result(res, structured=True)

    if name == "open_cortex_hub":
        snap = build_bootstrap_snapshot(cortex_dir, conn)
        if args.get("tab"):
            snap["initial_tab"] = str(args["tab"])
        if args.get("focus"):
            snap["initial_focus"] = str(args["focus"])
        c = snap["stats"]["counts"]
        xr = snap.get("x_research") or {}
        xr_bit = f", {xr['total']} X Research items ({xr.get('triaged', 0)} triaged)" if xr.get("available") else ""
        summary = (
            f"Cortex opened: {c['memories_active']} active memories ({c['memories_core']} core), "
            f"{c['entities']} KG entities / {c['relations_active']} edges, {c['artifacts']} reports, "
            f"{c['transcripts_indexed']} indexed transcripts, {c['intents_active']} active Dots, {c['routines']} routines{xr_bit}."
        )
        return {
            "content": [{"type": "text", "text": summary}],
            "structuredContent": snap,
        }

    # ---------------- APP-ONLY UI TOOL HANDLERS ----------------
    if name == "cortex_ui_memories":
        mids = args.get("memory_ids")
        if isinstance(mids, list) and mids:
            clean_ids = [int(x) for x in mids[:6] if x is not None]
            fetched = []
            for cid in clean_ids:
                r = conn.execute("SELECT * FROM memories WHERE id = ?", (cid,)).fetchone()
                if r:
                    fetched.append(dict(r))
            return _json_result({"ok": True, "memories": fetched}, structured=True)

        mid = args.get("memory_id")
        if mid:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (int(mid),)).fetchone()
            if not row:
                return _json_result({"ok": False, "error": "Memory not found"}, structured=True)
            m = dict(row)
            sup_by = None
            if m.get("superseded_by") and int(m["superseded_by"]) > 0:
                sr = conn.execute("SELECT id, title, updated_at FROM memories WHERE id = ?", (int(m["superseded_by"]),)).fetchone()
                sup_by = dict(sr) if sr else None
            supersedes = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, title, updated_at FROM memories WHERE superseded_by = ? AND content NOT LIKE '[superseded:%' ORDER BY id DESC LIMIT 10",
                    (int(mid),),
                ).fetchall()
            ]
            return _json_result({"ok": True, "memory": m, "superseded_by_ref": sup_by, "supersedes_refs": supersedes}, structured=True)

        q = str(args.get("query") or "").strip()
        cat = str(args.get("category") or "").strip()
        tier = str(args.get("tier") or "").strip()
        ws_filter = str(args.get("workspace") or "").strip()
        sort_mode = str(args.get("sort") or "default").strip().lower()
        pinned_only = bool(args.get("pinned_only", False))
        inc_sup = bool(args.get("include_superseded", False))
        limit = max(1, min(120, int(args.get("limit", 60))))
        offset = max(0, int(args.get("offset", 0)))

        total_active = conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL").fetchone()[0]
        total_all = conn.execute("SELECT COUNT(*) FROM memories WHERE content NOT LIKE '[superseded:%'").fetchone()[0]
        workspaces = [
            {"name": r["ws"], "count": int(r["cnt"])}
            for r in conn.execute(
                "SELECT workspace_hint AS ws, COUNT(*) AS cnt FROM memories "
                "WHERE superseded_by IS NULL AND workspace_hint IS NOT NULL AND trim(workspace_hint) != '' "
                "GROUP BY workspace_hint ORDER BY cnt DESC, workspace_hint ASC LIMIT 40"
            ).fetchall()
        ]

        if q:
            all_hits = cortex_engine.hybrid_memory_search(
                conn, q, category=cat, tier=tier, limit=250, include_superseded=inc_sup
            )
            if ws_filter:
                all_hits = [m for m in all_hits if str(m.get("workspace_hint") or "").lower() == ws_filter.lower()]
            if pinned_only:
                all_hits = [m for m in all_hits if int(m.get("pinned") or 0) == 1]
            all_hits = [m for m in all_hits if not str(m.get("content") or "").startswith("[superseded:")]
            if sort_mode == "updated":
                all_hits.sort(key=lambda m: (str(m.get("updated_at") or ""), int(m.get("id") or 0)), reverse=True)
            elif sort_mode == "recalled":
                all_hits.sort(key=lambda m: (int(m.get("recall_count") or 0), int(m.get("importance") or 0)), reverse=True)
            elif sort_mode == "importance":
                all_hits.sort(key=lambda m: (int(m.get("importance") or 0), int(m.get("pinned") or 0)), reverse=True)
            matched = len(all_hits)
            page = all_hits[offset : offset + limit]
        else:
            where = ["content NOT LIKE '[superseded:%'"]
            params: List[Any] = []
            if not inc_sup:
                where.append("superseded_by IS NULL")
            if cat:
                where.append("category = ?")
                params.append(cat)
            if tier:
                where.append("memory_tier = ?")
                params.append(tier)
            if ws_filter:
                where.append("lower(workspace_hint) = lower(?)")
                params.append(ws_filter)
            if pinned_only:
                where.append("pinned = 1")
            wsql = " AND ".join(where)
            matched = conn.execute(f"SELECT COUNT(*) FROM memories WHERE {wsql}", params).fetchone()[0]
            order_by = {
                "updated": "updated_at DESC, id DESC",
                "recalled": "recall_count DESC, importance DESC, updated_at DESC, id DESC",
                "importance": "importance DESC, pinned DESC, updated_at DESC, id DESC",
            }.get(
                sort_mode,
                "CASE memory_tier WHEN 'core' THEN 0 WHEN 'project' THEN 1 WHEN 'working' THEN 2 ELSE 3 END, "
                "pinned DESC, importance DESC, updated_at DESC, id DESC",
            )
            sql = f"SELECT * FROM memories WHERE {wsql} ORDER BY {order_by} LIMIT ? OFFSET ?"
            page = [dict(r) for r in conn.execute(sql, params + [limit, offset]).fetchall()]

        return _json_result(
            {
                "total_active": total_active,
                "total_all": total_all,
                "matched": matched,
                "workspaces": workspaces,
                "offset": offset,
                "limit": limit,
                "items": page,
            },
            structured=True,
        )

    if name == "cortex_ui_memory_mutate":
        act = str(args["action"])
        mid = int(args["memory_id"])
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
        if not row:
            return _json_result({"ok": False, "error": f"Memory #{mid} not found"}, structured=True)
        now_s = cortex_engine.utc_now_str()
        if act == "toggle_pin":
            new_pin = 0 if int(row["pinned"] or 0) else 1
            conn.execute("UPDATE memories SET pinned = ?, updated_at = ? WHERE id = ?", (new_pin, now_s, mid))
        elif act == "set_tier":
            nt = str(args.get("memory_tier") or "project").strip().lower()
            if nt in cortex_engine.VALID_TIERS:
                conn.execute("UPDATE memories SET memory_tier = ?, updated_at = ? WHERE id = ?", (nt, now_s, mid))
        elif act == "archive":
            conn.execute("UPDATE memories SET superseded_by = -1, pinned = 0, updated_at = ? WHERE id = ?", (now_s, mid))
        elif act == "restore":
            if str(row["content"] or "").startswith("[superseded:"):
                return _json_result({"ok": False, "error": "Cannot restore sync tombstone placeholder"}, structured=True)
            conn.execute("UPDATE memories SET superseded_by = NULL, updated_at = ? WHERE id = ?", (now_s, mid))
        elif act == "update":
            ntitle = cortex_engine.redact_secrets(str(args.get("title") or row["title"]).strip())
            ncont = cortex_engine.redact_secrets(str(args.get("content") if args.get("content") is not None else row["content"]).strip())
            ncat = str(args.get("category") or row["category"]).strip().lower()
            ntier = str(args.get("memory_tier") or row["memory_tier"] or "project").strip().lower()
            if ncat not in cortex_engine.VALID_CATEGORIES:
                raise ValueError(f"Invalid category: {ncat}")
            if ntier not in cortex_engine.VALID_TIERS:
                raise ValueError(f"Invalid memory_tier: {ntier}")
            ntags = cortex_engine.redact_secrets(str(args.get("tags") if args.get("tags") is not None else row["tags"]).strip())
            nimp = max(1, min(5, int(args.get("importance") or row["importance"] or 3)))
            npin = int(bool(args["pinned"])) if "pinned" in args else int(row["pinned"] or 0)
            nvu = _checked_date(conn, "valid_until", args.get("valid_until")) if "valid_until" in args else row["valid_until"]
            nws = str(args.get("workspace_hint") if args.get("workspace_hint") is not None else (row["workspace_hint"] or "")).strip()
            conn.execute(
                """UPDATE memories
                   SET title=?, content=?, category=?, memory_tier=?, tags=?, importance=?, pinned=?,
                       valid_until=?, workspace_hint=?, updated_at=?
                   WHERE id=?""",
                (ntitle, ncont, ncat, ntier, ntags, nimp, npin, nvu or None, nws, now_s, mid),
            )
            cortex_engine.upsert_memory_sketch(conn, mid, ntitle, ncont, ntags)
            if cortex_engine.norm_key(ntitle) != cortex_engine.norm_key(row["title"]):
                # Peers know this memory by its old title: retire that title, or the next sync brings the old copy back.
                conn.execute(
                    """INSERT INTO memories(uuid, category, title, content, importance, superseded_by, created_at, updated_at)
                       VALUES(?, ?, ?, ?, 1, ?, ?, ?)""",
                    (
                        cortex_engine.stable_memory_uuid(row["title"], now_s), row["category"], row["title"],
                        row["content"], mid, row["created_at"], now_s,
                    ),
                )
        elif act == "supersede":
            ntitle = cortex_engine.redact_secrets(str(args.get("title") or row["title"]).strip())
            ncont = cortex_engine.redact_secrets(str(args.get("content") or "").strip())
            if not ncont:
                return _json_result({"ok": False, "error": "Replacement content required"}, structured=True)
            ncat = str(args.get("category") or row["category"]).strip().lower()
            ntier = str(args.get("memory_tier") or row["memory_tier"] or "project").strip().lower()
            if ncat not in cortex_engine.VALID_CATEGORIES:
                raise ValueError(f"Invalid category: {ncat}")
            if ntier not in cortex_engine.VALID_TIERS:
                raise ValueError(f"Invalid memory_tier: {ntier}")
            ntags = cortex_engine.redact_secrets(str(args.get("tags") if args.get("tags") is not None else row["tags"]).strip())
            nimp = max(1, min(5, int(args.get("importance") or row["importance"] or 3)))
            npin = int(bool(args["pinned"])) if "pinned" in args else int(row["pinned"] or 0)
            nws = cortex_engine.redact_secrets(
                str(args.get("workspace_hint") if args.get("workspace_hint") is not None else (row["workspace_hint"] or "")).strip()
            )
            nvu = _checked_date(conn, "valid_until", args.get("valid_until")) if "valid_until" in args else row["valid_until"]
            u = cortex_engine.stable_memory_uuid(ntitle, now_s)
            cur = conn.execute(
                """INSERT INTO memories(uuid, category, memory_tier, title, content, tags, importance, pinned, valid_until, workspace_hint, created_at, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (u, ncat, ntier, ntitle, ncont, ntags, nimp, npin, nvu, nws, now_s, now_s),
            )
            new_id = int(cur.lastrowid)
            conn.execute("UPDATE memories SET superseded_by = ?, pinned = 0, updated_at = ? WHERE id = ?", (new_id, now_s, mid))
            cortex_engine.upsert_memory_sketch(conn, new_id, ntitle, ncont, ntags)
            conn.commit()
            trigger_background_sync(cortex_dir)
            return _json_result({"ok": True, "action": act, "old_id": mid, "new_id": new_id}, structured=True)

        conn.commit()
        trigger_background_sync(cortex_dir)
        updated = dict(conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone())
        return _json_result({"ok": True, "action": act, "memory": updated}, structured=True)

    if name == "cortex_ui_graph":
        res = cortex_engine.get_graph_payload(
            conn,
            include_historical=bool(args.get("include_historical", False)),
            collapse_reports=bool(args.get("collapse_reports", False)),
            entity_type=str(args.get("entity_type") or ""),
            predicate=str(args.get("predicate") or ""),
            focus_entity=str(args.get("focus_entity") or ""),
            hops=int(args.get("hops", 2)),
            min_degree=int(args.get("min_degree", 0)),
        )
        return _json_result(res, structured=True)

    if name == "cortex_ui_entity_dossier":
        act = str(args.get("action") or "get")
        ent = str(args["entity"]).strip()
        if not ent:
            raise ValueError("entity name must be non-empty")
        if act == "update_entity":
            et = cortex_engine.canonical_entity_type(str(args.get("entity_type") or "entity"))
            sm = cortex_engine.redact_secrets(str(args.get("summary") or "").strip())
            al = cortex_engine.redact_secrets(str(args.get("aliases") or "").strip())
            conn.execute(
                """INSERT INTO entities(name, entity_type, summary, aliases, updated_at)
                   VALUES(?, ?, ?, ?, datetime('now'))
                   ON CONFLICT(name) DO UPDATE SET entity_type=excluded.entity_type, summary=excluded.summary, aliases=excluded.aliases, updated_at=datetime('now')""",
                (ent, et, sm, al),
            )
            conn.commit()
            trigger_background_sync(cortex_dir)
        elif act in ("invalidate_edge", "delete_edge") and args.get("edge_id"):
            # Always bi-temporally invalidate instead of hard-deleting so CRDT sync never resurrects it
            conn.execute(
                "UPDATE relations SET valid_until = datetime('now') WHERE id = ?",
                (int(args["edge_id"]),),
            )
            conn.commit()
            trigger_background_sync(cortex_dir)
        dossier = cortex_engine.get_entity_dossier(conn, ent)
        return _json_result(dossier, structured=True)

    if name == "cortex_ui_reports":
        q = str(args.get("query") or "").strip()
        host = str(args.get("host") or "").strip()
        dtype = str(args.get("doc_type") or "").strip()
        limit = max(1, min(120, int(args.get("limit", 60))))
        offset = max(0, int(args.get("offset", 0)))
        total = conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
        hosts = [r[0] for r in conn.execute("SELECT DISTINCT host FROM artifacts ORDER BY host").fetchall()]
        dtypes = [r[0] for r in conn.execute("SELECT DISTINCT doc_type FROM artifacts ORDER BY doc_type").fetchall()]

        items: List[Dict[str, Any]] = []
        matched = 0
        if q:
            for fts_q in cortex_engine.build_smart_fts_queries(q):
                where = ["artifacts_fts MATCH ?"]
                params: List[Any] = [fts_q]
                if host:
                    where.append("lower(a.host) = lower(?)")
                    params.append(host)
                if dtype:
                    where.append("lower(a.doc_type) = lower(?)")
                    params.append(dtype)
                wsql = " AND ".join(where)
                try:
                    matched = conn.execute(
                        f"SELECT COUNT(*) FROM artifacts_fts JOIN artifacts a ON a.id = artifacts_fts.rowid WHERE {wsql}",
                        params,
                    ).fetchone()[0]
                    if matched == 0:
                        continue
                    items = [
                        dict(r)
                        for r in conn.execute(
                            f"SELECT a.*, bm25(artifacts_fts) AS rank FROM artifacts_fts JOIN artifacts a ON a.id = artifacts_fts.rowid WHERE {wsql} ORDER BY rank LIMIT ? OFFSET ?",
                            params + [limit, offset],
                        ).fetchall()
                    ]
                    break
                except sqlite3.OperationalError:
                    continue
        else:
            where = ["1=1"]
            params = []
            if host:
                where.append("lower(host) = lower(?)")
                params.append(host)
            if dtype:
                where.append("lower(doc_type) = lower(?)")
                params.append(dtype)
            wsql = " AND ".join(where)
            matched = conn.execute(f"SELECT COUNT(*) FROM artifacts WHERE {wsql}", params).fetchone()[0]
            items = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM artifacts WHERE {wsql} ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                    params + [limit, offset],
                ).fetchall()
            ]
        return _json_result(
            {"total": total, "matched": matched, "hosts": hosts, "doc_types": dtypes, "offset": offset, "limit": limit, "items": items},
            structured=True,
        )

    if name == "cortex_ui_read_artifact":
        res = cortex_engine.read_artifact_content(conn, int(args["artifact_id"]), cortex_dir=cortex_dir)
        return _json_result(res, structured=True)

    if name == "cortex_ui_transcripts":
        if bool(args.get("reindex")) or conn.execute("SELECT COUNT(*) FROM transcripts_index").fetchone()[0] == 0:
            cortex_engine.index_local_transcripts(conn)
        res = cortex_engine.search_transcripts_fts(
            conn,
            str(args.get("query") or ""),
            limit=max(1, min(80, int(args.get("limit", 40)))),
            offset=max(0, int(args.get("offset", 0))),
        )
        return _json_result(res, structured=True)

    if name == "cortex_ui_omnibox":
        q = str(args.get("query") or "").strip()
        rec = cortex_engine.unified_recall(
            conn, q, limit_memories=6, limit_artifacts=5, limit_edges=6, limit_transcripts=4
        )
        intents = [
            dict(r)
            for r in conn.execute(
                "SELECT id, title, status, priority FROM standing_intents WHERE lower(title) LIKE ? OR lower(directive) LIKE ? LIMIT 5",
                (f"%{q.lower()}%", f"%{q.lower()}%"),
            ).fetchall()
        ] if q else []
        rec["intents"] = intents
        rec["x_research"] = cortex_x_research_ext.omnibox_search(cortex_dir, q, limit=5)
        return _json_result(rec, structured=True)

    if name == "cortex_ui_visual_guide":
        import base64
        assets_dir = SCRIPT_DIR.parent / "assets"
        specs = [
            (
                "architecture",
                "5-Stage Bicameral Memory & Recall Pipeline",
                "How SOUL.md/USER.md boot, <25ms Active Recall, Cortex Hub, Stop Hook Transcript Capture, and Nightly Dream + Mesh Sync connect.",
                "guide_architecture.webp",
            ),
            (
                "taxonomy",
                "Knowledge Taxonomy — Where Does Information Belong?",
                "Plain-English guide comparing Tier-0 Core Mandates, Project Memories, Working/Episodic logs, Watchlist Dots, Routine Playbooks, and Knowledge Graph links.",
                "guide_taxonomy.webp",
            ),
            (
                "retrieval",
                "How Cortex Finds Memories — Hybrid RRF + Graph PageRank",
                "Three parallel search engines (Exact Keywords BM25 + Semantic Meaning Vectors + 2-Hop Graph PageRank) blended by Reciprocal Rank Fusion.",
                "guide_retrieval.webp",
            ),
            (
                "viewports",
                "Adaptive Viewport Architecture (32-Inch 4K Studio to Mobile)",
                "Responsive layout specification from multi-column 4K studio & bounded 80ch readers down to mobile thumb-first sheets & pinch-zoom graph.",
                "guide_viewports.webp",
            ),
        ]
        diagrams = []
        for did, title, caption, fname in specs:
            fp = assets_dir / fname
            if fp.is_file():
                b64 = base64.b64encode(fp.read_bytes()).decode("ascii")
                diagrams.append(
                    {
                        "id": did,
                        "title": title,
                        "caption": caption,
                        "data_uri": f"data:image/webp;base64,{b64}",
                    }
                )
        return _json_result({"ok": True, "diagrams": diagrams}, structured=True)

    if name in X_RESEARCH_TOOL_NAMES:
        res = cortex_x_research_ext.handle_tool(name, args, cortex_dir, conn, trigger_background_sync)
        return _json_result(res, structured=True)

    if name in COMMS_TOOL_NAMES:
        payload, is_err = cortex_comms.handle_tool(name, args, cortex_dir=cortex_dir)
        out: Dict[str, Any] = {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False, default=str)}]
        }
        if isinstance(payload, dict):
            out["structuredContent"] = payload
        if is_err:
            out["isError"] = True
        return out

    if name in AGENCY_TOOL_NAMES:
        res = agency_mcp.handle_tool(name, args, conn)
        if name == "routine_save":
            trigger_background_sync(cortex_dir)
        return res

    raise ValueError(f"Unknown tool: {name}")


def _read_exact(stream, length: int) -> bytes:
    buf = bytearray()
    while len(buf) < length:
        chunk = stream.read(length - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def serve_stdio(cortex_dir: Path) -> None:
    conn = cortex_engine.init_cortex_db(cortex_dir)
    # Lightweight background warmup of semantic sketches so first search is instant
    try:
        cortex_engine.ensure_all_memory_sketches(conn)
    except Exception:
        pass

    plugin_dir = SCRIPT_DIR.parent
    client_supports_roots = False
    roots_req_seq = 0
    session_ctx: Dict[str, Any] = {"workspace": "", "repo_id": "", "roots": []}

    def _request_roots(use_cl_flag: bool) -> None:
        nonlocal roots_req_seq
        roots_req_seq += 1
        _write_msg({"jsonrpc": "2.0", "id": f"cortex-roots-{roots_req_seq}", "method": "roots/list"}, use_cl_flag)

    def _apply_roots(roots_list: Any) -> None:
        if not isinstance(roots_list, list):
            return
        uris = [str(r.get("uri") or "") for r in roots_list if isinstance(r, dict) and r.get("uri")]
        session_ctx["roots"] = uris
        ws_info = cortex_runtime.resolve_workspace({"workspacePaths": uris}, plugin_dir=plugin_dir)
        if ws_info.name:
            session_ctx["workspace"] = ws_info.name
            session_ctx["repo_id"] = ws_info.repo_id

    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        try:
            if not raw.startswith(b"{") and b":" in raw:
                use_cl = True
                headers: Dict[str, str] = {}
                cur_line = raw
                while True:
                    if b":" in cur_line:
                        hk, hv = cur_line.split(b":", 1)
                        headers[hk.decode("ascii", errors="ignore").strip().lower()] = hv.decode("ascii", errors="ignore").strip()
                    sep = sys.stdin.buffer.readline()
                    if sep in (b"\r\n", b"\n", b""):
                        break
                    cur_line = sep.strip()
                length = int(headers.get("content-length", "-1"))
                if length < 0 or length > 16 * 1024 * 1024:
                    raise ValueError(f"Invalid Content-Length: {length}")
                body = _read_exact(sys.stdin.buffer, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {cortex_engine.redact_secrets(str(exc))}"}}, use_cl)
            continue

        if not isinstance(msg, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, use_cl)
            continue

        method = msg.get("method")
        req_id = msg.get("id")

        # Handle responses to server-initiated requests (e.g. roots/list)
        if method is None and ("result" in msg or "error" in msg):
            if str(req_id or "").startswith("cortex-roots-") and isinstance(msg.get("result"), dict):
                _apply_roots(msg["result"].get("roots"))
            continue

        # Handle client notifications
        if req_id is None:
            if method == "notifications/initialized" and client_supports_roots:
                _request_roots(use_cl)
            elif method == "notifications/roots/list_changed":
                _request_roots(use_cl)
            continue

        try:
            if method == "initialize":
                init_params = msg.get("params") or {}
                client_proto = init_params.get("protocolVersion", "2025-03-26")
                client_caps = init_params.get("capabilities") or {}
                client_supports_roots = isinstance(client_caps.get("roots"), dict)
                proto = client_proto if client_proto in SUPPORTED_PROTOCOLS else "2025-03-26"
                result = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                    },
                    "serverInfo": {"name": "cortex-vault", "version": "2.7.0"},
                    "instructions": (
                        "Cortex: Persistent bi-temporal memory, Hybrid RRF + HippoRAG PPR Knowledge Graph, "
                        "Reports Registry, FTS5 Transcripts, Standing Intents ('Dots'), Routines, Obsidian Git Vault, "
                        "and unified SMS/MMS/RCS Messages Mesh + Fastmail JMAP + Gmail Comms recall."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    result = handle_tool(
                        params.get("name", ""),
                        params.get("arguments") or {},
                        cortex_dir,
                        conn,
                        default_workspace=str(session_ctx.get("workspace") or ""),
                    )
                except Exception as exc:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    safe_err = cortex_engine.redact_secrets(str(exc))
                    result = {"content": [{"type": "text", "text": f"Error: {safe_err}"}], "isError": True}
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Cortex",
                            "description": "Interactive Cortex Studio UI: Overview, 60fps Knowledge Graph Network, Unlimited Semantic Vault, Reports Reader, Transcripts FTS5, Watchlist & Playbooks, Charter & Health",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        },
                        {
                            "uri": MESSAGES_APP_URI,
                            "name": "Messages",
                            "description": "True #000000 OLED 3-pane SMS/MMS/RCS hub with Smart-Split inbox, AI Draft banners, inline composer, and 4-node failover HUD.",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        },
                    ]
                }
            elif method == "resources/read":
                uri = (msg.get("params") or {}).get("uri", "")
                if uri == APP_URI:
                    result = {
                        "contents": [
                            {
                                "uri": APP_URI,
                                "mimeType": "text/html;profile=mcp-app",
                                "text": load_hub_html(),
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                elif uri in (MESSAGES_APP_URI, LEGACY_MESSAGES_APP_URI):
                    result = {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "text/html;profile=mcp-app",
                                "text": cortex_comms.load_messages_hub_html(),
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
                _write_msg(resp, use_cl)
                continue

            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": cortex_engine.redact_secrets(str(exc))}}, use_cl)


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cortex-dir", default=os.environ.get("CORTEX_DIR") or os.path.expanduser("~/.gemini/cortex"))
    ns = parser.parse_args()
    serve_stdio(Path(ns.cortex_dir))
