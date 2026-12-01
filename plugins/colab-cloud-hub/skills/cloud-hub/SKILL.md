---
name: cloud-hub
description: Open the live Colab & GCloud Mission Control dashboard, inspect active Colab GPU/CPU sessions and project run progress across local and Peer Mesh workstations, tail remote logs, stop idle Colab VMs, or view and edit combined Colab Compute Units + Google Cloud credits.
---

# Colab & GCloud Mission Control (`/cloud-hub`)

Use the `colab-cloud-hub_cloud` MCP server to monitor and control Google Colab and Google Cloud compute across your local workstation and any configured Peer Mesh hosts (macOS, Windows, and Linux) in one unified live feed.

## Primary Tools

1. **Open the Interactive Dashboard (Side Pane / Sidebar)**:
   - Call `open_cloud_hub(tab="live" | "gcloud" | "events" | "credits", host="all" | "<peer-name>", force=false)`.
   - Renders the live auto-refreshing Mission Control panel with:
     - **Combined Cloud Compute Treasury** (`Colab CUs` live USD equivalent + `GCloud` monthly/promo credits remaining + combined live `$/hr` burn & runway).
     - **Active Colab Runtimes** (automatically resolves isolated `[?]` endpoints back to real session names like `gpu-train`, `render-optix`, or `lean-build` across all hosts, with 1-click **Tail Log** and **Stop VM**).
     - **Project Runs & Progress Bars** (parses `Executing cell X/Y`, `Downloaded X/N tiles`, `Pass N [X/N]`, `[X/N] Built ...`, chunked uploads/downloads, and Cycles/GPU renders across all hosts).
     - **GCloud Fleet** (live GCE Spot/Standard VMs, estimated `$/hr` burn, Cloud Run Jobs, billing accounts).
     - **Events & Push** (unified timeline of `cloud_emit_event` pushes + `~/.config/colab-cli/history/*.jsonl`).

2. **Quick Text Status & Combined Credits**:
   - `cloud_status(force=false, include_peers=true)` — compact structured summary of active GPUs, runs, GCloud VMs, and combined burn.
   - `cloud_credits(force=false)` — live Colab CU balance + GCloud credit balance + per-GPU runway hours (`G4`, `L4`, `A100`, `H100`, `T4`, `TPU v6e-1`, `CPU High-RAM`).

3. **Live Log Tail, Special Run Pushes & Controls**:
   - `cloud_run_log(host="<peer-name>", path="...", lines=120)` — ANSI-stripped, secret-redacted live log tail from the local host or any Peer Mesh host.
   - `cloud_emit_event(project, title, status, platform, session, gpu, stage, progress_pct, detail, log_path)` — push real-time progress updates when launching special runs or projects.
   - `cloud_configure_credits(...)` — set GCloud monthly AI Ultra credit, promo/trial credit, MTD spend, Colab `$/CU` rate, or extra watched project directories (auto-mirrored to configured peers via Peer Mesh).
   - `cloud_stop_session(session, host, config_path)` — safely terminate an active Colab session to halt CU burn.

## Cross-Platform Notes

- Config & credit ledger: `~/.config/colab-cloud-hub/credits.json` (synced automatically across configured Peer Mesh hosts).
- Custom event stream: `~/.config/colab-cloud-hub/events.jsonl`.
- Optional environment variables:
  - `COLAB_HUB_HOST`: override the local host label (defaults to Peer Mesh `self` or `socket.gethostname()`).
  - `COLAB_HUB_SCAN_DIRS`: `os.pathsep`-delimited extra project root directories to scan for Colab/GCloud logs and state files (in addition to `~/Projects`, `~/Documents`, and `watch_dirs`).
  - `COLAB_HUB_PROJECT_RULES`: optional JSON dict (`{"prefix": "project-name"}`) or comma-separated `substring=project` rules for mapping session/log names to project labels.
- Peer polling uses `X-Mesh-Silent: 1` over Tailscale Peer Mesh `:8443` so zero desktop HUD banners interrupt focus.
- Peer snapshots are cached for 60 s (`COLAB_HUB_PEER_TTL_S`) and unreachable peers are skipped for 60 s (`COLAB_HUB_PEER_COOLDOWN_S`); pass `force=true` only when the user asks for fresh numbers, because it re-runs `gcloud` on every peer and the BigQuery billing queries.
