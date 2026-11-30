#!/usr/bin/env python3
"""
Pulse Live News & Deep Intelligence MCP Server + SEP-1865 Newsroom MCP App.
Pure Python 3.9+ stdlib — zero API keys required out of the box.
"""
import argparse
import concurrent.futures
import gzip
import hashlib
import html
import ipaddress
import json
import os
import re
import socket
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Tuple

APP_URI = "ui://pulse/newsroom.html"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "2026-01-26"}
UA = "AntigravityPulse/1.0 (+local-first; cross-platform)"
DEFAULT_DATA_DIR = Path(
    os.environ.get("PULSE_DATA_DIR") or os.path.expanduser("~/.gemini/cortex")
)
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_MAX_RAW_BYTES = 1_500_000
_MAX_DECOMPRESSED_BYTES = 5_000_000

CHANNEL_FEEDS = {
    "ai": [
        ("Google News AI", "https://news.google.com/rss/search?q=%22artificial+intelligence%22+OR+LLM+OR+OpenAI+OR+DeepMind+OR+xAI+OR+Anthropic+when:1d&hl=en-US&gl=US&ceid=US:en"),
        ("ArXiv CS.AI", "https://export.arxiv.org/api/query?search_query=cat:cs.AI+OR+cat:cs.CL&sortBy=submittedDate&sortOrder=descending&max_results=10"),
        ("HN AI Signal", "HN_QUERY:AI OR LLM OR agent OR Gemini OR GPT OR Grok OR OpenClaw"),
    ],
    "tech": [
        ("Hacker News Frontpage", "HN_FRONTPAGE"),
        ("Google News Tech", "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=en-US&gl=US&ceid=US:en"),
        ("Lobsters", "https://lobste.rs/rss"),
    ],
    "world": [
        ("Google News Top", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"),
        ("Google News World", "https://news.google.com/rss/headlines/section/topic/WORLD?hl=en-US&gl=US&ceid=US:en"),
    ],
    "markets": [
        ("Google News Business", "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=en-US&gl=US&ceid=US:en"),
        ("HN Markets & Startups", "HN_QUERY:YC OR funding OR acquisition OR IPO OR semiconductor OR NVIDIA"),
    ],
    "science": [
        ("Google News Science", "https://news.google.com/rss/headlines/section/topic/SCIENCE?hl=en-US&gl=US&ceid=US:en"),
        ("ArXiv ML & Systems", "https://export.arxiv.org/api/query?search_query=cat:cs.LG+OR+cat:stat.ML&sortBy=submittedDate&sortOrder=descending&max_results=10"),
    ],
    "security": [
        ("Google News Cybersecurity", "https://news.google.com/rss/search?q=cybersecurity+OR+zero-day+OR+CVE+when:2d&hl=en-US&gl=US&ceid=US:en"),
        ("HN Security", "HN_QUERY:security OR vulnerability OR CVE OR exploit"),
    ],
}


def init_db(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(data_dir / "pulse.db"), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS watchlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic TEXT NOT NULL UNIQUE,
            window TEXT NOT NULL DEFAULT '1d',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS seen_items (
            fingerprint TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            topic TEXT NOT NULL DEFAULT '',
            seen_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """
    )
    if conn.execute("SELECT COUNT(*) FROM watchlist").fetchone()[0] == 0:
        for t in ("Frontier AI Agents & MCP", "Google DeepMind & Gemini", "xAI Grok & OpenAI & OpenClaw"):
            conn.execute("INSERT OR IGNORE INTO watchlist(topic, window) VALUES(?, '1d')", (t,))
    conn.execute("DELETE FROM seen_items WHERE seen_at < datetime('now', '-90 days')")
    conn.commit()
    return conn


def _is_global_public_ip(ip_obj: ipaddress._BaseAddress) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_global_public_ip(ip_obj.ipv4_mapped)
    if (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return False
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET:
        return False
    return True


def validate_public_url(url: str) -> Tuple[bool, str]:
    """Validate URL scheme (http/https only) and verify all resolved IPs are globally routable."""
    parsed = urllib.parse.urlparse((url or "").strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"Unsupported URL scheme '{scheme or 'empty'}' (only http/https permitted)."
    if parsed.username or parsed.password:
        return False, "URLs with embedded credentials are not permitted."
    host = parsed.hostname
    if not host:
        return False, "Missing hostname."
    host_l = host.lower().rstrip(".")
    if host_l in ("localhost", "localhost.localdomain") or host_l.endswith(".local") or host_l.endswith(".internal"):
        return False, f"Blocked local/internal hostname: {host}"

    # Check raw IP literals directly before DNS
    try:
        ip_lit = ipaddress.ip_address(host)
        if not _is_global_public_ip(ip_lit):
            return False, f"SSRF block: non-global IP literal {host}"
        return True, "ok"
    except ValueError:
        pass

    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        return False, f"Invalid URL port: {exc}"

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except Exception as exc:
        return False, f"DNS resolution failed for {host}: {exc}"
    if not infos:
        return False, f"DNS returned no addresses for {host}"

    for info in infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if not _is_global_public_ip(ip_obj):
            return False, f"SSRF block: {host} resolves to non-global IP {ip_str}"
    return True, "ok"


class _SafePublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        ok, reason = validate_public_url(resolved)
        if not ok:
            raise urllib.error.URLError(f"SSRF blocked redirect to {resolved}: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _decode_http_body(raw_bytes: bytes, content_encoding: str, charset: str) -> str:
    enc = (content_encoding or "").lower()
    data = raw_bytes
    if "gzip" in enc or data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)[:_MAX_DECOMPRESSED_BYTES]
        except Exception:
            pass
    elif "deflate" in enc:
        try:
            data = zlib.decompress(data)[:_MAX_DECOMPRESSED_BYTES]
        except Exception:
            try:
                data = zlib.decompress(data, -zlib.MAX_WBITS)[:_MAX_DECOMPRESSED_BYTES]
            except Exception:
                pass
    cs = (charset or "utf-8").strip()
    try:
        return data.decode(cs, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def http_get_public_text(url: str, timeout: float = 10.0) -> Tuple[str, str]:
    """Fetch a public HTTP/HTTPS URL with full SSRF + redirect validation, gzip, and charset decoding."""
    ok, reason = validate_public_url(url)
    if not ok:
        raise ValueError(reason)
    opener = urllib.request.build_opener(_SafePublicRedirectHandler())
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "gzip, deflate",
        },
    )
    with opener.open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        raw = resp.read(_MAX_RAW_BYTES)
        ce = resp.headers.get("Content-Encoding", "")
        charset = resp.headers.get_content_charset() or "utf-8"
        return final_url, _decode_http_body(raw, ce, charset)


def http_get(url: str, timeout: float = 7.0) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "gzip"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(_MAX_RAW_BYTES)
        ce = (resp.headers.get("Content-Encoding") or "").lower()
        if "gzip" in ce or raw[:2] == b"\x1f\x8b":
            try:
                return gzip.decompress(raw)[:_MAX_DECOMPRESSED_BYTES]
            except Exception:
                return raw
        return raw


def strip_tags(raw_html: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw_html or "")
    return re.sub(r"\s+", " ", html.unescape(txt)).strip()


def _normalize_title_key(title: str) -> str:
    return re.sub(r"[^\w]+", "", (title or "").lower())[:80]


def _normalize_url_key(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        p = urllib.parse.urlparse(raw)
        host = (p.hostname or "").lower().removeprefix("www.")
        path = p.path.rstrip("/")
        return f"{host}{path}" if host else raw.lower()
    except Exception:
        return raw.lower()


def validate_channel(channel: str) -> str:
    ch = (channel or "ai").strip().lower()
    if ch not in CHANNEL_FEEDS:
        valid = ", ".join(sorted(CHANNEL_FEEDS.keys()))
        raise ValueError(f"Unknown channel '{channel}'. Valid channels: {valid}")
    return ch


def parse_xml_feed(source_name: str, xml_bytes: bytes, max_items: int = 12) -> list:
    items = []
    root = ET.fromstring(xml_bytes)
    # RSS 2.0
    for it in root.findall(".//item")[:max_items]:
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        pub = (it.findtext("pubDate") or "").strip()
        src_el = it.find("source")
        outlet = (src_el.text.strip() if src_el is not None and src_el.text else source_name)
        desc = strip_tags(it.findtext("description") or "")[:280]
        if title:
            items.append({"title": title, "url": link, "source": outlet, "published": pub, "summary": desc})
    if items:
        return items
    # Atom (e.g., ArXiv)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("a:entry", ns)[:max_items]:
        title = re.sub(r"\s+", " ", (entry.findtext("a:title", "", ns) or "")).strip()
        pub = (entry.findtext("a:published", "", ns) or entry.findtext("a:updated", "", ns) or "").strip()
        summary = re.sub(r"\s+", " ", (entry.findtext("a:summary", "", ns) or "")).strip()[:320]
        link = ""
        for lk in entry.findall("a:link", ns):
            if lk.attrib.get("rel", "alternate") == "alternate":
                link = lk.attrib.get("href", "")
                break
        if not link:
            link = (entry.findtext("a:id", "", ns) or "").strip()
        if title:
            items.append({"title": title, "url": link, "source": source_name, "published": pub, "summary": summary})
    return items


def fetch_hn(spec: str, max_items: int = 12) -> list:
    if spec == "HN_FRONTPAGE":
        url = f"https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage={max_items}"
    else:
        q = urllib.parse.quote(spec.split(":", 1)[1])
        url = f"https://hn.algolia.com/api/v1/search_by_date?query={q}&tags=story&numericFilters=points%3E5&hitsPerPage={max_items}"
    data = json.loads(http_get(url).decode("utf-8", errors="replace"))
    out = []
    for h in data.get("hits", [])[:max_items]:
        oid = h.get("objectID", "")
        hn_url = f"https://news.ycombinator.com/item?id={oid}"
        out.append(
            {
                "title": h.get("title") or h.get("story_title") or "HN Item",
                "url": h.get("url") or hn_url,
                "discussion_url": hn_url,
                "source": f"Hacker News ({h.get('points', 0)} pts · {h.get('num_comments', 0)} comments)",
                "published": h.get("created_at", ""),
                "summary": f"HN discussion: {hn_url}",
            }
        )
    return out


def fetch_source(source_name: str, spec: str, max_items: int = 10) -> list:
    try:
        if spec.startswith("HN_"):
            return fetch_hn(spec, max_items=max_items)
        raw = http_get(spec)
        return parse_xml_feed(source_name, raw, max_items=max_items)
    except Exception as exc:
        return [{"title": f"[Feed unavailable: {source_name}]", "url": "", "source": source_name, "published": "", "summary": str(exc)}]


def fetch_channel(channel: str, per_source: int = 8) -> list:
    ch = validate_channel(channel)
    sources = CHANNEL_FEEDS[ch]
    merged = []
    seen_titles = set()
    seen_urls = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(sources)) as pool:
        futs = [pool.submit(fetch_source, name, spec, per_source) for name, spec in sources]
        for f in futs:
            for item in f.result():
                norm_title = _normalize_title_key(item.get("title", ""))
                norm_url = _normalize_url_key(item.get("url", ""))
                if not norm_title and not norm_url:
                    continue
                if (norm_title and norm_title in seen_titles) or (norm_url and norm_url in seen_urls):
                    continue
                if norm_title:
                    seen_titles.add(norm_title)
                if norm_url:
                    seen_urls.add(norm_url)
                merged.append(item)
    return merged


def search_topic_all(query: str, window: str = "1d", limit: int = 12) -> dict:
    q_enc = urllib.parse.quote(f"{query} when:{window}")
    gnews_url = f"https://news.google.com/rss/search?q={q_enc}&hl=en-US&gl=US&ceid=US:en"
    hn_stories_url = f"https://hn.algolia.com/api/v1/search_by_date?query={urllib.parse.quote(query)}&tags=story&hitsPerPage={min(limit, 10)}"
    hn_comments_url = f"https://hn.algolia.com/api/v1/search_by_date?query={urllib.parse.quote(query)}&tags=comment&hitsPerPage=6"
    arxiv_url = f"https://export.arxiv.org/api/query?search_query=all:{urllib.parse.quote(query)}&sortBy=submittedDate&sortOrder=descending&max_results=5"

    results = {"query": query, "window": window, "news": [], "hn_stories": [], "builder_sentiment": [], "papers": []}

    def _gnews():
        return parse_xml_feed("Google News", http_get(gnews_url), max_items=limit)

    def _hns():
        data = json.loads(http_get(hn_stories_url).decode("utf-8", errors="replace"))
        return [
            {
                "title": h.get("title"),
                "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                "points": h.get("points", 0),
                "comments": h.get("num_comments", 0),
                "published": h.get("created_at", ""),
            }
            for h in data.get("hits", [])
        ]

    def _hnc():
        data = json.loads(http_get(hn_comments_url).decode("utf-8", errors="replace"))
        return [
            {
                "author": h.get("author"),
                "story": h.get("story_title"),
                "excerpt": strip_tags(h.get("comment_text") or "")[:280],
                "published": h.get("created_at", ""),
            }
            for h in data.get("hits", [])
        ]

    def _arxiv():
        return parse_xml_feed("ArXiv", http_get(arxiv_url), max_items=5)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        fg, fhs, fhc, fa = pool.submit(_gnews), pool.submit(_hns), pool.submit(_hnc), pool.submit(_arxiv)
        for key, fut in (("news", fg), ("hn_stories", fhs), ("builder_sentiment", fhc), ("papers", fa)):
            try:
                results[key] = fut.result()
            except Exception:
                results[key] = []
    return results


class CleanArticleParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "footer", "nav", "aside"}
    STRUCTURAL_SKIP = {"footer", "nav", "aside"}
    CONTENT_RESET = {"main", "article"}
    RCDATA_CONTENT_ELEMENTS = ()

    def __init__(self):
        super().__init__()
        self.skip_stack: List[str] = []
        self.chunks: List[str] = []
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "body":
            # Guard against unclosed <title> or header skip tags leaking into <body>
            self.in_title = False
            self.skip_stack.clear()
            return
        if t in self.CONTENT_RESET and self.skip_stack and all(s in self.STRUCTURAL_SKIP for s in self.skip_stack):
            # Guard against unclosed <nav>/<aside>/<footer> before <main> or <article>
            self.skip_stack.clear()
        if t in self.SKIP:
            self.skip_stack.append(t)
        elif t == "title":
            self.in_title = True
        elif t in {"p", "h1", "h2", "h3", "li", "br", "article", "section"} and not self.skip_stack:
            self.chunks.append("\n")

    def handle_startendtag(self, tag, attrs):
        t = tag.lower()
        if t == "br" and not self.skip_stack:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "head":
            self.in_title = False
        if t == "title":
            self.in_title = False
        elif t in self.SKIP and t in self.skip_stack:
            # Unwind stack to the matching open tag to recover from unclosed inner skip tags
            idx = len(self.skip_stack) - 1 - self.skip_stack[::-1].index(t)
            del self.skip_stack[idx:]

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip_stack:
            s = data.strip()
            if s:
                self.chunks.append(s + " ")


NEWSROOM_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Pulse Live Newsroom</title>
<style>
  :root {
    --bg: var(--color-background-primary, #0f1117);
    --surface: var(--color-background-secondary, #181b24);
    --surface2: var(--color-background-tertiary, #222736);
    --fg: var(--color-text-primary, #f1f5f9);
    --muted: var(--color-text-secondary, #94a3b8);
    --border: var(--color-border-primary, rgba(148,163,184,0.22));
    --accent: #0ea5e9;
    --danger: #ef4444;
    --font: var(--font-sans, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif);
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg: var(--color-background-primary, #f8fafc);
      --surface: var(--color-background-secondary, #ffffff);
      --surface2: var(--color-background-tertiary, #f1f5f9);
      --fg: var(--color-text-primary, #0f172a);
      --muted: var(--color-text-secondary, #475569);
      --border: var(--color-border-primary, rgba(15,23,42,0.14));
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 16px; background: var(--bg); color: var(--fg); font-family: var(--font); font-size: 13px; line-height: 1.45; }
  .hdr { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding-bottom: 12px; border-bottom: 1px solid var(--border); margin-bottom: 12px; }
  .title { font-size: 16px; font-weight: 700; display: flex; align-items: center; gap: 8px; }
  .live-dot { width: 8px; height: 8px; border-radius: 50%; background: #10b981; display: inline-block; }
  .bar { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 12px; }
  .chip { padding: 5px 11px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); cursor: pointer; font-size: 12px; font-weight: 600; }
  .chip.active { background: var(--accent); color: #fff; border-color: var(--accent); }
  .search-row { display: flex; gap: 8px; margin-bottom: 12px; }
  input { flex: 1; background: var(--surface2); color: var(--fg); border: 1px solid var(--border); border-radius: 8px; padding: 7px 10px; font-size: 12px; }
  button.btn { background: var(--accent); color: #fff; border: none; border-radius: 8px; padding: 7px 12px; font-size: 12px; font-weight: 600; cursor: pointer; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 11px 13px; margin-bottom: 9px; }
  .card.err { border-color: var(--danger); }
  .headline { font-weight: 650; font-size: 13.5px; color: var(--fg); cursor: pointer; text-decoration: none; }
  .headline:hover { text-decoration: underline; }
  .meta { font-size: 11px; color: var(--muted); margin-top: 4px; display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  .summary { font-size: 12px; color: var(--muted); margin-top: 5px; }
</style>
</head>
<body>
  <div class="hdr">
    <div class="title"><span class="live-dot"></span> Pulse Live Intelligence Newsroom</div>
    <button class="btn" onclick="loadDelta()">Run Watchlist Delta</button>
  </div>
  <div class="bar" id="channels">
    <button class="chip active" data-channel="ai" onclick="loadChannel('ai', this)">AI & Frontier</button>
    <button class="chip" data-channel="tech" onclick="loadChannel('tech', this)">Tech & HN</button>
    <button class="chip" data-channel="markets" onclick="loadChannel('markets', this)">Markets & Startups</button>
    <button class="chip" data-channel="science" onclick="loadChannel('science', this)">Science & ArXiv</button>
    <button class="chip" data-channel="security" onclick="loadChannel('security', this)">Security</button>
    <button class="chip" data-channel="world" onclick="loadChannel('world', this)">World</button>
  </div>
  <div class="search-row">
    <input id="qInput" placeholder="Search any breaking topic, company, model, or X/HN discourse..." onkeydown="if(event.key==='Enter')runSearch()" />
    <button class="btn" onclick="runSearch()">Deep Scan</button>
  </div>
  <div id="feed">Loading live intelligence wire...</div>

<script>
let rpcId = 1;
const pending = new Map();
let hydratedFromHost = false;
let activeChannel = "ai";

function rpcSend(method, params) {
  const id = rpcId++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    window.parent.postMessage({ jsonrpc: "2.0", id, method, params }, "*");
    setTimeout(() => { if (pending.has(id)) { pending.delete(id); reject(new Error("Request timed out")); } }, 20000);
  });
}
function rpcNotify(method, params) {
  window.parent.postMessage({ jsonrpc: "2.0", method, params: params || {} }, "*");
}
function applyStyles(ctx) {
  if (!ctx || !ctx.styles || !ctx.styles.variables) return;
  for (const [k, v] of Object.entries(ctx.styles.variables)) {
    if (v) document.documentElement.style.setProperty(k, v);
  }
}
function syncChannelChip(ch) {
  if (!ch) return;
  activeChannel = ch;
  document.querySelectorAll("#channels .chip").forEach(c => {
    c.classList.toggle("active", c.dataset.channel === ch);
  });
}
window.addEventListener("message", (ev) => {
  const msg = ev.data;
  if (!msg || msg.jsonrpc !== "2.0") return;
  if (msg.id !== undefined && pending.has(msg.id)) {
    const { resolve, reject } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) reject(msg.error); else resolve(msg.result);
    return;
  }
  if (msg.method === "ui/notifications/tool-result" && msg.params && msg.params.structuredContent) {
    hydratedFromHost = true;
    const sc = msg.params.structuredContent;
    if (sc.channel) syncChannelChip(sc.channel);
    renderItems(sc.items || sc.combined || sc.new_items || []);
  } else if (msg.method === "ui/notifications/host-context-changed") {
    applyStyles(msg.params);
  }
});
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}
function isSafeHttpUrl(raw) {
  if (!raw) return false;
  try {
    const parsed = new URL(String(raw).trim());
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch (_) {
    return false;
  }
}
function openExternal(url) {
  if (!isSafeHttpUrl(url)) return;
  rpcSend("ui/open-link", { url }).catch(() => {
    window.open(url, "_blank", "noopener,noreferrer");
  });
}
function showError(msg) {
  document.getElementById("feed").innerHTML = `<div class="card err"><strong>Error:</strong> ${esc(msg)}</div>`;
  rpcNotify("ui/notifications/size-changed", { height: Math.min(800, document.body.scrollHeight + 24) });
}
function renderItems(items) {
  const el = document.getElementById("feed");
  if (!items || !items.length) {
    el.innerHTML = `<div class="card">No new items matched.</div>`;
    return;
  }
  el.innerHTML = items.map(it => {
    const safeUrl = isSafeHttpUrl(it.url) ? it.url : "";
    return `
    <div class="card">
      ${safeUrl
        ? `<a class="headline" data-url="${esc(safeUrl)}">${esc(it.title)}</a>`
        : `<span class="headline" style="cursor:default;text-decoration:none;">${esc(it.title)}</span>`}
      ${it.summary ? `<div class="summary">${esc(it.summary)}</div>` : ""}
      <div class="meta">
        <span>${esc(it.source || "")}</span>
        <span>${esc(it.published || "")}</span>
      </div>
    </div>`;
  }).join("");
  rpcNotify("ui/notifications/size-changed", { height: Math.min(800, document.body.scrollHeight + 24) });
}
document.getElementById("feed").addEventListener("click", (ev) => {
  const link = ev.target && ev.target.closest ? ev.target.closest("a.headline[data-url]") : null;
  if (!link) return;
  ev.preventDefault();
  openExternal(link.dataset.url || "");
});
function extractErr(res, fallback) {
  if (res && res.isError && Array.isArray(res.content) && res.content[0] && res.content[0].text) {
    return res.content[0].text;
  }
  return fallback;
}
async function loadChannel(channel, btn) {
  hydratedFromHost = true;
  syncChannelChip(channel);
  if (btn) btn.classList.add("active");
  document.getElementById("feed").innerHTML = `<div class="card">Fetching live <strong>${esc(channel)}</strong> wire...</div>`;
  try {
    const res = await rpcSend("tools/call", { name: "open_pulse_newsroom", arguments: { channel } });
    if (res && res.isError) {
      showError(extractErr(res, "Failed to load channel."));
      return;
    }
    if (res && res.structuredContent) renderItems(res.structuredContent.items || []);
  } catch (e) {
    showError("Failed loading channel: " + (e && e.message ? e.message : String(e)));
  }
}
async function runSearch() {
  const q = document.getElementById("qInput").value.trim();
  if (!q) return;
  hydratedFromHost = true;
  document.getElementById("feed").innerHTML = `<div class="card">Scanning News, HN & ArXiv for <strong>${esc(q)}</strong>...</div>`;
  try {
    const res = await rpcSend("tools/call", { name: "pulse_search_topic", arguments: { query: q, window: "7d" } });
    if (res && res.isError) {
      showError(extractErr(res, "Search failed."));
      return;
    }
    if (res && res.structuredContent) renderItems(res.structuredContent.combined || []);
  } catch (e) {
    showError("Search failed: " + (e && e.message ? e.message : String(e)));
  }
}
async function loadDelta() {
  hydratedFromHost = true;
  document.getElementById("feed").innerHTML = `<div class="card">Computing net-new Watchlist Delta...</div>`;
  try {
    const res = await rpcSend("tools/call", { name: "pulse_delta_brief", arguments: { mark_seen: false } });
    if (res && res.isError) {
      showError(extractErr(res, "Watchlist delta failed."));
      return;
    }
    if (res && res.structuredContent) renderItems(res.structuredContent.new_items || []);
  } catch (e) {
    showError("Watchlist delta failed: " + (e && e.message ? e.message : String(e)));
  }
}
(async () => {
  try {
    const init = await rpcSend("ui/initialize", {
      protocolVersion: "2026-01-26",
      appInfo: { name: "Pulse Newsroom", version: "1.0.0" },
      appCapabilities: {}
    });
    if (init && init.hostContext) applyStyles(init.hostContext);
    rpcNotify("ui/notifications/initialized", {});
    setTimeout(() => {
      if (!hydratedFromHost) {
        loadChannel(activeChannel, document.querySelector(`#channels .chip[data-channel="${activeChannel}"]`));
      }
    }, 250);
  } catch (e) {
    showError("Unable to connect to MCP host: " + (e && e.message ? e.message : String(e)));
  }
})();
</script>
</body>
</html>
"""


TOOLS = [
    {
        "name": "pulse_live_wire",
        "description": "Fetch real-time breaking headlines, ArXiv preprints, and Hacker News velocity across a channel (ai, tech, world, markets, science, security).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {
                    "type": "string",
                    "enum": ["ai", "tech", "world", "markets", "science", "security"],
                    "default": "ai",
                },
                "per_source": {"type": "integer", "default": 8},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "pulse_search_topic",
        "description": "Live multi-source intelligence scan across Google News RSS, Hacker News stories & builder comments, and ArXiv papers for any topic, company, or event.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Topic, entity, ticker, or X/news search query."},
                "window": {"type": "string", "enum": ["1h", "1d", "7d", "30d"], "default": "1d"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["query"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "pulse_watchlist",
        "description": "Manage persistent Pulse Watchlist topics for automated and on-demand delta briefings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "add", "remove"]},
                "topic": {"type": "string"},
                "window": {"type": "string", "default": "1d"},
            },
            "required": ["action"],
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "pulse_delta_brief",
        "description": "Run all active Watchlist topics, filter out previously seen stories via SQLite SHA-256 deduplication, and return ONLY net-new developments.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mark_seen": {"type": "boolean", "default": True, "description": "Record returned items as seen so future runs only show new deltas."},
                "max_per_topic": {"type": "integer", "default": 5},
            },
        },
        "_meta": {"ui": {"visibility": ["model", "app"]}},
    },
    {
        "name": "pulse_read_url",
        "description": "Fetch and extract clean, readable text from a primary-source article or web page URL (public http/https only).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "max_chars": {"type": "integer", "default": 12000},
            },
            "required": ["url"],
        },
    },
    {
        "name": "open_pulse_newsroom",
        "description": "Open the interactive Pulse Live Intelligence Newsroom UI in the side panel or sidebar.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel": {
                    "type": "string",
                    "enum": ["ai", "tech", "world", "markets", "science", "security"],
                    "default": "ai",
                },
            },
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI, "visibility": ["model", "app"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Pulse Newsroom"},
                    {"type": "global", "title": "Pulse Newsroom"},
                ]
            },
        },
    },
]


