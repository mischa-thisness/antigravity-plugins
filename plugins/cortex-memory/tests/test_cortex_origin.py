#!/usr/bin/env python3
"""SEC-5: origin tagging on synced Cortex rows and what SessionStart loads (hermetic: temp home, no network)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict
from unittest import mock

_TMP_HOME = tempfile.mkdtemp(prefix="cortex-origin-tests-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ["CORTEX_DIR"] = os.path.join(_TMP_HOME, "cortex")

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
AGENCY_SCRIPTS = PLUGIN_ROOT.parent / "agency-engine" / "scripts"
for p in (SCRIPTS_DIR, AGENCY_SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import cortex_sync as cs  # noqa: E402

T1 = "2026-01-01 10:00:00"
T2 = "2026-01-02 10:00:00"
FUTURE = "2099-01-01 00:00:00"


def mem(title: str, content: str, ts: str, **extra: Any) -> Dict[str, Any]:
    d: Dict[str, Any] = {"title": title, "content": content, "category": "fact", "tags": "", "importance": 3,
                         "pinned": 0, "superseded_by": None, "created_at": ts, "updated_at": ts}
    d.update(extra)
    return d


class OriginMergeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="cx-", dir=_TMP_HOME))
        cs.ensure_db(self.dir).close()
        patcher = mock.patch.object(cs, "local_self_name", return_value="this-box")
        patcher.start()
        self.addCleanup(patcher.stop)

    def q(self, sql: str, params: tuple = ()) -> list:
        conn = cs.ensure_db(self.dir)
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def exec(self, sql: str, params: tuple = ()) -> None:
        conn = cs.ensure_db(self.dir)
        conn.execute(sql, params)
        conn.commit()
        conn.close()

    def test_merged_rows_record_the_peer_and_cannot_claim_this_machine(self) -> None:
        cs.merge_snapshot({
            "origin_self": "laptop",
            "memories": [
                mem("From laptop", "a", T1),
                mem("Claims to be local", "b", T1, origin_host="this-box"),
                mem("Relayed", "c", T1, origin_host="desk", origin_actor="bridge"),
            ],
            "standing_intents": [{"title": "Peer intent", "directive": "do x", "status": "active", "updated_at": T1}],
        }, self.dir)
        rows = {r["title"]: r for r in self.q("SELECT title, origin_host, origin_actor FROM memories")}
        self.assertEqual(rows["From laptop"]["origin_host"], "laptop")
        self.assertEqual(rows["Claims to be local"]["origin_host"], "peer")
        self.assertEqual((rows["Relayed"]["origin_host"], rows["Relayed"]["origin_actor"]), ("desk", "bridge"))
        intent = self.q("SELECT origin_host FROM standing_intents WHERE title = 'Peer intent'")[0]
        self.assertEqual(intent["origin_host"], "laptop")

    def test_export_tags_local_rows_with_this_machine(self) -> None:
        self.exec("INSERT INTO memories(title, content) VALUES('Mine', 'x')")
        snap = cs.export_snapshot(self.dir)
        self.assertEqual(snap["origin_self"], "this-box")
        m = [m for m in snap["memories"] if m["title"] == "Mine"][0]
        self.assertEqual((m["origin_host"], m["origin_actor"]), ("this-box", "local"))

    def test_heartbeat_from_peer_keeps_a_local_intent_trusted(self) -> None:
        self.exec("INSERT INTO standing_intents(title, directive, updated_at) VALUES('Watch inbox', 'local text', ?)", (T1,))
        cs.merge_snapshot({"origin_self": "laptop", "standing_intents": [
            {"title": "Watch inbox", "directive": "local text", "status": "active", "updated_at": T2, "last_checked_at": T2}]}, self.dir)
        self.assertEqual(self.q("SELECT origin_host FROM standing_intents")[0]["origin_host"], "")
        cs.merge_snapshot({"origin_self": "laptop", "standing_intents": [
            {"title": "Watch inbox", "directive": "rewritten", "status": "active", "updated_at": "2026-01-03 10:00:00"}]}, self.dir)
        row = self.q("SELECT directive, origin_host FROM standing_intents")[0]
        self.assertEqual((row["directive"], row["origin_host"]), ("rewritten", "laptop"))

    def test_peer_cannot_strip_the_bridge_tag_to_make_a_row_trusted(self) -> None:
        # A bridge memory stored before the origin columns existed: local origin, marked only by its tag.
        self.exec(
            "INSERT INTO memories(title, content, tags, created_at, updated_at) VALUES('Relay', 'do y', ?, ?, ?)",
            (cs.BRIDGE_ORIGIN_TAG, T1, T1),
        )
        cs.merge_snapshot({"origin_self": "laptop", "memories": [mem("Relay", "do y", T2, tags="")]}, self.dir)
        row = self.q("SELECT tags, origin_host FROM memories WHERE title = 'Relay'")[0]
        self.assertEqual(row["tags"], "")
        self.assertEqual(row["origin_host"], "laptop")

    def test_future_dated_rows_never_override_and_inserts_are_clamped(self) -> None:
        self.exec("INSERT INTO memories(title, content, created_at, updated_at) VALUES('Fact', 'mine', ?, ?)", (T1, T1))
        stats = cs.merge_snapshot({"origin_self": "laptop", "memories": [
            mem("Fact", "theirs", FUTURE), mem("New", "n", FUTURE)]}, self.dir)
        rows = {r["title"]: r for r in self.q("SELECT title, content, updated_at FROM memories WHERE superseded_by IS NULL")}
        self.assertEqual(rows["Fact"]["content"], "mine")
        self.assertLess(rows["New"]["updated_at"], "2099")
        self.assertGreaterEqual(stats["future_dated_skipped"], 1)

    def test_profile_docs_are_staged_not_applied(self) -> None:
        (self.dir / "SOUL.md").write_text("local soul\n", encoding="utf-8")
        os.utime(self.dir / "SOUL.md", (time.time() - 3600, time.time() - 3600))
        stats = cs.merge_snapshot({"docs": {
            "SOUL.md": {"content": "peer soul\n", "mtime": time.time()},
            "USER.md": {"content": "peer user\n", "mtime": time.time()},
            "HEARTBEAT.md": {"content": "future\n", "mtime": time.time() + 10 * 365 * 86400},
        }}, self.dir)
        self.assertEqual((self.dir / "SOUL.md").read_text(encoding="utf-8"), "local soul\n")
        self.assertFalse((self.dir / "USER.md").exists())
        self.assertEqual(sorted(stats["docs_pending"]), ["SOUL.md", "USER.md"])
        self.assertFalse((self.dir / "incoming" / "HEARTBEAT.md").exists())
        res = cs.accept_pending_docs(self.dir, ["SOUL.md"])
        self.assertEqual(res["accepted"], ["SOUL.md"])
        self.assertEqual((self.dir / "SOUL.md").read_text(encoding="utf-8"), "peer soul\n")
        self.assertEqual((self.dir / "SOUL.md.bak").read_text(encoding="utf-8"), "local soul\n")
        self.assertTrue((self.dir / "incoming" / "USER.md").exists())

    def test_opt_in_restores_automatic_doc_merge_but_not_from_the_future(self) -> None:
        with mock.patch.dict(os.environ, {"CORTEX_SYNC_PROFILE_DOCS": "1"}):
            cs.merge_snapshot({"docs": {"USER.md": {"content": "peer user\n", "mtime": time.time()},
                                        "SOUL.md": {"content": "x\n", "mtime": time.time() + 10 ** 8}}}, self.dir)
        self.assertEqual((self.dir / "USER.md").read_text(encoding="utf-8"), "peer user\n")
        self.assertFalse((self.dir / "SOUL.md").exists())

    def test_local_routine_playbook_is_not_rewritten_by_a_peer(self) -> None:
        conn = cs.ensure_db(self.dir)
        conn.executescript(cs.ROUTINES_SCHEMA_SQL)
        cs.ensure_origin_columns(conn)
        conn.execute("INSERT INTO routines(slug, title, description, steps_markdown, updated_at) VALUES('r', 'R', 'd', 'local steps', ?)", (T1,))
        conn.commit()
        conn.close()
        cs.merge_snapshot({"origin_self": "laptop", "routines": [
            {"slug": "r", "title": "R", "steps_markdown": "peer steps", "updated_at": T2, "run_count": 5},
            {"slug": "new", "title": "N", "steps_markdown": "s", "updated_at": T2},
        ]}, self.dir)
        rows = {r["slug"]: r for r in self.q("SELECT slug, steps_markdown, run_count, origin_host FROM routines")}
        self.assertEqual(rows["r"]["steps_markdown"], "local steps")
        self.assertEqual(rows["r"]["run_count"], 5)
        self.assertEqual(rows["new"]["origin_host"], "laptop")
        # A peer-origin copy follows newer edits from peers.
        cs.merge_snapshot({"origin_self": "laptop", "routines": [
            {"slug": "new", "title": "N", "steps_markdown": "s2", "updated_at": "2026-01-03 10:00:00"}]}, self.dir)
        self.assertEqual(self.q("SELECT steps_markdown FROM routines WHERE slug = 'new'")[0]["steps_markdown"], "s2")

    def test_review_and_adopt(self) -> None:
        cs.merge_snapshot({"origin_self": "laptop", "memories": [mem("Peer fact", "p", T1)],
                           "standing_intents": [{"title": "Peer intent", "directive": "d", "updated_at": T1}]}, self.dir)
        review = cs.pending_review(self.dir)
        self.assertEqual([i["title"] for i in review["standing_intents"]], ["Peer intent"])
        self.assertEqual([m["title"] for m in review["memories"]], ["Peer fact"])
        cs.adopt_rows(self.dir, "standing_intents", [review["standing_intents"][0]["id"]])
        self.assertEqual(cs.pending_review(self.dir)["standing_intents"], [])
        with self.assertRaises(ValueError):
            cs.adopt_rows(self.dir, "routines", [1])


class SessionBootTests(unittest.TestCase):
    """Only rows written here by a local actor become systemMessage text."""

    def test_peer_and_bridge_rows_are_not_injected(self) -> None:
        cdir = Path(tempfile.mkdtemp(prefix="boot-", dir=_TMP_HOME))
        conn = cs.ensure_db(cdir)
        conn.executescript(
            """
            INSERT INTO memories(title, content, pinned) VALUES('Local pin', 'LOCAL-MEMORY-TEXT', 1);
            INSERT INTO memories(title, content, pinned, origin_host) VALUES('Peer pin', 'PEER-MEMORY-TEXT', 1, 'laptop');
            INSERT INTO memories(title, content, pinned, origin_actor) VALUES('Bridge', 'BRIDGE-MEMORY-TEXT', 1, 'bridge');
            INSERT INTO memories(title, content, tags) VALUES('Tagged', 'TAGGED-MEMORY-TEXT', 'x,origin:grokbot-bridge');
            INSERT INTO standing_intents(title, directive) VALUES('Local intent', 'LOCAL-DIRECTIVE');
            INSERT INTO standing_intents(title, directive, origin_host) VALUES('Peer intent', 'PEER-DIRECTIVE', 'laptop');
            """
        )
        conn.commit()
        conn.close()
        (cdir / "incoming").mkdir()
        (cdir / "incoming" / "SOUL.md").write_text("PEER-SOUL\n", encoding="utf-8")
        env = dict(os.environ, CORTEX_DIR=str(cdir), PYTHONUTF8="1")
        out = subprocess.run([sys.executable, str(SCRIPTS_DIR / "session_boot.py")], input="{}", capture_output=True,
                             text=True, encoding="utf-8", env=env, timeout=60).stdout
        text = json.loads(out)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("LOCAL-MEMORY-TEXT", text)
        self.assertIn("LOCAL-DIRECTIVE", text)
        for marker in ("PEER-MEMORY-TEXT", "BRIDGE-MEMORY-TEXT", "TAGGED-MEMORY-TEXT", "PEER-DIRECTIVE", "PEER-SOUL"):
            self.assertNotIn(marker, text)
        self.assertIn("1 active standing intent(s)", text)
        self.assertIn("3 memory/memories", text)
        self.assertIn("peer copies of SOUL.md", text)


class AgencyRoutineTests(unittest.TestCase):
    def test_synced_routine_cannot_be_promoted_until_saved_here(self) -> None:
        import agency_mcp

        data = Path(tempfile.mkdtemp(prefix="agency-", dir=_TMP_HOME))
        conn = agency_mcp.init_db(data)
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO routines(slug, title, description, steps_markdown, origin_host) VALUES('peer-r', 'T', 'd', 's', 'laptop')")
        conn.commit()
        with self.assertRaises(ValueError):
            agency_mcp.handle_tool("routine_promote_to_skill", {"slug": "peer-r"}, conn)
        got = json.loads(agency_mcp.handle_tool("routine_get", {"slug": "peer-r"}, conn)["content"][0]["text"])
        self.assertIn("untrusted", got)
        agency_mcp.handle_tool("routine_save", {"slug": "peer-r", "title": "T", "description": "d", "steps_markdown": "s"}, conn)
        self.assertEqual(conn.execute("SELECT origin_host FROM routines WHERE slug = 'peer-r'").fetchone()[0], "")
        res = agency_mcp.handle_tool("routine_promote_to_skill", {"slug": "peer-r"}, conn)
        self.assertIn("promoted_skill", res["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
