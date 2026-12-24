---
name: bitflux
description: Open the live Bitflux dashboard, inspect Tri-Ultra (U1/U2/U3) AI token usage analytics, Anthropic Claude Desktop/Code 5H/7D quotas & prompt-cache ROI, subscription renewal dates, simultaneous U1/U2/U3 Colab GPU/CPU CU pools & active sessions, multi-slot GCloud BigQuery spend, and combined cloud credits.
---

# Bitflux (`/bitflux` v2.4.0)

Use the `bitflux_cloud` MCP server to monitor and control **Tri-Ultra AI Token Quotas (`U1`, `U2` & `U3`)**, **Anthropic Claude (`Claude Desktop` + `Claude Code CLI` 5H/7D Quotas, Prompt-Cache ROI & Subscription Portfolio)**, **Simultaneous Google Colab GPU/TPU/High-RAM Compute Unit Pools (`U1`/`U2`/`U3`)**, and **Google Cloud (`gcloud`)** across local and Peer Mesh workstations.

## Primary Tools

1. **Open the Interactive Bitflux Dashboard (Side Pane / Full-Page 4K Sidebar)**:
   - Call `open_cloud_hub(tab="overview" | "tokens" | "claude" | "colab" | "gcloud" | "credits" | "events" | "glossary", host="all", force=false)`.
   - Responsive from `360px` mobile to `3840px` 32-inch 4K multi-column Bento layouts (`Auto / 1c / 2c / 3c / 4c`), featuring:
     - **Overview & Interactive Flow Map**: Clickable 3-column isometric architecture topology (`Accounts + Claude Vault` → `Token Cache & Cloud Pools` → `Active Projects`), Multi-Ultra Vault cards (`U1` / `U2` / `U3`), live Colab VMs, and top Smart Token Optimization cards.
     - **Token Analytics**: `5h` / `24h` / `7d` / `30d` breakdowns split across `U1` Primary, `U2` Secondary & `U3` Tertiary, 7D & 5H reset countdowns, 2% primary reserve guard, Fresh vs. KV Cache vs. Output anatomy, 14d/24h stacked charts, Unified Project Token + Compute matrix, Model Quota-Weight & Context Depth (`256K+`) histograms, and Smart Token Optimizer.
     - **Claude Module (`tab="claude"`)**: Detects Claude Desktop & Claude Code CLI across Peer Mesh hosts, polls live 5H/7D/Opus/Sonnet OAuth quotas (5-min safe TTL + 429 backoff + post-reset rollover), tracks Extra Usage overdraft guard, parses deduplicated `~/.claude/projects/*/*.jsonl` token & prompt-cache anatomy (`1.25×` write vs `0.1×` read), computes Subscription ROI vs API-equivalent USD, displays the **Unified AI Subscription Portfolio & Renewal Radar (Tri-Ultra vs. Claude)**, and provides 1-click Launch Claude + Plan Config sync.
     - **Colab Compute**: Account-attributed Colab runtimes with hardware specs, datacenter regions, active runner scripts, JWT lease timers, parsed progress bars, **3× Parallel GPU Swarm Concurrency Board**, **Idle-GPU Watchdog**, 1-click **Sync Tri-Ultra to Peer**, **Tail Log**, and **Stop VM**.
     - **GCloud Fleet**: Multi-profile `gcloud` (`U1` / `U2` / `U3`) matrix, BigQuery live per-service spend & promo credit table, GCE VMs, and Cloud Run jobs.
     - **Credits & Runway**: Combined Colab CU + GCloud treasury (`7,500 CU/mo` across 3× Ultra), **90-Day CU Expiration Radar** + `~/.config/bitflux/surplus_budget.json`, 1-click `+$100/mo` GCP benefit links + `bitflux-colab setup-gcp-guard`, 12-month auto-accrual countdown, and GPU/TPU runway calculator.
     - **Glossary & Tooltips**: Instant floating explainers on every metric + searchable `? Glossary` modal.

2. **Query Multi-Ultra & Claude Token Analytics Directly in Chat**:
   - `cloud_token_analytics(window="7d" | "24h" | "5h" | "30d", force=false)` — structured `U1`/`U2`/`U3` quota tanks, reset countdowns, token velocity, per-project rankings, and quantified smart optimization suggestions.
   - `cloud_claude_status(window="7d" | "24h" | "5h" | "30d", force=false, include_peers=true)` — Claude Desktop/CLI runtime, live 5H/7D/Opus/Sonnet OAuth quotas, prompt-cache ROI, per-project & per-model usage, and unified Tri-Ultra vs. Claude subscription renewal calendar.
   - `cloud_configure_claude(...)` — update `~/.config/bitflux/claude_config.json` (plan tier, monthly cost, billing day, status, Extra Usage guard, manual quota snapshot) and mirror to online peers.

3. **Quick Text Status, Credits, Logs & Controls**:
   - `cloud_status(force=false, include_peers=true)` — compact operational status across Colab, GCloud, and active project runs.
   - `cloud_credits(force=false)` — unified Colab CU + GCloud credit balance and per-accelerator runway hours.
   - `cloud_run_log(host="...", path="...", lines=120)` — ANSI-stripped, secret-redacted live log tail.
   - `cloud_emit_event(...)` — push milestone/progress events into the live feed.
   - `cloud_configure_credits(...)` — update GCloud auto-accrual, BigQuery export, or credit ledger (synced across Peer Mesh).
   - `cloud_stop_session(session, host, config_path)` — safely terminate an active Colab runtime to halt CU burn.
