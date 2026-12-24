#!/usr/bin/env python3
"""
Cortex Markdown Report & Artifact Indexer + Cross-Peer Archive Mirror.
Pure Python 3.9+ stdlib — scans ~/.gemini/antigravity/brain/<conv_id>/*.md,
extracts compact FTS5-searchable metadata into cortex.db (artifacts + artifacts_fts),
mirrors top-level reports into ~/Documents/Antigravity-Reports/<host>/,
and bidirectionally syncs mirrored reports across Antigravity mesh peers.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from private_files import private_file  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))
BRAIN_DIR = Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR", os.path.expanduser("~/.gemini/antigravity/brain")))
DEFAULT_MIRROR_DIR = Path(os.environ.get("ANTIGRAVITY_REPORTS_DIR", os.path.expanduser("~/Documents/Antigravity-Reports")))
MESH_DIR = Path(os.environ.get("ANTIGRAVITY_MESH_DIR", str(Path.home() / ".config" / "antigravity-mesh")))
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"
MAX_MIRROR_TRANSFER_BYTES = int(2.5 * 1024 * 1024)  # 2.5 MiB hard ceiling (50% of Peer Mesh 5 MiB limit)


def _mesh_paths() -> Tuple[Path, Path]:
    env_dir = os.environ.get("ANTIGRAVITY_MESH_DIR", "").strip()
    if env_dir:
        mdir = Path(env_dir).expanduser()
        return mdir / "peers.json", mdir / "token"
    return PEERS_FILE, TOKEN_FILE


def _is_mirror_sync_allowed(cortex_dir: Path) -> Tuple[bool, str]:
    """Block test/tempdir sync contamination when CORTEX_NO_SYNC=1 or cortex_dir is non-canonical."""
    if os.environ.get("CORTEX_NO_SYNC", "").strip().lower() in ("1", "true", "yes", "on"):
        return False, "CORTEX_NO_SYNC=1"
    if os.environ.get("CORTEX_ALLOW_CUSTOM_DIR_SYNC", "").strip().lower() in ("1", "true", "yes", "on"):
        return True, ""
    try:
        canonical = (Path.home() / ".gemini" / "cortex").resolve()
        if cortex_dir.resolve() != canonical:
            return False, "non-canonical cortex_dir (set CORTEX_ALLOW_CUSTOM_DIR_SYNC=1 to override)"
    except Exception:
        pass
    return True, ""


def _normalize_mirror_rel_path(host_name: str, mirror_path: str, file_path: str, updated_at: str = "") -> str:
    """Repair missing or legacy OS-absolute mirror_path values into safe POSIX `<host>/<YYYY-MM-DD>_<filename>`."""
    safe_host = sanitize_host_segment(host_name)
    raw = (mirror_path or "").strip().replace("\\", "/")
    if raw and not raw.startswith("/") and not re.match(r"^[A-Za-z]:", raw):
        parts = [p for p in raw.split("/") if p]
        if len(parts) == 2 and parts[0] == safe_host and parts[1] not in (".", "..") and parts[1].lower().endswith((".md", ".markdown")):
            return f"{parts[0]}/{parts[1]}"
    fname = Path((raw or file_path or "").replace("\\", "/")).name
    if not fname or fname in (".", "..") or not fname.lower().endswith((".md", ".markdown")):
        return ""
    if re.match(r"^\d{4}[-_]\d{2}[-_]\d{2}[-_]", fname):
        mirror_fname = fname
    else:
        date_s = (updated_at or "").strip()[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_s):
            date_s = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        mirror_fname = f"{date_s}_{fname}"
    return f"{safe_host}/{mirror_fname}"

PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)",
    re.IGNORECASE,
)

SECRET_RE = re.compile(
    r"(?:ops_eyJ[A-Za-z0-9_\-.+/=]{20,}|ops_[A-Za-z0-9_\-.+/=]{16,}|"
    r"sk-proj-[A-Za-z0-9_\-]{20,}|sk-ant-[A-Za-z0-9_\-]{20,}|sk-[A-Za-z0-9_\-]{16,}|"
    r"gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"(?:AKIA|ASIA)[0-9A-Z]{16}|"
    r"xox[baprs]-[A-Za-z0-9\-]{10,}|"
    r"4/0[A-Za-z0-9_\-]{20,}|ya29\.[A-Za-z0-9._\-]{20,}|AIza[0-9A-Za-z_\-]{20,}|"
    r"(?i:Bearer|Basic)\s+[A-Za-z0-9._\-+/=]{16,}|fmu1-[A-Za-z0-9_\-]{10,}|"
    r"tskey-[A-Za-z0-9_\-]{10,}|tvly-[A-Za-z0-9_\-]{15,}|aas_et/[A-Za-z0-9_\-]{10,}|"
    r"access-(?:production|sandbox|development)-[0-9a-fA-F\-]{20,}|"
    r"eyJ[A-Za-z0-9_\-]{12,}\.eyJ[A-Za-z0-9_\-]{12,}\.[A-Za-z0-9_\-]{12,}|"
    r"crsr_[0-9a-fA-F]{24,}|whsec_[A-Za-z0-9+/=_\-]{16,}|agy_mcp_[A-Za-z0-9_\-]{20,})"
)

SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def sanitize_host_segment(host: str) -> str:
    h = (host or "").strip()
    if not SAFE_HOST_RE.match(h) or h in (".", ".."):
        raise ValueError(f"Invalid host identifier: {host!r}")
    return h


def safe_mirror_target(mirror_dir: Path, rel_path: str) -> Path:
    raw = (rel_path or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or "\x00" in raw or re.match(r"^[A-Za-z]:", raw):
        raise ValueError(f"Unsafe mirror path: {rel_path!r}")
    parts = [p for p in raw.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"Unsafe mirror path traversal: {rel_path!r}")
    root_res = mirror_dir.resolve()
    cand = (root_res / Path(*parts)).resolve()
    try:
        cand.relative_to(root_res)
    except ValueError as exc:
        raise ValueError(f"Mirror path escapes root: {rel_path!r}") from exc
    return cand

ARTIFACTS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    host TEXT NOT NULL,
    file_path TEXT NOT NULL,
    filename TEXT NOT NULL DEFAULT '',
    conversation_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    doc_type TEXT NOT NULL DEFAULT 'report',
    headings TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    mirror_path TEXT NOT NULL DEFAULT '',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'brain',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(host, file_path)
);
CREATE VIRTUAL TABLE IF NOT EXISTS artifacts_fts USING fts5(
    title, summary, headings, tags, doc_type, host, filename, file_path,
    content='artifacts', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS artifacts_ai AFTER INSERT ON artifacts BEGIN
    INSERT INTO artifacts_fts(rowid, title, summary, headings, tags, doc_type, host, filename, file_path)
    VALUES (new.id, new.title, new.summary, new.headings, new.tags, new.doc_type, new.host, new.filename, new.file_path);
END;
CREATE TRIGGER IF NOT EXISTS artifacts_ad AFTER DELETE ON artifacts BEGIN
    INSERT INTO artifacts_fts(artifacts_fts, rowid, title, summary, headings, tags, doc_type, host, filename, file_path)
    VALUES ('delete', old.id, old.title, old.summary, old.headings, old.tags, old.doc_type, old.host, old.filename, old.file_path);
END;
CREATE TRIGGER IF NOT EXISTS artifacts_au AFTER UPDATE ON artifacts BEGIN
    INSERT INTO artifacts_fts(artifacts_fts, rowid, title, summary, headings, tags, doc_type, host, filename, file_path)
    VALUES ('delete', old.id, old.title, old.summary, old.headings, old.tags, old.doc_type, old.host, old.filename, old.file_path);
    INSERT INTO artifacts_fts(rowid, title, summary, headings, tags, doc_type, host, filename, file_path)
    VALUES (new.id, new.title, new.summary, new.headings, new.tags, new.doc_type, new.host, new.filename, new.file_path);
END;
"""

