# Tier 3 · Swarm Research Room Protocol

Use **Tier 3 (`tier=swarm`)** when an investigation spans multiple complex domains, requires live empirical benchmarks or code reproduction spikes alongside web/academic research, or benefits from real-time peer interrogation and human-in-the-loop steering.

## Hard Guardrails

1. **Swarm Consent Rule:** Only invoke the `swarm` tool when the user explicitly requests `/swarm`, `tier=swarm`, or a Swarm Research Room (or an active swarm is already running).
2. **Model Discipline:** Omit the `model` parameter in `swarm(action="add", ...)` so every worker inherits the user's selected model unless explicitly asked otherwise.
3. **Subscription-Only:** Every worker stays strictly on native Antigravity tools (`search_web`, `browser`, local repo/`gh`, free public scholarly APIs).

## Execution Flow

1. **Initialize Ledger & Swarm Pane:**
   - Load the `swarm_pane` skill first if coordinating an active `/swarm`.
   - Call `research_session_upsert(..., tier="swarm", engine="swarm", phase="phase0_internal")` and `open_research_hub(session_id=<id>, tab="observatory")`.
   - Run Phase 0 Cortex + local check and publish the shared Grounding Brief in each worker's assignment.
2. **Spawn Specialized Workers (`swarm(action="add", ...)`):**
   - `scout-primary` (`workspace="inherit"`): Official docs, RFCs, primary specs, exact metrics.
   - `scout-repo` or `scout-academic` (`workspace="inherit"` or `workspace="share"` if running empirical PoC benchmarks / git diffs).
   - `skeptic` (`workspace="inherit"`): Dedicated counter-evidence, postmortem, regression, and hidden-TCO hunter.
   - `auditor` (`workspace="inherit"`): Independent citation & anti-laundering verifier that `@mentions` scouts whenever a claim relies on snippets, stale dates, or secondary blogs.
3. **Live Peer Interrogation:**
   - Scouts post structured claims (verbatim quotes, URLs, `fetch_method`, dates) to the shared board.
   - `@skeptic` and `@auditor` challenge weak claims directly on the board; scouts must either produce primary verification or downgrade the claim.
   - Update `research_session_upsert(...)` between major milestones so the Research Ledger HUD tracks live progress.
4. **Land PoCs, Synthesize & Clean Up:**
   - Capture any empirical benchmark outputs from `workspace="share"` workers before calling `swarm(action="kill", ...)` on completed workers.
   - Emit the final Markdown Research Artifact, commit to `research_record_dossier(...)`, refresh `open_research_hub`, and offer opt-in Cortex Memory commit or `/council` escalation.
