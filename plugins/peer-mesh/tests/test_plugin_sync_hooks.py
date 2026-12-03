#!/usr/bin/env python3
"""peer_sync_plugin pins ${PLUGIN_ROOT} in hooks.json to the plugin's install directory on the target,
as install.py does, so a synced safety hook never depends on the host's cwd.

Pure function test: no network, no files outside a temp home.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_TMP_HOME = tempfile.mkdtemp(prefix="peer-mesh-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import peer_mesh_mcp  # noqa: E402

REPO_PLUGINS = Path(__file__).resolve().parents[2]


def _commands(obj: dict) -> list:
    out = []
    for group in obj.values():
        for entries in group.values() if isinstance(group, dict) else []:
            for entry in entries if isinstance(entries, list) else []:
                if isinstance(entry, dict):
                    if "command" in entry:
                        out.append(entry["command"])
                    out += [h["command"] for h in entry.get("hooks", []) if "command" in h]
    return out


class PluginSyncHookPathTests(unittest.TestCase):
    def rewrite(self, plugin: str, target_os: str, plugins_dir: str) -> list:
        raw = (REPO_PLUGINS / plugin / "hooks.json").read_bytes()
        meta = {"python": "/usr/bin/python3" if target_os != "windows" else r"C:\Python313\python.exe", "plugins_dir": plugins_dir}
        out = peer_mesh_mcp._rewrite_plugin_for_target("hooks.json", raw, target_os, meta, plugin_name=plugin)
        return _commands(json.loads(out))

    def test_posix_target_gets_absolute_script_path(self) -> None:
        cmds = self.rewrite("agency-engine", "linux", "/home/example/.gemini/config/plugins")
        self.assertEqual(cmds, ["/usr/bin/python3 /home/example/.gemini/config/plugins/agency-engine/scripts/safety_guard.py"])

    def test_windows_target_gets_backslash_path_quoted_with_spaces(self) -> None:
        cmds = self.rewrite("life-os", "windows", r"C:\Users\Example User\.gemini\config\plugins")
        self.assertEqual(len(cmds), 1)
        self.assertTrue(
            cmds[0].endswith(r'"C:\Users\Example User\.gemini\config\plugins\life-os\scripts\session_boot.py"'), cmds[0]
        )

    def test_no_placeholder_or_relative_path_left(self) -> None:
        for plugin in ("agency-engine", "beeper-bridge", "cortex-memory", "life-os", "macos-control", "windows-control"):
            for target_os in ("linux", "darwin", "windows"):
                for cmd in self.rewrite(plugin, target_os, "/opt/example/plugins" if target_os != "windows" else r"C:\example\plugins"):
                    with self.subTest(plugin=plugin, target_os=target_os):
                        self.assertNotIn("${PLUGIN_ROOT}", cmd)
                        self.assertNotIn("./scripts", cmd)


if __name__ == "__main__":
    unittest.main()
