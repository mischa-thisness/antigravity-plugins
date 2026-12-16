#!/usr/bin/env python3
"""Unit tests for Command Deck Hex Dictation & Prompt Audit engine."""
from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import dictation_audit as da  # noqa: E402


class TestDictationAudit(unittest.TestCase):
    def test_skip_hyphen_workspace_vocab_guards_skill_triggers(self) -> None:
        for slug in ("deep-research", "cortex-memory", "life-os", "homelab", "homelab-hub"):
            self.assertIn(slug, da._SKIP_HYPHEN_WORKSPACE_VOCAB)

    def test_compound_replacement_candidates_cover_core_stt_slips(self) -> None:
        outputs = {out for _, _, out, _ in da.COMPOUND_REPLACEMENT_CANDIDATES}
        for expected in ("SOUL.md", "USER.md", "AGENTS.md", "Omarchy", "Hyprland", "DeepMind", "KAUF", "3DGS"):
            self.assertIn(expected, outputs)

    def test_atlas_skill_catalog_matches_stt_optimization_phrases(self) -> None:
        atlas_entries = [item for item in da.SKILL_ACTIVATION_CATALOG if item[0] == "atlas"]
        self.assertEqual(len(atlas_entries), 1)
        import re
        rx = re.compile(atlas_entries[0][2], re.IGNORECASE)
        self.assertIsNotNone(rx.search("We need to do a hex speech-to-text optimization run."))
        self.assertIsNotNone(rx.search("Run a dictation audit now"))

    def test_hex_config_transforms_suite_passes_when_installed(self) -> None:
        node = shutil.which("node")
        cfg = Path.home() / ".config" / "hex" / "hex.config.ts"
        mjs = TESTS_DIR / "test_hex_transforms.mjs"
        if not node or not cfg.is_file() or not mjs.is_file():
            self.skipTest("node or ~/.config/hex/hex.config.ts not present")
        if "mac-host" in mjs.read_text(encoding="utf-8", errors="ignore") and "mac-host" not in cfg.read_text(encoding="utf-8", errors="ignore"):
            self.skipTest("public sanitized test fixtures do not match private host hex.config.ts")
        res = subprocess.run(
            [node, str(mjs), str(cfg)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("0 failed", res.stdout)


if __name__ == "__main__":
    unittest.main()
