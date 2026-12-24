---
name: messages
description: Search, read, triage, react, stage silent drafts, and send SMS, MMS, and RCS text messages across all 4 devices (homelab-host, win-host, mac-host, android-phone) via Cortex's unified `cortex_vault` MCP server (`messages_*` tools + `cortex_comms_search` + `cortex_recall`) backed by the self-hosted `messages-mesh` dual-path redundant mesh (`messagesd` Go libgm daemon with Active-Standby failover + SovereignDeck direct push + local offline SQLite FTS5 & SHA-256 media mirror). Use whenever checking texts, grabbing 2FA/OTP codes, opening the Messages Hub UI, drafting or sending SMS/MMS/RCS replies, or checking messaging mesh failover health.
---

# Messages Mesh — 4-Device Sovereign SMS/MMS/RCS Skill (Unified in `cortex_vault`)

## 1. Architecture & 3-Tier Execution Ladder

`cortex_vault` (Cortex v2.7+) unifies the 4-device self-hosted SMS/MMS/RCS messaging mesh directly alongside persistent memory and Fastmail/Gmail cross-channel recall:

- **Dual-Path Redundant Ingest (runtime config/data paths preserved untouched under `~/.config/messages-mesh/` & `messages.db`):**
  - **Path A (`messagesd` Go `libgm` daemon):** Deployed on `homelab-host` (Priority 1 primary), `win-host` (Priority 2 standby), and `mac-host` (Priority 3 standby) with deterministic Active-Standby failover (~45s automatic takeover, clean failback, zero `BrowserInactive` kick-wars). Captures 100% of SMS, MMS, E2EE RCS, reactions, read receipts, history, and SHA-256 mirrored media.
  - **Path B (`SovereignDeck` on `android-phone`):** Native `READ_SMS`/MMS `ContentObserver` + `NotificationListener` `MessagingStyle` capture + durable offline SQLite outbox pushing directly over Tailscale HTTPS `:8447` (`homelab-host -> win-host -> mac-host`). Continues streaming SMS/MMS + incoming RCS notifications even if Google GAIA pairing ever rotates.
- **3-Tier MCP Ladder (`cortex_vault`):**
  1. **Local `messagesd` API (`http://127.0.0.1:18793`)** — sub-5ms live reads/FTS5/writes (automatically proxies writes to the active leader or falls back to `SovereignDeck` `:1822`).
  2. **Tailscale Peer Failover (`:8447`)** — transparent HTTPS fallback if local daemon is restarting.
  3. **Direct Read-Only SQLite FTS5 (`messages.db?mode=ro`)** — guaranteed offline search/read even with zero network and daemon stopped.
- **Unified Cross-Channel Recall:**
  - `cortex_recall(query=...)` automatically includes a timeout-bounded `comms` section across SMS/MMS/RCS (`messages.db`/`messagesd`), Fastmail, and Gmail (`include_comms=True` by default).
  - `cortex_comms_search(query=..., channels=["messages", "fastmail", "gmail"])` runs parallel cross-channel lookup across texts + both email providers in one call.
- **On-Device `android-phone` (`libagy.so`):** Connects directly via native Streamable HTTP MCP (`https://homelab-host.<tailnet>.ts.net:8447/mcp`) and falls back to local `sovereigndeck` `:1822/mcp` (`pixel_messages_list`, `pixel_messages_send`) when offline.

## 2. All 16 Messages MCP Tools + Unified Comms Search (`cortex_vault`)

- **Interactive UI & Diagnostics (3):**
  - `open_messages_hub` — Open the true `#000000` OLED 3-pane Messages Hub MCP App (`ui://cortex/messages.html`: Smart-Split `People` / `Codes & Bots` / `Drafts` / `Archived`, AI Draft banners, inline composer, and 4-node failover HUD). Standalone PWA also runs locally at `http://127.0.0.1:18793`.
  - `messages_status` — 4-node mesh health, active `libgm` leader, `SovereignDeck` push lag, GAIA pairing state, and local DB/media mirror counts.
  - `messages_failover_control` — Inspect, manually promote, or cleanly yield the active `libgm` lease (`action: status|promote|yield`).
- **Reading, Search & 2FA OTPs (7):**
  - `messages_list_threads` — Filter by Smart-Split `bucket` (`people`, `codes_bots`, `drafts`, `archived`, `all`), `unread_only`, `protocol` (`rcs`/`sms`/`mms`), or `query`.
  - `messages_get_thread` — Thread metadata, participants, protocol, unread count, and active staged draft.
  - `messages_list_messages` — Chronological message stream (including reactions and locally mirrored SHA-256 media).
  - `messages_search` — Sub-5ms FTS5 full-text search across all synced SMS/MMS/RCS messages and contacts.
  - `messages_search_contacts` — Resolve contact display names or E.164 numbers.
  - `messages_get_otp` — Instantly grab the latest received 2FA/OTP verification code (optional `sender` filter).
  - `cortex_comms_search` — Parallel cross-channel search spanning SMS/MMS/RCS + Fastmail + Gmail.
- **Two-Way Messaging, Drafts, Media & Sync (7):**
  - `messages_send` — Send SMS/MMS/RCS text + optional local `file_path` attachment + `reply_to_id` (or target `phone` directly).
  - `messages_stage_draft` — Stage a silent AI reply draft visible in the UI's `Drafts` tab and orange inline thread banner (preserves existing human drafts unless `overwrite: true`).
  - `messages_start_chat` — Start or resolve a 1:1 or RCS group conversation by E.164 phone number(s).
  - `messages_react` — Add or remove an emoji reaction on an RCS/SMS message.
  - `messages_update_thread` — Mark read/unread, move Smart-Split bucket (`people`/`codes_bots`/`archived`), pin, or mute.
  - `messages_download_media` — Resolve local mirrored file path for any attachment SHA-256.
  - `messages_sync_now` — Trigger immediate delta + SHA-256 media mirror sync across all configured mesh peers.
