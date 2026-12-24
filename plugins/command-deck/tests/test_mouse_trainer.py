#!/usr/bin/env python3
"""Wave 3 tests: Per-App Mouse Matrix allowlist, zero-keylogger filter, SM-2 math, Practice Lease, Tier A hit-testing & live bindings."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import input_trainer as it  # noqa: E402
import mouse_profiles as mp  # noqa: E402
import shortcuts_atlas as sa  # noqa: E402


class TestWave3InputMouseTrainer(unittest.TestCase):
    def test_mouse_profiles_strict_allowlist_and_atomic_0600(self) -> None:
        # Reject raw shell injection attempts
        with self.assertRaises(ValueError):
            mp.validate_action_spec({"kind": "exec", "cmd": "rm -rf /"})
        with self.assertRaises(ValueError):
            mp.validate_action_spec({"kind": "preset_cmd", "preset": "evil-shell"})
        with self.assertRaises(ValueError):
            mp.validate_action_spec({"kind": "key", "mods": "CTRL", "key": "L", "shell": "whoami"})
        # Reject bare scroll wheel hijack
        with self.assertRaises(ValueError):
            mp.validate_slot_key("mouse_up")

        # Valid bindings + destructive override warning
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "mouse_profiles.json"
            res = mp.update_mouse_binding(
                "chrome_web",
                "SHIFT + mouse:275",
                {"kind": "key", "mods": "CTRL SHIFT", "key": "Tab", "label": "Prev Tab"},
                path=fp,
                reload_live=False,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["warning"], "")
            if os.name != "nt":  # Windows has no POSIX modes
                self.assertEqual(stat.S_IMODE(fp.stat().st_mode), 0o600)

            res_warn = mp.update_mouse_binding(
                "terminal",
                "mouse:274",
                {"kind": "key", "mods": "CTRL", "key": "L", "label": "Clear"},
                path=fp,
                reload_live=False,
            )
            self.assertIn("mouse:274", res_warn["warning"])

    def test_zero_keylogger_filter_drops_plain_and_shift_and_1password(self) -> None:
        # Plain letters (mod_mask=0, evdev=30 'a') -> MUST BE DROPPED
        self.assertFalse(it.is_shortcut_event_allowed(0x00, 30, "foot"))
        # Shift-only uppercase typing/passwords (mod_mask=0x01, evdev=30 'A') -> MUST BE DROPPED
        self.assertFalse(it.is_shortcut_event_allowed(0x01, 30, "foot"))
        # Sensitive password managers -> MUST BE DROPPED even with Ctrl!
        self.assertFalse(it.is_shortcut_event_allowed(0x04, 30, "1Password"))
        self.assertFalse(it.is_shortcut_event_allowed(0x04, 30, "pinentry-gtk"))
        self.assertFalse(it.is_shortcut_event_allowed(0x40, 17, "hyprlock"))

        # Allowed chords: Ctrl+K, Super+W, F14 (evdev 184)
        self.assertTrue(it.is_shortcut_event_allowed(0x04, 37, "antigravity"))
        self.assertTrue(it.is_shortcut_event_allowed(0x40, 17, "chrome-testing"))
        self.assertTrue(it.is_shortcut_event_allowed(0x00, 184, "antigravity"))

        # Chaos ingestion test: synthetic mixed histogram drops plain/Shift & 1Password completely
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "analytics.db"
            cnt_file = Path(td) / "counts.json"
            cnt_file.write_text(
                json.dumps({
                    "chords": [
                        {"appProfile": "terminal", "appClass": "foot", "modMask": 0, "evdev": 30, "count": 50},
                        {"appProfile": "terminal", "appClass": "foot", "modMask": 1, "evdev": 30, "count": 20},
                        {"appProfile": "global_default", "appClass": "1password", "modMask": 4, "evdev": 46, "count": 5},
                        {"appProfile": "antigravity", "appClass": "antigravity", "modMask": 4, "evdev": 37, "count": 7},
                    ],
                    "mouseChords": [
                        {"appProfile": "antigravity", "slot": "mouse:275", "count": 12},
                    ],
                }),
                encoding="utf-8",
            )
            stats = it.ingest_runtime_shortcut_counts(counts_path=cnt_file, db_path=db)
            self.assertEqual(stats["dropped"], 75)
            self.assertEqual(stats["ingested"], 19)

    def test_sm2_intervals_tier_a_and_regression_reset(self) -> None:
        r1, ef1, i1 = it.compute_sm2_next(0, 2.5, 1.0, 5)
        self.assertEqual((r1, i1), (1, 1.0))
        r2, ef2, i2 = it.compute_sm2_next(r1, ef1, i1, 5)
        self.assertEqual((r2, i2), (2, 6.0))
        r3, ef3, i3 = it.compute_sm2_next(r2, ef2, i2, 5)
        self.assertEqual(r3, 3)
        self.assertGreater(i3, 12.0)

        # Tier A layer click + window close corner + regression reset on >=3 misses
        m_dock = it.classify_tier_a_click({"kind": "layer_click", "ns": "m.bar-dock", "rx": 20, "ry": 12})
        self.assertIsNotNone(m_dock)
        self.assertEqual(m_dock["shortcut_id"], "hypr.dock")
        m_close = it.classify_tier_a_click({"kind": "win_click", "cls": "chrome-testing", "x": 1910, "y": 15, "wx": 0, "wy": 0, "ww": 1920, "wh": 1080})
        self.assertEqual(m_close["shortcut_id"], "wm.close_window")
        # Password role redacted
        self.assertIsNone(it.match_control_to_shortcut("chrome_web", "password text", "Close"))

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "analytics.db"
            it.record_sm2_grade("chrome.new_tab", "chrome_web", 5, 900, db_path=db)
            it.record_sm2_grade("chrome.new_tab", "chrome_web", 5, 850, db_path=db)
            for _ in range(3):
                it.record_mouse_miss({"app_profile": "chrome_web", "role": "push button", "label": "New Tab", "shortcut_id": "chrome.new_tab", "keys": "CTRL + T"}, db_path=db)
            snap = it.get_trainer_snapshot(db_path=db)
            self.assertEqual(snap["topMisses"][0]["miss_count"], 3)
            self.assertTrue(any(d["shortcut_id"] == "chrome.new_tab" and d["repetitions"] == 0 for d in snap["sm2DueRecords"]))

    def test_practice_lease_lifecycle_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "practice.json"
            self.assertFalse(it.get_practice_lease(lp)["active"])
            st = it.set_practice_lease(True, minutes=30, lease_file=lp)
            self.assertTrue(st["active"])
            self.assertTrue(it.get_practice_lease(lp)["active"])
            st2 = it.set_practice_lease(False, lease_file=lp)
            self.assertFalse(st2["active"])
            self.assertFalse(lp.exists())


if __name__ == "__main__":
    unittest.main()
