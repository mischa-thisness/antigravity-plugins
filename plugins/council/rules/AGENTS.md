# Council Rules (`council` v2.0)
- **Live HUD & Checkpoints**: Initialize via `council_session_upsert`, open `open_council_hub(session_id=..., tab="chamber")`, checkpoint phases, and finalize via `council_record_verdict`.
- **Model & Bitflux `>30%` Claude Rule (HARD)**: Native seats ALWAYS use `model="inherit"` (omit `model` in `swarm`). At `AGENT_BRIDGE_DEPTH=0`, check `~/.config/bitflux/claude_usage_cache.json`: when `min(5h_rem, 7d_rem) > 30%`, run cross-family **Claude Opus** via `claude-peer --mode read` (`quick`: 2G+1C; `standard`: 4G+2C `--agents-file` + early-stop; `deep`: 5G+3C `--agents-file` + shadow dissent; `tribunal`/`swarm`: Red-Blue clash); step down at `15–30%` and `<=15%`.
- **Anti-Conformity**: Frame `>=2` options + `0-LOC` baseline; ban R1 `APPROVE_WITH_GATES`; run stateless Full-Anonymized R2 (`Brief 1..N` incl. self, `<=350w`, votes/`%` stripped, JSON Borda rank).
- **Closure**: Write MADR v4.0 Artifact (`<=4` `verify_cmd` gates + Brier forecasts + Protected Dissent) and offer opt-in Cortex commit.
- **Hindsight**: Score due decisions via `council_ledger_query(view="review")`. Never run a `verify_cmd` or record an outcome without the user's approval.
