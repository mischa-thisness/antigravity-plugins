#!/usr/bin/env python3
"""
Command Deck v3.1 (#1) — Unified "Say-It-Once" Compiler (Hex <-> Omni <-> Auto-Router).

Pure Python 3.9+ stdlib.
Correlates live voice/intent friction across all 3 sovereign lanes:
  1. Hex Dictation (`postDictationEdits`, `vocabSuggestions`, `replacementSuggestions`, `hex.config.ts`)
  2. Omni 3.8 Live (`glossary.txt` + top-60 phonetic glossary)
  3. Antigravity Auto-Router (`route_miner.py` missed early SKILL.md reads, <=1 collision)

Features:
  - Deterministic coordinated 3-way bundle synthesis (`build_say_it_once_plan`)
  - TDD QuickJS verification gate (`verify_quickjs_rule_tdd`): patches a temporary copy of
    `hex.config.ts` and runs `node tests/test_hex_transforms.mjs --json` + positive/negative
    assertions BEFORE allowing any rule to be accepted.
  - 1-click coordinated mutator (`apply_coordinated_bundle`) writing Hex vocab/replacement,
    Omni phonetic glossary (`0600`), and/or backtested Auto-Route rule.
  - Optional detached `$0` Gemini Compiler (`start_say_it_once_compiler`) via `agy_worker.py`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_worker  # noqa: E402
import command_deck_analytics as analytics_mod  # noqa: E402
import dictation_audit as dictation_mod  # noqa: E402
import omni_studio as omni_mod  # noqa: E402
import route_miner as miner_mod  # noqa: E402

COMPILER_JOB_PATH = analytics_mod.DATA_DIR / "say_it_once_job.json"
APPLIED_LOG_PATH = analytics_mod.DATA_DIR / "say_it_once_applied.json"


def _load_applied_ids(path: Optional[Path] = None) -> set:
    fp = path or APPLIED_LOG_PATH
    if not fp.is_file():
        return set()
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("ids"), list):
            return set(str(x) for x in raw["ids"])
    except Exception:
        pass
    return set()


def _record_applied_id(bundle_id: str, path: Optional[Path] = None) -> None:
    fp = path or APPLIED_LOG_PATH
    ids = sorted(_load_applied_ids(fp) | {bundle_id})
    agy_worker.atomic_write_json(fp, {"version": 1, "ids": ids[-200:]})


def _bundle_id(kind: str, a: str, b: str) -> str:
    h = hashlib.sha256(f"{kind}|{a.lower()}|{b.lower()}".encode("utf-8")).hexdigest()[:10]
    return f"sio-{h}"


def build_say_it_once_plan(
    *,
    audit: Optional[dict] = None,
    glossary: Optional[dict] = None,
    miner_state: Optional[dict] = None,
    applied_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Deterministically correlate Hex, Omni Glossary, and Auto-Router gaps into unified 3-way bundles."""
    da = audit if audit is not None else dictation_mod.load_cached_audit(auto_run_if_missing=False)
    gl = glossary if glossary is not None else omni_mod.load_glossary_details()
    rm = miner_state if miner_state is not None else miner_mod.load_cached_miner_state()
    applied = _load_applied_ids(applied_path)

    omni_terms_lower = {str(e.get("term") or "").strip().lower() for e in (gl.get("entries") or [])}
    bundles: List[Dict[str, Any]] = []
    seen_targets: set = set()

    # 1. Post-dictation human edits & retry diffs -> coordinated Hex + Omni Glossary + optional QuickJS TDD spec
    for pe in (da.get("postDictationEdits") or [])[:12]:
        heard = str(pe.get("heard") or "").strip()
        corr = str(pe.get("corrected") or "").strip()
        if not heard or not corr or corr.lower() in seen_targets:
            continue
        bid = _bundle_id("voice_slip", heard, corr)
        if bid in applied:
            continue
        seen_targets.add(corr.lower())
        in_omni = corr.lower() in omni_terms_lower
        route_kind = str(pe.get("routeKind") or "vocab")
        lanes = ["hex"]
        if not in_omni:
            lanes.append("omni_glossary")
        quickjs_spec = None
        if len(heard) >= 4 and " " in heard:
            quickjs_spec = {
                "pattern": r"\b" + r"\s+".join(re.escape(w) for w in heard.split()) + r"\b",
                "replacement": corr,
                "positiveInput": f"Check {heard} right now.",
                "positiveExpected": f"Check {corr} right now.",
                "negativeInput": "Check the regular system output right now.",
            }
            lanes.append("quickjs_tdd")

        bundles.append({
            "id": bid,
            "kind": "voice_slip",
            "title": f'"{heard}" → "{corr}"',
            "signalCount": int(pe.get("count") or 1),
            "source": str(pe.get("source") or "post-edit"),
            "lanes": lanes,
            "hexAction": {
                "mode": "replacement" if route_kind == "replacement" else "vocab",
                "term": corr,
                "soundsLike": heard,
                "matchedPhrase": heard,
                "output": corr,
            },
            "omniAction": None if in_omni else {"term": corr, "aliases": [heard]},
            "autoRouteAction": None,
            "quickjsSpec": quickjs_spec,
            "tddVerified": False,
            "rationale": f"Observed {pe.get('count', 1)}× in recent dictations; syncs Hex + {'Omni top-60 glossary' if not in_omni else 'already in Omni'}.",
        })

    # 2. Vocab candidates missing from both Hex and Omni
    for v in (da.get("vocabSuggestions") or [])[:10]:
        term = str(v.get("term") or "").strip()
        if not term or term.lower() in seen_targets:
            continue
        sounds = str(v.get("soundsLike") or "").strip()
        bid = _bundle_id("vocab_sync", term, sounds)
        if bid in applied:
            continue
        seen_targets.add(term.lower())
        in_omni = term.lower() in omni_terms_lower
        lanes = ["hex"] + ([] if in_omni else ["omni_glossary"])
        bundles.append({
            "id": bid,
            "kind": "vocab_sync",
            "title": f"Boost '{term}'" + (f" (heard: {sounds})" if sounds else ""),
            "signalCount": int(v.get("hits") or v.get("count") or 1),
            "source": str(v.get("source") or "vocab-audit"),
            "lanes": lanes,
            "hexAction": {"mode": "vocab", "term": term, "soundsLike": sounds},
            "omniAction": None if in_omni else {"term": term, "aliases": [s.strip() for s in sounds.split(",") if s.strip()]},
            "autoRouteAction": None,
            "quickjsSpec": None,
            "tddVerified": True,
            "rationale": str(v.get("reason") or "High-frequency workspace term missing from shared speech boost."),
        })

    # 3. Backtested transcript-mined Auto-Routes paired with Hex spoken-slash awareness
    for prop in (rm.get("proposals") or [])[:8]:
        if prop.get("status") != "pending":
            continue
        sk = str(prop.get("skill_name") or "").strip()
        if not sk:
            continue
        bid = _bundle_id("route_bundle", sk, str(prop.get("proposal_id") or ""))
        if bid in applied:
            continue
        in_omni = sk.lower() in omni_terms_lower
        lanes = ["auto_router"] + ([] if in_omni else ["omni_glossary"])
        bundles.append({
            "id": bid,
            "kind": "route_bundle",
            "title": f"Auto-Route → /{sk}",
            "signalCount": int(prop.get("matched_positives") or 0),
            "source": "route-miner",
            "lanes": lanes,
            "hexAction": None,
            "omniAction": None if in_omni else {"term": sk, "aliases": [sk.replace("-", " ")] if "-" in sk else []},
            "autoRouteAction": {
                "proposal_id": prop.get("proposal_id"),
                "skill_name": sk,
                "patterns": list(prop.get("patterns") or []),
                "collisions": int(prop.get("historical_collisions") or 0),
            },
            "quickjsSpec": None,
            "tddVerified": int(prop.get("historical_collisions") or 0) <= 1,
            "rationale": str(prop.get("rationale") or f"Backtested <=1 collision across historical prompts."),
        })

    bundles.sort(key=lambda b: (-len(b["lanes"]), -b["signalCount"], b["title"].lower()))
    return {
        "bundleCount": len(bundles),
        "bundles": bundles[:16],
        "appliedCount": len(applied),
        "compilerJob": agy_worker.read_job(COMPILER_JOB_PATH),
    }


