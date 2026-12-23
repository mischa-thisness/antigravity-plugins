# Sonos Rules
- **Local-Only**: Control Sonos Beam Gen 2 (`beam`, `RINCON_<your-speaker-udn>`, wired `192.168.1.20` on `zima` `vmbr1` `nic2`) over local UPnP/SOAP `:1400` via `sonos-bridge` MCP, `BeamWin.exe` (Win), or `sonos-beam`/`sonoscli` (macOS). Never use Sonos cloud APIs. Config: `~/.config/sonos-beam/config.json`.
- **Windows**: `C:\Users\<user>\Projects\sonos-beam\windows\BeamWin\publish\BeamWin.exe` (`Ctrl+Alt+B`). Never launch interactive GUI from `exebox`; use CLI flags or MCP.
