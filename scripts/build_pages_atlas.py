#!/usr/bin/env python3
"""Build the static OLED (#000000) Antigravity Plugins 14-Plugin / 278-Tool Schema Atlas Portal.

Reads all 14 plugins/*/plugin.json, mcp_config.json, README.md, skills/*/SKILL.md, agents/*.md,
hooks.json, rules/*.md, and mcp/antigravity_plugins_mcp.py (8 Manager MCP tools) to emit:
  - <out>/index.html        (OLED #000000 Interactive Schema Atlas & 1-Word App Showcase)
  - <out>/catalog.json      (Machine-readable 14-plugin / 278-tool / 33-skill schema catalog)
  - <out>/.nojekyll
  - <out>/assets/...        (Copied docs/assets/ visuals and per-plugin icons/screenshots)
  - <out>/demo/...          (Playable demo of the 8 MCP Apps on made-up data; see scripts/atlas_demo/)
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent / "atlas_demo"))
from build_demo import build_demo  # noqa: E402

REPO_URL = "https://github.com/mischa-thisness/antigravity-plugins"

# 1-word flagship MCP App showcase metadata (8 interactive SEP-1865 MCP Apps)
SHOWCASE_APPS: List[Dict[str, str]] = [
    {
        "word": "Cortex",
        "plugin": "cortex",
        "tool": "open_cortex_hub",
        "accent": "#A855F7",
        "tagline": "Hybrid RRF SQLite FTS5 memory vault, HippoRAG PPR, 60fps Knowledge Graph Studio & X Research.",
    },
    {
        "word": "Council",
        "plugin": "council",
        "tool": "open_council_hub",
        "accent": "#FF5E1A",
        "tagline": "Adversarial Executive Council deliberation chamber, empirical tie-breaker & SQLite Decision Ledger.",
    },
    {
        "word": "Research",
        "plugin": "deep-research",
        "tool": "open_research_hub",
        "accent": "#00E5FF",
        "tagline": "Multi-agent primary-source Deep Research observatory with Disconfirmation Skeptic & anti-laundering audit.",
    },
    {
        "word": "Command",
        "plugin": "command-deck",
        "tool": "open_command_deck",
        "accent": "#38BDF8",
        "tagline": "Capability Atlas, lifetime & windowed Token Burn telemetry, Hex Dictation Audit & NL auto-routing.",
    },
    {
        "word": "Life",
        "plugin": "life-os",
        "tool": "open_life_hub",
        "accent": "#00FF94",
        "tagline": "Cross-device personal ops, Plaid Money Manager, 7-pillar Privacy Command Center & statutory defense.",
    },
    {
        "word": "Homelab",
        "plugin": "homelab",
        "tool": "open_homelab_hub",
        "accent": "#FFB800",
        "tagline": "61-tool 11-tab 3D isometric NOC: Proxmox VE, OpenWrt + AdGuard, UniFi 2.5G + DOCSIS 3.1, Passive SPAN Zeek/JA4+, Smart Home & Tailscale.",
    },
    {
        "word": "Bitflux",
        "plugin": "bitflux",
        "tool": "open_cloud_hub",
        "accent": "#FF2A6D",
        "tagline": "Tri-Ultra (U1/U2/U3) AI token analytics, 90-day CU Radar, simultaneous Google Colab GPU/High-RAM telemetry & GCloud credits.",
    },
    {
        "word": "Bridge",
        "plugin": "grokbot-bridge",
        "tool": "open_grokbot_bridge",
        "accent": "#C084FC",
        "tagline": "Bidirectional Grok Bot <-> Antigravity bridge, authenticated HTTP daemon, webhooks & X Research Vault.",
    },
]

# Avoid literal marketing buzzwords in source and generated portal copy
BUZZWORD_REPLACEMENTS = [
    (re.compile(r"\b" + "sover" + r"eign-", re.IGNORECASE), ""),
    (re.compile(r"\b" + "sover" + r"eign\b", re.IGNORECASE), "self-hosted"),
    (re.compile(r"\b" + "zero-" + r"cloud\b", re.IGNORECASE), "offline-capable"),
    (re.compile(r"\b" + "local-" + r"first\b", re.IGNORECASE), "on-device"),
]


def clean_copy(text: str) -> str:
    out = (text or "").strip()
    for pat, rep in BUZZWORD_REPLACEMENTS:
        out = pat.sub(rep, out)
    return out


def _first_readme_summary(readme_path: Path) -> str:
    if not readme_path.is_file():
        return ""
    lines = readme_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    buf: List[str] = []
    for line in lines:
        s = line.strip()
        if not s:
            if buf:
                break
            continue
        if s.startswith(("#", "<", "!", "[![", "---", "```", "|")):
            continue
        if s.startswith(">"):
            s = s.lstrip(">").strip()
        buf.append(s)
        if len(" ".join(buf)) >= 220:
            break
    summary = re.sub(r"\s+", " ", " ".join(buf)).strip()
    summary = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", summary)
    return clean_copy(summary[:320])


def _load_mcp_introspector(repo_root: Path):
    mcp_dir = str(repo_root / "mcp")
    repo_str = str(repo_root)
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)
    if mcp_dir not in sys.path:
        sys.path.insert(0, mcp_dir)
    import antigravity_plugins_mcp as mcp_mod  # noqa: E402
    import install as inst_mod  # noqa: E402

    return mcp_mod, inst_mod


def collect_catalog(repo_root: Path, out_dir: Path) -> Dict[str, Any]:
    mcp_mod, inst_mod = _load_mcp_introspector(repo_root)

    # Copy top-level docs/assets visuals
    assets_out = out_dir / "assets"
    assets_out.mkdir(parents=True, exist_ok=True)
    docs_assets = repo_root / "docs" / "assets"
    copied_docs_assets: List[str] = []
    if docs_assets.is_dir():
        for fp in sorted(docs_assets.iterdir()):
            if fp.is_file() and fp.suffix.lower() in (".png", ".svg", ".jpg", ".webp", ".ico"):
                shutil.copy2(fp, assets_out / fp.name)
                copied_docs_assets.append(f"assets/{fp.name}")

    plugins_out: List[Dict[str, Any]] = []
    all_tools: List[Dict[str, Any]] = []
    all_skills: List[Dict[str, Any]] = []
    all_agents: List[Dict[str, Any]] = []

    plugin_mcp_servers = 0
    plugin_hooks = 0
    plugin_rules = 0

    for pname in inst_mod.ALL_PLUGINS:
        pdir = repo_root / "plugins" / pname
        manifest: Dict[str, Any] = {}
        pj = pdir / "plugin.json"
        if pj.is_file():
            manifest = json.loads(pj.read_text(encoding="utf-8"))

        plat = mcp_mod.plugin_platform_group(pname)
        servers = mcp_mod._extract_mcp_servers(pdir)
        skills = mcp_mod._extract_skills(pdir)
        agents = mcp_mod._extract_agents(pdir)
        hooks = [
            {
                "name": clean_copy(str(h.get("name", ""))),
                "enabled": bool(h.get("enabled", True)),
                "events": list(h.get("events", [])),
            }
            for h in mcp_mod._extract_hooks(pdir)
        ]
        rules = [f.name for f in sorted((pdir / "rules").glob("*.md"))] if (pdir / "rules").is_dir() else []
        env_vars = mcp_mod._extract_env_vars(pdir)

        # Copy plugin icon/logo/screenshot if present
        p_assets_dst = assets_out / "plugins" / pname
        icon_rel = ""
        screenshot_rel = ""
        p_assets_src = pdir / "assets"
        if p_assets_src.is_dir():
            for fn in ("icon.png", "logo.svg", "screenshot.png"):
                sf = p_assets_src / fn
                if sf.is_file():
                    p_assets_dst.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(sf, p_assets_dst / fn)
                    rel = f"assets/plugins/{pname}/{fn}"
                    if fn == "icon.png" and not icon_rel:
                        icon_rel = rel
                    elif fn == "logo.svg" and not icon_rel:
                        icon_rel = rel
                    elif fn == "screenshot.png":
                        screenshot_rel = rel

        clean_servers: List[Dict[str, Any]] = []
        tool_cnt = 0
        for srv in servers:
            srv_tools: List[Dict[str, Any]] = []
            for t in srv.get("tools", []):
                entry = {
                    "name": t["name"],
                    "description": clean_copy(t.get("description", "")),
                    "plugin": pname,
                    "display_name": clean_copy(str(manifest.get("displayName", pname))),
                    "server": srv["name"],
                    "platform": plat,
                    "kind": "plugin",
                    "script": srv.get("script", ""),
                }
                srv_tools.append(entry)
                all_tools.append(entry)
            tool_cnt += len(srv_tools)
            clean_servers.append(
                {
                    "name": srv["name"],
                    "command": srv.get("command", ""),
                    "script": srv.get("script", ""),
                    "env_keys": srv.get("env_keys", []),
                    "tool_count": len(srv_tools),
                    "tools": srv_tools,
                }
            )

        clean_skills: List[Dict[str, Any]] = []
        for sk in skills:
            sk_entry = {
                "name": sk["name"],
                "description": clean_copy(sk.get("description", "")),
                "path": f"plugins/{pname}/{sk['path']}",
                "plugin": pname,
                "platform": plat,
            }
            clean_skills.append(sk_entry)
            all_skills.append(sk_entry)

        clean_agents: List[Dict[str, Any]] = []
        for ag in agents:
            ag_entry = {
                "name": ag["name"],
                "description": clean_copy(ag.get("description", "")),
                "path": f"plugins/{pname}/{ag['path']}",
                "plugin": pname,
            }
            clean_agents.append(ag_entry)
            all_agents.append(ag_entry)

        plugin_mcp_servers += len(clean_servers)
        plugin_hooks += len(hooks)
        plugin_rules += len(rules)

        readme_summary = _first_readme_summary(pdir / "README.md")
        desc = clean_copy(str(manifest.get("description", ""))) or readme_summary

        plugins_out.append(
            {
                "name": pname,
                "display_name": clean_copy(str(manifest.get("displayName", pname))),
                "version": str(manifest.get("version", "")),
                "license": str(manifest.get("license", "MIT")),
                "platform": plat,
                "description": desc,
                "readme_summary": readme_summary,
                "icon": icon_rel,
                "screenshot": screenshot_rel,
                "mcp_servers": clean_servers,
                "skills": clean_skills,
                "agents": clean_agents,
                "hooks": hooks,
                "rules": rules,
                "env_vars": env_vars[:20],
                "counts": {
                    "mcp_servers": len(clean_servers),
                    "tools": tool_cnt,
                    "skills": len(clean_skills),
                    "agents": len(clean_agents),
                    "hooks": len(hooks),
                    "rules": len(rules),
                },
            }
        )

    # Append the 8 Manager MCP tools from mcp/antigravity_plugins_mcp.py
    manager_tools: List[Dict[str, Any]] = []
    for spec in getattr(mcp_mod, "TOOLS_SPEC", []):
        props = list(((spec.get("inputSchema") or {}).get("properties") or {}).keys())
        entry = {
            "name": spec["name"],
            "description": clean_copy(spec.get("description", "")),
            "plugin": "antigravity-plugins-manager",
            "display_name": "Plugin Manager MCP",
            "server": "antigravity-plugins",
            "platform": "portable",
            "kind": "manager",
            "script": "mcp/antigravity_plugins_mcp.py",
            "params": props,
            "inputSchema": spec.get("inputSchema", {}),
        }
        manager_tools.append(entry)
        all_tools.append(entry)

    # Hydrate 1-word showcase apps with live versions, counts & screenshots
    p_by_name = {p["name"]: p for p in plugins_out}
    apps_payload: List[Dict[str, Any]] = []
    for app in SHOWCASE_APPS:
        p = p_by_name.get(app["plugin"], {})
        apps_payload.append(
            {
                "word": app["word"],
                "plugin": app["plugin"],
                "tool": app["tool"],
                "accent": app["accent"],
                "tagline": app["tagline"],
                "version": p.get("version", ""),
                "tool_count": (p.get("counts") or {}).get("tools", 0),
                "skill_count": (p.get("counts") or {}).get("skills", 0),
                "icon": p.get("icon", ""),
                "screenshot": p.get("screenshot", ""),
            }
        )

    all_tools.sort(key=lambda x: (0 if x["kind"] == "manager" else 1, x["plugin"], x["name"]))
    all_skills.sort(key=lambda x: (x["plugin"], x["name"]))

    return {
        "schema": "antigravity-plugins-atlas/v1",
        "repo": "mischa-thisness/antigravity-plugins",
        "repo_url": REPO_URL,
        "manager_version": getattr(mcp_mod, "SERVER_VERSION", "1.1.0"),
        "docs_assets": copied_docs_assets,
        "totals": {
            "plugins": len(plugins_out),
            "mcp_servers": plugin_mcp_servers + 1,
            "plugin_mcp_servers": plugin_mcp_servers,
            "tools": len(all_tools),
            "plugin_tools": len(all_tools) - len(manager_tools),
            "manager_tools": len(manager_tools),
            "skills": len(all_skills),
            "agents": len(all_agents),
            "apps": len(apps_payload),
            "hooks": plugin_hooks,
            "rules": plugin_rules,
        },
        "apps": apps_payload,
        "plugins": plugins_out,
        "manager_tools": manager_tools,
        "tools": all_tools,
        "skills": all_skills,
        "agents": all_agents,
    }


def render_index_html(catalog: Dict[str, Any]) -> str:
    safe_json = json.dumps(catalog, ensure_ascii=False).replace("</", "<\\/")
    t = catalog["totals"]
    has_hero = "assets/hero-banner.png" in catalog["docs_assets"]
    has_arch = "assets/architecture.png" in catalog["docs_assets"]
    has_sc1 = "assets/showcase-mcp-apps-1.png" in catalog["docs_assets"]
    has_sc2 = "assets/showcase-mcp-apps-2.png" in catalog["docs_assets"]
    has_icon = "assets/icon.png" in catalog["docs_assets"]

    favicon = '<link rel="icon" href="assets/icon.png" />' if has_icon else ""
    hero_img = (
        '<img src="assets/hero-banner.png" alt="Antigravity Plugins OLED Neon Banner" class="hero-img" />'
        if has_hero
        else ""
    )
    arch_sec = (
        '<section class="panel"><div class="panel-head"><h2>Architecture &amp; Signal Flow</h2>'
        '<span class="badge b-cyan">Stdio + Streamable HTTP MCP · REST · SSE</span></div>'
        '<img src="assets/architecture.png" alt="Antigravity Plugins Architecture" class="full-img" /></section>'
        if has_arch
        else ""
    )
    sc_imgs = ""
    if has_sc1 or has_sc2:
        imgs = []
        if has_sc1:
            imgs.append('<img src="assets/showcase-mcp-apps-1.png" alt="Life, Command, Cortex and Research MCP Apps" class="full-img" />')
        if has_sc2:
            imgs.append('<img src="assets/showcase-mcp-apps-2.png" alt="Council, Homelab, Bitflux and Bridge MCP Apps" class="full-img" />')
        sc_imgs = '<div class="showcase-composites">' + "".join(imgs) + "</div>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Antigravity Plugins · {t['plugins']}-Plugin / {t['tools']}-Tool Interactive Schema Atlas</title>
  <meta name="description" content="Interactive OLED schema atlas across {t['plugins']} cross-platform Antigravity plugins, {t['mcp_servers']} MCP servers, {t['tools']} MCP tools, {t['skills']} skills, and {t['apps']} interactive MCP Apps." />
  {favicon}
  <style>
    :root {{
      --bg: #000000;
      --surface: #07080d;
      --surface-2: #0d1018;
      --border: #1b2130;
      --border-hi: #1d4e63;
      --text: #f3f6fb;
      --muted: #94a3b8;
      --cyan: #00E5FF;
      --violet: #A855F7;
      --emerald: #00FF94;
      --gold: #FFB800;
      --crimson: #FF2A6D;
      --orange: #FF5E1A;
      --mono: ui-monospace, "Cascadia Code", "SFMono-Regular", Menlo, Consolas, monospace;
      --sans: system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      background: var(--bg);
      color: var(--text);
      font-family: var(--sans);
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }}
    a {{ color: var(--cyan); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    code {{
      font-family: var(--mono);
      font-size: 0.85em;
      background: rgba(0, 229, 255, 0.1);
      border: 1px solid rgba(0, 229, 255, 0.24);
      border-radius: 5px;
      padding: 0.08rem 0.36rem;
      color: #a5f3fc;
    }}
    .wrap {{
      max-width: 1400px;
      margin: 0 auto;
      padding: 1.4rem 1.25rem 4rem;
    }}
    header.hero {{
      border: 1px solid var(--border-hi);
      border-radius: 16px;
      background: radial-gradient(circle at 86% 12%, rgba(0, 229, 255, 0.18), transparent 44%),
                  radial-gradient(circle at 12% 85%, rgba(168, 85, 247, 0.14), transparent 42%),
                  var(--surface);
      overflow: hidden;
      margin-bottom: 1.5rem;
    }}
    .hero-img {{
      display: block;
      width: 100%;
      height: auto;
      border-bottom: 1px solid var(--border);
    }}
    .hero-body {{
      padding: 1.45rem 1.7rem 1.6rem;
    }}
    .hero-row {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 1rem;
    }}
    h1 {{
      margin: 0;
      font-size: clamp(1.4rem, 2.6vw, 2.1rem);
      letter-spacing: -0.02em;
    }}
    .subtitle {{
      margin: 0.3rem 0 0;
      color: var(--muted);
      max-width: 78ch;
      font-size: 0.94rem;
    }}
    .btn-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.55rem;
    }}
    .btn {{
      display: inline-flex;
      align-items: center;
      gap: 0.4rem;
      padding: 0.5rem 0.88rem;
      border-radius: 9px;
      border: 1px solid var(--border-hi);
      background: #08121a;
      color: var(--text);
      font-size: 0.84rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .btn:hover {{
      text-decoration: none;
      border-color: var(--cyan);
      box-shadow: 0 0 14px rgba(0, 229, 255, 0.3);
    }}
    .btn-primary {{ background: var(--cyan); border-color: var(--cyan); color: #00141a; }}
    .telemetry-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 0.75rem;
      margin-top: 1.25rem;
    }}
    .stat-card {{
      background: #040509;
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 0.8rem 0.95rem;
    }}
    .stat-label {{
      font-family: var(--mono);
      font-size: 0.72rem;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--muted);
    }}
    .stat-val {{
      font-family: var(--mono);
      font-size: 1.48rem;
      font-weight: 700;
      margin-top: 0.2rem;
    }}
    .stat-sub {{
      font-family: var(--mono);
      font-size: 0.75rem;
      color: var(--muted);
    }}
    section.panel {{
      border: 1px solid var(--border);
      border-radius: 14px;
      background: var(--surface);
      padding: 1.35rem 1.45rem;
      margin-bottom: 1.45rem;
    }}
    .panel-head {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
      margin-bottom: 1rem;
    }}
    .panel-head h2 {{
      margin: 0;
      font-size: 1.18rem;
      letter-spacing: -0.01em;
    }}
    .badge {{
      display: inline-block;
      padding: 0.14rem 0.48rem;
      border-radius: 6px;
      font-family: var(--mono);
      font-size: 0.72rem;
      font-weight: 600;
    }}
    .b-cyan {{ background: rgba(0, 229, 255, 0.14); color: var(--cyan); border: 1px solid rgba(0, 229, 255, 0.35); }}
    .b-emerald {{ background: rgba(0, 255, 148, 0.14); color: var(--emerald); border: 1px solid rgba(0, 255, 148, 0.35); }}
    .b-violet {{ background: rgba(168, 85, 247, 0.14); color: #e9d5ff; border: 1px solid rgba(168, 85, 247, 0.35); }}
    .b-gold {{ background: rgba(255, 184, 0, 0.14); color: var(--gold); border: 1px solid rgba(255, 184, 0, 0.35); }}
    .b-crimson {{ background: rgba(255, 42, 109, 0.14); color: var(--crimson); border: 1px solid rgba(255, 42, 109, 0.35); }}
    .apps-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
      gap: 0.9rem;
    }}
    .app-card {{
      background: #040509;
      border: 1px solid var(--border);
      border-top: 3px solid var(--cyan);
      border-radius: 12px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }}
    .app-shot {{
      width: 100%;
      aspect-ratio: 16 / 9;
      object-fit: cover;
      display: block;
      background: #020205;
      border-bottom: 1px solid var(--border);
      cursor: pointer;
    }}
    .app-body {{
      padding: 0.9rem 1rem 1rem;
      display: flex;
      flex-direction: column;
      gap: 0.45rem;
      flex: 1;
    }}
    .app-title-row {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.5rem;
    }}
    .app-word {{
      font-size: 1.16rem;
      font-weight: 800;
      letter-spacing: -0.02em;
      display: flex;
      align-items: center;
      gap: 0.5rem;
    }}
    .app-icon {{
      width: 24px;
      height: 24px;
      border-radius: 6px;
    }}
    .app-tagline {{
      font-size: 0.83rem;
      color: var(--muted);
      margin: 0;
    }}
    .showcase-composites {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
      gap: 0.9rem;
      margin-top: 1rem;
    }}
    .full-img {{
      width: 100%;
      height: auto;
      display: block;
      border-radius: 10px;
      border: 1px solid var(--border);
    }}
    .controls-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.6rem;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 0.9rem;
    }}
    .search-input {{
      flex: 1 1 320px;
      max-width: 520px;
      background: #030408;
      border: 1px solid var(--border-hi);
      border-radius: 10px;
      color: var(--text);
      padding: 0.55rem 0.85rem;
      font-family: var(--mono);
      font-size: 0.88rem;
    }}
    .search-input:focus {{ outline: none; border-color: var(--cyan); }}
    .pill-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.42rem;
    }}
    .pill {{
      border: 1px solid var(--border);
      background: #080a11;
      color: var(--muted);
      border-radius: 999px;
      padding: 0.34rem 0.72rem;
      font-size: 0.78rem;
      font-family: var(--mono);
      cursor: pointer;
    }}
    .pill:hover {{ border-color: var(--cyan); color: var(--text); }}
    .pill.active {{
      background: rgba(0, 229, 255, 0.16);
      border-color: var(--cyan);
      color: #fff;
    }}
    table.atlas-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.84rem;
    }}
    table.atlas-table th, table.atlas-table td {{
      text-align: left;
      padding: 0.58rem 0.65rem;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }}
    table.atlas-table th {{
      font-family: var(--mono);
      font-size: 0.73rem;
      text-transform: uppercase;
      color: var(--muted);
      background: #040509;
    }}
    .plugin-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
      gap: 0.95rem;
    }}
    .plugin-card {{
      background: #04050a;
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1.05rem 1.1rem;
      display: flex;
      flex-direction: column;
      gap: 0.65rem;
    }}
    .plugin-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.6rem;
    }}
    .plugin-ident {{
      display: flex;
      align-items: center;
      gap: 0.65rem;
    }}
    .plugin-ident img {{
      width: 32px;
      height: 32px;
      border-radius: 7px;
    }}
    .plugin-counts {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.4rem;
      font-family: var(--mono);
      font-size: 0.75rem;
    }}
    pre.code-box {{
      margin: 0.45rem 0 0;
      padding: 0.75rem 0.9rem;
      border-radius: 9px;
      background: #020306;
      border: 1px solid var(--border);
      font-family: var(--mono);
      font-size: 0.78rem;
      overflow-x: auto;
      color: #cbd5e1;
    }}
    dialog.lightbox {{
      background: #05060b;
      color: var(--text);
      border: 1px solid var(--border-hi);
      border-radius: 14px;
      padding: 1rem;
      max-width: min(1100px, 94vw);
    }}
    dialog.lightbox::backdrop {{
      background: rgba(0, 0, 0, 0.86);
    }}
    footer {{
      text-align: center;
      color: var(--muted);
      font-family: var(--mono);
      font-size: 0.8rem;
      margin-top: 2rem;
      padding-top: 1rem;
      border-top: 1px solid var(--border);
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      {hero_img}
      <div class="hero-body">
        <div class="hero-row">
          <div>
            <h1>Antigravity Plugins · Interactive Schema Atlas &amp; 1-Word App Showcase</h1>
            <p class="subtitle">Cross-platform MIT plugin suite for macOS, Windows 11, and Linux — searchable across all {t['plugins']} plugins, {t['mcp_servers']} MCP servers, {t['tools']} tools ({t['plugin_tools']} plugin + {t['manager_tools']} manager), {t['skills']} skills, and {t['apps']} interactive SEP-1865 MCP Apps.</p>
          </div>
          <div class="btn-row">
            <a class="btn btn-primary" href="demo/index.html">Try the live demo</a>
            <a class="btn" href="{REPO_URL}">GitHub Repo</a>
            <a class="btn" href="catalog.json">Raw catalog.json</a>
            <a class="btn" href="{REPO_URL}/blob/main/mcp/README.md">MCP Setup</a>
          </div>
        </div>
        <div id="telemetry-grid" class="telemetry-grid"></div>
      </div>
    </header>

    <section class="panel">
      <div class="panel-head">
        <h2>1-Word Interactive MCP App Showcase ({t['apps']} SEP-1865 Apps)</h2>
        <span class="badge b-violet">Made-up data · runs in your browser</span>
      </div>
      <div id="apps-grid" class="apps-grid"></div>
      {sc_imgs}
    </section>

    <section class="panel">
      <div class="panel-head">
        <h2>Interactive {t['tools']}-Tool &amp; {t['skills']}-Skill Schema Atlas</h2>
        <div id="view-tabs" class="pill-row"></div>
      </div>
      <div class="controls-bar">
        <input id="search-input" class="search-input" type="search" placeholder="Instant search across {t['tools']} tools, {t['skills']} skills, {t['plugins']} plugins (e.g. tailscale, council, cortex, plaid, sonos)..." aria-label="Search schema atlas" />
        <div id="platform-pills" class="pill-row"></div>
      </div>
      <div id="plugin-pills" class="pill-row" style="margin-bottom: 0.9rem;"></div>
      <div id="result-meta" style="font-family: var(--mono); font-size: 0.78rem; color: var(--muted); margin-bottom: 0.7rem;"></div>
      <div id="atlas-content"></div>
    </section>

    {arch_sec}

    <section class="panel">
      <div class="panel-head">
        <h2>Quick Start · CLI Installer &amp; Zero-Dependency MCP Server</h2>
        <span class="badge b-emerald">Python 3.9+ stdlib · 0 pip deps</span>
      </div>
      <pre class="code-box">git clone https://github.com/mischa-thisness/antigravity-plugins.git
cd antigravity-plugins
python3 install.py install --dry-run
python3 install.py install
python3 mcp/antigravity_plugins_mcp.py --self-test</pre>
    </section>

    <footer>
      <span id="footer-line"></span> · Static OLED Schema Atlas · Zero External CDNs · MIT License
    </footer>
  </div>

  <dialog id="lightbox" class="lightbox">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.65rem;">
      <strong id="lb-title" style="font-family:var(--mono);"></strong>
      <button id="lb-close" class="btn" type="button">Close</button>
    </div>
    <img id="lb-img" alt="App preview" style="max-width:100%;max-height:78vh;border-radius:8px;display:block;" />
  </dialog>

  <script id="atlas-data" type="application/json">{safe_json}</script>
  <script>
    (function () {{
      const CAT = JSON.parse(document.getElementById("atlas-data").textContent);

      function el(tag, attrs, text) {{
        const node = document.createElement(tag);
        if (attrs) {{
          for (const [k, v] of Object.entries(attrs)) {{
            if (k === "className") node.className = v;
            else if (k === "style") node.setAttribute("style", v);
            else node.setAttribute(k, v);
          }}
        }}
        if (text !== undefined && text !== null) node.textContent = String(text);
        return node;
      }}

      // 1. Telemetry ribbon
      const tGrid = document.getElementById("telemetry-grid");
      const tot = CAT.totals;
      [
        ["Plugins", String(tot.plugins), "macOS · Win 11 · Linux", "#00E5FF"],
        ["MCP Tools", String(tot.tools), tot.plugin_tools + " plugin + " + tot.manager_tools + " manager", "#00FF94"],
        ["MCP Servers", String(tot.mcp_servers), tot.plugin_mcp_servers + " plugin + 1 manager", "#A855F7"],
        ["Plugin Skills", String(tot.skills), tot.agents + " specialist agents", "#FFB800"],
        ["MCP Apps", String(tot.apps), "SEP-1865 interactive UIs", "#FF5E1A"],
        ["Safety Hooks", String(tot.hooks), tot.rules + " rule files · MIT", "#FF2A6D"]
      ].forEach(([label, val, sub, color]) => {{
        const c = el("div", {{ className: "stat-card" }});
        c.appendChild(el("div", {{ className: "stat-label" }}, label));
        c.appendChild(el("div", {{ className: "stat-val", style: "color:" + color }}, val));
        c.appendChild(el("div", {{ className: "stat-sub" }}, sub));
        tGrid.appendChild(c);
      }});

      // Lightbox
      const lb = document.getElementById("lightbox");
      const lbTitle = document.getElementById("lb-title");
      const lbImg = document.getElementById("lb-img");
      document.getElementById("lb-close").addEventListener("click", () => lb.close());
      lb.addEventListener("click", e => {{ if (e.target === lb) lb.close(); }});
      function openLightbox(title, src) {{
        lbTitle.textContent = title;
        lbImg.setAttribute("src", src);
        lb.showModal();
      }}

      // 2. 1-Word App Showcase
      const appsGrid = document.getElementById("apps-grid");
      CAT.apps.forEach(app => {{
        const card = el("article", {{ className: "app-card", style: "border-top-color:" + app.accent }});
        if (app.screenshot) {{
          const img = el("img", {{ className: "app-shot", src: app.screenshot, alt: app.word + " MCP App screenshot", loading: "lazy" }});
          img.addEventListener("click", () => openLightbox(app.word + " (" + app.plugin + " v" + app.version + ")", app.screenshot));
          card.appendChild(img);
        }}
        const body = el("div", {{ className: "app-body" }});
        const top = el("div", {{ className: "app-title-row" }});
        const w = el("div", {{ className: "app-word", style: "color:" + app.accent }});
        if (app.icon) w.appendChild(el("img", {{ className: "app-icon", src: app.icon, alt: "" }}));
        w.appendChild(document.createTextNode(app.word));
        top.appendChild(w);
        top.appendChild(el("span", {{ className: "badge b-cyan" }}, "v" + app.version));
        body.appendChild(top);
        body.appendChild(el("p", {{ className: "app-tagline" }}, app.tagline));
        const meta = el("div", {{ style: "display:flex;flex-wrap:wrap;gap:0.4rem;margin-top:auto;padding-top:0.35rem;font-family:var(--mono);font-size:0.74rem;" }});
        meta.appendChild(el("code", null, app.tool));
        meta.appendChild(el("span", {{ className: "badge b-emerald" }}, app.tool_count + " tools"));
        meta.appendChild(el("span", {{ className: "badge b-violet" }}, app.skill_count + " skills"));
        body.appendChild(meta);
        body.appendChild(el("a", {{ className: "btn", href: "demo/index.html#" + app.word.toLowerCase(), style: "justify-content:center;border-color:" + app.accent }}, "Try " + app.word));
        card.appendChild(body);
        appsGrid.appendChild(card);
      }});

      // 3. Interactive Atlas
      let viewMode = "tools"; // tools | skills | plugins
      let platFilter = "all";
      let pluginFilter = "all";
      let query = "";

      const viewTabs = document.getElementById("view-tabs");
      const platPills = document.getElementById("platform-pills");
      const pluginPills = document.getElementById("plugin-pills");
      const searchInput = document.getElementById("search-input");
      const resultMeta = document.getElementById("result-meta");
      const atlasHost = document.getElementById("atlas-content");

      function renderControls() {{
        viewTabs.textContent = "";
        [
          ["tools", "All Tools (" + CAT.totals.tools + ")"],
          ["skills", "Skills (" + CAT.totals.skills + ")"],
          ["plugins", "Plugins (" + CAT.totals.plugins + ")"]
        ].forEach(([id, label]) => {{
          const b = el("button", {{ className: "pill" + (viewMode === id ? " active" : ""), type: "button" }}, label);
          b.addEventListener("click", () => {{ viewMode = id; renderControls(); renderAtlas(); }});
          viewTabs.appendChild(b);
        }});

        platPills.textContent = "";
        [
          ["all", "All OS"],
          ["portable", "Portable"],
          ["darwin", "macOS"],
          ["windows", "Windows"]
        ].forEach(([id, label]) => {{
          const b = el("button", {{ className: "pill" + (platFilter === id ? " active" : ""), type: "button" }}, label);
          b.addEventListener("click", () => {{ platFilter = id; renderControls(); renderAtlas(); }});
          platPills.appendChild(b);
        }});

        pluginPills.textContent = "";
        const addPP = (id, label) => {{
          const b = el("button", {{ className: "pill" + (pluginFilter === id ? " active" : ""), type: "button" }}, label);
          b.addEventListener("click", () => {{ pluginFilter = id; renderControls(); renderAtlas(); }});
          pluginPills.appendChild(b);
        }};
        addPP("all", "All Plugins");
        addPP("antigravity-plugins-manager", "manager (8)");
        CAT.plugins.forEach(p => addPP(p.name, p.name + " (" + p.counts.tools + ")"));
      }}

      function matchTerms(haystack, q) {{
        if (!q) return true;
        const low = haystack.toLowerCase();
        return q.toLowerCase().split(/\\s+/).filter(Boolean).every(term => low.includes(term));
      }}

      function renderAtlas() {{
        atlasHost.textContent = "";
        if (viewMode === "tools") {{
          const rows = CAT.tools.filter(t => {{
            if (platFilter !== "all" && t.platform !== platFilter) return false;
            if (pluginFilter !== "all" && t.plugin !== pluginFilter) return false;
            return matchTerms(t.name + " " + t.description + " " + t.plugin + " " + t.server, query);
          }});
          resultMeta.textContent = "Showing " + rows.length + " / " + CAT.totals.tools + " MCP tools";
          const wrap = el("div", {{ style: "overflow-x:auto;" }});
          const tbl = el("table", {{ className: "atlas-table" }});
          const thead = el("thead");
          const htr = el("tr");
          ["Tool Name", "Plugin / Server", "Platform", "Description & Schema"].forEach(h => htr.appendChild(el("th", null, h)));
          thead.appendChild(htr);
          tbl.appendChild(thead);
          const tbody = el("tbody");
          rows.forEach(t => {{
            const tr = el("tr");
            const tdName = el("td");
            tdName.appendChild(el("code", null, t.name));
            tr.appendChild(tdName);

            const tdPlug = el("td", {{ style: "font-family:var(--mono);font-size:0.78rem;" }});
            tdPlug.appendChild(el("span", {{ className: "badge " + (t.kind === "manager" ? "b-gold" : "b-cyan") }}, t.plugin));
            tdPlug.appendChild(el("div", {{ style: "color:var(--muted);margin-top:0.2rem;" }}, t.server));
            tr.appendChild(tdPlug);

            tr.appendChild(el("td")).appendChild(el("span", {{ className: "badge b-violet" }}, t.platform));

            const tdDesc = el("td");
            tdDesc.appendChild(el("div", null, t.description || "(See plugin server script: " + t.script + ")"));
            if (t.params && t.params.length) {{
              tdDesc.appendChild(el("div", {{ style: "font-family:var(--mono);font-size:0.75rem;color:var(--emerald);margin-top:0.25rem;" }},
                "params: " + t.params.join(", ")));
            }}
            tr.appendChild(tdDesc);
            tbody.appendChild(tr);
          }});
          tbl.appendChild(tbody);
          wrap.appendChild(tbl);
          atlasHost.appendChild(wrap);
        }} else if (viewMode === "skills") {{
          const rows = CAT.skills.filter(s => {{
            if (platFilter !== "all" && s.platform !== platFilter) return false;
            if (pluginFilter !== "all" && s.plugin !== pluginFilter) return false;
            return matchTerms(s.name + " " + s.description + " " + s.plugin + " " + s.path, query);
          }});
          resultMeta.textContent = "Showing " + rows.length + " / " + CAT.totals.skills + " plugin skills";
          const wrap = el("div", {{ style: "overflow-x:auto;" }});
          const tbl = el("table", {{ className: "atlas-table" }});
          const thead = el("thead");
          const htr = el("tr");
          ["Skill / Command", "Plugin", "Platform", "Description"].forEach(h => htr.appendChild(el("th", null, h)));
          thead.appendChild(htr);
          tbl.appendChild(thead);
          const tbody = el("tbody");
          rows.forEach(s => {{
            const tr = el("tr");
            const tdN = el("td");
            tdN.appendChild(el("a", {{ href: CAT.repo_url + "/blob/main/" + s.path }}, "/" + s.name));
            tr.appendChild(tdN);
            tr.appendChild(el("td")).appendChild(el("span", {{ className: "badge b-cyan" }}, s.plugin));
            tr.appendChild(el("td")).appendChild(el("span", {{ className: "badge b-violet" }}, s.platform));
            tr.appendChild(el("td", null, s.description));
            tbody.appendChild(tr);
          }});
          tbl.appendChild(tbody);
          wrap.appendChild(tbl);
          atlasHost.appendChild(wrap);
        }} else {{
          const rows = CAT.plugins.filter(p => {{
            if (platFilter !== "all" && p.platform !== platFilter) return false;
            if (pluginFilter !== "all" && p.name !== pluginFilter) return false;
            return matchTerms(JSON.stringify(p), query);
          }});
          resultMeta.textContent = "Showing " + rows.length + " / " + CAT.totals.plugins + " plugins";
          const grid = el("div", {{ className: "plugin-grid" }});
          rows.forEach(p => {{
            const card = el("article", {{ className: "plugin-card" }});
            const head = el("div", {{ className: "plugin-head" }});
            const ident = el("div", {{ className: "plugin-ident" }});
            if (p.icon) ident.appendChild(el("img", {{ src: p.icon, alt: p.name }}));
            const tbox = el("div");
            tbox.appendChild(el("div", {{ style: "font-weight:700;" }}, p.display_name + " (" + p.name + ")"));
            tbox.appendChild(el("div", {{ style: "font-family:var(--mono);font-size:0.75rem;color:var(--muted);" }}, "v" + p.version + " · " + p.platform + " · " + p.license));
            ident.appendChild(tbox);
            head.appendChild(ident);
            card.appendChild(head);

            card.appendChild(el("div", {{ style: "font-size:0.84rem;color:#cbd5e1;" }}, p.description));

            const cnts = el("div", {{ className: "plugin-counts" }});
            cnts.appendChild(el("span", {{ className: "badge b-emerald" }}, p.counts.tools + " tools"));
            cnts.appendChild(el("span", {{ className: "badge b-cyan" }}, p.counts.mcp_servers + " MCP"));
            cnts.appendChild(el("span", {{ className: "badge b-violet" }}, p.counts.skills + " skills"));
            if (p.counts.agents) cnts.appendChild(el("span", {{ className: "badge b-gold" }}, p.counts.agents + " agent"));
            if (p.counts.hooks) cnts.appendChild(el("span", {{ className: "badge b-crimson" }}, p.counts.hooks + " hook"));
            card.appendChild(cnts);

            card.appendChild(el("pre", {{ className: "code-box" }}, "python3 install.py install --plugins " + p.name));

            const links = el("div", {{ style: "display:flex;gap:0.75rem;font-family:var(--mono);font-size:0.78rem;margin-top:auto;" }});
            links.appendChild(el("a", {{ href: CAT.repo_url + "/tree/main/plugins/" + p.name }}, "Source"));
            links.appendChild(el("a", {{ href: CAT.repo_url + "/blob/main/plugins/" + p.name + "/README.md" }}, "README"));
            const filterBtn = el("a", {{ href: "#atlas" }}, "Browse " + p.counts.tools + " tools");
            filterBtn.addEventListener("click", e => {{
              e.preventDefault();
              pluginFilter = p.name;
              viewMode = "tools";
              renderControls();
              renderAtlas();
            }});
            links.appendChild(filterBtn);
            card.appendChild(links);
            grid.appendChild(card);
          }});
          atlasHost.appendChild(grid);
        }}
      }}

      searchInput.addEventListener("input", e => {{ query = e.target.value; renderAtlas(); }});
      renderControls();
      renderAtlas();

      document.getElementById("footer-line").textContent =
        "Antigravity Plugins · " + tot.plugins + " plugins · " + tot.tools + " MCP tools · " + tot.skills + " skills · Manager v" + CAT.manager_version;
    }})();
  </script>
</body>
</html>
"""


