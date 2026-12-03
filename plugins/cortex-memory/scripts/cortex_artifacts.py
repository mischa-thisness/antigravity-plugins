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
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from mesh_peer_policy import find_mesh_credential, mesh_credential_configured, require_mesh_peer_url  # noqa: E402
from private_files import connect_private, private_dir, write_private_bytes  # noqa: E402

CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))
BRAIN_DIR = Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR", os.path.expanduser("~/.gemini/antigravity/brain")))
DEFAULT_MIRROR_DIR = Path(os.environ.get("ANTIGRAVITY_REPORTS_DIR", os.path.expanduser("~/Documents/Antigravity-Reports")))
MESH_DIR = Path.home() / ".config" / "antigravity-mesh"
PEERS_FILE = MESH_DIR / "peers.json"
TOKEN_FILE = MESH_DIR / "token"

SECRET_RE = re.compile(
    r"(?:ops_[A-Za-z0-9_\-]{16,}|sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|"
    r"xox[baprs]-[A-Za-z0-9\-]{10,}|4/0[A-Za-z0-9_\-]{20,}|ya29\.[A-Za-z0-9._\-]{20,}|"
    r"Bearer\s+[A-Za-z0-9._\-]{16,}|fmu1-[A-Za-z0-9_\-]{12,})"
)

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
    "macos": ["macos", "macbook", "apple silicon", "darwin", "homebrew"],
    "windows": ["windows 11", "windows", "powershell", "winget", "wsl"],
    "linux": ["linux", "ubuntu", "debian", "arch", "systemd"],
    "android": ["android", "pixel", "adb", "scrcpy", "mobile"],
    "security": ["security", "malware", "telemetry", "firewall", "hardening", "yubikey", "1password", "passkey"],
    "privacy": ["privacy", "ccpa", "cpra", "data broker", "deletion", "debt", "fcra", "fdcpa", "spam"],
    "1password": ["1password", "passkey", "op-bot"],
    "yubikey": ["yubikey", "fido2", "webauthn"],
    "cloudflare": ["cloudflare", "dns", "workers", "pages", "r2"],
    "mesh": ["mesh", "tailscale", "remote desktop", "peer-mesh", "ssh"],
    "network": ["home network", "router", "unifi", "lan", "wifi", "wi-fi"],
    "fitness": ["garmin", "strava", "endurance", "athlete", "biometrics"],
    "messaging": ["beeper", "matrix", "rcs", "imessage", "slack", "email"],
    "media": ["media", "jellyfin", "sonarr", "radarr", "prowlarr", "plex"],
    "photos": ["google photos", "immich", "exif", "rclone"],
    "browser": ["chrome", "chromium", "cdp", "devtools", "playwright"],
    "display": ["oled", "monitor", "kvm", "240hz", "hdr", "display"],
    "gaming": ["gaming", "benchmark", "gpu", "gamedev", "unity", "unreal"],
    "audio": ["sonos", "spdif", "audio", "coreaudio", "bluetooth"],
    "geospatial": ["lidar", "ecology", "gis", "geospatial", "mapping"],
    "dictation": ["push-to-talk", "ptt", "dictation", "whisper", "voice"],
    "performance": ["debloat", "startup", "optimization", "boot", "latency"],
    "antigravity": ["antigravity", "cortex", "mcp", "plugin", "agent"],
    "governance": ["foia", "public records", "compliance", "regulatory", "legal"],
}


def redact_secrets(text: str) -> str:
    return SECRET_RE.sub("[REDACTED_SECRET]", text)


# Mirror paths are always "<host>/<file>.md". Peers supply them in scan manifests and in
# synced artifact rows, so they are checked before any local write or unlink.
HOST_SEGMENT_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
MIRROR_PATH_RE = re.compile(r"([A-Za-z0-9._-]{1,64})/([^/\\:\x00-\x1f]{1,200}\.md)")


def is_safe_host_segment(name: str) -> bool:
    """True for a single host directory name such as 'laptop' (no separators, no '.'/'..')."""
    return bool(name) and bool(HOST_SEGMENT_RE.fullmatch(name)) and name not in (".", "..")


