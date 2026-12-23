"""Synthetic Life OS: an invented household. All people, banks, bills and mail are made up."""
from __future__ import annotations

import json
import random
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from harness import Server

TODAY = date.today()
NOW = datetime.now(timezone.utc).replace(hour=15, minute=10, second=0, microsecond=0)


def d(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


def t(days: float = 0, hours: float = 0) -> str:
    return (NOW + timedelta(days=days, hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def put(db: sqlite3.Connection, table: str, rows: List[Dict[str, Any]]) -> None:
    for row in rows:
        db.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))


ACTIONS = [
    # slug, title, domain, priority, status, due, amount, owner, summary, next step
    ("water-heater-visit", "Be home for the water heater repair", "housing_auto", "P0", "open", 1, 140, "human", "Harbor Heating is coming between 9 and noon.", "Clear the cupboard in front of the heater."),
    ("renters-insurance", "Compare renters insurance before it renews", "finance_billing", "P0", "in_progress", 2, 228, "agent", "The renewal price went up 18% this year.", "Collect three quotes and put them in one table."),
    ("library-books", "Return the library books", "housing_auto", "P1", "open", -1, None, "human", "Three books. The fine is 25 cents a day.", "Drop them in the night box on the way to the market."),
    ("energy-rebate", "Send the heat pump rebate form", "benefits_id", "P1", "open", 5, 300, "agent", "The rebate closes at the end of the month.", "Fill in the form from the invoice and leave it as a draft."),
    ("dentist", "Book a dentist visit", "health_biometrics", "P1", "open", 9, None, "agent", "Last visit was seven months ago.", "Ask for a Tuesday or Thursday morning."),
    ("internet-plan", "Find a cheaper internet plan", "finance_billing", "P2", "waiting", 12, 65, "agent", "The two-year price ends next month.", "Waiting for Northwind Fiber to confirm the price."),
    ("bike-service", "Pick up the bike from the workshop", "housing_auto", "P2", "open", 6, 85, "human", "New chain and brake pads.", "Bring the ticket: B-204."),
    ("photo-backup", "Move old photos off the laptop", "system_infra", "P2", "open", 14, None, "agent", "The laptop has 6 GB left.", "Copy 2019 to 2022 to the home server and check the counts."),
    ("garden-plan", "Plan the spring garden beds", "work_projects", "P3", "open", 40, None, "human", "Tomatoes did badly by the north wall.", "Sketch two beds and list the seeds."),
    ("passport-photos", "Get passport photos taken", "benefits_id", "P2", "snoozed", 30, 18, "human", "The passport expires next autumn.", "Any pharmacy with a photo desk."),
    ("cancel-trial", "Cancel the video trial", "finance_billing", "P1", "done", -3, 15, "agent", "The free month ended this week.", "Done. The confirmation is in the inbox."),
    ("smoke-alarms", "Test the smoke alarms", "housing_auto", "P2", "done", -6, None, "human", "Kitchen alarm needed a new battery.", "Done."),
]

SIGNALS = [
    # source, from, subject, body, category, score, hours ago, status, thread
    ("gmail", "Harbor Heating <visits@harbor-heating.example.com>", "Your repair visit is tomorrow, 9 to 12", "Hi, this is a reminder that our engineer will visit tomorrow between 9:00 and 12:00. Please make sure someone is home.", "action_needed", 92, 2, "new", ""),
    ("gmail", "Willow Mutual <renewals@willow-mutual.example.com>", "Your renters policy renews in 2 days", "Your new yearly price is $228.00. If you do nothing, the policy renews by itself.", "bill_or_statement", 88, 5, "new", ""),
    ("fastmail", "Alex Rivera <alex@example.org>", "Re: \"Sunroom\" launch: what's left?", "I tested notes on the old phone and it's quick now. Can you look at the reminder order before Friday?", "action_needed", 81, 7, "new", ""),
    ("beeper", "Sam", "Sam", "Are we still on for dinner on Saturday?", "personal", 74, 1, "new", "chat-sam"),
    ("beeper", "Sam", "Sam", "I can bring the salad", "personal", 70, 0.8, "new", "chat-sam"),
    ("beeper", "Allotment group", "Allotment group", "The water will be off on Thursday morning.", "personal", 58, 20, "new", "chat-garden"),
    ("gmail", "City Library <notices@library.example.org>", "3 items are overdue", "Three items on your card were due yesterday. Return them to any branch.", "action_needed", 77, 11, "new", ""),
    ("fastmail", "Northwind Fiber <hello@northwind-fiber.example.com>", "Your quote: 500 Mbps for $45 a month", "Thanks for asking. The price holds for 14 days and there is no setup fee.", "financial", 72, 26, "new", ""),
    ("gmail", "Cedar Bank <alerts@cedar-bank.example.com>", "Your statement is ready", "Your card statement is ready. The minimum payment is $35.00.", "bill_or_statement", 66, 30, "triaged", ""),
    ("gmail", "Pedal Works <shop@pedal-works.example.com>", "Your bike is ready", "Ticket B-204 is ready to collect. We are open until 6 pm.", "action_needed", 64, 33, "triaged", ""),
    ("keep", "Notes", "Seeds to order", "Tomato 'Black Krim', basil, runner beans, marigold", "reference_doc", 48, 60, "triaged", ""),
    ("fastmail", "Weekly Reader <news@reader.example.net>", "Ten small apps worth a look", "This week: offline notes, a tide clock and a better timer.", "newsletter", 46, 49, "new", ""),
]

EVENTS = [
    (1, "09:00", "Water heater repair", "Home"), (0, "16:30", "Sunroom planning call", "Video call"), (3, "18:30", "Dinner with Sam", "Olive Street Kitchen"),
    (5, "10:00", "Dentist (hold)", "Not confirmed"), (8, "", "City holiday", ""), (12, "19:00", "Allotment meeting", "Community hall"),
    (-4, "11:00", "Eye test", "Lakeside Optics"), (18, "08:15", "Train to the coast", "Platform 4"), (-9, "15:00", "Bike drop-off", "Pedal Works"),
]

DOCS = [
    ("Household handbook.md", "text/markdown", "# Household handbook\n\n## Shutoffs\n- Water: under the kitchen sink, turn right.\n- Heater: grey switch behind the door.\n\n## Who to call\n- Heating: Harbor Heating\n- Internet: Northwind Fiber\n\n## Bins\nPaper on Tuesday, everything else on Friday.", 3),
    ("Sunroom launch notes.md", "text/markdown", "# Sunroom launch notes\n\nWe launch to 20 homes first. Each home gets one week.\n\n| Check | Owner |\n|---|---|\n| Notes sync | Alex |\n| Reminder order | You |\n| Old phone speed | Sam |\n\nWe stop if any home loses a note.", 1),
    ("Heat pump invoice.pdf", "application/pdf", "Invoice 1187. Harbor Heating. Heat pump service, parts and labour. Total $640.00. Paid.", 22),
    ("Garden beds.md", "text/markdown", "# Garden beds\n\nThe north wall gets four hours of sun. Move the tomatoes to the south bed and put salad in the north one.", 40),
    ("Renters policy.pdf", "application/pdf", "Willow Mutual renters policy. Contents up to $25,000. Deductible $250. Renews every year.", 200),
]

VAULT = [
    ("renters-policy", "insurance", "Renters insurance", "WM-0000-DEMO", "urgent", 2, "Willow Mutual", "Contents up to $25,000. Deductible $250."),
    ("library-card", "membership", "City Library card", "LIB-DEMO-01", "active", 210, "City Library", "Five loans at a time."),
    ("passport", "identity", "Passport", "DEMO-000000", "active", 300, "", "Kept in the blue folder."),
    ("internet", "account", "Internet at home", "NF-DEMO-77", "active", 28, "Northwind Fiber", "The two-year price ends next month."),
    ("heat-pump", "warranty", "Heat pump warranty", "HP-DEMO-1187", "active", 800, "Harbor Heating", "Parts for five years, labour for two."),
]

RUNS = [
    dict(slug="renters-insurance", title="Compare renters insurance before it renews", playbook="autopilot", status="needs_input", step="Handoff ready", age=0.12, ms=412000, tokens=184000,
         steps=["Read the current policy", "Collected quote: Willow Mutual", "Collected quote: Juniper Home", "Collected quote: Lantern Cover", "Built the comparison"],
         result="### Three quotes\n\n| Company | Per year | Contents | Deductible |\n|---|---|---|---|\n| Willow Mutual (now) | $228 | $25,000 | $250 |\n| Juniper Home | $171 | $25,000 | $250 |\n| Lantern Cover | $159 | $20,000 | $500 |\n\nJuniper Home gives the same cover for $57 less.",
         handoff="Juniper Home has the same cover for **$57 less a year**. Should I fill in the application and stop before the signature?"),
    dict(slug="cancel-trial", title="Cancel the video trial", playbook="autopilot", status="completed", step="Finished", age=3, ms=96000, tokens=41000,
         steps=["Opened the account page", "Turned off renewal", "Saved the confirmation"], result="The trial is cancelled. You keep access until the end of the month and will not be charged.", handoff=""),
    dict(slug="internet-plan", title="Find a cheaper internet plan", playbook="research", status="completed", step="Finished", age=1.2, ms=655000, tokens=239000,
         steps=["Checked which providers serve the street", "Compared four plans", "Asked Northwind Fiber to confirm"], result="**Northwind Fiber** is the best fit: 500 Mbps for $45 a month, $20 less than today. I asked them to confirm that there is no setup fee.", handoff=""),
    dict(slug="__inbox_clean__", title="Inbox sweep", playbook="inbox_clean", status="completed", step="Finished", age=0.4, ms=133000, tokens=52000,
         steps=["Read 64 messages", "Archived 41", "Kept 23"], result="Archived 41 messages and kept 23. Nothing from a person was archived.", handoff=""),
]

CLEAN = [
    ("gmail", "Shoe Barn <deals@shoe-barn.example.com>", "Last chance: 40% off boots", "promo_marketing", 96, "Bulk marketing mail with an unsubscribe link"),
    ("gmail", "Parcel Post <track@parcel-post.example.com>", "Delivered: your parcel", "auto_ack_resolved", 93, "Delivery already completed"),
    ("fastmail", "Weekly Reader <news@reader.example.net>", "Ten small apps worth a look", "newsletter", 91, "Newsletter you have not opened in a month"),
    ("fastmail", "Forum Digest <digest@forum.example.org>", "12 new replies this week", "newsletter", 90, "Automatic digest"),
    ("beeper", "Pharmacy alerts", "Your order has been collected", "auto_ack_resolved", 92, "Already completed"),
    ("gmail", "Alex Rivera <alex@example.org>", "Re: launch: what's left?", "", 95, "A person wrote to you"),
    ("gmail", "Willow Mutual <renewals@willow-mutual.example.com>", "Your renters policy renews in 2 days", "", 94, "It has a deadline"),
]


def _mail(db: sqlite3.Connection) -> None:
    rows = []
    for n, (src, who, subject, body, cat, score, ago, status, thread) in enumerate(SIGNALS):
        rows.append(dict(source=src, external_id=f"demo-{src}-{n}", thread_id=thread or f"t-{n}", timestamp=t(hours=-ago), sender_or_owner=who, title_or_subject=subject, snippet_or_body=body, labels_or_path="INBOX", url="", importance_score=score, category=cat, triage_status=status))
    for n, (day, at, title, where) in enumerate(EVENTS):
        stamp = f"{d(day)}T{at}:00" if at else d(day)
        rows.append(dict(source="gcalendar", external_id=f"demo-cal-{n}", timestamp=stamp, sender_or_owner="Home calendar", title_or_subject=title, snippet_or_body=where, labels_or_path="Home", url="", importance_score=60, category="calendar_event", triage_status="triaged", raw_meta_json=json.dumps({"location": where, "all_day": not at})))
    for n, (name, mime, body, age) in enumerate(DOCS):
        rows.append(dict(source="gdrive", external_id=f"demo-doc-{n}", timestamp=t(days=-age), sender_or_owner="You", title_or_subject=name, snippet_or_body=body, labels_or_path="Home", url="", mime_type=mime, importance_score=60, category="reference_doc", triage_status="triaged"))
    put(db, "correspondence_index", rows)
    put(db, "sync_state", [dict(source=s, total_ingested=n, last_delta_count=c, last_status="ok", last_sync_at=t(hours=-0.4), host="studio-mac") for s, n, c in (("gmail", 1840, 6), ("fastmail", 612, 3), ("beeper", 930, 4), ("gcalendar", 74, 1), ("gdrive", 156, 0), ("keep", 48, 1))])


def _runs(db: sqlite3.Connection) -> None:
    for n, run in enumerate(RUNS):
        start = NOW - timedelta(days=run["age"])
        end = start + timedelta(milliseconds=run["ms"])
        steps = [{"ts": (start + (end - start) * (i + 1) / len(run["steps"])).strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": "tool", "label": s, "state": "DONE"} for i, s in enumerate(run["steps"])]
        stamp = "%Y-%m-%dT%H:%M:%SZ"
        put(db, "agent_runs", [dict(run_id=f"run-demo-{n + 1:02d}", action_slug=run["slug"], action_title=run["title"], playbook=run["playbook"], host="studio-mac", status=run["status"], conversation_id="", prompt="### your Message\nPlease take care of this.\n", current_step=run["step"], steps_json=json.dumps(steps), result_md=run["result"], handoff_md=run["handoff"], duration_ms=run["ms"], tokens_total=run["tokens"], started_at=start.strftime(stamp), updated_at=end.strftime(stamp), finished_at=end.strftime(stamp))])


def _cleaner(db: sqlite3.Connection) -> None:
    for n in range(5):
        put(db, "cleanup_runs", [dict(clean_id=f"clean-demo-{n}", trigger="auto_clean" if n else "manual_sweep", channels_json='["gmail","fastmail","beeper"]', scanned_count=64 - n * 5, archived_count=41 - n * 6, kept_count=23 + n, host="studio-mac", started_at=t(days=-n, hours=-6), finished_at=t(days=-n, hours=-5.9))])
    for n in reversed(range(12)):
        ch, who, subject, bucket, conf, why = CLEAN[n % 5]
        put(db, "cleanup_items", [dict(clean_id=f"clean-demo-{n // 4}", channel=ch, external_id=f"old-{n}", sender=who, subject=subject, preview="", timestamp=t(days=-n / 3), bucket=bucket, confidence=conf, reason=why, status="archived", actioned_at=t(days=-n / 3))])
    config = json.loads(db.execute("SELECT value_json FROM cleaner_config WHERE key = 'settings'").fetchone()[0])
    db.execute("UPDATE cleaner_config SET value_json = ? WHERE key = 'settings'", (json.dumps({**config, "last_auto_clean_at": t(hours=-6)}),))
    db.execute("DELETE FROM cleaner_rules")
    put(db, "cleaner_rules", [dict(rule_type="never_archive", channel="all", pattern=p, note=n) for p, n in (("alex@example.org", "Always keep"), ("harbor-heating.example.com", "Repair visits"), ("library.example.org", "Due dates"))])


def _money(db: sqlite3.Connection, rng: random.Random) -> None:
    put(db, "fin_items", [dict(item_id=f"item-{i}", env="sandbox", institution_name=n, institution_color=c, products_json='["transactions"]', status="active", last_sync_at=t(hours=-1)) for i, (n, c) in enumerate((("Cedar Bank", "#0f766e"), ("Juniper Invest", "#6d28d9")))])
    acct = [
        ("checking", "item-0", "Cedar Bank", "Everyday Checking", "0101", "depository", "checking", 4218.55, {}),
        ("savings", "item-0", "Cedar Bank", "Rainy Day Savings", "0202", "depository", "savings", 11650.0, {}),
        ("card", "item-0", "Cedar Bank", "Leaf Card", "0303", "credit", "credit card", 642.18, dict(credit_limit=6000, apr_pct=19.9, min_payment=35, next_due_date=d(8), last_statement_balance=588.4)),
        ("invest", "item-1", "Juniper Invest", "Long-term account", "0404", "investment", "brokerage", 18240.0, {}),
        ("bike", "", "Manual", "Bike loan", "0505", "loan", "loan", 420.0, dict(is_manual=1)),
    ]
    put(db, "fin_accounts", [dict(account_id=a, item_id=i, institution_name=n, name=l, mask=m, type=k, subtype=s, current_balance=b, available_balance=b, **x) for a, i, n, l, m, k, s, b, x in acct])
    shops = [("Corner Market", "GROCERIES", 22, 96, 7), ("Olive Street Kitchen", "DINING_AND_COFFEE", 9, 48, 6), ("City Transit", "TRANSPORTATION", 3, 24, 5), ("Pedal Works", "TRANSPORTATION", 30, 85, 45), ("Paper & Pine", "GENERAL_MERCHANDISE", 8, 60, 13), ("Lakeside Optics", "MEDICAL", 40, 90, 60)]
    monthly = [("Maple Court Rentals", "RENT_AND_UTILITIES", -1450.0, 1), ("Bright Power", "RENT_AND_UTILITIES", -86.4, 12), ("Metro Internet", "RENT_AND_UTILITIES", -65.0, 18), ("Tidal Music Club", "ENTERTAINMENT", -11.0, 21), ("Studio Payroll", "INCOME", 3650.0, 3)]
    rows, n = [], 0
    for back in range(0, 175):
        day = TODAY - timedelta(days=back)
        for name, cat, amount, dom in monthly:
            if day.day == dom:
                rows.append((day, "checking", name, amount, cat))
        for name, cat, low, high, every in shops:
            if rng.random() < 1.3 / every:
                rows.append((day, "card", name, -round(rng.uniform(low, high), 2), cat))
    for day, account, name, amount, cat in rows:
        n += 1
        put(db, "fin_transactions", [dict(transaction_id=f"tx-{n}", account_id=account, item_id="item-0", date=day.isoformat(), name=name.upper(), merchant_name=name, amount=amount, category_primary=cat, pending=1 if day == TODAY else 0)])
    for sid, tick, name, sector, qty, cost, price, chg in (("s1", "DEMOW", "World Index Fund (demo)", "Diversified", 92, 118.0, 141.2, 0.6), ("s2", "DEMOB", "Bond Index Fund (demo)", "Bonds", 55, 50.5, 49.1, -0.1), ("s3", "DEMOE", "Clean Energy Fund (demo)", "Energy", 40, 62.0, 63.75, 1.4)):
        put(db, "fin_securities", [dict(security_id=sid, ticker=tick, name=name, sec_type="etf", sector=sector, close_price=price, live_price=price, live_change_pct=chg, close_price_as_of=d(-1), live_updated_at=t(hours=-1))])
        put(db, "fin_holdings", [dict(holding_key=f"invest:{sid}", account_id="invest", item_id="item-1", security_id=sid, quantity=qty, institution_price=price, institution_value=round(qty * price, 2), cost_basis=qty * cost, institution_price_as_of=d(-1))])
    for q in range(4):
        put(db, "fin_investment_txns", [dict(inv_tx_id=f"div-{q}", account_id="invest", item_id="item-1", security_id="s1", date=d(-30 - 91 * q), name="Dividend", tx_type="cash", subtype="dividend", amount=-(41.2 - q * 2))])
    for n, (name, cat, amount, dom) in enumerate(monthly):
        last = max(r[0] for r in rows if r[2] == name)
        nxt = (last.replace(day=1) + timedelta(days=32)).replace(day=dom)
        put(db, "fin_recurring", [dict(stream_id=f"rec-{n}", account_id="checking", item_id="item-0", direction="inflow" if amount > 0 else "outflow", merchant_name=name, description=name, category=cat, average_amount=abs(amount), last_amount=abs(amount), last_date=last.isoformat(), next_expected_date=nxt.isoformat())])
    invest, cash, debt = 18240.9, 15868.55, 1062.18
    for back in range(90):
        put(db, "fin_net_worth_snapshots", [dict(snap_date=d(-back), cash_usd=round(cash, 2), investments_usd=round(invest, 2), credit_debt_usd=debt - 420, loan_debt_usd=420, net_worth_usd=round(cash + invest - debt, 2))])
        cash -= rng.uniform(-60, 110)
        invest -= rng.uniform(-60, 95)
    put(db, "fin_budgets", [dict(category=c, monthly_limit_usd=m) for c, m in (("GROCERIES", 420), ("DINING_AND_COFFEE", 180), ("TRANSPORTATION", 120), ("ENTERTAINMENT", 40))])


def _privacy(db: sqlite3.Connection) -> None:
    ids = [r[0] for r in db.execute("SELECT id FROM broker_registry ORDER BY id")]
    for i in ids:
        status = "verified_removed" if i % 5 in (0, 1) else "suppressed" if i % 5 == 2 else "requested" if i % 5 == 3 else "not_checked"
        db.execute("UPDATE broker_registry SET status = ?, last_checked = ?, evidence_note = '', notes = '' WHERE id = ?", (status, "" if status == "not_checked" else d(-(i % 60) - 1), i))
    now = t()
    put(db, "ccpa_cases", [dict(broker=b, status=s, sent_date=d(-a), deadline_45d=d(45 - a), ticket_ref=f"DEMO-{n:03d}", next_action=x, updated_at=now) for n, (b, s, a, x) in enumerate((("Example People Finder", "acknowledged", 38, "Check that the record is gone."), ("Sample Data Co", "sent", 12, "Wait for the first reply."), ("Demo Address Lookup", "portal_required", 20, "They want the request on their own form.")))])
    accounts = [("Cedar Bank", "cedar-bank.example.com", "keep", "ok", 1, 1, 0), ("Shoe Barn", "shoe-barn.example.com", "unreviewed", "rotate_p1", 0, 0, 1), ("Old Photo Host", "photos.example.net", "delete_selected", "rotate_p0", 0, 0, 1), ("City Library", "library.example.org", "keep", "ok", 0, 0, 0), ("Forum Digest", "forum.example.org", "unreviewed", "weak", 0, 0, 0), ("Northwind Fiber", "northwind-fiber.example.com", "keep", "ok", 1, 0, 0), ("Pedal Works", "pedal-works.example.com", "unreviewed", "rotate_p1", 0, 0, 1)]
    for name, dom, decision, rotation, totp, passkey, reused in accounts:
        put(db, "account_inventory", [dict(service_name=name, domain=dom, account_email="you@example.com", user_decision=decision, in_1password=1, op_title=name, has_password=1, auth_method="password", has_totp=totp, has_passkey=passkey, passkey_supported=1, is_reused_password=reused, rotation_status=rotation, rotation_reason="This password is used on another site." if reused else "", has_financial_or_tax_data=int(name == "Cedar Bank"), tosdr_grade="C", updated_at=now)])
    put(db, "data_sharing_edges", [dict(source_service=s, target_entity=x, edge_type=e, risk_level=r, status="active", notes=n, discovered_at=now, updated_at=now) for s, x, e, r, n in (("Shoe Barn", "Sample Ad Network", "adtech_tracker", "medium", "Shares your order history."), ("Old Photo Host", "2021 breach list", "breach_exposure", "high", "Email and password hash."), ("Photo Printer app", "Cloud drive", "oauth_grant", "low", "It can still read one folder."))])
    put(db, "spam_senders", [dict(sender_domain=s, sender_address=f"news@{s}", classification=c, message_count=m, has_rfc8058=r, action_taken=a, post_unsub_violations=v, updated_at=now) for s, c, m, r, a, v in (("shoe-barn.example.com", "marketing_bulk", 38, 1, "pending", 0), ("prizes.example.net", "true_spam", 12, 0, "pending", 0), ("reader.example.net", "newsletter", 9, 1, "rfc8058_unsubscribed", 1))])
    put(db, "osint_snapshots", [dict(run_date=d(-2), source_tool=s, query_target="you@example.com", finding_key=k, status=st, severity=sv, first_seen=d(-60), last_seen=d(-2)) for s, k, st, sv in (("breach check", "Old Photo Host, 2021", "active", "high"), ("web search", "Address on Example People Finder", "removed", "medium"))])


def build(home: Path) -> Dict[str, Any]:
    with Server("life", home) as srv:
        srv.call("life_app_dashboard_data", tab="all")
        for slug, title, domain, prio, status, due, amount, owner, summary, step in ACTIONS:
            extra = {"amount_usd": amount} if amount is not None else {}
            srv.call("life_action_upsert", slug=slug, title=title, domain=domain, priority=prio, status=status, due_date=d(due), summary=summary, next_step=step, owner=owner, event_note="Added from the inbox", **extra)
        for slug, cat, name, ident, status, key, who, details in VAULT:
            srv.call("life_obligation_upsert", slug=slug, category=cat, name=name, identifier=ident, status=status, key_date=d(key), contact_info=who, details=details)
    main = sqlite3.connect(next(home.rglob("life_os.db")))
    main.execute("UPDATE action_items SET snooze_until = ? WHERE status = 'snoozed'", (d(14),))
    _mail(main)
    _runs(main)
    _cleaner(main)
    _money(main, random.Random(5))
    _privacy(main)
    main.commit()
    main.close()
    with Server("life", home) as srv:
        state = srv.call("life_app_dashboard_data", tab="all")
        events = {a[0]: srv.call("life_action_events", slug=a[0])["events"] for a in ACTIONS}
        previews = {str(doc["id"]): srv.call("life_drive_preview", id=doc["id"]) for doc in state["drive_docs"]}
        runs = {r["run_id"]: srv.call("life_agent_status", run_id=r["run_id"]) for r in state["agent_runs"]}
        transactions = srv.call("life_finance_transactions", action="query", limit=250)["transactions"]
    # Shown as already set up, so the demo never opens on a form that asks for bank keys.
    state["finance"]["config"].update(configured=True, env="sandbox", has_client_id=True, has_sandbox_secret=True, client_id_masked="demo", trial_slots_used=2, trial_slots_remaining=8, last_sync_at=t(hours=-1))
    state["kpis"]["plaid_configured"] = True
    scan = [dict(channel=c, external_id=f"scan-{n}", thread_id="", sender=w, subject=s, preview="", timestamp=t(hours=-3 - n * 2), url="", verdict="archive" if b else "keep", bucket=b or "action_needed", confidence=conf, reason=why) for n, (c, w, s, b, conf, why) in enumerate(CLEAN)]
    return {"state": state, "events": events, "previews": previews, "runs": runs, "transactions": transactions, "scan": scan}
