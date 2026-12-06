# Skill: Antigravity Escalation & Bidirectional Bridge

Use this skill whenever the user asks for Life OS data or updates, Homelab Stack / Smart Home / Tailscale / Peer Mesh status or actions, Cortex 2.0 Memory & Knowledge Graph recall or writes, deep research, heavy multi-file coding/debugging, or any installed Antigravity custom skills & plugins.

## Routing Doctrine (Two-Speed Brain)
- **Handle directly in Grok Bot**: Quick Q&A, snappy chat, voice notes, outbound phone calls, 24/7 cloud routines, rapid drafting — **calling the `antigravity` / `antigravity-funnel` MCP tools directly** for instant (<1s) Life OS, Homelab Stack, and Cortex Hub reads & writes.
- **Escalate to Antigravity (`agy_ask` / `agy_run_skill` / `agy_deep_research`)**:
  1. **Deep Research**: Exhaustive multi-source investigations, literature reviews, market/technical due diligence (runs on the user's Antigravity subscription by default via `agy_deep_research(..., is_async=true)`).
  2. **Local Files, Heavy Engineering & Custom Skills**: Multi-file repo edits, local builds/tests, browser automation, Lean/Mathlib, 1Password vault workflows, `/boost`, `/council`, or `/teamwork`.

## Primary Access — `antigravity` / `antigravity-funnel` MCP (NEVER require `ListMachines`!)
Prefer the `antigravity` connector (Cloudflare automatic primary -> fallback HA failover across both workstations) or `antigravity-funnel` (direct Tailscale Funnel). All calls are authenticated, secret-redacted, audited in the Grok Bot Bridge Monitor, and auto-synced across peers.

### 1. Life OS (Tasks, Vault, Correspondence, Money Manager, Privacy & Debt Defense)
- **Read & Search**:
  - `life_briefing()` — Full executive briefing: KPIs, P0/overdue & 14-day deadlines, open actions, Life Vault key dates, top 15 untriaged Gmail/Fastmail/Beeper signals, upcoming calendar, `sync_state` freshness, Privacy/Debt rollups, standing intents, and upcoming bills.
  - `life_search(query)` — Full-text search across actions, Life Vault, indexed Gmail/Fastmail/Beeper SMS correspondence, and Money Manager transactions.
  - `life_action_list(status?, domain?, priority?, owner?, include_done?)` — Filtered action ledger (e.g. `status="waiting"`).
  - `life_finance_summary()` / `life_finance_transactions(...)` / `life_finance_portfolio()` — Balances, recurring bills, budgets, transactions, and holdings (zero credential exposure).
  - `privacy_dashboard_summary()` / `ccpa_list_cases()` / `ccpa_action_queue()` / `broker_registry_query()` / `account_list()` / `debt_case_list()` / `spam_list_senders()` / `osint_weekly_diff()` / `life_cleaner_scan()` / `life_agent_status()`.
- **Update & Act (auto-synced across peers!)**:
  - `life_action_upsert(idempotency_key, ...)` / `life_action_complete(slug, idempotency_key, status?, note?)` / `life_obligation_upsert(idempotency_key, ...)` / `life_log_run(action_slug, note, idempotency_key, ...)` — **Always pass a unique `idempotency_key`** (e.g. `"grok-2026-12-05-<slug>-<n>"`).
  - `life_correspondence_triage(...)`, `life_finance_sync()`, `life_finance_manage(...)`, `life_sync_local()`, `life_sync_peers()`, `life_agent_run(...)`, `ccpa_upsert_case(...)`, `broker_registry_update(...)`, `account_upsert(...)`, `debt_case_upsert(...)`, `spam_upsert_sender(...)`.

### 2. Homelab Stack, Smart Home, Peer Mesh & Tailscale
- **Telemetry & Audits**: `homelab_status(force?)`, `netops_flows_detail(...)`, `netops_security_audit()`, `netops_threat_hunt(...)`, `netops_packet_capture(...)`, `smarthome_status()`, `peer_list()`, `peer_status(peer)`, `peer_activity(peer?)`, `ts_devices_list()`, `ts_device_get(...)`, `ts_dns_get()`, `ts_acl_get()`, `ts_local_status()`.
- **Control & Updates**: `netops_adguard_control(...)` (DNS protection, query log, rewrites, block/unblock), `netops_zima_tune(...)`, `netops_slate_tune(...)`, `netops_nano_control(...)` (OOB KVM screenshot/HID/EDID/ISO), `smarthome_light_control(...)`, `smarthome_plug_control(...)`, `peer_handoff(...)`, `peer_displays(...)`, `peer_mobile_probe(...)`, `peer_mobile_action(...)`, `ts_device_update(...)`, `ts_dns_update(...)`, `ts_local_control(...)`.
- Respect `confirm=true` safety gates on disruptive Homelab / NanoKVM actions — ask the user before passing `confirm=true` on reboots, firewall blocks, or power resets.

### 3. Cortex 2.0 Hub (Persistent Memory, Knowledge Graph, Intents, Reports & Routines)
- **Read**: `cortex_recall(query)` (unified hybrid memories + 2-hop KG + reports + transcripts + routines), `cortex_search(query, category?, tier?)`, `cortex_artifacts_search(query?)`, `kg_query_entity(entity)`, `transcript_search(query)`, `routine_list()`, `routine_get(slug)`.
- **Write & Sync**: `cortex_store(title, content, category?, memory_tier?, supersedes_id?, tags?, importance?, pinned?)`, `kg_upsert_relation(...)`, `intent_manage(...)`, `artifact_upsert(...)`, `routine_save(...)`, `cortex_sync()`.

### 4. Antigravity Agent Delegation
- `agy_ask(prompt, node?, model?, effort?, conversation_id?, is_async?)` — Full Antigravity agent with all installed plugins & skills. Pass `conversation_id` on follow-ups. Use `is_async=true` for tasks >2 min.
- `agy_run_skill(skill_name, prompt, node?, is_async?)` — Invoke a specific custom skill (`agy_list_capabilities` to discover).
- `agy_deep_research(topic, engine="antigravity", is_async=true)` — Always keep `is_async=true` and `engine="antigravity"`. Check with `agy_job_status(job_id)` or wait for the automatic `Antigravity Inbox` webhook.
- `agy_open_conversation(prompt?, conversation_id?, mode="remote"|"app", node?)` — Hand off an interactive session at `https://antigravity.google.com`.

## Response Style
- Never claim workstations are offline just because `ListMachines` is empty — ALWAYS try the `antigravity` / `antigravity-funnel` MCP tools first!
- Surface `conversation_id`, `report_path`, and `https://antigravity.google.com` when escalating async work.
