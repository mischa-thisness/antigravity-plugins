#!/usr/bin/env python3
"""
Command Deck Analytics & Auto-Routing Engine.
- Incrementally indexes Antigravity transcripts (app, cli, ide) into a local SQLite DB
  using byte-offset tracking and fast pre-filtering (~0.3s cold scan, <10ms warm refresh).
- Tracks explicit /slash commands, agent auto-invoked skills, Command Deck auto-routed
  skills, core modes, MCP tools (eager + lazy), subagents, and plugin rollups.
- Supports lossless bidirectional peer sync across Tailscale Peer Mesh (win-host <-> mac-host),
  deduplicating cloud-synced conversations by (conversation_id, step_index, call_seq, kind, name).
- Manages configurable natural-language Auto-Routing rules persisted in
  ~/.config/command-deck/auto_routes.json.
Pure Python 3.9+ stdlib — zero external dependencies.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import socket
import sqlite3
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import deck_files

GEMINI_ROOT = Path(os.path.expanduser("~/.gemini"))
CONFIG_ROOT = GEMINI_ROOT / "config"
PLUGINS_ROOT = CONFIG_ROOT / "plugins"
BUILTIN_ROOT = GEMINI_ROOT / "antigravity" / "builtin"
MCP_CACHE_ROOT = GEMINI_ROOT / "antigravity" / "mcp"

DATA_DIR = Path(os.environ.get("COMMAND_DECK_DATA_DIR", os.path.expanduser("~/.config/command-deck")))
ANALYTICS_DB = DATA_DIR / "analytics.db"
AUTO_ROUTES_FILE = DATA_DIR / "auto_routes.json"
HOOK_STATE_FILE = DATA_DIR / "hook_state.json"

MESH_DIR = Path.home() / ".config" / "antigravity-mesh"
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"

CORE_MODE_SLUGS = {
    "plan",
    "grill-me",
    "goal",
    "boost",
    "swarm",
    "teamwork",
    "btw",
    "browser",
    "automation",
    "learn",
    "compact",
    "schedule",
}

TRANSCRIPT_ROOTS = [
    ("app", GEMINI_ROOT / "antigravity" / "brain"),
    ("cli", GEMINI_ROOT / "antigravity-cli" / "brain"),
    ("ide", GEMINI_ROOT / "antigravity-ide" / "brain"),
]

# Precompiled regexes for transcript parsing
_SLASH_META_RE = re.compile(
    r"(/([a-z][a-z0-9_-]{1,45})) is a \[Slash Command\]:\s*([\s\S]{0,700}?)(?=\n/[a-z][a-z0-9_-]{1,45} is a \[Slash Command\]:|</ADDITIONAL_METADATA>|$)"
)
_USER_REQ_RE = re.compile(r"<USER_REQUEST>([\s\S]*?)</USER_REQUEST>")
_INLINE_SLASH_RE = re.compile(r"(?:^|[\s(])/([a-z][a-z0-9_-]{1,45})(?=$|[\s,.;:!?)\]])")
_SKILL_TAG_NAME_RE = re.compile(r'use the "([^"]+)" skill')
_SKILL_PATH_RE = re.compile(r"skills[/\\]([^/\\\r\n]+)[/\\]SKILL\.md", re.IGNORECASE)
_AUTOROUTER_TAG_RE = re.compile(r'\[Command Deck Auto-Router\][^\n]*?skill "([^"]+)"')


# Default natural-language auto-routing rules (high precision, low noise).
# Users can toggle, edit, add, or test any rule right inside Command Deck -> Auto-Routing.
DEFAULT_AUTO_ROUTES: List[Dict[str, Any]] = [
    {
        "id": "wrap-session",
        "skill": "wrap",
        "label": "Session Closeout & Cortex Sync",
        "enabled": True,
        "max_prompt_chars": 260,
        "patterns": [
            r"\b(?:let'?s\s+)?wrap\s+(?:this|it|things|everything)?\s*up\b",
            r"\bready\s+to\s+wrap(?:\s+up)?\b",
            r"\bclose\s+out\s+(?:this|the)\s+(?:session|chat|conversation)\b",
            r"\barchive\s+(?:this|the)\s+(?:session|chat|conversation)\b",
            r"\bwrap\s+up\s+(?:this|the)\s+(?:session|chat|conversation)\b",
        ],
        "examples": ["wrap this up", "let's wrap up", "close out this session"],
        "notes": "Runs the 5-step /wrap closeout (Git repo & changelog audit/commit/push + Cortex memory_store/KG/artifacts + Dream/Obsidian Vault + peer sync + sidebar archive) automatically.",
    },
    {
        "id": "handoff-session",
        "skill": "handoff",
        "label": "Session Handoff, Side-Quest & Cross-Project Relay",
        "enabled": True,
        "max_prompt_chars": 360,
        "patterns": [
            r"\bhand\s*(?:this|it)?\s*off\s+to\s+(?:a\s+)?(?:new|fresh|next)\s+(?:session|chat|conversation|thread|wave)\b",
            r"\b(?:create|write|build|launch|start)\s+(?:a\s+)?handoff\s+(?:packet|session|conversation|chat)\b",
            r"\bpush\s+(?:this|the\s+next)\s+(?:wave|phase|step)\s+to\s+(?:a\s+)?(?:new|fresh)\s+(?:session|chat|conversation)\b",
            r"\bspin\s*off\s+(?:a\s+)?(?:separate|new|parallel)?\s*(?:side[- ]?quest|chat|conversation|session)\b",
            r"\brelay\s+(?:this|the\s+next\s+wave)\s+to\s+(?:another\s+project|the\s+\S+\s+project)\b",
            r"\bdrain\s+(?:the\s+)?(?:morning\s+)?triage\s+queue\b",
        ],
        "examples": [
            "hand this off to a new session",
            "spin off a side-quest conversation for the audio bug",
            "drain the triage queue",
        ],
        "notes": "Writes a structured handoff.md packet (with git ground truth & Dead Ends) and launches a new Antigravity conversation preserving the exact current session model.",
    },
    {
        "id": "catch-up-thread",
        "skill": "catch-up",
        "label": "Idle Thread Catch-Up & Triage",
        "enabled": True,
        "max_prompt_chars": 260,
        "patterns": [
            r"\bcatch\s+(?:me\s+)?up\b(?!\s+on\s+(?:my\s+)?(?:emails?|gmail|fastmail|inbox|texts?|messages?|sms|calendar|news|x|twitter)\b)",
            r"\bwhere\s+did\s+(?:we|i)\s+leave\s+off\b",
            r"\bis\s+this\s+(?:thread|chat|conversation|branch|work)\s+still\s+(?:needed|relevant|valid)\b",
            r"\bresume\s+this\s+(?:old|idle|stale)\s+(?:thread|chat|conversation)\b",
        ],
        "examples": [
            "catch me up",
            "catch up",
            "where did we leave off",
        ],
        "notes": "Runs single-call multi-source preflight (git drift, newer sibling chats, Cortex, optional PRs) and classifies into DROP + archive, CONTINUE + 15-second ELI5, or CONTINUE + /handoff.",
    },
    {
        "id": "command-deck-atlas",
        "skill": "atlas",
        "label": "Command Deck & Skill Analytics",
        "enabled": True,
        "max_prompt_chars": 320,
        "patterns": [
            r"\b(?:open|show|launch)\s+(?:the\s+)?command\s+deck\b",
            r"\bcommand\s+deck\s+analytics\b",
            r"\b(?:show|open|list|audit|check)\s+(?:all\s+)?(?:my\s+)?(?:keyboard\s+)?shortcuts?\b",
            r"\bshortcut\s+(?:atlas|conflicts?|cheat\s*sheet|map|history|tab)\b",
            r"\bkeysight\b",
            r"\bwhat\s+(?:does|is)\s+(?:f1[3-6]|triangle|square|super\s*\+\s*\w+)\s+(?:do|bound\s+to)\b",
            r"\b(?:hex\s+)?(?:dictation|speech[- ]to[- ]text|stt)\s+(?:audit|parity|optimization)\b",
            r"\b(?:optimize|audit)\s+(?:my\s+)?hex\s+(?:dictation|speech[- ]to[- ]text|vocabulary|replacements)\b",
            r"\baudit\s+(?:my|all\s+of\s+my)\s+prompts\b",
            r"\b(?:token\s+burn|token\s+usage|token\s+analytics|how\s+many\s+tokens)\b",
            r"\bwhat\s+(?:skills|commands|plugins|tools)\s+do\s+(?:i|we)\s+have\b",
            r"\bhow\s+(?:often|many\s+times)\s+(?:do\s+i|have\s+i)\s+use\b",
        ],
        "examples": ["open the command deck", "show my token burn", "run a dictation audit", "what skills do I have"],
        "notes": "Opens Command Deck (including Usage Analytics, Token Burn, and Dictation & Prompt Audit) or searches across all installed capabilities.",
    },
    {
        "id": "keychron-hardware",
        "skill": "keychron",
        "label": "Keychron Q12 HE Keyboard & M7 8K Mouse Control",
        "enabled": True,
        "max_prompt_chars": 360,
        "patterns": [
            r"\bkeychron\b",
            r"\bq12\s*he\b",
            r"\bultra[- ]?link\s*8k\b",
            r"\bmouse\s+(?:dpi|polling\s*rate|lift[- ]?off|lod|motion\s+sync|angle\s+snap|ripple\s+control|debounce|firmware)\b",
            r"\b(?:change|set|check|audit|tune)\s+(?:my\s+)?(?:mouse|keyboard)\s+(?:dpi|polling|settings|macros?|keymap|layers?)\b",
        ],
        "examples": ["check my keychron settings", "set mouse polling rate to 2000Hz", "dump Q12 HE layer 2", "benchmark my USB mouse hub"],
        "notes": "Controls Keychron Q12 HE (direct VIA v12 raw HID) and Keychron M7 8K / Ultra-Link 8K (DPI, polling rate, LOD, sensor toggles, launcher) via Command Deck's atlas_keychron tool.",
    },
    {
        "id": "sync-repos",
        "skill": "sync-repos",
        "label": "Sync All GitHub Repos Across Peers",
        "enabled": True,
        "max_prompt_chars": 320,
        "patterns": [
            r"\bsync\s+(?:all\s+)?(?:my\s+)?(?:github\s+)?repos(?:itories)?\b",
            r"\bpull\s+all\s+(?:my\s+)?(?:github\s+)?repos(?:itories)?\b",
        ],
        "examples": ["sync all my repos", "pull all my github repos"],
        "notes": "Fetches and fast-forward pulls your repos across win-host and mac-host.",
    },
    {
        "id": "life-os-briefing",
        "skill": "life-os",
        "label": "Life OS Briefing & Real-Life Command Center",
        "enabled": True,
        "max_prompt_chars": 360,
        "patterns": [
            r"\blife\s*os\b",
            r"\blife\s+briefing\b",
            r"\breal[- ]life\s+(?:to-?dos?|tasks?|deadlines?|command\s+center)\b",
        ],
        "examples": ["give me a life briefing", "sync my life os"],
        "notes": "Opens or syncs your cross-platform Life OS real-life command center.",
    },
    {
        "id": "cortex",
        "skill": "memory",
        "label": "Cortex & Standing Intents",
        "enabled": True,
        "max_prompt_chars": 360,
        "patterns": [
            r"\bopen\s+(?:the\s+)?cortex(?:\s+hub)?\b",
            r"\b(?:show|check|list|update)\s+(?:my\s+)?standing\s+intents\b",
            r"\b(?:save|store|add)\s+(?:this|that)\s+(?:to|in)\s+cortex\b",
            r"\bsearch\s+(?:my\s+)?cortex(?:\s+memory)?\b",
        ],
        "examples": ["open cortex", "check my standing intents", "save this to cortex"],
        "notes": "Manages persistent Cortex memory, Knowledge Graph, Standing Intents, and SOUL/USER docs.",
    },
    {
        "id": "evolve-sessions",
        "skill": "evolve",
        "label": "Mine Past Sessions & Self-Improve",
        "enabled": True,
        "max_prompt_chars": 360,
        "patterns": [
            r"\bmine\s+(?:my\s+)?(?:recent|past)\s+(?:sessions|transcripts)\b",
            r"\bself[- ]improv(?:e|ement)\s+from\s+(?:past|recent)\s+sessions\b",
            r"\breflect\s+and\s+level\s+up\b",
        ],
        "examples": ["mine my recent sessions for lessons", "reflect and level up"],
        "notes": "Runs Nous-Hermes-style transcript mining into Cortex memories and reusable skills.",
    },
    {
        "id": "routine-teach",
        "skill": "routine",
        "label": "Save / Replay Reusable Routine",
        "enabled": True,
        "max_prompt_chars": 360,
        "patterns": [
            r"\bsave\s+(?:this|that)\s+(?:workflow\s+)?as\s+a\s+routine\b",
            r"\bturn\s+(?:this|that)\s+into\s+a\s+(?:reusable\s+)?routine\b",
            r"\bteach\s+(?:you\s+)?a\s+(?:new\s+)?routine\b",
        ],
        "examples": ["save this as a routine", "turn this into a reusable routine"],
        "notes": "Captures a completed workflow into the parameterized Routines Registry.",
    },
    {
        "id": "executive-council",
        "skill": "council",
        "label": "Adversarial Executive Council & Decision Ledger",
        "enabled": True,
        "max_prompt_chars": 400,
        "patterns": [
            r"\b(?:convene|run|call)\s+(?:the\s+|an?\s+)?(?:executive\s+|deep\s+|swarm\s+)?council\b",
            r"\b(?:3|5)[- ]agent\s+(?:council|debate)\b",
            r"\b(?:open|show)\s+(?:the\s+)?(?:council|decision)\s+ledger\b",
        ],
        "examples": ["convene the council on this architecture", "run a swarm council", "open the decision ledger"],
        "notes": "Launches the dedicated Executive Council (5 core + specialist seats, Blind R1 -> Cross-Exam R2, Deep Research, Swarm War Room) and opens the tactical Decision Ledger HUD.",
    },
    {
        "id": "proactive-heartbeat",
        "skill": "heartbeat",
        "label": "Proactive Heartbeat Audit",
        "enabled": True,
        "max_prompt_chars": 300,
        "patterns": [
            r"\brun\s+(?:a\s+)?(?:proactive\s+)?heartbeat(?:\s+(?:audit|check))?\b",
            r"\bproactive\s+(?:health|watchlist)\s+check\b",
        ],
        "examples": ["run a heartbeat check", "proactive health check"],
        "notes": "Runs the OpenClaw-style proactive Heartbeat audit across Standing Intents and system health.",
    },
    {
        "id": "home-network-audit",
        "skill": "weekly-home-network-audit",
        "label": "Weekly Home Network & DFIR Audit",
        "enabled": True,
        "max_prompt_chars": 360,
        "patterns": [
            r"\b(?:home\s+)?network\s+(?:security\s+|dfir\s+)?audit\b",
            r"\bweekly\s+(?:home\s+)?network\s+(?:audit|check|scan)\b",
        ],
        "examples": ["run a home network audit", "weekly network audit"],
        "notes": "Runs the dual-vantage (mac-host + win-host) defensive LAN/Wi-Fi/Tailscale audit.",
    },
    {
        "id": "deep-research-auto",
        "skill": "deep-research",
        "label": "Deep Research & Evidence Ledger",
        "enabled": True,
        "max_prompt_chars": 500,
        "patterns": [
            r"\b(?:do|run|start|conduct|perform)\s+(?:a\s+)?(?:quick\s+|deep\s+|swarm\s+)?deep\s+research\b",
            r"\b(?:open|show)\s+(?:the\s+)?(?:research|evidence)\s+ledger\b",
        ],
        "examples": ["do deep research on local ecology sensors", "run deep research on X", "open the research ledger"],
        "notes": "Launches the dedicated subscription-only Deep Research plugin (3 tiers, primary-source tool routing, Disconfirmation Skeptic, anti-laundering audit) and opens the tactical Research Ledger HUD.",
    },
    {
        "id": "cloud-hub-auto",
        "skill": "cloud-hub",
        "label": "Colab & GCloud Mission Control",
        "enabled": True,
        "max_prompt_chars": 360,
        "patterns": [
            r"\b(?:open|show|check)\s+(?:my\s+)?(?:cloud\s+hub|colab\s+(?:credits|sessions|gpus?|runway))\b",
            r"\bcloud\s+credits\b",
        ],
        "examples": ["check my colab credits", "open cloud hub"],
        "notes": "Opens Colab & GCloud Mission Control or checks live CU + GCP credit runway.",
    },
    # --- Evicted-from-context-budget rescue routes! ---
    {
        "id": "mesh-messaging",
        "skill": "messages",
        "label": "Messages Mesh (4-Device SMS/MMS/RCS)",
        "enabled": True,
        "max_prompt_chars": 450,
        "patterns": [
            r"\b(?:messages[\s-]?mesh|messagesd|beeper)\b",
            r"\b(?:check|read|search|send|reply|draft)\s+(?:my\s+)?(?:rcs|sms|mms|texts?|text\s+messages?)\b",
            r"\b(?:2fa|otp|verification)\s+code\b",
        ],
        "examples": ["check my text messages", "grab the latest 2FA verification code"],
        "notes": "Routes SMS/MMS/RCS and 2FA OTP text queries to Cortex's unified messages skill (cortex_vault).",
    },
    {
        "id": "sonos-beam-control",
        "skill": "sonos",
        "label": "Sonos Beam Gen 2 Local Control (Rescued)",
        "enabled": True,
        "max_prompt_chars": 400,
        "patterns": [
            r"\bsonos\b",
            r"\bbeam\s+(?:gen\s*2|volume|eq|night\s+mode|speech\s+enhancement|playback)\b",
        ],
        "examples": ["set Sonos volume to 30", "turn on Sonos night mode"],
        "notes": "Rescues the evicted `sonos` skill for zero-cloud local UPnP control.",
    },
    {
        "id": "tailscale-admin-auto",
        "skill": "tailscale",
        "label": "Tailscale Tailnet Admin (Rescued)",
        "enabled": True,
        "max_prompt_chars": 400,
        "patterns": [
            r"\btailnet\b",
            r"\btailscale\s+(?:devices|nodes|dns|acls?|exit\s+node|keys|status|admin)\b",
        ],
        "examples": ["list my tailnet devices", "check tailscale DNS settings"],
        "notes": "Rescues the evicted `tailscale` skill for Tailscale Admin API & local control.",
    },
    {
        "id": "pixel-control-auto",
        "skill": "pixel-control",
        "label": "Pixel 10 Pro XL Sovereign Control (Rescued)",
        "enabled": True,
        "max_prompt_chars": 420,
        "patterns": [
            r"\b(?:my\s+)?pixel(?:\s+10|\s+phone)?\s+(?:screen|notifications?|sms|clipboard|adb|scrcpy|mirror|battery|wifi|apps?)\b",
            r"\bmirror\s+(?:my\s+)?(?:pixel|phone)\b",
            r"\bscrcpy\b",
        ],
        "examples": ["mirror my Pixel", "check my Pixel notifications"],
        "notes": "Rescues the evicted `pixel-control` skill (ADB/scrcpy/Tasker/UI tree).",
    },
    {
        "id": "privacy-sweep-auto",
        "skill": "privacy-sweep",
        "label": "Life OS Privacy Command Center & Data Broker Sweep",
        "enabled": True,
        "max_prompt_chars": 420,
        "patterns": [
            r"\bprivacy\s+(?:sweep|hub|command\s+center|cases?|dashboard|audit)\b",
            r"\b(?:ccpa|cpra|fcra|fdcpa)\s+(?:case|request|deletion|notice|dispute)\b",
            r"\bdata\s+broker\s+(?:deletion|opt[- ]?out|removal|sweep)\b",
        ],
        "examples": ["open privacy command center", "run a data broker deletion sweep"],
        "notes": "Triggers the `privacy-sweep` skill inside Life OS Privacy Command Center (`life-os_hub`).",
    },
    {
        "id": "peer-mesh-auto",
        "skill": "peer-mesh",
        "label": "Peer Mesh Cross-Machine Orchestration (Rescued)",
        "enabled": True,
        "max_prompt_chars": 420,
        "patterns": [
            r"\bpeer\s+mesh\b",
            r"\bmesh\s+monitor\b",
            r"\b(?:run|check|exec|sync)\s+(?:this\s+|that\s+)?on\s+(?:mac-host|linux-arm-host|win-host|linux-x86-host|homelab-host|linux-host)\b",
        ],
        "examples": ["check peer mesh status", "run this on mac-host"],
        "notes": "Rescues the evicted `peer-mesh` skill for mac-host <-> win-host orchestration.",
    },
    {
        "id": "gcalendar-auto",
        "skill": "gcalendar",
        "label": "Google Calendar (Rescued)",
        "enabled": True,
        "max_prompt_chars": 380,
        "patterns": [
            r"\bgoogle\s+calendar\b",
            r"\bwhat(?:'s|\s+is)\s+on\s+my\s+calendar\b",
            r"\b(?:check|add|create|schedule)\s+(?:an?\s+)?(?:calendar\s+event|meeting\s+on\s+my\s+calendar)\b",
        ],
        "examples": ["what's on my calendar today", "check my Google Calendar"],
        "notes": "Rescues the evicted `gcalendar` skill.",
    },
    {
        "id": "gdrive-auto",
        "skill": "gdrive",
        "label": "Google Drive (Rescued)",
        "enabled": True,
        "max_prompt_chars": 380,
        "patterns": [
            r"\b(?:google\s+drive|gdrive)\b",
        ],
        "examples": ["search my Google Drive for tax forms"],
        "notes": "Rescues the evicted `gdrive` skill.",
    },
    {
        "id": "fastmail-auto",
        "skill": "fastmail",
        "label": "Fastmail JMAP (example.com)",
        "enabled": True,
        "max_prompt_chars": 380,
        "patterns": [
            r"\bfastmail\b",
            r"\bexample\.com\s+(?:email|mail|inbox)\b",
        ],
        "examples": ["check my Fastmail inbox"],
        "notes": "Routes Fastmail / example.com mail tasks directly to Cortex's unified Fastmail JMAP skill (cortex_vault).",
    },
    {
        "id": "keep-notes-auto",
        "skill": "keep",
        "label": "Google Keep Notes & Checklists",
        "enabled": True,
        "max_prompt_chars": 380,
        "patterns": [
            r"\bgoogle\s+keep\b",
            r"\b(?:save|add|check|search)\s+(?:a\s+|my\s+)?keep\s+(?:note|checklist|list)\b",
        ],
        "examples": ["save a Google Keep note", "check my Keep checklist"],
        "notes": "Routes Google Keep tasks directly to the headless keep-bridge MCP skill.",
    },
    {
        "id": "google-photos-auto",
        "skill": "google-photos",
        "label": "Google Photos Sovereign Vault",
        "enabled": True,
        "max_prompt_chars": 380,
        "patterns": [
            r"\bgoogle\s+photos\b",
            r"\b(?:search|find)\s+(?:my\s+)?photos\s+(?:of|from)\b",
        ],
        "examples": ["search my Google Photos for sunsets"],
        "notes": "Routes photo search / EXIF / original download tasks to google-photos.",
    },
    {
        "id": "grokbot-bridge-auto",
        "skill": "grokbot-bridge",
        "label": "Grok Bot Sovereign Bridge",
        "enabled": True,
        "max_prompt_chars": 380,
        "patterns": [
            r"\bgrok\s*bot\b",
        ],
        "examples": ["check Grok Bot status", "send this to Grok Bot"],
        "notes": "Routes Grok Bot bridge/webhook/CLI tasks to grokbot-bridge.",
    },
    {
        "id": "lean-audit-auto",
        "skill": "lean-audit",
        "label": "PhysProof Lean 4 Epistemic Audit",
        "enabled": True,
        "max_prompt_chars": 400,
        "patterns": [
            r"\blean\s+(?:epistemic\s+)?audit\b",
            r"\baudit\s+(?:this|the)\s+lean\s*(?:4)?\s+(?:file|proof|diff)\b",
        ],
        "examples": ["run a Lean epistemic audit on this proof"],
        "notes": "Invokes the PhysProof Lean 4 epistemic auditor workflow.",
    },
    {
        "id": "op-bot-auto",
        "skill": "op-bot",
        "label": "1Password Bot Vault CLI",
        "enabled": True,
        "max_prompt_chars": 400,
        "patterns": [
            r"\bop-bot\b",
            r"\b1password\s+(?:bot\s+vault|cli|secret|credential|password|login)\b",
            r"\bbot\s+vault\b",
        ],
        "examples": ["save this credential in 1Password Bot vault"],
        "notes": "Routes 1Password Bot vault operations to op-bot.",
    },
    {
        "id": "browser-login-autofill",
        "skill": "browser-login",
        "label": "1Password Built-In Browser Login & Form Filler",
        "enabled": True,
        "max_prompt_chars": 450,
        "patterns": [
            r"\b(?:log|sign)\s*(?:me\s+)?in(?:to)?\s+(?:to\s+|into\s+)?(?:my\s+)?(?:https?://\S+|[a-z0-9.-]+\.[a-z]{2,}|portal|account)\b",
            r"\b(?:auto[- ]?fill|fill\s+out)\s+(?:this|the|that|my)\s+(?:web\s+|online\s+|portal\s+|login\s+|signup\s+|registration\s+)?form\b",
            r"\buse\s+(?:my\s+)?1password\s+(?:credentials?|login|bot\s+vault)\s+to\s+(?:log|sign)\s*in\b",
            r"\bbrowser[- ]login\b",
        ],
        "examples": [
            "log into portal.example.com using 1Password",
            "fill out this online form for me",
            "sign me into my account in the built-in browser",
        ],
        "notes": "Runs zero-leak 1Password Bot vault lookup, live TOTP, Identity staging, and cleanup via op-bot/scripts/browser_vault.py.",
    },
    {
        "id": "hex-annotate-capture",
        "skill": "hex-annotate",
        "label": "Hex Annotate Screen & Voice Captures",
        "enabled": True,
        "max_prompt_chars": 0,
        "patterns": [
            r"\.hexannotation\b",
            r"\.scrawl\b",
            r"\[(?:hex-annotate|scrawl)\b",
            r"\bhex\s+annotat(?:e|ion|ions)\b",
            r"\bhex\s+captures?\b",
            r"\bcontact-sheet\.png\b",
            r"\b(?:look\s+at|check|inspect|read|open|review|see|fix|from)\s+(?:my|this|that|the\s+latest|the\s+last|the\s+recent|latest|last|recent)\s+(?:hex\s+)?captures?\b",
            r"\bwhat\s+i\s+just\s+(?:recorded|annotated|drew|circled|marked)\b",
        ],
        "examples": [
            "[hex-annotate 1792933491953] fix this button",
            "look at my capture",
            "check my latest hex capture",
            "fix what I just circled",
            "inspect 1792933491953.hexannotation",
        ],
        "notes": "Triggers hex-annotate on .hexannotation/.scrawl bundles, [hex-annotate] headers, contact-sheet.png, and voice/screen annotation capture phrases (no max_prompt_chars cap so full pasted Hex summaries always match).",
    },
]


HOST_ALIASES: Dict[str, str] = {
    "linux-arm-host": "linux-arm-host",
    "linux-x86-host": "linux-x86-host",
}


def canonicalize_host(host: str) -> str:
    h = (host or "").strip()
    if not h:
        return ""
    return HOST_ALIASES.get(h.lower(), h)


def get_host_name() -> str:
    try:
        if PEERS_FILE.is_file():
            data = json.loads(PEERS_FILE.read_text(encoding="utf-8", errors="replace"))
            self_name = str(data.get("self") or "").strip()
            if self_name:
                return canonicalize_host(self_name)
    except Exception:
        pass
    return canonicalize_host(socket.gethostname().split(".")[0].lower())


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_db(db_path: Path = ANALYTICS_DB, busy_ms: int = 10000) -> sqlite3.Connection:
    deck_files.prepare_private_db(db_path)
    conn = sqlite3.connect(str(db_path), timeout=busy_ms / 1000)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={int(busy_ms)}")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS indexed_files (
            file_path TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            host TEXT NOT NULL,
            surface TEXT NOT NULL DEFAULT 'app',
            mtime_ns INTEGER NOT NULL DEFAULT 0,
            file_size INTEGER NOT NULL DEFAULT 0,
            byte_offset INTEGER NOT NULL DEFAULT 0,
            last_turn_step INTEGER NOT NULL DEFAULT -1,
            last_turn_seen_json TEXT NOT NULL DEFAULT '[]',
            last_turn_autorouted_json TEXT NOT NULL DEFAULT '[]',
            first_ts TEXT NOT NULL DEFAULT '',
            last_ts TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS usage_events (
            conversation_id TEXT NOT NULL,
            step_index INTEGER NOT NULL,
            call_seq INTEGER NOT NULL DEFAULT 0,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            trigger_mode TEXT NOT NULL DEFAULT 'auto',
            host TEXT NOT NULL DEFAULT '',
            surface TEXT NOT NULL DEFAULT 'app',
            ts TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (conversation_id, step_index, call_seq, kind, name)
        );

        CREATE INDEX IF NOT EXISTS idx_usage_kind_name ON usage_events(kind, name);
        CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage_events(ts);
        CREATE INDEX IF NOT EXISTS idx_usage_host ON usage_events(host);

        CREATE TABLE IF NOT EXISTS auto_route_hits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            prompt_hash TEXT NOT NULL,
            rule_id TEXT NOT NULL,
            skill_name TEXT NOT NULL,
            host TEXT NOT NULL DEFAULT '',
            ts TEXT NOT NULL DEFAULT '',
            followed_through INTEGER NOT NULL DEFAULT 0,
            UNIQUE(conversation_id, prompt_hash, skill_name)
        );

        CREATE TABLE IF NOT EXISTS peer_sync_meta (
            peer TEXT PRIMARY KEY,
            last_sync_at TEXT NOT NULL DEFAULT '',
            imported_events INTEGER NOT NULL DEFAULT 0,
            exported_events INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'ok',
            error TEXT NOT NULL DEFAULT ''
        );
        """
    )
    # Safe additive migration for existing analytics.db files
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(auto_route_hits)").fetchall()}
        if "followed_through" not in cols:
            conn.execute("ALTER TABLE auto_route_hits ADD COLUMN followed_through INTEGER NOT NULL DEFAULT 0")
    except Exception:
        pass
    conn.commit()
    return conn


