#!/usr/bin/env python3
"""
Unit, workflow, security, and stdio MCP protocol E2E tests for Deep Research & Evidence Ledger.
Pure Python stdlib unittest (zero external dependencies).
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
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

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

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
        # Initially both are search_snippet => 0% primary verified reads
        self.assertEqual(b1["telemetry"]["primary_ratio_pct"], 0)
        self.assertEqual(b1["telemetry"]["snippet_only_count"], 2)

        # Upgrade same SQLite URL via browser_read => dedups to 2 sources, 1 primary read (50%)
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

        # FTS search by claim text & domain
        res = research_db.query_sessions(self.conn, query="HippoRAG multi-hop")
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["items"][0]["id"], sid)

        # Lifecycle updates: resolve gap, verify claim, commit Cortex, link Council
        gap_id = done["gaps"][0]["id"]
        claim_id = done["claims"][0]["id"]
        upd = research_db.update_dossier_lifecycle(
            self.conn,
            session_id=sid,
            cortex_logged=True,
            cortex_memory_id=420,
            council_session_id="CNL-20261206-ABCD",
            gap_id=gap_id,
            gap_status="resolved",
            claim_id=claim_id,
            claim_verification="refuted",
        )
        self.assertTrue(upd["session"]["cortex_logged"])
        self.assertEqual(upd["session"]["cortex_memory_id"], 420)
        self.assertEqual(upd["session"]["council_session_id"], "CNL-20261206-ABCD")
        self.assertEqual(upd["telemetry"]["open_gaps"], 0)

        stats = research_db.get_research_analytics(self.conn)
        self.assertEqual(stats["completed_sessions"], 1)
        self.assertEqual(stats["uncommitted_cortex"], 0)
        self.assertEqual(stats["council_escalated"], 1)
        self.assertEqual(stats["laundering_catches"], 1)
        self.assertGreaterEqual(len(stats["top_domains"]), 1)

        # Cascade delete
        self.assertTrue(research_db.delete_session(self.conn, sid))
        self.assertEqual(research_db.query_sessions(self.conn)["total"], 0)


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
                        "hypotheses": ["H1"],
                        "tracks": [
                            {"track_key": "t1", "track_label": "Primary Spec", "role_kind": "scout", "tool_lane": "search_web", "sub_question": "Spec check?", "budget_max": 8},
                            {"track_key": "t2", "track_label": "Repo Audit", "role_kind": "repo_inspector", "tool_lane": "local_repo", "sub_question": "Code check?", "budget_max": 8},
                        ],
                        "skeptic_angle": "Check failure modes",
                    }
                if r.startswith("Scout"):
                    return {
                        "track_key": "t1" if "Primary" in r else "t2",
                        "findings_summary": f"Findings for {r}",
                        "budget_used": 4,
                        "sources": [{"title": "Official Spec", "url": "https://example.org/spec", "source_tier": "primary", "fetch_method": "primary_read", "published_date": "2026-11-01"}],
                        "claims": [{"claim_text": f"Claim from {r}", "category": "fact", "confidence": 88, "evidence_quote": "Exact quote", "source_urls": ["https://example.org/spec"], "source_tier": "primary"}],
                        "browser_urls_needed": ["https://example.org/pricing"] if "Primary" in r else [],
                        "gaps": ["Missing edge case"],
                    }
                if "Skeptic" in r:
                    return {
                        "track_key": "skeptic",
                        "findings_summary": "Found one key caveat.",
                        "budget_used": 5,
                        "sources": [{"title": "Postmortem", "url": "https://example.org/postmortem", "source_tier": "primary", "fetch_method": "primary_read"}],
                        "claims": [{"claim_text": "Fails under >10k concurrent writers", "category": "counter_evidence", "confidence": 90, "source_urls": ["https://example.org/postmortem"], "source_tier": "primary"}],
                        "browser_urls_needed": [],
                        "gaps": [],
                    }
                if "Auditor" in r:
                    return {
                        "audit_summary": "Audited 3 claims; 0 laundering flags.",
                        "evidence_grade": "A",
                        "overall_confidence": 89,
                        "audited_claims": [
                            {"track_key": "t1", "claim_text": "Claim from Scout", "category": "fact", "verification": "verified", "confidence": 90, "evidence_quote": "Exact quote", "source_urls": ["https://example.org/spec"], "source_tier": "primary", "laundering_flag": False, "auditor_note": "Primary verified"},
                        ],
                        "conflicts": [],
                        "gaps": [{"question": "Missing edge case", "reason": "Not measured", "impact": "low", "suggested_next_step": "Run test"}],
                    }
                return {
                    "title": "Test Deep Investigation",
                    "executive_summary": "Sentence one. Sentence two.",
                    "evidence_grade": "A",
                    "confidence": 89,
                    "tags": "test,primary",
                    "report_artifact_md": "# Test Deep Investigation\n\n## Top-Line Summary\nSentence one. Sentence two.",
                }
            return _run()

        async def fake_parallel(items, fn):
            return await asyncio.gather(*(fn(x) for x in items))

        res = asyncio.run(
            mod.execute_research(
                {"question": "Compare X vs Y", "tier": "deep", "mode": "hybrid"},
                agent=fake_agent,
                parallel=fake_parallel,
                phase=lambda p: seen_phases.append(p),
                log=lambda *a: None,
            )
        )
        self.assertTrue(all(m == "inherit" for m in seen_models), f"Expected all inherit, got {seen_models}")
        self.assertEqual(len(seen_phases), 5)
        self.assertEqual(res["evidence_grade"], "A")
        self.assertEqual(res["browser_urls_needed"], ["https://example.org/pricing"])
        # 2 scouts + skeptic + auditor = 4 track entries
        self.assertEqual(len(res["tracks"]), 4)
        # Deduplicated sources: 2 unique URLs across 3 tracks
        self.assertEqual(len(res["sources"]), 2)

    def test_quick_tier_fast_path(self) -> None:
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
                    return {"track_key": "t1", "findings_summary": "Quick finding", "budget_used": 2, "sources": [], "claims": [{"claim_text": "Fast claim", "category": "fact", "confidence": 80, "source_tier": "primary"}], "gaps": []}
                return {"title": "Quick Check", "executive_summary": "Fast answer. Verified.", "evidence_grade": "B", "confidence": 80, "report_artifact_md": "# Quick Check"}
            return _run()

        async def fake_parallel(items, fn):
            return await asyncio.gather(*(fn(x) for x in items))

        res = asyncio.run(
            mod.execute_research(
                {"question": "Quick check", "tier": "quick", "mode": "web"},
                agent=fake_agent,
                parallel=fake_parallel,
                phase=lambda p: None,
                log=lambda *a: None,
            )
        )
        self.assertFalse(any("Skeptic" in r or "Auditor" in r for r in roles_called))
        self.assertEqual(res["tier"], "quick")


class TestResearchMcpProtocolAndUi(unittest.TestCase):
    def test_ui_html_self_contained_and_safe(self) -> None:
        html = UI_HTML_PATH.read_text(encoding="utf-8")
        self.assertNotIn("<script src=", html.lower())
        self.assertNotIn("onclick=", html.lower())
        self.assertIn("ui/initialize", html)
        self.assertIn("ev.source !== window.parent", html)
        for tab in ("observatory", "claims", "sources", "conflicts", "archive", "analytics"):
            self.assertIn(f'id="pane-{tab}"', html)

    def test_mcp_stdio_e2e_and_artifact_scoping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "e2e.db"
            good_md = Path(tmp) / "dossier.md"
            good_md.write_text("# Verified Dossier\nHello world.", encoding="utf-8")
            bad_secret = Path(tmp) / "secret.json"
            bad_secret.write_text('{"token":"nope"}', encoding="utf-8")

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

                tools_res = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                tools = {t["name"]: t for t in tools_res["result"]["tools"]}
                self.assertIn("open_research_hub", tools)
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

                art_ok = rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "research_ui_read_artifact", "arguments": {"session_id": sid}}})
                self.assertTrue(art_ok["result"]["structuredContent"]["exists"])
                self.assertIn("Verified Dossier", art_ok["result"]["structuredContent"]["content"])

                # Pointing artifact_path at a .json file MUST be refused by allowlist
                rpc({
                    "jsonrpc": "2.0", "id": 8, "method": "tools/call",
                    "params": {"name": "research_dossier_update", "arguments": {"session_id": sid, "artifact_path": str(bad_secret)}},
                })
                art_blocked = rpc({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "research_ui_read_artifact", "arguments": {"session_id": sid}}})
                self.assertFalse(art_blocked["result"]["structuredContent"]["exists"])
            finally:
                proc.stdin.close()
                proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
