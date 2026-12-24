#!/usr/bin/env python3
"""Wave 2 tests: 7-pillar IA, legacy 12-tab/3-subtab aliases, zero 'Other' skills, zero M#11569 /browser runnable buttons."""
from __future__ import annotations

import contextlib
import functools
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import atlas_builder as ab  # noqa: E402
import command_deck_mcp as mcp_mod  # noqa: E402


class _SyntheticInstall:
    """A made-up ~/.gemini tree, plus one indexed session whose first turn is sized from the same files.

    The session size is worked out here from the text a prompt would hold, not with the code under test.
    """

    HARNESS_BASELINE = 24000  # core harness declarations + session charter

    def __init__(self, root: Path) -> None:
        self.gemini = root / ".gemini"
        self.config = self.gemini / "config"
        self.cache = self.gemini / "antigravity" / "mcp"
        self.data = root / "deck"
        prompt = [self._write(self.config / "AGENTS.md", "# Global rules\n" + "- Prefer small, tested changes.\n" * 200)]
        prompt.append(self._write(self.config / "plugins" / "homelab" / "rules" / "AGENTS.md", "- Check the peer first.\n" * 100))
        self._write(self.config / "plugins" / "figma" / "rules" / "AGENTS.md", "- Never counted while disabled.\n" * 100)
        for plugin, count in (("homelab", 30), ("figma", 12)):
            self._write(self.config / "plugins" / plugin / "plugin.json", json.dumps({"name": plugin}))
            for i in range(count):
                name = f"{plugin}-skill-{i}"
                desc = f"Use when the user asks for {name}. " + "It explains one workflow step by step. " * 3
                path = self.config / "plugins" / plugin / "skills" / name / "SKILL.md"
                self._write(path, f"---\nname: {name}\ndescription: {desc}\n---\n" + "Body text. " * 200)
                if plugin == "homelab":
                    prompt.append(f"- {name} ({path}): {desc}\n")
        for tool in ("homelab_status", "peer_status"):
            prompt.append(self._tool("homelab_netops", tool, 1400))
        for i in range(40):
            self._tool("homelab_netops", f"lazy_tool_{i}", 2500)
            prompt.append(f"- homelab_netops/t{i}\n")
        self._tool("old-plugin_hub", "gone", 2500)
        self._write(self.config / "config.json", '{\n  // comments are allowed here\n  "plugins": {"figma": {"enabled": false}}\n}\n')
        self.turn1_tokens = self.HARNESS_BASELINE + round(len("".join(prompt).encode("utf-8")) / 3.8)

    @staticmethod
    def _write(path: Path, text: str) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return text

    def _tool(self, server: str, name: str, size: int) -> str:
        return self._write(self.cache / server / f"{name}.json", json.dumps({"name": name, "description": "d" * size}))

    @contextlib.contextmanager
    def active(self):
        db = self.data / "analytics.db"
        ab.analytics_mod.ensure_db(db).close()
        conn = ab.token_mod.ensure_token_db(db)
        conn.execute(
            "INSERT INTO token_sessions (conversation_id, host, turn1_tokens) VALUES ('s1', 'test-host', ?)", (self.turn1_tokens,)
        )
        conn.commit()
        conn.close()
        with contextlib.ExitStack() as stack:
            for obj, attrs in (
                (ab, {"GEMINI_ROOT": self.gemini, "CONFIG_ROOT": self.config, "PLUGINS_ROOT": self.config / "plugins",
                      "BUILTIN_ROOT": self.gemini / "antigravity" / "builtin", "MCP_CACHE_ROOT": self.cache}),
                (ab.analytics_mod, {"DATA_DIR": self.data, "AUTO_ROUTES_FILE": self.data / "auto_routes.json",
                                    "query_analytics": functools.partial(ab.analytics_mod.query_analytics, db_path=db)}),
                (ab.token_mod, {"query_pulse_burn_rollup": functools.partial(ab.token_mod.query_pulse_burn_rollup, db_path=db)}),
            ):
                for name, value in attrs.items():
                    stack.enter_context(mock.patch.object(obj, name, value))
            yield


