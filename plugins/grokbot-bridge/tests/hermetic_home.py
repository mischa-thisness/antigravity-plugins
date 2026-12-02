#!/usr/bin/env python3
"""Point every home-relative path of the grokbot-bridge scripts at a throwaway directory.

agy_bridge resolves BRIDGE_DIR, the mesh token/peers files, CORTEX_DB and friends from the home
directory at import time, and redact() reads the token files. Importing this module first (before
agy_bridge / antigravity_mcp) makes the suite independent of the developer's machine:

* HOME / USERPROFILE / ANTIGRAVITY_BRIDGE_DIR / CORTEX_DIR point into a fresh temp directory;
* bearer/mesh credentials inherited from the shell are dropped, so nothing real can be read or sent;
* SUBPROCESS_ENV is the same isolated environment for the stdio handshake subprocesses.

The setup runs once per process, so every test module in this folder shares one temp home.
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

_MARKER = "AGY_GROKBOT_TEST_HOME"

# Credentials and endpoints a developer shell may carry; none of them may leak into the tests.
_SCRUBBED_ENV = (
    "ANTIGRAVITY_BRIDGE_TOKEN",
    "ANTIGRAVITY_BRIDGE_READ_TOKEN",
    "ANTIGRAVITY_BRIDGE_PRIMARY_URL",
    "ANTIGRAVITY_BRIDGE_SECONDARY_URL",
    "ANTIGRAVITY_BRIDGE_PRIMARY_NODE",
    "ANTIGRAVITY_BRIDGE_GROK_CLI_NODE",
    "AGY_BRIDGE_SKIP_PERMISSIONS",
    "ANTIGRAVITY_BRIDGE_AGENT_APPROVAL",
    "PEER_MESH_TOKEN",
    "OP_SERVICE_ACCOUNT_TOKEN",
    "OP_SERVICE_ACCOUNT_TOKEN_FILE",
)


def _setup() -> Path:
    existing = os.environ.get(_MARKER, "")
    if existing and Path(existing).is_dir():
        return Path(existing)
    home = Path(tempfile.mkdtemp(prefix="grokbot-tests-home-"))
    atexit.register(shutil.rmtree, str(home), True)
    os.environ[_MARKER] = str(home)
    os.environ["HOME"] = str(home)
    os.environ["USERPROFILE"] = str(home)
    os.environ["ANTIGRAVITY_BRIDGE_DIR"] = str(home / ".config" / "antigravity-bridge")
    os.environ["CORTEX_DIR"] = str(home / ".gemini" / "cortex")
    os.environ["PYTHONUTF8"] = "1"
    for key in _SCRUBBED_ENV:
        os.environ.pop(key, None)
    return home


TEST_HOME = _setup()
SUBPROCESS_ENV = dict(os.environ)


def assert_isolated(module_path: str) -> None:
    """Fail loudly if a module resolved its runtime paths outside the temp home."""
    resolved = Path(module_path).resolve()
    if TEST_HOME.resolve() not in resolved.parents:
        raise AssertionError(f"{resolved} is outside the isolated test home {TEST_HOME}")
