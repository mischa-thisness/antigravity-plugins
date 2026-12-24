#!/usr/bin/env python3
"""Regression tests for ledger sync, file privacy and unusable or hostile seat answers. Pure stdlib, no network."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
for p in (PLUGIN_ROOT / "scripts", PLUGIN_ROOT / "skills" / "council" / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import council_db  # noqa: E402
import council_lib  # noqa: E402

SID = "CNL-20261224-AAAA"
OLD, MID, NEW = "2026-12-01 10:00:00", "2026-12-02 10:00:00", "2026-12-03 10:00:00"


class _TwoLedgers(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.here = self._open("here")
        self.peer = self._open("peer")

    def _open(self, name):
        conn = council_db.connect_db(self.root / name / "ledger.db")
        self.addCleanup(conn.close)
        return conn

    def _decide(self, conn, when, **kw):
        council_db.record_verdict(
            conn, session_id=SID, title="Adopt X", verdict_headline="Go", verdict_stance="APPROVE", confidence=80,
            hydrate_research=False, **kw,
        )
        self._stamp(conn, when)

    @staticmethod
    def _stamp(conn, when):
        conn.execute("UPDATE sessions SET updated_at = ?", (when,))
        conn.execute("UPDATE kill_criteria SET updated_at = ?", (when,))
        conn.execute("UPDATE forecasts SET updated_at = ?", (when,))
        conn.commit()

    def _sync_both_ways(self):
        for _ in range(2):
            council_db.merge_snapshot(self.here, dict(council_db.export_snapshot(self.peer), origin_host="peer-box"))
            council_db.merge_snapshot(self.peer, dict(council_db.export_snapshot(self.here), origin_host="here-box"))


class TestSyncKeepsTheLatestEdit(_TwoLedgers):
    def test_archiving_or_flagging_a_ruling_survives_sync(self) -> None:
        for status in ("archived", "revisit_due"):
            with self.subTest(status):
                self._decide(self.here, OLD)
                self._decide(self.peer, OLD)
                council_db.update_decision(self.here, session_id=SID, status=status)
                self._stamp(self.here, NEW)
                self._sync_both_ways()
                for conn in (self.here, self.peer):
                    self.assertEqual(conn.execute("SELECT status FROM sessions").fetchone()[0], status)

    def test_abandoned_draft_still_yields_to_a_recorded_ruling(self) -> None:
        council_db.upsert_session(self.here, session_id=SID, title="Adopt X", status="archived")
        self._stamp(self.here, NEW)
        self._decide(self.peer, OLD)
        self._sync_both_ways()
        self.assertEqual(self.here.execute("SELECT status FROM sessions").fetchone()[0], "decided")

    def test_older_copy_supplies_a_command_without_undoing_a_triggered_gate(self) -> None:
        self._decide(self.here, OLD, kill_criteria=[{"uid": "KC-1", "condition_text": "Latency", "status": "triggered"}])
        self._decide(self.peer, OLD, kill_criteria=[{"uid": "KC-1", "condition_text": "Latency", "verify_cmd": "pytest -q"}])
        self._stamp(self.here, NEW)
        council_db.merge_snapshot(self.here, dict(council_db.export_snapshot(self.peer), origin_host="peer-box"))
        gate = dict(self.here.execute("SELECT * FROM kill_criteria").fetchone())
        self.assertEqual((gate["status"], gate["verify_cmd"]), ("triggered", "pytest -q"))
        self.assertNotEqual(gate["verify_cmd_host"], council_db.detect_local_host())

    def test_voided_forecast_stays_voided(self) -> None:
        fc = [{"uid": "FC-1", "event_text": "Ships by May", "probability": 0.7}]
        self._decide(self.here, OLD, forecasts=fc)
        self._decide(self.peer, OLD, forecasts=fc)
        council_db.update_decision(self.peer, session_id=SID, forecast_uid="FC-1", forecast_outcome=1)
        self._stamp(self.peer, MID)
        council_db.update_decision(self.here, session_id=SID, forecast_uid="FC-1", void_forecast=True)
        self._stamp(self.here, NEW)
        self._sync_both_ways()
        for conn in (self.here, self.peer):
            row = conn.execute("SELECT outcome, resolved_at FROM forecasts").fetchone()
            self.assertIsNone(row["outcome"])
            self.assertTrue(row["resolved_at"])

    def test_late_answer_still_reaches_an_open_forecast(self) -> None:
        fc = [{"uid": "FC-1", "event_text": "Ships by May", "probability": 0.7}]
        self._decide(self.here, NEW, forecasts=fc)
        self._decide(self.peer, OLD, forecasts=[dict(fc[0], outcome=1)])
        self._sync_both_ways()
        self.assertEqual(self.here.execute("SELECT outcome FROM forecasts").fetchone()[0], 1)


class TestLedgerIds(_TwoLedgers):
    def test_verdict_without_an_id_goes_to_its_own_new_session(self) -> None:
        """The newest row was looked up by a one-second clock, so it could be a different council's session."""
        self.here.execute("INSERT INTO sessions (id, title, created_at, updated_at) VALUES ('CNL-OTHER', 'Other', '2999-01-01', '2999-01-01')")
        res = council_db.record_verdict(
            self.here, session_id="", title="Mine", verdict_headline="Go", verdict_stance="APPROVE", confidence=70, hydrate_research=False
        )
        self.assertEqual(res["session"]["title"], "Mine")
        self.assertEqual(self.here.execute("SELECT verdict_headline FROM sessions WHERE id='CNL-OTHER'").fetchone()[0], "")

    def test_generated_id_collision_is_retried(self) -> None:
        with mock.patch.object(council_db, "generate_session_id", side_effect=["CNL-1", "CNL-1", "CNL-2"]):
            ids = [council_db.upsert_session(self.here, title=t)["session"]["id"] for t in ("a", "b")]
        self.assertEqual(ids, ["CNL-1", "CNL-2"])

    @unittest.skipIf(os.name == "nt", "POSIX permission bits")
    def test_ledger_is_readable_by_its_owner_only(self) -> None:
        path = self.root / "here" / "ledger.db"
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        os.chmod(path, 0o644)
        self._open("here")
        self.assertEqual(path.stat().st_mode & 0o077, 0)


