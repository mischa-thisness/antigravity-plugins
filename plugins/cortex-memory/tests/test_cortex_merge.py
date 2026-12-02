#!/usr/bin/env python3
"""cortex_sync.merge_snapshot: last-writer-wins, idempotence, tombstones and the title-keyed identity.

Pure in-process tests on throwaway Cortex databases (temp home, no mesh, no network).
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

# Point every home-relative path at a throwaway directory BEFORE importing the plugin module.
_TMP_HOME = tempfile.mkdtemp(prefix="cortex-merge-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ["CORTEX_DIR"] = os.path.join(_TMP_HOME, "cortex")

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cortex_sync as cs  # noqa: E402

T1 = "2026-01-01 10:00:00"
T2 = "2026-01-02 10:00:00"
T3 = "2026-01-03 10:00:00"


def mem(title: str, content: str, ts: str, **extra: Any) -> Dict[str, Any]:
    d: Dict[str, Any] = {
        "dedupe_key": cs._norm_key(title),
        "content_sha": cs._content_sha(content),
        "category": "fact",
        "title": title,
        "content": content,
        "tags": "",
        "importance": 3,
        "pinned": 0,
        "superseded_by": None,
        "created_at": ts,
        "updated_at": ts,
    }
    d.update(extra)
    return d


def tomb(title: str, content: str, ts: str, superseded_by_key: str = "") -> Dict[str, Any]:
    return {
        "dedupe_key": cs._norm_key(title),
        "content_sha": cs._content_sha(content),
        "category": "fact",
        "title": title,
        "superseded_by": -1,
        "superseded_by_key": superseded_by_key or None,
        "created_at": ts,
        "updated_at": ts,
    }


class MergeSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="cortex-", dir=_TMP_HOME))
        cs.ensure_db(self.dir).close()

    def rows(self, active_only: bool = True) -> List[Dict[str, Any]]:
        conn = cs.ensure_db(self.dir)
        try:
            sql = "SELECT title, content, updated_at, superseded_by FROM memories"
            if active_only:
                sql += " WHERE superseded_by IS NULL"
            return [dict(r) for r in conn.execute(sql + " ORDER BY id").fetchall()]
        finally:
            conn.close()

    def add_local(self, title: str, content: str, ts: str) -> None:
        conn = cs.ensure_db(self.dir)
        conn.execute("INSERT INTO memories(title, content, created_at, updated_at) VALUES(?, ?, ?, ?)", (title, content, ts, ts))
        conn.commit()
        conn.close()

    def merge(self, memories: List[Dict[str, Any]], tombstones: List[Dict[str, Any]] = ()) -> Dict[str, Any]:
        return cs.merge_snapshot({"memories": list(memories), "superseded_memories": list(tombstones)}, self.dir)

    def test_new_memory_is_added_and_merge_is_idempotent(self) -> None:
        snap = [mem("Deploy steps", "run the installer", T1)]
        self.assertEqual(self.merge(snap)["memories_added"], 1)
        second = self.merge(snap)
        self.assertEqual((second["memories_added"], second["memories_updated"]), (0, 0))
        self.assertEqual([r["content"] for r in self.rows()], ["run the installer"])

    def test_newer_incoming_wins_and_older_incoming_is_ignored(self) -> None:
        self.add_local("Deploy steps", "v2 local", T2)
        self.assertEqual(self.merge([mem("Deploy steps", "v1 stale", T1)])["memories_updated"], 0)
        self.assertEqual(self.rows()[0]["content"], "v2 local")
        self.assertEqual(self.merge([mem("deploy  STEPS", "v3 remote", T3)])["memories_updated"], 1)
        self.assertEqual([r["content"] for r in self.rows()], ["v3 remote"])

    def test_blank_title_or_content_is_skipped(self) -> None:
        stats = self.merge([mem("", "orphan", T1), mem("Empty", "", T1), "not-a-dict"])  # type: ignore[list-item]
        self.assertEqual(stats["memories_added"], 0)
        self.assertEqual(self.rows(), [])

    def test_tombstone_supersedes_matching_local_row(self) -> None:
        self.add_local("Old fact", "obsolete content", T1)
        stats = self.merge([], [tomb("Old fact", "obsolete content", T2)])
        self.assertEqual(stats["memories_superseded"], 1)
        self.assertEqual(self.rows(), [])
        self.assertEqual(len(self.rows(active_only=False)), 1)

    def test_superseded_memory_is_not_resurrected_by_a_stale_peer(self) -> None:
        self.add_local("Old fact", "obsolete content", T1)
        self.merge([], [tomb("Old fact", "obsolete content", T2)])
        stats = self.merge([mem("Old fact", "obsolete content", T1)])
        self.assertEqual(stats["memories_added"], 0)
        self.assertEqual(self.rows(), [])

    def test_newer_edit_after_a_tombstone_is_accepted(self) -> None:
        self.add_local("Old fact", "obsolete content", T1)
        self.merge([], [tomb("Old fact", "obsolete content", T2)])
        self.merge([mem("Old fact", "rewritten content", T3)])
        self.assertEqual([r["content"] for r in self.rows()], ["rewritten content"])

    def test_old_tombstone_does_not_remove_a_newer_local_edit(self) -> None:
        self.add_local("Config", "current value", T3)
        self.merge([], [tomb("Config", "earlier value", T1)])
        self.assertEqual([r["content"] for r in self.rows()], ["current value"])

    def test_export_then_merge_round_trip(self) -> None:
        self.add_local("Alpha", "first", T1)
        self.add_local("Beta", "second", T2)
        snap = cs.export_snapshot(self.dir)
        other = Path(tempfile.mkdtemp(prefix="cortex-", dir=_TMP_HOME))
        stats = cs.merge_snapshot(snap, other)
        self.assertEqual(stats["memories_added"], 2)
        conn = cs.ensure_db(other)
        try:
            got = sorted((r["title"], r["content"]) for r in conn.execute("SELECT title, content FROM memories WHERE superseded_by IS NULL"))
        finally:
            conn.close()
        self.assertEqual(got, [("Alpha", "first"), ("Beta", "second")])

    @unittest.expectedFailure
    def test_same_title_distinct_memories_both_survive(self) -> None:
        """Known defect (COR-5): memories are keyed on their title, so a second distinct memory with
        the same title is dropped on merge. Remove expectedFailure when memories get a stable id."""
        self.add_local("Meeting notes", "Monday: budget review", T1)
        self.merge([mem("Meeting notes", "Tuesday: hiring plan", T1)])
        self.assertEqual(sorted(r["content"] for r in self.rows()), ["Monday: budget review", "Tuesday: hiring plan"])


if __name__ == "__main__":
    unittest.main()