def build_atlas(repo_root: Path, out_dir: Path) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    catalog = collect_catalog(repo_root, out_dir)
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    (out_dir / "catalog.json").write_text(
        json.dumps(catalog, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (out_dir / "index.html").write_text(
        render_index_html(catalog),
        encoding="utf-8",
        newline="\n",
    )
    build_demo(repo_root, out_dir, catalog["apps"])
    return catalog


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build static OLED Antigravity Plugins 14-Plugin / 278-Tool Schema Atlas."
    )
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO_ROOT, help="antigravity-plugins repo root")
    parser.add_argument("--out", type=Path, default=Path("_site"), help="Output directory")
    args = parser.parse_args(argv)

    repo_root = args.repo.resolve()
    out_dir = args.out.resolve()
    cat = build_atlas(repo_root, out_dir)
    t = cat["totals"]
    print(
        f"Built Antigravity Plugins Atlas -> {out_dir} "
        f"({t['plugins']} plugins, {t['mcp_servers']} MCP servers, {t['tools']} tools "
        f"[{t['plugin_tools']} plugin + {t['manager_tools']} manager], {t['skills']} skills, "
        f"{t['apps']} apps; index.html={(out_dir / 'index.html').stat().st_size:,} B, "
        f"catalog.json={(out_dir / 'catalog.json').stat().st_size:,} B)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
