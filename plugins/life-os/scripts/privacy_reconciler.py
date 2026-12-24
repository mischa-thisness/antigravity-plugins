#!/usr/bin/env python3
"""
Closed-Loop Privacy Reconciler & Live Verification Engine (v3.0.0 — Python 3.9+ stdlib).

Gathers raw, un-mangled evidence for semantic LLM analysis (never relies on brittle regex
for legal decisions) across:
  --scan-replies     Fetch recent privacy/deletion/bounce/CAN-SPAM messages from Gmail & Fastmail
  --check-profiles   Verify live HTTP status of supposedly deleted public profile URLs
  --check-whois      Audit WHOIS/RDAP exposure for owned domains (flags exposed street/phone/email)
  --check-deadlines  Compute 10bd ack, 45d/90d statutory, grace-period, CAN-SPAM, & FDCPA clocks
"""
from __future__ import annotations

import argparse
import concurrent.futures
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import _op_helper
import privacy_mcp as pm
import privacy_importer as pi

UA = "Antigravity-PrivacyCounsel/3.0 (+portable-local)"
BROWSER_UA = "Mozilla/5.0 (compatible; Antigravity-PrivacyCounsel/3.0; +portable-local)"
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")

_SOFT_404_PHRASES = (
    "404 not found",
    "error 404",
    "page not found",
    "no longer exists",
    "profile not found",
    "record not found",
    "page doesn't exist",
    "user does not exist",
    "account has been deleted",
    "this profile is unavailable",
)

_REDACTION_MARKERS = (
    "redacted",
    "privacy",
    "whoisguard",
    "domains by proxy",
    "contact privacy",
    "not disclosed",
    "data protected",
    "withheld",
    "statutorily restricted",
    "gdpr",
    "please query",
)


def _is_public_ip(ip_obj: ipaddress._BaseAddress) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_public_ip(ip_obj.ipv4_mapped)
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    ):
        return False
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET:
        return False
    return True


