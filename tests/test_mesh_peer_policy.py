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

    def test_credential_prefers_client_key_then_shared_token(self) -> None:
        import tempfile

        key = "unit-test-client-key-value-0123456789"
        shared = "unit-test-shared-mesh-value-0123456789"
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {}, clear=False):
            for env in (policy.CLIENT_KEY_ENV, policy.LEGACY_TOKEN_ENV):
                os.environ.pop(env, None)
            tok_file = Path(d) / "token"
            self.assertEqual(policy.find_mesh_credential(tok_file), ("", ""))
            self.assertFalse(policy.mesh_credential_configured(tok_file))
            with self.assertRaises(RuntimeError):
                policy.load_mesh_credential(tok_file)
            tok_file.write_text(shared + "\n", encoding="utf-8")
            self.assertEqual(policy.load_mesh_credential(tok_file), shared)
            (Path(d) / "client_key").write_text("﻿" + key + "\n", encoding="utf-8")
            self.assertEqual(policy.find_mesh_credential(tok_file), (key, str(Path(d) / "client_key")))
            os.environ[policy.LEGACY_TOKEN_ENV] = "unit-test-env-shared-value-0123456789"
            self.assertEqual(policy.load_mesh_credential(tok_file), "unit-test-env-shared-value-0123456789")
            os.environ[policy.CLIENT_KEY_ENV] = "unit-test-env-client-key-0123456789ab"
            self.assertEqual(policy.load_mesh_credential(tok_file), "unit-test-env-client-key-0123456789ab")
            os.environ[policy.CLIENT_KEY_ENV] = "short"
            with self.assertRaises(RuntimeError) as cm:
                policy.load_mesh_credential(tok_file)
            self.assertNotIn("short", str(cm.exception).replace("shorter", ""))

    def test_peer_names_resolve_exactly_never_by_substring(self) -> None:
        peers = {"mac-mini": {}, "mac-workstation": {}, "Linux-Box": {}}
        self.assertEqual(policy.resolve_peer_name(peers, "mac-mini"), "mac-mini")
        self.assertEqual(policy.resolve_peer_name(peers, " MAC-WORKSTATION "), "mac-workstation")
        self.assertEqual(policy.resolve_peer_name(peers, "linux-box"), "Linux-Box")
        with self.assertRaises(ValueError) as cm:
            policy.resolve_peer_name(peers, "mac")
        self.assertIn("mac-mini, mac-workstation", str(cm.exception))
        with self.assertRaises(ValueError):
            policy.resolve_peer_name(peers, "")
        with self.assertRaises(ValueError) as cm:
            policy.resolve_peer_name({"Box": {}, "box": {}}, "BOX")
        self.assertIn("ambiguous", str(cm.exception))

    def test_desktop_peer_pick_skips_phones_and_honours_role_flags(self) -> None:
        url = "https://{}.example.ts.net:8443"
        cfg = {
            "self": "alpha",
            "peers": {
                "phone": {"os": "android", "url": "http://100.64.0.13:1821"},
                "noos": {"url": url.format("noos")},
                "alpha": {"os": "linux", "url": url.format("alpha")},
                "beta": {"os": "windows", "url": url.format("beta"), "beeper": False},
                "gamma": {"os": "darwin", "url": url.format("gamma")},
                "delta": {"os": "linux", "url": url.format("delta"), "beeper": True},
            },
        }
        self.assertEqual(policy.pick_desktop_peer(cfg)[0], "beta")
        self.assertEqual(policy.pick_desktop_peer(cfg, role="life_os")[0], "beta")
        self.assertEqual(policy.pick_desktop_peer(cfg, role="beeper")[0], "delta")
        no_flag = {"self": "alpha", "peers": {k: v for k, v in cfg["peers"].items() if k != "delta"}}
        self.assertEqual(policy.pick_desktop_peer(no_flag, role="beeper")[0], "gamma")
        self.assertEqual(policy.pick_desktop_peer(cfg, "GAMMA", role="beeper")[0], "gamma")
        self.assertEqual(policy.pick_desktop_peer(cfg, "alpha")[0], "beta", "naming self falls back to auto-pick")
        for bad in ("phone", "noos", "gam", "nosuch"):
            with self.subTest(preferred=bad), self.assertRaises(ValueError):
                policy.pick_desktop_peer(cfg, bad)
        only_phone = {"self": "alpha", "peers": {"phone": cfg["peers"]["phone"]}}
        self.assertEqual(policy.pick_desktop_peer(only_phone), ("", None))

    def test_vendored_copies_are_identical(self) -> None:
        want = CANONICAL.read_bytes()
        for plugin in COPIES:
            with self.subTest(plugin=plugin):
                copy = hermetic.PLUGINS_ROOT / plugin / "scripts" / "mesh_peer_policy.py"
                self.assertTrue(copy.is_file(), f"{copy} missing")
                self.assertEqual(copy.read_bytes(), want, f"{copy} drifted from {CANONICAL}")


if __name__ == "__main__":
    unittest.main()
