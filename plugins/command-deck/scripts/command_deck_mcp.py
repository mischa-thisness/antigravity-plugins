#!/usr/bin/env python3
"""
Command Deck & Capability Atlas MCP Server + SEP-1865 Interactive App + CLI (v2.1.0).
Dynamically indexes ALL installed Antigravity plugins, built-in & user skills,
slash commands, cached MCP servers/tools, custom subagents, rules, hooks,
official & custom vector iconography, LIVE cross-peer USAGE ANALYTICS,
actionable rule/hook inspection + /council auditing, and NATURAL-LANGUAGE AUTO-ROUTING.
Pure Python 3.9+ stdlib — zero external dependencies.
"""
import argparse
import json
import os
import platform
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import command_deck_analytics as analytics_mod  # noqa: E402
import command_deck_icons as icons_mod  # noqa: E402
import dictation_audit as dictation_mod  # noqa: E402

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
    "linux": ["cachy", "cachyos", "arch", "pacman", "systemd", "notify-send", "peer-mesh", "bash", "shell"],
    "window": ["windows-control", "macos-control", "peekaboo", "click", "focus", "screen", "desktop", "ui"],
    "click": ["windows-control", "macos-control", "peekaboo", "ui", "screen", "window", "browser"],
    "screen": ["screenshot", "capture", "peekaboo", "macos_capture_screen", "windows-control", "win_screenshot", "see", "ui"],
    "mesh": ["peer-mesh", "peer", "tailscale", "tailscale-admin", "remote", "mac-host", "win-host", "linux-host", "sync", "daemon"],
    "peer": ["peer-mesh", "mesh", "tailscale", "remote", "exec", "sync"],
    "tailscale": ["tailscale-admin", "peer-mesh", "vpn", "mesh", "tailnet", "acl", "dns"],
    "password": ["1password", "op-bot", "vault", "secret", "credential"],
    "news": ["tavily", "briefing", "rss", "headlines", "hn", "arxiv"],
    "research": ["tavily", "arxiv", "biorxiv", "pubmed", "europepmc", "clinical", "fda", "literature"],
    "memory": ["cortex", "cortex-memory", "remember", "recall", "intent", "soul", "knowledge", "transcript", "wrap"],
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
    "privacy": ["life-os", "privacy-sweep", "statutory-counsel", "ccpa", "cpra", "fcra", "fdcpa", "broker", "legal", "deletion"],
    "math": ["physproof-lean", "lean", "lean4", "proof", "theorem", "physics"],
    "shortcut": ["keysight", "hotkey", "keybinding", "productivity"],
    "analytics": ["usage", "frequency", "stats", "command-deck", "atlas", "autoroute", "metrics"],
    "dictation": ["hex", "voice", "vocabulary", "replacements", "prompts", "parity", "audit", "cogency"],
    "hex": ["dictation", "voice", "vocabulary", "replacements", "hex-annotate", "parakeet"],
    "prompts": ["dictation", "hex", "cogency", "audit", "skills", "slash"],
}

CORE_MODES = [
    {"slash": "/plan", "title": "Step-by-Step Plan", "category": "Core Modes", "iconKey": "mode:/plan", "when": "Complex feature or change where you want to review the plan before execution.", "example": "/plan Design and implement a clean authentication flow"},
    {"slash": "/grill-me", "title": "Interactive Design Interview", "category": "Core Modes", "iconKey": "mode:/grill-me", "when": "Requirements have open design trade-offs; Antigravity interviews you first to align.", "example": "/grill-me Help me architect my new SaaS backend"},
    {"slash": "/goal", "title": "Unstoppable Goal Loop", "category": "Core Modes", "iconKey": "mode:/goal", "when": "Long-running or overnight objective; blocks premature stops until concrete evidence passes.", "example": "/goal Fix every failing test and verify clean build"},
    {"slash": "/boost", "title": "Adversarial Deep Debugging", "category": "Core Modes", "iconKey": "mode:/boost", "when": "Hard race conditions, tricky algorithms, or subtle bugs needing multi-round challenge & verification.", "example": "/boost Track down and fix the memory leak in worker pool"},
    {"slash": "/swarm", "title": "Live Multi-Worker Board", "category": "Core Modes", "iconKey": "mode:/swarm", "when": "Broad work splitting cleanly across independent files, modules, or parallel tracks.", "example": "/swarm Audit and modernize all 6 API route modules in parallel"},
    {"slash": "/teamwork", "title": "Multi-Milestone Engineering Team", "category": "Core Modes", "iconKey": "mode:/teamwork", "when": "Hours-to-days builds, simulations, or proofs with Sentinel + Critic/Challenger/Auditor gates.", "example": "/teamwork Build a full benchmarked search engine prototype"},
    {"slash": "/btw", "title": "Non-Blocking Side Question", "category": "Core Modes", "iconKey": "mode:/btw", "when": "Ask a quick read-only question in a side tab without interrupting your main running task.", "example": "/btw Where is the auth token validated in this repo?"},
    {"slash": "/browser", "title": "Live Browser Agent", "category": "Core Modes", "iconKey": "mode:/browser", "when": "Navigate, click, fill forms, or inspect live authenticated web apps.", "example": "/browser Open localhost:3000 and test the checkout flow"},
    {"slash": "/automation", "title": "Scheduled Cron Sidecar", "category": "Core Modes", "iconKey": "mode:/automation", "when": "Run a recurring background task hourly, daily, or weekly.", "example": "/automation Every morning at 8am summarize breaking AI news and my calendar"},
    {"slash": "/learn", "title": "Persist Session Lesson", "category": "Core Modes", "iconKey": "mode:/learn", "when": "Save a correction or tricky repo setup as a permanent rule or skill.", "example": "/learn Always use uv run pytest for tests in this workspace"},
    {"slash": "/compact", "title": "Compact Conversation Context", "category": "Core Modes", "iconKey": "mode:/compact", "when": "Long conversation where you want to free up context window space.", "example": "/compact"},
    {"slash": "/schedule", "title": "One-Shot Timer or Cron", "category": "Core Modes", "iconKey": "mode:/schedule", "when": "Schedule an instruction to run later on a one-shot timer or recurring cron.", "example": "/schedule Remind me in 30 minutes to check the build"},
]


