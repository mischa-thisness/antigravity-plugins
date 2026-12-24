#!/usr/bin/env python3
"""install.py: a reinstall removes files the repo dropped, and never the user's own."""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from unittest import mock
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

    def test_uninstall_keeps_the_users_files(self) -> None:
        for with_manifest in (True, False):
            self.install()
            if not with_manifest:
                (self.dst / install.MANIFEST_NAME).unlink()
            (self.dst / "scripts" / "__pycache__").mkdir()
            (self.dst / "scripts" / "__pycache__" / "x.pyc").write_bytes(b"x")
            (self.dst / "data").mkdir()
            for rel in ("config.json", "data/life.db"):
                (self.dst / rel).write_text("mine", encoding="utf-8")
            self.assertIn("KEPT 2", self.cli("uninstall", "--plugins", PLUGIN))
            left = sorted(p.relative_to(self.dst).as_posix() for p in self.dst.rglob("*") if p.is_file())
            self.assertEqual(left, ["config.json", "data/life.db"])
            self.cli("uninstall", "--plugins", PLUGIN, "--purge")
            self.assertFalse(self.dst.exists())

    def test_the_repository_itself_is_never_a_target(self) -> None:
        self.target = install.REPO_PLUGINS
        for argv in (("install", "--plugins", PLUGIN), ("uninstall", "--plugins", PLUGIN)):
            with self.assertRaises(SystemExit):
                self.cli(*argv)
        self.assertTrue((install.REPO_PLUGINS / PLUGIN / "plugin.json").is_file())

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

    def test_hooks_are_installed_with_full_paths(self) -> None:
        raw = b'{"g": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python3 ./scripts/safety_guard.py"}]}]}}'
        for target_os, bins, want in (
            ("linux", {**self.bins, "plugins_dir": "/h/plugins", "py": "/usr/bin/python3", "home": "/h"}, "/usr/bin/python3 /h/plugins/p/scripts/safety_guard.py"),
            ("windows", {**self.bins, "plugins_dir": r"C:\A B\plugins", "py": "py.exe", "home": "C:"}, r'"py.exe" -X utf8 "C:\A B\plugins\p\scripts\safety_guard.py"'),
        ):
            out = install.json.loads(install.normalize_for_target("hooks.json", raw, target_os, "p", bins))
            self.assertEqual(out["g"]["PreToolUse"][0]["hooks"][0]["command"], want)

    def test_unreadable_host_config_is_never_replaced(self) -> None:
        cfg = self.target / "config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text('{"theme": "dark",}', encoding="utf-8")
        with mock.patch.object(install, "DEFAULT_GEMINI_CONFIG", cfg), mock.patch.object(install, "DEFAULT_LOCAL_PLUGINS", self.target / "p"):
            for argv in (["install", "--plugins", PLUGIN], ["uninstall", "--plugins", PLUGIN]):
                with mock.patch.object(sys, "argv", ["install.py", *argv]), self.assertRaises(SystemExit) as stop:
                    install.main()
                self.assertIn("Cannot read", str(stop.exception))
        sys.path.insert(0, str(install.REPO_ROOT / "mcp"))
        self.addCleanup(sys.path.remove, str(install.REPO_ROOT / "mcp"))
        import antigravity_plugins_mcp as manager
        with mock.patch.object(manager, "gemini_config_path", lambda: cfg), mock.patch.object(manager, "default_target_dir", lambda *_a: self.target / "p"):
            for tool in (manager.tool_plugins_install, manager.tool_plugins_uninstall):
                ok, data = tool({"plugins": [PLUGIN]})
                self.assertEqual((ok, data["error"]), (False, "config_unreadable"))
        self.assertEqual(cfg.read_text(encoding="utf-8"), '{"theme": "dark",}')
        self.assertFalse((self.target / "p" / PLUGIN).exists())


if __name__ == "__main__":
    unittest.main()