DOMAIN_KEYWORDS: Dict[str, List[str]] = {
    "mac-host": ["mac-host", "macos", "macbook", "apple silicon", "darwin"],
    "linux-arm-host": ["linux-arm-host", "linux-arm-host", "omarchy arm64", "aurora silicon"],
    "win-host": ["win-host", "legion-win", "windows 11", "windows", "rtx 5090"],
    "linux-x86-host": ["linux-x86-host", "linux-x86-host", "legion-omarchy", "omarchy x86_64"],
    "homelab-host": ["homelab-host", "zimaboard", "proxmox", "projects-sync"],
    "pixel": ["pixel 10", "pixel", "android 17", "android-phone", "scrcpy"],
    "security": ["security", "malware", "telemetry", "firewall", "hardening", "yubikey", "1password", "passkey"],
    "privacy": ["privacy", "ccpa", "cpra", "data broker", "deletion", "debt", "fdic", "fcra", "fdcpa", "spam"],
    "1password": ["1password", "passkey", "op-bot"],
    "yubikey": ["yubikey", "fido2", "webauthn"],
    "cloudflare": ["cloudflare", "example.com", "dns", "workers"],
    "mesh": ["mesh", "tailscale", "remote desktop", "peer-mesh", "sunshine", "moonlight", "rustdesk", "ssh"],
    "network": ["home network", "router", "unifi", "lan", "wifi", "wi-fi"],
    "garmin": ["garmin", "strava", "fit ", "endurance", "athlete"],
    "beeper": ["beeper", "matrix", "rcs", "imessage"],
    "mediahub": ["mediahub", "qbittorrent", "transmission", "prowlarr", "jellyfin", "torrent"],
    "google-photos": ["google photos", "immich", "exif", "rclone"],
    "chrome": ["chrome 158", "chrome", "cdp", "devtools"],
    "pg32ucdp": ["pg32ucdp", "oled", "kvm", "240hz", "hdr"],
    "gaming": ["gaming", "benchmark", "175 w", "rtx hdr", "gamedev"],
    "sonos": ["sonos", "beam", "beamlink", "spdif"],
    "dictation": ["push-to-talk", "ptt", "dictation", "whisper"],
    "debloat": ["debloat", "startup", "reinstall", "boot speedup", "bloat"],
    "antigravity": ["antigravity", "cortex", "super-agency", "mcp"],
    "government": ["login.gov", "unemployment", "driver license", "foia", "ipra"],
}


