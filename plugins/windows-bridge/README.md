<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Windows Bridge icon" /></td>
  <td><strong>Windows Bridge</strong> &nbsp;·&nbsp; <code>Native OS</code><br/><sub>Native Win32 desktop state, multi-monitor snap, AudioGuard & HUD</sub></td>
</tr></table>
<!-- oled-neon:plugin-header:end -->

# Windows Native Bridge & Messaging Gateway (`windows-bridge`)

Native Windows 11 Win32/CoreAudio OS MCP bridge for Antigravity on `win-host` (mirroring `mac-host`'s `macos-bridge` capabilities) built with pure Python 3.13 stdlib + Win32 `ctypes` + CoreAudio COM (zero third-party `pip` dependencies).

## MCP Tools (`windows-bridge_win`)
- **`win_desktop_state`**: Frontmost process/app, active window geometry, all monitors (`QueryDisplayConfig` EDID names, resolution, refresh rate, DPI scale, bounds & work area), default CoreAudio playback/capture endpoints + volume/mute, battery, RAM/CPU, timezone, and all fixed logical drives.
- **`win_window_manage`**: List top-level visible windows (`EnumWindows`), focus/activate, snap (`left`, `right`, `top`, `bottom`, `max`, `center`, quadrants) with DWM border compensation, or move across monitors (`PG32UCDP`/`Swift`, `Legion`, `android-phone`, `primary`).
- **`win_notify`**: Native Windows 11 Toast notifications and/or non-activating click-through floating Agent Status HUD banner (mirroring Hammerspoon `agentHUD()`), plus optional SAPI voice alert.
- **`win_clipboard`**: Direct Win32 UTF-8 clipboard read/write (`OpenClipboard`/`CF_UNICODETEXT`) with lock retry.
- **`win_search_files`**: Instant file search via Everything (`es.exe` when available), with automatic fallback to `fd.exe`, `rg.exe`, or pure Python traversal (for both filename and `content_search=true`).
- **`win_screenshot`**: Per-Monitor DPI-aware PNG screenshot capture for primary display, specific named monitor, full virtual desktop, or true background window capture (`Win32 PrintWindow` with `PIL`/`System.Drawing` fallback).
- **`win_audio_guard`**: Inspect Bluetooth headphones (`WH-1000XM4`, `AirPods`) & CoreAudio recording/playback defaults, pin a non-Bluetooth Realtek mic across all 3 CoreAudio roles, and prevent 16 kHz mono HFP degradation (uses `~/.local/bin/windows-audio-guard.ps1` with bundled fallback `scripts/windows_audio_guard.ps1`).
- **`win_scripts_list`**: Discover Raycast Script Commands (`~/.config/raycast/scripts`), `~/.local/bin` helper scripts, and user Windows Scheduled Tasks (counterpart to `macos_shortcuts_list`).

## Consolidated Skills & Sidecar (5 Skills)
- [`/windows-bridge`](skills/windows-bridge/SKILL.md) — Native Windows 11 MCP tool reference (`windows-bridge_win`)
- [`/windows-control`](skills/windows-control/SKILL.md) — Full-spectrum zero-hijack native Windows 11 control runbook (Win32 telemetry, multi-monitor snapping, CoreAudio `AudioGuard`, Toast/HUD banners, Everything/fd/rg search & catastrophic guardrails)
- [`/computer-use`](skills/computer-use/SKILL.md) — Unified web + native Windows computer-use playbook
- [`/heartbeat`](skills/heartbeat/SKILL.md) — On-demand or recurring proactive executive delta monitoring (Standing Intents, Council revisit gates & host health)
- [`/messaging-gateway`](skills/messaging-gateway/SKILL.md) — Antigravity Remote Control, Remote Agents, and hardened `telegram_gateway.py` sidecar

## Deterministic `PreToolUse` Circuit Breaker (`hooks.json` + `scripts/circuit_breaker.py`)
- Ships the `windows-catastrophic-circuit-breaker` `PreToolUse` hook covering shell commands, file reads/writes/edits, and MCP calls.
- Deterministically blocks root/home recursive deletes, disk format/wipe commands, `bcdedit /delete`, `manage-bde -off`, `HKLM\SYSTEM|SOFTWARE` deletes, shadow-copy wipes, and unconfirmed reboot/shutdown actions (requiring `-WhatIf` or `# ALLOW_POWER_ACTION`), while confirming edits to `C:\Windows`, credential tokens, or safety hooks.