def safe_mirror_dest(mirror_dir: Path, mpath: Any) -> Optional[Path]:
    """Return mirror_dir/mpath when mpath is a well-formed '<host>/<file>.md' inside mirror_dir, else None."""
    if not isinstance(mpath, str):
        return None
    m = MIRROR_PATH_RE.fullmatch(mpath)
    if not m:
        return None
    host_seg, fname = m.group(1), m.group(2)
    if not is_safe_host_segment(host_seg) or fname.startswith(".") or fname.strip() != fname:
        return None
    dest = mirror_dir / host_seg / fname
    try:
        root = mirror_dir.resolve()
        resolved = dest.resolve()
        resolved.relative_to(root)
    except (OSError, ValueError, RuntimeError):
        return None
    if resolved.parent != root / host_seg:
        return None
    return dest


# artifact_upsert copies a local file into the (possibly cloud-synced) mirror folder and syncs
# an excerpt to every peer, so it only reads Markdown reports under known report roots.
ARTIFACT_MAX_BYTES = 5 * 1024 * 1024
SECRETISH_NAME_RE = re.compile(r"(secret|credential|passw|private[-_.]?key|^id_(rsa|dsa|ecdsa|ed25519))", re.I)


def artifact_source_roots() -> List[Path]:
    """The Antigravity brain folder plus any CORTEX_ARTIFACT_ROOTS entries (os.pathsep-separated)."""
    roots = [BRAIN_DIR]
    for raw in os.environ.get("CORTEX_ARTIFACT_ROOTS", "").split(os.pathsep):
        raw = raw.strip()
        if raw:
            roots.append(_expand_path(raw))
    return roots


def check_artifact_source(path: Path) -> Optional[str]:
    """Return None when path may be read by artifact_upsert, else the reason it is refused."""
    if path.suffix.lower() != ".md":
        return "only Markdown (.md) reports can be registered from a file"
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return "file cannot be resolved"
    rel: Optional[Path] = None
    for root in artifact_source_roots():
        try:
            rel = resolved.relative_to(root.resolve())
            break
        except (OSError, ValueError, RuntimeError):
            continue
    if rel is None or not rel.parts:
        return (
            "file is outside the report roots (the Antigravity brain folder and CORTEX_ARTIFACT_ROOTS); "
            "add its folder to CORTEX_ARTIFACT_ROOTS or register it without a local file"
        )
    for part in rel.parts:
        if part.startswith("."):
            return "hidden files and folders cannot be registered"
        if SECRETISH_NAME_RE.search(part):
            return "paths that look like secrets or keys cannot be registered"
    try:
        if resolved.stat().st_size > ARTIFACT_MAX_BYTES:
            return f"file is larger than {ARTIFACT_MAX_BYTES} bytes"
    except OSError:
        return "file cannot be read"
    return None


def detect_host() -> str:
    try:
        if PEERS_FILE.exists():
            cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
            s = (cfg.get("self") or "").strip()
            if s:
                return s
    except Exception:
        pass
    hn = socket.gethostname().split(".")[0].strip()
    return hn or "local"


