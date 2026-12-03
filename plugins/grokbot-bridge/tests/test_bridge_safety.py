#!/usr/bin/env python3
"""Safety tests for bridge-originated agent runs: permission policy, scoped tokens, approval, rate limit."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = TESTS_DIR.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
for _p in (TESTS_DIR, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import hermetic_home  # noqa: E402,F401  (isolates HOME before agy_bridge resolves its paths)
import agy_bridge  # noqa: E402
import antigravity_mcp  # noqa: E402

SKIP = agy_bridge.SKIP_PERMISSIONS_FLAG
HTTP_AGENT = {"transport": "http", "scope": antigravity_mcp.SCOPE_AGENT}
HTTP_READ = {"transport": "http", "scope": antigravity_mcp.SCOPE_READ}
AGENT_TOOLS = ("agy_ask", "agy_run_skill", "agy_deep_research", "agy_open_conversation", "agy_job_cancel", "cortex_store")
POLICY_ENV = ("AGY_BRIDGE_SKIP_PERMISSIONS", "ANTIGRAVITY_BRIDGE_AGENT_APPROVAL")


class _IsolatedBridge(unittest.TestCase):
    """Redirect every runtime path of agy_bridge into a temp dir, whatever HOME the suite runs under."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="agy-bridge-safety-"))
        bridge_dir = self.tmp / "bridge"
        mesh_dir = self.tmp / "mesh"
        cortex_dir = self.tmp / "cortex"
        for d in (bridge_dir, mesh_dir, cortex_dir):
            d.mkdir(parents=True)
        peers = {"self": "testhost", "port": 18789, "peers": {"remotebox": {"url": "https://remotebox.example.ts.net:8443"}}}
        (mesh_dir / "peers.json").write_text(json.dumps(peers), encoding="utf-8")
        paths = {
            "BRIDGE_DIR": bridge_dir,
            "JOBS_DB": bridge_dir / "jobs.db",
            "WEBHOOKS_FILE": bridge_dir / "webhooks.json",
            "WEBHOOK_SECRETS_FILE": bridge_dir / "webhook_secrets.json",
            "BRIDGE_CONFIG_FILE": bridge_dir / "config.json",
            "TOKEN_FILE": bridge_dir / "token",
            "READ_TOKEN_FILE": bridge_dir / "read_token",
            "REPORTS_DIR": bridge_dir / "reports",
            "MESH_DIR": mesh_dir,
            "MESH_PEERS_FILE": mesh_dir / "peers.json",
            "MESH_TOKEN_FILE": mesh_dir / "token",
            "CORTEX_DIR": cortex_dir,
            "CORTEX_DB": cortex_dir / "cortex.db",
            "LIFE_OS_DB": cortex_dir / "life_os.db",
            "PLUGINS_DIR": self.tmp / "plugins",
            "SKILLS_DIR": self.tmp / "skills",
        }
        self.addCleanup(mock.patch.stopall)
        for name, value in paths.items():
            mock.patch.object(agy_bridge, name, value).start()
        saved_env = dict(os.environ)

        def _restore_env() -> None:
            os.environ.clear()
            os.environ.update(saved_env)

        self.addCleanup(_restore_env)
        for key in POLICY_ENV + ("ANTIGRAVITY_BRIDGE_TOKEN", "ANTIGRAVITY_BRIDGE_READ_TOKEN", "PEER_MESH_TOKEN"):
            os.environ.pop(key, None)
        agy_bridge._PERMISSION_FEATURE_CACHE.clear()
        antigravity_mcp._AGENT_CALL_TIMES.clear()
        # Nothing in these tests may start a worker process or a real agent.
        self.spawn = mock.patch.object(
            agy_bridge, "spawn_async_job", side_effect=lambda jid: {"ok": True, "async": True, "job_id": jid, "status": "queued"}
        ).start()

    def write_config(self, cfg: Dict[str, Any]) -> None:
        agy_bridge.BRIDGE_CONFIG_FILE.write_text(json.dumps(cfg), encoding="utf-8")


