# Malicious Credit Debt Collector Statutory Playbook & Evidence Protocol

> **Disclaimer**: This playbook provides structured statutory research, evidence preservation checklists, and draft templates based on verified federal and state consumer-protection statutes. It is not formal legal advice and does not establish an attorney-client relationship. Because FDCPA, FCRA, NM UPA, and CA Rosenthal/CCRAA include **mandatory fee-shifting** (the collector pays your attorney if you win), qualified consumer litigation attorneys (via the National Association of Consumer Advocates, `consumeradvocates.org`) routinely take documented cases at **\$0 out-of-pocket**.

---

## 1. The 6 Golden Rules Before Contacting ANY Debt Collector

1. **NEVER Make a Partial Payment or Written Promise to Pay on Old Debt**:
   - In many states (including New Mexico under `NMSA § 37-1-16`), even a \$5 "good faith" payment or a written acknowledgement/promise to pay can **revive a time-barred debt** and reset the lawsuit statute of limitations!
   - Always frame validation letters strictly as: *"I dispute this alleged debt in its entirety and request statutory validation under `15 U.S.C. § 1692g`. This letter is not an acknowledgment of any obligation."*
2. **NEVER Dispute Credit Reports Through Online Bureau Portals**:
   - Online portals (Credit Karma, Experian/Equifax/TransUnion web forms) frequently bury **forced arbitration clauses** in their terms of use, severely limit evidence attachments, and use automated e-OSCAR 2-digit codes that fail to transmit full proof of malice.
   - Always send FCRA credit bureau disputes via **USPS Certified Mail, Return Receipt Requested** (keep the green card + exact copy of every enclosed document).
3. **Preserve Immutable Primary Evidence**:
   - Save raw `.eml` files with full RFC 822 headers (DKIM/SPF/Received timestamps prove authenticity and date of violation).
   - Pull all three **official** weekly free credit reports from `AnnualCreditReport.com` (PDF print-to-file with timestamp) — inspect the **Date of First Delinquency (DOFD)**, account status, balance, and inquiry history on every collection tradeline.
   - Log every voicemail, SMS, phone call (date, time, caller ID, duration), and postal letter envelope (postmark date) in `debt_case_upsert`.
4. **Watch the Strict 1-Year FDCPA Clock (*Rotkiske v. Klemm*)**:
   - Under `15 U.S.C. § 1692k(d)`, an FDCPA lawsuit must be filed within **1 year from the exact date the violation occurred** (the U.S. Supreme Court eliminated the general discovery rule in *Rotkiske v. Klemm*, 589 U.S. 8 (2019)).
   - If an email or call occurred >1 year ago, pivot to **FCRA** (2-year discovery / 5-year repose), **NM UPA** (**4-year SOL** with treble damages!), or trigger a **fresh FCRA `§ 1681s-2(b)` clock** today by disputing any inaccurate/re-aged credit-report tradeline via certified mail!
5. **Send the Written Dispute Within 30 Days of the Validation Notice (`15 U.S.C. § 1692g(b)`)**:
   - A dispute mailed inside the 30 days after you receive the notice obliges the collector to **stop collecting until it mails verification**. A later dispute is still worth sending, but it does not trigger that stop.
   - `debt_case_list` returns `validation_dispute_deadline_30d`, counted from `first_contact_date`. The notice may arrive up to 5 days after first contact, so this is the safe (early) date. Record the real receipt date in `notes`.
6. **Check Active CFPB Consent Orders & State Licensing**:
   - Major debt buyers (e.g., **Portfolio Recovery Associates**, 2023 CFPB Stipulated Final Judgment & Order; Encore/Midland Credit Management) operate under federal consent orders banning unsubstantiated collection, time-barred litigation, and failure to document chain of title. Violations of an active consent order supercharge CFPB complaints and willful damages.
   - Verify whether each collector holds a required state license (e.g., **New Mexico Financial Institutions Division — CARA `NMSA § 61-18A`**). Collecting without a mandatory state license is an actionable deceptive practice under `15 U.S.C. § 1692e(5)/(10)` and `NMSA § 57-12-2`.

---

## 2. How to Catch Malicious / Actionable Violations (Audit Checklist)

