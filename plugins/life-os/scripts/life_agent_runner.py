#!/usr/bin/env python3
"""
Life OS Autonomous Agent Runner (v2.1.0) — Cross-Platform (Windows, macOS & Linux, stdlib-only).

Makes every Life OS to-do item 1-click actionable from BOTH the full-page Left Sidebar
(global view) and the Chat Side Pane (aux_pane):
- Smart per-item automation classifier & tailored action playbooks.
- Deep context assembler pulling the action item, linked Gmail/Fastmail/Beeper/Drive
  correspondence, Life Vault records, sibling Privacy/Cortex context, and prior runs.
- Real-time detached `agy -p --output-format stream-json --dangerously-skip-permissions`
  worker streaming tool calls, step progress, token usage, final output, and handoff gates
  directly into `life_os.db` (`agent_runs` table) with live continuation (`--conversation`).
- Safe detached execution: never touches parent MCP stdio pipes, enforces timeout watchdog,
  reconciles orphaned PIDs, and supports clean process-tree cancellation.
"""
from __future__ import annotations

import argparse
import ctypes
import html
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

def _expand_path(raw: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw or ""))
    if "${HOME}" in expanded or "$HOME" in expanded:
        home = os.path.expanduser("~")
        expanded = expanded.replace("${HOME}", home).replace("$HOME", home)
    return Path(os.path.expanduser(expanded))


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = _expand_path(
    os.environ.get("LIFE_OS_DATA_DIR") or "~/.gemini/cortex"
)

MAX_CONCURRENT_RUNS = 3
DEFAULT_TIMEOUT_SEC = 540
MAX_PROMPT_CHARS = 14000

PLAYBOOK_META: Dict[str, Dict[str, str]] = {
    "autopilot": {
        "label": "Max Autopilot",
        "icon": "🤖",
        "short": "Automate everything safe end-to-end",
    },
    "verify_links": {
        "label": "Click & Verify Links",
        "icon": "⚡",
        "short": "Locate verification emails & complete opt-out/verify clicks",
    },
    "research_check": {
        "label": "Check Status & Sweep",
        "icon": "🔍",
        "short": "Read-only sweep of Gmail, Fastmail, Texts, Drive & portals",
    },
    "draft_comms": {
        "label": "Draft / Review Comms",
        "icon": "✉️",
        "short": "Inspect threads & stage polished ready-to-send drafts",
    },
    "browser_copilot": {
        "label": "Browser Co-Pilot",
        "icon": "🌐",
        "short": "Open portals, inspect status & prefill forms up to Submit",
    },
    "call_prep": {
        "label": "Call & Action Sheet",
        "icon": "📞",
        "short": "Verify latest updates + compile exact phone/script cheat-sheet",
    },
    "full_sync": {
        "label": "Full AI Delta Sync",
        "icon": "🔄",
        "short": "Sync Gmail, Drive, Calendar, Fastmail, Texts, Keep & triage",
    },
    "inbox_clean": {
        "label": "AI Deep Inbox Zero",
        "icon": "🧹",
        "short": "Semantically archive non-actionable Gmail, Fastmail & Texts",
    },
    "custom": {
        "label": "Custom Instruction",
        "icon": "✏️",
        "short": "Run agent with your exact custom directive",
    },
}

