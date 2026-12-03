<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Beeper Bridge icon" /></td>
  <td><strong>Beeper Bridge</strong> &nbsp;·&nbsp; <code>Messaging</code><br/><sub>Unified Matrix, RCS/SMS, WhatsApp, Signal, Telegram & iMessage</sub></td>
</tr></table>
<!-- sovereign-studio:plugin-header:end -->

# Beeper Sovereign Messaging (`beeper-bridge`)

Cross-platform Antigravity MCP plugin unifying messaging across Beeper Matrix, Google Messages (RCS/SMS), WhatsApp, Signal, Telegram, and macOS iMessage on **macOS**, **Windows**, and **Linux**.

## Architecture (3-Tier Execution + Peer Mesh)

1. **Tier 1 — Direct HTTP (`http://127.0.0.1:23373/v1/*`)**
   - Prioritizes `BEEPER_ACCESS_TOKEN` env var, then optional 1Password CLI (`op://${OP_VAULT}/Beeper Desktop API/token`, where `OP_VAULT` defaults to `Bot`), or cached `@beeper/cli` desktop-db session token (~5-15ms latency).
2. **Tier 2 — Official `beeper` CLI (`@beeper/cli` v0.6.4)**
   - Discovers `beeper` across macOS (`/opt/homebrew/bin/beeper`), Windows (`%APPDATA%\npm\beeper.cmd`, WinGet, `PATH`), and Linux (`/usr/local/bin/beeper`, `~/.local/bin/beeper`, `PATH`). On Windows the npm `beeper.cmd` shim runs its JS target under `node` directly; any other `.cmd`/`.bat` shim goes through `cmd.exe` and refuses arguments containing `%`, `"` or line breaks, which a batch file cannot pass safely.
   - Automatically starts Beeper Desktop silently in the background when needed (`open -gj -a "Beeper Desktop"` on macOS; detached hidden `Beeper.exe` on Windows).
3. **Tier 3 — Offline SQLite FTS5 (`BeeperTexts/index.db`)**
   - Works even when Beeper Desktop is closed, using read-only `?mode=ro` (when `-shm` is present) or `?mode=ro&immutable=1` (when closed) with parameterized SQLite queries.
   - Database paths:
     - **macOS:** `~/Library/Application Support/BeeperTexts/index.db`
     - **Windows:** `%APPDATA%\BeeperTexts\index.db`
     - **Linux:** `~/.config/BeeperTexts/index.db` (or `$XDG_CONFIG_HOME/BeeperTexts/index.db`)
4. **Optional Tailscale Peer Mesh Fallback**
   - When local Beeper Desktop (`:23373`) is not running and `~/.config/antigravity-mesh/{peers.json,token}` is configured, requests proxy seamlessly to the peer named by `BEEPER_PEER` (or the first peer in `peers.json` with `beeper: true` or `os: "darwin"`).
   - Mutating tools are never blindly retried over Peer Mesh after a local execution error when local Beeper was reachable (preventing duplicate sends).

## Platform Setup

### macOS
```bash
brew install beeper/tap/beeper
# Optional: brew install 1password-cli
beeper setup --local
```

### Windows
```powershell
npm install -g @beeper/cli
# Optional: winget install AgileBits.1Password.CLI
beeper setup --local
```

### Linux
```bash
npm install -g @beeper/cli
beeper setup --local
```

### Environment Variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `BEEPER_ACCESS_TOKEN` | No | — | Highest-priority Bearer token for Tier 1 direct HTTP (`Settings -> Integrations -> Approved connections`). |
| `BEEPER_BASE_URL` | No | `http://127.0.0.1:23373` | Override local Beeper Desktop API base URL. |
| `BEEPER_SELF_CHAT_ID` | No | — | Optional Note-to-Self Matrix room ID for quick personal notes. |
| `BEEPER_PEER` | No | First `beeper: true` or `darwin` peer | Explicit Peer Mesh target name from `~/.config/antigravity-mesh/peers.json`. |
| `BEEPER_OUTBOX_DIR` | No | `~/BeeperOutbox` | The only folder `beeper_send_message` / `beeper_stage_draft` attach files from (symlinks are resolved first). Copy a file there before asking the agent to send it. |
| `OP_VAULT` | No | `Bot` | Optional 1Password vault name for `op://${OP_VAULT}/Beeper Desktop API/token`. |

