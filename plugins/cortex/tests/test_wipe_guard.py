#!/usr/bin/env python3
"""Wrapped and relocated wipes must be denied by every PreToolUse guard; ordinary cleanup must not.

Commands are only evaluated as text. Nothing here is executed.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import sys
import unittest
from pathlib import Path

PLUGINS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGINS / "cortex" / "scripts"))

import safety_guard  # noqa: E402
import wipe_guard  # noqa: E402

BREAKERS = {}
for _name in ("macos-bridge", "windows-bridge", "omarchy-bridge"):
    _spec = importlib.util.spec_from_file_location(
        _name.replace("-", "_") + "_breaker", PLUGINS / _name / "scripts" / "circuit_breaker.py"
    )
    BREAKERS[_name] = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(BREAKERS[_name])

ENCODED = base64.b64encode("Remove-Item -Recurse -Force C:\\".encode("utf-16-le")).decode("ascii")

WIPES = [
    "bash -c 'rm -rf ~'",
    'sh -c "rm -rf /"',
    "bash -lc 'cd ~ && rm -rf *'",
    "bash -c \"bash -c 'rm -rf ~'\"",
    'zsh -c "cd / ; rm -rf ./*"',
    "eval 'rm -rf $HOME'",
    "echo 'rm -rf ~' | sh",
    "ssh -p 22 host 'rm -rf /'",
    "cd ~ && rm -rf *",
    "cd / && rm -rf .",
    "cd && rm -rf ./*",
    "cd ~ || exit 1; rm -rf .* *",
    "pushd ~ && rm -rf *",
    "env FOO=1 rm -rf ~",
    "nohup nice -n 5 rm -rf ~",
    "sudo -u root rm -rf /etc",
    "/usr/bin/rm -rf ~",
    "\\rm -rf ~",
    "rm -r -f -- ~",
    "rm --recursive --force /home/someone",
    'rm -rf "${HOME:?}"/*',
    "(rm -rf ~)",
    "echo $(rm -rf ~)",
    'echo "$(rm -rf ~)"',
    "echo `rm -rf ~`",
    "if true; then rm -rf ~; fi",
    "{ rm -rf ~; }",
    "D=~; rm -rf $D",
    "rm${IFS}-rf${IFS}~",
    "find ~ -delete",
    "find / -exec rm -rf {} +",
    "ls ~ | xargs rm -rf",
    "xargs rm -rf ~",
    "rsync -a --delete /tmp/empty/ ~/",
    'dd if=/dev/zero of="/dev/sda"',
    "cat /dev/zero > /dev/nvme0n1",
    "shred -n1 /dev/sda",
    'powershell -NoProfile -Command "Remove-Item -Recurse -Force C:\\Users\\me"',
    "powershell -enc " + ENCODED,
    'pwsh "ri ~ -Recurse"',
    "Get-ChildItem C:\\ | Remove-Item -Recurse -Force",
    "cd C:\\; Remove-Item * -Recurse",
    'cmd /c "rd /s /q C:\\"',
]

ORDINARY = [
    "rm -rf ./build dist node_modules",
    "rm -rf ~/projects/app/build",
    "cd ~/projects/app && rm -rf *",
    "cd ~ && cd projects/app && rm -rf ./*",
    "cd /tmp/work && rm -rf .",
    "rm -rf *",
    "rm ~/notes.txt",
    "bash -c 'rm -rf /tmp/scratch'",
    "ssh host 'rm -rf /tmp/scratch'",
    "D=/tmp/x; rm -rf $D",
    "find . -name '*.pyc' -delete",
    "find ~ -name .DS_Store -delete",
    "find ~ -name node_modules -prune | xargs rm -rf",
    "ls ~",
    "grep -rf ~/patterns.txt /etc",
    "git commit -m 'never run rm -rf ~ again'",
    'echo "x > /dev/sda"',
    "echo done > /dev/null",
    "dd if=/dev/sda1 of=backup.img",
    "rsync -a --delete src/ ~/projects/app/",
    "Remove-Item -Recurse -Force .\\dist",
    "Remove-Item C:\\work\\app\\dist -Recurse",
    "Get-ChildItem C:\\ -Filter *.tmp | Remove-Item -Recurse",
    "rmdir /s /q build",
    'python3 -c "print(1)"',
    'echo "unbalanced',
    "",
]


def decisions(cmd, **extra):
    """{guard name: decision} for one run_command call, through each guard's real entry point."""
    args = {"CommandLine": cmd, **extra}
    out = {"cortex": safety_guard.evaluate_payload({"toolCall": {"name": "run_command", "args": args}})["decision"]}
    for name, mod in BREAKERS.items():
        out[name] = mod.evaluate_tool_call("run_command", args)[0]
    return out


class TestWipeGuard(unittest.TestCase):
    def assert_all(self, expected, cmd, **extra):
        for guard, decision in decisions(cmd, **extra).items():
            with self.subTest(guard=guard, cmd=cmd, **extra):
                self.assertEqual(decision, expected)

    def test_copies_are_identical(self):
        canonical = (PLUGINS / "cortex" / "scripts" / "wipe_guard.py").read_bytes()
        for name in BREAKERS:
            self.assertEqual((PLUGINS / name / "scripts" / "wipe_guard.py").read_bytes(), canonical, name)

    def test_wipes_are_denied(self):
        for cmd in WIPES:
            self.assert_all("deny", cmd)

    def test_ordinary_cleanup_is_allowed(self):
        for cmd in ORDINARY:
            self.assert_all("allow", cmd)

    def test_working_directory_of_the_call_counts(self):
        self.assert_all("deny", "rm -rf *", Cwd="/")
        self.assert_all("deny", "rm -rf .", Cwd="C:\\")
        self.assert_all("allow", "rm -rf *", Cwd="/tmp/work")

    def test_peer_exec_with_json_string_arguments(self):
        args = {"ServerName": "homelab_netops", "ToolName": "peer_exec",
                "Arguments": json.dumps({"peer": "x", "command": "bash -c 'rm -rf ~'"})}
        res = safety_guard.evaluate_payload({"toolCall": {"name": "call_mcp_tool", "args": args}})
        self.assertEqual(res["decision"], "deny")
        for name, mod in BREAKERS.items():
            self.assertEqual(mod.evaluate_tool_call("call_mcp_tool", args)[0], "deny", name)

    def test_encoded_powershell_reaches_the_regex_rules(self):
        enc = base64.b64encode("Clear-Disk -Number 1".encode("utf-16-le")).decode("ascii")
        self.assertEqual(safety_guard.evaluate_command("powershell -EncodedCommand " + enc)["decision"], "deny")
        self.assertEqual(wipe_guard.nested_commands("powershell -enc not-base64!"), [])


if __name__ == "__main__":
    unittest.main()
