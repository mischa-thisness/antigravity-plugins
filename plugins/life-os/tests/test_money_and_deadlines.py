#!/usr/bin/env python3
"""Money maths, Plaid sync safety, the local Link page, statutory deadlines and privacy importers.

Hermetic: temp HOME/config/data folders, Plaid and `op` replaced by fakes, loopback sockets only.
"""
from __future__ import annotations

import http.server
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

os.environ["CORTEX_NO_SYNC"] = "1"
SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import life_finance as lf  # noqa: E402
import life_plaid_link as lpl  # noqa: E402
import privacy_importer as pi  # noqa: E402
import privacy_mcp as pm  # noqa: E402
import privacy_reconciler as pr  # noqa: E402

TODAY = date.today()
NOW = lf.utc_now_iso()


def ago(days: int) -> str:
    return (TODAY - timedelta(days=days)).isoformat()


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for name, value in (("SECRETS_DIR", self.dir / "cfg"), ("SECRETS_FILE", self.dir / "cfg" / "plaid_secrets.json")):
            p = mock.patch.object(lf, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.conn = pm.init_db(self.dir / "data")
        lf.ensure_finance_schema(self.conn)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS sync_state(source TEXT PRIMARY KEY, cursor TEXT, total_ingested INT, "
            "last_delta_count INT, last_status TEXT, last_error TEXT, last_sync_at TEXT, host TEXT)"
        )
        self.addCleanup(self.conn.close)

    def acct(self, aid: str, kind: str, bal: float, name: str = "Acct", **extra) -> None:
        cols = {"account_id": aid, "item_id": "it", "institution_name": name, "name": name, "type": kind, "current_balance": bal, **extra}
        self.conn.execute(f"INSERT INTO fin_accounts({','.join(cols)}) VALUES({','.join('?' * len(cols))})", tuple(cols.values()))
        self.conn.commit()

    def tx(self, tid: str, amount: float, name: str, days: int = 3, cat: str = "SHOPPING", detail: str = "", aid: str = "chk") -> None:
        self.conn.execute(
            "INSERT INTO fin_transactions(transaction_id, account_id, item_id, date, name, amount, category_primary, category_detailed, updated_at) "
            "VALUES(?, ?, 'it', ?, ?, ?, ?, ?, ?)", (tid, aid, ago(days), name, amount, cat, detail, NOW))
        self.conn.commit()

    def holding(self, aid: str, sid: str, qty: float, value: float, **sec) -> None:
        cols = {"security_id": sid, "ticker": sid, "sec_type": "equity", **sec}
        self.conn.execute(f"INSERT INTO fin_securities({','.join(cols)}) VALUES({','.join('?' * len(cols))})", tuple(cols.values()))
        self.conn.execute(
            "INSERT INTO fin_holdings(holding_key, account_id, security_id, quantity, institution_price, institution_value, institution_price_as_of) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)", (f"{aid}::{sid}", aid, sid, qty, value / qty, value, ago(0)))
        self.conn.commit()

    def kpis(self) -> dict:
        return lf.build_finance_dashboard(self.conn)["kpis"]


class MoneyMath(Base):
    def test_overpaid_card_is_not_debt(self) -> None:
        self.acct("chk", "depository", 100.0)
        self.acct("card", "credit", -50.0)
        self.assertEqual(self.kpis()["net_worth"], 150.0)
        self.assertEqual(lf.record_net_worth_snapshot(self.conn)["net_worth_usd"], 150.0)

    def test_hand_entered_debt_counts_with_either_sign(self) -> None:
        self.acct("l1", "loan", -300.0, is_manual=1)
        self.acct("l2", "loan", 200.0, is_manual=1)
        self.assertEqual(self.kpis()["net_worth"], -500.0)

    def test_brokerage_without_holdings_still_counts(self) -> None:
        self.acct("b1", "investment", 1000.0)
        self.acct("b2", "investment", 7000.0)
        self.holding("b1", "AAA", 10, 1000.0)
        self.assertEqual(self.kpis()["net_worth"], 8000.0)
        self.assertEqual(lf.record_net_worth_snapshot(self.conn)["net_worth_usd"], 8000.0)

    def test_hidden_brokerage_is_left_out(self) -> None:
        self.acct("b1", "investment", 1000.0, is_hidden=1)
        self.holding("b1", "AAA", 10, 1000.0)
        k = self.kpis()
        self.assertEqual((k["net_worth"], k["invested_value"]), (0.0, 0.0))

    def test_old_live_quote_does_not_beat_newer_brokerage_price(self) -> None:
        self.acct("b1", "investment", 1000.0)
        self.holding("b1", "AAA", 10, 1000.0, live_price=500.0, live_change_pct=3.0, live_updated_at=f"{ago(30)}T10:00:00Z")
        k = self.kpis()
        self.assertEqual((k["net_worth"], k["day_gain"]), (1000.0, 0.0))

    def test_stock_or_etf_named_like_a_coin_is_priced_as_a_stock(self) -> None:
        urls = []

        def fake(req, timeout=0):
            urls.append(req.full_url)
            raise OSError("offline")

        with mock.patch.object(urllib.request, "urlopen", fake):
            lf._fetch_yahoo_quote("BTC", "etf")
            lf._fetch_yahoo_quote("LTC", "equity")
            lf._fetch_yahoo_quote("BTC", "cryptocurrency")
        self.assertEqual([u.split("/chart/")[1].split("?")[0] for u in urls], ["BTC", "LTC", "BTC-USD"])

    def test_buying_a_dividend_fund_is_not_dividend_income(self) -> None:
        for i, (kind, sub, name, amt) in enumerate((
            ("buy", "buy", "BUY Schwab US Dividend Equity ETF", 900.0),
            ("buy", "dividend reinvestment", "DRIP", 12.0),
            ("cash", "dividend", "Dividend received", -12.0),
        )):
            self.conn.execute(
                "INSERT INTO fin_investment_txns(inv_tx_id, account_id, date, name, tx_type, subtype, amount) VALUES(?, 'b', ?, ?, ?, ?, ?)",
                (str(i), ago(2), name, kind, sub, amt))
        self.assertEqual(lf.build_portfolio_report(self.conn)["dividends_12m"], 12.0)

    def test_mortgage_at_the_card_issuers_bank_is_still_spending(self) -> None:
        self.acct("chk", "depository", 5000.0, "Ally")
        self.acct("card", "credit", 100.0, "Chase Sapphire")
        self.tx("m", -2000.0, "CHASE HOME", cat="LOAN_PAYMENTS", detail="LOAN_PAYMENTS_MORTGAGE_PAYMENT")
        self.tx("c", -100.0, "CHASE CARD", cat="LOAN_PAYMENTS", detail="LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
        self.assertEqual(self.kpis()["spend_30d"], 2000.0)

    def test_users_own_transfer_choice_survives_a_refresh(self) -> None:
        self.acct("chk", "depository", 5000.0)
        self.tx("rent", -900.0, "Zelle to landlord", cat="TRANSFER_OUT")
        self.assertEqual(self.kpis()["spend_30d"], 0.0)
        self.conn.execute("UPDATE fin_transactions SET user_category = 'RENT', is_transfer = 0")
        self.assertEqual(self.kpis()["spend_30d"], 900.0)
        lf._upsert_plaid_transactions(self.conn, "it", [{
            "transaction_id": "rent", "account_id": "chk", "amount": 900, "date": ago(3), "name": "Zelle",
            "personal_finance_category": {"primary": "TRANSFER_OUT"}}])
        self.assertEqual(self.kpis()["spend_30d"], 900.0)

    def test_edits_on_a_pending_charge_move_to_the_posted_one(self) -> None:
        self.tx("pend", -10.0, "Cafe")
        self.conn.execute("UPDATE fin_transactions SET user_category = 'WORK', notes = 'expense it'")
        lf._upsert_plaid_transactions(self.conn, "it", [{
            "transaction_id": "post", "pending_transaction_id": "pend", "account_id": "chk", "amount": 10.5, "date": ago(1), "name": "Cafe"}])
        row = self.conn.execute("SELECT user_category, notes, amount FROM fin_transactions WHERE transaction_id = 'post'").fetchone()
        self.assertEqual(tuple(row), ("WORK", "expense it", -10.5))

    def test_net_worth_change_compares_with_the_previous_day(self) -> None:
        self.acct("chk", "depository", 130.0)
        for d, v in ((2, 50.0), (1, 100.0)):
            self.conn.execute("INSERT INTO fin_net_worth_snapshots(snap_date, net_worth_usd) VALUES(?, ?)", (ago(d), v))
        self.assertEqual(self.kpis()["net_worth_delta"], 30.0)
        lf.record_net_worth_snapshot(self.conn)
        self.assertEqual(self.kpis()["net_worth_delta"], 30.0)

    def test_bill_due_on_the_31st_returns_to_the_31st(self) -> None:
        rc = {"frequency": "MONTHLY", "next_expected_date": "2026-01-31"}
        _, occ = lf.project_recurring_occurrences(rc, today=date(2026, 1, 15), window_start=date(2026, 1, 1), window_end=date(2026, 5, 31))
        self.assertEqual(occ, ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30", "2026-05-31"])

    def test_muting_a_locally_detected_subscription_works(self) -> None:
        self.acct("chk", "depository", 10.0)
        for i, d in enumerate((62, 32, 2)):
            self.tx(f"n{i}", -15.0, "Netflix", days=d, cat="STREAMING_AND_MEDIA")
        streams = lf.build_finance_dashboard(self.conn)["recurring"]
        self.assertEqual(len(streams), 1)
        self.conn.execute("UPDATE fin_recurring SET is_muted = 1 WHERE stream_id = ?", (streams[0]["stream_id"],))
        self.assertEqual(lf.build_finance_dashboard(self.conn)["recurring"], [])

    def test_updating_only_the_balance_keeps_a_manual_loan_a_loan(self) -> None:
        first = lf.upsert_manual_account(self.conn, {"name": "Car", "type": "loan", "current_balance": 9000, "apr_pct": 6.5})
        got = lf.upsert_manual_account(self.conn, {"account_id": first["account_id"], "current_balance": 8000})
        self.assertEqual((got["type"], got["name"], got["apr_pct"], got["current_balance"]), ("loan", "Car", 6.5, 8000.0))


class CsvImport(Base):
    def load(self, text: str) -> dict:
        return lf.import_csv_transactions(self.conn, account_id="a", csv_text=text)

    def rows(self) -> list:
        return [tuple(r) for r in self.conn.execute("SELECT date, amount, is_transfer FROM fin_transactions ORDER BY date, amount")]

    def test_venmo_spaced_minus(self) -> None:
        self.load("Account Statement\n,ID,Datetime,Type,Note,From,To,Amount (total)\n,1,2026-01-05T10:00:00,Payment,pizza,Me,Al,- $25.00\n,2,2026-01-06T10:00:00,Payment,rent,Al,Me,+ $40.00\n")
        self.assertEqual(self.rows(), [("2026-01-05", -25.0, 0), ("2026-01-06", 40.0, 0)])

    def test_overlapping_exports_do_not_double_but_equal_rows_stay(self) -> None:
        self.load("Date,Description,Amount\n01/03/2026,Coffee,-4\n01/03/2026,Coffee,-4\n")
        res = self.load("Date,Description,Amount\n01/09/2026,Books,-20\n01/03/2026,Coffee,-4\n01/03/2026,Coffee,-4\n")
        self.assertEqual((res["imported"], res["duplicates"]), (1, 2))
        self.assertEqual(len(self.rows()), 3)

    def test_month_names_parse_and_nonsense_is_skipped_not_dated_today(self) -> None:
        res = self.load('Date,Description,Amount\n"Jan 5, 2026",A,-1\nTotal,B,-2\n')
        self.assertEqual((self.rows(), res["skipped"]), ([("2026-01-05", -1.0, 0)], 1))

    def test_robinhood_trades_are_not_spending(self) -> None:
        self.load("Activity Date,Description,Trans Code,Amount\n1/5/2026,Bought X,Buy,($500.00)\n1/6/2026,Gold fee,GOLD,($5.00)\n")
        self.assertEqual(self.rows(), [("2026-01-05", -500.0, 1), ("2026-01-06", -5.0, 0)])


class SharedFixes(Base):
    def test_failed_plaid_removal_keeps_the_token_and_the_rows(self) -> None:
        import life_mcp
        lf.save_secrets({"env": "sandbox", "client_id": "c", "sandbox_secret": "s", "items": {"it": {"access_token": "tok", "env": "sandbox"}}})
        self.acct("a", "depository", 5)
        args = {"action": "disconnect_item", "item_id": "it", "confirm_remove_at_plaid": True}
        with mock.patch.object(lf.PlaidClient, "remove_item", side_effect=lf.PlaidAPIError("down")):
            with self.assertRaises(ValueError):
                life_mcp.handle_tool("life_finance_manage", args, self.conn, self.dir / "data")
        self.assertIn("it", lf.load_secrets()["items"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM fin_accounts").fetchone()[0], 1)

    def test_privacy_rows_are_stamped_in_utc(self) -> None:
        from datetime import datetime, timezone
        pm.handle_tool("ccpa_upsert_case", {"broker": "B", "status": "sent"}, self.conn)
        got = datetime.strptime(self.conn.execute("SELECT updated_at FROM ccpa_cases").fetchone()[0], "%Y-%m-%d %H:%M:%S")
        self.assertLess(abs((datetime.now(timezone.utc).replace(tzinfo=None) - got).total_seconds()), 60)

    @unittest.skipIf(os.name == "nt", "POSIX record locks")
    def test_private_file_keeps_sqlite_locks(self) -> None:
        import subprocess
        from private_files import private_file
        db = self.dir / "lock.db"
        c = sqlite3.connect(private_file(db), isolation_level=None)
        c.execute("CREATE TABLE t(x)")
        c.execute("BEGIN IMMEDIATE")
        private_file(db)  # a second open and close here used to drop the lock
        code = "import sqlite3,sys; sqlite3.connect(sys.argv[1], timeout=0).execute('BEGIN IMMEDIATE')"
        r = subprocess.run([sys.executable, "-c", code, str(db)], capture_output=True, text=True)
        c.close()
        self.assertIn("locked", r.stderr)

    def test_mesh_token_is_not_sent_to_a_redirect_target(self) -> None:
        import life_sync
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
                self.end_headers()

            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with self.assertRaises(urllib.error.HTTPError):
            life_sync._mesh_call(f"http://127.0.0.1:{srv.server_port}", "tok", "/v1/x", {})
        self.assertEqual(seen, [])


class PlaidSync(Base):
    def configure(self, *items: str) -> None:
        lf.save_secrets({"env": "sandbox", "client_id": "c", "sandbox_secret": "s",
                         "items": {i: {"access_token": f"tok-{i}", "env": "sandbox"} for i in items}})

    def test_database_stays_writable_while_plaid_is_slow(self) -> None:
        self.configure("it1")
        db = str(self.dir / "data" / "life_os.db")
        blocked = []

        def post(client, path, payload, timeout=35):
            other = sqlite3.connect(db, timeout=0)
            try:
                other.execute("INSERT OR REPLACE INTO fin_budgets(category, monthly_limit_usd) VALUES('X', 1)")
                other.commit()
            except sqlite3.OperationalError:
                blocked.append(path)
            finally:
                other.close()
            acct = {"account_id": "a", "name": "A", "type": "depository", "balances": {"current": 5}}
            return {
                "/item/get": {"item": {}},
                "/transactions/sync": {"added": [{"transaction_id": "t", "account_id": "a", "amount": 1, "date": ago(1), "name": "n"}], "next_cursor": "c1"},
                "/transactions/recurring/get": {"outflow_streams": [{"stream_id": "s", "average_amount": {"amount": 1}}]},
                "/investments/holdings/get": {"securities": [{"security_id": "x"}], "holdings": [{"account_id": "a", "security_id": "x", "quantity": 1}]},
                "/investments/transactions/get": {"investment_transactions": [{"investment_transaction_id": "i", "account_id": "a"}]},
            }.get(path, {"accounts": [acct]})

        with mock.patch.object(lf.PlaidClient, "post", post):
            self.assertTrue(lf.sync_item(self.conn, "it1")["ok"])
        self.assertEqual(blocked, [])

    def test_read_timeout_is_a_plaid_error(self) -> None:
        with mock.patch.object(urllib.request, "urlopen", side_effect=TimeoutError("read timed out")):
            with self.assertRaises(lf.PlaidAPIError):
                lf.PlaidClient("c", "s", "sandbox").post("/item/get", {})

    def test_one_failing_bank_does_not_stop_the_rest(self) -> None:
        self.configure("bad", "good")

        def one(conn, iid, inv_days=730):
            if iid == "bad":
                raise RuntimeError("boom")
            return {"ok": True, "item_id": iid}

        with mock.patch.object(lf, "sync_item", one):
            res = lf.sync_all_items(self.conn)
        self.assertEqual([i["ok"] for i in res["items"]], [False, True])

    def test_token_saved_by_another_process_during_linking_survives(self) -> None:
        self.configure()

        class Fake:
            def __init__(self, *a, **k): pass
            def exchange_public_token(self, t): return {"access_token": "new", "item_id": "mine"}
            def get_institution(self, i): return {}

            def get_item(self, t):
                cfg = lf.load_secrets()
                cfg["items"]["theirs"] = {"access_token": "other", "env": "sandbox"}
                lf.save_secrets(cfg)
                return {}

        with mock.patch.object(lf, "PlaidClient", Fake):
            lf.register_linked_item(self.conn, public_token="p", env="sandbox", auto_sync=False)
        self.assertEqual(set(lf.load_secrets()["items"]), {"mine", "theirs"})

    def test_damaged_secrets_file_is_kept(self) -> None:
        self.configure("it1")
        lf.SECRETS_FILE.write_text('{"items": {"it1": {"access_token": "tok-it1"', encoding="utf-8")
        lf.configure_plaid(client_id="c2", validate=False)
        kept = [p.read_text(encoding="utf-8") for p in lf.SECRETS_DIR.glob("*.unreadable-*")]
        self.assertEqual(len(kept), 1)
        self.assertIn("tok-it1", kept[0])
        self.assertNotIn("_load_failed", lf.SECRETS_FILE.read_text(encoding="utf-8"))

    def test_link_page_needs_a_session_and_cannot_be_broken_out_of(self) -> None:
        bridge = lpl.PlaidLinkBridge(self.dir / "data", port=0)
        self.addCleanup(bridge.httpd.server_close)
        self.addCleanup(bridge.httpd.shutdown)
        self.assertEqual(bridge.httpd.server_address[0], "127.0.0.1")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with self.assertRaises(urllib.error.HTTPError) as err:
            opener.open(f"http://127.0.0.1:{bridge.port}/api/status", timeout=5)
        self.assertEqual(err.exception.code, 403)
        err.exception.close()
        tok = bridge.create_session(update_item_id="</script><script>alert(1)</script>")
        with opener.open(bridge.url_for(tok), timeout=5) as resp:
            page = resp.read().decode("utf-8")
        self.assertNotIn("<script>alert(1)", page)


class Deadlines(Base):
    def call(self, tool: str, **args):
        return json.loads(pm.handle_tool(tool, args, self.conn)["content"][0]["text"])

    def test_day_45_is_still_on_time(self) -> None:
        self.call("ccpa_upsert_case", broker="A", status="acknowledged", sent_date=ago(45))
        self.call("ccpa_upsert_case", broker="B", status="acknowledged", sent_date=ago(46))
        q = self.call("ccpa_action_queue")["past_45_day_statutory_window"]
        self.assertEqual([c["broker"] for c in q], ["B"])
        self.assertEqual(pm.build_summary(self.conn, TODAY.isoformat())["pillar_1_internet_erasure"]["overdue_45d"], 1)

    def test_gdpr_is_one_month_and_fcra_thirty_days(self) -> None:
        g = self.call("ccpa_upsert_case", broker="G", status="sent", sent_date="2026-01-31", jurisdiction="GDPR")
        f = self.call("ccpa_upsert_case", broker="F", status="sent", sent_date="2026-01-31", jurisdiction="FCRA")
        self.assertEqual((g["deadline_45d"], g["ack_deadline_10bd"], f["deadline_45d"]), ("2026-02-28", "", "2026-03-02"))
        pm.ensure_privacy_schema(self.conn)
        self.assertEqual(self.conn.execute("SELECT ack_deadline_10bd FROM ccpa_cases WHERE broker = 'G'").fetchone()[0], "")

    def test_drop_has_ninety_days(self) -> None:
        self.call("ccpa_upsert_case", broker="D60", status="drop_submitted", sent_date=ago(60))
        self.call("ccpa_upsert_case", broker="D91", status="drop_submitted", sent_date=ago(91))
        self.conn.execute("UPDATE ccpa_cases SET deadline_90d = ''")  # rows written by older versions
        pm.ensure_privacy_schema(self.conn)
        q = self.call("ccpa_action_queue")
        self.assertEqual(q["past_45_day_statutory_window"], [])
        self.assertEqual([c["broker"] for c in q["past_90_day_extended_window"]], ["D91"])

    def test_resending_after_a_bounce_restarts_the_clock(self) -> None:
        self.call("ccpa_upsert_case", broker="A", status="bounced", sent_date=ago(60))
        self.assertEqual(self.call("ccpa_action_queue")["past_45_day_statutory_window"], [])
        got = self.call("ccpa_upsert_case", broker="A", status="sent")
        self.assertEqual((got["sent_date"], got["deadline_45d"]), (TODAY.isoformat(), ago(-45)))

    def test_unreadable_date_is_refused(self) -> None:
        for tool, args in (("ccpa_upsert_case", {"broker": "A", "status": "sent", "sent_date": "11/02/2026"}),
                           ("debt_case_upsert", {"collector_name": "C", "latest_contact_date": "last May"})):
            with self.assertRaises(ValueError):
                pm.handle_tool(tool, args, self.conn)

    def test_new_contact_does_not_postpone_the_first_fdcpa_cutoff(self) -> None:
        got = self.call("debt_case_upsert", collector_name="C", first_contact_date=ago(300), latest_contact_date=ago(5))
        self.assertEqual(got["fdcpa_sol_1yr_cutoff"], ago(-65))
        self.assertEqual(got["validation_dispute_deadline_30d"], ago(270))
        old = self.call("debt_case_upsert", collector_name="O", first_contact_date=ago(500), latest_contact_date=ago(5))
        self.assertEqual(old["fdcpa_sol_1yr_cutoff"], ago(-360))
        self.assertLess(old["fdcpa_first_contact_cutoff"], TODAY.isoformat())

    def test_weekly_sweep_respects_the_users_verdict(self) -> None:
        base = {"query_target": "me", "finding_key": "k"}
        for tool, verdict, expect in (("maigret", "false_positive", "false_positive"), ("xposedornot", "resolved", "resolved"),
                                      ("serper_dork", "removed", "reappeared")):
            self.call("osint_record_finding", source_tool=tool, **base)
            self.call("osint_record_finding", source_tool=tool, status=verdict, **base)
            self.assertEqual(self.call("osint_record_finding", source_tool=tool, **base)["status"], expect)

    def test_passkey_edit_keeps_the_rotation_date(self) -> None:
        self.call("account_upsert", service_name="S", rotation_status="rotated")
        self.conn.execute("UPDATE account_inventory SET rotated_at = '2026-01-01'")
        got = self.call("account_update_security", service_name="S", has_passkey=True)
        self.assertEqual(got["updated"][0]["rotated_at"], "2026-01-01")

    def test_fixed_whois_leak_stops_alerting(self) -> None:
        with mock.patch.object(pr, "_lookup_rdap", return_value=(True, ["Registrant Name: X"], "rdap")):
            pr.check_whois_domains(self.conn, ["example.us"])
        with mock.patch.object(pr, "_lookup_rdap", return_value=(True, [], "rdap")):
            pr.check_whois_domains(self.conn, ["example.us"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM osint_snapshots WHERE status IN ('new','active')").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT status FROM data_sharing_edges").fetchone()[0], "mitigated")


class Importers(Base):
    def audit(self, items: list, vault: str = "Bot") -> dict:
        proc = mock.Mock(returncode=0, stdout=json.dumps(items), stderr="")
        with mock.patch.object(pi._op_helper, "run_op", return_value=("op", proc, None)):
            return pi.import_1password(self.conn, vault=vault, mode="fast")

    @staticmethod
    def item(iid: str, title: str, vault: str = "Bot") -> dict:
        return {"id": iid, "title": title, "category": "LOGIN", "vault": {"name": vault}, "urls": [{"href": f"https://{title.lower()}.com", "primary": True}]}

    def test_domains_that_start_with_a_common_label(self) -> None:
        self.assertEqual([pi.norm_domain(d) for d in ("https://login.gov/", "mail.com", "https://accounts.google.com/x", "www.irs.gov")],
                         ["login.gov", "mail.com", "google.com", "irs.gov"])

    def test_empty_vault_listing_changes_nothing(self) -> None:
        self.audit([self.item("1", "Alpha")])
        self.assertEqual(self.audit([])["status"], "error")
        self.assertEqual(self.conn.execute("SELECT in_1password FROM account_inventory").fetchone()[0], 1)

    def test_scanning_one_vault_leaves_the_others_alone(self) -> None:
        self.audit([self.item("1", "Alpha"), self.item("2", "Beta", "Private")], vault="")
        self.audit([self.item("1", "Alpha")], vault="Bot")
        self.assertEqual(self.conn.execute("SELECT in_1password FROM account_inventory WHERE service_name = 'Beta'").fetchone()[0], 1)

    def test_unchanged_login_keeps_its_timestamp(self) -> None:
        self.audit([self.item("1", "Alpha")])
        self.audit([self.item("1", "Alpha")])
        self.conn.execute("UPDATE account_inventory SET updated_at = '2020-01-01 00:00:00'")
        self.audit([self.item("1", "Alpha")])
        self.assertEqual(self.conn.execute("SELECT updated_at FROM account_inventory").fetchone()[0], "2020-01-01 00:00:00")

    def test_mail_token_is_not_sent_to_another_host(self) -> None:
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                seen.append((self.path, self.headers.get("Authorization")))
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{self.server.server_address[1]}/stolen")
                self.end_headers()

        srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/", headers={"Authorization": "Bearer x"})
        with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1,localhost"}):
            with self.assertRaises(urllib.error.URLError):
                pi._TOKEN_OPENER.open(req, timeout=5)
        self.assertEqual([p for p, _ in seen], ["/"])


if __name__ == "__main__":
    unittest.main()
