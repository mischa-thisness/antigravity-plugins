#!/usr/bin/env python3
"""
Pulse Command Advisor (`pulse_advisor.py`) — Async Subscription-Only Gemini Workflow Coach.

Builds a compact, PII-scrubbed digest (<4 KB) from live Command Deck telemetry:
  - High-explicit unrouted skills (candidates for Auto-Routing)
  - Always-on rule context tax & JIT standby opportunities
  - Active shortcut collisions & failed systemd units
  - Top unboosted Hex dictation vocabulary candidates

Invokes `agy_worker.start_detached_worker()` so the MCP stdio loop never blocks
and repeated calls on unchanged inputs hit the SHA-256 cache at 0 token cost.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import agy_worker

ADVISOR_JOB_PATH = agy_worker._state_dir() / "advisor-job.json"

ADVISOR_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "proposals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["auto_route", "jit_standby", "rule_trim", "vocab_boost", "shortcut_fix", "daemon_fix"]},
                    "priority": {"type": "string", "enum": ["P0", "P1", "P2"]},
                    "title": {"type": "string"},
                    "rationale": {"type": "string"},
                    "impact": {"type": "string"},
                    "target": {"type": "string"},
                },
                "required": ["kind", "priority", "title", "rationale", "impact", "target"],
            },
        },
    },
    "required": ["headline", "proposals"],
}


def build_pulse_digest(atlas: Dict[str, Any]) -> Dict[str, Any]:
    skills = atlas.get("skills") or []
    unrouted_explicit = sorted(
        [
            {
                "skill": s["name"],
                "explicit": int((s.get("usage") or {}).get("explicit", 0)),
                "total": int((s.get("usage") or {}).get("total", 0)),
                "uses7d": int((s.get("usage") or {}).get("uses7d", 0)),
            }
            for s in skills
            if not s.get("autoRouteId") and int((s.get("usage") or {}).get("explicit", 0)) >= 5
        ],
        key=lambda x: -x["explicit"],
    )[:10]

    rules = sorted(
        [{"plugin": r.get("plugin"), "file": r.get("file"), "estTokens": r.get("estTokens", 0)} for r in (atlas.get("rules") or [])],
        key=lambda x: -int(x.get("estTokens", 0)),
    )[:10]

    budget = atlas.get("contextBudget") or {}
    sc_conflicts = ((atlas.get("shortcutsAtlas") or {}).get("conflicts") or [])[:6]
    sys_failed = [
        {"name": sv.get("name"), "state": sv.get("state")}
        for sv in ((atlas.get("systemInventory") or {}).get("services") or [])
        if sv.get("state") == "failed"
    ][:6]

    dict_vocab = [
        {"term": v.get("term"), "count": v.get("count")}
        for v in ((atlas.get("dictationAudit") or {}).get("vocabSuggestions") or [])[:8]
    ]

    return {
        "platform": atlas.get("platform", "linux"),
        "stats": atlas.get("stats") or {},
        "contextBudgetSummary": {
            "totalEstTokens": budget.get("totalEstTokens", 0),
            "savedTokens": budget.get("savedTokens", 0),
            "jitCandidates": budget.get("jitCandidates", []),
        },
        "topUnroutedExplicitSkills": unrouted_explicit,
        "heaviestRules": rules,
        "shortcutConflicts": sc_conflicts,
        "failedServices": sys_failed,
        "topDictationVocabSuggestions": dict_vocab,
    }


def get_advisor_status(job_path: Path = ADVISOR_JOB_PATH) -> Dict[str, Any]:
    return agy_worker.read_job_status(job_path)


def start_advisor_job(
    atlas: Dict[str, Any],
    *,
    model: str = agy_worker.DEFAULT_MODEL,
    effort: str = agy_worker.DEFAULT_EFFORT,
    force: bool = False,
    job_path: Path = ADVISOR_JOB_PATH,
) -> Dict[str, Any]:
    digest = build_pulse_digest(atlas)
    instructions = (
        "You are Command Deck's Principal Operator Advisor for your Antigravity workstation.\n"
        "Review the telemetry digest and produce 3 to 5 crisp, high-leverage, non-redundant operational proposals.\n"
        "Prioritize: (1) failed daemons or shortcut collisions, (2) high-explicit skills missing NL Auto-Routes, "
        "(3) JIT standby conversions or rule token trimming, and (4) unboosted Hex dictation terms.\n"
        "Every proposal must cite exact numbers from the payload and specify a concrete target identifier."
    )
    return agy_worker.start_detached_worker(
        job_path=job_path,
        task_kind="pulse_advisor",
        instructions=instructions,
        payload=digest,
        json_schema=ADVISOR_SCHEMA,
        model=model,
        effort=effort,
        timeout_s=120,
        force=force,
    )
