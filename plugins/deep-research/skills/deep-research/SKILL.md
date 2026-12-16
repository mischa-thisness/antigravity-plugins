---
name: deep-research
description: >-
  Conduct subscription-only multi-agent Deep Research with 3 adaptive tiers (Quick, Deep, Swarm
  Research Room), primary-source tool routing (web, browser, repo/codebase, free academic APIs),
  mandatory disconfirmation skeptic & citation-laundering audit, Markdown Research Artifact, and
  a live Research Ledger MCP App HUD. Use for broad surveys, technical/repo due diligence, academic
  literature reviews, or exhaustive comparisons. Do not use for trivial single-fact lookups.
license: MIT
---

# Deep Research & Evidence Ledger (`/deep-research`)

Orchestrate rigorous, evidence-first multi-agent investigations backed by a live tactical **Research Ledger HUD** (`deep-research_ledger` MCP) — **100% Antigravity subscription-only** with zero paid external APIs.

## Non-Negotiable Invariants

1. **Subscription-Only (HARD):** Never route research through paid APIs (`gemini-api`, `tavily`, `GEMINI_API_KEY`, or paid search keys). Use native Antigravity tools (`search_web`, `browser`, local `read_file`/`run_command`, `gh`, free public academic APIs, and `cortex_recall`).
2. **Model Discipline (HARD):** Always run every planner, scout, skeptic, citation auditor, and research editor on the user's selected model (`model="inherit"` in `run_workflow`; omit `model` in `swarm`) unless the user explicitly asks for another model. *(Exception: built-in `browser` subagent follows its default `flash` policy unless requested otherwise.)*
3. **Live Tactical HUD on Every Interactive Run:** Immediately initialize a session via `research_session_upsert` and call `open_research_hub(session_id=..., tab="observatory")` so the Research Ledger side pane opens live. Refresh it as phases complete and after recording the final dossier via `research_record_dossier`. *(All `deep-research_ledger` tools are lazy MCP tools — invoke via `call_mcp_tool(ServerName="deep-research_ledger", ...)`, reading schema JSON under `~/.gemini/antigravity/mcp/deep-research_ledger/` first if needed. Skip HUD opening only in headless CLI/Grok-Bot background runs where no interactive UI exists, while still writing to the SQLite ledger!)*
4. **Primary-Source & Anti-Laundering Firewall:** Never treat `search_web` snippets as primary reads. Tag every source honestly (`fetch_method="search_snippet"` vs `primary_read` / `browser_read` / `repo_read` / `academic_api`), stamp `As of <YYYY-MM-DD>`, and run a mandatory Disconfirmation Skeptic + Citation Audit on Tier 2 and Tier 3 runs.
5. **Research Artifact + Opt-In Cortex Closure:** Write the final report to `<Artifact Directory Path>/deep_research_<slug>.md` (`UserFacing=True`, `RequestFeedback=False`), link `artifact_path` in `research_record_dossier`, and **offer** to commit the dossier into Cortex Memory (never silently mutate Cortex during interactive chats without user approval).

## Adaptive Tier & Mode Selection

Infer tier and mode from explicit flags (`tier=quick|deep|swarm`, `mode=web|repo|academic|hybrid`, `freshness=current|90d|all_time`, `browser_verify=on|off`) or task scope:

| Tier | When to Use | Engine | Pipeline |
| :--- | :--- | :--- | :--- |
| **Tier 1 · Rapid Brief (`quick`)** | Focused comparisons, narrow technical lookups, follow-up gap closure | `run_workflow` | Phase 0 Cortex check → 2 parallel scouts → crisp synthesis |
| **Tier 2 · Deep Investigation (`deep`)** *(default)* | Broad surveys, architectural/vendor due diligence, repo comparisons, literature reviews, `/council` Phase 0 | `run_workflow` (+ optional `browser` pass) | Phase 0 Internal/Cortex → 3–4 parallel scouts → **Disconfirmation Skeptic** → **Citation & Anti-Laundering Auditor** → Dossier Artifact + HUD |
| **Tier 3 · Swarm Research Room (`swarm`)** | Massive multi-domain investigations, live code+benchmark PoCs, high-uncertainty questions needing interactive steering | `swarm` | Shared board scouts + Skeptic + Auditor peer `@mention` cross-exam + optional `workspace="share"` empirical repro spikes |

