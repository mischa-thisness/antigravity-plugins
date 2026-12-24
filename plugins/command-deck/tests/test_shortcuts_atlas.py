"""Isolated unit & MCP integration tests for Command Deck Shortcuts & Keyboard Atlas."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import command_deck_mcp as mcp_mod  # noqa: E402
import shortcuts_atlas as sa  # noqa: E402


class TestShortcutsAtlas(unittest.TestCase):
    def test_format_hypr_chord(self) -> None:
        self.assertEqual(sa.format_hypr_chord(65, "S", 0), "SUPER + SHIFT + S")
        self.assertEqual(sa.format_hypr_chord(0, "", 192), "F14 (XF86Launch5)")
        self.assertEqual(sa.format_hypr_chord(1, "", 193), "SHIFT + F15 (XF86Launch6)")
        self.assertEqual(sa.format_hypr_chord(73, "S", 0), "SUPER + ALT + SHIFT + S")

    def test_parse_personal_bindings_lua(self) -> None:
        sample = """
local antigravity_mouse_map = {
  ["mouse:274"] = send_key_once("CTRL", "L"),
  ["mouse:275"] = send_antigravity_voice,
  ["mouse:276"] = send_key_once("", "Return"),
}
local function on_voice_press() end
local voice_keys = { "ALT + Alt_R" }
hl.unbind("SUPER + U")
o.rebind("SUPER + SHIFT + S", "Screenshot", "omarchy-capture-screenshot")
o.bind("code:192", "Hex Annotate", "hex annotate toggle")
"""
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "bindings.lua"
            fp.write_text(sample, encoding="utf-8")
            parsed = sa.parse_personal_bindings_lua(fp)
            self.assertTrue(parsed["exists"])
            self.assertEqual(len(parsed["binds"]), 2)
            self.assertEqual(parsed["binds"][0]["keys"], "SUPER + SHIFT + S")
            self.assertTrue(parsed["binds"][0]["rebind"])
            self.assertEqual(len(parsed["unbinds"]), 1)
            self.assertEqual(parsed["unbinds"][0]["keys"], "SUPER + U")
            dyn_ids = {d["id"] for d in parsed["dynamicRules"]}
            self.assertIn("dyn.mouse_274", dyn_ids)
            self.assertIn("hw.mouse.voice_router", dyn_ids)

    def test_pin_mastered_and_custom_state_isolated(self) -> None:
        orig_data = sa.DATA_DIR
        orig_state = sa.STATE_FILE
        try:
            with tempfile.TemporaryDirectory() as td:
                sa.DATA_DIR = Path(td)
                sa.STATE_FILE = Path(td) / "shortcuts_state.json"

                r_pin = sa.toggle_pin("app.open_settings")
                self.assertTrue(r_pin["pinned"])
                r_pin2 = sa.toggle_pin("app.open_settings")
                self.assertFalse(r_pin2["pinned"])

                r_m = sa.toggle_mastered("app.open_settings")
                self.assertTrue(r_m["mastered"])

                r_add = sa.add_custom_shortcut("Test Custom", "SUPER + SHIFT + Z", "My custom test note")
                cid = r_add["added"]["id"]
                hits = sa.search_shortcuts(r_add["shortcutsAtlas"], "Test Custom")
                self.assertTrue(any(h["id"] == cid for h in hits))

                r_del = sa.delete_custom_shortcut(cid)
                self.assertEqual(r_del["deleted"], 1)
        finally:
            sa.DATA_DIR = orig_data
            sa.STATE_FILE = orig_state

    def test_mcp_tool_registered_and_ui_js_valid(self) -> None:
        tools = {t["name"]: t for t in mcp_mod.get_tools()}
        self.assertIn("atlas_shortcuts", tools)
        self.assertIn("shortcuts", tools["open_command_deck"]["inputSchema"]["properties"]["tab"]["enum"])

        # Validate embedded JS syntax in ATLAS_HTML with `node --check` when available
        node = shutil.which("node")
        if node:
            m = re.search(r"<script>([\s\S]*?)</script>", mcp_mod.ATLAS_HTML)
            self.assertIsNotNone(m, "missing <script> block in ATLAS_HTML")
            with tempfile.TemporaryDirectory() as td:
                js_fp = Path(td) / "ui.js"
                js_fp.write_text(m.group(1), encoding="utf-8")
                proc = subprocess.run([node, "--check", str(js_fp)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, f"Embedded Command Deck UI JS syntax error:\n{proc.stderr}")

        # Exercise atlas_shortcuts MCP handlers directly
        res_sum = mcp_mod.handle_tool("atlas_shortcuts", {"action": "summary"})
        sc = res_sum["structuredContent"]["shortcutsAtlas"]
        self.assertGreater(sc["summary"]["totalShortcuts"], 20)

        res_search = mcp_mod.handle_tool("atlas_shortcuts", {"action": "search", "query": "Antigravity"})
        self.assertGreater(res_search["structuredContent"]["count"], 0)

        res_md = mcp_mod.handle_tool("atlas_shortcuts", {"action": "export_markdown"})
        self.assertIn("Unified Shortcuts & Keyboard Atlas", res_md["structuredContent"]["markdown"])

    def test_collect_omarchy_menu_triggers_folds_alt_ctrl_standins(self) -> None:
        sample = """
        {
          // Hidden entry must be skipped
          "trigger.share": {"when": "false"},
          "system.display-off": {
            "icon": "󰶐",
            "label": "Display Off",
            "aliases": ["display-off", "displays-off"],
            "description": "Keep awake",
            "alt": "system.blank-lock",
            "ctrl": "system.desk-dark",
            "action": "\\"$HOME/.local/bin/display-off\\"",
            "important": true
          },
          "system.blank-lock": {
            "label": "Lock & Blank",
            "action": "\\"$HOME/.local/bin/display-off\\" --lock"
          },
          "system.desk-dark": {
            "label": "Blank Desk",
            "action": "\\"$HOME/.local/bin/display-off\\" --all"
          },
          "trigger.hardware.laptop-display-off": {
            "label": "Laptop Display Off",
            "when": "omarchy-hyprland-monitor-external-active",
            "action": "omarchy-hyprland-monitor-internal toggle"
          }
        }
        """
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / "omarchy-menu.jsonc"
            fp.write_text(sample, encoding="utf-8")
            items = sa.collect_omarchy_menu_triggers(fp)
            self.assertEqual(len(items), 1)
            row = items[0]
            self.assertEqual(row["id"], "omarchy_menu.system.display-off")
            self.assertEqual(row["keys"], "SUPER + SPACE → Display Off")
            self.assertTrue(row["essential"])
            self.assertIn("Alt: Lock & Blank", row["description"])
            self.assertIn("Ctrl: Blank Desk", row["description"])


if __name__ == "__main__":
    unittest.main()
