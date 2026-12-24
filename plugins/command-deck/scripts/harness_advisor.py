#!/usr/bin/env python3
"""
Command Deck v3.1 (#8) — Cross-Harness Fuel & Routing Advisor (`Antigravity` <-> `Claude Code` <-> `Omni`).

Pure Python 3.9+ stdlib.
Reads live Bitflux fuel caches (`~/.config/bitflux/claude_usage_cache.json`,
`~/.config/bitflux/surplus_budget.json`), `analytics.db`, and Omni runtime in <8ms (pure read-only):
  1. Live Fuel Snapshot: Claude Max 5H/7D remaining %, Tri-Ultra Colab CU pool + burn rate +
     recommended burn slot, Antigravity 24H burn + cache hit %, and Omni 3.8 Live state.
  2. Dynamic "Best Harness Right Now" Matrix across 4 daily workload archetypes weighted by live quota.
  3. Deterministic Heavy-Retry / Single-Harness Audit identifying recent high-call / high-bust
     code sessions that could have benefited from cross-harness `claude-peer` delegation or review.
  4. Optional detached `$0` Gemini Weekly Routing Synthesis (`start_harness_routing_audit`).
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_worker  # noqa: E402
import burn_telemetry as token_mod  # noqa: E402
import command_deck_analytics as analytics_mod  # noqa: E402

BITFLUX_DIR = Path.home() / ".config" / "bitflux"
HARNESS_JOB_PATH = analytics_mod.DATA_DIR / "harness_advisor_job.json"


def _read_json_safe(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _remaining_pct(window_obj: Any) -> float:
    if not isinstance(window_obj, dict):
        return 100.0
    util = window_obj.get("utilization_precise")
    if util is None:
        util = window_obj.get("utilization")
    if util is None:
        return 100.0
    return round(max(0.0, min(100.0, 100.0 - float(util))), 1)


def build_harness_advisor(
    *,
    bitflux_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    burn_rollup: Optional[dict] = None,
    include_heavy_sessions: bool = True,
) -> Dict[str, Any]:
    """Compute <8ms live cross-harness fuel gauges, Best Harness Right Now, and misrouted session audit."""
    bf = bitflux_dir or BITFLUX_DIR
    claude_raw = _read_json_safe(bf / "claude_usage_cache.json")
    surplus_raw = _read_json_safe(bf / "surplus_budget.json")

    craw = claude_raw.get("raw") if isinstance(claude_raw.get("raw"), dict) else {}
    c5h_rem = _remaining_pct(craw.get("five_hour"))
    c7d_rem = _remaining_pct(craw.get("seven_day"))
    c_min_rem = min(c5h_rem, c7d_rem)
    claude_tier = str(claude_raw.get("rate_limit_tier") or claude_raw.get("subscription_type") or "claude-max")
    claude_available = bool(claude_raw)

    colab_cu = round(float(surplus_raw.get("total_balance_cu") or 0.0), 1)
    colab_burn_hr = round(float(surplus_raw.get("live_burn_cu_hr") or 0.0), 2)
    colab_slot = str(surplus_raw.get("recommended_burn_badge") or "U1")
    colab_urgency = str(surplus_raw.get("urgency") or "healthy")

    # Antigravity 24h velocity & cache hit
    br = burn_rollup if isinstance(burn_rollup, dict) else {}
    w24 = (br.get("windows") or {}).get("24h") or {}
    agy_24h_tok = int(w24.get("total") or 0)
    agy_cache_pct = float((br.get("summary") or {}).get("cacheHitPct") or 0.0)

    # Dynamic Best-Harness Routing Matrix
    if claude_available and c_min_rem > 30.0:
        code_pick = "Claude Code (claude-peer)"
        code_reason = f"Claude headroom strong ({c5h_rem:.0f}% 5h / {c7d_rem:.0f}% 7d) — delegate multi-file refactors & adversarial reviews."
        code_badge = "optimal"
    elif claude_available and c_min_rem > 15.0:
        code_pick = "Antigravity + Claude Review"
        code_reason = f"Claude moderate ({c_min_rem:.0f}% min rem) — implement in Antigravity, use claude-peer for final review only."
        code_badge = "balanced"
    else:
        code_pick = "Antigravity (Gemini Neon)"
        code_reason = f"Conserve Claude quota ({c_min_rem:.0f}% min rem) — keep code edits inside Tri-Ultra Antigravity."
        code_badge = "conserve"

    routing_matrix = [
        {
            "workload": "Multi-File Code & Review",
            "recommended": code_pick,
            "badge": code_badge,
            "reason": code_reason,
        },
        {
            "workload": "Deep Research, Fleet & Cloud",
            "recommended": f"Antigravity + Colab ({colab_slot})",
            "badge": "optimal",
            "reason": f"{colab_cu:,.0f} CU available ({colab_burn_hr}/hr live burn · {colab_urgency}); native MCP & Peer Mesh.",
        },
        {
            "workload": "Desktop Vision & Voice Co-Pilot",
            "recommended": "Omni 3.8 Live (SUPER+ALT+D)",
            "badge": "optimal",
            "reason": "Real-time Wayland/CDP visual control + dual-brain Helium delegation ($0 cloud compute).",
        },
        {
            "workload": "System Dictation & Red-Ink Markups",
            "recommended": "Hex STT + Annotate (□ F14)",
            "badge": "optimal",
            "reason": "59-test QuickJS <1ms post-ASR pipeline + multimodal .hexannotation capture bundles.",
        },
    ]

    # Deterministic 14d Heavy-Retry / Single-Harness Session Audit (skipped on Pulse cold open for <2ms latency)
    dbp = db_path or token_mod.ANALYTICS_DB
    heavy_sessions: List[Dict[str, Any]] = []
    if include_heavy_sessions and dbp.is_file():
        try:
            cutoff = datetime.fromtimestamp(time.time() - 14 * 86400, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True, timeout=4.0)
            rows = conn.execute(
                """
                SELECT e.conversation_id,
                       COALESCE(s.workspace, 'general') AS ws,
                       COALESCE(s.title, '') AS title,
                       COUNT(*) AS calls,
                       SUM(CASE WHEN e.step_index > 1 AND e.cache_read_tokens = 0 AND e.input_tokens >= 10000 THEN 1 ELSE 0 END) AS busts,
                       SUM(e.input_tokens + e.output_tokens + e.cache_read_tokens) AS tot
                FROM token_events e
                LEFT JOIN token_sessions s ON s.conversation_id = e.conversation_id
                WHERE e.ts >= ?
                GROUP BY e.conversation_id
                HAVING calls >= 35 OR busts >= 3
                ORDER BY busts DESC, calls DESC
                LIMIT 8
                """,
                (cutoff,),
            ).fetchall()
            conn.close()
            for cid, ws, title, calls, busts, tot in rows:
                heavy_sessions.append({
                    "cid": str(cid)[:12],
                    "workspace": str(ws or "general"),
                    "title": agy_worker.scrub_pii(str(title or f"Session {str(cid)[:8]}"))[:70],
                    "calls": int(calls or 0),
                    "busts": int(busts or 0),
                    "totalTokens": int(tot or 0),
                    "suggestion": "Delegate multi-file edits to claude-peer or split with /handoff" if int(calls or 0) >= 40 else "Run /compact or /handoff before 5m TTL gap",
                })
        except Exception:
            heavy_sessions = []

    return {
        "fuel": {
            "claudeAvailable": claude_available,
            "claudeTier": claude_tier,
            "claude5hRemPct": c5h_rem,
            "claude7dRemPct": c7d_rem,
            "claudeMinRemPct": c_min_rem,
            "claudeBicameralReady": claude_available and c_min_rem > 30.0,
            "colabBalanceCu": colab_cu,
            "colabBurnCuHr": colab_burn_hr,
            "colabRecommendedSlot": colab_slot,
            "colabUrgency": colab_urgency,
            "agy24hTokens": agy_24h_tok,
            "agyCacheHitPct": agy_cache_pct,
        },
        "bestCodeHarness": code_pick,
        "routingMatrix": routing_matrix,
        "heavySessions": heavy_sessions,
        "advisorJob": agy_worker.read_job(HARNESS_JOB_PATH),
    }


def start_harness_routing_audit(
    *,
    force: bool = False,
    model: str = "gemini-helium-high",
    job_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Launch detached `$0` Gemini Cross-Harness Weekly Routing Audit."""
    snap = build_harness_advisor()
    schema = {
        "type": "object",
        "properties": {
            "headline": {"type": "string"},
            "routingScore": {"type": "integer"},
            "recommendations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "harness": {"type": "string"},
                        "shift": {"type": "string"},
                        "expectedGain": {"type": "string"},
                    },
                    "required": ["harness", "shift", "expectedGain"],
                },
            },
        },
        "required": ["headline", "routingScore", "recommendations"],
    }
    prompt = (
        "You are Antigravity's Cross-Harness Orchestration Strategist (Antigravity Tri-Ultra + Claude Max 20x + Omni 3.8 Live).\n"
        "Inspect the live fuel gauges and high-call/high-bust sessions below and return a 0-100 routing efficiency score "
        "plus 3 concrete cross-harness routing shifts to maximize speed and quota balance. Return strict JSON.\n\n"
        f"SNAPSHOT:\n{json.dumps({k: snap[k] for k in ('fuel', 'heavySessions')}, ensure_ascii=False)}"
    )
    return agy_worker.start_job(
        "harness-routing-audit",
        prompt=prompt,
        schema=schema,
        job_path=job_path or HARNESS_JOB_PATH,
        model=model,
        effort="high",
        timeout_s=180,
        force=force,
    )
