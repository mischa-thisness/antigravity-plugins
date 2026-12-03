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
  - 1-click background runs (`agy -p --output-format stream-json`) on any to-do with tailored playbooks (`autopilot`, `verify_links`, `research_check`, `draft_comms`, `browser_copilot`, `call_prep`, `full_sync`, `inbox_clean`, `custom`), live step streaming, and pause-for-input continuation. Runs keep the host's permission checks by default (see [Safety model](#safety-model)).
- **Lossless Inbox Zero Auto-Cleaner (`life_cleaner.py`)**:
  - Archives non-actionable clutter (OTPs, shortcodes, promos, receipts, statements, auto-acks) across Gmail, Fastmail, and Beeper Texts without ever deleting or trashing, with a freshness grace window, VIP sender whitelists, and 1-click Undo.
  - Scheduled **Auto-Clean is off by default**. When you switch it on, the scheduled pass uses deterministic rules and direct APIs only and never starts an AI agent.
- **Automatic Incremental Updates & Peer Sync**:
  - Direct local delta sync (`Fastmail JMAP` + `Beeper SQLite/Mesh` + `Google Keep`) via `auto_sync_tick.py` (macOS LaunchAgent, Windows Task Scheduler `LifeOS-AutoSync`, or Linux `systemd --user` timer) and the in-dashboard **Sync Local** button.
  - Full OAuth delta sync (`Gmail` + `Google Drive` + `Google Calendar`) via `/life-os`, Antigravity scheduled automation, or the in-dashboard **Full Sync** button.
  - Lossless bidirectional CRDT sync (`life_sync.py`) across configured workstations over Tailscale Peer Mesh HTTPS (`:8443`).
  - Peer sync is incremental: each side keeps per-peer marks (local `peer_sync_marks` table) and only rows changed since the last exchange travel, gzip-compressed. An unchanged tick costs one mesh call. A full exchange still runs once a day (`LIFE_OS_PEER_FULL_SYNC_HOURS`) or on `life_sync.py --full`. Peers still running an older `life_sync.py` are detected and served the old full-bundle exchange until they are updated.

## Configuration

| Variable / File | Purpose |
| --- | --- |
| `~/.config/life-os/rules.json` (or `LIFE_OS_RULES_FILE`) | Optional user-defined category regexes, campaign-to-action matchers, extra Gmail label queries, and Google Drive folder IDs. Start by copying [`rules.example.json`](rules.example.json). |
| `LIFE_OS_DATA_DIR` | Directory storing `life_os.db` (default: `~/.gemini/cortex`). |
| `FASTMAIL_API_TOKEN` | Fastmail JMAP API bearer token. If unset, falls back to optional 1Password CLI secret `op://${OP_VAULT}/Fastmail/jmap_token` (`OP_VAULT` defaults to `Bot`). |
| `LIFE_OS_PEER` | Target peer name from `~/.config/antigravity-mesh/peers.json` for Beeper Mesh fallback and CRDT peer sync. Must be the exact peer name (case-insensitive) of a `darwin`/`windows`/`linux` peer; an unknown or partial name is an error. Without it, peer sync uses the first desktop peer marked `"life_os": true` and Beeper uses the first marked `"beeper": true`, otherwise the first non-self desktop peer that does not set the flag to `false`. Android peers are never chosen. |
| `PEER_MESH_KEY` / `PEER_MESH_TOKEN` | Peer Mesh credential: this machine's scoped client key (falls back to `~/.config/antigravity-mesh/client_key`), else the shared token (`~/.config/antigravity-mesh/token`). Sync needs the `sync` scope on the target peer. |
| `LIFE_OS_PEER_FULL_SYNC_HOURS` | Hours between full (non-incremental) peer-sync exchanges, default `24`. `0` makes every sync a full one. |
| `LIFE_OS_SYNC_EXCLUDE` | Comma list of tables this machine neither sends to nor accepts from peers, e.g. `correspondence_index,obligations_and_accounts` to replicate only to-dos and agent state. Default: none. |
| `LIFE_OS_CORRESPONDENCE_RETENTION_DAYS` | Delete correspondence rows older than this many days after each ingest (rows linked to a to-do are kept). Default `0` keeps everything; set the same value on every peer. |
| `LIFE_OS_KEEP_OTP_CODES` | One-time codes in mail, SMS and chat text are masked before storage. Set to `1` to store them unmasked. |
| `BEEPER_SELF_CHAT` | Optional Matrix room ID for your `Note to self` scratch chat (protected automatically by title even if unset). |
| `BEEPER_BIN` / `AGY_BIN` | Optional explicit binary overrides when `beeper` or `agy` is outside `PATH`. |
| `LIFE_OS_AGENT_SKIP_PERMISSIONS` | Unset by default. Set to `user-runs` (in the environment of the `life-os` MCP server) to let to-do runs that **you** launch skip the host's permission prompts. Never applies to inbox cleaning, full sync, triage-promoted or scheduled runs. Read the [Safety model](#safety-model) first. |
| `LIFE_OS_AGENT_EXTRA_ARGS` | Optional extra arguments appended to every `agy` launch, for example a flag that selects a restricted tool profile or config on your host. The permission-bypass flag is filtered out of this value. |

