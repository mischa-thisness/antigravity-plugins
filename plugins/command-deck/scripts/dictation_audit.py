#!/usr/bin/env python3
"""
Command Deck — Hex Dictation & Prompt Audit Engine (v2.2.0).

Cross-platform (Windows, macOS, Linux) stdlib-only engine that:
  1. Audits Hex dictation history, live settings, vocabulary, modes, and hex.config.ts
     alongside recent Antigravity user prompts.
  2. Pulls remote Hex state & dictation history over Tailscale Peer Mesh (win-host <-> mac-host)
     to verify 1:1 cross-machine parity (version, channel, voice model, sound effects,
     vocabulary, dictation_processing, hex.config.ts, Labs flags).
  3. Surfaces new candidate vocabulary terms (--sounds-like), fixed replacements,
     spoken skill-activation opportunities, and prompt-cogency coaching tips.
  4. Provides 1-click mutators (add_vocab, add_replacement, sync_parity) across local
     and reachable Peer Mesh machines using Hex's official live CLI.
  5. Persists weekly audit snapshots in ~/.config/command-deck/dictation_audit.json.

Privacy: strictly redacts email addresses, phone numbers, secrets, and personal identifiers
from any surfaced snippets or cached reports.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import command_deck_analytics as analytics_mod  # noqa: E402

DATA_DIR = analytics_mod.DATA_DIR
AUDIT_CACHE_FILE = DATA_DIR / "dictation_audit.json"
REPORTS_DIR = DATA_DIR / "reports"
GEMINI_ROOT = analytics_mod.GEMINI_ROOT
PLUGINS_ROOT = analytics_mod.PLUGINS_ROOT
CORTEX_DB = GEMINI_ROOT / "cortex" / "cortex.db"

# Redaction patterns so snippets in UI / weekly reports never expose PII or credentials
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")
_SECRET_RE = re.compile(
    r"(?:ops_eyJ|gh[opusr]_|fmu1-|sk-(?:proj-|ant-)?|tvly-|AIza|crsr_|whsec_|agy_mcp_)[A-Za-z0-9_\-/+=]{10,}"
)
_USER_REQ_RE = re.compile(r"<USER_REQUEST>([\s\S]*?)</USER_REQUEST>")
_STUTTER_RE = re.compile(r"\b([A-Za-z][A-Za-z']*)\s+\1\b", re.IGNORECASE)
_DOUBLE_WHITELIST = {"that", "had", "do", "is", "can"}
_FILLER_RE = re.compile(r"\b(?:um+|uh+)\b", re.IGNORECASE)
_SELF_CORR_RE = re.compile(
    r"\b(?:I\s+mean|actually,?\s+(?:no|wait)|no,?\s+wait|wait,?\s+no|or\s+rather|never\s+mind|scratch\s+that)\b",
    re.IGNORECASE,
)
_INTERROGATIVE_RE = re.compile(
    r"^(?:why|how|what|which|who|(?:where|when)\s+(?:is|are|was|were|do|does|did|will|would|can|could|should|has|have)|"
    r"can\s+(?:you|we|i)|could\s+(?:you|we|i)|would\s+(?:you|we|it|that)|should\s+(?:we|i|it|this|that)|"
    r"does|do\s+(?:we|i|you)|did\s+(?:we|i|you)|is\s+(?:there|this|that|it)|are\s+(?:there|we|they)|have\s+(?:we|you|i))\b",
    re.IGNORECASE,
)

# Common English words never suggested as domain vocabulary candidates
_COMMON_WORDS = {
    "the", "this", "that", "these", "those", "what", "when", "where", "why", "how", "who", "which",
    "can", "could", "would", "should", "does", "did", "are", "was", "were", "have", "has", "had",
    "will", "just", "also", "yes", "yeah", "yep", "no", "not", "but", "and", "for", "with", "from",
    "make", "check", "fix", "let", "please", "okay", "ok", "hey", "well", "now", "here", "there",
    "then", "after", "before", "only", "still", "even", "all", "any", "some", "more", "most", "very",
    "really", "need", "want", "give", "show", "open", "run", "use", "get", "set", "put", "try", "look",
    "see", "find", "tell", "ask", "keep", "turn", "take", "update", "create", "build", "install",
    "remove", "delete", "add", "stop", "start", "close", "save", "wait", "actually", "basically",
    "maybe", "probably", "right", "sure", "good", "great", "awesome", "nice", "thanks", "thank",
    "sorry", "hello", "alright", "done", "both", "option", "tier", "phase", "step", "full", "local",
    "remote", "public", "private", "native", "clean", "sync", "push", "pull", "commit", "merge",
    "audit", "review", "verify", "test", "debug", "help", "explain", "summary", "report", "plan",
    "windows", "mac", "apple", "google", "chrome", "gmail", "android", "linux", "amazon", "steam",
    "youtube", "twitter", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december", "new", "mexico", "washington", "america", "english", "american", "united",
    "states", "city", "hall", "water", "street", "state", "park", "parks", "forest", "drive", "cloud",
    "email", "phone", "screen", "audio", "sound", "video", "mouse", "keyboard", "button", "window",
    "folder", "file", "files", "project", "projects", "repo", "repos", "app", "apps", "plugin",
    "plugins", "skill", "skills", "agent", "agents", "model", "models", "token", "tokens", "tool",
    "tools", "system", "settings", "config", "update", "version", "memory", "network", "internet",
    "router", "switch", "cable", "port", "ports", "power", "sleep", "mode", "game", "games", "gaming",
    "media", "movie", "movies", "music", "photo", "photos", "backup", "account", "accounts", "login",
    "password", "passwords", "browser", "search", "index", "table", "graph", "chart", "panel", "menu",
    "icon", "icons", "tray", "bar", "tab", "tabs", "view", "list", "card", "cards", "text", "word",
    "words", "voice", "prompt", "prompts", "quote", "chat", "session", "history", "log", "logs",
    "error", "errors", "bug", "bugs", "issue", "issues", "feature", "features", "parity", "speed",
    "latency", "ram", "cpu", "gpu", "disk", "usb", "hdmi", "wifi", "wi-fi", "ethernet", "lan", "wan",
    "vpn", "dns", "ssh", "api", "cli", "gui", "hud", "pdf", "png", "svg", "json", "csv", "html", "css",
    "python", "rust", "swift", "node", "git", "http", "https", "url", "pin", "led", "nic", "hid",
    "vram", "fps", "hdr", "oled", "rtx", "pro", "ultra", "max", "mini", "plus", "beta", "dev",
    "unlimited", "comprehensive", "exhaustive", "automate", "everything", "something", "anything",
    "nothing", "everyone", "someone", "because", "however", "actually", "literally", "obviously",
    "presumably", "basically", "generally", "currently", "eventually", "immediately", "automatically",
    "instead", "another", "other", "first", "second", "third", "three", "four", "five", "seven",
    "percent", "number", "email", "address", "name", "names", "title", "titles", "option", "options",
    "track", "tracks", "check", "checks", "clear", "clean", "watch", "watched", "share", "shared",
    "click", "press", "hold", "copy", "paste", "type", "typing", "scroll", "zoom", "drag", "drop",
    "lock", "unlock", "boot", "reboot", "restart", "shutdown", "wake", "mute", "unmute", "volume",
    "brightness", "display", "displays", "monitor", "monitors", "desktop", "laptop", "mobile",
    "tablet", "speaker", "speakers", "headphones", "microphone", "camera", "webcam", "sensor",
    "smart", "bulbs", "plugs", "light", "dark", "black", "white", "blue", "green", "red", "yellow",
    "home", "room", "desk", "work", "life", "real", "data", "info", "docs", "note", "notes", "task",
    "tasks", "item", "items", "inbox", "spam", "draft", "drafts", "reply", "replies", "send", "sent",
    "archive", "archived", "delete", "deleted", "keep", "kept", "move", "moved", "rename", "renamed",
    "merge", "merged", "split", "combine", "integrate", "connect", "connected", "disconnect",
    "enable", "enabled", "disable", "disabled", "pause", "paused", "resume", "cancel", "cancelled",
    "complete", "completed", "finish", "finished", "ready", "active", "running", "stopped", "failed",
    "working", "broken", "fixed", "updated", "installed", "missing", "found", "empty", "full",
    "latest", "newest", "oldest", "current", "previous", "next", "last", "recent", "weekly", "daily",
    "hourly", "monthly", "yearly", "today", "tomorrow", "yesterday", "morning", "night", "overnight",
    "minute", "minutes", "second", "seconds", "hour", "hours", "week", "weeks", "month", "months",
    "year", "years", "time", "times", "date", "dates", "schedule", "scheduled", "routine", "routines",
    "workflow", "workflows", "command", "commands", "shortcut", "shortcuts", "hotkey", "hotkeys",
    "script", "scripts", "service", "services", "daemon", "daemons", "server", "servers", "client",
    "clients", "host", "hosts", "machine", "machines", "computer", "computers", "device", "devices",
    "hardware", "software", "firmware", "driver", "drivers", "kernel", "system", "security",
    "privacy", "performance", "reliability", "optimization", "benchmark", "profile", "status",
    "health", "check", "scan", "audit", "diff", "trace", "metric", "metrics", "analytics", "usage",
    "budget", "credit", "credits", "billing", "subscription", "account", "bank", "banking", "card",
    "credit", "debit", "refund", "charge", "claim", "portal", "record", "records", "public", "foia",
    "ecology", "trail", "trails", "render", "texture", "building", "buildings", "street", "block",
    "wrap", "grill", "swarm", "boost", "goal", "teamwork", "council", "evolve", "learn", "compact",
    "browser", "atlas", "deck", "hub", "stack", "mesh", "peer", "peers", "node", "nodes", "exit",
    "guard", "bridge", "vault", "core", "edge", "live", "local", "online", "offline", "direct",
    "native", "custom", "default", "global", "shared", "single", "double", "multi", "cross", "auto",
    "smart", "fast", "slow", "high", "low", "deep", "quick", "short", "long", "big", "small", "best",
    "better", "worse", "good", "bad", "true", "false", "none", "null", "zero", "one", "two",
    "gemini", "claude", "openai", "chatgpt", "github", "cloudflare", "tailscale", "google", "microsoft",
    "nvidia", "intel", "amd", "sony", "samsung", "lenovo", "asus", "garmin", "strava", "venmo",
    "paypal", "robinhood", "plaid", "notion", "obsidian", "discord", "slack", "telegram", "whatsapp",
    "signal", "matrix", "imessage", "reddit", "netflix", "spotify", "xbox", "playstation",
    "like", "legion", "pixel", "slate", "book", "macbook", "sonos", "beam", "zima", "nano",
    "warp", "hex", "grok", "cortex", "atlas", "life", "media", "home", "room", "mesh",
    "source", "arch", "aaa", "readme", "rc2", "kvm", "vlan", "jit",
}

# Hyphenated plugin/skill slugs whose spaced forms are natural English or spoken skill triggers
# (adding them with --sounds-like would rewrite normal prose and break hex.config.ts skill-activations)
_SKIP_HYPHEN_WORKSPACE_VOCAB = {
    "deep-research", "cortex-memory", "life-os", "homelab", "homelab-hub", "privacy-sweep",
    "pixel-control", "desk-presence", "command-deck", "mesh-monitor", "cloud-hub",
    "sync-repos", "google-photos", "lean-audit", "weekly-home-network-audit",
    "physproof-site", "physproof-live", "physproof-soc", "physproof-lean",
}

# Known recurring compound / technical normalization checks (checked if missing from replacements)
COMPOUND_REPLACEMENT_CANDIDATES = [
    (r"\bplug-ins?\b", "plug-in", "plugin", "Normalize hyphenated 'plug-in' to 'plugin'"),
    (r"\bmac\s+os\b", "Mac OS", "macOS", "Normalize 'Mac OS' to 'macOS'"),
    (r"\bshort-cuts?\b", "short-cut", "shortcut", "Normalize hyphenated 'short-cut'"),
    (r"\bhot-keys?\b", "hot-key", "hotkey", "Normalize hyphenated 'hot-key'"),
    (r"\bwork-flows?\b", "work-flow", "workflow", "Normalize hyphenated 'work-flow'"),
    (r"\bscreen-shots?\b", "screen-shot", "screenshot", "Normalize hyphenated 'screen-shot'"),
    (r"\bsub-agents?\b", "sub-agent", "subagent", "Normalize hyphenated 'sub-agent'"),
    (r"\bpass\s+key\b", "pass key", "passkey", "Normalize 'pass key' to 'passkey'"),
    (r"\bback-end\b", "back-end", "backend", "Normalize 'back-end' to 'backend'"),
    (r"\bfront-end\b", "front-end", "frontend", "Normalize 'front-end' to 'frontend'"),
    (r"\bfave\s+icons?\b", "fave icons", "favicons", "Fix 'fave icons' -> 'favicons'"),
    (r"\bdouble\s+mat\b", "double mat", "double NAT", "Fix 'double mat' -> 'double NAT'"),
    (r"\bserial\s+yurt\b", "serial yurt", "serial UART", "Fix 'serial yurt' -> 'serial UART'"),
    (r"\bparalyzed\s+agents?\b", "paralyzed agents", "parallelized agents", "Fix 'paralyzed agents' -> 'parallelized agents'"),
    (r"\bthe\s+terministic\b", "the terministic", "the deterministic", "Fix 'the terministic' -> 'the deterministic'"),
    (r"\banti-gravity\b", "anti-gravity", "Antigravity", "Ensure single-word 'Antigravity'"),
    (r"\bgoogle\s+anti-gravity\b", "Google anti-gravity", "Google Antigravity", "Ensure 'Google Antigravity'"),
    (r"\b(?:sol|soul|sole)\s+md\b", "Sol MD", "SOUL.md", "Fix spoken 'Sol MD' -> 'SOUL.md'"),
    (r"\buser\s+md\b", "user MD", "USER.md", "Fix spoken 'user MD' -> 'USER.md'"),
    (r"\bagents?\s+md\b", "agents MD", "AGENTS.md", "Fix spoken 'agents MD' -> 'AGENTS.md'"),
    (r"\b(?:omarchi|amarchi|amachi)\b", "Omarchi", "Omarchy", "Fix 'Omarchi' -> 'Omarchy'"),
    (r"\bhyperland\b", "Hyperland", "Hyprland", "Fix 'Hyperland' -> 'Hyprland'"),
    (r"\bdeep\s+mine\b", "deep mine", "DeepMind", "Fix 'deep mine' -> 'DeepMind'"),
    (r"\bmono\s+repo\b", "mono repo", "monorepo", "Normalize 'mono repo' -> 'monorepo'"),
    (r"\btool\s+chains?\b", "tool chain", "toolchain", "Normalize 'tool chain' -> 'toolchain'"),
    (r"\bwork\s+trees?\b", "work tree", "worktree", "Normalize 'work tree' -> 'worktree'"),
    (r"\bweb\s+assembly\b", "web assembly", "WebAssembly", "Normalize 'web assembly' -> 'WebAssembly'"),
    (r"\bchange\s+logs?\b", "change log", "changelog", "Normalize 'change log' -> 'changelog'"),
    (r"\bcoal\s+builds?\b", "coal build", "cold build", "Fix 'coal build' -> 'cold build'"),
    (r"\bcash\s+hit\s+rates?\b", "cash hit rate", "cache hit rate", "Fix 'cash hit rate' -> 'cache hit rate'"),
    (r"\bpseudo\s+permissions\b", "full pseudo permissions", "full sudo permissions", "Fix 'pseudo permissions' -> 'sudo permissions'"),
    (r"\b3d\s+gs\b", "3D GS", "3DGS", "Normalize '3D GS' -> '3DGS'"),
    (r"\bkawaf\b", "Kawaf", "KAUF", "Fix 'Kawaf' -> 'KAUF'"),
    (r"\b(?:grobid|groqpod|grokpod|block\s*bot|groqbot|grogbot)\b", "GROBID", "Grok Bot", "Fix dictation mishear for 'Grok Bot'"),
    (r"\bzima\s+board\b", "Zima board", "ZimaBoard", "Normalize 'Zima board' -> 'ZimaBoard'"),
    (r"\bbit\s+flux\b", "bit flux", "Bitflux", "Normalize 'bit flux' -> 'Bitflux'"),
]

# Spoken intent -> Antigravity /skill or /mode opportunities
SKILL_ACTIVATION_CATALOG = [
    ("wrap", "/wrap", r"\b(?:wrap\s+(?:it|this|things)?\s*up|^rap\.?$)\b", "Session closeout, Git commit/push & Cortex sync"),
    ("deep-research", "/deep-research", r"\b(?:do|perform|run|conduct)\s+(?:some\s+|a\s+)?deep\s+(?:online\s+)?research\b|\b(?:open|show)\s+(?:the\s+)?(?:research|evidence)\s+ledger\b", "Subscription-only Deep Research & Evidence Ledger"),
    ("grill-me", "/grill-me", r"\bgrill\s+me\b", "Interactive design interview (client slash mode)"),
    ("plan", "/plan", r"\b(?:come\s+up\s+with|make|create|draft)\s+a\s+(?:step[- ]by[- ]step\s+)?plan\b", "Reviewable step-by-step plan (client slash mode)"),
    ("swarm", "/swarm", r"\b(?:run|start|use|launch)\s+a\s+swarm\b", "Multi-worker parallel board (client slash mode)"),
    ("teamwork", "/teamwork", r"\b(?:do\s+the\s+|start\s+|run\s+|use\s+)teamwork\b", "Multi-milestone engineering team (client slash mode)"),
    ("goal", "/goal", r"\b(?:set|start|run)\s+a\s+goal\b", "Unstoppable verified goal loop (client slash mode)"),
    ("boost", "/boost", r"\b(?:run|use|enable)\s+boost\b", "Adversarial deep debugging (client slash mode)"),
    ("council", "/council", r"\b(?:convene|run|call|ask)\s+(?:the\s+|an?\s+)?(?:executive\s+|deep\s+|swarm\s+)?council\b", "Adversarial Executive Council & Decision Ledger"),
    ("sync-repos", "/sync-repos", r"\b(?:sync|pull)\s+(?:all\s+)?(?:my\s+|our\s+)?(?:github\s+)?repos\b", "Sync all GitHub repos across win-host & mac-host"),
    ("browser", "/browser", r"\b(?:automate|open)\s+in\s+(?:your|the)\s+browser\b", "Live authenticated browser subagent"),
    ("life-os", "/life-os", r"\b(?:open\s+(?:my\s+)?life\s*os|life\s+briefing)\b", "Life OS real-life, Money & Privacy Command Center"),
    ("homelab", "/homelab", r"\b(?:open|show)\s+(?:the\s+)?homelab(?:\s+(?:stack|hub))?\b", "Homelab & Peer Mesh NOC dashboard"),
    ("mesh-monitor", "/mesh-monitor", r"\b(?:open|show)\s+(?:the\s+)?(?:peer\s+)?mesh\s+monitor\b", "Live Peer Mesh remote activity monitor"),
    ("cloud-hub", "/cloud-hub", r"\b(?:open|show)\s+(?:the\s+)?(?:colab|cloud)\s+hub\b", "Colab GPU & GCloud credits dashboard"),
    ("privacy-sweep", "/privacy-sweep", r"\b(?:privacy\s+sweep|privacy\s+command\s+center)\b", "Sovereign Privacy Command Center & CCPA/DROP"),
    ("atlas", "/atlas", r"\b(?:open\s+(?:the\s+)?command\s+deck|dictation\s+(?:audit|optimization)|(?:speech[- ]to[- ]text|stt)\s+optimization)\b", "Command Deck & Dictation Audit"),
    ("evolve", "/evolve", r"\b(?:run\s+evolve|mine\s+(?:my\s+)?(?:recent|past)\s+(?:sessions|transcripts))\b", "Mine recent sessions into memories & skills"),
    ("routine", "/routine", r"\b(?:save\s+(?:this|that)\s+as\s+a\s+routine|teach\s+(?:you\s+)?a\s+routine)\b", "Save reusable parameterized routine"),
    ("heartbeat", "/heartbeat", r"\brun\s+(?:a\s+)?(?:proactive\s+)?heartbeat\b", "Proactive Standing Intents & system audit"),
    ("weekly-home-network-audit", "/weekly-home-network-audit", r"\b(?:weekly\s+)?home\s+network\s+(?:security\s+|dfir\s+)?audit\b", "Dual-vantage home network DFIR audit"),
]

# Settings keys synced across win-host <-> mac-host for 1:1 parity
PARITY_KEYS_SHARED = [
    "updates.channel",
    "sound_effects",
    "sound_effect_volume",
    "sound_theme",
    "avoid_bluetooth_microphone",
    "release_microphone_while_idle",
    "pause_browser_media",
    "double_tap_lock",
    "shortcut_mode",
    "dictation_hotkey",
    "second_dictation_hotkey",
    "paste_last_hotkey",
    "vocabulary_boost",
    "clean_up_what_i_say",
    "labs.filler_words",
    "labs.spoken_symbols",
    "labs.spoken_formatting",
    "labs.clipboard_phrase",
    "labs.modes_editor",
    "labs.confirm_long_cancels",
    "labs.keep_on_clipboard",
    "labs.live_text",
    "labs.faster_live_text",
    "labs.output_fixes",
    "labs.parakeet_ultra",
    "labs.speakers_only",
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _sha256_json(obj: Any) -> str:
    canon = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return _sha256_text(canon)


def _sanitize_snippet(text: str, max_len: int = 160) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    s = _EMAIL_RE.sub("[email]", s)
    s = _PHONE_RE.sub("[phone]", s)
    s = _SECRET_RE.sub("[secret]", s)
    # Strip any accidental surname mention via privacy_profile.json if present (never hardcode PII!)
    try:
        prof = GEMINI_ROOT / "cortex" / "privacy_profile.json"
        if prof.is_file():
            pdata = json.loads(prof.read_text(encoding="utf-8", errors="replace"))
            for k in ("last_name", "surname", "legal_last_name"):
                val = str(pdata.get(k) or "").strip()
                if len(val) >= 3:
                    s = re.sub(r"\b" + re.escape(val) + r"\b", "[redacted]", s, flags=re.IGNORECASE)
    except Exception:
        pass
    if len(s) > max_len:
        s = s[: max_len - 1].rstrip() + "…"
    return s


def find_hex_bin() -> Optional[str]:
    found = shutil.which("hex")
    if found:
        return found
    sys_name = platform.system()
    if sys_name == "Windows":
        cands = [
            Path(os.environ.get("APPDATA", "")) / "hex" / "bin" / "hex.com",
            Path(os.environ.get("APPDATA", "")) / "hex" / "bin" / "hex.exe",
        ]
    elif sys_name == "Darwin":
        cands = [
            Path("/opt/homebrew/bin/hex"),
            Path("/usr/local/bin/hex"),
            Path.home() / ".local" / "bin" / "hex",
        ]
    else:
        cands = [Path.home() / ".local" / "bin" / "hex", Path("/usr/local/bin/hex")]
    for c in cands:
        if c.is_file():
            return str(c)
    return None


def get_hex_data_dir() -> Path:
    sys_name = platform.system()
    if sys_name == "Windows":
        return Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming"))) / "hex"
    if sys_name == "Darwin":
        return Path.home() / "Library" / "Application Support" / "hex"
    return Path.home() / ".local" / "share" / "hex"


def get_hex_config_ts_path() -> Path:
    return Path.home() / ".config" / "hex" / "hex.config.ts"


def _run_hex(args: List[str], timeout: int = 12) -> Tuple[int, str, str]:
    hbin = find_hex_bin()
    if not hbin:
        return 127, "", "hex CLI not found"
    try:
        res = subprocess.run(
            [hbin] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except Exception as exc:
        return 1, "", str(exc)


def parse_hex_vocab_list(raw: str) -> Dict[str, List[str]]:
    vocab: Dict[str, List[str]] = {}
    for line in (raw or "").splitlines():
        ln = line.strip()
        if not ln or ln.lower().startswith("the vocabulary is empty"):
            continue
        # Formats seen in Hex CLI:
        #   "Antigravity    anti-gravity, anti gravity"  OR  "Antigravity (sounds like: ...)"  OR  "Parakeet"
        m = re.match(r"^(.+?)\s{2,}(.+)$", ln)
        if m:
            term = m.group(1).strip()
            al = [x.strip() for x in m.group(2).split(",") if x.strip()]
            vocab[term] = al
        else:
            m2 = re.match(r"^(.+?)\s+\((?:sounds like:?\s*)?(.+)\)$", ln, re.IGNORECASE)
            if m2:
                term = m2.group(1).strip()
                al = [x.strip() for x in m2.group(2).split(",") if x.strip()]
                vocab[term] = al
            else:
                vocab[ln] = []
    return vocab


def _extract_setting_nested(settings: dict, dotted_key: str) -> Any:
    cur: Any = settings
    for part in dotted_key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _normalize_hotkey(val: Any) -> str:
    if isinstance(val, str):
        return val.strip().lower()
    if isinstance(val, dict):
        keys = val.get("keys")
        if isinstance(keys, list):
            parts = []
            for k in keys:
                if not isinstance(k, dict):
                    continue
                if k.get("modifier"):
                    side = k.get("side")
                    mod = str(k["modifier"]).lower()
                    parts.append(f"{side}-{mod}" if side and side != "any" else mod)
                elif k.get("label"):
                    parts.append(str(k["label"]).lower())
            return "+".join(parts)
    return ""


def collect_local_hex_snapshot(max_history: int = 800, include_raw_texts: bool = True) -> dict:
    """Collect full local Hex config, vocabulary, transforms, and history snapshot."""
    host = analytics_mod.get_host_name()
    hbin = find_hex_bin()
    data_dir = get_hex_data_dir()
    settings_path = data_dir / "settings.json"
    history_path = data_dir / "history.json"
    personal_cmds_path = data_dir / "personal-commands.json"
    config_ts_path = get_hex_config_ts_path()

    # Prefer on-disk version/settings/vocab first (instant + immune to Windows elevated pipe isolation)
    version = ""
    cur_ver_file = data_dir / "current-version"
    if cur_ver_file.is_file():
        try:
            version = cur_ver_file.read_text(encoding="utf-8", errors="replace").strip()
        except Exception:
            pass
    if not version and platform.system() == "Darwin":
        plist_fp = Path("/Applications/Hex.app/Contents/Info.plist")
        if plist_fp.is_file():
            try:
                import plistlib
                with plist_fp.open("rb") as pf:
                    version = str(plistlib.load(pf).get("CFBundleShortVersionString") or "").strip()
            except Exception:
                pass
    if not version and hbin:
        rc_v, ver_out, _ = _run_hex(["--version"])
        if rc_v == 0 and ver_out:
            version = ver_out.replace("hex ", "").strip()

    settings: dict = {}
    settings_readable = False
    if settings_path.is_file():
        try:
            settings = json.loads(settings_path.read_text(encoding="utf-8-sig", errors="replace"))
            settings_readable = isinstance(settings, dict)
        except Exception:
            pass
        if not settings_readable:
            settings = {}

    vocab: Dict[str, List[str]] = {}
    raw_vocab = settings.get("vocabulary")
    if isinstance(raw_vocab, list) and raw_vocab:
        for item in raw_vocab:
            if isinstance(item, str) and item.strip():
                vocab[item.strip()] = []
            elif isinstance(item, dict) and item.get("term"):
                term = str(item["term"]).strip()
                sl = [str(x).strip() for x in (item.get("sounds_like") or []) if str(x).strip()]
                vocab[term] = sl
    elif hbin:
        rc_voc, voc_out, _ = _run_hex(["vocabulary", "list"])
        if rc_voc == 0:
            vocab = parse_hex_vocab_list(voc_out)

    config_ts_text = ""
    if config_ts_path.is_file():
        try:
            config_ts_text = config_ts_path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            config_ts_text = ""

    # Parse transform status from personal-commands.json (instant) or fallback to hex commands check
    transforms_ok = False
    chk_summary = ""
    transform_ids = re.findall(r'^\s*"([a-z0-9-]+)"\s*:\s*\{', config_ts_text, re.MULTILINE)
    if personal_cmds_path.is_file():
        try:
            pc = json.loads(personal_cmds_path.read_text(encoding="utf-8", errors="replace"))
            tlist = pc.get("transformations") or []
            if pc.get("hostState") == "active" and not pc.get("lastReloadError") and tlist:
                transforms_ok = True
                transform_ids = [str(t.get("id") or "") for t in tlist if isinstance(t, dict) and t.get("id")]
                chk_summary = f"active ({len(transform_ids)} transformations)"
        except Exception:
            pass
    if not transforms_ok and hbin:
        rc_chk, chk_out, chk_err = _run_hex(["commands", "check"])
        transforms_ok = rc_chk == 0 and "transformation" in chk_out.lower()
        chk_summary = (chk_out or chk_err)[:240]

    # Extract parity-relevant settings summary
    parity_fields = {
        "version": version,
        "updates.channel": _extract_setting_nested(settings, "updates.channel") or "",
        "transcription.model": _extract_setting_nested(settings, "transcription.model") or "",
        "sound_effects": bool(settings.get("sound_effects")),
        "sound_effect_volume": round(float(settings.get("sound_effect_volume") or 0.0), 2),
        "sound_theme": str(settings.get("sound_theme") or ""),
        "dictation_hotkey": _normalize_hotkey(settings.get("dictation_hotkey")),
        "second_dictation_hotkey": _normalize_hotkey(settings.get("second_dictation_hotkey")),
        "paste_last_hotkey": _normalize_hotkey(settings.get("paste_last_hotkey")),
        "double_tap_lock": bool(settings.get("double_tap_lock")),
        "shortcut_mode": str(settings.get("shortcut_mode") or ""),
        "avoid_bluetooth_microphone": bool(settings.get("avoid_bluetooth_microphone")),
        "release_microphone_while_idle": bool(settings.get("release_microphone_while_idle")),
        "pause_browser_media": bool(settings.get("pause_browser_media")),
        "vocabulary_boost": str(settings.get("vocabulary_boost") or ""),
        "clean_up_what_i_say": bool(settings.get("clean_up_what_i_say")),
        "learn_from_corrections": bool(settings.get("learn_from_corrections")),
        "screen_vocabulary": bool(settings.get("screen_vocabulary")),
        "labs.filler_words": bool(_extract_setting_nested(settings, "labs.filler_words")),
        "labs.spoken_symbols": bool(_extract_setting_nested(settings, "labs.spoken_symbols")),
        "labs.spoken_formatting": bool(_extract_setting_nested(settings, "labs.spoken_formatting")),
        "labs.clipboard_phrase": bool(_extract_setting_nested(settings, "labs.clipboard_phrase")),
        "labs.clipboard_phrase_text": str(_extract_setting_nested(settings, "labs.clipboard_phrase_text") or ""),
        "labs.modes_editor": bool(_extract_setting_nested(settings, "labs.modes_editor")),
        "labs.confirm_long_cancels": bool(_extract_setting_nested(settings, "labs.confirm_long_cancels")),
        "labs.keep_on_clipboard": bool(_extract_setting_nested(settings, "labs.keep_on_clipboard")),
        "labs.live_text": bool(_extract_setting_nested(settings, "labs.live_text")),
        "labs.faster_live_text": bool(_extract_setting_nested(settings, "labs.faster_live_text")),
        "labs.output_fixes": bool(_extract_setting_nested(settings, "labs.output_fixes")),
        "labs.parakeet_ultra": bool(_extract_setting_nested(settings, "labs.parakeet_ultra")),
        "labs.speakers_only": bool(_extract_setting_nested(settings, "labs.speakers_only")),
    }

    dict_proc = settings.get("dictation_processing") or {}
    default_mode = dict_proc.get("default_mode") or {}
    modes = dict_proc.get("modes") or []

    # History entries
    entries: List[dict] = []
    if history_path.is_file():
        try:
            hdata = json.loads(history_path.read_text(encoding="utf-8", errors="replace"))
            raw_entries = hdata.get("entries", []) if isinstance(hdata, dict) else (hdata if isinstance(hdata, list) else [])
            for e in raw_entries[-max_history:]:
                if not isinstance(e, dict):
                    continue
                item = {
                    "host": host,
                    "ts": e.get("timestamp_ms"),
                    "app": str(e.get("application") or ""),
                    "total_ms": e.get("total_ms"),
                    "audio_ms": e.get("audio_ms"),
                    "inference_ms": e.get("inference_ms"),
                    "model": str(e.get("model") or ""),
                    "changed": bool((e.get("raw_text") or "").strip() != (e.get("final_text") or "").strip()),
                }
                if include_raw_texts:
                    item["raw"] = _sanitize_snippet(e.get("raw_text") or "", max_len=600)
                    item["final"] = _sanitize_snippet(e.get("final_text") or "", max_len=600)
                entries.append(item)
        except Exception:
            entries = []

    return {
        "host": host,
        "os": platform.system().lower(),
        "capturedAt": _utc_now_iso(),
        "installed": bool(hbin or settings_path.is_file()),
        "settingsReadable": settings_readable,
        "hexBin": hbin or "",
        "version": version,
        "parity": parity_fields,
        "vocabularyCount": len(vocab),
        "vocabularyHash": _sha256_json(vocab),
        "vocabulary": vocab,
        "dictationProcessingHash": _sha256_json(dict_proc),
        "dictationProcessing": dict_proc,
        "defaultReplacementsCount": len(default_mode.get("replacements") or []),
        "modesCount": len(modes),
        "modeNames": [str(m.get("name") or "") for m in modes if isinstance(m, dict)],
        "transformsOk": transforms_ok,
        "transformsCheckOutput": chk_summary,
        "transformsHash": _sha256_text(config_ts_text.replace("\r\n", "\n").strip()) if config_ts_text else "",
        "transformIds": transform_ids,
        "configTs": config_ts_text,
        "historyCount": len(entries),
        "history": entries,
    }


def _collect_local_user_prompts(days: int = 14, max_prompts: int = 600) -> List[dict]:
    """Scan recent Antigravity USER_EXPLICIT prompts (excluding huge pasted templates)."""
    cutoff = time.time() - (days * 86400) if days > 0 else 0
    host = analytics_mod.get_host_name()
    prompts: List[dict] = []
    brain_root = GEMINI_ROOT / "antigravity" / "brain"
    if not brain_root.is_dir():
        return prompts

    # Sort newest conversations first for speed
    tfiles = []
    for fp in brain_root.glob("*/.system_generated/logs/transcript.jsonl"):
        try:
            mt = fp.stat().st_mtime
            if cutoff and mt < cutoff:
                continue
            tfiles.append((mt, fp))
        except OSError:
            continue
    tfiles.sort(reverse=True)

    for _, fp in tfiles[:220]:
        try:
            with fp.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"USER_EXPLICIT"' not in line or '"USER_INPUT"' not in line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if obj.get("type") != "USER_INPUT" or obj.get("source") != "USER_EXPLICIT":
                        continue
                    raw = str(obj.get("content") or "")
                    m = _USER_REQ_RE.search(raw)
                    txt = (m.group(1) if m else raw).strip()
                    if not txt or len(txt) > 1500:
                        continue
                    if txt.startswith(("You are a ", "# ", "## ", "I use Hex for dictation.", "```")):
                        continue
                    prompts.append({
                        "host": host,
                        "ts": str(obj.get("created_at") or ""),
                        "text": _sanitize_snippet(txt, max_len=600),
                    })
                    if len(prompts) >= max_prompts:
                        return prompts
        except Exception:
            continue
    return prompts


def _discover_workspace_canonical_terms() -> List[Tuple[str, str]]:
    """Gather real canonical project/plugin/entity names from your workspace & Cortex."""
    found: Dict[str, str] = {}
    # 1. Projects folder
    proj_dir = Path.home() / "Projects"
    if proj_dir.is_dir():
        for d in sorted(proj_dir.iterdir()):
            if d.is_dir() and not d.name.startswith((".", "_")):
                found[d.name] = "project"
    # 2. Installed plugins
    if PLUGINS_ROOT.is_dir():
        for d in sorted(PLUGINS_ROOT.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                found[d.name] = "plugin"
    # 3. Cortex entities (read-only)
    if CORTEX_DB.is_file():
        try:
            conn = sqlite3.connect(f"file:{CORTEX_DB}?mode=ro", uri=True)
            for name, etype in conn.execute("SELECT name, entity_type FROM entities LIMIT 400").fetchall():
                nm = str(name or "").strip()
                if 3 <= len(nm) <= 32 and " " not in nm or (len(nm.split()) <= 3 and len(nm) <= 30):
                    if nm.lower() not in _COMMON_WORDS and "@" not in nm:
                        found.setdefault(nm, f"cortex:{etype or 'entity'}")
            conn.close()
        except Exception:
            pass
    return sorted(found.items())


_NON_HEX_PEERS = {"homelab-host", "zima", "android-phone", "pixel"}


def _is_hex_peer(pname: str, pcfg: dict) -> bool:
    if pname.lower() in _NON_HEX_PEERS:
        return False
    if str(pcfg.get("os") or "").lower() == "android":
        return False
    if pcfg.get("headless") is True or pcfg.get("role") == "server":
        return False
    return True


def _peer_reachable(pcfg: dict, timeout: float = 2.0) -> bool:
    """Fast TCP reachability probe so offline dual-boot peers fail in ~2s instead of 35s."""
    url = str(pcfg.get("url") or "")
    if not url.startswith("https://"):
        return False
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        host = parsed.hostname or ""
        port = parsed.port or 443
        if not host:
            return False
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _pull_peer_hex_snapshots() -> Tuple[List[dict], List[dict]]:
    """Fetch remote Hex snapshots from reachable desktop peers over Tailscale Peer Mesh."""
    if not analytics_mod.PEERS_FILE.is_file() or not analytics_mod.TOKEN_FILE.is_file():
        return [], []
    try:
        peers_cfg = json.loads(analytics_mod.PEERS_FILE.read_text(encoding="utf-8", errors="replace"))
        token = analytics_mod.TOKEN_FILE.read_text(encoding="utf-8", errors="replace").strip()
    except Exception as exc:
        return [], [{"peer": "mesh", "ok": False, "error": str(exc)[:180]}]

    self_name = str(peers_cfg.get("self") or analytics_mod.get_host_name())
    peers = peers_cfg.get("peers") or {}
    snapshots: List[dict] = []
    statuses: List[dict] = []

    for pname, pcfg in peers.items():
        if pname == self_name or not _is_hex_peer(pname, pcfg):
            continue
        url = str(pcfg.get("url") or "")
        if not url.startswith("https://"):
            continue
        if not _peer_reachable(pcfg):
            statuses.append({"peer": pname, "ok": False, "error": "offline (dual-boot or asleep)"})
            continue
        py = str(pcfg.get("python") or "python3")
        pdir = str(pcfg.get("plugins_dir") or "~/.gemini/config/plugins").rstrip("/\\")
        cdir = str(pcfg.get("cortex_dir") or "~/.gemini/cortex").rstrip("/\\")
        is_win = str(pcfg.get("os") or "").lower() == "windows"
        sep = "\\" if is_win else "/"
        tag = f"{os.getpid()}_{int(time.time())}"
        out_path = f"{cdir}{sep}.command_deck_hex_snap_{tag}.json"

        if is_win:
            script_path = f"{pdir}\\command-deck\\scripts\\dictation_audit.py"
            cmd = f"& {analytics_mod._ps_quote(py)} -X utf8 {analytics_mod._ps_quote(script_path)} --export-hex-snapshot --out {analytics_mod._ps_quote(out_path)}"
            cleanup_cmd = f"& {analytics_mod._ps_quote(py)} -c 'import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)' {analytics_mod._ps_quote(out_path)}"
        else:
            script_path = f"{pdir}/command-deck/scripts/dictation_audit.py"
            cmd = f'"{py}" -X utf8 "{script_path}" --export-hex-snapshot --out "{out_path}"'
            cleanup_cmd = f'"{py}" -c "import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)" "{out_path}"'

        try:
            res = analytics_mod._mesh_http(pcfg, token, "/v1/exec", {"command": cmd, "timeout": 35}, self_name=self_name, timeout=35)
            if not res.get("ok") or int(res.get("returncode", 1)) != 0:
                err = (res.get("stderr") or res.get("error") or "Peer snapshot error").strip()[:200]
                statuses.append({"peer": pname, "ok": False, "error": err})
                continue
            read_res = analytics_mod._mesh_http(pcfg, token, "/v1/file/read", {"path": out_path}, self_name=self_name, timeout=25)
            try:
                analytics_mod._mesh_http(pcfg, token, "/v1/exec", {"command": cleanup_cmd, "timeout": 10}, self_name=self_name, timeout=10)
            except Exception:
                pass
            if not read_res.get("ok"):
                statuses.append({"peer": pname, "ok": False, "error": "Failed reading peer snapshot"})
                continue
            snap = json.loads(read_res.get("content") or "{}")
            if not snap.get("version") and not snap.get("hexBin"):
                statuses.append({"peer": pname, "ok": True, "skipped": True, "reason": "hex not installed"})
                continue
            snapshots.append(snap)
            statuses.append({
                "peer": pname,
                "ok": True,
                "version": snap.get("version", ""),
                "historyCount": snap.get("historyCount", 0),
                "vocabCount": snap.get("vocabularyCount", 0),
            })
        except Exception as exc:
            statuses.append({"peer": pname, "ok": False, "error": str(exc)[:200]})
    return snapshots, statuses


def compute_parity(local_snap: dict, peer_snaps: List[dict]) -> dict:
    """Compare local Hex state against each reachable desktop peer."""
    if not peer_snaps:
        return {
            "peersChecked": 0,
            "parityPct": 100,
            "aligned": True,
            "diffs": [],
            "hosts": [_compact_host_summary(local_snap)],
        }

    diffs: List[dict] = []
    total_checks = 0
    matched_checks = 0
    lp = local_snap.get("parity") or {}
    lvoc = set((local_snap.get("vocabulary") or {}).keys())

    axes = [
        ("version", "Hex Version"),
        ("updates.channel", "Update Channel"),
        ("transcription.model", "Speech Model"),
        ("sound_theme", "Sound Theme"),
        ("sound_effect_volume", "Sound Volume"),
        ("vocabulary_boost", "Vocabulary Boost"),
        ("clean_up_what_i_say", "Clean Up What I Say"),
        ("labs.filler_words", "Filler Words"),
        ("labs.spoken_symbols", "Spoken Symbols"),
        ("labs.clipboard_phrase", "Clipboard Phrase"),
        ("labs.modes_editor", "Modes Editor"),
    ]

    for ps in peer_snaps:
        phost = ps.get("host") or "peer"
        pp = ps.get("parity") or {}
        for key, label in axes:
            total_checks += 1
            lv = lp.get(key)
            rv = pp.get(key)
            if lv == rv:
                matched_checks += 1
            else:
                diffs.append({
                    "peer": phost,
                    "field": key,
                    "label": label,
                    "local": lv,
                    "remote": rv,
                    "severity": "high" if key in ("version", "transcription.model", "labs.clipboard_phrase", "labs.spoken_symbols") else "medium",
                })
        # Vocabulary hash
        total_checks += 1
        pvoc = set((ps.get("vocabulary") or {}).keys())
        if local_snap.get("vocabularyHash") == ps.get("vocabularyHash"):
            matched_checks += 1
        else:
            only_local = sorted(lvoc - pvoc)[:10]
            only_remote = sorted(pvoc - lvoc)[:10]
            diffs.append({
                "peer": phost,
                "field": "vocabulary",
                "label": "Shared Vocabulary",
                "local": f"{len(lvoc)} terms ({local_snap.get('vocabularyHash', '')[:8]})",
                "remote": f"{len(pvoc)} terms ({ps.get('vocabularyHash', '')[:8]})",
                "detail": f"Missing on {phost}: {', '.join(only_local) or 'none'} | Missing locally: {', '.join(only_remote) or 'none'}",
                "severity": "high",
            })
        # dictation_processing hash
        total_checks += 1
        if local_snap.get("dictationProcessingHash") == ps.get("dictationProcessingHash"):
            matched_checks += 1
        else:
            diffs.append({
                "peer": phost,
                "field": "dictation_processing",
                "label": "Replacements & Modes",
                "local": f"{local_snap.get('defaultReplacementsCount', 0)} repl · {local_snap.get('modesCount', 0)} modes ({local_snap.get('dictationProcessingHash', '')[:8]})",
                "remote": f"{ps.get('defaultReplacementsCount', 0)} repl · {ps.get('modesCount', 0)} modes ({ps.get('dictationProcessingHash', '')[:8]})",
                "severity": "high",
            })
        # hex.config.ts hash
        total_checks += 1
        if local_snap.get("transformsHash") == ps.get("transformsHash"):
            matched_checks += 1
        else:
            diffs.append({
                "peer": phost,
                "field": "hex.config.ts",
                "label": "Custom Transforms (hex.config.ts)",
                "local": f"{len(local_snap.get('transformIds') or [])} transforms ({local_snap.get('transformsHash', '')[:8]})",
                "remote": f"{len(ps.get('transformIds') or [])} transforms ({ps.get('transformsHash', '')[:8]})",
                "severity": "high",
            })

    pct = round((matched_checks / max(1, total_checks)) * 100)
    return {
        "peersChecked": len(peer_snaps),
        "parityPct": pct,
        "aligned": len(diffs) == 0,
        "diffs": diffs,
        "hosts": [_compact_host_summary(local_snap)] + [_compact_host_summary(p) for p in peer_snaps],
    }


def _compact_host_summary(snap: dict) -> dict:
    p = snap.get("parity") or {}
    return {
        "host": snap.get("host", ""),
        "os": snap.get("os", ""),
        "version": snap.get("version", ""),
        "channel": p.get("updates.channel", ""),
        "model": p.get("transcription.model", ""),
        "sound": f"{p.get('sound_theme', '')} ({int(round(float(p.get('sound_effect_volume') or 0) * 100))}%)",
        "vocabBoost": p.get("vocabulary_boost", ""),
        "vocabCount": snap.get("vocabularyCount", 0),
        "replacementsCount": snap.get("defaultReplacementsCount", 0),
        "modesCount": snap.get("modesCount", 0),
        "transformsCount": len(snap.get("transformIds") or []),
        "transformsHash": (snap.get("transformsHash") or "")[:8],
        "dictProcHash": (snap.get("dictationProcessingHash") or "")[:8],
        "historyCount": snap.get("historyCount", 0),
        "fillerWords": p.get("labs.filler_words", False),
        "spokenSymbols": p.get("labs.spoken_symbols", False),
        "clipboardPhrase": p.get("labs.clipboard_phrase", False),
        "cleanUp": p.get("clean_up_what_i_say", False),
    }


def compute_hygiene_checks(local_snap: dict) -> Tuple[int, List[dict]]:
    p = local_snap.get("parity") or {}
    checks = [
        {
            "id": "vocab_populated",
            "label": "Shared Vocabulary Populated",
            "ok": (local_snap.get("vocabularyCount") or 0) >= 20,
            "value": f"{local_snap.get('vocabularyCount', 0)} terms",
            "advice": "Populate domain terms via `hex vocabulary add <term> --sounds-like ...`.",
            "weight": 25,
        },
        {
            "id": "clipboard_phrase_safe",
            "label": "No Clipboard Hijack Phrase",
            "ok": not (p.get("labs.clipboard_phrase") and p.get("labs.clipboard_phrase_text", "").lower() in ("paste it", "paste")),
            "value": "OFF" if not p.get("labs.clipboard_phrase") else f"ON ({p.get('labs.clipboard_phrase_text')})",
            "advice": "Disable labs.clipboard_phrase or avoid common phrases like 'paste it'.",
            "weight": 15,
        },
        {
            "id": "spoken_symbols_off",
            "label": "Spoken Symbols Disabled (Prevents Slash/Hyphen Mangling)",
            "ok": not bool(p.get("labs.spoken_symbols")),
            "value": "OFF" if not p.get("labs.spoken_symbols") else "ON (risk)",
            "advice": "Turn off labs.spoken_symbols so words like 'hyphen' and 'slash' aren't glued into text.",
            "weight": 15,
        },
        {
            "id": "clean_up_safe",
            "label": "No Destructive Auto-Cleanup",
            "ok": not bool(p.get("clean_up_what_i_say")),
            "value": "OFF" if not p.get("clean_up_what_i_say") else "ON (strips 'I mean')",
            "advice": "Keep clean_up_what_i_say off; use labs.filler_words + deterministic hex.config.ts instead.",
            "weight": 10,
        },
        {
            "id": "filler_words_on",
            "label": "Deterministic Filler Removal (um/uh)",
            "ok": bool(p.get("labs.filler_words")),
            "value": "ON" if p.get("labs.filler_words") else "OFF",
            "advice": "Enable labs.filler_words for 0ms um/uh removal.",
            "weight": 10,
        },
        {
            "id": "transforms_loaded",
            "label": "Custom hex.config.ts Transforms Valid",
            "ok": bool(local_snap.get("transformsOk")) and len(local_snap.get("transformIds") or []) >= 2,
            "value": f"{len(local_snap.get('transformIds') or [])} transforms" if local_snap.get("transformsOk") else "Missing/Error",
            "advice": "Install and verify ~/.config/hex/hex.config.ts via `hex commands check`.",
            "weight": 15,
        },
        {
            "id": "modes_configured",
            "label": "App-Specific Dictation Modes Active",
            "ok": (local_snap.get("modesCount") or 0) >= 1,
            "value": ", ".join(local_snap.get("modeNames") or []) or "None",
            "advice": "Configure an AI Agents mode for Antigravity/Grok Bot/Claude.",
            "weight": 10,
        },
    ]
    score = sum(c["weight"] for c in checks if c["ok"])
    return score, checks


def run_full_audit(sync_peers: bool = False, days: int = 14) -> dict:
    """Run a full Hex Dictation & Prompt Audit across local + optional Peer Mesh hosts."""
    local_snap = collect_local_hex_snapshot(max_history=800, include_raw_texts=True)
    peer_snaps: List[dict] = []
    peer_statuses: List[dict] = []
    if sync_peers:
        peer_snaps, peer_statuses = _pull_peer_hex_snapshots()

    all_hex_entries = list(local_snap.get("history") or [])
    for ps in peer_snaps:
        all_hex_entries.extend(ps.get("history") or [])

    local_prompts = _collect_local_user_prompts(days=days, max_prompts=500)

    # Combine corpus for error & vocabulary mining
    hex_texts = [e.get("raw", "") for e in all_hex_entries if e.get("raw")]
    prompt_texts = [p.get("text", "") for p in local_prompts if p.get("text")]

    # Latency & App distribution
    latencies = sorted(int(e["total_ms"]) for e in all_hex_entries if isinstance(e.get("total_ms"), (int, float)))
    p50_ms = latencies[len(latencies) // 2] if latencies else 0
    p90_ms = latencies[int(len(latencies) * 0.9)] if latencies else 0

    app_counts = Counter((e.get("app") or "unknown").lower() for e in all_hex_entries)
    top_apps = [{"app": a, "count": c, "pct": round((c / max(1, len(all_hex_entries))) * 100, 1)} for a, c in app_counts.most_common(8)]
    ai_agent_apps = {"antigravity", "grok bot", "claude", "t3 code (beta)"}
    ai_share_pct = round((sum(c for a, c in app_counts.items() if a in ai_agent_apps) / max(1, len(all_hex_entries))) * 100, 1)

    # Cogency metrics across Hex dictations
    wc_list = [len(t.split()) for t in hex_texts if t.strip()]
    wc_list.sort()
    median_words = wc_list[len(wc_list) // 2] if wc_list else 0
    short_pct = round((sum(1 for w in wc_list if w < 10) / max(1, len(wc_list))) * 100, 1)
    long_pct = round((sum(1 for w in wc_list if w >= 30) / max(1, len(wc_list))) * 100, 1)

    run_on_examples: List[dict] = []
    stutter_count = 0
    filler_count = 0
    missing_q_count = 0
    self_corr_count = 0
    for t in hex_texts:
        sents = [s.strip() for s in re.split(r"[.?!]+", t) if s.strip()]
        max_sent = max((len(s.split()) for s in sents), default=0)
        if max_sent >= 35:
            run_on_examples.append({"words": max_sent, "snippet": _sanitize_snippet(t, 150)})
        if any(m.group(1).lower() not in _DOUBLE_WHITELIST for m in _STUTTER_RE.finditer(t)):
            stutter_count += 1
        if _FILLER_RE.search(t):
            filler_count += 1
        if _INTERROGATIVE_RE.match(t) and not re.search(r"[.?!]$", t.strip()):
            missing_q_count += 1
        if _SELF_CORR_RE.search(t):
            self_corr_count += 1
    run_on_examples.sort(key=lambda x: -x["words"])

    # Existing Hex vocab & replacements (normalized sets, stripping hyphens/spaces too)
    def _norm_term(s: str) -> str:
        return re.sub(r"[\s_\-\.]+", "", str(s or "")).lower()

    existing_vocab = local_snap.get("vocabulary") or {}
    existing_vocab_lower: Set[str] = set()
    existing_vocab_norm: Set[str] = set()
    for term, sounds in existing_vocab.items():
        existing_vocab_lower.add(term.lower())
        existing_vocab_norm.add(_norm_term(term))
        for al in sounds:
            existing_vocab_lower.add(al.lower())
            existing_vocab_norm.add(_norm_term(al))

    dict_proc = local_snap.get("dictationProcessing") or {}
    existing_repl_lower: Set[str] = set()
    for r in ((dict_proc.get("default_mode") or {}).get("replacements") or []):
        if isinstance(r, dict) and r.get("matched_phrase"):
            existing_repl_lower.add(str(r["matched_phrase"]).lower())
    for m in (dict_proc.get("modes") or []):
        for r in (m.get("replacements") or []):
            if isinstance(r, dict) and r.get("matched_phrase"):
                existing_repl_lower.add(str(r["matched_phrase"]).lower())

    # 1. Discover NEW Vocabulary candidates
    vocab_suggestions: List[dict] = []
    seen_sugg: Set[str] = set()
    combined_texts = hex_texts + prompt_texts

    # 1a. Workspace / repo / plugin / Cortex canonical names mentioned in split or raw form, not in vocab
    workspace_terms = _discover_workspace_canonical_terms()
    for cname, source in workspace_terms:
        clow = cname.lower()
        cnorm = _norm_term(cname)
        if clow in existing_vocab_lower or cnorm in existing_vocab_norm or clow in _COMMON_WORDS or clow in _SKIP_HYPHEN_WORKSPACE_VOCAB or len(cname) < 4:
            continue
        # Check hyphen/camel split variants (e.g. "desk-presence" -> "desk presence", "MediaHub" -> "media hub")
        split_v = re.sub(r"[-_]+", " ", cname)
        split_v = re.sub(r"([a-z])([A-Z])", r"\1 \2", split_v).strip()
        pats = [re.escape(cname)]
        if split_v.lower() != clow:
            pats.append(re.escape(split_v))
        rx = re.compile(r"\b(?:" + "|".join(pats) + r")\b", re.IGNORECASE)
        hits = []
        for t in combined_texts:
            if rx.search(t):
                hits.append(t)
        if len(hits) >= 2 and clow not in seen_sugg:
            seen_sugg.add(clow)
            sounds = split_v if split_v.lower() != clow else ""
            vocab_suggestions.append({
                "term": cname,
                "soundsLike": sounds,
                "hits": len(hits),
                "source": source,
                "reason": f"Workspace {source} term appeared {len(hits)}× in recent prompts but isn't in Hex vocabulary.",
                "sample": _sanitize_snippet(hits[0], 120),
            })

    # 1b. Recurring proper nouns / technical CamelCase or ALLCAPS tokens in Hex dictations not yet in vocab
    token_counts: Counter = Counter()
    token_samples: Dict[str, str] = {}
    for t in hex_texts:
        # CamelCase or brand-like tokens (e.g. "Bitmagnet", "Torznab", "BetterDisplay", "IINA", "Sysmon64")
        for m in re.finditer(r"\b(?:[A-Z][a-z]+[A-Z][A-Za-z0-9]*|[A-Z]{2,}[0-9]{0,2}|[A-Z][a-z]{3,}(?:\.[a-z]{2,4})?)\b", t):
            tok = m.group(0)
            tl = tok.lower()
            tnorm = _norm_term(tok)
            # Skip sentence-start single capitalized plain words (beginning of text or after . ? ! :)
            if tok[1:].islower():
                if m.start() == 0:
                    continue
                prev = t[max(0, m.start() - 3):m.start()]
                if re.search(r"[.?!:\n]\s*$", prev):
                    continue
            if tl in _COMMON_WORDS or tl in existing_vocab_lower or tnorm in existing_vocab_norm or tl in existing_repl_lower or tl in seen_sugg:
                continue
            if len(tok) < 3 or tok.isdigit():
                continue
            token_counts[tok] += 1
            token_samples.setdefault(tok, _sanitize_snippet(t, 120))

    for tok, cnt in token_counts.most_common(30):
        if cnt >= 2 and tok.lower() not in seen_sugg and tok.lower() not in existing_vocab_lower:
            seen_sugg.add(tok.lower())
            vocab_suggestions.append({
                "term": tok,
                "soundsLike": "",
                "hits": cnt,
                "source": "recent-dictations",
                "reason": f"Repeated {cnt}× in recent Hex dictations; not yet in shared vocabulary.",
                "sample": token_samples.get(tok, ""),
            })
    vocab_suggestions.sort(key=lambda x: (-x["hits"], x["term"].lower()))
    vocab_suggestions = vocab_suggestions[:18]

    # 2. Discover NEW Replacement candidates (only items NOT already in replacements!)
    replacement_suggestions: List[dict] = []
    for pat, matched_phrase, output, reason in COMPOUND_REPLACEMENT_CANDIDATES:
        if matched_phrase.lower() in existing_repl_lower:
            continue
        rx = re.compile(pat, re.IGNORECASE)
        hits = [t for t in hex_texts if rx.search(t)]
        if hits:
            replacement_suggestions.append({
                "matchedPhrase": matched_phrase,
                "output": output,
                "hits": len(hits),
                "reason": reason,
                "sample": _sanitize_snippet(hits[0], 120),
            })

    # 3. Skill-Activation coverage across recent dictations
    config_ts_lower = (local_snap.get("configTs") or "").lower()
    routes_cfg = analytics_mod.load_auto_routes()
    routed_skills = {
        str(r.get("skill") or "").strip().lstrip("/").lower()
        for r in (routes_cfg.get("rules") or [])
        if r.get("enabled", True)
    }
    skill_opportunities: List[dict] = []
    for slug, slash_cmd, pat, desc in SKILL_ACTIVATION_CATALOG:
        rx = re.compile(pat, re.IGNORECASE)
        hits = sum(1 for t in combined_texts if rx.search(t))
        in_hex_ts = f'"{slash_cmd}"' in config_ts_lower or f"/{slug}" in config_ts_lower
        in_autoroute = slug in routed_skills
        skill_opportunities.append({
            "skill": slug,
            "slash": slash_cmd,
            "description": desc,
            "spokenHits": hits,
            "hexWired": in_hex_ts,
            "autoRouted": in_autoroute,
        })
    skill_opportunities.sort(key=lambda x: (-x["spokenHits"], x["skill"]))

    # 3b. Post-Dictation Human-Edit & Retry Diff Miner (Wave 4 Hex Studio)
    post_dictation_edits = mine_post_dictation_edits(all_hex_entries, local_prompts)

    # 4. Hygiene & Parity
    hygiene_score, hygiene_checks = compute_hygiene_checks(local_snap)
    parity = compute_parity(local_snap, peer_snaps)

    # 5. Concrete Prompt Cogency Coaching Tips
    coaching_tips: List[dict] = []
    if len(run_on_examples) >= 5:
        coaching_tips.append({
            "severity": "medium",
            "title": f"{len(run_on_examples)} long unpunctuated run-on dictations (>=35 words/sentence)",
            "detail": "When listing 3+ requirements by voice, say 'new line' (spoken formatting is ON) or open with 'Make a plan...' (/plan) or 'Grill me...' (/grill-me) so the agent breaks down constraints cleanly before acting.",
        })
    if missing_q_count >= 10:
        coaching_tips.append({
            "severity": "low",
            "title": f"{missing_q_count} questions lacked a trailing '?' in raw Parakeet output",
            "detail": "Handled automatically now by your hex.config.ts `question-mark-restore` transform (<1ms).",
        })
    if stutter_count >= 5:
        coaching_tips.append({
            "severity": "low",
            "title": f"{stutter_count} doubled-word stutters detected in raw speech",
            "detail": "Handled automatically now by your hex.config.ts `dedup-stutters` transform (<1ms).",
        })
    unreachable_peers = [p.get("peer", "peer") for p in peer_statuses if not p.get("ok")]
    if unreachable_peers:
        coaching_tips.append({
            "severity": "medium",
            "title": f"Peer unreachable during audit: {', '.join(unreachable_peers)}",
            "detail": f"Could not pull live Hex snapshot from {', '.join(unreachable_peers)} (likely asleep or booted into another OS). Run 'Sync Hex Parity Across Mesh' once it is back on macOS.",
        })
    if not parity.get("aligned", True):
        coaching_tips.append({
            "severity": "high",
            "title": f"Cross-machine Hex drift detected ({len(parity.get('diffs') or [])} differences)",
            "detail": "Click 'Sync Hex Parity Across Mesh' to mirror vocabulary, sound effects, modes, and hex.config.ts 1:1 across win-host and mac-host.",
        })
    if vocab_suggestions:
        coaching_tips.append({
            "severity": "medium",
            "title": f"{len(vocab_suggestions)} new candidate terms discovered from recent prompts",
            "detail": "Review the top candidates below and click '+ Add Vocab' to push them to both machines immediately.",
        })
    if not coaching_tips:
        coaching_tips.append({
            "severity": "ok",
            "title": "Dictation pipeline is healthy and aligned across the mesh",
            "detail": f"Health {hygiene_score}/100 · {local_snap.get('vocabularyCount', 0)} shared terms · {len(local_snap.get('transformIds') or [])} deterministic transforms (<1ms).",
        })

    # Load previous history rollups for trend tracking
    prev_history: List[dict] = []
    if AUDIT_CACHE_FILE.is_file():
        try:
            old = json.loads(AUDIT_CACHE_FILE.read_text(encoding="utf-8", errors="replace"))
            prev_history = list(old.get("weeklyHistory") or [])[-11:]
        except Exception:
            prev_history = []

    run_ts = _utc_now_iso()
    trend_point = {
        "ts": run_ts,
        "healthScore": hygiene_score,
        "parityPct": parity["parityPct"],
        "vocabCount": local_snap.get("vocabularyCount", 0),
        "dictationsScanned": len(all_hex_entries),
        "p50Ms": p50_ms,
        "newVocabCount": len(vocab_suggestions),
        "newReplCount": len(replacement_suggestions),
    }
    weekly_history = prev_history + [trend_point]

    report = {
        "version": 1,
        "generatedAt": run_ts,
        "localHost": local_snap.get("host", ""),
        "days": days,
        "peerSync": peer_statuses,
        "summary": {
            "healthScore": hygiene_score,
            "parityPct": parity["parityPct"],
            "parityAligned": parity["aligned"],
            "dictationsScanned": len(all_hex_entries),
            "promptsScanned": len(local_prompts),
            "p50Ms": p50_ms,
            "p90Ms": p90_ms,
            "aiAgentSharePct": ai_share_pct,
            "medianWords": median_words,
            "shortPct": short_pct,
            "longPct": long_pct,
            "vocabCount": local_snap.get("vocabularyCount", 0),
            "replacementsCount": local_snap.get("defaultReplacementsCount", 0),
            "modesCount": local_snap.get("modesCount", 0),
            "transformsCount": len(local_snap.get("transformIds") or []),
            "runOnCount": len(run_on_examples),
            "stutterCount": stutter_count,
            "fillerCount": filler_count,
            "missingQCount": missing_q_count,
            "selfCorrectionCount": self_corr_count,
            "newVocabCount": len(vocab_suggestions),
            "newReplCount": len(replacement_suggestions),
            "skillsWiredCount": sum(1 for s in skill_opportunities if s["hexWired"]),
            "skillsTotalCatalog": len(skill_opportunities),
        },
        "topApps": top_apps,
        "hygieneChecks": hygiene_checks,
        "parity": parity,
        "vocabSuggestions": vocab_suggestions,
        "replacementSuggestions": replacement_suggestions,
        "postDictationEdits": post_dictation_edits,
        "skillOpportunities": skill_opportunities,
        "runOnExamples": run_on_examples[:6],
        "coachingTips": coaching_tips,
        "weeklyHistory": weekly_history[-12:],
    }

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = AUDIT_CACHE_FILE.with_suffix(".json.tmp")
    tmp.touch(mode=0o600)  # the report quotes dictated sentences
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(AUDIT_CACHE_FILE)
    return report


def load_cached_audit(auto_run_if_missing: bool = True) -> dict:
    if AUDIT_CACHE_FILE.is_file():
        try:
            data = json.loads(AUDIT_CACHE_FILE.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict) and data.get("summary"):
                return data
        except Exception:
            pass
    if auto_run_if_missing:
        return run_full_audit(sync_peers=False, days=14)
    return {"summary": {}, "parity": {"hosts": [], "diffs": []}, "vocabSuggestions": [], "replacementSuggestions": [], "postDictationEdits": []}


# ---------------------------------------------------------------------------
# Wave 4: Post-Dictation Edit Diff Miner, QuickJS 4-Stage Sandbox & Drills
# ---------------------------------------------------------------------------

def _parse_iso_epoch_ms(ts_val: Any) -> Optional[float]:
    if isinstance(ts_val, (int, float)) and ts_val > 0:
        return float(ts_val) if ts_val > 1e11 else float(ts_val) * 1000.0
    s = str(ts_val or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp() * 1000.0
    except Exception:
        return None


def _extract_word_diffs(before_text: str, after_text: str) -> List[Tuple[str, str]]:
    """Extract clean word/short-phrase substitutions between raw dictation and edited prompt."""
    a_toks = re.findall(r"[A-Za-z0-9_./+-]+", before_text)
    b_toks = re.findall(r"[A-Za-z0-9_./+-]+", after_text)
    if not a_toks or not b_toks:
        return []
    sm = difflib.SequenceMatcher(None, [t.lower() for t in a_toks], [t.lower() for t in b_toks])
    pairs: List[Tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "replace":
            continue
        if (i2 - i1) > 3 or (j2 - j1) > 3:
            continue
        heard = " ".join(a_toks[i1:i2]).strip()
        corr = " ".join(b_toks[j1:j2]).strip()
        if not heard or not corr or heard.lower() == corr.lower():
            continue
        if len(heard) < 2 or len(corr) < 2 or len(heard) > 40 or len(corr) > 40:
            continue
        if heard.isdigit() and corr.isdigit():
            continue
        pairs.append((heard, corr))
    return pairs


def mine_post_dictation_edits(hex_entries: List[dict], user_prompts: List[dict]) -> List[dict]:
    """Mine real mishearings from (1) history.json -> USER_EXPLICIT edits (0<dt<=90s) & (2) <=14s retry pairs."""
    agg: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def _record(heard: str, corr: str, source: str, sample: str) -> None:
        h_clean = _sanitize_snippet(heard, 48)
        c_clean = _sanitize_snippet(corr, 48)
        if not h_clean or not c_clean or h_clean.lower() == c_clean.lower():
            return
        if "[email]" in h_clean or "[secret]" in h_clean or "[redacted]" in h_clean or "[email]" in c_clean or "[secret]" in c_clean:
            return
        key = (h_clean.lower(), c_clean.lower())
        rec = agg.get(key)
        if rec is None:
            route_kind = "replacement" if (" " in h_clean or "-" in c_clean or "/" in c_clean) else "vocab"
            rec = {
                "heard": h_clean,
                "corrected": c_clean,
                "count": 0,
                "source": source,
                "routeKind": route_kind,
                "sample": _sanitize_snippet(sample, 130),
            }
            agg[key] = rec
        rec["count"] += 1

    # 1. Align Hex history entries against USER_EXPLICIT prompts within (0, 90s]
    prompt_pts: List[Tuple[float, str]] = []
    for p in user_prompts or []:
        t_ms = _parse_iso_epoch_ms(p.get("ts"))
        txt = str(p.get("text") or "").strip()
        if t_ms and txt:
            prompt_pts.append((t_ms, txt))
    prompt_pts.sort(key=lambda x: x[0])

    hex_pts: List[Tuple[float, str]] = []
    for e in hex_entries or []:
        t_ms = _parse_iso_epoch_ms(e.get("ts"))
        txt = str(e.get("final") or e.get("raw") or "").strip()
        if t_ms and txt:
            hex_pts.append((t_ms, txt))
    hex_pts.sort(key=lambda x: x[0])

    for ht, htxt in hex_pts:
        h_low = htxt.lower()
        for pt, ptxt in prompt_pts:
            dt = pt - ht
            if dt <= 0:
                continue
            if dt > 90_000:
                break
            sim = difflib.SequenceMatcher(None, h_low, ptxt.lower()).ratio()
            if 0.55 <= sim < 1.0 and h_low != ptxt.lower():
                for heard, corr in _extract_word_diffs(htxt, ptxt):
                    _record(heard, corr, "prompt-edit", ptxt)
                break

    # 2. Consecutive Hex retry pairs (<= 14s apart, similarity 0.55..<1.0)
    for i in range(len(hex_pts) - 1):
        t1, txt1 = hex_pts[i]
        t2, txt2 = hex_pts[i + 1]
        dt = t2 - t1
        if 0 < dt <= 14_000 and txt1.lower() != txt2.lower():
            sim = difflib.SequenceMatcher(None, txt1.lower(), txt2.lower()).ratio()
            if 0.55 <= sim < 1.0:
                for heard, corr in _extract_word_diffs(txt1, txt2):
                    _record(heard, corr, "retry-pair", txt2)

    out = sorted(agg.values(), key=lambda x: (-x["count"], x["heard"].lower()))
    return out[:20]


def run_quickjs_sandbox(phrase: str, config_path: Optional[Path] = None) -> dict:
    """Trace an input phrase across all 4 deterministic hex.config.ts transform stages via Node."""
    cfg_p = config_path or get_hex_config_ts_path()
    if not cfg_p.is_file():
        return {"ok": False, "error": f"Hex transform config not found at {cfg_p}", "stages": []}
    node_bin = shutil.which("node")
    if not node_bin:
        return {"ok": False, "error": "node runtime not found on PATH", "stages": []}

    runner = (
        'import fs from "node:fs"; import { stripTypeScriptTypes } from "node:module"; import vm from "node:vm";\n'
        'const cfgPath = process.argv[1]; const phrase = process.argv[2] || "";\n'
        'const rawTs = fs.readFileSync(cfgPath, "utf8");\n'
        'const stripped = typeof stripTypeScriptTypes === "function" ? stripTypeScriptTypes(rawTs, { mode: "strip" }) : rawTs;\n'
        'const jsCode = stripped.replace(/^import\\s+.*$/gm, "").replace(/export\\s+default\\s+defineHexConfig\\(/, "module.exports = (");\n'
        'const ctx = { module: { exports: null } }; vm.runInNewContext(jsCode, ctx);\n'
        'const t = ctx.module.exports.transformations || {};\n'
        'const order = ["dedup-stutters", "skill-activations", "contextual-tech-polish", "question-mark-restore"];\n'
        'const t0 = Date.now(); let cur = phrase; const stages = [];\n'
        'for (const name of order) {\n'
        '  const fn = t[name] && t[name].transform;\n'
        '  const next = typeof fn === "function" ? String(fn(cur)) : cur;\n'
        '  stages.push({ name, output: next, changed: next !== cur });\n'
        '  cur = next;\n'
        '}\n'
        'console.log(JSON.stringify({ ok: true, input: phrase, finalOutput: cur, stages, durationMs: Date.now() - t0 }));\n'
    )
    try:
        proc = subprocess.run(
            [node_bin, "--input-type=module", "-e", runner, str(cfg_p), str(phrase or "")],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            return {"ok": False, "error": (proc.stderr or proc.stdout or f"rc={proc.returncode}")[:240], "stages": []}
        return json.loads((proc.stdout or "").strip())
    except Exception as exc:
        return {"ok": False, "error": str(exc), "stages": []}


def run_transform_regressions(config_path: Optional[Path] = None) -> dict:
    """Run Command Deck's 57+ Hex QuickJS regression test suite with --json output."""
    node_bin = shutil.which("node")
    if not node_bin:
        return {"ok": False, "error": "node runtime not found on PATH", "passed": 0, "failed": 0, "total": 0, "cases": []}
    test_script = SCRIPT_DIR.parent / "tests" / "test_hex_transforms.mjs"
    if not test_script.is_file():
        return {"ok": False, "error": f"Test script missing: {test_script}", "passed": 0, "failed": 0, "total": 0, "cases": []}
    cmd = [node_bin, str(test_script), "--json"]
    if config_path is not None:
        cmd.append(str(config_path))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        raw = (proc.stdout or "").strip()
        if raw:
            return json.loads(raw)
        return {"ok": False, "error": (proc.stderr or f"rc={proc.returncode}")[:240], "passed": 0, "failed": 0, "total": 0, "cases": []}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "passed": 0, "failed": 0, "total": 0, "cases": []}


