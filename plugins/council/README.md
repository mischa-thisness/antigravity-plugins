<!-- oled-neon:hero:start -->
<p align="center">
  <img src="assets/hero-banner.png" alt="Executive Council — ADVERSARIAL MULTI-AGENT DELIBERATION" width="100%" />
</p>
<!-- oled-neon:hero:end -->

<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Executive Council icon" /></td>
  <td><strong>Executive Council &amp; Decision Ledger (<code>council</code>)</strong> &nbsp;·&nbsp; <code>Adversarial Multi-Agent Deliberation &amp; Tactical HUD</code><br/><sub>Evidence-first multi-round Executive Council plugin &amp; 6-tab SEP-1865 MCP App for Google Antigravity — 5 core counselor seats + 5 dynamic domain specialists, Blind R1 → Empirical Tie-Breaker → Anonymized Cross-Exam R2 → Lead Arbiter, Tier 3 Swarm War Room, and pure-stdlib SQLite WAL + FTS5 ledger</sub></td>
</tr></table>
<!-- oled-neon:plugin-header:end -->

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](../../LICENSE)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20Zero--Pip%20Stdlib-6366F1?style=flat-square)](#quick-start)
[![MCP Tools](https://img.shields.io/badge/MCP%20Tools-10%20Tools%20%2B%206--Tab%20UI-F59E0B?style=flat-square)](#mcp-tools-council_ledger)
[![Personas](https://img.shields.io/badge/Personas-6%20Core%20Templates%20(model%3A%20inherit)-0EA5E9?style=flat-square)](#counselor-roster)
[![Platforms](https://img.shields.io/badge/Platforms-macOS%20%7C%20Windows%2011%20%7C%20Linux-222222?style=flat-square)](#quick-start)

[Live UI Showcase](#live-mcp-app-showcase) · [Highlights](#highlights) · [Architecture](#architecture--signal-flow) · [Adaptive Tiers](#3-adaptive-tiers) · [Counselor Roster](#counselor-roster) · [Quick Start](#quick-start) · [MCP Tools](#mcp-tools-council_ledger) · [Security & Model Discipline](#security-privacy--model-discipline) · [Changelog](CHANGELOG.md)

---

## Live MCP App Showcase

> Rendered live from `scripts/council_ui.html` with 100% synthetic zero-PII demo telemetry — works natively in Antigravity's side pane (`aux_pane`) and full-page left sidebar (`global`) as **"Council Ledger"** (`ui://council/ledger.html`).

<p align="center">
  <img src="assets/screenshot.png" alt="Council Ledger — Live Chamber HUD, 5-Stage Telemetry Stepper, SVG Seat Topology & R1 to R2 Belief-Delta Map" width="100%" />
</p>

<p align="center">
  <img src="assets/showcase-tabs.png" alt="Council Ledger — Cross-Examination R1 to R2 Diff & Armed Risk Gates" width="100%" />
</p>

---

## Highlights

- **Evidence Before Rhetoric (Phase 0 Dossier):** Grounds every panel in primary-source facts (Cortex recall, local code/configs, and subscription-only `deep-research` sweeps) before Round 1 starts so counselors never debate guesses.
- **Anti-Groupthink Blind R1 → Stateful Anonymized Cross-Exam R2:**
  - Every counselor writes an independent **Blind Round 1** brief (stance, calibrated confidence, core thesis, assumptions, and 6-month pre-mortem) without seeing peers.
  - When R1 surfaces disputed factual premises, a **Conditional Empirical Tie-Breaker** checks primary sources before Round 2.
  - Counselors then receive an **anonymized R1 packet** (`Counselor A/B/C...`) to deliver their strongest attack, genuine concession/belief update, and falsifiable flip condition — tracking exact `R1 → R2` confidence deltas and stance shifts.
- **Tactical SEP-1865 Decision Ledger MCP App (`open_council_hub`):**
  - **Live 5-Stage Pipeline Stepper:** `00 EVIDENCE` → `01 BLIND R1` → `02 TIE-BREAK` → `03 CROSS-EXAM R2` → `04 ARBITER RULING`.
  - **Interactive SVG Seat Topology & Belief-Delta Map:** Click any counselor node to inspect R1 vs. R2 positions, pre-mortem failure modes, attacks, concessions, and flip conditions.
  - **6 Zero-Dead-Click Views:** `Chamber`, `Cross-Exam` (Fault-Line Arbitration Matrix + full seat-by-seat R1→R2 diff), `Evidence`, `Gates & Risk` (clickable `ARMED / PASSED / MITIGATED / TRIGGERED` state toggles + retrospective audit log), `Ledger` (sub-5ms FTS5 searchable archive), and `Calibration` (belief-shift rate, Type 1/2 door split, and seat performance).
  - **1-Click Opt-In Cortex Memory Commit & Native Artifact Reader:** Every Tier 2/3 decision writes a human-readable Markdown Decision Artifact (`council_<slug>.md`) openable directly in Antigravity's side pane, and offers explicit human-approved logging into Cortex Memory & Knowledge Graph.
- **Hard Model Discipline (`model: inherit`):** Every counselor persona, tie-breaker, researcher, and Lead Arbiter strictly honors the user's selected model — never silently downgrading or swapping models.
- **Zero External Dependencies:** Pure Python 3.9+ stdlib SQLite WAL + FTS5 + stdio JSON-RPC MCP server across **macOS**, **Windows 11**, and **Linux**.

---

## Architecture & Signal Flow

<p align="center">
  <img src="assets/architecture.png" alt="Executive Council Architecture & Adversarial Deliberation Flow" width="100%" />
</p>

---

## 3 Adaptive Tiers

Invoke `/council` in plain English (or pass explicit flags like `tier=quick|deep|swarm`, `deep_research=on|off`, `specialists=security,capital`):

| Tier | Best For | Engine | Roster & Protocol |
| :--- | :--- | :--- | :--- |
| **Tier 1 · Quick** | Reversible Type 2 choices, single-file/rule/hook audits | `run_workflow` | 3 core seats (`architect`, `operator`, `contrarian`) · Blind R1 → Lead Arbiter |
| **Tier 2 · Deep** *(default)* | Architecture, specs, investments, strategy, cross-repo plans | `deep-research` + `run_workflow` | **5 core seats** + **0–2 dynamic specialists** · Phase 0 Evidence → Blind R1 → Empirical Tie-Breaker → Anonymized Cross-Exam R2 → Lead Arbiter + Markdown Decision Artifact |
| **Tier 3 · Swarm War Room** | Irreversible Type 1 doors, multi-domain bets, live PoC spikes | `deep-research` + `swarm` | 5 core + 0–2 specialists on a live shared message board · Peer `@mention` interrogation · Optional `workspace="share"` PoC spikes · Human-in-the-loop steering |

---

## Counselor Roster

All 6 core counselor prompt templates live under `skills/council/references/personas/council-*.md` (loaded inline by `skills/council/scripts/council_lib.py` via `run_workflow` so they add zero permanent global subagent prompt overhead while strictly enforcing `model: inherit`).

### Core 5 Seats + Lead Arbiter

| Seat Key | Persona Template | Primary Lens | Signature Question |
| :--- | :--- | :--- | :--- |
| `architect` | `council-architect` | Structural invariants, scalability, failure boundaries, compounding | *"What breaks at 10x scale or after 2 years of compounding?"* |
| `operator` | `council-operator` | Shipping velocity, simplicity, leverage, TCO & maintenance burden | *"What is the 20% move that captures 80% of value this week?"* |
| `contrarian` | `council-contrarian` | Pre-mortem failure modes, regressions, security & lock-in traps | *"Assume this failed catastrophically in 6 months — what killed it?"* |
| `auditor` | `council-auditor` | Primary-source verification, base rates, falsifiability, opportunity cost | *"Which premise is unverified, and what empirical check disproves it?"* |
| `advocate` | `council-advocate` | Ergonomics, cognitive load, aesthetic craft, real human joy of use | *"Will the principal actually enjoy living with this day to day?"* |
| `arbiter` | `council-arbiter` | Decisive synthesis, fault-line rulings, runner-up steelman, armed kill criteria | *"What is the decisive ruling, and what falsifiable gate invalidates it?"* |

### Dynamic Domain Specialists (Draft 0–2 per Deliberation, Max 7 Seats)

| Seat Key | Title | Draft When Decision Involves... |
| :--- | :--- | :--- |
| `capital` | **Capital & ROI Allocator** | Budgets, subscriptions, GPU/cloud burn, pricing, build-vs-buy economics |
| `statutory` | **Statutory & Privacy Counsel** | Legal exposure, privacy/PII, CCPA/CPRA, open-source licenses, contracts |
| `security` | **Security Threat Modeler** | Auth flows, network/homelab exposure, credentials, sandbox & MCP attack surface |
| `scientific` | **Formal & Scientific Auditor** | Lean 4 proofs, math/physics claims, benchmarks, negative controls |
| `strategist` | **Second-Order Strategist** | Multi-year product/monorepo bets, irreversible ecosystem positioning |

---

## Quick Start

### 1. Install the Plugin

From the root of [`antigravity-plugins`](../../README.md):

```bash
# Preview install first (resolves python3 & $HOME automatically)
python3 install.py install --plugins council --dry-run

# Install and enable in ~/.gemini/config/
python3 install.py install --plugins council
```

On Windows PowerShell:

```powershell
python install.py install --plugins council
```

Or install directly via the [AI Agent MCP Plugin Manager](../../mcp/README.md) with `plugins_install(plugins=["council"])`.

### 2. Convene a Council or Open the Dashboard

- **Open the interactive HUD anytime:** Click **Council Ledger** in Antigravity's left sidebar or ask *"Open the Executive Council Decision Ledger dashboard"*.
- **Run a Deep Council (default):**
  > `/council Should we migrate local telemetry storage from flat JSON to embedded WAL SQLite + lazy R2 shards?`
- **Run a Swarm War Room for a Type 1 irreversible bet:**
  > `/council tier=swarm specialists=security,capital Should we consolidate 4 repos into a single public monorepo?`

---

## MCP Tools (`council_ledger`)

### Model & App Tools (5)

| Tool | Visibility | Purpose |
| :--- | :---: | :--- |
| `open_council_hub` | `model`, `app` | Open or live-refresh the 6-tab **Council Ledger** MCP App (`aux_pane` + `global` sidebar) |
| `council_session_upsert` | `model`, `app` | Create or live-update a deliberation session, seats, phase progress, and Phase 0 / tie-breaker evidence |
| `council_record_verdict` | `model`, `app` | Atomically persist the Lead Arbiter's verdict, confidence, consensus, R1→R2 seat briefs, fault lines, kill criteria, and artifact path |
| `council_ledger_query` | `model`, `app` | FTS5 search, filter (`workspace`, `tier`, `door_type`, `status`, `uncommitted_only`), and fetch calibration analytics |
| `council_decision_update` | `model`, `app` | Update post-verdict lifecycle: toggle kill-criteria gate states, log retrospective outcomes, or record opt-in Cortex Memory sync |

### App-Only UI Endpoints (5 — Hidden from Model Context)

`council_ui_bootstrap`, `council_ui_session`, `council_ui_search`, `council_ui_mutate`, and `council_ui_read_artifact` (strictly scoped to session-linked `.md`/`.txt` Decision Artifacts to prevent arbitrary file reads).

---

## Security, Privacy & Model Discipline

- **Runtime State Outside Git:** The SQLite WAL + FTS5 ledger lives strictly at `~/.config/council/ledger.db` (overridable via `COUNCIL_DB_PATH` for isolated tests) — never inside Git repositories.
- **Mandatory Write-Boundary Redaction:** `council_db.redact_secrets()` automatically strips API tokens, bearer headers, private key blocks, URL credentials, and `<private>...</private>` spans on every write path before persistence or FTS5 indexing.
- **Restricted Artifact Reader:** `council_ui_read_artifact` resolves paths strictly from recorded session `artifact_path` entries and enforces a `.md`/`.txt` allowlist (zero arbitrary path traversal).
- **Explicit Human-Approved Memory Commits:** Decisions stay local (`cortex_logged=false`) until the user explicitly confirms committing them to Cortex Memory.
- **CSP Hygiene:** `scripts/council_ui.html` enforces zero inline event handlers (`onclick=` etc.) and communicates strictly over validated SEP-1865 `postMessage` JSON-RPC.

---

## Verification

Run the isolated unit, FTS5, redaction, workflow-engine, CSP/JS syntax, and live stdio JSON-RPC test suite (runs strictly in temporary directories without touching `~/.config/council/ledger.db`):

```bash
python3 -m unittest discover -s plugins/council/tests -p "test_*.py" -v
agy plugin validate --strict plugins/council
```

---

## License

MIT License — Copyright (c) 2026 Mischa (`mischa-thisness`). See [LICENSE](../../LICENSE) and [CHANGELOG.md](CHANGELOG.md).
