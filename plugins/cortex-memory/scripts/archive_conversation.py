#!/usr/bin/env python3
"""
Archive (or unarchive/inspect) the active Antigravity conversation via the local
ConversationService Connect HTTP+JSON API.

Uses the environment variables injected by Antigravity into agent shell turns:
  - ANTIGRAVITY_LS_ADDRESS       (host:port, no scheme)
  - ANTIGRAVITY_CSRF_TOKEN       (per-session CSRF token; never logged)
  - ANTIGRAVITY_CONVERSATION_ID  (current conversation UUID)

Usage:
  python3 archive_conversation.py                # Archive the current conversation
  python3 archive_conversation.py --dry-run      # Inspect current state via GetConversation
  python3 archive_conversation.py --unarchive    # Unarchive the current conversation
  python3 archive_conversation.py --unpin        # Also set pinned=false while archiving
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any


SERVICE_PREFIX = "/product.v1.ConversationService"


def _call_rpc(
    address: str,
    csrf_token: str,
    method: str,
    payload: dict[str, Any],
    timeout: float,
) -> dict[str, Any]:
    url = f"http://{address}{SERVICE_PREFIX}/{method}"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf_token,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw) if raw.strip() else {}


def _emit(obj: dict[str, Any], code: int = 0) -> int:
    print(json.dumps(obj, ensure_ascii=False))
    return code


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Archive or inspect the current Antigravity conversation via ConversationService."
    )
    parser.add_argument(
        "--conversation-id",
        default=None,
        help="Target conversation ID (defaults to ANTIGRAVITY_CONVERSATION_ID).",
    )
    parser.add_argument(
        "--unarchive",
        action="store_true",
        help="Set annotations.archived=false instead of true.",
    )
    parser.add_argument(
        "--unpin",
        action="store_true",
        help="Also set annotations.pinned=false on UpdateConversation.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Call GetConversation without modifying archived state.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="HTTP timeout in seconds (default: 5.0).",
    )
    args = parser.parse_args()

    address = (os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf_token = (os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    conversation_id = (args.conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()

    missing = []
    if not address:
        missing.append("ANTIGRAVITY_LS_ADDRESS")
    if not csrf_token:
        missing.append("ANTIGRAVITY_CSRF_TOKEN")
    if not conversation_id:
        missing.append("ANTIGRAVITY_CONVERSATION_ID")

    if missing:
        return _emit(
            {
                "ok": False,
                "skipped": True,
                "reason": f"ConversationService environment unavailable (missing: {', '.join(missing)})",
            },
            code=2,
        )

    if any(ch in address for ch in (" ", "\r", "\n", "/", "\\")):
        return _emit(
            {
                "ok": False,
                "error": "Invalid ANTIGRAVITY_LS_ADDRESS format.",
            },
            code=1,
        )

    try:
        if args.dry_run:
            data = _call_rpc(
                address,
                csrf_token,
                "GetConversation",
                {"conversationId": conversation_id},
                timeout=args.timeout,
            )
            action = "dry-run"
        else:
            annotations: dict[str, Any] = {"archived": not args.unarchive}
            if args.unpin:
                annotations["pinned"] = False
            data = _call_rpc(
                address,
                csrf_token,
                "UpdateConversation",
                {"conversationId": conversation_id, "annotations": annotations},
                timeout=args.timeout,
            )
            action = "unarchive" if args.unarchive else "archive"
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace").strip()[:300]
        except Exception:
            pass
        hint = (
            "If blocked by terminal sandbox (HTTP 403 / port not allowed), rerun outside sandbox."
            if exc.code == 403
            else "Verify Antigravity language server is running."
        )
        return _emit(
            {
                "ok": False,
                "error": f"HTTP {exc.code}: {err_body or exc.reason}",
                "hint": hint,
            },
            code=1,
        )
    except Exception as exc:
        return _emit(
            {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "hint": "If refused by terminal sandbox, rerun outside sandbox.",
            },
            code=1,
        )

    ann = data.get("annotations") if isinstance(data.get("annotations"), dict) else {}
    state = data.get("state") if isinstance(data.get("state"), dict) else {}
    archived_val = bool(ann.get("archived", False))

    expected_ok = True if args.dry_run else (archived_val == (not args.unarchive))
    return _emit(
        {
            "ok": expected_ok,
            "action": action,
            "conversation_id": str(data.get("id") or conversation_id),
            "archived": archived_val,
            "pinned": bool(ann.get("pinned", False)),
            "title": str(ann.get("title") or state.get("summary") or ""),
            "run_state": str(state.get("runState") or ""),
        },
        code=0 if expected_ok else 1,
    )


if __name__ == "__main__":
    raise SystemExit(main())
