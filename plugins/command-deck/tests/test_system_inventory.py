#!/usr/bin/env python3
"""Isolated unit tests for Command Deck's system_inventory module."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import system_inventory as inv_mod  # noqa: E402


class SystemInventoryTests(unittest.TestCase):
    def test_collect_binaries_apps_plugins_and_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            local_bin = home / ".local" / "bin"
            local_bin.mkdir(parents=True)

            # Known binary
            mom = local_bin / "m-om"
            mom.write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
            os.chmod(mom, 0o755)

            doff = local_bin / "display-off"
            doff.write_text("#!/usr/bin/python3\nprint('ok')\n", encoding="utf-8")
            os.chmod(doff, 0o755)

            # Unknown custom script with docstring comment
            custom = local_bin / "my-custom-tool"
            custom.write_text("#!/usr/bin/env python3\n\"\"\"Synchronize custom audio presets.\"\"\"\n", encoding="utf-8")
            os.chmod(custom, 0o755)

            # Non-executable file should be skipped
            readme = local_bin / "README.txt"
            readme.write_text("ignore me", encoding="utf-8")
            os.chmod(readme, 0o644)

            # Desktop app + hidden app
            apps_dir = home / ".local" / "share" / "applications"
            apps_dir.mkdir(parents=True)
            (apps_dir / "custom-app.desktop").write_text(
                "[Desktop Entry]\nType=Application\nName=Custom Studio\nComment=Audio DSP studio\nExec=custom-studio %U\nCategories=AudioVideo;\n",
                encoding="utf-8",
            )
            (apps_dir / "hidden-app.desktop").write_text(
                "[Desktop Entry]\nType=Application\nName=Hidden Helper\nExec=helper\nNoDisplay=true\n",
                encoding="utf-8",
            )

            # Custom Omarchy shell plugin
            pdir = home / ".config" / "omarchy" / "plugins" / "m.demo"
            pdir.mkdir(parents=True)
            (pdir / "manifest.json").write_text(
                json.dumps({"id": "m.demo", "name": "Demo Widget", "version": "1.2.0", "description": "Live demo pill"}),
                encoding="utf-8",
            )
            (home / ".config" / "omarchy" / "shell.json").write_text(
                json.dumps({"bar": {"layout": {"right": [{"id": "m.demo"}]}}}),
                encoding="utf-8",
            )

            # Antigravity plugin & sidecar config
            gcfg = home / ".gemini" / "config"
            (gcfg / "plugins" / "alpha").mkdir(parents=True)
            (gcfg / "plugins" / "alpha" / "plugin.json").write_text(
                json.dumps({"name": "alpha", "version": "2.0.0", "description": "Alpha plugin"}),
                encoding="utf-8",
            )
            (gcfg / "config.json").write_text(
                json.dumps({
                    "plugins": {"alpha": {"enabled": True}},
                    "sidecars": {"nightly-test": {"enabled": False}},
                }),
                encoding="utf-8",
            )

            bins = inv_mod.collect_custom_binaries(home=home, extra_dirs=[local_bin])
            names = {b["name"] for b in bins}
            self.assertEqual(names, {"m-om", "display-off", "my-custom-tool"})
            by_name = {b["name"]: b for b in bins}
            self.assertEqual(by_name["m-om"]["category"], "Fleet & Sync")
            self.assertEqual(by_name["display-off"]["category"], "System")
            self.assertIn("SUPER + CTRL + 0", by_name["display-off"]["hotkey"])
            self.assertIn("Synchronize custom audio presets", by_name["my-custom-tool"]["description"])

            apps = inv_mod.collect_desktop_apps(home=home, app_dirs=[apps_dir], opt_dirs=[])
            self.assertEqual(len(apps), 1)
            self.assertEqual(apps[0]["name"], "Custom Studio")
            self.assertEqual(apps[0]["runCmd"], "custom-studio")

            splugins = inv_mod.collect_shell_plugins(home=home)
            self.assertEqual(len(splugins), 1)
            self.assertTrue(splugins[0]["activeInBar"])

            eco = inv_mod.collect_ecosystem(home=home)
            self.assertEqual(len(eco["plugins"]), 1)
            self.assertEqual(eco["plugins"][0]["name"], "alpha")
            self.assertEqual(len(eco["sidecars"]), 1)

            inv = {
                "binaries": bins,
                "apps": apps,
                "shellPlugins": splugins,
                "ecosystem": eco,
                "services": [],
            }
            hits = inv_mod.search_system_inventory(inv, "audio")
            hit_names = {h["name"] for h in hits}
            self.assertIn("my-custom-tool", hit_names)
            self.assertIn("Custom Studio", hit_names)


if __name__ == "__main__":
    unittest.main()
