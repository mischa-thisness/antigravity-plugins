# Executive Council & Decision Ledger (`council`)

Adversarial multi-agent Executive Council plugin for Google Antigravity featuring **5 core counselor seats + 5 dynamic domain specialists**, **Phase 0 Evidence & Deep Research grounding**, **Blind Round 1 -> Empirical Tie-Breaker -> Stateful Anonymized Cross-Examination Round 2 -> Lead Arbiter**, **Tier 3 Swarm War Room mode**, and a **tactical SEP-1865 MCP App Decision Ledger HUD** backed by pure-stdlib SQLite WAL + FTS5 (`~/.config/council/ledger.db`).

## Highlights

- **Tactical Decision Ledger MCP App UI (`open_council_hub`):**
  - Auto-opens in Antigravity's side pane (`aux_pane`) and full-page sidebar (`global`) as **"Council Ledger"**.
  - **Live 5-Stage Telemetry Stepper:** `00 EVIDENCE` -> `01 BLIND R1` -> `02 TIE-BREAK` -> `03 CROSS-EXAM R2` -> `04 ARBITER RULING`.
  - **Interactive SVG Seat Topology & R1 -> R2 Belief-Delta Map:** Click any counselor node to inspect blind R1 thesis, assumptions, 6-month pre-mortem, cross-exam attack, concession/belief update, and falsifiable flip condition.
  - **6 Zero-Dead-Click Views:** `Chamber`, `Cross-Exam`, `Evidence`, `Gates & Risk` (live clickable `ARMED / PASSED / MITIGATED / TRIGGERED` persistence + retrospective outcome log), `Ledger` (FTS5 searchable archive), and `Calibration` (belief-shift rate, door split, seat telemetry).
  - **1-Click Cortex Memory Commit & Native Artifact Reader:** Offers explicit human-approved commit to Cortex Memory (`memory_store` + `artifact_upsert`) and opens the generated Markdown Decision Artifact natively in Antigravity's side pane.
- **3 Adaptive Tiers:**
  - **Tier 1 · Quick (`run_workflow`):** 3 core seats (`architect`, `operator`, `contrarian`), 1 blind round + Arbiter.
  - **Tier 2 · Deep *(default)* (`deep-research` + `run_workflow`):** 5 core seats (`architect`, `operator`, `contrarian`, `auditor`, `advocate`) + 0–2 dynamic specialists (`capital`, `statutory`, `security`, `scientific`, `strategist`), Blind R1 -> Conditional Empirical Tie-Breaker -> Stateful Anonymized Cross-Exam R2 -> Lead Arbiter + Markdown Decision Artifact.
  - **Tier 3 · Swarm War Room (`deep-research` + `swarm`):** Live shared message board, peer `@mention` interrogation, optional `workspace="share"` empirical PoC spikes, and human-in-the-loop steering.
- **Hard Model Discipline:** Always honors the user's selected model (`model="inherit"`, or omitted `model` in `swarm`) across every counselor, tie-breaker, and Lead Arbiter.
- **Zero Dependencies & Zero Secrets:** Pure Python 3.9+ stdlib across Windows 11, macOS, and Linux, with built-in regex + `<private>` redaction on every SQLite write boundary.

## Verification

```bash
python3 -m unittest discover -s plugins/council/tests -p "test_*.py" -v
agy plugin validate --strict plugins/council
```
