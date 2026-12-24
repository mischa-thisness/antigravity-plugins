#!/usr/bin/env python3
"""
Command Deck v3.1 (#4) — Pre-Diagnosed Self-Healing Triage for Failed `systemd --user` Units.

Pure Python 3.9+ stdlib.
For any failed non-transient Sovereign `systemd --user` unit (e.g. `omni-morning-review.service`):
  1. Reads `journalctl --user -u <unit>` tail + exit metadata, scrubs PII, and hashes the
     normalized error signature (`errorHash`).
  2. Performs instant (<15ms) deterministic signature diagnosis (print_timeout / DEADLINE_EXCEEDED,
     OOMKilled, exit 127 missing binary, exit 203/EXEC, Connection refused, Permission denied, etc.)
     cached by `errorHash` in `~/.config/command-deck/systemd_triage_cache.json` (0600) so it NEVER
     loops on the same failure.
  3. Supports optional 1-per-hash detached `$0` `agy_worker.py` deep read-only diagnosis.
  4. Provides strictly allowlisted 1-click safe remediation (`reset_failed` via `systemctl --user
     reset-failed <unit>` + read-only dry-run verification when applicable).
"""
from __future__ import annotations

import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_worker  # noqa: E402
import command_deck_analytics as analytics_mod  # noqa: E402

TRIAGE_CACHE_PATH = analytics_mod.DATA_DIR / "systemd_triage_cache.json"
TRIAGE_JOB_PATH = analytics_mod.DATA_DIR / "systemd_triage_job.json"
_SAFE_UNIT_RE = re.compile(r"[a-zA-Z0-9_@.][a-zA-Z0-9_@.-]*\.(?:service|timer)\Z")

_SIGNATURES = [
    (
        re.compile(r"(?:print_timeout|DEADLINE_EXCEEDED|timed\s+out|TimeoutStartSec|timeout)", re.IGNORECASE),
        "Execution Timeout / Deadline Exceeded",
        "Unit exceeded its runtime/LLM timeout. If this is omni-morning-review.service, the new v3.0 <15K-token compactor fixes the root cause — click Reset Failed & Dry-Run.",
        "reset_failed",
    ),
    (
        re.compile(r"(?:oom-kill|Out of memory|OOMKilled|status=9/KILL)", re.IGNORECASE),
        "OOM / Memory Cap Reached",
        "Unit hit its cgroup MemoryMax limit. Inspect peak RSS and offload heavy workloads or raise unit MemoryHigh.",
        "reset_failed",
    ),
    (
        re.compile(r"(?:status=203/EXEC|No such file or directory|command not found|status=127)", re.IGNORECASE),
        "Missing Executable or Path Drift",
        "ExecStart target or child binary was not found on PATH. Verify ExecStart symlink under ~/.local/bin.",
        "diagnose_chat",
    ),
    (
        re.compile(r"(?:Connection refused|Network is unreachable|Name or service not known|ECONNREFUSED)", re.IGNORECASE),
        "Upstream Service / Network Unreachable",
        "Dependent local daemon or peer endpoint was offline during run. Safe to clear failed state once upstream is up.",
        "reset_failed",
    ),
    (
        re.compile(r"(?:Permission denied|EACCES|Operation not permitted)", re.IGNORECASE),
        "Permission / File Mode Error",
        "Unit could not read or write a target path. Check 0600/0700 ownership under ~/.config and ~/.local/state.",
        "diagnose_chat",
    ),
]


def _normalize_journal_for_hash(text: str) -> str:
    # Strip timestamps, PIDs, and hex addresses so recurring identical failures share one errorHash
    s = re.sub(r"^[A-Z][a-z]{2}\s+\d+\s+\d{2}:\d{2}:\d{2}\s+\S+\s+", "", text, flags=re.MULTILINE)
    s = re.sub(r"\[\d+\]", "[PID]", s)
    s = re.sub(r"\b\d+(?:\.\d+)?s\b", "<T>s", s)
    return " ".join(s.split())[-600:]


