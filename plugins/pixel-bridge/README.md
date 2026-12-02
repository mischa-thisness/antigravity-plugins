<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Pixel Bridge icon" /></td>
  <td><strong>Pixel Bridge</strong> &nbsp;·&nbsp; <code>Hardware</code><br/><sub>Cross-OS ADB, scrcpy, SMS, notifications & Termux Android control</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# Pixel 10 Pro XL Sovereign Bridge

Cross-platform (macOS, Windows, and Linux) remote control MCP bridge for Google Pixel 10 Pro XL (Android 17) over USB, Home Wi-Fi, and Tailscale WAN, built with pure Python 3.9+ stdlib.

## 3-Tier Execution Architecture
1. **Tier 0 — Deterministic Zero-UI (10–80 ms):** Authenticated Tasker HTTP (`:1821`), Termux OpenSSH (`:8022`) + Termux:API, and pinned Platform-Tools `adb` / `adb.exe` with cross-platform `adb mdns services` wireless discovery.
2. **Tier 1 — Fast Structured Accessibility Tree (50–150 ms):** Mobilerun Portal HTTP (`:8080`) / ContentProvider with fallback to Google `android-cli` (`android layout --no-idle`) and guaranteed valid-JSON node truncation.
3. **Tier 2 — Vision & Hardware Mirroring:** `android screen capture --annotate` (with automatic `adb exec-out screencap -p` fallback when `annotate=false` and `android-cli` is absent) plus `scrcpy v5.0.1` (`flex_display`, `full_mirror`, `wan_5g`, `camera`, `audio_beam`).

## Platform-Optimal Pipelines
- **macOS (`mac-host`):** Defaults to `--video-codec=h264 --hwdec=disabled --render-driver=opengl` for flicker-free PG32UCDP 240Hz OLED operation; pairs with `/Applications/Pixel.app`, `/Applications/Beam.app`, and `/Applications/WarpKM.app`.
- **Windows (`win-host`):** Defaults to `--video-codec=av1` with native D3D11/NVDEC hardware decode; prefers real WinGet/SDK `adb.exe` before `~/.local/bin/adb.cmd`; pairs with `PixelWin`, `BeamWin`, and `WarpKMWin`.
- **Linux:** Defaults to `--video-codec=h264` with native SDL rendering (no macOS-only AppleAVD flags); supports `pixel_airpods_handoff(direction="to_pixel")` natively via Tasker.

## Security Posture
- All shell arguments in `pixel_launch` (`uri`, `action`, `package`, resolved launcher `component`) are `shlex.quote()`d.
- Audit log (`~/.local/state/pixel-bridge/audit.jsonl`, `0600` on POSIX) recursively redacts sensitive payloads (`text`, `body`, `message`, `command`, `payload`, and any `token`/`pass`/`secret`/`auth` key).
- Emits an explicit `transport_warning` whenever `tailscale_ip` is unset and HTTP calls fall back to plaintext LAN HTTP.
