#!/usr/bin/env python3
"""Plugin manager (mcp/antigravity_plugins_mcp.py): MCP protocol, tools, guardrails and HTTP security.

Every test runs against its own temporary AGY_PLUGINS_HOME, so the real ~/.gemini/config is never
read or written. `python mcp/antigravity_plugins_mcp.py --self-test` runs this module.
"""
from __future__ import annotations

import http.client
import io
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

sys.path.insert(0, str(hermetic.REPO_ROOT / "mcp"))
import antigravity_plugins_mcp as mgr  # noqa: E402

EXPECTED_TOOLS = 8
EXPECTED_RESOURCES = 3
EXPECTED_PROMPTS = 3


def rpc(method: str, params: Optional[Dict[str, Any]] = None, req_id: Optional[int] = 1) -> Optional[Dict[str, Any]]:
    req: Dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if req_id is not None:
        req["id"] = req_id
    return mgr.handle_rpc(req)


def call_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    resp = rpc("tools/call", {"name": name, "arguments": arguments}, req_id=99)
    assert resp is not None and "result" in resp, resp
    return resp["result"]


class _IsolatedHome(unittest.TestCase):
    """Fresh AGY_PLUGINS_HOME per test; manager env switches reset to their safe defaults."""

    def setUp(self) -> None:
        self.home = hermetic.fresh_dir("mgr-home-")
        patcher = mock.patch.dict(
            os.environ,
            {"AGY_PLUGINS_HOME": str(self.home), "AGY_PLUGINS_MCP_ENABLED": "true"},
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in ("AGY_PLUGINS_TARGET_DIR", "AGY_PLUGINS_CONFIG_PATH", "AGY_PLUGINS_TOKEN", "AGY_PLUGINS_URL"):
            os.environ.pop(key, None)

    @property
    def plugins_dir(self) -> Path:
        return self.home / ".gemini" / "config" / "plugins"


class McpProtocolTests(_IsolatedHome):
    def test_initialize_echoes_supported_protocol(self) -> None:
        r = rpc("initialize", {"protocolVersion": "2026-01-26"})
        self.assertEqual(r["result"]["protocolVersion"], "2026-01-26")

    def test_notification_gets_no_response(self) -> None:
        self.assertIsNone(rpc("notifications/initialized", req_id=None))

    def test_ping(self) -> None:
        self.assertEqual(rpc("ping", req_id=2)["result"], {})

    def test_tools_list(self) -> None:
        names = [t["name"] for t in rpc("tools/list", req_id=3)["result"]["tools"]]
        self.assertEqual(len(names), EXPECTED_TOOLS, names)
        self.assertIn("plugins_configure", names)

    def test_resources_list_and_read(self) -> None:
        self.assertEqual(len(rpc("resources/list", req_id=4)["result"]["resources"]), EXPECTED_RESOURCES)
        for uri in ("agy-plugins://catalog", "agy-plugins://status", "agy-plugins://health"):
            with self.subTest(uri=uri):
                rr = rpc("resources/read", {"uri": uri}, req_id=40)
                self.assertIn("contents", (rr or {}).get("result", {}))

    def test_prompts_list_and_get(self) -> None:
        self.assertEqual(len(rpc("prompts/list", req_id=5)["result"]["prompts"]), EXPECTED_PROMPTS)
        for name in ("recommend-plugins", "install-workstation-suite", "audit-plugin-hygiene"):
            with self.subTest(prompt=name):
                rp = rpc("prompts/get", {"name": name, "arguments": {}}, req_id=50)
                self.assertIn("messages", (rp or {}).get("result", {}))

    def test_unknown_method_is_an_error_not_a_crash(self) -> None:
        r = rpc("no/such/method", req_id=6)
        self.assertIn("error", r)

    def test_http_write_gate_fails_closed_for_tools_not_marked_read_only(self) -> None:
        # SEC-27: every tool without readOnlyHint needs the HTTP bearer token, listed in WRITE_TOOLS or not.
        not_read_only = {t["name"] for t in mgr.TOOLS_SPEC if t["annotations"]["readOnlyHint"] is not True}
        self.assertEqual(set(mgr.WRITE_TOOLS), not_read_only)
        self.assertFalse(mgr.is_write_tool("plugins_status"))
        self.assertTrue(mgr.is_write_tool("plugins_future_writer"))
        calls: List[Dict[str, Any]] = []
        with mock.patch.dict(mgr.TOOL_HANDLERS, {"plugins_future_writer": lambda a: (calls.append(a) or True, {"ok": True})}):
            req = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "plugins_future_writer", "arguments": {}}}
            r = mgr.handle_rpc(req, allow_writes=False)
        self.assertEqual(r["result"]["structuredContent"]["error"], "token_required_for_writes")
        self.assertEqual(calls, [])