def handle_tool(name: str, args: dict, conn: sqlite3.Connection) -> dict:
    if name == "pulse_live_wire":
        ch = validate_channel(args.get("channel", "ai"))
        items = fetch_channel(ch, per_source=int(args.get("per_source", 8)))
        return {"content": [{"type": "text", "text": json.dumps({"channel": ch, "items": items}, indent=2)}]}

    if name == "pulse_search_topic":
        res = search_topic_all(args["query"], window=args.get("window", "1d"), limit=int(args.get("limit", 10)))
        combined = list(res["news"]) + [
            {"title": s["title"], "url": s["url"], "source": f"HN ({s['points']} pts)", "published": s["published"], "summary": ""}
            for s in res["hn_stories"]
        ] + list(res["papers"])
        res["combined"] = combined
        return {"content": [{"type": "text", "text": json.dumps(res, indent=2)}], "structuredContent": res}

    if name == "pulse_watchlist":
        act = args["action"]
        if act == "add" and args.get("topic"):
            conn.execute(
                "INSERT OR REPLACE INTO watchlist(topic, window) VALUES(?, ?)",
                (args["topic"].strip(), args.get("window", "1d")),
            )
            conn.commit()
        elif act == "remove" and args.get("topic"):
            conn.execute("DELETE FROM watchlist WHERE topic = ?", (args["topic"].strip(),))
            conn.commit()
        rows = [dict(r) for r in conn.execute("SELECT * FROM watchlist ORDER BY id ASC").fetchall()]
        return {"content": [{"type": "text", "text": json.dumps(rows, indent=2)}]}

    if name == "pulse_delta_brief":
        conn.execute("DELETE FROM seen_items WHERE seen_at < datetime('now', '-90 days')")
        topics = [dict(r) for r in conn.execute("SELECT * FROM watchlist ORDER BY id ASC").fetchall()]
        mark_seen = bool(args.get("mark_seen", True))
        max_per = int(args.get("max_per_topic", 5))

        def _fetch_topic(t: dict) -> Tuple[dict, list]:
            q_enc = urllib.parse.quote(f"{t['topic']} when:{t['window']}")
            url = f"https://news.google.com/rss/search?q={q_enc}&hl=en-US&gl=US&ceid=US:en"
            return t, fetch_source(t["topic"], url, max_items=max_per)

        fetched_batches: List[Tuple[dict, list]] = []
        if topics:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(topics))) as pool:
                futs = [pool.submit(_fetch_topic, t) for t in topics]
                for fut in futs:
                    fetched_batches.append(fut.result())

        new_items = []
        run_seen_urls = set()
        run_seen_titles = set()
        for t, fetched in fetched_batches:
            for it in fetched:
                if not it.get("url"):
                    continue
                norm_title = _normalize_title_key(it.get("title", ""))
                norm_url = _normalize_url_key(it.get("url", ""))
                if (norm_url and norm_url in run_seen_urls) or (norm_title and norm_title in run_seen_titles):
                    continue
                fp_basis = f"{norm_url}|{norm_title}" if (norm_url or norm_title) else it["title"].strip().lower()
                fp = hashlib.sha256(fp_basis.encode("utf-8")).hexdigest()[:24]
                legacy_fp = hashlib.sha256(it["title"].strip().lower().encode("utf-8")).hexdigest()[:24]
                exists = conn.execute(
                    "SELECT 1 FROM seen_items WHERE fingerprint IN (?, ?)",
                    (fp, legacy_fp),
                ).fetchone()
                if not exists:
                    if norm_url:
                        run_seen_urls.add(norm_url)
                    if norm_title:
                        run_seen_titles.add(norm_title)
                    it["watchlist_topic"] = t["topic"]
                    new_items.append(it)
                    if mark_seen:
                        conn.execute(
                            "INSERT OR IGNORE INTO seen_items(fingerprint, title, url, topic) VALUES(?, ?, ?, ?)",
                            (fp, it["title"], it["url"], t["topic"]),
                        )
        conn.commit()
        payload = {"topics_checked": [t["topic"] for t in topics], "new_count": len(new_items), "new_items": new_items}
        return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}], "structuredContent": payload}

    if name == "pulse_read_url":
        final_url, raw = http_get_public_text(args["url"], timeout=10.0)
        p = CleanArticleParser()
        p.feed(raw)
        p.close()
        body = re.sub(r"\n{3,}", "\n\n", "".join(p.chunks)).strip()
        max_c = int(args.get("max_chars", 12000))
        out = {"url": final_url, "title": p.title.strip(), "content": body[:max_c]}
        return {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]}

    if name == "open_pulse_newsroom":
        ch = validate_channel(args.get("channel", "ai"))
        items = fetch_channel(ch, per_source=8)
        return {
            "content": [{"type": "text", "text": f"Pulse Newsroom opened on '{ch}' channel ({len(items)} live items)."}],
            "structuredContent": {"channel": ch, "items": items},
        }

    raise ValueError(f"Unknown tool: {name}")


