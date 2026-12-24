#!/usr/bin/env python3
"""
Command Deck v3.0 — Hex Annotate Studio Backend (pure Python 3.9+ stdlib).

Indexes local `.hexannotation` bundles (`~/.local/share/hex/annotations/*.hexannotation`),
surfaces thumbnails (base64 data URIs for SEP-1865 CSP compliance), extracts dual-track
mark timelines + routing decisions, and wraps read-only `hex annotate route <target>`.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_worker  # noqa: E402
import command_deck_analytics as analytics_mod  # noqa: E402

HEX_COMPILE_JOB_PATH = analytics_mod.DATA_DIR / "hex_compile_job.json"


def default_annotations_dir() -> Path:
    return Path.home() / ".local" / "share" / "hex" / "annotations"


def _encode_thumbnail_uri(bundle_dir: Path, contact_name: str = "") -> str:
    candidates: List[Path] = []
    if contact_name:
        candidates.append(bundle_dir / contact_name)
    candidates.extend([
        bundle_dir / "contact-sheet.webp",
        bundle_dir / "contact-sheet.png",
        bundle_dir / "contact-sheet.jpg",
    ])
    for fp in candidates:
        if fp.is_file():
            try:
                raw = fp.read_bytes()
                if len(raw) > 120_000:
                    continue
                ext = fp.suffix.lower()
                mime = "image/webp" if ext == ".webp" else ("image/jpeg" if ext in (".jpg", ".jpeg") else "image/png")
                return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
            except OSError:
                continue
    return ""


def _parse_bundle(bundle_dir: Path, *, include_full_summary: bool = False) -> Dict[str, Any]:
    ann_path = bundle_dir / "annotation.json"
    route_path = bundle_dir / "routing.json"
    sum_path = bundle_dir / "summary.md"

    ann_inner: Dict[str, Any] = {}
    if ann_path.is_file():
        try:
            raw = json.loads(ann_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict):
                ann_inner = raw.get("annotation") if isinstance(raw.get("annotation"), dict) else raw
        except Exception:
            ann_inner = {}

    routing: Dict[str, Any] = {}
    if route_path.is_file():
        try:
            r = json.loads(route_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(r, dict):
                routing = r
        except Exception:
            routing = {}

    summary_md = ""
    if sum_path.is_file():
        try:
            summary_md = sum_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            summary_md = ""

    raw_marks = ann_inner.get("marks") if isinstance(ann_inner.get("marks"), list) else []
    marks: List[Dict[str, Any]] = []
    for idx, m in enumerate(raw_marks):
        if not isinstance(m, dict):
            continue
        t0_ms = float(m.get("t0") or 0.0)
        t1_ms = float(m.get("t1") or t0_ms)
        marks.append({
            "id": str(m.get("id") or f"m{idx + 1}"),
            "kind": str(m.get("shape") or m.get("kind") or "mark"),
            "time_s": round(t0_ms / 1000.0, 2) if t0_ms > 50 else round(t0_ms, 2),
            "end_s": round(t1_ms / 1000.0, 2) if t1_ms > 50 else round(t1_ms, 2),
            "description": str(m.get("description") or "")[:160],
            "frame": str(m.get("frame") or ""),
        })

    transcript = ann_inner.get("transcript")
    word_count = 0
    if isinstance(transcript, dict):
        txt = str(transcript.get("text") or "")
        word_count = len(txt.split()) if txt else len(transcript.get("words") or [])
    elif isinstance(transcript, list):
        word_count = len(transcript)
    elif summary_md:
        # Fallback word count from quoted narration in summary.md
        quotes = re.findall(r'[“"]([^”"]+)[”"]', summary_md)
        word_count = sum(len(q.split()) for q in quotes)

    target_obj = ann_inner.get("target") if isinstance(ann_inner.get("target"), dict) else {}
    app_name = str(target_obj.get("app") or target_obj.get("title") or target_obj.get("kind") or "Display")

    summary_lines = [ln.strip() for ln in summary_md.splitlines() if ln.strip() and not ln.startswith("[hex-annotate")]
    excerpt = " ".join(summary_lines)[:200]

    cap_id = str(ann_inner.get("id") or bundle_dir.stem)
    out: Dict[str, Any] = {
        "id": cap_id,
        "bundleName": bundle_dir.name,
        "bundlePath": str(bundle_dir),
        "createdAtMs": int(ann_inner.get("createdAtMs") or 0),
        "durationMs": int(ann_inner.get("durationMs") or 0),
        "app": app_name,
        "markCount": len(marks),
        "strokeCount": len(ann_inner.get("strokes") or []),
        "wordCount": word_count,
        "marks": marks,
        "routingDecision": (routing.get("decision") or {}) if isinstance(routing, dict) else {},
        "summaryExcerpt": excerpt,
        "thumbnailDataUri": _encode_thumbnail_uri(bundle_dir, str(ann_inner.get("contactSheet") or "")),
    }
    if include_full_summary:
        out["summary"] = summary_md[:4000]
        out["routing"] = routing
    return out


def build_hex_annotate_studio(annotations_dir: Optional[Path] = None, *, max_captures: int = 16) -> Dict[str, Any]:
    root = annotations_dir or default_annotations_dir()
    captures: List[Dict[str, Any]] = []
    if root.is_dir():
        bundles = [p for p in root.iterdir() if p.is_dir() and p.name.endswith(".hexannotation")]
        bundles.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for bdir in bundles[:max_captures]:
            captures.append(_parse_bundle(bdir, include_full_summary=False))

    return {
        "annotationsDir": str(root),
        "captureCount": len(captures),
        "captures": captures,
        "hexBinAvailable": bool(shutil.which("hex")),
        "compileJob": agy_worker.read_job(HEX_COMPILE_JOB_PATH),
        "q12Bindings": [
            {"key": "□ (F14 / code:192)", "action": "hex annotate toggle", "label": "Start / Stop Capture"},
            {"key": "ALT + □", "action": "hex annotate draw", "label": "Toggle Red Pen"},
            {"key": "SHIFT + □", "action": "omarchy-capture-text", "label": "OCR Region to Clipboard"},
        ],
    }


def inspect_capture(capture_id: str, annotations_dir: Optional[Path] = None) -> Dict[str, Any]:
    cid = re.sub(r"[^a-zA-Z0-9_.-]", "", str(capture_id or "").strip())
    if not cid:
        raise ValueError("capture_id is required")
    root = annotations_dir or default_annotations_dir()
    if not root.is_dir():
        raise ValueError(f"Annotations directory not found: {root}")
    for bdir in root.iterdir():
        if not bdir.is_dir() or not bdir.name.endswith(".hexannotation"):
            continue
        if bdir.stem == cid or bdir.name == cid:
            return _parse_bundle(bdir, include_full_summary=True)
    raise ValueError(f"Hex Annotate capture not found: {cid}")


def debug_annotate_route(target: str) -> Dict[str, Any]:
    """Read-only wrapper around `hex annotate route <target>` (sends nothing)."""
    t = str(target or "").strip()
    if not t:
        return {"ok": False, "error": "target (capture ID or URL) is required"}
    hbin = shutil.which("hex")
    if not hbin:
        return {"ok": False, "target": t, "error": "hex CLI not installed on PATH"}
    try:
        proc = subprocess.run(
            [hbin, "annotate", "route", t],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=10,
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        parsed: Any = out
        if out.startswith("{") or out.startswith("["):
            try:
                parsed = json.loads(out)
            except Exception:
                pass
        return {
            "ok": proc.returncode == 0,
            "target": t,
            "returncode": proc.returncode,
            "result": parsed if out else err,
        }
    except Exception as exc:
        return {"ok": False, "target": t, "error": str(exc)}


def classify_capture_deterministic(detail: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministically pre-classify a .hexannotation capture into ui_bug | workflow_tweak | teach_routine."""
    txt = f"{detail.get('summary') or ''} {detail.get('summaryExcerpt') or ''}".lower()
    marks = detail.get("marks") or []
    cap_id = str(detail.get("id") or "")
    bpath = str(detail.get("bundlePath") or cap_id)

    if any(k in txt for k in ("every time", "routine", "repeat", "automate", "workflow", "steps to")):
        cat = "teach_routine"
        artifact = {
            "kind": "cortex_routine_draft",
            "name": f"routine-{cap_id[:12]}",
            "trigger": "Spoken or scheduled capture replay",
            "steps": [f"Inspect marked region {m['id']} ({m.get('description', '')})" for m in marks[:5]] or ["Replay narrated workflow"],
        }
        chat_prompt = f"[hex-annotate {bpath}] Extract a reusable parameterized Cortex /routine from this capture and save it to Routines Registry."
    elif any(k in txt for k in ("shortcut", "hotkey", "binding", "hyprland", "mouse", "keychron", "omni", "command deck", "customize")):
        cat = "workflow_tweak"
        artifact = {
            "kind": "workflow_tweak_spec",
            "target": "Command Deck / Hyprland / Omni config",
            "markedRegions": [m.get("description") for m in marks[:5]],
        }
        chat_prompt = f"[hex-annotate {bpath}] Inspect the marked regions and implement the requested UI/workflow customization cleanly."
    else:
        cat = "ui_bug"
        artifact = {
            "kind": "ui_bug_repro",
            "app": detail.get("app") or "Display",
            "marksCount": len(marks),
            "assertions": [f"Verify marked region {m['id']} ({m.get('description', '')}) renders cleanly with zero layout overflow" for m in marks[:5]],
        }
        chat_prompt = f"[hex-annotate {bpath}] Inspect contact-sheet.webp and frames/, diagnose the marked UI defect, fix it, and verify visually via Chrome :9223."

    return {
        "category": cat,
        "captureId": cap_id,
        "title": f"{cat.replace('_', ' ').title()}: {cap_id[:18]}",
        "markCount": len(marks),
        "artifact": artifact,
        "sendToChatPrompt": chat_prompt,
    }


