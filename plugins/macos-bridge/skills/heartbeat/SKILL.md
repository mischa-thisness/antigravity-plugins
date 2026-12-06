---
name: heartbeat
description: >-
  Run an OpenClaw-style proactive Heartbeat audit right now (checking Standing Intents and
  macOS/workspace health) or schedule it as a recurring background automation.
  Use when the user invokes /heartbeat or asks for proactive background monitoring.
---

# Proactive Heartbeat Engine (`/heartbeat`)

1. **On-Demand Heartbeat Run**:
   - Check active Standing Intents via `intent_manage(action="list")` and overdue/P0 Life OS items via `life_briefing`.
   - Check overdue local Council decision revisits read-only via `council_ledger_query(status="revisit_due")` (stay strictly silent on Council if `total == 0`).
   - Check host health via `macos_system_status`.
   - Deliver a concise executive delta summary (and trigger `macos_notify` if running unattended and actionable items exist).
2. **Recurring Background Schedule**:
   - If the user wants `/heartbeat` to run hourly or daily in the background, read and follow the built-in `automation` skill (`~/.gemini/antigravity/builtin/skills/automation/SKILL.md`) to confirm cadence/time and create a `sidecar.json` automation cleanly!
