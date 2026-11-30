---
name: peer-mesh
description: >-
  Coordinate and observe everything running across your Tailscale Antigravity mesh (macOS <-> Windows <-> Linux):
  open the live Mesh Monitor UI (`open_mesh_monitor`), inspect active/recent remote commands and SSH sessions (`peer_activity`),
  cancel runaway remote jobs (`peer_cancel_job`), delegate tasks (`peer_ask`), run desktop-session commands (`peer_exec`),
  read/write cross-machine project files, leave async handoff notes, and sync portable Antigravity plugins.
---

# Sovereign Antigravity Peer Mesh & Live Monitor (`/peer-mesh`)

## Architecture
- Configured peers in `~/.config/antigravity-mesh/peers.json` (e.g. `mac-workstation`, `win-workstation`, `linux-server`) run an authenticated desktop-session `peer_daemon.py` v2.1.0 bound to `127.0.0.1:18789` and exposed strictly inside your Tailscale tailnet via `tailscale serve`.
- Every remote `exec`, `agy -p`, file I/O, plugin sync, and handoff is tracked live (with rate-limited streaming stdout/stderr, verified caller attribution, workload classification, and secret redaction) in `~/.config/antigravity-mesh/activity.db` and streamed over SSE (`GET /v1/events`).

## Playbook
1. **See what's happening live:** Call `open_mesh_monitor` (opens the interactive **Mesh Monitor** side-pane / sidebar UI) or `peer_activity(peer="mac-workstation" | "win-workstation" | "linux-server" | "all", hide_noise=true)` to inspect running jobs, recent commands, and live/recent SSH sessions.
2. **Watch in a headless terminal:** Run `mesh-watch` (or `mesh-watch --interactive`, `mesh-watch --all`, `mesh-watch --once`) in Windows Terminal / Ghostty / Linux terminal.
3. **Kill a runaway remote job:** Call `peer_cancel_job(peer=..., job_id=...)` or click **Kill** in the Mesh Monitor UI.
4. **Toggle non-activating desktop HUD alerts:** Call `peer_monitor_settings(peer=..., notify_mode="interactive" | "all" | "off")` or change the dropdown in Mesh Monitor (Windows `MeshHudForm`, macOS Hammerspoon HUD / `osascript`, Linux `notify-send`).
5. **Check mesh health:** Call `peer_list` or `peer_status(peer="mac-workstation" | "win-workstation" | "linux-server")`.
6. **Coordinate agent-to-agent:** Call `peer_ask(peer=..., prompt=..., cwd=...)`. Reuse `conversation_id` for multi-turn threads.
7. **Run commands / inspect files directly:** Use `peer_exec`, `peer_read_file`, and `peer_write_file`.
8. **Sync portable plugins:** Use `peer_sync_plugin(plugin_name=..., target_peer=..., enable=true)`.
9. **Async project handoffs:** Use `peer_handoff(peer=..., action="post" | "list", project=..., title=..., body=...)`.
