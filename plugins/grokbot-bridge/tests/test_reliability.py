#!/usr/bin/env python3
"""Reliability and safety regressions for the bridge server, job runner, webhooks and X vault.

Hermetic: every path lives in a temp folder, the only sockets are on 127.0.0.1, and no agent is launched.
"""
from __future__ import annotations

import http.client
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_bridge  # noqa: E402
import antigravity_mcp  # noqa: E402
import bridge_supervisor  # noqa: E402
import x_research  # noqa: E402

TOKEN = "agy_mcp_" + "t" * 40


class BridgeDirCase(unittest.TestCase):
    """Points every bridge file at a temp folder."""

    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.dir = Path(td.name)
        paths = {
            "BRIDGE_DIR": self.dir,
            "JOBS_DB": self.dir / "jobs.db",
            "WEBHOOKS_FILE": self.dir / "webhooks.json",
            "WEBHOOK_SECRETS_FILE": self.dir / "webhook_secrets.json",
            "BRIDGE_CONFIG_FILE": self.dir / "config.json",
            "TOKEN_FILE": self.dir / "token",
            "REPORTS_DIR": self.dir / "reports",
            "MESH_PEERS_FILE": self.dir / "peers.json",
            "MESH_TOKEN_FILE": self.dir / "mesh_token",
            "GEMINI_CONFIG_DIR": self.dir / "gemini",
        }
        for name, value in paths.items():
            p = mock.patch.object(agy_bridge, name, value)
            p.start()
            self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for k in ("PEER_MESH_TOKEN", "AGENT_BRIDGE_DEPTH", "AGENT_BRIDGE_CHILD_DEPTH", "ANTIGRAVITY_BRIDGE_TOKEN"):
            os.environ.pop(k, None)
        agy_bridge.MESH_PEERS_FILE.write_text(
            json.dumps({"self": "here", "port": 1, "peers": {"there": {"url": "http://127.0.0.1:1", "os": "linux"}}}),
            encoding="utf-8",
        )
        agy_bridge.MESH_TOKEN_FILE.write_text("m" * 40, encoding="utf-8")