| Violation Pattern | Statutory Hook | Evidence Needed | Damages / Leverage |
| :--- | :--- | :--- | :--- |
| **Illegal DOFD Re-Aging (>7 yrs + 180 days)** | FCRA `15 U.S.C. § 1681c(a)(4)`, `§ 1681s-2(b)`, `§ 1681n` | Official credit reports showing DOFD shifted forward or tradeline reported >7.5 yrs past original delinquency | Actual + \$100–\$1,000/violation + **uncapped punitive damages** + fees (after certified-mail CRA dispute!) |
| **Rubber-Stamp "Verification" After Dispute** | FCRA `15 U.S.C. § 1681s-2(b)` + `§ 1681n` | Certified-mail CRA dispute packet + CRA "verified as accurate" reply despite proof of error/time-bar/wrong balance | **Highest-value claim** — establishes reckless/willful disregard (`Safeco v. Burr`) for punitive damages |
| **Deceptive Email Subject Disguised as Merchant Alert** | FDCPA `15 U.S.C. § 1692e(10)`, `§ 1692e(11)`; NM UPA `NMSA § 57-12-2` | Raw `.eml` showing subject like `"A change to your AMAZON.COM account"` designed to trick recipient into opening a third-party debt email | FDCPA \$1,000 + actual + fees; NM UPA **3x treble damages** + fees (4-yr SOL) |
| **Missing Electronic Opt-Out in Collection Emails** | CFPB Reg F `12 CFR § 1006.6(e)` | Full email body lacking a "clear and conspicuous statement describing a reasonable and simple method by which the consumer can opt out" | FDCPA `§ 1692k` statutory + actual + fees |
| **Threatening Suit or Implying Enforceability on Time-Barred Debt** | FDCPA `15 U.S.C. § 1692e(2)(A), (5)`; Reg F `12 CFR § 1006.26(b)` | Collection email/letter on out-of-statute debt omitting clear time-barred disclosure or implying legal action | FDCPA + CFPB Consent Order violation + NM UPA treble damages |
| **Failure to Send 5-Day Validation Notice / Continued Collection After Dispute** | FDCPA `15 U.S.C. § 1692g(a)–(b)` | Chronological log showing initial contact without itemized validation notice within 5 days, or collection continuing after written dispute | FDCPA statutory + actual + fees |
| **Harassing Cadence (>7 calls in 7 days) or Post-Cease Contact** | FDCPA `15 U.S.C. § 1692c(c), § 1692d(5)`; Reg F `12 CFR § 1006.14(b)` | Call log / email timestamps after written cease-communication notice | Per-case statutory + actual (emotional distress) + fees |
| **Unlicensed State Collection** | NM CARA `NMSA § 61-18A-5`; FDCPA `§ 1692e(5)` | Screenshot of NM FID license lookup showing no active license on date of collection | NM UPA treble damages + regulatory complaint + FDCPA |
| **CA Direct Furnisher Liability (if CA applies)** | CA CCRAA `Cal. Civ. Code § 1785.25(a)`; Rosenthal `§ 1788` | Proof collector furnished known-inaccurate data | **Up to \$5,000 punitive damages per willful violation** (`§ 1785.31`) + fees, *even without prior CRA dispute* |

---

## 3. Step-by-Step Enforcement Escalation Ladder

1. **Phase 1 — Silent Evidence Assembly (Zero Contact Yet)**:
   - Pull official PDF credit reports from `AnnualCreditReport.com` (Equifax, Experian, TransUnion) + LexisNexis Consumer Disclosure.
   - Archive every collector email (`.eml` + Message-ID), voicemail, and letter. Check NM FID license registry and CFPB enforcement database.
   - Log each collector in `life-os_hub` (`debt_case_upsert`).
2. **Phase 2 — Trigger the Statutory Clocks (Certified Mail Only)**:
   - If any inaccurate, unverified, or re-aged tradeline appears on credit reports: send **Template H (FCRA Certified-Mail CRA Dispute)** to each reporting bureau (Equifax, Experian, TransUnion) detailing the exact inaccuracy and attaching documentary proof. This legally starts the **30-day `§ 1681s-2(b)` clock**.
   - If a collector is actively emailing/calling within the 1-year window: send **Template G (FDCPA `§ 1692g` Validation & `§ 1692c(c)` Electronic-Contact Cease Notice)** via certified mail (never admitting liability!).
3. **Phase 3 — Regulatory Multi-Filing (Creates Permanent Public Record)**:
   - File structured complaints attaching full exhibits with:
     - **CFPB (`consumerfinance.gov/complaint`)** — forces a formal written company response within 15 days (goldmine for admissions!).
     - **New Mexico Attorney General Consumer Protection Division (`nmdoj.gov`)** & **NM Financial Institutions Division** (for CARA violations).
     - **California DFPI (`dfpi.ca.gov`) / AG** (if California residency/debt applies) and **FTC (`reportfraud.ftc.gov`)**.
4. **Phase 4 — Fee-Shifting Consumer Litigation Counsel**:
   - Export the structured `debt_case_list` ledger + certified-mail green cards + CRA "verified" results + `.eml` bundle.
   - Consult 2–3 **NACA (`consumeradvocates.org`)** FCRA/FDCPA attorneys in your state. Because federal and state statutes mandate that the *defendant* pays reasonable attorney's fees, strong documented cases (especially post-dispute `§ 1681s-2(b)` verification failures or consent-order breaches) are routinely litigated on contingency at **\$0 upfront cost**.

---

## Template G: FDCPA `§ 1692g` Debt Validation & `§ 1692c(c)` Cease-Email Demand (Certified Mail)

> **IMPORTANT**: Never include SSN, DOB, or any admission that the debt is valid. Send via **USPS Certified Mail, Return Receipt Requested**.

