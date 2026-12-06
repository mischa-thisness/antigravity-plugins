# Tier 3 — Swarm War Room Council Protocol

Use this protocol when the user explicitly requests a **Swarm Council / War Room** (`tier=swarm`, `/council swarm ...`, or `/swarm` + `/council`) for high-stakes **Type 1 irreversible decisions**, live interactive steering, or engineering decisions that benefit from **empirical PoC spikes in isolated worktrees**.

This skill explicitly authorizes invoking the native `swarm` tool when Tier 3 is selected.

## Hard Model Policy
- **ALWAYS omit the `model` parameter** when calling `swarm(action="add", ...)` so every counselor inherits the user's selected model (Neon Extra High). Never switch or downgrade a counselor's model unless the user explicitly asks.

## War Room Execution Sequence

### 1. Initialize Ledger, HUD & Swarm Title
1. Call `council_session_upsert(tier="swarm", engine="swarm", phase="phase0_evidence", model_policy="inherit", seats=[...])`.
2. Call `open_council_hub(session_id=<id>, tab="chamber")` so the tactical Decision Ledger opens live alongside the Swarm board.
3. Call `swarm(action="title", title="Council: <Short Decision Title>")`.

### 2. Phase 0 Shared Evidence Pack
Gather local context + Cortex recall + parallel `deep-research` subagents (when external facts matter). Record items with `council_session_upsert(session_id=<id>, phase="round1_blind", evidence=[...])`.

### 3. Spawn Counselors on the Shared Board
Spawn the 5 core seats (plus 0–2 specialists as needed) via `swarm(action="add", ...)`:
- Roster names: `architect`, `operator`, `contrarian`, `auditor`, `advocate` (plus optional `capital`, `statutory`, `security`, `scientific`, `strategist`).
- **Workspace mode:**
  - Read-only analytical counselors use default `workspace="inherit"` and are strictly instructed NOT to edit files.
  - **Optional Empirical PoC Spike:** If a major engineering fault line hinges on an unmeasured benchmark or prototype, spawn ONE dedicated spike worker (e.g., `operator-spike` or `architect-spike`) with `workspace="share"` (isolated working copy) to build and measure a concrete benchmark rather than arguing theory!
- **Round 1 Blindness Directive:** In each counselor's initial `brief`, include the full Phase 0 Evidence Pack and instruct them to post their independent Round 1 stance, confidence (`0-100`), assumptions, and 6-month pre-mortem FIRST before reading or debating peers.

### 4. Round 2 Live Cross-Examination & Mid-Debate Fact-Checking
1. Once Round 1 briefs land on the board, update `council_session_upsert(session_id=<id>, phase="round2_crossexam", seats=[...])` and refresh `open_council_hub`.
2. Direct counselors on the board to `@mention` the peer whose premise they consider weakest, demand answers to empirical gaps, and explicitly state:
   - What changed their mind (or why nothing did),
   - Their updated stance & confidence (`0-100`),
   - Their falsifiable flip condition.
3. If an empirical dispute emerges, either verify it directly as Coordinator or let `@auditor` spawn a read-only research helper (`swarm add`) to settle the fact with primary sources.
4. Welcome any live user interjections on the board and propagate new constraints immediately.

### 5. Chair Arbitration, Cleanup & Closure
1. Update `council_session_upsert(session_id=<id>, phase="arbiter_synthesis")`.
2. As **Lead Arbiter (Chair)**, synthesize the full board deliberation into the structured Decision Record (Verdict, Confidence, Consensus Ratio, Door Type, Fault Lines, Runner-Up Steelman, Kill Criteria, Execution Plan, Review Date).
3. Write the Markdown Decision Artifact to `<Artifact Directory Path>/council_<slug>.md`.
4. Commit the full structured verdict via `council_record_verdict(...)` and live-update the HUD via `open_council_hub(session_id=<id>, tab="chamber")`.
5. Cleanly retire finished workers via `swarm(action="kill", name=...)` (first confirming whether any `workspace="share"` PoC spike should be discarded or kept).
6. Deliver a crisp summary pointing to the Artifact and **explicitly offer to commit the final decision into Cortex Memory**.
