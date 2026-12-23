---
name: deep-research
description: >-
  Conduct subscription-only multi-agent Deep Research v3.5 (Quick, Deep, Swarm) with zero-key
  primary fetching, Quote-Drift Microscope & 1-hop OpenAlex lineage collapse, exact GRIM/GRIMMER
  & SPDX probes, pre-registered SmoothECE/Brier calibration, Lateral Isomorphism Scout, 0-token
  Epistemic Watchtower, optional Claude blind review, 5 profiles, and a live Evidence Ledger HUD.
  Use for broad surveys, technical/repo due diligence, academic literature reviews, or exhaustive
  comparisons. Do not use for trivial single-fact lookups.
license: MIT
---

# Deep Research & Evidence Ledger v3.5 (`/deep-research`)

Orchestrate rigorous, evidence-first multi-agent investigations backed by a live-streaming tactical **Research Ledger HUD** (`deep-research_ledger` MCP) — **100% Antigravity subscription-only** with zero paid external APIs and zero pip dependencies.

## Non-Negotiable Invariants

1. **Subscription-Only (HARD):** Never route research through paid APIs (`gemini-api`, `tavily`, `GEMINI_API_KEY`, or paid search keys). Use native Antigravity tools (`search_web`, `scripts/primary_fetch.py`, host-sanctioned external CDP browser, local `read_file`/`run_command`, `gh`, free public scholarly APIs, and `cortex_recall`).
2. **Model Discipline (HARD):** Always run every planner, scout, empirical falsifier, skeptic, citation auditor, and research editor on the user's selected model (`model="inherit"` in `run_workflow`; omit `model` in `swarm`) unless the user explicitly asks for another model. *(Optional Cross-Family Blind Review via `claude-peer --mode read` runs strictly read-only on `exhaustive` Tier-2 runs when `AGENT_BRIDGE_DEPTH == 0` and Claude quota headroom `> 60%`, or when explicitly requested via `cross_model_audit=on`.)*
3. **Live-Streaming Tactical HUD:** Initialize every interactive run via `research_session_upsert` and call `open_research_hub(session_id=..., tab="observatory")`. `research_lib.py` streams phase/track checkpoints directly into `ledger.db`, and the HUD auto-polls every `3.5s` while `status="active"`. *(All `deep-research_ledger` tools are lazy MCP tools — invoke via `call_mcp_tool(ServerName="deep-research_ledger", ...)`. Skip HUD opening only in headless CLI/Grok-Bot runs while still recording to SQLite.)*
4. **Prospective Deterministic Epistemic Firewall (CI-9–CI-14):** Never disguise `search_web` snippets as primary reads. Scouts invoke `scripts/primary_fetch.py` and `scripts/empirical_probes.py` (`stat-recheck` exact GRIM/GRIMMER, 3-layer fail-closed `license-firewall`, `bench-http`, `colab-dispatch`) synchronously inside Phase 1/2. `verify_evidence_pack()` enforces Quote-Drift Microscope (`QUOTE_DRIFT` clamp + non-mutating `±120`-char `MISSING_HEDGE` advisory), 1-hop OpenAlex lineage collapse (`S_IDF-BC >= 0.35`), snippet/laundering/retraction caps, `k=1` cut-vertex fragility, `claim_type='analogy'` isolation, and mode-aware grade ceilings (`A <= 92%`) prospectively on every new dossier. Pre-registered forecasts decouple unclamped `raw_probability` for proper SmoothECE/Brier calibration (CI-10), and `primary_fetch.py watch-check` runs the 0-token 3-lane Epistemic Watchtower (CI-14).
5. **Research Artifact + Opt-In Cortex Closure:** Write the final report to `<Artifact Directory Path>/deep_research_<slug>.md` (`UserFacing=True`, `RequestFeedback=False`), link `artifact_path` in `research_record_dossier`, and **offer** opt-in Cortex Memory + Knowledge Graph projection (never silently mutate Cortex during interactive chats).

## Adaptive Tiers, Modes & Output Profiles

Infer parameters from explicit flags (`tier=quick|deep|swarm`, `mode=web|repo|academic|hybrid`, `output_profile=decision|formal_spec|fact_check|literature_review|statutory`, `freshness=current|90d|all_time`, `cross_model_audit=auto|on|off`, `creative=auto|on|off`, `refresh=<DR-ID>`) or task scope:

| Tier | When to Use | Engine | Pipeline (`<= 5` LLM Barriers) |
| :--- | :--- | :--- | :--- |
| **Tier 1 · Guarded Quick (`quick`)** | Gap follow-ups (`↻ Follow-Up Pass`), narrow technical/fact checks | `run_workflow` | Phase 0 Preflight → 2 parallel Scouts (`primary_fetch.py`) → deterministic `verify_evidence_pack()` (`<= B / 80%`) → fast Synthesis |
| **Tier 2 · Deep Investigation (`deep`)** *(default)* | Broad surveys, architectural/vendor due diligence, repo/formal audits, literature reviews, `/council` Phase 0 | `run_workflow` | Phase 0 `claims_fts`/Poison-Well Preflight → Perspective Planner → 3–4 Stateless Scouts (incl. optional `empirical` track) → **Parallel `[Disconfirmation Skeptic + Conditional Gap/Empirical Scout]`** → Deterministic Firewall + **Lossless Delta-Patch Auditor** (+ auto Claude Blind Review on `exhaustive`) → Profile-Aware Editor + Python Citation Linter |
| **Tier 3 · Swarm Research Room (`swarm`)** | Massive multi-domain investigations, live multi-repo PoCs, interactive steering | `swarm` | Shared board scouts + Empirical + Skeptic + Auditor peer `@mention` cross-exam + `workspace="share"` repro spikes |

