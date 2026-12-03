#!/usr/bin/env python3
"""
Cross-platform installer for Antigravity Plugins (macOS, Windows, Linux).

Commands:
  python3 install.py list
  python3 install.py status    [--platform auto|darwin|windows|linux] [--plugins a,b,...]
  python3 install.py install   [--platform auto|darwin|windows|linux] [--plugins a,b,...]
                               [--target-dir PATH] [--dry-run] [--no-enable]
  python3 install.py uninstall --plugins a,b,... [--target-dir PATH] [--dry-run]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
REPO_PLUGINS = REPO_ROOT / "plugins"
DEFAULT_LOCAL_PLUGINS = Path.home() / ".gemini" / "config" / "plugins"
DEFAULT_GEMINI_CONFIG = Path.home() / ".gemini" / "config" / "config.json"

PORTABLE_PLUGINS = [
    "agency-engine",
    "beeper-bridge",
    "colab-cloud-hub",
    "command-deck",
    "cortex-memory",
    "fastmail-bridge",
    "grokbot-bridge",
    "life-os",
    "peer-mesh",
    "pixel-bridge",
    "privacy-counsel",
    "sonos-bridge",
    "tailscale-admin",
]

MACOS_ONLY_PLUGINS = [
    "macos-bridge",
    "macos-control",
]

WINDOWS_ONLY_PLUGINS = [
    "windows-bridge",
    "windows-control",
]

ALL_PLUGINS = sorted(PORTABLE_PLUGINS + MACOS_ONLY_PLUGINS + WINDOWS_ONLY_PLUGINS)

SKIP_DIRS = {".venv", "venv", "node_modules", "__pycache__", ".git", ".pytest_cache"}
SKIP_EXTS = {".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".log", ".bak", ".tmp"}


def detect_platform(arg: str) -> str:
    if arg != "auto":
        return arg
    sys_name = platform.system().lower()
    if sys_name.startswith("darwin"):
        return "darwin"
    if sys_name.startswith("win"):
        return "windows"
    return "linux"


def _dedupe_paths(entries: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for entry in entries:
        if not entry:
            continue
        key = entry.lower() if "\\" in entry else entry
        if key not in seen:
            seen.add(key)
            out.append(entry)
    return out


def _is_windows_store_stub(path_str: str | None) -> bool:
    if not path_str:
        return False
    return "microsoft\\windowsapps" in path_str.replace("/", "\\").lower()


def _which_real(candidates: list[str], target_os: str, host_os: str) -> str | None:
    if target_os != host_os:
        return None
    for cand in candidates:
        found = shutil.which(cand)
        if found and not (target_os == "windows" and _is_windows_store_stub(found)):
            return found
    return None


def _parent_dir(bin_path: str) -> str:
    if not bin_path or ("/" not in bin_path and "\\" not in bin_path):
        return ""
    return str(Path(bin_path).parent)


def resolve_bins(
    target_os: str,
    target_plugins_dir: Path | None = None,
    home_dir: Path | None = None,
) -> dict[str, str]:
    host_os = detect_platform("auto")
    home = (home_dir.expanduser().resolve() if home_dir is not None else Path.home())
    default_plugins = home / ".gemini" / "config" / "plugins"
    plugins_dir = str(target_plugins_dir or default_plugins)
    cortex = str(home / ".gemini" / "cortex")

    if target_os == "windows":
        win_home = str(home) if host_os == "windows" else r"C:\Users\username"
        sys_py = sys.executable if (host_os == "windows" and ".venv" not in sys.executable.lower() and not _is_windows_store_stub(sys.executable)) else None
        py = sys_py or _which_real(["python", "python3"], target_os, host_os) or "python.exe"
        node = _which_real(["node"], target_os, host_os) or r"C:\Program Files\nodejs\node.exe"
        npx = _which_real(["npx.cmd", "npx"], target_os, host_os) or r"C:\Program Files\nodejs\npx.cmd"
        env_path = ";".join(
            _dedupe_paths(
                [
                    _parent_dir(py),
                    _parent_dir(node),
                    _parent_dir(npx),
                    rf"{win_home}\.local\bin",
                    rf"{win_home}\AppData\Local\Microsoft\WinGet\Links",
                    rf"{win_home}\AppData\Roaming\npm",
                    rf"{win_home}\AppData\Local\agy\bin",
                    rf"{win_home}\AppData\Local\Android\Sdk\platform-tools",
                    r"C:\Program Files\nodejs",
                    r"C:\Program Files\Tailscale",
                    r"C:\Program Files\1Password CLI",
                    r"C:\Program Files\Git\cmd",
                    r"C:\Windows\System32\WindowsPowerShell\v1.0",
                    r"C:\Windows\System32",
                    r"C:\Windows\System32\OpenSSH",
                ]
            )
        )
        return {
            "home": win_home,
            "py": py,
            "node": node,
            "npx": npx,
            "cortex": rf"{win_home}\.gemini\cortex",
            "plugins_dir": plugins_dir if host_os == "windows" else rf"{win_home}\.gemini\config\plugins",
            "path": env_path,
        }

    if target_os == "darwin":
        py = (
            "/opt/homebrew/bin/python3"
            if (host_os == "darwin" and Path("/opt/homebrew/bin/python3").exists())
            else (_which_real(["python3"], target_os, host_os) or "/usr/bin/python3")
        )
        node = (
            "/opt/homebrew/bin/node"
            if (host_os == "darwin" and Path("/opt/homebrew/bin/node").exists())
            else (_which_real(["node"], target_os, host_os) or "node")
        )
        npx = (
            "/opt/homebrew/bin/npx"
            if (host_os == "darwin" and Path("/opt/homebrew/bin/npx").exists())
            else (_which_real(["npx"], target_os, host_os) or "npx")
        )
        home_posix = home.as_posix() if host_os == "darwin" else "/Users/username"
        env_path = ":".join(
            _dedupe_paths(
                [
                    _parent_dir(py),
                    _parent_dir(node),
                    _parent_dir(npx),
                    "/opt/homebrew/bin",
                    "/opt/homebrew/sbin",
                    f"{home_posix}/.local/bin",
                    "/usr/local/bin",
                    "/usr/bin",
                    "/bin",
                    "/usr/sbin",
                    "/sbin",
                ]
            )
        )
        return {
            "home": home_posix,
            "py": py,
            "node": node,
            "npx": npx,
            "cortex": f"{home_posix}/.gemini/cortex",
            "plugins_dir": plugins_dir if host_os == "darwin" else f"{home_posix}/.gemini/config/plugins",
            "path": env_path,
        }

    # Linux
    py = _which_real(["python3"], target_os, host_os) or "/usr/bin/python3"
    node = _which_real(["node"], target_os, host_os) or "/usr/bin/node"
    npx = _which_real(["npx"], target_os, host_os) or "/usr/bin/npx"
    home_posix = home.as_posix() if host_os == "linux" else "/home/username"
    env_path = ":".join(
        _dedupe_paths(
            [
                _parent_dir(py),
                _parent_dir(node),
                _parent_dir(npx),
                f"{home_posix}/.local/bin",
                f"{home_posix}/Android/Sdk/platform-tools",
                "/usr/local/bin",
                "/usr/bin",
                "/bin",
                "/usr/sbin",
                "/sbin",
            ]
        )
    )
    return {
        "home": home_posix,
        "py": py,
        "node": node,
        "npx": npx,
        "cortex": f"{home_posix}/.gemini/cortex",
        "plugins_dir": plugins_dir if host_os == "linux" else f"{home_posix}/.gemini/config/plugins",
        "path": env_path,
    }


def iter_plugin_files(plugin_dir: Path):
    for root, dirs, files in os.walk(plugin_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for fn in sorted(files):
            if fn == ".DS_Store" or any(fn.endswith(ext) for ext in SKIP_EXTS):
                continue
            fp = Path(root) / fn
            yield fp, fp.relative_to(plugin_dir).as_posix()


_WIN_PY_CMD_RE = re.compile(
    r'^"?(?:[A-Za-z]:\\[^"]*\\)?python(?:3(?:\.\d+)?)?(?:\.exe)?"?(?:\s+-X\s+utf8)?\s+(.*)$',
    re.IGNORECASE,
)

# `${PLUGIN_ROOT}` plus the rest of an unquoted path token, e.g. `${PLUGIN_ROOT}/scripts/safety_guard.py`.
_PLUGIN_ROOT_PATH_RE = re.compile(r"\$\{PLUGIN_ROOT\}([^\s\"']*)")


def hook_script_paths(command: str) -> list[str]:
    """Script paths (.py/.mjs/.js/.ps1/.sh) named in a hook command, quoted or bare, in order."""
    out: list[str] = []
    for m in re.finditer(r'"([^"]+)"|(\S+)', command):
        tok = m.group(1) or m.group(2)
        if tok.lower().endswith((".py", ".pyw", ".mjs", ".js", ".ps1", ".sh")):
            out.append(tok)
    return out


def normalize_for_target(
    rel_path: str, raw: bytes, target_os: str, plugin_name: str, bins: dict[str, str]
) -> bytes:
    if rel_path not in ("mcp_config.json", "hooks.json"):
        return raw
    try:
        raw_text = raw.decode("utf-8")
        obj = json.loads(raw_text)
    except Exception:
        return raw

    is_win = target_os == "windows"
    is_posix = not is_win

    def expand_home(s: str) -> str:
        if "${HOME}" not in s:
            return s
        replaced = s.replace("${HOME}", bins["home"])
        return replaced.replace("/", "\\") if is_win else replaced

    def norm_str(s: str) -> str:
        s = expand_home(s)
        low = s.lower()
        if is_win and low.endswith(r"\.venv\scripts\python.exe"):
            return rf'{bins["plugins_dir"]}\{plugin_name}\.venv\Scripts\python.exe'
        if s in ("/usr/bin/python3", "/opt/homebrew/bin/python3", "python3", "python") or (
            low.endswith(r"\python.exe") and ".venv\\" not in low and ".venv/" not in low
        ):
            return bins["py"]
        if s in ("/opt/homebrew/bin/node", "/usr/local/bin/node", "/usr/bin/node", "node") or low.endswith(r"\node.exe"):
            return bins["node"]
        if s in ("/opt/homebrew/bin/npx", "/usr/local/bin/npx", "/usr/bin/npx", "npx") or low.endswith(r"\npx.cmd"):
            return bins["npx"]
        if s.endswith("/.gemini/cortex") or low.endswith(r"\.gemini\cortex"):
            return bins["cortex"]
        posix_py = f'"{bins["py"]}"' if " " in bins["py"] else bins["py"]
        m_py = _WIN_PY_CMD_RE.match(s)
        if m_py:
            rest = m_py.group(1)
            return f'"{bins["py"]}" -X utf8 {rest}' if is_win else f'{posix_py} {rest}'
        for prefix in ("/usr/bin/python3 ", "/opt/homebrew/bin/python3 ", "python3 ", "python "):
            if prefix in s:
                rep = f'"{bins["py"]}" -X utf8 ' if is_win else f'{posix_py} '
                return s.replace(prefix, rep)
        return s

    if rel_path == "mcp_config.json" and isinstance(obj.get("mcpServers"), dict):
        for srv in obj["mcpServers"].values():
            if not isinstance(srv, dict):
                continue
            cmd = str(srv.get("command", ""))
            args = [str(a) for a in (srv.get("args") or [])]

            if is_win and cmd == "/bin/sh" and any(".venv/bin/python" in a for a in args):
                script_name = "keep_mcp.py"
                for a in args:
                    if "/scripts/" in a:
                        script_name = a.split("/scripts/", 1)[1].split('"')[0].split("'")[0].strip()
                srv["command"] = rf'{bins["plugins_dir"]}\{plugin_name}\.venv\Scripts\python.exe'
                srv["args"] = [rf"${{PLUGIN_ROOT}}\scripts\{script_name}"]
            elif is_posix and cmd.lower().endswith(r"\.venv\scripts\python.exe"):
                script_name = "keep_mcp.py"
                for a in args:
                    if "scripts" in a:
                        script_name = Path(a.replace("\\", "/")).name
                srv["command"] = "/bin/sh"
                srv["args"] = ["-c", f'exec "$1/.venv/bin/python" "$1/scripts/{script_name}"', "--", "${PLUGIN_ROOT}"]
            else:
                if "command" in srv:
                    srv["command"] = norm_str(cmd)
                if "args" in srv:
                    srv["args"] = [norm_str(a) for a in args]

            srv.setdefault("env", {})
            for ek, ev in list(srv["env"].items()):
                if isinstance(ev, str):
                    srv["env"][ek] = expand_home(ev)
            srv["env"]["PYTHONUTF8"] = "1"
            if "PATH" in srv["env"]:
                srv["env"]["PATH"] = bins["path"]

    elif rel_path == "hooks.json":
        # Hooks may be started from the workspace directory, so the installed command must not depend on the
        # cwd: pin ${PLUGIN_ROOT} to this plugin's absolute install directory (quoted when it has spaces).
        sep = "\\" if is_win else "/"
        plugin_root = bins["plugins_dir"].rstrip("/\\") + sep + plugin_name

        def pin_plugin_root(cmd: str) -> str:
            def repl(m: re.Match) -> str:
                path = plugin_root + m.group(1).replace("/", sep)
                return f'"{path}"' if " " in path else path

            return _PLUGIN_ROOT_PATH_RE.sub(repl, cmd)

        for hook_group in obj.values():
            if not isinstance(hook_group, dict):
                continue
            for ev_list in hook_group.values():
                if not isinstance(ev_list, list):
                    continue
                for entry in ev_list:
                    if not isinstance(entry, dict):
                        continue
                    if "command" in entry:
                        entry["command"] = pin_plugin_root(norm_str(str(entry["command"])))
                    for h in entry.get("hooks", []):
                        if isinstance(h, dict) and "command" in h:
                            h["command"] = pin_plugin_root(norm_str(str(h["command"])))

    return (json.dumps(obj, indent=2) + "\n").encode("utf-8")


def select_plugins(target_os: str, explicit: str | None) -> list[str]:
    if explicit:
        requested = [p.strip() for p in explicit.split(",") if p.strip()]
        unknown = [p for p in requested if p not in ALL_PLUGINS]
        if unknown:
            raise SystemExit(f"Unknown plugin(s): {', '.join(unknown)}. Run `python3 install.py list`.")
        return requested
    if target_os == "all":
        return list(ALL_PLUGINS)
    if target_os == "darwin":
        return sorted(PORTABLE_PLUGINS + MACOS_ONLY_PLUGINS)
    if target_os == "windows":
        return sorted(PORTABLE_PLUGINS + WINDOWS_ONLY_PLUGINS)
    return list(PORTABLE_PLUGINS)


def cmd_list(_args) -> int:
    print(f"Antigravity Plugins ({len(ALL_PLUGINS)} total):\n")
    for label, group in [
        ("Portable (macOS / Windows / Linux)", PORTABLE_PLUGINS),
        ("macOS Native", MACOS_ONLY_PLUGINS),
        ("Windows 11 Native", WINDOWS_ONLY_PLUGINS),
    ]:
        print(f"  {label} ({len(group)}):")
        for pname in group:
            pjson = REPO_PLUGINS / pname / "plugin.json"
            desc = ""
            if pjson.is_file():
                try:
                    data = json.loads(pjson.read_text(encoding="utf-8"))
                    desc = str(data.get("description", ""))
                    if len(desc) > 84:
                        desc = desc[:81] + "..."
                except Exception:
                    pass
            print(f"    - {pname:22s}  {desc}")
        print()
    return 0


def cmd_install(args) -> int:
    target_os = detect_platform(args.platform)
    target_dir = Path(args.target_dir).expanduser().resolve() if args.target_dir else DEFAULT_LOCAL_PLUGINS
    bins = resolve_bins(target_os, target_dir)
    plugins = select_plugins(target_os, args.plugins)

    gcfg: dict = {}
    enable_plugins = not args.no_enable and not args.target_dir
    if enable_plugins and DEFAULT_GEMINI_CONFIG.exists():
        gcfg = json.loads(DEFAULT_GEMINI_CONFIG.read_text(encoding="utf-8"))
    gcfg.setdefault("plugins", {})

    installed = 0
    for pname in plugins:
        src = REPO_PLUGINS / pname
        if not src.is_dir():
            print(f"SKIP {pname} (not in repo)")
            continue
        dst = target_dir / pname
        count = 0
        for fp, rel in iter_plugin_files(src):
            raw = normalize_for_target(rel, fp.read_bytes(), target_os, pname, bins)
            if not args.dry_run:
                out_fp = dst / Path(*rel.split("/"))
                out_fp.parent.mkdir(parents=True, exist_ok=True)
                out_fp.write_bytes(raw)
                if os.name != "nt" and (os.access(fp, os.X_OK) or rel.endswith(".sh")):
                    os.chmod(out_fp, 0o755)
            count += 1
        if enable_plugins:
            gcfg["plugins"][pname] = {"enabled": True}
        prefix = "[DRY-RUN] INSTALL" if args.dry_run else "INSTALL"
        print(f"{prefix} {pname:24s} -> {count:3d} files ({target_os}) -> {dst}")
        installed += 1

    if enable_plugins and not args.dry_run:
        DEFAULT_GEMINI_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        tmp = DEFAULT_GEMINI_CONFIG.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(gcfg, indent=2) + "\n", encoding="utf-8")
        tmp.replace(DEFAULT_GEMINI_CONFIG)

    mode = "Dry-run complete:" if args.dry_run else "Installed"
    print(f"{mode} {installed} plugin(s) for {target_os}.")
    return 0


def cmd_uninstall(args) -> int:
    target_dir = Path(args.target_dir).expanduser().resolve() if args.target_dir else DEFAULT_LOCAL_PLUGINS
    plugins = select_plugins("all", args.plugins)
    removed = 0
    for pname in plugins:
        dst = target_dir / pname
        if not dst.exists():
            print(f"SKIP {pname} (not installed at {dst})")
            continue
        prefix = "[DRY-RUN] REMOVE" if args.dry_run else "REMOVE"
        print(f"{prefix} {pname:24s} ({dst})")
        if not args.dry_run:
            shutil.rmtree(dst)
        removed += 1
    if not args.target_dir and not args.dry_run and DEFAULT_GEMINI_CONFIG.exists():
        gcfg = json.loads(DEFAULT_GEMINI_CONFIG.read_text(encoding="utf-8"))
        for pname in plugins:
            gcfg.get("plugins", {}).pop(pname, None)
        tmp = DEFAULT_GEMINI_CONFIG.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(gcfg, indent=2) + "\n", encoding="utf-8")
        tmp.replace(DEFAULT_GEMINI_CONFIG)
    print(f"Removed {removed} plugin(s).")
    return 0


def iter_hook_commands(hooks_obj: dict):
    """Every command string in a hooks.json object (flat SessionStart entries and wrapped PreToolUse entries)."""
    for group in hooks_obj.values():
        if not isinstance(group, dict):
            continue
        for ev_list in group.values():
            if not isinstance(ev_list, list):
                continue
            for entry in ev_list:
                if not isinstance(entry, dict):
                    continue
                if "command" in entry:
                    yield str(entry["command"])
                for h in entry.get("hooks", []):
                    if isinstance(h, dict) and "command" in h:
                        yield str(h["command"])


def missing_hook_scripts(installed_plugin_dir: Path) -> list[str]:
    """Hook script paths in an installed hooks.json that are relative or do not exist on disk."""
    hf = installed_plugin_dir / "hooks.json"
    if not hf.is_file():
        return []
    try:
        obj = json.loads(hf.read_text(encoding="utf-8"))
    except Exception:
        return ["hooks.json (unparseable)"]
    missing = []
    for cmd in iter_hook_commands(obj):
        for script in hook_script_paths(cmd):
            p = Path(script)
            if not p.is_absolute() or not p.is_file():
                missing.append(script)
    return missing


def cmd_status(args) -> int:
    target_os = detect_platform(args.platform)
    target_dir = Path(args.target_dir).expanduser().resolve() if args.target_dir else DEFAULT_LOCAL_PLUGINS
    bins = resolve_bins(target_os, target_dir)
    plugins = select_plugins(target_os, args.plugins)
    print(f"Platform: {target_os} | Target: {target_dir} | Plugins: {len(plugins)}")
    in_sync = 0
    drifted = 0
    for pname in plugins:
        src = REPO_PLUGINS / pname
        dst = target_dir / pname
        if not dst.is_dir():
            print(f"  {pname:24s} NOT_INSTALLED")
            drifted += 1
            continue
        diffs = []
        for fp, rel in iter_plugin_files(src):
            expected = normalize_for_target(rel, fp.read_bytes(), target_os, pname, bins)
            local_fp = dst / Path(*rel.split("/"))
            if not local_fp.exists():
                diffs.append(f"+{rel}")
            elif hashlib.sha256(expected).hexdigest() != hashlib.sha256(local_fp.read_bytes()).hexdigest():
                diffs.append(f"~{rel}")
        if target_os == detect_platform("auto"):
            diffs.extend(f"!hook {p}" for p in missing_hook_scripts(dst))
        if diffs:
            print(f"  {pname:24s} DRIFT ({len(diffs)}): {', '.join(diffs[:5])}")
            drifted += 1
        else:
            print(f"  {pname:24s} IN_SYNC")
            in_sync += 1
    print(f"Summary: {in_sync} in sync, {drifted} drifted/not installed")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(
        description="Install and manage Antigravity plugins across macOS, Windows, and Linux."
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    s_list = sub.add_parser("list", help="List available plugins and descriptions.")
    s_list.set_defaults(func=cmd_list)

    s_ins = sub.add_parser("install", help="Install plugins into ~/.gemini/config/plugins.")
    s_ins.add_argument("--platform", default="auto", choices=["auto", "darwin", "windows", "linux"])
    s_ins.add_argument("--plugins", default=None, help="Comma-separated plugin names (default: all for platform).")
    s_ins.add_argument("--target-dir", default=None, help="Custom installation directory (disables config.json edits).")
    s_ins.add_argument("--dry-run", action="store_true", help="Preview installation without writing files.")
    s_ins.add_argument("--no-enable", action="store_true", help="Do not modify ~/.gemini/config/config.json.")
    s_ins.set_defaults(func=cmd_install)

    s_un = sub.add_parser("uninstall", help="Remove installed plugins.")
    s_un.add_argument("--plugins", required=True, help="Comma-separated plugin names to remove.")
    s_un.add_argument("--target-dir", default=None, help="Custom installation directory.")
    s_un.add_argument("--dry-run", action="store_true", help="Preview removal without deleting files.")
    s_un.set_defaults(func=cmd_uninstall)

    s_st = sub.add_parser("status", help="Compare repo plugins against installed plugins.")
    s_st.add_argument("--platform", default="auto", choices=["auto", "darwin", "windows", "linux"])
    s_st.add_argument("--plugins", default=None, help="Comma-separated plugin names.")
    s_st.add_argument("--target-dir", default=None, help="Custom installation directory.")
    s_st.set_defaults(func=cmd_status)

    ns = p.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    raise SystemExit(main())
