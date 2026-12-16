<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Pixel Bridge icon" /></td>
  <td><strong>Pixel Bridge</strong> &nbsp;·&nbsp; <code>Hardware &amp; DeskPresence BLE</code><br/><sub>Cross-OS Android remote control (SovereignDeck HTTP :1822, Wireless ADB self-heal, scrcpy) &amp; signed-HMAC BLE DeskPresence (:18431)</sub></td>
</tr></table>
<!-- oled-neon:plugin-header:end -->

# Pixel 10 Pro XL & DeskPresence Bridge (`pixel-bridge` v1.2.0)

Cross-platform (macOS, Windows 11, and Linux) remote control and signed-HMAC BLE proximity MCP plugin for Google Pixel 10 Pro XL (Android 17) over USB, Home Wi-Fi, and Tailscale WAN — built in pure Python 3.9+ stdlib with two bundled MCP servers (`pixel-bridge_pixel`, 18 tools + `pixel-bridge_desk_presence`, 10 tools = **28 tools**).

## 3-Tier Device Control Ladder (`pixel-bridge_pixel`)

1. **Tier 0 — Deterministic Zero-UI (10–80 ms):** Authenticated **DeskBeacon / SovereignDeck Tailscale HTTP (`:1822`)** (replacing retired Tasker HTTP `:1821`), **Wireless ADB self-heal** (`adb_heal` + cross-platform `adb mdns services` wireless discovery using pinned Platform-Tools `adb` 37.0.1+), and Termux OpenSSH (`:8022`) + Termux:API.
2. **Tier 1 — Fast Structured Accessibility Tree (50–150 ms):** Mobilerun Portal HTTP (`:8080`) / ContentProvider with fallback to Google `android-cli` (`android layout --no-idle`) and guaranteed valid-JSON node truncation.
3. **Tier 2 — Vision & Hardware Mirroring:** `android screen capture --annotate` (with automatic `adb exec-out screencap -p` fallback when `annotate=false` and `android-cli` is absent) plus `scrcpy v5.0.1` (`flex_display`, `full_mirror`, `wan_5g`, `camera`, `audio_beam`).

## DeskPresence Signed-HMAC BLE & Bedtime Sleep Mode (`pixel-bridge_desk_presence`)

- **3-Node Signed-HMAC BLE Proximity (`:18431/mcp` + Standalone Fallback):** Connects to the local `DeskPresence` Streamable HTTP MCP/REST/SSE service (`http://127.0.0.1:18431/mcp`) or operates standalone against `~/.config/desk-presence/config.json` with cryptographic HMAC-SHA256 BLE frame verification (`presence_verify_packet`).
- **Bedtime Sleep Mode (`presence_sleep_mode`):** Mutes audio outputs, powers off displays, keeps BLE awake, and prevents accidental wake events across macOS, Windows, and Pixel.
- **10 Proximity & Safety Tools:** `presence_status`, `presence_events`, `presence_sleep_mode`, `presence_pause`, `presence_thresholds`, `presence_power_action`, `presence_peers`, `presence_verify_packet`, `presence_config`, and `presence_diagnostics`.

## Included Skills

- [`/pixel-control`](skills/pixel-control/SKILL.md) — Full Pixel 10 Pro XL control over USB, Wi-Fi, and Tailscale WAN (DeskBeacon/SovereignDeck `:1822`, Wireless ADB self-heal, `scrcpy`, UI tree & input)
- [`/desk-presence`](skills/desk-presence/SKILL.md) — 3-node signed-HMAC BLE proximity automation, RSSI hysteresis calibration, timed pause/resume, and Bedtime Sleep Mode

## Platform-Optimal Pipelines

- **macOS (`mac-host`):** Defaults to `--video-codec=h264 --hwdec=disabled --render-driver=opengl` for flicker-free 240Hz OLED operation; pairs with `/Applications/Pixel.app`, `/Applications/Beam.app`, and `/Applications/WarpKM.app`.
- **Windows (`win-host`):** Defaults to `--video-codec=av1` with native D3D11/NVDEC hardware decode; prefers real WinGet/SDK `adb.exe` before `~/.local/bin/adb.cmd`; pairs with `PixelWin`, `BeamWin`, and `WarpKMWin`.
- **Linux:** Defaults to `--video-codec=h264` with native SDL rendering (no macOS-only AppleAVD flags); supports `pixel_airpods_handoff(direction="to_pixel")` natively via DeskBeacon/SovereignDeck HTTP (`:1822`).

## Security Posture

- All shell arguments in `pixel_launch` (`uri`, `action`, `package`, resolved launcher `component`) are `shlex.quote()`d.
- Audit log (`~/.local/state/pixel-bridge/audit.jsonl`, `0600` on POSIX) recursively redacts sensitive payloads (`text`, `body`, `message`, `command`, `payload`, and any `token`/`pass`/`secret`/`auth` key).
- Emits an explicit `transport_warning` whenever `tailscale_ip` is unset and HTTP calls fall back to plaintext LAN HTTP.
- Copy [config.example.json](config.example.json) to `~/.config/pixel-bridge/config.json` (owner-only `0600`) to configure host IPs and device serials outside Git.
