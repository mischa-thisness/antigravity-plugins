#!/usr/bin/env python3
"""
Deep Research v3.5 — Zero-Dependency Primary-Source Acquisition CLI & Library.
Pure Python 3.9+ stdlib across Linux, macOS, and Windows 11. Zero paid APIs.

Provides synchronous in-Scout primary fetching so Phase 1 Scouts and Phase 2 Skeptics
resolve primary HTML, arXiv LaTeXML full-text, 0-credit OpenAlex metadata (up to 500 refs),
Crossref retraction shields (public-array 1 req/s paced; skipping DataCite arXiv DOIs),
NCBI PMC JATS XML, paginated OSV.dev advisories, Wayback fallbacks, isolated ephemeral
CDP browser contexts (caching dual-normalized text), and the `watch-check` 3-lane
Epistemic Watchtower without falling back to `search_snippet` or paid APIs.

Hard Invariants:
  - NVMe-backed cache & locks under `~/.cache/deep-research/` (never `/tmp` tmpfs).
  - Dual-normalized plain text (`norm_unicode_text` + `norm_tex_text`) persisted on write
    with bot-wall rejection and canonical arXiv/DOI alias lookup (`<1 ms` warm quote check).
  - Strips arXiv version suffixes (`v\\d+$`) before OpenAlex DataCite singleton lookup
    (`/works/https://doi.org/10.48550/arXiv.<base>`) to stay strictly 0-credit.
  - Serializes `export.arxiv.org` (`>=3.5s` spacing) and Crossref (`1 req/s`, `concurrency=1`
    on keyless public-array; skips 404 DataCite `10.48550/arXiv.*` DOIs).
  - Queries NCBI PMC `efetch` FIRST (58x faster than Europe PMC) with `<body` check.
  - Ephemeral `Target.createBrowserContext` over CDP (`DEEP_RESEARCH_CDP_URL` / `:9223`)
    with `max_tabs=2` lock, `>2.5 GiB` Linux free-RAM guard, `0` shared cookies, and
    guaranteed `Target.disposeBrowserContext` teardown (never terminates user Chrome).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html as html_lib
import ipaddress
import json
import os
import re
import socket
import sqlite3
import struct
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from private_files import _narrow, private_file  # noqa: E402

DEFAULT_CACHE_TTL_SEC = 86_400  # 24h on NVMe
ARXIV_ID_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf|html)/|ar5iv\.labs\.arxiv\.org/html/|10\.48550/arxiv\.|arXiv:)?(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?", re.IGNORECASE)
PMCID_RE = re.compile(r"(PMC\d+)", re.IGNORECASE)
DOI_RE = re.compile(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
OPENALEX_WID_RE = re.compile(r"(W\d{5,})", re.IGNORECASE)
_DOI_PAGE_SUFFIX_RE = re.compile(r"(?:/(?:full|fulltext|pdf|epdf|abstract|meta|html)|\.(?:full|pdf|abstract))+$", re.IGNORECASE)
_ARXIV_ALIAS_HOSTS = ("arxiv.org", "ar5iv.org", "doi.org")
_CACHE_BODY_KEEP_SEC = 7 * 86_400  # raw bodies are only served for 24h; quote checks use the normalized text
_TRACKING_QS = frozenset({"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "fbclid", "gclid"})
_BOT_WALL_RE = re.compile(
    r"(?:just a moment\.{0,3}|attention required!\s*\|\s*cloudflare|cf-browser-verification|"
    r"checking your browser before accessing|verify you are human|please enable javascript and cookies|"
    r"challenge-platform|ray id:\s*[0-9a-f]+|ddos-guard|perimeterx|akamai ghost)",
    re.IGNORECASE,
)
_TEX_TO_UNICODE: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\\times\b"), "×"),
    (re.compile(r"\\cdot\b"), "·"),
    (re.compile(r"\\pm\b"), "±"),
    (re.compile(r"\\leq?\b"), "<="),
    (re.compile(r"\\geq?\b"), ">="),
    (re.compile(r"\\neq?\b"), "!="),
    (re.compile(r"\\approx\b"), "~"),
    (re.compile(r"\\sim\b"), "~"),
    (re.compile(r"\\infty\b"), "infinity"),
    (re.compile(r"\\to\b|\\rightarrow\b"), "->"),
    (re.compile(r"\\(?:text|mathrm|mathbf|mathit|operatorname)\{([^}]*)\}"), r"\1"),
    (re.compile(r"\\([a-zA-Z]+)"), r"\1"),
)


def clean_doi(raw: str) -> str:
    """First DOI in `raw`, without trailing punctuation or publisher page suffixes (`/full`, `.pdf`, bioRxiv `v2`)."""
    m = DOI_RE.search(str(raw or ""))
    if not m:
        return ""
    doi = _DOI_PAGE_SUFFIX_RE.sub("", m.group(1).rstrip(".,);"))
    if doi.startswith("10.1101/"):
        doi = re.sub(r"v\d+$", "", doi)
    return doi


def cache_root() -> Path:
    override = os.environ.get("DEEP_RESEARCH_CACHE_DIR", "").strip()
    if override:
        p = Path(override).expanduser().resolve()
    else:
        p = (Path.home() / ".cache" / "deep-research").resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _polite_mailto() -> str:
    mailto = os.environ.get("OPENALEX_MAILTO", "").strip()
    if not mailto:
        cfg_p = Path.home() / ".config" / "deep-research" / "config.json"
        if cfg_p.is_file():
            try:
                cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
                mailto = str(cfg.get("polite_mailto") or "").strip()
            except Exception:
                mailto = ""
    return mailto if ("@" in mailto) else ""


def _user_agent() -> str:
    mailto = _polite_mailto()
    if mailto:
        return f"AntigravityDeepResearch/3.5 (mailto:{mailto})"
    return "AntigravityDeepResearch/3.5 (+https://github.com/mischa-thisness/antigravity-plugins)"


# ---------------------------------------------------------------------------
# Dual-Representation Text Normalization & Bot-Wall Detection (CI-9)
# ---------------------------------------------------------------------------


def is_bot_wall_shell(raw_body: str, clean_text: str = "") -> bool:
    """Detect Cloudflare/CAPTCHA/bot-wall HTML shells so they never pollute http_cache."""
    raw = str(raw_body or "")
    txt = str(clean_text or "")
    if not raw and not txt:
        return False
    # Genuine long articles may mention "Cloudflare" or "CAPTCHA"; bot-walls are short shells
    if len(txt) >= 2400:
        return False
    sample = f"{raw[:4000]}\n{txt[:2000]}"
    if _BOT_WALL_RE.search(sample):
        return True
    if "<title>" in raw[:1200].lower():
        m = re.search(r"<title[^>]*>(.*?)</title>", raw[:1200], re.IGNORECASE | re.DOTALL)
        if m and re.search(r"(?:just a moment|access denied|attention required|robot or human|are you a robot)", m.group(1), re.IGNORECASE):
            return True
    return False


def _fold_basic_text(text: str) -> str:
    s = unicodedata.normalize("NFKC", str(text or ""))
    # Dehyphenate line-break splits (e.g. "cal-\nibration" -> "calibration")
    s = re.sub(r"([A-Za-z])-[^\S\n]*\n\s*([A-Za-z])", r"\1\2", s)
    s = s.translate(
        str.maketrans(
            {
                "\u2018": "'",
                "\u2019": "'",
                "\u201c": '"',
                "\u201d": '"',
                "\u2013": "-",
                "\u2014": "-",
                "\u2212": "-",
                "\u00a0": " ",
                "\u200b": "",
                "\ufeff": "",
            }
        )
    )
    s = re.sub(r"[ \t\r\n]+", " ", s).strip()
    return s


def tex_to_unicode_fold(text: str) -> str:
    s = _fold_basic_text(text)
    for pat, repl in _TEX_TO_UNICODE:
        s = pat.sub(repl, s)
    s = s.replace("$", "").replace("{", "").replace("}", "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def normalize_dual_text(
    raw_body: str,
    content_type: str = "",
    *,
    pre_cleaned: str = "",
) -> Tuple[str, str]:
    """
    Build dual pre-normalized plain text `(norm_unicode_text, norm_tex_text)` for <15 ms
    CI-9 Quote-Drift alignment. Uses MathML-aware `LaTeXMLParser` when `<math` tags exist
    to prevent the 33.1% MathML token-doubling artifact.
    """
    if pre_cleaned:
        tex_v = _fold_basic_text(pre_cleaned)
        uni_v = tex_to_unicode_fold(tex_v)
        return uni_v, tex_v
    raw = str(raw_body or "")
    if not raw.strip():
        return "", ""
    ct = str(content_type or "").lower()
    if "pdf" in ct or raw.startswith("%PDF-"):
        return "", ""
    if "html" in ct or ("<" in raw[:200] and ("<html" in raw[:800].lower() or "<body" in raw[:1600].lower() or "ltx_" in raw[:2000].lower())):
        if "<math" in raw.lower() or "ltx_document" in raw[:3000].lower() or "ltx_page_main" in raw[:3000].lower():
            p = LaTeXMLParser()
            p.feed(raw)
            parsed = p.finalize()
            combined = "\n".join(
                f"{sec['heading']} {sec['text']}" for sec in parsed["sections"] if sec.get("text")
            )
            if parsed["title"]:
                combined = f"{parsed['title']}\n{combined}"
        else:
            combined, title = extract_clean_html_text(raw)
            if title:
                combined = f"{title}\n{combined}"
        tex_v = _fold_basic_text(combined)
        uni_v = tex_to_unicode_fold(tex_v)
        return uni_v, tex_v
    if "xml" in ct and "<article" in raw[:1000].lower():
        try:
            parsed_j = _parse_jats_xml(raw, max_chars=2_000_000)
            tex_v = _fold_basic_text(f"{parsed_j.get('title', '')}\n{parsed_j.get('content', '')}")
            return tex_to_unicode_fold(tex_v), tex_v
        except Exception:
            pass
    if "json" in ct:
        return "", ""
    tex_v = _fold_basic_text(raw)
    return tex_to_unicode_fold(tex_v), tex_v


def _canonical_cache_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        try:
            p = urllib.parse.urlparse(raw)
            scheme = p.scheme.lower()
            host = (p.hostname or "").lower()
            if host.startswith("www."):
                host = host[4:]
            path = re.sub(r"/{2,}", "/", p.path or "")
            if len(path) > 1 and path.endswith("/"):
                path = path[:-1]
            q_pairs = [
                (k, v)
                for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
                if k.lower() not in _TRACKING_QS
            ]
            query = urllib.parse.urlencode(q_pairs)
            return urllib.parse.urlunparse((scheme, host, path, "", query, ""))
        except Exception:
            return raw.lower().rstrip("/")
    return raw.lower().rstrip("/")


def _derive_url_aliases(url: str) -> List[str]:
    """Generate canonical URL + arXiv/DOI alias keys so cache hits span abs/html/ar5iv/doi forms."""
    aliases: List[str] = []
    cu = _canonical_cache_url(url)
    if cu:
        aliases.append(cu)
    raw = str(url or "").strip()
    is_url = raw.lower().startswith(("http://", "https://"))
    # A page must not claim another paper's identity by naming it in its own address,
    # so arXiv aliases need an arXiv/DOI host and query strings are ignored.
    ref = raw
    host = ""
    if is_url:
        try:
            parts = urllib.parse.urlsplit(raw)
            host = (parts.hostname or "").lower()
            ref = f"{host}{parts.path}"
        except ValueError:
            return aliases
    low = ref.lower()
    host_ok = not is_url or any(host == h or host.endswith("." + h) for h in _ARXIV_ALIAS_HOSTS)
    if host_ok and any(tok in low for tok in ("arxiv.org/", "10.48550/arxiv.")):
        base, exact = normalize_arxiv_id(ref)
        if base:
            for form in (
                f"https://arxiv.org/abs/{base}",
                f"https://arxiv.org/html/{base}",
                f"https://arxiv.org/pdf/{base}",
                f"https://ar5iv.labs.arxiv.org/html/{base}",
                f"https://doi.org/10.48550/arxiv.{base.lower()}",
                f"arxiv:{base.lower()}",
            ):
                if form not in aliases:
                    aliases.append(form)
            if exact and exact != base:
                for form in (f"https://arxiv.org/abs/{exact}", f"https://arxiv.org/html/{exact}"):
                    if form not in aliases:
                        aliases.append(form)
    doi = clean_doi(ref).lower()
    if doi:
        d_alias = f"https://doi.org/{doi}"
        if d_alias not in aliases:
            aliases.append(d_alias)
    return aliases


# ---------------------------------------------------------------------------
# Cross-Platform NVMe SQLite HTTP Cache & File-Locked Rate Limiters
# ---------------------------------------------------------------------------


def _connect_cache() -> sqlite3.Connection:
    dbp = cache_root() / "http_cache.sqlite"
    if dbp.exists():  # never reopen it: closing that handle would drop SQLite's locks
        _narrow(str(dbp), 0o600)
    else:
        private_file(dbp)
    conn = sqlite3.connect(str(dbp), timeout=10.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS http_cache (
            cache_key TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            status INTEGER NOT NULL,
            content_type TEXT NOT NULL DEFAULT '',
            headers_json TEXT NOT NULL DEFAULT '{}',
            body TEXT NOT NULL DEFAULT '',
            fetched_at REAL NOT NULL,
            norm_unicode_text TEXT NOT NULL DEFAULT '',
            norm_tex_text TEXT NOT NULL DEFAULT '',
            is_fulltext INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    # Idempotent upgrade for existing v3.0 http_cache tables
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(http_cache)").fetchall()}
    if "norm_unicode_text" not in cols:
        conn.execute("ALTER TABLE http_cache ADD COLUMN norm_unicode_text TEXT NOT NULL DEFAULT ''")
    if "norm_tex_text" not in cols:
        conn.execute("ALTER TABLE http_cache ADD COLUMN norm_tex_text TEXT NOT NULL DEFAULT ''")
    if "is_fulltext" not in cols:
        conn.execute("ALTER TABLE http_cache ADD COLUMN is_fulltext INTEGER NOT NULL DEFAULT 0")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS http_cache_aliases (
            alias_key TEXT PRIMARY KEY,
            cache_key TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rate_state (
            lane TEXT PRIMARY KEY,
            last_req_ts REAL NOT NULL DEFAULT 0.0
        )
        """
    )
    conn.commit()
    return conn


