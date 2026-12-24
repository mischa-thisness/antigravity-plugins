#!/usr/bin/env python3
"""
Cross-platform installer for Antigravity Plugins (macOS, Windows, Linux).

Commands:
  python3 install.py list
  python3 install.py status    [--platform auto|darwin|windows|linux] [--plugins a,b,...]
  python3 install.py install   [--platform auto|darwin|windows|linux] [--plugins a,b,...]
                               [--target-dir PATH] [--dry-run] [--no-enable] [--prune-extras]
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
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
REPO_PLUGINS = REPO_ROOT / "plugins"
DEFAULT_LOCAL_PLUGINS = Path.home() / ".gemini" / "config" / "plugins"
DEFAULT_GEMINI_CONFIG = Path.home() / ".gemini" / "config" / "config.json"

PORTABLE_PLUGINS = [
    "bitflux",
    "command-deck",
    "cortex",
    "council",
    "deep-research",
    "grokbot-bridge",
    "homelab",
    "life-os",
    "pixel-bridge",
    "sonos-bridge",
]

MACOS_ONLY_PLUGINS = [
    "macos-bridge",
]

WINDOWS_ONLY_PLUGINS = [
    "windows-bridge",
]

LINUX_ONLY_PLUGINS = [
    "omarchy-bridge",
]

ALL_PLUGINS = sorted(PORTABLE_PLUGINS + MACOS_ONLY_PLUGINS + WINDOWS_ONLY_PLUGINS + LINUX_ONLY_PLUGINS)

# Plugins an earlier release shipped and the catalog has since dropped. `uninstall` still accepts
# them and `status` flags them, so an existing install can be cleaned up with the normal tools.
RETIRED_PLUGINS = [
    "agency-engine",
    "beeper-bridge",
    "colab-cloud-hub",
    "cortex-memory",
    "fastmail-bridge",
    "homelab-hub",
    "macos-control",
    "peer-mesh",
    "privacy-counsel",
    "pulse-intelligence",
    "shortcut-coach",
    "tailscale-admin",
    "windows-control",
]

# Written into every installed plugin directory: repo commit, target OS and the sha256 of each file
# the installer wrote. A reinstall deletes files the previous manifest lists but the repo no longer
# ships, and `status` uses it to tell stale installer files from files the user added.
MANIFEST_NAME = ".agy-install.json"
MANIFEST_SCHEMA = 1

# Directory names `uninstall` may remove when they are not in the catalog (no separators, no dots first).
_SAFE_PLUGIN_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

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
                    r"C:\Program Files\OpenSSH",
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
            if fn in (".DS_Store", MANIFEST_NAME) or any(fn.endswith(ext) for ext in SKIP_EXTS):
                continue
            fp = Path(root) / fn
            yield fp, fp.relative_to(plugin_dir).as_posix()


_WIN_PY_CMD_RE = re.compile(
    r'^"?(?:[A-Za-z]:\\[^"]*\\)?python(?:3(?:\.\d+)?)?(?:\.exe)?"?(?:\s+-X\s+utf8)?\s+(.*)$',
    re.IGNORECASE,
)


_HOOK_SCRIPT_RE = re.compile(r"(?<=\s)(?:\./|\$\{PLUGIN_ROOT\}[\\/])(scripts[\\/][^\s\"']+)")


def _pin_hook_script(cmd: str, plugin_name: str, bins: dict, is_win: bool) -> str:
    """Point a hook command at the installed script by absolute path.

    The Antigravity hook docs do not say which directory a relative command is resolved against. From a
    workspace directory `./scripts/safety_guard.py` is missing, or is that workspace's own file.
    """
    sep = "\\" if is_win else "/"

    def repl(m: re.Match) -> str:
        path = sep.join([bins["plugins_dir"], plugin_name, *re.split(r"[\\/]", m.group(1))])
        return f'"{path}"' if " " in path else path

    return _HOOK_SCRIPT_RE.sub(repl, cmd)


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
                        entry["command"] = _pin_hook_script(norm_str(str(entry["command"])), plugin_name, bins, is_win)
                    for h in entry.get("hooks", []):
                        if isinstance(h, dict) and "command" in h:
                            h["command"] = _pin_hook_script(norm_str(str(h["command"])), plugin_name, bins, is_win)

    return (json.dumps(obj, indent=2) + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# Install manifest, pruning, drift and orphan detection (shared with mcp/antigravity_plugins_mcp.py)
# ---------------------------------------------------------------------------

_REPO_COMMIT: list[str] = []


def repo_commit() -> str:
    """HEAD commit of the checkout install.py runs from, or '' outside a git checkout."""
    if not _REPO_COMMIT:
        commit = ""
        try:
            r = subprocess.run(
                ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
                capture_output=True, text=True, timeout=10,
            )
            out = r.stdout.strip()
            if r.returncode == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out):
                commit = out
        except (OSError, subprocess.SubprocessError):
            pass
        _REPO_COMMIT.append(commit)
    return _REPO_COMMIT[0]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_child(base: Path, rel: str) -> Path | None:
    """`base/rel` for a manifest-style relative POSIX path, or None if it could leave `base`."""
    if not isinstance(rel, str) or not rel or rel.startswith(("/", "\\")) or "\\" in rel or ":" in rel:
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return base.joinpath(*parts)


def read_manifest(plugin_dir: Path) -> dict | None:
    """The install manifest of an installed plugin directory, or None if absent or malformed."""
    mf = plugin_dir / MANIFEST_NAME
    if not mf.is_file():
        return None
    try:
        data = json.loads(mf.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        return None
    data["files"] = {k: v for k, v in data["files"].items() if isinstance(k, str) and isinstance(v, str)}
    extras = data.get("legacy_untracked")
    data["legacy_untracked"] = [x for x in extras if isinstance(x, str)] if isinstance(extras, list) else []
    return data


def render_plugin(pname: str, target_os: str, bins: dict[str, str]) -> list[tuple[Path, str, bytes]]:
    """(source path, relative path, bytes to install) for every file the repo ships for `pname`."""
    src = REPO_PLUGINS / pname
    return [(fp, rel, normalize_for_target(rel, fp.read_bytes(), target_os, pname, bins)) for fp, rel in iter_plugin_files(src)]


def stale_files(dst: Path, shipped: set[str]) -> list[str]:
    """Installed files under `dst` the repo no longer ships and the installer is responsible for.

    With a manifest: files it lists (or recorded as untracked legacy files when it was first written) that still
    exist and are not shipped; files the user added later are left alone. Without one (installs made
    before manifests existed): every installed file that is not shipped, since there is no record of
    which files the installer wrote. Runtime state (.venv, *.db, *.log, ...) is never included.
    """
    if not dst.is_dir():
        return []
    manifest = read_manifest(dst)
    if manifest is None:
        candidates = {rel for _, rel in iter_plugin_files(dst)}
    else:
        candidates = set(manifest["files"]) | set(manifest["legacy_untracked"])
    # A user's own config next to a shipped `*.example.*` template is never an installer leftover.
    user_configs = {rel.replace(".example", "", 1) for rel in shipped if ".example" in rel}
    out = []
    for rel in sorted(candidates - shipped - user_configs):
        p = _safe_child(dst, rel)
        if p is not None and p.is_file() and not any(part in SKIP_DIRS for part in rel.split("/")):
            out.append(rel)
    return out


def _remove_empty_parents(start: Path, stop: Path) -> None:
    cur = start
    while cur != stop and stop in cur.parents:
        try:
            cur.rmdir()
        except OSError:
            return
        cur = cur.parent


def install_plugin(
    pname: str,
    dst: Path,
    target_os: str,
    bins: dict[str, str],
    dry_run: bool = False,
    prune_extras: bool = False,
) -> dict:
    """Install one plugin into `dst`, prune files a previous install left behind, write the manifest.

    Files listed in the previous manifest that the repo no longer ships are always deleted.
    `prune_extras` also deletes the files recorded as legacy_untracked when the first manifest was written
    (or, with no manifest yet, every installed file that is not shipped): the cleanup for installs
    made before manifests existed. Returns {"files", "written", "pruned", "kept_untracked"}.
    """
    rendered = render_plugin(pname, target_os, bins)
    shipped = {rel for _, rel, _ in rendered}
    previous = read_manifest(dst)
    stale = stale_files(dst, shipped)
    if previous is None:
        to_prune = stale if prune_extras else []
        untracked = [] if prune_extras else stale
    else:
        listed = set(previous["files"])
        to_prune = [rel for rel in stale if prune_extras or rel in listed]
        untracked = [rel for rel in stale if rel not in to_prune]

    written = 0
    if not dry_run:
        for rel in to_prune:
            p = _safe_child(dst, rel)
            if p is None:
                continue
            try:
                p.unlink()
            except FileNotFoundError:
                pass
            _remove_empty_parents(p.parent, dst)
        for fp, rel, raw in rendered:
            out_fp = dst / Path(*rel.split("/"))
            if not (out_fp.is_file() and out_fp.read_bytes() == raw):
                out_fp.parent.mkdir(parents=True, exist_ok=True)
                out_fp.write_bytes(raw)
                written += 1
            if os.name != "nt" and (os.access(fp, os.X_OK) or rel.endswith(".sh")) and not os.access(out_fp, os.X_OK):
                os.chmod(out_fp, 0o755)
        version = ""
        try:
            version = str(json.loads((REPO_PLUGINS / pname / "plugin.json").read_text(encoding="utf-8")).get("version", ""))
        except (OSError, ValueError):
            pass
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "plugin": pname,
            "version": version,
            "repo_commit": repo_commit(),
            "target_os": target_os,
            "files": {rel: _sha256(raw) for _, rel, raw in rendered},
            "legacy_untracked": sorted(untracked),
        }
        dst.mkdir(parents=True, exist_ok=True)
        tmp = dst / (MANIFEST_NAME + ".part")
        tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(dst / MANIFEST_NAME)
    return {"files": len(rendered), "written": written, "pruned": to_prune, "kept_untracked": sorted(untracked)}


_GENERATED_DIRS = {"__pycache__", ".venv", "venv", "node_modules", ".pytest_cache"}
_USER_FILE_RE = re.compile(r"(?:^|/)(?:config\.json|\.env|[^/]*\.(?:db|sqlite3?)(?:-wal|-shm)?)$", re.I)


def uninstall_plugin(dst: Path, dry_run: bool = False, purge: bool = False) -> list[str]:
    """Remove an installed plugin and return the files left in place because they are the user's.

    With a manifest, a file the installer wrote and nobody changed is deleted; anything added or edited
    stays. Without one there is no record of who wrote what, so only settings and databases stay.
    `purge` deletes the whole directory.
    """
    if dst.is_symlink():  # a developer's link to a checkout: remove the link, never what it points to
        if not dry_run:
            dst.unlink()
        return []
    manifest = None if purge else read_manifest(dst)
    kept: list[str] = []
    for fp in [] if purge else sorted(dst.rglob("*")):
        rel = fp.relative_to(dst).as_posix()
        if fp.is_dir() and not fp.is_symlink():
            continue
        if rel == MANIFEST_NAME or fp.suffix == ".pyc" or _GENERATED_DIRS & set(rel.split("/")):
            continue
        if manifest is None:
            mine = not _USER_FILE_RE.search(rel)
        else:
            mine = rel in manifest["legacy_untracked"] and not _USER_FILE_RE.search(rel)
            mine = mine or (rel in manifest["files"] and not fp.is_symlink() and _sha256(fp.read_bytes()) == manifest["files"][rel])
        if not mine:
            kept.append(rel)
    if dry_run:
        return kept
    if not kept:
        shutil.rmtree(dst)
        return []
    keep = set(kept)
    for fp in sorted(dst.rglob("*"), reverse=True):  # children before their directory
        if fp.is_dir() and not fp.is_symlink():
            try:
                fp.rmdir()
            except OSError:
                pass
        elif fp.relative_to(dst).as_posix() not in keep:
            fp.unlink()
    return kept


def check_target_dir(target_dir: Path) -> None:
    """Refuse to install into or uninstall from this repository's own source tree."""
    if target_dir == REPO_ROOT or REPO_ROOT in target_dir.parents:
        raise ValueError(f"{target_dir} is inside this repository, so its source files would be overwritten or deleted. Choose another target directory.")