FRIENDLY_TOOL_MAP: List[Tuple[str, str]] = [
    ("life_action_complete", "Marking Life OS item complete"),
    ("life_action_upsert", "Updating Life OS action item"),
    ("life_obligation_upsert", "Updating Life Vault card"),
    ("life_search", "Searching Life OS archive"),
    ("life_briefing", "Reading Life OS briefing"),
    ("life_sync_peers", "Syncing across peer workstations"),
    ("life_sync_local", "Syncing local channels"),
    ("life_correspondence_triage", "Triaging new signals"),
    ("life_cleaner_scan", "Scanning inboxes for non-actionable clutter"),
    ("life_cleaner_execute", "Archiving non-actionable messages"),
    ("life_cleaner_record_external", "Logging archived Gmail items for Undo"),
    ("life_cleaner_undo", "Restoring archived message to Inbox"),
    ("life_cleaner_config", "Reading Inbox Cleaner rules & settings"),
    ("fastmail_search", "Searching Fastmail"),
    ("fastmail_read_thread", "Reading Fastmail thread"),
    ("fastmail_create_draft", "Staging Fastmail draft"),
    ("beeper_", "Checking Beeper texts"),
    ("keep_", "Checking Google Keep"),
    ("ccpa_", "Updating Privacy Counsel CCPA ledger"),
    ("debt_case_", "Checking Privacy debt cases"),
    ("privacy_", "Querying Privacy Counsel"),
    ("memory_", "Checking Cortex Memory"),
    ("browser_subagent", "Running Browser automation"),
    ("open_browser_url", "Opening web page in browser"),
    ("browser_click", "Clicking element in browser"),
    ("browser_input", "Filling form field in browser"),
    ("read_browser_page", "Inspecting web page"),
    ("search_web", "Searching the web"),
    ("read_url_content", "Reading web URL"),
    ("peer_ask", "Delegating to peer workstation"),
    ("peer_exec", "Running command on peer workstation"),
    ("ts_", "Checking Tailscale status"),
    ("pixel_", "Checking mobile device bridge"),
    ("invoke_subagent", "Launching specialist subagent"),
    ("run_command", "Running CLI / OAuth tool"),
    ("read_file", "Reading local file"),
    ("view_file", "Inspecting file"),
    ("write_to_file", "Saving output artifact"),
    ("write_file", "Saving output artifact"),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hostname_id() -> str:
    override = (os.environ.get("LIFE_OS_HOST") or "").strip()
    if override:
        return override
    try:
        peers_file = Path.home() / ".config" / "antigravity-mesh" / "peers.json"
        if peers_file.exists():
            self_name = (json.loads(peers_file.read_text(encoding="utf-8")).get("self") or "").strip()
            if self_name:
                return self_name
    except Exception:
        pass
    return socket.gethostname().split(".")[0].lower() or "local"


def friendly_tool_name(raw_name: str) -> str:
    low = (raw_name or "").lower()
    for needle, label in FRIENDLY_TOOL_MAP:
        if needle in low:
            return label
    cleaned = re.sub(r"^mcp_[^_]+_[^_]+_", "", raw_name or "tool")
    return cleaned.replace("_", " ").strip().title() or "Running tool"


def enriched_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # Strip parent conversation vars so spawned agy runs as a clean independent session
    for k in (
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_TRAJECTORY_ID",
        "ANTIGRAVITY_SOURCE_METADATA",
    ):
        env.pop(k, None)
    home = str(Path.home())
    if IS_WINDOWS:
        prepend = [
            rf"{home}\.local\bin",
            rf"{home}\AppData\Local\agy\bin",
            rf"{home}\AppData\Local\Programs\Python\Python313",
            rf"{home}\AppData\Local\Programs\Python\Python313\Scripts",
            rf"{home}\AppData\Local\Microsoft\WinGet\Links",
            rf"{home}\AppData\Roaming\npm",
            r"C:\Program Files\nodejs",
            r"C:\Program Files\Git\cmd",
            r"C:\Program Files\Tailscale",
            r"C:\Program Files\1Password CLI",
        ]
        cur = [p for p in env.get("PATH", "").split(";") if p]
        env["PATH"] = ";".join(dict.fromkeys(prepend + cur))
    else:
        prepend = [
            f"{home}/.local/bin",
            "/usr/local/bin",
        ]
        cur = [p for p in env.get("PATH", "/usr/bin:/bin").split(":") if p]
        env["PATH"] = ":".join(dict.fromkeys(prepend + cur))
    return env


def find_agy_bin(env: Optional[Dict[str, str]] = None) -> Optional[str]:
    e = env or enriched_env()
    explicit = (e.get("AGY_BIN") or "").strip()
    if explicit and Path(explicit).exists():
        return explicit
    found = shutil.which("agy", path=e.get("PATH"))
    if found:
        return found
    home = Path.home()
    candidates: List[Path] = (
        [
            home / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
            home / ".local" / "bin" / "agy.exe",
            home / ".local" / "bin" / "agy.cmd",
            home / ".gemini" / "bin" / "agy.exe",
        ]
        if IS_WINDOWS
        else [
            home / ".local" / "bin" / "agy",
            Path("/usr/local/bin/agy"),
        ]
    )
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def open_db(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "life_os.db"
    conn = sqlite3.connect(str(db_path), timeout=25.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 25000")
    ensure_agent_schema(conn)
    return conn


def ensure_agent_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS agent_runs (
            run_id TEXT PRIMARY KEY,
            action_slug TEXT NOT NULL,
            action_title TEXT NOT NULL DEFAULT '',
            playbook TEXT NOT NULL DEFAULT 'autopilot',
            execution_mode TEXT NOT NULL DEFAULT 'background',
            host TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued',
            pid INTEGER DEFAULT NULL,
            conversation_id TEXT NOT NULL DEFAULT '',
            prompt TEXT NOT NULL DEFAULT '',
            current_step TEXT NOT NULL DEFAULT '',
            steps_json TEXT NOT NULL DEFAULT '[]',
            result_md TEXT NOT NULL DEFAULT '',
            handoff_md TEXT NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            duration_ms INTEGER DEFAULT NULL,
            tokens_total INTEGER DEFAULT NULL,
            started_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            finished_at TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_agent_runs_slug ON agent_runs(action_slug, started_at DESC);
        CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status, updated_at DESC);
        """
    )
    # Non-breaking optional column on action_items for custom per-item hints
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(action_items)").fetchall()}
        if cols and "automation_hint" not in cols:
            conn.execute("ALTER TABLE action_items ADD COLUMN automation_hint TEXT NOT NULL DEFAULT ''")
    except Exception:
        pass
    conn.commit()


def pid_is_alive(pid: Optional[int]) -> bool:
    if not pid or pid <= 0:
        return False
    if IS_WINDOWS:
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def kill_pid_tree(pid: Optional[int]) -> None:
    if not pid or pid <= 0:
        return
    if IS_WINDOWS:
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(int(pid))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
        except Exception:
            pass
    else:
        try:
            os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
            time.sleep(0.4)
            if pid_is_alive(pid):
                os.killpg(os.getpgid(int(pid)), signal.SIGKILL)
        except Exception:
            try:
                os.kill(int(pid), signal.SIGKILL)
            except Exception:
                pass


def reconcile_runs(conn: sqlite3.Connection) -> int:
    """Mark any locally orphaned 'queued'/'running' runs whose PID died as 'failed'."""
    local_host = hostname_id()
    now_iso = utc_now_iso()
    rows = conn.execute(
        "SELECT run_id, pid, host, status, updated_at FROM agent_runs WHERE status IN ('queued', 'running')"
    ).fetchall()
    cleaned = 0
    for r in rows:
        if r["host"] and r["host"] != local_host:
            continue
        pid = r["pid"]
        # Give freshly queued runs up to 20s to populate PID
        if r["status"] == "queued" and not pid:
            try:
                upd = datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00"))
                age = (datetime.now(timezone.utc) - upd).total_seconds()
                if age < 20:
                    continue
            except Exception:
                continue
        if not pid or not pid_is_alive(pid):
            conn.execute(
                """
                UPDATE agent_runs
                SET status = 'failed',
                    error = CASE WHEN error = '' THEN 'Worker process exited unexpectedly before completion.' ELSE error END,
                    current_step = 'Interrupted',
                    updated_at = ?,
                    finished_at = CASE WHEN finished_at = '' THEN ? ELSE finished_at END
                WHERE run_id = ?
                """,
                (now_iso, now_iso, r["run_id"]),
            )
            cleaned += 1
    if cleaned:
        conn.commit()
    return cleaned


def classify_action_automation(action: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministically score how automatable a Life OS to-do is and pick tailored click actions."""
    title = str(action.get("title") or "")
    summary = str(action.get("summary") or "")
    next_step = str(action.get("next_step") or "")
    tags = str(action.get("tags") or "")
    domain = str(action.get("domain") or "")
    owner = str(action.get("owner") or "user")
    status = str(action.get("status") or "open")
    blob = f"{title} {summary} {next_step} {tags}".lower()

    refs: List[Dict[str, Any]] = []
    try:
        refs = json.loads(action.get("source_refs") or "[]")
    except Exception:
        refs = []
    has_web = any((r.get("url") or "").startswith("http") and "mail.google.com" not in (r.get("url") or "") for r in refs)
    has_gmail_or_draft = (
        "draft" in blob
        or "r-" in blob
        or "gmail" in blob
        or "fastmail" in blob
        or any(r.get("source") in ("gmail", "fastmail") or r.get("type") in ("gmail", "fastmail") for r in refs)
    )
    has_phone = bool(re.search(r"\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b", blob)) or " call " in f" {blob} "
    has_verify_links = "verification link" in blob or "verify links" in blob or "expiring" in blob and "link" in blob
    has_otp_or_login = any(k in blob for k in ("otp", "totp", "2fa", "login.gov", "password", "passkey", "captcha"))
    has_in_person = any(k in blob for k in ("appointment", "bring originals", "in-person"))

    # Base score & primary playbook selection
    if has_verify_links:
        score = 95
        primary_playbook = "verify_links"
        primary_cta = "⚡ Click & Verify Links"
        hint = "Agent finds all verification emails, opens links in browser, confirms completion & updates Life OS."
    elif "privacy" in blob and ("ccpa" in blob or "opt-out" in blob or "draft" in blob):
        score = 88
        primary_playbook = "autopilot"
        primary_cta = "🤖 Run Privacy Sweep"
        hint = "Agent audits open CCPA cases, checks/prepares drafts, handles portal opt-outs & flags only CAPTCHA/DOB gates."
    elif status == "waiting" and not has_in_person:
        score = 90
        primary_playbook = "research_check"
        primary_cta = "🔍 Check Status Now"
        hint = "Agent sweeps Gmail, Fastmail, Beeper & tracking/portals for new updates and advances the item automatically."
    elif has_gmail_or_draft and any(k in blob for k in ("draft", "reply", "thread", "support", "foia", "records", "consult")):
        score = 85
        primary_playbook = "autopilot"
        primary_cta = "🤖 Check & Prep Action"
        hint = "Agent reads full threads/drafts, checks portals/attachments, polishes ready-to-send drafts & gives 1-click summary."
    elif owner == "agent" or domain in ("privacy_security", "foia_records", "system_infra"):
        score = 85
        primary_playbook = "autopilot"
        primary_cta = "🤖 Automate"
        hint = "Agent executes checks, portal steps, drafts & status updates automatically."
    elif has_in_person:
        score = 60
        primary_playbook = "autopilot"
        primary_cta = "📋 Verify & Prep Packet"
        hint = "Agent checks Drive docs, verifies residency proofs, prints/compiles checklist & checks cancellation slots."
    elif has_phone and not has_web:
        score = 65
        primary_playbook = "call_prep"
        primary_cta = "📞 Check & Build Call Sheet"
        hint = "Agent checks all inboxes/tracking first, then compiles exact phone #, hours, case IDs & 30-second script."
    elif has_web or domain in ("benefits_id", "unemployment", "finance_billing", "housing_auto"):
        score = 72 if has_otp_or_login else 82
        primary_playbook = "autopilot"
        primary_cta = "🤖 Automate + Prefill"
        hint = "Agent gathers Drive/Vault/email facts, opens portals & prefills up to any OTP/CAPTCHA/Submit gate."
    else:
        score = 75
        primary_playbook = "autopilot"
        primary_cta = "🤖 Automate"
        hint = "Agent gathers all cross-channel context, executes safe steps & prepares exact next action."

    if score >= 82:
        level = "high"
        badge = f"🤖 {score}% Auto"
    elif score >= 65:
        level = "medium"
        badge = f"⚡ {score}% Auto+Gate"
    else:
        level = "prep"
        badge = f"📋 {score}% Prep"

    # Build context-aware secondary playbooks menu
    quick: List[Dict[str, str]] = []
    seen: set[str] = set()

    def add_pb(pb: str) -> None:
        if pb in seen or pb not in PLAYBOOK_META:
            return
        seen.add(pb)
        m = PLAYBOOK_META[pb]
        quick.append({"id": pb, "icon": m["icon"], "label": m["label"], "short": m["short"]})

    add_pb(primary_playbook)
    add_pb("autopilot")
    add_pb("research_check")
    if has_gmail_or_draft or domain in ("comms_people", "legal_debt", "foia_records", "privacy_security", "finance_billing"):
        add_pb("draft_comms")
    if has_web or has_verify_links or domain in ("benefits_id", "unemployment", "privacy_security", "housing_auto", "finance_billing"):
        add_pb("browser_copilot")
    if has_phone:
        add_pb("call_prep")
    add_pb("custom")

    return {
        "level": level,
        "score": score,
        "badge": badge,
        "primary_playbook": primary_playbook,
        "primary_cta": primary_cta,
        "hint": (action.get("automation_hint") or "").strip() or hint,
        "playbooks": quick,
    }


def _collect_context_for_action(
    conn: sqlite3.Connection, data_dir: Path, action: Dict[str, Any]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], str]:
    slug = action["slug"]

    # 1. Linked correspondence + keyword matches
    linked = [
        dict(r)
        for r in conn.execute(
            """
            SELECT source, external_id, thread_id, timestamp, sender_or_owner,
                   title_or_subject, substr(snippet_or_body, 1, 320) AS snippet_or_body,
                   labels_or_path, url
            FROM correspondence_index
            WHERE linked_action_slug = ?
            ORDER BY timestamp DESC LIMIT 6
            """,
            (slug,),
        ).fetchall()
    ]
    seen_ids = {(r["source"], r["external_id"]) for r in linked}

    # Add up to 4 FTS matches on strong tokens from tags/title
    stop_words = {
        "with", "from", "that", "this", "have", "check", "review", "confirm", "verify",
        "update", "status", "active", "open", "email", "draft", "drafts", "links",
        "support", "case", "claim", "account", "portal", "action", "follow", "final",
        "complete", "finish", "send", "click", "read", "next", "step", "items", "queue",
        "track", "pending", "expiring", "optional", "replies", "decide", "register",
    }
    tokens = [
        t
        for t in re.findall(r"[A-Za-z0-9]{4,}", f"{action.get('tags', '')} {action.get('title', '')}")
        if t.lower() not in stop_words
    ]
    if tokens and len(linked) < 7:
        fts_or = " OR ".join(f'"{t}"*' for t in list(dict.fromkeys(tokens))[:5])
        try:
            extra = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT c.source, c.external_id, c.thread_id, c.timestamp, c.sender_or_owner,
                           c.title_or_subject, substr(c.snippet_or_body, 1, 260) AS snippet_or_body,
                           c.labels_or_path, c.url
                    FROM correspondence_fts f
                    JOIN correspondence_index c ON c.id = f.rowid
                    WHERE correspondence_fts MATCH ?
                    ORDER BY bm25(correspondence_fts), c.timestamp DESC LIMIT 6
                    """,
                    (fts_or,),
                ).fetchall()
            ]
            for r in extra:
                key = (r["source"], r["external_id"])
                if key not in seen_ids and len(linked) < 8:
                    seen_ids.add(key)
                    linked.append(r)
        except Exception:
            pass

    # 2. Matching Life Vault cards
    vault_rows: List[Dict[str, Any]] = []
    dom_cat_map = {
        "unemployment": ("unemployment",),
        "benefits_id": ("benefits", "id_residency"),
        "legal_debt": ("legal_case",),
        "foia_records": ("foia_case", "key_document"),
        "housing_auto": ("insurance_auto",),
        "finance_billing": ("finance",),
    }
    cats = dom_cat_map.get(action.get("domain", ""), ())
    all_vault = [dict(r) for r in conn.execute("SELECT * FROM obligations_and_accounts ORDER BY updated_at DESC").fetchall()]
    kw_set = {t.lower() for t in tokens[:8] if len(t) >= 5}
    for v in all_vault:
        vblob = f"{v['name']} {v['identifier']} {v['details']}".lower()
        if v["category"] in cats or (kw_set and any(k in vblob for k in kw_set)):
            vault_rows.append(v)
        if len(vault_rows) >= 5:
            break

    # 3. Recent action_events & previous agent runs
    events = [
        dict(r)
        for r in conn.execute(
            "SELECT event_type, detail, created_at FROM action_events WHERE action_slug = ? ORDER BY id DESC LIMIT 5",
            (slug,),
        ).fetchall()
    ]
    prev_runs = [
        dict(r)
        for r in conn.execute(
            """
            SELECT run_id, playbook, status, started_at, substr(result_md, 1, 700) AS result_md,
                   substr(handoff_md, 1, 400) AS handoff_md
            FROM agent_runs
            WHERE action_slug = ? AND status IN ('completed', 'needs_input')
            ORDER BY started_at DESC LIMIT 2
            """,
            (slug,),
        ).fetchall()
    ]

    # 4. Sibling Privacy Counsel context if relevant
    sibling_note = ""
    if action.get("domain") in ("privacy_security", "legal_debt"):
        priv_db = data_dir / "privacy_cases.db"
        if priv_db.exists():
            try:
                pc = sqlite3.connect(f"file:{priv_db}?mode=ro", uri=True, timeout=5.0)
                pc.row_factory = sqlite3.Row
                if action.get("domain") == "privacy_security":
                    ccpa = pc.execute(
                        "SELECT broker, status, deadline_45d, next_action FROM ccpa_cases "
                        "WHERE status NOT IN ('completed','verified_removed') ORDER BY deadline_45d ASC LIMIT 12"
                    ).fetchall()
                    if ccpa:
                        lines = [f"- {r['broker']} [{r['status']}] due {r['deadline_45d']}: {r['next_action']}" for r in ccpa]
                        sibling_note = "Open Privacy Counsel CCPA Queue (top 12):\n" + "\n".join(lines)
                else:
                    debts = pc.execute(
                        "SELECT collector_name, original_creditor, claimed_balance, status, is_time_barred, next_action "
                        "FROM debt_collector_cases ORDER BY id ASC LIMIT 8"
                    ).fetchall()
                    if debts:
                        lines = [
                            f"- {r['collector_name']} ({r['original_creditor']}, {r['claimed_balance']}) [{r['status']}, time_barred={r['is_time_barred']}]: {r['next_action']}"
                            for r in debts
                        ]
                        sibling_note = "Privacy Counsel Debt Cases:\n" + "\n".join(lines)
                pc.close()
            except Exception:
                pass

    return linked, vault_rows, events, prev_runs, sibling_note


def build_agent_prompt(
    conn: sqlite3.Connection,
    data_dir: Path,
    slug: str,
    playbook: str = "autopilot",
    instruction: str = "",
    is_followup: bool = False,
) -> Tuple[str, str]:
    """Return (action_title, rich_prompt) for either a Life OS to-do or __full_sync__."""
    if slug == "__inbox_clean__":
        import life_cleaner as lc
        cfg = lc.get_cleaner_config(conn)
        rules = lc.list_cleaner_rules(conn)
        ch_cfg = cfg.get("channels") or {}
        enabled_ch = [c for c in ("gmail", "fastmail", "beeper") if ch_cfg.get(c, True)]
        mark_read = bool(cfg.get("mark_read_on_archive", True))
        mode = cfg.get("mode", "action_only")
        min_age = int(cfg.get("min_age_minutes") or 10)
        rem_lbls = "INBOX,UNREAD" if mark_read else "INBOX"
        wl = [f"{r['pattern']} ({r['channel']})" for r in rules if r["rule_type"] == "never_archive"]
        al = [f"{r['pattern']} ({r['channel']})" for r in rules if r["rule_type"] == "always_archive"]
        title = f"AI Deep Inbox Zero Sweep ({', '.join(c.title() for c in enabled_ch) or 'All Channels'})"
        if instruction and ("batch-modify" in instruction or "add-label" in instruction):
            # Direct targeted Gmail archive/restore micro-job triggered by UI button
            prompt = f"""You are executing a targeted **Life OS Inbox Cleaner** Gmail operation on `{hostname_id()}`.

{instruction}

Rules:
- Execute immediately without asking confirmation. NEVER trash or delete messages (archive/restore labels only).
- End with:
## Completed Automatically
- Exact Gmail IDs archived/restored and count.
## Needs Your Action
None — 100% completed.
"""
            return title, prompt

        prompt = f"""You are executing an autonomous **Life OS AI Deep Inbox Zero Sweep** on `{hostname_id()}`.

### Goal
Archive EVERYTHING that does **NOT** require the user's action across enabled channels (**{', '.join(enabled_ch)}**), leaving ONLY genuine action-needed items, active replies, and real human conversations in Inbox!

### Active Cleaner Settings
- **Mode**: `{mode}` (`action_only` = archive promos, newsletters, OTPs, shortcodes, purchase receipts, shipping notices, routine statements, CSAT surveys, auto-acks, and already-resolved/completed confirmations; `conservative` = strictly junk/OTPs/shortcodes/promos/surveys; `aggressive` = strict action-only)
- **Mark Read on Archive**: `{mark_read}` (Gmail `--remove-labels "{rem_lbls}"`)
- **Freshness Grace Window**: Keep anything arrived `< {min_age} minutes` ago (never hide a live OTP/text).
- **VIP Never-Archive Whitelist**: {', '.join(wl) if wl else 'None'}
- **Always-Archive Rules**: {', '.join(al) if al else 'None'}
{f'### Additional User Instruction{chr(10)}{instruction}' if instruction else ''}

### Strict Safety Invariants (HARD RULES)
1. **ARCHIVE ONLY — NEVER DELETE OR TRASH**: Never run `gmail mutate trash` or delete anything. Archiving is 100% lossless & undoable.
2. **PROTECT REAL HUMANS & ACTION-REQUIRED ITEMS**:
   - **Beeper Texts**: NEVER archive real human 1:1 or group chats (family, friends, colleagues, saved contacts), pinned chats, `Note to self`, or unresolved security/medical alerts. Archive automated 3–6 digit shortcodes, expired OTPs, parking/review/survey/carrier/promo bots!
   - **Gmail & Fastmail**: NEVER archive drafts, starred/flagged emails, expiring verification/opt-out links, emails saying "needs attention / further information needed / haven't heard back / will auto-close", unresolved security alerts (e.g. "2FA turned off", "unrecognized device"), active legal, government, agency, or benefits replies requiring action, or personal human emails awaiting a reply.
   - **DO ARCHIVE (Non-Actionable)**: expired OTP/passkey codes, marketing/promos/newsletters, CSAT surveys, purchase receipts, shipping alerts, routine monthly statements & daily market digests, automated "We received your complaint/message/request" acknowledgments, completed confirmations ("We have deleted your account", "passkey added", "password changed", routine OAuth access notices).

### Execution Steps
1. **Gmail** (if `gmail` enabled):
   - Run `gmail readonly read "in:inbox" --max 35` (and `gmail readonly search "in:inbox" --max 60` if >35 messages) to inspect subjects, senders, and bodies.
   - Classify each message semantically into **ARCHIVE** vs **KEEP**.
   - Archive the non-actionable Gmail IDs in 1–2 batch calls: `gmail mutate batch-modify "ID1,ID2,..." --remove-labels "{rem_lbls}"`
   - Log EVERY archived Gmail item via `life_cleaner_record_external(trigger="ai_deep_clean", mode="{mode}", scanned_count=..., kept_count=..., items=[{{"channel":"gmail","external_id":...,"thread_id":...,"sender":...,"subject":...,"bucket":...,"reason":...}}, ...])` so the user has 1-click Undo in Life OS!
2. **Fastmail & Beeper Texts** (if `fastmail` / `beeper` enabled):
   - Call `life_cleaner_scan(channels=[...], mode="{mode}")` to see every live Fastmail Inbox email and Beeper unarchived chat.
   - For any ambiguous Fastmail email (especially privacy/support replies), semantically judge whether it's already resolved/no-action-needed vs truly actionable.
   - Call `life_cleaner_execute(items=[...], trigger="ai_deep_clean", mode="{mode}")` passing the exact approved non-actionable Fastmail & Beeper items!
3. **Bonus**: If you spot a brand-new high-priority actionable email/text not yet tracked in Life OS, upsert it via `life_action_upsert`.
4. Call `life_sync_peers` so configured peer workstations share the updated cleanup log and Undo ledger.
5. End your reply with these exact two headings:
## Completed Automatically
- Per-channel counts (`Gmail: X archived / Y kept`, `Fastmail: X archived / Y kept`, `Texts: X archived / Y kept`)
- Crisp bullet summary of archived categories + exact list of **Kept in Inbox (Action Needed)** items so the user can see their clean inbox at a glance!
## Needs Your Action
None — 100% completed. (Or list only concrete urgent Kept items needing a reply today.)
"""
        return title, prompt

    if slug == "__full_sync__":
        title = "Full Life OS AI Delta Sync (Gmail + Drive + Calendar + Fastmail + Texts + Keep)"
        script_p = str(SCRIPT_DIR / "life_ingest.py")
        prompt = f"""You are executing an autonomous **Life OS Full Delta Sync** triggered from the Life OS Command Center.

Execute these steps end-to-end right now without asking for confirmation:
1. Run the cross-platform delta ingestor inside your agent shell (where `gmail`, `gdrive`, and `gcalendar` OAuth CLIs are available):
   `python "{script_p}" --delta --data-dir "{data_dir}"` (or `python3` on macOS/Linux).
2. Call `life_correspondence_triage(action="list", min_score=55, limit=30)` to inspect newly arrived high-signal emails, texts, and modified Drive files.
3. For any genuinely new real-life deadline, verification link, bill, agency message, or status confirmation:
   - Update existing matching actions via `life_action_upsert` or mark completed via `life_action_complete` if verified receipt/confirmation proves completion.
   - Promote genuinely new actionable items via `life_action_upsert`.
   - Mark processed signals `triaged` or `linked` via `life_correspondence_triage(action="set_status", ...)` so the inbox queue stays clean.
4. Call `life_sync_peers` to bidirectionally sync with any configured peer workstations.
5. End your reply with:
   ## Completed Automatically
   (Exact counts synced per channel, newly promoted/updated/completed actions, peer sync status)
   ## Needs Your Action
   None — 100% completed. (Or list only concrete urgent items requiring personal action.)
"""
        if instruction:
            prompt += f"\nAdditional User Directive: {instruction}\n"
        return title, prompt

    row = conn.execute("SELECT * FROM action_items WHERE slug = ?", (slug,)).fetchone()
    if not row:
        raise ValueError(f"Action item not found: {slug}")
    action = dict(row)
    title = action["title"]

    if is_followup:
        prompt = f"""Continuing work on Life OS action item `{slug}`: **{title}**.

User Follow-Up Instruction / Input:
{instruction or 'Continue automating the remaining steps as far as safely possible.'}

Rules:
- Execute the user's explicit instruction directly using all available tools (if the user explicitly authorized sending a staged draft or taking an external action, execute it now and verify confirmation).
- Immediately update Life OS via `life_action_complete` (if 100% finished) or `life_action_upsert` (updating `status`, `next_step`, `summary`, `event_note`) before finishing.
- End your response with these exact two headings:
## Completed Automatically
(Verified actions taken, IDs/receipts/drafts/URLs)
## Needs Your Action
(Only concrete remaining steps for the user, or literally `None — 100% completed.`)
"""
        return title, prompt

    linked, vault_rows, events, prev_runs, sibling_note = _collect_context_for_action(conn, data_dir, action)

    playbook_directives = {
        "autopilot": (
            "**MODE: MAX AUTOPILOT** — Automate EVERY safe step end-to-end right now! "
            "Read all linked Gmail/Fastmail/Beeper/Drive/Keep threads, check live portal/tracking statuses, "
            "click safe privacy verification/opt-out links, prefill web forms up to Submit/CAPTCHA/OTP, "
            "stage polished Gmail/Fastmail/Beeper drafts (or review existing drafts), verify 1Password Bot vault entries if needed, "
            "and update the Life OS action item (`life_action_upsert` / `life_action_complete`) with your verified progress."
        ),
        "verify_links": (
            "**MODE: CLICK & VERIFY LINKS** — Search Gmail and Fastmail immediately for every verification/confirmation email "
            "referenced by this task. Extract the exact verification URLs, open each one using the `browser` subagent (or HTTP check if appropriate), "
            "complete safe non-CAPTCHA verification clicks, capture confirmation status for each vendor, and mark this Life OS item `done` "
            "(or update `next_step` with ONLY any link blocked by CAPTCHA or already expired)."
        ),
        "research_check": (
            "**MODE: LIVE STATUS SWEEP (READ-ONLY)** — Do NOT send emails, submit forms, or make external mutations. "
            "Sweep Gmail, Fastmail, Beeper texts, Google Drive, Google Keep, and any referenced public tracking/status URLs "
            "to determine the exact current ground truth as of today. Update the Life OS item (`life_action_upsert` / `life_action_complete`) "
            "with fresh findings and crisp next steps."
        ),
        "draft_comms": (
            "**MODE: DRAFT & PREP COMMS** — Read all relevant email/text threads and inspect any existing staged drafts. "
            "Verify every case number, date, dollar amount, and attachment against Life Vault / Drive / Privacy Counsel. "
            "Create or update crisp, legally/factually airtight **Drafts** in Gmail/Fastmail/Beeper (do NOT send unless explicitly told below). "
            "Update Life OS with exact draft IDs and a 10-second approval summary."
        ),
        "browser_copilot": (
            "**MODE: BROWSER CO-PILOT** — Gather all needed account/case details from Life OS, Vault, Drive, and 1Password Bot vault first. "
            "Use the `browser` subagent to navigate to the target portal(s), inspect current status, download any ready PDFs/notices, "
            "and prefill forms as far as possible, stopping cleanly ONLY at login 2FA/OTP, CAPTCHA, payment, or final binding Submit."
        ),
        "call_prep": (
            "**MODE: CALL & ACTION CHEAT-SHEET** — First check Gmail, Fastmail, Beeper, and tracking URLs in case the issue already resolved or updated! "
            "Then compile an ultra-crisp 30-second Call Cheat-Sheet: exact phone numbers, business hours in local time, menu tree tips, "
            "account/tracking/case numbers, exact verified facts, and a 3-sentence verbatim script. Save key updates back to Life OS."
        ),
        "custom": (
            "**MODE: CUSTOM DIRECTIVE** — Follow the user's custom instruction below with maximum verified autonomy, "
            "and update Life OS (`life_action_upsert` / `life_action_complete`) with the outcome."
        ),
    }

    pb_text = playbook_directives.get(playbook, playbook_directives["autopilot"])

    parts: List[str] = [
        f"You are Antigravity executing an autonomous **Life OS Action Agent** run on `{hostname_id()}`.",
        f"\n{pb_text}",
        "\n### Target Life OS To-Do",
        f"- **Slug**: `{slug}`",
        f"- **Title**: {title}",
        f"- **Domain**: `{action.get('domain')}` | **Priority**: `{action.get('priority')}` | **Status**: `{action.get('status')}` | **Owner**: `{action.get('owner')}`",
    ]
    if action.get("due_date"):
        parts.append(f"- **Due Date**: `{action['due_date']}`")
    if action.get("amount_usd") is not None:
        parts.append(f"- **Amount**: `${action['amount_usd']:,.2f}`")
    if action.get("summary"):
        parts.append(f"- **Summary**: {action['summary']}")
    if action.get("next_step"):
        parts.append(f"- **Current Next Step**: {action['next_step']}")
    if action.get("source_refs") and action["source_refs"] != "[]":
        parts.append(f"- **Source Refs**: `{action['source_refs'][:1400]}`")
    if action.get("tags"):
        parts.append(f"- **Tags**: `{action['tags']}`")

    if instruction:
        parts.append(f"\n### User Explicit Instruction\n{instruction}")

    if vault_rows:
        parts.append("\n### Matching Life Vault Records")
        for v in vault_rows:
            line = f"- **{v['name']}** ({v['category']}, status={v['status']})"
            if v.get("identifier"):
                line += f" | ID: `{v['identifier']}`"
            if v.get("portal_url"):
                line += f" | Portal: {v['portal_url']}"
            if v.get("contact_info"):
                line += f" | Contact: {v['contact_info']}"
            if v.get("details"):
                line += f" — {v['details'][:220]}"
            parts.append(line)

    if linked:
        parts.append("\n### Linked / Matching Correspondence & Drive Docs")
        for c in linked:
            snip = (c.get("snippet_or_body") or "").replace("\n", " ")[:220]
            ref_id = c.get("external_id") or ""
            url = c.get("url") or ""
            parts.append(
                f"- [{c['source'].upper()} {(c.get('timestamp') or '')[:10]}] **{c.get('title_or_subject')}** "
                f"(from `{c.get('sender_or_owner')}`, id=`{ref_id}`{', url=' + url if url else ''}): {snip}"
            )

    if sibling_note:
        parts.append(f"\n### Sibling Ledger Context\n{sibling_note}")

    if prev_runs:
        parts.append("\n### Previous Agent Runs on This Item (Do Not Repeat Already-Finished Work)")
        for pr in prev_runs:
            parts.append(
                f"- Run `{pr['run_id']}` ({pr['playbook']}, {pr['status']} @ {pr['started_at']}): "
                f"{(pr.get('handoff_md') or pr.get('result_md') or '')[:350]}"
            )

    if events:
        parts.append("\n### Recent Audit Events")
        for ev in events[:4]:
            parts.append(f"- [{ev['created_at'][:16]}] `{ev['event_type']}`: {ev['detail'][:160]}")

    parts.append(
        """
### Sovereign Automation Contract (CRITICAL)
1. **Bias to Verified Execution**: Do not just restate the to-do or give generic advice. Use your live tools (`gmail` CLI, `fastmail-bridge`, `gdrive` CLI, `beeper-bridge`, `keep-bridge`, `browser` subagent, `op-bot` 1Password Bot vault, `privacy-counsel`, `cortex-memory`, `peer-mesh` to delegate platform-specific tools to configured peers, `search_web`, `run_command`) to actually DO the work!
2. **Safe Autonomous Scope**: Automatically read/search all channels, download/inspect Drive files, verify facts, check live portals/tracking, click harmless privacy/opt-out verification links, prefill web forms up to Submit, stage/update Gmail/Fastmail/Beeper **Drafts**, and update Life OS (`life_action_upsert` / `life_action_complete` / `life_obligation_upsert`).
3. **Hard Safety Pause Gate**: Pause and hand off cleanly ONLY before:
   - Sending an external legal/financial/personal email or message (UNLESS explicitly authorized in the User Explicit Instruction above)
   - Submitting payments, bank disputes, permanent account deletions, or signed legal filings
   - CAPTCHAs, missing SMS/TOTP 2FA codes, live phone calls, or physical mail/in-person tasks.
4. **Always Sync State Back to Life OS**:
   - If 100% done -> call `life_action_complete(slug="{slug}", status="done", note=...)`
   - If now waiting on an external response -> call `life_action_upsert(slug="{slug}", status="waiting", next_step=..., event_note=...)`
   - If partially automated with a quick remaining step -> call `life_action_upsert(slug="{slug}", status="in_progress", next_step=<EXACT crisp remaining step>, event_note=...)`
5. **Required Response Format** (the Life OS UI parses these two exact headings):
## Completed Automatically
- Bullet list of concrete verified actions completed, exact IDs/drafts/receipts/findings/URLs.
## Needs Your Action
- Exact concise remaining step(s) for the user (if any), OR literally write: `None — 100% completed.`
""".replace("{slug}", slug)
    )

    full = "\n".join(parts)
    if len(full) > MAX_PROMPT_CHARS:
        full = full[: MAX_PROMPT_CHARS - 200] + "\n\n[Context truncated for CLI length safety — use life_search/life_action_list if more detail needed.]"
    return title, full


def _extract_handoff(md: str) -> str:
    if not md:
        return ""
    m = re.search(r"(?:^|\n)##\s*Needs Your Action\s*\n(.*?)(?=\n##\s|\Z)", md, flags=re.IGNORECASE | re.DOTALL)
    if not m:
        return ""
    body = m.group(1).strip()
    low = re.sub(r"[^a-z0-9]+", " ", body.lower()).strip()
    if not body or low.startswith("none") or low in ("n a", "na", "nothing", "completed", "100 completed", "done"):
        return ""
    return body[:3000]


def _notify_user(title: str, body: str) -> None:
    """Lightweight non-focus-stealing OS notification when an autonomous Life OS run finishes."""
    clean_title = re.sub(r"[\r\n\"'`$<>]+", " ", title)[:80].strip()
    clean_body = re.sub(r"[\r\n\"'`$<>]+", " ", body)[:180].strip()
    if not clean_title:
        return
    try:
        if IS_MAC:
            subprocess.Popen(
                ["osascript", "-e", f'display notification "{clean_body}" with title "{clean_title}"'],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        elif IS_WINDOWS:
            xml_title = html.escape(clean_title, quote=True)
            xml_body = html.escape(clean_body, quote=True)
            ps = (
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
                "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
                "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument;"
                f"$xml.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{xml_title}</text><text>{xml_body}</text></binding></visual></toast>');"
                "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml);"
                "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Antigravity.LifeOS').Show($toast)"
            )
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
    except Exception:
        pass


def spawn_run(
    conn: sqlite3.Connection,
    data_dir: Path,
    *,
    slug: str,
    playbook: str = "autopilot",
    instruction: str = "",
    continue_run_id: str = "",
    model: str = "",
    effort: str = "high",
    timeout_sec: int = DEFAULT_TIMEOUT_SEC,
) -> Dict[str, Any]:
    ensure_agent_schema(conn)
    reconcile_runs(conn)

    active_cnt = conn.execute(
        "SELECT COUNT(*) FROM agent_runs WHERE status IN ('queued', 'running')"
    ).fetchone()[0]
    if active_cnt >= MAX_CONCURRENT_RUNS:
        raise ValueError(
            f"Already running {active_cnt} concurrent Life OS agents (max {MAX_CONCURRENT_RUNS}). "
            "Wait for one to finish or cancel an active run first."
        )

    conv_id = ""
    is_followup = False
    if continue_run_id:
        prev = conn.execute(
            "SELECT action_slug, conversation_id, playbook FROM agent_runs WHERE run_id = ?",
            (continue_run_id,),
        ).fetchone()
        if not prev:
            raise ValueError(f"Previous run not found: {continue_run_id}")
        if not slug:
            slug = prev["action_slug"]
        conv_id = prev["conversation_id"] or ""
        if conv_id:
            is_followup = True
        if not playbook or playbook == "autopilot":
            playbook = prev["playbook"] or "autopilot"

    if not slug:
        raise ValueError("slug is required")

    title, prompt = build_agent_prompt(
        conn, data_dir, slug, playbook=playbook, instruction=instruction, is_followup=is_followup
    )

    run_id = f"lrun-{uuid.uuid4().hex[:10]}"
    now_iso = utc_now_iso()
    host = hostname_id()
    init_steps = [{"ts": now_iso, "kind": "info", "label": f"Queued {PLAYBOOK_META.get(playbook, {}).get('label', playbook)}", "state": "DONE"}]

    conn.execute(
        """
        INSERT INTO agent_runs(
            run_id, action_slug, action_title, playbook, execution_mode, host,
            status, pid, conversation_id, prompt, current_step, steps_json,
            result_md, handoff_md, error, started_at, updated_at, finished_at
        )
        VALUES(?, ?, ?, ?, 'background', ?, 'queued', NULL, ?, ?, ?, ?, '', '', '', ?, ?, '')
        """,
        (
            run_id,
            slug,
            title,
            playbook,
            host,
            conv_id,
            prompt,
            "Launching Antigravity agent...",
            json.dumps(init_steps),
            now_iso,
            now_iso,
        ),
    )
    if slug not in ("__full_sync__", "__inbox_clean__"):
        conn.execute(
            "INSERT INTO action_events(action_slug, event_type, detail, created_at) VALUES(?, 'agent_started', ?, ?)",
            (slug, f"Launched {playbook} agent run {run_id}", now_iso),
        )
    conn.commit()

    logs_dir = data_dir / "life_agent_logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"{run_id}.log"

    cmd = [
        sys.executable,
        "-X",
        "utf8",
        str(Path(__file__).resolve()),
        "--run-id",
        run_id,
        "--data-dir",
        str(data_dir),
        "--timeout",
        str(max(60, min(int(timeout_sec or DEFAULT_TIMEOUT_SEC), 900))),
    ]
    if model:
        cmd.extend(["--model", model])
    if effort:
        cmd.extend(["--effort", effort])

    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "env": enriched_env(),
        "close_fds": True,
    }
    if IS_WINDOWS:
        flags = 0
        for attr in ("CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
            flags |= getattr(subprocess, attr, 0)
        popen_kwargs["creationflags"] = flags
    else:
        popen_kwargs["start_new_session"] = True

    with open(log_path, "wb") as lf:
        popen_kwargs["stdout"] = lf
        popen_kwargs["stderr"] = subprocess.STDOUT
        proc = subprocess.Popen(cmd, **popen_kwargs)

    conn.execute(
        "UPDATE agent_runs SET pid = ?, updated_at = ? WHERE run_id = ?",
        (proc.pid, utc_now_iso(), run_id),
    )
    conn.commit()

    return {
        "ok": True,
        "run_id": run_id,
        "action_slug": slug,
        "action_title": title,
        "playbook": playbook,
        "status": "queued",
        "host": host,
        "pid": proc.pid,
        "continuing_conversation": bool(conv_id),
        "log_path": str(log_path),
    }


def cancel_run(conn: sqlite3.Connection, run_id: str) -> Dict[str, Any]:
    row = conn.execute("SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
    if not row:
        raise ValueError(f"Run not found: {run_id}")
    if row["pid"]:
        kill_pid_tree(row["pid"])
    now_iso = utc_now_iso()
    conn.execute(
        """
        UPDATE agent_runs
        SET status = 'cancelled', current_step = 'Cancelled by user',
            updated_at = ?, finished_at = ?
        WHERE run_id = ?
        """,
        (now_iso, now_iso, run_id),
    )
    if row["action_slug"] not in ("__full_sync__", "__inbox_clean__"):
        conn.execute(
            "INSERT INTO action_events(action_slug, event_type, detail, created_at) VALUES(?, 'agent_cancelled', ?, ?)",
            (row["action_slug"], f"Cancelled agent run {run_id}", now_iso),
        )
    conn.commit()
    return {"ok": True, "run_id": run_id, "status": "cancelled"}


def execute_run_worker(run_id: str, data_dir: Path, model: str = "", effort: str = "high", timeout_sec: int = DEFAULT_TIMEOUT_SEC) -> int:
    """Worker entrypoint: runs `agy -p --output-format stream-json` and streams live progress to SQLite."""
    conn = open_db(data_dir)
    row = conn.execute("SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
    if not row:
        print(f"Run {run_id} not found", file=sys.stderr)
        conn.close()
        return 1
    if row["status"] == "cancelled":
        conn.close()
        return 0

    env = enriched_env()
    agy_bin = find_agy_bin(env)
    t0 = time.time()
    now_iso = utc_now_iso()

    if not agy_bin:
        conn.execute(
            "UPDATE agent_runs SET status='failed', error='agy binary not found in PATH', current_step='Error', updated_at=?, finished_at=? WHERE run_id=?",
            (now_iso, now_iso, run_id),
        )
        conn.commit()
        conn.close()
        return 1

    steps: List[Dict[str, Any]] = []
    try:
        steps = json.loads(row["steps_json"] or "[]")
    except Exception:
        steps = []

    def persist(
        *,
        status: Optional[str] = None,
        current_step: Optional[str] = None,
        conv_id: Optional[str] = None,
        result_md: Optional[str] = None,
        handoff_md: Optional[str] = None,
        error: Optional[str] = None,
        duration_ms: Optional[int] = None,
        tokens_total: Optional[int] = None,
        finished_at: Optional[str] = None,
    ) -> None:
        sets = ["steps_json = ?", "updated_at = ?"]
        vals: List[Any] = [json.dumps(steps[-40:]), utc_now_iso()]
        for col, val in (
            ("status", status),
            ("current_step", current_step),
            ("conversation_id", conv_id),
            ("result_md", result_md),
            ("handoff_md", handoff_md),
            ("error", error),
            ("duration_ms", duration_ms),
            ("tokens_total", tokens_total),
            ("finished_at", finished_at),
        ):
            if val is not None:
                sets.append(f"{col} = ?")
                vals.append(val)
        vals.append(run_id)
        conn.execute(f"UPDATE agent_runs SET {', '.join(sets)} WHERE run_id = ?", vals)
        conn.commit()

    steps.append({"ts": now_iso, "kind": "info", "label": f"Starting Antigravity ({hostname_id()})", "state": "ACTIVE"})
    persist(status="running", current_step="Starting Antigravity agent...")
    conn.execute("UPDATE agent_runs SET pid = ? WHERE run_id = ?", (os.getpid(), run_id))
    conn.commit()

    cmd = [agy_bin, "-p", row["prompt"], "--output-format", "stream-json", "--dangerously-skip-permissions"]
    if row["conversation_id"]:
        cmd.extend(["--conversation", row["conversation_id"]])
    if model:
        cmd.extend(["--model", model])
    if effort and not (model and any(e in model.lower() for e in ("low", "medium", "high", "xhigh", "max"))):
        cmd.extend(["--effort", effort])

    run_cwd = str(Path.home())
    proc_kwargs: Dict[str, Any] = {
        "cwd": run_cwd,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if IS_WINDOWS:
        proc_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    proc = subprocess.Popen(cmd, **proc_kwargs)
    timed_out = threading.Event()

    def _watchdog() -> None:
        if proc.poll() is None:
            timed_out.set()
            kill_pid_tree(proc.pid)

    timer = threading.Timer(float(timeout_sec), _watchdog)
    timer.daemon = True
    timer.start()

    stderr_chunks: List[str] = []

    def _drain_stderr() -> None:
        if proc.stderr:
            for sline in proc.stderr:
                stderr_chunks.append(sline)
                if len(stderr_chunks) > 200:
                    stderr_chunks.pop(0)

    t_err = threading.Thread(target=_drain_stderr, daemon=True)
    t_err.start()

    conv_id = row["conversation_id"] or ""
    text_chunks: List[str] = []
    final_response = ""
    final_ok: Optional[bool] = None
    tokens_total: Optional[int] = None
    step_idx_map: Dict[int, int] = {}
    last_text_flush = time.time()

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue

            etype = ev.get("event")
            if etype == "init":
                conv_id = str(ev.get("conversation_id") or conv_id)
                if steps and steps[-1]["state"] == "ACTIVE":
                    steps[-1]["state"] = "DONE"
                steps.append({"ts": utc_now_iso(), "kind": "init", "label": "Agent session ready — analyzing task", "state": "DONE"})
                persist(conv_id=conv_id, current_step="Analyzing task & gathering context...")

            elif etype == "step_update":
                su = ev.get("step_update") or {}
                if su.get("conversation_id") and not conv_id:
                    conv_id = str(su["conversation_id"])
                stype = su.get("step_type") or ""
                sstate = su.get("state") or ""
                sidx = su.get("step_index")
                if stype == "tool":
                    tname = su.get("tool_name") or (su.get("tool_info") or {}).get("name") or "tool"
                    flabel = friendly_tool_name(tname)
                    if sstate == "ACTIVE":
                        entry = {"ts": utc_now_iso(), "kind": "tool", "tool": tname, "label": flabel, "state": "ACTIVE"}
                        steps.append(entry)
                        if isinstance(sidx, int):
                            step_idx_map[sidx] = len(steps) - 1
                        persist(conv_id=conv_id or None, current_step=f"🔧 {flabel}...")
                    elif sstate == "DONE":
                        dur = su.get("duration_seconds")
                        dur_s = f" ({dur:.1f}s)" if isinstance(dur, (int, float)) else ""
                        if isinstance(sidx, int) and sidx in step_idx_map:
                            idx = step_idx_map[sidx]
                            if 0 <= idx < len(steps):
                                steps[idx]["state"] = "DONE"
                                steps[idx]["duration_s"] = round(float(dur), 1) if isinstance(dur, (int, float)) else None
                        else:
                            steps.append({"ts": utc_now_iso(), "kind": "tool", "tool": tname, "label": flabel, "state": "DONE"})
                        persist(conv_id=conv_id or None, current_step=f"✓ {flabel}{dur_s}")
                elif stype == "agent_response":
                    delta = su.get("text_delta") or ""
                    if delta:
                        text_chunks.append(delta)
                    if time.time() - last_text_flush >= 1.5 or sstate == "DONE":
                        last_text_flush = time.time()
                        preview = "".join(text_chunks).strip()
                        if preview:
                            persist(
                                conv_id=conv_id or None,
                                current_step="✍️ Writing verified action summary...",
                                result_md=preview[:32000],
                            )

            elif etype == "result":
                res = ev.get("result") or {}
                conv_id = str(res.get("conversation_id") or conv_id)
                final_response = str(res.get("response") or "".join(text_chunks)).strip()
                final_ok = str(res.get("status", "SUCCESS")).upper() == "SUCCESS"
                usage = res.get("usage") or {}
                if isinstance(usage.get("total_tokens"), int):
                    tokens_total = usage["total_tokens"]
    finally:
        timer.cancel()
        rc = proc.wait()
        t_err.join(timeout=3)

    dur_ms = int((time.time() - t0) * 1000)
    done_iso = utc_now_iso()
    stderr_txt = "".join(stderr_chunks).strip()

    # Check if cancelled mid-run
    cur_row = conn.execute("SELECT status FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
    if cur_row and cur_row["status"] == "cancelled":
        conn.close()
        return 0

    result_md = (final_response or "".join(text_chunks)).strip()
    if timed_out.is_set():
        steps.append({"ts": done_iso, "kind": "error", "label": f"Timed out after {timeout_sec}s", "state": "ERROR"})
        persist(
            status="failed",
            current_step=f"Timed out after {timeout_sec}s",
            conv_id=conv_id,
            result_md=result_md[:32000],
            error=f"Agent exceeded {timeout_sec}s timeout. You can continue this conversation via Follow-Up.",
            duration_ms=dur_ms,
            tokens_total=tokens_total,
            finished_at=done_iso,
        )
        _notify_user("Life OS Agent Timed Out", f"{row['action_title'][:90]}")
        conn.close()
        return 1

    ok = (rc == 0) and (final_ok is not False) and bool(result_md or rc == 0)
    if not ok:
        err_msg = (stderr_txt or f"agy exited with code {rc}")[-1500:]
        steps.append({"ts": done_iso, "kind": "error", "label": "Agent exited with error", "state": "ERROR"})
        persist(
            status="failed",
            current_step="Failed — see error details",
            conv_id=conv_id,
            result_md=result_md[:32000],
            error=err_msg,
            duration_ms=dur_ms,
            tokens_total=tokens_total,
            finished_at=done_iso,
        )
        _notify_user("Life OS Agent Failed", f"{row['action_title'][:90]}")
        conn.close()
        return 1

    handoff = _extract_handoff(result_md)
    final_status = "needs_input" if handoff else "completed"
    done_label = "Agent finished — quick handoff ready" if handoff else "Completed automatically"
    steps.append({"ts": done_iso, "kind": "done", "label": done_label, "state": "DONE"})
    persist(
        status=final_status,
        current_step=done_label,
        conv_id=conv_id,
        result_md=result_md[:48000],
        handoff_md=handoff,
        error="",
        duration_ms=dur_ms,
        tokens_total=tokens_total,
        finished_at=done_iso,
    )

    if row["action_slug"] not in ("__full_sync__", "__inbox_clean__"):
        ev_type = "agent_needs_input" if handoff else "agent_completed"
        ev_detail = f"Run {run_id} ({row['playbook']}) {final_status} in {dur_ms // 1000}s"
        conn.execute(
            "INSERT INTO action_events(action_slug, event_type, detail, created_at) VALUES(?, ?, ?, ?)",
            (row["action_slug"], ev_type, ev_detail, done_iso),
        )
        conn.commit()

    notif_title = "Life OS Agent Needs 1 Quick Step" if handoff else "Life OS Agent Completed"
    notif_body = f"{row['action_title'][:80]} ({dur_ms // 1000}s)"
    _notify_user(notif_title, notif_body)
    conn.close()
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Life OS Autonomous Agent Runner Worker")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--model", default="")
    parser.add_argument("--effort", default="high")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC)
    ns = parser.parse_args()
    rc = execute_run_worker(ns.run_id, _expand_path(ns.data_dir), model=ns.model, effort=ns.effort, timeout_sec=ns.timeout)
    sys.exit(rc)


if __name__ == "__main__":
    main()