def compile_capture_action(
    capture_id: str,
    *,
    mode: str = "auto",
    launch_gemini: bool = True,
    annotations_dir: Optional[Path] = None,
    job_path: Optional[Path] = None,
    model: str = "gemini-helium-high",
    force: bool = False,
) -> Dict[str, Any]:
    """Wave v3.1 (#6): Compile a .hexannotation bundle into a structured Bug / Workflow Tweak / Cortex Routine spec."""
    detail = inspect_capture(capture_id, annotations_dir=annotations_dir)
    pre = classify_capture_deterministic(detail)
    if mode in ("ui_bug", "workflow_tweak", "teach_routine"):
        pre["category"] = mode

    if not launch_gemini:
        return {"ok": True, "captureId": detail["id"], "compiled": pre}

    bdir = Path(str(detail.get("bundlePath") or ""))
    contact_sheet = next((str(bdir / nm) for nm in ("contact-sheet.webp", "contact-sheet.png") if (bdir / nm).is_file()), "")
    schema = {
        "type": "object",
        "properties": {
            "category": {"type": "string", "enum": ["ui_bug", "workflow_tweak", "teach_routine"]},
            "title": {"type": "string"},
            "summary": {"type": "string"},
            "targetHint": {"type": "string"},
            "artifactCode": {"type": "string"},
            "sendToChatPrompt": {"type": "string"},
        },
        "required": ["category", "title", "summary", "targetHint", "artifactCode", "sendToChatPrompt"],
    }
    prompt = (
        "You are Antigravity's Multimodal Hex Annotate Action Compiler.\n"
        "Review the screen+voice+red-ink capture metadata below (and inspect the contact-sheet image path if readable in plan mode).\n"
        "Classify the capture into `ui_bug` (produce a CDP/Playwright visual assertion), `workflow_tweak` (produce a Hyprland/Omni/Command config patch spec), "
        "or `teach_routine` (produce a parameterized Cortex /routine YAML spec). Return strict JSON matching the schema.\n\n"
        f"CAPTURE_META:\n{json.dumps({'id': detail['id'], 'app': detail['app'], 'marks': detail['marks'][:8], 'summary': agy_worker.scrub_pii(detail.get('summary') or '')[:1200], 'contactSheetPath': contact_sheet, 'hintMode': mode}, ensure_ascii=False)}"
    )
    job = agy_worker.start_job(
        f"hex-compile-{detail['id'][:16]}",
        prompt=prompt,
        schema=schema,
        job_path=job_path or HEX_COMPILE_JOB_PATH,
        model=model,
        effort="high",
        timeout_s=180,
        force=force,
    )
    return {"ok": bool(job.get("ok", True)), "captureId": detail["id"], "compiled": pre, "compileJob": job}
