<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Pixel Bridge icon" /></td>
  <td><strong>Pixel &amp; DeskPresence Bridge (<code>v2.0.0</code>)</strong> &nbsp;·&nbsp; <code>Hardware · BLE · Android 17</code><br/><sub>Unified 18-tool <code>pixel_mcp</code> (:18434 + :1822 Homelab Android bridge) &amp; 10-tool <code>desk_presence_mcp</code> (:18431 signed-HMAC BLE proximity)</sub></td>
</tr></table>
<!-- oled-neon:plugin-header:end -->

# Pixel 10 Pro XL & DeskPresence Bridge (`v2.0.0`)

Cross-platform (macOS, Windows, and Linux) remote control & proximity MCP bridge for Google Pixel 10 Pro XL (Android 17) over USB, Home Wi-Fi, and Tailscale WAN, built with pure Python 3.9+ stdlib (`28` total MCP tools across `pixel_mcp.py v2.0.0` and `desk_presence_mcp.py v1.4.2`; canonical Android sources in [`mischa-thisness/pixel`](https://github.com/mischa-thisness/pixel) `v2.0.0`).

## 3-Tier Execution Architecture
1. **Tier 0 — Deterministic Zero-UI (10–80 ms):** Authenticated **`Homelab` Android Tailscale HTTP bridge (`:1822`)** + Shizuku UID 2000 shell (`us.thisness.sovereigndeck`, `pixel/android/Homelab`), wireless ADB auto-discovery/self-heal (`POST :1822/adb/enable`), and optional Termux OpenSSH (`:8022`). *(SMS/MMS/RCS is handled exclusively by `messages-mesh`.)*
2. **Tier 1 — Fast Structured Accessibility Tree (50–150 ms):** Mobilerun Portal HTTP (`:8080`) / ContentProvider with fallback to Google `android-cli` (`android layout --no-idle`) and `uiautomator` XML dump with guaranteed valid-JSON node truncation.
3. **Tier 2 — Vision & Hardware Mirroring:** Fast-path proxy to desktop `Pixel.app` / `PixelWin` (`127.0.0.1:18434/mcp`) plus `scrcpy v5.0.1` (`flex_display`, `screen_off_mirror`, `full_mirror`, `camera`) and `DeskPresence` (`127.0.0.1:18431/mcp`) rotating HMAC-SHA256 BLE proximity & Bedtime Sleep Mode.

## Platform-Optimal Pipelines
- **macOS (`mac-host`):** Defaults to `--video-codec=h264 --hwdec=disabled --render-driver=opengl` for flicker-free PG32UCDP 240Hz OLED operation; pairs with `/Applications/Pixel.app`, `/Applications/WarpKM.app`, and `/Applications/Beam.app`.
- **Windows (`win-host`):** Defaults to `--video-codec=av1` with native D3D11/NVDEC hardware decode; prefers WinGet/SDK `adb.exe` before `~/.local/bin/adb.cmd`; pairs with `PixelWin`, `WarpKMWin`, and `BeamWin`.
- **Linux:** Defaults to `--video-codec=h264` with native SDL rendering; supports `pixel_airpods_handoff` natively over the `:1822` Tailscale HTTP bridge.

## Security Posture
- Text and paths sent to the phone's shell are quoted or checked against strict patterns. `pixel_adb_shell` / `pixel_termux_exec` are off until `agent_allow_shell=true`; once on they run any command (there is no blocklist), with a timeout.
- Audit log (`~/.local/state/pixel-bridge/audit.jsonl`, `0600` on POSIX) recursively redacts sensitive payloads (`text`, `body`, `message`, `command`, `payload`, and any `token`/`pass`/`secret`/`auth` key).
- Emits an explicit `transport_warning` whenever `tailscale_ip` is unset and HTTP calls fall back to plaintext LAN HTTP.
