#!/usr/bin/env python3
"""Peer-sync tests for life_sync.py (hermetic: temp home, in-process fake mesh peer, no network)."""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

# Point every home-relative path at a throwaway directory BEFORE importing the plugin modules.
_TMP_HOME = tempfile.mkdtemp(prefix="life-os-sync-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ.setdefault("LIFE_OS_DATA_DIR", os.path.join(_TMP_HOME, "data"))
os.environ.setdefault("LIFE_OS_HOST", "testhost")

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import life_mcp as lm  # noqa: E402
import life_sync as ls  # noqa: E402

DAEMON_MAX_FILE_BYTES = 5 * 1024 * 1024  # mirrors peer_daemon.MAX_FILE_BYTES


class FakePeer:
    """In-process stand-in for the peer-mesh daemon plus the peer's own life_sync.py.

    /v1/file/write and /v1/file/read behave like the daemon (HTTP 200 with {"ok": false} over the size
    cap); /v1/exec runs life_sync.main() in-process with the argv taken from the command line.
    """

    def __init__(self) -> None:
        self.calls: List[str] = []
        self.commands: List[str] = []
        self.bytes_in = 0

    def handle(self, endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.calls.append(endpoint)
        self.bytes_in += len(json.dumps(payload))
        if endpoint == "/v1/file/write":
            if payload.get("base64") is not None:
                raw = base64.b64decode(payload["base64"])
            else:
                raw = str(payload.get("content") or "").encode("utf-8")
            if len(raw) > DAEMON_MAX_FILE_BYTES:
                return {"ok": False, "error": f"payload too large ({len(raw)} bytes > {DAEMON_MAX_FILE_BYTES} limit)"}
            Path(payload["path"]).write_bytes(raw)
            return {"ok": True, "path": payload["path"], "bytes": len(raw)}
        if endpoint == "/v1/file/read":
            p = Path(payload["path"])
            if not p.exists():
                return {"ok": False, "error": f"file not found: {p}"}
            data = p.read_bytes()
            if len(data) > DAEMON_MAX_FILE_BYTES:
                return {"ok": False, "error": "file too large"}
            if payload.get("base64"):
                return {"ok": True, "size": len(data), "base64": base64.b64encode(data).decode("ascii")}
            return {"ok": True, "size": len(data), "content": data.decode("utf-8", errors="replace")}
        if endpoint == "/v1/exec":
            return self.run_command(payload["command"])
        raise AssertionError(f"unexpected endpoint {endpoint}")

    def run_command(self, command: str) -> Dict[str, Any]:
        self.commands.append(command)
        argv = shlex.split(command)
        if "-c" in argv:  # temp-file cleanup one-liner
            for p in argv[argv.index("-c") + 2 :]:
                Path(p).unlink(missing_ok=True)
            return {"ok": True, "returncode": 0, "stdout": "", "stderr": ""}
        script_at = next(i for i, a in enumerate(argv) if a.endswith("life_sync.py"))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["life_sync.py"] + argv[script_at + 1 :]):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    rc = ls.main()
                except SystemExit as exc:
                    rc = exc.code if isinstance(exc.code, int) else 1
        rc = int(rc or 0)
        return {"ok": rc == 0, "returncode": rc, "stdout": out.getvalue()[:100000], "stderr": err.getvalue()[:32000]}


class _SyncCase(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="sync-", dir=_TMP_HOME))
        self.local_dir = root / "local"
        self.remote_dir = root / "remote"
        mesh = root / "mesh"
        mesh.mkdir()
        peers_file = mesh / "peers.json"
        peers_file.write_text(
            json.dumps(
                {
                    "self": "alpha",
                    "peers": {
                        "alpha": {"url": "https://alpha.example.ts.net:8443"},
                        "beta": {
                            "url": "https://beta.example.ts.net:8443",
                            "os": "linux",
                            "cortex_dir": str(self.remote_dir),
                            "plugins_dir": str(PLUGIN_ROOT.parent),
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        self.peer = FakePeer()
        for patcher in (
            mock.patch.object(ls, "PEERS_FILE", peers_file),
            mock.patch.dict(os.environ, {"PEER_MESH_TOKEN": "test-mesh-credential"}),
            mock.patch.object(ls, "_mesh_call", side_effect=self._mesh_call),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        lm.init_db(self.local_dir).close()
        lm.init_db(self.remote_dir).close()

    def _mesh_call(self, peer_url, token, endpoint, payload, self_peer="", timeout=45):
        return self.peer.handle(endpoint, payload)

    def _add_action(self, data_dir: Path, slug: str, title: str = "", updated_at: str = "2026-01-02T03:04:05Z") -> None:
        conn = lm.init_db(data_dir)
        conn.execute(
            "INSERT INTO action_items(slug, title, created_at, updated_at) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(slug) DO UPDATE SET title=excluded.title, updated_at=excluded.updated_at",
            (slug, title or slug, updated_at, updated_at),
        )
        conn.commit()
        conn.close()

    def _add_mail(self, data_dir: Path, external_id: str, body: str = "hello", raw_meta: str = "{}") -> None:
        conn = lm.init_db(data_dir)
        conn.execute(
            """
            INSERT INTO correspondence_index(source, external_id, timestamp, sender_or_owner, title_or_subject,
                snippet_or_body, category, triage_status, raw_meta_json, updated_at)
            VALUES('gmail', ?, '2026-01-02T03:04:05Z', 'someone@example.com', 'subject', ?, 'action_required', 'new', ?,
                   '2026-01-02T03:04:05Z')
            """,
            (external_id, body, raw_meta),
        )
        conn.commit()
        conn.close()

    def _slugs(self, data_dir: Path) -> List[str]:
        conn = lm.init_db(data_dir)
        try:
            return sorted(r["slug"] for r in conn.execute("SELECT slug FROM action_items").fetchall())
        finally:
            conn.close()

    def _peer_sync_state(self) -> Dict[str, Any]:
        conn = lm.init_db(self.local_dir)
        try:
            row = conn.execute("SELECT * FROM sync_state WHERE source = 'peer_sync'").fetchone()
            return dict(row) if row else {}
        finally:
            conn.close()


class SilentFailureTests(_SyncCase):
    """COR-9: a refused or lost upload must fail the sync instead of recording a one-way exchange as ok."""

    def test_two_way_sync_reports_ok(self) -> None:
        self._add_action(self.local_dir, "from-alpha")
        self._add_action(self.remote_dir, "from-beta")
        res = ls.sync_with_peer(self.local_dir)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self._slugs(self.local_dir), ["from-alpha", "from-beta"])
        self.assertEqual(self._slugs(self.remote_dir), ["from-alpha", "from-beta"])
        state = self._peer_sync_state()
        self.assertEqual((state["last_status"], state["cursor"], state["last_error"]), ("ok", "beta", ""))
        self.assertEqual(list(self.remote_dir.glob(".life_sync_*")), [], "remote temp files must be cleaned up")

    def test_refused_write_fails_the_sync_and_is_recorded(self) -> None:
        self._add_action(self.local_dir, "from-alpha")
        self._add_action(self.remote_dir, "from-beta")
        refused = {"ok": False, "error": "payload too large (6000000 bytes > 5242880 limit)"}
        real = self.peer.handle
        with mock.patch.object(self.peer, "handle", side_effect=lambda ep, pl: refused if ep == "/v1/file/write" else real(ep, pl)):
            res = ls.sync_with_peer(self.local_dir)
        self.assertFalse(res["ok"])
        self.assertIn("payload too large", res["error"])
        self.assertEqual(self._slugs(self.local_dir), ["from-alpha"], "a failed sync must not merge one-way")
        state = self._peer_sync_state()
        self.assertEqual(state["last_status"], "error")
        self.assertIn("payload too large", state["last_error"])

    def test_merge_from_missing_file_exits_non_zero(self) -> None:
        missing = self.remote_dir / "never-written.json"
        out_file = self.remote_dir / "out.json"
        argv = ["life_sync.py", "--data-dir", str(self.remote_dir), "--merge-from", str(missing), "--export-to", str(out_file)]
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(buf):
            rc = ls.main()
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(buf.getvalue())["ok"])
        self.assertFalse(out_file.exists(), "nothing may be exported when the merge input is missing")

    def test_cli_exit_code_reflects_sync_failure(self) -> None:
        with mock.patch.object(ls, "sync_with_peer", return_value={"ok": False, "error": "boom"}):
            with mock.patch.object(sys, "argv", ["life_sync.py", "--data-dir", str(self.local_dir)]):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(ls.main(), 1)

    def test_oversized_raw_meta_is_not_shipped(self) -> None:
        self._add_mail(self.local_dir, "m-big", raw_meta=json.dumps({"blob": "x" * 40000}))
        self._add_mail(self.local_dir, "m-small", raw_meta=json.dumps({"k": "v"}))
        conn = lm.init_db(self.local_dir)
        try:
            rows = {r["external_id"]: r for r in ls.export_bundle(conn)["correspondence_index"]}
        finally:
            conn.close()
        self.assertEqual(rows["m-big"]["raw_meta_json"], "{}")
        self.assertEqual(json.loads(rows["m-small"]["raw_meta_json"]), {"k": "v"})


class IncrementalSyncTests(_SyncCase):
    """PERF-2: only changed rows travel, gzip keeps bundles under the daemon cap, and fewer calls per sync."""

    def setUp(self) -> None:
        super().setUp()
        # No overlap window: rows stamped in the same second as the previous export are not re-sent,
        # which keeps call and row counts deterministic.
        patcher = mock.patch.object(ls, "DELTA_OVERLAP_S", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _sync(self, **kw: Any) -> Dict[str, Any]:
        self.peer.calls.clear()
        self.peer.commands.clear()
        res = ls.sync_with_peer(self.local_dir, **kw)
        self.assertTrue(res["ok"], res)
        return res

    def test_unchanged_second_sync_is_a_single_call(self) -> None:
        for i in range(20):
            self._add_action(self.local_dir, f"alpha-{i}")
            self._add_action(self.remote_dir, f"beta-{i}")
        first = self._sync()
        self.assertEqual(first["mode"], "full")
        self.assertEqual(first["proto"], 2)
        second = self._sync()
        self.assertEqual(second["mode"], "delta")
        self.assertEqual((second["sent_rows"], second["received_rows"]), (0, 0))
        self.assertEqual(self.peer.calls, ["/v1/exec"], "nothing changed: no upload, no download, no cleanup")
        self.assertEqual(list(self.remote_dir.glob(".life_sync_*")), [])

    def test_delta_carries_only_changed_rows_both_ways(self) -> None:
        for i in range(30):
            self._add_action(self.local_dir, f"alpha-{i}")
            self._add_action(self.remote_dir, f"beta-{i}")
        self._sync()
        now = "2099-01-01T00:00:00Z"  # clearly after the mark the first sync stored
        self._add_action(self.local_dir, "alpha-new", updated_at=now)
        self._add_action(self.remote_dir, "beta-new", updated_at=now)
        self._add_action(self.remote_dir, "alpha-3", title="renamed on beta", updated_at=now)
        res = self._sync()
        self.assertEqual(res["mode"], "delta")
        self.assertEqual(res["sent_rows"], 1)
        self.assertEqual(res["received_rows"], 2, "beta-new and the rename; alpha-new is not echoed back")
        self.assertEqual(self._slugs(self.local_dir), self._slugs(self.remote_dir))
        self.assertIn("alpha-new", self._slugs(self.remote_dir))
        conn = lm.init_db(self.local_dir)
        try:
            title = conn.execute("SELECT title FROM action_items WHERE slug = 'alpha-3'").fetchone()["title"]
        finally:
            conn.close()
        self.assertEqual(title, "renamed on beta")
        self.assertEqual(list(self.remote_dir.glob(".life_sync_*")), [], "remote temp files must be cleaned up")

    def test_bundle_over_the_daemon_cap_syncs_compressed(self) -> None:
        body = "Quarterly statement attached, nothing to do. " * 40
        for i in range(400):
            self._add_mail(self.local_dir, f"m-{i}", body=body, raw_meta=json.dumps({"headers": body * 8}))
        conn = lm.init_db(self.local_dir)
        try:
            plain = len(json.dumps(ls.export_bundle(conn), ensure_ascii=False).encode("utf-8"))
        finally:
            conn.close()
        self.assertGreater(plain, DAEMON_MAX_FILE_BYTES, "fixture must exceed the uncompressed limit")
        res = self._sync()
        self.assertGreaterEqual(res["sent_rows"], 400)
        conn = lm.init_db(self.remote_dir)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM correspondence_index").fetchone()[0], 400)
        finally:
            conn.close()

    def test_capped_delta_resumes_where_it_stopped(self) -> None:
        self._sync()
        spec = ls._EXPORT_SPECS["action_items"]
        with mock.patch.dict(ls._EXPORT_SPECS, {"action_items": spec[:5] + (5,)}):
            for i in range(12):
                self._add_action(self.local_dir, f"later-{i:02d}", updated_at=f"2099-01-01T00:00:{i:02d}Z")
            sent = [self._sync()["sent_rows"] for _ in range(3)]
        self.assertEqual(sent, [5, 5, 2])
        self.assertEqual(self._slugs(self.remote_dir), [f"later-{i:02d}" for i in range(12)])

    def test_full_resync_interval(self) -> None:
        self._sync()
        with mock.patch.dict(os.environ, {"LIFE_OS_PEER_FULL_SYNC_HOURS": "0"}):
            self.assertEqual(self._sync()["mode"], "full")
        self.assertEqual(self._sync()["mode"], "delta")
        self.assertEqual(self._sync(full=True)["mode"], "full")

    def test_legacy_peer_gets_plain_json_and_is_remembered(self) -> None:
        self._add_action(self.local_dir, "from-alpha")
        self._add_action(self.remote_dir, "from-beta")
        writes: List[Dict[str, Any]] = []
        real_handle, real_run = self.peer.handle, self.peer.run_command

        def legacy_handle(endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
            if endpoint == "/v1/file/write":
                writes.append(payload)
            return real_handle(endpoint, payload)

        def legacy_run(command: str) -> Dict[str, Any]:
            if "--sync-proto" in command or "--since" in command:
                self.peer.commands.append(command)
                return {"ok": False, "returncode": 2, "stdout": "", "stderr": "life_sync.py: error: unrecognized arguments: --sync-proto 2"}
            return real_run(command)

        with mock.patch.object(self.peer, "handle", side_effect=legacy_handle), mock.patch.object(self.peer, "run_command", side_effect=legacy_run):
            first = self._sync()
            self.assertEqual(first["proto"], 1)
            self.assertEqual(self._slugs(self.local_dir), ["from-alpha", "from-beta"])
            self.assertEqual(self._slugs(self.remote_dir), ["from-alpha", "from-beta"])
            self.assertIn("content", writes[-1], "legacy peers read the staged bundle as plain JSON")
            self.assertEqual(list(self.remote_dir.glob(".life_sync_*")), [])
            second = self._sync()
            self.assertEqual(second["proto"], 1)
            self.assertFalse(any("--sync-proto" in c for c in self.peer.commands), "no re-probe within a day")

    def test_old_initiator_still_gets_a_full_plain_bundle(self) -> None:
        self._add_action(self.remote_dir, "from-beta")
        out_file = self.remote_dir / "legacy-out.json"
        argv = ["life_sync.py", "--data-dir", str(self.remote_dir), "--export-to", str(out_file)]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ls.main(), 0)
        bundle = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertEqual([a["slug"] for a in bundle["action_items"]], ["from-beta"])
        self.assertNotIn("peer_sync_marks", bundle)


class HistoryMergeTests(_SyncCase):
    """COR-32: action_events and briefing_snapshots are exported, so they must merge, exactly once."""

    def _history(self, data_dir: Path) -> Dict[str, List[tuple]]:
        conn = lm.init_db(data_dir)
        try:
            return {
                "events": sorted(tuple(r) for r in conn.execute("SELECT action_slug, event_type, detail, created_at FROM action_events")),
                "briefings": sorted(tuple(r) for r in conn.execute("SELECT generated_at, host, summary_md FROM briefing_snapshots")),
            }
        finally:
            conn.close()

    def _add_history(self, data_dir: Path, host: str) -> None:
        conn = lm.init_db(data_dir)
        conn.execute(
            "INSERT INTO action_events(action_slug, event_type, detail, created_at) VALUES(?, 'note', ?, '2026-01-02T03:04:05Z')",
            (f"task-{host}", f"seen on {host}"),
        )
        conn.execute(
            "INSERT INTO briefing_snapshots(generated_at, host, summary_md) VALUES('2026-01-02T03:04:05Z', ?, ?)",
            (host, f"briefing from {host}"),
        )
        conn.commit()
        conn.close()

    def test_histories_merge_both_ways_without_duplicates(self) -> None:
        self._add_history(self.local_dir, "alpha")
        self._add_history(self.remote_dir, "beta")
        res = ls.sync_with_peer(self.local_dir)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["local_merged"]["events_merged"], 1)
        self.assertEqual(res["local_merged"]["briefings_merged"], 1)
        self.assertEqual(self._history(self.local_dir), self._history(self.remote_dir))
        self.assertEqual(len(self._history(self.local_dir)["events"]), 2)
        for _ in range(2):
            self.assertTrue(ls.sync_with_peer(self.local_dir, full=True)["ok"])
        self.assertEqual(len(self._history(self.local_dir)["events"]), 2, "re-syncing must not duplicate events")
        self.assertEqual(len(self._history(self.remote_dir)["briefings"]), 2, "re-syncing must not duplicate briefings")


class MeshTransportTests(unittest.TestCase):
    """PERF-2: the calls of one sync share one keep-alive connection; HTTP errors still raise."""

    def setUp(self) -> None:
        import http.server
        import threading

        self.connections = 0
        test = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self) -> None:
                test.connections += 1
                super().setup()

            def log_message(self, *args: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
                code = 500 if self.path == "/v1/boom" else 200
                raw = json.dumps({"ok": code == 200, "echo": body}).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(ls._close_mesh_connections)
        patcher = mock.patch.object(ls.urllib.request, "getproxies", return_value={})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def test_calls_reuse_one_connection(self) -> None:
        for i in range(3):
            res = ls._mesh_call(self.url, "test-mesh-credential", "/v1/file/read", {"n": i}, timeout=5)
            self.assertEqual(res["echo"], {"n": i})
        self.assertEqual(self.connections, 1)
        ls._close_mesh_connections()
        ls._mesh_call(self.url, "test-mesh-credential", "/v1/exec", {"command": "noop"}, timeout=5)
        self.assertEqual(self.connections, 2)

    def test_http_error_raises(self) -> None:
        with self.assertRaises(RuntimeError):
            ls._mesh_call(self.url, "test-mesh-credential", "/v1/boom", {}, timeout=5)


if __name__ == "__main__":
    unittest.main()
