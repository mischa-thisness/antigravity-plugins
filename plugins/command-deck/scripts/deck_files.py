"""Small file-safety helpers shared by Command Deck modules (stdlib only, cheap to import)."""
from __future__ import annotations

import os
import time
from pathlib import Path


def prepare_private_db(db_path: Path) -> None:
    """Create or tighten a database to owner-only (0600): it stores prompt excerpts and session titles."""
    parent = db_path.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "nt":
        return
    try:
        if parent.name == "command-deck" and parent.stat().st_mode & 0o077:
            os.chmod(parent, 0o700)
        # SQLite gives -wal and -shm the mode of the main file.
        os.close(os.open(str(db_path), os.O_RDWR | os.O_CREAT, 0o600))
        for p in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
            if p.exists() and p.stat().st_mode & 0o077:
                os.chmod(p, 0o600)
    except OSError:
        pass


def set_aside_unreadable(path: Path) -> None:
    """Keep a copy of a state file that cannot be parsed, before the caller falls back to defaults."""
    try:
        if path.is_file() and path.stat().st_size:
            os.replace(path, path.with_name(f"{path.name}.corrupt-{int(time.time())}"))
    except OSError:
        pass
