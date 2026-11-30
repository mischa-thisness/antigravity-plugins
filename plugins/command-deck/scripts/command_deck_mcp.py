#!/usr/bin/env python3
"""
Command Deck & Capability Atlas MCP Server + SEP-1865 Interactive App + CLI.
Dynamically indexes ALL installed Antigravity plugins, built-in & user skills,
slash commands, cached MCP servers/tools, custom subagents, rules, hooks, and sidecars.
Pure Python 3.9+ stdlib — zero external dependencies.
"""
import argparse
import json
import os
import platform
import re
import sys
from pathlib import Path

APP_URI = "ui://command-deck/atlas.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

GEMINI_ROOT = Path(os.path.expanduser("~/.gemini"))
CONFIG_ROOT = GEMINI_ROOT / "config"
PLUGINS_ROOT = CONFIG_ROOT / "plugins"
BUILTIN_ROOT = GEMINI_ROOT / "antigravity" / "builtin"
MCP_CACHE_ROOT = GEMINI_ROOT / "antigravity" / "mcp"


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
    "email": ["gmail", "fastmail", "fastmail-bridge", "inbox", "mail", "message", "draft"],
    "calendar": ["gcalendar", "schedule", "meeting", "event", "rsvp"],
    "spreadsheet": ["gsheets", "sheets", "csv", "excel", "table"],
    "doc": ["gdocs", "document", "notion", "wiki", "write"],
    "notes": ["keep", "keep-bridge", "notion", "notes", "memo"],
    "mac": ["macos", "macos-control", "macos-bridge", "desktop", "screen", "click", "peekaboo", "automator", "spotlight", "window", "audio", "shortcuts"],
    "windows": ["win", "win11", "windows-control", "windows-bridge", "powershell", "pwsh", "winget", "toast", "registry", "desktop", "window", "screen", "audio"],
    "win": ["windows", "windows-control", "windows-bridge", "powershell"],
    "powershell": ["pwsh", "windows", "windows-bridge", "windows-control", "shell", "cmd"],
    "linux": ["linux", "ubuntu", "debian", "arch", "pacman", "apt", "systemd", "notify-send", "peer-mesh", "bash", "shell"],
    "window": ["windows-control", "macos-control", "peekaboo", "click", "focus", "screen", "desktop", "ui"],
    "click": ["windows-control", "macos-control", "peekaboo", "ui", "screen", "window", "browser"],
    "screen": ["screenshot", "capture", "peekaboo", "macos_capture_screen", "windows-control", "win_screenshot", "see", "ui"],
    "mesh": ["peer-mesh", "peer", "tailscale", "tailscale-admin", "remote", "macos", "windows", "linux", "sync", "daemon"],
    "peer": ["peer-mesh", "mesh", "tailscale", "remote", "exec", "sync"],
    "tailscale": ["tailscale-admin", "peer-mesh", "vpn", "mesh", "tailnet", "acl", "dns"],
    "password": ["1password", "op-bot", "vault", "secret", "credential"],
    "news": ["pulse", "pulse-intelligence", "briefing", "wire", "rss", "headlines", "watchlist", "hn", "arxiv"],
    "research": ["deep-research", "tavily", "arxiv", "biorxiv", "pubmed", "europepmc", "clinical", "fda", "literature"],
    "memory": ["cortex", "cortex-memory", "remember", "recall", "intent", "soul", "knowledge", "transcript"],
    "agent": ["subagent", "swarm", "teamwork", "boost", "council", "workflow", "chief-of-staff", "agency-engine"],
    "deploy": ["vercel", "cloudflare", "wrangler", "ci", "cd", "domain", "production"],
    "design": ["figma", "ui", "shader", "motion", "image", "generative_ui"],
    "database": ["bigquery", "spanner", "alloydb", "cloudsql", "firestore", "bigtable", "sqlite", "d1"],
    "chat": ["beeper", "beeper-bridge", "imessage", "rcs", "matrix", "whatsapp", "signal", "sms"],
    "photos": ["google-photos-bridge", "photos", "gallery", "exif", "album"],
    "fitness": ["garmin", "strava", "garmin-strava", "workout", "run", "training", "sleep", "hrv"],
    "audio": ["sonos", "sonos-bridge", "speaker", "volume", "macos-control", "windows-control"],
    "media": ["media-arr", "jellyfin", "prowlarr", "sonarr", "radarr", "qbittorrent", "torrent"],
    "phone": ["pixel", "pixel-bridge", "android", "adb", "scrcpy"],
    "privacy": ["privacy-counsel", "ccpa", "cpra", "fcra", "fdcpa", "broker", "legal", "deletion"],
    "math": ["physproof-lean", "lean", "lean4", "proof", "theorem", "physics"],
    "shortcut": ["shortcut-coach", "hotkey", "keybinding", "productivity"],
}

CORE_MODES = [
    {"slash": "/plan", "title": "Step-by-Step Plan", "category": "Core Modes", "when": "Complex feature or change where you want to review the plan before execution.", "example": "/plan Design and implement a clean authentication flow"},
    {"slash": "/grill-me", "title": "Interactive Design Interview", "category": "Core Modes", "when": "Requirements have open design trade-offs; Antigravity interviews you first to align.", "example": "/grill-me Help me architect my new SaaS backend"},
    {"slash": "/goal", "title": "Unstoppable Goal Loop", "category": "Core Modes", "when": "Long-running or overnight objective; blocks premature stops until concrete evidence passes.", "example": "/goal Fix every failing test and verify clean build"},
    {"slash": "/boost", "title": "Adversarial Deep Debugging", "category": "Core Modes", "when": "Hard race conditions, tricky algorithms, or subtle bugs needing multi-round challenge & verification.", "example": "/boost Track down and fix the memory leak in worker pool"},
    {"slash": "/swarm", "title": "Live Multi-Worker Board", "category": "Core Modes", "when": "Broad work splitting cleanly across independent files, modules, or parallel tracks.", "example": "/swarm Audit and modernize all 6 API route modules in parallel"},
    {"slash": "/teamwork", "title": "Multi-Milestone Engineering Team", "category": "Core Modes", "when": "Hours-to-days builds, simulations, or proofs with Sentinel + Critic/Challenger/Auditor gates.", "example": "/teamwork Build a full benchmarked search engine prototype"},
    {"slash": "/btw", "title": "Non-Blocking Side Question", "category": "Core Modes", "when": "Ask a quick read-only question in a side tab without interrupting your main running task.", "example": "/btw Where is the auth token validated in this repo?"},
    {"slash": "/browser", "title": "Live Browser Agent", "category": "Core Modes", "when": "Navigate, click, fill forms, or inspect live authenticated web apps.", "example": "/browser Open localhost:3000 and test the checkout flow"},
    {"slash": "/automation", "title": "Scheduled Cron Sidecar", "category": "Core Modes", "when": "Run a recurring background task hourly, daily, or weekly.", "example": "/automation Every morning at 8am summarize breaking AI news and my calendar"},
    {"slash": "/learn", "title": "Persist Session Lesson", "category": "Core Modes", "when": "Save a correction or tricky repo setup as a permanent rule or skill.", "example": "/learn Always use uv run pytest for tests in this workspace"},
    {"slash": "/compact", "title": "Compact Conversation Context", "category": "Core Modes", "when": "Long conversation where you want to free up context window space.", "example": "/compact"},
]