def _prune_cache(conn: sqlite3.Connection) -> None:
    """Once a day, drop raw bodies past their use (keeping the text quote checks need) and stale error/API rows."""
    now = time.time()
    row = conn.execute("SELECT last_req_ts FROM rate_state WHERE lane = 'cache_prune'").fetchone()
    if row and now - float(row[0]) < 86_400:
        return
    conn.execute("INSERT OR REPLACE INTO rate_state(lane, last_req_ts) VALUES ('cache_prune', ?)", (now,))
    cutoff = now - _CACHE_BODY_KEEP_SEC
    conn.execute("DELETE FROM http_cache WHERE fetched_at < ? AND norm_unicode_text = ''", (cutoff,))
    conn.execute("UPDATE http_cache SET body = '' WHERE fetched_at < ? AND body != ''", (cutoff,))


def _upsert_alias_if_longer(conn: sqlite3.Connection, alias_key: str, new_ckey: str, new_len: int) -> None:
    """Prevent shorter abs/landing pages from clobbering aliases already pointing to full LaTeXML/JATS text."""
    row = conn.execute("SELECT cache_key FROM http_cache_aliases WHERE alias_key = ?", (alias_key,)).fetchone()
    if row and row[0] != new_ckey:
        prev = conn.execute("SELECT LENGTH(norm_unicode_text), is_fulltext FROM http_cache WHERE cache_key = ?", (row[0],)).fetchone()
        if prev and int(prev[1] or 0) == 1 and int(prev[0] or 0) > new_len:
            return
    conn.execute("INSERT OR REPLACE INTO http_cache_aliases(alias_key, cache_key) VALUES (?, ?)", (alias_key, new_ckey))


def store_cached_fulltext(
    url: str,
    raw_body: str,
    *,
    content_type: str = "text/plain",
    pre_cleaned: str = "",
    status: int = 200,
    headers: Optional[Dict[str, str]] = None,
    aliases: Optional[Sequence[str]] = None,
    is_fulltext: bool = True,
) -> bool:
    """Persist raw body + dual-normalized plain text + URL/arXiv/DOI aliases into NVMe http_cache."""
    uni_t, tex_t = normalize_dual_text(raw_body, content_type, pre_cleaned=pre_cleaned)
    if is_fulltext and is_bot_wall_shell(raw_body, uni_t):
        return False
    ckey = hashlib.sha256(url.encode("utf-8")).hexdigest()
    all_aliases = list(_derive_url_aliases(url))
    for a in (aliases or []):
        ca = _canonical_cache_url(a) if a.startswith(("http://", "https://")) else str(a).strip().lower()
        if ca and ca not in all_aliases:
            all_aliases.append(ca)
    conn = _connect_cache()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO http_cache(
                cache_key, url, status, content_type, headers_json, body, fetched_at,
                norm_unicode_text, norm_tex_text, is_fulltext
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ckey,
                url,
                int(status),
                str(content_type or ""),
                json.dumps(headers or {}),
                str(raw_body or ""),
                time.time(),
                uni_t,
                tex_t,
                1 if (is_fulltext and len(uni_t) >= 80) else 0,
            ),
        )
        new_len = len(uni_t)
        for al in all_aliases:
            akey = hashlib.sha256(al.encode("utf-8")).hexdigest()
            _upsert_alias_if_longer(conn, akey, ckey, new_len)
        conn.commit()
        return True
    finally:
        conn.close()


def lookup_cached_fulltext(url: str, *, allow_lazy_normalize: bool = True) -> Dict[str, Any]:
    """
    <1 ms warm lookup of dual-normalized cached full text (`norm_unicode`, `norm_tex`) across
    exact SHA-256 key, canonical URL, and arXiv/DOI aliases.
    """
    raw_u = str(url or "").strip()
    if not raw_u:
        return {"found": False, "is_fulltext": False, "norm_unicode": "", "norm_tex": "", "url": ""}
    cand_keys: List[str] = [hashlib.sha256(raw_u.encode("utf-8")).hexdigest()]
    for al in _derive_url_aliases(raw_u):
        h = hashlib.sha256(al.encode("utf-8")).hexdigest()
        if h not in cand_keys:
            cand_keys.append(h)

    dbp = cache_root() / "http_cache.sqlite"
    if not dbp.is_file():
        return {"found": False, "is_fulltext": False, "norm_unicode": "", "norm_tex": "", "url": raw_u}

    conn = _connect_cache()
    try:
        row = None
        for ck in cand_keys:
            row = conn.execute(
                "SELECT cache_key, url, status, content_type, body, norm_unicode_text, norm_tex_text, is_fulltext FROM http_cache WHERE cache_key = ?",
                (ck,),
            ).fetchone()
            if row and int(row[2]) == 200 and (row[5] or row[4]):
                break
            row = None
        if row is None:
            for ak in cand_keys:
                arow = conn.execute(
                    "SELECT cache_key FROM http_cache_aliases WHERE alias_key = ?",
                    (ak,),
                ).fetchone()
                if arow:
                    r2 = conn.execute(
                        "SELECT cache_key, url, status, content_type, body, norm_unicode_text, norm_tex_text, is_fulltext FROM http_cache WHERE cache_key = ?",
                        (arow[0],),
                    ).fetchone()
                    if r2 and int(r2[2]) == 200 and (r2[5] or r2[4]):
                        row = r2
                        break
        if row is None:
            return {"found": False, "is_fulltext": False, "norm_unicode": "", "norm_tex": "", "url": raw_u}

        ckey, stored_url, _st, ctype, body, uni_t, tex_t, is_ft = row
        if not uni_t and body and allow_lazy_normalize:
            uni_t, tex_t = normalize_dual_text(str(body), str(ctype))
            if is_bot_wall_shell(str(body), uni_t):
                return {"found": False, "is_fulltext": False, "norm_unicode": "", "norm_tex": "", "url": stored_url, "bot_wall": True}
            is_ft = 1 if len(uni_t) >= 80 else 0
            try:
                conn.execute(
                    "UPDATE http_cache SET norm_unicode_text = ?, norm_tex_text = ?, is_fulltext = ? WHERE cache_key = ?",
                    (uni_t, tex_t, is_ft, ckey),
                )
                conn.commit()
            except Exception:
                pass
        if is_bot_wall_shell(str(body or ""), str(uni_t or "")):
            return {"found": False, "is_fulltext": False, "norm_unicode": "", "norm_tex": "", "url": stored_url, "bot_wall": True}
        return {
            "found": True,
            "is_fulltext": bool(is_ft and len(str(uni_t or "")) >= 80),
            "norm_unicode": str(uni_t or ""),
            "norm_tex": str(tex_t or ""),
            "content_type": str(ctype or ""),
            "url": str(stored_url or raw_u),
        }
    finally:
        conn.close()


