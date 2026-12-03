#!/usr/bin/env python3
"""
Transcript & Markdown Artifact scanner for the Nightly Cortex Digest automation.
1. Auto-discovers and indexes top-level Markdown reports/audits/blueprints in
   ~/.gemini/antigravity/brain/<conv>/*.md into Cortex FTS5 and mirrors them to
   ~/Documents/Antigravity-Reports/<host>/.
2. Lists recent Antigravity conversations modified within the last N hours that have not yet
   been digested (or have grown materially since last digest), returning compact excerpts.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
from private_files import private_dir, write_private_bytes  # noqa: E402

SECRET_RE = re.compile(
    r"(?:ops_eyJ[A-Za-z0-9_\-]{20,}|ops_[A-Za-z0-9_\-]{16,}|"
    r"sk-proj-[A-Za-z0-9_\-]{20,}|sk-ant-[A-Za-z0-9_\-]{20,}|sk-[A-Za-z0-9_\-]{16,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9\-]{10,}|"
    r"4/0[A-Za-z0-9_\-]{20,}|ya29\.[A-Za-z0-9._\-]{20,}|AIza[0-9A-Za-z_\-]{20,}|"
    r"Bearer\s+[A-Za-z0-9._\-]{16,}|fmu1-[A-Za-z0-9_\-]{10,}|"
    r"tskey-[A-Za-z0-9_\-]{10,}|tvly-[A-Za-z0-9_\-]{15,}|aas_et/[A-Za-z0-9_\-]{10,}|"
    r"BEGIN (?:OPENSSH|RSA|EC|PRIVATE) PRIVATE KEY)"
)


def redact_secrets(text: str) -> str:
    return SECRET_RE.sub("[REDACTED_SECRET]", text)


def validate_cid(cid: str, brain_dir: Path) -> Path:
    c = (cid or "").strip()
    if not c or Path(c).is_absolute() or ".." in c or "/" in c or "\\" in c or "\x00" in c:
        raise ValueError(f"Invalid conversation_id: {cid}")
    brain_resolved = brain_dir.resolve()
    target = (brain_dir / c / ".system_generated" / "logs" / "transcript.jsonl").resolve()
    try:
        target.relative_to(brain_resolved)
    except ValueError:
        raise ValueError(f"Invalid conversation_id (outside brain dir): {cid}")
    return target


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))
BRAIN_DIR = Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR", os.path.expanduser("~/.gemini/antigravity/brain")))
STATE_FILE = CORTEX_DIR / "digest_state.json"


def load_state() -> Dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"digested": {}}


def save_state(state: Dict[str, Any]) -> None:
    private_dir(CORTEX_DIR)
    write_private_bytes(STATE_FILE, json.dumps(state, indent=2).encode("utf-8"))


def summarize_transcript(path: Path) -> Dict[str, Any]:
    conv_id = path.parent.parent.parent.name
    st = path.stat()
    user_msgs: List[str] = []
    final_replies: List[str] = []
    total_lines = 0

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            total_lines += 1
            try:
                obj = json.loads(line)
            except Exception:
                continue
            t = obj.get("type", "")
            content = str(obj.get("content") or "").strip()
            if not content:
                continue
            if t == "USER_INPUT":
                clean = content.replace("<USER_REQUEST>", "").replace("</USER_REQUEST>", "").split("<ADDITIONAL_METADATA>")[0].strip()
                if clean:
                    user_msgs.append(redact_secrets(clean)[:260])
            elif t == "PLANNER_RESPONSE" and not obj.get("tool_calls"):
                final_replies.append(redact_secrets(content)[:500])

    # Include any top-level .md artifacts produced in this conversation
    conv_dir = path.parent.parent.parent
    md_artifacts = [f.name for f in sorted(conv_dir.glob("*.md")) if f.is_file()]

    return {
        "conversation_id": conv_id,
        "mtime": st.st_mtime,
        "size_bytes": st.st_size,
        "steps": total_lines,
        "artifacts": md_artifacts,
        "user_requests": user_msgs[-8:],
        "final_responses": final_replies[-3:],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Scan recent Antigravity transcripts & Markdown reports for Cortex digesting")
    parser.add_argument("--hours", type=float, default=36.0, help="Lookback window in hours")
    parser.add_argument("--limit", type=int, default=12, help="Max conversations to return")
    parser.add_argument("--mark-digested", nargs="+", metavar="CONV_ID", help="Mark conversation ID(s) as digested")
    parser.add_argument("--no-index-artifacts", action="store_true", help="Skip automatic Markdown report indexing & mirroring")
    parser.add_argument("--sync-mirrors", action="store_true", help="Also bidirectionally sync Antigravity-Reports mirrors across mesh peers")
    args = parser.parse_args()

    state = load_state()
    digested: Dict[str, Any] = state.setdefault("digested", {})

    if args.mark_digested:
        marked: List[str] = []
        for cid in args.mark_digested:
            tp = validate_cid(cid, BRAIN_DIR)
            clean_cid = cid.strip()
            size = tp.stat().st_size if tp.exists() else 0
            digested[clean_cid] = {"digested_at": time.time(), "size_bytes": size}
            marked.append(clean_cid)
        save_state(state)
        print(json.dumps({"ok": True, "marked": marked}, indent=2))
        return 0

    artifacts_report: Dict[str, Any] = {"skipped": True}
    if not args.no_index_artifacts:
        try:
            import cortex_artifacts
            if args.sync_mirrors:
                artifacts_report = cortex_artifacts.sync_mirrors_with_peers(cortex_dir=CORTEX_DIR)
            else:
                res = cortex_artifacts.scan_local_brain(
                    cortex_dir=CORTEX_DIR,
                    brain_dir=BRAIN_DIR,
                    mirror_dir=cortex_artifacts.DEFAULT_MIRROR_DIR,
                )
                res.pop("manifest", None)
                artifacts_report = res
        except Exception as exc:
            artifacts_report = {"ok": False, "error": str(exc)}

    cutoff = time.time() - (args.hours * 3600.0)
    candidates: List[Dict[str, Any]] = []
    if BRAIN_DIR.exists():
        paths = sorted(
            BRAIN_DIR.glob("*/.system_generated/logs/transcript.jsonl"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for p in paths:
            st = p.stat()
            if st.st_mtime < cutoff:
                continue
            cid = p.parent.parent.parent.name
            prev = digested.get(cid)
            if prev and (st.st_size - int(prev.get("size_bytes", 0))) < 4096:
                continue
            item = summarize_transcript(p)
            if item["steps"] >= 4 and item["user_requests"]:
                candidates.append(item)
            if len(candidates) >= args.limit:
                break

    print(
        json.dumps(
            {
                "pending_count": len(candidates),
                "lookback_hours": args.hours,
                "artifacts_indexed": artifacts_report,
                "conversations": candidates,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