def _parse_frontmatter_name(md_text: str) -> str:
    if not md_text.startswith("---"):
        return ""
    parts = md_text.split("---", 2)
    if len(parts) < 3:
        return ""
    for line in parts[1].splitlines():
        m = re.match(r"^name\s*:\s*(.+)$", line.strip())
        if m:
            return m.group(1).strip().strip("\"'")
    return ""


def build_name_maps(atlas: Optional[dict] = None) -> dict:
    """Build fast lookup maps to canonicalize skill paths/folders and eager MCP tool names."""
    skill_path_map: Dict[str, str] = {}
    skill_folder_map: Dict[str, str] = {}
    known_skills: Set[str] = set()
    mcp_servers: List[str] = []
    skill_to_plugin: Dict[str, str] = {}
    mcp_server_to_plugin: Dict[str, str] = {}
    agent_to_plugin: Dict[str, str] = {}

    if atlas:
        for s in atlas.get("skills") or []:
            sname = s["name"]
            known_skills.add(sname)
            skill_to_plugin[sname] = s.get("plugin", "")
            p = str(s.get("path") or "").replace("\\", "/").lower()
            if p:
                idx = p.rfind("/skills/")
                if idx != -1:
                    skill_path_map[p[idx + 1 :]] = sname
                parent_dir = Path(p).parent.name
                if parent_dir and parent_dir != "skills":
                    skill_folder_map[parent_dir.lower()] = sname
                    skill_folder_map[parent_dir.lower().replace("_", "-")] = sname
                    skill_folder_map[parent_dir.lower().replace("-", "_")] = sname
            skill_folder_map[sname.lower()] = sname
            skill_folder_map[sname.lower().replace("-", "_")] = sname

        for srv in atlas.get("mcpServers") or []:
            sr = srv["server"]
            mcp_servers.append(sr)
            mcp_server_to_plugin[sr] = sr.split("_", 1)[0]

        for a in atlas.get("agents") or []:
            agent_to_plugin[a["name"]] = a.get("plugin", "")
    else:
        # Lightweight standalone scan (used by CLI / hooks without importing full atlas UI)
        roots: List[Tuple[str, Path]] = []
        if (BUILTIN_ROOT / "skills").exists():
            roots.extend(("builtin", sf) for sf in (BUILTIN_ROOT / "skills").glob("*/SKILL.md"))
        if (CONFIG_ROOT / "skills").exists():
            roots.extend(("user-skills", sf) for sf in (CONFIG_ROOT / "skills").glob("*/SKILL.md"))
        if PLUGINS_ROOT.exists():
            for pdir in PLUGINS_ROOT.iterdir():
                if pdir.is_dir():
                    if (pdir / "skills").exists():
                        roots.extend((pdir.name, sf) for sf in (pdir / "skills").glob("*/SKILL.md"))
                        roots.extend((pdir.name, sf) for sf in (pdir / "skills").glob("*/*/SKILL.md"))
                    if (pdir / "agents").exists():
                        for af in (pdir / "agents").glob("*.md"):
                            agent_to_plugin[af.stem] = pdir.name
        for b_agent in ("browser", "research", "image-generator", "self"):
            agent_to_plugin.setdefault(b_agent, "builtin")
        for pname, sf in roots:
            try:
                sname = _parse_frontmatter_name(sf.read_text(encoding="utf-8", errors="replace")[:1200]) or sf.parent.name
            except Exception:
                sname = sf.parent.name
            known_skills.add(sname)
            skill_to_plugin.setdefault(sname, pname)
            p = str(sf).replace("\\", "/").lower()
            idx = p.rfind("/skills/")
            if idx != -1:
                skill_path_map[p[idx + 1 :]] = sname
            parent = sf.parent.name.lower()
            skill_folder_map[parent] = sname
            skill_folder_map[parent.replace("_", "-")] = sname
            skill_folder_map[sname.lower()] = sname
            skill_folder_map[sname.lower().replace("-", "_")] = sname
        if MCP_CACHE_ROOT.exists():
            for srv_dir in MCP_CACHE_ROOT.iterdir():
                if srv_dir.is_dir():
                    mcp_servers.append(srv_dir.name)
                    mcp_server_to_plugin[srv_dir.name] = srv_dir.name.split("_", 1)[0]

    # Explicit known aliases (historic/renamed folders)
    alias_overrides = {
        "sonos-beam": "sonos",
        "antigravity_guide": "antigravity-guide",
        "generative_ui": "generative_ui",
        "native_swarm": "swarm",
        "literature_search_arxiv": "literature-search-arxiv",
        "literature_search_biorxiv": "literature-search-biorxiv",
        "literature_search_europepmc": "literature-search-europepmc",
        "literature_search_openalex": "literature-search-openalex",
        "clinical_trials_database": "clinical-trials-database",
        "openfda_database": "openfda-database",
        "pubmed_database": "pubmed-database",
    }
    for k, v in alias_overrides.items():
        if k not in skill_folder_map:
            skill_folder_map[k] = v

    # Sort MCP servers longest-first so prefix matching picks exact server name
    mcp_servers = sorted(set(mcp_servers), key=len, reverse=True)

    return {
        "skill_path_map": skill_path_map,
        "skill_folder_map": skill_folder_map,
        "known_skills": known_skills,
        "mcp_servers": mcp_servers,
        "skill_to_plugin": skill_to_plugin,
        "mcp_server_to_plugin": mcp_server_to_plugin,
        "agent_to_plugin": agent_to_plugin,
    }


