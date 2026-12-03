#!/usr/bin/env python3
"""Report-mirror path checks in cortex_artifacts.py (hermetic: temp home, mesh calls stubbed, no network)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="cortex-artifacts-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ["CORTEX_DIR"] = os.path.join(_TMP_HOME, "cortex")
os.environ["ANTIGRAVITY_BRAIN_DIR"] = os.path.join(_TMP_HOME, "brain")
os.environ["ANTIGRAVITY_REPORTS_DIR"] = os.path.join(_TMP_HOME, "reports")

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cortex_artifacts as ca  # noqa: E402
import cortex_sync  # noqa: E402


class SafeMirrorDestTests(unittest.TestCase):
    """SEC-17: only '<host>/<file>.md' inside the mirror folder is accepted."""

    def setUp(self) -> None:
        self.mirror = Path(tempfile.mkdtemp(prefix="mirror-", dir=_TMP_HOME))

    def test_accepts_normal_paths(self) -> None:
        dest = ca.safe_mirror_dest(self.mirror, "laptop/2026-01-02_report.md")
        self.assertEqual(dest, self.mirror / "laptop" / "2026-01-02_report.md")

    def test_rejects_traversal_and_odd_shapes(self) -> None:
        for bad in (
            "../../.zshrc",
            "../outside.md",
            "laptop/../../escape.md",
            "../x.md",
            "./x.md",
            "laptop/sub/deep.md",
            "laptop\\..\\..\\x.md",
            "/etc/passwd.md",
            "C:/Windows/x.md",
            "laptop/C:x.md",
            "laptop/.hidden.md",
            "laptop/report.txt",
            "laptop/report.md\n",
            "x.md",
            "",
            None,
            42,
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(ca.safe_mirror_dest(self.mirror, bad))

    def test_host_segment(self) -> None:
        self.assertTrue(ca.is_safe_host_segment("mac-workstation"))
        for bad in ("", ".", "..", "a/b", "a\\b", "../x"):
            with self.subTest(bad=bad):
                self.assertFalse(ca.is_safe_host_segment(bad))


class PullFromPeerTests(unittest.TestCase):
    """A peer's manifest cannot steer writes outside the mirror folder or into our own host folder."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="pull-", dir=_TMP_HOME))
        self.mirror = self.root / "reports"
        self.cortex = self.root / "cortex"
        self.mirror.mkdir()
        (self.mirror / "local-host").mkdir()
        self.own = self.mirror / "local-host" / "mine.md"
        self.own.write_text("original\n", encoding="utf-8")
        self.calls: List[str] = []

    def _fake_http(self, meta: Dict[str, Any], token: str, method: str, path: str,
                   payload: Dict[str, Any] = None, timeout: float = 20.0) -> Dict[str, Any]:
        self.calls.append(path)
        if path == "/v1/exec":
            cmd = payload["command"]
            if "--scan" in cmd:
                manifest = [
                    {"mirror_path": "../../evil.md", "full_mirror_path": "/r/evil.md", "sha256": "0"},
                    {"mirror_path": "peer/../../../evil2.md", "full_mirror_path": "/r/evil2.md", "sha256": "0"},
                    {"mirror_path": "local-host/mine.md", "full_mirror_path": "/r/mine.md", "sha256": "0"},
                    {"mirror_path": "peer/good.md", "full_mirror_path": "/r/good.md", "sha256": "0"},
                ]
                return {"ok": True, "returncode": 0, "stdout": json.dumps({"manifest": manifest})}
            return {"ok": True, "returncode": 0, "stdout": "{}"}
        if path == "/v1/file/read":
            return {"ok": True, "content": "pulled from " + payload["path"] + "\n"}
        return {"ok": True}

    def test_only_valid_peer_paths_are_written(self) -> None:
        cfg = {"self": "local-host", "peers": {"peer": {"url": "https://peer.example", "cortex_dir": "/c", "plugins_dir": "/p"}}}
        peers_file = self.root / "peers.json"
        peers_file.write_text(json.dumps(cfg), encoding="utf-8")
        with mock.patch.object(ca, "PEERS_FILE", peers_file), \
                mock.patch.object(ca, "mesh_credential_configured", return_value=True), \
                mock.patch.object(ca, "_load_mesh", return_value=(cfg, "placeholder")), \
                mock.patch.object(ca, "_http_call", side_effect=self._fake_http), \
                mock.patch.object(cortex_sync, "sync_with_peer", return_value={}):
            res = ca.sync_mirrors_with_peers(cortex_dir=self.cortex, mirror_dir=self.mirror)
        peer_res = res["results"][0]
        self.assertTrue(peer_res["ok"], peer_res)
        self.assertEqual(peer_res["pulled_files"], 1)
        self.assertEqual(len(peer_res["rejected_paths"]), 3)
        self.assertTrue((self.mirror / "peer" / "good.md").exists())
        self.assertEqual(self.own.read_text(encoding="utf-8"), "original\n")
        self.assertFalse((self.root / "evil.md").exists())
        self.assertFalse((self.root.parent / "evil.md").exists())
        self.assertFalse(any(p.name.startswith("evil") for p in self.root.rglob("*")))

    def test_synced_row_cannot_steer_unlink(self) -> None:
        brain = self.root / "brain" / "conv1"
        brain.mkdir(parents=True)
        md = brain / "note.md"
        md.write_text("# Note\n\nbody text\n", encoding="utf-8")
        victim = self.root / "victim.md"
        victim.write_text("keep\n", encoding="utf-8")
        conn = ca.ensure_artifacts_db(self.cortex)
        conn.execute(
            "INSERT INTO artifacts(host, file_path, title, mirror_path) VALUES(?, ?, ?, ?)",
            ("local-host", str(md), "t", "../victim.md"),
        )
        conn.commit()
        conn.close()
        ca.scan_local_brain(cortex_dir=self.cortex, brain_dir=self.root / "brain", mirror_dir=self.mirror, host="local-host")
        self.assertTrue(victim.exists())

    def test_cli_rejects_bad_host_segment(self) -> None:
        argv = ["cortex_artifacts.py", "--mirror-dir", str(self.mirror), "--ensure-peer-dir", "../../x"]
        with mock.patch.object(sys, "argv", argv), mock.patch("sys.stdout"):
            self.assertEqual(ca.main(), 2)
        self.assertFalse((self.root / "x").exists())


if __name__ == "__main__":
    unittest.main()
