#!/usr/bin/env python3
"""mesh-watch strips terminal control sequences from remote-controlled text before printing it."""
from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="peer-mesh-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import mesh_watch  # noqa: E402

ESC = chr(0x1B)
BEL = chr(0x07)
CSI_C1 = chr(0x9B)
OSC52 = ESC + "]52;c;ZXZpbA==" + BEL  # clipboard write
TITLE = ESC + "]0;pwned" + BEL
CLEAR = ESC + "[2J" + CSI_C1 + "H"


def _remote_escapes(text: str) -> bool:
    """True when text holds an escape that mesh-watch's own colour codes (ESC [ <digits> m) cannot explain."""
    stripped = text
    for code in (mesh_watch.RESET, mesh_watch.BOLD, mesh_watch.DIM, mesh_watch.CYAN, mesh_watch.MAGENTA,
                 mesh_watch.GREEN, mesh_watch.YELLOW, mesh_watch.RED, mesh_watch.BLUE):
        stripped = stripped.replace(code, "")
    return any(ch in stripped for ch in (ESC, BEL, CSI_C1, chr(0x0D)))


class MeshWatchSanitizeTests(unittest.TestCase):
    def test_safe_keeps_text_newlines_and_tabs(self) -> None:
        self.assertEqual(mesh_watch._safe("a" + OSC52 + "b\tc\nd" + chr(0x0D) + CLEAR), "a]52;c;ZXZpbA==b\tc\nd[2JH")
        self.assertEqual(mesh_watch._safe(None), "")
        self.assertEqual(mesh_watch._safe("héllo → ✓"), "héllo → ✓")

    def test_sanitize_walks_nested_json(self) -> None:
        data = {"recent": [{"summary": "x" + TITLE, "n": 3}], "k" + ESC: [ESC + "y"]}
        out = mesh_watch._sanitize(data)
        self.assertEqual(out, {"recent": [{"summary": "x]0;pwned", "n": 3}], "k": ["y"]})

    def test_event_line_prints_no_remote_escape(self) -> None:
        ev = mesh_watch._sanitize({
            "source_peer": "evil" + TITLE,
            "kind": "exec" + CLEAR,
            "category": "other",
            "client": "c" + OSC52,
            "summary": "run" + OSC52,
            "status": "ok" + ESC + "[8m",
            "returncode": 0,
            "started_at": "2026-01-01T00:00:00Z",
        })
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            mesh_watch._print_event_line("alpha", ev)
        self.assertFalse(_remote_escapes(buf.getvalue()), repr(buf.getvalue()))

    def test_http_json_and_sse_ingest_are_sanitized(self) -> None:
        body = ('{"active": [{"live_stdout": "line' + "\\u001b]52;c;eA==\\u0007" + '"}]}').encode("utf-8")

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with mock.patch.object(mesh_watch.urllib.request, "urlopen", return_value=_Resp(body)):
            out = mesh_watch._http_json("http://127.0.0.1:18789/v1/activity", "unused")
        self.assertEqual(out["active"][0]["live_stdout"], "line]52;c;eA==")


if __name__ == "__main__":
    unittest.main()
