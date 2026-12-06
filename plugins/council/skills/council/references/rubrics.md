# Executive Council Decision Rubrics & Artifact Standard

## 1. Door Classification (Reversibility)
- **`type1_irreversible` (One-Way Door):** High switching cost, public commitment, security/legal exposure, data migration, or major capital/time lock-in. Requires Deep Research, Round 2 Cross-Examination (or Tier 3 Swarm War Room), hard pre-mortem mitigations, and an explicit pilot gate before full commitment.
- **`type2_reversible` (Two-Way Door):** Easily rolled back in hours/days with low blast radius. Bias toward fast empirical pilots over endless speculation.
- **`hybrid`:** Contains one irreversible boundary (e.g., public API schema or Git history rewrite) surrounded by reversible implementation details. Isolate and harden the irreversible seam first.

## 2. Stance Vocabulary
- `APPROVE` — Proceed directly as proposed.
- `APPROVE_WITH_GATES` — Proceed, strictly contingent on named pre-mortem mitigations and Go/No-Go pilot gates.
- `PIVOT` — Reject the current framing/mechanism and adopt a superior concrete alternative.
- `DEFER_FOR_TEST` — Empirical uncertainty dominates; run a bounded cheap spike/benchmark first before deciding.
- `REJECT` — Do not proceed; downside or opportunity cost decisively outweighs upside.
- `SPLIT` *(Arbiter only)* — Panel remains genuinely split on a value judgment; present the two crisp options and the user's deciding criterion.

## 3. Epistemic Calibration Rules
- **90–100%:** Backed by live verified evidence/benchmarks and unanimous/near-unanimous post-cross-exam alignment.
- **70–89%:** Strong directional evidence with known manageable risks captured in armed kill criteria.
- **50–69%:** High uncertainty or genuine value trade-off; default toward `DEFER_FOR_TEST` or a tightly bounded pilot.
- **<50%:** Insufficient evidence — trigger Phase 0 Deep Research or empirical tie-breaker rather than guessing.

## 4. Markdown Decision Artifact Template (`council_<slug>.md`)
Every Tier 2 and Tier 3 deliberation writes a standalone Artifact following this structure:

```markdown
# Executive Council Decision Record: <Title>

> **Session:** `<CNL-YYYYMMDD-XXXX>` · **Verdict:** `<STANCE>` (`<CONF>%` · Consensus `<X/Y>`) · **Door:** `<TYPE 1 / TYPE 2>` · **Revisit:** `<YYYY-MM-DD>`

## Bottom-Line Ruling
<1–2 decisive sentences.>

## 1. Counselor Scorecard & R1 → R2 Belief Updates
| Seat | Kind | Blind R1 | Cross-Exam R2 | Δ | Key Update / Core Thesis |
| :--- | :--- | :--- | :--- | :---: | :--- |

## 2. Verified Evidence Base & Unresolved Unknowns
- `[VERIFIED]` ...
- `[UNVERIFIED / OPEN]` ...

## 3. Key Fault Lines & Explicit Rulings
### Fault Line 1: <Topic>
- **Side A (`<seats>`):** ...
- **Side B (`<seats>`):** ...
- **Arbiter Ruling:** ...

### Runner-Up Steelman
<Strongest honest argument for the rejected alternative and the exact deciding reason it lost.>

## 4. Pre-Mortem, Kill Criteria & Hard Go/No-Go Gates
- **[GO GATE]** ...
- **[KILL CRITERION]** ...
- **[PRE-MORTEM]** ...
- **[DISSENT TRIGGER]** ...

## 5. Recommended Pilot & Execution Sequence
1. ...
```