```text
[YOUR FULL NAME]
[YOUR MAILING ADDRESS]

Date: [YYYY-MM-DD]
Via USPS Certified Mail, Return Receipt Requested (No. [TRACKING NUMBER])

To: [COLLECTOR NAME]
    Compliance & Legal Department
    [COLLECTOR ADDRESS]

Re: Formal Dispute, Demand for Statutory Validation (15 U.S.C. § 1692g), and
    Revocation of Electronic Communication Consent (15 U.S.C. § 1692c(c); 12 CFR § 1006.6(e))
    Alleged File / Reference No.: [FILE REF]
    Alleged Original Creditor: [ORIGINAL CREDITOR] (Account ending [LAST 4])

To Whom It May Concern:

I am writing in response to your communications dated [DATES] concerning the above-referenced alleged account. I dispute this alleged debt in its entirety. Nothing in this letter shall be construed as an acknowledgment of the validity of this debt, an agreement to pay, or a waiver of any statute of limitations defense.

Pursuant to the Fair Debt Collection Practices Act (15 U.S.C. § 1692g), CFPB Regulation F (12 CFR Part 1006), and applicable state consumer protection law, please provide complete written verification including:
1. Documentation proving you are legally authorized and licensed to collect in [STATE], and complete chain-of-title assignment records from the original creditor to your entity;
2. An itemized accounting from the original creditor showing the Date of First Delinquency (DOFD), date of last payment, principal, and every fee or interest charge; and
3. A copy of any original signed contract or written agreement bearing my signature.

CEASE ELECTRONIC & TELEPHONE COMMUNICATIONS: Pursuant to 15 U.S.C. § 1692c(c) and 12 CFR § 1006.6(e), I hereby opt out of all email, SMS, and telephone communications from your firm. Communicate with me solely by U.S. Mail at the address above, strictly for purposes permitted under 15 U.S.C. § 1692c(c)(1)-(3).

If this alleged obligation is beyond the applicable state statute of limitations, please cease all collection attempts and ensure no credit reporting agency continues to report any tradeline past the federal 7-year-plus-180-day limit under 15 U.S.C. § 1681c(a)(4). I am preserving all prior correspondence for regulatory and legal review.

Sincerely,

[YOUR SIGNATURE]
[YOUR FULL NAME]
```

---

## Template H: FCRA `15 U.S.C. § 1681i` / `§ 1681s-2(b)` Certified-Mail Credit Bureau Dispute

> **Send separately via USPS Certified Mail (Return Receipt Requested) to Equifax, Experian, and/or TransUnion — NEVER via online dispute portals.**
> - **Equifax Information Services LLC**, P.O. Box 740256, Atlanta, GA 30374-0256
> - **Experian**, P.O. Box 4500, Allen, TX 75013
> - **TransUnion Consumer Solutions**, P.O. Box 2000, Chester, PA 19016-2000

```text
[YOUR FULL NAME]
[YOUR CURRENT ADDRESS]

Date: [YYYY-MM-DD]
Via USPS Certified Mail, Return Receipt Requested (No. [TRACKING NUMBER])

To: [EQUIFAX / EXPERIAN / TRANSUNION] Dispute Department
    [BUREAU MAILING ADDRESS]

Re: Formal Dispute of Inaccurate / Obsolete Credit Reporting Pursuant to 15 U.S.C. § 1681i
    Report Confirmation / File Number: [REPORT NUMBER]

Dear Dispute Resolution Department:

Upon reviewing my official consumer credit file dated [REPORT DATE], I discovered inaccurate and/or unlawful reporting on the following tradeline(s):

1. Furnisher / Collector Name: [COLLECTOR NAME]
   Account Number (as shown on report): [MASKED ACCOUNT NUMBER]
   Specific Inaccuracy / Violation:
   [DESCRIBE EXACT FACTUAL ERROR — e.g.:
    - Obsolete / Illegally Re-Aged Debt: Original Date of First Delinquency (DOFD) was [MONTH/YEAR], exceeding the 7-year-plus-180-day statutory reporting cap under 15 U.S.C. § 1681c(a)(4); collector's own correspondence dated [DATE] (enclosed as Exhibit A) admits the debt is time-barred.
    - Incorrect Balance / Status / Duplicate Reporting: Explain exact dollar or status discrepancy with enclosed proof.]

Pursuant to 15 U.S.C. § 1681i(a), I request that you conduct a reasonable reinvestigation, forward ALL enclosed supporting documentation (not merely an abbreviated e-OSCAR code) to the furnisher so that it may perform its statutory duties under 15 U.S.C. § 1681s-2(b), and permanently delete the inaccurate tradeline within thirty (30) days.

Please also send me an updated copy of my consumer credit file and, if any portion is not deleted, a complete written description of the reinvestigation procedure used, including the business name, address, and telephone number of any furnisher contacted, pursuant to 15 U.S.C. § 1681i(a)(6)(B)(iii).

Enclosures:
- Copy of redacted government ID & utility bill (for identity verification only)
- Highlighted page from official credit report dated [DATE]
- Exhibit A: [Collector letter/email or payment/DOFD documentation]

Sincerely,

[YOUR SIGNATURE]
[YOUR FULL NAME]
```