class TestWave2IA(unittest.TestCase):
    def test_all_12_legacy_tabs_and_3_subtabs_resolve(self) -> None:
        tools = {t["name"]: t for t in mcp_mod.get_tools()}
        tab_enum = set(tools["open_command_deck"]["inputSchema"]["properties"]["tab"]["enum"])
        sub_enum = set(tools["open_command_deck"]["inputSchema"]["properties"]["subtab"]["enum"])

        legacy_tabs = {
            "starter": "pulse",
            "omni": "omni",
            "shortcuts": "input",
            "system": "system",
            "analytics": "analytics",
            "tokens": "analytics",
            "dictation": "hex",
            "skills": "capabilities",
            "mcp": "capabilities",
            "plugins": "capabilities",
            "autoroute": "capabilities",
            "agents": "capabilities",
        }
        for legacy, expected_pillar in legacy_tabs.items():
            self.assertIn(legacy, tab_enum, f"Missing legacy tab enum: {legacy}")
            resolved = ab.resolve_initial_tab(legacy)
            self.assertEqual(resolved["tab"], expected_pillar, f"Legacy tab {legacy} mapped wrong: {resolved}")

        for sub, expected_pillar in (("usage", "analytics"), ("tokens", "analytics"), ("dictation", "hex")):
            self.assertIn(sub, sub_enum, f"Missing legacy subtab enum: {sub}")
            self.assertEqual(ab.resolve_initial_tab("analytics", sub)["tab"], expected_pillar)

    def test_zero_other_skills_and_zero_banned_browser_buttons(self) -> None:
        atlas = ab.build_atlas(include_analytics=True, initial_tab="pulse")
        other_skills = [s["name"] for s in atlas["skills"] if s.get("category") == "Other"]
        self.assertEqual(other_skills, [], f"Skills still classified as Other: {other_skills}")

        # Verify Playbook contains 0 M#11569-prohibited /browser and 0 dead skills
        pb_cmds = {it["cmd"] for g in atlas["playbookRecipes"] for it in g["items"]}
        for banned in ("/browser", "/tavily-search", "/bootstrap-stack", "/heartbeat", "/sync-repos"):
            self.assertNotIn(banned, pb_cmds, f"Banned/dead command leaked into Playbook: {banned}")

        # Verify /browser mode & browser subagent are explicitly disabled (M#11569) with empty runnable example
        b_mode = next(m for m in atlas["coreModes"] if m["slash"] == "/browser")
        self.assertIn("M#11569", b_mode.get("disabledReason", ""))
        self.assertEqual(b_mode.get("example", ""), "")
        b_agent = next(a for a in atlas["agents"] if a["name"] == "browser")
        self.assertIn("M#11569", b_agent.get("disabledReason", ""))

        # Verify HTML never renders a runnable /browser data-prompt
        html = mcp_mod.get_atlas_html()
        self.assertNotIn('data-prompt="/browser', html)

    def test_context_budget_calibration_and_user_global_rule(self) -> None:
        """The budget must agree (within 15%) with the first-turn size measured in transcripts, on a synthetic install."""
        with tempfile.TemporaryDirectory() as td:
            install = _SyntheticInstall(Path(td))
            with install.active():
                atlas = ab.build_atlas(include_analytics=True, initial_tab="capabilities")
        b = atlas["contextBudget"]
        self.assertEqual(b["empiricalTurn1P50"], install.turn1_tokens)
        self.assertGreater(b["totalEstTokens"], 20000)
        self.assertGreater(b["savedTokens"], 10000)
        ratio = abs(b["totalEstTokens"] - b["empiricalTurn1P50"]) / b["empiricalTurn1P50"]
        self.assertLessEqual(ratio, 0.15, f"Budget {b['totalEstTokens']} drifted >15% from p50 {b['empiricalTurn1P50']}")

        # The owner's global rules file counts, and only what is really in the prompt does.
        rules = {r["plugin"]: r for r in atlas["rules"]}
        self.assertGreater(rules["RULE[user_global]"]["estTokens"], 1000)
        self.assertNotIn("figma", rules)
        self.assertEqual((b["eagerMcpCount"], b["lazyMcpCount"]), (2, 40))
        self.assertEqual((b["activeSkillCount"], b["jitSkillCount"]), (30, 12))
        self.assertEqual([o["server"] for o in b["orphanMcpCaches"]], ["old-plugin_hub"])

    def test_protected_plugin_cannot_be_converted_to_jit(self) -> None:
        self.assertFalse(mcp_mod.handle_jit_manage({"action": "convert_to_jit", "plugin": "cortex"})["ok"])

    @unittest.skipUnless(
        all((ab.MCP_CACHE_ROOT / s).is_dir() for s in ("homelab_netops", "cortex_vault")),
        "live calibration needs a machine with the full plugin set installed",
    )
    def test_context_budget_matches_this_machine(self) -> None:
        b = ab.build_atlas(include_analytics=True, initial_tab="capabilities")["contextBudget"]
        self.assertGreater(b["savedTokens"], 10000)
        if b["empiricalTurn1P50"] > 0:
            ratio = abs(b["totalEstTokens"] - b["empiricalTurn1P50"]) / b["empiricalTurn1P50"]
            self.assertLessEqual(ratio, 0.15, f"Budget {b['totalEstTokens']} drifted >15% from p50 {b['empiricalTurn1P50']}")


if __name__ == "__main__":
    unittest.main()
