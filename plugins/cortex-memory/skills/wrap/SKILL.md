---
name: wrap
description: End-of-session closeout trigger (/wrap). Distills durable facts, architectural decisions, preferences, file paths, and lessons learned from the current conversation into Cortex Memory and Knowledge Graph, indexes any new Markdown reports/audits, and bidirectionally syncs Cortex between win-host and mac-host before archiving.
---

# Session Closeout & Shared Cortex Sync (`/wrap`)

Run this 3-step closeout procedure whenever the user invokes `/wrap` or says they are wrapping up, closing out, or archiving a session:

1. **Distill Durable Knowledge & Index Reports**:
   - Review the session for durable facts, user preferences, system/project architecture decisions, key file paths, and hard-won debugging lessons (skip ephemeral chatter).
   - Store concise, high-signal entries in Cortex Memory via `memory_store` (passing `supersedes_id` if an existing memory is now outdated) and record key entity links via `kg_upsert_relation`.
   - If the session produced a major Markdown report, audit, blueprint, or dossier, call `artifact_scan` (with `mirror: true`) or `artifact_upsert` (with `link_entity` / `link_predicate`) so it is FTS5-indexed, mirrored in `~/Documents/Antigravity-Reports/`, and linked to its parent entity in the Knowledge Graph.
   - If `memory_store` is disabled in the current session's MCP tool filter, note it clearly so the user can toggle it on in Plugins/MCP settings.

2. **Bidirectional Peer Sync (`win-host` ↔ `mac-host`)**:
   - Call `cortex_sync` (on `cortex-memory_vault`) or run `cortex_sync.py --sync` so both `win-host` and `mac-host` immediately hold the exact same unified `cortex.db` (`memories`, `entities`, `relations`, `artifacts`, `standing_intents`) and profile docs (`SOUL.md`, `USER.md`, `HEARTBEAT.md`).

3. **Concise Handoff Confirmation**:
   - Summarize in 3–5 bullets what was saved to Cortex, the unified memory/KG/report counts synced across `win-host` and `mac-host`, and any 1-click user actions left before archiving.
