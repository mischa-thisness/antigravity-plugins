---
name: mesh-monitor
description: >-
  Open the interactive Peer Mesh Live Monitor UI or inspect what mac-host and win-host are running
  on each other right now (live commands, agy prompts, streaming stdout/stderr, file I/O, active SSH
  sessions, and audit history). Use whenever Mischa asks what mac-host is running on Legion, wants
  behind-the-scenes mesh visibility, wants to kill a remote command, or wants to toggle HUD alerts.
---

# Peer Mesh Live Monitor (`/mesh-monitor`)

1. **Open the live interactive dashboard:** Call `open_mesh_monitor()` to launch the **Mesh Monitor** side-pane / sidebar app showing live running jobs, filterable bidirectional audit trail (including `pixel-bridge` & Android mobile edge peers), expandable terminal output, active/recent SSH sessions, mobile peer transport/telemetry controls, desktop display-sleep guards, and HUD alert controls across all configured peers.
2. **Quick textual summary:** Call `peer_activity(peer="win-host", hide_noise=false, include_ssh=true)` (or `peer="all"`) when the user asks a quick question like "what did mac-host just run on Legion?".
3. **Mobile Edge Peer probe / actions:** Call `peer_mobile_probe(peer="android-phone")` for on-demand battery/Wi-Fi/foreground/DeskBeacon telemetry, or `peer_mobile_action(peer="android-phone", action="flex_display"|"full_mirror"|"ping_notify"|"adb_usb_lockdown"|"airpods_to_mac")`.
4. **Kill an in-flight job:** Call `peer_cancel_job(peer=..., job_id=...)`.
5. **Standalone terminal watcher:** Tell the user they can also run `mesh-watch` (`--interactive`, `--all`, `--peer mac-host`, `--once`) in any terminal window for live SSE streaming.
