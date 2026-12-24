#!/usr/bin/env python3
"""
Command Deck v3.0 — Deterministic Telemetry Insights & Gemini Telemetry Synthesis.

Pure Python 3.9+ stdlib.
Runs 4 zero-PII SQL detectors against token_burn.db & analytics.db:
  1. cacheBustCulprits    — Top sessions with mid-thread zero-cache busts (cache_read == 0 after turn 1)
  2. coldStartBloat       — Empirical Turn-1 p50/p90 fresh input tokens vs 35K budget
  3. subagentRoi          — Subagent invocation share + M#11569 verification (0 post-2026-12-20 browser calls)
  4. modelTierRightSizing — Neon vs Helium vs Flash call/token share and cache hit rates

Optionally passes the compact (<2KB) aggregate digest to detached `$0` `agy_worker.py`
to synthesize executive prescriptions (`~/.config/command-deck/telemetry_synthesis.json`, 0600).
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_worker  # noqa: E402
import burn_telemetry as token_mod  # noqa: E402
import command_deck_analytics as analytics_mod  # noqa: E402

SYNTHESIS_JOB_PATH = analytics_mod.DATA_DIR / "telemetry_synthesis.json"


def compute_deterministic_digest(
    *,
    token_db: Optional[Path] = None,
    analytics_db: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compute all 4 zero-PII deterministic telemetry detectors in <30ms."""
    tdb = token_db or token_mod.ANALYTICS_DB
    adb = analytics_db or analytics_mod.ANALYTICS_DB

    cache_bust_culprits: List[Dict[str, Any]] = []
    cold_start_bloat: Dict[str, Any] = {"sessionsMeasured": 0, "turn1P50": 0, "turn1P90": 0, "overTarget35k": 0}
    model_tier_sizing: List[Dict[str, Any]] = []
    subagent_roi: Dict[str, Any] = {"totalSubagentCalls": 0, "byAgent": [], "post20261220BrowserSubagentCalls": 0, "m11569Compliant": True}

    if tdb.is_file():
        try:
            conn = sqlite3.connect(f"file:{tdb}?mode=ro", uri=True)
            # 1. Cache-bust culprits (turn > 1 with cache_read == 0 and input >= 15000)
            try:
                rows = conn.execute(
                    """
                    SELECT conversation_id, COUNT(*) AS busts, SUM(input_tokens) AS wasted_in
                    FROM token_events
                    WHERE step_index > 1 AND cache_read_tokens = 0 AND input_tokens >= 15000
                    GROUP BY conversation_id
                    ORDER BY wasted_in DESC
                    LIMIT 8
                    """
                ).fetchall()
                for cid, busts, wasted in rows:
                    cache_bust_culprits.append({
                        "conversationId": str(cid)[:12],
                        "zeroCacheBusts": int(busts or 0),
                        "freshInputTokens": int(wasted or 0),
                    })
            except sqlite3.OperationalError:
                pass

            # 2. Cold-start Turn-1 fresh input distribution
            try:
                t1_vals = [
                    int(r[0])
                    for r in conn.execute(
                        "SELECT input_tokens + cache_read_tokens FROM token_events WHERE step_index = 1 AND (input_tokens + cache_read_tokens) > 0 ORDER BY 1"
                    ).fetchall()
                ]
                if t1_vals:
                    cold_start_bloat = {
                        "sessionsMeasured": len(t1_vals),
                        "turn1P50": t1_vals[len(t1_vals) // 2],
                        "turn1P90": t1_vals[int(len(t1_vals) * 0.9)],
                        "overTarget35k": sum(1 for v in t1_vals if v > 35_000),
                    }
            except sqlite3.OperationalError:
                pass

            # 4. Model tier right-sizing
            try:
                mrows = conn.execute(
                    """
                    SELECT model, COUNT(*) AS calls,
                           SUM(input_tokens + output_tokens + cache_read_tokens) AS tot,
                           SUM(cache_read_tokens) AS cr,
                           SUM(input_tokens) AS inp
                    FROM token_events
                    GROUP BY model
                    ORDER BY tot DESC
                    LIMIT 10
                    """
                ).fetchall()
                for mod_name, calls, tot, cr, inp in mrows:
                    tot_i = int(tot or 0)
                    denom = int(cr or 0) + int(inp or 0)
                    hit_pct = round((int(cr or 0) / denom) * 100.0, 1) if denom > 0 else 0.0
                    model_tier_sizing.append({
                        "model": str(mod_name or "unknown"),
                        "calls": int(calls or 0),
                        "totalTokens": tot_i,
                        "cacheHitPct": hit_pct,
                    })
            except sqlite3.OperationalError:
                pass
            conn.close()
        except Exception:
            pass

    # 3. Subagent ROI + M#11569 compliance verification from analytics.db
    if adb.is_file():
        try:
            conn = sqlite3.connect(f"file:{adb}?mode=ro", uri=True)
            try:
                arows = conn.execute(
                    """
                    SELECT name, COUNT(*) AS uses
                    FROM usage_events
                    WHERE kind = 'subagent'
                    GROUP BY name
                    ORDER BY uses DESC
                    LIMIT 12
                    """
                ).fetchall()
                by_ag = [{"agent": str(r[0]), "calls": int(r[1] or 0)} for r in arows]
                tot_sub = sum(x["calls"] for x in by_ag)
                b_row = conn.execute(
                    """
                    SELECT COUNT(*) FROM usage_events
                    WHERE kind = 'subagent' AND LOWER(name) = 'browser' AND ts >= '2026-12-20T00:00:00'
                    """
                ).fetchone()
                post_b = int(b_row[0] or 0) if b_row else 0
                subagent_roi = {
                    "totalSubagentCalls": tot_sub,
                    "byAgent": by_ag,
                    "post20261220BrowserSubagentCalls": post_b,
                    "m11569Compliant": post_b == 0,
                }
            except sqlite3.OperationalError:
                pass
            conn.close()
        except Exception:
            pass

    return {
        "cacheBustCulprits": cache_bust_culprits,
        "coldStartBloat": cold_start_bloat,
        "subagentRoi": subagent_roi,
        "modelTierRightSizing": model_tier_sizing,
    }


def get_synthesis_status(job_path: Optional[Path] = None) -> Dict[str, Any]:
    st = agy_worker.read_job(job_path or SYNTHESIS_JOB_PATH)
    return st


def start_telemetry_synthesis(
    *,
    force: bool = False,
    model: str = "gemini-helium-high",
    job_path: Optional[Path] = None,
    token_db: Optional[Path] = None,
    analytics_db: Optional[Path] = None,
) -> Dict[str, Any]:
    digest = compute_deterministic_digest(token_db=token_db, analytics_db=analytics_db)
    schema = {
        "type": "object",
        "properties": {
            "headline": {"type": "string"},
            "insights": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                        "evidence": {"type": "string"},
                        "prescription": {"type": "string"},
                    },
                    "required": ["title", "severity", "evidence", "prescription"],
                },
            },
        },
        "required": ["headline", "insights"],
    }
    prompt = (
        "You are Antigravity's Principal Token & Cache Efficiency Analyst.\n"
        "Analyze the 4 deterministic zero-PII telemetry detectors below (cache-bust culprits, Turn-1 cold-start bloat, "
        "subagent ROI & M#11569 compliance, and model-tier right-sizing).\n"
        "Return a crisp executive headline and 3 to 4 quantified, actionable insights matching the JSON schema.\n\n"
        f"TELEMETRY_DIGEST:\n{json.dumps(digest, ensure_ascii=False)}"
    )
    job = agy_worker.start_job(
        "telemetry-synthesis",
        prompt=prompt,
        schema=schema,
        job_path=job_path or SYNTHESIS_JOB_PATH,
        model=model,
        effort="high",
        timeout_s=180,
        force=force,
    )
    job["digest"] = digest
    return job
