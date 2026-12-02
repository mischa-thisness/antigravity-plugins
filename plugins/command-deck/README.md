<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Command Deck icon" /></td>
  <td><strong>Command Deck</strong> &nbsp;·&nbsp; <code>Discovery · Analytics · Auto-Routing</code><br/><sub>Interactive Capability Atlas, Usage Frequency Analytics & Natural-Language Skill Router</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Command Deck Interactive MCP App Dashboard" width="100%" />
</p>
<!-- sovereign-studio:plugin-header:end -->

# Command Deck & Capability Atlas (v2.0.0)

Aggregates every installed Antigravity plugin, built-in power mode, slash-command skill, MCP server/tool, custom subagent, rule, and lifecycle hook into one searchable **Command Deck** UI (Left Sidebar, Side Panel, `/atlas`, and terminal CLI) — now with:

- **Live Usage Analytics (`Analytics` tab & `atlas_analytics`)**: Incrementally indexes Antigravity transcripts into local SQLite (`~/.config/command-deck/analytics.db`) with byte-offset tracking, showing exact frequency & recency across **Explicit `/slash`** vs **Native Auto-Triggered** vs **Auto-Routed** skill runs, Core Modes, MCP tools, Subagents, 14-day activity timeline, **Unused Heavy Plugin** budget pruning advice, and 1-click **Peer Mesh Sync** (`win-host` ↔ `mac-host`).
- **Natural-Language Auto-Skill Router (`Auto-Routing` tab & `PreInvocation` hook)**: Automatically triggers matching `SKILL.md` workflows from plain English (e.g. *"wrap this up"* → `/wrap`, *"sync all my repos"* → `/sync-repos`) and rescues context-budget-evicted skills (`beeper`, `sonos`, `tailscale`, `pixel-control`, `privacy-sweep`, `peer-mesh`, `gdrive`, `gcalendar`) without requiring a `/` prefix — fully testable and customizable in the UI.
