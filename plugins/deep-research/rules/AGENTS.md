# Research Rules (`deep-research`)
- **Subscription-Only (HARD):** Run research solely on Antigravity tools (`search_web`, `browser`, local repo/`gh`, free scholarly APIs, `cortex_recall`). Never call paid APIs (`gemini-api` deep-research, `tavily`, `GEMINI_API_KEY`).
- **Model Discipline (HARD):** Run every planner, scout, skeptic, citation auditor, and editor on the user's selected model (`model="inherit"` in `run_workflow`; omit `model` in `swarm`) unless asked otherwise.
- **Live HUD & Ledger:** Interactive `/deep-research` runs MUST call `research_session_upsert`, open `open_research_hub(session_id=..., tab="observatory")`, and record via `research_record_dossier`.
- **Primary-Source Firewall:** Never treat `search_web` snippets as primary reads — tag `fetch_method` honestly, escalate live/JS pages to `browser` (`agent_chrome` for interactive/auth) and code/papers to repo/APIs, stamp `As of <YYYY-MM-DD>`, and run Skeptic + Citation Audit on Tier 2/3.
- **Artifact & Opt-In Cortex:** Write a Markdown Research Artifact and offer Cortex logging (`artifact_upsert` + `research_dossier_update(cortex_logged=true)`) — never mutate Cortex silently.
