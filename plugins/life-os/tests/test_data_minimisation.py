#!/usr/bin/env python3
"""Data minimisation in Life OS: OTP masking before storage, opt-in retention, per-machine sync exclusions."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="life-os-minimise-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ.setdefault("LIFE_OS_DATA_DIR", os.path.join(_TMP_HOME, "data"))
os.environ.setdefault("LIFE_OS_HOST", "testhost")

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import life_ingest as li  # noqa: E402
import life_mcp as lm  # noqa: E402
import life_sync as ls  # noqa: E402


def _iso(days_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


class OtpMasking(unittest.TestCase):
    def test_codes_in_code_context_are_masked(self) -> None:
        self.assertEqual(lm.mask_otp_text("Your verification code is 482913"), "Your verification code is [code hidden]")
        self.assertEqual(lm.mask_otp_text("G-123456 is your sign-in code"), "[code hidden] is your sign-in code")
        self.assertEqual(lm.mask_otp_text("Login PIN: 123 456"), "Login PIN: [code hidden]")

    def test_codes_ending_a_sentence_are_masked(self) -> None:
        self.assertEqual(lm.mask_otp_text("Your verification code is 482913."), "Your verification code is [code hidden].")
        self.assertEqual(lm.mask_otp_text("Your OTP is 556677. Do not share"), "Your OTP is [code hidden]. Do not share")
        self.assertEqual(lm.mask_otp_text("Sign-in code: 123 456."), "Sign-in code: [code hidden].")
        self.assertEqual(lm.mask_otp_text("Promo code saves 1234.50"), "Promo code saves 1234.50")

    def test_other_numbers_are_kept(self) -> None:
        for text in ("Order 12345678 shipped", "Meeting moved to 1530", "see https://example.com/code/123456",
                     "Your code expires, call 555-123-4567"):
            self.assertEqual(lm.mask_otp_text(text), text)

    def test_opt_out(self) -> None:
        with mock.patch.dict(os.environ, {"LIFE_OS_KEEP_OTP_CODES": "1"}):
            self.assertEqual(lm.mask_otp_text("OTP 482913"), "OTP 482913")

    def test_upsert_stores_masked_text(self) -> None:
        conn = lm.init_db(Path(tempfile.mkdtemp(dir=_TMP_HOME)))
        try:
            li.upsert_correspondence(
                conn, source="beeper", external_id="m1", timestamp=_iso(0), sender_or_owner="Bank",
                title_or_subject="Your one-time code 734120", snippet_or_body="Use 734120 to sign in. Never share this code.",
                raw_meta={"preview": "code 734120"},
            )
            row = conn.execute("SELECT title_or_subject, snippet_or_body, raw_meta_json FROM correspondence_index").fetchone()
            for value in row:
                self.assertNotIn("734120", value)
        finally:
            conn.close()


class Retention(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = lm.init_db(Path(tempfile.mkdtemp(dir=_TMP_HOME)))
        for eid, days, linked in (("old", 400, ""), ("old-linked", 400, "pay-rent"), ("new", 5, "")):
            li.upsert_correspondence(self.conn, source="fastmail", external_id=eid, timestamp=_iso(days), title_or_subject=eid)
            if linked:
                self.conn.execute("UPDATE correspondence_index SET linked_action_slug = ? WHERE external_id = ?", (linked, eid))
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()

    def _ids(self) -> set:
        return {r[0] for r in self.conn.execute("SELECT external_id FROM correspondence_index")}

    def test_default_keeps_everything(self) -> None:
        with mock.patch.dict(os.environ, {li.RETENTION_ENV: ""}):
            self.assertEqual(li.prune_correspondence(self.conn), 0)
        self.assertEqual(self._ids(), {"old", "old-linked", "new"})

    def test_window_drops_old_unlinked_rows(self) -> None:
        with mock.patch.dict(os.environ, {li.RETENTION_ENV: "180"}):
            self.assertEqual(li.prune_correspondence(self.conn), 1)
        self.assertEqual(self._ids(), {"old-linked", "new"})


class SyncExclusions(unittest.TestCase):
    def test_excluded_tables_are_neither_sent_nor_accepted(self) -> None:
        conn = lm.init_db(Path(tempfile.mkdtemp(dir=_TMP_HOME)))
        try:
            li.upsert_correspondence(conn, source="fastmail", external_id="x", timestamp=_iso(1), title_or_subject="hello")
            conn.commit()
            with mock.patch.dict(os.environ, {ls.SYNC_EXCLUDE_ENV: "correspondence_index, not_a_table"}):
                self.assertEqual(ls.sync_excluded_tables(), {"correspondence_index"})
                bundle = ls.export_bundle(conn)
                self.assertEqual(bundle["correspondence_index"], [])
                self.assertIn("correspondence_index", bundle["high_water"])
                remote = {"correspondence_index": [{"source": "gmail", "external_id": "peer-row", "updated_at": _iso(0)}]}
                self.assertEqual(ls.merge_bundle(conn, remote)["corr_merged"], 0)
            self.assertEqual(len(ls.export_bundle(conn)["correspondence_index"]), 1)
        finally:
            conn.close()

    def test_merged_peer_rows_are_masked(self) -> None:
        conn = lm.init_db(Path(tempfile.mkdtemp(dir=_TMP_HOME)))
        try:
            remote = {"correspondence_index": [{
                "source": "beeper", "external_id": "p1", "updated_at": _iso(0),
                "title_or_subject": "Verification code", "snippet_or_body": "Your verification code is 551177",
                "raw_meta_json": '{"preview": "Your verification code is 551177."}',
            }]}
            ls.merge_bundle(conn, remote)
            row = conn.execute("SELECT snippet_or_body, raw_meta_json FROM correspondence_index WHERE external_id = 'p1'").fetchone()
            for value in row:
                self.assertNotIn("551177", value)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
