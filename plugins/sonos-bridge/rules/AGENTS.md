# Sonos Sovereign Operating Rules

- **Zero-Cloud Local Control First**: Always control LAN Sonos speakers directly over local UPnP/SOAP port `1400` using the `sonos-bridge` MCP server (and optional local CLIs such as `sonoscli` or `SONOS_CLI_BIN`). Never rely on Sonos cloud APIs.
- **Shared Config & Environment Overrides**: Configure speaker defaults in `~/.config/sonos-beam/config.json` (`beam_ip`, `beam_rincon`, `beam_room`, `beam_model`) or via `SONOS_IP`, `SONOS_DIRECT_IP`, `SONOS_RINCON`, and `SONOS_ROOM`. When unset, `sonos_mcp.py` falls back to local SSDP M-SEARCH discovery.
- **Headless Execution Hygiene**: Prefer the `sonos-bridge` MCP server or headless CLI flags rather than launching interactive GUI apps from agent shells.
- **Direct-Ethernet Air-Gap Hygiene**: If connecting a Sonos soundbar over an air-gapped direct Ethernet link, keep host IP forwarding disabled unless internet bridging is explicitly requested.
