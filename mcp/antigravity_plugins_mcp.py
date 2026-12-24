#!/usr/bin/env python3
"""
antigravity_plugins_mcp.py — Universal Zero-Dependency MCP, REST, OpenAPI & SSE Server
for Antigravity Plugins (13 cross-platform, self-hosted plugins).

Pure Python 3.9+ stdlib (zero pip packages required). Works on macOS, Windows 11, and Linux:
  1. Stdio MCP Mode (default): Speaks MCP JSON-RPC 2.0 over stdin/stdout (proxies to
     AGY_PLUGINS_URL if configured, otherwise executes directly against this repository
     and the local Antigravity configuration).
  2. Streamable HTTP MCP + REST API v1 + OpenAPI 3.1 + Live SSE (--http):
     Exposes POST /mcp, GET /.well-known/agent.json, GET /openapi.json, /api/v1/*,
     and GET /api/v1/events on 127.0.0.1:18437 (override via AGY_PLUGINS_MCP_PORT /
     AGY_PLUGINS_MCP_HOST / AGY_PLUGINS_TOKEN).

Usage:
  python3 mcp/antigravity_plugins_mcp.py                        # Start stdio MCP server
  python3 mcp/antigravity_plugins_mcp.py --http                 # Start HTTP MCP + REST + SSE (:18437)
  python3 mcp/antigravity_plugins_mcp.py --http --port 18437    # Custom port
  python3 mcp/antigravity_plugins_mcp.py --print-config stdio   # Print client config JSON
  python3 mcp/antigravity_plugins_mcp.py --self-test            # Isolated self-test (no real config edits)
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hmac
import http.server
import json
import os
import queue
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import install as installer  # noqa: E402

SERVER_NAME = "antigravity-plugins"
SERVER_VERSION = "1.1.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18437
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

# Canonical mapping from plugin name -> (example template relative path, target config path under HOME, format)
PLUGIN_CONFIG_MAP: Dict[str, Dict[str, str]] = {
    "grokbot-bridge": {
        "example": "config.example.json",
        "target": ".config/antigravity-bridge/config.json",
        "format": "json",
    },
    "life-os": {
        "example": "rules.example.json",
        "target": ".config/life-os/rules.json",
        "format": "json",
    },
    "homelab": {
        "example": "config.example.json",
        "target": ".config/homelab/config.json",
        "format": "json",
    },
    "pixel-bridge": {
        "example": "config.example.json",
        "target": ".config/pixel-bridge/config.json",
        "format": "json",
    },
    "sonos-bridge": {
        "example": "config.example.json",
        "target": ".config/sonos-beam/config.json",
        "format": "json",
    },
    "bitflux": {
        "example": "",
        "target": ".config/bitflux/credits.json",
        "format": "json",
    },
}

# Patterns for hygiene validation and secret rejection (constructed dynamically to avoid self-matching CI)
_PRIV_KEY_PAT = "BEGIN " + "(?:[A-Z]+ )?" + "PRIVATE KEY"
SECRET_VALUE_RE = re.compile(
    r"(?:ops_eyJ[A-Za-z0-9_-]{20,}|gh[opusr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"fmu1-[A-Za-z0-9_-]{10,}|aas_et/[A-Za-z0-9_-]{10,}|tskey-[A-Za-z0-9_-]{10,}|"
    + _PRIV_KEY_PAT
    + r"|sk-(?:proj-|ant-[A-Za-z0-9_-]+-)?[A-Za-z0-9_-]{20,}|tvly-[A-Za-z0-9_-]{15,}|"
    r"xox[baprs]-[A-Za-z0-9-]{15,}|AIza[0-9A-Za-z_-]{35}|"
    r"crsr_[0-9a-fA-F]{32,}|whsec_[A-Za-z0-9+/=_-]{20,}|agy_mcp_[A-Za-z0-9_-]{24,})"
)

PII_CONTENT_RE = re.compile(
    r"(?:(?<![a-z0-9-])(?!your-tailnet\.|example\.|tailnet\.)[a-z0-9-]+\.ts\.net|"
    r"RINCON_[0-9A-F]{12,}|"
    r"/Users/(?!<user>|yourname|youruser|username|example|\.\.\.)[a-zA-Z0-9._-]+/|"
    r"C:\\\\?Users\\\\?(?!<user>|yourname|youruser|username|example|\.\.\.)[a-zA-Z0-9._-]+\\\\?)",
    re.IGNORECASE,
)

NON_PORTABLE_CFG_RE = re.compile(
    r"(?:/opt/homebrew/|/usr/bin/python3|"
    r"/Users/(?!<user>|yourname|youruser|username|example|\.\.\.)[a-zA-Z0-9._-]+|"
    r"C:\\\\?Users\\\\?(?!<user>|yourname|youruser|username|example|\.\.\.)[a-zA-Z0-9._-]+)",
    re.IGNORECASE,
)

SENSITIVE_KEY_RE = re.compile(
    r"(?:token|secret|password|passwd|api[_-]?key|private[_-]?key|access[_-]?key|cookie|auth[_-]?header|master[_-]?key|bearer|credential)",
    re.IGNORECASE,
)

ENV_NOISE_WORDS = {
    "PATH", "HOME", "PLUGIN_ROOT", "PYTHONUTF8", "JSON", "HTTP", "HTTPS", "MCP",
    "URL", "HOST", "PORT", "SSH", "CLI", "API", "SQL", "FTS5", "UUID", "MAC",
    "OS", "CPU", "GPU", "RAM", "UI", "UX", "HUD", "TTS", "ADB", "USB", "LAN",
    "WAN", "DNS", "ACL", "TLS", "SSL", "PID", "EOF", "UTC", "ID", "IP", "OK",
    "ERR", "GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRUE",
    "FALSE", "NULL", "NONE", "MIT", "README", "SKILL", "AGENTS", "HTML", "CSS",
    "XML", "CSV", "PDF", "PNG", "JPG", "UTF8", "ASCII", "HMAC", "SHA256",
    "CRDT", "SSE", "REST", "SOAP", "UPNP", "SSDP", "JMAP", "CCPA", "CPRA",
    "FOIA", "OSINT", "WHOIS", "UDP", "TCP", "PCM", "SPDIF", "A2DP", "HFP",
}


# ---------------------------------------------------------------------------
# Runtime Home, Config, Guardrails & Event Bus
# ---------------------------------------------------------------------------

def effective_home() -> Path:
    override = os.environ.get("AGY_PLUGINS_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home()


def default_target_dir(custom: Optional[str] = None) -> Path:
    if custom:
        return Path(custom).expanduser().resolve()
    env_dir = os.environ.get("AGY_PLUGINS_TARGET_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return effective_home() / ".gemini" / "config" / "plugins"


def gemini_config_path() -> Path:
    env_cfg = os.environ.get("AGY_PLUGINS_CONFIG_PATH", "").strip()
    if env_cfg:
        return Path(env_cfg).expanduser().resolve()
    return effective_home() / ".gemini" / "config" / "config.json"


def server_config_path() -> Path:
    return effective_home() / ".config" / "antigravity-plugins" / "config.json"


def load_server_config() -> Dict[str, Any]:
    p = server_config_path()
    try:
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def is_agent_mcp_enabled() -> bool:
    env_val = os.environ.get("AGY_PLUGINS_MCP_ENABLED", "").strip().lower()
    if env_val in ("0", "false", "no", "off"):
        return False
    if env_val in ("1", "true", "yes", "on"):
        return True
    cfg = load_server_config()
    return bool(cfg.get("agent_mcp_enabled", True))


def configured_remote_token() -> str:
    env_tok = os.environ.get("AGY_PLUGINS_TOKEN", "").strip()
    if env_tok:
        return env_tok
    cfg = load_server_config()
    return str(cfg.get("agent_remote_token", "") or "").strip()


def redact_secrets(obj: Any, parent_key: str = "") -> Any:
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if SENSITIVE_KEY_RE.search(ks):
                if isinstance(v, str) and v.strip():
                    out[ks] = "***REDACTED***"
                elif v not in (None, "", False, 0, [], {}):
                    out[ks] = "***REDACTED***"
                else:
                    out[ks] = v
            else:
                out[ks] = redact_secrets(v, ks)
        return out
    if isinstance(obj, list):
        return [redact_secrets(item, parent_key) for item in obj]
    if isinstance(obj, str) and SECRET_VALUE_RE.search(obj):
        return "***REDACTED***"
    return obj


def redact_env_text(raw: str) -> str:
    lines: List[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            lines.append(line)
            continue
        k, v = line.split("=", 1)
        val_clean = v.strip().strip('"').strip("'")
        if val_clean and (SENSITIVE_KEY_RE.search(k) or SECRET_VALUE_RE.search(val_clean)):
            lines.append(f'{k.strip()}="***REDACTED***"')
        else:
            lines.append(line)
    return "\n".join(lines)


def detect_secret_inputs(values: Any, prefix: str = "") -> List[str]:
    flagged: List[str] = []
    if isinstance(values, dict):
        for k, v in values.items():
            ks = str(k)
            path = f"{prefix}.{ks}" if prefix else ks
            if SENSITIVE_KEY_RE.search(ks) and v not in (None, "", False):
                # Allow empty string clearing or op:// references without raw secret material
                if not (isinstance(v, str) and (not v.strip() or v.strip().startswith("op://"))):
                    flagged.append(f"sensitive_key:{path}")
                    continue
            flagged.extend(detect_secret_inputs(v, path))
    elif isinstance(values, list):
        for idx, item in enumerate(values):
            flagged.extend(detect_secret_inputs(item, f"{prefix}[{idx}]"))
    elif isinstance(values, str):
        if SECRET_VALUE_RE.search(values):
            flagged.append(f"secret_pattern:{prefix or 'value'}")
    return flagged


class EventBus:
    """Thread-safe pub/sub bus powering GET /api/v1/events SSE streams."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: List[queue.Queue] = []

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=64)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            try:
                self._subscribers.remove(q)
            except ValueError:
                pass

    def publish(self, event_type: str, payload: Dict[str, Any]) -> None:
        evt = {
            "event": event_type,
            "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "data": payload,
        }
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(evt)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(evt)
                except Exception:
                    pass


EVENT_BUS = EventBus()


# ---------------------------------------------------------------------------
# Plugin Introspection Engine
# ---------------------------------------------------------------------------

def plugin_platform_group(name: str) -> str:
    if name in installer.MACOS_ONLY_PLUGINS:
        return "darwin"
    if name in installer.WINDOWS_ONLY_PLUGINS:
        return "windows"
    if name in getattr(installer, "LINUX_ONLY_PLUGINS", []):
        return "linux"
    return "portable"


def is_plugin_compatible(name: str, target_os: str) -> bool:
    grp = plugin_platform_group(name)
    if target_os == "all" or grp == "portable":
        return True
    return grp == target_os


def _parse_frontmatter(md_text: str) -> Dict[str, str]:
    if not md_text.startswith("---"):
        return {}
    parts = md_text.split("---", 2)
    if len(parts) < 3:
        return {}
    meta: Dict[str, str] = {}
    for line in parts[1].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta


def _extract_tools_from_script(script_path: Path, _seen: Optional[set[Path]] = None) -> List[Dict[str, str]]:
    if not script_path.is_file():
        return []
    seen = _seen if _seen is not None else set()
    resolved = script_path.resolve()
    if resolved in seen:
        return []
    seen.add(resolved)

    txt = script_path.read_text(encoding="utf-8", errors="ignore")
    found: Dict[str, str] = {}

    # JSON / Python dict style: "name": "foo_bar", ("title": ...), "description": "..."
    # Exclude MCP prompt argument dicts which follow description with boolean "required": True/False.
    for m in re.finditer(
        r'"name"\s*:\s*"([a-z][a-z0-9_]+)"\s*,\s*(?:"title"\s*:\s*"[^"]*"\s*,\s*)?"description"\s*:\s*"([^"]*)"(?!\s*,\s*"required"\s*:\s*(?:True|False|true|false))',
        txt,
    ):
        found.setdefault(m.group(1), m.group(2))

    # Python dict without description adjacent (skip prompt argument dicts with boolean "required")
    for m in re.finditer(
        r'"name"\s*:\s*"([a-z][a-z0-9_]+)"\s*,\s*(?:"title"|"description"|"inputSchema")',
        txt,
    ):
        tail = txt[m.end() : m.end() + 260]
        if re.search(r'"required"\s*:\s*(?:True|False|true|false)', tail) and '"inputSchema"' not in tail:
            continue
        found.setdefault(m.group(1), "")

    # Helper constructor style: _tool("foo_bar", "Title", "Description", ...)
    for m in re.finditer(
        r'_tool\s*\(\s*["\']([a-z][a-z0-9_]+)["\']\s*,\s*["\'][^"\']*["\']\s*,\s*["\']([^"\']*)["\']',
        txt,
    ):
        found.setdefault(m.group(1), m.group(2))

    # JS / TS object literal style: name: 'foo_bar', description: '...'
    for m in re.finditer(
        r"name\s*:\s*['\"]([a-z][a-z0-9_]+)['\"]\s*,\s*(?:title\s*:\s*['\"][^'\"]*['\"]\s*,\s*)?description\s*:\s*['\"]([^'\"]*)['\"]",
        txt,
    ):
        found.setdefault(m.group(1), m.group(2))

    # Function registration style: server.tool('foo', ...) / registerTool('foo', ...) / @mcp.tool('foo')
    for m in re.finditer(
        r"(?:server\.tool|registerTool|@mcp\.tool|def\s+tool)\s*\(\s*['\"]([a-z][a-z0-9_]+)['\"]",
        txt,
    ):
        found.setdefault(m.group(1), "")

    # Dict-keyed tool table: "foo_bar": { "description": "..." }
    for m in re.finditer(
        r"['\"]([a-z][a-z0-9_]+)['\"]\s*:\s*\{\s*['\"]description['\"]\s*:\s*['\"]([^'\"]*)['\"]",
        txt,
    ):
        found.setdefault(m.group(1), m.group(2))

    # Follow local sibling Python modules whose TOOLS / TOOLS_SPEC lists are concatenated or imported
    if script_path.suffix == ".py":
        sibling_aliases: Dict[str, Path] = {}
        for m in re.finditer(r"^\s*import\s+([A-Za-z0-9_]+)(?:\s+as\s+([A-Za-z0-9_]+))?", txt, re.MULTILINE):
            mod_name = m.group(1)
            alias = m.group(2) or mod_name
            cand = script_path.parent / f"{mod_name}.py"
            if cand.is_file():
                sibling_aliases[alias] = cand
        for alias, cand in sibling_aliases.items():
            if re.search(rf"\b{re.escape(alias)}\.(?:TOOLS|TOOLS_SPEC)\b", txt):
                for item in _extract_tools_from_script(cand, seen):
                    found.setdefault(item["name"], item["description"])
        for m in re.finditer(r"^\s*from\s+([A-Za-z0-9_]+)\s+import\s+([^\n#]+)", txt, re.MULTILINE):
            mod_name = m.group(1)
            imported = m.group(2)
            cand = script_path.parent / f"{mod_name}.py"
            if cand.is_file() and re.search(r"\b(?:TOOLS|TOOLS_SPEC)\b", imported):
                for item in _extract_tools_from_script(cand, seen):
                    found.setdefault(item["name"], item["description"])

    return [{"name": k, "description": v} for k, v in found.items()]


def _extract_mcp_servers(plugin_dir: Path) -> List[Dict[str, Any]]:
    mcp_file = plugin_dir / "mcp_config.json"
    if not mcp_file.is_file():
        return []
    try:
        data = json.loads(mcp_file.read_text(encoding="utf-8"))
    except Exception:
        return []
    servers: List[Dict[str, Any]] = []
    for sname, scfg in (data.get("mcpServers") or {}).items():
        if not isinstance(scfg, dict):
            continue
        cmd = str(scfg.get("command", ""))
        args = [str(a) for a in (scfg.get("args") or [])]
        tools: List[Dict[str, str]] = []
        script_rel = ""
        for a in args:
            m = re.search(r"scripts[/\\]([A-Za-z0-9._-]+)", a)
            if m:
                sp = plugin_dir / "scripts" / m.group(1)
                if sp.is_file():
                    script_rel = f"scripts/{m.group(1)}"
                    tools.extend(_extract_tools_from_script(sp))
        servers.append(
            {
                "name": sname,
                "command": cmd,
                "args": args,
                "script": script_rel,
                "env_keys": sorted(str(k) for k in (scfg.get("env") or {}).keys()),
                "tools": tools,
                "tool_count": len(tools),
            }
        )
    return servers


def _extract_skills(plugin_dir: Path) -> List[Dict[str, str]]:
    skills_dir = plugin_dir / "skills"
    if not skills_dir.is_dir():
        return []
    out: List[Dict[str, str]] = []
    for d in sorted(skills_dir.iterdir()):
        if not d.is_dir():
            continue
        sf = d / "SKILL.md"
        meta = _parse_frontmatter(sf.read_text(encoding="utf-8", errors="ignore")) if sf.is_file() else {}
        out.append(
            {
                "name": meta.get("name") or d.name,
                "description": meta.get("description", ""),
                "path": f"skills/{d.name}/SKILL.md" if sf.is_file() else f"skills/{d.name}",
            }
        )
    return out


def _extract_agents(plugin_dir: Path) -> List[Dict[str, str]]:
    agents_dir = plugin_dir / "agents"
    if not agents_dir.is_dir():
        return []
    out: List[Dict[str, str]] = []
    for f in sorted(agents_dir.glob("*.md")):
        meta = _parse_frontmatter(f.read_text(encoding="utf-8", errors="ignore"))
        out.append(
            {
                "name": meta.get("name") or f.stem,
                "description": meta.get("description", ""),
                "path": f"agents/{f.name}",
            }
        )
    return out


def _extract_hooks(plugin_dir: Path) -> List[Dict[str, Any]]:
    hf = plugin_dir / "hooks.json"
    if not hf.is_file():
        return []
    try:
        data = json.loads(hf.read_text(encoding="utf-8"))
    except Exception:
        return []
    out: List[Dict[str, Any]] = []
    for group_name, grp in data.items():
        if not isinstance(grp, dict):
            continue
        events = [k for k, v in grp.items() if isinstance(v, list)]
        out.append(
            {
                "name": group_name,
                "enabled": bool(grp.get("enabled", True)),
                "events": events,
            }
        )
    return out


def _extract_env_vars(plugin_dir: Path) -> List[str]:
    env_vars: set[str] = set()
    scan_files: List[Path] = []
    for name in ("README.md", "mcp_config.json"):
        p = plugin_dir / name
        if p.is_file():
            scan_files.append(p)
    scan_files.extend(plugin_dir.rglob("*example*"))
    for sf in scan_files:
        if not sf.is_file():
            continue
        txt = sf.read_text(encoding="utf-8", errors="ignore")
        # Backticked ENV_VAR or KEY= in .env or os.environ references
        for m in re.finditer(r"`([A-Z][A-Z0-9_]{3,})`|^([A-Z][A-Z0-9_]{3,})=", txt, re.MULTILINE):
            var = m.group(1) or m.group(2)
            if var and var not in ENV_NOISE_WORDS:
                env_vars.add(var)
    return sorted(env_vars)[:40]


def _load_gemini_config() -> Dict[str, Any]:
    """The host config.json for display; an unreadable file counts as empty. Never save this result."""
    try:
        return installer.load_gemini_config(gemini_config_path())
    except ValueError:
        return {}


def _save_gemini_config(cfg: Dict[str, Any]) -> None:
    cfg_p = gemini_config_path()
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg_p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    tmp.replace(cfg_p)


def _plugin_sync_status(
    pname: str,
    target_os: str,
    target_dir: Path,
    bins: Dict[str, str],
    gcfg: Dict[str, Any],
) -> Dict[str, Any]:
    src = installer.REPO_PLUGINS / pname
    dst = target_dir / pname
    repo_ver = ""
    inst_ver = ""
    if (src / "plugin.json").is_file():
        try:
            repo_ver = str(json.loads((src / "plugin.json").read_text(encoding="utf-8")).get("version", ""))
        except Exception:
            pass
    enabled_entry = (gcfg.get("plugins") or {}).get(pname)
    enabled = bool(isinstance(enabled_entry, dict) and enabled_entry.get("enabled"))

    if not dst.is_dir():
        return {
            "name": pname,
            "platform_group": plugin_platform_group(pname),
            "repo_version": repo_ver,
            "installed_version": None,
            "installed": False,
            "enabled": enabled,
            "state": "not_installed",
            "diff_count": 0,
            "diffs": [],
        }

    if (dst / "plugin.json").is_file():
        try:
            inst_ver = str(json.loads((dst / "plugin.json").read_text(encoding="utf-8")).get("version", ""))
        except Exception:
            pass

    # '+rel' missing, '~rel' changed, '-rel' installed by an earlier version but no longer shipped.
    diffs = installer.plugin_drift(pname, dst, target_os, bins)
    manifest = installer.read_manifest(dst)

    return {
        "name": pname,
        "platform_group": plugin_platform_group(pname),
        "repo_version": repo_ver,
        "installed_version": inst_ver or None,
        "installed": True,
        "enabled": enabled,
        "state": "drifted" if diffs else "in_sync",
        "diff_count": len(diffs),
        "diffs": diffs[:15],
        "installed_commit": (manifest or {}).get("repo_commit") or None,
        "has_install_manifest": manifest is not None,
    }


def _resolve_plugin_config_spec(pname: str) -> Dict[str, Any]:
    pdir = installer.REPO_PLUGINS / pname
    mapped = PLUGIN_CONFIG_MAP.get(pname)
    home = effective_home()
    if mapped:
        ex_rel = mapped["example"]
        ex_path = (pdir / ex_rel) if ex_rel else None
        if ex_path and not ex_path.is_file():
            ex_path = None
        target_path = home / Path(*mapped["target"].split("/"))
        fmt = mapped["format"]
    else:
        ex_files = sorted(pdir.rglob("*example*"))
        ex_path = ex_files[0] if ex_files else None
        fmt = "env" if (ex_path and ex_path.suffix == ".env") else "json"
        fname = "config.env" if fmt == "env" else "config.json"
        target_path = home / ".config" / pname / fname

    all_examples = [str(f.relative_to(pdir).as_posix()) for f in sorted(pdir.rglob("*example*")) if f.is_file()]
    return {
        "plugin": pname,
        "format": fmt,
        "example_rel": str(ex_path.relative_to(pdir).as_posix()) if ex_path else None,
        "example_path": ex_path,
        "all_examples": all_examples,
        "target_path": target_path,
        "target_exists": target_path.is_file(),
    }


def _parse_plugin_list_arg(raw: Any) -> Optional[List[str]]:
    if raw is None:
        return None
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw if str(x).strip()]
        return items or None
    if isinstance(raw, str):
        items = [x.strip() for x in raw.split(",") if x.strip()]
        return items or None
    return None


def _validate_plugin_names(names: List[str]) -> Tuple[bool, List[str]]:
    unknown = [p for p in names if p not in installer.ALL_PLUGINS]
    return (len(unknown) == 0), unknown