def redact_secrets(text: str) -> str:
    try:
        import cortex_engine
        return cortex_engine.redact_secrets(text)
    except Exception:
        return SECRET_RE.sub("[REDACTED_SECRET]", PEM_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", text or ""))


def detect_host() -> str:
    try:
        peers_file, _ = _mesh_paths()
        if peers_file.exists():
            cfg = json.loads(peers_file.read_text(encoding="utf-8"))
            s = (cfg.get("self") or "").strip()
            if s:
                return s
    except Exception:
        pass
    hn = socket.gethostname().split(".")[0].strip()
    if hn.lower() in ("legion-win", "win-host"):
        return "win-host"
    return hn or "local"


def canonical_lf_bytes(data: bytes) -> bytes:
    """Normalize CRLF/CR line endings to canonical LF bytes for cross-OS hash parity."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def canonical_lf_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def canonical_sha256_file(path: Path) -> str:
    return hashlib.sha256(canonical_lf_bytes(path.read_bytes())).hexdigest()


def write_utf8_lf(path: Path, text: str) -> None:
    import cortex_runtime as _rt

    _rt.atomic_write_text(path, canonical_lf_text(text))


def ensure_artifacts_db(cortex_dir: Path = CORTEX_DIR) -> sqlite3.Connection:
    cortex_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(private_file(cortex_dir / "cortex.db"), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.executescript(ARTIFACTS_SCHEMA_SQL)
    conn.commit()
    return conn


def _clean_md_inline(text: str) -> str:
    # Strip markdown links [label](url) -> label, inline code ticks, bold/italic markers (preserving snake_case underscores)
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("`", "")
    text = re.sub(r"\*{1,3}", "", text)
    text = re.sub(r"(?<!\w)_{1,3}|_{1,3}(?!\w)", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def classify_doc_type(filename: str, title: str) -> str:
    fn_low = (filename or "").lower()
    blob = f"{filename} {title}".lower()
    if any(k in blob for k in ("dossier", "forensic court", "debt forensics")):
        return "dossier"
    if (
        fn_low.startswith("council_")
        or "_council_" in fn_low
        or "/docs/council/" in fn_low.replace("\\", "/")
        or any(k in blob for k in ("decision record", "executive council verdict", "executive council decision"))
    ):
        return "decision"
    if any(k in blob for k in ("catalog", "179_verified", "179 repos")):
        return "catalog"
    if any(k in blob for k in ("briefing", "executive_briefing")):
        return "briefing"
    if any(k in blob for k in ("walkthrough", "showcase")):
        return "walkthrough"
    if any(k in blob for k in ("implementation_plan", "proposal", "reinstall_inventory")):
        return "plan"
    if any(k in blob for k in ("blueprint", "architecture", "playbook", "master_guide", "guide")):
        return "blueprint"
    if any(k in blob for k in ("audit", "security_scan", "security_review", "telemetry", "benchmark", "remediation")):
        return "audit"
    if any(k in blob for k in ("research", "deep_dive", "deep_dives")):
        return "research"
    if any(k in blob for k in ("dashboard", "execution_log")):
        return "log"
    return "report"


def extract_tags(filename: str, title: str, headings: str, doc_type: str, host: str) -> str:
    blob = f"{filename} {title} {headings}".lower()
    tags = [host.lower(), doc_type]
    for tag, kws in DOMAIN_KEYWORDS.items():
        if any(kw in blob for kw in kws):
            if tag not in tags:
                tags.append(tag)
    return ",".join(tags[:12])


def _extract_prose_after(lines: List[str], start_idx: int, max_chars: int = 340) -> str:
    chunks: List[str] = []
    in_code = False
    for raw in lines[start_idx : start_idx + 80]:
        s = raw.strip()
        if s.startswith("```") or s.startswith("~~~"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if not s:
            if chunks and sum(len(c) for c in chunks) >= 120:
                break
            continue
        if s.startswith("#"):
            if chunks:
                break
            continue
        if s in ("---", "***", "___") or s.startswith("|") or s.startswith("<!--"):
            continue
        # Strip leading blockquote marker
        if s.startswith(">"):
            s = s.lstrip(">").strip()
            if not s or s.startswith("[!"):
                continue
        # Skip short metadata key-value header lines like "Date: 2026-11-26 | Host: mac-host" or "**Date:** 2026-11-26"
        if (
            re.match(
                r"^(?:\*{1,2}|_{1,2})?(?:Date|Generated|Updated|Host|Machine|Scope|Status|Author|Prepared|Version|Conversation|Target|System)(?:\s*:(?:\*{1,2}|_{1,2})?|(?:\*{1,2}|_{1,2})\s*:)",
                s,
                re.I,
            )
            and len(s) < 160
        ):
            continue
        if s.startswith(("- ", "* ", "• ")):
            item = _clean_md_inline(s[2:])
            if len(item) >= 24:
                chunks.append(item)
        else:
            cleaned = _clean_md_inline(s)
            if len(cleaned) >= 24:
                chunks.append(cleaned)
        if sum(len(c) for c in chunks) >= max_chars:
            break
    joined = " ".join(chunks)
    if len(joined) > max_chars:
        joined = joined[: max_chars - 1].rsplit(" ", 1)[0].rstrip(".,;:") + "…"
    return redact_secrets(joined)


def parse_markdown_metadata(path: Path, host: str, conversation_id: str = "", source: str = "brain") -> Dict[str, Any]:
    raw_bytes = path.read_bytes()
    norm_bytes = canonical_lf_bytes(raw_bytes)
    sha256 = hashlib.sha256(norm_bytes).hexdigest()
    text = norm_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()

    # Strip optional YAML frontmatter
    body_start = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, min(len(lines), 40)):
            if lines[i].strip() == "---":
                body_start = i + 1
                break

    title = ""
    title_idx = body_start
    headings_list: List[str] = []
    exec_idx: Optional[int] = None
    in_code = False

    for idx in range(body_start, len(lines)):
        s = lines[idx].strip()
        if s.startswith("```") or s.startswith("~~~"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if s.startswith("# ") and not title:
            title = _clean_md_inline(s[2:])[:160]
            title_idx = idx + 1
        elif s.startswith("## "):
            h = _clean_md_inline(s[3:])[:90]
            if h:
                headings_list.append(h)
                if exec_idx is None and idx < body_start + 120 and any(
                    k in h.lower() for k in ("executive summary", "verdict", "tldr", "tl;dr", "overview", "summary", "key findings", "bottom line")
                ):
                    exec_idx = idx + 1
        elif s.startswith("### ") and len(headings_list) < 6:
            h = _clean_md_inline(s[4:])[:80]
            if h:
                headings_list.append(h)

    if not title:
        title = path.stem.replace("_", " ").replace("-", " ").title()

    summary = ""
    if exec_idx is not None:
        summary = _extract_prose_after(lines, exec_idx)
    if len(summary) < 60:
        alt = _extract_prose_after(lines, title_idx)
        if len(alt) > len(summary):
            summary = alt

    headings_str = " · ".join(headings_list[:12])[:520]
    doc_type = classify_doc_type(path.name, title)
    tags = extract_tags(path.name, title, headings_str, doc_type, host)

    st = path.stat()
    upd_dt = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
    crt_ts = getattr(st, "st_birthtime", None) or st.st_mtime
    crt_dt = datetime.fromtimestamp(crt_ts, tz=timezone.utc)

    # Build clean sortable mirror path: <host>/<YYYY-MM-DD>_<filename> (avoid double date prefix)
    local_date = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
    fname = path.name
    if re.match(r"^\d{4}[-_]\d{2}[-_]\d{2}[-_]", fname):
        mirror_fname = fname
    else:
        mirror_fname = f"{local_date}_{fname}"
    safe_host = sanitize_host_segment(host)
    mirror_path = f"{safe_host}/{mirror_fname}"

    return {
        "host": host,
        "file_path": str(path),
        "filename": fname,
        "conversation_id": conversation_id,
        "title": title,
        "doc_type": doc_type,
        "headings": headings_str,
        "summary": summary,
        "tags": tags,
        "mirror_path": mirror_path,
        "size_bytes": len(norm_bytes),
        "sha256": sha256,
        "source": source,
        "created_at": crt_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "updated_at": upd_dt.strftime("%Y-%m-%d %H:%M:%S"),
    }


def upsert_artifact_row(conn: sqlite3.Connection, item: Dict[str, Any], force: bool = False) -> str:
    cur = conn.execute(
        "SELECT id, sha256, updated_at, mirror_path FROM artifacts WHERE host = ? AND file_path = ?",
        (item["host"], item["file_path"]),
    ).fetchone()
    if cur is None:
        conn.execute(
            """INSERT INTO artifacts
               (host, file_path, filename, conversation_id, title, doc_type, headings, summary, tags,
                mirror_path, size_bytes, sha256, source, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                item["host"],
                item["file_path"],
                item.get("filename", ""),
                item.get("conversation_id", ""),
                item["title"],
                item.get("doc_type", "report"),
                item.get("headings", ""),
                item.get("summary", ""),
                item.get("tags", ""),
                item.get("mirror_path", ""),
                int(item.get("size_bytes", 0)),
                item.get("sha256", ""),
                item.get("source", "brain"),
                item.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                item.get("updated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        return "inserted"

    if not force and cur["sha256"] == item.get("sha256", "") and cur["mirror_path"] == item.get("mirror_path", ""):
        return "unchanged"

    conn.execute(
        """UPDATE artifacts
           SET filename = ?, conversation_id = ?, title = ?, doc_type = ?, headings = ?,
               summary = ?, tags = ?, mirror_path = ?, size_bytes = ?, sha256 = ?,
               source = ?, updated_at = ?
           WHERE id = ?""",
        (
            item.get("filename", ""),
            item.get("conversation_id", ""),
            item["title"],
            item.get("doc_type", "report"),
            item.get("headings", ""),
            item.get("summary", ""),
            item.get("tags", ""),
            item.get("mirror_path", ""),
            int(item.get("size_bytes", 0)),
            item.get("sha256", ""),
            item.get("source", "brain"),
            item.get("updated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            cur["id"],
        ),
    )
    return "updated"


def unique_mirror_path(conn: sqlite3.Connection, host: str, file_path: str, mirror_path: str) -> str:
    """Give a report its own mirror file when another report already holds the same name on the same day."""
    if not mirror_path or not conn.execute(
        "SELECT 1 FROM artifacts WHERE host = ? AND mirror_path = ? COLLATE NOCASE AND file_path != ? LIMIT 1",
        (host, mirror_path, file_path),
    ).fetchone():
        return mirror_path
    stem, ext = os.path.splitext(mirror_path)
    return f"{stem}--{hashlib.sha256(file_path.encode('utf-8', 'replace')).hexdigest()[:8]}{ext}"


def scan_local_brain(
    cortex_dir: Path = CORTEX_DIR,
    brain_dir: Path = BRAIN_DIR,
    mirror_dir: Optional[Path] = DEFAULT_MIRROR_DIR,
    host: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    host_name = host or detect_host()
    conn = ensure_artifacts_db(cortex_dir)
    inserted = 0
    updated = 0
    unchanged = 0
    mirrored = 0
    new_or_changed: List[Dict[str, Any]] = []
    mirrored_manifest: List[Dict[str, Any]] = []

    try:
        if brain_dir.exists():
            # Top-level artifacts only: <brain_dir>/<conversation_id>/<file>.md
            for conv_dir in sorted(brain_dir.iterdir()):
                if not conv_dir.is_dir() or conv_dir.name.startswith("."):
                    continue
                conv_id = conv_dir.name
                for md_file in sorted(conv_dir.glob("*.md")):
                    if not md_file.is_file():
                        continue
                    try:
                        # Check previous mirror_path before upsert in case mtime date changed
                        prev = conn.execute(
                            "SELECT mirror_path FROM artifacts WHERE host = ? AND file_path = ?",
                            (host_name, str(md_file)),
                        ).fetchone()
                        meta = parse_markdown_metadata(md_file, host=host_name, conversation_id=conv_id, source="brain")
                        meta["mirror_path"] = unique_mirror_path(conn, host_name, meta["file_path"], meta["mirror_path"])
                        status = upsert_artifact_row(conn, meta, force=force)
                        if status == "inserted":
                            inserted += 1
                            new_or_changed.append({"title": meta["title"], "doc_type": meta["doc_type"], "file_path": meta["file_path"], "status": status})
                        elif status == "updated":
                            updated += 1
                            new_or_changed.append({"title": meta["title"], "doc_type": meta["doc_type"], "file_path": meta["file_path"], "status": status})
                        else:
                            unchanged += 1

                        if mirror_dir is not None and meta["mirror_path"]:
                            dest = mirror_dir / meta["mirror_path"]
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            # Remove old date-prefixed copy if renamed
                            if prev and prev["mirror_path"] and prev["mirror_path"] != meta["mirror_path"]:
                                old_dest = mirror_dir / prev["mirror_path"]
                                still_used = conn.execute(
                                    "SELECT 1 FROM artifacts WHERE mirror_path = ? COLLATE NOCASE LIMIT 1", (prev["mirror_path"],)
                                ).fetchone()
                                if old_dest.exists() and not still_used:
                                    try:
                                        old_dest.unlink()
                                    except Exception:
                                        pass
                            redacted_md = redact_secrets(md_file.read_text(encoding="utf-8", errors="replace"))
                            redacted_bytes = canonical_lf_bytes(redacted_md.encode("utf-8"))
                            redacted_sha = hashlib.sha256(redacted_bytes).hexdigest()
                            need_copy = True
                            if dest.exists():
                                cur_sha = canonical_sha256_file(dest)
                                if cur_sha == redacted_sha:
                                    need_copy = False
                            if need_copy:
                                st = md_file.stat()
                                dest.write_bytes(redacted_bytes)
                                try:
                                    os.utime(dest, (st.st_atime, st.st_mtime))
                                except Exception:
                                    pass
                                mirrored += 1
                            if len(redacted_bytes) <= MAX_MIRROR_TRANSFER_BYTES:
                                mirrored_manifest.append(
                                    {
                                        "host": host_name,
                                        "mirror_path": meta["mirror_path"],
                                        "full_mirror_path": str(dest),
                                        "sha256": redacted_sha,
                                        "size_bytes": len(redacted_bytes),
                                    }
                                )
                    except Exception:
                        continue

        # Also mirror non-brain artifacts owned by this host (e.g., source='workspace' / manually upserted reports)
        # and repair any legacy OS-absolute mirror_path rows so peer mirror sync achieves full parity.
        if mirror_dir is not None:
            seen_mpaths = {m["mirror_path"] for m in mirrored_manifest}
            extra_rows = conn.execute(
                "SELECT id, file_path, mirror_path, updated_at, source FROM artifacts WHERE host = ?",
                (host_name,),
            ).fetchall()
            for row in extra_rows:
                try:
                    raw_mp = str(row["mirror_path"] or "")
                    norm_mp = _normalize_mirror_rel_path(host_name, raw_mp, str(row["file_path"] or ""), str(row["updated_at"] or ""))
                    norm_mp = unique_mirror_path(conn, host_name, str(row["file_path"] or ""), norm_mp)
                    if not norm_mp or norm_mp in seen_mpaths:
                        continue
                    dest = safe_mirror_target(mirror_dir, norm_mp)
                    if dest.suffix.lower() not in (".md", ".markdown"):
                        continue
                    src_fp = Path(os.path.expanduser(str(row["file_path"] or "")))
                    if src_fp.is_file() and src_fp.suffix.lower() in (".md", ".markdown"):
                        redacted_md = redact_secrets(src_fp.read_text(encoding="utf-8", errors="replace"))
                        redacted_bytes = canonical_lf_bytes(redacted_md.encode("utf-8"))
                        redacted_sha = hashlib.sha256(redacted_bytes).hexdigest()
                        if len(redacted_bytes) > MAX_MIRROR_TRANSFER_BYTES:
                            continue
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        if not dest.exists() or canonical_sha256_file(dest) != redacted_sha:
                            st = src_fp.stat()
                            dest.write_bytes(redacted_bytes)
                            try:
                                os.utime(dest, (st.st_atime, st.st_mtime))
                            except Exception:
                                pass
                            mirrored += 1
                    elif dest.is_file():
                        redacted_md = redact_secrets(dest.read_text(encoding="utf-8", errors="replace"))
                        redacted_bytes = canonical_lf_bytes(redacted_md.encode("utf-8"))
                        redacted_sha = hashlib.sha256(redacted_bytes).hexdigest()
                        if len(redacted_bytes) > MAX_MIRROR_TRANSFER_BYTES:
                            continue
                        if canonical_sha256_file(dest) != redacted_sha:
                            dest.write_bytes(redacted_bytes)
                            mirrored += 1
                    else:
                        continue

                    if raw_mp != norm_mp:
                        conn.execute("UPDATE artifacts SET mirror_path = ? WHERE id = ?", (norm_mp, row["id"]))
                    seen_mpaths.add(norm_mp)
                    mirrored_manifest.append(
                        {
                            "host": host_name,
                            "mirror_path": norm_mp,
                            "full_mirror_path": str(dest),
                            "sha256": redacted_sha,
                            "size_bytes": len(redacted_bytes),
                        }
                    )
                except Exception:
                    continue

        conn.commit()
        total_in_db = conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
        host_in_db = conn.execute("SELECT COUNT(*) FROM artifacts WHERE host = ?", (host_name,)).fetchone()[0]
    finally:
        conn.close()

    if mirror_dir is not None:
        write_mirror_index(cortex_dir=cortex_dir, mirror_dir=mirror_dir)

    return {
        "ok": True,
        "host": host_name,
        "brain_dir": str(brain_dir),
        "mirror_dir": str(mirror_dir) if mirror_dir else None,
        "inserted": inserted,
        "updated": updated,
        "unchanged": unchanged,
        "mirrored_written": mirrored,
        "host_artifacts_total": host_in_db,
        "all_artifacts_total": total_in_db,
        "new_or_changed": new_or_changed,
        "manifest": mirrored_manifest,
    }


def write_mirror_index(cortex_dir: Path = CORTEX_DIR, mirror_dir: Path = DEFAULT_MIRROR_DIR) -> Path:
    mirror_dir.mkdir(parents=True, exist_ok=True)
    conn = ensure_artifacts_db(cortex_dir)
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM artifacts ORDER BY updated_at DESC, id DESC"
            ).fetchall()
        ]
    finally:
        conn.close()

    by_host: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by_host.setdefault(r["host"], []).append(r)

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Antigravity Reports & Audits Archive",
        "",
        f"> Auto-synced sovereign index across mesh peers · **{len(rows)} reports** across **{len(by_host)} host(s)** · Updated `{now_utc}`.",
        "> Indexed in Cortex FTS5 (`cortex.db` -> `artifacts`) and browsable live inside **Cortex Hub -> Reports & Audits**.",
        "",
    ]

    for h in sorted(by_host.keys()):
        items = by_host[h]
        lines.append(f"## `{h}` ({len(items)} reports)")
        lines.append("")
        lines.append("| Date | Type | Size | Report | Summary |")
        lines.append("|---|---|---:|---|---|")
        for r in items:
            date_s = (r.get("updated_at") or "")[:10]
            dtype = r.get("doc_type") or "report"
            kb = max(1, round((r.get("size_bytes") or 0) / 1024))
            mpath = (r.get("mirror_path") or "").replace("\\", "/")
            title_safe = (r.get("title") or r.get("filename") or "").replace("|", "\\|")
            summ_safe = (r.get("summary") or "").replace("|", "\\|").replace("\n", " ")[:180]
            link_target = mpath if mpath and (mirror_dir / mpath).exists() else ""
            link = f"[{title_safe}]({link_target})" if link_target else title_safe
            lines.append(f"| `{date_s}` | `{dtype}` | {kb} KB | {link} | {summ_safe} |")
        lines.append("")

    readme = mirror_dir / "README.md"
    write_utf8_lf(readme, "\n".join(lines))
    return readme


def _load_mesh() -> Tuple[Dict[str, Any], str]:
    peers_file, token_file = _mesh_paths()
    cfg = json.loads(peers_file.read_text(encoding="utf-8"))
    token = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if not token:
        token = token_file.read_text(encoding="utf-8").strip()
    return cfg, token


def _http_call(
    peer_meta: Dict[str, Any],
    token: str,
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    import ssl  # here, not at the top: the hooks import this module and never make a request
    import urllib.request

    url = peer_meta["url"].rstrip("/") + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    self_peer = ""
    try:
        peers_file, _ = _mesh_paths()
        if peers_file.exists():
            self_peer = (json.loads(peers_file.read_text(encoding="utf-8")).get("self") or "").strip()
    except Exception:
        pass
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "X-Mesh-Client": "cortex-artifacts",
    }
    if self_peer:
        headers["X-Mesh-From"] = self_peer
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    # No redirects: urllib would re-send the mesh token to the new host
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args: Any, **kwargs: Any) -> None:
            return None

    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _remote_mirror_root(peer_meta: Dict[str, Any]) -> str:
    explicit = (peer_meta.get("mirror_dir") or "").strip()
    if explicit:
        return explicit.rstrip("/\\")
    os_name = (peer_meta.get("os") or "").lower()
    is_win = os_name == "windows"
    is_linux = os_name == "linux"
    user = peer_meta.get("user") or (getpass.getuser() if is_win else getpass.getuser().lower())
    if is_win:
        return f"C:\\Users\\{user}\\Documents\\Antigravity-Reports"
    if is_linux:
        return f"/home/{user}/Documents/Antigravity-Reports"
    return f"/Users/{user}/Documents/Antigravity-Reports"


def _remote_python_bin(peer_meta: Dict[str, Any]) -> str:
    if peer_meta.get("python"):
        return str(peer_meta["python"])
    os_name = (peer_meta.get("os") or "").lower()
    if os_name == "windows":
        return "python"
    if os_name == "linux":
        return "python3"
    return "/opt/homebrew/bin/python3"


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _remote_py_cmd(is_win: bool, py_bin: str, script: str, args: List[str]) -> str:
    if is_win:
        parts = [f"& {_ps_quote(py_bin)}", "-X", "utf8", _ps_quote(script)] + [_ps_quote(a) for a in args]
        return " ".join(parts)
    parts = [shlex.quote(py_bin), "-X", "utf8", shlex.quote(script)] + [shlex.quote(a) for a in args]
    return " ".join(parts)


def sync_mirrors_with_peers(
    cortex_dir: Path = CORTEX_DIR,
    mirror_dir: Path = DEFAULT_MIRROR_DIR,
    target_peer: Optional[str] = None,
    timeout: float = 25.0,
    sync_db: bool = True,
) -> Dict[str, Any]:
    """Scan local brain + workspace artifacts, scan remote peer(s), and bidirectionally mirror .md files (<2.5 MiB cap)."""
    allowed, block_reason = _is_mirror_sync_allowed(cortex_dir)
    if not allowed:
        return {"ok": True, "skipped": True, "reason": block_reason}

    peers_file, token_file = _mesh_paths()
    env_token = os.environ.get("PEER_MESH_TOKEN", "").strip()
    if not peers_file.exists() or (not env_token and not token_file.exists()):
        return {"ok": False, "error": "Peer mesh config not found"}

    cfg, token = _load_mesh()
    self_name = (cfg.get("self") or detect_host()).strip()
    local_scan = scan_local_brain(cortex_dir=cortex_dir, mirror_dir=mirror_dir, host=self_name)
    local_manifest = {m["mirror_path"]: m for m in local_scan.get("manifest", [])}

    import cortex_sync
    ts_online_map = {} if target_peer else cortex_sync._tailscale_peer_online_map()
    results = []
    for pname, meta in (cfg.get("peers") or {}).items():
        if pname == self_name:
            continue
        if target_peer and pname.lower() != target_peer.lower():
            continue
        if not meta.get("cortex_dir") or not meta.get("plugins_dir"):
            continue
        if cortex_sync._is_peer_offline_in_tailscale(ts_online_map, meta):
            results.append({"ok": False, "peer": pname, "sleeping": True, "error": "tailscale_offline"})
            continue

        is_win = (meta.get("os") or "").lower() == "windows"
        sep = "\\" if is_win else "/"
        py_bin = _remote_python_bin(meta)
        remote_cortex = meta["cortex_dir"].rstrip("/\\")
        remote_plugins = meta["plugins_dir"].rstrip("/\\")
        remote_script = f"{remote_plugins}{sep}cortex{sep}scripts{sep}cortex_artifacts.py"
        legacy_script = f"{remote_plugins}{sep}cortex-memory{sep}scripts{sep}cortex_artifacts.py"
        remote_mirror = _remote_mirror_root(meta)

        try:
            # 1. Trigger remote local scan + mirror + ensure peer subdirs exist
            scan_args = [
                "--cortex-dir",
                remote_cortex,
                "--mirror-dir",
                remote_mirror,
                "--scan",
                "--mirror",
                "--ensure-peer-dir",
                self_name,
            ]
            cmd = _remote_py_cmd(is_win, py_bin, remote_script, scan_args)
            exec_res = _http_call(
                meta, token, "POST", "/v1/exec", {"command": cmd, "timeout": int(timeout)}, timeout=timeout + 10
            )
            if (not exec_res.get("ok") or exec_res.get("returncode", 1) != 0) and "No such file" in str(exec_res.get("stderr") or ""):
                cmd = _remote_py_cmd(is_win, py_bin, legacy_script, scan_args)
                exec_res = _http_call(
                    meta, token, "POST", "/v1/exec", {"command": cmd, "timeout": int(timeout)}, timeout=timeout + 10
                )
            if not exec_res.get("ok") or exec_res.get("returncode", 1) != 0:
                raise RuntimeError(f"Remote scan failed on {pname}: {exec_res.get('stderr') or exec_res.get('stdout')}")
            remote_scan = json.loads((exec_res.get("stdout") or "").strip())
            remote_manifest = {m["mirror_path"]: m for m in remote_scan.get("manifest", [])}

            pulled = 0
            pushed = 0
            skipped_oversize = 0

            # 2. Pull remote peer's mirrored .md files into local mirror_dir (normalized LF, redacted, containment-verified, <2.5 MiB)
            for mpath, rinfo in remote_manifest.items():
                if int(rinfo.get("size_bytes") or 0) > MAX_MIRROR_TRANSFER_BYTES:
                    skipped_oversize += 1
                    continue
                try:
                    local_dest = safe_mirror_target(mirror_dir, mpath)
                    if local_dest.suffix.lower() not in (".md", ".markdown"):
                        continue
                except ValueError:
                    continue
                local_dest.parent.mkdir(parents=True, exist_ok=True)
                if local_dest.exists():
                    if canonical_sha256_file(local_dest) == rinfo["sha256"]:
                        continue
                read_res = _http_call(
                    meta, token, "POST", "/v1/file/read", {"path": rinfo["full_mirror_path"]}, timeout=timeout
                )
                if read_res.get("ok") and isinstance(read_res.get("content"), str):
                    safe_txt = canonical_lf_text(redact_secrets(read_res["content"]))
                    if len(safe_txt.encode("utf-8")) > MAX_MIRROR_TRANSFER_BYTES:
                        skipped_oversize += 1
                        continue
                    write_utf8_lf(local_dest, safe_txt)
                    pulled += 1

            # 3. Check which of our local mirrored files exist on remote with matching canonical sha256
            remote_peer_check_cmd = _remote_py_cmd(
                is_win,
                py_bin,
                remote_script,
                ["--cortex-dir", remote_cortex, "--mirror-dir", remote_mirror, "--hash-subdir", self_name],
            )
            chk_res = _http_call(
                meta, token, "POST", "/v1/exec", {"command": remote_peer_check_cmd, "timeout": 15}, timeout=20
            )
            remote_existing_hashes: Dict[str, str] = {}
            if chk_res.get("ok") and chk_res.get("returncode", 1) == 0:
                try:
                    remote_existing_hashes = json.loads((chk_res.get("stdout") or "").strip())
                except Exception:
                    pass

            for mpath, linfo in local_manifest.items():
                if int(linfo.get("size_bytes") or 0) > MAX_MIRROR_TRANSFER_BYTES:
                    skipped_oversize += 1
                    continue
                if remote_existing_hashes.get(mpath) == linfo["sha256"]:
                    continue
                content = canonical_lf_text(redact_secrets(Path(linfo["full_mirror_path"]).read_text(encoding="utf-8", errors="replace")))
                if len(content.encode("utf-8")) > MAX_MIRROR_TRANSFER_BYTES:
                    skipped_oversize += 1
                    continue
                remote_dest = f"{remote_mirror}{sep}{mpath.replace('/', sep)}"
                w_res = _http_call(
                    meta, token, "POST", "/v1/file/write", {"path": remote_dest, "content": content}, timeout=timeout
                )
                if w_res.get("ok"):
                    pushed += 1

            # 4. Sync cortex.db (when requested) so both machines hold unified artifacts metadata, then refresh README.md on both
            db_sync: Dict[str, Any] = {}
            if sync_db:
                db_sync = cortex_sync.sync_with_peer(pname, meta, token, cortex_dir=cortex_dir, timeout=timeout)

            write_mirror_index(cortex_dir=cortex_dir, mirror_dir=mirror_dir)
            idx_cmd = _remote_py_cmd(
                is_win,
                py_bin,
                remote_script,
                ["--cortex-dir", remote_cortex, "--mirror-dir", remote_mirror, "--write-index"],
            )
            _http_call(meta, token, "POST", "/v1/exec", {"command": idx_cmd, "timeout": 15}, timeout=20)

            results.append(
                {
                    "ok": True,
                    "peer": pname,
                    "pulled_files": pulled,
                    "pushed_files": pushed,
                    "skipped_oversize": skipped_oversize,
                    "remote_scan_counts": {
                        "inserted": remote_scan.get("inserted", 0),
                        "updated": remote_scan.get("updated", 0),
                        "host_total": remote_scan.get("host_artifacts_total", 0),
                    },
                    "db_sync_totals": db_sync.get("local_merge", {}).get("totals"),
                }
            )
        except Exception as exc:
            results.append({"ok": False, "peer": pname, "error": redact_secrets(str(exc))})

    if not results:
        if target_peer:
            ok_flag = False
            note = f"No configured Cortex peer matched '{target_peer}'."
        else:
            ok_flag = True
            note = "No remote Cortex peers configured; local scan completed."
    else:
        ok_flag = all(r.get("ok") for r in results)
        note = None

    out: Dict[str, Any] = {
        "ok": ok_flag,
        "self": self_name,
        "local_scan_counts": {
            "inserted": local_scan.get("inserted", 0),
            "updated": local_scan.get("updated", 0),
            "host_total": local_scan.get("host_artifacts_total", 0),
        },
        "results": results,
    }
    if note:
        out["note"] = note
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Cortex Markdown Report & Artifact Indexer + Archive Mirror")
    parser.add_argument("--cortex-dir", default=str(CORTEX_DIR))
    parser.add_argument("--brain-dir", default=str(BRAIN_DIR))
    parser.add_argument("--mirror-dir", default=str(DEFAULT_MIRROR_DIR))
    parser.add_argument("--scan", action="store_true", help="Scan local brain top-level .md artifacts into cortex.db")
    parser.add_argument("--force", action="store_true", help="Re-extract metadata even when sha256 is unchanged")
    parser.add_argument("--mirror", action="store_true", help="Mirror local top-level .md artifacts into Antigravity-Reports/")
    parser.add_argument("--sync-mirrors", action="store_true", help="Full cross-peer scan, DB sync, and Antigravity-Reports mirror sync")
    parser.add_argument("--peer", help="Optional target peer for --sync-mirrors")
    parser.add_argument("--write-index", action="store_true", help="Regenerate Antigravity-Reports/README.md from cortex.db")
    parser.add_argument("--ensure-peer-dir", metavar="PEER_HOST", help="Ensure Antigravity-Reports/<PEER_HOST> subdir exists")
    parser.add_argument("--hash-subdir", metavar="SUBDIR", help="Output JSON map of mirror_path -> canonical LF sha256 under Antigravity-Reports/<SUBDIR>")
    args = parser.parse_args()

    cdir = Path(args.cortex_dir)
    bdir = Path(args.brain_dir)
    mdir = Path(args.mirror_dir)

    if args.ensure_peer_dir:
        safe_peer = sanitize_host_segment(args.ensure_peer_dir)
        safe_mirror_target(mdir, safe_peer).mkdir(parents=True, exist_ok=True)

    if args.hash_subdir:
        safe_sub = sanitize_host_segment(args.hash_subdir)
        sub = safe_mirror_target(mdir, safe_sub)
        out: Dict[str, str] = {}
        if sub.exists():
            for f in sub.glob("*.md"):
                if f.is_file() and not f.is_symlink():
                    out[f"{safe_sub}/{f.name}"] = canonical_sha256_file(f)
        print(json.dumps(out, ensure_ascii=False))
        return 0

    if args.sync_mirrors:
        res = sync_mirrors_with_peers(cortex_dir=cdir, mirror_dir=mdir, target_peer=args.peer)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.write_index and not args.scan:
        readme = write_mirror_index(cortex_dir=cdir, mirror_dir=mdir)
        print(json.dumps({"ok": True, "readme": str(readme)}))
        return 0

    # Default or --scan
    res = scan_local_brain(
        cortex_dir=cdir,
        brain_dir=bdir,
        mirror_dir=mdir if args.mirror else None,
        force=args.force,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
