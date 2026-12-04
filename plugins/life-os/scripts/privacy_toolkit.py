#!/usr/bin/env python3
"""
Sovereign Privacy Sweep Local Helper Toolkit (Zero External Dependencies, Python 3.9+).

Subcommands:
  sync-datasets     Download & cache live open-source datasets (JustDeleteMe, JustGetMyData,
                    California CPPA Data Broker Registry CSV) into ~/.gemini/cortex/privacy_datasets/.
  lookup <query>    Resolve any domain/company/broker against cached JustDeleteMe, JustGetMyData,
                    CA Data Broker Registry (600+ brokers), PeopleConnect/LTVCO affiliate map,
                    and optional live Datenanfragen CDB lookup (--live-cdb).
  check-rfc8058     Deterministic RFC 8058 safety gate (SPF/DKIM/DMARC alignment + DKIM h= header
                    coverage + SSRF/private-IP blocking). Dry-run by default; requires --execute
                    for cookie-less zero-redirect HTTPS POST List-Unsubscribe=One-Click.
  audit-1password   Read-only Login metadata audit via 1Password op / op-bot (NEVER reads
                    passwords) joined against cached JustDeleteMe + JustGetMyData datasets.
  check-deadlines   Print cross-pillar executive status from ~/.gemini/cortex/privacy_cases.db.
"""
from __future__ import annotations

import argparse
import csv
import ipaddress
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email import policy
from email.parser import HeaderParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import _op_helper

DEFAULT_DATA_DIR = Path(
    os.environ.get("LIFE_OS_DATA_DIR")
    or os.environ.get("PRIVACY_COUNSEL_DATA_DIR")
    or os.path.expanduser("~/.gemini/cortex")
)
DATASET_DIR = DEFAULT_DATA_DIR / "privacy_datasets"
UA = "Antigravity-PrivacySweep/3.0 (+local-first)"
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")

JDM_URL = "https://raw.githubusercontent.com/jdm-contrib/jdm/master/_data/sites.json"
JGMD_URL = "https://raw.githubusercontent.com/daviddavo/jgmd/master/_data/sites.json"
CA_REGISTRY_REPO_URL = "https://github.com/delistmydata/ca-data-broker-registry"
CA_REGISTRY_FALLBACK = "https://raw.githubusercontent.com/delistmydata/ca-data-broker-registry/main/ca_data_broker_registry_2026-09-01.csv"
DATENANFRAGEN_BASE = "https://raw.githubusercontent.com/datenanfragen/data/master/companies/{slug}.json"

# Fallback people-search affiliate conglomerates when broker_umbrellas.json is unavailable
_FALLBACK_AFFILIATE_FAMILIES: Dict[str, Dict[str, Any]] = {
    "peopleconnect": {
        "network": "PeopleConnect (The Control Group)",
        "unified_optout_url": "https://suppression.peopleconnect.us",
        "members": [
            "intelius", "truthfinder", "instantcheckmate", "instant checkmate",
            "ussearch", "classmates", "zabasearch", "peopleconnect",
        ],
        "notes": "Single email-verified suppression covers all listed sibling sites (no CAPTCHA or phone call).",
    },
    "ltvco": {
        "network": "LTVCO (The Lifetime Value Co.)",
        "unified_optout_url": "https://www.beenverified.com/f/optout/search",
        "members": [
            "beenverified", "peoplelooker", "neighborwho", "ownerly",
            "numberguru", "peoplewhiz", "ltvco",
        ],
        "notes": "Separate corporate family from PeopleConnect; submit via BeenVerified opt-out center.",
    },
}


