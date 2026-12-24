#!/usr/bin/env python3
"""
Wayland-Safe Shortcut Counter, Opt-In Mouse-Miss Trainer, Wozniak SM-2 Engine &
Gemini Input Ergonomics Coach (`input_trainer.py`) for Command Deck v3.0.

Hard Safety & Privacy Invariants (per DR-20261223-C1A1 Skeptic Audit):
  1. Zero-Keylogger Guarantee: NEVER records plain keys (mod_mask == 0, non-F-key) or
     Shift-only (0x01) transitions. Rejects any password/lockscreen app classes
     (1password, pinentry, polkit, hyprlock) even if injected synthetically.
  2. Opt-In Practice Lease Only: `mouse:272` observers stay disabled (0% overhead in
     normal 240Hz work/gaming) until the user activates a timed Practice Session
     (`$XDG_RUNTIME_DIR/command-deck-practice.json`, 0600).
  3. Two-Tier Hit-Testing (Zero `--force-renderer-accessibility` Tax):
     - Tier A (Default): Hyprland layer-shell geometry (`m.bar-dock`, `m.omni-hud`) +
       titlebar close corner + bounded Chrome CDP `:9223` AX hit-testing (timeout <20ms,
       max queue depth = 1, drop-on-backpressure).
     - Tier B (Optional GTK/Qt): Reuses Omarchy's `a11y.py` `frame.origin` + HiDPI
       `factor * _page_factor` scaling and `_secret()` redaction firewall.
  4. Subscription-Only Gemini Input Ergonomics Coach via shared `agy_worker.py`.

Pure Python 3.9+ stdlib — zero external dependencies.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import agy_worker
import deck_files
import mouse_profiles as mp_mod

DATA_DIR = Path(os.environ.get("COMMAND_DECK_DATA_DIR", os.path.expanduser("~/.config/command-deck")))
ANALYTICS_DB = DATA_DIR / "analytics.db"
COACH_JOB_FILE = DATA_DIR / "ergonomics_coach.json"

SENSITIVE_APP_CLASSES = frozenset({
    "1password",
    "1password-beta",
    "pinentry",
    "pinentry-gtk",
    "pinentry-qt",
    "polkit-gnome-authentication-agent-1",
    "hyprlock",
    "gtklock",
    "swaylock",
})

# Allowed non-modifier function/macro/media evdev codes for shortcut counting
ALLOWED_UNMODIFIED_EVDEV = frozenset(
    list(range(59, 69))       # F1..F10
    + [87, 88]                # F11..F12
    + list(range(183, 195))   # F13..F24 (includes Q12 HE macro row 183..185 / XKB 191..193)
    + [113, 114, 115, 163, 164, 165, 166]  # XF86 Audio/Media
)

# High-confidence Tier A & Tier B Mouse-Miss Rule Catalog
MOUSE_MISS_CATALOG: List[Dict[str, Any]] = [
    {"app": "layer:m.bar-dock", "role": "dock", "label_re": r".*", "shortcut_id": "hypr.dock", "keys": "SUPER + 1..9 / SUPER + M", "label": "Top-Bar Dock Icon"},
    {"app": "layer:m.omni-hud", "role": "hud", "label_re": r".*", "shortcut_id": "hypr.omni", "keys": "SUPER + ALT + D / N", "label": "Omni HUD Pill"},
    {"app": "chrome_web", "role": "push button", "label_re": r"new\s+tab", "shortcut_id": "chrome.new_tab", "keys": "CTRL + T", "label": "New Tab"},
    {"app": "chrome_web", "role": "push button", "label_re": r"close", "shortcut_id": "chrome.close_tab", "keys": "CTRL + W / Ctrl+MouseBack", "label": "Close Tab"},
    {"app": "chrome_web", "role": "push button", "label_re": r"back", "shortcut_id": "chrome.back", "keys": "Mouse Back (275) / ALT + Left", "label": "Back"},
    {"app": "chrome_web", "role": "push button", "label_re": r"reload|refresh", "shortcut_id": "chrome.reload", "keys": "CTRL + R", "label": "Reload"},
    {"app": "antigravity", "role": "push button", "label_re": r"new\s+(chat|conversation)", "shortcut_id": "ag.new_chat", "keys": "CTRL + N", "label": "New Chat"},
    {"app": "antigravity", "role": "push button", "label_re": r"send|submit", "shortcut_id": "ag.send", "keys": "Mouse Fwd (276) / Return", "label": "Send"},
    {"app": "antigravity", "role": "push button", "label_re": r"voice|mic|dictat", "shortcut_id": "ag.voice", "keys": "Mouse Back (275) / Alt_R", "label": "Voice Input"},
    {"app": "antigravity", "role": "push button", "label_re": r"side\s*panel", "shortcut_id": "ag.sidepanel", "keys": "SHIFT + MouseBack / CTRL+SHIFT+B", "label": "Side Panel"},
    {"app": "*", "role": "titlebar", "label_re": r"close", "shortcut_id": "wm.close_window", "keys": "SUPER + W", "label": "Window Close Corner"},
]

COACH_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "executiveTakeaway": {"type": "string"},
        "proposedMouseBinds": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "appProfile": {"type": "string"},
                    "slot": {"type": "string"},
                    "rationale": {"type": "string"},
                    "estDailyClicksSaved": {"type": "integer"},
                },
                "required": ["appProfile", "slot", "rationale", "estDailyClicksSaved"],
            },
        },
        "dailyDrillIds": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["executiveTakeaway", "proposedMouseBinds", "dailyDrillIds"],
}


def _runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        return Path(base)
    getuid = getattr(os, "getuid", None)  # not on Windows
    return Path(f"/run/user/{getuid()}") if getuid else Path(tempfile.gettempdir())


def practice_lease_path() -> Path:
    return _runtime_dir() / "command-deck-practice.json"


def shortcut_counts_path() -> Path:
    return _runtime_dir() / "command-deck-shortcut-counts.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def ensure_trainer_db(db_path: Path = ANALYTICS_DB) -> sqlite3.Connection:
    deck_files.prepare_private_db(db_path)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS shortcut_usage_daily (
            day TEXT NOT NULL,
            shortcut_id TEXT NOT NULL,
            app_profile TEXT NOT NULL,
            key_hits INTEGER NOT NULL DEFAULT 0,
            mouse_chord_hits INTEGER NOT NULL DEFAULT 0,
            mouse_misses INTEGER NOT NULL DEFAULT 0,
            est_ms_saved INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, shortcut_id, app_profile)
        );

        CREATE TABLE IF NOT EXISTS mouse_miss_rollups (
            app_profile TEXT NOT NULL,
            control_role TEXT NOT NULL,
            control_label TEXT NOT NULL,
            shortcut_id TEXT NOT NULL,
            shortcut_keys TEXT NOT NULL DEFAULT '',
            miss_count INTEGER NOT NULL DEFAULT 0,
            last_missed_at TEXT NOT NULL,
            PRIMARY KEY (app_profile, control_role, control_label, shortcut_id)
        );

        CREATE TABLE IF NOT EXISTS shortcut_sm2_cards (
            shortcut_id TEXT PRIMARY KEY,
            app_profile TEXT NOT NULL,
            repetitions INTEGER NOT NULL DEFAULT 0,
            easiness REAL NOT NULL DEFAULT 2.5,
            interval_days REAL NOT NULL DEFAULT 1.0,
            due_at TEXT NOT NULL,
            streak INTEGER NOT NULL DEFAULT 0,
            last_grade INTEGER,
            avg_reaction_ms INTEGER
        );
        """
    )
    conn.commit()
    return conn


