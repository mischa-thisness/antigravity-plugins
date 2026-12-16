---
name: council
description: >-
  Convene an adversarial Executive Council (5 core seats + 0-2 dynamic specialists, Blind R1 ->
  Empirical Tie-Breaker -> Anonymized Cross-Exam R2 -> Lead Arbiter) with Deep Research grounding,
  optional Swarm War Room mode, live tactical Decision Ledger UI, Markdown Decision Artifact, and
  opt-in Cortex Memory logging. Use for high-stakes architecture, product, strategy, investment,
  legal/privacy, or engineering decisions.
---

# Executive Council & Decision Ledger (`/council`)

Surpass single-model blind spots by orchestrating evidence-first, multi-round adversarial deliberation backed by a live tactical Decision Ledger HUD (`council_ledger` MCP).

## Non-Negotiable Invariants

1. **Model Discipline (HARD):** Always run every counselor, empirical tie-breaker, researcher, and Lead Arbiter on the user's selected model (`model="inherit"` in `run_workflow`; omit `model` in `swarm`). Never silently downgrade or swap models unless the user explicitly asks.
2. **Live Tactical HUD on Every Run:** Immediately initialize a session via `council_session_upsert` and call `open_council_hub(session_id=..., tab="chamber")` so the Decision Ledger side pane opens live. Refresh it as phases complete and after recording the final verdict via `council_record_verdict`. *(All `council_ledger` tools are lazy MCP tools — invoke via `call_mcp_tool(ServerName="council_ledger", ...)`, reading schema JSON under `~/.gemini/antigravity/mcp/council_ledger/` first if needed.)*
3. **Evidence Before Rhetoric:** Never debate guesses. Build a shared Phase 0 Evidence Dossier before Round 1.
4. **Decision Artifact + Opt-In Cortex Closure:** For Tier 2 and Tier 3 verdicts, always write a Markdown Decision Artifact to `<Artifact Directory Path>/council_<slug>.md` (`UserFacing=True`, `RequestFeedback=False`), link its `artifact_path` in `council_record_verdict`, and **prompt/offer** the user to commit the final decision to Cortex Memory (never silently call `memory_store` without user confirmation).

## Tier Selection

Select the tier from explicit flags (`tier=quick|deep|swarm`, `deep_research=on|off`, `specialists=...`) or infer from decision stakes:

| Tier | When to Use | Engine | Roster & Flow |
| :--- | :--- | :--- | :--- |
| **Tier 1 · Quick** | Reversible Type 2 choices, single-file/rule/hook audits | `run_workflow` | 3 core seats (`architect`, `operator`, `contrarian`) · Blind R1 → Arbiter |
| **Tier 2 · Deep** *(default)* | Architecture, specs, investments, strategy, cross-repo plans | `deep-research` + `run_workflow` | **5 core seats** (`architect`, `operator`, `contrarian`, `auditor`, `advocate`) + **0–2 specialists** · Phase 0 Evidence → Blind R1 → Empirical Tie-Breaker → Anonymized Cross-Exam R2 → Arbiter + Decision Artifact |
| **Tier 3 · Swarm War Room** | Irreversible Type 1 doors, ambiguous multi-domain bets, live PoC spikes | `deep-research` + `swarm` | 5 core + 0–2 specialists on live shared message board · Peer `@mention` cross-exam · Optional `workspace="share"` PoC spikes · Human-in-the-loop steering |

Read detailed references as needed:
- Counselor mandates & specialist selection rules: [references/roster.md](./references/roster.md)
- Decision rubrics, Door taxonomy & Artifact template: [references/rubrics.md](./references/rubrics.md)
- Tier 3 Swarm War Room protocol: [references/swarm-war-room.md](./references/swarm-war-room.md)

---

## Execution Protocol

### Step 0 — Convene Session & Open Live Tactical HUD
1. Pick the tier and seat roster (`5 core` + `0–2` domain specialists from `capital`, `statutory`, `security`, `scientific`, `strategist`).
2. Call `council_session_upsert` with `title`, `question`, `tier`, `phase="phase0_evidence"`, `model_policy="inherit"`, and initialized `seats: [{"seat_key": ..., "status": "pending"}, ...]`.
3. Immediately call `open_council_hub(session_id=<id>, tab="chamber")` so the tactical HUD opens in the side pane.