def _load_affiliate_families() -> Dict[str, Dict[str, Any]]:
    dataset_path = PLUGIN_ROOT / "datasets" / "broker_umbrellas.json"
    if not dataset_path.is_file():
        return dict(_FALLBACK_AFFILIATE_FAMILIES)
    try:
        payload = json.loads(dataset_path.read_text(encoding="utf-8"))
        umbrellas = payload.get("umbrellas") or {}
        brokers = payload.get("brokers") or []
        if not isinstance(umbrellas, dict) or not umbrellas:
            return dict(_FALLBACK_AFFILIATE_FAMILIES)
        families: Dict[str, Dict[str, Any]] = {}
        members_by_umb: Dict[str, set] = {}
        for u_key in umbrellas:
            members_by_umb[u_key] = {u_key.lower()}
        for b in brokers:
            if not isinstance(b, dict):
                continue
            umb = (b.get("parent_umbrella") or "").strip()
            if umb not in members_by_umb:
                continue
            b_name = (b.get("name") or "").strip().lower()
            b_dom = re.sub(r"^www\.", "", re.sub(r"^https?://", "", (b.get("domain") or "").strip().lower()).split("/")[0])
            if b_name:
                members_by_umb[umb].add(b_name)
            if b_dom:
                members_by_umb[umb].add(b_dom)
                stem = b_dom.split(".")[0]
                if len(stem) >= 4:
                    members_by_umb[umb].add(stem)
        for u_key, meta in umbrellas.items():
            if not isinstance(meta, dict):
                continue
            families[u_key.lower()] = {
                "network": u_key,
                "unified_optout_url": meta.get("unified_optout_url", ""),
                "dpo_email": meta.get("dpo_email", ""),
                "members": sorted(members_by_umb.get(u_key, set())),
                "notes": meta.get("notes", ""),
            }
        return families or dict(_FALLBACK_AFFILIATE_FAMILIES)
    except Exception:
        return dict(_FALLBACK_AFFILIATE_FAMILIES)


AFFILIATE_FAMILIES: Dict[str, Dict[str, Any]] = _load_affiliate_families()


def _http_get_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def cmd_sync_datasets(_args: argparse.Namespace) -> int:
    DATASET_DIR.mkdir(parents=True, exist_ok=True)
    report: Dict[str, Any] = {"dataset_dir": str(DATASET_DIR), "synced_at": datetime.now().astimezone().isoformat(), "datasets": {}}

    # 1. JustDeleteMe (jdm-contrib/jdm)
    try:
        jdm_raw = _http_get_text(JDM_URL)
        jdm_data = json.loads(jdm_raw)
        (DATASET_DIR / "jdm_sites.json").write_text(jdm_raw, encoding="utf-8")
        report["datasets"]["justdeleteme"] = {"status": "ok", "entries": len(jdm_data), "source": JDM_URL}
    except Exception as exc:
        report["datasets"]["justdeleteme"] = {"status": "error", "error": str(exc)}

    # 2. JustGetMyData (daviddavo/jgmd)
    try:
        jgmd_raw = _http_get_text(JGMD_URL)
        jgmd_data = json.loads(jgmd_raw)
        (DATASET_DIR / "jgmd_sites.json").write_text(jgmd_raw, encoding="utf-8")
        report["datasets"]["justgetmydata"] = {"status": "ok", "entries": len(jgmd_data), "source": JGMD_URL}
    except Exception as exc:
        report["datasets"]["justgetmydata"] = {"status": "error", "error": str(exc)}

    # 3. California CPPA Data Broker Registry CSV (auto-detect latest snapshot)
    ca_url = CA_REGISTRY_FALLBACK
    try:
        repo_html = _http_get_text(CA_REGISTRY_REPO_URL, timeout=12)
        csvs = sorted(set(re.findall(r"ca_data_broker_registry_\d{4}-\d{2}-\d{2}\.csv", repo_html)))
        if csvs:
            ca_url = f"https://raw.githubusercontent.com/delistmydata/ca-data-broker-registry/main/{csvs[-1]}"
    except Exception:
        pass

    try:
        ca_raw = _http_get_text(ca_url)
        (DATASET_DIR / "ca_data_broker_registry.csv").write_text(ca_raw, encoding="utf-8")
        reader = csv.DictReader(ca_raw.lstrip("\ufeff").splitlines())
        row_count = sum(1 for _ in reader)
        report["datasets"]["ca_data_broker_registry"] = {"status": "ok", "brokers": row_count, "source": ca_url}
    except Exception as exc:
        report["datasets"]["ca_data_broker_registry"] = {"status": "error", "error": str(exc)}

    print(json.dumps(report, indent=2))
    return 0


def _norm_domain(s: str) -> str:
    s = (s or "").strip().lower()
    s = re.sub(r"^https?://", "", s)
    s = s.split("/")[0].split("?")[0]
    s = re.sub(r"^www\.", "", s)
    return s


