---
name: memory
description: >-
  Manage persistent Cortex bicameral memory (SOUL.md, USER.md, HEARTBEAT.md, SQLite FTS5 vault),
  temporal knowledge-graph links, cross-peer Markdown Reports & Audits registry, transcript
  time-travel search, and Standing Intents (always-on 'Dots'). Use when the user asks to remember
  something, recall past context, find past Markdown reports or audits, manage ongoing standing
  responsibilities, edit agent persona, or open the Cortex Hub.
---

# Cortex Memory, Reports Registry & Standing Intents (`/memory`)

Use the `cortex-memory_vault` MCP tools to give Antigravity permanent, compounding memory across sessions:

1. **Store Durable Facts, Preferences & Decisions**:
   - Call `memory_store` (`category`: `preference`, `decision`, `fact`, `lesson`, or `episode`).
   - When an older fact changes, pass `supersedes_id` so stale knowledge is cleanly retired instead of conflicting.
   - Set `pinned: true` only for ultra-high-leverage facts that belong in every `SessionStart` snapshot.
2. **Search Semantic Vault, Indexed Reports & Past Trajectories**:
   - Call `memory_search` for instant SQLite FTS5 BM25 retrieval of durable memories.
   - Call `artifact_search` to FTS5-search all indexed Markdown reports, audits, blueprints, and research dossiers across all synced machines (mirrored locally in `~/Documents/Antigravity-Reports/`).
   - Call `artifact_upsert` to register a newly authored Markdown report/audit (optionally passing `link_entity` and `link_predicate` such as `audited_by` or `blueprinted_in` to attach it to a core Knowledge Graph entity). It reads the file only if it is a `.md` file under the brain folder or a `CORTEX_ARTIFACT_ROOTS` folder; other existing files are refused.
   - Call `artifact_scan` to auto-discover new `~/.gemini/antigravity/brain/<conv>/*.md` reports, mirror them to `~/Documents/Antigravity-Reports/`, and optionally sync mirrors across peers (`sync_peers: true`).
   - Call `transcript_search` to time-travel across prior `~/.gemini/antigravity/brain/*` conversation logs when exact commands, discussions, or outputs are needed.
3. **Link Entities in the Knowledge Graph**:
   - Call `kg_upsert_relation` and `kg_query_entity` to track relationships across projects, repositories, people, services, goals, and flagship audit/blueprint reports.
4. **Manage Standing Intents ("Dots")**:
   - Call `intent_manage` (`list`, `create`, `update_status`, `touch_checked`) for multi-day responsibilities and background monitoring goals.
5. **Cross-Machine Cortex Sync**:
   - Call `cortex_sync` to bidirectionally merge `memories`, `entities`, `relations`, `artifacts` and `standing_intents` with configured mesh peers. All writes also trigger a background sync automatically. A peer's copies of `SOUL.md` / `USER.md` / `HEARTBEAT.md` are staged for the user to accept with `cortex_sync.py --accept-docs`, and rows written by a peer or the Grok bridge stay out of the `SessionStart` snapshot until the user adopts them (`cortex_sync.py --review`).
   - Use `/wrap` at the end of a session to distill durable notes, index new Markdown artifacts, and sync immediately before archiving.
6. **Interactive Control Center**:
   - Call `open_cortex_hub` when the user wants a visual UI to browse or filter Reports & Audits, Knowledge Graph edges, Semantic Vault memories, standing intents, or `SOUL.md` / `USER.md` / `HEARTBEAT.md`.
