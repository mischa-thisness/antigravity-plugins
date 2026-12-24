#!/usr/bin/env python3
"""Hermetic tests for Bitflux cost, file safety and error handling."""
from __future__ import annotations

import contextlib
import datetime as dt
import http.server
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bitflux_colab as colab  # noqa: E402
import claude_telemetry as claude  # noqa: E402
import cloud_hub_core as core  # noqa: E402
import cloud_hub_mcp as server  # noqa: E402

BQ_ROW = {
    "jobComplete": True,
    "schema": {"fields": [{"name": "mtd_gross_usd"}, {"name": "latest_invoice_month"}]},
    "rows": [{"f": [{"v": "4.5"}, {"v": "202611"}]}],
}


class HubCase(unittest.TestCase):
    """Point every Bitflux path at a temporary home folder."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(os.path.realpath(tmp.name))
        self.hub = self.home / ".config" / "bitflux"
        self.hub.mkdir(parents=True)
        claude_dir = self.home / ".claude"
        paths = {
            core: {
                "HOME": self.home,
                "HUB_CONFIG_DIR": self.hub,
                "LEGACY_HUB_CONFIG_DIR": self.home / ".config" / "colab-cloud-hub",
                "CREDITS_FILE": self.hub / "credits.json",
                "EVENTS_FILE": self.hub / "events.jsonl",
                "SHARED_CACHE_DIR": self.hub / "cache",
                "COLAB_ADC_DIR": self.hub / "colab_adc",
                "GCLOUD_ADC_DIR": self.hub / "gcloud_adc",
                "COLAB_CLI_DIR": self.home / ".config" / "colab-cli",
                "COLAB_LOG_FILE": self.home / ".config" / "colab-cli" / "colab.log",
                "COLAB_SESSIONS_FILE": self.home / ".config" / "colab-cli" / "sessions.json",
                "COLAB_HISTORY_DIR": self.home / ".config" / "colab-cli" / "history",
                "MESH_PEERS_FILE": self.home / "peers.json",
                "MESH_TOKEN_FILE": self.home / "token",
                "_ONE_SHOT": False,
            },
            claude: {
                "HOME": self.home,
                "CLAUDE_CODE_DIR": claude_dir,
                "CLAUDE_DESKTOP_DIR": self.home / "Claude-desktop",
                "CLAUDE_CONFIG_FILE": self.hub / "claude_config.json",
                "CLAUDE_USAGE_CACHE_FILE": self.hub / "claude_usage_cache.json",
            },
        }
        for module, values in paths.items():
            for name, value in values.items():
                patcher = mock.patch.object(module, name, value, create=True)
                patcher.start()
                self.addCleanup(patcher.stop)
        self.forget()
        self.addCleanup(self.forget)

    def forget(self) -> None:
        """What a new process starts with."""
        core._CACHE.clear()
        claude._MEM_CACHE.clear()

    def write_credits(self, cfg: dict) -> None:
        (self.hub / "credits.json").write_text(json.dumps(cfg), encoding="utf-8")


class PollCostTests(HubCase):
    def setUp(self) -> None:
        super().setUp()
        self.write_credits({"gcloud": {"bigquery_billing": {
            "enabled": True, "project_id": "demo-project", "dataset": "billing", "table": "gcp_billing_export_v1_x",
        }}})
        self.gcloud_calls = 0
        self.queries = 0
        self.claude_scans = 0
        self.answer = BQ_ROW

        def run_cmd(cmd, *a, **k):
            self.gcloud_calls += 1
            if "list" in cmd and "auth" in cmd:
                return 0, json.dumps([{"account": "me@example.com", "status": "ACTIVE"}]), ""
            if "print-access-token" in cmd:
                return 0, "x" * 40, ""
            return 0, "{}" if "config" in cmd else "[]", ""

        def query(token, method, url, payload=None, timeout=12):
            self.queries += 1
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

        def scan(force=False):
            self.claude_scans += 1
            return {"ok": True}

        for name, value in {
            "_find_gcloud_bin": lambda: "gcloud", "_run_cmd": run_cmd, "_bq_http_json": query,
            "_detect_active_cloud_processes": lambda: [],
        }.items():
            patcher = mock.patch.object(core, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(claude, "collect_claude_local", scan)
        patcher.start()
        self.addCleanup(patcher.stop)

    def poll(self, *extra: str) -> dict:
        self.forget()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(core._cli_main(["--local-snapshot", "--skip-colab-api", *extra]), 0)
        return json.loads(out.getvalue())

    def test_a_polled_peer_does_not_query_bigquery_every_time(self) -> None:
        first = self.poll()
        self.assertEqual(first["gcloud"]["bigquery_billing"]["mtd_gross_usd"], 4.5)
        calls, queries = self.gcloud_calls, self.queries
        self.assertGreater(queries, 0)
        for _ in range(3):
            again = self.poll()
        self.assertEqual(again["gcloud"]["bigquery_billing"]["mtd_gross_usd"], 4.5)
        self.assertEqual((self.gcloud_calls, self.queries, self.claude_scans), (calls, queries, 1))

    def test_bigquery_answer_outlives_the_other_cached_results(self) -> None:
        self.poll()
        calls, queries = self.gcloud_calls, self.queries
        with mock.patch.object(core.time, "time", return_value=core.time.time() + 300):
            self.poll()
        self.assertGreater(self.gcloud_calls, calls)
        self.assertEqual(self.queries, queries)

    def test_refresh_button_still_gets_new_numbers(self) -> None:
        self.poll()
        queries = self.queries
        self.poll("--fresh")
        self.assertEqual(self.queries, queries * 2)

    def test_new_billing_settings_take_effect_at_once(self) -> None:
        self.poll()
        queries = self.queries
        core.save_credits_config({"gcloud": {"bigquery_billing": {"dataset": "other"}}}, sync_peer=False)
        self.poll()
        self.assertEqual(self.queries, queries * 2)

    def test_failed_query_is_tried_again_after_two_minutes(self) -> None:
        self.answer = RuntimeError("temporary")
        self.assertEqual(self.poll()["gcloud"]["bigquery_billing"]["status"], "error")
        self.answer = BQ_ROW
        self.assertEqual(self.poll()["gcloud"]["bigquery_billing"]["status"], "error")
        with mock.patch.object(core.time, "time", return_value=core.time.time() + 130):
            self.assertEqual(self.poll()["gcloud"]["bigquery_billing"]["status"], "live")

    def test_only_a_forced_snapshot_asks_peers_for_new_numbers(self) -> None:
        sent = []

        def mesh(meta, token, method, path, payload=None, **k):
            sent.append(payload["command"])
            return {"ok": True, "returncode": 0, "stdout": "{}"}

        with mock.patch.object(core, "_mesh_http", mesh), \
                mock.patch.object(core, "_is_peer_reachable", return_value=(True, "")):
            core._fetch_peer_snapshot("b", {"os": "linux"}, "t", "a")
            core._fetch_peer_snapshot("b", {"os": "linux"}, "t", "a", force=True)
        self.assertNotIn("--fresh", sent[0])
        self.assertIn("--fresh", sent[1])


class HttpTests(HubCase):
    def serve(self, routes) -> str:
        seen = self.seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                seen.append((self.path, self.headers.get("Authorization")))
                status, headers, body = routes[self.path]
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *a) -> None:
                pass

        httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return f"http://127.0.0.1:{httpd.server_port}"

    def test_tokens_do_not_follow_redirects(self) -> None:
        base = self.serve({"/v1/x": (302, {"Location": "/elsewhere"}, b""), "/elsewhere": (200, {}, b"{}")})
        with self.assertRaises(urllib.error.HTTPError):
            core._mesh_http({"url": base}, "secret", "GET", "/v1/x")
        with self.assertRaises(urllib.error.HTTPError):
            core._bq_http_json("secret", "GET", base + "/v1/x")
        with mock.patch.object(claude, "CLAUDE_OAUTH_USAGE_URL", base + "/v1/x"), \
                mock.patch.object(claude, "_load_claude_oauth_credential_record", return_value={"accessToken": "secret"}):
            self.assertEqual(claude.probe_claude_oauth_usage({})["status"], "error")
        self.assertEqual([p for p, _ in self.seen], ["/v1/x"] * 3)

    def test_unfinished_bigquery_job_is_not_an_empty_bill(self) -> None:
        base = self.serve({"/q": (200, {}, b'{"jobComplete": false}')})
        with self.assertRaises(TimeoutError):
            core._bq_http_json("t", "GET", base + "/q")

    def test_claude_usage_errors_are_not_retried_on_every_poll(self) -> None:
        base = self.serve({"/u": (401, {}, b"")})
        creds = {"accessToken": "old"}
        with mock.patch.object(claude, "CLAUDE_OAUTH_USAGE_URL", base + "/u"), \
                mock.patch.object(claude, "_load_claude_oauth_credential_record", lambda: creds):
            for _ in range(3):
                self.assertEqual(claude.probe_claude_oauth_usage({})["status"], "token_expired")
            self.assertEqual(len(self.seen), 1)
            creds["accessToken"] = "renewed"  # Claude Code signed in again
            claude.probe_claude_oauth_usage({})
        self.assertEqual(len(self.seen), 2)
        self.assertNotIn("renewed", (self.hub / "claude_usage_cache.json").read_text(encoding="utf-8"))


class SettingsFileTests(HubCase):
    def test_damaged_settings_are_not_replaced_with_defaults(self) -> None:
        broken = '{"colab": {"plan_name": "Mine"'
        (self.hub / "credits.json").write_text(broken, encoding="utf-8")
        res = core.save_credits_config({"colab": {"cu_usd_rate": 0.2}}, sync_peer=False)
        self.assertFalse(res["ok"])
        self.assertIn("credits.json", res["error"])
        self.assertEqual((self.hub / "credits.json").read_text(encoding="utf-8"), broken)

    def test_damaged_settings_are_not_sent_to_peers(self) -> None:
        (self.hub / "credits.json").write_text("{", encoding="utf-8")
        (self.home / "peers.json").write_text(json.dumps(
            {"self": "a", "peers": {"b": {"os": "linux", "url": "http://127.0.0.1:9", "home": "/h"}}}), encoding="utf-8")
        (self.home / "token").write_text("t", encoding="utf-8")
        written = []
        with mock.patch.object(core, "_mesh_http", lambda m, t, method, path, payload=None, **k: written.append(payload) or {"ok": True}), \
                mock.patch.object(core, "_is_peer_reachable", return_value=(True, "")):
            res = core.sync_tri_ultra_to_peer("b")
        self.assertFalse([p for p in written if str(p.get("path", "")).endswith("credits.json")])
        self.assertIn("credits.json", " ".join(res["peers"]["b"]["errors"]))

    def test_interrupted_save_keeps_the_old_file(self) -> None:
        self.write_credits({"colab": {"plan_name": "Mine"}})
        with mock.patch.object(core.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                core.save_credits_config({"colab": {"plan_name": "New"}}, sync_peer=False)
        self.assertEqual(core.load_credits_config()["colab"]["plan_name"], "Mine")
        self.assertEqual([p.name for p in self.hub.iterdir()], ["credits.json"])

    def test_claude_settings_that_were_not_saved_are_reported(self) -> None:
        blocked = self.home / "file"
        blocked.write_text("", encoding="utf-8")
        with mock.patch.object(claude, "CLAUDE_CONFIG_FILE", blocked / "claude_config.json"):
            res = claude.save_claude_config({"plan_tier": "pro"})
        self.assertFalse(res["ok"])

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_credential_copies_are_never_readable_by_others(self) -> None:
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        target = self.hub / "colab_adc" / "primary.json"
        modes = []
        real_replace = os.replace

        def replace(src, dst):
            modes.append(os.stat(src).st_mode & 0o777)
            real_replace(src, dst)

        with mock.patch.object(core.os, "replace", replace):
            core.write_private_file(target, b"{}")
        self.assertEqual(modes, [0o600])
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)


class LogReaderTests(HubCase):
    def setUp(self) -> None:
        super().setUp()
        self.logs = self.home / "Projects" / "demo" / "logs"
        self.logs.mkdir(parents=True)
        (self.logs / "run.log").write_text("hello\n", encoding="utf-8")

    def read(self, path) -> dict:
        return core.get_run_log("", str(path))

    def test_project_log_can_be_read(self) -> None:
        self.assertEqual(self.read(self.logs / "run.log").get("lines"), ["hello"])

    def test_folder_name_alone_does_not_open_other_places(self) -> None:
        other = self.home / "elsewhere" / "projects" / "x"
        other.mkdir(parents=True)
        (other / "a.log").write_text("private\n", encoding="utf-8")
        self.assertFalse(self.read(other / "a.log")["ok"])
        self.assertFalse(self.read(self.logs / ".." / ".." / ".." / "elsewhere" / "projects" / "x" / "a.log")["ok"])
        self.write_credits({"watched_logs": [str(other / "a.log")]})
        self.assertTrue(self.read(other / "a.log")["ok"])

    def test_links_to_other_files_are_refused(self) -> None:
        private = self.home / "private.txt"
        private.write_text("private\n", encoding="utf-8")
        hard = self.logs / "hard.log"
        soft = self.logs / "soft.log"
        try:
            os.link(private, hard)
            os.symlink(private, soft)
        except (OSError, NotImplementedError):
            self.skipTest("this system does not allow links here")
        self.assertFalse(self.read(hard)["ok"])
        self.assertFalse(self.read(soft)["ok"])


class PeerCommandTests(HubCase):
    def command(self, os_name: str, call) -> str:
        (self.home / "peers.json").write_text(json.dumps(
            {"self": "a", "peers": {"b": {"os": os_name, "url": "http://127.0.0.1:9"}}}), encoding="utf-8")
        (self.home / "token").write_text("t", encoding="utf-8")
        sent = []

        def mesh(meta, token, method, path, payload=None, **k):
            sent.append(payload["command"])
            return {"ok": True, "returncode": 0, "stdout": '{"ok": true}'}

        with mock.patch.object(core, "_mesh_http", mesh):
            call()
        return sent[0]

    def test_windows_peer_gets_the_path_as_plain_text(self) -> None:
        path = "C:/Projects/$(calc)/it's.log"
        cmd = self.command("windows", lambda: core.get_run_log("b", path))
        self.assertIn("--read-log 'C:/Projects/$(calc)/it''s.log' ", cmd)

    def test_stopping_a_peer_session_uses_its_own_account(self) -> None:
        cmd = self.command("linux", lambda: core.stop_colab_session("s1", host="b", slot="secondary"))
        self.assertIn("--slot 'secondary'", cmd)
        with mock.patch.object(core, "stop_colab_session", return_value={"ok": True}) as stop, \
                contextlib.redirect_stdout(io.StringIO()):
            core._cli_main(["--stop-session", "s1", "--slot", "secondary"])
        self.assertEqual(stop.call_args.kwargs["slot"], "secondary")


class ColabSlotTests(HubCase):
    def test_auto_follows_an_existing_session_to_its_account(self) -> None:
        by_slot = {
            "primary": {"authenticated": True, "balance_cu": 900.0, "sessions": []},
            "secondary": {"authenticated": True, "balance_cu": 5.0, "sessions": [{"name": "render-1"}]},
        }
        for slot in by_slot:
            core.write_private_file(core.COLAB_ADC_DIR / f"{slot}.json", b"{}")
        with mock.patch.object(core, "_find_colab_bin", return_value="colab"), \
                mock.patch.object(core, "collect_colab_local", return_value={"by_slot": by_slot}):
            _, env, _ = colab.build_colab_invocation("auto", ["exec", "-s", "render-1", "-f", "a.py"])
            self.assertEqual(env["BITFLUX_ACTIVE_COLAB_SLOT"], "secondary")
            _, env, _ = colab.build_colab_invocation("auto", ["new", "-s", "other"])
            self.assertEqual(env["BITFLUX_ACTIVE_COLAB_SLOT"], "primary")


class ClaudeScanTests(HubCase):
    def transcript(self, name: str, session: str, ids, tokens: int = 100) -> pathlib.Path:
        folder = self.home / ".claude" / "projects" / "-home-user-Projects-demo"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        path = folder / f"{name}.jsonl"
        path.write_text("".join(json.dumps({
            "sessionId": session, "timestamp": stamp,
            "message": {"id": i, "model": "claude-sonnet-5", "usage": {"input_tokens": tokens, "output_tokens": 1}},
        }) + "\n" for i in ids), encoding="utf-8")
        return path

    def total(self) -> int:
        return claude.scan_claude_local_usage(self.home / ".claude")["windows"]["24h"]["input"]

    def test_resumed_session_is_counted_once(self) -> None:
        self.transcript("first", "s1", ["m1", "m2"])
        self.transcript("resumed", "s2", ["m1", "m2", "m3"])
        self.assertEqual(self.total(), 300)

    def test_unchanged_transcripts_are_not_read_again(self) -> None:
        path = self.transcript("first", "s1", ["m1"])
        self.assertEqual(self.total(), 100)
        with mock.patch.object(claude, "_parse_claude_jsonl_file", wraps=claude._parse_claude_jsonl_file) as parse:
            self.assertEqual(self.total(), 100)
            self.assertEqual(parse.call_count, 0)
            self.transcript("first", "s1", ["m1", "m2"])
            self.assertEqual(self.total(), 200)
            self.assertEqual(parse.call_count, 1)
            path.unlink()
            self.assertEqual(self.total(), 0)


class StdioTests(unittest.TestCase):
    def test_bad_messages_get_an_error_and_the_server_goes_on(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "USERPROFILE": home, "PYTHONDONTWRITEBYTECODE": "1"}
            body = b"{not json"
            ping = b'{"jsonrpc":"2.0","id":7,"method":"ping"}'
            data = (
                b"not json\n[1]\n"
                b'{"jsonrpc":"2.0","id":3,"method":"tools/call","params":[1]}\n'
                + b"Content-Length: %d\r\n\r\n" % len(body) + body
                + b"Content-Length: %d\r\n\r\n" % len(ping) + ping
            )
            res = subprocess.run([sys.executable, str(SCRIPTS_DIR / "cloud_hub_mcp.py")], input=data,
                                 capture_output=True, env=env, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr[-500:])
        replies = re.sub(rb"Content-Length: \d+\r\n\r\n", b"\n", res.stdout).split(b"\n")
        codes = [json.loads(line).get("error", {}).get("code") for line in replies if line.strip()]
        self.assertEqual(codes, [-32700, -32600, -32602, -32700, None])


if __name__ == "__main__":
    unittest.main()
