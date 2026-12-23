#!/usr/bin/env python3
"""
Unit, workflow, primary_fetch, epistemic firewall, security, and stdio MCP E2E tests
for Deep Research & Evidence Ledger v3.0.
Pure Python stdlib unittest (zero external dependencies, zero live network required).
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
LIB_PATH = PLUGIN_ROOT / "skills" / "deep-research" / "scripts" / "research_lib.py"
UI_HTML_PATH = SCRIPTS_DIR / "research_ui.html"
MCP_SCRIPT = SCRIPTS_DIR / "research_mcp.py"
RULES_AGENTS_MD = PLUGIN_ROOT / "rules" / "AGENTS.md"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import primary_fetch  # noqa: E402
import research_db  # noqa: E402
import research_mcp  # noqa: E402


def _load_research_lib():
    spec = importlib.util.spec_from_file_location("research_lib_test", str(LIB_PATH))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestResearchDb(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "ledger.db"
        self.conn = research_db.connect_db(self.db_path)

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def test_secret_and_private_redaction(self) -> None:
        tok_sk = "sk-" + "1234567890" + "abcdefghijklmnop"
        tok_sk2 = "sk-" + "abcdefghij" + "klmnopqrstuvwxyz"
        tok_gh = "ghp_" + "a" * 30
        tok_op = "ops_" + "b" * 30
        tok_g = "AIza" + "SyD" + "1" * 32
        tok_jwt = "eyJ" + "hbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxIn0." + "abc1234567890"
        secret_q = f"Audit {tok_sk} and {tok_gh} plus <private>top secret note</private> and Bearer {tok_jwt}"
        bundle = research_db.upsert_session(
            self.conn,
            title=f"Secret Hygiene Check {tok_sk2}",
            question=secret_q,
            notes=tok_op,
            claims=[{"claim_text": f"Found {tok_g} in logs"}],
        )
        blob = json.dumps(bundle)
        self.assertNotIn(tok_sk, blob)
        self.assertNotIn(tok_sk2, blob)
        self.assertNotIn(tok_gh, blob)
        self.assertNotIn("top secret note", blob)
        self.assertNotIn(tok_op, blob)
        self.assertNotIn(tok_g, blob)
        self.assertNotIn(tok_jwt, blob)
        self.assertIn("[REDACTED_", blob)

    def test_source_dedup_upgrade_and_primary_ratio(self) -> None:
        b1 = research_db.upsert_session(
            self.conn,
            title="SQLite WAL Investigation",
            question="How does WAL behave under concurrency?",
            tier="deep",
            mode="hybrid",
            phase="phase1_scouts",
            tracks=[
                {"track_key": "docs", "track_label": "Official Docs", "role_kind": "scout", "tool_lane": "search_web", "status": "done", "budget_used": 4, "budget_max": 10, "primary_sources_found": 1},
            ],
            sources=[
                {"track_key": "docs", "title": "SQLite WAL", "url": "https://sqlite.org/wal.html", "source_tier": "primary", "fetch_method": "search_snippet"},
                {"track_key": "docs", "title": "Blog Summary", "url": "https://blog.example.com/wal", "source_tier": "secondary", "fetch_method": "search_snippet"},
            ],
        )
        self.assertEqual(b1["telemetry"]["primary_ratio_pct"], 0)
        self.assertEqual(b1["telemetry"]["snippet_only_count"], 2)

        sid = b1["session"]["id"]
        b2 = research_db.upsert_session(
            self.conn,
            session_id=sid,
            phase="phase2_skeptic_gaps",
            sources=[
                {"track_key": "docs", "title": "SQLite WAL Spec", "url": "https://sqlite.org/wal.html", "source_tier": "primary", "fetch_method": "browser_read", "quote_excerpt": "Readers do not block writers."},
            ],
        )
        self.assertEqual(b2["telemetry"]["source_count"], 2)
        self.assertEqual(b2["telemetry"]["primary_source_count"], 1)
        self.assertEqual(b2["telemetry"]["primary_ratio_pct"], 50)
        self.assertEqual(b2["sources"][0]["fetch_method"], "browser_read")

    def test_record_dossier_fts_lifecycle_and_analytics(self) -> None:
        b = research_db.upsert_session(
            self.conn,
            title="HippoRAG vs Dense Vectors",
            question="Compare HippoRAG 2-hop PPR against dense vector retrieval.",
            workspace="cortex-memory",
            tier="deep",
            mode="academic",
        )
        sid = b["session"]["id"]
        done = research_db.record_dossier(
            self.conn,
            session_id=sid,
            executive_summary="HippoRAG 2-hop PPR outperforms dense-only retrieval on multi-hop queries. Stdlib SQLite keeps cold boot under 10ms.",
            evidence_grade="A",
            confidence=92,
            tags="hipporag,sqlite,retrieval",
            sources=[
                {"title": "HippoRAG arXiv", "url": "https://arxiv.org/abs/2405.14831", "source_tier": "academic", "fetch_method": "academic_api", "published_date": "2024-11-18"},
                {"title": "Vendor Blog", "url": "https://vendor.example.org/bench", "source_tier": "secondary", "fetch_method": "search_snippet"},
            ],
            claims=[
                {"track_key": "academic", "claim_text": "HippoRAG improves multi-hop QA recall by up to 20%.", "category": "benchmark", "verification": "verified", "confidence": 91, "source_urls": ["https://arxiv.org/abs/2405.14831"], "source_tier": "academic", "laundering_flag": False},
                {"track_key": "skeptic", "claim_text": "Vendor 10x claim omitted cold-start import latency.", "category": "counter_evidence", "verification": "contested", "confidence": 75, "source_urls": ["https://vendor.example.org/bench"], "source_tier": "secondary", "laundering_flag": True, "auditor_note": "Laundered vendor chart"},
            ],
            conflicts=[
                {"topic": "Cold-start latency", "position_a": "Sub-2ms warm", "position_b": "180ms cold wheel import", "resolution": "Prefer stdlib SQLite for CLI/MCP", "severity": "high", "resolved": True}
            ],
            gaps=[
                {"question": "50k row NTFS benchmark?", "reason": "Only 5k tested", "impact": "medium", "suggested_next_step": "Run synthetic benchmark"}
            ],
        )
        self.assertEqual(done["session"]["evidence_grade"], "A")
        self.assertEqual(done["telemetry"]["laundering_flags"], 1)
        self.assertEqual(done["telemetry"]["open_gaps"], 1)

        res = research_db.query_sessions(self.conn, query="HippoRAG multi-hop")
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["items"][0]["id"], sid)

        gap_id = done["gaps"][0]["id"]
        claim_id = done["claims"][0]["id"]
        upd = research_db.update_dossier_lifecycle(
            self.conn,
            session_id=sid,
            cortex_logged=True,
            cortex_memory_id=420,
            cortex_memory_uuid="uuid-420-abc",
            council_session_id="CNL-20261206-ABCD",
            gap_id=gap_id,
            gap_status="resolved",
            claim_id=claim_id,
            claim_verification="refuted",
        )
        self.assertTrue(upd["session"]["cortex_logged"])
        self.assertEqual(upd["session"]["cortex_memory_id"], 420)
        self.assertEqual(upd["session"]["cortex_memory_uuid"], "uuid-420-abc")
        self.assertEqual(upd["session"]["council_session_id"], "CNL-20261206-ABCD")
        self.assertEqual(upd["telemetry"]["open_gaps"], 0)

        stats = research_db.get_research_analytics(self.conn)
        self.assertEqual(stats["schema_version"], 3)
        self.assertEqual(stats["completed_sessions"], 1)
        self.assertEqual(stats["uncommitted_cortex"], 0)
        self.assertEqual(stats["council_escalated"], 1)
        self.assertEqual(stats["laundering_catches"], 1)
        self.assertGreaterEqual(len(stats["top_domains"]), 1)

        self.assertTrue(research_db.delete_session(self.conn, sid))
        self.assertEqual(research_db.query_sessions(self.conn)["total"], 0)

    def test_v3_prospective_firewall_k1_fragility_and_mode_aware_repo_grade(self) -> None:
        # 1. Impossible-state clamping: laundering_flag=True NEVER stays verified; retracted clamps <=25%
        sources = [
            {"title": "Primary Doc", "url": "https://docs.example.org/spec", "source_tier": "primary", "fetch_method": "primary_read"},
            {"title": "Snippet Blog", "url": "https://blog.example.org/post", "source_tier": "secondary", "fetch_method": "search_snippet"},
            {"title": "Retracted Study", "url": "https://doi.org/10.1016/retracted", "source_tier": "academic", "fetch_method": "academic_api", "retracted": True},
        ]
        claims = [
            {"claim_text": "Laundered claim falsely marked verified", "category": "metric", "verification": "verified", "confidence": 96, "laundering_flag": True, "source_urls": ["https://docs.example.org/spec"], "evidence_quote": "Quoted benchmark number from blog"},
            {"claim_text": "Snippet-only benchmark marked verified", "category": "benchmark", "verification": "verified", "confidence": 90, "laundering_flag": False, "source_urls": ["https://blog.example.org/post"], "evidence_quote": "10x speedup in synthetic run"},
            {"claim_text": "Cites retracted paper", "category": "fact", "verification": "verified", "confidence": 88, "laundering_flag": False, "source_urls": ["https://doi.org/10.1016/retracted"], "evidence_quote": "Reported large clinical effect size"},
            {"claim_text": "Single-origin primary claim", "category": "fact", "verification": "corroborated", "confidence": 90, "laundering_flag": False, "source_urls": ["https://docs.example.org/spec"], "evidence_quote": "Exact verified primary specification statement"},
        ]
        fw = research_db.verify_evidence_pack(sources, claims, mode="web", tier="deep", enforce_mutations=True)
        self.assertEqual(fw["claims"][0]["verification"], "contested")
        self.assertLessEqual(fw["claims"][0]["confidence"], 45)
        self.assertEqual(fw["claims"][1]["verification"], "unverified")
        self.assertLessEqual(fw["claims"][1]["confidence"], 55)
        self.assertEqual(fw["claims"][2]["verification"], "refuted")
        self.assertLessEqual(fw["claims"][2]["confidence"], 25)
        # Single-origin corroborated downgraded to verified and counted as k=1 fragile
        self.assertEqual(fw["claims"][3]["verification"], "verified")
        self.assertEqual(fw["claims"][3]["k_origins"], 1)
        self.assertGreaterEqual(fw["metrics"]["k1_fragile_claims"], 1)

        # 2. Mode-aware single-repo audit CAN achieve Grade A (`file://` + `#L` fragment matching!)
        repo_sources = [
            {"title": "research_lib.py", "url": "file:///repo/scripts/research_lib.py", "source_tier": "local_code", "fetch_method": "repo_read"},
            {"title": "test_deep_research.py", "url": "file:///repo/tests/test_deep_research.py", "source_tier": "local_code", "fetch_method": "repo_read"},
            {"title": "Live CLI probe", "url": "file:///repo/scratch/probe.py", "source_tier": "primary", "fetch_method": "empirical_probe"},
        ]
        repo_claims = [
            {"claim_text": "Core engine enforces model inherit", "category": "architecture", "verification": "corroborated", "confidence": 95, "source_urls": ["file:///repo/scripts/research_lib.py#L10-L40", "file:///repo/tests/test_deep_research.py#L180-L220"], "evidence_quote": "Always passes model='inherit' across all tracks"},
            {"claim_text": "Skeptic caveat verified live", "category": "counter_evidence", "verification": "verified", "confidence": 92, "source_urls": ["file:///repo/scratch/probe.py"], "evidence_quote": "Live execution confirmed rate-limit behavior"},
        ]
        fw_repo = research_db.verify_evidence_pack(repo_sources, repo_claims, mode="repo", tier="deep", enforce_mutations=True)
        self.assertEqual(fw_repo["metrics"]["structural_grade_ceiling"], "A")
        self.assertEqual(fw_repo["metrics"]["confidence_cap"], 92)
        self.assertEqual(fw_repo["claims"][0]["verification"], "corroborated")
        self.assertEqual(fw_repo["claims"][0]["k_origins"], 2)

    def test_zombie_track_reconciliation_preflight_grounding_and_crdt_sync(self) -> None:
        # Create completed dossier with a verified prior, a poison-well laundering trap, and an open gap
        b = research_db.upsert_session(
            self.conn,
            title="Quantum Bell Verification Prior",
            question="Verify Bell test supermartingale bounds",
            workspace="PhysProof",
            tracks=[
                {"track_key": "stale_phase0_track", "status": "running", "role_kind": "scout"},
                {"track_key": "real_track", "status": "done", "role_kind": "academic"},
            ],
        )
        sid = b["session"]["id"]
        done = research_db.record_dossier(
            self.conn,
            session_id=sid,
            executive_summary="Supermartingale verified. Legacy claim debunked.",
            evidence_grade="B",
            confidence=82,
            tracks=[{"track_key": "real_track", "status": "done", "role_kind": "academic"}],
            claims=[
                {"track_key": "real_track", "claim_text": "Ville supermartingale holds for finite Hensen Bell trials.", "verification": "verified", "confidence": 90, "source_urls": ["https://example.org/hensen"]},
                {"track_key": "real_track", "claim_text": "Legacy blog claimed Bell p-value was 0.0001 without heralding filter.", "verification": "contested", "confidence": 40, "laundering_flag": True, "auditor_note": "Circular blog"},
            ],
            gaps=[{"question": "Check Shalm HDF5 Bell block batching latency", "impact": "high"}],
        )
        t_status = {t["track_key"]: t["status"] for t in done["tracks"]}
        self.assertEqual(t_status["real_track"], "done")
        self.assertEqual(t_status["stale_phase0_track"], "stalled_cancelled")

        # Cross-dossier claims_fts preflight grounding finds prior + poison-well + open gap
        pf = research_db.preflight_grounding(self.conn, "Bell supermartingale Hensen Shalm", workspace="PhysProof", include_x_research=False)
        self.assertGreaterEqual(len(pf["verified_priors"]), 1)
        self.assertGreaterEqual(len(pf["poison_well_tombstones"]), 1)
        self.assertGreaterEqual(len(pf["matching_open_gaps"]), 1)

        # Council pack export
        pack = research_db.export_council_pack(self.conn, sid)
        self.assertEqual(pack["source_session_id"], sid)
        self.assertEqual(len(pack["evidence"]), 2)
        self.assertEqual(len(pack["empirical_claims_to_verify"]), 1)

        # Schema v2 LWW CRDT snapshot sync into a fresh peer DB
        snap = research_db.export_sync_snapshot(self.conn)
        peer_db = Path(self._tmp.name) / "peer_ledger.db"
        pconn = research_db.connect_db(peer_db)
        try:
            m1 = research_db.merge_sync_snapshot(pconn, snap)
            self.assertEqual(m1["imported"], 1)
            m2 = research_db.merge_sync_snapshot(pconn, snap)
            self.assertEqual(m2["skipped"], 1)
            pb = research_db.get_session_bundle(pconn, sid)
            self.assertEqual(pb["session"]["evidence_grade"], "B")
        finally:
            pconn.close()


class TestPrimaryFetchParsers(unittest.TestCase):
    def test_latexml_math_dedup_and_arxiv_normalization(self) -> None:
        base, exact = primary_fetch.normalize_arxiv_id("https://arxiv.org/abs/2405.14831v2")
        self.assertEqual(base, "2405.14831")
        self.assertEqual(exact, "2405.14831v2")

        sample_html = (
            '<div class="ltx_document"><h1 class="ltx_title">Test Paper</h1>'
            '<h2 class="ltx_title_section">1 Method</h2>'
            '<p>Energy is <math alttext="E=mc^2"><mrow><mi>E</mi><mo>=</mo><mi>m</mi><msup><mi>c</mi><mn>2</mn></msup></mrow>'
            '<annotation encoding="application/x-tex">E=mc^2</annotation></math> exactly.</p>'
            '<div class="ltx_theorem">Theorem 1: Bound holds.</div></div>'
        )
        p = primary_fetch.LaTeXMLParser()
        p.feed(sample_html)
        out = p.finalize()
        self.assertTrue(out["has_ltx_root"])
        self.assertEqual(out["equation_count"], 1)
        method_sec = [s for s in out["sections"] if "Method" in s["heading"]][0]
        # Must emit $E=mc^2$ ONCE without duplicated MathML/annotation child text!
        self.assertEqual(method_sec["text"].count("E=mc^2"), 1)
        self.assertEqual(len(out["theorems"]), 1)

    def test_jats_body_detection(self) -> None:
        xml_full = "<article><front><article-meta><title-group><article-title>Alpha</article-title></title-group></article-meta></front><body><sec><title>Results</title><p>Effect was 2.4x.</p></sec></body></article>"
        parsed = primary_fetch._parse_jats_xml(xml_full)
        self.assertTrue(parsed["has_body"])
        self.assertIn("2.4x", parsed["content"])

        xml_stub = "<article><front><article-meta><abstract><p>Abstract only.</p></abstract></article-meta></front></article>"
        parsed_stub = primary_fetch._parse_jats_xml(xml_stub)
        self.assertFalse(parsed_stub["has_body"])


class TestResearchWorkflowLib(unittest.TestCase):
    def test_deep_tier_runs_all_phases_and_honors_inherit_model(self) -> None:
        mod = _load_research_lib()
        seen_models: List[str] = []
        seen_phases: List[str] = []

        def fake_agent(prompt, schema=None, role=None, type_name="self", workspace="inherit", model=None):
            seen_models.append(str(model))

            async def _run():
                r = str(role or "")
                if "Planner" in r:
                    return {
                        "title": "Test Deep Investigation",
                        "complexity_class": "comparative",
                        "output_profile": "decision",
                        "hypotheses": [{"id": "H1", "statement": "X beats Y", "null_falsifier": "Latency > 50ms"}],
                        "tracks": [
                            {"track_key": "t1", "track_label": "Primary Spec", "role_kind": "scout", "tool_lane": "hybrid", "sub_question": "Spec check?", "budget_max": 8},
                            {"track_key": "t2", "track_label": "Repo Audit", "role_kind": "repo_inspector", "tool_lane": "local_repo", "sub_question": "Code check?", "budget_max": 8},
                        ],
                        "skeptic_angle": "Check failure modes",
                    }
                if r.startswith("Scout"):
                    return {
                        "track_key": "t1" if "Primary" in r else "t2",
                        "findings_summary": f"Findings for {r}",
                        "budget_used": 4,
                        "sources": [
                            {"title": f"Official Spec {r}", "url": "https://example.org/spec" if "Primary" in r else "https://docs.other.org/code", "source_tier": "primary", "fetch_method": "primary_read", "published_date": "2026-11-01"}
                        ],
                        "claims": [
                            {"claim_text": f"Claim from {r}", "category": "fact", "confidence": 88, "evidence_quote": "Exact verified specification quote from primary doc", "source_urls": ["https://example.org/spec" if "Primary" in r else "https://docs.other.org/code"], "source_tier": "primary"}
                        ],
                        "browser_urls_needed": ["https://example.org/pricing"] if "Primary" in r else [],
                        "gaps": ["Missing edge case"],
                    }
                if "Skeptic" in r:
                    return {
                        "track_key": "skeptic",
                        "findings_summary": "Found one key caveat.",
                        "budget_used": 5,
                        "sources": [{"title": "Postmortem", "url": "https://postmortem.example.net/inc", "source_tier": "primary", "fetch_method": "primary_read"}],
                        "claims": [{"claim_text": "Fails under >10k concurrent writers", "category": "counter_evidence", "confidence": 90, "evidence_quote": "Observed write timeout above 10k writers", "source_urls": ["https://postmortem.example.net/inc"], "source_tier": "primary"}],
                        "browser_urls_needed": [],
                        "gaps": [],
                    }
                if "Auditor" in r:
                    return {
                        "audit_summary": "Audited 3 claims via delta patches; 0 laundering flags.",
                        "evidence_grade": "A",
                        "overall_confidence": 95,  # Intentionally above 92% ceiling to verify capping!
                        "claim_audits": [
                            {"claim_id": "C1", "entailment": "entailed", "verification": "verified", "confidence": 90, "laundering_flag": False, "auditor_note": "Primary verified"},
                            {"claim_id": "C2", "entailment": "entailed", "verification": "verified", "confidence": 90, "laundering_flag": False, "auditor_note": "Primary verified"},
                            {"claim_id": "C3", "entailment": "entailed", "verification": "verified", "confidence": 90, "laundering_flag": False, "auditor_note": "Counter-evidence verified"},
                        ],
                        "conflicts": [],
                        "gaps": [{"question": "Missing edge case", "reason": "Not measured", "impact": "low", "suggested_next_step": "Run test"}],
                        "kg_candidates": [{"subject": "X", "predicate": "outperforms", "object": "Y", "confidence": 90}],
                    }
                return {
                    "title": "Test Deep Investigation",
                    "executive_summary": "Sentence one. Sentence two.",
                    "evidence_grade": "A",
                    "confidence": 95,
                    "tags": "test,primary",
                    "report_artifact_md": "# Test Deep Investigation\n\nSee [Spec](https://example.org/spec) and [Postmortem](https://postmortem.example.net/inc).",
                }

            return _run()

        async def fake_parallel(items, fn):
            return await asyncio.gather(*(fn(x) for x in items))

        res = asyncio.run(
            mod.execute_research(
                {"question": "Compare X vs Y", "tier": "deep", "mode": "hybrid", "cross_model_audit": "off", "enable_preflight": False},
                agent=fake_agent,
                parallel=fake_parallel,
                phase=lambda p: seen_phases.append(p),
                log=lambda *a: None,
            )
        )
        self.assertTrue(all(m == "inherit" for m in seen_models), f"Expected all inherit, got {seen_models}")
        self.assertEqual(len(seen_phases), 5)
        self.assertEqual(res["evidence_grade"], "A")
        # Proper-scoring ceiling caps 95% -> 92%!
        self.assertEqual(res["confidence"], 92)
        self.assertEqual(res["browser_urls_needed"], ["https://example.org/pricing"])
        self.assertEqual(len(res["tracks"]), 4)
        self.assertEqual(len(res["sources"]), 3)
        # All 3 raw claims preserved losslessly via delta merger!
        self.assertEqual(len(res["claims"]), 3)
        self.assertEqual(res["audit_metrics"]["citation_support_rate"], 100)
        self.assertEqual(res["audit_metrics"]["effective_citations"], 2)

    def test_quick_tier_enforces_snippet_cap_and_fast_path(self) -> None:
        mod = _load_research_lib()
        roles_called: List[str] = []

        def fake_agent(prompt, schema=None, role=None, type_name="self", workspace="inherit", model=None):
            roles_called.append(str(role))
            self.assertEqual(model, "inherit")

            async def _run():
                if "Planner" in str(role):
                    return {
                        "title": "Quick Check",
                        "tracks": [{"track_key": "t1", "track_label": "Fast Scout", "role_kind": "scout", "tool_lane": "search_web", "sub_question": "Quick Q?"}],
                        "skeptic_angle": "N/A",
                    }
                if str(role).startswith("Scout"):
                    return {
                        "track_key": "t1",
                        "findings_summary": "Snippet-only finding",
                        "budget_used": 2,
                        "sources": [{"title": "Snippet Result", "url": "https://snippet.example.com/a", "source_tier": "primary", "fetch_method": "search_snippet"}],
                        "claims": [{"claim_text": "Snippet metric claim", "category": "metric", "confidence": 92, "source_urls": ["https://snippet.example.com/a"], "source_tier": "primary"}],
                        "gaps": [],
                    }
                return {"title": "Quick Check", "executive_summary": "Fast answer. Verified.", "evidence_grade": "B", "confidence": 85, "report_artifact_md": "# Quick Check"}

            return _run()

        async def fake_parallel(items, fn):
            return await asyncio.gather(*(fn(x) for x in items))

        res = asyncio.run(
            mod.execute_research(
                {"question": "Quick check", "tier": "quick", "mode": "web", "enable_preflight": False},
                agent=fake_agent,
                parallel=fake_parallel,
                phase=lambda p: None,
                log=lambda *a: None,
            )
        )
        self.assertFalse(any("Skeptic" in r or "Auditor" in r for r in roles_called))
        self.assertEqual(res["tier"], "quick")
        # v3.0 Guarded Quick enforces snippet cap (cannot mark search_snippet metric verified!)
        self.assertEqual(res["claims"][0]["verification"], "unverified")
        self.assertLessEqual(res["claims"][0]["confidence"], 55)
        self.assertEqual(res["evidence_grade"], "D")

    def test_claude_blind_review_quota_gate_and_lossless_100_claims(self) -> None:
        mod = _load_research_lib()
        with tempfile.TemporaryDirectory() as tmp:
            bf_dir = Path(tmp)
            cache = bf_dir / "claude_usage_cache.json"
            cache.write_text(
                json.dumps({"raw": {"five_hour": None, "seven_day": {"utilization": 28.0, "resets_at": "2099-01-01T00:00:00+00:00"}}}),
                encoding="utf-8",
            )
            old_bf = os.environ.get("BITFLUX_DIR")
            os.environ["BITFLUX_DIR"] = str(bf_dir)
            try:
                ok_hr, hr, _ = mod.check_bitflux_claude_headroom(60.0)
                self.assertTrue(ok_hr)
                self.assertEqual(hr, 72.0)

                # Below 60% headroom (used 45% -> 55% remaining) MUST block auto-enable
                cache.write_text(
                    json.dumps({"raw": {"five_hour": {"utilization": 45.0, "resets_at": "2099-01-01T00:00:00+00:00"}, "seven_day": {"utilization": 10.0, "resets_at": "2099-01-01T00:00:00+00:00"}}}),
                    encoding="utf-8",
                )
                ok_hr2, hr2, _ = mod.check_bitflux_claude_headroom(60.0)
                self.assertFalse(ok_hr2)
                self.assertEqual(hr2, 55.0)
            finally:
                if old_bf is None:
                    os.environ.pop("BITFLUX_DIR", None)
                else:
                    os.environ["BITFLUX_DIR"] = old_bf

        # 100-claim lossless merger + cross-model split detection
        raw_100 = [{"track_key": f"t{(i % 4) + 1}", "claim_text": f"Claim {i+1}", "category": "fact", "confidence": 85, "source_tier": "primary"} for i in range(100)]
        gemini_d = {"claim_audits": [{"claim_id": f"C{i+1}", "entailment": "entailed", "verification": "verified", "confidence": 88, "laundering_flag": False, "auditor_note": "ok"} for i in range(100)]}
        claude_d = {"claim_audits": [{"claim_id": "C100", "entailment": "overstated", "verification": "contested", "confidence": 55, "laundering_flag": False, "auditor_note": "Scope exceeds quote"}]}
        merged = mod._merge_audit_deltas(raw_100, gemini_d, "2026-12-22", claude_audit=claude_d)
        self.assertEqual(len(merged), 100)
        self.assertTrue(merged[99].get("cross_model_split"))
        self.assertEqual(merged[99]["verification"], "contested")

        # Regression test: balanced parentheses in DOI / Wikipedia links (e.g., Elsevier S0140-6736(97)11096-0)
        doi_url = "https://api.openalex.org/works/https://doi.org/10.1016/S0140-6736(97)11096-0"
        lint = mod.lint_report_citations(
            f"See [Lancet Retraction]({doi_url}) for details.",
            [{"url": doi_url}],
        )
        self.assertEqual(lint["citation_support_rate"], 100)
        self.assertEqual(lint["unlisted_urls"], [])


class TestResearchMcpProtocolAndUi(unittest.TestCase):
    def test_ui_html_and_turn0_rules_budget(self) -> None:
        html = UI_HTML_PATH.read_text(encoding="utf-8")
        self.assertNotIn("<script src=", html.lower())
        self.assertNotIn("onclick=", html.lower())
        self.assertIn("ui/initialize", html)
        self.assertIn("ev.source !== window.parent", html)
        self.assertIn("syncLivePolling", html)
        self.assertIn('id="councilModal"', html)
        self.assertIn('id="kgModal"', html)
        self.assertIn('id="diffModal"', html)
        self.assertIn("computeSensitivityCascade", html)
        self.assertIn('data-action="toggle-sim"', html)
        self.assertIn('data-action="resolve-forecast"', html)
        self.assertIn('data-action="run-watchtower"', html)
        self.assertIn('id="nrCreative"', html)
        self.assertIn('data-action="sync-peers"', html)
        for tab in ("observatory", "claims", "sources", "conflicts", "archive", "analytics"):
            self.assertIn(f'id="pane-{tab}"', html)

        # Turn-0 Zero-Growth Guardrail: rules/AGENTS.md <= 1,087 chars (zero growth over v3.0.1!)
        rules_txt = RULES_AGENTS_MD.read_text(encoding="utf-8")
        self.assertLessEqual(len(rules_txt), 1087)

    def test_mcp_stdio_e2e_confinement_and_zero_new_model_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "e2e.db"
            good_md = Path(tmp) / "dossier.md"
            tok = "ghp_" + "z" * 30
            good_md.write_text(f"# Verified Dossier\nHello world. Secret {tok} must redact.", encoding="utf-8")
            bad_secret = Path(tmp) / "secret.json"
            bad_secret.write_text('{"token":"nope"}', encoding="utf-8")

            # Outside-root .txt file MUST be refused by safe_artifact_path confinement!
            with tempfile.TemporaryDirectory() as outside_tmp:
                outside_txt = Path(outside_tmp) / "outside_notes.txt"
                outside_txt.write_text("sensitive outside root", encoding="utf-8")

                proc = subprocess.Popen(
                    [sys.executable, str(MCP_SCRIPT), "--db", str(db_path)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                assert proc.stdin and proc.stdout

                def rpc(req: Dict[str, Any]) -> Dict[str, Any]:
                    proc.stdin.write((json.dumps(req) + "\n").encode("utf-8"))
                    proc.stdin.flush()
                    line = proc.stdout.readline()
                    return json.loads(line.decode("utf-8"))

                try:
                    init = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-01-26"}})
                    self.assertEqual(init["result"]["serverInfo"]["name"], "deep-research-ledger")
                    self.assertEqual(init["result"]["serverInfo"]["version"], "3.5.0")

                    tools_res = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                    tools = {t["name"]: t for t in tools_res["result"]["tools"]}
                    model_tools = [t["name"] for t in tools_res["result"]["tools"] if "model" in t["_meta"]["ui"]["visibility"]]
                    # Zero-Turn-0-Growth invariant: strictly 5 lazy model-visible tools!
                    self.assertEqual(len(model_tools), 5)
                    self.assertFalse(tools["open_research_hub"]["_meta"].get("antigravity/alwaysLoad", False))
                    self.assertFalse(tools["research_session_upsert"]["_meta"].get("antigravity/alwaysLoad", False))
                    self.assertEqual(tools["open_research_hub"]["_meta"]["ui"]["resourceUri"], "ui://deep-research/ledger.html")
                    self.assertEqual(tools["open_research_hub"]["_meta"]["com.google.antigravity/ui"]["entrypoints"], [{"type": "aux_pane", "title": "Research"}, {"type": "global", "title": "Research"}])
                    self.assertEqual(tools["research_ui_bootstrap"]["_meta"]["ui"]["visibility"], ["app"])

                    res_read = rpc({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "ui://deep-research/ledger.html"}})
                    self.assertEqual(res_read["result"]["contents"][0]["mimeType"], "text/html;profile=mcp-app")
                    self.assertIn("<title>Research</title>", res_read["result"]["contents"][0]["text"])

                    up = rpc({
                        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                        "params": {"name": "research_session_upsert", "arguments": {"title": "E2E Research", "question": "Test question", "tier": "deep", "mode": "repo"}},
                    })
                    sid = up["result"]["structuredContent"]["session_id"]

                    rec = rpc({
                        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                        "params": {
                            "name": "research_record_dossier",
                            "arguments": {
                                "session_id": sid,
                                "executive_summary": "Verified end to end. Ready to ship.",
                                "evidence_grade": "A",
                                "confidence": 94,
                                "artifact_path": str(good_md),
                            },
                        },
                    })
                    self.assertFalse(rec["result"].get("isError", False))

                    hub = rpc({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "open_research_hub", "arguments": {}}})
                    self.assertEqual(hub["result"]["structuredContent"]["active_bundle"]["session"]["id"], sid)

                    # Read-time redaction verified!
                    art_ok = rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "research_ui_read_artifact", "arguments": {"session_id": sid}}})
                    self.assertTrue(art_ok["result"]["structuredContent"]["exists"])
                    self.assertIn("Verified Dossier", art_ok["result"]["structuredContent"]["content"])
                    self.assertNotIn(tok, art_ok["result"]["structuredContent"]["content"])
                    self.assertIn("[REDACTED_GH_TOKEN]", art_ok["result"]["structuredContent"]["content"])

                    # Pointing artifact_path at a .json file MUST be refused
                    rpc({
                        "jsonrpc": "2.0", "id": 8, "method": "tools/call",
                        "params": {"name": "research_dossier_update", "arguments": {"session_id": sid, "artifact_path": str(bad_secret)}},
                    })
                    art_blocked = rpc({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "research_ui_read_artifact", "arguments": {"session_id": sid}}})
                    self.assertFalse(art_blocked["result"]["structuredContent"]["exists"])

                    # Pointing artifact_path at an outside-root .txt file MUST be refused by safe_artifact_path()!
                    rpc({
                        "jsonrpc": "2.0", "id": 10, "method": "tools/call",
                        "params": {"name": "research_dossier_update", "arguments": {"session_id": sid, "artifact_path": str(outside_txt)}},
                    })
                    art_outside = rpc({"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "research_ui_read_artifact", "arguments": {"session_id": sid}}})
                    self.assertFalse(art_outside["result"]["structuredContent"]["exists"])

                    # Export Council Pack via existing lazy research_dossier_update(action="export_council_pack")
                    cpack = rpc({
                        "jsonrpc": "2.0", "id": 12, "method": "tools/call",
                        "params": {"name": "research_dossier_update", "arguments": {"session_id": sid, "action": "export_council_pack"}},
                    })
                    self.assertEqual(cpack["result"]["structuredContent"]["council_pack"]["source_session_id"], sid)

                    # App-only HUD actions: export_council_pack, kg_preview, and sync_peers (guarded by DEEP_RESEARCH_NO_SYNC)
                    ui_cp = rpc({
                        "jsonrpc": "2.0", "id": 13, "method": "tools/call",
                        "params": {"name": "research_ui_mutate", "arguments": {"action": "export_council_pack", "session_id": sid}},
                    })
                    self.assertEqual(ui_cp["result"]["structuredContent"]["council_pack"]["source_session_id"], sid)

                    ui_kg = rpc({
                        "jsonrpc": "2.0", "id": 14, "method": "tools/call",
                        "params": {"name": "research_ui_mutate", "arguments": {"action": "kg_preview", "session_id": sid}},
                    })
                    self.assertEqual(ui_kg["result"]["structuredContent"]["session_id"], sid)
                    self.assertIsInstance(ui_kg["result"]["structuredContent"]["kg_candidates"], list)
                finally:
                    proc.stdin.close()
                    proc.stdout.close()
                    if proc.stderr:
                        proc.stderr.close()
                    proc.wait(timeout=5)


class TestResearchSyncAndKgDerivation(unittest.TestCase):
    def test_sync_cli_roundtrip_no_pingpong_and_no_sync_guard(self) -> None:
        import research_sync

        # Cross-OS remote research dir derivation
        self.assertEqual(
            research_sync._remote_research_dir({"os": "linux", "cortex_dir": "/home/username/.gemini/cortex"}),
            "/home/username/.config/deep-research",
        )
        self.assertEqual(
            research_sync._remote_research_dir({"os": "darwin", "cortex_dir": "/Users/username/.gemini/cortex"}),
            "/Users/username/.config/deep-research",
        )
        self.assertEqual(
            research_sync._remote_research_dir({"os": "windows", "cortex_dir": r"C:\Users\username\.gemini\cortex"}),
            r"C:\Users\username\.config\deep-research",
        )

        # CORTEX_NO_SYNC / DEEP_RESEARCH_NO_SYNC guard MUST short-circuit
        old = os.environ.get("DEEP_RESEARCH_NO_SYNC")
        os.environ["DEEP_RESEARCH_NO_SYNC"] = "1"
        try:
            sk = research_sync.sync_with_peers()
            self.assertTrue(sk["ok"])
            self.assertEqual(sk.get("skipped"), "DEEP_RESEARCH_NO_SYNC")
        finally:
            if old is None:
                os.environ.pop("DEEP_RESEARCH_NO_SYNC", None)
            else:
                os.environ["DEEP_RESEARCH_NO_SYNC"] = old

        # Two isolated ledgers round-trip via CLI --export -> --merge-file -> --out
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            db_a = t / "a" / "ledger.db"
            db_b = t / "b" / "ledger.db"
            snap_in = t / "snap_in.json"
            snap_out = t / "snap_out.json"

            ca = research_db.connect_db(db_a)
            try:
                up = research_db.upsert_session(ca, title="Sync Alpha", question="How does CRDT sync converge?", workspace="demo")
                sid = up["session"]["id"]
                research_db.record_dossier(
                    ca,
                    session_id=sid,
                    executive_summary="CRDT sync converges deterministically.",
                    evidence_grade="A",
                    confidence=90,
                    claims=[
                        {
                            "claim_text": "LWW by updated_at converges cleanly without mutating historical grades.",
                            "category": "architecture",
                            "verification": "verified",
                            "confidence": 91,
                            "source_tier": "local_code",
                            "source_urls": ["file:///repo/sync.py"],
                        }
                    ],
                )
                bundle_a = research_db.get_session_bundle(ca, sid)
                kg_derived = research_db.derive_kg_candidates(bundle_a)
                self.assertEqual(len(kg_derived), 1)
                self.assertEqual(kg_derived[0]["predicate"], "uses_architecture")
            finally:
                ca.close()

            sync_script = SCRIPTS_DIR / "research_sync.py"
            p1 = subprocess.run([sys.executable, str(sync_script), "--db-path", str(db_a), "--export", str(snap_in)], capture_output=True, text=True)
            self.assertEqual(p1.returncode, 0, p1.stderr)
            p2 = subprocess.run(
                [sys.executable, str(sync_script), "--db-path", str(db_b), "--merge-file", str(snap_in), "--out", str(snap_out)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(p2.returncode, 0, p2.stderr)
            merge_stats = json.loads(p2.stdout.strip())
            self.assertEqual(merge_stats["imported"], 1)
            self.assertFalse(snap_in.exists())

            # Merging post-merge snapshot back into A MUST skip 100% (zero LWW ping-pong!)
            ca2 = research_db.connect_db(db_a)
            try:
                back = research_db.merge_sync_snapshot(ca2, json.loads(snap_out.read_text(encoding="utf-8")), heal_paths=True, db_path=db_a)
                self.assertEqual(back["imported"], 0)
                self.assertEqual(back["skipped"], 1)
            finally:
                ca2.close()

            # Peer B claims_fts MUST be searchable immediately
            cb = research_db.connect_db(db_b)
            try:
                pf = research_db.preflight_grounding(cb, "CRDT converges", include_x_research=False)
                self.assertGreaterEqual(len(pf["verified_priors"]), 1)
                snap_b = research_db.export_sync_snapshot(cb)
                z_wire = research_sync._encode_wire_snapshot(snap_b, force_zlib=True)
                self.assertIn("zlib+b64", z_wire)
                decoded = research_sync._decode_wire_snapshot(z_wire)
                self.assertEqual(decoded["session_count"], 1)
            finally:
                cb.close()


class TestCI9QuoteDriftAndLineage(unittest.TestCase):
    def test_dual_cache_alias_botwall_and_mathml_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_cd = os.environ.get("DEEP_RESEARCH_CACHE_DIR")
            os.environ["DEEP_RESEARCH_CACHE_DIR"] = tmp
            try:
                # Bot-wall shell MUST be rejected from fulltext caching
                bot_html = "<html><head><title>Just a moment...</title></head><body>Checking your browser before accessing. Cloudflare Ray ID: deadbeef.</body></html>"
                self.assertTrue(primary_fetch.is_bot_wall_shell(bot_html, "Checking your browser before accessing."))
                stored_bot = primary_fetch.store_cached_fulltext("https://blocked.example.org/doc", bot_html, content_type="text/html")
                self.assertFalse(stored_bot)

                # MathML HTML stores dual-normalized text once without doubling and resolves via arXiv/DOI aliases
                math_html = (
                    '<div class="ltx_document"><h1 class="ltx_title">Scaling Study</h1>'
                    '<h2 class="ltx_title_section">Results</h2>'
                    '<p>Under synthetic conditions only, throughput scales as '
                    '<math alttext="1000 \\times N"><mrow><mn>1000</mn><mo>×</mo><mi>N</mi></mrow></math> '
                    'with 42.5% gain across 120 trials.</p></div>'
                )
                ok = primary_fetch.store_cached_fulltext(
                    "https://arxiv.org/html/2601.12345v2",
                    math_html,
                    content_type="text/html",
                )
                self.assertTrue(ok)
                # Lookup via DOI alias and abs alias MUST hit cached fulltext!
                hit_doi = primary_fetch.lookup_cached_fulltext("https://doi.org/10.48550/arXiv.2601.12345")
                self.assertTrue(hit_doi["found"])
                self.assertTrue(hit_doi["is_fulltext"])
                self.assertIn("1000 × N", hit_doi["norm_unicode"])
                self.assertIn("1000 \\times N", hit_doi["norm_tex"])
                self.assertEqual(hit_doi["norm_unicode"].count("1000"), 1)
            finally:
                if old_cd is None:
                    os.environ.pop("DEEP_RESEARCH_CACHE_DIR", None)
                else:
                    os.environ["DEEP_RESEARCH_CACHE_DIR"] = old_cd

    def test_quote_drift_microscope_and_nonmutating_hedge_advisory(self) -> None:
        full_doc = (
            "In preliminary synthetic benchmarks limited to 120 small-sample trials, "
            "Model X may improve retrieval precision by 42.5% over baseline. "
            "However, Model Y does not improve latency under concurrent write load."
        )
        sources = [
            {"title": "Primary Paper", "url": "https://docs.example.org/study", "source_tier": "academic", "fetch_method": "primary_read", "fulltext": full_doc},
            {"title": "PDF Only", "url": "https://docs.example.org/paper.pdf", "source_tier": "academic", "fetch_method": "academic_api"},
        ]
        claims = [
            # C1: Exact match + dropped hedges ("preliminary", "synthetic", "may") + added booster ("proves") -> non-mutating advisory!
            {
                "claim_text": "Model X proves retrieval precision improves by 42.5% universally.",
                "category": "metric",
                "verification": "verified",
                "confidence": 88,
                "evidence_quote": "Model X may improve retrieval precision by 42.5% over baseline.",
                "source_urls": ["https://docs.example.org/study"],
            },
            # C2: Deterministic numeric alteration ("42.5%" -> "84.5%") -> QUOTE_DRIFT clamp!
            {
                "claim_text": "Model X improved retrieval precision by 84.5%.",
                "category": "metric",
                "verification": "verified",
                "confidence": 91,
                "evidence_quote": "Model X may improve retrieval precision by 84.5% over baseline.",
                "source_urls": ["https://docs.example.org/study"],
            },
            # C3: Deterministic negation flip ("does not improve" -> "improves") -> QUOTE_DRIFT clamp!
            {
                "claim_text": "Model Y improves latency under concurrent write load.",
                "category": "benchmark",
                "verification": "verified",
                "confidence": 90,
                "evidence_quote": "Model Y improves latency under concurrent write load.",
                "source_urls": ["https://docs.example.org/study"],
            },
            # C4: PDF / metadata-only with no cached fulltext -> non-penalizing UNVERIFIABLE_NO_FULLTEXT!
            {
                "claim_text": "PDF study reported 15ms median latency.",
                "category": "metric",
                "verification": "verified",
                "confidence": 85,
                "evidence_quote": "Median latency measured at 15ms across runs.",
                "source_urls": ["https://docs.example.org/paper.pdf"],
            },
        ]
        fw = research_db.verify_evidence_pack(sources, claims, mode="academic", tier="deep", enforce_mutations=True)
        c1, c2, c3, c4 = fw["claims"]
        # C1: exact quote + non-mutating hedge warning (keeps verified & 88%!)
        self.assertEqual(c1["quote_drift_status"], "exact")
        self.assertTrue(c1["hedge_warning"])
        self.assertEqual(c1["verification"], "verified")
        self.assertEqual(c1["confidence"], 88)
        self.assertIn("[ADVISORY:missing_hedge]", c1["auditor_note"])
        # C2 & C3: deterministic numeric/negation drift clamped to contested <= 55%!
        self.assertEqual(c2["quote_drift_status"], "quote_drift")
        self.assertEqual(c2["verification"], "contested")
        self.assertLessEqual(c2["confidence"], 55)
        self.assertEqual(c3["quote_drift_status"], "quote_drift")
        self.assertEqual(c3["verification"], "contested")
        self.assertLessEqual(c3["confidence"], 55)
        # C4: non-penalizing unverifiable_no_fulltext!
        self.assertEqual(c4["quote_drift_status"], "unverifiable_no_fulltext")
        self.assertEqual(c4["verification"], "verified")
        self.assertEqual(c4["confidence"], 85)

    def test_1hop_openalex_lineage_collapse_and_velocity_seminal_filter(self) -> None:
        # Pair 1 (S1 & S2 on DIFFERENT domains): S2 directly cites S1 (W100001) -> MUST collapse k_origins to 1!
        # Pair 2 (S3 & S4 on DIFFERENT domains): share only seminal high-velocity anchor W999999 (2024, 2400 cites -> 1200/yr >= 750) -> MUST NOT collapse!
        sources = [
            {"title": "Root Study", "url": "https://journal-a.example.org/p1", "source_tier": "academic", "fetch_method": "academic_api", "openalex_id": "https://openalex.org/W100001", "referenced_works": ["W200001", "W200002"]},
            {"title": "Derivative Study", "url": "https://journal-b.example.net/p2", "source_tier": "academic", "fetch_method": "academic_api", "openalex_id": "https://openalex.org/W100002", "referenced_works": ["W100001", "W200003"]},
            {"title": "Independent RL A", "url": "https://lab-c.example.edu/rl1", "source_tier": "academic", "fetch_method": "academic_api", "openalex_id": "https://openalex.org/W300001", "referenced_works": ["W999999", "W310001", "W310002", "W310003"]},
            {"title": "Independent RL B", "url": "https://lab-d.example.com/rl2", "source_tier": "academic", "fetch_method": "academic_api", "openalex_id": "https://openalex.org/W300002", "referenced_works": ["W999999", "W320001", "W320002", "W320003"]},
        ]
        work_meta = {"W999999": {"cited_by_count": 2400, "publication_year": 2024}}
        claims = [
            {"claim_text": "Claim citing direct parent and child across two domains", "category": "fact", "verification": "corroborated", "confidence": 90, "source_urls": ["https://journal-a.example.org/p1", "https://journal-b.example.net/p2"]},
            {"claim_text": "Claim corroborated by two independent RL labs sharing only a high-velocity anchor", "category": "fact", "verification": "corroborated", "confidence": 90, "source_urls": ["https://lab-c.example.edu/rl1", "https://lab-d.example.com/rl2"]},
        ]
        fw = research_db.verify_evidence_pack(sources, claims, mode="academic", tier="deep", as_of_date="2026-12-22", work_meta_map=work_meta, enforce_mutations=True)
        # Claim 1 collapses to k_origins=1 and downgrades from corroborated -> verified!
        self.assertEqual(fw["claims"][0]["k_origins"], 1)
        self.assertEqual(fw["claims"][0]["verification"], "verified")
        self.assertIn("[FIREWALL:lineage_collapse]", fw["claims"][0]["auditor_note"])
        # Claim 2 stays k_origins=2 and corroborated!
        self.assertEqual(fw["claims"][1]["k_origins"], 2)
        self.assertEqual(fw["claims"][1]["verification"], "corroborated")


class TestCI12EmpiricalProbes(unittest.TestCase):
    def test_exact_rational_grim_grimmer_bootstrap_and_denominator(self) -> None:
        import empirical_probes as ep

        # Exact GRIM: N=12, mean=3.45 is impossible (12*3.45 = 41.4; 41/12=3.42, 42/12=3.50)
        self.assertEqual(ep.grim_check("3.45", 12)["verdict"], "INCONSISTENT")
        self.assertEqual(ep.grim_check("3.50", 12)["verdict"], "CONSISTENT")
        # Allard (2018) & binary64 float tie bug regressions (exact Q rounding!):
        # 23/20 = 1.15 -> half_up rounds to 1.2 (NOT 1.1!); 107/40 = 2.675 -> half_even rounds to 2.68 (Python float round(2.675,2)==2.67!)
        from decimal import Decimal
        from fractions import Fraction
        self.assertEqual(ep._round_fraction_exact(Fraction(23, 20), 1, "half_up"), Decimal("1.2"))
        self.assertEqual(ep._round_fraction_exact(Fraction(107, 40), 2, "half_even"), Decimal("2.68"))
        # N=40 < 10^2 (unsaturated): 105/40 = 2.625 rounds to 2.63 under half_up, 2.62 under half_even!
        self.assertEqual(ep.grim_check("2.63", 40, rounding="half_up")["verdict"], "CONSISTENT")
        self.assertEqual(ep.grim_check("2.63", 40, rounding="half_even")["verdict"], "INCONSISTENT")
        # Granularity saturation guard (N * items >= 10^digits) & non-integer estimator guard
        self.assertEqual(ep.grim_check("1.2", 20, rounding="half_up")["verdict"], "INAPPLICABLE_OR_SATURATED")
        self.assertEqual(ep.grim_check("3.45", 100)["verdict"], "INAPPLICABLE_OR_SATURATED")
        self.assertEqual(ep.grim_check("3.45", 20, items_averaged=5)["verdict"], "INAPPLICABLE_OR_SATURATED")
        self.assertEqual(ep.grim_check("3.45", 12, data_type="weighted")["verdict"], "INAPPLICABLE_OR_SATURATED")
        self.assertEqual(ep.grim_check("3.45", 12, data_type="trimmed")["verdict"], "INAPPLICABLE_OR_SATURATED")

        # Exact Analytic-GRIMMER: sample [1, 1, 2, 2, 2, 3, 3, 4, 4, 5] -> N=10, sum=27, mean=2.70
        # sum_sq = 89; sample var = (89 - 72.9)/9 = 16.1/9 = 1.78888... -> sd = 1.33749... -> "1.34"
        # pop var = 16.1/10 = 1.61 -> sd = 1.26885... -> "1.27"
        self.assertEqual(ep.grimmer_check("2.70", "1.34", 10, bessel=True)["verdict"], "CONSISTENT")
        self.assertEqual(ep.grimmer_check("2.70", "1.27", 10, bessel=False)["verdict"], "CONSISTENT")
        # Impossible SD (fails parity/variance bounds for N=10, mean=2.70, sd=0.10 -> min possible sample SD >= 0.483)
        self.assertEqual(ep.grimmer_check("2.70", "0.10", 10, bessel=True)["verdict"], "INCONSISTENT")

        # Seeded bootstrap CI & denominator check
        bs = ep.bootstrap_ci([10.0, 12.0, 14.0, 16.0, 18.0], n_boot=500, seed=7)
        self.assertTrue(bs["ok"])
        self.assertAlmostEqual(bs["mean"], 14.0)
        self.assertLessEqual(bs["mean_ci"][0], 14.0)
        self.assertGreaterEqual(bs["mean_ci"][1], 14.0)
        self.assertEqual(ep.denominator_check(3, 7, "42.9%")["verdict"], "CONSISTENT")
        self.assertEqual(ep.denominator_check(3, 7, "45.0%")["verdict"], "INCONSISTENT")

    def test_spdx_ast_firewall_and_3layer_fail_closed(self) -> None:
        import empirical_probes as ep

        # Precedence & commutativity (fixes regex bugs from DR-20261223-3784 C17!)
        self.assertEqual(ep.evaluate_spdx_expression("GPL-2.0-or-later OR MIT")["policy_action"], "ALLOW")
        self.assertEqual(ep.evaluate_spdx_expression("MIT OR Apache-2.0 AND GPL-3.0-only")["policy_action"], "ALLOW")
        self.assertEqual(ep.evaluate_spdx_expression("(MIT OR Apache-2.0) AND GPL-3.0-only")["policy_action"], "BLOCK")
        # SPDX 3.0.1 uniform lowercase allowed; mixed-case rejected!
        self.assertEqual(ep.evaluate_spdx_expression("mit and apache-2.0")["policy_action"], "ALLOW")
        self.assertEqual(ep.evaluate_spdx_expression("MIT And Apache-2.0")["tier"], "UNKNOWN_FAIL_CLOSED")
        # Normative syntax guards: compound left of WITH & '+' on LicenseRef-
        self.assertEqual(ep.evaluate_spdx_expression("(GPL-3.0-only OR MIT) WITH GCC-exception-3.1")["tier"], "UNKNOWN_FAIL_CLOSED")
        self.assertEqual(ep.evaluate_spdx_expression("LicenseRef-Custom+")["tier"], "UNKNOWN_FAIL_CLOSED")
        # Whitelisted GCC runtime exception allowed; CC-BY-NC never cured by WITH!
        self.assertEqual(ep.evaluate_spdx_expression("GPL-3.0-or-later WITH GCC-exception-3.1")["policy_action"], "ALLOW")
        self.assertEqual(ep.evaluate_spdx_expression("CC-BY-NC-4.0 WITH GCC-exception-3.1")["policy_action"], "BLOCK")
        self.assertEqual(ep.evaluate_spdx_expression("NOASSERTION")["tier"], "UNKNOWN_FAIL_CLOSED")

        # Layer 2 unhydrated Cargo.lock MUST fail closed + Layer 3 banned GPL binary MUST block
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text('[package]\nname="demo"\nlicense = "MIT"\n', encoding="utf-8")
            (root / "Cargo.lock").write_text("# lockfile without licenses\n", encoding="utf-8")
            aud_lock = ep.audit_path_license_firewall(root)
            self.assertEqual(aud_lock["verdict"], "UNHYDRATED_LOCKFILE")

            (root / "Cargo.lock").unlink()
            (root / "libclass.a").write_bytes(b"fake binary")
            (root / "libgfortran.so.5").write_bytes(b"fake runtime")
            aud_bin = ep.audit_path_license_firewall(root)
            self.assertEqual(aud_bin["verdict"], "BLOCK")
            self.assertTrue(any(b["layer"] == "layer3_native_binary" for b in aud_bin["blockers"]))
            self.assertTrue(any("GCC-exception" in w["detail"] for w in aud_bin["warnings"]))

        # CLI receipt test
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "empirical_probes.py"), "license-firewall", "--expr", "GPL-2.0-or-later OR MIT"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rec = json.loads(proc.stdout)
        self.assertEqual(rec["fetch_method"], "empirical_probe")
        self.assertEqual(rec["verdict"], "ALLOW")
        self.assertEqual(len(rec["receipt_sha256"]), 64)


class TestCI10CalibrationLoop(unittest.TestCase):
    def test_decoupled_raw_prob_cohort_isolation_and_dual_cv_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = research_db.connect_db(Path(tmp) / "cal.db")
            try:
                # 1. Verify auto-registration caps <= 2 per session & preserves unclamped raw_probability (0.98)
                up = research_db.upsert_session(conn, title="Cal Test", question="Q", mode="web", output_profile="decision")
                sid = up["session"]["id"]
                research_db.record_dossier(
                    conn,
                    session_id=sid,
                    executive_summary="Summary sentence one. Summary sentence two.",
                    evidence_grade="A",
                    confidence=98,
                    enforce_grade_ceiling=True,
                    sources=[
                        {"title": "S1", "url": "https://a.example.org/1", "source_tier": "primary", "fetch_method": "primary_read"},
                        {"title": "S2", "url": "https://b.example.net/2", "source_tier": "primary", "fetch_method": "primary_read"},
                        {"title": "S3", "url": "https://c.example.edu/3", "source_tier": "academic", "fetch_method": "academic_api"},
                    ],
                    claims=[
                        {"claim_text": "Claim A", "category": "fact", "verification": "verified", "confidence": 98, "raw_probability": 0.98, "falsifying_condition": "If latency > 50ms", "source_urls": ["https://a.example.org/1"]},
                        {"claim_text": "Claim B", "category": "metric", "verification": "verified", "confidence": 96, "raw_probability": 0.96, "falsifying_condition": "If error > 5%", "source_urls": ["https://b.example.net/2"]},
                        {"claim_text": "Claim C", "category": "counter_evidence", "verification": "verified", "confidence": 90, "raw_probability": 0.90, "source_urls": ["https://c.example.edu/3"]},
                    ],
                )
                fcs = research_db.list_claim_forecasts(conn, session_id=sid)
                self.assertEqual(len(fcs), 2)
                self.assertTrue(any(abs(float(f["raw_probability"]) - 0.98) < 1e-4 for f in fcs))

                # 2. Selective Watchtower incident & self_graded rows MUST NOT pollute headline SmoothECE/Brier!
                wt_fc = research_db.register_claim_forecast(
                    conn, session_id=sid, claim_text="Watchtower retracted incident", raw_probability=0.99, sampling_cohort="watchtower_incident"
                )
                research_db.resolve_claim_forecast(conn, forecast_uid=wt_fc["uid"], resolution_state="resolved_false", resolution_source="watchtower_retraction")
                sg_fc = research_db.register_claim_forecast(
                    conn, session_id=sid, claim_text="Self graded claim", raw_probability=0.95, sampling_cohort="pre_registered_blind"
                )
                research_db.resolve_claim_forecast(conn, forecast_uid=sg_fc["uid"], resolution_state="resolved_false", resolution_source="self_graded")
                diag0 = research_db.compute_calibration_diagnostics(conn)
                self.assertEqual(diag0["n_resolved"], 0)
                self.assertEqual(diag0["watchtower_incident_count"], 1)
                self.assertEqual(diag0["status"], "diagnostic_only")

                # 3. Populate 60 independent sessions (1 forecast/session -> Kish N_eff=60 >= 50, min_class=24 >= 15)
                #    with systematic overconfidence (raw_p ~ 0.92, true accuracy = 0.60) -> dual CV gate MUST activate Shift_1P!
                for i in range(60):
                    u_s = research_db.upsert_session(conn, title=f"Sess {i}", question=f"Q{i}", mode="web" if i % 2 == 0 else "academic")
                    fc = research_db.register_claim_forecast(
                        conn,
                        session_id=u_s["session"]["id"],
                        claim_text=f"Pre-reg claim {i}",
                        raw_probability=0.92 if (i % 3 != 0) else 0.88,
                        mode="web" if i % 2 == 0 else "academic",
                        source_tier="primary" if i % 2 == 0 else "academic",
                        sampling_cohort="pre_registered_blind",
                    )
                    state = "resolved_true" if (i % 5 < 3) else "resolved_false"  # 36 true, 24 false (60% acc vs ~90.7% mean p)
                    research_db.resolve_claim_forecast(conn, forecast_uid=fc["uid"], resolution_state=state, resolution_source="exogenous_refresh")
                diag = research_db.compute_calibration_diagnostics(conn)
                self.assertEqual(diag["n_resolved"], 60)
                self.assertGreaterEqual(diag["n_eff"], 50.0)
                self.assertEqual(diag["min_class"], 24)
                self.assertEqual(diag["status"], "active")
                self.assertIsNotNone(diag["active_recalibrator"])
                self.assertGreater(diag["smooth_ece"], 0.15)
                self.assertIn("web", diag["by_mode"])
                self.assertIn("academic", diag["by_source_tier"])
                prompt_blk = research_db.calibration_auditor_prompt_block(conn, mode="web")
                self.assertIn("Anti-Goodhart", prompt_blk)
            finally:
                conn.close()


class TestCI11DiffAndCI13LateralScout(unittest.TestCase):
    def test_lateral_isomorphism_scout_isolation_and_lossless_serializer(self) -> None:
        mod = _load_research_lib()
        roles_seen: List[str] = []
        models_seen: List[str] = []
        phases_seen: List[str] = []

        def fake_agent(prompt, schema=None, role=None, type_name="self", workspace="inherit", model=None):
            roles_seen.append(str(role))
            models_seen.append(str(model))

            async def _run():
                r = str(role or "")
                if "Planner" in r:
                    return {
                        "title": "Creative Architecture Study",
                        "complexity_class": "comparative",
                        "output_profile": "decision",
                        "hypotheses": [{"id": "H1", "statement": "Distributed consensus improves reliability"}],
                        "tracks": [
                            {"track_key": "t1", "track_label": "Primary Spec", "role_kind": "scout", "tool_lane": "hybrid", "sub_question": "Spec?"}
                        ],
                        "skeptic_angle": "Counter-examples",
                    }
                if "Lateral" in r:
                    return {
                        "track_key": "lateral_isomorphism",
                        "findings_summary": "Ant-colony quorum sensing maps to bounded consensus backoff.",
                        "budget_used": 2,
                        "sources": [{"title": "Quorum Sensing Review", "url": "https://bio.example.edu/quorum", "source_tier": "secondary", "fetch_method": "search_snippet"}],
                        # Intentionally omit claim_type to verify deterministic forced claim_type='analogy'!
                        "claims": [{"claim_text": "Structural analogy: ant quorum thresholds mirror Raft election timeouts.", "category": "architecture", "confidence": 75, "source_urls": ["https://bio.example.edu/quorum"], "source_tier": "secondary"}],
                        "gaps": [],
                    }
                if r.startswith("Scout"):
                    return {
                        "track_key": "t1",
                        "findings_summary": "Primary spec confirmed.",
                        "budget_used": 3,
                        "sources": [{"title": "Raft Spec", "url": "https://raft.example.org/spec", "source_tier": "primary", "fetch_method": "primary_read"}],
                        "claims": [{"claim_text": "Raft guarantees election safety under asynchronous delays.", "category": "fact", "confidence": 90, "evidence_quote": "At most one leader can be elected in a given term.", "source_urls": ["https://raft.example.org/spec"], "source_tier": "primary"}],
                        "gaps": [],
                    }
                if "Skeptic" in r:
                    return {
                        "track_key": "skeptic",
                        "findings_summary": "Checked split-brain.",
                        "budget_used": 2,
                        "sources": [{"title": "Jepsen Report", "url": "https://jepsen.example.net/raft", "source_tier": "primary", "fetch_method": "primary_read"}],
                        "claims": [{"claim_text": "Misconfigured disk fsync breaks Raft durability.", "category": "counter_evidence", "confidence": 92, "evidence_quote": "Skipping fsync violates committed log persistence.", "source_urls": ["https://jepsen.example.net/raft"], "source_tier": "primary"}],
                        "gaps": [],
                    }
                if "Auditor" in r:
                    return {
                        "audit_summary": "Audited empirical + isolated analogy.",
                        "evidence_grade": "A",
                        "overall_confidence": 90,
                        "claim_audits": [
                            {"claim_id": "C1", "entailment": "entailed", "verification": "verified", "confidence": 90, "laundering_flag": False, "auditor_note": "ok"},
                            {"claim_id": "C2", "entailment": "entailed", "verification": "single_source", "confidence": 70, "laundering_flag": False, "auditor_note": "analogy"},
                            {"claim_id": "C3", "entailment": "entailed", "verification": "verified", "confidence": 92, "laundering_flag": False, "auditor_note": "ok"},
                        ],
                        "conflicts": [],
                        "gaps": [],
                    }
                return {"title": "Creative Architecture Study", "executive_summary": "Verified. Isolated analogy.", "evidence_grade": "A", "confidence": 90, "report_artifact_md": "# Study\n[Raft](https://raft.example.org/spec)"}

            return _run()

        async def fake_parallel(items, fn):
            return await asyncio.gather(*(fn(x) for x in items))

        res = asyncio.run(
            mod.execute_research(
                {"question": "Compare consensus protocols", "tier": "deep", "mode": "hybrid", "creative": True, "cross_model_audit": "off", "enable_preflight": False, "check_quote_cache": False},
                agent=fake_agent,
                parallel=fake_parallel,
                phase=lambda p: phases_seen.append(p),
                log=lambda *a: None,
            )
        )
        # Still <= 5 barriers, strictly model='inherit', Lateral Scout ran inside Barrier 2!
        self.assertEqual(len(phases_seen), 5)
        self.assertTrue(all(m == "inherit" for m in models_seen))
        self.assertIn("Lateral Isomorphism Scout", roles_seen)
        analogy = [c for c in res["claims"] if c.get("track_key") == "lateral_isomorphism"][0]
        self.assertEqual(analogy["claim_type"], "analogy")
        # VeriScore empirical precision MUST be 100% (2/2 empirical claims verified; analogy excluded!)
        self.assertEqual(res["audit_metrics"]["verifiable_claims"], 2)
        self.assertEqual(res["audit_metrics"]["verified_verifiable_pct"], 100)
        self.assertEqual(res["audit_metrics"]["analogy_claims"], 1)

        # Gap 1 Regression: progressive serializer MUST keep 100% of 65 claims intact under tight budget!
        big_claims = [{"claim_id": f"C{i+1}", "claim_text": f"Claim #{i+1} metric", "evidence_quote": "Q" * 220, "note": "N" * 160} for i in range(65)]
        packed = json.loads(mod._serialize_item_bounded(big_claims, 6000))
        self.assertEqual(len(packed), 65)

    def test_session_diff_engine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = research_db.connect_db(Path(tmp) / "diff.db")
            try:
                s1 = research_db.upsert_session(conn, title="Dossier v1", question="Q", as_of_date="2026-10-01")["session"]["id"]
                research_db.record_dossier(
                    conn,
                    session_id=s1,
                    executive_summary="v1 summary.",
                    evidence_grade="B",
                    confidence=78,
                    sources=[{"title": "Old Doc", "url": "https://example.org/old", "source_tier": "primary", "fetch_method": "primary_read"}],
                    claims=[
                        {"claim_text": "Claim stable", "verification": "single_source", "confidence": 70, "source_urls": ["https://example.org/old"]},
                        {"claim_text": "Claim removed", "verification": "verified", "confidence": 85, "source_urls": ["https://example.org/old"]},
                    ],
                    gaps=[{"question": "Measure p99 latency?", "impact": "high", "status": "open"}],
                )
                s2 = research_db.upsert_session(conn, title="Dossier v2", question="Q", as_of_date="2026-12-22", parent_session_id=s1)["session"]["id"]
                research_db.record_dossier(
                    conn,
                    session_id=s2,
                    executive_summary="v2 refreshed summary.",
                    evidence_grade="A",
                    confidence=90,
                    sources=[
                        {"title": "Old Doc", "url": "https://example.org/old", "source_tier": "primary", "fetch_method": "primary_read", "retracted": True},
                        {"title": "New Spec", "url": "https://example.net/new", "source_tier": "primary", "fetch_method": "primary_read"},
                    ],
                    claims=[
                        {"claim_text": "Claim stable", "verification": "verified", "confidence": 90, "source_urls": ["https://example.net/new"]},
                        {"claim_text": "Claim added", "verification": "verified", "confidence": 88, "source_urls": ["https://example.net/new"]},
                    ],
                    gaps=[],
                )
                diff = research_db.diff_sessions(conn, s1, s2)
                self.assertEqual(diff["deltas"]["grade_change"], "B -> A")
                self.assertEqual(diff["deltas"]["confidence_delta"], 12)
                self.assertEqual(diff["deltas"]["newly_retracted_count"], 1)
                self.assertEqual(diff["deltas"]["added_claims_count"], 1)
                self.assertEqual(diff["deltas"]["removed_claims_count"], 1)
                self.assertEqual(diff["deltas"]["shifted_claims_count"], 1)
                self.assertEqual(diff["deltas"]["resolved_gaps_count"], 1)
            finally:
                conn.close()


class TestCI14WatchtowerAndSchemaV3Sync(unittest.TestCase):
    def test_arxiv_boilerplate_filter_osv_pagination_and_zero_updated_at_mutation(self) -> None:
        import watchtower

        # arXiv negative-boilerplate withdrawal filter (DR-20261223-3784 S47 / 2612.23260v1!)
        self.assertTrue(watchtower.is_arxiv_withdrawal_comment("This paper has been withdrawn by the authors due to a proof gap."))
        self.assertFalse(watchtower.is_arxiv_withdrawal_comment("Preprint under review; may be revised, replaced, or withdrawn prior to publication."))
        self.assertFalse(watchtower.is_arxiv_withdrawal_comment("12 pages, 4 figures, accepted to ICLR 2026."))

        atom_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">'
            '<entry><id>http://arxiv.org/abs/2612.99999v2</id><title>Real Withdrawn Paper</title>'
            '<updated>2026-12-20T00:00:00Z</updated>'
            '<arxiv:comment>Withdrawn by the authors due to dataset leakage.</arxiv:comment></entry>'
            '<entry><id>http://arxiv.org/abs/2612.23260v1</id><title>Boilerplate Review Paper</title>'
            '<updated>2026-12-21T00:00:00Z</updated>'
            '<arxiv:comment>Under review; may be revised, replaced, or withdrawn.</arxiv:comment></entry>'
            '</feed>'
        )
        hits = watchtower.parse_arxiv_atom_withdrawals(atom_xml)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["arxiv_id"], "2612.99999")

        # OSV chunking + HTTP-400 halving fallback + next_page_token pagination!
        calls: List[int] = []

        def fake_osv_post(url, payload):
            qs = payload["queries"]
            calls.append(len(qs))
            if len(qs) > 2:
                return {"ok": False, "status": 400, "error": "HTTP 400: batch too large"}
            out_res = []
            for q in qs:
                if q.get("page_token") == "page2":
                    out_res.append({"vulns": [{"id": "GHSA-2222", "modified": "2026-12-22T00:00:00Z"}]})
                else:
                    out_res.append({"vulns": [{"id": "GHSA-1111", "modified": "2026-12-21T00:00:00Z"}], "next_page_token": "page2"})
            return {"ok": True, "status": 200, "json": {"results": out_res}}

        ok, rows, _ = primary_fetch._osv_querybatch_chunked(
            [{"package": {"ecosystem": "PyPI", "name": f"pkg{i}"}, "version": "1.0"} for i in range(4)],
            batch_size=4,
            post_fn=fake_osv_post,
        )
        self.assertTrue(ok)
        self.assertIn(4, calls)  # tried 4 -> got 400 -> halved to 2!
        self.assertEqual(len(rows), 4)
        self.assertEqual(len(rows[0]["vulns"]), 2)  # both page1 & page2 collected!

        # Offline x_research.db (?mode=ro) Watchtower sweep + ZERO sessions.updated_at mutation + Schema v3 CRDT sync!
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            db_a = t / "a.db"
            db_b = t / "b.db"
            xdb = t / "x_research.db"

            # Create mock x_research.db with items + items_fts
            xc = sqlite3.connect(str(xdb))
            xc.executescript(
                """
                CREATE TABLE items (tweet_id TEXT PRIMARY KEY, author_handle TEXT, url TEXT, created_at TEXT, text TEXT, my_note TEXT, signal_score INTEGER);
                CREATE VIRTUAL TABLE items_fts USING fts5(text, my_note);
                INSERT INTO items(rowid, tweet_id, author_handle, url, created_at, text, my_note, signal_score)
                VALUES (1, '199999', 'researcher', 'https://x.com/researcher/status/199999', '2026-12-22', 'New Lean4 nanoda kernel soundness benchmark published today', 'important gap lead', 95);
                INSERT INTO items_fts(rowid, text, my_note)
                VALUES (1, 'New Lean4 nanoda kernel soundness benchmark published today', 'important gap lead');
                """
            )
            xc.commit()
            xc.close()

            ca = research_db.connect_db(db_a)
            try:
                sid = research_db.upsert_session(ca, title="Lean4 Kernel Audit", question="Audit nanoda kernel", mode="repo")["session"]["id"]
                research_db.record_dossier(
                    ca,
                    session_id=sid,
                    executive_summary="Nanoda audited. Benchmark gap open.",
                    evidence_grade="A",
                    confidence=90,
                    gaps=[{"question": "Measure Lean4 nanoda kernel soundness benchmark?", "impact": "high", "status": "open"}],
                )
                orig_updated_at = ca.execute("SELECT updated_at FROM sessions WHERE id = ?", (sid,)).fetchone()[0]
                # Register a pre-registered forecast to test Schema v3 CRDT sync too
                fc = research_db.register_claim_forecast(ca, session_id=sid, claim_text="Nanoda verifies cleanly", raw_probability=0.91)
                research_db.resolve_claim_forecast(ca, forecast_uid=fc["uid"], resolution_state="resolved_true", resolution_source="exogenous_primary")
            finally:
                ca.close()

            wt = watchtower.run_watchtower_sweep(db_path=db_a, offline_only=True, x_db_path=xdb)
            self.assertTrue(wt["ok"])
            self.assertEqual(wt["llm_tokens_used"], 0)
            self.assertFalse(wt["triage_enqueue_enabled"])
            self.assertEqual(wt["new_alerts_count"], 1)

            ca2 = research_db.connect_db(db_a)
            try:
                after_updated_at = ca2.execute("SELECT updated_at FROM sessions WHERE id = ?", (sid,)).fetchone()[0]
                # HARD INVARIANT: Watchtower MUST NEVER mutate sessions.updated_at!
                self.assertEqual(orig_updated_at, after_updated_at)

                snap = research_db.export_sync_snapshot(ca2)
                self.assertEqual(snap["schema_version"], 3)
                self.assertEqual(len(snap["claim_forecasts"]), 1)
                self.assertEqual(len(snap["watchtower_alerts"]), 1)
                self.assertNotIn("watchtower_cursors", snap)
            finally:
                ca2.close()

            cb = research_db.connect_db(db_b)
            try:
                m1 = research_db.merge_sync_snapshot(cb, snap, heal_paths=False)
                self.assertEqual(m1["imported"], 1)
                self.assertEqual(m1["forecasts_imported"], 1)
                self.assertEqual(m1["alerts_imported"], 1)
                # Second merge MUST be 100% idempotent (0 ping-pong!)
                m2 = research_db.merge_sync_snapshot(cb, snap, heal_paths=False)
                self.assertEqual(m2["imported"], 0)
                self.assertEqual(m2["forecasts_imported"], 0)
                self.assertEqual(m2["alerts_imported"], 0)
            finally:
                cb.close()


class TestRedTeamHardeningRegressions(unittest.TestCase):
    def test_osv_multi_session_attribution_and_cursor_fail_closed(self) -> None:
        import watchtower

        with tempfile.TemporaryDirectory() as tmp:
            conn = research_db.connect_db(Path(tmp) / "osv_rt.db")
            try:
                sa = research_db.upsert_session(conn, title="Session A", question="Q", mode="repo")["session"]["id"]
                sb = research_db.upsert_session(conn, title="Session B", question="Q", mode="repo")["session"]["id"]
                research_db.record_dossier(
                    conn,
                    session_id=sa,
                    executive_summary="A.",
                    evidence_grade="A",
                    confidence=90,
                    sources=[{"title": "Pkg A", "url": "https://a.example.org/a", "notes": "PyPI:safe-pkg@1.0.0"}],
                )
                research_db.record_dossier(
                    conn,
                    session_id=sb,
                    executive_summary="B.",
                    evidence_grade="A",
                    confidence=90,
                    sources=[{"title": "Pkg B", "url": "https://b.example.org/b", "notes": "PyPI:vuln-pkg@2.0.0"}],
                )
                sess_map, sources = watchtower._load_target_sessions_and_sources(conn, ("A", "B"))
                # Mock OSV returning vulnerability strictly on query index 1 (vuln-pkg in Session B)
                def fake_osv_ok(qs):
                    self.assertEqual(len(qs), 2)
                    by_q = []
                    for q in qs:
                        if q["package"]["name"] == "vuln-pkg":
                            by_q.append([{"id": "GHSA-9999", "modified": "2026-12-22T01:00:00Z", "summary": "RCE"}])
                        else:
                            by_q.append([])
                    return {"ok": True, "vulns": [{"id": "GHSA-9999", "modified": "2026-12-22T01:00:00Z"}], "results_by_query": by_q}

                cnt, alerts = watchtower._sweep_osv_lane(conn, sess_map, sources, osv_fn=fake_osv_ok)
                self.assertEqual(cnt, 2)
                self.assertEqual(len(alerts), 1)
                self.assertEqual(alerts[0]["session_id"], sb)
                self.assertIn("vuln-pkg", alerts[0]["identifier"])

                # Failed OSV sweep MUST NOT overwrite cursor!
                prev_cursor = research_db.list_watchtower_cursors(conn)["osv"]["cursor_value"]
                self.assertEqual(prev_cursor, "2026-12-22T01:00:00Z")
                watchtower._sweep_osv_lane(conn, sess_map, sources, osv_fn=lambda qs: {"ok": False, "error": "network down"})
                self.assertEqual(research_db.list_watchtower_cursors(conn)["osv"]["cursor_value"], prev_cursor)
            finally:
                conn.close()

    def test_spdx_with_base_whitelist_empty_dir_lgpl_and_binary_boundaries(self) -> None:
        import empirical_probes as ep

        # Base-mismatched / unwhitelisted WITH MUST fail closed!
        self.assertEqual(ep.evaluate_spdx_expression("MIT WITH Bogus-Exception")["policy_action"], "BLOCK")
        self.assertEqual(ep.evaluate_spdx_expression("AGPL-3.0-only WITH GCC-exception-3.1")["policy_action"], "BLOCK")
        self.assertEqual(ep.evaluate_spdx_expression("Apache-2.0 WITH LLVM-exception")["policy_action"], "ALLOW")
        # Grammar hardening: whitespace before '+', '+' on -only, NONE inside compound
        self.assertEqual(ep.evaluate_spdx_expression("GPL-2.0 +")["tier"], "UNKNOWN_FAIL_CLOSED")
        self.assertEqual(ep.evaluate_spdx_expression("GPL-2.0-only+")["tier"], "UNKNOWN_FAIL_CLOSED")
        self.assertEqual(ep.evaluate_spdx_expression("MIT OR NONE")["tier"], "UNKNOWN_FAIL_CLOSED")
        # LGPL text mentions "GNU General Public License" — MUST classify as LGPL, NOT GPL!
        lgpl_txt = "GNU LESSER GENERAL PUBLIC LICENSE Version 3. This incorporates terms of the GNU General Public License."
        self.assertEqual(ep._classify_raw_license_text(lgpl_txt), "LGPL-3.0-or-later")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Empty unlicensed directory MUST fail closed!
            self.assertEqual(ep.audit_path_license_firewall(root)["verdict"], "BLOCK")

            # Apache LICENSE + Apache NOTICE + safe platform.so (should NOT trigger 'form' GPL false positive!)
            (root / "LICENSE").write_text("Apache License, Version 2.0", encoding="utf-8")
            (root / "NOTICE").write_text("Attribution notice for contributors only.", encoding="utf-8")
            self.assertEqual(ep.audit_path_license_firewall(root)["verdict"], "PASS")
            # Unknown native binary blocks on permissive surface, warns on runtime-data, and does NOT misclassify as GPL
            (root / "platform.so").write_bytes(b"elf")
            aud_perm = ep.audit_path_license_firewall(root, surface="permissive")
            self.assertEqual(aud_perm["verdict"], "BLOCK")
            self.assertEqual(aud_perm["blockers"][0]["tier"], "UNKNOWN_FAIL_CLOSED")
            aud_data = ep.audit_path_license_firewall(root, surface="runtime-data")
            self.assertEqual(aud_data["verdict"], "PASS")

        # O(1) exact rational GRIMMER on large N=400 & rounding consistency
        big_gm = ep.grimmer_check("3.50", "1.12", 400, rounding="any")
        self.assertIn(big_gm["verdict"], ("CONSISTENT", "INCONSISTENT"))

    def test_quote_drift_units_multisource_pdf_and_record_dossier_persistence(self) -> None:
        # Unit-attached numeric tokens ("15ms" -> "50ms", "-1.0389" -> "+1.0389") MUST be caught!
        doc = "Benchmark achieved 15ms p95 latency with score -1.0389 and never fails on valid input."
        s_cached = {"title": "Cached Spec", "url": "https://spec.example.org/a", "source_tier": "primary", "fetch_method": "primary_read", "fulltext": doc}
        s_pdf = {"title": "Uncached PDF", "url": "https://spec.example.org/b.pdf", "source_tier": "academic", "fetch_method": "academic_api"}
        # Unit drift caught
        qd_unit = research_db.inspect_quote_drift("Latency was 50ms", "Benchmark achieved 50ms p95 latency", [s_cached])
        self.assertTrue(qd_unit["deterministic_drift"])
        self.assertEqual(qd_unit["status"], "quote_drift")
        # Positive paraphrase of "never fails" -> non-mutating advisory, NOT deterministic drift!
        qd_pos = research_db.inspect_quote_drift("Always succeeds on valid input", "Benchmark achieved 15ms p95 latency with score -1.0389 and never fails on valid input.", [s_cached])
        self.assertFalse(qd_pos["deterministic_drift"])
        self.assertEqual(qd_pos["status"], "exact")
        # Multi-source claim where quote comes from co-cited uncached PDF -> unverifiable_no_fulltext, NOT fabricated!
        qd_multi = research_db.inspect_quote_drift("PDF finding", "Completely different sentence from the uncached PDF appendix.", [s_cached, s_pdf])
        self.assertEqual(qd_multi["status"], "unverifiable_no_fulltext")
        self.assertFalse(qd_multi["deterministic_drift"])

        # record_dossier() MUST preserve pre-computed quote_drift_status when check_quote_cache=False
        with tempfile.TemporaryDirectory() as tmp:
            conn = research_db.connect_db(Path(tmp) / "qd.db")
            try:
                sid = research_db.upsert_session(conn, title="QD Persist", question="Q", mode="web")["session"]["id"]
                b = research_db.record_dossier(
                    conn,
                    session_id=sid,
                    executive_summary="Done.",
                    evidence_grade="B",
                    confidence=75,
                    sources=[{"title": "Spec", "url": "https://spec.example.org/a", "source_tier": "primary", "fetch_method": "primary_read"}],
                    claims=[
                        {
                            "claim_text": "Claim with pre-audited drift status",
                            "verification": "contested",
                            "confidence": 55,
                            "quote_drift_status": "quote_drift",
                            "hedge_warning": True,
                            "evidence_quote": "Some quote longer than sixteen characters here.",
                            "source_urls": ["https://spec.example.org/a"],
                        }
                    ],
                )
                self.assertEqual(b["claims"][0]["quote_drift_status"], "quote_drift")
                self.assertTrue(b["claims"][0]["hedge_warning"])
            finally:
                conn.close()

    def test_lineage_survey_hub_non_transitive_and_4paper_idf_bc(self) -> None:
        # Independent S1 & S2 plus survey hub S3 citing BOTH S1 & S2:
        # Claim citing ONLY [S1, S2] MUST keep k_origins=2 (no transitive survey-hub collapse!)
        # Claim citing [S1, S3] MUST collapse to k_origins=1!
        sources = [
            {"title": "Indep A", "url": "https://a.example.org/1", "source_tier": "academic", "fetch_method": "academic_api", "openalex_id": "W111111", "referenced_works": ["W500001", "W500002"]},
            {"title": "Indep B", "url": "https://b.example.net/2", "source_tier": "academic", "fetch_method": "academic_api", "openalex_id": "W222222", "referenced_works": ["W600001", "W600002"]},
            {"title": "Survey Hub", "url": "https://c.example.edu/3", "source_tier": "academic", "fetch_method": "academic_api", "openalex_id": "W333333", "referenced_works": ["W111111", "W222222"]},
            {"title": "Twin of A", "url": "https://d.example.com/4", "source_tier": "academic", "fetch_method": "academic_api", "openalex_id": "W444444", "referenced_works": ["W500001", "W500002"]},
        ]
        claims = [
            {"claim_text": "Backed by independent A and B", "category": "fact", "verification": "corroborated", "confidence": 90, "source_urls": ["https://a.example.org/1", "https://b.example.net/2"]},
            {"claim_text": "Backed by A and survey hub C", "category": "fact", "verification": "corroborated", "confidence": 90, "source_urls": ["https://a.example.org/1", "https://c.example.edu/3"]},
            {"claim_text": "Backed by A and Twin D (4-paper IDF-BC collapse)", "category": "fact", "verification": "corroborated", "confidence": 90, "source_urls": ["https://a.example.org/1", "https://d.example.com/4"]},
        ]
        fw = research_db.verify_evidence_pack(sources, claims, mode="academic", tier="deep", enforce_mutations=True)
        self.assertEqual(fw["claims"][0]["k_origins"], 2)
        self.assertEqual(fw["claims"][0]["verification"], "corroborated")
        self.assertEqual(fw["claims"][1]["k_origins"], 1)
        self.assertEqual(fw["claims"][1]["verification"], "verified")
        self.assertEqual(fw["claims"][2]["k_origins"], 1)
        self.assertEqual(fw["claims"][2]["verification"], "verified")

    def test_crdt_monotonic_lattice_zero_raw_prob_and_lateral_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = research_db.connect_db(Path(tmp) / "crdt.db")
            try:
                sid = research_db.upsert_session(conn, title="Isolation & CRDT", question="Q", mode="hybrid")["session"]["id"]
                b = research_db.record_dossier(
                    conn,
                    session_id=sid,
                    executive_summary="Primary verified. Lateral analogy isolated.",
                    evidence_grade="A",
                    confidence=90,
                    enforce_grade_ceiling=True,
                    sources=[
                        {"track_key": "t1", "title": "P1", "url": "https://a.example.org/1", "source_tier": "primary", "fetch_method": "primary_read"},
                        {"track_key": "t2", "title": "P2", "url": "https://b.example.net/2", "source_tier": "primary", "fetch_method": "primary_read"},
                        {"track_key": "lateral_isomorphism", "title": "Bio Analogy", "url": "https://bio.example.edu/x", "source_tier": "secondary", "fetch_method": "search_snippet"},
                    ],
                    claims=[
                        {"track_key": "t1", "claim_text": "Empirical fact 1", "category": "fact", "verification": "verified", "confidence": 90, "source_urls": ["https://a.example.org/1"]},
                        {"track_key": "t2", "claim_text": "Counter check", "category": "counter_evidence", "verification": "verified", "confidence": 90, "source_urls": ["https://b.example.net/2"]},
                        {"track_key": "lateral_isomorphism", "claim_text": "Analogy about slime mold routing", "claim_type": "analogy", "category": "architecture", "verification": "verified", "confidence": 95, "source_urls": ["https://bio.example.edu/x"]},
                    ],
                )
                # Lateral-only secondary snippet source MUST NOT dilute primary_source_ratio (stays 100%, Grade A)!
                self.assertEqual(b["session"]["primary_source_ratio"], 100)
                self.assertEqual(b["session"]["evidence_grade"], "A")
                # Analogy MUST be excluded from KG candidates, Council pack, and preflight priors!
                kg = research_db.derive_kg_candidates(b)
                self.assertFalse(any("slime mold" in k["object"].lower() for k in kg))
                cpack = research_db.export_council_pack(conn, sid)
                self.assertFalse(any("slime mold" in e["claim"].lower() for e in cpack["evidence"]))
                pf = research_db.preflight_grounding(conn, "slime mold", include_x_research=False)
                self.assertEqual(len(pf["verified_priors"]), 0)

                # CRDT: raw_probability == 0.0 preserved AND monotonic state never regresses!
                fc = research_db.register_claim_forecast(conn, session_id=sid, claim_text="Zero prob event", raw_probability=0.0)
                research_db.resolve_claim_forecast(conn, forecast_uid=fc["uid"], resolution_state="resolved_false", resolution_source="exogenous_primary")
                al, _ = research_db.upsert_watchtower_alert(conn, session_id=sid, lane="doi", alert_kind="doi_retraction", identifier="10.1/x", title="Retracted")
                research_db.ack_watchtower_alert(conn, alert_uid=al["uid"], status="resolved")

                # Incoming snapshot with LATER timestamp but LOWER state ('pending' / 'open') MUST NOT regress!
                bad_snap = {
                    "bundles": [],
                    "claim_forecasts": [{**fc, "raw_probability": 0.0, "resolution_state": "pending", "updated_at": "2099-01-01 00:00:00"}],
                    "watchtower_alerts": [{**al, "status": "open", "updated_at": "2099-01-01 00:00:00"}],
                }
                m_res = research_db.merge_sync_snapshot(conn, bad_snap, heal_paths=False)
                self.assertEqual(m_res["forecasts_imported"], 0)
                self.assertEqual(m_res["alerts_imported"], 0)

                # Fresh peer receiving raw_probability=0.0 MUST store 0.0 (not 0.5)!
                conn2 = research_db.connect_db(Path(tmp) / "crdt2.db")
                try:
                    snap_full = research_db.export_sync_snapshot(conn)
                    research_db.merge_sync_snapshot(conn2, snap_full, heal_paths=False)
                    fc2 = research_db.list_claim_forecasts(conn2, session_id=sid)
                    zero_fc = [f for f in fc2 if f["uid"] == fc["uid"]][0]
                    self.assertEqual(float(zero_fc["raw_probability"]), 0.0)
                finally:
                    conn2.close()
            finally:
                conn.close()

    def test_mcp_v35_actions_without_session_id_and_strict_5_model_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = research_db.connect_db(Path(tmp) / "mcp_v35.db")
            try:
                # Strictly 5 lazy model-visible tools invariant!
                model_tools = [t["name"] for t in research_mcp.TOOLS if "model" in (t.get("_meta", {}).get("ui", {}).get("visibility") or [])]
                self.assertEqual(len(model_tools), 5)

                s1 = research_db.upsert_session(conn, title="V1", question="Q")["session"]["id"]
                s2 = research_db.upsert_session(conn, title="V2", question="Q", parent_session_id=s1)["session"]["id"]
                fc = research_db.register_claim_forecast(conn, session_id=s1, claim_text="Forecast 1", raw_probability=0.8)
                al, _ = research_db.upsert_watchtower_alert(conn, session_id=s1, lane="arxiv", alert_kind="arxiv_withdrawal", identifier="arXiv:2601.00001", title="Withdrawn")

                # resolve_forecast & watchtower_ack MUST work via research_dossier_update WITHOUT session_id!
                r_fc = research_mcp.handle_tool(
                    "research_dossier_update",
                    {"action": "resolve_forecast", "forecast_uid": fc["uid"], "resolution_state": "resolved_true"},
                    conn,
                )
                self.assertEqual(r_fc["structuredContent"]["forecast"]["resolution_state"], "resolved_true")
                r_al = research_mcp.handle_tool(
                    "research_dossier_update",
                    {"action": "watchtower_ack", "alert_uid": al["uid"], "alert_status": "acked"},
                    conn,
                )
                self.assertEqual(r_al["structuredContent"]["alert"]["status"], "acked")
                # Side-by-side diff via research_ledger_query
                r_diff = research_mcp.handle_tool(
                    "research_ledger_query",
                    {"session_id": s1, "compare_session_id": s2},
                    conn,
                )
                self.assertIn("diff", r_diff["structuredContent"])
                # research_ui_session skips calibration CV on 3.5s active polling!
                r_poll = research_mcp.handle_tool("research_ui_session", {"session_id": s1}, conn)
                self.assertIsNone(r_poll["structuredContent"]["stats"]["calibration"])
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