def record_drill_attempt(target: str, matched: bool, *, state_path: Optional[Path] = None) -> dict:
    """Persist Hex Spoken-Slash & Phonetic Flashcard drill streaks (0600)."""
    sp = state_path or (DATA_DIR / "hex_drill_state.json")
    data: Dict[str, Any] = {"version": 1, "cards": {}}
    if sp.is_file():
        try:
            raw = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("cards"), dict):
                data = raw
        except Exception:
            pass
    key = str(target or "").strip()
    if not key:
        return {"ok": False, "error": "target is required"}
    card = data["cards"].get(key) or {"attempts": 0, "matches": 0, "streak": 0, "bestStreak": 0}
    card["attempts"] = int(card.get("attempts") or 0) + 1
    if matched:
        card["matches"] = int(card.get("matches") or 0) + 1
        card["streak"] = int(card.get("streak") or 0) + 1
        card["bestStreak"] = max(int(card.get("bestStreak") or 0), card["streak"])
    else:
        card["streak"] = 0
    card["lastAt"] = _utc_now_iso()
    data["cards"][key] = card
    sp.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = sp.with_name(f".{sp.name}.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, sp)
    return {"ok": True, "target": key, "card": card}


# ---------------------------------------------------------------------------
# Live Mutators (Local + Cross-Peer Parity Sync)
# ---------------------------------------------------------------------------

def _replace_file(path: Path, data: bytes) -> None:
    path = path.resolve()  # keep a symlink into a dotfiles checkout intact
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _require_readable_settings(snap: dict) -> None:
    """Without this, an unreadable settings.json looks like an empty one and gets written back as such."""
    if not snap.get("settingsReadable"):
        raise RuntimeError("Hex settings.json is missing or unreadable; nothing was changed. Open Hex once, then retry.")


def apply_parity_bundle(bundle: dict) -> dict:
    """Apply a canonical Hex config bundle locally using Hex's official live CLI."""
    hbin = find_hex_bin()
    if not hbin:
        return {"ok": False, "error": "hex CLI not found on this host"}
    is_mac = platform.system() == "Darwin"

    # 1. Write hex.config.ts first so transformations exist when modes reference them
    cfg_ts = bundle.get("configTs")
    ts_ok = True
    if isinstance(cfg_ts, str) and cfg_ts.strip():
        ts_path = get_hex_config_ts_path()
        if not ts_path.parent.exists():
            _run_hex(["commands", "init"])
        ts_path.parent.mkdir(parents=True, exist_ok=True)
        previous = ts_path.read_bytes() if ts_path.is_file() else None
        _replace_file(ts_path, cfg_ts.encode("utf-8"))
        rc_chk, _, _ = _run_hex(["commands", "check"])
        ts_ok = rc_chk == 0
        if not ts_ok and previous is not None:
            _replace_file(ts_path, previous)

    # 2. Apply shared scalar settings
    parity = bundle.get("parity") or {}
    set_ok, set_warn = 0, 0
    for key in PARITY_KEYS_SHARED:
        if key not in parity or parity[key] is None or parity[key] == "":
            continue
        val = parity[key]
        if isinstance(val, bool):
            sval = "on" if val else "off"
        else:
            sval = str(val)
        rc, _, _ = _run_hex(["settings", "set", key, sval])
        if rc == 0:
            set_ok += 1
        else:
            set_warn += 1
    if is_mac:
        for mk in ("learn_from_corrections", "screen_vocabulary", "labs.smart_spacing", "labs.voice_isolation", "labs.return_to_app"):
            _run_hex(["settings", "set", mk, "true"])

    # 3. Sync vocabulary (additive merge + sounds-like)
    vocab = bundle.get("vocabulary") or {}
    v_ok = 0
    for term, sounds in vocab.items():
        args = ["vocabulary", "add", str(term)]
        if isinstance(sounds, list) and sounds:
            args += ["--sounds-like", ",".join(str(x) for x in sounds if str(x).strip())]
        rc, _, _ = _run_hex(args)
        if rc == 0:
            v_ok += 1

    # 4. Sync dictation_processing (default_mode + modes)
    dp = bundle.get("dictationProcessing") or {}
    dm_rc, md_rc = 0, 0
    if isinstance(dp.get("default_mode"), dict):
        dm_rc, _, _ = _run_hex(["settings", "set", "dictation_processing.default_mode", json.dumps(dp["default_mode"], ensure_ascii=False)])
    if isinstance(dp.get("modes"), list):
        md_rc, _, _ = _run_hex(["settings", "set", "dictation_processing.modes", json.dumps(dp["modes"], ensure_ascii=False)])

    return {
        "ok": ts_ok and dm_rc == 0 and md_rc == 0,
        "host": analytics_mod.get_host_name(),
        "settingsApplied": set_ok,
        "settingsSkipped": set_warn,
        "vocabApplied": v_ok,
        "transformsOk": ts_ok,
        "defaultModeOk": dm_rc == 0,
        "modesOk": md_rc == 0,
    }


def _push_bundle_to_peers(bundle: dict) -> List[dict]:
    if not analytics_mod.PEERS_FILE.is_file() or not analytics_mod.TOKEN_FILE.is_file():
        return []
    try:
        peers_cfg = json.loads(analytics_mod.PEERS_FILE.read_text(encoding="utf-8", errors="replace"))
        token = analytics_mod.TOKEN_FILE.read_text(encoding="utf-8", errors="replace").strip()
    except Exception as exc:
        return [{"peer": "mesh", "ok": False, "error": str(exc)[:180]}]

    self_name = str(peers_cfg.get("self") or analytics_mod.get_host_name())
    peers = peers_cfg.get("peers") or {}
    results: List[dict] = []
    bundle_json = json.dumps(bundle, ensure_ascii=False)

    for pname, pcfg in peers.items():
        if pname == self_name or not _is_hex_peer(pname, pcfg):
            continue
        url = str(pcfg.get("url") or "")
        if not url.startswith("https://"):
            continue
        if not _peer_reachable(pcfg):
            results.append({"peer": pname, "ok": False, "skipped": True, "error": "offline (dual-boot or asleep)"})
            continue
        py = str(pcfg.get("python") or "python3")
        pdir = str(pcfg.get("plugins_dir") or "~/.gemini/config/plugins").rstrip("/\\")
        cdir = str(pcfg.get("cortex_dir") or "~/.gemini/cortex").rstrip("/\\")
        is_win = str(pcfg.get("os") or "").lower() == "windows"
        sep = "\\" if is_win else "/"
        tag = f"{os.getpid()}_{int(time.time())}"
        remote_bundle = f"{cdir}{sep}.hex_parity_bundle_{tag}.json"

        try:
            wr = analytics_mod._mesh_http(
                pcfg, token, "/v1/file/write",
                {"path": remote_bundle, "content": bundle_json},
                self_name=self_name, timeout=25,
            )
            if not wr.get("ok"):
                results.append({"peer": pname, "ok": False, "error": "Failed writing bundle"})
                continue
            if is_win:
                script_path = f"{pdir}\\command-deck\\scripts\\dictation_audit.py"
                cmd = f"& {analytics_mod._ps_quote(py)} -X utf8 {analytics_mod._ps_quote(script_path)} --apply-parity-bundle {analytics_mod._ps_quote(remote_bundle)}"
                cleanup_cmd = f"& {analytics_mod._ps_quote(py)} -c 'import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)' {analytics_mod._ps_quote(remote_bundle)}"
            else:
                script_path = f"{pdir}/command-deck/scripts/dictation_audit.py"
                cmd = f'"{py}" -X utf8 "{script_path}" --apply-parity-bundle "{remote_bundle}"'
                cleanup_cmd = f'"{py}" -c "import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)" "{remote_bundle}"'

            ex = analytics_mod._mesh_http(pcfg, token, "/v1/exec", {"command": cmd, "timeout": 45}, self_name=self_name, timeout=45)
            try:
                analytics_mod._mesh_http(pcfg, token, "/v1/exec", {"command": cleanup_cmd, "timeout": 10}, self_name=self_name, timeout=10)
            except Exception:
                pass
            if ex.get("ok") and int(ex.get("returncode", 1)) == 0:
                try:
                    parsed = json.loads((ex.get("stdout") or "").strip().splitlines()[-1])
                except Exception:
                    parsed = {"ok": True}
                results.append({"peer": pname, "ok": bool(parsed.get("ok", True)), "result": parsed})
            else:
                results.append({"peer": pname, "ok": False, "error": (ex.get("stderr") or ex.get("error") or "Apply failed")[:200]})
        except Exception as exc:
            results.append({"peer": pname, "ok": False, "error": str(exc)[:200]})
    return results


def add_vocab_everywhere(term: str, sounds_like: str = "", sync_peers: bool = True) -> dict:
    clean_term = str(term or "").strip()
    if not clean_term:
        raise ValueError("term is required")
    clean_sounds = ",".join(x.strip() for x in str(sounds_like or "").split(",") if x.strip())
    args = ["vocabulary", "add", clean_term]
    if clean_sounds:
        args += ["--sounds-like", clean_sounds]
    rc, out, err = _run_hex(args)
    if rc != 0:
        raise RuntimeError(f"hex vocabulary add failed: {err or out}")

    peer_res = []
    if sync_peers:
        bundle = {
            "vocabulary": {clean_term: [x.strip() for x in clean_sounds.split(",") if x.strip()]},
        }
        peer_res = _push_bundle_to_peers(bundle)
    audit = run_full_audit(sync_peers=False, days=14)
    return {"ok": True, "term": clean_term, "soundsLike": clean_sounds, "peers": peer_res, "audit": audit}


def add_replacement_everywhere(matched_phrase: str, output: str, sync_peers: bool = True) -> dict:
    mp = str(matched_phrase or "").strip()
    out_txt = str(output or "").strip()
    if not mp or not out_txt:
        raise ValueError("matched_phrase and output are required")
    snap = collect_local_hex_snapshot(max_history=5, include_raw_texts=False)
    _require_readable_settings(snap)
    dp = snap.get("dictationProcessing") or {}
    dm = dict(dp.get("default_mode") or {"name": "Global", "applications": [], "browser_hosts": [], "replacements": [], "transformations": []})
    repls = list(dm.get("replacements") or [])
    if not any(isinstance(r, dict) and str(r.get("matched_phrase") or "").lower() == mp.lower() for r in repls):
        repls.append({"matched_phrase": mp, "output": out_txt})
    dm["replacements"] = repls
    rc, so, se = _run_hex(["settings", "set", "dictation_processing.default_mode", json.dumps(dm, ensure_ascii=False)])
    if rc != 0:
        raise RuntimeError(f"hex settings set failed: {se or so}")

    peer_res = []
    if sync_peers:
        peer_res = _push_bundle_to_peers({"dictationProcessing": {"default_mode": dm}})
    audit = run_full_audit(sync_peers=False, days=14)
    return {"ok": True, "matchedPhrase": mp, "output": out_txt, "peers": peer_res, "audit": audit}


def sync_hex_parity_to_peers() -> dict:
    snap = collect_local_hex_snapshot(max_history=10, include_raw_texts=False)
    _require_readable_settings(snap)
    bundle = {
        "parity": snap.get("parity"),
        "vocabulary": snap.get("vocabulary"),
        "dictationProcessing": snap.get("dictationProcessing"),
        "configTs": snap.get("configTs"),
    }
    peer_res = _push_bundle_to_peers(bundle)
    audit = run_full_audit(sync_peers=True, days=14)
    online_res = [r for r in peer_res if not r.get("skipped")]
    return {"ok": all(r.get("ok") for r in online_res) or not online_res, "peers": peer_res, "audit": audit}


def write_markdown_report(audit: dict) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    day = datetime.now().strftime("%Y-%m-%d")
    fp = REPORTS_DIR / f"{day}_hex_dictation_audit.md"
    s = audit.get("summary") or {}
    lines = [
        f"# Weekly Hex Dictation & Prompt Audit ({day})",
        "",
        f"- **Generated:** `{audit.get('generatedAt', '')}` on `{audit.get('localHost', '')}`",
        f"- **Health Score:** `{s.get('healthScore', 0)}/100` · **Cross-Host Parity:** `{s.get('parityPct', 100)}%`",
        f"- **Corpus:** `{s.get('dictationsScanned', 0)}` Hex dictations (`p50={s.get('p50Ms', 0)}ms`, `p90={s.get('p90Ms', 0)}ms`) + `{s.get('promptsScanned', 0)}` prompts",
        f"- **Active Stack:** `{s.get('vocabCount', 0)}` vocab terms · `{s.get('replacementsCount', 0)}` replacements · `{s.get('modesCount', 0)}` modes · `{s.get('transformsCount', 0)}` transforms · `{s.get('skillsWiredCount', 0)}/{s.get('skillsTotalCatalog', 0)}` skills wired",
        "",
    ]
    diffs = (audit.get("parity") or {}).get("diffs") or []
    if diffs:
        lines.append("## Parity Drift")
        for d in diffs:
            lines.append(f"- **{d.get('label')}** ({d.get('peer')}): local=`{d.get('local')}` vs remote=`{d.get('remote')}`")
        lines.append("")
    vs = audit.get("vocabSuggestions") or []
    if vs:
        lines.append("## New Vocabulary Candidates")
        for v in vs[:12]:
            sl = f" (`--sounds-like \"{v['soundsLike']}\"`)" if v.get("soundsLike") else ""
            lines.append(f"- **`{v['term']}`**{sl} — {v['hits']}× ({v.get('source', '')}): {v.get('reason', '')}")
        lines.append("")
    rs = audit.get("replacementSuggestions") or []
    if rs:
        lines.append("## New Replacement Candidates")
        for r in rs[:10]:
            lines.append(f"- `{r['matchedPhrase']}` → `{r['output']}` ({r['hits']}×): {r.get('reason', '')}")
        lines.append("")
    fp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return fp


def _notify_if_actionable(audit: dict) -> None:
    s = audit.get("summary") or {}
    diffs = (audit.get("parity") or {}).get("diffs") or []
    n_new = int(s.get("newVocabCount", 0)) + int(s.get("newReplCount", 0))
    if not diffs and n_new < 2:
        return
    msg = f"Weekly Hex Audit: {n_new} new vocab/replacement suggestions, {len(diffs)} parity diffs. Open Command Deck -> Dictation Audit."
    try:
        if platform.system() == "Windows":
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$n = New-Object System.Windows.Forms.NotifyIcon; "
                "$n.Icon = [System.Drawing.SystemIcons]::Information; $n.Visible = $true; "
                f"$n.ShowBalloonTip(5000, 'Command Deck Dictation Audit', '{msg.replace(chr(39), '')}', [System.Windows.Forms.ToolTipIcon]::Info); "
                "Start-Sleep -Milliseconds 1500; $n.Dispose()"
            )
            subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps], timeout=10, capture_output=True)
        elif platform.system() == "Darwin":
            subprocess.run(
                ["osascript", "-e", f'display notification "{msg}" with title "Command Deck Dictation Audit"'],
                timeout=8, capture_output=True,
            )
        elif shutil.which("notify-send"):
            subprocess.run(
                ["notify-send", "-a", "Command Deck", "Command Deck Dictation Audit", msg],
                timeout=5, capture_output=True,
            )
    except Exception:
        pass


