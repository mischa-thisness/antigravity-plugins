---
name: desk-presence
description: Inspect and control DeskPresence 3-node signed-HMAC BLE proximity automation, Bedtime Sleep Mode (mute audio + keep displays dark across Mac, Windows, and Pixel), timed pause/resume, RSSI hysteresis calibration, BLE packet cryptographic verification, and gated workstation lock/display/wake actions via the `pixel-bridge_desk_presence` MCP server (:18431/mcp + standalone fallback), REST/SSE, or CLI.
---

# DeskPresence — 3-Node Signed-HMAC BLE Proximity & Bedtime Sleep Skill

Use this skill whenever working with desk proximity auto-lock/wake/unlock, Bedtime Sleep Mode (muting audio + keeping displays dark across `mac-host`, `win-host`, and `android-phone`), temporary walk-away lock pause/resume, BLE RSSI hysteresis tuning, signed BLE packet verification, or BLE/Credential Provider/Keychain diagnostics.

## Control Ladder

1. **MCP First (`pixel-bridge_desk_presence`, proxies `127.0.0.1:18431/mcp` with standalone fallback):**
   - `presence_status` (or resource `presence://status`) — unified proximity state, EMA RSSI, beacon age, wireless dock & lock state, `sleep_mode`, peers, thresholds, and guardrails.
   - `presence_sleep_mode(action="get"|"enable"|"disable"|"toggle")` — Bedtime Sleep Mode (mutes CoreAudio/WASAPI audio, powers off monitors, holds BLE-awake assertion, and blocks spurious wakes). Also exposed in `Pixel.app` / `PixelWin` UI and `DeskBeacon` (`:1822/sleep/set|toggle`).
   - `presence_pause(action="status"|"pause"|"resume", duration_minutes=60)` — pause/resume walk-away auto-lock.
   - `presence_thresholds(action="get"|"set", lock_rssi_dbm=-84, unlock_rssi_dbm=-70)` — calibrate RSSI hysteresis (always keep `lock_rssi_dbm < unlock_rssi_dbm` with >= 10 dB margin).
   - `presence_events(limit=50)` — recent proximity transitions, lock/unlock/wake/sleep events, and anomaly logs.
   - `presence_verify_packet(packet_hex="...")` or `presence_verify_packet(local_name="DP...")` — cryptographically verify 15B/17B/Base64URL HMAC-SHA256 BLE frames.
   - `presence_power_action(action="lock"|"display_off"|"wake"|"unlock", confirm=true)` — workstation power/lock actions.
   - `presence_diagnostics(include_logs=true)` — full BLE, Winlogon `DeskPresenceCP.dll` / macOS LaunchAgent & Keychain/Accessibility self-check.
2. **Local REST API / SSE (`http://127.0.0.1:18431`):**
   - `GET /api/v1/status`, `GET /api/v1/events` (SSE), `POST /api/v1/sleep-mode`, `POST /api/v1/pause`, `POST /api/v1/thresholds`.
3. **CLI Fallback:**
   - Via Pixel companion: `pixel desk-presence [pause|resume|toggle|sleep-on|sleep-off|sleep-toggle]` (`mac-host`) or `PixelWin.exe desk-presence [...]` (`win-host`).
   - Direct daemon CLI: `/Applications/DeskPresence.app/Contents/MacOS/DeskPresence --status|--sleep-toggle|--pause|--resume` (`mac-host`) or `DeskPresenceService.exe --status|--sleep-toggle|--pause|--resume` (`win-host`).

## Safety & Architecture Guardrails
- **Isolated Daemons, Unified UX:** Keep `DeskPresence.app` (macOS Keychain/Accessibility CDHash) and `DeskPresenceService.exe` + `System32\DeskPresenceCP.dll` (Windows Winlogon) isolated as standalone daemons; never merge them into ad-hoc auto-rebuilt `Pixel.app` / un-elevated `PixelWin.exe`.
- **Unlock Gate:** `presence_power_action(action="unlock")` requires both `"agent_allow_unlock": true` in `~/.config/desk-presence/config.json` (default `false`) AND explicit `confirm=true`.
- **Zero Secret Leakage:** Never read, print, or mutate `secret.hex`, `bridge_token`, Windows DPAPI `cred.dpapi`, or macOS Keychain login credentials.
