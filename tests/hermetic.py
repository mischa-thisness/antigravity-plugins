#!/usr/bin/env python3
"""Shared isolation for the repository-level test suite (tests/).

Import this module before any repository module. It points HOME / USERPROFILE at a throwaway
directory, drops credentials and proxy endpoints a developer shell may carry, and exposes the
isolated environment for subprocesses. Nothing in tests/ may read or write the real ~/.gemini,
~/.config/antigravity-* or any token file.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Dict, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGINS_ROOT = REPO_ROOT / "plugins"

_MARKER = "AGY_REPO_TEST_HOME"

# Credentials, remote endpoints and policy switches that must never leak into tests.
SCRUBBED_ENV = (
    "AGY_PLUGINS_HOME",
    "AGY_PLUGINS_TARGET_DIR",
    "AGY_PLUGINS_CONFIG_PATH",
    "AGY_PLUGINS_TOKEN",
    "AGY_PLUGINS_ALLOW_SECRET_WRITES",
    "AGY_PLUGINS_ALLOW_ANY_TARGET_DIR",
    "AGY_PLUGINS_URL",
    "AGY_PLUGINS_MCP_ENABLED",
    "ANTIGRAVITY_BRIDGE_TOKEN",
    "ANTIGRAVITY_BRIDGE_READ_TOKEN",
    "ANTIGRAVITY_BRIDGE_DIR",
    "PEER_MESH_TOKEN",
    "PEER_MESH_KEY",
    "PEER_MESH_HOST",
    "PEER_MESH_PORT",
    "PEER_MESH_ALLOW_ANY_PEER_URL",
    "PEER_MESH_ALLOW_INSECURE_BIND",
    "OP_SERVICE_ACCOUNT_TOKEN",
    "OP_SERVICE_ACCOUNT_TOKEN_FILE",
    "CORTEX_DIR",
    "TAILSCALE_TAILNET",
    "TS_TAILNET",
)


def _setup() -> Path:
    existing = os.environ.get(_MARKER, "")
    if existing and Path(existing).is_dir():
        return Path(existing)
    home = Path(tempfile.mkdtemp(prefix="agy-repo-tests-home-"))
    atexit.register(shutil.rmtree, str(home), True)
    for key in SCRUBBED_ENV:
        os.environ.pop(key, None)
    os.environ[_MARKER] = str(home)
    os.environ["HOME"] = str(home)
    os.environ["USERPROFILE"] = str(home)
    os.environ["PYTHONUTF8"] = "1"
    return home


TEST_HOME = _setup()

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def subprocess_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """A copy of the isolated environment for child processes."""
    env = dict(os.environ)
    if extra:
        env.update(extra)
    return env


def fresh_dir(prefix: str) -> Path:
    """A new empty directory inside the isolated home."""
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(TEST_HOME)))