def get_starter_cards(os_key: str = None) -> list:
    key = os_key or current_os_key()
    if key == "windows":
        os_group = {
            "group": "4. Control Your Windows 11 PC, Screen & Mesh",
            "items": [
                {"label": "Native Windows 11 control (windows-control / Displays / Audio)", "cmd": "/windows-control", "prompt": "Inspect my current Windows 11 windows, displays, and audio devices with windows-control."},
                {"label": "Windows apps, Clipboard, Toast & PowerShell bridge", "cmd": "/windows-bridge", "prompt": "Use windows-bridge to check running apps, notifications, and system hygiene."},
                {"label": "Cross-machine Peer Mesh (Windows / macOS / Linux)", "cmd": "/peer-mesh", "prompt": "Check peer_list across my Tailscale mesh and report health of all peers."},
                {"label": "Proactive health & watchlist check", "cmd": "/heartbeat", "prompt": "/heartbeat Run a proactive check across my Standing Intents, watchlists, and Windows PC status."},
            ],
        }
    elif key == "darwin":
        os_group = {
            "group": "4. Control Your Mac, Screen & Mesh",
            "items": [
                {"label": "Native macOS control (Peekaboo / Hammerspoon / Audio)", "cmd": "/macos-control", "prompt": "Inspect my current macOS windows with Peekaboo and check audio/display hygiene."},
                {"label": "macOS apps, Reminders, Notes & Spotlight bridge", "cmd": "/macos-bridge", "prompt": "Coordinate macOS Reminders, Notes, and Spotlight via macos-bridge for this task."},
                {"label": "Cross-machine Peer Mesh (macOS / Windows / Linux)", "cmd": "/peer-mesh", "prompt": "Check peer_list across my Tailscale mesh and report health of all peers."},
                {"label": "Proactive health & watchlist check", "cmd": "/heartbeat", "prompt": "/heartbeat Run a proactive check across my Standing Intents, watchlists, and Mac status."},
            ],
        }
    else:
        os_group = {
            "group": "4. Control Your Linux Workstation & Mesh",
            "items": [
                {"label": "Cross-machine Peer Mesh (Linux / macOS / Windows)", "cmd": "/peer-mesh", "prompt": "Check peer_list across my Tailscale mesh and run a cross-machine health check."},
                {"label": "Audit & bootstrap Linux developer toolchain", "cmd": "/bootstrap-stack", "prompt": "/bootstrap-stack Audit my Linux workstation toolchain and show what is installed."},
                {"label": "Proactive health & watchlist check", "cmd": "/heartbeat", "prompt": "/heartbeat Run a proactive check across my Standing Intents, watchlists, and Linux workstation status."},
            ],
        }

    return [
        {
            "group": "1. Think, Plan & Decide",
            "items": [
                {"label": "Align on ambiguous ideas first", "cmd": "/grill-me", "prompt": "/grill-me Interview me to nail down the architecture and edge cases before we build."},
                {"label": "Debate high-stakes decisions with 3 agents", "cmd": "/council", "prompt": "/council Stress-test whether we should build this on Cloudflare Workers vs Vercel."},
                {"label": "Ask a side question mid-flight", "cmd": "/btw", "prompt": "/btw Explain what this config file does without interrupting the current task."},
            ],
        },
        {
            "group": "2. Run Huge Tasks Unattended",
            "items": [
                {"label": "Don't stop until 100% verified", "cmd": "/goal", "prompt": "/goal Complete the entire implementation, run all tests, and verify zero errors."},
                {"label": "Crush gnarly bugs with challenge rounds", "cmd": "/boost", "prompt": "/boost Find the root cause of this bug, challenge the fix, and prove it with tests."},
                {"label": "Parallelize across a live agent board", "cmd": "/swarm", "prompt": "/swarm Split these independent modules across parallel workers with a verifier."},
            ],
        },
        {
            "group": "3. Memory, News & Deep Research",
            "items": [
                {"label": "Manage permanent memory & Standing Intents", "cmd": "/memory", "prompt": "Open the Cortex Hub and show my active Standing Intents and pinned memories."},
                {"label": "Live spin-stripped AI/Tech/Market briefing", "cmd": "/news-brief", "prompt": "/news-brief Give me today's breaking AI & tech delta briefing and builder sentiment."},
                {"label": "Multi-agent cited Deep Research + Tavily", "cmd": "/deep-research", "prompt": "/deep-research Run a comprehensive primary-source investigation on this topic."},
                {"label": "Save a workflow as a reusable Routine", "cmd": "/routine", "prompt": "/routine Turn the workflow we just completed into a reusable parameterized routine."},
            ],
        },
        os_group,
        {
            "group": "5. Workspace: Gmail, Calendar, Docs, Slides & Notion",
            "items": [
                {"label": "Triage Gmail & check Google Calendar", "cmd": "/gmail", "prompt": "Check my unread important Gmail threads and today's Google Calendar schedule."},
                {"label": "Create or edit Google Docs, Sheets & Slides", "cmd": "/gslides", "prompt": "Draft a clean executive Google Slides deck summarizing our findings."},
                {"label": "Search & capture knowledge in Notion", "cmd": "/notion-research-documentation", "prompt": "Search my Notion workspace and synthesize a cited decision brief."},
            ],
        },
        {
            "group": "6. Design, Cloud, Data & Science",
            "items": [
                {"label": "Figma design-to-code, specs & shaders", "cmd": "/figma-spec", "prompt": "Inspect my Figma file and translate the component and motion tokens into code."},
                {"label": "Build & deploy on Vercel or Cloudflare", "cmd": "/build-agents", "prompt": "Architect and deploy a full-stack AI agent workflow with proper caching and auth."},
                {"label": "Query ArXiv, PubMed, BioRxiv, Trials & FDA", "cmd": "/literature-search-arxiv", "prompt": "Search recent ArXiv and Europe PMC papers on this topic and synthesize key methods."},
            ],
        },
    ]


STARTER_CARDS = get_starter_cards()


def _desktop_domain(os_key: str = None) -> str:
    k = os_key or current_os_key()
    if k == "windows":
        return "Windows & Desktop"
    if k == "darwin":
        return "macOS & Desktop"
    return "Linux & Desktop"


