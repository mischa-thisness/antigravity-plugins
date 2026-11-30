---
name: pixel-control
description: Sovereign full remote control of an Android / Google Pixel device over USB, Home Wi-Fi, and Tailscale WAN from macOS, Windows, and Linux using the 3-tier execution ladder (Tasker HTTP :1821 / Termux SSH :8022 / ADB -> Mobilerun Portal HTTP :8080 (WS :8081) / android-cli / mobile-mcp -> Set-of-Mark vision & scrcpy H.264 flicker-free on macOS or AV1 D3D11/NVDEC on Windows).
---

# Android / Pixel Sovereign Control Playbook

## 3-Tier Execution Ladder (Always Escalate Lowest-Latency First)

1. **Tier 0 — Deterministic Zero-UI (10–80 ms, survives ADB disconnect):**
   - Notifications: `pixel_notifications`
   - SMS read/send: `pixel_sms_list`, `pixel_sms_send` (uses Tasker `:1821` or Termux:API over SSH `:8022` — never raw `adb content://sms`)
   - Clipboard: `pixel_clipboard`
   - App deep links & radios: `pixel_launch` (`am start`, shell-escaped; supports `display_id` for both URIs and packages), `pixel_system_toggle` (`wifi`, `bluetooth`, `media_*`, `dnd`, `brightness`, `hotspot`)
   - Files & POSIX shell: `pixel_file_transfer`, `pixel_termux_exec`, `pixel_adb_shell`
2. **Tier 1 — Fast Structured Accessibility Tree (50–150 ms):**
   - Call `pixel_ui_tree` (automatically prefers **Mobilerun Portal** HTTP `:8080` / ContentProvider over Tailscale/ADB, falling back to Google's **`android layout --no-idle`**).
   - **Zero-Collision Rule:** Never run `mobile_mcp`, `android layout`, `uiautomator2`, and Maestro concurrently (Android allows one `UiAutomation` client at a time; Mobilerun Portal uses an `AccessibilityService` and coexists cleanly).
   - Pass `expected_package` to `pixel_input` when doing sensitive coordinate taps to defeat TOCTOU popup rebinding.
3. **Tier 2 — Built-In Set-of-Mark Vision & Platform-Optimal Mirroring:**
   - For WebViews, Flutter canvases, or unlabeled icons: `pixel_screen_capture(annotate=true)` -> inspect PNG visually -> `pixel_screen_capture(resolve_string="tap #N")` -> `pixel_input`. When `annotate=false` and `android-cli` is unavailable, automatically falls back to `adb exec-out screencap -p`.
   - For interactive human mirroring: `pixel_scrcpy_launch(mode="flex_display")` (automatically selects **`codec="h264"` + `--hwdec=disabled --render-driver=opengl` on macOS** to avoid AppleAVD/Metal flicker on high-refresh DSC displays, **`codec="av1"` with native D3D11/NVDEC on Windows**, and **`codec="h264"` with native SDL rendering on Linux**). Also supports `full_mirror`, `wan_5g`, `camera`, and `audio_beam`.

## Public-Wi-Fi Safety & Audio Hygiene
- Keep `adb tcpip 5555` OFF on untrusted public Wi-Fi (`pixel_device_control(action="lockdown_usb")`); rely on Tailscale-bound Termux `sshd` (`:8022`), Tasker HTTP (`:1821`), and Mobilerun Portal HTTP (`:8080`, WS `:8081`).
- On macOS, keep microphone input pinned to a non-Bluetooth mic (`studio_mic_name` in `config.json`) during Bluetooth audio handoff (`pixel_airpods_handoff(direction="to_mac")` handles this on macOS — from Windows/Linux delegate `to_mac` to your macOS peer via `peer_ask` using `PIXEL_MAC_PEER`; `direction="to_pixel"` runs directly from Windows, Linux, and macOS via Tasker).
