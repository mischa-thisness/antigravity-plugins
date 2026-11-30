---
name: deep-research
description: >-
  Execute an autonomous, multi-agent Deep Research investigation with parallel Explorer tracks
  and an adversarial Citation & Assumption Verifier via run_workflow. Use when the user asks for
  deep research, comprehensive market/technical due diligence, literature synthesis, or exhaustive
  reports.
---

# Multi-Agent Adversarial Deep Research (`/deep-research`)

Surpass OpenAI Deep Research and Perplexity Multiagent by combining parallel investigation tracks with adversarial verification:

1. **Decompose into 3–6 Orthogonal Research Tracks**:
   - Track A: Primary technical specifications, papers (`pulse_search_topic`, ArXiv), and official docs.
   - Track B: Live ecosystem landscape, competitors, pricing, and recent news (`search_web`, `pulse_live_wire`).
   - Track C: Practitioner reality — GitHub repos, HN/developer postmortems, benchmarks, and failure modes.
   - Track D: Contrarian / Red-Team counterarguments and hidden risks.
2. **Fan Out Concurrently via `run_workflow`**:
   - Read the `run-workflow` skill if needed, then execute a Python workflow script using `parallel(...)` to run independent researcher agents concurrently, returning structured findings + exact source URLs.
   - Run a second `phase("Adversarial Audit")` agent that checks every major claim for primary-source backing, flags contradictions, and strips unsupported speculation.
3. **Synthesize a Publication-Grade Artifact**:
   - Write the final report to the conversation artifact directory with `write_file` (`UserFacing: true`), complete with executive summary, comparison tables, Mermaid architecture/market diagrams, explicit trade-offs, and numbered citations.
