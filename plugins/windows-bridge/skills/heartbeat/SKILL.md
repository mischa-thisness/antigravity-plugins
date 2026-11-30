---
name: heartbeat
description: >-
  Run an OpenClaw-style proactive Heartbeat audit right now on Windows (checking Standing Intents,
  Pulse Watchlist Deltas, and Windows/workspace health) or schedule it as a recurring background automation.
  Use when the user invokes /heartbeat or asks for proactive background monitoring.
---

# Proactive Heartbeat Engine (`/heartbeat`)

1. **On-Demand Heartbeat Run**:
   - Read `~/.gemini/cortex/HEARTBEAT.md` via `profile_doc(action="read", doc_name="HEARTBEAT.md")`.
   - Check active Standing Intents via `intent_manage(action="list")`.
   - Check net-new breaking watchlist items via `pulse_delta_brief(mark_seen=True)`.
   - Check Windows host health (battery, RAM, disks, displays, AudioGuard) via `win_desktop_state`.
   - Deliver a concise executive delta summary (and trigger `win_notify(mode="hud")` or `mode="toast"` if running unattended and actionable items exist).
2. **Recurring Background Schedule**:
   - If the user wants `/heartbeat` to run hourly or daily in the background, read and follow the built-in `automation` skill (`~/.gemini/antigravity/builtin/skills/automation/SKILL.md`) to confirm cadence/time and create a `sidecar.json` automation cleanly!
