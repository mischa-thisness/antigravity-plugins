#!/usr/bin/env python3
"""
OpenClaw / Hermes-Class Telegram <-> Antigravity Sidecar Gateway (Cross-Platform).
Zero external dependencies (Python 3.9+ stdlib + Antigravity's `agentapi` binary).
Enforces strict numeric TELEGRAM_ALLOWED_USER_IDS allowlist for security.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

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


def tg_call(token: str, method: str, payload: dict) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"offset": 0, "chat_conversations": {}}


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


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    allowed_raw = os.environ.get("TELEGRAM_ALLOWED_USER_IDS", "").strip()
    if not token or not allowed_raw:
        sys.stderr.write("Set TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_USER_IDS in sidecar.json env.\n")
        sys.exit(1)

    allowed_ids = {int(x.strip()) for x in allowed_raw.split(",") if x.strip().isdigit()}
    state = load_state()

    while True:
        try:
            res = tg_call(token, "getUpdates", {"offset": state["offset"], "timeout": 30})
            for upd in res.get("result", []):
                state["offset"] = upd["update_id"] + 1
                msg = upd.get("message") or {}
                uid = (msg.get("from") or {}).get("id")
                chat_id = str((msg.get("chat") or {}).get("id", ""))
                text = (msg.get("text") or "").strip()
                if not text or uid not in allowed_ids:
                    save_state(state)
                    continue

                if text == "/new":
                    state["chat_conversations"].pop(chat_id, None)
                    save_state(state)
                    tg_call(token, "sendMessage", {"chat_id": chat_id, "text": "Cleared thread. Next message starts a fresh Antigravity conversation."})
                    continue

                conv_id = state["chat_conversations"].get(chat_id)
                prompt = f"[Inbound via Telegram from authorized principal] {text}"
                if conv_id:
                    proc = _run_agentapi([AGENTAPI, "send-message", conv_id, prompt])
                    reply = f"Routed to active Antigravity conversation {conv_id}." if proc.returncode == 0 else (proc.stderr or proc.stdout).strip()
                else:
                    proc = _run_agentapi([AGENTAPI, "new-conversation", "--title", f"Telegram: {text[:36]}", prompt])
                    out = (proc.stdout or "").strip()
                    if proc.returncode == 0 and out:
                        state["chat_conversations"][chat_id] = out.splitlines()[-1].strip()
                    reply = f"Launched Antigravity task ({out or 'dispatched'}). Open Remote Control or Antigravity App to inspect artifacts."
                save_state(state)
                tg_call(token, "sendMessage", {"chat_id": chat_id, "text": reply[:4000]})
        except Exception as exc:
            sys.stderr.write(f"Gateway loop warning: {exc}\n")
            time.sleep(5)


if __name__ == "__main__":
    main()
