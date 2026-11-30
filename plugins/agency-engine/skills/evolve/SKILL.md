---
name: evolve
description: >-
  Nous-Hermes-style closed-loop self-improvement: mine recent conversation transcripts for friction,
  user corrections, and hard-won solutions, then synthesize durable Cortex memories, Knowledge Graph
  edges, and reusable SKILL.md skills. Use when the user runs /evolve or asks Antigravity to reflect
  and level up from past sessions.
---

# Closed-Loop Self-Evolution (`/evolve`)

Compound Antigravity's intelligence across sessions:

1. **Audit Recent Trajectories**:
   - Call `trajectory_digest` (from `agency-engine_routines` MCP) and inspect any flagged error/recovery turns in `transcript.jsonl`.
2. **Extract Three Classes of Compounding Capital**:
   - **Preferences & Constraints** -> Store in `cortex-memory_vault` (`memory_store` with `category="preference"` or `"decision"`), superseding outdated entries.
   - **Entity Dependencies** -> Link in the Knowledge Graph (`kg_upsert_relation`).
   - **Reusable Multi-Step Procedures** -> Save via `routine_save` and, after confirming or proposing to the user, promote via `routine_promote_to_skill` (or suggest `/learn` for repository-scoped rules).
3. **Report Compounding Gains**:
   - Summarize what memories were added/superseded and what new slash-command skills or routines are now active.
