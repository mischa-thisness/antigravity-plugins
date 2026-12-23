# Primary-Source Tool-Routing Ladder (v3.0)

`search_web` returns discovery summaries, NOT verified primary documents. In v3.0, Phase 1 Scouts and Phase 2 Skeptics run the zero-dependency CLI `scripts/primary_fetch.py` **synchronously inside their existing tool budget**, eliminating post-run browser lag and `search_snippet` traps across Linux, macOS, and Windows 11.

## 6-Lane Primary-Source Escalation Ladder

| Lane | `fetch_method` Tag | When to Use | Tools / Commands |
| :--- | :--- | :--- | :--- |
| **Lane 0 · Cross-Dossier & Cortex Memory** | `cortex_recall` | Always run first in Step 0 (`<10 ms`) | `research_ledger_query(preflight_query=...)` (`claims_fts` priors, Poison-Well tombstones, open gaps) + `cortex_recall` + optional RO `x_research.db` (`community` leads) |
| **Lane 1 · Web Discovery** | `search_snippet` | Landscape mapping & finding primary URLs | `search_web` (use `domain` filter for official docs, RFCs, `.gov`/`.edu`) |
| **Lane 2 · Synchronous Primary Web & Isolated CDP** | `primary_read` / `browser_read` | Official docs, pricing tables, changelogs, JS/SPA pages, dead links | `python3 <plugin>/scripts/primary_fetch.py page <url> [--js]` (`urllib` -> isolated ephemeral `Target.createBrowserContext` over local CDP `:9223` with `0` shared cookies, `max_tabs=2` lock, RAM guard -> Wayback `id_` on 404). Strictly obey active host browser policies (e.g., never call built-in `browser` when host mandates external CDP). |
| **Lane 3 · Code, Repos & Security** | `repo_read` | Auditing repos, commits, PRs, licenses, CVEs | `read_file`, `git`, `gh api`, `primary_fetch.py osv --pkg PyPI:pkg@ver` |
| **Lane 4 · Zero-Key Full-Text Academic** | `academic_api` / `primary_read` | Full papers, equations, theorems, retractions, 1-hop citation traversal | `primary_fetch.py arxiv <id> [--toc \| --section "..."]` (`arxiv.org/html` -> `ar5iv` -> locked Atom); `primary_fetch.py work <doi_or_arxiv>` (`0`-credit unversioned OpenAlex DataCite singleton + Crossref retraction/license shield); `primary_fetch.py pmc <PMCID>` (NCBI `efetch` JATS XML primary -> Europe PMC fallback) |
| **Lane 5 · Empirical Falsifier Compute** | `empirical_probe` | Testable statistical, mathematical, SPDX license, HTTP latency, or benchmark claims | `python3 <plugin>/scripts/empirical_probes.py <stat-recheck\|license-firewall\|bench-http\|colab-dispatch>` or compact deterministic Python scripts in `<ArtifactDir>/scratch/probe_<slug>.py` (SHA-256 receipts in `quote_excerpt`; offload heavy GPU/Lean probes to Colab on RAM-constrained laptops) |

## Zero-Key API Hygiene Rules

1. **Always Strip arXiv Versions (`v1`/`v2`) for OpenAlex:** `10.48550/arXiv.2405.14831v1` returns `HTTP 404` on OpenAlex; `primary_fetch.py work` automatically strips `v\d+$` so singletons cost **`0` credits**.
2. **Never Burst `export.arxiv.org` or Crossref:** Parallel Scouts must route through `primary_fetch.py` (which enforces NVMe SQLite caching + file-locked `>=3.1s` arXiv spacing and `<=2` Crossref concurrency) to avoid `HTTP 429`.
3. **Progressive Disclosure on LaTeXML Papers:** Multi-MB papers (`1–2 MiB` HTML) default to `--max-chars 15000`; use `--toc` then `--section "<heading>"` or `--theorems`/`--tables` instead of dumping full papers into context.
4. **1-Source-Per-File/URL Rule:** Emit one canonical `sources[]` entry per distinct file or URL (never omnibus multi-file titles) so deterministic `verify_evidence_pack()` matches `100%` of claims.
5. **Zero Paid APIs (HARD):** Never invoke `gemini-api` deep-research agents, `tavily`, Perplexity API, or paid search keys.
