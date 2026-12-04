---
name: pixel-control
description: Sovereign full remote control of your Google Pixel 10 Pro XL (Android 17, serial <device-serial>) over USB, Home Wi-Fi, and Tailscale WAN from mac-host (macOS), win-host (Windows), and Linux using the 3-tier execution ladder (DeskBeacon Tailscale HTTP :1822 / Termux SSH :8022 / auto-healing Wireless ADB -> Mobilerun Portal HTTP :8080 / android-cli / mobile-mcp -> Set-of-Mark vision & scrcpy v5.0.1 H.264 flicker-free on macOS or AV1 D3D11/NVDEC on Windows). For 3-node BLE proximity lock/unlock and Bedtime Sleep Mode, also see `desk-presence`.
---

# Pixel 10 Pro XL Sovereign Control Playbook

## 3-Tier Execution Ladder (Always Escalate Lowest-Latency First)

1. **Tier 0 — Deterministic Zero-UI (10–80 ms, survives ADB disconnect):**
   - **DeskBeacon v1.4.0 Native Tailscale Bridge (`100.64.0.12:1822`, Bearer auth via `secrets.json`):** Replaces retired Tasker for `/ping`, `/status` (reports `lan_ip`, `wireless_docked`, `adb_wifi_enabled`, `adb_tls_port`), `/clipboard/get` & `/clipboard/set`, `/bt/devices` + `/airpods/connect|disconnect` (native Android 17 A2DP/HFP), `/sleep/set|toggle`, `/system/{media|brightness|dnd}`, and `/adb/status|enable` (`WRITE_SECURE_SETTINGS` + local `NsdManager` `_adb-tls-connect._tcp.` discovery).
   - **Auto-Healing Wireless ADB & Desk Wi-Fi:** `PixelWin`, `Pixel.app`, and `pixel_mcp.py` automatically recover dropped Android 17 Wireless Debugging via `POST :1822/adb/enable` and bounce sticky off-desk Wi-Fi via Termux SSH when wirelessly docked at the desk.
   - Notifications (unredacted): `pixel_notifications`
   - SMS read/send: `pixel_sms_list`, `pixel_sms_send` (Termux:API over SSH `:8022` — never raw `adb content://sms`)
   - Clipboard: `pixel_clipboard`
   - App deep links & radios: `pixel_launch`, `pixel_system_toggle`
   - Files & POSIX shell: `pixel_file_transfer`, `pixel_termux_exec`, `pixel_adb_shell`
2. **Tier 1 — Fast Structured Accessibility Tree (50–150 ms):**
   - Call `pixel_ui_tree` (prefers **Mobilerun Portal** HTTP `:8080` / ContentProvider, falling back to **`android layout --no-idle`**).
   - **Zero-Collision Rule:** Never run `mobile_mcp`, `android layout`, `uiautomator2`, and Maestro concurrently (Android allows one `UiAutomation` client at a time; Mobilerun Portal uses an `AccessibilityService` and coexists cleanly).
   - Pass `expected_package` to `pixel_input` when doing sensitive coordinate taps to defeat TOCTOU popup rebinding.
3. **Tier 2 — Built-In Set-of-Mark Vision & Platform-Optimal Mirroring:**
   - Vision: `pixel_screen_capture(annotate=true)` -> inspect PNG -> `pixel_screen_capture(resolve_string="tap #N")` -> `pixel_input` (`adb exec-out screencap -p` fallback when `annotate=false`).
   - Mirroring on `PG32UCDP` OLED: `pixel_scrcpy_launch(mode="flex_display")` (uses **`codec="h264"` + `--hwdec=disabled --render-driver=opengl` on macOS** to prevent `AppleAVD`/Metal green flicker on 240Hz OLED, and **`codec="av1"` D3D11/NVDEC on Windows `win-host`**).
   - Desk Proximity & Bedtime Sleep Mode: use `pixel-bridge_desk_presence` (`presence_status`, `presence_sleep_mode`, `presence_pause`, `presence_thresholds`) — see the `desk-presence` skill in this plugin.

## Public-Wi-Fi Safety & Audio Hygiene
- Keep `adb tcpip 5555` OFF on untrusted public Wi-Fi (`pixel_device_control(action="lockdown_usb")`); rely on mutual-TLS Wireless Debugging (`_adb-tls-connect._tcp`), Tailscale-bound DeskBeacon (`:1822`), and Termux `sshd` (`:8022`).
- Keep macOS audio input pinned to `MacBook Pro Microphone` (and Windows AudioGuard pinned to Realtek mic) whenever `WH-1000XM4` or `AirPods Pro` are active (`pixel_airpods_handoff` handles this automatically).
