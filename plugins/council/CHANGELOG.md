# Changelog

All notable changes to **Executive Council & Decision Ledger (`council`)** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.1.0] — 2026-12-23

### Added
- **Hindsight Scoring (`scripts/council_db.py`, `scripts/council_mcp.py`):** Rulings can be scored `right`, `mixed`, `wrong`, or `unclear` through `council_decision_update(outcome_verdict=...)`. The new track record compares stated confidence with actual success and scores each seat's vote. `adopted_option` makes `OPTION_A`/`OPTION_B` votes scoreable under an `APPROVE`-style ruling, and `forecast_void` closes a forecast nobody can answer.
- **Review Queue (`council_ledger_query(view="review")`):** Lists decisions whose revisit date or forecast deadline has passed, including reversed and superseded ones, with their due forecasts and gates.
- **Weekly Reminder (`hooks.json`, `scripts/review_reminder.py`):** A `SessionStart` hook that mentions due reviews at most once every 7 days. It passes only a count to the model.
- **Dashboard (`scripts/council_ui.html`):** "Was the Council Right?" card, per-seat right calls and vote Brier score, ruling score buttons, and a "Can't tell" forecast state.
- **Command Provenance (Schema v4):** `kill_criteria.verify_cmd_host` records which machine wrote each `verify_cmd`. Commands that arrive by sync are never labelled as local.

### Changed
- "Verify Gate" and "Verify All" now ask the agent to show each command and wait for approval before running it.
- The revisit count includes decisions with an unanswered forecast past its deadline, and leaves out decisions already scored since their revisit date.
- A forecast's prediction is frozen once it has an outcome, and a scored ruling can no longer be re-recorded.

### Fixed
- Updating a gate or forecast that does not exist now returns an error instead of silently doing nothing.
- Snoozing or marking a reversed or superseded decision reviewed no longer changes its status back to decided.

## [2.0.0] — 2026-12-22

### Added
- **4-Tier Taxonomy, 4 Deliberation Topologies & Bicameral Quota Router (`skills/council/SKILL.md`, `skills/council/scripts/council_lib.py`, `skills/council/references/claude-seats.md`):** Separated `quick` (`triad_vote`, 1 blind round), `standard` (default with DISSENT adaptive early-stopping), `deep` (auto-hydrated `deep-research` `DR-*` dossiers + cross-family Gemini & Claude Opus Two-House deliberation + Shadow Dissent check), and `swarm` (War Room + empirical worktree benchmark spike) across `roundtable`, `tribunal`, `delphi`, and `two_house` topologies, with local zero-network Bitflux `5h`/`7d` `> 30%` remaining-quota routing (`inspect_bitflux_claude_quota`, `plan_bicameral_roster`) and dual `1`-seat stateless / `--agents-file` payload builders.
- **Stateless Full Response Anonymization, Co-STORM Moderator & JSON Borda Peer Matrix (`skills/council/scripts/council_lib.py`):** Round 2 now shuffles all `N` Round-1 arguments (including `self`) per evaluator as `Brief 1..N` (`<= 350` words each) with categorical vote headers, `%` scores, and seat titles stripped (`build_stateless_r2_packet`), prepends deterministic uncited Phase 0 `EV-*` counter-evidence & Crux Questions (`extract_costorm_cruxes`), and computes peer-only `[0.000, 1.000]` Borda quality scores (`compute_borda_scores`).
- **SQLite Schema v3, Deep Research Auto-Hydration, Executable Gates & Brier Forecasts (`scripts/council_db.py`, `scripts/council_mcp.py`):** Added `sessions.topology`, `sessions.research_session_ids_json` (with pure-local `~/.config/deep-research/ledger.db` claim/conflict hydration and bidirectional `council_session_id` writeback), `sessions.minority_dissent_md`, `sessions.moderator_cruxes_json`, `seats.model_family`, `seats.borda_score`, `seats.r1_conf_low/high`, `seats.r2_conf_low/high`, `seats.r2_rankings_json`, `kill_criteria.verify_cmd`, a new `forecasts` table for longitudinal Brier scoring, stale-session auto-recovery (`--recover-stale`), and pure-local `--export-snapshot` / `--merge-snapshot` CLI hooks.
- **Council HUD v2.0 (`scripts/council_ui.html`):** Added `GEMINI` / `CLAUDE` model-family badges, diamond/circle bicameral SVG radar nodes, Protected Minority Dissent card, Borda peer-ranking matrix, Co-STORM crux strip, 1-click `Verify Gate` / `Verify All Executable Gates` chat dispatch, interactive binary Brier forecast scoring (`YES (1)` / `NO (0)`), 5-bin Brier reliability table, and an automatic Conformity-Inflation warning monitor.

### Changed
- **Prompt Hardening & Anti-Conformity Firewall (`skills/council/scripts/council_lib.py`, `skills/council/references/*`):** Banned `APPROVE_WITH_GATES` in Round 1, quarantined `hybrid` door classifications unless `irreversible_boundary` is explicitly named, replaced theatrical roleplay with orthogonal epistemic audit checklists + reference-class base rates + asymmetric scoring rules in prompt-cache-optimal prefix order (`Shared Charter -> Phase 0 Dossier -> Seat Lens Last`), and wrapped seat execution in per-seat `try/except` partial-quorum isolation.
- **Honest Calibration Metrics (`scripts/council_db.py`):** Split `stance_flip_pct` (true categorical R1→R2 stance changes) from `mean_confidence_inflation` and `unchanged_stance_inflation`, while retaining `belief_shift_pct` for backward compatibility.
- **Turn-1 Context-Budget Slimming & OLED Visual Polish (`mcp_config.json`, `rules/AGENTS.md`, `assets/`):** Kept lazy MCP tool loading and archived subagent references under `skills/council/references/personas/` (`model: inherit`) so Turn-0 token injection stays minimal.

### Fixed
- **Cross-Agent Engine Provenance & Universal Artifact Confinement (`scripts/council_db.py`, `scripts/council_mcp.py`):** Expanded `VALID_ENGINES` with `"claude"` and `"bicameral"`, and updated `resolve_session_artifact_path()` to allow MCP workspace `<repo>/docs/council/` directories plus cross-OS basename resolution inside `~/Documents/Antigravity-Reports/<origin_host>/` without weakening path-traversal confinement.

## [1.0.0] — 2026-12-06

### Added
- **Dedicated Portable Executive Council Plugin (`plugins/council/`):** Standalone zero-dependency MIT plugin for macOS, Windows 11, and Linux with 5 core seats + 5 dynamic specialists, Phase 0 evidence grounding, SQLite WAL + FTS5 Decision Ledger MCP server (`council_ledger`), SEP-1865 MCP App UI (`ui://council/ledger.html`), write-boundary secret redaction, and isolated unit/JSON-RPC tests.
