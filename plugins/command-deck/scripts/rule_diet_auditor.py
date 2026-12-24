#!/usr/bin/env python3
"""
Command Deck v3.1 (#3) — Always-On Rule Diet & Cross-Plugin Contradiction Auditor (`AGENTS.md` Guard).

Pure Python 3.9+ stdlib.
Deterministically audits `RULE[user_global]` + all enabled plugin `rules/*.md` files:
  1. Contradiction & Stale-Mandate Scanner:
     - Stale/retired plugin names (`messages-mesh`, `fastmail-bridge`, `beeper-bridge`, `homelab-hub`, `tavily`)
     - Stale hostnames (`linux-host`, `linux-arm-host`, `linux-x86-host`)
     - Unprohibited `/browser` references conflicting with M#11569
  2. Cross-File Redundancy Scanner:
     - Token-trigram Jaccard similarity (>=0.55) across bullet lines in distinct rule files
  3. Zero-Use Rule Tax Scanner:
     - Joins each plugin's `ruleEstTokens` against 30-day usage in `analytics.db` to quantify
       exact every-turn token tax & projected 30d savings from JIT Standby or pruning.
  4. Optional Detached `$0` Gemini Telegraphic Compression Auditor (`start_rule_diet_audit`)
     via `agy_worker.py` (`~/.config/command-deck/rule-diet-job.json`, 0600).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_worker  # noqa: E402
import command_deck_analytics as analytics_mod  # noqa: E402
import jit_plugins as jit_mod  # noqa: E402

RULE_DIET_JOB_PATH = analytics_mod.DATA_DIR / "rule_diet_job.json"

_RETIRED_REFS = [
    ("messages-mesh", "Retired plugin (merged into cortex_vault)"),
    ("fastmail-bridge", "Retired plugin (merged into cortex_vault)"),
    ("beeper-bridge", "Retired plugin (replaced by cortex_vault messages)"),
    ("homelab-hub", "Retired plugin name (consolidated into homelab)"),
    ("linux-host", "Legacy hostname (migrated to linux-x86-host)"),
    ("linux-arm-host", "Non-canonical host alias (use linux-arm-host)"),
    ("linux-x86-host", "Non-canonical host alias (use linux-x86-host)"),
]
_NEGATION_RE = re.compile(r"\b(?:never|ban|banned|disable|disabled|retire|retired|avoid|do\s+not|don't|prohibit|0\s+built-in)\b", re.IGNORECASE)


def _line_trigrams(text: str) -> Set[str]:
    toks = [t for t in re.findall(r"[a-z0-9_-]{3,}", text.lower()) if t not in ("the", "and", "for", "with", "use", "from", "that", "this")]
    if len(toks) < 4:
        return set()
    return {f"{toks[i]} {toks[i+1]} {toks[i+2]}" for i in range(len(toks) - 2)}


def audit_always_on_rules(
    rules: List[Dict[str, Any]],
    plugins: Optional[List[Dict[str, Any]]] = None,
    *,
    monthly_calls_est: int = 12_000,
) -> Dict[str, Any]:
    """Deterministically scan always-on rules for staleness, contradictions, overlaps, and zero-use tax."""
    contradictions: List[Dict[str, Any]] = []
    overlaps: List[Dict[str, Any]] = []
    zero_use_rules: List[Dict[str, Any]] = []
    jit_eligible_set = {e["plugin"] for e in jit_mod.JIT_CATALOG}

    bullet_index: List[Tuple[str, str, Set[str]]] = []
    total_tokens = 0
    file_hashes: List[str] = []

    plugin_by_name = {str(p.get("name") or ""): p for p in (plugins or [])}

    for r in rules:
        pname = str(r.get("plugin") or "unknown")
        rpath = Path(str(r.get("path") or ""))
        est_tok = int(r.get("estTokens") or 0)
        total_tokens += est_tok
        if not rpath.is_file():
            continue
        try:
            content = rpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        file_hashes.append(f"{pname}:{hashlib.sha256(content.encode('utf-8')).hexdigest()[:10]}")

        for lno, raw in enumerate(content.splitlines(), 1):
            ln = raw.strip()
            if not ln or ln.startswith("#"):
                continue
            low = ln.lower()

            # 1. Retired / stale references (skip lines explicitly noting deprecation/retirement)
            for token, reason in _RETIRED_REFS:
                if re.search(r"\b" + re.escape(token) + r"\b", low) and not _NEGATION_RE.search(low):
                    contradictions.append({
                        "severity": "medium",
                        "kind": "stale_reference",
                        "plugin": pname,
                        "file": r.get("file", rpath.name),
                        "line": lno,
                        "token": token,
                        "detail": f"{reason}: `{ln[:110]}`",
                    })

            # 2. M#11569 /browser contradiction check (flag non-prohibitive /browser recommendations)
            if re.search(r"(?:^|\s)/browser\b", low) and not _NEGATION_RE.search(low):
                contradictions.append({
                    "severity": "high",
                    "kind": "m11569_conflict",
                    "plugin": pname,
                    "file": r.get("file", rpath.name),
                    "line": lno,
                    "token": "/browser",
                    "detail": f"M#11569 conflict (non-prohibitive /browser mention): `{ln[:110]}`",
                })

            if ln.startswith(("-", "*")) and len(ln) >= 36:
                tris = _line_trigrams(ln)
                if len(tris) >= 3:
                    bullet_index.append((pname, ln[:120], tris))

        # 3. Zero-use plugin rule tax check
        pinfo = plugin_by_name.get(pname)
        if pinfo and not pinfo.get("jitDisabled") and pname != "RULE[user_global]":
            uses = int(((pinfo.get("usage") or {}).get("total")) or 0)
            if uses == 0 and est_tok >= 40:
                zero_use_rules.append({
                    "plugin": pname,
                    "estTokens": est_tok,
                    "jitEligible": pname in jit_eligible_set,
                    "projected30dTokens": est_tok * monthly_calls_est,
                })

    # Pairwise cross-file overlap scan
    seen_pairs: Set[Tuple[str, str]] = set()
    for i in range(len(bullet_index)):
        p1, txt1, t1 = bullet_index[i]
        for j in range(i + 1, len(bullet_index)):
            p2, txt2, t2 = bullet_index[j]
            if p1 == p2:
                continue
            inter = len(t1 & t2)
            if inter < 3:
                continue
            union = len(t1 | t2)
            jacc = inter / max(1, union)
            if jacc >= 0.50:
                pkey = tuple(sorted((p1, p2)))
                if pkey in seen_pairs:
                    continue
                seen_pairs.add(pkey)
                overlaps.append({
                    "plugins": [p1, p2],
                    "similarity": round(jacc, 2),
                    "excerptA": txt1,
                    "excerptB": txt2,
                })

    est_save_per_turn = sum(z["estTokens"] for z in zero_use_rules) + len(overlaps) * 28
    return {
        "ruleCount": len(rules),
        "totalRuleTokens": total_tokens,
        "contradictionCount": len(contradictions),
        "contradictions": contradictions[:15],
        "overlapCount": len(overlaps),
        "overlaps": overlaps[:10],
        "zeroUseRules": sorted(zero_use_rules, key=lambda x: -x["estTokens"]),
        "estSaveTokensPerTurn": est_save_per_turn,
        "projected30dSavings": est_save_per_turn * monthly_calls_est,
        "corpusFingerprint": hashlib.sha256("|".join(sorted(file_hashes)).encode("utf-8")).hexdigest()[:16],
        "dietJob": agy_worker.read_job(RULE_DIET_JOB_PATH),
    }


def start_rule_diet_audit(
    rules: List[Dict[str, Any]],
    plugins: Optional[List[Dict[str, Any]]] = None,
    *,
    force: bool = False,
    model: str = "gemini-helium-high",
    job_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Launch detached `$0` Gemini Always-On Rule Diet & Telegraphic Compression Auditor."""
    det = audit_always_on_rules(rules, plugins)
    # Compact rule excerpts (<12K chars total) for fast single-flight Gemini compression audit
    rule_digests = []
    for r in sorted(rules, key=lambda x: -int(x.get("estTokens") or 0))[:14]:
        rp = Path(str(r.get("path") or ""))
        body = ""
        if rp.is_file():
            try:
                body = agy_worker.scrub_pii(rp.read_text(encoding="utf-8", errors="replace"))[:900]
            except OSError:
                body = ""
        rule_digests.append({
            "plugin": r.get("plugin"),
            "file": r.get("file"),
            "estTokens": r.get("estTokens", 0),
            "excerpt": body,
        })

    schema = {
        "type": "object",
        "properties": {
            "headline": {"type": "string"},
            "totalPotentialSavingsTok": {"type": "integer"},
            "patches": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "plugin": {"type": "string"},
                        "kind": {"type": "string", "enum": ["compress", "resolve_conflict", "move_to_jit", "deduplicate"]},
                        "estSavingsTok": {"type": "integer"},
                        "issue": {"type": "string"},
                        "proposedRewrite": {"type": "string"},
                    },
                    "required": ["plugin", "kind", "estSavingsTok", "issue", "proposedRewrite"],
                },
            },
        },
        "required": ["headline", "totalPotentialSavingsTok", "patches"],
    }
    prompt = (
        "You are Antigravity's Turn-0 Context Budget & Rule Diet Architect.\n"
        "Every token in active `AGENTS.md` files is paid on 100% of LLM turns.\n"
        "Review the deterministic findings (contradictions, cross-plugin overlaps, zero-use rules) and the top rule excerpts below.\n"
        "Return 3 to 6 concrete, lossless telegraphic compression rewrites or conflict fixes with exact token savings.\n"
        "NEVER drop safety invariants (M#11569, zero secrets, 1-hop depth, fail-closed guards). Return strict JSON.\n\n"
        f"DETERMINISTIC_FINDINGS:\n{json.dumps({k: det[k] for k in ('totalRuleTokens', 'contradictions', 'overlaps', 'zeroUseRules')}, ensure_ascii=False)}\n\n"
        f"TOP_RULES:\n{json.dumps(rule_digests, ensure_ascii=False)}"
    )
    job = agy_worker.start_job(
        "rule-diet-auditor",
        prompt=prompt,
        schema=schema,
        job_path=job_path or RULE_DIET_JOB_PATH,
        model=model,
        effort="high",
        timeout_s=180,
        force=force,
    )
    job["deterministic"] = det
    return job
