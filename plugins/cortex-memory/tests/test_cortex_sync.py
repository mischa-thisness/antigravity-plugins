#!/usr/bin/env python3
"""Peer-sync tests for cortex_sync.py (hermetic: temp home, in-process fake mesh peer, no network)."""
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

# Point every home-relative path at a throwaway directory BEFORE importing the plugin module.
_TMP_HOME = tempfile.mkdtemp(prefix="cortex-sync-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ["CORTEX_DIR"] = os.path.join(_TMP_HOME, "cortex")

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cortex_sync as cs  # noqa: E402

DAEMON_MAX_FILE_BYTES = 5 * 1024 * 1024  # mirrors peer_daemon.MAX_FILE_BYTES


class FakePeer:
    """In-process stand-in for the peer-mesh daemon plus the peer's own cortex_sync.py."""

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
        script_at = next(i for i, a in enumerate(argv) if a.endswith("cortex_sync.py"))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["cortex_sync.py"] + argv[script_at + 1 :]):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    rc = cs.main()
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
        self.peers_file = mesh / "peers.json"
        self.peer_meta = {
            "url": "https://beta.example:8443",
            "os": "linux",
            "cortex_dir": str(self.remote_dir),
            "plugins_dir": str(PLUGIN_ROOT.parent),
        }
        self.peers_file.write_text(
            json.dumps({"self": "alpha", "peers": {"alpha": {"url": "https://alpha.example:8443"}, "beta": self.peer_meta}}),
            encoding="utf-8",
        )
        self.peer = FakePeer()
        for patcher in (
            mock.patch.object(cs, "PEERS_FILE", self.peers_file),
            mock.patch.dict(os.environ, {"PEER_MESH_TOKEN": "test-mesh-credential"}),
            mock.patch.object(cs, "_http_call", side_effect=self._http_call),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        cs.ensure_db(self.local_dir).close()
        cs.ensure_db(self.remote_dir).close()

    def _http_call(self, peer_meta, token, method, path, payload=None, timeout=12.0):
        return self.peer.handle(path, payload or {})

    def _add_memory(self, cortex_dir: Path, title: str, content: str = "", updated_at: str = "2026-01-02 03:04:05") -> None:
        conn = cs.ensure_db(cortex_dir)
        conn.execute(
            "INSERT INTO memories(title, content, created_at, updated_at) VALUES(?, ?, ?, ?)",
            (title, content or f"content of {title}", updated_at, updated_at),
        )
        conn.commit()
        conn.close()

    def _titles(self, cortex_dir: Path) -> List[str]:
        conn = cs.ensure_db(cortex_dir)
        try:
            return sorted(r["title"] for r in conn.execute("SELECT title FROM memories WHERE superseded_by IS NULL").fetchall())
        finally:
            conn.close()


class SilentFailureTests(_SyncCase):
    """COR-9: a refused upload must surface the daemon's own error, not a later 'file not found'."""

    def test_two_way_sync(self) -> None:
        self._add_memory(self.local_dir, "from alpha")
        self._add_memory(self.remote_dir, "from beta")
        res = cs.sync_with_peers(cortex_dir=self.local_dir)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self._titles(self.local_dir), ["from alpha", "from beta"])
        self.assertEqual(self._titles(self.remote_dir), ["from alpha", "from beta"])
        self.assertEqual(list(self.remote_dir.glob(".cortex_sync_*")), [], "remote temp files must be cleaned up")

    def test_refused_write_fails_with_the_daemon_error(self) -> None:
        self._add_memory(self.local_dir, "from alpha")
        self._add_memory(self.remote_dir, "from beta")
        refused = {"ok": False, "error": "payload too large (6000000 bytes > 5242880 limit)"}
        real = self.peer.handle
        with mock.patch.object(self.peer, "handle", side_effect=lambda ep, pl: refused if ep == "/v1/file/write" else real(ep, pl)):
            res = cs.sync_with_peers(cortex_dir=self.local_dir)
        self.assertFalse(res["ok"])
        self.assertIn("payload too large", res["results"][0]["error"])
        self.assertEqual(self._titles(self.local_dir), ["from alpha"], "a failed sync must not merge one-way")

    def test_merge_file_missing_exits_non_zero(self) -> None:
        argv = ["cortex_sync.py", "--cortex-dir", str(self.remote_dir), "--merge-file", str(self.remote_dir / "never-written.json")]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cs.main(), 1)


if __name__ == "__main__":
    unittest.main()
