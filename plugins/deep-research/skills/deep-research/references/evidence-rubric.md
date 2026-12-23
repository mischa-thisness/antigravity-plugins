# Prospective Epistemic Firewall, Proper-Scoring Rubric & Next-Wave Intelligence (v3.5)

## Source Tier Hierarchy

| `source_tier` | Examples | Weight |
| :--- | :--- | :--- |
| `primary` | Official vendor/project docs, RFCs, changelogs, statutory text, court filings, live deterministic `empirical_probe` outputs | Highest |
| `academic` | Peer-reviewed papers (note preprint vs peer-reviewed), full-text LaTeXML/JATS XML, OpenAlex/Crossref verified works | Highest |
| `local_code` | Directly read source files (`file#Lstart-Lend`), git commits, unit test output, local DB queries | Highest |
| `internal_cortex` | Verified prior Cortex memories, `claims_fts` priors, or indexed local audits | High (internal) |
| `secondary` | Engineering blogs, analyst reports, news summarizing primary work (must 1-hop trace to primary) | Medium |
| `community` | Forums, Reddit, Hacker News, GitHub comments, `x_research.db` posts | Discovery lead only |

## Prospective Deterministic Invariants (`verify_evidence_pack()`)

Enforced strictly prospectively on every new dossier (historical `ledger.db` grades are never retroactively mutated):

1. **Retraction Shield:** Any claim citing a source flagged `is_retracted=True` (OpenAlex) or `retraction`/`expression_of_concern` (Crossref) is clamped to `refuted`/`contested`, `laundering_flag=True`, `confidence <= 25%`.
2. **Anti-Laundering Lattice:** A claim with `laundering_flag=True` can **never** be `verified` or `corroborated`; it is deterministically clamped to `contested` (`confidence <= 45%`).
3. **Snippet Cap:** A claim backed exclusively by `fetch_method="search_snippet"` sources is capped at `single_source` (`unverified` for `metric`/`benchmark`) and `confidence <= 55%` across *both* `tier="quick"` and `tier="deep"`.
4. **Referential Integrity (`#L`-Aware):** All empirical `source_urls` are canonicalized (stripping tracking params & `#Lstart-Lend` line anchors during matching). Unmatched orphan URLs clamp to `unverified` (`<= 45%`).
5. **Mode-Aware Corroboration & `k=1` Cut-Vertex Fragility:** `corroborated` requires `k_origins >= 2` (`>= 2` distinct publisher domains in `web`/`academic`, or `>= 2` distinct files/verification lanes `code + tests/CLI/DB` in `repo`/`hybrid`). Empirical or recommendation claims resting on `k_origins == 1` are flagged as single-point-of-failure cut vertices.
6. **Cross-Model Split Guard:** When dual-model `claude-peer --mode read` blind review disagrees with the primary Auditor on entailment, `cross_model_split=True` clamps the claim to `contested` (`<= 72%`).

## Mode-Aware Structural Evidence Grade Ceilings (Proper-Scoring De-Saturation)

Empirical verifiable categories (`fact`, `metric`, `benchmark`, `architecture`, `counter_evidence`) are scored separately from prescriptive synthesis (`recommendation`, `risk`). The LLM Auditor may downgrade below the deterministic ceiling for semantic non-entailment, **never upgrade above it**:

- **Grade `A` (`confidence <= 92%`):** `tier in ("deep", "swarm")`, `primary_ratio >= 80%`, `verified_verifiable_claims >= 75%`, `open_high_or_critical_conflicts == 0`, `high_impact_open_gaps <= 1`, `>= 1` audited counter-evidence/conflict, and `>= 3` primary origins (`web`/`academic`) or `>= 2` independent verification artifacts (`repo`/`hybrid`).
- **Grade `B` (`confidence <= 82%`; `<= 80%` max for `tier="quick"`):** `primary_ratio >= 60%`, `verified_verifiable_claims >= 50%`, `open_critical_conflicts == 0`.
- **Grade `C` (`confidence <= 68%`):** `primary_ratio >= 35%`, `verified_verifiable_claims >= 25%`.
- **Grade `D` (`confidence <= 49%`):** Below Grade `C` or empty sources/claims.

## Anti-Laundering Checklist

Flag `laundering_flag = true` whenever a claim relies on:
1. **Circular Citation:** Multiple blogs/articles repeating one unverified figure without tracing 1-hop to primary measurement.
2. **Apples-to-Oranges Microbenchmarks:** Vendor speedup claims omitting cold-start, dependency footprint, hardware parity, or dataset bias.
3. **Stale Spec Masquerading as Current:** Outdated pricing/limits/versions presented without `as_of_date` primary confirmation.
4. **Quote Drift / Scope Inflation:** `claim_text` drops qualifiers (`"beta only"`, `"synthetic"`, `"excluding ..."`) present in `evidence_quote`.