def get_starter_cards(os_key: str = None) -> list:
    key = os_key or current_os_key()
    if key == "windows":
        os_group = {
            "group": "4. Desktop, Screen, Phone & Peer Mesh (Windows)",
            "iconKey": "windows-control",
            "subtitle": "Direct autonomous OS control, multi-monitor snapping, cross-peer commands & Pixel 10 Pro XL.",
            "items": [
                {"label": "Windows 11 displays, windows & AudioGuard", "cmd": "/windows-control", "iconKey": "windows-control", "cue": "Auto-triggered on desktop tasks", "prompt": "Inspect my current Windows 11 windows, displays, and audio devices with windows-control."},
                {"label": "Windows clipboard, Everything search, Toast & HUD", "cmd": "/windows-bridge", "iconKey": "windows-bridge", "cue": "Native Win32 MCP", "prompt": "Use windows-bridge to check desktop state, notifications, and system hygiene."},
                {"label": "Cross-machine Peer Mesh (win-host <-> mac-host)", "cmd": "/peer-mesh", "iconKey": "peer-mesh", "cue": "Say 'run this on mac-host'", "prompt": "Check peer_list across my Tailscale mesh and report health of all peers."},
                {"label": "Live Peer Mesh Activity Monitor", "cmd": "/mesh-monitor", "iconKey": "peer-mesh", "cue": "Say 'mesh monitor'", "prompt": "Open the Peer Mesh Monitor and show live/recent remote commands across peers."},
                {"label": "Pixel 10 Pro XL remote control & scrcpy", "cmd": "/pixel-control", "iconKey": "pixel-bridge", "cue": "Say 'mirror my Pixel'", "prompt": "Check my Pixel 10 Pro XL status, notifications, and connection health."},
                {"label": "Proactive Heartbeat & watchlist check", "cmd": "/heartbeat", "iconKey": "skill:heartbeat", "cue": "Say 'run a heartbeat check'", "prompt": "/heartbeat Run a proactive check across my Standing Intents, watchlists, and Windows PC status."},
            ],
        }
    elif key == "darwin":
        os_group = {
            "group": "4. Desktop, Screen, Phone & Peer Mesh (macOS)",
            "iconKey": "macos-control",
            "subtitle": "Direct autonomous M3 Pro control, Peekaboo, Hammerspoon, cross-peer commands & Pixel 10 Pro XL.",
            "items": [
                {"label": "M3 Pro Mac control (Peekaboo / HS / Audio)", "cmd": "/macos-control", "iconKey": "macos-control", "cue": "Auto-triggered on macOS tasks", "prompt": "Inspect my current macOS windows with Peekaboo and check audio/display hygiene."},
                {"label": "macOS Reminders, Notes & Spotlight bridge", "cmd": "/macos-bridge", "iconKey": "macos-bridge", "cue": "Native macOS MCP", "prompt": "Coordinate macOS Reminders, Notes, and Spotlight via macos-bridge for this task."},
                {"label": "Cross-machine Peer Mesh (mac-host <-> win-host)", "cmd": "/peer-mesh", "iconKey": "peer-mesh", "cue": "Say 'run this on legion'", "prompt": "Check peer_list across my Tailscale mesh and report health of all peers."},
                {"label": "Live Peer Mesh Activity Monitor", "cmd": "/mesh-monitor", "iconKey": "peer-mesh", "cue": "Say 'mesh monitor'", "prompt": "Open the Peer Mesh Monitor and show live/recent remote commands across peers."},
                {"label": "Pixel 10 Pro XL remote control & scrcpy", "cmd": "/pixel-control", "iconKey": "pixel-bridge", "cue": "Say 'mirror my Pixel'", "prompt": "Check my Pixel 10 Pro XL status, notifications, and connection health."},
                {"label": "Proactive Heartbeat & watchlist check", "cmd": "/heartbeat", "iconKey": "skill:heartbeat", "cue": "Say 'run a heartbeat check'", "prompt": "/heartbeat Run a proactive check across my Standing Intents, watchlists, and Mac status."},
            ],
        }
    else:
        os_group = {
            "group": "4. Linux Workstation, Phone & Peer Mesh",
            "iconKey": "peer-mesh",
            "subtitle": "Cross-machine mesh orchestration, developer toolchain & proactive health audits.",
            "items": [
                {"label": "Cross-machine Peer Mesh (linux-host / mac-host / win)", "cmd": "/peer-mesh", "iconKey": "peer-mesh", "cue": "Say 'check peer mesh'", "prompt": "Check peer_list across my Tailscale mesh and run a cross-machine health check."},
                {"label": "Audit & bootstrap developer toolchain", "cmd": "/bootstrap-stack", "iconKey": "agency-engine", "cue": "Cross-OS stack audit", "prompt": "/bootstrap-stack Audit my Linux workstation toolchain and show what is installed."},
                {"label": "Proactive Heartbeat & watchlist check", "cmd": "/heartbeat", "iconKey": "skill:heartbeat", "cue": "Say 'run a heartbeat check'", "prompt": "/heartbeat Run a proactive check across my Standing Intents and workstation status."},
            ],
        }

    return [
        {
            "group": "1. Think, Plan & Debate",
            "iconKey": "mode:/plan",
            "subtitle": "Resolve ambiguity, plan architecture, and stress-test high-stakes decisions before coding.",
            "items": [
                {"label": "Interactive design interview first", "cmd": "/grill-me", "iconKey": "mode:/grill-me", "cue": "Client slash mode", "prompt": "/grill-me Interview me to nail down the architecture and edge cases before we build."},
                {"label": "Reviewable step-by-step plan", "cmd": "/plan", "iconKey": "mode:/plan", "cue": "Client slash mode", "prompt": "/plan Design a clean implementation plan with verification gates before editing code."},
                {"label": "3-agent adversarial Executive Council", "cmd": "/council", "iconKey": "skill:council", "cue": "Say 'convene the council'", "prompt": "/council Stress-test the trade-offs, risks, and architecture of this decision."},
                {"label": "Ask a quick side question mid-flight", "cmd": "/btw", "iconKey": "mode:/btw", "cue": "Client slash mode", "prompt": "/btw Explain what this config file does without interrupting the current task."},
            ],
        },
        {
            "group": "2. Unattended Execution & Parallel Swarms",
            "iconKey": "mode:/swarm",
            "subtitle": "Run multi-hour builds, deep debugging challenge loops, and parallel multi-agent pipelines.",
            "items": [
                {"label": "Unstoppable verified goal loop", "cmd": "/goal", "iconKey": "mode:/goal", "cue": "Client slash mode", "prompt": "/goal Complete the entire implementation, run all tests, and verify zero errors."},
                {"label": "Adversarial deep debugging rounds", "cmd": "/boost", "iconKey": "mode:/boost", "cue": "Client slash mode", "prompt": "/boost Find the root cause of this bug, challenge the fix, and prove it with tests."},
                {"label": "Live multi-worker agent board", "cmd": "/swarm", "iconKey": "mode:/swarm", "cue": "Client slash mode", "prompt": "/swarm Split these independent modules across parallel workers with a verifier."},
                {"label": "Multi-milestone engineering team", "cmd": "/teamwork", "iconKey": "mode:/teamwork", "cue": "Client slash mode", "prompt": "/teamwork Build and benchmark this multi-milestone system with critic gates."},
                {"label": "Programmable Python agent fan-out", "cmd": "/run-workflow", "iconKey": "skill:run-workflow", "cue": "Auto-selected for fan-outs", "prompt": "Write a run_workflow Python pipeline to fan out this audit across all modules in parallel."},
            ],
        },
        {
            "group": "3. Memory, Closeout & Self-Improvement",
            "iconKey": "cortex-memory",
            "subtitle": "Persist knowledge across sessions, sync Cortex across peers, and compound solved workflows.",
            "items": [
                {"label": "Session closeout & Cortex peer sync", "cmd": "/wrap", "iconKey": "skill:wrap", "cue": "Auto-routed: say 'wrap this up'", "prompt": "Wrap this up and sync Cortex across win-host and mac-host."},
                {"label": "Cortex Hub, Memories & Standing Intents", "cmd": "/memory", "iconKey": "cortex-memory", "cue": "Say 'open cortex hub'", "prompt": "Open the Cortex Hub and show my active Standing Intents and pinned memories."},
                {"label": "Save workflow as a reusable Routine", "cmd": "/routine", "iconKey": "skill:routine", "cue": "Say 'save this as a routine'", "prompt": "/routine Turn the workflow we just completed into a reusable parameterized routine."},
                {"label": "Mine recent transcripts for upgrades", "cmd": "/evolve", "iconKey": "skill:evolve", "cue": "Say 'mine my recent sessions'", "prompt": "/evolve Mine recent sessions for friction and distill durable memories and skills."},
                {"label": "Persist a correction or repo rule", "cmd": "/learn", "iconKey": "mode:/learn", "cue": "Client slash mode", "prompt": "/learn Persist the convention we just discovered as a reusable rule."},
                {"label": "Free context window in long chats", "cmd": "/compact", "iconKey": "mode:/compact", "cue": "Client slash mode", "prompt": "/compact"},
            ],
        },
        os_group,
        {
            "group": "5. Life OS, Comms & Workspace",
            "iconKey": "life-os",
            "subtitle": "Real-life tasks, Money Manager, Gmail, Fastmail, Beeper SMS/iMessage, Keep, Calendar & Drive.",
            "items": [
                {"label": "Life OS Briefing, To-Dos & Money Manager", "cmd": "/life-os", "iconKey": "life-os", "cue": "Say 'give me a life briefing'", "prompt": "Open Life OS and give me a concise executive briefing on P0 deadlines and untriaged comms."},
                {"label": "Gmail inbox search, triage & drafts", "cmd": "/gmail", "iconKey": "gmail", "cue": "Auto-triggered (52x)", "prompt": "Check my unread important Gmail threads and summarize action items."},
                {"label": "Fastmail JMAP (you@example.com)", "cmd": "/fastmail", "iconKey": "fastmail-bridge", "cue": "Say 'check my Fastmail'", "prompt": "Search my Fastmail inbox for unread important messages and summarize them."},
                {"label": "Beeper SMS/RCS, iMessage, WhatsApp & Signal", "cmd": "/beeper", "iconKey": "beeper-bridge", "cue": "Auto-routed: say 'check Beeper'", "prompt": "Search my recent Beeper messages and flag anything needing a reply."},
                {"label": "Google Calendar schedule & free/busy", "cmd": "/gcalendar", "iconKey": "gcalendar", "cue": "Auto-routed: 'on my calendar'", "prompt": "Show what's on my Google Calendar today and tomorrow."},
                {"label": "Google Keep notes & checklists", "cmd": "/keep", "iconKey": "keep-bridge", "cue": "Say 'check my Keep notes'", "prompt": "List my pinned Google Keep notes and active checklists."},
                {"label": "Google Drive, Docs, Sheets, Slides & Notion", "cmd": "/gdrive", "iconKey": "gdrive", "cue": "Auto-routed for Google Docs/Drive", "prompt": "Search my Google Drive for recent documents and summarize key files."},
            ],
        },
        {
            "group": "6. Home, Media, Photos, Privacy & Security",
            "iconKey": "life-os",
            "subtitle": "Local-only Sonos Beam Gen 2, Google Photos vault, Tailscale admin, Life OS Privacy Command Center & 1Password.",
            "items": [
                {"label": "Sonos Beam Gen 2 local UPnP audio", "cmd": "/sonos", "iconKey": "sonos-bridge", "cue": "Auto-routed: say 'Sonos'", "prompt": "Check Sonos Beam Gen 2 status, volume, Night Sound, and Speech Enhancement."},
                {"label": "Google Photos AI search & EXIF vault", "cmd": "/google-photos", "iconKey": "google-photos-bridge", "cue": "Say 'search Google Photos'", "prompt": "Check Google Photos bridge status and search recent photos."},
                {"label": "Tailscale tailnet devices, DNS & ACLs", "cmd": "/tailscale", "iconKey": "tailscale-admin", "cue": "Auto-routed: say 'tailnet'", "prompt": "Inspect my Tailscale tailnet devices, exit nodes, and DNS health."},
                {"label": "Life OS Privacy Command Center, CCPA/DROP & Debt Ledger", "cmd": "/privacy-sweep", "iconKey": "life-os", "cue": "Auto-routed: 'privacy command center'", "prompt": "Open Life OS to the Privacy Command Center tab and show active CCPA deletion cases, P0 password rotations, and pending follow-ups."},
                {"label": "1Password Bot Vault CLI (zero-prompt)", "cmd": "/op-bot", "iconKey": "op-bot", "cue": "Auto-triggered (24x)", "prompt": "Search the 1Password Bot vault for matching credentials using op-bot."},
                {"label": "Dual-vantage home network DFIR audit", "cmd": "/weekly-home-network-audit", "iconKey": "skill:weekly-home-network-audit", "cue": "Say 'home network audit'", "prompt": "Run the read-only dual-vantage weekly home network & DFIR audit."},
            ],
        },
        {
            "group": "7. Cloud, Compute, Web, Repos & Visuals",
            "iconKey": "colab-cloud-hub",
            "subtitle": "Colab/GCloud GPUs, Cloudflare Workers, Browser agent, Grok Bot bridge, Hex Annotate & repo sync.",
            "items": [
                {"label": "Colab GPU sessions & GCP credit runway", "cmd": "/cloud-hub", "iconKey": "colab-cloud-hub", "cue": "Say 'check my colab credits'", "prompt": "Open the Colab & GCloud Hub and show active sessions plus credit balance."},
                {"label": "Sync all mischa-thisness GitHub repos", "cmd": "/sync-repos", "iconKey": "skill:sync-repos", "cue": "Auto-routed: 'sync all my repos'", "prompt": "Safely fetch and fast-forward pull all my GitHub repos across win-host and mac-host."},
                {"label": "Grok Bot Sovereign Bridge & webhooks", "cmd": "/grokbot-bridge", "iconKey": "grokbot-bridge", "cue": "Say 'check Grok Bot'", "prompt": "Check end-to-end health of the Grok Bot <-> Antigravity bridge."},
                {"label": "Live authenticated web browser agent", "cmd": "/browser", "iconKey": "mode:/browser", "cue": "Client mode or web prompt", "prompt": "/browser Open the target web app and complete the workflow."},
                {"label": "Cloudflare Workers, Pages, D1, R2 & Zero Trust", "cmd": "/cloudflare", "iconKey": "cloudflare", "cue": "Auto-triggered on CF repos", "prompt": "Inspect this Cloudflare Workers project and verify bindings and deployment config."},
                {"label": "Read Hex Annotate screen captures", "cmd": "/hex-annotate", "iconKey": "skill:hex-annotate", "cue": "Auto-triggered on .hexannotation", "prompt": "Inspect my latest Hex Annotate capture frames and red marks."},
            ],
        },
        {
            "group": "8. Deep Research, Formal Proofs & Automation",
            "iconKey": "physproof-lean",
            "subtitle": "Parallel multi-agent research, Tavily web intelligence, Lean 4 epistemic audits & scheduled jobs.",
            "items": [
                {"label": "Parallel multi-agent Deep Research", "cmd": "/deep-research", "iconKey": "skill:deep-research", "cue": "Say 'do deep research on...'", "prompt": "Conduct multi-agent deep research on this topic and synthesize a cited report."},
                {"label": "Tavily real-time web search & extraction", "cmd": "/tavily-search", "iconKey": "tavily", "cue": "Auto-triggered for live web facts", "prompt": "Search the web with Tavily for the latest authoritative primary sources on this topic."},
                {"label": "PhysProof Lean 4 epistemic audit", "cmd": "/lean-audit", "iconKey": "physproof-lean", "cue": "Say 'Lean epistemic audit'", "prompt": "Run a PhysProof-grade Lean 4 epistemic audit checking axioms, vacuity, and sorrys."},
                {"label": "Scheduled recurring background automation", "cmd": "/automation", "iconKey": "mode:/automation", "cue": "Client slash mode", "prompt": "/automation Design and schedule a recurring background check."},
                {"label": "Inspect & build Antigravity customizations", "cmd": "/agy-customizations", "iconKey": "skill:agy-customizations", "cue": "Skills, rules, hooks & MCP apps", "prompt": "Audit my Antigravity skills, rules, hooks, and MCP plugins for best practices."},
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
    if any(x in key for x in ("cortex", "agency-engine", "command-deck", "tavily", "deep-research")):
        return "Sovereign & Research"
    if any(x in key for x in ("peer-mesh", "tailscale", "home-network")):
        return "Mesh & Networking"
    if any(x in key for x in ("windows-control", "windows-bridge", "op-bot")):
        return "Windows & Desktop"
    if any(x in key for x in ("macos-control", "macos-bridge", "macos", "peekaboo", "automator")):
        return "macOS & Desktop"
    if any(x in key for x in ("browse", "chrome-devtools", "chrome_devtools", "onepassword", "hex-annotate")):
        return _desktop_domain(os_key)
    if any(x in key for x in ("beeper", "fastmail")):
        return "Comms & Messaging"
    if any(x in key for x in ("pixel-bridge", "android")):
        return "Devices & Mobile"
    if any(x in key for x in ("sonos", "media-arr", "google-photos")):
        return "Media & Home"
    if any(x in key for x in ("garmin", "strava")):
        return "Health & Fitness"
    if any(x in key for x in ("privacy-sweep", "statutory-counsel")):
        return "Privacy & Legal"
    if any(x in key for x in ("physproof", "lean", "scien", "arxiv", "biorxiv", "europepmc", "pubmed", "clinical", "openfda", "predictingthepast")):
        return "Science & Math"
    if any(x in key for x in ("keep-bridge", "gmail", "gcal", "gdoc", "gdriv", "gsheet", "gslide", "notion", "life-os")):
        return "Google & Notion"
    if any(x in key for x in ("data-agent-kit", "bigquery", "bigtable", "spanner", "alloydb", "cloudsql", "firestore", "spark", "dbt", "airflow", "composer", "gcs", "google-cloud", "google_maps", "google-developer", "colab-cloud-hub")):
        return "Data & GCP"
    if any(x in key for x in ("vercel", "cloudflare", "wrangler", "gemini-api", "antigravity-sdk", "grokbot", "agy-bridge", "firebase", "stripe", "modern-web", "sync-repos")):
        return "Web, AI & Cloud"
    if any(x in key for x in ("figma", "generative_ui", "image", "unity")):
        return "Design & Media"
    return "Other"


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
            if f not in seen:
                seen.add(f)
                found.append(f)
    return found


def _empty_usage() -> dict:
    return {
        "total": 0,
        "explicit": 0,
        "auto": 0,
        "autoRouted": 0,
        "uses7d": 0,
        "uses30d": 0,
        "sessions": 0,
        "lastUsedAt": "",
    }


def _file_metrics(fp: Path) -> tuple:
    try:
        txt = fp.read_text(encoding="utf-8", errors="replace")
        lines = len(txt.splitlines())
        est_tokens = max(1, round(len(txt) / 4))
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
        u = by_skill.get(s["name"]) or _empty_usage()
        s["usage"] = u
        s["autoRouteId"] = route_by_skill.get(s["name"].lower(), "")

    for m in atlas["coreModes"]:
        u = by_mode.get(m["slash"]) or _empty_usage()
        m["usage"] = u

    for srv in atlas["mcpServers"]:
        su = by_srv.get(srv["server"]) or _empty_usage()
        srv["usage"] = {"total": su["total"], "sessions": su["sessions"], "lastUsedAt": su["lastUsedAt"]}
        for t in srv["tools"]:
            tu = by_tool.get(f"{srv['server']}/{t['name']}") or _empty_usage()
            t["uses"] = tu["total"]
            t["lastUsedAt"] = tu["lastUsedAt"]

    for a in atlas["agents"]:
        au = by_agent.get(a["name"]) or _empty_usage()
        a["usage"] = {"total": au["total"], "sessions": au["sessions"], "lastUsedAt": au["lastUsedAt"]}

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
        "topSkills": ana.get("topSkills", []),
        "topModes": ana.get("topModes", []),
        "topMcpTools": ana.get("topMcpTools", []),
        "topAgents": ana.get("topAgents", []),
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


def build_atlas(include_analytics: bool = True, days: int = 0, host_filter: str = "") -> dict:
    os_key = current_os_key()
    plugins = []
    plugins_icon_meta = []
    plugins_by_name = {}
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
                    "iconKey": _skill_icon_key(sname, "builtin"),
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
                    "iconKey": _skill_icon_key(sname, "user-skills"),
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
            p_icon = icons_mod.resolve_plugin_icon(pdir, pname, manifest)
            plugins_icon_meta.append({"name": pname, "dir": pdir.name, "icon": p_icon})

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
                        "iconKey": _skill_icon_key(sname, pname),
                        "description": re.sub(r"\s+", " ", fm.get("description") or "").strip()[:240],
                        "path": str(sf),
                    }
                )

            afiles = list((pdir / "agents").glob("*.md")) if (pdir / "agents").exists() else []
            for af in sorted(afiles):
                txt = af.read_text(encoding="utf-8", errors="replace")
                fm = parse_frontmatter(txt)
                aname = fm.get("name") or af.stem
                a_icon = f"agent:{aname}" if f"agent:{aname}" in icons_mod.CUSTOM_ICONS else pname
                agents.append(
                    {
                        "name": aname,
                        "plugin": pname,
                        "iconKey": a_icon,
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
                lines, est_tok, furi, preview = _file_metrics(rf)
                rules.append(
                    {
                        "plugin": pname,
                        "iconKey": pname,
                        "file": rf.name,
                        "path": str(rf),
                        "fileUri": furi,
                        "lines": lines,
                        "estTokens": est_tok,
                        "preview": preview,
                    }
                )

            plugin_hooks_added = 0
            for hcand in (pdir / "hooks.json", pdir / "hooks" / "hooks.json"):
                if not hcand.exists():
                    continue
                try:
                    hj = json.loads(strip_jsonc(hcand.read_text(encoding="utf-8", errors="replace")))
                    h_lines, h_tok, h_uri, _ = _file_metrics(hcand)
                    for hname, hcfg in hj.items():
                        if isinstance(hcfg, dict):
                            if hcfg.get("enabled") is False:
                                continue
                            evs = [k for k in hcfg.keys() if k not in ("enabled",)]
                            if evs:
                                hooks.append(
                                    {
                                        "plugin": pname,
                                        "iconKey": pname,
                                        "name": hname,
                                        "events": evs,
                                        "path": str(hcand),
                                        "fileUri": h_uri,
                                        "lines": h_lines,
                                        "estTokens": h_tok,
                                    }
                                )
                                plugin_hooks_added += 1
                except Exception:
                    pass
            has_hooks = plugin_hooks_added > 0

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
                "description": pdesc[:220],
                "skillCount": enabled_skill_count,
                "mcpToolCount": mcp_tools_n,
                "agentCount": len(afiles),
                "ruleCount": len(rfiles),
                "hasHooks": has_hooks,
                "weight": weight,
                "weightScore": weight_score,
                "customizationLink": f"customization://{pdir.name}",
            }
            plugins.append(p_entry)
            plugins_by_name[pname] = p_entry
            plugins_by_name[pdir.name] = p_entry

    # Built-in agents
    builtin_agents = [
        {"name": "browser", "plugin": "builtin", "iconKey": "agent:browser", "mainAgent": False, "subagent": True, "description": "Operates built-in webview browser to click, fill forms, scroll, screenshot, and drive live authenticated web apps."},
        {"name": "research", "plugin": "builtin", "iconKey": "agent:research", "mainAgent": False, "subagent": True, "description": "Read-only sandboxed subagent for broad codebase exploration and file survey without cluttering main context."},
        {"name": "image-generator", "plugin": "builtin", "iconKey": "agent:image-generator", "mainAgent": False, "subagent": True, "description": "Generates or edits images from a descriptive brief and saves PNG/WebP outputs."},
        {"name": "self", "plugin": "builtin", "iconKey": "agent:self", "mainAgent": False, "subagent": True, "description": "Cloned subagent inheriting the full parent toolset, system prompt, and model for parallel background execution."},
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
                    tdesc = re.sub(r"^This is a tool from the [^\s]+ MCP server\.\s*", "", tdesc)
                    tlist.append({"name": tname, "summary": tdesc[:150]})
                except Exception:
                    tlist.append({"name": tf.stem, "summary": ""})
            total_mcp_tools += len(tlist)
            disp_title, desc, ico_key, srv_cat = icons_mod.describe_mcp_server(srv_dir.name, tlist, plugins_by_name, os_key)
            mcp_servers.append(
                {
                    "server": srv_dir.name,
                    "title": disp_title,
                    "description": desc,
                    "iconKey": ico_key,
                    "category": srv_cat,
                    "toolCount": len(tlist),
                    "tools": tlist,
                }
            )

    # Also note configured global MCP servers not yet in cache
    global_mcp_cfg = CONFIG_ROOT / "mcp_config.json"
    if global_mcp_cfg.exists():
        try:
            gcfg = json.loads(strip_jsonc(global_mcp_cfg.read_text(encoding="utf-8", errors="replace"))).get("mcpServers", {})
            existing_names = {s["server"] for s in mcp_servers}
            for gname in sorted(gcfg.keys()):
                if gname not in existing_names:
                    disp_title, desc, ico_key, srv_cat = icons_mod.describe_mcp_server(gname, [], plugins_by_name, os_key)
                    mcp_servers.append(
                        {
                            "server": gname,
                            "title": disp_title,
                            "description": desc,
                            "iconKey": ico_key,
                            "category": srv_cat,
                            "toolCount": 0,
                            "tools": [],
                        }
                    )
        except Exception:
            pass

    total_rule_tokens = sum(r.get("estTokens", 0) for r in rules)
    stats = {
        "pluginCount": len(plugins),
        "skillCount": len(skills),
        "coreModeCount": len(CORE_MODES),
        "mcpServerCount": len(mcp_servers),
        "mcpToolCount": total_mcp_tools,
        "agentCount": len(agents),
        "ruleCount": len(rules),
        "ruleEstTokens": total_rule_tokens,
        "hookCount": len(hooks),
    }

    icon_registry = icons_mod.build_icon_registry(plugins_icon_meta)

    atlas = {
        "platform": os_key,
        "stats": stats,
        "icons": icon_registry,
        "synonyms": SYNONYMS,
        "starterCards": get_starter_cards(os_key),
        "coreModes": [dict(m) for m in CORE_MODES],
        "plugins": plugins,
        "skills": skills,
        "mcpServers": mcp_servers,
        "agents": agents,
        "rules": rules,
        "hooks": hooks,
    }

    if include_analytics:
        try:
            ana = analytics_mod.query_analytics(atlas=atlas, days=days, host_filter=host_filter, refresh=True)
            routes_cfg = analytics_mod.load_auto_routes()
            _attach_analytics(atlas, ana, routes_cfg)
        except Exception as exc:
            atlas["analytics"] = {"error": str(exc), "summary": {}}
            atlas["autoRoutes"] = {"enabled": True, "rules": []}
        try:
            atlas["dictationAudit"] = dictation_mod.load_cached_audit(auto_run_if_missing=True)
        except Exception as exc:
            atlas["dictationAudit"] = {"error": str(exc), "summary": {}}

    return atlas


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
                safe_p = _ensure_within_root(Path(r["path"]), GEMINI_ROOT)
                body = safe_p.read_text(encoding="utf-8", errors="replace")[:16000]
                return {
                    "kind": "rule",
                    "plugin": r["plugin"],
                    "file": r["file"],
                    "path": str(safe_p),
                    "lines": r.get("lines", 0),
                    "estTokens": r.get("estTokens", 0),
                    "content": body,
                }
        raise ValueError(f"Rule not found: {target}")
    if kind == "hook":
        for h in atlas["hooks"]:
            if h["path"] == raw_target or f"{h['plugin']}/{h['name']}" == raw_target:
                safe_p = _ensure_within_root(Path(h["path"]), GEMINI_ROOT)
                body = safe_p.read_text(encoding="utf-8", errors="replace")[:16000]
                return {
                    "kind": "hook",
                    "plugin": h["plugin"],
                    "name": h["name"],
                    "events": h.get("events", []),
                    "path": str(safe_p),
                    "content": body,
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
            "id": rid,
            "skill": skill,
            "label": str(args.get("label") or f"Auto-route -> /{skill}").strip(),
            "enabled": bool(args.get("enabled", True)),
            "max_prompt_chars": int(args.get("max_prompt_chars", 360) or 0),
            "patterns": clean_patterns,
            "examples": examples,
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
        analytics_mod.save_auto_routes(cfg)
        return {"ok": True, "deleted": rid, "autoRoutes": cfg}
    if action == "reset":
        cfg = analytics_mod.reset_auto_routes()
        return {"ok": True, "autoRoutes": cfg}
    raise ValueError(f"Unsupported action: {action}")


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
    --green-soft: rgba(16,185,129,0.16);
    --amber: #f59e0b;
    --amber-soft: rgba(245,158,11,0.16);
    --rose: #f43f5e;
    --rose-soft: rgba(244,63,94,0.14);
    --cyan: #06b6d4;
    --font: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif);
  }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 14px 16px; background: var(--bg); color: var(--fg); font-family: var(--font); font-size: 13px; line-height: 1.45; }

  /* Compact single-row top bar with integrated search */
  .top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; padding-bottom: 10px; border-bottom: 1px solid var(--border); margin-bottom: 10px; }
  .brand-wrap { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .brand { font-size: 15px; font-weight: 750; letter-spacing: -0.015em; display: flex; align-items: center; gap: 7px; white-space: nowrap; }
  .search-inline { display: flex; align-items: center; gap: 6px; flex: 1 1 240px; max-width: 420px; min-width: 190px; }
  .search-box { position: relative; flex: 1; display: flex; align-items: center; }
  .search-ico { position: absolute; left: 9px; width: 13px; height: 13px; opacity: 0.55; pointer-events: none; }
  .search-input { width: 100%; background: var(--surface2); color: var(--fg); border: 1px solid var(--border); border-radius: 8px; padding: 6px 26px 6px 28px; font-size: 12px; outline: none; }
  .search-input:focus { border-color: var(--accent); }
  .search-clear { position: absolute; right: 6px; background: transparent; border: none; color: var(--muted); cursor: pointer; font-size: 13px; padding: 1px 4px; display: none; }
  .search-clear.vis { display: inline-block; }

  /* Tabs with embedded live counts (zero header redundancy) */
  .tabs { display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 11px; }
  .tab { padding: 5px 10px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); cursor: pointer; font-size: 12px; font-weight: 600; display: inline-flex; align-items: center; gap: 5px; transition: border-color 0.12s, background 0.12s; }
  .tab:hover { border-color: rgba(99,102,241,0.5); color: var(--fg); }
  .tab.active { background: var(--accent); color: #fff; border-color: var(--accent); }
  .tab-badge { font-size: 10px; padding: 1px 6px; border-radius: 999px; background: rgba(148,163,184,0.16); color: var(--fg); font-weight: 700; }
  .tab.active .tab-badge { background: rgba(255,255,255,0.22); color: #fff; }
  .tab-badge-on { background: var(--green-soft); color: #34d399; }

  /* Tidy single-row filter/sort toolbars */
  .toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 10px; padding: 7px 10px; background: var(--surface); border: 1px solid var(--border); border-radius: 9px; }
  .chips { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
  .chip { padding: 3px 9px; border-radius: 999px; border: 1px solid var(--border); background: var(--bg); color: var(--muted); cursor: pointer; font-size: 11px; font-weight: 600; }
  .chip:hover { color: var(--fg); border-color: rgba(99,102,241,0.45); }
  .chip.active { background: var(--accent-soft); color: #c7d2fe; border-color: var(--accent); }
  select.sel { background: var(--surface2); color: var(--fg); border: 1px solid var(--border); border-radius: 7px; padding: 4px 8px; font-size: 11.5px; outline: none; cursor: pointer; }
  select.sel:focus { border-color: var(--accent); }

  /* Icon badges */
  .ico-box { width: 24px; height: 24px; border-radius: 6px; flex: 0 0 24px; display: inline-flex; align-items: center; justify-content: center; overflow: hidden; background: rgba(255,255,255,0.04); border: 1px solid rgba(148,163,184,0.16); }
  .ico-box-sm { width: 20px; height: 20px; border-radius: 5px; flex: 0 0 20px; }
  .ico-img { width: 100%; height: 100%; object-fit: contain; display: block; padding: 1.5px; }
  .title-lead { display: inline-flex; align-items: center; gap: 8px; min-width: 0; }
  .title-text { overflow: hidden; text-overflow: ellipsis; }

  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(295px, 1fr)); gap: 10px; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 12px; margin-bottom: 12px; }
  .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 9px; margin-bottom: 12px; }
  .kpi { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 11px 12px; }
  .kpi-label { font-size: 11px; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.03em; }
  .kpi-val { font-size: 22px; font-weight: 800; margin: 3px 0 2px 0; letter-spacing: -0.02em; }
  .kpi-sub { font-size: 11px; color: var(--muted); }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 11px 12px; display: flex; flex-direction: column; }
  .card-title { font-weight: 700; font-size: 13px; margin-bottom: 5px; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  .section-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin: 14px 0 8px 0; }
  .section-head:first-child { margin-top: 0; }
  .section-head h3 { margin: 0; font-size: 13.5px; display: inline-flex; align-items: center; gap: 7px; }
  .cmd { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; padding: 2px 7px; border-radius: 6px; background: var(--surface2); color: #c7d2fe; border: 1px solid var(--border); }
  .pill { font-size: 10.5px; padding: 1px 7px; border-radius: 999px; background: var(--surface2); color: var(--muted); border: 1px solid var(--border); white-space: nowrap; }
  .pill-heavy { color: var(--amber); border-color: rgba(245,158,11,0.45); background: var(--amber-soft); }
  .pill-med { color: #93c5fd; border-color: rgba(59,130,246,0.38); background: rgba(59,130,246,0.12); }
  .pill-lean { color: var(--green); border-color: rgba(16,185,129,0.35); background: var(--green-soft); }
  .pill-use { color: #34d399; background: var(--green-soft); border-color: rgba(16,185,129,0.35); font-weight: 650; }
  .pill-zero { color: var(--muted); opacity: 0.72; }
  .pill-route { color: #fbbf24; background: var(--amber-soft); border-color: rgba(245,158,11,0.4); font-weight: 600; }
  .pill-prune { color: #fb7185; background: var(--rose-soft); border-color: rgba(244,63,94,0.4); font-weight: 650; }
  .muted { color: var(--muted); font-size: 12px; }
  .btn-row { display: flex; flex-wrap: wrap; gap: 5px; margin-top: auto; padding-top: 8px; }
  button.btn { background: var(--accent); color: #fff; border: none; border-radius: 6px; padding: 4px 9px; font-size: 11px; font-weight: 600; cursor: pointer; }
  button.btn:disabled { opacity: 0.55; cursor: default; }
  button.btn-council { background: linear-gradient(135deg, #d97706, #ea580c); color: #fff; border: none; border-radius: 6px; padding: 5px 10px; font-size: 11px; font-weight: 700; cursor: pointer; }
  button.btn-sec { background: var(--surface2); color: var(--fg); border: 1px solid var(--border); border-radius: 6px; padding: 4px 9px; font-size: 11px; cursor: pointer; }
  button.btn-sec:hover { border-color: rgba(99,102,241,0.5); }
  button.btn-danger { background: var(--rose-soft); color: #fb7185; border: 1px solid rgba(244,63,94,0.35); border-radius: 6px; padding: 4px 9px; font-size: 11px; font-weight: 600; cursor: pointer; }
  .starter-row { padding: 8px 0; border-top: 1px solid var(--border); }
  .starter-row:first-of-type { border-top: none; padding-top: 4px; }
  .drawer { background: var(--surface2); border: 1px solid var(--accent); border-radius: 10px; padding: 12px; margin-bottom: 11px; display: none; }
  pre { white-space: pre-wrap; word-break: break-word; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; max-height: 300px; overflow: auto; margin: 8px 0 0 0; background: var(--bg); padding: 10px; border-radius: 8px; border: 1px solid var(--border); }

  /* Collapsible MCP server cards with readable subtitle */
  details.mcp-det { width: 100%; }
  details.mcp-det > summary { list-style: none; cursor: pointer; display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
  details.mcp-det > summary::-webkit-details-marker { display: none; }
  .mcp-chev { font-size: 11px; color: var(--muted); transition: transform 0.14s; display: inline-block; margin-top: 4px; }
  details.mcp-det[open] .mcp-chev { transform: rotate(90deg); color: var(--fg); }
  .mcp-sub { color: var(--muted); font-size: 11.5px; margin-top: 3px; line-height: 1.38; }

  .bar-row { display: grid; grid-template-columns: minmax(120px, 1.3fr) 1.5fr auto; align-items: center; gap: 8px; padding: 6px 0; border-top: 1px solid var(--border); }
  .bar-row:first-of-type { border-top: none; }
  .bar-track { height: 9px; border-radius: 999px; background: var(--surface2); overflow: hidden; display: flex; }
  .bar-seg-exp { background: var(--accent); height: 100%; }
  .bar-seg-auto { background: var(--green); height: 100%; }
  .bar-seg-routed { background: var(--amber); height: 100%; }
  .bar-seg-mcp { background: var(--cyan); height: 100%; }
  .legend { display: flex; flex-wrap: wrap; gap: 10px; font-size: 11px; color: var(--muted); margin-bottom: 6px; }
  .leg-item { display: inline-flex; align-items: center; gap: 5px; }
  .leg-dot { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
  .toast { font-size: 11.5px; padding: 6px 10px; border-radius: 8px; background: var(--surface2); border: 1px solid var(--accent); margin-bottom: 10px; display: none; }
  .form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 8px; margin-top: 8px; }
  .field { width: 100%; background: var(--bg); color: var(--fg); border: 1px solid var(--border); border-radius: 7px; padding: 7px 9px; font-size: 12px; outline: none; font-family: var(--font); }
  .field:focus { border-color: var(--accent); }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  .toggle-pill { cursor: pointer; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700; border: 1px solid var(--border); }
  .toggle-on { background: var(--green-soft); color: #34d399; border-color: rgba(16,185,129,0.45); }
  .toggle-off { background: var(--surface2); color: var(--muted); }
</style>
</head>
<body>
  <div class="top">
    <div class="brand-wrap">
      <div class="brand" id="brandHeader">Command Deck</div>
    </div>
    <div class="search-inline">
      <div class="search-box">
        <svg class="search-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="11" cy="11" r="7"/><line x1="16.5" y1="16.5" x2="21" y2="21"/></svg>
        <input id="q" class="search-input" placeholder="Search skills, MCP tools, plugins, goals..." oninput="onSearch()" />
        <button id="qClear" class="search-clear" title="Clear search" onclick="clearSearch()">×</button>
      </div>
      <button class="btn-sec" title="Rescan installed capabilities & transcripts" onclick="reloadAtlas()">Rescan</button>
    </div>
  </div>

  <div id="toastBar" class="toast"></div>

  <div id="inspectDrawer" class="drawer">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
      <strong id="drawerTitle">Details</strong>
      <div style="display:flex;gap:6px;">
        <button id="drawerCopyBtn" class="btn-sec" style="display:none;" onclick="copyText(document.getElementById('drawerBody').textContent, this)">Copy</button>
        <button class="btn-sec" onclick="document.getElementById('inspectDrawer').style.display='none'">Close</button>
      </div>
    </div>
    <pre id="drawerBody"></pre>
  </div>

  <div class="tabs" id="tabBar">
    <button class="tab active" data-tab="starter" onclick="setTab('starter', this)">Start Here</button>
    <button class="tab" data-tab="analytics" onclick="setTab('analytics', this)">Analytics <span class="tab-badge" id="anaBadge">0</span></button>
    <button class="tab" data-tab="skills" onclick="setTab('skills', this)">Slash Skills <span class="tab-badge" id="skBadge">0</span></button>
    <button class="tab" data-tab="mcp" onclick="setTab('mcp', this)">MCP Tools <span class="tab-badge" id="mcpBadge">0</span></button>
    <button class="tab" data-tab="plugins" onclick="setTab('plugins', this)">Plugins & Budget <span class="tab-badge" id="plBadge">0</span></button>
    <button class="tab" data-tab="autoroute" onclick="setTab('autoroute', this)">Auto-Routing <span class="tab-badge tab-badge-on" id="arBadge">ON</span></button>
    <button class="tab" data-tab="agents" onclick="setTab('agents', this)">Agents, Modes & Rules <span class="tab-badge" id="agBadge">0</span></button>
  </div>

  <div id="content"></div>

<script>
let rpcId = 1;
const pending = new Map();
let ATLAS = null;
let canSendMessage = false;
let currentTab = "starter";
let anaSubtab = "usage";
let anaDays = 0;
let anaHost = "all";
let skillCat = "All";
let skillSort = "most_used";
let skillUsageFilter = "all";
let mcpCat = "All";
let mcpSort = "most_used";
let pluginCat = "All";
let pluginWeight = "All";
let pluginSort = "most_used";
let syncBusy = false;
let dictBusy = false;
let showAddVocabForm = false;
let testRouteResult = null;
let testRouteQuery = "wrap this up";
let showAddRouteForm = false;

const STOPWORDS = new Set(["a", "an", "the", "to", "for", "of", "in", "on", "my", "me", "and", "or", "with", "make", "create", "do", "run", "get", "show", "find", "use", "how"]);

function rpcSend(method, params) {
  const id = rpcId++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    window.parent.postMessage({ jsonrpc: "2.0", id, method, params }, "*");
    setTimeout(() => { if (pending.has(id)) { pending.delete(id); reject(new Error("timeout")); } }, 45000);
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
function fmtNum(n) {
  const x = Number(n || 0);
  if (x >= 10000) return (x / 1000).toFixed(1) + "k";
  return x.toLocaleString();
}
function relTime(iso) {
  if (!iso) return "never";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso.slice(0, 10);
  const sec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (sec < 60) return "just now";
  if (sec < 3600) return Math.floor(sec / 60) + "m ago";
  if (sec < 86400) return Math.floor(sec / 3600) + "h ago";
  const days = Math.floor(sec / 86400);
  if (days < 30) return days + "d ago";
  return iso.slice(0, 10);
}
function showToast(msg, ms = 4200) {
  const el = document.getElementById("toastBar");
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => { el.style.display = "none"; }, ms);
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
  try {
    await rpcSend("ui/message", params);
    showToast("Sent action to chat.", 2200);
  } catch (e) {
    copyText(txt);
    showToast("Opened from sidebar (no active chat) — prompt copied to clipboard!", 3800);
  }
}

async function openFileInPane(fileUri, fallbackKind, fallbackTarget) {
  if (fileUri) {
    try {
      const res = await rpcSend("com.google.antigravity/toggle-aux-pane", { tabType: "fileView", uri: fileUri });
      if (res && !res.isError) {
        showToast("Opened file in side pane.", 2200);
        return;
      }
    } catch (_) {}
  }
  if (fallbackKind && fallbackTarget) {
    await inspectItem(fallbackKind, fallbackTarget);
  }
}

async function inspectItem(kind, target) {
  const dr = document.getElementById("inspectDrawer");
  document.getElementById("drawerTitle").textContent = `Inspecting ${kind}: ${target}`;
  document.getElementById("drawerBody").textContent = "Loading...";
  document.getElementById("drawerCopyBtn").style.display = "none";
  dr.style.display = "block";
  dr.scrollIntoView({ behavior: "smooth", block: "nearest" });
  try {
    const res = await rpcSend("tools/call", { name: "atlas_inspect", arguments: { kind, target } });
    const txt = (res && res.content && res.content[0] && res.content[0].text) || "";
    try {
      const parsed = JSON.parse(txt);
      const body = parsed.content || JSON.stringify(parsed, null, 2);
      document.getElementById("drawerBody").textContent = body;
      document.getElementById("drawerCopyBtn").style.display = "inline-block";
    } catch (_) {
      document.getElementById("drawerBody").textContent = txt;
    }
  } catch (e) {
    document.getElementById("drawerBody").textContent = String(e);
  }
}

function iconHtml(iconKey, fallbackKind = "kind:plugin", small = false) {
  const reg = (ATLAS && ATLAS.icons) || {};
  const entry = reg[iconKey] || reg[fallbackKind] || reg["kind:plugin"];
  if (!entry || !entry.src) return "";
  const cls = small ? "ico-box ico-box-sm" : "ico-box";
  const fb = entry.fallback && entry.fallback !== entry.src ? ` data-fb="${esc(entry.fallback)}"` : "";
  return `<span class="${cls}"><img class="ico-img" src="${esc(entry.src)}" alt=""${fb} loading="lazy" /></span>`;
}

document.addEventListener("error", (ev) => {
  const img = ev.target;
  if (img && img.tagName === "IMG" && img.dataset && img.dataset.fb && img.src !== img.dataset.fb) {
    img.src = img.dataset.fb;
  }
}, true);

document.addEventListener("click", (ev) => {
  const copyBtn = ev.target.closest("[data-copy]");
  if (copyBtn) { copyText(copyBtn.getAttribute("data-copy") || "", copyBtn); return; }
  const promptBtn = ev.target.closest("[data-prompt]");
  if (promptBtn) { sendPrompt(promptBtn.getAttribute("data-prompt") || "", false); return; }
  const inspectBtn = ev.target.closest("[data-inspect-kind]");
  if (inspectBtn) { inspectItem(inspectBtn.getAttribute("data-inspect-kind") || "", inspectBtn.getAttribute("data-inspect-target") || ""); return; }
  const openBtn = ev.target.closest("[data-open-uri]");
  if (openBtn) {
    openFileInPane(openBtn.getAttribute("data-open-uri"), openBtn.getAttribute("data-fb-kind"), openBtn.getAttribute("data-fb-target"));
    return;
  }
  const daysBtn = ev.target.closest("[data-days]");
  if (daysBtn) { refreshAnalytics(Number(daysBtn.getAttribute("data-days")), anaHost, false); return; }
  const hostBtn = ev.target.closest("[data-host]");
  if (hostBtn) { refreshAnalytics(anaDays, hostBtn.getAttribute("data-host") || "all", false); return; }
  const ufBtn = ev.target.closest("[data-ufilter]");
  if (ufBtn) { skillUsageFilter = ufBtn.getAttribute("data-ufilter") || "all"; render(); return; }
  const wtBtn = ev.target.closest("[data-wfilter]");
  if (wtBtn) { pluginWeight = wtBtn.getAttribute("data-wfilter") || "All"; render(); return; }
  const toggleBtn = ev.target.closest("[data-toggle-rule]");
  if (toggleBtn) { toggleAutoRule(toggleBtn.getAttribute("data-toggle-rule"), toggleBtn.getAttribute("data-next") === "1"); return; }
  const delBtn = ev.target.closest("[data-del-rule]");
  if (delBtn) { deleteAutoRule(delBtn.getAttribute("data-del-rule")); return; }
  const subBtn = ev.target.closest("[data-ana-sub]");
  if (subBtn) { anaSubtab = subBtn.getAttribute("data-ana-sub") || "usage"; render(); return; }
  const addVocBtn = ev.target.closest("[data-add-vocab]");
  if (addVocBtn) {
    quickAddHexVocab(addVocBtn.getAttribute("data-add-vocab"), addVocBtn.getAttribute("data-sounds-like") || "", addVocBtn);
    return;
  }
  const addReplBtn = ev.target.closest("[data-add-repl]");
  if (addReplBtn) {
    quickAddHexRepl(addReplBtn.getAttribute("data-add-repl"), addReplBtn.getAttribute("data-repl-out") || "", addReplBtn);
    return;
  }
});

function updateTopBadges() {
  if (!ATLAS) return;
  const st = ATLAS.stats || {};
  const sum = (ATLAS.analytics && ATLAS.analytics.summary) || {};
  const ar = ATLAS.autoRoutes || {};
  const arOn = ar.enabled !== false;

  const bh = document.getElementById("brandHeader");
  if (bh) {
    bh.innerHTML = `${iconHtml("command-deck", "kind:plugin", false)} <span>Command Deck</span>`;
  }
  const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
  setTxt("anaBadge", fmtNum((sum.totalSkillUses || 0) + (sum.totalModeUses || 0)));
  setTxt("skBadge", fmtNum(st.skillCount || 0));
  setTxt("mcpBadge", `${st.mcpServerCount || 0} · ${fmtNum(st.mcpToolCount || 0)}`);
  setTxt("plBadge", fmtNum(st.pluginCount || 0));
  setTxt("agBadge", `${st.coreModeCount || 0} · ${st.agentCount || 0} · ${st.ruleCount || 0}`);
  const arb = document.getElementById("arBadge");
  if (arb) {
    arb.textContent = arOn ? `${(ar.rules || []).filter(r => r.enabled).length} ON` : "OFF";
    arb.className = `tab-badge ${arOn ? "tab-badge-on" : ""}`;
  }
}

function hydrate(data) {
  ATLAS = data;
  if (data.analytics && data.analytics.filter) {
    anaDays = Number(data.analytics.filter.days || 0);
    anaHost = data.analytics.filter.host || "all";
  }
  updateTopBadges();
  if (typeof data.initialFilterQuery === "string" && data.initialFilterQuery.trim()) {
    const qEl = document.getElementById("q");
    if (qEl) qEl.value = data.initialFilterQuery.trim();
  }
  if (typeof data.initialTab === "string" && data.initialTab.trim()) {
    let t = data.initialTab.trim();
    if (t === "dictation") {
      t = "analytics";
      anaSubtab = "dictation";
    }
    const btn = document.querySelector(`.tab[data-tab="${t}"]`);
    if (btn) {
      currentTab = t;
      document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
    }
  }
  if (typeof data.initialSubtab === "string" && data.initialSubtab.trim()) {
    anaSubtab = data.initialSubtab.trim();
  }
  render();
}

function setTab(t, btn) {
  currentTab = t;
  document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
  render();
}
function clearSearch() {
  document.getElementById("q").value = "";
  document.getElementById("qClear").classList.remove("vis");
  render();
}
function onSearch() {
  const val = document.getElementById("q").value;
  document.getElementById("qClear").classList.toggle("vis", val.length > 0);
  render();
}

async function refreshAnalytics(days, host, syncPeers) {
  if (syncPeers && syncBusy) return;
  if (syncPeers) {
    syncBusy = true;
    showToast("Syncing command & skill analytics across Tailscale Peer Mesh...", 15000);
    render();
  }
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_analytics",
      arguments: { days: Number(days || 0), host: host || "all", sync_peers: !!syncPeers, top_n: 30 }
    });
    if (res && res.structuredContent) {
      const sc = res.structuredContent;
      if (sc.atlas) ATLAS = sc.atlas;
      else if (sc.analytics && ATLAS) ATLAS.analytics = sc.analytics;
      anaDays = Number(days || 0);
      anaHost = host || "all";
      updateTopBadges();
      if (syncPeers && sc.peerSyncResult) {
        const pr = sc.peerSyncResult.peers || [];
        const okCount = pr.filter(p => p.ok).length;
        const imported = pr.reduce((a, p) => a + (p.newImported || 0), 0);
        showToast(pr.length ? `Peer sync done: ${okCount}/${pr.length} peer(s) reached, +${imported} new events merged.` : "No remote desktop peers configured.");
      }
    }
  } catch (e) {
    showToast("Analytics refresh failed: " + String(e));
  } finally {
    syncBusy = false;
    render();
  }
}

async function toggleGlobalAutoRoute(nextVal) {
  try {
    await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "set_global", enabled: !!nextVal } });
    await reloadAtlas();
    showToast(`Auto-Router ${nextVal ? "enabled" : "paused"}.`);
  } catch (e) { showToast("Error: " + String(e)); }
}
async function toggleAutoRule(ruleId, nextVal) {
  try {
    await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "toggle", rule_id: ruleId, enabled: !!nextVal } });
    await reloadAtlas();
  } catch (e) { showToast("Error: " + String(e)); }
}
async function deleteAutoRule(ruleId) {
  try {
    await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "delete", rule_id: ruleId } });
    await reloadAtlas();
    showToast(`Deleted rule "${ruleId}".`);
  } catch (e) { showToast("Error: " + String(e)); }
}
async function resetAutoRules() {
  try {
    await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "reset" } });
    await reloadAtlas();
    showToast("Restored default Auto-Routing rules.");
  } catch (e) { showToast("Error: " + String(e)); }
}
async function runRouteTester() {
  const inp = document.getElementById("routeTestInput");
  testRouteQuery = inp ? inp.value : testRouteQuery;
  try {
    const res = await rpcSend("tools/call", { name: "atlas_autoroute_manage", arguments: { action: "test", prompt: testRouteQuery } });
    if (res && res.structuredContent) { testRouteResult = res.structuredContent; render(); }
  } catch (e) { showToast("Test failed: " + String(e)); }
}
async function submitNewRoute(ev) {
  ev.preventDefault();
  const skill = (document.getElementById("nrSkill").value || "").trim().replace(/^\//, "");
  const label = (document.getElementById("nrLabel").value || "").trim();
  const rawPats = (document.getElementById("nrPatterns").value || "").trim();
  const examples = (document.getElementById("nrExamples").value || "").trim();
  const maxChars = Number(document.getElementById("nrMaxChars").value || 360);
  if (!skill || !rawPats) { showToast("Skill name and at least one phrase/regex pattern are required."); return; }
  const patterns = rawPats.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_autoroute_manage",
      arguments: { action: "upsert", skill, label: label || `Auto-route -> /${skill}`, patterns, examples, max_prompt_chars: maxChars }
    });
    if (res && res.isError) {
      showToast((res.content && res.content[0] && res.content[0].text) || "Error saving rule");
      return;
    }
    showAddRouteForm = false;
    await reloadAtlas();
    showToast(`Saved auto-routing rule for /${skill}.`);
  } catch (e) { showToast("Failed to save rule: " + String(e)); }
}

