---
name: mesh-monitor
description: >-
  Open the Peer Mesh Live Monitor inside Homelab Stack or inspect what your configured Peer Mesh
  workstations and mobile edge devices are running on each other right now (live commands, agy
  prompts, streaming stdout/stderr, file I/O, active SSH sessions, mobile edge controls, and audit
  history).
---

# Peer Mesh Live Monitor (`/mesh-monitor`)

Observe, audit, and control cross-machine activity across your configured Antigravity Peer Mesh (`~/.config/antigravity-mesh/peers.json`).

## Playbook
1. **Open the live visual dashboard:** Call `open_mesh_monitor()` (opens **Homelab Stack** directly on the **Peer Mesh** tab — live peer cards, running remote jobs with streaming output, 1-click kill, SSH sessions, mobile edge panel, handoff inbox, and 1-click plugin sync).
2. **Quick textual summary:** Call `peer_activity(peer="all", hide_noise=false, include_ssh=true)` or target a single peer (`peer="win-host"`).
3. **Mobile Edge Peer probe / actions:** Call `peer_mobile_probe()` for on-demand battery/Wi-Fi/foreground/BLE telemetry, or `peer_mobile_action(action=...)` (`flex_display`, `full_mirror`, `ping_notify`, `adb_usb_lockdown`, `sleep_screen`, `wake_screen`).
4. **Stop a runaway remote command:** Call `peer_cancel_job(peer="<target>", job_id="job-...")`.
5. **Standalone terminal watcher:** Run `python3 scripts/mesh_watch.py` (`--interactive`, `--all`, `--peer <host>`, `--once`) in any terminal for live ANSI color-coded SSE streaming.
6. **Toggle desktop HUD notifications:** Call `peer_monitor_settings(peer="<host>", notify_mode="interactive" | "all" | "off")`.
