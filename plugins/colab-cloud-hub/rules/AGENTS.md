# Colab & GCloud Rules (`colab-cloud-hub`)
- **Telemetry & Budget**: Emit `cloud_emit_event` on notable run lifecycle events; check `cloud_credits` before high-burn GPUs (G4 ~10.05, A100 ~11.77, H100 ~14.50 CU/hr).
- **Hard `$1.00` GCP Cap** (`my-gcp-project` / `<your-billing-account>`): Route heavy compute to Colab AI Ultra CUs first. Never provision paid GCP if free credits < `$10.00`; get explicit approval before enabling billable GCP APIs.
- **Teardown & Hygiene**: Stop idle/failed sessions via `cloud_stop_session` (preserve unrelated sessions like `physproof`). Distinguish live Colab CU API from `~/.config/colab-cloud-hub/credits.json`. Use `gcloud auth login --no-launch-browser` on `win-host`; never expose JWTs/OAuth/mesh tokens.
