#!/usr/bin/env python3
"""cloud_run_log / --read-log path policy: real paths under configured roots, no symlinks, log files only."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="cloud-hub-logpath-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cloud_hub_core as core  # noqa: E402


class LogPathPolicy(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="home-", dir=_TMP_HOME))
        self.projects = self.home / "Projects"
        (self.projects / "run").mkdir(parents=True)
        self.log = self.projects / "run" / "train.log"
        self.log.write_text("step 1\nstep 2\n", encoding="utf-8")
        self.outside = self.home / "elsewhere"
        (self.outside / "projects").mkdir(parents=True)
        self.outside_log = self.outside / "projects" / "x.log"
        self.outside_log.write_text("private\n", encoding="utf-8")
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh" / "key.txt").write_text("not a real key\n", encoding="utf-8")
        for patch in (
            mock.patch.object(core, "HOME", self.home),
            mock.patch.object(core, "COLAB_CLI_DIR", self.home / ".config" / "colab-cli"),
            mock.patch.object(core, "HUB_CONFIG_DIR", self.home / ".config" / "colab-cloud-hub"),
            mock.patch.object(core, "load_credits_config", return_value={}),
            mock.patch.dict(os.environ, {"COLAB_HUB_SCAN_DIRS": ""}),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_log_under_a_root_is_allowed(self) -> None:
        self.assertEqual(core.resolve_safe_log_path(str(self.log)), Path(os.path.realpath(self.log)))
        res = core.get_run_log("", str(self.log), lines=10)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["lines"][-1], "step 2")

    def test_marker_substring_outside_roots_is_refused(self) -> None:
        # The old check accepted any path containing "/projects/".
        self.assertIsNone(core.resolve_safe_log_path(str(self.outside_log)))
        self.assertFalse(core.get_run_log("", str(self.outside_log))["ok"])

    def test_relative_traversal_and_non_log_paths_are_refused(self) -> None:
        for bad in ("Projects/run/train.log", str(self.projects / "run" / ".." / "run" / "train.log"),
                    str(self.projects / "run" / "train.py"), "", str(self.home / ".ssh" / "key.txt")):
            self.assertIsNone(core.resolve_safe_log_path(bad), bad)

    def test_symlinks_are_refused(self) -> None:
        link = self.projects / "run" / "innocent.log"
        dir_link = self.projects / "linked"
        try:
            os.symlink(str(self.outside_log), str(link))
            os.symlink(str(self.outside / "projects"), str(dir_link), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks need extra privileges on this system")
        self.assertIsNone(core.resolve_safe_log_path(str(link)))
        self.assertIsNone(core.resolve_safe_log_path(str(dir_link / "x.log")))

    def test_hard_links_are_refused(self) -> None:
        link = self.projects / "run" / "hardlinked.log"
        try:
            os.link(str(self.outside_log), str(link))
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("hard links are not supported here")
        self.assertIsNone(core.resolve_safe_log_path(str(link)))
        self.assertFalse(core.get_run_log("", str(link))["ok"])

    def test_peer_paths_get_shape_checks_only(self) -> None:
        self.assertTrue(core._log_path_shape_ok("C:\\Users\\example\\Projects\\run\\train.log"))
        self.assertFalse(core._log_path_shape_ok("/home/example/.ssh/id_ed25519.txt"))
        self.assertFalse(core._log_path_shape_ok("/home/example/Projects/../.bashrc.log"))


if __name__ == "__main__":
    unittest.main()
