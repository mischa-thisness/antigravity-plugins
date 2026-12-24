---
name: atlas
description: >-
  Open the interactive Command Deck & Capability Atlas, inspect live skill/command usage analytics
  and lifetime/windowed Token Burn telemetry (daily charts, cache hit rates, model/workspace/subagent/session
  breakdowns across win-host and mac-host), manage natural-language auto-routing rules, browse the full
  System & Custom Binaries inventory (`~/.local/bin`, `/usr/local/bin`, user/desktop apps, Omarchy shell widgets,
  Antigravity plugins/sidecars/CLIs, and `systemd --user` services with descriptions and run commands), or search across
  all installed Antigravity plugins, 200+ slash skills, 650+ MCP tools, subagents, rules, and core power modes.
  Use whenever the user asks what Antigravity can do, asks for command/skill usage or token burn analytics,
  wants to auto-trigger skills from plain English, feels overwhelmed by commands, or asks which tool/skill handles a goal.
---

# Command Deck & Capability Atlas (`/atlas`)

Eliminate command memorization, track real usage frequency, and rescue skills evicted from the system prompt's context budget:

1. **Interactive Visual Hub (`open_command_deck`)**:
   - Call `open_command_deck` (optionally passing `tab="analytics"` or `tab="autoroute"`, or `filter_query="..."`) so the interactive **Command Deck** opens right in the user's Side Panel (also pinned in the Left Sidebar under **Plugins > Command Deck**).
2. **Live Usage Analytics (`atlas_analytics`)**:
   - Call `atlas_analytics(days=0, host="all", sync_peers=False)` (or `sync_peers=True` to pull & merge `mac-host` ↔ `win-host` counts via Peer Mesh) to inspect exact frequency counts split by **Explicit `/cmd`** vs **Native Auto-Triggered** vs **Auto-Routed**, top MCP tools, top core modes, subagent delegations, and **unused Heavy plugins** wasting context budget.
3. **Natural-Language Auto-Skill Routing (`atlas_autoroute_manage`)**:
   - Manage the `PreInvocation` auto-router (`list`, `test`, `upsert`, `toggle`, `delete`, `reset`, `set_global`) so natural phrases like *"wrap this up"* automatically load and execute `/wrap` (and rescue budget-evicted skills like `beeper`, `sonos`, `tailscale`, `pixel-control`, `privacy-sweep`, `peer-mesh`, `gdrive`, `gcalendar`) without typing `/`.
4. **Goal-to-Tool Recommendation (`atlas_find` + `atlas_inspect`)**:
   - When the user asks *"How do I do X?"* or *"What tools do we have for Y?"*, call `atlas_find(query="...")` to search across all 200+ skills, built-in slash commands, 650+ MCP tools, and custom subagents.
   - If a matching skill's full `SKILL.md` wasn't in your context budget, call `atlas_inspect(kind="skill", target="<skill-name>")` (or `read_file` on its returned `path`) and follow it seamlessly.
5. **Hex Dictation & Prompt Audit (`atlas_dictation_audit` & `open_command_deck(tab="analytics", subtab="dictation")`)**:
   - Inspect live Hex health, cross-machine parity (`win-host` ↔ `mac-host`), newly discovered domain vocabulary (`--sounds-like`) and replacement candidates, spoken skill-activation coverage, and prompt-cogency coaching.
   - Supports 1-click mutators (`action="add_vocab"`, `action="add_replacement"`, `action="sync_parity"`) that apply locally and mirror 1:1 across reachable Peer Mesh machines via Hex's live CLI.
6. **Token Burn Telemetry (`atlas_token_burn` & `open_command_deck(tab="tokens")`)**:
   - Incrementally indexes exact per-LLM-call `input_tokens` (fresh), `cache_read_tokens`, `output_tokens`, `CHECKPOINT` compactions, `tool_calls_count`, Turn-1 cold-start overhead, and peak context depth across App, CLI, and IDE transcripts.
   - Displays 5h/24h/7d/30d/Lifetime rollups, stacked daily charts with overlaid Cache Hit % curve, Context Window Depth histogram, circadian 24h & day-of-week heatmaps, Model / Workload Category / Project Workspace / Subagent Type / Root-Session-Tree breakdowns, turn-by-turn Session Deep-Dive sawtooth curves, and bidirectional gzipped Peer Mesh sync (`win-host` ↔ `mac-host`).
7. **Keychron Full Keyboard & Mouse Control (`atlas_keychron` & `/keychron`)**:
   - Direct raw HID VIA v12 control for **Keychron Q12 HE** (`3434:0BC0`: 8 layers, keycodes, timed macros `M0–M15`, automatic pre-write EEPROM backups, USB HID latency benchmarks) plus live Chrome `:9223` WebHID Keychron Launcher control for **Keychron M7 8K / Ultra-Link 8K** (`3434:D028`: DPI, polling rate `125–8000 Hz`, LOD, Ripple Control, Angle Snap, Motion Sync, debounce, sleep, battery & firmware).
8. **Unified Shortcuts & Keyboard Transparency Atlas (`atlas_shortcuts` & `open_command_deck(tab="shortcuts")`)**:
   - Full end-to-end transparency across **Hardware** (live Keychron Q12 HE VIA v12 L0/L2 macro row + decoded `M0–M15` macros + Ultra-Link 8K context-aware mouse & Right Alt voice router), **Personal Overrides** (`~/.config/hypr/bindings.lua` + deliberately unbound stock keys), **Live OS / WM** (`hyprctl binds -j`), **Hex & Omasnap** (live hotkeys, speech model, spoken slash triggers), and **Antigravity App & CLI (`agy`)** shortcuts.
   - Detects real binding collisions and orphan hardware macro keys, supports Shortcut Coach-style **Practicing Now (`★`)** pins, **Mastered (`✓`)** tracking, custom notes, and Markdown export.
9. **Comprehensive System & Custom Binaries Inventory (`atlas_system_inventory` & `open_command_deck(tab="system")`)**:
   - Live host inventory across all custom user & system binaries (`~/.local/bin`, `/usr/local/bin`) with plain-English descriptions, categories, bound Hyprland hotkeys, and 1-click copyable launch commands, plus desktop `.desktop` apps & `/opt` bundles, custom Omarchy shell plugins (`~/.config/omarchy/plugins/*`), the full Antigravity ecosystem (plugins, standalone skills, sidecars, AI CLIs), and active `systemd --user` daemons & timers.
   - Fully indexed in global Command Deck search (`atlas_find`) and filterable by section/category inside the **`System & Binaries`** tab (`open_command_deck(tab="system")`).
