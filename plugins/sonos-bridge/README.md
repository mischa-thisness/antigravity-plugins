<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Sonos Bridge icon" /></td>
  <td><strong>Sonos Bridge</strong> &nbsp;·&nbsp; <code>Hardware</code><br/><sub>Zero-cloud pure-stdlib local UPnP/SOAP Sonos speaker control</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# Sonos Sovereign Controller

Zero-cloud local Sonos MCP bridge with 100% native Windows, macOS, and Linux parity using a pure Python 3 standard-library UPnP/SOAP client (`http://<ip>:1400`) — zero external CLI dependencies required for core control.

## Configuration
1. Copy [`config.example.json`](config.example.json) to `~/.config/sonos-beam/config.json` and optionally set `beam_ip`, `beam_room`, and `beam_rincon`, **or** rely on automatic SSDP M-SEARCH discovery on your LAN.
2. Supported environment variable overrides:
   - `SONOS_IP`: Primary speaker LAN IP address.
   - `SONOS_DIRECT_IP`: Optional direct Ethernet speaker IP (probed first on macOS when set).
   - `SONOS_RINCON`: Optional speaker RINCON UDN for optical SPDIF switching (auto-discovered via `ZoneGroupTopology` when unset).
   - `SONOS_ROOM`: Default room name filter.
   - `SONOS_UPNP_PORT`: UPnP port (default `1400`).
   - `SONOS_CLI_BIN`: Optional path to an external Sonos helper CLI for host audio switching, TTS, or chime actions.
   - `SONOS_ALLOWED_HOSTS`: Optional comma-separated speaker host names or IPs outside the private ranges. SOAP requests only go to configured speakers (`beam_ip`, `SONOS_IP`, `SONOS_DIRECT_IP`, this list) or to private, link-local, loopback or Tailscale (`100.64.0.0/10`) IPs on the UPnP port; anything else is refused.

## Native UPnP/SOAP Services
- **RenderingControl:** Volume get/set/relative (`+5`/`-5`), smooth `RampToVolume`, Mute/Toggle, Bass, Treble, Loudness, Night Mode (`NightMode`), Speech Enhancement (`DialogLevel`), Dialog Sync (`AudioDelay`), Height (`HeightChannelLevel`), Sub (`SubEnable`/`SubGain`).
- **AVTransport:** Live playback/position/media metadata, Play/Pause/Stop/Next/Previous, Optical SPDIF (`x-sonos-htastream:<RINCON>:spdif`), Group Join (`x-rincon:<RINCON>`), Standalone/Ungroup, Sleep Timer, Queue Clear.
- **DeviceProperties:** Status LED, Touch Buttons lock, Zone Info & Room Attributes.
- **ZoneGroupTopology:** Multi-room speaker discovery, RINCON UUIDs, IPs, and group state (plus SSDP M-SEARCH multicast fallback).
- **ContentDirectory:** Browse and launch Sonos Favorites (`FV:2`) and playback Queue (`Q:0`).

## Cross-Platform Discovery & Optional Enhancers
- **Smart IP Resolution:** Explicit `ip` -> Room lookup via `ZoneGroupTopology` -> `~/.config/sonos-beam/config.json` -> `SONOS_DIRECT_IP` / `SONOS_IP` -> SSDP M-SEARCH multicast discovery. An SSDP responder only counts after its UPnP device description (`/xml/device_description.xml`) shows a Sonos manufacturer and a RINCON UDN, so another LAN device cannot pose as a speaker by answering the search.
- **Optional Platform Enhancers:** Optionally delegates OS audio-output switching (`tv`/`speakers`/`headphones`/`toggle`), TTS announcements, chimes, and saved scenes to `SONOS_CLI_BIN` (or `sonos-beam` on `PATH`) and `sonos` (`sonoscli`) when installed — seamlessly falling back to native UPnP/SOAP when absent.

## Tools
- `sonos_status` (`discover`, `room`, `ip`)
- `sonos_volume` (`get`, `set`, `ramp`, `mute`, `unmute`, `toggle_mute`; supports `+N`/`-N`)
- `sonos_playback` (`play`, `pause`, `stop`, `next`, `prev`, `tv`, `speakers`, `headphones`, `toggle`, `ungroup`)
- `sonos_eq_and_hardware` (`bass`, `treble`, `height`, `loudness`, `night`, `speech`, `dialog`, `sub_enable`, `sub_gain`, `preset`, `led`, `buttons`, `sleep`, `autoplay`, `ir`)
- `sonos_favorites_and_media` (`favorites_list`, `favorites_open`, `play_url`, `play_uri`, `queue_list`, `queue_clear`, `scene_list`, `scene_apply`)
- `sonos_group` (`status`, `join`, `unjoin`, `party`, `solo`)
- `sonos_announce` (`chime`, `tts`, `preset`, `uri`)
