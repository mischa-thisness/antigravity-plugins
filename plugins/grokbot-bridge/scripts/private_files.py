#!/usr/bin/env python3
"""Owner-only creation of files that hold personal data (databases, agent logs).

Under a normal umask SQLite creates its files world-readable (0644). private_file() creates the file
as 0600 first; SQLite then gives -wal, -shm and -journal the same mode. Files left wider by older
versions are narrowed the next time they are opened. On Windows the profile ACLs already restrict
these paths, so modes are left alone there.

Plugins install as standalone folders, so this file is copied byte for byte into life-os, cortex,
council, deep-research and grokbot-bridge. life-os/tests/test_safety.py fails if the copies differ.
"""
from __future__ import annotations

import os
from pathlib import Path

POSIX = os.name != "nt"


def _narrow(path: str, mode: int) -> None:
    try:
        if POSIX and not os.path.islink(path) and os.path.exists(path):
            os.chmod(path, mode)
    except OSError:
        pass  # another user's file or a filesystem without modes: opening it still works


def private_file(path) -> str:
    """Make sure `path` exists and is readable by its owner only; return it as a string."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        # O_EXCL: closing a second handle on an open SQLite file would drop this process's locks on it
        os.close(os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        if p.is_symlink():
            return str(p)  # let the caller's own open decide
    except OSError:
        return str(p)
    for suffix in ("", "-wal", "-shm", "-journal"):
        _narrow(str(p) + suffix, 0o600)
    return str(p)


def private_dir(path) -> Path:
    """Create `path` and make that one directory (not its parents) owner-only."""
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    _narrow(str(p), 0o700)
    return p
