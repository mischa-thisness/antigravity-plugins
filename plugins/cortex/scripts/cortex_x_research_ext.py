#!/usr/bin/env python3
"""
Cortex Hub Modular Extension — X Research Vault (`cortex_x_research_ext.py`).

Pure Python 3.9+ stdlib separate extension module for `cortex_mcp.py`.
Reads, searches (FTS5 BM25 + exact emoji + stream + tag + domain + status),
triages, and promotes items from `<cortex_dir>/x_research.db` into Cortex 2.0
without hardcoding personal handles, paths, or requiring external dependencies.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import cortex_engine

SCRIPT_DIR = Path(__file__).resolve().parent
UI_FRAGMENT_PATH = Path(
    os.environ.get("CORTEX_X_RESEARCH_UI_HTML", str(SCRIPT_DIR / "cortex_x_research_ui.html"))
)

_EMOJI_BASE = (
    r"[\U0001F1E6-\U0001F1FF]{2}"
    r"|[#*0-9]\uFE0F?\u20E3"
    r"|(?:[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U00002300-\U000023FF\U00002B00-\U00002BFF\U0000203C\U00002049\U00003030\U0000303D\U00003297\U00003299]"
    r"(?:\uFE0F|\uFE0E)?(?:[\U0001F3FB-\U0001F3FF])?"
    r"(?:\u200D[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U00002300-\U000023FF](?:\uFE0F|\uFE0E)?(?:[\U0001F3FB-\U0001F3FF])?)*)"
)
EMOJI_RE = re.compile(_EMOJI_BASE)
VALID_STATUSES = {"inbox", "triaged", "actioned", "archived", "dismissed"}
VALID_PRIORITIES = {"", "P0", "P1", "P2", "P3"}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "cortex_ui_x_research",
        "description": (
            "App-only paginated FTS5 + emoji + stream + tag + domain search and detail viewer "
            "for the X Research Vault module inside Cortex Hub."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "emoji": {"type": "string", "default": ""},
                "stream": {"type": "string", "default": "all"},
                "author": {"type": "string", "default": ""},
                "tag": {"type": "string", "default": ""},
                "domain": {"type": "string", "default": ""},
                "action_status": {"type": "string", "default": "all"},
                "min_signal": {"type": "integer", "default": 0},
                "has_note": {"type": "boolean", "default": False},
                "sort": {"type": "string", "default": "newest"},
                "limit": {"type": "integer", "default": 40},
                "offset": {"type": "integer", "default": 0},
                "tweet_id": {"type": "string", "description": "Optional specific tweet ID to fetch full detail."},
                "include_stats": {"type": "boolean", "default": True},
            },
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "cortex_ui_x_research_mutate",
        "description": (
            "App-only X Research Vault mutations: inline triage (status/priority/project/notes/tags), "
            "1-click promote to Cortex, regenerate Obsidian Markdown mirror, or hydrate pending stubs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["triage", "promote_memory", "export_vault", "hydrate"],
                },
                "tweet_id": {"type": "string"},
                "tweet_ids": {"type": "array", "items": {"type": "string"}},
                "action_status": {"type": "string"},
                "action_priority": {"type": "string"},
                "action_notes": {"type": "string"},
                "linked_project": {"type": "string"},
                "add_tags": {"type": "array", "items": {"type": "string"}},
                "memory_title": {"type": "string"},
                "memory_category": {"type": "string"},
                "memory_tier": {"type": "string"},
                "importance": {"type": "integer"},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]

TOOL_NAMES = {t["name"] for t in TOOLS}
READ_ONLY_TOOL_NAMES = {"cortex_ui_x_research"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_x_db_path(cortex_dir: Path) -> Path:
    env_db = os.environ.get("X_RESEARCH_DB", "").strip()
    if env_db:
        return Path(env_db)
    return cortex_dir / "x_research.db"


def _load_sibling_x_research() -> Optional[Any]:
    """Optional dynamic loader for sibling `grokbot-bridge/scripts/x_research.py` (for hydrate/export_vault)."""
    candidates = [
        SCRIPT_DIR.parent.parent / "grokbot-bridge" / "scripts" / "x_research.py",
        Path.home() / ".gemini" / "config" / "plugins" / "grokbot-bridge" / "scripts" / "x_research.py",
    ]
    for cand in candidates:
        if cand.is_file():
            try:
                spec = importlib.util.spec_from_file_location("_cortex_sibling_x_research", str(cand))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    return mod
            except Exception:
                continue
    return None


def _open_x_db(cortex_dir: Path, readonly: bool = True) -> Optional[sqlite3.Connection]:
    db_path = resolve_x_db_path(cortex_dir)
    if not db_path.is_file():
        return None
    try:
        if readonly:
            uri = db_path.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=10.0)
        else:
            conn = sqlite3.connect(str(db_path), timeout=15.0)
            conn.execute("PRAGMA busy_timeout=10000")
        conn.row_factory = sqlite3.Row
        # Verify core table exists
        has_tbl = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='items'"
        ).fetchone()
        if not has_tbl:
            conn.close()
            return None
        return conn
    except Exception:
        return None


def _strip_vs(s: str) -> str:
    return s.replace("\uFE0F", "").replace("\uFE0E", "")


def _sanitize_fts_query(q: str) -> str:
    s = (q or "").strip()
    if not s:
        return ""
    tokens = re.findall(r'"[^"]+"|[A-Za-z0-9_.\-/]+', s)
    cleaned: List[str] = []
    for tok in tokens:
        if tok.startswith('"') and tok.endswith('"') and len(tok) > 2:
            cleaned.append(tok)
        else:
            t = tok.strip(".-/")
            if not t or t.upper() in ("AND", "OR", "NOT", "NEAR"):
                continue
            if any(ch in t for ch in (".", "-", "/")):
                cleaned.append(f'"{t}"')
            else:
                cleaned.append(t)
    return " ".join(cleaned)


def _format_card(row: Dict[str, Any], detail: bool = False) -> Dict[str, Any]:
    streams: List[str] = []
    if row.get("in_posts"):
        streams.append("posts")
    if row.get("in_replies"):
        streams.append("replies")
    if row.get("in_bookmarks"):
        streams.append("bookmarks")
    if row.get("in_likes"):
        streams.append("likes")

    def _jlist(k: str) -> List[Any]:
        try:
            v = json.loads(row.get(k) or "[]")
            return v if isinstance(v, list) else []
        except Exception:
            return []

    tags = [t.strip() for t in str(row.get("auto_tags") or "").split(",") if t.strip()]
    card: Dict[str, Any] = {
        "tweet_id": str(row.get("tweet_id") or ""),
        "url": str(row.get("url") or ""),
        "kind": str(row.get("kind") or "original"),
        "streams": streams,
        "created_at": str(row.get("created_at") or ""),
        "author_handle": str(row.get("author_handle") or ""),
        "author_name": str(row.get("author_name") or ""),
        "my_emojis": str(row.get("my_emojis_compact") or row.get("my_emojis") or ""),
        "my_emoji_count": int(row.get("my_emoji_count") or 0),
        "my_note": str(row.get("my_note") or ""),
        "signal_score": int(row.get("signal_score") or 0),
        "text": str(row.get("text") or ""),
        "auto_tags": tags,
        "bookmark_folders": _jlist("bookmark_folders_json"),
        "expanded_urls": _jlist("expanded_urls_json"),
        "domains": [d for d in str(row.get("domains_text") or "").split() if d],
        "action_status": str(row.get("action_status") or "inbox"),
        "action_priority": str(row.get("action_priority") or ""),
        "action_notes": str(row.get("action_notes") or ""),
        "linked_project": str(row.get("linked_project") or ""),
        "cortex_memory_id": row.get("cortex_memory_id"),
        "hydrated": int(row.get("hydrated") or 0),
    }
    if row.get("quoted_tweet_id") or row.get("quoted_text"):
        qt = str(row.get("quoted_text") or "")
        card["quoted"] = {
            "tweet_id": str(row.get("quoted_tweet_id") or ""),
            "author": str(row.get("quoted_author") or ""),
            "author_name": str(row.get("quoted_author_name") or ""),
            "url": str(row.get("quoted_url") or ""),
            "text": qt if detail else qt[:420],
        }
    if row.get("reply_to_tweet_id") or row.get("reply_to_text"):
        rt = str(row.get("reply_to_text") or "")
        card["reply_to"] = {
            "tweet_id": str(row.get("reply_to_tweet_id") or ""),
            "author": str(row.get("reply_to_author") or ""),
            "text": rt if detail else rt[:360],
            "parent_chain": _jlist("parent_chain_json") if detail else [],
        }
    if row.get("article_title") or row.get("article_text"):
        atxt = str(row.get("article_text") or "")
        card["article"] = {
            "title": str(row.get("article_title") or ""),
            "text": atxt[:4000] if detail else atxt[:260],
        }
    if row.get("card_title") or row.get("card_domain"):
        card["link_card"] = {
            "title": str(row.get("card_title") or ""),
            "description": str(row.get("card_description") or ""),
            "domain": str(row.get("card_domain") or ""),
            "url": str(row.get("card_url") or ""),
        }
    if detail:
        card["media"] = _jlist("media_json")
        card["life_os_slug"] = str(row.get("life_os_slug") or "")
    return card


def _collect_stats(conn: sqlite3.Connection) -> Dict[str, Any]:
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total,
            SUM(in_posts) AS posts,
            SUM(in_replies) AS replies,
            SUM(in_likes) AS likes,
            SUM(in_bookmarks) AS bookmarks,
            SUM(CASE WHEN hydrated = 1 THEN 1 ELSE 0 END) AS hydrated,
            SUM(CASE WHEN hydrated = 0 THEN 1 ELSE 0 END) AS pending_hydration,
            SUM(CASE WHEN hydrated = 2 THEN 1 ELSE 0 END) AS hydration_failed,
            SUM(CASE WHEN action_status = 'inbox' THEN 1 ELSE 0 END) AS inbox,
            SUM(CASE WHEN action_status = 'triaged' THEN 1 ELSE 0 END) AS triaged,
            SUM(CASE WHEN action_status = 'actioned' THEN 1 ELSE 0 END) AS actioned
        FROM items
        """
    ).fetchone()
    totals = {k: int(row[k] or 0) for k in row.keys()} if row else {}

    top_emojis = [
        {"emoji": r["em"], "count": int(r["cnt"])}
        for r in conn.execute(
            "SELECT REPLACE(REPLACE(my_emojis_compact, char(65039), ''), char(65038), '') AS em, COUNT(*) AS cnt "
            "FROM items WHERE my_emojis_compact != '' GROUP BY em ORDER BY cnt DESC LIMIT 16"
        ).fetchall()
    ]
    top_quoted = [
        {"author": r["quoted_author"], "count": int(r["cnt"])}
        for r in conn.execute(
            "SELECT quoted_author, COUNT(*) AS cnt FROM items WHERE quoted_author != '' GROUP BY quoted_author ORDER BY cnt DESC LIMIT 12"
        ).fetchall()
    ]
    tag_freq: Dict[str, int] = {}
    dom_freq: Dict[str, int] = {}
    proj_freq: Dict[str, int] = {}
    for r in conn.execute("SELECT auto_tags, domains_text, linked_project FROM items").fetchall():
        for t in str(r["auto_tags"] or "").split(","):
            t = t.strip()
            if t:
                tag_freq[t] = tag_freq.get(t, 0) + 1
        for d in str(r["domains_text"] or "").split():
            d = d.strip()
            if d:
                dom_freq[d] = dom_freq.get(d, 0) + 1
        lp = str(r["linked_project"] or "").strip()
        if lp:
            proj_freq[lp] = proj_freq.get(lp, 0) + 1

    sync_rows: List[Dict[str, Any]] = []
    has_sync = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_state'"
    ).fetchone()
    if has_sync:
        sync_rows = [dict(r) for r in conn.execute("SELECT * FROM sync_state ORDER BY stream").fetchall()]

    last_sync_at = max((str(r.get("last_sync_at") or "") for r in sync_rows), default="")
    date_span = conn.execute(
        "SELECT MIN(created_at) AS oldest, MAX(created_at) AS newest FROM items WHERE created_at != ''"
    ).fetchone()

    return {
        "available": True,
        "totals": totals,
        "date_span": {
            "oldest": str(date_span["oldest"] or "") if date_span else "",
            "newest": str(date_span["newest"] or "") if date_span else "",
        },
        "last_sync_at": last_sync_at,
        "top_emojis": top_emojis,
        "top_tags": [{"tag": k, "count": v} for k, v in sorted(tag_freq.items(), key=lambda kv: -kv[1])[:20]],
        "top_domains": [{"domain": k, "count": v} for k, v in sorted(dom_freq.items(), key=lambda kv: -kv[1])[:15]],
        "top_quoted_authors": top_quoted,
        "linked_projects": [{"project": k, "count": v} for k, v in sorted(proj_freq.items(), key=lambda kv: -kv[1])],
        "sync_state": sync_rows,
    }


