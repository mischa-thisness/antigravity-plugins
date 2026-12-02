#!/usr/bin/env python3
"""When the Cortex MCP server starts a peer sync (hermetic: temp home, sync function stubbed, no network)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="cortex-mcp-sync-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ.setdefault("CORTEX_DIR", os.path.join(_TMP_HOME, "cortex"))

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cortex_mcp  # noqa: E402
import cortex_sync  # noqa: E402


class SyncTriggerTests(unittest.TestCase):
    """PERF-12: heartbeat bookkeeping does not start a sync, and bursts of writes share one."""

    def setUp(self) -> None:
        self.cortex_dir = Path(tempfile.mkdtemp(prefix="cx-", dir=_TMP_HOME))
        self.conn = cortex_mcp.init_cortex(self.cortex_dir)
        self.addCleanup(self.conn.close)

    def _intent(self, **args: object) -> None:
        cortex_mcp.handle_tool("intent_manage", dict(args), self.cortex_dir, self.conn)

    def test_touch_checked_does_not_trigger_a_sync(self) -> None:
        with mock.patch.object(cortex_mcp, "trigger_background_sync") as trig:
            self._intent(action="create", title="Watch the inbox", directive="d")
            self.assertEqual(trig.call_count, 1)
            intent_id = self.conn.execute("SELECT id FROM standing_intents").fetchone()[0]
            self._intent(action="touch_checked", intent_id=intent_id)
            self._intent(action="list")
            self.assertEqual(trig.call_count, 1, "touch_checked and list must not start a sync")
            self._intent(action="update_status", intent_id=intent_id, status="paused")
            self.assertEqual(trig.call_count, 2)

    def test_burst_of_writes_is_one_sync_and_flush_runs_it(self) -> None:
        calls = []
        with mock.patch.dict(os.environ, {"CORTEX_SYNC_DEBOUNCE_SEC": "60"}), \
                mock.patch.object(cortex_sync, "sync_with_peers", side_effect=lambda **kw: calls.append(kw) or {"ok": True}):
            for _ in range(5):
                cortex_mcp.trigger_background_sync(self.cortex_dir)
            self.assertEqual(calls, [], "the sync waits for the debounce window")
            cortex_mcp.flush_background_sync(timeout=10)
        self.assertEqual(len(calls), 1)
        self.assertFalse(cortex_mcp._SYNC_RUNNING)


if __name__ == "__main__":
    unittest.main()