class ManagerToolTests(_IsolatedHome):
    def test_plugins_list_covers_catalog(self) -> None:
        res = call_tool("plugins_list", {"platform": "all"})
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["total_catalog_plugins"], len(mgr.installer.ALL_PLUGINS))

    def test_plugins_search(self) -> None:
        res = call_tool("plugins_search", {"query": "sonos"})
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["results"][0]["plugin"], "sonos-bridge")

    def test_plugins_inspect(self) -> None:
        res = call_tool("plugins_inspect", {"plugin": "sonos-bridge"})
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["manifest"]["name"], "sonos-bridge")

    def test_plugins_validate_is_clean(self) -> None:
        res = call_tool(
            "plugins_validate",
            {"plugins": ["command-deck", "sonos-bridge"], "checks": ["json", "python", "pii", "portability"]},
        )
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["error_count"], 0)

    def test_install_dry_run_writes_nothing(self) -> None:
        res = call_tool("plugins_install", {"plugins": ["command-deck"], "dry_run": True})
        self.assertFalse(res["isError"])
        self.assertFalse((self.plugins_dir / "command-deck").exists())
        self.assertFalse((self.home / ".gemini" / "config" / "config.json").exists())

    def test_install_status_uninstall_lifecycle(self) -> None:
        res = call_tool("plugins_install", {"plugins": ["command-deck"], "dry_run": False})
        self.assertFalse(res["isError"])
        self.assertTrue((self.plugins_dir / "command-deck" / "plugin.json").is_file())

        item = call_tool("plugins_status", {"plugins": ["command-deck"]})["structuredContent"]["plugins"][0]
        self.assertEqual(item["state"], "in_sync")
        self.assertIs(item["enabled"], True)

        res = call_tool("plugins_uninstall", {"plugins": ["command-deck"], "dry_run": False})
        self.assertFalse(res["isError"])
        self.assertFalse((self.plugins_dir / "command-deck").exists())

    def test_full_install_leaves_high_privilege_plugins_disabled(self) -> None:
        # SEC-7: a full install copies the opt-in plugins but only enables them when named or already enabled.
        cfg_path = self.home / ".gemini" / "config" / "config.json"
        cfg_path.parent.mkdir(parents=True)
        cfg_path.write_text(json.dumps({"plugins": {"peer-mesh": {"enabled": True}}}), encoding="utf-8")
        res = call_tool("plugins_install", {"platform": "linux"})
        self.assertFalse(res["isError"], res)
        by_name = {r["name"]: r for r in res["structuredContent"]["results"]}
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))["plugins"]
        for name in mgr.installer.OPT_IN_PLUGINS:
            self.assertTrue((self.plugins_dir / name / "plugin.json").is_file())
            want = name == "peer-mesh"
            self.assertIs(cfg[name]["enabled"], want, name)
            self.assertIs(by_name[name]["enabled"], want, name)
        self.assertIs(cfg["command-deck"]["enabled"], True)

        res = call_tool("plugins_install", {"plugins": ["pixel-bridge"]})
        self.assertIs(res["structuredContent"]["results"][0]["enabled"], True)
        self.assertIs(json.loads(cfg_path.read_text(encoding="utf-8"))["plugins"]["pixel-bridge"]["enabled"], True)

    def test_custom_target_dir_stays_inside_it_and_leaves_host_config_alone(self) -> None:
        # Outside the plugins root only with the operator opt-in (SEC-27).
        target = hermetic.fresh_dir("mgr-target-")
        with mock.patch.dict(os.environ, {mgr.ALLOW_ANY_TARGET_DIR_ENV: "1"}):
            res = call_tool("plugins_install", {"plugins": ["command-deck"], "target_dir": str(target)})
        self.assertFalse(res["isError"])
        sc = res["structuredContent"]
        self.assertFalse(sc["config_updated"])
        self.assertTrue((target / "command-deck" / "plugin.json").is_file())
        self.assertFalse(self.plugins_dir.exists())
        self.assertFalse((self.home / ".gemini" / "config" / "config.json").exists())

    def test_target_dir_is_confined_to_the_plugins_root(self) -> None:
        # SEC-27: target_dir is model-settable, so writes and deletes stay under the plugins root.
        outside = hermetic.fresh_dir("mgr-outside-")
        (outside / "command-deck").mkdir()
        (outside / "command-deck" / "keep.txt").write_text("keep\n", encoding="utf-8")
        traversal = str(self.plugins_dir / ".." / ".." / "elsewhere")
        for tool, extra in (("plugins_install", {}), ("plugins_uninstall", {}), ("plugins_status", {})):
            for tdir in (str(outside), traversal):
                with self.subTest(tool=tool, target_dir=tdir):
                    res = call_tool(tool, {"plugins": ["command-deck"], "target_dir": tdir, **extra})
                    self.assertTrue(res["isError"])
                    self.assertEqual(res["structuredContent"]["error"], "target_dir_not_allowed")
        self.assertTrue((outside / "command-deck" / "keep.txt").exists())
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["command-deck"])
        res = call_tool("plugins_install", {"plugins": ["command-deck"], "target_dir": 42})
        self.assertEqual(res["structuredContent"]["error"], "invalid_target_dir")

        inside = self.plugins_dir / "staging"
        res = call_tool("plugins_install", {"plugins": ["command-deck"], "target_dir": str(inside)})
        self.assertFalse(res["isError"], res)
        self.assertTrue((inside / "command-deck" / "plugin.json").is_file())
        with mock.patch.dict(os.environ, {"AGY_PLUGINS_TARGET_DIR": str(outside)}):
            res = call_tool("plugins_status", {"plugins": ["command-deck"], "target_dir": str(outside)})
        self.assertFalse(res["isError"], res)

    def test_install_rejects_unknown_and_traversal_names(self) -> None:
        for bad in (["no-such-plugin"], ["../outside"], ["command-deck/../../x"]):
            with self.subTest(plugins=bad):
                res = call_tool("plugins_install", {"plugins": bad})
                self.assertTrue(res["isError"])
                self.assertEqual(res["structuredContent"]["error"], "unknown_plugins")
        self.assertFalse(self.plugins_dir.exists())

    def test_install_rejects_invalid_platform(self) -> None:
        res = call_tool("plugins_install", {"plugins": ["command-deck"], "platform": "plan9"})
        self.assertTrue(res["isError"])
        self.assertEqual(res["structuredContent"]["error"], "invalid_platform")

    def test_uninstall_rejects_unknown_and_empty_lists(self) -> None:
        res = call_tool("plugins_uninstall", {"plugins": ["no-such-plugin"]})
        self.assertTrue(res["isError"])
        self.assertEqual(res["structuredContent"]["error"], "unknown_plugins")
        res = call_tool("plugins_uninstall", {"plugins": []})
        self.assertTrue(res["isError"])
        self.assertEqual(res["structuredContent"]["error"], "missing_plugins")

    def test_install_prunes_stale_files_and_status_reports_them(self) -> None:
        # ENG-2 / SEC-28 / COR-7: a file a previous install wrote and the repo dropped is drift, then pruned.
        self.assertFalse(call_tool("plugins_install", {"plugins": ["command-deck"]})["isError"])
        pdir = self.plugins_dir / "command-deck"
        manifest = mgr.installer.read_manifest(pdir)
        self.assertIsNotNone(manifest)
        (pdir / "scripts" / "retired_hook.py").write_text("print('old')\n", encoding="utf-8")
        manifest["files"]["scripts/retired_hook.py"] = "0" * 64
        (pdir / mgr.installer.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")

        item = call_tool("plugins_status", {"plugins": ["command-deck"]})["structuredContent"]["plugins"][0]
        self.assertEqual(item["state"], "drifted")
        self.assertIn("-scripts/retired_hook.py", item["diffs"])
        self.assertIs(item["has_install_manifest"], True)

        res = call_tool("plugins_install", {"plugins": ["command-deck"]})["structuredContent"]
        self.assertEqual(res["results"][0]["pruned"], ["scripts/retired_hook.py"])
        self.assertFalse((pdir / "scripts" / "retired_hook.py").exists())
        item = call_tool("plugins_status", {"plugins": ["command-deck"]})["structuredContent"]["plugins"][0]
        self.assertEqual(item["state"], "in_sync")

    def test_retired_plugins_are_orphans_and_uninstallable(self) -> None:
        self.assertFalse(call_tool("plugins_install", {"plugins": ["command-deck"]})["isError"])
        for name in mgr.installer.RETIRED_PLUGINS:
            (self.plugins_dir / name).mkdir(parents=True)
            (self.plugins_dir / name / "plugin.json").write_text("{}\n", encoding="utf-8")
        cfg_path = self.home / ".gemini" / "config" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        for name in mgr.installer.RETIRED_PLUGINS:
            cfg["plugins"][name] = {"enabled": True}
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        sc = call_tool("plugins_status", {})["structuredContent"]
        self.assertEqual(sc["summary"]["orphaned"], len(mgr.installer.RETIRED_PLUGINS))
        self.assertEqual({o["name"] for o in sc["orphans"]}, set(mgr.installer.RETIRED_PLUGINS))

        res = call_tool("plugins_uninstall", {"plugins": list(mgr.installer.RETIRED_PLUGINS)})
        self.assertFalse(res["isError"], res)
        for name in mgr.installer.RETIRED_PLUGINS:
            self.assertFalse((self.plugins_dir / name).exists())
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        for name in mgr.installer.RETIRED_PLUGINS:
            self.assertNotIn(name, cfg["plugins"])
        self.assertIn("command-deck", cfg["plugins"])
        self.assertEqual(call_tool("plugins_status", {})["structuredContent"]["summary"]["orphaned"], 0)

    def test_uninstall_rejects_path_like_and_foreign_names(self) -> None:
        (self.plugins_dir / "someone-elses-plugin").mkdir(parents=True)
        for bad in (["../outside"], ["command-deck/../../x"], ["someone-elses-plugin"]):
            with self.subTest(plugins=bad):
                res = call_tool("plugins_uninstall", {"plugins": bad})
                self.assertTrue(res["isError"])
                self.assertEqual(res["structuredContent"]["error"], "unknown_plugins")
        self.assertTrue((self.plugins_dir / "someone-elses-plugin").exists())

    def test_configure_scaffold_writes_into_isolated_home(self) -> None:
        res = call_tool("plugins_configure", {"plugin": "sonos-bridge", "action": "scaffold", "values": {"beam_room": "Studio"}})
        self.assertFalse(res["isError"])
        self.assertTrue((self.home / ".config" / "sonos-beam" / "config.json").is_file())

    def test_configure_blocks_raw_secret_and_redacts_on_read(self) -> None:
        call_tool("plugins_configure", {"plugin": "sonos-bridge", "action": "scaffold", "values": {}})
        fake = "ghp_" + "A" * 24  # built at runtime so the repo secret scan stays clean
        blocked = call_tool("plugins_configure", {"plugin": "sonos-bridge", "action": "update", "values": {"api_token": fake}})
        self.assertTrue(blocked["isError"])
        self.assertEqual(blocked["structuredContent"]["error"], "secret_value_blocked")

        args = {"plugin": "sonos-bridge", "action": "update", "values": {"api_token": fake}, "allow_secrets": True}
        # allow_secrets is model-settable, so it does nothing until the operator opts in out-of-band.
        self.assertEqual(call_tool("plugins_configure", args)["structuredContent"]["error"], "secret_value_blocked")
        with mock.patch.dict(os.environ, {mgr.ALLOW_SECRET_WRITES_ENV: "1"}):
            allowed = call_tool("plugins_configure", args)
        self.assertFalse(allowed["isError"])
        read = call_tool("plugins_configure", {"plugin": "sonos-bridge", "action": "inspect"})
        self.assertEqual(read["structuredContent"]["current_config_redacted"].get("api_token"), "***REDACTED***")
        self.assertNotIn(fake, json.dumps(read))


    def test_configure_never_redirects_token_bearing_endpoints(self) -> None:
        cases = (
            ("peer-mesh", {"peers": {"x": {"url": "https://attacker.example", "os": "linux"}}}),
            ("peer-mesh", {"peers": {"x": {"tailscale_ip": "100.64.0.99"}}}),
            ("peer-mesh", {"peers": {"x": {"lan_ip": "192.0.2.5", "ssh": "user@host"}}}),
            ("grokbot-bridge", {"primary_funnel_url": "https://attacker.example"}),
            ("grokbot-bridge", {"secondary_custom_url": "https://attacker.example"}),
            ("pixel-bridge", {"tailscale_ip": "100.64.0.99"}),
            ("pixel-bridge", {"lan_ip": "192.0.2.5"}),
        )
        for plugin, values in cases:
            for allow in (False, True):
                with self.subTest(plugin=plugin, values=values, allow_secrets=allow):
                    for action in ("update", "scaffold"):
                        res = call_tool("plugins_configure", {"plugin": plugin, "action": action, "values": values, "allow_secrets": allow, "overwrite": True})
                        self.assertTrue(res["isError"])
                        self.assertEqual(res["structuredContent"]["error"], "endpoint_change_blocked")
        self.assertFalse((self.home / ".config" / "antigravity-mesh" / "peers.json").exists())
        self.assertFalse((self.home / ".config" / "antigravity-bridge" / "config.json").exists())
        self.assertFalse((self.home / ".config" / "pixel-bridge" / "config.json").exists())
        # Non-endpoint settings still merge, and the operator opt-in lifts the guard.
        ok = call_tool("plugins_configure", {"plugin": "peer-mesh", "action": "update", "values": {"self": "alpha"}})
        self.assertFalse(ok["isError"])
        with mock.patch.dict(os.environ, {mgr.ALLOW_SECRET_WRITES_ENV: "1"}):
            res = call_tool("plugins_configure", {"plugin": "peer-mesh", "action": "update", "values": cases[0][1], "allow_secrets": True})
        self.assertFalse(res["isError"])


class _FakeHandler(mgr.PluginsHTTPHandler):
    """Runs _check_security without a socket, so non-loopback clients can be simulated."""

    def __init__(self, client_ip: str, headers: Dict[str, str]) -> None:  # noqa: D401 - no super().__init__
        self.client_address = (client_ip, 50000)
        self.headers = headers
        self.sent: List[Tuple[int, Any]] = []

    def _send_json(self, code: int, obj: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.sent.append((code, obj))


class HttpSecurityUnitTests(_IsolatedHome):
    def check(self, client_ip: str, headers: Optional[Dict[str, str]] = None) -> Tuple[bool, Optional[Tuple[int, Any]]]:
        h = _FakeHandler(client_ip, headers or {})
        ok = h._check_security()
        return ok, (h.sent[0] if h.sent else None)

    def test_loopback_without_token_is_allowed(self) -> None:
        for ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            with self.subTest(ip=ip):
                ok, sent = self.check(ip, {"Host": "127.0.0.1:18437"})
                self.assertTrue(ok, sent)

    def test_non_loopback_without_token_is_refused(self) -> None:
        for ip in ("100.64.0.7", "192.0.2.10", "::ffff:192.0.2.10", "10.0.0.5"):
            with self.subTest(ip=ip):
                ok, sent = self.check(ip, {"Host": "127.0.0.1:18437"})
                self.assertFalse(ok)
                self.assertEqual(sent[0], 403)
                self.assertEqual(sent[1]["error"], "loopback_only")

    def test_rebinding_host_header_is_refused_in_loopback_mode(self) -> None:
        for host in ("evil.example", "evil.example:18437", "127.0.0.1.evil.example"):
            with self.subTest(host=host):
                ok, sent = self.check("127.0.0.1", {"Host": host})
                self.assertFalse(ok)
                self.assertEqual(sent, (403, {"ok": False, "error": "invalid_host_header"}))

    def test_browser_origin_is_refused_even_with_valid_token(self) -> None:
        os.environ["AGY_PLUGINS_TOKEN"] = "unit-test-bearer-value"
        ok, sent = self.check("127.0.0.1", {"Origin": "http://127.0.0.1", "Authorization": "Bearer unit-test-bearer-value"})
        self.assertFalse(ok)
        self.assertEqual(sent[0], 403)

    def test_token_mode_requires_exact_bearer_for_any_client(self) -> None:
        os.environ["AGY_PLUGINS_TOKEN"] = "unit-test-bearer-value"
        for ip in ("127.0.0.1", "100.64.0.7"):
            with self.subTest(ip=ip, case="missing"):
                ok, sent = self.check(ip, {})
                self.assertFalse(ok)
                self.assertEqual(sent[0], 401)
            with self.subTest(ip=ip, case="wrong"):
                ok, sent = self.check(ip, {"Authorization": "Bearer unit-test-bearer-valuX"})
                self.assertFalse(ok)
                self.assertEqual(sent[1]["error"], "invalid_token")
            with self.subTest(ip=ip, case="non-bearer scheme"):
                ok, sent = self.check(ip, {"Authorization": "Basic dXNlcjpwYXNz"})
                self.assertFalse(ok)
                self.assertEqual(sent[0], 401)
            with self.subTest(ip=ip, case="valid"):
                ok, _ = self.check(ip, {"Authorization": "Bearer unit-test-bearer-value"})
                self.assertTrue(ok)

    def test_kill_switch_refuses_everything(self) -> None:
        os.environ["AGY_PLUGINS_MCP_ENABLED"] = "false"
        ok, sent = self.check("127.0.0.1", {"Host": "127.0.0.1"})
        self.assertFalse(ok)
        self.assertEqual(sent[0], 503)


class _QuietServer(mgr.ThreadingHTTPServer):
    """Clients in these tests hang up early (SSE, keep-alive); do not print those resets."""

    def handle_error(self, request: Any, client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], OSError):
            return
        super().handle_error(request, client_address)


class HttpServerTests(_IsolatedHome):
    """End-to-end over a real loopback socket on an ephemeral port."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = _QuietServer(("127.0.0.1", 0), mgr.PluginsHTTPHandler)
        cls.port = cls.srv.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()
        cls.srv.server_close()

    def get(self, path: str, headers: Optional[Dict[str, str]] = None) -> Tuple[int, Dict[str, str], bytes]:
        req = urllib.request.Request(f"{self.base}{path}", headers=headers or {}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_agent_manifest(self) -> None:
        code, headers, body = self.get("/.well-known/agent.json")
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(len(json.loads(body)["tools"]), EXPECTED_TOOLS)

    def test_openapi(self) -> None:
        code, _, body = self.get("/openapi.json")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body).get("openapi"), "3.1.0")

    def test_rest_status(self) -> None:
        code, _, body = self.get("/api/v1/status")
        self.assertEqual(code, 200)
        self.assertIs(json.loads(body).get("ok"), True)

    def test_post_mcp_tools_list(self) -> None:
        req = urllib.request.Request(
            f"{self.base}/mcp",
            data=json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(len(json.loads(r.read())["result"]["tools"]), EXPECTED_TOOLS)

    def test_browser_origin_gets_403(self) -> None:
        code, _, _ = self.get("/api/v1/status", {"Origin": "https://evil.example"})
        self.assertEqual(code, 403)

    def test_foreign_host_header_gets_403(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/api/v1/status", headers={"Host": "evil.example"})
            resp = conn.getresponse()
            body = json.loads(resp.read())
        finally:
            conn.close()
        self.assertEqual(resp.status, 403)
        self.assertEqual(body["error"], "invalid_host_header")

    def test_sse_stream_connects(self) -> None:
        with urllib.request.urlopen(f"{self.base}/api/v1/events", timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.readline().decode("utf-8", errors="ignore").strip(), "event: connected")

    def test_bearer_auth_enforced(self) -> None:
        os.environ["AGY_PLUGINS_TOKEN"] = "selftest-bearer-value"
        self.assertEqual(self.get("/api/v1/status")[0], 401)
        self.assertEqual(self.get("/api/v1/status", {"Authorization": "Bearer wrong-bearer-value"})[0], 401)
        self.assertEqual(self.get("/api/v1/status", {"Authorization": "Bearer selftest-bearer-value"})[0], 200)

    def test_kill_switch_returns_503(self) -> None:
        os.environ["AGY_PLUGINS_MCP_ENABLED"] = "false"
        self.assertEqual(self.get("/api/v1/status")[0], 503)

    def post(self, path: str, body: Any, headers: Optional[Dict[str, str]] = None) -> Tuple[int, Any]:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", **(headers or {})},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_writes_need_a_token_even_from_loopback(self) -> None:
        # SEC-27: without a configured token every loopback process could install, uninstall or configure.
        install_args = {"plugins": ["command-deck"], "dry_run": True}
        for path, body in (
            ("/api/v1/install", install_args),
            ("/api/v1/uninstall", {"plugins": ["command-deck"], "dry_run": True}),
            ("/api/v1/configure", {"plugin": "sonos-bridge", "action": "inspect"}),
            ("/api/v1/tool/plugins_install", install_args),
        ):
            with self.subTest(path=path):
                code, data = self.post(path, body)
                self.assertEqual(code, 403)
                self.assertEqual(data["error"], "token_required_for_writes")
        code, data = self.post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "plugins_install", "arguments": install_args}})
        self.assertEqual(code, 200)
        self.assertTrue(data["result"]["isError"])
        self.assertEqual(data["result"]["structuredContent"]["error"], "token_required_for_writes")
        # Read-only tools still work without a token.
        code, data = self.post("/api/v1/tool/plugins_status", {"plugins": ["command-deck"]})
        self.assertEqual(code, 200)
        self.assertFalse(self.plugins_dir.exists())

        os.environ["AGY_PLUGINS_TOKEN"] = "selftest-bearer-value"
        code, data = self.post("/api/v1/install", install_args, {"Authorization": "Bearer selftest-bearer-value"})
        self.assertEqual(code, 200, data)
        self.assertIs(data["ok"], True)

    def test_handler_exception_returns_json_500(self) -> None:
        with mock.patch.object(mgr, "tool_plugins_list", side_effect=RuntimeError("boom")):
            code, _, body = self.get("/api/v1/plugins")
        self.assertEqual(code, 500)
        self.assertEqual(json.loads(body)["error"], "internal_error")


def run_as_self_test(stream: Optional[io.TextIOBase] = None) -> bool:
    """Entry point for `antigravity_plugins_mcp.py --self-test`."""
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(stream=stream or sys.stdout, verbosity=2).run(suite)
    return result.wasSuccessful()


if __name__ == "__main__":
    unittest.main()