class JobTests(BridgeDirCase):
    def test_long_async_prompt_reaches_the_agent_whole(self) -> None:
        prompt = "word " * 4000 + "LAST-INSTRUCTION"
        jid = agy_bridge.job_create("ask", prompt)
        with mock.patch.object(agy_bridge, "run_ask", return_value={"ok": True, "response": "done"}) as ask:
            agy_bridge._execute_job_inline(jid)
        self.assertEqual(ask.call_args.args[0], prompt)
        self.assertEqual([p.name for p in self.dir.rglob("*.prompt")], [], "the full prompt must not outlive the job")

    def test_stored_prompt_stays_redacted(self) -> None:
        secret = "ghp_" + "A" * 30
        jid = agy_bridge.job_create("ask", f"use {secret}")
        self.assertNotIn(secret, agy_bridge.job_get(jid)["prompt"])

    def test_background_job_on_another_machine_uses_the_mesh(self) -> None:
        with mock.patch.object(agy_bridge, "mesh_post", return_value={"ok": True, "stdout": "hi", "job_id": "j1"}) as post:
            res = agy_bridge.run_ask("p", node="there", timeout=1800, prefer_mesh=False)
        self.assertTrue(res["ok"], res)
        self.assertLessEqual(post.call_args.args[2]["timeout"], 580)

    def test_unclear_mesh_failure_does_not_run_the_prompt_twice(self) -> None:
        with mock.patch.object(agy_bridge, "mesh_post", return_value={"ok": False, "error": "timed out"}), \
             mock.patch.object(agy_bridge, "_run_agy_direct", return_value={"ok": True}) as direct:
            res = agy_bridge.run_ask("p", timeout=60)
        direct.assert_not_called()
        self.assertFalse(res["ok"])

    def test_daemon_that_never_took_the_job_falls_back_to_a_local_run(self) -> None:
        for refused in ({"ok": False, "error": "refused", "not_sent": True}, {"ok": False, "http_status": 401, "error": "x"}):
            with mock.patch.object(agy_bridge, "mesh_post", return_value=refused), \
                 mock.patch.object(agy_bridge, "_run_agy_direct", return_value={"ok": True}) as direct:
                agy_bridge.run_ask("p", timeout=60)
            direct.assert_called_once()

    def test_refused_connection_is_reported_as_not_sent(self) -> None:
        self.assertTrue(agy_bridge.mesh_post("there", "/v1/agy", {}, timeout=5).get("not_sent"))

    def test_cancel_never_signals_a_process_that_is_not_the_worker(self) -> None:
        bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **agy_bridge.detached_kwargs())
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        jid = agy_bridge.job_create("ask", "p")
        agy_bridge.job_update(jid, status="running", pid=bystander.pid)
        res = agy_bridge.job_cancel(jid)
        self.assertTrue(res["ok"])
        self.assertFalse(res["killed"])
        time.sleep(0.2)
        self.assertIsNone(bystander.poll())

    def test_cancel_stops_the_real_worker(self) -> None:
        jid = agy_bridge.job_create("ask", "p")
        worker = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)", "_worker", jid], **agy_bridge.detached_kwargs()
        )
        self.addCleanup(worker.kill)
        time.sleep(0.3)
        agy_bridge.job_update(jid, status="running", pid=worker.pid)
        self.assertTrue(agy_bridge.job_cancel(jid)["killed"])
        worker.wait(timeout=10)

    def test_finished_worker_cannot_undo_a_cancel(self) -> None:
        jid = agy_bridge.job_create("ask", "p")
        agy_bridge.job_update(jid, status="cancelled")
        agy_bridge.job_update(jid, status="completed", response="late")
        self.assertEqual(agy_bridge.job_get(jid)["status"], "cancelled")

    def test_job_whose_worker_died_stops_showing_as_running(self) -> None:
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        jid = agy_bridge.job_create("ask", "p")
        agy_bridge.job_update(jid, status="running", pid=dead.pid)
        with mock.patch.object(agy_bridge, "DEAD_WORKER_GRACE_S", 0):
            snap = agy_bridge.collect_local_monitor_data()
        self.assertEqual(snap["active_jobs"], [])
        self.assertEqual(snap["recent_jobs"][0]["status"], "failed")

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_reports_and_worker_log_are_owner_only(self) -> None:
        path, _ = agy_bridge._save_research_report("j1", "topic", "antigravity", "text")
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        with mock.patch.object(agy_bridge.subprocess, "Popen") as popen:
            popen.return_value.pid = 1
            agy_bridge.spawn_async_job(agy_bridge.job_create("ask", "p"))
        self.assertEqual((self.dir / "worker.log").stat().st_mode & 0o077, 0)


