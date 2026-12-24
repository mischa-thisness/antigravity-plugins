#!/usr/bin/env python3
"""
OpenClaw / Hermes-Class Telegram <-> Antigravity Sidecar Gateway (Cross-Platform).
Zero external dependencies (Python 3.9+ stdlib + Antigravity's `agentapi` binary).

Only text the allow-listed user typed themselves in a private chat with the bot is routed:
- the sender (`from.id`) must be in TELEGRAM_ALLOWED_USER_IDS (numeric, comma-separated; an
  empty or unparseable list stops the gateway instead of silently ignoring everyone),
- the chat must be `private` and its id must equal the sender's id (no groups or channels),
- forwarded messages (`forward_origin` and the older `forward_*` fields), automatic forwards and
  messages sent via an inline bot are dropped, since their text was written by someone else.

The bot token comes from TELEGRAM_BOT_TOKEN or, preferably, a file the user writes themselves:
TELEGRAM_BOT_TOKEN_FILE (default ~/.config/telegram-gateway/bot_token). It is never collected
through the agent's chat. This file is kept byte-identical in macos-bridge and windows-bridge
(macos-bridge/tests/test_telegram_gateway.py checks it).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Set, Tuple

IS_WIN = os.name == "nt"


def _resolve_agentapi() -> str:
    env_bin = os.environ.get("AGENTAPI_BIN", "").strip()
    if env_bin:
        return env_bin
    candidates = (
        [
            os.path.expanduser("~/.gemini/antigravity/bin/agentapi.exe"),
            os.path.expanduser("~/AppData/Local/agy/bin/agentapi.exe"),
            shutil.which("agentapi.exe") or "",
            shutil.which("agentapi") or "",
        ]
        if IS_WIN
        else [
            os.path.expanduser("~/.gemini/antigravity/bin/agentapi"),
            os.path.expanduser("~/.local/bin/agentapi"),
            shutil.which("agentapi") or "",
        ]
    )
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    return candidates[0]


AGENTAPI = _resolve_agentapi()
STATE_FILE = Path(os.environ.get("GATEWAY_STATE_FILE", os.path.expanduser("~/.gemini/cortex/telegram_gateway_state.json")))
DEFAULT_TOKEN_FILE = "~/.config/telegram-gateway/bot_token"
# Message fields that mean the text was written by someone other than the sender.
FORWARD_FIELDS = (
    "forward_origin",
    "forward_from",
    "forward_from_chat",
    "forward_from_message_id",
    "forward_sender_name",
    "forward_signature",
    "forward_date",
    "is_automatic_forward",
    "via_bot",
)


def parse_allowed_ids(raw: str) -> Set[int]:
    """Numeric Telegram user ids; ValueError when the list is empty or holds anything else."""
    parts = [x.strip() for x in str(raw or "").split(",") if x.strip()]
    if not parts:
        raise ValueError("TELEGRAM_ALLOWED_USER_IDS is empty")
    bad = [x for x in parts if not x.isdigit()]
    if bad:
        raise ValueError("TELEGRAM_ALLOWED_USER_IDS holds non-numeric entries: " + ", ".join(bad))
    return {int(x) for x in parts}


def load_bot_token(env: Optional[Mapping[str, str]] = None) -> str:
    """TELEGRAM_BOT_TOKEN, else the contents of TELEGRAM_BOT_TOKEN_FILE (default DEFAULT_TOKEN_FILE)."""
    env = os.environ if env is None else env
    token = str(env.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if token:
        return token
    path = Path(os.path.expanduser(str(env.get("TELEGRAM_BOT_TOKEN_FILE") or DEFAULT_TOKEN_FILE)))
    try:
        raw = path.read_bytes()
        # PowerShell's ">" writes UTF-16 and Notepad may add a byte-order mark.
        return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def accept_message(upd: Dict[str, Any], allowed_ids: Set[int]) -> Optional[Tuple[str, int, str]]:
    """(chat_id, user_id, text) for a message the allow-listed user typed in a private chat with
    the bot, else None."""
    msg = upd.get("message")
    if not isinstance(msg, dict):
        return None
    sender = msg.get("from") or {}
    chat = msg.get("chat") or {}
    uid = sender.get("id")
    if not isinstance(uid, int) or isinstance(uid, bool) or uid not in allowed_ids or sender.get("is_bot"):
        return None
    if chat.get("type") != "private" or chat.get("id") != uid:
        return None
    if any(msg.get(field) for field in FORWARD_FIELDS):
        return None
    text = msg.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    return str(uid), uid, text.strip()


def wrap_prompt(uid: int, text: str) -> str:
    return f"[Telegram message typed by allow-listed user {uid} in a private chat with the gateway bot] {text}"


def tg_call(token: str, method: str, payload: dict) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_state() -> dict:
    """The saved state; anything missing or damaged falls back to its empty value."""
    state: dict = {"offset": 0, "chat_conversations": {}}
    try:
        saved = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if isinstance(saved, dict):
        state.update({k: v for k, v in saved.items() if k not in state or isinstance(v, type(state[k]))})
    return state


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _run_agentapi(argv: list[str]) -> subprocess.CompletedProcess:
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "stdin": subprocess.DEVNULL,
        "timeout": 60,
    }
    if IS_WIN:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return subprocess.run(argv, **kwargs)


def dispatch(state: dict, chat_id: str, uid: int, text: str) -> str:
    """Hands one message to Antigravity and returns the reply for the chat, also when that failed."""
    prompt = wrap_prompt(uid, text)
    conv_id = state["chat_conversations"].get(chat_id)
    argv = (
        [AGENTAPI, "send-message", conv_id, prompt]
        if conv_id
        else [AGENTAPI, "new-conversation", "--title", f"Telegram: {text[:36]}", prompt]
    )
    try:
        proc = _run_agentapi(argv)
    except subprocess.TimeoutExpired:
        return "Antigravity did not answer within 60 seconds. The message may still arrive; check before sending it again."
    except OSError as exc:
        return f"Not delivered: could not start agentapi ({exc.strerror or type(exc).__name__})."
    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        return f"Not delivered: {(proc.stderr or '').strip() or out or f'agentapi exited with code {proc.returncode}'}"
    if conv_id:
        return f"Routed to active Antigravity conversation {conv_id}."
    if out:
        state["chat_conversations"][chat_id] = out.splitlines()[-1].strip()
    return f"Launched Antigravity task ({out or 'dispatched'}). Open Remote Control or Antigravity App to inspect artifacts."


def main() -> None:
    token = load_bot_token()
    if not token:
        sys.stderr.write(
            f"No bot token: write it to {DEFAULT_TOKEN_FILE} (or TELEGRAM_BOT_TOKEN_FILE) yourself, or set TELEGRAM_BOT_TOKEN.\n"
        )
        sys.exit(1)
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        # Checked here because urllib puts a malformed URL, token included, into its error text.
        sys.stderr.write("The bot token is malformed (expected digits, a colon, then letters, digits, _ or -).\n")
        sys.exit(1)
    try:
        allowed_ids = parse_allowed_ids(os.environ.get("TELEGRAM_ALLOWED_USER_IDS", ""))
    except ValueError as exc:
        sys.stderr.write(f"{exc}. Set TELEGRAM_ALLOWED_USER_IDS to your numeric Telegram user id in sidecar.json env.\n")
        sys.exit(1)
    state = load_state()

    while True:
        try:
            res = tg_call(token, "getUpdates", {"offset": state["offset"], "timeout": 30})
            for upd in res.get("result", []):
                state["offset"] = upd["update_id"] + 1
                accepted = accept_message(upd, allowed_ids)
                if accepted is None:
                    save_state(state)
                    continue
                chat_id, uid, text = accepted

                if text == "/new":
                    state["chat_conversations"].pop(chat_id, None)
                    save_state(state)
                    tg_call(token, "sendMessage", {"chat_id": chat_id, "text": "Cleared thread. Next message starts a fresh Antigravity conversation."})
                    continue

                save_state(state)  # Before dispatch, so a restart during it does not run the message twice.
                reply = dispatch(state, chat_id, uid, text)
                save_state(state)
                tg_call(token, "sendMessage", {"chat_id": chat_id, "text": reply[:4000]})
        except Exception as exc:
            sys.stderr.write(f"Gateway loop warning: {exc}\n")
            time.sleep(5)


if __name__ == "__main__":
    main()