def _read_journal_tail(unit: str, lines: int = 22) -> str:
    if platform.system().lower() != "linux" or not shutil.which("journalctl") or not _SAFE_UNIT_RE.match(unit):
        return ""
    try:
        proc = subprocess.run(
            ["journalctl", "--user", "-u", unit, "-n", str(lines), "--no-pager", "-o", "short"],
            capture_output=True,
            text=True,
            timeout=2.5,
        )
        return agy_worker.scrub_pii((proc.stdout or "").strip())[-1400:]
    except Exception:
        return ""


def _load_cache(cache_path: Optional[Path] = None) -> Dict[str, Any]:
    cp = cache_path or TRIAGE_CACHE_PATH
    if not cp.is_file():
        return {"version": 1, "byHash": {}}
    try:
        raw = json.loads(cp.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("byHash"), dict):
            return raw
    except Exception:
        pass
    return {"version": 1, "byHash": {}}


def _save_cache(data: Dict[str, Any], cache_path: Optional[Path] = None) -> None:
    cp = cache_path or TRIAGE_CACHE_PATH
    # Bound cache to 40 distinct failure hashes
    by_h = data.get("byHash") or {}
    if len(by_h) > 40:
        ordered = sorted(by_h.items(), key=lambda kv: float((kv[1] or {}).get("ts") or 0.0), reverse=True)[:40]
        data["byHash"] = dict(ordered)
    try:
        agy_worker.atomic_write_json(cp, data)
    except Exception:
        pass


def classify_failure_deterministic(
    unit: str,
    journal_tail: str,
    *,
    result: str = "",
    exec_main_status: Optional[int] = None,
    memory_peak_mb: float = 0.0,
) -> Dict[str, Any]:
    """Instant (<5ms) signature-based root-cause diagnosis & safe remediation proposal."""
    haystack = f"{result} status={exec_main_status} {journal_tail}"
    norm = f"{unit}|{result}|{exec_main_status}|{_normalize_journal_for_hash(journal_tail)}"
    err_hash = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]

    cause = "Non-Zero Exit"
    remediation = f"Inspect journalctl --user -u {unit} -n 30 to confirm root cause before resetting."
    safe_action = "reset_failed"

    for rx, c_label, rem_text, act in _SIGNATURES:
        if rx.search(haystack):
            cause = c_label
            remediation = rem_text
            safe_action = act
            break

    if unit == "omni-morning-review.service" and ("timeout" in haystack.lower() or exec_main_status in (1, 124, None)):
        cause = "Auditor Timeout / Pre-Compactor Failure"
        remediation = "v3.0 omni-notes compactor now keeps audits <5K tok. Click Reset & Verify Dry-Run."
        safe_action = "reset_and_dryrun"

    last_err_line = ""
    for ln in reversed(journal_tail.splitlines()):
        s = ln.strip()
        if s and not s.startswith("--"):
            last_err_line = s[:180]
            break

    return {
        "unit": unit,
        "errorHash": err_hash,
        "cause": cause,
        "remediation": remediation,
        "safeAction": safe_action,
        "execMainStatus": exec_main_status,
        "result": result,
        "memoryPeakMb": memory_peak_mb,
        "lastLogLine": last_err_line,
        "ts": time.time(),
    }


def triage_failed_units(
    failed_units: List[Dict[str, Any]],
    *,
    cache_path: Optional[Path] = None,
    journal_fn=None,
    prefer_cache: bool = False,
) -> List[Dict[str, Any]]:
    """Return SHA-256-deduped pre-diagnoses for all real failed Sovereign systemd units."""
    if not failed_units:
        return []
    cache = _load_cache(cache_path)
    by_h = cache.setdefault("byHash", {})
    by_unit_cached: Dict[str, Dict[str, Any]] = {}
    if prefer_cache:
        for entry in by_h.values():
            if isinstance(entry, dict) and entry.get("unit"):
                prev = by_unit_cached.get(entry["unit"])
                if prev is None or float(entry.get("ts") or 0.0) > float(prev.get("ts") or 0.0):
                    by_unit_cached[entry["unit"]] = entry
    dirty = False
    out: List[Dict[str, Any]] = []

    j_reader = journal_fn or _read_journal_tail
    for u in failed_units[:8]:
        uname = str(u.get("name") or "").strip()
        if not uname or uname.startswith("app-"):
            continue
        if prefer_cache and uname in by_unit_cached:
            out.append(by_unit_cached[uname])
            continue
        jtail = j_reader(uname)
        diag = classify_failure_deterministic(
            uname,
            jtail,
            result=str(u.get("result") or ""),
            exec_main_status=u.get("execMainStatus"),
            memory_peak_mb=float(u.get("memoryPeakMb") or 0.0),
        )
        eh = diag["errorHash"]
        if eh in by_h and isinstance(by_h[eh], dict) and by_h[eh].get("deepSummary"):
            diag["deepSummary"] = by_h[eh]["deepSummary"]
            diag["deepCommand"] = by_h[eh].get("deepCommand", "")
        else:
            by_h[eh] = diag
            dirty = True
        out.append(diag)

    if dirty:
        _save_cache(cache, cache_path)
    return out


