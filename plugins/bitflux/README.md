<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Bitflux icon" /></td>
  <td><strong>Bitflux</strong> (`bitflux` v2.4) &nbsp;·&nbsp; <code>Tokens · Claude · Colab · GCP</code><br/><sub>Tri-Ultra (U1/U2/U3) + Anthropic Claude token/quota analytics, simultaneous Colab GPU/CU treasury, 90-day expiry radar, idle-GPU watchdog &amp; zero-overage GCP BigQuery guard</sub></td>
</tr></table>

<p align="center">
  <img src="assets/hero-banner.png" alt="Bitflux OLED x Google Neon Architecture" width="100%" />
</p>

<p align="center">
  <img src="assets/screenshot.png" alt="Bitflux Interactive MCP App Dashboard" width="100%" />
</p>
<!-- oled-neon:plugin-header:end -->

# Bitflux (`bitflux` v2.4.0)

Unified **Tri-Ultra (`U1` / `U2` / `U3`) AI Token Quota**, **Anthropic Claude (`Claude Desktop` + `Claude Code CLI` 5H/7D Quotas, Prompt-Cache ROI & Subscription Portfolio)**, **Simultaneous Multi-Account Google Colab GPU/TPU/High-RAM Compute Units**, and **Google Cloud (`gcloud`) Multi-Slot Billing & Credit Guard** Mission Control MCP App across local and Peer Mesh workstations.

## What's New in v2.4.0

- **First-Class Anthropic Claude Module (`claude_telemetry.py`, `cloud_claude_status`, `cloud_configure_claude`, `tab="claude"`)**:
  - Auto-detects **Claude Desktop** (installed version, live process state, non-secret MCP server names, 1-click Launch button) and **Claude Code CLI** across Linux/Omarchy, macOS, Windows, and Peer Mesh hosts.
  - Polls live **5-Hour Burst**, **7-Day Weekly**, **Opus/Sonnet Sub-Caps**, and **Extra Usage Overdraft Guard** via Anthropic's OAuth usage endpoint with strict 5-minute TTL caching, 429 backoff, and deterministic post-reset 100% rollover (zero tokens ever stored or leaked).
  - Parses local `~/.claude/projects/*/*.jsonl` transcripts with streaming-chunk deduplication by `(sessionId, message.id)` and `~/.claude/stats-cache.json` across `5h` / `24h` / `7d` / `30d` windows (fresh input, `1.25×` prompt cache writes, `0.1×` cache reads, output, API-equivalent USD, Subscription ROI, per-project & per-model tables, 14d/24h charts).
  - Adds a terracotta **Claude Vault** node to the Interactive Flow Map and a **Unified AI Subscription Portfolio & Renewal Radar** comparing Tri-Ultra (`U1`/`U2`/`U3`) vs. Claude monthly costs, renewal dates, and live remaining quotas side-by-side.

## What's New in v2.3.0

- **8× Faster Refresh When Peers Sleep + Auto Wake-Sync**:
  - `2.2s` TCP fast-fail reachability probe + `60s` sleeping-peer circuit-breaker cache eliminates `15–18s` stalls when a Peer Mesh laptop is asleep.
  - Automatically mirrors `credits.json` and isolated `colab_adc/{primary,secondary,tertiary}.json` (`chmod 0600`) when a sleeping peer comes back online (`bitflux-colab sync-peer [peer] [--pull-plugin]`).
- **90-Day "Use-It-or-Lose-It" CU Expiration Radar & Zero-PII Surplus Feed**:
  - Models Google AI Ultra's `2,500 CU/mo` (`7,500 CU/mo` = `250 CU/day` across 3× Ultra) oldest-first 90-day rollover per slot, showing exact expiring tranches + equivalent free G4/H100/A100/L4 hours.
  - Emits zero-PII machine-readable `~/.config/bitflux/surplus_budget.json` so autonomous compute schedulers burn the oldest expiring Ultra pool first.
- **Idle-GPU Orphan Watchdog & `colab.log` Bloat Guard**:
  - Flags high-burn GPU/TPU sessions (`G4`, `H100`, `A100`, `L4`, `T4`, `TPU`) idle `≥ 30 min` with a throttled Windows HUD alert, UI alert banner, and 1-click **Stop Idle GPU Now** — while strictly exempting low-burn CPU High-RAM builds.
  - Automatically rotates `~/.config/colab-cli/colab.log` to a newline-aligned `2 MB` tail whenever it exceeds `25 MB`, preserving latest GPU/TPU & region telemetry.
- **Live 3-Vault Optical Topology Beams & 3× Parallel GPU Swarm Launcher**:
  - Stamps live CU balances on every Ultra Vault (`U1`/`U2`/`U3`), scales directional optical pulse speed by live burn velocity, renders a **3× Parallel GPU Swarm Concurrency Board**, and adds **Zero-Flag Auto-Stream** (`bitflux-colab exec` → `physproof-live` telemetry) plus **1-Click `$100/mo` GCP Credit Claim + `$1.00` Cap Guard CLI** (`bitflux-colab setup-gcp-guard`).

