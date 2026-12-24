#!/usr/bin/env python3
"""Wave 4 verification tests: Omni Studio 2.0 Analytics/Rules/Compactor + Hex Studio Diff Miner/Sandbox/Annotate."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dictation_audit  # noqa: E402
import hex_annotate_studio  # noqa: E402
import omni_studio  # noqa: E402


class TestWave4OmniAndHexStudio(unittest.TestCase):
    def test_omni_7_bucket_taxonomy_handoff_and_rule_health(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td) / "transcripts"
            tdir.mkdir(parents=True)
            sess_file = tdir / "session-20261222-100000.jsonl"
            events = [
                {"ts": 1000.0, "time": "10:00:00", "tag": "YOU", "text": "Click the Chrome search bar", "friction": False},
                {"ts": 1001.0, "time": "10:00:01", "tag": "TOOL_CALL", "text": "-> delegate_task(bg-01)", "friction": False, "meta": {"tool": "delegate_task", "task_id": "bg-01"}},
                {"ts": 1005.0, "time": "10:00:05", "tag": "HELIUM-DONE", "text": "bg-01 done", "friction": False, "meta": {"task_id": "bg-01"}},
                {"ts": 1006.0, "time": "10:00:06", "tag": "PREEMPT", "text": "User mouse moved! Halting agent", "friction": True},
                {"ts": 1007.0, "time": "10:00:07", "tag": "TOOL_RESULT", "text": "<- click ok=False timed out", "friction": True, "meta": {"tool": "click", "ok": False, "spin_loop": True}},
                {"ts": 1008.0, "time": "10:00:08", "tag": "TOOL_RESULT", "text": "<- chrome_tabs ok=False timeout", "friction": True, "meta": {"tool": "chrome_tabs", "ok": False}},
                {"ts": 1009.0, "time": "10:00:09", "tag": "FRAME", "text": "Capture skipped: grim timed out", "friction": True},
                {"ts": 1010.0, "time": "10:00:10", "tag": "BARGE-IN", "text": "User interrupted", "friction": False},
            ]
            sess_file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

            # Create 26 active rules to test priority-weighted ordering & >24 eviction guard
            notes = []
            for i in range(1, 27):
                notes.append({
                    "id": f"N-{i:03d}",
                    "kind": "rule",
                    "status": "active",
                    "priority": "P0" if i == 1 else "P2",
                    "area": "browser" if i == 1 else "general",
                    "title": "Chrome tabs timeout recovery" if i == 1 else f"Routine rule {i}",
                    "bad_behavior": "chrome_tabs timeout" if i == 1 else "",
                    "good_behavior": f"Always follow step {i}",
                })

            ana = omni_studio.compute_omni_analytics(tdir=tdir, notes=notes, force=True)
            self.assertEqual(ana["sessionsAnalyzed"], 1)
            self.assertEqual(ana["brainHandoff"]["samples"], 1)
            self.assertAlmostEqual(ana["brainHandoff"]["p50Ms"], 4000.0, delta=5.0)
            tax = ana["frictionTaxonomy"]
            self.assertEqual(tax["pre_click_veto"], 1)
            self.assertEqual(tax["spin_loop"], 1)
            self.assertEqual(tax["tool_timeout_error"], 1)
            self.assertEqual(tax["capture_ws_stall"], 1)
            self.assertEqual(tax["stt_barge_or_correction"], 1)
            self.assertGreaterEqual(tax["repeat_rule_violation"], 1)

            rh = omni_studio.audit_rules_health(notes, ana)
            self.assertEqual(rh["evictedCount"], 2)
            # P0 rule N-001 must NOT be evicted and must be tagged violated
            self.assertFalse(notes[0]["evictedByCap"])
            self.assertEqual(notes[0]["effectivenessState"], "violated")
            self.assertTrue(notes[-1]["evictedByCap"])

    def test_omni_notes_compactor_under_15k_tokens(self) -> None:
        omni_notes_p = next(
            (p for p in (Path.home() / ".local" / "bin" / "omni-notes", Path.home() / "Projects" / "m-om" / "common" / "bin" / "omni-notes") if p.is_file()),
            None,
        )
        if omni_notes_p is None:
            self.skipTest("omni-notes not installed")
        loader = importlib.machinery.SourceFileLoader("omni_notes_test_mod", str(omni_notes_p))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)

        # Build a giant noisy transcript (~120KB raw)
        huge_events = []
        for i in range(150):
            huge_events.append({"time": "10:00:00", "tag": "WS", "text": "heartbeat reconnect ping", "friction": False})
        for i in range(40):
            huge_events.append({"time": "10:01:00", "tag": "TOOL_RESULT", "text": "x" * 2500, "friction": (i % 10 == 0)})

        blob, stats = mod.compact_transcript_for_audit(huge_events, max_chars=18000)
        self.assertLessEqual(len(blob), 18000)
        self.assertLess(stats["est_tokens"], 15000)
        self.assertTrue(stats["under_15k_budget"])
        self.assertGreaterEqual(stats["deduped_heartbeats"], 100)

    def test_hex_post_edit_diff_miner_and_drill_state(self) -> None:
        base_ms = 1797800000000
        hex_entries = [
            {"ts": base_ms, "raw": "Check Hyperland bindings now", "final": "Check Hyperland bindings now"},
            {"ts": base_ms + 5000, "raw": "Check Hyprland bindings now", "final": "Check Hyprland bindings now"},
            {"ts": base_ms + 40000, "raw": "Open Omarchi settings panel", "final": "Open Omarchi settings panel"},
        ]
        user_prompts = [
            {"ts": base_ms + 55000, "text": "Open Omarchy settings panel"},
        ]
        edits = dictation_audit.mine_post_dictation_edits(hex_entries, user_prompts)
        pairs = {(e["heard"].lower(), e["corrected"].lower()) for e in edits}
        self.assertIn(("hyperland", "hyprland"), pairs)
        self.assertIn(("omarchi", "omarchy"), pairs)

        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "hex_drill_state.json"
            r1 = dictation_audit.record_drill_attempt("/wrap", True, state_path=sp)
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["card"]["streak"], 1)
            if os.name != "nt":  # Windows has no POSIX modes
                self.assertEqual(oct(sp.stat().st_mode & 0o777), "0o600")

    def test_hex_quickjs_sandbox_and_57_plus_json_suite(self) -> None:
        if not dictation_audit.get_hex_config_ts_path().is_file() or not shutil.which("node"):
            self.skipTest("hex.config.ts or node not installed")
        trace = dictation_audit.run_quickjs_sandbox("Take a look at the sole document and grill me on lean code")
        self.assertTrue(trace["ok"])
        self.assertEqual(len(trace["stages"]), 4)
        self.assertIn("SOUL.md", trace["finalOutput"])
        self.assertIn("/grill-me", trace["finalOutput"])

        suite = dictation_audit.run_transform_regressions()
        self.assertTrue(suite["ok"])
        self.assertGreaterEqual(suite["total"], 57)
        self.assertEqual(suite["passed"], suite["total"])
        self.assertEqual(suite["failed"], 0)

    def test_hex_annotate_studio_bundle_parser(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            adir = Path(td)
            bdir = adir / "1797821126802-testcap.hexannotation"
            bdir.mkdir()
            (bdir / "annotation.json").write_text(json.dumps({
                "formatVersion": 1,
                "annotation": {
                    "id": "1797821126802-testcap",
                    "createdAtMs": 1797821126802,
                    "durationMs": 12000,
                    "target": {"app": "Chrome"},
                    "strokes": [1, 2, 3],
                    "marks": [{"id": "m1", "t0": 3500, "t1": 5200, "shape": "mark", "description": "button box"}],
                    "contactSheet": "contact-sheet.webp",
                },
            }), encoding="utf-8")
            (bdir / "routing.json").write_text(json.dumps({"decision": {"kind": "keep", "reason": "ok"}}), encoding="utf-8")
            (bdir / "summary.md").write_text('[hex-annotate 0:12]\n- #1 “Fix this red box please.”\n', encoding="utf-8")
            (bdir / "contact-sheet.webp").write_bytes(b"RIFF\x10\x00\x00\x00WEBPVP8 ")

            studio = hex_annotate_studio.build_hex_annotate_studio(annotations_dir=adir)
            self.assertEqual(studio["captureCount"], 1)
            cap = studio["captures"][0]
            self.assertEqual(cap["markCount"], 1)
            self.assertTrue(cap["thumbnailDataUri"].startswith("data:image/webp;base64,"))
            detail = hex_annotate_studio.inspect_capture("1797821126802-testcap", annotations_dir=adir)
            self.assertEqual(detail["marks"][0]["time_s"], 3.5)
            self.assertIn("Fix this red box", detail["summary"])


if __name__ == "__main__":
    unittest.main()
