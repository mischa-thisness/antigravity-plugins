#!/usr/bin/env python3
"""
Cortex 2.0 Dreaming Consolidation Engine + Obsidian-Compatible Git-Tracked Markdown Vault Exporter.

Inspired by OpenAI Dreaming V3, Claude Auto-Dream, Instinct (Git-tracked Markdown), and Obsidian Graph View:
1. Incrementally indexes all local brain transcripts into SQLite transcripts_fts.
2. Scans & mirrors local Markdown reports into artifacts_fts.
3. Refreshes local semantic sketches (memory_vectors) for hybrid RRF recall.
4. Canonicalizes Knowledge Graph entity types & merges unambiguous split principal aliases (propagated via CRDT).
5. Audits memory tiers, stale pins, and high-similarity duplicate candidates.
6. Ingests any user-authored Obsidian notes marked `cortex_ingest: true` (or placed in `Inbox/`).
7. Exports a deterministic, Obsidian-ready Markdown network (`~/Documents/Cortex-Vault/`) with YAML frontmatter,
   Dataview inline fields, bidirectional `[[Wikilinks]]`, `.obsidian/graph.json` color groups, and local Git auto-commits.
8. Logs every consolidation run to `dream_runs` and `Dream-Log/YYYY-MM-DD.md`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cortex_artifacts
import cortex_engine

CORTEX_DIR = Path(os.environ.get("CORTEX_DIR", os.path.expanduser("~/.gemini/cortex")))
DEFAULT_VAULT_DIR = cortex_engine.DEFAULT_VAULT_DIR

# The vault owner's first name: "<name> <surname>" person entities merge into "<name>". Empty skips it.
OWNER_NAME = os.environ.get("CORTEX_OWNER_NAME", "").strip()
GIT_AUTHOR_NAME = "Cortex"
GIT_AUTHOR_EMAIL = "cortex@localhost"

_UNSAFE_FS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WIN_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
    "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
}


def safe_filename(name: str, max_len: int = 84) -> str:
    raw = (name or "").strip()
    if raw.lower().endswith(".md"):
        raw = raw[:-3].strip()
    s = _UNSAFE_FS_RE.sub("-", raw)
    s = re.sub(r"\s+", " ", s).strip(" .-_")
    if not s:
        s = "untitled"
    if s.lower() in _WIN_RESERVED_NAMES or s.split(".")[0].lower() in _WIN_RESERVED_NAMES:
        s = f"_{s}"
    if len(s) > max_len:
        h = hashlib.sha256(name.encode("utf-8", errors="ignore")).hexdigest()[:6]
        s = s[: max_len - 7].rstrip(" .-_") + "-" + h
    return s


def slugify(name: str, max_len: int = 68) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (name or "").strip().lower()).strip("-")
    if not s:
        s = "note"
    if len(s) > max_len:
        s = s[:max_len].rstrip("-")
    return s


def yaml_quote(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    s = str(val).replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")
    return f'"{s}"'


def write_if_changed(path: Path, text: str) -> bool:
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    if not norm.endswith("\n"):
        norm += "\n"
    if path.exists():
        try:
            cur = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            if cur == norm:
                return False
        except Exception:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(norm, encoding="utf-8", newline="\n")
    return True


def _run_git(vault_dir: Path, args: List[str]) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(vault_dir)] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        return proc.returncode, (proc.stdout + proc.stderr).strip()
    except Exception as exc:
        return 1, str(exc)


def ensure_obsidian_git_scaffold(vault_dir: Path) -> None:
    vault_dir.mkdir(parents=True, exist_ok=True)
    obs_dir = vault_dir / ".obsidian"
    obs_dir.mkdir(parents=True, exist_ok=True)

    gitignore = (
        ".obsidian/workspace.json\n"
        ".obsidian/workspace-mobile.json\n"
        ".obsidian/cache\n"
        ".DS_Store\n"
        "Thumbs.db\n"
        "*.tmp\n"
    )
    write_if_changed(vault_dir / ".gitignore", gitignore)

    # Only seed Obsidian config files if missing so user customizations in Obsidian are preserved
    app_json = obs_dir / "app.json"
    if not app_json.exists():
        app_json.write_text(
            json.dumps(
                {
                    "useMarkdownLinks": False,
                    "newLinkFormat": "shortest",
                    "showFrontmatter": True,
                    "readableLineLength": True,
                    "strictLineBreaks": False,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )

    graph_json = obs_dir / "graph.json"
    if not graph_json.exists():
        graph_json.write_text(
            json.dumps(
                {
                    "collapse-filter": False,
                    "search": "",
                    "showTags": True,
                    "showAttachments": False,
                    "hideUnresolved": False,
                    "showOrphans": False,
                    "collapse-color-groups": False,
                    "colorGroups": [
                        {"query": "path:Entities", "color": {"a": 1, "rgb": 6514417}},
                        {"query": "path:Memories/core", "color": {"a": 1, "rgb": 16096779}},
                        {"query": "path:Memories/decision", "color": {"a": 1, "rgb": 1096065}},
                        {"query": "path:Memories/preference", "color": {"a": 1, "rgb": 15943008}},
                        {"query": "path:Reports", "color": {"a": 1, "rgb": 440020}},
                        {"query": "path:Dots", "color": {"a": 1, "rgb": 11032311}},
                        {"query": "path:Routines", "color": {"a": 1, "rgb": 1357734}},
                    ],
                    "collapse-display": False,
                    "showArrow": True,
                    "textFadeMultiplier": 0,
                    "nodeSizeMultiplier": 1.15,
                    "lineSizeMultiplier": 0.9,
                    "collapse-forces": False,
                    "centerStrength": 0.48,
                    "repelStrength": 10.5,
                    "linkStrength": 0.95,
                    "linkDistance": 220,
                    "scale": 0.9,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )

    if not (vault_dir / ".git").exists():
        rc, _ = _run_git(vault_dir, ["init", "-b", "main"])
        if rc != 0:
            _run_git(vault_dir, ["init"])
    _run_git(vault_dir, ["config", "user.name", GIT_AUTHOR_NAME])
    _run_git(vault_dir, ["config", "user.email", GIT_AUTHOR_EMAIL])


# ---------------------------------------------------------------------------
# Bidirectional Obsidian Inbox Import (User -> Cortex DB)
# ---------------------------------------------------------------------------

def _parse_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    lines = text.replace("\r\n", "\n").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta: Dict[str, str] = {}
    end_idx = -1
    for i in range(1, min(len(lines), 50)):
        if lines[i].strip() == "---":
            end_idx = i
            break
        if ":" in lines[i]:
            k, v = lines[i].split(":", 1)
            meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    if end_idx == -1:
        return {}, text
    body = "\n".join(lines[end_idx + 1 :]).strip()
    return meta, body


def _patch_frontmatter_in_place(raw_text: str, updates: Dict[str, str]) -> str:
    """Safely patch/insert specific YAML keys without destroying multi-line lists, nested blocks, or comments."""
    norm = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = norm.split("\n")
    if lines and lines[0].strip() == "---":
        end_idx = -1
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end_idx = i
                break
        if end_idx > 0:
            fm = lines[1:end_idx]
            remaining = dict(updates)
            new_fm: List[str] = []
            for ln in fm:
                if not ln.startswith((" ", "\t")) and ":" in ln:
                    key = ln.split(":", 1)[0].strip().lower()
                    if key in remaining:
                        new_fm.append(f"{key}: {yaml_quote(remaining.pop(key))}")
                        continue
                new_fm.append(ln)
            for k, v in remaining.items():
                new_fm.append(f"{k}: {yaml_quote(v)}")
            return "\n".join(["---"] + new_fm + ["---"] + lines[end_idx + 1 :])
    fm_lines = ["---"] + [f"{k}: {yaml_quote(v)}" for k, v in updates.items()] + ["---", ""]
    return "\n".join(fm_lines) + norm


def import_obsidian_inbox(conn: sqlite3.Connection, vault_dir: Path) -> List[Dict[str, Any]]:
    """
    Ingest user-authored Obsidian notes placed in `Inbox/*.md` (or any non-generated note with `cortex_ingest: true`)
    into Cortex `memories`. Preserves original user YAML frontmatter verbatim, skips symlinks/escapes,
    and marks imported files `cortex_ingest: synced` so they are never double-imported.
    """
    imported: List[Dict[str, Any]] = []
    if not vault_dir.exists():
        return imported

    vault_res = vault_dir.resolve()
    candidates: List[Path] = []
    inbox = vault_dir / "Inbox"
    if inbox.is_dir() and not inbox.is_symlink():
        candidates.extend(sorted(inbox.glob("*.md")))
    for sub in ("Memories", "Notes"):
        sp = vault_dir / sub
        if sp.is_dir() and not sp.is_symlink():
            for md in sp.rglob("*.md"):
                candidates.append(md)

    seen_paths: Set[Path] = set()
    for p in candidates:
        if p in seen_paths or not p.is_file() or p.is_symlink():
            continue
        try:
            p_res = p.resolve()
            p_res.relative_to(vault_res)
        except ValueError:
            continue
        seen_paths.add(p)
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        meta, body = _parse_frontmatter(raw)
        if meta.get("generated_by") == "cortex-dream":
            continue
        in_inbox = p.parent.name.lower() == "inbox"
        want_ingest = meta.get("cortex_ingest", "").lower() in ("true", "yes", "1")
        if not (want_ingest or (in_inbox and meta.get("cortex_ingest", "").lower() != "synced")):
            continue
        if not body:
            continue

        title = meta.get("title") or p.stem.replace("-", " ").replace("_", " ").strip()
        body_lines = body.splitlines()
        if body_lines and body_lines[0].startswith("# "):
            title = body_lines[0][2:].strip()
            body = "\n".join(body_lines[1:]).strip()
        if not body:
            continue

        category = meta.get("category", "fact").lower()
        if category not in cortex_engine.VALID_CATEGORIES:
            category = "fact"
        tier = meta.get("memory_tier", "project").lower()
        if tier not in cortex_engine.VALID_TIERS:
            tier = "project"
        tags = meta.get("tags", "obsidian")
        if "obsidian" not in tags.lower():
            tags = f"{tags},obsidian".strip(",")
        try:
            importance = max(1, min(5, int(meta.get("importance", "3"))))
        except Exception:
            importance = 3
        pinned = 1 if meta.get("pinned", "").lower() in ("true", "1", "yes") else 0

        redacted_body = cortex_engine.redact_secrets(body)
        now_s = cortex_engine.utc_now_str()

        # Upsert by normalized title (preserve lineage via supersession if body materially changed)
        existing = conn.execute(
            "SELECT id, content FROM memories WHERE superseded_by IS NULL AND lower(trim(title)) = ?",
            (cortex_engine.norm_key(title),),
        ).fetchone()
        if existing and existing["content"].strip() == redacted_body.strip():
            mid = int(existing["id"])
            action = "unchanged"
        elif existing:
            cur = conn.execute(
                """INSERT INTO memories(uuid, category, memory_tier, title, content, tags, importance, pinned, workspace_hint, created_at, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    cortex_engine.stable_memory_uuid(title, now_s),
                    category, tier, title, redacted_body, tags, importance, pinned,
                    cortex_engine.infer_workspace_hint(title, redacted_body, tags), now_s, now_s,
                ),
            )
            mid = int(cur.lastrowid)
            conn.execute("UPDATE memories SET superseded_by = ?, pinned = 0, updated_at = ? WHERE id = ?", (mid, now_s, existing["id"]))
            action = "superseded"
        else:
            cur = conn.execute(
                """INSERT INTO memories(uuid, category, memory_tier, title, content, tags, importance, pinned, workspace_hint, created_at, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    cortex_engine.stable_memory_uuid(title, now_s),
                    category, tier, title, redacted_body, tags, importance, pinned,
                    cortex_engine.infer_workspace_hint(title, redacted_body, tags), now_s, now_s,
                ),
            )
            mid = int(cur.lastrowid)
            action = "inserted"

        cortex_engine.upsert_memory_sketch(conn, mid, title, redacted_body, tags)
        imported.append({"memory_id": mid, "title": title, "action": action, "source_file": str(p)})

        # Non-destructively patch ONLY cortex_ingest & cortex_id in place (preserves all user YAML!)
        patched = _patch_frontmatter_in_place(raw, {"cortex_ingest": "synced", "cortex_id": str(mid)})
        write_if_changed(p, patched)

    if imported:
        conn.commit()
    return imported


# ---------------------------------------------------------------------------
# Knowledge Graph Hygiene, Duplicate Audit & Dream Consolidation
# ---------------------------------------------------------------------------

def consolidate_graph_hygiene(conn: sqlite3.Connection) -> Dict[str, Any]:
    types_normalized = 0
    for r in conn.execute("SELECT name, entity_type FROM entities").fetchall():
        canon = cortex_engine.canonical_entity_type(r["entity_type"])
        if canon != r["entity_type"]:
            conn.execute("UPDATE entities SET entity_type = ?, updated_at = datetime('now') WHERE name = ?", (canon, r["name"]))
            types_normalized += 1

    # Dynamically merge split principal entity ("<owner> <Word>" -> "<owner>") with zero hardcoded surname
    merges_performed: List[Dict[str, str]] = []
    local_merges: Dict[str, str] = {}
    mrow = conn.execute("SELECT value FROM cortex_meta WHERE key = 'entity_merges'").fetchone()
    if mrow:
        try:
            local_merges = json.loads(mrow["value"] or "{}")
        except Exception:
            local_merges = {}

    # Helper to cleanly merge src entity into dst entity (rewiring relations, merging aliases/summary, recording CRDT merge)
    def _merge_entity(src_name: str, dst_name: str, reason: str) -> bool:
        if not src_name or not dst_name or src_name == dst_name:
            return False
        srow = conn.execute("SELECT * FROM entities WHERE name = ?", (src_name,)).fetchone()
        if not srow:
            return False
        drow = conn.execute("SELECT * FROM entities WHERE name = ?", (dst_name,)).fetchone()
        if not drow:
            conn.execute(
                "INSERT INTO entities(name, entity_type, summary, aliases, updated_at) VALUES(?, ?, ?, ?, datetime('now'))",
                (dst_name, cortex_engine.canonical_entity_type(srow["entity_type"]), srow["summary"] or "", srow["aliases"] or ""),
            )
            drow = conn.execute("SELECT * FROM entities WHERE name = ?", (dst_name,)).fetchone()
        # Preserve richer summary and accumulate aliases
        best_sum = drow["summary"] or ""
        if len((srow["summary"] or "").strip()) > len(best_sum.strip()):
            best_sum = srow["summary"] or ""
        existing_aliases = {a.strip() for a in (drow["aliases"] or "").split(",") if a.strip()}
        for a in (srow["aliases"] or "").split(","):
            if a.strip():
                existing_aliases.add(a.strip())
        if not src_name.startswith("http") and "\\" not in src_name:
            existing_aliases.add(src_name)
        existing_aliases.discard(dst_name)
        conn.execute(
            "UPDATE entities SET summary = ?, aliases = ?, updated_at = datetime('now') WHERE name = ?",
            (best_sum, ", ".join(sorted(existing_aliases)), dst_name),
        )
        for rr in conn.execute("SELECT * FROM relations WHERE subject = ? OR object = ?", (src_name, src_name)).fetchall():
            ns = dst_name if rr["subject"] == src_name else rr["subject"]
            no = dst_name if rr["object"] == src_name else rr["object"]
            if ns != no:
                conn.execute(
                    """INSERT INTO relations(subject, predicate, object, notes, valid_from, valid_until, weight, created_at)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(subject, predicate, object) DO NOTHING""",
                    (ns, rr["predicate"], no, rr["notes"], rr["valid_from"], rr["valid_until"], rr["weight"], rr["created_at"]),
                )
            conn.execute("DELETE FROM relations WHERE id = ?", (rr["id"],))
        conn.execute("DELETE FROM entities WHERE name = ?", (src_name,))
        local_merges[src_name] = dst_name
        merges_performed.append({"src": src_name, "merged_into": dst_name, "reason": reason})
        return True

    if OWNER_NAME and conn.execute("SELECT 1 FROM entities WHERE name = ?", (OWNER_NAME,)).fetchone():
        split_rows = conn.execute(
            "SELECT name, entity_type, summary FROM entities WHERE substr(name, 1, ?) = ?",
            (len(OWNER_NAME) + 1, OWNER_NAME + " "),
        ).fetchall()
        for sr in split_rows:
            nm = (sr["name"] or "").strip()
            parts = nm.split()
            et = cortex_engine.canonical_entity_type(sr["entity_type"])
            # Strict guard: ONLY auto-merge 2-word entities explicitly typed as 'person' (never generic entities like "<owner> Homelab")
            if len(parts) == 2 and parts[0] == OWNER_NAME and parts[1].isalpha() and et == "person":
                _merge_entity(nm, OWNER_NAME, "principal_dedup")

    # Canonicalize known alias/URL/legacy-handle/path duplicates (propagated via CRDT entity_merges)
    explicit_merges = {
        "1Password (Bot Vault)": "1Password",
        "1Password Bot Vault": "1Password",
        "BeamWin (win-host)": "BeamWin",
        "GL-BE3600 Slate 7": "GL.iNet Slate 7",
        "MediaHub v4": "MediaHub",
    }
    for src_e, dst_e in explicit_merges.items():
        _merge_entity(src_e, dst_e, "canonical_alias_dedup")

    # Auto-collapse exact alphanumeric-normalized collisions (e.g., "Cortex Memory" vs "cortex-memory")
    all_ents = conn.execute("SELECT name, entity_type FROM entities").fetchall()
    deg_map: Counter[str] = Counter()
    for rr in conn.execute("SELECT subject, object FROM relations").fetchall():
        deg_map[rr["subject"]] += 1
        deg_map[rr["object"]] += 1
    norm_groups: Dict[str, List[str]] = defaultdict(list)
    for er in all_ents:
        nm = (er["name"] or "").strip()
        if not nm:
            continue
        # Keep a mark between digits: "192.168.1.11" and "192.168.11.1", or "v1.1" and "v11", are different things.
        nk = re.sub(r"(?<=\d)([^a-z0-9]+)(?=\d)|[^a-z0-9]+", lambda m: "." if m.group(1) else "", nm.lower())
        if len(nk) >= 4:
            norm_groups[nk].append(nm)
    for nk, names in norm_groups.items():
        if len(names) < 2:
            continue
        # Prefer Title/MixedCase or higher-degree canonical entity
        names_sorted = sorted(names, key=lambda x: (deg_map.get(x, 0), any(c.isupper() for c in x), -len(x)), reverse=True)
        winner = names_sorted[0]
        for loser in names_sorted[1:]:
            _merge_entity(loser, winner, "normalized_collision_dedup")

    if merges_performed:
        conn.execute(
            "INSERT INTO cortex_meta(key, value, updated_at) VALUES('entity_merges', ?, datetime('now')) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=datetime('now')",
            (json.dumps(local_merges, ensure_ascii=False),),
        )

    conn.commit()
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass
    return {
        "entity_types_normalized": types_normalized,
        "entities_merged": len(merges_performed),
    }


def audit_memory_health(conn: sqlite3.Connection, demote_stale_pins: bool = False) -> Dict[str, Any]:
    rows = conn.execute(
        """SELECT m.id, m.category, m.memory_tier, m.title, m.content, m.tags, m.importance, m.pinned,
                  m.updated_at, m.created_at, m.uuid, m.workspace_hint, v.sparse_json
           FROM memories m
           LEFT JOIN memory_vectors v ON v.memory_id = m.id
           WHERE m.superseded_by IS NULL
           ORDER BY m.id DESC"""
    ).fetchall()

    tiers_updated = 0
    pins_demoted = 0
    stale_pin_candidates: List[Dict[str, Any]] = []
    vectors: List[Tuple[int, str, Dict[str, float]]] = []

    for r in rows:
        mid = int(r["id"])
        u = r["uuid"] or cortex_engine.stable_memory_uuid(r["title"], r["created_at"] or "")
        inferred_tier = cortex_engine.infer_memory_tier(r["category"], r["title"], r["content"], int(r["pinned"] or 0), int(r["importance"] or 3))
        ws = r["workspace_hint"] or cortex_engine.infer_workspace_hint(r["title"], r["content"], r["tags"] or "")
        cur_tier = r["memory_tier"] or "project"

        # Only backfill missing memory_tier — never silently re-promote explicit 'project' memories back to 'core'
        new_tier = cur_tier
        if not r["memory_tier"]:
            new_tier = inferred_tier
        if new_tier != cur_tier or not r["uuid"] or (ws and not r["workspace_hint"]):
            conn.execute(
                "UPDATE memories SET uuid = ?, memory_tier = ?, workspace_hint = ? WHERE id = ?",
                (u, new_tier, ws, mid),
            )
            tiers_updated += 1

        days = cortex_engine._days_since(r["updated_at"] or r["created_at"])
        if int(r["pinned"] or 0) == 1 and new_tier != "core" and days >= 14.0:
            stale_pin_candidates.append({"id": mid, "title": r["title"], "tier": new_tier, "age_days": round(days, 1)})
            if demote_stale_pins:
                conn.execute("UPDATE memories SET pinned = 0, updated_at = datetime('now') WHERE id = ?", (mid,))
                pins_demoted += 1

        if r["sparse_json"]:
            try:
                sp = json.loads(r["sparse_json"])
                if sp:
                    vectors.append((mid, r["title"], sp))
            except Exception:
                pass

    # Pairwise overlap audit (fast for ~300-600 active memories)
    overlap_pairs: List[Dict[str, Any]] = []
    n = min(len(vectors), 450)
    for i in range(n):
        id_a, title_a, vec_a = vectors[i]
        for j in range(i + 1, n):
            id_b, title_b, vec_b = vectors[j]
            cos = cortex_engine.sparse_cosine(vec_a, vec_b)
            if cos >= 0.72:
                overlap_pairs.append({"a_id": id_a, "a_title": title_a, "b_id": id_b, "b_title": title_b, "similarity": round(cos, 3)})
    overlap_pairs.sort(key=lambda x: x["similarity"], reverse=True)

    conn.commit()
    return {
        "active_memories": len(rows),
        "tiers_or_meta_updated": tiers_updated,
        "stale_pin_candidates": stale_pin_candidates[:20],
        "pins_demoted": pins_demoted,
        "high_overlap_pairs": overlap_pairs[:12],
    }


# ---------------------------------------------------------------------------
# Obsidian-Compatible Markdown Network Vault Exporter (Instinct Pattern)
# ---------------------------------------------------------------------------

def export_obsidian_vault(
    cortex_dir: Path,
    conn: sqlite3.Connection,
    vault_dir: Path = DEFAULT_VAULT_DIR,
    dream_summary: Optional[Dict[str, Any]] = None,
    git_commit: bool = True,
) -> Dict[str, Any]:
    ensure_obsidian_git_scaffold(vault_dir)

    written_files = 0
    expected_generated: Set[Path] = set()

    # Load graph & entities for automatic [[Wikilink]] cross-linking
    entities = {
        r["name"]: dict(r)
        for r in conn.execute("SELECT * FROM entities ORDER BY name ASC").fetchall()
    }
    relations = [
        dict(r)
        for r in conn.execute("SELECT * FROM relations ORDER BY id ASC").fetchall()
    ]
    memories = [
        dict(r)
        for r in conn.execute("SELECT * FROM memories WHERE superseded_by IS NULL ORDER BY memory_tier, pinned DESC, importance DESC, id DESC").fetchall()
    ]
    artifacts = [
        dict(r)
        for r in conn.execute("SELECT * FROM artifacts ORDER BY updated_at DESC, id DESC").fetchall()
    ]
    intents = [
        dict(r)
        for r in conn.execute("SELECT * FROM standing_intents ORDER BY status ASC, priority DESC, id ASC").fetchall()
    ]
    routines = [
        dict(r)
        for r in conn.execute("SELECT * FROM routines ORDER BY slug ASC").fetchall()
    ]

    # Map entity -> safe note stem for clean Obsidian [[Wikilinks]]
    ent_stem: Dict[str, str] = {}
    used_stems: Set[str] = set()
    for ename in sorted(entities.keys(), key=lambda x: x.lower()):
        base = safe_filename(ename, max_len=72)
        cand = base
        idx = 2
        while cand.lower() in used_stems:
            cand = f"{base}-{idx}"
            idx += 1
        used_stems.add(cand.lower())
        ent_stem[ename] = cand

    # Build adjacency + degree maps
    outgoing: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    incoming: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    deg: Counter[str] = Counter()
    for r in relations:
        outgoing[r["subject"]].append(r)
        incoming[r["object"]].append(r)
        if not r.get("valid_until"):
            deg[r["subject"]] += 1
            deg[r["object"]] += 1

    # Pre-build entity matchers (skip very short ambiguous names < 4 chars except known hubs)
    matchable_entities = [
        (ename, ename.lower())
        for ename in entities.keys()
        if len(ename) >= 4 and entities[ename].get("entity_type") != "report"
    ]
    entity_to_memories: Dict[str, List[Tuple[int, str, str]]] = defaultdict(list)

    # 1. Export Profile Docs + DIRECTIVES.md (always redact secrets before writing to Git vault)
    for doc_name in ("SOUL.md", "USER.md"):
        src = cortex_dir / doc_name
        if src.exists():
            dst = vault_dir / "Profile" / doc_name
            expected_generated.add(dst)
            redacted_doc = cortex_engine.redact_secrets(src.read_text(encoding="utf-8", errors="replace"))
            if write_if_changed(dst, redacted_doc):
                written_files += 1

    core_mems = [m for m in memories if m.get("memory_tier") == "core" or (m.get("pinned") and m.get("category") == "preference")]
    dir_lines = [
        "---",
        "generated_by: cortex-dream",
        'type: "directives-index"',
        f"count: {len(core_mems)}",
        "---",
        "",
        "# Tier-0 Core Guardrails & Standing Directives",
        "",
        "> Always injected at `SessionStart` across `win-host` and `mac-host`.",
        "",
    ]
    for m in core_mems:
        m_stem = f"{slugify(m['title'], 56)}--M{m['id']}"
        safe_title = cortex_engine.redact_secrets(m["title"])
        safe_snip = cortex_engine.redact_secrets(" ".join(m["content"].split())[:180])
        dir_lines.append(f"- **[[{m_stem}|{safe_title}]]** (`{m['category']}`, imp {m['importance']}/5): {safe_snip}")
    p_dir = vault_dir / "Profile" / "DIRECTIVES.md"
    expected_generated.add(p_dir)
    if write_if_changed(p_dir, "\n".join(dir_lines)):
        written_files += 1

    # 2. Export Memories with YAML frontmatter + automatic [[Wikilinks]] to Entities
    mem_stem_by_id: Dict[int, str] = {}
    for m in memories:
        mid = int(m["id"])
        cat = (m.get("category") or "fact").lower()
        tier = (m.get("memory_tier") or "project").lower()
        folder = "core" if tier == "core" else (cat if cat in cortex_engine.VALID_CATEGORIES else "fact")
        stem = f"{slugify(m['title'], 56)}--M{mid}"
        mem_stem_by_id[mid] = stem

        hay = f"{m['title']} {m.get('tags','')} {m['content']}".lower()
        linked_ents: List[str] = []
        for ename, elow in matchable_entities:
            if elow in hay:
                linked_ents.append(ename)
                entity_to_memories[ename].append((mid, stem, m["title"]))
                if len(linked_ents) >= 12:
                    break

        tags_list = [t.strip() for t in (m.get("tags") or "").split(",") if t.strip()]
        yaml_tags = ", ".join(yaml_quote(t) for t in tags_list[:15])
        lines = [
            "---",
            "generated_by: cortex-dream",
            f"cortex_id: {mid}",
            f"uuid: {yaml_quote(m.get('uuid') or '')}",
            f"category: {yaml_quote(cat)}",
            f"memory_tier: {yaml_quote(tier)}",
            f"importance: {int(m.get('importance') or 3)}",
            f"pinned: {'true' if m.get('pinned') else 'false'}",
            f"recall_count: {int(m.get('recall_count') or 0)}",
            f"workspace: {yaml_quote(m.get('workspace_hint') or '')}",
            f"valid_from: {yaml_quote(m.get('valid_from'))}",
            f"valid_until: {yaml_quote(m.get('valid_until'))}",
            f"created: {yaml_quote(m.get('created_at') or '')}",
            f"updated: {yaml_quote(m.get('updated_at') or '')}",
            f"tags: [{yaml_tags}]",
            "---",
            "",
            f"# {cortex_engine.redact_secrets(m['title'])}",
            "",
            cortex_engine.redact_secrets(m["content"]).strip(),
        ]
        if linked_ents:
            lines.extend(["", "## Connected Entities", ""])
            for ename in linked_ents:
                lines.append(f"- [[{ent_stem[ename]}|{ename}]]")
        dst = vault_dir / "Memories" / folder / f"{stem}.md"
        expected_generated.add(dst)
        if write_if_changed(dst, "\n".join(lines)):
            written_files += 1

    # 3. Export Reports Index + Lightweight Report Stub Cards (linking into Obsidian Graph)
    art_by_title = {a["title"]: a for a in artifacts}
    rep_idx = [
        "---",
        "generated_by: cortex-dream",
        'type: "reports-index"',
        f"count: {len(artifacts)}",
        "---",
        "",
        "# Indexed Antigravity Reports & Audits",
        "",
        f"> Full archive mirrored locally at `{cortex_artifacts.DEFAULT_MIRROR_DIR}`.",
        "",
        "| Date | Host | Type | Report | Summary |",
        "|---|---|---|---|---|",
    ]
    for a in artifacts:
        dt = (a.get("updated_at") or "")[:10]
        rstem = f"{slugify(a['title'], 56)}--R{a['id']}"
        rep_idx.append(
            f"| `{dt}` | `{a['host']}` | `{a['doc_type']}` | [[{rstem}\\|{cortex_engine.redact_secrets(a['title']).replace('|', ' ')}]] | "
            f"{cortex_engine.redact_secrets(a.get('summary') or '').replace('|', ' ')[:140]} |"
        )
        r_tags = ", ".join(yaml_quote(t.strip()) for t in (a.get("tags") or "").split(",") if t.strip())
        rlines = [
            "---",
            "generated_by: cortex-dream",
            f"artifact_id: {a['id']}",
            f"host: {yaml_quote(a['host'])}",
            f"doc_type: {yaml_quote(a['doc_type'])}",
            f"updated: {yaml_quote(a.get('updated_at') or '')}",
            f"mirror_path: {yaml_quote(a.get('mirror_path') or '')}",
            f"source_path: {yaml_quote(a.get('file_path') or '')}",
            f"tags: [{r_tags}]",
            "---",
            "",
            f"# {cortex_engine.redact_secrets(a['title'])}",
            "",
            cortex_engine.redact_secrets(a.get("summary") or "") or "_No extracted summary._",
            "",
        ]
        if a.get("headings"):
            rlines.append(f"**Sections:** {a['headings']}")
            rlines.append("")
        rlines.append(f"- **Mirror Path:** `{cortex_artifacts.DEFAULT_MIRROR_DIR / (a.get('mirror_path') or '')}`")
        rlines.append(f"- **Origin Source:** `{a['file_path']}`")
        if a["title"] in ent_stem:
            rlines.append(f"- **Graph Entity:** [[{ent_stem[a['title']]}|{a['title']}]]")
        rdst = vault_dir / "Reports" / safe_filename(a["host"], 32) / f"{rstem}.md"
        expected_generated.add(rdst)
        if write_if_changed(rdst, "\n".join(rlines)):
            written_files += 1
    p_rep_idx = vault_dir / "Reports" / "INDEX.md"
    expected_generated.add(p_rep_idx)
    if write_if_changed(p_rep_idx, "\n".join(rep_idx)):
        written_files += 1

    # 4. Export Knowledge Graph Entities Hub Notes (with Dataview inline predicates & [[Wikilinks]])
    for ename, ent in entities.items():
        stem = ent_stem[ename]
        etype = cortex_engine.canonical_entity_type(ent.get("entity_type") or "entity")
        aliases = [a.strip() for a in (ent.get("aliases") or "").split(",") if a.strip()]
        out_edges = outgoing.get(ename, [])
        in_edges = incoming.get(ename, [])
        rel_mems = entity_to_memories.get(ename, [])

        lines = [
            "---",
            "generated_by: cortex-dream",
            'type: "entity"',
            f"entity_type: {yaml_quote(etype)}",
            f"degree: {deg.get(ename, 0)}",
            f"aliases: [{', '.join(yaml_quote(a) for a in aliases)}]",
            f"updated: {yaml_quote(ent.get('updated_at') or '')}",
            f"tags: [entity, {yaml_quote(etype)}]",
            "---",
            "",
            f"# {ename}",
            "",
        ]
        if ent.get("summary"):
            lines.extend([cortex_engine.redact_secrets(ent["summary"]).strip(), ""])
        if ename in art_by_title:
            a = art_by_title[ename]
            lines.append(f"> Linked Report Card: [[{slugify(a['title'], 56)}--R{a['id']}|{a['title']}]] (`{a['host']}` · `{a['doc_type']}`)")
            lines.append("")

        if out_edges:
            lines.extend(["## Outgoing Links", ""])
            for r in out_edges:
                obj = r["object"]
                ostem = ent_stem.get(obj, safe_filename(obj, 72))
                hist = f" *(valid until {r['valid_until']})*" if r.get("valid_until") else ""
                note = f" — {cortex_engine.redact_secrets(r['notes'])}" if r.get("notes") else ""
                lines.append(f"- {r['predicate']}:: [[{ostem}|{obj}]]{hist}{note}")
            lines.append("")

        if in_edges:
            lines.extend(["## Incoming Links", ""])
            for r in in_edges:
                subj = r["subject"]
                sstem = ent_stem.get(subj, safe_filename(subj, 72))
                hist = f" *(valid until {r['valid_until']})*" if r.get("valid_until") else ""
                lines.append(f"- [[{sstem}|{subj}]] — `{r['predicate']}` → *{ename}*{hist}")
            lines.append("")

        if rel_mems:
            lines.extend(["## Related Memories", ""])
            for mid, mstem, mtitle in rel_mems[:25]:
                lines.append(f"- [[{mstem}|{mtitle}]] (`M#{mid}`)")
            lines.append("")

        dst = vault_dir / "Entities" / f"{stem}.md"
        expected_generated.add(dst)
        if write_if_changed(dst, "\n".join(lines)):
            written_files += 1

    # 5. Export Standing Intents ("Dots") & Timeline Events
    events_by_intent: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for ev in conn.execute("SELECT * FROM intent_events ORDER BY created_at DESC").fetchall():
        events_by_intent[int(ev["intent_id"])].append(dict(ev))

    for it in intents:
        stem = f"{slugify(it['title'], 56)}--I{it['id']}"
        lines = [
            "---",
            "generated_by: cortex-dream",
            'type: "standing-intent"',
            f"intent_id: {it['id']}",
            f"status: {yaml_quote(it['status'])}",
            f"priority: {int(it.get('priority') or 3)}",
            f"cadence: {yaml_quote(it.get('cadence_hint') or 'continuous')}",
            f"updated: {yaml_quote(it.get('updated_at') or '')}",
            "tags: [dot, standing-intent]",
            "---",
            "",
            f"# {cortex_engine.redact_secrets(it['title'])}",
            "",
            cortex_engine.redact_secrets(it["directive"]).strip(),
            "",
        ]
        evs = events_by_intent.get(int(it["id"]), [])
        if evs:
            lines.extend(["## Check-In Timeline", ""])
            for ev in evs[:30]:
                lines.append(
                    f"- `{str(ev['created_at'])[:16]}` [{ev['event_type']}/{ev['status']}]: "
                    f"{cortex_engine.redact_secrets(ev['summary'])}"
                )
            lines.append("")
        dst = vault_dir / "Dots" / f"{stem}.md"
        expected_generated.add(dst)
        if write_if_changed(dst, "\n".join(lines)):
            written_files += 1

    # 6. Export Routines
    for rt in routines:
        stem = slugify(rt["slug"], 64)
        lines = [
            "---",
            "generated_by: cortex-dream",
            'type: "routine"',
            f"slug: {yaml_quote(rt['slug'])}",
            f"schedule: {yaml_quote(rt.get('schedule_hint') or '')}",
            f"run_count: {int(rt.get('run_count') or 0)}",
            f"updated: {yaml_quote(rt.get('updated_at') or '')}",
            "tags: [routine, cortex]",
            "---",
            "",
            f"# {cortex_engine.redact_secrets(rt['title'])}",
            "",
            cortex_engine.redact_secrets(rt.get("description") or ""),
            "",
            "## Steps",
            "",
            cortex_engine.redact_secrets(rt.get("steps_markdown") or ""),
        ]
        if rt.get("verification"):
            lines.extend(["", "## Verification", "", cortex_engine.redact_secrets(rt["verification"])])
        dst = vault_dir / "Routines" / f"{stem}.md"
        expected_generated.add(dst)
        if write_if_changed(dst, "\n".join(lines)):
            written_files += 1

    # 7. Export Vault Home MOC (README.md)
    top_hubs = deg.most_common(12)
    moc = [
        "---",
        "generated_by: cortex-dream",
        'type: "vault-home"',
        "---",
        "",
        "# Cortex Sovereign Knowledge Vault (Obsidian + Git)",
        "",
        f"> Auto-synced from `cortex.db` (`{cortex_artifacts.detect_host()}`) · **{len(memories)}** active memories · "
        f"**{len(entities)}** KG entities · **{len(relations)}** edges · **{len(artifacts)}** reports · "
        f"**{len(intents)}** Dots · **{len(routines)}** routines.",
        "",
        "## Constitutional Profile",
        "- [[SOUL]] · [[USER]] · [[DIRECTIVES|Tier-0 Core Guardrails]]",
        "",
        "## Top Knowledge Graph Hubs",
    ]
    for hname, hdeg in top_hubs:
        moc.append(f"- [[{ent_stem.get(hname, safe_filename(hname))}|{hname}]] (`{hdeg}` links)")
    moc.extend(["", "## Active Standing Intents ('Dots')"])
    for it in intents:
        if it["status"] == "active":
            moc.append(f"- **P{it['priority']}** [[{slugify(it['title'], 56)}--I{it['id']}|{it['title']}]]")
    moc.extend(
        [
            "",
            "## Bidirectional Obsidian Capture",
            "- Drop any Markdown note into `Inbox/` (or add `cortex_ingest: true` to frontmatter) and run **Cortex Dream** to ingest it straight into `cortex.db` across both `win-host` and `mac-host`.",
            "- Browse [[INDEX|All Indexed Reports & Audits]].",
        ]
        + (["- Browse [[X-Research/README|X Research Vault]] (auto-synced X posts, quotes, replies, bookmarks & likes)."] if (vault_dir / "X-Research" / "README.md").exists() else [])
    )
    p_moc = vault_dir / "README.md"
    expected_generated.add(p_moc)
    if write_if_changed(p_moc, "\n".join(moc)):
        written_files += 1

    # 8. Write Dream Log entry for today
    if dream_summary is not None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        dlog_path = vault_dir / "Dream-Log" / f"{today}.md"
        d_lines = [
            "---",
            "generated_by: cortex-dream",
            'type: "dream-log"',
            f"date: {yaml_quote(today)}",
            f"host: {yaml_quote(cortex_artifacts.detect_host())}",
            "---",
            "",
            f"# Cortex Dream Log — {today}",
            "",
            f"- **Transcripts Indexed:** {dream_summary.get('transcripts', {}).get('indexed', 0)} new / {dream_summary.get('transcripts', {}).get('total', 0)} total",
            f"- **Semantic Sketches Updated:** {dream_summary.get('sketches_updated', 0)}",
            f"- **Graph Hygiene:** {dream_summary.get('graph_hygiene', {}).get('entity_types_normalized', 0)} types canonicalized, {dream_summary.get('graph_hygiene', {}).get('entities_merged', 0)} duplicate entities merged",
            f"- **Memory Audit:** {dream_summary.get('memory_health', {}).get('active_memories', 0)} active memories, {len(dream_summary.get('memory_health', {}).get('stale_pin_candidates', []))} stale pin candidates, {len(dream_summary.get('memory_health', {}).get('high_overlap_pairs', []))} high-overlap pairs",
            f"- **Obsidian Inbox Imported:** {len(dream_summary.get('obsidian_imported', []))} note(s)",
        ]
        ov = dream_summary.get("memory_health", {}).get("high_overlap_pairs") or []
        if ov:
            d_lines.extend(["", "## High-Overlap Memory Candidates (Review for Supersede/Merge)", ""])
            for pair in ov[:8]:
                d_lines.append(f"- (`{pair['similarity']}`) `M#{pair['a_id']}` *{pair['a_title']}* ↔ `M#{pair['b_id']}` *{pair['b_title']}*")
        sp = dream_summary.get("memory_health", {}).get("stale_pin_candidates") or []
        if sp:
            d_lines.extend(["", "## Stale Non-Core Pinned Memories (>14d)", ""])
            for item in sp[:10]:
                d_lines.append(f"- `M#{item['id']}` ({item['tier']}, {item['age_days']}d): {item['title']}")
        expected_generated.add(dlog_path)
        if write_if_changed(dlog_path, "\n".join(d_lines)):
            written_files += 1

    # 9. Clean up obsolete cortex-dream generated files (parsed YAML check + case-insensitive APFS/NTFS safe!)
    removed_stale = 0
    case_insensitive_fs = sys.platform in ("darwin", "win32")
    expected_norm = {
        str(p.resolve()).lower() if case_insensitive_fs else str(p.resolve())
        for p in expected_generated
    }
    for folder in ("Memories", "Entities", "Reports", "Dots", "Routines"):
        fp_dir = vault_dir / folder
        if not fp_dir.is_dir() or fp_dir.is_symlink():
            continue
        for md in list(fp_dir.rglob("*.md")):
            if md.is_symlink():
                continue
            md_key = str(md.resolve()).lower() if case_insensitive_fs else str(md.resolve())
            if md_key in expected_norm:
                continue
            try:
                head = md.read_text(encoding="utf-8", errors="replace")[:512]
                fm, _ = _parse_frontmatter(head)
                if fm.get("generated_by") == "cortex-dream":
                    md.unlink()
                    removed_stale += 1
            except Exception:
                continue

    # Ensure Inbox directory exists for user quick-capture in Obsidian
    (vault_dir / "Inbox").mkdir(parents=True, exist_ok=True)
    inbox_readme = vault_dir / "Inbox" / "_README.md"
    if not inbox_readme.exists():
        write_if_changed(
            inbox_readme,
            "---\ngenerated_by: cortex-dream\n---\n\n# Cortex Obsidian Inbox\n\n"
            "Drop Markdown notes here (optionally with `category`, `memory_tier`, `importance`, `tags` frontmatter) "
            "to automatically ingest them into Cortex SQLite memory on the next Dream cycle.\n",
        )

    commit_sha = ""
    git_changed = False
    if git_commit:
        rc_st, st_out = _run_git(vault_dir, ["status", "--porcelain"])
        if rc_st == 0 and st_out.strip():
            git_changed = True
            _run_git(vault_dir, ["add", "-A"])
            msg = (
                f"dream({cortex_artifacts.detect_host()}): "
                f"{len(memories)} memories, {len(entities)} entities, {len(artifacts)} reports"
            )
            rc_c, _ = _run_git(vault_dir, ["commit", "-m", msg])
            if rc_c == 0:
                _, sha_out = _run_git(vault_dir, ["rev-parse", "--short", "HEAD"])
                commit_sha = sha_out.strip()
        else:
            _, sha_out = _run_git(vault_dir, ["rev-parse", "--short", "HEAD"])
            commit_sha = sha_out.strip()

    return {
        "ok": True,
        "vault_dir": str(vault_dir),
        "files_written": written_files,
        "files_removed": removed_stale,
        "git_changed": git_changed,
        "git_commit": commit_sha,
    }


def run_dream(
    cortex_dir: Path = CORTEX_DIR,
    vault_dir: Path = DEFAULT_VAULT_DIR,
    export_vault: bool = True,
    demote_stale_pins: bool = False,
    sync_peers: bool = False,
) -> Dict[str, Any]:
    started_at = cortex_engine.utc_now_str()
    host = cortex_artifacts.detect_host()
    conn = cortex_engine.init_cortex_db(cortex_dir)
    try:
        tx_res = cortex_engine.index_local_transcripts(conn)
        try:
            art_res = cortex_artifacts.scan_local_brain(
                cortex_dir=cortex_dir,
                mirror_dir=cortex_artifacts.DEFAULT_MIRROR_DIR,
            )
            art_res.pop("manifest", None)
        except Exception as exc:
            art_res = {"ok": False, "error": str(exc)}

        obs_imported = import_obsidian_inbox(conn, vault_dir)
        sketches_updated = cortex_engine.ensure_all_memory_sketches(conn)
        graph_hygiene = consolidate_graph_hygiene(conn)
        memory_health = audit_memory_health(conn, demote_stale_pins=demote_stale_pins)

        fts_optimized: List[str] = []
        for fts_tbl in ("memories_fts", "artifacts_fts", "transcripts_fts"):
            try:
                conn.execute(f"INSERT INTO {fts_tbl}({fts_tbl}) VALUES('optimize')")
                fts_optimized.append(fts_tbl)
            except Exception:
                pass
        if fts_optimized:
            conn.commit()

        summary: Dict[str, Any] = {
            "host": host,
            "started_at": started_at,
            "transcripts": tx_res,
            "artifacts": {
                "inserted": art_res.get("inserted", 0),
                "updated": art_res.get("updated", 0),
                "total": art_res.get("all_artifacts_total", 0),
            },
            "obsidian_imported": obs_imported,
            "sketches_updated": sketches_updated,
            "graph_hygiene": graph_hygiene,
            "memory_health": memory_health,
            "fts_optimized": fts_optimized,
        }

        vault_res = {"skipped": True}
        if export_vault:
            vault_res = export_obsidian_vault(cortex_dir, conn, vault_dir=vault_dir, dream_summary=summary, git_commit=True)
        summary["vault"] = vault_res

        finished_at = cortex_engine.utc_now_str()
        summary["finished_at"] = finished_at

        conn.execute(
            "INSERT INTO dream_runs(host, started_at, finished_at, summary_json, vault_commit, notes) VALUES(?, ?, ?, ?, ?, ?)",
            (
                host,
                started_at,
                finished_at,
                json.dumps(summary, ensure_ascii=False),
                str(vault_res.get("git_commit") or ""),
                f"tx:{tx_res.get('indexed',0)} sketch:{sketches_updated} types:{graph_hygiene.get('entity_types_normalized',0)} merged:{graph_hygiene.get('entities_merged',0)} vault_w:{vault_res.get('files_written',0)}",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    if sync_peers:
        try:
            import cortex_sync
            summary["peer_sync"] = cortex_sync.sync_with_peers(cortex_dir=cortex_dir, timeout=15.0)
        except Exception as exc:
            summary["peer_sync"] = {"ok": False, "error": cortex_engine.redact_secrets(str(exc))}
        try:
            summary["mirror_sync"] = cortex_artifacts.sync_mirrors_with_peers(
                cortex_dir=cortex_dir,
                mirror_dir=cortex_artifacts.DEFAULT_MIRROR_DIR,
                sync_db=False,
                timeout=25.0,
            )
        except Exception as exc:
            summary["mirror_sync"] = {"ok": False, "error": cortex_engine.redact_secrets(str(exc))}
        try:
            # Optional fail-soft Deep Research Evidence Ledger CRDT sync (canonical cortex_dir only; honors CORTEX_NO_SYNC=1)
            canonical_cortex = (Path.home() / ".gemini" / "cortex").resolve()
            if (
                os.environ.get("CORTEX_NO_SYNC", "").strip().lower() not in ("1", "true", "yes", "on")
                and Path(cortex_dir).expanduser().resolve() == canonical_cortex
            ):
                dr_scripts = Path.home() / ".gemini" / "config" / "plugins" / "deep-research" / "scripts"
                if (dr_scripts / "research_sync.py").is_file():
                    if str(dr_scripts) not in sys.path:
                        sys.path.insert(0, str(dr_scripts))
                    import research_sync  # type: ignore

                    summary["research_ledger_sync"] = research_sync.sync_with_peers(timeout=18.0)
        except Exception as exc:
            summary["research_ledger_sync"] = {"ok": False, "error": cortex_engine.redact_secrets(str(exc))}

    try:
        import cortex_runtime
        psync = summary.get("peer_sync") or {}
        if psync.get("ok") is False:
            detail = psync.get("error") or "; ".join(
                f"{r.get('peer')}: {r.get('error')}" for r in psync.get("results") or [] if isinstance(r, dict) and r.get("error")
            )
            cortex_runtime.write_worker_notice(cortex_dir, f"peer sync failed: {detail or 'unknown'}", source="dream")
        elif sync_peers:
            cortex_runtime.clear_worker_notice(cortex_dir, source="dream")
    except Exception:
        pass

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Cortex 2.0 Dreaming Consolidation & Obsidian Git Vault Exporter")
    parser.add_argument("--cortex-dir", default=str(CORTEX_DIR))
    parser.add_argument("--vault-dir", default=str(DEFAULT_VAULT_DIR))
    parser.add_argument("--no-vault", action="store_true", help="Skip Obsidian Markdown Vault export")
    parser.add_argument("--demote-stale-pins", action="store_true", help="Auto-unpin non-core memories older than 14 days")
    parser.add_argument("--sync-peers", action="store_true", help="Run bidirectional Peer Mesh sync after dreaming")
    args = parser.parse_args()

    res = run_dream(
        cortex_dir=Path(args.cortex_dir),
        vault_dir=Path(args.vault_dir),
        export_vault=not args.no_vault,
        demote_stale_pins=args.demote_stale_pins,
        sync_peers=args.sync_peers,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
