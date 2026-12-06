#!/usr/bin/env python3
"""
Deep Research & Evidence Ledger — MCP Server + SEP-1865 MCP App.
Pure Python 3.9+ stdlib (zero pip dependencies). Works on Windows 11, macOS, and Linux.
Hot-reloads scripts/research_ui.html on every resources/read.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import research_db  # noqa: E402

SERVER_NAME = "deep-research-ledger"
SERVER_VERSION = "2.0.0"
APP_URI = "ui://deep-research/ledger.html"
UI_HTML_PATH = Path(os.environ.get("DEEP_RESEARCH_UI_HTML", str(SCRIPT_DIR / "research_ui.html")))
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}


def load_ui_html() -> str:
    if UI_HTML_PATH.is_file():
        return UI_HTML_PATH.read_text(encoding="utf-8", errors="replace")
    return "<!doctype html><html><body><h3>research_ui.html missing</h3></body></html>"


def _path_to_file_uri(path_str: str) -> str:
    raw = str(path_str or "").strip()
    if not raw:
        return ""
    try:
        return Path(raw).expanduser().resolve().as_uri()
    except Exception:
        return ""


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


def _decorate_bundle(bundle: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not bundle:
        return None
    ap = str(bundle.get("session", {}).get("artifact_path") or "").strip()
    if ap:
        bundle["session"]["artifact_uri"] = _path_to_file_uri(ap)
        bundle["session"]["artifact_exists"] = Path(ap).expanduser().is_file()
    else:
        bundle["session"]["artifact_uri"] = ""
        bundle["session"]["artifact_exists"] = False
    return bundle


def build_bootstrap_payload(
    conn: sqlite3.Connection,
    *,
    session_id: str = "",
    tab: str = "observatory",
    workspace: str = "",
    default_workspace: str = "",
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

    _decorate_bundle(active_bundle)
    valid_tabs = ("observatory", "claims", "sources", "conflicts", "archive", "analytics")
    return {
        "initial_tab": tab if tab in valid_tabs else "observatory",
        "workspace_context": workspace or default_workspace,
        "stats": stats,
        "recent_sessions": recent["items"],
        "total_sessions": recent["total"],
        "active_bundle": active_bundle,
        "roles": research_db.ROLE_CATALOG,
    }


TRACK_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "track_key": {"type": "string", "description": "Short unique track slug (e.g. primary_docs, benchmarks, skeptic, repo_diff)."},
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
        "description": (
            "Open or live-refresh the tactical Deep Research & Evidence Ledger MCP App UI in the side pane "
            "or full-page sidebar: live 5-stage pipeline telemetry, interactive SVG scout/skeptic/auditor "
            "track topology, claim verification & anti-laundering audit matrix, primary-vs-snippet source "
            "provenance table, contradiction & gap tracker, FTS5 research archive, source-hygiene analytics, "
            "and 1-click Cortex Memory commit / Executive Council escalation triggers."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Optional Deep Research session ID (e.g. DR-20261206-A1B2) to focus."},
                "tab": {
                    "type": "string",
                    "enum": ["observatory", "claims", "sources", "conflicts", "archive", "analytics"],
                    "description": "Optional initial view tab (default: observatory).",
                },
                "workspace": {"type": "string", "description": "Optional workspace filter."},
            },
        },
        "_meta": {
            "antigravity/alwaysLoad": True,
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Research Ledger"},
                    {"type": "global", "title": "Research Ledger"},
                ]
            },
        },
    },
    {
        "name": "research_session_upsert",
        "description": (
            "Create or live-update a Deep Research investigation in the Evidence Ledger SQLite DB. "
            "Call at the start of every /deep-research run (and between Phase 0, Scouts, Skeptic/Gaps, "
            "and Claim Audit) so the live Research Ledger HUD streams track progress, sources, and claims."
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
                "phase": {"type": "string", "enum": list(research_db.VALID_PHASES)},
                "status": {"type": "string", "enum": list(research_db.VALID_SESSION_STATUSES)},
                "model_policy": {"type": "string", "default": "inherit"},
                "as_of_date": {"type": "string", "description": "Freshness cutoff date (YYYY-MM-DD)."},
                "conversation_id": {"type": "string"},
                "tags": {"type": "string"},
                "notes": {"type": "string"},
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
        "_meta": {"antigravity/alwaysLoad": True, "ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "research_record_dossier",
        "description": (
            "Atomically record a completed Deep Research dossier into the Evidence Ledger: "
            "2-sentence executive summary, Evidence Grade (A-D), calibrated confidence, primary-source ratio, "
            "all scout/skeptic/auditor tracks, deduplicated sources, audited claims with laundering flags, "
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
                "tags": {"type": "string"},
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
            "Search, filter, or inspect recorded Deep Research dossiers, verified claims, sources, "
            "and source-hygiene analytics from the SQLite FTS5 Evidence Ledger."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Optional exact session ID to fetch full dossier bundle."},
                "query": {"type": "string", "description": "Optional FTS5 search query."},
                "workspace": {"type": "string"},
                "status": {"type": "string", "enum": list(research_db.VALID_SESSION_STATUSES)},
                "tier": {"type": "string", "enum": list(research_db.VALID_TIERS)},
                "mode": {"type": "string", "enum": list(research_db.VALID_MODES)},
                "uncommitted_only": {"type": "boolean", "default": False},
                "include_stats": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 20},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "research_dossier_update",
        "description": (
            "Update a recorded Deep Research dossier's post-report lifecycle: mark cortex_logged=true "
            "(with cortex_memory_id after user-approved artifact_upsert/memory_store), link a downstream "
            "council_session_id, resolve/re-open a gap, adjust a claim's verification status, or add notes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "status": {"type": "string", "enum": list(research_db.VALID_SESSION_STATUSES)},
                "cortex_logged": {"type": "boolean"},
                "cortex_memory_id": {"type": "integer"},
                "council_session_id": {"type": "string"},
                "artifact_path": {"type": "string"},
                "notes": {"type": "string"},
                "gap_id": {"type": "integer"},
                "gap_status": {"type": "string", "enum": list(research_db.VALID_GAP_STATUSES)},
                "claim_id": {"type": "integer"},
                "claim_verification": {"type": "string", "enum": list(research_db.VALID_VERIFICATIONS)},
            },
            "required": ["session_id"],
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
        "description": "App-only full dossier bundle loader.",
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
                "limit": {"type": "integer", "default": 40},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "research_ui_mutate",
        "description": "App-only interactive mutations (gap status, claim verification, notes/status, delete session).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["update_gap", "update_claim", "update_session", "delete_session"]},
                "session_id": {"type": "string"},
                "gap_id": {"type": "integer"},
                "gap_status": {"type": "string"},
                "claim_id": {"type": "integer"},
                "claim_verification": {"type": "string"},
                "status": {"type": "string"},
                "notes": {"type": "string"},
            },
            "required": ["action", "session_id"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "research_ui_read_artifact",
        "description": "App-only scoped reader for the Markdown Research Artifact linked to a recorded session.",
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
) -> Dict[str, Any]:
    args = args or {}

    if name == "open_research_hub":
        payload = build_bootstrap_payload(
            conn,
            session_id=str(args.get("session_id") or ""),
            tab=str(args.get("tab") or "observatory"),
            workspace=str(args.get("workspace") or ""),
            default_workspace=default_workspace,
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
        _decorate_bundle(bundle)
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
            tags=args.get("tags"),
            tracks=args.get("tracks"),
            sources=args.get("sources"),
            claims=args.get("claims"),
            conflicts=args.get("conflicts"),
            gaps=args.get("gaps"),
        )
        _decorate_bundle(bundle)
        s = bundle["session"]
        t = bundle["telemetry"]
        summary = (
            f"Recorded dossier {s['id']} (Grade {s['evidence_grade']}, {s['confidence']}% confidence, "
            f"{t['primary_ratio_pct']}% primary sources, {t['verified_claims']}/{t['claim_count']} verified claims, "
            f"{t['laundering_flags']} laundering flags, {t['open_gaps']} open gaps)."
        )
        return _json_result({"session_id": s["id"], "bundle": bundle}, summary_text=summary, structured=True)

    if name == "research_ledger_query":
        sid = str(args.get("session_id") or "").strip()
        if sid:
            bundle = _decorate_bundle(research_db.get_session_bundle(conn, sid))
            return _json_result({"bundle": bundle}, structured=True)
        res = research_db.query_sessions(
            conn,
            query=str(args.get("query") or ""),
            workspace=str(args.get("workspace") or ""),
            status=str(args.get("status") or ""),
            tier=str(args.get("tier") or ""),
            mode=str(args.get("mode") or ""),
            uncommitted_only=bool(args.get("uncommitted_only", False)),
            limit=int(args.get("limit", 20)),
        )
        out: Dict[str, Any] = {"total": res["total"], "items": res["items"]}
        if bool(args.get("include_stats", True)):
            out["stats"] = research_db.get_research_analytics(conn)
        return _json_result(out, structured=True)

    if name == "research_dossier_update":
        bundle = research_db.update_dossier_lifecycle(
            conn,
            session_id=str(args["session_id"]),
            status=args.get("status"),
            cortex_logged=args.get("cortex_logged"),
            cortex_memory_id=args.get("cortex_memory_id"),
            council_session_id=args.get("council_session_id"),
            artifact_path=args.get("artifact_path"),
            notes=args.get("notes"),
            gap_id=args.get("gap_id"),
            gap_status=args.get("gap_status"),
            claim_id=args.get("claim_id"),
            claim_verification=args.get("claim_verification"),
        )
        _decorate_bundle(bundle)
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
        )
        return _json_result(payload, structured=True)

    if name == "research_ui_session":
        bundle = _decorate_bundle(research_db.get_session_bundle(conn, str(args["session_id"])))
        return _json_result({"bundle": bundle, "stats": research_db.get_research_analytics(conn)}, structured=True)

    if name == "research_ui_search":
        res = research_db.query_sessions(
            conn,
            query=str(args.get("query") or ""),
            workspace=str(args.get("workspace") or ""),
            status=str(args.get("status") or ""),
            tier=str(args.get("tier") or ""),
            mode=str(args.get("mode") or ""),
            uncommitted_only=bool(args.get("uncommitted_only", False)),
            limit=int(args.get("limit", 40)),
        )
        return _json_result(res, structured=True)

    if name == "research_ui_mutate":
        action = str(args.get("action") or "")
        sid = str(args.get("session_id") or "")
        if action == "update_gap":
            bundle = _decorate_bundle(
                research_db.update_dossier_lifecycle(
                    conn,
                    session_id=sid,
                    gap_id=int(args["gap_id"]),
                    gap_status=str(args["gap_status"]),
                )
            )
            return _json_result({"bundle": bundle, "stats": research_db.get_research_analytics(conn)}, structured=True)
        if action == "update_claim":
            bundle = _decorate_bundle(
                research_db.update_dossier_lifecycle(
                    conn,
                    session_id=sid,
                    claim_id=int(args["claim_id"]),
                    claim_verification=str(args["claim_verification"]),
                )
            )
            return _json_result({"bundle": bundle, "stats": research_db.get_research_analytics(conn)}, structured=True)
        if action == "update_session":
            bundle = _decorate_bundle(
                research_db.update_dossier_lifecycle(
                    conn,
                    session_id=sid,
                    status=args.get("status"),
                    notes=args.get("notes"),
                )
            )
            return _json_result({"bundle": bundle, "stats": research_db.get_research_analytics(conn)}, structured=True)
        if action == "delete_session":
            ok = research_db.delete_session(conn, sid)
            return _json_result({"deleted": ok, "stats": research_db.get_research_analytics(conn)}, structured=True)
        raise ValueError(f"Unsupported mutation action: {action}")

    if name == "research_ui_read_artifact":
        bundle = research_db.get_session_bundle(conn, str(args["session_id"]))
        ap = str(bundle["session"].get("artifact_path") or "").strip()
        if not ap:
            return _json_result({"exists": False, "resolved_path": "", "file_uri": "", "content": ""}, structured=True)
        p = Path(ap).expanduser().resolve()
        if not p.is_file() or p.suffix.lower() not in (".md", ".markdown", ".txt"):
            return _json_result({"exists": False, "resolved_path": str(p), "file_uri": "", "content": ""}, structured=True)
        content = p.read_text(encoding="utf-8", errors="replace")[:240_000]
        return _json_result(
            {"exists": True, "resolved_path": str(p), "file_uri": p.as_uri(), "content": content},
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
    conn = research_db.connect_db(db_path)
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
                        "Deep Research & Evidence Ledger: track live subscription-only multi-agent research "
                        "investigations, scout/skeptic/auditor tracks, primary-source provenance, claim "
                        "verification & anti-laundering audits, contradictions, unresolved gaps, and open "
                        "the tactical Research Ledger HUD via open_research_hub."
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
                            "name": "Deep Research & Evidence Ledger",
                            "description": "Tactical multi-agent research observatory: live 5-stage pipeline HUD, SVG scout/skeptic/auditor track topology, claim verification & laundering audit matrix, primary-source provenance table, contradiction & gap tracker, FTS5 archive, and source-hygiene analytics.",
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
    parser = argparse.ArgumentParser(description="Deep Research & Evidence Ledger MCP Server.")
    parser.add_argument("--db", default=None, help="Optional override path for SQLite ledger.db.")
    ns = parser.parse_args()
    serve_stdio(Path(ns.db).expanduser().resolve() if ns.db else None)
