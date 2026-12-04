---
name: routine
description: >-
  Grok-Bot-style 'Teach-a-Task' Routine engine: capture a demonstrated or just-completed browser,
  CLI, or MCP workflow, parameterize its inputs, store it in the Routines Registry, promote it to
  a slash command, or schedule it on cron. Use when the user wants to teach, record, save, replay,
  or automate a reusable routine.
---

# Teach-a-Task & Reusable Routines (`/routine`)

Achieve and surpass Grok Bot's **Routines**:

1. **Capture or Observe**:
   - If the user wants to capture what was just done in this session, call `trajectory_digest` (from `agency-engine_routines` MCP) or inspect `transcript.jsonl` to extract the exact working steps while omitting dead-ends.
   - If the user wants you to watch/learn a web workflow, launch or collaborate in the `browser` subagent, observe the exact selectors/URLs/steps, and accept plain-English corrections.
2. **Parameterize & Save**:
   - Extract variable inputs into `parameters` (e.g., `target_domain`, `date_range`, `recipient`).
   - Call `routine_save` with deterministic steps and explicit `verification` checks.
3. **Promote or Schedule**:
   - Call `routine_promote_to_skill` if the user wants it callable anytime as `/<slug>`.
   - If the user wants it to run autonomously in the background, transition into the `automation` skill flow to create a scheduled sidecar!
