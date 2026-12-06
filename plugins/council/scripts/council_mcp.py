#!/usr/bin/env python3
"""
Executive Council & Decision Ledger — MCP Server + SEP-1865 MCP App.
Pure Python 3.9+ stdlib (zero pip dependencies). Works on Windows 11, macOS, and Linux.
Hot-reloads scripts/council_ui.html on every resources/read.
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

import council_db  # noqa: E402

SERVER_NAME = "council-ledger"
SERVER_VERSION = "1.0.0"
APP_URI = "ui://council/ledger.html"
UI_HTML_PATH = Path(os.environ.get("COUNCIL_UI_HTML", str(SCRIPT_DIR / "council_ui.html")))
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}


def load_ui_html() -> str:
    if UI_HTML_PATH.is_file():
        return UI_HTML_PATH.read_text(encoding="utf-8", errors="replace")
    return "<!doctype html><html><body><h3>council_ui.html missing</h3></body></html>"


def _allowed_artifact_roots(extra_roots: Optional[List[Path]] = None) -> List[Path]:
    """Approved root directories for council_ui_read_artifact (hard confinement against traversal)."""
    roots: List[Path] = [
        Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR") or (Path.home() / ".gemini" / "antigravity" / "brain")),
        Path(os.environ.get("ANTIGRAVITY_REPORTS_DIR") or (Path.home() / "Documents" / "Antigravity-Reports")),
        council_db.default_council_dir(),
    ]
    env_extra = os.environ.get("COUNCIL_ALLOWED_ARTIFACT_ROOTS", "").strip()
    if env_extra:
        for seg in env_extra.split(os.pathsep):
            if seg.strip():
                roots.append(Path(seg.strip()))
    if extra_roots:
        roots.extend(extra_roots)
    resolved: List[Path] = []
    for r in roots:
        try:
            resolved.append(r.expanduser().resolve())
        except Exception:
            continue
    return resolved


def safe_artifact_path(path_str: str, extra_roots: Optional[List[Path]] = None) -> Optional[Path]:
    """Resolve an artifact path strictly within approved roots (blocks ../, symlinks out of root, and non-Markdown files)."""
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
    for root in _allowed_artifact_roots(extra_roots):
        try:
            cand.relative_to(root)
            return cand
        except ValueError:
            continue
    return None


def _path_to_file_uri(path_str: str, extra_roots: Optional[List[Path]] = None) -> str:
    safe = safe_artifact_path(path_str, extra_roots=extra_roots)
    if safe is None:
        return ""
    try:
        return safe.as_uri()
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


def build_bootstrap_payload(
    conn: sqlite3.Connection,
    *,
    session_id: str = "",
    tab: str = "chamber",
    workspace: str = "",
    default_workspace: str = "",
    extra_artifact_roots: Optional[List[Path]] = None,
) -> Dict[str, Any]:
    stats = council_db.get_calibration_stats(conn)
    recent = council_db.query_sessions(conn, workspace=workspace, limit=50, offset=0)
    active_bundle: Optional[Dict[str, Any]] = None
    target_id = session_id.strip()

    if target_id:
        try:
            active_bundle = council_db.get_session_bundle(conn, target_id)
        except ValueError:
            active_bundle = None

    if active_bundle is None and recent["items"]:
        first_id = str(recent["items"][0]["id"])
        try:
            active_bundle = council_db.get_session_bundle(conn, first_id)
        except Exception:
            active_bundle = None

    if active_bundle and active_bundle.get("session", {}).get("artifact_path"):
        ap = active_bundle["session"]["artifact_path"]
        safe_ap = safe_artifact_path(ap, extra_roots=extra_artifact_roots)
        active_bundle["session"]["artifact_uri"] = safe_ap.as_uri() if safe_ap else ""
        active_bundle["session"]["artifact_exists"] = bool(safe_ap and safe_ap.is_file())

    return {
        "initial_tab": tab if tab in ("chamber", "crossexam", "evidence", "gates", "ledger", "calibration") else "chamber",
        "workspace_context": workspace or default_workspace,
        "stats": stats,
        "recent_sessions": recent["items"],
        "total_sessions": recent["total"],
        "active_bundle": active_bundle,
        "roster": council_db.ROSTER_CATALOG,
    }


SEAT_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "seat_key": {"type": "string", "description": "Canonical seat key: architect, operator, contrarian, auditor, advocate, capital, statutory, security, scientific, strategist."},
        "seat_label": {"type": "string"},
        "seat_kind": {"type": "string", "enum": ["core", "specialist"]},
        "status": {"type": "string", "enum": ["pending", "deliberating", "r1_done", "r2_done", "error"]},
        "r1_stance": {"type": "string", "enum": ["APPROVE", "APPROVE_WITH_GATES", "REJECT", "PIVOT", "DEFER_FOR_TEST", "SPLIT"]},
        "r1_confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "r1_thesis": {"type": "string"},
        "r1_brief_md": {"type": "string"},
        "r1_assumptions": {"type": "array", "items": {"type": "string"}},
        "r1_premortem": {"type": "string"},
        "r1_evidence": {"type": "array", "items": {"type": "string"}},
        "r2_stance": {"type": "string", "enum": ["APPROVE", "APPROVE_WITH_GATES", "REJECT", "PIVOT", "DEFER_FOR_TEST", "SPLIT"]},
        "r2_confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "r2_strongest_attack": {"type": "string"},
        "r2_concession": {"type": "string"},
        "r2_flip_condition": {"type": "string"},
        "r2_brief_md": {"type": "string"},
    },
    "required": ["seat_key"],
}

EVIDENCE_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "source_kind": {"type": "string", "enum": ["cortex", "local_code", "deep_research", "tie_breaker", "user_constraint"]},
        "title": {"type": "string"},
        "claim": {"type": "string"},
        "verification": {"type": "string", "enum": ["verified", "partial", "contested", "unverified"]},
        "citation": {"type": "string"},
    },
    "required": ["title", "claim"],
}

FAULT_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "topic": {"type": "string"},
        "side_a_seats": {"type": "string"},
        "side_a_position": {"type": "string"},
        "side_b_seats": {"type": "string"},
        "side_b_position": {"type": "string"},
        "arbiter_ruling": {"type": "string"},
        "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
        "resolved": {"type": "boolean"},
    },
    "required": ["topic", "arbiter_ruling"],
}

GATE_INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["premortem", "kill_criterion", "go_gate", "dissent_trigger"]},
        "owner_seat": {"type": "string"},
        "condition_text": {"type": "string"},
        "mitigation_text": {"type": "string"},
        "status": {"type": "string", "enum": ["armed", "passed", "triggered", "mitigated"]},
    },
    "required": ["condition_text"],
}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "open_council_hub",
        "description": (
            "Open or live-refresh the tactical Executive Council & Decision Ledger MCP App UI in the side pane "
            "or full-page sidebar: live deliberation pipeline telemetry, interactive seat belief-delta diagram, "
            "R1->R2 cross-examination diff, Phase 0 evidence dossier, armed pre-mortem/kill-criteria gates, "
            "FTS5 Decision Ledger archive, calibration analytics, and 1-click Cortex Memory commit trigger."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Optional Council session ID (e.g. CNL-20261206-A1B2) to focus."},
                "tab": {
                    "type": "string",
                    "enum": ["chamber", "crossexam", "evidence", "gates", "ledger", "calibration"],
                    "description": "Optional initial view tab (default: chamber).",
                },
                "workspace": {"type": "string", "description": "Optional workspace filter."},
            },
        },
        "_meta": {
            "antigravity/alwaysLoad": True,
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Council Ledger"},
                    {"type": "global", "title": "Council Ledger"},
                ]
            },
        },
    },
    {
        "name": "council_session_upsert",
        "description": (
            "Create or live-update an Executive Council deliberation session in the Decision Ledger SQLite DB. "
            "Call at the start of every /council convening (and between Phase 0, R1, Tie-Breaker, and R2) "
            "so the tactical Council Ledger HUD displays live progress, seats, and shared evidence."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Existing session ID to update (omit to auto-generate a new CNL-... ID)."},
                "title": {"type": "string", "description": "Concise decision headline."},
                "question": {"type": "string", "description": "Full decision framing or prompt."},
                "workspace": {"type": "string", "description": "Optional repository or project name."},
                "tier": {"type": "string", "enum": ["quick", "deep", "swarm"], "default": "deep"},
                "engine": {"type": "string", "enum": ["run_workflow", "swarm", "hybrid"]},
                "phase": {
                    "type": "string",
                    "enum": ["convened", "phase0_evidence", "round1_blind", "tie_breaker", "round2_crossexam", "arbiter_synthesis", "decided", "archived"],
                },
                "status": {"type": "string", "enum": ["active", "decided", "revisit_due", "reversed", "superseded", "archived"]},
                "door_type": {"type": "string", "enum": ["type1_irreversible", "type2_reversible", "hybrid"]},
                "model_policy": {"type": "string", "default": "inherit", "description": "Model policy used (default 'inherit' for user-selected model)."},
                "conversation_id": {"type": "string"},
                "tags": {"type": "string", "description": "Comma-separated tags."},
                "seats": {"type": "array", "items": SEAT_INPUT_SCHEMA, "description": "Seats to initialize or update with R1/R2 telemetry."},
                "evidence": {"type": "array", "items": EVIDENCE_INPUT_SCHEMA, "description": "Phase 0 or tie-breaker evidence items to attach."},
                "replace_evidence": {"type": "boolean", "default": False},
            },
        },
        "_meta": {"antigravity/alwaysLoad": True, "ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "council_record_verdict",
        "description": (
            "Atomically record a completed Executive Council Lead Arbiter ruling into the Decision Ledger: "
            "verdict stance, calibrated confidence, consensus ratio, Type 1/2 door classification, runner-up steelman, "
            "all counselor R1->R2 briefs, fault-line rulings, pre-mortem & kill-criteria gates, execution plan, "
            "and Markdown Decision Artifact path. Leaves cortex_logged=false until explicitly approved by the user."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "title": {"type": "string"},
                "verdict_headline": {"type": "string", "description": "Crisp 1-sentence bottom-line ruling."},
                "verdict_stance": {"type": "string", "enum": ["APPROVE", "APPROVE_WITH_GATES", "REJECT", "PIVOT", "DEFER_FOR_TEST", "SPLIT"]},
                "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
                "consensus_ratio": {"type": "string", "description": "e.g. '5/5', '5/6', '4/5'."},
                "door_type": {"type": "string", "enum": ["type1_irreversible", "type2_reversible", "hybrid"]},
                "runner_up_steelman": {"type": "string", "description": "Strongest case for the rejected alternative and exact reason it lost."},
                "execution_plan_md": {"type": "string", "description": "Concrete Markdown pilot & execution sequence."},
                "artifact_path": {"type": "string", "description": "Absolute path to the generated Markdown Decision Artifact."},
                "review_date": {"type": "string", "description": "ISO YYYY-MM-DD revisit date to audit outcomes/kill-criteria."},
                "tags": {"type": "string"},
                "seats": {"type": "array", "items": SEAT_INPUT_SCHEMA},
                "evidence": {"type": "array", "items": EVIDENCE_INPUT_SCHEMA},
                "fault_lines": {"type": "array", "items": FAULT_INPUT_SCHEMA},
                "kill_criteria": {"type": "array", "items": GATE_INPUT_SCHEMA},
            },
            "required": ["session_id", "verdict_headline", "verdict_stance", "confidence"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "council_ledger_query",
        "description": (
            "Search, filter, or inspect recorded Executive Council deliberations and calibration analytics "
            "from the SQLite FTS5 Decision Ledger."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Optional exact session ID to fetch full bundle."},
                "query": {"type": "string", "description": "Optional FTS5 search query."},
                "workspace": {"type": "string"},
                "status": {"type": "string", "enum": ["active", "decided", "revisit_due", "reversed", "superseded", "archived"]},
                "tier": {"type": "string", "enum": ["quick", "deep", "swarm"]},
                "door_type": {"type": "string", "enum": ["type1_irreversible", "type2_reversible", "hybrid"]},
                "uncommitted_only": {"type": "boolean", "default": False},
                "include_stats": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 20},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "council_decision_update",
        "description": (
            "Update a recorded Council decision's post-verdict lifecycle: mark cortex_logged=true (with cortex_memory_id "
            "after user-approved memory_store), flip a kill-criterion/gate status, record retrospective outcome notes, "
            "or update review_date / decision status."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "status": {"type": "string", "enum": ["active", "decided", "revisit_due", "reversed", "superseded", "archived"]},
                "cortex_logged": {"type": "boolean"},
                "cortex_memory_id": {"type": "integer"},
                "cortex_memory_uuid": {"type": "string"},
                "review_date": {"type": "string"},
                "outcome_notes": {"type": "string"},
                "artifact_path": {"type": "string"},
                "gate_id": {"type": "integer"},
                "gate_uid": {"type": "string"},
                "gate_status": {"type": "string", "enum": ["armed", "passed", "triggered", "mitigated"]},
            },
            "required": ["session_id"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    # ---------------- APP-ONLY UI TOOLS (Hidden from model context!) ----------------
    {
        "name": "council_ui_bootstrap",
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
        "name": "council_ui_session",
        "description": "App-only full session bundle loader.",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": {"type": "string"}},
            "required": ["session_id"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "council_ui_search",
        "description": "App-only FTS5 search and filter across the Decision Ledger.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "workspace": {"type": "string", "default": ""},
                "status": {"type": "string", "default": ""},
                "tier": {"type": "string", "default": ""},
                "door_type": {"type": "string", "default": ""},
                "uncommitted_only": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 60},
                "offset": {"type": "integer", "default": 0},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "council_ui_mutate",
        "description": "App-only mutation handler for gates, status, outcome notes, review date, Cortex badge, or session deletion.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["update_gate", "update_session", "delete_session"],
                },
                "session_id": {"type": "string"},
                "gate_id": {"type": "integer"},
                "gate_uid": {"type": "string"},
                "gate_status": {"type": "string"},
                "status": {"type": "string"},
                "review_date": {"type": "string"},
                "outcome_notes": {"type": "string"},
                "cortex_logged": {"type": "boolean"},
                "cortex_memory_id": {"type": "integer"},
                "cortex_memory_uuid": {"type": "string"},
            },
            "required": ["action", "session_id"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "council_ui_read_artifact",
        "description": "App-only safe reader for a Council session's linked Markdown Decision Artifact.",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": {"type": "string"}},
            "required": ["session_id"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]


def _json_result(payload: Any, *, structured: bool = False, summary_text: Optional[str] = None) -> Dict[str, Any]:
    txt = summary_text if summary_text is not None else json.dumps(payload, indent=2, ensure_ascii=False)
    out: Dict[str, Any] = {"content": [{"type": "text", "text": txt}]}
    if structured and isinstance(payload, dict):
        out["structuredContent"] = payload
    return out


def handle_tool(
    name: str,
    args: Dict[str, Any],
    conn: sqlite3.Connection,
    *,
    default_workspace: str = "",
    extra_artifact_roots: Optional[List[Path]] = None,
) -> Dict[str, Any]:
    if name == "open_council_hub":
        sid = str(args.get("session_id") or "").strip()
        tab = str(args.get("tab") or "chamber").strip().lower()
        ws = str(args.get("workspace") or "").strip()
        snap = build_bootstrap_payload(
            conn,
            session_id=sid,
            tab=tab,
            workspace=ws,
            default_workspace=default_workspace,
            extra_artifact_roots=extra_artifact_roots,
        )
        active = snap.get("active_bundle")
        if active:
            s = active["session"]
            t = active["telemetry"]
            summary = (
                f"Council Ledger HUD ready — Session {s['id']} [{s['tier'].upper()} · {s['phase']}] "
                f"\"{s['title']}\" | Stance: {s['verdict_stance'] or 'IN PROGRESS'} ({s['confidence']}%) | "
                f"Seats: {t['seat_count']} | Evidence: {t['evidence_count']} | Gates: {t['gate_count']} | "
                f"Cortex Logged: {'Yes' if s['cortex_logged'] else 'Pending'} | Total Ledger Decisions: {snap['stats']['total_sessions']}"
            )
        else:
            summary = (
                f"Council Ledger HUD ready (0 decisions recorded yet in ledger). "
                f"Use /council or council_session_upsert to convene a deliberation."
            )
        return _json_result(snap, structured=True, summary_text=summary)

    if name == "council_session_upsert":
        ws = args.get("workspace")
        if ws is None and not args.get("session_id"):
            ws = default_workspace
        bundle = council_db.upsert_session(
            conn,
            session_id=args.get("session_id"),
            title=args.get("title"),
            question=args.get("question"),
            workspace=ws,
            tier=args.get("tier"),
            engine=args.get("engine"),
            phase=args.get("phase"),
            status=args.get("status"),
            door_type=args.get("door_type"),
            model_policy=args.get("model_policy"),
            conversation_id=args.get("conversation_id"),
            tags=args.get("tags"),
            seats=args.get("seats"),
            evidence=args.get("evidence"),
            replace_evidence=bool(args.get("replace_evidence", False)),
        )
        s = bundle["session"]
        compact = {
            "session_id": s["id"],
            "title": s["title"],
            "tier": s["tier"],
            "phase": s["phase"],
            "status": s["status"],
            "telemetry": bundle["telemetry"],
        }
        return _json_result(compact, structured=True)

    if name == "council_record_verdict":
        bundle = council_db.record_verdict(
            conn,
            session_id=str(args["session_id"]),
            title=args.get("title"),
            verdict_headline=str(args["verdict_headline"]),
            verdict_stance=str(args["verdict_stance"]),
            confidence=int(args["confidence"]),
            consensus_ratio=str(args.get("consensus_ratio") or ""),
            door_type=args.get("door_type"),
            runner_up_steelman=str(args.get("runner_up_steelman") or ""),
            execution_plan_md=str(args.get("execution_plan_md") or ""),
            artifact_path=str(args.get("artifact_path") or ""),
            review_date=str(args.get("review_date") or ""),
            tags=args.get("tags"),
            seats=args.get("seats"),
            evidence=args.get("evidence"),
            fault_lines=args.get("fault_lines"),
            kill_criteria=args.get("kill_criteria"),
        )
        s = bundle["session"]
        compact = {
            "session_id": s["id"],
            "title": s["title"],
            "verdict_stance": s["verdict_stance"],
            "confidence": s["confidence"],
            "consensus_ratio": s["consensus_ratio"],
            "door_type": s["door_type"],
            "artifact_path": s["artifact_path"],
            "cortex_logged": s["cortex_logged"],
            "telemetry": bundle["telemetry"],
        }
        return _json_result(compact, structured=True)

    if name == "council_ledger_query":
        sid = str(args.get("session_id") or "").strip()
        if sid:
            bundle = council_db.get_session_bundle(conn, sid)
            return _json_result(bundle, structured=True)
        res = council_db.query_sessions(
            conn,
            query=str(args.get("query") or ""),
            workspace=str(args.get("workspace") or ""),
            status=str(args.get("status") or ""),
            tier=str(args.get("tier") or ""),
            door_type=str(args.get("door_type") or ""),
            uncommitted_only=bool(args.get("uncommitted_only", False)),
            limit=int(args.get("limit", 20)),
        )
        if args.get("include_stats", True):
            res["stats"] = council_db.get_calibration_stats(conn)
        return _json_result(res, structured=True)

    if name == "council_decision_update":
        bundle = council_db.update_decision(
            conn,
            session_id=str(args["session_id"]),
            status=args.get("status"),
            cortex_logged=args.get("cortex_logged"),
            cortex_memory_id=args.get("cortex_memory_id"),
            cortex_memory_uuid=args.get("cortex_memory_uuid"),
            review_date=args.get("review_date"),
            outcome_notes=args.get("outcome_notes"),
            artifact_path=args.get("artifact_path"),
            gate_id=args.get("gate_id"),
            gate_uid=args.get("gate_uid"),
            gate_status=args.get("gate_status"),
        )
        return _json_result(
            {
                "session_id": bundle["session"]["id"],
                "status": bundle["session"]["status"],
                "cortex_logged": bundle["session"]["cortex_logged"],
                "cortex_memory_id": bundle["session"]["cortex_memory_id"],
                "cortex_memory_uuid": bundle["session"].get("cortex_memory_uuid", ""),
                "review_date": bundle["session"]["review_date"],
                "telemetry": bundle["telemetry"],
            },
            structured=True,
        )

    # ---- App-only handlers ----
    if name == "council_ui_bootstrap":
        snap = build_bootstrap_payload(
            conn,
            session_id=str(args.get("session_id") or ""),
            workspace=str(args.get("workspace") or ""),
            default_workspace=default_workspace,
            extra_artifact_roots=extra_artifact_roots,
        )
        return _json_result(snap, structured=True)

    if name == "council_ui_session":
        bundle = council_db.get_session_bundle(conn, str(args["session_id"]))
        ap = bundle["session"].get("artifact_path") or ""
        safe_ap = safe_artifact_path(ap, extra_roots=extra_artifact_roots)
        bundle["session"]["artifact_uri"] = safe_ap.as_uri() if safe_ap else ""
        bundle["session"]["artifact_exists"] = bool(safe_ap and safe_ap.is_file())
        return _json_result(bundle, structured=True)

    if name == "council_ui_search":
        res = council_db.query_sessions(
            conn,
            query=str(args.get("query") or ""),
            workspace=str(args.get("workspace") or ""),
            status=str(args.get("status") or ""),
            tier=str(args.get("tier") or ""),
            door_type=str(args.get("door_type") or ""),
            uncommitted_only=bool(args.get("uncommitted_only", False)),
            limit=int(args.get("limit", 60)),
            offset=int(args.get("offset", 0)),
        )
        return _json_result(res, structured=True)

    if name == "council_ui_mutate":
        action = str(args["action"])
        sid = str(args["session_id"])
        if action == "delete_session":
            deleted = council_db.delete_session(conn, sid)
            return _json_result({"deleted": deleted, "session_id": sid, "stats": council_db.get_calibration_stats(conn)}, structured=True)
        if action == "update_gate":
            bundle = council_db.update_decision(
                conn,
                session_id=sid,
                gate_id=int(args["gate_id"]) if args.get("gate_id") is not None else None,
                gate_uid=args.get("gate_uid"),
                gate_status=str(args["gate_status"]),
            )
            return _json_result({"bundle": bundle, "stats": council_db.get_calibration_stats(conn)}, structured=True)
        if action == "update_session":
            bundle = council_db.update_decision(
                conn,
                session_id=sid,
                status=args.get("status"),
                review_date=args.get("review_date"),
                outcome_notes=args.get("outcome_notes"),
                cortex_logged=args.get("cortex_logged"),
                cortex_memory_id=args.get("cortex_memory_id"),
                cortex_memory_uuid=args.get("cortex_memory_uuid"),
            )
            return _json_result({"bundle": bundle, "stats": council_db.get_calibration_stats(conn)}, structured=True)
        raise ValueError(f"Unsupported mutation action: {action}")

    if name == "council_ui_read_artifact":
        bundle = council_db.get_session_bundle(conn, str(args["session_id"]))
        ap = str(bundle["session"].get("artifact_path") or "").strip()
        if not ap:
            return _json_result({"exists": False, "resolved_path": "", "file_uri": "", "content": ""}, structured=True)
        p = safe_artifact_path(ap, extra_roots=extra_artifact_roots)
        if p is None:
            return _json_result(
                {"exists": False, "rejected": True, "reason": "path_outside_allowed_roots", "resolved_path": "", "file_uri": "", "content": ""},
                structured=True,
            )
        if not p.is_file():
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
    conn = council_db.connect_db(db_path)
    extra_artifact_roots = [db_path.parent] if db_path is not None else None
    client_supports_roots = False
    roots_req_seq = 0
    default_workspace = ""

    def _request_roots(use_cl: bool) -> None:
        nonlocal roots_req_seq
        roots_req_seq += 1
        _write_msg({"jsonrpc": "2.0", "id": f"council-roots-{roots_req_seq}", "method": "roots/list", "params": {}}, use_cl)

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
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {council_db.redact_secrets(str(exc))}"}}, use_cl)
            continue

        if not isinstance(msg, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, use_cl)
            continue

        method = msg.get("method")
        req_id = msg.get("id")

        if method is None and ("result" in msg or "error" in msg):
            if str(req_id or "").startswith("council-roots-") and isinstance(msg.get("result"), dict):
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
                        "Executive Council & Decision Ledger: track live multi-agent council deliberations, "
                        "R1->R2 belief-shift telemetry, Phase 0 evidence dossiers, fault-line rulings, "
                        "pre-mortem kill criteria, and open the tactical Decision Ledger HUD via open_council_hub."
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
                        extra_artifact_roots=extra_artifact_roots,
                    )
                except Exception as exc:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    safe_err = council_db.redact_secrets(str(exc))
                    result = {"content": [{"type": "text", "text": f"Error: {safe_err}"}], "isError": True}
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Executive Council & Decision Ledger",
                            "description": "Tactical multi-agent deliberation observatory: live pipeline HUD, belief-delta seat topology, cross-examination diff, evidence dossier, interactive kill-criteria gates, FTS5 ledger archive, and calibration telemetry.",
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
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": council_db.redact_secrets(str(exc))}}, use_cl)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Executive Council & Decision Ledger MCP Server.")
    parser.add_argument("--db", default=None, help="Optional override path for SQLite ledger.db.")
    ns = parser.parse_args()
    serve_stdio(Path(ns.db).expanduser().resolve() if ns.db else None)
