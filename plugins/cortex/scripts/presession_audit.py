#!/usr/bin/env python3
"""
Cortex 2.0 Pre-Session, Hook, Constitution & Sidecar Audit (Cross-Platform macOS + Windows).

Strictly read-only by default (never mutates SOUL.md, USER.md, Tier-0 memories, or hooks).
Pass --prune-safe to clean only low-risk hygiene (stale .recall_state files >7d old).
Outputs structured JSON telemetry designed for weekly-evolve-synthesis and on-demand audits.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import sqlite3
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_runtime

HOME = Path.home()
GEMINI_DIR = HOME / ".gemini"
CONFIG_DIR = GEMINI_DIR / "config"
PLUGINS_DIR = CONFIG_DIR / "plugins"
SIDECARS_DIR = CONFIG_DIR / "sidecars"
CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", str(GEMINI_DIR / "cortex")))

RETIRED_TOKENS = (
    "agency-engine",
    "tailscale-admin",
    "privacy-counsel",
    "pulse-intelligence",
    "peer-mesh_mesh",
    "colab-cloud-hub",
    "Tasker/Termux",
    "HEARTBEAT.md",
    "Beeper Desktop",
    "beeper-bridge",
    "built-in browser over personal chrome",
)
DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
MCP_GRANT_RE = re.compile(r"mcp\(([a-zA-Z0-9_-]+)/([a-zA-Z0-9_-]+)\)")


def _sha256(txt: str) -> str:
    return hashlib.sha256(txt.encode("utf-8", errors="replace")).hexdigest()[:16]


def _is_plugin_enabled(name: str, cfg: Dict[str, Any]) -> bool:
    entry = (cfg.get("plugins") or {}).get(name)
    if entry is None:
        return True
    return entry.get("enabled", True) is not False


_CONDITIONAL_RULE_RE = re.compile(
    r"^---\s*\n[\s\S]*?(?:trigger:\s*(?:model_decision|glob|manual)|alwaysApply:\s*false|globs:)[\s\S]*?\n---",
    re.IGNORECASE,
)


def _audit_plugin_rules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    rules: List[Dict[str, Any]] = []
    conditional_rules: List[Dict[str, Any]] = []
    total_chars = 0
    flags: List[str] = []
    if PLUGINS_DIR.is_dir():
        for pdir in sorted(PLUGINS_DIR.iterdir()):
            if not pdir.is_dir() or not _is_plugin_enabled(pdir.name, cfg):
                continue
            rdir = pdir / "rules"
            if not rdir.is_dir():
                continue
            for rf in sorted(rdir.glob("*.md")):
                txt = rf.read_text(encoding="utf-8", errors="replace")
                chars = len(txt)
                tok = chars // 4
                if _CONDITIONAL_RULE_RE.match(txt.lstrip()):
                    conditional_rules.append({"plugin": pdir.name, "file": rf.name, "chars": chars, "est_tokens": tok})
                    continue
                total_chars += chars
                rules.append({"plugin": pdir.name, "file": rf.name, "chars": chars, "est_tokens": tok})
                if tok > 400:
                    flags.append(f"Rule {pdir.name}/{rf.name} exceeds 400 tok ({tok} tok)")
    total_tok = total_chars // 4
    rules_cap = max(2800, min(3200, len(rules) * 260))
    if total_tok > rules_cap:
        flags.append(f"Total enabled plugin rules exceed {rules_cap} tok ({total_tok} tok)")
    return {
        "total_chars": total_chars,
        "total_est_tokens": total_tok,
        "count": len(rules),
        "conditional_count": len(conditional_rules),
        "rules": rules,
        "conditional_rules": conditional_rules,
        "flags": flags,
    }


def _load_cortex_settings() -> Dict[str, Any]:
    return cortex_runtime.load_settings(CORTEX_DIR)


def _audit_profile_docs(settings: Dict[str, Any]) -> Dict[str, Any]:
    docs: Dict[str, Any] = {}
    flags: List[str] = []
    caps = {
        "SOUL.md": int(settings.get("inject_soul_chars", 1800)),
        "USER.md": int(settings.get("inject_user_chars", 2500)),
    }
    floors = {
        "SOUL.md": int(settings.get("min_soul_chars", 600)),
        "USER.md": int(settings.get("min_user_chars", 800)),
    }
    for name, cap in caps.items():
        p = CORTEX_DIR / name
        floor = floors[name]
        if not p.is_file():
            docs[name] = {"exists": False}
            flags.append(f"Missing constitutional doc: {name}")
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        chars = len(cortex_runtime.canonical_lf_text(txt).strip())
        _, will_trim, omitted = cortex_runtime.trim_head_tail_75_25(txt, cap, doc_name=name)
        pct_full = round((chars / max(1, cap)) * 100.0, 1)
        stale_hits = [tok for tok in RETIRED_TOKENS if tok.lower() in txt.lower()]
        docs[name] = {
            "exists": True,
            "chars": chars,
            "est_tokens": chars // 4,
            "min_floor": floor,
            "cap": cap,
            "pct_full": pct_full,
            "will_trim": will_trim,
            "omitted_if_trimmed": omitted,
            "etag": cortex_runtime.compute_etag(txt),
            "sha256": _sha256(txt.replace("\r\n", "\n")),
            "stale_refs": stale_hits,
        }
        if chars < floor:
            flags.append(f"{name} below min floor ({chars}/{floor} chars) — possible test wipe or truncation!")
        if chars > cap:
            flags.append(f"{name} exceeds cap ({chars}/{cap} chars — 75/25 head+tail trim active)")
        elif pct_full >= 90.0:
            flags.append(f"{name} near cap ({chars}/{cap} chars, {pct_full}%)")
        if stale_hits:
            flags.append(f"{name} contains stale/retired references: {', '.join(stale_hits)}")
    if (CORTEX_DIR / "HEARTBEAT.md").exists():
        flags.append("Retired HEARTBEAT.md reappeared in ~/.gemini/cortex/")
    return {
        "docs": docs,
        "session_boot_max_chars": int(settings.get("session_boot_max_chars", 12000)),
        "flags": flags,
    }


def _audit_cortex_db(prune_safe: bool, tier0_cap: int = 5) -> Dict[str, Any]:
    db_path = CORTEX_DIR / "cortex.db"
    flags: List[str] = []
    if not db_path.is_file():
        return {"exists": False, "flags": ["cortex.db not found"]}

    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    try:
        expiry_sql = "AND (valid_until IS NULL OR valid_until = '' OR date(valid_until) >= date('now'))"
        tier0_raw = conn.execute(
            f"""SELECT id, category, memory_tier, pinned, title, content, length(content) AS clen
                FROM memories
                WHERE superseded_by IS NULL {expiry_sql}
                  AND memory_tier = 'core'
                ORDER BY importance DESC, id ASC"""
        ).fetchall()
        expired_working = conn.execute(
            "SELECT id, title, valid_until FROM memories WHERE superseded_by IS NULL "
            "AND valid_until IS NOT NULL AND valid_until != '' AND date(valid_until) < date('now')"
        ).fetchall()
        active_intents = conn.execute(
            "SELECT id, priority, title, directive FROM standing_intents WHERE status = 'active' ORDER BY priority DESC, id ASC"
        ).fetchall()
        active_cnt = conn.execute("SELECT COUNT(*) FROM memories WHERE superseded_by IS NULL").fetchone()[0]
    finally:
        conn.close()

    tier0 = []
    for r in tier0_raw:
        rd = dict(r)
        txt_blob = f"{rd.get('title', '')}\n{rd.get('content', '')}"
        stale_hits = [tok for tok in RETIRED_TOKENS if tok.lower() in txt_blob.lower()]
        if stale_hits:
            flags.append(f"Tier-0 M#{rd['id']} contains stale/retired references: {', '.join(stale_hits)}")
        if int(rd.get("clen") or 0) > 340:
            flags.append(f"Tier-0 M#{rd['id']} exceeds 340-char SessionStart snippet cap ({rd['clen']} chars — will truncate)")
        rd.pop("content", None)
        tier0.append(rd)

    if len(tier0) > tier0_cap:
        flags.append(f"Tier-0 core guardrails exceeded cap of {tier0_cap} ({len(tier0)} rows)")

    today = date.today()
    intent_summaries = []
    for it in active_intents:
        dates = DATE_RE.findall(it["directive"] or "")
        past_dates = []
        for d in dates:
            try:
                if date.fromisoformat(d) < today:
                    past_dates.append(d)
            except Exception:
                pass
        # Flag only if the latest referenced date (likely an ETA/deadline) has passed
        latest_past = bool(dates) and all(date.fromisoformat(d) < today for d in dates if _valid_iso(d))
        if latest_past:
            flags.append(f"Standing Intent #{it['id']} ({it['title']}) references only past dates ({', '.join(dates)}) — review/close")
        intent_summaries.append({"id": it["id"], "priority": it["priority"], "title": it["title"], "dates": dates})

    pruned_recall_files = 0
    rdir = CORTEX_DIR / ".recall_state"
    stale_recall = 0
    if rdir.is_dir():
        cutoff = time.time() - 7 * 86400
        for f in rdir.glob("*.json"):
            try:
                if f.stat().st_mtime < cutoff:
                    stale_recall += 1
                    if prune_safe:
                        f.unlink(missing_ok=True)
                        pruned_recall_files += 1
            except Exception:
                pass

    if expired_working:
        flags.append(f"{len(expired_working)} expired working/timed memories still active in cortex.db")

    return {
        "active_memories": active_cnt,
        "tier0_count": len(tier0),
        "tier0": tier0,
        "active_intents": intent_summaries,
        "expired_timed_memories": len(expired_working),
        "stale_recall_state_files": stale_recall,
        "pruned_recall_state_files": pruned_recall_files,
        "flags": flags,
    }


def _valid_iso(s: str) -> bool:
    try:
        date.fromisoformat(s)
        return True
    except Exception:
        return False


def _audit_hooks(cfg: Dict[str, Any]) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    flags: List[str] = []
    enabled_ss = 0
    injecting_ss = 0
    lifecycle_counts: Dict[str, int] = {"PreToolUse": 0, "Stop": 0}
    if not PLUGINS_DIR.is_dir():
        return {"hooks": [], "flags": ["plugins dir missing"]}

    for pdir in sorted(PLUGINS_DIR.iterdir()):
        if not pdir.is_dir() or not _is_plugin_enabled(pdir.name, cfg):
            continue
        hf = pdir / "hooks.json"
        if not hf.is_file():
            continue
        try:
            hdata = json.loads(hf.read_text(encoding="utf-8", errors="replace"))
        except Exception as e:
            flags.append(f"Invalid JSON in {pdir.name}/hooks.json: {e}")
            continue
        for gname, gbody in (hdata.items() if isinstance(hdata, dict) else []):
            if not isinstance(gbody, dict):
                continue
            is_on = gbody.get("enabled", True) is not False
            if is_on:
                for lc in ("PreToolUse", "Stop"):
                    lc_entries = gbody.get(lc) or []
                    if isinstance(lc_entries, list):
                        lifecycle_counts[lc] += len(lc_entries)
            for ev in ("SessionStart", "PreInvocation"):
                entries = gbody.get(ev) or []
                if not isinstance(entries, list):
                    continue
                for ent in entries:
                    cmd = str(ent.get("command") or "")
                    if not cmd:
                        continue
                    rec: Dict[str, Any] = {
                        "plugin": pdir.name,
                        "group": gname,
                        "event": ev,
                        "enabled": is_on,
                        "command": cmd,
                    }
                    if is_on and ev == "SessionStart":
                        enabled_ss += 1
                    if is_on:
                        probe_payload = (
                            {"conversationId": "presession-audit-probe", "cwd": str(HOME)}
                            if ev == "SessionStart"
                            else {
                                "conversationId": "presession-audit-probe",
                                "cwd": str(HOME),
                                "lastUserInput": "Do a quick audit and cleanup of our config",
                            }
                        )
                        t0 = time.perf_counter()
                        try:
                            p = subprocess.run(
                                cmd,
                                cwd=str(pdir),
                                input=json.dumps(probe_payload),
                                shell=True,
                                text=True,
                                capture_output=True,
                                encoding="utf-8",
                                errors="replace",
                                timeout=8,
                            )
                            dt_ms = round((time.perf_counter() - t0) * 1000, 1)
                            out = p.stdout.strip()
                            valid_json = False
                            inj_chars = 0
                            try:
                                parsed = json.loads(out) if out else {}
                                valid_json = isinstance(parsed, dict)
                                for st in parsed.get("injectSteps", []):
                                    inj_chars += len(st.get("systemMessage", {}).get("systemMessage", ""))
                            except Exception:
                                valid_json = False
                            rec.update(
                                {
                                    "latency_ms": dt_ms,
                                    "returncode": p.returncode,
                                    "valid_json": valid_json,
                                    "injected_chars": inj_chars,
                                    "injected_est_tokens": inj_chars // 4,
                                }
                            )
                            if p.returncode != 0 or not valid_json:
                                flags.append(f"Broken {ev} hook {pdir.name}/{gname}: rc={p.returncode}, valid_json={valid_json}")
                            if dt_ms > 350:
                                flags.append(f"Slow {ev} hook {pdir.name}/{gname}: {dt_ms}ms")
                            if ev == "SessionStart" and inj_chars > 0:
                                injecting_ss += 1
                            if ev == "SessionStart" and inj_chars // 4 > 2200:
                                flags.append(f"Large {ev} injection {pdir.name}/{gname}: ~{inj_chars // 4} tok")
                            if ev == "PreInvocation" and pdir.name in ("cortex", "cortex-memory") and inj_chars > 0:
                                flags.append(f"PreInvocation false positive on generic prompt ({inj_chars} chars)")
                        except Exception as e:
                            rec["error"] = str(e)
                            flags.append(f"Failed probing {ev} hook {pdir.name}/{gname}: {e}")
                    results.append(rec)

    # Clean up probe dedup file
    probe_f = CORTEX_DIR / ".recall_state" / (hashlib.sha256(b"presession-audit-probe").hexdigest()[:20] + ".json")
    probe_f.unlink(missing_ok=True)

    if injecting_ss > 1:
        flags.append(f"Multiple token-injecting SessionStart hooks enabled ({injecting_ss}) — verify intentional")
    return {
        "enabled_session_start_count": enabled_ss,
        "injecting_session_start_count": injecting_ss,
        "lifecycle_hook_counts": lifecycle_counts,
        "hooks": results,
        "flags": flags,
    }


def _audit_sidecars(cfg: Dict[str, Any]) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    flags: List[str] = []
    if not SIDECARS_DIR.is_dir():
        return {"count": 0, "sidecars": [], "flags": []}

    disabled_plugins = {
        k for k, v in (cfg.get("plugins") or {}).items() if isinstance(v, dict) and v.get("enabled") is False
    }
    for sf in sorted(SIDECARS_DIR.glob("*/sidecar.json")):
        name = sf.parent.name
        try:
            raw = sf.read_text(encoding="utf-8", errors="replace")
            data = json.loads(raw)
        except Exception as e:
            flags.append(f"Invalid sidecar JSON {name}: {e}")
            continue
        sc_flags: List[str] = []
        for tok in RETIRED_TOKENS:
            if tok.lower() in raw.lower():
                sc_flags.append(f"retired reference '{tok}'")
        grants = (data.get("agent_permissions") or {}).get("access_grants") or []
        for g in grants:
            m = MCP_GRANT_RE.match(str(g))
            if m:
                srv = m.group(1)
                for dp in disabled_plugins:
                    if srv == dp or srv.startswith(dp + "_"):
                        sc_flags.append(f"disabled plugin MCP grant '{srv}'")
        for f in sc_flags:
            flags.append(f"Sidecar '{name}': {f}")
        items.append({"name": name, "flags": sc_flags})
    return {"count": len(items), "sidecars": items, "flags": flags}


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit Antigravity pre-session hooks, constitution, Tier-0, and sidecars.")
    ap.add_argument("--prune-safe", action="store_true", help="Clean stale >7d .recall_state files only.")
    args = ap.parse_args()

    cfg_path = CONFIG_DIR / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace")) if cfg_path.is_file() else {}
    settings = _load_cortex_settings()

    rules = _audit_plugin_rules(cfg)
    profile = _audit_profile_docs(settings)
    db = _audit_cortex_db(prune_safe=args.prune_safe, tier0_cap=int(settings.get("tier0_cap", 5)))
    hooks = _audit_hooks(cfg)
    sidecars = _audit_sidecars(cfg)

    ss_tok = sum(h.get("injected_est_tokens", 0) for h in hooks["hooks"] if h.get("enabled") and h.get("event") == "SessionStart")
    total_turn0_tok = rules["total_est_tokens"] + ss_tok
    rules_cap = max(2800, min(3200, rules["count"] * 260))
    turn0_ceiling = max(4500, rules_cap + 1880)
    all_flags = rules["flags"] + profile["flags"] + db["flags"] + hooks["flags"] + sidecars["flags"]
    if total_turn0_tok > turn0_ceiling:
        all_flags.append(f"Combined Turn-0 custom budget exceeds {turn0_ceiling} tok (~{total_turn0_tok} tok)")

    report = {
        "host": platform.node(),
        "os": platform.system().lower(),
        "audited_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "turn0_summary": {
            "plugin_rules_est_tokens": rules["total_est_tokens"],
            "session_start_est_tokens": ss_tok,
            "combined_turn0_est_tokens": total_turn0_tok,
            "budget_ceiling_tokens": turn0_ceiling,
            "status": "HEALTHY" if not all_flags else "ATTENTION",
            "flag_count": len(all_flags),
        },
        "flags": all_flags,
        "profile_docs": profile["docs"],
        "cortex_db": db,
        "hooks": hooks,
        "plugin_rules": rules,
        "sidecars": sidecars,
    }
    sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
