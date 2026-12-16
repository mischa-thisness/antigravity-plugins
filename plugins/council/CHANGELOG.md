# Changelog

All notable changes to **Executive Council & Decision Ledger (`council`)** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed
- **Turn-1 Context-Budget Slimming (`mcp_config.json`, `scripts/council_mcp.py`, `skills/council/SKILL.md`, `skills/council/references/personas/`):** Demoted `open_council_hub` and `council_session_upsert` from eager (`alwaysLoad`) to lazy MCP tools while keeping `_meta.ui` + `aux_pane`/`global` sidebar entrypoints intact; archived 6 unused `council-*.md` subagent definitions into `skills/council/references/personas/` (since `council_lib.py` executes inline via `run_workflow`).
- **OLED × Google Neon Visual Suite & Copy Polish (`assets/`, `plugin.json`, `README.md`):** Regenerated `logo.svg`, `icon.png`, `hero-banner.png`, `architecture.png`, `screenshot.png`, and `showcase-tabs.png` in true `#000000` OLED Gemini Neon Orange (`#FF5E1A`) and tightened plugin metadata around factual multi-round deliberation capabilities.

## [1.0.0] — 2026-12-06

### Added
- **Dedicated Portable Executive Council Plugin (`plugins/council/`):** Promoted `/council` out of `cortex` into a standalone, zero-dependency MIT plugin for macOS, Windows 11, and Linux.
- **6 Counselor Personas (`council-*`, Hard `model: inherit`, migrated to `skills/council/references/personas/`):** `council-architect`, `council-operator`, `council-contrarian`, `council-auditor`, `council-advocate`, and `council-arbiter`, plus 5 dynamic domain specialists (`capital`, `statutory`, `security`, `scientific`, `strategist`) documented in `skills/council/references/roster.md`, `rubrics.md`, and `swarm-war-room.md`.
- **Unit-Testable Multi-Round Deliberation Engine (`skills/council/scripts/council_lib.py`):** Enforces Phase 0 Evidence/Deep Research grounding, Blind Round 1, Conditional Empirical Tie-Breaker, Stateful Anonymized Cross-Examination Round 2, and Lead Arbiter synthesis with mandatory Markdown Decision Artifact output and opt-in Cortex Memory commit.
- **Pure-Stdlib Decision Ledger MCP Server (`scripts/council_db.py`, `scripts/council_mcp.py`, `council_ledger`):** SQLite WAL + FTS5 persistence at `~/.config/council/ledger.db` (`COUNCIL_DB_PATH` override), mandatory regex + `<private>` secret redaction on every write boundary, 5 model/app tools (`open_council_hub`, `council_session_upsert`, `council_record_verdict`, `council_ledger_query`, `council_decision_update`), and 5 app-only UI endpoints including a path-restricted Markdown artifact reader.
- **Tactical SEP-1865 MCP App UI (`scripts/council_ui.html`, `ui://council/ledger.html`):** Auto-opens in Antigravity's side pane (`aux_pane`) and full-page sidebar (`global`) as **"Council Ledger"** with a live 5-stage pipeline stepper, interactive SVG seat topology & R1→R2 belief-delta trajectory map, radial confidence gauge, fault-line arbitration matrix, clickable pre-mortem & kill-criteria gates, FTS5 ledger archive, calibration analytics, and 1-click opt-in Cortex Memory commit.
- **Dual-Theme Vector Icon & High-DPI Visual Suite (`assets/`):** Silhouette-first Scales of Deliberation dual-theme vector SVG (`logo.svg`), 256×256 alpha-transparent `icon.png`, matched inline dashboard emblem, high-DPI `hero-banner.png`, `architecture.png`, and 2x Retina synthetic-data MCP App showcases (`screenshot.png`, `showcase-tabs.png`).
- **Isolated Verification Suite (`tests/test_council.py`):** 8 isolated unit, FTS5, redaction, workflow-engine, CSP/JS syntax, and live stdio JSON-RPC handshake tests.