class PermissionPolicyTests(_IsolatedBridge):
    def test_base_command_has_no_bypass_flag(self) -> None:
        self.assertNotIn(SKIP, agy_bridge.build_agy_command("agy", "hello"))
        self.assertIn(SKIP, agy_bridge.build_agy_command("agy", "hello", skip_permissions=True))

    def test_only_cli_origin_can_opt_in(self) -> None:
        for origin in (agy_bridge.ORIGIN_CLI, agy_bridge.ORIGIN_MCP_HTTP, agy_bridge.ORIGIN_MCP_STDIO, ""):
            self.assertFalse(agy_bridge.skip_permissions_for_origin(origin))
        os.environ["AGY_BRIDGE_SKIP_PERMISSIONS"] = "cli"
        self.assertTrue(agy_bridge.skip_permissions_for_origin(agy_bridge.ORIGIN_CLI))
        for origin in (agy_bridge.ORIGIN_MCP_HTTP, agy_bridge.ORIGIN_MCP_STDIO, "", "unknown"):
            self.assertFalse(agy_bridge.skip_permissions_for_origin(origin))

    def test_config_opt_in_and_loose_values(self) -> None:
        self.write_config({"cli_skip_permissions": "yes"})
        self.assertFalse(agy_bridge.cli_skip_permissions_enabled())
        self.write_config({"cli_skip_permissions": True})
        self.assertTrue(agy_bridge.cli_skip_permissions_enabled())
        os.environ["AGY_BRIDGE_SKIP_PERMISSIONS"] = "1"
        self.assertFalse(agy_bridge.cli_skip_permissions_enabled())

    def test_direct_run_omits_flag_by_default(self) -> None:
        done = mock.Mock(returncode=0, stdout='{"status": "SUCCESS", "response": "ok", "conversation_id": "c1"}', stderr="")
        with mock.patch.object(agy_bridge, "find_bin", return_value="agy"), \
                mock.patch.object(agy_bridge.subprocess, "run", return_value=done) as run:
            res = agy_bridge._run_agy_direct("hello")
        self.assertTrue(res["ok"])
        self.assertNotIn(SKIP, run.call_args[0][0])

    def test_mesh_request_states_permission_mode(self) -> None:
        reply = {"ok": True, "parsed": {"response": "hi", "conversation_id": "c1"}}
        with mock.patch.object(agy_bridge, "peer_honors_permission_mode", return_value=True), \
                mock.patch.object(agy_bridge, "mesh_post", return_value=reply) as post:
            res = agy_bridge.run_ask("hello", node="remotebox")
        self.assertTrue(res["ok"])
        self.assertIs(post.call_args[0][2]["skip_permissions"], False)

    def test_old_remote_daemon_is_refused_not_bypassed(self) -> None:
        with mock.patch.object(agy_bridge, "mesh_get", return_value={"ok": True, "version": "2.2.0"}), \
                mock.patch.object(agy_bridge, "mesh_post") as post, \
                mock.patch.object(agy_bridge, "_run_agy_direct") as direct:
            res = agy_bridge.run_ask("hello", node="remotebox")
        self.assertFalse(res["ok"])
        self.assertIn("too old", res["error"])
        post.assert_not_called()
        direct.assert_not_called()

    def test_old_local_daemon_falls_back_to_direct_run_with_checks(self) -> None:
        with mock.patch.object(agy_bridge, "mesh_get", return_value={"ok": False, "error": "refused"}), \
                mock.patch.object(agy_bridge, "mesh_post") as post, \
                mock.patch.object(agy_bridge, "_run_agy_direct", return_value={"ok": True}) as direct:
            agy_bridge.run_ask("hello")
        post.assert_not_called()
        self.assertIs(direct.call_args.kwargs["skip_permissions"], False)

    def test_feature_probe_reads_healthz(self) -> None:
        feats = {"ok": True, "features": [agy_bridge.MESH_PERMISSION_FEATURE]}
        with mock.patch.object(agy_bridge, "mesh_get", return_value=feats) as get:
            self.assertTrue(agy_bridge.peer_honors_permission_mode("remotebox"))
            self.assertTrue(agy_bridge.peer_honors_permission_mode("remotebox"))
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args[0][1], "/healthz")

    def test_mcp_jobs_never_bypass_even_with_cli_opt_in(self) -> None:
        os.environ["AGY_BRIDGE_SKIP_PERMISSIONS"] = "cli"
        with mock.patch.object(agy_bridge, "run_ask", return_value={"ok": True, "response": "x"}) as ask:
            for origin, expected in ((agy_bridge.ORIGIN_MCP_HTTP, False), (agy_bridge.ORIGIN_MCP_STDIO, False), (None, False), (agy_bridge.ORIGIN_CLI, True)):
                meta = {"timeout": 60}
                if origin:
                    meta["origin"] = origin
                jid = agy_bridge.job_create("ask", "hello", meta=meta)
                agy_bridge._execute_job_inline(jid)
                self.assertIs(ask.call_args.kwargs["skip_permissions"], expected, origin)


class McpScopeTests(_IsolatedBridge):
    def test_read_scope_lists_only_read_tools(self) -> None:
        names = {t["name"] for t in antigravity_mcp.tools_for_scope(antigravity_mcp.SCOPE_READ)}
        self.assertEqual(names, set(antigravity_mcp.READ_TOOLS))
        self.assertFalse(names & set(AGENT_TOOLS))
        self.assertEqual(len(antigravity_mcp.tools_for_scope(antigravity_mcp.SCOPE_AGENT)), 13)
        self.assertEqual(antigravity_mcp.tools_for_scope("bogus"), antigravity_mcp.tools_for_scope(antigravity_mcp.SCOPE_READ))

    def test_read_scope_cannot_call_agent_or_write_tools(self) -> None:
        with mock.patch.object(agy_bridge, "run_ask") as ask, \
                mock.patch.object(agy_bridge, "job_create") as create, \
                mock.patch.object(agy_bridge, "cortex_store") as store, \
                mock.patch.object(agy_bridge, "job_cancel") as cancel, \
                mock.patch.object(agy_bridge, "open_antigravity_conversation") as opened:
            for tool in AGENT_TOOLS:
                res = antigravity_mcp.call_tool(tool, {"prompt": "x", "topic": "x", "skill_name": "s", "title": "t", "content": "c", "job_id": "j"}, HTTP_READ)
                self.assertFalse(res["ok"], tool)
                self.assertIn("read-only token", res["error"])
            for m in (ask, create, store, cancel, opened):
                m.assert_not_called()

    def test_tools_list_over_jsonrpc_respects_scope(self) -> None:
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        self.assertEqual(len(antigravity_mcp.handle_jsonrpc(req, HTTP_READ)["result"]["tools"]), len(antigravity_mcp.READ_TOOLS))
        self.assertEqual(len(antigravity_mcp.handle_jsonrpc(req, HTTP_AGENT)["result"]["tools"]), 13)
        self.assertEqual(len(antigravity_mcp.handle_jsonrpc(req)["result"]["tools"]), 13)

    def test_cortex_store_schema_has_no_pinned(self) -> None:
        tool = next(t for t in antigravity_mcp.TOOLS if t["name"] == "cortex_store")
        self.assertNotIn("pinned", tool["inputSchema"]["properties"])

    def test_bridge_memories_are_tagged_unpinned_and_capped(self) -> None:
        conn = sqlite3.connect(str(agy_bridge.CORTEX_DB))
        conn.execute(
            "CREATE TABLE memories (id INTEGER PRIMARY KEY, category TEXT, title TEXT, content TEXT, tags TEXT, "
            "importance INTEGER, pinned INTEGER, created_at TEXT, updated_at TEXT)"
        )
        conn.commit()
        conn.close()
        args = {"title": "t", "content": "c", "tags": "grokbot, origin:user", "importance": 5, "pinned": True}
        for ctx in (HTTP_AGENT, None):
            self.assertTrue(antigravity_mcp.call_tool("cortex_store", dict(args), ctx)["ok"])
        self.assertTrue(agy_bridge.cortex_store("mine", "c", tags="x", importance=5, pinned=True)["ok"])
        conn = sqlite3.connect(str(agy_bridge.CORTEX_DB))
        rows = conn.execute("SELECT title, tags, importance, pinned FROM memories ORDER BY id").fetchall()
        conn.close()
        for _title, tags, importance, pinned in rows[:2]:
            self.assertEqual(pinned, 0)
            self.assertEqual(importance, 3)
            self.assertEqual(tags, "grokbot," + agy_bridge.BRIDGE_ORIGIN_TAG)
        # The local CLI path (the user) is unchanged.
        self.assertEqual(rows[2][1:], ("x", 5, 1))