Read detailed references as needed:
- Synchronous zero-key `primary_fetch.py` & isolated CDP ladder: [references/tool-routing.md](./references/tool-routing.md)
- Prospective epistemic firewall, `k=1` fragility & proper-scoring rubric: [references/evidence-rubric.md](./references/evidence-rubric.md)
- Five domain-adaptive dossier templates (`output_profile`): [references/output-profiles.md](./references/output-profiles.md)
- Tier 3 Swarm Research Room protocol: [references/swarm-research-room.md](./references/swarm-research-room.md)

---

## Execution Protocol

### Step 0 — Orient, Cross-Dossier Preflight & Open Live HUD
1. Clarify scope **only** if genuinely ambiguous; otherwise pick the strongest tier/mode/profile and state assumptions in one line.
2. Check **Cortex 2.0** (`cortex_recall`) AND call `research_ledger_query(preflight_query=<topic>, workspace=<ws>)` to surface verified prior claims, Poison-Well tombstones (previously refuted/laundered traps), matching open gaps, and optional Lane 0.5 `x_research.db` leads.
3. Call `research_session_upsert` with `title`, `question`, `tier`, `mode`, `output_profile`, `phase="phase0_internal"`, `model_policy="inherit"`, `conversation_id`, and `as_of_date`.
4. In interactive sessions, immediately call `open_research_hub(session_id=<id>, tab="observatory")` so the side pane opens live and tracks checkpoints automatically.

### Step 1 — Run the `<= 5`-Barrier Stateless Markovian Pipeline
- **For Tier 1 (`quick`) & Tier 2 (`deep`) — Execute via `run_workflow`:**
  Load `run-workflow` if not yet read, then execute [scripts/research_lib.py](./scripts/research_lib.py) via `run_workflow`:

  ```python
  import importlib.util, json
  spec = importlib.util.spec_from_file_location("research_lib", args["lib_path"])
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  result = await mod.execute_research(args, agent=agent, parallel=parallel, phase=phase, log=log)
  print("=== RESEARCH_RESULT_JSON ===")
  print(json.dumps(result, ensure_ascii=False))
  ```

  Pass `Args`:
  - `lib_path`: absolute path to `research_lib.py` inside this installed plugin directory
  - `session_id`: the `DR-...` session ID from Step 0 (enables automatic live `ledger.db` phase checkpointing!)
  - `question`: user's full research question and constraints
  - `internal_context`: concise Phase 0 Cortex + local repo grounding (`research_lib.py` auto-appends `preflight_grounding()` priors/tombstones)
  - `tier`: `"quick"` or `"deep"`
  - `mode`: `"web"`, `"repo"`, `"academic"`, or `"hybrid"`
  - `output_profile`: `"decision"` (default), `"formal_spec"`, `"fact_check"`, `"literature_review"`, or `"statutory"`
  - `freshness`: `"current"`, `"90d"`, or `"all_time"`
  - `cross_model_audit`: `"auto"` (default: auto-enables `claude-peer --mode read` on `exhaustive` Tier-2 when Claude headroom `> 60%`), `"on"`, or `"off"`
  - `creative`: `"auto"` (default: enables Barrier-2 Lateral Isomorphism Scout on `exhaustive` Tier-2, strictly `claim_type="analogy"`), `"on"`, or `"off"`
  - `refresh_session_id`: optional prior `DR-...` ID for Delta-Refresh runs (links `parent_session_id` for CI-11 side-by-side Diff)
  - `as_of_date`: today's ISO date (`YYYY-MM-DD`)

- **For Tier 3 (`swarm`):** Follow [references/swarm-research-room.md](./references/swarm-research-room.md).
- **Fallback (if `run_workflow` is unavailable):** Run the same stateless phases via concurrent `invoke_subagent` calls (`self` / `research` using `references/personas/` + `primary_fetch.py`).

### Step 2 — Write Research Artifact, Record Dossier & Refresh HUD
1. Parse the structured `result` returned from Step 1.
2. **Write Markdown Research Artifact:** Save `result["report_artifact_md"]` to `<Artifact Directory Path>/deep_research_<slug>.md` with `ArtifactMetadata(UserFacing=True, RequestFeedback=False, Summary=...)`.
3. **Commit to Research Ledger:** Call `research_record_dossier(...)` with `session_id`, `title`, `executive_summary`, `evidence_grade`, `confidence`, `as_of_date`, `artifact_path`, `output_profile`, `tags`, `hypotheses`, `kg_candidates`, `audit_metrics`, `enforce_grade_ceiling=True`, `tracks`, `sources`, `claims`, `conflicts`, and `gaps`.
4. **Live-Update Tactical HUD:** Call `open_research_hub(session_id=<id>, tab="observatory")`.

### Step 3 — Deliver Crisp Summary & Opt-In Handoffs
- Keep chat output concise (never duplicate the full artifact): state the 2-sentence verdict, Evidence Grade & Primary-Source Ratio, any caught laundering flags / cross-model splits / `k=1` fragilities / open gaps, and link the artifact.
- Offer opt-in next actions:
  1. **Commit to Cortex Memory & Knowledge Graph:** Once confirmed, call `artifact_upsert`, optional `memory_store` + `kg_upsert_relation` on approved `kg_candidates`, and `research_dossier_update(session_id=<id>, cortex_logged=True, cortex_memory_id=<id>, cortex_memory_uuid=<uuid>)`.
  2. **Escalate to `/council`:** Export Phase-0 pack via `research_dossier_update(action="export_council_pack", session_id=<id>)` and feed directly into `/council` without duplicating research.
