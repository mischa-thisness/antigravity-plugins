#!/usr/bin/env python3
"""
Antigravity Shortcut Coach — MCP App Server (SEP-1865).

Serves a compact side-pane & full-page sidebar cheat sheet + active-recall Drill trainer
for Antigravity App, Antigravity CLI (agy), and Antigravity IDE/Extensions.
Live-syncs custom CLI bindings from ~/.gemini/antigravity-cli/keybindings.json and
persists pins, mastery progress, streaks, and custom shortcuts in --data-dir.

Pure Python 3.9+ standard library — zero runtime dependencies.
"""
import argparse
import copy
import json
import os
import plistlib
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

APP_URI = "ui://shortcut-coach/app.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parent
DEFAULT_HTML_PATH = PLUGIN_ROOT / "ui" / "dist" / "shortcuts.html"
CLI_KEYBINDINGS_PATH = Path.home() / ".gemini" / "antigravity-cli" / "keybindings.json"
MACOS_HOTKEYS_PLIST = Path.home() / "Library" / "Preferences" / "com.apple.symbolichotkeys.plist"

DEFAULT_PINNED = [
    "app.search_conversations",
    "app.toggle_side_panel",
    "app.toggle_overview",
    "app.focus_or_quote",
]

DEFAULT_PINNED_WINDOWS = [
    "win.snap_layouts",
    "win.move_monitor",
    "win.virtual_desktop_switch",
    "win.fancyzones_editor",
]

