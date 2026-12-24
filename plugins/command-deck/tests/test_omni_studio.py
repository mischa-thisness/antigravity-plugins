#!/usr/bin/env python3
"""Isolated unit tests for Command Deck Omni Studio & OmniNotes backend."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import command_deck_mcp as mcp_mod  # noqa: E402
import omni_studio as omni_mod  # noqa: E402


class OmniStudioTests(unittest.TestCase):
    def test_crud_notes_and_transcript_stats_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jp = root / "notes.json"
            tdir = root / "transcripts"
            tdir.mkdir()

            tr_file = tdir / "session-20261221-120000.jsonl"
            events = [
                {"ts": 1.0, "time": "12:00:01", "tag": "YOU", "text": "Open settings", "friction": False, "meta": {}},
                {"ts": 2.0, "time": "12:00:02", "tag": "TOOL_RESULT", "text": "<- run_shell ok=False", "friction": True, "meta": {"ok": False}},
                {"ts": 3.0, "time": "12:00:03", "tag": "TOOL_CALL", "text": "-> chrome_dom", "friction": True, "meta": {"spin_loop": True}},
                {"ts": 4.0, "time": "12:00:04", "tag": "HELIUM-DONE", "text": "bg-01 done", "friction": False, "meta": {}},
            ]
            tr_file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
            (tdir / "latest.jsonl").symlink_to(tr_file.name)

            add_res = omni_mod.add_note_action(
                {
                    "kind": "rule",
                    "area": "os",
                    "priority": "P1",
                    "title": "Use pacman on Arch",
                    "bad_behavior": "Ran apt",
                    "good_behavior": "Always use pacman or yay.",
                },
                json_p=jp,
                tdir=tdir,
            )
            self.assertTrue(add_res["ok"])
            nid = add_res["saved"]["id"]
            st = add_res["omniStudio"]
            self.assertEqual(st["counts"]["rulesActive"], 1)
            self.assertIn("Use pacman on Arch", st["promptBlock"])
            self.assertEqual(st["transcriptStats"]["frictionEvents"], 2)
            self.assertEqual(st["transcriptStats"]["toolErrors"], 1)
            self.assertEqual(st["transcriptStats"]["spinLoops"], 1)
            self.assertEqual(st["transcriptStats"]["heliumRuns"], 1)
            self.assertTrue(st["privacy"]["localOnly"])
            self.assertTrue(st["privacy"]["excludedFromPublicRepo"])
            self.assertTrue((root / "notes.md").is_file())

            upd_res = omni_mod.update_note_action(
                {"note_id": nid, "status": "paused"},
                json_p=jp,
                tdir=tdir,
            )
            self.assertTrue(upd_res["ok"])
            self.assertEqual(upd_res["omniStudio"]["counts"]["rulesActive"], 0)
            self.assertEqual(upd_res["omniStudio"]["counts"]["rulesPaused"], 1)

            del_res = omni_mod.update_note_action(
                {"note_id": nid, "status": "delete"},
                json_p=jp,
                tdir=tdir,
            )
            self.assertTrue(del_res["ok"])
            self.assertEqual(del_res["omniStudio"]["counts"]["total"], 0)

    def test_review_queue_accept_and_dismiss_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jp = root / "notes.json"
            tdir = root / "transcripts"
            tdir.mkdir()
            qp = root / "review-queue.json"
            omni_mod._save_review_queue_items(
                [
                    {"id": "Q-001", "kind": "rule", "priority": "P1", "area": "voice", "title": "Use glossary", "good_behavior": "Spell Antigravity properly"},
                    {"id": "Q-002", "kind": "todo", "priority": "P2", "area": "canvas", "title": "Drop shadow", "good_behavior": "Subtle glow"},
                ],
                qpath=qp,
            )
            acc = omni_mod.accept_queue_action({"queue_id": "Q-001"}, json_p=jp, tdir=tdir, qpath=qp)
            self.assertTrue(acc["ok"])
            self.assertEqual(acc["omniStudio"]["counts"]["rulesActive"], 1)
            self.assertEqual(acc["omniStudio"]["counts"]["reviewQueue"], 1)
            dis = omni_mod.dismiss_queue_action({"queue_id": "Q-002"}, json_p=jp, tdir=tdir, qpath=qp)
            self.assertTrue(dis["ok"])
            self.assertEqual(dis["omniStudio"]["counts"]["reviewQueue"], 0)

    def test_glossary_and_audit_job_receipt_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gtxt = root / "glossary.txt"
            hex_seed = root / "seed.json"
            hex_seed.write_text(json.dumps({"vocabulary": {"Antigravity": ["any gravity"], "Hyprland": ["hyper land"]}}), encoding="utf-8")
            gl0 = omni_mod.load_glossary_details(gtxt_path=gtxt, cfg_path=root / "none.json", hex_seed_path=hex_seed)
            self.assertEqual(gl0["activeCount"], 2)
            self.assertEqual(gl0["entries"][0]["source"], "Hex seed.json")

            add_g = omni_mod.add_glossary_term_action(
                {"term": "OmniNotes", "aliases": "omni notes, omny notes"},
                gtxt_path=gtxt,
                json_p=root / "notes.json",
                tdir=root / "tr",
            )
            self.assertTrue(add_g["ok"])
            gl1 = omni_mod.load_glossary_details(gtxt_path=gtxt, cfg_path=root / "none.json", hex_seed_path=hex_seed)
            self.assertEqual(gl1["entries"][0]["term"], "OmniNotes")
            self.assertTrue(gl1["entries"][0]["removable"])

            del_g = omni_mod.delete_glossary_term_action(
                {"term": "OmniNotes"},
                gtxt_path=gtxt,
                json_p=root / "notes.json",
                tdir=root / "tr",
            )
            self.assertTrue(del_g["ok"])
            gl2 = omni_mod.load_glossary_details(gtxt_path=gtxt, cfg_path=root / "none.json", hex_seed_path=hex_seed)
            self.assertEqual(gl2["activeCount"], 2)

            hex_live = root / "live_settings.json"
            hex_live.write_text(
                json.dumps(
                    {
                        "vocabulary": [
                            {"term": "mac-host", "sounds_like": ["MBook", "M book", "MBOC", "N-book", "M.Book"]},
                            {"term": "Claude Code", "sounds_like": ["CloudCode", "clodged code"]},
                            "Pixel Mesh",
                        ]
                    }
                ),
                encoding="utf-8",
            )
            gl_live = omni_mod.load_glossary_details(
                gtxt_path=gtxt,
                cfg_path=root / "none.json",
                hex_seed_path=hex_seed,
                hex_settings_path=hex_live,
            )
            by_term = {e["term"]: e for e in gl_live["entries"]}
            self.assertEqual(by_term["Pixel Mesh"]["source"], "Hex live")
            self.assertIn("M.Book", by_term["mac-host"]["aliases"])
            self.assertIn("clodged code", by_term["Claude Code"]["aliases"])
            self.assertEqual(by_term["Antigravity"]["source"], "Hex seed.json")
            self.assertTrue(gl_live["hexSettingsPresent"])

            jp = root / "audit-job.json"
            omni_mod._atomic_write_json(
                jp,
                {
                    "status": "done",
                    "session_id": "session-test",
                    "proposals": [{"kind": "rule", "priority": "P1", "area": "os", "title": "Check rule", "good_behavior": "Always verify"}],
                    "applied": [],
                },
            )
            acc = omni_mod.accept_audit_proposal_action(
                {"proposal_index": 0},
                json_p=root / "notes.json",
                tdir=root / "tr",
                jpath=jp,
            )
            self.assertTrue(acc["ok"])
            self.assertEqual(acc["saved"]["title"], "Check rule")
            self.assertEqual(len(omni_mod.read_audit_job(jp)["proposals"]), 0)
            self.assertEqual(len(omni_mod.read_audit_job(jp)["applied"]), 1)

    def test_mcp_tool_schema_and_html_ui_presence(self) -> None:
        tools = {t["name"]: t for t in mcp_mod.get_tools()}
        self.assertIn("atlas_omni_studio", tools)
        actions = tools["atlas_omni_studio"]["inputSchema"]["properties"]["action"]["enum"]
        self.assertIn("accept_queue", actions)
        self.assertIn("run_regressions", actions)
        self.assertIn("capture_screen", actions)
        self.assertIn("interact_screen", actions)
        self.assertIn("add_glossary", actions)
        self.assertIn("accept_audit_proposal", actions)
        self.assertEqual(tools["atlas_omni_studio"]["inputSchema"]["properties"]["model"]["default"], "gemini-4-neon-xhigh")
        self.assertEqual(tools["atlas_omni_studio"]["inputSchema"]["properties"]["effort"]["default"], "xhigh")
        self.assertNotIn("notes", tools["atlas_omni_studio"]["inputSchema"]["properties"]["command"]["enum"])
        self.assertIn("omni", tools["open_command_deck"]["inputSchema"]["properties"]["tab"]["enum"])
        self.assertIn('data-tab="omni"', mcp_mod.ATLAS_HTML)
        self.assertIn("renderOmniStudioTab", mcp_mod.ATLAS_HTML)
        self.assertIn("runOmniRegressions", mcp_mod.ATLAS_HTML)
        self.assertIn("onOmniScreenClick", mcp_mod.ATLAS_HTML)
        self.assertIn("gemini-4-neon-xhigh", mcp_mod.ATLAS_HTML)
        self.assertIn("Audit w/ Neon XHigh", mcp_mod.ATLAS_HTML)
        self.assertIn("cmdTooltip", mcp_mod.ATLAS_HTML)
        self.assertIn('data-omni-sub="glossary"', mcp_mod.ATLAS_HTML)
        self.assertIn("Last Neon XHigh Audit Receipt", mcp_mod.ATLAS_HTML)
        self.assertNotIn("Audit w/ Helium", mcp_mod.ATLAS_HTML)
        self.assertNotIn("GTK4 Pop-Out", mcp_mod.ATLAS_HTML)


if __name__ == "__main__":
    unittest.main()
