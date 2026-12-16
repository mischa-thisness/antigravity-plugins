# Changelog

All notable changes to **Command Deck & Capability Atlas (`command-deck`)** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.3.0] — 2026-12-16

### Added
- **Cross-Host Token Burn Telemetry (`scripts/burn_telemetry.py`, `atlas_token_burn`, `tests/test_burn_telemetry.py`):**
  - Incrementally indexes exact per-LLM-call `input_tokens` (fresh), `cache_read_tokens`, `output_tokens`, `CHECKPOINT` compactions, `tool_calls_count`, Turn-1 cold-start context overhead, and peak context window depth across Desktop App, CLI, and IDE transcripts into local SQLite.
  - Exposes `5h` / `24h` / `7d` / `30d` / `Lifetime` rollups, stacked daily charts with overlaid Cache Hit % curve, Context Depth histogram, circadian 24h / day-of-week heatmaps, Model / Workload Category / Project Workspace / Subagent Type / Root-Session-Tree breakdowns, turn-by-turn Session Deep-Dive sawtooth curves, and bidirectional gzipped Peer Mesh sync.
- **Hex Dictation & Prompt Audit (`scripts/dictation_audit.py`, `atlas_dictation_audit`, `tests/test_dictation_audit.py`, `tests/test_hex_transforms.mjs`):**
  - Added cross-host Hex voice dictation parity checks, vocabulary and replacement mining, spoken skill coverage auditing, and 1-click Peer Mesh synchronization.
- **JIT Plugin Runner (`scripts/jit_plugins.py`):**
  - Added lightweight helper utilities for inspecting on-disk `SKILL.md` guides and invoking disabled JIT plugins on demand without expanding turn-1 context budgets.

## [2.2.0] — 2026-12-06

### Changed
- **Auto-Router Hook Precision & Non-Blocking Stdin (`scripts/auto_route_hook.py`):**
  - Added Windows-safe non-blocking incremental JSON stdin parsing, `<5 ms` `is_subagent()` fast-exit, and pre-I/O `invocationNum > 0` skip.
- **OLED × Google Neon Visual Suite (`assets/logo.svg`, `assets/icon.png`, `assets/screenshot.png`):**
  - Upgraded to pure scalable neon-tube vector icon geometry and OLED-framed dashboard screenshots.

## [2.1.0] — 2026-12-04

### Added
- **Live Usage Analytics (`scripts/command_deck_analytics.py`, `atlas_analytics`):**
  - Added incremental transcript indexing into `~/.config/command-deck/analytics.db` with byte-offset tracking, explicit `/slash` vs. native vs. auto-routed skill frequency breakdowns, Core Mode / MCP tool / subagent telemetry, 14-day activity timeline, Unused Heavy Plugin context-budget pruning recommendations, and 1-click Peer Mesh sync.

## [2.0.0] — 2026-11-29

### Added
- **Initial SEP-1865 Command Deck & Capability Atlas (`scripts/command_deck_mcp.py`, `skills/atlas/SKILL.md`, `hooks.json`):**
  - Aggregated all installed Antigravity plugins, built-in power modes, skills, MCP servers/tools, subagents, rules, and lifecycle hooks into a searchable interactive sidebar/side-pane MCP App (`open_command_deck`, `atlas_find`, `atlas_inspect`, `atlas_autoroute_manage`) with `PreInvocation` natural-language auto-routing.
