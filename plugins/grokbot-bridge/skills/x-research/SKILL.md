---
name: x-research
description: >-
  Search, triage, hydrate, and live-sync your personal X (Twitter) research notes — posts, emoji-tagged
  quote-posts, replies/comments with full parent context, bookmarks (+ folders), and likes — backed by
  local SQLite FTS5 (`~/.gemini/cortex/x_research.db`), Obsidian/Cortex-Vault Markdown (`Cortex-Vault/X-Research/`),
  free FxTwitter hydration, and Grok Bot's subscription-included X API bridge. Use whenever searching X
  posts/bookmarks/likes, triaging research discoveries, or syncing your X feed.
---

# X Research Vault (`/x-research`)

Local sovereign search and action engine for X (Twitter) technical discoveries, powered by **Grok Bot's subscription X tools** (`x` + `user-X`) pushing incrementally over `antigravity-mcp` (`:18791`) into `~/.gemini/cortex/x_research.db` + `~/Documents/Cortex-Vault/X-Research/`.

## MCP Tools (`grokbot-bridge_grokbot` for Antigravity · `antigravity-mcp` for Grok Bot)

1. **`x_research_search`** — Instant SQLite FTS5 + exact emoji (`👍`, `👍👍`, `🔥`, `😆`) + stream (`posts` | `quotes` | `replies` | `bookmarks` | `likes`) + author + domain + auto-tag + `action_status` + `min_signal` + date search.
2. **`x_research_get`** — Fetch full hydrated item, quoted post, parent reply chain, X Article text, link card, and expanded URLs for a single tweet ID.
3. **`x_research_stats`** — Vault overview: totals by stream, hydration progress, top emoji signals, top technical tags, top domains, top quoted authors, bookmark folders, and sync freshness.
4. **`x_research_triage`** — Update `action_status` (`inbox` | `triaged` | `actioned` | `archived` | `dismissed`), `action_priority` (`P0`–`P3`), `action_notes`, `linked_project`, or custom tags, and refresh Obsidian Markdown views.
5. **`x_research_sync`** (Antigravity) — Inspect sync watermarks (`state`), run free FxTwitter hydration (`hydrate`), regenerate Obsidian Markdown (`export`), or trigger an on-demand incremental Grok Bot sync (`trigger_grokbot`).
6. **`x_research_sync_state` / `x_research_ingest` / `x_research_hydrate`** (Grok Bot over `antigravity-mcp`) — Watermark-driven backfill and recurring live-sync sink accepting lightweight `tweet_ids`, normalized `items`, or raw X API v2 `{data, includes, meta}` pages.

## Direct CLI (`x_research.py`)

```powershell
$XR = "$env:USERPROFILE\.gemini\config\plugins\grokbot-bridge\scripts\x_research.py"
python $XR stats
python $XR search "webgpu" --emoji "👍" --limit 15
python $XR search --stream bookmarks --status inbox --sort signal --limit 20
python $XR hydrate --all --workers 6
python $XR export-vault
python $XR import-archive "C:\path\to\twitter-archive\data"
```

## Grok Bot Sync Protocol

1. Call `x_research_sync_state` to retrieve `owner_user_id`, `posts.since_id`, `recent_like_ids`, `recent_bookmark_ids`, and `fallback_needed_ids`.
2. Fetch incremental updates via Grok Bot's `x.get_users_posts(exclude="retweets", since_id=...)`, `user-X.get_users_bookmarks`, and `user-X.get_users_liked_posts` (stopping pagination once hitting known IDs).
3. Push lightweight `tweet_ids` batches into `x_research_ingest` (plus inline `items` metadata for any `fallback_needed_ids` from protected accounts or bookmark folder labels).
4. `x_research.py` auto-hydrates full text, quoted posts, parent reply chains, expanded URLs, link cards, and X Articles via `api.fxtwitter.com` and updates `Cortex-Vault/X-Research/`.
