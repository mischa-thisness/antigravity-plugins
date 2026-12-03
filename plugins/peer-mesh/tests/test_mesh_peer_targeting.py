#!/usr/bin/env python3
"""Peer Mesh MCP client: the mesh bearer token only goes to desktop daemons behind tailscale serve.

No network: urllib.request.urlopen is replaced by a recorder, so every outbound request is captured
and asserted on instead of being sent.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="peer-mesh-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ.pop("PEER_MESH_TOKEN", None)
os.environ.pop("PEER_MESH_KEY", None)
os.environ.pop("PEER_MESH_ALLOW_ANY_PEER_URL", None)

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import peer_mesh_mcp  # noqa: E402

MESH_VALUE = "unit-test-mesh-bearer-0123456789-abcdef"
PHONE_VALUE = "unit-test-phone-scoped-value"
ANDROID = {"os": "android", "url": "http://100.64.0.13:1821", "tailscale_ip": "100.64.0.13", "lan_ip": "192.0.2.13"}
CFG = {
    "self": "alpha",
    "port": 18789,
    "peers": {
        "alpha": {"os": "linux", "url": "https://alpha.example.ts.net:8443"},
        "beta": {"os": "linux", "url": "https://beta.example.ts.net:8443"},
        "plainhttp": {"os": "linux", "url": "http://beta.example.ts.net:8443"},
        "foreign": {"os": "linux", "url": "https://attacker.example"},
        "phone": ANDROID,
    },
}


class _Recorder:
    def __init__(self, status: int = 401) -> None:
        self.requests = []
        self.status = status

    def __call__(self, req, timeout=None, context=None):  # noqa: ANN001
        self.requests.append(req)
        raise urllib.error.HTTPError(req.full_url, self.status, "denied", {}, None)

    def all_header_values(self) -> str:
        return json.dumps([dict(r.header_items()) for r in self.requests])


class MobileHeaderTests(unittest.TestCase):
    def setUp(self) -> None:
        peer_mesh_mcp._MOBILE_EP_CACHE.clear()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(peer_mesh_mcp, "_load_pixel_cfg", return_value={}).start()

    def _secrets(self, data: dict) -> None:
        mock.patch.object(peer_mesh_mcp, "_load_pixel_secrets", return_value=data).start()

    def test_headers_carry_only_the_phone_scoped_value(self) -> None:
        self._secrets({"tasker_token": PHONE_VALUE})
        hdrs = peer_mesh_mcp._mobile_http_headers()
        self.assertEqual(hdrs["Authorization"], "Bearer " + PHONE_VALUE)
        self.assertNotIn("X-Mesh-Token", hdrs)
        self._secrets({})
        self.assertNotIn("Authorization", peer_mesh_mcp._mobile_http_headers())

    def test_status_probe_never_sends_the_mesh_token(self) -> None:
        for secrets in ({"tasker_token": PHONE_VALUE}, {}):
            with self.subTest(has_phone_value=bool(secrets)):
                self._secrets(secrets)
                peer_mesh_mcp._MOBILE_EP_CACHE.clear()
                rec = _Recorder(status=401)
                with mock.patch.object(peer_mesh_mcp.urllib.request, "urlopen", rec), \
                        mock.patch.object(peer_mesh_mcp.socket, "create_connection", side_effect=OSError("no")):
                    res = peer_mesh_mcp._probe_mobile_endpoints("phone", ANDROID, MESH_VALUE, force=True)
                self.assertTrue(rec.requests, "the status endpoint should have been probed")
                self.assertNotIn(MESH_VALUE, rec.all_header_values())
                self.assertTrue(str(res.get("status_service") or "").startswith("auth-required"))

    def test_ping_notify_never_sends_the_mesh_token(self) -> None:
        self._secrets({"tasker_token": PHONE_VALUE})
        rec = _Recorder(status=403)
        with mock.patch.object(peer_mesh_mcp.urllib.request, "urlopen", rec), \
                mock.patch.object(peer_mesh_mcp, "_resolve_pinned_adb", return_value=None), \
                mock.patch.object(peer_mesh_mcp.subprocess, "run", side_effect=AssertionError("no ssh in tests")),\
                mock.patch.object(peer_mesh_mcp.subprocess, "Popen", side_effect=AssertionError("no subprocess")):
            try:
                peer_mesh_mcp._run_mobile_action(CFG, MESH_VALUE, "alpha", "phone", dict(ANDROID, ssh=""), {"action": "ping_notify"})
            except AssertionError:
                pass  # the Termux SSH fallback is not under test here
        self.assertEqual(len(rec.requests), 1)
        self.assertNotIn(MESH_VALUE, rec.all_header_values())


class DaemonTargetTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.pop("PEER_MESH_ALLOW_ANY_PEER_URL", None)

    def test_base_url_accepts_self_and_tailnet_https(self) -> None:
        self.assertEqual(peer_mesh_mcp._peer_base_url(CFG, "alpha", CFG["peers"]["alpha"]), "http://127.0.0.1:18789")
        self.assertEqual(peer_mesh_mcp._peer_base_url(CFG, "beta", CFG["peers"]["beta"]), "https://beta.example.ts.net:8443")

    def test_base_url_refuses_android_plain_http_and_foreign_hosts(self) -> None:
        for name in ("phone", "plainhttp", "foreign"):
            with self.subTest(peer=name):
                with self.assertRaises(ValueError):
                    peer_mesh_mcp._peer_base_url(CFG, name, CFG["peers"][name])

    def test_http_call_refuses_before_any_request(self) -> None:
        rec = _Recorder()
        with mock.patch.object(peer_mesh_mcp.urllib.request, "urlopen", rec):
            for name in ("phone", "plainhttp", "foreign"):
                with self.subTest(peer=name), self.assertRaises(ValueError):
                    peer_mesh_mcp._http_call(CFG["peers"][name], MESH_VALUE, "GET", "/v1/status")
        self.assertEqual(rec.requests, [])

    def test_peer_names_never_match_by_substring(self) -> None:
        import mesh_watch

        cfg = {"self": "alpha", "peers": {"mac-mini": {"os": "darwin"}, "mac-workstation": {"os": "darwin"}}}
        self.assertEqual(peer_mesh_mcp._resolve_peer(cfg, "MAC-MINI")[0], "mac-mini")
        for query in ("mac", "mini", "workstation"):
            with self.subTest(query=query):
                with self.assertRaises(ValueError):
                    peer_mesh_mcp._resolve_peer(cfg, query)
                with self.assertRaises(SystemExit):
                    mesh_watch._peer_url(cfg, query)

    def test_daemon_peer_listing_excludes_android(self) -> None:
        self.assertNotIn("phone", [p for p, _ in peer_mesh_mcp._daemon_peers(CFG)])

    def test_weak_client_token_is_refused(self) -> None:
        cfg_dir = Path(_TMP_HOME) / ".config" / "antigravity-mesh"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(peer_mesh_mcp, "PEERS_FILE", cfg_dir / "peers.json"), \
                mock.patch.object(peer_mesh_mcp, "TOKEN_FILE", cfg_dir / "token"):
            (cfg_dir / "peers.json").write_text(json.dumps(CFG), encoding="utf-8")
            (cfg_dir / "token").write_text("\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                peer_mesh_mcp._load_config()
            (cfg_dir / "token").write_text(MESH_VALUE + "\n", encoding="utf-8")
            self.assertEqual(peer_mesh_mcp._load_config()[1], MESH_VALUE)


if __name__ == "__main__":
    unittest.main()