## Safety model

Emails, texts and chat messages are written by other people, and Life OS shows that text to AI agents. The plugin therefore treats every message as untrusted data:

- **Scheduled Auto-Clean is opt-in.** A new install, and any install upgraded from a version that shipped it switched on, starts with Auto-Clean **off**. Turn it on in the Cleaner tab (or `life_cleaner_config`) if you want it. The scheduled pass (`auto_sync_tick.py`) archives only what the deterministic classifier rates high-confidence, through Fastmail JMAP, Beeper and the `gmail` CLI. It never launches an agent; if the `gmail` CLI is not on `PATH`, Gmail is skipped until you run a sweep yourself.
- **No permission bypass for ingestion-driven runs.** Inbox cleaning (`__inbox_clean__`), full sync (`__full_sync__`), runs on to-dos promoted from a message (when promoted or launched later), and anything started by a timer are launched without `--dangerously-skip-permissions`, always. The host's normal permission policy decides which tool calls they may make.
- **To-do runs ask by default.** Runs you launch on a to-do also keep permission checks unless you set `LIFE_OS_AGENT_SKIP_PERMISSIONS=user-runs`. With that opt-in, the only remaining guard against instructions hidden in a linked message is the prompt itself, so enable it only if you accept that risk, and prefer a restricted agent profile (`LIFE_OS_AGENT_EXTRA_ARGS`) that does not load remote-execution or messaging tools.
- **Message text is passed as delimited data.** Subjects, senders and snippets are flattened to one line, stripped of links, and wrapped in `<<<UNTRUSTED_DATA ...>>>` blocks with a random id. To-dos that were created automatically from a message get the same treatment.
- **Links, sends and commands need your approval.** Playbooks no longer open links found in messages. `verify_links` lists each link's vendor and domain under *Needs Your Action*; approve the ones you want in a follow-up. Sending messages, running shell commands, delegating to a peer and reading password-manager entries are pause gates as well.
- **The dashboard never turns message text into script.** The MCP App has no inline event handlers: buttons carry an action name and HTML-escaped JSON arguments in `data-*` attributes, one delegated listener dispatches them through a fixed action table, and a Content-Security-Policy (`script-src-attr 'none'`) makes the browser refuse inline handlers outright.
- **Gmail archive without the CLI.** When you archive Gmail items from the dashboard and no `gmail` CLI is available, the helper agent job receives validated message ids only (no sender, subject or body text).

**Upgrading:** if you relied on background Auto-Clean, switch it on again after updating. If the 1-click to-do runs now stop at permission prompts and you want the previous behaviour, set `LIFE_OS_AGENT_SKIP_PERMISSIONS=user-runs` in the `env` block of the installed `life-os` entry in `mcp_config.json`.
