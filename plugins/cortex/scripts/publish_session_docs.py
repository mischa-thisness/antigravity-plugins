#!/usr/bin/env python3
"""
Reusable session-documentation publisher and zero-PII / link-hygiene verifier for /wrap.

Pure Python 3.9+ stdlib, cross-platform (Windows / macOS / Linux).
Designed for public-repository hygiene: zero personal hostnames, emails, or IPs are
hardcoded here; optional per-machine redaction overlays load from
`~/.config/cortex/public_doc_redact.json` (or `--redact-config`).

Subcommands:
  discover [--conversation-id <id>] [--brain-dir <dir>]
  scrub    --src <md> --repo <repo_dir> --dest <docs/...> [--banner <text>]
           [--github-owner <owner>] [--redact-config <json>] [--write]
  audit    --repo <repo_dir> [--paths <p1> <p2> ...] [--redact-config <json>]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from posixpath import dirname, join as posix_join, normpath, relpath
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

DEFAULT_REDACT_CONFIG = Path.home() / ".config" / "cortex" / "public_doc_redact.json"
SKIP_ARTIFACT_NAMES = {"task.md", "implementation_plan.md", "walkthrough.md", "handoff.md"}
SKIP_ARTIFACT_PREFIXES = ("handoff-", "triage-")

# Universal zero-PII / zero-leak audit patterns (always enforced)
UNIVERSAL_AUDIT_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("file_or_conv_uri", re.compile(r"(?:file:///|conversation://)", re.IGNORECASE)),
    (
        "local_home_path",
        re.compile(
            r"(?:[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9._-]+/|/home/(?!runner/)[A-Za-z0-9._-]+/|"
            r"~/\.(?:gemini|antigravity)/|~/\.config/(?:op|colab-cli|antigravity|cortex|homelab|life-os|physproof-live|sonos-beam)/|~/Projects/)",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_token",
        re.compile(
            r"\b(?:gh[opusr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|ops_eyJ[A-Za-z0-9_-]{20,}|"
            r"cfut_[A-Za-z0-9_-]{12,}|crsr_[0-9a-fA-F]{24,}|whsec_[A-Za-z0-9+/=_-]{16,}|"
            r"sk-(?:proj-|ant-[A-Za-z0-9_-]+-)?[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35})\b"
        ),
    ),
    ("private_key", re.compile(r"-----BEGIN (?:OPENSSH |RSA |EC |DSA |PGP )?PRIVATE KEY-----")),
    ("cortex_memory_id", re.compile(r"\b(?:M#\d+|Memory\s*#\d+)\b")),
    # Flag raw UUIDs except published DOI UUIDs (e.g. `10.4121/uuid:<uuid>`) and well-known systemd/EFI GUIDs
    (
        "raw_uuid",
        re.compile(
            r"(?<!uuid:)\b(?!4a67b082-0a4c-41cf-b6c7-440b29bb8c4f\b)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
            re.IGNORECASE,
        ),
    ),
]

CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
IPV4_RE = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

DEFAULT_ALLOWED_EMAIL_DOMAINS = (
    "users.noreply.github.com",
    "example.com",
    "example.org",
    "openssh.com",
    "aurorasilicon.org",
)
SYSTEMD_UNIT_SUFFIXES = (
    ".service",
    ".timer",
    ".socket",
    ".path",
    ".target",
    ".mount",
    ".scope",
    ".slice",
)


def is_private_ipv4(match: re.Match[str]) -> bool:
    a, b, c, d = (int(match.group(i)) for i in range(1, 5))
    if any(x > 255 for x in (a, b, c, d)):
        return False
    if (a, b, c, d) in {(0, 0, 0, 0), (127, 0, 0, 1)}:
        return False
    if (a, b, c) in {(192, 0, 2), (198, 51, 100), (203, 0, 113)}:
        return False
    if a == 10:
        return True
    if a == 192 and b == 168:
        return True
    if a == 172 and 16 <= b <= 31:
        return True
    if a == 100 and 64 <= b <= 127:
        return True
    return False


def load_redact_config(path: Optional[Path]) -> Dict[str, Any]:
    cfg_path = path if path is not None else DEFAULT_REDACT_CONFIG
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def infer_github_owner_and_repo(repo_dir: Path) -> Tuple[Optional[str], str]:
    repo_name = repo_dir.resolve().name
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_dir), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        url = (res.stdout or "").strip()
        m = re.search(r"github\.com[:/]([^/]+)/([^/\s]+?)(?:\.git)?$", url, re.IGNORECASE)
        if m:
            return m.group(1), m.group(2)
    except OSError:
        pass
    return None, repo_name


def classify_artifact(filename: str, head_text: str) -> Tuple[str, Optional[str], str]:
    """Return (docs_subdir, ledger_id_or_None, suggested_filename)."""
    low_fn = filename.lower()
    low_head = head_text[:3000].lower()

    cnl_m = re.search(r"\b(CNL-\d{8}-[A-Z0-9]{4})\b", head_text[:4000])
    dr_m = re.search(r"\b(DR-\d{8}-[A-Z0-9]{4})\b", head_text[:4000])

    if "council" in low_fn or cnl_m or "executive council" in low_head or "executive decision record" in low_head:
        subdir = "council"
        lid = cnl_m.group(1) if cnl_m else None
    elif "research" in low_fn or dr_m or "dossier" in low_fn or "deep research" in low_head:
        subdir = "research"
        lid = dr_m.group(1) if dr_m else None
    elif "audit" in low_fn or "re_audit" in low_fn or "performance_audit" in low_fn:
        subdir = "audits"
        lid = None
    else:
        subdir = "blueprints"
        lid = None

    date_m = re.search(r"(?<![0-9])(20\d{2}-\d{2}-\d{2})(?![0-9])", filename)
    stamp = date_m.group(1) if date_m else datetime.now(timezone.utc).strftime("%Y-%m-%d")

    stem = Path(filename).stem
    stem = re.sub(r"^(?:council|deep_research)_", "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"_?20\d{2}-\d{2}-\d{2}$", "", stem)
    stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", stem).strip("_").lower()
    if lid:
        suggested = f"{lid}_{stem}.md"
    else:
        suggested = f"{stamp}_{stem}.md"
    return subdir, lid, suggested


def discover_session_docs(brain_dir: Path, conversation_id: Optional[str]) -> List[Dict[str, Any]]:
    cid = conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if not cid:
        return []
    conv_dir = brain_dir / cid
    if not conv_dir.is_dir():
        return []

    found: List[Dict[str, Any]] = []
    for p in sorted(conv_dir.iterdir()):
        if not p.is_file() or p.suffix.lower() != ".md":
            continue
        lname = p.name.lower()
        if lname in SKIP_ARTIFACT_NAMES or any(lname.startswith(pfx) for pfx in SKIP_ARTIFACT_PREFIXES):
            continue
        head = p.read_text(encoding="utf-8", errors="replace")[:5000]
        title_m = re.search(r"^#\s+(.+)$", head, re.MULTILINE)
        title = title_m.group(1).strip() if title_m else p.stem
        subdir, lid, suggested = classify_artifact(p.name, head)
        found.append(
            {
                "source_path": str(p),
                "filename": p.name,
                "size_bytes": p.stat().st_size,
                "title": title,
                "category": subdir,
                "ledger_id": lid,
                "suggested_dest": f"docs/{subdir}/{suggested}",
            }
        )
    return found


def _resolve_local_file_uri(
    uri: str,
    repo_dir: Path,
    repo_slug: str,
    dest_rel: str,
    github_owner: Optional[str],
    sibling_repos: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    u = unquote(uri)
    anchor = ""
    if "#" in u:
        u, anchor = u.split("#", 1)
        anchor = "#" + anchor
    m = re.match(r"^file:///(?:[A-Za-z]:)?/(?:Users|home)/[^/]+/(.+)$", u, re.IGNORECASE)
    if not m:
        return None
    rest = m.group(1)

    slug_map = {k.lower(): v for k, v in (sibling_repos or {}).items()}
    slug_map[repo_slug.lower()] = repo_slug
    slug_map[repo_dir.resolve().name.lower()] = repo_slug

    # 1. Worktree path: .gemini/antigravity/worktrees/<Repo>/<wt>/<subpath>
    mw = re.match(r"^\.gemini/antigravity/worktrees/([^/]+)/[^/]+(?:/(.*))?$", rest, re.IGNORECASE)
    if mw:
        r_raw = mw.group(1)
        r_canon = slug_map.get(r_raw.lower(), r_raw)
        sub = (mw.group(2) or "").strip("/")
        if r_canon.lower() == repo_slug.lower():
            return (relpath(sub or "README.md", dirname(dest_rel))) + anchor
        if github_owner:
            if not sub:
                return f"https://github.com/{github_owner}/{r_canon}"
            return f"https://github.com/{github_owner}/{r_canon}/blob/main/{sub}{anchor}"
        return None

    # 2. Projects/<Repo>/<subpath>
    mp = re.match(r"^Projects/([^/]+)(?:/(.*))?$", rest, re.IGNORECASE)
    if mp:
        r_raw = mp.group(1)
        r_canon = slug_map.get(r_raw.lower(), r_raw)
        sub = (mp.group(2) or "").strip("/")
        if r_canon.lower() == repo_slug.lower():
            return (relpath(sub or "README.md", dirname(dest_rel))) + anchor
        if github_owner:
            if not sub:
                return f"https://github.com/{github_owner}/{r_canon}"
            return f"https://github.com/{github_owner}/{r_canon}/blob/main/{sub}{anchor}"
        return None

    return None


def scrub_markdown(
    text: str,
    repo_dir: Path,
    dest_rel: str,
    github_owner: Optional[str] = None,
    redact_cfg: Optional[Dict[str, Any]] = None,
    banner: Optional[str] = None,
) -> str:
    cfg = redact_cfg or {}
    inferred_owner, repo_slug = infer_github_owner_and_repo(repo_dir)
    owner = github_owner or inferred_owner or cfg.get("github_owner")
    sibling_repos = cfg.get("known_repos") if isinstance(cfg.get("known_repos"), dict) else {}

    # 1. Rewrite markdown links pointing to file:/// or conversation://
    def _repl_md(m: re.Match[str]) -> str:
        label, uri = m.group(1), m.group(2)
        if uri.lower().startswith("conversation://"):
            return label
        if uri.lower().startswith("file:///"):
            resolved = _resolve_local_file_uri(uri, repo_dir, repo_slug, dest_rel, owner, sibling_repos)
            if resolved:
                return f"[{label}]({resolved})"
            return label if (label.startswith("`") and label.endswith("`")) else f"`{label}`"
        return m.group(0)

    text = re.sub(r"\[([^\]]+)\]\(((?:file:///|conversation://)[^)]+)\)", _repl_md, text, flags=re.IGNORECASE)

    # 2. Rewrite any bare file:/// or conversation:// references
    def _repl_bare(m: re.Match[str]) -> str:
        uri = m.group(0)
        if uri.lower().startswith("conversation://"):
            return "[archived session record]"
        resolved = _resolve_local_file_uri(uri, repo_dir, repo_slug, dest_rel, owner, sibling_repos)
        return resolved if resolved else "[local artifact]"

    text = re.sub(r"(?:file:///|conversation://)[^\s)\]`\"'<>]+", _repl_bare, text, flags=re.IGNORECASE)

    # 3. Strip local home paths in prose/code spans
    text = re.sub(r"[A-Za-z]:\\Users\\[^\\\s\"'`]+\\Projects\\([A-Za-z0-9._-]+)", r"\1", text)
    text = re.sub(r"[A-Za-z]:\\Users\\[^\\\s\"'`]+\\", "<local-home>/", text)
    text = re.sub(r"(?:/Users/|/home/(?!runner/))[A-Za-z0-9._-]+/Projects/([A-Za-z0-9._-]+)", r"\1", text)
    text = re.sub(r"(?:/Users/|/home/(?!runner/))[A-Za-z0-9._-]+/", "<local-home>/", text)
    text = re.sub(r"~/Projects/([A-Za-z0-9._-]+)", r"\1", text)
    text = re.sub(r"~/\.(?:gemini|config|local|ssh|antigravity)/[^\s\"'`)`]+", "<local-config>", text)

    # 4. Strip Cortex memory IDs (M#1234 / Memory #1234)
    text = re.sub(r"\s*\((?:Cortex\s+)?(?:Memory\s*)?`?M#\d+`?\)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:Cortex\s+)?(?:Memory\s*)?`?M#\d+`?", "prior project record", text, flags=re.IGNORECASE)

    # 5. Apply optional user-configured local redaction overlay (~/.config/cortex/public_doc_redact.json)
    for item in cfg.get("literal_replacements", []):
        if isinstance(item, dict) and "find" in item and "replace" in item:
            text = text.replace(str(item["find"]), str(item["replace"]))
    for item in cfg.get("regex_replacements", []):
        if isinstance(item, dict) and "pattern" in item and "replace" in item:
            flags = re.IGNORECASE if item.get("ignore_case", False) else 0
            text = re.sub(str(item["pattern"]), str(item["replace"]), text, flags=flags)

    # Per-repo replacement overrides (e.g. repo-specific banned buzzwords)
    repo_rules = cfg.get("repo_overrides", {}).get(repo_slug.lower(), {})
    for item in repo_rules.get("regex_replacements", []):
        if isinstance(item, dict) and "pattern" in item and "replace" in item:
            flags = re.IGNORECASE if item.get("ignore_case", False) else 0
            text = re.sub(str(item["pattern"]), str(item["replace"]), text, flags=flags)

    # 6. Fix literal `\$` strictly inside genuine inline code spans
    text = CODE_SPAN_RE.sub(lambda m: "`" + m.group(1).replace(r"\$", "$") + "`", text)

    # 7. Normalize line endings & optional archival banner
    text = text.replace("\r\n", "\n")
    if banner:
        lines = text.splitlines(keepends=True)
        b = banner.rstrip("\n") + "\n"
        if lines and lines[0].startswith("# "):
            text = lines[0] + "\n" + b + "".join(lines[1:])
        else:
            text = b + "\n" + text
    if not text.endswith("\n"):
        text += "\n"
    return text


def audit_markdown_files(
    repo_dir: Path,
    rel_paths: List[str],
    redact_cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], List[str]]:
    """Return (privacy_findings, broken_link_findings)."""
    cfg = redact_cfg or {}
    _, repo_slug = infer_github_owner_and_repo(repo_dir)
    allowed_domains = tuple(cfg.get("allowed_email_domains", DEFAULT_ALLOWED_EMAIL_DOMAINS))

    extra_patterns: List[Tuple[str, re.Pattern[str]]] = []
    for item in cfg.get("forbidden_patterns", []):
        if isinstance(item, dict) and "label" in item and "pattern" in item:
            flags = re.IGNORECASE if item.get("ignore_case", True) else 0
            extra_patterns.append((str(item["label"]), re.compile(str(item["pattern"]), flags)))
    repo_rules = cfg.get("repo_overrides", {}).get(repo_slug.lower(), {})
    for item in repo_rules.get("forbidden_patterns", []):
        if isinstance(item, dict) and "label" in item and "pattern" in item:
            flags = re.IGNORECASE if item.get("ignore_case", True) else 0
            extra_patterns.append((str(item["label"]), re.compile(str(item["pattern"]), flags)))

    all_patterns = UNIVERSAL_AUDIT_PATTERNS + extra_patterns
    privacy_findings: List[str] = []
    broken_links: List[str] = []

    for rel in rel_paths:
        rel_posix = rel.replace("\\", "/")
        p = repo_dir / rel_posix
        if not p.is_file():
            privacy_findings.append(f"{rel_posix}:0: [missing_file] target file not found")
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(txt.splitlines(), start=1):
            for label, rx in all_patterns:
                for m in rx.finditer(line):
                    privacy_findings.append(
                        f"{rel_posix}:{lineno}: [{label}] `{m.group(0)[:60]}`"
                    )
            for cm in CODE_SPAN_RE.finditer(line):
                if r"\$" in cm.group(1):
                    privacy_findings.append(
                        f"{rel_posix}:{lineno}: [escaped_dollar_in_code] `{cm.group(0)[:60]}`"
                    )
            for m in EMAIL_RE.finditer(line):
                email = m.group(0)
                dom = email.split("@", 1)[1].lower()
                if dom.endswith(SYSTEMD_UNIT_SUFFIXES):
                    continue
                if not any(dom == a or dom.endswith("." + a) for a in allowed_domains):
                    privacy_findings.append(f"{rel_posix}:{lineno}: [email] `{email}`")
            for m in IPV4_RE.finditer(line):
                if is_private_ipv4(m):
                    privacy_findings.append(f"{rel_posix}:{lineno}: [private_ip] `{m.group(0)}`")
            for lm in MD_LINK_RE.finditer(line):
                target = lm.group(2).strip()
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                path_part = target.split("#", 1)[0]
                if not path_part:
                    continue
                resolved_rel = normpath(posix_join(dirname(rel_posix), path_part))
                if not (repo_dir / resolved_rel).exists():
                    broken_links.append(
                        f"{rel_posix}:{lineno}: [broken_rel_link] `{target}` -> `{resolved_rel}`"
                    )

    return privacy_findings, broken_links


def _sync_research_ledger_repo_doc(session_id: str, dest_path: Path) -> None:
    """Non-destructively update repo_doc_path in Deep Research ledger.db when /wrap publishes a DR-* dossier."""
    if os.environ.get("CORTEX_NO_SYNC") == "1" or os.environ.get("DEEP_RESEARCH_NO_WRITEBACK") == "1":
        return
    db_override = os.environ.get("DEEP_RESEARCH_DB_PATH", "").strip()
    dr_dir = os.environ.get("DEEP_RESEARCH_DIR", "").strip()
    db_p = Path(db_override).expanduser() if db_override else (Path(dr_dir).expanduser() / "ledger.db" if dr_dir else Path.home() / ".config" / "deep-research" / "ledger.db")
    if not db_p.is_file():
        return
    try:
        import sqlite3
        conn = sqlite3.connect(str(db_p), timeout=3.0)
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
            if "repo_doc_path" in cols:
                conn.execute(
                    "UPDATE sessions SET repo_doc_path = ? WHERE id = ?",
                    (str(dest_path.resolve()), session_id),
                )
            else:
                conn.execute(
                    "UPDATE sessions SET artifact_path = ? WHERE id = ? AND (artifact_path = '' OR artifact_path LIKE '%\\\\%')",
                    (str(dest_path.resolve()), session_id),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sanitize, cross-link, and zero-PII audit session docs for /wrap repo publishing."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_disc = sub.add_parser("discover", help="Discover publishable session markdown artifacts")
    p_disc.add_argument("--conversation-id", default=None)
    p_disc.add_argument(
        "--brain-dir",
        type=Path,
        default=Path.home() / ".gemini" / "antigravity" / "brain",
    )

    p_scrub = sub.add_parser("scrub", help="Sanitize one markdown artifact and optionally write + audit it")
    p_scrub.add_argument("--src", type=Path, required=True)
    p_scrub.add_argument("--repo", type=Path, required=True)
    p_scrub.add_argument("--dest", required=True, help="Repo-relative POSIX path, e.g. docs/research/DR-....md")
    p_scrub.add_argument("--github-owner", default=None)
    p_scrub.add_argument("--redact-config", type=Path, default=None)
    p_scrub.add_argument("--banner", default=None)
    p_scrub.add_argument("--write", action="store_true", help="Write sanitized file to repo and run audit gate")

    p_audit = sub.add_parser("audit", help="Run zero-PII & relative-link hygiene audit on repo docs")
    p_audit.add_argument("--repo", type=Path, required=True)
    p_audit.add_argument("--paths", nargs="*", default=None, help="Repo-relative paths (default: all docs/**/*.md)")
    p_audit.add_argument("--redact-config", type=Path, default=None)

    args = parser.parse_args(argv)

    if args.cmd == "discover":
        items = discover_session_docs(args.brain_dir, args.conversation_id)
        print(json.dumps({"count": len(items), "artifacts": items}, indent=2, ensure_ascii=False))
        return 0

    cfg = load_redact_config(args.redact_config)

    if args.cmd == "scrub":
        raw = args.src.read_text(encoding="utf-8", errors="replace")
        dest_posix = args.dest.replace("\\", "/")
        cleaned = scrub_markdown(
            raw,
            repo_dir=args.repo,
            dest_rel=dest_posix,
            github_owner=args.github_owner,
            redact_cfg=cfg,
            banner=args.banner,
        )
        if not args.write:
            sys.stdout.write(cleaned)
            return 0
        out_p = args.repo / dest_posix
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(cleaned, encoding="utf-8", newline="\n")
        findings, broken = audit_markdown_files(args.repo, [dest_posix], cfg)
        if findings or broken:
            print(f"AUDIT FAILED for {dest_posix}: {len(findings)} privacy, {len(broken)} broken link(s)", file=sys.stderr)
            for item in findings + broken:
                print(f"  - {item}", file=sys.stderr)
            return 1
        # Optional writeback into Deep Research SQLite ledger when publishing DR-* docs
        dr_m = re.search(r"(?<![A-Z0-9])(DR-\d{8}-[A-Z0-9]{4})(?![A-Z0-9])", dest_posix) or re.search(
            r"(?<![A-Z0-9])(DR-\d{8}-[A-Z0-9]{4})(?![A-Z0-9])", cleaned[:4000]
        )
        if dr_m:
            _sync_research_ledger_repo_doc(dr_m.group(1), out_p)
        print(f"PUBLISHED & VERIFIED: {out_p} (0 privacy findings, 0 broken links)")
        return 0

    if args.cmd == "audit":
        if args.paths:
            rel_paths = [p.replace("\\", "/") for p in args.paths]
        else:
            docs_dir = args.repo / "docs"
            rel_paths = (
                sorted(p.relative_to(args.repo).as_posix() for p in docs_dir.rglob("*.md"))
                if docs_dir.is_dir()
                else []
            )
        findings, broken = audit_markdown_files(args.repo, rel_paths, cfg)
        if findings or broken:
            print(
                f"AUDIT FAILED ({len(rel_paths)} files): {len(findings)} privacy finding(s), {len(broken)} broken link(s):",
                file=sys.stderr,
            )
            for item in findings + broken:
                print(f"  - {item}", file=sys.stderr)
            return 1
        print(f"AUDIT PASSED ({len(rel_paths)} files checked, 0 privacy findings, 0 broken links).")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
