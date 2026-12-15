#!/usr/bin/env python3
"""Hermetic unit tests for Command Deck Token Burn telemetry & Peer Mesh sync."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import command_deck_mcp as mcp_mod  # noqa: E402
import burn_telemetry as tb  # noqa: E402


class TestTokenBurn(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.db_a = self.tmp / "host_a.db"
        self.db_b = self.tmp / "host_b.db"
        self.fake_gemini = self.tmp / "gemini"
        self._orig_roots = list(tb.SURFACE_ROOTS)
        self._orig_gemini = tb.GEMINI_ROOT

    def tearDown(self) -> None:
        tb.SURFACE_ROOTS[:] = self._orig_roots
        tb.GEMINI_ROOT = self._orig_gemini
        self._td.cleanup()

    def _write_transcript(self, surface: str, cid: str, lines: list[dict]) -> Path:
        root = self.fake_gemini / ({"app": "antigravity", "cli": "antigravity-cli", "ide": "antigravity-ide"}[surface])
        tf = root / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
        tf.parent.mkdir(parents=True, exist_ok=True)
        with tf.open("w", encoding="utf-8") as f:
            for obj in lines:
                f.write(json.dumps(obj) + "\n")
        return tf

    def _write_summaries_db(self, surface: str, rows: list[tuple]) -> None:
        root = self.fake_gemini / ({"app": "antigravity", "cli": "antigravity-cli", "ide": "antigravity-ide"}[surface])
        root.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(root / "conversation_summaries.db"))
        con.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                title TEXT,
                workspace_uris TEXT,
                parent_conversation_id TEXT,
                nesting_depth INTEGER,
                agent_name TEXT
            )
            """
        )
        con.executemany("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)", rows)
        con.commit()
        con.close()

    def test_incremental_index_compaction_and_trees(self) -> None:
        tb.GEMINI_ROOT = self.fake_gemini
        tb.SURFACE_ROOTS[:] = [
            ("app", self.fake_gemini / "antigravity"),
            ("cli", self.fake_gemini / "antigravity-cli"),
        ]
        self._write_summaries_db(
            "app",
            [
                ("root-001", "Build Telemetry Engine", '["file:///C:/Projects/demo-app"]', "", 0, ""),
                ("sub-001", "", '["file:///C:/Projects/demo-app"]', "root-001", 1, "research"),
            ],
        )
        tf_root = self._write_transcript(
            "app",
            "root-001",
            [
                {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-06T10:00:00Z", "content": "<USER_REQUEST>Build it</USER_REQUEST>"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-06T10:00:05Z", "model": "gemini-4-neon-xhigh", "input_tokens": 30000, "cache_read_tokens": 0, "output_tokens": 500, "tool_calls": [{"name": "read_file"}]},
                {"step_index": 2, "type": "PLANNER_RESPONSE", "created_at": "2026-12-06T10:00:20Z", "model": "gemini-4-neon-xhigh", "input_tokens": 10000, "cache_read_tokens": 30000, "output_tokens": 800, "tool_calls": [{"name": "edit_file"}, {"name": "run_command"}]},
                {"step_index": 3, "type": "CHECKPOINT", "created_at": "2026-12-06T10:01:00Z", "model": "", "input_tokens": 5000, "cache_read_tokens": 40000, "output_tokens": 2000},
            ],
        )
        self._write_transcript(
            "app",
            "sub-001",
            [
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-06T10:00:10Z", "model": "gemini-4-hydrogen-tiered-high", "input_tokens": 12000, "cache_read_tokens": 0, "output_tokens": 400, "tool_calls": []},
            ],
        )

        # Cold index
        scan1 = tb.index_local_token_usage(db_path=self.db_a)
        self.assertEqual(scan1["filesUpdated"], 2)
        self.assertEqual(scan1["eventsAdded"], 4)

        # Warm no-op index
        scan2 = tb.index_local_token_usage(db_path=self.db_a)
        self.assertEqual(scan2["filesUpdated"], 0)
        self.assertEqual(scan2["eventsAdded"], 0)

        # Append one more turn to root-001 and verify byte-offset incremental resume
        with tf_root.open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "step_index": 4,
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-12-06T10:02:00Z",
                        "model": "gemini-4-neon-xhigh",
                        "input_tokens": 20000,
                        "cache_read_tokens": 0,
                        "output_tokens": 600,
                        "tool_calls": [],
                    }
                )
                + "\n"
            )
        scan3 = tb.index_local_token_usage(db_path=self.db_a)
        self.assertEqual(scan3["filesUpdated"], 1)
        self.assertEqual(scan3["eventsAdded"], 1)

        # Query rollup
        res = tb.query_token_burn(refresh=False, db_path=self.db_a)
        s = res["summary"]
        self.assertEqual(s["sessions"], 2)
        self.assertEqual(s["rootSessions"], 1)
        self.assertEqual(s["subagentSessions"], 1)
        self.assertEqual(s["calls"], 5)
        self.assertEqual(s["compactions"], 1)
        self.assertEqual(s["toolCalls"], 3)
        self.assertEqual(s["input"], 77000)
        self.assertEqual(s["cache"], 70000)
        self.assertEqual(s["output"], 4300)
        self.assertEqual(s["total"], 151300)
        self.assertEqual(s["turn1Median"], 30000)
        self.assertEqual(s["peakCtxMax"], 45000)

        # Check root tree rolls up child subagent
        self.assertEqual(len(res["topTrees"]), 1)
        tr = res["topTrees"][0]
        self.assertEqual(tr["cid"], "root-001")
        self.assertEqual(tr["childCount"], 1)
        self.assertEqual(tr["subagentTotal"], 12400)
        self.assertEqual(tr["total"], 151300)

        # Check subagent detail title resolution
        sub_det = tb.query_session_detail("sub-001", db_path=self.db_a)
        self.assertIn("[research]", sub_det["title"])
        self.assertIn("Build Telemetry Engine", sub_det["title"])

        # Lossless gzip+b64 peer sync round-trip & idempotency
        bundle = tb.export_token_bundle(compress=True, db_path=self.db_a)
        self.assertEqual(bundle["format"], "gzip-b64-v1")
        imp1 = tb.import_token_bundle(bundle, db_path=self.db_b)
        self.assertEqual(imp1["newEvents"], 5)
        self.assertEqual(imp1["newSessions"], 2)
        imp2 = tb.import_token_bundle(bundle, db_path=self.db_b)
        self.assertEqual(imp2["newEvents"], 0)
        self.assertEqual(imp2["newSessions"], 0)
        res_b = tb.query_token_burn(refresh=False, db_path=self.db_b)
        self.assertEqual(res_b["summary"]["total"], 151300)

    def test_workspace_slug_and_model_labels(self) -> None:
        self.assertEqual(tb._extract_workspace_slug('["file:///C:/Users/example/.gemini/antigravity/worktrees/MyRepo/feat_branch"]'), "MyRepo")
        self.assertEqual(tb._extract_workspace_slug('["file:///c%3A/Users/example/Projects/cool-app"]'), "cool-app")
        self.assertEqual(tb._extract_workspace_slug('["file:///"]'), "")
        self.assertEqual(tb._extract_workspace_slug('["file:///Users/example"]'), "~")
        self.assertEqual(tb._extract_workspace_slug('["file:///Users/example/projects"]'), "~/Projects")
        self.assertEqual(tb.format_model_label("gemini-4-neon-xhigh"), "Gemini 4 Neon (XHigh)")
        self.assertEqual(tb.format_model_label("checkpoint"), "Compaction Checkpoint")

    def test_mcp_tool_schema_registered(self) -> None:
        tools = {t["name"]: t for t in mcp_mod.get_tools()}
        self.assertIn("atlas_token_burn", tools)
        self.assertIn("tokens", tools["open_command_deck"]["inputSchema"]["properties"]["tab"]["enum"])
        self.assertIn("tokens", tools["open_command_deck"]["inputSchema"]["properties"]["subtab"]["enum"])


if __name__ == "__main__":
    unittest.main()
