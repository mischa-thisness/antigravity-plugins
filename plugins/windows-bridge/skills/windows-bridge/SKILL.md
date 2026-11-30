---
name: windows-bridge
description: >-
  Native Windows 11 OS MCP tools (windows-bridge_win): win_desktop_state,
  win_window_manage, win_notify (Toast + Agent HUD), win_clipboard, win_search_files (Everything/fd/rg/Python),
  win_screenshot (monitor & background PrintWindow), win_audio_guard (Bluetooth A2DP protection), and
  win_scripts_list. Use whenever inspecting Windows desktop state, managing windows across
  monitors, alerting the user, reading/setting clipboard, searching local files,
  taking screenshots, or protecting Bluetooth audio quality.
---

# Windows Native Bridge (`/windows-bridge`)

Use the `windows-bridge_win` MCP server tools for fast, deterministic, zero-hijack Windows 11 control:

1. **Desktop & Hardware Telemetry (`win_desktop_state`)**:
   - Returns frontmost process/window rect, all monitors with live EDID names, refresh rates, DPI scaling, default playback/capture CoreAudio endpoints + volume/mute, battery status, RAM/CPU, timezone, and all fixed drives.
2. **Multi-Monitor Window Management (`win_window_manage`)**:
   - `action="list"`: Inspect all visible top-level windows (`hwnd`, `process`, `title`, `rect`, `monitor_name`, `is_foreground`).
   - `action="snap"`: Snap focused or matched window (`slot`: `left`, `right`, `top`, `bottom`, `max`, `center`, `top_left`, `top_right`, `bottom_left`, `bottom_right`) with DWM invisible-border compensation.
   - `action="move"`: Move window cleanly to `display="primary"`, `"secondary"`, `"internal"`/`"built-in"`, `"external"`, `"virtual"`, display index (`"1"`, `"2"`), or any EDID monitor name substring.
   - `action="focus"` / `"minimize"` / `"maximize"` / `"restore"`: Only use when the user explicitly asks to focus or rearrange a window.
3. **Agent HUD & Windows 11 Toasts (`win_notify`)**:
   - `mode="hud"` (default): Non-activating, click-through dark floating pill banner at top-center of primary display (zero focus theft — Windows counterpart to Hammerspoon `agentHUD()`).
   - `mode="toast"` or `"both"`: Native Windows 11 Notification Center Toast.
   - Set `speak=true` for an asynchronous SAPI spoken summary.
4. **Clipboard (`win_clipboard`)**:
   - `action="get"` (or `"read"`) and `action="set"` (or `"write"`) via direct Win32 `CF_UNICODETEXT`.
5. **Instant Local Search (`win_search_files`)**:
   - Uses Everything CLI (`es.exe`) when present and running, automatically falling back to `fd.exe`, `rg.exe` (`content_search=true` for full-text search), or pure Python traversal.
6. **Screenshots (`win_screenshot`)**:
   - Captures `target="primary"`, `"monitor"` (with `display="secondary"`, `"external"`, `"internal"`, `"2"`, or an EDID monitor name substring), `"all"` (full multi-monitor virtual desktop), or `"window"` (true background Win32 `PrintWindow` capture with bbox fallback). Inspect resulting PNG via `read_file`.
7. **Bluetooth A2DP AudioGuard (`win_audio_guard`)**:
   - `action="status"`: Reports CoreAudio playback/capture defaults across Console/Multimedia/Communications, Bluetooth headphones detected, and HFP degradation risk.
   - `action="pin_mic"`: Pins default capture mic across all 3 CoreAudio roles to a non-Bluetooth microphone (auto-detecting built-in/Realtek input or custom `mic_match`) so Bluetooth headphones (`WH-1000XM4`, `AirPods`, `Bose`, `Beats`) stay in stereo A2DP.
   - `action="disable_hfp"`: Pins a non-Bluetooth mic and suppresses Hands-Free AG endpoints where permitted.
   - Uses `~/.local/bin/windows-audio-guard.ps1` if present, automatically falling back to bundled `scripts/windows_audio_guard.ps1`.
8. **Automation Script Discovery (`win_scripts_list`)**:
   - Lists Raycast Script Commands (`~/.config/raycast/scripts`), `~/.local/bin` scripts, and user Windows Scheduled Tasks.
