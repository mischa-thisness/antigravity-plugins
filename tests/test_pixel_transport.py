#!/usr/bin/env python3
"""pixel-bridge transport hardening: Tasker host policy, SSH host-key pinning, mDNS connect targets,
SMS fallback and the audit trail. adb, ssh and HTTP are stubbed; no device is contacted."""
from __future__ import annotations

import importlib.util
import socket
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

SCRIPT = hermetic.PLUGINS_ROOT / "pixel-bridge" / "scripts" / "pixel_mcp.py"


def _load():
    spec = importlib.util.spec_from_file_location("pixel_mcp_transport", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


px = _load()


def _cfg(**kw):
    return dict(px.DEFAULT_CONFIG, **kw)


class TaskerHost(unittest.TestCase):
    def test_tailscale_preferred(self) -> None:
        self.assertEqual(px._resolve_http_host(_cfg(tailscale_ip="100.64.0.10", lan_ip="192.0.2.5")), ("100.64.0.10", None))

    def test_plaintext_lan_needs_opt_in(self) -> None:
        with self.assertRaises(px.TaskerUnavailable):
            px._resolve_http_host(_cfg(lan_ip="192.0.2.5"))
        host, warn = px._resolve_http_host(_cfg(lan_ip="192.0.2.5", allow_plaintext_lan=True))
        self.assertEqual(host, "192.0.2.5")
        self.assertIn("plaintext", warn)


class SshPinning(unittest.TestCase):
    def test_host_keys_are_strict(self) -> None:
        with mock.patch.object(px, "load_config", return_value=_cfg(tailscale_ip="100.64.0.10", termux_known_hosts="~/kh")), \
                mock.patch.object(px, "run_cmd", return_value="ok") as run:
            px.termux_ssh("true")
        argv = run.call_args[0][0]
        self.assertIn("StrictHostKeyChecking=yes", argv)
        self.assertNotIn("StrictHostKeyChecking=accept-new", argv)
        self.assertTrue(any(a.startswith("UserKnownHostsFile=") and a.endswith("kh") for a in argv))


class MdnsTargets(unittest.TestCase):
    def _resolve(self, cfg):
        connects = []

        def run(argv, timeout=0):
            if argv[1:] == ["devices"]:
                return "List of devices attached\n"
            if argv[1] == "connect":
                connects.append(argv[2])
                return f"connected to {argv[2]}"
            return ""

        with mock.patch.object(px, "run_cmd", side_effect=run), \
                mock.patch.object(px, "_discover_mdns_adb_endpoints", return_value=["198.51.100.66:41234"]):
            return px.resolve_adb_serial(cfg), connects

    def test_only_configured_hosts_are_connected(self) -> None:
        target, connects = self._resolve(_cfg(tailscale_ip="100.64.0.10"))
        self.assertEqual(target, "100.64.0.10:41234")
        self.assertEqual(connects, ["100.64.0.10:41234"])

    def test_no_configured_host_means_no_auto_connect(self) -> None:
        target, connects = self._resolve(_cfg())
        self.assertIsNone(target)
        self.assertEqual(connects, [])


class SmsFallback(unittest.TestCase):
    def _send(self, exc):
        with mock.patch.object(px, "load_config", return_value=_cfg(tailscale_ip="100.64.0.10")), \
                mock.patch.object(px, "audit_log"), \
                mock.patch.object(px, "tasker_request", side_effect=exc), \
                mock.patch.object(px, "termux_ssh", return_value="sent") as termux:
            try:
                px.handle_tool("pixel_sms_send", {"number": "+15550100", "message": "hi"})
                return termux.called, None
            except RuntimeError as err:
                return termux.called, err

    def test_refused_connection_falls_back(self) -> None:
        for exc in (urllib.error.URLError(ConnectionRefusedError()), ConnectionRefusedError(), urllib.error.URLError(socket.gaierror())):
            called, err = self._send(exc)
            self.assertTrue(called, exc)
            self.assertIsNone(err)

    def test_timeout_or_error_reply_does_not_resend(self) -> None:
        http_err = urllib.error.HTTPError("http://100.64.0.10:1821/sms/send", 500, "err", {}, None)
        for exc in (urllib.error.URLError(socket.timeout("timed out")), TimeoutError(), http_err, ValueError("bad json")):
            called, err = self._send(exc)
            self.assertFalse(called, exc)
            self.assertIsNotNone(err)


class AuditTrail(unittest.TestCase):
    def test_command_is_kept_as_head_and_hash(self) -> None:
        out = px._redact_audit_value({"command": "pm list packages --user 0", "message": "private text"})
        self.assertTrue(out["command"].startswith("pm list packages --user 0"))
        self.assertIn("sha256:", out["command"])
        self.assertEqual(out["message"], "<redacted>")

    def test_credentials_in_commands_are_masked(self) -> None:
        out = px._redact_audit_value({"command": "curl -H 'Authorization: Bearer abcdefghijkl' https://example.com?token=zzzz"})
        self.assertNotIn("abcdefghijkl", out["command"])
        self.assertNotIn("zzzz", out["command"])


if __name__ == "__main__":
    unittest.main()
