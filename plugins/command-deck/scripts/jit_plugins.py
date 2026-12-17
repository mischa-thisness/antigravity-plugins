#!/usr/bin/env python3
"""
Command Deck Just-In-Time (JIT) Plugin Loader & Auto-Disable Lease Guard.

Keeps heavyweight / rarely-used Marketplace plugins disabled in ~/.gemini/config/config.json
(0 idle token overhead), while automatically activating them on demand:
  - Tier 1 (Skill-Only plugins: google_maps_platform, firebase, unity, scientific-literature,
    science-overview): PreInvocation hook injects exact on-disk SKILL.md path(s) directly
    into that turn — 0 toggles, 0 spawns, instant.
  - Tier 2 (MCP-Backed plugins: figma, notion, stripe, vercel-plugin, google-cloud-developer,
    gemini-api, google-developer-knowledge, data-agent-kit-plugin):
      * Guidance-only tasks: read on-disk SKILL.md directly without toggling.
      * Live MCP API tasks: run `jit_plugins.py run <plugin> --prompt "..."` which atomically
        enables the plugin, runs a fresh `agy -p` worker inheriting the live MCP server, and
        always re-disables the plugin in `finally:`.
      * Crash-proof Stop hook (`jit_plugins.py stop-hook`): automatically reaps any active
        lease owned by the finishing conversationId or past its TTL and resets enabled=false.

Pure Python 3.9+ stdlib — <3ms fast path when no leases are active.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

IS_WINDOWS = sys.platform == "win32"
NO_WIN = 0x08000000 if IS_WINDOWS else 0

GEMINI_ROOT = Path(os.path.expanduser("~/.gemini"))
CONFIG_ROOT = GEMINI_ROOT / "config"
CONFIG_JSON = CONFIG_ROOT / "config.json"
PLUGINS_ROOT = CONFIG_ROOT / "plugins"

DATA_DIR = Path(os.environ.get("COMMAND_DECK_DATA_DIR", os.path.expanduser("~/.config/command-deck")))
LEASES_FILE = DATA_DIR / "jit_leases.json"
DEFAULT_TTL_SEC = 1800  # 30-minute safety TTL for orphaned leases
_PROTECTED_SECURITY_PLUGINS = frozenset({
    "beeper-bridge",
    "cortex",
    "cortex-memory",
    "homelab",
    "homelab-hub",
    "macos-bridge",
    "windows-bridge",
})

# High-precision JIT catalog for disabled-by-default heavyweight / infrequent plugins.
JIT_CATALOG: List[Dict[str, Any]] = [
    {
        "plugin": "cloudflare",
        "label": "Cloudflare Workers, Wrangler, R2, D1, Durable Objects & Zero Trust (24 skills)",
        "has_mcp": True,
        "patterns": [
            r"\bcloudflare\b",
            r"\bwrangler\b",
            r"\bdurable\s+objects?\b",
            r"\b(?:r2|d1)\s+(?:bucket|database|catalog|sql|studio)\b",
            r"\bworkers?\s+(?:dev|deploy|profiling|observability|kv)\b",
            r"\bcf\s+(?:cli|deploy|dev|schema)\b",
            r"\bturnstile\b",
        ],
        "skill_hints": {
            r"wrangler": "wrangler",
            r"durable\s+object": "durable-objects",
            r"profil|cpu|memory": "workers-profiling",
            r"local\s+dev|cf\s+dev|debug": "workers-development",
            r"best\s+practices|review": "workers-best-practices",
            r"cf\s+cli|cf\s+schema": "cf-cli",
            r"zero\s+trust|access|sase|gateway": "cloudflare-one",
            r"turnstile": "turnstile-spin",
            r"basin|iceberg|pipeline": "basin",
            r"agents?\s+sdk": "agents-sdk",
            r"next\.?js|vinext": "nextjs-on-cloudflare",
            r"lighthouse|core\s+web\s+vitals|web\s+perf": "web-perf",
        },
        "default_skill": "cloudflare",
    },
    {
        "plugin": "keep-bridge",
        "label": "Google Keep Notes & Checklists",
        "has_mcp": True,
        "patterns": [
            r"\bgoogle\s+keep\b",
            r"\bkeep-bridge\b",
            r"\bkeep\s+(?:note|notes|checklist|list|label)\b",
            r"\b(?:my|in|to|from|save\s+to)\s+keep\b",
        ],
        "skill_hints": {},
        "default_skill": "keep",
    },
    {
        "plugin": "google-photos-bridge",
        "label": "Google Photos Sovereign Bridge (Semantic Search, EXIF Vault, Immich)",
        "has_mcp": True,
        "patterns": [
            r"\bgoogle\s+photos?\b",
            r"\bphotos?\s+(?:vault|exif|album|library|search|backup|takeout)\b",
            r"\bimmich\b",
        ],
        "skill_hints": {},
        "default_skill": "google-photos",
    },
    {
        "plugin": "browse",
        "label": "Browserbase Cloud Browser CLI",
        "has_mcp": False,
        "patterns": [
            r"\bbrowserbase\b",
            r"\bcloud\s+browser\b",
        ],
        "skill_hints": {},
        "default_skill": "browse",
    },
    {
        "plugin": "google-cloud-developer",
        "label": "Google Cloud Developer & gcloud CLI",
        "has_mcp": True,
        "patterns": [
            r"\bgcloud\b",
            r"\bgoogle\s+cloud\s+(?:platform|project|run|sql|storage|iam|cli|sdk|skill)\b",
            r"\bgcp\s+(?:project|iam|cli|billing|deploy|cloud\s+run|gke)\b",
            r"\b(?:cloud\s+run|gke\s+cluster|alloydb|cloud\s+spanner)\b",
        ],
        "skill_hints": {
            r"gcloud": "gcloud",
            r"iam|auth|adc|service\s+account": "google-cloud-recipe-auth",
            r"onboard|billing|first\s+project": "google-cloud-recipe-onboarding",
            r"docs?|documentation": "retrieving-developer-knowledge",
        },
        "default_skill": "finding-google-skills",
    },
    {
        "plugin": "gemini-api",
        "label": "Gemini API SDK, Live API, Omni Video & Genie 4",
        "has_mcp": True,
        "patterns": [
            r"\bgemini\s+(?:api|live\s+api|omni|sdk)\b",
            r"\bgoogle[-_]genai\b",
            r"@google/genai",
            r"\bgenie\s*4\b",
            r"\bgemini-api\b",
        ],
        "skill_hints": {
            r"live\s+api|websocket|vad": "gemini-live-api-dev",
            r"omni|video": "gemini-omni-flash-api",
            r"genie\s*4|world\s+model": "genie-4-live-world",
            r"cli|shell": "gemini-api-cli",
        },
        "default_skill": "gemini-api-dev",
    },
    {
        "plugin": "notion",
        "label": "Notion Workspace, Pages & Databases",
        "has_mcp": True,
        "patterns": [
            r"\bnotion\.(?:so|site)\b",
            r"\b(?:my|in|to|from)\s+notion\b",
            r"\bnotion\s+(?:page|database|workspace|wiki|doc|notes?|handbook|tracker)\b",
        ],
        "skill_hints": {
            r"database": "notion-database-designer",
            r"wiki": "notion-build-my-engineering-wiki",
            r"meeting": "notion-meeting-prep",
            r"research": "notion-research-documentation",
        },
        "default_skill": "notion-knowledge-capture",
    },
    {
        "plugin": "gdocs",
        "label": "Google Docs CLI (read, create, edit, export)",
        "has_mcp": False,
        "patterns": [
            r"\bdocs\.google\.com/document\b",
            r"\bgoogle\s+docs?\b",
            r"\bgdocs\b",
        ],
        "skill_hints": {},
        "default_skill": "gdocs",
    },
    {
        "plugin": "gsheets",
        "label": "Google Sheets CLI (read, write, format, CSV)",
        "has_mcp": False,
        "patterns": [
            r"\bdocs\.google\.com/spreadsheets\b",
            r"\bsheets\.google\.com\b",
            r"\bgoogle\s+sheets?\b",
            r"\bgsheets\b",
        ],
        "skill_hints": {},
        "default_skill": "gsheets",
    },
    {
        "plugin": "gslides",
        "label": "Google Slides CLI (presentations, decks, export)",
        "has_mcp": False,
        "patterns": [
            r"\bdocs\.google\.com/presentation\b",
            r"\bslides\.google\.com\b",
            r"\bgoogle\s+slides?\b",
            r"\bgslides\b",
        ],
        "skill_hints": {},
        "default_skill": "gslides",
    },
    {
        "plugin": "chrome-devtools-plugin",
        "label": "Chrome DevTools Debugging Playbooks (a11y, LCP, cookies, heap)",
        "has_mcp": False,
        "patterns": [
            r"\b(?:largest\s+contentful\s+paint|core\s+web\s+vitals|\blcp\b)\b",
            r"\b(?:heap\s+snapshot|memory\s+leak)\b",
            r"\b(?:a11y|accessibility)\s+(?:audit|debug|debugging)\b",
            r"\bcookie\s+(?:consent|debugging|samesite|partitioned)\b",
            r"\bdevtools\s+(?:comment|selection|panel|audit|debugging)\b",
        ],
        "skill_hints": {
            r"lcp|largest\s+contentful|core\s+web\s+vitals": "debug-optimize-lcp",
            r"heap|memory\s+leak": "memory-leak-debugging",
            r"a11y|accessibility": "a11y-debugging",
            r"cookie|samesite|partitioned": "cookie-debugging",
            r"comment|selection|inspect": "inspect-in-devtools",
            r"troubleshoot|connection\s+fail": "troubleshooting",
        },
        "default_skill": "chrome-devtools",
    },
    {
        "plugin": "sonos-bridge",
        "label": "Sonos Beam Gen 2 Local UPnP/SOAP Control",
        "has_mcp": True,
        "patterns": [
            r"\bsonos\b",
            r"\bbeam\s+(?:gen\s*2|volume|eq|night\s+(?:mode|sound)|speech\s+enhancement|playback|spdif|optical|favorite|chime)\b",
            r"\bbeamwin\b",
        ],
        "skill_hints": {},
        "default_skill": "sonos",
    },
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_config() -> dict:
    try:
        if CONFIG_JSON.is_file():
            return json.loads(CONFIG_JSON.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_config(cfg: dict) -> None:
    CONFIG_JSON.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_JSON.with_suffix(".json.jit.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, CONFIG_JSON)


def _load_leases() -> dict:
    try:
        if LEASES_FILE.is_file():
            data = json.loads(LEASES_FILE.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict) and isinstance(data.get("leases"), list):
                return data
    except Exception:
        pass
    return {"leases": []}


def _save_leases(data: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = LEASES_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, LEASES_FILE)


def _pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if IS_WINDOWS:
        try:
            import ctypes
            SYNCHRONIZE = 0x00100000
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return False
            try:
                STILL_ACTIVE = 259
                code = ctypes.c_ulong(0)
                ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
                return bool(ok and code.value == STILL_ACTIVE)
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:
            return True
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def is_plugin_disabled(plugin_name: str, cfg: Optional[dict] = None) -> bool:
    pdir = PLUGINS_ROOT / plugin_name
    if not pdir.is_dir():
        return False
    c = cfg if cfg is not None else _load_config()
    entry = (c.get("plugins") or {}).get(plugin_name)
    if isinstance(entry, dict) and entry.get("enabled") is False:
        return True
    return False


def resolve_plugin_skill(plugin_name: str, prompt_text: str, entry: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Return (best_skill_md_path, all_skill_names_preview) for a plugin on disk."""
    sroot = PLUGINS_ROOT / plugin_name / "skills"
    if not sroot.is_dir():
        return ("", [])
    # Check skill_hints regexes first
    chosen = ""
    for pat, sub in (entry.get("skill_hints") or {}).items():
        try:
            if re.search(pat, prompt_text, re.IGNORECASE):
                cand = (sroot / "SKILL.md") if sub == "." else (sroot / sub / "SKILL.md")
                if cand.is_file():
                    chosen = str(cand)
                    break
        except re.error:
            continue
    if not chosen:
        dsub = entry.get("default_skill") or ""
        if dsub == ".":
            cand = sroot / "SKILL.md"
            if cand.is_file():
                chosen = str(cand)
        elif dsub:
            cand = sroot / dsub / "SKILL.md"
            if cand.is_file():
                chosen = str(cand)
    all_skills: List[str] = []
    for sf in sorted(sroot.glob("**/SKILL.md")):
        if "upstream" in sf.parts:
            continue
        rel = sf.parent.relative_to(sroot)
        all_skills.append(plugin_name if str(rel) == "." else str(rel).replace("\\", "/"))
        if not chosen:
            chosen = str(sf)
    return (chosen, all_skills[:12])


