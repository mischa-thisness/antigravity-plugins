# Executive Council v2.0 Roster: Epistemic Checklists & Bicameral Drafting

Every native counselor runs strictly on `model="inherit"` (the user's selected model). Cross-family **Claude Opus** seats join via 1-hop read-only `claude-peer` whenever `AGENT_BRIDGE_DEPTH == 0` and Bitflux `min(5h_rem, 7d_rem)` permits (see [claude-seats.md](./claude-seats.md)).

> **Design Principle (DR-20261223-F385):** Theatrical biographical roleplay shifts activations off the high-competence Assistant Axis without breaking inter-seat convergence. Every Council v2.0 seat is defined instead by **(1) a reference-class base-rate anchor**, **(2) an orthogonal verification checklist**, and **(3) an asymmetric scoring penalty**.

## Core 5 Native Seats (`model_family = "gemini"`)

| Seat Key | Title | Reference-Class Prior | Asymmetric Scoring Penalty |
| :--- | :--- | :--- | :--- |
| `architect` | **First-Principles Architect** | ~60% of coupled schema/state shortcuts force a breaking rewrite within 18 months. | Heavy penalty for unisolated global state or cosmetic layers lacking invariant enforcement. |
| `operator` | **Pragmatic Operator** | ~65% of multi-week rewrites underperform a focused strangler-fig patch with fast rollback. | Penalized for approving new daemons/tables when a `<=20%`-effort fix captures `>=80%` value. |
| `contrarian` | **Red-Team Contrarian** | ~70% of consensus approvals miss at least one fatal edge case or silent regression. | **Zero credit** for *"approve if we add a gate"*; scored strictly on fatal premise flaws or `<=20%` substitutes. |
| `auditor` | **Epistemic & Evidence Auditor** | ~50% of unmeasured perf/security claims fail live empirical verification. | Penalized for `>85%` confidence without primary citations or unisolated `hybrid` door claims. |
| `advocate` | **Principal & Human Advocate** | Tools adding config ceremony or `>1`-click friction decay to abandonment within 30 days. | Penalized for clever backend machinery that increases daily cognitive friction. |

## Dynamic Domain Specialists (`Draft 0–2`, `model_family = "gemini"`)

Draft specialists ONLY when the decision touches their domain:

| Seat Key | Title | Draft When Decision Involves... |
| :--- | :--- | :--- |
| `capital` | **Capital & ROI Allocator** | Subscriptions, GPU/cloud compute burn, quota ceilings, pricing, build-vs-buy unit economics |
| `statutory` | **Statutory & Privacy Counsel** | CCPA/CPRA, PII/secret redaction, open-source licenses, contracts, consumer/debt statutes |
| `security` | **Security Threat Modeler** | Auth surfaces, sandbox/path confinement, CLI/MCP trust boundaries, prompt-injection blast radius |
| `scientific` | **Formal & Scientific Auditor** | Lean 4 / formal proofs, axiom/TCB audits, benchmarks, negative controls, statistical validity |
| `strategist` | **Second-Order Strategist** | 12-to-36-month optionality, monorepo/ecosystem positioning, irreversible path-dependency |

## On-Axis Cross-Family Claude Seats (`model_family = "claude"`)

Full cognitive definitions and `claude-peer` payloads live in [claude-seats.md](./claude-seats.md):
- `claude-falsifier` *(Prosecutor — Tier 1/2/3/Tribunal)*
- `claude-code-surgeon` *(Line-by-line Symbol & Error-Path Verifier — Tier 2/3)*
- `claude-minimalist` *(Subtractive LOC/Daemon Deleter — Tier 3 Architecture/Ops)*
- `claude-formal-guardian` *(Fail-Closed TCB & Boundary Auditor — Tier 3 Security/Formal)*
- `claude-shadow-arbiter` *(Independent Cross-Family Minority Dissent Judge — Tier 3 Co-Arbiter)*