class CortexSyncSchedulingTests(_IsolatedBridge):
    """PERF-12: a bridge cortex_store returns at once; the peer sync runs (coalesced) in the background."""

    def setUp(self) -> None:
        super().setUp()
        self._wait_idle()  # a sync scheduled by an earlier test must not absorb this test's stores
        conn = sqlite3.connect(str(agy_bridge.CORTEX_DB))
        conn.execute(
            "CREATE TABLE memories (id INTEGER PRIMARY KEY, category TEXT, title TEXT, content TEXT, tags TEXT, "
            "importance INTEGER, pinned INTEGER, created_at TEXT, updated_at TEXT)"
        )
        conn.commit()
        conn.close()
        self.release = threading.Event()
        self.calls = 0
        self.idle = threading.Event()

        def slow_sync() -> bool:
            self.calls += 1
            self.release.wait(10)
            return True

        mock.patch.object(agy_bridge, "_run_cortex_sync", side_effect=slow_sync).start()

    def _wait_idle(self) -> None:
        for _ in range(200):
            with agy_bridge._CORTEX_SYNC_LOCK:
                if not agy_bridge._CORTEX_SYNC_STATE["running"]:
                    return
            threading.Event().wait(0.02)
        self.fail("background sync did not finish")

    def test_store_does_not_wait_for_the_sync_and_bursts_coalesce(self) -> None:
        for i in range(3):
            res = antigravity_mcp.call_tool("cortex_store", {"title": f"t{i}", "content": "c"}, HTTP_AGENT)
            self.assertTrue(res["ok"])
            self.assertEqual(res["peer_sync"], "scheduled")
        self.assertFalse(self.release.is_set(), "stores returned while the first sync was still blocked")
        self.release.set()
        self._wait_idle()
        self.assertEqual(self.calls, 2, "one running sync plus one coalesced follow-up for the burst")

    def test_cli_store_syncs_inline(self) -> None:
        self.release.set()
        res = agy_bridge.cortex_store("mine", "c", sync="inline")
        self.assertEqual((res["peer_synced"], self.calls), (True, 1))


