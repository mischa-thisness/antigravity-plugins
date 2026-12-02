<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Life OS icon" /></td>
  <td><strong>Life OS</strong> &nbsp;·&nbsp; <code>Personal Ops</code><br/><sub>Cross-platform real-life command center, Plaid Money Manager &amp; portfolio hub, inbox cleaner &amp; autonomous runners</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Life OS Interactive MCP App Dashboard" width="100%" />
</p>
<!-- sovereign-studio:plugin-header:end -->

# Life OS — Real-Life Command Center & Sovereign Money Manager (`life-os`)

Cross-platform (macOS `mac-host` + Windows `win-host`) Antigravity plugin & interactive **9-tab** sidebar/side-pane SEP-1865 MCP App (`v2.2.0`, 100% Python 3 stdlib — zero external pip dependencies) unifying real-life operations, personal finances, investments, inbox triage, and autonomous task execution:

## Core Capabilities

- **Sovereign Money Manager & Portfolio Hub (`💰 Money` Tab — `life_finance.py` + `life_plaid_link.py`)**:
  - **Plaid Production / Free Trial & Sandbox Engine**: Native stdlib client for `/institutions/search` (free pre-flight support check), `/link/token/create` (multi-product consent + **Update Mode** re-auth that preserves Plaid Free Trial's 10-item lifetime cap), `/accounts/balance/get`, `/transactions/sync` (incremental cursor, 24-month history), `/transactions/recurring/get`, `/investments/holdings/get`, `/investments/transactions/get` (24-month buys, sells, dividends, options, crypto, fees), `/liabilities/get` (credit card APRs, credit limits, min payments, next due dates), and `/investments/refresh`.
  - **Localhost Plaid Link OAuth Bridge (`127.0.0.1`)**: Session-authenticated local browser flow so bank/brokerage OAuth (e.g., Robinhood, Chime, Venmo, PayPal) runs in your real desktop browser with native passkeys, 1Password autofill, and zero CSP/iframe friction.
  - **Full Brokerage & Portfolio Analytics**: Equity, ETF, crypto, option, and cash sweep holdings with average cost, cost basis, unrealized P&L (`$` & `%`), asset-class & sector allocation, YTD/12M dividend tracking, and optional live intraday Yahoo Finance quotes (`range=1d`) for live Day P&L.
  - **Cashflow, Recurring Streams, Budgets & Fallbacks**: Pure-SVG Net Worth trajectory & 6-month Income vs Spend charts, automatic internal-transfer filtering, AI/Cloud subscription categorization (`SOFTWARE_AND_AI`), recurring subscription & payroll detection, live MTD category budgets, manual accounts, auto-detecting CSV importer (Robinhood, Chime, Venmo, PayPal, generic), and email receipt signal extraction (including Google Wallet/Pay notices).
  - **Zero-Secret Ledger Architecture**: Plaid `client_id`, API secrets, and item `access_token`s stay strictly in local owner-only `~/.config/life-os/plaid_secrets.json` (with optional 1Password `Bot` vault backup) — never stored in `life_os.db`, chat logs, or Git.
- **SQLite FTS5 Ledger (`~/.gemini/cortex/life_os.db`)**:
  - `action_items` — prioritized real-life to-dos, deadlines, dollar stakes, owners, source links, and audit trail (`action_events`).
  - `correspondence_index` — full-text searchable archive across **Gmail**, **Fastmail**, **Google Drive**, **Beeper Texts (SMS/RCS/Matrix)**, **Google Keep**, and **Google Calendar**.
  - `obligations_and_accounts` — **Life Vault** reference cards (IDs, appointments, policies, FOIA/IPRA tickets, legal cases, key Drive docs).
  - `fin_*` (`fin_items`, `fin_accounts`, `fin_transactions` + `fin_transactions_fts`, `fin_securities`, `fin_holdings`, `fin_investment_txns`, `fin_recurring`, `fin_net_worth_snapshots`, `fin_budgets`) — universal `life_search` queries bank/card transactions alongside emails, texts, and Drive files in `<10ms`.
  - Live read-through bridges to sibling `privacy_cases.db` (CCPA/broker/debt cases) and `cortex.db` (Standing Intents).
- **Autonomous Action Engine & Action-Only Inbox Zero**:
  - 1-click background Antigravity runners (`life_agent_runner.py`) on every to-do with live step streaming, playbook selection, and clean handoff pauses at irreversible/OTP/CAPTCHA gates.
  - Lossless Action-Only Inbox Cleaner (`life_cleaner.py`) across Gmail, Fastmail, and Beeper Texts with 1-click Undo and VIP Whitelist rules.
- **Automatic Incremental & Peer Sync**:
  - Direct local delta sync (`Fastmail JMAP` + `Beeper SQLite/Mesh` + `Google Keep`) + 4-hour Plaid financial refresh via LaunchAgent (`us.thisness.life-os-sync.plist`) on macOS and Task Scheduler (`LifeOS-AutoSync`) on Windows (`auto_sync_tick.py`).
  - Full OAuth delta sync (`Gmail` + `Google Drive` + `Google Calendar`) via `/life-os` or the in-dashboard **🔄 Full Sync** button.
  - Lossless bidirectional CRDT sync (`life_sync.py`) over Tailscale Peer Mesh HTTPS `:8443` (`mac-host <-> win-host`), mirroring all non-secret actions, vault cards, cleaner rules, and financial tables without ever transferring Plaid tokens.

## MCP Tools (`life-os_hub`)

| Category | Tools |
| :--- | :--- |
| **Dashboard & Briefing** | `open_life_hub`, `life_briefing`, `life_search` |
| **Money Manager & Plaid** | `life_finance_summary`, `life_finance_configure`, `life_finance_search_institutions`, `life_finance_link_start`, `life_finance_sync`, `life_finance_transactions`, `life_finance_portfolio`, `life_finance_manage` |
| **Actions & Vault** | `life_action_upsert`, `life_action_complete`, `life_action_list`, `life_obligation_upsert`, `life_correspondence_triage` |
| **Autonomous Agents** | `life_agent_run`, `life_agent_status`, `life_agent_cancel`, `life_agent_batch` |
| **Inbox Zero Cleaner** | `life_cleaner_scan`, `life_cleaner_execute`, `life_cleaner_undo`, `life_cleaner_config`, `life_cleaner_record_external` |
| **Sync** | `life_sync_local`, `life_sync_peers` |