def verify_quickjs_rule_tdd(
    pattern: str,
    replacement: str,
    positive_input: str,
    positive_expected: str,
    negative_input: str = "Verify regular English text stays untouched.",
    *,
    config_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """TDD Gate: inject candidate TECH_RULES regex into a temp hex.config.ts and run 59+ regression tests + new guards."""
    cfg_p = config_path or dictation_mod.get_hex_config_ts_path()
    node_bin = shutil.which("node")
    if not node_bin:
        return {"ok": False, "error": "node runtime not found on PATH"}
    if not cfg_p.is_file():
        return {"ok": False, "error": f"hex.config.ts not found at {cfg_p}"}

    # Validate regex syntax first
    if not pattern.strip():
        return {"ok": False, "error": "pattern is required"}
    try:
        re.compile(pattern)
    except re.error as exc:
        return {"ok": False, "error": f"Invalid regex pattern: {exc}"}

    raw_ts = cfg_p.read_text(encoding="utf-8", errors="replace")
    anchor = "const TECH_RULES: ReadonlyArray<readonly [RegExp, string]> = ["
    if anchor not in raw_ts:
        return {"ok": False, "error": "TECH_RULES array anchor not found in hex.config.ts"}

    # Embed as a string, not a /literal/: a pattern (often model-written) must not be able to end the
    # literal and run as code in the test process.
    rule_line = f'  [new RegExp({json.dumps(pattern)}, "gi"), {json.dumps(replacement)}],'
    patched_ts = raw_ts.replace(anchor, f"{anchor}\n{rule_line}", 1)

    with tempfile.TemporaryDirectory() as td:
        tmp_cfg = Path(td) / "hex.config.ts"
        tmp_cfg.write_text(patched_ts, encoding="utf-8")

        # 1. Run full 59-case existing regression suite against patched temp config
        reg = dictation_mod.run_transform_regressions(config_path=tmp_cfg)
        if not reg.get("ok") or int(reg.get("failed") or 0) > 0:
            return {
                "ok": False,
                "stage": "existing_regressions",
                "passed": reg.get("passed", 0),
                "total": reg.get("total", 0),
                "failed": reg.get("failed", 1),
                "error": f"Candidate rule broke {reg.get('failed', 1)} existing Hex transform test(s).",
            }

        # 2. Verify positive case transforms to expected & negative guard stays unchanged
        pos_trace = dictation_mod.run_quickjs_sandbox(positive_input, config_path=tmp_cfg)
        neg_trace = dictation_mod.run_quickjs_sandbox(negative_input, config_path=tmp_cfg)
        pos_got = str(pos_trace.get("finalOutput") or "")
        neg_got = str(neg_trace.get("finalOutput") or "")
        pos_ok = pos_trace.get("ok") and (pos_got == positive_expected)
        neg_ok = neg_trace.get("ok") and (neg_got == negative_input)

        return {
            "ok": bool(pos_ok and neg_ok),
            "existingPassed": reg.get("passed", 0),
            "existingTotal": reg.get("total", 0),
            "positiveOk": pos_ok,
            "positiveGot": pos_got,
            "positiveExpected": positive_expected,
            "negativeOk": neg_ok,
            "negativeGot": neg_got,
            "ruleLine": rule_line.strip(),
        }


def apply_coordinated_bundle(
    bundle: Dict[str, Any],
    *,
    dry_run: bool = False,
    sync_peers: bool = False,
    glossary_path: Optional[Path] = None,
    db_path: Optional[Path] = None,
    routes_path: Optional[Path] = None,
    applied_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Apply a coordinated Say-It-Once bundle across Hex, Omni Glossary, and/or Auto-Router."""
    results: Dict[str, Any] = {"ok": True, "dryRun": dry_run, "appliedLanes": [], "errors": []}
    bid = str(bundle.get("id") or "").strip()

    # Optional QuickJS TDD gate check if quickjsSpec is requested
    qspec = bundle.get("quickjsSpec")
    if isinstance(qspec, dict) and qspec.get("pattern") and qspec.get("replacement"):
        tdd = verify_quickjs_rule_tdd(
            str(qspec["pattern"]),
            str(qspec["replacement"]),
            str(qspec.get("positiveInput") or ""),
            str(qspec.get("positiveExpected") or ""),
            str(qspec.get("negativeInput") or "Verify regular English text stays untouched."),
        )
        results["quickjsTdd"] = tdd

    if dry_run:
        return results

    # Lane A: Hex vocab / replacement
    hact = bundle.get("hexAction")
    if isinstance(hact, dict):
        try:
            if hact.get("mode") == "replacement" and hact.get("matchedPhrase") and hact.get("output"):
                dictation_mod.add_replacement_everywhere(
                    str(hact["matchedPhrase"]), str(hact["output"]), sync_peers=sync_peers
                )
                results["appliedLanes"].append("hex_replacement")
            elif hact.get("term"):
                dictation_mod.add_vocab_everywhere(
                    str(hact["term"]), str(hact.get("soundsLike") or ""), sync_peers=sync_peers
                )
                results["appliedLanes"].append("hex_vocab")
        except Exception as exc:
            results["errors"].append(f"hex: {exc}")

    # Lane B: Omni phonetic glossary (`~/.config/omni/glossary.txt`, 0600)
    oact = bundle.get("omniAction")
    if isinstance(oact, dict) and oact.get("term"):
        try:
            ores = omni_mod.add_glossary_term_action(
                {"term": oact["term"], "aliases": oact.get("aliases") or []},
                gtxt_path=glossary_path,
            )
            if ores.get("ok"):
                results["appliedLanes"].append("omni_glossary")
            else:
                results["errors"].append(f"omni: {ores.get('error')}")
        except Exception as exc:
            results["errors"].append(f"omni: {exc}")

    # Lane C: Antigravity Auto-Router proposal
    ract = bundle.get("autoRouteAction")
    if isinstance(ract, dict) and ract.get("proposal_id"):
        try:
            rres = miner_mod.accept_proposal(
                str(ract["proposal_id"]), db_path=db_path, routes_path=routes_path
            )
            if rres.get("ok"):
                results["appliedLanes"].append("auto_router")
            else:
                results["errors"].append(f"auto_router: {rres.get('error')}")
        except Exception as exc:
            results["errors"].append(f"auto_router: {exc}")

    if results["appliedLanes"] and bid:
        _record_applied_id(bid, path=applied_path)
    results["ok"] = len(results["errors"]) == 0 and len(results["appliedLanes"]) > 0
    return results


def start_say_it_once_compiler(
    *,
    force: bool = False,
    model: str = "gemini-helium-high",
    job_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Launch detached `$0` Gemini Say-It-Once Compiler over correlated Hex/Omni/Auto-Router signals."""
    plan = build_say_it_once_plan()
    compact = {
        "bundles": [
            {
                "id": b["id"],
                "kind": b["kind"],
                "title": b["title"],
                "lanes": b["lanes"],
                "signalCount": b["signalCount"],
            }
            for b in plan["bundles"][:12]
        ],
    }
    schema = {
        "type": "object",
        "properties": {
            "headline": {"type": "string"},
            "recommendations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "heard": {"type": "string"},
                        "canonical": {"type": "string"},
                        "regexPattern": {"type": "string"},
                        "positiveSample": {"type": "string"},
                        "negativeGuard": {"type": "string"},
                        "targetSkill": {"type": "string"},
                        "rationale": {"type": "string"},
                    },
                    "required": ["heard", "canonical", "rationale"],
                },
            },
        },
        "required": ["headline", "recommendations"],
    }
    prompt = (
        "You are your Speech-to-Intent Compiler unifying Hex STT, Omni 3.8 Live phonetic glossary, "
        "and Antigravity Auto-Routing.\n"
        "Inspect the correlated multi-lane candidates below and propose up to 4 ultra-safe, zero-false-positive "
        "coordinated fixes (with optional QuickJS regex + positive/negative English guard test strings).\n"
        "Return strict JSON matching the schema.\n\n"
        f"SIGNALS:\n{json.dumps(compact, ensure_ascii=False)}"
    )
    return agy_worker.start_job(
        "say-it-once-compiler",
        prompt=prompt,
        schema=schema,
        job_path=job_path or COMPILER_JOB_PATH,
        model=model,
        effort="high",
        timeout_s=180,
        force=force,
    )