def canonical_lf_bytes(data: bytes) -> bytes:
    """Normalize CRLF/CR line endings to canonical LF bytes for cross-OS hash parity."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def canonical_lf_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def canonical_sha256_file(path: Path) -> str:
    return hashlib.sha256(canonical_lf_bytes(path.read_bytes())).hexdigest()


def write_utf8_lf(path: Path, text: str) -> None:
    # Mirrored reports land in ~/Documents: owner-only (0600) on POSIX like the rest of the personal data.
    write_private_bytes(path, canonical_lf_text(text).encode("utf-8"))


def ensure_artifacts_db(cortex_dir: Path = CORTEX_DIR) -> sqlite3.Connection:
    private_dir(cortex_dir)
    conn = connect_private(cortex_dir / "cortex.db", timeout=15.0)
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
    blob = f"{filename} {title}".lower()
    if any(k in blob for k in ("dossier", "forensic court", "debt forensics")):
        return "dossier"
    if any(k in blob for k in ("catalog", "inventory", "registry", "index")):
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
        # Skip short metadata key-value header lines like "Date: 2026-11-26 | Host: workstation" or "**Date:** 2026-11-26"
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
    mirror_path = f"{host}/{mirror_fname}"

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
                        status = upsert_artifact_row(conn, meta, force=force)
                        if status == "inserted":
                            inserted += 1
                            new_or_changed.append({"title": meta["title"], "doc_type": meta["doc_type"], "file_path": meta["file_path"], "status": status})
                        elif status == "updated":
                            updated += 1
                            new_or_changed.append({"title": meta["title"], "doc_type": meta["doc_type"], "file_path": meta["file_path"], "status": status})
                        else:
                            unchanged += 1

                        dest = safe_mirror_dest(mirror_dir, meta["mirror_path"]) if mirror_dir is not None else None
                        if dest is not None:
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            # Remove old date-prefixed copy if renamed
                            if prev and prev["mirror_path"] and prev["mirror_path"] != meta["mirror_path"]:
                                # The stored value can come from a synced row: only unlink inside our own host dir.
                                old_dest = safe_mirror_dest(mirror_dir, prev["mirror_path"])
                                if (
                                    old_dest is not None
                                    and prev["mirror_path"].split("/", 1)[0] == host_name
                                    and old_dest.exists()
                                ):
                                    try:
                                        old_dest.unlink()
                                    except Exception:
                                        pass
                            need_copy = True
                            if dest.exists():
                                cur_sha = canonical_sha256_file(dest)
                                if cur_sha == meta["sha256"]:
                                    need_copy = False
                            if need_copy:
                                st = md_file.stat()
                                write_private_bytes(dest, canonical_lf_bytes(md_file.read_bytes()))
                                try:
                                    os.utime(dest, (st.st_atime, st.st_mtime))
                                except Exception:
                                    pass
                                mirrored += 1
                            mirrored_manifest.append(
                                {
                                    "host": host_name,
                                    "mirror_path": meta["mirror_path"],
                                    "full_mirror_path": str(dest),
                                    "sha256": meta["sha256"],
                                    "size_bytes": meta["size_bytes"],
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
            link_dest = safe_mirror_dest(mirror_dir, mpath) if mpath else None
            link_target = mpath if link_dest is not None and link_dest.exists() else ""
            link = f"[{title_safe}]({link_target})" if link_target else title_safe
            lines.append(f"| `{date_s}` | `{dtype}` | {kb} KB | {link} | {summ_safe} |")
        lines.append("")

    readme = mirror_dir / "README.md"
    write_utf8_lf(readme, "\n".join(lines))
    return readme


def _load_mesh() -> Tuple[Dict[str, Any], str]:
    cfg = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
    # This machine's scoped client key (client_key / PEER_MESH_KEY) or the shared mesh token.
    token, _source = find_mesh_credential(TOKEN_FILE)
    return cfg, token


def _http_call(
    peer_meta: Dict[str, Any],
    token: str,
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    url = require_mesh_peer_url(str(peer_meta.get("url") or ""), peer_meta) + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    self_peer = ""
    try:
        if PEERS_FILE.exists():
            self_peer = (json.loads(PEERS_FILE.read_text(encoding="utf-8")).get("self") or "").strip()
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
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _remote_mirror_root(peer_meta: Dict[str, Any]) -> str:
    explicit = (peer_meta.get("mirror_dir") or "").strip()
    if explicit:
        return explicit.rstrip("/\\")
    os_name = (peer_meta.get("os") or "").lower()
    is_win = os_name == "windows"
    is_linux = os_name == "linux"
    user = peer_meta.get("user") or getpass.getuser()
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
    return "python3"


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
) -> Dict[str, Any]:
    """Scan local brain, scan remote peer brain(s), and bidirectionally mirror .md files."""
    if not PEERS_FILE.exists() or not mesh_credential_configured(TOKEN_FILE):
        return {"ok": False, "error": "Peer mesh config not found"}

    cfg, token = _load_mesh()
    self_name = (cfg.get("self") or detect_host()).strip()
    local_scan = scan_local_brain(cortex_dir=cortex_dir, mirror_dir=mirror_dir, host=self_name)
    local_manifest = {m["mirror_path"]: m for m in local_scan.get("manifest", [])}

    results = []
    for pname, meta in (cfg.get("peers") or {}).items():
        if pname == self_name:
            continue
        if target_peer and pname.lower() != target_peer.lower():
            continue
        if not meta.get("cortex_dir") or not meta.get("plugins_dir"):
            continue

        is_win = (meta.get("os") or "").lower() == "windows"
        sep = "\\" if is_win else "/"
        py_bin = _remote_python_bin(meta)
        remote_cortex = meta["cortex_dir"].rstrip("/\\")
        remote_plugins = meta["plugins_dir"].rstrip("/\\")
        remote_script = f"{remote_plugins}{sep}cortex-memory{sep}scripts{sep}cortex_artifacts.py"
        remote_mirror = _remote_mirror_root(meta)

        try:
            # 1. Trigger remote local scan + mirror + ensure peer subdirs exist
            cmd = _remote_py_cmd(
                is_win,
                py_bin,
                remote_script,
                [
                    "--cortex-dir",
                    remote_cortex,
                    "--mirror-dir",
                    remote_mirror,
                    "--scan",
                    "--mirror",
                    "--ensure-peer-dir",
                    self_name,
                ],
            )
            exec_res = _http_call(
                meta, token, "POST", "/v1/exec", {"command": cmd, "timeout": int(timeout)}, timeout=timeout + 10
            )
            if not exec_res.get("ok") or exec_res.get("returncode", 1) != 0:
                raise RuntimeError(f"Remote scan failed on {pname}: {exec_res.get('stderr') or exec_res.get('stdout')}")
            remote_scan = json.loads((exec_res.get("stdout") or "").strip())
            remote_manifest = {
                m.get("mirror_path"): m
                for m in (remote_scan.get("manifest") or [])
                if isinstance(m, dict)
            }

            pulled = 0
            pushed = 0
            rejected: List[str] = []

            # 2. Pull remote peer's mirrored .md files into local mirror_dir (normalized LF).
            # The manifest is peer-supplied: accept only '<host>/<file>.md' inside mirror_dir and
            # never let a peer overwrite this machine's own host folder.
            for mpath, rinfo in remote_manifest.items():
                local_dest = safe_mirror_dest(mirror_dir, mpath)
                if (
                    local_dest is None
                    or str(mpath).split("/", 1)[0].lower() == self_name.lower()
                    or not isinstance(rinfo.get("full_mirror_path"), str)
                ):
                    rejected.append(str(mpath)[:200])
                    continue
                local_dest.parent.mkdir(parents=True, exist_ok=True)
                if local_dest.exists():
                    if canonical_sha256_file(local_dest) == rinfo.get("sha256"):
                        continue
                read_res = _http_call(
                    meta, token, "POST", "/v1/file/read", {"path": rinfo["full_mirror_path"]}, timeout=timeout
                )
                if read_res.get("ok") and isinstance(read_res.get("content"), str):
                    write_utf8_lf(local_dest, read_res["content"])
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
                if remote_existing_hashes.get(mpath) == linfo["sha256"]:
                    continue
                if safe_mirror_dest(mirror_dir, mpath) is None:
                    continue
                content = canonical_lf_text(Path(linfo["full_mirror_path"]).read_text(encoding="utf-8", errors="replace"))
                remote_dest = f"{remote_mirror}{sep}{mpath.replace('/', sep)}"
                w_res = _http_call(
                    meta, token, "POST", "/v1/file/write", {"path": remote_dest, "content": content}, timeout=timeout
                )
                if w_res.get("ok"):
                    pushed += 1

            # 4. Sync cortex.db so both machines hold unified artifacts metadata, then refresh README.md on both
            import cortex_sync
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
                    "rejected_paths": rejected,
                    "remote_scan_counts": {
                        "inserted": remote_scan.get("inserted", 0),
                        "updated": remote_scan.get("updated", 0),
                        "host_total": remote_scan.get("host_artifacts_total", 0),
                    },
                    "db_sync_totals": db_sync.get("local_merge", {}).get("totals"),
                }
            )
        except Exception as exc:
            results.append({"ok": False, "peer": pname, "error": str(exc)})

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


def _expand_path(raw: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw))
    if "${HOME}" in expanded or "$HOME" in expanded:
        home = os.path.expanduser("~")
        expanded = expanded.replace("${HOME}", home).replace("$HOME", home)
    return Path(os.path.expanduser(expanded))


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

    cdir = _expand_path(args.cortex_dir)
    bdir = _expand_path(args.brain_dir)
    mdir = _expand_path(args.mirror_dir)

    for flag, value in (("--ensure-peer-dir", args.ensure_peer_dir), ("--hash-subdir", args.hash_subdir)):
        if value is not None and not is_safe_host_segment(value):
            print(json.dumps({"ok": False, "error": f"{flag} must be a single host name ([A-Za-z0-9._-])"}))
            return 2

    if args.ensure_peer_dir:
        (mdir / args.ensure_peer_dir).mkdir(parents=True, exist_ok=True)

    if args.hash_subdir:
        sub = mdir / args.hash_subdir
        out: Dict[str, str] = {}
        if sub.exists():
            for f in sub.glob("*.md"):
                if f.is_file():
                    out[f"{args.hash_subdir}/{f.name}"] = canonical_sha256_file(f)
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
