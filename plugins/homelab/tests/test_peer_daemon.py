#!/usr/bin/env python3
"""Peer daemon: auth fails closed, jobs always end, output is redacted on every path."""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

DAEMON = Path(__file__).resolve().parents[3] / "ops" / "mesh" / "peer_daemon.py"
TOKEN = "t" * 40


@unittest.skipUnless(DAEMON.is_file(), "ops/mesh/peer_daemon.py is not part of this copy")
class TestPeerDaemon(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        home = Path(cls.tmp.name)
        env = {"HOME": str(home), "USERPROFILE": str(home)}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("PEER_MESH_TOKEN", None)
            spec = importlib.util.spec_from_file_location("peer_daemon_under_test", DAEMON)
            cls.d = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.d)
        cls.d.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        cls.d._log_rich = lambda *_a, **_k: None
        cls.d._load_dynamic_peer_ips = lambda: (set(), set())
        cls.d._maybe_notify_hud = lambda *_a, **_k: None
        cls.d._init_db()
        cls.server = cls.d.ReusableThreadingHTTPServer(("127.0.0.1", 0), cls.d.PeerMeshHandler)
        cls.server.handle_error = lambda *_a: None
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.d.DB_CONN.close()
        cls.tmp.cleanup()

    def setUp(self) -> None:
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("PEER_MESH_TOKEN", None)
        self.d.TOKEN_FILE.write_text(TOKEN + "\n", encoding="utf-8")

    def call(self, auth: str, path: str = "/v1/settings", body: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=20)
        self.addCleanup(conn.close)
        conn.putrequest("POST" if body is not None else "GET", path)
        conn.putheader("Authorization", auth.encode("latin-1"))
        raw = json.dumps(body).encode() if body is not None else b""
        if raw:
            conn.putheader("Content-Length", str(len(raw)))
        conn.endheaders(raw)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read())

    def test_right_token_is_accepted_and_wrong_one_is_not(self) -> None:
        self.assertEqual(self.call(f"Bearer {TOKEN}")[0], 200)
        self.assertEqual(self.call("Bearer nope")[0], 403)
        self.assertEqual(self.call("Bearer ")[0], 403)

    def test_short_existing_token_still_works(self) -> None:
        self.d.TOKEN_FILE.write_text("short", encoding="utf-8")
        self.assertEqual(self.call("Bearer short")[0], 200)

    def test_empty_token_file_refuses_every_request(self) -> None:
        self.d.TOKEN_FILE.write_text("\n", encoding="utf-8")
        for auth in ("Bearer ", "Bearer  ", f"Bearer {TOKEN}"):
            with self.subTest(auth=auth):
                self.assertEqual(self.call(auth)[0], 503)
        with self.assertRaises(RuntimeError):
            self.d._load_token()

    def test_non_ascii_token_gets_an_answer(self) -> None:
        self.assertEqual(self.call("Bearer caf\xe9")[0], 403)

    def test_command_that_cannot_start_does_not_stay_running(self) -> None:
        with mock.patch.object(self.d.subprocess, "Popen", side_effect=OSError("too long")):
            status, _ = self.call(f"Bearer {TOKEN}", "/v1/exec", {"command": "echo hi"})
        self.assertEqual(status, 500)
        self.assertEqual(self.d.ACTIVE_JOBS, {})
        newest = self.d._db_query_recent(limit=1)[0]
        self.assertEqual(newest["status"], "error")
        self.assertIn("too long", newest["stderr_preview"])

    def test_timed_out_output_is_redacted_like_normal_output(self) -> None:
        for fate in ((-1, f"tok={TOKEN}", f"e={TOKEN}", True, False), (-1, f"tok={TOKEN}", f"e={TOKEN}", False, True)):
            with self.subTest(fate=fate[3:]), mock.patch.object(self.d, "_run_tracked_subprocess", return_value=fate):
                _, res = self.call(f"Bearer {TOKEN}", "/v1/exec", {"command": "echo hi"})
                self.assertFalse(res["ok"])
                self.assertNotIn(TOKEN, res["stdout"] + res["stderr"])

    def test_live_output_is_complete_and_redacted(self) -> None:
        prog = f"import sys\nfor i in range(300): print('line', i)\nprint('{TOKEN}')"
        cmd = f'"{sys.executable}" -c "import sys; exec(bytes.fromhex(\'{prog.encode().hex()}\').decode())"'
        _, res = self.call(f"Bearer {TOKEN}", "/v1/exec", {"command": cmd, "timeout": 20})
        self.assertIn("line 299", res["stdout"], res)
        self.assertIn("[REDACTED_MESH_TOKEN]", res["stdout"])

    def test_redaction_follows_a_changed_or_environment_token(self) -> None:
        self.assertNotIn(TOKEN, self.d._redact(f"x {TOKEN}"))
        self.d.TOKEN_FILE.write_text("n" * 41, encoding="utf-8")
        self.assertNotIn("n" * 41, self.d._redact("x " + "n" * 41))
        self.d.TOKEN_FILE.unlink()
        os.environ["PEER_MESH_TOKEN"] = "e" * 40
        self.assertNotIn("e" * 40, self.d._redact("x " + "e" * 40))

    def test_every_allowed_address_maps_to_its_peer(self) -> None:
        cfg = {"self": "here", "peers": {"box": {
            "tailscale_ip": "100.64.0.5", "tailscale_ipv6": "fd7a::5", "lan_ip": "192.168.9.5", "extra_ips": ["192.168.9.6"],
        }}}
        with mock.patch.object(self.d, "_load_peers_cfg", return_value=cfg):
            for ip in ("100.64.0.5", "fd7a::5", "192.168.9.5", "192.168.9.6"):
                caller = self.d._extract_caller({"X-Mesh-From": "someone-else"}, ip)
                self.assertEqual((caller["source_peer"], caller["claimed_from"]), ("box", "someone-else"))


if __name__ == "__main__":
    unittest.main()
