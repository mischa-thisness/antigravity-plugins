# Deep Research & Evidence Ledger (`deep-research`)

Subscription-only multi-agent Deep Research plugin for Google Antigravity featuring **3 adaptive tiers** (`quick` / `deep` / `swarm`), **4 primary-source modes** (`web` / `repo` / `academic` / `hybrid`), **mandatory Disconfirmation Skeptic + Epistemic Anti-Laundering Claim Audit**, reusable `run_workflow` structured orchestration, custom research subagents, and a **tactical SEP-1865 MCP App Evidence Ledger HUD** backed by pure-stdlib SQLite WAL + FTS5 (`~/.config/deep-research/ledger.db`).

## Highlights

- **Tactical Research Ledger MCP App UI (`open_research_hub`):**
  - Auto-opens in Antigravity's side pane (`aux_pane`) and full-page sidebar (`global`) as **"Research Ledger"**.
  - **Live 5-Stage Telemetry Pipeline:** `00 INTERNAL` -> `01 SCOUTS` -> `02 SKEPTIC & GAPS` -> `03 CLAIM AUDIT` -> `04 DOSSIER`.
  - **Interactive SVG Track & Provenance Topology:** Click any scout, skeptic, repo, academic, or auditor node to inspect its tool lane, budget usage, findings summary, open gaps, and audited claims.
  - **6 Zero-Dead-Click Views:** `Observatory`, `Claims` (filterable by verification state + `Laundering Risk` flag with 1-click audit overrides), `Sources` (Primary-vs-Snippet hygiene meter + fetch-lane filters), `Conflicts & Gaps` (side-by-side contradictions + clickable `OPEN / RESOLVED / DEFERRED` persistence + 1-click Follow-Up Pass), `Archive` (sub-5ms FTS5 search), and `Hygiene` (aggregate primary-source ratio, laundering catches, and domain analytics).
  - **1-Click Sovereign Handoffs:** Open the generated Markdown Research Artifact in Antigravity's native side pane, explicitly commit to Cortex Memory, or escalate the verified dossier directly into `/council` Phase 0.
- **Primary-Source Tool-Routing Ladder:** Solves the read-only snippet trap by routing discovery to `search_web`, live/JS/authenticated primary pages to `browser`, repositories to local/`gh` inspection, and scholarly literature to free zero-key academic APIs (arXiv, OpenAlex, PubMed, Europe PMC, bioRxiv).
- **100% Subscription-Only & Hard Model Discipline:** Zero paid API keys (`gemini-api` / `tavily`), always honoring `model="inherit"` across every workflow agent.
- **Zero Dependencies & Zero Secrets:** Pure Python 3.9+ stdlib across Windows 11, macOS, and Linux, with built-in regex + `<private>` redaction on every SQLite write boundary.

## Verification

```bash
python3 -m unittest discover -s plugins/deep-research/tests -p "test_*.py" -v
agy plugin validate --strict plugins/deep-research
```
