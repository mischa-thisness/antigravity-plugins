# Bitflux Rules (`bitflux`)
- **Tri-Ultra + Claude (`U1`/`U2`/`U3`, `Claude`)**: `3×` Ultra 20X + Claude (`cloud_claude_status`/`cloud_configure_claude`, 5m OAuth TTL), `3×` Colab CU (`7,500/mo`, `250/d`, 90d rollover, `bitflux-colab --slot auto`, `surplus_budget.json`), `3×` `$100/mo` GCP. Check `cloud_credits` before GPUs (`G4` 10.05/`A100` 11.77/`H100` 14.50 CU/hr); log via `cloud_emit_event`.
- **Hard `$1` GCP Cap** (`my-gcp-project`/`<your-billing-account>`): Use Colab first; block paid GCP if credits < `$10`; ask before billable APIs.
- **Teardown & Hygiene**: Stop idle runs via `cloud_stop_session` (`slot`; spare `physproof`); never expose tokens.
