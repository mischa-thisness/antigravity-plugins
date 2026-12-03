#!/usr/bin/env python3
"""Peer Mesh daemon caller attribution: forwarding and Tailscale identity headers are only trusted
when the connection came through `tailscale serve` on loopback, and only serve's own (last) hop."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="peer-mesh-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import peer_daemon  # noqa: E402

IP_MAP = {"100.64.0.10": "alpha", "100.64.0.12": "beta"}


class CallerAttributionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(peer_daemon, "_ip_to_peer_map", return_value=dict(IP_MAP)).start()
        mock.patch.object(peer_daemon, "_self_peer_name", return_value="alpha").start()

    def caller(self, client: str, headers: dict) -> dict:
        return peer_daemon._extract_caller(headers, client, request_path="/v1/exec")

    def test_serve_hop_identifies_the_peer(self) -> None:
        c = self.caller("127.0.0.1", {"X-Forwarded-For": "100.64.0.12"})
        self.assertEqual((c["source_peer"], c["source_ip"]), ("beta", "100.64.0.12"))
        self.assertEqual(c["untrusted_headers"], {})

    def test_spoofed_first_hop_cannot_claim_another_peer_or_self(self) -> None:
        # Client sends "X-Forwarded-For: <self ip>"; serve appends the real address after it.
        c = self.caller("127.0.0.1", {"X-Forwarded-For": "100.64.0.10, 100.64.0.77"})
        self.assertEqual(c["source_ip"], "100.64.0.77")
        self.assertNotEqual(c["source_peer"], "alpha")
        self.assertIn("x_forwarded_for", c["untrusted_headers"])

    def test_direct_remote_client_headers_are_ignored(self) -> None:
        c = self.caller(
            "100.64.0.77",
            {"X-Forwarded-For": "100.64.0.10", "Tailscale-User-Login": "someone@example.com", "X-Mesh-From": "alpha"},
        )
        self.assertEqual(c["source_ip"], "100.64.0.77")
        self.assertNotEqual(c["source_peer"], "alpha")
        self.assertFalse(c["source_peer"].startswith("tailnet:"))
        self.assertEqual(c["untrusted_headers"]["tailscale_user_login"], "someone@example.com")
        self.assertIn("x_forwarded_for", c["untrusted_headers"])

    def test_local_call_without_forwarding_is_self(self) -> None:
        c = self.caller("127.0.0.1", {"Tailscale-User-Login": "someone@example.com"})
        self.assertEqual(c["source_peer"], "alpha")
        self.assertEqual(c["untrusted_headers"], {"tailscale_user_login": "someone@example.com"})

    def test_tailscale_login_trusted_only_through_serve(self) -> None:
        c = self.caller("127.0.0.1", {"X-Forwarded-For": "100.64.0.88", "Tailscale-User-Login": "someone@example.com"})
        self.assertEqual(c["source_peer"], "tailnet:someone@example.com")

    def test_untrusted_headers_are_stored_with_the_event(self) -> None:
        c = self.caller("100.64.0.77", {"X-Forwarded-For": "100.64.0.10"})
        with mock.patch.object(peer_daemon, "_db_insert_event") as insert, \
                mock.patch.object(peer_daemon, "_maybe_notify_hud"), \
                mock.patch.object(peer_daemon, "_broadcast_sse"), \
                mock.patch.object(peer_daemon, "_log_rich"):
            ev = peer_daemon._begin_job(c, "exec", "echo hi", {})
        self.addCleanup(peer_daemon.ACTIVE_JOBS.pop, ev["id"], None)
        self.assertEqual(ev["detail"]["untrusted_headers"], {"x_forwarded_for": "100.64.0.10"})
        insert.assert_called_once()


class NotifyDefaultTests(unittest.TestCase):
    def test_default_mode_alerts_on_interactive_remote_runs(self) -> None:
        with mock.patch.object(peer_daemon, "SETTINGS_FILE", Path(_TMP_HOME) / "no-such-settings.json"):
            self.assertEqual(peer_daemon._load_settings()["notify_mode"], "interactive")

    def test_explicit_off_is_kept(self) -> None:
        f = Path(_TMP_HOME) / "settings-off.json"
        f.write_text(json.dumps({"notify_mode": "off"}), encoding="utf-8")
        with mock.patch.object(peer_daemon, "SETTINGS_FILE", f):
            self.assertEqual(peer_daemon._load_settings()["notify_mode"], "off")


if __name__ == "__main__":
    unittest.main()
