<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Colab Cloud Hub icon" /></td>
  <td><strong>Bitflux</strong> (`colab-cloud-hub` v2.1) &nbsp;·&nbsp; <code>Tokens · Colab · GCP</code><br/><sub>Multi-Ultra (U1/U2/U3) AI token analytics, interactive cloud topology, live Colab GPU/High-RAM telemetry &amp; zero-overage GCP treasury</sub></td>
</tr></table>

<p align="center">
  <img src="assets/hero-banner.png" alt="Bitflux OLED x Google Neon Architecture" width="100%" />
</p>

<p align="center">
  <img src="assets/screenshot.png" alt="Bitflux Interactive MCP App Dashboard" width="100%" />
</p>
<!-- oled-neon:plugin-header:end -->

# Bitflux (`colab-cloud-hub` v2.1.0)

Unified **Multi-Ultra (`U1` / `U2` / `U3`) AI Token Quota**, **Google Colab GPU/TPU/High-RAM Compute**, and **Google Cloud (`gcloud`) Credit & Billing Guard** Mission Control MCP App across local and Peer Mesh workstations.

## What's New in v2.1.0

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
- **Version:** `2.1.0`
- **License:** MIT