async function runDictationAudit(syncPeers) {
  if (dictBusy) return;
  dictBusy = true;
  showToast(syncPeers ? "Running cross-peer Hex Dictation & Prompt Audit..." : "Running local Hex Dictation & Prompt Audit...", 20000);
  render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "run", sync_peers: !!syncPeers, days: 14 }
    });
    if (res && res.structuredContent && res.structuredContent.audit) {
      ATLAS.dictationAudit = res.structuredContent.audit;
      const s = ATLAS.dictationAudit.summary || {};
      showToast(`Audit complete: Health ${s.healthScore || 0}/100 · Parity ${s.parityPct || 100}% · ${s.newVocabCount || 0} vocab candidates.`);
    }
  } catch (e) {
    showToast("Dictation audit failed: " + String(e));
  } finally {
    dictBusy = false;
    render();
  }
}

async function syncHexParityNow() {
  if (dictBusy) return;
  dictBusy = true;
  showToast("Syncing Hex vocabulary, settings, modes & hex.config.ts across Peer Mesh...", 25000);
  render();
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "sync_parity" }
    });
    if (res && res.structuredContent && res.structuredContent.audit) {
      ATLAS.dictationAudit = res.structuredContent.audit;
      const peers = res.structuredContent.peers || [];
      const okN = peers.filter(p => p.ok).length;
      showToast(`Hex parity synced to ${okN}/${peers.length} peer(s). Parity: ${(ATLAS.dictationAudit.summary || {}).parityPct || 100}%.`);
    }
  } catch (e) {
    showToast("Parity sync failed: " + String(e));
  } finally {
    dictBusy = false;
    render();
  }
}