## Highlights from v2.2.0

- **Simultaneous Tri-Ultra (`U1` / `U2` / `U3`) Colab GPU & CU Treasury (`bitflux-colab`)**:
  - Measures live Colab Compute Units, eligible GPU/TPU accelerators (`H100`, `G4 RTX PRO 6000 96GB`, `A100`, `L4`, `T4`, `TPU v6e-1`, `V5E1`), active runtimes, and hourly burn rates across all three Google AI Ultra subscriptions simultaneously using isolated per-slot `--auth adc` credentials (`~/.config/bitflux/colab_adc/<slot>.json`) and isolated session stores (`~/.config/bitflux/colab_sessions_<slot>.json`) — zero logout of `U1`, zero disruption to running sessions.
  - Ships `scripts/bitflux_colab.py` (`bitflux-colab --slot u1|u2|u3|auto`) so any project can seamlessly route GPU/CPU workloads across all 3 Ultra subscriptions (`6,000 CU/mo` combined monthly inflow).
- **Multi-Slot `gcloud` & Account-Pinned BigQuery Billing Export**:
  - Pins BigQuery billing queries to the owning credentialed account (`--account=<owner>`) so switching active `gcloud` configurations (`default` ↔ `ultra-secondary` ↔ `ultra-tertiary`) never triggers `HTTP 403`, and audits billing/credit claim status across all 3 Ultra subscriptions (`$300/mo` combined GCP credit capacity).
- **Canonical `bitflux` Plugin & Runtime Config (`~/.config/bitflux/`)**:
  - Renamed plugin slug, MCP server (`bitflux_cloud`), UI URI (`ui://bitflux/app.html`), and `/bitflux` skill cleanly from `colab-cloud-hub` to `bitflux` with transparent read fallback to `~/.config/colab-cloud-hub/`.

## Highlights from v2.1.0

- **Multi-Ultra (`U1` Primary, `U2` Secondary & `U3` Tertiary) Token & Quota Analytics (`cloud_token_analytics`)**:
  - Side-by-side `U1`, `U2`, and `U3` 7-day weekly and 5-hour burst quota meters, live reset countdowns, deterministic post-reset 100% rollover, primary reserve-floor guard, `useAiCredits` overdraft lock, and 4-node fleet alignment tracking.
  - Exact switch-interval attribution across `5h`, `24h`, `7d`, and `30d` windows: Fresh Input vs. 10×-discounted KV Cache Reads vs. Output tokens, 14-day daily & 24-hour hourly stacked `U1`/`U2`/`U3` charts, Model Quota-Weight breakdown, and Context Window Depth (`<32K` → `512K+`) histograms.
  - **Unified Per-Project Matrix**: Ranks every workspace by total & non-cached quota share, `U1`/`U2`/`U3` split, KV cache hit %, peak context depth, and live Colab VMs / `CU/hr` side-by-side.
  - **Smart Token & Compute Optimizer**: Quantified, plain-English + technical recommendations (`/compact` above 256K context, model tier right-sizing, workspace scoping, KV cache retention, and multi-pool pacing).
- **Interactive OLED × Google Neon Architecture Flow Diagram**:
  - Isometric 3-stage optical topology map (`Accounts` → `Token Cache & Cloud Pools` → `Live Projects`) with custom alpha WebP hardware sprites (`U1` Emerald, `U2` Violet, `U3` Neon Rose), animated directional flow pulses, hover/click path tracing, and a docked plain-English node inspector.
- **Deep Colab & GCloud Multi-Account Attribution**:
  - Resolves every active Colab VM's owning account slot (`U1`/`U2`/`U3`), full accelerator architecture spec (`G4 96GB Blackwell`, `H100 80GB`, `A100`, `L4`, `CPU High-RAM ~51GB`), cloud region & human location (`us-east1 · South Carolina`, `us-west4 · Las Vegas`, `europe-west4 · Netherlands`), active runner script, JWT lease remaining, and parsed progress bars.
  - Probes all `gcloud` named configurations (`default` ↔ `ultra-secondary` ↔ `ultra-tertiary`) plus live **BigQuery Per-Service Spend & Credit Attribution** (`Vertex AI`, `Compute Engine`, `Cloud Run`, etc.) with `$0.00` net-billed verification.
- **Responsive 4K-to-Mobile Viewport & Universal Legibility**:
  - Auto-scales from 1 column on phones (`360px`) and narrow side-panes to 2–3 columns on tablets/16" UHD laptops and 4-column Bento Command Walls on 32" 4K (`3840×2160`) monitors, with manual `Auto / 1c / 2c / 3c / 4c` + `Full 4K` toggles.
  - Decluttered 2-tier navigation chrome with a collapsible **Sanctioned Account Switcher Drawer**, instant `<120ms` floating glass tooltips on every metric, and a searchable **Plain-English + Technical Glossary** modal (`? Glossary`).

- **Category:** Cloud Compute & Token Analytics
- **Version:** `2.4.0`
- **License:** MIT
