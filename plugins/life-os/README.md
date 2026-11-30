<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Life OS icon" /></td>
  <td><strong>Life OS</strong> &nbsp;·&nbsp; <code>Personal Ops</code><br/><sub>Cross-platform real-life command center, inbox cleaner & auto-runners</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Life OS Interactive MCP App Dashboard" width="100%" />
</p>
<!-- sovereign-studio:plugin-header:end -->

# Life OS — Real-Life Command Center (`life-os`)

Cross-platform (macOS, Windows & Linux) Antigravity plugin & interactive 8-tab sidebar MCP App dashboard unifying personal real-life operations, autonomous task execution, and multi-channel Inbox Zero auto-cleaning.

## Features

- **SQLite FTS5 Ledger (`~/.gemini/cortex/life_os.db` or `$LIFE_OS_DATA_DIR/life_os.db`)**:
  - `action_items` — prioritized real-life to-dos, deadlines, dollar stakes, owners (`user`, `agent`, `external`), source links, and audit trail (`action_events`).
  - `correspondence_index` — full-text searchable archive across **Gmail**, **Fastmail**, **Google Drive**, **Beeper Texts (SMS/RCS/Matrix)**, **Google Keep**, and **Google Calendar**.
  - `obligations_and_accounts` — **Life Vault** reference cards (IDs, appointments, policies, public records/FOIA tickets, legal cases, accounts, key Drive docs).
  - Live read-through bridges to sibling `privacy_cases.db` (CCPA/broker/debt cases) and `cortex.db` (Standing Intents).
- **Autonomous Agent Action Engine (`life_agent_runner.py`)**:
  - 1-click autonomous background runs (`agy -p --output-format stream-json`) on any to-do with tailored playbooks (`autopilot`, `verify_links`, `research_check`, `draft_comms`, `browser_copilot`, `call_prep`, `full_sync`, `inbox_clean`, `custom`), live step streaming, and pause-for-input continuation.
- **Lossless Inbox Zero Auto-Cleaner (`life_cleaner.py`)**:
  - Archives non-actionable clutter (OTPs, shortcodes, promos, receipts, statements, auto-acks) across Gmail, Fastmail, and Beeper Texts without ever deleting or trashing, with a freshness grace window, VIP sender whitelists, and 1-click Undo.
- **Automatic Incremental Updates & Peer Sync**:
  - Direct local delta sync (`Fastmail JMAP` + `Beeper SQLite/Mesh` + `Google Keep`) via `auto_sync_tick.py` (macOS LaunchAgent, Windows Task Scheduler `LifeOS-AutoSync`, or Linux `systemd --user` timer) and the in-dashboard **Sync Local** button.
  - Full OAuth delta sync (`Gmail` + `Google Drive` + `Google Calendar`) via `/life-os`, Antigravity scheduled automation, or the in-dashboard **Full Sync** button.
  - Lossless bidirectional CRDT sync (`life_sync.py`) across configured workstations over Tailscale Peer Mesh HTTPS (`:8443`).

## Configuration

| Variable / File | Purpose |
| --- | --- |
| `~/.config/life-os/rules.json` (or `LIFE_OS_RULES_FILE`) | Optional user-defined category regexes, campaign-to-action matchers, extra Gmail label queries, and Google Drive folder IDs. Start by copying [`rules.example.json`](rules.example.json). |
| `LIFE_OS_DATA_DIR` | Directory storing `life_os.db` (default: `~/.gemini/cortex`). |
| `FASTMAIL_API_TOKEN` | Fastmail JMAP API bearer token. If unset, falls back to optional 1Password CLI secret `op://${OP_VAULT}/Fastmail/jmap_token` (`OP_VAULT` defaults to `Bot`). |
| `LIFE_OS_PEER` | Target peer name from `~/.config/antigravity-mesh/peers.json` for Beeper Mesh fallback and CRDT peer sync (defaults to the first non-self peer). |
| `PEER_MESH_TOKEN` | Peer Mesh bearer token (falls back to `~/.config/antigravity-mesh/token`). |
| `BEEPER_SELF_CHAT` | Optional Matrix room ID for your `Note to self` scratch chat (protected automatically by title even if unset). |
| `BEEPER_BIN` / `AGY_BIN` | Optional explicit binary overrides when `beeper` or `agy` is outside `PATH`. |
