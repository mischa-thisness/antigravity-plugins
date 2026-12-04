---
name: life-os
description: >-
  Open, sync, audit, search, and maintain your cross-platform Life OS real-life,
  Money Manager, and Sovereign Privacy Command Center (open to-dos, deadlines, emails,
  texts, Drive docs, calendar, Plaid portfolio, 155+ broker umbrellas, CCPA/DROP cases,
  1Password & passkey hygiene, account deletion queue, OSINT diff, debt defense, and
  Life Vault synced across mac-host and win-host). Use when asked for a life briefing,
  to-do dashboard, Money Manager, Privacy Command Center, full Gmail/Fastmail/Drive/SMS
  sync, or real-life task tracking.
---

# Life OS — Real-Life, Money & Privacy Command Center (`v3.0`)

## Core Tools (`life-os_hub`)
- `open_life_hub`: Open the interactive 10-view Life OS dashboard in the side pane or sidebar (`tab`: `briefing`, `actions`, `calendar`, `inbox`, `money`, `privacy`, `agents`, `drive`, `vault`, `search`; optional `subtab` for `privacy`: `overview`, `passwords`, `accounts`, `brokers`, `sharing`, `osint`, `debt`). (`open_privacy_hub` is also available as a backward-compatible alias that opens `open_life_hub(tab="privacy")`.)
- `life_briefing`: Return structured urgent deadlines, P0/P1 action items, untriaged signals, calendar, Net Worth/upcoming bills summary, Privacy/CCPA/1Password/Debt rollups, and sync health.
- **Sovereign Money Manager (`💰 Money`)**:
  - `life_finance_summary` / `life_finance_portfolio` / `life_finance_transactions`: Inspect live Net Worth, liquid cash (Robinhood Banking, Chime, Venmo, PayPal), full Robinhood Investing holdings/cost basis/unrealized & intraday P&L/dividends/trades, recurring subscriptions, credit card due dates & utilization, and transaction search/recategorization.
  - `life_finance_configure` / `life_finance_search_institutions` / `life_finance_link_start` / `life_finance_sync` / `life_finance_manage`: Save & live-verify Plaid Production/Trial/Sandbox keys strictly in local `~/.config/life-os/plaid_secrets.json`, run free pre-flight institution checks (0 Trial slots used), launch localhost (`127.0.0.1`) Plaid Link OAuth (with Update Mode re-auth preserving the 10-item Trial cap), sync accounts & live quotes, manage manual accounts/budgets, and import CSVs.
- **Sovereign Privacy Command Center (`🛡️ Privacy` — also see `/privacy-sweep` skill & `statutory-counsel` subagent)**:
  - `privacy_dashboard_summary` / `ccpa_action_queue` / `ccpa_upsert_case` / `ccpa_list_cases` / `privacy_case_history`: 7-pillar telemetry and statutory 10bd/45d/90d CCPA/CPRA/DROP case tracking.
  - `sync_1password_audit` / `account_update_security` / `account_upsert` / `account_list` / `account_select_for_deletion`: Zero-secret 1Password metadata audit, P0/P1 password rotation queue, Passkey readiness, ToS;DR grades, and human-approved account deletion queue.
  - `broker_registry_query` / `broker_registry_update`: 155+ people-search, B2B, ad-tech, specialty CRA, facial-rec, telematics & carrier CPNI registry with 1-click parent-umbrella cascade (`cascade_umbrella=true`).
  - `data_sharing_upsert` / `data_sharing_audit` / `spam_upsert_sender` / `spam_list_senders` / `osint_record_finding` / `osint_weekly_diff` / `debt_case_upsert` / `debt_case_list`: WHOIS/OAuth/Plaid leak tracking, RFC 8058 + CAN-SPAM 10bd enforcement, weekly OSINT diffs, and FDCPA/Reg F/FCRA/NM UPA/CA Rosenthal debt defense.
- **Autonomous Agents & Inbox Zero**:
  - `life_agent_run` / `life_agent_status` / `life_agent_cancel` / `life_agent_batch` / `life_agent_dismiss` / `life_grok_dispatch`: Spawn or continue up to 8 parallel autonomous Antigravity background agents (`agy -p --output-format stream-json`) or dispatch outbound calls to Grok Bot.
  - `life_cleaner_scan` / `life_cleaner_execute` / `life_cleaner_undo` / `life_cleaner_config` / `life_cleaner_record_external`: Lossless Action-Only Inbox Zero across Gmail, Fastmail, and Beeper Texts with 1-click Undo and VIP whitelist rules.
- **Tasks, Vault, Search & Sync**:
  - `life_action_upsert` / `life_action_complete` / `life_action_list`: Manage real-life to-do items and deadlines.
  - `life_obligation_upsert`: Update Life Vault reference cards (IDs, benefits, policies, FOIA/legal cases, key Drive files).
  - `life_search`: Sub-10ms universal search across Gmail, Fastmail, Google Drive, Beeper texts, Keep notes, Money transactions, Actions, Life Vault, AND Privacy accounts/brokers/CCPA/debt cases.
  - `life_correspondence_triage`: Inspect or triage newly arrived high-signal emails & texts.
  - `life_sync_local` / `life_sync_peers`: Pull live local delta updates and bidirectionally CRDT-sync BOTH `life_os.db` and `privacy_cases.db` between `mac-host` (macOS) and `win-host` (Windows).

## Running a Full Delta Sync (`/life-os` or "Sync Life OS")
1. Run the cross-platform CLI ingestor inside an Antigravity shell (which injects managed OAuth credentials for `gmail`, `gdrive`, and `gcalendar`):
   ```bash
   python3 ~/.gemini/config/plugins/life-os/scripts/life_ingest.py --delta
   ```
   *(Pass `--full` for a deep historical sweep; `--local-only` skips Google CLIs and syncs Fastmail + Beeper + Keep.)*
2. Call `life_correspondence_triage(status="new", min_score=55)` to inspect net-new high-signal emails, texts, and modified Drive files.
3. For each real actionable item or status update:
   - Call `life_action_upsert` (or `life_action_complete` if confirmation/receipt proves completion).
   - Call `life_correspondence_triage(action="link", ...)` or `action="triaged"` so it doesn't clutter the new queue.
4. Call `life_sync_peers` so `mac-host` and `win-host` stay identical across both `life_os.db` and `privacy_cases.db`.
5. Call `open_life_hub` to refresh the open dashboard view.
