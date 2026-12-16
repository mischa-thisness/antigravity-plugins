<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Cortex icon" /></td>
  <td><strong>Cortex (<code>cortex</code> v2.6.0)</strong> &nbsp;·&nbsp; <code>Memory, Knowledge Graph &amp; Agency</code><br/><sub>Bicameral SQLite FTS5 + Hybrid RRF + HippoRAG PPR vault, 60fps Knowledge Graph Studio, zero-PII <code>/wrap</code> doc publisher, Routines, X Research tab &amp; cross-peer sync — pure Python stdlib</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Cortex Interactive MCP App Dashboard" width="100%" />
</p>
<!-- oled-neon:plugin-header:end -->

# Cortex (`cortex` v2.6.0)

Bicameral persistent memory, bi-temporal Knowledge Graph Studio, cross-peer Markdown Reports registry, FTS5 transcript time-travel, Routines (`/routine`), `/evolve`, `/wrap` zero-PII session documentation publishing, and deterministic `PreToolUse` safety guards for Google Antigravity — built in **pure Python 3.9+ standard library** with zero pip dependencies. *(Renamed from `cortex-memory`, consolidating `agency-engine`.)*

---

## Key Capabilities

- **Bicameral Memory & Hybrid RRF Retrieval (`cortex_engine.py`, `cortex_mcp.py`):**
  - Combines editable identity/context files (`SOUL.md`, `USER.md`) with a tiered SQLite WAL + FTS5 semantic vault (`core`, `project`, `working` with `valid_until` expiry, `episodic`) and `supersedes_id` lineage.
  - **Hybrid RRF Search:** Fuses SQLite FTS5 BM25 + Local Semantic Sketch + **HippoRAG 2-Hop Knowledge Graph Personalized PageRank (PPR)** in a single `cortex_recall` call, with `<=4`-character short-acronym FTS5 precision and automatic secret + `<private>` redaction across all writes, mirrors, and exports.
- **Knowledge Graph Studio 2.6 (`cortex_hub_ui.html`, `cortex_engine.py`):**
  - 60fps canvas with spatial-grid collision-free pre-warmed physics (zero startup explosion), **Smart Auto Density** (`Auto` / `All` / `Core 2+` / `Major 3+` / `Superhubs 5+`), geometric entity shapes/monograms (`HW`, `GIT`, `DOC`, `PLG`), **curved parallel/bidirectional Bezier edges** with direct hover & click inspection (full `notes` & temporal provenance), collision-free pill-framed labels, **4 layouts** (`Force Network`, `Type Clusters` with halos, `Radial Hubs`, `Hierarchy Rings`), smooth camera flight, corner Minimap, entity autocomplete, Top Hubs quick-jump strip, inspector breadcrumbs, and a **BFS Shortest-Path Explorer**.
- **Adaptive 4K-to-Mobile SEP-1865 Studio (`open_cortex_hub` / `ui://cortex/hub.html`):**
  - Responsive layouts from 360px mobile (sticky bottom nav + slide-over readers) to 32-inch 4K displays (`Auto / Split / Grid`, `Aa` text scaling, 2–3 column master grids, bounded `82ch` Markdown prose readers with `>=1950px` Lineage & Metadata rail).
  - **Visual Guide & Glossary (`cortex_ui_visual_guide`):** Lazy-loaded `? Guide` modal featuring **4 OLED × Neon WebP architectural blueprints** (`guide_architecture.webp`, `guide_taxonomy.webp`, `guide_retrieval.webp`, `guide_viewports.webp`), Quick Decision Matrix, Symbology Legend, and a searchable **24-term A–Z Glossary**.
  - **Modular X Research Tab (`cortex_x_research_ext.py`, `cortex_x_research_ui.html`):** Browse, filter by emoji/topic, triage, and 1-click promote hydrated X posts/bookmarks (`~/.gemini/cortex/x_research.db`) directly into Cortex Memory and the Obsidian Vault.
- **Ranged Line-Cursor `artifact_read` & Cross-Peer Reports Registry (`cortex_artifacts.py`):**
  - Indexes Markdown reports, Council verdicts, and Deep Research dossiers across local workspaces and mirrored `~/Documents/Antigravity-Reports/` (`<2.5 MiB` guard).
  - Lazy `artifact_read` (`from_line`, `lines=120`, `12,000c` whole-line cap, `next_from` cursor, `#Lstart-Lend` citations) runs full-file `redact_secrets()` + `<private>` stripping **before** slicing with path confinement.
