#!/usr/bin/env python3
"""A setting documented under a name that the code does not read is silently ignored, so check the names."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_DIR / "scripts"))

import homelab_config as hcfg  # noqa: E402

GUIDE = (PLUGIN_DIR / "docs" / "CONFIGURATION.md").read_text(encoding="utf-8")
README = (PLUGIN_DIR / "README.md").read_text(encoding="utf-8")


class TestDocumentedNames(unittest.TestCase):
    def test_config_keys_exist(self) -> None:
        roots = "|".join(["nodes", "mesh", "peer_mesh", "network", *hcfg.DEFAULT_CONFIG])
        found = set(re.findall(rf"`((?:{roots})\.[a-z_]+(?:\.[a-z_]+)*)", GUIDE + README))
        self.assertGreater(len(found), 15)
        for dotted in sorted(found):
            with self.subTest(key=dotted):
                node = hcfg.DEFAULT_CONFIG
                for part in dotted.split("."):
                    self.assertTrue(part in node, "the code does not know this key")
                    node = node[part]

    def test_credential_variables_are_read(self) -> None:
        code = "".join(p.read_text(encoding="utf-8") for p in (PLUGIN_DIR / "scripts").glob("*.py"))
        names = set(re.findall(r"`([A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+)`", GUIDE))
        self.assertGreater(len(names), 20)
        for name in sorted(names):
            with self.subTest(variable=name):
                self.assertTrue(name in code, "no script reads it")


if __name__ == "__main__":
    unittest.main()