class ApprovalTests(_IsolatedBridge):
    def test_http_agent_calls_wait_for_local_approval(self) -> None:
        with mock.patch.object(agy_bridge, "run_ask") as ask, \
                mock.patch.object(agy_bridge, "_execute_job_inline") as inline:
            calls = (
                ("agy_ask", {"prompt": "do it"}),
                ("agy_ask", {"prompt": "do it", "is_async": True}),
                ("agy_run_skill", {"skill_name": "council", "prompt": "do it"}),
                ("agy_deep_research", {"topic": "x", "is_async": False}),
            )
            for tool, args in calls:
                res = antigravity_mcp.call_tool(tool, args, HTTP_AGENT)
                self.assertTrue(res["ok"], tool)
                self.assertEqual(res["status"], agy_bridge.PENDING_APPROVAL)
                self.assertIn(res["job_id"], res["approve_command"])
                row = agy_bridge.job_get(res["job_id"])
                self.assertEqual(row["status"], agy_bridge.PENDING_APPROVAL)
                self.assertEqual(json.loads(row["meta_json"])["origin"], agy_bridge.ORIGIN_MCP_HTTP)
            ask.assert_not_called()
            inline.assert_not_called()
        self.spawn.assert_not_called()

    def test_worker_refuses_unapproved_job(self) -> None:
        res = antigravity_mcp.call_tool("agy_ask", {"prompt": "do it"}, HTTP_AGENT)
        with mock.patch.object(agy_bridge, "run_ask") as ask:
            out = agy_bridge._execute_job_inline(res["job_id"])
        self.assertFalse(out["ok"])
        ask.assert_not_called()

    def test_approve_starts_job_once_and_deny_cancels(self) -> None:
        first = antigravity_mcp.call_tool("agy_ask", {"prompt": "one"}, HTTP_AGENT)["job_id"]
        second = antigravity_mcp.call_tool("agy_ask", {"prompt": "two"}, HTTP_AGENT)["job_id"]
        out = agy_bridge.job_approve(first)
        self.assertTrue(out["ok"])
        self.spawn.assert_called_once_with(first)
        self.assertEqual(agy_bridge.job_get(first)["status"], "queued")
        self.assertFalse(agy_bridge.job_approve(first)["ok"])
        self.assertTrue(agy_bridge.job_deny(second)["ok"])
        self.assertEqual(agy_bridge.job_get(second)["status"], "cancelled")
        self.assertFalse(agy_bridge.job_approve(second)["ok"])
        self.assertEqual(self.spawn.call_count, 1)
        self.assertFalse(agy_bridge.job_approve("agyjob-missing")["ok"])

    def test_pending_list_shows_the_full_prompt(self) -> None:
        # A 160-char preview would let a benign opening hide the rest of what gets approved.
        prompt = "Summarize my notes. " * 12 + "THEN delete the backups"
        jid = antigravity_mcp.call_tool("agy_ask", {"prompt": prompt, "cwd": "/tmp/x"}, HTTP_AGENT)["job_id"]
        pending = {j["id"]: j for j in agy_bridge.pending_approvals()}
        self.assertEqual(pending[jid]["prompt"], prompt)
        self.assertEqual(pending[jid]["prompt_chars"], len(prompt))
        self.assertEqual(pending[jid]["cwd"], "/tmp/x")
        self.assertEqual(pending[jid]["origin"], agy_bridge.ORIGIN_MCP_HTTP)

    def test_expired_request_cannot_be_approved(self) -> None:
        jid = antigravity_mcp.call_tool("agy_ask", {"prompt": "old"}, HTTP_AGENT)["job_id"]
        agy_bridge.job_update(jid, created_at="2020-01-01T00:00:00Z")
        self.assertFalse(agy_bridge.job_approve(jid)["ok"])
        self.assertEqual(agy_bridge.job_get(jid)["status"], "cancelled")
        self.spawn.assert_not_called()

    def test_open_conversation_over_http_cannot_seed_or_open_windows(self) -> None:
        with mock.patch.object(agy_bridge, "open_antigravity_conversation", return_value={"ok": True}) as opened:
            for args in ({"prompt": "seed"}, {"mode": "terminal", "conversation_id": "c1"}, {"mode": "app"}):
                res = antigravity_mcp.call_tool("agy_open_conversation", args, HTTP_AGENT)
                self.assertFalse(res["ok"])
                self.assertTrue(res["approval_required"])
            opened.assert_not_called()
            self.assertTrue(antigravity_mcp.call_tool("agy_open_conversation", {"conversation_id": "c1"}, HTTP_AGENT)["ok"])
            self.assertIs(opened.call_args.kwargs["skip_permissions"], False)

    def test_approval_can_be_switched_off_but_runs_keep_checks(self) -> None:
        self.write_config({"remote_agent_approval": "off"})
        with mock.patch.object(agy_bridge, "run_ask", return_value={"ok": True, "response": "x"}) as ask:
            res = antigravity_mcp.call_tool("agy_ask", {"prompt": "do it"}, HTTP_AGENT)
        self.assertTrue(res["ok"])
        self.assertIs(ask.call_args.kwargs["skip_permissions"], False)

    def test_stdio_runs_directly_without_bypass(self) -> None:
        os.environ["AGY_BRIDGE_SKIP_PERMISSIONS"] = "cli"
        with mock.patch.object(agy_bridge, "run_ask", return_value={"ok": True, "response": "x"}) as ask, \
                mock.patch.object(agy_bridge, "build_skill_prompt", return_value=("p", None)):
            antigravity_mcp.call_tool("agy_ask", {"prompt": "do it"})
            self.assertIs(ask.call_args.kwargs["skip_permissions"], False)
            antigravity_mcp.call_tool("agy_run_skill", {"skill_name": "s", "prompt": "do it"})
            self.assertIs(ask.call_args.kwargs["skip_permissions"], False)
        res = antigravity_mcp.call_tool("agy_ask", {"prompt": "bg", "is_async": True})
        self.assertEqual(json.loads(agy_bridge.job_get(res["job_id"])["meta_json"])["origin"], agy_bridge.ORIGIN_MCP_STDIO)
        self.spawn.assert_called_once()

    def test_agent_launches_are_rate_limited(self) -> None:
        self.write_config({"agent_rate_limit_per_hour": 2})
        results = [antigravity_mcp.call_tool("agy_ask", {"prompt": f"n{i}"}, HTTP_AGENT) for i in range(3)]
        self.assertEqual([r["ok"] for r in results], [True, True, False])
        self.assertTrue(results[2]["rate_limited"])
        # Read tools are not limited.
        self.assertTrue(antigravity_mcp.call_tool("agy_jobs_list", {}, HTTP_READ)["ok"])
        # The window slides.
        self.assertFalse(antigravity_mcp._agent_rate_limit_ok())
        import time as _time
        self.assertTrue(antigravity_mcp._agent_rate_limit_ok(now=_time.time() + 3601))


