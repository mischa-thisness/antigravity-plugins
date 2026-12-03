#!/usr/bin/env python3
"""mesh_peer_policy: which daemon URLs may receive the Peer Mesh bearer token.

Pure-function tests; nothing here opens a socket. The policy file is vendored into each plugin that
talks to mesh daemons, so this suite also keeps every copy byte-identical.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

CANONICAL = hermetic.PLUGINS_ROOT / "peer-mesh" / "scripts" / "mesh_peer_policy.py"
COPIES = ("life-os", "cortex-memory", "colab-cloud-hub", "grokbot-bridge")


def _load():
    spec = importlib.util.spec_from_file_location("mesh_peer_policy_under_test", CANONICAL)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


policy = _load()


class MeshPeerPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.pop(policy.ALLOW_ANY_PEER_URL_ENV, None)

    def test_accepts_loopback_and_tailnet_https(self) -> None:
        for url in (
            "http://127.0.0.1:18789",
            "http://localhost:18789",
            "http://[::1]:18789",
            "https://box.example.ts.net:8443",
            "https://box.example.ts.net:8443/",
            "https://100.64.0.12:8443",
            "https://100.127.255.254",
            "https://[fd7a:115c:a1e0::5]:8443",
        ):
            with self.subTest(url=url):
                self.assertEqual(policy.mesh_peer_url_error(url, {"os": "linux"}), "")

    def test_rejects_plain_http_and_foreign_hosts(self) -> None:
        for url in (
            "http://box.example.ts.net:8443",
            "http://100.64.0.13:1821",
            "https://attacker.example",
            "https://box.example.ts.net@attacker.example",
            "https://ts.net",
            "https://100.128.0.1",
            "https://192.168.1.20:8443",
            "ftp://box.example.ts.net",
            "",
            "not a url",
        ):
            with self.subTest(url=url):
                self.assertNotEqual(policy.mesh_peer_url_error(url, {"os": "linux"}), "")

    def test_android_peers_never_qualify(self) -> None:
        for url in ("https://phone.example.ts.net:8443", "http://127.0.0.1:1821"):
            with self.subTest(url=url):
                self.assertIn("android", policy.mesh_peer_url_error(url, {"os": "Android"}))
        with mock.patch.dict(os.environ, {policy.ALLOW_ANY_PEER_URL_ENV: "1"}):
            self.assertIn("android", policy.mesh_peer_url_error("https://phone.example.ts.net", {"os": "android"}))

    def test_override_env_lifts_host_rule_only(self) -> None:
        with mock.patch.dict(os.environ, {policy.ALLOW_ANY_PEER_URL_ENV: "1"}):
            self.assertEqual(policy.mesh_peer_url_error("http://192.168.1.20:18789", {"os": "linux"}), "")
            self.assertNotEqual(policy.mesh_peer_url_error("file:///etc/passwd"), "")

    def test_require_returns_normalized_url_or_raises(self) -> None:
        self.assertEqual(policy.require_mesh_peer_url("https://box.example.ts.net:8443/", {}), "https://box.example.ts.net:8443")
        with self.assertRaises(ValueError) as cm:
            policy.require_mesh_peer_url("https://attacker.example", {}, "evil")
        self.assertIn("evil", str(cm.exception))

    def test_vendored_copies_are_identical(self) -> None:
        want = CANONICAL.read_bytes()
        for plugin in COPIES:
            with self.subTest(plugin=plugin):
                copy = hermetic.PLUGINS_ROOT / plugin / "scripts" / "mesh_peer_policy.py"
                self.assertTrue(copy.is_file(), f"{copy} missing")
                self.assertEqual(copy.read_bytes(), want, f"{copy} drifted from {CANONICAL}")


if __name__ == "__main__":
    unittest.main()