- **Automatic Zero-PII Session Doc Publishing (`/wrap`, `scripts/publish_session_docs.py`):**
  - Discovers session Council, Deep Research, audit, and blueprint artifacts, rewrites local `file:///` links to repo-relative/GitHub URLs, strips local paths, session UUIDs, non-allowlisted emails, private IPs, and secrets (plus optional `~/.config/cortex/public_doc_redact.json` overlays), enforces a zero-PII / zero-broken-link audit gate before commit, updates `CHANGELOG.md`, runs `cortex_dream`, syncs peers, and archives the conversation cleanly (`archive_conversation.py`).
- **Deterministic Hooks, Security Firewall & `PreToolUse` Guard (`hooks.json`, `scripts/safety_guard.py`, `scripts/cortex_runtime.py`):**
  - **`SessionStart` (`session_boot.py`):** Single-SSOT 75/25 head+tail global context budgeter (`SOUL.md`, `USER.md`, Tier-0 mandates, workspace context & recently active repos) with repo-config trust firewall (`<repo>/.agents/cortex.json` bi-directional clamping) and host-owned visibility rules (`~/.gemini/cortex/settings.json`).
  - **`PreInvocation` (`active_recall_hook.py`):** Hyphen-safe word boundaries, KG edge gating, and subagent suppression.
  - **`Stop` (`capture_hook.py` → `capture_worker.py`):** Non-blocking background transcript FTS5 indexer with incremental cursor tracking.
  - **`PreToolUse` (`safety_guard.py`):** Auto-approves read-only Cortex tools, guards `SOUL.md`/`USER.md` against catastrophic truncation, blocks unsafe destructive shell/peer mutations fail-closed, and preserves `etag` CAS + rotating `.bak` shrink-guards.
- **Nightly Dreaming, Obsidian Git Vault & Peer Sync (`cortex_dream.py`, `cortex_sync.py`):**
  - Consolidates memories, optimizes FTS5 indexes, exports to an Obsidian-compatible Git Markdown vault (`~/Documents/Cortex-Vault/`), and bidirectionally syncs `cortex.db`, profile docs, and artifact mirrors across Tailscale Peer Mesh hosts (with `CORTEX_NO_SYNC=1` test isolation and anti-poisoning guards).

---

## MCP Tools (`cortex_vault` — 31 Tools)

**20 agent-callable tools** + **11 app-only UI endpoints**:
- **Memory & Recall:** `cortex_recall`, `memory_search`, `memory_store`, `profile_doc`, `cortex_dream`, `cortex_sync`
- **Knowledge Graph:** `kg_upsert_relation`, `kg_query_entity`
- **Reports & Transcripts:** `artifact_search`, `artifact_read`, `artifact_upsert`, `artifact_scan`, `transcript_search`
- **Intents & Routines:** `intent_manage`, `routine_save`, `routine_list`, `routine_get`, `routine_promote_to_skill`, `trajectory_digest`
- **Interactive UI:** `open_cortex_hub` (+ 11 app-only `cortex_ui_*` backend endpoints for the MCP App)

---

## Included Skills & Specialist Agent

| Type | Name | Purpose |
| :--- | :--- | :--- |
| Skill | [`/memory`](skills/memory/SKILL.md) | Bicameral memory management, Hybrid RRF recall, Knowledge Graph, Standing Intents & Obsidian Vault |
| Skill | [`/wrap`](skills/wrap/SKILL.md) | End-of-session zero-PII doc publisher, Git/changelog audit, Cortex distillation, Dream sync & archive |
| Skill | [`/routine`](skills/routine/SKILL.md) | Capture, parameterize, replay, promote, or schedule reusable CLI/browser/MCP routines |
| Skill | [`/evolve`](skills/evolve/SKILL.md) | Mine recent transcripts for friction & corrections to synthesize durable memories, KG edges & skills |
| Subagent | [`red-team-verifier`](agents/red-team-verifier.md) | Independent adversarial verifier for code diffs, architecture plans, security configs & research reports |

---

## Install & Verify

```bash
# From the antigravity-plugins repo root:
python3 install.py install --plugins cortex

# Run unit tests & mock-Gemini E2E verification:
python3 -m unittest discover -s plugins/cortex/tests -p "test_*.py" -v
python3 plugins/cortex/tests/e2e_agy_mock.py
```

See the root [CHANGELOG.md](../../CHANGELOG.md) for detailed `v2.2.0`–`v2.6.0` release notes and [LICENSE](../../LICENSE) (MIT).
