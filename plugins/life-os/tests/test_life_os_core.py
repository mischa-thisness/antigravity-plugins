#!/usr/bin/env python3
"""
Life OS v3.5 Core Architecture Unit Test Suite (24 deterministic tests).

Covers:
- Schema v1 -> v2 idempotent migration (non-truncating SQLite storage, tri-temporal dates, Vault twin & CCPA deduplication)
- Version-tolerant CRDT round-trips (v2 -> v1 -> v2 preserving v2 columns, v3 -> v2 -> v3 preserving unknown columns via _extra_cols_json)
- Element-level LWW-Element-Set substep merging across concurrent peer toggles
- Normalized UTC timestamp comparison (_ts_gt across SQLite ' ' vs ISO 'T...Z') & unified privacy tombstones
- Grok / Claude bridge tool contracts & idempotent event/run replay
- 4-lane deterministic classifier (Login.gov/OTP & telephone hearing gates, owner='mischa' -> auto, waiting -> waiting_external)
- Tri-temporal hard vs soft overdue calculation, Today 3 focus shelf, NL quick-add, & Google Keep checklist import
- Two-Tier Receipt Reconciler (Tier A P2/P3 auto-close + undo vs Tier B P0/P1 staged confirmation + Vault cascade)
- Signal hygiene (7d SLA decay, GitHub CI & routine statement demotion, messages-mesh human scoring, CNL-* timer collapse)
- 0-token background auto-clean tick, CORTEX_SKIP_TRANSCRIPT_INDEX=1, .agent_chrome_9223.lock mutex, & zero prohibited directives
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ["CORTEX_NO_SYNC"] = "1"

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import life_agent_runner as lar
import life_cleaner as lc
import life_ingest as li
import life_mcp as lm
import life_sync as ls
import privacy_mcp as pm


class LifeOsCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["CORTEX_NO_SYNC"] = "1"
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        os.environ["ANTIGRAVITY_MESH_DIR"] = str(self.data_dir / "mesh")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _open_v2_db(self, subdir: str = "") -> tuple[sqlite3.Connection, Path]:
        dd = (self.data_dir / subdir) if subdir else self.data_dir
        dd.mkdir(parents=True, exist_ok=True)
        conn = lm.init_db(dd)
        return conn, dd

    def test_01_schema_v1_to_v2_migration_idempotent_and_non_truncating(self) -> None:
        dd = self.data_dir / "v1_mig"
        dd.mkdir(parents=True, exist_ok=True)
        db_path = dd / "life_os.db"
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE action_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                domain TEXT NOT NULL DEFAULT 'work_projects',
                priority TEXT NOT NULL DEFAULT 'P1',
                status TEXT NOT NULL DEFAULT 'open',
                due_date TEXT DEFAULT '',
                amount_usd REAL DEFAULT NULL,
                summary TEXT NOT NULL DEFAULT '',
                next_step TEXT NOT NULL DEFAULT '',
                source_refs TEXT NOT NULL DEFAULT '[]',
                owner TEXT NOT NULL DEFAULT 'mischa',
                tags TEXT NOT NULL DEFAULT '',
                auto_detected INTEGER NOT NULL DEFAULT 0,
                snooze_until TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT '2026-12-01T00:00:00Z',
                updated_at TEXT NOT NULL DEFAULT '2026-12-01T00:00:00Z',
                completed_at TEXT DEFAULT ''
            );
            CREATE TABLE obligations_and_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                category TEXT NOT NULL DEFAULT 'legal_case',
                name TEXT NOT NULL,
                identifier TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'urgent',
                key_date TEXT DEFAULT '',
                portal_url TEXT DEFAULT '',
                drive_file_id TEXT DEFAULT '',
                contact_info TEXT DEFAULT '',
                details TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT '2026-11-20T00:00:00Z'
            );
            CREATE TABLE correspondence_index (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                external_id TEXT NOT NULL,
                thread_id TEXT DEFAULT '',
                timestamp TEXT NOT NULL DEFAULT '',
                sender_or_owner TEXT DEFAULT '',
                recipients TEXT DEFAULT '',
                title_or_subject TEXT DEFAULT '',
                snippet_or_body TEXT DEFAULT '',
                labels_or_path TEXT DEFAULT '',
                url TEXT DEFAULT '',
                mime_type TEXT DEFAULT '',
                importance_score INTEGER NOT NULL DEFAULT 50,
                category TEXT NOT NULL DEFAULT 'reference_doc',
                triage_status TEXT NOT NULL DEFAULT 'new',
                linked_action_slug TEXT DEFAULT '',
                raw_meta_json TEXT DEFAULT '{}',
                ingested_at TEXT NOT NULL DEFAULT '2026-12-01T00:00:00Z',
                updated_at TEXT NOT NULL DEFAULT '2026-12-01T00:00:00Z',
                UNIQUE(source, external_id)
            );
            CREATE TABLE action_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_slug TEXT NOT NULL,
                event_type TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT '2026-12-01 00:00:00'
            );
            PRAGMA user_version = 1;
            """
        )
        past_due = (lm.local_today() - timedelta(days=5)).isoformat()
        long_title = "Complete multi-part administrative filing with full statutory exhibits and certified tracking numbers " + ("X" * 115)
        multi_step = "1) Download packet from https://example.gov/forms 2) Sign exhibit A 3) Upload PDF receipt"
        conn.execute(
            "INSERT INTO action_items(slug, title, domain, priority, status, due_date, next_step, owner) VALUES(?, ?, 'unemployment', 'P0', 'open', ?, ?, 'mischa')",
            ("hard-claim-filing", long_title, past_due, multi_step),
        )
        conn.execute(
            "INSERT INTO action_items(slug, title, domain, priority, status, due_date, next_step, owner) VALUES('soft-proj-review', 'Review architecture notes', 'work_projects', 'P2', 'open', ?, 'Read notes', 'mischa')",
            (past_due,),
        )
        conn.execute(
            "INSERT INTO action_items(slug, title, domain, priority, status, due_date, next_step, owner) VALUES('waiting-shipment', 'Await carrier delivery', 'housing_auto', 'P2', 'waiting', ?, 'Wait for tracking', 'mischa')",
            (past_due,),
        )
        conn.execute(
            "INSERT INTO obligations_and_accounts(slug, category, name, identifier, status) VALUES('vault-county-99cv004200', 'legal_case', 'County Filing 99CV004200', '99CV004200', 'urgent')"
        )
        conn.execute(
            "INSERT INTO action_items(slug, title, domain, priority, status, completed_at) VALUES('counsel-upload-99cv004200', 'Upload packet for 99CV004200', 'legal_debt', 'P1', 'done', '2026-12-10T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO action_items(slug, title, domain, priority, status, next_step) VALUES('acme-ccpa-deletion-88776655', 'Track Acme CCPA deletion #88776655', 'privacy_security', 'P2', 'open', 'Verify https://support.example.com/requests/88776655')"
        )
        conn.execute("INSERT INTO action_events(action_slug, event_type, detail) VALUES('hard-claim-filing', 'created', 'seed')")
        conn.commit()
        conn.close()

        conn2 = lm.init_db(dd)
        try:
            ver1 = lm.migrate_db(conn2, dd)
            ver2 = lm.migrate_db(conn2, dd)
            self.assertEqual(ver1, 2)
            self.assertEqual(ver2, 2)

            hard_row = dict(conn2.execute("SELECT * FROM action_items WHERE slug = 'hard-claim-filing'").fetchone())
            self.assertEqual(len(hard_row["title"]), len(long_title))
            self.assertEqual(hard_row["owner"], "auto")
            self.assertEqual(hard_row["deadline_kind"], "hard")
            subs = json.loads(hard_row["substeps_json"])
            self.assertEqual(len(subs), 3)

            soft_row = dict(conn2.execute("SELECT * FROM action_items WHERE slug = 'soft-proj-review'").fetchone())
            self.assertEqual(soft_row["deadline_kind"], "soft")
            self.assertEqual(soft_row["planned_date"], past_due)
            self.assertEqual(soft_row["due_date"], "")

            wait_row = dict(conn2.execute("SELECT * FROM action_items WHERE slug = 'waiting-shipment'").fetchone())
            self.assertEqual(wait_row["execution_lane"], "waiting_external")

            v_row = dict(conn2.execute("SELECT * FROM obligations_and_accounts WHERE slug = 'vault-county-99cv004200'").fetchone())
            self.assertEqual(v_row["status"], "resolved")

            ccpa_row = conn2.execute("SELECT * FROM ccpa_cases WHERE lower(broker) = 'acme'").fetchone()
            self.assertIsNotNone(ccpa_row)
            self.assertEqual(ccpa_row["ticket_ref"], "#88776655")
            dup_act = conn2.execute("SELECT status FROM action_items WHERE slug = 'acme-ccpa-deletion-88776655'").fetchone()
            self.assertEqual(dup_act["status"], "dismissed")
        finally:
            conn2.close()

    def test_02_crdt_v2_to_v1_to_v2_round_trip_preserves_v2_columns(self) -> None:
        conn_a, dd_a = self._open_v2_db("peer_a")
        try:
            lm.upsert_action_item(
                conn_a,
                {
                    "slug": "id-renewal-check",
                    "title": "Confirm ID renewal packet",
                    "domain": "benefits_id",
                    "priority": "P0",
                    "due_date": "2026-12-29",
                    "deadline_kind": "hard",
                    "planned_date": "2026-12-25",
                    "execution_lane": "human_only",
                    "pinned_today": True,
                    "vault_slug": "vault-state-id",
                    "substeps": [{"id": "s1", "text": "Gather proof of residence", "done": True}],
                },
            )
            bundle_a = ls.export_bundle(conn_a, dd_a)
            act_v1 = dict(bundle_a["action_items"][0])
            for v2_col in ("execution_lane", "substeps_json", "planned_date", "deadline_kind", "pinned_today", "vault_slug"):
                act_v1.pop(v2_col, None)
            act_v1["owner"] = "mischa"
            act_v1["next_step"] = "Updated from legacy v1 peer"
            act_v1["updated_at"] = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

            v1_bundle = {"host": "legacy-v1-peer", "schema_version": 1, "action_items": [act_v1]}
            res = ls.merge_bundle(conn_a, v1_bundle, dd_a)
            self.assertEqual(res["actions_merged"], 1)

            merged = dict(conn_a.execute("SELECT * FROM action_items WHERE slug = 'id-renewal-check'").fetchone())
            self.assertEqual(merged["next_step"], "Updated from legacy v1 peer")
            self.assertEqual(merged["deadline_kind"], "hard")
            self.assertEqual(merged["planned_date"], "2026-12-25")
            self.assertEqual(merged["execution_lane"], "human_only")
            self.assertEqual(int(merged["pinned_today"]), 1)
            self.assertEqual(merged["vault_slug"], "vault-state-id")
            self.assertNotEqual(merged["owner"], "mischa")
            self.assertEqual(len(json.loads(merged["substeps_json"])), 1)
        finally:
            conn_a.close()

    def test_03_crdt_future_v3_unknown_columns_preserved_via_extra_cols_json(self) -> None:
        conn, dd = self._open_v2_db("peer_v2")
        try:
            v3_bundle = {
                "host": "future-v3-peer",
                "schema_version": 3,
                "action_items": [
                    {
                        "slug": "v3-task",
                        "title": "Future task",
                        "domain": "work_projects",
                        "priority": "P2",
                        "status": "open",
                        "created_at": "2026-12-23T01:00:00Z",
                        "updated_at": "2026-12-23T01:00:00Z",
                        "future_v3_tag": "preserve-me",
                        "future_v3_confidence": 97,
                    }
                ],
                "obligations_and_accounts": [
                    {
                        "slug": "vault-v3",
                        "category": "account",
                        "name": "Future Vault Card",
                        "status": "active",
                        "updated_at": "2026-12-23T01:00:00Z",
                        "future_vault_tier": "gold",
                    }
                ],
            }
            ls.merge_bundle(conn, v3_bundle, dd)
            exported = ls.export_bundle(conn, dd)
            act_out = next(a for a in exported["action_items"] if a["slug"] == "v3-task")
            vlt_out = next(v for v in exported["obligations_and_accounts"] if v["slug"] == "vault-v3")
            self.assertEqual(act_out.get("future_v3_tag"), "preserve-me")
            self.assertEqual(act_out.get("future_v3_confidence"), 97)
            self.assertEqual(vlt_out.get("future_vault_tier"), "gold")
        finally:
            conn.close()

    def test_04_crdt_concurrent_substeps_lww_element_merge(self) -> None:
        conn_a, dd_a = self._open_v2_db("sub_a")
        conn_b, dd_b = self._open_v2_db("sub_b")
        try:
            lm.upsert_action_item(
                conn_a,
                {
                    "slug": "packet-checklist",
                    "title": "Prepare multi-doc packet",
                    "substeps": [
                        {"id": "sub-1", "text": "Sign cover sheet", "done": False, "updated_at": "2026-12-23T01:00:00Z"},
                        {"id": "sub-2", "text": "Attach receipt PDF", "done": False, "updated_at": "2026-12-23T01:00:00Z"},
                    ],
                },
            )
            ls.merge_bundle(conn_b, ls.export_bundle(conn_a, dd_a), dd_b)

            # Peer A checks sub-1; Peer B checks sub-2 independently
            lm.upsert_action_item(conn_a, {"slug": "packet-checklist", "toggle_substep_id": "sub-1"})
            lm.upsert_action_item(conn_b, {"slug": "packet-checklist", "toggle_substep_id": "sub-2"})

            ls.merge_bundle(conn_b, ls.export_bundle(conn_a, dd_a), dd_b)
            ls.merge_bundle(conn_a, ls.export_bundle(conn_b, dd_b), dd_a)

            subs_a = {s["id"]: s["done"] for s in lm.normalize_substeps(conn_a.execute("SELECT substeps_json FROM action_items WHERE slug='packet-checklist'").fetchone()[0])}
            subs_b = {s["id"]: s["done"] for s in lm.normalize_substeps(conn_b.execute("SELECT substeps_json FROM action_items WHERE slug='packet-checklist'").fetchone()[0])}
            self.assertEqual(subs_a, {"sub-1": True, "sub-2": True})
            self.assertEqual(subs_b, {"sub-1": True, "sub-2": True})
        finally:
            conn_a.close()
            conn_b.close()

    def test_05_ts_gt_mixed_sqlite_space_and_iso_z_timestamps(self) -> None:
        self.assertTrue(ls._ts_gt("2026-12-23T02:00:00Z", "2026-12-23 01:59:59"))
        self.assertFalse(ls._ts_gt("2026-12-23 01:00:00", "2026-12-23T01:30:00Z"))
        self.assertFalse(ls._ts_gt("2026-12-23 02:00:00", "2026-12-23T02:00:00Z"))

    def test_06_tombstone_prevents_resurrection_for_actions_vault_and_unified_privacy(self) -> None:
        conn_a, dd_a = self._open_v2_db("tomb_a")
        conn_b, dd_b = self._open_v2_db("tomb_b")
        try:
            lm.upsert_action_item(conn_a, {"slug": "temp-task", "title": "Temporary task"})
            lm.upsert_obligation(conn_a, {"slug": "temp-vault", "name": "Temporary Vault"})
            pm.ensure_privacy_schema(conn_a, dd_a)
            pm.handle_tool("ccpa_upsert_case", {"broker": "TempBroker", "status": "sent"}, conn_a)

            stale_bundle_from_b = ls.export_bundle(conn_a, dd_a)
            ls.merge_bundle(conn_b, stale_bundle_from_b, dd_b)

            # Delete all 3 on Peer A via canonical deletion tools
            lm.handle_tool("life_action_delete", {"slug": "temp-task"}, conn_a, dd_a)
            lm.handle_tool("life_obligation_delete", {"slug": "temp-vault"}, conn_a, dd_a)
            pm.delete_privacy_row(conn_a, "ccpa_cases", ("TempBroker",))

            # Sync A -> B (propagates tombstones) and then merge B's stale pre-delete bundle back into A
            ls.merge_bundle(conn_b, ls.export_bundle(conn_a, dd_a), dd_b)
            ls.merge_bundle(conn_a, stale_bundle_from_b, dd_a)

            for c in (conn_a, conn_b):
                self.assertIsNone(c.execute("SELECT 1 FROM action_items WHERE slug='temp-task'").fetchone())
                self.assertIsNone(c.execute("SELECT 1 FROM obligations_and_accounts WHERE slug='temp-vault'").fetchone())
                self.assertIsNone(c.execute("SELECT 1 FROM ccpa_cases WHERE broker='TempBroker'").fetchone())
        finally:
            conn_a.close()
            conn_b.close()

    def test_07_grok_and_claude_bridge_tool_contracts_and_idempotency(self) -> None:
        conn, dd = self._open_v2_db("bridge")
        try:
            tool_names = {t["name"] for t in lm.TOOLS}
            self.assertGreaterEqual(len(lm.TOOLS), 50)
            for req_tool in (
                "open_life_hub", "life_briefing", "life_action_upsert", "life_action_complete",
                "life_action_list", "life_obligation_upsert", "life_search",
                "life_finance_summary", "privacy_dashboard_summary",
            ):
                self.assertIn(req_tool, tool_names)
            for t in lm.TOOLS:
                self.assertEqual(t["inputSchema"]["type"], "object")

            r1 = lm.upsert_action_item(conn, {"title": "Bridge task", "idempotency_key": "grok-idem-1", "actor": "grok-bot"})
            r2 = lm.upsert_action_item(conn, {"title": "Bridge task mutated", "idempotency_key": "grok-idem-1", "actor": "grok-bot"})
            self.assertFalse(r1["idempotent_replay"])
            self.assertTrue(r2["idempotent_replay"])
            self.assertEqual(r1["event_id"], r2["event_id"])
            self.assertEqual(r2["title"], "Bridge task")

            run1 = lm.log_agent_run(conn, {"action_slug": r1["slug"], "note": "Completed call", "idempotency_key": "grok-run-1"})
            run2 = lm.log_agent_run(conn, {"action_slug": r1["slug"], "note": "Duplicate call", "idempotency_key": "grok-run-1"})
            self.assertFalse(run1["idempotent_replay"])
            self.assertTrue(run2["idempotent_replay"])
            self.assertEqual(run1["run_id"], run2["run_id"])
        finally:
            conn.close()

    def test_08_four_lane_classifier_otp_login_gov_never_overridden_by_summary_monitor_prose(self) -> None:
        cls = lar.classify_action_automation(
            {
                "slug": "portal-id-verify",
                "title": "Complete Login.gov identity check",
                "next_step": "Sign in to Login.gov and enter SMS OTP code",
                "summary": "Monitor weekly claim status and check portal receipts automatically",
                "domain": "unemployment",
                "owner": "auto",
                "status": "open",
            }
        )
        self.assertEqual(cls["lane"], "human_only")
        self.assertEqual(cls["bucket"], "human_only")
        self.assertTrue(cls["human_required"])
        self.assertEqual(cls["verb"], "Sign In")

    def test_09_four_lane_classifier_appeal_tribunal_telephone_hearing_is_human_only(self) -> None:
        cls = lar.classify_action_automation(
            {
                "slug": "tribunal-hearing",
                "title": "Appeal Tribunal Telephone Hearing",
                "next_step": "Confirm availability and attend scheduled telephone hearing",
                "domain": "unemployment",
                "owner": "auto",
                "status": "open",
            }
        )
        self.assertEqual(cls["lane"], "human_only")
        self.assertEqual(cls["verb"], "Attend")
        self.assertEqual(cls["primary_playbook"], "call_prep")

    def test_10_four_lane_classifier_owner_mischa_is_auto_not_blanket_human_only(self) -> None:
        cls = lar.classify_action_automation(
            {
                "slug": "foia-status-check",
                "title": "Check public records portal for responsive PDF",
                "next_step": "Verify whether agency uploaded responsive records to portal",
                "domain": "foia_records",
                "owner": "mischa",
                "status": "open",
            }
        )
        self.assertEqual(cls["lane"], "agent_prep")
        self.assertFalse(cls["human_required"])

    def test_11_four_lane_classifier_waiting_status_routes_to_waiting_external(self) -> None:
        cls = lar.classify_action_automation(
            {
                "slug": "await-certified-delivery",
                "title": "Await USPS certified mail delivery",
                "next_step": "Track delivery confirmation",
                "status": "waiting",
                "owner": "auto",
            }
        )
        self.assertEqual(cls["lane"], "waiting_external")
        self.assertEqual(cls["verb"], "Await")
        self.assertEqual(cls["primary_playbook"], "verify_receipt")

    def test_12_tri_temporal_dates_hard_vs_soft_overdue_and_auto_unsnooze_waiting(self) -> None:
        conn, dd = self._open_v2_db("tritemp")
        try:
            yesterday = (lm.local_today() - timedelta(days=2)).isoformat()
            lm.upsert_action_item(
                conn,
                {"slug": "hard-overdue", "title": "Statutory deadline", "priority": "P0", "due_date": yesterday, "deadline_kind": "hard"},
            )
            lm.upsert_action_item(
                conn,
                {"slug": "soft-target", "title": "Soft check-in", "priority": "P2", "due_date": yesterday, "deadline_kind": "soft"},
            )
            lm.upsert_action_item(
                conn,
                {"slug": "planned-only", "title": "Planned review", "priority": "P2", "planned_date": yesterday},
            )
            lm.upsert_action_item(
                conn,
                {
                    "slug": "snoozed-waiting",
                    "title": "Waiting on agency reply",
                    "status": "snoozed",
                    "snooze_until": yesterday,
                    "execution_lane": "waiting_external",
                },
            )
            snap = lm.build_dashboard_snapshot(conn, dd, tab="briefing")
            self.assertEqual(snap["kpis"]["overdue"], 1)
            unsnoozed = conn.execute("SELECT status FROM action_items WHERE slug = 'snoozed-waiting'").fetchone()
            self.assertEqual(unsnoozed["status"], "waiting")
        finally:
            conn.close()

    def test_13_today_3_focus_shelf_respects_pins_and_excludes_waiting_external(self) -> None:
        conn, dd = self._open_v2_db("focus3")
        try:
            lm.upsert_action_item(conn, {"slug": "pin-1", "title": "Pinned One", "priority": "P2", "pinned_today": True})
            lm.upsert_action_item(conn, {"slug": "pin-wait", "title": "Pinned Waiting", "status": "waiting", "pinned_today": True})
            lm.upsert_action_item(conn, {"slug": "p0-hum-1", "title": "Sign in to Login.gov", "priority": "P0", "next_step": "Enter OTP"})
            lm.upsert_action_item(conn, {"slug": "p0-hum-2", "title": "Attend telephone hearing", "priority": "P0", "next_step": "Attend appeal tribunal"})
            lm.upsert_action_item(conn, {"slug": "p2-extra", "title": "Extra P2 task", "priority": "P2"})

            snap = lm.build_dashboard_snapshot(conn, dd, tab="briefing")
            focus_slugs = [a["slug"] for a in snap["today_focus"]]
            self.assertEqual(len(focus_slugs), 3)
            self.assertEqual(focus_slugs[0], "pin-1")
            self.assertNotIn("pin-wait", focus_slugs)
        finally:
            conn.close()

    def test_14_nl_quick_add_parser_and_upsert(self) -> None:
        conn, dd = self._open_v2_db("quickadd")
        try:
            res = lm.handle_tool(
                "life_action_upsert",
                {"quick_add": "Submit county filing p0 !due:2026-12-29 ~plan:tomorrow @only-me #legal !today"},
                conn,
                dd,
            )["structuredContent"]
            self.assertEqual(res["title"], "Submit county filing")
            self.assertEqual(res["priority"], "P0")
            self.assertEqual(res["due_date"], "2026-12-29")
            self.assertEqual(res["deadline_kind"], "hard")
            self.assertEqual(res["planned_date"], (lm.local_today() + timedelta(days=1)).isoformat())
            self.assertEqual(res["execution_lane"], "human_only")
            self.assertEqual(res["domain"], "legal_debt")
            self.assertEqual(int(res["pinned_today"]), 1)
        finally:
            conn.close()

    def test_15_substep_toggle_and_google_keep_checklist_import(self) -> None:
        conn, dd = self._open_v2_db("keep_imp")
        try:
            li.upsert_correspondence(
                conn,
                source="keep",
                external_id="keep-note-42",
                title_or_subject="Trip Packing Checklist",
                snippet_or_body="[ ] Passport\n[x] Charger\n[ ] Adapter",
                raw_meta={
                    "checklist_items": [
                        {"id": "k1", "text": "Passport", "done": False},
                        {"id": "k2", "text": "Charger", "done": True},
                        {"id": "k3", "text": "Adapter", "done": False},
                    ]
                },
            )
            created = lm.upsert_action_item(conn, {"title": "Trip Packing", "import_keep_id": "keep-note-42"})
            subs = lm.normalize_substeps(created["substeps_json"])
            self.assertEqual(len(subs), 3)
            self.assertFalse(subs[0]["done"])
            self.assertTrue(subs[1]["done"])

            toggled = lm.upsert_action_item(conn, {"slug": created["slug"], "toggle_substep_id": "k1"})
            subs2 = lm.normalize_substeps(toggled["substeps_json"])
            self.assertTrue(subs2[0]["done"])
        finally:
            conn.close()

    def test_16_two_tier_reconciler_tier_a_p2_delivery_auto_closes_cascades_vault_and_undoes(self) -> None:
        conn, dd = self._open_v2_db("rec_tier_a")
        try:
            lm.upsert_obligation(conn, {"slug": "vault-switch-25g", "name": "2.5G Switch Cutover", "category": "account", "status": "pending"})
            lm.upsert_action_item(
                conn,
                {
                    "slug": "switch-25g-delivery-cutover",
                    "title": "Install 2.5G switch after delivery",
                    "domain": "system_infra",
                    "priority": "P2",
                    "status": "waiting",
                    "vault_slug": "vault-switch-25g",
                    "summary": "Tracking Order # 114-7777777-8888888",
                },
            )
            li.upsert_correspondence(
                conn,
                source="gmail",
                external_id="msg-deliv-1",
                timestamp=lm.utc_now_iso(),
                sender_or_owner="store@example.com",
                title_or_subject="Your package for Order #114-7777777-8888888 has been delivered",
                snippet_or_body="Your package has been delivered to parcel locker.",
                labels_or_path="INBOX",
            )
            rec = lm.run_two_tier_reconciler(conn, dd)
            self.assertEqual(rec["auto_closed_count"], 1)

            act = conn.execute("SELECT status FROM action_items WHERE slug='switch-25g-delivery-cutover'").fetchone()
            vlt = conn.execute("SELECT status FROM obligations_and_accounts WHERE slug='vault-switch-25g'").fetchone()
            self.assertEqual(act["status"], "done")
            self.assertEqual(vlt["status"], "active")

            snap = lm.build_dashboard_snapshot(conn, dd, tab="briefing")
            self.assertTrue(any(r["action_slug"] == "switch-25g-delivery-cutover" for r in snap["recent_auto_reconciled"]))

            # 1-click Undo reopens and prevents automatic re-closing
            lm.handle_tool(
                "life_action_complete",
                {"slug": "switch-25g-delivery-cutover", "reconcile_action": "undo_auto_reconcile"},
                conn,
                dd,
            )
            act_reopened = conn.execute("SELECT status FROM action_items WHERE slug='switch-25g-delivery-cutover'").fetchone()
            self.assertEqual(act_reopened["status"], "waiting")
            rec_again = lm.run_two_tier_reconciler(conn, dd)
            self.assertEqual(rec_again["auto_closed_count"], 0)
        finally:
            conn.close()

    def test_17_two_tier_reconciler_tier_b_p1_financial_and_p0_statutory_never_auto_close(self) -> None:
        conn, dd = self._open_v2_db("rec_tier_b")
        try:
            lm.upsert_obligation(conn, {"slug": "vault-amz-rts", "name": "Amazon Return Claim", "category": "finance", "status": "pending"})
            lm.upsert_action_item(
                conn,
                {
                    "slug": "amz-rts-refund-check",
                    "title": "Verify Amazon RTS refund credit",
                    "domain": "finance_billing",
                    "priority": "P1",
                    "amount_usd": 45.00,
                    "vault_slug": "vault-amz-rts",
                },
            )
            conn.execute(
                """
                INSERT INTO fin_transactions(transaction_id, account_id, item_id, date, name, merchant_name, amount, category_primary, pending, is_transfer)
                VALUES('tx-ref-4814', 'acct-chk', 'item-1', ?, 'AMAZON MKTPLACE PMTS', 'Amazon', 45.00, 'SHOPPING', 0, 0)
                """,
                (lm.local_today().isoformat(),),
            )
            lm.upsert_action_item(
                conn,
                {
                    "slug": "p0-benefit-packet",
                    "title": "Confirm certified benefit packet Order #112-3333333-4444444",
                    "domain": "unemployment",
                    "priority": "P0",
                },
            )
            li.upsert_correspondence(
                conn,
                source="gmail",
                external_id="msg-p0-deliv",
                timestamp=lm.utc_now_iso(),
                sender_or_owner="usps@example.com",
                title_or_subject="Package Order #112-3333333-4444444 has been delivered",
                snippet_or_body="Item delivered to agency mailroom.",
                labels_or_path="INBOX",
            )
            conn.commit()

            rec = lm.run_two_tier_reconciler(conn, dd)
            self.assertEqual(rec["auto_closed_count"], 0)
            self.assertEqual(rec["candidates_staged_count"], 2)
            for s in ("amz-rts-refund-check", "p0-benefit-packet"):
                st = conn.execute("SELECT status FROM action_items WHERE slug = ?", (s,)).fetchone()["status"]
                self.assertEqual(st, "open")

            # Dismiss P0 candidate -> candidate suppressed, task remains open
            lm.handle_tool("life_action_complete", {"slug": "p0-benefit-packet", "reconcile_action": "dismiss_reconcile"}, conn, dd)
            snap1 = lm.build_dashboard_snapshot(conn, dd, tab="briefing")
            cand_slugs = [c["action_slug"] for c in snap1["reconcile_candidates"]]
            self.assertNotIn("p0-benefit-packet", cand_slugs)
            self.assertIn("amz-rts-refund-check", cand_slugs)

            # Confirm P1 refund candidate -> closes task & updates linked Vault card
            lm.handle_tool(
                "life_action_complete",
                {"slug": "amz-rts-refund-check", "reconcile_action": "confirm_reconcile", "update_vault": True},
                conn,
                dd,
            )
            self.assertEqual(conn.execute("SELECT status FROM action_items WHERE slug='amz-rts-refund-check'").fetchone()["status"], "done")
            self.assertEqual(conn.execute("SELECT status FROM obligations_and_accounts WHERE slug='vault-amz-rts'").fetchone()["status"], "active")
        finally:
            conn.close()

    def test_18_correspondence_signal_hygiene_sla_decay_and_messages_mesh_scoring(self) -> None:
        conn, dd = self._open_v2_db("signals")
        try:
            now_iso = lm.utc_now_iso()
            old_12d = (datetime.now(timezone.utc) - timedelta(days=12)).strftime("%Y-%m-%dT%H:%M:%SZ")

            li.upsert_correspondence(conn, source="gcalendar", external_id="cal-1", timestamp=now_iso, title_or_subject="Dentist Appointment")
            li.upsert_correspondence(conn, source="gmail", external_id="gh-1", timestamp=now_iso, sender_or_owner="notifications@github.com", title_or_subject="[repo] Run passed", labels_or_path="INBOX")
            li.upsert_correspondence(conn, source="gmail", external_id="stmt-1", timestamp=now_iso, sender_or_owner="alerts@bank.example.com", title_or_subject="Your daily account balance summary", snippet_or_body="Daily balance is $500", labels_or_path="INBOX")
            li.upsert_correspondence(conn, source="gmail", external_id="arch-1", timestamp=now_iso, sender_or_owner="person@example.com", title_or_subject="Action required check", labels_or_path="CATEGORY_UPDATES")
            li.upsert_correspondence(conn, source="fastmail", external_id="old-1", timestamp=old_12d, sender_or_owner="agency@example.gov", title_or_subject="Action required notice", labels_or_path="INBOX")
            li.upsert_correspondence(conn, source="messages", external_id="sms-1", thread_id="thr-1", timestamp=now_iso, sender_or_owner="Alex", title_or_subject="SMS with Alex", snippet_or_body="Hey, are we still on for lunch today?")
            conn.commit()

            snap = lm.build_dashboard_snapshot(conn, dd, tab="inbox")
            self.assertEqual(snap["kpis"]["new_signals"], 1)
            msg_rows = [r for r in snap["inbox_feed"] if r["source"] == "messages"]
            self.assertEqual(len(msg_rows), 1)
            self.assertGreaterEqual(msg_rows[0]["importance_score"], 62)
            self.assertEqual(msg_rows[0]["category"], "personal_chat")
        finally:
            conn.close()

    def test_19_council_revisit_timers_collapsed_to_single_summary_badge(self) -> None:
        conn, dd = self._open_v2_db("council_collapse")
        try:
            cort_conn = sqlite3.connect(str(dd / "cortex.db"))
            cort_conn.execute(
                """
                CREATE TABLE standing_intents (
                    id TEXT PRIMARY KEY,
                    title TEXT,
                    directive TEXT,
                    cadence_hint TEXT,
                    status TEXT,
                    priority INTEGER,
                    last_checked_at TEXT
                )
                """
            )
            for i in range(17):
                cort_conn.execute(
                    "INSERT INTO standing_intents VALUES(?, ?, 'Revisit council verdict', '30d', 'active', 2, '2026-12-20T00:00:00Z')",
                    (f"cnl-{i}", f"CNL-20261201-{1000 + i}: Architecture Verdict Revisit"),
                )
            cort_conn.execute(
                "INSERT INTO standing_intents VALUES('p-1', 'Renew passport 6m before expiry', 'Check expiry', 'monthly', 'active', 1, '')"
            )
            cort_conn.commit()
            cort_conn.close()

            sib = lm._read_sibling_ledgers(dd, conn=conn)
            self.assertEqual(sib["cortex"]["council_timers_collapsed"], 17)
            intents = sib["cortex"]["standing_intents"]
            self.assertEqual(len(intents), 2)
            self.assertTrue(any(it.get("is_summary_badge") and it.get("collapsed_count") == 17 for it in intents))
        finally:
            conn.close()

    def test_20_zero_token_auto_clean_tick_spawns_zero_llm_runs(self) -> None:
        conn, dd = self._open_v2_db("autoclean")
        try:
            lc.save_cleaner_config(conn, {"auto_clean_enabled": True, "interval_minutes": 15, "channels": {"gmail": False, "fastmail": False, "messages": False}})
            res = lc.run_auto_clean_tick(dd, force=True)
            self.assertEqual(res.get("llm_runs_spawned", 0), 0)
            runs_cnt = conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0]
            self.assertEqual(runs_cnt, 0)
        finally:
            conn.close()

    def test_21_agent_runner_skip_transcript_env_and_playbook_normalization(self) -> None:
        env = lar.enriched_env()
        self.assertEqual(env.get("CORTEX_SKIP_TRANSCRIPT_INDEX"), "1")
        self.assertEqual(lar.normalize_playbook("autopilot"), "verify_receipt")
        self.assertEqual(lar.normalize_playbook("research_check"), "verify_receipt")
        self.assertEqual(lar.normalize_playbook("draft_comms"), "stage_draft")
        self.assertEqual(lar.normalize_playbook("browser_copilot"), "prefill_portal_9223")
        for pb in ("verify_receipt", "stage_draft", "prefill_portal_9223", "call_prep", "grok_call"):
            self.assertLessEqual(lar.PLAYBOOK_TIMEOUTS[pb], 180)

    def test_22_chrome_9223_lock_mutex_and_dead_pid_recovery(self) -> None:
        dd = self.data_dir / "lock_test"
        dd.mkdir(parents=True, exist_ok=True)
        lock_file = dd / lar.CHROME_LOCK_FILENAME

        with lar.acquire_chrome_9223_lock(dd, "run-live-1", timeout_sec=1.0) as lp:
            self.assertEqual(lp, lock_file)
            self.assertTrue(lock_file.exists())
            with self.assertRaises(TimeoutError):
                with lar.acquire_chrome_9223_lock(dd, "run-live-2", timeout_sec=0.5):
                    pass
        self.assertFalse(lock_file.exists())

        # Dead PID lock file should be recovered immediately
        lock_file.write_text(json.dumps({"pid": 99999991, "run_id": "dead-run", "acquired_at": 100.0}), encoding="utf-8")
        with mock.patch.object(lar, "pid_is_alive", return_value=False):
            with lar.acquire_chrome_9223_lock(dd, "run-recovered", timeout_sec=1.0):
                meta = json.loads(lock_file.read_text(encoding="utf-8"))
                self.assertEqual(meta["run_id"], "run-recovered")
        self.assertFalse(lock_file.exists())

    def test_23_cortex_capture_hook_and_worker_honor_skip_transcript_env(self) -> None:
        cortex_scripts = PLUGIN_ROOT.parent / "cortex" / "scripts"
        if not (cortex_scripts / "capture_hook.py").is_file():
            self.skipTest("Sibling cortex plugin not present in tree")
        env = os.environ.copy()
        env["CORTEX_SKIP_TRANSCRIPT_INDEX"] = "1"
        env["CORTEX_NO_SYNC"] = "1"
        proc_hook = subprocess.run(
            [sys.executable, str(cortex_scripts / "capture_hook.py")],
            input="{}",
            text=True,
            capture_output=True,
            env=env,
            timeout=10,
        )
        self.assertEqual(proc_hook.returncode, 0, f"capture_hook.py failed: {proc_hook.stderr}")

        job_file = self.data_dir / "skip_job.json"
        job_file.write_text(json.dumps({"conversation_id": "skip-conv", "transcript_path": ""}), encoding="utf-8")
        proc_worker = subprocess.run(
            [sys.executable, str(cortex_scripts / "capture_worker.py"), "--job", str(job_file), "--no-settle"],
            text=True,
            capture_output=True,
            env=env,
            timeout=10,
        )
        self.assertEqual(proc_worker.returncode, 0, f"capture_worker.py failed: {proc_worker.stderr}")

    def test_24_static_zero_prohibited_browser_subagent_or_beeper_directives(self) -> None:
        prohibited = re.compile(
            r"(browser_copilot|browser\s+subagent|beeper-bridge|/opt/homebrew/bin/beeper|/opt/homebrew/bin/python3)",
            re.I,
        )
        violations: list[str] = []
        for path in PLUGIN_ROOT.rglob("*"):
            if not path.is_file():
                continue
            if "__pycache__" in path.parts or path.name == Path(__file__).name:
                continue
            if path.suffix not in {".py", ".html", ".md", ".json"}:
                continue
            txt = path.read_text(encoding="utf-8", errors="replace")
            m = prohibited.search(txt)
            if m:
                violations.append(f"{path.relative_to(PLUGIN_ROOT)}: {m.group(0)}")
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