# 100% verified shortcuts from official Antigravity docs (antigravity.google/docs/*),
# official changelog, and macOS Antigravity application menus.
CATALOG: List[Dict[str, Any]] = [
    # ───────────────────────── ANTIGRAVITY APP ─────────────────────────
    # Search & Palettes
    {
        "id": "app.search_conversations",
        "surface": "app",
        "category": "Search & Palettes",
        "title": "Search Conversations",
        "description": "Open the Conversation Picker to search titles, projects, prompts, and responses.",
        "mac": ["⌘", "K"],
        "other": ["Ctrl", "K"],
        "essential": True,
    },
    {
        "id": "app.search_files",
        "surface": "app",
        "category": "Search & Palettes",
        "title": "Quick Open File",
        "description": "Search project files by name/path and open in side panel (shows recent files when empty).",
        "mac": ["⌘", "P"],
        "other": ["Ctrl", "P"],
        "essential": True,
    },
    {
        "id": "app.command_palette",
        "surface": "app",
        "category": "Search & Palettes",
        "title": "Command Palette",
        "description": "List and run any command for the current view (or type > in an empty palette).",
        "mac": ["⌘", "⇧", "P"],
        "other": ["Ctrl", "⇧", "P"],
        "essential": True,
    },
    {
        "id": "app.search_projects",
        "surface": "app",
        "category": "Search & Palettes",
        "title": "Switch / Search Projects",
        "description": "Jump to any project to start a new conversation there, or choose Outside of Project.",
        "mac": ["⌘", "⇧", "K"],
        "other": ["Ctrl", "⇧", "K"],
        "essential": True,
    },
    {
        "id": "app.find",
        "surface": "app",
        "category": "Search & Palettes",
        "title": "Find in Conversation / File / Browser",
        "description": "Open Find bar in the focused conversation, file, diff, artifact, or built-in browser page.",
        "mac": ["⌘", "F"],
        "other": ["Ctrl", "F"],
        "essential": True,
    },
    {
        "id": "app.find_cycle",
        "surface": "app",
        "category": "Search & Palettes",
        "title": "Next / Previous Find Match",
        "description": "Step forward (Enter) or backward (⇧Enter) through Find matches; Esc closes Find.",
        "mac": ["Enter", "/", "⇧", "Enter"],
        "other": ["Enter", "/", "⇧", "Enter"],
    },
    # Conversations & Sidebar
    {
        "id": "app.new_conversation",
        "surface": "app",
        "category": "Conversations & Sidebar",
        "title": "New Conversation",
        "description": "Start a fresh conversation (on Home, toggles between last project and standalone).",
        "mac": ["⌘", "N"],
        "other": ["Ctrl", "N"],
        "essential": True,
    },
    {
        "id": "app.toggle_sidebar",
        "surface": "app",
        "category": "Conversations & Sidebar",
        "title": "Toggle Left Sidebar",
        "description": "Show or hide the left conversations, projects, and customizations sidebar.",
        "mac": ["⌘", "B"],
        "other": ["Ctrl", "B"],
        "essential": True,
    },
    {
        "id": "app.prev_next_conversation",
        "surface": "app",
        "category": "Conversations & Sidebar",
        "title": "Previous / Next Conversation",
        "description": "Move up or down through conversations in the sidebar without reaching for the mouse.",
        "mac": ["⌥", "↑", "/", "↓"],
        "other": ["Alt", "↑", "/", "↓"],
        "essential": True,
    },
    {
        "id": "app.move_conversation",
        "surface": "app",
        "category": "Conversations & Sidebar",
        "title": "Move Conversation Up / Down",
        "description": "Reorder the active conversation in the sidebar, including into Pinned or other sections.",
        "mac": ["⌥", "⇧", "↑", "/", "↓"],
        "other": ["Alt", "⇧", "↑", "/", "↓"],
    },
    {
        "id": "app.pin_conversation",
        "surface": "app",
        "category": "Conversations & Sidebar",
        "title": "Pin / Unpin Conversation",
        "description": "Pin or unpin the active conversation at the top of the sidebar.",
        "mac": ["⌘", "⌥", "P"],
        "other": ["Alt", "⇧", "P"],
    },
    {
        "id": "app.archive_conversation",
        "surface": "app",
        "category": "Conversations & Sidebar",
        "title": "Archive Conversation",
        "description": "Archive the current conversation and return cleanly to the Home screen.",
        "mac": ["⌘", "⌥", "A"],
        "other": ["Ctrl", "Alt", "A"],
    },
    {
        "id": "app.split_right",
        "surface": "app",
        "category": "Conversations & Sidebar",
        "title": "Split Conversation Right",
        "description": "Open a second conversation side by side in a horizontal split.",
        "mac": ["⌘", "D"],
        "other": ["Ctrl", "D"],
    },
    {
        "id": "app.split_down",
        "surface": "app",
        "category": "Conversations & Sidebar",
        "title": "Split Conversation Down",
        "description": "Stack a second conversation below the current one in a vertical split.",
        "mac": ["⌘", "⇧", "D"],
        "other": ["Ctrl", "⇧", "D"],
    },
    {
        "id": "app.new_window",
        "surface": "app",
        "category": "Conversations & Sidebar",
        "title": "New Antigravity Window",
        "description": "Open another standalone Antigravity desktop window.",
        "mac": ["⌘", "⇧", "N"],
        "other": ["Ctrl", "⇧", "N"],
    },
    # Side Panel & Tabs
    {
        "id": "app.toggle_side_panel",
        "surface": "app",
        "category": "Side Panel & Tabs",
        "title": "Toggle Side Panel",
        "description": "Show or hide the right-hand side panel (files, diffs, artifacts, terminals, plugins).",
        "mac": ["⌘", "⇧", "B"],
        "other": ["Ctrl", "⇧", "B"],
        "essential": True,
    },
    {
        "id": "app.toggle_overview",
        "surface": "app",
        "category": "Side Panel & Tabs",
        "title": "Toggle Overview Panel",
        "description": "Show or hide the top-right Overview panel (Review, Files, Terminal, Plugins, Artifacts).",
        "mac": ["⌘", "⌥", "O"],
        "other": ["Ctrl", "Alt", "O"],
        "essential": True,
    },
    {
        "id": "app.new_tab",
        "surface": "app",
        "category": "Side Panel & Tabs",
        "title": "New Side Panel Tab",
        "description": "Open the New Tab launcher to search tabs/files, open Browser, Terminal, or Review.",
        "mac": ["⌘", "T"],
        "other": ["Ctrl", "T"],
    },
    {
        "id": "app.close_tab",
        "surface": "app",
        "category": "Side Panel & Tabs",
        "title": "Close Active Tab / Dialog",
        "description": "Close the current side panel tab (or top dialog; closes window if no tabs remain).",
        "mac": ["⌘", "W"],
        "other": ["Ctrl", "W"],
    },
    {
        "id": "app.reopen_tab",
        "surface": "app",
        "category": "Side Panel & Tabs",
        "title": "Reopen Last Closed Tab",
        "description": "Restore the last closed side panel tab at its previous position and scroll point.",
        "mac": ["⌘", "⇧", "T"],
        "other": ["Ctrl", "⇧", "T"],
    },
    {
        "id": "app.switch_tabs",
        "surface": "app",
        "category": "Side Panel & Tabs",
        "title": "Next / Previous Side Tab",
        "description": "Cycle forward (⌃Tab) or backward (⌃⇧Tab) across open tabs in the side panel.",
        "mac": ["⌃", "Tab", "/", "⌃", "⇧", "Tab"],
        "other": ["Ctrl", "Tab", "/", "Ctrl", "⇧", "Tab"],
    },
    {
        "id": "app.maximize_side_panel",
        "surface": "app",
        "category": "Side Panel & Tabs",
        "title": "Maximize / Restore Side Panel",
        "description": "Expand the side panel full-width over the conversation, or restore side-by-side view.",
        "mac": ["⌘", "⇧", "M"],
        "other": ["Ctrl", "⇧", "M"],
    },
    # Composer, Quoting & Review
    {
        "id": "app.focus_or_quote",
        "surface": "app",
        "category": "Composer & Review",
        "title": "Focus Composer / Quote Selection",
        "description": "Jump cursor to the message box; with text selected in chat, file, diff, or browser, quotes it (⌘I also quotes).",
        "mac": ["⌘", "L"],
        "other": ["Ctrl", "L"],
        "essential": True,
    },
    {
        "id": "app.comment_selection",
        "surface": "app",
        "category": "Composer & Review",
        "title": "Inline Comment on Selection",
        "description": "With text selected in a file, diff, artifact, or built-in web page, attach an anchored comment.",
        "mac": ["C"],
        "other": ["C"],
    },
    {
        "id": "app.paste_plain",
        "surface": "app",
        "category": "Composer & Review",
        "title": "Paste Plain Text",
        "description": "Paste clipboard contents into the message box stripped of rich formatting.",
        "mac": ["⌘", "⇧", "V"],
        "other": ["Ctrl", "⇧", "V"],
    },
    {
        "id": "app.newline",
        "surface": "app",
        "category": "Composer & Review",
        "title": "Newline / Next List Item",
        "description": "Insert a line break without sending; continues bulleted/numbered lists (Tab indents).",
        "mac": ["⇧", "Enter"],
        "other": ["⇧", "Enter"],
    },
    {
        "id": "app.slash_menu",
        "surface": "app",
        "category": "Composer & Review",
        "title": "Slash Commands Menu",
        "description": "Open workflows and skills (/plan, /goal, /boost, /swarm, /btw, /grill-me, /shortcuts).",
        "mac": ["/"],
        "other": ["/"],
    },
    {
        "id": "app.at_mentions",
        "surface": "app",
        "category": "Composer & Review",
        "title": "@ Mention Context",
        "description": "Attach files, folders, @rules:, or @conversation: chips straight into your prompt.",
        "mac": ["@"],
        "other": ["@"],
    },
    {
        "id": "app.cancel_question",
        "surface": "app",
        "category": "Composer & Review",
        "title": "Cancel Agent Question Prompt",
        "description": "Dismiss an interactive question prompt and return focus to the chat box.",
        "mac": ["⌃", "C"],
        "other": ["Ctrl", "D"],
    },
    # Terminal & Built-in Browser
    {
        "id": "app.toggle_terminal",
        "surface": "app",
        "category": "Terminal & Browser",
        "title": "Toggle Side-Panel Terminal",
        "description": "Show or hide the integrated terminal in the side panel (⌘` also toggles embedded terminal).",
        "mac": ["⌘", "J"],
        "other": ["Ctrl", "J"],
        "essential": True,
    },
    {
        "id": "app.split_terminal",
        "surface": "app",
        "category": "Terminal & Browser",
        "title": "Split Terminal Side-by-Side",
        "description": "Split the integrated terminal panel into side-by-side shells.",
        "mac": ["⌘", "\\"],
        "other": ["Ctrl", "⇧", "5"],
    },
    {
        "id": "app.terminal_btw",
        "surface": "app",
        "category": "Terminal & Browser",
        "title": "Side Question from Terminal Output",
        "description": "Ask a quick /btw side question directly about selected integrated terminal output.",
        "mac": ["⌘", "E"],
        "other": ["Ctrl", "E"],
    },
    {
        "id": "app.browser_bg_tab",
        "surface": "app",
        "category": "Terminal & Browser",
        "title": "Open Link in Background Tab",
        "description": "Open a link in a background built-in browser tab (add ⇧ to open in foreground).",
        "mac": ["⌘", "+ Click"],
        "other": ["Ctrl", "+ Click"],
    },
    {
        "id": "app.browser_external",
        "surface": "app",
        "category": "Terminal & Browser",
        "title": "Open Link in External Browser",
        "description": "Open a link in your system default browser instead of the built-in browser (⌥+Click also works).",
        "mac": ["⇧", "+ Click"],
        "other": ["⇧", "+ Click"],
    },
    # Voice & Dictation
    {
        "id": "app.voice_dictate",
        "surface": "app",
        "category": "Voice & Dictation",
        "title": "Start / Stop Voice Dictation",
        "description": "Stream live speech-to-text transcription directly into the message box or artifact comment.",
        "mac": ["⌃", "M"],
        "other": ["Ctrl", "M"],
    },
    {
        "id": "app.voice_mute_mic",
        "surface": "app",
        "category": "Voice & Dictation",
        "title": "Mute / Unmute Voice Mic",
        "description": "Toggle your microphone while in two-way Gemini Live Voice mode.",
        "mac": ["⌥", "M"],
        "other": ["Alt", "M"],
    },
    {
        "id": "app.voice_mute_speaker",
        "surface": "app",
        "category": "Voice & Dictation",
        "title": "Mute / Unmute Agent Speaker",
        "description": "Mute or unmute the agent's spoken audio during Voice mode.",
        "mac": ["⇧", "⌥", "M"],
        "other": ["Alt", "⇧", "M"],
    },
    {
        "id": "app.voice_move_dock",
        "surface": "app",
        "category": "Voice & Dictation",
        "title": "Move Voice Dock",
        "description": "With the Voice orb focused (via Tab), nudge the dock position with arrow keys.",
        "mac": ["⌥", "Arrows"],
        "other": ["Alt", "Arrows"],
    },
    # Settings & Window
    {
        "id": "app.open_settings",
        "surface": "app",
        "category": "Settings & Window",
        "title": "Open Settings (and Shortcuts)",
        "description": "Open Settings — go to Settings → Shortcuts to customize or bind Submit Prompt / Prompt Jump.",
        "mac": ["⌘", ","],
        "other": ["Ctrl", ","],
        "essential": True,
    },
    {
        "id": "app.zoom",
        "surface": "app",
        "category": "Settings & Window",
        "title": "Zoom In / Out / Actual Size",
        "description": "Scale window UI size up (+), down (-), or reset to 100% (0).",
        "mac": ["⌘", "+", "/", "-", "/", "0"],
        "other": ["Ctrl", "+", "/", "-", "/", "0"],
    },
    {
        "id": "app.fullscreen",
        "surface": "app",
        "category": "Settings & Window",
        "title": "Toggle Full Screen",
        "description": "Enter or exit full-screen application mode.",
        "mac": ["⌃", "⌘", "F"],
        "other": ["F11"],
    },
    {
        "id": "app.escape",
        "surface": "app",
        "category": "Settings & Window",
        "title": "Dismiss Menu / Overlay / Find",
        "description": "Close the active dropdown, palette, Find bar, or floating Overview panel.",
        "mac": ["Esc"],
        "other": ["Esc"],
    },

    # ───────────────────────── ANTIGRAVITY CLI (agy) ─────────────────────────
    # Execution & Flow
    {
        "id": "cli.cycle_mode",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Cycle Execution Mode",
        "description": "Cycle between default → accept-edits → auto → plan inside the prompt box.",
        "mac": ["⇧", "Tab"],
        "other": ["⇧", "Tab"],
        "cliCommand": "cli.cycle_mode",
        "essential": True,
    },
    {
        "id": "cli.submit_alternate",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Submit Alternate (Queue vs Now)",
        "description": "Send one message the opposite way from your Queued Messages setting (immediate vs queued).",
        "mac": ["⌥", "M"],
        "other": ["Alt", "M"],
        "cliCommand": "prompt.submit_alternate",
        "essential": True,
    },
    {
        "id": "cli.toggle_trajectory",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Expand / Collapse Tool Details",
        "description": "Toggle detailed tool calls, reasoning outputs, and workflow phase trees.",
        "mac": ["⌃", "O"],
        "other": ["Ctrl", "O"],
        "cliCommand": "view.toggle_trajectory",
        "essential": True,
    },
    {
        "id": "cli.review_artifact",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Open Artifact Review Panel",
        "description": "Open the full-screen Artifact Picker to inspect, comment on, approve, or reject artifacts.",
        "mac": ["⌃", "R"],
        "other": ["Ctrl", "R"],
        "cliCommand": "view.review_artifact",
        "essential": True,
    },
    {
        "id": "cli.tasks",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Open Background Tasks (/tasks)",
        "description": "Inspect running background tasks and Dynamic Workflow details.",
        "mac": ["⌃", "T"],
        "other": ["Ctrl", "T"],
    },
    {
        "id": "cli.escape",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Stop Turn / Close Panel / Clear Prompt",
        "description": "Halt streaming or close active panel; press Esc twice while idle to clear prompt.",
        "mac": ["Esc"],
        "other": ["Esc"],
        "cliCommand": "cli.escape",
        "essential": True,
    },
    {
        "id": "cli.interrupt",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Interrupt Turn (×2 to Exit)",
        "description": "Cancel the current agent turn; press twice while idle to exit the CLI.",
        "mac": ["⌃", "C"],
        "other": ["Ctrl", "C"],
        "essential": True,
    },
    {
        "id": "cli.exit",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Exit CLI Session",
        "description": "Terminate the interactive TUI when the prompt box is empty (forward-deletes when non-empty).",
        "mac": ["⌃", "D"],
        "other": ["Ctrl", "D"],
        "cliCommand": "cli.exit",
    },
    {
        "id": "cli.clear_screen",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Clear TUI Screen",
        "description": "Refresh and clear the visual terminal buffer.",
        "mac": ["⌃", "L"],
        "other": ["Ctrl", "L"],
        "cliCommand": "cli.clear_screen",
    },
    {
        "id": "cli.suspend",
        "surface": "cli",
        "category": "Execution & Flow",
        "title": "Suspend CLI to Shell",
        "description": "Background the CLI session back to your shell (resume with fg).",
        "mac": ["⌃", "Z"],
        "other": ["Ctrl", "Z"],
    },
    # Subagents & Swarms
    {
        "id": "cli.jump_subagent",
        "surface": "cli",
        "category": "Subagents & Swarms",
        "title": "Jump to Waiting Subagent",
        "description": "Teleport directly into the next subagent or workflow worker waiting for approval.",
        "mac": ["⌥", "J"],
        "other": ["Alt", "J"],
        "cliCommand": "subagent.jump_to_waiting",
        "essential": True,
    },
    {
        "id": "cli.approve_subagent",
        "surface": "cli",
        "category": "Subagents & Swarms",
        "title": "Approve Pending Subagent In-Place",
        "description": "Fast-approve the pending subagent action shown in the status alert without switching panes.",
        "mac": ["⌃", "K"],
        "other": ["Ctrl", "K"],
        "cliCommand": "subagent.approve_fast",
        "essential": True,
    },
    {
        "id": "cli.swarm_board",
        "surface": "cli",
        "category": "Subagents & Swarms",
        "title": "Open Live Swarm Board",
        "description": "Open the full-screen /swarm board (Tab / ⇧Tab cycles Roster, Posts, Message panes).",
        "mac": ["⌥", "S"],
        "other": ["Alt", "S"],
        "cliCommand": "swarm.board",
    },
    {
        "id": "cli.swarm_dismiss",
        "surface": "cli",
        "category": "Subagents & Swarms",
        "title": "Dismiss Finished Swarm Row",
        "description": "Clear a completed swarm's status row from below the prompt box.",
        "mac": ["⌥", "X"],
        "other": ["Alt", "X"],
        "cliCommand": "swarm.dismiss",
    },
    # Prompt Editing & Voice
    {
        "id": "cli.insert_newline",
        "surface": "cli",
        "category": "Prompt & Voice",
        "title": "Insert Newline",
        "description": "Add a line break without submitting (⌃J and ⌥Enter also work).",
        "mac": ["⇧", "Enter", "/", "⌃", "J"],
        "other": ["⇧", "Enter", "/", "Ctrl", "J"],
        "cliCommand": "prompt.insert_newline",
    },
    {
        "id": "cli.open_editor",
        "surface": "cli",
        "category": "Prompt & Voice",
        "title": "Open External Editor / Edit Command",
        "description": "Edit your prompt in $EDITOR — or expand a pending shell command to edit before approving.",
        "mac": ["⌃", "G"],
        "other": ["Ctrl", "G"],
        "cliCommand": "edit.open_editor",
        "essential": True,
    },
    {
        "id": "cli.paste",
        "surface": "cli",
        "category": "Prompt & Voice",
        "title": "Paste Text or Screenshot",
        "description": "Paste clipboard text or attach copied images/screenshots directly into the prompt.",
        "mac": ["⌃", "V"],
        "other": ["Ctrl", "V"],
        "cliCommand": "edit.paste",
    },
    {
        "id": "cli.undo_redo",
        "surface": "cli",
        "category": "Prompt & Voice",
        "title": "Undo / Redo Prompt Edit",
        "description": "Revert last prompt edit (⌃_ or ⌃⇧-) or redo (⌃⇧Z).",
        "mac": ["⌃", "_", "/", "⌃", "⇧", "Z"],
        "other": ["Ctrl", "_", "/", "Ctrl", "⇧", "Z"],
        "cliCommand": "edit.undo",
    },
    {
        "id": "cli.line_bounds",
        "surface": "cli",
        "category": "Prompt & Voice",
        "title": "Jump Start / End of Line",
        "description": "Move prompt insertion cursor to line start (⌃A) or end (⌃E).",
        "mac": ["⌃", "A", "/", "⌃", "E"],
        "other": ["Ctrl", "A", "/", "Ctrl", "E"],
    },
    {
        "id": "cli.voice_dictate",
        "surface": "cli",
        "category": "Prompt & Voice",
        "title": "Voice Dictation (Start / Stop)",
        "description": "Stream real-time voice transcription into the prompt box (/voice dictate).",
        "mac": ["F5"],
        "other": ["F5"],
        "cliCommand": "voice.start_dictation",
    },
    {
        "id": "cli.voice_live",
        "surface": "cli",
        "category": "Prompt & Voice",
        "title": "Live Voice Mode (Start / Mute / End)",
        "description": "F6 starts Voice mode or mutes mic (⇧F6 mutes; F7 ends Voice mode).",
        "mac": ["F6", "/", "F7"],
        "other": ["F6", "/", "F7"],
    },
    # Pickers, Diff & Artifacts
    {
        "id": "cli.resume_rename_delete",
        "surface": "cli",
        "category": "Pickers & Diff Viewer",
        "title": "Rename / Delete in /resume Picker",
        "description": "F2 renames and F4 deletes the highlighted session in /resume (⌃F groups by workspace).",
        "mac": ["F2", "/", "F4"],
        "other": ["F2", "/", "F4"],
        "cliCommand": "item.rename",
    },
    {
        "id": "cli.diff_nav",
        "surface": "cli",
        "category": "Pickers & Diff Viewer",
        "title": "Next / Prev Change & Turn in /diff",
        "description": "Press N / ⇧N to jump changes, [ / ] to jump turns, f for full file, c to comment.",
        "mac": ["N", "/", "⇧", "N"],
        "other": ["N", "/", "⇧", "N"],
    },
    {
        "id": "cli.artifact_bulk",
        "surface": "cli",
        "category": "Pickers & Diff Viewer",
        "title": "Approve / Reject All Artifacts",
        "description": "Inside the Artifact Review picker (⌃R), bulk-approve (⇧A) or bulk-reject (⇧R).",
        "mac": ["⇧", "A", "/", "⇧", "R"],
        "other": ["⇧", "A", "/", "⇧", "R"],
    },
    {
        "id": "cli.half_page",
        "surface": "cli",
        "category": "Pickers & Diff Viewer",
        "title": "Half-Page Scroll Up / Down",
        "description": "Scroll TUI, /diff, or artifact viewer half a page (⌃U / ⌃D also work in viewers).",
        "mac": ["⇧", "↑", "/", "↓"],
        "other": ["⇧", "↑", "/", "↓"],
        "cliCommand": "navigation.half_page_up",
    },
    {
        "id": "cli.top_bottom",
        "surface": "cli",
        "category": "Pickers & Diff Viewer",
        "title": "Jump Top / Bottom of Viewer",
        "description": "In artifact, /diff, or /context viewers, jump to top (g) or bottom (⇧G).",
        "mac": ["g", "/", "⇧", "G"],
        "other": ["g", "/", "⇧", "G"],
    },

    # ───────────────────────── IDE & EXTENSIONS ─────────────────────────
    {
        "id": "ide.tab_accept",
        "surface": "ide",
        "category": "Autocomplete & Inline AI",
        "title": "Accept Tab / Jump / Auto-Import",
        "description": "Accept Antigravity Tab autocomplete, Supercomplete diff, Tab-to-Jump, or Tab-to-Import.",
        "mac": ["Tab"],
        "other": ["Tab"],
        "essential": True,
    },
    {
        "id": "ide.accept_word",
        "surface": "ide",
        "category": "Autocomplete & Inline AI",
        "title": "Accept Next Suggested Word",
        "description": "Accept an autocomplete suggestion incrementally word by word.",
        "mac": ["⌘", "→"],
        "other": ["Ctrl", "→"],
    },
    {
        "id": "ide.inline_command",
        "surface": "ide",
        "category": "Autocomplete & Inline AI",
        "title": "Inline AI Command",
        "description": "Edit highlighted code in place or generate new code at the cursor.",
        "mac": ["⌘", "I"],
        "other": ["Ctrl", "I"],
        "essential": True,
    },
    {
        "id": "ide.toggle_chat",
        "surface": "ide",
        "category": "Chat & Diff Review",
        "title": "Toggle Agent Chat / Add Selection",
        "description": "Focus or toggle the Antigravity sidebar chat, or attach selected editor/terminal text.",
        "mac": ["⌘", "L"],
        "other": ["Ctrl", "L"],
        "essential": True,
    },
    {
        "id": "ide.new_conversation",
        "surface": "ide",
        "category": "Chat & Diff Review",
        "title": "New Agent Conversation",
        "description": "Start a new conversation thread in the Antigravity IDE / VS Code extension.",
        "mac": ["⌘", "⇧", "L"],
        "other": ["Ctrl", "⇧", "L"],
        "essential": True,
    },
    {
        "id": "ide.accept_diff",
        "surface": "ide",
        "category": "Chat & Diff Review",
        "title": "Accept Focused Inline Diff",
        "description": "Accept the focused inline change, side-by-side diff, or pending agent step.",
        "mac": ["⌥", "Enter"],
        "other": ["Alt", "Enter"],
        "essential": True,
    },
    {
        "id": "ide.reject_diff",
        "surface": "ide",
        "category": "Chat & Diff Review",
        "title": "Reject Focused Inline Diff",
        "description": "Reject the focused inline change, side-by-side diff, or pending agent step.",
        "mac": ["⌥", "⇧", "Enter"],
        "other": ["Alt", "⇧", "Enter"],
    },
    {
        "id": "ide.inline_comment",
        "surface": "ide",
        "category": "Chat & Diff Review",
        "title": "Add Inline Code Comment",
        "description": "Queue an anchored review comment on selected editor lines for your next prompt.",
        "mac": ["⌘", "⌥", "M"],
        "other": ["Ctrl", "Alt", "M"],
    },
    {
        "id": "ide.undo_diff_decision",
        "surface": "ide",
        "category": "Chat & Diff Review",
        "title": "Undo / Redo Diff Accept or Reject",
        "description": "Undo (⌘Z) or redo (⌘⇧Z) an inline diff Accept/Reject decision.",
        "mac": ["⌘", "Z", "/", "⌘", "⇧", "Z"],
        "other": ["Ctrl", "Z", "/", "Ctrl", "Y"],
    },

    # ───────────────────────── macOS SPACES & WINDOWS ─────────────────────────
    # Spaces & Mission Control
    {
        "id": "mac.space_left_right",
        "surface": "macos",
        "category": "Spaces & Mission Control",
        "title": "Switch Space Left / Right",
        "description": "Move to the adjacent Desktop Space or full-screen app (also 3/4-finger trackpad swipe).",
        "mac": ["⌃", "←", "/", "→"],
        "other": ["⌃", "←", "/", "→"],
        "essential": True,
    },
    {
        "id": "mac.mission_control",
        "surface": "macos",
        "category": "Spaces & Mission Control",
        "title": "Mission Control (All Spaces & Windows)",
        "description": "Zoom out to see every open window and the Spaces bar across displays (also F3 or 3-finger swipe up).",
        "mac": ["⌃", "↑"],
        "other": ["⌃", "↑"],
        "essential": True,
    },
    {
        "id": "mac.app_expose",
        "surface": "macos",
        "category": "Spaces & Mission Control",
        "title": "App Exposé (Current App Windows)",
        "description": "Spread out all open and minimized windows of the frontmost app only (also 3-finger swipe down).",
        "mac": ["⌃", "↓"],
        "other": ["⌃", "↓"],
        "essential": True,
    },
    {
        "id": "mac.jump_desktop",
        "surface": "macos",
        "category": "Spaces & Mission Control",
        "title": "Jump Directly to Desktop 1–9",
        "description": "Jump straight to a numbered Desktop Space without swiping one by one.",
        "mac": ["⌃", "1", "–", "9"],
        "other": ["⌃", "1", "–", "9"],
        "essential": True,
    },
    {
        "id": "mac.fullscreen_space",
        "surface": "macos",
        "category": "Spaces & Mission Control",
        "title": "Toggle Full-Screen Space",
        "description": "Send the active window into or out of its own dedicated Full-Screen Space.",
        "mac": ["🌐", "F", "/", "⌃", "⌘", "F"],
        "other": ["Fn", "F", "/", "⌃", "⌘", "F"],
        "essential": True,
    },
    {
        "id": "mac.show_desktop",
        "surface": "macos",
        "category": "Spaces & Mission Control",
        "title": "Show Desktop (Peek)",
        "description": "Push all windows off-screen to reveal the Desktop; press again to restore.",
        "mac": ["⌘", "F3", "/", "🌐", "F11"],
        "other": ["⌘", "F3", "/", "Fn", "F11"],
    },
    {
        "id": "mac.carry_window_space",
        "surface": "macos",
        "category": "Spaces & Mission Control",
        "title": "Carry Window to Another Space",
        "description": "Click-and-hold a window's titlebar, then press ⌃← / ⌃→ (or ⌃1–9) to bring it straight into that Space.",
        "mac": ["Hold Titlebar", "then", "⌃", "←", "/", "→"],
        "other": ["Hold Titlebar", "then", "⌃", "←", "/", "→"],
    },
    # Hammerspoon Window & Multi-Display Hotkeys (live from ~/.hammerspoon/init.lua)
    {
        "id": "mac.hs_left",
        "surface": "macos",
        "category": "Hammerspoon Windows & Displays",
        "title": "Snap Left Half",
        "description": "Instant zero-animation snap to left 50% of active display (~/.hammerspoon/init.lua).",
        "mac": ["⌃", "⌥", "⌘", "←"],
        "other": ["⌃", "⌥", "⌘", "←"],
        "badge": "HS",
        "essential": True,
    },
    {
        "id": "mac.hs_right",
        "surface": "macos",
        "category": "Hammerspoon Windows & Displays",
        "title": "Snap Right Half",
        "description": "Instant zero-animation snap to right 50% of active display.",
        "mac": ["⌃", "⌥", "⌘", "→"],
        "other": ["⌃", "⌥", "⌘", "→"],
        "badge": "HS",
        "essential": True,
    },
    {
        "id": "mac.hs_max",
        "surface": "macos",
        "category": "Hammerspoon Windows & Displays",
        "title": "Maximize Window (No Full-Screen Space)",
        "description": "Fill 100% of the current screen immediately without spawning a separate Full-Screen Space.",
        "mac": ["⌃", "⌥", "⌘", "↑"],
        "other": ["⌃", "⌥", "⌘", "↑"],
        "badge": "HS",
        "essential": True,
    },
    {
        "id": "mac.hs_bottom",
        "surface": "macos",
        "category": "Hammerspoon Windows & Displays",
        "title": "Snap Bottom Half",
        "description": "Instant snap to bottom 50% of the current display.",
        "mac": ["⌃", "⌥", "⌘", "↓"],
        "other": ["⌃", "⌥", "⌘", "↓"],
        "badge": "HS",
    },
    {
        "id": "mac.hs_center",
        "surface": "macos",
        "category": "Hammerspoon Windows & Displays",
        "title": "Center Window (70% × 80%)",
        "description": "Resize and center the active window cleanly on your active display.",
        "mac": ["⌃", "⌥", "⌘", "C"],
        "other": ["⌃", "⌥", "⌘", "C"],
        "badge": "HS",
        "essential": True,
    },
    {
        "id": "mac.hs_next_display",
        "surface": "macos",
        "category": "Hammerspoon Windows & Displays",
        "title": "Move Window to Next Display",
        "description": "Throw the focused window to the next connected display.",
        "mac": ["⌃", "⌥", "⌘", "D"],
        "other": ["⌃", "⌥", "⌘", "D"],
        "badge": "HS",
        "essential": True,
    },
    {
        "id": "mac.hs_chrome_zerobar",
        "surface": "macos",
        "category": "Hammerspoon Windows & Displays",
        "title": "Chrome Zero-Bar Fullscreen",
        "description": "Toggle 0-bar immersive fullscreen in Chrome (hover top edge to reveal tabs/omnibox).",
        "mac": ["⌃", "⌥", "⌘", "B"],
        "other": ["⌃", "⌥", "⌘", "B"],
        "badge": "HS",
    },
    {
        "id": "mac.hs_chrome_split",
        "surface": "macos",
        "category": "Hammerspoon Windows & Displays",
        "title": "Chrome Native Split View",
        "description": "Toggle side-by-side Split View / Separate Views inside Chrome.",
        "mac": ["⌃", "⌥", "⌘", "S"],
        "other": ["⌃", "⌥", "⌘", "S"],
        "badge": "HS",
    },
    # Native macOS Window Tiling (Window → Move & Resize)
    {
        "id": "mac.tile_fill",
        "surface": "macos",
        "category": "Native macOS Window Tiling",
        "title": "Fill Screen",
        "description": "Expand active window to fill the screen (Window → Fill; 🌐 is the Fn/Globe key).",
        "mac": ["🌐", "⌃", "F"],
        "other": ["Fn", "⌃", "F"],
        "essential": True,
    },
    {
        "id": "mac.tile_center",
        "surface": "macos",
        "category": "Native macOS Window Tiling",
        "title": "Center Window",
        "description": "Center the active window on screen without changing its size (Window → Center).",
        "mac": ["🌐", "⌃", "C"],
        "other": ["Fn", "⌃", "C"],
    },
    {
        "id": "mac.tile_halves",
        "surface": "macos",
        "category": "Native macOS Window Tiling",
        "title": "Tile Left / Right / Top / Bottom Half",
        "description": "Native macOS Move & Resize to any screen half using Fn/Globe + Ctrl + Arrow.",
        "mac": ["🌐", "⌃", "←", "→", "↑", "↓"],
        "other": ["Fn", "⌃", "←", "→", "↑", "↓"],
    },
    {
        "id": "mac.tile_arrange_halves",
        "surface": "macos",
        "category": "Native macOS Window Tiling",
        "title": "Arrange 2 Windows Side-by-Side / Stacked",
        "description": "Tile the active and previous window together (Left & Right or Top & Bottom).",
        "mac": ["🌐", "⌃", "⇧", "←", "→", "↑", "↓"],
        "other": ["Fn", "⌃", "⇧", "←", "→", "↑", "↓"],
    },
    {
        "id": "mac.tile_arrange_quarters",
        "surface": "macos",
        "category": "Native macOS Window Tiling",
        "title": "Arrange Half + Two Quarters",
        "description": "Place active window on one half and tile the next two windows into quarters.",
        "mac": ["🌐", "⌃", "⌥", "⇧", "←", "→", "↑", "↓"],
        "other": ["Fn", "⌃", "⌥", "⇧", "←", "→", "↑", "↓"],
    },
    {
        "id": "mac.tile_restore",
        "surface": "macos",
        "category": "Native macOS Window Tiling",
        "title": "Return Window to Previous Size",
        "description": "Undo native macOS tiling and restore the window's prior size & position.",
        "mac": ["🌐", "⌃", "R"],
        "other": ["Fn", "⌃", "R"],
    },
    # Window & App Switching
    {
        "id": "mac.app_switcher",
        "surface": "macos",
        "category": "Window & App Switching",
        "title": "Switch Apps (App Switcher)",
        "description": "Cycle open apps (⌘⇧Tab reverses; while holding ⌘, tap Q to quit or H to hide).",
        "mac": ["⌘", "Tab"],
        "other": ["⌘", "Tab"],
        "essential": True,
    },
    {
        "id": "mac.cycle_app_windows",
        "surface": "macos",
        "category": "Window & App Switching",
        "title": "Cycle Windows of Same App",
        "description": "Switch between open windows of the frontmost app (⌘⇧` cycles backward).",
        "mac": ["⌘", "`"],
        "other": ["⌘", "`"],
        "essential": True,
    },
    {
        "id": "mac.hide_app",
        "surface": "macos",
        "category": "Window & App Switching",
        "title": "Hide App / Hide All Others",
        "description": "Hide the frontmost app (⌘H), or solo it by hiding every other app (⌥⌘H).",
        "mac": ["⌘", "H", "/", "⌥", "⌘", "H"],
        "other": ["⌘", "H", "/", "⌥", "⌘", "H"],
    },
    {
        "id": "mac.minimize",
        "surface": "macos",
        "category": "Window & App Switching",
        "title": "Minimize Window / Minimize All",
        "description": "Minimize active window (⌘M) or all windows of the current app (⌥⌘M) to the Dock.",
        "mac": ["⌘", "M", "/", "⌥", "⌘", "M"],
        "other": ["⌘", "M", "/", "⌥", "⌘", "M"],
    },
    {
        "id": "mac.close_window",
        "surface": "macos",
        "category": "Window & App Switching",
        "title": "Close Window / Close All App Windows",
        "description": "Close the active tab or window (⌘W), or close all windows of the current app (⌥⌘W).",
        "mac": ["⌘", "W", "/", "⌥", "⌘", "W"],
        "other": ["⌘", "W", "/", "⌥", "⌘", "W"],
    },
    {
        "id": "mac.window_tabs",
        "surface": "macos",
        "category": "Window & App Switching",
        "title": "Next / Previous Native Window Tab",
        "description": "Cycle tabs in Finder, Ghostty, Safari, Chrome, and native macOS tabbed apps.",
        "mac": ["⌃", "Tab", "/", "⌃", "⇧", "Tab"],
        "other": ["⌃", "Tab", "/", "⌃", "⇧", "Tab"],
    },
    {
        "id": "mac.green_button_menu",
        "surface": "macos",
        "category": "Window & App Switching",
        "title": "Tile / Move-to-Display Traffic Light Menu",
        "description": "Hover the green window button (or Option-click it) for Fill, Tile, and Move-to-Display.",
        "mac": ["⌥", "+ Green Button"],
        "other": ["⌥", "+ Green Button"],
    },

    # ───────────────────────── GEMINI MACOS APP ─────────────────────────
    # Global Access & Launchers
    {
        "id": "gem.mini_chat_global",
        "surface": "gemini",
        "category": "Global & Quick Access",
        "title": "Open Mini Chat Overlay (Global)",
        "description": "Summon the floating Gemini Mini Chat window over any app on your Mac.",
        "mac": ["⌥", "Space"],
        "other": ["Alt", "Space"],
        "essential": True,
    },
    {
        "id": "gem.open_app_global",
        "surface": "gemini",
        "category": "Global & Quick Access",
        "title": "Open Full Gemini App (Global)",
        "description": "Bring up or jump straight into the full Gemini desktop window from anywhere.",
        "mac": ["⌥", "⇧", "Space"],
        "other": ["Alt", "⇧", "Space"],
        "essential": True,
    },
    {
        "id": "gem.toggle_mini_chat",
        "surface": "gemini",
        "category": "Global & Quick Access",
        "title": "Toggle Mini Chat / Full Window",
        "description": "Switch the active Gemini session between Mini Chat and full app view.",
        "mac": ["⌘", "\\"],
        "other": ["Ctrl", "\\"],
        "essential": True,
    },
    {
        "id": "gem.toggle_antigravity",
        "surface": "gemini",
        "category": "Global & Quick Access",
        "title": "Toggle Antigravity",
        "description": "Switch directly between Gemini.app and Antigravity (View → Toggle Antigravity).",
        "mac": ["⌘", "⇧", "A"],
        "other": ["Ctrl", "⇧", "A"],
        "essential": True,
    },
    # Chats & Models
    {
        "id": "gem.new_chat",
        "surface": "gemini",
        "category": "Chats & Models",
        "title": "New Chat",
        "description": "Start a fresh Gemini conversation (also works in gemini.google.com web app).",
        "mac": ["⌘", "⇧", "O"],
        "other": ["Ctrl", "⇧", "O"],
        "essential": True,
    },
    {
        "id": "gem.new_temp_chat",
        "surface": "gemini",
        "category": "Chats & Models",
        "title": "New Temporary Chat",
        "description": "Start an off-the-record temporary Gemini chat that won't appear in history.",
        "mac": ["⌘", "⇧", "N"],
        "other": ["Ctrl", "⇧", "N"],
    },
    {
        "id": "gem.search_chats",
        "surface": "gemini",
        "category": "Chats & Models",
        "title": "Search Chats",
        "description": "Open the chat search bar to find past Gemini conversations (Chats → Search).",
        "mac": ["⌘", "⇧", "F"],
        "other": ["Ctrl", "⇧", "F"],
        "essential": True,
    },
    {
        "id": "gem.recent_chats",
        "surface": "gemini",
        "category": "Chats & Models",
        "title": "Jump to Recent Chat 1–9",
        "description": "Switch directly to one of your 9 most recent chats listed in the Chats menu.",
        "mac": ["⌘", "1", "–", "9"],
        "other": ["Ctrl", "1", "–", "9"],
        "essential": True,
    },
    {
        "id": "gem.switch_model",
        "surface": "gemini",
        "category": "Chats & Models",
        "title": "Next / Previous Model",
        "description": "Cycle forward (⌘⇧]) or backward (⌘⇧[) through available Gemini models without clicking.",
        "mac": ["⌘", "⇧", "]", "/", "["],
        "other": ["Ctrl", "⇧", "]", "/", "["],
        "essential": True,
    },
    {
        "id": "gem.switch_task",
        "surface": "gemini",
        "category": "Chats & Models",
        "title": "Switch to Task View",
        "description": "Jump to Tasks / Cowork view inside Gemini.app (View → Switch to Task).",
        "mac": ["⌘", "."],
        "other": ["Ctrl", "."],
    },
    # Layout, Find & Settings
    {
        "id": "gem.toggle_sidebar",
        "surface": "gemini",
        "category": "Layout & Controls",
        "title": "Toggle Sidebar",
        "description": "Show or hide the left conversations sidebar in Gemini.app.",
        "mac": ["⌃", "⌘", "S"],
        "other": ["Ctrl", "⇧", "S"],
        "essential": True,
    },
    {
        "id": "gem.find",
        "surface": "gemini",
        "category": "Layout & Controls",
        "title": "Find in Chat (Next / Previous)",
        "description": "Find text in the open chat (⌘F), then jump next (⌘G) or previous (⌘⇧G).",
        "mac": ["⌘", "F", "/", "⌘", "G"],
        "other": ["Ctrl", "F", "/", "Ctrl", "G"],
    },
    {
        "id": "gem.paste_plain",
        "surface": "gemini",
        "category": "Layout & Controls",
        "title": "Paste and Match Style",
        "description": "Paste clipboard text into the Gemini composer without rich formatting.",
        "mac": ["⌘", "⇧", "V"],
        "other": ["Ctrl", "⇧", "V"],
    },
    {
        "id": "gem.text_size",
        "surface": "gemini",
        "category": "Layout & Controls",
        "title": "Make Text Bigger / Smaller / Normal",
        "description": "Scale Gemini text size up (⌘+), down (⌘-), or reset to normal (⌘0).",
        "mac": ["⌘", "+", "/", "-", "/", "0"],
        "other": ["Ctrl", "+", "/", "-", "/", "0"],
    },
    {
        "id": "gem.reload",
        "surface": "gemini",
        "category": "Layout & Controls",
        "title": "Reload View",
        "description": "Refresh the current Gemini view.",
        "mac": ["⌘", "R"],
        "other": ["Ctrl", "R"],
    },
    {
        "id": "gem.settings",
        "surface": "gemini",
        "category": "Layout & Controls",
        "title": "Open Settings",
        "description": "Configure Gemini shortcuts, models, voice, and connected apps.",
        "mac": ["⌘", ","],
        "other": ["Ctrl", ","],
    },
    {
        "id": "gem.close_quit",
        "surface": "gemini",
        "category": "Layout & Controls",
        "title": "Close Window / Hold to Quit",
        "description": "Close window (⌘W), close all (⌥⌘W), or hold ⌘Q to quit Gemini safely.",
        "mac": ["⌘", "W", "/", "Hold ⌘ Q"],
        "other": ["Ctrl", "W", "/", "Ctrl", "Q"],
    },

    # ───────────────────────── CLAUDE DESKTOP APP ─────────────────────────
    # Global & Quick Entry
    {
        "id": "claude.quick_entry",
        "surface": "claude",
        "category": "Quick Entry & Navigation",
        "title": "Quick Entry Overlay (Global)",
        "description": "Double-tap Option from any app to open Claude's floating prompt & screenshot capture (customizable in ⌘, Settings).",
        "mac": ["2× ⌥"],
        "other": ["2× Alt"],
        "essential": True,
    },
    {
        "id": "claude.command_palette",
        "surface": "claude",
        "category": "Quick Entry & Navigation",
        "title": "Command Palette",
        "description": "Quickly switch chats, run commands, or jump to views from the keyboard.",
        "mac": ["⌘", "K"],
        "other": ["Ctrl", "K"],
        "essential": True,
    },
    {
        "id": "claude.search_palette",
        "surface": "claude",
        "category": "Quick Entry & Navigation",
        "title": "Search Conversations",
        "description": "Open the dedicated Search Palette across past chats and sessions.",
        "mac": ["⌘", "⇧", "K"],
        "other": ["Ctrl", "⇧", "K"],
        "essential": True,
    },
    {
        "id": "claude.new_session",
        "surface": "claude",
        "category": "Quick Entry & Navigation",
        "title": "New Chat / Task / Session",
        "description": "Start a fresh Chat, Cowork Task, or Claude Code session depending on active tab.",
        "mac": ["⌘", "N"],
        "other": ["Ctrl", "N"],
        "essential": True,
    },
    {
        "id": "claude.toggle_sidebar",
        "surface": "claude",
        "category": "Quick Entry & Navigation",
        "title": "Toggle Sidebar",
        "description": "Show or hide the left sidebar in Claude Desktop.",
        "mac": ["⌘", "B"],
        "other": ["Ctrl", "B"],
        "essential": True,
    },
    {
        "id": "claude.prev_next_session",
        "surface": "claude",
        "category": "Quick Entry & Navigation",
        "title": "Previous / Next Session",
        "description": "Step backward (⌘⇧[) or forward (⌘⇧]) across open sessions.",
        "mac": ["⌘", "⇧", "[", "/", "]"],
        "other": ["Ctrl", "⇧", "[", "/", "]"],
        "essential": True,
    },
    {
        "id": "claude.back_forward",
        "surface": "claude",
        "category": "Quick Entry & Navigation",
        "title": "Navigate Back / Forward",
        "description": "Move back (⌘[) or forward (⌘]) in Claude's navigation history.",
        "mac": ["⌘", "[", "/", "]"],
        "other": ["Alt", "←", "/", "→"],
    },
    {
        "id": "claude.reopen_closed",
        "surface": "claude",
        "category": "Quick Entry & Navigation",
        "title": "Reopen Closed Tab / Session",
        "description": "Restore the most recently closed Claude tab or session.",
        "mac": ["⌘", "⇧", "T"],
        "other": ["Ctrl", "⇧", "T"],
    },
    {
        "id": "claude.open_file_folder",
        "surface": "claude",
        "category": "Quick Entry & Navigation",
        "title": "Open File / Open Folder",
        "description": "Open a file (⌘O) or workspace folder (⌘⇧O) in Claude Code desktop sessions.",
        "mac": ["⌘", "O", "/", "⌘", "⇧", "O"],
        "other": ["Ctrl", "Alt", "⇧", "O", "/", "Ctrl", "⇧", "O"],
    },
    # Side Panes & Split Layout (Claude Code / Cowork)
    {
        "id": "claude.toggle_terminal",
        "surface": "claude",
        "category": "Panes & Splits (Code)",
        "title": "Toggle Terminal Pane",
        "description": "Show or hide the integrated terminal pane in Claude Desktop.",
        "mac": ["⌘", "J"],
        "other": ["Ctrl", "`"],
        "essential": True,
    },
    {
        "id": "claude.toggle_diff",
        "surface": "claude",
        "category": "Panes & Splits (Code)",
        "title": "Toggle Diff Pane",
        "description": "Open or close the code changes diff review pane.",
        "mac": ["⌘", "⇧", "D"],
        "other": ["Ctrl", "⇧", "D"],
        "essential": True,
    },
    {
        "id": "claude.toggle_preview",
        "surface": "claude",
        "category": "Panes & Splits (Code)",
        "title": "Toggle Preview Pane",
        "description": "Show or hide the live preview pane (⌘⇧P also works).",
        "mac": ["⌘", "⇧", "B"],
        "other": ["Ctrl", "⇧", "B"],
    },
    {
        "id": "claude.toggle_files",
        "surface": "claude",
        "category": "Panes & Splits (Code)",
        "title": "Toggle Files Pane",
        "description": "Show or hide the workspace file tree pane.",
        "mac": ["⌘", "⇧", "F"],
        "other": ["Ctrl", "⇧", "F"],
    },
    {
        "id": "claude.toggle_side_chat",
        "surface": "claude",
        "category": "Panes & Splits (Code)",
        "title": "Toggle Side Chat",
        "description": "Open or collapse the side chat drawer.",
        "mac": ["⌘", ";"],
        "other": ["Ctrl", ";"],
    },
    {
        "id": "claude.close_side_pane",
        "surface": "claude",
        "category": "Panes & Splits (Code)",
        "title": "Close Side Pane",
        "description": "Dismiss the currently open side pane.",
        "mac": ["⌘", "\\"],
        "other": ["Ctrl", "\\"],
    },
    {
        "id": "claude.split_right_below",
        "surface": "claude",
        "category": "Panes & Splits (Code)",
        "title": "Split Session Right / Below",
        "description": "Open a new session split to the right (⌃⌘\\) or below (⌃⌘-); close split with ⌃⌘W.",
        "mac": ["⌃", "⌘", "\\", "/", "⌃", "⌘", "-"],
        "other": ["Ctrl", "Alt", "\\", "/", "Ctrl", "Alt", "-"],
        "essential": True,
    },
    {
        "id": "claude.focus_split_pane",
        "surface": "claude",
        "category": "Panes & Splits (Code)",
        "title": "Focus Previous / Next Split Pane",
        "description": "Move keyboard focus between split panes without touching the mouse.",
        "mac": ["⌃", "[", "/", "⌃", "]"],
        "other": ["Ctrl", "[", "/", "Ctrl", "]"],
    },
    {
        "id": "claude.close_split",
        "surface": "claude",
        "category": "Panes & Splits (Code)",
        "title": "Close Active Split Pane",
        "description": "Close the currently focused split session pane.",
        "mac": ["⌃", "⌘", "W"],
        "other": ["Ctrl", "Alt", "W"],
    },
    # Find, Help & App Controls
    {
        "id": "claude.shortcuts_modal",
        "surface": "claude",
        "category": "Find, Help & Controls",
        "title": "Open Built-In Shortcuts Modal",
        "description": "Pop open Claude's native keyboard shortcuts reference overlay.",
        "mac": ["⌘", "/"],
        "other": ["Ctrl", "/"],
        "essential": True,
    },
    {
        "id": "claude.find",
        "surface": "claude",
        "category": "Find, Help & Controls",
        "title": "Find / Next / Previous Match",
        "description": "Search inside the open conversation (⌘F), next match (⌘G), previous match (⌘⇧G).",
        "mac": ["⌘", "F", "/", "⌘", "G"],
        "other": ["Ctrl", "F", "/", "F3"],
    },
    {
        "id": "claude.paste_plain",
        "surface": "claude",
        "category": "Find, Help & Controls",
        "title": "Paste and Match Style (Plain Text)",
        "description": "Paste clipboard text stripped of rich formatting.",
        "mac": ["⌘", "⇧", "V"],
        "other": ["Ctrl", "⇧", "V"],
    },
    {
        "id": "claude.settings",
        "surface": "claude",
        "category": "Find, Help & Controls",
        "title": "Open Settings",
        "description": "Configure Quick Entry hotkey, dictation, MCP servers, and desktop options.",
        "mac": ["⌘", ","],
        "other": ["Ctrl", ","],
    },
    {
        "id": "claude.zoom",
        "surface": "claude",
        "category": "Find, Help & Controls",
        "title": "Zoom In / Out / Reset",
        "description": "Scale Claude Desktop UI larger (⌘+), smaller (⌘-), or actual size (⌘0).",
        "mac": ["⌘", "+", "/", "-", "/", "0"],
        "other": ["Ctrl", "+", "/", "-", "/", "0"],
    },
    {
        "id": "claude.reload",
        "surface": "claude",
        "category": "Find, Help & Controls",
        "title": "Reload / Force Reload",
        "description": "Reload the view (⌘R) or hard reload bypassing cache (⌘⇧R).",
        "mac": ["⌘", "R", "/", "⌘", "⇧", "R"],
        "other": ["Ctrl", "R", "/", "Ctrl", "⇧", "R"],
    },

    # ───────────────────────── GOOGLE CHROME ─────────────────────────
    # Tabs, Split View & Windows
    {
        "id": "chr.new_tab",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "New Tab",
        "description": "Open a new browser tab and focus the omnibox.",
        "mac": ["⌘", "T"],
        "other": ["Ctrl", "T"],
        "essential": True,
    },
    {
        "id": "chr.reopen_tab",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "Reopen Last Closed Tab",
        "description": "Restore recently closed tabs (or windows) in reverse order.",
        "mac": ["⌘", "⇧", "T"],
        "other": ["Ctrl", "⇧", "T"],
        "essential": True,
    },
    {
        "id": "chr.search_tabs",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "Search Open & Recent Tabs",
        "description": "Fuzzy-search across all open tabs and recently closed tabs in every window.",
        "mac": ["⌘", "⇧", "A"],
        "other": ["Ctrl", "⇧", "A"],
        "essential": True,
    },
    {
        "id": "chr.split_view",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "Add Tab to New Split View",
        "description": "Chrome native side-by-side Tab Split View (optional Hammerspoon ⌃⌥⌘S also toggles/separates it).",
        "mac": ["⌥", "⌘", "S"],
        "other": ["Alt", "Ctrl", "S"],
        "essential": True,
    },
    {
        "id": "chr.vertical_tabs",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "Toggle Vertical Tabs",
        "description": "Switch Chrome between horizontal top tabs and vertical sidebar tabs (View → Show Tabs Vertically).",
        "mac": ["⌥", "⌘", "V"],
        "other": ["Alt", "⇧", "V"],
        "essential": True,
    },
    {
        "id": "chr.switch_tabs",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "Next / Previous Tab",
        "description": "Cycle tabs forward (⌃Tab) or backward (⌃⇧Tab); ⌥⌘→ / ⌥⌘← also work.",
        "mac": ["⌃", "Tab", "/", "⌃", "⇧", "Tab"],
        "other": ["Ctrl", "Tab", "/", "Ctrl", "⇧", "Tab"],
        "essential": True,
    },
    {
        "id": "chr.jump_tab",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "Jump to Tab 1–8 / Last Tab (9)",
        "description": "Jump straight to tabs 1–8, or press ⌘9 for the rightmost tab.",
        "mac": ["⌘", "1", "–", "9"],
        "other": ["Ctrl", "1", "–", "9"],
        "essential": True,
    },
    {
        "id": "chr.close_tab",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "Close Tab / Window / All",
        "description": "Close current tab (⌘W), close window (⌘⇧W), or close all windows (⌥⇧⌘W).",
        "mac": ["⌘", "W", "/", "⌘", "⇧", "W"],
        "other": ["Ctrl", "W", "/", "Ctrl", "⇧", "W"],
    },
    {
        "id": "chr.new_window_incognito",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "New Window / Incognito Window",
        "description": "Open a new Chrome window (⌘N) or Incognito window (⌘⇧N).",
        "mac": ["⌘", "N", "/", "⌘", "⇧", "N"],
        "other": ["Ctrl", "N", "/", "Ctrl", "⇧", "N"],
    },
    {
        "id": "chr.link_bg_fg",
        "surface": "chrome",
        "category": "Tabs & Split View",
        "title": "Open Link in Background / Foreground Tab",
        "description": "⌘+Click opens a link in a background tab; ⌘⇧+Click opens and switches to it immediately.",
        "mac": ["⌘", "+ Click", "/", "⌘", "⇧", "+ Click"],
        "other": ["Ctrl", "+ Click", "/", "Ctrl", "⇧", "+ Click"],
    },
    # Omnibox, Navigation & History
    {
        "id": "chr.location_bar",
        "surface": "chrome",
        "category": "Navigation & Search",
        "title": "Focus Address Bar (Omnibox)",
        "description": "Highlight the URL bar to type a URL, search query, or @tabs / @bookmarks / @history.",
        "mac": ["⌘", "L"],
        "other": ["Ctrl", "L"],
        "essential": True,
    },
    {
        "id": "chr.back_forward",
        "surface": "chrome",
        "category": "Navigation & Search",
        "title": "Navigate Back / Forward",
        "description": "Go back (⌘[) or forward (⌘]) in the current tab's history.",
        "mac": ["⌘", "[", "/", "]"],
        "other": ["Alt", "←", "/", "→"],
        "essential": True,
    },
    {
        "id": "chr.reload",
        "surface": "chrome",
        "category": "Navigation & Search",
        "title": "Reload / Hard Reload (Bypass Cache)",
        "description": "Refresh page (⌘R) or force reload ignoring cached assets (⌘⇧R); ⌘. stops loading.",
        "mac": ["⌘", "R", "/", "⌘", "⇧", "R"],
        "other": ["Ctrl", "R", "/", "Ctrl", "⇧", "R"],
        "essential": True,
    },
    {
        "id": "chr.find",
        "surface": "chrome",
        "category": "Navigation & Search",
        "title": "Find on Page (Next / Previous)",
        "description": "Open Find bar (⌘F), jump next (⌘G or Enter), jump previous (⌘⇧G or ⇧Enter).",
        "mac": ["⌘", "F", "/", "⌘", "G"],
        "other": ["Ctrl", "F", "/", "F3"],
        "essential": True,
    },
    {
        "id": "chr.history_downloads",
        "surface": "chrome",
        "category": "Navigation & Search",
        "title": "Full History / Downloads",
        "description": "Open Full History (⌘Y) or Downloads manager (⌘⇧J).",
        "mac": ["⌘", "Y", "/", "⌘", "⇧", "J"],
        "other": ["Ctrl", "H", "/", "Ctrl", "J"],
    },
    {
        "id": "chr.clear_data",
        "surface": "chrome",
        "category": "Navigation & Search",
        "title": "Delete Browsing Data",
        "description": "Open Chrome's Clear Browsing Data dialog (cache, cookies, history).",
        "mac": ["⌘", "⇧", "⌫"],
        "other": ["Ctrl", "⇧", "Del"],
    },
    # Bookmarks, View & Fullscreen
    {
        "id": "chr.bookmark_tab",
        "surface": "chrome",
        "category": "Bookmarks & View",
        "title": "Bookmark Tab / All Tabs",
        "description": "Save current tab as a bookmark (⌘D) or bookmark all open tabs into a folder (⌘⇧D).",
        "mac": ["⌘", "D", "/", "⌘", "⇧", "D"],
        "other": ["Ctrl", "D", "/", "Ctrl", "⇧", "D"],
    },
    {
        "id": "chr.bookmarks_bar_mgr",
        "surface": "chrome",
        "category": "Bookmarks & View",
        "title": "Toggle Bookmarks Bar / Manager",
        "description": "Show or hide the Bookmarks Bar (⌘⇧B), or open Bookmarks Manager (⌥⌘B).",
        "mac": ["⌘", "⇧", "B", "/", "⌥", "⌘", "B"],
        "other": ["Ctrl", "⇧", "B", "/", "Ctrl", "⇧", "O"],
    },
    {
        "id": "chr.hs_oled_zerobar",
        "surface": "chrome",
        "category": "Bookmarks & View",
        "title": "Zero-Bar Fullscreen (Hammerspoon)",
        "description": "Auto-hides toolbar & enters immersive 0-bar fullscreen (hover top edge for tabs/omnibox).",
        "mac": ["⌃", "⌥", "⌘", "B"],
        "other": ["⌃", "⌥", "⌘", "B"],
        "badge": "HS",
        "essential": True,
    },
    {
        "id": "chr.fullscreen_toolbar",
        "surface": "chrome",
        "category": "Bookmarks & View",
        "title": "Toggle Toolbar in Full Screen",
        "description": "Show or hide the tab/URL toolbar while in Chrome Full Screen (⌃⌘F toggles Full Screen).",
        "mac": ["⌘", "⇧", "F"],
        "other": ["F11"],
    },
    {
        "id": "chr.zoom",
        "surface": "chrome",
        "category": "Bookmarks & View",
        "title": "Zoom In / Out / Actual Size",
        "description": "Scale page zoom up (⌘+), down (⌘-), or reset to 100% (⌘0).",
        "mac": ["⌘", "+", "/", "-", "/", "0"],
        "other": ["Ctrl", "+", "/", "-", "/", "0"],
    },
    {
        "id": "chr.paste_plain",
        "surface": "chrome",
        "category": "Bookmarks & View",
        "title": "Paste Plain Text (Match Style)",
        "description": "Paste into web forms, docs, or emails without carrying over source styling.",
        "mac": ["⌘", "⇧", "V"],
        "other": ["Ctrl", "⇧", "V"],
    },
    # DevTools & Diagnostics
    {
        "id": "chr.devtools",
        "surface": "chrome",
        "category": "DevTools & Power",
        "title": "Toggle Chrome DevTools",
        "description": "Open or close Developer Tools on the active tab.",
        "mac": ["⌥", "⌘", "I"],
        "other": ["Ctrl", "⇧", "I"],
        "essential": True,
    },
    {
        "id": "chr.inspect_element",
        "surface": "chrome",
        "category": "DevTools & Power",
        "title": "Inspect Element Picker",
        "description": "Open DevTools directly in Element Inspector hover mode (View → Developer → Inspect Elements).",
        "mac": ["⌥", "⌘", "C"],
        "other": ["Ctrl", "⇧", "C"],
        "essential": True,
    },
    {
        "id": "chr.js_console",
        "surface": "chrome",
        "category": "DevTools & Power",
        "title": "Open JavaScript Console",
        "description": "Jump straight to the DevTools JavaScript Console panel.",
        "mac": ["⌥", "⌘", "J"],
        "other": ["Ctrl", "⇧", "J"],
    },
    {
        "id": "chr.view_source",
        "surface": "chrome",
        "category": "DevTools & Power",
        "title": "View Page Source",
        "description": "Open the raw HTML source of the active page in a new tab.",
        "mac": ["⌥", "⌘", "U"],
        "other": ["Ctrl", "U"],
    },
    {
        "id": "chr.task_manager",
        "surface": "chrome",
        "category": "DevTools & Power",
        "title": "Chrome Task Manager",
        "description": "Inspect per-tab/extension CPU, GPU, and RAM usage (Window → Task Manager).",
        "mac": ["⌥", "⌘", "T"],
        "other": ["⇧", "Esc"],
    },
    {
        "id": "chr.settings",
        "surface": "chrome",
        "category": "DevTools & Power",
        "title": "Chrome Settings",
        "description": "Open chrome://settings in a new tab.",
        "mac": ["⌘", ","],
        "other": ["Alt", "E", "then", "S"],
    },
    # ------------------------------------------------------------------
    # Windows 11, PowerToys & Raycast
    # ------------------------------------------------------------------
    {
        "id": "win.snap_layouts",
        "surface": "windows",
        "category": "Windows 11 Tiling & Desktops",
        "title": "Windows 11 Snap Layouts Picker",
        "description": "Open the native Windows 11 Snap Layout grid for the active window.",
        "mac": ["Win", "Z"],
        "other": ["Win", "Z"],
        "essential": True,
    },
    {
        "id": "win.snap_halves",
        "surface": "windows",
        "category": "Windows 11 Tiling & Desktops",
        "title": "Snap Window Left / Right / Max / Min",
        "description": "Snap the active window to left/right halves, maximize (↑), or restore/minimize (↓).",
        "mac": ["Win", "←", "→", "↑", "↓"],
        "other": ["Win", "←", "→", "↑", "↓"],
        "essential": True,
    },
    {
        "id": "win.move_monitor",
        "surface": "windows",
        "category": "Windows 11 Tiling & Desktops",
        "title": "Move Window Between Monitors",
        "description": "Throw the focused window instantly to the adjacent display.",
        "mac": ["Win", "⇧", "←", "/", "→"],
        "other": ["Win", "⇧", "←", "/", "→"],
        "essential": True,
    },
    {
        "id": "win.virtual_desktop_switch",
        "surface": "windows",
        "category": "Windows 11 Tiling & Desktops",
        "title": "Switch Virtual Desktop Left / Right",
        "description": "Switch cleanly between adjacent Windows 11 virtual desktops.",
        "mac": ["Win", "Ctrl", "←", "/", "→"],
        "other": ["Win", "Ctrl", "←", "/", "→"],
        "essential": True,
    },
    {
        "id": "win.task_view",
        "surface": "windows",
        "category": "Windows 11 Tiling & Desktops",
        "title": "Task View (All Windows & Desktops)",
        "description": "View all open windows and virtual desktops across connected monitors.",
        "mac": ["Win", "Tab"],
        "other": ["Win", "Tab"],
        "essential": True,
    },
    {
        "id": "win.virtual_desktop_new_close",
        "surface": "windows",
        "category": "Windows 11 Tiling & Desktops",
        "title": "New / Close Virtual Desktop",
        "description": "Create a new virtual desktop (Win+Ctrl+D) or close the current one (Win+Ctrl+F4).",
        "mac": ["Win", "Ctrl", "D", "/", "F4"],
        "other": ["Win", "Ctrl", "D", "/", "F4"],
    },
    {
        "id": "win.show_desktop",
        "surface": "windows",
        "category": "Windows 11 Tiling & Desktops",
        "title": "Show / Restore Desktop",
        "description": "Minimize all windows to show the desktop; press again to restore them.",
        "mac": ["Win", "D"],
        "other": ["Win", "D"],
    },
    {
        "id": "win.fancyzones_editor",
        "surface": "windows",
        "category": "PowerToys & Launchers",
        "title": "PowerToys FancyZones Layout Editor",
        "description": "Open FancyZones editor; hold Shift while dragging any window to snap into custom zones.",
        "mac": ["Win", "⇧", "`"],
        "other": ["Win", "⇧", "`"],
        "essential": True,
    },
    {
        "id": "win.powertoys_run",
        "surface": "windows",
        "category": "PowerToys & Launchers",
        "title": "PowerToys Command Palette / Run",
        "description": "Open Microsoft PowerToys quick launcher for apps, files, calculations, and shell commands.",
        "mac": ["Alt", "Space"],
        "other": ["Alt", "Space"],
        "essential": True,
    },
    {
        "id": "win.raycast_open",
        "surface": "windows",
        "category": "PowerToys & Launchers",
        "title": "Open Raycast",
        "description": "Launch Raycast quick launcher, script commands, and clipboard tools (hotkey customizable in Settings).",
        "mac": ["⌘", "Space"],
        "other": ["Alt", "Space"],
    },
    {
        "id": "win.powertoys_always_on_top",
        "surface": "windows",
        "category": "PowerToys & Launchers",
        "title": "PowerToys Always on Top",
        "description": "Pin or unpin the active window above all other windows.",
        "mac": ["Win", "Ctrl", "T"],
        "other": ["Win", "Ctrl", "T"],
    },
    {
        "id": "win.powertoys_color_picker",
        "surface": "windows",
        "category": "PowerToys & Launchers",
        "title": "PowerToys Color Picker",
        "description": "Sample any pixel color on screen and copy HEX/RGB/HSL values.",
        "mac": ["Win", "⇧", "C"],
        "other": ["Win", "⇧", "C"],
    },
    {
        "id": "win.powertoys_text_extractor",
        "surface": "windows",
        "category": "PowerToys & Launchers",
        "title": "PowerToys Text Extractor (OCR)",
        "description": "Drag a region anywhere on screen to OCR and copy text to the clipboard.",
        "mac": ["Win", "⇧", "T"],
        "other": ["Win", "⇧", "T"],
    },
    {
        "id": "win.clipboard_history",
        "surface": "windows",
        "category": "System & Productivity",
        "title": "Windows Clipboard History",
        "description": "Open Windows 11 multi-item clipboard history and pinned snippets.",
        "mac": ["Win", "V"],
        "other": ["Win", "V"],
        "essential": True,
    },
    {
        "id": "win.snipping_tool",
        "surface": "windows",
        "category": "System & Productivity",
        "title": "Snipping Tool Region Capture",
        "description": "Capture a screen region, window, or full display directly to clipboard.",
        "mac": ["Win", "⇧", "S"],
        "other": ["Win", "⇧", "S"],
        "essential": True,
    },
    {
        "id": "win.voice_typing",
        "surface": "windows",
        "category": "System & Productivity",
        "title": "Windows 11 Voice Typing",
        "description": "Start or stop built-in Windows speech-to-text dictation in any text field.",
        "mac": ["Win", "H"],
        "other": ["Win", "H"],
    },
    {
        "id": "win.quick_link_menu",
        "surface": "windows",
        "category": "System & Productivity",
        "title": "Power User Quick Link Menu",
        "description": "Open the Win+X menu for Windows Terminal, Task Manager, Device Manager, and Settings.",
        "mac": ["Win", "X"],
        "other": ["Win", "X"],
    },
    {
        "id": "win.lock_screen",
        "surface": "windows",
        "category": "System & Productivity",
        "title": "Lock Workstation",
        "description": "Immediately lock your Windows session.",
        "mac": ["Win", "L"],
        "other": ["Win", "L"],
    },
]