def _validate_public_http_url(url: str) -> Tuple[bool, str]:
    parsed = urllib.parse.urlparse((url or "").strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, f"Blocked URL scheme '{scheme or 'empty'}' (only http/https allowed)"
    host = parsed.hostname
    if not host:
        return False, "Missing hostname"
    host_l = host.lower().rstrip(".")
    if host_l in ("localhost", "localhost.localdomain") or host_l.endswith(".local") or host_l.endswith(".internal"):
        return False, f"Blocked local hostname: {host}"

    # Check raw IP literal directly
    try:
        ip_lit = ipaddress.ip_address(host)
        if not _is_public_ip(ip_lit):
            return False, f"Blocked non-public IP address: {host}"
        return True, "ok"
    except ValueError:
        pass

    port = parsed.port or (443 if scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except Exception as exc:
        return False, f"DNS resolution failed for {host}: {exc}"
    if not infos:
        return False, f"DNS returned no addresses for {host}"
    for info in infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if not _is_public_ip(ip_obj):
            return False, f"SSRF block: {host} resolves to non-public IP {ip_str}"
    return True, "ok"


class _SafePublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        ok, reason = _validate_public_http_url(resolved)
        if not ok:
            raise urllib.error.URLError(f"SSRF blocked redirect to {resolved}: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def scan_gmail_replies(days: int = 7, max_results: int = 25, gmail_bin: Optional[str] = None) -> Dict[str, Any]:
    chosen = pi._resolve_cli(gmail_bin, "gmail")
    if not chosen:
        return {"status": "skipped", "reason": "gmail CLI not found in PATH."}

    q = f'newer_than:{days}d (CCPA OR CPRA OR "deletion" OR "opt-out" OR "privacy" OR "mailer-daemon" OR "Delivery Status Notification" OR "ticket" OR "account closed") -in:sent'
    try:
        proc = subprocess.run(
            [chosen, "readonly", "search", q, "--max", str(max_results), "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=40,
            **_op_helper.subprocess_kwargs(),
        )
    except subprocess.TimeoutExpired:
        return {"status": "error", "error": "gmail CLI search timed out after 40s."}
    except OSError as exc:
        return {"status": "error", "error": f"Failed running gmail CLI ({chosen}): {exc}"}
    if proc.returncode != 0:
        return {"status": "error", "stderr": (proc.stderr or "").strip()[:300]}
    try:
        raw = json.loads(proc.stdout or "{}")
    except Exception as exc:
        return {"status": "error", "error": str(exc)}

    items = raw if isinstance(raw, list) else (raw.get("messages") or raw.get("threads") or [])
    ids = [str(m.get("id")) for m in items if m.get("id")][:max_results]
    cleaned: List[Dict[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(lambda mid: pi._hydrate_gmail_message(chosen, mid), ids):
            if res:
                cleaned.append(res)
    return {"status": "ok", "count": len(cleaned), "messages": cleaned}


def scan_fastmail_replies(days: int = 7, limit: int = 500) -> Dict[str, Any]:
    token = pi._get_fastmail_token()
    if not token:
        return {"status": "skipped", "reason": "No Fastmail JMAP token available."}
    after_iso = (pm.local_today() - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")
    try:
        sess_req = urllib.request.Request(
            "https://api.fastmail.com/jmap/session",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        with pi._TOKEN_OPENER.open(sess_req, timeout=15) as resp:
            sess = json.loads(resp.read().decode("utf-8", errors="replace"))
        api_url = sess["apiUrl"]
        acct_id = sess["primaryAccounts"]["urn:ietf:params:jmap:mail"]
        q_resp = pi._jmap_request(
            token,
            api_url,
            [
                ["Email/query", {"accountId": acct_id, "filter": {"after": after_iso}, "limit": limit, "sort": [{"property": "receivedAt", "isAscending": False}]}, "q1"],
                ["Email/get", {"accountId": acct_id, "#ids": {"resultOf": "q1", "name": "Email/query", "path": "/ids"}, "properties": ["id", "threadId", "from", "to", "subject", "receivedAt", "preview"]}, "g1"],
            ],
        )
        emails = q_resp["methodResponses"][1][1].get("list", [])
    except Exception as exc:
        return {"status": "error", "error": str(exc)}

    keywords = ("privacy", "ccpa", "cpra", "delet", "opt-out", "opt out", "erasure", "ticket", "daemon", "undeliverable", "bounce", "gdpr", "dsar", "support", "account")
    hits = []
    for em in emails:
        subj = (em.get("subject") or "")
        prev = (em.get("preview") or "")
        frm = ((em.get("from") or [{}])[0].get("email") or "")
        hay = f"{subj} {prev} {frm}".lower()
        if any(k in hay for k in keywords):
            hits.append({
                "id": em.get("id", ""),
                "threadId": em.get("threadId", ""),
                "date": em.get("receivedAt", ""),
                "from": frm,
                "to": ((em.get("to") or [{}])[0].get("email") or ""),
                "subject": subj,
                "preview": prev[:280],
            })
    # The keyword filter runs after the fetch, so say so when older mail in the window was not looked at
    return {"status": "ok", "scanned": len(emails), "truncated": len(emails) >= limit, "matched": len(hits), "messages": hits}


def check_profiles(conn: sqlite3.Connection, urls: List[str]) -> Dict[str, Any]:
    """HTTP liveness verifier for supposedly-deleted public profile URLs."""
    today = pm.local_today().strftime("%Y-%m-%d")
    opener = urllib.request.build_opener(_SafePublicRedirectHandler())
    results = []
    for url in urls:
        u = url.strip()
        if not u:
            continue
        code = 0
        final_url = u
        verdict = "unknown"
        note = ""
        url_ok, url_reason = _validate_public_http_url(u)
        if not url_ok:
            results.append({"url": u, "http_code": 0, "verdict": "blocked_ssrf", "note": url_reason})
            continue
        try:
            req = urllib.request.Request(u, headers={"User-Agent": BROWSER_UA})
            with opener.open(req, timeout=12) as resp:
                code = resp.getcode()
                final_url = resp.geturl()
                body = resp.read(16000).decode("utf-8", errors="replace").lower()
                if any(p in body for p in _SOFT_404_PHRASES):
                    verdict = "removed"
                    note = f"HTTP {code} soft-404 / deleted banner"
                else:
                    verdict = "active"
                    note = f"HTTP {code} live page ({final_url})"
        except urllib.error.HTTPError as he:
            code = he.code
            if code in (404, 410):
                verdict = "removed"
                note = f"HTTP {code} verified gone"
            elif code in (403, 429, 503):
                verdict = "blocked_waf"
                note = f"HTTP {code} WAF/rate-limit (re-verify in browser)"
            else:
                verdict = "unknown"
                note = f"HTTP {code}"
        except Exception as exc:
            verdict = "blocked_ssrf" if "SSRF blocked" in str(exc) else "unknown"
            note = str(exc)[:140]

        if verdict in ("removed", "active"):
            pm.handle_tool(
                "osint_record_finding",
                {
                    "source_tool": "profile_liveness",
                    "query_target": u,
                    "finding_key": f"liveness:{u}",
                    "finding_url": final_url,
                    "status": "removed" if verdict == "removed" else "active",
                    "severity": "info" if verdict == "removed" else "medium",
                    "details": {"http_code": code, "note": note, "checked_on": today},
                },
                conn,
            )
        results.append({"url": u, "http_code": code, "verdict": verdict, "note": note})
    return {"checked": len(results), "results": results}


def _is_redacted_value(val: str) -> bool:
    low = (val or "").strip().lower()
    if not low:
        return True
    return any(m in low for m in _REDACTION_MARKERS)


def _extract_rdap_registrant_fields(payload: Dict[str, Any]) -> List[str]:
    """Extract unredacted registrant contact fields from an RDAP domain JSON response."""
    exposed: List[str] = []

    def walk_entities(entities: Any) -> None:
        if not isinstance(entities, list):
            return
        for ent in entities:
            if not isinstance(ent, dict):
                continue
            roles = {str(r).lower() for r in (ent.get("roles") or [])}
            if "registrant" in roles:
                vcard = ent.get("vcardArray")
                if isinstance(vcard, list) and len(vcard) >= 2 and isinstance(vcard[1], list):
                    for prop in vcard[1]:
                        if not isinstance(prop, list) or len(prop) < 4:
                            continue
                        pname = str(prop[0]).lower()
                        params = prop[1] if isinstance(prop[1], dict) else {}
                        val = prop[3]
                        if pname == "fn" and isinstance(val, str) and not _is_redacted_value(val):
                            exposed.append(f"Registrant Name: {val.strip()}")
                        elif pname == "email" and isinstance(val, str) and not _is_redacted_value(val):
                            exposed.append(f"Registrant Email: {val.strip()}")
                        elif pname == "tel" and isinstance(val, str):
                            clean_tel = re.sub(r"^tel:", "", val.strip(), flags=re.I)
                            if not _is_redacted_value(clean_tel):
                                exposed.append(f"Registrant Phone: {clean_tel}")
                        elif pname == "adr":
                            label = params.get("label")
                            if isinstance(label, str) and not _is_redacted_value(label):
                                compact = ", ".join(ln.strip() for ln in label.splitlines() if ln.strip())
                                if compact and not _is_redacted_value(compact):
                                    exposed.append(f"Registrant Address: {compact}")
                            elif isinstance(val, list):
                                # vCard ADR: [pobox, ext, street, locality/city, region, postal, country]
                                street = str(val[2]).strip() if len(val) > 2 and val[2] else ""
                                city = str(val[3]).strip() if len(val) > 3 and val[3] else ""
                                if street and not _is_redacted_value(street):
                                    exposed.append(f"Registrant Street: {street}")
                                if city and not _is_redacted_value(city):
                                    exposed.append(f"Registrant City: {city}")
            walk_entities(ent.get("entities"))

    walk_entities(payload.get("entities"))
    # Deduplicate while preserving order
    return list(dict.fromkeys(exposed))


def _lookup_rdap(domain: str) -> Tuple[bool, List[str], str]:
    """Native stdlib RDAP lookup via rdap.org (works identically on Windows/macOS/Linux)."""
    url = f"https://rdap.org/domain/{urllib.parse.quote(domain)}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept": "application/rdap+json, application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        if not isinstance(data, dict):
            return False, [], "Invalid RDAP JSON payload"
        return True, _extract_rdap_registrant_fields(data), "rdap"
    except Exception as exc:
        return False, [], f"RDAP lookup failed: {exc}"


def _lookup_whois_cli(whois_bin: str, domain: str) -> Tuple[bool, List[str], str]:
    """Fallback lookup using system `whois` CLI when available."""
    try:
        proc = subprocess.run(
            [whois_bin, domain],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **_op_helper.subprocess_kwargs(),
        )
    except subprocess.TimeoutExpired:
        return False, [], "whois CLI timed out after 15s"
    except OSError as exc:
        return False, [], f"whois CLI failed: {exc}"

    out = proc.stdout or ""
    if proc.returncode != 0 and not out.strip():
        return False, [], (proc.stderr or f"whois exited {proc.returncode}").strip()[:200]

    exposed_fields: List[str] = []
    for label in ("Registrant Name:", "Registrant Street:", "Registrant City:", "Registrant Phone:", "Registrant Email:"):
        for line in out.splitlines():
            if line.strip().startswith(label):
                val = line.split(":", 1)[1].strip()
                if not _is_redacted_value(val):
                    exposed_fields.append(f"{label} {val}")
    return True, list(dict.fromkeys(exposed_fields)), "whois"


def check_whois_domains(conn: sqlite3.Connection, domains: List[str]) -> Dict[str, Any]:
    whois_bin = shutil.which("whois")
    results = []
    for dom in domains:
        d = pi.norm_domain(dom)
        if not d or d.startswith("-") or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", d):
            continue

        ok, exposed_fields, source_or_err = _lookup_rdap(d)
        if not ok and whois_bin:
            ok, exposed_fields, source_or_err = _lookup_whois_cli(whois_bin, d)
        if not ok:
            results.append({
                "domain": d,
                "status": "error",
                "error": source_or_err,
            })
            continue

        is_leaking = len(exposed_fields) > 0
        results.append({
            "domain": d,
            "source": source_or_err,
            "leaking_pii": is_leaking,
            "exposed_field_count": len(exposed_fields),
            "exposed_fields": exposed_fields,
        })
        if is_leaking:
            pm.handle_tool(
                "data_sharing_upsert",
                {
                    "source_service": d,
                    "target_entity": "Public WHOIS / RDAP Registry",
                    "edge_type": "whois_leak",
                    "risk_level": "critical",
                    "status": "active",
                    "notes": f"Live {source_or_err.upper()} exposes {len(exposed_fields)} unredacted registrant fields (e.g. .us TLD prohibits privacy proxy). Consider migrating primary email/identity to a privacy-redacted TLD.",
                },
                conn,
            )
            pm.handle_tool(
                "osint_record_finding",
                {
                    "source_tool": "whois_rdap",
                    "query_target": d,
                    "finding_key": f"whois_leak:{d}",
                    "finding_url": f"https://lookup.icann.org/en/lookup?name={d}",
                    "status": "active",
                    "severity": "critical",
                    "details": {"source": source_or_err, "exposed_field_count": len(exposed_fields)},
                },
                conn,
            )
        else:
            # Close the leak this check reported earlier, otherwise it stays a critical alert after the fix
            conn.execute(
                "UPDATE osint_snapshots SET status = 'resolved', last_seen = ? WHERE source_tool = 'whois_rdap' "
                "AND finding_key = ? AND status IN ('active','new','reappeared')",
                (pm.local_today().strftime("%Y-%m-%d"), f"whois_leak:{d}"),
            )
            conn.execute(
                "UPDATE data_sharing_edges SET status = 'mitigated', updated_at = ? "
                "WHERE source_service = ? AND edge_type = 'whois_leak' AND status = 'active'",
                (pm.utc_stamp(), d),
            )
            conn.commit()
            pm.handle_tool(
                "osint_record_finding",
                {
                    "source_tool": "whois_rdap",
                    "query_target": d,
                    "finding_key": f"whois_clean:{d}",
                    "status": "resolved",
                    "severity": "info",
                    "details": {"source": source_or_err, "redacted": True},
                },
                conn,
            )
    return {"status": "ok", "domains": results}


def check_deadlines(conn: sqlite3.Connection) -> Dict[str, Any]:
    today = pm.local_today().strftime("%Y-%m-%d")
    soon_7d = pm.add_calendar_days(today, 7)
    action_q = json.loads(pm.handle_tool("ccpa_action_queue", {}, conn)["content"][0]["text"])
    grace_due = [
        dict(r)
        for r in conn.execute(
            "SELECT service_name, domain, grace_period_end, alias_to_burn, notes FROM account_inventory WHERE deletion_status = 'awaiting_grace_period' AND grace_period_end != '' AND grace_period_end <= ? ORDER BY grace_period_end ASC",
            (soon_7d,),
        ).fetchall()
    ]
    can_spam_due = [
        dict(r)
        for r in conn.execute(
            "SELECT sender_domain, action_date, can_spam_deadline_10bd, post_unsub_violations FROM spam_senders WHERE action_taken = 'rfc8058_unsubscribed' AND can_spam_deadline_10bd != '' AND can_spam_deadline_10bd < ? ORDER BY can_spam_deadline_10bd ASC",
            (today,),
        ).fetchall()
    ]
    debt_sol = [
        pm.debt_clocks(dict(r), today)
        for r in conn.execute(
            "SELECT collector_name, first_contact_date, latest_contact_date, validation_notice_sent, fdcpa_sol_1yr_cutoff, cra_dispute_deadline_30d, is_time_barred, status FROM debt_collector_cases WHERE status != 'resolved' ORDER BY fdcpa_sol_1yr_cutoff ASC"
        ).fetchall()
    ]
    return {
        "as_of_local": today,
        "ccpa_action_queue": action_q,
        "grace_periods_ending_within_7d": grace_due,
        "can_spam_10bd_windows_passed": can_spam_due,
        "debt_collector_statute_clocks": debt_sol,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Closed-Loop Privacy Reconciler v3.0.0")
    parser.add_argument("--data-dir", default=str(pm.DEFAULT_DATA_DIR))
    parser.add_argument("--scan-replies", action="store_true")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--check-profiles", nargs="*", default=None)
    parser.add_argument("--check-whois", nargs="*", default=None)
    parser.add_argument("--check-deadlines", action="store_true")
    args = parser.parse_args()

    conn = pm.init_db(Path(args.data_dir))
    out: Dict[str, Any] = {"ran_at": pm.local_now_iso()}

    if args.scan_replies:
        out["gmail_replies"] = scan_gmail_replies(days=args.days)
        out["fastmail_replies"] = scan_fastmail_replies(days=args.days)
    if args.check_profiles is not None:
        out["profile_liveness"] = check_profiles(conn, args.check_profiles)
    if args.check_whois is not None:
        out["whois_audit"] = check_whois_domains(conn, args.check_whois)
    if args.check_deadlines:
        out["deadlines"] = check_deadlines(conn)

    if len(out) == 1:
        parser.print_help()
        return 1

    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