def match_jit_plugins(clean_prompt: str) -> List[Dict[str, Any]]:
    """Return matching disabled JIT plugins for a clean user prompt (max 2)."""
    if not clean_prompt or len(clean_prompt) > 900:
        return []
    cfg = _load_config()
    matches: List[Dict[str, Any]] = []
    for entry in JIT_CATALOG:
        pname = entry["plugin"]
        if not is_plugin_disabled(pname, cfg):
            continue
        hit_pat = None
        for pat in entry.get("patterns") or []:
            try:
                if re.search(pat, clean_prompt, re.IGNORECASE):
                    hit_pat = pat
                    break
            except re.error:
                continue
        if not hit_pat:
            continue
        skill_path, all_skills = resolve_plugin_skill(pname, clean_prompt, entry)
        matches.append(
            {
                "plugin": pname,
                "label": entry["label"],
                "has_mcp": bool(entry.get("has_mcp")),
                "pattern": hit_pat,
                "skillPath": skill_path,
                "skillsDir": str(PLUGINS_ROOT / pname / "skills") if (PLUGINS_ROOT / pname / "skills").is_dir() else "",
                "skillsPreview": all_skills,
            }
        )
        if len(matches) >= 2:
            break
    return matches


def format_jit_instructions(matches: List[Dict[str, Any]], conv_id: str = "") -> List[str]:
    """Format concise systemMessage lines for PreInvocation injection."""
    script_path = str(Path(__file__).resolve())
    py_exe = sys.executable
    lines: List[str] = []
    for m in matches:
        pname = m["plugin"]
        if not m["has_mcp"]:
            # Tier 1: Skill-only plugin — direct on-disk SKILL.md read, zero toggle!
            extra = f" (other skills in {m['skillsDir']}: {', '.join(m['skillsPreview'][:8])})" if len(m["skillsPreview"]) > 1 else ""
            lines.append(
                f'[Command Deck JIT Plugin Loader] Disabled skill-only plugin "{pname}" ({m["label"]}) matches this prompt. '
                f'Read its on-disk skill directly with `read_file`: {m["skillPath"]}{extra} — no need to enable it in config.json.'
            )
        else:
            # Tier 2: MCP-backed plugin — read skill for guidance, or use atomic JIT runner for live MCP calls
            sk_note = f' For guidance-only work, read `{m["skillPath"]}` directly (0 toggle).' if m["skillPath"] else ""
            conv_flag = f' --conv "{conv_id}"' if conv_id else ""
            lines.append(
                f'[Command Deck JIT Plugin Loader] Disabled MCP plugin "{pname}" ({m["label"]}) matches this prompt.{sk_note} '
                f'For LIVE `{pname}` MCP API calls, run: `"{py_exe}" -X utf8 "{script_path}" run {pname}{conv_flag} --prompt "<specific task>"` '
                f'(atomically enables `{pname}`, executes in a fresh `agy` worker with live MCP auth, and auto-disables `{pname}` immediately afterward; Stop hook also guarantees cleanup).'
            )
    return lines