def main() -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    p = argparse.ArgumentParser(description="Command Deck Hex Dictation & Prompt Audit Engine")
    p.add_argument("--run", action="store_true", help="Run full dictation & prompt audit and save cache")
    p.add_argument("--sync-peers", action="store_true", help="Include remote Peer Mesh hosts in audit")
    p.add_argument("--days", type=int, default=14, help="Prompt lookback window in days")
    p.add_argument("--export-hex-snapshot", action="store_true", help="Export local Hex snapshot JSON for Peer Mesh")
    p.add_argument("--out", default="", help="Output file path for --export-hex-snapshot")
    p.add_argument("--apply-parity-bundle", default="", help="Apply canonical Hex parity bundle JSON locally")
    p.add_argument("--sync-parity", action="store_true", help="Push local Hex config parity to all reachable peers")
    p.add_argument("--write-report", action="store_true", help="Write weekly Markdown report under ~/.config/command-deck/reports")
    p.add_argument("--notify", action="store_true", help="Notify user if new suggestions or drift were found")
    ns = p.parse_args()

    if ns.export_hex_snapshot:
        snap = collect_local_hex_snapshot(max_history=600, include_raw_texts=True)
        raw = json.dumps(snap, separators=(",", ":"), ensure_ascii=False)
        if ns.out:
            out_fp = Path(os.path.expanduser(ns.out))
            out_fp.parent.mkdir(parents=True, exist_ok=True)
            out_fp.write_text(raw, encoding="utf-8")
            print(json.dumps({"ok": True, "host": snap["host"], "out": str(out_fp)}))
        else:
            print(raw)
        return 0

    if ns.apply_parity_bundle:
        bfp = Path(os.path.expanduser(ns.apply_parity_bundle))
        bundle = json.loads(bfp.read_text(encoding="utf-8", errors="replace"))
        res = apply_parity_bundle(bundle)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if ns.sync_parity:
        res = sync_hex_parity_to_peers()
        print(json.dumps({"ok": res["ok"], "peers": res["peers"], "parityPct": res["audit"]["summary"]["parityPct"]}, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    audit = run_full_audit(sync_peers=ns.sync_peers, days=ns.days) if (ns.run or ns.sync_peers) else load_cached_audit(auto_run_if_missing=True)
    if ns.write_report:
        rp = write_markdown_report(audit)
        audit["reportPath"] = str(rp)
    if ns.notify:
        _notify_if_actionable(audit)
    print(json.dumps(audit["summary"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
