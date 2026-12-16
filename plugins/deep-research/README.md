<!-- oled-neon:hero:start -->
<p align="center">
  <img src="assets/hero-banner.png" alt="Deep Research — Primary-Source Audit & Evidence Ledger" width="100%" />
</p>
<!-- oled-neon:hero:end -->

<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Deep Research icon" /></td>
  <td><strong>Deep Research &amp; Evidence Ledger (<code>deep-research</code>)</strong> &nbsp;·&nbsp; <code>Primary-Source Audit &amp; Tactical HUD</code><br/><sub>3-tier multi-agent research engine &amp; 6-tab SEP-1865 MCP App — primary-source tool routing (web, browser, repo, free academic APIs), mandatory Disconfirmation Skeptic, anti-laundering claim audit, freshness dating &amp; pure-stdlib SQLite WAL + FTS5 ledger</sub></td>
</tr></table>
<!-- oled-neon:plugin-header:end -->

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](../../LICENSE)
[![Python](https://img.shields.io/badge/Python-3.9%2B_Zero--Pip_Stdlib-00F5D4?style=flat-square)](#verification)
[![Personas](https://img.shields.io/badge/Personas-4_Research_Templates_(model%3A_inherit)-00E5FF?style=flat-square)](#highlights)
[![Platforms](https://img.shields.io/badge/Platforms-macOS_%7C_Windows_11_%7C_Linux-222222?style=flat-square)](#verification)

---

## Live MCP App Showcase

> Rendered live from `scripts/research_ui.html` with 100% synthetic demo telemetry — opens in Antigravity's side pane (`aux_pane`) and full-page sidebar (`global`) as **"Research Ledger"** (`ui://deep-research/ledger.html`).

<p align="center">
  <img src="assets/screenshot.png" alt="Deep Research Evidence Ledger — Live Observatory, SVG Track Topology & Grade A Provenance Audit" width="100%" />
</p>

## Architecture & Signal Flow

<p align="center">
  <img src="assets/architecture.png" alt="Deep Research 5-Stage Verification & Anti-Laundering Pipeline" width="100%" />
</p>

---

# Deep Research & Evidence Ledger (`deep-research`)

Subscription-only multi-agent Deep Research plugin for Google Antigravity featuring **3 adaptive tiers** (`quick` / `deep` / `swarm`), **4 primary-source modes** (`web` / `repo` / `academic` / `hybrid`), **mandatory Disconfirmation Skeptic + Epistemic Anti-Laundering Claim Audit**, reusable `run_workflow` structured orchestration, 4 `model: inherit` research persona templates under `skills/deep-research/references/personas/` (`research-scout`, `research-skeptic`, `research-auditor`, `research-synthesizer`), and a **tactical SEP-1865 MCP App Evidence Ledger HUD** backed by pure-stdlib SQLite WAL + FTS5 (`~/.config/deep-research/ledger.db`).

## Highlights

- **Tactical Research Ledger MCP App UI (`open_research_hub`):**
  - Auto-opens in Antigravity's side pane (`aux_pane`) and full-page sidebar (`global`) as **"Research Ledger"**.
  - **Live 5-Stage Telemetry Pipeline:** `00 INTERNAL` -> `01 SCOUTS` -> `02 SKEPTIC & GAPS` -> `03 CLAIM AUDIT` -> `04 DOSSIER`.
  - **Interactive SVG Track & Provenance Topology:** Click any scout, skeptic, repo, academic, or auditor node to inspect its tool lane, budget usage, findings summary, open gaps, and audited claims.
  - **6 Zero-Dead-Click Views:** `Observatory`, `Claims` (filterable by verification state + `Laundering Risk` flag with 1-click audit overrides), `Sources` (Primary-vs-Snippet hygiene meter + fetch-lane filters), `Conflicts & Gaps` (side-by-side contradictions + clickable `OPEN / RESOLVED / DEFERRED` persistence + 1-click Follow-Up Pass), `Archive` (sub-5ms FTS5 search), and `Hygiene` (aggregate primary-source ratio, laundering catches, and domain analytics).
  - **1-Click Artifact, Memory & Council Handoffs:** Open the generated Markdown Research Artifact in Antigravity's native side pane, explicitly commit to Cortex Memory, or escalate the verified dossier directly into `/council` Phase 0.
- **Primary-Source Tool-Routing Ladder:** Solves the read-only snippet trap by routing discovery to `search_web`, live/JS/authenticated primary pages to `browser`, repositories to local/`gh` inspection, and scholarly literature to free zero-key academic APIs (arXiv, OpenAlex, PubMed, Europe PMC, bioRxiv).
- **100% Subscription-Only & Hard Model Discipline:** Zero paid API keys (`gemini-api` / `tavily`), always honoring `model="inherit"` across every workflow agent.
- **Zero Dependencies & Zero Secrets:** Pure Python 3.9+ stdlib across Windows 11, macOS, and Linux, with built-in regex + `<private>` redaction on every SQLite write boundary.

## Verification

```bash
python3 -m unittest discover -s plugins/deep-research/tests -p "test_*.py" -v
agy plugin validate --strict plugins/deep-research
```

See [CHANGELOG.md](CHANGELOG.md) for release notes and [LICENSE](../../LICENSE) (MIT).
