<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Cortex Memory icon" /></td>
  <td><strong>Cortex Memory</strong> &nbsp;·&nbsp; <code>Memory & KG</code><br/><sub>Bicameral SQLite FTS5 vault, knowledge graph & cross-peer sync</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Cortex Memory Interactive MCP App Dashboard" width="100%" />
</p>
<!-- sovereign-studio:plugin-header:end -->

# Cortex Memory, Reports Registry & Standing Intents

Brings OpenClaw (`SOUL.md`, `USER.md`, `HEARTBEAT.md`), Nous Hermes (token-bounded session snapshot + FTS5 recall), and OpenAI Dots (always-on Standing Intents) into Antigravity — and goes beyond with a temporal Knowledge Graph, a cross-peer **Markdown Reports & Audits FTS5 Registry** (`artifacts` + `~/Documents/Antigravity-Reports/` mirror), conversation `transcript.jsonl` time-travel search, and an interactive **Cortex Hub** MCP App in the sidebar and side panel.

## Peer sync

`cortex_sync.py --sync` (also the `cortex_sync` tool and the automatic sync after writes) merges memories, the knowledge graph, artifacts, standing intents, routines and the profile docs with every peer in `~/.config/antigravity-mesh/peers.json` that has `cortex_dir` and `plugins_dir` set.

- **Incremental.** Per-peer marks live in `<cortex_dir>/sync_peers.json`; only what changed since the last exchange travels, gzip-compressed, and an unchanged sync costs one mesh call per peer.
- **Daily full exchange.** A full snapshot is still exchanged every `CORTEX_PEER_FULL_SYNC_HOURS` hours (default `24`) and on `cortex_sync.py --sync --full`.
- **Batched.** Writes start a sync only when peers need to see them (not heartbeat `touch_checked` or a scan that found nothing new), and writes within `CORTEX_SYNC_DEBOUNCE_SEC` seconds (default `30`) share one sync. A pending sync runs before the MCP server exits.
- **Mixed versions.** A peer still running an older `cortex_sync.py` is detected and gets the old full-snapshot exchange until it is updated.

## Reports registry

`artifact_upsert` copies a report into `~/Documents/Antigravity-Reports/<host>/` and syncs a short summary to every peer, so it reads a local file only when it is a `.md` file under the Antigravity brain folder (`~/.gemini/antigravity/brain`, or `ANTIGRAVITY_BRAIN_DIR`) or under a folder listed in `CORTEX_ARTIFACT_ROOTS` (separated by `:` on macOS/Linux and `;` on Windows; set it in the `env` block of `mcp_config.json`). Hidden files and folders, secret- or key-looking names and files over 5 MB are refused. A path outside those roots can still be registered by metadata alone if the file does not exist on this machine.

Report-mirror sync only writes `<host>/<file>.md` paths inside the mirror folder and never lets a peer overwrite this machine's own host folder.