def _match_jdm_list(path: Path, query: str) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    items = json.loads(path.read_text(encoding="utf-8"))
    q = query.strip().lower()
    q_dom = _norm_domain(q)
    hits: List[Dict[str, Any]] = []
    for item in items:
        name = (item.get("name") or "").lower()
        domains = [_norm_domain(d) for d in (item.get("domains") or [])]
        url = (item.get("url") or "").lower()
        score = 0
        if q == name or q_dom in domains:
            score = 100
        elif any(q_dom and (q_dom.endswith("." + d) or d.endswith("." + q_dom)) for d in domains if d):
            score = 80
        elif q in name or (q_dom and q_dom in url):
            score = 50
        if score:
            hits.append(
                {
                    "score": score,
                    "name": item.get("name"),
                    "difficulty": item.get("difficulty"),
                    "url": item.get("url"),
                    "email": item.get("email", ""),
                    "domains": item.get("domains", []),
                    "notes": item.get("notes", ""),
                }
            )
    hits.sort(key=lambda x: (-x["score"], str(x["name"])))
    return hits[:5]


def _match_ca_registry(query: str) -> List[Dict[str, Any]]:
    path = DATASET_DIR / "ca_data_broker_registry.csv"
    if not path.exists():
        return []
    q = query.strip().lower()
    q_dom = _norm_domain(q)
    hits: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            name = (row.get("Data broker name:") or "").strip()
            dba = (row.get("Doing Business As (DBA), if applicable:") or "").strip()
            web = (row.get("Data broker primary website:") or "").strip()
            email = (row.get("Data broker primary contact email address:") or "").strip()
            hay = f"{name} {dba} {web}".lower()
            if q in hay or (q_dom and q_dom in _norm_domain(web)):
                hits.append(
                    {
                        "broker_name": name,
                        "dba": dba,
                        "website": web,
                        "privacy_email": email,
                        "covered_by_ca_drop": True,
                    }
                )
    return hits[:8]


def _lookup_datenanfragen(query: str) -> Optional[Dict[str, Any]]:
    slug = re.sub(r"[^a-z0-9]+", "-", _norm_domain(query).split(".")[0]).strip("-")
    if not slug:
        return None
    try:
        raw = _http_get_text(DATENANFRAGEN_BASE.format(slug=slug), timeout=8)
        d = json.loads(raw)
        return {
            "slug": d.get("slug"),
            "name": d.get("name"),
            "email": d.get("email", ""),
            "webform": d.get("webform", ""),
            "web": d.get("web", ""),
            "address": d.get("address", ""),
            "suggested_transport_medium": d.get("suggested-transport-medium", ""),
            "required_elements": d.get("required-elements", []),
        }
    except Exception:
        return None


