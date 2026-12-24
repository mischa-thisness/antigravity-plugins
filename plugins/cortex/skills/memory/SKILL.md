---
name: memory
description: >-
  Manage persistent Cortex 2.0 bicameral memory (SOUL.md, USER.md, SQLite FTS5 + hybrid
  semantic vault), bi-temporal Knowledge Graph with HippoRAG PPR, cross-peer Markdown Reports & Audits
  registry, FTS5 transcript time-travel, Standing Intents ('Dots'), Nightly Dreaming consolidation, and
  the Obsidian-compatible Git-tracked Markdown Vault (~/Documents/Cortex-Vault/).
---

# Cortex 2.0 Memory, Knowledge Graph, Dreaming & Obsidian Vault (`/memory`)

Use the `cortex_vault` MCP tools for permanent, self-maintaining memory across sessions and hosts (`win-host` ↔ `mac-host`):

1. **Unified Hybrid Recall (`cortex_recall`) & Search (`memory_search`, `cortex_comms_search`)**:
   - Call `cortex_recall` (Eager) to search **Memories + Knowledge Graph (2-hop HippoRAG PPR) + Reports + FTS5 Transcripts + Routines + Comms (SMS/MMS/RCS, Fastmail & Gmail)** in a single hybrid call.
   - Use `cortex_comms_search` for targeted cross-channel lookups across texts, Fastmail, and Gmail (or `messages_*` / `fastmail_*` for direct read/triage/draft operations).
   - `SessionStart` automatically injects `SOUL.md`, full `USER.md`, Tier-0 Core Guardrails, active Dots, and workspace-matched project context; `PreInvocation` (`active_recall_hook.py`) automatically injects relevant memories/reports/graph links per user prompt.
2. **Store Bi-Temporal Tiered Memories (`memory_store`)**:
   - Classify `memory_tier` as `core` (permanent hard directives/mandates — always in Tier-0 boot), `project` (architecture/system facts), `working` (short-lived tasks with `valid_until`), or `episodic` (dated session logs).
   - Pass `supersedes_id` to preserve clean lineage when replacing outdated facts.
3. **Knowledge Graph (`kg_upsert_relation`, `kg_query_entity`) & Reports (`artifact_upsert`, `artifact_scan`)**:
   - Record typed, bi-temporal entity edges (`valid_from`, `valid_until`, `weight`).
   - Register substantial Markdown reports via `artifact_upsert` + `link_entity` / `link_predicate` (`audited_by`, `blueprinted_in`, `researched_in`).
4. **Full-History Transcript Time-Travel (`transcript_search`)**:
   - Instant SQLite FTS5 search across ALL local `~/.gemini/antigravity/brain/*` conversations (not limited to the latest 40 files).
5. **Standing Intents ("Dots") (`intent_manage`)**:
   - Actions: `list`, `create`, `update_status`, `touch_checked`, and `log_event` (records proactive check-in timeline entries).
6. **Cortex Dreaming & Obsidian Git Vault (`cortex_dream`)**:
   - Runs incremental transcript FTS5 indexing (complemented by the non-blocking `Stop` hook `capture_hook.py` → `capture_worker.py` with `step_index` cursors and compaction fallback), local brain report scanning, semantic sketch refresh, KG entity-type canonicalization & duplicate merging, memory overlap/pin auditing, bidirectional Obsidian `Inbox/` note ingestion, and deterministic redacted export + Git commit to `~/Documents/Cortex-Vault/`.
7. **Interactive Studio (`open_cortex_hub`), Flash Gatherer & Repo Onboarding**:
   - Opens **Cortex Hub 2.0**: Overview & Context Budget Meter, 60fps Interactive Canvas Knowledge Graph Network, unlimited server-side paginated Semantic Vault w/ Markdown reader & inline CRUD, built-in Reports reader, Transcripts FTS5, Dots & Routines, Profile & Dream Log, and `Ctrl+K` Global Omnibox.
   - Delegate broad pre-task memory sweeps to the read-only Flash subagent `cortex-gatherer` (`<300`-word cited brief).
   - **Repo Onboarding ("index this codebase")**: inspect manifest/config/entry-points/conventions/key files and call `memory_store` to save 3–5 focused `project` memories (architecture, conventions, build/test commands, gotchas) rather than one giant dump.
8. **Layered Config, Diagnostics & Opt-In CLI Status Line**:
   - Optional overrides live in `~/.gemini/cortex/settings.json` and per-repo `<gitRoot>/.agents/cortex.json` (caps, `recall_mode`, `stop_capture`, `emit_notices`, `workspace_entity_hints`, `debug`).
   - Run `python3 scripts/cortex_engine.py status` for DB integrity, secret-redaction audit, and queue health.
   - Opt-in Antigravity CLI status bar (never auto-mutated): `python3 scripts/statusline.py install|uninstall|status`.
