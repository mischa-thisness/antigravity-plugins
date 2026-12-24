#!/usr/bin/env python3
"""
Deep Research v3.5 (CI-14) — Zero-Token 3-Lane Epistemic Watchtower.
Pure Python 3.9+ stdlib across Linux, macOS, and Windows 11. Zero LLM tokens, zero paid APIs.

3-Lane Architecture (per DR-20261223-3784 Track 4):
  - Lane 1 (`arxiv`): Batch `export.arxiv.org` `id_list` (`>= 3.5s` pacing) inspecting
    `<arxiv:comment>` with negative-boilerplate filtering (catches 11/11 arXiv withdrawals
    invisible to OpenAlex & Crossref while rejecting review-policy boilerplate).
  - Lane 2 (`doi`): Non-arXiv DOIs checked via 0-credit OpenAlex singletons + `1 req/s`
    paced Crossref `updated-by`/`update-to`/`relation` (catches 5/6 EoCs & <9-mo lag).
  - Lane 3 (`osv`, `github`, `x_research`):
      * `osv`: `<= 500`-query chunked + HTTP-400 halving + `next_page_token` paginated OSV.dev
        (repeat hits are idempotent by alert UID).
      * `github`: Release drift check for `repo`/`formal_spec` dossiers against `as_of_date`.
      * `x_research`: `<20 ms` strictly read-only (`?mode=ro`) `x_research.db` cross-match
        linking newly bookmarked high-signal posts against tracked DOIs/repos & open gaps.

Hard Invariants:
  - NEVER mutates `sessions.updated_at` or historical dossier grades (zero CRDT LWW ping-pong).
  - Keeps `watchtower_cursors` strictly host-local; syncs `watchtower_alerts` by deterministic UID.
  - Morning triage enqueue (`handoff_conversation.py enqueue`) is STRICTLY disabled by default
    (opt-in via `--enqueue-triage` or `~/.config/deep-research/config.json`).
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import primary_fetch  # noqa: E402
import research_db  # noqa: E402

ARXIV_URL_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|html|pdf)/|ar5iv\.labs\.arxiv\.org/html/|10\.48550/arxiv\.)(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})",
    re.IGNORECASE,
)
GITHUB_REPO_RE = re.compile(r"https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", re.IGNORECASE)
OSV_PKG_RE = re.compile(r"\b(PyPI|npm|crates\.io|Go|Maven|NuGet):([A-Za-z0-9_./-]+)@([A-Za-z0-9_.+-]+)\b")

# Positive withdrawal signals vs journal-review boilerplate (DR-20261223-3784 S47 / 2612.23260v1)
_ARXIV_WITHDRAWAL_POS_RE = re.compile(
    r"\b(?:withdrawn|retracted|paper\s+has\s+been\s+withdrawn|submission\s+has\s+been\s+withdrawn|"
    r"author[s]?\s+withdrew|retracted\s+by\s+the\s+author)\b",
    re.IGNORECASE,
)
_ARXIV_BOILERPLATE_NEG_RE = re.compile(
    r"(?:may\s+be\s+revised,?\s*(?:replaced,?\s*)?or\s+withdrawn|"
    r"subject\s+to\s+revision\s+or\s+withdrawal|"
    r"could\s+be\s+(?:revised\s+or\s+)?withdrawn|"
    r"might\s+be\s+withdrawn|"
    r"under\s+review\s+and\s+may\s+be\s+withdrawn|"
    r"not\s+withdrawn)",
    re.IGNORECASE,
)


def is_arxiv_withdrawal_comment(comment: str) -> bool:
    """
    Detect true arXiv withdrawal notices in `<arxiv:comment>` while filtering out
    journal-review boilerplate like "may be revised, replaced, or withdrawn".
    """
    txt = re.sub(r"\s+", " ", str(comment or "")).strip()
    if not txt:
        return False
    cleaned = _ARXIV_BOILERPLATE_NEG_RE.sub("", txt)
    return bool(_ARXIV_WITHDRAWAL_POS_RE.search(cleaned))


def parse_arxiv_atom_withdrawals(xml_text: str) -> List[Dict[str, str]]:
    """Parse arXiv Atom XML response and return entries whose `<arxiv:comment>` indicates real withdrawal."""
    hits: List[Dict[str, str]] = []
    if not xml_text or "<" not in xml_text:
        return hits
    try:
        root = primary_fetch.parse_untrusted_xml(xml_text)
    except Exception:
        return hits
    ns = {
        "a": "http://www.w3.org/2005/Atom",
        "arxiv": "http://arxiv.org/schemas/atom",
    }
    for entry in root.findall("a:entry", ns):
        entry_id = str(entry.findtext("a:id", "", ns) or "").strip()
        base_id, _ = primary_fetch.normalize_arxiv_id(entry_id)
        comment = str(entry.findtext("arxiv:comment", "", ns) or "").strip()
        if not comment:
            # Handle namespace-stripped fallback tags if any
            for child in entry:
                if child.tag.lower().endswith("comment") and child.text:
                    comment = child.text.strip()
                    break
        if base_id and is_arxiv_withdrawal_comment(comment):
            title = re.sub(r"\s+", " ", str(entry.findtext("a:title", "", ns) or "")).strip()
            updated = str(entry.findtext("a:updated", "", ns) or "")[:10]
            hits.append(
                {
                    "arxiv_id": base_id,
                    "title": title,
                    "comment": comment[:400],
                    "updated": updated,
                    "url": f"https://arxiv.org/abs/{base_id}",
                }
            )
    return hits


def _next_slice(conn: sqlite3.Connection, lane: str, ids: Sequence[str], max_items: int) -> List[str]:
    """Up to `max_items` ids continuing after the last one the previous sweep checked, wrapping round."""
    ordered = sorted(ids)
    n = max(1, int(max_items))
    if len(ordered) <= n:
        return ordered
    last = str((research_db.list_watchtower_cursors(conn).get(lane) or {}).get("cursor_value") or "")
    start = bisect.bisect_right(ordered, last) % len(ordered)
    return (ordered[start:] + ordered[:start])[:n]


def _load_target_sessions_and_sources(
    conn: sqlite3.Connection,
    grades: Sequence[str],
) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    g_list = [g.strip().upper() for g in grades if g.strip()] or ["A", "B"]
    placeholders = ",".join("?" for _ in g_list)
    sess_rows = conn.execute(
        f"SELECT * FROM sessions WHERE status = 'completed' AND evidence_grade IN ({placeholders}) ORDER BY updated_at DESC",
        g_list,
    ).fetchall()
    sess_map = {str(r["id"]): dict(r) for r in sess_rows}
    if not sess_map:
        return {}, []
    sid_ph = ",".join("?" for _ in sess_map)
    src_rows = conn.execute(
        f"SELECT * FROM sources WHERE session_id IN ({sid_ph})",
        list(sess_map.keys()),
    ).fetchall()
    return sess_map, [dict(r) for r in src_rows]


def _sweep_arxiv_lane(
    conn: sqlite3.Connection,
    sources: Sequence[Dict[str, Any]],
    *,
    max_items: int = 40,
    fetch_fn: Any = None,
) -> Tuple[int, List[Dict[str, Any]]]:
    """Lane 1: Batch arXiv Atom id_list (`>=3.5s` pacing) with negative-boilerplate withdrawal filter."""
    t0 = time.monotonic()
    id_to_sessions: Dict[str, Set[str]] = {}
    for src in sources:
        url = str(src.get("url") or "")
        m = ARXIV_URL_RE.search(url)
        if m:
            base = re.sub(r"v\d+$", "", m.group(1), flags=re.IGNORECASE).lower()
            id_to_sessions.setdefault(base, set()).add(str(src["session_id"]))
    ids = _next_slice(conn, "arxiv", list(id_to_sessions), max_items)
    if not ids:
        research_db.update_watchtower_cursor(conn, "arxiv", duration_ms=(time.monotonic() - t0) * 1000.0, checked_count=0, alerts_found=0)
        return 0, []

    fetcher = fetch_fn or (
        lambda u: primary_fetch.http_get_cached(u, timeout=15.0, lane="arxiv_atom", min_interval_sec=3.5, ttl_sec=3600)
    )
    new_alerts: List[Dict[str, Any]] = []
    checked = 0
    # Batch <= 40 IDs per Atom id_list call
    for i in range(0, len(ids), 40):
        batch = ids[i : i + 40]
        q_ids = urllib.parse.quote(",".join(batch), safe=",")
        atom_url = f"https://export.arxiv.org/api/query?id_list={q_ids}&max_results={len(batch)}"
        res = fetcher(atom_url)
        if not res.get("ok") or not res.get("body"):
            continue
        checked += len(batch)
        for hit in parse_arxiv_atom_withdrawals(str(res["body"])):
            aid = hit["arxiv_id"]
            for sid in sorted(id_to_sessions.get(aid.lower()) or id_to_sessions.get(aid) or ()):
                alert, created = research_db.upsert_watchtower_alert(
                    conn,
                    session_id=sid,
                    lane="arxiv",
                    alert_kind="arxiv_withdrawal",
                    severity="critical",
                    identifier=f"arXiv:{aid}",
                    title=f"Withdrawn arXiv Preprint: {aid} ({hit['title'][:100]})",
                    detail=f"arXiv Atom comment: {hit['comment']}",
                    source_url=hit["url"],
                )
                if created:
                    new_alerts.append(alert)

    research_db.update_watchtower_cursor(
        conn,
        "arxiv",
        cursor_value=ids[-1],
        duration_ms=(time.monotonic() - t0) * 1000.0,
        checked_count=checked,
        alerts_found=len(new_alerts),
    )
    return checked, new_alerts


def _sweep_doi_lane(
    conn: sqlite3.Connection,
    sources: Sequence[Dict[str, Any]],
    *,
    max_items: int = 25,
    work_fn: Any = None,
) -> Tuple[int, List[Dict[str, Any]]]:
    """Lane 2: Non-arXiv DOIs via 0-credit OpenAlex + 1 req/s paced Crossref retraction/EoC shield."""
    t0 = time.monotonic()
    doi_to_sessions: Dict[str, Set[str]] = {}
    for src in sources:
        if bool(src.get("retracted")):
            continue
        url = str(src.get("url") or "")
        doi = primary_fetch.clean_doi(url)
        if not doi:
            continue
        # Route DataCite arXiv DOIs strictly to Lane 1 (skip Crossref 404s!)
        if doi.lower().startswith("10.48550/arxiv."):
            continue
        doi_to_sessions.setdefault(doi, set()).add(str(src["session_id"]))

    dois = _next_slice(conn, "doi", list(doi_to_sessions), max_items)
    if not dois:
        research_db.update_watchtower_cursor(conn, "doi", duration_ms=(time.monotonic() - t0) * 1000.0, checked_count=0, alerts_found=0)
        return 0, []

    resolver = work_fn or primary_fetch.fetch_scholarly_work
    new_alerts: List[Dict[str, Any]] = []
    checked = 0
    for doi in dois:
        wk = resolver(doi)
        if not wk.get("ok"):
            continue
        checked += 1
        recs = wk.get("retraction_records") or []
        has_eoc = any("concern" in str(r.get("type") or "").lower() for r in recs)
        if wk.get("is_retracted") or has_eoc:
            kind = "expression_of_concern" if (has_eoc and not any(str(r.get("type") or "").lower() in ("retraction", "withdrawal") for r in recs)) else "doi_retraction"
            sev = "high" if kind == "expression_of_concern" else "critical"
            detail = "; ".join(f"{r.get('type')} ({r.get('source') or 'publisher'})" for r in recs[:4]) or "OpenAlex is_retracted=True"
            for sid in sorted(doi_to_sessions.get(doi) or ()):
                alert, created = research_db.upsert_watchtower_alert(
                    conn,
                    session_id=sid,
                    lane="doi",
                    alert_kind=kind,
                    severity=sev,
                    identifier=doi,
                    title=f"{'Expression of Concern' if kind == 'expression_of_concern' else 'Retracted DOI'}: {doi}",
                    detail=detail,
                    source_url=f"https://doi.org/{doi}",
                )
                if created:
                    new_alerts.append(alert)

    research_db.update_watchtower_cursor(
        conn,
        "doi",
        cursor_value=dois[-1],
        duration_ms=(time.monotonic() - t0) * 1000.0,
        checked_count=checked,
        alerts_found=len(new_alerts),
    )
    return checked, new_alerts


def _sweep_osv_lane(
    conn: sqlite3.Connection,
    sess_map: Dict[str, Dict[str, Any]],
    sources: Sequence[Dict[str, Any]],
    *,
    extra_queries: Optional[Sequence[Dict[str, Any]]] = None,
    osv_fn: Any = None,
) -> Tuple[int, List[Dict[str, Any]]]:
    """Lane 3a: <=500-batch paginated OSV.dev advisory monitor; repeat hits are idempotent by alert UID."""
    t0 = time.monotonic()
    cursors = research_db.list_watchtower_cursors(conn)
    mod_after = str((cursors.get("osv") or {}).get("cursor_value") or "")

    queries: List[Dict[str, Any]] = []
    q_to_sessions: List[Tuple[str, str]] = []
    seen_coords: Set[Tuple[str, str, str, str]] = set()

    for src in sources:
        sid = str(src["session_id"])
        sess = sess_map.get(sid) or {}
        if sess.get("mode") not in ("repo", "hybrid") and sess.get("output_profile") != "formal_spec":
            continue
        blob = f"{src.get('title', '')} {src.get('notes', '')} {src.get('quote_excerpt', '')}"
        for eco, pkg, ver in OSV_PKG_RE.findall(blob):
            key = (sid, eco, pkg, ver)
            if key in seen_coords:
                continue
            seen_coords.add(key)
            queries.append({"package": {"ecosystem": eco, "name": pkg}, "version": ver})
            q_to_sessions.append((sid, f"{eco}:{pkg}@{ver}"))

    for ex in (extra_queries or []):
        if isinstance(ex, dict) and ex.get("session_id") and ex.get("query"):
            queries.append(dict(ex["query"]))
            q_to_sessions.append((str(ex["session_id"]), str(ex.get("label") or json.dumps(ex["query"]))))

    if not queries:
        research_db.update_watchtower_cursor(conn, "osv", duration_ms=(time.monotonic() - t0) * 1000.0, checked_count=0, alerts_found=0)
        return 0, []

    # No `modified_after` filter: it would hide existing advisories from dossiers added since the last sweep.
    fetcher = osv_fn or (lambda qs: primary_fetch.fetch_osv(qs, batch_size=500, hydrate=False))
    res = fetcher(queries)
    new_alerts: List[Dict[str, Any]] = []
    latest_mod = mod_after
    if res.get("ok"):
        results_by_q = res.get("results_by_query")
        if isinstance(results_by_q, list) and len(results_by_q) == len(q_to_sessions):
            for q_idx, q_vulns in enumerate(results_by_q):
                target_sid, target_lbl = q_to_sessions[q_idx]
                for v in (q_vulns or []):
                    vid = str(v.get("id") or "").strip()
                    mod = str(v.get("modified") or "").strip()
                    if mod and mod > latest_mod:
                        latest_mod = mod
                    if not vid:
                        continue
                    alert, created = research_db.upsert_watchtower_alert(
                        conn,
                        session_id=target_sid,
                        lane="osv",
                        alert_kind="osv_advisory",
                        severity="high",
                        identifier=f"{vid}:{target_lbl}",
                        title=f"OSV Advisory {vid} affecting {target_lbl}",
                        detail=f"Modified: {mod or 'n/a'} {str(v.get('summary') or '')[:240]}".strip(),
                        source_url=f"https://osv.dev/vulnerability/{vid}",
                    )
                    if created:
                        new_alerts.append(alert)
        else:
            for v in (res.get("vulns") or []):
                vid = str(v.get("id") or "").strip()
                mod = str(v.get("modified") or "").strip()
                if mod and mod > latest_mod:
                    latest_mod = mod
                if not vid:
                    continue
                q_idxs = [int(i) for i in (v.get("query_indices") or [0]) if 0 <= int(i) < len(q_to_sessions)]
                for q_idx in (q_idxs or [0]):
                    target_sid, target_lbl = q_to_sessions[q_idx]
                    alert, created = research_db.upsert_watchtower_alert(
                        conn,
                        session_id=target_sid,
                        lane="osv",
                        alert_kind="osv_advisory",
                        severity="high",
                        identifier=f"{vid}:{target_lbl}",
                        title=f"OSV Advisory {vid} affecting {target_lbl}",
                        detail=f"Modified: {mod or 'n/a'} {str(v.get('summary') or '')[:240]}".strip(),
                        source_url=f"https://osv.dev/vulnerability/{vid}",
                    )
                    if created:
                        new_alerts.append(alert)

    # Only advance OSV cursor when the API sweep actually succeeded!
    research_db.update_watchtower_cursor(
        conn,
        "osv",
        cursor_value=(latest_mod or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")) if res.get("ok") else "",
        duration_ms=(time.monotonic() - t0) * 1000.0,
        checked_count=len(queries) if res.get("ok") else 0,
        alerts_found=len(new_alerts),
    )
    return (len(queries) if res.get("ok") else 0), new_alerts


def _sweep_github_lane(
    conn: sqlite3.Connection,
    sess_map: Dict[str, Dict[str, Any]],
    sources: Sequence[Dict[str, Any]],
    *,
    max_items: int = 15,
    fetch_fn: Any = None,
) -> Tuple[int, List[Dict[str, Any]]]:
    """Lane 3b: GitHub Releases drift monitor for repo/formal_spec dossiers."""
    t0 = time.monotonic()
    repo_to_sessions: Dict[str, List[Tuple[str, str]]] = {}
    for src in sources:
        sid = str(src["session_id"])
        sess = sess_map.get(sid) or {}
        if sess.get("mode") not in ("repo", "hybrid") and sess.get("output_profile") != "formal_spec":
            continue
        m = GITHUB_REPO_RE.search(str(src.get("url") or ""))
        if not m:
            continue
        slug = m.group(1).rstrip("/").removesuffix(".git")
        if slug.count("/") != 1:
            continue
        as_of = str(sess.get("as_of_date") or "")[:10]
        repo_to_sessions.setdefault(slug, [])
        if (sid, as_of) not in repo_to_sessions[slug]:
            repo_to_sessions[slug].append((sid, as_of))

    slugs = _next_slice(conn, "github", list(repo_to_sessions), max_items)
    if not slugs:
        research_db.update_watchtower_cursor(conn, "github", duration_ms=(time.monotonic() - t0) * 1000.0, checked_count=0, alerts_found=0)
        return 0, []

    fetcher = fetch_fn or (
        lambda u: primary_fetch.http_get_cached(
            u,
            timeout=10.0,
            headers={"Accept": "application/vnd.github+json"},
            ttl_sec=21_600,
        )
    )
    new_alerts: List[Dict[str, Any]] = []
    checked = 0
    for slug in slugs:
        api_url = f"https://api.github.com/repos/{slug}/releases/latest"
        res = fetcher(api_url)
        if int(res.get("status") or 0) == 404:
            checked += 1  # the repository has no releases
        if not res.get("ok") or not res.get("body"):
            continue
        checked += 1
        try:
            rel = json.loads(str(res["body"]))
        except Exception:
            continue
        tag = str(rel.get("tag_name") or "").strip()
        pub = str(rel.get("published_at") or "")[:10]
        html_url = str(rel.get("html_url") or f"https://github.com/{slug}/releases")
        if not tag or not pub:
            continue
        for sid, as_of in repo_to_sessions[slug]:
            if as_of and pub > as_of:
                alert, created = research_db.upsert_watchtower_alert(
                    conn,
                    session_id=sid,
                    lane="github",
                    alert_kind="github_release",
                    severity="medium",
                    identifier=f"{slug}@{tag}",
                    title=f"New Release {slug} {tag} (published {pub} > dossier as_of {as_of})",
                    detail=str(rel.get("name") or tag)[:240],
                    source_url=html_url,
                )
                if created:
                    new_alerts.append(alert)

    research_db.update_watchtower_cursor(
        conn,
        "github",
        cursor_value=slugs[-1],
        duration_ms=(time.monotonic() - t0) * 1000.0,
        checked_count=checked,
        alerts_found=len(new_alerts),
    )
    return checked, new_alerts


_GAP_STOPWORDS = frozenset(
    {
        "what", "does", "when", "with", "that", "from", "have", "this", "will", "into", "under",
        "about", "which", "where", "there", "their", "these", "those", "could", "would", "should",
        "whether", "measure", "check", "verify", "audit", "compare", "evaluate", "determine",
        "confirm", "validate", "investigate", "test", "analyze", "review", "assess", "across",
        "between", "against", "using", "after", "before", "during", "through", "without",
    }
)


def _sweep_x_research_lane(
    conn: sqlite3.Connection,
    *,
    x_db_path: Optional[Path] = None,
    max_gaps: int = 25,
    grades: Sequence[str] = ("A", "B"),
) -> Tuple[int, List[Dict[str, Any]]]:
    """
    Lane 3c (<50 ms, 0 network, strictly read-only `?mode=ro`):
    Single-query fetch of recent high-signal `x_research.db` items, cross-matched in memory
    against BOTH open dossier gaps AND tracked DOI/arXiv/GitHub source identifiers.
    """
    t0 = time.monotonic()
    xdb = x_db_path or Path(os.environ.get("X_RESEARCH_DB_PATH") or (Path.home() / ".gemini" / "cortex" / "x_research.db")).expanduser()
    if not xdb.is_file():
        research_db.update_watchtower_cursor(conn, "x_research", duration_ms=(time.monotonic() - t0) * 1000.0, checked_count=0, alerts_found=0)
        return 0, []

    open_gaps = [
        dict(r)
        for r in conn.execute(
            """
            SELECT g.id, g.session_id, g.question, g.impact, s.title AS session_title
            FROM gaps g
            JOIN sessions s ON s.id = g.session_id
            WHERE g.status = 'open' AND s.status = 'completed'
            ORDER BY CASE g.impact WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, g.id DESC
            LIMIT ?
            """,
            (max_gaps,),
        ).fetchall()
    ]

    # Precompute tokenized open gaps
    gap_specs: List[Tuple[Dict[str, Any], Set[str]]] = []
    for g in open_gaps:
        toks: Set[str] = set()
        for t in re.findall(r"[A-Za-z0-9_.-]{4,}", str(g["question"])):
            tl = t.lower().strip(".-")
            if len(tl) >= 4 and tl not in _GAP_STOPWORDS:
                toks.add(tl)
            if len(toks) >= 6:
                break
        if len(toks) >= 2:
            gap_specs.append((g, toks))

    # Collect lightweight tracked identifiers (arXiv IDs, DOIs, GitHub owner/repo) from completed Grade A/B dossiers
    g_list = [g.strip().upper() for g in grades if g.strip()] or ["A", "B"]
    g_ph = ",".join("?" for _ in g_list)
    id_index: Dict[str, Set[str]] = {}
    for sr in conn.execute(
        f"""
        SELECT src.session_id, src.url
        FROM sources src
        JOIN sessions s ON s.id = src.session_id
        WHERE s.status = 'completed' AND s.evidence_grade IN ({g_ph}) AND src.url != ''
        """,
        g_list,
    ).fetchall():
        u = str(sr["url"] or "")
        sid = str(sr["session_id"])
        ma = ARXIV_URL_RE.search(u)
        if ma:
            id_index.setdefault(re.sub(r"v\d+$", "", ma.group(1), flags=re.IGNORECASE).lower(), set()).add(sid)
        doi = primary_fetch.clean_doi(u).lower()
        if doi:
            id_index.setdefault(doi, set()).add(sid)
        mg = GITHUB_REPO_RE.search(u)
        if mg:
            slug = mg.group(1).rstrip("/").removesuffix(".git").lower()
            if slug.count("/") == 1:
                id_index.setdefault(slug, set()).add(sid)

    if not gap_specs and not id_index:
        research_db.update_watchtower_cursor(conn, "x_research", duration_ms=(time.monotonic() - t0) * 1000.0, checked_count=0, alerts_found=0)
        return 0, []

    cursors = research_db.list_watchtower_cursors(conn)
    since_ts = str((cursors.get("x_research") or {}).get("cursor_value") or "")
    if not since_ts:
        since_ts = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")

    new_alerts: List[Dict[str, Any]] = []
    checked = len(gap_specs)
    latest_ts = since_ts
    try:
        x_uri = f"{xdb.resolve().as_uri()}?mode=ro"
        xc = sqlite3.connect(x_uri, uri=True, timeout=2.0)
        xc.row_factory = sqlite3.Row
        xc.execute("PRAGMA busy_timeout=15000")
        try:
            cols = {str(r["name"]) for r in xc.execute("PRAGMA table_info(items)").fetchall()}
            has_card = "card_url" in cols
            has_exp = "expanded_urls_json" in cols
            card_expr = "card_url" if has_card else "'' AS card_url"
            exp_expr = "expanded_urls_json" if has_exp else "'[]' AS expanded_urls_json"
            extra_sel = f", {card_expr}, {exp_expr}"
            x_rows = xc.execute(
                f"""
                SELECT tweet_id, author_handle, url, created_at, text, my_note, signal_score{extra_sel}
                FROM items
                WHERE COALESCE(created_at, '') >= ?
                ORDER BY signal_score DESC, created_at DESC
                LIMIT 250
                """,
                (since_ts,),
            ).fetchall()
        finally:
            xc.close()

        emitted_per_gap: Dict[int, int] = {}
        emitted_ident: Set[Tuple[str, str]] = set()
        for xr in x_rows:
            cts = str(xr["created_at"] or "")
            if cts and cts > latest_ts:
                latest_ts = cts
            tid = str(xr["tweet_id"] or "")
            blob = f"{xr['text'] or ''} {xr['my_note'] or ''} {xr['card_url'] or ''} {xr['expanded_urls_json'] or ''}"
            blob_low = blob.lower()
            blob_words = set(re.findall(r"[a-z0-9_.-]{4,}", blob_low))

            # 1. Open-gap token overlap match (>= 2 distinct domain tokens)
            for g, toks in gap_specs:
                gid = int(g["id"])
                if emitted_per_gap.get(gid, 0) >= 2:
                    continue
                matched = sum(1 for tk in toks if (tk in blob_words or tk in blob_low))
                if matched >= 2:
                    alert, created = research_db.upsert_watchtower_alert(
                        conn,
                        session_id=str(g["session_id"]),
                        lane="x_research",
                        alert_kind="x_research_gap_match",
                        severity="medium" if g["impact"] == "high" else "low",
                        identifier=f"gap:{gid}:tweet:{tid}",
                        title=f"X-Research Match (@{xr['author_handle']}) for Open Gap: {str(g['question'])[:120]}",
                        detail=f"{str(xr['my_note'] or '')[:120]} {str(xr['text'] or '')[:220]}".strip(),
                        source_url=str(xr["url"] or ""),
                        commit=False,
                    )
                    if created:
                        new_alerts.append(alert)
                    emitted_per_gap[gid] = emitted_per_gap.get(gid, 0) + 1

            # 2. Direct tracked DOI / arXiv / GitHub repo cross-match
            if id_index:
                found_ids: Set[str] = set()
                for m_a in ARXIV_URL_RE.findall(blob):
                    found_ids.add(re.sub(r"v\d+$", "", m_a, flags=re.IGNORECASE).lower())
                for m_d in primary_fetch.DOI_RE.findall(blob):
                    found_ids.add(primary_fetch.clean_doi(m_d).lower())
                for m_g in GITHUB_REPO_RE.findall(blob):
                    sl = m_g.rstrip("/").removesuffix(".git").lower()
                    if sl.count("/") == 1:
                        found_ids.add(sl)
                for ident in found_ids:
                    for sid in sorted(id_index.get(ident) or ()):
                        ek = (sid, tid)
                        if ek in emitted_ident:
                            continue
                        emitted_ident.add(ek)
                        alert, created = research_db.upsert_watchtower_alert(
                            conn,
                            session_id=sid,
                            lane="x_research",
                            alert_kind="x_research_source_mention",
                            severity="low",
                            identifier=f"src:{ident}:tweet:{tid}",
                            title=f"X-Research Mention (@{xr['author_handle']}) of Tracked Source {ident}",
                            detail=f"{str(xr['my_note'] or '')[:120]} {str(xr['text'] or '')[:220]}".strip(),
                            source_url=str(xr["url"] or ""),
                            commit=False,
                        )
                        if created:
                            new_alerts.append(alert)
    except Exception:
        pass

    research_db.update_watchtower_cursor(
        conn,
        "x_research",
        cursor_value=latest_ts,
        duration_ms=(time.monotonic() - t0) * 1000.0,
        checked_count=checked,
        alerts_found=len(new_alerts),
    )
    return checked, new_alerts


def _enqueue_morning_triage(alerts: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Optional disabled-by-default morning triage queue hook (`handoff_conversation.py enqueue`)."""
    script = Path(
        os.environ.get("CORTEX_HANDOFF_SCRIPT")
        or (Path.home() / ".gemini" / "config" / "plugins" / "cortex" / "scripts" / "handoff_conversation.py")
    ).expanduser()
    if not script.is_file():
        return []
    dispatched: List[Dict[str, Any]] = []
    for a in alerts:
        if a.get("severity") not in ("critical", "high"):
            continue
        sev_arg = "critical" if a.get("severity") == "critical" else "warn"
        cmd = [
            sys.executable,
            str(script),
            "enqueue",
            "--source",
            "deep-research-watchtower",
            "--title",
            str(a.get("title") or "Watchtower Alert")[:140],
            "--summary",
            f"[{a.get('session_id')}] {a.get('alert_kind')}: {str(a.get('detail') or '')[:240]}",
            "--severity",
            sev_arg,
            "--dedupe-key",
            str(a.get("uid") or a.get("identifier") or ""),
        ]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            dispatched.append({"uid": a.get("uid"), "returncode": p.returncode})
        except Exception as exc:
            dispatched.append({"uid": a.get("uid"), "error": str(exc)})
    return dispatched


