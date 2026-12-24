---
name: life-os
description: >-
  Open, sync, audit, search, and maintain your cross-platform Life OS real-life,
  Money Manager, and 7-Pillar Privacy Command Center (open to-dos, tri-temporal deadlines,
  emails, messages-mesh texts, Drive docs, calendar, Plaid portfolio, 155+ broker umbrellas,
  CCPA/DROP cases, 1Password & passkey hygiene, account deletion queue, OSINT diff, debt
  defense, and Life Vault synced across Linux, macOS, and Windows). Use when asked for a
  life briefing, to-do dashboard, Money Manager, Privacy Command Center, full Gmail/Fastmail/Drive/SMS
  sync, or real-life task tracking.
---

# Life OS — Real-Life, Money & Privacy Command Center (`v3.5`)

## Writing Crisp 4-Layer Action Items (Anti-Dossier Rule)
- Keep `title` to a single crisp headline (`<= 55` characters recommended; SQLite preserves full text without truncation).
- Write `next_step` as **one atomic physical verb** (`"Sign in at benefits.example.gov Sun 3 AM–8 PM PT & submit weekly cert"`), never packing historical verification logs into `next_step` (those belong in `event_note` / `action_events`!).
- Use `substeps` (`[{"text": "...", "done": false}]`) for multi-step checklists, `planned_date` (`YYYY-MM-DD`) for soft check-ins (never turns red overdue), `due_date` + `deadline_kind="hard"` strictly for statutory/court/benefit/billing cutoffs, and `vault_slug` to link Records & IDs cards.

## Core Tools (`life-os_hub`)
- `open_life_hub`: Open the True-OLED 10-view Life OS dashboard (`Today · To-Dos · Inbox · Money · Privacy` + `More ▾`: `Calendar`, `Records & IDs`, `Drive`, `Agents`, `Search / Ctrl+K`; optional `subtab` for `privacy`: `overview`, `passwords`, `accounts`, `brokers`, `sharing`, `osint`, `debt`). (`open_privacy_hub` aliases `open_life_hub(tab="privacy")`.)
- `life_briefing`: Return structured `Today 3` focus items, `Only You` vs `Agent Prep` vs `waiting_external` queues, `reconcile_candidates`, hard-overdue & P0 deadlines, untriaged signals, calendar, Net Worth/upcoming bills summary, Privacy/CCPA/1Password/Debt rollups, and collapsed Council intent badge.
- **Money Manager (`💰 Money`)**:
  - `life_finance_summary` / `life_finance_portfolio` / `life_finance_transactions`: Inspect live Net Worth, liquid cash + `brokerage_cash` runway, Robinhood Investing holdings/P&L/dividends, multi-seat recurring subscriptions, linked-liability transfer filtering, credit card due dates, and 90d merchant-matched refund cashflow.
  - `life_finance_configure` / `life_finance_search_institutions` / `life_finance_link_start` / `life_finance_sync` / `life_finance_manage`: Save & verify Plaid keys strictly in local `~/.config/life-os/plaid_secrets.json`, run free pre-flight institution checks, launch localhost (`127.0.0.1`) Plaid Link OAuth (Update Mode re-auth), sync accounts & live quotes, and manage manual accounts/budgets.
- **7-Pillar Privacy Command Center (`🛡️ Privacy` — `/privacy-sweep` & `statutory-counsel`)**:
  - `privacy_dashboard_summary` / `ccpa_action_queue` / `ccpa_upsert_case` / `ccpa_list_cases` / `privacy_case_history`: 7-pillar telemetry, 1-by-1 `:9223` HITL portal stepper, and statutory 10bd/45d/90d CCPA/CPRA/DROP tracking.
  - `sync_1password_audit` / `account_update_security` / `account_upsert` / `account_list` / `account_select_for_deletion`: Zero-secret 1Password metadata audit, P0/P1 rotation queue, Passkey readiness, ToS;DR grades, and human-approved deletion queue.
  - `broker_registry_query` / `broker_registry_update` / `data_sharing_*` / `spam_*` / `osint_*` / `debt_case_*`: 155+ broker registry (`cascade_umbrella=true`), WHOIS/OAuth leak tracking, RFC 8058 + CAN-SPAM enforcement, weekly OSINT diffs, and FDCPA/Reg F/FCRA/NM UPA/CA Rosenthal debt defense.
- **Bounded `<= 180s` `:9223` Micro-Playbooks & Zero-Token Inbox Zero**:
  - `life_agent_run` / `life_agent_status` / `life_agent_cancel` / `life_agent_batch` / `life_agent_dismiss` / `life_grok_dispatch`: Run bounded task micro-playbooks (`verify_receipt` `<=90s`, `stage_draft` `<=120s`, `prefill_portal_9223` `<=180s` via external `agent_chrome` CDP `:9223` + `op-bot` serialized by `.agent_chrome_9223.lock`) or dispatch outbound calls to Grok Bot.
  - `life_cleaner_scan` / `life_cleaner_execute` / `life_cleaner_undo` / `life_cleaner_config` / `life_cleaner_record_external`: Deterministic 0-token background Inbox Zero across Gmail, Fastmail, and `messages-mesh` Texts with 1-click Undo and VIP whitelist rules.
- **Tasks, Two-Tier Reconciler, Vault, Search & CRDT Sync**:
  - `life_action_upsert` / `life_action_complete` / `life_action_list`: Manage real-life to-dos, NL quick-add, inline substep toggles, and 1-click `[Confirm Complete & Update Vault]` / `[Undo]` reconciler receipts.
  - `life_obligation_upsert`: Update Life Vault reference cards (`vault_slug` auto-cascades on task completion).
  - `life_search`: Sub-10ms universal FTS5 search across Gmail, Fastmail, Google Drive, `messages-mesh` texts, Keep notes, Money transactions, Actions, Life Vault, and Privacy cases.
  - `life_correspondence_triage`: Inspect, triage, or import Keep checklists / promote high-signal emails & texts.
  - `life_sync_local` / `life_sync_peers`: Pull live local delta updates and bidirectionally CRDT-sync unified `life_os.db` across Peer Mesh (`homelab-host`, `linux-x86-host`, `linux-arm-host`, `win-host`, `mac-host`).

## Running a Full Delta Sync (`/life-os` or "Sync Life OS")
1. Run the cross-platform CLI ingestor:
   ```bash
   python3 ~/.gemini/config/plugins/life-os/scripts/life_ingest.py --delta
   ```
   *(Pass `--full` for a deep historical sweep; `--local-only` skips Google CLIs and syncs Fastmail + `messages-mesh` + Keep.)*
2. Call `life_correspondence_triage(action="list", min_score=55)` to inspect net-new high-signal emails and texts, and check `life_briefing` for any `reconcile_candidates`.
3. Update matching tasks via `life_action_upsert` (pass `auto_detected=true` for a new to-do whose text comes from a message) (or confirm P0/P1 `reconcile_candidates` via `life_action_complete(slug=..., confirm_reconcile=True)` after the user confirms).
4. Call `life_sync_peers` to CRDT-sync `life_os.db` across online Peer Mesh workstations.
5. Call `open_life_hub` to refresh the dashboard view.
