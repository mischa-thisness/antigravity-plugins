# Tier 3 · Swarm Research Room Protocol (v3.0)

Use **Tier 3 (`tier=swarm`)** when an investigation spans multiple complex domains, requires live multi-repo reproduction spikes alongside web/academic research, or benefits from real-time peer interrogation and human-in-the-loop steering.

## Hard Guardrails

1. **Swarm Consent Rule:** Only invoke the `swarm` tool when the user explicitly requests `/swarm`, `tier=swarm`, or a Swarm Research Room (or an active swarm is already running).
2. **Model Discipline:** Omit the `model` parameter in `swarm(action="add", ...)` so every worker inherits the user's selected model unless explicitly asked otherwise.
3. **Subscription-Only & Host Browser Compliance:** Every worker stays strictly on native Antigravity tools (`search_web`, `scripts/primary_fetch.py`, host-sanctioned external CDP `:9223`, local repo/`gh`, free public scholarly APIs). Never use paid research APIs or disallowed built-in browser subagents.

## Execution Flow

1. **Initialize Ledger & Swarm Pane:**
   - Load `swarm_pane` first if coordinating an active `/swarm`.
   - Run Phase 0 `research_ledger_query(preflight_query=...)` + `cortex_recall`, call `research_session_upsert(..., tier="swarm", engine="swarm", phase="phase0_internal")`, and call `open_research_hub(session_id=<id>, tab="observatory")`.
2. **Spawn Specialized Workers (`swarm(action="add", ...)`):**
   - `scout-primary` (`workspace="inherit"`): Official docs, RFCs, primary specs via `primary_fetch.py page`.
   - `scout-repo` or `scout-academic` (`workspace="inherit"`): Direct source/OSV inspection or full-text LaTeXML/NCBI/OpenAlex retrieval.
   - `empirical` (`workspace="share"` when running PoC code/benchmarks): Deterministic reproduction scripts in scratch or Colab offload (`fetch_method="empirical_probe"`).
   - `skeptic` (`workspace="inherit"`): Dedicated counter-evidence, postmortem, retraction, and failure-mode hunter.
   - `auditor` (`workspace="inherit"`): Independent citation & anti-laundering verifier that runs `verify_evidence_pack()` and `@mentions` scouts on snippet/orphan/k=1 fragilities.
3. **Live Peer Interrogation & Streaming HUD:**
   - Update `research_session_upsert(...)` between major milestones so the auto-polling Research Ledger HUD animates live.
4. **Land PoCs, Synthesize & Clean Up:**
   - Capture outputs from `workspace="share"` workers before calling `swarm(action="kill", ...)`.
   - Emit the profile-matched Markdown Research Artifact, commit via `research_record_dossier(..., enforce_grade_ceiling=True)`, refresh `open_research_hub`, and offer opt-in Cortex Memory/KG commit or `/council` escalation.