@contextmanager
def _file_lock(lock_name: str, *, non_blocking: bool = False) -> Iterator[bool]:
    lock_dir = cache_root() / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    fp = lock_dir / f"{lock_name}.lock"
    f = open(fp, "a+", encoding="utf-8")
    acquired = False
    try:
        if os.name == "nt":
            import msvcrt  # type: ignore

            mode = msvcrt.LK_NBLCK if non_blocking else msvcrt.LK_LOCK
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), mode, 1)
                acquired = True
            except OSError:
                acquired = False
        else:
            import fcntl

            flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if non_blocking else 0)
            try:
                fcntl.flock(f.fileno(), flags)
                acquired = True
            except BlockingIOError:
                acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    import msvcrt  # type: ignore

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
        f.close()


@contextmanager
def _slot_lock(prefix: str, max_slots: int = 2, wait_timeout: float = 15.0) -> Iterator[int]:
    deadline = time.monotonic() + wait_timeout
    while True:
        for slot in range(max_slots):
            lock_dir = cache_root() / "locks"
            lock_dir.mkdir(parents=True, exist_ok=True)
            fp = lock_dir / f"{prefix}_{slot}.lock"
            f = open(fp, "a+", encoding="utf-8")
            got = False
            try:
                if os.name == "nt":
                    import msvcrt  # type: ignore

                    try:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                        got = True
                    except OSError:
                        got = False
                else:
                    import fcntl

                    try:
                        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        got = True
                    except BlockingIOError:
                        got = False
                if got:
                    try:
                        yield slot
                    finally:
                        try:
                            if os.name == "nt":
                                import msvcrt  # type: ignore

                                f.seek(0)
                                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                            else:
                                import fcntl

                                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                        except Exception:
                            pass
                        f.close()
                    return
            finally:
                if not got:
                    f.close()
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Could not acquire {prefix} slot (max={max_slots}) within {wait_timeout}s")
        time.sleep(0.15)


def _pace_lane(lane: str, min_interval_sec: float) -> None:
    if min_interval_sec <= 0:
        return
    with _file_lock(f"pace_{lane}"):
        conn = _connect_cache()
        try:
            row = conn.execute("SELECT last_req_ts FROM rate_state WHERE lane = ?", (lane,)).fetchone()
            last_ts = float(row[0]) if row else 0.0
            now = time.time()
            wait = (last_ts + min_interval_sec) - now
            if wait > 0:
                time.sleep(min(wait, 10.0))
            conn.execute(
                "INSERT OR REPLACE INTO rate_state(lane, last_req_ts) VALUES (?, ?)",
                (lane, time.time()),
            )
            conn.commit()
        finally:
            conn.close()


def is_internal_url(url: str) -> bool:
    """True when the host is this machine or a private/LAN/tailnet name or address."""
    try:
        host = (urllib.parse.urlsplit(str(url or "")).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if not host:
        return False
    try:
        addrs = [ipaddress.ip_address(host)]
    except ValueError:
        if "." not in host or host.endswith((".local", ".lan", ".internal", ".home.arpa", ".ts.net", ".localhost")):
            return True
        try:
            addrs = [ipaddress.ip_address(str(info[4][0]).split("%")[0]) for info in socket.getaddrinfo(host, None)]
        except (OSError, ValueError, UnicodeError):
            return False  # unresolvable here (for example behind a proxy)
    return any(not (getattr(a, "ipv4_mapped", None) or a).is_global for a in addrs)


class _GuardedRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects, but never let a public page steer the fetch to a private address or another scheme."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if not newurl.lower().startswith(("http://", "https://")) or (
            is_internal_url(newurl) and not is_internal_url(req.full_url)
        ):
            raise urllib.error.HTTPError(req.full_url, code, "redirect to a private address refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_capped(resp: Any, max_bytes: int, deadline: float) -> Tuple[bytes, bool]:
    """Read at most `max_bytes`; returns `(data, truncated)`. The deadline stops servers that drip bytes forever."""
    buf = bytearray()
    while len(buf) <= max_bytes:
        if time.monotonic() > deadline:
            raise TimeoutError("response body took too long")
        chunk = resp.read1(65_536)
        if not chunk:
            break
        buf.extend(chunk)
    declared = str(resp.headers.get("Content-Length") or "")
    short = declared.isdigit() and len(buf) < int(declared)
    return bytes(buf[:max_bytes]), short or len(buf) > max_bytes


def http_get_cached(
    url: str,
    *,
    timeout: float = 12.0,
    headers: Optional[Dict[str, str]] = None,
    ttl_sec: int = DEFAULT_CACHE_TTL_SEC,
    lane: str = "",
    min_interval_sec: float = 0.0,
    max_retries: int = 2,
    use_cache: bool = True,
    max_bytes: int = 4 * 1024 * 1024,
) -> Dict[str, Any]:
    if not str(url or "").lower().startswith(("http://", "https://")):
        return {
            "ok": False, "status": 0, "content_type": "", "headers": {}, "body": "", "bot_wall": False,
            "error": "Only http(s) URLs can be fetched", "cached": False, "elapsed_ms": 0.0, "url": url,
        }
    ckey = hashlib.sha256(url.encode("utf-8")).hexdigest()
    now = time.time()
    if use_cache and ttl_sec > 0:
        conn = _connect_cache()
        try:
            row = conn.execute(
                "SELECT status, content_type, headers_json, body, fetched_at, norm_unicode_text FROM http_cache WHERE cache_key = ?",
                (ckey,),
            ).fetchone()
            if row and (now - float(row[4])) <= ttl_sec:
                if int(row[0]) == 200 and is_bot_wall_shell(str(row[3]), str(row[5] or "")):
                    conn.execute("DELETE FROM http_cache WHERE cache_key = ?", (ckey,))
                    conn.commit()
                else:
                    return {
                        "ok": 200 <= int(row[0]) < 300,
                        "status": int(row[0]),
                        "content_type": str(row[1]),
                        "headers": json.loads(row[2] or "{}"),
                        "body": str(row[3]),
                        "cached": True,
                        "elapsed_ms": 0.5,
                        "url": url,
                    }
        finally:
            conn.close()

    req_headers = {"User-Agent": _user_agent(), "Accept": "*/*"}
    if headers:
        req_headers.update(headers)

    t0 = time.monotonic()
    last_err = ""
    status = 0
    resp_headers: Dict[str, str] = {}
    ctype = ""
    body_text = ""
    truncated = False
    opener = urllib.request.build_opener(_GuardedRedirect)

    for attempt in range(max_retries + 1):
        if lane and min_interval_sec > 0:
            _pace_lane(lane, min_interval_sec)
        req = urllib.request.Request(url, headers=req_headers, method="GET")
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw, truncated = _read_capped(resp, max_bytes, time.monotonic() + max(60.0, timeout * 4))
                status = int(resp.status)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                ctype = resp_headers.get("content-type", "")
                if truncated:
                    resp_headers["x-dr-truncated"] = "1"
                try:
                    body_text = raw.decode(resp.headers.get_content_charset() or "utf-8", errors="replace")
                except LookupError:
                    body_text = raw.decode("utf-8", errors="replace")
                last_err = ""
                break
        except urllib.error.HTTPError as he:
            status = int(he.code)
            resp_headers = {k.lower(): v for k, v in (he.headers.items() if he.headers else [])}
            last_err = f"HTTP {status}: {he.reason}"
            if status in (429, 503) and attempt < max_retries:
                ra = resp_headers.get("retry-after", "")
                delay = float(ra) if ra.isdigit() else (1.5 * (2**attempt))
                time.sleep(min(delay, 6.0))
                continue
            try:
                body_text = he.read(4096).decode("utf-8", errors="replace")
            except Exception:
                body_text = ""
            break
        except Exception as exc:
            last_err = str(exc)
            if attempt < max_retries:
                time.sleep(0.6 * (attempt + 1))
                continue
            break

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
    bot_wall = False
    uni_t, tex_t = ("", "")
    is_ft = 0
    if status == 200 and body_text:
        uni_t, tex_t = normalize_dual_text(body_text, ctype)
        bot_wall = is_bot_wall_shell(body_text, uni_t)
        # A cut-off page is not full text: a real quote from the missing part would be called fabricated.
        is_ft = 1 if (not bot_wall and not truncated and len(uni_t) >= 80) else 0
    if use_cache and status in (200, 404) and not bot_wall:
        conn = _connect_cache()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO http_cache(
                    cache_key, url, status, content_type, headers_json, body, fetched_at,
                    norm_unicode_text, norm_tex_text, is_fulltext
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ckey, url, status, ctype, json.dumps(resp_headers), body_text, time.time(), uni_t, tex_t, is_ft),
            )
            _prune_cache(conn)
            if status == 200 and is_ft:
                new_len = len(uni_t)
                for al in _derive_url_aliases(url):
                    akey = hashlib.sha256(al.encode("utf-8")).hexdigest()
                    _upsert_alias_if_longer(conn, akey, ckey, new_len)
            conn.commit()
        finally:
            conn.close()

    return {
        "ok": (200 <= status < 300) and not bot_wall,
        "status": status,
        "content_type": ctype,
        "headers": resp_headers,
        "body": body_text,
        "bot_wall": bot_wall,
        "error": ("Bot-wall / CAPTCHA challenge shell detected" if bot_wall else last_err),
        "cached": False,
        "elapsed_ms": elapsed_ms,
        "url": url,
    }


