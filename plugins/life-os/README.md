<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Life OS icon" /></td>
  <td><strong>Life</strong> &nbsp;·&nbsp; <code>Personal Ops, Money &amp; Privacy (v3.5)</code><br/><sub>Cross-platform True-OLED real-life command center, Two-Tier Reconciler, Plaid Money Manager &amp; portfolio hub, 7-Pillar Privacy Command Center, 0-token inbox cleaner &amp; &lt;=180s Chrome :9223 micro-playbooks</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Life OS Interactive MCP App Dashboard" width="100%" />
</p>
<!-- oled-neon:plugin-header:end -->

# Life — Real-Life, Money & 7-Pillar Privacy Command Center (`life-os` v3.5.0)

Cross-platform (Linux, macOS, and Windows) Antigravity plugin & True-OLED container-responsive (`aux_pane` `5 + More` nav) SEP-1865 MCP App (`v3.5.0`, 100% Python 3 stdlib — zero external pip dependencies) unifying real-life operations, tri-temporal to-dos, two-tier receipt reconciliation, personal finances, investments, the **7-Pillar Privacy Command Center**, `messages-mesh` + multi-inbox triage, and bounded `:9223` task micro-playbooks:

## Core Capabilities

- **4-Layer Atomic OLED UI, Tri-Temporal Dates & Two-Tier Reconciler (`Today` & `To-Dos`)**:
  - **4-Layer Atomic Cards**: Non-destructive presentation clamping rendering 1-line Headline + Highlighted Physical Verb + interactive `substeps_json` checkboxes + 1-line provenance/Vault/grouped-sources footer, with `Today 3` focus shelf, `#000000` True-OLED tokens, `@container (max-width: 480px)` `5 + More` navigation, `j/k/x/p/s/e/c` keyboard shortcuts, and inline natural-language quick-add.
  - **Tri-Temporal Dates & 4-Lane Classifier**: Separates `snooze_until` (defer), `planned_date` (soft check-in — never turns red overdue), and `due_date` + `deadline_kind='hard'` (statutory/contractual cutoffs), routing tasks deterministically across `Only You`, `Agent Prep`, and `Waiting External`.
  - **Two-Tier Receipt Reconciler**: Routine `P2`/`P3` delivery/admin tasks auto-close on verified receipts (with undoable `action_events` receipt + `vault_slug` cascade), while `P0`/`P1` statutory/court/benefit/identity/debt/financial tasks never auto-close silently and stage 1-click `[Confirm Complete & Update Vault]` banners.
- **Money Manager & Portfolio Hub (`💰 Money` Tab — `life_finance.py` + `life_plaid_link.py`)**:
  - **Plaid Production / Free Trial & Sandbox Engine**: Native stdlib client for `/institutions/search`, `/link/token/create` (with **Update Mode** re-auth preserving the 10-item Trial cap), `/accounts/balance/get`, `/transactions/sync`, `/transactions/recurring/get`, `/investments/holdings/get`, `/investments/transactions/get`, and `/liabilities/get`.
  - **Precision Cashflow & Recurring Intelligence**: Linked-liability-scoped credit-card paydown transfer filtering, sync-anchored recurring staleness circuit breaker, normalized multi-seat subscription clustering, 90d merchant-matched depository refund netting, `< $500` small-denominator savings-rate guard, and `brokerage_cash` liquid runway.
  - **Zero-Secret Ledger Architecture**: Plaid `client_id`, API secrets, and item `access_token`s stay strictly in local owner-only `~/.config/life-os/plaid_secrets.json`.
- **7-Pillar Privacy Command Center (`🛡️ Privacy` Tab + `/privacy-sweep` Skill + `statutory-counsel` Subagent)**:
  - **7 Interactive Sub-Views + 1-by-1 `:9223` HITL Stepper**: **Overview**, **Passwords & 1P** (metadata-only 1Password audit, P0/P1 rotation queue, Passkey readiness), **Accounts** (800+ discovered accounts, ToS;DR grades, JustDeleteMe difficulty), **Brokers** (155+ umbrellas with 1-click parent cascade), **Data Leaks & Spam** (WHOIS `.us` leaks, RFC 8058 + CAN-SPAM 10bd enforcement), **OSINT Diff**, and **Debt Cases** (FDCPA, Reg F, FCRA, NM UPA, CA Rosenthal).