| Mode | Primary Tool Lane |
| :--- | :--- |
| **`web`** | `search_web` discovery → `browser` full-page primary reads (official docs, specs, changelogs, filings) |
| **`repo`** | Direct source inspection via `read_file`, `git`, `gh api` / `gh repo clone` (exact paths, lines, commits) |
| **`academic`** | Free zero-key scholarly APIs: arXiv, OpenAlex, PubMed, Europe PMC, bioRxiv/medRxiv (DOIs, peer-review status) |
| **`hybrid`** *(default)* | Combines Cortex internal recall + local repo reads + primary web docs + scholarly APIs as needed |

Read detailed references as needed:
- Primary-source tool ladder (solving the `research` sandbox gap): [references/tool-routing.md](./references/tool-routing.md)
- Evidence grades (A–D), anti-laundering rules & Artifact template: [references/evidence-rubric.md](./references/evidence-rubric.md)
- Tier 3 Swarm Research Room protocol: [references/swarm-research-room.md](./references/swarm-research-room.md)

---

## Execution Protocol

### Step 0 — Orient, Initialize Ledger & Open Live HUD
1. Clarify scope **only** if genuinely ambiguous; otherwise pick the strongest tier/mode and state assumptions in one line.
2. Check **Cortex 2.0** first (`cortex_recall` / `artifact_search`) AND check `research_ledger_query(query=...)` to avoid re-researching already verified facts or missing local constraints.
3. Call `research_session_upsert` with `title`, `question`, `tier`, `mode`, `phase="phase0_internal"`, `model_policy="inherit"`, and `as_of_date` (today's ISO date).
4. In interactive sessions, immediately call `open_research_hub(session_id=<id>, tab="observatory")` so the Research Ledger HUD opens in the side pane.

### Step 1 — Run the Structured Multi-Agent Pipeline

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
  - `question`: user's full research question and constraints
  - `internal_context`: concise Phase 0 Cortex + local repo grounding
  - `tier`: `"quick"` or `"deep"`
  - `mode`: `"web"`, `"repo"`, `"academic"`, or `"hybrid"`
  - `freshness`: `"current"`, `"90d"`, or `"all_time"`
  - `as_of_date`: today's ISO date (`YYYY-MM-DD`)

  *(Optional Primary-Page Browser Escalation: if `result["browser_urls_needed"]` lists critical primary URLs that were snippet-only or JS-rendered and `browser_verify != "off"`, delegate a targeted `browser` subagent to read those exact primary URLs, verify quotes/numbers, and merge the verified facts into your final dossier before recording!)*

- **For Tier 3 (`swarm`):** Follow [references/swarm-research-room.md](./references/swarm-research-room.md).
- **Fallback (if `run_workflow` is unavailable):** Execute the same 4-phase structure using concurrent `invoke_subagent` calls (`self` / `research` / `browser` using the role mandates in `references/personas/`) with strict 8–12 search budgets and cancel stalled stragglers cleanly.

### Step 2 — Write Research Artifact, Record Dossier & Refresh HUD
1. Parse the structured `result` returned from Step 1.
2. **Write Markdown Research Artifact:** Save `result["report_artifact_md"]` to `<Artifact Directory Path>/deep_research_<slug>.md` with `ArtifactMetadata(UserFacing=True, RequestFeedback=False, Summary=...)`. *(In headless runs with no artifact directory, return the Markdown directly.)*
3. **Commit to Research Ledger:** Call `research_record_dossier(...)` with `session_id`, `title`, `executive_summary`, `evidence_grade`, `confidence`, `as_of_date`, `artifact_path`, `tags`, `tracks`, `sources`, `claims`, `conflicts`, and `gaps`.
4. **Live-Update Tactical HUD:** In interactive runs, call `open_research_hub(session_id=<id>, tab="observatory")` so the side pane displays the completed Evidence Grade, Primary-Source Ratio, Track Topology, Claim Audit Matrix, and Contradictions/Gaps.

### Step 3 — Deliver Crisp Summary & Offer Next Handoffs
- When writing an Artifact, keep chat output short (never duplicate the full report): state the 2-sentence top-line answer, Evidence Grade & Primary-Source Ratio, any caught laundering flags or key unresolved gaps, and link the artifact.
- Offer clean opt-in next actions (or note the 1-click buttons inside the Research Ledger HUD):
  1. **Commit to Cortex Memory:** Once confirmed, call `artifact_upsert(file_path=<artifact_path>, doc_type="deep-research", ...)`, optional `memory_store(...)`, and `research_dossier_update(session_id=<id>, cortex_logged=True, cortex_memory_id=<id>)`.
  2. **Escalate to `/council`:** Feed this verified dossier directly into Executive Council Phase 0 (`research_ledger_query(session_id=<id>)`) without duplicating research.
