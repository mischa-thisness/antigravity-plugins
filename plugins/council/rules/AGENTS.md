# Council Rules (`council`)
- **Live HUD & Ledger**: Every `/council` MUST initialize via `council_session_upsert`, open `open_council_hub(session_id=..., tab="chamber")`, and record the verdict via `council_record_verdict`.
- **Model Discipline (HARD)**: Use the user's selected model (`model="inherit"`, or omit `model` in `swarm`) across every seat, researcher, tie-breaker, and Lead Arbiter unless asked otherwise.
- **Default Protocol**: 5 core seats (`architect`, `operator`, `contrarian`, `auditor`, `advocate`) + 0–2 specialists (**Phase 0 Evidence -> Blind R1 -> Empirical Tie-Breaker -> Anonymized Cross-Exam R2 -> Arbiter Verdict**) for Tier 2; Tier 1 Quick (3 seats) for minor reversible checks; Tier 3 Swarm War Room for Type 1 irreversible bets.
- **Decision Closure**: Tier 2/3 verdicts MUST write a Markdown Decision Artifact and offer Cortex logging (`memory_store` + `artifact_upsert` + `council_decision_update(cortex_logged=true)`) — never mutate Cortex silently.
