#!/usr/bin/env python3
"""
Sovereign X Research Vault (`x_research.py`) — Pure Python 3.9+ stdlib.

Local SQLite FTS5 + emoji/signal extractor + free FxTwitter full-context hydrator
+ Obsidian/Cortex-Vault Markdown mirror for capturing, searching, and acting on
X (Twitter) Posts, Quote-Posts, Replies, Bookmarks (+ Folders), and Likes.

Designed to work seamlessly with Grok Bot's subscription-included X tools (`x` + `user-X`)
via `antigravity-mcp`, as well as official X Data Archives (`tweets.js`/`like.js`) or
X API v2 payloads. Zero external dependencies, zero hardcoded personal data.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import json
import os
import re
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from private_files import private_file  # noqa: E402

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

IS_WINDOWS = os.name == "nt"
FXTWITTER_BASE = "https://api.fxtwitter.com/i/status"
DEFAULT_USER_AGENT = "antigravity-x-research-vault/1.0"

TWEET_ID_RE = re.compile(r"(?:/status(?:es)?/|^)(\d{6,25})(?:[/?#]|$)")
URL_RE = re.compile(r"https?://[^\s<>\"'()]+")
HASHTAG_RE = re.compile(r"(?:^|\s)#([A-Za-z][A-Za-z0-9_]{1,40})")

# Emoji grapheme cluster matcher (covers pictographs, supplemental symbols, dingbats,
# flags, keycaps, variation selectors, skin tones, and ZWJ sequences).
_EMOJI_BASE = (
    r"[\U0001F1E6-\U0001F1FF]{2}"  # Regional flags
    r"|[#*0-9]\uFE0F?\u20E3"  # Keycaps
    r"|(?:[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U00002300-\U000023FF\U00002B00-\U00002BFF\U0000203C\U00002049\U00003030\U0000303D\U00003297\U00003299]"
    r"(?:\uFE0F|\uFE0E)?(?:[\U0001F3FB-\U0001F3FF])?"
    r"(?:\u200D[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U00002300-\U000023FF](?:\uFE0F|\uFE0E)?(?:[\U0001F3FB-\U0001F3FF])?)*)"
)
EMOJI_RE = re.compile(_EMOJI_BASE)

HIGH_SIGNAL_EMOJIS = {"🔥", "💯", "⭐", "🌟", "📌", "🤯", "🚀", "💡", "🧠", "⚡", "🎯", "💎", "🏆", "👀", "❗", "‼️", "🚩", "⚫", "❤‍🔥", "🤩"}
POSITIVE_EMOJIS = {"👍", "👏", "🙌", "❤️", "❤", "🥰", "😍", "🙏", "✨", "💪", "👌", "✅"}
FUN_EMOJIS = {"😆", "😂", "🤣", "😀", "😄", "😁", "😅", "😜", "🤪", "💀", "😭", "🤡"}

AUTO_TAG_RULES: List[Tuple[str, re.Pattern[str]]] = [
    ("ai-agents", re.compile(r"\b(?:agent(?:ic|s)?|mcp|model context protocol|tool[- ]?use|subagent|swarm|computer[- ]?use|autonomous)\b", re.I)),
    ("llm", re.compile(r"\b(?:llm|transformer|reasoning|context window|fine[- ]?tun|rlhf|distill|diffusion|multimodal|token|inference|vllm|gguf|mlx)\b", re.I)),
    ("gemini", re.compile(r"\b(?:gemini|ai studio|deepmind|nano banana|gemma|veo|imagen|antigravity)\b", re.I)),
    ("claude", re.compile(r"\b(?:claude|anthropic|sonnet|opus)\b", re.I)),
    ("grok", re.compile(r"\b(?:grok|xai)\b", re.I)),
    ("openai", re.compile(r"\b(?:openai|chatgpt|gpt-[45o]|codex|sora)\b", re.I)),
    ("webgpu", re.compile(r"\b(?:webgpu|wgsl|webgl|three\.?js|shader|gaussian splat|3dgs|nerf)\b", re.I)),
    ("gpu-cuda", re.compile(r"\b(?:cuda|triton|pytorch|jax|fp4|fp8|b200|h100|rtx\s*50\d0|blackwell|nvlink|tensorrt|tpu)\b", re.I)),
    ("rust", re.compile(r"\b(?:rustlang|cargo|wasm|webassembly|tokio|zig)\b", re.I)),
    ("lean-formal", re.compile(r"\b(?:lean\s*4|mathlib|formal verif|coq|isabelle|theorem prov|smt|z3|proof assistant)\b", re.I)),
    ("physics", re.compile(r"\b(?:quantum|relativity|symplectic|hamiltonian|lagrangian|cosmology|entropy|physics|photon|spacetime|condensed matter)\b", re.I)),
    ("hardware", re.compile(r"\b(?:fpga|asic|risc-?v|arm64|pcb|microcontroller|esp32|silicon|chip|nanokvm|proxmox|homelab|openwrt|tailscale)\b", re.I)),
    ("robotics", re.compile(r"\b(?:robot(?:ics)?|humanoid|actuator|sim2real|mujoco|lidar|vla|embodied|drone)\b", re.I)),
    ("security", re.compile(r"\b(?:cve-|zero[- ]?day|exploit|sandbox|cryptograph|passkey|webauthn|oauth|fido2|dfir|malware|infosec)\b", re.I)),
    ("privacy", re.compile(r"\b(?:privacy|ccpa|gdpr|surveillance|foia|data broker|encryption|e2ee|self[- ]?host|sovereign)\b", re.I)),
    ("dev-tools", re.compile(r"\b(?:cli|ide|editor|sqlite|fts5|postgres|cloudflare|worker|docker|nix|git|compiler|runtime|api|sdk)\b", re.I)),
    ("benchmark", re.compile(r"\b(?:benchmark|sota|eval(?:s|uation)?|latency|throughput|pareto|ablation|leaderboard)\b", re.I)),
    ("paper", re.compile(r"\b(?:arxiv|paper|preprint|theorem|lemma|proof|citation)\b", re.I)),
    ("tool-launch", re.compile(r"\b(?:introducing|launching|open[- ]?sourc(?:ed|ing)|announcing|released|v[1-9]\.\d|ship(?:ped|ping))\b", re.I)),
]

DOMAIN_TAGS: Dict[str, str] = {
    "github.com": "github",
    "arxiv.org": "arxiv",
    "alphaxiv.org": "arxiv",
    "nature.com": "paper",
    "huggingface.co": "huggingface",
    "aistudio.google.com": "gemini",
    "ai.studio": "gemini",
    "youtube.com": "video",
    "youtu.be": "video",
    "substack.com": "article",
    "medium.com": "article",
    "news.ycombinator.com": "hn",
    "docs.x.com": "x-api",
}

_HYDRATE_LOCK = threading.Lock()


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def config_path() -> Path:
    env = os.environ.get("X_RESEARCH_CONFIG", "").strip()
    if env:
        return Path(env)
    bridge_dir = Path(os.environ.get("ANTIGRAVITY_BRIDGE_DIR", str(Path.home() / ".config" / "antigravity-bridge")))
    return bridge_dir / "x_research.json"


def load_config() -> Dict[str, Any]:
    cfg: Dict[str, Any] = {}
    cp = config_path()
    if cp.exists():
        try:
            loaded = json.loads(cp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception:
            pass
    if os.environ.get("X_RESEARCH_HANDLE"):
        cfg["owner_handle"] = os.environ["X_RESEARCH_HANDLE"].strip().lstrip("@")
    if os.environ.get("X_RESEARCH_USER_ID"):
        cfg["owner_user_id"] = os.environ["X_RESEARCH_USER_ID"].strip()
    if os.environ.get("X_RESEARCH_DB"):
        cfg["db_path"] = os.environ["X_RESEARCH_DB"].strip()
    if os.environ.get("X_RESEARCH_VAULT_DIR"):
        cfg["vault_dir"] = os.environ["X_RESEARCH_VAULT_DIR"].strip()
    return cfg


def save_config(updates: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load_config()
    for k, v in updates.items():
        if v is not None:
            cfg[k] = str(v).strip().lstrip("@") if k == "owner_handle" else v
    cp = config_path()
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return cfg


def resolve_db_path(db_override: Optional[Path] = None) -> Path:
    if db_override is not None:
        return Path(db_override)
    env_db = os.environ.get("X_RESEARCH_DB", "").strip()
    if env_db:
        return Path(env_db)
    cfg = load_config()
    if cfg.get("db_path"):
        return Path(str(cfg["db_path"])).expanduser()
    cortex_dir = Path(os.environ.get("CORTEX_DIR", str(Path.home() / ".gemini" / "cortex")))
    return cortex_dir / "x_research.db"


def resolve_vault_dir(vault_override: Optional[Path] = None) -> Path:
    if vault_override is not None:
        return Path(vault_override)
    env_v = os.environ.get("X_RESEARCH_VAULT_DIR", "").strip()
    if env_v:
        return Path(env_v)
    cfg = load_config()
    if cfg.get("vault_dir"):
        return Path(str(cfg["vault_dir"])).expanduser()
    return Path.home() / "Documents" / "Cortex-Vault" / "X-Research"


def extract_tweet_id(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if not s:
        return ""
    if s.isdigit() and 6 <= len(s) <= 25:
        return s
    m = TWEET_ID_RE.search(s)
    return m.group(1) if m else ""


def parse_created_at(val: Any, ts_hint: Optional[int] = None) -> Tuple[str, int]:
    if isinstance(ts_hint, (int, float)) and ts_hint > 0:
        dt = datetime.fromtimestamp(int(ts_hint), tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), int(ts_hint)
    if not val:
        return "", 0
    s = str(val).strip()
    if not s:
        return "", 0
    if s.isdigit():
        iv = int(s)
        if iv > 10**14:
            return "", 0  # not a time (a post ID, for example)
        if iv > 10**11:
            iv //= 1000  # milliseconds
        dt = datetime.fromtimestamp(iv, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), iv
    # ISO-8601
    try:
        iso = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), int(dt.timestamp())
    except Exception:
        pass
    # X v1 / FxTwitter RFC-2822 format: "Tue Dec 08 17:24:42 +0000 2026"
    for fmt in ("%a %b %d %H:%M:%S %z %Y", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt = dt.astimezone(timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), int(dt.timestamp())
        except Exception:
            continue
    return s, 0


def strip_variation_selectors(emoji: str) -> str:
    return emoji.replace("\uFE0F", "").replace("\uFE0E", "")


def extract_emojis_and_note(text: str) -> Tuple[List[str], str, str, str]:
    """Extract emoji clusters, space-separated string, compact string, and cleaned prose note."""
    if not text:
        return [], "", "", ""
    emojis = EMOJI_RE.findall(text)
    cleaned = EMOJI_RE.sub(" ", text)
    # Strip trailing t.co links and leading @mention chains from own prose note
    cleaned = re.sub(r"https?://t\.co/\S+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    # If remaining note is only @mentions (common on replies that are emoji-only), clear it
    no_mentions = re.sub(r"(?:^|\s)@[A-Za-z0-9_]+", " ", cleaned).strip()
    note = cleaned if no_mentions else ""
    spaced = " ".join(emojis)
    compact = "".join(emojis)
    return emojis, spaced, compact, note


def extract_domains(urls: Sequence[str], card_domain: str = "") -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for u in urls:
        try:
            host = (urllib.parse.urlparse(str(u)).hostname or "").lower()
        except Exception:
            host = ""
        if host.startswith("www."):
            host = host[4:]
        if host and host not in ("t.co", "x.com", "twitter.com", "pic.x.com", "pic.twitter.com") and host not in seen:
            seen.add(host)
            out.append(host)
    cd = (card_domain or "").strip().lower()
    if cd.startswith("www."):
        cd = cd[4:]
    if cd and cd not in ("t.co", "x.com", "twitter.com") and cd not in seen:
        seen.add(cd)
        out.append(cd)
    return out


def extract_auto_tags(combined_text: str, domains: Sequence[str], existing_tags: str = "") -> str:
    tags: List[str] = []
    seen: set[str] = set()
    for t in (existing_tags or "").split(","):
        t = t.strip().lower()
        if t and t not in seen:
            seen.add(t)
            tags.append(t)
    for d in domains:
        for dom_key, tag in DOMAIN_TAGS.items():
            if d == dom_key or d.endswith("." + dom_key):
                if tag not in seen:
                    seen.add(tag)
                    tags.append(tag)
    for tag, pat in AUTO_TAG_RULES:
        if tag not in seen and pat.search(combined_text):
            seen.add(tag)
            tags.append(tag)
    for m in HASHTAG_RE.findall(combined_text):
        ht = m.lower()
        if ht not in seen and len(tags) < 20:
            seen.add(ht)
            tags.append(ht)
    return ",".join(tags)


def compute_signal_score(
    *,
    in_posts: int,
    in_replies: int,
    in_likes: int,
    in_bookmarks: int,
    emojis: Sequence[str],
    my_note: str,
    domains: Sequence[str],
    has_article: bool,
) -> int:
    score = 0
    if in_bookmarks:
        score += 30
    if in_posts:
        score += 25
    if in_replies:
        score += 20
    if in_likes:
        score += 10
    # Multi-signal overlap bonus
    streams_hit = int(bool(in_posts)) + int(bool(in_replies)) + int(bool(in_likes)) + int(bool(in_bookmarks))
    if streams_hit >= 2:
        score += 10 * (streams_hit - 1)
    # Emoji priority signal (e.g., 👍👍 or 🔥 > single 👍 > 😆)
    norm_emojis = [strip_variation_selectors(e) for e in emojis]
    high_cnt = sum(1 for e in norm_emojis if e in HIGH_SIGNAL_EMOJIS)
    pos_cnt = sum(1 for e in norm_emojis if e in POSITIVE_EMOJIS)
    fun_cnt = sum(1 for e in norm_emojis if e in FUN_EMOJIS)
    if high_cnt >= 2 or pos_cnt >= 2:
        score += 25
    elif high_cnt == 1:
        score += 18
    elif pos_cnt == 1:
        score += 10
    elif fun_cnt >= 1 and not my_note:
        score += 2
    if my_note:
        score += 20 if len(my_note) >= 12 else 12
    if any(d in ("github.com", "arxiv.org", "huggingface.co", "aistudio.google.com", "ai.studio") for d in domains):
        score += 10
    if has_article:
        score += 8
    return min(100, score)


# ---------------------------------------------------------------------------
# SQLite Schema & Connection
# ---------------------------------------------------------------------------

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS items (
    tweet_id TEXT PRIMARY KEY,
    url TEXT NOT NULL DEFAULT '',
    author_handle TEXT NOT NULL DEFAULT '',
    author_name TEXT NOT NULL DEFAULT '',
    author_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    created_ts INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL DEFAULT '',
    article_title TEXT NOT NULL DEFAULT '',
    article_text TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'original',
    in_posts INTEGER NOT NULL DEFAULT 0,
    in_replies INTEGER NOT NULL DEFAULT 0,
    in_likes INTEGER NOT NULL DEFAULT 0,
    in_bookmarks INTEGER NOT NULL DEFAULT 0,
    bookmark_folders_json TEXT NOT NULL DEFAULT '[]',
    my_emojis TEXT NOT NULL DEFAULT '',
    my_emojis_compact TEXT NOT NULL DEFAULT '',
    my_emoji_count INTEGER NOT NULL DEFAULT 0,
    my_note TEXT NOT NULL DEFAULT '',
    signal_score INTEGER NOT NULL DEFAULT 0,
    quoted_tweet_id TEXT NOT NULL DEFAULT '',
    quoted_author TEXT NOT NULL DEFAULT '',
    quoted_author_name TEXT NOT NULL DEFAULT '',
    quoted_text TEXT NOT NULL DEFAULT '',
    quoted_url TEXT NOT NULL DEFAULT '',
    reply_to_tweet_id TEXT NOT NULL DEFAULT '',
    reply_to_author TEXT NOT NULL DEFAULT '',
    reply_to_text TEXT NOT NULL DEFAULT '',
    parent_chain_json TEXT NOT NULL DEFAULT '[]',
    conversation_id TEXT NOT NULL DEFAULT '',
    expanded_urls_json TEXT NOT NULL DEFAULT '[]',
    domains_text TEXT NOT NULL DEFAULT '',
    card_title TEXT NOT NULL DEFAULT '',
    card_description TEXT NOT NULL DEFAULT '',
    card_domain TEXT NOT NULL DEFAULT '',
    card_url TEXT NOT NULL DEFAULT '',
    media_json TEXT NOT NULL DEFAULT '[]',
    media_alt_text TEXT NOT NULL DEFAULT '',
    auto_tags TEXT NOT NULL DEFAULT '',
    action_status TEXT NOT NULL DEFAULT 'inbox',
    action_priority TEXT NOT NULL DEFAULT '',
    action_notes TEXT NOT NULL DEFAULT '',
    linked_project TEXT NOT NULL DEFAULT '',
    life_os_slug TEXT NOT NULL DEFAULT '',
    cortex_memory_id INTEGER,
    hydrated INTEGER NOT NULL DEFAULT 0,
    hydration_source TEXT NOT NULL DEFAULT '',
    hydration_error TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_items_created_ts ON items(created_ts DESC);
CREATE INDEX IF NOT EXISTS idx_items_signal ON items(signal_score DESC, created_ts DESC);
CREATE INDEX IF NOT EXISTS idx_items_action_status ON items(action_status, signal_score DESC);
CREATE INDEX IF NOT EXISTS idx_items_hydrated ON items(hydrated);
CREATE INDEX IF NOT EXISTS idx_items_streams ON items(in_posts, in_replies, in_likes, in_bookmarks);
CREATE INDEX IF NOT EXISTS idx_items_author ON items(author_handle COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_items_quoted_author ON items(quoted_author COLLATE NOCASE);

CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    tweet_id UNINDEXED,
    author_handle,
    text,
    my_note,
    quoted_author,
    quoted_text,
    reply_to_author,
    reply_to_text,
    article_title,
    article_text,
    card_title,
    card_description,
    domains_text,
    expanded_urls_json,
    media_alt_text,
    auto_tags,
    action_notes,
    bookmark_folders_json,
    content='items',
    content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
    INSERT INTO items_fts(
        rowid, tweet_id, author_handle, text, my_note, quoted_author, quoted_text,
        reply_to_author, reply_to_text, article_title, article_text, card_title,
        card_description, domains_text, expanded_urls_json, media_alt_text,
        auto_tags, action_notes, bookmark_folders_json
    ) VALUES (
        new.rowid, new.tweet_id, new.author_handle, new.text, new.my_note, new.quoted_author, new.quoted_text,
        new.reply_to_author, new.reply_to_text, new.article_title, new.article_text, new.card_title,
        new.card_description, new.domains_text, new.expanded_urls_json, new.media_alt_text,
        new.auto_tags, new.action_notes, new.bookmark_folders_json
    );
END;

CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
    INSERT INTO items_fts(
        items_fts, rowid, tweet_id, author_handle, text, my_note, quoted_author, quoted_text,
        reply_to_author, reply_to_text, article_title, article_text, card_title,
        card_description, domains_text, expanded_urls_json, media_alt_text,
        auto_tags, action_notes, bookmark_folders_json
    ) VALUES (
        'delete', old.rowid, old.tweet_id, old.author_handle, old.text, old.my_note, old.quoted_author, old.quoted_text,
        old.reply_to_author, old.reply_to_text, old.article_title, old.article_text, old.card_title,
        old.card_description, old.domains_text, old.expanded_urls_json, old.media_alt_text,
        old.auto_tags, old.action_notes, old.bookmark_folders_json
    );
END;

CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE ON items BEGIN
    INSERT INTO items_fts(
        items_fts, rowid, tweet_id, author_handle, text, my_note, quoted_author, quoted_text,
        reply_to_author, reply_to_text, article_title, article_text, card_title,
        card_description, domains_text, expanded_urls_json, media_alt_text,
        auto_tags, action_notes, bookmark_folders_json
    ) VALUES (
        'delete', old.rowid, old.tweet_id, old.author_handle, old.text, old.my_note, old.quoted_author, old.quoted_text,
        old.reply_to_author, old.reply_to_text, old.article_title, old.article_text, old.card_title,
        old.card_description, old.domains_text, old.expanded_urls_json, old.media_alt_text,
        old.auto_tags, old.action_notes, old.bookmark_folders_json
    );
    INSERT INTO items_fts(
        rowid, tweet_id, author_handle, text, my_note, quoted_author, quoted_text,
        reply_to_author, reply_to_text, article_title, article_text, card_title,
        card_description, domains_text, expanded_urls_json, media_alt_text,
        auto_tags, action_notes, bookmark_folders_json
    ) VALUES (
        new.rowid, new.tweet_id, new.author_handle, new.text, new.my_note, new.quoted_author, new.quoted_text,
        new.reply_to_author, new.reply_to_text, new.article_title, new.article_text, new.card_title,
        new.card_description, new.domains_text, new.expanded_urls_json, new.media_alt_text,
        new.auto_tags, new.action_notes, new.bookmark_folders_json
    );
END;

CREATE TABLE IF NOT EXISTS sync_state (
    stream TEXT PRIMARY KEY,
    since_id TEXT NOT NULL DEFAULT '',
    oldest_id TEXT NOT NULL DEFAULT '',
    next_pagination_token TEXT NOT NULL DEFAULT '',
    backfill_complete INTEGER NOT NULL DEFAULT 0,
    total_ingested INTEGER NOT NULL DEFAULT 0,
    last_sync_at TEXT NOT NULL DEFAULT '',
    last_sync_source TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS sync_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    stream TEXT NOT NULL,
    source TEXT NOT NULL,
    received_count INTEGER NOT NULL DEFAULT 0,
    inserted_count INTEGER NOT NULL DEFAULT 0,
    updated_count INTEGER NOT NULL DEFAULT 0,
    hydrated_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT ''
);
"""


