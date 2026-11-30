---
name: shortcuts
description: Open the Shortcut Coach side panel or sidebar view to browse, pin, customize, or drill keyboard shortcuts for Antigravity (App, CLI, IDE), Gemini, Claude Desktop, Google Chrome, macOS Spaces/Hammerspoon, and Windows 11 (Snap Layouts, Virtual Desktops, PowerToys, Raycast). Use whenever the user asks about shortcuts in any of those apps, wants to practice keybindings, or runs /shortcuts.
---

# Shortcut Coach

Use the `open_shortcuts` tool from the `shortcut-coach_shortcuts` MCP server to open the interactive **Shortcuts** panel in Antigravity's side pane.

## Arguments

- `surface`: `"app"` (default on macOS/Linux), `"cli"`, `"ide"`, `"gemini"`, `"claude"`, `"chrome"`, `"macos"`, or `"windows"` (Windows 11, PowerToys & Raycast; default on Windows)
- `mode`: `"sheet"` (cheat sheet, default) or `"drill"` (active-recall quiz / flashcards)
- `query`: optional filter string (e.g., `"split"`, `"space"`, `"terminal"`, `"devtools"`, `"snap"`, `"fancyzones"`)
- `category`: optional category filter

## Usage

- If the user says `/shortcuts` or asks to see their shortcuts, call `open_shortcuts({})`.
- If the user says `/shortcuts drill` or wants to practice, call `open_shortcuts({"mode": "drill"})`.
- If the user asks specifically for Windows 11, PowerToys, Raycast, Gemini, Claude, Chrome, macOS, CLI, or IDE keys, pass the matching `surface` value (e.g., `open_shortcuts({"surface": "windows"})`).
- Remind the user once (if helpful) that they can right-click the **Shortcuts** tab and choose **Pin Tab** to keep it permanently docked in the side panel (`⌘⇧B` on macOS / `Ctrl+Shift+B` on Windows & Linux toggles the side panel anytime), or open it full-page from **Shortcuts** in the left sidebar.
