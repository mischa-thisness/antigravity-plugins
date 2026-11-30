<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Windows Bridge icon" /></td>
  <td><strong>Windows Bridge</strong> &nbsp;·&nbsp; <code>Native OS</code><br/><sub>Native Win32 desktop state, multi-monitor snap, AudioGuard & HUD</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# Windows Native Bridge & Messaging Gateway (`windows-bridge`)

Native Windows 11 OS MCP bridge for Antigravity (mirroring `macos-bridge` capabilities) built with pure Python 3.9+ stdlib + Win32 `ctypes` + CoreAudio COM (zero third-party `pip` dependencies).

## MCP Tools (`windows-bridge_win`)
- **`win_desktop_state`**: Frontmost process/app, active window geometry, all monitors (`QueryDisplayConfig` EDID names, resolution, refresh rate, DPI scale, bounds & work area), default CoreAudio playback/capture endpoints + volume/mute, battery, RAM/CPU, timezone, and all fixed logical drives.
- **`win_window_manage`**: List top-level visible windows (`EnumWindows`), focus/activate, snap (`left`, `right`, `top`, `bottom`, `max`, `center`, quadrants) with DWM border compensation, or move across monitors (`primary`, `secondary`, `internal`/`built-in`, `external`, `virtual`, display index, or EDID monitor name substring).
- **`win_notify`**: Native Windows 11 Toast notifications and/or non-activating click-through floating Agent Status HUD banner (mirroring Hammerspoon `agentHUD()`), plus optional SAPI voice alert.
- **`win_clipboard`**: Direct Win32 UTF-8 clipboard read/write (`OpenClipboard`/`CF_UNICODETEXT`) with lock retry.
- **`win_search_files`**: Instant file search via Everything (`es.exe` when available), with automatic fallback to `fd.exe`, `rg.exe`, or pure Python traversal (for both filename and `content_search=true`).
- **`win_screenshot`**: Per-Monitor DPI-aware PNG screenshot capture for primary display, specific named monitor, full virtual desktop, or true background window capture (`Win32 PrintWindow` with `PIL`/`System.Drawing` fallback).
- **`win_audio_guard`**: Inspect Bluetooth headphones (`WH-1000XM4`, `AirPods`, `Bose`, `Beats`) & CoreAudio recording/playback defaults, pin a non-Bluetooth microphone across all 3 CoreAudio roles, and prevent 16 kHz mono HFP degradation (uses `~/.local/bin/windows-audio-guard.ps1` with bundled fallback `scripts/windows_audio_guard.ps1`).
- **`win_scripts_list`**: Discover Raycast Script Commands (`~/.config/raycast/scripts`), `~/.local/bin` helper scripts, and user Windows Scheduled Tasks (counterpart to `macos_shortcuts_list`).

## Skills & Sidecar
- `/windows-bridge` — Native Windows 11 MCP tool reference
- `/computer-use` — Unified web + native Windows computer-use playbook
- `/heartbeat` — On-demand or recurring proactive executive delta monitoring
- `/messaging-gateway` — Antigravity Remote Control, Remote Agents, and hardened `telegram_gateway.py` sidecar
