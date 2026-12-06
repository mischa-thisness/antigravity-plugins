#!/usr/bin/env python3
"""
Reusable Deep Research multi-phase workflow library for Antigravity `run_workflow`.

Loaded via `importlib.util.spec_from_file_location` from a tiny 6-line `run_workflow`
bootstrap script (keeping this file 100% valid Python for CI `py_compile` and directly
unit-testable with mock primitives).

Key invariants:
  - Always passes `model="inherit"` (unless caller explicitly overrides) so every
    scout, disconfirmation skeptic, citation auditor, and synthesizer runs on the
    user's selected model.
  - 100% Antigravity subscription-only: forbids paid external research APIs
    (`gemini-api`, `tavily`, `GEMINI_API_KEY`).
  - Enforces strict JSON schemas across:
      Phase 0 · Research Plan & Track Decomposition
      Phase 1 · Parallel Multi-Track Scouts (structured claims, verbatim quotes, URLs, fetch_method)
      Phase 2 · Mandatory Disconfirmation / Skeptic Track + Targeted Gap Closure (Tier 2)
      Phase 3 · Adversarial Claim & Anti-Laundering Auditor (Tier 2)
      Phase 4 · Executive Dossier Synthesis + Simplified Technical English Markdown Artifact
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List

MODE_GUIDANCE: Dict[str, str] = {
    "web": (
        "WEB & PRIMARY DOCS MODE: Use `search_web` ONLY for discovery. For any key number, spec, pricing, "
        "or policy claim, tag `fetch_method='search_snippet'` unless you verified the primary document directly "
        "(or request `browser_urls_needed` for JS-rendered/authenticated/full-page reads). Prefer official "
        "docs, changelogs, RFCs, filings, and primary specs over secondary blogs."
    ),
    "repo": (
        "REPO & CODEBASE MODE: Read primary source code, git history, issues/PRs, and tests directly "
        "using local file tools or `gh` CLI / read-only git commands instead of relying on web summaries. "
        "Cite exact file paths, line ranges, commit SHAs, or PR numbers with `source_tier='local_code'` "
        "and `fetch_method='repo_read'`."
    ),
    "academic": (
        "ACADEMIC & SCIENTIFIC MODE: Prioritize peer-reviewed primary literature and preprints via free "
        "public scholarly endpoints (arXiv API, OpenAlex, PubMed E-utilities, Europe PMC, bioRxiv/medRxiv) "
        "plus direct paper metadata/abstracts (`source_tier='academic'`, `fetch_method='academic_api'`). "
        "Always record DOI/arXiv ID, publication year, sample size/methodology, and whether findings are "
        "preprint-only or peer-reviewed."
    ),
    "hybrid": (
        "HYBRID MODE: Combine internal Cortex context, local repo/code inspection (`repo_read`), official "
        "primary web documentation, and free scholarly APIs where relevant. Clearly label every source's "
        "`source_tier` and `fetch_method` so primary reads are never confused with search snippets."
    ),
}

PLAN_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "Concise investigation title (<= 90 chars)."},
        "hypotheses": {
            "type": "array",
            "items": {"type": "string"},
            "description": "2-4 falsifiable hypotheses or core questions to test.",
        },
        "tracks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "track_key": {"type": "string"},
                    "track_label": {"type": "string"},
                    "role_kind": {
                        "type": "string",
                        "enum": ["scout", "repo_inspector", "academic", "primary_reader"],
                    },
                    "tool_lane": {
                        "type": "string",
                        "enum": ["search_web", "browser", "local_repo", "academic_api", "cortex", "hybrid"],
                    },
                    "sub_question": {"type": "string"},
                    "source_scope": {"type": "string"},
                    "budget_max": {"type": "integer"},
                },
                "required": ["track_key", "track_label", "role_kind", "tool_lane", "sub_question"],
            },
        },
        "skeptic_angle": {
            "type": "string",
            "description": "Specific counter-evidence, failure-mode, or disconfirmation mandate for the Skeptic track.",
        },
    },
    "required": ["title", "tracks", "skeptic_angle"],
}

SCOUT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "track_key": {"type": "string"},
        "findings_summary": {"type": "string", "description": "Tight 3-5 sentence synthesis of verified track findings."},
        "budget_used": {"type": "integer"},
        "sources": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "url": {"type": "string"},
                    "source_tier": {
                        "type": "string",
                        "enum": ["primary", "academic", "local_code", "internal_cortex", "secondary", "community"],
                    },
                    "fetch_method": {
                        "type": "string",
                        "enum": ["primary_read", "browser_read", "repo_read", "academic_api", "cortex_recall", "search_snippet"],
                    },
                    "published_date": {"type": "string"},
                    "reliability": {"type": "string", "enum": ["high", "medium", "low", "suspect"]},
                    "quote_excerpt": {"type": "string", "description": "Short verbatim excerpt or raw metric output."},
                    "notes": {"type": "string"},
                },
                "required": ["title", "source_tier", "fetch_method"],
            },
        },
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim_text": {"type": "string"},
                    "category": {
                        "type": "string",
                        "enum": ["fact", "metric", "architecture", "benchmark", "counter_evidence", "risk", "recommendation"],
                    },
                    "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
                    "evidence_quote": {"type": "string"},
                    "source_urls": {"type": "array", "items": {"type": "string"}},
                    "source_tier": {
                        "type": "string",
                        "enum": ["primary", "academic", "local_code", "internal_cortex", "secondary", "community"],
                    },
                    "as_of_date": {"type": "string"},
                },
                "required": ["claim_text", "category", "confidence", "source_tier"],
            },
        },
        "browser_urls_needed": {
            "type": "array",
            "items": {"type": "string"},
            "description": "High-value primary URLs that require full-page live/JS/authenticated browser verification.",
        },
        "gaps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["track_key", "findings_summary", "sources", "claims", "gaps"],
}

AUDIT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "audit_summary": {"type": "string"},
        "evidence_grade": {"type": "string", "enum": ["A", "B", "C", "D"]},
        "overall_confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "audited_claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "track_key": {"type": "string"},
                    "claim_text": {"type": "string"},
                    "category": {
                        "type": "string",
                        "enum": ["fact", "metric", "architecture", "benchmark", "counter_evidence", "risk", "recommendation"],
                    },
                    "verification": {
                        "type": "string",
                        "enum": ["verified", "corroborated", "single_source", "contested", "refuted", "unverified"],
                    },
                    "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
                    "evidence_quote": {"type": "string"},
                    "source_urls": {"type": "array", "items": {"type": "string"}},
                    "source_tier": {
                        "type": "string",
                        "enum": ["primary", "academic", "local_code", "internal_cortex", "secondary", "community"],
                    },
                    "as_of_date": {"type": "string"},
                    "laundering_flag": {"type": "boolean"},
                    "auditor_note": {"type": "string"},
                },
                "required": ["claim_text", "verification", "confidence", "laundering_flag", "auditor_note"],
            },
        },
        "conflicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "position_a": {"type": "string"},
                    "sources_a": {"type": "string"},
                    "position_b": {"type": "string"},
                    "sources_b": {"type": "string"},
                    "resolution": {"type": "string"},
                    "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
                    "resolved": {"type": "boolean"},
                },
                "required": ["topic", "position_a", "position_b", "resolution", "severity", "resolved"],
            },
        },
        "gaps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "reason": {"type": "string"},
                    "impact": {"type": "string", "enum": ["high", "medium", "low"]},
                    "suggested_next_step": {"type": "string"},
                },
                "required": ["question", "reason", "impact"],
            },
        },
    },
    "required": ["audit_summary", "evidence_grade", "overall_confidence", "audited_claims", "conflicts", "gaps"],
}

DOSSIER_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "executive_summary": {"type": "string", "description": "Crisp 2-sentence top-line summary."},
        "evidence_grade": {"type": "string", "enum": ["A", "B", "C", "D"]},
        "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "tags": {"type": "string", "description": "Comma-separated lowercase tags."},
        "report_artifact_md": {
            "type": "string",
            "description": (
                "Complete Simplified Technical English Markdown Research Artifact with: "
                "2-sentence Top-Line Summary, Evidence Grade & Methodology table, Key Findings with "
                "inline clickable primary citations [Title](url), Counter-Evidence & Contradictions, "
                "Unresolved Gaps, and Deduplicated Source Provenance Appendix."
            ),
        },
    },
    "required": ["title", "executive_summary", "evidence_grade", "confidence", "report_artifact_md"],
}


def _dedupe_sources(all_sources: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Dict[str, Dict[str, Any]] = {}
    for idx, src in enumerate(all_sources):
        if not isinstance(src, dict):
            continue
        url = str(src.get("url") or "").strip()
        title = str(src.get("title") or "").strip()
        key = url.lower() if url else f"title:{title.lower()[:100]}:{idx}"
        if key not in seen:
            seen[key] = dict(src)
        else:
            # Prefer non-snippet fetch_method if duplicate source was upgraded
            prev = seen[key]
            if prev.get("fetch_method") == "search_snippet" and src.get("fetch_method") != "search_snippet":
                prev["fetch_method"] = src.get("fetch_method")
            if not prev.get("quote_excerpt") and src.get("quote_excerpt"):
                prev["quote_excerpt"] = src.get("quote_excerpt")
            if not prev.get("published_date") and src.get("published_date"):
                prev["published_date"] = src.get("published_date")
    return list(seen.values())


def _compact_json(obj: Any, limit: int = 38000) -> str:
    txt = json.dumps(obj, indent=2, ensure_ascii=False)
    if len(txt) > limit:
        return txt[:limit] + "\n... [truncated for context budget]"
    return txt


async def execute_research(
    args: Dict[str, Any],
    *,
    agent: Callable[..., Any],
    parallel: Callable[..., Any],
    phase: Callable[[str], None],
    log: Callable[..., None],
) -> Dict[str, Any]:
    """
    Execute a structured Deep Research investigation using Antigravity `run_workflow` primitives.

    Expected `args`:
      - question (str, required): Research question / investigation brief.
      - internal_context (str, optional): Phase 0 Cortex recall, local files, or user constraints.
      - tier (str, optional): "quick" (2 scouts -> synthesis) or "deep" (default: 3-4 scouts + skeptic + auditor -> synthesis).
      - mode (str, optional): "web" | "repo" | "academic" | "hybrid" (default "hybrid").
      - freshness (str, optional): "current" | "90d" | "all_time" (default "current").
      - as_of_date (str, optional): ISO date YYYY-MM-DD (defaults to UTC today).
      - max_tracks (int, optional): Cap scout tracks (default 2 for quick, 4 for deep).
      - model (str, optional): Always defaults to "inherit" (hard model discipline).
      - browser_findings (str, optional): Optional pre-fetched browser primary-page evidence.
    """
    question = str(args.get("question") or "").strip()
    if not question:
        raise ValueError("args['question'] is required")

    tier = str(args.get("tier") or "deep").strip().lower()
    if tier not in ("quick", "deep"):
        tier = "deep"
    mode = str(args.get("mode") or "hybrid").strip().lower()
    if mode not in MODE_GUIDANCE:
        mode = "hybrid"
    freshness = str(args.get("freshness") or "current").strip().lower()
    as_of_date = str(args.get("as_of_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d")).strip()
    internal_context = str(args.get("internal_context") or "None provided.").strip()
    browser_findings = str(args.get("browser_findings") or "").strip()
    model = str(args.get("model") or "inherit").strip() or "inherit"
    default_tracks = 2 if tier == "quick" else 4
    max_tracks = max(1, min(5, int(args.get("max_tracks") or default_tracks)))

    mode_rules = MODE_GUIDANCE[mode]

    # ---------------- PHASE 0: ORIENT & DECOMPOSE ----------------
    phase("Phase 0 · Research Plan & Track Decomposition")
    log(f"Planning {tier.upper()} ({mode.upper()}) investigation | as_of={as_of_date} | model={model}")

    plan_prompt = (
        "You are the Lead Research Planner. Decompose the investigation below into "
        f"{max_tracks} non-overlapping, high-leverage parallel scout tracks PLUS a dedicated "
        "disconfirmation/skeptic angle.\n\n"
        f"## Research Question\n{question}\n\n"
        f"## Mode & Tool-Routing Rules\n{mode_rules}\n\n"
        f"## Freshness Cutoff\nAs of {as_of_date} (window: {freshness}).\n\n"
        f"## Internal / Cortex Grounding\n{internal_context}\n\n"
        "Rules:\n"
        "1. Subscription-only: NEVER suggest paid APIs (Tavily, paid Gemini API, Perplexity API).\n"
        "2. Each track must own a strictly non-overlapping angle, explicit `tool_lane`, and budget (8–12 steps).\n"
        "3. `skeptic_angle` must explicitly target failure modes, contradicting studies, hidden costs, or regressions."
    )
    plan = await agent(
        plan_prompt,
        schema=PLAN_SCHEMA,
        role="Research Planner",
        type_name="self",
        model=model,
    )
    planned_tracks = list(plan.get("tracks") or [])[:max_tracks]
    if not planned_tracks:
        planned_tracks = [
            {
                "track_key": "primary_landscape",
                "track_label": "Primary Landscape & Specs",
                "role_kind": "scout",
                "tool_lane": "search_web",
                "sub_question": question,
                "source_scope": "Official documentation and primary sources",
                "budget_max": 10,
            }
        ]
    log(f"Planned {len(planned_tracks)} scout track(s): {', '.join(t['track_key'] for t in planned_tracks)}")

    # ---------------- PHASE 1: PARALLEL MULTI-TRACK SCOUTS ----------------
    phase("Phase 1 · Parallel Multi-Track Scouts")

    def _make_scout(track: Dict[str, Any]):
        tkey = str(track.get("track_key") or "scout")
        tlabel = str(track.get("track_label") or tkey)
        bmax = int(track.get("budget_max") or 10)
        tlane = str(track.get("tool_lane") or "search_web")
        tprompt = (
            f"You are Deep Research Track Scout `{tkey}` ({tlabel}).\n"
            f"## Overall Investigation\n{question}\n\n"
            f"## Your Assigned Non-Overlapping Sub-Question\n{track.get('sub_question')}\n"
            f"- Source scope: {track.get('source_scope', 'Primary sources first')}\n"
            f"- Tool lane: {tlane}\n"
            f"- Search/step budget: at most {bmax} tool calls. Return verified partial findings + explicit gaps if you reach budget.\n"
            f"- Freshness cutoff: As of {as_of_date} (window: {freshness}).\n\n"
            f"## Mode Rules\n{mode_rules}\n\n"
            f"## Internal Grounding\n{internal_context}\n\n"
            "## Strict Evidence Rules\n"
            "1. 100% Antigravity subscription-only (zero paid external APIs).\n"
            "2. NEVER disguise a search snippet as a primary read: set `fetch_method='search_snippet'` if you only saw search results; use `primary_read`/`repo_read`/`academic_api`/`browser_read` only when you directly inspected the primary source.\n"
            "3. Include exact verbatim quotes or raw numbers in `evidence_quote` / `quote_excerpt`, and record `published_date`.\n"
            "4. If a critical primary page is JS-rendered or behind login/paywall, add its URL to `browser_urls_needed`."
        )
        return agent(
            tprompt,
            schema=SCOUT_SCHEMA,
            role=f"Scout · {tlabel[:28]}",
            type_name="self",
            model=model,
        )

    scout_results: List[Dict[str, Any]] = await parallel(planned_tracks, _make_scout)
    log(f"Phase 1 complete: {len(scout_results)} scout tracks returned.")

    all_tracks_telemetry: List[Dict[str, Any]] = []
    all_sources: List[Dict[str, Any]] = []
    all_raw_claims: List[Dict[str, Any]] = []
    browser_urls_needed: List[str] = []
    phase1_gaps: List[str] = []

    for tr, res in zip(planned_tracks, scout_results):
        tkey = str(tr.get("track_key") or res.get("track_key") or "scout")
        srcs = list(res.get("sources") or [])
        clms = list(res.get("claims") or [])
        for s in srcs:
            if isinstance(s, dict):
                s.setdefault("track_key", tkey)
                all_sources.append(s)
        for c in clms:
            if isinstance(c, dict):
                c.setdefault("track_key", tkey)
                all_raw_claims.append(c)
        for u in (res.get("browser_urls_needed") or []):
            if str(u).strip() and str(u).strip() not in browser_urls_needed:
                browser_urls_needed.append(str(u).strip())
        tr_gaps = [str(g).strip() for g in (res.get("gaps") or []) if str(g).strip()]
        phase1_gaps.extend(tr_gaps)
        prim_cnt = sum(
            1 for s in srcs
            if s.get("source_tier") in ("primary", "academic", "local_code", "internal_cortex")
            and s.get("fetch_method") != "search_snippet"
        )
        all_tracks_telemetry.append(
            {
                "track_key": tkey,
                "track_label": str(tr.get("track_label") or tkey),
                "role_kind": str(tr.get("role_kind") or "scout"),
                "tool_lane": str(tr.get("tool_lane") or "search_web"),
                "status": "done",
                "sub_question": str(tr.get("sub_question") or ""),
                "budget_used": int(res.get("budget_used") or 0),
                "budget_max": int(tr.get("budget_max") or 10),
                "findings_summary": str(res.get("findings_summary") or ""),
                "primary_sources_found": prim_cnt,
                "gaps": tr_gaps,
            }
        )

    # ---------------- PHASE 2: SKEPTIC & TARGETED GAP CLOSURE (TIER 2) ----------------
    skeptic_res: Dict[str, Any] = {}
    audit_res: Dict[str, Any] = {}

    if tier == "deep":
        phase("Phase 2 · Disconfirmation Skeptic & Gap Closure")
        skeptic_angle = str(plan.get("skeptic_angle") or "Hunt for counter-evidence, failure modes, regressions, and dissenting primary benchmarks.")
        skeptic_prompt = (
            "You are the **Disconfirmation Skeptic** (`research-skeptic`). Your sole job is to break "
            "confirmation bias in the Phase 1 findings below.\n\n"
            f"## Original Question\n{question}\n\n"
            f"## Assigned Disconfirmation Mandate\n{skeptic_angle}\n"
            f"- Freshness cutoff: As of {as_of_date} (window: {freshness}).\n"
            "- Search/step budget: at most 10 tool calls.\n\n"
            f"## Phase 1 Draft Claims & Gaps to Challenge\n{_compact_json({'claims': all_raw_claims, 'gaps': phase1_gaps[:12]}, 24000)}\n\n"
            "Rules:\n"
            "1. Actively search for contradicting primary sources, postmortems, regressions, hidden TCO/limits, deprecated APIs, and methodological flaws.\n"
            "2. Check if high-impact Phase 1 gaps can be closed cleanly with primary sources.\n"
            "3. Label every counter-evidence claim with `category='counter_evidence'` or `'risk'` and honest `fetch_method`."
        )
        skeptic_res = await agent(
            skeptic_prompt,
            schema=SCOUT_SCHEMA,
            role="Disconfirmation Skeptic",
            type_name="self",
            model=model,
        )
        sk_srcs = list(skeptic_res.get("sources") or [])
        sk_clms = list(skeptic_res.get("claims") or [])
        for s in sk_srcs:
            if isinstance(s, dict):
                s.setdefault("track_key", "skeptic")
                all_sources.append(s)
        for c in sk_clms:
            if isinstance(c, dict):
                c.setdefault("track_key", "skeptic")
                all_raw_claims.append(c)
        for u in (skeptic_res.get("browser_urls_needed") or []):
            if str(u).strip() and str(u).strip() not in browser_urls_needed:
                browser_urls_needed.append(str(u).strip())
        sk_gaps = [str(g).strip() for g in (skeptic_res.get("gaps") or []) if str(g).strip()]
        sk_prim = sum(
            1 for s in sk_srcs
            if s.get("source_tier") in ("primary", "academic", "local_code", "internal_cortex")
            and s.get("fetch_method") != "search_snippet"
        )
        all_tracks_telemetry.append(
            {
                "track_key": "skeptic",
                "track_label": "Disconfirmation & Counter-Evidence",
                "role_kind": "skeptic",
                "tool_lane": "search_web" if mode == "web" else "hybrid",
                "status": "done",
                "sub_question": skeptic_angle,
                "budget_used": int(skeptic_res.get("budget_used") or 0),
                "budget_max": 10,
                "findings_summary": str(skeptic_res.get("findings_summary") or ""),
                "primary_sources_found": sk_prim,
                "gaps": sk_gaps,
            }
        )
        log(f"Phase 2 complete: Skeptic returned {len(sk_clms)} counter-evidence/gap claims.")

        # ---------------- PHASE 3: CLAIM & ANTI-LAUNDERING AUDITOR ----------------
        phase("Phase 3 · Epistemic Claim & Anti-Laundering Audit")
        deduped_sources = _dedupe_sources(all_sources)
        audit_prompt = (
            "You are the **Epistemic Claim & Citation Auditor** (`research-auditor`). You are a fresh, "
            "independent verifier auditing all claims and sources before final synthesis.\n\n"
            f"## Investigation\n{question}\n"
            f"## Freshness Cutoff\nAs of {as_of_date} (window: {freshness}).\n\n"
            f"## Extra Browser Primary-Read Evidence\n{browser_findings or 'None provided.'}\n\n"
            f"## Deduplicated Sources ({len(deduped_sources)})\n{_compact_json(deduped_sources, 18000)}\n\n"
            f"## Raw Track + Skeptic Claims ({len(all_raw_claims)})\n{_compact_json(all_raw_claims, 22000)}\n\n"
            "## Audit Checklist\n"
            "1. **Citation Laundering Firewall:** Flag `laundering_flag=true` whenever a claim relies ONLY on secondary blogs/summaries repeating the same unverified claim or outdated vendor microbenchmark.\n"
            "2. **Snippet Downgrade:** Never mark a claim `verified` if its ONLY backing source has `fetch_method='search_snippet'` (cap at `single_source` or `unverified` and note why).\n"
            "3. **Temporal Hygiene:** Flag stale specs/pricing that predate the freshness window.\n"
            "4. **Contradiction Mapping:** Capture every genuine conflict between Scout tracks and the Disconfirmation Skeptic in `conflicts[]` with an honest resolution.\n"
            "5. **Evidence Grade:** Assign A (>=75% primary verified, counter-evidence integrated, minimal critical gaps), B (solid primary core with minor gaps), C (heavy secondary/snippet reliance or major unresolved conflicts), or D (insufficient primary evidence)."
        )
        audit_res = await agent(
            audit_prompt,
            schema=AUDIT_SCHEMA,
            role="Citation & Provenance Auditor",
            type_name="self",
            model=model,
        )
        all_tracks_telemetry.append(
            {
                "track_key": "auditor",
                "track_label": "Claim & Anti-Laundering Audit",
                "role_kind": "auditor",
                "tool_lane": "hybrid",
                "status": "done",
                "sub_question": "Verify primary-source provenance, catch citation laundering, map contradictions, and grade dossier.",
                "budget_used": 1,
                "budget_max": 4,
                "findings_summary": str(audit_res.get("audit_summary") or ""),
                "primary_sources_found": 0,
                "gaps": [str(g.get("question") or "") for g in (audit_res.get("gaps") or []) if isinstance(g, dict)],
            }
        )
        log(f"Phase 3 complete: Grade {audit_res.get('evidence_grade')} ({audit_res.get('overall_confidence')}% confidence).")
    else:
        deduped_sources = _dedupe_sources(all_sources)
        audited_quick = []
        for c in all_raw_claims:
            st = str(c.get("source_tier") or "primary")
            audited_quick.append(
                {
                    "track_key": str(c.get("track_key") or "scout"),
                    "claim_text": str(c.get("claim_text") or ""),
                    "category": str(c.get("category") or "fact"),
                    "verification": "verified" if st in ("primary", "academic", "local_code") else "single_source",
                    "confidence": int(c.get("confidence") or 75),
                    "evidence_quote": str(c.get("evidence_quote") or ""),
                    "source_urls": list(c.get("source_urls") or []),
                    "source_tier": st,
                    "as_of_date": str(c.get("as_of_date") or as_of_date),
                    "laundering_flag": False,
                    "auditor_note": "Tier 1 Rapid Brief (un-audited fast path).",
                }
            )
        audit_res = {
            "audit_summary": "Tier 1 Rapid Brief fast synthesis.",
            "evidence_grade": "B",
            "overall_confidence": 78,
            "audited_claims": audited_quick,
            "conflicts": [],
            "gaps": [{"question": g, "reason": "Rapid Brief budget cap", "impact": "medium", "suggested_next_step": "Escalate to Tier 2 Deep Investigation."} for g in phase1_gaps[:6]],
        }

    # ---------------- PHASE 4: EXECUTIVE DOSSIER SYNTHESIS ----------------
    phase("Phase 4 · Executive Dossier & Artifact Synthesis")
    synth_prompt = (
        "You are the **Executive Research Editor** (`research-synthesizer`). Write the final grounded "
        "Deep Research Dossier Artifact in crisp Simplified Technical English.\n\n"
        f"## Investigation\n{question}\n"
        f"- Title draft: {plan.get('title')}\n"
        f"- Tier: {tier} | Mode: {mode} | As of: {as_of_date}\n\n"
        f"## Audited Evidence Pack\n{_compact_json({'audit_summary': audit_res.get('audit_summary'), 'evidence_grade': audit_res.get('evidence_grade'), 'overall_confidence': audit_res.get('overall_confidence'), 'claims': audit_res.get('audited_claims'), 'conflicts': audit_res.get('conflicts'), 'gaps': audit_res.get('gaps')}, 26000)}\n\n"
        f"## Deduplicated Sources ({len(deduped_sources)})\n{_compact_json(deduped_sources, 14000)}\n\n"
        "## Mandatory Report Structure (`report_artifact_md`)\n"
        "1. `# <Title>` + metadata bar (`As of <date>` · `Evidence Grade <A-D>` · `Confidence <N>%` · `Mode` · `Subscription-Only`).\n"
        "2. `## Top-Line Summary` — strictly 2 crisp sentences with the bottom-line answer.\n"
        "3. `## Key Findings` — organized by theme, using inline clickable Markdown links `[Source Title](https://...)` or `[path]` and quoting exact figures/dates. Explicitly mark any single-source or snippet-only claims.\n"
        "4. `## Counter-Evidence & Contradictions` — surface dissenting primary evidence, failure modes, laundering flags caught, and how conflicts resolve.\n"
        "5. `## Unresolved Gaps & Next Checks` — honest table of missing data and concrete follow-up steps.\n"
        "6. `## Source Provenance Appendix` — Markdown table listing Source, Tier (`primary`/`academic`/`local_code`/`secondary`), Fetch Lane (`primary_read`/`browser_read`/`repo_read`/`academic_api`/`search_snippet`), and Date.\n"
        "7. NEVER invent URLs or quotes not present in the audited evidence pack."
    )
    dossier = await agent(
        synth_prompt,
        schema=DOSSIER_SCHEMA,
        role="Executive Research Editor",
        type_name="self",
        model=model,
    )
    log("Phase 4 complete: Executive Dossier Artifact generated.")

    return {
        "title": str(dossier.get("title") or plan.get("title") or question[:88]),
        "question": question,
        "tier": tier,
        "mode": mode,
        "as_of_date": as_of_date,
        "model_policy": model,
        "executive_summary": str(dossier.get("executive_summary") or ""),
        "evidence_grade": str(dossier.get("evidence_grade") or audit_res.get("evidence_grade") or "B"),
        "confidence": int(dossier.get("confidence") or audit_res.get("overall_confidence") or 80),
        "tags": str(dossier.get("tags") or ""),
        "report_artifact_md": str(dossier.get("report_artifact_md") or ""),
        "tracks": all_tracks_telemetry,
        "sources": deduped_sources,
        "claims": list(audit_res.get("audited_claims") or []),
        "conflicts": list(audit_res.get("conflicts") or []),
        "gaps": list(audit_res.get("gaps") or []),
        "browser_urls_needed": browser_urls_needed,
    }
