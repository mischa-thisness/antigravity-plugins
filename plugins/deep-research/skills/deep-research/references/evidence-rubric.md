# Evidence Rubric, Anti-Laundering Audit & Artifact Template

## Source Tier Hierarchy

| `source_tier` | Examples | Weight |
| :--- | :--- | :--- |
| `primary` | Official vendor/project docs, RFCs, release changelogs, statutory text, court filings, raw telemetry | Highest |
| `academic` | Peer-reviewed papers, arXiv/bioRxiv preprints (explicitly note preprint vs peer-reviewed), official datasets | Highest |
| `local_code` | Directly read source files, git commits, unit test output, local benchmarks | Highest |
| `internal_cortex` | Verified prior Cortex memories, decisions, or indexed local audits | High (internal) |
| `secondary` | Engineering blogs, analyst reports, news articles summarizing primary work | Medium (must trace to primary) |
| `community` | Forums, Reddit, Hacker News, GitHub issue comments, social posts | Signal only (use for failure modes & leads, not sole proof) |

## Evidence Grade Rubric (`A` – `D`)

- **Grade `A` (Decision-Ready Primary Grounding):** `>= 75%` primary/academic/local-code non-snippet sources; key claims corroborated across independent sources; Disconfirmation Skeptic completed; zero unflagged laundering; critical gaps either closed or tightly bounded.
- **Grade `B` (Solid Evidence, Minor Gaps):** `50–74%` primary sources; core thesis backed by primary docs/code, with minor secondary reliance or non-blocking unresolved gaps.
- **Grade `C` (Mixed / High Uncertainty):** `< 50%` primary sources, heavy snippet-only reliance, unresolved high-severity contradictions, or significant stale/pre-window data.
- **Grade `D` (Insufficient Evidence):** Mostly secondary/community assertions or blocked access to primary sources; do not commit irreversible decisions without follow-up verification.

## Anti-Laundering Firewall Checklist

Flag `laundering_flag = true` on any claim when:
1. **Circular Citation:** Multiple blogs/articles repeat the same statistic or benchmark without linking an original primary measurement.
2. **Apples-to-Oranges Vendor Microbenchmark:** A vendor blog claims a dramatic speedup while omitting cold-start, dependency weight, hardware parity, or dataset bias.
3. **Stale Spec Masquerading as Current:** A 2023–2024 post describes limits, APIs, or pricing that have since changed without 2025–2026 primary confirmation.
4. **Quote Drift:** The quoted claim exaggerates, drops qualifiers ("under synthetic conditions", "beta only"), or contradicts the underlying primary text.

## Markdown Research Artifact Structure

Save to `<Artifact Directory Path>/deep_research_<slug>.md`:

```markdown
# <Investigation Title>

> **As of:** YYYY-MM-DD · **Evidence Grade:** A/B/C/D · **Confidence:** NN% · **Mode:** web/repo/academic/hybrid · **Engine:** Antigravity Subscription-Only · **Session:** DR-YYYYMMDD-XXXX

## Top-Line Summary
Two crisp sentences answering the core question directly in Simplified Technical English.

## Key Findings
Organized by theme with exact quotes, numbers, dates, and inline clickable citations `[Source Title](https://...)`.

## Counter-Evidence & Contradictions
Explicit findings from the Disconfirmation Skeptic, caught citation-laundering flags, and side-by-side resolution of conflicting sources.

## Unresolved Gaps & Next Checks
| Gap / Open Question | Impact | Why Missing | Suggested Follow-Up |
| :--- | :--- | :--- | :--- |

## Source Provenance Appendix
| # | Source | Tier | Fetch Lane | Published | Key Excerpt |
| :--- | :--- | :--- | :--- | :--- | :--- |
```
