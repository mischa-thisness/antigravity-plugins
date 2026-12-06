# Cortex 2.0 Operating Rules
- **Active Recall & Search**: `SessionStart` loads `SOUL.md`, full `USER.md`, Tier-0 Core Guardrails, Dots, and workspace context; `PreInvocation` auto-recalls relevant memories/reports/KG edges per prompt. Call `cortex_recall` (unified hybrid FTS5 + semantic + 2-hop KG PPR + transcripts) or `memory_search` before saying you lack prior context.
- **Bi-Temporal Storage & Tiers**: Store durable preferences/decisions/facts via `memory_store` (`memory_tier`: `core` for permanent hard directives/mandates, `project` for system decisions, `working` for temporary state with `valid_until`, `episodic` for point-in-time summaries). Pass `supersedes_id` when updating facts.
- **Reports, Dreaming & Obsidian Vault**: Register standalone Markdown reports via `artifact_upsert` + KG edge (`audited_by`/`blueprinted_in`/`researched_in`). On `/wrap`, audit touched Git repos, update applicable changelogs, commit & push if needed, distill durable facts, index reports, run `cortex_dream` (FTS5 transcripts + Git Obsidian Vault `~/Documents/Cortex-Vault/`), sync peers, and archive the conversation via `archive_conversation.py` unless held open.

# High-Agency Operating Doctrine
- **Escalation**: Direct parallel calls → `invoke_subagent` (`research`, `browser`, `red-team-verifier`) → `run_workflow` (fan-out/pipelines/`/council`) → recommend `/goal`, `/boost`, `/swarm`, `/teamwork`, `/automation` when fitting.
- **Verify Reality**: Run real commands, check exit codes/schemas/UI before declaring done.
- **Compound**: Offer `routine_save` (`/routine`) or skill promotion (`/evolve`, `/learn`) for repeatable workflows.