class _Recorder(BaseHTTPRequestHandler):
    seen: list = []
    redirect_to = ""

    def _any(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        type(self).seen.append((self.path, self.headers.get("Authorization"), body))
        if self.path.startswith("/start"):
            self.send_response(302)
            self.send_header("Location", type(self).redirect_to)
        else:
            self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_POST = _any

    def log_message(self, *a) -> None:
        pass


class OutgoingRequestTests(BridgeDirCase):
    def setUp(self) -> None:
        super().setUp()
        self.srv = HTTPServer(("127.0.0.1", 0), _Recorder)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        _Recorder.seen = []
        _Recorder.redirect_to = self.base.replace("127.0.0.1", "localhost") + "/elsewhere"

    def test_mesh_token_does_not_follow_a_redirect(self) -> None:
        res = agy_bridge._http_json(self.base + "/start", headers={"Authorization": "Bearer secret"}, timeout=5)
        self.assertFalse(res["ok"])
        self.assertEqual([p for p, _, _ in _Recorder.seen], ["/start"])

    def test_webhook_does_not_follow_a_redirect_and_payload_is_redacted(self) -> None:
        secret = "ghp_" + "B" * 30
        agy_bridge.WEBHOOKS_FILE.write_text(json.dumps({"default": "inbox", "routines": {"inbox": {"url": self.base + "/start"}}}), encoding="utf-8")
        with mock.patch.object(agy_bridge, "_validate_webhook_url", return_value=None), \
             mock.patch.object(agy_bridge, "_resolve_webhook_secrets", return_value=("", "bearer-secret")):
            res = agy_bridge.send_grokbot_webhook(title=f"t {secret}", summary="s", payload={"note": secret})
        self.assertFalse(res["ok"])
        self.assertEqual([p for p, _, _ in _Recorder.seen], ["/start"])
        self.assertNotIn(secret.encode(), _Recorder.seen[0][2])

    def test_moving_a_webhook_to_a_new_host_drops_the_old_secret(self) -> None:
        with mock.patch.object(agy_bridge, "_validate_webhook_url", return_value=None):
            agy_bridge.save_webhook_routine("inbox", "https://old.example/a", bearer_token="old-secret")
            agy_bridge.save_webhook_routine("inbox", "https://old.example/b")
            self.assertEqual(agy_bridge._resolve_webhook_secrets("inbox", {})[1], "old-secret")
            agy_bridge.save_webhook_routine("inbox", "https://new.example/a")
        self.assertEqual(agy_bridge._resolve_webhook_secrets("inbox", {}), ("", ""))


class HttpServerTests(BridgeDirCase):
    def setUp(self) -> None:
        super().setUp()
        self.srv = antigravity_mcp.BridgeHTTPServer(("127.0.0.1", 0), antigravity_mcp.make_handler(TOKEN))
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        quiet = mock.patch.object(sys, "stderr", io.StringIO())
        quiet.start()
        self.addCleanup(quiet.stop)

    def request(self, method: str, path: str, body: bytes = None, **headers: str):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        self.addCleanup(c.close)
        hdrs = {"Authorization": f"Bearer {TOKEN}"}
        hdrs.update({k.replace("_", "-"): v for k, v in headers.items()})
        c.request(method, path, body=body, headers=hdrs)
        r = c.getresponse()
        return r.status, r.read()

    def raw(self, data: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.srv.server_port), timeout=10) as s:
            s.sendall(data)
            out = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    return out
                out += chunk

    def test_connections_are_bounded(self) -> None:
        with mock.patch.object(self.srv, "_slots", threading.BoundedSemaphore(2)):
            held = [socket.create_connection(("127.0.0.1", self.srv.server_port), timeout=5) for _ in range(2)]
            time.sleep(0.3)
            try:
                self.assertIn(b"503", self.raw(b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n").split(b"\r\n")[0])
            finally:
                for s in held:
                    s.close()
            time.sleep(0.3)
            self.assertEqual(self.request("GET", "/health")[0], 200)

    def test_refused_client_reads_the_503_and_not_a_reset(self) -> None:
        real = self.srv.process_request

        def late(request, client_address) -> None:
            time.sleep(0.1)  # the whole request has arrived before the server refuses it
            real(request, client_address)

        slots = threading.BoundedSemaphore(1)
        slots.acquire()
        with mock.patch.object(self.srv, "_slots", slots), mock.patch.object(self.srv, "process_request", late):
            with socket.create_connection(("127.0.0.1", self.srv.server_port), timeout=5) as s:
                s.sendall(b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n")
                self.assertIn(b"503", s.recv(100))
                time.sleep(0.3)
                # recv() reports a reset on macOS and Windows, but not on Linux; this flag shows it everywhere.
                self.assertEqual(s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR), 0)

    def test_silent_connection_is_dropped(self) -> None:
        with mock.patch.object(self.srv.RequestHandlerClass, "timeout", 0.3):
            with socket.create_connection(("127.0.0.1", self.srv.server_port), timeout=5) as s:
                s.sendall(b"GET /health HTTP/1.1\r\n")
                self.assertEqual(s.recv(100), b"")

    def test_non_ascii_token_is_a_normal_rejection(self) -> None:
        self.assertIn(b" 403 ", self.raw(b"POST /mcp HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer caf\xe9\r\nContent-Length: 2\r\n\r\n{}"))

    def test_wrong_guesses_under_your_address_do_not_lock_you_out(self) -> None:
        for _ in range(16):
            code, _ = self.request("GET", "/v1/snapshot", Authorization="Bearer wrong", CF_Connecting_IP="203.0.113.9")
        self.assertEqual(code, 429)
        self.assertEqual(self.request("GET", "/v1/snapshot", CF_Connecting_IP="203.0.113.9")[0], 200)

    def test_bad_numbers_get_a_400(self) -> None:
        self.assertEqual(self.request("GET", "/v1/snapshot?event_limit=abc")[0], 400)
        with mock.patch.object(agy_bridge, "run_multimodal") as run:
            self.assertEqual(self.request("POST", "/v1/multimodal", b'{"prompt":"x","timeout":"soon"}')[0], 400)
        run.assert_not_called()

    def test_negative_chunk_size_is_rejected(self) -> None:
        out = self.raw(
            f"POST /mcp HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\n".encode()
        )
        self.assertIn(b" 400 ", out)

    def test_odd_json_rpc_gets_an_error_not_a_dropped_connection(self) -> None:
        code, body = self.request("POST", "/mcp", b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":[1]}')
        self.assertEqual((code, json.loads(body)["error"]["code"]), (200, -32602))

    def test_full_sse_queue_does_not_block_the_caller(self) -> None:
        q = mock.Mock()
        q.put.side_effect = antigravity_mcp.queue.Full
        with antigravity_mcp.SSE_SESSIONS_LOCK:
            antigravity_mcp.SSE_SESSIONS["s1"] = q
        code, _ = self.request("POST", "/messages?sessionId=s1", b'{"jsonrpc":"2.0","id":1,"method":"ping"}')
        self.assertEqual(code, 503)
        self.assertIsNotNone(q.put.call_args.kwargs.get("timeout"))
        self.assertNotIn("s1", antigravity_mcp.SSE_SESSIONS)

    def test_client_that_vanishes_during_stream_setup_gives_its_slot_back(self) -> None:
        handler_cls = self.srv.RequestHandlerClass
        real = handler_cls.end_headers
        with mock.patch.object(handler_cls, "end_headers", side_effect=BrokenPipeError):
            for _ in range(24):
                try:
                    self.request("GET", "/sse")
                except Exception:
                    pass
        self.assertIs(handler_cls.end_headers, real)
        s = socket.create_connection(("127.0.0.1", self.srv.server_port), timeout=5)
        self.addCleanup(s.close)
        s.sendall(f"GET /sse HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n\r\n".encode())
        self.assertIn(b" 200 ", s.recv(200))


class StdioTests(unittest.TestCase):
    def test_servers_answer_bad_input_and_keep_running(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = {**os.environ, "HOME": td, "USERPROFILE": td, "ANTIGRAVITY_BRIDGE_DIR": td, "CORTEX_DIR": td}
            for script in ("antigravity_mcp.py", "grokbot_mcp.py"):
                with self.subTest(script=script):
                    proc = subprocess.run(
                        [sys.executable, "-B", str(SCRIPTS_DIR / script)],
                        input=b'{broken\n42\n[]\n{"jsonrpc":"2.0","id":7,"method":"ping"}\n',
                        capture_output=True, timeout=60, env=env,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr[-400:])
                    out = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
                    self.assertEqual([m.get("error", {}).get("code") for m in out], [-32700, -32600, -32600, None])
                    self.assertEqual(out[-1]["id"], 7)


class SupervisorTests(unittest.TestCase):
    def test_a_child_that_keeps_failing_is_retried_less_and_less_often(self) -> None:
        waits = [bridge_supervisor.restart_delay(n) for n in range(0, 12)]
        self.assertEqual(waits, sorted(waits))
        self.assertLessEqual(waits[1], 5)
        self.assertEqual(waits[-1], 300)

    def test_oversized_log_is_rotated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.log"
            p.write_bytes(b"x" * 2000)
            with bridge_supervisor.open_log(p, max_bytes=1000) as fh:
                fh.write("new\n")
            self.assertEqual(p.read_text(encoding="utf-8"), "new\n")
            self.assertEqual((Path(td) / "a.log.1").stat().st_size, 2000)

    def test_missing_binary_does_not_stop_the_supervisor(self) -> None:
        c = bridge_supervisor.Child("x", Path(os.devnull))
        with mock.patch.object(bridge_supervisor, "_log"):
            c.ensure([os.path.join(os.sep, "no", "such", "binary")], dict(os.environ), now=100.0)
        self.assertIsNone(c.proc)
        self.assertGreater(c.next_start, 100.0)


class XVaultTests(unittest.TestCase):
    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.dir = Path(td.name)
        self.db = self.dir / "x.db"
        self.vault = self.dir / "vault"
        env = mock.patch.dict(os.environ, {"X_RESEARCH_CONFIG": str(self.dir / "cfg.json"), "X_RESEARCH_VAULT_DIR": str(self.vault)})
        env.start()
        self.addCleanup(env.stop)
        for k in ("X_RESEARCH_DB", "X_RESEARCH_HANDLE", "X_RESEARCH_USER_ID"):
            os.environ.pop(k, None)

    def ingest(self, **kw):
        return x_research.ingest_batch(db_override=self.db, vault_override=self.vault, **{"hydrate": "none", **kw})

    def state(self, tid: str) -> int:
        conn = x_research.open_db(self.db)
        try:
            return conn.execute("SELECT hydrated FROM items WHERE tweet_id = ?", (tid,)).fetchone()[0]
        finally:
            conn.close()

    def test_rate_limit_or_outage_does_not_give_up_on_a_post(self) -> None:
        self.ingest(tweet_ids=["1000001", "1000002", "1000003"])
        errs = {"1000001": "http_429", "1000002": "<urlopen error timed out>", "1000003": "http_404"}
        with mock.patch.object(x_research, "fetch_fxtwitter_status", side_effect=lambda t, **k: (None, errs[t])):
            res = x_research.hydrate_pending(db_override=self.db, vault_override=self.vault)
        self.assertEqual([self.state(t) for t in errs], [0, 0, 2])
        self.assertEqual((res["failed"], res["deferred"]), (1, 2))
        self.assertEqual(res["needs_fallback_ids"], ["1000003"])

    def test_a_post_that_always_errors_is_dropped_in_the_end(self) -> None:
        self.ingest(tweet_ids=["1000001"])
        with mock.patch.object(x_research, "fetch_fxtwitter_status", return_value=(None, "http_500")):
            for _ in range(6):
                x_research.hydrate_pending(db_override=self.db, vault_override=self.vault)
        self.assertEqual(self.state("1000001"), 2)

    def test_background_hydrator_command_is_accepted(self) -> None:
        with mock.patch.object(x_research.subprocess, "Popen") as popen:
            x_research._spawn_background_hydrator(self.db, self.vault)
        argv = popen.call_args.args[0][2:]
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(x_research.main(argv), 0)

    def test_only_one_background_hydrator_runs(self) -> None:
        with x_research.hydrator_lock(self.db) as first, x_research.hydrator_lock(self.db) as second:
            self.assertTrue(first)
            self.assertFalse(second)
        with x_research.hydrator_lock(self.db) as again:
            self.assertTrue(again)

    def test_accented_and_japanese_words_are_searched(self) -> None:
        self.ingest(items=[
            {"tweet_id": "1000001", "text": "Über café 日本語 model"},
            {"tweet_id": "1000002", "text": "plain words"},
        ])
        for q in ("café", "日本語"):
            hits = x_research.search_items(query=q, db_override=self.db)
            self.assertEqual([i["tweet_id"] for i in hits["results"]], ["1000001"], q)

    def test_millisecond_timestamp_does_not_abort_the_batch(self) -> None:
        self.assertEqual(x_research.parse_created_at("1765214682000")[1], 1765214682)
        self.assertEqual(x_research.parse_created_at("9" * 30)[1], 0)

    def test_setting_one_config_value_keeps_the_other(self) -> None:
        with mock.patch("sys.stdout", io.StringIO()):
            x_research.main(["configure", "--handle", "someone"])
            x_research.main(["configure", "--user-id", "42"])
        cfg = x_research.load_config()
        self.assertEqual((cfg["owner_handle"], str(cfg["owner_user_id"])), ("someone", "42"))

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_vault_database_is_owner_only(self) -> None:
        x_research.open_db(self.db).close()
        self.assertEqual(self.db.stat().st_mode & 0o077, 0)

    def test_unchanged_months_are_not_rewritten(self) -> None:
        self.ingest(items=[{"tweet_id": "1000001", "text": "a", "created_at": "2026-01-02T00:00:00Z"},
                           {"tweet_id": "1000002", "text": "b", "created_at": "2026-02-02T00:00:00Z"}])
        x_research.export_vault(db_override=self.db, vault_override=self.vault)
        old = self.vault / "Monthly" / "2026-01.md"
        os.utime(old, (1, 1))
        x_research.triage_items(tweet_ids=["1000002"], action_status="actioned", db_override=self.db, vault_override=self.vault)
        self.assertEqual(old.stat().st_mtime, 1)
        self.assertIn("actioned", (self.vault / "Monthly" / "2026-02.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