def classify_domain(plugin_name: str, item_name: str = "", os_key: str = None) -> str:
    key = f"{plugin_name} {item_name}".lower()
    if plugin_name in {"builtin", "swarm"}:
        return "Core Modes"
    if any(x in key for x in ("cortex", "pulse", "agency-engine", "command-deck", "tavily")):
        return "Sovereign & Research"
    if any(x in key for x in ("peer-mesh", "tailscale")):
        return "Mesh & Networking"
    if any(x in key for x in ("windows-control", "windows-bridge")):
        return "Windows & Desktop"
    if any(x in key for x in ("macos-control", "macos-bridge", "macos", "peekaboo", "automator")):
        return "macOS & Desktop"
    if any(x in key for x in ("shortcut-coach", "browse", "chrome-devtools", "onepassword")):
        return _desktop_domain(os_key)
    if any(x in key for x in ("beeper", "fastmail")):
        return "Comms & Messaging"
    if any(x in key for x in ("pixel-bridge", "android")):
        return "Devices & Mobile"
    if any(x in key for x in ("sonos", "media-arr", "google-photos")):
        return "Media & Home"
    if any(x in key for x in ("garmin", "strava")):
        return "Health & Fitness"
    if any(x in key for x in ("privacy-counsel",)):
        return "Privacy & Legal"
    if any(x in key for x in ("physproof", "lean", "scien", "arxiv", "biorxiv", "europepmc", "pubmed", "clinical", "openfda", "predictingthepast")):
        return "Science & Math"
    if any(x in key for x in ("keep-bridge", "gmail", "gcal", "gdoc", "gdriv", "gsheet", "gslide", "notion")):
        return "Google & Notion"
    if any(x in key for x in ("data-agent-kit", "bigquery", "bigtable", "spanner", "alloydb", "cloudsql", "firestore", "spark", "dbt", "airflow", "composer", "gcs", "google-cloud", "google_maps", "google-developer")):
        return "Data & GCP"
    if any(x in key for x in ("vercel", "cloudflare", "wrangler", "gemini-api", "antigravity-sdk")):
        return "Web, AI & Cloud"
    if any(x in key for x in ("figma", "generative_ui", "image")):
        return "Design & Media"
    return "Other"


_JSONC_TOKEN_RE = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/')


def strip_jsonc(raw: str) -> str:
    """Strip // and /* */ comments outside JSON strings and trailing commas cleanly."""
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
        for f in candidates:
            if f not in seen:
                seen.add(f)
                found.append(f)
    return found


