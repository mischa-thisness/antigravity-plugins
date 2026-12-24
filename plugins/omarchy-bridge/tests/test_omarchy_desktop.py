#!/usr/bin/env python3
"""Desktop-control behaviour of omarchy_bridge_mcp with fake Hyprland, PipeWire and Wayland tools."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import omarchy_bridge_mcp as om  # noqa: E402

CLIENTS = [
    {"address": "0xaa", "class": "firefox", "title": "Notes - bank"},
    {"address": "0xbb", "class": "kitty", "title": "Notes"},
]

WPCTL_STATUS = """Audio
 ├─ Devices:
 │      40. Built-in Audio                      [alsa]
 │
 ├─ Sinks:
 │  *   46. Built-in Speakers                   [vol: 0.40]
 │
 ├─ Sources:
 │  *   60. WH-1000XM4                          [vol: 1.00]
{extra} │
 ├─ Filters:
 │      70. echo-cancel-source                  [Audio/Source]
 │
 └─ Streams:
        80. Firefox
Video
 ├─ Sources:
 │  *   90. Laptop Webcam (V4L2)
"""


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: List[List[str]] = []
        self.answers: Dict[str, Tuple[int, str, str]] = {}

        def fake(cmd: List[str], input_text: Optional[str] = None, timeout: int = 15) -> Tuple[int, str, str]:
            self.calls.append(cmd)
            line = " ".join(cmd)
            return next((v for k, v in self.answers.items() if line.startswith(k)), (0, "ok", ""))

        for p in (
            mock.patch.object(om, "_run_text", side_effect=fake),
            mock.patch.object(om.shutil, "which", side_effect=lambda n, **k: f"/usr/bin/{n}"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.answers["hyprctl -j clients"] = (0, json.dumps(CLIENTS), "")


class TestWindows(Base):
    def test_close_needs_both_class_and_title_to_match(self) -> None:
        res = om.tool_window_manage({"action": "close", "app_class": "slack", "title": "Notes"})
        self.assertFalse(res["ok"])
        self.assertFalse([c for c in self.calls if "closewindow" in c])

    def test_a_stale_address_does_not_pick_another_window(self) -> None:
        self.assertFalse(om.tool_window_manage({"action": "close", "address": "0xdead", "title": "Notes"})["ok"])

    def test_a_refused_dispatch_is_reported_as_failed(self) -> None:
        self.answers["hyprctl dispatch"] = (0, "No such monitor", "")
        self.assertFalse(om.tool_window_manage({"action": "move_monitor", "address": "0xbb", "monitor": "DP-9"})["ok"])
        self.answers["hyprctl dispatch"] = (0, "ok", "")
        self.assertTrue(om.tool_window_manage({"action": "focus", "address": "0xbb"})["ok"])

    def test_unreachable_hyprland_is_not_an_empty_desktop(self) -> None:
        self.answers["hyprctl -j clients"] = (1, "", "HYPRLAND_INSTANCE_SIGNATURE not set")
        self.assertFalse(om.tool_window_manage({"action": "list"}).get("ok", True))


class TestAudio(Base):
    def _pin(self, extra: str) -> Dict[str, Any]:
        self.answers["wpctl status"] = (0, WPCTL_STATUS.replace("{extra}", extra), "")
        self.answers["wpctl inspect 60"] = (0, '  * device.api = "bluez5"\n    node.name = "bluez_input.AA"', "")
        self.answers["wpctl inspect"] = (0, '  * device.api = "alsa"', "")
        return om.tool_audio_guard({"action": "pin_mic"})

    def test_a_bluetooth_headset_with_a_plain_name_is_skipped(self) -> None:
        res = self._pin(" │      61. Internal Mic                        [vol: 0.80]\n")
        self.assertEqual((res["ok"], res.get("pinned_source_id")), (True, "61"))

    def test_filters_and_webcams_are_never_pinned_as_the_microphone(self) -> None:
        self.assertFalse(self._pin("")["ok"])
        self.assertFalse([c for c in self.calls if "set-default" in c])


class TestSearchAndScreenshot(Base):
    def test_a_query_starting_with_a_dash_is_not_an_option(self) -> None:
        for mode, tool in (("content", "rg"), ("filename", "fd")):
            om.tool_search_files({"query": "--exec=x", "mode": mode, "path": "/tmp"})
            cmd = self.calls[-1]
            self.assertEqual(cmd[0], tool)
            self.assertLess(cmd.index("--"), cmd.index("--exec=x"))

    def test_content_search_without_ripgrep_says_so(self) -> None:
        with mock.patch.object(om.shutil, "which", side_effect=lambda n, **k: None if n == "rg" else f"/usr/bin/{n}"):
            res = om.tool_search_files({"query": "needle", "mode": "content"})
        self.assertFalse(res["ok"])
        self.assertIn("rg", res["error"])

    def test_a_missing_region_or_window_never_captures_the_whole_desktop(self) -> None:
        self.answers["hyprctl -j activewindow"] = (0, "{}", "")
        for args in ({"mode": "region"}, {"mode": "active_window"}):
            self.assertFalse(om.tool_screenshot(args)["ok"])
        self.assertFalse([c for c in self.calls if c[0] == "grim"])

    def test_home_shortcut_in_the_output_path_is_expanded(self) -> None:
        om.tool_screenshot({"output_path": "~/shot.png"})
        self.assertEqual(self.calls[-1][-1], str(Path.home() / "shot.png"))

    def test_notification_text_is_not_an_option(self) -> None:
        om.tool_notify({"title": "-x", "message": "-5 degrees"})
        self.assertEqual(self.calls[-1][-3:], ["--", "-x", "-5 degrees"])


class TestProcesses(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "needs a POSIX shell script")
    def test_copy_does_not_wait_for_the_clipboard_owner(self) -> None:
        # The real wl-copy leaves a child behind that owns the selection and keeps stderr open.
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "wl-copy"
            fake.write_text(f'#!/bin/sh\ncat > "{tmp}/copied"\nsleep 3 </dev/null >/dev/null &\nexit 0\n', encoding="utf-8")
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": tmp + os.pathsep + os.environ.get("PATH", "")}):
                t0 = time.monotonic()
                res = om.tool_clipboard({"action": "set", "text": "hi\n"})
            self.assertTrue(res["ok"], res)
            self.assertLess(time.monotonic() - t0, 2)
            self.assertEqual((Path(tmp) / "copied").read_bytes(), b"hi\n")

    def test_pasted_indentation_survives(self) -> None:
        done = subprocess.CompletedProcess([], 0, b"    return 1\n", b"")
        with mock.patch.object(om.shutil, "which", return_value="wl-paste"), mock.patch.object(om.subprocess, "run", return_value=done):
            self.assertEqual(om.tool_clipboard({"action": "get"})["text"], "    return 1\n")

    def test_child_processes_never_read_the_mcp_stream(self) -> None:
        with mock.patch.object(om.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"", b"")) as run:
            om._run(["hyprctl"])
        self.assertEqual(run.call_args.kwargs.get("stdin"), subprocess.DEVNULL)

    def test_a_message_that_is_not_an_object_does_not_stop_the_server(self) -> None:
        out = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "omarchy_bridge_mcp.py")],
            input=b'[]\n3\n{"id":1,"method":"ping"}\n', capture_output=True, timeout=30,
        ).stdout.splitlines()
        self.assertEqual(json.loads(out[-1]), {"jsonrpc": "2.0", "id": 1, "result": {}})


if __name__ == "__main__":
    unittest.main()
