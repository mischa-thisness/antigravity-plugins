---
name: computer-use
description: >-
  Unified web + macOS computer-use playbook combining Antigravity's built-in browser subagent,
  Browserbase (browse), Chrome DevTools, and macOS native bridge tools (Desktop State, Window
  Management, AudioGuard, Spotlight/Content Search, HUD & Toast Notifications, Reminders, Notes,
  Shortcuts, Clipboard, Multi-Monitor/Window Screen Capture). Use when automating cross-app desktop
  and browser workflows.
---

# Unified Web & macOS Computer Use (`/computer-use`)

Drive any application — with or without an API — by combining the right execution layer:

1. **Authenticated & Interactive Web Apps** -> Delegate immediately to the `browser` subagent (or `browse` CLI / `chrome-devtools` skill when explicit CDP/Lighthouse inspection is needed).
2. **Native macOS Apps & System State** -> Call `macos-bridge_os` MCP tools:
   - `macos_system_status` for live frontmost app/window, monitors, CoreAudio/Bluetooth, battery, and disk state.
   - `macos_window_manage` for zero-hijack window listing, snapping (`left`, `right`, `max`, `center`, quadrants), and multi-display moving (`External`, `Built-in`, `primary`, `secondary`, `1`, `2`).
   - `macos_audio_guard` to protect stereo Bluetooth A2DP by pinning a built-in/non-Bluetooth microphone or switching outputs.
   - `macos_spotlight_search` for instant Spotlight file discovery and `content_search=true` full-text search.
   - `macos_reminders` & `macos_notes` for personal productivity sync.
   - `macos_shortcuts_list` (plus `shortcuts run "<Name>"` via `run_command` after confirming with the user) for Apple ecosystem automations.
   - `macos_capture_screen` (`primary`, `monitor`, `all`, `window`, optional `max_width`) + `read_file` on the captured `.png` when visually inspecting native desktop UI state.
   - `macos_notify` (`mode="hud"`, `"toast"`, or `"both"`, plus optional `speak=true`) to alert the user when long-running autonomous runs finish.
3. **Zero-Hijack Native UI Rule**:
   - Never hijack the user's physical mouse, scroll wheel, or foreground focus (`cliclick`, `hs.mouse`, `peekaboo --foreground`, or multi-step foreground click loops). Prefer APIs/CLIs/configs/AppleEvents/CDP first, then true background Accessibility (`peekaboo action` / `set-value` / `menu` / `click --input-strategy actionOnly`, background `scroll`/`type`). If an app strictly requires foreground HID input (e.g., hotkey recorders), stop and hand off that quick step instead of grabbing the cursor.
4. **Human Judgment Gates**:
   - Always pause for explicit confirmation before sending external messages/emails, submitting payments, or deleting user data.