def build_atlas() -> dict:
    os_key = current_os_key()
    plugins = []
    skills = []
    seen_skill_names = set()
    agents = []
    rules = []
    hooks = []
    disabled_plugins = _load_disabled_plugins()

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
            skills.append(
                {
                    "name": sname,
                    "slash": f"/{sname}",
                    "plugin": "builtin",
                    "category": "Core Modes",
                    "description": desc[:240],
                    "path": str(sf),
                }
            )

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
            skills.append(
                {
                    "name": sname,
                    "slash": f"/{sname}",
                    "plugin": "user-skills",
                    "category": classify_domain("user", sname, os_key=os_key),
                    "description": re.sub(r"\s+", " ", fm.get("description") or "").strip()[:240],
                    "path": str(sf),
                }
            )

    # 3. Installed plugins (~/.gemini/config/plugins/*)
    mcp_tool_counts_by_prefix = {}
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
            if pdir.name in disabled_plugins:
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
            if pname in disabled_plugins:
                continue
            disp = manifest.get("displayName") or pname
            pdesc = re.sub(r"\s+", " ", manifest.get("description") or "").strip()
            cat = classify_domain(pname, pdesc, os_key=os_key)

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
                skills.append(
                    {
                        "name": sname,
                        "slash": f"/{sname}",
                        "plugin": pname,
                        "pluginDir": pdir.name,
                        "category": classify_domain(pname, sname, os_key=os_key),
                        "description": re.sub(r"\s+", " ", fm.get("description") or "").strip()[:240],
                        "path": str(sf),
                    }
                )

            afiles = list((pdir / "agents").glob("*.md")) if (pdir / "agents").exists() else []
            for af in sorted(afiles):
                txt = af.read_text(encoding="utf-8", errors="replace")
                fm = parse_frontmatter(txt)
                aname = fm.get("name") or af.stem
                agents.append(
                    {
                        "name": aname,
                        "plugin": pname,
                        "mainAgent": fm.get("mainAgent", "true") != "false",
                        "subagent": fm.get("subagent", "true") != "false",
                        "description": re.sub(r"\s+", " ", fm.get("description") or "").strip()[:240],
                        "path": str(af),
                    }
                )

            rfiles = []
            if (pdir / "rules").exists():
                rfiles.extend(sorted((pdir / "rules").glob("*.md")))
            if (pdir / "GEMINI.md").exists():
                rfiles.append(pdir / "GEMINI.md")
            for rf in rfiles:
                rules.append({"plugin": pname, "file": rf.name, "path": str(rf)})

            plugin_hooks_added = 0
            if (pdir / "hooks.json").exists():
                try:
                    hj = json.loads(strip_jsonc((pdir / "hooks.json").read_text(encoding="utf-8", errors="replace")))
                    for hname, hcfg in hj.items():
                        if isinstance(hcfg, dict):
                            if hcfg.get("enabled") is False:
                                continue
                            evs = [k for k in hcfg.keys() if k not in ("enabled",)]
                            if evs:
                                hooks.append({"plugin": pname, "name": hname, "events": evs, "path": str(pdir / "hooks.json")})
                                plugin_hooks_added += 1
                except Exception:
                    pass
            has_hooks = plugin_hooks_added > 0

            mcp_tools_n = mcp_tool_counts_by_prefix.get(pname, 0)
            weight_score = enabled_skill_count * 2 + (mcp_tools_n // 5)
            weight = "Heavy" if weight_score >= 25 else ("Medium" if weight_score >= 8 else "Lean")

            plugins.append(
                {
                    "name": pname,
                    "displayName": disp,
                    "dir": pdir.name,
                    "category": cat,
                    "description": pdesc[:220],
                    "skillCount": enabled_skill_count,
                    "mcpToolCount": mcp_tools_n,
                    "agentCount": len(afiles),
                    "ruleCount": len(rfiles),
                    "hasHooks": has_hooks,
                    "weight": weight,
                    "customizationLink": f"customization://{pdir.name}",
                }
            )

    # Built-in agents
    builtin_agents = [
        {"name": "browser", "plugin": "builtin", "mainAgent": False, "subagent": True, "description": "Operates built-in webview browser to click, fill forms, scroll, screenshot, and drive live authenticated web apps."},
        {"name": "research", "plugin": "builtin", "mainAgent": False, "subagent": True, "description": "Read-only sandboxed subagent for broad codebase exploration and file survey without cluttering main context."},
        {"name": "image-generator", "plugin": "builtin", "mainAgent": False, "subagent": True, "description": "Generates or edits images from a descriptive brief and saves PNG/WebP outputs."},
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
                    tdesc = re.sub(r"\s+", " ", tdata.get("description") or "").strip()
                    # Strip boilerplate prefix
                    tdesc = re.sub(r"^This is a tool from the [^\s]+ MCP server\.\s*", "", tdesc)
                    tlist.append({"name": tname, "summary": tdesc[:150]})
                except Exception:
                    tlist.append({"name": tf.stem, "summary": ""})
            total_mcp_tools += len(tlist)
            mcp_servers.append(
                {
                    "server": srv_dir.name,
                    "category": classify_domain(srv_dir.name, os_key=os_key),
                    "toolCount": len(tlist),
                    "tools": tlist,
                }
            )

    # Also note configured global MCP servers not yet in cache (e.g. onepassword)
    global_mcp_cfg = CONFIG_ROOT / "mcp_config.json"
    if global_mcp_cfg.exists():
        try:
            gcfg = json.loads(strip_jsonc(global_mcp_cfg.read_text(encoding="utf-8", errors="replace"))).get("mcpServers", {})
            existing_names = {s["server"] for s in mcp_servers}
            for gname in sorted(gcfg.keys()):
                if gname not in existing_names:
                    mcp_servers.append(
                        {
                            "server": gname,
                            "category": classify_domain(gname, os_key=os_key),
                            "toolCount": 0,
                            "tools": [],
                        }
                    )
        except Exception:
            pass

    stats = {
        "pluginCount": len(plugins),
        "skillCount": len(skills),
        "coreModeCount": len(CORE_MODES),
        "mcpServerCount": len(mcp_servers),
        "mcpToolCount": total_mcp_tools,
        "agentCount": len(agents),
        "ruleCount": len(rules),
        "hookCount": len(hooks),
    }

    return {
        "platform": os_key,
        "stats": stats,
        "synonyms": SYNONYMS,
        "starterCards": get_starter_cards(os_key),
        "coreModes": CORE_MODES,
        "plugins": plugins,
        "skills": skills,
        "mcpServers": mcp_servers,
        "agents": agents,
        "rules": rules,
        "hooks": hooks,
    }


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
            sc = score_text(f"{srv['server']} {t['name']}", t["summary"])
            if sc > 0:
                matched_tools.append((sc, {"server": srv["server"], "tool": t["name"], "summary": t["summary"]}))
    matched_tools.sort(key=lambda x: x[0], reverse=True)

    matched_agents = []
    for a in atlas["agents"]:
        sc = score_text(f"{a['name']} {a['plugin']}", a["description"])
        if sc > 0:
            matched_agents.append((sc, a))
    matched_agents.sort(key=lambda x: x[0], reverse=True)

    return {
        "query": query,
        "core_modes": [x[1] for x in matched_modes[:4]],
        "skills": [x[1] for x in matched_skills[:limit]],
        "mcp_tools": [x[1] for x in matched_tools[:limit]],
        "agents": [x[1] for x in matched_agents[:5]],
    }


def _validate_mcp_segment(seg: str, label: str) -> str:
    s = seg.strip()
    if (
        not s
        or s in (".", "..")
        or ".." in s
        or "/" in s
        or "\\" in s
        or "\x00" in s
        or any(ch in s for ch in ("*", "?", "[", "]"))
    ):
        raise ValueError(f"Invalid MCP {label}: {seg}")
    return s


def _ensure_within_root(candidate: Path, root: Path) -> Path:
    resolved_root = root.resolve()
    resolved_cand = candidate.resolve()
    try:
        resolved_cand.relative_to(resolved_root)
    except ValueError:
        raise ValueError("Path escapes MCP cache root")
    return resolved_cand


def inspect_item(atlas: dict, kind: str, target: str) -> dict:
    raw_target = target.strip()
    if kind == "skill":
        t = raw_target.lstrip("/")
        for s in atlas["skills"]:
            if s["name"] == t or s["slash"].lstrip("/") == t:
                body = Path(s["path"]).read_text(encoding="utf-8", errors="replace")[:8000]
                return {"kind": "skill", "name": s["name"], "plugin": s["plugin"], "path": s["path"], "content": body}
        raise ValueError(f"Skill not found: {target}")
    if kind == "mcp_tool":
        # format: server/tool (or server\tool) or tool; reject traversal, absolute paths, and glob wildcards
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


ATLAS_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Antigravity Command Deck & Capability Atlas</title>
<style>
  :root {
    --bg: var(--color-background-primary, #0d1017);
    --surface: var(--color-background-secondary, #161b26);
    --surface2: var(--color-background-tertiary, #1f2636);
    --fg: var(--color-text-primary, #f1f5f9);
    --muted: var(--color-text-secondary, #94a3b8);
    --border: var(--color-border-primary, rgba(148,163,184,0.20));
    --accent: #6366f1;
    --accent-soft: rgba(99,102,241,0.16);
    --green: #10b981;
    --amber: #f59e0b;
    --rose: #f43f5e;
    --font: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif);
  }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 16px; background: var(--bg); color: var(--fg); font-family: var(--font); font-size: 13px; line-height: 1.45; }
  .top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; padding-bottom: 12px; border-bottom: 1px solid var(--border); margin-bottom: 12px; }
  .brand { font-size: 16px; font-weight: 750; letter-spacing: -0.01em; display: flex; align-items: center; gap: 8px; }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: var(--green); display: inline-block; }
  .stats { display: flex; flex-wrap: wrap; gap: 6px; }
  .stat { font-size: 11px; padding: 3px 9px; border-radius: 999px; background: var(--accent-soft); color: #a5b4fc; font-weight: 600; }
  .search-wrap { position: relative; margin-bottom: 12px; display: flex; gap: 8px; }
  .search-input { flex: 1; background: var(--surface2); color: var(--fg); border: 1px solid var(--border); border-radius: 9px; padding: 9px 12px; font-size: 13px; outline: none; }
  .search-input:focus { border-color: var(--accent); }
  .tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
  .tab { padding: 6px 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); cursor: pointer; font-size: 12px; font-weight: 600; }
  .tab.active { background: var(--accent); color: #fff; border-color: var(--accent); }
  .chips { display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 12px; }
  .chip { padding: 4px 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); cursor: pointer; font-size: 11px; font-weight: 600; }
  .chip.active { background: var(--surface2); color: var(--fg); border-color: var(--accent); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 10px; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 12px; }
  .card-title { font-weight: 700; font-size: 13px; margin-bottom: 6px; display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .cmd { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; padding: 2px 7px; border-radius: 6px; background: var(--surface2); color: #c7d2fe; border: 1px solid var(--border); }
  .pill { font-size: 10.5px; padding: 1px 7px; border-radius: 999px; background: var(--surface2); color: var(--muted); border: 1px solid var(--border); }
  .pill-heavy { color: var(--amber); border-color: rgba(245,158,11,0.4); }
  .pill-lean { color: var(--green); border-color: rgba(16,185,129,0.35); }
  .muted { color: var(--muted); font-size: 12px; }
  .btn-row { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  button.btn { background: var(--accent); color: #fff; border: none; border-radius: 6px; padding: 4px 9px; font-size: 11px; font-weight: 600; cursor: pointer; }
  button.btn-sec { background: var(--surface2); color: var(--fg); border: 1px solid var(--border); border-radius: 6px; padding: 4px 9px; font-size: 11px; cursor: pointer; }
  .starter-row { padding: 8px 0; border-top: 1px solid var(--border); }
  .starter-row:first-of-type { border-top: none; padding-top: 2px; }
  .drawer { background: var(--surface2); border: 1px solid var(--accent); border-radius: 10px; padding: 12px; margin-bottom: 12px; display: none; }
  pre { white-space: pre-wrap; word-break: break-word; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; max-height: 280px; overflow: auto; margin: 8px 0 0 0; background: var(--bg); padding: 10px; border-radius: 8px; border: 1px solid var(--border); }
  details summary { cursor: pointer; font-weight: 650; padding: 4px 0; }
</style>
</head>
<body>
  <div class="top">
    <div class="brand"><span class="dot"></span> Command Deck & Capability Atlas</div>
    <div class="stats" id="statsBar">Loading live configuration...</div>
  </div>

  <div class="search-wrap">
    <input id="q" class="search-input" placeholder="Type what you want to do (e.g. 'make slides', 'click window', 'peer mesh', '1password', 'news', 'cloudflare', 'memory')..." oninput="onSearch()" />
    <button class="btn-sec" onclick="clearSearch()">Clear</button>
    <button class="btn-sec" onclick="reloadAtlas()">Rescan</button>
  </div>

  <div id="inspectDrawer" class="drawer">
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <strong id="drawerTitle">Details</strong>
      <button class="btn-sec" onclick="document.getElementById('inspectDrawer').style.display='none'">Close</button>
    </div>
    <pre id="drawerBody"></pre>
  </div>

  <div class="tabs" id="tabBar">
    <button class="tab active" data-tab="starter" onclick="setTab('starter', this)">Start Here (80/20 Guide)</button>
    <button class="tab" data-tab="skills" onclick="setTab('skills', this)">Slash Skills</button>
    <button class="tab" data-tab="mcp" onclick="setTab('mcp', this)">MCP Servers & Tools</button>
    <button class="tab" data-tab="plugins" onclick="setTab('plugins', this)">Plugins & Context Budget</button>
    <button class="tab" data-tab="agents" onclick="setTab('agents', this)">Agents, Modes & Rules</button>
  </div>

  <div id="catBar" class="chips" style="display:none;"></div>
  <div id="content"></div>

<script>
let rpcId = 1;
const pending = new Map();
let ATLAS = null;
let canSendMessage = false;
let currentTab = "starter";
let currentCat = "All";

const STOPWORDS = new Set(["a", "an", "the", "to", "for", "of", "in", "on", "my", "me", "and", "or", "with", "make", "create", "do", "run", "get", "show", "find", "use", "how"]);

function rpcSend(method, params) {
  const id = rpcId++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    window.parent.postMessage({ jsonrpc: "2.0", id, method, params }, "*");
    setTimeout(() => { if (pending.has(id)) { pending.delete(id); reject(new Error("timeout")); } }, 15000);
  });
}
function rpcNotify(method, params) {
  window.parent.postMessage({ jsonrpc: "2.0", method, params: params || {} }, "*");
}
function applyStyles(ctx) {
  if (!ctx || !ctx.styles || !ctx.styles.variables) return;
  for (const [k, v] of Object.entries(ctx.styles.variables)) {
    if (v) document.documentElement.style.setProperty(k, v);
  }
}
window.addEventListener("message", (ev) => {
  const msg = ev.data;
  if (!msg || msg.jsonrpc !== "2.0") return;
  if (msg.id !== undefined && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) reject(msg.error); else resolve(msg.result);
    return;
  }
  if (msg.method === "ui/notifications/tool-result" && msg.params && msg.params.structuredContent) {
    hydrate(msg.params.structuredContent);
  } else if (msg.method === "ui/notifications/host-context-changed") {
    applyStyles(msg.params);
  }
});

function esc(s) {
  return String(s || "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}

function copyText(txt, btn) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).catch(() => fallbackCopy(txt));
    } else {
      fallbackCopy(txt);
    }
  } catch (e) { fallbackCopy(txt); }
  if (btn) {
    const old = btn.textContent;
    btn.textContent = "Copied!";
    setTimeout(() => { btn.textContent = old; }, 900);
  }
}
function fallbackCopy(txt) {
  const ta = document.createElement("textarea");
  ta.value = txt;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); } catch (e) {}
  document.body.removeChild(ta);
}

