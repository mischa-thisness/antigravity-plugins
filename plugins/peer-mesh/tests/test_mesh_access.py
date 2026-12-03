#!/usr/bin/env python3
"""Per-caller mesh credentials (access.json): scopes, source binding, file roots and the CLI helpers.

Runs the daemon handler in-process on an ephemeral loopback port with HOME in a temp dir. State-changing
handlers are mocks unless a test swaps the real one back in, and every test removes the access.json and
client key files it created so the other daemon test modules see the default (legacy token only) setup.
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Dict, Optional, Tuple
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="peer-mesh-access-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ.pop("PEER_MESH_TOKEN", None)

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import peer_daemon  # noqa: E402

LEGACY_VALUE = "unit-test-shared-mesh-value-0123456789"
MONITOR_KEY = "unit-test-monitor-client-key-0123456789"
SYNC_KEY = "unit-test-sync-client-key-abcdefghijkl"
AGENT_KEY = "unit-test-agent-client-key-mnopqrstuvwx"
FULL_KEY = "unit-test-full-client-key-yz0123456789ab"

MOCKED = (
    "handle_agy",
    "handle_exec",
    "handle_file_read",
    "handle_file_write",
    "handle_plugin_enable",
    "handle_inbox_post",
    "handle_inbox_list",
    "handle_cancel_job",
    "handle_status",
    "handle_activity",
    "handle_cloud_hub_telemetry",
    "_list_plugins",
    "_save_settings",
)


def fp(value: str) -> str:
    return peer_daemon._key_fingerprint(value)


class _QuietServer(peer_daemon.ReusableThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:  # noqa: ANN001
        pass


class MeshAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        peer_daemon._init_db()
        cls.srv = _QuietServer(("127.0.0.1", 0), peer_daemon.PeerMeshHandler)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self) -> None:
        env = mock.patch.dict(os.environ, {"PEER_MESH_TOKEN": LEGACY_VALUE})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(self._remove_state)
        mock.patch.object(peer_daemon, "_maybe_notify_hud", lambda ev: None).start()
        mock.patch.object(peer_daemon, "_log_rich", lambda line: None).start()
        mock.patch.object(peer_daemon, "AUTH_FAIL_LIMIT", 100000).start()
        peer_daemon._AUTH_FAILURES.clear()
        self.addCleanup(peer_daemon._AUTH_FAILURES.clear)
        self.mocks: Dict[str, mock.Mock] = {}
        for name in MOCKED:
            self.mocks[name] = mock.patch.object(peer_daemon, name, mock.Mock(return_value={"ok": True, "mocked": name})).start()

    @staticmethod
    def _remove_state() -> None:
        for p in (peer_daemon.ACCESS_FILE, peer_daemon.CLIENT_KEY_FILE, peer_daemon.CLIENT_KEY_PENDING_FILE):
            if p.exists():
                p.unlink()
        peer_daemon._ACCESS_CACHE.update({"stamp": None, "data": None})

    def write_access(self, data: dict) -> None:
        peer_daemon.ACCESS_FILE.parent.mkdir(parents=True, exist_ok=True)
        peer_daemon.ACCESS_FILE.write_text(json.dumps(data), encoding="utf-8")
        peer_daemon._ACCESS_CACHE.update({"stamp": None, "data": None})

    def standard_access(self, **legacy) -> None:
        self.write_access({
            "version": 1,
            "legacy_token": legacy or {"enabled": True, "scopes": ["*"]},
            "clients": {
                "dashboard": {"key_sha256": fp(MONITOR_KEY), "scopes": ["monitor"]},
                "laptop": {"key_sha256": [fp(SYNC_KEY)], "scopes": ["sync"]},
                "grokbot": {"key_sha256": [fp(AGENT_KEY)], "scopes": ["agent"]},
                "workstation": {"key_sha256": [fp(FULL_KEY)], "scopes": ["full"]},
            },
        })

    def request(self, method: str, path: str, key: Optional[str], body: Optional[dict] = None, headers: Optional[dict] = None) -> Tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = {"Content-Type": "application/json"}
        if key is not None:
            hdrs["Authorization"] = "Bearer " + key
        hdrs.update(headers or {})
        data = json.dumps(body or {}).encode("utf-8") if method == "POST" else None
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
        finally:
            conn.close()

    # -- legacy compatibility --------------------------------------------------------------

    def test_without_access_file_the_shared_token_keeps_full_access(self) -> None:
        self.assertFalse(peer_daemon.ACCESS_FILE.exists())
        self.assertEqual(self.request("POST", "/v1/exec", LEGACY_VALUE, {"command": "echo hi"})[0], 200)
        self.assertEqual(self.request("POST", "/v1/plugins/enable", LEGACY_VALUE, {"name": "x"})[0], 200)
        self.assertEqual(self.request("POST", "/v1/agy", LEGACY_VALUE, {"prompt": "hi"})[0], 200)

    def test_legacy_token_can_be_narrowed_or_disabled(self) -> None:
        self.standard_access(enabled=True, scopes=["monitor"])
        self.assertEqual(self.request("GET", "/v1/status", LEGACY_VALUE)[0], 200)
        self.assertEqual(self.request("POST", "/v1/exec", LEGACY_VALUE, {"command": "echo hi"})[0], 403)
        self.standard_access(enabled=False)
        self.assertEqual(self.request("GET", "/v1/status", LEGACY_VALUE)[0], 403)
        self.assertEqual(self.request("GET", "/v1/status", MONITOR_KEY)[0], 200)
        self.mocks["handle_exec"].assert_not_called()

    def test_client_keys_work_without_any_shared_token(self) -> None:
        os.environ.pop("PEER_MESH_TOKEN", None)
        self.standard_access(enabled=False)
        self.assertEqual(self.request("POST", "/v1/exec", SYNC_KEY, {"command": "echo hi"})[0], 200)

    def test_nothing_enabled_answers_503(self) -> None:
        os.environ.pop("PEER_MESH_TOKEN", None)
        self.write_access({"legacy_token": {"enabled": False}, "clients": {"old": {"key_sha256": fp(SYNC_KEY), "scopes": ["full"], "disabled": True}}})
        self.assertEqual(self.request("GET", "/v1/status", SYNC_KEY)[0], 503)
        with self.assertRaises(RuntimeError):
            peer_daemon._authenticate("")

    def test_invalid_access_file_fails_closed(self) -> None:
        for content in ("{not json", json.dumps({"clients": {"a": {"key_sha256": "abc", "scopes": ["read"]}}}),
                        json.dumps({"clients": {"a": {"key_sha256": fp(SYNC_KEY), "scopes": ["root"]}}})):
            with self.subTest(content=content[:30]):
                peer_daemon.ACCESS_FILE.parent.mkdir(parents=True, exist_ok=True)
                peer_daemon.ACCESS_FILE.write_text(content, encoding="utf-8")
                peer_daemon._ACCESS_CACHE.update({"stamp": None, "data": None})
                self.assertEqual(self.request("GET", "/v1/status", LEGACY_VALUE)[0], 503)
                self.assertEqual(self.request("POST", "/v1/exec", SYNC_KEY, {"command": "echo hi"})[0], 503)
        self.mocks["handle_exec"].assert_not_called()

    # -- scopes ------------------------------------------------------------------------------

    def test_monitor_key_is_read_only(self) -> None:
        self.standard_access()
        for path in ("/v1/status", "/v1/plugins", "/v1/activity", "/v1/inbox/list", "/v1/settings", "/v1/telemetry/cloud-hub"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path, MONITOR_KEY)[0], 200)
        for path in ("/v1/exec", "/v1/agy", "/v1/file/read", "/v1/file/write", "/v1/plugins/enable", "/v1/inbox/post", "/v1/activity/cancel", "/v1/settings"):
            with self.subTest(path=path):
                code, body = self.request("POST", path, MONITOR_KEY, {"command": "echo hi", "prompt": "hi", "path": "x", "name": "x"})
                self.assertEqual(code, 403)
                self.assertIn("scope", body["error"])
        for name in ("handle_exec", "handle_agy", "handle_file_read", "handle_file_write", "handle_plugin_enable", "handle_inbox_post", "handle_cancel_job", "_save_settings"):
            self.mocks[name].assert_not_called()

    def test_sync_key_cannot_enable_plugins_or_launch_agents(self) -> None:
        self.standard_access()
        self.assertEqual(self.request("POST", "/v1/exec", SYNC_KEY, {"command": "echo hi"})[0], 200)
        self.assertEqual(self.request("POST", "/v1/file/write", SYNC_KEY, {"path": "x", "content": "y"})[0], 200)
        self.assertEqual(self.request("POST", "/v1/inbox/post", SYNC_KEY, {"title": "t"})[0], 200)
        self.assertEqual(self.request("POST", "/v1/plugins/enable", SYNC_KEY, {"name": "x"})[0], 403)
        self.assertEqual(self.request("POST", "/v1/agy", SYNC_KEY, {"prompt": "hi", "skip_permissions": False})[0], 403)
        self.mocks["handle_plugin_enable"].assert_not_called()
        self.mocks["handle_agy"].assert_not_called()

    def test_agent_key_needs_permission_checked_runs(self) -> None:
        self.standard_access()
        code, body = self.request("POST", "/v1/agy", AGENT_KEY, {"prompt": "hi"})
        self.assertEqual(code, 403)
        self.assertIn("agy.skip_permissions", body["error"])
        self.assertEqual(self.request("POST", "/v1/agy", AGENT_KEY, {"prompt": "hi", "skip_permissions": True})[0], 403)
        self.mocks["handle_agy"].assert_not_called()
        self.assertEqual(self.request("POST", "/v1/agy", AGENT_KEY, {"prompt": "hi", "skip_permissions": False})[0], 200)
        self.assertEqual(self.request("POST", "/v1/exec", AGENT_KEY, {"command": "echo hi"})[0], 403)
        self.assertEqual(self.request("POST", "/v1/agy", FULL_KEY, {"prompt": "hi"})[0], 200)

    def test_agent_key_cannot_lift_permission_checks_through_body_fields(self) -> None:
        self.standard_access()
        checked = {"prompt": "hi", "skip_permissions": False}
        for extra in ({"env": {"NODE_OPTIONS": "--require ./x.js"}}, {"model": "--dangerously-skip-permissions"},
                      {"effort": " -x"}, {"conversation_id": "-c"}, {"add_dirs": ["/tmp", "--dangerously-skip-permissions"]}):
            with self.subTest(extra=extra):
                code, body = self.request("POST", "/v1/agy", AGENT_KEY, dict(checked, **extra))
                self.assertEqual(code, 403)
        self.mocks["handle_agy"].assert_not_called()
        # Ordinary option values still pass, and full credentials keep the env override.
        ok = dict(checked, model="some-model", conversation_id="abc", add_dirs=["/tmp"])
        self.assertEqual(self.request("POST", "/v1/agy", AGENT_KEY, ok)[0], 200)
        self.assertEqual(self.request("POST", "/v1/agy", FULL_KEY, dict(checked, env={"A": "1"}))[0], 200)

    def test_credential_name_is_recorded_with_the_caller(self) -> None:
        self.standard_access()
        self.request("POST", "/v1/exec", SYNC_KEY, {"command": "echo hi"})
        caller = self.mocks["handle_exec"].call_args[0][1]
        self.assertEqual(caller["credential"], "laptop")
        ev_caller = dict(caller, client="t", reason="", source_peer="p", source_ip="127.0.0.1", silent=False)
        recorded = []
        with mock.patch.object(peer_daemon, "_db_insert_event", recorded.append), mock.patch.object(peer_daemon, "_broadcast_sse", lambda *a: None):
            peer_daemon._record_instant_event(ev_caller, "file_read", "read x", {}, ok=True, duration_ms=1)
        self.assertEqual(recorded[0]["detail"]["credential"], "laptop")

    def test_disabled_or_unknown_client_key_is_refused(self) -> None:
        self.write_access({"clients": {"old": {"key_sha256": fp(SYNC_KEY), "scopes": ["full"], "disabled": True}}})
        self.assertEqual(self.request("POST", "/v1/exec", SYNC_KEY, {"command": "echo hi"})[0], 403)
        self.assertEqual(self.request("POST", "/v1/exec", "unit-test-never-granted-key-000000000", {"command": "echo hi"})[0], 403)
        self.mocks["handle_exec"].assert_not_called()

    # -- source binding ----------------------------------------------------------------------

    def test_source_ips_binding_uses_the_verified_address(self) -> None:
        self.write_access({"clients": {"laptop": {"key_sha256": fp(SYNC_KEY), "scopes": ["sync"], "source_ips": ["100.64.0.5/32"]}}})
        # Direct loopback connection: the verified source is 127.0.0.1, not the bound address.
        self.assertEqual(self.request("POST", "/v1/exec", SYNC_KEY, {"command": "echo hi"})[0], 403)
        # A client-supplied earlier hop is never trusted; only serve's last hop counts.
        self.assertEqual(self.request("POST", "/v1/exec", SYNC_KEY, {"command": "echo hi"}, {"X-Forwarded-For": "100.64.0.5, 100.64.0.9"})[0], 403)
        self.mocks["handle_exec"].assert_not_called()
        self.assertEqual(self.request("POST", "/v1/exec", SYNC_KEY, {"command": "echo hi"}, {"X-Forwarded-For": "100.64.0.5"})[0], 200)

    def test_tailscale_login_binding(self) -> None:
        self.write_access({"clients": {"phone": {"key_sha256": fp(MONITOR_KEY), "scopes": ["monitor"], "tailscale_logins": ["owner@example.com"]}}})
        self.assertEqual(self.request("GET", "/v1/status", MONITOR_KEY)[0], 403)
        hdrs = {"X-Forwarded-For": "100.64.0.7", "Tailscale-User-Login": "owner@example.com"}
        self.assertEqual(self.request("GET", "/v1/status", MONITOR_KEY, headers=hdrs)[0], 200)

    # -- file roots --------------------------------------------------------------------------

    def test_file_roots_confine_reads_and_writes(self) -> None:
        mock.patch.object(peer_daemon, "handle_file_write", _REAL_FILE_WRITE).start()
        mock.patch.object(peer_daemon, "handle_file_read", _REAL_FILE_READ).start()
        root = Path(_TMP_HOME) / "allowed"
        root.mkdir(exist_ok=True)
        outside = Path(_TMP_HOME) / "elsewhere" / "x.txt"
        self.write_access({"clients": {"laptop": {"key_sha256": fp(SYNC_KEY), "scopes": ["sync"], "file_roots": [str(root)]}}})
        code, body = self.request("POST", "/v1/file/write", SYNC_KEY, {"path": str(root / "sub" / "ok.txt"), "content": "fine"})
        self.assertTrue(body.get("ok"), body)
        self.assertEqual(self.request("POST", "/v1/file/read", SYNC_KEY, {"path": str(root / "sub" / "ok.txt")})[1].get("content"), "fine")
        for target in (outside, root / ".." / "elsewhere" / "y.txt", Path(str(root) + "-sibling") / "z.txt"):
            with self.subTest(target=str(target)):
                code, body = self.request("POST", "/v1/file/write", SYNC_KEY, {"path": str(target), "content": "no"})
                self.assertIs(body.get("ok"), False)
                self.assertIn("outside", body["error"])
                self.assertFalse(Path(os.path.normpath(str(target))).exists())
                code, body = self.request("POST", "/v1/file/read", SYNC_KEY, {"path": str(target)})
                self.assertIs(body.get("ok"), False)
        self.assertIs(self.request("POST", "/v1/file/read", SYNC_KEY, {"path": str(Path(_TMP_HOME))})[1].get("ok"), False)

    def test_path_within_roots(self) -> None:
        root = os.path.join(_TMP_HOME, "r")
        self.assertTrue(peer_daemon._path_within_roots(os.path.join(root, "a", "b"), [root]))
        self.assertTrue(peer_daemon._path_within_roots(root, [root]))
        self.assertFalse(peer_daemon._path_within_roots(root + "x", [root]))
        self.assertFalse(peer_daemon._path_within_roots(os.path.join(root, "..", "q"), [root]))
        self.assertTrue(peer_daemon._path_within_roots("/anything", []))

    @unittest.skipIf(os.name == "nt", "symlink creation needs extra privileges on Windows")
    def test_symlink_out_of_a_root_is_refused(self) -> None:
        root = Path(_TMP_HOME) / "linkroot"
        root.mkdir(exist_ok=True)
        link = root / "escape"
        if not link.exists():
            os.symlink(_TMP_HOME, link)
        self.assertFalse(peer_daemon._path_within_roots(link / "secret.txt", [str(root)]))

    # -- CLI helpers -------------------------------------------------------------------------

    def test_client_key_lifecycle(self) -> None:
        os.environ.pop("PEER_MESH_TOKEN", None)
        usable, msg = peer_daemon._init_client_key()
        self.assertTrue(usable)
        staged = peer_daemon.CLIENT_KEY_PENDING_FILE.read_text(encoding="utf-8").strip()
        self.assertGreaterEqual(len(staged), peer_daemon.MIN_TOKEN_CHARS)
        self.assertNotIn(staged, msg)
        self.assertIn(fp(staged), msg)
        self.assertFalse(peer_daemon.CLIENT_KEY_FILE.exists(), "clients keep using the shared token until activation")
        # The local daemon accepts the staged key immediately, with full scope for its own clients.
        self.assertEqual(self.request("POST", "/v1/plugins/enable", staged, {"name": "x"})[0], 200)
        usable, _ = peer_daemon._activate_client_key()
        self.assertTrue(usable)
        self.assertEqual(peer_daemon.CLIENT_KEY_FILE.read_text(encoding="utf-8").strip(), staged)
        self.assertFalse(peer_daemon.CLIENT_KEY_PENDING_FILE.exists())
        # Rotation: stage a replacement, both keys are accepted until the old one is revoked.
        peer_daemon._init_client_key(force=True)
        new = peer_daemon.CLIENT_KEY_PENDING_FILE.read_text(encoding="utf-8").strip()
        self.assertNotEqual(new, staged)
        _, msg = peer_daemon._activate_client_key()
        self.assertIn("--revoke", msg)
        self.assertEqual(self.request("GET", "/v1/status", staged)[0], 200)
        self_name = peer_daemon._self_peer_name()
        peer_daemon._revoke_client(self_name, fp(staged))
        self.assertEqual(self.request("GET", "/v1/status", staged)[0], 403)
        self.assertEqual(self.request("GET", "/v1/status", new)[0], 200)
        self.assertNotIn(new, peer_daemon.ACCESS_FILE.read_text(encoding="utf-8"), "only fingerprints are stored")
        self.assertIn("[REDACTED_MESH_KEY]", peer_daemon._redact(f"curl -H 'X: {new}'"))

    def test_grant_revoke_and_legacy_helpers(self) -> None:
        with self.assertRaises(peer_daemon.AccessConfigError):
            peer_daemon._grant_client("laptop", "not-a-fingerprint", "sync")
        with self.assertRaises(peer_daemon.AccessConfigError):
            peer_daemon._grant_client("laptop", fp(SYNC_KEY), None)  # new client needs scopes
        with self.assertRaises(peer_daemon.AccessConfigError):
            peer_daemon._grant_client("laptop", fp(SYNC_KEY), "sync,root")
        self.assertFalse(peer_daemon.ACCESS_FILE.exists(), "a refused grant writes nothing")
        peer_daemon._grant_client("laptop", fp(SYNC_KEY), "sync", file_roots=["~/.gemini/cortex"], source_ips=["100.64.0.0/10"])
        ent = peer_daemon._load_access()["clients"]["laptop"]
        self.assertEqual(ent["scopes"], ["read", "inbox", "exec", "file.read", "file.write"])
        self.assertEqual(ent["file_roots"], ["~/.gemini/cortex"])
        self.assertIn("laptop", peer_daemon._list_clients_report())
        self.assertNotIn(fp(SYNC_KEY), peer_daemon._list_clients_report(), "listing shows fingerprint prefixes only")
        peer_daemon._set_legacy_token_scopes("none")
        self.assertEqual(self.request("GET", "/v1/status", LEGACY_VALUE)[0], 403)
        peer_daemon._set_legacy_token_scopes("monitor")
        self.assertEqual(self.request("GET", "/v1/status", LEGACY_VALUE)[0], 200)
        self.assertEqual(self.request("POST", "/v1/exec", LEGACY_VALUE, {"command": "echo hi"})[0], 403)
        peer_daemon._revoke_client("laptop")
        self.assertNotIn("laptop", peer_daemon._load_access()["clients"])

    def test_healthz_advertises_scoped_credentials(self) -> None:
        code, body = self.request("GET", "/healthz", None)
        self.assertEqual(code, 200)
        self.assertIn("scoped_credentials", body["features"])


_REAL_FILE_WRITE = peer_daemon.handle_file_write
_REAL_FILE_READ = peer_daemon.handle_file_read


if __name__ == "__main__":
    unittest.main()