DATA_DIR = Path(os.path.expanduser("~/.gemini/antigravity/plugin_data/shortcut-coach"))
FALLBACK_PLUGIN_DATA_DIR = Path.home() / ".gemini" / "config" / "plugins" / "shortcut-coach" / "data"


VALID_SURFACES = ("app", "cli", "ide", "gemini", "claude", "chrome", "macos", "windows")


def default_state() -> Dict[str, Any]:
    is_win = os.name == "nt"
    pinned = list(DEFAULT_PINNED_WINDOWS) + list(DEFAULT_PINNED) if is_win else list(DEFAULT_PINNED)
    return {
        "pinned": pinned,
        "mastered": [],
        "overrides": {},
        "customShortcuts": [],
        "streaks": {},
        "prefs": {
            "platform": "other" if is_win else "mac",
            "surface": "windows" if is_win else "app",
            "hideMastered": False,
            "onlyEssentials": False,
        },
    }


def state_path() -> Path:
    return DATA_DIR / "state.json"


def load_state() -> Dict[str, Any]:
    p = state_path()
    st = default_state()
    if not p.exists():
        return st
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for k in ("pinned", "mastered", "overrides", "customShortcuts", "streaks"):
                if k in raw:
                    st[k] = raw[k]
            if isinstance(raw.get("prefs"), dict):
                st["prefs"].update(raw["prefs"])
    except Exception:
        pass
    return st


