<!-- sovereign-studio:plugin-header:start -->
<table><tr>
  <td width="80" align="center"><img src="assets/icon.png" width="64" height="64" alt="Privacy Counsel icon" /></td>
  <td><strong>Privacy Counsel</strong> &nbsp;·&nbsp; <code>Privacy & Legal</code><br/><sub>6-pillar CCPA/CPRA broker erasure, spam hygiene & OSINT tracker</sub></td>
</tr></table>

<p align="center">
  <img src="assets/screenshot.png" alt="Privacy Counsel Interactive MCP App Dashboard" width="100%" />
</p>
<!-- sovereign-studio:plugin-header:end -->

# Sovereign Privacy Suite & Statutory Counsel (`privacy-counsel` v3.0.0)

A **portable, local-first, shareable Antigravity plugin & interactive MCP App** that turns Gemini's deep semantic reasoning into a full-spectrum personal privacy, OSINT, account-erasure, spam-hygiene, and consumer statutory-enforcement command center — with **zero cloud lock-in and zero hardcoded personal paths**.

## What's Inside (6 Pillars)

1. **145+ Data Broker & Surveillance Umbrella Registry (`datasets/broker_umbrellas.json`)**:
   - Maps people-search indexes, B2B contact brokers (`ZoomInfo`, `Apollo`, `RocketReach`), ad-tech identity graphs (`Acxiom`, `LiveRamp`, `Trade Desk UID2`), FCRA & specialty CRAs (`Equifax`, `Experian`, `TransUnion`, `Innovis`, `ChexSystems`, `LexisNexis`, `The Work Number`), facial recognition (`PimEyes`, `FaceCheck.ID`, `Clearview`), connected-car telematics (`Verisk`, `Privacy4Cars`), financial aggregators (`Plaid`, `Yodlee`), carrier CPNI (`T-Mobile`, `AT&T`, `Verizon`), and search de-indexers.
   - **Parent-Umbrella Cascade**: Suppressing 1 conglomerate portal (`PeopleConnect` = 19 brands, `LTVCO` = 7 brands, `InfoPay` = 9 brands, `PeopleFinders/Enformion` = 6 brands) cascades cleanly across sibling entries in one click (`broker_registry_update(..., cascade_umbrella=True)`).
2. **Closed-Loop Verification & Reply Reconciler (`scripts/privacy_reconciler.py`)**:
   - Scans Gmail and Fastmail for replies, confirmations, bounces, 24-hour verification links, excessive ID demands (`11 CCR § 7060`), bogus retention excuses (`11 CCR § 7022(f)`), and CAN-SPAM post-unsubscribe violations — feeding rich thread context to Gemini for deep semantic interpretation rather than brittle regex.
   - Verifies supposedly-deleted profiles via live HTTP 404/410 liveness checks and audits owned domains for live **WHOIS/RDAP PII leaks** (e.g., `.us` TLD no-redaction traps).
3. **Zero-Secret Multi-Source Account Importer (`scripts/privacy_importer.py`)**:
   - Safely imports account metadata (NEVER reads passwords, SSNs, credit cards, or bank items!) from **1Password** (`op`/`op-bot` `LOGIN` list), **Bitwarden/Browser CSV**, **Gmail**, and **Fastmail JMAP**.
   - Enriches accounts with live **JustDeleteMe**, **JustGetMyData**, **Datenanfragen DPO**, and **ToS;DR A–E privacy grades**.
4. **Interactive MCP App Dashboard (`open_privacy_hub`)**:
   - Native Antigravity side-pane & sidebar UI (`ui://privacy-counsel/app.html`) with 6 live tabs: **Overview**, **145+ Brokers**, **Accounts**, **Data Sharing**, **Weekly OSINT Diff**, and **Debt Collectors**.
5. **Weekly Deep OSINT Diff Engine (`scripts/weekly_osint_sweep.py`)**:
   - Combines zero-cost local OSINT (`maigret`, `XposedOrNot`, `Hudson Rock`, `WHOIS/RDAP`) with optional **under-\$50/yr paid API hooks** (`SERPER_API_KEY` Google broker dorking, `HIBP_API_KEY`, `LEAKCHECK_API_KEY`) and flags newly discovered or **reappeared** exposures week over week.
   - The breach and broker modules send your email addresses, full name and city to third parties, so they only run with `--allow-third-party` for that run (or `PRIVACY_OSINT_ALLOW_THIRD_PARTY=1` in a schedule you set up yourself). Without it the sweep runs the local and owned-domain modules and reports what would have been sent. See [docs/DATA-FLOWS.md](../../docs/DATA-FLOWS.md).
6. **Malicious Credit Debt Collector Statutory Playbook (`statutory-counsel` v3.0)**:
   - Tracks collectors, balances, time-barred status, 1-year FDCPA SOL cutoffs (*Rotkiske v. Klemm*), and 30-day certified-mail FCRA CRA dispute clocks (`15 U.S.C. § 1681s-2(b)` & `§ 1681n` willful punitive damages), plus CA Rosenthal/CCRAA & state UDAP/licensing playbooks.

---

## 5-Minute Portable Quickstart (macOS / Linux / Windows)

1. **Install Plugin**: Copy the `privacy-counsel/` folder into `~/.gemini/config/plugins/privacy-counsel/` (requires Python 3.9+ stdlib only — zero `pip install` needed for the MCP server!).
2. **Optional Custom Data Directory**: By default, your SQLite ledger lives at `~/.gemini/cortex/privacy_cases.db`. Override with `export PRIVACY_COUNSEL_DATA_DIR=/path/to/dir`.
3. **Configure Your Local Profile** *(kept outside the plugin folder so you can safely share the plugin!)*:
   ```bash
   cp ~/.gemini/config/plugins/privacy-counsel/privacy_profile.example.json ~/.gemini/cortex/privacy_profile.json
   # Edit ~/.gemini/cortex/privacy_profile.json with your emails, handles, domains, and jurisdiction
   ```
4. **Seed & Import Your Inventory**:
   ```bash
   python3 ~/.gemini/config/plugins/privacy-counsel/scripts/privacy_importer.py \
     --sync-brokers --import-1password --import-gmail --import-tosdr
   ```
   *(Bitwarden / Chrome / Safari users: pass `--import-csv /path/to/export.csv` — password columns are ignored!)*
5. **Launch in Antigravity**:
   - Run `/privacy-sweep` or ask Antigravity to **open the Privacy Command Center** (`open_privacy_hub`).
   - Optionally schedule a weekly read-only & draft-only sweep (`/schedule` Mondays 9 AM) and review [budget-osint-stack.md](skills/privacy-sweep/references/budget-osint-stack.md) for optional under-\$50/yr APIs.

---

## Security & Privacy Architecture

- **100% Local SQLite Storage**: Your personal inventory, broker tickets, OSINT diffs, and debt-collector evidence never leave your machine.
- **Draft-First Safety**: Neither the skill nor `statutory-counsel` auto-sends emails or clicks irreversible delete buttons without explicit approval.
- **Zero-Secret Password Manager Import**: `privacy_importer.py --import-1password` runs `op item list --categories Login --format json` (metadata-only titles/URLs/usernames) and explicitly skips `SOCIAL_SECURITY_NUMBER`, `DRIVER_LICENSE`, `CREDIT_CARD`, `PASSPORT`, `BANK_ACCOUNT`, `MEDICAL_RECORD`, and `IDENTITY`.
