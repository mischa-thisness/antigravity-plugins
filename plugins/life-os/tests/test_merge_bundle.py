#!/usr/bin/env python3
"""life_sync.merge_bundle: last-writer-wins per key, idempotence and export -> merge round trips.

Pure in-process tests on throwaway Life OS databases (temp home, no mesh, no network).
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

# Point every home-relative path at a throwaway directory BEFORE importing the plugin modules.
_TMP_HOME = tempfile.mkdtemp(prefix="life-os-merge-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ.setdefault("LIFE_OS_DATA_DIR", os.path.join(_TMP_HOME, "data"))
os.environ.setdefault("LIFE_OS_HOST", "testhost")

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import life_mcp as lm  # noqa: E402
import life_sync as ls  # noqa: E402

T1 = "2026-01-01T10:00:00Z"
T2 = "2026-01-02T10:00:00Z"
T3 = "2026-01-03T10:00:00Z"


def action(slug: str, title: str, updated_at: str, **extra: Any) -> Dict[str, Any]:
    d: Dict[str, Any] = {"slug": slug, "title": title, "status": "open", "created_at": T1, "updated_at": updated_at}
    d.update(extra)
    return d


def mail(eid: str, subject: str, updated_at: str) -> Dict[str, Any]:
    return {
        "source": "gmail",
        "external_id": eid,
        "thread_id": "t-" + eid,
        "timestamp": T1,
        "title_or_subject": subject,
        "snippet_or_body": "body",
        "category": "personal",
        "triage_status": "new",
        "ingested_at": T1,
        "updated_at": updated_at,
    }


class MergeBundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="life-", dir=_TMP_HOME))
        self.conn = lm.init_db(self.dir)
        self.addCleanup(self.conn.close)

    def merge(self, bundle: Dict[str, Any]) -> Dict[str, int]:
        counts = ls.merge_bundle(self.conn, bundle)
        self.conn.commit()
        return counts

    def action_row(self, slug: str) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM action_items WHERE slug = ?", (slug,)).fetchone()
        return dict(row) if row else {}

    def test_new_action_is_inserted_and_merge_is_idempotent(self) -> None:
        bundle = {"action_items": [action("pay-rent", "Pay rent", T1)]}
        self.assertEqual(self.merge(bundle)["actions_merged"], 1)
        self.assertEqual(self.merge(bundle)["actions_merged"], 0)
        self.assertEqual(self.action_row("pay-rent")["title"], "Pay rent")

    def test_newer_action_wins_and_older_is_ignored(self) -> None:
        self.merge({"action_items": [action("pay-rent", "Pay rent (v2)", T2)]})
        self.assertEqual(self.merge({"action_items": [action("pay-rent", "stale", T1)]})["actions_merged"], 0)
        self.assertEqual(self.action_row("pay-rent")["title"], "Pay rent (v2)")
        self.assertEqual(self.merge({"action_items": [action("pay-rent", "Pay rent (done)", T3, status="done")]})["actions_merged"], 1)
        row = self.action_row("pay-rent")
        self.assertEqual((row["title"], row["status"]), ("Pay rent (done)", "done"))

    def test_rows_without_keys_are_skipped(self) -> None:
        counts = self.merge({"action_items": [{"title": "no slug", "updated_at": T1}], "correspondence_index": [{"source": "gmail", "updated_at": T1}]})
        self.assertEqual((counts["actions_merged"], counts["corr_merged"]), (0, 0))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0], 0)

    def test_correspondence_is_keyed_by_source_and_external_id(self) -> None:
        self.merge({"correspondence_index": [mail("m1", "Hello", T1), mail("m2", "Other", T1)]})
        self.merge({"correspondence_index": [mail("m1", "Hello (edited)", T2)]})
        rows = sorted(tuple(r) for r in self.conn.execute("SELECT external_id, title_or_subject FROM correspondence_index"))
        self.assertEqual(rows, [("m1", "Hello (edited)"), ("m2", "Other")])

    def test_empty_and_unknown_sections_are_harmless(self) -> None:
        counts = self.merge({"host": "elsewhere", "unknown_table": [{"x": 1}], "action_items": None})
        self.assertTrue(all(v == 0 for v in counts.values()), counts)

    def test_older_merged_briefing_does_not_replace_the_latest(self) -> None:
        self.conn.execute(
            "INSERT INTO briefing_snapshots(generated_at, host, summary_md) VALUES(?, 'testhost', 'local, newest')", (T3,)
        )
        self.conn.commit()
        # Merged after the local row, so it gets a higher local id although it is older.
        self.merge({"briefing_snapshots": [{"generated_at": T1, "host": "peer", "summary_md": "peer, older"}]})
        snap = lm.build_dashboard_snapshot(self.conn, self.dir)
        self.assertEqual(snap["latest_briefing"]["summary_md"], "local, newest")

    def test_export_then_merge_round_trip(self) -> None:
        self.merge({"action_items": [action("a-1", "First", T1), action("a-2", "Second", T2)], "correspondence_index": [mail("m1", "Hi", T1)]})
        bundle = ls.export_bundle(self.conn)
        other_dir = Path(tempfile.mkdtemp(prefix="life-", dir=_TMP_HOME))
        other = lm.init_db(other_dir)
        try:
            counts = ls.merge_bundle(other, bundle)
            other.commit()
            self.assertEqual((counts["actions_merged"], counts["corr_merged"]), (2, 1))
            titles = sorted(r[0] for r in other.execute("SELECT title FROM action_items"))
            self.assertEqual(titles, ["First", "Second"])
            again = ls.merge_bundle(other, bundle)
            self.assertEqual((again["actions_merged"], again["corr_merged"]), (0, 0))
        finally:
            other.close()


if __name__ == "__main__":
    unittest.main()
