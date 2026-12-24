#!/usr/bin/env python3
"""Unit tests for Command v3.1 Horizon Engines (#4 Systemd Triage, #5 Omni Trace, #6 Hex Compile, #7 Chord/HW, #8 Harness)."""
from __future__ import annotations

import os
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import chord_sequence_miner  # noqa: E402
import harness_advisor  # noqa: E402
import hex_annotate_studio  # noqa: E402
import omni_studio  # noqa: E402
import systemd_triage  # noqa: E402


class TestV31HorizonIntelligence(unittest.TestCase):
    def test_systemd_triage_deterministic_hash_dedupe_and_safety(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "triage_cache.json"
            failed = [{"name": "omni-morning-review.service", "result": "exit-code", "execMainStatus": 1, "memoryPeakMb": 512.0}]
            fake_journal = lambda _u: "Dec 22 08:00:01 host omni-notes[1234]: agy print_timeout DEADLINE_EXCEEDED after 120s"
            res1 = systemd_triage.triage_failed_units(failed, cache_path=cpath, journal_fn=fake_journal)
            self.assertEqual(len(res1), 1)
            self.assertEqual(res1[0]["safeAction"], "reset_and_dryrun")
            if os.name != "nt":  # Windows has no POSIX modes
                self.assertEqual(oct(cpath.stat().st_mode & 0o777), "0o600")
            # Different timestamp/PID produces identical errorHash (zero loop storms)
            fake_journal2 = lambda _u: "Dec 23 09:15:44 host omni-notes[9999]: agy print_timeout DEADLINE_EXCEEDED after 121s"
            res2 = systemd_triage.triage_failed_units(failed, cache_path=cpath, journal_fn=fake_journal2)
            self.assertEqual(res1[0]["errorHash"], res2[0]["errorHash"])
            # Unsafe unit names MUST be rejected by safe_remediate_unit
            bad = systemd_triage.safe_remediate_unit("foo; rm -rf /")
            self.assertFalse(bad["ok"])

    def test_omni_cluster_root_cause_source_pinning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_omni = Path(td) / "omni"
            fake_omni.write_text(
                "def handle_peer_interact(req):\n"
                "    om_path = os.environ.get('OMARCHY_PATH')\n"
                "    if not om_path:\n"
                "        return {'ok': False, 'message': 'OMARCHY_PATH is not set'}\n",
                encoding="utf-8",
            )
            res = omni_studio.trace_cluster_root_cause_action(
                {"tool": "peer_interact", "area": "tool_timeout_error", "sample": "err={'message': 'OMARCHY_PATH is not set'}", "dry_run": True},
                omni_src_path=fake_omni,
            )
            self.assertTrue(res["ok"])
            self.assertGreaterEqual(len(res["matchedSnippets"]), 1)
            self.assertIn("OMARCHY_PATH", res["matchedSnippets"][0]["excerpt"])

    def test_hex_annotate_multimodal_capture_compiler(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            adir = Path(td)
            bdir = adir / "1797821126802-ui1.hexannotation"
            bdir.mkdir()
            (bdir / "annotation.json").write_text(json.dumps({
                "formatVersion": 1,
                "annotation": {
                    "id": "1797821126802-ui1",
                    "target": {"app": "Chrome"},
                    "marks": [{"id": "m1", "t0": 2100, "shape": "mark", "description": "button overlap"}],
                },
            }), encoding="utf-8")
            (bdir / "summary.md").write_text("[hex-annotate]\n- #1 “This button is overflowing the card border.”\n", encoding="utf-8")

            res = hex_annotate_studio.compile_capture_action(
                "1797821126802-ui1", mode="auto", launch_gemini=False, annotations_dir=adir
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["compiled"]["category"], "ui_bug")
            self.assertIn("Chrome :9223", res["compiled"]["sendToChatPrompt"])

            # Workflow routine classification test
            (bdir / "summary.md").write_text("[hex-annotate]\n- #1 “Every time I do this workflow I want to automate these steps as a routine.”\n", encoding="utf-8")
            res2 = hex_annotate_studio.compile_capture_action(
                "1797821126802-ui1", mode="auto", launch_gemini=False, annotations_dir=adir
            )
            self.assertEqual(res2["compiled"]["category"], "teach_routine")

    def test_chord_sequence_zero_keylogger_macro_miner_and_hw_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dbp = Path(td) / "analytics.db"
            hwp = Path(td) / "mouse_hw_profiles.json"
            debp = Path(td) / "debounce.json"

            # Plain/Shift-only steps MUST be dropped
            dropped = chord_sequence_miner.record_chord_sequence(
                "chrome",
                [{"modMask": 0, "key": "a", "chord": "A"}, {"modMask": 1, "key": "b", "chord": "SHIFT+B"}],
                app_class="chrome",
                db_path=dbp,
            )
            self.assertTrue(dropped.get("dropped"))

            # 1Password bypass MUST be dropped even with Ctrl modifier
            dropped_op = chord_sequence_miner.record_chord_sequence(
                "1password",
                [{"modMask": 4, "key": "c", "chord": "CTRL+C"}, {"modMask": 4, "key": "v", "chord": "CTRL+V"}],
                app_class="1Password",
                db_path=dbp,
            )
            self.assertTrue(dropped_op.get("dropped"))

            # Valid modifier-chord sequence >= 3x surfaces macro proposal
            valid_steps = [
                {"modMask": 4, "key": "l", "chord": "CTRL+L"},
                {"modMask": 4, "key": "c", "chord": "CTRL+C"},
            ]
            for _ in range(4):
                r = chord_sequence_miner.record_chord_sequence("chrome", valid_steps, app_class="chrome", db_path=dbp)
                self.assertTrue(r["ok"])
            mined = chord_sequence_miner.mine_chord_sequence_macros(min_count=3, db_path=dbp)
            self.assertEqual(mined["proposalCount"], 1)
            self.assertEqual(mined["proposals"][0]["sequence"], "CTRL+L -> CTRL+C")
            self.assertEqual(mined["proposals"][0]["count"], 4)

            # Opt-in hardware profile defaults to OFF (skipped when not enabled)
            calls = []
            sk = chord_sequence_miner.apply_hw_profile_for_app(
                "hex_annotate", path=hwp, debounce_path=debp, mouse_setter=lambda **kw: calls.append(kw) or {"ok": True}
            )
            self.assertTrue(sk.get("skipped"))
            self.assertEqual(len(calls), 0)

            # Enabling opt-in applies DPI & polling, and debounces immediate repeat
            chord_sequence_miner.save_hw_profile("hex_annotate", dpi=800, polling_rate=1000, auto_switch=True, path=hwp)
            if os.name != "nt":  # Windows has no POSIX modes
                self.assertEqual(oct(hwp.stat().st_mode & 0o777), "0o600")
            ap1 = chord_sequence_miner.apply_hw_profile_for_app(
                "hex_annotate", path=hwp, debounce_path=debp, mouse_setter=lambda **kw: calls.append(kw) or {"ok": True}
            )
            self.assertTrue(ap1["ok"])
            self.assertEqual(calls[0]["dpi"], 800)
            ap2 = chord_sequence_miner.apply_hw_profile_for_app(
                "code", path=hwp, debounce_path=debp, mouse_setter=lambda **kw: calls.append(kw) or {"ok": True}
            )
            self.assertTrue(ap2.get("skipped"))
            self.assertEqual(ap2.get("reason"), "debounced")

    def test_harness_advisor_reads_bitflux_fuel_and_flags_heavy_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bf = Path(td) / "bitflux"
            bf.mkdir()
            (bf / "claude_usage_cache.json").write_text(json.dumps({
                "subscription_type": "max",
                "rate_limit_tier": "default_claude_max_20x",
                "raw": {"five_hour": None, "seven_day": {"utilization": 36.0}},
            }), encoding="utf-8")
            (bf / "surplus_budget.json").write_text(json.dumps({
                "total_balance_cu": 9919.5,
                "live_burn_cu_hr": 2.88,
                "recommended_burn_badge": "U1",
                "urgency": "healthy",
            }), encoding="utf-8")
            dbp = Path(td) / "analytics.db"
            conn = sqlite3.connect(str(dbp))
            conn.execute("CREATE TABLE token_sessions (conversation_id TEXT PRIMARY KEY, workspace TEXT, title TEXT)")
            conn.execute("CREATE TABLE token_events (conversation_id TEXT, step_index INT, input_tokens INT, output_tokens INT, cache_read_tokens INT, ts TEXT)")
            conn.execute("INSERT INTO token_sessions VALUES ('s1', 'm-om', 'Big Refactor')")
            recent = datetime.fromtimestamp(time.time() - 2 * 86400, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # inside the 14-day window
            conn.executemany(
                "INSERT INTO token_events VALUES (?, ?, ?, ?, ?, ?)",
                [("s1", i, 25000, 400, 0, recent) for i in range(1, 7)],
            )
            conn.commit()
            conn.close()

            adv = harness_advisor.build_harness_advisor(bitflux_dir=bf, db_path=dbp)
            self.assertEqual(adv["fuel"]["claude5hRemPct"], 100.0)
            self.assertEqual(adv["fuel"]["claude7dRemPct"], 64.0)
            self.assertTrue(adv["fuel"]["claudeBicameralReady"])
            self.assertIn("Claude Code", adv["bestCodeHarness"])
            self.assertEqual(len(adv["routingMatrix"]), 4)
            self.assertEqual(len(adv["heavySessions"]), 1)


if __name__ == "__main__":
    unittest.main()
