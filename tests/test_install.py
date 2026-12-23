#!/usr/bin/env python3
"""install.py: a reinstall removes files the repo dropped, and never the user's own."""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install  # noqa: E402

PLUGIN = "sonos-bridge"


class InstallManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name).resolve() / "plugins"
        self.dst = self.target / PLUGIN
        self.os = install.detect_platform("auto")
        self.bins = install.resolve_bins(self.os, self.target)

    def install(self, **kw) -> dict:
        return install.install_plugin(PLUGIN, self.dst, self.os, self.bins, **kw)

    def cli(self, *argv: str) -> str:
        out = io.StringIO()
        old = sys.argv
        sys.argv = ["install.py", *argv, "--target-dir", str(self.target)]
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(install.main(), 0)
        finally:
            sys.argv = old
        return out.getvalue()

    def test_reinstall_prunes_dropped_files_only(self) -> None:
        self.install()
        dropped, added = self.dst / "scripts" / "dropped.py", self.dst / "scripts" / "mine.py"
        for p in (dropped, added):
            p.write_text("print(1)\n", encoding="utf-8")
        manifest = install.read_manifest(self.dst)
        manifest["files"]["scripts/dropped.py"] = "0" * 64
        (self.dst / install.MANIFEST_NAME).write_text(install.json.dumps(manifest), encoding="utf-8")
        self.assertEqual(install.plugin_drift(PLUGIN, self.dst, self.os, self.bins), ["-scripts/dropped.py"])
        self.assertEqual(self.install(dry_run=True)["pruned"], ["scripts/dropped.py"])
        self.assertTrue(dropped.exists())
        res = self.install()
        self.assertEqual((res["pruned"], res["written"]), (["scripts/dropped.py"], 0))
        self.assertFalse(dropped.exists())
        self.assertTrue(added.exists())

    def test_install_made_before_manifests(self) -> None:
        self.install()
        (self.dst / install.MANIFEST_NAME).unlink()
        old, config = self.dst / "scripts" / "old.py", self.dst / "config.json"
        for p in (old, config):
            p.write_text("{}\n", encoding="utf-8")
        self.assertEqual(self.install()["kept_untracked"], ["scripts/old.py"])
        self.assertTrue(old.exists())
        self.assertEqual(self.install(prune_extras=True)["pruned"], ["scripts/old.py"])
        self.assertFalse(old.exists())
        self.assertTrue(config.exists(), "the user's config.json must survive --prune-extras")

    def test_manifest_paths_cannot_leave_the_plugin(self) -> None:
        for rel in ("../x", "/etc/passwd", "a/../../x", "C:/x", "a\\..\\x", ""):
            self.assertIsNone(install._safe_child(self.dst, rel), rel)

    def test_retired_plugin_is_reported_and_removable(self) -> None:
        self.install()
        for name in ("cortex-memory", "someone-elses-plugin"):
            (self.target / name).mkdir()
        status = self.cli("status")
        self.assertIn("ORPHAN", status)
        self.assertIn("cortex-memory", status)
        self.assertNotIn("someone-elses-plugin", status)
        self.cli("uninstall", "--plugins", "cortex-memory")
        self.assertFalse((self.target / "cortex-memory").exists())
        for bad in ("someone-elses-plugin", "../x"):
            with self.assertRaises(SystemExit):
                self.cli("uninstall", "--plugins", bad)


if __name__ == "__main__":
    unittest.main()
