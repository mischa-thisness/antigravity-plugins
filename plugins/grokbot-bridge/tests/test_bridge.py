#!/usr/bin/env python3
"""Automated unit & SEP-1865 MCP App verification suite for grokbot-bridge."""
from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if not SCRIPTS_DIR.is_dir():
    SCRIPTS_DIR = PLUGIN_ROOT / "plugin" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_bridge  # noqa: E402
import antigravity_mcp  # noqa: E402
import x_research  # noqa: E402


class BridgeUnitTests(unittest.TestCase):
    def test_effective_effort_strips_conflict(self) -> None:
        self.assertEqual(agy_bridge.effective_effort("gemini-4-neon-xhigh", "high"), "")
        self.assertEqual(agy_bridge.effective_effort("gemini-4-carbon-high", "medium"), "")
        self.assertEqual(agy_bridge.effective_effort("gemini-3.8-flash-low", "high"), "")
        self.assertEqual(agy_bridge.effective_effort("gemini-pro-orchestrator", "high"), "high")
        self.assertEqual(agy_bridge.effective_effort("", "high"), "high")

    def test_secret_redaction(self) -> None:
        tok_bearer = "super_secret_token_" + "value_123456"
        tok_whsec = "whsec_" + "abcdef1234567890abcdef"
        tok_aiza = "AIza" + "SyDummyKeyValue1234567890123456789"
        tok_ops = "ops_" + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        sample = f"Authorization: Bearer {tok_bearer} {tok_whsec} {tok_aiza} {tok_ops}"
        red = agy_bridge.redact(sample)
        self.assertNotIn(tok_bearer, red)
        self.assertNotIn(tok_whsec, red)
        self.assertNotIn(tok_aiza, red)
        self.assertNotIn(tok_ops, red)

    def test_standard_webhook_hmac_signing(self) -> None:
        secret = "whsec_" + base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("ascii")
        sig = agy_bridge.sign_standard_webhook(secret, "msg_123", "1700000000", b'{"ok":true}')
        self.assertTrue(sig.startswith("v1,"))
        self.assertGreater(len(sig), 40)

    def test_monitor_html_self_contained(self) -> None:
        html = (SCRIPTS_DIR / "bridge_monitor_ui.html").read_text(encoding="utf-8")
        self.assertIn("Grok Bot Bridge Monitor", html)
        self.assertIn("ui/initialize", html)
        self.assertIn("com.google.antigravity/toggle-aux-pane", html)
        self.assertNotIn("<script src=", html)
        self.assertNotIn("<link rel=\"stylesheet\"", html)

    def test_antigravity_mcp_stdio_handshake(self) -> None:
        msgs = "\n".join(
            json.dumps(m)
            for m in [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
                },
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            ]
        ) + "\n"
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "antigravity_mcp.py"), "--stdio"],
            input=msgs,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=15,
            check=True,
        )
        resps = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(resps), 2)
        tools = [t["name"] for t in resps[1]["result"]["tools"]]
        self.assertGreaterEqual(len(tools), 17)
        self.assertIn("agy_ask", tools)
        self.assertIn("agy_deep_research", tools)
        for expected in ("life_action_upsert", "life_action_complete", "life_obligation_upsert", "life_log_run", "x_research_sync_state", "x_research_ingest", "x_research_search", "x_research_triage", "x_research_stats"):
            self.assertIn(expected, tools)
        # When sibling plugins are installed, dynamic discovery mounts Life OS, Homelab Stack, and Cortex Hub tools
        if agy_bridge._resolve_plugin_scripts_dir("life-os", "life_mcp.py"):
            for life_tool in ("life_action_list", "life_finance_summary", "privacy_dashboard_summary", "life_sync_peers"):
                self.assertIn(life_tool, tools)
        if agy_bridge._resolve_plugin_scripts_dir("homelab-hub", "homelab_hub_mcp.py"):
            for hl_tool in ("homelab_status", "netops_adguard_control", "peer_status", "ts_devices_list"):
                self.assertIn(hl_tool, tools)
        if agy_bridge._resolve_plugin_scripts_dir("cortex", "cortex_mcp.py") or agy_bridge._resolve_plugin_scripts_dir("cortex-memory", "cortex_mcp.py"):
            for cx_tool in ("cortex_recall", "kg_query_entity", "intent_manage", "cortex_sync"):
                self.assertIn(cx_tool, tools)
        # Forbidden remote tools must never appear in tools/list
        for banned in ("life_finance_configure", "life_cleaner_execute", "peer_exec", "peer_read_file", "ts_device_delete", "ts_api_raw", "profile_doc"):
            self.assertNotIn(banned, tools)

    def test_grokbot_mcp_sep1865_protocol(self) -> None:
        msgs = "\n".join(
            json.dumps(m)
            for m in [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2026-01-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
                },
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {}},
                {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "ui://grokbot-bridge/monitor.html"}},
            ]
        ) + "\n"
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "grokbot_mcp.py")],
            input=msgs,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=15,
            check=True,
        )
        resps = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(resps), 4)
        tmap = {t["name"]: t for t in resps[1]["result"]["tools"]}
        self.assertIn("open_grokbot_bridge", tmap)
        for xr_tool in ("x_research_search", "x_research_get", "x_research_stats", "x_research_triage", "x_research_sync"):
            self.assertIn(xr_tool, tmap)
        self.assertEqual(tmap["open_grokbot_bridge"]["_meta"]["ui"]["resourceUri"], "ui://grokbot-bridge/monitor.html")
        eps = [e["type"] for e in tmap["open_grokbot_bridge"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]]
        self.assertEqual(eps, ["aux_pane", "global"])
        self.assertEqual(tmap["bridge_monitor_snapshot"]["_meta"]["ui"]["visibility"], ["app"])
        content = resps[3]["result"]["contents"][0]
        self.assertEqual(content["mimeType"], "text/html;profile=mcp-app")
        self.assertIn("Grok Bot Bridge Monitor", content["text"])

    def test_open_conversation_rejects_malicious_plugin_name(self) -> None:
        res = agy_bridge.open_antigravity_conversation(mode="app", plugin_name='x"; id; #')
        self.assertFalse(res.get("ok"))
        self.assertIn("Invalid plugin_name", res.get("error", ""))

    def test_life_scope_allowlist_blocks_forbidden_tools_and_secrets(self) -> None:
        orig_jobs_db = agy_bridge.JOBS_DB
        with tempfile.TemporaryDirectory() as td:
            agy_bridge.JOBS_DB = Path(td) / "jobs.db"
            try:
                for bad_tool in (
                    "life_cleaner_execute",
                    "life_finance_configure",
                    "life_finance_link_start",
                    "sync_1password_audit",
                    "life_agent_batch",
                    "open_life_hub",
                    "peer_exec",
                    "peer_read_file",
                    "ts_device_delete",
                    "ts_keys_manage",
                    "ts_api_raw",
                    "profile_doc",
                ):
                    res = antigravity_mcp.call_tool(bad_tool, {})
                    self.assertFalse(res.get("ok"))
                    self.assertTrue(res.get("rejected"))
                    self.assertIn("Forbidden", res.get("error", ""))
                    self.assertTrue(res.get("request_id", "").startswith("req-"))

                sec_res = antigravity_mcp.call_tool(
                    "life_action_upsert",
                    {"title": "Leak test", "summary": "Read ~/.config/life-os/plaid_secrets.json", "idempotency_key": "k-sec-1"},
                )
                self.assertFalse(sec_res.get("ok"))
                self.assertTrue(sec_res.get("rejected"))

                sec_res2 = antigravity_mcp.call_tool(
                    "homelab_status",
                    {"note": "check ~/.config/op/bot-service-token"},
                )
                self.assertFalse(sec_res2.get("ok"))
                self.assertTrue(sec_res2.get("rejected"))

                no_key = antigravity_mcp.call_tool("life_action_complete", {"slug": "foo"})
                self.assertFalse(no_key.get("ok"))
                self.assertIn("idempotency_key", no_key.get("error", ""))
            finally:
                agy_bridge.JOBS_DB = orig_jobs_db

    def test_redact_obj_and_webhook_fail_fast_on_missing_secret(self) -> None:
        tok_crsr = "crsr_" + "1234567890abcdef1234"
        nested = {"a": "Bearer super_secret_token_" + "value_123456", "b": ["ok", tok_crsr]}
        clean = agy_bridge.redact_obj(nested)
        self.assertNotIn("super_secret_token_" + "value_123456", clean["a"])
        self.assertNotIn(tok_crsr, clean["b"][1])

        orig_wh = agy_bridge.WEBHOOKS_FILE
        orig_sec = agy_bridge.WEBHOOK_SECRETS_FILE
        orig_jobs = agy_bridge.JOBS_DB
        orig_read = agy_bridge._op_read_cached
        with tempfile.TemporaryDirectory() as td:
            agy_bridge.WEBHOOKS_FILE = Path(td) / "webhooks.json"
            agy_bridge.WEBHOOK_SECRETS_FILE = Path(td) / "webhook_secrets.json"
            agy_bridge.JOBS_DB = Path(td) / "jobs.db"
            agy_bridge.WEBHOOKS_FILE.write_text(
                json.dumps(
                    {
                        "default": "inbox",
                        "routines": {
                            "inbox": {
                                "url": "https://example.com/webhook",
                                "secret_op_ref": "op://Bot/MissingItem/credential",
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            agy_bridge._op_read_cached = lambda ref, timeout=15: ""
            try:
                res = agy_bridge.send_grokbot_webhook(title="Test", summary="Body")
                self.assertFalse(res.get("ok"))
                self.assertIn("secret resolution returned empty", res.get("error", ""))
                self.assertNotIn("http_status", res)
            finally:
                agy_bridge.WEBHOOKS_FILE = orig_wh
                agy_bridge.WEBHOOK_SECRETS_FILE = orig_sec
                agy_bridge.JOBS_DB = orig_jobs
                agy_bridge._op_read_cached = orig_read

    def test_life_migration_idempotency_and_event_sync(self) -> None:
        lm, ls = agy_bridge._load_life_modules()
        with tempfile.TemporaryDirectory() as td:
            d1 = Path(td) / "host1"
            d2 = Path(td) / "host2"
            d1.mkdir()
            d2.mkdir()

            # Simulate legacy user_version=0 DB with same-second action_events rows
            raw_conn = sqlite3.connect(str(d1 / "life_os.db"))
            raw_conn.executescript(
                """
                CREATE TABLE action_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_slug TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                INSERT INTO action_events(action_slug, event_type, detail, created_at)
                VALUES ('s1', 'signal_linked', 'msg A', '2026-11-30T23:31:06Z'),
                       ('s1', 'signal_linked', 'msg B', '2026-11-30T23:31:06Z');
                """
            )
            raw_conn.commit()
            raw_conn.close()

            c1 = lm.init_db(d1)
            self.assertEqual(c1.execute("PRAGMA user_version").fetchone()[0], lm.SCHEMA_VERSION)
            legacy_rows = c1.execute("SELECT id, event_id, actor FROM action_events ORDER BY id").fetchall()
            self.assertEqual(len(legacy_rows), 2)
            self.assertNotEqual(legacy_rows[0]["event_id"], legacy_rows[1]["event_id"])
            self.assertEqual(legacy_rows[0]["actor"], "antigravity")
            c1.close()

            # Upsert + idempotent replay + monotonic updated_at
            r1 = agy_bridge.life_action_upsert(
                {"slug": "unit-test-item", "title": "Unit Test Item", "priority": "P2", "status": "open"},
                idempotency_key="ut-upsert-1",
                require_idempotency_key=True,
                data_dir=d1,
                sync_mode="none",
            )
            self.assertTrue(r1["ok"])
            self.assertFalse(r1["idempotent_replay"])
            ts1 = r1["action_item"]["updated_at"]
            self.assertTrue(ts1.endswith("Z") and "T" in ts1)

            r1_dup = agy_bridge.life_action_upsert(
                {"slug": "unit-test-item", "title": "Unit Test Item", "priority": "P2", "status": "open"},
                idempotency_key="ut-upsert-1",
                require_idempotency_key=True,
                data_dir=d1,
                sync_mode="none",
            )
            self.assertTrue(r1_dup["ok"])
            self.assertTrue(r1_dup["idempotent_replay"])
            self.assertEqual(r1_dup["event_id"], r1["event_id"])

            # Complete immediately -> updated_at must strictly advance (+1s monotonic)
            r2 = agy_bridge.life_action_complete(
                "unit-test-item",
                status="done",
                note="Finished in unit test",
                idempotency_key="ut-comp-1",
                require_idempotency_key=True,
                data_dir=d1,
                sync_mode="none",
            )
            self.assertTrue(r2["ok"])
            self.assertGreater(r2["action_item"]["updated_at"], ts1)

            # Obligation upsert MUST log an action_events row
            ro = agy_bridge.life_obligation_upsert(
                {"slug": "vault-ut-1", "name": "Unit Vault Card", "category": "account"},
                idempotency_key="ut-obl-1",
                require_idempotency_key=True,
                data_dir=d1,
                sync_mode="none",
            )
            self.assertTrue(ro["ok"])
            self.assertTrue(ro["event_id"].startswith("ev-obl-"))

            # log_run + replay
            rr = agy_bridge.life_log_run(
                "unit-test-item",
                "Verified via unit test",
                idempotency_key="ut-run-1",
                require_idempotency_key=True,
                data_dir=d1,
                sync_mode="none",
            )
            self.assertTrue(rr["ok"])
            self.assertEqual(rr["agent_run"]["host"], "grok-bot")
            self.assertEqual(rr["agent_run"]["playbook"], "grok")
            self.assertEqual(rr["agent_run"]["execution_mode"], "chat")
            rr_dup = agy_bridge.life_log_run(
                "unit-test-item",
                "Verified via unit test",
                idempotency_key="ut-run-1",
                require_idempotency_key=True,
                data_dir=d1,
                sync_mode="none",
            )
            self.assertTrue(rr_dup["idempotent_replay"])
            self.assertEqual(rr_dup["run_id"], rr["run_id"])

            # Sync bundle d1 -> d2 and confirm events_merged > 0, then 0 on second merge
            c1 = lm.init_db(d1)
            bundle = ls.export_bundle(c1)
            c1.close()
            c2 = lm.init_db(d2)
            m1 = ls.merge_bundle(c2, bundle)
            self.assertGreater(m1["events_merged"], 0)
            self.assertEqual(m1["actions_merged"], 1)
            self.assertEqual(m1["vault_merged"], 1)
            self.assertEqual(m1["runs_merged"], 1)
            m2 = ls.merge_bundle(c2, bundle)
            self.assertEqual(m2["events_merged"], 0)
            c2.close()

            # CLI subcommands against d2
            cli_env = os.environ.copy()
            cli_env["PYTHONUTF8"] = "1"
            p = subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "agy_bridge.py"), "life", "action-upsert",
                    "--data-dir", str(d2), "--no-sync", "--idempotency-key", "cli-ut-1",
                    "--slug", "cli-ut-item", "--title", "CLI UT Item", "--priority", "P3",
                ],
                capture_output=True, text=True, encoding="utf-8", env=cli_env, check=True,
            )
            self.assertTrue(json.loads(p.stdout)["ok"])

    def test_x_research_vault_fts_emoji_raw_v2_triage_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "x_research.db"
            vault_dir = Path(td) / "X-Research"

            # 1. Raw X API v2 quote-post + reply ingestion with note_tweet & includes
            raw_v2 = {
                "data": [
                    {
                        "id": "2000000000000000101",
                        "author_id": "999001",
                        "created_at": "2026-12-08T17:00:00.000Z",
                        "text": "👍👍",
                        "referenced_tweets": [{"type": "quoted", "id": "2000000000000000050"}],
                    },
                    {
                        "id": "2000000000000000102",
                        "author_id": "999001",
                        "created_at": "2026-12-08T18:00:00.000Z",
                        "text": "🔥 check WebGPU shader compiler",
                        "referenced_tweets": [{"type": "replied_to", "id": "2000000000000000051"}],
                    },
                ],
                "includes": {
                    "users": [
                        {"id": "999001", "username": "researcher_me", "name": "Researcher"},
                        {"id": "999002", "username": "ai_lab", "name": "AI Lab"},
                        {"id": "999003", "username": "gpu_dev", "name": "GPU Dev"},
                    ],
                    "tweets": [
                        {
                            "id": "2000000000000000050",
                            "author_id": "999002",
                            "text": "Short",
                            "note_tweet": {
                                "text": "Launching Invariant Earth: autonomous agent API for physical world telemetry https://github.com/example/invariant",
                                "entities": {"urls": [{"expanded_url": "https://github.com/example/invariant"}]},
                            },
                        },
                        {
                            "id": "2000000000000000051",
                            "author_id": "999003",
                            "text": "WebGPU makes every legacy engine redundant for WGSL compute shaders",
                        },
                    ],
                },
                "meta": {"newest_id": "2000000000000000102", "oldest_id": "2000000000000000101"},
            }
            r1 = x_research.ingest_batch(
                stream="posts",
                raw_x_response=raw_v2,
                owner_handle="researcher_me",
                hydrate="none",
                db_override=db_path,
                vault_override=vault_dir,
            )
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["inserted"], 2)
            self.assertEqual(r1["totals"]["posts"], 1)
            self.assertEqual(r1["totals"]["replies"], 1)

            # 2. Bookmark + Like stream merge on existing item preserves flags & adds folder
            r2 = x_research.ingest_batch(
                stream="bookmarks",
                items=[{"tweet_id": "2000000000000000101"}],
                bookmark_folder="AI Agents",
                owner_handle="researcher_me",
                hydrate="none",
                db_override=db_path,
                vault_override=vault_dir,
            )
            self.assertTrue(r2["ok"])
            self.assertEqual(r2["updated"], 1)

            # 3. Exact emoji repeat filter ('👍👍') + FTS5 quoted text search
            s1 = x_research.search_items(query="Invariant Earth", emoji="👍👍", db_override=db_path)
            self.assertEqual(s1["total_matches"], 1)
            card = s1["results"][0]
            self.assertEqual(card["tweet_id"], "2000000000000000101")
            self.assertEqual(card["my_emojis"], "👍👍")
            self.assertIn("bookmarks", card["streams"])
            self.assertIn("AI Agents", card["bookmark_folders"])
            self.assertIn("github", card["auto_tags"])
            self.assertIn("ai-agents", card["auto_tags"])

            # 4. Parent reply context search + has_note filter
            s2 = x_research.search_items(query="WGSL", stream="replies", has_note=True, db_override=db_path)
            self.assertEqual(s2["total_matches"], 1)
            self.assertEqual(s2["results"][0]["reply_to"]["author"], "gpu_dev")

            # 5. Triage + re-ingest MUST preserve triage state
            tr = x_research.triage_items(
                tweet_ids=["2000000000000000101"],
                action_status="triaged",
                action_priority="P1",
                action_notes="Evaluate API for local robotics",
                linked_project="homelab",
                add_tags=["robotics-eval"],
                db_override=db_path,
                vault_override=vault_dir,
            )
            self.assertEqual(tr["updated"], ["2000000000000000101"])
            x_research.ingest_batch(
                stream="likes",
                tweet_ids=["2000000000000000101"],
                owner_handle="researcher_me",
                hydrate="none",
                db_override=db_path,
                vault_override=vault_dir,
            )
            got = x_research.get_item("2000000000000000101", db_override=db_path)
            self.assertEqual(got["item"]["action_status"], "triaged")
            self.assertEqual(got["item"]["action_priority"], "P1")
            self.assertIn("likes", got["item"]["streams"])

            # 6. Markdown vault export & sync_state watermarks
            exp = x_research.export_vault(db_override=db_path, vault_override=vault_dir)
            self.assertTrue(exp["ok"])
            self.assertTrue((vault_dir / "README.md").exists())
            self.assertTrue((vault_dir / "Inbox.md").exists())
            self.assertTrue((vault_dir / "Monthly" / "2026-12.md").exists())

            st = x_research.get_sync_state(db_override=db_path)
            self.assertEqual(st["streams"]["posts"]["since_id"], "2000000000000000102")
            self.assertIn("2000000000000000101", st["recent_bookmark_ids"])
            self.assertIn("2000000000000000101", st["recent_like_ids"])

            # 7. Fast-path dispatch via agy_run_skill(skill_name='x-research', prompt='{"op": ...}')
            orig_env_db = os.environ.get("X_RESEARCH_DB")
            os.environ["X_RESEARCH_DB"] = str(db_path)
            try:
                fp = antigravity_mcp._dispatch_tool(
                    "agy_run_skill",
                    {"skill_name": "x-research", "prompt": json.dumps({"op": "search", "query": "Invariant", "emoji": "👍👍"})},
                )
                self.assertTrue(fp["ok"])
                self.assertEqual(fp["total_matches"], 1)
            finally:
                if orig_env_db is None:
                    os.environ.pop("X_RESEARCH_DB", None)
                else:
                    os.environ["X_RESEARCH_DB"] = orig_env_db

    def test_grok_cli_linux_fallback_routing(self):
        """Verify smart Linux fallback for macOS-only grokbot CLI and unauth local grok CLI."""
        from unittest import mock
        import grokbot_mcp

        # 1. Local grokbot failing with macOS Keychain error on Linux falls back to Darwin peer
        fake_fail = mock.MagicMock(returncode=1, stdout="", stderr="GrokBot auth needs macOS with the Grok Bot app installed.")
        with (
            mock.patch("platform.system", return_value="Linux"),
            mock.patch.object(agy_bridge, "find_bin", return_value="/home/user/.local/bin/grokbot"),
            mock.patch.object(agy_bridge, "self_host", return_value="linux-host"),
            mock.patch.object(agy_bridge, "_mesh_peers", return_value={"peers": {"mac-host": {"os": "darwin"}}}),
            mock.patch.object(agy_bridge, "load_bridge_config", return_value={"grok_cli_node": "mac-host"}),
            mock.patch("subprocess.run", return_value=fake_fail),
            mock.patch.object(agy_bridge, "mesh_post", return_value={"ok": True, "returncode": 0, "stdout": "Grok (ready)", "stderr": ""}) as m_post,
        ):
            res = grokbot_mcp._run_grok_cli(["grokbot", "agents"], timeout=30)
            self.assertTrue(res["ok"])
            self.assertEqual(res["node"], "mac-host")
            self.assertIn("Grok", res["stdout"])
            m_post.assert_called_once()

        # 2. Local grok unauthenticated falls back to configured grok_cli_node
        fake_unauth = mock.MagicMock(returncode=1, stdout="Approve in your browser to finish signing in.", stderr="")
        with (
            mock.patch.object(agy_bridge, "find_bin", return_value="/usr/bin/grok"),
            mock.patch.object(agy_bridge, "self_host", return_value="linux-host"),
            mock.patch.object(agy_bridge, "load_bridge_config", return_value={"grok_cli_node": "mac-host"}),
            mock.patch("subprocess.run", return_value=fake_unauth),
            mock.patch.object(agy_bridge, "mesh_post", return_value={"ok": True, "returncode": 0, "stdout": "42", "stderr": ""}) as m_post2,
        ):
            res2 = grokbot_mcp._run_grok_cli(["grok", "-p", "21*2"], timeout=30)
            self.assertTrue(res2["ok"])
            self.assertEqual(res2["node"], "mac-host")
            self.assertEqual(res2["stdout"], "42")
            m_post2.assert_called_once()

    def test_antigravity_mcp_claude_toolset_and_depth_guard(self) -> None:
        reqs = "\n".join(
            json.dumps(m)
            for m in [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "life_briefing", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "agy_open_conversation", "arguments": {}}},
            ]
        ) + "\n"
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "antigravity_mcp.py"), "--stdio", "--toolset", "claude"],
            input=reqs,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=15,
            check=True,
        )
        resps = {r["id"]: r["result"] for r in (json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip())}
        offered = {t["name"] for t in resps[2]["tools"]}
        self.assertEqual(offered, set(antigravity_mcp.CLAUDE_TOOLSET_ALLOWLIST))
        self.assertNotIn("life_briefing", offered)
        self.assertNotIn("agy_open_conversation", offered)
        self.assertTrue(resps[3]["isError"])
        self.assertIn("disabled in --toolset claude", resps[3]["content"][0]["text"])
        self.assertTrue(resps[4]["isError"])

        # Symmetric 1-hop recursion guard: AGENT_BRIDGE_DEPTH=1 must fail closed before delegating
        depth_reqs = "\n".join(
            json.dumps(m)
            for m in [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "agy_ask", "arguments": {"prompt": "loop"}}},
            ]
        ) + "\n"
        env_nested = {**os.environ, "AGENT_BRIDGE_DEPTH": "1"}
        proc_d = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "antigravity_mcp.py"), "--stdio", "--toolset", "claude"],
            input=depth_reqs,
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env_nested,
            timeout=15,
            check=True,
        )
        resps_d = {r["id"]: r["result"] for r in (json.loads(ln) for ln in proc_d.stdout.splitlines() if ln.strip())}
        self.assertTrue(resps_d[2]["isError"])
        self.assertIn("one-hop agent bridge limit", resps_d[2]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
