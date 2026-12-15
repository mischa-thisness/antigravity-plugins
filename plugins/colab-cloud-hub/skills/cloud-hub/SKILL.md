---
name: cloud-hub
description: Open the live Bitflux (Colab, GCloud & Token Mission Control v2.0) dashboard, inspect dual-account (U1/U2) AI token usage analytics, quota resets, smart token optimization suggestions, active Colab GPU/CPU sessions, GCloud service spend, and combined cloud credits.
---

# Bitflux — Colab, GCloud & Token Mission Control (`/cloud-hub` v2.0.0)

Use the `colab-cloud-hub_cloud` MCP server to monitor and control **Dual-Account AI Token Quotas (`U1` & `U2`)**, **Google Colab**, and **Google Cloud (`gcloud`)** across local and Peer Mesh workstations.

## Primary Tools

1. **Open the Interactive Mission Control Dashboard (Side Pane / Full-Page 4K Sidebar)**:
   - Call `open_cloud_hub(tab="overview" | "tokens" | "colab" | "gcloud" | "credits" | "events" | "glossary", host="all", force=false)`.
   - Responsive from `360px` mobile to `3840px` 32-inch 4K multi-column Bento layouts (`Auto / 1c / 2c / 3c / 4c`), featuring:
     - **Overview & Interactive Flow Map**: Clickable 3-column isometric architecture topology (`Accounts` → `Token Cache & Cloud Pools` → `Active Projects`), Dual-Account Vault cards, live Colab VMs, and top Smart Token Optimization cards.
     - **Token Analytics**: `5h` / `24h` / `7d` / `30d` breakdowns split across `U1` Primary & `U2` Secondary, 7D & 5H reset countdowns, 2% primary reserve guard, Fresh vs. KV Cache vs. Output anatomy, 14d/24h stacked charts, Unified Project Token + Compute matrix, Model Quota-Weight & Context Depth (`256K+`) histograms, and Smart Token Optimizer.
     - **Colab Compute**: Account-attributed Colab runtimes with hardware specs, datacenter regions, active runner scripts, JWT lease timers, parsed progress bars, 1-click **Tail Log**, and **Stop VM**.
     - **GCloud Fleet**: Multi-profile `gcloud` (`U1` / `U2`) matrix, BigQuery live per-service spend & promo credit table, GCE VMs, and Cloud Run jobs.
     - **Credits & Runway**: Combined Colab CU + GCloud treasury, 12-month auto-accrual countdown, and GPU/TPU runway calculator.
     - **Glossary & Tooltips**: Instant floating explainers on every metric + searchable `? Glossary` modal.

2. **Query Dual-Account Token Analytics Directly in Chat**:
   - `cloud_token_analytics(window="7d" | "24h" | "5h" | "30d", force=false)` — structured `U1`/`U2` quota tanks, reset countdowns, token velocity, per-project rankings, and quantified smart optimization suggestions.

3. **Quick Text Status, Credits, Logs & Controls**:
   - `cloud_status(force=false, include_peers=true)` — compact operational status across Colab, GCloud, and active project runs.
   - `cloud_credits(force=false)` — unified Colab CU + GCloud credit balance and per-accelerator runway hours.
   - `cloud_run_log(host="...", path="...", lines=120)` — ANSI-stripped, secret-redacted live log tail.
   - `cloud_emit_event(...)` — push milestone/progress events into the live feed.
   - `cloud_configure_credits(...)` — update GCloud auto-accrual, BigQuery export, or credit ledger (synced across Peer Mesh).
   - `cloud_stop_session(session, host, config_path)` — safely terminate an active Colab runtime to halt CU burn.
