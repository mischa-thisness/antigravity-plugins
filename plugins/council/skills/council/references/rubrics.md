# Executive Council v2.0 Rubrics, Calibration & MADR v4.0 Artifact Standard

## 1. Door Classification & Hybrid Quarantine
- **`type1_irreversible` (One-Way Door):** Public URL/repo archival, external statutory/legal notice, destructive data migration, security boundary expansion, or major capital lock-in. Requires Deep Research, full cross-examination, Protected Minority Dissent review, and executable pilot stop-gates.
- **`type2_reversible` (Two-Way Door):** Rollback takes minutes/hours behind local flags or git revert with zero external blast radius. Bias toward lean pilots (`quick` or early-stopped `standard`).
- **`hybrid` (Quarantined):** Permitted **ONLY** when the seat names the exact `1` irreversible boundary in `irreversible_boundary` (e.g., `"public JSON-RPC tool signature"`). If irreversible blast radius cannot be isolated behind a reversible adapter, classify as `type1_irreversible`.

## 2. Anti-Conformity Stance Rules
- **Round 1 (`APPROVE_WITH_GATES` Banned):** Seats must commit to a directional stance (`APPROVE`, `REJECT`, `PIVOT`, `DEFER_FOR_TEST`, `OPTION_A`, `OPTION_B`). Execution gates belong to post-clash arbitration, not Round-1 fence-sitting.
- **Round 2 (Full Response Anonymization & Borda Ranking):** All `N` R1 arguments (including `self`) are shuffled per evaluator into `Brief 1..N` (`<= 350` words each) with stance headers and `%` scores stripped. Evaluators rank `Brief 1..N` best-to-worst in `brief_ranking` (aggregated into peer-only `[0.000, 1.000]` Borda scores) and shift stance **only** when a verified `EV-*` or `file:line` citation falsifies an R1 premise.
- **Arbiter (`SPLIT` allowed):** When a fault line turns on a genuine principal preference rather than an empirical fact, rule `SPLIT` and state the exact deciding criterion.

## 3. Interval & Brier Calibration Rules (No "Do Bayesian Math" Prompts)
- Anchor every `[conf_low, confidence, conf_high]` 80% plausibility interval to an explicit historical reference-class base rate.
- Avoid uncalibrated `88%–96%` confidence compression: `>= 90%` requires compiled/measured primary receipts with zero unresolved critical fault lines.
- Separate **action stance** from **1–3 deadline-bounded binary Brier forecasts** (`event_text`, `probability` in `[0.01, 0.99]`, `horizon_date` `YYYY-MM-DD`), scored post-hoc via $\text{BS} = \frac{1}{N}\sum (p_i - o_i)^2$.
- **Ruling score:** after the fact, the user marks a ruling `right` (1), `mixed` (0.5), `wrong` (0), or `unclear` (not counted). The ruling's `confidence` is read as the probability it was right and scored with the same formula, where `0.25` is a coin flip.
- **Seat score:** a seat that backed the ruling is held to its final confidence `c`; a seat that opposed it is held to `1 - c`. `SPLIT`, `DEFER_FOR_TEST`, and votes that cannot be compared with the ruling are left out. Do not compare seats with fewer than 5 scored votes.

## 4. MADR v4.0 Markdown Decision Artifact Template (`council_<slug>.md`)

Every Tier 2 (`standard`), Tier 3 (`deep`), and Tier 4 (`swarm`) ruling writes a standalone MADR v4.0 Decision Record:

```markdown
---
status: decided
date: YYYY-MM-DD
session_id: CNL-YYYYMMDD-XXXX
tier: deep
topology: two_house
engine: bicameral
door_type: hybrid
verdict: APPROVE_WITH_GATES
confidence: 84
consensus_ratio: 6/8
revisit_date: YYYY-MM-DD
research_dossiers: [DR-YYYYMMDD-XXXX]
---

# Executive Council Decision Record: <Title>

## Bottom-Line Ruling
<1–2 decisive sentences naming the chosen option, core rationale, and primary stop-gate.>

## 1. Considered Options & Baseline
- **Option A:** <Concrete design>
- **Option B:** <Distinct alternative>
- **0-LOC / Status Quo Baseline:** <What happens if we build nothing or ship a <=20% patch>

## 2. Counselor Scorecard, Borda Peer Quality & R1 → R2 Trajectory
| Seat | Family | Blind R1 | Cross-Exam R2 | Δ | Borda | Core Thesis / Evidence-Gated Update |
| :--- | :---: | :--- | :--- | :---: | :---: | :--- |

## 3. Fault-Line Rulings & Runner-Up Steelman
### Fault Line 1: <Topic> (`<severity>`)
- **Side A (`<seats>`):** ...
- **Side B (`<seats>`):** ...
- **Arbiter Ruling:** ...

### Runner-Up Steelman
<Strongest honest case for the runner-up option and the exact primary evidence that defeated it.>

## 4. Protected Minority Dissent & Pre-Armed Fallback
<Unrefuted minority objection preserved verbatim + exact fallback plan if its dissent_trigger fires.>

## 5. Confirmation: Executable Go-Gates (`<= 4`) & Brier Forecasts
### Executable Gates (`kill_criteria`)
1. **[GO_GATE · `<owner>`]** <Condition> — *Mitigation:* <Mitigation> · `verify_cmd`: `<command>`
2. **[DISSENT_TRIGGER · `<owner>`]** <Condition> — *Fallback:* <Fallback> · `verify_cmd`: `<command>`

### Pre-Registered Brier Forecasts (`forecasts`)
- `P = 0.XX` by `YYYY-MM-DD`: <Falsifiable binary outcome>

## 6. Recommended Pilot & Execution Sequence
1. ...
```
