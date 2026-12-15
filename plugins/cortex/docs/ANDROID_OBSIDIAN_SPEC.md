# Cortex 2.0 — Obsidian Markdown Network & Native Android App Contract

> **Status:** Foundation Live (`schema_version: 4`, `v2.0.0`) · **Vault Path:** `~/Documents/Cortex-Vault/`

This document specifies how Cortex 2.0 bridges **SQLite + FTS5 + Hybrid PPR** (`cortex.db`) with **Obsidian Desktop / Mobile** and a future **Native Android App** (standalone Kotlin/Jetpack Compose client or module inside `SovereignDeck`) without ever locking data in a proprietary cloud.

---

## 1. Obsidian Markdown Network Architecture (`~/Documents/Cortex-Vault/`)

Every `cortex_dream` run deterministically projects `cortex.db` into an Obsidian-native Git-tracked Markdown vault:

```text
~/Documents/Cortex-Vault/
├── .obsidian/
│   ├── app.json             # Shortest wikilinks, frontmatter visible, readable line length
│   └── graph.json           # Pre-tuned Obsidian Graph View colors by folder/tier
├── .gitignore               # Ignores workspace*.json so Obsidian pane state never pollutes git diffs
├── README.md                # Map of Content (MOC) linking Top Hubs, Profile, Active Dots, Reports
├── Profile/                 # SOUL.md, USER.md, HEARTBEAT.md, DIRECTIVES.md (Tier-0 Guardrails)
├── Memories/
│   ├── core/                # Tier-0 Core Guardrails (<slug>--M<id>.md)
│   ├── decision/            # Architectural decisions
│   ├── preference/          # Preferences
│   ├── fact/                # Domain & system facts
│   ├── lesson/              # Procedural lessons
│   └── episode/             # Dated session episodes
├── Entities/                # One hub note per KG entity with Dataview inline predicates (pred:: [[Target]])
├── Reports/<host>/          # Report cards linking into ~/Documents/Antigravity-Reports/ & Entities
├── Dots/                    # Standing Intents + check-in timeline logs
├── Routines/                # Agency Engine playbooks
├── Dream-Log/               # Nightly consolidation changelogs (YYYY-MM-DD.md)
└── Inbox/                   # Bidirectional capture drop-zone (Obsidian -> cortex.db)
```

### Bidirectional Obsidian ↔ Cortex Sync Rules
1. **Cortex → Obsidian (Generated Notes)**: Carry `generated_by: cortex-dream` in YAML frontmatter. Deterministic LF-normalized output ensures `git diff` only shows genuine knowledge changes.
2. **Obsidian → Cortex (User Notes)**:
   - Any Markdown note placed in `Inbox/*.md` — or any non-generated note with `cortex_ingest: true` in YAML frontmatter — is automatically parsed and upserted into `cortex.db` (`memories`) on the next `cortex_dream` run, then stamped `cortex_ingest: synced` + `cortex_id: <id>` so it never double-ingests.
   - User-authored notes without `generated_by: cortex-dream` are **never** overwritten or deleted by the exporter.
3. **Cross-Device Sync Options for Obsidian Mobile (Pixel 10 Pro XL)**:
   - **Option A (Direct Tailscale Bare Git)**: Bare Git remote on `homelab-host` / `mac-host` over Tailscale (`your-tailnet.ts.net`), pulled/pushed via Obsidian Git plugin or Termux `git pull --rebase` + `git push` on Pixel 10 Pro XL.
   - **Option B (Syncthing over Tailscale LAN/WAN)**: Sync `~/Documents/Cortex-Vault` directly between `win-host`, `mac-host`, and `/sdcard/Documents/Cortex-Vault` on Pixel 10 Pro XL (exclude `.git/` on mobile if using Syncthing to avoid index locks, keeping Git history authoritative on desktops).
   - **Option C (Obsidian Sync)**: Open `~/Documents/Cortex-Vault` directly as a local vault synced via Obsidian's E2EE sync.

---

## 2. Native Android App API & Offline-First Sync Contract

Cortex 2.0 embeds portable primitives directly into `cortex.db` (`schema_version: 4`) and `cortex_engine.py` so a future Kotlin / Jetpack Compose Android app plugs in cleanly with zero database refactoring:

### Portable Identifiers & Delta Sync Fields
- **`memories.uuid`** (UUIDv5 deterministic portable ID across hosts and devices)
- **`memories.memory_tier`** (`core` | `project` | `working` | `episodic`) + bi-temporal **`valid_from`** / **`valid_until`**
- **`memories.recall_count`** & **`last_recalled_at`** (CRDT max-merge counters)
- **`cortex_meta['entity_merges']`** (CRDT entity alias redirect map preventing zombie entity resurrection)
- **`intent_events`** (Dots timeline & mobile push-notification / approval feed)

### Recommended Android App Architecture (Kotlin + Jetpack Compose + Room/SQLite FTS5)
1. **Transport Layer (Tailscale-Only, Zero Public Exposure)**:
   - Talk directly to `mac-host.your-tailnet.ts.net:8443` or `win-host.your-tailnet.ts.net:8443` over the authenticated Peer Mesh HTTPS daemon (Bearer token stored in Android Keystore / EncryptedSharedPreferences), invoking `cortex_engine.py` / `cortex_sync.py` JSON commands:
     - `cortex_engine.py stats` → Dashboard & Context Budget telemetry
     - `cortex_engine.py recall "<query>"` → Instant unified hybrid recall (Memories + KG PPR + Reports + Transcripts)
     - `cortex_engine.py graph [--focus X] [--collapse-reports]` → Native Android Compose `Canvas` force/radial graph
     - `cortex_sync.py --export -` / `--merge-file` → Lossless offline-first SQLite Room/FTS5 CRDT snapshot sync!
2. **Core Mobile Surfaces**:
   - **Quick Capture Widget & Share-Sheet Target**: Voice/text quick-note → writes straight into `memories` (or `Inbox/*.md` if offline) and syncs over Tailscale.
   - **Active Dots & Approval Feed**: Material You widget (extending `SovereignDeck`) showing active Standing Intents, recent `intent_events`, and Dream Log alerts.
   - **Offline Vault & Graph Explorer**: Local SQLite FTS5 cache on-device + touch-native pan/zoom Compose `Canvas` Knowledge Graph + Markdown report viewer (sharing the exact `~/Documents/Antigravity-Reports/` + `~/Documents/Cortex-Vault/` schemas).