def run_watchtower_sweep(
    *,
    db_path: Optional[Path] = None,
    lanes: Optional[Sequence[str]] = None,
    grades: Optional[Sequence[str]] = None,
    offline_only: bool = False,
    enqueue_triage: Optional[bool] = None,
    max_items_per_lane: int = 30,
    x_db_path: Optional[Path] = None,
    extra_osv_queries: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run the 0-LLM-token 3-Lane Epistemic Watchtower sweep."""
    t0 = time.monotonic()
    active_lanes = [l.strip().lower() for l in (lanes or ("arxiv", "doi", "osv", "github", "x_research"))]
    if offline_only:
        active_lanes = [l for l in active_lanes if l == "x_research"]

    # Opt-in config check (strictly disabled by default!)
    do_enqueue = bool(enqueue_triage) if enqueue_triage is not None else False
    if enqueue_triage is None:
        cfg_p = Path.home() / ".config" / "deep-research" / "config.json"
        if cfg_p.is_file():
            try:
                cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
                do_enqueue = bool(cfg.get("watchtower_enqueue_triage", False))
            except Exception:
                do_enqueue = False

    conn = research_db.connect_db(db_path)
    try:
        target_grades = grades or ("A", "B")
        need_network_sources = any(l in active_lanes for l in ("arxiv", "doi", "osv", "github"))
        if need_network_sources:
            sess_map, sources = _load_target_sessions_and_sources(conn, target_grades)
            monitored_count = len(sess_map)
        else:
            sess_map, sources = {}, []
            g_list = [g.strip().upper() for g in target_grades if g.strip()] or ["A", "B"]
            g_ph = ",".join("?" for _ in g_list)
            monitored_count = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM sessions WHERE status = 'completed' AND evidence_grade IN ({g_ph})",
                    g_list,
                ).fetchone()[0]
            )
        checked_by_lane: Dict[str, int] = {}
        new_alerts: List[Dict[str, Any]] = []

        if "arxiv" in active_lanes:
            cnt, al = _sweep_arxiv_lane(conn, sources, max_items=max_items_per_lane)
            checked_by_lane["arxiv"] = cnt
            new_alerts.extend(al)
        if "doi" in active_lanes:
            cnt, al = _sweep_doi_lane(conn, sources, max_items=max_items_per_lane)
            checked_by_lane["doi"] = cnt
            new_alerts.extend(al)
        if "osv" in active_lanes:
            cnt, al = _sweep_osv_lane(conn, sess_map, sources, extra_queries=extra_osv_queries)
            checked_by_lane["osv"] = cnt
            new_alerts.extend(al)
        if "github" in active_lanes:
            cnt, al = _sweep_github_lane(conn, sess_map, sources, max_items=max_items_per_lane)
            checked_by_lane["github"] = cnt
            new_alerts.extend(al)
        if "x_research" in active_lanes:
            cnt, al = _sweep_x_research_lane(conn, x_db_path=x_db_path, grades=target_grades)
            checked_by_lane["x_research"] = cnt
            new_alerts.extend(al)

        triage_dispatched = _enqueue_morning_triage(new_alerts) if (do_enqueue and new_alerts) else []
        open_alerts = research_db.list_watchtower_alerts(conn, status="open", limit=50)
        cursors = research_db.list_watchtower_cursors(conn)
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return {
            "ok": True,
            "llm_tokens_used": 0,
            "elapsed_ms": elapsed_ms,
            "offline_only": bool(offline_only),
            "lanes_run": active_lanes,
            "monitored_sessions": monitored_count,
            "checked_by_lane": checked_by_lane,
            "new_alerts_count": len(new_alerts),
            "new_alerts": new_alerts,
            "open_alerts_total": len(open_alerts),
            "triage_enqueue_enabled": do_enqueue,
            "triage_dispatched": triage_dispatched,
            "cursors": cursors,
        }
    finally:
        conn.close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deep Research v3.5 (CI-14) Zero-Token Epistemic Watchtower")
    parser.add_argument("--db-path", default="", help="Override ledger.db path")
    parser.add_argument("--lanes", default="arxiv,doi,osv,github,x_research", help="Comma-separated lanes")
    parser.add_argument("--grades", default="A,B", help="Comma-separated dossier grades to monitor")
    parser.add_argument("--offline-only", action="store_true", help="Run local x_research.db sweep only (<50ms)")
    parser.add_argument("--enqueue-triage", action="store_true", help="Opt-in morning triage enqueue for high/critical alerts")
    parser.add_argument("--limit", type=int, default=30, help="Max items per network lane")
    ns = parser.parse_args(argv)
    out = run_watchtower_sweep(
        db_path=Path(ns.db_path).expanduser().resolve() if ns.db_path else None,
        lanes=[x.strip() for x in ns.lanes.split(",") if x.strip()],
        grades=[x.strip() for x in ns.grades.split(",") if x.strip()],
        offline_only=bool(ns.offline_only),
        enqueue_triage=bool(ns.enqueue_triage) if ns.enqueue_triage else None,
        max_items_per_lane=int(ns.limit),
    )
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