def save_state(st: Dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    target = state_path()
    fd, tmp_name = tempfile.mkstemp(prefix="state_", suffix=".tmp", dir=str(DATA_DIR))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(st, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def format_cli_key_combo(combo: str, is_mac: bool) -> List[str]:
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    out: List[str] = []
    mapping_mac = {
        "ctrl": "⌃",
        "control": "⌃",
        "alt": "⌥",
        "opt": "⌥",
        "option": "⌥",
        "shift": "⇧",
        "cmd": "⌘",
        "meta": "⌘",
        "super": "⌘",
        "enter": "Enter",
        "return": "Enter",
        "esc": "Esc",
        "escape": "Esc",
        "tab": "Tab",
        "up": "↑",
        "down": "↓",
        "left": "←",
        "right": "→",
        "pgup": "PgUp",
        "pgdn": "PgDn",
        "pageup": "PgUp",
        "pagedown": "PgDn",
        "space": "Space",
    }
    mapping_other = {
        "ctrl": "Ctrl",
        "control": "Ctrl",
        "alt": "Alt",
        "opt": "Alt",
        "option": "Alt",
        "shift": "⇧",
        "cmd": "Meta",
        "meta": "Meta",
        "super": "Win",
        "win": "Win",
        "enter": "Enter",
        "return": "Enter",
        "esc": "Esc",
        "escape": "Esc",
        "tab": "Tab",
        "up": "↑",
        "down": "↓",
        "left": "←",
        "right": "→",
        "pgup": "PgUp",
        "pgdn": "PgDn",
        "pageup": "PgUp",
        "pagedown": "PgDn",
        "space": "Space",
    }
    mp = mapping_mac if is_mac else mapping_other
    for p in parts:
        low = p.lower()
        if low in mp:
            out.append(mp[low])
        elif len(p) == 1:
            out.append(p.upper())
        else:
            out.append(p)
    return out


def read_cli_keybindings() -> Dict[str, List[str]]:
    if not CLI_KEYBINDINGS_PATH.exists():
        return {}
    try:
        raw = json.loads(CLI_KEYBINDINGS_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                k: v
                for k, v in raw.items()
                if isinstance(k, str) and isinstance(v, list) and all(isinstance(x, str) for x in v)
            }
    except Exception:
        pass
    return {}


def read_macos_desktop_jump_status() -> Optional[bool]:
    """Return True if Switch-to-Desktop-1 (hotkey 118) is enabled in macOS preferences, False if not."""
    if not MACOS_HOTKEYS_PLIST.exists():
        return None
    try:
        with MACOS_HOTKEYS_PLIST.open("rb") as f:
            pl = plistlib.load(f)
        hk = (pl.get("AppleSymbolicHotKeys") or {}).get("118")
        return bool(isinstance(hk, dict) and hk.get("enabled"))
    except Exception:
        return None


def build_payload(initial_view: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    st = load_state()
    cli_overrides = read_cli_keybindings()
    desktop_jump_enabled = read_macos_desktop_jump_status()
    overrides = st.get("overrides") or {}
    merged: List[Dict[str, Any]] = []
    cli_synced_count = 0

    for base in CATALOG:
        item = copy.deepcopy(base)
        item["defaultMac"] = list(base["mac"])
        item["defaultOther"] = list(base["other"])

        if item["id"] == "mac.jump_desktop" and desktop_jump_enabled is False:
            item["description"] = (
                "Jump straight to Desktop 1–9 (currently OFF — enable in System Settings → Keyboard → "
                "Keyboard Shortcuts → Mission Control)."
            )

        # Apply live CLI keybindings.json override if present
        cmd_key = item.get("cliCommand")
        if cmd_key and cmd_key in cli_overrides:
            combos = cli_overrides[cmd_key]
            if len(combos) == 0:
                item["mac"] = ["Disabled"]
                item["other"] = ["Disabled"]
            else:
                mac_tokens: List[str] = []
                other_tokens: List[str] = []
                for idx, combo in enumerate(combos[:2]):
                    if idx > 0:
                        mac_tokens.append("/")
                        other_tokens.append("/")
                    mac_tokens.extend(format_cli_key_combo(combo, True))
                    other_tokens.extend(format_cli_key_combo(combo, False))
                item["mac"] = mac_tokens
                item["other"] = other_tokens
            item["syncedFromCli"] = True
            cli_synced_count += 1

        # Apply user's in-app manual override if present
        if item["id"] in overrides and isinstance(overrides[item["id"]], dict):
            ov = overrides[item["id"]]
            if ov.get("mac"):
                item["mac"] = list(ov["mac"])
            if ov.get("other"):
                item["other"] = list(ov["other"])
            item["overridden"] = True

        merged.append(item)

    # Append user-created custom shortcuts
    for custom in st.get("customShortcuts") or []:
        if isinstance(custom, dict) and custom.get("id") and custom.get("title"):
            c = copy.deepcopy(custom)
            c["custom"] = True
            merged.append(c)

    payload: Dict[str, Any] = {
        "shortcuts": merged,
        "state": st,
        "cliKeybindingsPath": str(CLI_KEYBINDINGS_PATH),
        "cliOverridesCount": cli_synced_count,
    }
    if initial_view:
        clean_iv = {k: v for k, v in initial_view.items() if v is not None and v != ""}
        if clean_iv:
            payload["initialView"] = clean_iv
    return payload


def apply_mutation(action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    st = load_state()

    if action == "toggle_pin":
        sid = str(payload.get("id") or "")
        if sid:
            pinned = list(st["pinned"])
            if sid in pinned:
                pinned.remove(sid)
            else:
                pinned.append(sid)
            st["pinned"] = pinned

    elif action == "toggle_mastered":
        sid = str(payload.get("id") or "")
        if sid:
            mastered = list(st["mastered"])
            if sid in mastered:
                mastered.remove(sid)
            else:
                mastered.append(sid)
            st["mastered"] = mastered

    elif action == "record_drill":
        sid = str(payload.get("id") or "")
        correct = bool(payload.get("correct"))
        if sid:
            streaks = dict(st["streaks"])
            if correct:
                streaks[sid] = int(streaks.get(sid, 0)) + 1
                if streaks[sid] >= 3 and sid not in st["mastered"]:
                    st["mastered"].append(sid)
            else:
                streaks[sid] = 0
            st["streaks"] = streaks

    elif action in ("set_override", "edit_custom"):
        sid = str(payload.get("id") or "")
        mac = [str(x) for x in (payload.get("mac") or []) if str(x).strip()]
        other = [str(x) for x in (payload.get("other") or []) if str(x).strip()]
        if sid and (mac or other):
            eff_mac = mac or other
            eff_other = other or mac
            # Check if editing a custom shortcut directly
            updated_custom = False
            for c in st["customShortcuts"]:
                if c.get("id") == sid:
                    c["mac"] = eff_mac
                    c["other"] = eff_other
                    if payload.get("title") and str(payload["title"]).strip():
                        c["title"] = str(payload["title"]).strip()
                    if "description" in payload and payload["description"] is not None:
                        c["description"] = str(payload["description"]).strip()
                    if payload.get("category") and str(payload["category"]).strip():
                        c["category"] = str(payload["category"]).strip()
                    updated_custom = True
                    break
            if not updated_custom:
                st["overrides"][sid] = {"mac": eff_mac, "other": eff_other}

    elif action == "reset_override":
        sid = str(payload.get("id") or "")
        if sid and sid in st["overrides"]:
            del st["overrides"][sid]

    elif action == "add_custom":
        title = str(payload.get("title") or "").strip()
        mac = [str(x) for x in (payload.get("mac") or []) if str(x).strip()]
        other = [str(x) for x in (payload.get("other") or []) if str(x).strip()]
        surface = str(payload.get("surface") or "app")
        if surface not in VALID_SURFACES:
            surface = "app"
        if title and (mac or other):
            eff_mac = mac or other
            eff_other = other or mac
            new_id = f"custom.{uuid.uuid4().hex[:8]}"
            st["customShortcuts"].append(
                {
                    "id": new_id,
                    "surface": surface,
                    "category": str(payload.get("category") or "Custom").strip() or "Custom",
                    "title": title,
                    "description": str(payload.get("description") or "Custom shortcut").strip(),
                    "mac": eff_mac,
                    "other": eff_other,
                    "custom": True,
                }
            )

    elif action == "delete_custom":
        sid = str(payload.get("id") or "")
        if sid:
            st["customShortcuts"] = [c for c in st["customShortcuts"] if c.get("id") != sid]
            st["pinned"] = [x for x in st["pinned"] if x != sid]
            st["mastered"] = [x for x in st["mastered"] if x != sid]
            st["streaks"].pop(sid, None)

    elif action == "set_prefs":
        prefs = dict(st["prefs"])
        if payload.get("platform") in ("mac", "other"):
            prefs["platform"] = payload["platform"]
        if payload.get("surface") in VALID_SURFACES:
            prefs["surface"] = payload["surface"]
        if "hideMastered" in payload:
            prefs["hideMastered"] = bool(payload["hideMastered"])
        if "onlyEssentials" in payload:
            prefs["onlyEssentials"] = bool(payload["onlyEssentials"])
        st["prefs"] = prefs

    else:
        raise ValueError(f"Unknown mutation action: {action}")

    save_state(st)
    return build_payload()


def load_html() -> str:
    env_path = os.environ.get("SHORTCUT_COACH_HTML")
    p = Path(env_path) if env_path else DEFAULT_HTML_PATH
    if not p.exists():
        raise FileNotFoundError(f"Shortcut Coach UI bundle missing at {p}")
    return p.read_text(encoding="utf-8")


TOOLS = [
    {
        "name": "open_shortcuts",
        "title": "Shortcuts",
        "description": (
            "Open the always-accessible Shortcut Coach in the side panel or sidebar. "
            "Displays verified shortcuts for Antigravity App, CLI (agy), IDE, Gemini, Claude Desktop, "
            "Google Chrome, macOS Spaces/Tiling/Hammerspoon, and Windows 11 "
            "(Snap Layouts, Virtual Desktops, PowerToys, Raycast) with a pinned "
            "'Practicing Now' strip, mastery tracking, custom overrides, and an active-recall Drill trainer."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "surface": {
                    "type": "string",
                    "enum": ["app", "cli", "ide", "gemini", "claude", "chrome", "macos", "windows"],
                    "description": "Optional initial app/surface tab ('app', 'cli', 'ide', 'gemini', 'claude', 'chrome', 'macos', or 'windows').",
                },
                "category": {
                    "type": "string",
                    "description": "Optional initial category filter.",
                },
                "query": {
                    "type": "string",
                    "description": "Optional initial search query.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["sheet", "drill"],
                    "description": "Optional initial view mode ('sheet' for cheat sheet, 'drill' for flashcard/quiz practice).",
                },
            },
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Shortcuts"},
                    {"type": "global", "title": "Shortcuts"},
                ]
            },
        },
    },
    {
        "name": "shortcuts_get_state",
        "title": "Load shortcut state",
        "description": "App-only tool: loads the shortcut catalog, live CLI overrides, and saved mastery state.",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "shortcuts_update_state",
        "title": "Save shortcut progress",
        "description": "App-only tool: persists pins, mastery checkmarks, drill streaks, preferences, and custom shortcuts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "toggle_pin",
                        "toggle_mastered",
                        "record_drill",
                        "set_override",
                        "edit_custom",
                        "reset_override",
                        "add_custom",
                        "delete_custom",
                        "set_prefs",
                    ],
                },
                "payload": {"type": "object"},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]


