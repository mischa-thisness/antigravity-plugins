#!/usr/bin/env python3
"""Colab Cloud Hub UI: session names, hosts and log paths never land inside inline JS handlers.

Inline handlers such as onclick="f(${JSON.stringify(x).replace(/"/g, '&quot;')})" break out when a value
holds a literal entity, so rendered buttons carry data-* attributes and one delegated click listener.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

UI_FILE = Path(__file__).resolve().parent.parent / "scripts" / "cloud_hub_ui.html"


class UiHandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.html = UI_FILE.read_text(encoding="utf-8")

    def test_no_interpolated_inline_handlers(self) -> None:
        self.assertIsNone(re.search(r"\son[a-z]+=\"[^\"]*\$\{", self.html))
        self.assertNotIn(".replace(/\"/g, '&quot;')", self.html)

    def test_delegated_actions_cover_the_card_buttons(self) -> None:
        self.assertIn('closest("[data-action]")', self.html)
        for action in ("open-log", "open-local", "copy", "toggle-tail", "stop-arm", "stop-cancel", "stop-session"):
            with self.subTest(action=action):
                self.assertIn(f'data-action="{action}"', self.html)
                self.assertIn(f'case "{action}":', self.html)


if __name__ == "__main__":
    unittest.main()
