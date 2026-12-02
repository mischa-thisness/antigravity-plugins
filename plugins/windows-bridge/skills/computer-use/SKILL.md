---
name: computer-use
description: >-
  Unified web + Windows 11 computer-use playbook combining Antigravity's built-in browser subagent,
  Chrome DevTools, and Windows native bridge tools (Desktop State, Multi-Monitor Window Management,
  AudioGuard, Everything/fd/rg Search, HUD & Toast Notifications, Clipboard, PrintWindow/Monitor
  Screenshots, Automation Scripts). Use when automating cross-app desktop and browser workflows on Windows.
---

# Unified Web & Windows Computer Use (`/computer-use`)

Drive any application — with or without an API — by combining the right execution layer:

1. **Authenticated & Interactive Web Apps** -> Delegate immediately to the `browser` subagent (or `chrome-devtools` skill when explicit CDP/Lighthouse inspection is needed).
2. **Native Windows Apps & System State** -> Call `windows-bridge_win` MCP tools:
   - `win_desktop_state` for live frontmost process/window, monitors (EDID/Hz/DPI), CoreAudio/Bluetooth, battery, memory, and fixed drives.
   - `win_window_manage` for zero-hijack window listing, snapping (`left`, `right`, `max`, `center`, quadrants), and moving across `PG32UCDP`, `Legion`, and `android-phone`.
   - `win_audio_guard` to protect stereo Bluetooth A2DP by pinning a Realtek mic or switching outputs.
   - `win_search_files` for instant Everything (`es.exe`) / `fd` / `rg` (`content_search=true`) file and content search.
   - `win_scripts_list` for discovering Raycast Script Commands, `~/.local/bin` helpers, and Windows Scheduled Tasks.
   - `win_screenshot` (`primary`, `monitor`, `all`, `window` via background `PrintWindow`, optional `max_width`) + `read_file` on the captured `.png` when visually inspecting native UI state.
   - `win_notify` (`mode="hud"`, `"toast"`, or `"both"`, plus optional `speak=true`) to alert the user when long-running autonomous runs finish.
3. **Full Autonomous Desktop Computer Use**:
   - Prefer PowerShell/CLIs/configs/APIs/MCP first when available. Whenever a desktop app, OS permission, or GUI setting cannot be completed via CLI/API/MCP, proactively operate the app directly using `win_window_manage`, `UIAutomationClient`, keyboard shortcuts, and `SendInput` mouse/keyboard actions (verifying state with `win_screenshot` + `read_file`), then restore the previous foreground window cleanly. Only pause for true hard gates (UAC Secure Desktop, hardware biometrics/YubiKey, payments, irreversible deletes, or unapproved external sends).
4. **Human Judgment Gates**:
   - Always pause for explicit confirmation before sending external messages/emails, submitting payments, or deleting user data.
