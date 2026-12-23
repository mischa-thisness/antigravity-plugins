#!/usr/bin/env python3
"""
Deep Research & Evidence Ledger v3.0 — MCP Server + SEP-1865 MCP App.
Pure Python 3.9+ stdlib (zero pip dependencies). Works on Windows 11, macOS, and Linux.
Hot-reloads scripts/research_ui.html on every resources/read.

Hard Invariants:
  - Preserves exact 5 lazy model-visible tools (zero Turn-0 schema bloat per M#11266).
  - Enforces root-confined safe_artifact_path() + read-time redact_secrets() on artifact reads.
  - Self-heals cross-OS Windows/macOS/Linux artifact paths non-destructively (never alters grades).
  - Optional read-only recursive parent_conversation_id token rollup against command-deck analytics.db.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import research_db  # noqa: E402

SERVER_NAME = "deep-research-ledger"
SERVER_VERSION = "3.5.0"
APP_URI = "ui://deep-research/ledger.html"
UI_HTML_PATH = Path(os.environ.get("DEEP_RESEARCH_UI_HTML", str(SCRIPT_DIR / "research_ui.html")))
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}


def load_ui_html() -> str:
    if UI_HTML_PATH.is_file():
        return UI_HTML_PATH.read_text(encoding="utf-8", errors="replace")
    return "<!doctype html><html><body><h3>research_ui.html missing</h3></body></html>"


def _workspace_from_roots(roots: Any) -> str:
    if not isinstance(roots, list):
        return ""
    for item in roots:
        if not isinstance(item, dict):
            continue
        uri = str(item.get("uri") or "").strip()
        if not uri:
            continue
        if uri.startswith("file://"):
            parsed = urllib.parse.urlparse(uri)
            p = urllib.parse.unquote(parsed.path or "")
            if os.name == "nt" and len(p) >= 3 and p[0] == "/" and p[2] == ":":
                p = p[1:]
            name = Path(p).name.strip()
            if name:
                return name
        else:
            name = Path(uri).name.strip()
            if name:
                return name
    return ""


def _lookup_recursive_token_burn(conversation_id: str) -> Dict[str, Any]:
    """
    Optional read-only recursive subagent token rollup from ~/.config/command-deck/analytics.db.
    Uses WITH RECURSIVE over token_sessions.parent_conversation_id so workflow child agents
    are included accurately. Returns {'tracked': False} cleanly if analytics.db is absent.
    """
    cid = str(conversation_id or "").strip()
    if not cid:
        return {"tracked": False, "reason": "untracked"}
    adb = Path(os.environ.get("COMMAND_DECK_ANALYTICS_DB") or (Path.home() / ".config" / "command-deck" / "analytics.db")).expanduser()
    if not adb.is_file():
        return {"tracked": False, "reason": "no_analytics_db"}
    try:
        ac = sqlite3.connect(f"{adb.resolve().as_uri()}?mode=ro", uri=True, timeout=1.5)
        ac.row_factory = sqlite3.Row
        try:
            row = ac.execute(
                """
                WITH RECURSIVE tree(cid) AS (
                    SELECT ?
                    UNION
                    SELECT ts.conversation_id
                    FROM token_sessions ts
                    JOIN tree t ON ts.parent_conversation_id = t.cid
                    WHERE ts.conversation_id != ''
                )
                SELECT
                    COUNT(DISTINCT te.conversation_id) AS conv_count,
                    COALESCE(SUM(te.input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(te.cache_read_tokens), 0) AS cache_read_tokens,
                    COALESCE(SUM(te.output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(te.tool_calls_count), 0) AS tool_calls
                FROM token_events te
                WHERE te.conversation_id IN (SELECT cid FROM tree)
                """,
                (cid,),
            ).fetchone()
            if not row or (int(row["input_tokens"]) == 0 and int(row["output_tokens"]) == 0 and int(row["cache_read_tokens"]) == 0):
                return {"tracked": False, "reason": "no_events"}
            inp = int(row["input_tokens"])
            cache = int(row["cache_read_tokens"])
            outp = int(row["output_tokens"])
            total_in = inp + cache
            cache_hit_pct = int(round((cache / total_in) * 100)) if total_in > 0 else 0
            return {
                "tracked": True,
                "agent_conversations": int(row["conv_count"]),
                "input_tokens": inp,
                "cache_read_tokens": cache,
                "output_tokens": outp,
                "total_tokens": total_in + outp,
                "cache_hit_pct": cache_hit_pct,
                "tool_calls": int(row["tool_calls"]),
            }
        finally:
            ac.close()
    except Exception:
        return {"tracked": False, "reason": "error"}


def _decorate_bundle(
    conn: sqlite3.Connection,
    bundle: Optional[Dict[str, Any]],
    *,
    db_path: Optional[Path] = None,
    extra_roots: Optional[Sequence[Path]] = None,
) -> Optional[Dict[str, Any]]:
    if not bundle:
        return None
    sess = bundle.get("session", {})
    resolved = research_db.resolve_and_heal_artifact_path(
        conn,
        sess,
        extra_roots=extra_roots,
        db_path=db_path,
        persist_heal=True,
    )
    sess["artifact_uri"] = resolved["file_uri"]
    sess["artifact_exists"] = bool(resolved["exists"])
    sess["artifact_resolved_path"] = resolved["resolved_path"]
    sess["artifact_resolution_rung"] = resolved["rung"]
    sess["artifact_mirror_pending"] = resolved["mirror_pending"]
    bundle["telemetry"]["token_burn"] = _lookup_recursive_token_burn(str(sess.get("conversation_id") or ""))
    return bundle


def build_bootstrap_payload(
    conn: sqlite3.Connection,
    *,
    session_id: str = "",
    tab: str = "observatory",
    workspace: str = "",
    default_workspace: str = "",
    db_path: Optional[Path] = None,
    extra_roots: Optional[Sequence[Path]] = None,
) -> Dict[str, Any]:
    stats = research_db.get_research_analytics(conn)
    recent = research_db.query_sessions(conn, workspace=workspace, limit=50, offset=0)
    active_bundle: Optional[Dict[str, Any]] = None
    target_id = session_id.strip()

    if target_id:
        try:
            active_bundle = research_db.get_session_bundle(conn, target_id)
        except ValueError:
            active_bundle = None

    if active_bundle is None and recent["items"]:
        first_id = str(recent["items"][0]["id"])
        try:
            active_bundle = research_db.get_session_bundle(conn, first_id)
        except Exception:
            active_bundle = None

    _decorate_bundle(conn, active_bundle, db_path=db_path, extra_roots=extra_roots)
    valid_tabs = ("observatory", "claims", "sources", "conflicts", "archive", "analytics")
    return {
        "initial_tab": tab if tab in valid_tabs else "observatory",
        "workspace_context": workspace or default_workspace,
        "stats": stats,
        "recent_sessions": recent["items"],
        "total_sessions": recent["total"],
        "active_bundle": active_bundle,
        "pending_forecasts": research_db.list_claim_forecasts(conn, limit=30),
        "watchtower_alerts": research_db.list_watchtower_alerts(conn, limit=30),
        "watchtower_cursors": research_db.list_watchtower_cursors(conn),
        "roles": research_db.ROLE_CATALOG,
    }


TRACK_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "track_key": {"type": "string", "description": "Short unique track slug (e.g. primary_docs, empirical, skeptic, repo_diff)."},
        "track_label": {"type": "string"},
        "role_kind": {"type": "string", "enum": list(research_db.VALID_TRACK_ROLES)},
        "tool_lane": {"type": "string", "enum": list(research_db.VALID_TOOL_LANES)},
        "status": {"type": "string", "enum": list(research_db.VALID_TRACK_STATUSES)},
        "sub_question": {"type": "string"},
        "budget_used": {"type": "integer", "minimum": 0},
        "budget_max": {"type": "integer", "minimum": 1},
        "findings_summary": {"type": "string"},
        "primary_sources_found": {"type": "integer", "minimum": 0},
        "gaps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["track_key"],
}

SOURCE_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "track_key": {"type": "string"},
        "title": {"type": "string"},
        "url": {"type": "string"},
        "domain": {"type": "string"},
        "source_tier": {"type": "string", "enum": list(research_db.VALID_SOURCE_TIERS)},
        "fetch_method": {"type": "string", "enum": list(research_db.VALID_FETCH_METHODS)},
        "published_date": {"type": "string"},
        "retrieved_date": {"type": "string"},
        "reliability": {"type": "string", "enum": list(research_db.VALID_RELIABILITIES)},
        "quote_excerpt": {"type": "string"},
        "contextual_digest": {"type": "string"},
        "retracted": {"type": "boolean"},
        "openalex_id": {"type": "string"},
        "referenced_works": {"type": "array", "items": {"type": "string"}},
        "cited_by_count": {"type": "integer"},
        "publication_year": {"type": "integer"},
        "notes": {"type": "string"},
    },
    "required": ["title"],
}

CLAIM_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "track_key": {"type": "string"},
        "claim_text": {"type": "string"},
        "category": {"type": "string", "enum": list(research_db.VALID_CLAIM_CATEGORIES)},
        "verification": {"type": "string", "enum": list(research_db.VALID_VERIFICATIONS)},
        "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "evidence_quote": {"type": "string"},
        "source_urls": {"type": "array", "items": {"type": "string"}},
        "source_tier": {"type": "string", "enum": list(research_db.VALID_SOURCE_TIERS)},
        "as_of_date": {"type": "string"},
        "laundering_flag": {"type": "boolean"},
        "entailment": {"type": "string", "enum": ["entailed", "overstated", "unsupported"]},
        "falsifying_condition": {"type": "string"},
        "hypothesis_ids": {"type": "array", "items": {"type": "string"}},
        "cross_model_split": {"type": "boolean"},
        "claim_type": {"type": "string", "enum": list(research_db.VALID_CLAIM_TYPES)},
        "raw_probability": {"type": "number", "minimum": 0, "maximum": 1},
        "quote_drift_status": {"type": "string"},
        "hedge_warning": {"type": "boolean"},
        "auditor_note": {"type": "string"},
    },
    "required": ["claim_text"],
}

CONFLICT_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "topic": {"type": "string"},
        "position_a": {"type": "string"},
        "sources_a": {"type": "string"},
        "position_b": {"type": "string"},
        "sources_b": {"type": "string"},
        "resolution": {"type": "string"},
        "severity": {"type": "string", "enum": list(research_db.VALID_SEVERITIES)},
        "resolved": {"type": "boolean"},
    },
    "required": ["topic"],
}

GAP_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "question": {"type": "string"},
        "reason": {"type": "string"},
        "impact": {"type": "string", "enum": list(research_db.VALID_IMPACTS)},
        "suggested_next_step": {"type": "string"},
        "status": {"type": "string", "enum": list(research_db.VALID_GAP_STATUSES)},
    },
    "required": ["question"],
}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "open_research_hub",
        "title": "Research",
        "description": (
            "Open or live-refresh the Research MCP App UI in the side pane or full-page sidebar: "
            "live-streaming 5-stage pipeline telemetry, interactive 3-ring provenance SVG with k=1 fragility, "
            "claim verification & anti-laundering audit matrix, source provenance table, contradiction & gap "
            "tracker, FTS5 archive, hygiene/stale radar, and 1-click Cortex / Council handoffs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Optional Deep Research session ID (e.g. DR-20261223-A1B2) to focus."},
                "tab": {
                    "type": "string",
                    "enum": ["observatory", "claims", "sources", "conflicts", "archive", "analytics"],
                    "description": "Optional initial view tab (default: observatory).",
                },
                "workspace": {"type": "string", "description": "Optional workspace filter."},
            },
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Research"},
                    {"type": "global", "title": "Research"},
                ]
            },
        },
    },
    {
        "name": "research_session_upsert",
        "description": (
            "Create or live-update a Deep Research investigation in the Evidence Ledger SQLite DB. "
            "Call at the start of every /deep-research run (and between phases) so the live HUD streams "
            "track progress, sources, and claims."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Existing session ID to update (omit to auto-generate a new DR-... ID)."},
                "title": {"type": "string", "description": "Concise investigation headline."},
                "question": {"type": "string", "description": "Full research question or scope."},
                "workspace": {"type": "string", "description": "Optional repository or project name."},
                "tier": {"type": "string", "enum": list(research_db.VALID_TIERS), "default": "deep"},
                "mode": {"type": "string", "enum": list(research_db.VALID_MODES), "default": "web"},
                "engine": {"type": "string", "enum": list(research_db.VALID_ENGINES)},
                "output_profile": {"type": "string", "enum": list(research_db.VALID_OUTPUT_PROFILES), "default": "decision"},
                "ttl_days": {"type": "integer", "minimum": 1, "maximum": 3650},
                "parent_session_id": {"type": "string"},
                "phase": {"type": "string", "enum": list(research_db.VALID_PHASES)},
                "status": {"type": "string", "enum": list(research_db.VALID_SESSION_STATUSES)},
                "model_policy": {"type": "string", "default": "inherit"},
                "as_of_date": {"type": "string", "description": "Freshness cutoff date (YYYY-MM-DD)."},
                "conversation_id": {"type": "string"},
                "tags": {"type": "string"},
                "notes": {"type": "string"},
                "hypotheses": {"type": "array", "items": {"type": "object"}},
                "tracks": {"type": "array", "items": TRACK_INPUT_SCHEMA},
                "sources": {"type": "array", "items": SOURCE_INPUT_SCHEMA},
                "claims": {"type": "array", "items": CLAIM_INPUT_SCHEMA},
                "conflicts": {"type": "array", "items": CONFLICT_INPUT_SCHEMA},
                "gaps": {"type": "array", "items": GAP_INPUT_SCHEMA},
                "replace_sources": {"type": "boolean", "default": False},
                "replace_claims": {"type": "boolean", "default": False},
                "replace_conflicts": {"type": "boolean", "default": False},
                "replace_gaps": {"type": "boolean", "default": False},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "research_record_dossier",
        "description": (
            "Atomically record a completed Deep Research dossier into the Evidence Ledger: "
            "2-sentence executive summary, Evidence Grade (A-D), calibrated confidence, primary-source ratio, "
            "reconciled tracks, deduplicated sources, audited claims with laundering/k=1 fragility flags, "
            "contradictions, unresolved gaps, and Markdown Research Artifact path."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "title": {"type": "string"},
                "executive_summary": {"type": "string", "description": "Crisp 2-sentence top-line synthesis."},
                "evidence_grade": {"type": "string", "enum": ["A", "B", "C", "D", "UNGRADED"]},
                "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
                "as_of_date": {"type": "string"},
                "artifact_path": {"type": "string", "description": "Absolute path to the Markdown Research Artifact."},
                "output_profile": {"type": "string", "enum": list(research_db.VALID_OUTPUT_PROFILES)},
                "ttl_days": {"type": "integer", "minimum": 1, "maximum": 3650},
                "parent_session_id": {"type": "string"},
                "tags": {"type": "string"},
                "hypotheses": {"type": "array", "items": {"type": "object"}},
                "kg_candidates": {"type": "array", "items": {"type": "object"}},
                "audit_metrics": {"type": "object"},
                "enforce_grade_ceiling": {"type": "boolean", "default": False},
                "tracks": {"type": "array", "items": TRACK_INPUT_SCHEMA},
                "sources": {"type": "array", "items": SOURCE_INPUT_SCHEMA},
                "claims": {"type": "array", "items": CLAIM_INPUT_SCHEMA},
                "conflicts": {"type": "array", "items": CONFLICT_INPUT_SCHEMA},
                "gaps": {"type": "array", "items": GAP_INPUT_SCHEMA},
            },
            "required": ["session_id", "executive_summary"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "research_ledger_query",
        "description": (
            "Search, filter, or inspect recorded Deep Research dossiers, cross-dossier claims_fts priors/"
            "poison-well tombstones (preflight_query), sources, and source-hygiene analytics from SQLite FTS5."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Optional exact session ID to fetch full dossier bundle."},
                "compare_session_id": {"type": "string", "description": "Optional second session ID for side-by-side Delta-Refresh diff."},
                "query": {"type": "string", "description": "Optional FTS5 search query across sessions."},
                "preflight_query": {"type": "string", "description": "Optional Phase-0 cross-dossier claims_fts + poison-well + open-gap + x_research preflight lookup."},
                "workspace": {"type": "string"},
                "status": {"type": "string", "enum": list(research_db.VALID_SESSION_STATUSES)},
                "tier": {"type": "string", "enum": list(research_db.VALID_TIERS)},
                "mode": {"type": "string", "enum": list(research_db.VALID_MODES)},
                "uncommitted_only": {"type": "boolean", "default": False},
                "stale_only": {"type": "boolean", "default": False},
                "include_stats": {"type": "boolean", "default": True},
                "include_calibration": {"type": "boolean", "default": False},
                "include_watchtower": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 20},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "research_dossier_update",
        "description": (
            "Update a recorded Deep Research dossier's post-report lifecycle or run structured actions: "
            "action='update' (default), 'export_council_pack', 'repair_paths', 'resolve_forecast' "
            "(exogenous CI-10 Brier resolution), or 'watchtower_ack' (CI-14 alert ack/resolve)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["update", "export_council_pack", "repair_paths", "resolve_forecast", "watchtower_ack"],
                    "default": "update",
                },
                "session_id": {"type": "string"},
                "status": {"type": "string", "enum": list(research_db.VALID_SESSION_STATUSES)},
                "cortex_logged": {"type": "boolean"},
                "cortex_memory_id": {"type": "integer"},
                "cortex_memory_uuid": {"type": "string"},
                "council_session_id": {"type": "string"},
                "artifact_path": {"type": "string"},
                "repo_doc_path": {"type": "string"},
                "notes": {"type": "string"},
                "gap_id": {"type": "integer"},
                "gap_status": {"type": "string", "enum": list(research_db.VALID_GAP_STATUSES)},
                "resolved_by_session_id": {"type": "string"},
                "claim_id": {"type": "integer"},
                "claim_verification": {"type": "string", "enum": list(research_db.VALID_VERIFICATIONS)},
                "forecast_uid": {"type": "string"},
                "forecast_id": {"type": "integer"},
                "resolution_state": {"type": "string", "enum": list(research_db.VALID_FORECAST_STATES)},
                "resolution_source": {"type": "string"},
                "resolution_notes": {"type": "string"},
                "alert_uid": {"type": "string"},
                "alert_id": {"type": "integer"},
                "alert_status": {"type": "string", "enum": list(research_db.VALID_ALERT_STATUSES)},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    # ---------------- APP-ONLY UI TOOLS (Hidden from model context) ----------------
    {
        "name": "research_ui_bootstrap",
        "description": "App-only full dashboard bootstrap refresh.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "default": ""},
                "workspace": {"type": "string", "default": ""},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "research_ui_session",
        "description": "App-only full dossier bundle loader (also used for active-session live polling).",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": {"type": "string"}},
            "required": ["session_id"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "research_ui_search",
        "description": "App-only FTS5 search and filter across the Evidence Ledger.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "workspace": {"type": "string", "default": ""},
                "status": {"type": "string", "default": ""},
                "tier": {"type": "string", "default": ""},
                "mode": {"type": "string", "default": ""},
                "uncommitted_only": {"type": "boolean", "default": False},
                "stale_only": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 40},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "research_ui_mutate",
        "description": "App-only interactive mutations & handoffs (gap/claim/session updates, repair_paths, sync_peers, export_council_pack, kg_preview, resolve_forecast, ack_watchtower_alert, run_watchtower, session_diff, delete_session).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "update_gap",
                        "update_claim",
                        "update_session",
                        "repair_paths",
                        "sync_peers",
                        "export_council_pack",
                        "kg_preview",
                        "resolve_forecast",
                        "ack_watchtower_alert",
                        "run_watchtower",
                        "session_diff",
                        "delete_session",
                    ],
                },
                "session_id": {"type": "string"},
                "compare_session_id": {"type": "string"},
                "gap_id": {"type": "integer"},
                "gap_status": {"type": "string"},
                "claim_id": {"type": "integer"},
                "claim_verification": {"type": "string"},
                "forecast_uid": {"type": "string"},
                "forecast_id": {"type": "integer"},
                "resolution_state": {"type": "string"},
                "resolution_source": {"type": "string"},
                "resolution_notes": {"type": "string"},
                "alert_uid": {"type": "string"},
                "alert_id": {"type": "integer"},
                "alert_status": {"type": "string"},
                "offline_only": {"type": "boolean"},
                "status": {"type": "string"},
                "notes": {"type": "string"},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "research_ui_read_artifact",
        "description": "App-only root-confined, secret-redacted reader for the Markdown Research Artifact linked to a session.",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": {"type": "string"}},
            "required": ["session_id"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]


def _json_result(payload: Any, summary_text: Optional[str] = None, structured: bool = True) -> Dict[str, Any]:
    text = summary_text if summary_text is not None else json.dumps(payload, indent=2, ensure_ascii=False)
    out: Dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if structured and isinstance(payload, dict):
        out["structuredContent"] = payload
    return out


def handle_tool(
    name: str,
    args: Dict[str, Any],
    conn: sqlite3.Connection,
    *,
    default_workspace: str = "",
    db_path: Optional[Path] = None,
    extra_roots: Optional[Sequence[Path]] = None,
) -> Dict[str, Any]:
    args = args or {}

    if name == "open_research_hub":
        payload = build_bootstrap_payload(
            conn,
            session_id=str(args.get("session_id") or ""),
            tab=str(args.get("tab") or "observatory"),
            workspace=str(args.get("workspace") or ""),
            default_workspace=default_workspace,
            db_path=db_path,
            extra_roots=extra_roots,
        )
        ab = payload.get("active_bundle")
        if ab:
            s = ab["session"]
            t = ab["telemetry"]
            summary = (
                f"Research Ledger HUD opened on {s['id']} ({s['title']}) — "
                f"tier={s['tier']}, mode={s['mode']}, phase={s['phase']}, grade={s['evidence_grade'] or 'IN_PROGRESS'}, "
                f"primary_ratio={t['primary_ratio_pct']}%, claims={t['verified_claims']}/{t['claim_count']} verified."
            )
        else:
            summary = f"Research Ledger HUD opened ({payload['total_sessions']} dossiers recorded)."
        return _json_result(payload, summary_text=summary, structured=True)

    if name == "research_session_upsert":
        bundle = research_db.upsert_session(
            conn,
            session_id=args.get("session_id"),
            title=args.get("title"),
            question=args.get("question"),
            workspace=args.get("workspace") if "workspace" in args else (default_workspace if not args.get("session_id") else None),
            tier=args.get("tier"),
            mode=args.get("mode"),
            engine=args.get("engine"),
            phase=args.get("phase"),
            status=args.get("status"),
            model_policy=args.get("model_policy"),
            as_of_date=args.get("as_of_date"),
            conversation_id=args.get("conversation_id"),
            tags=args.get("tags"),
            notes=args.get("notes"),
            output_profile=args.get("output_profile"),
            ttl_days=args.get("ttl_days"),
            parent_session_id=args.get("parent_session_id"),
            hypotheses=args.get("hypotheses"),
            tracks=args.get("tracks"),
            sources=args.get("sources"),
            claims=args.get("claims"),
            conflicts=args.get("conflicts"),
            gaps=args.get("gaps"),
            replace_sources=bool(args.get("replace_sources", False)),
            replace_claims=bool(args.get("replace_claims", False)),
            replace_conflicts=bool(args.get("replace_conflicts", False)),
            replace_gaps=bool(args.get("replace_gaps", False)),
        )
        _decorate_bundle(conn, bundle, db_path=db_path, extra_roots=extra_roots)
        s = bundle["session"]
        t = bundle["telemetry"]
        summary = (
            f"Deep Research session {s['id']} upserted: phase={s['phase']}, tier={s['tier']}, mode={s['mode']}, "
            f"tracks={t['tracks_done']}/{t['track_count']}, sources={t['source_count']} ({t['primary_ratio_pct']}% primary), "
            f"claims={t['claim_count']}."
        )
        return _json_result({"session_id": s["id"], "bundle": bundle}, summary_text=summary, structured=True)

    if name == "research_record_dossier":
        bundle = research_db.record_dossier(
            conn,
            session_id=str(args["session_id"]),
            title=args.get("title"),
            executive_summary=str(args["executive_summary"]),
            evidence_grade=str(args.get("evidence_grade") or "B"),
            confidence=int(args.get("confidence", 80)),
            as_of_date=args.get("as_of_date"),
            artifact_path=args.get("artifact_path"),
            output_profile=args.get("output_profile"),
            ttl_days=args.get("ttl_days"),
            parent_session_id=args.get("parent_session_id"),
            tags=args.get("tags"),
            hypotheses=args.get("hypotheses"),
            kg_candidates=args.get("kg_candidates"),
            audit_metrics=args.get("audit_metrics"),
            enforce_grade_ceiling=bool(args.get("enforce_grade_ceiling", False)),
            tracks=args.get("tracks"),
            sources=args.get("sources"),
            claims=args.get("claims"),
            conflicts=args.get("conflicts"),
            gaps=args.get("gaps"),
        )
        _decorate_bundle(conn, bundle, db_path=db_path, extra_roots=extra_roots)
        s = bundle["session"]
        t = bundle["telemetry"]
        summary = (
            f"Recorded dossier {s['id']} (Grade {s['evidence_grade']}, {s['confidence']}% confidence, "
            f"{t['primary_ratio_pct']}% primary sources, {t['verified_claims']}/{t['claim_count']} verified claims, "
            f"{t['laundering_flags']} laundering flags, {t['k1_fragile_claims']} k=1 fragile, {t['open_gaps']} open gaps)."
        )
        return _json_result({"session_id": s["id"], "bundle": bundle}, summary_text=summary, structured=True)

    if name == "research_ledger_query":
        preflight_q = str(args.get("preflight_query") or "").strip()
        if preflight_q:
            pf = research_db.preflight_grounding(
                conn,
                preflight_q,
                workspace=str(args.get("workspace") or default_workspace),
                limit=int(args.get("limit", 6)),
            )
            return _json_result({"preflight": pf}, structured=True)
        sid = str(args.get("session_id") or "").strip()
        cmp_sid = str(args.get("compare_session_id") or "").strip()
        if sid and cmp_sid:
            diff = research_db.diff_sessions(conn, sid, cmp_sid)
            return _json_result({"diff": diff}, structured=True)
        if sid:
            bundle = _decorate_bundle(conn, research_db.get_session_bundle(conn, sid), db_path=db_path, extra_roots=extra_roots)
            return _json_result({"bundle": bundle}, structured=True)
        res = research_db.query_sessions(
            conn,
            query=str(args.get("query") or ""),
            workspace=str(args.get("workspace") or ""),
            status=str(args.get("status") or ""),
            tier=str(args.get("tier") or ""),
            mode=str(args.get("mode") or ""),
            uncommitted_only=bool(args.get("uncommitted_only", False)),
            stale_only=bool(args.get("stale_only", False)),
            limit=int(args.get("limit", 20)),
        )
        out: Dict[str, Any] = {"total": res["total"], "items": res["items"]}
        if bool(args.get("include_stats", True)):
            out["stats"] = research_db.get_research_analytics(conn)
        if bool(args.get("include_calibration", False)):
            out["calibration"] = research_db.compute_calibration_diagnostics(conn)
            out["pending_forecasts"] = research_db.list_claim_forecasts(conn, resolution_state="pending", limit=30)
        if bool(args.get("include_watchtower", False)):
            out["watchtower_alerts"] = research_db.list_watchtower_alerts(conn, limit=30)
            out["watchtower_cursors"] = research_db.list_watchtower_cursors(conn)
        return _json_result(out, structured=True)

    if name == "research_dossier_update":
        action = str(args.get("action") or "update").strip().lower()
        sid = str(args.get("session_id") or "").strip()
        if action == "export_council_pack":
            if not sid:
                raise ValueError("session_id is required for export_council_pack")
            pack = research_db.export_council_pack(conn, sid)
            return _json_result(
                {"council_pack": pack},
                summary_text=f"Exported /council Phase-0 pack for {sid} ({len(pack['evidence'])} evidence items, {len(pack['conflicts'])} conflicts, {len(pack['kill_criterion_candidates'])} kill-criterion candidates).",
                structured=True,
            )
        if action == "repair_paths":
            rep = research_db.repair_all_artifact_paths(conn, extra_roots=extra_roots, db_path=db_path)
            return _json_result(
                {"repair": rep},
                summary_text=f"Repaired cross-OS artifact paths: {rep['direct']} direct, {rep['healed_local']} healed locally, {rep['mirror_pending']} mirror-pending in Cortex, {rep['missing']} missing.",
                structured=True,
            )
        if action == "resolve_forecast":
            fc = research_db.resolve_claim_forecast(
                conn,
                forecast_uid=str(args.get("forecast_uid") or ""),
                forecast_id=args.get("forecast_id"),
                resolution_state=str(args.get("resolution_state") or "resolved_true"),
                resolution_source=str(args.get("resolution_source") or "exogenous_primary"),
                resolution_notes=str(args.get("resolution_notes") or ""),
            )
            cal = research_db.compute_calibration_diagnostics(conn)
            return _json_result(
                {"forecast": fc, "calibration": cal},
                summary_text=f"Resolved forecast {fc['uid']} -> {fc['resolution_state']} (Brier={fc.get('brier_component')}, SmoothECE={cal.get('smooth_ece')}).",
                structured=True,
            )
        if action == "watchtower_ack":
            al = research_db.ack_watchtower_alert(
                conn,
                alert_uid=str(args.get("alert_uid") or ""),
                alert_id=args.get("alert_id"),
                status=str(args.get("alert_status") or "acked"),
            )
            return _json_result(
                {"alert": al},
                summary_text=f"Watchtower alert {al['uid']} -> {al['status']}.",
                structured=True,
            )
        if not sid:
            raise ValueError("session_id is required for action='update'")
        bundle = research_db.update_dossier_lifecycle(
            conn,
            session_id=sid,
            status=args.get("status"),
            cortex_logged=args.get("cortex_logged"),
            cortex_memory_id=args.get("cortex_memory_id"),
            cortex_memory_uuid=args.get("cortex_memory_uuid"),
            council_session_id=args.get("council_session_id"),
            artifact_path=args.get("artifact_path"),
            repo_doc_path=args.get("repo_doc_path"),
            notes=args.get("notes"),
            gap_id=args.get("gap_id"),
            gap_status=args.get("gap_status"),
            resolved_by_session_id=args.get("resolved_by_session_id"),
            claim_id=args.get("claim_id"),
            claim_verification=args.get("claim_verification"),
        )
        _decorate_bundle(conn, bundle, db_path=db_path, extra_roots=extra_roots)
        return _json_result(
            {"session_id": bundle["session"]["id"], "bundle": bundle},
            summary_text=f"Updated dossier {bundle['session']['id']} (status={bundle['session']['status']}, cortex_logged={bundle['session']['cortex_logged']}).",
            structured=True,
        )

    # ---------------- APP-ONLY UI TOOLS ----------------
    if name == "research_ui_bootstrap":
        payload = build_bootstrap_payload(
            conn,
            session_id=str(args.get("session_id") or ""),
            workspace=str(args.get("workspace") or ""),
            default_workspace=default_workspace,
            db_path=db_path,
            extra_roots=extra_roots,
        )
        return _json_result(payload, structured=True)

    if name == "research_ui_session":
        bundle = _decorate_bundle(
            conn,
            research_db.get_session_bundle(conn, str(args["session_id"])),
            db_path=db_path,
            extra_roots=extra_roots,
        )
        return _json_result(
            {"bundle": bundle, "stats": research_db.get_research_analytics(conn, include_calibration=False)},
            structured=True,
        )

    if name == "research_ui_search":
        res = research_db.query_sessions(
            conn,
            query=str(args.get("query") or ""),
            workspace=str(args.get("workspace") or ""),
            status=str(args.get("status") or ""),
            tier=str(args.get("tier") or ""),
            mode=str(args.get("mode") or ""),
            uncommitted_only=bool(args.get("uncommitted_only", False)),
            stale_only=bool(args.get("stale_only", False)),
            limit=int(args.get("limit", 40)),
        )
        return _json_result(res, structured=True)

    if name == "research_ui_mutate":
        action = str(args.get("action") or "")
        sid = str(args.get("session_id") or "")
        if action == "update_gap":
            bundle = _decorate_bundle(
                conn,
                research_db.update_dossier_lifecycle(
                    conn,
                    session_id=sid,
                    gap_id=int(args["gap_id"]),
                    gap_status=str(args["gap_status"]),
                ),
                db_path=db_path,
                extra_roots=extra_roots,
            )
            return _json_result({"bundle": bundle, "stats": research_db.get_research_analytics(conn)}, structured=True)
        if action == "update_claim":
            bundle = _decorate_bundle(
                conn,
                research_db.update_dossier_lifecycle(
                    conn,
                    session_id=sid,
                    claim_id=int(args["claim_id"]),
                    claim_verification=str(args["claim_verification"]),
                ),
                db_path=db_path,
                extra_roots=extra_roots,
            )
            return _json_result({"bundle": bundle, "stats": research_db.get_research_analytics(conn)}, structured=True)
        if action == "update_session":
            bundle = _decorate_bundle(
                conn,
                research_db.update_dossier_lifecycle(
                    conn,
                    session_id=sid,
                    status=args.get("status"),
                    notes=args.get("notes"),
                ),
                db_path=db_path,
                extra_roots=extra_roots,
            )
            return _json_result({"bundle": bundle, "stats": research_db.get_research_analytics(conn)}, structured=True)
        if action == "repair_paths":
            rep = research_db.repair_all_artifact_paths(conn, extra_roots=extra_roots, db_path=db_path)
            return _json_result({"repair": rep, "stats": research_db.get_research_analytics(conn)}, structured=True)
        if action == "export_council_pack":
            if not sid:
                raise ValueError("session_id is required for export_council_pack")
            pack = research_db.export_council_pack(conn, sid)
            return _json_result({"council_pack": pack}, structured=True)
        if action == "kg_preview":
            bundle = _decorate_bundle(
                conn,
                research_db.get_session_bundle(conn, sid),
                db_path=db_path,
                extra_roots=extra_roots,
            )
            return _json_result(
                {
                    "session_id": sid,
                    "session": bundle["session"],
                    "kg_candidates": research_db.derive_kg_candidates(bundle),
                },
                structured=True,
            )
        if action == "sync_peers":
            try:
                import research_sync
                sync_res = research_sync.sync_with_peers(db_path=db_path, timeout=18.0)
            except Exception as exc:
                sync_res = {"ok": False, "error": research_db.redact_secrets(str(exc)), "results": []}
            return _json_result({"sync": sync_res, "stats": research_db.get_research_analytics(conn)}, structured=True)
        if action == "resolve_forecast":
            fc = research_db.resolve_claim_forecast(
                conn,
                forecast_uid=str(args.get("forecast_uid") or ""),
                forecast_id=args.get("forecast_id"),
                resolution_state=str(args.get("resolution_state") or "resolved_true"),
                resolution_source=str(args.get("resolution_source") or "exogenous_user"),
                resolution_notes=str(args.get("resolution_notes") or ""),
            )
            return _json_result(
                {
                    "forecast": fc,
                    "pending_forecasts": research_db.list_claim_forecasts(conn, limit=30),
                    "stats": research_db.get_research_analytics(conn),
                },
                structured=True,
            )
        if action == "ack_watchtower_alert":
            al = research_db.ack_watchtower_alert(
                conn,
                alert_uid=str(args.get("alert_uid") or ""),
                alert_id=args.get("alert_id"),
                status=str(args.get("alert_status") or "acked"),
            )
            return _json_result(
                {
                    "alert": al,
                    "watchtower_alerts": research_db.list_watchtower_alerts(conn, limit=30),
                    "stats": research_db.get_research_analytics(conn),
                },
                structured=True,
            )
        if action == "run_watchtower":
            try:
                import watchtower

                wt_res = watchtower.run_watchtower_sweep(
                    db_path=db_path,
                    offline_only=bool(args.get("offline_only", True)),
                    enqueue_triage=False,
                )
            except Exception as exc:
                wt_res = {"ok": False, "error": research_db.redact_secrets(str(exc))}
            return _json_result(
                {
                    "watchtower": wt_res,
                    "watchtower_alerts": research_db.list_watchtower_alerts(conn, limit=30),
                    "watchtower_cursors": research_db.list_watchtower_cursors(conn),
                    "stats": research_db.get_research_analytics(conn),
                },
                structured=True,
            )
        if action == "session_diff":
            cmp_sid = str(args.get("compare_session_id") or "").strip()
            if not sid or not cmp_sid:
                raise ValueError("session_id and compare_session_id are required for session_diff")
            diff = research_db.diff_sessions(conn, sid, cmp_sid)
            return _json_result({"diff": diff}, structured=True)
        if action == "delete_session":
            ok = research_db.delete_session(conn, sid)
            return _json_result({"deleted": ok, "stats": research_db.get_research_analytics(conn)}, structured=True)
        raise ValueError(f"Unsupported mutation action: {action}")

    if name == "research_ui_read_artifact":
        bundle = research_db.get_session_bundle(conn, str(args["session_id"]))
        res = research_db.resolve_and_heal_artifact_path(
            conn,
            bundle["session"],
            extra_roots=extra_roots,
            db_path=db_path,
            persist_heal=True,
        )
        if not res["exists"] or not res["resolved_path"]:
            return _json_result(
                {
                    "exists": False,
                    "resolved_path": "",
                    "file_uri": "",
                    "rung": res["rung"],
                    "mirror_pending": res["mirror_pending"],
                    "content": "",
                },
                structured=True,
            )
        p = research_db.safe_artifact_path(res["resolved_path"], extra_roots=extra_roots, db_path=db_path)
        if p is None or not p.is_file():
            return _json_result({"exists": False, "resolved_path": "", "file_uri": "", "content": ""}, structured=True)
        raw_content = p.read_text(encoding="utf-8", errors="replace")[:240_000]
        content = research_db.redact_secrets(raw_content)
        return _json_result(
            {
                "exists": True,
                "resolved_path": str(p),
                "file_uri": p.as_uri(),
                "rung": res["rung"],
                "content": content,
            },
            structured=True,
        )

    raise ValueError(f"Unknown tool: {name}")


def _read_exact(stream, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def serve_stdio(db_path: Optional[Path] = None) -> None:
    resolved_db = (db_path or research_db.default_db_path()).expanduser().resolve()
    conn = research_db.connect_db(resolved_db)
    client_supports_roots = False
    roots_req_seq = 0
    default_workspace = ""

    def _request_roots(use_cl: bool) -> None:
        nonlocal roots_req_seq
        roots_req_seq += 1
        _write_msg({"jsonrpc": "2.0", "id": f"dr-roots-{roots_req_seq}", "method": "roots/list", "params": {}}, use_cl)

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
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {research_db.redact_secrets(str(exc))}"}}, use_cl)
            continue

        if not isinstance(msg, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, use_cl)
            continue

        method = msg.get("method")
        req_id = msg.get("id")

        if method is None and ("result" in msg or "error" in msg):
            if str(req_id or "").startswith("dr-roots-") and isinstance(msg.get("result"), dict):
                ws = _workspace_from_roots(msg["result"].get("roots"))
                if ws:
                    default_workspace = ws
            continue

        if req_id is None:
            if method in ("notifications/initialized", "notifications/roots/list_changed") and client_supports_roots:
                _request_roots(use_cl)
            continue

        try:
            if method == "initialize":
                init_params = msg.get("params") or {}
                client_proto = init_params.get("protocolVersion", "2025-03-26")
                client_caps = init_params.get("capabilities") or {}
                client_supports_roots = isinstance(client_caps.get("roots"), dict)
                proto = client_proto if client_proto in SUPPORTED_PROTOCOLS else "2025-03-26"
                result: Dict[str, Any] = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": (
                        "Deep Research & Evidence Ledger v3.0: track live subscription-only multi-agent research, "
                        "cross-dossier claims_fts preflight, primary-source provenance, prospective anti-laundering "
                        "firewalls, k=1 fragility, and open the live Research HUD via open_research_hub."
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
                        str(params.get("name") or ""),
                        params.get("arguments") or {},
                        conn,
                        default_workspace=default_workspace,
                        db_path=resolved_db,
                    )
                except Exception as exc:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    safe_err = research_db.redact_secrets(str(exc))
                    result = {"content": [{"type": "text", "text": f"Error: {safe_err}"}], "isError": True}
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Research",
                            "description": "Tactical multi-agent research observatory: live-streaming 5-stage pipeline HUD, interactive 3-ring provenance SVG with k=1 fragility, claim verification & laundering matrix, primary-source provenance table, contradiction & gap tracker, FTS5 archive, and hygiene/stale radar.",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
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
                                "text": load_ui_html(),
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}, use_cl)
                continue

            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": research_db.redact_secrets(str(exc))}}, use_cl)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Deep Research & Evidence Ledger v3.0 MCP Server.")
    parser.add_argument("--db", default=None, help="Optional override path for SQLite ledger.db.")
    ns = parser.parse_args()
    serve_stdio(Path(ns.db).expanduser().resolve() if ns.db else None)
