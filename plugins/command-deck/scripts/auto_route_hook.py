#!/usr/bin/env python3
"""
Command Deck PreInvocation Auto-Skill Router Hook.
Inspects each new user prompt once per turn (deduplicated per conversationId + prompt hash)
and injects a concise systemMessage pointing the model directly to the matching SKILL.md
whenever natural language matches an enabled auto-routing rule — including skills evicted
from the system prompt's context budget.

Never blocks or fails a turn: always emits valid JSON ({} when no route applies).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from command_deck_analytics import (  # noqa: E402
    DATA_DIR,
    HOOK_STATE_FILE,
    extract_clean_user_prompt,
    match_auto_routes,
    record_autoroute_hit,
)
from jit_plugins import (  # noqa: E402
    format_jit_instructions,
    match_jit_plugins,
)

# Meta-question guard: avoid auto-firing when the user is hypothetically asking *about*
# what triggers a skill (e.g. "if I say wrap this up, should that run the wrap skill?").
_META_QUESTION_RE = re.compile(
    r"\b(?:if\s+i\s+say|when\s+i\s+say|does\s+saying|would\s+saying|"
    r"should\s+(?:that\s+)?(?:run|trigger|call)\s+the\b|"
    r"can\s+you\s+(?:call|trigger|run)\s+a\s+skill\b|"
    r"auto[- ]?rout(?:e|ing)\s+rule)",
    re.IGNORECASE,
)


def _load_state() -> dict:
    try:
        if HOOK_STATE_FILE.is_file():
            data = json.loads(HOOK_STATE_FILE.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_state(state: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        # Keep only the 120 most recent conversation hashes so the file stays tiny
        if len(state) > 120:
            items = list(state.items())[-120:]
            state = dict(items)
        tmp = HOOK_STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
        tmp.replace(HOOK_STATE_FILE)
    except Exception:
        pass


def _read_hook_stdin(timeout_sec: float = 2.0) -> dict:
    """Windows-safe non-blocking incremental JSON stdin reader (prevents EOF pipe hangs)."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
    except Exception:
        pass
    box = {"parsed": None, "raw": ""}
    done = threading.Event()
    dec = json.JSONDecoder()

    def _reader() -> None:
        buf = bytearray()
        stream = getattr(sys.stdin, "buffer", None)
        fd = None
        try:
            if stream is not None:
                fd = stream.fileno()
        except Exception:
            fd = None
        try:
            while True:
                if fd is not None:
                    try:
                        chunk = os.read(fd, 65536)
                    except Exception:
                        chunk = stream.read() if stream is not None else b""
                elif stream is not None:
                    chunk = stream.read()
                else:
                    txt = sys.stdin.read()
                    chunk = txt.encode("utf-8", errors="replace") if txt else b""
                if not chunk:
                    break
                buf.extend(chunk)
                text = buf.decode("utf-8", errors="replace").strip()
                box["raw"] = text
                if text:
                    try:
                        obj, idx = dec.raw_decode(text)
                        if not text[idx:].strip():
                            box["parsed"] = obj
                            done.set()
                            return
                    except json.JSONDecodeError:
                        pass
                if fd is None:
                    break
        except Exception:
            pass
        finally:
            text = buf.decode("utf-8", errors="replace").strip()
            if box["parsed"] is None and text:
                try:
                    box["parsed"] = json.loads(text)
                except Exception:
                    pass
            done.set()

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    done.wait(timeout=max(0.05, timeout_sec))
    return box["parsed"] if isinstance(box["parsed"], dict) else {}


def _is_subagent(payload: dict) -> bool:
    parent_id = payload.get("parentConversationId") or payload.get("parent_conversation_id")
    if isinstance(parent_id, str) and parent_id.strip():
        return True
    for key in ("lastUserInput", "last_user_input"):
        if key in payload and isinstance(payload[key], str) and not payload[key].strip():
            return True
    return False


def main() -> int:
    try:
        payload = _read_hook_stdin(timeout_sec=2.0)
        if not payload:
            sys.stdout.write("{}\n")
            return 0

        # Fast-exit (<5ms) on subagents and mid-turn tool loops before touching disk state
        if _is_subagent(payload):
            sys.stdout.write("{}\n")
            return 0
        inv_num = payload.get("invocationNum")
        if inv_num is None:
            inv_num = payload.get("invocation_num")
        if isinstance(inv_num, int) and not isinstance(inv_num, bool) and inv_num > 0:
            sys.stdout.write("{}\n")
            return 0

        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "").strip()
        raw_input = str(payload.get("lastUserInput") or payload.get("last_user_input") or "")
        clean = extract_clean_user_prompt(raw_input)
        if not clean:
            sys.stdout.write("{}\n")
            return 0

        prompt_hash = hashlib.sha256(clean.encode("utf-8", errors="ignore")).hexdigest()[:16]

        # Only evaluate once per unique user message per conversation (never repeat on step 2..N)
        if conv_id:
            state = _load_state()
            if state.get(conv_id) == prompt_hash:
                sys.stdout.write("{}\n")
                return 0
            state[conv_id] = prompt_hash
            _save_state(state)

        if _META_QUESTION_RE.search(clean):
            sys.stdout.write("{}\n")
            return 0

        jit_matches = match_jit_plugins(clean)
        jit_plugin_names = {jm["plugin"] for jm in jit_matches}
        matches = [
            m for m in match_auto_routes(clean)
            if m.get("installed") and m.get("skillPath")
            and not any(f"/plugins/{jp}/" in m["skillPath"].replace("\\", "/") for jp in jit_plugin_names)
        ]
        if not matches and not jit_matches:
            sys.stdout.write("{}\n")
            return 0

        lines = []
        for m in matches:
            if conv_id:
                record_autoroute_hit(conv_id, prompt_hash, m["ruleId"], m["skill"])
            lines.append(
                f'[Command Deck Auto-Router] Natural-language match for skill "{m["skill"]}" '
                f'(rule: {m["ruleId"]}, SKILL.md: {m["skillPath"]}). '
                f'Read that SKILL.md and execute its workflow automatically — the user does not need to type /{m["skill"]}. '
                f'(Ignore only if the user is merely discussing the skill rather than requesting its action.)'
            )
        if jit_matches:
            lines.extend(format_jit_instructions(jit_matches, conv_id=conv_id))

        out = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": "\n".join(lines),
                    }
                }
            ]
        }
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        return 0
    except Exception:
        sys.stdout.write("{}\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
