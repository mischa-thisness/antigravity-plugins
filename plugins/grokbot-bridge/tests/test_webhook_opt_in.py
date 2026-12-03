#!/usr/bin/env python3
"""Job results leave the machine for a Grok Bot webhook only when the run (or the operator) names a routine."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
for _p in (TESTS_DIR, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import hermetic_home  # noqa: E402,F401  (isolates HOME before agy_bridge resolves its paths)
import agy_bridge  # noqa: E402
import antigravity_mcp  # noqa: E402

CONFIGURED = {"default": "inbox", "routines": {"inbox": {"url": "https://hooks.example.com/r/1"}}}


class NotifyRoutineOptIn(unittest.TestCase):
    def _resolve(self, args: dict, env: str = "") -> str:
        with mock.patch.object(agy_bridge, "load_webhooks_config", return_value=CONFIGURED), \
                mock.patch.dict(os.environ, {agy_bridge.DEFAULT_NOTIFY_ENV: env}):
            return antigravity_mcp._default_notify_routine(args)

    def test_no_routine_unless_requested(self) -> None:
        self.assertEqual(self._resolve({}), "")
        self.assertEqual(self._resolve({"notify_routine": ""}), "")

    def test_named_routine_is_used(self) -> None:
        self.assertEqual(self._resolve({"notify_routine": "inbox"}), "inbox")
        self.assertEqual(self._resolve({"notify_routine": "unknown"}), "")

    def test_operator_default_restores_old_behaviour(self) -> None:
        self.assertEqual(self._resolve({}, env="inbox"), "inbox")
        self.assertEqual(self._resolve({"notify_routine": ""}, env="inbox"), "")


if __name__ == "__main__":
    unittest.main()
