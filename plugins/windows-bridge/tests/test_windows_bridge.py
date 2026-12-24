#!/usr/bin/env python3
"""windows_bridge_mcp with every external program faked, so it runs on any OS."""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any, List
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import windows_bridge_mcp as win  # noqa: E402


class TestWindowsBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: List[Any] = []
        self.stdout = ""

        def run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
            self.calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0, self.stdout, "")

        p = mock.patch.object(win.subprocess, "run", side_effect=run)
        p.start()
        self.addCleanup(p.stop)

    def _search(self, query: str) -> List[str]:
        with mock.patch.object(win, "_find_es_exe", return_value="es.exe"), mock.patch.object(win.shutil, "which", side_effect=lambda n, **k: n):
            win.search_files(query, root_path="/tmp")
        return self.calls[-1][0]

    def test_a_search_is_never_read_as_an_option(self) -> None:
        self.assertEqual(self._search("report")[0], "es.exe")
        for query in ("-exit", "/reindex"):
            cmd = self._search(query)
            self.assertEqual(cmd[0], "fd")
            self.assertEqual(cmd[-3:-1], ["--", query])

    def test_child_processes_never_read_the_mcp_stream(self) -> None:
        self.stdout = '{"ok": true}'
        win._run_ps_encoded("exit")
        win._run_audio_guard("status")
        self._search("x")
        self._search("-x")
        with mock.patch.object(win.shutil, "which", side_effect=lambda n, **k: n):
            win.search_files("x", root_path="/tmp", content_search=True)
            win.search_files("x", root_path="/tmp", mode="rg_files")
        self.assertEqual([kw.get("stdin") for _, kw in self.calls], [subprocess.DEVNULL] * 6)

    def test_a_failed_device_switch_is_not_reported_as_ok(self) -> None:
        for action, flag in (("pin_mic", "pin_ok"), ("set_output", "switch_ok")):
            self.stdout = json.dumps({"ok": True, flag: False})
            res = win._run_audio_guard(action, out_match="x")
            self.assertFalse(res["ok"], action)
            self.stdout = json.dumps({"ok": True, flag: True})
            self.assertTrue(win._run_audio_guard(action, out_match="x")["ok"], action)

    def test_powershell_stops_at_the_first_error(self) -> None:
        # Otherwise a failed .NET call is skipped, the last line still prints and the exit code is 0.
        win.send_windows_toast("t", "m")
        script = base64.b64decode(self.calls[-1][0][-1]).decode("utf-16-le")
        self.assertEqual(script.strip().splitlines()[0], "$ErrorActionPreference = 'Stop'")

    def test_quotes_in_a_toast_cannot_leave_the_string(self) -> None:
        win.send_windows_toast("'; calc; '", "$(calc)")
        script = base64.b64decode(self.calls[-1][0][-1]).decode("utf-16-le")
        self.assertNotIn("calc", script)


class TestStdio(unittest.TestCase):
    def test_a_message_that_is_not_an_object_does_not_stop_the_server(self) -> None:
        out = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "windows_bridge_mcp.py")],
            input=b'[]\n3\n{"id":1,"method":"ping"}\n', capture_output=True, timeout=30,
        ).stdout.splitlines()
        self.assertEqual(json.loads(out[-1]), {"jsonrpc": "2.0", "id": 1, "result": {}})


if __name__ == "__main__":
    unittest.main()
