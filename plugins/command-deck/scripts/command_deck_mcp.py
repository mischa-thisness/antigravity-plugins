#!/usr/bin/env python3
"""
Command Deck v3.0 MCP Server + SEP-1865 Interactive App + CLI.

Modularized architecture:
  - `ui_bundle.py` + `ui/{styles.css,shell.html,js/*.js}`: mtime_ns-cached SEP-1865 UI assembly
  - `atlas_builder.py`: slice-on-demand hydration (<250ms / <=240KB cold open), zero-"Other"
    Sovereign taxonomy, Turn-1 context budget, and 100% legacy tab-alias compatibility
  - `agy_worker.py`: shared single-flight flock + AGENT_BRIDGE_DEPTH=1 + --json-schema Gemini engine
  - `recipes_catalog.py` & `pulse_advisor.py`: dynamic Playbook (0 banned/dead skills) & Pulse Advisor
  - Sibling domain engines: omni_studio, shortcuts_atlas, keychron_control, dictation_audit,
    system_inventory, command_deck_analytics, burn_telemetry, jit_plugins, command_deck_icons.

Pure Python 3.9+ stdlib — zero external dependencies.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import atlas_builder as builder_mod  # noqa: E402
import burn_telemetry as token_mod  # noqa: E402
import command_deck_analytics as analytics_mod  # noqa: E402
import command_deck_icons as icons_mod  # noqa: E402
import dictation_audit as dictation_mod  # noqa: E402
import jit_plugins as jit_mod  # noqa: E402
import keychron_control as keychron_mod  # noqa: E402
import omni_studio as omni_mod  # noqa: E402
import pulse_advisor as advisor_mod  # noqa: E402
import shortcuts_atlas as shortcuts_mod  # noqa: E402
import system_inventory as sysinv_mod  # noqa: E402
import ui_bundle as ui_mod  # noqa: E402

APP_URI = "ui://command-deck/atlas.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}
APP_UI_META = {
    "ui": {
        "prefersBorder": False,
        "csp": {
            "resourceDomains": ["https://www.gstatic.com"],
        },
    }
}

# Re-export canonical constants & helpers for backward compatibility with existing tests/importers
GEMINI_ROOT = builder_mod.GEMINI_ROOT
CONFIG_ROOT = builder_mod.CONFIG_ROOT
PLUGINS_ROOT = builder_mod.PLUGINS_ROOT
BUILTIN_ROOT = builder_mod.BUILTIN_ROOT
MCP_CACHE_ROOT = builder_mod.MCP_CACHE_ROOT
SYNONYMS = builder_mod.SYNONYMS
CORE_MODES = builder_mod.CORE_MODES
LEGACY_TAB_MAP = builder_mod.LEGACY_TAB_MAP

current_os_key = builder_mod.current_os_key
classify_domain = builder_mod.classify_domain
strip_jsonc = builder_mod.strip_jsonc
parse_frontmatter = builder_mod.parse_frontmatter
build_atlas = builder_mod.build_atlas
compute_context_budget = builder_mod.compute_context_budget
resolve_initial_tab = builder_mod.resolve_initial_tab

# Module-level assembled HTML string (backward-compatible with test_omni_studio.py & test_shortcuts_atlas.py)
ATLAS_HTML = ui_mod.get_atlas_html()


def get_atlas_html() -> str:
    return ui_mod.get_atlas_html()


def search_atlas(atlas: dict, query: str, limit: int = 18) -> dict:
    raw_tokens = [t for t in re.split(r"[^a-z0-9_-]+", query.lower()) if len(t) >= 2]
    expanded = set(raw_tokens)
    for t in raw_tokens:
        for syn in SYNONYMS.get(t, []):
            expanded.add(syn)

    def score_text(primary: str, secondary: str) -> int:
        p_low = primary.lower()
        s_low = secondary.lower()
        sc = 0
        if query.lower().strip() and query.lower().strip() in p_low:
            sc += 30
        for tok in raw_tokens:
            if tok in p_low:
                sc += 14
            elif tok in s_low:
                sc += 6
        for tok in expanded - set(raw_tokens):
            if tok in p_low:
                sc += 8
            elif tok in s_low:
                sc += 3
        return sc

    matched_modes = []
    for m in atlas["coreModes"]:
        sc = score_text(f"{m['slash']} {m['title']}", f"{m['when']} {m['example']}")
        if sc > 0:
            matched_modes.append((sc, m))
    matched_modes.sort(key=lambda x: x[0], reverse=True)

    matched_skills = []
    for s in atlas["skills"]:
        sc = score_text(f"{s['name']} {s['plugin']}", f"{s['description']} {s['category']}")
        if sc > 0:
            matched_skills.append((sc, s))
    matched_skills.sort(key=lambda x: x[0], reverse=True)

    matched_tools = []
    for srv in atlas["mcpServers"]:
        for t in srv["tools"]:
            sc = score_text(f"{srv['server']} {srv.get('title', '')} {t['name']}", f"{t['summary']} {srv.get('description', '')}")
            if sc > 0:
                matched_tools.append((sc, {"server": srv["server"], "tool": t["name"], "summary": t["summary"], "uses": t.get("uses", 0)}))
    matched_tools.sort(key=lambda x: x[0], reverse=True)

    matched_agents = []
    for a in atlas["agents"]:
        sc = score_text(f"{a['name']} {a['plugin']}", a["description"])
        if sc > 0:
            matched_agents.append((sc, a))
    matched_agents.sort(key=lambda x: x[0], reverse=True)

    matched_system = []
    sys_inv = atlas.get("systemInventory")
    if not sys_inv or sys_inv.get("isStub"):
        sys_inv = sysinv_mod.build_system_inventory(include_services=False)
    try:
        matched_system = sysinv_mod.search_system_inventory(sys_inv, query=query, kind="all", limit=min(limit, 12))
    except Exception:
        matched_system = []

    return {
        "query": query,
        "core_modes": [x[1] for x in matched_modes[:4]],
        "skills": [x[1] for x in matched_skills[:limit]],
        "mcp_tools": [x[1] for x in matched_tools[:limit]],
        "agents": [x[1] for x in matched_agents[:5]],
        "system_items": matched_system,
    }


def _validate_mcp_segment(seg: str, label: str) -> str:
    s = seg.strip()
    if (
        not s or s in (".", "..") or ".." in s or "/" in s or "\\" in s
        or "\x00" in s or any(ch in s for ch in ("*", "?", "[", "]"))
    ):
        raise ValueError(f"Invalid MCP {label}: {seg}")
    return s


def _ensure_within_root(candidate: Path, root: Path) -> Path:
    resolved_root = root.resolve()
    resolved_cand = candidate.resolve()
    try:
        resolved_cand.relative_to(resolved_root)
    except ValueError:
        raise ValueError("Path escapes allowed root")
    return resolved_cand


def inspect_item(atlas: dict, kind: str, target: str) -> dict:
    raw_target = target.strip()
    if kind == "skill":
        t = raw_target.lstrip("/")
        for s in atlas["skills"]:
            if s["name"] == t or s["slash"].lstrip("/") == t:
                body = Path(s["path"]).read_text(encoding="utf-8", errors="replace")[:12000]
                return {"kind": "skill", "name": s["name"], "plugin": s["plugin"], "path": s["path"], "usage": s.get("usage"), "content": body}
        raise ValueError(f"Skill not found: {target}")
    if kind == "rule":
        for r in atlas["rules"]:
            if r["path"] == raw_target or f"{r['plugin']}/{r['file']}" == raw_target:
                rp = Path(r["path"])
                try:
                    safe_p = _ensure_within_root(rp, GEMINI_ROOT)
                except ValueError:
                    # Allow ~/.gemini/config/AGENTS.md symlinked to ~/.agents/AGENTS.md
                    if rp.parent.resolve() == CONFIG_ROOT.resolve() and rp.name in ("AGENTS.md", "GEMINI.md"):
                        safe_p = rp.resolve()
                    else:
                        raise
                body = safe_p.read_text(encoding="utf-8", errors="replace")[:16000]
                return {
                    "kind": "rule", "plugin": r["plugin"], "file": r["file"], "path": str(safe_p),
                    "lines": r.get("lines", 0), "estTokens": r.get("estTokens", 0), "content": body,
                }
        raise ValueError(f"Rule not found: {target}")
    if kind == "hook":
        for h in atlas["hooks"]:
            if h["path"] == raw_target or f"{h['plugin']}/{h['name']}" == raw_target:
                safe_p = _ensure_within_root(Path(h["path"]), GEMINI_ROOT)
                body = safe_p.read_text(encoding="utf-8", errors="replace")[:16000]
                return {
                    "kind": "hook", "plugin": h["plugin"], "name": h["name"], "events": h.get("events", []),
                    "path": str(safe_p), "content": body,
                }
        raise ValueError(f"Hook not found: {target}")
    if kind == "mcp_tool":
        if not raw_target or raw_target.startswith(("/", "\\")) or Path(raw_target).is_absolute():
            raise ValueError(f"Invalid MCP tool target: {target}")
        norm = raw_target.replace("\\", "/")
        if "/" in norm:
            if norm.count("/") != 1:
                raise ValueError(f"Invalid MCP tool target: {target}")
            srv_raw, tool_raw = norm.split("/", 1)
            srv = _validate_mcp_segment(srv_raw, "server")
            tool = _validate_mcp_segment(tool_raw, "tool")
            f = _ensure_within_root(MCP_CACHE_ROOT / srv / f"{tool}.json", MCP_CACHE_ROOT)
            if f.is_file():
                return {"kind": "mcp_tool", "server": srv, "schema": json.loads(f.read_text(encoding="utf-8", errors="replace"))}
            raise ValueError(f"MCP tool schema not found: {target}")
        tool = _validate_mcp_segment(norm, "tool")
        if MCP_CACHE_ROOT.exists():
            for srv_dir in sorted(MCP_CACHE_ROOT.iterdir()):
                if not srv_dir.is_dir():
                    continue
                try:
                    f = _ensure_within_root(srv_dir / f"{tool}.json", MCP_CACHE_ROOT)
                except ValueError:
                    continue
                if f.is_file():
                    return {"kind": "mcp_tool", "server": srv_dir.name, "schema": json.loads(f.read_text(encoding="utf-8", errors="replace"))}
        raise ValueError(f"MCP tool schema not found: {target}")
    if kind == "plugin":
        t = raw_target.lstrip("/")
        for p in atlas["plugins"]:
            if p["name"] == t or p["dir"] == t:
                pskills = [s for s in atlas["skills"] if s["plugin"] == p["name"]]
                return {"kind": "plugin", "plugin": p, "skills": pskills}
        raise ValueError(f"Plugin not found: {target}")
    raise ValueError(f"Unsupported kind: {kind}")


def handle_autoroute_manage(args: dict) -> dict:
    action = str(args.get("action") or "list").strip().lower()
    cfg = analytics_mod.load_auto_routes()

    if action == "list":
        return {"ok": True, "autoRoutes": cfg}
    if action == "test":
        prompt = str(args.get("prompt") or "")
        matches = analytics_mod.match_auto_routes(prompt, config=cfg)
        return {"ok": True, "prompt": prompt, "matches": matches, "globalEnabled": bool(cfg.get("enabled", True))}
    if action == "set_global":
        cfg["enabled"] = bool(args.get("enabled", True))
        analytics_mod.save_auto_routes(cfg)
        return {"ok": True, "autoRoutes": cfg}
    if action == "toggle":
        rid = str(args.get("rule_id") or "").strip()
        if not rid:
            raise ValueError("rule_id is required")
        found = False
        for r in cfg.get("rules") or []:
            if r.get("id") == rid:
                r["enabled"] = bool(args.get("enabled", not r.get("enabled", True)))
                found = True
                break
        if not found:
            raise ValueError(f"Auto-route rule not found: {rid}")
        analytics_mod.save_auto_routes(cfg)
        return {"ok": True, "autoRoutes": cfg}
    if action == "upsert":
        skill = str(args.get("skill") or "").strip().lstrip("/")
        if not skill:
            raise ValueError("skill is required")
        rid = str(args.get("rule_id") or re.sub(r"[^a-z0-9_-]+", "-", skill.lower())).strip("-") or "custom-rule"
        patterns = args.get("patterns")
        if isinstance(patterns, str):
            patterns = [p.strip() for p in patterns.splitlines() if p.strip()]
        if not isinstance(patterns, list) or not patterns:
            raise ValueError("At least one regex or phrase pattern is required")
        clean_patterns = []
        for pat in patterns:
            ps = str(pat).strip()
            if not ps:
                continue
            try:
                re.compile(ps, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(f"Invalid regex pattern '{ps}': {exc}")
            clean_patterns.append(ps)
        if not clean_patterns:
            raise ValueError("At least one non-empty pattern is required")
        examples = args.get("examples") or []
        if isinstance(examples, str):
            examples = [x.strip() for x in examples.split(",") if x.strip()]
        entry = {
            "id": rid, "skill": skill, "label": str(args.get("label") or f"Auto-route -> /{skill}").strip(),
            "enabled": bool(args.get("enabled", True)), "max_prompt_chars": int(args.get("max_prompt_chars", 360) or 0),
            "patterns": clean_patterns, "examples": examples,
            "notes": str(args.get("notes") or "Custom natural-language auto-routing rule.").strip(),
        }
        rules_list = cfg.setdefault("rules", [])
        replaced = False
        for i, existing in enumerate(rules_list):
            if existing.get("id") == rid:
                rules_list[i] = entry
                replaced = True
                break
        if not replaced:
            rules_list.insert(0, entry)
        analytics_mod.save_auto_routes(cfg)
        return {"ok": True, "rule": entry, "autoRoutes": cfg}
    if action == "delete":
        rid = str(args.get("rule_id") or "").strip()
        before = len(cfg.get("rules") or [])
        cfg["rules"] = [r for r in (cfg.get("rules") or []) if r.get("id") != rid]
        if len(cfg["rules"]) == before:
            raise ValueError(f"Auto-route rule not found: {rid}")
        if rid in {r.get("id") for r in analytics_mod.DEFAULT_AUTO_ROUTES}:
            cfg["deletedDefaults"] = sorted(set(cfg.get("deletedDefaults") or []) | {rid})
        analytics_mod.save_auto_routes(cfg)
        return {"ok": True, "deleted": rid, "autoRoutes": cfg}
    if action == "reset":
        cfg = analytics_mod.reset_auto_routes()
        return {"ok": True, "autoRoutes": cfg}
    if action in ("mine", "accept_proposal", "dismiss_proposal"):
        try:
            import route_miner as rm_mod  # noqa: E402
            if action == "mine":
                res = rm_mod.run_deterministic_mining()
                return {"ok": True, "routeMiner": res}
            pid = str(args.get("rule_id") or args.get("proposal_id") or "").strip()
            if action == "accept_proposal":
                return rm_mod.accept_proposal(pid)
            return rm_mod.dismiss_proposal(pid)
        except ImportError:
            return {"ok": False, "error": "route_miner module not yet installed."}
    raise ValueError(f"Unsupported action: {action}")


def handle_jit_manage(args: dict) -> dict:
    action = str(args.get("action") or "status").strip().lower()
    if action == "convert_to_jit":
        plugin = str(args.get("plugin") or "").strip()
        if not plugin:
            raise ValueError("plugin is required")
        if plugin in jit_mod._PROTECTED_SECURITY_PLUGINS:
            return {"ok": False, "error": f"Refused: {plugin} is a protected core security/system plugin."}
        jit_names = {entry["plugin"] for entry in jit_mod.JIT_CATALOG}
        if plugin not in jit_names:
            return {"ok": False, "error": f"Plugin '{plugin}' is not in JIT_CATALOG."}
        try:
            cfg = jit_mod._load_config_for_write()
        except jit_mod.ConfigUnreadable as exc:
            return {"ok": False, "error": str(exc)}
        plugins_cfg = cfg.setdefault("plugins", {})
        entry = plugins_cfg.get(plugin)
        if not isinstance(entry, dict):
            entry = {}
        entry["enabled"] = False
        plugins_cfg[plugin] = entry
        jit_mod._save_config(cfg)
        return {"ok": True, "plugin": plugin, "enabled": False}
    if action == "clean_orphan_cache":
        server = _validate_mcp_segment(str(args.get("server") or ""), "server")
        target_dir = _ensure_within_root(MCP_CACHE_ROOT / server, MCP_CACHE_ROOT)
        if target_dir.is_dir():
            shutil.rmtree(target_dir)
            return {"ok": True, "removed": server}
        return {"ok": False, "error": f"Cache dir not found: {server}"}
    if action in ("rule_diet_audit", "rule_diet_run"):
        import rule_diet_auditor as rd_mod  # noqa: E402
        atlas = build_atlas(include_analytics=True, initial_tab="capabilities", full=False)
        if action == "rule_diet_run":
            job = rd_mod.start_rule_diet_audit(atlas["rules"], atlas["plugins"], force=bool(args.get("force", False)))
            return {"ok": bool(job.get("ok", True)), "ruleDiet": rd_mod.audit_always_on_rules(atlas["rules"], atlas["plugins"]), "dietJob": job}
        return {"ok": True, "ruleDiet": rd_mod.audit_always_on_rules(atlas["rules"], atlas["plugins"])}
    return {"ok": True, "catalog": [e["plugin"] for e in jit_mod.JIT_CATALOG]}


def get_tools(os_key: str = None) -> list:
    k = os_key or current_os_key()
    find_ex = "'make slides', 'peer mesh', 'omarchy', 'calendar', '1password'" if k == "linux" else "'make slides', 'peer mesh', 'calendar', '1password'"
    inspect_ex = "Skill name ('wrap'), MCP tool ('homelab_netops/homelab_status'), plugin name, or rule/hook path."
    return [
        {
            "name": "open_command_deck",
            "title": "Command",
            "description": "Open the visual Command v3.0 MCP App (7-pillar cockpit: Pulse, Omni Studio, Input & Mouse Matrix, Hex Studio, Capabilities & Context Budget, 4-Tier System Runtime Atlas, and Unified Tufte Analytics). Preserves 100% legacy tab/subtab aliases.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "filter_query": {"type": "string", "description": "Optional initial search query."},
                    "tab": {
                        "type": "string",
                        "enum": [
                            "pulse", "omni", "input", "hex", "capabilities", "system", "analytics",
                            "starter", "shortcuts", "tokens", "dictation", "skills", "mcp", "plugins", "autoroute", "agents",
                        ],
                        "description": "Optional initial pillar or legacy tab alias (all 12 legacy tabs + 7 v3.0 pillars supported).",
                    },
                    "subtab": {
                        "type": "string",
                        "enum": ["usage", "tokens", "dictation", "overview", "sessions", "voice"],
                        "description": "Optional subcategory ('usage', 'tokens', 'dictation', 'overview', 'sessions', 'voice').",
                    },
                    "days": {"type": "integer", "description": "Optional analytics window in days (0 = all time, 1, 7, 30)."},
                    "hours": {"type": "integer", "description": "Optional rolling hour window for Token Burn (5, 24)."},
                    "host": {"type": "string", "description": "Optional host filter ('all', 'linux-x86-host', 'linux-arm-host')."},
                    "surface": {"type": "string", "enum": ["all", "app", "cli", "ide"]},
                },
            },
            "_meta": {
                "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "aux_pane", "title": "Command"},
                        {"type": "global", "title": "Command"},
                    ]
                },
            },
        },
        {
            "name": "atlas_find",
            "description": "Search across ALL installed Antigravity capabilities (skills, core slash modes, MCP tools, plugins, and subagents) by goal or keyword — including skills excluded from prompt budget.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": f"Plain-English goal or keyword (e.g., {find_ex})."},
                    "limit": {"type": "integer", "default": 12},
                },
                "required": ["query"],
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_inspect",
            "description": "Inspect the full SKILL.md of a skill, JSON schema of an MCP tool, components of a plugin, or full contents of an active rule (AGENTS.md/GEMINI.md) or hooks.json.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["skill", "mcp_tool", "plugin", "rule", "hook"]},
                    "target": {"type": "string", "description": inspect_ex},
                },
                "required": ["kind", "target"],
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_pulse_advisor",
            "description": "Run or poll Command Pulse's subscription-only detached Gemini Command Advisor ($0 API burn, single-flight flock, SHA-256 cached).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "run"], "default": "status"},
                    "force": {"type": "boolean", "default": False},
                    "model": {"type": "string", "default": "gemini-helium-high"},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_jit_manage",
            "description": "Convert eligible low-frequency JIT_CATALOG plugins into zero-idle-token JIT Standby or clean stale orphan MCP cache folders.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "convert_to_jit", "clean_orphan_cache", "rule_diet_audit", "rule_diet_run"], "default": "status"},
                    "plugin": {"type": "string"},
                    "server": {"type": "string"},
                    "force": {"type": "boolean", "default": False},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_analytics",
            "description": "Return live usage frequency analytics across slash commands, skills, MCP tools, subagents, and plugins with optional Peer Mesh sync.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "default": 0},
                    "host": {"type": "string", "default": "all"},
                    "sync_peers": {"type": "boolean", "default": False},
                    "top_n": {"type": "integer", "default": 25},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_autoroute_manage",
            "description": "Inspect, test, toggle, add, delete, reset, or transcript-mine natural-language Auto-Routing rules.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "test", "set_global", "toggle", "upsert", "delete", "reset", "mine", "accept_proposal", "dismiss_proposal"]},
                    "prompt": {"type": "string"},
                    "rule_id": {"type": "string"},
                    "enabled": {"type": "boolean"},
                    "skill": {"type": "string"},
                    "label": {"type": "string"},
                    "patterns": {"type": "array", "items": {"type": "string"}},
                    "examples": {"type": "array", "items": {"type": "string"}},
                    "notes": {"type": "string"},
                    "max_prompt_chars": {"type": "integer"},
                },
                "required": ["action"],
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_dictation_audit",
            "description": "Hex Studio & Dictation Audit: post-dictation human-edit diff miner, QuickJS 4-stage sandbox + 57+ test runner, spoken-slash drill, Hex Annotate capture gallery/route debugger, and 1:1 cross-host parity.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "status", "run", "add_vocab", "add_replacement", "sync_parity",
                            "sandbox_trace", "run_transform_tests", "record_drill",
                            "annotate_list", "annotate_inspect", "annotate_route", "annotate_compile",
                            "say_it_once_plan", "say_it_once_tdd", "say_it_once_apply", "say_it_once_compile",
                        ],
                        "default": "status",
                    },
                    "sync_peers": {"type": "boolean", "default": False},
                    "days": {"type": "integer", "default": 14},
                    "term": {"type": "string"},
                    "sounds_like": {"type": "string"},
                    "matched_phrase": {"type": "string"},
                    "output": {"type": "string"},
                    "phrase": {"type": "string"},
                    "target": {"type": "string"},
                    "matched": {"type": "boolean"},
                    "capture_id": {"type": "string"},
                    "mode": {"type": "string"},
                    "bundle": {"type": "object"},
                    "pattern": {"type": "string"},
                    "replacement": {"type": "string"},
                    "positive_input": {"type": "string"},
                    "positive_expected": {"type": "string"},
                    "negative_input": {"type": "string"},
                    "force": {"type": "boolean", "default": False},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_token_burn",
            "description": "Query lifetime & windowed Antigravity token burn telemetry, inspect turn-by-turn session curves, sync peers, or run Gemini Telemetry Synthesis.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["summary", "session", "sync_peers", "index", "synthesize", "cache_forensics", "harness_advisor", "harness_audit"], "default": "summary"},
                    "days": {"type": "integer", "default": 0},
                    "hours": {"type": "integer", "default": 0},
                    "host": {"type": "string", "default": "all"},
                    "surface": {"type": "string", "enum": ["all", "app", "cli", "ide"], "default": "all"},
                    "conversation_id": {"type": "string"},
                    "sync_peers": {"type": "boolean", "default": False},
                    "force_reindex": {"type": "boolean", "default": False},
                    "force": {"type": "boolean", "default": False},
                    "top_n": {"type": "integer", "default": 35},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_keychron",
            "description": "Keychron Q12 HE (VIA v12 raw HID) and M7 8K / Ultra-Link 8K mouse control.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "status", "discover", "mouse_status", "mouse_set", "kbd_status",
                            "kbd_get_key", "kbd_set_key", "kbd_dump_layer", "kbd_read_macros",
                            "kbd_set_macro", "kbd_backup", "benchmark", "open_launcher",
                        ],
                        "default": "status",
                    },
                    "polling_rate": {"type": "integer", "enum": [125, 500, 1000, 2000, 4000, 8000]},
                    "dpi": {"type": "integer"},
                    "lod": {"type": "number", "enum": [0.7, 1.0, 2.0]},
                    "ripple_control": {"type": "boolean"},
                    "angle_snap": {"type": "boolean"},
                    "motion_sync": {"type": "boolean"},
                    "layer": {"type": "integer"},
                    "row": {"type": "integer"},
                    "col": {"type": "integer"},
                    "keycode": {"type": "string"},
                    "slot": {"type": "integer"},
                    "actions": {"type": "array", "items": {"type": "object"}},
                    "packets": {"type": "integer", "default": 200},
                    "backup_path": {"type": "string"},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_shortcuts",
            "description": "Input & Mouse Studio: Keychron Q12 HE + M7 8K Per-App Mouse Matrix (<2ms Lua reload), zero-keylogger Shortcut Counter, opt-in 30m Mouse-Miss Practice Lease, 60s Mouse+Key SM-2 Quiz, and Gemini Input Coach.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "summary", "search", "hardware", "conflicts", "toggle_pin", "toggle_mastered",
                            "add_custom", "delete_custom", "export_markdown",
                            "save_mouse_bind", "start_practice", "stop_practice", "record_quiz_grade",
                            "set_quiz_passthrough", "start_ergonomics_coach", "coach_status",
                            "save_hw_profile", "apply_hw_profile",
                        ],
                        "default": "summary",
                    },
                    "query": {"type": "string"},
                    "layer": {"type": "string", "enum": ["all", "hardware", "personal", "voice_capture", "antigravity", "os_wm"], "default": "all"},
                    "limit": {"type": "integer", "default": 30},
                    "shortcut_id": {"type": "string"},
                    "title": {"type": "string"},
                    "keys": {"type": "string"},
                    "description": {"type": "string"},
                    "category": {"type": "string"},
                    "command": {"type": "string"},
                    "app_profile": {"type": "string"},
                    "slot_key": {"type": "string"},
                    "action_spec": {"type": "object"},
                    "minutes": {"type": "integer", "default": 30},
                    "grade": {"type": "integer"},
                    "reaction_ms": {"type": "integer"},
                    "enabled": {"type": "boolean"},
                    "force": {"type": "boolean"},
                    "dpi": {"type": "integer"},
                    "polling_rate": {"type": "integer"},
                    "motion_sync": {"type": "boolean"},
                    "auto_switch": {"type": "boolean"},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_system_inventory",
            "description": "4-Tier System & Runtime Atlas: de-aliased custom binaries with icons & hotkey links, desktop apps, Quickshell bar widgets, systemd --user health/RSS/failed units, and Gemini Script Optimizer.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["summary", "search", "binaries", "apps", "ecosystem", "services", "run_advisor", "advisor_status", "triage_diagnose", "triage_remediate"], "default": "summary"},
                    "query": {"type": "string"},
                    "kind": {"type": "string", "enum": ["all", "binaries", "apps", "shell", "ecosystem", "services"], "default": "all"},
                    "limit": {"type": "integer", "default": 25},
                    "force": {"type": "boolean", "default": False},
                    "unit": {"type": "string"},
                    "mode": {"type": "string", "default": "reset_failed"},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_omni_studio",
            "description": "Sole unified Omni Studio (M#11663): live stream, 25-session Quality & 7-bucket Friction Taxonomy, Rule Effectiveness & Bloat Auditor, Glossary, Neon XHigh Auditor, and omni-bench / replay drills.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "status", "add_note", "update_note", "train_helium", "control", "sync_peer",
                            "accept_queue", "dismiss_queue", "run_regressions", "capture_screen", "interact_screen",
                            "add_glossary", "delete_glossary", "accept_audit_proposal", "dismiss_audit_proposal",
                            "clear_audit_job", "audit_rules_bloat", "run_bench", "save_drill", "trace_cluster",
                        ],
                        "default": "status",
                    },
                    "async_job": {"type": "boolean", "default": True},
                    "term": {"type": "string"},
                    "aliases": {"type": "string"},
                    "proposal_index": {"type": "integer"},
                    "target_host": {"type": "string", "default": "local"},
                    "queue_id": {"type": "string"},
                    "session_id": {"type": "string"},
                    "friction_only": {"type": "boolean", "default": False},
                    "limit": {"type": "integer", "default": 180},
                    "kind": {"type": "string", "enum": ["rule", "todo", "bug"], "default": "rule"},
                    "area": {"type": "string", "default": "general"},
                    "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"], "default": "P2"},
                    "title": {"type": "string"},
                    "bad_behavior": {"type": "string"},
                    "good_behavior": {"type": "string"},
                    "source": {"type": "string", "default": "command-deck"},
                    "note_id": {"type": "string"},
                    "status": {"type": "string", "enum": ["active", "paused", "done", "delete"]},
                    "resolution": {"type": "string"},
                    "model": {"type": "string", "default": "gemini-4-neon-xhigh"},
                    "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"], "default": "xhigh"},
                    "apply": {"type": "boolean", "default": False},
                    "command": {"type": "string", "enum": ["live", "sandbox", "stop", "abort", "mute", "clear-canvas"]},
                    "suite": {"type": "string", "enum": ["regressions", "precision", "chaos", "drill"], "default": "regressions"},
                    "interact_op": {"type": "string", "enum": ["click", "type", "key", "draw", "panel", "launch"]},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "double": {"type": "boolean"},
                    "text": {"type": "string"},
                    "combos": {"type": "array", "items": {"type": "string"}},
                    "label": {"type": "string"},
                    "shape": {"type": "string", "enum": ["circle", "box", "callout"]},
                    "panel": {"type": "string"},
                    "refresh_screen": {"type": "boolean", "default": True},
                    "max_edge": {"type": "integer", "default": 1200},
                    "quality": {"type": "integer", "default": 66},
                    "tool": {"type": "string"},
                    "sample": {"type": "string"},
                    "force": {"type": "boolean", "default": False},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
    ]


TOOLS = get_tools()


def handle_tool(name: str, args: dict) -> dict:
    if name == "atlas_pulse_advisor":
        action = str(args.get("action") or "status").strip().lower()
        if action == "run":
            atlas = build_atlas(include_analytics=True, initial_tab="pulse", full=False)
            adv = advisor_mod.start_advisor_job(
                atlas,
                model=str(args.get("model") or "gemini-helium-high"),
                force=bool(args.get("force", False)),
            )
            res = {"ok": bool(adv.get("ok", True)), "advisor": adv}
        else:
            res = {"ok": True, "advisor": advisor_mod.get_advisor_status()}
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "atlas_jit_manage":
        res = handle_jit_manage(args)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "atlas_omni_studio":
        action = str(args.get("action") or "status").strip().lower()
        if action == "status":
            studio = omni_mod.build_omni_studio(
                session_id=str(args.get("session_id") or ""),
                limit=int(args.get("limit", 180) or 180),
                friction_only=bool(args.get("friction_only", False)),
                target_host=str(args.get("target_host") or "local"),
            )
            compact = {
                "ok": studio.get("ok", True), "host": studio.get("host"), "runtime": studio.get("runtime"),
                "counts": studio.get("counts"), "selectedSessionId": studio.get("selectedSessionId"),
                "transcriptStats": studio.get("transcriptStats"), "analytics": studio.get("analytics"),
            }
            return {"content": [{"type": "text", "text": json.dumps(compact, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": studio.get("ok", True), "omniStudio": studio}}
        dispatch = {
            "add_note": omni_mod.add_note_action,
            "update_note": omni_mod.update_note_action,
            "train_helium": omni_mod.train_helium_action,
            "control": omni_mod.control_omni_action,
            "accept_queue": omni_mod.accept_queue_action,
            "dismiss_queue": omni_mod.dismiss_queue_action,
            "run_regressions": omni_mod.run_regressions_action,
            "capture_screen": omni_mod.capture_screen_action,
            "interact_screen": omni_mod.interact_screen_action,
            "add_glossary": omni_mod.add_glossary_term_action,
            "delete_glossary": omni_mod.delete_glossary_term_action,
            "accept_audit_proposal": omni_mod.accept_audit_proposal_action,
            "dismiss_audit_proposal": omni_mod.dismiss_audit_proposal_action,
            "clear_audit_job": omni_mod.clear_audit_job_action,
        }
        if action == "sync_peer":
            res = omni_mod.sync_notes_peer_action()
        elif action in dispatch:
            res = dispatch[action](args)
        elif action == "audit_rules_bloat" and hasattr(omni_mod, "audit_rules_bloat_action"):
            res = omni_mod.audit_rules_bloat_action(args)
        elif action == "run_bench" and hasattr(omni_mod, "run_bench_action"):
            res = omni_mod.run_bench_action(args)
        elif action == "save_drill" and hasattr(omni_mod, "save_drill_action"):
            res = omni_mod.save_drill_action(args)
        elif action == "trace_cluster" and hasattr(omni_mod, "trace_cluster_root_cause_action"):
            res = omni_mod.trace_cluster_root_cause_action(args)
        else:
            raise ValueError(f"Unsupported atlas_omni_studio action: {action}")
        compact_out = {k: v for k, v in res.items() if k not in ("omniStudio", "screen")}
        return {"content": [{"type": "text", "text": json.dumps(compact_out, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "atlas_system_inventory":
        action = str(args.get("action") or "summary").strip().lower()
        if action in ("run_advisor", "advisor_status") and hasattr(sysinv_mod, "run_system_advisor_action"):
            res = sysinv_mod.run_system_advisor_action(args)
            return {"content": [{"type": "text", "text": json.dumps({k: v for k, v in res.items() if k != "systemInventory"}, indent=2, ensure_ascii=False)}], "structuredContent": res}
        if action in ("triage_diagnose", "triage_remediate"):
            import systemd_triage as st_mod  # noqa: E402
            u = str(args.get("unit") or "").strip()
            if action == "triage_diagnose":
                res = st_mod.diagnose_unit_deep(u, force=bool(args.get("force", False)))
            else:
                res = st_mod.safe_remediate_unit(u, mode=str(args.get("mode") or "reset_failed"))
            inv_after = sysinv_mod.build_system_inventory()
            res["systemInventory"] = inv_after
            return {"content": [{"type": "text", "text": json.dumps({k: v for k, v in res.items() if k != "systemInventory"}, indent=2, ensure_ascii=False)}], "structuredContent": res}
        inv = sysinv_mod.build_system_inventory()
        if action == "search":
            hits = sysinv_mod.search_system_inventory(inv, query=str(args.get("query") or ""), kind=str(args.get("kind") or "all"), limit=int(args.get("limit", 25) or 25))
            res = {"ok": True, "count": len(hits), "matches": hits}
            return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}
        if action in ("binaries", "apps", "ecosystem", "services"):
            payload = {"ok": True, "summary": inv["summary"], action: inv[action]}
            return {"content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": True, "systemInventory": inv}}
        compact = {"ok": True, "summary": inv["summary"], "binaryNames": [b["name"] for b in inv["binaries"]], "shellPluginIds": [p["id"] for p in inv["shellPlugins"]]}
        sys_icons = icons_mod.build_icon_registry([], needed_keys={k for k in icons_mod.CUSTOM_ICONS if k.startswith(("sys:", "status:"))})
        return {"content": [{"type": "text", "text": json.dumps(compact, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": True, "systemInventory": inv, "icons": sys_icons}}

    if name == "atlas_shortcuts":
        action = str(args.get("action") or "summary").strip().lower()
        if action == "summary":
            sa = shortcuts_mod.build_shortcuts_atlas()
            app_icons = icons_mod.build_icon_registry([], needed_keys={f"app:{k}" for k in icons_mod._APP_ICON_CANDIDATES})
            compact = {"ok": True, "summary": sa["summary"], "conflicts": sa["conflicts"]}
            return {"content": [{"type": "text", "text": json.dumps(compact, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": True, "shortcutsAtlas": sa, "icons": app_icons}}
        if action == "search":
            sa = shortcuts_mod.build_shortcuts_atlas()
            hits = shortcuts_mod.search_shortcuts(sa, query=str(args.get("query") or ""), layer=str(args.get("layer") or "all"), limit=int(args.get("limit", 30) or 30))
            res = {"ok": True, "count": len(hits), "matches": hits}
            return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}
        if action == "hardware":
            sa = shortcuts_mod.build_shortcuts_atlas()
            res = {"ok": True, "hardware": sa["hardware"], "personalConfig": sa["personalConfig"], "hex": sa["hex"]}
            return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}
        if action == "conflicts":
            sa = shortcuts_mod.build_shortcuts_atlas()
            res = {"ok": True, "conflictCount": len(sa["conflicts"]), "conflicts": sa["conflicts"], "unbinds": (sa.get("personalConfig") or {}).get("unbinds") or []}
            return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}
        if action == "toggle_pin":
            res = shortcuts_mod.toggle_pin(str(args.get("shortcut_id") or ""))
            return {"content": [{"type": "text", "text": json.dumps({"ok": True, "shortcutId": res["shortcutId"], "pinned": res["pinned"]}, indent=2)}], "structuredContent": res}
        if action == "toggle_mastered":
            res = shortcuts_mod.toggle_mastered(str(args.get("shortcut_id") or ""))
            return {"content": [{"type": "text", "text": json.dumps({"ok": True, "shortcutId": res["shortcutId"], "mastered": res["mastered"]}, indent=2)}], "structuredContent": res}
        if action == "add_custom":
            res = shortcuts_mod.add_custom_shortcut(
                title=str(args.get("title") or ""), keys=str(args.get("keys") or ""),
                description=str(args.get("description") or ""), category=str(args.get("category") or "Custom Personal Notes"),
                command=str(args.get("command") or ""),
            )
            return {"content": [{"type": "text", "text": json.dumps({"ok": True, "added": res["added"]}, indent=2)}], "structuredContent": res}
        if action == "delete_custom":
            res = shortcuts_mod.delete_custom_shortcut(str(args.get("shortcut_id") or ""))
            return {"content": [{"type": "text", "text": json.dumps({"ok": True, "deleted": res["deleted"]}, indent=2)}], "structuredContent": res}
        if action == "export_markdown":
            md = shortcuts_mod.export_markdown()
            return {"content": [{"type": "text", "text": md}], "structuredContent": {"ok": True, "markdown": md}}
        if action in ("save_mouse_bind", "start_practice", "stop_practice", "record_quiz_grade", "set_quiz_passthrough", "start_ergonomics_coach", "coach_status", "save_hw_profile", "apply_hw_profile"):
            if hasattr(shortcuts_mod, "handle_input_studio_action"):
                res = shortcuts_mod.handle_input_studio_action(action, args)
                return {"content": [{"type": "text", "text": json.dumps({k: v for k, v in res.items() if k != "shortcutsAtlas"}, indent=2, ensure_ascii=False)}], "structuredContent": res}
            return {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": "Input studio action handler pending"})}], "structuredContent": {"ok": False}}
        raise ValueError(f"Unsupported atlas_shortcuts action: {action}")

    if name == "atlas_keychron":
        action = str(args.get("action") or "status").strip().lower()
        kmap = {
            "status": lambda: keychron_mod.full_status(),
            "discover": lambda: keychron_mod.discover_devices(),
            "mouse_status": lambda: keychron_mod.mouse_status(),
            "mouse_set": lambda: keychron_mod.mouse_set(polling_rate=args.get("polling_rate"), dpi=args.get("dpi"), lod=args.get("lod"), ripple_control=args.get("ripple_control"), angle_snap=args.get("angle_snap"), motion_sync=args.get("motion_sync")),
            "kbd_status": lambda: keychron_mod.kbd_status(),
            "kbd_get_key": lambda: keychron_mod.kbd_get_key(int(args["layer"]), int(args["row"]), int(args["col"])),
            "kbd_set_key": lambda: keychron_mod.kbd_set_key(int(args["layer"]), int(args["row"]), int(args["col"]), args["keycode"]),
            "kbd_dump_layer": lambda: keychron_mod.kbd_dump_layer(int(args.get("layer", 0))),
            "kbd_read_macros": lambda: keychron_mod.kbd_read_macros(),
            "kbd_set_macro": lambda: keychron_mod.kbd_set_macro(int(args["slot"]), list(args.get("actions") or [])),
            "kbd_backup": lambda: keychron_mod.kbd_backup(out_path=args.get("backup_path")),
            "benchmark": lambda: keychron_mod.benchmark_usb_hid(int(args.get("packets", 200) or 200)),
            "open_launcher": lambda: keychron_mod.open_launcher(),
        }
        if action not in kmap:
            raise ValueError(f"Unsupported atlas_keychron action: {action}")
        res = kmap[action]()
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "atlas_dictation_audit":
        action = str(args.get("action") or "status").strip().lower()
        days = int(args.get("days", 14) or 14)
        sync_peers = bool(args.get("sync_peers", False))
        hex_ann_data = None
        try:
            import hex_annotate_studio as hex_ann_mod  # noqa: E402
        except ImportError:
            hex_ann_mod = None
        if action == "status":
            audit = dictation_mod.load_cached_audit(auto_run_if_missing=True)
            if hex_ann_mod is not None:
                hex_ann_data = hex_ann_mod.build_hex_annotate_studio()
            try:
                import say_it_once as sio_mod  # noqa: E402
                sio_data = sio_mod.build_say_it_once_plan(audit=audit)
            except Exception:
                sio_data = {"bundleCount": 0, "bundles": []}
            res = {"ok": True, "audit": audit, "hexAnnotate": hex_ann_data, "sayItOnce": sio_data}
        elif action == "run":
            audit = dictation_mod.run_full_audit(sync_peers=sync_peers, days=days)
            if hex_ann_mod is not None:
                hex_ann_data = hex_ann_mod.build_hex_annotate_studio()
            try:
                import say_it_once as sio_mod  # noqa: E402
                sio_data = sio_mod.build_say_it_once_plan(audit=audit)
            except Exception:
                sio_data = {"bundleCount": 0, "bundles": []}
            res = {"ok": True, "audit": audit, "hexAnnotate": hex_ann_data, "sayItOnce": sio_data}
        elif action == "add_vocab":
            res = dictation_mod.add_vocab_everywhere(term=str(args.get("term") or ""), sounds_like=str(args.get("sounds_like") or ""), sync_peers=bool(args.get("sync_peers", True)))
        elif action == "add_replacement":
            res = dictation_mod.add_replacement_everywhere(matched_phrase=str(args.get("matched_phrase") or ""), output=str(args.get("output") or ""), sync_peers=bool(args.get("sync_peers", True)))
        elif action == "sync_parity":
            res = dictation_mod.sync_hex_parity_to_peers()
        elif action == "sandbox_trace" and hasattr(dictation_mod, "run_quickjs_sandbox"):
            res = {"ok": True, "trace": dictation_mod.run_quickjs_sandbox(str(args.get("phrase") or ""))}
        elif action == "run_transform_tests" and hasattr(dictation_mod, "run_transform_regressions"):
            res = {"ok": True, "testSuite": dictation_mod.run_transform_regressions()}
        elif action == "record_drill" and hasattr(dictation_mod, "record_drill_attempt"):
            res = dictation_mod.record_drill_attempt(str(args.get("target") or ""), bool(args.get("matched", False)))
        elif action == "annotate_list" and hex_ann_mod is not None:
            res = {"ok": True, "hexAnnotate": hex_ann_mod.build_hex_annotate_studio()}
        elif action == "annotate_inspect" and hex_ann_mod is not None:
            res = {"ok": True, "capture": hex_ann_mod.inspect_capture(str(args.get("capture_id") or ""))}
        elif action == "annotate_route" and hex_ann_mod is not None:
            res = {"ok": True, "routeResult": hex_ann_mod.debug_annotate_route(str(args.get("target") or ""))}
        elif action == "annotate_compile" and hex_ann_mod is not None:
            res = hex_ann_mod.compile_capture_action(
                str(args.get("capture_id") or ""),
                mode=str(args.get("mode") or "auto"),
                force=bool(args.get("force", False)),
            )
            res["hexAnnotate"] = hex_ann_mod.build_hex_annotate_studio()
        elif action in ("say_it_once_plan", "say_it_once_tdd", "say_it_once_apply", "say_it_once_compile"):
            import say_it_once as sio_mod  # noqa: E402
            if action == "say_it_once_plan":
                res = {"ok": True, "sayItOnce": sio_mod.build_say_it_once_plan()}
            elif action == "say_it_once_tdd":
                res = sio_mod.verify_quickjs_rule_tdd(
                    str(args.get("pattern") or ""),
                    str(args.get("replacement") or ""),
                    str(args.get("positive_input") or ""),
                    str(args.get("positive_expected") or ""),
                    str(args.get("negative_input") or "Verify regular English text stays untouched."),
                )
            elif action == "say_it_once_apply":
                res = sio_mod.apply_coordinated_bundle(dict(args.get("bundle") or {}), sync_peers=bool(args.get("sync_peers", False)))
                res["sayItOnce"] = sio_mod.build_say_it_once_plan()
            else:
                job = sio_mod.start_say_it_once_compiler(force=bool(args.get("force", False)))
                res = {"ok": bool(job.get("ok", True)), "compilerJob": job, "sayItOnce": sio_mod.build_say_it_once_plan()}
        else:
            raise ValueError(f"Unsupported dictation audit action: {action}")
        return {"content": [{"type": "text", "text": json.dumps({k: v for k, v in res.items() if k not in ("audit", "hexAnnotate")}, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "atlas_token_burn":
        action = str(args.get("action") or "summary").strip().lower()
        days = int(args.get("days", 0) or 0)
        hours = int(args.get("hours", 0) or 0)
        host = str(args.get("host") or "all").strip()
        surface = str(args.get("surface") or "all").strip().lower()
        top_n = int(args.get("top_n", 35) or 35)

        if action == "synthesize":
            try:
                import telemetry_insights as ti_mod  # noqa: E402
                res = ti_mod.start_telemetry_synthesis(force=bool(args.get("force", False)))
                return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": bool(res.get("ok", True)), "telemetrySynthesis": res}}
            except ImportError:
                return {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": "telemetry_insights pending"})}], "structuredContent": {"ok": False}}

        if action == "cache_forensics":
            import cache_forensics as cf_mod  # noqa: E402
            cf = cf_mod.compute_cache_forensics(days=days or 30)
            return {"content": [{"type": "text", "text": json.dumps(cf, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": True, "cacheForensics": cf}}

        if action in ("harness_advisor", "harness_audit"):
            import harness_advisor as ha_mod  # noqa: E402
            if action == "harness_audit":
                job = ha_mod.start_harness_routing_audit(force=bool(args.get("force", False)))
                ha = ha_mod.build_harness_advisor()
                return {"content": [{"type": "text", "text": json.dumps(job, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": bool(job.get("ok", True)), "harnessAdvisor": ha, "advisorJob": job}}
            ha = ha_mod.build_harness_advisor()
            return {"content": [{"type": "text", "text": json.dumps(ha, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": True, "harnessAdvisor": ha}}

        if action == "session":
            detail = token_mod.query_session_detail(str(args.get("conversation_id") or ""))
            compact = {"conversationId": detail["conversationId"], "title": detail["title"], "summary": detail["summary"], "stepsCount": len(detail["steps"])}
            return {"content": [{"type": "text", "text": json.dumps(compact, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": True, "sessionDetail": detail}}

        sync_res = None
        if action == "index":
            token_mod.index_local_token_usage(force_reindex=bool(args.get("force_reindex", False)))
        elif action == "sync_peers" or args.get("sync_peers"):
            sync_res = token_mod.sync_token_peers(bidirectional=True)

        tb = token_mod.query_token_burn(days=days, hours=hours, host_filter=host, surface_filter=surface, top_n=top_n, refresh=(action != "index"))
        try:
            import cache_forensics as cf_mod  # noqa: E402
            cf_data = cf_mod.compute_cache_forensics(days=days or 30)
        except Exception:
            cf_data = None
        try:
            import harness_advisor as ha_mod  # noqa: E402
            ha_data = ha_mod.build_harness_advisor(burn_rollup=tb)
        except Exception:
            ha_data = None
        compact_text = {"localHost": tb.get("localHost"), "windows": tb.get("windows"), "summary": tb.get("summary"), "byModel": tb.get("byModel")}
        return {"content": [{"type": "text", "text": json.dumps(compact_text, indent=2, ensure_ascii=False)}], "structuredContent": {"ok": True, "tokenBurn": tb, "cacheForensics": cf_data, "harnessAdvisor": ha_data, "peerSyncResult": sync_res}}

    if name == "atlas_autoroute_manage":
        res = handle_autoroute_manage(args)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "atlas_analytics":
        days = int(args.get("days", 0) or 0)
        host = str(args.get("host") or "all").strip()
        top_n = int(args.get("top_n", 25) or 25)
        sync_res = analytics_mod.sync_with_peers() if args.get("sync_peers") else None
        atlas = build_atlas(include_analytics=True, days=days, host_filter=host, initial_tab="analytics")
        ana_compact = dict(atlas["analytics"])
        ana_compact["topSkills"] = ana_compact.get("topSkills", [])[:top_n]
        ana_compact["topMcpTools"] = ana_compact.get("topMcpTools", [])[:top_n]
        return {
            "content": [{"type": "text", "text": json.dumps({"analytics": ana_compact, "peerSyncResult": sync_res}, indent=2, ensure_ascii=False)}],
            "structuredContent": {"atlas": atlas, "analytics": ana_compact, "peerSyncResult": sync_res},
        }

    days = int(args.get("days", 0) or 0)
    hours = int(args.get("hours", 0) or 0)
    host = str(args.get("host") or "all").strip()
    surface = str(args.get("surface") or "all").strip().lower()
    tab = (args.get("tab") or "pulse").strip()
    subtab = (args.get("subtab") or "").strip()

    if name == "open_command_deck":
        atlas = build_atlas(
            include_analytics=True, days=days, host_filter=host, hours=hours,
            surface_filter=surface, initial_tab=tab, initial_subtab=subtab, full=False,
        )
        fq = (args.get("filter_query") or "").strip()
        if fq:
            atlas["initialFilterQuery"] = fq
        atlas["initialTab"] = tab
        if subtab:
            atlas["initialSubtab"] = subtab
        st = atlas["stats"]
        asum = (atlas.get("analytics") or {}).get("summary") or {}
        tsum = (atlas.get("tokenBurn") or {}).get("summary") or {}
        budget = atlas.get("contextBudget") or {}
        summary = (
            f"Command v3.0 ready (pillar: {resolve_initial_tab(tab, subtab)['tab']}): "
            f"{st['pluginCount']} plugins ({st['jitPluginCount']} JIT), "
            f"{st['skillCount']} skills, {st['mcpServerCount']} MCP servers ({st['mcpToolCount']} tools), "
            f"{st['ruleCount']} rules (~{st['ruleEstTokens']} tok/turn), Turn-1 budget ~{budget.get('totalEstTokens', 0):,} tok. "
            f"Analytics: {asum.get('totalSkillUses', 0)} skill runs ({asum.get('autoTriggerPct', 0)}% auto) · "
            f"Burn: {round((tsum.get('total', 0) or 0) / 1e9, 2)}B tok ({tsum.get('cacheHitPct', 0)}% cache hit)."
        )
        return {"content": [{"type": "text", "text": summary}], "structuredContent": atlas}

    if name == "atlas_find":
        atlas = build_atlas(include_analytics=True, initial_tab="pulse", full=False)
        res = search_atlas(atlas, args.get("query", ""), limit=int(args.get("limit", 12)))
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "atlas_inspect":
        atlas = build_atlas(include_analytics=False, initial_tab="pulse", full=False)
        res = inspect_item(atlas, args["kind"], args["target"])
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}]}

    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: dict, use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def _read_exact(stream, length: int) -> bytes:
    buf = bytearray()
    while len(buf) < length:
        chunk = stream.read(length - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def serve_stdio() -> None:
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        try:
            if raw.lower().startswith(b"content-length:"):
                use_cl = True
                length = int(raw.split(b":", 1)[1].strip())
                while True:
                    sep = sys.stdin.buffer.readline()
                    if sep in (b"\r\n", b"\n", b""):
                        break
                body = _read_exact(sys.stdin.buffer, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}, use_cl)
            continue

        if not isinstance(msg, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}, use_cl)
            continue

        method = msg.get("method")
        req_id = msg.get("id")
        if req_id is None:
            continue
        try:
            if method == "initialize":
                cp = (msg.get("params") or {}).get("protocolVersion", "2025-03-26")
                proto = cp if cp in SUPPORTED_PROTOCOLS else "2025-03-26"
                result = {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False, "subscribe": False}},
                    "serverInfo": {"name": "command-deck-atlas", "version": "3.1.0"},
                    "instructions": "Command v3.0 7-pillar operational cockpit: Pulse, Omni Studio, Input & Mouse Matrix, Hex Studio, Capabilities & Context Budget, 4-Tier System Runtime Atlas, and Unified Tufte Analytics.",
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": get_tools()}
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    result = handle_tool(params.get("name", ""), params.get("arguments") or {})
                except Exception as exc:
                    result = {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
            elif method == "resources/list":
                result = {
                    "resources": [{
                        "uri": APP_URI, "name": "Command",
                        "description": "Command v3.0 7-pillar interactive MCP App.",
                        "mimeType": "text/html;profile=mcp-app", "_meta": APP_UI_META,
                    }]
                }
            elif method == "resources/read":
                uri = (msg.get("params") or {}).get("uri", "")
                if uri == APP_URI:
                    result = {
                        "contents": [{
                            "uri": APP_URI, "mimeType": "text/html;profile=mcp-app",
                            "text": get_atlas_html(), "_meta": APP_UI_META,
                        }]
                    }
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}, use_cl)
                continue
            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}, use_cl)


def run_cli(query: str, show_analytics: bool = False, show_tokens: bool = False) -> None:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    atlas = build_atlas(include_analytics=True, initial_tab="analytics" if (show_analytics or show_tokens) else "pulse", full=show_tokens)
    st = atlas["stats"]
    ana = atlas.get("analytics") or {}
    asum = ana.get("summary") or {}
    tb = atlas.get("tokenBurn") or {}
    tsum = tb.get("summary") or {}
    print(
        f"=== Command v3.0 ({st['pluginCount']} plugins · {st['skillCount']} skills · "
        f"{st['mcpServerCount']} MCP servers · {st['mcpToolCount']} tools | "
        f"{asum.get('totalSkillUses', 0)} skill runs · {(tsum.get('total', 0) / 1e9):.2f}B tok · {tsum.get('cacheHitPct', 0)}% cache) ==="
    )
    if show_tokens:
        print(f"Turn-1 med: {tsum.get('turn1Median', 0):,} | Calls: {tsum.get('calls', 0):,} | Sessions: {tsum.get('sessions', 0)}")
        return
    if show_analytics:
        for s in (ana.get("topSkills") or [])[:15]:
            print(f"  {s['slash']:<26} {s['total']:>4}x  [{s['plugin']}]")
        return
    if not query:
        for g in atlas.get("playbookRecipes") or []:
            print(f"\n{g['group']}")
            for it in g["items"][:6]:
                print(f"  {it['cmd']:<26} {it['label']}")
        return
    res = search_atlas(atlas, query, limit=10)
    for s in res["skills"]:
        print(f"  {s['slash']:<28} {s['description'][:85]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", nargs="?", const="", default=None)
    parser.add_argument("--analytics", action="store_true")
    parser.add_argument("--tokens", action="store_true")
    ns = parser.parse_args()
    if ns.tokens:
        run_cli("", show_tokens=True)
    elif ns.analytics:
        run_cli("", show_analytics=True)
    elif ns.cli is not None:
        run_cli(ns.cli)
    else:
        serve_stdio()
