---
name: beeper
description: Search, read, triage, react, stage silent drafts, and send messages across all connected networks in Beeper (Matrix, Google Messages RCS/SMS, WhatsApp, Signal, Telegram, iMessage) via the `beeper-bridge_beeper` MCP server, official `beeper` CLI (v0.6.4), and sub-5ms offline SQLite FTS5 (`BeeperTexts/index.db`) across macOS, Windows, and Linux. Use whenever working with Beeper, SMS/RCS texts, 2FA/OTP codes in messages, or cross-network chat threads.
---

# Beeper Messaging Skill (macOS / Windows / Linux)

## 1. Architecture & 3-Tier Execution Ladder

Beeper Desktop binds its local Client API strictly to `http://127.0.0.1:23373` (`remote_access: false`). Both Cloud bridges (`Hungryserv`) and strictly local On-Device / macOS `iMessage` bridges are unified here:

1. **Tier 1 — `beeper-bridge_beeper` MCP Tools (Preferred Structured Interface)**:
   - Lazy-loaded MCP server (`~/.gemini/config/plugins/beeper-bridge/scripts/beeper_mcp.mjs`).
   - Prioritizes `BEEPER_ACCESS_TOKEN` env var, then optional 1Password (`op://${OP_VAULT}/Beeper Desktop API/token`, default `OP_VAULT="Bot"`) or `@beeper/cli`'s native `desktop-db` local session, auto-starts Beeper Desktop silently (`open -gj -a "Beeper Desktop"` on macOS; detached hidden `Beeper.exe` on Windows), falls back to offline SQLite FTS5 when Beeper is closed, and proxies over Tailscale Peer Mesh when local Beeper Desktop is offline and a peer is configured.
2. **Tier 2 — Official First-Party CLI (`beeper` `v0.6.4`)**:
   - Discovered automatically across macOS (`/opt/homebrew/bin/beeper`), Windows (`%APPDATA%\npm\beeper.cmd`, WinGet, `PATH`), and Linux (`/usr/local/bin/beeper`, `~/.local/bin/beeper`, `PATH`).
   - Authenticated via `beeper setup --local` (`~/.beeper/config.json` -> `defaultTarget: "desktop"`).
   - **Important Flag Ordering**: Pass `--read-only` and `--json` *after* the subcommand (`beeper chats list --read-only --json`, **not** `beeper --read-only chats list`).
3. **Tier 3 — Sub-5ms Offline SQLite FTS5 (`BeeperTexts/index.db`)**:
   - Works even when Beeper Desktop is quit. Always pass `?mode=ro&immutable=1` when `-shm` is absent (Beeper closed) or `?mode=ro` when running to avoid `SQLITE_CANTOPEN (14)` on WAL headers.
   - Default paths:
     - **macOS:** `~/Library/Application Support/BeeperTexts/index.db`
     - **Windows:** `%APPDATA%\BeeperTexts\index.db`
     - **Linux:** `~/.config/BeeperTexts/index.db`

## 2. Configuration & Environment Variables

- `BEEPER_ACCESS_TOKEN`: Highest-priority Desktop API Bearer token (`Settings -> Integrations -> Approved connections`).
- `OP_VAULT`: Optional 1Password vault name (default: `Bot`) for `op://${OP_VAULT}/Beeper Desktop API/token`.
- `BEEPER_PEER`: Optional peer name from `~/.config/antigravity-mesh/peers.json` for remote Peer Mesh proxying (auto-selects the first peer with `beeper: true` or `os: "darwin"` if unset).
- `BEEPER_SELF_CHAT_ID`: Optional Matrix `Note to self` room ID (or find via `beeper_search_chats`).

## 3. All 20 MCP Tools (`call_mcp_tool` -> `ServerName: "beeper-bridge_beeper"`)

- **Diagnostics, Auth & Bridges (3)**:
  - `beeper_status` — Desktop API health, auth tier, accounts, stuck unsent messages, CLI readiness, SQLite index stats
  - `beeper_configure_token` — Verify & store Desktop API Bearer token into `op://${OP_VAULT}/Beeper Desktop API/token`
  - `beeper_list_accounts` — List all connected chat accounts/bridges