def acquire_lease(plugin_name: str, conv_id: str = "", ttl_sec: int = DEFAULT_TTL_SEC, pid: Optional[int] = None) -> Dict[str, Any]:
    pdir = PLUGINS_ROOT / plugin_name
    if not pdir.is_dir():
        return {"ok": False, "error": f"Plugin directory not found: {pdir}"}
    cfg = _load_config()
    plugins_map = cfg.setdefault("plugins", {})
    entry = plugins_map.get(plugin_name)
    if not (isinstance(entry, dict) and entry.get("enabled") is False):
        return {"ok": True, "plugin": plugin_name, "already_enabled": True, "lease_id": ""}

    now = time.time()
    lease_id = f"jit-{uuid.uuid4().hex[:10]}"
    lease = {
        "lease_id": lease_id,
        "plugin": plugin_name,
        "conv_id": conv_id or "",
        "pid": int(pid if pid is not None else os.getpid()),
        "created_at": _utc_now_iso(),
        "expires_epoch": now + max(60, int(ttl_sec)),
    }
    leases_data = _load_leases()
    leases_data["leases"].append(lease)
    _save_leases(leases_data)

    plugins_map[plugin_name]["enabled"] = True
    _save_config(cfg)
    return {"ok": True, "plugin": plugin_name, "already_enabled": False, "lease_id": lease_id}