async function sendPrompt(txt, newConv) {
  const params = { role: "user", content: [{ type: "text", text: txt }] };
  if (newConv) params._meta = { "com.google.antigravity/message": { target: "new" } };
  try { await rpcSend("ui/message", params); } catch (e) {}
}

async function inspectItem(kind, target) {
  const dr = document.getElementById("inspectDrawer");
  document.getElementById("drawerTitle").textContent = `Inspecting ${kind}: ${target}`;
  document.getElementById("drawerBody").textContent = "Loading...";
  dr.style.display = "block";
  try {
    const res = await rpcSend("tools/call", { name: "atlas_inspect", arguments: { kind, target } });
    const txt = (res && res.content && res.content[0] && res.content[0].text) || "";
    try {
      const parsed = JSON.parse(txt);
      document.getElementById("drawerBody").textContent = parsed.content || JSON.stringify(parsed, null, 2);
    } catch (_) {
      document.getElementById("drawerBody").textContent = txt;
    }
  } catch (e) {
    document.getElementById("drawerBody").textContent = String(e);
  }
}

document.addEventListener("click", (ev) => {
  const copyBtn = ev.target.closest("[data-copy]");
  if (copyBtn) {
    copyText(copyBtn.getAttribute("data-copy") || "", copyBtn);
    return;
  }
  const promptBtn = ev.target.closest("[data-prompt]");
  if (promptBtn) {
    sendPrompt(promptBtn.getAttribute("data-prompt") || "", false);
    return;
  }
  const inspectBtn = ev.target.closest("[data-inspect-kind]");
  if (inspectBtn) {
    inspectItem(inspectBtn.getAttribute("data-inspect-kind") || "", inspectBtn.getAttribute("data-inspect-target") || "");
    return;
  }
  const catBtn = ev.target.closest("[data-cat]");
  if (catBtn) {
    currentCat = catBtn.getAttribute("data-cat") || "All";
    render();
  }
});