- **Unified Single-DB SQLite FTS5 Ledger (`~/.gemini/cortex/life_os.db`)**:
  - Unifies `action_items`, `action_events`, `correspondence_index` (Gmail, Fastmail, Drive, `messages-mesh` SMS/RCS, Keep checklists, Calendar), `obligations_and_accounts` (Life Vault), `fin_*` Money Manager tables, all 8 Privacy Command Center tables, and `sync_tombstones` inside one WAL-mode database.
- **Bounded `<= 180s` `:9223` Micro-Playbooks & 0-Token Background Cron**:
  - Task micro-playbooks (`verify_receipt` `<=90s`, `stage_draft` `<=120s`, `prefill_portal_9223` `<=180s` via external `agent_chrome` CDP `:9223` + `op-bot` serialized by `.agent_chrome_9223.lock`) with `CORTEX_SKIP_TRANSCRIPT_INDEX=1`.
  - Deterministic 0-token background sync & Action-Only Inbox Cleaner (`auto_sync_tick.py`, `life_cleaner.py`) across Gmail, Fastmail, and `messages-mesh` Texts with 1-click Undo.
- **Version-Tolerant Bidirectional CRDT Sync (`life_sync.py`)**:
  - Dynamic `PRAGMA table_info` unknown-column-preserving LWW + LWW-Element substep merge + unified privacy tombstones over Tailscale Peer Mesh HTTPS `:8443`.

## Safety Model for Agent Runs and Auto-Clean
- **Agent permissions**: spawned `agy` runs keep the host's permission checks. Set `LIFE_OS_AGENT_SKIP_PERMISSIONS=user-runs` in the environment that starts the Life OS server to let runs of to-dos you wrote yourself skip them. Sweeps, thread and document chats, and to-dos promoted from a message never skip them, because they put other people's text in the prompt.
- **Message text is data**: emails, texts and documents reach an agent inside marked data blocks with links removed. Gmail archive and undo jobs carry message ids only.
- **Auto-Clean is opt-in**: scheduled inbox cleaning runs only after you switch it on in the Inbox tab (or `life_cleaner_config`). A switch position saved by an older version does not count, so switch it on once after upgrading if you want it.

## MCP Tools (`life-os_hub`)

| Category | Tools |
| :--- | :--- |
| **Dashboard & Briefing** | `open_life_hub` (`tab="privacy"` for Privacy Command Center; alias `open_privacy_hub`), `life_briefing`, `life_search` |
| **Money Manager & Plaid** | `life_finance_summary`, `life_finance_configure`, `life_finance_search_institutions`, `life_finance_link_start`, `life_finance_sync`, `life_finance_transactions`, `life_finance_portfolio`, `life_finance_manage` |
| **Privacy Command Center** | `privacy_dashboard_summary`, `ccpa_action_queue`, `ccpa_upsert_case`, `ccpa_list_cases`, `privacy_case_history`, `sync_1password_audit`, `account_update_security`, `account_upsert`, `account_list`, `account_select_for_deletion`, `broker_registry_query`, `broker_registry_update`, `data_sharing_upsert`, `data_sharing_audit`, `spam_upsert_sender`, `spam_list_senders`, `osint_record_finding`, `osint_weekly_diff`, `debt_case_upsert`, `debt_case_list` |
| **Actions & Vault** | `life_action_upsert`, `life_action_complete`, `life_action_list`, `life_obligation_upsert`, `life_correspondence_triage` |
| **Autonomous Agents** | `life_agent_run`, `life_agent_status`, `life_agent_cancel`, `life_agent_batch`, `life_agent_dismiss`, `life_grok_dispatch` |
| **Inbox Zero Cleaner** | `life_cleaner_scan`, `life_cleaner_execute`, `life_cleaner_undo`, `life_cleaner_config`, `life_cleaner_record_external` |
| **Sync** | `life_sync_local`, `life_sync_peers` |
