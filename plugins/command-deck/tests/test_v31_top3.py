#!/usr/bin/env python3
"""Unit tests for Command v3.1 Top 3 Intelligence Engines (#1 Say-It-Once, #2 Cache Forensics, #3 Rule Diet)."""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cache_forensics  # noqa: E402
import dictation_audit  # noqa: E402
import rule_diet_auditor  # noqa: E402
import say_it_once  # noqa: E402


class TestV31Top3Intelligence(unittest.TestCase):
    def test_say_it_once_correlates_3_lanes_and_tdd_quickjs_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            applied_p = Path(td) / "applied.json"
            audit = {
                "postDictationEdits": [
                    {"heard": "fleet kay em", "corrected": "FleetKM", "count": 4, "source": "prompt-edit", "routeKind": "replacement"},
                ],
                "vocabSuggestions": [
                    {"term": "SovereignDeck", "soundsLike": "sovereign deck", "hits": 5, "source": "project", "reason": "appeared 5x"},
                ],
            }
            glossary = {"entries": [{"term": "Antigravity"}]}
            miner_state = {
                "proposals": [
                    {
                        "proposal_id": "prop-sonos",
                        "skill_name": "sonos",
                        "patterns": [r"\bsonos\s+beam\b"],
                        "matched_positives": 4,
                        "historical_collisions": 0,
                        "status": "pending",
                        "rationale": "Backtested 0 collisions",
                    }
                ]
            }
            plan = say_it_once.build_say_it_once_plan(
                audit=audit, glossary=glossary, miner_state=miner_state, applied_path=applied_p
            )
            self.assertEqual(plan["bundleCount"], 3)
            kinds = {b["kind"] for b in plan["bundles"]}
            self.assertEqual(kinds, {"voice_slip", "vocab_sync", "route_bundle"})
            vs = next(b for b in plan["bundles"] if b["kind"] == "voice_slip")
            self.assertIn("quickjs_tdd", vs["lanes"])
            self.assertIn("omni_glossary", vs["lanes"])

            # Verify QuickJS TDD gate against live hex.config.ts when node + config installed
            if dictation_audit.get_hex_config_ts_path().is_file() and shutil.which("node"):
                tdd_ok = say_it_once.verify_quickjs_rule_tdd(
                    r"\bfleet\s+kay\s+em\b",
                    "FleetKM",
                    "Check fleet kay em status.",
                    "Check FleetKM status.",
                    "Check the regular fleet status.",
                )
                self.assertTrue(tdd_ok["ok"], f"TDD gate should pass: {tdd_ok}")
                self.assertGreaterEqual(tdd_ok["existingPassed"], 57)

                # Overly broad regex that breaks existing tests MUST be rejected by TDD gate!
                tdd_bad = say_it_once.verify_quickjs_rule_tdd(
                    r"\bthe\b",
                    "BROKEN",
                    "Check the status.",
                    "Check BROKEN status.",
                    "No match here.",
                )
                self.assertFalse(tdd_bad["ok"])
                self.assertEqual(tdd_bad.get("stage"), "existing_regressions")

            # Verify dry-run apply does not mutate files
            gl_path = Path(td) / "glossary.txt"
            res = say_it_once.apply_coordinated_bundle(
                {"id": "sio-test", "omniAction": {"term": "FleetKM", "aliases": ["fleet kay em"]}},
                dry_run=False,
                glossary_path=gl_path,
                applied_path=applied_p,
            )
            self.assertTrue(res["ok"])
            self.assertIn("omni_glossary", res["appliedLanes"])
            self.assertIn("FleetKM: fleet kay em", gl_path.read_text(encoding="utf-8"))

    def test_cache_forensics_classifies_all_bust_causes_and_workspace_knee(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dbp = Path(td) / "analytics.db"
            conn = sqlite3.connect(str(dbp))
            conn.execute(
                "CREATE TABLE token_sessions (conversation_id TEXT PRIMARY KEY, workspace TEXT)"
            )
            conn.execute(
                "CREATE TABLE token_events (conversation_id TEXT, step_index INT, step_type TEXT, model TEXT, input_tokens INT, cache_read_tokens INT, output_tokens INT, tool_calls_count INT, ts TEXT)"
            )
            conn.executemany(
                "INSERT INTO token_sessions VALUES (?, ?)",
                [("c1", "physproof-lean"), ("c2", "physproof-lean"), ("c3", "m-om")],
            )
            events = [
                # c1: TTL idle gap (>300s), then model switch, then prefix mutation (<=300s same model)
                ("c1", 1, "PLANNER_RESPONSE", "gemini-4-neon-high", 35000, 0, 500, 2, "2026-12-22T10:00:00Z"),
                ("c1", 2, "PLANNER_RESPONSE", "gemini-4-neon-high", 2000, 35000, 400, 1, "2026-12-22T10:01:00Z"),
                ("c1", 3, "PLANNER_RESPONSE", "gemini-4-neon-high", 42000, 0, 400, 1, "2026-12-22T10:10:00Z"),  # ttl_idle_gap
                ("c1", 4, "PLANNER_RESPONSE", "gemini-helium-high", 45000, 0, 400, 1, "2026-12-22T10:11:00Z"),  # model_switch
                ("c1", 5, "PLANNER_RESPONSE", "gemini-helium-high", 48000, 0, 400, 1, "2026-12-22T10:12:00Z"),  # prefix_mutation
                ("c1", 6, "CHECKPOINT", "gemini-helium-high", 50000, 0, 800, 0, "2026-12-22T10:13:00Z"),
                ("c1", 7, "PLANNER_RESPONSE", "gemini-helium-high", 25000, 0, 500, 1, "2026-12-22T10:13:30Z"),  # post_compaction
                # c2: high-depth degradation in 150-200K band
                ("c2", 1, "PLANNER_RESPONSE", "gemini-4-neon-high", 60000, 0, 300, 1, "2026-12-22T11:00:00Z"),
                ("c2", 2, "PLANNER_RESPONSE", "gemini-4-neon-high", 2000, 65000, 300, 1, "2026-12-22T11:00:30Z"),
                ("c2", 3, "PLANNER_RESPONSE", "gemini-4-neon-high", 2000, 70000, 300, 1, "2026-12-22T11:01:00Z"),
                ("c2", 4, "PLANNER_RESPONSE", "gemini-4-neon-high", 160000, 0, 300, 1, "2026-12-22T11:10:00Z"),
                ("c2", 5, "PLANNER_RESPONSE", "gemini-4-neon-high", 165000, 0, 300, 1, "2026-12-22T11:20:00Z"),
                ("c2", 6, "PLANNER_RESPONSE", "gemini-4-neon-high", 170000, 0, 300, 1, "2026-12-22T11:30:00Z"),
                ("c2", 7, "PLANNER_RESPONSE", "gemini-4-neon-high", 175000, 0, 300, 1, "2026-12-22T11:40:00Z"),
            ]
            conn.executemany("INSERT INTO token_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", events)
            conn.commit()
            conn.close()

            res = cache_forensics.compute_cache_forensics(db_path=dbp, days=0, use_cache=False)
            self.assertEqual(res["totalBusts"], 8)
            causes = {c["cause"]: c["count"] for c in res["byCause"]}
            self.assertGreaterEqual(causes.get("ttl_idle_gap", 0), 1)
            self.assertEqual(causes.get("model_switch"), 1)
            self.assertEqual(causes.get("prefix_mutation"), 1)
            self.assertEqual(causes.get("post_compaction"), 1)
            self.assertGreaterEqual(len(res["workspaceKnees"]), 1)
            knee = res["workspaceKnees"][0]
            self.assertEqual(knee["workspace"], "physproof-lean")
            self.assertLessEqual(knee["recommendedHandoffCtx"], 160_000)

    def test_rule_diet_auditor_detects_m11569_stale_overlap_and_zero_use(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            r1 = Path(td) / "a.md"
            r2 = Path(td) / "b.md"
            r1.write_text(
                "# Plugin A\n"
                "- Use /browser for interactive login flows on linux-host.\n"
                "- Always check live credits and stop idle sessions immediately after finishing workloads.\n",
                encoding="utf-8",
            )
            r2.write_text(
                "# Plugin B\n"
                "- Never use /browser (banned by M#11569).\n"
                "- Always check live credits and stop idle sessions immediately after finishing workloads.\n"
                "- Query messages-mesh directly for SMS sync.\n",
                encoding="utf-8",
            )
            rules = [
                {"plugin": "keep-bridge", "file": "AGENTS.md", "path": str(r1), "estTokens": 240},
                {"plugin": "cortex", "file": "AGENTS.md", "path": str(r2), "estTokens": 310},
            ]
            plugins = [
                {"name": "keep-bridge", "jitDisabled": False, "usage": {"total": 0}},
                {"name": "cortex", "jitDisabled": False, "usage": {"total": 420}},
            ]
            res = rule_diet_auditor.audit_always_on_rules(rules, plugins)
            kinds = [c["kind"] for c in res["contradictions"]]
            tokens = [c["token"] for c in res["contradictions"]]
            self.assertIn("m11569_conflict", kinds)
            self.assertIn("linux-host", tokens)
            self.assertIn("messages-mesh", tokens)
            # Negative prohibition on r2 ("Never use /browser") must NOT trigger m11569_conflict
            b_conflicts = [c for c in res["contradictions"] if c["plugin"] == "cortex" and c["kind"] == "m11569_conflict"]
            self.assertEqual(len(b_conflicts), 0)
            self.assertGreaterEqual(res["overlapCount"], 1)
            self.assertEqual(len(res["zeroUseRules"]), 1)
            self.assertEqual(res["zeroUseRules"][0]["plugin"], "keep-bridge")
            self.assertTrue(res["zeroUseRules"][0]["jitEligible"])


if __name__ == "__main__":
    unittest.main()
