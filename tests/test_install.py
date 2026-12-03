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


class OptInPluginTests(unittest.TestCase):
    """SEC-7: a default install does not enable the high-privilege plugins."""

    def test_opt_in_plugins_are_in_the_catalog(self) -> None:
        self.assertTrue(set(install.OPT_IN_PLUGINS) <= set(install.ALL_PLUGINS))
        for name in ("peer-mesh", "grokbot-bridge", "pixel-bridge", "life-os"):
            self.assertIn(name, install.OPT_IN_PLUGINS)

    def test_default_selection_leaves_opt_in_plugins_disabled(self) -> None:
        for name in install.OPT_IN_PLUGINS:
            self.assertEqual(install.config_entry(name, None, explicit=False), {"enabled": False})
        self.assertEqual(install.config_entry("command-deck", None, explicit=False), {"enabled": True})

    def test_explicit_selection_enables_opt_in_plugins(self) -> None:
        self.assertEqual(install.config_entry("peer-mesh", None, explicit=True), {"enabled": True})
        self.assertEqual(install.config_entry("peer-mesh", {"enabled": False}, explicit=True), {"enabled": True})

    def test_existing_choice_is_kept_on_default_reinstall(self) -> None:
        self.assertEqual(install.config_entry("peer-mesh", {"enabled": True}, explicit=False), {"enabled": True})
        self.assertEqual(install.config_entry("life-os", {"enabled": False}, explicit=False), {"enabled": False})
        self.assertEqual(
            install.config_entry("command-deck", {"enabled": False, "x": 1}, explicit=False), {"enabled": True, "x": 1}
        )


class PinnedLaunchTests(unittest.TestCase):
    """SEC-7 / PERF-10 / ENG-19: no shipped MCP server launches a floating npm or PyPI version."""

    def test_no_shipped_mcp_server_uses_a_floating_package_version(self) -> None:
        for cfg in sorted((hermetic.REPO_ROOT / "plugins").glob("*/mcp_config*.json")):
            obj = json.loads(cfg.read_text(encoding="utf-8"))
            for name, srv in (obj.get("mcpServers") or {}).items():
                if Path(str(srv.get("command", ""))).stem.lower() not in ("npx", "uvx", "pnpx", "bunx"):
                    continue
                with self.subTest(config=cfg.parent.name + "/" + cfg.name, server=name):
                    specs = [a for a in srv.get("args", []) if not str(a).startswith("-") and "@" in str(a).lstrip("@")]
                    self.assertTrue(specs, "package spec needs an exact @version")
                    for spec in specs:
                        version = str(spec).lstrip("@").split("@", 1)[1]
                        self.assertRegex(version, r"^\d+\.\d+\.\d+$", f"{spec}: pin an exact version")

    def test_mobile_mcp_is_not_launched_by_the_default_config(self) -> None:
        obj = json.loads((hermetic.REPO_ROOT / "plugins" / "pixel-bridge" / "mcp_config.json").read_text(encoding="utf-8"))
        self.assertNotIn("mobile_mcp", obj["mcpServers"])

    def test_mobile_mcp_example_matches_the_tracked_pin(self) -> None:
        example = hermetic.REPO_ROOT / "plugins" / "pixel-bridge" / "mcp_config.mobile-mcp.example.json"
        args = json.loads(example.read_text(encoding="utf-8"))["mcpServers"]["mobile_mcp"]["args"]
        pkg = json.loads((hermetic.REPO_ROOT / "package.json").read_text(encoding="utf-8"))
        pinned = pkg["devDependencies"]["@mobilenext/mobile-mcp"]
        self.assertIn("@mobilenext/mobile-mcp@" + pinned, args)


