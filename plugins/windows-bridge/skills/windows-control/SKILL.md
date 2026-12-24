---
name: windows-control
description: >-
  Full-spectrum native Windows 11 control runbook on win-host: Win32 desktop telemetry &
  multi-monitor window snapping (PG32UCDP / Legion OLED / android-phone), CoreAudio & Bluetooth A2DP
  AudioGuard (windows-audio-guard.ps1), native Toast & floating Agent HUD banners, UTF-8 clipboard,
  Everything/fd/rg instant search, headless screenshots, 1Password op-bot, and catastrophic safety guardrails.
---

# Windows Maximal Control Runbook (`win-host`)

## 1. Full Autonomous Computer-Use Escalation Ladder
> **AUTHORIZED BY THE USER (2026-12-01)**: Use CLI/API/MCP first when available; whenever a desktop app, OS setting, or permission requires GUI interaction, proactively drive the app via Computer Use (`win_window_manage`, `UIAutomationClient` via live interactive desktop / `peer_exec`, keyboard shortcuts, or `SendInput` clicks), verify visually with `win_screenshot` or on disk, and restore your previous window cleanly afterward. Pause only for UAC Secure Desktop, hardware biometrics/YubiKey, payments, or destructive deletes.

- **Tier 0 — Zero-GUI Control (Default)**:
  - PowerShell 7 (`pwsh`) / Windows PowerShell, `windows-bridge_win` MCP tools, `sonos-bridge_sonos`, `pixel-bridge_pixel`, `op-bot`, and Antigravity's built-in `browser` subagent.
- **Tier 1 — Native Win32 Desktop Bridge (`windows-bridge_win` MCP)**:
  - Snapshot active app, focused window, all displays (with EDID names & Hz), and CoreAudio defaults/volume:
    - `win_desktop_state()`
  - List visible top-level windows without stealing focus:
    - `win_window_manage(action="list")`
  - Snap or move windows (when requested by the user):
    - `win_window_manage(action="snap", slot="left", display="PG32UCDP")`
    - `win_window_manage(action="move", title="Windows Terminal", display="Legion")`
    - `win_window_manage(action="focus", process="Code")`
  - Non-activating floating Agent HUD banner or native Windows 11 Toast:
    - `win_notify(title="Antigravity", message="Build finished", mode="hud", duration_seconds=3.0)`
    - `win_notify(title="Antigravity", message="Deployment ready", mode="toast")`
  - UTF-8 clipboard read/write:
    - `win_clipboard(action="get")` / `win_clipboard(action="set", text="...")`
  - DPI-aware monitor or window screenshots (zero focus theft):
    - `win_screenshot(target="primary")` / `win_screenshot(target="monitor", display="Legion")` / `win_screenshot(target="all")`
- **Tier 2 — Instant File & Content Search**:
  - `win_search_files(query="...", path="V:\\Projects")` — uses Everything (`es.exe`) when available, otherwise falls back automatically to `fd.exe` (installed via WinGet) and `rg.exe` for content search.

## 2. Audio Hygiene & Bluetooth A2DP Guard (`AudioGuard`)
Windows frequently switches Bluetooth headphones (`WH-1000XM4`, `AirPods`) into 16 kHz mono Hands-Free (HFP/HSP) mode when apps open a microphone. Protect stereo A2DP:
- **Via MCP**:
  - Inspect audio state & HFP degradation risk: `win_audio_guard(action="status")`
  - Pin built-in/wired Realtek mic across Console, Multimedia & Communications roles: `win_audio_guard(action="pin_mic")`
  - Suppress Bluetooth HFP degradation (pins Realtek mic + disables Hands-Free AG endpoints where permitted): `win_audio_guard(action="disable_hfp")`
- **Via Standalone PowerShell Helper**:
  - `powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\<user>\.local\bin\windows-audio-guard.ps1" -Action status`
  - `powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\<user>\.local\bin\windows-audio-guard.ps1" -Action pin_mic`
  - `powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\<user>\.local\bin\windows-audio-guard.ps1" -Action disable_hfp`

## 3. Displays, GPU & Native Services
- **Displays**:
  - `PG32UCDP` (`\\.\DISPLAY1`, 3840x2160 @ 240Hz primary OLED)
  - `Legion Built-in Display` (`\\.\DISPLAY2`, 2560x1600 @ 240Hz eDP OLED)
  - `android-phone` (`\\.\DISPLAY9`, 2243x1080 @ 120Hz SudoMaker Virtual Display for Apollo/Artemis)
- **Sonos Beam Gen 2**: Use `sonos-bridge_sonos` MCP or headless `BeamWin.exe` flags (`--status`, `--vol`, `--preset`, `--chime`, `--tts`). Never spawn interactive GUI `BeamWin.exe` from an agent shell.
- **1Password (`Bot` Vault)**:
  - `cmd /c 'op item list --vault Bot --format json < NUL'`
  - `cmd /c 'op read "op://Bot/<Item>/<field>" < NUL'`

## 4. Safety Circuit Breaker Overrides
The `windows-catastrophic-circuit-breaker` `PreToolUse` hook automatically blocks:
- Recursive deletion (`Remove-Item -Recurse -Force`, `rd /s /q`, `rm -rf`) targeting drive roots (`C:\`, `V:\`), `C:\Windows`, `C:\Users`, `C:\Users\<user>`, `Program Files`, or `~`/`/`.
- `Format-Volume`, `Clear-Disk`, `Initialize-Disk`, `Remove-Partition`, `format X:`, destructive `diskpart` commands or `diskpart /s` scripts.
- `bcdedit /delete`, `manage-bde -off`, `Disable-BitLocker`, `vssadmin delete shadows`, `reg delete HKLM\SYSTEM` or `HKLM\SOFTWARE`.
- `Stop-Computer`, `Restart-Computer`, and `shutdown /s|/r` unless explicitly approved with `# ALLOW_POWER_ACTION` (or dry-run `-WhatIf`).
