#!/usr/bin/env python3
"""Personal-data egress defaults (docs/DATA-FLOWS.md): Pixel notifications and the OSINT sweep.

Everything is stubbed: no adb, SSH, Tasker or third-party HTTP call is made.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

PIXEL_SCRIPTS = hermetic.PLUGINS_ROOT / "pixel-bridge" / "scripts"
PRIVACY_SCRIPTS = hermetic.PLUGINS_ROOT / "privacy-counsel" / "scripts"


def _load(path: Path, name: str):
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.pop(0)


DUMPSYS = """
  NotificationRecord(0x1: pkg=com.example.bank user=UserHandle{0} id=7 tag=null importance=4 key=k)
        android.title=String (Bank)
        android.text=String (Your verification code is 482913)
"""


class PixelNotifications(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.px = _load(PIXEL_SCRIPTS / "pixel_mcp.py", "pixel_mcp_egress")

    def _call(self, cfg_extra: dict) -> tuple:
        cfg = dict(self.px.DEFAULT_CONFIG, **cfg_extra)
        with mock.patch.object(self.px, "load_config", return_value=cfg), \
                mock.patch.object(self.px, "audit_log"), \
                mock.patch.object(self.px, "adb_cmd", return_value=DUMPSYS) as adb:
            res = self.px.handle_tool("pixel_notifications", {"source": "adb"})
        return json.loads(res["content"][0]["text"]), adb.call_args[0][0]

    def test_default_is_redacted_and_masked(self) -> None:
        self.assertFalse(self.px.DEFAULT_CONFIG["unredacted_notifications"])
        payload, argv = self._call({})
        self.assertNotIn("--noredact", argv)
        self.assertEqual(payload["source"], "adb_dumpsys")
        self.assertNotIn("482913", json.dumps(payload))

    def test_opt_in_returns_raw_content(self) -> None:
        payload, argv = self._call({"unredacted_notifications": True})
        self.assertIn("--noredact", argv)
        self.assertIn("482913", json.dumps(payload))

    def test_tasker_and_termux_payloads_are_masked(self) -> None:
        cfg = dict(self.px.DEFAULT_CONFIG)
        tasker = {"notifications": [{"package": "com.example", "text": "OTP 99881"}]}
        with mock.patch.object(self.px, "load_config", return_value=cfg), \
                mock.patch.object(self.px, "audit_log"), \
                mock.patch.object(self.px, "_resolve_http_host", return_value=("127.0.0.1", None)), \
                mock.patch.object(self.px, "tasker_request", return_value=tasker):
            res = self.px.handle_tool("pixel_notifications", {"source": "tasker"})
        self.assertNotIn("99881", res["content"][0]["text"])
        termux = json.dumps([{"packageName": "com.example", "content": "Sign-in code 1234"}])
        with mock.patch.object(self.px, "load_config", return_value=cfg), \
                mock.patch.object(self.px, "audit_log"), \
                mock.patch.object(self.px, "termux_ssh", return_value=termux):
            res = self.px.handle_tool("pixel_notifications", {"source": "termux"})
        self.assertNotIn("1234", res["content"][0]["text"])

    def test_sms_list_is_masked_on_both_transports(self) -> None:
        cfg = dict(self.px.DEFAULT_CONFIG)
        tasker = [{"number": "+15550000000", "body": "Your verification code is 482913."}]
        with mock.patch.object(self.px, "load_config", return_value=cfg),                 mock.patch.object(self.px, "audit_log"),                 mock.patch.object(self.px, "_resolve_http_host", return_value=("127.0.0.1", None)),                 mock.patch.object(self.px, "tasker_request", return_value=tasker):
            res = self.px.handle_tool("pixel_sms_list", {})
        self.assertNotIn("482913", res["content"][0]["text"])
        self.assertIn("+15550000000", res["content"][0]["text"])
        termux = json.dumps([{"number": "+15550000000", "body": "G-551177 is your sign-in code"}])
        with mock.patch.object(self.px, "load_config", return_value=cfg),                 mock.patch.object(self.px, "audit_log"),                 mock.patch.object(self.px, "_resolve_http_host", side_effect=self.px.TaskerUnavailable("no host")),                 mock.patch.object(self.px, "termux_ssh", return_value=termux):
            res = self.px.handle_tool("pixel_sms_list", {})
        self.assertNotIn("551177", res["content"][0]["text"])
        with mock.patch.object(self.px, "load_config", return_value=dict(cfg, unredacted_notifications=True)),                 mock.patch.object(self.px, "audit_log"),                 mock.patch.object(self.px, "_resolve_http_host", side_effect=self.px.TaskerUnavailable("no host")),                 mock.patch.object(self.px, "termux_ssh", return_value=termux):
            res = self.px.handle_tool("pixel_sms_list", {})
        self.assertIn("551177", res["content"][0]["text"])

    def test_code_at_end_of_sentence_is_masked(self) -> None:
        self.assertNotIn("482913", self.px.mask_otp_text("Your verification code is 482913."))


class OsintSweepEgress(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sweep = _load(PRIVACY_SCRIPTS / "weekly_osint_sweep.py", "weekly_osint_sweep_egress")

    def _run(self, argv: list, env: dict) -> dict:
        data_dir = hermetic.fresh_dir("osint-")
        calls = []

        def _stub(name):
            def run(*a, **k):
                calls.append(name)
                return {"module": name, "status": "stubbed"}
            return run

        patches = [mock.patch.object(self.sweep, fn, _stub(fn)) for fn in ("run_xposedornot", "run_hudson_rock", "run_hibp", "run_serper_broker_dorks", "run_maigret")]
        patches.append(mock.patch.object(self.sweep.pr, "check_whois_domains", _stub("whois")))
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(sys, "argv", ["sweep", "--data-dir", str(data_dir), *argv]):
            for p in patches:
                p.start()
            try:
                with redirect_stdout(out):
                    self.sweep.main()
            finally:
                for p in patches:
                    p.stop()
        report = json.loads(out.getvalue())
        report["_calls"] = calls
        return report

    def test_third_party_lookups_need_an_explicit_opt_in(self) -> None:
        env = {self.sweep.THIRD_PARTY_ENV: "", "SERPER_API_KEY": "placeholder"}
        report = self._run(["--emails", "user@example.com", "--name", "Example Person", "--domains", "example.com"], env)
        self.assertEqual(report["_calls"], ["whois"])
        egress = report["third_party_egress"]
        self.assertFalse(egress["allowed"])
        services = {s["service"] for s in egress["services"]}
        self.assertTrue({"api.xposedornot.com", "cavalier.hudsonrock.com", "google.serper.dev"} <= services)
        self.assertNotIn("user@example.com", json.dumps(egress))

    def test_flag_or_env_allows_the_run(self) -> None:
        report = self._run(["--emails", "user@example.com", "--allow-third-party"], {self.sweep.THIRD_PARTY_ENV: ""})
        self.assertIn("run_xposedornot", report["_calls"])
        report = self._run(["--emails", "user@example.com"], {self.sweep.THIRD_PARTY_ENV: "1"})
        self.assertIn("run_hudson_rock", report["_calls"])


if __name__ == "__main__":
    unittest.main()
