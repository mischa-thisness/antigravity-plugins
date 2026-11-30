---
name: sonos
description: Local sovereign control of Sonos soundbars and LAN Sonos speakers natively across Windows, macOS, and Linux via sonos-bridge MCP (pure-stdlib UPnP/SOAP port 1400), optionally enhanced by external CLI tools (SONOS_CLI_BIN / sonoscli). Use when controlling speaker volume, EQ presets, Night Sound, Speech Enhancement, optical SPDIF routing, Sonos Favorites, playback, TTS announcements, chime, or multi-room groups.
---

# Sonos Sovereign Playbook (macOS, Windows & Linux)

## Configuration & Discovery
- **Config File:** `~/.config/sonos-beam/config.json` (`beam_ip`, `beam_room`, `beam_rincon`, `beam_model`), or override via `SONOS_IP`, `SONOS_DIRECT_IP`, `SONOS_RINCON`, and `SONOS_ROOM`.
- **Automatic Discovery:** When no IP is configured, `sonos-bridge` discovers LAN Sonos speakers via SSDP M-SEARCH multicast and resolves rooms and RINCON UUIDs via `ZoneGroupTopology`.
- **Optical SPDIF Routing:** Switches supported Sonos soundbars to optical input via `x-sonos-htastream:<RINCON>:spdif` using the discovered or configured RINCON UDN.

## Control Surfaces
1. **Antigravity MCP (`sonos-bridge_sonos` — zero-dependency UPnP/SOAP on Windows, macOS, and Linux):** `sonos_status`, `sonos_volume` (absolute, `+N`/`-N`, and `RampToVolume`), `sonos_playback`, `sonos_eq_and_hardware`, `sonos_favorites_and_media`, `sonos_group`, and `sonos_announce` (`chime`, `tts`, `preset`, `uri`).
2. **Optional External CLI Enhancers:** If `sonoscli` (`sonos`) is on `PATH` or a custom helper CLI is configured via `SONOS_CLI_BIN` (or `sonos-beam` in `~/.local/bin`), host audio switching, saved scenes, chimes, and TTS are automatically delegated to it with graceful fallback to native UPnP/SOAP.
