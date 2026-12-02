# Sonos Operating Rules
- **Local-Only Control**: Control Sonos Beam Gen 2 (`beam`, UDN `RINCON_<your-speaker-udn>`, Wi-Fi `192.168.1.50` / direct Ethernet `10.99.42.2`) over local UPnP/SOAP `:1400` via `sonos-bridge` MCP, `BeamWin.exe` (Win), or `sonos-beam`/`sonoscli` (macOS). Never use Sonos cloud APIs. Config: `~/.config/sonos-beam/config.json`.
- **Windows**: `C:\Users\<user>\Projects\sonos-beam\windows\BeamWin\publish\BeamWin.exe` (`Ctrl+Alt+B`). Never launch interactive GUI `BeamWin.exe` from an isolated `exebox` shell — use CLI flags or MCP.
- **macOS `en8` Air-Gap** (`10.99.42.1/24` → `10.99.42.2`): Keep `net.inet.ip.forwarding = 0`; run `/usr/local/bin/sonos-airgap-route-guard.sh` if Tailscale steals the route.
