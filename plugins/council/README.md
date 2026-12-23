<!-- oled-neon:hero:start -->
<p align="center">
  <img src="assets/hero-banner.png" alt="Executive Council — ADVERSARIAL MULTI-AGENT DELIBERATION" width="100%" />
</p>
<!-- oled-neon:hero:end -->

<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Executive Council icon" /></td>
  <td><strong>Council v2.0 (<code>council</code>)</strong> &nbsp;·&nbsp; <code>Anti-Conformity Bicameral Deliberation &amp; Tactical HUD</code><br/><sub>Evidence-first multi-round Executive Council plugin &amp; 6-tab SEP-1865 MCP App — 4 adaptive tiers, 4 topologies (Roundtable, Red-Blue Tribunal, Scalable Delphi, Two-House), Stateless Full Response Anonymization, Co-STORM moderation, JSON Borda peer ranking, executable MADR v4.0 gates, Brier calibration, and pure-stdlib SQLite WAL + FTS5 ledger</sub></td>
</tr></table>
<!-- oled-neon:plugin-header:end -->

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](../../LICENSE)
[![Version](https://img.shields.io/badge/Version-2.1.0-FF5E1A?style=flat-square)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.9%2B%20Zero--Pip%20Stdlib-6366F1?style=flat-square)](#quick-start)
[![MCP Tools](https://img.shields.io/badge/MCP%20Tools-10%20Tools%20%2B%206--Tab%20UI-F59E0B?style=flat-square)](#mcp-tools-council_ledger)
[![Platforms](https://img.shields.io/badge/Platforms-macOS%20%7C%20Windows%2011%20%7C%20Linux-222222?style=flat-square)](#quick-start)

[Live UI Showcase](#live-mcp-app-showcase) · [Scoring Past Decisions](#scoring-past-decisions) · [What's New in v2.0](#whats-new-in-v20) · [Architecture](#architecture--signal-flow) · [4 Adaptive Tiers & Topologies](#4-adaptive-tiers--4-topologies) · [Counselor Roster](#counselor-roster) · [Quick Start](#quick-start) · [MCP Tools](#mcp-tools-council_ledger) · [Security & Model Discipline](#security-privacy--model-discipline) · [Changelog](CHANGELOG.md)

---

## Live MCP App Showcase

> Rendered live from `scripts/council_ui.html` with 100% synthetic zero-PII demo telemetry — works natively in Antigravity's side pane (`aux_pane`) and full-page left sidebar (`global`) as **"Council"** (`ui://council/ledger.html`).

<p align="center">
  <img src="assets/screenshot.png" alt="Council Ledger — Live Chamber HUD, 5-Stage Telemetry Stepper, SVG Seat Topology & R1 to R2 Belief-Delta Map" width="100%" />
</p>

<p align="center">
  <img src="assets/showcase-tabs.png" alt="Council Ledger — Cross-Examination R1 to R2 Diff & Armed Risk Gates" width="100%" />
</p>

---

## Scoring Past Decisions

New in v2.1: Council goes back to its old rulings and finds out whether it was right.

1. **Weekly reminder.** When you start a session, a hook checks for decisions whose revisit date or forecast deadline has passed. It speaks up at most once every 7 days, and stays silent when nothing is due.
2. **Review.** Say yes, ask *"Score my past council decisions"*, or open the **Calibration** tab. For each decision, Council lists the forecasts and the `verify_cmd` checks recorded at the time.
3. **Your approval.** Council never runs a `verify_cmd` itself. The agent is instructed to show you each command and which machine wrote it, because commands can arrive by sync, and to wait for your approval. Antigravity's own permission settings remain the hard limit.
4. **Score.** You mark each forecast yes, no, or can't tell, and the ruling right, mixed, wrong, or can't tell. Forecasts and votes are frozen once scored, so they cannot be improved in hindsight.
5. **Track record.** The Calibration tab compares how sure the council was with how often it was right, and shows which seats made the right call. Seats need 5 scored votes before they are worth comparing.

If a ruling was recorded as `APPROVE` while seats voted for Option A or B, choose the option it adopted so those votes can be scored.

To turn the reminder off, set `"enabled": false` in the installed plugin's `hooks.json`.

---

## What's New in v2.0

- **Stateless Full Response Anonymization & JSON Borda Peer Matrix:** Eliminates self-vs-peer identity obstinacy and herd anchoring by shuffling **all `N` Round-1 arguments (including `self`)** per evaluator into `Brief 1..N` (`<= 350` words each) with categorical vote headers and `%` scores stripped, scoring arguments via peer-only `[0.000, 1.000]` Borda rankings.
- **Anti-Conformity Firewall & Co-STORM Uncited-Evidence Moderator:** Bans `APPROVE_WITH_GATES` fence-sitting in Round 1, quarantines the `hybrid` door escape hatch unless the exact `1` irreversible seam is named, replaces theatrical roleplay with orthogonal epistemic audit checklists + asymmetric loss penalties, and deterministically injects uncited Phase 0 `EV-*` counter-evidence + Crux Questions before Round 2.
- **4 Adaptive Tiers, 4 Topologies & Optional Bicameral Cross-Family Seats:** Separates `quick` (1-round Rapid Triad), `standard` (DISSENT adaptive early-stop), `deep` (auto-hydrated `deep-research` `DR-*` SQLite claims + cross-family **Gemini + Claude Opus** Two-House deliberation + Shadow Dissent check), and `swarm` (War Room + empirical worktree benchmark spike).
- **Executable MADR v4.0 Gates (`verify_cmd`), Protected Minority Dissent & Pre-Registered Brier Calibration:** Preserves unrefuted minority objections in a dedicated HUD card, attaches runnable CLI/test commands to `<= 4` Go-Gates with 1-click verification dispatch, tracks binary forecasts (`forecasts` table) across a 5-bin Brier reliability curve, and splits **True Stance-Flip Rate** from **R2 Confidence Inflation**.
- **Zero-Network SQLite Schema v3 & Universal Artifact Confinement:** Auto-hydrates linked `~/.config/deep-research/ledger.db` dossiers locally, exposes pure-local `--export-snapshot` / `--merge-snapshot` hooks for cross-host sync, and safely reads `<workspace>/docs/council/` and cross-OS `Antigravity-Reports/<host>/` artifacts.

---

## Architecture & Signal Flow

<p align="center">
  <img src="assets/architecture.png" alt="Executive Council Architecture & Adversarial Deliberation Flow" width="100%" />
</p>

---

## 4 Adaptive Tiers & 4 Topologies

Invoke `/council` in plain English (or pass explicit flags like `tier=quick|standard|deep|swarm`, `topology=roundtable|tribunal|delphi|two_house`, `claude=auto|on|off`, `research_id=DR-...`, `specialists=security,capital`):

| Tier | Best For | Default Topology | Protocol |
| :--- | :--- | :--- | :--- |
| **Tier 1 · `quick`** | Reversible Type 2 choices, single-module/hook/config checks | `triad_vote` | 3 seats · **1-Round Blind Checklists** → Trimmed interval (`0` R2 cost) |
| **Tier 2 · `standard`** *(default)* | Multi-file plans, specs, isolated `hybrid` seam choices | `roundtable` | 5–6 seats · Blind R1 → **DISSENT Early-Stop** or Co-STORM + Stateless Full-Anon R2 → Arbiter |
| **Tier 3 · `deep`** *(Deep Council)* | Major architecture, capital/compute allocation, statutory/security bets | `two_house` | Linked `DR-*` hydration + Bicameral Gemini & Claude Opus + Co-STORM + Tie-Breaker + Full-Anon R2 + Borda Matrix + Shadow Dissent Check + MADR v4.0 Artifact |
| **Tier 4 · `swarm`** *(War Room)* | Type 1 irreversible doors, live steering, compiled PoC benchmarks | `tribunal` | Live shared board + Empirical Spike Worker (`workspace="share"`) + Red-Blue cross-exam |

---

## Counselor Roster

### Core 5 Native Seats (`model: inherit`)
`architect` (First-Principles Architect), `operator` (Pragmatic Operator), `contrarian` (Red-Team Contrarian — zero credit for gate-padded approval), `auditor` (Epistemic & Evidence Auditor), and `advocate` (Principal & Human Advocate).

### Dynamic Domain Specialists (`Draft 0–2`)
`capital` (Capital & ROI Allocator), `statutory` (Statutory & Privacy Counsel), `security` (Security Threat Modeler), `scientific` (Formal & Scientific Auditor), and `strategist` (Second-Order Strategist).

### Optional Cross-Family Claude Cognitive Seats (`1-Hop Leaf Seats`)
`claude-falsifier` (Prosecutor), `claude-code-surgeon` (Symbol & Error-Path Verifier), `claude-minimalist` (Subtractive Operator), `claude-formal-guardian` (Fail-Closed TCB Guardian), and `claude-shadow-arbiter` (Cross-Family Minority Dissent Judge). Degrades automatically to 100% native `model="inherit"` seats whenever `claude-peer` is absent or quota conservation is active.

---

## Quick Start

### 1. Install the Plugin

From the root of [`antigravity-plugins`](../../README.md):

```bash
python3 install.py install --plugins council --dry-run
python3 install.py install --plugins council
```

### 2. Convene a Council or Open the Dashboard

- **Open the interactive HUD anytime:** Click **Council** in Antigravity's sidebar or ask *"Open the Executive Council Decision Ledger dashboard"*.
- **Run a Standard Council (default):**
  > `/council Option A (embedded WAL SQLite) vs Option B (flat JSONL) vs 0-LOC Status Quo for local telemetry?`
- **Run a Bicameral Deep Council or Red-Blue Tribunal:**
  > `/council [tier=deep | topology=two_house | specialists=security] Evaluate our cross-host plugin sandbox architecture.`

---

## MCP Tools (`council_ledger`)

### Model & App Tools (5)

| Tool | Visibility | Purpose |
| :--- | :---: | :--- |
| `open_council_hub` | `model`, `app` | Open or live-refresh the 6-tab **Council** v2.0 MCP App (`aux_pane` + `global` sidebar) |
| `council_session_upsert` | `model`, `app` | Create or checkpoint a deliberation session, seats, Co-STORM cruxes, and Phase 0 / `DR-*` hydrated evidence |
| `council_record_verdict` | `model`, `app` | Atomically persist the Arbiter's ruling, Protected Minority Dissent, Borda-scored R1→R2 seats, fault lines, `verify_cmd` gates, Brier forecasts, and MADR v4.0 Artifact path |
| `council_ledger_query` | `model`, `app` | FTS5 search, filter (`workspace`, `tier`, `topology`, `door_type`, `status`, `uncommitted_only`), and fetch honest anti-conformity & Brier analytics; `view="review"` lists decisions ready to be scored, with the track record |
| `council_decision_update` | `model`, `app` | Update post-verdict lifecycle: toggle `verify_cmd` gate states, score binary Brier forecast outcomes (`0`/`1`), score the ruling itself (`outcome_verdict`), log retrospective outcomes, or record opt-in Cortex Memory sync |

### App-Only UI Endpoints (5 — Hidden from Model Context)

`council_ui_bootstrap`, `council_ui_session`, `council_ui_search`, `council_ui_mutate`, and `council_ui_read_artifact` (strictly confined to approved artifact roots including `<workspace>/docs/council/` and `Antigravity-Reports/`).

---

## Security, Privacy & Model Discipline

- **Strict Zero-Network Boundary:** `plugins/council` contains zero network imports (`urllib.request` forbidden by CI test) and zero `fcntl` dependencies, running identically on macOS, Windows 11, and Linux.
- **Runtime State Outside Git:** `~/.config/council/ledger.db` (`COUNCIL_DB_PATH` override) stays strictly outside Git repositories.
- **Mandatory Write-Boundary Redaction:** `council_db.redact_secrets()` strips API tokens, private keys, and `<private>...</private>` spans on every write path before SQLite or FTS5 persistence.
- **Explicit Human-Approved Memory Commits:** Decisions remain local (`cortex_logged=false`) until explicitly approved by the user.
- **CSP Hygiene:** `scripts/council_ui.html` enforces zero inline event handlers and validates inline JS via `node --check`.

---

## Verification

```bash
python3 -m unittest discover -s plugins/council/tests -p "test_*.py" -v
```

---

## License

MIT License — Copyright (c) 2026 Mischa (`mischa-thisness`). See [LICENSE](../../LICENSE) and [CHANGELOG.md](CHANGELOG.md).
