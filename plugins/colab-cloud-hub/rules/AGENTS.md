# Colab & GCloud Operating Rules (`colab-cloud-hub`)
- **Live Telemetry & Pre-Check**: Emit `cloud_emit_event` on launch/checkpoint/completion of notable Colab or GCP runs. Check `cloud_credits` before high-burn GPUs (G4 ~10.05, A100 ~11.77, H100 ~14.50 CU/hr).
- **Hard `$1.00` Out-of-Pocket GCP Cap** (`my-gcp-project` / `<your-billing-account>`): Route heavy compute to Google Colab AI Ultra CUs (`5,160+ CU`) first. Never provision paid GCP resources if free subscription credits < `$10.00`; require explicit approval before enabling billable GCP APIs.
- **Teardown & Attribution**: Stop idle/failed Colab sessions via `cloud_stop_session` (never kill unrelated sessions like `physproof`). Distinguish live Colab CU API from local `~/.config/colab-cloud-hub/credits.json`.
- **Windows & Hygiene**: Use `gcloud auth login --no-launch-browser` on `win-host`. Never log/expose Colab JWTs, OAuth, or Peer Mesh tokens.