### Step 1 — Phase 0: Shared Evidence Dossier (Local + Cortex + Deep Research)
Build a verified ground-truth Fact Pack before Round 1 starts:
1. **Internal Grounding:** Query `cortex_recall` for prior decisions/mandates and read key local files/configs relevant to the question.
2. **External Deep Research (when the decision touches external tech, pricing, markets, science, or law):** Read and apply the `deep-research` skill (subscription-only parallel `research`/`browser` subagents; zero external paid APIs) to gather primary-source facts, exact numbers, dates, and unresolved conflicts.
3. Persist verified items into the session via `council_session_upsert(session_id=<id>, phase="round1_blind", evidence=[...])` and refresh `open_council_hub(session_id=<id>, tab="chamber")`.

### Step 2 — Run the Adversarial Council

- **For Tier 1 (Quick) & Tier 2 (Deep) — Execute via `run_workflow`:**
  Load `run-workflow` if not yet read, then execute the reusable workflow engine [scripts/council_lib.py](./scripts/council_lib.py) via `run_workflow`:

  ```python
  import importlib.util, json
  spec = importlib.util.spec_from_file_location("council_lib", args["lib_path"])
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  result = await mod.execute_council(args, agent=agent, parallel=parallel, phase=phase, log=log)
  print("=== COUNCIL_RESULT_JSON ===")
  print(json.dumps(result, ensure_ascii=False))
  ```

  Pass `Args`:
  - `lib_path`: absolute path to `council_lib.py` inside this installed plugin directory
  - `question`: user's full decision framing
  - `context`: concise Phase 0 Evidence Dossier
  - `tier`: `"quick"` or `"deep"`
  - `seats`: list of seat keys (e.g. `["architect", "operator", "contrarian", "auditor", "advocate", "security"]`)
  - `enable_tie_breaker`: `true` for Tier 2, `false` for Tier 1

- **For Tier 3 (Swarm War Room):** Follow [references/swarm-war-room.md](./references/swarm-war-room.md).

### Step 3 — Persist Verdict, Write Artifact & Refresh HUD
1. Parse the structured `verdict`, `seats`, and `tie_breaker_evidence` returned from Step 2.
2. **Write Markdown Decision Artifact (Tier 2 & Tier 3):** Save `verdict["decision_artifact_md"]` to `<Artifact Directory Path>/council_<slug>.md` with `ArtifactMetadata(UserFacing=True, RequestFeedback=False, Summary=...)`.
3. **Commit to Decision Ledger:** Call `council_record_verdict(...)` with `session_id`, `verdict_headline`, `verdict_stance`, `confidence`, `consensus_ratio`, `door_type`, `runner_up_steelman`, `execution_plan_md`, `artifact_path`, `review_date`, `tags`, `seats`, `evidence` (tie-breaker facts), `fault_lines`, and `kill_criteria`.
4. **Live-Update Tactical HUD:** Call `open_council_hub(session_id=<id>, tab="chamber")` so the side pane displays the completed confidence gauge, belief-delta seat topology, fault-line matrix, and armed pre-mortem gates.

### Step 4 — Present Verdict & Offer Cortex Memory Commit
- In chat, deliver a crisp executive summary pointing to the Decision Artifact (do not duplicate the entire artifact word-for-word), highlighting the bottom-line ruling, Door Type, R1→R2 belief shifts, top kill criteria, and any decisions needing user input.
- **Explicitly offer to log this decision to Cortex Memory** (or note that the user can click **`Commit Decision to Cortex Memory`** directly inside the Decision Ledger HUD). Only once the user confirms:
  1. Call `memory_store(category="decision", memory_tier="project", importance=4, ...)`
  2. Call `artifact_upsert(file_path=<artifact_path>, doc_type="decision", ...)` if an artifact was written
  3. Call `council_decision_update(session_id=<id>, cortex_logged=True, cortex_memory_id=<stored_id>, cortex_memory_uuid=<uuid>)` and refresh `open_council_hub`.
  4. **Opt-In Sanitized Revisit Bridge (`type1_irreversible` or `hybrid` verdicts with a `review_date` only):** Offer to project a strictly sanitized Cortex Standing Intent (`intent_manage(action="add")`) containing ONLY `session_id`, a user-reviewed headline (`<=120` chars), `door_type`, and `review_date` — NEVER paste raw Phase 0 research prose or uncurated `kill_criteria` text into a Standing Intent.