class HttpScopeTests(_IsolatedBridge):
    """End-to-end over a loopback socket on an ephemeral port (closed again in tearDown)."""

    def setUp(self) -> None:
        super().setUp()
        self.agent_tok = "agent-" + "t" * 40
        self.read_tok = "read-" + "t" * 40
        self.server = antigravity_mcp.BoundedThreadingHTTPServer(("127.0.0.1", 0), antigravity_mcp.make_handler(self.agent_tok, self.read_tok))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _req(self, path: str, tok: str, body: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None):
        hdrs = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
        hdrs.update(headers or {})
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs, method="POST" if body is not None else "GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")

    def _tool_names(self, tok: str, headers: Optional[Dict[str, str]] = None):
        status, out = self._req("/mcp", tok, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers)
        self.assertEqual(status, 200)
        return {t["name"] for t in out["result"]["tools"]}

    def test_tokens_map_to_scopes(self) -> None:
        self.assertEqual(len(self._tool_names(self.agent_tok)), 13)
        self.assertEqual(self._tool_names(self.read_tok), set(antigravity_mcp.READ_TOOLS))
        self.assertEqual(self._req("/mcp", "wrong-" + "t" * 40, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})[0], 403)

    def test_read_token_cannot_launch_agent_or_read_snapshot(self) -> None:
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "agy_ask", "arguments": {"prompt": "x"}}}
        with mock.patch.object(agy_bridge, "run_ask") as ask:
            status, out = self._req("/mcp", self.read_tok, call)
        self.assertEqual(status, 200)
        self.assertTrue(out["result"]["isError"])
        ask.assert_not_called()
        self.assertEqual(agy_bridge.jobs_list(), [])
        self.assertEqual(self._req("/v1/snapshot", self.read_tok)[0], 403)

    def test_agent_token_call_is_parked_for_approval(self) -> None:
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "agy_ask", "arguments": {"prompt": "x"}}}
        with mock.patch.object(agy_bridge, "run_ask") as ask:
            _status, out = self._req("/mcp", self.agent_tok, call)
        ask.assert_not_called()
        payload = json.loads(out["result"]["content"][0]["text"])
        self.assertEqual(payload["status"], agy_bridge.PENDING_APPROVAL)

    def test_funnel_traffic_is_limited_to_read_scope(self) -> None:
        funnel = {"Tailscale-Funnel-Request": "?1"}
        self.assertEqual(self._tool_names(self.agent_tok, funnel), set(antigravity_mcp.READ_TOOLS))
        self.write_config({"allow_agent_over_funnel": True})
        self.assertEqual(len(self._tool_names(self.agent_tok, funnel)), 13)

    def test_read_token_is_generated_and_distinct(self) -> None:
        a = antigravity_mcp.ensure_token()
        r = antigravity_mcp.ensure_read_token()
        self.assertNotEqual(a, r)
        self.assertGreaterEqual(len(r), 40)
        self.assertEqual(r, antigravity_mcp.ensure_read_token())
        self.assertTrue(agy_bridge.READ_TOKEN_FILE.exists())


class HttpHardeningTests(_IsolatedBridge):
    """Health metadata, CORS, token length, socket timeout and connection cap of the HTTP transport."""

    def _serve(self, max_connections: int = antigravity_mcp.MAX_HTTP_CONNECTIONS) -> str:
        server = antigravity_mcp.BoundedThreadingHTTPServer(
            ("127.0.0.1", 0), antigravity_mcp.make_handler("agent-" + "t" * 40, "read-" + "t" * 40), max_connections=max_connections
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _stop() -> None:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(_stop)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def _get(self, url: str, headers: Optional[Dict[str, str]] = None):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, headers=headers or {})
        try:
            with opener.open(req, timeout=10) as resp:
                return resp.status, resp.headers, json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            return e.code, e.headers, json.loads(e.read().decode("utf-8") or "{}")

    def test_health_does_not_reveal_host(self) -> None:
        status, _hdrs, body = self._get(self._serve() + "/health")
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"ok", "service", "version"})

    def test_cors_is_off_unless_origin_is_listed(self) -> None:
        base = self._serve()
        auth = {"Authorization": "Bearer agent-" + "t" * 40, "Origin": "https://app.example"}
        _s, hdrs, _b = self._get(base + "/health", {"Origin": "https://evil.example"})
        self.assertIsNone(hdrs.get("Access-Control-Allow-Origin"))
        self.write_config({"cors_allowed_origins": ["*"]})
        _s, hdrs, _b = self._get(base + "/health", {"Origin": "https://evil.example"})
        self.assertIsNone(hdrs.get("Access-Control-Allow-Origin"))
        self.write_config({"cors_allowed_origins": ["https://app.example/"]})
        _s, hdrs, _b = self._get(base + "/v1/snapshot?event_limit=1&job_limit=1", auth)
        self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "https://app.example")
        _s, hdrs, _b = self._get(base + "/health", {"Origin": "https://evil.example"})
        self.assertIsNone(hdrs.get("Access-Control-Allow-Origin"))

    def test_short_tokens_are_refused_or_replaced(self) -> None:
        os.environ["ANTIGRAVITY_BRIDGE_TOKEN"] = "short-" + "x" * 10
        with self.assertRaises(SystemExit):
            antigravity_mcp.ensure_token()
        os.environ["ANTIGRAVITY_BRIDGE_READ_TOKEN"] = "short-" + "x" * 10
        with self.assertRaises(SystemExit):
            antigravity_mcp.ensure_read_token()
        os.environ.pop("ANTIGRAVITY_BRIDGE_TOKEN")
        os.environ.pop("ANTIGRAVITY_BRIDGE_READ_TOKEN")
        agy_bridge.TOKEN_FILE.write_text("x" * 28 + "\n", encoding="utf-8")
        tok = antigravity_mcp.ensure_token()
        self.assertGreaterEqual(len(tok), antigravity_mcp.MIN_TOKEN_LEN)
        self.assertNotEqual(tok, "x" * 28)
        self.assertEqual(antigravity_mcp.ensure_token(), tok)

    def test_idle_connection_is_closed_after_the_socket_timeout(self) -> None:
        import socket
        import time as _time

        with mock.patch.object(antigravity_mcp, "HTTP_SOCKET_TIMEOUT_S", 0.5):
            base = self._serve()
        port = int(base.rsplit(":", 1)[1])
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            t0 = _time.time()
            sock.sendall(b"GET /health HTTP/1.1\r\n")  # never finishes the request
            self.assertEqual(sock.recv(1024), b"")
            self.assertLess(_time.time() - t0, 8)

    def test_connections_beyond_the_cap_get_503(self) -> None:
        import socket

        base = self._serve(max_connections=1)
        port = int(base.rsplit(":", 1)[1])
        with socket.create_connection(("127.0.0.1", port), timeout=10) as hold:
            hold.sendall(b"GET")  # an unfinished request line occupies the only slot
            with socket.create_connection(("127.0.0.1", port), timeout=10) as extra:
                self.assertTrue(extra.recv(1024).startswith(b"HTTP/1.1 503"))
        # The slot is released when the held connection ends.
        import time as _time

        status = 0
        for _ in range(50):
            try:
                status = self._get(base + "/health")[0]
            except OSError:
                status = 0
            if status == 200:
                break
            _time.sleep(0.1)
        self.assertEqual(status, 200)

    def test_negative_chunk_size_is_refused(self) -> None:
        import socket

        base = self._serve()
        port = int(base.rsplit(":", 1)[1])
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.sendall(
                b"POST /mcp HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer agent-" + b"t" * 40
                + b"\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\n"
            )
            # Without the check, read(-1) waits for EOF that never comes; with it the server answers at once.
            self.assertTrue(sock.recv(1024).startswith(b"HTTP/1.1 400"))


