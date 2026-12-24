#!/usr/bin/env python3
"""
Command Deck v3.1 (#2) — Cache-Bust Forensics & Empirical "When-to-/handoff" Knee Detector.

Pure Python 3.9+ stdlib.
Deterministically classifies every mid-thread zero-cache bust (`step_index > 1, cache_read == 0`)
in `~/.config/command-deck/analytics.db` by inspecting the immediately preceding step in the same
conversation:
  1. ttl_idle_gap    — gap > 300s (5-minute prompt cache TTL expired)
  2. model_switch    — model changed mid-thread (`prev.model != cur.model`)
  3. post_compaction — previous step was `CHECKPOINT` or context dropped > 40%
  4. prefix_mutation — <=300s, same model, no compaction (system prompt / MCP / rule drift)
  5. unknown_cold    — missing prior turn

Computes per-workspace Context Decay Knees (cache hit %, fresh-input burn, and bust rate across
context depth bands: <50K, 50-100K, 100-150K, 150-200K, 200K+) to emit empirical `/handoff`
threshold recommendations. Uses an mtime_ns + WAL disk cache for <2ms warm reads.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import burn_telemetry as token_mod  # noqa: E402

DEPTH_BANDS: List[Tuple[str, int, int]] = [
    ("<50K", 0, 50_000),
    ("50-100K", 50_000, 100_000),
    ("100-150K", 100_000, 150_000),
    ("150-200K", 150_000, 200_000),
    ("200K+", 200_000, 10_000_000),
]


def _parse_ts_epoch(ts: str) -> Optional[float]:
    s = str(ts or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _db_sig(db_path: Path) -> str:
    parts = []
    for p in (db_path, Path(str(db_path) + "-wal")):
        try:
            st = p.stat()
            parts.append(f"{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append("0:0")
    return "|".join(parts)


def compute_cache_forensics(
    *,
    db_path: Optional[Path] = None,
    days: int = 30,
    min_bust_input: int = 10_000,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """Run deterministic Cache-Bust Autopsy + Per-Workspace Context Decay Knee analysis."""
    dbp = db_path or token_mod.ANALYTICS_DB
    if not dbp.is_file():
        return {
            "totalBusts": 0,
            "wastedFreshTokens": 0,
            "byCause": [],
            "depthCurve": [],
            "workspaceKnees": [],
            "headline": "No token telemetry database found yet.",
        }

    cache_fp = dbp.parent / ".cache_forensics_cache.json"
    sig = f"{_db_sig(dbp)}|d={days}|m={min_bust_input}"
    if use_cache and db_path is None and cache_fp.is_file():
        try:
            cached = json.loads(cache_fp.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("sig") == sig and isinstance(cached.get("data"), dict):
                return cached["data"]
        except Exception:
            pass

    conn = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True, timeout=5.0)
    try:
        # Load workspace mapping from token_sessions if present
        ws_by_conv: Dict[str, str] = {}
        try:
            for cid, ws in conn.execute("SELECT conversation_id, workspace FROM token_sessions").fetchall():
                ws_by_conv[str(cid)] = str(ws or "general") or "general"
        except sqlite3.OperationalError:
            pass

        cutoff_sql = ""
        params: List[Any] = []
        if days > 0:
            cutoff_ts = datetime.fromtimestamp(time.time() - days * 86400, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            cutoff_sql = "WHERE ts >= ?"
            params.append(cutoff_ts)

        # Check available columns gracefully (supports minimal test fixtures too)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(token_events)").fetchall()}
        has_stype = "step_type" in cols
        has_ts = "ts" in cols
        has_tc = "tool_calls_count" in cols

        sel = (
            "SELECT conversation_id, step_index, "
            + ("step_type" if has_stype else "'PLANNER_RESPONSE'") + ", "
            + "model, input_tokens, cache_read_tokens, output_tokens, "
            + ("tool_calls_count" if has_tc else "0") + ", "
            + ("ts" if has_ts else "''")
            + f" FROM token_events {cutoff_sql} ORDER BY conversation_id ASC, step_index ASC"
        )
        rows = conn.execute(sel, params).fetchall() if cols else []  # no token scan has run yet
    finally:
        conn.close()

    causes: Dict[str, Dict[str, Any]] = {
        "ttl_idle_gap": {"cause": "ttl_idle_gap", "label": "5m+ Cache TTL Idle Gap", "count": 0, "freshTokens": 0},
        "model_switch": {"cause": "model_switch", "label": "Mid-Thread Model Switch", "count": 0, "freshTokens": 0},
        "post_compaction": {"cause": "post_compaction", "label": "Post-Compaction Reset", "count": 0, "freshTokens": 0},
        "prefix_mutation": {"cause": "prefix_mutation", "label": "Prefix / MCP / Rule Mutation", "count": 0, "freshTokens": 0},
        "unknown_cold": {"cause": "unknown_cold", "label": "Cold / Unpaired Turn", "count": 0, "freshTokens": 0},
    }

    # Global depth curve & per-workspace depth buckets
    global_bands: Dict[str, Dict[str, int]] = {
        b[0]: {"calls": 0, "busts": 0, "fresh": 0, "cache": 0, "out": 0} for b in DEPTH_BANDS
    }
    ws_bands: Dict[str, Dict[str, Dict[str, int]]] = defaultdict(
        lambda: {b[0]: {"calls": 0, "busts": 0, "fresh": 0, "cache": 0, "sessions": 0} for b in DEPTH_BANDS}
    )
    ws_convs: Dict[str, set] = defaultdict(set)

    prev_by_conv: Dict[str, Tuple[int, str, str, int, Optional[float]]] = {}
    total_busts = 0
    wasted_fresh = 0

    for cid, step_idx, stype, mod, inp, cr, ou, _tc, ts in rows:
        cid_s = str(cid)
        step_i = int(step_idx or 0)
        stype_s = str(stype or "PLANNER_RESPONSE")
        mod_s = str(mod or "")
        inp_i = int(inp or 0)
        cr_i = int(cr or 0)
        ou_i = int(ou or 0)
        ctx = inp_i + cr_i
        ep = _parse_ts_epoch(ts) if ts else None
        ws = ws_by_conv.get(cid_s, "general")
        ws_convs[ws].add(cid_s)

        prev = prev_by_conv.get(cid_s)
        is_bust = (step_i > 1) and (cr_i == 0) and (inp_i >= min_bust_input) and (stype_s != "CHECKPOINT")

        if is_bust:
            total_busts += 1
            wasted_fresh += inp_i
            if prev is None:
                ck = "unknown_cold"
            else:
                _p_step, p_stype, p_mod, p_ctx, p_ep = prev
                dt = (ep - p_ep) if (ep is not None and p_ep is not None and ep >= p_ep) else None
                if p_stype == "CHECKPOINT" or (p_ctx > 40_000 and ctx < p_ctx * 0.6):
                    ck = "post_compaction"
                elif p_mod and mod_s and p_mod != mod_s:
                    ck = "model_switch"
                elif dt is not None and dt > 300.0:
                    ck = "ttl_idle_gap"
                else:
                    ck = "prefix_mutation"
            causes[ck]["count"] += 1
            causes[ck]["freshTokens"] += inp_i

        # Record depth-band telemetry
        for blabel, bmin, bmax in DEPTH_BANDS:
            if bmin <= ctx < bmax:
                gb = global_bands[blabel]
                gb["calls"] += 1
                gb["fresh"] += inp_i
                gb["cache"] += cr_i
                gb["out"] += ou_i
                if is_bust:
                    gb["busts"] += 1
                wb = ws_bands[ws][blabel]
                wb["calls"] += 1
                wb["fresh"] += inp_i
                wb["cache"] += cr_i
                if is_bust:
                    wb["busts"] += 1
                break

        prev_by_conv[cid_s] = (step_i, stype_s, mod_s, ctx, ep)

    by_cause = sorted(
        [
            {
                **c,
                "sharePct": round((c["count"] / max(1, total_busts)) * 100.0, 1) if total_busts else 0.0,
            }
            for c in causes.values()
            if c["count"] > 0
        ],
        key=lambda x: (-x["freshTokens"], -x["count"]),
    )

    depth_curve = []
    for blabel, _bmin, _bmax in DEPTH_BANDS:
        gb = global_bands[blabel]
        denom = gb["fresh"] + gb["cache"]
        hit_pct = round((gb["cache"] / denom) * 100.0, 1) if denom > 0 else 0.0
        bust_rate = round((gb["busts"] / max(1, gb["calls"])) * 100.0, 2) if gb["calls"] else 0.0
        depth_curve.append({
            "band": blabel,
            "calls": gb["calls"],
            "busts": gb["busts"],
            "bustRatePct": bust_rate,
            "cacheHitPct": hit_pct,
            "freshTokens": gb["fresh"],
        })

    # Compute per-workspace empirical `/handoff` knee
    ws_knees: List[Dict[str, Any]] = []
    band_thresholds = {"<50K": 50_000, "50-100K": 100_000, "100-150K": 140_000, "150-200K": 160_000, "200K+": 180_000}
    for ws, bmap in ws_bands.items():
        tot_calls = sum(v["calls"] for v in bmap.values())
        if tot_calls < 8:
            continue
        tot_busts = sum(v["busts"] for v in bmap.values())
        base_hit = 0.0
        b50 = bmap["50-100K"]
        if (b50["fresh"] + b50["cache"]) > 0:
            base_hit = (b50["cache"] / (b50["fresh"] + b50["cache"])) * 100.0
        else:
            b0 = bmap["<50K"]
            if (b0["fresh"] + b0["cache"]) > 0:
                base_hit = (b0["cache"] / (b0["fresh"] + b0["cache"])) * 100.0

        rec_knee = 180_000
        knee_reason = "Steady cache efficiency up to 180K ctx"
        for blabel in ("100-150K", "150-200K", "200K+"):
            bv = bmap[blabel]
            if bv["calls"] < 4:
                continue
            denom = bv["fresh"] + bv["cache"]
            hit = (bv["cache"] / denom) * 100.0 if denom > 0 else 100.0
            b_rate = (bv["busts"] / max(1, bv["calls"])) * 100.0
            if (base_hit - hit) >= 6.0 or b_rate >= 8.0:
                rec_knee = band_thresholds[blabel]
                knee_reason = f"Cache drops to {hit:.1f}% ({b_rate:.1f}% bust rate) in {blabel}"
                break

        ws_knees.append({
            "workspace": ws,
            "sessions": len(ws_convs[ws]),
            "calls": tot_calls,
            "busts": tot_busts,
            "recommendedHandoffCtx": rec_knee,
            "recommendedHandoffLabel": f"{rec_knee // 1000}K",
            "reason": knee_reason,
        })
    ws_knees.sort(key=lambda x: (-x["busts"], -x["calls"]))

    top_cause = by_cause[0]["label"] if by_cause else "none"
    headline = (
        f"{total_busts} mid-thread zero-cache busts ({round(wasted_fresh / 1e6, 1)}M fresh tok); "
        f"top cause: {top_cause}."
        if total_busts
        else "Zero mid-thread cache busts in window."
    )

    result = {
        "days": days,
        "totalBusts": total_busts,
        "wastedFreshTokens": wasted_fresh,
        "headline": headline,
        "byCause": by_cause,
        "depthCurve": depth_curve,
        "workspaceKnees": ws_knees[:10],
    }

    if use_cache and db_path is None:
        try:
            tmp = cache_fp.with_name(f".cache_forensics.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"sig": sig, "data": result}, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, cache_fp)
        except Exception:
            pass
    return result
