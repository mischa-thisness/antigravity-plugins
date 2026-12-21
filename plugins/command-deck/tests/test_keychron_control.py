#!/usr/bin/env python3
"""Isolated unit tests for Command Deck's Keychron keyboard & mouse control module."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import keychron_control as kc  # noqa: E402
import command_deck_mcp as mcp  # noqa: E402


class TestKeychronControl(unittest.TestCase):
    def test_keycode_roundtrip(self) -> None:
        cases = [
            (0x0068, "KC_F13"),
            (0x0069, "KC_F14"),
            (0x006A, "KC_F15"),
            (0x7700, "M0"),
            (0x770F, "M15"),
            (0x5221, "MO(1)"),
            (0x5202, "TO(2)"),
            (0x5263, "TG(3)"),
            (0x0A16, "LSFT+LGUI(KC_S)"),
        ]
        for code, expected in cases:
            self.assertEqual(kc.decode_keycode(code), expected)
        self.assertEqual(kc.encode_keycode("KC_F13"), 0x0068)
        self.assertEqual(kc.encode_keycode("M0"), 0x7700)
        self.assertEqual(kc.encode_keycode("MO(1)"), 0x5221)
        self.assertEqual(kc.encode_keycode("LSG(KC_S)"), 0x0A16)
        self.assertEqual(kc.encode_keycode("0x7700"), 0x7700)

    def test_hid_report_descriptor_parsing(self) -> None:
        # VIA raw HID descriptor: Usage Page 0xFF60, Usage 0x61
        rdesc_via = bytes.fromhex("0660ff0961a101")
        self.assertEqual(kc.parse_hid_usage_page_usage(rdesc_via), (0xFF60, 0x61))
        # Vendor 0xFFC1 mouse config descriptor
        rdesc_mouse = bytes.fromhex("06c1ff0901a101")
        self.assertEqual(kc.parse_hid_usage_page_usage(rdesc_mouse), (0xFFC1, 0x01))
        # Boot mouse Generic Desktop (0x01) / Mouse (0x02)
        rdesc_boot = bytes.fromhex("05010902a101")
        self.assertEqual(kc.parse_hid_usage_page_usage(rdesc_boot), (0x01, 0x02))

    def test_via_macro_encode_decode_roundtrip(self) -> None:
        actions = [
            {"op": "down", "key": "KC_LGUI"},
            {"op": "down", "key": "KC_LSFT"},
            {"op": "delay", "ms": 30},
            {"op": "tap", "key": "KC_S"},
            {"op": "delay", "ms": 20},
            {"op": "up", "key": "KC_LSFT"},
            {"op": "up", "key": "KC_LGUI"},
        ]
        encoded = kc.encode_via_macro_actions(actions)
        # Verify exact QMK/VIA v12 binary wire format matching real Q12 HE M0 EEPROM bytes
        self.assertEqual(encoded.hex(), "0102e30102e1010433307c010116010432307c0103e10103e3")
        raw_buf = encoded + b"\x00" + b"hello\x00" + b"\x00" * 14
        slots = kc.parse_via_macro_slots(raw_buf, macro_count=4)
        self.assertEqual(slots[0]["slot"], "M0")
        self.assertEqual(len(slots[0]["actions"]), 7)
        self.assertEqual(slots[0]["actions"][0], {"op": "down", "keycode": "0xE3", "key": "KC_LGUI"})
        self.assertEqual(slots[0]["actions"][2], {"op": "delay", "ms": 30})
        self.assertEqual(slots[0]["actions"][3], {"op": "tap", "keycode": "0x16", "key": "KC_S"})
        self.assertEqual(slots[1]["actions"], [{"op": "text", "value": "hello"}])
        self.assertEqual(slots[2]["actions"], [])

    def test_kbd_set_key_creates_backup_and_verifies(self) -> None:
        class FakeVia:
            def __init__(self, **_kwargs):
                self.devnode = "/dev/hidraw99"
                self.keys = {(2, 0, 1): 0x7700}

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return None

            def get_keycode(self, layer, row, col):
                return self.keys.get((layer, row, col), 0)

            def set_keycode(self, layer, row, col, val):
                self.keys[(layer, row, col)] = val
                return val

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(kc, "BACKUP_DIR", Path(td)), mock.patch.object(kc, "ViaHidClient", FakeVia):
                res = kc.kbd_set_key(2, 0, 1, "KC_F13")
                self.assertTrue(res["ok"])
                self.assertEqual(res["before"]["name"], "M0")
                self.assertEqual(res["after"]["name"], "KC_F13")
                bpath = Path(res["backup_path"])
                self.assertTrue(bpath.is_file())
                bdata = json.loads(bpath.read_text(encoding="utf-8"))
                self.assertEqual(bdata["previous_hex"], "0x7700")
                self.assertEqual(bdata["new_hex"], "0x0068")

    def test_mcp_tool_registered_and_dispatches(self) -> None:
        tool_names = [t["name"] for t in mcp.get_tools()]
        self.assertIn("atlas_keychron", tool_names)
        with mock.patch.object(kc, "discover_devices", return_value={"ok": True, "udev_ready": True, "devices": []}):
            out = mcp.handle_tool("atlas_keychron", {"action": "discover"})
            self.assertTrue(out["structuredContent"]["udev_ready"])
            parsed = json.loads(out["content"][0]["text"])
            self.assertTrue(parsed["udev_ready"])


if __name__ == "__main__":
    unittest.main()