async function quickAddHexVocab(term, soundsLike, btn) {
  if (!term) return;
  if (btn) { btn.disabled = true; btn.textContent = "Adding..."; }
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "add_vocab", term, sounds_like: soundsLike || "", sync_peers: true }
    });
    if (res && res.structuredContent && res.structuredContent.audit) {
      ATLAS.dictationAudit = res.structuredContent.audit;
      showToast(`Added "${term}" to Hex vocabulary across mesh.`);
      render();
    }
  } catch (e) {
    if (btn) { btn.disabled = false; btn.textContent = "+ Add Vocab"; }
    showToast("Failed adding vocab: " + String(e));
  }
}

async function quickAddHexRepl(matchedPhrase, output, btn) {
  if (!matchedPhrase || !output) return;
  if (btn) { btn.disabled = true; btn.textContent = "Adding..."; }
  try {
    const res = await rpcSend("tools/call", {
      name: "atlas_dictation_audit",
      arguments: { action: "add_replacement", matched_phrase: matchedPhrase, output, sync_peers: true }
    });
    if (res && res.structuredContent && res.structuredContent.audit) {
      ATLAS.dictationAudit = res.structuredContent.audit;
      showToast(`Added replacement "${matchedPhrase}" -> "${output}" across mesh.`);
      render();
    }
  } catch (e) {
    if (btn) { btn.disabled = false; btn.textContent = "+ Add Replacement"; }
    showToast("Failed adding replacement: " + String(e));
  }
}

async function submitCustomVocab(ev) {
  ev.preventDefault();
  const term = (document.getElementById("nvTerm").value || "").trim();
  const sounds = (document.getElementById("nvSounds").value || "").trim();
  if (!term) { showToast("Enter a canonical term."); return; }
  await quickAddHexVocab(term, sounds, null);
  showAddVocabForm = false;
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
    if (gScore > 0) { matchedGroups++; sc += gScore; }
  }
  if (parsed.groups.length > 1 && matchedGroups === parsed.groups.length) sc += 12;
  return sc;
}

