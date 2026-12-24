#!/usr/bin/env python3
"""Mesh requests: the token stays with the peer, sleeping peers fail fast, refusals are reported."""
from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import mesh_watch  # noqa: E402
import peer_mesh_core as mesh  # noqa: E402


class Redirector(http.server.BaseHTTPRequestHandler):
    seen: list = []
    location = ""

    def do_GET(self) -> None:
        Redirector.seen.append((self.path, self.headers.get("Authorization")))
        self.send_response(302 if self.path != "/elsewhere" else 200)
        self.send_header("Location", Redirector.location)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_POST = do_GET

    def log_message(self, *args) -> None:
        pass


class TestTransport(unittest.TestCase):
    def setUp(self) -> None:
        env = mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"})
        env.start()
        self.addCleanup(env.stop)

    def test_redirect_is_refused_and_never_receives_the_token(self) -> None:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirector)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"
        Redirector.seen, Redirector.location = [], base + "/elsewhere"
        with self.assertRaisesRegex(RuntimeError, "HTTP 302"):
            mesh._http_call({"url": base}, "secret", "GET", "/v1/status")
        with self.assertRaises(mesh_watch.urllib.error.HTTPError) as caught:
            mesh_watch._http_json(base + "/v1/status", "secret")
        caught.exception.close()
        self.assertEqual([p for p, _ in Redirector.seen], ["/v1/status", "/v1/status"])

    def test_sleeping_peer_fails_fast_and_as_unreachable(self) -> None:
        limits: list = []

        def create(_addr, timeout=None, *_a, **_k):
            limits.append(timeout)
            raise socket.timeout("timed out")

        with mock.patch.object(mesh.http.client.socket, "create_connection", create):
            with self.assertRaisesRegex(mesh.PeerUnreachable, "asleep or offline"):
                mesh._http_call({"url": "http://127.0.0.1:9"}, "t", "POST", "/v1/exec", payload={}, timeout=300)
            with self.assertRaises(mesh.PeerUnreachable):
                mesh._http_call({"url": "https://127.0.0.1:9"}, "t", "GET", "/v1/activity", timeout=6)
        self.assertEqual(limits, [mesh.CONNECT_TIMEOUT, 6])

    def test_slow_answer_keeps_the_full_timeout(self) -> None:
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)

        def answer_late() -> None:
            conn, _ = listener.accept()
            with conn:
                conn.recv(65536)
                time.sleep(0.6)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n{\"ok\":true}")

        threading.Thread(target=answer_late, daemon=True).start()
        with mock.patch.object(mesh, "CONNECT_TIMEOUT", 0.3):
            res = mesh._http_call({"url": f"http://127.0.0.1:{listener.getsockname()[1]}"}, "t", "GET", "/", timeout=10)
        self.assertEqual(res, {"ok": True})


class TestDisplaysAndSync(unittest.TestCase):
    def test_sleeping_peers_do_not_add_up_and_self_goes_last(self) -> None:
        peers = {n: {"os": "darwin", "url": f"http://{n}"} for n in ("a", "b", "c", "here")}
        order: list = []

        def slow(meta, *_a, **_k):
            time.sleep(0.4)
            order.append(meta)
            return {"ok": True, "returncode": 0}

        with mock.patch.object(mesh, "_http_call", slow):
            t0 = time.monotonic()
            res = mesh._run_peer_displays({"self": "here", "peers": peers}, "t", "here", {"action": "off"})
        self.assertLess(time.monotonic() - t0, 1.3)
        self.assertEqual(set(res["results"]), set(peers))
        self.assertIs(order[-1], peers["here"])

    def test_sync_reports_files_the_peer_refused(self) -> None:
        def answer(_meta, _token, _method, path, payload=None, **_k):
            if path == "/v1/file/write" and payload["path"].endswith("hooks.json"):
                return {"ok": False, "error": "access denied: sensitive path"}
            return {"ok": True}

        with tempfile.TemporaryDirectory() as td:
            plugin = Path(td) / "demo"
            plugin.mkdir()
            for name in ("hooks.json", "plugin.json"):
                (plugin / name).write_text("{}", encoding="utf-8")
            cfg = {"self": "here", "peers": {"box": {"os": "linux", "url": "http://box", "plugins_dir": "/p"}}}
            with mock.patch.object(mesh, "LOCAL_PLUGINS_DIR", Path(td)), mock.patch.object(
                mesh, "_load_config", lambda: (cfg, "t")
            ), mock.patch.object(mesh, "_http_call", answer):
                res = mesh.handle_tool("peer_sync_plugin", {"plugin_name": "demo", "target_peer": "box"})["structuredContent"]
        self.assertFalse(res["ok"])
        self.assertEqual(res["files_synced"], 1)
        self.assertIn("access denied", res["failed"]["hooks.json"])


class TestMeshWatch(unittest.TestCase):
    def test_peer_text_cannot_drive_the_terminal(self) -> None:
        evil = "x\x1b]52;c;ZXZpbA==\x07\x9b2J\rfake"
        ev = mesh_watch._clean({"summary": evil, "source_peer": evil, "client": evil, "category": evil, "status": evil})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            mesh_watch._print_event_line("me", ev)
        text = mesh_watch.re.sub(r"\x1b\[\d+m", "", out.getvalue())
        self.assertNotRegex(text, r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
        self.assertEqual(mesh_watch._clean({"a": ["l1\nl2\tz", 3]}), {"a": ["l1\nl2\tz", 3]})

    def test_documents_are_cleaned_on_arrival(self) -> None:
        body = io.BytesIO(json.dumps({"summary": "\x1b[2Jhi"}).encode())
        with mock.patch.object(mesh_watch, "_open_url", return_value=contextlib.nullcontext(body)):
            self.assertEqual(mesh_watch._http_json("http://x", "t"), {"summary": "[2Jhi"})


if __name__ == "__main__":
    unittest.main()
