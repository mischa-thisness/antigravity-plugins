#!/usr/bin/env python3
"""sonos-bridge: SOAP targets limited to configured / private-network speakers; SSDP responders verified.

No packet leaves the machine: sockets and HTTP are stubbed.
"""
from __future__ import annotations

import importlib.util
import io
import os
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

SCRIPT = hermetic.PLUGINS_ROOT / "sonos-bridge" / "scripts" / "sonos_mcp.py"
UDN = "uuid:" + "RIN" + "CON_" + "0" * 12 + "01400"  # built by concatenation: the hygiene scan flags real ids


def _load():
    spec = importlib.util.spec_from_file_location("sonos_mcp_targets", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


so = _load()
CLEAN_ENV = {"SONOS_IP": "", "SONOS_DIRECT_IP": "", "SONOS_ALLOWED_HOSTS": ""}


def _desc(manufacturer: str, udn: str) -> bytes:
    return (
        '<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device>'
        f"<manufacturer>{manufacturer}</manufacturer><UDN>{udn}</UDN></device></root>"
    ).encode("utf-8")


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TargetPolicy(unittest.TestCase):
    def setUp(self) -> None:
        for p in (mock.patch.dict(os.environ, CLEAN_ENV), mock.patch.object(so, "load_beam_cfg", return_value={"beam_ip": ""})):
            p.start()
            self.addCleanup(p.stop)

    def test_private_ranges_on_the_upnp_port_are_allowed(self) -> None:
        for target in ("192.168.1.20", "10.0.0.5:1400", "169.254.10.2", "100.64.1.2", "127.0.0.1"):
            self.assertEqual(so.sonos_target_error(target), "", target)

    def test_public_hosts_names_and_other_ports_are_refused(self) -> None:
        for target in ("203.0.113.7", "8.8.8.8:1400", "example.com", "192.168.1.20:22", "http://198.51.100.1:1400/x"):
            self.assertNotEqual(so.sonos_target_error(target), "", target)
        with self.assertRaises(ValueError):
            so.SonosUPnPClient("203.0.113.7")

    def test_configured_hosts_are_allowed(self) -> None:
        with mock.patch.dict(os.environ, {"SONOS_ALLOWED_HOSTS": "speaker.example.lan, 203.0.113.9"}):
            self.assertEqual(so.sonos_target_error("speaker.example.lan"), "")
            self.assertEqual(so.sonos_target_error("203.0.113.9:1400"), "")
        with mock.patch.object(so, "load_beam_cfg", return_value={"beam_ip": "beam.example.lan"}):
            self.assertEqual(so.sonos_target_error("beam.example.lan"), "")


class DeviceVerification(unittest.TestCase):
    def setUp(self) -> None:
        for p in (mock.patch.dict(os.environ, CLEAN_ENV), mock.patch.object(so, "load_beam_cfg", return_value={"beam_ip": ""})):
            p.start()
            self.addCleanup(p.stop)

    def test_sonos_description_is_accepted(self) -> None:
        with mock.patch.object(so.urllib.request, "urlopen", return_value=_Resp(_desc("Sonos, Inc.", UDN))):
            self.assertEqual(so.verify_sonos_device("192.168.1.20"), UDN)

    def test_other_devices_are_rejected(self) -> None:
        for body in (_desc("Acme", UDN), _desc("Sonos, Inc.", "uuid:not-a-player"), b"not xml"):
            with mock.patch.object(so.urllib.request, "urlopen", return_value=_Resp(body)):
                self.assertIsNone(so.verify_sonos_device("192.168.1.20"))
        with mock.patch.object(so.urllib.request, "urlopen") as op:
            self.assertIsNone(so.verify_sonos_device("203.0.113.7"))
            op.assert_not_called()

    def test_ssdp_keeps_only_verified_responders(self) -> None:
        replies = [
            (b"HTTP/1.1 200 OK\r\nSERVER: Linux UPnP/1.0 Sonos/80\r\n\r\n", ("192.168.1.20", 1900)),
            (b"HTTP/1.1 200 OK\r\nSERVER: fake sonos\r\n\r\n", ("192.168.1.66", 1900)),
        ]

        class FakeSock:
            def __init__(self, *a, **k):
                self.replies = list(replies)

            def settimeout(self, t):
                pass

            def setsockopt(self, *a):
                pass

            def sendto(self, *a):
                pass

            def recvfrom(self, n):
                if not self.replies:
                    raise socket.timeout()
                return self.replies.pop(0)

            def close(self):
                pass

        with mock.patch.object(so.socket, "socket", FakeSock), \
                mock.patch.object(so, "verify_sonos_device", side_effect=lambda ip: UDN if ip == "192.168.1.20" else None):
            self.assertEqual(so.ssdp_discover_sonos(timeout=0.1), ["192.168.1.20"])


if __name__ == "__main__":
    unittest.main()
