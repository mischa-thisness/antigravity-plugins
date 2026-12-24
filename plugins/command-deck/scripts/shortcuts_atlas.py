#!/usr/bin/env python3
"""
Command Deck — Unified Shortcuts & Keyboard Transparency Atlas (v1.0.0).

Aggregates EVERY active keyboard, mouse, OS/WM, voice, capture, and Antigravity
shortcut into a single live-verified, searchable inventory with:
  0. Hardware Layer: Live Keychron Q12 HE VIA v12 raw HID (L0/L2 macro row, M0-M15
     EEPROM macros) + Keychron Ultra-Link 8K / M7 8K mouse buttons + signal chains.
  1. Personal Overrides: Parsed ~/.config/hypr/bindings.lua (Linux/Omarchy) or
     ~/.hammerspoon/init.lua (macOS) showing custom binds, dynamic context-aware
     mouse/voice routers, and deliberately unbound stock keys.
  2. Live OS / WM Layer: Full `hyprctl binds -j` + `omarchy menu keybindings --print`
     (Omarchy Linux), with automatic categorization and collision detection.
  3. Voice & Capture Layer: Live Hex settings/hotkeys + hex.config.ts spoken slash
     triggers + Omasnap overlay shortcuts.
  4. Antigravity App & CLI Layer: Verified Antigravity App & `agy` CLI catalog +
     live ~/.gemini/antigravity-cli/keybindings.json override sync.
  5. Shortcut Coach State: Persistent Starred/Practicing Now pins, Mastered checkmarks,
     and custom user shortcuts in ~/.config/command-deck/shortcuts_state.json.

Pure Python 3 stdlib — zero external runtime dependencies.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import command_deck_analytics as analytics_mod  # noqa: E402
import deck_files  # noqa: E402
import input_trainer as trainer_mod  # noqa: E402
import mouse_profiles as mp_mod  # noqa: E402

try:
    import keychron_control as keychron_mod  # noqa: E402
except Exception:
    keychron_mod = None  # type: ignore[assignment]

DATA_DIR = analytics_mod.DATA_DIR
STATE_FILE = DATA_DIR / "shortcuts_state.json"
CLI_KEYBINDINGS_PATH = Path.home() / ".gemini" / "antigravity-cli" / "keybindings.json"
HYPR_BINDINGS_LUA = Path.home() / ".config" / "hypr" / "bindings.lua"
OMARCHY_MENU_JSONC = Path.home() / ".config" / "omarchy" / "extensions" / "omarchy-menu.jsonc"
HAMMERSPOON_INIT = Path.home() / ".hammerspoon" / "init.lua"

# Hyprland bitmask -> human modifier names (standard xkbcommon modmask bits)
_HYPR_MOD_BITS = [
    (64, "SUPER"),
    (4, "CTRL"),
    (8, "ALT"),
    (1, "SHIFT"),
]

# Well-known Linux XKB keycodes (evdev + 8) for transparent hardware-to-OS mapping
_XKB_CODE_LABELS: Dict[int, str] = {
    10: "1", 11: "2", 12: "3", 13: "4", 14: "5", 15: "6", 16: "7", 17: "8", 18: "9", 19: "0",
    20: "-", 21: "=", 34: "[", 35: "]", 49: "`",
    191: "F13 (XF86Tools)",
    192: "F14 (XF86Launch5)",
    193: "F15 (XF86Launch6)",
    194: "F16 (XF86Launch7)",
    201: "F23 (Copilot)",
}

DEFAULT_PINNED_LINUX = [
    "hw.q12.triangle",
    "hw.q12.square",
    "hw.q12.x",
    "hw.mouse.voice_router",
    "app.search_conversations",
    "app.toggle_side_panel",
]

DEFAULT_PINNED_MAC = [
    "app.search_conversations",
    "app.toggle_side_panel",
    "app.toggle_overview",
    "app.focus_or_quote",
]

# Verified Antigravity App & CLI shortcuts (brought forward from Shortcut Coach)
ANTIGRAVITY_CATALOG: List[Dict[str, Any]] = [
    # Search & Palettes
    {
        "id": "app.search_conversations",
        "layer": "antigravity",
        "category": "Antigravity · Search & Palettes",
        "title": "Search Conversations",
        "description": "Open the Conversation Picker to search titles, projects, prompts, and responses.",
        "mac": "⌘ + K",
        "other": "Ctrl + K",
        "essential": True,
    },
    {
        "id": "app.search_files",
        "layer": "antigravity",
        "category": "Antigravity · Search & Palettes",
        "title": "Quick Open File",
        "description": "Search project files by name/path and open in side panel (shows recent files when empty).",
        "mac": "⌘ + P",
        "other": "Ctrl + P",
        "essential": True,
    },
    {
        "id": "app.command_palette",
        "layer": "antigravity",
        "category": "Antigravity · Search & Palettes",
        "title": "Command Palette",
        "description": "List and run any command for the current view (or type > in an empty palette).",
        "mac": "⌘ + ⇧ + P",
        "other": "Ctrl + Shift + P",
        "essential": True,
    },
    {
        "id": "app.search_projects",
        "layer": "antigravity",
        "category": "Antigravity · Search & Palettes",
        "title": "Switch / Search Projects",
        "description": "Jump to any project to start a new conversation there, or choose Outside of Project.",
        "mac": "⌘ + ⇧ + K",
        "other": "Ctrl + Shift + K",
        "essential": True,
    },
    {
        "id": "app.find",
        "layer": "antigravity",
        "category": "Antigravity · Search & Palettes",
        "title": "Find in Conversation / File / Browser",
        "description": "Open Find bar in the focused conversation, file, diff, artifact, or built-in browser.",
        "mac": "⌘ + F",
        "other": "Ctrl + F",
        "essential": True,
    },
    # Conversations & Sidebar
    {
        "id": "app.new_conversation",
        "layer": "antigravity",
        "category": "Antigravity · Conversations & Sidebar",
        "title": "New Conversation",
        "description": "Start a fresh conversation (on Home, toggles between last project and standalone).",
        "mac": "⌘ + N",
        "other": "Ctrl + N",
        "essential": True,
    },
    {
        "id": "app.toggle_sidebar",
        "layer": "antigravity",
        "category": "Antigravity · Conversations & Sidebar",
        "title": "Toggle Left Sidebar",
        "description": "Show or hide the left conversations, projects, and customizations sidebar.",
        "mac": "⌘ + B",
        "other": "Ctrl + B",
        "essential": True,
    },
    {
        "id": "app.prev_next_conversation",
        "layer": "antigravity",
        "category": "Antigravity · Conversations & Sidebar",
        "title": "Previous / Next Conversation",
        "description": "Move up or down through conversations in the sidebar without touching the mouse.",
        "mac": "⌥ + ↑ / ↓",
        "other": "Alt + ↑ / ↓",
        "essential": True,
    },
    {
        "id": "app.pin_conversation",
        "layer": "antigravity",
        "category": "Antigravity · Conversations & Sidebar",
        "title": "Pin / Unpin Conversation",
        "description": "Pin or unpin the active conversation at the top of the sidebar.",
        "mac": "⌘ + ⌥ + P",
        "other": "Alt + Shift + P",
    },
    {
        "id": "app.archive_conversation",
        "layer": "antigravity",
        "category": "Antigravity · Conversations & Sidebar",
        "title": "Archive Conversation",
        "description": "Archive the current conversation and return cleanly to the Home screen.",
        "mac": "⌘ + ⌥ + A",
        "other": "Ctrl + Alt + A",
    },
    {
        "id": "app.split_right",
        "layer": "antigravity",
        "category": "Antigravity · Conversations & Sidebar",
        "title": "Split Conversation Right",
        "description": "Open a second conversation side by side in a horizontal split.",
        "mac": "⌘ + D",
        "other": "Ctrl + D",
    },
    {
        "id": "app.split_down",
        "layer": "antigravity",
        "category": "Antigravity · Conversations & Sidebar",
        "title": "Split Conversation Down",
        "description": "Stack a second conversation below the current one in a vertical split.",
        "mac": "⌘ + ⇧ + D",
        "other": "Ctrl + Shift + D",
    },
    # Side Panel & Tabs
    {
        "id": "app.toggle_side_panel",
        "layer": "antigravity",
        "category": "Antigravity · Side Panel & Tabs",
        "title": "Toggle Side Panel",
        "description": "Show or hide the right-hand side panel (files, diffs, artifacts, terminals, plugins).",
        "mac": "⌘ + ⇧ + B",
        "other": "Ctrl + Shift + B",
        "essential": True,
    },
    {
        "id": "app.toggle_overview",
        "layer": "antigravity",
        "category": "Antigravity · Side Panel & Tabs",
        "title": "Toggle Overview Panel",
        "description": "Show or hide the top-right Overview panel (Review, Files, Terminal, Plugins, Artifacts).",
        "mac": "⌘ + ⌥ + O",
        "other": "Ctrl + Alt + O",
        "essential": True,
    },
    {
        "id": "app.new_tab",
        "layer": "antigravity",
        "category": "Antigravity · Side Panel & Tabs",
        "title": "New Side Panel Tab",
        "description": "Open the New Tab launcher to search tabs/files, open Browser, Terminal, or Review.",
        "mac": "⌘ + T",
        "other": "Ctrl + T",
    },
    {
        "id": "app.close_tab",
        "layer": "antigravity",
        "category": "Antigravity · Side Panel & Tabs",
        "title": "Close Active Tab / Dialog",
        "description": "Close the current side panel tab or top dialog.",
        "mac": "⌘ + W",
        "other": "Ctrl + W",
    },
    {
        "id": "app.reopen_tab",
        "layer": "antigravity",
        "category": "Antigravity · Side Panel & Tabs",
        "title": "Reopen Last Closed Tab",
        "description": "Restore the last closed side panel tab at its previous scroll point.",
        "mac": "⌘ + ⇧ + T",
        "other": "Ctrl + Shift + T",
    },
    {
        "id": "app.switch_tabs",
        "layer": "antigravity",
        "category": "Antigravity · Side Panel & Tabs",
        "title": "Next / Previous Side Tab",
        "description": "Cycle forward or backward across open tabs in the side panel.",
        "mac": "⌃ + Tab / ⌃ + ⇧ + Tab",
        "other": "Ctrl + Tab / Ctrl + Shift + Tab",
    },
    {
        "id": "app.maximize_side_panel",
        "layer": "antigravity",
        "category": "Antigravity · Side Panel & Tabs",
        "title": "Maximize / Restore Side Panel",
        "description": "Expand the side panel full-width over the conversation, or restore side-by-side.",
        "mac": "⌘ + ⇧ + M",
        "other": "Ctrl + Shift + M",
    },
    # Composer, Review & Voice
    {
        "id": "app.focus_or_quote",
        "layer": "antigravity",
        "category": "Antigravity · Composer & Voice",
        "title": "Focus Composer / Quote Selection",
        "description": "Jump to composer or quote selected text (also mapped to Mouse Middle Button inside Antigravity).",
        "mac": "⌘ + L",
        "other": "Ctrl + L",
        "essential": True,
    },
    {
        "id": "app.comment_selection",
        "layer": "antigravity",
        "category": "Antigravity · Composer & Voice",
        "title": "Inline Comment on Selection",
        "description": "Attach an anchored review comment to selected text in a file, diff, artifact, or browser.",
        "mac": "C",
        "other": "C",
    },
    {
        "id": "app.paste_plain",
        "layer": "antigravity",
        "category": "Antigravity · Composer & Voice",
        "title": "Paste Plain Text",
        "description": "Paste clipboard contents stripped of rich formatting.",
        "mac": "⌘ + ⇧ + V",
        "other": "Ctrl + Shift + V",
    },
    {
        "id": "app.newline",
        "layer": "antigravity",
        "category": "Antigravity · Composer & Voice",
        "title": "Newline Without Sending",
        "description": "Insert a line break without sending the prompt.",
        "mac": "Shift + Enter",
        "other": "Shift + Enter",
    },
    {
        "id": "app.voice_dictate",
        "layer": "antigravity",
        "category": "Antigravity · Composer & Voice",
        "title": "Start / Stop Antigravity Voice Input",
        "description": "Toggle Antigravity native speech-to-text (also driven by Mouse Back Thumb & Smart Hold-or-Tap Alt_R).",
        "mac": "⌃ + M",
        "other": "Ctrl + M",
        "essential": True,
    },
    {
        "id": "app.voice_mute_mic",
        "layer": "antigravity",
        "category": "Antigravity · Composer & Voice",
        "title": "Mute / Unmute Live Voice Mic",
        "description": "Toggle microphone during two-way Gemini Live Voice mode.",
        "mac": "⌥ + M",
        "other": "Alt + M",
    },
    {
        "id": "app.voice_mute_speaker",
        "layer": "antigravity",
        "category": "Antigravity · Composer & Voice",
        "title": "Mute / Unmute Agent Speaker",
        "description": "Toggle agent voice output during Live Voice mode.",
        "mac": "⇧ + ⌥ + M",
        "other": "Alt + Shift + M",
    },
    # Terminal, Browser & Settings
    {
        "id": "app.toggle_terminal",
        "layer": "antigravity",
        "category": "Antigravity · Terminal & Settings",
        "title": "Toggle Side-Panel Terminal",
        "description": "Show or hide the integrated terminal in the side panel.",
        "mac": "⌘ + J",
        "other": "Ctrl + J",
        "essential": True,
    },
    {
        "id": "app.terminal_btw",
        "layer": "antigravity",
        "category": "Antigravity · Terminal & Settings",
        "title": "Side Question (/btw) from Terminal",
        "description": "Ask a quick /btw side question about selected terminal output.",
        "mac": "⌘ + E",
        "other": "Ctrl + E",
    },
    {
        "id": "app.open_settings",
        "layer": "antigravity",
        "category": "Antigravity · Terminal & Settings",
        "title": "Open Antigravity Settings & Shortcuts",
        "description": "Open Settings → Shortcuts to customize app keybindings.",
        "mac": "⌘ + ,",
        "other": "Ctrl + ,",
        "essential": True,
    },
    # Antigravity CLI (agy)
    {
        "id": "cli.cancel_turn",
        "layer": "antigravity",
        "category": "Antigravity CLI (agy)",
        "title": "Interrupt Running Turn (CLI)",
        "description": "Stop the active agent turn in `agy` without exiting the session.",
        "mac": "Esc / Ctrl + C",
        "other": "Esc / Ctrl + C",
    },
    {
        "id": "cli.external_editor",
        "layer": "antigravity",
        "category": "Antigravity CLI (agy)",
        "title": "Edit Prompt in $EDITOR (CLI)",
        "description": "Open the current `agy` prompt buffer in your external editor.",
        "mac": "Ctrl + G",
        "other": "Ctrl + G",
    },
]

OMASNAP_SHORTCUTS: List[Dict[str, Any]] = [
    {
        "id": "capture.omasnap.annotate_toggle",
        "layer": "voice_capture",
        "category": "Omasnap Overlay Controls",
        "title": "Toggle Annotate Editor on Capture",
        "description": "Press E or A while selecting in Omasnap to open the vector annotator immediately after capture.",
        "keys": "E / A (in Omasnap)",
        "command": "omasnap overlay key",
        "source": "omasnap",
    },
    {
        "id": "capture.omasnap.scroll_toggle",
        "layer": "voice_capture",
        "category": "Omasnap Overlay Controls",
        "title": "Toggle Scrolling-Region Mode",
        "description": "Press S before dragging in Omasnap to stitch a tall scrolling capture.",
        "keys": "S (in Omasnap)",
        "command": "omasnap --scroll",
        "source": "omasnap",
    },
    {
        "id": "capture.omasnap.recents",
        "layer": "voice_capture",
        "category": "Omasnap Overlay Controls",
        "title": "Show / Hide Recent Captures Shelf",
        "description": "Press Space in Omasnap select overlay to fan out the last 5 captures with live editable layers.",
        "keys": "Space (in Omasnap)",
        "command": "omasnap recents shelf",
        "source": "omasnap",
    },
    {
        "id": "capture.omasnap.pin",
        "layer": "voice_capture",
        "category": "Omasnap Overlay Controls",
        "title": "Pin Screenshot Floating on Every Workspace",
        "description": "Press P or Ctrl+P in Omasnap editor (or T while hovering preview) to keep it pinned on screen.",
        "keys": "P / Ctrl + P (in Omasnap)",
        "command": "omasnap --pin",
        "source": "omasnap",
    },
    {
        "id": "capture.omasnap.tools",
        "layer": "voice_capture",
        "category": "Omasnap Overlay Controls",
        "title": "Annotator Tools (Arrow / Highlight / Redact / Cut / OCR / Window)",
        "description": "A=Arrow, H=Text-snap Highlighter, D=Redact, X=Cut band, C=Numbered step, T=Text, O=OCR, W=Window↔Overlay.",
        "keys": "A · H · D · X · C · T · O · W",
        "command": "omasnap editor tools",
        "source": "omasnap",
    },
    {
        "id": "capture.omaview.close",
        "layer": "voice_capture",
        "category": "Omasnap Overlay Controls",
        "title": "Close Borderless Omaview / Floating Window",
        "description": "Close Omaview media/recording playback or any borderless floating window.",
        "keys": "SUPER + W / SUPER + Q",
        "command": "hyprland closewindow",
        "source": "omarchy",
    },
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_cmd(cmd: List[str], timeout: float = 4.0) -> Tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)


def load_state() -> Dict[str, Any]:
    os_key = platform.system().lower()
    default_pins = DEFAULT_PINNED_MAC if os_key == "darwin" else DEFAULT_PINNED_LINUX
    if STATE_FILE.is_file():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                data.setdefault("pinned", list(default_pins))
                data.setdefault("mastered", [])
                data.setdefault("custom", [])
                return data
        except ValueError:
            deck_files.set_aside_unreadable(STATE_FILE)
        except Exception:
            pass
    return {"pinned": list(default_pins), "mastered": [], "custom": []}


def save_state(state: Dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(STATE_FILE)


def format_hypr_chord(modmask: int, key: str, keycode: int) -> str:
    parts = [name for bit, name in _HYPR_MOD_BITS if (modmask & bit)]
    k = (key or "").strip()
    if k:
        parts.append(k)
    elif keycode:
        parts.append(_XKB_CODE_LABELS.get(keycode, f"code:{keycode}"))
    return " + ".join(parts) if parts else "(unbound)"


def _classify_hypr_category(desc: str, key: str, keycode: int, dispatcher: str) -> str:
    d = (desc or "").lower()
    k = (key or "").lower()
    disp = (dispatcher or "").lower()
    if keycode in (191, 192, 193) or "screenshot" in d or "screenrecord" in d or "hex annotate" in d or "capture" in d or "ocr" in d or "color picker" in d or "print" in k:
        return "Capture, Annotate & Recording"
    if "voice" in d or "dictation" in d or "chrome" in d or "pixel" in d:
        return "Voice, Hex & Browser"
    if "workspace" in d or "scratchpad" in d or "qconsole" in d or "quake" in d:
        return "Workspaces & Scratchpads"
    if "window" in d or "focus" in d or "swap" in d or "resize" in d or "float" in d or "full screen" in d or "fullscreen" in d or "group" in d or "tile" in d or "split" in d or "close" in d:
        return "Windows & Tiling"
    if "volume" in d or "mute" in d or "bright" in d or "play" in d or "pause" in d or "track" in d or "audio" in d or "xf86" in k:
        return "Media, Audio & Hardware"
    if "notification" in d or "menu" in d or "panel" in d or "bar" in d or "theme" in d or "background" in d or "emoji" in d or "clipboard" in d or "reminder" in d:
        return "Menus, Panels & Shell"
    if "lock" in d or "power" in d or "zoom" in d or "monitor" in d or "display" in d or "idle" in d:
        return "System & Displays"
    if "exec" in disp or "launch" in d or "terminal" in d or "browser" in d:
        return "Apps & Launchers"
    return "Hyprland General"


def parse_personal_bindings_lua(path: Path = HYPR_BINDINGS_LUA) -> Dict[str, Any]:
    """Parse ~/.config/hypr/bindings.lua for personal binds, unbinds, and dynamic routers."""
    result: Dict[str, Any] = {
        "path": str(path),
        "exists": path.is_file(),
        "binds": [],
        "unbinds": [],
        "dynamicRules": [],
    }
    if not path.is_file():
        return result
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return result

    bind_re = re.compile(r'o\.(re)?bind\(\s*"([^"]+)"\s*,\s*"([^"]*)"\s*,\s*(.+?)\s*\)\s*$')
    unbind_re = re.compile(r'hl\.unbind\(\s*"([^"]+)"\s*\)')
    mouse_re = re.compile(r'\["(mouse:\d+)"\]\s*=\s*(.+?),?\s*$')

    for idx, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("--"):
            continue
        m_b = bind_re.search(line)
        if m_b:
            is_rebind = bool(m_b.group(1))
            keys = m_b.group(2)
            desc = m_b.group(3)
            cmd = m_b.group(4).strip().strip('"')
            result["binds"].append({
                "line": idx,
                "keys": keys,
                "description": desc,
                "command": cmd,
                "rebind": is_rebind,
            })
            continue
        m_u = unbind_re.search(line)
        if m_u:
            result["unbinds"].append({"line": idx, "keys": m_u.group(1)})
            continue
        m_m = mouse_re.search(line)
        if m_m:
            btn = m_m.group(1)
            target_expr = m_m.group(2).strip()
            label_map = {
                "mouse:274": ("Mouse Middle Button", "Antigravity: Ctrl+L (Quote) · Claude: claude-quote"),
                "mouse:275": ("Mouse Back Thumb Button", "Antigravity: Ctrl+M · Claude: Ctrl+D (Voice Toggle + Duck)"),
                "mouse:276": ("Mouse Forward Thumb Button", "Return (Send Prompt + Clear Voice Hold)"),
            }
            lbl, action = label_map.get(btn, (btn, target_expr))
            result["dynamicRules"].append({
                "id": f"dyn.{btn.replace(':', '_')}",
                "line": idx,
                "keys": f"{lbl} ({btn})",
                "scope": "Antigravity & Claude focused (native everywhere else)",
                "action": action,
                "expr": target_expr,
            })

    # Detect context-aware Alt_R voice router block
    joined = "\n".join(lines)
    if "on_voice_press" in joined and "Alt_R" in joined:
        result["dynamicRules"].append({
            "id": "hw.mouse.voice_router",
            "line": next((i for i, l in enumerate(lines, 1) if "on_voice_press" in l), 1),
            "keys": "Right Alt / Mouse Lower Thumb (Alt_R · evdev 100)",
            "scope": "Context-aware: Antigravity / Claude vs System",
            "action": "Antigravity: Smart 350ms Ctrl+M · Claude: Smart 350ms Ctrl+D · Everywhere else: Hex PTT (omarchy-dictation)",
            "expr": "on_voice_press / on_voice_release",
        })
    return result


def collect_hyprland_binds(personal_lua: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Read live Hyprland binds from `hyprctl binds -j` and detect collisions."""
    if platform.system().lower() != "linux" or not shutil.which("hyprctl"):
        return [], []
    env = dict(os.environ)
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        rt = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "hypr"
        if rt.is_dir():
            sigs = sorted(rt.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
            if sigs:
                env["HYPRLAND_INSTANCE_SIGNATURE"] = sigs[0].name
    try:
        p = subprocess.run(["hyprctl", "binds", "-j"], capture_output=True, text=True, timeout=4, env=env)
        if p.returncode != 0 or not p.stdout.strip().startswith("["):
            return [], []
        raw_binds = json.loads(p.stdout)
    except Exception:
        return [], []

    personal_by_desc = {
        (b["description"] or "").strip().lower(): b
        for b in (personal_lua.get("binds") or [])
    }
    personal_by_keys = {
        re.sub(r"\s+", " ", (b["keys"] or "").upper()).strip(): b
        for b in (personal_lua.get("binds") or [])
    }

    items: List[Dict[str, Any]] = []
    chord_buckets: Dict[Tuple[int, str, int, str, bool], List[Dict[str, Any]]] = defaultdict(list)

    for idx, b in enumerate(raw_binds):
        modmask = int(b.get("modmask", 0) or 0)
        key = str(b.get("key") or "")
        keycode = int(b.get("keycode", 0) or 0)
        submap = str(b.get("submap") or "")
        release = bool(b.get("release", False))
        desc = str(b.get("description") or "").strip()
        disp = str(b.get("dispatcher") or "")
        if not desc and not key and not keycode:
            continue
        # Skip internal switch/lid events without descriptions
        if key.startswith("switch:") and not desc:
            continue
        # Skip ephemeral unnamed selection binds
        if not desc and not key.startswith("mouse:"):
            continue

        chord = format_hypr_chord(modmask, key, keycode)
        norm_chord = re.sub(r"\s+", " ", chord.upper()).strip()
        p_match = personal_by_keys.get(norm_chord) or personal_by_desc.get(desc.lower())
        is_personal = p_match is not None or keycode in (191, 192, 193) or "antigravity / hex" in desc.lower()

        flags = []
        if release:
            flags.append("release")
        if b.get("repeat"):
            flags.append("repeat")
        if b.get("locked"):
            flags.append("locked")
        if b.get("non_consuming"):
            flags.append("non-consuming")
        if submap:
            flags.append(f"submap:{submap}")

        entry = {
            "id": f"hypr.{modmask}.{key or keycode}.{idx}",
            "layer": "personal" if is_personal else "os_wm",
            "category": _classify_hypr_category(desc, key, keycode, disp),
            "title": desc or f"{disp} ({chord})",
            "description": (
                f"Personal override ({HYPR_BINDINGS_LUA.name}:{p_match['line']})"
                if p_match
                else f"Live Hyprland binding ({disp})"
            ),
            "keys": chord,
            "modmask": modmask,
            "key": key,
            "keycode": keycode,
            "dispatcher": disp,
            "command": p_match["command"] if p_match else disp,
            "flags": flags,
            "source": "bindings.lua" if is_personal else "omarchy-default",
            "release": release,
        }
        items.append(entry)

        # Collision detection key: same physical chord + submap + press/release phase
        if not key.startswith("switch:") and not key.startswith("mouse:"):
            sig = (modmask, key.upper(), keycode, submap, release)
            chord_buckets[sig].append(entry)

    conflicts: List[Dict[str, Any]] = []
    for sig, group in chord_buckets.items():
        if len(group) > 1:
            titles = [g["title"] for g in group]
            if len(set(titles)) <= 1:
                continue
            # Omarchy stock chains multiple distinct Hyprland dispatchers on ALT+TAB
            # (e.g. cycle_next + bring_to_top) intentionally; only flag real collisions
            # involving personal overrides or identical dispatchers.
            all_stock = all(g.get("source") == "omarchy-default" for g in group)
            distinct_disps = len({g.get("dispatcher") for g in group}) == len(group)
            if all_stock and distinct_disps:
                continue
            conflicts.append({
                "severity": "high",
                "kind": "duplicate_os_bind",
                "keys": group[0]["keys"],
                "entries": titles,
                "detail": f"Chord `{group[0]['keys']}` is bound {len(group)}× simultaneously: {' vs '.join(titles)}",
            })
    return items, conflicts


def collect_hardware_layer(hypr_items: List[Dict[str, Any]], personal_lua: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Query live Keychron Q12 HE VIA v12 raw HID + Ultra-Link 8K mouse + build end-to-end signal cards."""
    hw_info: Dict[str, Any] = {
        "connected": False,
        "keyboard": None,
        "mouseConnected": False,
        "viaAccessible": False,
        "macros": [],
        "macroRow": [],
        "mouseButtons": [],
    }
    hw_entries: List[Dict[str, Any]] = []
    hw_conflicts: List[Dict[str, Any]] = []

    if keychron_mod is not None:
        try:
            disc = keychron_mod.discover_devices()
            hw_info["mouseConnected"] = bool(disc.get("mouse_connected"))
            hw_info["viaAccessible"] = bool(disc.get("udev_ready") and disc.get("q12_he_via_node"))
            hw_info["devicesCount"] = len(disc.get("devices") or [])
            if disc.get("q12_he_via_node"):
                kst = keychron_mod.kbd_status()
                if kst.get("ok"):
                    hw_info["connected"] = True
                    hw_info["keyboard"] = kst
                mres = keychron_mod.kbd_read_macros()
                if mres.get("ok"):
                    hw_info["macros"] = list(mres.get("active_macros") or [])
        except Exception as exc:
            hw_info["error"] = str(exc)[:180]

    # Lookup live Hyprland handlers by keycode / chord for full end-to-end transparency
    by_code: Dict[Tuple[int, int], Dict[str, Any]] = {}
    by_key: Dict[Tuple[int, str], Dict[str, Any]] = {}
    for h in hypr_items:
        if h.get("release"):
            continue
        if h.get("keycode"):
            by_code[(int(h.get("modmask", 0)), int(h["keycode"]))] = h
        if h.get("key"):
            by_key[(int(h.get("modmask", 0)), str(h["key"]).upper())] = h

    snap = (hw_info.get("keyboard") or {}).get("macro_row_snapshot") or {}
    l0 = snap.get("L0_Mac") or {}
    l2 = snap.get("L2_Win") or {}

    macro_specs = [
        {
            "id": "hw.q12.triangle",
            "slot": "r0c1",
            "cap": "Triangle",
            "glyph": "△",
            "l0Default": "KC_F13 (0x0068)",
            "l2Default": "M0 · Win+Shift+S (0x7700)",
            "xkbCode": 191,
            "winModKey": (65, "S"),
            "shiftModCode": (1, 191),
            "winAltModKey": (73, "S"),
        },
        {
            "id": "hw.q12.square",
            "slot": "r0c2",
            "cap": "Square",
            "glyph": "□",
            "l0Default": "KC_F14 (0x0069)",
            "l2Default": "KC_F14 (0x0069)",
            "xkbCode": 192,
            "shiftModCode": (1, 192),
            "altModCode": (8, 192),
        },
        {
            "id": "hw.q12.x",
            "slot": "r0c3",
            "cap": "X",
            "glyph": "✕",
            "l0Default": "KC_F15 (0x006A)",
            "l2Default": "KC_F15 (0x006A)",
            "xkbCode": 193,
            "shiftModCode": (1, 193),
            "altModCode": (8, 193),
        },
    ]

    for ms in macro_specs:
        slot = ms["slot"]
        l0_live = l0.get(slot)
        l2_live = l2.get(slot)
        mac_fw = f"{l0_live['name']} ({l0_live['hex']})" if l0_live else ms["l0Default"]
        win_fw = f"{l2_live['name']} ({l2_live['hex']})" if l2_live else ms["l2Default"]

        code = ms["xkbCode"]
        os_bare = by_code.get((0, code))
        os_win = by_key.get(ms["winModKey"]) if "winModKey" in ms else os_bare
        os_shift = by_code.get(ms["shiftModCode"]) if "shiftModCode" in ms else None
        os_alt = (
            by_key.get(ms["winAltModKey"])
            if "winAltModKey" in ms
            else (by_code.get(ms["altModCode"]) if "altModCode" in ms else None)
        )

        primary_action = (os_bare or os_win or {}).get("title") or "Unbound in Hyprland"
        modifiers_list = []
        if os_shift:
            modifiers_list.append(f"Shift+{ms['cap']} → {os_shift['title']}")
        if os_alt:
            lbl = "Alt+" + ms["cap"]
            modifiers_list.append(f"{lbl} → {os_alt['title']}")

        card = {
            "id": ms["id"],
            "slot": slot,
            "cap": ms["cap"],
            "glyph": ms["glyph"],
            "liveVerified": bool(l0_live or l2_live),
            "macFirmware": mac_fw,
            "winFirmware": win_fw,
            "linuxSignal": f"code:{code} ({_XKB_CODE_LABELS.get(code, '')})" + (" / SUPER+SHIFT+S" if "winModKey" in ms else ""),
            "osAction": primary_action,
            "osBound": bool(os_bare or os_win),
            "modifierLayers": modifiers_list,
        }
        hw_info["macroRow"].append(card)

        hw_entries.append({
            "id": ms["id"],
            "layer": "hardware",
            "category": "Keychron Q12 HE · Macro Row",
            "title": f"{ms['glyph']} {ms['cap']} Key ({slot}) → {primary_action}",
            "description": (
                f"Win L2: {win_fw} · Mac L0: {mac_fw} · OS: {card['linuxSignal']}"
                + (f" · Modifiers: {' | '.join(modifiers_list)}" if modifiers_list else "")
            ),
            "keys": f"{ms['glyph']} {ms['cap']} ({_XKB_CODE_LABELS.get(code, f'code:{code}')})",
            "command": (os_bare or os_win or {}).get("command") or "",
            "source": "keychron-via-live" if card["liveVerified"] else "keychron-profile",
            "essential": True,
        })

        if platform.system().lower() == "linux" and hypr_items and not (os_bare or os_win):
            hw_conflicts.append({
                "severity": "medium",
                "kind": "orphan_hardware_key",
                "keys": card["linuxSignal"],
                "entries": [f"Keychron {ms['cap']} ({slot})"],
                "detail": f"Keychron {ms['cap']} ({slot}, {win_fw}) has no active Hyprland binding.",
            })

    # Dynamic mouse & context-aware voice router rules from bindings.lua
    for dr in personal_lua.get("dynamicRules") or []:
        hw_info["mouseButtons"].append(dr)
        hw_entries.append({
            "id": dr["id"],
            "layer": "hardware",
            "category": "Keychron Ultra-Link 8K · Context-Aware Mouse & Voice",
            "title": dr["keys"],
            "description": f"[{dr['scope']}] {dr['action']}",
            "keys": dr["keys"],
            "command": dr["expr"],
            "source": "bindings.lua",
            "essential": True,
        })

    return hw_info, hw_entries, hw_conflicts


def collect_hex_layer() -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Read live Hex settings, hotkeys, speech model, and hex.config.ts spoken slash triggers."""
    info: Dict[str, Any] = {
        "installed": bool(shutil.which("hex")),
        "model": "",
        "backend": "",
        "vocabCount": 0,
        "replacementsCount": 0,
        "transforms": [],
    }
    entries: List[Dict[str, Any]] = []

    sys_name = platform.system()
    if sys_name == "Windows":
        data_dir = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming"))) / "hex"
    elif sys_name == "Darwin":
        data_dir = Path.home() / "Library" / "Application Support" / "hex"
    else:
        data_dir = Path.home() / ".local" / "share" / "hex"

    settings_fp = data_dir / "settings.json"
    settings: Dict[str, Any] = {}
    if settings_fp.is_file():
        try:
            settings = json.loads(settings_fp.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            settings = {}

    if info["installed"]:
        rc, out = _run_cmd(["hex", "status", "--json"], timeout=4.0)
        if rc == 0 and out.startswith("{"):
            try:
                st = json.loads(out)
                m = st.get("model") or {}
                b = m.get("backend") or {}
                info["model"] = str(m.get("name") or m.get("id") or "")
                info["backend"] = f"{b.get('kind', '')} ({b.get('device', '')})" if b.get("kind") else ""
                info["ready"] = bool((st.get("permissions") or {}).get("ready"))
                info["labs"] = list(st.get("labs") or [])
            except Exception:
                pass

    vocab = settings.get("vocabulary") or []
    info["vocabCount"] = len(vocab) if isinstance(vocab, list) else 0
    dp = settings.get("dictation_processing") or {}
    dm = dp.get("default_mode") or {}
    info["replacementsCount"] = len(dm.get("replacements") or [])
    info["modes"] = [m.get("name") for m in (dp.get("modes") or []) if isinstance(m, dict) and m.get("name")]

    def _fmt_hk(v: Any, fallback: str) -> str:
        if isinstance(v, str) and v.strip():
            return v.strip()
        return fallback

    entries.extend([
        {
            "id": "hex.dictation",
            "layer": "voice_capture",
            "category": "Hex Dictation & Annotate",
            "title": "Hex Push-to-Talk Dictation (Outside Antigravity)",
            "description": f"Driven via `omarchy-dictation start/stop` · Model: {info['model'] or 'Hex'} ({info['backend'] or 'local'}) · {info['vocabCount']} vocab terms, {info['replacementsCount']} replacements.",
            "keys": "Right Alt / ALT + SPACE",
            "command": "omarchy-dictation start / stop",
            "source": "hex",
            "essential": True,
        },
        {
            "id": "hex.annotate",
            "layer": "voice_capture",
            "category": "Hex Dictation & Annotate",
            "title": "Hex Annotate (Voice + Screen Drawing Bundle)",
            "description": "Draw on screen while narrating -> saves `.hexannotation` bundle readable by Antigravity (`hex-annotate` skill).",
            "keys": f"□ Square ({_fmt_hk((settings.get('capture') or {}).get('hotkey'), 'F14').upper()})",
            "command": "hex annotate toggle",
            "source": "hex",
            "essential": True,
        },
        {
            "id": "hex.annotate_pen",
            "layer": "voice_capture",
            "category": "Hex Dictation & Annotate",
            "title": "Hex Annotate Toggle Live Pen",
            "description": "Toggle red markup pen on/off mid-recording without clicking the capsule.",
            "keys": "Alt + □ Square (Alt + F14)",
            "command": "hex annotate draw",
            "source": "hex",
        },
    ])

    cfg_ts = Path.home() / ".config" / "hex" / "hex.config.ts"
    if cfg_ts.is_file():
        try:
            raw_ts = cfg_ts.read_text(encoding="utf-8", errors="replace")
            info["transforms"] = re.findall(r'^\s*"([a-z0-9-]+)"\s*:\s*\{', raw_ts, re.MULTILINE)
            entries.append({
                "id": "hex.voice_skills",
                "layer": "voice_capture",
                "category": "Hex Spoken Slash Triggers (hex.config.ts)",
                "title": "Spoken Slash Commands (<1ms QuickJS)",
                "description": "Say 'Wrap it up' → /wrap · 'Run council' → /council · 'Do deep research on…' → /deep-research · 'Grill me' → /grill-me · 'slash <cmd>' → /<cmd>.",
                "keys": "Voice · AI Agents Mode",
                "command": str(cfg_ts),
                "source": "hex.config.ts",
            })
        except OSError:
            pass

    return info, entries


def collect_antigravity_shortcuts() -> List[Dict[str, Any]]:
    is_mac = platform.system() == "Darwin"
    cli_overrides: Dict[str, str] = {}
    if CLI_KEYBINDINGS_PATH.is_file():
        try:
            raw = json.loads(CLI_KEYBINDINGS_PATH.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict):
                cli_overrides = {str(k): str(v) for k, v in raw.items()}
        except Exception:
            pass

    entries: List[Dict[str, Any]] = []
    for item in ANTIGRAVITY_CATALOG:
        e = {
            "id": item["id"],
            "layer": "antigravity",
            "category": item["category"],
            "title": item["title"],
            "description": item["description"],
            "keys": item["mac"] if is_mac else item["other"],
            "keysMac": item["mac"],
            "keysOther": item["other"],
            "command": "Antigravity built-in",
            "source": "antigravity",
            "essential": bool(item.get("essential", False)),
        }
        entries.append(e)

    for action, chord in sorted(cli_overrides.items()):
        entries.append({
            "id": f"cli.override.{action}",
            "layer": "antigravity",
            "category": "Antigravity CLI (Custom Overrides)",
            "title": f"CLI Override: {action}",
            "description": f"Live custom binding from {CLI_KEYBINDINGS_PATH}",
            "keys": chord,
            "command": action,
            "source": "antigravity-cli/keybindings.json",
        })
    return entries


def _strip_jsonc(raw: str) -> str:
    """Strip // line comments, /* */ block comments, and trailing commas from JSONC."""
    out: List[str] = []
    i = 0
    n = len(raw)
    in_str = False
    esc = False
    while i < n:
        ch = raw[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and raw[i + 1] == "/":
            i += 2
            while i < n and raw[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and raw[i + 1] == "*":
            i += 2
            while i + 1 < n and not (raw[i] == "*" and raw[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def collect_omarchy_menu_triggers(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Index custom Cmd+Space (Omarchy menu) actions & Alt/Ctrl stand-ins from omarchy-menu.jsonc."""
    fp = path or OMARCHY_MENU_JSONC
    if not fp.is_file():
        return []
    try:
        parsed = json.loads(_strip_jsonc(fp.read_text(encoding="utf-8", errors="replace")))
    except Exception:
        return []
    if not isinstance(parsed, dict):
        return []

    # Stand-in action IDs referenced by another entry's alt/ctrl modifier stay folded into their parent row
    standin_ids: set[str] = set()
    for val in parsed.values():
        if isinstance(val, dict):
            for mod_key in ("alt", "ctrl"):
                ref = str(val.get(mod_key) or "").strip()
                if ref and isinstance(parsed.get(ref), dict):
                    standin_ids.add(ref)

    entries: List[Dict[str, Any]] = []
    for item_id, val in parsed.items():
        if not isinstance(val, dict):
            continue
        if str(val.get("when") or "").strip().lower() == "false":
            continue
        action = str(val.get("action") or "").strip()
        if not action:
            continue
        if item_id in standin_ids:
            continue
        # Skip built-in trigger overrides (like trigger.hardware.*) that only tighten `when` guards
        if item_id.startswith("trigger.hardware."):
            continue
        label = str(val.get("label") or item_id).strip()
        desc_parts: List[str] = []
        base_desc = str(val.get("description") or "").strip()
        if base_desc:
            desc_parts.append(base_desc)
        alt_ref = str(val.get("alt") or "").strip()
        if alt_ref and isinstance(parsed.get(alt_ref), dict):
            alt_v = parsed[alt_ref]
            desc_parts.append(f"Alt: {alt_v.get('label', alt_ref)} ({alt_v.get('action', '')})")
        ctrl_ref = str(val.get("ctrl") or "").strip()
        if ctrl_ref and isinstance(parsed.get(ctrl_ref), dict):
            ctrl_v = parsed[ctrl_ref]
            desc_parts.append(f"Ctrl: {ctrl_v.get('label', ctrl_ref)} ({ctrl_v.get('action', '')})")
        aliases = [str(a) for a in (val.get("aliases") or []) if a]
        if aliases:
            desc_parts.append("Aliases: " + ", ".join(aliases))
        entries.append({
            "id": f"omarchy_menu.{item_id}",
            "layer": "personal",
            "category": "Omarchy Cmd+Space Menu Triggers",
            "title": label,
            "description": " · ".join(desc_parts) if desc_parts else f"Custom Omarchy menu action ({item_id})",
            "keys": f"SUPER + SPACE → {label}",
            "command": action,
            "source": "omarchy-menu.jsonc",
            "essential": bool(val.get("important", False)),
        })
    return entries


def _classify_app_group(entry: Dict[str, Any]) -> str:
    layer = str(entry.get("layer") or "").lower()
    hay = f"{entry.get('title', '')} {entry.get('category', '')} {entry.get('command', '')} {entry.get('description', '')}".lower()
    if layer == "antigravity" or "antigravity" in hay:
        return "antigravity"
    if "claude" in hay:
        return "claude"
    if any(x in hay for x in ("chrome", "browser", "tab")):
        return "chrome_web"
    if any(x in hay for x in ("hex", "dictat", "voice", "omni", "screenshot", "omasnap", "screenrecord", "ocr")):
        return "voice_capture"
    if any(x in hay for x in ("media", "youtube", "audio", "volume", "sonos", "beam", "track", "play")):
        return "media_youtube"
    if any(x in hay for x in ("terminal", "foot", "ghostty", "kitty", "alacritty")):
        return "terminal"
    if any(x in hay for x in ("editor", "code", "zed", "neovim")):
        return "code_editor"
    return "system_wm"


def load_user_state() -> Dict[str, Any]:
    return load_state()


def handle_input_studio_action(action: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Handle Wave 3 Input & Mouse Studio MCP actions."""
    if action == "save_mouse_bind":
        res = mp_mod.update_mouse_binding(
            app_profile=str(args.get("app_profile") or ""),
            slot_key=str(args.get("slot_key") or ""),
            action_spec=dict(args.get("action_spec") or {}),
        )
        res["shortcutsAtlas"] = build_shortcuts_atlas()
        return res
    if action == "start_practice":
        res = trainer_mod.set_practice_lease(True, minutes=int(args.get("minutes", 30) or 30))
        res["shortcutsAtlas"] = build_shortcuts_atlas()
        return res
    if action == "stop_practice":
        res = trainer_mod.set_practice_lease(False)
        res["shortcutsAtlas"] = build_shortcuts_atlas()
        return res
    if action == "record_quiz_grade":
        res = trainer_mod.record_sm2_grade(
            shortcut_id=str(args.get("shortcut_id") or ""),
            app_profile=str(args.get("app_profile") or "global_default"),
            grade=int(args.get("grade", 3) or 3),
            reaction_ms=int(args.get("reaction_ms", 1500) or 1500),
        )
        return res
    if action == "set_quiz_passthrough":
        return trainer_mod.set_quiz_passthrough(bool(args.get("enabled", False)))
    if action == "start_ergonomics_coach":
        sa = build_shortcuts_atlas()
        coach = trainer_mod.start_ergonomics_coach(
            mouse_profiles=sa.get("mouseProfiles") or mp_mod.load_mouse_profiles(),
            conflicts=sa.get("conflicts") or [],
            force=bool(args.get("force", False)),
        )
        sa["trainer"]["coachReport"] = coach
        return {"ok": bool(coach.get("ok", True)), "coach": coach, "shortcutsAtlas": sa}
    if action == "coach_status":
        return {"ok": True, "coach": trainer_mod.get_trainer_snapshot().get("coachReport")}
    if action in ("save_hw_profile", "apply_hw_profile"):
        import chord_sequence_miner as csm_mod  # noqa: E402
        if action == "save_hw_profile":
            res = csm_mod.save_hw_profile(
                profile_key=args.get("app_profile"),
                dpi=args.get("dpi"),
                polling_rate=args.get("polling_rate"),
                motion_sync=args.get("motion_sync"),
                auto_switch=args.get("auto_switch"),
            )
            mp_mod.reload_hyprland_mouse_matrix()
            res["shortcutsAtlas"] = build_shortcuts_atlas()
            return res
        return csm_mod.apply_hw_profile_for_app(
            str(args.get("app_profile") or "default"),
            force=bool(args.get("force", True)),
        )
    raise ValueError(f"Unsupported input studio action: {action}")


def build_shortcuts_atlas() -> Dict[str, Any]:
    """Build complete unified Shortcuts & Keyboard Transparency Atlas (v3.0 with Mouse Matrix & Trainer)."""
    state = load_state()
    pinned_set = set(state.get("pinned") or [])
    mastered_set = set(state.get("mastered") or [])

    personal_lua = parse_personal_bindings_lua()
    hypr_items, os_conflicts = collect_hyprland_binds(personal_lua)
    menu_triggers = collect_omarchy_menu_triggers()
    hw_info, hw_entries, hw_conflicts = collect_hardware_layer(hypr_items, personal_lua)
    hex_info, hex_entries = collect_hex_layer()
    ag_entries = collect_antigravity_shortcuts()
    mouse_profs = mp_mod.load_mouse_profiles()
    trainer_snap = trainer_mod.get_trainer_snapshot()
    try:
        import chord_sequence_miner as csm_mod  # noqa: E402
        chord_seqs = csm_mod.mine_chord_sequence_macros()
        hw_profs = csm_mod.load_hw_profiles()
    except Exception:
        chord_seqs = {"proposalCount": 0, "proposals": []}
        hw_profs = {"autoSwitchHardware": False, "profiles": {}}
    hits_by_id = trainer_snap.get("hitsById") or {}

    custom_entries: List[Dict[str, Any]] = []
    for c in state.get("custom") or []:
        if isinstance(c, dict) and c.get("id"):
            custom_entries.append({
                "id": str(c["id"]),
                "layer": "personal",
                "category": str(c.get("category") or "Custom Personal Notes"),
                "title": str(c.get("title") or "Custom Shortcut"),
                "description": str(c.get("description") or ""),
                "keys": str(c.get("keys") or ""),
                "command": str(c.get("command") or ""),
                "source": "custom",
            })

    all_entries: List[Dict[str, Any]] = (
        hw_entries
        + [h for h in hypr_items if h["layer"] == "personal"]
        + menu_triggers
        + custom_entries
        + hex_entries
        + OMASNAP_SHORTCUTS
        + ag_entries
        + [h for h in hypr_items if h["layer"] != "personal"]
    )

    by_id: Dict[str, Dict[str, Any]] = {}
    for e in all_entries:
        e["pinned"] = e["id"] in pinned_set
        e["mastered"] = e["id"] in mastered_set
        ag = _classify_app_group(e)
        e["appGroup"] = ag
        e["appIcon"] = f"app:{ag}"
        if e["id"] in hits_by_id:
            e["hitCount"] = hits_by_id[e["id"]]
        by_id[e["id"]] = e

    sm2_due = []
    for rec in trainer_snap.get("sm2DueRecords") or []:
        if rec["shortcut_id"] in by_id:
            sm2_due.append(by_id[rec["shortcut_id"]])
    if not sm2_due:
        sm2_due = [e for e in all_entries if e.get("pinned") or e.get("essential")][:8]

    conflicts = os_conflicts + hw_conflicts
    layer_counts: Dict[str, int] = defaultdict(int)
    for e in all_entries:
        layer_counts[e["layer"]] += 1

    return {
        "generatedAt": _utc_now_iso(),
        "host": analytics_mod.get_host_name(),
        "platform": platform.system().lower(),
        "summary": {
            "totalShortcuts": len(all_entries),
            "hardwareCount": layer_counts["hardware"],
            "personalCount": layer_counts["personal"],
            "osWmCount": layer_counts["os_wm"],
            "voiceCaptureCount": layer_counts["voice_capture"],
            "antigravityCount": layer_counts["antigravity"],
            "conflictCount": len(conflicts),
            "unboundStockCount": len(personal_lua.get("unbinds") or []),
            "pinnedCount": sum(1 for e in all_entries if e["pinned"]),
            "masteredCount": sum(1 for e in all_entries if e["mastered"]),
            "keychronConnected": bool(hw_info.get("connected")),
            "mouseConnected": bool(hw_info.get("mouseConnected")),
            "mouseProfileCount": len(mouse_profs.get("profiles") or {}),
            "practiceLeaseActive": bool((trainer_snap.get("practiceLease") or {}).get("active")),
        },
        "hardware": hw_info,
        "hex": hex_info,
        "mouseProfiles": mouse_profs,
        "trainer": trainer_snap,
        "sm2Due": sm2_due,
        "chordSequences": chord_seqs,
        "hwProfiles": hw_profs,
        "pinnedShortcuts": [e for e in all_entries if e["pinned"]][:8],
        "personalConfig": {
            "path": personal_lua.get("path"),
            "exists": personal_lua.get("exists"),
            "unbinds": personal_lua.get("unbinds") or [],
        },
        "conflicts": conflicts,
        "shortcuts": all_entries,
    }


def search_shortcuts(atlas: Dict[str, Any], query: str, layer: str = "all", limit: int = 30) -> List[Dict[str, Any]]:
    q = (query or "").strip().lower()
    tokens = [t for t in re.split(r"[^a-z0-9_+:-]+", q) if t]
    out: List[Tuple[int, Dict[str, Any]]] = []
    for e in atlas.get("shortcuts") or []:
        if layer and layer != "all" and e.get("layer") != layer:
            continue
        if not tokens:
            out.append((10 if e.get("pinned") else 1, e))
            continue
        hay_keys = str(e.get("keys") or "").lower()
        hay_title = str(e.get("title") or "").lower()
        hay_rest = f"{e.get('category', '')} {e.get('description', '')} {e.get('command', '')} {e.get('source', '')}".lower()
        score = 0
        matched = 0
        for tok in tokens:
            if tok in hay_keys:
                score += 12
                matched += 1
            elif tok in hay_title:
                score += 8
                matched += 1
            elif tok in hay_rest:
                score += 4
                matched += 1
        if matched == len(tokens):
            if e.get("pinned"):
                score += 3
            if e.get("layer") in ("hardware", "personal"):
                score += 2
            out.append((score, e))
    out.sort(key=lambda pair: (-pair[0], pair[1].get("title", "")))
    return [e for _, e in out[:limit]]


def toggle_pin(shortcut_id: str) -> Dict[str, Any]:
    sid = str(shortcut_id or "").strip()
    if not sid:
        raise ValueError("shortcut_id is required")
    st = load_state()
    pins = list(st.get("pinned") or [])
    if sid in pins:
        pins.remove(sid)
        pinned = False
    else:
        pins.append(sid)
        pinned = True
    st["pinned"] = pins
    save_state(st)
    return {"ok": True, "shortcutId": sid, "pinned": pinned, "shortcutsAtlas": build_shortcuts_atlas()}


def toggle_mastered(shortcut_id: str) -> Dict[str, Any]:
    sid = str(shortcut_id or "").strip()
    if not sid:
        raise ValueError("shortcut_id is required")
    st = load_state()
    mast = list(st.get("mastered") or [])
    if sid in mast:
        mast.remove(sid)
        mastered = False
    else:
        mast.append(sid)
        mastered = True
    st["mastered"] = mast
    save_state(st)
    return {"ok": True, "shortcutId": sid, "mastered": mastered, "shortcutsAtlas": build_shortcuts_atlas()}


def add_custom_shortcut(title: str, keys: str, description: str = "", category: str = "Custom Personal Notes", command: str = "") -> Dict[str, Any]:
    t = str(title or "").strip()
    k = str(keys or "").strip()
    if not t or not k:
        raise ValueError("title and keys are required")
    st = load_state()
    custom = list(st.get("custom") or [])
    item = {
        "id": f"custom.{uuid.uuid4().hex[:8]}",
        "title": t,
        "keys": k,
        "description": str(description or "").strip(),
        "category": str(category or "Custom Personal Notes").strip(),
        "command": str(command or "").strip(),
    }
    custom.append(item)
    st["custom"] = custom
    save_state(st)
    return {"ok": True, "added": item, "shortcutsAtlas": build_shortcuts_atlas()}


def delete_custom_shortcut(shortcut_id: str) -> Dict[str, Any]:
    sid = str(shortcut_id or "").strip()
    st = load_state()
    before = list(st.get("custom") or [])
    after = [c for c in before if str(c.get("id")) != sid]
    st["custom"] = after
    st["pinned"] = [p for p in (st.get("pinned") or []) if p != sid]
    st["mastered"] = [m for m in (st.get("mastered") or []) if m != sid]
    save_state(st)
    return {"ok": True, "deleted": len(before) - len(after), "shortcutsAtlas": build_shortcuts_atlas()}


def export_markdown(atlas: Optional[Dict[str, Any]] = None) -> str:
    data = atlas or build_shortcuts_atlas()
    s = data["summary"]
    lines = [
        f"# Unified Shortcuts & Keyboard Atlas (`{data['host']}`)",
        "",
        f"- **Generated:** `{data['generatedAt']}` · **Total:** `{s['totalShortcuts']}` shortcuts · **Conflicts:** `{s['conflictCount']}`",
        f"- **Hardware:** Keychron Q12 HE `{'connected' if s['keychronConnected'] else 'not detected'}` · Ultra-Link 8K Mouse `{'connected' if s['mouseConnected'] else 'not detected'}`",
        "",
        "## Keychron Q12 HE Macro Row (End-to-End Signal Chain)",
        "| Key | Win L2 Firmware | Mac L0 Firmware | Linux Signal | Active OS Action | Modifier Layer |",
        "|---|---|---|---|---|---|",
    ]
    for card in (data.get("hardware") or {}).get("macroRow") or []:
        mods = "; ".join(card.get("modifierLayers") or []) or "—"
        lines.append(f"| {card['glyph']} {card['cap']} (`{card['slot']}`) | `{card['winFirmware']}` | `{card['macFirmware']}` | `{card['linuxSignal']}` | **{card['osAction']}** | {mods} |")
    lines.append("")
    if data.get("conflicts"):
        lines.append("## Detected Conflicts")
        for c in data["conflicts"]:
            lines.append(f"- **[{c['severity'].upper()}]** `{c['keys']}` — {c['detail']}")
        lines.append("")
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for e in data.get("shortcuts") or []:
        grouped[e.get("category") or "Other"].append(e)
    for cat, items in grouped.items():
        lines.append(f"## {cat} ({len(items)})")
        lines.append("| Keys | Action | Details |")
        lines.append("|---|---|---|")
        for it in items:
            lines.append(f"| `{it['keys']}` | **{it['title']}** | {it['description']} |")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    atlas = build_shortcuts_atlas()
    if "--markdown" in sys.argv:
        print(export_markdown(atlas))
    else:
        print(json.dumps({"summary": atlas["summary"], "hardware": atlas["hardware"], "conflicts": atlas["conflicts"]}, indent=2, ensure_ascii=False))
