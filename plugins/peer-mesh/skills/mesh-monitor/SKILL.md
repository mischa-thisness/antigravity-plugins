---
name: mesh-monitor
description: >-
  Open the interactive Peer Mesh Live Monitor UI or inspect what configured mesh peers are running
  on each other right now (live commands, agy prompts, streaming stdout/stderr, file I/O, active SSH
  sessions, and audit history). Use whenever the user asks what a peer is running remotely, wants
  behind-the-scenes mesh visibility, wants to kill a remote command, or wants to toggle HUD alerts.
---

# Peer Mesh Live Monitor (`/mesh-monitor`)

1. **Open the live interactive dashboard:** Call `open_mesh_monitor()` to launch the **Mesh Monitor** side-pane / sidebar app showing live running jobs, filterable bidirectional audit trail (including Android Mobile Edge Peers if configured), expandable terminal output, active/recent SSH sessions, and HUD alert controls across all configured peers.
2. **Quick textual summary:** Call `peer_activity(peer="all", hide_noise=false, include_ssh=true)` (or pass a specific peer name from `peer_list`) when the user asks what ran recently on a remote machine.
3. **Mobile Edge Peer probe / actions:** Call `peer_mobile_probe(peer="android-phone")` for on-demand battery/Wi-Fi/foreground telemetry, or `peer_mobile_action(peer="android-phone", action="flex_display"|"full_mirror"|"ping_notify"|"adb_usb_lockdown")`.
4. **Kill an in-flight job:** Call `peer_cancel_job(peer=..., job_id=...)`.
5. **Standalone terminal watcher:** Tell the user they can also run `mesh-watch` (`--interactive`, `--all`, `--peer mac-workstation`, `--once`) in any terminal window for live SSE streaming.
