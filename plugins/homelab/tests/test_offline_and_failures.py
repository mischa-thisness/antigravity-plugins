#!/usr/bin/env python3
"""Devices that are asleep, broken input and half-finished actions. No network: every call out is faked."""
from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import homelab_config as hcfg  # noqa: E402
import net_sensor_core as sensor  # noqa: E402
import netops_ai as ai  # noqa: E402
import netops_core as core  # noqa: E402
import netops_inspect as inspect_mod  # noqa: E402
import smart_home_core as smart_home  # noqa: E402
import tailscale_core as ts  # noqa: E402
import unifi_switch_core as unifi  # noqa: E402


class TestSshFallback(unittest.TestCase):
    """The fallback is another route to the same machine, so a script that has run must not run there again."""

    def run_ssh(self, *results) -> tuple:
        hosts = []

        def fake_run(cmd, **kw):
            hosts.append(cmd[-2])
            outcome = results[len(hosts) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return types.SimpleNamespace(returncode=outcome, stdout=b"" if outcome else b"out", stderr=b"why")

        with mock.patch.object(core.subprocess, "run", fake_run):
            return core.ssh_exec("pve", "vzdump 101", fallbacks=["root@100.64.0.9"]), hosts

    def test_no_connection_tries_the_next_route(self) -> None:
        res, hosts = self.run_ssh(255, 0)
        self.assertTrue(res["ok"])
        self.assertEqual(hosts, ["pve", "root@100.64.0.9"])

    def test_script_that_failed_or_hung_is_not_run_twice(self) -> None:
        for outcome in (1, core.subprocess.TimeoutExpired("ssh", 10)):
            with self.subTest(outcome=outcome):
                res, hosts = self.run_ssh(outcome, 0)
                self.assertFalse(res["ok"])
                self.assertEqual(hosts, ["pve"])


class TestSleepingDevices(unittest.TestCase):
    def test_unifi_controller_offline_is_asked_once(self) -> None:
        calls = []

        class Opener:
            def open(self, req, timeout=None):
                calls.append(req.full_url)
                raise OSError("timed out")

        cfg = {"controller_url": "https://192.0.2.1:8443"}
        state = {"base_url": "", "cj": None, "logged_in_ts": 0.0}
        with mock.patch.object(unifi, "_build_opener", return_value=Opener()), mock.patch.object(
            unifi, "_resolve_creds", return_value=("admin", "pw")
        ), mock.patch.dict(unifi._CLIENT_STATE, state, clear=True):
            for _ in range(3):
                code, res = unifi._unifi_request("/api/x", cfg=cfg)
                self.assertEqual(code, 0)
                self.assertIn("UniFi login failed", res["error"])
            self.assertEqual(calls, ["https://192.0.2.1:8443/api/stat/sysinfo"])

    def test_offline_sensor_skips_queued_queries_and_is_remembered(self) -> None:
        asked = []
        clock = [0.0]

        def dead(*args):
            asked.append(args)
            time.sleep(0.05)
            clock[0] += 5
            return False, None, "timed out"

        cfg = {"enabled": True, "api_url": "http://192.0.2.1:1", "vlogs_url": "http://192.0.2.1:2"}
        with mock.patch.object(sensor, "_ns_cfg", return_value=cfg), mock.patch.object(
            sensor, "_http_get_json", dead
        ), mock.patch.object(sensor, "_vlogs_query", dead), mock.patch.dict(
            sensor._SNAP_CACHE, {"ts": 0.0, "hours": 24, "data": None}
        ), mock.patch.object(sensor, "time", mock.Mock(wraps=time, monotonic=lambda: clock[0])):
            first = sensor.collect_net_sensor()
            n = len(asked)
            second = sensor.collect_net_sensor()
        self.assertEqual((first["online"], second["online"]), (False, False))
        self.assertLessEqual(n, 14, "queries still waiting in the queue should be dropped")
        self.assertEqual(len(asked), n, "the second poll should use the remembered answer")

    def test_ip_lookups_pause_after_the_service_failed(self) -> None:
        with mock.patch.object(inspect_mod.urllib.request, "urlopen", side_effect=OSError("down")) as urlopen, mock.patch.object(
            inspect_mod, "_load_ip_cache"
        ), mock.patch.object(inspect_mod, "_LOOKUPS_PAUSED_UNTIL", 0.0):
            for _ in range(3):
                self.assertIn("8.8.4.4", inspect_mod.enrich_public_ips(["8.8.4.4"]))
        self.assertEqual(urlopen.call_count, 1)

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_ip_cache_is_private(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ip.json"
            with mock.patch.object(inspect_mod, "IP_CACHE_PATH", path):
                inspect_mod._save_ip_cache()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


class TestPowerCycle(unittest.TestCase):
    def test_plug_comes_back_on_after_a_failed_request(self) -> None:
        calls, back_on = [], threading.Event()

        def rest(method, path, body=None, timeout=0):
            calls.append(path.rsplit("/", 1)[-1])
            if calls.count("turn_on") == 1 and calls[-1] == "turn_on":
                raise OSError("Home Assistant did not answer")
            if calls[-1] == "turn_on":
                self.assertFalse(threading.current_thread().daemon, "leaving the hub must not leave the plug off")
                back_on.set()
            return {}

        with mock.patch.object(smart_home, "_ha_rest", rest), mock.patch.object(
            smart_home, "collect_smart_home", return_value={"online": True, "plugs": [], "bulbs": []}
        ), mock.patch.object(smart_home, "_sh_cfg", return_value={"enabled": True}), mock.patch.object(
            smart_home.time, "sleep"
        ):
            res = smart_home.control_plugs("power_cycle", entity_ids=["switch.modem"])
            self.assertTrue(res["ok"], res)
            self.assertTrue(back_on.wait(5), calls)
        self.assertEqual(calls, ["turn_off", "turn_on", "turn_on"])


class TestTailscale(unittest.TestCase):
    def api(self, data):
        return mock.patch.object(ts, "_api_request", return_value=(200, data, {}))

    def call(self, tool, **args):
        res = ts.handle_tool(tool, args)
        return res["isError"], json.loads(res["content"][0]["text"])

    def test_expired_only(self) -> None:
        devices = [
            {"id": "old", "expires": "2020-01-01T00:00:00Z"},
            {"id": "never", "expires": "2020-01-01T00:00:00Z", "keyExpiryDisabled": True},
            {"id": "new", "expires": "2999-01-01T00:00:00Z"},
            {"id": "tagged", "expires": "0001-01-01T00:00:00Z"},
        ]
        with self.api({"devices": devices}):
            _, out = self.call("ts_devices_list", expired_only=True)
        self.assertEqual([d["id"] for d in out["devices"]], ["old"])

    def test_invalid_acl_is_reported_as_invalid(self) -> None:
        with self.api({"message": "test(s) failed", "data": []}):
            is_err, out = self.call("ts_acl_validate_or_set", hujson="{}")
        self.assertEqual((is_err, out["ok"]), (True, False))
        with self.api({}):
            is_err, out = self.call("ts_acl_validate_or_set", hujson="{}")
        self.assertEqual((is_err, out["ok"]), (False, True))

    def test_local_control_reports_failure_and_refuses_options(self) -> None:
        failed = {"ok": False, "returncode": 1, "stdout": "", "stderr": "no such peer"}
        with mock.patch.object(ts, "_run_local_ts", return_value=failed) as run:
            self.assertTrue(self.call("ts_local_control", action="ping", target="nas")[0])
            run.reset_mock()
            self.assertTrue(self.call("ts_local_control", action="ping", target="--until-direct")[0])
            run.assert_not_called()


class TestAiJobs(unittest.TestCase):
    def run_worker(self, lines: list, on_start=None) -> dict:
        proc = mock.Mock(stdout=iter(lines), stderr=iter(()))
        proc.poll.return_value = None
        proc.wait.return_value = 0
        jid = "ai_test"
        with mock.patch.object(ai, "find_agy_bin", return_value="agy"), mock.patch.object(
            ai, "_enriched_env", return_value={}
        ), mock.patch.object(ai.subprocess, "Popen", return_value=proc), mock.patch.object(
            ai, "_kill_proc_tree"
        ) as kill, mock.patch.dict(ai._JOBS, {jid: {"status": "running", "created_ts": 0.0}}):
            if on_start:
                on_start(jid)
            with contextlib.suppress(Exception):  # in the hub this is a thread: nobody sees the error
                ai._run_worker(jid, "p", "", "low", 60)
            return {**ai._JOBS[jid], "killed": kill.called}

    @staticmethod
    def delta(text: str) -> str:
        return json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": text}})

    def test_bad_number_in_an_action_does_not_hang_the_job(self) -> None:
        block = '```homelab-actions\n[{"tool":"netops_packet_capture","args":{"max_packets":"lots","duration_s":3}}]\n```'
        job = self.run_worker([self.delta("Looks fine. " + block)])
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["proposed_actions"][0]["args"]["max_packets"], 60)

    def test_switch_actions_that_need_confirmation_ask_for_it(self) -> None:
        for args, needed in (
            ({"action": "restart_switch"}, True),
            ({"action": "delete_vlan", "vlan": 30}, True),
            ({"action": "configure_port", "port_idx": 2, "enable": False}, True),
            ({"action": "controller_service", "op": "stop"}, True),
            ({"action": "controller_service", "op": "status"}, False),
            ({"action": "locate"}, False),
        ):
            with self.subTest(args=args):
                block = json.dumps([{"tool": "netops_unifi_control", "args": args}])
                _, actions = ai.parse_and_validate_actions(f"```homelab-actions\n{block}\n```")
                self.assertIs(actions[0]["confirm_required"], needed)

    def test_unexpected_output_ends_the_job(self) -> None:
        job = self.run_worker(['{"event":"step_update","step_update":"text"}'])
        self.assertEqual(job["status"], "error")
        self.assertTrue(job["killed"])

    def test_cancel_before_the_process_started(self) -> None:
        job = self.run_worker([], on_start=ai.cancel_job)
        self.assertEqual((job["status"], job["killed"]), ("cancelled", True))

    def test_long_answer_is_not_reparsed_for_every_word(self) -> None:
        with mock.patch.object(ai, "parse_and_validate_actions", wraps=ai.parse_and_validate_actions) as parse:
            job = self.run_worker([self.delta("word ")] * 500)
        self.assertEqual(job["response_md"], ("word " * 500).strip())
        self.assertLess(parse.call_count, 100)

    def test_long_prompt_keeps_its_instructions(self) -> None:
        prompt = "PLAYBOOK\n" + "x" * 30000 + "\nInstructions: be brief."
        with mock.patch.object(ai.threading, "Thread") as thread, mock.patch.dict(ai._JOBS, {}, clear=True):
            ai.start_investigation("t", prompt)
        sent = thread.call_args.kwargs["args"][1]
        self.assertIn("PLAYBOOK\n", sent)
        self.assertTrue(sent.endswith("Instructions: be brief."))
        self.assertIn("truncated", sent)
        self.assertLess(len(sent), 20000)


class TestScaffold(unittest.TestCase):
    def test_overwrite_keeps_the_old_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"mine": 1}', encoding="utf-8")
            res = hcfg.scaffold_config(path, overwrite=True)
            backup = Path(res["backup"])
            self.assertEqual(backup.read_text(encoding="utf-8"), '{"mine": 1}')
            self.assertNotIn("mine", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
