#!/usr/bin/env python3
"""peer_exec only falls back to SSH when asked to, and only when the daemon was never reached.

No network and no SSH: urllib.request.urlopen and subprocess.run are replaced by fakes.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="peer-mesh-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ.pop("PEER_MESH_ALLOW_ANY_PEER_URL", None)

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import peer_mesh_mcp  # noqa: E402

MESH_VALUE = "unit-test-mesh-bearer-0123456789-abcdef"
CFG = {
    "self": "alpha",
    "port": 18789,
    "peers": {
        "alpha": {"os": "linux", "url": "https://alpha.example.ts.net:8443"},
        "beta": {"os": "linux", "url": "https://beta.example.ts.net:8443", "ssh": "beta-ssh"},
        "winbox": {"os": "windows", "url": "https://winbox.example.ts.net:8443", "ssh": "winbox-ssh"},
        "nourl": {"os": "linux", "ssh": "nourl-ssh"},
        "foreign": {"os": "linux", "url": "https://attacker.example", "ssh": "foreign-ssh"},
    },
}


def _ssh_ok(argv, **_kw):  # noqa: ANN001
    return subprocess.CompletedProcess(argv, 0, stdout="ran\n", stderr="")


class PeerExecFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(peer_mesh_mcp, "_load_config", return_value=(CFG, MESH_VALUE)).start()
        self.ssh = mock.patch.object(peer_mesh_mcp.subprocess, "run", side_effect=_ssh_ok).start()

    def _urlopen_raises(self, exc: BaseException) -> None:
        mock.patch.object(peer_mesh_mcp.urllib.request, "urlopen", side_effect=exc).start()

    def _exec(self, **extra) -> dict:
        args = {"peer": "beta", "command": "touch once.txt", **extra}
        res = peer_mesh_mcp.handle_tool("peer_exec", args)
        return json.loads(res["content"][0]["text"])

    def test_http_errors_are_never_retried_over_ssh(self) -> None:
        for code in (401, 403, 500):
            with self.subTest(code=code):
                self._urlopen_raises(urllib.error.HTTPError("https://beta", code, "x", {}, None))
                with self.assertRaises(RuntimeError) as ctx:
                    self._exec(allow_ssh_fallback=True)
                self.assertIn(f"HTTP {code}", str(ctx.exception))
        self.ssh.assert_not_called()

    def test_timeouts_and_resets_after_sending_are_never_retried(self) -> None:
        for exc in (
            TimeoutError("read timed out"),
            urllib.error.URLError(socket.timeout("timed out")),
            urllib.error.URLError(ConnectionResetError(104, "reset")),
        ):
            with self.subTest(exc=repr(exc)):
                self._urlopen_raises(exc)
                with self.assertRaises(Exception):
                    self._exec(allow_ssh_fallback=True)
        self.ssh.assert_not_called()

    def test_connection_refused_without_opt_in_reports_and_does_not_run(self) -> None:
        self._urlopen_raises(urllib.error.URLError(ConnectionRefusedError(111, "refused")))
        with self.assertRaises(RuntimeError) as ctx:
            self._exec()
        self.assertIn("allow_ssh_fallback", str(ctx.exception))
        self.ssh.assert_not_called()

    def test_opt_in_fallback_on_refused_or_dns_passes_cwd_and_shell(self) -> None:
        for reason in (ConnectionRefusedError(111, "refused"), socket.gaierror(-2, "Name or service not known")):
            with self.subTest(reason=repr(reason)):
                self.ssh.reset_mock()
                self._urlopen_raises(urllib.error.URLError(reason))
                out = self._exec(allow_ssh_fallback=True, cwd="/srv/my dir", shell="bash")
                self.assertEqual(out["transport"], "ssh-fallback")
                self.assertIn("daemon_error", out)
                argv = self.ssh.call_args.args[0]
                self.assertEqual(argv[-2], "beta-ssh")
                self.assertEqual(argv[-1], "bash -lc 'cd -- '\"'\"'/srv/my dir'\"'\"' && touch once.txt'")
                self.assertEqual(self.ssh.call_count, 1)

    def test_missing_daemon_url_may_fall_back_but_policy_refusal_may_not(self) -> None:
        out = peer_mesh_mcp.handle_tool("peer_exec", {"peer": "nourl", "command": "true", "allow_ssh_fallback": True})
        self.assertEqual(json.loads(out["content"][0]["text"])["transport"], "ssh-fallback")
        self.ssh.reset_mock()
        with self.assertRaises(ValueError):
            peer_mesh_mcp.handle_tool("peer_exec", {"peer": "foreign", "command": "true", "allow_ssh_fallback": True})
        self.ssh.assert_not_called()


class FallbackCommandTests(unittest.TestCase):
    def test_posix_shells(self) -> None:
        meta = {"os": "linux"}
        build = peer_mesh_mcp._build_ssh_fallback_command
        self.assertEqual(build(meta, "ls"), "ls")
        self.assertEqual(build(meta, "ls", cwd="/tmp"), "cd -- /tmp && ls")
        self.assertEqual(build(meta, "ls", shell="sh"), "/bin/sh -c ls")
        self.assertEqual(build(meta, "ls", shell="zsh"), "zsh -lc ls")
        for bad in ("cmd", "powershell", "pwsh"):
            with self.subTest(shell=bad), self.assertRaises(RuntimeError):
                build(meta, "ls", shell=bad)

    def test_windows_sets_location_and_refuses_other_interpreters(self) -> None:
        meta = {"os": "windows"}
        line = peer_mesh_mcp._build_ssh_fallback_command(meta, "dir", cwd=r"C:\it's here", shell="pwsh")
        self.assertTrue(line.startswith("pwsh -NoProfile -NonInteractive -EncodedCommand "))
        script = base64.b64decode(line.rsplit(" ", 1)[1]).decode("utf-16le")
        self.assertIn(r"Set-Location -LiteralPath 'C:\it''s here' -ErrorAction Stop", script)
        self.assertTrue(script.endswith("dir"))
        self.assertTrue(peer_mesh_mcp._build_ssh_fallback_command(meta, "dir").startswith("powershell "))
        for bad in ("cmd", "bash"):
            with self.subTest(shell=bad), self.assertRaises(RuntimeError):
                peer_mesh_mcp._build_ssh_fallback_command(meta, "dir", shell=bad)


if __name__ == "__main__":
    unittest.main()