def _canonicalize_skill(raw_name: str, raw_path: str, maps: dict) -> Tuple[str, str]:
    """Return (kind, canonical_name). kind is 'core_mode' or 'skill'."""
    p_norm = (raw_path or "").replace("\\\\", "/").replace("\\", "/").strip().strip('"').lower()
    if p_norm:
        idx = p_norm.rfind("/skills/")
        if idx != -1:
            suffix = p_norm[idx + 1 :]
            mapped = maps["skill_path_map"].get(suffix)
            if mapped:
                if mapped in ("swarm", "native_swarm"):
                    return ("core_mode", "/swarm")
                return ("skill", mapped)
        m = _SKILL_PATH_RE.search(p_norm)
        if m:
            folder = m.group(1).lower()
            if folder in ("native_swarm", "swarm"):
                return ("core_mode", "/swarm")
            mapped = maps["skill_folder_map"].get(folder) or maps["skill_folder_map"].get(folder.replace("_", "-"))
            if mapped:
                if mapped in ("swarm", "native_swarm"):
                    return ("core_mode", "/swarm")
                return ("skill", mapped)
            if not raw_name:
                raw_name = folder

    rn = (raw_name or "").strip().strip('"').lstrip("/").lower()
    if not rn:
        return ("", "")
    if rn in ("native_swarm", "swarm"):
        return ("core_mode", "/swarm")
    mapped = maps["skill_folder_map"].get(rn) or maps["skill_folder_map"].get(rn.replace("_", "-"))
    if mapped:
        if mapped in ("swarm", "native_swarm"):
            return ("core_mode", "/swarm")
        return ("skill", mapped)
    if rn in CORE_MODE_SLUGS:
        return ("core_mode", f"/{rn}")
    return ("skill", rn)