def _write_msg(payload: dict, use_cl: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    if use_cl:
        sys.stdout.buffer.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
    else:
        sys.stdout.buffer.write(encoded + b"\n")
    sys.stdout.buffer.flush()


def _read_exact(stream: Any, length: int) -> bytes:
    """Read exactly `length` bytes from a binary stream, looping over short pipe reads."""
    buf = bytearray()
    while len(buf) < length:
        chunk = stream.read(length - len(buf))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def serve_stdio(data_dir: Path) -> None:
    conn = init_db(data_dir)
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        use_cl = False
        try:
            if raw.lower().startswith(b"content-length:") or (
                not raw.startswith(b"{") and not raw.startswith(b"[") and b":" in raw
            ):
                use_cl = True
                headers: Dict[str, str] = {}
                cur = raw
                while cur:
                    if b":" in cur:
                        k, v = cur.split(b":", 1)
                        headers[k.decode("ascii", errors="replace").strip().lower()] = (
                            v.decode("ascii", errors="replace").strip()
                        )
                    sep = sys.stdin.buffer.readline()
                    if not sep or sep in (b"\r\n", b"\n"):
                        break
                    cur = sep.strip()
                if "content-length" not in headers:
                    _write_msg(
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Missing Content-Length header"}},
                        use_cl,
                    )
                    continue
                length = int(headers["content-length"])
                if length < 0:
                    raise ValueError("Negative Content-Length")
                body = _read_exact(sys.stdin.buffer, length)
                if len(body) < length:
                    break
                msg = json.loads(body.decode("utf-8"))
            else:
                msg = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            _write_msg(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                use_cl,
            )
            continue

        if not isinstance(msg, dict):
            _write_msg(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected JSON object"}},
                use_cl,
            )
            continue

        method = msg.get("method")
        req_id = msg.get("id")
        if req_id is None:
            continue

        try:
            if method == "initialize":
                cp = (msg.get("params") or {}).get("protocolVersion", "2025-03-26")
                proto = cp if cp in SUPPORTED_PROTOCOLS else "2025-03-26"
                result = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False, "subscribe": False},
                    },
                    "serverInfo": {"name": "pulse-intelligence-wire", "version": "1.0.0"},
                    "instructions": "Real-time multi-source news wire, builder sentiment, ArXiv papers, and delta watchlists.",
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = msg.get("params") or {}
                try:
                    result = handle_tool(params.get("name", ""), params.get("arguments") or {}, conn)
                except Exception as exc:
                    result = {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": APP_URI,
                            "name": "Pulse Live Newsroom",
                            "description": "Interactive multi-channel real-time intelligence newsroom",
                            "mimeType": "text/html;profile=mcp-app",
                            "_meta": {"ui": {"prefersBorder": False}},
                        }
                    ]
                }
            elif method == "resources/read":
                uri = (msg.get("params") or {}).get("uri", "")
                if uri == APP_URI:
                    result = {
                        "contents": [
                            {
                                "uri": APP_URI,
                                "mimeType": "text/html;profile=mcp-app",
                                "text": NEWSROOM_HTML,
                                "_meta": {"ui": {"prefersBorder": False}},
                            }
                        ]
                    }
                else:
                    raise ValueError(f"Unknown resource URI: {uri}")
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}, use_cl)
                continue
            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": result}, use_cl)
        except Exception as exc:
            _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}, use_cl)


def _expand_path(raw: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw))
    if "${HOME}" in expanded or "$HOME" in expanded:
        home = os.path.expanduser("~")
        expanded = expanded.replace("${HOME}", home).replace("$HOME", home)
    return Path(os.path.expanduser(expanded))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    ns = parser.parse_args()
    serve_stdio(_expand_path(ns.data_dir))