function hydrate(data) {
  ATLAS = data;
  const st = data.stats || {};
  document.getElementById("statsBar").innerHTML = `
    <span class="stat">${st.pluginCount || 0} Plugins</span>
    <span class="stat">${(st.skillCount || 0) + (st.coreModeCount || 0)} Slash Commands</span>
    <span class="stat">${st.mcpServerCount || 0} MCP Servers (${st.mcpToolCount || 0} Tools)</span>
    <span class="stat">${st.agentCount || 0} Specialist Agents</span>
  `;
  if (typeof data.initialFilterQuery === "string" && data.initialFilterQuery.trim()) {
    const qEl = document.getElementById("q");
    if (qEl) qEl.value = data.initialFilterQuery.trim();
  }
  render();
}

function setTab(t, btn) {
  currentTab = t;
  currentCat = "All";
  document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
  render();
}

function clearSearch() {
  document.getElementById("q").value = "";
  render();
}

function onSearch() {
  render();
}

function tokenizeQuery(q) {
  const raw = q.toLowerCase().split(/[^a-z0-9_-]+/).filter(t => t.length >= 2);
  const meaningful = raw.filter(t => !STOPWORDS.has(t));
  const base = meaningful.length ? meaningful : raw;
  const synMap = (ATLAS && ATLAS.synonyms) || {};
  const groups = base.map(tok => {
    const alts = new Set([tok]);
    for (const s of (synMap[tok] || [])) alts.add(String(s).toLowerCase());
    return Array.from(alts);
  });
  return { raw, base, groups };
}

function scoreSearch(primary, secondary, q, parsed) {
  const p = (primary || "").toLowerCase();
  const s = (secondary || "").toLowerCase();
  let sc = 0;
  if (q && p.includes(q)) sc += 30;
  else if (q && s.includes(q)) sc += 15;
  let matchedGroups = 0;
  for (const alts of parsed.groups) {
    let gScore = 0;
    for (let i = 0; i < alts.length; i++) {
      const tok = alts[i];
      const exact = (i === 0);
      if (p.includes(tok)) gScore = Math.max(gScore, exact ? 14 : 9);
      else if (s.includes(tok)) gScore = Math.max(gScore, exact ? 6 : 4);
    }
    if (gScore > 0) {
      matchedGroups++;
      sc += gScore;
    }
  }
  if (parsed.groups.length > 1 && matchedGroups === parsed.groups.length) sc += 12;
  return sc;
}

function renderCatBar(items) {
  const bar = document.getElementById("catBar");
  const cats = ["All", ...Array.from(new Set(items.map(x => x.category).filter(Boolean)))];
  if (cats.length <= 2) { bar.style.display = "none"; return; }
  bar.style.display = "flex";
  bar.innerHTML = cats.map(c => `
    <button class="chip ${currentCat === c ? 'active' : ''}" data-cat="${esc(c)}">${esc(c)}</button>
  `).join("");
}

function actionButtons(promptText, cmdText, inspectKind, inspectTarget) {
  const b = [];
  if (cmdText) b.push(`<button class="btn-sec" data-copy="${esc(cmdText)}">Copy ${esc(cmdText)}</button>`);
  if (promptText) b.push(`<button class="btn-sec" data-copy="${esc(promptText)}">Copy Prompt</button>`);
  if (canSendMessage && promptText) b.push(`<button class="btn" data-prompt="${esc(promptText)}">Run in Chat</button>`);
  if (inspectKind && inspectTarget) b.push(`<button class="btn-sec" data-inspect-kind="${esc(inspectKind)}" data-inspect-target="${esc(inspectTarget)}">Inspect</button>`);
  return `<div class="btn-row">${b.join("")}</div>`;
}

