# Windows Rules (`win-host`)
- **Control Ladder**: (0) CLI/API/MCP/Registry/CIM/`agent_chrome` (`browser` fallback) → (1) `windows-bridge_win` (`win_*`) → (2) UIA + `SendInput` (verify & restore focus) → (3) Hard Gates.
- **Hardware & Displays**: Legion Pro 7 16IAX10H (Ultra 9 275HX, 64GB, RTX 5090 24GB, Win 11 25H2, `V:` 150GB ReFS). `DISPLAY1` `PG32UCDP` (`3840x2160@240`), `DISPLAY2` Legion (`2560x1600@240`, left), `DISPLAY9` `android-phone` (`2243x1080@120`).
- **AudioGuard & FS**: Pin Realtek mic (`win_audio_guard(action="pin_mic")`) on BT connect for stereo A2DP. Prefer Recycle Bin over `Remove-Item -Force`.
- **Voice PTT**: Resolve "this page/window" via `win_desktop_state()`, flash `win_notify(mode="hud", duration_seconds=3.0, speak=True)` without stealing focus.
- **Circuit Breaker (`PreToolUse`)**: Blocks root/home recursive deletes, disk wipe, `bcdedit /delete`, `manage-bde -off`, `HKLM\SYSTEM|SOFTWARE` deletes, shadow wipes, and unconfirmed power ops (`-WhatIf` / `# ALLOW_POWER_ACTION`).
