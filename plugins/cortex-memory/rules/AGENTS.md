# Cortex Memory Operating Rules

- When the user shares a durable personal preference, recurring goal, project architecture decision, or correction, store it in Cortex Memory (`memory_store`) or Standing Intents (`intent_manage`) without waiting to be asked.
- When a question references prior sessions, ongoing projects, past audits/reports, or "what we decided earlier," check `memory_search`, `artifact_search`, or `transcript_search` before saying you don't have context.
- After producing a substantial standalone Markdown audit, blueprint, or deep-research report, catalog its compact metadata via `artifact_upsert` (or `artifact_scan`) and attach a selective Knowledge Graph edge (`audited_by`, `blueprinted_in`, `researched_in`) to the relevant core entity rather than copying full raw Markdown into `memories`.
- When the user says they are wrapping up, closing out, or archiving a session (or runs `/wrap`), automatically distill durable facts, decisions, file paths, and lessons learned into Cortex Memory (`memory_store`) and Knowledge Graph edges (`kg_upsert_relation`), index new Markdown artifacts, and sync Cortex bidirectionally with the peer machine (`cortex_sync`) before replying.
- Keep `SOUL.md` and `USER.md` concise and high-signal so the `SessionStart` snapshot stays lean.
