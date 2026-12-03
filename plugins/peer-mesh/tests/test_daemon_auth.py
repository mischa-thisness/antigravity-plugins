#!/usr/bin/env python3
"""Peer Mesh daemon HTTP auth: every /v1/* endpoint needs the exact Bearer value; /healthz does not.

The daemon handler runs in-process on an ephemeral loopback port with HOME in a temp dir. Every
state-changing handler is replaced by a mock, so a request that slips past auth can never run a
command, write a file or launch an agent; the tests assert those mocks stay untouched.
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

# Point every home-relative path at a throwaway directory BEFORE importing the daemon module.
_TMP_HOME = tempfile.mkdtemp(prefix="peer-mesh-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ.pop("PEER_MESH_TOKEN", None)

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import peer_daemon  # noqa: E402

MESH_VALUE = "unit-test-mesh-bearer-0123456789"

PROTECTED_GET = (
    "/v1/status",
    "/v1/plugins",
    "/v1/inbox/list",
    "/v1/activity",
    "/v1/events",
    "/v1/settings",
    "/v1/telemetry/cloud-hub",
    "/v1/no-such-endpoint",
)
PROTECTED_POST = (
    "/v1/agy",
    "/v1/exec",
    "/v1/file/read",
    "/v1/file/write",
    "/v1/plugins/enable",
    "/v1/inbox/post",
    "/v1/activity/cancel",
    "/v1/settings",
)
GUARDED_HANDLERS = (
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


class _QuietServer(peer_daemon.ReusableThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:  # noqa: ANN001
        pass  # an unconfigured token raises inside the handler; the test checks the client side


class DaemonAuthTests(unittest.TestCase):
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
        env = mock.patch.dict(os.environ, {"PEER_MESH_TOKEN": MESH_VALUE})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(peer_daemon, "_maybe_notify_hud", lambda ev: None).start()
        # The wrong-token sweeps below send far more than the default failure budget.
        mock.patch.object(peer_daemon, "AUTH_FAIL_LIMIT", 100000).start()
        peer_daemon._AUTH_FAILURES.clear()
        self.addCleanup(peer_daemon._AUTH_FAILURES.clear)
        mock.patch.object(peer_daemon, "_log_rich", lambda line: None).start()
        self.guarded: Dict[str, mock.Mock] = {}
        for name in GUARDED_HANDLERS:
            self.guarded[name] = mock.patch.object(peer_daemon, name, mock.Mock(return_value={"ok": True, "mocked": name})).start()

    def request(self, method: str, path: str, auth: Optional[str] = None, body: Optional[dict] = None) -> Tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if auth is not None:
            headers["Authorization"] = auth
        data = json.dumps(body or {}).encode("utf-8") if method == "POST" else None
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
        finally:
            conn.close()

    def assert_no_handler_ran(self) -> None:
        for name, m in self.guarded.items():
            self.assertFalse(m.called, f"{name} ran without valid auth")

    def test_healthz_is_public_and_leaks_nothing(self) -> None:
        code, body = self.request("GET", "/healthz")
        self.assertEqual(code, 200)
        self.assertIs(body["ok"], True)
        self.assertEqual(body["version"], peer_daemon.DAEMON_VERSION)
        self.assertNotIn(MESH_VALUE, json.dumps(body))
        self.assert_no_handler_ran()

    def test_missing_bearer_gets_401(self) -> None:
        for path in PROTECTED_GET:
            with self.subTest(method="GET", path=path):
                self.assertEqual(self.request("GET", path)[0], 401)
        for path in PROTECTED_POST:
            with self.subTest(method="POST", path=path):
                self.assertEqual(self.request("POST", path, body={"command": "echo hi", "path": "x"})[0], 401)
        self.assert_no_handler_ran()

    def test_wrong_bearer_gets_403(self) -> None:
        wrong = (
            "Bearer " + MESH_VALUE[:-1] + "X",
            "Bearer " + MESH_VALUE + "extra",
            "Bearer " + MESH_VALUE[:8],
            "Bearer x",
        )
        for auth in wrong:
            for path in PROTECTED_GET:
                with self.subTest(method="GET", path=path, auth=auth[:14]):
                    self.assertEqual(self.request("GET", path, auth=auth)[0], 403)
            for path in PROTECTED_POST:
                with self.subTest(method="POST", path=path, auth=auth[:14]):
                    self.assertEqual(self.request("POST", path, auth=auth, body={"command": "echo hi"})[0], 403)
        self.assert_no_handler_ran()

    def test_non_bearer_schemes_get_401(self) -> None:
        for auth in ("Basic " + MESH_VALUE, "bearer " + MESH_VALUE, MESH_VALUE, "Token " + MESH_VALUE):
            with self.subTest(auth=auth[:12]):
                self.assertEqual(self.request("POST", "/v1/exec", auth=auth, body={"command": "echo hi"})[0], 401)
        self.assert_no_handler_ran()

    def test_unconfigured_token_never_serves_protected_endpoints(self) -> None:
        os.environ.pop("PEER_MESH_TOKEN", None)
        self.assertFalse(peer_daemon.TOKEN_FILE.exists())
        for auth in (None, "Bearer anything-at-all-123456"):
            with self.subTest(auth=auth):
                try:
                    code, _ = self.request("POST", "/v1/exec", auth=auth, body={"command": "echo hi"})
                except (http.client.HTTPException, ConnectionError, OSError):
                    code = None  # the daemon aborts the request: acceptable, it must not serve it
                self.assertNotEqual(code, 200)
        self.assert_no_handler_ran()
        self.assertEqual(self.request("GET", "/healthz")[0], 200)

    def _with_token_file(self, content: str) -> None:
        os.environ.pop("PEER_MESH_TOKEN", None)
        peer_daemon.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        peer_daemon.TOKEN_FILE.write_text(content, encoding="utf-8")
        self.addCleanup(lambda: peer_daemon.TOKEN_FILE.unlink() if peer_daemon.TOKEN_FILE.exists() else None)

    def test_empty_or_short_token_file_disables_protected_endpoints(self) -> None:
        for content in ("", "   \n", "short-token-123"):
            with self.subTest(content=repr(content)):
                self._with_token_file(content)
                with self.assertRaises(RuntimeError):
                    peer_daemon._load_token()
                for auth in (None, "Bearer ", "Bearer    ", "Bearer " + content.strip(), "Bearer x"):
                    code, _ = self.request("POST", "/v1/exec", auth=auth, body={"command": "echo hi"})
                    self.assertEqual(code, 503)
        self.assert_no_handler_ran()

    def test_short_env_token_is_refused(self) -> None:
        os.environ["PEER_MESH_TOKEN"] = "only-sixteen-chr"
        self.assertEqual(self.request("GET", "/v1/status", auth="Bearer only-sixteen-chr")[0], 503)
        self.assert_no_handler_ran()

    def test_blank_bearer_never_matches(self) -> None:
        for auth in ("Bearer ", "Bearer  \t "):
            with self.subTest(auth=repr(auth)):
                code, _ = self.request("POST", "/v1/exec", auth=auth, body={"command": "echo hi"})
                self.assertIn(code, (401, 403))
        self.assert_no_handler_ran()

    def test_repeated_failures_are_throttled(self) -> None:
        mock.patch.object(peer_daemon, "AUTH_FAIL_LIMIT", 3).start()
        for _ in range(3):
            self.assertEqual(self.request("GET", "/v1/status", auth="Bearer wrong")[0], 403)
        # Once over budget even the right token is refused until the window passes.
        self.assertEqual(self.request("GET", "/v1/status", auth="Bearer " + MESH_VALUE)[0], 429)
        self.assert_no_handler_ran()
        peer_daemon._AUTH_FAILURES.clear()
        self.assertEqual(self.request("GET", "/v1/status", auth="Bearer " + MESH_VALUE)[0], 200)

    def test_throttle_window_expires(self) -> None:
        mock.patch.object(peer_daemon, "AUTH_FAIL_LIMIT", 2).start()
        peer_daemon._record_auth_failure("198.51.100.7", now=1000.0)
        peer_daemon._record_auth_failure("198.51.100.7", now=1001.0)
        self.assertTrue(peer_daemon._auth_throttled("198.51.100.7", now=1002.0))
        self.assertFalse(peer_daemon._auth_throttled("198.51.100.8", now=1002.0))
        self.assertFalse(peer_daemon._auth_throttled("198.51.100.7", now=1001.0 + peer_daemon.AUTH_FAIL_WINDOW_SEC))

    def test_remote_addr_trusts_only_the_last_forwarded_hop_on_loopback(self) -> None:
        hdrs = {"X-Forwarded-For": "100.64.0.99, 100.64.0.12"}
        self.assertEqual(peer_daemon._remote_addr("127.0.0.1", hdrs), "100.64.0.12")
        self.assertEqual(peer_daemon._remote_addr("::1", hdrs), "100.64.0.12")
        self.assertEqual(peer_daemon._remote_addr("127.0.0.1", {}), "127.0.0.1")
        self.assertEqual(peer_daemon._remote_addr("100.64.0.50", hdrs), "100.64.0.50")

    def test_init_token_creates_strong_token_and_keeps_existing(self) -> None:
        os.environ.pop("PEER_MESH_TOKEN", None)
        self.addCleanup(lambda: peer_daemon.TOKEN_FILE.unlink() if peer_daemon.TOKEN_FILE.exists() else None)
        usable, _ = peer_daemon._init_token_file()
        self.assertTrue(usable)
        first = peer_daemon._load_token()
        self.assertGreaterEqual(len(first), peer_daemon.MIN_TOKEN_CHARS)
        usable, _ = peer_daemon._init_token_file()
        self.assertTrue(usable)
        self.assertEqual(peer_daemon._load_token(), first)
        peer_daemon.TOKEN_FILE.write_text("weak\n", encoding="utf-8")
        usable, _ = peer_daemon._init_token_file()
        self.assertFalse(usable)
        self.assertEqual(peer_daemon.TOKEN_FILE.read_text(encoding="utf-8"), "weak\n")
        usable, _ = peer_daemon._init_token_file(force=True)
        self.assertTrue(usable)
        self.assertNotEqual(peer_daemon._load_token(), first)

    def test_non_loopback_bind_needs_explicit_opt_in(self) -> None:
        self.assertTrue(peer_daemon._is_loopback_host("127.0.0.1"))
        self.assertTrue(peer_daemon._is_loopback_host("localhost"))
        self.assertTrue(peer_daemon._is_loopback_host("[::1]"))
        self.assertFalse(peer_daemon._is_loopback_host("0.0.0.0"))
        self.assertFalse(peer_daemon._is_loopback_host("100.64.0.10"))
        mock.patch.object(peer_daemon, "BIND_HOST", "0.0.0.0").start()
        mock.patch.object(sys, "argv", ["peer_daemon.py"]).start()
        os.environ.pop(peer_daemon.ALLOW_INSECURE_BIND_ENV, None)
        with mock.patch.object(peer_daemon, "ReusableThreadingHTTPServer") as srv:
            with self.assertRaises(SystemExit) as cm:
                peer_daemon.main()
            self.assertIn("non-loopback", str(cm.exception.code))
            srv.assert_not_called()

    def test_valid_bearer_reaches_the_handler(self) -> None:
        auth = "Bearer " + MESH_VALUE
        code, body = self.request("POST", "/v1/exec", auth=auth, body={"command": "echo hi"})
        self.assertEqual(code, 200)
        self.assertEqual(body.get("mocked"), "handle_exec")
        self.guarded["handle_exec"].assert_called_once()
        code, body = self.request("GET", "/v1/status", auth=auth)
        self.assertEqual((code, body.get("mocked")), (200, "handle_status"))

    def test_valid_bearer_file_round_trip_stays_in_requested_path(self) -> None:
        mock.patch.object(peer_daemon, "handle_file_write", _REAL_FILE_WRITE).start()
        mock.patch.object(peer_daemon, "handle_file_read", _REAL_FILE_READ).start()
        target = Path(_TMP_HOME) / "roundtrip" / "note.txt"
        auth = "Bearer " + MESH_VALUE
        code, body = self.request("POST", "/v1/file/write", auth=auth, body={"path": str(target), "content": "hello mesh"})
        self.assertEqual(code, 200, body)
        self.assertIs(body["ok"], True)
        self.assertEqual(target.read_text(encoding="utf-8"), "hello mesh")
        code, body = self.request("POST", "/v1/file/read", auth=auth, body={"path": str(target)})
        self.assertEqual((code, body.get("content")), (200, "hello mesh"))


class DaemonConnectionLimitTests(unittest.TestCase):
    """Idle sockets time out and connections beyond the cap are turned away with 503."""

    def test_handler_has_socket_timeout(self) -> None:
        self.assertEqual(peer_daemon.PeerMeshHandler.timeout, peer_daemon.HTTP_SOCKET_TIMEOUT_S)

    def test_connections_beyond_the_cap_get_503(self) -> None:
        import socket

        srv = _QuietServer(("127.0.0.1", 0), peer_daemon.PeerMeshHandler, max_connections=1)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            port = srv.server_address[1]
            with socket.create_connection(("127.0.0.1", port), timeout=10) as hold:
                hold.sendall(b"GET")  # an unfinished request line occupies the only slot
                with socket.create_connection(("127.0.0.1", port), timeout=10) as extra:
                    self.assertTrue(extra.recv(1024).startswith(b"HTTP/1.1 503"))
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=5)


_REAL_FILE_WRITE = peer_daemon.handle_file_write
_REAL_FILE_READ = peer_daemon.handle_file_read


if __name__ == "__main__":
    unittest.main()
