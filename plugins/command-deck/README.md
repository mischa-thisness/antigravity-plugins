<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Command Deck icon" /></td>
  <td><strong>Command Deck</strong> &nbsp;·&nbsp; <code>Discovery · Analytics · Auto-Routing</code><br/><sub>Interactive Capability Atlas, Usage Frequency Analytics & Natural-Language Skill Router</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Command Deck Interactive MCP App Dashboard" width="100%" />
</p>
<!-- oled-neon:plugin-header:end -->

# Command Deck & Capability Atlas (v2.3.0)

Aggregates every installed Antigravity plugin, built-in power mode, slash-command skill, MCP server/tool, custom subagent, rule, and lifecycle hook into one searchable **Command Deck** UI (Left Sidebar, Side Panel, `/atlas`, and terminal CLI) — now with:

- **Live Usage Analytics (`Analytics → Usage Analytics` & `atlas_analytics`)**: Incrementally indexes Antigravity transcripts into local SQLite (`~/.config/command-deck/analytics.db`) with byte-offset tracking, showing exact frequency & recency across **Explicit `/slash`** vs **Native Auto-Triggered** vs **Auto-Routed** skill runs, Core Modes, MCP tools, Subagents, 14-day activity timeline, **Unused Heavy Plugin** budget pruning advice, and 1-click **Peer Mesh Sync** (`win-host` ↔ `mac-host`).
- **Token Burn Telemetry (`Analytics → Token Burn` & `atlas_token_burn`)**: Incrementally indexes exact per-LLM-call `input_tokens` (fresh), `cache_read_tokens`, `output_tokens`, `CHECKPOINT` compactions, `tool_calls_count`, Turn-1 cold-start context overhead, and peak context window depth across Desktop App, CLI, and IDE transcripts. Includes 5h/24h/7d/30d/Lifetime rollups, stacked daily charts with overlaid Cache Hit % curve, Context Depth histogram, circadian 24h/day-of-week heatmaps, Model / Workload Category / Project Workspace / Subagent Type / Root-Session-Tree breakdowns, turn-by-turn Session Deep-Dive sawtooth curves, and bidirectional gzipped Peer Mesh sync (`win-host` ↔ `mac-host`).
- **Hex Dictation & Prompt Audit (`Analytics → Dictation & Prompt Audit` & `atlas_dictation_audit`)**: Cross-host Hex parity checks, vocabulary/replacement mining, spoken skill coverage, and 1-click mesh sync.
- **Natural-Language Auto-Skill Router (`Auto-Routing` tab & `PreInvocation` hook)**: Automatically triggers matching `SKILL.md` workflows from plain English (e.g. *"wrap this up"* → `/wrap`, *"show my token burn"* → `/atlas`, *"sync all my repos"* → `/sync-repos`) and rescues context-budget-evicted skills without requiring a `/` prefix — fully testable and customizable in the UI.

See [CHANGELOG.md](CHANGELOG.md) for release notes (`v2.0.0`–`v2.3.0`) and [LICENSE](../../LICENSE) (MIT).
