# Sonos Operating Rules
- **Local-Only Control**: Control Sonos Beam Gen 2 (`beam`, UDN `RINCON_<your-speaker-udn>`, pinned wired Roomlab IP `10.42.0.20` on ZimaBoard 2 `vmbr1` `nic2`) over local UPnP/SOAP `:1400` via `sonos-bridge` MCP, `BeamWin.exe` (Win), or `sonos-beam`/`sonoscli` (macOS). Never use Sonos cloud APIs. Config: `~/.config/sonos-beam/config.json`.
- **Windows**: `C:\Users\<user>\Projects\sonos-beam\windows\BeamWin\publish\BeamWin.exe` (`Ctrl+Alt+B`). Never launch interactive GUI `BeamWin.exe` from an isolated `exebox` shell — use CLI flags or MCP.
- **Retired Legacy Topology**: The old `192.168.1.50` house Wi-Fi and macOS `en8` `10.99.42.1/24` → `10.99.42.2` air-gap workarounds are retired now that Beam is wired directly into ZimaBoard 2 (`10.42.0.20`).
