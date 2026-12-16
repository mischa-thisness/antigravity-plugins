# Changelog

All notable changes to **Deep Research & Evidence Ledger (`deep-research`)** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- **Persona Migration & Turn-1 Context-Budget Slimming (`mcp_config.json`, `scripts/research_mcp.py`, `skills/deep-research/SKILL.md`, `skills/deep-research/references/personas/`):**
  - Migrated the 4 `model: inherit` research persona definitions (`research-scout`, `research-skeptic`, `research-auditor`, `research-synthesizer`) from `agents/*.md` into `skills/deep-research/references/personas/` (loaded inline by `skills/deep-research/scripts/research_lib.py` via `run_workflow`, eliminating unused permanent global subagent prompt overhead).
  - Demoted low-frequency MCP tools from eager (`alwaysLoad`) to lazy while preserving `_meta.ui` + `aux_pane`/`global` sidebar entrypoints for **Research Ledger**.
- **OLED × Google Neon Visual Suite & Copy Polish (`assets/`, `plugin.json`, `README.md`):**
  - Regenerated `logo.svg`, `icon.png`, `hero-banner.png`, `architecture.png`, and `screenshot.png` on `#000000` OLED neon aesthetics and aligned plugin metadata around primary-source verification and anti-laundering capabilities.

## [2.0.0] — 2026-12-06

### Added
- **Dedicated Portable Deep Research Plugin (`plugins/deep-research/`):**
  - Promoted `/deep-research` into a standalone, zero-dependency, subscription-only MIT plugin across macOS, Windows 11, and Linux.
  - **3 Adaptive Tiers & 4 Primary-Source Modes:** `quick` / `deep` / `swarm` tiers across `web`, `repo`, `academic` (arXiv, OpenAlex, PubMed, Europe PMC, bioRxiv), and `hybrid` modes, with progressive-disclosure references (`tool-routing.md`, `evidence-rubric.md`, `swarm-research-room.md`) and a unit-testable `run_workflow` library (`skills/deep-research/scripts/research_lib.py`).
  - **Pure-Stdlib SQLite WAL + FTS5 Evidence Ledger (`scripts/research_db.py`, `scripts/research_mcp.py`, `deep-research_ledger`):** 5 model/app tools (`open_research_hub`, `research_session_upsert`, `research_record_dossier`, `research_ledger_query`, `research_dossier_update`) + 5 app-only UI endpoints (`research_ui_bootstrap`, `research_ui_session`, `research_ui_search`, `research_ui_mutate`, `research_ui_read_artifact`) with mandatory write-boundary secret & `<private>` redaction.
  - **Tactical SEP-1865 Research Ledger MCP App (`scripts/research_ui.html`, `ui://deep-research/ledger.html`):** 6 interactive views (`Observatory`, `Claims`, `Sources`, `Conflicts & Gaps`, `Archive`, `Hygiene`), 5-stage telemetry pipeline, SVG track topology, laundering risk auditing, and 1-click Cortex Memory commit / `/council` escalation.
  - **Isolated Verification Suite (`tests/test_deep_research.py`):** Unit, FTS5, redaction, stdio MCP JSON-RPC, scoped artifact reader, UI safety, and mock-workflow tests plus `agy plugin validate --strict plugins/deep-research`.
