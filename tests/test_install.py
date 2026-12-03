#!/usr/bin/env python3
"""install.py: golden tests for normalize_for_target plus install/uninstall edge cases.

normalize_for_target rewrites every plugin's mcp_config.json and hooks.json for the target OS. The
golden file pins its output for every plugin x {darwin, windows, linux} with fixed placeholder
interpreter and home paths, so any change to the rewriter shows up as a reviewable diff.

Regenerate after an intended change:  python tests/test_install.py --update-golden
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any, Dict

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

import install  # noqa: E402

GOLDEN_FILE = Path(__file__).resolve().parent / "golden" / "normalize_for_target.json"
CONFIG_FILES = ("mcp_config.json", "hooks.json")

# Placeholder environments; no real interpreter or home directory is involved.
PINNED_BINS: Dict[str, Dict[str, str]] = {
    "darwin": {
        "home": "/Users/username",
        "py": "/opt/homebrew/bin/python3",
        "node": "/opt/homebrew/bin/node",
        "npx": "/opt/homebrew/bin/npx",
        "cortex": "/Users/username/.gemini/cortex",
        "plugins_dir": "/Users/username/.gemini/config/plugins",
        "path": "/opt/homebrew/bin:/usr/bin:/bin",
    },
    "windows": {
        "home": "C:\\Users\\username",
        "py": "C:\\Program Files\\Python\\python.exe",
        "node": "C:\\Program Files\\nodejs\\node.exe",
        "npx": "C:\\Program Files\\nodejs\\npx.cmd",
        "cortex": "C:\\Users\\username\\.gemini\\cortex",
        "plugins_dir": "C:\\Users\\username\\.gemini\\config\\plugins",
        "path": "C:\\Program Files\\nodejs;C:\\Windows\\System32",
    },
    "linux": {
        "home": "/home/username",
        "py": "/usr/bin/python3",
        "node": "/usr/bin/node",
        "npx": "/usr/bin/npx",
        "cortex": "/home/username/.gemini/cortex",
        "plugins_dir": "/home/username/.gemini/config/plugins",
        "path": "/usr/local/bin:/usr/bin:/bin",
    },
}


def render_all() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for target_os, bins in PINNED_BINS.items():
        per_os: Dict[str, Any] = {}
        for pname in install.ALL_PLUGINS:
            for rel in CONFIG_FILES:
                src = install.REPO_PLUGINS / pname / rel
                if not src.is_file():
                    continue
                raw = install.normalize_for_target(rel, src.read_bytes(), target_os, pname, bins)
                per_os[f"{pname}/{rel}"] = json.loads(raw.decode("utf-8"))
        out[target_os] = per_os
    return out


def write_golden() -> None:
    GOLDEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN_FILE.write_bytes((json.dumps(render_all(), indent=2, sort_keys=True) + "\n").encode("utf-8"))


class NormalizeGoldenTests(unittest.TestCase):
    def test_matches_golden_for_every_plugin_and_os(self) -> None:
        golden = json.loads(GOLDEN_FILE.read_text(encoding="utf-8"))
        current = render_all()
        self.assertEqual(sorted(golden), sorted(current))
        for target_os in current:
            self.assertEqual(sorted(golden[target_os]), sorted(current[target_os]), f"{target_os}: config file set changed")
            for key, obj in current[target_os].items():
                with self.subTest(os=target_os, file=key):
                    self.assertEqual(obj, golden[target_os][key], "rerun: python tests/test_install.py --update-golden")

    def test_every_plugin_config_is_covered(self) -> None:
        golden = json.loads(GOLDEN_FILE.read_text(encoding="utf-8"))
        on_disk = {
            f"{p.parent.name}/{p.name}" for rel in CONFIG_FILES for p in install.REPO_PLUGINS.glob(f"*/{rel}")
        }
        for target_os in PINNED_BINS:
            self.assertEqual(set(golden[target_os]), on_disk, target_os)


class NormalizeBehaviourTests(unittest.TestCase):
    def normalized(self, target_os: str, pname: str, rel: str) -> str:
        src = install.REPO_PLUGINS / pname / rel
        return install.normalize_for_target(rel, src.read_bytes(), target_os, pname, PINNED_BINS[target_os]).decode("utf-8")

    def test_no_placeholder_home_or_bare_interpreter_left(self) -> None:
        for target_os in PINNED_BINS:
            for pname in install.ALL_PLUGINS:
                for rel in CONFIG_FILES:
                    if not (install.REPO_PLUGINS / pname / rel).is_file():
                        continue
                    with self.subTest(os=target_os, file=f"{pname}/{rel}"):
                        text = self.normalized(target_os, pname, rel)
                        self.assertNotIn("${HOME}", text)
                        obj = json.loads(text)
                        for cmd in _commands(obj):
                            self.assertFalse(cmd.startswith(("python3 ", "python ")), cmd)
                            self.assertNotIn(cmd, ("python3", "python", "node"))

    def test_windows_hook_commands_use_quoted_interpreter_and_utf8(self) -> None:
        text = self.normalized("windows", "agency-engine", "hooks.json")
        cmd = next(iter(_commands(json.loads(text))))
        self.assertTrue(cmd.startswith('"C:\\Program Files\\Python\\python.exe" -X utf8 '), cmd)

    def test_posix_interpreter_with_space_is_quoted(self) -> None:
        bins = dict(PINNED_BINS["linux"], py="/opt/my tools/python3")
        src = install.REPO_PLUGINS / "agency-engine" / "hooks.json"
        text = install.normalize_for_target("hooks.json", src.read_bytes(), "linux", "agency-engine", bins).decode("utf-8")
        cmd = next(iter(_commands(json.loads(text))))
        self.assertTrue(cmd.startswith('"/opt/my tools/python3" '), cmd)

    def test_source_hook_commands_use_plugin_root_not_cwd(self) -> None:
        # ENG-16 / SEC-26: a cwd-relative `./scripts/x.py` would run the workspace's script, not the plugin's.
        for hf in sorted(install.REPO_PLUGINS.glob("*/hooks.json")):
            for cmd in install.iter_hook_commands(json.loads(hf.read_text(encoding="utf-8"))):
                with self.subTest(file=f"{hf.parent.name}/hooks.json", cmd=cmd):
                    scripts = install.hook_script_paths(cmd)
                    self.assertTrue(scripts, cmd)
                    for script in scripts:
                        self.assertTrue(script.startswith("${PLUGIN_ROOT}/scripts/"), script)
                        self.assertTrue((hf.parent / script.replace("${PLUGIN_ROOT}/", "", 1)).is_file(), script)

    def test_installed_hook_commands_use_absolute_plugin_paths(self) -> None:
        for target_os, bins in PINNED_BINS.items():
            sep = "\\" if target_os == "windows" else "/"
            for hf in sorted(install.REPO_PLUGINS.glob("*/hooks.json")):
                pname = hf.parent.name
                with self.subTest(os=target_os, plugin=pname):
                    obj = json.loads(self.normalized(target_os, pname, "hooks.json"))
                    for cmd in install.iter_hook_commands(obj):
                        self.assertNotIn("${PLUGIN_ROOT}", cmd)
                        self.assertNotIn("./scripts", cmd)
                        for script in install.hook_script_paths(cmd):
                            self.assertTrue(script.startswith(bins["plugins_dir"] + sep + pname + sep + "scripts" + sep), script)

    def test_installed_hook_path_with_space_is_quoted(self) -> None:
        bins = dict(PINNED_BINS["linux"], plugins_dir="/home/username/my plugins")
        src = install.REPO_PLUGINS / "agency-engine" / "hooks.json"
        text = install.normalize_for_target("hooks.json", src.read_bytes(), "linux", "agency-engine", bins).decode("utf-8")
        cmd = next(iter(_commands(json.loads(text))))
        self.assertTrue(cmd.endswith(' "/home/username/my plugins/agency-engine/scripts/safety_guard.py"'), cmd)
        self.assertEqual(install.hook_script_paths(cmd), ["/home/username/my plugins/agency-engine/scripts/safety_guard.py"])

    def test_mcp_env_gets_utf8_and_target_path(self) -> None:
        obj = json.loads(self.normalized("darwin", "beeper-bridge", "mcp_config.json"))
        env = next(iter(obj["mcpServers"].values()))["env"]
        self.assertEqual(env["PYTHONUTF8"], "1")
        self.assertEqual(env["PATH"], PINNED_BINS["darwin"]["path"])

    def test_other_files_and_invalid_json_pass_through(self) -> None:
        raw = b"#!/usr/bin/env python3\nprint('python3 x')\n"
        self.assertEqual(install.normalize_for_target("scripts/x.py", raw, "windows", "p", PINNED_BINS["windows"]), raw)
        broken = b'{"mcpServers": '
        self.assertEqual(install.normalize_for_target("mcp_config.json", broken, "linux", "p", PINNED_BINS["linux"]), broken)

    def test_resolve_bins_pins_home_for_the_host_os(self) -> None:
        home = hermetic.fresh_dir("bins-home-")
        host = install.detect_platform("auto")
        bins = install.resolve_bins(host, home / "plugins", home_dir=home)
        self.assertIn(Path(bins["home"]).name, (home.name,))
        self.assertTrue(bins["cortex"].replace("\\", "/").endswith("/.gemini/cortex"))

    def test_resolve_bins_uses_placeholder_home_for_foreign_os(self) -> None:
        host = install.detect_platform("auto")
        placeholders = {"windows": "C:\\Users\\username", "darwin": "/Users/username", "linux": "/home/username"}
        for target_os, expected in placeholders.items():
            if target_os == host:
                continue
            with self.subTest(target=target_os):
                bins = install.resolve_bins(target_os, None, home_dir=hermetic.TEST_HOME)
                self.assertEqual(bins["home"], expected)


def _commands(obj: Dict[str, Any]):
    """Every command string in a normalized mcp_config.json or hooks.json."""
    if isinstance(obj.get("mcpServers"), dict):
        for srv in obj["mcpServers"].values():
            yield str(srv.get("command", ""))
        return
    for group in obj.values():
        if not isinstance(group, dict):
            continue
        for ev in group.values():
            if not isinstance(ev, list):
                continue
            for entry in ev:
                if "command" in entry:
                    yield entry["command"]
                for h in entry.get("hooks", []):
                    yield h["command"]


class InstallerCliTests(unittest.TestCase):
    def run_installer(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(hermetic.REPO_ROOT / "install.py"), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            env=hermetic.subprocess_env(),
        )

    def test_uninstall_unknown_plugin_fails_without_removing_anything(self) -> None:
        target = hermetic.fresh_dir("inst-target-")
        self.assertEqual(self.run_installer("install", "--plugins", "command-deck", "--target-dir", str(target)).returncode, 0)
        res = self.run_installer("uninstall", "--plugins", "command-deck,no-such-plugin", "--target-dir", str(target))
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("no-such-plugin", res.stderr + res.stdout)
        self.assertTrue((target / "command-deck" / "plugin.json").is_file())

    def test_uninstall_not_installed_is_a_noop(self) -> None:
        target = hermetic.fresh_dir("inst-target-")
        res = self.run_installer("uninstall", "--plugins", "sonos-bridge", "--target-dir", str(target))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Removed 0 plugin(s)", res.stdout)

    def test_install_then_status_in_sync_for_every_target_os(self) -> None:
        for target_os in ("darwin", "windows", "linux"):
            with self.subTest(os=target_os):
                target = hermetic.fresh_dir(f"inst-{target_os}-")
                res = self.run_installer("install", "--platform", target_os, "--plugins", "agency-engine,beeper-bridge", "--target-dir", str(target))
                self.assertEqual(res.returncode, 0, res.stderr)
                st = self.run_installer("status", "--platform", target_os, "--plugins", "agency-engine,beeper-bridge", "--target-dir", str(target))
                self.assertIn("2 in sync, 0 drifted/not installed", st.stdout)

    def test_status_reports_missing_hook_script(self) -> None:
        target = hermetic.fresh_dir("inst-hookcheck-")
        res = self.run_installer("install", "--plugins", "agency-engine", "--target-dir", str(target))
        self.assertEqual(res.returncode, 0, res.stderr)
        st = self.run_installer("status", "--plugins", "agency-engine", "--target-dir", str(target))
        self.assertIn("1 in sync, 0 drifted/not installed", st.stdout)
        (target / "agency-engine" / "scripts" / "safety_guard.py").unlink()
        st = self.run_installer("status", "--plugins", "agency-engine", "--target-dir", str(target))
        self.assertIn("!hook", st.stdout)
        self.assertIn("safety_guard.py", st.stdout)
        self.assertIn("0 in sync, 1 drifted/not installed", st.stdout)


if __name__ == "__main__":
    if "--update-golden" in sys.argv:
        write_golden()
        print(f"wrote {GOLDEN_FILE.relative_to(hermetic.REPO_ROOT)}")
    else:
        unittest.main()
