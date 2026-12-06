# Primary-Source Tool-Routing Ladder

Antigravity's built-in `research` subagent runs in a read-only sandbox with no direct network shell access (`search_web` returns summaries/URLs, not raw full-page documents). Never confuse a `search_web` snippet with a primary-source read.

## 5-Lane Primary-Source Escalation Ladder

| Lane | `fetch_method` Tag | When to Use | Tools / Sources |
| :--- | :--- | :--- | :--- |
| **Lane 0 · Internal Memory** | `cortex_recall` | Always run first in Phase 0 before external searches | `cortex_recall`, `artifact_search`, `research_ledger_query` |
| **Lane 1 · Web Discovery** | `search_snippet` | Landscape mapping, finding primary URLs, discovering dissenting viewpoints | `search_web` (use `domain` filter for official docs, RFCs, gov/edu) |
| **Lane 2 · Live / JS / Auth Pages** | `browser_read` | Official pricing tables, interactive docs, changelogs, PDFs rendered in browser, authenticated portals | Built-in `browser` subagent (never bypass CAPTCHAs or paywalls) |
| **Lane 3 · Code & Repositories** | `repo_read` | Comparing GitHub repos, auditing dependencies, reading exact commits/PRs/issues, inspecting local workspaces | `read_file`, `gh api`, `gh pr/issue/release view`, shallow `git clone` into conversation scratch |
| **Lane 4 · Free Scholarly APIs** | `academic_api` | Peer-reviewed papers, preprints, DOIs, citation counts, clinical trials, biomedical/physics literature | Free zero-key endpoints: arXiv API (`export.arxiv.org`), OpenAlex (`api.openalex.org`), PubMed E-utilities, Europe PMC, bioRxiv/medRxiv APIs |

## Anti-Snippet Verification Rules

1. **Discovery vs. Verification:** `search_web` discovers *where* a primary source lives; it does NOT verify exact tables, caveats, footnotes, or parameter defaults.
2. **Honest Tagging:** If a claim only came from a search summary and was not directly opened via `browser`, `repo_read`, or `academic_api`, tag its source `fetch_method="search_snippet"` and cap its verification at `single_source` or `unverified`.
3. **Browser Escalation Trigger:** Whenever a `search_snippet` claim drives a major architectural recommendation, numeric benchmark, legal/statutory deadline, or pricing comparison, add its URL to `browser_urls_needed` and verify it via a targeted `browser` pass.
4. **Zero Paid APIs (HARD):** Never invoke `gemini-api` deep-research agents, `tavily`, Perplexity API, or any paid search key.