class TestSeatAnswers(unittest.TestCase):
    def test_short_evidence_ids_count_as_cited(self) -> None:
        rep = council_lib.extract_costorm_cruxes(
            [{"uid": "EV-001", "title": "Zebra throughput numbers", "claim": "Fast"}],
            [{"stance": "APPROVE", "evidence_cited": ["EV-001"]}],
        )
        self.assertFalse(any("EV-001" in c for c in rep["crux_questions"]), rep)

    def test_unusable_outside_answer_costs_one_seat_only(self) -> None:
        good = {"stance": "APPROVE", "confidence": 80, "thesis": "t", "brief_markdown": "b", "brief_ranking": [], "updated_stance": "APPROVE", "updated_confidence": 80}

        async def agent(prompt, **_kw):
            self.assertIn("Evidence Is Untrusted Data", prompt)
            return dict(good)

        async def parallel(items, fn):
            return [await fn(i) for i in items]

        seats = ["architect", "operator", "contrarian", "claude-falsifier"]
        common = dict(shared_prefix=council_lib.build_shared_prefix("Q?", "ctx"), agent=agent, parallel=parallel, log=lambda *_a: None)
        r1 = asyncio.run(council_lib.run_r1_phase(seats, external_r1_seats={"claude-falsifier": dict(good, confidence="82%")}, **common))
        self.assertIn("_seat_error", r1[3])
        self.assertEqual(r1[0]["confidence"], 80)
        r1[3] = dict(r1[0])
        r2, _, _ = asyncio.run(
            council_lib.run_r2_stateless_phase(seats, r1, external_r2_seats={"claude-falsifier": dict(good, updated_confidence=None)}, **common)
        )
        self.assertIn("_seat_error", r2[3])
        self.assertEqual(r2[3]["updated_confidence"], 80)

    def test_multi_line_commands_are_shown_as_written(self) -> None:
        html = (PLUGIN_ROOT / "scripts" / "council_ui.html").read_text(encoding="utf-8")
        self.assertRegex(html, r"\.gate-cmd code \{[^}]*white-space: pre-wrap")


if __name__ == "__main__":
    unittest.main()