function categoryOptions(items, currentVal) {
  const counts = new Map();
  for (const it of items) {
    const c = it.category || "Other";
    counts.set(c, (counts.get(c) || 0) + 1);
  }
  const cats = Array.from(counts.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  return `<option value="All" ${currentVal === "All" ? "selected" : ""}>All Categories (${items.length})</option>` +
    cats.map(([c, n]) => `<option value="${esc(c)}" ${currentVal === c ? "selected" : ""}>${esc(c)} (${n})</option>`).join("");
}

function usagePill(u) {
  const tot = (u && u.total) || 0;
  if (!tot) return `<span class="pill pill-zero">0 uses</span>`;
  const parts = [];
  if (u.explicit) parts.push(`${u.explicit} /cmd`);
  if (u.auto) parts.push(`${u.auto} auto`);
  if (u.autoRouted) parts.push(`${u.autoRouted} routed`);
  const detail = parts.length ? ` (${parts.join(" · ")})` : "";
  return `<span class="pill pill-use" title="Last used: ${esc(u.lastUsedAt || 'unknown')}">${fmtNum(tot)}×${esc(detail)}</span>`;
}

function weightPill(w) {
  const cls = w === "Heavy" ? "pill-heavy" : (w === "Medium" ? "pill-med" : "pill-lean");
  return `<span class="pill ${cls}">${esc(w)}</span>`;
}

function actionButtons(promptText, cmdText, inspectKind, inspectTarget) {
  const b = [];
  if (cmdText) b.push(`<button class="btn-sec" data-copy="${esc(cmdText)}">Copy ${esc(cmdText)}</button>`);
  if (promptText) b.push(`<button class="btn-sec" data-copy="${esc(promptText)}">Copy Prompt</button>`);
  if (canSendMessage && promptText) b.push(`<button class="btn" data-prompt="${esc(promptText)}">Run in Chat</button>`);
  if (inspectKind && inspectTarget) b.push(`<button class="btn-sec" data-inspect-kind="${esc(inspectKind)}" data-inspect-target="${esc(inspectTarget)}">Inspect</button>`);
  return `<div class="btn-row">${b.join("")}</div>`;
}

function renderTimelineSvg(days) {
  if (!days || !days.length) return `<div class="muted">No activity in the last 14 days.</div>`;
  const w = 640, h = 115, padL = 8, padR = 8, padT = 10, padB = 22;
  const maxVal = Math.max(1, ...days.map(d => d.total || 0));
  const bw = (w - padL - padR) / days.length;
  const plotH = h - padT - padB;
  const bars = days.map((d, i) => {
    const x = padL + i * bw + 3;
    const barW = Math.max(8, bw - 6);
    const skillH = ((d.skills + d.modes) / maxVal) * plotH;
    const mcpH = (d.mcp / maxVal) * plotH;
    const agH = (d.agents / maxVal) * plotH;
    const yMcp = padT + plotH - mcpH;
    const ySk = yMcp - skillH;
    const yAg = ySk - agH;
    const lbl = (d.date || "").slice(5);
    const tip = `${d.date}: ${d.skills} skills, ${d.modes} modes, ${d.mcp} MCP, ${d.agents} agents`;
    return `
      <g>
        <title>${esc(tip)}</title>
        <rect x="${x.toFixed(1)}" y="${padT}" width="${barW.toFixed(1)}" height="${plotH}" rx="3" fill="rgba(148,163,184,0.06)"/>
        ${mcpH > 0 ? `<rect x="${x.toFixed(1)}" y="${yMcp.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(1.5, mcpH).toFixed(1)}" rx="2" fill="#06b6d4" opacity="0.78"/>` : ""}
        ${skillH > 0 ? `<rect x="${x.toFixed(1)}" y="${ySk.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(1.5, skillH).toFixed(1)}" rx="2" fill="#10b981"/>` : ""}
        ${agH > 0 ? `<rect x="${x.toFixed(1)}" y="${yAg.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(1.5, agH).toFixed(1)}" rx="2" fill="#6366f1"/>` : ""}
        ${(i % 2 === 0 || i === days.length - 1) ? `<text x="${(x + barW/2).toFixed(1)}" y="${h - 5}" text-anchor="middle" fill="#94a3b8" font-size="9.5">${esc(lbl)}</text>` : ""}
      </g>`;
  }).join("");
  return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block;">${bars}</svg>`;
}

function renderAnalyticsSubnav() {
  const da = ATLAS.dictationAudit || {};
  const ds = da.summary || {};
  const nCand = Number(ds.newVocabCount || 0) + Number(ds.newReplCount || 0);
  const aligned = ds.parityAligned !== false;
  return `
    <div class="toolbar" style="margin-bottom:10px;background:var(--surface2);">
      <div class="chips">
        <button class="chip ${anaSubtab === 'usage' ? 'active' : ''}" data-ana-sub="usage">Usage Analytics</button>
        <button class="chip ${anaSubtab === 'dictation' ? 'active' : ''}" data-ana-sub="dictation">
          Dictation &amp; Prompt Audit
          <span class="pill ${aligned && (ds.healthScore || 0) >= 85 ? 'pill-lean' : 'pill-heavy'}" style="margin-left:4px;">${ds.healthScore || 0}/100${nCand ? ` · ${nCand} new` : ""}</span>
        </button>
      </div>
      <div class="muted" style="font-size:11px;">
        ${anaSubtab === "dictation"
          ? `Weekly routine: Sundays 9:00 AM · Last audit ${relTime(da.generatedAt)}`
          : `Subcategory: Command, Skill &amp; Prompt Telemetry`}
      </div>
    </div>
  `;
}

function renderDictationAuditSubtab(root) {
  const da = ATLAS.dictationAudit || {};
  const s = da.summary || {};
  const parity = da.parity || { hosts: [], diffs: [], parityPct: 100, aligned: true };
  const checks = da.hygieneChecks || [];
  const vocabSugg = da.vocabSuggestions || [];
  const replSugg = da.replacementSuggestions || [];
  const skills = da.skillOpportunities || [];
  const tips = da.coachingTips || [];
  const runOns = da.runOnExamples || [];
  const hist = da.weeklyHistory || [];
  const deepAuditPrompt = "Run a deep Hex Dictation & Prompt Audit across win-host and mac-host using atlas_dictation_audit(action='run', sync_peers=True), review any newly misheard terms or skill triggers, and apply approved upgrades.";

  root.innerHTML = `
    ${renderAnalyticsSubnav()}

    <div class="toolbar">
      <div class="chips">
        <button class="btn" onclick="runDictationAudit(true)" ${dictBusy ? "disabled" : ""}>${dictBusy ? "Auditing Mesh..." : "Run Cross-Peer Audit"}</button>
        <button class="btn-sec" onclick="syncHexParityNow()" ${dictBusy ? "disabled" : ""}>Sync Hex Parity Across Mesh</button>
        <button class="btn-sec" onclick="showAddVocabForm = !showAddVocabForm; render();">${showAddVocabForm ? "Cancel" : "+ Add Vocab Term"}</button>
        ${canSendMessage ? `<button class="btn-sec" data-prompt="${esc(deepAuditPrompt)}">Deep Audit in Chat</button>` : ""}
      </div>
      <div class="muted" style="font-size:11px;">
        Host: <strong>${esc(da.localHost || "")}</strong> · Window: ${da.days || 14}d
      </div>
    </div>

    ${showAddVocabForm ? `
      <form class="card" style="margin-bottom:12px;border-color:var(--accent);" onsubmit="submitCustomVocab(event)">
        <div class="card-title"><span>Add Shared Hex Vocabulary Term (Pushes to Both Hosts)</span></div>
        <div class="form-grid">
          <div>
            <div class="muted" style="font-size:11px;margin-bottom:3px;">Canonical Term</div>
            <input id="nvTerm" class="field mono" placeholder="e.g. Antigravity, PhysProof, mac-host" required />
          </div>
          <div>
            <div class="muted" style="font-size:11px;margin-bottom:3px;">Sounds-Like Mishearings (comma-separated, optional)</div>
            <input id="nvSounds" class="field" placeholder="e.g. anti-gravity, anti gravity, any gravity" />
          </div>
        </div>
        <div class="btn-row">
          <button class="btn" type="submit">Add to Hex (Both Hosts)</button>
          <button class="btn-sec" type="button" onclick="showAddVocabForm=false;render();">Cancel</button>
        </div>
      </form>
    ` : ""}

    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-label">Dictation Health</div>
        <div class="kpi-val" style="color:${(s.healthScore || 0) >= 85 ? '#34d399' : '#fbbf24'};">${s.healthScore || 0}<span style="font-size:13px;color:var(--muted);">/100</span></div>
        <div class="kpi-sub">${checks.filter(c => c.ok).length}/${checks.length} hygiene gates passing</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Cross-Host Parity</div>
        <div class="kpi-val" style="color:${parity.aligned ? '#34d399' : '#fb7185'};">${parity.parityPct ?? 100}%</div>
        <div class="kpi-sub">${parity.peersChecked ? (parity.aligned ? "win-host ↔ mac-host 1:1" : `${(parity.diffs || []).length} drift item(s)`) : "Click Cross-Peer Audit"}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Dictation Speed</div>
        <div class="kpi-val" style="color:#22d3ee;">${s.p50Ms || 0}<span style="font-size:13px;color:var(--muted);">ms</span></div>
        <div class="kpi-sub">p90 ${s.p90Ms || 0}ms · ${fmtNum(s.dictationsScanned || 0)} dictations (${s.aiAgentSharePct || 0}% AI)</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Deterministic Stack</div>
        <div class="kpi-val" style="color:#a5b4fc;">${s.vocabCount || 0}</div>
        <div class="kpi-sub">vocab · ${s.replacementsCount || 0} repl · ${s.modesCount || 0} modes · ${s.transformsCount || 0} ts</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Skill Activations</div>
        <div class="kpi-val" style="color:#34d399;">${s.skillsWiredCount || 0}<span style="font-size:13px;color:var(--muted);">/${s.skillsTotalCatalog || 0}</span></div>
        <div class="kpi-sub">Run-ons: ${s.runOnCount || 0} · Stutters: ${s.stutterCount || 0} · Missing ?: ${s.missingQCount || 0}</div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title">
          <span>Cross-Machine Hex Parity Matrix</span>
          <span class="pill ${parity.aligned ? 'pill-lean' : 'pill-prune'}">${parity.aligned ? "Aligned" : `${(parity.diffs || []).length} drift`}</span>
        </div>
        ${(parity.hosts || []).map(h => `
          <div style="padding:7px 0;border-top:1px solid var(--border);">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
              <strong>${esc(h.host)}</strong>
              <span style="display:flex;gap:4px;flex-wrap:wrap;">
                <span class="cmd">hex ${esc(h.version || '?')}</span>
                <span class="pill">${esc(h.channel || '?')}</span>
                <span class="pill pill-lean">${esc(h.model || '?')}</span>
              </span>
            </div>
            <div class="muted" style="font-size:11.5px;margin-top:3px;">
              Sound: <strong>${esc(h.sound)}</strong> · Boost: <strong>${esc(h.vocabBoost)}</strong> · Vocab: <strong>${h.vocabCount}</strong> · Repl: <strong>${h.replacementsCount}</strong> · Modes: <strong>${h.modesCount}</strong> · TS: <code>${esc(h.transformsHash || 'none')}</code> (${h.transformsCount})
            </div>
          </div>
        `).join("") || `<div class="muted">No Hex host telemetry collected yet.</div>`}
        ${(parity.diffs || []).length ? `
          <div style="margin-top:8px;padding-top:8px;border-top:1px solid rgba(244,63,94,0.35);">
            <div style="font-weight:700;color:#fb7185;margin-bottom:4px;">Detected Drift:</div>
            ${parity.diffs.map(d => `
              <div style="font-size:11.5px;margin-bottom:4px;">
                <span class="pill pill-prune">${esc(d.label)}</span>
                local=<code>${esc(d.local)}</code> vs ${esc(d.peer)}=<code>${esc(d.remote)}</code>
                ${d.detail ? `<div class="muted" style="font-size:11px;">${esc(d.detail)}</div>` : ""}
              </div>
            `).join("")}
          </div>
        ` : ""}
      </div>

      <div class="card">
        <div class="card-title"><span>Hex Hygiene Gates &amp; Coaching</span></div>
        ${checks.map(c => `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:5px 0;border-top:1px solid var(--border);">
            <span style="font-size:12px;">${c.ok ? "✅" : "⚠️"} ${esc(c.label)}</span>
            <span class="pill ${c.ok ? 'pill-lean' : 'pill-prune'}">${esc(c.value)}</span>
          </div>
        `).join("")}
        ${tips.length ? `
          <div style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border);">
            <div style="font-weight:700;margin-bottom:4px;font-size:12px;">Prompt Cogency Insights</div>
            ${tips.map(tp => `
              <div style="margin-bottom:6px;font-size:11.5px;">
                <strong>${esc(tp.title)}</strong>
                <div class="muted" style="font-size:11px;">${esc(tp.detail)}</div>
              </div>
            `).join("")}
          </div>
        ` : ""}
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title">
          <span>New Vocabulary Candidates (${vocabSugg.length})</span>
          <span class="muted" style="font-size:11px;">1-click push to both hosts</span>
        </div>
        ${vocabSugg.slice(0, 12).map(v => `
          <div style="padding:7px 0;border-top:1px solid var(--border);">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
              <div>
                <span class="cmd">${esc(v.term)}</span>
                ${v.soundsLike ? `<span class="muted" style="font-size:11px;"> ← ${esc(v.soundsLike)}</span>` : ""}
                <span class="pill">${v.hits}×</span>
                <span class="pill">${esc(v.source)}</span>
              </div>
              <button class="btn" data-add-vocab="${esc(v.term)}" data-sounds-like="${esc(v.soundsLike || '')}">+ Add Vocab</button>
            </div>
            ${v.sample ? `<div class="muted" style="font-size:11px;margin-top:3px;">"${esc(v.sample)}"</div>` : ""}
          </div>
        `).join("") || `<div class="muted">No uncaptured high-frequency domain vocabulary terms found in the current window.</div>`}
      </div>

      <div class="card">
        <div class="card-title">
          <span>Replacement Candidates (${replSugg.length}) &amp; Spoken Skill Activations</span>
        </div>
        ${replSugg.map(r => `
          <div style="padding:6px 0;border-top:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <div>
              <span class="cmd">${esc(r.matchedPhrase)}</span> → <span class="cmd">${esc(r.output)}</span>
              <span class="pill">${r.hits}×</span>
            </div>
            <button class="btn" data-add-repl="${esc(r.matchedPhrase)}" data-repl-out="${esc(r.output)}">+ Add</button>
          </div>
        `).join("") || `<div class="muted" style="margin-bottom:8px;">All known compound &amp; phonetic replacements are already active.</div>`}

        <div style="font-weight:700;font-size:12px;margin:10px 0 4px 0;">Spoken Skill Activation Coverage</div>
        <div style="display:flex;flex-wrap:wrap;gap:5px;">
          ${skills.map(sk => `
            <span class="pill ${sk.hexWired ? 'pill-use' : 'pill-zero'}" title="${esc(sk.description)} (${sk.spokenHits} spoken hits)">
              ${esc(sk.slash)} ${sk.hexWired ? "✓Hex" : ""}${sk.autoRouted ? " ✓Route" : ""}${sk.spokenHits ? ` · ${sk.spokenHits}×` : ""}
            </span>
          `).join("")}
        </div>
      </div>
    </div>

    ${runOns.length ? `
      <div class="card" style="margin-bottom:12px;">
        <div class="card-title"><span>Longest Unpunctuated Run-On Prompts (Top ${runOns.length})</span><span class="muted" style="font-size:11px;">Tip: say "new line" or open with "Make a plan..." / "Grill me..."</span></div>
        ${runOns.map(r => `
          <div style="padding:5px 0;border-top:1px solid var(--border);font-size:11.5px;">
            <span class="pill pill-heavy">${r.words}w</span> <span class="muted">"${esc(r.snippet)}"</span>
          </div>
        `).join("")}
      </div>
    ` : ""}

    ${hist.length > 1 ? `
      <div class="card">
        <div class="card-title"><span>Weekly Audit History (${hist.length} snapshots)</span></div>
        <div class="chips">
          ${hist.slice(-6).reverse().map(pt => `
            <span class="pill">${esc((pt.ts || "").slice(0, 10))} · Health ${pt.healthScore}/100 · Parity ${pt.parityPct}% · ${pt.vocabCount} vocab · ${pt.p50Ms}ms</span>
          `).join("")}
        </div>
      </div>
    ` : ""}
  `;
}

function renderAnalyticsTab(root) {
  if (anaSubtab === "dictation") {
    renderDictationAuditSubtab(root);
    return;
  }
  const ana = ATLAS.analytics || {};
  const sum = ana.summary || {};
  const hosts = ana.hosts || [];
  const topSkills = ana.topSkills || [];
  const topModes = ana.topModes || [];
  const topMcp = ana.topMcpTools || [];
  const topAgents = ana.topAgents || [];
  const prune = ana.pruneCandidates || [];
  const peerSync = ana.peerSync || [];
  const skillIconMap = new Map((ATLAS.skills || []).map(s => [s.name, s.iconKey]));

  const maxSk = Math.max(1, ...topSkills.map(x => x.total || 0));
  const maxMcp = Math.max(1, ...topMcp.map(x => x.total || 0));
  const covPct = sum.totalInstalledSkills ? Math.round(((sum.usedInstalledSkills || 0) / sum.totalInstalledSkills) * 100) : 0;

  root.innerHTML = `
    ${renderAnalyticsSubnav()}
    <div class="toolbar">
      <div class="chips">
        <button class="chip ${anaDays === 0 ? 'active' : ''}" data-days="0">All Time</button>
        <button class="chip ${anaDays === 30 ? 'active' : ''}" data-days="30">Last 30d</button>
        <button class="chip ${anaDays === 7 ? 'active' : ''}" data-days="7">Last 7d</button>
        <span style="width:6px;"></span>
        <button class="chip ${anaHost === 'all' ? 'active' : ''}" data-host="all">All Hosts</button>
        ${hosts.map(h => `<button class="chip ${anaHost === h.host ? 'active' : ''}" data-host="${esc(h.host)}">${esc(h.host)} (${fmtNum(h.conversations)})</button>`).join("")}
      </div>
      <div class="chips">
        <button class="btn" onclick="refreshAnalytics(${anaDays}, '${esc(anaHost)}', true)" ${syncBusy ? "disabled" : ""}>${syncBusy ? "Syncing Peers..." : "Sync Peer Stats"}</button>
      </div>
    </div>

    ${peerSync.length ? `
      <div class="muted" style="margin-bottom:9px;font-size:11.5px;">
        Peer Mesh Sync: ${peerSync.map(p => `<strong>${esc(p.peer)}</strong> (${esc(p.status)}, ${relTime(p.last_sync_at)}, +${p.imported_events || 0})`).join(" · ")}
      </div>
    ` : ""}

    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-label">Skill Activations</div>
        <div class="kpi-val" style="color:#34d399;">${fmtNum(sum.totalSkillUses || 0)}</div>
        <div class="kpi-sub">${sum.autoTriggerPct || 0}% automatic (${fmtNum(sum.autoSkillUses || 0)} native · ${fmtNum(sum.autoRoutedSkillUses || 0)} routed · ${fmtNum(sum.explicitSkillUses || 0)} /cmd)</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Core Slash Modes</div>
        <div class="kpi-val" style="color:#a5b4fc;">${fmtNum(sum.totalModeUses || 0)}</div>
        <div class="kpi-sub">${topModes.slice(0, 3).map(m => `${m.slash} (${m.total})`).join(", ") || "None yet"}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">MCP Tool Calls</div>
        <div class="kpi-val" style="color:#22d3ee;">${fmtNum(sum.totalMcpCalls || 0)}</div>
        <div class="kpi-sub">${fmtNum(sum.totalSubagentCalls || 0)} subagent delegations</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Skill Coverage</div>
        <div class="kpi-val">${sum.usedInstalledSkills || 0} <span style="font-size:13px;color:var(--muted);">/ ${sum.totalInstalledSkills || 0}</span></div>
        <div class="kpi-sub">${covPct}% used (${Math.max(0, (sum.totalInstalledSkills || 0) - (sum.usedInstalledSkills || 0))} never used)</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Sessions Indexed</div>
        <div class="kpi-val">${fmtNum(sum.activeSessions || 0)}</div>
        <div class="kpi-sub">${fmtNum(sum.indexedLocalSessions || 0)} local transcripts (${esc(ana.localHost || "")})</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:12px;">
      <div class="card-title">
        <span>14-Day Activity Timeline</span>
        <div class="legend" style="margin:0;">
          <span class="leg-item"><span class="leg-dot" style="background:#10b981;"></span>Skills & Modes</span>
          <span class="leg-item"><span class="leg-dot" style="background:#06b6d4;"></span>MCP Calls</span>
          <span class="leg-item"><span class="leg-dot" style="background:#6366f1;"></span>Subagents</span>
        </div>
      </div>
      ${renderTimelineSvg(ana.timeline14d || [])}
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title"><span>Most Frequently Used Skills</span><span class="muted" style="font-size:11px;">Click to inspect</span></div>
        <div class="legend">
          <span class="leg-item"><span class="leg-dot" style="background:var(--accent);"></span>Explicit /cmd</span>
          <span class="leg-item"><span class="leg-dot" style="background:var(--green);"></span>Native Auto</span>
          <span class="leg-item"><span class="leg-dot" style="background:var(--amber);"></span>Auto-Routed</span>
        </div>
        ${topSkills.slice(0, 18).map(s => {
          const expW = (s.explicit / maxSk) * 100;
          const autoW = (s.auto / maxSk) * 100;
          const rtW = (s.autoRouted / maxSk) * 100;
          return `
            <div class="bar-row">
              <div class="title-lead">
                ${iconHtml(skillIconMap.get(s.name) || s.plugin, "kind:skill", true)}
                <span class="cmd" style="cursor:pointer;" data-inspect-kind="skill" data-inspect-target="${esc(s.name)}">${esc(s.slash)}</span>
              </div>
              <div class="bar-track" title="${s.explicit} explicit / ${s.auto} native auto / ${s.autoRouted} auto-routed">
                ${expW > 0 ? `<div class="bar-seg-exp" style="width:${expW.toFixed(1)}%"></div>` : ""}
                ${autoW > 0 ? `<div class="bar-seg-auto" style="width:${autoW.toFixed(1)}%"></div>` : ""}
                ${rtW > 0 ? `<div class="bar-seg-routed" style="width:${rtW.toFixed(1)}%"></div>` : ""}
              </div>
              <div style="text-align:right;white-space:nowrap;">
                <strong>${fmtNum(s.total)}×</strong>
                <span class="muted" style="font-size:10.5px;"> · ${relTime(s.lastUsedAt)}</span>
              </div>
            </div>`;
        }).join("") || `<div class="muted">No skill activations recorded in this window.</div>`}
      </div>

      <div>
        <div class="card" style="margin-bottom:12px;">
          <div class="card-title"><span>Top MCP Tools</span><span class="muted" style="font-size:11px;">Eager + Lazy calls</span></div>
          ${topMcp.slice(0, 12).map(t => {
            const w = (t.total / maxMcp) * 100;
            return `
              <div class="bar-row">
                <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(t.id)}">
                  <span class="cmd" style="cursor:pointer;" data-inspect-kind="mcp_tool" data-inspect-target="${esc(t.id)}">${esc(t.tool)}</span>
                  <div class="muted" style="font-size:10.5px;">${esc(t.server)}</div>
                </div>
                <div class="bar-track"><div class="bar-seg-mcp" style="width:${w.toFixed(1)}%"></div></div>
                <div style="text-align:right;white-space:nowrap;">
                  <strong>${fmtNum(t.total)}×</strong>
                  <span class="muted" style="font-size:10.5px;"> · ${relTime(t.lastUsedAt)}</span>
                </div>
              </div>`;
          }).join("") || `<div class="muted">No MCP tool calls recorded in this window.</div>`}
        </div>

        <div class="card">
          <div class="card-title"><span>Core Modes & Subagents</span></div>
          ${topModes.map(m => `
            <div style="display:flex;justify-content:space-between;align-items:center;padding:5px 0;border-top:1px solid var(--border);">
              <span class="title-lead">${iconHtml("mode:" + m.slash, "kind:skill", true)} <span class="cmd">${esc(m.slash)}</span> <span class="pill">Mode</span></span>
              <span><strong>${fmtNum(m.total)}×</strong> <span class="muted" style="font-size:11px;">(${m.sessions} sess · ${relTime(m.lastUsedAt)})</span></span>
            </div>
          `).join("")}
          ${topAgents.slice(0, 8).map(a => `
            <div style="display:flex;justify-content:space-between;align-items:center;padding:5px 0;border-top:1px solid var(--border);">
              <span class="title-lead">${iconHtml("agent:" + a.name, "kind:agent", true)} <strong>@${esc(a.name)}</strong> <span class="pill">${esc(a.plugin)}</span></span>
              <span><strong>${fmtNum(a.total)}×</strong> <span class="muted" style="font-size:11px;">(${a.sessions} sess · ${relTime(a.lastUsedAt)})</span></span>
            </div>
          `).join("")}
        </div>
      </div>
    </div>

    ${prune.length ? `
      <div class="card" style="border-color:rgba(244,63,94,0.35);">
        <div class="card-title">
          <span>Context Budget Recovery — Unused Heavy Plugins (${prune.length})</span>
          <span class="pill pill-prune">${prune.reduce((a, p) => a + (p.skillCount || 0), 0)} unused skills in budget</span>
        </div>
        <div class="muted" style="margin-bottom:8px;">These enabled plugins consume substantial prompt skill-description budget but have <strong>0 recorded uses</strong>. Disabling unused packs frees room so your daily skills never get evicted.</div>
        <div class="chips">
          ${prune.map(p => `<span class="pill pill-prune" data-inspect-kind="plugin" data-inspect-target="${esc(p.dir)}" style="cursor:pointer;">${esc(p.displayName)} (${p.skillCount} skills · ${p.mcpToolCount} tools)</span>`).join("")}
        </div>
      </div>
    ` : ""}
  `;
}

