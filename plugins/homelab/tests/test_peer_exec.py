#!/usr/bin/env python3
"""peer_exec must run a command at most once and only on the peer that was named."""
from __future__ import annotations

import http.server
import json
import os
import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import mesh_watch  # noqa: E402
import peer_mesh_core as mesh  # noqa: E402


class FakeDaemon(http.server.BaseHTTPRequestHandler):
    """Records each command it receives, then answers according to `mode`."""

    ran: list = []
    mode = "ok"

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeDaemon.ran.append(body["command"])
        if FakeDaemon.mode == "drop":
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        status = {"ok": 200, "error": 500, "gateway": 502}[FakeDaemon.mode]
        raw = json.dumps({"ok": status == 200, "stdout": "done"}).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args) -> None:
        pass


class TestPeerExec(unittest.TestCase):
    def setUp(self) -> None:
        FakeDaemon.ran = []
        FakeDaemon.mode = "ok"
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeDaemon)
        self.server.handle_error = lambda *a: None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.cfg = {
            "self": "here",
            "peers": {
                "mac-mini": {"url": f"http://127.0.0.1:{self.server.server_port}", "ssh": "mini", "os": "darwin"},
                "mac-book": {"url": "http://127.0.0.1:9", "ssh": "book", "os": "darwin"},
                "no-daemon": {"ssh": "bare", "os": "linux"},
            },
        }
        self.ssh: list = []

        def fake_run(argv, **_kw):
            self.ssh.append(argv[-2:])
            return mock.Mock(returncode=0, stdout="ssh", stderr="")

        for patcher in (
            mock.patch.object(mesh, "_load_config", lambda: (self.cfg, "test-token")),
            mock.patch.object(mesh.subprocess, "run", fake_run),
            mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def call(self, peer="mac-mini", **extra) -> dict:
        return mesh.handle_tool("peer_exec", {"peer": peer, "command": "append-row", **extra})["structuredContent"]

    def test_success_runs_once_over_the_daemon(self) -> None:
        self.assertTrue(self.call()["ok"])
        self.assertEqual((FakeDaemon.ran, self.ssh), (["append-row"], []))

    def test_failure_after_delivery_is_not_repeated(self) -> None:
        for mode in ("drop", "error", "gateway"):
            with self.subTest(mode=mode):
                FakeDaemon.ran, FakeDaemon.mode = [], mode
                res = self.call()
                self.assertFalse(res["ok"])
                self.assertTrue(res["may_have_run"])
                self.assertEqual((FakeDaemon.ran, self.ssh), (["append-row"], []))

    def test_read_timeout_is_not_repeated(self) -> None:
        with mock.patch.object(mesh.urllib.request, "urlopen", side_effect=socket.timeout("timed out")):
            self.assertTrue(self.call()["may_have_run"])
        self.assertEqual(self.ssh, [])

    def test_unreachable_daemon_falls_back_to_ssh_once(self) -> None:
        with mock.patch.object(
            mesh.urllib.request, "urlopen", side_effect=mesh.urllib.error.URLError(ConnectionRefusedError(111, "refused"))
        ):
            res = self.call("mac-book")
        self.assertTrue(res["ok"])
        self.assertIn("refused", res["daemon_error"])
        self.assertEqual(self.ssh, [["book", "append-row"]])
        self.assertTrue(self.call("no-daemon")["ok"])
        self.assertEqual(len(self.ssh), 2)

    def test_ssh_on_request_honours_cwd_and_shell(self) -> None:
        self.call(transport="ssh", cwd="~/my app", shell="auto")
        self.assertEqual(FakeDaemon.ran, [])
        self.assertEqual(self.ssh, [["mini", "cd ~/'my app' || exit 1\nappend-row"]])
        with self.assertRaises(ValueError):
            self.call(transport="ssh", shell="powershell")

    def test_peer_names_are_exact(self) -> None:
        self.assertEqual(mesh._resolve_peer(self.cfg, "MAC-Mini")[0], "mac-mini")
        for name in ("min", "mac", "", "mac-mini2"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                mesh._resolve_peer(self.cfg, name)
        with self.assertRaisesRegex(ValueError, "Did you mean: mac-book, mac-mini"):
            mesh._resolve_peer(self.cfg, "mac")
        with self.assertRaises(SystemExit):
            mesh_watch._peer_url(self.cfg, "min")


if __name__ == "__main__":
    unittest.main()
