---
name: sonos
description: Direct UPnP/SOAP (:1400) control of your Sonos Beam Gen 2 (Wi-Fi 192.168.1.50 or direct Ethernet en8 10.99.42.2) and any LAN Sonos speakers natively across Windows, macOS, and Linux via sonos-bridge MCP (pure-stdlib UPnP/SOAP port 1400), optionally enhanced by BeamWin (Windows), sonos-beam / Beam.app (macOS), and sonoscli. Use when controlling speaker volume, EQ presets, Night Sound, Speech Enhancement, optical SPDIF routing, Sonos Favorites, playback, TTS announcements, chime, or multi-room groups.
---

# Sonos UPnP/SOAP Control Playbook (`mac-host`, `win-host` & Linux)

## Hardware & Network
- **Speaker:** Sonos Beam (Gen 2), room `beam`, model `S31`, firmware `98.0-82170`, UDN `RINCON_<your-speaker-udn>`.
- **Network:** Shared LAN/Wi-Fi (`192.168.1.50`, direct port `1400` UPnP/SOAP from Windows, macOS, and Linux) or optional air-gapped USB-C Ethernet on `mac-host` (`en8`, `10.99.42.1/24` -> `10.99.42.2`, `net.inet.ip.forwarding = 0`, route guard `/Library/LaunchDaemons/local.mischa.sonos-airgap-route.plist`). Active IP is cached in `~/.config/sonos-beam/config.json`, with automatic platform probing + SSDP M-SEARCH fallback.
- **Audio Path:** USB SPDIF optical `48 kHz / 24-bit LPCM` + optical keep-alive -> Sonos Beam `x-sonos-htastream:RINCON_<your-speaker-udn>:spdif` (`Dialog Sync = 0`).

## Control Surfaces
1. **Antigravity MCP (`sonos-bridge_sonos` — zero-dependency UPnP/SOAP on Windows, macOS, and Linux):** `sonos_status`, `sonos_volume` (absolute, `+N`/`-N`, and `RampToVolume`), `sonos_playback`, `sonos_eq_and_hardware`, `sonos_favorites_and_media`, `sonos_group`, and `sonos_announce` (`chime`, `tts`, `preset`, `uri`).
2. **macOS (`mac-host`) optional enhancers:** `/Applications/Beam.app`, `~/.local/bin/sonos-beam`, `/opt/homebrew/bin/sonos` (`sonoscli`), and `/Applications/Sonos.app`.
3. **Windows (`win-host`) optional enhancers:** `C:\Users\<user>\Projects\sonos-beam\windows\BeamWin\publish\BeamWin.exe` (tray applet + `Ctrl+Alt+B` + headless CLI) and Raycast Script Commands (`C:\Users\<user>\.config\raycast\scripts\beam-*.ps1`).