def diagnose_unit_deep(
    unit: str,
    *,
    force: bool = False,
    model: str = "gemini-helium-high",
    job_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Launch SHA-256-deduped read-only `$0` Gemini diagnosis for one failed systemd unit."""
    u = str(unit or "").strip()
    if not _SAFE_UNIT_RE.match(u):
        return {"ok": False, "error": f"Invalid systemd unit name: {u}"}
    jtail = _read_journal_tail(u, lines=30)
    det = classify_failure_deterministic(u, jtail)
    schema = {
        "type": "object",
        "properties": {
            "unit": {"type": "string"},
            "rootCause": {"type": "string"},
            "safeFixCommand": {"type": "string"},
            "prevention": {"type": "string"},
        },
        "required": ["unit", "rootCause", "safeFixCommand", "prevention"],
    }
    prompt = (
        f"You are an Arch/Omarchy systemd reliability engineer diagnosing failed user unit `{u}`.\n"
        "Analyze the PII-scrubbed journal tail below and return a crisp 1-sentence root cause, "
        "one safe non-destructive verification/fix command, and one prevention measure as strict JSON.\n\n"
        f"DETERMINISTIC_PRECLASS: {json.dumps(det, ensure_ascii=False)}\n"
        f"JOURNAL_TAIL:\n{jtail or '(no journal entries)'}"
    )
    job = agy_worker.start_job(
        f"systemd-triage-{u}",
        prompt=prompt,
        schema=schema,
        job_path=job_path or TRIAGE_JOB_PATH,
        model=model,
        effort="high",
        timeout_s=120,
        force=force,
    )
    return {"ok": bool(job.get("ok", True)), "unit": u, "errorHash": det["errorHash"], "deterministic": det, "job": job}


def safe_remediate_unit(unit: str, *, mode: str = "reset_failed") -> Dict[str, Any]:
    """Execute strictly allowlisted safe remediation (`reset-failed` + optional read-only dry-run)."""
    u = str(unit or "").strip()
    if not _SAFE_UNIT_RE.match(u):
        return {"ok": False, "error": f"Refused unsafe unit name: '{u}'"}
    if platform.system().lower() != "linux" or not shutil.which("systemctl"):
        return {"ok": False, "error": "systemctl unavailable on this OS"}

    try:
        proc = subprocess.run(
            ["systemctl", "--user", "reset-failed", u],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception as exc:
        return {"ok": False, "unit": u, "error": str(exc)}

    out: Dict[str, Any] = {
        "ok": proc.returncode == 0,
        "unit": u,
        "action": "reset-failed",
        "stderr": (proc.stderr or "").strip()[:200],
    }

    # For omni-morning-review.service, also run read-only `omni-notes train --dry-run` to confirm <15K compactor
    if proc.returncode == 0 and mode == "reset_and_dryrun" and u == "omni-morning-review.service":
        omni_notes = shutil.which("omni-notes") or str(Path.home() / ".local" / "bin" / "omni-notes")
        if Path(omni_notes).is_file():
            try:
                dr = subprocess.run(
                    [omni_notes, "train", "--dry-run"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if dr.returncode == 0 and (dr.stdout or "").strip():
                    out["dryRun"] = json.loads(dr.stdout)
            except Exception as exc:
                out["dryRunError"] = str(exc)[:160]
    return out
