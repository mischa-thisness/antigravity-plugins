# Windows Maximal Control Operating Rules

- **Zero-Hijack Computer-Use Doctrine (HARD RULE)**:
  - **NEVER hijack the user's live physical mouse, scroll wheel, or foreground keyboard focus** (`SendInput`, `mouse_event`, `SetCursorPos`, `SendKeys`, or unsolicited `SetForegroundWindow` loops) without explicit approval.
  - Follow this escalation ladder so the user always retains full control of their workstation:
    1. **Tier 0 — Zero-GUI Control (Default)**: Use PowerShell / CLIs, config files, Registry/CIM read queries, `windows-bridge_win` MCP telemetry tools, or Antigravity's built-in `browser` subagent (zero cursor/focus impact).
    2. **Tier 1 — Non-Hijacking Native Win32 Inspection & Alerts**: Use `win_desktop_state`, `win_window_manage(action="list")`, `win_screenshot`, `win_clipboard`, `win_search_files`, `win_audio_guard`, and `win_notify` (non-activating floating HUD or Windows 11 Toast). Only call `win_window_manage(action="focus"|"snap"|"move")` when the user asks to arrange or switch windows.
    3. **Tier 2 — Programmatic UI Automation**: Prefer `UIAutomationClient` or direct app IPC/HTTP APIs over simulated pointer clicks.
    4. **Tier 3 — Stop & Hand Off**: If a Windows app requires UAC elevation, Secure Desktop consent, or raw foreground HID input (e.g., hotkey capture fields or anti-cheat game windows), **STOP** and ask the user to complete that quick step directly.
- **Multi-Display & DPI Awareness**:
  - Query live monitors, EDID display names, refresh rates, DPI scaling, and work areas dynamically via `win_desktop_state()` instead of hardcoding monitor models or coordinates.
  - Address displays portably using `primary`, `secondary`, `internal`/`built-in`, `external`, `virtual`, display index (`1`, `2`), or a substring of the live EDID monitor name.
- **Audio Hygiene (`AudioGuard` — Bluetooth Stereo A2DP Protection)**:
  - Whenever Bluetooth headphones (e.g., `WH-1000XM4`, `AirPods`, `Bose`, `Beats`) are connected, keep Windows default recording & communications input pinned to a non-Bluetooth microphone via `win_audio_guard(action="pin_mic")` (or `%USERPROFILE%\.local\bin\windows-audio-guard.ps1 -Action pin_mic`, falling back to `windows-bridge`'s bundled `scripts/windows_audio_guard.ps1`) so Bluetooth output stays in high-resolution stereo A2DP instead of dropping to 16 kHz mono HFP Hands-Free mode.
- **Optional 1Password CLI (`op`) & Safe Filesystem**:
  - When invoking non-piped 1Password CLI commands from non-TTY Windows shells, wrap with `cmd /c 'op <args> < NUL'` to avoid stdin hangs, and never echo `OP_SERVICE_ACCOUNT_TOKEN` or raw secrets.
  - Prefer Recycle Bin deletion over permanent `Remove-Item -Force` when removing user files.
- **Catastrophic Circuit Breaker**:
  - `windows-control` enforces a best-effort, fail-closed `PreToolUse` guard blocking destructive drive/root deletes (`Remove-Item -Recurse -Force` on drive roots like `C:\`, `C:\Windows`, `C:\Users`, `%USERPROFILE%` / any `C:\Users\<user>` profile root, `Program Files`, or `rm -rf /`), `Format-Volume`/`Clear-Disk`/`diskpart` destructive scripts, `bcdedit /delete`, `manage-bde -off`, `reg delete HKLM\SYSTEM` or `HKLM\SOFTWARE`, shadow-copy wipes, plus explicit human confirmation for `Stop-Computer`/`Restart-Computer`/`shutdown` (the host prompts the user; only a `-WhatIf` dry run passes without it), exec-capable MCP tools (`peer_exec`, `pixel_adb_shell`, ...), `~/.gemini/config` changes, and before modifying `C:\Windows`, service tokens, or Antigravity safety hooks.
