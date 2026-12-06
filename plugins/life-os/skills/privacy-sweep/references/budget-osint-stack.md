# Under-\$50/Year Self-Hosted OSINT & Data-Broker Discovery Stack (2026)

Most commercial privacy removal subscriptions (DeleteMe \$129/yr, Incogni \$90/yr, Aura \$144+/yr) lock you into recurring fees without giving you raw OSINT visibility or handling edge-case accounts, WHOIS leaks, or credit disputes. Because **`life-os` Privacy Command Center** already runs open-source local OSINT (`maigret`, `user-scanner`, `gitleaks`, `whois`, `XposedOrNot`, `Hudson Rock`, `ToS;DR`, `JustDeleteMe`), you can pair it with a surgical **under-\$50/year paid stack** that outperforms \$200/yr suites!

---

## Recommended Optimal Under-\$50 Bundle (**\$44.89/yr** Total!)

| Layer | Tool / Service | Annual Cost | Why It Earns Its Slot | Integration with `life-os` Privacy |
| :--- | :--- | :--- | :--- | :--- |
| **1. Automated 200+ Broker Suppression** | **EasyOptOuts** (`easyoptouts.com`) | **\$19.99 / year** | Explicitly vetted and recommended by **BADBOOL** (Oct 2026). Continuously submits & re-submits opt-outs across 200+ US people-search sites (especially Turnstile-heavy brokers like FastPeopleSearch, TruePeopleSearch, Radaris, ClustrMaps) every 4 months. | Covers the tedious CAPTCHA-gated tail while `life-os` audits whether removals actually stuck + enforces statutory clocks! |
| **2. Weekly Google Broker Dorking API** | **Serper.dev** (`serper.dev`) | **\$0–\$5 / year** *(2,500 free queries on signup; PAYG ~\$0.001/query — 20 broker dorks/week = 1,040 queries/yr!)* | Lets `weekly_osint_sweep.py` programmatically run Google dorks (`site:fastpeoplesearch.com OR site:radaris.com "Your Name" "City"`) across 100+ people-search indexes every Monday without CAPTCHAs or scraping bans! | Set `export SERPER_API_KEY="..."` — `weekly_osint_sweep.py` automatically detects newly indexed or re-listed broker pages and alerts via `osint_weekly_diff`. |
| **3. Network-Wide Tracker & Telemetry Blocking** | **NextDNS Pro** (`nextdns.io`) | **\$19.90 / year** | Stops ongoing ad-tech, smart-TV, phone, and app SDK data broker exfiltration *at the DNS layer* across macOS, Windows, iOS/Android, and router (prevents fresh data broker repopulation). | Blocks LiveRamp, Oracle, Meta Pixel, and mobile telemetry SDKs continuously. |
| **4. Official Breach History API (Optional)** | **Have I Been Pwned (HIBP)** (`haveibeenpwned.com/API/Key`) | **\$3.50 for 1 month** *(buy 1 month once/year or quarterly — \$3.50–\$7/yr, or use free XposedOrNot + free HIBP email alerts!)* | Gold-standard verified breach & stealer-log dataset across all primary and alias emails. | Set `export HIBP_API_KEY="..."` — `weekly_osint_sweep.py` records every hit into `osint_snapshots`. |
| **5. Free Complementary Power-Ups** | **Google Results About You** + **Optery Free Scan** + **CA DROP** + **AnnualCreditReport.com** | **\$0.00** | Free monthly **Optery** scan generates screenshot proof of which exact people-search brokers expose you (without paying for Optery's \$149/yr tier); Google *Results About You* proactively alerts & de-indexes home addresses from Google Search. | Feed Optery free-scan hits directly into `broker_registry_update(status="listed")`! |

**Total Annual Outlay:** `\$19.99 (EasyOptOuts) + \$19.90 (NextDNS Pro) + \$0–\$5 (Serper PAYG) + \$0–\$3.50 (1-mo HIBP pulse)` = **\$39.89 – \$48.39 / year!**

---

## Alternative One-Time Breach/OSINT APIs (Within \$50 Budget)

- **LeakCheck Public/Pro (`leakcheck.io`)**: ~\$10–\$15 one-time/monthly burst to discover exposed passwords/usernames in non-HIBP combo lists and stealer logs (note: only buy a 1-month pass once per year, export findings to `osint_snapshots`, rotate exposed credentials in 1Password, and cancel).
- **IntelX (`intelx.io`) / DeHashed**: Free search previews show existence of leaks; avoid expensive enterprise renewals unless investigating active identity theft or doxxing.

## What to AVOID Burning Budget On
1. **PimEyes Recurring Subscriptions (>\$30–\$80/mo)**: You do **NOT** need a paid subscription to opt out of PimEyes! Use their free reverse-search preview + free opt-out form (`pimeyes.com/en/opt-out-request-form` with blurred ID) and FaceCheck.ID's free removal page (`facecheck.id/Face-Search/RemoveMyPhotos`).
2. **Overpriced \$130–\$300/yr "All-in-One" Removal Bundles**: None of them cover B2B brokers (`ZoomInfo`, `Apollo`), FCRA specialty bureaus (`The Work Number`, `LexisNexis`, `ChexSystems`), WHOIS `.us` leaks, OAuth/Plaid links, or account deletion — all of which `life-os` Privacy Command Center handles natively.
3. **Free Cloud Inbox Unsubscribers (Unroll.me, Cleanfox, Edison)**: Monetize your email receipts and sell spending panels to data brokers. Always use `life-os`'s local RFC 8058 + Gmail/Fastmail pipeline.