def _canonicalize_eager_mcp(tool_name: str, maps: dict) -> str:
    """Convert eager 'mcp_<server>_<tool>' to '<server>/<tool>'."""
    rest = tool_name[4:] if tool_name.startswith("mcp_") else tool_name
    for srv in maps["mcp_servers"]:
        prefix = srv + "_"
        if rest.startswith(prefix):
            return f"{srv}/{rest[len(prefix):]}"
    # Fallback: split on first underscore after hyphenated plugin/server prefix
    parts = rest.split("_")
    if len(parts) >= 3:
        return f"{parts[0]}_{parts[1]}/{'_'.join(parts[2:])}"
    if len(parts) == 2:
        return f"{parts[0]}/{parts[1]}"
    return rest


def _unquote_arg(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            return str(json.loads(s))
        except Exception:
            return s[1:-1]
    return s


def index_local_transcripts(atlas: Optional[dict] = None, db_path: Path = ANALYTICS_DB) -> dict:
    """Incrementally index all local transcript.jsonl files into SQLite."""
    t0 = time.perf_counter()
    conn = ensure_db(db_path)
    maps = build_name_maps(atlas)
    host = get_host_name()

    existing_rows = {
        r["file_path"]: dict(r)
        for r in conn.execute("SELECT * FROM indexed_files").fetchall()
    }

    # Load auto_route_hits by conversation so we can attribute auto_routed triggers accurately
    autoroute_by_conv: Dict[str, Set[str]] = defaultdict(set)
    try:
        for r in conn.execute("SELECT conversation_id, skill_name FROM auto_route_hits").fetchall():
            autoroute_by_conv[r["conversation_id"]].add(r["skill_name"])
    except Exception:
        pass

    files_checked = 0
    files_updated = 0
    events_added = 0
    now_iso = _utc_now_iso()

    for surface, root in TRANSCRIPT_ROOTS:
        if not root.exists():
            continue
        for tf in root.glob("*/.system_generated/logs/transcript.jsonl"):
            files_checked += 1
            try:
                st = tf.stat()
            except OSError:
                continue
            fpath = str(tf)
            fsize = st.st_size
            fmtime = st.st_mtime_ns
            conv_id = tf.parent.parent.parent.name

            prev = existing_rows.get(fpath)
            if prev and prev["file_size"] == fsize and prev["mtime_ns"] == fmtime:
                continue

            # Resume from byte_offset if file grew; restart from 0 if truncated or new
            if prev and fsize >= prev["file_size"] and prev["byte_offset"] <= fsize:
                offset = int(prev["byte_offset"])
                cur_turn_step = int(prev["last_turn_step"])
                try:
                    cur_turn_seen: Set[str] = set(json.loads(prev["last_turn_seen_json"] or "[]"))
                except Exception:
                    cur_turn_seen = set()
                try:
                    cur_turn_autorouted: Set[str] = set(json.loads(prev["last_turn_autorouted_json"] or "[]"))
                except Exception:
                    cur_turn_autorouted = set()
                first_ts = prev["first_ts"] or ""
                last_ts = prev["last_ts"] or ""
            else:
                offset = 0
                cur_turn_step = -1
                cur_turn_seen = set()
                cur_turn_autorouted = set()
                first_ts = ""
                last_ts = ""
                if prev:
                    conn.execute("DELETE FROM usage_events WHERE conversation_id = ? AND host = ? AND surface = ?", (conv_id, host, surface))

            batch_events: List[Tuple[str, int, int, str, str, str, str, str, str]] = []
            new_offset = offset

            try:
                with tf.open("rb") as f:
                    if offset:
                        f.seek(offset)
                    while True:
                        raw = f.readline()
                        if not raw:
                            break
                        if not raw.endswith(b"\n"):
                            # Partial line still being written; stop before advancing offset
                            break
                        new_offset += len(raw)

                        # Ultra-fast byte-level pre-filter before UTF-8 decode / json.loads
                        is_user = b'"USER_INPUT"' in raw
                        is_sys = (not is_user) and (b'"SYSTEM_MESSAGE"' in raw) and (b"Command Deck Auto-Router" in raw)
                        is_planner = (not is_user) and (not is_sys) and (b'"PLANNER_RESPONSE"' in raw) and (b'"tool_calls"' in raw)

                        if not (is_user or is_sys or is_planner):
                            if not first_ts and b'"created_at"' in raw:
                                m_ts = re.search(rb'"created_at"\s*:\s*"([^"]+)"', raw)
                                if m_ts:
                                    ts_val = m_ts.group(1).decode("ascii", errors="ignore")
                                    if not first_ts:
                                        first_ts = ts_val
                                    last_ts = ts_val
                            continue

                        if is_planner and not (
                            b"SKILL.md" in raw
                            or b"call_mcp_tool" in raw
                            or b'"mcp_' in raw
                            or b"invoke_subagent" in raw
                            or b'"swarm"' in raw
                            or b'"run_workflow"' in raw
                            or b"atlas_inspect" in raw
                        ):
                            continue

                        try:
                            obj = json.loads(raw)
                        except Exception:
                            continue

                        tp = obj.get("type")
                        step_idx = int(obj.get("step_index", 0) or 0)
                        ts = str(obj.get("created_at") or "")
                        if ts:
                            if not first_ts:
                                first_ts = ts
                            last_ts = ts

                        if tp == "USER_INPUT":
                            cur_turn_step = step_idx
                            cur_turn_seen = set()
                            cur_turn_autorouted = set()
                            content = str(obj.get("content") or "")
                            seq = 0

                            # 1) Authoritative [Slash Command] metadata blocks
                            matched_slash_in_meta = False
                            if "[Slash Command]" in content:
                                for m in _SLASH_META_RE.finditer(content):
                                    matched_slash_in_meta = True
                                    cmd = m.group(2).lower()
                                    body = m.group(3)
                                    sk_name_m = _SKILL_TAG_NAME_RE.search(body)
                                    sk_path_m = _SKILL_PATH_RE.search(body)
                                    raw_sk_name = sk_name_m.group(1) if sk_name_m else cmd
                                    raw_sk_path = sk_path_m.group(0) if sk_path_m else ""

                                    if cmd in CORE_MODE_SLUGS and ("<SKILL>" not in body or cmd == "swarm"):
                                        kind, cname = ("core_mode", f"/{cmd}")
                                    else:
                                        kind, cname = _canonicalize_skill(raw_sk_name, raw_sk_path, maps)
                                        if not cname:
                                            kind, cname = ("skill", cmd)

                                    key = f"{kind}:{cname}"
                                    if key not in cur_turn_seen:
                                        cur_turn_seen.add(key)
                                        if kind == "skill":
                                            cur_turn_seen.add(f"skill:{cmd}")
                                        batch_events.append((conv_id, step_idx, seq, kind, cname, "explicit", host, surface, ts))
                                        seq += 1

                            # 2) Fallback: explicit /known_command inside <USER_REQUEST> if metadata absent
                            if not matched_slash_in_meta:
                                m_req = _USER_REQ_RE.search(content)
                                req_txt = m_req.group(1) if m_req else content
                                if "/" in req_txt:
                                    for m in _INLINE_SLASH_RE.finditer(req_txt):
                                        tok = m.group(1).lower()
                                        if tok in CORE_MODE_SLUGS:
                                            kind, cname = ("core_mode", f"/{tok}")
                                        elif tok in maps["known_skills"] or tok in maps["skill_folder_map"]:
                                            kind, cname = _canonicalize_skill(tok, "", maps)
                                        else:
                                            continue
                                        key = f"{kind}:{cname}"
                                        if key not in cur_turn_seen:
                                            cur_turn_seen.add(key)
                                            batch_events.append((conv_id, step_idx, seq, kind, cname, "explicit", host, surface, ts))
                                            seq += 1

                        elif tp == "SYSTEM_MESSAGE":
                            content = str(obj.get("content") or "")
                            for m in _AUTOROUTER_TAG_RE.finditer(content):
                                _, cname = _canonicalize_skill(m.group(1), "", maps)
                                if cname:
                                    cur_turn_autorouted.add(cname)

                        elif tp == "PLANNER_RESPONSE":
                            tcs = obj.get("tool_calls") or []
                            for call_seq, tc in enumerate(tcs):
                                if not isinstance(tc, dict):
                                    continue
                                tname = str(tc.get("name") or "")
                                args = tc.get("args") or {}
                                if not isinstance(args, dict):
                                    args = {}

                                if tname in ("read_file", "view_file"):
                                    p = _unquote_arg(args.get("Path") or args.get("AbsolutePath"))
                                    if p and p.replace("\\", "/").lower().endswith("/skill.md"):
                                        kind, cname = _canonicalize_skill("", p, maps)
                                        if cname:
                                            key = f"{kind}:{cname}"
                                            if key not in cur_turn_seen:
                                                cur_turn_seen.add(key)
                                                tmode = (
                                                    "auto_routed"
                                                    if (cname in cur_turn_autorouted)
                                                    else "auto"
                                                )
                                                if tmode == "auto_routed":
                                                    try:
                                                        conn.execute(
                                                            "UPDATE auto_route_hits SET followed_through = 1 WHERE conversation_id = ? AND LOWER(skill_name) = ?",
                                                            (conv_id, cname.lower()),
                                                        )
                                                    except Exception:
                                                        pass
                                                batch_events.append((conv_id, step_idx, call_seq, kind, cname, tmode, host, surface, ts))

                                elif tname == "call_mcp_tool":
                                    srv = _unquote_arg(args.get("ServerName"))
                                    tn = _unquote_arg(args.get("ToolName"))
                                    if srv and tn:
                                        batch_events.append((conv_id, step_idx, call_seq, "mcp_tool", f"{srv}/{tn}", "lazy_mcp", host, surface, ts))
                                        # If atlas_inspect(kind="skill", target=...) was used, also credit the skill activation!
                                        if tn == "atlas_inspect":
                                            raw_args = args.get("Arguments")
                                            if isinstance(raw_args, str):
                                                try:
                                                    raw_args = json.loads(raw_args)
                                                except Exception:
                                                    raw_args = {}
                                            if isinstance(raw_args, dict) and raw_args.get("kind") == "skill" and raw_args.get("target"):
                                                kind, cname = _canonicalize_skill(str(raw_args["target"]), "", maps)
                                                if cname and f"{kind}:{cname}" not in cur_turn_seen:
                                                    cur_turn_seen.add(f"{kind}:{cname}")
                                                    tmode = "auto_routed" if cname in cur_turn_autorouted else "auto"
                                                    batch_events.append((conv_id, step_idx, call_seq + 1000, kind, cname, tmode, host, surface, ts))

                                elif tname.startswith("mcp_"):
                                    cmcp = _canonicalize_eager_mcp(tname, maps)
                                    batch_events.append((conv_id, step_idx, call_seq, "mcp_tool", cmcp, "eager_mcp", host, surface, ts))

                                elif tname == "invoke_subagent":
                                    st_name = _unquote_arg(args.get("TypeName"))
                                    if st_name:
                                        batch_events.append((conv_id, step_idx, call_seq, "subagent", st_name, "tool_call", host, surface, ts))

                                elif tname == "swarm":
                                    key = "core_mode:/swarm"
                                    if key not in cur_turn_seen:
                                        cur_turn_seen.add(key)
                                        batch_events.append((conv_id, step_idx, call_seq, "core_mode", "/swarm", "auto", host, surface, ts))

                                elif tname == "run_workflow":
                                    key = "skill:run-workflow"
                                    if key not in cur_turn_seen:
                                        cur_turn_seen.add(key)
                                        batch_events.append((conv_id, step_idx, call_seq, "skill", "run-workflow", "auto", host, surface, ts))
            except OSError:
                continue

            if batch_events:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO usage_events
                        (conversation_id, step_index, call_seq, kind, name, trigger_mode, host, surface, ts)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    batch_events,
                )
                events_added += len(batch_events)

            conn.execute(
                """
                INSERT INTO indexed_files
                    (file_path, conversation_id, host, surface, mtime_ns, file_size, byte_offset,
                     last_turn_step, last_turn_seen_json, last_turn_autorouted_json, first_ts, last_ts, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    mtime_ns = excluded.mtime_ns,
                    file_size = excluded.file_size,
                    byte_offset = excluded.byte_offset,
                    last_turn_step = excluded.last_turn_step,
                    last_turn_seen_json = excluded.last_turn_seen_json,
                    last_turn_autorouted_json = excluded.last_turn_autorouted_json,
                    first_ts = CASE WHEN indexed_files.first_ts = '' THEN excluded.first_ts ELSE indexed_files.first_ts END,
                    last_ts = CASE WHEN excluded.last_ts != '' THEN excluded.last_ts ELSE indexed_files.last_ts END,
                    updated_at = excluded.updated_at
                """,
                (
                    fpath,
                    conv_id,
                    host,
                    surface,
                    fmtime,
                    fsize,
                    new_offset,
                    cur_turn_step,
                    json.dumps(sorted(cur_turn_seen)),
                    json.dumps(sorted(cur_turn_autorouted)),
                    first_ts,
                    last_ts,
                    now_iso,
                ),
            )
            files_updated += 1

    conn.commit()
    conn.close()
    return {
        "host": host,
        "filesChecked": files_checked,
        "filesUpdated": files_updated,
        "eventsAdded": events_added,
        "durationMs": round((time.perf_counter() - t0) * 1000, 1),
    }


