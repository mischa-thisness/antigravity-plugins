#!/usr/bin/env python3
"""Peer Mesh daemon: read-only Colab Cloud Hub telemetry endpoint (no subprocess, no network)."""
from __future__ import annotations

import json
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

PATH = "/v1/telemetry/cloud-hub"


class _Proc:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class CloudHubTelemetryTests(unittest.TestCase):
    def setUp(self) -> None:
        peer_daemon.TELEMETRY_CACHE.clear()
        self.core = Path(tempfile.mkdtemp(prefix="peer-mesh-core-")) / "cloud_hub_core.py"
        self.core.write_text("# stub\n", encoding="utf-8")

    def _call(self, qs: dict, run: mock.Mock, core: Path = None) -> dict:
        with mock.patch.object(peer_daemon, "CLOUD_HUB_CORE", core or self.core), \
                mock.patch.object(peer_daemon, "_enriched_env", return_value={}), \
                mock.patch.object(peer_daemon.subprocess, "run", run):
            return peer_daemon.handle_cloud_hub_telemetry(qs)

    def test_feature_is_advertised(self) -> None:
        self.assertIn("cloud_hub_telemetry", peer_daemon.DAEMON_FEATURES)

    def test_missing_plugin_reports_not_installed_without_running_anything(self) -> None:
        run = mock.Mock()
        res = self._call({}, run, core=self.core.with_name("absent.py"))
        self.assertEqual(res["error_code"], "not_installed")
        run.assert_not_called()

    def test_runs_fixed_collector_and_caches_the_result(self) -> None:
        run = mock.Mock(return_value=_Proc(0, json.dumps({"host": "h"})))
        hostile = {"max_age": ["60"], "billing": ["0"], "command": ["calc.exe"], "path": ["/etc/passwd"]}
        first = self._call(hostile, run)
        second = self._call({"max_age": ["60"]}, run)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(first["snapshot"], {"host": "h"})
        self.assertEqual(first["served_from"], "collector")
        self.assertEqual(second["served_from"], "daemon-cache")
        argv = run.call_args[0][0]
        self.assertEqual(
            argv,
            [sys.executable, str(self.core), "--local-snapshot", "--skip-colab-api", "--max-age", "60", "--skip-billing"],
        )
        self.assertNotIn("shell", run.call_args[1])

    def test_max_age_zero_collects_again_and_bounds_are_clamped(self) -> None:
        run = mock.Mock(return_value=_Proc(0, "{}"))
        self._call({"max_age": ["0"]}, run)
        self._call({"max_age": ["0"]}, run)
        self.assertEqual(run.call_count, 2)
        peer_daemon.TELEMETRY_CACHE.clear()
        self._call({"max_age": ["999999"]}, run)
        self.assertEqual(run.call_args[0][0][5], str(peer_daemon.TELEMETRY_MAX_AGE_LIMIT_S))
        peer_daemon.TELEMETRY_CACHE.clear()
        self._call({"max_age": ["abc"]}, run)
        self.assertEqual(run.call_args[0][0][5], "60")

    def test_billing_is_opt_in_and_cached_separately(self) -> None:
        run = mock.Mock(return_value=_Proc(0, "{}"))
        self._call({"max_age": ["60"]}, run)
        self._call({"max_age": ["60"], "billing": ["1"]}, run)
        self.assertEqual(run.call_count, 2)
        self.assertNotIn("--skip-billing", run.call_args[0][0])

    def test_collector_failures_are_reported_and_not_cached(self) -> None:
        for proc in (_Proc(1, "", "boom"), _Proc(0, "not json"), _Proc(0, "[1]")):
            res = self._call({}, mock.Mock(return_value=proc))
            self.assertFalse(res["ok"])
            self.assertEqual(res["error_code"], "collector_failed")
        timeout = mock.Mock(side_effect=peer_daemon.subprocess.TimeoutExpired(cmd="x", timeout=1))
        self.assertEqual(self._call({}, timeout)["error_code"], "timeout")
        self.assertEqual(peer_daemon.TELEMETRY_CACHE, {})

    def test_silent_polls_skip_the_activity_log_but_exec_never_does(self) -> None:
        headers = {"X-Mesh-Silent": "1", "X-Mesh-Client": "colab-cloud-hub"}
        with mock.patch.object(peer_daemon, "_ip_to_peer_map", return_value={}):
            silent = peer_daemon._extract_caller(headers, "127.0.0.1", request_path=PATH)
            loud = peer_daemon._extract_caller({"X-Mesh-Client": "curl"}, "127.0.0.1", request_path=PATH)
            exec_caller = peer_daemon._extract_caller(headers, "127.0.0.1", request_path="/v1/exec")
        self.assertTrue(silent["silent"])
        self.assertFalse(exec_caller["silent"])
        with mock.patch.object(peer_daemon, "_db_insert_event") as insert, \
                mock.patch.object(peer_daemon, "_broadcast_sse") as sse, \
                mock.patch.object(peer_daemon, "_log_rich") as log, \
                mock.patch.object(peer_daemon, "_maybe_notify_hud") as hud:
            peer_daemon._record_instant_event(silent, "telemetry", "poll", {}, ok=True, duration_ms=1)
            insert.assert_not_called()
            sse.assert_not_called()
            peer_daemon._record_instant_event(loud, "telemetry", "poll", {}, ok=True, duration_ms=1)
            self.assertEqual(insert.call_count, 1)
            self.assertEqual(insert.call_args[0][0]["category"], "health")
            log.assert_not_called()
            hud.assert_not_called()
            # a silent header can never hide a command execution
            peer_daemon._record_instant_event(exec_caller, "exec", "run", {}, ok=True, duration_ms=1)
            self.assertEqual(insert.call_count, 2)


if __name__ == "__main__":
    unittest.main()