def handle_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "open_shortcuts":
        iv = {
            k: args.get(k)
            for k in ("surface", "category", "query", "mode")
            if args.get(k) is not None
        }
        payload = build_payload(iv or None)
        st = payload["state"]
        app_total = sum(1 for s in payload["shortcuts"] if s["surface"] == "app")
        app_mastered = sum(
            1 for s in payload["shortcuts"] if s["surface"] == "app" and s["id"] in st["mastered"]
        )
        win_total = sum(1 for s in payload["shortcuts"] if s["surface"] == "windows")
        summary = (
            f"Shortcut Coach ready ({app_mastered}/{app_total} Antigravity App shortcuts mastered, "
            f"{win_total} Windows 11 bindings, {len(st['pinned'])} pinned to Practicing Now; "
            f"covers Antigravity App/CLI/IDE, Gemini, Claude, Chrome, macOS, and Windows + Drill mode)."
        )
        return {"content": [{"type": "text", "text": summary}], "structuredContent": payload}

    if name == "shortcuts_get_state":
        payload = build_payload()
        return {"content": [{"type": "text", "text": "Loaded shortcut state."}], "structuredContent": payload}

    if name == "shortcuts_update_state":
        action = str(args.get("action") or "")
        mut_payload = args.get("payload") if isinstance(args.get("payload"), dict) else {}
        payload = apply_mutation(action, mut_payload)
        return {"content": [{"type": "text", "text": f"Updated ({action})."}], "structuredContent": payload}

    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: Dict[str, Any], use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def _read_exact(stream: Any, length: int) -> bytes:
    """Read exactly `length` bytes from a binary stream, looping over short pipe reads."""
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
            if raw.lower().startswith(b"content-length:") or (
                not raw.startswith(b"{") and not raw.startswith(b"[") and b":" in raw
            ):
                use_cl = True
                headers: Dict[str, str] = {}
                cur = raw
                while cur:
                    if b":" in cur:
                        k, v = cur.split(b":", 1)
                        headers[k.decode("ascii", errors="replace").strip().lower()] = (
                            v.decode("ascii", errors="replace").strip()
                        )
                    sep = sys.stdin.buffer.readline()
                    if not sep or sep in (b"\r\n", b"\n"):
                        break
                    cur = sep.strip()
                if "content-length" not in headers:
                    _write_msg(
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Missing Content-Length header"}},
                        use_cl,
                    )
                    continue
                length = int(headers["content-length"])
                if length < 0:
                    raise ValueError("Negative Content-Length")
                body = _read_exact(sys.stdin.buffer, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            _write_msg(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                use_cl,
            )
            continue

        if not isinstance(msg, dict):
            _write_msg(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected JSON object"}},
                use_cl,
            )
            continue

        method = msg.get("method")
        req_id = msg.get("id")
        if req_id is None:
            continue
        try:
            if method == "initialize":
                cp = (msg.get("params") or {}).get("protocolVersion", "2025-03-26")
                proto = cp if cp in SUPPORTED_PROTOCOLS else "2025-03-26"
                result: Dict[str, Any] = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                    },
                    "serverInfo": {"name": "shortcut-coach", "version": "1.1.0"},
                    "instructions": (
                        "Interactive Antigravity Shortcut Coach side-pane and sidebar app with mastery "
                        "tracking, pinned practice strip, custom overrides, and active-recall drill trainer "
                        "(macOS + Windows 11)."
                    ),
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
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
                            "name": "Antigravity Shortcut Coach",
                            "description": "Always-accessible Antigravity keyboard shortcuts cheat sheet & active-recall trainer.",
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
                                "text": load_html(),
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                _write_msg(
                    {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}},
                    use_cl,
                )
                continue
            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg(
                {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}},
                use_cl,
            )


