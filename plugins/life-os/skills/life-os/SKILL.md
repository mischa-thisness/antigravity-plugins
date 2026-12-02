---
name: life-os
description: >-
  Open, sync, audit, search, and maintain your cross-platform Life OS real-life
  command center (open to-dos, deadlines, emails, texts, Drive docs, calendar, and
  Life Vault synced across mac-host and win-host). Use when asked for a life briefing,
  to-do dashboard, full Gmail/Fastmail/Drive/SMS sync, or real-life task tracking.
---

# Life OS — Real-Life Command Center

## Core Tools (`life-os_hub`)
- `open_life_hub`: Open the interactive 9-tab Life OS dashboard in the side pane or sidebar (including **💰 Money** financial & portfolio command center, plus 1-click autonomous agent buttons on every to-do).
- `life_briefing`: Return structured urgent deadlines, P0/P1 action items, untriaged signals, calendar, Net Worth/upcoming bills summary, and sync health.
- `life_finance_summary` / `life_finance_portfolio` / `life_finance_transactions`: Inspect live Net Worth, liquid cash (Robinhood Banking, Chime, Venmo, PayPal), full Robinhood Investing holdings/cost basis/unrealized & intraday P&L/dividends/trades, recurring subscriptions, credit card due dates & utilization, and transaction search/recategorization.
- `life_finance_configure` / `life_finance_search_institutions` / `life_finance_link_start` / `life_finance_sync` / `life_finance_manage`: Save & live-verify Plaid Production/Trial/Sandbox keys strictly in local `~/.config/life-os/plaid_secrets.json` (zero secrets in `life_os.db` or git), run free pre-flight institution checks (0 Trial slots used), launch the localhost (`127.0.0.1`) Plaid Link OAuth browser flow (with Update Mode re-auth preserving the 10-item Trial cap), sync all accounts & live market quotes, manage manual accounts/budgets, and import Robinhood/Chime/Venmo/PayPal CSVs.
- `life_agent_run`: Spawn or continue an autonomous Antigravity background agent (`agy -p --output-format stream-json`) for any action slug (or `__full_sync__`), with playbooks (`autopilot`, `verify_links`, `research_check`, `draft_comms`, `browser_copilot`, `call_prep`, `custom`) and live follow-up continuation via `continue_run_id`.
- `life_agent_status` / `life_agent_cancel` / `life_agent_batch`: Monitor live tool-call progress & handoff summaries, cancel active runs, or launch up to 3 parallel autonomous agents (`p0`, `agent_ready`, `due_72h`, `waiting_check`).
- `life_cleaner_scan` / `life_cleaner_execute` / `life_cleaner_undo` / `life_cleaner_config`: Multi-channel Inbox Zero & Auto-Cleaner across Gmail, Fastmail, and Beeper Texts — losslessly archives everything non-actionable (OTPs, shortcodes, promos, receipts, statements, auto-acks, completed confirmations) while protecting real human conversations, active deadlines & VIP whitelist senders, with 1-click Undo and scheduled Auto-Clean.
- `life_action_upsert` / `life_action_complete` / `life_action_list`: Manage real-life to-do items and deadlines.
- `life_obligation_upsert`: Update Life Vault reference cards (IDs, benefits, policies, FOIA/legal cases, key Drive files).
- `life_search`: Sub-10ms FTS5 search across all ingested Gmail, Fastmail, Google Drive, Beeper texts, Keep notes, and Actions.
- `life_correspondence_triage`: Inspect or triage newly arrived high-signal emails & texts.
- `life_sync_local`: Pull live delta updates from Fastmail JMAP, Beeper SMS/RCS/Matrix, and Google Keep directly.
- `life_sync_peers`: Bidirectional CRDT sync of `~/.gemini/cortex/life_os.db` between `mac-host` (macOS) and `win-host` (Windows).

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
4. Call `life_sync_peers` so `mac-host` and `win-host` stay identical.
5. Call `open_life_hub` to refresh the open dashboard view.
