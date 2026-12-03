#!/usr/bin/env python3
"""Owner-only files and directories for plugin state that holds personal data.

CANONICAL COPY: shared/private_files.py. Plugins install as standalone folders, so this module is
vendored byte-for-byte into every plugin that imports it (the list is in shared/vendor.py). Edit
only this file, then run `python3 shared/vendor.py`; tests and CI fail when a copy differs.

Databases (cortex.db, life_os.db, jobs.db, activity.db, privacy_cases.db), agent and daemon logs,
inbox files, tokens and sync staging files are created mode 0600 inside 0700 directories on
POSIX, whatever the process umask, and files left at a wider mode by older versions are narrowed
the next time they are opened. New files are created with the narrow mode from the start (no
write-then-chmod window). Only the plugin's own leaf directory is narrowed, never its parents
(~/.config, ~/.gemini, ~/Documents keep their modes).

On Windows the profile ACLs already restrict these paths, so every function here leaves modes
alone there and only creates the files and directories.
"""
from __future__ import annotations

import os
import sqlite3
import uuid
from pathlib import Path
from typing import IO, Any, Union

PathLike = Union[str, "os.PathLike[str]"]

PRIVATE_FILE_MODE = 0o600
PRIVATE_DIR_MODE = 0o700
POSIX = os.name != "nt"
_SQLITE_SIDE_FILES = ("-wal", "-shm", "-journal")


def narrow_mode(path: PathLike, mode: int = PRIVATE_FILE_MODE) -> None:
    """chmod `path` to `mode` on POSIX when it exists and is not a symlink; never raises."""
    if not POSIX:
        return
    try:
        if os.path.islink(path) or not os.path.exists(path):
            return
        os.chmod(path, mode)
    except OSError:
        pass


def private_dir(path: PathLike) -> Path:
    """Create `path` (and missing parents) and make the leaf directory 0700 on POSIX."""
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    narrow_mode(p, PRIVATE_DIR_MODE)
    return p


def _open_fd(path: PathLike, flags: int) -> int:
    fd = os.open(str(path), flags | getattr(os, "O_BINARY", 0), PRIVATE_FILE_MODE)
    if POSIX:
        try:
            os.fchmod(fd, PRIVATE_FILE_MODE)  # an existing file keeps its old mode otherwise
        except OSError:
            pass
    return fd


def touch_private(path: PathLike) -> Path:
    """Make sure `path` exists as an owner-only file without changing its contents."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    os.close(_open_fd(p, os.O_CREAT | os.O_WRONLY | os.O_APPEND))
    return p


def open_private(path: PathLike, mode: str = "a", **kwargs: Any) -> IO[Any]:
    """open() replacement that creates the file 0600. Modes: a, ab, w, wb (append or truncate)."""
    if mode not in ("a", "ab", "w", "wb"):
        raise ValueError(f"open_private does not support mode {mode!r}")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_WRONLY | (os.O_APPEND if mode.startswith("a") else os.O_TRUNC)
    fd = _open_fd(p, flags)
    try:
        return os.fdopen(fd, mode, **kwargs)
    except Exception:
        os.close(fd)
        raise


def write_private_bytes(path: PathLike, data: bytes) -> None:
    """Atomically replace `path` with `data`; the result is 0600 on POSIX."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        fd = _open_fd(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(str(tmp), str(p))
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def write_private_text(path: PathLike, text: str, encoding: str = "utf-8") -> None:
    write_private_bytes(path, text.encode(encoding))


def connect_private(db_path: PathLike, **kwargs: Any) -> sqlite3.Connection:
    """sqlite3.connect() for a database that must stay owner-only.

    The file is created 0600 before SQLite opens it (SQLite gives its -wal / -shm / -journal files
    the database file's mode), and side files left wider by older versions are narrowed too.
    """
    p = Path(db_path)
    touch_private(p)
    conn = sqlite3.connect(str(p), **kwargs)
    for suffix in _SQLITE_SIDE_FILES:
        narrow_mode(str(p) + suffix)
    return conn