function renderAutoRouteTab(root) {
  const ar = ATLAS.autoRoutes || { enabled: true, rules: [] };
  const rules = ar.rules || [];
  const enabledCount = rules.filter(r => r.enabled).length;

  root.innerHTML = `
    <div class="card" style="margin-bottom:12px;border-color:rgba(245,158,11,0.4);">
      <div class="card-title">
        <span class="title-lead">${iconHtml("kind:hook", "kind:hook", false)} <span>Natural-Language Auto-Skill Router (PreInvocation Hook)</span></span>
        <div style="display:flex;gap:6px;align-items:center;">
          <button class="toggle-pill ${ar.enabled ? 'toggle-on' : 'toggle-off'}" onclick="toggleGlobalAutoRoute(${!ar.enabled})">
            ${ar.enabled ? "Auto-Router: ON" : "Auto-Router: PAUSED"}
          </button>
          <button class="btn" onclick="showAddRouteForm = !showAddRouteForm; render();">${showAddRouteForm ? "Cancel" : "+ Add Route"}</button>
          <button class="btn-sec" onclick="resetAutoRules()">Reset Defaults</button>
        </div>
      </div>
      <div class="muted">
        Speak in plain English (like <strong>"wrap this up" → /wrap</strong>) and this deterministic <code>PreInvocation</code> router injects the exact <code>SKILL.md</code> path — even for skills evicted from the prompt budget (<code>beeper</code>, <code>sonos</code>, <code>tailscale</code>, <code>pixel-control</code>, <code>privacy-sweep</code>, <code>peer-mesh</code>, <code>gdrive</code>, <code>gcalendar</code>). Client-only harness modes (<code>/compact</code>, <code>/btw</code>, <code>/goal</code>, <code>/boost</code>, <code>/teamwork</code>) still use <code>/</code>.
      </div>
    </div>

    ${showAddRouteForm ? `
      <form class="card" style="margin-bottom:12px;border-color:var(--accent);" onsubmit="submitNewRoute(event)">
        <div class="card-title"><span>Add Custom Natural-Language → Skill Route</span></div>
        <div class="form-grid">
          <div>
            <div class="muted" style="font-size:11px;margin-bottom:3px;">Target Skill Name (without /)</div>
            <input id="nrSkill" class="field mono" placeholder="e.g. wrap, sync-repos, fastmail" required />
          </div>
          <div>
            <div class="muted" style="font-size:11px;margin-bottom:3px;">Display Label</div>
            <input id="nrLabel" class="field" placeholder="e.g. Close out session" />
          </div>
          <div>
            <div class="muted" style="font-size:11px;margin-bottom:3px;">Max Prompt Chars (0 = unlimited)</div>
            <input id="nrMaxChars" class="field" type="number" value="360" min="0" />
          </div>
        </div>
        <div style="margin-top:8px;">
          <div class="muted" style="font-size:11px;margin-bottom:3px;">Trigger Phrases or Regex Patterns (one per line, case-insensitive)</div>
          <textarea id="nrPatterns" class="field mono" rows="3" placeholder="\\bwrap\\s+this\\s+up\\b&#10;\\blet'?s\\s+close\\s+out\\b" required></textarea>
        </div>
        <div style="margin-top:8px;">
          <div class="muted" style="font-size:11px;margin-bottom:3px;">Example Phrases (comma-separated)</div>
          <input id="nrExamples" class="field" placeholder="wrap this up, let's close out" />
        </div>
        <div class="btn-row">
          <button class="btn" type="submit">Save Auto-Route Rule</button>
          <button class="btn-sec" type="button" onclick="showAddRouteForm=false;render();">Cancel</button>
        </div>
      </form>
    ` : ""}

    <div class="card" style="margin-bottom:12px;">
      <div class="card-title"><span>Live Phrase Tester</span><span class="muted" style="font-size:11px;">${enabledCount}/${rules.length} rules active</span></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <input id="routeTestInput" class="field" style="flex:1;min-width:220px;" value="${esc(testRouteQuery)}" placeholder="Type a phrase like 'wrap this up' or 'check my Beeper messages'..." onkeydown="if(event.key==='Enter'){event.preventDefault();runRouteTester();}" />
        <button class="btn" onclick="runRouteTester()">Test Phrase</button>
      </div>
      ${testRouteResult ? `
        <div style="margin-top:8px;padding:8px 10px;border-radius:8px;background:var(--bg);border:1px solid var(--border);font-size:12px;">
          ${(testRouteResult.matches || []).length
            ? testRouteResult.matches.map(m => `<div><span class="pill pill-use">MATCH</span> <strong>/${esc(m.skill)}</strong> via rule <code>${esc(m.ruleId)}</code> ${m.installed ? `· <span class="muted mono" style="font-size:11px;">${esc(m.skillPath)}</span>` : `<span class="pill pill-prune">skill not installed</span>`}</div>`).join("")
            : `<div class="muted">No auto-route rule matched <strong>"${esc(testRouteResult.prompt)}"</strong> (Antigravity's native skill matcher still evaluates visible skills).</div>`
          }
        </div>
      ` : ""}
    </div>

    <div class="grid">
      ${rules.map(r => `
        <div class="card" style="${r.enabled ? '' : 'opacity:0.6;'}">
          <div class="card-title">
            <span class="title-lead">${iconHtml(r.iconKey || "kind:skill", "kind:skill", true)} <span class="cmd">/${esc(r.skill)}</span> <span style="font-size:12px;">${esc(r.label)}</span></span>
            <button class="toggle-pill ${r.enabled ? 'toggle-on' : 'toggle-off'}" data-toggle-rule="${esc(r.id)}" data-next="${r.enabled ? '0' : '1'}">${r.enabled ? 'ON' : 'OFF'}</button>
          </div>
          <div class="muted">${esc(r.notes || "")}</div>
          <div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:5px;">
            ${r.installed ? `<span class="pill pill-lean">Installed</span>` : `<span class="pill pill-prune">Not installed</span>`}
            ${r.totalUses ? `<span class="pill pill-use">${fmtNum(r.totalUses)}× total</span>` : `<span class="pill pill-zero">0 uses</span>`}
            ${r.autoRoutedUses ? `<span class="pill pill-route">${r.autoRoutedUses} auto-routed</span>` : ""}
          </div>
          ${(r.examples && r.examples.length) ? `<div class="muted" style="margin-top:6px;font-size:11.5px;">Try saying: ${r.examples.map(ex => `<code>"${esc(ex)}"</code>`).join(" · ")}</div>` : ""}
          <div class="btn-row">
            <button class="btn-sec" data-inspect-kind="skill" data-inspect-target="${esc(r.skill)}">Inspect Skill</button>
            <button class="btn-danger" data-del-rule="${esc(r.id)}">Remove</button>
          </div>
        </div>
      `).join("")}
    </div>
  `;
}