def release_lease(
    plugin_name: Optional[str] = None,
    *,
    lease_id: Optional[str] = None,
    conv_id: Optional[str] = None,
    reap_expired: bool = True,
    force: bool = False,
) -> Dict[str, Any]:
    if not LEASES_FILE.is_file() and not force:
        return {"ok": True, "released": [], "disabled": []}

    leases_data = _load_leases()
    leases: List[dict] = leases_data.get("leases") or []
    now = time.time()

    kept: List[dict] = []
    released: List[dict] = []
    touched_plugins: set[str] = set()

    for l in leases:
        pname = str(l.get("plugin") or "")
        match = False
        if lease_id and l.get("lease_id") == lease_id:
            match = True
        elif plugin_name and pname == plugin_name and not lease_id and not conv_id:
            match = True
        elif conv_id and l.get("conv_id") and l.get("conv_id") == conv_id and (not plugin_name or pname == plugin_name):
            match = True
        elif reap_expired:
            exp = float(l.get("expires_epoch") or 0)
            lpid = int(l.get("pid") or 0)
            if (exp and now > exp) or (lpid and not _pid_alive(lpid) and not l.get("conv_id")):
                match = True

        if match:
            released.append(l)
            if pname:
                touched_plugins.add(pname)
        else:
            kept.append(l)

    if force and plugin_name:
        if plugin_name.strip().lower() in _PROTECTED_SECURITY_PLUGINS:
            return {"ok": False, "error": f"Refusing to disable protected security plugin: {plugin_name}"}
        touched_plugins.add(plugin_name)

    if released or (LEASES_FILE.is_file() and len(kept) != len(leases)):
        leases_data["leases"] = kept
        _save_leases(leases_data)

    still_leased = {str(l.get("plugin") or "") for l in kept}
    disabled: List[str] = []
    if touched_plugins:
        cfg = _load_config()
        plugins_map = cfg.get("plugins") or {}
        changed = False
        for pname in sorted(touched_plugins):
            if pname.strip().lower() in _PROTECTED_SECURITY_PLUGINS:
                continue
            if (pname not in still_leased or force) and pname in plugins_map:
                if plugins_map[pname].get("enabled") is not False:
                    plugins_map[pname]["enabled"] = False
                    disabled.append(pname)
                    changed = True
        if changed:
            _save_config(cfg)

    return {"ok": True, "released": [r.get("lease_id") for r in released], "disabled": disabled, "remaining_leases": len(kept)}