function render() {
  if (!ATLAS) return;
  const q = document.getElementById("q").value.trim().toLowerCase();
  const root = document.getElementById("content");

  if (q) {
    document.getElementById("catBar").style.display = "none";
    const parsed = tokenizeQuery(q);
    const modes = (ATLAS.coreModes || [])
      .map(m => ({ sc: scoreSearch(`${m.slash} ${m.title}`, `${m.when} ${m.example || ""}`, q, parsed), item: m }))
      .filter(x => x.sc > 0)
      .sort((a, b) => b.sc - a.sc)
      .map(x => x.item);
    const skills = (ATLAS.skills || [])
      .map(s => ({ sc: scoreSearch(`${s.name} ${s.plugin}`, `${s.description} ${s.category}`, q, parsed), item: s }))
      .filter(x => x.sc > 0)
      .sort((a, b) => b.sc - a.sc)
      .map(x => x.item);
    const scoredTools = [];
    for (const srv of (ATLAS.mcpServers || [])) {
      for (const t of (srv.tools || [])) {
        const sc = scoreSearch(`${srv.server} ${t.name}`, `${t.summary} ${srv.category || ""}`, q, parsed);
        if (sc > 0) {
          scoredTools.push({ sc, item: { server: srv.server, name: t.name, summary: t.summary } });
        }
      }
    }
    scoredTools.sort((a, b) => b.sc - a.sc);
    const tools = scoredTools.map(x => x.item);
    const agents = (ATLAS.agents || [])
      .map(a => ({ sc: scoreSearch(`${a.name} ${a.plugin}`, a.description, q, parsed), item: a }))
      .filter(x => x.sc > 0)
      .sort((a, b) => b.sc - a.sc)
      .map(x => x.item);

    root.innerHTML = `
      <div style="margin-bottom:10px;" class="muted">
        Found <strong>${modes.length}</strong> core modes, <strong>${skills.length}</strong> slash skills, <strong>${tools.length}</strong> MCP tools, and <strong>${agents.length}</strong> agents matching <strong>"${esc(q)}"</strong>:
      </div>
      <div class="grid">
        ${modes.map(m => `
          <div class="card">
            <div class="card-title"><span>${esc(m.title)}</span><span class="cmd">${esc(m.slash)}</span></div>
            <div class="muted">${esc(m.when)}</div>
            ${actionButtons(m.example, m.slash)}
          </div>
        `).join("")}
        ${skills.slice(0, 40).map(s => `
          <div class="card">
            <div class="card-title"><span><span class="cmd">${esc(s.slash)}</span></span><span class="pill">${esc(s.plugin)}</span></div>
            <div class="muted">${esc(s.description)}</div>
            ${actionButtons(s.slash + " ", s.slash, "skill", s.name)}
          </div>
        `).join("")}
        ${tools.slice(0, 40).map(t => `
          <div class="card">
            <div class="card-title"><span class="cmd">${esc(t.name)}</span><span class="pill">${esc(t.server)}</span></div>
            <div class="muted">${esc(t.summary)}</div>
            ${actionButtons(`Use MCP tool ${t.server}/${t.name} to `, t.name, "mcp_tool", `${t.server}/${t.name}`)}
          </div>
        `).join("")}
        ${agents.map(a => `
          <div class="card">
            <div class="card-title"><span>@${esc(a.name)}</span><span class="pill">Agent · ${esc(a.plugin)}</span></div>
            <div class="muted">${esc(a.description)}</div>
            ${actionButtons(`Delegate to the ${a.name} subagent: `, a.name)}
          </div>
        `).join("")}
      </div>
    `;
    rpcNotify("ui/notifications/size-changed", { height: Math.min(800, document.body.scrollHeight + 24) });
    return;
  }

  if (currentTab === "starter") {
    document.getElementById("catBar").style.display = "none";
    const starterCount = (ATLAS.starterCards || []).reduce((acc, g) => acc + ((g.items || []).length), 0);
    root.innerHTML = `
      <div class="card" style="margin-bottom:12px;border-color:rgba(99,102,241,0.4);">
        <strong>Zero-Memorization Rule:</strong> You never have to memorize tool names. Speak in plain English and Antigravity routes automatically — or pick one of these <strong>${starterCount} highest-leverage shortcuts</strong> that cover 95% of daily workflows:
      </div>
      <div class="grid">
        ${(ATLAS.starterCards || []).map(g => `
          <div class="card">
            <div class="card-title" style="color:#a5b4fc;">${esc(g.group)}</div>
            ${g.items.map(it => `
              <div class="starter-row">
                <div style="display:flex;justify-content:space-between;gap:6px;align-items:center;">
                  <strong style="font-size:12.5px;">${esc(it.label)}</strong>
                  <span class="cmd">${esc(it.cmd)}</span>
                </div>
                <div class="muted" style="margin-top:3px;">"${esc(it.prompt)}"</div>
                ${actionButtons(it.prompt, it.cmd)}
              </div>
            `).join("")}
          </div>
        `).join("")}
      </div>
    `;
  } else if (currentTab === "skills") {
    const allSkills = ATLAS.skills || [];
    renderCatBar(allSkills);
    const filtered = currentCat === "All" ? allSkills : allSkills.filter(s => s.category === currentCat);
    root.innerHTML = `
      <div class="grid">
        ${filtered.map(s => `
          <div class="card">
            <div class="card-title"><span class="cmd">${esc(s.slash)}</span><span class="pill">${esc(s.plugin)}</span></div>
            <div class="muted">${esc(s.description || "No description.")}</div>
            ${actionButtons(s.slash + " ", s.slash, "skill", s.name)}
          </div>
        `).join("")}
      </div>
    `;
  } else if (currentTab === "mcp") {
    const srvs = ATLAS.mcpServers || [];
    renderCatBar(srvs);
    const filtered = currentCat === "All" ? srvs : srvs.filter(s => s.category === currentCat);
    root.innerHTML = filtered.map(srv => `
      <div class="card" style="margin-bottom:9px;">
        <details>
          <summary style="display:flex;justify-content:space-between;align-items:center;">
            <span><strong>${esc(srv.server)}</strong> <span class="pill">${esc(srv.category)}</span></span>
            <span class="cmd">${srv.toolCount} tools</span>
          </summary>
          <div class="grid" style="margin-top:10px;">
            ${(srv.tools || []).map(t => `
              <div class="card" style="background:var(--bg);">
                <div class="card-title"><span class="cmd">${esc(t.name)}</span></div>
                <div class="muted">${esc(t.summary)}</div>
                ${actionButtons(null, t.name, "mcp_tool", `${srv.server}/${t.name}`)}
              </div>
            `).join("") || `<div class="muted">Configured in mcp_config.json (connects on demand).</div>`}
          </div>
        </details>
      </div>
    `).join("");
  } else if (currentTab === "plugins") {
    const pls = ATLAS.plugins || [];
    renderCatBar(pls);
    const filtered = currentCat === "All" ? pls : pls.filter(p => p.category === currentCat);
    const heavy = pls.filter(p => p.weight === "Heavy").map(p => p.displayName).join(", ");
    root.innerHTML = `
      <div class="card" style="margin-bottom:12px;">
        <strong>Context Budget Tip:</strong> Having many large domain plugins enabled simultaneously can fill the prompt's skill-description budget. Heavy specialist bundles right now: <strong>${esc(heavy || "None")}</strong>. Toggle specialist packs off anytime in <strong>Customizations &gt; Installed</strong> when you aren't using them — or leave them on and use <code>/atlas</code> search!
      </div>
      <div class="grid">
        ${filtered.map(p => `
          <div class="card">
            <div class="card-title">
              <span>${esc(p.displayName)}</span>
              <span class="pill ${p.weight === 'Heavy' ? 'pill-heavy' : (p.weight === 'Lean' ? 'pill-lean' : '')}">${esc(p.weight)}</span>
            </div>
            <div class="muted">${esc(p.description)}</div>
            <div style="margin-top:8px;display:flex;flex-wrap:wrap;gap:5px;">
              <span class="pill">${p.skillCount} skills</span>
              <span class="pill">${p.mcpToolCount} MCP tools</span>
              ${p.agentCount ? `<span class="pill">${p.agentCount} agents</span>` : ""}
              ${p.hasHooks ? `<span class="pill">hooks</span>` : ""}
              ${p.ruleCount ? `<span class="pill">${p.ruleCount} rules</span>` : ""}
            </div>
            ${actionButtons(null, p.customizationLink, "plugin", p.dir)}
          </div>
        `).join("")}
      </div>
    `;
  } else if (currentTab === "agents") {
    document.getElementById("catBar").style.display = "none";
    root.innerHTML = `
      <h3 style="margin:0 0 8px 0;font-size:14px;">Built-In Power Slash Modes</h3>
      <div class="grid" style="margin-bottom:16px;">
        ${(ATLAS.coreModes || []).map(m => `
          <div class="card">
            <div class="card-title"><span>${esc(m.title)}</span><span class="cmd">${esc(m.slash)}</span></div>
            <div class="muted">${esc(m.when)}</div>
            ${actionButtons(m.example, m.slash)}
          </div>
        `).join("")}
      </div>
      <h3 style="margin:0 0 8px 0;font-size:14px;">Specialist Subagents & Primary Agents</h3>
      <div class="grid" style="margin-bottom:16px;">
        ${(ATLAS.agents || []).map(a => `
          <div class="card">
            <div class="card-title"><span>${esc(a.name)}</span><span class="pill">${esc(a.plugin)}</span></div>
            <div class="muted">${esc(a.description)}</div>
            ${actionButtons(`Use the ${a.name} subagent to `, a.name)}
          </div>
        `).join("")}
      </div>
      <h3 style="margin:0 0 8px 0;font-size:14px;">Active Always-On Rules & Lifecycle Hooks</h3>
      <div class="grid">
        ${(ATLAS.rules || []).map(r => `
          <div class="card">
            <div class="card-title"><span>Rule: ${esc(r.file)}</span><span class="pill">${esc(r.plugin)}</span></div>
            <div class="muted" style="word-break:break-all;">${esc(r.path)}</div>
          </div>
        `).join("")}
        ${(ATLAS.hooks || []).map(h => `
          <div class="card">
            <div class="card-title"><span>Hook: ${esc(h.name)}</span><span class="pill">${esc(h.plugin)}</span></div>
            <div class="muted">Events: ${esc((h.events || []).join(", "))}</div>
          </div>
        `).join("")}
      </div>
    `;
  }
  rpcNotify("ui/notifications/size-changed", { height: Math.min(800, document.body.scrollHeight + 24) });
}

