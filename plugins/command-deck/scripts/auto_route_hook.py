#!/usr/bin/env python3
"""
Command Deck PreInvocation Auto-Skill Router Hook (v3.0 hardened).
Inspects each new user prompt once per turn (deduplicated per conversationId + prompt hash)
and injects a concise systemMessage pointing the model directly to the matching SKILL.md
whenever natural language matches an enabled auto-routing rule — including skills evicted
from the system prompt's context budget.

Hardened guards (v3.0):
  - Fast-exits (before importing the routing engine) on subagents, run_workflow workers, AGENT_BRIDGE_DEPTH >= 1,
    mid-turn tool loops (invocationNum > 0), and oversized (>2,500 char) or JSON-payload prompts.
  - Strips fenced code blocks, inline backticks, and embedded JSON blocks before matching
    so structured schemas/transcripts never trigger false-positive skill routes.

Never blocks or fails a turn: always emits valid JSON ({} when no route applies).
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path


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
    try:
        if int(os.environ.get("AGENT_BRIDGE_DEPTH", "0") or "0") >= 1:
            return True
    except ValueError:
        pass
    if payload.get("isSubagent") or payload.get("is_subagent"):
        return True
    parent_id = payload.get("parentConversationId") or payload.get("parent_conversation_id")
    if isinstance(parent_id, str) and parent_id.strip():
        return True
    nesting = payload.get("nestingDepth")
    if nesting is None:
        nesting = payload.get("nesting_depth")
    if isinstance(nesting, int) and nesting > 0:
        return True
    agent_name = str(payload.get("agentName") or payload.get("agent_name") or "").strip()
    if agent_name and agent_name.lower() not in ("main", "default", "antigravity"):
        return True
    for key in ("lastUserInput", "last_user_input"):
        if key in payload and isinstance(payload[key], str) and not payload[key].strip():
            return True
    return False


def _emit_nothing() -> int:
    sys.stdout.write("{}\n")
    return 0


def _is_mid_turn(payload: dict) -> bool:
    inv_num = payload.get("invocationNum")
    if inv_num is None:
        inv_num = payload.get("invocation_num")
    return isinstance(inv_num, int) and not isinstance(inv_num, bool) and inv_num > 0


# This hook runs before every model step, and almost all of those are mid-turn or subagent steps.
# Answer them here, before the routing engine is imported (that import is most of the run time).
_PAYLOAD: dict | None = None
if __name__ == "__main__":
    try:
        _PAYLOAD = _read_hook_stdin(timeout_sec=2.0)
    except Exception:
        _PAYLOAD = {}
    if not _PAYLOAD or _is_subagent(_PAYLOAD) or _is_mid_turn(_PAYLOAD):
        raise SystemExit(_emit_nothing())

import hashlib  # noqa: E402
import re  # noqa: E402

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

MAX_AUTOROUTE_PROMPT_CHARS = 2500

# Meta-question guard: avoid auto-firing when the user is hypothetically asking *about*
# what triggers a skill (e.g. "if I say wrap this up, should that run the wrap skill?").
_META_QUESTION_RE = re.compile(
    r"\b(?:if\s+i\s+say|when\s+i\s+say|does\s+saying|would\s+saying|"
    r"should\s+(?:that\s+)?(?:run|trigger|call)\s+the\b|"
    r"can\s+you\s+(?:call|trigger|run)\s+a\s+skill\b|"
    r"auto[- ]?rout(?:e|ing)\s+rule)",
    re.IGNORECASE,
)

# Workflow / automated worker prompt guard (catches run_workflow & detached agy prompts)
_WORKFLOW_PROMPT_RE = re.compile(
    r"(?:^\s*[\{\[]\s*\"|\bWORKFLOW_[A-Z_]+\b|\bYou\s+are\s+(?:an?\s+)?(?:auditor|skeptic|scout|seat|arbiter|verifier|specialist|worker)\b|"
    r"\bAnalyze\s+ONLY\s+the\s+inline\s+JSON\s+payload\b|\bReturn\s+ONLY\s+(?:a\s+)?valid\s+JSON\b|"
    r"\bjson_schema\b|\b\[Wave\s+Handoff\]|\b<SYSTEM_MESSAGE>)",
    re.IGNORECASE,
)

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`[^`\n]{1,320}`")
_JSON_OBJECT_RE = re.compile(r"\{[^{}]{24,}\}", re.DOTALL)


def strip_non_prose_blocks(text: str) -> str:
    """Strip fenced code blocks, inline backticks, and JSON blobs before NL regex matching."""
    if not text:
        return ""
    s = _FENCED_CODE_RE.sub(" ", text)
    s = _INLINE_CODE_RE.sub(" ", s)
    # Iteratively strip inner JSON object literals so nested structured payloads cannot false-match
    for _ in range(3):
        nxt = _JSON_OBJECT_RE.sub(" ", s)
        if nxt == s:
            break
        s = nxt
    s = re.sub(r"\s+", " ", s).strip()
    return s


def should_skip_prompt(clean_prompt: str, payload: dict | None = None) -> bool:
    """Return True when the prompt should bypass NL auto-routing (subagent/workflow/oversized/JSON)."""
    if not clean_prompt:
        return True
    if len(clean_prompt) > MAX_AUTOROUTE_PROMPT_CHARS:
        return True
    # Pure JSON envelope
    stripped = clean_prompt.lstrip()
    if stripped.startswith(("{", "[")) and stripped.rstrip().endswith(("}", "]")):
        try:
            json.loads(stripped)
            return True
        except Exception:
            pass
    if _WORKFLOW_PROMPT_RE.search(clean_prompt[:600]):
        return True
    if payload:
        role = str(payload.get("agentRole") or payload.get("role") or payload.get("workflowId") or "").strip()
        if role:
            return True
        if payload.get("isSubagent") or payload.get("is_subagent"):
            return True
    return False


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
        if len(state) > 120:
            items = list(state.items())[-120:]
            state = dict(items)
        tmp = HOOK_STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
        tmp.replace(HOOK_STATE_FILE)
    except Exception:
        pass


def evaluate_prompt_for_routes(raw_input: str, payload: dict | None = None) -> tuple[str, list[dict], list[dict]]:
    """Pure evaluation helper (used by main() and unit tests)."""
    clean = extract_clean_user_prompt(raw_input)
    if should_skip_prompt(clean, payload=payload):
        return "", [], []
    if _META_QUESTION_RE.search(clean):
        return "", [], []
    prose = strip_non_prose_blocks(clean)
    if not prose or len(prose) < 3:
        return "", [], []

    jit_matches = match_jit_plugins(prose)
    jit_plugin_names = {jm["plugin"] for jm in jit_matches}
    matches = [
        m for m in match_auto_routes(prose)
        if m.get("installed") and m.get("skillPath")
        and not any(f"/plugins/{jp}/" in m["skillPath"].replace("\\", "/") for jp in jit_plugin_names)
    ]
    return prose, matches, jit_matches


def main() -> int:
    try:
        payload = _PAYLOAD if _PAYLOAD is not None else _read_hook_stdin(timeout_sec=2.0)
        # Also checked before the imports above; repeated for callers that import this module.
        if not payload or _is_subagent(payload) or _is_mid_turn(payload):
            return _emit_nothing()

        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or "").strip()
        raw_input = str(payload.get("lastUserInput") or payload.get("last_user_input") or "")
        clean = extract_clean_user_prompt(raw_input)
        if should_skip_prompt(clean, payload=payload):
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

        prose, matches, jit_matches = evaluate_prompt_for_routes(raw_input, payload=payload)
        if not matches and not jit_matches:
            sys.stdout.write("{}\n")
            return 0

        lines = []
        for m in matches:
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
        sys.stdout.flush()
    except Exception:
        sys.stdout.write("{}\n")
        return 0
    # Statistics come after the answer, so a busy database can never cost the user the route.
    if conv_id:
        for m in matches:
            record_autoroute_hit(conv_id, prompt_hash, m["ruleId"], m["skill"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