- **Unified, Chat, Message, Contact & Offline Search (6)**:
  - `beeper_search` — Unified instant search across chats, group participants, and messages
  - `beeper_list_chats` — List recent chats with unread counts and previews
  - `beeper_search_chats` — Filter chats (`query`, `inbox`, `unreadOnly`, `type`, `scope`, `accountIDs`, `labelID`, `includeMuted`, timestamps)
  - `beeper_search_messages` — Filtered message search (`query`, `chatIDs`, `accountIDs`, `chatType`, `sender`, `mediaTypes`, `dateAfter`/`dateBefore`, auto-falls back to SQLite FTS5)
  - `beeper_offline_fts_search` — Direct parameterized SQLite FTS5 search (`query`, `protocol`, `limit`) including voice-note transcripts
  - `beeper_search_contacts` — Search merged contacts & live handle lookup on an `accountID`
- **Reading & Media (3)**:
  - `beeper_get_chat` — Full metadata, capabilities, active draft, reminder, and participants for a `chatID`
  - `beeper_list_messages` — Read chronological message history (`chatID`, `cursor`, `direction`)
  - `beeper_download_attachment` — Decrypt and download `mxc://` or `localmxc://` attachment to local disk
- **Messaging & Drafts (5)**:
  - `beeper_send_message` — Send text/Markdown, reply (`replyToMessageID`), or local file/voice attachment (`filePath`, `asVoiceNote`)
  - `beeper_stage_draft` — Zero-Hijack silent draft stager (`chatID`, `text`, `filePath`, `clear`, `overwrite` — preserves existing human-typed drafts unless `overwrite: true`)
  - `beeper_start_chat` — Resolve `phoneNumber` (E.164), `email`, `username`, or `userID` on `accountID` and start/open a 1:1 chat
  - `beeper_edit_message` — Edit text of a previously sent message
  - `beeper_delete_message` — Permanently delete a message (`forEveryone` optional; gated by `beeper_guard.py` confirmation hook)
- **Triage & Organization (3)**:
  - `beeper_react` — Add or remove an emoji reaction (`reactionKey`, `remove`)
  - `beeper_update_chat` — Mark read/unread (`markRead`), `isArchived`, `isPinned`, `isMuted`, `isLowPriority`, `title`, `messageExpirySeconds`
  - `beeper_set_reminder` — Set or clear (`clear: true`) a chat follow-up reminder (`remindAt`, `dismissOnIncomingMessage`)

## 4. High-Speed CLI Recipes (`beeper`)

```bash
# List unread primary inbox chats as JSON
beeper chats search --inbox primary --unread-only --read-only --json

# Search messages across all networks (or grab latest 2FA OTP code)
beeper messages search "code" --limit 10 --read-only --json

# Read thread context around a message
beeper messages list --chat "!chatID:beeper.local" --limit 25 --read-only --json

# Send a text or file attachment
beeper send text --chat "!chatID:beeper.local" --text "On my way!" --yes --json
beeper send file --chat "!chatID:beeper.local" --file /path/to/doc.pdf --text "Attached" --yes --json

# Stage a silent background draft without stealing window focus
beeper chats draft --chat "!chatID:beeper.local" --text "Draft reply..." --yes --json

# Stream real-time incoming messages over WebSocket (/v1/ws)
beeper watch --json
```

## 5. Direct Offline SQLite FTS5 Query (When Beeper Is Closed)

Prefer `beeper_offline_fts_search` (which uses parameterized SQLite queries across macOS, Windows, and Linux). For manual inspection on macOS/Linux:

```bash
# macOS: ~/Library/Application Support/BeeperTexts/index.db
# Linux: ~/.config/BeeperTexts/index.db
DB="$HOME/Library/Application Support/BeeperTexts/index.db"
MODE=$( [ -e "${DB}-shm" ] && echo "mode=ro" || echo "mode=ro&immutable=1" )
sqlite3 -json "file://${DB// /%20}?${MODE}" "
  SELECT datetime(m.timestamp/1000,'unixepoch','localtime') AS time,
         m.protocol, m.roomID, m.isSentByMe,
         coalesce(m.text_content, json_extract(m.message, '$.text'), f.text_content) AS text
  FROM mx_room_messages_fts f
  JOIN mx_room_messages m ON f.rowid = m.id
  WHERE mx_room_messages_fts MATCH '\"invoice\"*' AND m.isDeleted = 0
  ORDER BY m.timestamp DESC LIMIT 15;
"
```
