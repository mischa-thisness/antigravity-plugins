#!/usr/bin/env python3
"""
Life OS v3.5 Precision Plaid Finance Unit Test Suite (12 deterministic tests).

Covers:
- Linked-account-scoped credit-card paydown transfer filter (excludes linked card autopays while keeping external loans)
- Paired opposite-sign transfer leg detection (±5d, ±$0.05) across linked accounts
- Sync-anchored 1.5x cycle recurring staleness decay (halts ended semi-monthly payroll without expiring offline items)
- Multi-seat normalized subscription clusterer (detects 3 concurrent Google*One AI Ultra seats without retail false positives)
- 90-day prior-purchase merchant-matched depository refund netting vs unmatched other_inflows_30d
- Small-denominator (< $500) savings_rate_30d guard vs normal earned-income savings rate
- Brokerage cash sweep inclusion in liquid_cash and cash_runway_months
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

os.environ["CORTEX_NO_SYNC"] = "1"

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import life_finance as lf
import life_mcp as lm


class LifeFinancePrecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["CORTEX_NO_SYNC"] = "1"
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.conn = lm.init_db(self.data_dir)
        lf.ensure_finance_schema(self.conn)
        self.today = date.today()
        self.today_iso = self.today.isoformat()

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def _seed_item_and_account(
        self,
        *,
        item_id: str,
        inst_name: str,
        account_id: str,
        acct_name: str,
        acct_type: str,
        balance: float,
        last_sync_at: str = "",
    ) -> None:
        sync_ts = last_sync_at or f"{self.today_iso}T12:00:00Z"
        self.conn.execute(
            """
            INSERT OR REPLACE INTO fin_items(item_id, env, institution_id, institution_name, status, last_sync_at, updated_at)
            VALUES(?, 'production', 'ins_test', ?, 'active', ?, ?)
            """,
            (item_id, inst_name, sync_ts, sync_ts),
        )
        self.conn.execute(
            """
            INSERT OR REPLACE INTO fin_accounts(account_id, item_id, institution_name, name, type, subtype, current_balance, is_manual, is_hidden, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, 0, 0, ?)
            """,
            (account_id, item_id, inst_name, acct_name, acct_type, acct_type, balance, sync_ts),
        )
        self.conn.commit()

    def _insert_tx(
        self,
        tx_id: str,
        account_id: str,
        tx_date: str,
        amount: float,
        name: str,
        merchant: str = "",
        cat_primary: str = "UNCATEGORIZED",
        cat_detailed: str = "",
        is_transfer: int = 0,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO fin_transactions(
                transaction_id, account_id, item_id, date, name, merchant_name,
                amount, category_primary, category_detailed, pending, is_transfer, updated_at
            )
            VALUES(?, ?, 'item-1', ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                tx_id, account_id, tx_date, name, merchant, amount,
                cat_primary, cat_detailed, is_transfer, f"{self.today_iso}T12:00:00Z",
            ),
        )
        self.conn.commit()

    def test_01_linked_credit_card_paydown_excluded_from_spend_and_recurring(self) -> None:
        self._seed_item_and_account(item_id="it-chk", inst_name="Chime", account_id="acct-chk", acct_name="Checking", acct_type="depository", balance=2500.0)
        self._seed_item_and_account(item_id="it-rh", inst_name="Robinhood", account_id="acct-rh-cc", acct_name="Robinhood Gold Card", acct_type="credit", balance=400.0)

        d5 = (self.today - timedelta(days=5)).isoformat()
        self._insert_tx(
            "tx-rh-pay", "acct-chk", d5, -500.00,
            "Robinhood Credit Card Autopay", "Robinhood Credit",
            cat_primary="LOAN_PAYMENTS", cat_detailed="LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", is_transfer=0,
        )
        self.conn.execute(
            """
            INSERT INTO fin_recurring(stream_id, item_id, account_id, direction, merchant_name, description, category, frequency, average_amount, last_amount, last_date, next_expected_date, is_active)
            VALUES('rec-rh-cc', 'it-chk', 'acct-chk', 'outflow', 'Robinhood Credit', 'Robinhood Credit Autopay', 'LOAN_PAYMENTS', 'WEEKLY', 500.00, 500.00, ?, ?, 1)
            """,
            (d5, (self.today + timedelta(days=2)).isoformat()),
        )
        self.conn.commit()

        dash = lf.build_finance_dashboard(self.conn)
        tx_flag = self.conn.execute("SELECT is_transfer FROM fin_transactions WHERE transaction_id='tx-rh-pay'").fetchone()[0]
        self.assertEqual(tx_flag, 1)
        self.assertEqual(dash["kpis"]["spend_30d"], 0.0)
        self.assertGreaterEqual(dash["kpis"]["transfer_recurring_filtered"], 1)
        self.assertEqual(len(dash["recurring"]), 0)

    def test_02_external_unlinked_loan_payment_preserved_as_real_outflow(self) -> None:
        self._seed_item_and_account(item_id="it-chk", inst_name="Chime", account_id="acct-chk", acct_name="Checking", acct_type="depository", balance=3000.0)
        self._seed_item_and_account(item_id="it-rh", inst_name="Robinhood", account_id="acct-rh-cc", acct_name="Robinhood Gold Card", acct_type="credit", balance=100.0)

        d4 = (self.today - timedelta(days=4)).isoformat()
        self._insert_tx(
            "tx-auto-loan", "acct-chk", d4, -300.00,
            "Example Motors Auto Loan", "Example Motors",
            cat_primary="LOAN_PAYMENTS", cat_detailed="LOAN_PAYMENTS_CAR_PAYMENT", is_transfer=0,
        )
        self.conn.execute(
            """
            INSERT INTO fin_recurring(stream_id, item_id, account_id, direction, merchant_name, description, category, frequency, average_amount, last_amount, last_date, next_expected_date, is_active)
            VALUES('rec-auto', 'it-chk', 'acct-chk', 'outflow', 'Example Motors', 'Auto Loan', 'LOAN_PAYMENTS', 'MONTHLY', 300.00, 300.00, ?, ?, 1)
            """,
            (d4, (self.today + timedelta(days=26)).isoformat()),
        )
        self.conn.commit()

        dash = lf.build_finance_dashboard(self.conn)
        tx_flag = self.conn.execute("SELECT is_transfer FROM fin_transactions WHERE transaction_id='tx-auto-loan'").fetchone()[0]
        self.assertEqual(tx_flag, 0)
        self.assertEqual(dash["kpis"]["spend_30d"], 300.00)
        self.assertEqual(len(dash["recurring"]), 1)

    def test_03_paired_opposite_sign_transfer_legs_detected_across_linked_accounts(self) -> None:
        self._seed_item_and_account(item_id="it-a", inst_name="BankA", account_id="acct-a", acct_name="Checking A", acct_type="depository", balance=1000.0)
        self._seed_item_and_account(item_id="it-b", inst_name="BankB", account_id="acct-b", acct_name="Card B", acct_type="loan", balance=500.0)

        d6 = (self.today - timedelta(days=6)).isoformat()
        d4 = (self.today - timedelta(days=4)).isoformat()
        self._insert_tx("leg-out", "acct-a", d6, -250.00, "Online Autopay Payment", "", cat_primary="LOAN_PAYMENTS")
        self._insert_tx("leg-in", "acct-b", d4, 250.00, "Online Autopay Credit", "", cat_primary="LOAN_PAYMENTS")

        lf.repair_transfer_flags(self.conn)
        out_flag = self.conn.execute("SELECT is_transfer FROM fin_transactions WHERE transaction_id='leg-out'").fetchone()[0]
        in_flag = self.conn.execute("SELECT is_transfer FROM fin_transactions WHERE transaction_id='leg-in'").fetchone()[0]
        self.assertEqual(out_flag, 1)
        self.assertEqual(in_flag, 1)

    def test_04_sync_anchored_recurring_staleness_halts_ended_semi_monthly_payroll(self) -> None:
        self._seed_item_and_account(item_id="it-pay", inst_name="Chime", account_id="acct-pay", acct_name="Checking", acct_type="depository", balance=1500.0)
        stale_last = (self.today - timedelta(days=32)).isoformat()
        self.conn.execute(
            """
            INSERT INTO fin_recurring(stream_id, item_id, account_id, direction, merchant_name, description, category, frequency, average_amount, last_amount, last_date, next_expected_date, is_active)
            VALUES('rec-ended-payroll', 'it-pay', 'acct-pay', 'inflow', 'Employer Payroll', 'Direct Dep Payroll', 'INCOME', 'SEMI_MONTHLY', 2100.00, 2100.00, ?, '', 1)
            """,
            (stale_last,),
        )
        self.conn.commit()

        dash = lf.build_finance_dashboard(self.conn)
        self.assertGreaterEqual(dash["kpis"]["stale_recurring_halted"], 1)
        self.assertEqual(dash["kpis"]["recurring_monthly_inflow"], 0.0)
        self.assertEqual(len(dash["recurring"]), 0)

    def test_05_unsynced_offline_item_does_not_falsely_expire_active_stream(self) -> None:
        old_sync = f"{(self.today - timedelta(days=40)).isoformat()}T08:00:00Z"
        self._seed_item_and_account(
            item_id="it-offline", inst_name="CreditUnion", account_id="acct-cu",
            acct_name="Checking", acct_type="depository", balance=1200.0, last_sync_at=old_sync,
        )
        rc = {
            "item_id": "it-offline",
            "frequency": "SEMI_MONTHLY",
            "last_date": (self.today - timedelta(days=45)).isoformat(),
            "status": "MATURE",
        }
        sync_map = {"it-offline": self.today - timedelta(days=40)}
        self.assertFalse(lf._is_recurring_stream_stale(rc, today=self.today, item_sync_dates=sync_map))

    def test_06_multi_seat_google_one_clusterer_detects_three_distinct_ai_ultra_seats(self) -> None:
        self._seed_item_and_account(item_id="it-card", inst_name="Robinhood", account_id="acct-card", acct_name="Gold Card", acct_type="credit", balance=800.0)
        # Prior billing cycle seat + 3 concurrent seats in current 24-day cycle
        self._insert_tx("g1-prev", "acct-card", (self.today - timedelta(days=35)).isoformat(), -198.00, "GOOGLE *Google One 04m", "Google*One 04m", cat_primary="SOFTWARE_AND_AI")
        self._insert_tx("g1-s1", "acct-card", (self.today - timedelta(days=12)).isoformat(), -200.00, "GOOGLE *Google One 04m", "Google*One 04m", cat_primary="SOFTWARE_AND_AI")
        self._insert_tx("g1-s2", "acct-card", (self.today - timedelta(days=6)).isoformat(), -200.00, "Google One AI Ultra", "Google One", cat_primary="SOFTWARE_AND_AI")
        self._insert_tx("g1-s3", "acct-card", (self.today - timedelta(days=2)).isoformat(), -198.00, "GOOGLE *Google One 04m", "Google*One 04m", cat_primary="SOFTWARE_AND_AI")

        dash = lf.build_finance_dashboard(self.conn)
        g_seats = [r for r in dash["recurring"] if "google one" in (r.get("merchant_name") or "").lower()]
        self.assertEqual(len(g_seats), 3)
        self.assertEqual([r["seat_index"] for r in g_seats], [1, 2, 3])

    def test_07_non_subscription_retail_purchases_never_clustered_into_recurring_seats(self) -> None:
        self._seed_item_and_account(item_id="it-chk", inst_name="Chime", account_id="acct-chk", acct_name="Checking", acct_type="depository", balance=900.0)
        for idx, days_ago in enumerate((40, 20, 10, 3)):
            self._insert_tx(
                f"groc-{idx}", "acct-chk", (self.today - timedelta(days=days_ago)).isoformat(),
                -42.50, "Trader Joe's #142", "Trader Joe's", cat_primary="GROCERIES",
            )
        detected = lf.detect_local_recurring_streams(self.conn, today=self.today)
        self.assertEqual(detected, [])

    def test_08_merchant_matched_90d_depository_refund_nets_against_category_spend(self) -> None:
        self._seed_item_and_account(item_id="it-chk", inst_name="Chime", account_id="acct-chk", acct_name="Checking", acct_type="depository", balance=900.0)
        self._insert_tx("amz-buy", "acct-chk", (self.today - timedelta(days=18)).isoformat(), -65.00, "AMAZON.COM*2K9", "Amazon", cat_primary="SHOPPING")
        self._insert_tx("amz-rts", "acct-chk", (self.today - timedelta(days=3)).isoformat(), 45.00, "AMAZON MKTPLACE PMTS", "Amazon", cat_primary="UNCATEGORIZED")

        dash = lf.build_finance_dashboard(self.conn)
        self.assertEqual(dash["kpis"]["income_30d"], 0.0)
        self.assertEqual(dash["kpis"]["refunds_netted_30d"], 45.00)
        self.assertEqual(dash["kpis"]["spend_30d"], 20.0)

    def test_09_unmatched_depository_credit_routes_to_other_inflows_not_earned_income_or_refund(self) -> None:
        self._seed_item_and_account(item_id="it-chk", inst_name="Chime", account_id="acct-chk", acct_name="Checking", acct_type="depository", balance=900.0)
        self._insert_tx("p2p-in", "acct-chk", (self.today - timedelta(days=3)).isoformat(), 120.00, "Peer Split Reimbursement", "Friend Split", cat_primary="UNCATEGORIZED")

        dash = lf.build_finance_dashboard(self.conn)
        self.assertEqual(dash["kpis"]["earned_income_30d"], 0.0)
        self.assertEqual(dash["kpis"]["refunds_netted_30d"], 0.0)
        self.assertEqual(dash["kpis"]["other_inflows_30d"], 120.00)

    def test_10_small_denominator_savings_rate_guard_under_500_earned_income(self) -> None:
        self._seed_item_and_account(item_id="it-chk", inst_name="Chime", account_id="acct-chk", acct_name="Checking", acct_type="depository", balance=2000.0)
        self._insert_tx("tiny-int", "acct-chk", (self.today - timedelta(days=5)).isoformat(), 12.40, "Monthly Interest Earned", "Chime", cat_primary="INCOME")
        self._insert_tx("spend-1", "acct-chk", (self.today - timedelta(days=4)).isoformat(), -1400.00, "Rent Payment", "Property Mgmt", cat_primary="RENT_AND_UTILITIES")

        dash = lf.build_finance_dashboard(self.conn)
        self.assertIsNone(dash["kpis"]["savings_rate_30d"])
        self.assertIn("< $500", dash["kpis"]["savings_rate_note"])
        self.assertEqual(dash["kpis"]["net_operating_cashflow_30d"], -1387.60)

    def test_11_savings_rate_computed_normally_when_earned_income_at_least_500(self) -> None:
        self._seed_item_and_account(item_id="it-chk", inst_name="Chime", account_id="acct-chk", acct_name="Checking", acct_type="depository", balance=5000.0)
        self._insert_tx("pay-1", "acct-chk", (self.today - timedelta(days=8)).isoformat(), 4000.00, "Employer Direct Dep Payroll", "Employer", cat_primary="INCOME")
        self._insert_tx("sp-1", "acct-chk", (self.today - timedelta(days=4)).isoformat(), -2500.00, "Monthly Expenses", "Vendor", cat_primary="SHOPPING")

        dash = lf.build_finance_dashboard(self.conn)
        self.assertEqual(dash["kpis"]["savings_rate_30d"], 37.5)

    def test_12_liquid_cash_and_runway_include_brokerage_cash_sweep(self) -> None:
        self._seed_item_and_account(item_id="it-chk", inst_name="Chime", account_id="acct-chk", acct_name="Checking", acct_type="depository", balance=1000.0)
        self._seed_item_and_account(item_id="it-brok", inst_name="Robinhood", account_id="acct-brok", acct_name="Individual Brokerage", acct_type="investment", balance=3000.0)
        self.conn.execute(
            "INSERT INTO fin_securities(security_id, ticker, name, sec_type, close_price, iso_currency, updated_at) VALUES('sec-usd', 'USD', 'US Dollar Sweep', 'cash', 1.0, 'USD', ?)",
            (f"{self.today_iso}T12:00:00Z",),
        )
        self.conn.execute(
            "INSERT INTO fin_holdings(account_id, security_id, item_id, quantity, institution_price, institution_value, cost_basis, iso_currency, updated_at) VALUES('acct-brok', 'sec-usd', 'it-brok', 3000.0, 1.0, 3000.0, 3000.0, 'USD', ?)",
            (f"{self.today_iso}T12:00:00Z",),
        )
        self._insert_tx("burn-1k", "acct-chk", (self.today - timedelta(days=5)).isoformat(), -1000.00, "Monthly Burn", "Vendor", cat_primary="RENT_AND_UTILITIES")

        dash = lf.build_finance_dashboard(self.conn)
        self.assertEqual(dash["kpis"]["total_cash"], 1000.0)
        self.assertEqual(dash["kpis"]["brokerage_cash"], 3000.0)
        self.assertEqual(dash["kpis"]["liquid_cash"], 4000.0)
        self.assertEqual(dash["kpis"]["cash_runway_months"], 4.0)
        self.assertEqual(dash["kpis"]["depository_runway_months"], 1.0)


if __name__ == "__main__":
    unittest.main()