class InstallManifestTests(unittest.TestCase):
    """ENG-2 / SEC-28 / COR-7: manifest, pruning of files dropped upstream, retired plugins."""

    run_installer = InstallerCliTests.run_installer

    def install(self, target: Path, *extra: str) -> subprocess.CompletedProcess:
        res = self.run_installer("install", "--plugins", "command-deck", "--target-dir", str(target), *extra)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res

    def status(self, target: Path, *extra: str) -> str:
        return self.run_installer("status", "--target-dir", str(target), *extra).stdout

    def test_install_writes_manifest_with_file_hashes(self) -> None:
        target = hermetic.fresh_dir("inst-manifest-")
        self.install(target)
        manifest = install.read_manifest(target / "command-deck")
        self.assertIsNotNone(manifest)
        shipped = {rel for _, rel in install.iter_plugin_files(install.REPO_PLUGINS / "command-deck")}
        self.assertEqual(set(manifest["files"]), shipped)
        self.assertNotIn(install.MANIFEST_NAME, manifest["files"])
        self.assertEqual(manifest["plugin"], "command-deck")
        for rel, digest in manifest["files"].items():
            self.assertEqual(digest, install._sha256((target / "command-deck" / rel).read_bytes()), rel)

    def test_reinstall_prunes_file_dropped_from_repo_and_status_flags_it_first(self) -> None:
        target = hermetic.fresh_dir("inst-prune-")
        self.install(target)
        pdir = target / "command-deck"
        # Simulate a script an earlier version shipped (and recorded) that the repo has since removed.
        (pdir / "scripts" / "retired_hook.py").write_text("print('old')\n", encoding="utf-8")
        mf = pdir / install.MANIFEST_NAME
        data = json.loads(mf.read_text(encoding="utf-8"))
        data["files"]["scripts/retired_hook.py"] = "0" * 64
        mf.write_text(json.dumps(data), encoding="utf-8")

        st = self.status(target, "--plugins", "command-deck")
        self.assertIn("-scripts/retired_hook.py", st)
        self.assertIn("0 in sync, 1 drifted/not installed", st)

        dry = self.install(target, "--dry-run")
        self.assertIn("WOULD PRUNE scripts/retired_hook.py", dry.stdout)
        self.assertTrue((pdir / "scripts" / "retired_hook.py").exists())

        res = self.install(target)
        self.assertIn("PRUNED scripts/retired_hook.py", res.stdout)
        self.assertFalse((pdir / "scripts" / "retired_hook.py").exists())
        self.assertIn("1 in sync, 0 drifted/not installed", self.status(target, "--plugins", "command-deck"))

    def test_files_added_after_install_are_user_files_not_drift(self) -> None:
        target = hermetic.fresh_dir("inst-userfile-")
        self.install(target)
        user_file = target / "command-deck" / "notes.md"
        user_file.write_text("mine\n", encoding="utf-8")
        self.assertIn("1 in sync, 0 drifted/not installed", self.status(target, "--plugins", "command-deck"))
        self.install(target, "--prune-extras")
        self.assertTrue(user_file.exists())

    def test_legacy_install_without_manifest_reports_extras_until_pruned(self) -> None:
        target = hermetic.fresh_dir("inst-legacy-")
        self.install(target)
        pdir = target / "command-deck"
        (pdir / install.MANIFEST_NAME).unlink()
        (pdir / "scripts" / "legacy_tool.py").write_text("print('v2')\n", encoding="utf-8")
        (pdir / "scripts" / "state.db").write_bytes(b"runtime")  # runtime state is never drift or pruned

        st = self.status(target, "--plugins", "command-deck")
        self.assertIn("-scripts/legacy_tool.py", st)
        self.assertNotIn("state.db", st)

        res = self.install(target)  # a plain reinstall keeps unknown files but keeps reporting them
        self.assertIn("KEPT 1 file(s)", res.stdout)
        self.assertTrue((pdir / "scripts" / "legacy_tool.py").exists())
        self.assertIn("-scripts/legacy_tool.py", self.status(target, "--plugins", "command-deck"))

        res = self.install(target, "--prune-extras")
        self.assertIn("PRUNED scripts/legacy_tool.py", res.stdout)
        self.assertFalse((pdir / "scripts" / "legacy_tool.py").exists())
        self.assertTrue((pdir / "scripts" / "state.db").exists())
        self.assertIn("1 in sync, 0 drifted/not installed", self.status(target, "--plugins", "command-deck"))

    def test_retired_plugin_is_flagged_and_can_be_uninstalled(self) -> None:
        target = hermetic.fresh_dir("inst-retired-")
        self.install(target)
        for name in install.RETIRED_PLUGINS:
            (target / name / "scripts").mkdir(parents=True)
            (target / name / "plugin.json").write_text("{}\n", encoding="utf-8")
        st = self.status(target)
        for name in install.RETIRED_PLUGINS:
            self.assertIn(f"{name}", st)
        self.assertIn(f"{len(install.RETIRED_PLUGINS)} orphaned", st)
        self.assertIn("NOTE: shortcut-coach", self.install(target).stdout)

        res = self.run_installer("uninstall", "--plugins", ",".join(install.RETIRED_PLUGINS), "--target-dir", str(target))
        self.assertEqual(res.returncode, 0, res.stderr)
        for name in install.RETIRED_PLUGINS:
            self.assertFalse((target / name).exists())
        self.assertNotIn("orphaned", self.status(target))

    def test_off_catalog_dir_with_manifest_is_an_orphan_and_removable(self) -> None:
        target = hermetic.fresh_dir("inst-orphan-")
        (target / "old-plugin").mkdir()
        (target / "old-plugin" / install.MANIFEST_NAME).write_text('{"files": {}}\n', encoding="utf-8")
        (target / "someone-elses-plugin").mkdir()
        st = self.status(target)
        self.assertIn("old-plugin", st)
        self.assertNotIn("someone-elses-plugin", st)
        res = self.run_installer("uninstall", "--plugins", "someone-elses-plugin", "--target-dir", str(target))
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue((target / "someone-elses-plugin").exists())
        res = self.run_installer("uninstall", "--plugins", "old-plugin", "--target-dir", str(target))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse((target / "old-plugin").exists())

    def test_manifest_paths_cannot_escape_the_plugin_dir(self) -> None:
        target = hermetic.fresh_dir("inst-escape-")
        self.install(target)
        outside = target / "outside.txt"
        outside.write_text("keep\n", encoding="utf-8")
        mf = target / "command-deck" / install.MANIFEST_NAME
        data = json.loads(mf.read_text(encoding="utf-8"))
        data["files"].update({"../outside.txt": "0" * 64, "/etc/hosts": "0" * 64, "a\\..\\..\\outside.txt": "0" * 64})
        mf.write_text(json.dumps(data), encoding="utf-8")
        self.install(target, "--prune-extras")
        self.assertTrue(outside.exists())

    def test_uninstall_rejects_path_like_names(self) -> None:
        target = hermetic.fresh_dir("inst-badname-")
        for bad in ("../x", "a/b", ".hidden", "A"):
            with self.subTest(name=bad):
                res = self.run_installer("uninstall", "--plugins", bad, "--target-dir", str(target))
                self.assertNotEqual(res.returncode, 0)


if __name__ == "__main__":
    if "--update-golden" in sys.argv:
        write_golden()
        print(f"wrote {GOLDEN_FILE.relative_to(hermetic.REPO_ROOT)}")
    else:
        unittest.main()