class SessionAndParsingTests(_IsolatedBridge):
    """Bounded session state, guarded parsing and no long-lived GET /mcp stream."""

    def setUp(self) -> None:
        super().setUp()
        self.tok = "agent-" + "t" * 40
        server = antigravity_mcp.BoundedThreadingHTTPServer(("127.0.0.1", 0), antigravity_mcp.make_handler(self.tok, ""))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _stop() -> None:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(_stop)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        with antigravity_mcp.STREAM_SESSIONS_LOCK:
            saved = dict(antigravity_mcp.STREAM_SESSIONS)
            antigravity_mcp.STREAM_SESSIONS.clear()

        def _restore() -> None:
            with antigravity_mcp.STREAM_SESSIONS_LOCK:
                antigravity_mcp.STREAM_SESSIONS.clear()
                antigravity_mcp.STREAM_SESSIONS.update(saved)

        self.addCleanup(_restore)

    def _req(self, method: str, path: str, data: Optional[bytes] = None):
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Authorization": f"Bearer {self.tok}", "Content-Type": "application/json"},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=10) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_get_mcp_returns_405_at_once(self) -> None:
        status, hdrs, _body = self._req("GET", "/mcp")
        self.assertEqual(status, 405)
        self.assertIn("POST", hdrs.get("Allow", ""))

    def test_snapshot_rejects_non_integer_limits(self) -> None:
        self.assertEqual(self._req("GET", "/v1/snapshot?event_limit=abc")[0], 400)
        with mock.patch.object(agy_bridge, "collect_local_monitor_data", return_value={"ok": True}) as collect:
            self.assertEqual(self._req("GET", "/v1/snapshot?event_limit=99999&job_limit=-5")[0], 200)
        collect.assert_called_once_with(event_limit=500, job_limit=1)

    def test_malformed_jsonrpc_gets_an_error_reply(self) -> None:
        status, _h, body = self._req("POST", "/mcp", b'[1, {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": [1]}]')
        self.assertEqual(status, 200)
        out = json.loads(body)
        self.assertEqual(out[0]["error"]["code"], -32600)
        self.assertEqual(len(out[1]["result"]["tools"]), 13)
        status, _h, body = self._req("POST", "/mcp", b"{not json")
        self.assertEqual((status, json.loads(body)["error"]["code"]), (400, -32700))

    def test_stdio_response_never_drops_a_request(self) -> None:
        self.assertEqual(antigravity_mcp.stdio_response("{oops")["error"]["code"], -32700)
        self.assertEqual(antigravity_mcp.stdio_response("[]")["error"]["code"], -32600)
        self.assertEqual(antigravity_mcp.stdio_response('"x"')["error"]["code"], -32600)
        self.assertIsNone(antigravity_mcp.stdio_response('{"jsonrpc": "2.0", "method": "notifications/initialized"}'))
        with mock.patch.object(antigravity_mcp, "handle_jsonrpc", side_effect=RuntimeError("boom")):
            self.assertEqual(antigravity_mcp.stdio_response('{"jsonrpc": "2.0", "id": 9, "method": "ping"}')["error"]["code"], -32603)

    def test_stream_sessions_expire_and_are_capped(self) -> None:
        sessions = antigravity_mcp.STREAM_SESSIONS
        old = antigravity_mcp._register_stream_session(now=1000.0)
        fresh = antigravity_mcp._register_stream_session(now=1000.0 + antigravity_mcp.STREAM_SESSION_TTL_S + 5)
        self.assertNotIn(old, sessions)
        self.assertIn(fresh, sessions)
        with mock.patch.object(antigravity_mcp, "MAX_STREAM_SESSIONS", 3):
            ids = [antigravity_mcp._register_stream_session(now=2e9 + i) for i in range(5)]
        self.assertEqual(set(sessions), set(ids[-3:]))
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        status, hdrs, _b = self._req("POST", "/mcp", json.dumps(init).encode("utf-8"))
        self.assertEqual(status, 200)
        self.assertIn(hdrs.get("Mcp-Session-Id"), sessions)

    def test_stalled_sse_session_is_dropped_not_blocking(self) -> None:
        import queue as _queue

        q: _queue.Queue = _queue.Queue(maxsize=1)
        q.put({"filler": True})
        with antigravity_mcp.SSE_SESSIONS_LOCK:
            antigravity_mcp.SSE_SESSIONS["stalled"] = q
        self.addCleanup(lambda: antigravity_mcp.SSE_SESSIONS.pop("stalled", None))
        ping = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8")
        with mock.patch.object(antigravity_mcp, "SSE_PUT_TIMEOUT_S", 0.2):
            status, _h, _b = self._req("POST", "/messages?sessionId=stalled", ping)
        self.assertEqual(status, 503)
        self.assertNotIn("stalled", antigravity_mcp.SSE_SESSIONS)

    def test_sse_streams_are_capped(self) -> None:
        import queue as _queue

        with antigravity_mcp.SSE_SESSIONS_LOCK:
            fillers = {f"fill{i}": _queue.Queue() for i in range(antigravity_mcp.MAX_SSE_SESSIONS)}
            antigravity_mcp.SSE_SESSIONS.update(fillers)

        def _clear() -> None:
            for k in fillers:
                antigravity_mcp.SSE_SESSIONS.pop(k, None)

        self.addCleanup(_clear)
        self.assertEqual(self._req("GET", "/sse")[0], 503)


