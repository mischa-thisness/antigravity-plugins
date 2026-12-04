---
name: council
description: >-
  Convene an adversarial 3-agent Executive Council (First-Principles Architect, Pragmatic Operator,
  and Red-Team Contrarian) concurrently via run_workflow, cross-examine their arguments, and deliver
  a battle-tested synthesis. Use for high-stakes architecture, product, investment, or strategy decisions.
---

# Adversarial Multi-Agent Council (`/council`)

Surpass single-model blind spots by orchestrating structured multi-agent debate via `run_workflow`:

1. **Read `run-workflow` Skill** if you have not yet loaded its `parallel` / `phase` primitives in this session.
2. **Execute a Two-Phase Workflow**:
   - **Phase 1 (`parallel`)**: Dispatch three independent `agent()` instances simultaneously on the user's question:
     - `First-Principles Architect`: Optimizes for long-term scalability, clean abstractions, and theoretical soundness.
     - `Pragmatic Operator`: Optimizes for immediate shipping velocity, simplicity, leverage, and maintenance cost.
     - `Red-Team Contrarian`: Actively hunts for hidden failure modes, security risks, lock-in traps, and false assumptions.
   - **Phase 2 (`Synthesis & Verdict`)**: Pass all three independent briefs to a Lead Arbiter step (or synthesize directly) to resolve disagreements with concrete trade-offs and a decisive recommendation.
3. **Deliver Clear Actionability**:
   - Present Consensus Points, Key Fault Lines, Mitigations for Red-Team Risks, and the Recommended Execution Plan.