function render() {
  if (!ATLAS) return;
  const q = document.getElementById("q").value.trim().toLowerCase();
  const root = document.getElementById("content");

  if (q) {
    const parsed = tokenizeQuery(q);
    const modes = (ATLAS.coreModes || [])
      .map(m => ({ sc: scoreSearch(`${m.slash} ${m.title}`, `${m.when} ${m.example || ""}`, q, parsed), item: m }))
      .filter(x => x.sc > 0)
      .sort((a, b) => b.sc - a.sc)
      .map(x => x.item);
    const skills = (ATLAS.skills || [])
      .map(s => ({ sc: scoreSearch(`${s.name} ${s.plugin}`, `${s.description} ${s.category}`, q, parsed), item: s }))
      .filter(x => x.sc > 0)
      .sort((a, b) => b.sc - a.sc || ((b.item.usage && b.item.usage.total) || 0) - ((a.item.usage && a.item.usage.total) || 0))
      .map(x => x.item);
    const scoredTools = [];
    for (const srv of (ATLAS.mcpServers || [])) {
      for (const t of (srv.tools || [])) {
        const sc = scoreSearch(`${srv.server} ${srv.title || ""} ${t.name}`, `${t.summary} ${srv.description || ""} ${srv.category || ""}`, q, parsed);
        if (sc > 0) scoredTools.push({ sc, item: { server: srv.server, iconKey: srv.iconKey, name: t.name, summary: t.summary, uses: t.uses || 0 } });
      }
    }
    scoredTools.sort((a, b) => b.sc - a.sc || (b.item.uses - a.item.uses));
    const tools = scoredTools.map(x => x.item);
    const agents = (ATLAS.agents || [])
      .map(a => ({ sc: scoreSearch(`${a.name} ${a.plugin}`, a.description, q, parsed), item: a }))
      .filter(x => x.sc > 0)
      .sort((a, b) => b.sc - a.sc)
      .map(x => x.item);

    root.innerHTML = `
      <div style="margin-bottom:10px;" class="muted">
        Found <strong>${modes.length}</strong> modes, <strong>${skills.length}</strong> skills, <strong>${tools.length}</strong> MCP tools, and <strong>${agents.length}</strong> agents matching <strong>"${esc(q)}"</strong>:
      </div>
      <div class="grid">
        ${modes.map(m => `
          <div class="card">
            <div class="card-title"><span class="title-lead">${iconHtml(m.iconKey, "kind:skill", false)} <span>${esc(m.title)}</span></span><span>${usagePill(m.usage)} <span class="cmd">${esc(m.slash)}</span></span></div>
            <div class="muted">${esc(m.when)}</div>
            ${actionButtons(m.example, m.slash)}
          </div>
        `).join("")}
        ${skills.slice(0, 40).map(s => `
          <div class="card">
            <div class="card-title">
              <span class="title-lead">${iconHtml(s.iconKey, "kind:skill", true)} <span class="cmd">${esc(s.slash)}</span></span>
              <span style="display:flex;gap:4px;align-items:center;">${usagePill(s.usage)} ${s.autoRouteId ? `<span class="pill pill-route">Auto</span>` : ""} <span class="pill">${esc(s.plugin)}</span></span>
            </div>
            <div class="muted">${esc(s.description)}</div>
            ${actionButtons(s.slash + " ", s.slash, "skill", s.name)}
          </div>
        `).join("")}
        ${tools.slice(0, 40).map(t => `
          <div class="card">
            <div class="card-title"><span class="title-lead">${iconHtml(t.iconKey, "kind:mcp", true)} <span class="cmd">${esc(t.name)}</span></span><span>${t.uses ? `<span class="pill pill-use">${fmtNum(t.uses)}×</span>` : ""} <span class="pill">${esc(t.server)}</span></span></div>
            <div class="muted">${esc(t.summary)}</div>
            ${actionButtons(`Use MCP tool ${t.server}/${t.name} to `, t.name, "mcp_tool", `${t.server}/${t.name}`)}
          </div>
        `).join("")}
        ${agents.map(a => `
          <div class="card">
            <div class="card-title"><span class="title-lead">${iconHtml(a.iconKey, "kind:agent", false)} <span>@${esc(a.name)}</span></span><span>${usagePill(a.usage)} <span class="pill">${esc(a.plugin)}</span></span></div>
            <div class="muted">${esc(a.description)}</div>
            ${actionButtons(`Delegate to the ${a.name} subagent: `, a.name)}
          </div>
        `).join("")}
      </div>
    `;
    rpcNotify("ui/notifications/size-changed", { height: Math.min(800, document.body.scrollHeight + 24) });
    return;
  }

  if (currentTab === "analytics") {
    renderAnalyticsTab(root);
  } else if (currentTab === "autoroute") {
    renderAutoRouteTab(root);
  } else if (currentTab === "starter") {
    const starterGroups = ATLAS.starterCards || [];
    const starterCount = starterGroups.reduce((acc, g) => acc + ((g.items || []).length), 0);
    const top6 = ((ATLAS.analytics && ATLAS.analytics.topSkills) || []).slice(0, 6);
    const sum = (ATLAS.analytics && ATLAS.analytics.summary) || {};
    const skillUsageMap = new Map((ATLAS.skills || []).map(s => [s.slash, s.usage]));
    const skillIconMap = new Map((ATLAS.skills || []).map(s => [s.name, s.iconKey]));
    for (const m of (ATLAS.coreModes || [])) skillUsageMap.set(m.slash, m.usage);

    root.innerHTML = `
      <div class="card" style="margin-bottom:12px;border-color:rgba(99,102,241,0.42);">
        <div class="card-title">
          <span class="title-lead">${iconHtml("command-deck", "kind:plugin", false)} <span>Exhaustive Sovereign Playbook (${starterCount} Workflows across ${starterGroups.length} Domains)</span></span>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button class="btn-sec" onclick="anaSubtab='usage';setTab('analytics', document.querySelector('.tab[data-tab=analytics]'))">Usage Analytics (${fmtNum(sum.totalSkillUses || 0)} runs)</button>
            <button class="btn-sec" onclick="anaSubtab='dictation';setTab('analytics', document.querySelector('.tab[data-tab=analytics]'))">Dictation &amp; Prompt Audit</button>
            <button class="btn-sec" onclick="setTab('autoroute', document.querySelector('.tab[data-tab=autoroute]'))">Auto-Routing Rules</button>
          </div>
        </div>
        <div class="muted">
          <strong>How to drive Antigravity effortlessly:</strong> Speak naturally — <strong>${sum.autoTriggerPct || 0}%</strong> of your skill activations happen automatically, and the <strong>PreInvocation Auto-Router</strong> triggers workflows like <em>"wrap this up" → /wrap</em> even when evicted from context budget. Only built-in harness controls (<code>/plan</code>, <code>/grill-me</code>, <code>/goal</code>, <code>/boost</code>, <code>/swarm</code>, <code>/teamwork</code>, <code>/btw</code>, <code>/compact</code>) require typing <code>/</code>.
        </div>
      </div>

      ${top6.length ? `
        <div class="card" style="margin-bottom:12px;">
          <div class="card-title">
            <span>Your Top Daily Skills (Live Telemetry)</span>
            <button class="btn-sec" onclick="setTab('analytics', document.querySelector('.tab[data-tab=analytics]'))">Full Analytics →</button>
          </div>
          <div class="chips">
            ${top6.map(s => `<span class="chip" style="color:var(--fg);display:inline-flex;align-items:center;gap:5px;" data-inspect-kind="skill" data-inspect-target="${esc(s.name)}">${iconHtml(skillIconMap.get(s.name) || s.plugin, "kind:skill", true)}<span class="mono">${esc(s.slash)}</span><strong style="color:#34d399;">${fmtNum(s.total)}×</strong></span>`).join("")}
          </div>
        </div>
      ` : ""}

      <div class="grid">
        ${starterGroups.map(g => `
          <div class="card">
            <div class="card-title" style="color:#c7d2fe;">
              <span class="title-lead">${iconHtml(g.iconKey || "command-deck", "kind:plugin", false)} <span>${esc(g.group)}</span></span>
              <span class="pill">${(g.items || []).length}</span>
            </div>
            ${g.subtitle ? `<div class="muted" style="margin-bottom:6px;font-size:11.5px;">${esc(g.subtitle)}</div>` : ""}
            ${(g.items || []).map(it => {
              const u = skillUsageMap.get(it.cmd);
              return `
                <div class="starter-row">
                  <div style="display:flex;justify-content:space-between;gap:6px;align-items:center;">
                    <span class="title-lead">${iconHtml(it.iconKey || "kind:skill", "kind:skill", true)} <strong style="font-size:12px;">${esc(it.label)}</strong></span>
                    <span style="display:flex;gap:4px;align-items:center;flex-shrink:0;">${u && u.total ? `<span class="pill pill-use">${fmtNum(u.total)}×</span>` : ""}<span class="cmd">${esc(it.cmd)}</span></span>
                  </div>
                  ${it.cue ? `<div class="muted" style="margin-top:2px;font-size:11px;color:#fbbf24;">${esc(it.cue)}</div>` : ""}
                  <div class="muted" style="margin-top:2px;font-size:11.5px;">"${esc(it.prompt)}"</div>
                  ${actionButtons(it.prompt, it.cmd)}
                </div>`;
            }).join("")}
          </div>
        `).join("")}
      </div>
    `;
  } else if (currentTab === "skills") {
    const allSkills = ATLAS.skills || [];
    let filtered = skillCat === "All" ? [...allSkills] : allSkills.filter(s => s.category === skillCat);
    if (skillUsageFilter === "used") filtered = filtered.filter(s => (s.usage && s.usage.total) > 0);
    else if (skillUsageFilter === "unused") filtered = filtered.filter(s => !s.usage || s.usage.total === 0);
    else if (skillUsageFilter === "autoroute") filtered = filtered.filter(s => !!s.autoRouteId);

    if (skillSort === "most_used") {
      filtered.sort((a, b) => ((b.usage && b.usage.total) || 0) - ((a.usage && a.usage.total) || 0) || a.name.localeCompare(b.name));
    } else if (skillSort === "recent") {
      filtered.sort((a, b) => ((b.usage && b.usage.lastUsedAt) || "").localeCompare((a.usage && a.usage.lastUsedAt) || "") || a.name.localeCompare(b.name));
    } else if (skillSort === "explicit") {
      filtered.sort((a, b) => ((b.usage && b.usage.explicit) || 0) - ((a.usage && a.usage.explicit) || 0) || ((b.usage && b.usage.total) || 0) - ((a.usage && a.usage.total) || 0));
    } else {
      filtered.sort((a, b) => a.name.localeCompare(b.name));
    }

    root.innerHTML = `
      <div class="toolbar">
        <div class="chips">
          <button class="chip ${skillUsageFilter === 'all' ? 'active' : ''}" data-ufilter="all">All (${allSkills.length})</button>
          <button class="chip ${skillUsageFilter === 'used' ? 'active' : ''}" data-ufilter="used">Used (${allSkills.filter(s => (s.usage && s.usage.total) > 0).length})</button>
          <button class="chip ${skillUsageFilter === 'unused' ? 'active' : ''}" data-ufilter="unused">Never Used (${allSkills.filter(s => !s.usage || s.usage.total === 0).length})</button>
          <button class="chip ${skillUsageFilter === 'autoroute' ? 'active' : ''}" data-ufilter="autoroute">Auto-Routed (${allSkills.filter(s => !!s.autoRouteId).length})</button>
        </div>
        <div class="chips">
          <select class="sel" onchange="skillCat=this.value;render();">${categoryOptions(allSkills, skillCat)}</select>
          <select class="sel" onchange="skillSort=this.value;render();">
            <option value="most_used" ${skillSort==='most_used'?'selected':''}>Sort: Most Used</option>
            <option value="recent" ${skillSort==='recent'?'selected':''}>Sort: Recently Used</option>
            <option value="explicit" ${skillSort==='explicit'?'selected':''}>Sort: Explicit /cmd</option>
            <option value="az" ${skillSort==='az'?'selected':''}>Sort: A–Z</option>
          </select>
        </div>
      </div>
      <div class="grid">
        ${filtered.map(s => `
          <div class="card">
            <div class="card-title">
              <span class="title-lead">${iconHtml(s.iconKey, "kind:skill", false)} <span class="cmd">${esc(s.slash)}</span></span>
              <span style="display:flex;gap:4px;align-items:center;flex-wrap:wrap;">
                ${usagePill(s.usage)}
                ${s.autoRouteId ? `<span class="pill pill-route" title="Auto-routed via rule: ${esc(s.autoRouteId)}">Auto</span>` : ""}
                <span class="pill">${esc(s.plugin)}</span>
              </span>
            </div>
            <div class="muted">${esc(s.description || "No description.")}</div>
            ${(s.usage && s.usage.lastUsedAt) ? `<div class="muted" style="margin-top:4px;font-size:11px;">Last used ${relTime(s.usage.lastUsedAt)} · ${s.usage.sessions || 0} sess · ${s.usage.uses7d || 0} in 7d</div>` : ""}
            ${actionButtons(s.slash + " ", s.slash, "skill", s.name)}
          </div>
        `).join("")}
      </div>
    `;
  } else if (currentTab === "mcp") {
    const srvs = ATLAS.mcpServers || [];
    let filtered = mcpCat === "All" ? [...srvs] : srvs.filter(s => s.category === mcpCat);
    if (mcpSort === "most_used") {
      filtered.sort((a, b) => ((b.usage && b.usage.total) || 0) - ((a.usage && a.usage.total) || 0) || b.toolCount - a.toolCount);
    } else if (mcpSort === "tools") {
      filtered.sort((a, b) => b.toolCount - a.toolCount);
    } else {
      filtered.sort((a, b) => (a.title || a.server).localeCompare(b.title || b.server));
    }

    root.innerHTML = `
      <div class="toolbar">
        <div class="muted"><strong>${filtered.length}</strong> MCP servers · click any row to inspect its tools</div>
        <div class="chips">
          <select class="sel" onchange="mcpCat=this.value;render();">${categoryOptions(srvs, mcpCat)}</select>
          <select class="sel" onchange="mcpSort=this.value;render();">
            <option value="most_used" ${mcpSort==='most_used'?'selected':''}>Sort: Most Called</option>
            <option value="tools" ${mcpSort==='tools'?'selected':''}>Sort: Most Tools</option>
            <option value="az" ${mcpSort==='az'?'selected':''}>Sort: A–Z</option>
          </select>
        </div>
      </div>
      ${filtered.map(srv => {
        const sortedTools = [...(srv.tools || [])].sort((a, b) => (b.uses || 0) - (a.uses || 0) || a.name.localeCompare(b.name));
        return `
          <div class="card" style="margin-bottom:8px;">
            <details class="mcp-det">
              <summary>
                <div style="display:flex;align-items:flex-start;gap:9px;min-width:0;flex:1;">
                  <span class="mcp-chev">▸</span>
                  ${iconHtml(srv.iconKey, "kind:mcp", false)}
                  <div style="min-width:0;flex:1;">
                    <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                      <strong style="font-size:13px;">${esc(srv.title || srv.server)}</strong>
                      <span class="muted mono" style="font-size:11px;">${esc(srv.server)}</span>
                      <span class="pill">${esc(srv.category)}</span>
                    </div>
                    <div class="mcp-sub">${esc(srv.description || "Configured MCP server.")}</div>
                  </div>
                </div>
                <div style="display:flex;gap:5px;align-items:center;flex-shrink:0;margin-top:2px;">
                  ${(srv.usage && srv.usage.total) ? `<span class="pill pill-use">${fmtNum(srv.usage.total)} calls</span>` : `<span class="pill pill-zero">0 calls</span>`}
                  <span class="cmd">${srv.toolCount} tools</span>
                </div>
              </summary>
              <div class="grid" style="margin-top:10px;padding-top:10px;border-top:1px solid var(--border);">
                ${sortedTools.map(t => `
                  <div class="card" style="background:var(--bg);">
                    <div class="card-title"><span class="cmd">${esc(t.name)}</span>${t.uses ? `<span class="pill pill-use">${fmtNum(t.uses)}×</span>` : `<span class="pill pill-zero">0×</span>`}</div>
                    <div class="muted">${esc(t.summary)}</div>
                    ${actionButtons(null, t.name, "mcp_tool", `${srv.server}/${t.name}`)}
                  </div>
                `).join("") || `<div class="muted">Configured in mcp_config.json (connects on demand).</div>`}
              </div>
            </details>
          </div>`;
      }).join("")}
    `;
  } else if (currentTab === "plugins") {
    const pls = ATLAS.plugins || [];
    let filtered = pluginCat === "All" ? [...pls] : pls.filter(p => p.category === pluginCat);
    if (pluginWeight === "UnusedHeavy") filtered = filtered.filter(p => !!p.pruneCandidate);
    else if (pluginWeight !== "All") filtered = filtered.filter(p => p.weight === pluginWeight);

    if (pluginSort === "most_used") {
      filtered.sort((a, b) => ((b.usage && b.usage.total) || 0) - ((a.usage && a.usage.total) || 0) || b.skillCount - a.skillCount);
    } else if (pluginSort === "heaviest") {
      filtered.sort((a, b) => (b.weightScore || 0) - (a.weightScore || 0) || b.skillCount - a.skillCount);
    } else if (pluginSort === "leanest") {
      filtered.sort((a, b) => (a.weightScore || 0) - (b.weightScore || 0) || a.displayName.localeCompare(b.displayName));
    } else if (pluginSort === "unused_heavy") {
      filtered.sort((a, b) => Number(!!b.pruneCandidate) - Number(!!a.pruneCandidate) || (b.weightScore || 0) - (a.weightScore || 0));
    } else {
      filtered.sort((a, b) => a.displayName.localeCompare(b.displayName));
    }

    const nHeavy = pls.filter(p => p.weight === "Heavy").length;
    const nMed = pls.filter(p => p.weight === "Medium").length;
    const nLean = pls.filter(p => p.weight === "Lean").length;
    const unusedHeavy = pls.filter(p => p.pruneCandidate);

    root.innerHTML = `
      <div class="card" style="margin-bottom:10px;${unusedHeavy.length ? 'border-color:rgba(244,63,94,0.35);' : ''}">
        <strong>Usage-Informed Context Budget:</strong> ${unusedHeavy.length ? `<strong>${unusedHeavy.length} Heavy/large plugins have 0 recorded uses</strong> (${unusedHeavy.map(p => `${p.displayName} [${p.skillCount}]`).join(", ")}). Disabling unused heavy packs frees prompt budget for your daily skills.` : `All heavy plugins have active usage.`}
      </div>
      <div class="toolbar">
        <div class="chips">
          <button class="chip ${pluginWeight === 'All' ? 'active' : ''}" data-wfilter="All">All (${pls.length})</button>
          <button class="chip ${pluginWeight === 'Heavy' ? 'active' : ''}" data-wfilter="Heavy">Heavy (${nHeavy})</button>
          <button class="chip ${pluginWeight === 'Medium' ? 'active' : ''}" data-wfilter="Medium">Medium (${nMed})</button>
          <button class="chip ${pluginWeight === 'Lean' ? 'active' : ''}" data-wfilter="Lean">Lean (${nLean})</button>
          ${unusedHeavy.length ? `<button class="chip ${pluginWeight === 'UnusedHeavy' ? 'active' : ''}" data-wfilter="UnusedHeavy" style="color:#fb7185;">Unused Heavy (${unusedHeavy.length})</button>` : ""}
        </div>
        <div class="chips">
          <select class="sel" onchange="pluginCat=this.value;render();">${categoryOptions(pls, pluginCat)}</select>
          <select class="sel" onchange="pluginSort=this.value;render();">
            <option value="most_used" ${pluginSort==='most_used'?'selected':''}>Sort: Most Used</option>
            <option value="heaviest" ${pluginSort==='heaviest'?'selected':''}>Sort: Heaviest First</option>
            <option value="leanest" ${pluginSort==='leanest'?'selected':''}>Sort: Leanest First</option>
            <option value="unused_heavy" ${pluginSort==='unused_heavy'?'selected':''}>Sort: Unused Heavy First</option>
            <option value="az" ${pluginSort==='az'?'selected':''}>Sort: A–Z</option>
          </select>
        </div>
      </div>
      <div class="grid">
        ${filtered.map(p => {
          const u = p.usage || { total: 0, skillUses: 0, mcpUses: 0, agentUses: 0 };
          return `
            <div class="card" style="${p.pruneCandidate ? 'border-color:rgba(244,63,94,0.35);' : ''}">
              <div class="card-title">
                <span class="title-lead">${iconHtml(p.iconKey, "kind:plugin", false)} <span class="title-text">${esc(p.displayName)}</span></span>
                <span style="display:flex;gap:4px;align-items:center;flex-shrink:0;">
                  ${u.total ? `<span class="pill pill-use">${fmtNum(u.total)} uses</span>` : (p.pruneCandidate ? `<span class="pill pill-prune">Unused</span>` : `<span class="pill pill-zero">0 uses</span>`)}
                  ${weightPill(p.weight)}
                </span>
              </div>
              <div class="muted">${esc(p.description)}</div>
              <div style="margin-top:8px;display:flex;flex-wrap:wrap;gap:5px;">
                <span class="pill">${p.skillCount} skills${u.skillUses ? ` (${fmtNum(u.skillUses)}×)` : ""}</span>
                <span class="pill">${p.mcpToolCount} MCP${u.mcpUses ? ` (${fmtNum(u.mcpUses)}×)` : ""}</span>
                ${p.agentCount ? `<span class="pill">${p.agentCount} agents</span>` : ""}
                ${p.hasHooks ? `<span class="pill">hooks</span>` : ""}
                ${p.ruleCount ? `<span class="pill">${p.ruleCount} rules</span>` : ""}
              </div>
              ${actionButtons(null, p.customizationLink, "plugin", p.dir)}
            </div>`;
        }).join("")}
      </div>
    `;
  } else if (currentTab === "agents") {
    const sortedModes = [...(ATLAS.coreModes || [])].sort((a, b) => ((b.usage && b.usage.total) || 0) - ((a.usage && a.usage.total) || 0));
    const sortedAgents = [...(ATLAS.agents || [])].sort((a, b) => ((b.usage && b.usage.total) || 0) - ((a.usage && a.usage.total) || 0));
    const rules = ATLAS.rules || [];
    const hooks = ATLAS.hooks || [];
    const totalRuleTok = (ATLAS.stats && ATLAS.stats.ruleEstTokens) || 0;
    const allRulesCouncilPrompt = `/council Audit and optimize all ${rules.length} active always-on rules (~${totalRuleTok} tokens/turn) and ${hooks.length} lifecycle hooks across my installed Antigravity plugins. Read each AGENTS.md, GEMINI.md, and hooks.json file, identify token bloat, contradictions, redundant instructions, hook latency, or safety gaps, and propose concrete edits.`;

    root.innerHTML = `
      <div class="section-head">
        <h3>${iconHtml("mode:/boost", "kind:skill", true)} Built-In Power Slash Modes <span class="pill">${sortedModes.length}</span></h3>
      </div>
      <div class="grid" style="margin-bottom:14px;">
        ${sortedModes.map(m => `
          <div class="card">
            <div class="card-title">
              <span class="title-lead">${iconHtml(m.iconKey, "kind:skill", false)} <span>${esc(m.title)}</span></span>
              <span style="display:flex;gap:4px;align-items:center;">${usagePill(m.usage)} <span class="cmd">${esc(m.slash)}</span></span>
            </div>
            <div class="muted">${esc(m.when)}</div>
            ${actionButtons(m.example, m.slash)}
          </div>
        `).join("")}
      </div>

      <div class="section-head">
        <h3>${iconHtml("agent:chief-of-staff", "kind:agent", true)} Specialist Subagents & Primary Agents <span class="pill">${sortedAgents.length}</span></h3>
      </div>
      <div class="grid" style="margin-bottom:14px;">
        ${sortedAgents.map(a => `
          <div class="card">
            <div class="card-title">
              <span class="title-lead">${iconHtml(a.iconKey, "kind:agent", false)} <span>${esc(a.name)}</span></span>
              <span style="display:flex;gap:4px;align-items:center;">${usagePill(a.usage)} <span class="pill">${esc(a.plugin)}</span></span>
            </div>
            <div class="muted">${esc(a.description)}</div>
            ${actionButtons(`Use the ${a.name} subagent to `, a.name)}
          </div>
        `).join("")}
      </div>

      <div class="section-head">
        <h3>${iconHtml("kind:rule", "kind:rule", true)} Active Always-On Rules & Lifecycle Hooks <span class="pill">${rules.length} rules · ~${fmtNum(totalRuleTok)} tok/turn</span> <span class="pill">${hooks.length} hooks</span></h3>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button class="btn-council" data-prompt="${esc(allRulesCouncilPrompt)}">Run /council Audit on All Rules & Hooks</button>
        </div>
      </div>
      <div class="grid">
        ${rules.map(r => {
          const auditPrompt = `Read and audit the always-on rule file "${r.path}" (${r.plugin}/${r.file}). Check for token bloat, clarity, conflicts with other plugin rules, and propose a tighter optimized version.`;
          const councilPrompt = `/council Review and adversarially optimize the always-on rule "${r.path}" (${r.plugin}/${r.file}) for maximum signal-per-token, zero contradictions, and crisp enforcement.`;
          return `
            <div class="card">
              <div class="card-title">
                <span class="title-lead">${iconHtml(r.iconKey, "kind:rule", false)} <span>${esc(r.file)}</span></span>
                <span style="display:flex;gap:4px;align-items:center;">
                  <span class="pill">${r.lines || 0}L · ~${fmtNum(r.estTokens || 0)}t</span>
                  <span class="pill">${esc(r.plugin)}</span>
                </span>
              </div>
              <div class="muted" style="font-size:11.5px;margin-bottom:3px;">${esc(r.preview || "")}</div>
              <div class="muted mono" style="font-size:10.5px;word-break:break-all;opacity:0.75;">${esc(r.path)}</div>
              <div class="btn-row">
                <button class="btn-sec" data-open-uri="${esc(r.fileUri || '')}" data-fb-kind="rule" data-fb-target="${esc(r.path)}">Open File</button>
                <button class="btn-sec" data-inspect-kind="rule" data-inspect-target="${esc(r.path)}">Inspect</button>
                <button class="btn" data-prompt="${esc(auditPrompt)}">Audit / Optimize</button>
                <button class="btn-council" data-prompt="${esc(councilPrompt)}">/council</button>
              </div>
            </div>`;
        }).join("")}
        ${hooks.map(h => {
          const auditPrompt = `Read and audit the lifecycle hook "${h.name}" in "${h.path}" (${h.plugin}, events: ${(h.events || []).join(", ")}). Inspect its handler script for latency, edge cases, failure safety, and optimization opportunities.`;
          const councilPrompt = `/council Audit the lifecycle hook "${h.name}" (${h.plugin}, "${h.path}") and its script for latency, security, edge cases, and reliability improvements.`;
          return `
            <div class="card">
              <div class="card-title">
                <span class="title-lead">${iconHtml("kind:hook", "kind:hook", false)} <span>Hook: ${esc(h.name)}</span></span>
                <span style="display:flex;gap:4px;align-items:center;">
                  <span class="pill pill-route">${esc((h.events || []).join(", "))}</span>
                  <span class="pill">${esc(h.plugin)}</span>
                </span>
              </div>
              <div class="muted mono" style="font-size:10.5px;word-break:break-all;opacity:0.75;">${esc(h.path)}</div>
              <div class="btn-row">
                <button class="btn-sec" data-open-uri="${esc(h.fileUri || '')}" data-fb-kind="hook" data-fb-target="${esc(h.path)}">Open File</button>
                <button class="btn-sec" data-inspect-kind="hook" data-inspect-target="${esc(h.path)}">Inspect</button>
                <button class="btn" data-prompt="${esc(auditPrompt)}">Audit / Optimize</button>
                <button class="btn-council" data-prompt="${esc(councilPrompt)}">/council</button>
              </div>
            </div>`;
        }).join("")}
      </div>
    `;
  }
  rpcNotify("ui/notifications/size-changed", { height: Math.min(800, document.body.scrollHeight + 24) });
}