def resolve_data_dir(raw_dir: Optional[str]) -> Path:
    """Resolve --data-dir while guarding against unexpanded ${PLUGIN_DATA} template literals."""
    if not raw_dir:
        return DATA_DIR
    cleaned = raw_dir.strip()
    if not cleaned or "${" in cleaned or cleaned.startswith("$"):
        return FALLBACK_PLUGIN_DATA_DIR
    return Path(os.path.expanduser(cleaned))


def run_cli(surface: str, query: str) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    payload = build_payload()
    items = [s for s in payload["shortcuts"] if s["surface"] == surface]
    use_other = (surface == "windows") or (surface != "macos" and os.name == "nt")
    if query:
        q = query.lower()
        items = [
            s
            for s in items
            if q in f"{s['title']} {s['description']} {s['category']} {' '.join(s['mac'])} {' '.join(s['other'])}".lower()
        ]
    cur_cat = None
    for s in items:
        if s["category"] != cur_cat:
            cur_cat = s["category"]
            print(f"\n[{cur_cat}]")
        keys = " ".join(s["other"] if use_other else s["mac"])
        mark = "✓" if s["id"] in payload["state"]["mastered"] else ("★" if s["id"] in payload["state"]["pinned"] else " ")
        print(f"  {mark} {keys:<18} {s['title']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Antigravity Shortcut Coach MCP App Server")
    parser.add_argument("--data-dir", default=None, help="Directory for persistent user progress JSON")
    parser.add_argument("--cli", nargs="?", const="", default=None, help="Print terminal cheat sheet (optional search query)")
    parser.add_argument("--surface", default="windows" if os.name == "nt" else "app", choices=list(VALID_SURFACES))
    ns = parser.parse_args()
    if ns.data_dir is not None:
        DATA_DIR = resolve_data_dir(ns.data_dir)
    if ns.cli is not None:
        run_cli(ns.surface, ns.cli)
    else:
        serve_stdio()