Optional 1Password storage:
- Create an integration token in Beeper Desktop (`Settings -> Integrations -> Approved connections`) and either export `BEEPER_ACCESS_TOKEN` or call `beeper_configure_token` to store it securely in `op://${OP_VAULT}/Beeper Desktop API/token`.

## Complete Tool Reference (20 Tools)

| Category | Tool | Purpose |
|---|---|---|
| Diagnostics & Auth | `beeper_status` | Desktop API status, active auth tier, connected accounts, stuck unsent messages, CLI readiness, and offline SQLite index stats |
| Diagnostics & Auth | `beeper_configure_token` | Verify and store a Desktop API Bearer token into `op://${OP_VAULT}/Beeper Desktop API/token` without echoing secrets |
| Diagnostics & Auth | `beeper_list_accounts` | List all connected bridges/accounts (Matrix, RCS/SMS, WhatsApp, Signal, Telegram, iMessage) |
| Search | `beeper_search` | Unified instant search across chats, group participants, and messages (`GET /v1/search`) |
| Search | `beeper_list_chats` | List recent chats with unread counts and previews |
| Search | `beeper_search_chats` | Filter chats by query, `inbox` (`primary`/`low-priority`/`archive`), `unreadOnly`, `type`, `accountIDs`, `labelID`, and timestamps |
| Search | `beeper_search_messages` | Search messages with sender/date/media/chat filters (auto-falls back to local SQLite FTS5 if API is offline) |
| Search | `beeper_offline_fts_search` | Direct sub-5ms SQLite FTS5 prefix search across `BeeperTexts/index.db` + voice-note transcripts |
| Search | `beeper_search_contacts` | Search merged contacts and resolve live handles (`phone`, `email`, `@username`) on an `accountID` |
| Reading & Media | `beeper_get_chat` | Full chat metadata, capabilities, active draft, reminder, and participants |
| Reading & Media | `beeper_list_messages` | Read chronological thread history (reactions, replies, attachments, voice-note transcripts) |
| Reading & Media | `beeper_download_attachment` | Decrypt and download `mxc://` or `localmxc://` media to local disk |
| Messaging | `beeper_send_message` | Send text/Markdown, reply (`replyToMessageID`), or a file/voice attachment from the outbox folder (asks first) |
| Messaging | `beeper_stage_draft` | Zero-Hijack silent composer draft stager (preserves existing human-typed draft unless `overwrite: true`) |
| Messaging | `beeper_start_chat` | Resolve phone (E.164), email, username, or userID and start/open a 1:1 chat |
| Messaging | `beeper_edit_message` | Edit a previously sent message |
| Messaging | `beeper_delete_message` | Permanently delete a message (gated by `beeper_guard.py` confirmation hook) |
| Triage | `beeper_react` | Add or remove an emoji reaction on a message |
| Triage | `beeper_update_chat` | Mark read/unread, archive, pin, mute, low-priority, rename, or set expiry |
| Triage | `beeper_set_reminder` | Set or clear a follow-up reminder on a chat |

## Security Circuit Breaker (`hooks.json` + `scripts/beeper_guard.py`)

- **Hard Deny**: Direct writes or SQL mutations (`INSERT`/`UPDATE`/`DELETE`/`DROP`/`ALTER`/`REPLACE`/`VACUUM`) against `BeeperTexts/*.db` (both `/` and `\` paths) and any direct shell access to `BeeperTexts/account.db` (protects Olm/Megolm E2EE ratchets).
- **Force Ask**: `beeper_send_message` / `beeper_stage_draft` calls that attach a local `filePath`; permanent message/bridge deletion (via MCP tools, `beeper messages delete`, `beeper api request DELETE`, `bbctl delete`, `curl -X/--request DELETE`, or PowerShell `Invoke-RestMethod -Method Delete`) and any file-edit or shell tampering targeting `beeper_guard.py`, its vendored `guard_rules.py`, a `hooks.json` or `~/.gemini/config`.
- **Fail closed**: an unreadable hook payload or an internal guard error is answered with `deny`. The rules live in the shared guard engine (`scripts/guard_rules.py`, see [docs/HOOKS.md](../../docs/HOOKS.md)).