def get_bootstrap_summary(cortex_dir: Path) -> Dict[str, Any]:
    """Tiny (<500B) bootstrap summary for Cortex Hub Overview KPI + tab badge."""
    conn = _open_x_db(cortex_dir, readonly=True)
    if conn is None:
        return {
            "available": False,
            "total": 0,
            "posts": 0,
            "replies": 0,
            "bookmarks": 0,
            "likes": 0,
            "inbox": 0,
            "triaged": 0,
            "actioned": 0,
            "hydrated": 0,
            "last_sync_at": "",
        }
    try:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(in_posts) AS posts,
                SUM(in_replies) AS replies,
                SUM(in_bookmarks) AS bookmarks,
                SUM(in_likes) AS likes,
                SUM(CASE WHEN hydrated = 1 THEN 1 ELSE 0 END) AS hydrated,
                SUM(CASE WHEN action_status = 'inbox' THEN 1 ELSE 0 END) AS inbox,
                SUM(CASE WHEN action_status = 'triaged' THEN 1 ELSE 0 END) AS triaged,
                SUM(CASE WHEN action_status = 'actioned' THEN 1 ELSE 0 END) AS actioned
            FROM items
            """
        ).fetchone()
        last_sync = ""
        has_sync = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_state'"
        ).fetchone()
        if has_sync:
            sr = conn.execute("SELECT MAX(last_sync_at) AS ts FROM sync_state").fetchone()
            last_sync = str(sr["ts"] or "") if sr else ""
        out = {k: int(row[k] or 0) for k in row.keys()} if row else {}
        out["available"] = True
        out["last_sync_at"] = last_sync
        return out
    finally:
        conn.close()


def _query_items(conn: sqlite3.Connection, args: Dict[str, Any]) -> Dict[str, Any]:
    q_raw = str(args.get("query") or "").strip()
    eff_emoji = str(args.get("emoji") or "").strip()
    if q_raw and not eff_emoji:
        found_em = EMOJI_RE.findall(q_raw)
        if found_em:
            eff_emoji = "".join(found_em)
            q_raw = EMOJI_RE.sub(" ", q_raw).strip()

    fts_q = _sanitize_fts_query(q_raw)
    stream = str(args.get("stream") or "all").strip().lower()
    author = str(args.get("author") or "").strip().lstrip("@")
    tag = str(args.get("tag") or "").strip().lower().lstrip("#")
    domain = str(args.get("domain") or "").strip().lower()
    action_status = str(args.get("action_status") or "all").strip().lower()
    min_signal = int(args.get("min_signal") or 0)
    has_note = bool(args.get("has_note", False))
    sort = str(args.get("sort") or "newest").strip().lower()
    limit = max(1, min(100, int(args.get("limit") or 40)))
    offset = max(0, int(args.get("offset") or 0))

    where: List[str] = []
    params: List[Any] = []
    if stream in ("posts", "post"):
        where.append("i.in_posts = 1")
    elif stream in ("quotes", "quote"):
        where.append("(i.kind = 'quote' OR i.quoted_tweet_id != '')")
    elif stream in ("replies", "reply"):
        where.append("i.in_replies = 1")
    elif stream in ("bookmarks", "bookmark"):
        where.append("i.in_bookmarks = 1")
    elif stream in ("likes", "like"):
        where.append("i.in_likes = 1")

    if eff_emoji:
        em_clean = _strip_vs(eff_emoji.replace(" ", ""))
        where.append(
            "(REPLACE(REPLACE(i.my_emojis_compact, char(65039), ''), char(65038), '') LIKE ? OR i.text LIKE ?)"
        )
        params.extend([f"%{em_clean}%", f"%{eff_emoji}%"])

    if author:
        where.append("(i.author_handle LIKE ? OR i.quoted_author LIKE ? OR i.reply_to_author LIKE ?)")
        params.extend([f"%{author}%", f"%{author}%", f"%{author}%"])

    if tag:
        where.append("(',' || i.auto_tags || ',') LIKE ?")
        params.append(f"%,{tag},%")

    if domain:
        where.append("(i.domains_text LIKE ? OR i.expanded_urls_json LIKE ?)")
        params.extend([f"%{domain}%", f"%{domain}%"])

    if action_status and action_status != "all":
        where.append("i.action_status = ?")
        params.append(action_status)

    if min_signal > 0:
        where.append("i.signal_score >= ?")
        params.append(min_signal)

    if has_note:
        where.append("i.my_note != ''")

    wsql = " AND ".join(where) if where else "1=1"
    has_fts = bool(
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='items_fts'").fetchone()
    )

    if fts_q and has_fts:
        order_sql = {
            "newest": "i.created_ts DESC, CAST(i.tweet_id AS INTEGER) DESC",
            "oldest": "i.created_ts ASC, CAST(i.tweet_id AS INTEGER) ASC",
            "signal": "i.signal_score DESC, i.created_ts DESC",
        }.get(sort, "bm25(items_fts) ASC, i.signal_score DESC, i.created_ts DESC")
        try:
            matched = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM items_fts JOIN items i ON i.rowid = items_fts.rowid WHERE items_fts MATCH ? AND {wsql}",
                    [fts_q] + params,
                ).fetchone()[0]
            )
            rows = conn.execute(
                f"SELECT i.* FROM items_fts JOIN items i ON i.rowid = items_fts.rowid WHERE items_fts MATCH ? AND {wsql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                [fts_q] + params + [limit, offset],
            ).fetchall()
        except sqlite3.OperationalError:
            matched = 0
            rows = []
    else:
        if q_raw and not has_fts:
            where.append("(i.text LIKE ? OR i.quoted_text LIKE ? OR i.reply_to_text LIKE ?)")
            params.extend([f"%{q_raw}%", f"%{q_raw}%", f"%{q_raw}%"])
            wsql = " AND ".join(where)
        order_sql = {
            "oldest": "i.created_ts ASC, CAST(i.tweet_id AS INTEGER) ASC",
            "signal": "i.signal_score DESC, i.created_ts DESC, CAST(i.tweet_id AS INTEGER) DESC",
        }.get(sort, "i.created_ts DESC, CAST(i.tweet_id AS INTEGER) DESC")
        matched = int(conn.execute(f"SELECT COUNT(*) FROM items i WHERE {wsql}", params).fetchone()[0])
        rows = conn.execute(
            f"SELECT i.* FROM items i WHERE {wsql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()

    return {
        "matched": matched,
        "offset": offset,
        "limit": limit,
        "emoji_filter": eff_emoji,
        "items": [_format_card(dict(r), detail=False) for r in rows],
    }


def omnibox_search(cortex_dir: Path, query: str, limit: int = 5) -> List[Dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []
    conn = _open_x_db(cortex_dir, readonly=True)
    if conn is None:
        return []
    try:
        res = _query_items(conn, {"query": q, "sort": "relevance", "limit": limit, "offset": 0})
        out: List[Dict[str, Any]] = []
        for it in res.get("items") or []:
            qinfo = it.get("quoted") or {}
            rinfo = it.get("reply_to") or {}
            headline = (
                it.get("my_note")
                or (f"@{qinfo.get('author')}: {qinfo.get('text', '')}" if qinfo.get("text") else "")
                or (f"Re @{rinfo.get('author')}: {rinfo.get('text', '')}" if rinfo.get("text") else "")
                or it.get("text")
                or it.get("tweet_id")
            )
            out.append({
                "tweet_id": it["tweet_id"],
                "my_emojis": it["my_emojis"],
                "streams": it["streams"],
                "action_status": it["action_status"],
                "signal_score": it["signal_score"],
                "created_at": it["created_at"][:10],
                "headline": re.sub(r"\s+", " ", str(headline)).strip()[:140],
            })
        return out
    finally:
        conn.close()


def _should_export_vault(cortex_dir: Path) -> bool:
    if os.environ.get("CORTEX_NO_SYNC", "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    if os.environ.get("X_RESEARCH_DB"):
        return False
    try:
        return cortex_dir.resolve() == (Path.home() / ".gemini" / "cortex").resolve()
    except Exception:
        return False


def handle_tool(
    name: str,
    args: Dict[str, Any],
    cortex_dir: Path,
    cortex_conn: sqlite3.Connection,
    trigger_sync_fn: Callable[[Path], None],
) -> Dict[str, Any]:
    if name == "cortex_ui_x_research":
        conn = _open_x_db(cortex_dir, readonly=True)
        if conn is None:
            return {
                "ok": True,
                "available": False,
                "db_path": str(resolve_x_db_path(cortex_dir)),
                "message": "X Research Vault DB not initialized yet. Run /x-research sync to populate.",
                "matched": 0,
                "items": [],
            }
        try:
            tid = str(args.get("tweet_id") or "").strip()
            if tid:
                row = conn.execute("SELECT * FROM items WHERE tweet_id = ?", (tid,)).fetchone()
                if not row:
                    return {"ok": False, "available": True, "error": f"Tweet {tid} not found"}
                return {"ok": True, "available": True, "item": _format_card(dict(row), detail=True)}

            payload = _query_items(conn, args)
            payload["ok"] = True
            payload["available"] = True
            if bool(args.get("include_stats", True)):
                payload["stats"] = _collect_stats(conn)
            return payload
        finally:
            conn.close()

    if name == "cortex_ui_x_research_mutate":
        act = str(args.get("action") or "").strip().lower()
        if act == "export_vault":
            mod = _load_sibling_x_research()
            if not mod:
                return {"ok": False, "error": "grokbot-bridge/scripts/x_research.py not found"}
            return mod.export_vault(db_override=resolve_x_db_path(cortex_dir))

        if act == "hydrate":
            mod = _load_sibling_x_research()
            if not mod:
                return {"ok": False, "error": "grokbot-bridge/scripts/x_research.py not found"}
            return mod.hydrate_pending(limit=100, db_override=resolve_x_db_path(cortex_dir), export_after=_should_export_vault(cortex_dir))

        conn = _open_x_db(cortex_dir, readonly=False)
        if conn is None:
            return {"ok": False, "error": "X Research Vault database not found"}

        try:
            raw_ids: List[str] = []
            if args.get("tweet_id"):
                raw_ids.append(str(args["tweet_id"]).strip())
            if isinstance(args.get("tweet_ids"), list):
                raw_ids.extend(str(x).strip() for x in args["tweet_ids"] if str(x).strip())
            ids = list(dict.fromkeys(raw_ids))
            if not ids:
                return {"ok": False, "error": "tweet_id is required"}

            if act == "triage":
                st = args.get("action_status")
                if st is not None:
                    st = str(st).strip().lower()
                    if st not in VALID_STATUSES:
                        return {"ok": False, "error": f"Invalid action_status: {st}"}
                pr = args.get("action_priority")
                if pr is not None:
                    pr = str(pr).strip().upper()
                    if pr not in VALID_PRIORITIES:
                        return {"ok": False, "error": f"Invalid action_priority: {pr}"}
                notes = args.get("action_notes")
                if notes is not None:
                    notes = cortex_engine.redact_secrets(str(notes).strip())
                proj = args.get("linked_project")
                if proj is not None:
                    proj = cortex_engine.redact_secrets(str(proj).strip())
                add_tags = args.get("add_tags") if isinstance(args.get("add_tags"), list) else []

                updated: List[str] = []
                for tid in ids:
                    row = conn.execute("SELECT * FROM items WHERE tweet_id = ?", (tid,)).fetchone()
                    if not row:
                        continue
                    sets = ["updated_at = ?"]
                    vals: List[Any] = [_utc_now()]
                    if st is not None:
                        sets.append("action_status = ?")
                        vals.append(st)
                    if pr is not None:
                        sets.append("action_priority = ?")
                        vals.append(pr)
                    if notes is not None:
                        sets.append("action_notes = ?")
                        vals.append(notes)
                    if proj is not None:
                        sets.append("linked_project = ?")
                        vals.append(proj)
                    if add_tags:
                        cur_t = [t.strip().lower() for t in str(row["auto_tags"] or "").split(",") if t.strip()]
                        new_t = [cortex_engine.redact_secrets(str(t).strip().lower().lstrip("#")) for t in add_tags if str(t).strip()]
                        merged = list(dict.fromkeys(cur_t + new_t))
                        sets.append("auto_tags = ?")
                        vals.append(",".join(merged))
                    vals.append(tid)
                    conn.execute(f"UPDATE items SET {', '.join(sets)} WHERE tweet_id = ?", vals)
                    updated.append(tid)
                conn.commit()
                if updated and _should_export_vault(cortex_dir):
                    mod = _load_sibling_x_research()
                    if mod:
                        try:
                            mod.export_vault(db_override=resolve_x_db_path(cortex_dir))
                        except Exception:
                            pass
                item_out = None
                if len(updated) == 1:
                    r2 = conn.execute("SELECT * FROM items WHERE tweet_id = ?", (updated[0],)).fetchone()
                    if r2:
                        item_out = _format_card(dict(r2), detail=True)
                return {"ok": True, "action": "triage", "updated": updated, "item": item_out}

            if act == "promote_memory":
                tid = ids[0]
                row = conn.execute("SELECT * FROM items WHERE tweet_id = ?", (tid,)).fetchone()
                if not row:
                    return {"ok": False, "error": f"Tweet {tid} not found"}
                r = dict(row)
                existing_mid = r.get("cortex_memory_id")
                if existing_mid:
                    ex_row = cortex_conn.execute(
                        "SELECT id, title FROM memories WHERE id = ? AND superseded_by IS NULL",
                        (int(existing_mid),),
                    ).fetchone()
                    if ex_row:
                        return {
                            "ok": True,
                            "action": "promote_memory",
                            "memory_id": int(ex_row["id"]),
                            "title": str(ex_row["title"]),
                            "already_promoted": True,
                            "item": _format_card(r, detail=True),
                        }
                q_author = str(r.get("quoted_author") or "")
                q_text = str(r.get("quoted_text") or "")
                r_author = str(r.get("reply_to_author") or "")
                r_text = str(r.get("reply_to_text") or "")
                em = str(r.get("my_emojis_compact") or "")
                raw_title = str(args.get("memory_title") or "").strip()
                if not raw_title:
                    src_snip = (r.get("article_title") or q_text or r_text or r.get("text") or tid).splitlines()[0][:72]
                    who = f"@{q_author}" if q_author else (f"@{r_author}" if r_author else f"@{r.get('author_handle', 'x')}")
                    raw_title = f"X Discovery ({who}): {src_snip}"
                title = cortex_engine.redact_secrets(raw_title)

                body_lines = [f"Source: {r.get('url', '')} ({str(r.get('created_at', ''))[:10]})"]
                if em:
                    body_lines.append(f"Signal: {em} (score {r.get('signal_score', 0)})")
                if r.get("my_note"):
                    body_lines.append(f"Note: {r['my_note']}")
                if q_text:
                    body_lines.append(f"Quoted @{q_author} ({r.get('quoted_url', '')}):\n{q_text}")
                elif r_text:
                    body_lines.append(f"Replying to @{r_author}:\n{r_text}")
                elif r.get("text"):
                    body_lines.append(f"Post (@{r.get('author_handle', '')}):\n{r['text']}")
                if r.get("article_title"):
                    body_lines.append(f"Article: {r['article_title']}\n{str(r.get('article_text') or '')[:1500]}")
                try:
                    urls = [u for u in json.loads(r.get("expanded_urls_json") or "[]") if "x.com/" not in u and "twitter.com/" not in u]
                except Exception:
                    urls = []
                if urls:
                    body_lines.append("Links: " + ", ".join(urls[:6]))
                if r.get("action_notes"):
                    body_lines.append(f"Action notes: {r['action_notes']}")

                content = cortex_engine.redact_secrets("\n\n".join(body_lines))
                cat = str(args.get("memory_category") or "fact").strip().lower()
                if cat not in cortex_engine.VALID_CATEGORIES:
                    cat = "fact"
                tier = str(args.get("memory_tier") or "project").strip().lower()
                if tier not in cortex_engine.VALID_TIERS:
                    tier = "project"
                imp = max(1, min(5, int(args.get("importance") or 4)))
                ws = cortex_engine.redact_secrets(str(r.get("linked_project") or "").strip())
                tags_list = ["x-research"] + [t.strip() for t in str(r.get("auto_tags") or "").split(",") if t.strip()][:8]
                tags_str = cortex_engine.redact_secrets(",".join(dict.fromkeys(tags_list)))
                now_s = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                u = cortex_engine.stable_memory_uuid(title, now_s)

                cur = cortex_conn.execute(
                    """INSERT INTO memories(uuid, category, memory_tier, title, content, tags, importance, pinned, workspace_hint, created_at, updated_at)
                       VALUES(?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)""",
                    (u, cat, tier, title, content, tags_str, imp, ws, now_s, now_s),
                )
                mem_id = int(cur.lastrowid)
                cortex_engine.upsert_memory_sketch(cortex_conn, mem_id, title, content, tags_str)
                cortex_conn.commit()
                trigger_sync_fn(cortex_dir)

                new_status = "triaged" if str(r.get("action_status") or "inbox") == "inbox" else str(r["action_status"])
                conn.execute(
                    "UPDATE items SET cortex_memory_id = ?, action_status = ?, updated_at = ? WHERE tweet_id = ?",
                    (mem_id, new_status, _utc_now(), tid),
                )
                conn.commit()
                r_after = conn.execute("SELECT * FROM items WHERE tweet_id = ?", (tid,)).fetchone()
                return {
                    "ok": True,
                    "action": "promote_memory",
                    "memory_id": mem_id,
                    "title": title,
                    "item": _format_card(dict(r_after), detail=True) if r_after else None,
                }

            return {"ok": False, "error": f"Unknown action: {act}"}
        finally:
            conn.close()

    raise ValueError(f"Unknown X Research extension tool: {name}")


def load_ui_fragment() -> str:
    if UI_FRAGMENT_PATH.is_file():
        return UI_FRAGMENT_PATH.read_text(encoding="utf-8", errors="replace")
    return ""


def inject_into_hub_html(base_html: str) -> str:
    """Inject separate modular `cortex_x_research_ui.html` sections into Cortex Hub HTML."""
    frag = load_ui_fragment()
    if not frag:
        return base_html
    out = base_html
    for marker in ("STYLE", "PANE", "SCRIPT"):
        m = re.search(
            rf"<!--\s*XR_{marker}_START\s*-->(.*?)<!--\s*XR_{marker}_END\s*-->",
            frag,
            re.S,
        )
        if m:
            placeholder = f"<!-- CORTEX_EXT:X_RESEARCH_{marker} -->"
            out = out.replace(placeholder, m.group(1).strip())
    return out