def plugin_drift(pname: str, dst: Path, target_os: str, bins: dict[str, str]) -> list[str]:
    """Drift of an installed plugin: '+rel' missing, '~rel' changed, '-rel' stale (no longer shipped)."""
    diffs: list[str] = []
    shipped: set[str] = set()
    for _, rel, expected in render_plugin(pname, target_os, bins):
        shipped.add(rel)
        local_fp = dst / Path(*rel.split("/"))
        if not local_fp.exists():
            diffs.append(f"+{rel}")
        elif _sha256(expected) != _sha256(local_fp.read_bytes()):
            diffs.append(f"~{rel}")
    diffs.extend(f"-{rel}" for rel in stale_files(dst, shipped))
    return diffs


def find_orphans(target_dir: Path, configured: set[str] | None = None) -> list[dict]:
    """Installed plugin directories (and config.json entries) that are not in the catalog.

    A directory counts when it is a known retired plugin or carries an install manifest; entries in
    `configured` (the host config.json plugin names) count when they name a retired plugin.
    """
    found: dict[str, dict] = {}
    if target_dir.is_dir():
        for child in sorted(target_dir.iterdir()):
            name = child.name
            if name in ALL_PLUGINS or not child.is_dir() or not _SAFE_PLUGIN_NAME_RE.match(name):
                continue
            if name in RETIRED_PLUGINS:
                found[name] = {"name": name, "reason": "retired", "path": str(child)}
            elif (child / MANIFEST_NAME).is_file():
                found[name] = {"name": name, "reason": "not_in_catalog", "path": str(child)}
    for name in sorted(configured or ()):
        if name in RETIRED_PLUGINS and name not in found:
            found[name] = {"name": name, "reason": "retired", "path": None}
    return list(found.values())


