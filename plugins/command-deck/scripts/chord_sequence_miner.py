#!/usr/bin/env python3
"""
Command Deck v3.1 (#7) — Zero-Keylogger Chord-Sequence Miner & App-Aware Keychron M7 8K Hardware Profiles.

Pure Python 3.9+ stdlib.
Privacy Invariant (HARD):
  - NEVER logs plain letters, digits, punctuation, or Shift-only typing.
  - Every sequence step MUST pass `input_trainer.is_shortcut_event_allowed()` (requiring
    Ctrl/Alt/Super, F13–F24, mouse:274..276, or XF86 media keys; strictly bypassing
    1Password, pinentry, lockscreens, and FleetKM).
  - Stores ONLY integer daily counters `(day, app_profile, sequence_key, count)` in
    `~/.config/command-deck/analytics.db` (`chord_sequences_daily`).

Features:
  1. Mines repeated (>=3x) 2-step & 3-step modifier-chord chains inside an app and proposes
     1-click Keychron M7 8K `ctrl+mouse:275/276` or Q12 HE VIA macro (`M0–M15`) shortcuts.
  2. Opt-in App-Aware Keychron M7 8K Hardware Profiles (`~/.config/command-deck/mouse_hw_profiles.json`,
     `0600`, `autoSwitchHardware: false` by default) with `>= 1.5s` debounce calling `keychron_control.mouse_set`.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_worker  # noqa: E402
import command_deck_analytics as analytics_mod  # noqa: E402
import deck_files  # noqa: E402
import input_trainer as trainer_mod  # noqa: E402

HW_PROFILES_PATH = analytics_mod.DATA_DIR / "mouse_hw_profiles.json"
HW_DEBOUNCE_STATE = analytics_mod.DATA_DIR / ".mouse_hw_debounce.json"
VALID_POLLING_RATES = (125, 500, 1000, 2000, 4000, 8000)

DEFAULT_HW_PROFILES: Dict[str, Any] = {
    "version": 1,
    "autoSwitchHardware": False,  # Strictly opt-in
    "debounceSeconds": 1.5,
    "profiles": {
        "default": {"label": "Desktop Default", "dpi": 1600, "pollingRate": 1000, "motionSync": True},
        "hex_annotate": {"label": "Hex Annotate / Precision Draw", "dpi": 800, "pollingRate": 1000, "motionSync": True},
        "code": {"label": "Code / Editor", "dpi": 1400, "pollingRate": 1000, "motionSync": True},
        "chrome": {"label": "Chrome / Web", "dpi": 1600, "pollingRate": 1000, "motionSync": True},
        "gaming": {"label": "Fullscreen Game", "dpi": 1600, "pollingRate": 4000, "motionSync": False},
        "laptop_battery": {"label": "linux-arm-host Battery Saver", "dpi": 1400, "pollingRate": 1000, "motionSync": False},
    },
}


def ensure_chord_sequence_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chord_sequences_daily (
            day TEXT NOT NULL,
            app_profile TEXT NOT NULL,
            sequence_key TEXT NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, app_profile, sequence_key)
        )
        """
    )


def validate_sequence_zero_keylogger(steps: List[Dict[str, Any]], app_class: str = "") -> bool:
    """Enforce zero-keylogger invariant across EVERY step of a candidate chord sequence."""
    if not (2 <= len(steps) <= 3):
        return False
    for st in steps:
        mod_mask = int(st.get("modMask") or 0)
        raw_ev = st.get("evdev")
        if raw_ev is None:
            raw_k = str(st.get("key") or "")
            evdev_code = int(raw_k) if raw_k.isdigit() else 0
        else:
            evdev_code = int(raw_ev)
        if not trainer_mod.is_shortcut_event_allowed(mod_mask, evdev_code, app_class=app_class):
            return False
    return True


