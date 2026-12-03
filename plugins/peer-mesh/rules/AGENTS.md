# Antigravity Peer Mesh Operating Rules

- **Peer Configuration (`~/.config/antigravity-mesh/peers.json`)**:
  - Peers are discovered dynamically from `~/.config/antigravity-mesh/peers.json` (see `peers.example.json` for schema: `self`, `port`, and per-peer `os`, `user`, `url`, `tailscale_ip`, `ssh`, `projects`, and optional runtime overrides).
  - Run `peer_list` or `peer_status` to inspect configured macOS, Windows, and Linux workstations and route OS-specific or hardware-local tasks to the appropriate peer.
- **Prefer Desktop-Session Mesh Calls (`peer_ask` / `peer_exec`)**: Always use the `peer-mesh` MCP tools (Tailscale HTTPS `:8443` + Bearer token) when invoking `agy` on a peer so native desktop credentials (Windows Credential Manager / macOS Keychain & Aqua TCC / Linux desktop session) work cleanly without SSH S4U/headless failures.
- **Security Hygiene**: Never print or log `~/.config/antigravity-mesh/token`, `~/.config/antigravity-mesh/client_key`, `PEER_MESH_TOKEN` or `PEER_MESH_KEY` in chat or repo files (key fingerprints from `--client-fingerprint` are safe to share). Never copy 1Password service account tokens or private credentials across machines without explicit user approval.
