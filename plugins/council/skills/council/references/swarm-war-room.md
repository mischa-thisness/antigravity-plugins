# Tier 4 — Swarm War Room & Cross-Family Empirical Spike Protocol

Use this protocol when the user requests a **Swarm Council / War Room** (`tier=swarm`, `/council swarm ...`, or `/swarm` + `/council`) for **Type 1 irreversible decisions**, live interactive human steering, or engineering clashes where **compiled empirical PoC benchmarks** beat theoretical debate.

This skill explicitly authorizes invoking the native `swarm` tool when Tier 4 is selected.

## Hard Model & 1-Hop Bridge Policy
- **Native Swarm Workers:** ALWAYS omit the `model` parameter in `swarm(action="add", ...)` so every worker inherits the user's selected model.
- **Cross-Family Claude Opus Red-Team (`AGENT_BRIDGE_DEPTH == 0`):** When Bitflux `min(5h_rem, 7d_rem) > 30%`, pair the Swarm board with a parallel 1-hop `claude-peer` Red-Team chamber (`claude-falsifier` + `claude-code-surgeon` via `--agents-file`), and optionally run an isolated git-worktree benchmark spike via `claude-peer run --mode edit --allow-bash "pytest *"` (cleaning up via `claude-peer cleanup <job>` after harvesting metrics; delegates never push).

## War Room Execution Sequence

### 1. Initialize Ledger, HUD & Swarm Title
1. Compute roster via `council_lib.plan_bicameral_roster(tier="swarm", ...)`.
2. Call `council_session_upsert(tier="swarm", engine="hybrid", topology="tribunal", phase="phase0_evidence", model_policy="inherit", seats=[...])`.
3. Call `open_council_hub(session_id=<id>, tab="chamber")` and `swarm(action="title", title="Council: <Short Decision Title>")`.

### 2. Phase 0 Multi-Option Evidence Pack
Hydrate `DR-*` Deep Research claims, Cortex recall, and primary repo facts; frame `>= 2` concrete options + `0-LOC / Status Quo` baseline; checkpoint `council_session_upsert(session_id=<id>, phase="round1_blind", evidence=[...])`.

### 3. Parallel Blind Round 1 + Empirical Spike Worker
1. Spawn native counselors (`architect`, `operator`, `contrarian`, `auditor`, `advocate`, + 0–2 specialists) via `swarm(action="add", workspace="inherit", ...)` with the shared Phase 0 Evidence Pack. Require directional R1 commitments (`APPROVE_WITH_GATES` banned in R1, `<= 350` words).
2. In parallel at the Coordinator level (when `AGENT_BRIDGE_DEPTH == 0` and Bitflux `> 30%`), launch the `claude-peer --mode read --agents-file` Red-Team Chamber (`claude-falsifier`, `claude-code-surgeon`).
3. **Empirical Benchmark Spike (when a critical fault line hinges on unmeasured latency, binary size, memory, or compile viability):** Spawn ONE dedicated spike worker (`operator-spike` with `workspace="share"`, or `claude-peer run --mode edit`) to build and measure a concrete micro-benchmark rather than debating unverified guesses.

### 4. Co-STORM Moderation & Stateless Cross-Examination
1. Checkpoint R1 positions into `council_session_upsert(session_id=<id>, phase="round2_crossexam", seats=[...])` and post anonymized `Brief 1..N` + Co-STORM uncited-evidence Crux Questions + Empirical Spike numbers onto the board.
2. Require every seat to rank `Brief 1..N` (`brief_ranking`), deliver its sharpest evidence-backed attack, state any `EV-*`/benchmark-driven stance update, and specify its falsifiable flip condition.

### 5. Trajectory Arbitration, Cleanup & Opt-In Cortex Closure
1. Synthesize the ruling as Lead Arbiter (`phase="arbiter_synthesis"`), preserving any unrefuted objection in **Protected Minority Dissent**, emitting `<= 4` executable `verify_cmd` gates and `1–3` binary Brier forecasts.
2. Write `<Artifact Directory Path>/council_<slug>.md` (MADR v4.0), call `council_record_verdict(...)`, and refresh `open_council_hub`.
3. Retire all Swarm workers via `swarm(action="kill", name=...)` and clean up any `claude-peer` edit worktree (`claude-peer cleanup <job>`).
4. Present the ruling concisely and **explicitly offer opt-in Cortex Memory logging**.