# ---------------------------------------------------------------------------
# Tool Implementations (8 Rich Read + Write Tools)
# ---------------------------------------------------------------------------

def tool_plugins_list(args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    plat_arg = str(args.get("platform", "all")).strip().lower()
    if plat_arg not in ("all", "auto", "darwin", "windows", "linux"):
        return False, {"ok": False, "error": "invalid_platform", "allowed": ["all", "auto", "darwin", "windows", "linux"]}
    host_os = installer.detect_platform("auto")
    filter_os = host_os if plat_arg == "auto" else plat_arg
    category = str(args.get("category", "") or "").strip().lower()
    installed_only = bool(args.get("installed_only", False))

    tdir = default_target_dir()
    bins = installer.resolve_bins(host_os, tdir, home_dir=effective_home())
    gcfg = _load_gemini_config()

    items: List[Dict[str, Any]] = []
    totals = {"mcp_servers": 0, "tools": 0, "skills": 0, "agents": 0, "hooks": 0, "rules": 0}

    for pname in installer.ALL_PLUGINS:
        grp = plugin_platform_group(pname)
        if filter_os != "all" and not is_plugin_compatible(pname, filter_os):
            continue
        if category:
            norm_cat = "darwin" if category == "macos" else category
            if grp != norm_cat:
                continue

        pdir = installer.REPO_PLUGINS / pname
        manifest: Dict[str, Any] = {}
        pj = pdir / "plugin.json"
        if pj.is_file():
            try:
                manifest = json.loads(pj.read_text(encoding="utf-8"))
            except Exception:
                pass

        sync = _plugin_sync_status(pname, host_os, tdir, bins, gcfg)
        if installed_only and not sync["installed"]:
            continue

        servers = _extract_mcp_servers(pdir)
        skills = _extract_skills(pdir)
        agents = _extract_agents(pdir)
        hooks = _extract_hooks(pdir)
        rules = [f.name for f in sorted((pdir / "rules").glob("*.md"))] if (pdir / "rules").is_dir() else []
        tool_cnt = sum(s["tool_count"] for s in servers)
        ex_cnt = len([f for f in pdir.rglob("*example*") if f.is_file()])

        totals["mcp_servers"] += len(servers)
        totals["tools"] += tool_cnt
        totals["skills"] += len(skills)
        totals["agents"] += len(agents)
        totals["hooks"] += len(hooks)
        totals["rules"] += len(rules)

        items.append(
            {
                "name": pname,
                "display_name": manifest.get("displayName", pname),
                "version": manifest.get("version", ""),
                "description": manifest.get("description", ""),
                "license": manifest.get("license", ""),
                "platform_group": grp,
                "compatible_on_host": is_plugin_compatible(pname, host_os),
                "installed": sync["installed"],
                "enabled": sync["enabled"],
                "sync_state": sync["state"],
                "counts": {
                    "mcp_servers": len(servers),
                    "tools": tool_cnt,
                    "skills": len(skills),
                    "agents": len(agents),
                    "hooks": len(hooks),
                    "rules": len(rules),
                    "example_configs": ex_cnt,
                },
            }
        )

    return True, {
        "ok": True,
        "host_platform": host_os,
        "platform_filter": filter_os,
        "total_catalog_plugins": len(installer.ALL_PLUGINS),
        "filtered_count": len(items),
        "totals": totals,
        "plugins": items,
    }


def tool_plugins_search(args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    query = str(args.get("query", "")).strip()
    if not query:
        return False, {"ok": False, "error": "missing_query"}
    scope = str(args.get("scope", "all")).strip().lower()
    if scope not in ("all", "readme", "skills", "rules", "mcp", "tools"):
        return False, {"ok": False, "error": "invalid_scope", "allowed": ["all", "readme", "skills", "rules", "mcp", "tools"]}
    limit = max(1, min(50, int(args.get("limit", 15))))

    q_low = query.lower()
    terms = [t for t in re.split(r"\s+", q_low) if t]

    results: List[Dict[str, Any]] = []
    for pname in installer.ALL_PLUGINS:
        pdir = installer.REPO_PLUGINS / pname
        score = 0
        matched_tools: List[str] = []
        matched_skills: List[str] = []
        snippets: List[Dict[str, Any]] = []

        if q_low in pname.lower():
            score += 40
        for t in terms:
            if t in pname.lower():
                score += 15

        # Tools introspection match
        if scope in ("all", "tools", "mcp"):
            for srv in _extract_mcp_servers(pdir):
                for tool in srv["tools"]:
                    hay = f"{tool['name']} {tool['description']}".lower()
                    if q_low in hay:
                        score += 25
                        matched_tools.append(tool["name"])
                    elif any(t in hay for t in terms):
                        score += 10
                        matched_tools.append(tool["name"])

        # Candidate text files by scope
        files_to_scan: List[Tuple[Path, int]] = []
        if scope in ("all", "readme"):
            for fn, weight in (("plugin.json", 20), ("README.md", 12)):
                fp = pdir / fn
                if fp.is_file():
                    files_to_scan.append((fp, weight))
        if scope in ("all", "skills"):
            for fp in sorted(pdir.glob("skills/*/SKILL.md")):
                files_to_scan.append((fp, 14))
        if scope in ("all", "rules"):
            for fp in sorted(pdir.glob("rules/*.md")):
                files_to_scan.append((fp, 10))
            for fp in sorted(pdir.glob("agents/*.md")):
                files_to_scan.append((fp, 10))
        if scope in ("all", "mcp"):
            for fn in ("mcp_config.json", "hooks.json"):
                fp = pdir / fn
                if fp.is_file():
                    files_to_scan.append((fp, 8))

        for fp, weight in files_to_scan:
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            low = txt.lower()
            file_hits = 0
            if q_low in low:
                score += weight
                file_hits += 1
            for t in terms:
                if t in low:
                    score += max(2, weight // 3)
                    file_hits += 1
            if file_hits > 0:
                rel = fp.relative_to(pdir).as_posix()
                if rel.startswith("skills/"):
                    sk_name = rel.split("/")[1]
                    if sk_name not in matched_skills:
                        matched_skills.append(sk_name)
                if len(snippets) < 4:
                    for idx, line in enumerate(txt.splitlines(), 1):
                        ll = line.lower()
                        if q_low in ll or all(t in ll for t in terms) or (len(terms) > 1 and any(t in ll for t in terms)):
                            excerpt = line.strip()
                            if len(excerpt) > 160:
                                excerpt = excerpt[:157] + "..."
                            snippets.append({"file": rel, "line": idx, "excerpt": excerpt})
                            break

        if score > 0:
            pj = pdir / "plugin.json"
            desc = ""
            if pj.is_file():
                try:
                    desc = str(json.loads(pj.read_text(encoding="utf-8")).get("description", ""))
                except Exception:
                    pass
            results.append(
                {
                    "plugin": pname,
                    "platform_group": plugin_platform_group(pname),
                    "score": score,
                    "description": desc,
                    "matched_tools": sorted(set(matched_tools))[:10],
                    "matched_skills": matched_skills,
                    "snippets": snippets,
                }
            )

    results.sort(key=lambda r: (-r["score"], r["plugin"]))
    return True, {
        "ok": True,
        "query": query,
        "scope": scope,
        "total_matches": len(results),
        "results": results[:limit],
    }


def tool_plugins_inspect(args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    pname = str(args.get("plugin", "")).strip()
    if not pname or pname not in installer.ALL_PLUGINS:
        return False, {"ok": False, "error": "unknown_plugin", "plugin": pname, "available": installer.ALL_PLUGINS}

    pdir = installer.REPO_PLUGINS / pname
    host_os = installer.detect_platform("auto")
    tdir = default_target_dir()
    bins = installer.resolve_bins(host_os, tdir, home_dir=effective_home())
    gcfg = _load_gemini_config()

    manifest = json.loads((pdir / "plugin.json").read_text(encoding="utf-8")) if (pdir / "plugin.json").is_file() else {}
    sync = _plugin_sync_status(pname, host_os, tdir, bins, gcfg)
    cfg_spec = _resolve_plugin_config_spec(pname)

    live_cfg_preview: Any = None
    if cfg_spec["target_exists"]:
        try:
            raw = cfg_spec["target_path"].read_text(encoding="utf-8", errors="ignore")
            if cfg_spec["format"] == "json":
                live_cfg_preview = redact_secrets(json.loads(raw))
            else:
                live_cfg_preview = redact_env_text(raw)
        except Exception:
            live_cfg_preview = "<unreadable>"

    example_preview: Any = None
    if cfg_spec["example_path"] and cfg_spec["example_path"].is_file():
        raw_ex = cfg_spec["example_path"].read_text(encoding="utf-8", errors="ignore")
        if cfg_spec["format"] == "json":
            try:
                example_preview = json.loads(raw_ex)
            except Exception:
                example_preview = raw_ex[:2000]
        else:
            example_preview = raw_ex[:2000]

    payload: Dict[str, Any] = {
        "ok": True,
        "plugin": pname,
        "platform_group": plugin_platform_group(pname),
        "compatible_on_host": is_plugin_compatible(pname, host_os),
        "manifest": manifest,
        "install_state": {
            **sync,
            "installed_path": str(tdir / pname),
        },
        "mcp_servers": _extract_mcp_servers(pdir),
        "skills": _extract_skills(pdir),
        "agents": _extract_agents(pdir),
        "rules": [f"rules/{f.name}" for f in sorted((pdir / "rules").glob("*.md"))] if (pdir / "rules").is_dir() else [],
        "hooks": _extract_hooks(pdir),
        "env_vars": _extract_env_vars(pdir),
        "config": {
            "format": cfg_spec["format"],
            "example_template": cfg_spec["example_rel"],
            "all_example_files": cfg_spec["all_examples"],
            "target_path": str(cfg_spec["target_path"]),
            "target_exists": cfg_spec["target_exists"],
            "example_preview": example_preview,
            "live_config_redacted": live_cfg_preview,
        },
    }

    if bool(args.get("include_readme", False)):
        rm = pdir / "README.md"
        if rm.is_file():
            txt = rm.read_text(encoding="utf-8", errors="ignore")
            payload["readme"] = txt[:8000] + ("\n...[truncated]" if len(txt) > 8000 else "")

    return True, payload


def tool_plugins_status(args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    plat_arg = str(args.get("platform", "auto")).strip().lower()
    if plat_arg not in ("auto", "darwin", "windows", "linux", "all"):
        return False, {"ok": False, "error": "invalid_platform", "allowed": ["auto", "darwin", "windows", "linux", "all"]}
    host_os = installer.detect_platform("auto")
    target_os = host_os if plat_arg in ("auto", "all") else plat_arg
    tdir = default_target_dir(args.get("target_dir"))
    bins = installer.resolve_bins(target_os, tdir, home_dir=effective_home())
    gcfg = _load_gemini_config()

    explicit = _parse_plugin_list_arg(args.get("plugins"))
    if explicit:
        ok, unknown = _validate_plugin_names(explicit)
        if not ok:
            return False, {"ok": False, "error": "unknown_plugins", "unknown": unknown}
        selected = explicit
    else:
        selected = installer.select_plugins(plat_arg if plat_arg == "all" else target_os, None)

    statuses = [_plugin_sync_status(p, target_os, tdir, bins, gcfg) for p in selected]
    # Retired or off-catalog plugin directories (and retired config.json entries) left behind by
    # earlier releases; only scanned for a full status, not for an explicit subset.
    orphans = [] if explicit else installer.find_orphans(tdir, set((gcfg.get("plugins") or {})))
    summary = {
        "total": len(statuses),
        "in_sync": sum(1 for s in statuses if s["state"] == "in_sync"),
        "drifted": sum(1 for s in statuses if s["state"] == "drifted"),
        "not_installed": sum(1 for s in statuses if s["state"] == "not_installed"),
        "enabled": sum(1 for s in statuses if s["enabled"]),
        "orphaned": len(orphans),
    }
    return True, {
        "ok": True,
        "host_platform": host_os,
        "target_os": target_os,
        "target_dir": str(tdir),
        "config_path": str(gemini_config_path()),
        "summary": summary,
        "plugins": statuses,
        "orphans": orphans,
    }


def tool_plugins_validate(args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    explicit = _parse_plugin_list_arg(args.get("plugins"))
    if explicit:
        ok, unknown = _validate_plugin_names(explicit)
        if not ok:
            return False, {"ok": False, "error": "unknown_plugins", "unknown": unknown}
        targets = explicit
    else:
        targets = list(installer.ALL_PLUGINS)

    valid_checks = {"json", "python", "node", "pii", "portability"}
    raw_checks = args.get("checks")
    if isinstance(raw_checks, list) and raw_checks:
        checks = {str(c).strip().lower() for c in raw_checks}
        bad = checks - valid_checks
        if bad:
            return False, {"ok": False, "error": "invalid_checks", "invalid": sorted(bad), "allowed": sorted(valid_checks)}
    else:
        checks = set(valid_checks)

    errors: List[str] = []
    warnings: List[str] = []
    counts = {"json": 0, "python": 0, "node": 0, "files_scanned_pii": 0}
    node_bin = shutil.which("node")
    if "node" in checks and not node_bin:
        warnings.append("node binary not found on PATH; skipped Node.js syntax checks")

    bin_exts = {".png", ".jpg", ".jpeg", ".ico", ".svg", ".woff", ".woff2"}

    for pname in targets:
        pdir = installer.REPO_PLUGINS / pname
        if not pdir.is_dir():
            errors.append(f"MISSING_DIR {pname}")
            continue

        # Manifest existence
        if "json" in checks and not (pdir / "plugin.json").is_file():
            errors.append(f"MISSING_MANIFEST plugins/{pname}/plugin.json")

        for fp, rel in installer.iter_plugin_files(pdir):
            full_rel = f"plugins/{pname}/{rel}"
            sfx = fp.suffix.lower()

            if "json" in checks and sfx == ".json":
                counts["json"] += 1
                try:
                    data = json.loads(fp.read_text(encoding="utf-8"))
                    if fp.name == "plugin.json":
                        for req_key in ("name", "version", "description"):
                            if not data.get(req_key):
                                errors.append(f"MANIFEST_FIELD {full_rel}: missing {req_key}")
                        if data.get("license") != "MIT":
                            errors.append(f"LICENSE {full_rel}: expected 'MIT', got {data.get('license')!r}")
                except Exception as exc:
                    errors.append(f"JSON_PARSE {full_rel}: {exc}")

            if "portability" in checks and fp.name in ("mcp_config.json", "hooks.json"):
                raw = fp.read_text(encoding="utf-8", errors="ignore")
                m_np = NON_PORTABLE_CFG_RE.search(raw)
                if m_np:
                    errors.append(f"NON_PORTABLE_CFG {full_rel}: {m_np.group(0)}")

            if "python" in checks and sfx in (".py", ".pyw"):
                counts["python"] += 1
                try:
                    src = fp.read_text(encoding="utf-8")
                    compile(src, str(fp), "exec")
                except Exception as exc:
                    errors.append(f"PY_SYNTAX {full_rel}: {exc}")

            if "node" in checks and node_bin and sfx in (".mjs", ".js"):
                counts["node"] += 1
                r = subprocess.run([node_bin, "--check", str(fp)], capture_output=True, text=True, timeout=30)
                if r.returncode != 0:
                    errors.append(f"NODE_SYNTAX {full_rel}: {r.stderr.strip()}")

            if "pii" in checks and sfx not in bin_exts:
                try:
                    if fp.stat().st_size <= 2 * 1024 * 1024:
                        counts["files_scanned_pii"] += 1
                        txt = fp.read_text(encoding="utf-8", errors="ignore")
                        ms = SECRET_VALUE_RE.search(txt)
                        if ms:
                            errors.append(f"SECRET {full_rel}: {ms.group(0)[:16]}...")
                        mp = PII_CONTENT_RE.search(txt)
                        if mp:
                            errors.append(f"PII {full_rel}: {mp.group(0)[:40]}")
                except Exception:
                    pass

    return (len(errors) == 0), {
        "ok": len(errors) == 0,
        "plugins_checked": len(targets),
        "checks": sorted(checks),
        "files_checked": counts,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def tool_plugins_install(args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    plat_arg = str(args.get("platform", "auto")).strip().lower()
    if plat_arg not in ("auto", "darwin", "windows", "linux"):
        return False, {"ok": False, "error": "invalid_platform", "allowed": ["auto", "darwin", "windows", "linux"]}
    target_os = installer.detect_platform(plat_arg)
    custom_dir = args.get("target_dir")
    tdir = default_target_dir(custom_dir)
    try:
        installer.check_target_dir(tdir)
    except ValueError as exc:
        return False, {"ok": False, "error": "target_dir_in_repo", "detail": str(exc)}
    dry_run = bool(args.get("dry_run", False))
    prune_extras = bool(args.get("prune_extras", False))
    enable_req = bool(args.get("enable", True))
    enable_plugins = enable_req and not custom_dir

    explicit = _parse_plugin_list_arg(args.get("plugins"))
    if explicit:
        ok, unknown = _validate_plugin_names(explicit)
        if not ok:
            return False, {"ok": False, "error": "unknown_plugins", "unknown": unknown}
        selected = explicit
    else:
        selected = installer.select_plugins(target_os, None)

    bins = installer.resolve_bins(target_os, tdir, home_dir=effective_home())
    try:
        gcfg = installer.load_gemini_config(gemini_config_path()) if enable_plugins else {}
    except ValueError as exc:
        return False, {"ok": False, "error": "config_unreadable", "detail": str(exc)}
    gcfg.setdefault("plugins", {})

    results: List[Dict[str, Any]] = []
    for pname in selected:
        src = installer.REPO_PLUGINS / pname
        if not src.is_dir():
            results.append({"name": pname, "status": "skipped_missing", "files": 0})
            continue
        dst = tdir / pname
        res = installer.install_plugin(pname, dst, target_os, bins, dry_run=dry_run, prune_extras=prune_extras)
        if enable_plugins:
            existing = gcfg["plugins"].get(pname)
            gcfg["plugins"][pname] = {**(existing if isinstance(existing, dict) else {}), "enabled": True}
        results.append(
            {
                "name": pname,
                "status": "would_install" if dry_run else "installed",
                "files": res["files"],
                "destination": str(dst),
                "enabled": enable_plugins,
                "pruned": res["pruned"],
                "kept_untracked": res["kept_untracked"],
            }
        )

    if enable_plugins and not dry_run:
        _save_gemini_config(gcfg)

    payload = {
        "ok": True,
        "dry_run": dry_run,
        "platform": target_os,
        "target_dir": str(tdir),
        "config_updated": bool(enable_plugins and not dry_run),
        "resolved_bins": {k: bins[k] for k in ("py", "node", "npx", "home", "plugins_dir")},
        "installed_count": sum(1 for r in results if r["status"] in ("installed", "would_install")),
        "results": results,
        "orphans": installer.find_orphans(tdir, set(gcfg.get("plugins") or {}) if enable_plugins else None),
    }
    if not dry_run:
        EVENT_BUS.publish("plugins_installed", {"plugins": [r["name"] for r in results], "platform": target_os})
    return True, payload


def tool_plugins_uninstall(args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    explicit = _parse_plugin_list_arg(args.get("plugins"))
    if not explicit:
        return False, {"ok": False, "error": "missing_plugins", "hint": "Provide a non-empty list of plugin names to uninstall."}
    custom_dir = args.get("target_dir")
    tdir = default_target_dir(custom_dir)
    try:
        installer.check_target_dir(tdir)
    except ValueError as exc:
        return False, {"ok": False, "error": "target_dir_in_repo", "detail": str(exc)}
    # Catalog plugins, retired plugins and directories carrying an install manifest; anything else
    # (including path-like names) is refused before touching the filesystem.
    unknown = [p for p in explicit if not installer.removable_plugin(p, tdir)]
    if unknown:
        return False, {"ok": False, "error": "unknown_plugins", "unknown": unknown, "retired": list(installer.RETIRED_PLUGINS)}
    dry_run = bool(args.get("dry_run", False))

    edit_config = not custom_dir and not dry_run
    try:
        gcfg = installer.load_gemini_config(gemini_config_path()) if edit_config else {}
    except ValueError as exc:
        return False, {"ok": False, "error": "config_unreadable", "detail": str(exc)}

    purge = bool(args.get("purge", False))
    kept: Dict[str, List[str]] = {}
    removed: List[str] = []
    skipped: List[str] = []
    for pname in explicit:
        dst = tdir / pname
        if not dst.exists():
            skipped.append(pname)
            continue
        left = installer.uninstall_plugin(dst, dry_run=dry_run, purge=purge)
        if left:
            kept[pname] = left
        removed.append(pname)

    config_updated = False
    if gcfg:
        p_map = gcfg.get("plugins")
        if isinstance(p_map, dict):
            changed = False
            for pname in explicit:
                if pname in p_map:
                    p_map.pop(pname, None)
                    changed = True
            if changed:
                _save_gemini_config(gcfg)
                config_updated = True

    payload = {
        "ok": True,
        "dry_run": dry_run,
        "target_dir": str(tdir),
        "config_updated": config_updated,
        "removed_count": len(removed),
        "removed": removed,
        "skipped": skipped,
        "kept_user_files": kept,
    }
    if not dry_run and removed:
        EVENT_BUS.publish("plugins_uninstalled", {"plugins": removed})
    return True, payload


def _merge_env_content(existing: str, updates: Dict[str, Any]) -> str:
    lines = existing.splitlines() if existing else []
    remaining = {str(k): str(v) for k, v in updates.items()}
    out: List[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            k = line.split("=", 1)[0].strip()
            if k in remaining:
                val = remaining.pop(k).replace('"', '\\"')
                out.append(f'{k}="{val}"')
                continue
        out.append(line)
    for k, v in remaining.items():
        val = v.replace('"', '\\"')
        out.append(f'{k}="{val}"')
    return "\n".join(out) + "\n"


def _deep_merge(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def tool_plugins_configure(args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    pname = str(args.get("plugin", "")).strip()
    if not pname or pname not in installer.ALL_PLUGINS:
        return False, {"ok": False, "error": "unknown_plugin", "plugin": pname}

    action = str(args.get("action", "inspect")).strip().lower()
    if action not in ("inspect", "scaffold", "update"):
        return False, {"ok": False, "error": "invalid_action", "allowed": ["inspect", "scaffold", "update"]}

    overwrite = bool(args.get("overwrite", False))
    allow_secrets = bool(args.get("allow_secrets", False))
    dry_run = bool(args.get("dry_run", False))
    values = args.get("values")

    spec = _resolve_plugin_config_spec(pname)
    target: Path = spec["target_path"]
    ex_path: Optional[Path] = spec["example_path"]
    fmt: str = spec["format"]

    if action == "inspect":
        cur_preview: Any = None
        if target.is_file():
            raw = target.read_text(encoding="utf-8", errors="ignore")
            if fmt == "json":
                try:
                    cur_preview = redact_secrets(json.loads(raw))
                except Exception:
                    cur_preview = "<invalid_json>"
            else:
                cur_preview = redact_env_text(raw)
        return True, {
            "ok": True,
            "plugin": pname,
            "action": "inspect",
            "format": fmt,
            "example_template": spec["example_rel"],
            "target_path": str(target),
            "target_exists": target.is_file(),
            "current_config_redacted": cur_preview,
        }

    if values is not None and not isinstance(values, dict):
        return False, {"ok": False, "error": "invalid_values", "hint": "'values' must be a JSON object."}

    if values and not allow_secrets:
        flagged = detect_secret_inputs(values)
        if flagged:
            return False, {
                "ok": False,
                "error": "secret_value_blocked",
                "flagged": flagged,
                "hint": (
                    "Raw secrets/tokens are rejected by default in plugins_configure. "
                    "Prefer environment variables or 1Password CLI (op://...), or pass allow_secrets=true "
                    "only after explicit user confirmation."
                ),
            }

    if action == "scaffold":
        if target.is_file() and not overwrite and not values:
            return False, {
                "ok": False,
                "error": "config_already_exists",
                "target_path": str(target),
                "hint": "Pass overwrite=true to reset from example template, or use action='update' to merge values.",
            }
        if ex_path and ex_path.is_file():
            base_text = ex_path.read_text(encoding="utf-8")
        else:
            base_text = "{}\n" if fmt == "json" else f"# {pname} configuration\n"

        if fmt == "json":
            data = json.loads(base_text)
            if isinstance(data, dict) and values:
                data = _deep_merge(data, values)
            final_text = json.dumps(data, indent=2) + "\n"
            preview = redact_secrets(data)
        else:
            final_text = _merge_env_content(base_text, values) if values else base_text
            preview = redact_env_text(final_text)

        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_text(final_text, encoding="utf-8")
            if os.name != "nt":
                os.chmod(tmp, 0o600)
            tmp.replace(target)
            EVENT_BUS.publish("plugin_configured", {"plugin": pname, "action": "scaffold", "target_path": str(target)})

        return True, {
            "ok": True,
            "plugin": pname,
            "action": "scaffold",
            "dry_run": dry_run,
            "format": fmt,
            "from_template": spec["example_rel"],
            "target_path": str(target),
            "config_redacted": preview,
        }

    # action == "update"
    if not values:
        return False, {"ok": False, "error": "missing_values", "hint": "Provide a 'values' object to merge."}

    if target.is_file():
        existing_text = target.read_text(encoding="utf-8")
    elif ex_path and ex_path.is_file():
        existing_text = ex_path.read_text(encoding="utf-8")
    else:
        existing_text = "{}\n" if fmt == "json" else ""

    if fmt == "json":
        try:
            cur_obj = json.loads(existing_text) if existing_text.strip() else {}
        except Exception as exc:
            return False, {"ok": False, "error": "existing_config_invalid_json", "detail": str(exc)}
        if not isinstance(cur_obj, dict):
            return False, {"ok": False, "error": "existing_config_not_object"}
        merged = _deep_merge(cur_obj, values)
        final_text = json.dumps(merged, indent=2) + "\n"
        preview = redact_secrets(merged)
    else:
        final_text = _merge_env_content(existing_text, values)
        preview = redact_env_text(final_text)

    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(final_text, encoding="utf-8")
        if os.name != "nt":
            os.chmod(tmp, 0o600)
        tmp.replace(target)
        EVENT_BUS.publish("plugin_configured", {"plugin": pname, "action": "update", "target_path": str(target)})

    return True, {
        "ok": True,
        "plugin": pname,
        "action": "update",
        "dry_run": dry_run,
        "format": fmt,
        "target_path": str(target),
        "updated_keys": sorted(values.keys()),
        "config_redacted": preview,
    }


# ---------------------------------------------------------------------------
# MCP Tools, Resources, Prompts & OpenAPI Specifications
# ---------------------------------------------------------------------------

def _tool_spec(
    name: str,
    title: str,
    description: str,
    properties: Dict[str, Any],
    required: Optional[List[str]] = None,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = True,
) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return {
        "name": name,
        "title": title,
        "description": description,
        "inputSchema": schema,
        "annotations": {
            "title": title,
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
            "openWorldHint": False,
        },
    }


TOOLS_SPEC: List[Dict[str, Any]] = [
    _tool_spec(
        "plugins_list",
        "List Antigravity Plugins",
        "List all 13 Antigravity plugins with platform compatibility, MCP server/tool/skill/agent/hook counts, and live install & sync status.",
        {
            "platform": {"type": "string", "enum": ["all", "auto", "darwin", "windows", "linux"], "description": "Filter by target OS compatibility (default: all)."},
            "category": {"type": "string", "enum": ["portable", "macos", "windows"], "description": "Optional platform group filter."},
            "installed_only": {"type": "boolean", "description": "Return only plugins currently installed locally."},
        },
        read_only=True,
    ),
    _tool_spec(
        "plugins_search",
        "Search Plugins, Skills, Rules & Tools",
        "Full-text ranked search across all 13 plugins' manifests, READMEs, skills, rules, subagents, MCP configs, and tool definitions.",
        {
            "query": {"type": "string", "description": "Search keywords or phrase (e.g., 'sonos', 'tailscale', 'ccpa', 'clipboard')."},
            "scope": {"type": "string", "enum": ["all", "readme", "skills", "rules", "mcp", "tools"], "description": "Restrict search scope (default: all)."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Max results to return (default: 15)."},
        },
        required=["query"],
        read_only=True,
    ),
    _tool_spec(
        "plugins_inspect",
        "Inspect a Plugin in Detail",
        "Return full manifest, install state, MCP servers & tool names, skills, subagents, rules, hooks, environment variables, and example/live config metadata (secrets redacted).",
        {
            "plugin": {"type": "string", "description": "Exact plugin directory name (e.g., 'sonos-bridge', 'life-os')."},
            "include_readme": {"type": "boolean", "description": "Include plugin README.md excerpt (default: false)."},
        },
        required=["plugin"],
        read_only=True,
    ),
    _tool_spec(
        "plugins_status",
        "Check Installed vs Repo Sync Status",
        "Compare repository plugins against installed plugins in ~/.gemini/config/plugins (SHA-256 after OS path normalization; '+' missing, '~' changed, '-' stale file no longer shipped) and enabled state in ~/.gemini/config/config.json. A full status also lists orphaned (retired or off-catalog) plugin directories.",
        {
            "platform": {"type": "string", "enum": ["auto", "darwin", "windows", "linux", "all"], "description": "Target platform normalization (default: auto)."},
            "plugins": {"type": "array", "items": {"type": "string"}, "description": "Optional subset of plugin names to check."},
            "target_dir": {"type": "string", "description": "Optional custom plugins directory to compare against."},
        },
        read_only=True,
    ),
    _tool_spec(
        "plugins_validate",
        "Validate Plugin Schemas, Syntax & Hygiene",
        "Validate JSON manifests (MIT license), portability (no hardcoded user paths), Python syntax, Node.js syntax, and PII/secret hygiene across one or all plugins.",
        {
            "plugins": {"type": "array", "items": {"type": "string"}, "description": "Optional subset of plugins to validate (omit to validate all 16)."},
            "checks": {
                "type": "array",
                "items": {"type": "string", "enum": ["json", "python", "node", "pii", "portability"]},
                "description": "Checks to run (default: all 5).",
            },
        },
        read_only=True,
    ),
    _tool_spec(
        "plugins_install",
        "Install & Enable Antigravity Plugins",
        "Install selected or all OS-compatible plugins with automatic $HOME/python3/node/npx path resolution in mcp_config.json and hooks.json, optionally enabling them in config.json.",
        {
            "plugins": {"type": "array", "items": {"type": "string"}, "description": "Plugin names to install (omit for all OS-compatible plugins)."},
            "platform": {"type": "string", "enum": ["auto", "darwin", "windows", "linux"], "description": "Target OS normalization (default: auto)."},
            "target_dir": {"type": "string", "description": "Optional custom target directory (skips ~/.gemini/config/config.json edits)."},
            "enable": {"type": "boolean", "description": "Enable installed plugins in ~/.gemini/config/config.json (default: true)."},
            "dry_run": {"type": "boolean", "description": "Preview files and resolved paths without writing to disk (default: false)."},
            "prune_extras": {"type": "boolean", "description": "Also delete installed files the repo does not ship that no install manifest accounts for (cleanup for installs made before manifests existed; default: false). Files a previous manifest lists are always pruned."},
        },
        read_only=False,
        destructive=False,
        idempotent=True,
    ),
    _tool_spec(
        "plugins_uninstall",
        "Uninstall & Disable Antigravity Plugins",
        "Remove installed plugins and disable them in ~/.gemini/config/config.json (supports dry_run preview). Files the user added or changed stay and are listed in kept_user_files. Accepts catalog plugins, retired plugins and installer-created directories reported as orphans by plugins_status.",
        {
            "plugins": {"type": "array", "items": {"type": "string"}, "description": "Required list of plugin names to uninstall (catalog, retired, or orphan names from plugins_status)."},
            "target_dir": {"type": "string", "description": "Optional custom installation directory."},
            "dry_run": {"type": "boolean", "description": "Preview removals without deleting files (default: false)."},
            "purge": {"type": "boolean", "description": "Also delete files the user added or changed, such as databases and config.json (default: false; ask the user first)."},
        },
        required=["plugins"],
        read_only=False,
        destructive=True,
        idempotent=True,
    ),
    _tool_spec(
        "plugins_configure",
        "Inspect, Scaffold, or Update Plugin Config",
        "Inspect (with automatic secret redaction), scaffold from *.example.*, or merge non-secret settings into a plugin's local config file. Blocks raw secrets/tokens unless allow_secrets=true.",
        {
            "plugin": {"type": "string", "description": "Plugin name to configure."},
            "action": {"type": "string", "enum": ["inspect", "scaffold", "update"], "description": "Operation to perform (default: inspect)."},
            "values": {"type": "object", "description": "Non-secret key/value settings to merge (JSON object for .json configs or key/value map for .env configs)."},
            "overwrite": {"type": "boolean", "description": "For scaffold: overwrite an existing config file (default: false)."},
            "allow_secrets": {"type": "boolean", "description": "Safety override: allow writing secret/token keys or values (default: false; require explicit user confirmation)."},
            "dry_run": {"type": "boolean", "description": "Preview resulting sanitized config without writing to disk (default: false)."},
        },
        required=["plugin"],
        read_only=False,
        destructive=False,
        idempotent=True,
    ),
]

TOOL_HANDLERS = {
    "plugins_list": tool_plugins_list,
    "plugins_search": tool_plugins_search,
    "plugins_inspect": tool_plugins_inspect,
    "plugins_status": tool_plugins_status,
    "plugins_validate": tool_plugins_validate,
    "plugins_install": tool_plugins_install,
    "plugins_uninstall": tool_plugins_uninstall,
    "plugins_configure": tool_plugins_configure,
}

RESOURCES_SPEC: List[Dict[str, Any]] = [
    {
        "uri": "agy-plugins://catalog",
        "name": "Antigravity Plugins Catalog",
        "description": "Complete 13-plugin catalog with platform groups, tool/skill/agent/hook counts, and live install states.",
        "mimeType": "application/json",
    },
    {
        "uri": "agy-plugins://status",
        "name": "Installed Plugin Sync Status",
        "description": "Live comparison between repository plugins and ~/.gemini/config/plugins + config.json.",
        "mimeType": "application/json",
    },
    {
        "uri": "agy-plugins://health",
        "name": "Plugin Manager Health & Guardrails",
        "description": "Host platform, resolved python/node/npx binaries, repo paths, and active security guardrails (secrets redacted).",
        "mimeType": "application/json",
    },
]

PROMPTS_SPEC: List[Dict[str, Any]] = [
    {
        "name": "recommend-plugins",
        "description": "Recommend the best subset of Antigravity plugins for a user's OS and goals.",
        "arguments": [
            {"name": "use_case", "description": "User's workflow goal (e.g., 'macOS developer productivity', 'privacy & email triage', 'multi-PC mesh').", "required": False}
        ],
    },
    {
        "name": "install-workstation-suite",
        "description": "Safely preview, install OS-compatible Antigravity plugins, verify sync status, and scaffold non-secret configs.",
        "arguments": [
            {"name": "platform", "description": "Target platform: auto, darwin, windows, or linux.", "required": False}
        ],
    },
    {
        "name": "audit-plugin-hygiene",
        "description": "Audit JSON manifests, Python/Node syntax, portability, and zero-PII/secret hygiene across one or all plugins.",
        "arguments": [
            {"name": "plugin", "description": "Optional single plugin name to audit (omit for all 13 plugins).", "required": False}
        ],
    },
]


def build_health_snapshot() -> Dict[str, Any]:
    host_os = installer.detect_platform("auto")
    tdir = default_target_dir()
    bins = installer.resolve_bins(host_os, tdir, home_dir=effective_home())
    _, status_data = tool_plugins_status({"platform": "auto"})
    return {
        "ok": True,
        "server": {"name": SERVER_NAME, "version": SERVER_VERSION},
        "host_platform": host_os,
        "python_version": sys.version.split()[0],
        "repo_root": str(REPO_ROOT),
        "plugin_count": len(installer.ALL_PLUGINS),
        "target_dir": str(tdir),
        "gemini_config_path": str(gemini_config_path()),
        "resolved_bins": {k: bins[k] for k in ("py", "node", "npx")},
        "guardrails": {
            "agent_mcp_enabled": is_agent_mcp_enabled(),
            "remote_token_configured": bool(configured_remote_token()),
            "secret_rejection_default": True,
            "browser_origin_blocked": True,
        },
        "install_summary": status_data.get("summary", {}),
    }


def read_resource(uri: str) -> Tuple[bool, Dict[str, Any]]:
    if uri == "agy-plugins://catalog":
        return tool_plugins_list({"platform": "all"})
    if uri == "agy-plugins://status":
        return tool_plugins_status({"platform": "auto"})
    if uri == "agy-plugins://health":
        return True, build_health_snapshot()
    return False, {"ok": False, "error": "unknown_resource", "uri": uri, "available": [r["uri"] for r in RESOURCES_SPEC]}


def render_prompt(name: str, arguments: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    if name == "recommend-plugins":
        use_case = str(arguments.get("use_case", "general productivity and agentic workflows")).strip()
        return True, {
            "description": "Recommend Antigravity plugins tailored to the host OS and use case.",
            "messages": [
                {
                    "role": "user",
                    "content": {
                        "type": "text",
                        "text": (
                            f"Recommend the best Antigravity plugins for this goal: {use_case}.\n"
                            "1. Call `plugins_list(platform='auto')` to detect host OS compatibility and see what is already installed.\n"
                            "2. Call `plugins_search` with key terms from the goal.\n"
                            "3. Call `plugins_inspect` on the top candidates to verify prerequisites, env vars, and example configs.\n"
                            "4. Present a concise recommendation table and offer a `plugins_install(dry_run=true)` command."
                        ),
                    },
                }
            ],
        }
    if name == "install-workstation-suite":
        plat = str(arguments.get("platform", "auto")).strip()
        return True, {
            "description": "Preview, install, verify, and configure Antigravity plugins safely.",
            "messages": [
                {
                    "role": "user",
                    "content": {
                        "type": "text",
                        "text": (
                            f"Install the OS-compatible Antigravity plugin suite for platform='{plat}':\n"
                            "1. Check current state with `plugins_status(platform=...)`.\n"
                            "2. Preview installation with `plugins_install(platform=..., dry_run=true)` and confirm resolved python/node/npx binaries.\n"
                            "3. Run `plugins_install(platform=..., dry_run=false)`.\n"
                            "4. Re-check `plugins_status` to confirm 0 drifted/not_installed.\n"
                            "5. For any installed plugins that ship example configs, offer `plugins_configure(action='scaffold', dry_run=true)` (never writing raw secrets)."
                        ),
                    },
                }
            ],
        }
    if name == "audit-plugin-hygiene":
        plugin = str(arguments.get("plugin", "")).strip()
        scope_text = f"plugin '{plugin}'" if plugin else "all 13 plugins"
        call_hint = f"plugins_validate(plugins=['{plugin}'])" if plugin else "plugins_validate()"
        return True, {
            "description": "Audit manifest validity, syntax, portability, and zero-PII hygiene.",
            "messages": [
                {
                    "role": "user",
                    "content": {
                        "type": "text",
                        "text": (
                            f"Run a complete hygiene audit across {scope_text}:\n"
                            f"1. Call `{call_hint}` to check JSON/MIT manifests, portability, Python/Node syntax, and secret/PII hygiene.\n"
                            "2. Call `plugins_status` to verify local sync integrity.\n"
                            "3. Summarize counts, any errors/warnings, and concrete remediation steps."
                        ),
                    },
                }
            ],
        }
    return False, {"ok": False, "error": "unknown_prompt", "name": name}


def build_agent_manifest(base_url: str) -> Dict[str, Any]:
    return {
        "name": SERVER_NAME,
        "version": SERVER_VERSION,
        "description": "AI-native MCP, REST, OpenAPI 3.1, and SSE management server for the 13 cross-platform Antigravity Plugins.",
        "license": "MIT",
        "repository": "https://github.com/mischa-thisness/antigravity-plugins",
        "endpoints": {
            "mcp": f"{base_url}/mcp",
            "openapi": f"{base_url}/openapi.json",
            "status": f"{base_url}/api/v1/status",
            "plugins": f"{base_url}/api/v1/plugins",
            "events_sse": f"{base_url}/api/v1/events",
        },
        "transports": ["streamable-http", "stdio", "rest-v1", "sse"],
        "protocol_versions": sorted(SUPPORTED_PROTOCOLS),
        "tools": [t["name"] for t in TOOLS_SPEC],
        "resources": [r["uri"] for r in RESOURCES_SPEC],
        "prompts": [p["name"] for p in PROMPTS_SPEC],
        "security": {
            "loopback_only_default": True,
            "browser_origin_blocked": True,
            "optional_bearer_auth": True,
            "secret_redaction": True,
            "secret_write_blocked_by_default": True,
        },
    }


def build_openapi_spec(base_url: str) -> Dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Antigravity Plugins Management API",
            "version": SERVER_VERSION,
            "description": "Self-hosted loopback MCP, REST v1, and SSE management server for the 13 cross-platform Google Antigravity plugins.",
            "license": {"name": "MIT"},
        },
        "servers": [{"url": base_url}],
        "paths": {
            "/mcp": {
                "post": {
                    "summary": "Streamable HTTP MCP JSON-RPC 2.0 endpoint",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object"}}}},
                    "responses": {"200": {"description": "JSON-RPC 2.0 response"}, "202": {"description": "Notification accepted"}},
                }
            },
            "/.well-known/agent.json": {
                "get": {"summary": "AI Agent Discovery Manifest", "responses": {"200": {"description": "Agent manifest JSON"}}}
            },
            "/openapi.json": {
                "get": {"summary": "OpenAPI 3.1.0 Schema", "responses": {"200": {"description": "OpenAPI schema JSON"}}}
            },
            "/api/v1/status": {
                "get": {"summary": "Installed vs repo sync status and runtime health", "responses": {"200": {"description": "Status JSON"}}}
            },
            "/api/v1/plugins": {
                "get": {
                    "summary": "List all 13 Antigravity plugins",
                    "parameters": [
                        {"name": "platform", "in": "query", "schema": {"type": "string", "enum": ["all", "auto", "darwin", "windows", "linux"]}},
                        {"name": "category", "in": "query", "schema": {"type": "string", "enum": ["portable", "macos", "windows"]}},
                        {"name": "installed_only", "in": "query", "schema": {"type": "boolean"}},
                    ],
                    "responses": {"200": {"description": "Catalog list JSON"}},
                }
            },
            "/api/v1/plugins/{name}": {
                "get": {
                    "summary": "Inspect a single plugin in detail",
                    "parameters": [
                        {"name": "name", "in": "path", "required": True, "schema": {"type": "string"}},
                        {"name": "include_readme", "in": "query", "schema": {"type": "boolean"}},
                    ],
                    "responses": {"200": {"description": "Plugin details JSON"}, "404": {"description": "Unknown plugin"}},
                }
            },
            "/api/v1/search": {
                "get": {
                    "summary": "Full-text search across plugins, skills, rules, and MCP tools",
                    "parameters": [
                        {"name": "q", "in": "query", "required": True, "schema": {"type": "string"}},
                        {"name": "scope", "in": "query", "schema": {"type": "string", "enum": ["all", "readme", "skills", "rules", "mcp", "tools"]}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                    ],
                    "responses": {"200": {"description": "Ranked search results JSON"}},
                }
            },
            "/api/v1/validate": {
                "get": {
                    "summary": "Validate JSON manifests, syntax, portability, and PII/secret hygiene",
                    "parameters": [
                        {"name": "plugins", "in": "query", "schema": {"type": "string", "description": "Comma-separated plugin names"}}
                    ],
                    "responses": {"200": {"description": "Validation report JSON"}},
                }
            },
            "/api/v1/install": {
                "post": {
                    "summary": "Install and enable Antigravity plugins (supports dry_run)",
                    "requestBody": {"content": {"application/json": {"schema": TOOLS_SPEC[5]["inputSchema"]}}},
                    "responses": {"200": {"description": "Installation result JSON"}},
                }
            },
            "/api/v1/uninstall": {
                "post": {
                    "summary": "Uninstall and disable Antigravity plugins (supports dry_run)",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": TOOLS_SPEC[6]["inputSchema"]}}},
                    "responses": {"200": {"description": "Uninstall result JSON"}},
                }
            },
            "/api/v1/configure": {
                "post": {
                    "summary": "Inspect, scaffold, or update non-secret plugin configuration",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": TOOLS_SPEC[7]["inputSchema"]}}},
                    "responses": {"200": {"description": "Configuration result JSON"}},
                }
            },
            "/api/v1/tool/{tool_name}": {
                "post": {
                    "summary": "Invoke any MCP tool directly over REST",
                    "parameters": [{"name": "tool_name", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "requestBody": {"content": {"application/json": {"schema": {"type": "object"}}}},
                    "responses": {"200": {"description": "Tool result JSON"}},
                }
            },
            "/api/v1/events": {
                "get": {
                    "summary": "Real-time Server-Sent Events (SSE) stream of plugin lifecycle updates",
                    "responses": {"200": {"description": "text/event-stream"}},
                }
            },
        },
    }


# ---------------------------------------------------------------------------
# MCP JSON-RPC 2.0 Dispatcher
# ---------------------------------------------------------------------------

def handle_rpc(req: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(req, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    method = str(req.get("method", ""))
    if "id" not in req or method.startswith("notifications/"):
        return None
    rid = req["id"]
    params = req.get("params") or {}
    if not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Invalid params"}}

    if method == "initialize":
        ver = str(params.get("protocolVersion", "2025-11-25"))
        negotiated = ver if ver in SUPPORTED_PROTOCOLS else "2025-11-25"
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                    "prompts": {"listChanged": False},
                },
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": (
                    "Manage the 13 cross-platform Google Antigravity plugins. "
                    "Use plugins_list / plugins_search / plugins_inspect to explore, plugins_status and "
                    "plugins_validate to audit, and plugins_install / plugins_uninstall / plugins_configure "
                    "(with dry_run previews and automatic secret protection) to manage installations."
                ),
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS_SPEC}}

    if method == "tools/call":
        tname = str(params.get("name", ""))
        targs = params.get("arguments") or {}
        if not isinstance(targs, dict):
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "arguments must be an object"}}
        handler = TOOL_HANDLERS.get(tname)
        if not handler:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Unknown tool: {tname}"}}
        try:
            ok, payload = handler(targs)
        except Exception as exc:
            ok, payload = False, {"ok": False, "error": "internal_tool_error", "detail": str(exc)}
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload,
                "isError": not ok,
            },
        }

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"resources": RESOURCES_SPEC}}

    if method == "resources/read":
        uri = str(params.get("uri", ""))
        ok, data = read_resource(uri)
        if not ok:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Resource not found: {uri}"}}
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(data, indent=2),
                    }
                ]
            },
        }

    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"prompts": PROMPTS_SPEC}}

    if method == "prompts/get":
        pname = str(params.get("name", ""))
        pargs = params.get("arguments") or {}
        ok, prompt_res = render_prompt(pname, pargs if isinstance(pargs, dict) else {})
        if not ok:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Prompt not found: {pname}"}}
        return {"jsonrpc": "2.0", "id": rid, "result": prompt_res}

    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


# ---------------------------------------------------------------------------
# Streamable HTTP MCP + REST API v1 + OpenAPI 3.1 + Live SSE Server
# ---------------------------------------------------------------------------

class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class PluginsHTTPHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Emit concise stderr logs only when AGY_PLUGINS_DEBUG=1
        if os.environ.get("AGY_PLUGINS_DEBUG") == "1":
            sys.stderr.write(f"[agy-plugins-http] {self.address_string()} - {format % args}\n")

    def _base_url(self) -> str:
        host_hdr = self.headers.get("Host") or f"{self.server.server_address[0]}:{self.server.server_address[1]}"
        return f"http://{host_hdr}"

    def _send_json(self, code: int, obj: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
        raw = (json.dumps(obj, indent=2) + "\n").encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _check_security(self) -> bool:
        # 1. Always reject browser Origin headers (CSRF & DNS-rebinding defense)
        if self.headers.get("Origin") is not None:
            self._send_json(403, {"ok": False, "error": "browser_origin_forbidden"})
            return False

        # 2. Check master kill switch
        if not is_agent_mcp_enabled():
            self._send_json(503, {"ok": False, "error": "agent_mcp_disabled"})
            return False

        # 3. Auth & loopback enforcement
        token = configured_remote_token()
        client_ip = str(self.client_address[0])
        is_loopback = client_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        if token:
            auth = self.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                self._send_json(401, {"ok": False, "error": "unauthorized", "hint": "Provide Authorization: Bearer <token>"})
                return False
            supplied = auth[7:].strip()
            if not hmac.compare_digest(supplied.encode("utf-8"), token.encode("utf-8")):
                self._send_json(401, {"ok": False, "error": "invalid_token"})
                return False
        else:
            if not is_loopback:
                self._send_json(403, {"ok": False, "error": "loopback_only", "hint": "Set AGY_PLUGINS_TOKEN for remote access."})
                return False
            # DNS-rebinding Host header check on loopback-only mode
            host_hdr = (self.headers.get("Host") or "").split(":")[0].lower()
            if host_hdr and host_hdr not in ("127.0.0.1", "localhost", "[::1]", "::1"):
                self._send_json(403, {"ok": False, "error": "invalid_host_header"})
                return False

        return True

    def _read_json_body(self) -> Tuple[bool, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return False, {"ok": False, "error": "invalid_content_length"}
        if length > 4 * 1024 * 1024:
            return False, {"ok": False, "error": "payload_too_large"}
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            return True, json.loads(raw.decode("utf-8"))
        except Exception as exc:
            return False, {"ok": False, "error": "invalid_json", "detail": str(exc)}

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_security():
            return

        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)

        def q1(key: str, default: str = "") -> str:
            vals = qs.get(key)
            return vals[0] if vals else default

        if path == "/.well-known/agent.json":
            self._send_json(200, build_agent_manifest(self._base_url()))
            return

        if path == "/openapi.json":
            self._send_json(200, build_openapi_spec(self._base_url()))
            return

        if path == "/mcp":
            self._send_json(405, {"ok": False, "error": "method_not_allowed", "hint": "Use POST /mcp for Streamable HTTP MCP JSON-RPC 2.0."}, {"Allow": "POST"})
            return

        if path in ("/", "/api/v1/health"):
            self._send_json(200, build_health_snapshot())
            return

        if path == "/api/v1/status":
            ok, data = tool_plugins_status(
                {
                    "platform": q1("platform", "auto"),
                    "plugins": q1("plugins") or None,
                }
            )
            data["health"] = {
                "server": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "guardrails": {
                    "agent_mcp_enabled": is_agent_mcp_enabled(),
                    "remote_token_configured": bool(configured_remote_token()),
                },
            }
            self._send_json(200 if ok else 400, data)
            return

        if path == "/api/v1/plugins":
            ok, data = tool_plugins_list(
                {
                    "platform": q1("platform", "all"),
                    "category": q1("category", ""),
                    "installed_only": q1("installed_only", "").lower() in ("1", "true", "yes"),
                }
            )
            self._send_json(200 if ok else 400, data)
            return

        if path.startswith("/api/v1/plugins/"):
            pname = urllib.parse.unquote(path[len("/api/v1/plugins/"):])
            ok, data = tool_plugins_inspect(
                {
                    "plugin": pname,
                    "include_readme": q1("include_readme", "").lower() in ("1", "true", "yes"),
                }
            )
            self._send_json(200 if ok else 404, data)
            return

        if path == "/api/v1/search":
            ok, data = tool_plugins_search(
                {
                    "query": q1("q") or q1("query"),
                    "scope": q1("scope", "all"),
                    "limit": int(q1("limit", "15")) if q1("limit", "15").isdigit() else 15,
                }
            )
            self._send_json(200 if ok else 400, data)
            return

        if path == "/api/v1/validate":
            ok, data = tool_plugins_validate({"plugins": q1("plugins") or None})
            self._send_json(200, data)
            return

        if path == "/api/v1/events":
            self._serve_sse()
            return

        self._send_json(404, {"ok": False, "error": "not_found", "path": path})

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_security():
            return

        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"

        ok_body, body = self._read_json_body()
        if not ok_body:
            self._send_json(400, body)
            return

        if path == "/mcp":
            if isinstance(body, list):
                responses = [r for r in (handle_rpc(item) for item in body) if r is not None]
                if not responses:
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                self._send_json(200, responses, {"MCP-Protocol-Version": "2025-11-25"})
                return
            resp = handle_rpc(body)
            if resp is None:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            ver = "2025-11-25"
            if isinstance(resp.get("result"), dict) and "protocolVersion" in resp["result"]:
                ver = str(resp["result"]["protocolVersion"])
            self._send_json(200, resp, {"MCP-Protocol-Version": ver})
            return

        if not isinstance(body, dict):
            self._send_json(400, {"ok": False, "error": "body_must_be_object"})
            return

        direct = {
            "/api/v1/install": tool_plugins_install,
            "/api/v1/uninstall": tool_plugins_uninstall,
            "/api/v1/configure": tool_plugins_configure,
        }
        handler = direct.get(path)
        if handler is None and path.startswith("/api/v1/tool/"):
            tname = urllib.parse.unquote(path[len("/api/v1/tool/"):])
            handler = TOOL_HANDLERS.get(tname)
            if not handler:
                self._send_json(404, {"ok": False, "error": "unknown_tool", "tool": tname})
                return
        if handler:
            try:
                ok, data = handler(body)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": type(exc).__name__, "detail": str(exc)[:500]})
                return
            self._send_json(200 if ok else 400, data)
            return

        self._send_json(404, {"ok": False, "error": "not_found", "path": path})

    def _serve_sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

        def write_event(ev_name: str, data_obj: Any) -> None:
            frame = f"event: {ev_name}\ndata: {json.dumps(data_obj)}\n\n".encode("utf-8")
            self.wfile.write(frame)
            self.wfile.flush()

        q = EVENT_BUS.subscribe()
        try:
            write_event("connected", {"server": SERVER_NAME, "version": SERVER_VERSION})
            write_event("snapshot", build_health_snapshot())
            while True:
                try:
                    evt = q.get(timeout=15.0)
                    write_event(evt["event"], evt)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            EVENT_BUS.unsubscribe(q)


def serve_http(host: str, port: int) -> int:
    if host not in ("127.0.0.1", "localhost", "::1") and not configured_remote_token():
        sys.stderr.write(
            "[antigravity-plugins-mcp] WARNING: Binding to non-loopback host without AGY_PLUGINS_TOKEN; "
            "non-loopback clients will receive 403 until a token is configured.\n"
        )
    server = ThreadingHTTPServer((host, port), PluginsHTTPHandler)
    actual_host, actual_port = server.server_address[:2]
    sys.stderr.write(
        f"[antigravity-plugins-mcp] Listening on http://{actual_host}:{actual_port} "
        f"(/mcp, /openapi.json, /.well-known/agent.json, /api/v1/*, /api/v1/events)\n"
    )
    sys.stderr.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


# ---------------------------------------------------------------------------
# Stdio Transport (with optional AGY_PLUGINS_URL HTTP proxy + local fallback)
# ---------------------------------------------------------------------------

def _proxy_unclear(raw_line: str, base_url: str) -> str:
    try:
        req_id = json.loads(raw_line).get("id")
    except (ValueError, AttributeError):
        req_id = None
    if req_id is None:
        return ""  # a notification gets no reply
    msg = f"No answer from {base_url}. The request may already have been carried out; check plugins_status before trying again."
    return json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": msg}})


def proxy_to_http_mcp(raw_line: str) -> Optional[Tuple[int, str]]:
    base_url = os.environ.get("AGY_PLUGINS_URL", "").strip().rstrip("/")
    if not base_url:
        return None
    token = configured_remote_token()
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base_url}/mcp",
        data=raw_line.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        if e.code in (400, 401, 403, 503):
            return e.code, body
        return None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            return 504, _proxy_unclear(raw_line, base_url)
        return None  # nobody took the request: answer it here
    except Exception:
        # The server may already have done the work (an install, say), so do not run it a second time here.
        return 504, _proxy_unclear(raw_line, base_url)


def serve_stdio() -> int:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        proxied = proxy_to_http_mcp(line)
        if proxied is not None:
            status, body = proxied
            if status == 202 or not body.strip():
                continue
            sys.stdout.write(body.strip() + "\n")
            sys.stdout.flush()
            continue

        try:
            req = json.loads(line)
        except Exception as exc:
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue

        if isinstance(req, list):
            resps = [r for r in (handle_rpc(item) for item in req) if r is not None]
            if resps:
                sys.stdout.write(json.dumps(resps) + "\n")
                sys.stdout.flush()
            continue

        resp = handle_rpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0


# ---------------------------------------------------------------------------
# Client Config Generator & Isolated Self-Test
# ---------------------------------------------------------------------------

def print_client_config(client: str, port: int) -> None:
    script_path = str(Path(__file__).resolve())
    url = f"http://127.0.0.1:{port}/mcp"
    c = client.lower()
    if c == "vscode":
        out: Dict[str, Any] = {"servers": {SERVER_NAME: {"type": "http", "url": url}}}
    elif c in ("stdio", "claude"):
        out = {"mcpServers": {SERVER_NAME: {"command": "python3", "args": [script_path]}}}
    else:
        # http, cursor, antigravity, codex
        out = {"mcpServers": {SERVER_NAME: {"url": url}}}
    print(json.dumps(out, indent=2))


def run_self_test() -> int:
    """Comprehensive isolated self-test using a temporary HOME (never touches real ~/.gemini/config/)."""
    prev_home = os.environ.get("AGY_PLUGINS_HOME")
    prev_tdir = os.environ.get("AGY_PLUGINS_TARGET_DIR")
    prev_cfg = os.environ.get("AGY_PLUGINS_CONFIG_PATH")
    prev_tok = os.environ.get("AGY_PLUGINS_TOKEN")
    prev_en = os.environ.get("AGY_PLUGINS_MCP_ENABLED")

    failures: List[str] = []

    def check(label: str, cond: bool, detail: str = "") -> None:
        status = "PASS" if cond else "FAIL"
        print(f"[{status}] {label}" + (f" — {detail}" if detail else ""))
        if not cond:
            failures.append(f"{label}: {detail}")

    try:
        with tempfile.TemporaryDirectory(prefix="agy-plugins-selftest-") as tmp:
            os.environ["AGY_PLUGINS_HOME"] = tmp
            os.environ.pop("AGY_PLUGINS_TARGET_DIR", None)
            os.environ.pop("AGY_PLUGINS_CONFIG_PATH", None)
            os.environ.pop("AGY_PLUGINS_TOKEN", None)
            os.environ["AGY_PLUGINS_MCP_ENABLED"] = "true"

            # 1. MCP Handshake, ping, notifications, lists
            r_init = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-01-26"}})
            check("MCP initialize (2026-01-26)", bool(r_init and r_init["result"]["protocolVersion"] == "2026-01-26"))

            r_notif = handle_rpc({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            check("MCP notifications/initialized -> None", r_notif is None)

            r_ping = handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
            check("MCP ping", bool(r_ping and r_ping.get("result") == {}))

            r_tools = handle_rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
            t_names = [t["name"] for t in r_tools["result"]["tools"]] if r_tools else []
            check("MCP tools/list (8 tools)", len(t_names) == 8 and "plugins_configure" in t_names, f"tools={t_names}")

            r_res = handle_rpc({"jsonrpc": "2.0", "id": 4, "method": "resources/list", "params": {}})
            check("MCP resources/list (3 resources)", len(r_res["result"]["resources"]) == 3)
            for uri in ("agy-plugins://catalog", "agy-plugins://status", "agy-plugins://health"):
                rr = handle_rpc({"jsonrpc": "2.0", "id": 40, "method": "resources/read", "params": {"uri": uri}})
                check(f"MCP resources/read {uri}", bool(rr and "contents" in rr.get("result", {})))

            r_pr = handle_rpc({"jsonrpc": "2.0", "id": 5, "method": "prompts/list", "params": {}})
            check("MCP prompts/list (3 prompts)", len(r_pr["result"]["prompts"]) == 3)
            for pname in ("recommend-plugins", "install-workstation-suite", "audit-plugin-hygiene"):
                rp = handle_rpc({"jsonrpc": "2.0", "id": 50, "method": "prompts/get", "params": {"name": pname, "arguments": {}}})
                check(f"MCP prompts/get {pname}", bool(rp and "messages" in rp.get("result", {})))

            # 2. All 8 tools against isolated temp HOME
            def call_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
                resp = handle_rpc({"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
                return resp["result"]

            res_list = call_tool("plugins_list", {"platform": "all"})
            sc = res_list["structuredContent"]
            check("Tool plugins_list (13 plugins)", not res_list["isError"] and sc["total_catalog_plugins"] == len(installer.ALL_PLUGINS), f"plugins={sc['total_catalog_plugins']}, tools={sc['totals']['tools']}")

            res_search = call_tool("plugins_search", {"query": "sonos"})
            check("Tool plugins_search ('sonos')", not res_search["isError"] and res_search["structuredContent"]["results"][0]["plugin"] == "sonos-bridge")

            res_insp = call_tool("plugins_inspect", {"plugin": "sonos-bridge"})
            check("Tool plugins_inspect ('sonos-bridge')", not res_insp["isError"] and res_insp["structuredContent"]["manifest"]["name"] == "sonos-bridge")

            res_val = call_tool("plugins_validate", {"plugins": ["command-deck", "sonos-bridge"], "checks": ["json", "python", "pii", "portability"]})
            check("Tool plugins_validate", not res_val["isError"] and res_val["structuredContent"]["error_count"] == 0)

            res_dry = call_tool("plugins_install", {"plugins": ["command-deck"], "dry_run": True})
            check("Tool plugins_install (dry_run)", not res_dry["isError"] and not (Path(tmp) / ".gemini/config/plugins/command-deck").exists())

            res_inst = call_tool("plugins_install", {"plugins": ["command-deck"], "dry_run": False})
            check("Tool plugins_install (live in temp)", not res_inst["isError"] and (Path(tmp) / ".gemini/config/plugins/command-deck/plugin.json").is_file())

            res_st = call_tool("plugins_status", {"plugins": ["command-deck"]})
            st_item = res_st["structuredContent"]["plugins"][0]
            check("Tool plugins_status (in_sync + enabled)", st_item["state"] == "in_sync" and st_item["enabled"] is True)

            res_scaf = call_tool("plugins_configure", {"plugin": "sonos-bridge", "action": "scaffold", "values": {"beam_room": "Studio"}})
            check("Tool plugins_configure (scaffold + update)", not res_scaf["isError"] and (Path(tmp) / ".config/sonos-beam/config.json").is_file())

            # Secret blocking & redaction test (token constructed dynamically so CI hygiene stays clean)
            fake_tok = "ghp_" + "A" * 24
            res_blk = call_tool("plugins_configure", {"plugin": "sonos-bridge", "action": "update", "values": {"api_token": fake_tok}})
            check("Guardrail plugins_configure blocks raw secret", res_blk["isError"] and res_blk["structuredContent"]["error"] == "secret_value_blocked")

            res_allow = call_tool("plugins_configure", {"plugin": "sonos-bridge", "action": "update", "values": {"api_token": fake_tok}, "allow_secrets": True})
            res_read = call_tool("plugins_configure", {"plugin": "sonos-bridge", "action": "inspect"})
            check(
                "Guardrail plugins_configure redacts secrets on read",
                not res_allow["isError"] and res_read["structuredContent"]["current_config_redacted"].get("api_token") == "***REDACTED***",
            )

            res_un = call_tool("plugins_uninstall", {"plugins": ["command-deck"], "dry_run": False})
            check("Tool plugins_uninstall (live in temp)", not res_un["isError"] and not (Path(tmp) / ".gemini/config/plugins/command-deck").exists())

            # 3. Ephemeral Streamable HTTP MCP + REST + OpenAPI + SSE + Origin CSRF test
            srv = ThreadingHTTPServer(("127.0.0.1", 0), PluginsHTTPHandler)
            ephemeral_port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            base = f"http://127.0.0.1:{ephemeral_port}"
            try:
                with urllib.request.urlopen(f"{base}/.well-known/agent.json", timeout=5) as r:
                    ag = json.loads(r.read().decode("utf-8"))
                    check("HTTP GET /.well-known/agent.json", r.status == 200 and r.headers.get("Cache-Control") == "no-store" and len(ag["tools"]) == 8)

                with urllib.request.urlopen(f"{base}/openapi.json", timeout=5) as r:
                    oa = json.loads(r.read().decode("utf-8"))
                    check("HTTP GET /openapi.json (3.1.0)", r.status == 200 and oa.get("openapi") == "3.1.0")

                with urllib.request.urlopen(f"{base}/api/v1/status", timeout=5) as r:
                    st_http = json.loads(r.read().decode("utf-8"))
                    check("HTTP GET /api/v1/status", r.status == 200 and st_http.get("ok") is True)

                req_mcp = urllib.request.Request(
                    f"{base}/mcp",
                    data=json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_mcp, timeout=5) as r:
                    mres = json.loads(r.read().decode("utf-8"))
                    check("HTTP POST /mcp (tools/list)", r.status == 200 and len(mres["result"]["tools"]) == 8)

                # Browser Origin CSRF check -> MUST 403
                req_evil = urllib.request.Request(
                    f"{base}/api/v1/status",
                    headers={"Origin": "https://evil.example"},
                    method="GET",
                )
                got_403 = False
                try:
                    urllib.request.urlopen(req_evil, timeout=5)
                except urllib.error.HTTPError as e:
                    got_403 = e.code == 403
                check("HTTP CSRF Origin: header blocked (403)", got_403)

                # SSE initial stream check
                with urllib.request.urlopen(f"{base}/api/v1/events", timeout=5) as r:
                    first_line = r.readline().decode("utf-8", errors="ignore").strip()
                    check("HTTP GET /api/v1/events (SSE connected)", r.status == 200 and first_line == "event: connected", first_line)

                # Constant-time Bearer token auth check (401 without token, 200 with token)
                os.environ["AGY_PLUGINS_TOKEN"] = "selftest-bearer-value"
                got_401 = False
                try:
                    urllib.request.urlopen(f"{base}/api/v1/status", timeout=5)
                except urllib.error.HTTPError as e:
                    got_401 = e.code == 401
                req_auth = urllib.request.Request(
                    f"{base}/api/v1/status",
                    headers={"Authorization": "Bearer selftest-bearer-value"},
                    method="GET",
                )
                with urllib.request.urlopen(req_auth, timeout=5) as r:
                    auth_ok = r.status == 200
                check("HTTP Bearer auth enforced (401 -> 200)", got_401 and auth_ok)
                os.environ.pop("AGY_PLUGINS_TOKEN", None)

                # Master kill switch check (503 when disabled)
                os.environ["AGY_PLUGINS_MCP_ENABLED"] = "false"
                got_503 = False
                try:
                    urllib.request.urlopen(f"{base}/api/v1/status", timeout=5)
                except urllib.error.HTTPError as e:
                    got_503 = e.code == 503
                check("HTTP master kill-switch (503 when disabled)", got_503)
                os.environ["AGY_PLUGINS_MCP_ENABLED"] = "true"
            finally:
                srv.shutdown()
                srv.server_close()
    finally:
        for k, v in (
            ("AGY_PLUGINS_HOME", prev_home),
            ("AGY_PLUGINS_TARGET_DIR", prev_tdir),
            ("AGY_PLUGINS_CONFIG_PATH", prev_cfg),
            ("AGY_PLUGINS_TOKEN", prev_tok),
            ("AGY_PLUGINS_MCP_ENABLED", prev_en),
        ):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    if failures:
        print(f"\nSELF-TEST FAILED ({len(failures)} failures)")
        return 1
    print("\nALL SELF-TESTS PASSED (isolated temp home; real ~/.gemini/config untouched)")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Antigravity Plugins Universal MCP, REST, OpenAPI & SSE Server")
    parser.add_argument("--http", action="store_true", help="Run Streamable HTTP MCP + REST v1 + OpenAPI + SSE server")
    parser.add_argument("--host", default=os.environ.get("AGY_PLUGINS_MCP_HOST", DEFAULT_HOST), help=f"Bind host (default: {DEFAULT_HOST})")
    parser.add_argument("--port", type=int, default=int(os.environ.get("AGY_PLUGINS_MCP_PORT", str(DEFAULT_PORT))), help=f"Bind port (default: {DEFAULT_PORT})")
    parser.add_argument("--print-config", choices=["http", "stdio", "claude", "cursor", "antigravity", "codex", "vscode"], help="Print ready-to-paste MCP client configuration JSON")
    parser.add_argument("--self-test", action="store_true", help="Run isolated end-to-end self-test (does not modify ~/.gemini/config)")
    args = parser.parse_args()

    if args.print_config:
        print_client_config(args.print_config, args.port)
        return
    if args.self_test:
        sys.exit(run_self_test())
    if args.http:
        sys.exit(serve_http(args.host, args.port))
    sys.exit(serve_stdio())


if __name__ == "__main__":
    main()