def open_db(db_override: Optional[Path] = None) -> sqlite3.Connection:
    p = resolve_db_path(db_override)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(private_file(p), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.executescript(SCHEMA_SQL)
    return conn


# ---------------------------------------------------------------------------
# Normalizers: X API v2 Raw Response & FxTwitter Payload
# ---------------------------------------------------------------------------

def _dedupe_str_list(items: Iterable[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for x in items:
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _flatten_x_article(article: Any) -> Tuple[str, str]:
    if not isinstance(article, dict):
        return "", ""
    title = str(article.get("title") or "").strip()
    parts: List[str] = []
    preview = str(article.get("preview_text") or "").strip()
    content = article.get("content")
    if isinstance(content, dict) and isinstance(content.get("blocks"), list):
        for blk in content["blocks"]:
            if isinstance(blk, dict):
                txt = str(blk.get("text") or "").strip()
                if txt:
                    parts.append(txt)
    elif isinstance(article.get("plain_text"), str):
        parts.append(article["plain_text"].strip())
    body = "\n\n".join(parts) if parts else preview
    return title, body


def _parse_x_api_v2_response(raw: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Normalize an X API v2 `{data, includes, meta}` response into compact item dicts."""
    data = raw.get("data")
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return [], {}
    includes = raw.get("includes") if isinstance(raw.get("includes"), dict) else {}
    users_by_id: Dict[str, Dict[str, Any]] = {}
    for u in includes.get("users") or []:
        if isinstance(u, dict) and u.get("id"):
            users_by_id[str(u["id"])] = u
    tweets_by_id: Dict[str, Dict[str, Any]] = {}
    for t in includes.get("tweets") or []:
        if isinstance(t, dict) and t.get("id"):
            tweets_by_id[str(t["id"])] = t
    media_by_key: Dict[str, Dict[str, Any]] = {}
    for m in includes.get("media") or []:
        if isinstance(m, dict) and m.get("media_key"):
            media_by_key[str(m["media_key"])] = m

    def _full_text(t: Dict[str, Any]) -> str:
        nt = t.get("note_tweet")
        if isinstance(nt, dict) and nt.get("text"):
            return str(nt["text"])
        return str(t.get("text") or "")

    def _urls_from(t: Dict[str, Any]) -> List[str]:
        urls: List[str] = []
        for container in (t.get("entities"), (t.get("note_tweet") or {}).get("entities") if isinstance(t.get("note_tweet"), dict) else None):
            if isinstance(container, dict):
                for uo in container.get("urls") or []:
                    if isinstance(uo, dict):
                        eu = str(uo.get("unwound_url") or uo.get("expanded_url") or uo.get("url") or "").strip()
                        if eu and not eu.startswith("https://t.co/"):
                            urls.append(eu)
        return _dedupe_str_list(urls)

    out: List[Dict[str, Any]] = []
    for t in data:
        if not isinstance(t, dict):
            continue
        tid = extract_tweet_id(t.get("id"))
        if not tid:
            continue
        aid = str(t.get("author_id") or "")
        u = users_by_id.get(aid) or {}
        handle = str(t.get("author_handle") or u.get("username") or "").lstrip("@")
        aname = str(t.get("author_name") or u.get("name") or "")
        text = _full_text(t)
        art_title, art_text = _flatten_x_article(t.get("article"))
        urls = _urls_from(t)

        quoted_id = ""
        quoted_author = ""
        quoted_author_name = ""
        quoted_text = ""
        quoted_url = ""
        reply_to_id = ""
        reply_to_author = ""
        reply_to_text = ""
        is_repost = False

        for ref in t.get("referenced_tweets") or []:
            if not isinstance(ref, dict):
                continue
            rtype = str(ref.get("type") or "")
            rid = extract_tweet_id(ref.get("id"))
            rt = tweets_by_id.get(rid) or {}
            ru = users_by_id.get(str(rt.get("author_id") or "")) or {}
            if rtype == "quoted" and rid:
                quoted_id = rid
                quoted_author = str(ru.get("username") or "").lstrip("@")
                quoted_author_name = str(ru.get("name") or "")
                quoted_text = _full_text(rt)
                quoted_url = f"https://x.com/{quoted_author or 'i'}/status/{rid}"
                urls.extend(_urls_from(rt))
                if not art_title and rt.get("article"):
                    art_title, art_text = _flatten_x_article(rt.get("article"))
            elif rtype == "replied_to" and rid:
                reply_to_id = rid
                reply_to_author = str(ru.get("username") or "").lstrip("@")
                reply_to_text = _full_text(rt)
                urls.extend(_urls_from(rt))
            elif rtype == "retweeted":
                is_repost = True

        media_list: List[Dict[str, Any]] = []
        alts: List[str] = []
        att = t.get("attachments") if isinstance(t.get("attachments"), dict) else {}
        for mk in att.get("media_keys") or []:
            mo = media_by_key.get(str(mk))
            if mo:
                media_list.append({
                    "type": mo.get("type", ""),
                    "url": mo.get("url") or mo.get("preview_image_url") or "",
                    "alt_text": mo.get("alt_text") or "",
                })
                if mo.get("alt_text"):
                    alts.append(str(mo["alt_text"]))

        out.append({
            "tweet_id": tid,
            "url": f"https://x.com/{handle or 'i'}/status/{tid}",
            "author_handle": handle,
            "author_name": aname,
            "author_id": aid,
            "created_at": t.get("created_at") or "",
            "text": text,
            "article_title": art_title,
            "article_text": art_text,
            "is_repost": is_repost,
            "quoted_tweet_id": quoted_id,
            "quoted_author": quoted_author,
            "quoted_author_name": quoted_author_name,
            "quoted_text": quoted_text,
            "quoted_url": quoted_url,
            "reply_to_tweet_id": reply_to_id,
            "reply_to_author": reply_to_author,
            "reply_to_text": reply_to_text,
            "conversation_id": str(t.get("conversation_id") or ""),
            "expanded_urls": _dedupe_str_list(urls),
            "media": media_list,
            "media_alt_text": " ".join(alts),
            "hydrated": 1 if (text and (not quoted_id or quoted_text) and (not reply_to_id or reply_to_text)) else 0,
            "hydration_source": "x_api",
            "raw_json": json.dumps(t, ensure_ascii=False),
        })

    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    return out, meta


def _parse_fxtwitter_tweet(tw: Dict[str, Any]) -> Dict[str, Any]:
    """Parse a single `tweet` object from `api.fxtwitter.com`."""
    tid = extract_tweet_id(tw.get("id"))
    author = tw.get("author") if isinstance(tw.get("author"), dict) else {}
    handle = str(author.get("screen_name") or "").lstrip("@")
    aname = str(author.get("name") or "")
    aid = str(author.get("id") or "")
    created_at, created_ts = parse_created_at(tw.get("created_at"), tw.get("created_timestamp"))
    text = str(tw.get("text") or "")
    art_title, art_text = _flatten_x_article(tw.get("article"))

    urls: List[str] = []
    media_list: List[Dict[str, Any]] = []
    alts: List[str] = []
    card_title = ""
    card_desc = ""
    card_domain = ""
    card_url = ""

    def _collect_tweet_extras(obj: Dict[str, Any]) -> None:
        nonlocal card_title, card_desc, card_domain, card_url, art_title, art_text
        rt = obj.get("raw_text")
        if isinstance(rt, dict):
            for f in rt.get("facets") or []:
                if isinstance(f, dict) and f.get("type") == "url":
                    rep = str(f.get("replacement") or f.get("display") or "").strip()
                    if rep and rep.startswith("http") and "t.co/" not in rep:
                        urls.append(rep)
        for u in URL_RE.findall(str(obj.get("text") or "")):
            cleaned_u = u.rstrip(".,;:)]}>")
            if "t.co/" not in cleaned_u and "/video/" not in cleaned_u and "/photo/" not in cleaned_u:
                urls.append(cleaned_u)
        card = obj.get("card")
        if isinstance(card, dict) and not card_title:
            card_title = str(card.get("title") or "").strip()
            card_desc = str(card.get("description") or "").strip()
            card_domain = str(card.get("domain") or "").strip()
            card_url = str(card.get("url") or "").strip()
            if card_url and "t.co/" not in card_url:
                urls.append(card_url)
        med = obj.get("media")
        if isinstance(med, dict):
            for p in med.get("photos") or []:
                if isinstance(p, dict):
                    alt = str(p.get("altText") or "").strip()
                    media_list.append({"type": "photo", "url": str(p.get("url") or ""), "alt_text": alt})
                    if alt:
                        alts.append(alt)
            for v in med.get("videos") or []:
                if isinstance(v, dict):
                    media_list.append({"type": "video", "url": str(v.get("url") or v.get("thumbnail_url") or ""), "alt_text": ""})
        if not art_title and obj.get("article"):
            at, ab = _flatten_x_article(obj.get("article"))
            if at or ab:
                art_title, art_text = at, ab

    _collect_tweet_extras(tw)

    quoted_id = ""
    quoted_author = ""
    quoted_author_name = ""
    quoted_text = ""
    quoted_url = ""
    q = tw.get("quote")
    if isinstance(q, dict) and q.get("id"):
        quoted_id = extract_tweet_id(q.get("id"))
        qa = q.get("author") if isinstance(q.get("author"), dict) else {}
        quoted_author = str(qa.get("screen_name") or "").lstrip("@")
        quoted_author_name = str(qa.get("name") or "")
        quoted_text = str(q.get("text") or "")
        quoted_url = str(q.get("url") or f"https://x.com/{quoted_author or 'i'}/status/{quoted_id}")
        _collect_tweet_extras(q)

    reply_to_id = extract_tweet_id(tw.get("replying_to_status"))
    reply_to_author = str(tw.get("replying_to") or "").lstrip("@")

    return {
        "tweet_id": tid,
        "url": str(tw.get("url") or f"https://x.com/{handle or 'i'}/status/{tid}"),
        "author_handle": handle,
        "author_name": aname,
        "author_id": aid,
        "created_at": created_at,
        "created_ts": created_ts,
        "text": text,
        "article_title": art_title,
        "article_text": art_text,
        "quoted_tweet_id": quoted_id,
        "quoted_author": quoted_author,
        "quoted_author_name": quoted_author_name,
        "quoted_text": quoted_text,
        "quoted_url": quoted_url,
        "reply_to_tweet_id": reply_to_id,
        "reply_to_author": reply_to_author,
        "expanded_urls": _dedupe_str_list(urls),
        "card_title": card_title,
        "card_description": card_desc,
        "card_domain": card_domain,
        "card_url": card_url,
        "media": media_list,
        "media_alt_text": " ".join(alts),
        "hydrated": 1,
        "hydration_source": "fxtwitter",
        "raw_json": json.dumps(tw, ensure_ascii=False),
    }


def fetch_fxtwitter_status(tweet_id: str, timeout: float = 12.0, retries: int = 3) -> Tuple[Optional[Dict[str, Any]], str]:
    """Fetch a single tweet via public `api.fxtwitter.com/i/status/<id>` with polite retry."""
    tid = extract_tweet_id(tweet_id)
    if not tid:
        return None, "invalid_tweet_id"
    url = f"{FXTWITTER_BASE}/{tid}"
    ctx = ssl.create_default_context()
    last_err = ""
    for attempt in range(retries):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                obj = json.loads(raw)
                tw = obj.get("tweet")
                if isinstance(tw, dict) and tw.get("id"):
                    return tw, ""
                return None, f"missing_tweet_field:{obj.get('message', '')}"
        except urllib.error.HTTPError as e:
            last_err = f"http_{e.code}"
            if e.code in (401, 403, 404):
                return None, last_err  # Deleted or protected; do not retry
            if e.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            return None, last_err
        except Exception as e:
            last_err = str(e)[:120]
            if attempt + 1 < retries:
                time.sleep(1.0 * (attempt + 1))
                continue
            return None, last_err
    return None, last_err or "unknown_error"


# ---------------------------------------------------------------------------
# Core Merge & Upsert Logic
# ---------------------------------------------------------------------------

def _classify_kind(rec: Dict[str, Any], owner_handle: str) -> str:
    oh = (owner_handle or "").strip().lower().lstrip("@")
    ah = str(rec.get("author_handle") or "").strip().lower().lstrip("@")
    if oh and ah and ah != oh:
        return "external"
    if rec.get("is_repost"):
        return "repost"
    if rec.get("quoted_tweet_id"):
        return "quote"
    if rec.get("reply_to_tweet_id"):
        return "reply"
    return "original" if (not oh or ah == oh or not ah) else "external"


def _merge_and_upsert_item(
    conn: sqlite3.Connection,
    incoming: Dict[str, Any],
    *,
    stream: str,
    owner_handle: str,
    bookmark_folder: str = "",
) -> Tuple[str, bool]:
    """Upsert one item preserving stream flags & user triage state. Returns ('inserted'|'updated', needs_hydration)."""
    tid = extract_tweet_id(incoming.get("tweet_id") or incoming.get("id") or incoming.get("url"))
    if not tid:
        return "skipped", False

    existing = conn.execute("SELECT * FROM items WHERE tweet_id = ?", (tid,)).fetchone()
    ex = dict(existing) if existing else {}
    now = utc_now()

    def pick_str(key: str, *aliases: str) -> str:
        for k in (key,) + aliases:
            v = incoming.get(k)
            if v is not None and str(v).strip():
                return str(v).strip()
        return str(ex.get(key) or "")

    author_handle = pick_str("author_handle", "author", "username", "screen_name").lstrip("@")
    author_name = pick_str("author_name")
    author_id = pick_str("author_id")
    url = pick_str("url") or f"https://x.com/{author_handle or 'i'}/status/{tid}"
    text = pick_str("text")
    article_title = pick_str("article_title")
    article_text = pick_str("article_text")
    quoted_tweet_id = extract_tweet_id(incoming.get("quoted_tweet_id") or incoming.get("quoted_id") or ex.get("quoted_tweet_id"))
    quoted_author = pick_str("quoted_author").lstrip("@")
    quoted_author_name = pick_str("quoted_author_name")
    quoted_text = pick_str("quoted_text")
    quoted_url = pick_str("quoted_url") or (f"https://x.com/{quoted_author or 'i'}/status/{quoted_tweet_id}" if quoted_tweet_id else "")
    reply_to_tweet_id = extract_tweet_id(incoming.get("reply_to_tweet_id") or incoming.get("reply_to_id") or incoming.get("in_reply_to_status_id") or ex.get("reply_to_tweet_id"))
    reply_to_author = pick_str("reply_to_author", "in_reply_to_screen_name").lstrip("@")
    reply_to_text = pick_str("reply_to_text")
    conversation_id = pick_str("conversation_id")

    created_raw = incoming.get("created_at") or ex.get("created_at") or ""
    ts_hint = incoming.get("created_ts") or ex.get("created_ts") or 0
    created_at, created_ts = parse_created_at(created_raw, int(ts_hint) if ts_hint else None)

    # Stream flags (union with existing!)
    in_posts = int(ex.get("in_posts") or 0)
    in_replies = int(ex.get("in_replies") or 0)
    in_likes = int(ex.get("in_likes") or 0)
    in_bookmarks = int(ex.get("in_bookmarks") or 0)
    st = (stream or "").strip().lower()
    if st in ("posts", "post", "quotes", "quote", "timeline"):
        if reply_to_tweet_id and not quoted_tweet_id:
            in_replies = 1
        else:
            in_posts = 1
    elif st in ("replies", "reply", "comments"):
        in_replies = 1
    elif st in ("likes", "like"):
        in_likes = 1
    elif st in ("bookmarks", "bookmark"):
        in_bookmarks = 1
    # Also respect explicit flags on incoming dict (e.g. peer sync)
    for fk, cur in (("in_posts", in_posts), ("in_replies", in_replies), ("in_likes", in_likes), ("in_bookmarks", in_bookmarks)):
        if incoming.get(fk):
            if fk == "in_posts":
                in_posts = 1
            elif fk == "in_replies":
                in_replies = 1
            elif fk == "in_likes":
                in_likes = 1
            elif fk == "in_bookmarks":
                in_bookmarks = 1

    # Bookmark folders union
    folders = []
    try:
        folders = json.loads(ex.get("bookmark_folders_json") or "[]")
    except Exception:
        folders = []
    for cand in (bookmark_folder, incoming.get("bookmark_folder")):
        if cand and str(cand).strip():
            folders.append(str(cand).strip())
    if isinstance(incoming.get("bookmark_folders"), list):
        folders.extend(str(f).strip() for f in incoming["bookmark_folders"] if str(f).strip())
    folders = _dedupe_str_list(folders)

    # Expanded URLs union
    urls: List[str] = []
    try:
        urls = json.loads(ex.get("expanded_urls_json") or "[]")
    except Exception:
        urls = []
    for k in ("expanded_urls", "urls"):
        v = incoming.get(k)
        if isinstance(v, list):
            urls.extend(str(u).strip() for u in v if str(u).strip())
    urls = _dedupe_str_list(urls)

    card_title = pick_str("card_title")
    card_description = pick_str("card_description")
    card_domain = pick_str("card_domain")
    card_url = pick_str("card_url")

    # Media
    media_json = ex.get("media_json") or "[]"
    if isinstance(incoming.get("media"), list) and incoming["media"]:
        media_json = json.dumps(incoming["media"], ensure_ascii=False)
    elif isinstance(incoming.get("media_json"), str) and incoming["media_json"].strip():
        media_json = incoming["media_json"]
    media_alt_text = pick_str("media_alt_text")

    parent_chain_json = ex.get("parent_chain_json") or "[]"
    if isinstance(incoming.get("parent_chain"), list) and incoming["parent_chain"]:
        parent_chain_json = json.dumps(incoming["parent_chain"], ensure_ascii=False)
    elif isinstance(incoming.get("parent_chain_json"), str) and incoming["parent_chain_json"].strip():
        parent_chain_json = incoming["parent_chain_json"]

    # Kind & emoji/note extraction (extract owner's emojis/notes only on owner's own posts/replies)
    kind = _classify_kind(
        {
            "author_handle": author_handle,
            "is_repost": incoming.get("is_repost"),
            "quoted_tweet_id": quoted_tweet_id,
            "reply_to_tweet_id": reply_to_tweet_id,
        },
        owner_handle,
    )
    oh = (owner_handle or "").strip().lower().lstrip("@")
    is_own = bool((oh and author_handle.lower() == oh) or ((in_posts or in_replies) and not author_handle))
    # When a stub from `posts` hydrates and turns out to be a pure reply by the owner, classify cleanly under replies
    if is_own and reply_to_tweet_id and not quoted_tweet_id:
        in_replies = 1
        if in_posts and st in ("", "posts", "post", "timeline"):
            in_posts = 0
    if is_own and text:
        emojis, my_emojis, my_emojis_compact, my_note = extract_emojis_and_note(text)
    else:
        emojis = (ex.get("my_emojis") or "").split() if ex.get("my_emojis") else []
        my_emojis = str(ex.get("my_emojis") or "")
        my_emojis_compact = str(ex.get("my_emojis_compact") or "")
        my_note = str(ex.get("my_note") or "")

    domains = extract_domains(urls, card_domain=card_domain)
    domains_text = " ".join(domains)
    combined_for_tags = " ".join(
        x for x in (text, my_note, quoted_text, reply_to_text, article_title, article_text[:1500], card_title, card_description) if x
    )
    auto_tags = extract_auto_tags(combined_for_tags, domains, existing_tags=str(incoming.get("auto_tags") or ex.get("auto_tags") or ""))
    signal_score = compute_signal_score(
        in_posts=in_posts,
        in_replies=in_replies,
        in_likes=in_likes,
        in_bookmarks=in_bookmarks,
        emojis=emojis,
        my_note=my_note,
        domains=domains,
        has_article=bool(article_title or article_text),
    )

    # Hydration status: 1 if we have full text + referenced context (or explicitly hydrated=1)
    ex_hyd = int(ex.get("hydrated") or 0)
    inc_hyd = incoming.get("hydrated")
    if inc_hyd is not None:
        hydrated = max(ex_hyd, int(inc_hyd)) if ex_hyd != 2 else int(inc_hyd)
    elif text and (not quoted_tweet_id or quoted_text) and (not reply_to_tweet_id or reply_to_text):
        hydrated = 1
    else:
        hydrated = ex_hyd
    hydration_source = pick_str("hydration_source")
    if hydrated == 1:
        hydration_error = ""
    else:
        hydration_error = str(incoming.get("hydration_error") if "hydration_error" in incoming else (ex.get("hydration_error") or ""))
    raw_json = str(incoming.get("raw_json") or ex.get("raw_json") or "")

    # Preserve user triage state unless explicitly supplied on new insert
    action_status = str(ex.get("action_status") or incoming.get("action_status") or "inbox")
    action_priority = str(ex.get("action_priority") or incoming.get("action_priority") or "")
    action_notes = str(ex.get("action_notes") or incoming.get("action_notes") or "")
    linked_project = str(ex.get("linked_project") or incoming.get("linked_project") or "")
    life_os_slug = str(ex.get("life_os_slug") or incoming.get("life_os_slug") or "")
    cortex_memory_id = ex.get("cortex_memory_id") if ex.get("cortex_memory_id") is not None else incoming.get("cortex_memory_id")
    first_seen_at = str(ex.get("first_seen_at") or now)

    conn.execute(
        """
        INSERT INTO items (
            tweet_id, url, author_handle, author_name, author_id, created_at, created_ts,
            text, article_title, article_text, kind,
            in_posts, in_replies, in_likes, in_bookmarks, bookmark_folders_json,
            my_emojis, my_emojis_compact, my_emoji_count, my_note, signal_score,
            quoted_tweet_id, quoted_author, quoted_author_name, quoted_text, quoted_url,
            reply_to_tweet_id, reply_to_author, reply_to_text, parent_chain_json, conversation_id,
            expanded_urls_json, domains_text, card_title, card_description, card_domain, card_url,
            media_json, media_alt_text, auto_tags,
            action_status, action_priority, action_notes, linked_project, life_os_slug, cortex_memory_id,
            hydrated, hydration_source, hydration_error, first_seen_at, updated_at, raw_json
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?,
            ?, ?, ?,
            ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?
        )
        ON CONFLICT(tweet_id) DO UPDATE SET
            url=excluded.url,
            author_handle=excluded.author_handle,
            author_name=excluded.author_name,
            author_id=excluded.author_id,
            created_at=excluded.created_at,
            created_ts=excluded.created_ts,
            text=excluded.text,
            article_title=excluded.article_title,
            article_text=excluded.article_text,
            kind=excluded.kind,
            in_posts=excluded.in_posts,
            in_replies=excluded.in_replies,
            in_likes=excluded.in_likes,
            in_bookmarks=excluded.in_bookmarks,
            bookmark_folders_json=excluded.bookmark_folders_json,
            my_emojis=excluded.my_emojis,
            my_emojis_compact=excluded.my_emojis_compact,
            my_emoji_count=excluded.my_emoji_count,
            my_note=excluded.my_note,
            signal_score=excluded.signal_score,
            quoted_tweet_id=excluded.quoted_tweet_id,
            quoted_author=excluded.quoted_author,
            quoted_author_name=excluded.quoted_author_name,
            quoted_text=excluded.quoted_text,
            quoted_url=excluded.quoted_url,
            reply_to_tweet_id=excluded.reply_to_tweet_id,
            reply_to_author=excluded.reply_to_author,
            reply_to_text=excluded.reply_to_text,
            parent_chain_json=excluded.parent_chain_json,
            conversation_id=excluded.conversation_id,
            expanded_urls_json=excluded.expanded_urls_json,
            domains_text=excluded.domains_text,
            card_title=excluded.card_title,
            card_description=excluded.card_description,
            card_domain=excluded.card_domain,
            card_url=excluded.card_url,
            media_json=excluded.media_json,
            media_alt_text=excluded.media_alt_text,
            auto_tags=excluded.auto_tags,
            hydrated=excluded.hydrated,
            hydration_source=excluded.hydration_source,
            hydration_error=excluded.hydration_error,
            updated_at=excluded.updated_at,
            raw_json=excluded.raw_json
        """,
        (
            tid, url, author_handle, author_name, author_id, created_at, created_ts,
            text, article_title, article_text, kind,
            in_posts, in_replies, in_likes, in_bookmarks, json.dumps(folders, ensure_ascii=False),
            my_emojis, my_emojis_compact, len(emojis), my_note, signal_score,
            quoted_tweet_id, quoted_author, quoted_author_name, quoted_text, quoted_url,
            reply_to_tweet_id, reply_to_author, reply_to_text, parent_chain_json, conversation_id,
            json.dumps(urls, ensure_ascii=False), domains_text, card_title, card_description, card_domain, card_url,
            media_json, media_alt_text, auto_tags,
            action_status, action_priority, action_notes, linked_project, life_os_slug, cortex_memory_id,
            hydrated, hydration_source, hydration_error, first_seen_at, now, raw_json,
        ),
    )
    needs_hyd = hydrated == 0
    return ("updated" if existing else "inserted"), needs_hyd


def _max_snowflake(a: str, b: str) -> str:
    ia = int(a) if a and a.isdigit() else 0
    ib = int(b) if b and b.isdigit() else 0
    best = max(ia, ib)
    return str(best) if best > 0 else (a or b or "")


def _min_snowflake(a: str, b: str) -> str:
    ia = int(a) if a and a.isdigit() else 0
    ib = int(b) if b and b.isdigit() else 0
    if ia and ib:
        return str(min(ia, ib))
    return str(ia or ib) if (ia or ib) else ""


def _update_sync_state(
    conn: sqlite3.Connection,
    stream: str,
    *,
    seen_ids: Sequence[str],
    since_id: str = "",
    oldest_id: str = "",
    next_pagination_token: Optional[str] = None,
    backfill_complete: Optional[bool] = None,
    source: str = "grokbot",
    error: str = "",
) -> None:
    st = (stream or "posts").strip().lower()
    row = conn.execute("SELECT * FROM sync_state WHERE stream = ?", (st,)).fetchone()
    ex = dict(row) if row else {}
    cur_since = str(ex.get("since_id") or "")
    cur_oldest = str(ex.get("oldest_id") or "")
    for tid in seen_ids:
        cur_since = _max_snowflake(cur_since, tid)
        cur_oldest = _min_snowflake(cur_oldest, tid)
    if since_id:
        cur_since = _max_snowflake(cur_since, extract_tweet_id(since_id))
    if oldest_id:
        cur_oldest = _min_snowflake(cur_oldest, extract_tweet_id(oldest_id))
    tok = str(ex.get("next_pagination_token") or "") if next_pagination_token is None else str(next_pagination_token)
    bfc = int(ex.get("backfill_complete") or 0) if backfill_complete is None else (1 if backfill_complete else 0)
    if bfc:
        tok = ""
    total = int(ex.get("total_ingested") or 0) + len(seen_ids)
    conn.execute(
        """
        INSERT INTO sync_state (stream, since_id, oldest_id, next_pagination_token, backfill_complete, total_ingested, last_sync_at, last_sync_source, last_error)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(stream) DO UPDATE SET
            since_id=excluded.since_id,
            oldest_id=excluded.oldest_id,
            next_pagination_token=excluded.next_pagination_token,
            backfill_complete=excluded.backfill_complete,
            total_ingested=excluded.total_ingested,
            last_sync_at=excluded.last_sync_at,
            last_sync_source=excluded.last_sync_source,
            last_error=excluded.last_error
        """,
        (st, cur_since, cur_oldest, tok, bfc, total, utc_now(), source, error),
    )


# ---------------------------------------------------------------------------
# Concurrent FxTwitter Hydrator (with Parent Thread Walking!)
# ---------------------------------------------------------------------------

def _hydrate_single_with_parents(tweet_id: str, max_parent_depth: int = 2) -> Tuple[str, Optional[Dict[str, Any]], str]:
    tw, err = fetch_fxtwitter_status(tweet_id)
    if not tw:
        return tweet_id, None, err
    parsed = _parse_fxtwitter_tweet(tw)
    # If this is a reply, walk up parent tweet(s) so the comment has full technical context!
    parent_id = parsed.get("reply_to_tweet_id") or ""
    parent_chain: List[Dict[str, Any]] = []
    extra_urls: List[str] = list(parsed.get("expanded_urls") or [])
    cur_pid = parent_id
    for depth in range(max_parent_depth):
        if not cur_pid:
            break
        ptw, _ = fetch_fxtwitter_status(cur_pid, timeout=10.0, retries=2)
        if not ptw:
            break
        pp = _parse_fxtwitter_tweet(ptw)
        parent_chain.append({
            "tweet_id": pp["tweet_id"],
            "author_handle": pp["author_handle"],
            "author_name": pp["author_name"],
            "created_at": pp["created_at"],
            "url": pp["url"],
            "text": pp["text"],
            "quoted_author": pp.get("quoted_author", ""),
            "quoted_text": pp.get("quoted_text", ""),
        })
        if depth == 0:
            parsed["reply_to_author"] = pp["author_handle"] or parsed.get("reply_to_author", "")
            # Combine parent text + parent's quoted tweet if parent itself was a quote-post
            ptxt = pp["text"]
            if pp.get("quoted_text"):
                ptxt = f"{ptxt}\n[Quoting @{pp.get('quoted_author', '')}: {pp['quoted_text']}]".strip()
            parsed["reply_to_text"] = ptxt
        extra_urls.extend(pp.get("expanded_urls") or [])
        if not parsed.get("card_title") and pp.get("card_title"):
            parsed["card_title"] = pp["card_title"]
            parsed["card_description"] = pp.get("card_description", "")
            parsed["card_domain"] = pp.get("card_domain", "")
            parsed["card_url"] = pp.get("card_url", "")
        if not parsed.get("article_title") and pp.get("article_title"):
            parsed["article_title"] = pp["article_title"]
            parsed["article_text"] = pp.get("article_text", "")
        cur_pid = pp.get("reply_to_tweet_id") or ""
    if parent_chain:
        parsed["parent_chain"] = parent_chain
    parsed["expanded_urls"] = _dedupe_str_list(extra_urls)
    return tweet_id, parsed, ""


PERMANENT_FETCH_ERRORS = ("invalid_tweet_id", "missing_tweet_field", "http_401", "http_403", "http_404", "http_410")
MAX_SERVER_ERRORS = 5


def _record_fetch_failure(conn: sqlite3.Connection, tweet_id: str, err: str) -> bool:
    """Store why a fetch failed. Returns True when the post is given up on.

    Deleted and protected posts are given up at once. Rate limits and network trouble say nothing about
    the post, so it stays pending. Any other HTTP error counts, and MAX_SERVER_ERRORS of them give up.
    """
    give_up = err.startswith(PERMANENT_FETCH_ERRORS)
    if not give_up and err.startswith("http_") and err != "http_429":
        row = conn.execute("SELECT hydration_error FROM items WHERE tweet_id = ?", (tweet_id,)).fetchone()
        m = re.match(r"try (\d+): ", str(row["hydration_error"] or "") if row else "")
        tries = int(m.group(1)) + 1 if m else 1
        give_up = tries >= MAX_SERVER_ERRORS
        err = f"try {tries}: {err}"
    elif not give_up:
        return False
    conn.execute(
        "UPDATE items SET hydrated = ?, hydration_error = ?, updated_at = ? WHERE tweet_id = ? AND hydrated = 0",
        (2 if give_up else 0, err[:200], utc_now(), tweet_id),
    )
    return give_up


@contextlib.contextmanager
def hydrator_lock(db_override: Optional[Path] = None) -> Iterator[bool]:
    """Yield True for the one background hydrator of this vault, False while another one is running."""
    path = resolve_db_path(db_override)
    fh = open(private_file(path.with_name(path.name + ".hydrate.lock")), "r+b")
    try:
        try:
            if IS_WINDOWS:
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True  # closing the file releases the lock, also after a crash
    finally:
        fh.close()


def hydrate_pending(
    *,
    tweet_ids: Optional[Sequence[str]] = None,
    limit: int = 200,
    workers: int = 6,
    max_parent_depth: int = 2,
    force: bool = False,
    export_after: bool = True,
    db_override: Optional[Path] = None,
    vault_override: Optional[Path] = None,
) -> Dict[str, Any]:
    """Hydrate pending (stub) items via free `api.fxtwitter.com/i/status/<id>`."""
    t0 = time.time()
    cfg = load_config()
    owner_handle = str(cfg.get("owner_handle") or "")
    conn = open_db(db_override)
    try:
        if tweet_ids:
            clean_ids = _dedupe_str_list(extract_tweet_id(x) for x in tweet_ids)
            if not force and clean_ids:
                placeholders = ",".join("?" for _ in clean_ids)
                already = {
                    r["tweet_id"]
                    for r in conn.execute(
                        f"SELECT tweet_id FROM items WHERE tweet_id IN ({placeholders}) AND hydrated = 1",
                        clean_ids,
                    ).fetchall()
                }
                target_ids = [i for i in clean_ids if i not in already][:limit]
            else:
                target_ids = clean_ids[:limit]
        else:
            where = "1=1" if force else "hydrated = 0"
            rows = conn.execute(
                f"SELECT tweet_id FROM items WHERE {where} ORDER BY CAST(tweet_id AS INTEGER) DESC LIMIT ?",
                (limit,),
            ).fetchall()
            target_ids = [r["tweet_id"] for r in rows]

        if not target_ids:
            rem = conn.execute("SELECT COUNT(*) FROM items WHERE hydrated = 0").fetchone()[0]
            return {"ok": True, "hydrated": 0, "failed": 0, "deferred": 0, "remaining_unhydrated": rem, "needs_fallback_ids": [], "duration_ms": 0}

        hydrated_n = 0
        failed_n = 0
        deferred_n = 0
        fallback_ids: List[str] = []
        pool_workers = max(1, min(workers, len(target_ids), 8))

        with concurrent.futures.ThreadPoolExecutor(max_workers=pool_workers) as pool:
            futs = [pool.submit(_hydrate_single_with_parents, tid, max_parent_depth) for tid in target_ids]
            for fut in concurrent.futures.as_completed(futs):
                tid, parsed, err = fut.result()
                if parsed:
                    _merge_and_upsert_item(conn, parsed, stream="", owner_handle=owner_handle)
                    hydrated_n += 1
                elif _record_fetch_failure(conn, tid, err):
                    failed_n += 1
                    fallback_ids.append(tid)
                else:
                    deferred_n += 1
                conn.commit()  # each time: an open write would block every other writer during the next fetch
        rem = conn.execute("SELECT COUNT(*) FROM items WHERE hydrated = 0").fetchone()[0]
    finally:
        conn.close()

    vault_info: Dict[str, Any] = {}
    if export_after and hydrated_n > 0:
        try:
            vault_info = export_vault(db_override=db_override, vault_override=vault_override)
        except Exception as e:
            vault_info = {"ok": False, "error": str(e)[:160]}

    return {
        "ok": True,
        "hydrated": hydrated_n,
        "failed": failed_n,
        "deferred": deferred_n,
        "remaining_unhydrated": rem,
        "needs_fallback_ids": fallback_ids[:50],
        "duration_ms": int((time.time() - t0) * 1000),
        "vault_exported": bool(vault_info.get("ok")),
    }


def hydrate_all(
    *,
    workers: int = 6,
    force: bool = False,
    db_override: Optional[Path] = None,
    vault_override: Optional[Path] = None,
) -> Dict[str, Any]:
    """Work through every pending post, unless another process is already doing that for this vault."""
    tot_h = 0
    tot_f = 0
    vexp: Dict[str, Any] = {}
    while True:
        before = tot_h + tot_f
        with hydrator_lock(db_override) as only_one:
            if not only_one:
                return {"ok": True, "hydrated": tot_h, "failed": tot_f, "already_running": True}
            while True:
                step = hydrate_pending(limit=200, workers=workers, force=force, export_after=False, db_override=db_override, vault_override=vault_override)
                tot_h += int(step.get("hydrated") or 0)
                tot_f += int(step.get("failed") or 0)
                if force or int(step.get("remaining_unhydrated") or 0) == 0 or (step.get("hydrated") == 0 and step.get("failed") == 0):
                    break
            vexp = export_vault(db_override=db_override, vault_override=vault_override)
        # Posts that arrived during the export had no run of their own (it saw the lock), so look again.
        conn = open_db(db_override)
        try:
            pending = _quick_totals(conn)["pending_hydration"]
        finally:
            conn.close()
        if force or pending == 0 or tot_h + tot_f == before:
            return {"ok": True, "hydrated": tot_h, "failed": tot_f, "vault": vexp}


def _spawn_background_hydrator(db_override: Optional[Path] = None, vault_override: Optional[Path] = None) -> bool:
    """Launch a detached background hydrator subprocess so MCP calls never time out during large backfills."""
    cmd = [sys.executable, str(Path(__file__).resolve())]
    if db_override:
        cmd.extend(["--db", str(db_override)])
    if vault_override:
        cmd.extend(["--vault-dir", str(vault_override)])
    cmd.extend(["hydrate", "--all", "--workers", "6"])
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    kwargs: Dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
        "env": env,
    }
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Public API Operations (Used by CLI, antigravity_mcp.py, and grokbot_mcp.py)
# ---------------------------------------------------------------------------

def ingest_batch(
    *,
    stream: str = "posts",
    tweet_ids: Optional[Sequence[Any]] = None,
    items: Optional[Sequence[Dict[str, Any]]] = None,
    raw_x_response: Optional[Dict[str, Any]] = None,
    owner_handle: str = "",
    owner_user_id: str = "",
    bookmark_folder: str = "",
    since_id: str = "",
    oldest_id: str = "",
    next_pagination_token: Optional[str] = None,
    backfill_complete: Optional[bool] = None,
    hydrate: str = "auto",
    source: str = "grokbot",
    db_override: Optional[Path] = None,
    vault_override: Optional[Path] = None,
) -> Dict[str, Any]:
    t0 = time.time()
    cfg = load_config()
    eff_handle = (owner_handle or str(cfg.get("owner_handle") or "")).strip().lstrip("@")
    eff_uid = (owner_user_id or str(cfg.get("owner_user_id") or "")).strip()
    if (eff_handle and eff_handle != cfg.get("owner_handle")) or (eff_uid and eff_uid != cfg.get("owner_user_id")):
        if db_override is None and not os.environ.get("X_RESEARCH_DB"):
            save_config({"owner_handle": eff_handle or cfg.get("owner_handle", ""), "owner_user_id": eff_uid or cfg.get("owner_user_id", "")})

    normalized: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {}
    if isinstance(raw_x_response, dict):
        parsed_raw, meta = _parse_x_api_v2_response(raw_x_response)
        normalized.extend(parsed_raw)
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict):
                normalized.append(dict(it))
            elif isinstance(it, str):
                tid = extract_tweet_id(it)
                if tid:
                    normalized.append({"tweet_id": tid})
    if isinstance(tweet_ids, list):
        for x in tweet_ids:
            tid = extract_tweet_id(x)
            if tid:
                normalized.append({"tweet_id": tid})

    # Deduplicate within this batch while preserving richest dict
    by_id: Dict[str, Dict[str, Any]] = {}
    for rec in normalized:
        tid = extract_tweet_id(rec.get("tweet_id") or rec.get("id") or rec.get("url"))
        if not tid:
            continue
        rec["tweet_id"] = tid
        if tid not in by_id or len(str(rec.get("text") or "")) > len(str(by_id[tid].get("text") or "")):
            by_id[tid] = rec
    deduped = list(by_id.values())

    conn = open_db(db_override)
    inserted = 0
    updated = 0
    unhydrated_batch_ids: List[str] = []
    seen_ids: List[str] = []
    try:
        for rec in deduped:
            status, needs_hyd = _merge_and_upsert_item(
                conn,
                rec,
                stream=stream,
                owner_handle=eff_handle,
                bookmark_folder=bookmark_folder,
            )
            tid = rec["tweet_id"]
            seen_ids.append(tid)
            if status == "inserted":
                inserted += 1
            elif status == "updated":
                updated += 1
            if needs_hyd:
                unhydrated_batch_ids.append(tid)

        eff_next_tok = next_pagination_token
        if eff_next_tok is None and isinstance(meta, dict) and "next_token" in meta:
            eff_next_tok = str(meta.get("next_token") or "")
        _update_sync_state(
            conn,
            stream=stream,
            seen_ids=seen_ids,
            since_id=since_id or str(meta.get("newest_id") or ""),
            oldest_id=oldest_id or str(meta.get("oldest_id") or ""),
            next_pagination_token=eff_next_tok,
            backfill_complete=backfill_complete,
            source=source,
        )
        conn.commit()
    finally:
        conn.close()

    hyd_mode = (hydrate or "auto").strip().lower()
    hyd_res: Dict[str, Any] = {"hydrated": 0, "failed": 0, "needs_fallback_ids": [], "mode": hyd_mode}
    if unhydrated_batch_ids and hyd_mode != "none":
        if hyd_mode == "sync" or (hyd_mode == "auto" and len(unhydrated_batch_ids) <= 20):
            hyd_res = hydrate_pending(
                tweet_ids=unhydrated_batch_ids,
                limit=len(unhydrated_batch_ids),
                workers=6,
                export_after=True,
                db_override=db_override,
                vault_override=vault_override,
            )
            hyd_res["mode"] = "sync"
        elif hyd_mode in ("background", "auto"):
            spawned = _spawn_background_hydrator(db_override=db_override, vault_override=vault_override)
            hyd_res = {
                "mode": "background",
                "background_hydrator_spawned": spawned,
                "queued_for_hydration": len(unhydrated_batch_ids),
                "hydrated": 0,
                "failed": 0,
                "needs_fallback_ids": [],
            }
    elif deduped and hyd_mode != "none":
        # Inline-hydrated items (e.g. raw X API v2) -> refresh vault markdown
        try:
            export_vault(db_override=db_override, vault_override=vault_override)
        except Exception:
            pass

    dur_ms = int((time.time() - t0) * 1000)
    conn2 = open_db(db_override)
    try:
        conn2.execute(
            """
            INSERT INTO sync_runs (ts, stream, source, received_count, inserted_count, updated_count, hydrated_count, failed_count, duration_ms, note)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                utc_now(),
                stream,
                source,
                len(deduped),
                inserted,
                updated,
                int(hyd_res.get("hydrated") or 0),
                int(hyd_res.get("failed") or 0),
                dur_ms,
                f"folder={bookmark_folder}" if bookmark_folder else "",
            ),
        )
        conn2.commit()
        totals = _quick_totals(conn2)
    finally:
        conn2.close()

    return {
        "ok": True,
        "stream": stream,
        "received": len(deduped),
        "inserted": inserted,
        "updated": updated,
        "hydration": hyd_res,
        "totals": totals,
        "duration_ms": dur_ms,
    }


def _quick_totals(conn: sqlite3.Connection) -> Dict[str, int]:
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
            SUM(CASE WHEN action_status = 'inbox' THEN 1 ELSE 0 END) AS inbox
        FROM items
        """
    ).fetchone()
    return {k: int(row[k] or 0) for k in row.keys()}


def get_sync_state(db_override: Optional[Path] = None) -> Dict[str, Any]:
    cfg = load_config()
    conn = open_db(db_override)
    try:
        streams: Dict[str, Any] = {}
        for st in ("posts", "replies", "likes", "bookmarks"):
            r = conn.execute("SELECT * FROM sync_state WHERE stream = ?", (st,)).fetchone()
            streams[st] = dict(r) if r else {
                "stream": st,
                "since_id": "",
                "oldest_id": "",
                "next_pagination_token": "",
                "backfill_complete": 0,
                "total_ingested": 0,
                "last_sync_at": "",
                "last_sync_source": "",
                "last_error": "",
            }
        recent_like_ids = [
            r["tweet_id"]
            for r in conn.execute(
                "SELECT tweet_id FROM items WHERE in_likes = 1 ORDER BY first_seen_at DESC, CAST(tweet_id AS INTEGER) DESC LIMIT 200"
            ).fetchall()
        ]
        recent_bookmark_ids = [
            r["tweet_id"]
            for r in conn.execute(
                "SELECT tweet_id FROM items WHERE in_bookmarks = 1 ORDER BY first_seen_at DESC, CAST(tweet_id AS INTEGER) DESC LIMIT 200"
            ).fetchall()
        ]
        fallback_needed_ids = [
            r["tweet_id"]
            for r in conn.execute(
                "SELECT tweet_id FROM items WHERE hydrated = 2 AND text = '' ORDER BY CAST(tweet_id AS INTEGER) DESC LIMIT 50"
            ).fetchall()
        ]
        totals = _quick_totals(conn)
        recent_runs = [
            dict(r)
            for r in conn.execute("SELECT * FROM sync_runs ORDER BY run_id DESC LIMIT 10").fetchall()
        ]
    finally:
        conn.close()
    return {
        "ok": True,
        "owner_handle": str(cfg.get("owner_handle") or ""),
        "owner_user_id": str(cfg.get("owner_user_id") or ""),
        "db_path": str(resolve_db_path(db_override)),
        "vault_dir": str(resolve_vault_dir()),
        "totals": totals,
        "streams": streams,
        "recent_like_ids": recent_like_ids,
        "recent_bookmark_ids": recent_bookmark_ids,
        "fallback_needed_ids": fallback_needed_ids,
        "recent_runs": recent_runs,
    }


def _sanitize_fts_query(q: str) -> str:
    """Turn natural-language user query into safe FTS5 query string without syntax crashes."""
    s = (q or "").strip()
    if not s:
        return ""
    # Preserve explicit quoted phrases and simple alphanumeric terms; strip stray FTS operators
    tokens = re.findall(r'"[^"]+"|[\w.\-/]+', s)
    cleaned: List[str] = []
    for tok in tokens:
        if tok.startswith('"') and tok.endswith('"') and len(tok) > 2:
            cleaned.append(tok)
        else:
            t = tok.strip(".-/")
            if not t:
                continue
            if t.upper() in ("AND", "OR", "NOT", "NEAR"):
                continue
            if any(ch in t for ch in (".", "-", "/")):
                cleaned.append(f'"{t}"')
            else:
                cleaned.append(t)
    return " ".join(cleaned)


def _format_card(row: Dict[str, Any], include_raw: bool = False) -> Dict[str, Any]:
    streams: List[str] = []
    if row.get("in_posts"):
        streams.append("posts")
    if row.get("in_replies"):
        streams.append("replies")
    if row.get("in_likes"):
        streams.append("likes")
    if row.get("in_bookmarks"):
        streams.append("bookmarks")
    try:
        urls = json.loads(row.get("expanded_urls_json") or "[]")
    except Exception:
        urls = []
    try:
        folders = json.loads(row.get("bookmark_folders_json") or "[]")
    except Exception:
        folders = []
    try:
        parents = json.loads(row.get("parent_chain_json") or "[]")
    except Exception:
        parents = []
    try:
        media = json.loads(row.get("media_json") or "[]")
    except Exception:
        media = []

    card: Dict[str, Any] = {
        "tweet_id": row["tweet_id"],
        "url": row["url"],
        "kind": row["kind"],
        "streams": streams,
        "created_at": row["created_at"],
        "author_handle": row["author_handle"],
        "author_name": row["author_name"],
        "my_emojis": row["my_emojis_compact"] or row["my_emojis"],
        "my_emoji_count": row["my_emoji_count"],
        "my_note": row["my_note"],
        "signal_score": row["signal_score"],
        "text": row["text"],
        "auto_tags": [t for t in str(row.get("auto_tags") or "").split(",") if t],
        "bookmark_folders": folders,
        "expanded_urls": urls,
        "action_status": row["action_status"],
        "action_priority": row["action_priority"],
        "action_notes": row["action_notes"],
        "linked_project": row["linked_project"],
        "hydrated": row["hydrated"],
    }
    if row.get("article_title") or row.get("article_text"):
        card["article"] = {"title": row["article_title"], "text": row["article_text"][:2000]}
    if row.get("quoted_tweet_id") or row.get("quoted_text"):
        card["quoted"] = {
            "tweet_id": row["quoted_tweet_id"],
            "author": row["quoted_author"],
            "author_name": row["quoted_author_name"],
            "url": row["quoted_url"],
            "text": row["quoted_text"],
        }
    if row.get("reply_to_tweet_id") or row.get("reply_to_text"):
        card["reply_to"] = {
            "tweet_id": row["reply_to_tweet_id"],
            "author": row["reply_to_author"],
            "text": row["reply_to_text"],
            "parent_chain": parents,
        }
    if row.get("card_title") or row.get("card_domain"):
        card["link_card"] = {
            "title": row["card_title"],
            "description": row["card_description"],
            "domain": row["card_domain"],
            "url": row["card_url"],
        }
    if media:
        card["media"] = media
    if include_raw and row.get("raw_json"):
        card["raw_json"] = row["raw_json"]
    return card


def search_items(
    *,
    query: str = "",
    emoji: str = "",
    stream: str = "all",
    author: str = "",
    domain: str = "",
    tag: str = "",
    bookmark_folder: str = "",
    action_status: str = "all",
    min_signal: int = 0,
    has_note: bool = False,
    since_date: str = "",
    until_date: str = "",
    sort: str = "relevance",
    limit: int = 25,
    offset: int = 0,
    db_override: Optional[Path] = None,
) -> Dict[str, Any]:
    lim = max(1, min(int(limit or 25), 100))
    off = max(0, int(offset or 0))
    # Auto-detect if user put emojis inside `query`
    q_raw = (query or "").strip()
    eff_emoji = (emoji or "").strip()
    if q_raw and not eff_emoji:
        found_em = EMOJI_RE.findall(q_raw)
        if found_em:
            eff_emoji = "".join(found_em)
            q_raw = EMOJI_RE.sub(" ", q_raw).strip()

    fts_q = _sanitize_fts_query(q_raw)
    where_clauses: List[str] = []
    params: List[Any] = []

    st = (stream or "all").strip().lower()
    if st in ("posts", "post"):
        where_clauses.append("i.in_posts = 1")
    elif st in ("quotes", "quote"):
        where_clauses.append("(i.kind = 'quote' OR i.quoted_tweet_id != '')")
    elif st in ("replies", "reply", "comments"):
        where_clauses.append("i.in_replies = 1")
    elif st in ("likes", "like"):
        where_clauses.append("i.in_likes = 1")
    elif st in ("bookmarks", "bookmark"):
        where_clauses.append("i.in_bookmarks = 1")

    if eff_emoji:
        # Match compact emoji sequence (e.g. "👍👍" matches "👍👍", "👍" matches any post with 👍)
        em_clean = strip_variation_selectors(eff_emoji.replace(" ", ""))
        where_clauses.append("(REPLACE(REPLACE(i.my_emojis_compact, char(65039), ''), char(65038), '') LIKE ? OR i.text LIKE ?)")
        params.extend([f"%{em_clean}%", f"%{eff_emoji}%"])

    if author:
        a = author.strip().lstrip("@")
        where_clauses.append("(i.author_handle LIKE ? OR i.quoted_author LIKE ? OR i.reply_to_author LIKE ?)")
        params.extend([f"%{a}%", f"%{a}%", f"%{a}%"])

    if domain:
        d = domain.strip().lower()
        where_clauses.append("(i.domains_text LIKE ? OR i.expanded_urls_json LIKE ?)")
        params.extend([f"%{d}%", f"%{d}%"])

    if tag:
        tg = tag.strip().lower().lstrip("#")
        where_clauses.append("(',' || i.auto_tags || ',') LIKE ?")
        params.append(f"%,{tg},%")

    if bookmark_folder:
        where_clauses.append("i.bookmark_folders_json LIKE ?")
        params.append(f"%{bookmark_folder.strip()}%")

    act = (action_status or "all").strip().lower()
    if act and act != "all":
        where_clauses.append("i.action_status = ?")
        params.append(act)

    if min_signal and int(min_signal) > 0:
        where_clauses.append("i.signal_score >= ?")
        params.append(int(min_signal))

    if has_note:
        where_clauses.append("i.my_note != ''")

    if since_date:
        where_clauses.append("i.created_at >= ?")
        params.append(since_date.strip())

    if until_date:
        u = until_date.strip()
        if len(u) == 10:
            u = u + "T23:59:59Z"
        where_clauses.append("i.created_at <= ?")
        params.append(u)

    conn = open_db(db_override)
    try:
        where_sql = (" AND ".join(where_clauses)) if where_clauses else "1=1"
        if fts_q:
            order_sql = {
                "newest": "i.created_ts DESC, CAST(i.tweet_id AS INTEGER) DESC",
                "oldest": "i.created_ts ASC, CAST(i.tweet_id AS INTEGER) ASC",
                "signal": "i.signal_score DESC, i.created_ts DESC",
            }.get(sort, "bm25(items_fts) ASC, i.signal_score DESC, i.created_ts DESC")
            sql = f"""
                SELECT i.*, bm25(items_fts) AS rank
                FROM items_fts
                JOIN items i ON i.rowid = items_fts.rowid
                WHERE items_fts MATCH ? AND {where_sql}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
            """
            count_sql = f"""
                SELECT COUNT(*)
                FROM items_fts
                JOIN items i ON i.rowid = items_fts.rowid
                WHERE items_fts MATCH ? AND {where_sql}
            """
            rows = conn.execute(sql, [fts_q] + params + [lim, off]).fetchall()
            total_matches = conn.execute(count_sql, [fts_q] + params).fetchone()[0]
        else:
            order_sql = {
                "oldest": "i.created_ts ASC, CAST(i.tweet_id AS INTEGER) ASC",
                "signal": "i.signal_score DESC, i.created_ts DESC, CAST(i.tweet_id AS INTEGER) DESC",
            }.get(sort, "i.created_ts DESC, CAST(i.tweet_id AS INTEGER) DESC")
            sql = f"SELECT i.* FROM items i WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?"
            count_sql = f"SELECT COUNT(*) FROM items i WHERE {where_sql}"
            rows = conn.execute(sql, params + [lim, off]).fetchall()
            total_matches = conn.execute(count_sql, params).fetchone()[0]

        results = [_format_card(dict(r)) for r in rows]
        totals = _quick_totals(conn)
    finally:
        conn.close()

    return {
        "ok": True,
        "query": query,
        "emoji_filter": eff_emoji,
        "stream": st,
        "total_matches": int(total_matches),
        "returned": len(results),
        "vault_totals": totals,
        "results": results,
    }


def get_item(tweet_id: str, *, include_raw: bool = False, db_override: Optional[Path] = None) -> Dict[str, Any]:
    tid = extract_tweet_id(tweet_id)
    if not tid:
        return {"ok": False, "error": "Invalid tweet_id"}
    conn = open_db(db_override)
    try:
        row = conn.execute("SELECT * FROM items WHERE tweet_id = ?", (tid,)).fetchone()
        if not row:
            return {"ok": False, "error": f"Tweet {tid} not found in X Research Vault"}
        return {"ok": True, "item": _format_card(dict(row), include_raw=include_raw)}
    finally:
        conn.close()


def triage_items(
    *,
    tweet_ids: Sequence[str],
    action_status: Optional[str] = None,
    action_priority: Optional[str] = None,
    action_notes: Optional[str] = None,
    linked_project: Optional[str] = None,
    add_tags: Optional[Sequence[str]] = None,
    life_os_slug: Optional[str] = None,
    cortex_memory_id: Optional[int] = None,
    db_override: Optional[Path] = None,
    vault_override: Optional[Path] = None,
) -> Dict[str, Any]:
    valid_statuses = {"inbox", "triaged", "actioned", "archived", "dismissed"}
    if action_status is not None and action_status not in valid_statuses:
        return {"ok": False, "error": f"Invalid action_status '{action_status}'. Must be one of {sorted(valid_statuses)}"}
    clean_ids = _dedupe_str_list(extract_tweet_id(x) for x in tweet_ids)
    if not clean_ids:
        return {"ok": False, "error": "At least one valid tweet_id is required"}

    conn = open_db(db_override)
    updated: List[str] = []
    missing: List[str] = []
    try:
        for tid in clean_ids:
            row = conn.execute("SELECT * FROM items WHERE tweet_id = ?", (tid,)).fetchone()
            if not row:
                missing.append(tid)
                continue
            cur = dict(row)
            sets: List[str] = ["updated_at = ?"]
            vals: List[Any] = [utc_now()]
            if action_status is not None:
                sets.append("action_status = ?")
                vals.append(action_status)
            if action_priority is not None:
                sets.append("action_priority = ?")
                vals.append(action_priority)
            if action_notes is not None:
                sets.append("action_notes = ?")
                vals.append(action_notes)
            if linked_project is not None:
                sets.append("linked_project = ?")
                vals.append(linked_project)
            if life_os_slug is not None:
                sets.append("life_os_slug = ?")
                vals.append(life_os_slug)
            if cortex_memory_id is not None:
                sets.append("cortex_memory_id = ?")
                vals.append(int(cortex_memory_id))
            if add_tags:
                existing_tags = [t.strip().lower() for t in str(cur.get("auto_tags") or "").split(",") if t.strip()]
                merged_tags = _dedupe_str_list(existing_tags + [str(t).strip().lower().lstrip("#") for t in add_tags if str(t).strip()])
                sets.append("auto_tags = ?")
                vals.append(",".join(merged_tags))
            vals.append(tid)
            conn.execute(f"UPDATE items SET {', '.join(sets)} WHERE tweet_id = ?", vals)
            updated.append(tid)
        conn.commit()
    finally:
        conn.close()

    if updated:
        try:
            export_vault(db_override=db_override, vault_override=vault_override)
        except Exception:
            pass
    return {"ok": True, "updated": updated, "missing": missing}


def get_stats(db_override: Optional[Path] = None) -> Dict[str, Any]:
    conn = open_db(db_override)
    try:
        totals = _quick_totals(conn)
        top_emojis = [
            {"emoji": r["em"], "count": r["cnt"]}
            for r in conn.execute(
                "SELECT REPLACE(REPLACE(my_emojis_compact, char(65039), ''), char(65038), '') AS em, COUNT(*) AS cnt "
                "FROM items WHERE my_emojis_compact != '' GROUP BY em ORDER BY cnt DESC LIMIT 20"
            ).fetchall()
        ]
        top_quoted = [
            {"author": r["quoted_author"], "count": r["cnt"]}
            for r in conn.execute(
                "SELECT quoted_author, COUNT(*) AS cnt FROM items WHERE quoted_author != '' GROUP BY quoted_author ORDER BY cnt DESC LIMIT 15"
            ).fetchall()
        ]
        status_counts = {
            r["action_status"]: r["cnt"]
            for r in conn.execute("SELECT action_status, COUNT(*) AS cnt FROM items GROUP BY action_status").fetchall()
        }
        # Tag & domain frequency
        tag_freq: Dict[str, int] = {}
        dom_freq: Dict[str, int] = {}
        folder_freq: Dict[str, int] = {}
        for r in conn.execute("SELECT auto_tags, domains_text, bookmark_folders_json FROM items").fetchall():
            for t in str(r["auto_tags"] or "").split(","):
                t = t.strip()
                if t:
                    tag_freq[t] = tag_freq.get(t, 0) + 1
            for d in str(r["domains_text"] or "").split():
                d = d.strip()
                if d:
                    dom_freq[d] = dom_freq.get(d, 0) + 1
            try:
                for f in json.loads(r["bookmark_folders_json"] or "[]"):
                    if f:
                        folder_freq[f] = folder_freq.get(f, 0) + 1
            except Exception:
                pass
        sync_rows = [dict(r) for r in conn.execute("SELECT * FROM sync_state ORDER BY stream").fetchall()]
        date_span = conn.execute(
            "SELECT MIN(created_at) AS oldest, MAX(created_at) AS newest FROM items WHERE created_at != ''"
        ).fetchone()
    finally:
        conn.close()

    return {
        "ok": True,
        "totals": totals,
        "date_span": {"oldest": date_span["oldest"] or "", "newest": date_span["newest"] or ""},
        "action_status_counts": status_counts,
        "top_emojis": top_emojis,
        "top_tags": [{"tag": k, "count": v} for k, v in sorted(tag_freq.items(), key=lambda kv: -kv[1])[:25]],
        "top_domains": [{"domain": k, "count": v} for k, v in sorted(dom_freq.items(), key=lambda kv: -kv[1])[:20]],
        "top_quoted_authors": top_quoted,
        "bookmark_folders": [{"folder": k, "count": v} for k, v in sorted(folder_freq.items(), key=lambda kv: -kv[1])],
        "sync_state": sync_rows,
    }


# ---------------------------------------------------------------------------
# Official X Data Archive Importer (`tweets.js`, `like.js`)
# ---------------------------------------------------------------------------

def import_x_archive(
    archive_path: str,
    *,
    hydrate: str = "background",
    db_override: Optional[Path] = None,
    vault_override: Optional[Path] = None,
) -> Dict[str, Any]:
    """Import official X Data Archive `tweets.js` / `like.js` (or directory containing them)."""
    p = Path(archive_path).expanduser()
    if not p.exists():
        return {"ok": False, "error": f"Path not found: {p}"}
    files: List[Tuple[str, Path]] = []
    if p.is_dir():
        for name, st in (("tweets.js", "posts"), ("tweet.js", "posts"), ("like.js", "likes")):
            for cand in (p / name, p / "data" / name):
                if cand.exists():
                    files.append((st, cand))
    else:
        st = "likes" if "like" in p.name.lower() else "posts"
        files.append((st, p))

    if not files:
        return {"ok": False, "error": f"No tweets.js or like.js found under {p}"}

    summary: List[Dict[str, Any]] = []
    for st, fp in files:
        raw = fp.read_text(encoding="utf-8", errors="replace").strip()
        eq = raw.find("=")
        if eq != -1 and eq < 120:
            raw = raw[eq + 1 :].strip().rstrip(";")
        arr = json.loads(raw)
        items: List[Dict[str, Any]] = []
        for entry in arr:
            if not isinstance(entry, dict):
                continue
            if st == "likes" and isinstance(entry.get("like"), dict):
                lk = entry["like"]
                tid = extract_tweet_id(lk.get("tweetId") or lk.get("expandedUrl"))
                if tid:
                    items.append({"tweet_id": tid, "text": str(lk.get("fullText") or ""), "hydrated": 0})
            else:
                tw = entry.get("tweet") if isinstance(entry.get("tweet"), dict) else entry
                tid = extract_tweet_id(tw.get("id_str") or tw.get("id"))
                if not tid:
                    continue
                urls = [
                    str(u.get("expanded_url") or "")
                    for u in ((tw.get("entities") or {}).get("urls") or [])
                    if isinstance(u, dict) and u.get("expanded_url")
                ]
                quoted_id = ""
                for u in urls:
                    if ("x.com/" in u or "twitter.com/" in u) and "/status/" in u:
                        qid = extract_tweet_id(u)
                        if qid and qid != tid:
                            quoted_id = qid
                            break
                items.append({
                    "tweet_id": tid,
                    "created_at": tw.get("created_at") or "",
                    "text": str(tw.get("full_text") or tw.get("text") or ""),
                    "reply_to_tweet_id": str(tw.get("in_reply_to_status_id_str") or ""),
                    "reply_to_author": str(tw.get("in_reply_to_screen_name") or ""),
                    "quoted_tweet_id": quoted_id,
                    "expanded_urls": [u for u in urls if not ("t.co/" in u)],
                    "hydrated": 0,  # Hydrate via FxTwitter to pull full quoted/parent text!
                })
        res = ingest_batch(
            stream=st,
            items=items,
            hydrate=hydrate,
            backfill_complete=True,
            source="archive",
            db_override=db_override,
            vault_override=vault_override,
        )
        summary.append({"file": str(fp), "stream": st, "received": res["received"], "inserted": res["inserted"], "updated": res["updated"]})
    return {"ok": True, "imported": summary}


# ---------------------------------------------------------------------------
# Obsidian / Cortex-Vault Markdown Mirror
# ---------------------------------------------------------------------------

def _md_escape_inline(text: str, max_len: int = 280) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) > max_len:
        s = s[: max_len - 1] + "…"
    return s.replace("|", "\\|")


def _render_item_md(row: Dict[str, Any]) -> str:
    streams = []
    if row["in_posts"]:
        streams.append("post")
    if row["in_replies"]:
        streams.append("reply")
    if row["in_bookmarks"]:
        streams.append("bookmark")
    if row["in_likes"]:
        streams.append("like")
    date_s = (row["created_at"] or "")[:10] or "undated"
    em = row["my_emojis_compact"] or ""
    badge = f"{em} " if em else ""
    tags = " ".join(f"`#{t}`" for t in str(row.get("auto_tags") or "").split(",") if t)
    lines = [
        f"### {badge}[{date_s} · {', '.join(streams)} · sig {row['signal_score']}]({row['url']})",
    ]
    meta_bits = [f"status: `{row['action_status']}`"]
    if row.get("action_priority"):
        meta_bits.append(f"priority: `{row['action_priority']}`")
    if row.get("linked_project"):
        meta_bits.append(f"project: `{row['linked_project']}`")
    if tags:
        meta_bits.append(tags)
    lines.append("- " + " · ".join(meta_bits))
    if row.get("my_note"):
        lines.append(f"- **My note:** {row['my_note']}")
    elif row.get("text") and row["kind"] == "external":
        lines.append(f"- **@{row['author_handle']}:** {_md_escape_inline(row['text'], 500)}")
    elif row.get("text") and not em:
        lines.append(f"- **Post:** {_md_escape_inline(row['text'], 500)}")
    if row.get("quoted_text"):
        qa = row.get("quoted_author") or "quoted"
        qu = row.get("quoted_url") or row["url"]
        lines.append(f"- **Quoted [@{qa}]({qu}):** {_md_escape_inline(row['quoted_text'], 600)}")
    if row.get("reply_to_text"):
        ra = row.get("reply_to_author") or "parent"
        lines.append(f"- **Replying to @{ra}:** {_md_escape_inline(row['reply_to_text'], 500)}")
    if row.get("article_title"):
        lines.append(f"- **X Article:** {row['article_title']}")
    if row.get("card_title"):
        lines.append(f"- **Link Card ({row['card_domain']}):** {row['card_title']} — {_md_escape_inline(row['card_description'], 200)}")
    try:
        urls = json.loads(row.get("expanded_urls_json") or "[]")
    except Exception:
        urls = []
    ext_urls = [u for u in urls if "x.com/" not in u and "twitter.com/" not in u][:5]
    if ext_urls:
        lines.append("- **Links:** " + " · ".join(ext_urls))
    if row.get("action_notes"):
        lines.append(f"- **Action notes:** {row['action_notes']}")
    lines.append("")
    return "\n".join(lines)


def _write_if_changed(path: Path, text: str) -> None:
    """Leave an identical file alone, so file sync and Obsidian only see the months that changed."""
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except (OSError, UnicodeDecodeError):
        pass
    path.write_text(text, encoding="utf-8")


def export_vault(
    *,
    db_override: Optional[Path] = None,
    vault_override: Optional[Path] = None,
) -> Dict[str, Any]:
    """Export searchable Obsidian/Cortex-Vault Markdown views from x_research.db."""
    vdir = resolve_vault_dir(vault_override)
    monthly_dir = vdir / "Monthly"
    vdir.mkdir(parents=True, exist_ok=True)
    monthly_dir.mkdir(parents=True, exist_ok=True)

    stats = get_stats(db_override=db_override)
    totals = stats["totals"]
    conn = open_db(db_override)
    try:
        inbox_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM items
                WHERE action_status = 'inbox' AND hydrated = 1
                ORDER BY signal_score DESC, created_ts DESC
                LIMIT 150
                """
            ).fetchall()
        ]
        all_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM items WHERE hydrated = 1 ORDER BY created_ts DESC, CAST(tweet_id AS INTEGER) DESC"
            ).fetchall()
        ]
    finally:
        conn.close()

    # 1. README.md Dashboard
    readme_lines = [
        "# X Research Vault",
        "",
        f"> Auto-synced from `x_research.db` · Updated `{utc_now()}`",
        "",
        "## Overview",
        f"- **Total indexed:** `{totals['total']}` (Hydrated: `{totals['hydrated']}`, Pending: `{totals['pending_hydration']}`, Untriaged Inbox: `{totals['inbox']}`)",
        f"- **Streams:** Posts/Quotes `{totals['posts']}` · Replies `{totals['replies']}` · Bookmarks `{totals['bookmarks']}` · Likes `{totals['likes']}`",
        f"- **Date span:** `{stats['date_span']['oldest'][:10] or '—'}` -> `{stats['date_span']['newest'][:10] or '—'}`",
        "",
        "## Top Emoji Signals",
    ]
    for e in stats["top_emojis"][:12]:
        readme_lines.append(f"- {e['emoji']} — `{e['count']}`")
    readme_lines.extend(["", "## Top Technical Topics"])
    for t in stats["top_tags"][:18]:
        readme_lines.append(f"- `#{t['tag']}` — `{t['count']}`")
    readme_lines.extend(["", "## Top Domains"])
    for d in stats["top_domains"][:12]:
        readme_lines.append(f"- `{d['domain']}` — `{d['count']}`")
    readme_lines.extend(["", "## Views", "- [[Inbox]] — Top untriaged high-signal discoveries", ""])
    (vdir / "README.md").write_text("\n".join(readme_lines), encoding="utf-8")

    # 2. Inbox.md (Highest-signal untriaged queue)
    inbox_lines = [
        "# X Research Inbox (High-Signal Action Queue)",
        "",
        f"> Showing top `{len(inbox_rows)}` untriaged items sorted by signal score + recency · Updated `{utc_now()}`",
        "",
    ]
    for r in inbox_rows:
        inbox_lines.append(_render_item_md(r))
    (vdir / "Inbox.md").write_text("\n".join(inbox_lines), encoding="utf-8")

    # 3. Monthly Archives (YYYY-MM.md)
    by_month: Dict[str, List[Dict[str, Any]]] = {}
    for r in all_rows:
        ym = (r["created_at"] or "")[:7]
        if not re.match(r"^\d{4}-\d{2}$", ym):
            ym = "undated"
        by_month.setdefault(ym, []).append(r)

    months_written: List[str] = []
    for ym, rows in sorted(by_month.items(), reverse=True):
        mlines = [f"# X Research Archive — {ym}", "", f"> `{len(rows)}` hydrated items", ""]
        for r in rows:
            mlines.append(_render_item_md(r))
        _write_if_changed(monthly_dir / f"{ym}.md", "\n".join(mlines))
        months_written.append(ym)

    return {
        "ok": True,
        "vault_dir": str(vdir),
        "inbox_exported": len(inbox_rows),
        "monthly_files": len(months_written),
        "months": months_written[:12],
    }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Sovereign X Research Vault CLI")
    parser.add_argument("--db", default="", help="Override SQLite DB path")
    parser.add_argument("--vault-dir", default="", help="Override Markdown vault directory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_cfg = sub.add_parser("configure", help="Save X Research Vault owner handle / user ID")
    p_cfg.add_argument("--handle", default="")
    p_cfg.add_argument("--user-id", default="")

    sub.add_parser("state", help="Show sync watermarks and queue state")
    sub.add_parser("stats", help="Show vault KPIs, emojis, tags, and domains")

    p_ing = sub.add_parser("ingest", help="Ingest tweet IDs, items, or raw X API v2 JSON from file or stdin")
    p_ing.add_argument("--stream", default="posts", choices=["posts", "replies", "likes", "bookmarks"])
    p_ing.add_argument("--file", default="-", help="JSON file path or '-' for stdin")
    p_ing.add_argument("--hydrate", default="auto", choices=["auto", "sync", "background", "none"])
    p_ing.add_argument("--folder", default="")

    p_hyd = sub.add_parser("hydrate", help="Hydrate pending tweet IDs via free FxTwitter API")
    p_hyd.add_argument("--limit", type=int, default=200)
    p_hyd.add_argument("--all", action="store_true", help="Loop until all pending items are hydrated")
    p_hyd.add_argument("--workers", type=int, default=6)
    p_hyd.add_argument("--force", action="store_true")

    p_sea = sub.add_parser("search", help="Full-text + emoji + stream search")
    p_sea.add_argument("query", nargs="?", default="")
    p_sea.add_argument("--emoji", default="")
    p_sea.add_argument("--stream", default="all")
    p_sea.add_argument("--author", default="")
    p_sea.add_argument("--domain", default="")
    p_sea.add_argument("--tag", default="")
    p_sea.add_argument("--status", default="all")
    p_sea.add_argument("--min-signal", type=int, default=0)
    p_sea.add_argument("--has-note", action="store_true")
    p_sea.add_argument("--since", default="")
    p_sea.add_argument("--until", default="")
    p_sea.add_argument("--sort", default="relevance")
    p_sea.add_argument("--limit", type=int, default=20)

    p_get = sub.add_parser("get", help="Fetch one item by tweet ID")
    p_get.add_argument("tweet_id")

    p_tri = sub.add_parser("triage", help="Update action status/priority/notes on tweet IDs")
    p_tri.add_argument("tweet_ids", nargs="+")
    p_tri.add_argument("--status", default=None)
    p_tri.add_argument("--priority", default=None)
    p_tri.add_argument("--notes", default=None)
    p_tri.add_argument("--project", default=None)
    p_tri.add_argument("--add-tag", action="append", default=[])

    p_imp = sub.add_parser("import-archive", help="Import official X Data Archive tweets.js / like.js")
    p_imp.add_argument("path")
    p_imp.add_argument("--hydrate", default="background", choices=["auto", "sync", "background", "none"])

    sub.add_parser("export-vault", help="Regenerate Obsidian/Cortex-Vault Markdown mirror")

    args = parser.parse_args(argv)
    db_ov = Path(args.db) if args.db else None
    v_ov = Path(args.vault_dir) if args.vault_dir else None

    if args.cmd == "configure":
        out = save_config({"owner_handle": args.handle or None, "owner_user_id": args.user_id or None})
    elif args.cmd == "state":
        out = get_sync_state(db_override=db_ov)
    elif args.cmd == "stats":
        out = get_stats(db_override=db_ov)
    elif args.cmd == "ingest":
        raw_txt = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
        payload = json.loads(raw_txt)
        if isinstance(payload, list):
            if payload and isinstance(payload[0], dict):
                out = ingest_batch(stream=args.stream, items=payload, bookmark_folder=args.folder, hydrate=args.hydrate, db_override=db_ov, vault_override=v_ov)
            else:
                out = ingest_batch(stream=args.stream, tweet_ids=payload, bookmark_folder=args.folder, hydrate=args.hydrate, db_override=db_ov, vault_override=v_ov)
        elif isinstance(payload, dict) and "data" in payload:
            out = ingest_batch(stream=args.stream, raw_x_response=payload, bookmark_folder=args.folder, hydrate=args.hydrate, db_override=db_ov, vault_override=v_ov)
        elif isinstance(payload, dict):
            out = ingest_batch(
                stream=str(payload.get("stream") or args.stream),
                tweet_ids=payload.get("tweet_ids"),
                items=payload.get("items"),
                raw_x_response=payload.get("raw_x_response"),
                bookmark_folder=str(payload.get("bookmark_folder") or args.folder),
                hydrate=str(payload.get("hydrate") or args.hydrate),
                db_override=db_ov,
                vault_override=v_ov,
            )
        else:
            out = {"ok": False, "error": "Unsupported JSON input"}
    elif args.cmd == "hydrate":
        if args.all:
            out = hydrate_all(workers=args.workers, force=args.force, db_override=db_ov, vault_override=v_ov)
        else:
            out = hydrate_pending(limit=args.limit, workers=args.workers, force=args.force, db_override=db_ov, vault_override=v_ov)
    elif args.cmd == "search":
        out = search_items(
            query=args.query,
            emoji=args.emoji,
            stream=args.stream,
            author=args.author,
            domain=args.domain,
            tag=args.tag,
            action_status=args.status,
            min_signal=args.min_signal,
            has_note=args.has_note,
            since_date=args.since,
            until_date=args.until,
            sort=args.sort,
            limit=args.limit,
            db_override=db_ov,
        )
    elif args.cmd == "get":
        out = get_item(args.tweet_id, db_override=db_ov)
    elif args.cmd == "triage":
        out = triage_items(
            tweet_ids=args.tweet_ids,
            action_status=args.status,
            action_priority=args.priority,
            action_notes=args.notes,
            linked_project=args.project,
            add_tags=args.add_tag,
            db_override=db_ov,
            vault_override=v_ov,
        )
    elif args.cmd == "import-archive":
        out = import_x_archive(args.path, hydrate=args.hydrate, db_override=db_ov, vault_override=v_ov)
    elif args.cmd == "export-vault":
        out = export_vault(db_override=db_ov, vault_override=v_ov)
    else:
        out = {"ok": False, "error": f"Unknown command: {args.cmd}"}

    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out.get("ok", True) is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