def cmd_lookup(args: argparse.Namespace) -> int:
    q = args.query.strip()
    ql = q.lower()
    q_dom = _norm_domain(q)

    affiliate_match = None
    for fam in AFFILIATE_FAMILIES.values():
        if any(m in ql or m in q_dom for m in fam["members"]):
            affiliate_match = fam
            break

    jdm_hits = _match_jdm_list(DATASET_DIR / "jdm_sites.json", q)
    jgmd_hits = _match_jdm_list(DATASET_DIR / "jgmd_sites.json", q)
    ca_hits = _match_ca_registry(q)
    cdb_hit = _lookup_datenanfragen(q) if args.live_cdb else None

    result = {
        "query": q,
        "datasets_cached": {
            "jdm": (DATASET_DIR / "jdm_sites.json").exists(),
            "jgmd": (DATASET_DIR / "jgmd_sites.json").exists(),
            "ca_registry": (DATASET_DIR / "ca_data_broker_registry.csv").exists(),
        },
        "affiliate_conglomerate": affiliate_match,
        "ca_drop_registered_brokers": ca_hits,
        "justdeleteme_matches": jdm_hits,
        "justgetmydata_matches": jgmd_hits,
        "datenanfragen_cdb": cdb_hit,
    }
    print(json.dumps(result, indent=2))
    return 0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _is_public_https_url(url: str) -> Tuple[bool, str, List[str]]:
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme.lower() != "https":
        return False, f"Scheme must be https (got '{parsed.scheme}')", []
    if parsed.username or parsed.password:
        return False, "Embedded URL credentials forbidden", []
    try:
        port = parsed.port
    except ValueError as exc:
        return False, f"Invalid URL port: {exc}", []
    if port is not None and port != 443:
        return False, f"Non-standard HTTPS port forbidden: {port} (only 443 allowed)", []
    host = parsed.hostname
    if not host:
        return False, "Missing hostname", []
    host_l = host.lower().rstrip(".")
    if host_l in ("localhost", "localhost.localdomain") or host_l.endswith(".local") or host_l.endswith(".internal"):
        return False, f"Disallowed local hostname: {host}", []
    # Reject raw IP literals immediately
    try:
        ipaddress.ip_address(host)
        return False, f"Raw IP literal forbidden: {host}", []
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except Exception as exc:
        return False, f"DNS resolution failed for {host}: {exc}", []
    if not infos:
        return False, f"DNS returned no addresses for {host}", []
    ips: List[str] = []
    for info in infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        ips.append(ip_str)
        check_ip = ip_obj.ipv4_mapped if (isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None) else ip_obj
        is_cgnat = isinstance(check_ip, ipaddress.IPv4Address) and check_ip in _CGNAT_NET
        if (
            not check_ip.is_global
            or check_ip.is_private
            or check_ip.is_loopback
            or check_ip.is_link_local
            or check_ip.is_multicast
            or check_ip.is_reserved
            or check_ip.is_unspecified
            or is_cgnat
        ):
            return False, f"SSRF block: {host} resolves to non-global IP {ip_str}", ips
    return True, "ok", sorted(set(ips))


def evaluate_rfc8058_headers(raw_headers: str) -> Dict[str, Any]:
    msg = HeaderParser(policy=policy.default).parsestr(raw_headers)
    # Inspect ONLY the topmost Authentication-Results header (added by our receiving MTA);
    # joining all headers would allow a spoofed lower header injected by a malicious sender.
    all_auth_headers = msg.get_all("Authentication-Results") or []
    auth_results = str(all_auth_headers[0]) if all_auth_headers else ""
    dkim_sigs = msg.get_all("DKIM-Signature") or []
    list_unsub_raw = " ".join(msg.get_all("List-Unsubscribe") or [])
    list_unsub_post_raw = " ".join(msg.get_all("List-Unsubscribe-Post") or [])

    dkim_pass = bool(re.search(r"\bdkim=pass\b", auth_results, re.I))
    spf_pass = bool(re.search(r"\bspf=pass\b", auth_results, re.I))
    dmarc_pass = bool(re.search(r"\bdmarc=pass\b", auth_results, re.I))

    # RFC 8058 § 3.1: Both List-Unsubscribe and List-Unsubscribe-Post MUST be in DKIM h=
    dkim_covers_both = False
    for sig in dkim_sigs:
        compact = re.sub(r"\s+", "", sig)
        m_h = re.search(r"(?:^|;)h=([^;]+)", compact, re.I)
        if m_h:
            signed_headers = {h.strip().lower() for h in m_h.group(1).split(":")}
            if "list-unsubscribe" in signed_headers and "list-unsubscribe-post" in signed_headers:
                dkim_covers_both = True
                break

    has_one_click_post = bool(re.search(r"List-Unsubscribe\s*=\s*One-Click", list_unsub_post_raw, re.I))
    uris = re.findall(r"<([^>]+)>", list_unsub_raw)
    https_uris = [u.strip() for u in uris if u.strip().lower().startswith("https://")]
    mailto_uris = [u.strip() for u in uris if u.strip().lower().startswith("mailto:")]

    reasons: List[str] = []
    target_url = https_uris[0] if https_uris else ""
    ssrf_ok = False
    resolved_ips: List[str] = []

    if not target_url:
        reasons.append("No HTTPS URI in List-Unsubscribe header.")
    if not has_one_click_post:
        reasons.append("Missing 'List-Unsubscribe-Post: List-Unsubscribe=One-Click' (not RFC 8058 compliant).")
    if not dkim_pass:
        reasons.append("Topmost Authentication-Results lacks dkim=pass.")
    if not (spf_pass or dmarc_pass):
        reasons.append("Topmost Authentication-Results lacks spf=pass and dmarc=pass.")
    if not dkim_covers_both:
        reasons.append("DKIM-Signature h= tag does NOT sign both list-unsubscribe and list-unsubscribe-post (RFC 8058 § 3.1 violation).")
    if target_url:
        ssrf_ok, ssrf_msg, resolved_ips = _is_public_https_url(target_url)
        if not ssrf_ok:
            reasons.append(ssrf_msg)

    if not reasons and target_url and ssrf_ok:
        verdict = "SAFE_ONE_CLICK_POST"
        recommended_lane = "Lane A: Execute cookie-less zero-redirect HTTPS POST List-Unsubscribe=One-Click."
    elif dkim_pass and dmarc_pass and (https_uris or mailto_uris):
        verdict = "MANUAL_REVIEW_ONLY"
        recommended_lane = "Authenticated bulk sender without full RFC 8058 compliance — review manually or create Gmail/Fastmail filter."
    else:
        verdict = "UNSAFE_REPORT_SPAM_DO_NOT_CLICK"
        recommended_lane = "Lane B/C: Do NOT click unsubscribe (mailbox validation/phishing trap). Report Spam + add block filter or burn Masked Email."

    return {
        "verdict": verdict,
        "recommended_lane": recommended_lane,
        "checks": {
            "dkim_pass": dkim_pass,
            "spf_pass": spf_pass,
            "dmarc_pass": dmarc_pass,
            "dkim_covers_rfc8058_headers": dkim_covers_both,
            "has_one_click_post_header": has_one_click_post,
            "ssrf_public_https_ok": ssrf_ok,
            "authentication_results_headers_seen": len(all_auth_headers),
        },
        "target_https_url": target_url,
        "mailto_uris": mailto_uris,
        "resolved_ips": resolved_ips,
        "failure_reasons": reasons,
    }


