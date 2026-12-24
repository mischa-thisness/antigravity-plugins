#!/usr/bin/env python3
"""
Command Deck v3.0 Atlas Builder, Zero-"Other" Sovereign Taxonomy, Turn-1 Context Budget,
and Slice-on-Demand Hydration Engine (`atlas_builder.py`).

Pure Python 3.9+ stdlib — zero external dependencies.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import burn_telemetry as token_mod
import command_deck_analytics as analytics_mod
import command_deck_icons as icons_mod
import dictation_audit as dictation_mod
import jit_plugins as jit_mod
import omni_studio as omni_mod
import pulse_advisor as advisor_mod
import recipes_catalog as recipes_mod
import shortcuts_atlas as shortcuts_mod
import system_inventory as sysinv_mod

GEMINI_ROOT = Path(os.path.expanduser("~/.gemini"))
CONFIG_ROOT = GEMINI_ROOT / "config"
PLUGINS_ROOT = CONFIG_ROOT / "plugins"
BUILTIN_ROOT = GEMINI_ROOT / "antigravity" / "builtin"
MCP_CACHE_ROOT = GEMINI_ROOT / "antigravity" / "mcp"

# Known eager MCP tools exposed directly in Turn-1 prompt (calibrated against live harness)
KNOWN_EAGER_MCP_TOOLS = frozenset({
    "bitflux_cloud/cloud_credits",
    "bitflux_cloud/cloud_status",
    "command-deck_atlas/atlas_find",
    "cortex_vault/cortex_recall",
    "cortex_vault/memory_search",
    "grokbot-bridge_grokbot/grokbot_status",
    "homelab_netops/homelab_status",
    "homelab_netops/peer_status",
    "life-os_hub/life_briefing",
})

LEGACY_TAB_MAP: Dict[str, Dict[str, Any]] = {
    "pulse": {"tab": "pulse"},
    "starter": {"tab": "pulse"},
    "omni": {"tab": "omni"},
    "omni-studio": {"tab": "omni"},
    "omninotes": {"tab": "omni"},
    "omni_notes": {"tab": "omni"},
    "notes": {"tab": "omni"},
    "training": {"tab": "omni"},
    "input": {"tab": "input"},
    "shortcuts": {"tab": "input"},
    "keyboard": {"tab": "input"},
    "keychron": {"tab": "input"},
    "mouse": {"tab": "input"},
    "hex": {"tab": "hex"},
    "dictation": {"tab": "hex", "hexSub": "trainer"},
    "annotate": {"tab": "hex", "hexSub": "annotate"},
    "capabilities": {"tab": "capabilities", "capSub": "skills"},
    "skills": {"tab": "capabilities", "capSub": "skills"},
    "autoroute": {"tab": "capabilities", "capSub": "skills", "expandAuto": True},
    "mcp": {"tab": "capabilities", "capSub": "mcp"},
    "plugins": {"tab": "capabilities", "capSub": "mcp"},
    "agents": {"tab": "capabilities", "capSub": "guardrails"},
    "guardrails": {"tab": "capabilities", "capSub": "guardrails"},
    "system": {"tab": "system"},
    "analytics": {"tab": "analytics", "anaSub": "overview"},
    "tokens": {"tab": "analytics", "anaSub": "sessions"},
}


def resolve_initial_tab(tab: str = "", subtab: str = "") -> Dict[str, Any]:
    t = (tab or "pulse").strip().lower()
    s = (subtab or "").strip().lower()
    mapped = dict(LEGACY_TAB_MAP.get(t, {"tab": "pulse"}))
    if s == "dictation":
        return {"tab": "hex", "hexSub": "trainer"}
    if s == "tokens":
        return {"tab": "analytics", "anaSub": "sessions"}
    if s in ("usage", "overview"):
        return {"tab": "analytics", "anaSub": "overview"}
    return mapped


def current_os_key() -> str:
    s = platform.system().lower()
    if s.startswith("win"):
        return "windows"
    if s.startswith("darwin"):
        return "darwin"
    return "linux"


SYNONYMS = {
    "slides": ["presentation", "deck", "gslides", "keynote", "powerpoint"],
    "presentation": ["slides", "gslides", "deck"],
    "email": ["gmail", "fastmail", "cortex", "cortex_vault", "inbox", "mail", "message", "draft"],
    "calendar": ["gcalendar", "schedule", "meeting", "event", "rsvp"],
    "spreadsheet": ["gsheets", "sheets", "csv", "excel", "table"],
    "doc": ["gdocs", "document", "notion", "wiki", "write"],
    "notes": ["keep", "keep-bridge", "notion", "notes", "memo"],
    "mac": ["macos", "macos-control", "macos-bridge", "desktop", "screen", "click", "peekaboo", "automator", "spotlight", "window", "audio", "shortcuts"],
    "windows": ["win", "win11", "windows-control", "windows-bridge", "powershell", "pwsh", "winget", "toast", "registry", "desktop", "window", "screen", "audio"],
    "linux": ["omarchy", "hyprland", "arch", "pacman", "systemd", "notify-send", "peer-mesh", "bash", "shell"],
    "omarchy": ["hyprland", "linux", "quickshell", "wayland", "desktop", "bindings", "theme", "plugin"],
    "mesh": ["peer-mesh", "peer", "tailscale", "homelab", "remote", "linux-arm-host", "linux-x86-host", "sync", "daemon"],
    "peer": ["peer-mesh", "mesh", "tailscale", "remote", "exec", "sync"],
    "tailscale": ["homelab", "peer-mesh", "vpn", "mesh", "tailnet", "acl", "dns"],
    "password": ["1password", "op-bot", "vault", "secret", "credential"],
    "research": ["deep-research", "council", "arxiv", "literature", "dossier"],
    "memory": ["cortex", "cortex_vault", "remember", "recall", "comms", "intent", "soul", "knowledge", "transcript", "wrap"],
    "agent": ["subagent", "swarm", "teamwork", "boost", "council", "workflow"],
    "deploy": ["cloudflare", "wrangler", "ci", "cd", "domain", "production"],
    "chat": ["messages", "messagesd", "cortex_vault", "rcs", "sms", "mms", "otp", "2fa", "texts"],
    "photos": ["google-photos-bridge", "photos", "gallery", "exif", "album", "immich"],
    "audio": ["sonos", "sonos-bridge", "speaker", "volume", "beam"],
    "phone": ["pixel", "pixel-bridge", "android", "adb", "scrcpy"],
    "privacy": ["life-os", "privacy-sweep", "statutory-counsel", "ccpa", "cpra", "fcra", "fdcpa", "broker", "legal", "deletion"],
    "math": ["physproof-lean", "lean", "lean4", "proof", "theorem", "physics"],
    "shortcut": ["keysight", "hotkey", "keybinding", "productivity", "keychron", "mouse"],
    "keychron": ["keychron", "atlas_keychron", "keyboard", "mouse", "q12", "m7", "dpi", "polling", "via", "macro"],
    "mouse": ["keychron", "atlas_keychron", "dpi", "polling", "m7", "matrix", "thumb"],
    "keyboard": ["keychron", "atlas_keychron", "q12", "via", "macro", "keymap", "bindings"],
    "analytics": ["usage", "frequency", "stats", "command-deck", "atlas", "autoroute", "metrics", "tokens", "burn", "cache"],
    "tokens": ["token", "burn", "usage", "cache", "quota", "context", "analytics", "cost", "compaction"],
    "burn": ["tokens", "token", "usage", "cache", "quota", "context", "analytics"],
    "dictation": ["hex", "voice", "vocabulary", "replacements", "prompts", "parity", "audit", "cogency"],
    "hex": ["dictation", "voice", "vocabulary", "replacements", "hex-annotate", "parakeet"],
    "omni": ["omni", "omninotes", "studio", "training", "notes", "transcript", "canvas", "helium", "neon", "voice"],
}

CORE_MODES = [
    {"slash": "/plan", "title": "Step-by-Step Plan", "category": "Antigravity Core & Workflows", "iconKey": "mode:/plan", "when": "Complex feature or change where you want to review the plan before execution.", "example": "/plan Design and implement a clean authentication flow"},
    {"slash": "/grill-me", "title": "Interactive Design Interview", "category": "Antigravity Core & Workflows", "iconKey": "mode:/grill-me", "when": "Requirements have open design trade-offs; Antigravity interviews you first to align.", "example": "/grill-me Help me architect my new backend"},
    {"slash": "/goal", "title": "Unstoppable Goal Loop", "category": "Antigravity Core & Workflows", "iconKey": "mode:/goal", "when": "Long-running or overnight objective; blocks premature stops until concrete evidence passes.", "example": "/goal Fix every failing test and verify clean build"},
    {"slash": "/boost", "title": "Adversarial Deep Debugging", "category": "Antigravity Core & Workflows", "iconKey": "mode:/boost", "when": "Hard race conditions, tricky algorithms, or subtle bugs needing multi-round challenge & verification.", "example": "/boost Track down and fix the memory leak in worker pool"},
    {"slash": "/swarm", "title": "Live Multi-Worker Board", "category": "Antigravity Core & Workflows", "iconKey": "mode:/swarm", "when": "Broad work splitting cleanly across independent files, modules, or parallel tracks.", "example": "/swarm Audit and modernize all 6 API route modules in parallel"},
    {"slash": "/teamwork", "title": "Multi-Milestone Engineering Team", "category": "Antigravity Core & Workflows", "iconKey": "mode:/teamwork", "when": "Hours-to-days builds, simulations, or proofs with Sentinel + Critic/Challenger/Auditor gates.", "example": "/teamwork Build a full benchmarked search engine prototype"},
    {"slash": "/btw", "title": "Non-Blocking Side Question", "category": "Antigravity Core & Workflows", "iconKey": "mode:/btw", "when": "Ask a quick read-only question in a side tab without interrupting your main running task.", "example": "/btw Where is the auth token validated in this repo?"},
    {"slash": "/browser", "title": "Built-In Browser Agent (Disabled)", "category": "Antigravity Core & Workflows", "iconKey": "mode:/browser", "when": "Disabled by Tier-0 Mandate M#11569 — use Chrome Canary (:9223) / /omarchy-browser instead.", "example": "", "disabledReason": "M#11569: Built-in browser agent disabled. Use external Chrome Canary (:9223) + 1Password Bot vault."},
    {"slash": "/automation", "title": "Scheduled Cron Sidecar", "category": "Antigravity Core & Workflows", "iconKey": "mode:/automation", "when": "Run a recurring background task hourly, daily, or weekly.", "example": "/automation Every morning at 8am summarize my calendar"},
    {"slash": "/learn", "title": "Persist Session Lesson", "category": "Antigravity Core & Workflows", "iconKey": "mode:/learn", "when": "Save a correction or tricky repo setup as a permanent rule or skill.", "example": "/learn Always use python3 -m unittest for tests in this workspace"},
    {"slash": "/compact", "title": "Compact Conversation Context", "category": "Antigravity Core & Workflows", "iconKey": "mode:/compact", "when": "Long conversation where you want to free up context window space.", "example": "/compact"},
    {"slash": "/schedule", "title": "One-Shot Timer or Cron", "category": "Antigravity Core & Workflows", "iconKey": "mode:/schedule", "when": "Schedule an instruction to run later on a one-shot timer or recurring cron.", "example": "/schedule Remind me in 30 minutes to check the build"},
]


def classify_domain(plugin_name: str, item_name: str = "", os_key: str = None) -> str:
    """Zero-'Other' 7-Sovereign-Domain classifier for all installed skills, plugins, and tools."""
    p = (plugin_name or "").strip().lower()
    it = (item_name or "").strip().lower()
    key = f"{p} {it}".strip()

    if p in {"builtin", "swarm"} or any(
        x in it for x in ("run-workflow", "antigravity-guide", "mcp-app-development", "agy-customizations", "conversations", "generative_ui", "automation", "migrate-", "swarm_")
    ):
        return "Antigravity Core & Workflows"

    if any(x in key for x in ("physproof", "lean", "theorem", "scien", "arxiv", "biorxiv", "pubmed", "verified-metal")):
        return "Formal Verification & Science"

    if any(x in key for x in ("omarchy", "keychron", "hex-annotate", "hex", "desk-presence", "hypr", "windows-bridge", "macos-bridge", "windows-control", "macos-control", "chrome-devtools", "chrome_devtools")):
        return "Omarchy & Linux Desktop"

    if any(x in key for x in ("homelab", "peer-mesh", "mesh-monitor", "tailscale", "nano-kvm", "home-network", "pixel-bridge", "pixel-control", "sonos", "android", "media-arr")):
        return "Homelab, Mesh & Devices"

    if any(x in key for x in ("life-os", "privacy-sweep", "statutory-counsel", "op-bot", "browser-login", "fastmail", "messages", "gmail", "gcalendar", "gcal", "gdrive", "gdocs", "gsheets", "gslides", "keep-bridge", "keep", "google-photos", "notion", "garmin", "strava")):
        return "Life OS, Comms & Security"

    if any(x in key for x in ("bitflux", "grokbot", "cloudflare", "wrangler", "workers", "d1", "r2", "turnstile", "vercel", "firebase", "stripe", "bigquery", "data-agent-kit", "google-cloud", "gemini-api", "web-perf", "nextjs", "basin", "agents-sdk", "cf-cli", "durable-objects")):
        return "Cloud, Compute & Web"

    if any(x in key for x in ("cortex", "memory", "wrap", "handoff", "catch-up", "evolve", "routine", "council", "deep-research", "x-research", "command-deck", "atlas", "agency-engine", "rsi-loop")):
        return "Sovereign Memory, Research & Council"

    # Zero-"Other" guarantee: fallback to Core & Workflows rather than an untriaged "Other" bucket
    return "Antigravity Core & Workflows"


_JSONC_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/')


def strip_jsonc(raw: str) -> str:
    def _repl(m: re.Match) -> str:
        tok = m.group(0)
        return tok if tok.startswith('"') else ""
    cleaned = _JSONC_TOKEN_RE.sub(_repl, raw)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def parse_frontmatter(md_text: str) -> dict:
    if not md_text.startswith("---"):
        return {}
    parts = md_text.split("---", 2)
    if len(parts) < 3:
        return {}
    block = parts[1]
    res = {}
    cur_key = None
    cur_lines = []
    for line in block.splitlines():
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if m and not line.startswith((" ", "\t")):
            if cur_key:
                res[cur_key] = " ".join(cur_lines).strip()
            cur_key = m.group(1)
            val = m.group(2).strip()
            if val in (">-", ">", "|", "|-", ""):
                cur_lines = []
            else:
                cur_lines = [val.strip("\"'")]
        elif cur_key and (line.startswith("  ") or line.startswith("\t")):
            cur_lines.append(line.strip())
    if cur_key:
        res[cur_key] = " ".join(cur_lines).strip()
    return res


def _is_slash_disabled(fm: dict) -> bool:
    return str(fm.get("disable-slash-command") or "").strip().lower() == "true"


def _load_disabled_plugins() -> set:
    disabled = set()
    cfg_path = CONFIG_ROOT / "config.json"
    if cfg_path.exists():
        try:
            gcfg = json.loads(strip_jsonc(cfg_path.read_text(encoding="utf-8", errors="replace")))
            for k, v in (gcfg.get("plugins") or {}).items():
                if v is False or (isinstance(v, dict) and v.get("enabled") is False):
                    disabled.add(k)
        except Exception:
            pass
    return disabled


def collect_skill_files_for_plugin(plugin_dir: Path, manifest: dict) -> list:
    skill_roots = manifest.get("skills", ["./skills"])
    if isinstance(skill_roots, str):
        skill_roots = [skill_roots]
    found = []
    seen = set()
    for rel in skill_roots:
        sr = (plugin_dir / rel).resolve()
        if not sr.exists():
            continue
        candidates = []
        if (sr / "SKILL.md").exists():
            candidates.append(sr / "SKILL.md")
        candidates.extend(sorted(sr.glob("*/SKILL.md")))
        candidates.extend(sorted(sr.glob("*/*/SKILL.md")))
        for f in candidates:
            if f not in seen and "upstream" not in f.parts:
                seen.add(f)
                found.append(f)
    return found


def _empty_usage() -> dict:
    return {
        "total": 0, "explicit": 0, "auto": 0, "autoRouted": 0,
        "uses7d": 0, "uses30d": 0, "sessions": 0, "lastUsedAt": "",
    }


def _file_metrics(fp: Path) -> tuple:
    try:
        txt = fp.read_text(encoding="utf-8", errors="replace")
        lines = len(txt.splitlines())
        est_tokens = max(1, round(len(txt.encode("utf-8")) / 3.8))
        uri = fp.resolve().as_uri()
        preview = " ".join(
            ln.strip("# >-").strip()
            for ln in txt.splitlines()
            if ln.strip() and not ln.strip().startswith("```")
        )[:150]
        return lines, est_tokens, uri, preview
    except Exception:
        return 0, 0, "", ""


def _skill_icon_key(sname: str, plugin_name: str) -> str:
    sk = f"skill:{sname}"
    if sk in icons_mod.CUSTOM_ICONS:
        return sk
    if plugin_name and plugin_name not in ("builtin", "user-skills"):
        return plugin_name
    return "kind:skill"


def compute_context_budget(atlas: dict) -> dict:
    """Measure the 5 real layers of Turn-1 prompt context tax calibrated against live turn1_tokens p50."""
    rules = atlas.get("rules") or []
    skills = atlas.get("skills") or []
    plugins = atlas.get("plugins") or []
    mcp_servers = atlas.get("mcpServers") or []

    # 1. Always-On Rules & SessionStart Charter (SOUL.md + USER.md + Tier-0 + workspace AGENTS ~2,800 tok)
    rules_tok = sum(int(r.get("estTokens", 0)) for r in rules)
    charter_tok = 2800
    seg_rules = rules_tok + charter_tok

    # 2. Prompt-visible <skills> descriptions vs JIT/hidden savings
    active_skills = [s for s in skills if not s.get("jitDisabled")]
    jit_skills = [s for s in skills if s.get("jitDisabled")]
    # Each skill entry in <skills> includes "- name (/path): description" (~55 bytes + desc bytes)
    active_skill_bytes = sum(len(s.get("name", "")) + len(s.get("path", "")) + len(s.get("description", "")) + 20 for s in active_skills)
    jit_skill_bytes = sum(len(s.get("name", "")) + len(s.get("path", "")) + len(s.get("description", "")) + 20 for s in jit_skills)
    seg_skills = max(1, round(active_skill_bytes / 3.8))
    saved_jit_skills = round(jit_skill_bytes / 3.8)

    # 3. Eager MCP full schemas vs Lazy MCP 1-line stubs
    eager_tools = 0
    lazy_tools = 0
    lazy_full_schema_bytes = 0
    eager_full_schema_bytes = 0
    orphan_caches: List[Dict[str, Any]] = []
    enabled_plugin_names = {p["name"] for p in plugins if not p.get("jitDisabled")}
    enabled_plugin_dirs = {p["dir"] for p in plugins if not p.get("jitDisabled")}

    for srv in mcp_servers:
        sname = srv["server"]
        prefix = sname.split("_", 1)[0]
        is_active_srv = (prefix in enabled_plugin_names) or (prefix in enabled_plugin_dirs) or (sname in ("agy-bridge", "chrome_devtools"))
        srv_dir = MCP_CACHE_ROOT / sname
        if not is_active_srv and srv_dir.is_dir():
            total_b = sum(f.stat().st_size for f in srv_dir.glob("*.json") if f.is_file())
            if total_b > 0 and prefix not in {j["plugin"] for j in jit_mod.JIT_CATALOG}:
                orphan_caches.append({"server": sname, "kb": round(total_b / 1024, 1)})
            continue
        for t in srv.get("tools") or []:
            fq = f"{sname}/{t['name']}"
            is_eager = fq in KNOWN_EAGER_MCP_TOOLS
            t["eager"] = is_eager
            sf = srv_dir / f"{t['name']}.json"
            sz = sf.stat().st_size if sf.is_file() else 650
            if is_eager:
                eager_tools += 1
                eager_full_schema_bytes += sz
            else:
                lazy_tools += 1
                lazy_full_schema_bytes += sz

    seg_eager = max(0, round(eager_full_schema_bytes / 3.8)) if eager_tools else 0
    # Calibration: Antigravity eager schema declarations average ~325 tok/tool including wrapper JSON
    if eager_tools and seg_eager < eager_tools * 240:
        seg_eager = eager_tools * 320
    seg_lazy = round(lazy_tools * 5.3)
    saved_lazy = max(0, round(lazy_full_schema_bytes / 3.8) - seg_lazy)

    # 4. Core harness tool declarations, system prompt & subagent specs (~21.2k tok baseline)
    seg_core = 21200
    total_est = seg_rules + seg_skills + seg_eager + seg_lazy + seg_core
    saved_total = saved_lazy + saved_jit_skills

    # 5. JIT Standby candidates (plugins already wired in JIT_CATALOG but currently enabled 24/7)
    jit_catalog_names = {entry["plugin"] for entry in jit_mod.JIT_CATALOG}
    jit_candidates: List[Dict[str, Any]] = []
    for p in plugins:
        pname = p["name"]
        if pname in jit_catalog_names and pname not in jit_mod._PROTECTED_SECURITY_PLUGINS:
            p["jitEligible"] = True
            if not p.get("jitDisabled"):
                p_srvs = [s for s in mcp_servers if s["server"].split("_", 1)[0] in (pname, p["dir"])]
                p_tools = [t for s in p_srvs for t in (s.get("tools") or [])]
                unused = sum(1 for t in p_tools if not t.get("uses"))
                est_save = int(p.get("ruleEstTokens", 0)) + len(p_tools) * 6 + int(p.get("skillCount", 0)) * 120
                jit_candidates.append({
                    "plugin": pname,
                    "mcpUses": int((p.get("usage") or {}).get("mcpUses", 0)),
                    "totalTools": len(p_tools),
                    "unusedTools": unused,
                    "estSavingsTok": max(120, est_save),
                })

    empirical_p50 = int(((atlas.get("tokenBurn") or {}).get("summary") or {}).get("turn1Median", 0))

    return {
        "totalEstTokens": total_est,
        "empiricalTurn1P50": empirical_p50,
        "savedTokens": saved_total,
        "savedLazyTokens": saved_lazy,
        "savedJitTokens": saved_jit_skills,
        "eagerMcpCount": eager_tools,
        "lazyMcpCount": lazy_tools,
        "activeSkillCount": len(active_skills),
        "jitSkillCount": len(jit_skills),
        "jitCandidates": jit_candidates,
        "orphanMcpCaches": orphan_caches,
        "segments": [
            {"key": "rules", "label": "Rules & Charter", "tokens": seg_rules, "cls": "bseg-rules"},
            {"key": "skills", "label": f"Skills ({len(active_skills)}/{len(skills)})", "tokens": seg_skills, "cls": "bseg-skills"},
            {"key": "eager", "label": f"Eager MCP ({eager_tools})", "tokens": seg_eager, "cls": "bseg-eager"},
            {"key": "lazy", "label": f"Lazy MCP ({lazy_tools})", "tokens": seg_lazy, "cls": "bseg-lazy"},
            {"key": "core", "label": "Core Harness", "tokens": seg_core, "cls": "bseg-core"},
        ],
    }


def _fast_omni_stub() -> dict:
    """<3ms lightweight Omni Studio summary stub for Pulse cold open."""
    try:
        notes_p = omni_mod.notes_json_path()
        notes = []
        if notes_p.is_file():
            raw = json.loads(notes_p.read_text(encoding="utf-8", errors="replace"))
            notes = raw.get("notes") or raw.get("items") or []
        rules_active = sum(1 for n in notes if n.get("kind") == "rule" and n.get("status", "active") == "active")
        open_tot = sum(1 for n in notes if n.get("kind") in ("todo", "bug") and n.get("status", "active") == "active")
        rq = len(omni_mod.load_review_queue_items())
        rt = omni_mod.read_live_runtime() if hasattr(omni_mod, "read_live_runtime") else {"active": False}
        return {
            "isStub": True,
            "ok": True,
            "host": analytics_mod.get_host_name(),
            "runtime": rt,
            "counts": {"rulesActive": rules_active, "openTotal": open_tot, "reviewQueue": rq, "glossaryTerms": int(omni_mod.load_glossary_details().get("activeCount") or 0), "total": len(notes)},
            "notes": [],
            "events": [],
            "sessions": [],
        }
    except Exception:
        return {"isStub": True, "ok": True, "runtime": {"active": False}, "counts": {}, "notes": [], "events": [], "sessions": []}


def _fast_shortcuts_stub() -> dict:
    """<4ms lightweight Shortcuts summary stub (reads saved pinned shortcuts + bindings conflict fast check)."""
    try:
        state = shortcuts_mod.load_user_state() if hasattr(shortcuts_mod, "load_user_state") else {}
        pins = list(state.get("pinned") or [])
        return {
            "isStub": True,
            "summary": {"totalShortcuts": 0, "conflictCount": 0, "pinnedCount": len(pins)},
            "pinnedIds": pins,
            "pinnedShortcuts": [],
            "shortcuts": [],
            "conflicts": [],
        }
    except Exception:
        return {"isStub": True, "summary": {"totalShortcuts": 0, "conflictCount": 0}, "shortcuts": [], "conflicts": []}


def _fast_system_stub() -> dict:
    """<8ms lightweight System summary stub checking only failed user systemd units."""
    failed_names: List[str] = []
    if platform.system().lower() == "linux" and shutil.which("systemctl"):
        try:
            import subprocess
            proc = subprocess.run(
                ["systemctl", "--user", "list-units", "--type=service,timer", "--state=failed", "--no-pager", "--no-legend", "--plain"],
                capture_output=True, text=True, timeout=1.5,
            )
            if proc.returncode == 0:
                for ln in proc.stdout.splitlines():
                    parts = ln.split(None, 4)
                    if parts and not parts[0].startswith("app-"):
                        failed_names.append(parts[0])
        except Exception:
            pass
    failed_triage: List[Dict[str, Any]] = []
    if failed_names:
        try:
            import systemd_triage as st_mod  # noqa: E402
            failed_triage = st_mod.triage_failed_units([{"name": n, "state": "failed"} for n in failed_names], prefer_cache=True)
        except Exception:
            failed_triage = []
    return {
        "isStub": True,
        "summary": {"totalCount": 0, "failedServiceCount": len(failed_names), "failedServiceNames": failed_names},
        "binaries": [],
        "apps": [],
        "shellPlugins": [],
        "ecosystem": {},
        "services": [{"name": n, "state": "failed", "kind": "service"} for n in failed_names],
        "failedTriage": failed_triage,
    }


def _fast_dictation_stub() -> dict:
    """<2ms cached Dictation summary stub."""
    try:
        fp = dictation_mod.CACHE_FILE if hasattr(dictation_mod, "CACHE_FILE") else (analytics_mod.DATA_DIR / "dictation_audit.json")
        if fp.is_file():
            raw = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
            return {
                "isStub": True,
                "summary": raw.get("summary") or {},
                "parity": {"aligned": (raw.get("parity") or {}).get("aligned", True), "parityPct": (raw.get("parity") or {}).get("parityPct", 100)},
                "vocabSuggestions": (raw.get("vocabSuggestions") or [])[:5],
            }
    except Exception:
        pass
    return {"isStub": True, "summary": {"healthScore": 0, "parityPct": 100, "vocabCount": 0}, "parity": {"aligned": True, "parityPct": 100}}


def _attach_analytics(atlas: dict, ana: dict, routes_cfg: dict) -> None:
    by_skill = ana.get("bySkill") or {}
    by_mode = ana.get("byMode") or {}
    by_srv = ana.get("byMcpServer") or {}
    by_tool = ana.get("byMcpTool") or {}
    by_agent = ana.get("byAgent") or {}
    by_plugin = ana.get("byPlugin") or {}

    routes_enabled = bool(routes_cfg.get("enabled", True))
    route_by_skill = {}
    for r in routes_cfg.get("rules") or []:
        if routes_enabled and r.get("enabled", True):
            sk = str(r.get("skill") or "").strip().lstrip("/").lower()
            if sk and sk not in route_by_skill:
                route_by_skill[sk] = r.get("id", sk)

    for s in atlas["skills"]:
        u = by_skill.get(s["name"])
        s["usage"] = {k: v for k, v in u.items() if v} if u else {}
        ar_id = route_by_skill.get(s["name"].lower(), "")
        if ar_id:
            s["autoRouteId"] = ar_id

    for m in atlas["coreModes"]:
        u = by_mode.get(m["slash"])
        m["usage"] = {k: v for k, v in u.items() if v} if u else {}

    for srv in atlas["mcpServers"]:
        su = by_srv.get(srv["server"]) or _empty_usage()
        srv["usage"] = {"total": su["total"], "sessions": su["sessions"]}
        for t in srv["tools"]:
            tu = by_tool.get(f"{srv['server']}/{t['name']}")
            if tu and tu.get("total"):
                t["uses"] = tu["total"]
                if tu.get("eagerCalls"):
                    t["eagerCalls"] = tu["eagerCalls"]
                if tu.get("lazyCalls"):
                    t["lazyCalls"] = tu["lazyCalls"]

    for a in atlas["agents"]:
        au = by_agent.get(a["name"]) or _empty_usage()
        a["usage"] = {"total": au["total"], "sessions": au["sessions"]}

    for p in atlas["plugins"]:
        pu = by_plugin.get(p["name"]) or {"total": 0, "skillUses": 0, "mcpUses": 0, "agentUses": 0, "lastUsedAt": ""}
        p["usage"] = pu
        p["pruneCandidate"] = (pu["total"] == 0) and (p.get("weight") == "Heavy" or p.get("skillCount", 0) >= 8)

    atlas["analytics"] = {
        "localHost": ana.get("localHost", ""),
        "filter": ana.get("filter", {"days": 0, "host": "all"}),
        "scanInfo": ana.get("scanInfo"),
        "summary": ana.get("summary", {}),
        "hosts": ana.get("hosts", []),
        "peerSync": ana.get("peerSync", []),
        "timeline14d": ana.get("timeline14d", []),
        "topSkills": (ana.get("topSkills") or [])[:20],
        "topModes": (ana.get("topModes") or [])[:12],
        "topMcpTools": (ana.get("topMcpTools") or [])[:20],
        "topAgents": (ana.get("topAgents") or [])[:10],
        "pruneCandidates": ana.get("pruneCandidates", []),
    }

    installed_names = {s["name"].lower() for s in atlas["skills"]}
    skill_icon_map = {s["name"].lower(): s.get("iconKey", "kind:skill") for s in atlas["skills"]}
    enriched_rules = []
    for r in routes_cfg.get("rules") or []:
        sk = str(r.get("skill") or "").strip().lstrip("/")
        su = by_skill.get(sk) or _empty_usage()
        rc = dict(r)
        rc["installed"] = sk.lower() in installed_names
        rc["iconKey"] = skill_icon_map.get(sk.lower(), "kind:skill")
        rc["totalUses"] = su["total"]
        rc["autoRoutedUses"] = su["autoRouted"]
        rc["lastUsedAt"] = su["lastUsedAt"]
        enriched_rules.append(rc)
    atlas["autoRoutes"] = {
        "enabled": routes_enabled,
        "updatedAt": routes_cfg.get("updatedAt", ""),
        "rules": enriched_rules,
    }


def build_atlas(
    include_analytics: bool = True,
    days: int = 0,
    host_filter: str = "",
    hours: int = 0,
    surface_filter: str = "all",
    initial_tab: str = "pulse",
    initial_subtab: str = "",
    full: bool = False,
) -> dict:
    """Build the Command Deck v3.0 Atlas with slice-on-demand hydration (<250ms, <=240KB cold open)."""
    os_key = current_os_key()
    route = resolve_initial_tab(initial_tab, initial_subtab)
    active_pillar = route["tab"]

    plugins = []
    plugins_icon_meta = []
    plugins_by_name = {}
    skills = []
    seen_skill_names: Set[str] = set()
    agents = []
    rules = []
    hooks = []
    needed_icons: Set[str] = set()
    disabled_plugins = _load_disabled_plugins()

    # 0. Global user rules (~/.gemini/config/AGENTS.md or ~/.gemini/GEMINI.md -> RULE[user_global])
    for cand in (CONFIG_ROOT / "AGENTS.md", GEMINI_ROOT / "GEMINI.md", CONFIG_ROOT / "GEMINI.md"):
        if cand.is_file():
            lines, est_tok, furi, preview = _file_metrics(cand)
            rules.append({
                "plugin": "RULE[user_global]",
                "iconKey": "kind:rule",
                "file": cand.name,
                "path": str(cand),
                "fileUri": furi,
                "lines": lines,
                "estTokens": est_tok,
                "preview": preview,
            })
            break

    # 1. Built-in skills
    if (BUILTIN_ROOT / "skills").exists():
        for sf in sorted((BUILTIN_ROOT / "skills").glob("*/SKILL.md")):
            txt = sf.read_text(encoding="utf-8", errors="replace")
            fm = parse_frontmatter(txt)
            if _is_slash_disabled(fm):
                continue
            sname = fm.get("name") or sf.parent.name
            seen_skill_names.add(sname)
            desc = re.sub(r"\s+", " ", fm.get("description") or "").strip()
            ik = _skill_icon_key(sname, "builtin")
            needed_icons.add(ik)
            skills.append({
                "name": sname,
                "slash": f"/{sname}",
                "plugin": "builtin",
                "category": classify_domain("builtin", sname, os_key=os_key),
                "iconKey": ik,
                "description": desc[:200],
                "path": str(sf),
                "jitDisabled": False,
                "skillEstTokens": max(1, round(len(txt) / 4)),
            })

    # 2. Global standalone skills (~/.gemini/config/skills/)
    if (CONFIG_ROOT / "skills").exists():
        for sf in sorted((CONFIG_ROOT / "skills").glob("*/SKILL.md")):
            txt = sf.read_text(encoding="utf-8", errors="replace")
            fm = parse_frontmatter(txt)
            if _is_slash_disabled(fm):
                continue
            sname = fm.get("name") or sf.parent.name
            if sname in seen_skill_names:
                continue
            seen_skill_names.add(sname)
            ik = _skill_icon_key(sname, "user-skills")
            needed_icons.add(ik)
            skills.append({
                "name": sname,
                "slash": f"/{sname}",
                "plugin": "user-skills",
                "category": classify_domain("user", sname, os_key=os_key),
                "iconKey": ik,
                "description": re.sub(r"\s+", " ", fm.get("description") or "").strip()[:200],
                "path": str(sf),
                "jitDisabled": False,
                "skillEstTokens": max(1, round(len(txt) / 4)),
            })

    # 3. Installed plugins (including JIT-disabled plugins tagged cleanly instead of dropped!)
    mcp_tool_counts_by_prefix: Dict[str, int] = {}
    if MCP_CACHE_ROOT.exists():
        for srv_dir in MCP_CACHE_ROOT.iterdir():
            if srv_dir.is_dir():
                cnt = len(list(srv_dir.glob("*.json")))
                prefix = srv_dir.name.split("_", 1)[0]
                mcp_tool_counts_by_prefix[prefix] = mcp_tool_counts_by_prefix.get(prefix, 0) + cnt
                mcp_tool_counts_by_prefix[srv_dir.name] = cnt

    if PLUGINS_ROOT.exists():
        for pdir in sorted(PLUGINS_ROOT.iterdir()):
            if not pdir.is_dir():
                continue
            pj = pdir / ".antigravity-plugin" / "plugin.json"
            if not pj.exists():
                pj = pdir / "plugin.json"
            manifest = {}
            if pj.exists():
                try:
                    manifest = json.loads(strip_jsonc(pj.read_text(encoding="utf-8", errors="replace")))
                except Exception:
                    manifest = {}
            pname = manifest.get("name") or pdir.name
            is_jit_disabled = (pdir.name in disabled_plugins) or (pname in disabled_plugins)
            disp = manifest.get("displayName") or pname
            pdesc = re.sub(r"\s+", " ", manifest.get("description") or "").strip()
            cat = classify_domain(pname, pdesc, os_key=os_key)
            p_icon = icons_mod.resolve_plugin_icon(pdir, pname, manifest)
            plugins_icon_meta.append({"name": pname, "dir": pdir.name, "icon": p_icon})
            needed_icons.add(pname)

            sfiles = collect_skill_files_for_plugin(pdir, manifest)
            enabled_skill_count = 0
            for sf in sfiles:
                txt = sf.read_text(encoding="utf-8", errors="replace")
                fm = parse_frontmatter(txt)
                if _is_slash_disabled(fm):
                    continue
                sname = fm.get("name") or (sf.parent.name if sf.parent.name != "skills" else pname)
                if sname in seen_skill_names:
                    continue
                seen_skill_names.add(sname)
                enabled_skill_count += 1
                ik = _skill_icon_key(sname, pname)
                needed_icons.add(ik)
                skills.append({
                    "name": sname,
                    "slash": f"/{sname}",
                    "plugin": pname,
                    "pluginDir": pdir.name,
                    "category": classify_domain(pname, sname, os_key=os_key),
                    "iconKey": ik,
                    "description": re.sub(r"\s+", " ", fm.get("description") or "").strip()[:200],
                    "path": str(sf),
                    "jitDisabled": is_jit_disabled,
                    "skillEstTokens": max(1, round(len(txt) / 4)),
                })

            afiles = list((pdir / "agents").glob("*.md")) if (pdir / "agents").exists() else []
            if not is_jit_disabled:
                for af in sorted(afiles):
                    txt = af.read_text(encoding="utf-8", errors="replace")
                    fm = parse_frontmatter(txt)
                    aname = fm.get("name") or af.stem
                    a_icon = f"agent:{aname}" if f"agent:{aname}" in icons_mod.CUSTOM_ICONS else pname
                    needed_icons.add(a_icon)
                    agents.append({
                        "name": aname,
                        "plugin": pname,
                        "iconKey": a_icon,
                        "mainAgent": fm.get("mainAgent", "true") != "false",
                        "subagent": fm.get("subagent", "true") != "false",
                        "description": re.sub(r"\s+", " ", fm.get("description") or "").strip()[:200],
                        "path": str(af),
                    })

            rfiles = []
            if (pdir / "rules").exists():
                rfiles.extend(sorted((pdir / "rules").glob("*.md")))
            if (pdir / "GEMINI.md").exists():
                rfiles.append(pdir / "GEMINI.md")
            plugin_rule_tokens = 0
            if not is_jit_disabled:
                for rf in rfiles:
                    lines, est_tok, furi, preview = _file_metrics(rf)
                    plugin_rule_tokens += est_tok
                    rules.append({
                        "plugin": pname,
                        "iconKey": pname,
                        "file": rf.name,
                        "path": str(rf),
                        "fileUri": furi,
                        "lines": lines,
                        "estTokens": est_tok,
                        "preview": preview,
                    })

            plugin_hooks_added = 0
            if not is_jit_disabled:
                for hcand in (pdir / "hooks.json", pdir / "hooks" / "hooks.json"):
                    if not hcand.exists():
                        continue
                    try:
                        hj = json.loads(strip_jsonc(hcand.read_text(encoding="utf-8", errors="replace")))
                        h_lines, h_tok, h_uri, _ = _file_metrics(hcand)
                        for hname, hcfg in hj.items():
                            if isinstance(hcfg, dict) and hcfg.get("enabled") is not False:
                                evs = [k for k in hcfg.keys() if k != "enabled"]
                                if evs:
                                    hooks.append({
                                        "plugin": pname,
                                        "iconKey": pname,
                                        "name": hname,
                                        "events": evs,
                                        "path": str(hcand),
                                        "fileUri": h_uri,
                                        "lines": h_lines,
                                        "estTokens": h_tok,
                                    })
                                    plugin_hooks_added += 1
                    except Exception:
                        pass

            mcp_tools_n = mcp_tool_counts_by_prefix.get(pname, 0)
            weight_score = enabled_skill_count * 2 + (mcp_tools_n // 5)
            weight = "Heavy" if weight_score >= 25 else ("Medium" if weight_score >= 8 else "Lean")

            p_entry = {
                "name": pname,
                "displayName": disp,
                "dir": pdir.name,
                "category": cat,
                "iconKey": pname,
                "iconSource": p_icon.get("source", "generated"),
                "description": pdesc[:190],
                "skillCount": enabled_skill_count,
                "mcpToolCount": mcp_tools_n,
                "agentCount": len(afiles),
                "ruleCount": len(rfiles),
                "ruleEstTokens": plugin_rule_tokens,
                "hasHooks": plugin_hooks_added > 0,
                "jitDisabled": is_jit_disabled,
                "weight": weight,
                "weightScore": weight_score,
                "customizationLink": f"customization://{pdir.name}",
            }
            plugins.append(p_entry)
            plugins_by_name[pname] = p_entry
            plugins_by_name[pdir.name] = p_entry

    # Built-in agents (with M#11569 disabled guardrail on browser)
    builtin_agents = [
        {"name": "self", "plugin": "builtin", "iconKey": "agent:self", "mainAgent": False, "subagent": True, "description": "Cloned subagent inheriting the full parent toolset, system prompt, and model for parallel background execution."},
        {"name": "image-generator", "plugin": "builtin", "iconKey": "agent:image-generator", "mainAgent": False, "subagent": True, "description": "Generates or edits images from a descriptive brief and saves PNG/WebP outputs."},
        {"name": "research", "plugin": "builtin", "iconKey": "agent:research", "mainAgent": False, "subagent": True, "description": "Read-only sandboxed subagent for broad codebase exploration and file survey without cluttering main context."},
        {"name": "browser", "plugin": "builtin", "iconKey": "agent:browser", "mainAgent": False, "subagent": True, "description": "Disabled by M#11569 — use external Chrome Canary (:9223) + 1Password Bot vault.", "disabledReason": "M#11569: Built-in browser subagent disabled. Use external Chrome Canary (:9223)."},
    ]
    agents = builtin_agents + agents

    # 4. MCP Servers & Tools from ~/.gemini/antigravity/mcp/
    mcp_servers = []
    total_mcp_tools = 0
    if MCP_CACHE_ROOT.exists():
        for srv_dir in sorted(MCP_CACHE_ROOT.iterdir()):
            if not srv_dir.is_dir():
                continue
            tlist = []
            for tf in sorted(srv_dir.glob("*.json")):
                try:
                    tdata = json.loads(tf.read_text(encoding="utf-8", errors="replace"))
                    tname = tdata.get("name") or tf.stem
                    tentry: Dict[str, Any] = {"name": tname}
                    if active_pillar == "capabilities" or full:
                        tdesc = re.sub(r"\s+", " ", tdata.get("description") or "").strip()
                        tdesc = re.sub(r"^This is a tool from the [^\s]+ MCP server\.\s*", "", tdesc)
                        tentry["summary"] = tdesc[:110]
                    tlist.append(tentry)
                except Exception:
                    tlist.append({"name": tf.stem})
            total_mcp_tools += len(tlist)
            disp_title, desc, ico_key, srv_cat = icons_mod.describe_mcp_server(srv_dir.name, tlist, plugins_by_name, os_key)
            needed_icons.add(ico_key)
            mcp_servers.append({
                "server": srv_dir.name,
                "plugin": srv_dir.name.split("_", 1)[0],
                "title": disp_title,
                "description": desc[:160],
                "iconKey": ico_key,
                "category": srv_cat,
                "toolCount": len(tlist),
                "tools": tlist,
            })

    total_rule_tokens = sum(r.get("estTokens", 0) for r in rules)
    stats = {
        "pluginCount": len(plugins),
        "enabledPluginCount": sum(1 for p in plugins if not p.get("jitDisabled")),
        "jitPluginCount": sum(1 for p in plugins if p.get("jitDisabled")),
        "skillCount": len(skills),
        "activeSkillCount": sum(1 for s in skills if not s.get("jitDisabled")),
        "coreModeCount": len(CORE_MODES),
        "mcpServerCount": len(mcp_servers),
        "mcpToolCount": total_mcp_tools,
        "agentCount": len(agents),
        "ruleCount": len(rules),
        "ruleEstTokens": total_rule_tokens,
        "hookCount": len(hooks),
    }

    if active_pillar == "input" or full:
        for ak in icons_mod._APP_ICON_CANDIDATES:
            needed_icons.add(f"app:{ak}")
    if active_pillar == "system" or full:
        for sk in icons_mod.CUSTOM_ICONS:
            if sk.startswith(("sys:", "status:")):
                needed_icons.add(sk)

    icon_registry = icons_mod.build_icon_registry(plugins_icon_meta, needed_keys=needed_icons)

    atlas: Dict[str, Any] = {
        "version": "3.1.0",
        "platform": os_key,
        "stats": stats,
        "icons": icon_registry,
        "synonyms": SYNONYMS,
        "coreModes": [dict(m) for m in CORE_MODES],
        "plugins": plugins,
        "skills": skills,
        "mcpServers": mcp_servers,
        "agents": agents,
        "rules": rules,
        "hooks": hooks,
        "pulseAdvisor": advisor_mod.get_advisor_status(),
    }

    if include_analytics:
        try:
            # Fast SQLite read (refresh=False on cold open avoids multi-hundred-ms transcript rescan; explicit Rescan/analytics refreshes)
            ana = analytics_mod.query_analytics(
                atlas=atlas,
                days=days,
                host_filter=host_filter,
                refresh=bool(full or active_pillar == "analytics"),
            )
            routes_cfg = analytics_mod.load_auto_routes()
            _attach_analytics(atlas, ana, routes_cfg)
        except Exception as exc:
            atlas["analytics"] = {"error": str(exc), "summary": {}}
            atlas["autoRoutes"] = {"enabled": True, "rules": []}

        # Slice-on-demand hydration: hydrate ONLY the active pillar + ultra-fast stubs for inactive pillars
        if full or active_pillar == "analytics":
            try:
                atlas["tokenBurn"] = token_mod.query_token_burn(
                    days=days, hours=hours, host_filter=host_filter or "all",
                    surface_filter=surface_filter or "all", top_n=35, refresh=bool(full),
                )
            except Exception as exc:
                atlas["tokenBurn"] = {"error": str(exc), "summary": {}}
            try:
                import telemetry_insights as ti_mod  # noqa: E402
                atlas["telemetrySynthesis"] = ti_mod.get_synthesis_status()
            except Exception:
                atlas["telemetrySynthesis"] = {"status": "idle"}
            try:
                import cache_forensics as cf_mod  # noqa: E402
                atlas["cacheForensics"] = cf_mod.compute_cache_forensics(days=30)
            except Exception:
                atlas["cacheForensics"] = {"totalBusts": 0, "byCause": [], "workspaceKnees": []}
        else:
            try:
                atlas["tokenBurn"] = token_mod.query_pulse_burn_rollup()
            except Exception as exc:
                atlas["tokenBurn"] = {"isPulseStub": True, "error": str(exc), "summary": {}}

        if full or active_pillar in ("pulse", "analytics"):
            try:
                import harness_advisor as ha_mod  # noqa: E402
                ha_snap = ha_mod.build_harness_advisor(
                    burn_rollup=atlas.get("tokenBurn"),
                    include_heavy_sessions=bool(full or active_pillar == "analytics"),
                )
                if active_pillar == "pulse" and not full:
                    # Compact <1.2KB fuel & routing snapshot on Pulse cold open
                    atlas["harnessAdvisor"] = {
                        "fuel": ha_snap["fuel"],
                        "bestCodeHarness": ha_snap["bestCodeHarness"],
                        "routingMatrix": ha_snap["routingMatrix"][:2],
                    }
                else:
                    atlas["harnessAdvisor"] = ha_snap
            except Exception:
                atlas["harnessAdvisor"] = {}

        if full or active_pillar == "capabilities":
            try:
                import route_miner as rm_mod  # noqa: E402
                atlas["routeMiner"] = rm_mod.load_cached_miner_state()
            except Exception:
                atlas["routeMiner"] = {"summary": {}, "proposals": []}
            try:
                import rule_diet_auditor as rd_mod  # noqa: E402
                atlas["ruleDiet"] = rd_mod.audit_always_on_rules(atlas["rules"], atlas["plugins"])
            except Exception:
                atlas["ruleDiet"] = {}

        if full or active_pillar == "hex":
            try:
                atlas["dictationAudit"] = dictation_mod.load_cached_audit(auto_run_if_missing=True)
            except Exception as exc:
                atlas["dictationAudit"] = {"error": str(exc), "summary": {}}
            try:
                import hex_annotate_studio as hex_ann_mod  # noqa: E402
                atlas["hexAnnotate"] = hex_ann_mod.build_hex_annotate_studio()
            except Exception:
                atlas["hexAnnotate"] = {"captures": [], "captureCount": 0}
            try:
                import say_it_once as sio_mod  # noqa: E402
                atlas["sayItOnce"] = sio_mod.build_say_it_once_plan(audit=atlas.get("dictationAudit"))
            except Exception:
                atlas["sayItOnce"] = {"bundleCount": 0, "bundles": []}
        else:
            atlas["dictationAudit"] = _fast_dictation_stub()

        if full or active_pillar == "input":
            try:
                atlas["shortcutsAtlas"] = shortcuts_mod.build_shortcuts_atlas()
            except Exception as exc:
                atlas["shortcutsAtlas"] = {"error": str(exc), "summary": {}, "shortcuts": [], "conflicts": []}
        else:
            atlas["shortcutsAtlas"] = _fast_shortcuts_stub()

        if full or active_pillar == "system":
            try:
                atlas["systemInventory"] = sysinv_mod.build_system_inventory()
            except Exception as exc:
                atlas["systemInventory"] = {"error": str(exc), "summary": {}, "binaries": [], "apps": [], "shellPlugins": [], "ecosystem": {}, "services": []}
        else:
            atlas["systemInventory"] = _fast_system_stub()

        if full or active_pillar == "omni":
            try:
                atlas["omniStudio"] = omni_mod.build_omni_studio()
            except Exception as exc:
                atlas["omniStudio"] = {"error": str(exc), "runtime": {"active": False}, "counts": {}, "notes": [], "events": [], "sessions": []}
        else:
            atlas["omniStudio"] = _fast_omni_stub()

    # Dynamic validated playbook recipes (zero /browser, zero dead skills) + Turn-1 context budget
    atlas["contextBudget"] = compute_context_budget(atlas)
    playbook = recipes_mod.build_playbook_recipes(atlas, os_key=os_key, compact=not full)
    atlas["playbookRecipes"] = playbook

    return atlas
