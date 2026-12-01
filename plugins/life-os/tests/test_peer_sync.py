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
                        "alpha": {"url": "https://alpha.example:8443"},
                        "beta": {
                            "url": "https://beta.example:8443",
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


if __name__ == "__main__":
    unittest.main()
