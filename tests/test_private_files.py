#!/usr/bin/env python3
"""shared/private_files.py: owner-only databases, logs, tokens and sync staging files.

The mode checks only mean something on POSIX and are skipped on Windows (profile ACLs protect
these paths there); the functional checks run everywhere. Every plugin copy of the module must be
byte-identical to shared/ (also enforced by test_hooks via shared/vendor.py).
"""
from __future__ import annotations

import importlib.util
import os
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hermetic  # noqa: E402

SHARED = hermetic.REPO_ROOT / "shared" / "private_files.py"
POSIX = os.name != "nt"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


pf = _load(SHARED, "private_files_under_test")


def _mode(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


class PrivateFilesFunctional(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = hermetic.fresh_dir("private-files-")

    def test_write_open_connect_round_trip(self) -> None:
        p = self.dir / "sub" / "state.json"
        pf.write_private_text(p, "one\n")
        pf.write_private_text(p, "two\n")
        self.assertEqual(p.read_text(encoding="utf-8"), "two\n")
        self.assertEqual([x.name for x in p.parent.iterdir()], ["state.json"], "temp file left behind")
        log = self.dir / "logs" / "run.log"
        with pf.open_private(log, "a", encoding="utf-8") as fh:
            fh.write("a\n")
        with pf.open_private(log, "a", encoding="utf-8") as fh:
            fh.write("b\n")
        self.assertEqual(log.read_text(encoding="utf-8"), "a\nb\n")
        with pf.open_private(log, "wb") as fh:
            fh.write(b"c")
        self.assertEqual(log.read_bytes(), b"c")
        conn = pf.connect_private(self.dir / "db" / "x.db", timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE t (v TEXT)")
            conn.execute("INSERT INTO t VALUES ('ok')")
            conn.commit()
            self.assertEqual(conn.execute("SELECT v FROM t").fetchone()[0], "ok")
        finally:
            conn.close()

    def test_open_private_refuses_read_modes(self) -> None:
        with self.assertRaises(ValueError):
            pf.open_private(self.dir / "x", "r")

    def test_vendored_copies_match(self) -> None:
        spec = importlib.util.spec_from_file_location("shared_vendor_pf", hermetic.REPO_ROOT / "shared" / "vendor.py")
        vendor = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(vendor)
        dests = vendor.VENDORED["private_files.py"]
        for plugin in ("peer-mesh", "grokbot-bridge", "cortex-memory", "life-os", "privacy-counsel", "agency-engine"):
            self.assertIn(f"{plugin}/scripts/private_files.py", dests)
            copy = hermetic.PLUGINS_ROOT / plugin / "scripts" / "private_files.py"
            self.assertEqual(copy.read_bytes(), SHARED.read_bytes(), f"{copy} differs; run: python3 shared/vendor.py")


@unittest.skipUnless(POSIX, "POSIX file modes; Windows relies on profile ACLs")
class PrivateFilesModes(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = hermetic.fresh_dir("private-modes-")
        self.old_umask = os.umask(0o022)  # the common default that made these files world-readable

    def tearDown(self) -> None:
        os.umask(self.old_umask)

    def test_new_files_and_dirs_are_owner_only(self) -> None:
        d = pf.private_dir(self.dir / "state")
        self.assertEqual(_mode(d), 0o700)
        pf.write_private_text(d / "token", "x\n")
        self.assertEqual(_mode(d / "token"), 0o600)
        with pf.open_private(d / "daemon.log", "a", encoding="utf-8") as fh:
            fh.write("x")
        self.assertEqual(_mode(d / "daemon.log"), 0o600)
        conn = pf.connect_private(d / "activity.db")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t (v)")
        conn.commit()
        try:
            for name in ("activity.db", "activity.db-wal", "activity.db-shm"):
                if (d / name).exists():
                    self.assertEqual(_mode(d / name), 0o600, name)
        finally:
            conn.close()

    def test_existing_wide_files_are_narrowed(self) -> None:
        d = self.dir / "legacy"
        d.mkdir(mode=0o755)
        for name in ("life_os.db", "inbox.jsonl"):
            (d / name).write_bytes(b"")
            os.chmod(d / name, 0o644)
        pf.connect_private(d / "life_os.db").close()
        with pf.open_private(d / "inbox.jsonl", "a", encoding="utf-8") as fh:
            fh.write("{}\n")
        self.assertEqual(_mode(d / "life_os.db"), 0o600)
        self.assertEqual(_mode(d / "inbox.jsonl"), 0o600)
        pf.private_dir(d)
        self.assertEqual(_mode(d), 0o700)

    def test_parents_and_symlinks_are_left_alone(self) -> None:
        parent = self.dir / "parent"
        parent.mkdir(mode=0o755)
        os.chmod(parent, 0o755)
        pf.private_dir(parent / "leaf")
        self.assertEqual(_mode(parent), 0o755)
        target = self.dir / "elsewhere.txt"
        target.write_text("x", encoding="utf-8")
        os.chmod(target, 0o644)
        link = self.dir / "link.txt"
        os.symlink(str(target), str(link))
        pf.narrow_mode(link)
        self.assertEqual(_mode(target), 0o644)

    def test_cortex_db_is_owner_only(self) -> None:
        sys.path.insert(0, str(hermetic.PLUGINS_ROOT / "cortex-memory" / "scripts"))
        try:
            cortex_sync = _load(hermetic.PLUGINS_ROOT / "cortex-memory" / "scripts" / "cortex_sync.py", "cortex_sync_modes")
        finally:
            sys.path.pop(0)
        cdir = self.dir / "cortex"
        cortex_sync.ensure_db(cdir).close()
        self.assertEqual(_mode(cdir), 0o700)
        self.assertEqual(_mode(cdir / "cortex.db"), 0o600)

    def test_mirrored_reports_are_owner_only(self) -> None:
        sys.path.insert(0, str(hermetic.PLUGINS_ROOT / "cortex-memory" / "scripts"))
        try:
            cortex_artifacts = _load(hermetic.PLUGINS_ROOT / "cortex-memory" / "scripts" / "cortex_artifacts.py", "cortex_artifacts_modes")
        finally:
            sys.path.pop(0)
        dest = self.dir / "Antigravity-Reports" / "host" / "report.md"
        cortex_artifacts.write_utf8_lf(dest, "line\r\n")
        self.assertEqual(dest.read_bytes(), b"line\n")
        self.assertEqual(_mode(dest), 0o600)


if __name__ == "__main__":
    unittest.main()