def removable_plugin(name: str, target_dir: Path) -> bool:
    """Whether `uninstall` may act on `name`: catalog, retired, or a manifest-carrying install dir."""
    if name in ALL_PLUGINS or name in RETIRED_PLUGINS:
        return True
    if not _SAFE_PLUGIN_NAME_RE.match(name or ""):
        return False
    return (target_dir / name / MANIFEST_NAME).is_file()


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
    if target_os == "linux":
        return sorted(PORTABLE_PLUGINS + LINUX_ONLY_PLUGINS)
    return list(PORTABLE_PLUGINS)


def load_gemini_config(path: Path) -> dict:
    """The host config.json, or {} when there is none. A file that cannot be read stops the command:
    saving over it would lose the user's other settings."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("it is not a JSON object")
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read {path}: {exc}. Nothing was changed; fix the file and try again.") from exc
    return data


def cmd_list(_args) -> int:
    print(f"Antigravity Plugins ({len(ALL_PLUGINS)} total):\n")
    for label, group in [
        ("Portable (macOS / Windows / Linux)", PORTABLE_PLUGINS),
        ("macOS Native", MACOS_ONLY_PLUGINS),
        ("Windows 11 Native", WINDOWS_ONLY_PLUGINS),
        ("Linux / Omarchy Native", LINUX_ONLY_PLUGINS),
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
    try:
        check_target_dir(target_dir)
    except ValueError as exc:
        raise SystemExit(str(exc))
    bins = resolve_bins(target_os, target_dir)
    plugins = select_plugins(target_os, args.plugins)

    enable_plugins = not args.no_enable and not args.target_dir
    try:
        gcfg = load_gemini_config(DEFAULT_GEMINI_CONFIG) if enable_plugins else {}
    except ValueError as exc:
        raise SystemExit(str(exc))
    gcfg.setdefault("plugins", {})

    installed = 0
    gcfg_changed = False
    for pname in plugins:
        src = REPO_PLUGINS / pname
        if not src.is_dir():
            print(f"SKIP {pname} (not in repo)")
            continue
        dst = target_dir / pname
        res = install_plugin(pname, dst, target_os, bins, dry_run=args.dry_run, prune_extras=args.prune_extras)
        if enable_plugins:
            existing = gcfg["plugins"].get(pname)
            if not (isinstance(existing, dict) and existing.get("enabled") is True):
                merged_entry = dict(existing) if isinstance(existing, dict) else {}
                merged_entry["enabled"] = True
                gcfg["plugins"][pname] = merged_entry
                gcfg_changed = True
        prefix = "[DRY-RUN] INSTALL" if args.dry_run else "INSTALL"
        if args.dry_run:
            print(f"{prefix} {pname:24s} -> {res['files']:3d} files ({target_os}) -> {dst}")
        else:
            print(f"{prefix} {pname:24s} -> {res['written']:3d} updated, {res['files'] - res['written']:3d} unchanged ({target_os}) -> {dst}")
        verb = "WOULD PRUNE" if args.dry_run else "PRUNED"
        for rel in res["pruned"]:
            print(f"  {verb} {rel} (no longer shipped)")
        if res["kept_untracked"]:
            print(
                f"  KEPT {len(res['kept_untracked'])} file(s) not shipped by the repo: "
                f"{', '.join(res['kept_untracked'][:5])} (rerun with --prune-extras to delete them)"
            )
        installed += 1

    if enable_plugins and gcfg_changed and not args.dry_run:
        DEFAULT_GEMINI_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        tmp = DEFAULT_GEMINI_CONFIG.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(gcfg, indent=2) + "\n", encoding="utf-8")
        tmp.replace(DEFAULT_GEMINI_CONFIG)

    mode = "Dry-run complete:" if args.dry_run else "Installed"
    print(f"{mode} {installed} plugin(s) for {target_os}.")
    for orphan in find_orphans(target_dir, set(gcfg.get("plugins", {})) if enable_plugins else None):
        print(
            f"NOTE: {orphan['name']} is installed but no longer in the catalog ({orphan['reason']}); "
            f"remove it with: python3 install.py uninstall --plugins {orphan['name']}"
            + (f" --target-dir {target_dir}" if args.target_dir else "")
        )
    return 0


def cmd_uninstall(args) -> int:
    target_dir = Path(args.target_dir).expanduser().resolve() if args.target_dir else DEFAULT_LOCAL_PLUGINS
    try:
        check_target_dir(target_dir)
    except ValueError as exc:
        raise SystemExit(str(exc))
    plugins = [p.strip() for p in args.plugins.split(",") if p.strip()]
    unknown = [p for p in plugins if not removable_plugin(p, target_dir)]
    if unknown:
        raise SystemExit(
            f"Unknown plugin(s): {', '.join(unknown)}. Uninstall accepts catalog plugins, retired plugins "
            f"({', '.join(RETIRED_PLUGINS)}) and directories this installer created. Run `python3 install.py list`."
        )
    try:
        gcfg = {} if args.target_dir or args.dry_run else load_gemini_config(DEFAULT_GEMINI_CONFIG)
    except ValueError as exc:
        raise SystemExit(str(exc))
    removed = 0
    for pname in plugins:
        dst = target_dir / pname
        if not dst.exists():
            print(f"SKIP {pname} (not installed at {dst})")
            continue
        prefix = "[DRY-RUN] REMOVE" if args.dry_run else "REMOVE"
        print(f"{prefix} {pname:24s} ({dst})")
        kept = uninstall_plugin(dst, dry_run=args.dry_run, purge=args.purge)
        if kept:
            print(f"  KEPT {len(kept)} file(s) you added or changed: {', '.join(kept[:5])} (rerun with --purge to delete them)")
        removed += 1
    if gcfg:
        for pname in plugins:
            gcfg.get("plugins", {}).pop(pname, None)
        tmp = DEFAULT_GEMINI_CONFIG.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(gcfg, indent=2) + "\n", encoding="utf-8")
        tmp.replace(DEFAULT_GEMINI_CONFIG)
    print(f"Removed {removed} plugin(s).")
    return 0


def cmd_status(args) -> int:
    target_os = detect_platform(args.platform)
    target_dir = Path(args.target_dir).expanduser().resolve() if args.target_dir else DEFAULT_LOCAL_PLUGINS
    bins = resolve_bins(target_os, target_dir)
    plugins = select_plugins(target_os, args.plugins)
    print(f"Platform: {target_os} | Target: {target_dir} | Plugins: {len(plugins)}")
    in_sync = 0
    drifted = 0
    for pname in plugins:
        dst = target_dir / pname
        if not dst.is_dir():
            print(f"  {pname:24s} NOT_INSTALLED")
            drifted += 1
            continue
        diffs = plugin_drift(pname, dst, target_os, bins)
        if diffs:
            print(f"  {pname:24s} DRIFT ({len(diffs)}): {', '.join(diffs[:5])}")
            drifted += 1
        else:
            print(f"  {pname:24s} IN_SYNC")
            in_sync += 1
    orphans: list[dict] = []
    if not args.plugins:
        configured: set[str] = set()
        if not args.target_dir and DEFAULT_GEMINI_CONFIG.is_file():
            try:
                configured = set((json.loads(DEFAULT_GEMINI_CONFIG.read_text(encoding="utf-8")).get("plugins") or {}))
            except (OSError, ValueError, AttributeError):
                pass
        orphans = find_orphans(target_dir, configured)
    for orphan in orphans:
        where = "config.json entry only" if orphan["path"] is None else orphan["reason"]
        print(f"  {orphan['name']:24s} ORPHAN ({where}): python3 install.py uninstall --plugins {orphan['name']}")
    tail = f", {len(orphans)} orphaned" if orphans else ""
    print(f"Summary: {in_sync} in sync, {drifted} drifted/not installed{tail}")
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
    s_ins.add_argument(
        "--prune-extras",
        action="store_true",
        help="Also delete installed files the repo does not ship that no manifest accounts for "
        "(cleanup for installs made before install manifests existed; check `status` first).",
    )
    s_ins.set_defaults(func=cmd_install)

    s_un = sub.add_parser("uninstall", help="Remove installed plugins (catalog, retired, or installer-created).")
    s_un.add_argument("--plugins", required=True, help="Comma-separated plugin names to remove.")
    s_un.add_argument("--target-dir", default=None, help="Custom installation directory.")
    s_un.add_argument("--dry-run", action="store_true", help="Preview removal without deleting files.")
    s_un.add_argument("--purge", action="store_true", help="Also delete files you added or changed, such as databases and config.json.")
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
