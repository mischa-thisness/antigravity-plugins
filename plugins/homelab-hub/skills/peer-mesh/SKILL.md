---
name: peer-mesh
description: >-
  Coordinate and observe multiple workstations and Android mobile edge devices across a Tailscale
  Antigravity Peer Mesh via `homelab-hub_netops`: open the live Peer Mesh Monitor tab, inspect active
  remote commands and SSH sessions, cancel runaway jobs, delegate tasks (`peer_ask`), run desktop-session
  commands (`peer_exec`), read/write cross-machine files, post async handoff notes, control desktop
  displays, and sync portable Antigravity plugins.
---

# Antigravity Peer Mesh (`/peer-mesh`)

Coordinate work cleanly across macOS, Windows 11, Linux, and Android peers over authenticated Tailscale HTTPS (`:8443` + Bearer token in `~/.config/antigravity-mesh/token`) configured in `~/.config/antigravity-mesh/peers.json` (template: `peers.example.json`).

## Playbook
1. **Live Visibility:** Call `open_mesh_monitor()` or `peer_activity(peer="all", include_ssh=true)`.
2. **Health & Discovery:** Call `peer_list()` or `peer_status(peer="<host>")`.
3. **Delegate AI Tasks:** Call `peer_ask(peer="<host>", prompt="...", cwd="...")` to run `agy -p` inside the peer's authenticated desktop session (with `conversation_id` for multi-turn threads).
4. **Run Native Commands / File I/O:** Call `peer_exec(peer="<host>", command="...")`, `peer_read_file`, or `peer_write_file`.
5. **Sync Plugins Cross-OS:** Call `peer_sync_plugin(plugin_name="homelab-hub", target_peer="<host>")` to auto-normalize Windows/macOS/Linux binaries and paths in `mcp_config.json` and `hooks.json`.
6. **Display & Mobile Edge Controls:** Call `peer_displays(action="off"|"wake"|"status")`, `peer_mobile_probe()`, or `peer_mobile_action(...)`.
7. **Async Handoffs:** Call `peer_handoff(peer="<host>", action="post"|"list", project="...", title="...", body="...")`.
