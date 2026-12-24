#!/usr/bin/env python3
"""
Cross-platform Antigravity Conversation Handoff, Side-Quest, Cross-Project Relay
& Event-Driven Triage Engine (`cortex` plugin).

Uses Antigravity's local Connect HTTP+JSON ConversationService API when running
inside an Antigravity session (ANTIGRAVITY_LS_ADDRESS + ANTIGRAVITY_CSRF_TOKEN):
  - Exact session model preservation (detects active/initial model from transcript.jsonl;
    never silently downgrades to flash; fails closed or falls back only within same family).
  - Structured Handoff Packet (`handoff.md` / unique slugged files) with auto-captured
    git state, Binary Verify Gate, Dead Ends / Do Not Repeat, Next Wave Scope, and
    secret redaction.
  - 4 operational modes:
      1. wave           : Context handoff to fresh conversation in same project (+ optional archive)
      2. side-quest     : Spin off parallel tangent/bug without archiving current session
      3. cross-project  : Resolve target project from ~/.gemini/config/projects/*.json + dual-repo git state
      4. triage         : Direct or queued Event-Driven Morning Triage (enqueue / queue / drain / scaffold-sidecar)

Subcommands:
  inspect           Inspect current session model, project, conversation & git snapshot
  projects          List registered Antigravity projects from ~/.gemini/config/projects/
  launch            Build a handoff packet and launch a new conversation via ConversationService
  enqueue           Headless event producer (zero Antigravity env needed) -> ~/.gemini/cortex/triage_queue/pending/
  queue             Inspect pending / dispatched triage queue items
  drain             Drain pending triage queue items into live Antigravity sidebar conversations
  scaffold-sidecar  Print or stage a disabled scheduled Antigravity morning-triage sidecar.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SERVICE_PREFIX = "/product.v1.ConversationService"

# Secret redaction patterns (aligned with cortex & sync.py hygiene rules)
_SECRET_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\bops_eyJ[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[opusr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bfmu1-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\baas_et/[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\btskey-[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\bsk-(?:proj-|ant-[A-Za-z0-9_-]+-)?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\btvly-[A-Za-z0-9_-]{15,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{15,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\baccess-(?:production|sandbox|development)-[0-9a-fA-F-]{20,}\b"),
    re.compile(r"\bcrsr_[0-9a-fA-F]{32,}\b"),
    re.compile(r"\bwhsec_[A-Za-z0-9+/=_-]{20,}\b"),
    re.compile(r"\bagy_mcp_[A-Za-z0-9_-]{24,}\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{20,}"),
    re.compile(r"(?i)((?:ANTIGRAVITY_CSRF_TOKEN|OP_SERVICE_ACCOUNT_TOKEN|API_KEY|AUTH_TOKEN|ACCESS_TOKEN)\s*[=:]\s*)[^\s\"']+"),
)

# Explicit human-friendly display name / shorthand -> ConversationService model ID
MODEL_DISPLAY_ALIASES: Dict[str, str] = {
    # Gemini 4 Neon
    "gemini neon (xhigh)": "gemini-4-neon-xhigh",
    "gemini 4 neon (xhigh)": "gemini-4-neon-xhigh",
    "gemini neon xhigh": "gemini-4-neon-xhigh",
    "gemini neon extra high": "gemini-4-neon-xhigh",
    "neon xhigh": "gemini-4-neon-xhigh",
    "neon extra high": "gemini-4-neon-xhigh",
    "neon-xhigh": "gemini-4-neon-xhigh",
    "gemini neon (high)": "gemini-4-neon-high",
    "gemini 4 neon (high)": "gemini-4-neon-high",
    "gemini neon high": "gemini-4-neon-high",
    "neon high": "gemini-4-neon-high",
    "neon": "gemini-4-neon-high",
    "gemini neon (medium)": "gemini-4-neon-medium",
    "gemini 4 neon (medium)": "gemini-4-neon-medium",
    "neon medium": "gemini-4-neon-medium",
    "gemini neon (low)": "gemini-4-neon-low",
    "gemini 4 neon (low)": "gemini-4-neon-low",
    "neon low": "gemini-4-neon-low",
    # Gemini 4 Carbon
    "gemini carbon (high)": "gemini-4-carbon-high",
    "gemini 4 carbon (high)": "gemini-4-carbon-high",
    "gemini carbon high": "gemini-4-carbon-high",
    "carbon high": "gemini-4-carbon-high",
    "carbon": "gemini-4-carbon-high",
    "gemini carbon (medium)": "gemini-4-carbon-medium",
    "gemini 4 carbon (medium)": "gemini-4-carbon-medium",
    "carbon medium": "gemini-4-carbon-medium",
    "gemini carbon (low)": "gemini-4-carbon-low",
    "gemini 4 carbon (low)": "gemini-4-carbon-low",
    "carbon low": "gemini-4-carbon-low",
    # Gemini Helium
    "gemini helium (xhigh)": "gemini-helium-tiered-high",
    "gemini helium (high)": "gemini-helium-high",
    "helium high": "gemini-helium-high",
    "helium": "gemini-helium-high",
    "gemini helium (medium)": "gemini-helium-medium",
    "helium medium": "gemini-helium-medium",
    "gemini helium (low)": "gemini-helium-low",
    "helium low": "gemini-helium-low",
    # Gemini 4 Hydrogen
    "gemini hydrogen (xhigh)": "gemini-4-hydrogen-xhigh",
    "gemini 4 hydrogen (xhigh)": "gemini-4-hydrogen-xhigh",
    "hydrogen xhigh": "gemini-4-hydrogen-xhigh",
    "hydrogen extra high": "gemini-4-hydrogen-xhigh",
    "gemini hydrogen (high)": "gemini-4-hydrogen-high",
    "gemini 4 hydrogen (high)": "gemini-4-hydrogen-high",
    "hydrogen high": "gemini-4-hydrogen-high",
    "hydrogen": "gemini-4-hydrogen-high",
    "gemini hydrogen (medium)": "gemini-4-hydrogen-medium",
    "hydrogen medium": "gemini-4-hydrogen-medium",
    "gemini hydrogen (low)": "gemini-4-hydrogen-low",
    "hydrogen low": "gemini-4-hydrogen-low",
    # Orchestrator aliases (ConversationService API accepts underlying flagship IDs)
    "orchestrator (neon)": "gemini-4-neon-high",
    "gemini-pro-orchestrator-neon": "gemini-4-neon-high",
    "orchestrator (carbon)": "gemini-4-carbon-high",
    "gemini-pro-orchestrator": "gemini-4-carbon-high",
    # Claude 5.5
    "claude opus 5.5 (high)": "claude-opus-5-5-high",
    "opus 5.5 high": "claude-opus-5-5-high",
    "opus high": "claude-opus-5-5-high",
    "opus": "claude-opus-5-5-high",
    "claude opus 5.5 (medium)": "claude-opus-5-5-medium",
    "opus medium": "claude-opus-5-5-medium",
    "claude opus 5.5 (low)": "claude-opus-5-5-low",
    "opus low": "claude-opus-5-5-low",
    "claude sonnet 5.5 (high)": "claude-sonnet-5-5-high",
    "sonnet 5.5 high": "claude-sonnet-5-5-high",
    "sonnet high": "claude-sonnet-5-5-high",
    "sonnet": "claude-sonnet-5-5-high",
    "claude sonnet 5.5 (medium)": "claude-sonnet-5-5-medium",
    "sonnet medium": "claude-sonnet-5-5-medium",
    "claude sonnet 5.5 (low)": "claude-sonnet-5-5-low",
    "sonnet low": "claude-sonnet-5-5-low",
    # Explicit documented tier aliases (only used when user explicitly asks)
    "flash_lite": "flash_lite",
    "flash-lite": "flash_lite",
    "flash": "flash",
    "pro": "pro",
}

_USER_SETTINGS_MODEL_RE = re.compile(
    r"The user changed setting `Model Selection` from .+? to ([^.\r\n]+?)\.",
    re.IGNORECASE,
)
_AVAILABLE_MODELS_RE = re.compile(r'available models:\s*([^"()}\r\n]+)', re.IGNORECASE)
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_SEVERITY_RANK = {"critical": 0, "warn": 1, "warning": 1, "info": 2}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso() -> str:
    return _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_compact() -> str:
    return _utc_now().strftime("%Y%m%dT%H%M%SZ")


def redact_secrets(text: str) -> str:
    """Redact known tokens, API keys, and private key blocks before writing packets."""
    if not text:
        return ""
    out = text
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 1:
            out = pat.sub(r"\1<REDACTED>", out)
        else:
            out = pat.sub("<REDACTED>", out)
    try:
        import cortex_engine  # same folder; knows more token shapes, URL and KEY=value credentials
    except Exception:
        return out
    return cortex_engine.redact_secrets(out)


def slugify(text: str, max_len: int = 44) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    if not s:
        return "handoff"
    return s[:max_len].rstrip("-") or "handoff"


def get_gemini_dir() -> Path:
    env = (os.environ.get("ANTIGRAVITY_GEMINI_DIR") or "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".gemini"


def get_app_data_dir() -> Path:
    env = (os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or "").strip()
    if env:
        return Path(env).expanduser()
    return get_gemini_dir() / "antigravity"


def get_config_dir() -> Path:
    rel = (os.environ.get("ANTIGRAVITY_CONFIG_REL_DIR") or "config").strip()
    return get_gemini_dir() / rel


def get_cortex_dir() -> Path:
    env = (os.environ.get("CORTEX_DIR") or "").strip()
    if env:
        return Path(env).expanduser()
    return get_gemini_dir() / "cortex"


def get_triage_queue_dir(cortex_dir: Optional[Path] = None) -> Path:
    return (cortex_dir or get_cortex_dir()) / "triage_queue"


def _atomic_write_text(path: Path, content: str, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if private and os.name != "nt":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.unlink(missing_ok=True)
    # Create it with its final mode: a write followed by chmod leaves it readable to others in between.
    fd = os.open(str(tmp), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600 if private else 0o666)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)
    os.replace(tmp, path)


def _file_uri_to_path(uri: str) -> str:
    raw = (uri or "").strip()
    if not raw.startswith("file://"):
        return raw
    parsed = urllib.parse.urlparse(raw)
    path_str = urllib.parse.unquote(parsed.path or "")
    # Windows file:///C:/foo -> C:/foo
    if len(path_str) >= 3 and path_str[0] == "/" and path_str[2] == ":" and path_str[1].isalpha():
        path_str = path_str[1:]
    return path_str


# ---------------------------------------------------------------------------
# Model Detection & Normalization
# ---------------------------------------------------------------------------


def normalize_model_name(raw: Optional[str]) -> str:
    """Normalize a human model label or shorthand into a ConversationService model ID."""
    val = " ".join((raw or "").strip().split())
    if not val:
        return ""
    low = val.lower()
    if low in ("same", "inherit", "current", "auto", "initial"):
        return low
    if low in MODEL_DISPLAY_ALIASES:
        return MODEL_DISPLAY_ALIASES[low]
    # Normalize "Gemini 4 Neon (XHigh)" / punctuation variants
    compact = re.sub(r"[()\[\],]+", " ", low)
    compact = " ".join(compact.split())
    if compact in MODEL_DISPLAY_ALIASES:
        return MODEL_DISPLAY_ALIASES[compact]
    # Preserve exact model IDs (e.g. gemini-4-neon-xhigh, claude-opus-5-5-high)
    return val


def detect_session_model(
    conversation_id: Optional[str] = None,
    app_data_dir: Optional[Path] = None,
) -> Dict[str, Optional[str]]:
    """
    Detect the exact session model from the conversation's transcript.jsonl.
    Returns initial_model, latest_model, settings_model, transcript_path, and source.
    """
    cid = (conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    base = app_data_dir or get_app_data_dir()
    result: Dict[str, Optional[str]] = {
        "conversation_id": cid or None,
        "initial_model": None,
        "latest_model": None,
        "settings_model": None,
        "transcript_path": None,
        "source": None,
    }
    if not cid:
        return result

    logs_dir = base / "brain" / cid / ".system_generated" / "logs"
    tx_path = logs_dir / "transcript.jsonl"
    if not tx_path.is_file():
        tx_full = logs_dir / "transcript_full.jsonl"
        tx_path = tx_full if tx_full.is_file() else tx_path
    if not tx_path.is_file():
        return result

    result["transcript_path"] = str(tx_path)
    initial_model: Optional[str] = None
    latest_model: Optional[str] = None
    settings_model: Optional[str] = None

    try:
        with tx_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                if '"PLANNER_RESPONSE"' not in line and "Model Selection" not in line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("type") == "PLANNER_RESPONSE":
                    m = (obj.get("model") or "").strip()
                    if m:
                        if initial_model is None:
                            initial_model = m
                        latest_model = m
                elif obj.get("type") == "USER_INPUT":
                    content = str(obj.get("content") or "")
                    for match in _USER_SETTINGS_MODEL_RE.finditer(content):
                        cand = normalize_model_name(match.group(1))
                        if cand and cand not in ("none", "same", "inherit", "current", "auto", "initial"):
                            settings_model = cand
    except OSError:
        return result

    result["initial_model"] = initial_model
    result["latest_model"] = latest_model
    result["settings_model"] = settings_model
    if latest_model:
        result["source"] = "transcript_planner_response"
    elif settings_model:
        result["source"] = "transcript_user_settings_change"
    return result


def resolve_target_model(
    requested: Optional[str],
    conversation_id: Optional[str] = None,
    app_data_dir: Optional[Path] = None,
) -> Tuple[Optional[str], Dict[str, Any]]:
    """
    Resolve the model ID to pass to CreateConversation.
    Default ("same" / None) preserves the current session's exact model and NEVER
    silently downgrades to "flash".
    """
    norm = normalize_model_name(requested) if requested else "same"
    detected = detect_session_model(conversation_id=conversation_id, app_data_dir=app_data_dir)
    info: Dict[str, Any] = {
        "requested": requested or "same",
        "detected_initial": detected.get("initial_model"),
        "detected_latest": detected.get("latest_model"),
        "detected_settings": detected.get("settings_model"),
        "source": None,
        "transcript_path": detected.get("transcript_path"),
    }

    if norm == "initial":
        chosen = detected.get("initial_model") or detected.get("settings_model")
        if chosen:
            chosen = normalize_model_name(chosen)
            info["source"] = "session_initial"
            return chosen, info
        info["error"] = (
            "Could not detect initial session model from transcript.jsonl; "
            "pass --model explicitly (refusing to silently default to flash)."
        )
        return None, info

    if norm in ("same", "inherit", "current", "auto"):
        chosen = detected.get("latest_model") or detected.get("initial_model") or detected.get("settings_model")
        if chosen:
            chosen = normalize_model_name(chosen)
            info["source"] = detected.get("source") or "session_current"
            return chosen, info
        info["error"] = (
            "Could not detect current session model from transcript.jsonl; "
            "pass --model explicitly (refusing to silently default to flash)."
        )
        return None, info

    info["source"] = "explicit"
    return norm, info


def _model_family(model_id: str) -> str:
    low = (model_id or "").lower()
    for fam in (
        "gemini-4-neon",
        "gemini-4-carbon",
        "gemini-4-hydrogen",
        "gemini-helium",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "gemini-3.8-flash",
        "gemini-3.5-flash",
    ):
        if low.startswith(fam):
            return fam
    if "orchestrator-neon" in low:
        return "gemini-4-neon"
    if "orchestrator" in low:
        return "gemini-4-carbon"
    parts = low.split("-")
    return "-".join(parts[:2]) if len(parts) >= 2 else low


def _model_effort_rank(model_id: str) -> int:
    low = (model_id or "").lower()
    if low.endswith("-xhigh"):
        return 4
    if low.endswith("-high"):
        return 3
    if low.endswith("-medium"):
        return 2
    if low.endswith("-low"):
        return 1
    return 0


def pick_same_family_fallback(rejected_model: str, error_body: str) -> Optional[str]:
    """
    When CreateConversation rejects a model ID with HTTP 400 and lists available models,
    pick the closest *same-family* model (e.g., gemini-helium-tiered-xhigh -> gemini-helium-tiered-high).
    Never crosses families (e.g. never downgrades Neon/Carbon/Opus to flash).
    """
    m = _AVAILABLE_MODELS_RE.search(error_body or "")
    if not m:
        return None
    available = [tok.strip().strip('"').strip("'") for tok in m.group(1).split(",") if tok.strip()]
    if not available:
        return None

    fam = _model_family(rejected_model)
    same_fam = [cand for cand in available if _model_family(cand) == fam]
    if not same_fam:
        return None

    # Exact strip of '-tiered' if present
    stripped = rejected_model.replace("-tiered-", "-")
    if stripped in same_fam:
        return stripped

    # Closest effort level within same family (preferring highest <= desired, else highest available)
    want_rank = _model_effort_rank(rejected_model)
    want_tiered = "-tiered-" in rejected_model.lower()

    def _score(cand: str) -> Tuple[int, int, int]:
        rank = _model_effort_rank(cand)
        tier_match = 1 if (("-tiered-" in cand.lower()) == want_tiered) else 0
        # Prefer rank <= want_rank closest to want_rank; otherwise smallest overshoot
        if want_rank > 0:
            dist = abs(rank - want_rank)
            not_higher = 1 if rank <= want_rank else 0
            return (not_higher, -dist, tier_match)
        return (1, rank, tier_match)

    same_fam.sort(key=_score, reverse=True)
    return same_fam[0]


# ---------------------------------------------------------------------------
# Project Registry (~/.gemini/config/projects/*.json)
# ---------------------------------------------------------------------------


def list_projects(config_dir: Optional[Path] = None, include_sidecars: bool = False) -> List[Dict[str, Any]]:
    """Read registered Antigravity projects from ~/.gemini/config/projects/*.json."""
    proj_dir = (config_dir or get_config_dir()) / "projects"
    if not proj_dir.is_dir():
        return []
    projects: List[Dict[str, Any]] = []
    for fp in sorted(proj_dir.glob("*.json")):
        try:
            data = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        is_sidecar = bool(data.get("sidecar"))
        if is_sidecar and not include_sidecars:
            continue
        pid = str(data.get("id") or fp.stem).strip()
        name = str(data.get("name") or pid).strip()
        folders: List[str] = []
        resources = (data.get("projectResources") or {}).get("resources") or []
        if isinstance(resources, list):
            for res in resources:
                if not isinstance(res, dict):
                    continue
                gf = res.get("gitFolder") or res.get("localFolder") or {}
                uri = gf.get("folderUri") or gf.get("uri") or ""
                if uri:
                    folders.append(_file_uri_to_path(str(uri)))
        projects.append(
            {
                "id": pid,
                "name": name,
                "folders": folders,
                "is_sidecar": is_sidecar,
                "config_file": str(fp),
            }
        )
    projects.sort(key=lambda p: (p["name"].lower(), p["id"]))
    return projects


def resolve_project(
    query: Optional[str],
    default_project_id: Optional[str] = None,
    config_dir: Optional[Path] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Resolve a target project by UUID, exact/case-insensitive name, folder path,
    or folder basename (e.g., 'PhysProof', 'm-om', 'antigravity-sovereign-plugins').
    """
    all_projects = list_projects(config_dir=config_dir, include_sidecars=True)
    user_projects = [p for p in all_projects if not p["is_sidecar"]]

    if not query or query.strip().lower() in ("same", "current", "."):
        pid = (default_project_id or os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip()
        if not pid:
            return None, None
        for p in all_projects:
            if p["id"] == pid:
                return p, None
        return {"id": pid, "name": pid, "folders": [], "is_sidecar": False}, None

    q = query.strip()
    q_low = q.lower()
    q_norm_path = str(Path(q).expanduser().resolve()) if ("/" in q or "\\" in q or q.startswith("~")) else ""

    # 1. Exact ID match
    for p in all_projects:
        if p["id"] == q:
            return p, None

    # 2. Exact project name match (preferring non-sidecar)
    for pool in (user_projects, all_projects):
        for p in pool:
            if p["name"].lower() == q_low:
                return p, None

    # 3. Exact folder path or folder basename match
    matches: List[Dict[str, Any]] = []
    for p in user_projects:
        for folder in p["folders"]:
            f_path = Path(folder)
            if q_norm_path and q_norm_path in (str(f_path), str(f_path.expanduser().resolve())):
                return p, None
            if f_path.name.lower() == q_low:
                matches.append(p)
                break
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        # Prefer single-folder project whose name equals query
        for p in matches:
            if len(p["folders"]) == 1:
                return p, None
        return matches[0], None

    # 4. Unique substring match on project name or folder basename
    sub_matches: List[Dict[str, Any]] = []
    for p in user_projects:
        hay = [p["name"].lower()] + [Path(f).name.lower() for f in p["folders"]]
        if any(q_low in h for h in hay):
            sub_matches.append(p)
    if len(sub_matches) == 1:
        return sub_matches[0], None

    # 5. Raw UUID passthrough (project may exist on server even if JSON not local)
    if _UUID_RE.match(q):
        return {"id": q, "name": q, "folders": [], "is_sidecar": False}, None

    avail = ", ".join(f"{p['name']} ({p['id'][:8]})" for p in user_projects[:12]) or "<none>"
    if len(sub_matches) > 1:
        amb = ", ".join(p["name"] for p in sub_matches)
        return None, f"Ambiguous project '{query}' (matches: {amb}). Pass exact name or UUID."
    return None, f"Project '{query}' not found in registered projects ({avail})."


# ---------------------------------------------------------------------------
# Git Ground Truth Snapshot & Log Excerpts
# ---------------------------------------------------------------------------


def _run_git(cwd: Path, args: Sequence[str], timeout: float = 4.0) -> Optional[str]:
    if not cwd.is_dir():
        return None
    try:
        cp = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if cp.returncode != 0:
            return None
        return cp.stdout.strip()
    except Exception:
        return None


def capture_git_snapshot(cwd: Path) -> Optional[Dict[str, Any]]:
    """Capture read-only git branch, HEAD SHA, status summary, and recent commits."""
    top = _run_git(cwd, ["rev-parse", "--show-toplevel"])
    if not top:
        return None
    repo_root = Path(top)
    branch = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"]) or "DETACHED"
    head_line = _run_git(repo_root, ["log", "-n", "1", "--format=%h %s"]) or ""
    status_raw = _run_git(repo_root, ["status", "-sb"]) or ""
    status_lines = [ln for ln in status_raw.splitlines() if ln.strip()]
    branch_header = status_lines[0] if status_lines else f"## {branch}"
    dirty_files = status_lines[1:] if len(status_lines) > 1 else []
    recent_raw = _run_git(repo_root, ["log", "-n", "3", "--oneline"]) or ""
    recent = [ln for ln in recent_raw.splitlines() if ln.strip()]
    return {
        "repo": repo_root.name,
        "root": str(repo_root),
        "branch": branch,
        "branch_header": branch_header,
        "head": head_line,
        "dirty_count": len(dirty_files),
        "dirty_preview": dirty_files[:25],
        "recent_commits": recent,
    }


def read_log_tail(path_str: str, max_lines: int = 45, max_chars: int = 3500) -> Dict[str, Any]:
    """Read and redact the tail of a log/report file safely."""
    p = Path(path_str).expanduser()
    if not p.is_file():
        return {"path": str(p), "exists": False, "excerpt": ""}
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
        lines = raw.splitlines()
        tail = "\n".join(lines[-max_lines:])
        if len(tail) > max_chars:
            tail = "…[truncated]\n" + tail[-max_chars:]
        return {
            "path": str(p),
            "exists": True,
            "total_lines": len(lines),
            "excerpt": redact_secrets(tail),
        }
    except OSError as exc:
        return {"path": str(p), "exists": False, "error": str(exc), "excerpt": ""}


# ---------------------------------------------------------------------------
# Handoff Packet Builder
# ---------------------------------------------------------------------------


def choose_packet_path(
    mode: str,
    title: str,
    source_conversation_id: Optional[str] = None,
    app_data_dir: Optional[Path] = None,
    cortex_dir: Optional[Path] = None,
    packet_name: Optional[str] = None,
) -> Path:
    """Choose a deterministic, non-clobbering path for the handoff packet."""
    if source_conversation_id:
        out_dir = (app_data_dir or get_app_data_dir()) / "brain" / source_conversation_id
    else:
        out_dir = (cortex_dir or get_cortex_dir()) / "handoff_packets"

    if packet_name:
        stem = slugify(packet_name, max_len=60)
        cand = out_dir / f"{stem}.md"
    elif mode == "wave":
        cand = out_dir / "handoff.md"
    else:
        stem = f"handoff-{slugify(mode, 16)}-{slugify(title, 36)}"
        cand = out_dir / f"{stem}.md"

    if not cand.exists():
        return cand
    base_stem = cand.stem
    for i in range(2, 1000):
        alt = out_dir / f"{base_stem}-{i}.md"
        if not alt.exists():
            return alt
    return out_dir / f"{base_stem}-{_utc_compact()}.md"


def render_handoff_packet(
    *,
    mode: str,
    title: str,
    goal: str,
    verify_gate: str,
    verified_state: Sequence[str],
    dead_ends: Sequence[str],
    next_steps: Sequence[str],
    key_files: Sequence[str],
    notes: str,
    model_id: str,
    source_conversation_id: Optional[str],
    source_transcript_path: Optional[str],
    source_project: Optional[Dict[str, Any]],
    target_project: Optional[Dict[str, Any]],
    source_git: Optional[Dict[str, Any]],
    target_git: Optional[Dict[str, Any]],
    log_excerpts: Sequence[Dict[str, Any]],
    autonomous_loop: bool,
    extra_meta: Optional[Dict[str, Any]] = None,
) -> str:
    """Render a compact, structured Markdown Handoff Packet."""
    lines: List[str] = []
    lines.append(f"# Handoff Packet — {redact_secrets(title)}")
    lines.append("")
    lines.append("| Field | Value |")
    lines.append("| :--- | :--- |")
    lines.append(f"| **Mode** | `{mode}` |")
    lines.append(f"| **Created (UTC)** | `{_utc_iso()}` |")
    lines.append(f"| **Target Model** | `{model_id}` |")
    if source_conversation_id:
        lines.append(f"| **Source Session** | [Prior Conversation](conversation://{source_conversation_id}) (`{source_conversation_id}`) |")
    if source_project:
        lines.append(f"| **Source Project** | `{source_project.get('name')}` (`{source_project.get('id')}`) |")
    if target_project:
        lines.append(f"| **Target Project** | `{target_project.get('name')}` (`{target_project.get('id')}`) |")
    if source_transcript_path:
        lines.append(f"| **Source Transcript (Escape Hatch Only)** | `{source_transcript_path}` |")
    if extra_meta:
        for k, v in extra_meta.items():
            if v is not None and str(v).strip():
                lines.append(f"| **{redact_secrets(str(k))}** | `{redact_secrets(str(v))}` |")
    lines.append("")

    # Section 1: Goal & Binary Verify Gate
    lines.append("## 1. Goal & Binary Verify Gate")
    lines.append(f"- **Goal:** {redact_secrets(goal or title)}")
    if verify_gate:
        lines.append(f"- **Binary Verify Gate:** {redact_secrets(verify_gate)}")
    else:
        lines.append("- **Binary Verify Gate:** Confirm clean execution, passing tests, and zero regressions before sign-off.")
    if autonomous_loop:
        lines.append(
            "- **Execution Contract (`autonomous-loop`):** Work end-to-end without stopping early — iterate until the Binary Verify Gate passes cleanly or you hit a hard safety/credential/approval gate."
        )
    lines.append("")

    # Section 2: Verified Ground Truth
    lines.append("## 2. Verified Ground Truth")
    if source_git:
        lines.append(
            f"- **Source Repo (`{source_git['repo']}`):** `{source_git['branch_header']}` · HEAD `{redact_secrets(source_git['head'])}` · dirty files: `{source_git['dirty_count']}`"
        )
        if source_git.get("dirty_preview"):
            lines.append("  - Dirty/untracked preview:")
            for df in source_git["dirty_preview"][:15]:
                lines.append(f"    - `{redact_secrets(df)}`")
            if source_git["dirty_count"] > 15:
                lines.append(f"    - _(...{source_git['dirty_count'] - 15} more)_")
    if target_git and (not source_git or target_git.get("root") != source_git.get("root")):
        lines.append(
            f"- **Target Repo (`{target_git['repo']}`):** `{target_git['branch_header']}` · HEAD `{redact_secrets(target_git['head'])}` · dirty files: `{target_git['dirty_count']}`"
        )
        if target_git.get("dirty_preview"):
            lines.append("  - Target dirty/untracked preview:")
            for df in target_git["dirty_preview"][:10]:
                lines.append(f"    - `{redact_secrets(df)}`")
    for item in verified_state:
        if item and item.strip():
            lines.append(f"- {redact_secrets(item.strip())}")
    if not source_git and not target_git and not any(s.strip() for s in verified_state):
        lines.append("- _(No additional runtime state captured.)_")
    lines.append("")

    # Section 3: Dead Ends / Do Not Repeat
    lines.append("## 3. Dead Ends / Do Not Repeat")
    clean_dead = [redact_secrets(d.strip()) for d in dead_ends if d and d.strip()]
    if clean_dead:
        for d in clean_dead:
            lines.append(f"- **Do NOT repeat:** {d}")
    else:
        lines.append("- None recorded in outgoing session.")
    lines.append("")

    # Section 4: Exact Next Wave Scope
    lines.append("## 4. Exact Next Wave Scope")
    clean_steps = [redact_secrets(s.strip()) for s in next_steps if s and s.strip()]
    if clean_steps:
        for idx, step in enumerate(clean_steps, 1):
            lines.append(f"{idx}. {step}")
    else:
        lines.append(f"1. Execute the objective above and verify against the Binary Verify Gate.")
    clean_files = [redact_secrets(f.strip()) for f in key_files if f and f.strip()]
    if clean_files:
        lines.append("")
        lines.append("### Key Files")
        for kf in clean_files:
            lines.append(f"- `{kf}`")
    if notes and notes.strip():
        lines.append("")
        lines.append("### Additional Context")
        lines.append(redact_secrets(notes.strip()))

    if log_excerpts:
        lines.append("")
        lines.append("## 5. Attached Log Excerpts (Redacted)")
        for ex in log_excerpts:
            lines.append(f"### `{ex['path']}`")
            if not ex.get("exists"):
                lines.append(f"_File not found or unreadable ({ex.get('error', 'missing')})._")
            else:
                lines.append("```text")
                lines.append(ex.get("excerpt", ""))
                lines.append("```")

    lines.append("")
    return "\n".join(lines)


def build_initial_prompt(
    *,
    mode: str,
    title: str,
    goal: str,
    verify_gate: str,
    packet_path: Path,
    dead_ends_count: int,
    source_transcript_path: Optional[str],
    autonomous_loop: bool,
    extra_instruction: str = "",
) -> str:
    """Build a crisp, token-efficient initial prompt pointing to the handoff packet."""
    mode_labels = {
        "wave": "Wave Handoff",
        "side-quest": "Side-Quest Spin-Off",
        "cross-project": "Cross-Project Relay",
        "triage": "Event-Driven Triage",
    }
    label = mode_labels.get(mode, "Session Handoff")
    parts = [
        f"[{label}] {redact_secrets(title)}",
        "",
        f"Start by reading the structured Handoff Packet at `{packet_path}` before taking action.",
        f"- Objective: {redact_secrets(goal or title)}",
    ]
    if verify_gate:
        parts.append(f"- Binary Verify Gate: {redact_secrets(verify_gate)}")
    if dead_ends_count > 0:
        parts.append(
            f"- Important: The packet lists {dead_ends_count} dead end(s) to avoid repeating — honor them."
        )
    if autonomous_loop:
        parts.append(
            "- Execution Mode: Run autonomously end-to-end until the Binary Verify Gate passes cleanly; pause only at hard approval/credential/destructive gates."
        )
    if source_transcript_path:
        parts.append(
            f"- Deep Archaeology (ONLY if the handoff packet lacks a needed detail): `{source_transcript_path}`"
        )
    if extra_instruction and extra_instruction.strip():
        parts.append(f"- Extra Note: {redact_secrets(extra_instruction.strip())}")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# ConversationService HTTP+JSON Client
# ---------------------------------------------------------------------------


def call_conversation_rpc(
    address: str,
    csrf_token: str,
    method: str,
    payload: Dict[str, Any],
    timeout: float = 10.0,
) -> Dict[str, Any]:
    if any(ch in address for ch in (" ", "\r", "\n", "/", "\\")):
        raise ValueError("Invalid ANTIGRAVITY_LS_ADDRESS format.")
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
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw) if raw.strip() else {}


def _get_ls_env() -> Tuple[str, str, List[str]]:
    address = (os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    missing: List[str] = []
    if not address:
        missing.append("ANTIGRAVITY_LS_ADDRESS")
    if not csrf:
        missing.append("ANTIGRAVITY_CSRF_TOKEN")
    return address, csrf, missing


def create_conversation_with_model_guard(
    *,
    address: str,
    csrf_token: str,
    payload: Dict[str, Any],
    timeout: float = 10.0,
) -> Tuple[Dict[str, Any], str, Optional[str]]:
    """
    Call CreateConversation with strict model preservation.
    If the server returns HTTP 400 unknown model, attempts ONE same-family fallback
    (never crossing families or silently downgrading to flash).
    """
    requested_model = str(payload.get("model") or "")
    try:
        resp = call_conversation_rpc(address, csrf_token, "CreateConversation", payload, timeout=timeout)
        return resp, requested_model, None
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        finally:
            try:
                exc.close()
            except Exception:
                pass
        if exc.code == 400 and requested_model and "unknown model" in err_body.lower():
            fallback = pick_same_family_fallback(requested_model, err_body)
            if fallback and fallback != requested_model:
                retry_payload = dict(payload)
                retry_payload["model"] = fallback
                resp = call_conversation_rpc(
                    address, csrf_token, "CreateConversation", retry_payload, timeout=timeout
                )
                reason = f"API rejected '{requested_model}'; used closest same-family model '{fallback}'"
                return resp, fallback, reason
        raise RuntimeError(f"HTTP {exc.code}: {err_body[:400] or exc.reason}") from exc


# ---------------------------------------------------------------------------
# High-Level Launch Execution
# ---------------------------------------------------------------------------


def execute_launch(
    *,
    mode: str,
    title: str,
    goal: str = "",
    verify_gate: str = "",
    verified_state: Sequence[str] = (),
    dead_ends: Sequence[str] = (),
    next_steps: Sequence[str] = (),
    key_files: Sequence[str] = (),
    notes: str = "",
    extra_instruction: str = "",
    model_arg: Optional[str] = None,
    project_arg: Optional[str] = None,
    tags: Sequence[str] = (),
    wave_label: Optional[str] = None,
    log_paths: Sequence[str] = (),
    cwd: Optional[Path] = None,
    no_git_snapshot: bool = False,
    autonomous_loop: bool = False,
    stage_only: bool = False,
    pin_new: bool = False,
    archive_source: bool = False,
    unpin_source: bool = False,
    wrap_completed: bool = False,
    wrap_summary: str = "",
    skip_wrap_reason: str = "",
    dry_run: bool = False,
    packet_name: Optional[str] = None,
    source_conversation_id: Optional[str] = None,
    extra_meta: Optional[Dict[str, Any]] = None,
    timeout: float = 10.0,
    app_data_dir: Optional[Path] = None,
    config_dir: Optional[Path] = None,
    cortex_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    src_cid = (source_conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip() or None
    src_pid = (os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip() or None

    # 0. Mechanical wrap-before-archive gate: any archiving handoff MUST complete /wrap Steps 1-3 first
    #    (unless the user explicitly opted out via --skip-wrap-reason).
    clean_skip_reason = (skip_wrap_reason or "").strip()
    if archive_source and not wrap_completed and not clean_skip_reason:
        return {
            "ok": False,
            "error": (
                "Refusing --archive without --wrap-completed: archiving handoffs MUST execute full /wrap "
                "Steps 1-3 (publish_session_docs, repo/changelog/commit/push, Cortex memory_store/KG, "
                "cortex_dream + peer sync) BEFORE launching and archiving so the next session boots with "
                "fresh Git SHAs and synced Cortex memory. Pass --wrap-completed after running /wrap "
                "Steps 1-3 (or --skip-wrap-reason if the user explicitly opted out)."
            ),
            "requires_wrap": True,
        }

    # 1. Resolve exact model (strict preservation; never silently default to flash)
    resolved_model, model_info = resolve_target_model(
        requested=model_arg,
        conversation_id=src_cid,
        app_data_dir=app_data_dir,
    )
    if not resolved_model:
        return {
            "ok": False,
            "error": model_info.get("error") or "Failed to resolve model.",
            "model_info": model_info,
        }

    # 2. Resolve source & target project
    source_project, _ = resolve_project(None, default_project_id=src_pid, config_dir=config_dir)
    target_project, proj_err = resolve_project(
        project_arg, default_project_id=src_pid, config_dir=config_dir
    )
    if proj_err:
        return {"ok": False, "error": proj_err}

    # 3. Auto-capture git ground truth
    work_cwd = cwd or Path.cwd()
    source_git = None if no_git_snapshot else capture_git_snapshot(work_cwd)
    target_git = None
    if not no_git_snapshot and target_project and target_project.get("folders"):
        first_folder = Path(target_project["folders"][0])
        if first_folder.is_dir() and (not source_git or str(first_folder) != source_git.get("root")):
            target_git = capture_git_snapshot(first_folder)

    # 4. Read redacted log excerpts if provided
    excerpts = [read_log_tail(lp) for lp in log_paths if lp and lp.strip()]

    # 5. Render & write Handoff Packet
    packet_path = choose_packet_path(
        mode=mode,
        title=title,
        source_conversation_id=src_cid,
        app_data_dir=app_data_dir,
        cortex_dir=cortex_dir,
        packet_name=packet_name,
    )
    merged_meta: Dict[str, Any] = dict(extra_meta or {})
    if wrap_completed:
        merged_meta["Wrap Closeout"] = (wrap_summary or "").strip() or "Completed (/wrap Steps 1-3 synced before handoff)"
    elif archive_source and clean_skip_reason:
        merged_meta["Wrap Closeout"] = f"Skipped by user ({clean_skip_reason})"

    packet_md = render_handoff_packet(
        mode=mode,
        title=title,
        goal=goal or title,
        verify_gate=verify_gate,
        verified_state=verified_state,
        dead_ends=dead_ends,
        next_steps=next_steps,
        key_files=key_files,
        notes=notes,
        model_id=resolved_model,
        source_conversation_id=src_cid,
        source_transcript_path=model_info.get("transcript_path"),
        source_project=source_project,
        target_project=target_project,
        source_git=source_git,
        target_git=target_git,
        log_excerpts=excerpts,
        autonomous_loop=autonomous_loop,
        extra_meta=merged_meta or None,
    )

    clean_dead_count = sum(1 for d in dead_ends if d and d.strip())
    prompt_text = build_initial_prompt(
        mode=mode,
        title=title,
        goal=goal or title,
        verify_gate=verify_gate,
        packet_path=packet_path,
        dead_ends_count=clean_dead_count,
        source_transcript_path=model_info.get("transcript_path"),
        autonomous_loop=autonomous_loop,
        extra_instruction=extra_instruction,
    )

    # Deduplicated tags
    final_tags: List[str] = []
    for t in ["handoff", mode, wave_label or "", *tags]:
        t_clean = slugify(t, max_len=32) if t else ""
        if t_clean and t_clean not in final_tags:
            final_tags.append(t_clean)

    rpc_payload: Dict[str, Any] = {
        "title": redact_secrets(title),
        "model": resolved_model,
        "tags": final_tags,
    }
    if target_project and target_project.get("id"):
        rpc_payload["projectId"] = target_project["id"]
    if not stage_only:
        rpc_payload["prompt"] = [{"text": prompt_text}]

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "mode": mode,
            "title": rpc_payload["title"],
            "model": resolved_model,
            "model_info": model_info,
            "project": target_project,
            "tags": final_tags,
            "staged_only": stage_only,
            "packet_path": str(packet_path),
            "packet_preview": packet_md[:1800],
            "prompt_preview": "" if stage_only else prompt_text,
            "would_archive_source": bool(archive_source and src_cid),
        }

    # Write packet atomically before RPC so the launched agent can read it immediately
    _atomic_write_text(packet_path, packet_md, private=True)

    # 6. Call ConversationService/CreateConversation
    address, csrf, missing = _get_ls_env()
    if missing:
        return {
            "ok": False,
            "skipped": True,
            "packet_path": str(packet_path),
            "error": f"ConversationService environment unavailable (missing: {', '.join(missing)})",
        }

    try:
        resp, used_model, fallback_reason = create_conversation_with_model_guard(
            address=address,
            csrf_token=csrf,
            payload=rpc_payload,
            timeout=timeout,
        )
    except Exception as exc:
        return {
            "ok": False,
            "packet_path": str(packet_path),
            "error": str(exc),
            "hint": "If blocked by terminal sandbox (HTTP 403 / connection refused), rerun outside sandbox.",
        }

    conv = resp.get("conversation") if isinstance(resp.get("conversation"), dict) else resp
    new_cid = str(conv.get("id") or "").strip()
    if not new_cid:
        return {
            "ok": False,
            "packet_path": str(packet_path),
            "error": f"CreateConversation succeeded but returned no conversation id: {resp}",
        }

    # 7. Optional pin on newly created conversation
    pinned_new = False
    if pin_new:
        try:
            call_conversation_rpc(
                address,
                csrf,
                "UpdateConversation",
                {"conversationId": new_cid, "annotations": {"pinned": True}},
                timeout=timeout,
            )
            pinned_new = True
        except Exception:
            pinned_new = False

    # 8. Optional archive of outgoing conversation (ONLY after CreateConversation succeeds!)
    archived_source = False
    archive_error: Optional[str] = None
    if archive_source and src_cid and src_cid != new_cid:
        try:
            ann: Dict[str, Any] = {"archived": True}
            if unpin_source:
                ann["pinned"] = False
            call_conversation_rpc(
                address,
                csrf,
                "UpdateConversation",
                {"conversationId": src_cid, "annotations": ann},
                timeout=timeout,
            )
            archived_source = True
        except Exception as exc:
            archive_error = str(exc)

    clean_title = rpc_payload["title"]
    out: Dict[str, Any] = {
        "ok": True,
        "mode": mode,
        "conversation_id": new_cid,
        "conversation_link": f"[{clean_title}](conversation://{new_cid})",
        "title": clean_title,
        "model": used_model,
        "model_source": model_info.get("source"),
        "project_id": (target_project or {}).get("id"),
        "project_name": (target_project or {}).get("name"),
        "tags": final_tags,
        "staged_only": stage_only,
        "pinned": pinned_new,
        "packet_path": str(packet_path),
        "archived_source": archived_source,
        "wrap_completed": bool(wrap_completed),
        "wrap_summary": (wrap_summary or "").strip() or None,
        "skip_wrap_reason": clean_skip_reason or None,
        "source_conversation_id": src_cid,
    }
    if fallback_reason:
        out["model_fallback_reason"] = fallback_reason
    if archive_error:
        out["archive_warning"] = archive_error
    return out


# ---------------------------------------------------------------------------
# Headless Event-Driven Triage Queue (enqueue / queue / drain / scaffold-sidecar)
# ---------------------------------------------------------------------------


def enqueue_triage_event(
    *,
    source: str,
    title: str,
    summary: str,
    severity: str = "warn",
    project: Optional[str] = None,
    model: Optional[str] = None,
    verify_gate: str = "",
    next_steps: Sequence[str] = (),
    dead_ends: Sequence[str] = (),
    log_paths: Sequence[str] = (),
    dedupe_key: Optional[str] = None,
    cortex_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Queue an overnight/background event for Antigravity sidebar triage (zero LS env needed)."""
    qdir = get_triage_queue_dir(cortex_dir)
    pending_dir = qdir / "pending"
    pending_dir.mkdir(parents=True, exist_ok=True)

    sev = severity.strip().lower()
    if sev not in ("critical", "warn", "warning", "info"):
        sev = "warn"
    if sev == "warning":
        sev = "warn"

    dkey = (dedupe_key or "").strip()
    if dkey:
        for existing in sorted(pending_dir.glob("*.json")):
            try:
                cur = json.loads(existing.read_text(encoding="utf-8", errors="replace"))
                if cur.get("dedupe_key") == dkey:
                    cur["occurrences"] = int(cur.get("occurrences", 1)) + 1
                    cur["last_seen_utc"] = _utc_iso()
                    cur["summary"] = redact_secrets(summary)
                    _atomic_write_text(existing, json.dumps(cur, indent=2, ensure_ascii=False) + "\n", private=True)
                    return {
                        "ok": True,
                        "deduped": True,
                        "occurrences": cur["occurrences"],
                        "event_id": cur["event_id"],
                        "path": str(existing),
                    }
            except Exception:
                continue

    ts = _utc_compact()
    raw_id = f"{ts}-{source}-{title}-{os.getpid()}"
    short_hash = hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:8]
    event_id = f"{ts}_{slugify(source, 24)}_{short_hash}"
    event = {
        "event_id": event_id,
        "created_utc": _utc_iso(),
        "last_seen_utc": _utc_iso(),
        "occurrences": 1,
        "source": slugify(source, 40),
        "severity": sev,
        "title": redact_secrets(title),
        "summary": redact_secrets(summary),
        "project": (project or "").strip() or None,
        "model": normalize_model_name(model) if model else None,
        "verify_gate": redact_secrets(verify_gate),
        "next_steps": [redact_secrets(s) for s in next_steps if s and s.strip()],
        "dead_ends": [redact_secrets(d) for d in dead_ends if d and d.strip()],
        "log_paths": [str(Path(lp).expanduser()) for lp in log_paths if lp and lp.strip()],
        "dedupe_key": dkey or None,
        "host": (
            os.environ.get("HOSTNAME")
            or (os.uname().nodename if hasattr(os, "uname") else os.environ.get("COMPUTERNAME", ""))
        ),
    }
    dest = pending_dir / f"{event_id}.json"
    _atomic_write_text(dest, json.dumps(event, indent=2, ensure_ascii=False) + "\n", private=True)
    return {
        "ok": True,
        "deduped": False,
        "event_id": event_id,
        "severity": sev,
        "path": str(dest),
    }


def list_triage_queue(cortex_dir: Optional[Path] = None, limit: int = 20) -> Dict[str, Any]:
    qdir = get_triage_queue_dir(cortex_dir)
    pending_dir = qdir / "pending"
    done_dir = qdir / "done"

    pending: List[Dict[str, Any]] = []
    if pending_dir.is_dir():
        for fp in sorted(pending_dir.glob("*.json")):
            try:
                ev = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
                ev["_file"] = str(fp)
                pending.append(ev)
            except Exception:
                continue
    pending.sort(key=lambda e: (_SEVERITY_RANK.get(str(e.get("severity", "warn")), 2), str(e.get("created_utc", ""))))

    done: List[Dict[str, Any]] = []
    if done_dir.is_dir():
        done_files = sorted(done_dir.glob("*.json"), reverse=True)[:limit]
        for fp in done_files:
            try:
                ev = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
                done.append(ev)
            except Exception:
                continue

    return {
        "ok": True,
        "queue_dir": str(qdir),
        "pending_count": len(pending),
        "pending": pending[:limit],
        "recent_done_count": len(done),
        "recent_done": done,
    }


def drain_triage_queue(*, cortex_dir: Optional[Path] = None, **kwargs: Any) -> Dict[str, Any]:
    """Drain pending triage events into live Antigravity sidebar conversations, one drain at a time."""
    import cortex_runtime  # same folder

    # Two drains at once (sidecar and a person) would each open a conversation for the same event.
    lock_path = get_triage_queue_dir(cortex_dir) / ".drain.lock"
    with cortex_runtime.file_lock(lock_path, wait_sec=1.0, stale_sec=600.0) as locked:
        if not locked:
            return {"ok": False, "drained": 0, "results": [], "error": "Another triage drain is already running."}
        return _drain_triage_queue_locked(cortex_dir=cortex_dir, **kwargs)


def _drain_triage_queue_locked(
    *,
    limit: int = 10,
    min_severity: str = "info",
    default_model: Optional[str] = None,
    stage_only: bool = False,
    dry_run: bool = False,
    timeout: float = 10.0,
    app_data_dir: Optional[Path] = None,
    config_dir: Optional[Path] = None,
    cortex_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    qdir = get_triage_queue_dir(cortex_dir)
    pending_dir = qdir / "pending"
    done_dir = qdir / "done"
    min_rank = _SEVERITY_RANK.get(min_severity.strip().lower(), 2)

    listing = list_triage_queue(cortex_dir=cortex_dir, limit=max(limit, 50))
    candidates = [
        ev for ev in listing["pending"]
        if _SEVERITY_RANK.get(str(ev.get("severity", "warn")).lower(), 2) <= min_rank
    ][:limit]

    if not candidates:
        return {
            "ok": True,
            "drained": 0,
            "remaining_pending": listing["pending_count"],
            "results": [],
        }

    results: List[Dict[str, Any]] = []
    drained = 0
    for ev in candidates:
        ev_file = Path(ev["_file"])
        sev = str(ev.get("severity", "warn")).upper()
        src = str(ev.get("source", "event"))
        title = f"[{sev}] {src}: {ev.get('title', 'Triage Event')}"
        occ = int(ev.get("occurrences", 1))
        state_bullets = [
            f"Event Source: `{src}` on host `{ev.get('host', 'unknown')}` (severity: `{sev}`, occurrences: `{occ}`)",
            f"Created UTC: `{ev.get('created_utc')}` · Last Seen UTC: `{ev.get('last_seen_utc')}`",
            f"Summary: {ev.get('summary', '')}",
        ]
        res = execute_launch(
            mode="triage",
            title=title,
            goal=f"Triage overnight/background event from `{src}`: {ev.get('summary', ev.get('title', ''))}",
            verify_gate=str(ev.get("verify_gate") or "Root-cause identified, safe remediation proposed or verified, and queue item resolved."),
            verified_state=state_bullets,
            dead_ends=ev.get("dead_ends") or (),
            next_steps=ev.get("next_steps") or (
                "Inspect the attached log excerpts and affected service/repo state.",
                "Determine root cause and classify severity / blast radius.",
                "Apply safe reversible fixes or present a concise sign-off recommendation.",
            ),
            log_paths=ev.get("log_paths") or (),
            model_arg=ev.get("model") or default_model or "same",
            project_arg=ev.get("project"),
            tags=["triage", src, str(ev.get("severity", "warn"))],
            no_git_snapshot=True,
            stage_only=stage_only,
            pin_new=(sev == "CRITICAL"),
            dry_run=dry_run,
            packet_name=f"triage-{ev.get('event_id', slugify(title))}",
            extra_meta={"Event ID": ev.get("event_id"), "Severity": sev, "Source": src},
            timeout=timeout,
            app_data_dir=app_data_dir,
            config_dir=config_dir,
            cortex_dir=cortex_dir,
        )
        results.append({"event_id": ev.get("event_id"), **res})
        if res.get("ok") and not dry_run:
            drained += 1
            done_dir.mkdir(parents=True, exist_ok=True)
            archived_ev = {k: v for k, v in ev.items() if not k.startswith("_")}
            archived_ev["dispatched_utc"] = _utc_iso()
            archived_ev["spawned_conversation_id"] = res.get("conversation_id")
            archived_ev["packet_path"] = res.get("packet_path")
            archived_ev["model_used"] = res.get("model")
            done_path = done_dir / ev_file.name
            _atomic_write_text(done_path, json.dumps(archived_ev, indent=2, ensure_ascii=False) + "\n", private=True)
            try:
                ev_file.unlink()
            except OSError:
                pass

    rem = len(list(pending_dir.glob("*.json"))) if pending_dir.is_dir() else 0
    return {
        "ok": all(r.get("ok") for r in results),
        "dry_run": dry_run,
        "drained": drained,
        "remaining_pending": rem,
        "results": results,
    }


def build_triage_sidecar_config(
    *,
    cron: str = "CRON_TZ=UTC 45 7 * * *",
    model: str = "gemini-4-neon-xhigh",
    sidecar_id: str = "morning-event-triage",
    display_name: str = "Morning Event-Driven Triage Dispatcher",
) -> Dict[str, Any]:
    """Build an automation/SKILL.md-compliant scheduled sidecar.json (always created DISABLED)."""
    py_bin = sys.executable or shutil.which("python3") or "/usr/bin/python3"
    installed_script = get_config_dir() / "plugins" / "cortex" / "scripts" / "handoff_conversation.py"
    script_path = installed_script if installed_script.is_file() else Path(__file__).resolve()
    triage_dir = get_triage_queue_dir()
    prompt = (
        f"Check and drain the Cortex event-driven triage queue: "
        f"1) Run `{py_bin} {script_path} queue`. "
        f"2) If `pending_count` is 0, reply concisely 'Triage queue empty — nothing to dispatch.' and stop. "
        f"3) If `pending_count` > 0, run `{py_bin} {script_path} drain --model {model}` to spawn focused, "
        f"pre-triaged conversations in the sidebar for each overnight event, and return a tight summary table "
        f"with clickable `conversation://` links."
    )
    return {
        "builtin": "schedule",
        "restart_policy": "always",
        "args": [
            cron,
            "agentapi",
            "new-conversation",
            f"--model={model}",
            "--",
            prompt,
        ],
        "display_name": display_name,
        "description": (
            f"Runs on schedule ({cron}) to drain pending overnight alerts from "
            f"{triage_dir} into pre-triaged Antigravity sidebar conversations."
        ),
        "agent_permissions": {
            "access_grants": [
                f"command({py_bin} {script_path})",
                f"read_file({triage_dir})",
                f"write_file({triage_dir})",
            ]
        },
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def _emit(obj: Dict[str, Any], code: int = 0) -> int:
    print(json.dumps(obj, indent=2, ensure_ascii=False))
    return code


def _load_packet_json(spec: Optional[str]) -> Dict[str, Any]:
    if not spec:
        return {}
    if spec == "-":
        raw = sys.stdin.read()
    else:
        raw = Path(spec).expanduser().read_text(encoding="utf-8", errors="replace")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("--packet-json must contain a JSON object.")
    return data


def _packet_list(j: Dict[str, Any], key: str) -> List[str]:
    """A list field of --packet-json; a plain string counts as one entry, not as a list of letters."""
    val = j.get(key) or []
    return [val] if isinstance(val, str) else [str(v) for v in val if v is not None]


def _cmd_inspect(args: argparse.Namespace) -> int:
    cid = (args.conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip() or None
    pid = (os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip() or None
    address, csrf, missing = _get_ls_env()
    detected = detect_session_model(conversation_id=cid)
    resolved_model, model_info = resolve_target_model(None, conversation_id=cid)
    project, _ = resolve_project(None, default_project_id=pid)
    git_info = capture_git_snapshot(Path(args.cwd).expanduser() if args.cwd else Path.cwd())
    q = list_triage_queue(limit=5)
    return _emit(
        {
            "ok": True,
            "conversation_id": cid,
            "project": project,
            "ls_available": len(missing) == 0,
            "ls_missing_env": missing,
            "detected_model": detected,
            "resolved_handoff_model": resolved_model,
            "model_source": model_info.get("source"),
            "artifact_dir": str(get_app_data_dir() / "brain" / cid) if cid else None,
            "git": git_info,
            "triage_pending_count": q["pending_count"],
        }
    )


def _cmd_projects(args: argparse.Namespace) -> int:
    projects = list_projects(include_sidecars=args.include_sidecars)
    return _emit({"ok": True, "count": len(projects), "projects": projects})


def _cmd_launch(args: argparse.Namespace) -> int:
    try:
        j = _load_packet_json(args.packet_json)
    except Exception as exc:
        return _emit({"ok": False, "error": f"Failed to load --packet-json: {exc}"}, code=1)

    title = args.title or j.get("title") or ""
    if not title:
        return _emit({"ok": False, "error": "--title (or title in --packet-json) is required."}, code=1)

    mode = args.mode or j.get("mode") or "wave"
    res = execute_launch(
        mode=mode,
        title=title,
        goal=args.goal or j.get("goal") or title,
        verify_gate=args.verify_gate or j.get("verify_gate") or "",
        verified_state=_packet_list(j, "verified_state") + list(args.verified_state or []),
        dead_ends=_packet_list(j, "dead_ends") + list(args.dead_end or []),
        next_steps=_packet_list(j, "next_steps") + list(args.next_step or []),
        key_files=_packet_list(j, "key_files") + list(args.key_file or []),
        notes=args.notes or j.get("notes") or "",
        extra_instruction=args.extra_instruction or j.get("extra_instruction") or "",
        model_arg=args.model or j.get("model") or "same",
        project_arg=args.project or j.get("project"),
        tags=_packet_list(j, "tags") + list(args.tag or []),
        wave_label=args.wave or j.get("wave"),
        log_paths=_packet_list(j, "log_paths") + list(args.log_path or []),
        cwd=Path(args.cwd).expanduser() if args.cwd else None,
        no_git_snapshot=bool(args.no_git_snapshot or j.get("no_git_snapshot", False)),
        autonomous_loop=bool(args.autonomous_loop or j.get("autonomous_loop", False)),
        stage_only=bool(args.stage_only or j.get("stage_only", False)),
        pin_new=bool(args.pin or j.get("pin", False)),
        archive_source=bool(args.archive or j.get("archive", False)),
        unpin_source=bool(args.unpin_old or j.get("unpin_old", False)),
        wrap_completed=bool(args.wrap_completed or j.get("wrap_completed", False)),
        wrap_summary=str(args.wrap_summary or j.get("wrap_summary") or ""),
        skip_wrap_reason=str(args.skip_wrap_reason or j.get("skip_wrap_reason") or ""),
        dry_run=bool(args.dry_run),
        packet_name=args.packet_name or j.get("packet_name"),
        source_conversation_id=args.from_conversation_id,
        timeout=args.timeout,
    )
    return _emit(res, code=0 if res.get("ok") else (2 if res.get("skipped") else 1))


def _cmd_enqueue(args: argparse.Namespace) -> int:
    res = enqueue_triage_event(
        source=args.source,
        title=args.title,
        summary=args.summary,
        severity=args.severity,
        project=args.project,
        model=args.model,
        verify_gate=args.verify_gate or "",
        next_steps=args.next_step or (),
        dead_ends=args.dead_end or (),
        log_paths=args.log_path or (),
        dedupe_key=args.dedupe_key,
    )
    return _emit(res, code=0 if res.get("ok") else 1)


def _cmd_queue(args: argparse.Namespace) -> int:
    return _emit(list_triage_queue(limit=args.limit))


def _cmd_drain(args: argparse.Namespace) -> int:
    res = drain_triage_queue(
        limit=args.limit,
        min_severity=args.min_severity,
        default_model=args.model,
        stage_only=args.stage_only,
        dry_run=args.dry_run,
        timeout=args.timeout,
    )
    return _emit(res, code=0 if res.get("ok") else 1)


def _cmd_scaffold_sidecar(args: argparse.Namespace) -> int:
    model = args.model
    if not model or model.lower() in ("same", "inherit", "current"):
        resolved, info = resolve_target_model(None)
        model = resolved or "gemini-4-neon-xhigh"
    else:
        model = normalize_model_name(model)
    cfg = build_triage_sidecar_config(
        cron=args.cron,
        model=model,
        sidecar_id=args.sidecar_id,
        display_name=args.display_name,
    )
    target = get_config_dir() / "sidecars" / args.sidecar_id / "sidecar.json"
    if args.write:
        _atomic_write_text(target, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
        return _emit(
            {
                "ok": True,
                "written": True,
                "disabled_by_default": True,
                "sidecar_id": args.sidecar_id,
                "path": str(target),
                "automation_card": f'<automation-card sidecar-id="{args.sidecar_id}"></automation-card>',
                "config": cfg,
            }
        )
    return _emit(
        {
            "ok": True,
            "written": False,
            "sidecar_id": args.sidecar_id,
            "target_path": str(target),
            "config": cfg,
        }
    )


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
    s = (raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # Trim >6 fractional second digits (Go RFC3339Nano -> Python datetime)
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def inspect_thread_activity(
    conversation_id: Optional[str] = None,
    app_data_dir: Optional[Path] = None,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Inspect transcript activity timestamps, step/turn counts, byte size, and true idle duration
    (anchored to the last step *prior* to the current turn's USER_INPUT so 'catch me up'
    measures real elapsed idle time instead of 0s).
    """
    cid = (conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    base = app_data_dir or get_app_data_dir()
    now = now_utc or _utc_now()
    out: Dict[str, Any] = {
        "conversation_id": cid or None,
        "transcript_path": None,
        "step_count": 0,
        "user_turns": 0,
        "transcript_bytes": 0,
        "first_step_utc": None,
        "last_step_utc": None,
        "idle_since_utc": None,
        "idle_hours": None,
        "context_bloat_level": "low",
        "rehandoff_recommended": False,
    }
    if not cid:
        return out

    logs_dir = base / "brain" / cid / ".system_generated" / "logs"
    tx_path = logs_dir / "transcript.jsonl"
    if not tx_path.is_file():
        tx_full = logs_dir / "transcript_full.jsonl"
        tx_path = tx_full if tx_full.is_file() else tx_path
    if not tx_path.is_file():
        return out

    out["transcript_path"] = str(tx_path)
    try:
        out["transcript_bytes"] = tx_path.stat().st_size
    except OSError:
        out["transcript_bytes"] = 0

    step_count = 0
    user_turns = 0
    first_ts: Optional[str] = None
    last_ts: Optional[str] = None
    last_ts_before_latest_user: Optional[str] = None
    prev_ts: Optional[str] = None

    try:
        with tx_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                step_count += 1
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = str(obj.get("created_at") or "").strip() or None
                if ts and first_ts is None:
                    first_ts = ts
                if obj.get("type") == "USER_INPUT":
                    user_turns += 1
                    if prev_ts:
                        last_ts_before_latest_user = prev_ts
                if ts:
                    last_ts = ts
                    prev_ts = ts
    except OSError:
        return out

    idle_anchor = last_ts_before_latest_user or last_ts
    idle_hours: Optional[float] = None
    anchor_dt = _parse_iso_utc(idle_anchor)
    if anchor_dt is not None:
        idle_hours = round(max(0.0, (now - anchor_dt).total_seconds() / 3600.0), 1)

    tbytes = int(out["transcript_bytes"])
    if tbytes >= 350_000 or step_count >= 120 or user_turns >= 20 or (idle_hours is not None and idle_hours >= 72.0):
        bloat = "high"
    elif tbytes >= 150_000 or step_count >= 55 or user_turns >= 10 or (idle_hours is not None and idle_hours >= 12.0):
        bloat = "medium"
    else:
        bloat = "low"

    out.update(
        {
            "step_count": step_count,
            "user_turns": user_turns,
            "first_step_utc": first_ts,
            "last_step_utc": last_ts,
            "idle_since_utc": idle_anchor,
            "idle_hours": idle_hours,
            "context_bloat_level": bloat,
            "rehandoff_recommended": bool(bloat == "high" and (tbytes >= 300_000 or step_count >= 40)),
        }
    )
    return out


def _ahead_behind(repo_root: Path, base_ref: str, head_ref: str = "HEAD") -> Optional[Dict[str, int]]:
    raw = _run_git(repo_root, ["rev-list", "--left-right", "--count", f"{base_ref}...{head_ref}"])
    if not raw:
        return None
    parts = raw.split()
    if len(parts) != 2:
        return None
    try:
        return {"behind": int(parts[0]), "ahead": int(parts[1])}
    except ValueError:
        return None


def inspect_git_drift(
    cwd: Path,
    *,
    idle_since_utc: Optional[str] = None,
    do_fetch: bool = False,
) -> Optional[Dict[str, Any]]:
    """Capture git status plus base-branch commits & multi-remote drift since the thread went idle."""
    snap = capture_git_snapshot(cwd)
    if not snap:
        return None
    repo_root = Path(snap["root"])
    remotes_raw = _run_git(repo_root, ["remote"]) or ""
    remotes = [r.strip() for r in remotes_raw.splitlines() if r.strip()]

    fetch_results: Dict[str, str] = {}
    if do_fetch:
        for rem in ("origin", "zima"):
            if rem not in remotes:
                continue
            try:
                cp = subprocess.run(
                    ["git", "fetch", "--quiet", rem],
                    cwd=str(repo_root),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=8.0,
                    check=False,
                )
                fetch_results[rem] = "ok" if cp.returncode == 0 else f"error: {(cp.stderr or '').strip()[:160]}"
            except Exception as exc:
                fetch_results[rem] = f"error: {exc}"

    # Detect default ref (preferring origin/HEAD -> origin/main -> origin/master -> main -> master)
    default_ref: Optional[str] = None
    sym = _run_git(repo_root, ["symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    if sym:
        default_ref = sym
    else:
        for cand in ("origin/main", "origin/master", "zima/main", "main", "master"):
            if _run_git(repo_root, ["rev-parse", "--verify", "--quiet", cand]):
                default_ref = cand
                break

    branch = snap["branch"]
    default_branch_name = default_ref.split("/", 1)[-1] if default_ref and "/" in default_ref else (default_ref or "main")
    on_feature_branch = branch not in ("DETACHED", "HEAD", default_branch_name, "main", "master")

    ab_default = _ahead_behind(repo_root, default_ref) if default_ref else None
    ab_zima = None
    if "zima" in remotes and _run_git(repo_root, ["rev-parse", "--verify", "--quiet", "zima/main"]):
        ab_zima = _ahead_behind(repo_root, "zima/main")

    commits_since_idle: List[str] = []
    touched_files_since_idle: List[str] = []
    if default_ref:
        log_args = ["log", default_ref, "-n", "20", "--oneline"]
        if idle_since_utc:
            log_args.insert(2, f"--since={idle_since_utc}")
        raw_log = _run_git(repo_root, log_args) or ""
        commits_since_idle = [redact_secrets(ln) for ln in raw_log.splitlines() if ln.strip()]
        if commits_since_idle:
            files_args = ["log", default_ref, "-n", "20", "--name-only", "--pretty=format:"]
            if idle_since_utc:
                files_args.insert(2, f"--since={idle_since_utc}")
            raw_files = _run_git(repo_root, files_args) or ""
            seen_f: List[str] = []
            for ln in raw_files.splitlines():
                f = ln.strip()
                if f and f not in seen_f:
                    seen_f.append(f)
            touched_files_since_idle = seen_f[:25]

    branch_commits: List[str] = []
    merge_base: Optional[str] = None
    if on_feature_branch and default_ref:
        mb = _run_git(repo_root, ["merge-base", default_ref, "HEAD"])
        merge_base = mb[:10] if mb else None
        bc_raw = _run_git(repo_root, ["log", f"{default_ref}..HEAD", "-n", "15", "--oneline"]) or ""
        branch_commits = [redact_secrets(ln) for ln in bc_raw.splitlines() if ln.strip()]

    return {
        **snap,
        "remotes": remotes,
        "fetch": fetch_results,
        "default_ref": default_ref,
        "on_feature_branch": on_feature_branch,
        "ahead_behind_default": ab_default,
        "ahead_behind_zima": ab_zima,
        "merge_base": merge_base,
        "branch_commits": branch_commits,
        "commits_since_idle_count": len(commits_since_idle),
        "commits_since_idle": commits_since_idle,
        "touched_files_since_idle": touched_files_since_idle,
    }


def fetch_sibling_conversations(
    *,
    project_id: Optional[str],
    exclude_conversation_id: Optional[str],
    idle_since_utc: Optional[str] = None,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Query ConversationService/ListConversations for active & recently archived sibling threads."""
    address, csrf, missing = _get_ls_env()
    if missing:
        return {
            "available": False,
            "reason": f"ConversationService env missing ({', '.join(missing)})",
            "updated_since_idle": [],
            "recent_siblings": [],
        }

    payload: Dict[str, Any] = {"pageSize": 30, "includeArchived": True}
    if project_id:
        payload["projectId"] = project_id
    try:
        resp = call_conversation_rpc(address, csrf, "ListConversations", payload, timeout=timeout)
    except Exception as exc:
        return {
            "available": False,
            "reason": str(exc),
            "updated_since_idle": [],
            "recent_siblings": [],
        }

    idle_dt = _parse_iso_utc(idle_since_utc)
    siblings: List[Dict[str, Any]] = []
    updated_since: List[Dict[str, Any]] = []
    for c in resp.get("conversations") or []:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("id") or "").strip()
        if not cid or cid == exclude_conversation_id:
            continue
        ann = c.get("annotations") if isinstance(c.get("annotations"), dict) else {}
        st = c.get("state") if isinstance(c.get("state"), dict) else {}
        title = redact_secrets(str(ann.get("title") or st.get("summary") or cid)[:90].replace("\n", " ").strip())
        summary = redact_secrets(" ".join(str(st.get("summary") or "").split())[:140])
        upd = str(st.get("updateTime") or "")
        entry = {
            "id": cid,
            "title": title,
            "link": f"[{title}](conversation://{cid})",
            "update_time": upd,
            "archived": bool(ann.get("archived", False)),
            "run_state": str(st.get("runState") or ""),
            "summary": summary,
        }
        siblings.append(entry)
        upd_dt = _parse_iso_utc(upd)
        if idle_dt is not None and upd_dt is not None and upd_dt > idle_dt:
            updated_since.append(entry)

    return {
        "available": True,
        "updated_since_idle_count": len(updated_since),
        "updated_since_idle": updated_since[:10],
        "recent_siblings": siblings[:8],
    }


def inspect_github_prs(cwd: Path, branch: Optional[str] = None, skip_gh: bool = False) -> Dict[str, Any]:
    """Best-effort read-only GitHub PR check via gh CLI (degrades gracefully if unauthenticated)."""
    if skip_gh:
        return {"available": False, "reason": "skipped"}
    if not shutil.which("gh"):
        return {"available": False, "reason": "gh CLI not installed"}
    if not cwd.is_dir():
        return {"available": False, "reason": "cwd missing"}
    try:
        auth = subprocess.run(
            ["gh", "auth", "status"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.0,
            check=False,
        )
        if auth.returncode != 0:
            return {"available": False, "reason": "gh not authenticated"}
        cp = subprocess.run(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "all",
                "--limit",
                "10",
                "--json",
                "number,title,state,url,headRefName,mergedAt,updatedAt,isDraft,reviewDecision",
            ],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6.0,
            check=False,
        )
        if cp.returncode != 0:
            return {"available": False, "reason": (cp.stderr or "gh pr list failed").strip()[:160]}
        prs = json.loads(cp.stdout) if cp.stdout.strip() else []
        branch_prs = [pr for pr in prs if branch and pr.get("headRefName") == branch]
        return {
            "available": True,
            "branch_prs": branch_prs,
            "recent_prs": prs[:10],
        }
    except Exception as exc:
        return {"available": False, "reason": str(exc)}


def run_catchup_probe(
    *,
    conversation_id: Optional[str] = None,
    project_id: Optional[str] = None,
    cwd: Optional[Path] = None,
    do_fetch: bool = False,
    skip_gh: bool = False,
    timeout: float = 5.0,
    app_data_dir: Optional[Path] = None,
    config_dir: Optional[Path] = None,
    cortex_dir: Optional[Path] = None,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Single-call read-only preflight probe for /catch-up:
    combines thread activity/bloat, multi-remote git drift since idle, newer sibling
    conversations in the same project, optional GitHub PRs, and pending triage count.
    """
    cid = (conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip() or None
    pid = (project_id or os.environ.get("ANTIGRAVITY_PROJECT_ID") or "").strip() or None
    work_cwd = cwd or Path.cwd()

    activity = inspect_thread_activity(conversation_id=cid, app_data_dir=app_data_dir, now_utc=now_utc)
    detected = detect_session_model(conversation_id=cid, app_data_dir=app_data_dir)
    project, _ = resolve_project(None, default_project_id=pid, config_dir=config_dir)
    git_drift = inspect_git_drift(work_cwd, idle_since_utc=activity.get("idle_since_utc"), do_fetch=do_fetch)
    siblings = fetch_sibling_conversations(
        project_id=pid,
        exclude_conversation_id=cid,
        idle_since_utc=activity.get("idle_since_utc"),
        timeout=timeout,
    )
    gh_prs = inspect_github_prs(
        work_cwd,
        branch=(git_drift or {}).get("branch"),
        skip_gh=skip_gh,
    )
    q = list_triage_queue(cortex_dir=cortex_dir, limit=5)

    ab_def = (git_drift or {}).get("ahead_behind_default") or {}
    triage_hints = {
        "has_newer_siblings": bool(siblings.get("updated_since_idle")),
        "default_branch_moved": bool((ab_def.get("behind") or 0) > 0 or (git_drift or {}).get("commits_since_idle_count", 0) > 0),
        "has_dirty_worktree": bool((git_drift or {}).get("dirty_count", 0) > 0),
        "on_feature_branch": bool((git_drift or {}).get("on_feature_branch", False)),
        "context_bloat_level": activity.get("context_bloat_level", "low"),
        "rehandoff_recommended": bool(activity.get("rehandoff_recommended", False)),
        "gh_available": bool(gh_prs.get("available", False)),
    }

    return {
        "ok": True,
        "conversation_id": cid,
        "project": project,
        "model": detected.get("latest_model") or detected.get("initial_model") or detected.get("settings_model"),
        "activity": activity,
        "git": git_drift,
        "siblings": siblings,
        "github": gh_prs,
        "triage_pending_count": q["pending_count"],
        "triage_hints": triage_hints,
    }


def _cmd_catchup(args: argparse.Namespace) -> int:
    res = run_catchup_probe(
        conversation_id=args.conversation_id,
        project_id=args.project_id,
        cwd=Path(args.cwd).expanduser() if args.cwd else None,
        do_fetch=bool(args.fetch),
        skip_gh=bool(args.no_gh),
        timeout=args.timeout,
    )
    return _emit(res, code=0 if res.get("ok") else 1)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Antigravity Conversation Handoff, Side-Quest, Cross-Project Relay & Event-Driven Triage."
    )
    sub = p.add_subparsers(dest="command", required=True)

    sp_ins = sub.add_parser("inspect", help="Inspect current session model, project, git snapshot & triage queue.")
    sp_ins.add_argument("--conversation-id", default=None)
    sp_ins.add_argument("--cwd", default=None)
    sp_ins.set_defaults(func=_cmd_inspect)

    sp_cu = sub.add_parser("catchup", help="Single-call read-only preflight probe for /catch-up (idle time, git drift, newer siblings, PRs).")
    sp_cu.add_argument("--conversation-id", default=None)
    sp_cu.add_argument("--project-id", default=None)
    sp_cu.add_argument("--cwd", default=None)
    sp_cu.add_argument("--fetch", action="store_true", help="Run non-destructive git fetch origin/zima before inspecting drift.")
    sp_cu.add_argument("--no-gh", action="store_true", help="Skip GitHub CLI PR lookup.")
    sp_cu.add_argument("--timeout", type=float, default=5.0)
    sp_cu.set_defaults(func=_cmd_catchup)

    sp_proj = sub.add_parser("projects", help="List registered Antigravity projects.")
    sp_proj.add_argument("--include-sidecars", action="store_true")
    sp_proj.set_defaults(func=_cmd_projects)

    sp_l = sub.add_parser("launch", help="Write a Handoff Packet and launch a new conversation.")
    sp_l.add_argument("--mode", choices=["wave", "side-quest", "cross-project", "triage"], default="wave")
    sp_l.add_argument("--title", default=None, help="User-visible title for the new conversation.")
    sp_l.add_argument("--goal", default=None, help="Concise objective for the new session.")
    sp_l.add_argument("--verify-gate", default=None, help="Binary pass/fail completion gate.")
    sp_l.add_argument("--verified-state", action="append", default=[], help="Verified runtime/repo fact (repeatable).")
    sp_l.add_argument("--dead-end", action="append", default=[], help="Failed hypothesis/dead end to avoid repeating (repeatable).")
    sp_l.add_argument("--next-step", action="append", default=[], help="Ordered next-wave step (repeatable).")
    sp_l.add_argument("--key-file", action="append", default=[], help="Important file path (repeatable).")
    sp_l.add_argument("--notes", default="", help="Optional extra context markdown.")
    sp_l.add_argument("--extra-instruction", default="", help="Optional extra 1-line note appended to initial prompt.")
    sp_l.add_argument("--packet-json", default=None, help="JSON file path or '-' for stdin supplying structured packet fields.")
    sp_l.add_argument("--model", default="same", help="Model ID/alias (default: 'same' = exact current session model).")
    sp_l.add_argument("--project", default=None, help="Target project name, repo folder, or UUID (default: current project).")
    sp_l.add_argument("--wave", default=None, help="Optional wave tag (e.g. wave-2).")
    sp_l.add_argument("--tag", action="append", default=[], help="Extra tag (repeatable).")
    sp_l.add_argument("--log-path", action="append", default=[], help="Attach redacted tail of log/report file (repeatable).")
    sp_l.add_argument("--cwd", default=None, help="Workspace directory for git snapshot.")
    sp_l.add_argument("--no-git-snapshot", action="store_true")
    sp_l.add_argument("--autonomous-loop", action="store_true", help="Embed /goal-style verify-until-green contract in prompt.")
    sp_l.add_argument("--stage-only", action="store_true", help="Create conversation idle (no prompt) so user can trigger /goal or edit first.")
    sp_l.add_argument("--pin", action="store_true", help="Pin the newly created conversation.")
    sp_l.add_argument("--archive", action="store_true", help="Archive the outgoing conversation after launch succeeds (requires --wrap-completed or --skip-wrap-reason).")
    sp_l.add_argument("--unpin-old", action="store_true", help="Also unpin the outgoing conversation when archiving.")
    sp_l.add_argument("--wrap-completed", action="store_true", help="Attest that /wrap Steps 1-3 (docs publish, git/changelog/push, Cortex distill, dream + peer sync) completed before archiving.")
    sp_l.add_argument("--wrap-summary", default="", help="Concise 1-line summary of /wrap closeout actions to embed in handoff.md.")
    sp_l.add_argument("--skip-wrap-reason", default="", help="Explicit user opt-out reason when archiving without running /wrap.")
    sp_l.add_argument("--packet-name", default=None, help="Custom filename stem for the handoff packet.")
    sp_l.add_argument("--from-conversation-id", default=None, help="Override source conversation ID.")
    sp_l.add_argument("--dry-run", action="store_true", help="Preview resolved model/project/packet without calling ConversationService.")
    sp_l.add_argument("--timeout", type=float, default=10.0)
    sp_l.set_defaults(func=_cmd_launch)

    sp_eq = sub.add_parser("enqueue", help="Enqueue an event-driven triage alert (headless; zero LS env needed).")
    sp_eq.add_argument("--source", required=True, help="Producer job/service name (e.g. physproof-overnight-purity).")
    sp_eq.add_argument("--title", required=True, help="Short alert title.")
    sp_eq.add_argument("--summary", required=True, help="Concise failure/alert summary.")
    sp_eq.add_argument("--severity", choices=["critical", "warn", "warning", "info"], default="warn")
    sp_eq.add_argument("--project", default=None, help="Target Antigravity project name, folder, or UUID.")
    sp_eq.add_argument("--model", default=None, help="Target model ID/alias (default: inherits draining session model).")
    sp_eq.add_argument("--verify-gate", default="")
    sp_eq.add_argument("--next-step", action="append", default=[])
    sp_eq.add_argument("--dead-end", action="append", default=[])
    sp_eq.add_argument("--log-path", action="append", default=[])
    sp_eq.add_argument("--dedupe-key", default=None, help="Deduplicate repeated pending failures under this key.")
    sp_eq.set_defaults(func=_cmd_enqueue)

    sp_q = sub.add_parser("queue", help="Inspect pending and recently dispatched triage queue items.")
    sp_q.add_argument("--limit", type=int, default=20)
    sp_q.set_defaults(func=_cmd_queue)

    sp_dr = sub.add_parser("drain", help="Drain pending triage queue items into sidebar conversations.")
    sp_dr.add_argument("--limit", type=int, default=10)
    sp_dr.add_argument("--min-severity", choices=["critical", "warn", "info"], default="info")
    sp_dr.add_argument("--model", default=None, help="Fallback model for events without an explicit model (default: current session model).")
    sp_dr.add_argument("--stage-only", action="store_true")
    sp_dr.add_argument("--dry-run", action="store_true")
    sp_dr.add_argument("--timeout", type=float, default=10.0)
    sp_dr.set_defaults(func=_cmd_drain)

    sp_sc = sub.add_parser("scaffold-sidecar", help="Generate (or stage disabled) morning-event-triage sidecar.json.")
    sp_sc.add_argument("--cron", default="CRON_TZ=UTC 45 7 * * *")
    sp_sc.add_argument("--model", default="same")
    sp_sc.add_argument("--sidecar-id", default="morning-event-triage")
    sp_sc.add_argument("--display-name", default="Morning Event-Driven Triage Dispatcher")
    sp_sc.add_argument("--write", action="store_true", help="Write disabled sidecar.json into ~/.gemini/config/sidecars/<id>/.")
    sp_sc.set_defaults(func=_cmd_scaffold_sidecar)

    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
