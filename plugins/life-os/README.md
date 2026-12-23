<!-- oled-neon:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Life OS icon" /></td>
  <td><strong>Life</strong> &nbsp;·&nbsp; <code>Personal Ops, Money &amp; Privacy</code><br/><sub>Cross-platform real-life command center, Plaid Money Manager &amp; portfolio hub, 7-pillar 7-Pillar Privacy Command Center, inbox cleaner &amp; autonomous runners</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Life OS Interactive MCP App Dashboard" width="100%" />
</p>
<!-- oled-neon:plugin-header:end -->

# Life — Real-Life, Money & 7-Pillar Privacy Command Center (`life-os` v3.0.0)

Cross-platform (macOS `mac-host` + Windows `win-host`) Antigravity plugin & interactive **10-view** sidebar/side-pane SEP-1865 MCP App (`v3.0.0`, 100% Python 3 stdlib — zero external pip dependencies) unifying real-life operations, personal finances, investments, the full **7-Pillar Privacy Command Center**, inbox triage, and autonomous task execution:

## Core Capabilities

- **Money Manager & Portfolio Hub (`💰 Money` Tab — `life_finance.py` + `life_plaid_link.py`)**:
  - **Plaid Production / Free Trial & Sandbox Engine**: Native stdlib client for `/institutions/search` (free pre-flight support check), `/link/token/create` (multi-product consent + **Update Mode** re-auth that preserves Plaid Free Trial's 10-item lifetime cap), `/accounts/balance/get`, `/transactions/sync` (incremental cursor, 24-month history), `/transactions/recurring/get`, `/investments/holdings/get`, `/investments/transactions/get` (24-month buys, sells, dividends, options, crypto, fees), `/liabilities/get`, and `/investments/refresh`.
  - **Localhost Plaid Link OAuth Bridge (`127.0.0.1`)**: Session-authenticated local browser flow so bank/brokerage OAuth runs in your desktop browser with native passkeys, 1Password autofill, and zero CSP/iframe friction.
  - **Full Brokerage & Portfolio Analytics**: Equity, ETF, crypto, option, and cash sweep holdings with average cost, cost basis, unrealized P&L (`$` & `%`), asset-class & sector allocation, YTD/12M dividend tracking, and optional live intraday Yahoo Finance quotes.
  - **Zero-Secret Ledger Architecture**: Plaid `client_id`, API secrets, and item `access_token`s stay strictly in local owner-only `~/.config/life-os/plaid_secrets.json` (with optional 1Password `Bot` vault backup).
- **7-Pillar Privacy Command Center (`🛡️ Privacy` Tab + `/privacy-sweep` Skill + `statutory-counsel` Subagent)**:
  - **7 Interactive Sub-Views**: **Overview**, **Passwords & 1P** (metadata-only 1Password audit, P0/P1 rotation queue, Passkey readiness, TOTP/SSO), **Accounts** (800+ discovered accounts, ToS;DR grades, JustDeleteMe difficulty, Keep vs Queue Delete), **Brokers** (155+ people-search, B2B, ad-tech, specialty CRA, facial-rec, telematics & carrier CPNI registry with 1-click parent-umbrella cascade), **Data Leaks & Spam** (WHOIS `.us` leaks, OAuth/Plaid exposure edges, RFC 8058 + CAN-SPAM 10bd sender enforcement), **OSINT Diff** (weekly `maigret`/`XposedOrNot`/`WHOIS` diff & reappeared alerts), and **Debt Cases** (FDCPA, Reg F, FCRA `§ 1681s-2(b)`/`§ 1681n`, NM UPA, CA Rosenthal/CCRAA statutory ledger).
  - **Deep Cross-Tab Integration**: Statutory 45-day CCPA & FDCPA/CRA deadlines surface on the Unified Calendar; Universal Search (`⌘K`) indexes privacy accounts, brokers, CCPA cases & debt cases; any privacy item promotes to an autonomous Life OS Task in 1 click.
- **SQLite FTS5 & Privacy Ledgers (`~/.gemini/cortex/life_os.db` + `privacy_cases.db`)**:
  - `action_items`, `correspondence_index` (Gmail, Fastmail, Drive, Beeper SMS/RCS/Matrix, Keep, Calendar), `obligations_and_accounts` (Life Vault), `fin_*` Money Manager tables, and all 8 `privacy_cases.db` tables (`ccpa_cases`, `case_events`, `spam_senders`, `account_inventory`, `broker_registry`, `data_sharing_edges`, `osint_snapshots`, `debt_collector_cases`).
- **Autonomous Action Engine & Action-Only Inbox Zero**:
  - 1-click background Antigravity runners (`life_agent_runner.py`) on every to-do with live step streaming, playbook selection, and clean handoff pauses at irreversible/OTP/CAPTCHA gates.
  - Lossless Action-Only Inbox Cleaner (`life_cleaner.py`) across Gmail, Fastmail, and Beeper Texts with 1-click Undo and VIP Whitelist rules.
- **Automatic Incremental & Lossless Peer Sync**:
  - Direct local delta sync + 4-hour Plaid financial refresh via LaunchAgent (`us.thisness.life-os-sync.plist`) on macOS and Task Scheduler (`LifeOS-AutoSync`) on Windows (`auto_sync_tick.py`).
  - Lossless bidirectional CRDT sync (`life_sync.py`) over Tailscale Peer Mesh HTTPS `:8443` (`mac-host <-> win-host`), mirroring BOTH `life_os.db` and `privacy_cases.db` without ever transferring Plaid tokens or plaintext passwords.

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