def _cutoff_iso(days: int) -> str:
    if days <= 0:
        return ""
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _analytics_db_sig(db_path: Path) -> str:
    parts = []
    for p in (db_path, Path(str(db_path) + "-wal")):
        try:
            st = p.stat()
            parts.append(f"{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append("0:0")
    return "|".join(parts)


def query_analytics(
    atlas: Optional[dict] = None,
    days: int = 0,
    host_filter: str = "",
    top_n: int = 25,
    refresh: bool = True,
    db_path: Path = ANALYTICS_DB,
) -> dict:
    """Compute complete usage analytics across skills, core modes, MCP tools, subagents, and plugins."""
    use_disk_cache = (not refresh) and days == 0 and (not host_filter or host_filter.lower() == "all") and top_n == 25 and db_path.is_file()
    cache_fp = db_path.parent / ".analytics_rollup_cache.json"
    db_sig = _analytics_db_sig(db_path) if use_disk_cache else ""
    if use_disk_cache and cache_fp.is_file():
        try:
            cached = json.loads(cache_fp.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("sig") == db_sig and isinstance(cached.get("data"), dict):
                return cached["data"]
        except Exception:
            pass

    scan_info = index_local_transcripts(atlas=atlas, db_path=db_path) if refresh else None
    if not refresh and db_path.is_file():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        # The token scan can create this file first, without the usage tables.
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'peer_sync_meta'").fetchone():
            conn.close()
            conn = ensure_db(db_path)
    else:
        conn = ensure_db(db_path)
    maps = build_name_maps(atlas)
    cutoff = _cutoff_iso(days)
    cutoff_7d = _cutoff_iso(7)
    cutoff_30d = _cutoff_iso(30)

    where = []
    params: List[Any] = []
    if cutoff:
        where.append("ts >= ?")
        params.append(cutoff)
    if host_filter and host_filter.lower() != "all":
        canon = canonicalize_host(host_filter)
        variants = [canon] + [a for a, t in HOST_ALIASES.items() if t == canon and a != canon]
        if len(variants) == 1:
            where.append("host = ?")
            params.append(variants[0])
        else:
            where.append(f"host IN ({','.join('?' for _ in variants)})")
            params.extend(variants)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    rows = conn.execute(
        f"SELECT conversation_id, kind, name, trigger_mode, host, surface, ts FROM usage_events{where_sql}",
        params,
    ).fetchall()

    # Also gather global host & session metadata
    all_hosts_rows = conn.execute(
        "SELECT host, COUNT(DISTINCT conversation_id) AS convs, COUNT(*) AS evs FROM usage_events GROUP BY host"
    ).fetchall()
    indexed_convs_row = conn.execute("SELECT COUNT(DISTINCT conversation_id) AS c FROM indexed_files").fetchone()
    peer_sync_rows = conn.execute("SELECT * FROM peer_sync_meta ORDER BY peer ASC").fetchall()
    conn.close()

    # Aggregate metrics
    skill_stats: Dict[str, Dict[str, Any]] = {}
    mode_stats: Dict[str, Dict[str, Any]] = {}
    mcp_tool_stats: Dict[str, Dict[str, Any]] = {}
    mcp_server_stats: Dict[str, Dict[str, Any]] = {}
    agent_stats: Dict[str, Dict[str, Any]] = {}
    daily_counts: Dict[str, Dict[str, int]] = defaultdict(lambda: {"skills": 0, "modes": 0, "mcp": 0, "agents": 0, "total": 0})

    all_convs: Set[str] = set()
    total_skill_uses = 0
    total_skill_explicit = 0
    total_skill_auto = 0
    total_skill_autorouted = 0
    total_mode_uses = 0
    total_mcp_uses = 0
    total_agent_uses = 0

    def _bump(bucket: Dict[str, Dict[str, Any]], key: str, conv_id: str, tmode: str, ts: str) -> None:
        entry = bucket.get(key)
        if entry is None:
            entry = {
                "total": 0,
                "explicit": 0,
                "auto": 0,
                "autoRouted": 0,
                "eagerCalls": 0,
                "lazyCalls": 0,
                "uses7d": 0,
                "uses30d": 0,
                "convs": set(),
                "lastUsedAt": "",
            }
            bucket[key] = entry
        entry["total"] += 1
        if tmode == "explicit":
            entry["explicit"] += 1
        elif tmode == "auto_routed":
            entry["autoRouted"] += 1
        elif tmode == "auto":
            entry["auto"] += 1
        elif tmode == "eager_mcp":
            entry["eagerCalls"] += 1
        elif tmode == "lazy_mcp":
            entry["lazyCalls"] += 1
        if ts:
            if ts >= cutoff_7d:
                entry["uses7d"] += 1
            if ts >= cutoff_30d:
                entry["uses30d"] += 1
            if ts > entry["lastUsedAt"]:
                entry["lastUsedAt"] = ts
        entry["convs"].add(conv_id)

    for r in rows:
        conv_id = r["conversation_id"]
        kind = r["kind"]
        name = r["name"]
        tmode = r["trigger_mode"]
        ts = r["ts"] or ""
        day = ts[:10] if len(ts) >= 10 else ""
        all_convs.add(conv_id)

        if kind == "skill":
            _bump(skill_stats, name, conv_id, tmode, ts)
            total_skill_uses += 1
            if tmode == "explicit":
                total_skill_explicit += 1
            elif tmode == "auto_routed":
                total_skill_autorouted += 1
            else:
                total_skill_auto += 1
            if day:
                daily_counts[day]["skills"] += 1
                daily_counts[day]["total"] += 1
        elif kind == "core_mode":
            _bump(mode_stats, name, conv_id, tmode, ts)
            total_mode_uses += 1
            if day:
                daily_counts[day]["modes"] += 1
                daily_counts[day]["total"] += 1
        elif kind == "mcp_tool":
            _bump(mcp_tool_stats, name, conv_id, tmode, ts)
            srv = name.split("/", 1)[0] if "/" in name else name
            _bump(mcp_server_stats, srv, conv_id, tmode, ts)
            total_mcp_uses += 1
            if day:
                daily_counts[day]["mcp"] += 1
                daily_counts[day]["total"] += 1
        elif kind == "subagent":
            _bump(agent_stats, name, conv_id, tmode, ts)
            total_agent_uses += 1
            if day:
                daily_counts[day]["agents"] += 1
                daily_counts[day]["total"] += 1

    def _finalize(bucket: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        out = {}
        for k, v in bucket.items():
            out[k] = {
                "total": v["total"],
                "explicit": v["explicit"],
                "auto": v["auto"],
                "autoRouted": v["autoRouted"],
                "eagerCalls": v.get("eagerCalls", 0),
                "lazyCalls": v.get("lazyCalls", 0),
                "uses7d": v["uses7d"],
                "uses30d": v["uses30d"],
                "sessions": len(v["convs"]),
                "lastUsedAt": v["lastUsedAt"],
            }
        return out

    skills_fin = _finalize(skill_stats)
    modes_fin = _finalize(mode_stats)
    mcp_tools_fin = _finalize(mcp_tool_stats)
    mcp_servers_fin = _finalize(mcp_server_stats)
    agents_fin = _finalize(agent_stats)

    # Plugin rollups (combine skill uses + MCP server tool uses + agent uses per plugin)
    plugin_rollup: Dict[str, Dict[str, Any]] = {}

    def _ensure_plugin(pname: str) -> Dict[str, Any]:
        if pname not in plugin_rollup:
            plugin_rollup[pname] = {
                "total": 0,
                "skillUses": 0,
                "mcpUses": 0,
                "agentUses": 0,
                "lastUsedAt": "",
            }
        return plugin_rollup[pname]

    for sname, st in skills_fin.items():
        pname = maps["skill_to_plugin"].get(sname, "")
        if pname:
            pr = _ensure_plugin(pname)
            pr["skillUses"] += st["total"]
            pr["total"] += st["total"]
            if st["lastUsedAt"] > pr["lastUsedAt"]:
                pr["lastUsedAt"] = st["lastUsedAt"]

    for srv_name, st in mcp_servers_fin.items():
        pname = maps["mcp_server_to_plugin"].get(srv_name, srv_name.split("_", 1)[0])
        if pname:
            pr = _ensure_plugin(pname)
            pr["mcpUses"] += st["total"]
            pr["total"] += st["total"]
            if st["lastUsedAt"] > pr["lastUsedAt"]:
                pr["lastUsedAt"] = st["lastUsedAt"]

    for aname, st in agents_fin.items():
        pname = maps["agent_to_plugin"].get(aname, "")
        if pname:
            pr = _ensure_plugin(pname)
            pr["agentUses"] += st["total"]
            pr["total"] += st["total"]
            if st["lastUsedAt"] > pr["lastUsedAt"]:
                pr["lastUsedAt"] = st["lastUsedAt"]

    # Last 14 calendar days timeline (UTC)
    today_utc = datetime.now(timezone.utc).date()
    timeline_14d = []
    for delta in range(13, -1, -1):
        dstr = (today_utc - timedelta(days=delta)).strftime("%Y-%m-%d")
        dc = daily_counts.get(dstr, {"skills": 0, "modes": 0, "mcp": 0, "agents": 0, "total": 0})
        timeline_14d.append({"date": dstr, **dc})

    # Leaderboards
    known_skills = maps["known_skills"]
    top_skills = sorted(
        [
            {
                "name": k,
                "slash": f"/{k}",
                "plugin": maps["skill_to_plugin"].get(k, "archived"),
                "installed": k in known_skills,
                **v,
            }
            for k, v in skills_fin.items()
        ],
        key=lambda x: (x["total"], x["lastUsedAt"]),
        reverse=True,
    )[:top_n]

    top_modes = sorted(
        [{"slash": k, **v} for k, v in modes_fin.items()],
        key=lambda x: (x["total"], x["lastUsedAt"]),
        reverse=True,
    )[:top_n]

    top_mcp_tools = sorted(
        [
            {
                "id": k,
                "server": k.split("/", 1)[0] if "/" in k else k,
                "tool": k.split("/", 1)[1] if "/" in k else k,
                **v,
            }
            for k, v in mcp_tools_fin.items()
        ],
        key=lambda x: (x["total"], x["lastUsedAt"]),
        reverse=True,
    )[:top_n]

    top_agents = sorted(
        [{"name": k, "plugin": maps["agent_to_plugin"].get(k, "custom"), **v} for k, v in agents_fin.items()],
        key=lambda x: (x["total"], x["lastUsedAt"]),
        reverse=True,
    )[:top_n]

    # Budget pruning candidates (Heavy or >= 8 skills, and 0 recorded uses)
    prune_candidates = []
    if atlas:
        for p in atlas.get("plugins") or []:
            pr = plugin_rollup.get(p["name"], {"total": 0, "skillUses": 0, "mcpUses": 0, "agentUses": 0, "lastUsedAt": ""})
            if pr["total"] == 0 and (p.get("weight") == "Heavy" or p.get("skillCount", 0) >= 8):
                prune_candidates.append(
                    {
                        "name": p["name"],
                        "displayName": p.get("displayName", p["name"]),
                        "dir": p.get("dir", p["name"]),
                        "weight": p.get("weight", "Medium"),
                        "skillCount": p.get("skillCount", 0),
                        "mcpToolCount": p.get("mcpToolCount", 0),
                    }
                )
        prune_candidates.sort(key=lambda x: (x["skillCount"], x["mcpToolCount"]), reverse=True)

    used_installed_skills = sum(1 for k in known_skills if skills_fin.get(k, {}).get("total", 0) > 0)
    auto_pct = round(((total_skill_auto + total_skill_autorouted) / total_skill_uses) * 100, 1) if total_skill_uses else 0.0

    hosts_merged: Dict[str, Dict[str, Any]] = {}
    for r in all_hosts_rows:
        if not r["host"]:
            continue
        ch = canonicalize_host(r["host"])
        cur = hosts_merged.get(ch)
        if cur is None:
            hosts_merged[ch] = {"host": ch, "conversations": int(r["convs"] or 0), "events": int(r["evs"] or 0)}
        else:
            cur["conversations"] += int(r["convs"] or 0)
            cur["events"] += int(r["evs"] or 0)
    hosts_summary = sorted(hosts_merged.values(), key=lambda x: -x["events"])
    peer_sync_status = [dict(r) for r in peer_sync_rows]

    result = {
        "localHost": get_host_name(),
        "filter": {"days": days, "host": host_filter or "all"},
        "scanInfo": scan_info,
        "summary": {
            "indexedLocalSessions": int(indexed_convs_row["c"] if indexed_convs_row else 0),
            "activeSessions": len(all_convs),
            "totalSkillUses": total_skill_uses,
            "explicitSkillUses": total_skill_explicit,
            "autoSkillUses": total_skill_auto,
            "autoRoutedSkillUses": total_skill_autorouted,
            "autoTriggerPct": auto_pct,
            "totalModeUses": total_mode_uses,
            "totalMcpCalls": total_mcp_uses,
            "totalSubagentCalls": total_agent_uses,
            "usedInstalledSkills": used_installed_skills,
            "totalInstalledSkills": len(known_skills),
        },
        "hosts": hosts_summary,
        "peerSync": peer_sync_status,
        "timeline14d": timeline_14d,
        "topSkills": top_skills,
        "topModes": top_modes,
        "topMcpTools": top_mcp_tools,
        "topAgents": top_agents,
        "pruneCandidates": prune_candidates,
        "bySkill": skills_fin,
        "byMode": modes_fin,
        "byMcpServer": mcp_servers_fin,
        "byMcpTool": mcp_tools_fin,
        "byAgent": agents_fin,
        "byPlugin": plugin_rollup,
    }
    if use_disk_cache and db_sig:
        try:
            tmp = cache_fp.with_name(f".analytics_rollup_cache.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"sig": db_sig, "data": result}, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, cache_fp)
        except Exception:
            pass
    return result


# ---------------------------------------------------------------------------
# Auto-Routing Config & Matching Engine
# ---------------------------------------------------------------------------

def load_auto_routes() -> dict:
    """Load persisted auto-routing rules (merging any new built-in defaults)."""
    if AUTO_ROUTES_FILE.is_file():
        try:
            data = json.loads(AUTO_ROUTES_FILE.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict) and isinstance(data.get("rules"), list):
                data.setdefault("enabled", True)
                existing_ids = {
                    str(r.get("id") or "")
                    for r in data["rules"]
                    if isinstance(r, dict) and r.get("id")
                }
                existing_ids.update(str(x) for x in data.get("deletedDefaults") or [])
                added = False
                for default_rule in DEFAULT_AUTO_ROUTES:
                    rid = str(default_rule.get("id") or "")
                    if rid and rid not in existing_ids:
                        data["rules"].append(dict(default_rule))
                        existing_ids.add(rid)
                        added = True
                if added:
                    try:
                        save_auto_routes(data)
                    except Exception:
                        pass
                return data
        except Exception:
            pass
        deck_files.set_aside_unreadable(AUTO_ROUTES_FILE)
    default_doc = {
        "version": 1,
        "enabled": True,
        "updatedAt": _utc_now_iso(),
        "rules": [dict(r) for r in DEFAULT_AUTO_ROUTES],
    }
    save_auto_routes(default_doc)
    return default_doc


def save_auto_routes(doc: dict) -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    doc["updatedAt"] = _utc_now_iso()
    tmp = AUTO_ROUTES_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(AUTO_ROUTES_FILE)
    return doc


def reset_auto_routes() -> dict:
    doc = {
        "version": 1,
        "enabled": True,
        "updatedAt": _utc_now_iso(),
        "rules": [dict(r) for r in DEFAULT_AUTO_ROUTES],
    }
    return save_auto_routes(doc)


def resolve_skill_path(skill_name: str) -> str:
    """Locate the installed SKILL.md path for a canonical skill name."""
    target = skill_name.strip().lstrip("/").lower()
    candidates = [
        CONFIG_ROOT / "skills" / target / "SKILL.md",
        BUILTIN_ROOT / "skills" / target / "SKILL.md",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    if PLUGINS_ROOT.exists():
        # Fast direct path check first
        for pdir in PLUGINS_ROOT.iterdir():
            if not pdir.is_dir():
                continue
            for sub in (
                pdir / "skills" / target / "SKILL.md",
                pdir / "skills" / target.replace("-", "_") / "SKILL.md",
            ):
                if sub.is_file():
                    return str(sub)
        # Fallback: scan SKILL.md frontmatter
        for sf in PLUGINS_ROOT.glob("*/skills/*/SKILL.md"):
            try:
                nm = _parse_frontmatter_name(sf.read_text(encoding="utf-8", errors="replace")[:800]).lower()
                if nm == target or sf.parent.name.lower() == target:
                    return str(sf)
            except Exception:
                pass
    return ""


def extract_clean_user_prompt(raw_input: str) -> str:
    txt = str(raw_input or "").strip()
    m = _USER_REQ_RE.search(txt)
    if m:
        txt = m.group(1).strip()
    # Strip trailing <ADDITIONAL_METADATA> if present without <USER_REQUEST>
    idx = txt.find("<ADDITIONAL_METADATA>")
    if idx != -1:
        txt = txt[:idx].strip()
    return txt


def match_auto_routes(prompt_text: str, config: Optional[dict] = None) -> List[dict]:
    """Match a user prompt against enabled auto-routing rules. Returns matched rule dicts."""
    cfg = config if config is not None else load_auto_routes()
    if not cfg.get("enabled", True):
        return []
    clean = extract_clean_user_prompt(prompt_text)
    if not clean:
        return []
    lower = clean.lower()

    # Collect explicit /slash commands already typed by the user so we never duplicate them
    explicit_cmds = {m.group(1).lower() for m in _INLINE_SLASH_RE.finditer(lower)}

    matches: List[dict] = []
    seen_skills: Set[str] = set()
    for rule in cfg.get("rules") or []:
        if not rule.get("enabled", True):
            continue
        skill = str(rule.get("skill") or "").strip().lstrip("/")
        if not skill or skill.lower() in explicit_cmds or skill.lower() in seen_skills:
            continue
        max_chars = int(rule.get("max_prompt_chars") or 0)
        if max_chars > 0 and len(clean) > max_chars:
            continue
        matched_pat = None
        for pat in rule.get("patterns") or []:
            try:
                if re.search(pat, clean, re.IGNORECASE):
                    matched_pat = pat
                    break
            except re.error:
                continue
        if matched_pat:
            sk_path = resolve_skill_path(skill)
            seen_skills.add(skill.lower())
            matches.append(
                {
                    "ruleId": rule.get("id", skill),
                    "skill": skill,
                    "label": rule.get("label", skill),
                    "pattern": matched_pat,
                    "skillPath": sk_path,
                    "installed": bool(sk_path),
                }
            )
            if len(matches) >= 2:
                # Cap at 2 routed skills per prompt to stay crisp and avoid clutter
                break
    return matches


def record_autoroute_hit(conversation_id: str, prompt_hash: str, rule_id: str, skill_name: str, db_path: Path = ANALYTICS_DB) -> None:
    conn = None
    try:
        # Runs inside the PreInvocation hook (5 s limit): drop the statistic rather than wait for the indexer.
        conn = ensure_db(db_path, busy_ms=250)
        conn.execute(
            """
            INSERT OR IGNORE INTO auto_route_hits (conversation_id, prompt_hash, rule_id, skill_name, host, ts)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (conversation_id, prompt_hash, rule_id, skill_name, get_host_name(), _utc_now_iso()),
        )
        conn.commit()
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()


# ---------------------------------------------------------------------------
# Bidirectional Peer Mesh Analytics Sync (win-host <-> mac-host)
# ---------------------------------------------------------------------------

def export_events(since_ts: str = "", db_path: Path = ANALYTICS_DB) -> dict:
    index_local_transcripts(db_path=db_path)
    conn = ensure_db(db_path)
    if since_ts:
        rows = conn.execute(
            """
            SELECT conversation_id, step_index, call_seq, kind, name, trigger_mode, host, surface, ts
            FROM usage_events WHERE ts >= ? ORDER BY ts ASC
            """,
            (since_ts,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT conversation_id, step_index, call_seq, kind, name, trigger_mode, host, surface, ts
            FROM usage_events ORDER BY ts ASC
            """
        ).fetchall()
    conn.close()
    return {
        "host": get_host_name(),
        "exportedAt": _utc_now_iso(),
        "count": len(rows),
        "events": [
            [
                r["conversation_id"],
                r["step_index"],
                r["call_seq"],
                r["kind"],
                r["name"],
                r["trigger_mode"],
                r["host"],
                r["surface"],
                r["ts"],
            ]
            for r in rows
        ],
    }


def import_events(events: List[list], db_path: Path = ANALYTICS_DB) -> int:
    if not events:
        return 0
    conn = ensure_db(db_path)
    before = conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
    conn.executemany(
        """
        INSERT OR IGNORE INTO usage_events
            (conversation_id, step_index, call_seq, kind, name, trigger_mode, host, surface, ts)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [tuple(e[:9]) for e in events if isinstance(e, (list, tuple)) and len(e) >= 9],
    )
    conn.commit()
    after = conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
    conn.close()
    return int(after - before)


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would send the mesh bearer token to the new address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _mesh_http(peer_cfg: dict, token: str, path: str, payload: dict, self_name: str = "", timeout: int = 45) -> dict:
    url = str(peer_cfg.get("url") or "").rstrip("/") + path
    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "X-Mesh-Client": "command-deck-analytics",
    }
    if self_name:
        headers["X-Mesh-From"] = self_name
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ctx))
    with opener.open(req, timeout=timeout + 5) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def sync_with_peers(db_path: Path = ANALYTICS_DB) -> dict:
    """Pull analytics events from reachable Tailscale desktop peers and merge losslessly."""
    index_local_transcripts(db_path=db_path)
    if not PEERS_FILE.is_file() or not TOKEN_FILE.is_file():
        return {"ok": False, "error": "Peer Mesh config not found (~/.config/antigravity-mesh).", "peers": []}

    try:
        peers_cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8", errors="replace"))
        token = TOKEN_FILE.read_text(encoding="utf-8", errors="replace").strip()
    except Exception as exc:
        return {"ok": False, "error": str(exc), "peers": []}

    self_name = str(peers_cfg.get("self") or get_host_name())
    peers = peers_cfg.get("peers") or {}
    results = []

    conn = ensure_db(db_path)
    for pname, pcfg in peers.items():
        if pname == self_name or str(pcfg.get("os") or "").lower() == "android":
            continue
        url = str(pcfg.get("url") or "")
        if not url.startswith("https://"):
            continue
        py = str(pcfg.get("python") or "python3")
        pdir = str(pcfg.get("plugins_dir") or "~/.gemini/config/plugins").rstrip("/\\")
        cdir = str(pcfg.get("cortex_dir") or "~/.gemini/cortex").rstrip("/\\")
        is_win_peer = str(pcfg.get("os") or "").lower() == "windows"
        sep = "\\" if is_win_peer else "/"
        tag = f"{os.getpid()}_{int(time.time())}"
        out_path = f"{cdir}{sep}.command_deck_analytics_{tag}.json"

        if is_win_peer:
            script_path = f"{pdir}\\command-deck\\scripts\\command_deck_analytics.py"
            cmd = f"& {_ps_quote(py)} -X utf8 {_ps_quote(script_path)} --export-events --out {_ps_quote(out_path)}"
            cleanup_cmd = f"& {_ps_quote(py)} -c 'import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)' {_ps_quote(out_path)}"
        else:
            script_path = f"{pdir}/command-deck/scripts/command_deck_analytics.py"
            cmd = f'"{py}" -X utf8 "{script_path}" --export-events --out "{out_path}"'
            cleanup_cmd = f'"{py}" -c "import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)" "{out_path}"'

        try:
            # Fast 2s TCP reachability pre-check so sleeping dual-boot siblings never stall sync
            _pu = urllib.parse.urlparse(str(pcfg.get("url") or ""))
            if _pu.hostname:
                try:
                    with socket.create_connection((_pu.hostname, _pu.port or 443), timeout=2.0):
                        pass
                except OSError as _tcp_err:
                    results.append({"peer": pname, "ok": False, "sleeping": True, "error": f"peer sleeping/unreachable ({_tcp_err})"})
                    continue
            res = _mesh_http(pcfg, token, "/v1/exec", {"command": cmd, "timeout": 45}, self_name=self_name, timeout=45)
            if not res.get("ok") or int(res.get("returncode", 1)) != 0:
                err_msg = (res.get("stderr") or res.get("error") or "Remote analytics script returned error").strip()[:220]
                conn.execute(
                    """
                    INSERT INTO peer_sync_meta (peer, last_sync_at, imported_events, exported_events, status, error)
                    VALUES (?, ?, 0, 0, 'error', ?)
                    ON CONFLICT(peer) DO UPDATE SET last_sync_at=excluded.last_sync_at, status='error', error=excluded.error
                    """,
                    (pname, _utc_now_iso(), err_msg),
                )
                conn.commit()
                results.append({"peer": pname, "ok": False, "error": err_msg})
                continue

            read_res = _mesh_http(pcfg, token, "/v1/file/read", {"path": out_path}, self_name=self_name, timeout=30)
            try:
                _mesh_http(pcfg, token, "/v1/exec", {"command": cleanup_cmd, "timeout": 10}, self_name=self_name, timeout=10)
            except Exception:
                pass
            if not read_res.get("ok"):
                raise RuntimeError(f"Failed reading analytics export file from {pname}: {read_res}")

            remote_payload = json.loads(read_res.get("content") or "{}")
            remote_events = remote_payload.get("events") or []
            added = import_events(remote_events, db_path=db_path)
            conn.execute(
                """
                INSERT INTO peer_sync_meta (peer, last_sync_at, imported_events, exported_events, status, error)
                VALUES (?, ?, ?, 0, 'ok', '')
                ON CONFLICT(peer) DO UPDATE SET
                    last_sync_at=excluded.last_sync_at,
                    imported_events=excluded.imported_events,
                    status='ok',
                    error=''
                """,
                (pname, _utc_now_iso(), added),
            )
            conn.commit()
            results.append({"peer": pname, "ok": True, "remoteCount": len(remote_events), "newImported": added})
        except Exception as exc:
            err_msg = str(exc)[:220]
            conn.execute(
                """
                INSERT INTO peer_sync_meta (peer, last_sync_at, imported_events, exported_events, status, error)
                VALUES (?, ?, 0, 0, 'offline', ?)
                ON CONFLICT(peer) DO UPDATE SET last_sync_at=excluded.last_sync_at, status='offline', error=excluded.error
                """,
                (pname, _utc_now_iso(), err_msg),
            )
            conn.commit()
            results.append({"peer": pname, "ok": False, "error": err_msg})

    conn.close()
    token_sync = None
    try:
        import burn_telemetry as _tb_mod
        token_sync = _tb_mod.sync_token_peers(bidirectional=True, db_path=db_path)
    except Exception as exc:
        token_sync = {"ok": False, "error": str(exc), "peers": []}
    return {
        "ok": any(r.get("ok") for r in results) or not results,
        "self": self_name,
        "peers": results,
        "tokenSync": token_sync,
    }


def main() -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    p = argparse.ArgumentParser(description="Command Deck Analytics & Auto-Router CLI")
    p.add_argument("--index", action="store_true", help="Incrementally index local transcripts")
    p.add_argument("--summary", action="store_true", help="Print JSON analytics summary")
    p.add_argument("--days", type=int, default=0, help="Filter to last N days (0 = all time)")
    p.add_argument("--host", default="", help="Filter to host name")
    p.add_argument("--export-events", action="store_true", help="Export usage events JSON for peer sync")
    p.add_argument("--out", default="", help="Optional output file path for --export-events")
    p.add_argument("--since", default="", help="Optional ISO timestamp filter for --export-events")
    p.add_argument("--sync-peers", action="store_true", help="Pull & merge analytics from reachable peers")
    p.add_argument("--test-route", default=None, help="Test a natural-language phrase against Auto-Router rules")
    ns = p.parse_args()

    if ns.export_events:
        exported = export_events(since_ts=ns.since)
        raw_out = json.dumps(exported, separators=(",", ":"), ensure_ascii=False)
        if ns.out:
            out_fp = Path(os.path.expanduser(ns.out))
            out_fp.parent.mkdir(parents=True, exist_ok=True)
            out_fp.write_text(raw_out, encoding="utf-8")
            print(json.dumps({"ok": True, "count": exported["count"], "out": str(out_fp)}))
        else:
            print(raw_out)
        return 0
    if ns.sync_peers:
        print(json.dumps(sync_with_peers(), indent=2, ensure_ascii=False))
        return 0
    if ns.test_route is not None:
        print(json.dumps({"prompt": ns.test_route, "matches": match_auto_routes(ns.test_route)}, indent=2, ensure_ascii=False))
        return 0
    if ns.index:
        print(json.dumps(index_local_transcripts(), indent=2, ensure_ascii=False))
        return 0
    print(json.dumps(query_analytics(days=ns.days, host_filter=ns.host), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