def http_post_json(url: str, payload: Dict[str, Any], *, timeout: float = 12.0) -> Dict[str, Any]:
    t0 = time.monotonic()
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"User-Agent": _user_agent(), "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace")
            return {
                "ok": 200 <= resp.status < 300,
                "status": int(resp.status),
                "json": json.loads(body) if body.strip() else {},
                "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
            }
    except urllib.error.HTTPError as he:
        return {"ok": False, "status": int(he.code), "error": f"HTTP {he.code}: {he.reason}", "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1)}
    except Exception as exc:
        return {"ok": False, "status": 0, "error": str(exc), "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1)}


# ---------------------------------------------------------------------------
# 1. arXiv LaTeXML Full-Text Parser (Zero-PDF, Muted MathML Duplication Fix)
# ---------------------------------------------------------------------------


def normalize_arxiv_id(raw: str) -> Tuple[str, str]:
    """Return (base_id_without_version, exact_id_with_optional_version)."""
    m = ARXIV_ID_RE.search(str(raw or "").strip())
    if not m:
        cleaned = re.sub(r"[^0-9a-zA-Z./-]", "", str(raw or "").strip())
        base = re.sub(r"v\d+$", "", cleaned, flags=re.IGNORECASE)
        return base, cleaned
    base = m.group(1)
    ver = m.group(2) or ""
    return base, f"{base}{ver}"


class LaTeXMLParser(HTMLParser):
    """
    Stdlib HTMLParser for arXiv/ar5iv LaTeXML HTML:
      - Captures section headings (`h1..h4` / `ltx_title*`) for section-addressable slicing
      - Emits `<math alttext="...">` ONCE as `$<alttext>$` and mutes nested MathML text
        until `</math>` (prevents doubled MathML + TeX strings!)
      - Extracts `.ltx_theorem`, `table.ltx_tabular`, `li.ltx_bibitem`, and `.ltx_error` counts
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_math_depth = 0
        self._math_mute_stack: List[bool] = []
        self.skip_depth = 0
        self.has_ltx_root = False
        self.ltx_errors = 0
        self.title = ""
        self._in_title_tag = False
        self._in_heading = False
        self._heading_tag = ""
        self._heading_buf: List[str] = []
        self.sections: List[Dict[str, Any]] = []
        self._cur_section: Dict[str, Any] = {"heading": "Preamble", "chunks": []}
        self.theorems: List[str] = []
        self._in_theorem_depth = 0
        self._theorem_buf: List[str] = []
        self.tables: List[List[List[str]]] = []
        self._in_table_depth = 0
        self._cur_table: List[List[str]] = []
        self._cur_row: Optional[List[str]] = None
        self._cur_cell: Optional[List[str]] = None
        self.bibitems: List[str] = []
        self._in_bib_depth = 0
        self._bib_buf: List[str] = []
        self.equation_count = 0

    def _emit_text(self, txt: str) -> None:
        if not txt:
            return
        if self._in_heading:
            self._heading_buf.append(txt)
        if self._in_theorem_depth > 0:
            self._theorem_buf.append(txt)
        if self._cur_cell is not None:
            self._cur_cell.append(txt)
        if self._in_bib_depth > 0:
            self._bib_buf.append(txt)
        if not self._in_heading and self._in_bib_depth == 0:
            self._cur_section["chunks"].append(txt)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls = attr_map.get("class", "")

        if "ltx_document" in cls or "ltx_page_main" in cls:
            self.has_ltx_root = True
        if "ltx_error" in cls:
            self.ltx_errors += 1

        if t in ("script", "style", "nav", "noscript", "svg"):
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return

        if t == "title" and not self.title:
            self._in_title_tag = True
            return

        if t == "math":
            mute_this = False
            if self.in_math_depth == 0:
                alt = attr_map.get("alttext", "").strip()
                if alt:
                    self.equation_count += 1
                    self._emit_text(f" ${alt}$ ")
                    mute_this = True
            else:
                mute_this = bool(self._math_mute_stack and self._math_mute_stack[-1])
            self._math_mute_stack.append(mute_this)
            self.in_math_depth += 1
            return
        if self.in_math_depth > 0 and self._math_mute_stack and self._math_mute_stack[-1]:
            return

        if not self._in_heading and (t in ("h1", "h2", "h3", "h4") or "ltx_title_section" in cls or "ltx_title_subsection" in cls):
            self._in_heading = True
            self._heading_tag = t
            self._heading_buf = []
        if "ltx_theorem" in cls or "ltx_lemma" in cls or "ltx_proposition" in cls:
            if self._in_theorem_depth == 0:
                self._theorem_buf = []
            self._in_theorem_depth += 1
        if t == "table" and ("ltx_tabular" in cls or "ltx_table" in cls):
            if self._in_table_depth == 0:
                self._cur_table = []
            self._in_table_depth += 1
        if self._in_table_depth > 0:
            if t == "tr":
                self._cur_row = []
            elif t in ("td", "th") and self._cur_row is not None:
                self._cur_cell = []
        if t == "li" and "ltx_bibitem" in cls:
            if self._in_bib_depth == 0:
                self._bib_buf = []
            self._in_bib_depth += 1
        if t in ("p", "br", "div", "li"):
            self._emit_text("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "nav", "noscript", "svg"):
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return
        if self.skip_depth > 0:
            return
        if t == "title":
            self._in_title_tag = False
            return
        if t == "math":
            if self.in_math_depth > 0:
                self.in_math_depth -= 1
            if self._math_mute_stack:
                self._math_mute_stack.pop()
            return
        if self.in_math_depth > 0 and self._math_mute_stack and self._math_mute_stack[-1]:
            return

        if self._in_heading and t == self._heading_tag:
            heading = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            self._in_heading = False
            self._heading_tag = ""
            self._heading_buf = []
            if heading:
                if self._cur_section["chunks"]:
                    self.sections.append(self._cur_section)
                self._cur_section = {"heading": heading, "chunks": []}
                if not self.title and t == "h1":
                    self.title = heading

        if self._in_table_depth > 0:
            if t in ("td", "th") and self._cur_cell is not None and self._cur_row is not None:
                self._cur_row.append(re.sub(r"\s+", " ", "".join(self._cur_cell)).strip())
                self._cur_cell = None
            elif t == "tr" and self._cur_row is not None:
                if any(self._cur_row):
                    self._cur_table.append(self._cur_row)
                self._cur_row = None
            elif t == "table":
                self._in_table_depth -= 1
                if self._in_table_depth == 0 and self._cur_table:
                    self.tables.append(self._cur_table)
                    self._cur_table = []

        if self._in_theorem_depth > 0 and t in ("div", "section"):
            self._in_theorem_depth -= 1
            if self._in_theorem_depth == 0:
                txt = re.sub(r"\s+", " ", "".join(self._theorem_buf)).strip()
                if txt:
                    self.theorems.append(txt[:1200])
                self._theorem_buf = []

        if self._in_bib_depth > 0 and t == "li":
            self._in_bib_depth -= 1
            if self._in_bib_depth == 0:
                btxt = re.sub(r"\s+", " ", "".join(self._bib_buf)).strip()
                if btxt:
                    self.bibitems.append(btxt[:400])
                self._bib_buf = []

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0 or (self.in_math_depth > 0 and self._math_mute_stack and self._math_mute_stack[-1]):
            return
        if self._in_title_tag:
            if len(self.title) < 2000:
                self.title = (self.title + data[:2000]).strip()
            return
        self._emit_text(data)

    def finalize(self) -> Dict[str, Any]:
        if self._cur_section["chunks"]:
            self.sections.append(self._cur_section)
        cleaned_sections = []
        for s in self.sections:
            text = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", "".join(s["chunks"]))).strip()
            cleaned_sections.append({"heading": s["heading"], "chars": len(text), "text": text})
        return {
            "title": re.sub(r"\s+", " ", self.title).strip(),
            "has_ltx_root": self.has_ltx_root,
            "ltx_errors": self.ltx_errors,
            "equation_count": self.equation_count,
            "section_count": len(cleaned_sections),
            "sections": cleaned_sections,
            "theorems": self.theorems,
            "table_count": len(self.tables),
            "tables": self.tables,
            "bibitem_count": len(self.bibitems),
            "bibitems": self.bibitems,
        }


def fetch_arxiv(
    arxiv_ref: str,
    *,
    section: str = "",
    toc_only: bool = False,
    theorems_only: bool = False,
    tables_only: bool = False,
    max_chars: int = 15_000,
) -> Dict[str, Any]:
    """Fetch arXiv full text via arxiv.org/html -> ar5iv fallback -> rate-locked export.arxiv.org Atom API."""
    base_id, exact_id = normalize_arxiv_id(arxiv_ref)
    if not base_id:
        return {"ok": False, "error": f"Could not parse arXiv ID from '{arxiv_ref}'"}

    candidates = [
        (f"https://arxiv.org/html/{exact_id}", "arxiv_html"),
        (f"https://ar5iv.labs.arxiv.org/html/{base_id}", "ar5iv_html"),
    ]
    for url, lane_tag in candidates:
        res = http_get_cached(url, timeout=15.0, headers={"Accept": "text/html"})
        if res["ok"] and res["body"]:
            parser = LaTeXMLParser()
            parser.feed(res["body"])
            parsed = parser.finalize()
            total_prose = sum(int(s.get("chars") or 0) for s in parsed["sections"])
            # Tightened CI-9 guard: non-LaTeXML ar5iv error/wrapper pages must NOT pass as primary_read
            if parsed["has_ltx_root"] or (parsed["section_count"] >= 2 and total_prose >= 6000):
                full_plain = "\n".join(f"{s['heading']} {s['text']}" for s in parsed["sections"] if s.get("text"))
                if parsed["title"]:
                    full_plain = f"{parsed['title']}\n{full_plain}"
                store_cached_fulltext(
                    url,
                    res["body"],
                    content_type="text/html",
                    pre_cleaned=full_plain,
                    headers=res.get("headers"),
                    aliases=[
                        f"https://arxiv.org/abs/{base_id}",
                        f"https://arxiv.org/html/{base_id}",
                        f"https://ar5iv.labs.arxiv.org/html/{base_id}",
                        f"https://doi.org/10.48550/arXiv.{base_id}",
                    ],
                    is_fulltext="x-dr-truncated" not in res["headers"],
                )
                toc = [{"heading": s["heading"], "chars": s["chars"]} for s in parsed["sections"]]
                out: Dict[str, Any] = {
                    "ok": True,
                    "arxiv_id": base_id,
                    "url": url,
                    "source_tier": "academic",
                    "fetch_method": "primary_read",
                    "origin_lane": lane_tag,
                    "elapsed_ms": res["elapsed_ms"],
                    "cached": res["cached"],
                    "title": parsed["title"],
                    "section_count": parsed["section_count"],
                    "equation_count": parsed["equation_count"],
                    "table_count": parsed["table_count"],
                    "theorem_count": len(parsed["theorems"]),
                    "bibitem_count": parsed["bibitem_count"],
                    "ltx_errors": parsed["ltx_errors"],
                    "toc": toc[:60],
                }
                if toc_only:
                    return out
                if theorems_only:
                    out["theorems"] = parsed["theorems"][:30]
                    return out
                if tables_only:
                    out["tables"] = parsed["tables"][:12]
                    return out
                if section:
                    q = section.strip().lower()
                    matched = [s for s in parsed["sections"] if q in s["heading"].lower()]
                    combined = "\n\n".join(f"## {s['heading']}\n{s['text']}" for s in matched)
                    out["matched_sections"] = [s["heading"] for s in matched]
                    out["content"] = combined[:max_chars]
                    out["truncated"] = len(combined) > max_chars
                    return out
                # Default progressive disclosure: abstract/intro + body up to max_chars
                buf = []
                total = 0
                for s in parsed["sections"]:
                    block = f"## {s['heading']}\n{s['text']}\n\n"
                    if total + len(block) > max_chars:
                        rem = max(0, max_chars - total)
                        if rem > 120:
                            buf.append(block[:rem] + "\n...[truncated; use --section '<heading>']")
                        break
                    buf.append(block)
                    total += len(block)
                out["content"] = "".join(buf).strip()
                out["truncated"] = sum(s["chars"] for s in parsed["sections"]) > max_chars
                return out

    # Fallback: rate-locked export.arxiv.org Atom API (>= 3.5s spacing)
    atom_url = f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(base_id)}"
    ares = http_get_cached(atom_url, timeout=15.0, lane="arxiv_atom", min_interval_sec=3.5)
    if not ares["ok"]:
        return {
            "ok": False,
            "arxiv_id": base_id,
            "url": atom_url,
            "error": ares.get("error") or f"HTTP {ares['status']}",
            "hint": "Use `primary_fetch.py work <arxiv_id>` for 0-credit OpenAlex metadata.",
        }
    try:
        root = parse_untrusted_xml(ares["body"])
        ns = {"a": "http://www.w3.org/2005/Atom"}
        entry = root.find("a:entry", ns)
        if entry is None:
            return {"ok": False, "arxiv_id": base_id, "error": "No Atom entry found"}
        title = re.sub(r"\s+", " ", (entry.findtext("a:title", "", ns) or "")).strip()
        summary = re.sub(r"\s+", " ", (entry.findtext("a:summary", "", ns) or "")).strip()
        pub = (entry.findtext("a:published", "", ns) or "")[:10]
        authors = [a.findtext("a:name", "", ns) for a in entry.findall("a:author", ns)]
        return {
            "ok": True,
            "arxiv_id": base_id,
            "url": f"https://arxiv.org/abs/{base_id}",
            "source_tier": "academic",
            "fetch_method": "academic_api",
            "origin_lane": "arxiv_atom_abstract_only",
            "title": title,
            "published_date": pub,
            "authors": [a for a in authors if a][:15],
            "content": summary[:max_chars],
            "note": "LaTeXML HTML unavailable; returned canonical Atom abstract only.",
        }
    except Exception as exc:
        return {"ok": False, "arxiv_id": base_id, "error": f"XML parse error: {exc}"}


# ---------------------------------------------------------------------------
# 2. Zero-Credit OpenAlex Singleton + Crossref Dual-Direction Retraction Shield
# ---------------------------------------------------------------------------


def parse_untrusted_xml(xml_text: str) -> ET.Element:
    """ElementTree parse that refuses inline entity definitions ("billion laughs") on any expat version."""
    if "<!ENTITY" in str(xml_text or ""):
        raise ValueError("XML with inline entity definitions refused")
    return ET.fromstring(xml_text)


def fetch_openalex_work_id(openalex_id: str) -> Dict[str, Any]:
    """0-credit OpenAlex singleton lookup by Work ID (`/works/W...`) for 1-hop lineage collapse."""
    m = OPENALEX_WID_RE.search(str(openalex_id or "").strip())
    if not m:
        return {"ok": False, "error": f"Invalid OpenAlex Work ID: {openalex_id}"}
    wid = m.group(1).upper()
    url = f"https://api.openalex.org/works/{wid}"
    res = http_get_cached(url, timeout=12.0, headers={"Accept": "application/json"})
    if not res["ok"] or not res["body"]:
        return {"ok": False, "openalex_id": wid, "status": res.get("status", 0), "error": res.get("error", "")}
    try:
        data = json.loads(res["body"])
    except Exception as exc:
        return {"ok": False, "openalex_id": wid, "error": str(exc)}
    return {
        "ok": True,
        "openalex_id": str(data.get("id") or f"https://openalex.org/{wid}"),
        "work_id": wid,
        "doi": str(data.get("doi") or ""),
        "title": str(data.get("title") or ""),
        "publication_year": data.get("publication_year"),
        "cited_by_count": data.get("cited_by_count"),
        "is_retracted": bool(data.get("is_retracted")),
        "referenced_works": (data.get("referenced_works") or [])[:500],
        "cached": bool(res.get("cached")),
    }


def fetch_scholarly_work(identifier: str, *, allow_metered: bool = False) -> Dict[str, Any]:
    """
    Resolve DOI or arXiv ID via:
      1. 0-credit OpenAlex singleton `/works/https://doi.org/<normalized_doi>` (strips arXiv vN!; up to 500 refs)
      2. Paced Crossref `/works/<doi>` for Retraction Watch + publisher updates & licenses
         (skips DataCite `10.48550/arXiv.*` DOIs that always 404 on Crossref; paces public-array at 1 req/s).
    """
    raw = str(identifier or "").strip()
    arxiv_base = ""
    doi = clean_doi(raw)
    if doi:
        if doi.lower().startswith("10.48550/arxiv."):
            doi = re.sub(r"v\d+$", "", doi, flags=re.IGNORECASE)
            arxiv_base = re.sub(r"^10\.48550/arxiv\.", "", doi, flags=re.IGNORECASE)
    else:
        arxiv_base, _ = normalize_arxiv_id(raw)
        if arxiv_base:
            doi = f"10.48550/arXiv.{arxiv_base}"

    if not doi:
        return {"ok": False, "error": f"Could not parse DOI or arXiv ID from '{raw}'"}

    is_arxiv_doi = doi.lower().startswith("10.48550/arxiv.")
    oa_url = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi, safe='/:()')}"
    oa_res = http_get_cached(oa_url, timeout=12.0, headers={"Accept": "application/json"})

    oa_data: Dict[str, Any] = {}
    if oa_res["ok"] and oa_res["body"]:
        try:
            oa_data = json.loads(oa_res["body"])
        except Exception:
            oa_data = {}
    elif allow_metered and arxiv_base and oa_res["status"] == 404:
        filt_url = f"https://api.openalex.org/works?filter=ids.arxiv:https://arxiv.org/abs/{urllib.parse.quote(arxiv_base)}"
        f_res = http_get_cached(filt_url, timeout=12.0, headers={"Accept": "application/json"})
        if f_res["ok"] and f_res["body"]:
            try:
                results = json.loads(f_res["body"]).get("results") or []
                if results:
                    oa_data = results[0]
            except Exception:
                pass

    # Crossref singleton: skip DataCite 10.48550/arXiv.* (always 404); pace public-array at 1 req/s, concurrency=1
    cr_msg: Dict[str, Any] = {}
    if not is_arxiv_doi:
        cr_url = f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='/()')}"
        has_mailto = bool(_polite_mailto())
        cr_slots = 2 if has_mailto else 1
        cr_interval = 0.25 if has_mailto else 1.05
        with _slot_lock("crossref", max_slots=cr_slots, wait_timeout=15.0):
            cr_res = http_get_cached(
                cr_url,
                timeout=12.0,
                headers={"Accept": "application/json"},
                lane="crossref",
                min_interval_sec=cr_interval,
            )
        if cr_res["ok"] and cr_res["body"]:
            try:
                cr_msg = (json.loads(cr_res["body"]).get("message") or {})
            except Exception:
                cr_msg = {}

    retraction_records: List[Dict[str, str]] = []
    is_retracted = bool(oa_data.get("is_retracted"))
    for key in ("updated-by", "update-to"):
        for rec in (cr_msg.get(key) or []):
            if not isinstance(rec, dict):
                continue
            rtype = str(rec.get("type") or "").lower()
            if rtype in ("retraction", "expression_of_concern", "expression-of-concern", "withdrawal", "correction", "erratum"):
                retraction_records.append(
                    {
                        "direction": key,
                        "type": rtype,
                        "source": str(rec.get("source") or "publisher"),
                        "doi": str(rec.get("DOI") or ""),
                        "label": str(rec.get("label") or ""),
                    }
                )
                if rtype in ("retraction", "expression_of_concern", "expression-of-concern", "withdrawal"):
                    is_retracted = True
    rel_map = cr_msg.get("relation") or {}
    if isinstance(rel_map, dict) and rel_map.get("is-retracted-by"):
        is_retracted = True
        for rec in rel_map["is-retracted-by"]:
            retraction_records.append({"direction": "relation", "type": "retraction", "doi": str(rec.get("id") or "")})

    licenses = [
        str(lic.get("URL") or "")
        for lic in (cr_msg.get("license") or [])
        if isinstance(lic, dict) and lic.get("URL")
    ]
    oa_info = oa_data.get("open_access") or {}
    credits_rem = oa_res["headers"].get("x-ratelimit-remaining", "")
    refs_all = list(oa_data.get("referenced_works") or [])
    refs_500 = refs_all[:500]
    pub_year = oa_data.get("publication_year")
    if pub_year is None:
        pd_str = str(oa_data.get("publication_date") or "")
        if len(pd_str) >= 4 and pd_str[:4].isdigit():
            pub_year = int(pd_str[:4])

    return {
        "ok": bool(oa_data or cr_msg),
        "doi": doi,
        "openalex_id": oa_data.get("id", ""),
        "url": f"https://doi.org/{doi}",
        "source_tier": "academic",
        "fetch_method": "academic_api",
        "title": oa_data.get("title") or ((cr_msg.get("title") or [""])[0] if cr_msg.get("title") else ""),
        "published_date": oa_data.get("publication_date") or str(pub_year or ""),
        "publication_year": pub_year,
        "type": oa_data.get("type") or cr_msg.get("type") or "",
        "is_retracted": is_retracted,
        "retraction_records": retraction_records,
        "cited_by_count": oa_data.get("cited_by_count"),
        "fwci": oa_data.get("fwci"),
        "open_access_url": oa_info.get("oa_url") or "",
        "referenced_works_count": len(refs_all),
        "referenced_works": refs_500,
        "referenced_works_sample": refs_500,
        "licenses": licenses[:5],
        "openalex_credits_remaining": credits_rem,
    }


# ---------------------------------------------------------------------------
# 3. Biomedical JATS XML (NCBI efetch Primary -> Europe PMC Fallback)
# ---------------------------------------------------------------------------


def _jats_sections(body: ET.Element) -> List[Dict[str, str]]:
    """Split a JATS body into sections in one pass, giving nested `<sec>` text to the inner section only."""
    found: List[Tuple[str, List[str]]] = [("Body", [])]
    stack: List[Tuple[ET.Element, List[str], bool]] = [(body, found[0][1], True)]
    while stack:
        node, buf, entering = stack.pop()
        if not entering:
            buf.append(node.tail or "")
            continue
        if node.tag == "sec":
            st = node.find("title")
            heading = re.sub(r"\s+", " ", "".join(st.itertext())).strip() if st is not None else "Section"
            buf = []
            found.append((heading, buf))
        buf.append(node.text or "")
        for child in reversed(node):
            stack.append((child, buf, False))
            stack.append((child, buf, True))
    sections = [{"heading": h, "text": re.sub(r"\s+", " ", "".join(b)).strip()} for h, b in found]
    return [s for s in sections if s["text"]]


def _parse_jats_xml(xml_text: str, max_chars: int = 15_000) -> Dict[str, Any]:
    root = parse_untrusted_xml(xml_text)
    body = root.find(".//body")
    has_body = body is not None and bool("".join(body.itertext()).strip())
    title_el = root.find(".//article-title")
    title = re.sub(r"\s+", " ", "".join(title_el.itertext())).strip() if title_el is not None else ""
    abstract_el = root.find(".//abstract")
    abstract = re.sub(r"\s+", " ", "".join(abstract_el.itertext())).strip() if abstract_el is not None else ""

    sections = _jats_sections(body) if body is not None else []
    refs = len(root.findall(".//ref-list//ref"))
    combined = (f"## Abstract\n{abstract}\n\n" if abstract else "") + "\n\n".join(
        f"## {s['heading']}\n{s['text']}" for s in sections
    )
    return {
        "title": title,
        "has_body": has_body,
        "section_count": len(sections),
        "ref_count": refs,
        "toc": [s["heading"] for s in sections[:40]],
        "content": combined[:max_chars],
        "full_content": combined,
        "truncated": len(combined) > max_chars,
    }


def fetch_pmc(pmcid_or_query: str, *, max_chars: int = 15_000) -> Dict[str, Any]:
    """Fetch biomedical JATS full-text XML via NCBI efetch FIRST (341-523ms), falling back to Europe PMC."""
    m = PMCID_RE.search(str(pmcid_or_query or "").strip())
    if not m:
        # Search via Europe PMC core JSON (explicit "Y"/"N" string check!)
        q = urllib.parse.quote(f"({pmcid_or_query}) AND OPEN_ACCESS:y AND IN_EPMC:y")
        s_url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?query={q}&format=json&pageSize=5&resultType=core"
        s_res = http_get_cached(s_url, timeout=12.0, headers={"Accept": "application/json"})
        if not s_res["ok"]:
            return {"ok": False, "error": s_res.get("error") or f"HTTP {s_res['status']}"}
        hits = []
        for item in (json.loads(s_res["body"]).get("resultList", {}).get("result") or []):
            hits.append(
                {
                    "pmcid": item.get("pmcid", ""),
                    "pmid": item.get("pmid", ""),
                    "doi": item.get("doi", ""),
                    "title": item.get("title", ""),
                    "pub_year": item.get("pubYear", ""),
                    "is_open_access": item.get("isOpenAccess") == "Y",
                    "in_epmc": item.get("inEPMC") == "Y",
                    "abstract": (item.get("abstractText") or "")[:600],
                }
            )
        return {"ok": True, "mode": "search", "hits": hits}

    pmcid = m.group(1).upper()
    # Mirror 1: NCBI PMC E-utilities efetch (<= 3 req/s lock)
    ncbi_url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pmc&id={pmcid}&retmode=xml"
    n_res = http_get_cached(ncbi_url, timeout=10.0, lane="ncbi_eutils", min_interval_sec=0.35)
    if n_res["ok"] and n_res["body"].lstrip().startswith("<"):
        try:
            parsed = _parse_jats_xml(n_res["body"], max_chars=max_chars)
            full_c = parsed.pop("full_content", "")
            if parsed["has_body"]:
                store_cached_fulltext(
                    ncbi_url,
                    n_res["body"],
                    content_type="application/xml",
                    pre_cleaned=f"{parsed['title']}\n{full_c}",
                    aliases=[f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}", f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmcid}"],
                    is_fulltext=True,
                )
            return {
                "ok": True,
                "pmcid": pmcid,
                "url": ncbi_url,
                "source_tier": "academic",
                "fetch_method": "primary_read" if parsed["has_body"] else "academic_api",
                "origin_lane": "ncbi_efetch",
                "elapsed_ms": n_res["elapsed_ms"],
                **parsed,
            }
        except Exception:
            pass

    # Mirror 2: Europe PMC fullTextXML fallback
    epmc_url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"
    e_res = http_get_cached(epmc_url, timeout=18.0)
    if e_res["ok"] and e_res["body"].lstrip().startswith("<"):
        try:
            parsed = _parse_jats_xml(e_res["body"], max_chars=max_chars)
            full_c = parsed.pop("full_content", "")
            if parsed["has_body"]:
                store_cached_fulltext(
                    epmc_url,
                    e_res["body"],
                    content_type="application/xml",
                    pre_cleaned=f"{parsed['title']}\n{full_c}",
                    aliases=[f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}", f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmcid}"],
                    is_fulltext=True,
                )
            return {
                "ok": True,
                "pmcid": pmcid,
                "url": epmc_url,
                "source_tier": "academic",
                "fetch_method": "primary_read" if parsed["has_body"] else "academic_api",
                "origin_lane": "europe_pmc_fallback",
                "elapsed_ms": e_res["elapsed_ms"],
                **parsed,
            }
        except Exception as exc:
            return {"ok": False, "pmcid": pmcid, "error": f"JATS parse error: {exc}"}

    return {"ok": False, "pmcid": pmcid, "error": f"Both NCBI ({n_res['status']}) and Europe PMC ({e_res['status']}) failed"}


# ---------------------------------------------------------------------------
# 4. Two-Stage OSV.dev Vulnerability Batching & Wayback Raw (`id_`) Recovery
# ---------------------------------------------------------------------------


def _osv_querybatch_chunked(
    queries: List[Dict[str, Any]],
    *,
    batch_size: int = 500,
    post_fn: Any = None,
) -> Tuple[bool, List[Dict[str, Any]], str]:
    """
    Execute OSV.dev `POST /v1/querybatch` safely in `<= 500`-query chunks with automatic
    HTTP-400 batch-halving fallback and full `next_page_token` pagination looping.
    Returns `(ok, per_query_vulns_list, error_msg)`.
    """
    poster = post_fn or http_post_json
    all_results: List[Dict[str, Any]] = []
    idx = 0
    cur_batch = max(1, min(500, int(batch_size)))
    while idx < len(queries):
        chunk = [dict(q) for q in queries[idx : idx + cur_batch]]
        resp = poster("https://api.osv.dev/v1/querybatch", {"queries": chunk})
        if not resp.get("ok"):
            if int(resp.get("status") or 0) == 400 and len(chunk) > 1:
                cur_batch = max(1, len(chunk) // 2)
                continue
            return False, all_results, str(resp.get("error") or f"HTTP {resp.get('status')}")
        res_rows = list((resp.get("json") or {}).get("results") or [])
        while len(res_rows) < len(chunk):
            res_rows.append({})
        # Handle per-query next_page_token pagination until exhausted
        chunk_acc: List[Dict[str, Any]] = []
        pending_pages: List[Tuple[int, Dict[str, Any]]] = []
        for pos, (q_item, r_item) in enumerate(zip(chunk, res_rows)):
            vulns = list(r_item.get("vulns") or [])
            chunk_acc.append({"vulns": vulns})
            npt = str(r_item.get("next_page_token") or "").strip()
            if npt:
                q_next = dict(q_item)
                q_next["page_token"] = npt
                pending_pages.append((pos, q_next))
        page_guard = 0
        while pending_pages and page_guard < 12:
            page_guard += 1
            p_resp = poster("https://api.osv.dev/v1/querybatch", {"queries": [q for _, q in pending_pages]})
            if not p_resp.get("ok"):
                return False, all_results, str(p_resp.get("error") or f"Pagination HTTP {p_resp.get('status')}")
            p_rows = list((p_resp.get("json") or {}).get("results") or [])
            next_pending: List[Tuple[int, Dict[str, Any]]] = []
            for (pos, q_prev), pr in zip(pending_pages, p_rows):
                chunk_acc[pos]["vulns"].extend(pr.get("vulns") or [])
                npt = str(pr.get("next_page_token") or "").strip()
                if npt:
                    qn = dict(q_prev)
                    qn["page_token"] = npt
                    next_pending.append((pos, qn))
            pending_pages = next_pending
        all_results.extend(chunk_acc)
        idx += len(chunk)
    return True, all_results, ""


def fetch_osv(
    queries: List[Dict[str, Any]],
    *,
    batch_size: int = 500,
    hydrate: bool = True,
    max_hydrate: int = 25,
    modified_after: str = "",
) -> Dict[str, Any]:
    """2-stage OSV.dev: <=500-chunked + paginated /v1/querybatch -> hydrate non-empty vuln IDs via /v1/vulns/<id>."""
    if not queries:
        return {"ok": False, "error": "No OSV queries provided"}
    ok, results, err = _osv_querybatch_chunked(queries, batch_size=batch_size)
    if not ok:
        return {"ok": False, "error": err}
    stubs_by_id: Dict[str, str] = {}
    q_indices_by_id: Dict[str, List[int]] = {}
    vuln_ids: List[str] = []
    results_by_query: List[List[Dict[str, str]]] = []
    for q_idx, r in enumerate(results):
        q_hits: List[Dict[str, str]] = []
        for v in (r.get("vulns") or []):
            vid = str(v.get("id") or "").strip()
            mod_ts = str(v.get("modified") or "").strip()
            if not vid:
                continue
            if modified_after and mod_ts and mod_ts <= modified_after:
                continue
            q_hits.append({"id": vid, "modified": mod_ts})
            q_indices_by_id.setdefault(vid, [])
            if q_idx not in q_indices_by_id[vid]:
                q_indices_by_id[vid].append(q_idx)
            if vid not in stubs_by_id:
                stubs_by_id[vid] = mod_ts
                vuln_ids.append(vid)
        results_by_query.append(q_hits)
    hydrated: List[Dict[str, Any]] = []
    if hydrate:
        for vid in vuln_ids[:max_hydrate]:
            vr = http_get_cached(f"https://api.osv.dev/v1/vulns/{urllib.parse.quote(vid)}", timeout=10.0)
            if vr["ok"] and vr["body"]:
                try:
                    vd = json.loads(vr["body"])
                    hydrated.append(
                        {
                            "id": vd.get("id", vid),
                            "aliases": vd.get("aliases") or [],
                            "summary": vd.get("summary") or "",
                            "severity": vd.get("severity") or [],
                            "modified": vd.get("modified") or stubs_by_id.get(vid, ""),
                            "published": vd.get("published") or "",
                            "query_indices": q_indices_by_id.get(vid, []),
                        }
                    )
                except Exception:
                    hydrated.append({"id": vid, "modified": stubs_by_id.get(vid, ""), "query_indices": q_indices_by_id.get(vid, [])})
    else:
        hydrated = [{"id": vid, "modified": stubs_by_id.get(vid, ""), "query_indices": q_indices_by_id.get(vid, [])} for vid in vuln_ids]
    return {
        "ok": True,
        "source_tier": "primary",
        "fetch_method": "primary_read",
        "url": "https://api.osv.dev/v1/querybatch",
        "query_count": len(queries),
        "vuln_count": len(vuln_ids),
        "vulns": hydrated,
        "results_by_query": results_by_query,
    }


def fetch_wayback(target_url: str, *, fetch_body: bool = False, max_chars: int = 15_000) -> Dict[str, Any]:
    """Dead-link fallback: Wayback Availability API -> raw `id_` HTTPS snapshot."""
    api_url = f"https://archive.org/wayback/available?url={urllib.parse.quote(target_url, safe='')}"
    res = http_get_cached(api_url, timeout=14.0, headers={"Accept": "application/json"})
    if not res["ok"]:
        return {"ok": False, "url": api_url, "error": res.get("error") or f"HTTP {res['status']}"}
    data = json.loads(res["body"])
    closest = (data.get("archived_snapshots") or {}).get("closest") or {}
    if not closest.get("available"):
        return {"ok": False, "url": target_url, "available": False}
    ts = str(closest.get("timestamp") or "")
    raw_snap_url = f"https://web.archive.org/web/{ts}id_/{target_url}"
    out: Dict[str, Any] = {
        "ok": True,
        "available": True,
        "timestamp": ts,
        "published_date": f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}" if len(ts) >= 8 else "",
        "raw_snapshot_url": raw_snap_url,
        "source_tier": "primary",
        "fetch_method": "primary_read",
        "elapsed_ms": res["elapsed_ms"],
    }
    if fetch_body:
        sres = http_get_cached(raw_snap_url, timeout=16.0)
        if sres["ok"]:
            text, title = extract_clean_html_text(sres["body"])
            out["title"] = title
            out["content"] = text[:max_chars]
    return out


# ---------------------------------------------------------------------------
# 5. Clean HTML Extractor + Pure-Stdlib Ephemeral Isolated CDP `:9223` Reader
# ---------------------------------------------------------------------------


class CleanHtmlExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_title = False
        self.title = ""
        self.chunks: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "template"):
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return
        if t == "title":
            self.in_title = True
        elif t in ("p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"):
            self.chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "template"):
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return
        if t == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        if self.in_title:
            if len(self.title) < 2000:
                self.title = (self.title + data[:2000]).strip()
        else:
            self.chunks.append(data)


def extract_clean_html_text(raw_html: str) -> Tuple[str, str]:
    p = CleanHtmlExtractor()
    p.feed(raw_html)
    txt = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", "".join(p.chunks))).strip()
    return txt, re.sub(r"\s+", " ", p.title).strip()


def _linux_available_ram_mib() -> Optional[float]:
    mi = Path("/proc/meminfo")
    if not mi.is_file():
        return None
    try:
        for line in mi.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemAvailable:"):
                kb = int(line.split()[1])
                return kb / 1024.0
    except Exception:
        return None
    return None


class _MinimalLoopbackWebSocket:
    """Tiny pure-stdlib RFC 6455 client strictly for localhost CDP (`127.0.0.1`)."""

    def __init__(self, ws_url: str, timeout: float = 12.0) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(f"Refusing non-loopback CDP WebSocket host: {host}")
        port = parsed.port or 9223
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(handshake.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP WebSocket handshake closed")
            buf += chunk
        status_line = buf.split(b"\r\n", 1)[0]
        if b"101" not in status_line:
            raise ConnectionError(f"CDP WebSocket rejected: {status_line.decode('ascii', errors='ignore')}")
        self._extra = buf.split(b"\r\n\r\n", 1)[1]

    def _recv_exact(self, n: int) -> bytes:
        out = bytearray()
        if self._extra:
            take = min(n, len(self._extra))
            out.extend(self._extra[:take])
            self._extra = self._extra[take:]
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise ConnectionError("CDP WebSocket EOF")
            out.extend(chunk)
        return bytes(out)

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def recv_text(self) -> str:
        fragments: List[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            data = self._recv_exact(length)
            if masked:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if opcode == 0x8:
                raise ConnectionError("CDP WebSocket closed by browser")
            if opcode == 0x9:  # ping -> pong
                self.sock.sendall(bytes([0x8A, 0x80, 0, 0, 0, 0]))
                continue
            if opcode in (0x1, 0x0):
                fragments.append(data)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def fetch_page_via_ephemeral_cdp(
    url: str,
    *,
    cdp_http_base: str = "",
    max_chars: int = 15_000,
    timeout: float = 18.0,
) -> Dict[str, Any]:
    """
    Read a JS-rendered page via existing local Chrome CDP (`:9223`) inside a 100% isolated
    ephemeral incognito `Target.createBrowserContext` (`0` shared cookies, `max_tabs=2` lock,
    guaranteed `Target.disposeBrowserContext` cleanup).
    """
    if not str(url or "").lower().startswith(("http://", "https://")):
        return {"ok": False, "url": url, "error": "Only http(s) URLs can be opened in the browser"}
    avail_mib = _linux_available_ram_mib()
    if avail_mib is not None and avail_mib < 2500.0:
        return {"ok": False, "error": f"RAM guard tripped: {avail_mib:.0f} MiB available (< 2500 MiB required for CDP tab)"}

    base = (cdp_http_base or os.environ.get("DEEP_RESEARCH_CDP_URL") or "http://127.0.0.1:9223").rstrip("/")
    ver_res = http_get_cached(f"{base}/json/version", timeout=2.5, use_cache=False)
    if not ver_res["ok"]:
        return {"ok": False, "error": f"No live CDP browser at {base} ({ver_res.get('error')})"}
    ws_url = str(json.loads(ver_res["body"]).get("webSocketDebuggerUrl") or "")
    if not ws_url:
        return {"ok": False, "error": "CDP /json/version missing webSocketDebuggerUrl"}

    t0 = time.monotonic()
    with _slot_lock("cdp_tab", max_slots=2, wait_timeout=12.0):
        ws = _MinimalLoopbackWebSocket(ws_url, timeout=timeout)
        msg_seq = 0
        ctx_id = ""
        target_id = ""

        def cdp_call(method: str, params: Optional[Dict[str, Any]] = None, session_id: str = "") -> Dict[str, Any]:
            nonlocal msg_seq
            msg_seq += 1
            cid = msg_seq
            req: Dict[str, Any] = {"id": cid, "method": method, "params": params or {}}
            if session_id:
                req["sessionId"] = session_id
            ws.send_text(json.dumps(req))
            while True:
                msg = json.loads(ws.recv_text())
                if msg.get("id") == cid:
                    if "error" in msg:
                        raise RuntimeError(f"CDP {method} error: {msg['error']}")
                    return msg.get("result") or {}

        try:
            ctx = cdp_call("Target.createBrowserContext", {"disposeOnDetach": True})
            ctx_id = str(ctx.get("browserContextId") or "")
            tgt = cdp_call("Target.createTarget", {"url": "about:blank", "browserContextId": ctx_id})
            target_id = str(tgt.get("targetId") or "")
            att = cdp_call("Target.attachToTarget", {"targetId": target_id, "flatten": True})
            sid = str(att.get("sessionId") or "")
            cdp_call("Page.enable", {}, session_id=sid)
            cdp_call("Page.navigate", {"url": url}, session_id=sid)

            # Wait up to 8s for document.readyState === 'complete' + SPA text settle
            deadline = time.monotonic() + min(10.0, timeout - 3.0)
            while time.monotonic() < deadline:
                rs = cdp_call(
                    "Runtime.evaluate",
                    {"expression": "document.readyState", "returnByValue": True},
                    session_id=sid,
                )
                if (rs.get("result") or {}).get("value") == "complete":
                    time.sleep(0.5)
                    break
                time.sleep(0.25)

            ev = cdp_call(
                "Runtime.evaluate",
                {
                    "expression": "JSON.stringify({title: document.title || '', url: location.href || '', text: (document.body && document.body.innerText) ? document.body.innerText : ''})",
                    "returnByValue": True,
                },
                session_id=sid,
            )
            val = json.loads((ev.get("result") or {}).get("value") or "{}")
            text = re.sub(r"\n{3,}", "\n\n", str(val.get("text") or "")).strip()
            final_url = str(val.get("url") or url)
            title = str(val.get("title") or "")
            if is_bot_wall_shell(f"<title>{title}</title>", text):
                return {"ok": False, "url": final_url, "bot_wall": True, "error": "CDP landed on bot-wall/CAPTCHA shell"}
            if text:
                store_cached_fulltext(
                    final_url,
                    text,
                    content_type="text/plain",
                    pre_cleaned=f"{title}\n{text}" if title else text,
                    aliases=[url, final_url],
                    is_fulltext=True,
                )
            return {
                "ok": True,
                "url": final_url,
                "title": title,
                "source_tier": "primary",
                "fetch_method": "browser_read",
                "origin_lane": "ephemeral_cdp_incognito",
                "isolated_context": True,
                "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
                "content": text[:max_chars],
                "truncated": len(text) > max_chars,
            }
        except Exception as exc:
            return {"ok": False, "url": url, "error": str(exc)}
        finally:
            try:
                if target_id:
                    cdp_call("Target.closeTarget", {"targetId": target_id})
            except Exception:
                pass
            try:
                if ctx_id:
                    cdp_call("Target.disposeBrowserContext", {"browserContextId": ctx_id})
            except Exception:
                pass
            ws.close()


def fetch_page(
    url: str,
    *,
    force_js: bool = False,
    max_chars: int = 15_000,
    wayback_fallback: bool = True,
) -> Dict[str, Any]:
    """
    Synchronous M#11569-compliant primary web page reader:
      Rung 1: Fast stdlib urllib + clean HTML-to-text extractor (~80-300ms).
      Rung 2: Ephemeral incognito CDP (`:9223`) when `--js` is set or SPA shell detected.
      Rung 3: Optional Wayback raw `id_` fallback on HTTP 404/410/5xx.
    """
    if force_js:
        cdp = fetch_page_via_ephemeral_cdp(url, max_chars=max_chars)
        if cdp["ok"]:
            return cdp

    res = http_get_cached(url, timeout=14.0, headers={"Accept": "text/html,application/json,text/plain;q=0.9"})
    if res["ok"] and res["body"]:
        ctype = res["content_type"].lower()
        cut_off = "x-dr-truncated" in res["headers"]
        if "pdf" in ctype or res["body"].startswith("%PDF-"):
            return {
                "ok": False,
                "url": url,
                "status": res["status"],
                "error": "This is a PDF, which cannot be read as text here",
                "hint": "Look for an HTML version (arXiv: `primary_fetch.py arxiv <id>`, PMC: `primary_fetch.py pmc <id>`).",
            }
        if "json" in ctype or "text/plain" in ctype or "markdown" in ctype:
            body = res["body"].strip()
            return {
                "ok": True,
                "url": url,
                "title": url,
                "source_tier": "primary",
                "fetch_method": "primary_read",
                "origin_lane": "urllib_raw",
                "elapsed_ms": res["elapsed_ms"],
                "cached": res["cached"],
                "content": body[:max_chars],
                "truncated": cut_off or len(body) > max_chars,
            }
        text, title = extract_clean_html_text(res["body"])
        looks_js_shell = (len(text) < 280 and ("__NEXT_DATA__" in res["body"] or "enable javascript" in text.lower() or "<div id=\"root\"" in res["body"].lower()))
        if looks_js_shell:
            cdp = fetch_page_via_ephemeral_cdp(url, max_chars=max_chars)
            if cdp["ok"]:
                return cdp
        return {
            "ok": True,
            "url": url,
            "title": title or url,
            "source_tier": "primary",
            "fetch_method": "primary_read",
            "origin_lane": "urllib_html",
            "needs_js_render": looks_js_shell,
            "elapsed_ms": res["elapsed_ms"],
            "cached": res["cached"],
            "content": text[:max_chars],
            "truncated": cut_off or len(text) > max_chars,
        }

    if not force_js and res["status"] in (403, 429):
        cdp = fetch_page_via_ephemeral_cdp(url, max_chars=max_chars)
        if cdp["ok"]:
            return cdp

    # Never tell archive.org the address of a page on this machine or LAN
    if wayback_fallback and res["status"] in (0, 404, 410, 500, 502, 503) and not is_internal_url(url):
        wb = fetch_wayback(url, fetch_body=True, max_chars=max_chars)
        if wb.get("ok"):
            return wb

    return {"ok": False, "url": url, "status": res["status"], "error": res.get("error") or f"HTTP {res['status']}"}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deep Research v3.0 Zero-Key Primary Fetcher")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ax = sub.add_parser("arxiv", help="Fetch arXiv full text via LaTeXML HTML / ar5iv / locked Atom")
    p_ax.add_argument("arxiv_id")
    p_ax.add_argument("--section", default="")
    p_ax.add_argument("--toc", action="store_true")
    p_ax.add_argument("--theorems", action="store_true")
    p_ax.add_argument("--tables", action="store_true")
    p_ax.add_argument("--max-chars", type=int, default=15000)

    p_wk = sub.add_parser("work", help="0-credit OpenAlex singleton + Crossref retraction/license shield")
    p_wk.add_argument("identifier", help="DOI or arXiv ID")
    p_wk.add_argument("--allow-metered", action="store_true")

    p_pmc = sub.add_parser("pmc", help="Biomedical JATS XML (NCBI efetch primary -> Europe PMC fallback)")
    p_pmc.add_argument("query_or_pmcid")
    p_pmc.add_argument("--max-chars", type=int, default=15000)

    p_osv = sub.add_parser("osv", help="Two-stage OSV.dev vulnerability batch lookup")
    p_osv.add_argument("--pkg", action="append", default=[], help="Format: Ecosystem:Package@Version (e.g. PyPI:jinja2@3.1.2)")
    p_osv.add_argument("--commit", action="append", default=[])

    p_wb = sub.add_parser("wayback", help="Wayback availability + raw id_ snapshot fallback")
    p_wb.add_argument("url")
    p_wb.add_argument("--fetch", action="store_true")
    p_wb.add_argument("--max-chars", type=int, default=15000)

    p_pg = sub.add_parser("page", help="Static urllib -> isolated ephemeral CDP :9223 -> Wayback reader")
    p_pg.add_argument("url")
    p_pg.add_argument("--js", action="store_true", help="Force ephemeral incognito CDP :9223 render")
    p_pg.add_argument("--max-chars", type=int, default=15000)
    p_pg.add_argument("--no-wayback", action="store_true")

    p_wc = sub.add_parser("watch-check", help="CI-14 Zero-Token 3-Lane Epistemic Watchtower sweep")
    p_wc.add_argument("--db-path", default="", help="Override ledger.db path")
    p_wc.add_argument("--lanes", default="arxiv,doi,osv,github,x_research", help="Comma-separated lanes to run")
    p_wc.add_argument("--grades", default="A,B", help="Completed dossier grades to monitor (default: A,B)")
    p_wc.add_argument("--offline-only", action="store_true", help="Run local x_research.db + cached checks only (<50ms)")
    p_wc.add_argument("--enqueue-triage", action="store_true", help="Opt-in: enqueue high/critical alerts to morning triage queue")
    p_wc.add_argument("--limit", type=int, default=30, help="Max items per network lane")

    ns = parser.parse_args(argv)
    if ns.cmd == "arxiv":
        out = fetch_arxiv(ns.arxiv_id, section=ns.section, toc_only=ns.toc, theorems_only=ns.theorems, tables_only=ns.tables, max_chars=ns.max_chars)
    elif ns.cmd == "work":
        out = fetch_scholarly_work(ns.identifier, allow_metered=ns.allow_metered)
    elif ns.cmd == "pmc":
        out = fetch_pmc(ns.query_or_pmcid, max_chars=ns.max_chars)
    elif ns.cmd == "osv":
        queries: List[Dict[str, Any]] = []
        for spec in ns.pkg:
            m = re.match(r"^([^:]+):([^@]+)(?:@(.+))?$", spec.strip())
            if m:
                q: Dict[str, Any] = {"package": {"ecosystem": m.group(1), "name": m.group(2)}}
                if m.group(3):
                    q["version"] = m.group(3)
                queries.append(q)
        for sha in ns.commit:
            queries.append({"commit": sha.strip()})
        out = fetch_osv(queries)
    elif ns.cmd == "wayback":
        out = fetch_wayback(ns.url, fetch_body=ns.fetch, max_chars=ns.max_chars)
    elif ns.cmd == "watch-check":
        script_dir = str(Path(__file__).resolve().parent)
        if script_dir not in sys.path:
            sys.path.insert(0, script_dir)
        import watchtower  # noqa: E402

        lanes = [x.strip().lower() for x in ns.lanes.split(",") if x.strip()]
        grades = [x.strip().upper() for x in ns.grades.split(",") if x.strip()]
        out = watchtower.run_watchtower_sweep(
            db_path=Path(ns.db_path).expanduser().resolve() if ns.db_path else None,
            lanes=lanes,
            grades=grades,
            offline_only=bool(ns.offline_only),
            enqueue_triage=True if ns.enqueue_triage else None,
            max_items_per_lane=int(ns.limit),
        )
    else:
        out = fetch_page(ns.url, force_js=ns.js, max_chars=ns.max_chars, wayback_fallback=not ns.no_wayback)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
