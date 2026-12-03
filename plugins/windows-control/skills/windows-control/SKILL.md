---
name: windows-control
description: >-
  Full-spectrum native Windows 11 control runbook: Win32 desktop telemetry &
  multi-monitor window snapping, CoreAudio & Bluetooth A2DP AudioGuard
  (windows-audio-guard.ps1), native Toast & floating Agent HUD banners, UTF-8 clipboard,
  Everything/fd/rg instant search, headless screenshots, optional 1Password CLI hygiene,
  and catastrophic safety guardrails.
---

# Windows Maximal Control Runbook

## 1. Zero-Hijack Escalation Ladder
> **HARD RULE**: Never hijack the user's physical mouse, scroll wheel, or foreground keyboard focus (`SendInput`, `SetCursorPos`, `SendKeys`, or unsolicited `SetForegroundWindow` loops) without explicit approval.

- **Tier 0 — Zero-GUI Control (Default)**:
  - PowerShell 7 (`pwsh`) / Windows PowerShell, `windows-bridge_win` MCP tools, and Antigravity's built-in `browser` subagent.
- **Tier 1 — Native Win32 Desktop Bridge (`windows-bridge_win` MCP)**:
  - Snapshot active app, focused window, all displays (with EDID names & Hz), and CoreAudio defaults/volume:
    - `win_desktop_state()`
  - List visible top-level windows without stealing focus:
    - `win_window_manage(action="list")`
  - Snap or move windows (when requested by the user):
    - `win_window_manage(action="snap", slot="left", display="primary")`
    - `win_window_manage(action="move", title="Windows Terminal", display="secondary")`
    - `win_window_manage(action="focus", process="Code")`
  - Non-activating floating Agent HUD banner or native Windows 11 Toast:
    - `win_notify(title="Antigravity", message="Build finished", mode="hud", duration_seconds=3.0)`
    - `win_notify(title="Antigravity", message="Deployment ready", mode="toast")`
  - UTF-8 clipboard read/write:
    - `win_clipboard(action="get")` / `win_clipboard(action="set", text="...")`
  - DPI-aware monitor or window screenshots (zero focus theft):
    - `win_screenshot(target="primary")` / `win_screenshot(target="monitor", display="secondary")` / `win_screenshot(target="all")`
- **Tier 2 — Instant File & Content Search**:
  - `win_search_files(query="...", path="%USERPROFILE%\\Projects")` — uses Everything (`es.exe`) when available, otherwise falls back automatically to `fd.exe` (installed via WinGet) and `rg.exe` for content search.

## 2. Audio Hygiene & Bluetooth A2DP Guard (`AudioGuard`)
Windows frequently switches Bluetooth headphones (`WH-1000XM4`, `AirPods`, `Bose`, `Beats`) into 16 kHz mono Hands-Free (HFP/HSP) mode when apps open a microphone. Protect stereo A2DP:
- **Via MCP**:
  - Inspect audio state & HFP degradation risk: `win_audio_guard(action="status")`
  - Pin a non-Bluetooth microphone across Console, Multimedia & Communications roles: `win_audio_guard(action="pin_mic")`
  - Suppress Bluetooth HFP degradation (pins a non-Bluetooth mic + disables Hands-Free AG endpoints where permitted): `win_audio_guard(action="disable_hfp")`
- **Via Standalone PowerShell Helper** (`%USERPROFILE%\.local\bin\windows-audio-guard.ps1` or `windows-bridge`'s bundled `scripts\windows_audio_guard.ps1`):
  - `powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.local\bin\windows-audio-guard.ps1" -Action status`
  - `powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.local\bin\windows-audio-guard.ps1" -Action pin_mic`
  - `powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.local\bin\windows-audio-guard.ps1" -Action disable_hfp`

## 3. Displays & Optional 1Password CLI (`op`)
- **Multi-Display Resolution**:
  - Query live monitors, EDID names, DPI scaling, and refresh rates via `win_desktop_state()`.
  - Target monitors portably using `primary`, `secondary`, `internal`/`built-in`, `external`, `virtual`, display index (`1`, `2`), or a substring of the EDID monitor name.
- **Optional 1Password CLI (`op`)** (wrap non-piped commands with `< NUL` on Windows non-TTY shells):
  - `cmd /c 'op item list --format json < NUL'`
  - `cmd /c 'op read "op://<Vault>/<Item>/<field>" < NUL'`

## 4. Safety Circuit Breaker Overrides
The `windows-catastrophic-circuit-breaker` `PreToolUse` hook automatically blocks:
- Recursive deletion (`Remove-Item -Recurse -Force`, `rd /s /q`, `rm -rf`) targeting drive roots (e.g. `C:\`, `D:\`), `C:\Windows`, `C:\Users`, `%USERPROFILE%` / any `C:\Users\<user>` profile root, `Program Files`, or `~`/`/`.
- `Format-Volume`, `Clear-Disk`, `Initialize-Disk`, `Remove-Partition`, `format X:`, destructive `diskpart` commands or `diskpart /s` scripts.
- `bcdedit /delete`, `manage-bde -off`, `Disable-BitLocker`, `vssadmin delete shadows`, `reg delete HKLM\SYSTEM` or `HKLM\SOFTWARE`.
- `Stop-Computer`, `Restart-Computer`, and `shutdown /s|/r` unless the user explicitly asked for it; the circuit breaker then asks the user to confirm (a dry-run `-WhatIf` passes without asking).