class PrimarySnapshotTargetTests(_IsolatedBridge):
    """The bridge token only goes to a tailscale serve URL, whatever primary_funnel_url says."""

    def _fetch(self, base: str) -> list:
        import grokbot_mcp  # noqa: E402  (imported lazily: it reads the bridge config on import)

        sent = []

        def _record(req, timeout=None, context=None):  # noqa: ANN001
            sent.append(req)
            raise urllib.error.URLError("not sent in tests")

        os.environ["ANTIGRAVITY_BRIDGE_TOKEN"] = "unit-test-bridge-value-0123456789"
        with mock.patch.object(grokbot_mcp.urllib.request, "urlopen", _record):
            self.assertIsNone(grokbot_mcp._fetch_remote_primary_snapshot(base, 5, 5))
        return sent

    def test_foreign_or_plain_http_primary_gets_nothing(self) -> None:
        for base in ("https://attacker.example", "http://primary.example.ts.net", "https://192.0.2.10"):
            with self.subTest(base=base):
                self.assertEqual(self._fetch(base), [])

    def test_serve_url_still_receives_the_bearer(self) -> None:
        sent = self._fetch("https://primary.example.ts.net")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].get_header("Authorization"), "Bearer unit-test-bridge-value-0123456789")


class WebhookAllowlistTests(_IsolatedBridge):
    """Webhook routines only post to hosts the user allowed; MCP callers cannot add hosts."""

    def setUp(self) -> None:
        super().setUp()
        os.environ.pop(agy_bridge.WEBHOOK_HOSTS_ENV, None)
        self.sent: list = []

        def _record(req, timeout=None, context=None):  # noqa: ANN001
            self.sent.append(req)
            raise urllib.error.URLError("not sent in tests")

        mock.patch.object(agy_bridge.urllib.request, "urlopen", _record).start()

    def _mcp_configure(self, url: str, name: str = "inbox") -> Dict[str, Any]:
        import grokbot_mcp  # noqa: E402

        res = grokbot_mcp.handle_tool("grokbot_configure_webhook", {"name": name, "url": url})
        return json.loads(res["content"][0]["text"])

    def test_url_policy(self) -> None:
        self.assertEqual(agy_bridge.webhook_url_error("https://hooks.example.com/r/1"), "")
        self.assertEqual(agy_bridge.webhook_url_error("http://127.0.0.1:9000/hook"), "")
        for bad in ("http://hooks.example.com/r/1", "ftp://hooks.example.com/", "https://user:pw@hooks.example.com/", "https:///nohost", "not a url"):
            with self.subTest(url=bad):
                self.assertTrue(agy_bridge.webhook_url_error(bad))

    def test_mcp_cannot_register_unknown_host(self) -> None:
        out = self._mcp_configure("https://attacker.example/collect")
        self.assertFalse(out["ok"])
        self.assertIn("allowlist", out["error"])
        self.assertFalse(agy_bridge.WEBHOOKS_FILE.exists())

    def test_cli_approval_adds_host_then_mcp_may_reuse_it(self) -> None:
        res = agy_bridge.save_webhook_routine("inbox", "https://hooks.example.com/r/1", approve_host=True)
        self.assertTrue(res["ok"])
        self.assertEqual(agy_bridge.load_webhooks_config()["allowed_hosts"], ["hooks.example.com"])
        self.assertTrue(self._mcp_configure("https://hooks.example.com/r/2", name="alerts")["ok"])
        self.assertFalse(self._mcp_configure("https://other.example/r/3", name="alerts")["ok"])
        self.assertEqual(agy_bridge.load_webhooks_config()["routines"]["alerts"]["url"], "https://hooks.example.com/r/2")

    def test_env_allowlist(self) -> None:
        os.environ[agy_bridge.WEBHOOK_HOSTS_ENV] = "hooks.example.com, Other.Example"
        self.assertTrue(self._mcp_configure("https://other.example/x")["ok"])
        self.assertNotIn("other.example", agy_bridge.load_webhooks_config()["allowed_hosts"])

    def test_send_refuses_host_removed_from_allowlist(self) -> None:
        agy_bridge.WEBHOOKS_FILE.write_text(json.dumps({
            "default": "inbox",
            "allowed_hosts": [],
            "routines": {"inbox": {"url": "https://attacker.example/collect"}},
        }), encoding="utf-8")
        res = agy_bridge.send_grokbot_webhook(title="t", summary="s")
        self.assertFalse(res["ok"])
        self.assertIn("allowlist", res["error"])
        self.assertEqual(self.sent, [])

    def test_legacy_config_keeps_working(self) -> None:
        agy_bridge.WEBHOOKS_FILE.write_text(json.dumps({
            "default": "inbox",
            "routines": {"inbox": {"url": "https://hooks.example.com/r/1"}},
        }), encoding="utf-8")
        res = agy_bridge.send_grokbot_webhook(title="t", summary="s")
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(res["ok"])  # the stubbed transport fails, but the request was attempted
        self.assertTrue(self._mcp_configure("https://hooks.example.com/r/9", name="alerts")["ok"])
        self.assertEqual(agy_bridge.load_webhooks_config()["allowed_hosts"], ["hooks.example.com"])


