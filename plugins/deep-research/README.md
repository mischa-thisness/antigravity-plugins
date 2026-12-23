<!-- oled-neon:hero:start -->
<p align="center">
  <img src="assets/hero-banner.png" alt="Deep Research — Primary-Source Audit & Evidence Ledger" width="100%" />
</p>
<!-- oled-neon:hero:end -->

<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Deep Research icon" /></td>
  <td><strong>Research (<code>deep-research</code> v3.0.0)</strong> &nbsp;·&nbsp; <code>Prospective Epistemic Firewall &amp; Live HUD</code><br/><sub>3-tier <code>&lt;=5</code>-barrier stateless Markovian research engine, synchronous zero-key <code>primary_fetch.py</code> (arXiv LaTeXML HTML, 0-credit OpenAlex, Crossref retraction shields, NCBI JATS XML, OSV.dev, isolated ephemeral CDP), Empirical Falsifier tracks, optional Claude blind review, 5 domain profiles &amp; Schema v2 SQLite WAL + FTS5 Evidence Ledger</sub></td>
</tr></table>
<!-- oled-neon:plugin-header:end -->

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](../../LICENSE)
[![Python](https://img.shields.io/badge/Python-3.9%2B_Zero--Pip_Stdlib-00F5D4?style=flat-square)](#verification)
[![Engine](https://img.shields.io/badge/Pipeline-Stateless_Markovian_%3C%3D5_Barriers-00E5FF?style=flat-square)](#highlights)
[![Platforms](https://img.shields.io/badge/Platforms-macOS_%7C_Windows_11_%7C_Linux-222222?style=flat-square)](#verification)

---

## Live MCP App Showcase

> Rendered live from `scripts/research_ui.html` with 100% synthetic demo telemetry — opens in Antigravity's side pane (`aux_pane`) and full-page sidebar (`global`) as **"Research"** (`ui://deep-research/ledger.html`).

<p align="center">
  <img src="assets/screenshot.png" alt="Deep Research Evidence Ledger — Live Observatory, 3-Ring Provenance Topology & Grade A Audit" width="100%" />
</p>

## Architecture & Signal Flow

<p align="center">
  <img src="assets/architecture.png" alt="Deep Research 5-Stage Verification & Anti-Laundering Pipeline" width="100%" />
</p>

---

# Research (`deep-research` v3.0.0)

Subscription-only multi-agent Deep Research plugin for Google Antigravity featuring **3 adaptive tiers** (`quick` / `deep` / `swarm`), **4 primary-source modes** (`web` / `repo` / `academic` / `hybrid`), **5 domain-adaptive output profiles** (`decision` / `formal_spec` / `fact_check` / `literature_review` / `statutory`), **synchronous zero-key primary fetching**, **prospective deterministic epistemic firewall**, **Empirical Falsifier compute tracks**, **optional Cross-Family Claude Blind Review**, and a **live-streaming SEP-1865 MCP App Evidence Ledger HUD** backed by pure-stdlib SQLite WAL + FTS5 Schema v2 (`~/.config/deep-research/ledger.db`).

## Highlights

- **Live-Streaming 3-Ring Research MCP App (`open_research_hub`):**
  - Auto-polls every `3.5s` while a session is `active` (stopping on completion) so the 5-stage pipeline bar and **3-Ring Epistemic Provenance SVG** (Core Grade → Tracks → Outer Origin Clusters with dashed rose laundering arcs and amber `k=1` single-origin cut-vertex halos) update live.
  - **6 Zero-Dead-Click Views:** `Observatory`, `Claims` (filterable by verification state, `k=1 Fragile`, `⚡ Cross-Model Split`, and `⚠ Laundering`), `Sources` (including `EMPIRICAL PROBE` & `ISOLATED CDP` lanes), `Conflicts & Gaps`, `Archive` (FTS5 + `Stale Only` TTL filter), and `Hygiene` (1-click non-destructive Cross-OS Path Repair).
  - **1-Click Handoffs:** Root-confined & secret-redacted native side-pane Artifact Viewer with 5-rung cross-OS self-healing, opt-in Cortex Memory + Knowledge Graph projection, Delta Refresh on stale dossiers, and `export_council_pack` escalation into `/council`.
- **Zero-Key Synchronous Primary Fetcher (`scripts/primary_fetch.py`):**
  - Eliminates snippet traps and post-run browser lag directly inside Phase 1/2: arXiv LaTeXML HTML (`<math alttext>` de-duplicated) → `ar5iv` → rate-locked Atom; version-stripped `0`-credit OpenAlex DataCite singletons + Crossref dual-direction Retraction Watch shields; NCBI PMC `efetch` JATS XML primary (`58x` faster than Europe PMC); 2-stage OSV.dev lockfile security batching; dead-link Wayback raw `id_` recovery; and pure-stdlib isolated ephemeral incognito CDP (`Target.createBrowserContext`, `0` shared cookies, `max_tabs=2` lock, RAM guard).
- **Prospective Deterministic Epistemic Firewall & Lossless Delta Auditing:**
  - Zero mid-JSON truncation (`S1..Sn` / `C1..Cm` whole-record packing + delta-patch auditing), cross-dossier `claims_fts` priors & Poison-Well tombstone memory, hard prospective anti-laundering/retraction/snippet caps, mode-aware Grade A–D ceilings (`A <= 92%`), and `<5 ms` post-synthesis citation linting.
- **Zero Turn-0 Bloat & Zero Dependencies:** Pure Python 3.9+ stdlib across Windows 11, macOS, and Linux, preserving exact 5 lazy model-visible MCP tools and compact `<= 1,100`-char `rules/AGENTS.md`.

## Verification

```bash
python3 -m unittest discover -s plugins/deep-research/tests -p "test_*.py" -v
agy plugin validate --strict plugins/deep-research
```
