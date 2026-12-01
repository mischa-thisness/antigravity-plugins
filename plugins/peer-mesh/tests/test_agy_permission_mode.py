#!/usr/bin/env python3
"""Peer Mesh daemon: /v1/agy honours an explicit "skip_permissions": false (no agy, no network)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Point every home-relative path at a throwaway directory BEFORE importing the daemon module.
_TMP_HOME = tempfile.mkdtemp(prefix="peer-mesh-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import peer_daemon  # noqa: E402

SKIP = "--dangerously-skip-permissions"
CALLER = {"source_peer": "test", "source_ip": "127.0.0.1", "client": "unittest", "reason": "", "silent": False}


class AgyPermissionModeTests(unittest.TestCase):
    def _run(self, body: dict) -> tuple:
        with mock.patch.object(peer_daemon, "_find_agy", return_value="agy"), \
                mock.patch.object(peer_daemon, "_enriched_env", return_value={}), \
                mock.patch.object(peer_daemon, "_begin_job", return_value={"id": "job-1"}) as begin, \
                mock.patch.object(peer_daemon, "_end_job"), \
                mock.patch.object(
                    peer_daemon, "_run_tracked_subprocess", return_value=(0, '{"response": "ok"}', "", False, False)
                ) as run:
            res = peer_daemon.handle_agy(dict(body, cwd=_TMP_HOME), CALLER)
        return res, run.call_args[0][1], begin.call_args[0][3]

    def test_explicit_false_drops_the_bypass_flag(self) -> None:
        res, cmd, detail = self._run({"prompt": "hello", "skip_permissions": False})
        self.assertTrue(res["ok"])
        self.assertNotIn(SKIP, cmd)
        self.assertEqual(cmd[:5], ["agy", "-p", "hello", "--output-format", "json"])
        self.assertIs(detail["skip_permissions"], False)

    def test_other_values_keep_existing_behaviour(self) -> None:
        for body in ({"prompt": "hello"}, {"prompt": "hello", "skip_permissions": True}, {"prompt": "hello", "skip_permissions": None}):
            _res, cmd, detail = self._run(body)
            self.assertIn(SKIP, cmd)
            self.assertIs(detail["skip_permissions"], True)

    def test_feature_is_advertised(self) -> None:
        self.assertIn("agy_permission_mode", peer_daemon.DAEMON_FEATURES)


if __name__ == "__main__":
    unittest.main()