def cmd_check_rfc8058(args: argparse.Namespace) -> int:
    if args.headers_file:
        raw = Path(args.headers_file).read_text(encoding="utf-8", errors="replace")
    else:
        raw = sys.stdin.read()

    evaluation = evaluate_rfc8058_headers(raw)
    if args.execute:
        if evaluation["verdict"] != "SAFE_ONE_CLICK_POST":
            evaluation["execution"] = {
                "executed": False,
                "blocked_reason": f"Refused --execute because verdict is {evaluation['verdict']}.",
            }
            print(json.dumps(evaluation, indent=2))
            return 2
        opener = urllib.request.build_opener(_NoRedirect())
        req = urllib.request.Request(
            evaluation["target_https_url"],
            data=b"List-Unsubscribe=One-Click",
            method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": UA,
            },
        )
        try:
            with opener.open(req, timeout=12) as resp:
                evaluation["execution"] = {
                    "executed": True,
                    "http_status": resp.status,
                    "note": "Cookie-less zero-redirect RFC 8058 POST completed.",
                }
        except urllib.error.HTTPError as he:
            evaluation["execution"] = {
                "executed": True,
                "http_status": he.code,
                "note": "Redirect or HTTP error stopped (redirects intentionally blocked for SSRF safety)." if 300 <= he.code < 400 else str(he),
            }
        except Exception as exc:
            evaluation["execution"] = {"executed": False, "error": str(exc)}
    else:
        evaluation["execution"] = {"executed": False, "mode": "dry_run (pass --execute only after confirmation)"}

    print(json.dumps(evaluation, indent=2))
    return 0


