#!/usr/bin/env python3
"""Hermetic tests for sonos_mcp: which speaker a call reaches, and who may count as a speaker."""
from __future__ import annotations

import io
import os
import socket
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sonos_mcp as so  # noqa: E402

UDN = "uuid:RINCON_" + "0" * 12 + "01400"
BEAM_IP = "192.168.1.20"
KITCHEN_IP = "192.168.1.21"
GROUPS = [
    {"members": [{"room": "Living Room", "uuid": "RINCON_BEAM", "ip": BEAM_IP}]},
    {"members": [{"room": "Kitchen", "uuid": "RINCON_KITCHEN", "ip": KITCHEN_IP}]},
]


class Base(unittest.TestCase):
    def setUp(self) -> None:
        cfg = {"beam_ip": BEAM_IP, "beam_room": "beam", "beam_rincon": "RINCON_BEAM"}
        self.soap: List[Tuple[str, str]] = []
        self.commands: List[List[str]] = []

        def soap_call(client: Any, path: str, service: str, action: str, params: Any = None, timeout: Any = None) -> Any:
            self.soap.append((client.host, action))
            return so.ET.fromstring("<r/>")

        for p in (
            mock.patch.dict(os.environ, {"SONOS_ALLOWED_HOSTS": ""}),
            mock.patch.object(so, "load_beam_cfg", return_value=cfg),
            mock.patch.object(so, "_tcp_reachable", return_value=True),
            mock.patch.object(so.SonosUPnPClient, "get_zone_groups", return_value=GROUPS),
            mock.patch.object(so.SonosUPnPClient, "soap_call", soap_call),
            mock.patch.object(so, "run_cmd", side_effect=lambda argv, timeout=15.0: self.commands.append(argv) or "done"),
            mock.patch.object(so, "SONOS_BEAM", None),
            mock.patch.object(so, "BEAM_WIN", None),
            mock.patch.object(so, "SONOS_CLI", None),
        ):
            p.start()
            self.addCleanup(p.stop)

    def call(self, name: str, **args: Any) -> Dict[str, Any]:
        return so.handle_tool(name, args)


class TestRoomSelection(Base):
    def test_a_known_room_is_used(self) -> None:
        self.call("sonos_playback", action="pause", room="kitchen")
        self.assertEqual(self.soap, [(KITCHEN_IP, "Pause")])

    def test_an_unknown_room_is_an_error_not_the_default_speaker(self) -> None:
        with self.assertRaisesRegex(ValueError, "Bedroom.*Kitchen, Living Room"):
            self.call("sonos_volume", action="set", value="60", room="Bedroom")
        self.assertEqual(self.soap, [])

    def test_the_configured_default_name_still_means_the_default_speaker(self) -> None:
        self.call("sonos_playback", action="pause", room="Beam")
        self.assertEqual(self.soap, [(BEAM_IP, "Pause")])

    def test_joining_an_unknown_room_is_an_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "not found"):
            self.call("sonos_group", action="join", room="Kitchen", to="Bedroom")
        self.assertEqual(self.soap, [])

    def test_optical_input_never_borrows_another_speakers_id(self) -> None:
        self.assertIsNone(so.find_speaker_in_groups(GROUPS, ip="10.9.9.9"))
        self.assertEqual(so.find_speaker_in_groups(GROUPS[:1], ip="10.9.9.9")["uuid"], "RINCON_BEAM")


class TestHelperCli(Base):
    def test_mac_helper_is_told_which_room(self) -> None:
        with mock.patch.object(so, "SONOS_BEAM", "sonos-beam"):
            self.call("sonos_announce", action="chime", room="Kitchen")
            self.call("sonos_announce", action="chime")
        self.assertEqual(self.commands, [["sonos-beam", "--ip", KITCHEN_IP, "chime"], ["sonos-beam", "chime"]])

    def test_windows_helper_is_only_used_for_the_default_speaker(self) -> None:
        with mock.patch.object(so, "BEAM_WIN", "BeamWin.exe"):
            self.call("sonos_eq_and_hardware", setting="preset", value="night")
            self.call("sonos_eq_and_hardware", setting="preset", value="night", ip=BEAM_IP)
            self.assertEqual(self.commands, [["BeamWin.exe", "preset", "night"]] * 2)
            self.call("sonos_eq_and_hardware", setting="preset", value="night", room="Kitchen")
        self.assertEqual(len(self.commands), 2)
        self.assertEqual({host for host, _ in self.soap}, {KITCHEN_IP})

    def test_text_is_never_read_as_an_option(self) -> None:
        with mock.patch.object(so, "SONOS_BEAM", "sonos-beam"):
            self.call("sonos_announce", action="tts", text="-5 degrees outside")
        self.assertEqual(self.commands[0][-1], " -5 degrees outside")
        with mock.patch.object(so, "SONOS_CLI", "sonos"):
            for args in ({"action": "play_url", "target": "--config=/tmp/x"}, {"action": "scene_apply", "target": "--help"}):
                with self.assertRaises(ValueError):
                    self.call("sonos_favorites_and_media", **args)
        self.assertEqual(len(self.commands), 1)


class TestTargets(Base):
    def test_local_addresses_on_the_sonos_port_are_allowed(self) -> None:
        for target in ("192.168.1.20", "10.0.0.5:1400", "169.254.10.2", "100.64.1.2", "127.0.0.1"):
            self.assertEqual(so.sonos_target_error(target), "", target)

    def test_everything_else_is_refused(self) -> None:
        for target in ("8.8.4.4", "8.8.8.8:1400", "example.com", "192.168.1.20:22", "http://8.8.8.8:1400/x"):
            self.assertNotEqual(so.sonos_target_error(target), "", target)
        with self.assertRaises(ValueError):
            self.call("sonos_volume", action="get", ip="192.168.1.1:80")
        self.assertEqual(self.soap, [])

    def test_a_configured_host_name_is_allowed(self) -> None:
        with mock.patch.dict(os.environ, {"SONOS_ALLOWED_HOSTS": "speaker.example.lan"}):
            self.assertEqual(so.sonos_target_error("speaker.example.lan"), "")


class TestDiscovery(Base):
    @staticmethod
    def _desc(manufacturer: str, udn: str) -> io.BytesIO:
        return io.BytesIO(
            f'<root xmlns="urn:schemas-upnp-org:device-1-0"><device><manufacturer>{manufacturer}</manufacturer>'
            f"<UDN>{udn}</UDN></device></root>".encode("utf-8")
        )

    def test_only_a_real_sonos_description_counts(self) -> None:
        for body, ok in ((self._desc("Sonos, Inc.", UDN), True), (self._desc("Acme", UDN), False), (self._desc("Sonos, Inc.", "uuid:x"), False), (io.BytesIO(b"no"), False)):
            with mock.patch.object(so.urllib.request, "urlopen", return_value=body):
                self.assertIs(so.is_sonos_device(BEAM_IP), ok)

    def test_an_imposter_that_answers_first_is_skipped(self) -> None:
        replies = [(b"SERVER: fake sonos", ("192.168.1.66", 1900)), (b"SERVER: Sonos/80", (BEAM_IP, 1900))]
        sock = mock.Mock()
        sock.recvfrom.side_effect = [*replies, socket.timeout()]
        with mock.patch.object(so.socket, "socket", return_value=sock), mock.patch.object(so, "is_sonos_device", side_effect=lambda ip: ip == BEAM_IP):
            self.assertEqual(so.ssdp_discover_sonos(timeout=0.1), [BEAM_IP])


if __name__ == "__main__":
    unittest.main()
