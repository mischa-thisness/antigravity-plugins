<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Colab Cloud Hub icon" /></td>
  <td><strong>Colab Cloud Hub</strong> &nbsp;·&nbsp; <code>Cloud Compute</code><br/><sub>Live Colab GPU/TPU telemetry, credit treasury & run mission control</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Colab Cloud Hub Interactive MCP App Dashboard" width="100%" />
</p>
<!-- sovereign-studio:plugin-header:end -->

# Colab & GCloud Mission Control (`colab-cloud-hub` v1.1.0)

Real-time Google Colab and Google Cloud (`gcloud`) live telemetry dashboard, project run progress parser, remote log tail viewer, and unified Colab Compute Units + GCloud credit treasury — pure Python 3.9+ stdlib MCP server & SEP-1865 interactive UI.

## Features
- **Combined Compute Treasury**: Live Google Colab Compute Unit balance (`colab usage`) combined with GCloud credits (manual ledger, recurring monthly auto-accrual with 12-month stacking/expiry, BigQuery Cloud Billing Export live auto-sync, or Cloud Billing Console verified snapshots) and per-GPU/TPU runway hours.
- **Active Colab Runtimes & Run Progress**: Resolves isolated Colab endpoints back to session names and parses live progress for notebooks (`Executing cell X/Y`), chunked transfers, batch passes, Cycles/GPU renders, and `lake build` (`[X/N] Built ...`) logs across local and Peer Mesh hosts.
- **GCloud Fleet Monitoring**: Streams active Compute Engine Standard/Spot VMs with estimated `$/hr` burn, Cloud Run Jobs, and open billing accounts via `gcloud`.
- **Safe Remote Controls**: ANSI-stripped, secret-redacted live log tails (`cloud_run_log`; only `.log`/`.jsonl`/`.txt`/`.md` files whose real path lies under `~/.config/colab-cli`, `~/.config/colab-cloud-hub`, `~/workspace`, `~/repos` or the watched project roots (`COLAB_HUB_SCAN_DIRS`, `~/Projects`, `~/Documents`, `watch_dirs`); symlinks are refused) and confirmed Colab session teardown (`cloud_stop_session`).

## Polling Cost
- **Panel**: auto-refresh defaults to 30 s (10 s / 30 s / 60 s / Paused). Only one refresh runs at a time, polling stops while the panel is hidden, and the interval doubles after each failed refresh (up to 5 minutes) until one succeeds.
- **Peers**: each Peer Mesh host is asked for a new snapshot at most once per `COLAB_HUB_PEER_TTL_S` (60 s) no matter how often the panel refreshes; an unreachable peer is skipped for `COLAB_HUB_PEER_COOLDOWN_S` (60 s). The **Refresh** button and `force=true` bypass both. Host chips show how old a peer's data is.
- **Peer side**: `cloud_hub_core.py --local-snapshot` keeps its last result in `~/.config/colab-cloud-hub/peer_snapshot.json` and reuses it for `--max-age <seconds>` (default 30; `--fresh` always collects). Peers whose Peer Mesh daemon advertises the `cloud_hub_telemetry` feature are polled through the read-only `GET /v1/telemetry/cloud-hub` endpoint, which stays out of the peer's activity log; older daemons are still polled through `/v1/exec`.
- **BigQuery billing**: queried on the hub host only (peers are asked only when the hub host has no `gcloud` login). The last successful result is kept in `~/.config/colab-cloud-hub/bq_billing_cache.json`, so `refresh_interval_min` (default 15) also holds across restarts and one-shot CLI runs.

## Configuration
- **Prerequisites**: Python 3.9+, optional [`colab` CLI](https://github.com/googlecolab/colab-cli) (`colab auth login`), and optional `gcloud` CLI (`gcloud auth login --no-launch-browser`).
- **Ledger & Events**: Stored locally at `~/.config/colab-cloud-hub/credits.json` and `~/.config/colab-cloud-hub/events.jsonl`. When [Peer Mesh](../peer-mesh) is configured (`~/.config/antigravity-mesh/peers.json`), `credits.json` mirrors automatically to peers and multi-host telemetry aggregates silently.
- **Environment Variables**:
  - `COLAB_HUB_HOST`: Override the local host identifier (defaults to Peer Mesh `self` or `socket.gethostname()`).
  - `COLAB_HUB_SCAN_DIRS`: `os.pathsep`-delimited (`;` on Windows, `:` on macOS/Linux) extra directories to scan for project logs and `*_colab_state.json` files (in addition to `~/Projects`, `~/Documents`, and `watch_dirs` in `credits.json`).
  - `COLAB_HUB_PEER_TTL_S`: Seconds a peer's snapshot is reused before that peer is asked again (default `60`, range 5-3600).
  - `COLAB_HUB_PEER_COOLDOWN_S`: Seconds an unreachable peer is left alone after a failed poll (default `60`, range 5-3600).
  - `COLAB_HUB_PROJECT_RULES`: Optional JSON object (`{"prefix": "project-name"}`) or comma-separated `substring=project` rules for mapping session and log filenames to project labels.
