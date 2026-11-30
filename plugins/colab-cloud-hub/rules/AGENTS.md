# Colab & GCloud Mission Control Operating Rules (`colab-cloud-hub`)

- **Always Emit Live Feed Updates for Pushed Runs**:
  - Whenever launching, pushing a project to, checkpointing, or completing a notable Google Colab (`colab` CLI) or Google Cloud (`gcloud` VM / Cloud Run) workload, call `cloud_emit_event` (project, title, status, platform, session, gpu, stage, progress_pct, log_path) so the **Colab & GCloud Mission Control** sidebar/side-pane stays live and complete.
- **Check Combined Credits & Active Burn Before Heavy Launches**:
  - Call `cloud_credits` or `cloud_status` before spinning up high-burn accelerators (`G4` RTX PRO 6000 ~10.05 CU/hr, `A100` ~11.77 CU/hr, `H100` ~14.50 CU/hr, or multi-GPU GCE Spot VMs) so the user knows remaining combined Colab CU + GCloud credit runway and active concurrent slot usage.
- **Zero-Waste Teardown & Honest Attribution**:
  - Stop idle or failed Colab sessions immediately via `cloud_stop_session` (or `colab stop -s <session>`) so idle CUs drop to `0.00/hr`. Never terminate unrelated sessions (such as long-running builds or training jobs) unless explicitly requested.
  - Always distinguish live Google Colab API Compute Units (`source: live_api`) from user-configured GCloud credits (`~/.config/colab-cloud-hub/credits.json`). Never invent unverified GCP billing balances.
- **Windows `gcloud` Safety Rule**:
  - When authenticating `gcloud` on Windows, always use `gcloud auth login --no-launch-browser` inside terminal shells to prevent Chrome profile lockfile conflicts.
- **Security Hygiene**:
  - Never display, log, or transmit Colab runtime proxy JWTs, OAuth tokens, or Peer Mesh tokens. `cloud_hub_core.py` strips tokens from all `*_colab_state.json` and log responses automatically.
