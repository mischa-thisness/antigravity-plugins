#!/usr/bin/env python3
"""Colab Cloud Hub polling budget: peer cache, failure cooldown, disk caches and the UI poller.

No network, no gcloud, no BigQuery: every outbound call is stubbed.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

# Point every home-relative path at a throwaway directory BEFORE importing the core module.
_TMP_HOME = tempfile.mkdtemp(prefix="cloud-hub-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ.pop("COLAB_HUB_PEER_TTL_S", None)
os.environ.pop("COLAB_HUB_PEER_COOLDOWN_S", None)

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cloud_hub_core as core  # noqa: E402

UI_FILE = SCRIPTS_DIR / "cloud_hub_ui.html"
HARNESS = TESTS_DIR / "poller_harness.js"
NODE = shutil.which("node")

PEER = {"url": "https://peer.example.invalid:8443", "os": "linux"}
GOOD_SNAP = {"host": "peer-a", "os": "linux", "log_runs": [], "history_runs": []}


def _http_404() -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://peer.example.invalid", 404, "Not Found", None, io.BytesIO(b"{}"))


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        core._CACHE.clear()
        core._PEER_RESULTS.clear()
        core._PEER_LEGACY_UNTIL.clear()
        for f in (core.PEER_SNAPSHOT_FILE, core.BILLING_CACHE_FILE):
            if f.exists():
                f.unlink()


class PeerCacheTests(_Base):
    def _fetch(self, http: mock.Mock, **kw):
        with mock.patch.object(core, "_mesh_http", http):
            return core._fetch_peer_snapshot("peer-a", PEER, "t", "self", **kw)

    def test_defaults_keep_peers_to_one_poll_a_minute(self) -> None:
        self.assertGreaterEqual(core.PEER_SNAPSHOT_TTL_S, 60.0)
        self.assertGreaterEqual(core.PEER_FAILURE_COOLDOWN_S, 60.0)

    def test_good_snapshot_is_reused_without_touching_the_peer(self) -> None:
        http = mock.Mock(return_value={"ok": True, "snapshot": dict(GOOD_SNAP)})
        first = self._fetch(http)
        second = self._fetch(http)
        self.assertEqual(http.call_count, 1)
        self.assertTrue(first["ok"])
        self.assertNotIn("cached", first)
        self.assertTrue(second["ok"])
        self.assertIs(second["cached"], True)
        # Read-only telemetry endpoint, not /v1/exec; billing off; peer may reuse its own cache.
        args = http.call_args[0]
        self.assertEqual(args[2], "GET")
        self.assertTrue(args[3].startswith(core.PEER_TELEMETRY_PATH + "?"))
        self.assertIn("billing=0", args[3])
        self.assertIn(f"max_age={int(core.PEER_SNAPSHOT_TTL_S)}", args[3])

    def test_cache_expires_after_ttl(self) -> None:
        http = mock.Mock(return_value={"ok": True, "snapshot": dict(GOOD_SNAP)})
        self._fetch(http)
        core._PEER_RESULTS["peer-a"]["ts"] -= core.PEER_SNAPSHOT_TTL_S + 1
        self._fetch(http)
        self.assertEqual(http.call_count, 2)

    def test_force_bypasses_cache_and_asks_for_a_fresh_collection(self) -> None:
        http = mock.Mock(return_value={"ok": True, "snapshot": dict(GOOD_SNAP)})
        self._fetch(http)
        self._fetch(http, force=True)
        self.assertEqual(http.call_count, 2)
        self.assertIn("max_age=0", http.call_args[0][3])

    def test_offline_peer_is_skipped_during_cooldown(self) -> None:
        http = mock.Mock(side_effect=TimeoutError("timed out"))
        first = self._fetch(http)
        second = self._fetch(http)
        self.assertEqual(http.call_count, 1)  # no exec fallback after a timeout, no retry in cooldown
        self.assertFalse(first["ok"])
        self.assertFalse(second["ok"])
        self.assertIs(second["cached"], True)
        core._PEER_RESULTS["peer-a"]["ts"] -= core.PEER_FAILURE_COOLDOWN_S + 1
        self._fetch(http)
        self.assertEqual(http.call_count, 2)

    def test_older_daemon_falls_back_to_exec_and_is_remembered(self) -> None:
        calls = []

        def http(meta, token, method, path, payload=None, **kw):
            calls.append((method, path, payload))
            if method == "GET":
                raise _http_404()
            return {"ok": True, "returncode": 0, "stdout": json.dumps(GOOD_SNAP)}

        with mock.patch.object(core, "_mesh_http", http):
            res = core._fetch_peer_snapshot("peer-a", PEER, "t", "self")
            core._fetch_peer_snapshot("peer-a", PEER, "t", "self", force=True)
        self.assertTrue(res["ok"])
        self.assertEqual([c[0] for c in calls], ["GET", "POST", "POST"])
        cmd = calls[1][2]["command"]
        self.assertEqual(calls[1][1], "/v1/exec")
        self.assertIn("'--local-snapshot' '--skip-colab-api' '--max-age' '60' '--skip-billing'", cmd)

    def test_plugin_outside_default_dir_falls_back_to_exec(self) -> None:
        http = mock.Mock(side_effect=[
            {"ok": False, "error_code": "not_installed", "error": "missing"},
            {"ok": True, "returncode": 0, "stdout": json.dumps(GOOD_SNAP)},
        ])
        self.assertTrue(self._fetch(http)["ok"])
        self.assertEqual(http.call_count, 2)

    def test_collector_failure_does_not_fall_back(self) -> None:
        http = mock.Mock(return_value={"ok": False, "error_code": "timeout", "error": "collector timed out"})
        res = self._fetch(http)
        self.assertFalse(res["ok"])
        self.assertEqual(http.call_count, 1)

    def test_billing_is_requested_from_peers_only_without_a_local_login(self) -> None:
        self.assertFalse(core._local_gcloud_known_unauthenticated())  # unknown -> conservative
        core._cache_set("gcloud_local", {"authenticated": True})
        self.assertFalse(core._local_gcloud_known_unauthenticated())
        core._cache_set("gcloud_local", {"authenticated": False})
        self.assertTrue(core._local_gcloud_known_unauthenticated())
        http = mock.Mock(return_value={"ok": True, "snapshot": dict(GOOD_SNAP)})
        self._fetch(http, include_billing=True)
        self.assertIn("billing=1", http.call_args[0][3])

    def test_combined_snapshot_polls_each_peer_once_across_ui_refreshes(self) -> None:
        peers = {"self": {"os": "linux"}, "peer-a": PEER}
        local = {"ok": True, "host": "self", "os": "linux", "colab": {}, "gcloud": {"authenticated": True}}
        http = mock.Mock(return_value={"ok": True, "snapshot": dict(GOOD_SNAP)})
        with mock.patch.object(core, "_load_mesh_peers", return_value=(peers, "self", "t")), \
                mock.patch.object(core, "collect_local_snapshot", return_value=local), \
                mock.patch.object(core, "_mesh_http", http):
            for _ in range(5):
                core._CACHE.pop("combined_snapshot", None)  # as if the 4 s TTL had expired
                snap = core.build_combined_snapshot(False, True)
        self.assertEqual(http.call_count, 1)
        peer_row = [h for h in snap["hosts"] if h["host"] == "peer-a"][0]
        self.assertTrue(peer_row["online"])
        self.assertIs(peer_row["cached"], True)


class LocalSnapshotDiskCacheTests(_Base):
    def test_snapshot_is_served_from_disk_within_max_age(self) -> None:
        collect = mock.Mock(return_value={"ok": True, "host": "h"})
        with mock.patch.object(core, "collect_local_snapshot", collect):
            first = core.collect_local_snapshot_cached(60, include_colab_api=False, include_billing=False)
            second = core.collect_local_snapshot_cached(60, include_colab_api=False, include_billing=False)
            self.assertEqual(collect.call_count, 1)
            self.assertIs(first["cache"]["hit"], False)
            self.assertIs(second["cache"]["hit"], True)
            self.assertEqual(second["host"], "h")
            # never force=True; billing/colab flags are passed through
            self.assertEqual(collect.call_args[0], (False, False, False))
            core.collect_local_snapshot_cached(0, include_colab_api=False, include_billing=False)
            self.assertEqual(collect.call_count, 2)
            core.collect_local_snapshot_cached(60, include_colab_api=False, include_billing=True)
            self.assertEqual(collect.call_count, 3)  # different variant is not reused

    def test_stale_or_corrupt_disk_copy_is_ignored(self) -> None:
        collect = mock.Mock(return_value={"ok": True, "host": "h"})
        with mock.patch.object(core, "collect_local_snapshot", collect):
            core.collect_local_snapshot_cached(60)
            doc = json.loads(core.PEER_SNAPSHOT_FILE.read_text(encoding="utf-8"))
            doc["saved_at"] -= 120
            core.PEER_SNAPSHOT_FILE.write_text(json.dumps(doc), encoding="utf-8")
            core.collect_local_snapshot_cached(60)
            self.assertEqual(collect.call_count, 2)
            core.PEER_SNAPSHOT_FILE.write_text("{not json", encoding="utf-8")
            core.collect_local_snapshot_cached(60)
            self.assertEqual(collect.call_count, 3)

    def test_cli_local_snapshot_uses_the_cache_and_never_forces(self) -> None:
        cached = mock.Mock(return_value={"ok": True})
        with mock.patch.object(core, "collect_local_snapshot_cached", cached), \
                mock.patch.object(core, "collect_local_snapshot") as direct, \
                mock.patch("builtins.print"):
            core._cli_main(["--local-snapshot", "--skip-colab-api", "--max-age", "60", "--skip-billing"])
            self.assertEqual(cached.call_args[0], (60.0,))
            self.assertEqual(cached.call_args[1], {"include_colab_api": False, "include_billing": False})
            core._cli_main(["--local-snapshot"])
            self.assertEqual(cached.call_args[0], (core.LOCAL_SNAPSHOT_DEFAULT_MAX_AGE_S,))
            self.assertEqual(cached.call_args[1], {"include_colab_api": True, "include_billing": True})
            core._cli_main(["--local-snapshot", "--fresh"])
            self.assertEqual(cached.call_args[0], (0.0,))
        direct.assert_not_called()


class BillingCostTests(_Base):
    CFG = {"gcloud": {"bigquery_billing": {"enabled": True, "project_id": "proj", "dataset": "ds", "table": "tbl"}}}
    GCLOUD = {"authenticated": True, "project": "proj"}

    def test_fresh_process_reuses_last_billing_result_from_disk(self) -> None:
        fingerprint = ["proj", "ds", "tbl", 12]
        core._billing_disk_cache_put(fingerprint, {"enabled": True, "status": "live", "mtd_gross_usd": 1.5})
        token = mock.Mock(return_value=None)
        with mock.patch.object(core, "_get_gcloud_access_token", token):
            res = core._collect_bigquery_billing("gcloud", self.GCLOUD, self.CFG, force=False)
            self.assertEqual(res["status"], "live")
            self.assertEqual(res["mtd_gross_usd"], 1.5)
            token.assert_not_called()
            # force and a changed target both bypass the disk copy
            core._collect_bigquery_billing("gcloud", self.GCLOUD, self.CFG, force=True)
            self.assertEqual(token.call_count, 1)
            other = {"gcloud": {"bigquery_billing": dict(self.CFG["gcloud"]["bigquery_billing"], table="other")}}
            core._collect_bigquery_billing("gcloud", self.GCLOUD, other, force=False)
            self.assertEqual(token.call_count, 2)

    def test_expired_disk_copy_is_not_used(self) -> None:
        core._billing_disk_cache_put(["proj", "ds", "tbl", 12], {"enabled": True, "status": "live"})
        doc = json.loads(core.BILLING_CACHE_FILE.read_text(encoding="utf-8"))
        doc["saved_at"] -= 16 * 60  # default refresh_interval_min is 15
        core.BILLING_CACHE_FILE.write_text(json.dumps(doc), encoding="utf-8")
        token = mock.Mock(return_value=None)
        with mock.patch.object(core, "_get_gcloud_access_token", token):
            res = core._collect_bigquery_billing("gcloud", self.GCLOUD, self.CFG, force=False)
        self.assertEqual(token.call_count, 1)
        self.assertEqual(res["status"], "needs_auth")

    def test_peer_style_snapshot_never_runs_billing(self) -> None:
        billing = mock.Mock(return_value={"status": "live"})
        with mock.patch.object(core, "_find_gcloud_bin", return_value="gcloud"), \
                mock.patch.object(core, "_run_cmd", return_value=(1, "", "stubbed")), \
                mock.patch.object(core, "_collect_bigquery_billing", billing):
            info = core.collect_gcloud_local(False, self.CFG, False)
            billing.assert_not_called()
            self.assertEqual(info["bigquery_billing"]["status"], "skipped")
            core.collect_gcloud_local(False, self.CFG, True)
            self.assertEqual(billing.call_count, 1)


class UiPollingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.html = UI_FILE.read_text(encoding="utf-8")

    def test_default_interval_is_30s_and_5s_is_gone(self) -> None:
        self.assertRegex(self.html, r'<option value="30000" selected>')
        self.assertNotIn('value="5000"', self.html)
        self.assertEqual(len(re.findall(r"<option[^>]*\bselected\b", self.html.split('id="pollSelect"')[1].split("</select>")[0])), 1)

    def test_no_bare_setinterval_polling(self) -> None:
        self.assertNotIn("setInterval(", self.html)
        self.assertIn("visibilitychange", self.html)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_poller_behaviour(self) -> None:
        proc = subprocess.run(
            [NODE, str(HARNESS), str(UI_FILE)], capture_output=True, text=True, encoding="utf-8", timeout=60
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)

        inflight = out["inflight"]
        self.assertEqual(inflight["startedAfterFirstTick"], 1)
        self.assertEqual(inflight["startedWhileSlow"], 1)  # a minute of ticks behind one slow request
        self.assertEqual(inflight["timersWhileSlow"], 0)
        self.assertIs(inflight["skippedReturn"], False)
        self.assertEqual(inflight["rearmedDelay"], 5000)
        self.assertEqual(inflight["startedAfterSettle"], 2)

        self.assertEqual(out["forced"], {"before": 1, "after": 2, "arg": True, "final": 2})

        hidden = out["hidden"]
        self.assertEqual(hidden["timersHidden"], 0)
        self.assertEqual(hidden["hiddenCount"], hidden["visibleCount"])  # nothing while hidden
        self.assertEqual(hidden["afterShow"], hidden["visibleCount"] + 1)  # one catch-up
        self.assertEqual(hidden["rearmed"], 30000)

        backoff = out["backoff"]
        self.assertEqual(backoff["delays"], [60000, 120000, 120000, 120000])
        self.assertEqual(backoff["afterSuccess"], 30000)
        self.assertEqual(backoff["pausedTimers"], 0)


if __name__ == "__main__":
    unittest.main()