def cmd_audit_1password(args: argparse.Namespace) -> int:
    op_args = ["item", "list", "--categories", "Login", "--format", "json"]
    if args.vault:
        op_args.extend(["--vault", args.vault])
    chosen, proc, err = _op_helper.run_op(op_args, timeout=20)
    if chosen is None or err is not None or proc is None:
        print(json.dumps({"error": err or "1Password CLI not found."}))
        return 1
    if proc.returncode != 0:
        print(json.dumps({"error": proc.stderr.strip() or f"op exited {proc.returncode}"}))
        return proc.returncode

    try:
        items = json.loads(proc.stdout or "[]")
    except Exception as exc:
        print(json.dumps({"error": f"Failed parsing 1Password JSON: {exc}"}))
        return 1
    jdm_path = DATASET_DIR / "jdm_sites.json"
    jgmd_path = DATASET_DIR / "jgmd_sites.json"
    results: List[Dict[str, Any]] = []
    for it in items:
        urls = [u.get("href", "") for u in (it.get("urls") or []) if u.get("href")]
        primary_domain = _norm_domain(urls[0]) if urls else ""
        query = primary_domain or it.get("title", "")
        jdm = _match_jdm_list(jdm_path, query)
        jgmd = _match_jdm_list(jgmd_path, query)
        results.append(
            {
                "title": it.get("title", ""),
                "vault": (it.get("vault") or {}).get("name", ""),
                "domain": primary_domain,
                "updated_at": it.get("updated_at", ""),
                "jdm_difficulty": jdm[0]["difficulty"] if jdm else "unknown",
                "jdm_delete_url": jdm[0]["url"] if jdm else "",
                "jgmd_export_url": jgmd[0]["url"] if jgmd else "",
            }
        )
    print(json.dumps({"total_logins_audited": len(results), "note": "Read-only metadata only; zero passwords read.", "items": results}, indent=2))
    return 0


def cmd_check_deadlines(args: argparse.Namespace) -> int:
    db_path = Path(args.data_dir) / "life_os.db"
    if not db_path.exists():
        db_path = Path(args.data_dir) / "privacy_cases.db"
    if not db_path.exists():
        print(json.dumps({"error": f"Database not found at {db_path}"}))
        return 1
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    today = datetime.now().astimezone().date().strftime("%Y-%m-%d")

    cases = [dict(r) for r in conn.execute("SELECT broker, status, category, sent_date, ack_deadline_10bd, deadline_45d, recheck_date, next_action FROM ccpa_cases ORDER BY deadline_45d ASC").fetchall()]
    spam = [dict(r) for r in conn.execute("SELECT sender_domain, classification, action_taken, can_spam_deadline_10bd, post_unsub_violations FROM spam_senders ORDER BY post_unsub_violations DESC").fetchall()] if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='spam_senders'").fetchone() else []
    accts = [dict(r) for r in conn.execute("SELECT service_name, domain, user_decision, deletion_status, jdm_difficulty, sso_dependents, has_financial_or_tax_data FROM account_inventory ORDER BY user_decision, service_name").fetchall()] if conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='account_inventory'").fetchone() else []

    print(json.dumps({"as_of_local": today, "broker_cases": cases, "spam_senders": spam, "account_inventory": accts}, indent=2))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Sovereign Privacy Sweep Local Toolkit")
    sub = p.add_subparsers(dest="cmd", required=True)

    s_sync = sub.add_parser("sync-datasets", help="Download & cache JDM, JGMD, and CA Data Broker Registry datasets.")
    s_sync.set_defaults(func=cmd_sync_datasets)

    s_lk = sub.add_parser("lookup", help="Resolve company/broker deletion, export, DROP, and affiliate info.")
    s_lk.add_argument("query", help="Domain, company name, or broker name.")
    s_lk.add_argument("--live-cdb", action="store_true", help="Also query live datenanfragen/data CDB JSON on GitHub.")
    s_lk.set_defaults(func=cmd_lookup)

    s_rfc = sub.add_parser("check-rfc8058", help="Verify SPF/DKIM/DMARC, DKIM h= coverage, and SSRF safety before RFC 8058 POST.")
    s_rfc.add_argument("--headers-file", help="Path to raw RFC 822 headers (defaults to stdin).")
    s_rfc.add_argument("--execute", action="store_true", help="Actually send cookie-less zero-redirect HTTPS POST if SAFE_ONE_CLICK_POST.")
    s_rfc.set_defaults(func=cmd_check_rfc8058)

    s_op = sub.add_parser("audit-1password", help="Read-only Login metadata audit via op-bot joined with JDM/JGMD.")
    s_op.add_argument("--vault", default="", help="Optional 1Password vault name.")
    s_op.set_defaults(func=cmd_audit_1password)

    s_dl = sub.add_parser("check-deadlines", help="Print cross-pillar status from privacy_cases.db.")
    s_dl.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    s_dl.set_defaults(func=cmd_check_deadlines)

    ns = p.parse_args()
    return ns.func(ns)


if __name__ == "__main__":
    raise SystemExit(main())
