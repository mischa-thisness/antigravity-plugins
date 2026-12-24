<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Sonos Bridge icon" /></td>
  <td><strong>Sonos Bridge</strong> &nbsp;·&nbsp; <code>Hardware</code><br/><sub>Pure-stdlib UPnP/SOAP (:1400) Sonos speaker & DSP control</sub></td>
</tr></table>
<!-- oled-neon:plugin-header:end -->

# Sonos UPnP/SOAP Controller

Pure-stdlib UPnP/SOAP Sonos MCP bridge with 100% native Windows, macOS, and Linux parity using a pure Python 3 standard-library UPnP/SOAP client (`http://<ip>:1400`) — zero external CLI dependencies required for core control.

## Native UPnP/SOAP Services
- **RenderingControl:** Volume get/set/relative (`+5`/`-5`), smooth `RampToVolume`, Mute/Toggle, Bass, Treble, Loudness, Night Mode (`NightMode`), Speech Enhancement (`DialogLevel`), Dialog Sync (`AudioDelay`), Height (`HeightChannelLevel`), Sub (`SubEnable`/`SubGain`).
- **AVTransport:** Live playback/position/media metadata, Play/Pause/Stop/Next/Previous, Beam Optical SPDIF (`x-sonos-htastream:<RINCON>:spdif`), Group Join (`x-rincon:<RINCON>`), Standalone/Ungroup, Sleep Timer, Queue Clear.
- **DeviceProperties:** Status LED, Touch Buttons lock, Zone Info & Room Attributes.
- **ZoneGroupTopology:** Multi-room speaker discovery, RINCON UUIDs, IPs, and group state (plus SSDP M-SEARCH multicast fallback).
- **ContentDirectory:** Browse and launch Sonos Favorites (`FV:2`) and playback Queue (`Q:0`).

## Cross-Platform Discovery & Optional Enhancers
- **Smart IP Resolution:** Explicit `ip` -> Room lookup via `ZoneGroupTopology` -> `~/.config/sonos-beam/config.json` -> `10.99.42.2` then `192.168.1.50` on macOS, or `192.168.1.50` + SSDP M-SEARCH on Windows & Linux.
- **Optional Platform Enhancers:** Automatically uses `~/.local/bin/sonos-beam` (macOS), `BeamWin.exe` (Windows), and `sonos` (`sonoscli`) when present for OS audio-output switching (`tv`/`speakers`/`headphones`/`toggle`), TTS announcements, chimes, and saved scenes — seamlessly falling back to native UPnP/SOAP when absent.

- **Where requests may go:** the configured `beam_ip`, hosts in the comma-separated `SONOS_ALLOWED_HOSTS` variable, and local-network or Tailscale addresses on port `1400`. Speakers found by SSDP must also identify as Sonos in their device description. An unknown `room` is an error, never the default speaker.

## Tools
- `sonos_status` (`discover`, `room`, `ip`)
- `sonos_volume` (`get`, `set`, `ramp`, `mute`, `unmute`, `toggle_mute`; supports `+N`/`-N`)
- `sonos_playback` (`play`, `pause`, `stop`, `next`, `prev`, `tv`, `speakers`, `headphones`, `toggle`, `ungroup`)
- `sonos_eq_and_hardware` (`bass`, `treble`, `height`, `loudness`, `night`, `speech`, `dialog`, `sub_enable`, `sub_gain`, `preset`, `led`, `buttons`, `sleep`, `autoplay`, `ir`)
- `sonos_favorites_and_media` (`favorites_list`, `favorites_open`, `play_url`, `play_uri`, `queue_list`, `queue_clear`, `scene_list`, `scene_apply`)
- `sonos_group` (`status`, `join`, `unjoin`, `party`, `solo`)
- `sonos_announce` (`chime`, `tts`, `preset`, `uri`)
