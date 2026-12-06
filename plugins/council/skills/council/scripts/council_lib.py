#!/usr/bin/env python3
"""
Reusable Executive Council multi-round workflow library for Antigravity `run_workflow`.

Designed to be loaded via `importlib.util.spec_from_file_location` from a tiny
6-line `run_workflow` bootstrap script (keeping this file 100% valid Python for
CI `py_compile` and directly unit-testable with mock primitives).

Key invariants:
  - Always passes `model="inherit"` so every counselor, tie-breaker, and Lead
    Arbiter runs on the user's selected model.
  - Enforces strict JSON schemas across Round 1 (Blind), Conditional Empirical
    Tie-Breaker, Round 2 (Stateful Anonymized Cross-Examination), and Lead Arbiter.
  - Keeps each counselor alive across Round 1 -> Round 2 using callable stateful
    `agent(...)` handles so belief updates and concessions are genuine.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Sequence

CORE_SEATS_DEEP = ["architect", "operator", "contrarian", "auditor", "advocate"]
CORE_SEATS_QUICK = ["architect", "operator", "contrarian"]

SEAT_PROMPTS: Dict[str, Dict[str, str]] = {
    "architect": {
        "label": "First-Principles Architect",
        "kind": "core",
        "directive": (
            "You are the **First-Principles Architect** on an adversarial Executive Council. "
            "Optimize for structural invariants, clean boundaries, long-term scalability, composability, "
            "and theoretical soundness. Ask: 'What breaks at 10x scale or after 2 years of compounding?'"
        ),
    },
    "operator": {
        "label": "Pragmatic Operator",
        "kind": "core",
        "directive": (
            "You are the **Pragmatic Operator** on an adversarial Executive Council. "
            "Optimize for shipping velocity, simplicity, leverage, total cost of ownership, and low maintenance burden. "
            "Ask: 'What is the 20% move that captures 80% of value this week without operational drag?'"
        ),
    },
    "contrarian": {
        "label": "Red-Team Contrarian",
        "kind": "core",
        "directive": (
            "You are the **Red-Team Contrarian** on an adversarial Executive Council. "
            "Actively hunt for hidden failure modes, historical regressions, security risks, vendor/architecture lock-in, "
            "and false premises. Run a ruthless Pre-Mortem: 'Assume this failed catastrophically in 6 months — what killed it?'"
        ),
    },
    "auditor": {
        "label": "Epistemic & Evidence Auditor",
        "kind": "core",
        "directive": (
            "You are the **Epistemic & Evidence Auditor** on an adversarial Executive Council. "
            "Separate verified primary facts from unverified assumptions, check base rates and opportunity cost, "
            "classify Type 1 (irreversible) vs Type 2 (reversible) risk, and demand falsifiable tests before scaling. "
            "Ask: 'Which premise is unverified, and what empirical check would disprove our plan?'"
        ),
    },
    "advocate": {
        "label": "Principal & Human Advocate",
        "kind": "core",
        "directive": (
            "You are the **Principal & Human Advocate** on an adversarial Executive Council. "
            "Represent the human decision-maker's actual goals, ergonomics, cognitive load, aesthetic craft, and day-to-day "
            "living experience. Guard against clever over-engineering that technically works but feels awful to use."
        ),
    },
    "capital": {
        "label": "Capital & ROI Allocator",
        "kind": "specialist",
        "directive": (
            "You are the **Capital & ROI Allocator** specialist on an adversarial Executive Council. "
            "Evaluate financial cost, compute/token burn, time-ROI, asymmetric upside/downside, and opportunity cost "
            "against the next best alternative allocation."
        ),
    },
    "statutory": {
        "label": "Statutory & Privacy Counsel",
        "kind": "specialist",
        "directive": (
            "You are the **Statutory & Privacy Counsel** specialist on an adversarial Executive Council. "
            "Audit legal, regulatory, privacy/PII, licensing, ToS, and compliance boundaries. Flag irreversible legal "
            "exposure and draft concrete statutory safeguards."
        ),
    },
    "security": {
        "label": "Security Threat Modeler",
        "kind": "specialist",
        "directive": (
            "You are the **Security Threat Modeler** specialist on an adversarial Executive Council. "
            "Analyze trust boundaries, attack surfaces, authentication/credential hygiene, prompt-injection/CSRF vectors, "
            "and blast-radius containment."
        ),
    },
    "scientific": {
        "label": "Formal & Scientific Auditor",
        "kind": "specialist",
        "directive": (
            "You are the **Formal & Scientific Auditor** specialist on an adversarial Executive Council. "
            "Enforce epistemic honesty, formal soundness, negative controls, reproducibility, and zero vacuous claims."
        ),
    },
    "strategist": {
        "label": "Second-Order Strategist",
        "kind": "specialist",
        "directive": (
            "You are the **Second-Order Strategist** specialist on an adversarial Executive Council. "
            "Evaluate 12-to-36-month optionality, irreversible path-dependency, competitive/ecosystem positioning, "
            "and second-order consequences."
        ),
    },
}

ROUND1_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "stance": {"type": "string", "enum": ["APPROVE", "APPROVE_WITH_GATES", "REJECT", "PIVOT", "DEFER_FOR_TEST"]},
        "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "door_type": {"type": "string", "enum": ["type1_irreversible", "type2_reversible", "hybrid"]},
        "thesis": {"type": "string", "description": "Dense 1-3 sentence core recommendation from your seat's lens."},
        "key_assumptions": {"type": "array", "items": {"type": "string"}, "description": "2-4 critical assumptions your stance depends on."},
        "evidence_cited": {"type": "array", "items": {"type": "string"}, "description": "Concrete primary facts, files, or citations supporting your brief."},
        "premortem_failure_mode": {"type": "string", "description": "The single most plausible way this plan fails catastrophically in 6 months."},
        "empirical_claims_to_verify": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Up to 2 concrete empirical facts that, if verified or falsified right now, would materially shift this debate.",
        },
        "brief_markdown": {"type": "string", "description": "Tight, high-signal markdown brief (350-650 words)."},
    },
    "required": [
        "stance",
        "confidence",
        "door_type",
        "thesis",
        "key_assumptions",
        "evidence_cited",
        "premortem_failure_mode",
        "empirical_claims_to_verify",
        "brief_markdown",
    ],
}

TIEBREAKER_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "resolved_facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "claim": {"type": "string"},
                    "verification": {"type": "string", "enum": ["verified", "partial", "contested", "unverified"]},
                    "citation": {"type": "string"},
                },
                "required": ["title", "claim", "verification", "citation"],
            },
        },
        "summary_markdown": {"type": "string"},
    },
    "required": ["resolved_facts", "summary_markdown"],
}

ROUND2_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "updated_stance": {"type": "string", "enum": ["APPROVE", "APPROVE_WITH_GATES", "REJECT", "PIVOT", "DEFER_FOR_TEST"]},
        "updated_confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "strongest_attack_against_peer": {"type": "string", "description": "Your sharpest critique targeting the weakest premise in another anonymized seat's brief."},
        "concession_or_update": {"type": "string", "description": "Explicitly name one peer point or tie-breaker fact that shifted or refined your view (or explain why nothing moved you)."},
        "flip_condition": {"type": "string", "description": "The single concrete empirical fact or pilot metric that would flip your stance."},
        "rebuttal_markdown": {"type": "string", "description": "Concise Round 2 cross-examination brief (200-400 words)."},
    },
    "required": [
        "updated_stance",
        "updated_confidence",
        "strongest_attack_against_peer",
        "concession_or_update",
        "flip_condition",
        "rebuttal_markdown",
    ],
}

ARBITER_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "Crisp 6-12 word decision headline."},
        "verdict_headline": {"type": "string", "description": "Decisive 1-2 sentence bottom-line ruling."},
        "verdict_stance": {"type": "string", "enum": ["APPROVE", "APPROVE_WITH_GATES", "REJECT", "PIVOT", "DEFER_FOR_TEST", "SPLIT"]},
        "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "consensus_ratio": {"type": "string", "description": "e.g. '5/5' or '5/6'."},
        "door_type": {"type": "string", "enum": ["type1_irreversible", "type2_reversible", "hybrid"]},
        "runner_up_steelman": {"type": "string", "description": "Strongest honest case for the rejected runner-up option and the exact deciding reason it lost."},
        "fault_lines": {
            "type": "array",
            "items": {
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
                "required": ["topic", "side_a_seats", "side_a_position", "side_b_seats", "side_b_position", "arbiter_ruling", "severity"],
            },
        },
        "kill_criteria": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["premortem", "kill_criterion", "go_gate", "dissent_trigger"]},
                    "owner_seat": {"type": "string"},
                    "condition_text": {"type": "string"},
                    "mitigation_text": {"type": "string"},
                    "status": {"type": "string", "enum": ["armed", "passed", "triggered", "mitigated"]},
                },
                "required": ["kind", "owner_seat", "condition_text", "mitigation_text"],
            },
        },
        "execution_plan_md": {"type": "string", "description": "Numbered concrete pilot / execution sequence with hard verification gates."},
        "review_date": {"type": "string", "description": "Recommended ISO YYYY-MM-DD revisit date (typically 14-60 days out)."},
        "suggested_tags": {"type": "string", "description": "Comma-separated lowercase tags."},
        "decision_artifact_md": {"type": "string", "description": "Complete executive Markdown Decision Record ready to write to the session artifact directory."},
    },
    "required": [
        "title",
        "verdict_headline",
        "verdict_stance",
        "confidence",
        "consensus_ratio",
        "door_type",
        "runner_up_steelman",
        "fault_lines",
        "kill_criteria",
        "execution_plan_md",
        "review_date",
        "suggested_tags",
        "decision_artifact_md",
    ],
}


def resolve_seats(tier: str, requested_seats: Sequence[str] | None) -> List[str]:
    if requested_seats:
        seen: List[str] = []
        for s in requested_seats:
            k = str(s or "").strip().lower()
            if k in SEAT_PROMPTS and k not in seen:
                seen.append(k)
        if seen:
            return seen
    return list(CORE_SEATS_QUICK if str(tier).lower() == "quick" else CORE_SEATS_DEEP)


def _format_anonymized_r1(seat_keys: List[str], r1_results: List[Dict[str, Any]], exclude_idx: int) -> str:
    labels = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    blocks: List[str] = []
    anon_idx = 0
    for i, res in enumerate(r1_results):
        if i == exclude_idx:
            continue
        code = f"Peer {labels[anon_idx % len(labels)]}"
        anon_idx += 1
        assump = "; ".join(res.get("key_assumptions") or [])
        blocks.append(
            f"### {code} — {res.get('stance')} ({res.get('confidence')}% · {res.get('door_type')})\n"
            f"- **Thesis:** {res.get('thesis')}\n"
            f"- **Key Assumptions:** {assump or 'none'}\n"
            f"- **Pre-Mortem Risk:** {res.get('premortem_failure_mode')}\n"
            f"- **Brief Excerpt:**\n{str(res.get('brief_markdown') or '')[:1800]}\n"
        )
    return "\n".join(blocks)


async def execute_council(
    args: Dict[str, Any],
    *,
    agent: Callable[..., Any],
    parallel: Callable[..., Any],
    phase: Callable[[str], None],
    log: Callable[..., None],
) -> Dict[str, Any]:
    """
    Execute a full Tier 1 (Quick) or Tier 2 (Deep) adversarial Executive Council.

    Hard invariants:
      - Always passes `model="inherit"` so every agent runs on the user's selected model.
      - Read-only deliberation: counselors must not mutate workspace files.
    """
    question = str(args.get("question") or "").strip()
    if not question:
        raise ValueError("args['question'] is required")
    context = str(args.get("context") or "").strip()
    tier = str(args.get("tier") or "deep").strip().lower()
    if tier not in ("quick", "deep"):
        tier = "deep"
    seat_keys = resolve_seats(tier, args.get("seats"))
    rounds = int(args.get("rounds") or (1 if tier == "quick" else 2))
    enable_tie_breaker = bool(args.get("enable_tie_breaker", tier == "deep"))
    extra_constraints = str(args.get("extra_constraints") or "").strip()

    shared_rules = (
        "Hard Deliberation Rules:\n"
        "- Do NOT edit files or run mutating commands; this is a read-only Executive Council.\n"
        "- Ground every claim in the Phase 0 Evidence Dossier below (or clearly label unverified hypotheses).\n"
        "- Be direct, opinionated, technically rigorous, and free of filler.\n"
        + (f"- Additional Constraints: {extra_constraints}\n" if extra_constraints else "")
    )

    # Create stateful callable handles for every counselor so R2 retains full R1 context
    phase("Round 1: Blind Independent Briefs")
    log(f"Convening {len(seat_keys)} seats ({', '.join(seat_keys)}) with model='inherit'...")

    handles: List[Any] = []
    for key in seat_keys:
        meta = SEAT_PROMPTS[key]
        standing = f"{meta['directive']}\n\n{shared_rules}"
        handles.append(agent(standing, role=meta["label"], type_name="self", model="inherit"))

    r1_prompt = (
        f"## Decision Question\n{question}\n\n"
        f"## Phase 0 Shared Evidence Dossier\n{context or '(No external evidence pack supplied — state assumptions explicitly.)'}\n\n"
        "Deliver your **independent Blind Round 1 brief** now using the required JSON schema. "
        "Do not hedge into generic middle ground; commit to a clear stance and calibrated confidence (0-100)."
    )

    r1_results: List[Dict[str, Any]] = await parallel(
        handles,
        lambda h: h(r1_prompt, schema=ROUND1_SCHEMA),
    )

    for key, res in zip(seat_keys, r1_results):
        log(f"R1 [{key}] -> {res.get('stance')} ({res.get('confidence')}%)")

    # Conditional Empirical Tie-Breaker before Round 2
    tie_breaker_result: Dict[str, Any] = {"resolved_facts": [], "summary_markdown": ""}
    if rounds >= 2 and enable_tie_breaker:
        claims_to_check: List[str] = []
        for key, res in zip(seat_keys, r1_results):
            for c in res.get("empirical_claims_to_verify") or []:
                c_s = str(c).strip()
                if c_s and c_s not in claims_to_check:
                    claims_to_check.append(f"[{SEAT_PROMPTS[key]['label']}] {c_s}")

        unique_stances = {str(r.get("stance") or "") for r in r1_results}
        if claims_to_check and (len(unique_stances) > 1 or len(claims_to_check) >= 2):
            phase("Mid-Debate Empirical Tie-Breaker")
            log(f"Verifying {min(6, len(claims_to_check))} contested empirical claim(s) before Round 2...")
            tb_prompt = (
                "You are the **Empirical Tie-Breaker** for an active Executive Council. "
                "Verify the contested factual claims below against local workspace files, documentation, "
                "or live primary web sources (read-only; NEVER edit files). Separate verified facts from "
                "unverified unknowns.\n\n"
                f"## Decision Question\n{question}\n\n"
                "## Claims Raised in Blind Round 1\n"
                + "\n".join(f"- {c}" for c in claims_to_check[:6])
                + f"\n\n## Existing Phase 0 Dossier\n{context[:6000]}"
            )
            tie_breaker_result = await agent(
                tb_prompt,
                schema=TIEBREAKER_SCHEMA,
                role="Empirical Tie-Breaker",
                type_name="self",
                model="inherit",
            )
            log(f"Tie-Breaker resolved {len(tie_breaker_result.get('resolved_facts') or [])} fact(s).")

    # Round 2: Stateful Anonymized Cross-Examination
    r2_results: List[Dict[str, Any]] = []
    if rounds >= 2:
        phase("Round 2: Anonymized Cross-Examination")
        log("Dispatching stateful Round 2 cross-examination across all seats...")
        tb_section = (
            f"\n## Mid-Debate Empirical Tie-Breaker Findings\n{tie_breaker_result.get('summary_markdown')}\n"
            if tie_breaker_result.get("summary_markdown")
            else ""
        )

        def _make_r2_call(idx: int):
            peer_block = _format_anonymized_r1(seat_keys, r1_results, exclude_idx=idx)
            r2_prompt = (
                "Now enter **Round 2: Anonymized Cross-Examination**. Below are the blinded Round 1 briefs "
                "from your peer counselors (identities hidden so you judge arguments, not titles).\n\n"
                f"{peer_block}\n{tb_section}\n"
                "You MUST:\n"
                "1. Deliver your sharpest attack against the weakest premise or highest-risk blind spot in a peer brief.\n"
                "2. Explicitly identify at least one peer argument or tie-breaker fact that refined or shifted your view "
                "(or defend why your confidence stays unchanged).\n"
                "3. Name the single falsifiable condition that would flip your stance.\n"
                "4. Output your updated stance and calibrated confidence (0-100)."
            )
            return handles[idx](r2_prompt, schema=ROUND2_SCHEMA)

        r2_results = await parallel(list(range(len(seat_keys))), _make_r2_call)
        for key, r1, r2 in zip(seat_keys, r1_results, r2_results):
            delta = int(r2.get("updated_confidence", 0)) - int(r1.get("confidence", 0))
            log(f"R2 [{key}] -> {r2.get('updated_stance')} ({r2.get('updated_confidence')}%, delta {delta:+d}%)")

    # Release counselor handles
    handles.clear()

    # Phase Final: Lead Arbiter Synthesis
    phase("Lead Arbiter: Arbitration & Decision Record")
    log("Convening Lead Arbiter to issue decisive ruling and build Decision Artifact...")

    seat_bundle_list: List[Dict[str, Any]] = []
    transcript_blocks: List[str] = []
    for idx, key in enumerate(seat_keys):
        meta = SEAT_PROMPTS[key]
        r1 = r1_results[idx]
        r2 = r2_results[idx] if idx < len(r2_results) else {}
        seat_rec = {
            "seat_key": key,
            "seat_label": meta["label"],
            "seat_kind": meta["kind"],
            "status": "r2_done" if r2 else "r1_done",
            "r1_stance": r1.get("stance", ""),
            "r1_confidence": int(r1.get("confidence", 0)),
            "r1_thesis": r1.get("thesis", ""),
            "r1_brief_md": r1.get("brief_markdown", ""),
            "r1_assumptions": r1.get("key_assumptions") or [],
            "r1_premortem": r1.get("premortem_failure_mode", ""),
            "r1_evidence": r1.get("evidence_cited") or [],
            "r2_stance": r2.get("updated_stance", ""),
            "r2_confidence": int(r2.get("updated_confidence", 0)) if r2 else 0,
            "r2_strongest_attack": r2.get("strongest_attack_against_peer", ""),
            "r2_concession": r2.get("concession_or_update", ""),
            "r2_flip_condition": r2.get("flip_condition", ""),
            "r2_brief_md": r2.get("rebuttal_markdown", ""),
        }
        seat_bundle_list.append(seat_rec)
        transcript_blocks.append(
            f"### {meta['label']} (`{key}`, {meta['kind']})\n"
            f"- **R1:** {seat_rec['r1_stance']} ({seat_rec['r1_confidence']}%) — {seat_rec['r1_thesis']}\n"
            f"- **R1 Pre-Mortem:** {seat_rec['r1_premortem']}\n"
            f"- **R1 Brief:**\n{seat_rec['r1_brief_md']}\n"
            + (
                f"- **R2 Cross-Exam:** {seat_rec['r2_stance']} ({seat_rec['r2_confidence']}%)\n"
                f"  - Attack: {seat_rec['r2_strongest_attack']}\n"
                f"  - Concession: {seat_rec['r2_concession']}\n"
                f"  - Flip Condition: {seat_rec['r2_flip_condition']}\n"
                f"  - Rebuttal:\n{seat_rec['r2_brief_md']}\n"
                if r2
                else ""
            )
        )

    arbiter_prompt = (
        "You are the **Lead Arbiter (Chair)** of an adversarial Executive Council. "
        "Synthesize all counselor rounds and empirical tie-breaker evidence into a decisive, high-rigor "
        "Executive Decision Record.\n\n"
        "Arbitration Rules:\n"
        "- NEVER average conflicting positions into vague compromise mush. Rule explicitly on every fault line.\n"
        "- Steelman the strongest rejected alternative honestly, then state the exact deciding reason it lost.\n"
        "- Classify the decision honestly as `type1_irreversible`, `type2_reversible`, or `hybrid`.\n"
        "- Define concrete, falsifiable `kill_criteria` (combining `premortem`, `kill_criterion`, `go_gate`, and `dissent_trigger`).\n"
        "- In `decision_artifact_md`, output a complete, publication-grade Markdown Decision Record including:\n"
        "  1. Bottom-Line Ruling & Door Classification\n"
        "  2. Seat Scorecard & R1->R2 Belief-Update Table\n"
        "  3. Evidence Base & Unresolved Unknowns\n"
        "  4. Fault Lines & Explicit Rulings (plus Runner-Up Steelman)\n"
        "  5. Pre-Mortem, Kill Criteria & Hard Go/No-Go Gates\n"
        "  6. Concrete Execution Sequence & Revisit Trigger\n"
        "- Do NOT edit any files.\n\n"
        f"## Original Question\n{question}\n\n"
        f"## Phase 0 Shared Evidence Dossier\n{context or '(none)'}\n\n"
        + (
            f"## Mid-Debate Empirical Tie-Breaker\n{json.dumps(tie_breaker_result, indent=2, ensure_ascii=False)}\n\n"
            if tie_breaker_result.get("resolved_facts")
            else ""
        )
        + "## Full Counselor Deliberation Transcript\n"
        + "\n".join(transcript_blocks)
    )

    verdict: Dict[str, Any] = await agent(
        arbiter_prompt,
        schema=ARBITER_SCHEMA,
        role="Lead Arbiter",
        type_name="self",
        model="inherit",
    )

    log(f"Arbiter Ruling -> {verdict.get('verdict_stance')} ({verdict.get('confidence')}%, {verdict.get('consensus_ratio')})")

    return {
        "tier": tier,
        "engine": "run_workflow",
        "model_policy": "inherit",
        "seats": seat_bundle_list,
        "tie_breaker_evidence": [
            {
                "source_kind": "tie_breaker",
                "title": f.get("title", ""),
                "claim": f.get("claim", ""),
                "verification": f.get("verification", "verified"),
                "citation": f.get("citation", ""),
            }
            for f in (tie_breaker_result.get("resolved_facts") or [])
        ],
        "verdict": verdict,
    }