def find_agy_bin() -> Optional[str]:
    found = shutil.which("agy")
    if found:
        return found
    home = Path.home()
    cands = (
        [home / "AppData/Local/agy/bin/agy.exe", home / ".local/bin/agy.exe", home / ".gemini/bin/agy.exe"]
        if IS_WINDOWS
        else [home / ".local/bin/agy", Path("/opt/homebrew/bin/agy"), Path("/usr/local/bin/agy")]
    )
    for c in cands:
        if c.is_file():
            return str(c)
    return None


def run_jit_worker(
    plugin_name: str,
    prompt: str,
    *,
    effort: str = "medium",
    model: str = "",
    conv_id: str = "",
    timeout_sec: int = 300,
    sandbox: bool = False,
) -> int:
    agy_bin = find_agy_bin()
    if not agy_bin:
        print(json.dumps({"ok": False, "error": "agy binary not found in PATH"}))
        return 1

    lease_res = acquire_lease(plugin_name, conv_id=conv_id, ttl_sec=max(300, timeout_sec + 120), pid=os.getpid())
    if not lease_res.get("ok"):
        print(json.dumps(lease_res))
        return 1

    lease_id = lease_res.get("lease_id") or ""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    for k in ("ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_TRAJECTORY_ID", "ANTIGRAVITY_SOURCE_METADATA"):
        env.pop(k, None)

    use_sandbox = bool(sandbox) or str(env.get("ANTIGRAVITY_SANDBOX") or "").strip().lower() in ("1", "true", "yes")
    if use_sandbox:
        env["ANTIGRAVITY_SANDBOX"] = "1"
        cmd = [agy_bin, "-p", prompt, "--output-format", "stream-json", "--sandbox"]
    else:
        cmd = [agy_bin, "-p", prompt, "--output-format", "stream-json", "--dangerously-skip-permissions"]
    if model:
        cmd.extend(["--model", model])
    if effort and not (model and any(e in model.lower() for e in ("low", "medium", "high", "xhigh", "max"))):
        cmd.extend(["--effort", effort])

    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=max(30, int(timeout_sec)),
            creationflags=NO_WIN,
        )
        final_text = ""
        usage = {}
        worker_cid = ""
        for ln in (proc.stdout or "").splitlines():
            ln = ln.strip()
            if not ln.startswith("{"):
                continue
            try:
                ev = json.loads(ln)
            except Exception:
                continue
            if ev.get("event") == "init":
                worker_cid = str(ev.get("conversation_id") or "")
            elif ev.get("event") == "result":
                res = ev.get("result") or {}
                worker_cid = str(res.get("conversation_id") or worker_cid)
                final_text = str(res.get("response") or "")
                usage = res.get("usage") or {}
        out = {
            "ok": proc.returncode == 0,
            "plugin": plugin_name,
            "worker_conversation_id": worker_cid,
            "usage": usage,
            "response": final_text,
            "stderr": (proc.stderr or "")[-600:] if proc.returncode != 0 else "",
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return proc.returncode
    except subprocess.TimeoutExpired:
        print(json.dumps({"ok": False, "plugin": plugin_name, "error": f"JIT worker timed out after {timeout_sec}s"}))
        return 124
    finally:
        if lease_id:
            release_lease(plugin_name, lease_id=lease_id)


def handle_stop_hook() -> int:
    try:
        raw = sys.stdin.read()
        if not LEASES_FILE.is_file():
            sys.stdout.write("{}\n")
            return 0
        conv_id = ""
        if raw.strip():
            try:
                payload = json.loads(raw)
                if isinstance(payload, dict):
                    conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "").strip()
            except Exception:
                pass
        release_lease(conv_id=conv_id or None, reap_expired=True)
    except Exception:
        pass
    sys.stdout.write("{}\n")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Command Deck JIT Plugin Loader & Lease Guard")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_en = sub.add_parser("enable")
    p_en.add_argument("plugin")
    p_en.add_argument("--conv", default="")
    p_en.add_argument("--ttl", type=int, default=DEFAULT_TTL_SEC)

    p_dis = sub.add_parser("disable")
    p_dis.add_argument("plugin")
    p_dis.add_argument("--lease", default="")
    p_dis.add_argument("--force", action="store_true")

    p_run = sub.add_parser("run")
    p_run.add_argument("plugin")
    p_run.add_argument("--prompt", required=True)
    p_run.add_argument("--effort", default="medium")
    p_run.add_argument("--model", default="")
    p_run.add_argument("--conv", default="")
    p_run.add_argument("--timeout", type=int, default=300)
    p_run.add_argument("--sandbox", action="store_true")

    p_cln = sub.add_parser("cleanup")
    p_cln.add_argument("--conv", default="")

    sub.add_parser("stop-hook")
    sub.add_parser("status")

    p_test = sub.add_parser("test")
    p_test.add_argument("prompt")

    ns = parser.parse_args()
    if ns.cmd == "stop-hook":
        return handle_stop_hook()
    if ns.cmd == "enable":
        print(json.dumps(acquire_lease(ns.plugin, conv_id=ns.conv, ttl_sec=ns.ttl), indent=2))
        return 0
    if ns.cmd == "disable":
        print(json.dumps(release_lease(ns.plugin, lease_id=ns.lease or None, force=ns.force), indent=2))
        return 0
    if ns.cmd == "cleanup":
        print(json.dumps(release_lease(conv_id=ns.conv or None, reap_expired=True), indent=2))
        return 0
    if ns.cmd == "run":
        return run_jit_worker(ns.plugin, ns.prompt, effort=ns.effort, model=ns.model, conv_id=ns.conv, timeout_sec=ns.timeout, sandbox=ns.sandbox)
    if ns.cmd == "status":
        cfg = _load_config()
        jit_state = [
            {
                "plugin": e["plugin"],
                "has_mcp": e["has_mcp"],
                "installed": (PLUGINS_ROOT / e["plugin"]).is_dir(),
                "disabled": is_plugin_disabled(e["plugin"], cfg),
            }
            for e in JIT_CATALOG
        ]
        print(json.dumps({"jit_plugins": jit_state, "active_leases": _load_leases().get("leases", [])}, indent=2))
        return 0
    if ns.cmd == "test":
        m = match_jit_plugins(ns.prompt)
        print(json.dumps({"matches": m, "instructions": format_jit_instructions(m)}, indent=2))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