async function reloadAtlas() {
  try {
    const res = await rpcSend("tools/call", { name: "open_command_deck", arguments: {} });
    if (res && res.structuredContent) hydrate(res.structuredContent);
  } catch (e) {}
}

(async () => {
  try {
    const init = await rpcSend("ui/initialize", {
      protocolVersion: "2026-01-26",
      appInfo: { name: "Command Deck", version: "1.1.0" },
      appCapabilities: {}
    });
    if (init) {
      if (init.hostContext) applyStyles(init.hostContext);
      if (init.hostCapabilities && init.hostCapabilities.message) canSendMessage = true;
    }
    rpcNotify("ui/notifications/initialized", {});
    await reloadAtlas();
  } catch (e) {}
})();
</script>
</body>
</html>
"""


def get_tools(os_key: str = None) -> list:
    k = os_key or current_os_key()
    if k == "windows":
        find_ex = "'make slides', 'windows screen click', 'peer mesh', 'powershell', '1password'"
        inspect_ex = "Skill name (e.g., 'gslides'), MCP tool ('windows-control/win_screenshot' or 'peer-mesh/peer_list'), or plugin name."
    elif k == "darwin":
        find_ex = "'make slides', 'mac screen click', 'peer mesh', 'calendar', '1password'"
        inspect_ex = "Skill name (e.g., 'gslides'), MCP tool ('peekaboo/see' or 'peer-mesh/peer_list'), or plugin name."
    else:
        find_ex = "'make slides', 'peer mesh', 'linux', 'calendar', '1password'"
        inspect_ex = "Skill name (e.g., 'gslides'), MCP tool ('peer-mesh/peer_list' or 'memory_search'), or plugin name."
    return [
        {
            "name": "open_command_deck",
            "description": "Open the visual Command Deck & Capability Atlas in the side panel or sidebar, aggregating every installed plugin, slash skill, MCP server/tool, subagent, rule, and 80/20 workflow.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "filter_query": {"type": "string", "description": "Optional initial search query."},
                },
            },
            "_meta": {
                "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {"type": "aux_pane", "title": "Command Deck"},
                        {"type": "global", "title": "Command Deck"},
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
            "description": "Inspect the full SKILL.md instructions of a skill, the full JSON parameter schema of an MCP tool, or all components of a plugin.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["skill", "mcp_tool", "plugin"]},
                    "target": {"type": "string", "description": inspect_ex},
                },
                "required": ["kind", "target"],
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
    ]


TOOLS = get_tools()


def handle_tool(name: str, args: dict) -> dict:
    atlas = build_atlas()
    if name == "open_command_deck":
        fq = (args.get("filter_query") or "").strip()
        if fq:
            atlas["initialFilterQuery"] = fq
        st = atlas["stats"]
        summary = (
            f"Command Deck ready: {st['pluginCount']} plugins, "
            f"{st['skillCount'] + st['coreModeCount']} slash commands/skills, "
            f"{st['mcpServerCount']} MCP servers ({st['mcpToolCount']} tools), "
            f"{st['agentCount']} specialist agents, {st['ruleCount']} rules, {st['hookCount']} hooks."
        )
        if fq:
            summary += f" Initial filter: '{fq}'."
        return {"content": [{"type": "text", "text": summary}], "structuredContent": atlas}

    if name == "atlas_find":
        res = search_atlas(atlas, args.get("query", ""), limit=int(args.get("limit", 12)))
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "atlas_inspect":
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
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                    },
                    "serverInfo": {"name": "command-deck-atlas", "version": "1.1.0"},
                    "instructions": "Live searchable Command Deck & Capability Atlas across all Antigravity plugins, skills, MCP tools, and agents.",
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
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Command Deck & Capability Atlas",
                            "description": "Interactive visual directory of all installed Antigravity skills, slash commands, MCP tools, plugins, and agents.",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
            elif method == "resources/read":
                uri = (msg.get("params") or {}).get("uri", "")
                if uri == APP_URI:
                    result = {
                        "contents": [
                            {
                                "uri": APP_URI,
                                "mimeType": "text/html;profile=mcp-app",
                                "text": ATLAS_HTML,
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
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


def run_cli(query: str) -> None:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    atlas = build_atlas()
    st = atlas["stats"]
    print(f"=== Antigravity Command Deck ({st['pluginCount']} plugins · {st['skillCount'] + st['coreModeCount']} commands · {st['mcpServerCount']} MCP servers · {st['mcpToolCount']} tools) ===")
    if not query:
        for g in atlas["starterCards"]:
            print(f"\n{g['group']}")
            for it in g["items"]:
                print(f"  {it['cmd']:<30} {it['label']}")
        return
    res = search_atlas(atlas, query, limit=10)
    if res["core_modes"]:
        print("\n[Core Modes]")
        for m in res["core_modes"]:
            print(f"  {m['slash']:<24} {m['title']} — {m['when']}")
    if res["skills"]:
        print("\n[Slash Skills]")
        for s in res["skills"]:
            print(f"  {s['slash']:<28} ({s['plugin']}) {s['description'][:95]}")
    if res["mcp_tools"]:
        print("\n[MCP Tools]")
        for t in res["mcp_tools"]:
            print(f"  {t['server']}/{t['tool']:<26} {t['summary'][:90]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", nargs="?", const="", default=None, help="Run terminal search or print 80/20 cheat sheet")
    ns = parser.parse_args()
    if ns.cli is not None:
        run_cli(ns.cli)
    else:
        serve_stdio()
