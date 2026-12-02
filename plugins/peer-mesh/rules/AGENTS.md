# Antigravity Peer Mesh Rules
- **Peers** (both run `peer_daemon.py` `:8443` tailnet-only + `agy remote-control`):
  - `mac-host` (`100.64.0.10`, `mac-host.your-tailnet.ts.net`, macOS M3 Pro, `mischa`): macOS bridges (`macos-control`, `macos-bridge`, `beeper-bridge`, `media-arr`, `sonos-bridge`, `google-photos-bridge`, AirPods handoff).
  - `win-host` (`100.64.0.11`, `win-host.your-tailnet.ts.net`, Win 11 Pro, `Mischa`): Windows compute/Unity/GPU (`C:\Users\<user>\Claude`, `V:\Projects`, `V:\GameDev`, Windows `op-bot`).
- **Transport**: Prefer `peer_ask`/`peer_exec` (`:8443` HTTPS + Bearer) over SSH so native desktop Keychain/Credential Manager/Aqua TCC work cleanly.
- **Hygiene**: Never log `~/.config/antigravity-mesh/token` or copy 1Password SA tokens across hosts without explicit approval.
