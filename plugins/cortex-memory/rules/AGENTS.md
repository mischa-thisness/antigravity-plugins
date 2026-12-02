# Cortex Memory Operating Rules
- Proactively store durable preferences, decisions, goals, and corrections via `memory_store` / `intent_manage`.
- Query `memory_search`, `artifact_search`, or `transcript_search` before saying you lack prior context.
- Index substantial standalone Markdown reports/audits via `artifact_upsert` (or `artifact_scan`) + KG edge (`audited_by`/`blueprinted_in`/`researched_in`) instead of duplicating raw Markdown in `memories`.
- On wrap-up (`/wrap`), distill durable facts/decisions/paths into `memory_store` + `kg_upsert_relation`, index new reports, and run `cortex_sync`. Keep `SOUL.md`/`USER.md` concise.