def record_chord_sequence(
    app_profile: str,
    steps: List[Dict[str, Any]],
    *,
    app_class: str = "",
    delta: int = 1,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Record a validated 2- or 3-step modifier-chord sequence into daily integer histogram (zero PII)."""
    if not validate_sequence_zero_keylogger(steps, app_class=app_class):
        return {"ok": False, "dropped": True, "reason": "Blocked by zero-keylogger filter"}
    seq_key = " -> ".join(str(s.get("chord") or s.get("key") or "").strip().upper() for s in steps)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    dbp = db_path or analytics_mod.ANALYTICS_DB
    deck_files.prepare_private_db(dbp)
    conn = sqlite3.connect(str(dbp))
    try:
        ensure_chord_sequence_table(conn)
        conn.execute(
            """
            INSERT INTO chord_sequences_daily (day, app_profile, sequence_key, count)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(day, app_profile, sequence_key) DO UPDATE SET count = count + excluded.count
            """,
            (day, str(app_profile or "default").lower(), seq_key, max(1, int(delta))),
        )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "sequenceKey": seq_key, "appProfile": app_profile}


def mine_chord_sequence_macros(*, min_count: int = 3, db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Return top repeated (>=min_count) modifier-chord sequences with M7 8K & Q12 HE macro proposals."""
    dbp = db_path or analytics_mod.ANALYTICS_DB
    sequences: List[Dict[str, Any]] = []
    if dbp.is_file():
        conn = None
        try:
            conn = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
            rows = conn.execute(
                """
                SELECT app_profile, sequence_key, SUM(count) AS tot, COUNT(DISTINCT day) AS days
                FROM chord_sequences_daily
                GROUP BY app_profile, sequence_key
                HAVING tot >= ?
                ORDER BY tot DESC
                LIMIT 12
                """,
                (min_count,),
            ).fetchall()
            for idx, (prof, skey, tot, days) in enumerate(rows):
                steps = [p.strip() for p in str(skey).split("->") if p.strip()]
                target_slot = "ctrl+mouse:275" if len(steps) == 2 else f"Q12 HE Macro M{(idx % 12) + 2}"
                sequences.append({
                    "id": f"seq-{idx + 1}",
                    "appProfile": str(prof),
                    "sequence": str(skey),
                    "steps": steps,
                    "count": int(tot or 0),
                    "days": int(days or 0),
                    "recommendedTarget": target_slot,
                    "estChordsSaved": int(tot or 0) * max(1, len(steps) - 1),
                })
        except sqlite3.OperationalError:
            sequences = []
        finally:
            if conn is not None:
                conn.close()
    return {
        "minCount": min_count,
        "proposalCount": len(sequences),
        "proposals": sequences,
    }


def load_hw_profiles(path: Optional[Path] = None) -> Dict[str, Any]:
    fp = path or HW_PROFILES_PATH
    if fp.is_file():
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("profiles"), dict):
                return raw
        except Exception:
            pass
    return json.loads(json.dumps(DEFAULT_HW_PROFILES))


def save_hw_profile(
    profile_key: Optional[str] = None,
    *,
    dpi: Optional[int] = None,
    polling_rate: Optional[int] = None,
    motion_sync: Optional[bool] = None,
    auto_switch: Optional[bool] = None,
    path: Optional[Path] = None,
) -> Dict[str, Any]:
    fp = path or HW_PROFILES_PATH
    cfg = load_hw_profiles(fp)
    if auto_switch is not None:
        cfg["autoSwitchHardware"] = bool(auto_switch)
    if profile_key:
        pk = str(profile_key).strip().lower()
        entry = dict(cfg["profiles"].get(pk) or {"label": pk.title(), "dpi": 1600, "pollingRate": 1000, "motionSync": True})
        if dpi is not None:
            d_i = int(dpi)
            if not (200 <= d_i <= 30000):
                raise ValueError("DPI must be between 200 and 30000")
            entry["dpi"] = d_i
        if polling_rate is not None:
            pr_i = int(polling_rate)
            if pr_i not in VALID_POLLING_RATES:
                raise ValueError(f"pollingRate must be one of {VALID_POLLING_RATES}")
            entry["pollingRate"] = pr_i
        if motion_sync is not None:
            entry["motionSync"] = bool(motion_sync)
        cfg["profiles"][pk] = entry
    agy_worker.atomic_write_json(fp, cfg)
    return {"ok": True, "hwProfiles": cfg}


def apply_hw_profile_for_app(
    app_profile: str,
    *,
    force: bool = False,
    path: Optional[Path] = None,
    debounce_path: Optional[Path] = None,
    mouse_setter=None,
) -> Dict[str, Any]:
    """Debounced (>=1.5s) hardware DPI/polling switch for Keychron M7 8K via keychron_control.mouse_set."""
    cfg = load_hw_profiles(path)
    if not force and not cfg.get("autoSwitchHardware", False):
        return {"ok": True, "skipped": True, "reason": "autoSwitchHardware is disabled (opt-in)"}

    pk = str(app_profile or "default").strip().lower()
    prof = cfg["profiles"].get(pk) or cfg["profiles"].get("default")
    if not prof:
        return {"ok": False, "error": f"Unknown hardware profile: {pk}"}

    deb_fp = debounce_path or HW_DEBOUNCE_STATE
    debounce_s = float(cfg.get("debounceSeconds") or 1.5)
    now = time.time()
    if not force and deb_fp.is_file():
        try:
            st = json.loads(deb_fp.read_text(encoding="utf-8"))
            if st.get("lastProfile") == pk:
                return {"ok": True, "skipped": True, "reason": "already active"}
            if (now - float(st.get("lastEpoch") or 0.0)) < debounce_s:
                return {"ok": True, "skipped": True, "reason": "debounced"}
        except Exception:
            pass

    if mouse_setter is None:
        import keychron_control as kc_mod  # noqa: E402
        mouse_setter = kc_mod.mouse_set

    res = mouse_setter(
        dpi=int(prof["dpi"]),
        polling_rate=int(prof["pollingRate"]),
        motion_sync=bool(prof.get("motionSync", True)),
    )
    try:
        # Only a switch that worked counts as active; a failed one is retried after the debounce.
        agy_worker.atomic_write_json(deb_fp, {"lastProfile": pk if res.get("ok", True) else "", "lastEpoch": now})
    except Exception:
        pass
    return {"ok": bool(res.get("ok", True)), "profile": pk, "applied": prof, "hardwareResult": res}