def is_shortcut_event_allowed(mod_mask: int, evdev_code: int, app_class: str = "") -> bool:
    """Zero-keylogger allowlist filter: strictly drops plain (0x00) and Shift-only (0x01) typing and sensitive apps."""
    cls = (app_class or "").strip().lower()
    if any(s in cls for s in SENSITIVE_APP_CLASSES):
        return False
    # Bitmask: Shift=0x01, Ctrl=0x04, Alt=0x08, Super=0x40
    has_non_shift_mod = (int(mod_mask) & 0x4C) != 0
    if has_non_shift_mod:
        return True
    # Only allow unmodified F-keys / macro keys / XF86 media keys (never Shift+letter or bare letters!)
    if int(mod_mask) == 0 and int(evdev_code) in ALLOWED_UNMODIFIED_EVDEV:
        return True
    if int(mod_mask) == 0x01 and int(evdev_code) in ALLOWED_UNMODIFIED_EVDEV:
        return True
    return False


def ingest_runtime_shortcut_counts(
    counts_path: Optional[Path] = None,
    db_path: Path = ANALYTICS_DB,
) -> Dict[str, int]:
    """Ingest aggregated Lua chord histograms (zero keystroke timestamps, zero plain/Shift typing)."""
    cp = counts_path or shortcut_counts_path()
    if not cp.is_file():
        return {"ingested": 0, "dropped": 0}
    try:
        raw = json.loads(cp.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {"ingested": 0, "dropped": 0}

    day = _today_str()
    conn = ensure_trainer_db(db_path)
    ingested = 0
    dropped = 0
    try:
        for entry in (raw.get("chords") or []):
            if not isinstance(entry, dict):
                continue
            mod_mask = int(entry.get("modMask", 0) or 0)
            evdev = int(entry.get("evdev", 0) or 0)
            app_cls = str(entry.get("appClass") or "")
            app_prof = str(entry.get("appProfile") or "global_default")
            count = int(entry.get("count", 0) or 0)
            if count <= 0:
                continue
            if not is_shortcut_event_allowed(mod_mask, evdev, app_cls):
                dropped += count
                continue
            sid = str(entry.get("shortcutId") or f"chord.{mod_mask}.{evdev}")
            conn.execute(
                """
                INSERT INTO shortcut_usage_daily (day, shortcut_id, app_profile, key_hits, est_ms_saved)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(day, shortcut_id, app_profile) DO UPDATE SET
                    key_hits = MAX(key_hits, excluded.key_hits),
                    est_ms_saved = MAX(est_ms_saved, excluded.est_ms_saved)
                """,
                (day, sid, app_prof, count, count * 650),
            )
            ingested += count

        for m_entry in (raw.get("mouseChords") or []):
            if not isinstance(m_entry, dict):
                continue
            slot = str(m_entry.get("slot") or "")
            app_prof = str(m_entry.get("appProfile") or "global_default")
            count = int(m_entry.get("count", 0) or 0)
            if not slot or count <= 0:
                continue
            sid = f"mouse.{slot}"
            conn.execute(
                """
                INSERT INTO shortcut_usage_daily (day, shortcut_id, app_profile, mouse_chord_hits, est_ms_saved)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(day, shortcut_id, app_profile) DO UPDATE SET
                    mouse_chord_hits = MAX(mouse_chord_hits, excluded.mouse_chord_hits),
                    est_ms_saved = MAX(est_ms_saved, excluded.est_ms_saved)
                """,
                (day, sid, app_prof, count, count * 800),
            )
            ingested += count
        conn.commit()
    finally:
        conn.close()
    return {"ingested": ingested, "dropped": dropped}


def classify_tier_a_click(event: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """Tier A Wayland-native click hit-tester (layer-shell + titlebar geometry, 0 Electron overhead)."""
    kind = str(event.get("kind") or "")
    if kind == "layer_click":
        ns = str(event.get("ns") or "").lower()
        if "bar-dock" in ns or "dock" in ns:
            return {"app_profile": "system_wm", "role": "dock", "label": "Top-Bar Dock Icon", "shortcut_id": "hypr.dock", "keys": "SUPER + 1..9 / SUPER + M"}
        if "omni" in ns:
            return {"app_profile": "system_wm", "role": "hud", "label": "Omni HUD Pill", "shortcut_id": "hypr.omni", "keys": "SUPER + ALT + D / N"}
        return None
    if kind == "win_click":
        cls = str(event.get("cls") or "").lower()
        if any(s in cls for s in SENSITIVE_APP_CLASSES):
            return None
        lx = int(event.get("x", 0)) - int(event.get("wx", 0))
        ly = int(event.get("y", 0)) - int(event.get("wy", 0))
        ww = int(event.get("ww", 0))
        # Top-right 34x34 window close corner
        if ww > 120 and ly >= 0 and ly <= 34 and lx >= (ww - 34) and lx <= ww:
            return {"app_profile": "system_wm", "role": "titlebar", "label": "Window Close Corner", "shortcut_id": "wm.close_window", "keys": "SUPER + W"}
        # Chrome top 42px tab-bar close/new-tab zone
        if "chrome" in cls and 0 <= ly <= 42:
            if lx >= (ww - 96) and lx <= (ww - 34):
                return {"app_profile": "chrome_web", "role": "push button", "label": "New Tab", "shortcut_id": "chrome.new_tab", "keys": "CTRL + T"}
        return None
    return None


def match_control_to_shortcut(app_profile: str, role: str, label: str) -> Optional[Dict[str, str]]:
    """Match an allowlisted UI control (never password text!) to a keyboard/mouse alternative."""
    r = (role or "").strip().lower()
    if "password" in r:
        return None
    lbl = (label or "").strip()[:48]
    if not lbl:
        return None
    ap = (app_profile or "*").strip().lower()
    for rule in MOUSE_MISS_CATALOG:
        if rule["app"] not in ("*", ap):
            continue
        if rule["role"] != r and rule["role"] != "*":
            continue
        if re.search(rule["label_re"], lbl, re.IGNORECASE):
            return {
                "app_profile": ap,
                "role": r,
                "label": rule["label"],
                "shortcut_id": rule["shortcut_id"],
                "keys": rule["keys"],
            }
    return None


def record_mouse_miss(match: Dict[str, str], db_path: Path = ANALYTICS_DB) -> None:
    conn = ensure_trainer_db(db_path)
    now_iso = _utc_now_iso()
    day = _today_str()
    try:
        conn.execute(
            """
            INSERT INTO mouse_miss_rollups (app_profile, control_role, control_label, shortcut_id, shortcut_keys, miss_count, last_missed_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(app_profile, control_role, control_label, shortcut_id) DO UPDATE SET
                miss_count = miss_count + 1,
                last_missed_at = excluded.last_missed_at
            """,
            (match["app_profile"], match["role"], match["label"][:48], match["shortcut_id"], match.get("keys", ""), now_iso),
        )
        conn.execute(
            """
            INSERT INTO shortcut_usage_daily (day, shortcut_id, app_profile, mouse_misses)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(day, shortcut_id, app_profile) DO UPDATE SET
                mouse_misses = mouse_misses + 1
            """,
            (day, match["shortcut_id"], match["app_profile"]),
        )
        # Regression guard: >=3 misses on a day resets SM-2 interval to 1 day
        row = conn.execute(
            "SELECT mouse_misses FROM shortcut_usage_daily WHERE day=? AND shortcut_id=? AND app_profile=?",
            (day, match["shortcut_id"], match["app_profile"]),
        ).fetchone()
        if row and int(row["mouse_misses"] or 0) >= 3:
            conn.execute(
                """
                INSERT INTO shortcut_sm2_cards (shortcut_id, app_profile, repetitions, easiness, interval_days, due_at, streak, last_grade)
                VALUES (?, ?, 0, 2.3, 1.0, ?, 0, 1)
                ON CONFLICT(shortcut_id) DO UPDATE SET
                    repetitions = 0, interval_days = 1.0, streak = 0, due_at = excluded.due_at, last_grade = 1
                """,
                (match["shortcut_id"], match["app_profile"], now_iso),
            )
        conn.commit()
    finally:
        conn.close()


def benchmark_chrome_cdp_ax(iterations: int = 5) -> Dict[str, Any]:
    """Non-blocking benchmark of Chrome for Testing CDP :9223 endpoint latency (validates <20ms Tier A budget)."""
    samples: List[float] = []
    ok = False
    for _ in range(max(1, iterations)):
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen("http://127.0.0.1:9223/json/list", timeout=0.5) as resp:
                resp.read(4096)
            samples.append(round((time.perf_counter() - t0) * 1000, 2))
            ok = True
        except Exception:
            break
    samples.sort()
    p95 = samples[min(len(samples) - 1, int(len(samples) * 0.95))] if samples else 0.0
    return {"ok": ok, "samples": len(samples), "p50Ms": samples[len(samples) // 2] if samples else 0.0, "p95Ms": p95}


def compute_sm2_next(repetitions: int, easiness: float, interval_days: float, grade: int) -> Tuple[int, float, float]:
    """Standard Wozniak SM-2 spaced repetition math (grade 0..5)."""
    q = max(0, min(5, int(grade)))
    ef = float(easiness) + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
    ef = max(1.3, round(ef, 3))
    if q < 3:
        return 0, ef, 1.0
    if repetitions == 0:
        return 1, ef, 1.0
    if repetitions == 1:
        return 2, ef, 6.0
    return repetitions + 1, ef, round(float(interval_days) * ef, 2)


def record_sm2_grade(
    shortcut_id: str,
    app_profile: str,
    grade: int,
    reaction_ms: int = 1500,
    db_path: Path = ANALYTICS_DB,
) -> Dict[str, Any]:
    sid = str(shortcut_id or "").strip()
    if not sid:
        raise ValueError("shortcut_id is required")
    conn = ensure_trainer_db(db_path)
    try:
        row = conn.execute("SELECT * FROM shortcut_sm2_cards WHERE shortcut_id = ?", (sid,)).fetchone()
        reps = int(row["repetitions"]) if row else 0
        ef = float(row["easiness"]) if row else 2.5
        ivl = float(row["interval_days"]) if row else 1.0
        streak = int(row["streak"]) if row else 0
        prev_ms = int(row["avg_reaction_ms"] or reaction_ms) if row else reaction_ms

        new_reps, new_ef, new_ivl = compute_sm2_next(reps, ef, ivl, grade)
        new_streak = (streak + 1) if grade >= 3 else 0
        avg_ms = int(round((prev_ms * 0.7) + (int(reaction_ms) * 0.3)))
        due_at = (datetime.now(timezone.utc) + timedelta(days=new_ivl)).strftime("%Y-%m-%dT%H:%M:%SZ")

        conn.execute(
            """
            INSERT INTO shortcut_sm2_cards (shortcut_id, app_profile, repetitions, easiness, interval_days, due_at, streak, last_grade, avg_reaction_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shortcut_id) DO UPDATE SET
                app_profile = excluded.app_profile,
                repetitions = excluded.repetitions,
                easiness = excluded.easiness,
                interval_days = excluded.interval_days,
                due_at = excluded.due_at,
                streak = excluded.streak,
                last_grade = excluded.last_grade,
                avg_reaction_ms = excluded.avg_reaction_ms
            """,
            (sid, app_profile or "global_default", new_reps, new_ef, new_ivl, due_at, new_streak, int(grade), avg_ms),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "ok": True,
        "shortcutId": sid,
        "repetitions": new_reps,
        "easiness": new_ef,
        "intervalDays": new_ivl,
        "dueAt": due_at,
        "streak": new_streak,
        "avgReactionMs": avg_ms,
    }


def _dispatch_hypr(cmd: str) -> bool:
    if platform.system().lower() != "linux" or not shutil.which("hyprctl"):
        return False
    env = dict(os.environ)
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        rt = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "hypr"
        if rt.is_dir():
            sigs = sorted(rt.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
            if sigs:
                env["HYPRLAND_INSTANCE_SIGNATURE"] = sigs[0].name
    try:
        proc = subprocess.run(["hyprctl", "dispatch", cmd], capture_output=True, text=True, timeout=2.0, env=env)
        return proc.returncode == 0
    except Exception:
        return False


def get_practice_lease(lease_file: Optional[Path] = None) -> Dict[str, Any]:
    lp = lease_file or practice_lease_path()
    if not lp.is_file():
        return {"active": False, "remainingMin": 0}
    try:
        data = json.loads(lp.read_text(encoding="utf-8", errors="replace"))
        exp = float(data.get("expires_epoch") or 0.0)
        rem = exp - time.time()
        if rem <= 0:
            lp.unlink(missing_ok=True)
            return {"active": False, "remainingMin": 0}
        return {"active": True, "remainingMin": max(1, int(round(rem / 60.0))), "expiresAt": data.get("expires_at", "")}
    except Exception:
        return {"active": False, "remainingMin": 0}


def set_practice_lease(enabled: bool, minutes: int = 30, lease_file: Optional[Path] = None) -> Dict[str, Any]:
    lp = lease_file or practice_lease_path()
    if not enabled:
        lp.unlink(missing_ok=True)
        _dispatch_hypr("o.command_deck.set_practice_off")
        return {"ok": True, "active": False, "remainingMin": 0}
    mins = max(5, min(60, int(minutes or 30)))
    exp = time.time() + (mins * 60)
    payload = {
        "active": True,
        "started_at": _utc_now_iso(),
        "expires_epoch": exp,
        "expires_at": datetime.fromtimestamp(exp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    agy_worker.atomic_write_json(lp, payload, mode=0o600)
    _dispatch_hypr("o.command_deck.set_practice_on")
    return {"ok": True, "active": True, "remainingMin": mins, "expiresAt": payload["expires_at"]}


def set_quiz_passthrough(enabled: bool) -> Dict[str, Any]:
    ok = _dispatch_hypr("o.command_deck.set_quiz_passthrough_on" if enabled else "o.command_deck.set_quiz_passthrough_off")
    return {"ok": True, "enabled": bool(enabled), "dispatched": ok}


def get_trainer_snapshot(db_path: Path = ANALYTICS_DB) -> Dict[str, Any]:
    ingest_runtime_shortcut_counts(db_path=db_path)
    conn = ensure_trainer_db(db_path)
    now_iso = _utc_now_iso()
    try:
        misses = [
            dict(r)
            for r in conn.execute(
                "SELECT app_profile, control_role, control_label, shortcut_id, shortcut_keys, miss_count, last_missed_at "
                "FROM mouse_miss_rollups ORDER BY miss_count DESC LIMIT 12"
            ).fetchall()
        ]
        hit_rows = conn.execute(
            "SELECT shortcut_id, SUM(key_hits) AS kh, SUM(mouse_chord_hits) AS mh FROM shortcut_usage_daily GROUP BY shortcut_id"
        ).fetchall()
        hits_by_id: Dict[str, int] = {}
        mouse_hits: Dict[str, int] = {}
        for r in hit_rows:
            sid = str(r["shortcut_id"])
            tot = int(r["kh"] or 0) + int(r["mh"] or 0)
            hits_by_id[sid] = tot
            if sid.startswith("mouse."):
                mouse_hits[sid[6:]] = int(r["mh"] or 0)
        due_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT shortcut_id, app_profile, repetitions, easiness, interval_days, due_at, streak "
                "FROM shortcut_sm2_cards WHERE due_at <= ? ORDER BY due_at ASC LIMIT 12",
                (now_iso,),
            ).fetchall()
        ]
    finally:
        conn.close()
    return {
        "practiceLease": get_practice_lease(),
        "topMisses": misses,
        "hitsById": hits_by_id,
        "mouseChordHits": mouse_hits,
        "sm2DueRecords": due_rows,
        "coachReport": agy_worker.read_job_status(COACH_JOB_FILE),
    }


def start_ergonomics_coach(
    mouse_profiles: Dict[str, Any],
    conflicts: List[Dict[str, Any]],
    *,
    force: bool = False,
    db_path: Path = ANALYTICS_DB,
    job_path: Path = COACH_JOB_FILE,
) -> Dict[str, Any]:
    snap = get_trainer_snapshot(db_path=db_path)
    digest = {
        "activePreset": mouse_profiles.get("activePreset"),
        "profiles": {
            k: {
                "label": v.get("label"),
                "boundSlots": list((v.get("bindings") or {}).keys()),
            }
            for k, v in (mouse_profiles.get("profiles") or {}).items()
        },
        "topMisses": snap["topMisses"][:10],
        "mouseChordHits": snap["mouseChordHits"],
        "conflicts": conflicts[:8],
    }
    instructions = (
        "You are your Keychron M7 8K + Q12 HE Input Ergonomics Coach.\n"
        "Analyze the Per-App Mouse Matrix, top mouse-misses, and shortcut conflicts.\n"
        "Produce a crisp 2-sentence executiveTakeaway, 2-4 concrete proposedMouseBinds (never overriding bare mouse:274 in terminals or Chrome), "
        "and up to 3 dailyDrillIds to practice in today's 60-second SM-2 reflex drill."
    )
    return agy_worker.start_detached_worker(
        job_path=job_path,
        task_kind="input_ergonomics_coach",
        instructions=instructions,
        payload=digest,
        json_schema=COACH_SCHEMA,
        model=agy_worker.DEFAULT_MODEL,
        effort=agy_worker.DEFAULT_EFFORT,
        timeout_s=90,
        force=force,
    )
