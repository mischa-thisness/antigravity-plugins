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
        self.assertEqual(stats["schema_version"], 2)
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
        self.assertIn('data-action="sync-peers"', html)
        for tab in ("observatory", "claims", "sources", "conflicts", "archive", "analytics"):
            self.assertIn(f'id="pane-{tab}"', html)

        # Turn-0 Zero-Growth Guardrail: rules/AGENTS.md <= 1,162 chars
        rules_txt = RULES_AGENTS_MD.read_text(encoding="utf-8")
        self.assertLessEqual(len(rules_txt), 1162)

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
                    self.assertEqual(init["result"]["serverInfo"]["version"], "3.0.0")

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


if __name__ == "__main__":
    unittest.main()