async function reloadAtlas() {
  try {
    const res = await rpcSend("tools/call", { name: "open_command_deck", arguments: { days: anaDays, host: anaHost } });
    if (res && res.structuredContent) hydrate(res.structuredContent);
  } catch (e) {}
}

(async () => {
  try {
    const init = await rpcSend("ui/initialize", {
      protocolVersion: "2026-01-26",
      appInfo: { name: "Command Deck", version: "2.1.0" },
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
        inspect_ex = "Skill name ('gslides'), MCP tool ('peer-mesh_mesh/peer_exec'), plugin name, or rule/hook path."
    elif k == "darwin":
        find_ex = "'make slides', 'mac screen click', 'peer mesh', 'calendar', '1password'"
        inspect_ex = "Skill name ('gslides'), MCP tool ('peer-mesh_mesh/peer_exec'), plugin name, or rule/hook path."
    else:
        find_ex = "'make slides', 'peer mesh', 'linux', 'calendar', '1password'"
        inspect_ex = "Skill name ('gslides'), MCP tool ('peer-mesh_mesh/peer_exec'), plugin name, or rule/hook path."
    return [
        {
            "name": "open_command_deck",
            "description": "Open the visual Command Deck & Capability Atlas in the side panel or sidebar, including live command/skill usage analytics, context-budget pruning insights, actionable rule/hook auditing, and natural-language auto-routing controls.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "filter_query": {"type": "string", "description": "Optional initial search query."},
                    "tab": {
                        "type": "string",
                        "enum": ["starter", "analytics", "dictation", "skills", "mcp", "plugins", "autoroute", "agents"],
                        "description": "Optional initial tab to open directly (e.g. 'analytics', 'dictation', or 'autoroute').",
                    },
                    "subtab": {
                        "type": "string",
                        "enum": ["usage", "dictation"],
                        "description": "Optional Analytics subcategory ('usage' or 'dictation' for Hex Dictation & Prompt Audit).",
                    },
                    "days": {"type": "integer", "description": "Optional analytics time window in days (0 = all time, 7, 30)."},
                    "host": {"type": "string", "description": "Optional analytics host filter ('all', 'win-host', 'mac-host')."},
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
            "name": "atlas_analytics",
            "description": "Return live usage frequency analytics across all slash commands, skills (explicit /cmd vs auto-triggered vs auto-routed), MCP tools, subagents, and plugins. Optionally pulls & merges usage stats from reachable Peer Mesh machines (mac-host <-> win-host).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "default": 0, "description": "Filter window in days (0 = all time, 7, 30)."},
                    "host": {"type": "string", "default": "all", "description": "Host filter ('all', 'win-host', 'mac-host')."},
                    "sync_peers": {"type": "boolean", "default": False, "description": "Pull & merge analytics from reachable Tailscale peers first."},
                    "top_n": {"type": "integer", "default": 25, "description": "Number of top entries per leaderboard."},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_autoroute_manage",
            "description": "Inspect, test, toggle, add, delete, or reset natural-language Auto-Routing rules that automatically trigger installed SKILL.md skills without typing /slash commands.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "test", "set_global", "toggle", "upsert", "delete", "reset"],
                    },
                    "prompt": {"type": "string", "description": "Sample user phrase for action='test' (e.g. 'wrap this up')."},
                    "rule_id": {"type": "string", "description": "Rule ID for toggle/upsert/delete."},
                    "enabled": {"type": "boolean", "description": "Enabled flag for set_global/toggle/upsert."},
                    "skill": {"type": "string", "description": "Target skill name for upsert (e.g. 'wrap')."},
                    "label": {"type": "string", "description": "Display label for upsert."},
                    "patterns": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Case-insensitive regex trigger patterns for upsert.",
                    },
                    "examples": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional example user phrases for upsert.",
                    },
                    "notes": {"type": "string", "description": "Optional description for upsert."},
                    "max_prompt_chars": {"type": "integer", "description": "Optional max prompt length guard (0 = unlimited)."},
                },
                "required": ["action"],
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
        {
            "name": "atlas_dictation_audit",
            "description": "Run or manage Command Deck's Hex Dictation & Prompt Audit: scan Hex history + prompts across win-host and mac-host, check 1:1 cross-machine Hex parity, surface new vocabulary/replacement/skill-activation candidates, add terms/replacements to both hosts, or push 1:1 Hex config parity across the Peer Mesh.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "run", "add_vocab", "add_replacement", "sync_parity"],
                        "default": "status",
                    },
                    "sync_peers": {"type": "boolean", "default": False, "description": "Pull remote Peer Mesh Hex snapshots/history during run."},
                    "days": {"type": "integer", "default": 14, "description": "Prompt lookback window in days."},
                    "term": {"type": "string", "description": "Canonical vocabulary term for action='add_vocab'."},
                    "sounds_like": {"type": "string", "description": "Comma-separated misheard spellings for action='add_vocab'."},
                    "matched_phrase": {"type": "string", "description": "Source phrase for action='add_replacement'."},
                    "output": {"type": "string", "description": "Replacement output text for action='add_replacement'."},
                },
            },
            "_meta": {"ui": {"visibility": ["model", "app"]}},
        },
    ]


TOOLS = get_tools()


def handle_tool(name: str, args: dict) -> dict:
    if name == "atlas_dictation_audit":
        action = str(args.get("action") or "status").strip().lower()
        days = int(args.get("days", 14) or 14)
        sync_peers = bool(args.get("sync_peers", False))
        if action == "status":
            audit = dictation_mod.load_cached_audit(auto_run_if_missing=True)
            res = {"ok": True, "audit": audit}
        elif action == "run":
            audit = dictation_mod.run_full_audit(sync_peers=sync_peers, days=days)
            res = {"ok": True, "audit": audit}
        elif action == "add_vocab":
            res = dictation_mod.add_vocab_everywhere(
                term=str(args.get("term") or ""),
                sounds_like=str(args.get("sounds_like") or ""),
                sync_peers=bool(args.get("sync_peers", True)),
            )
        elif action == "add_replacement":
            res = dictation_mod.add_replacement_everywhere(
                matched_phrase=str(args.get("matched_phrase") or ""),
                output=str(args.get("output") or ""),
                sync_peers=bool(args.get("sync_peers", True)),
            )
        elif action == "sync_parity":
            res = dictation_mod.sync_hex_parity_to_peers()
        else:
            raise ValueError(f"Unsupported dictation audit action: {action}")
        compact_text = {
            "ok": res.get("ok", True),
            "summary": (res.get("audit") or {}).get("summary"),
            "parity": {
                "aligned": ((res.get("audit") or {}).get("parity") or {}).get("aligned"),
                "parityPct": ((res.get("audit") or {}).get("parity") or {}).get("parityPct"),
                "diffs": ((res.get("audit") or {}).get("parity") or {}).get("diffs"),
            },
            "topVocabSuggestions": ((res.get("audit") or {}).get("vocabSuggestions") or [])[:10],
            "replacementSuggestions": ((res.get("audit") or {}).get("replacementSuggestions") or [])[:10],
            "peers": res.get("peers"),
        }
        return {
            "content": [{"type": "text", "text": json.dumps(compact_text, indent=2, ensure_ascii=False)}],
            "structuredContent": res,
        }

    if name == "atlas_autoroute_manage":
        res = handle_autoroute_manage(args)
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}], "structuredContent": res}

    if name == "atlas_analytics":
        days = int(args.get("days", 0) or 0)
        host = str(args.get("host") or "all").strip()
        top_n = int(args.get("top_n", 25) or 25)
        sync_res = None
        if args.get("sync_peers"):
            sync_res = analytics_mod.sync_with_peers()
        atlas = build_atlas(include_analytics=True, days=days, host_filter=host)
        ana_compact = dict(atlas["analytics"])
        ana_compact["topSkills"] = ana_compact.get("topSkills", [])[:top_n]
        ana_compact["topMcpTools"] = ana_compact.get("topMcpTools", [])[:top_n]
        text_payload = {"analytics": ana_compact, "peerSyncResult": sync_res}
        return {
            "content": [{"type": "text", "text": json.dumps(text_payload, indent=2, ensure_ascii=False)}],
            "structuredContent": {"atlas": atlas, "analytics": ana_compact, "peerSyncResult": sync_res},
        }

    days = int(args.get("days", 0) or 0)
    host = str(args.get("host") or "all").strip()
    atlas = build_atlas(include_analytics=True, days=days, host_filter=host)

    if name == "open_command_deck":
        fq = (args.get("filter_query") or "").strip()
        if fq:
            atlas["initialFilterQuery"] = fq
        tab = (args.get("tab") or "").strip()
        if tab:
            atlas["initialTab"] = tab
        subtab = (args.get("subtab") or "").strip()
        if subtab:
            atlas["initialSubtab"] = subtab
        st = atlas["stats"]
        asum = (atlas.get("analytics") or {}).get("summary") or {}
        dsum = (atlas.get("dictationAudit") or {}).get("summary") or {}
        summary = (
            f"Command Deck v2.2 ready: {st['pluginCount']} plugins, "
            f"{st['skillCount'] + st['coreModeCount']} slash commands/skills, "
            f"{st['mcpServerCount']} MCP servers ({st['mcpToolCount']} tools), "
            f"{st['agentCount']} specialist agents, {st['ruleCount']} rules (~{st['ruleEstTokens']} tok/turn), {st['hookCount']} hooks. "
            f"Live analytics: {asum.get('totalSkillUses', 0)} skill runs ({asum.get('autoTriggerPct', 0)}% automatic), "
            f"{asum.get('totalModeUses', 0)} core mode runs, {asum.get('totalMcpCalls', 0)} MCP tool calls across {asum.get('activeSessions', 0)} active sessions. "
            f"Hex Dictation Audit: Health {dsum.get('healthScore', 0)}/100, Parity {dsum.get('parityPct', 100)}%, {dsum.get('vocabCount', 0)} vocab terms."
        )
        if fq:
            summary += f" Initial filter: '{fq}'."
        if tab:
            summary += f" Initial tab: '{tab}'."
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
                    "serverInfo": {"name": "command-deck-atlas", "version": "2.1.0"},
                    "instructions": "Live searchable Command Deck & Capability Atlas with command/skill usage analytics, actionable rule/hook auditing, iconography, and natural-language auto-routing.",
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
                            "description": "Interactive visual directory with live usage analytics, official & bespoke icons, actionable rule/hook auditing, and natural-language auto-routing.",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": APP_UI_META,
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
                                "_meta": APP_UI_META,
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


def run_cli(query: str, show_analytics: bool = False) -> None:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    atlas = build_atlas(include_analytics=True)
    st = atlas["stats"]
    ana = atlas.get("analytics") or {}
    asum = ana.get("summary") or {}
    print(
        f"=== Antigravity Command Deck v2.1 ({st['pluginCount']} plugins · "
        f"{st['skillCount'] + st['coreModeCount']} commands · {st['mcpServerCount']} MCP servers · "
        f"{st['mcpToolCount']} tools | {asum.get('totalSkillUses', 0)} skill runs · {asum.get('totalMcpCalls', 0)} MCP calls) ==="
    )
    if show_analytics:
        print(f"\n[Summary] Active sessions: {asum.get('activeSessions', 0)} | Auto-triggered: {asum.get('autoTriggerPct', 0)}% | Coverage: {asum.get('usedInstalledSkills', 0)}/{asum.get('totalInstalledSkills', 0)} skills")
        print("\n[Top Skills]")
        for s in (ana.get("topSkills") or [])[:15]:
            print(f"  {s['slash']:<26} {s['total']:>4}x  (explicit:{s['explicit']:>2} auto:{s['auto']:>2} routed:{s['autoRouted']:>2})  [{s['plugin']}]")
        print("\n[Top Core Modes]")
        for m in (ana.get("topModes") or [])[:10]:
            print(f"  {m['slash']:<26} {m['total']:>4}x  ({m['sessions']} sessions)")
        print("\n[Top MCP Tools]")
        for t in (ana.get("topMcpTools") or [])[:10]:
            print(f"  {t['id']:<44} {t['total']:>5}x")
        return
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
            u = (s.get("usage") or {}).get("total", 0)
            print(f"  {s['slash']:<28} ({u:>3}x · {s['plugin']}) {s['description'][:85]}")
    if res["mcp_tools"]:
        print("\n[MCP Tools]")
        for t in res["mcp_tools"]:
            print(f"  {t['server']}/{t['tool']:<26} ({t.get('uses', 0):>4}x) {t['summary'][:80]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", nargs="?", const="", default=None, help="Run terminal search or print exhaustive playbook")
    parser.add_argument("--analytics", action="store_true", help="Print live command & skill usage analytics in terminal")
    ns = parser.parse_args()
    if ns.analytics:
        run_cli("", show_analytics=True)
    elif ns.cli is not None:
        run_cli(ns.cli)
    else:
        serve_stdio()
