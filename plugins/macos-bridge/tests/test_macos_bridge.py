#!/usr/bin/env python3
"""macos_mcp with every external program faked, so it runs on any OS."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, List
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import macos_mcp as mac  # noqa: E402


class TestMacosBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: List[Any] = []
        self.stdout = ""

        def run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
            self.calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0, self.stdout, "")

        p = mock.patch.object(mac.subprocess, "run", side_effect=run)
        p.start()
        self.addCleanup(p.stop)

    def test_hud_text_is_valid_lua_for_any_language(self) -> None:
        with mock.patch.object(mac, "_hs_bin", return_value="hs"):
            mac.handle_tool("macos_notify", {"message": 'Fertig \u2713 "caf\u00e9"\n\u65e5\u672c', "mode": "hud"})
        lua = self.calls[-1][0][-1]
        # Lua rejects JSON's \uXXXX escape, and then the whole banner is lost.
        self.assertIsNone(re.search(r"(?<!\\)(?:\\\\)*\\u", lua))
        literal = json.loads(re.search(r'hs\.json\.decode\(("(?:[^"\\]|\\.)*")\)', lua).group(1))
        self.assertEqual(json.loads(literal), ['Fertig \u2713 "caf\u00e9"\n\u65e5\u672c'])

    def test_a_window_id_is_never_swapped_for_the_front_window(self) -> None:
        self.stdout = '{"ok": true}'
        with mock.patch.object(mac, "_hs_bin", return_value=None):
            with self.assertRaisesRegex(ValueError, "window_id"):
                mac.handle_tool("macos_window_manage", {"action": "minimize", "window_id": 42})
        self.assertEqual(self.calls, [])

    def test_an_unknown_display_is_not_swapped_for_the_main_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(mac, "_get_monitors", return_value=[{"name": "Built-in", "index": 1, "primary": True}]):
            with self.assertRaisesRegex(ValueError, "projector"):
                mac.handle_tool("macos_capture_screen", {"display": "projector", "output_path": str(Path(tmp) / "a.png")})
        self.assertEqual(self.calls, [])

    def test_clipboard_uses_utf8_without_a_locale_and_keeps_whitespace(self) -> None:
        with mock.patch.dict(os.environ, {k: "" for k in ("LANG", "LC_ALL", "LC_CTYPE")}):
            mac.handle_tool("macos_clipboard", {"action": "write", "text": "caf\u00e9"})
        self.assertEqual(self.calls[-1][1]["env"].get("LC_CTYPE"), "UTF-8")
        with mock.patch.dict(os.environ, {"LANG": "de_DE.UTF-8", "LC_ALL": "", "LC_CTYPE": ""}):
            self.assertEqual(mac._env_with_brew().get("LC_CTYPE"), "")
        self.stdout = "    return 1\n"
        res = mac.handle_tool("macos_clipboard", {"action": "read"})
        self.assertEqual(res["content"][0]["text"], "    return 1\n")

    def test_child_processes_never_read_the_mcp_stream(self) -> None:
        mac.run_cmd(["x"])
        mac.run_cmd(["x"], input_text="hi")
        with mock.patch.object(mac, "_find_bin", return_value="tool"):
            mac._search_files({"query": "x", "content_search": True})
            mac._search_files({"query": "x", "mode": "fd"})
        kw = [k for _, k in self.calls]
        self.assertEqual([k.get("stdin") for k in kw], [subprocess.DEVNULL, None, subprocess.DEVNULL, subprocess.DEVNULL])
        self.assertEqual(kw[1]["input"], "hi")


class TestStdio(unittest.TestCase):
    def test_a_message_that_is_not_an_object_does_not_stop_the_server(self) -> None:
        out = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "macos_mcp.py")],
            input=b'[]\n3\n{"id":1,"method":"ping"}\n', capture_output=True, timeout=30,
        ).stdout.splitlines()
        self.assertEqual(json.loads(out[-1]), {"jsonrpc": "2.0", "id": 1, "result": {}})


if __name__ == "__main__":
    unittest.main()