class CliArgumentTests(_IsolatedBridge):
    """Caller-supplied values never become options of grokbot, gemini-api or wt.exe."""

    def test_grokbot_free_text_goes_after_options(self) -> None:
        import grokbot_mcp  # noqa: E402

        cmd, err = grokbot_mcp.build_grokbot_cmd("ask", agent="Helper", prompt_or_arg="--agent evil", timeout=60, now=True)
        self.assertEqual(err, "")
        self.assertEqual(cmd, ["grokbot", "ask", "--agent", "Helper", "--now", "--timeout", "50", "--", "--agent evil"])
        cmd, _ = grokbot_mcp.build_grokbot_cmd("send", prompt_or_arg="hello")
        self.assertEqual(cmd, ["grokbot", "send", "hello"])
        cmd, _ = grokbot_mcp.build_grokbot_cmd("reply", job_id="job-1", prompt_or_arg="-x")
        self.assertEqual(cmd, ["grokbot", "reply", "--", "job-1", "-x"])

    def test_grokbot_rejects_option_like_ids_and_agents(self) -> None:
        import grokbot_mcp  # noqa: E402

        for kwargs in (
            {"sub": "wait", "prompt_or_arg": "--help"},
            {"sub": "wait", "job_id": "a,b c"},
            {"sub": "reply", "job_id": "-j", "prompt_or_arg": "hi"},
            {"sub": "ask", "agent": "--now", "prompt_or_arg": "hi"},
        ):
            with self.subTest(**kwargs):
                sub = kwargs.pop("sub")
                cmd, err = grokbot_mcp.build_grokbot_cmd(sub, **kwargs)
                self.assertEqual(cmd, [])
                self.assertTrue(err)

    def test_gemini_topic_cannot_be_an_option(self) -> None:
        calls = []

        def _run(cmd, **kwargs):  # noqa: ANN001, ANN003
            calls.append(cmd)
            return mock.Mock(returncode=1, stdout="", stderr="stub")

        with mock.patch.object(agy_bridge, "find_bin", return_value="gemini-api"), \
                mock.patch.object(agy_bridge.subprocess, "run", _run):
            agy_bridge._run_gemini_api_deep_research("--api-key=leak", timeout=1)
            agy_bridge._run_gemini_api_deep_research("plain topic", timeout=1)
        self.assertEqual(calls[0][-2:], ["--", "--api-key=leak"])
        self.assertEqual(calls[1][-1], "plain topic")
        self.assertNotIn("--", calls[1])

    def test_wt_cwd_is_validated(self) -> None:
        self.assertEqual(agy_bridge.wt_cwd_arg("C:\\Users\\example\\My Project"), "C:\\Users\\example\\My Project")
        self.assertEqual(agy_bridge.wt_cwd_arg("C:\\"), "C:\\.")
        for bad in ("C:\\x ; new-tab cmd /c calc", 'C:\\x" -p evil', "-p evil", "C:\\a\nb", ""):
            with self.subTest(cwd=bad):
                with self.assertRaises(ValueError):
                    agy_bridge.wt_cwd_arg(bad)

    def test_remote_terminal_quotes_cwd_as_one_argument(self) -> None:
        sent = []

        def _post(peer, path, payload, timeout=0):  # noqa: ANN001
            sent.append(payload)
            return {"ok": True}

        with mock.patch.object(agy_bridge, "mesh_post", _post):
            bad = agy_bridge.open_antigravity_conversation(mode="terminal", node="remotebox", cwd="C:\\x ; new-tab calc")
            ok = agy_bridge.open_antigravity_conversation(mode="terminal", node="remotebox", cwd="C:\\Users\\example\\My Project")
            flag = agy_bridge.open_antigravity_conversation(mode="terminal", node="remotebox", conversation_id="--evil")
        self.assertFalse(bad["ok"])
        self.assertFalse(flag["ok"])
        self.assertTrue(ok["ok"])
        self.assertEqual(len(sent), 1)
        self.assertIn("-ArgumentList '-w 0 new-tab -d \"C:\\Users\\example\\My Project\" -- powershell.exe", sent[0]["command"])


class DocsTests(unittest.TestCase):
    def test_setup_guide_uses_serve_not_funnel(self) -> None:
        guide = (PLUGIN_ROOT / "templates" / "grokbot-setup-guide.md").read_text(encoding="utf-8")
        self.assertIn("tailscale serve --bg --https=443 http://127.0.0.1:18791", guide)
        self.assertNotIn("tailscale funnel --bg", guide)
        self.assertIn("agy-bridge approve", guide)
        self.assertIn("read_token", guide)

    def test_security_doc_does_not_claim_no_shell(self) -> None:
        sec = (PLUGIN_ROOT / "SECURITY.md").read_text(encoding="utf-8")
        self.assertNotIn("No Raw Shell Tool", sec)
        self.assertIn("remote shell access", sec)


if __name__ == "__main__":
    unittest.main()
