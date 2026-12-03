#!/usr/bin/env python3
"""
Weekly Deep Sovereign OSINT Sweep & Diff Runner (v3.0.0 — Python 3.9+ stdlib).

Combines zero-cost local OSINT + optional under-$50/yr paid API hooks:
  Free local/public modules:
    - maigret (handle footprint across top sites)
    - user-scanner (lightweight username check)
    - XposedOrNot public email breach check
    - Hudson Rock Cavalier public infostealer log check
    - WHOIS/RDAP owned-domain PII exposure check
  Optional under-$50 paid API hooks (activated automatically when env vars are set):
    - SERPER_API_KEY: Google dork broker-presence checks across top people-search sites
    - HIBP_API_KEY: Have I Been Pwned v3 breachedaccount API
    - LEAKCHECK_API_KEY: LeakCheck v2 API

Writes every finding into osint_snapshots so `osint_weekly_diff` and the Privacy Command
Center MCP App track new, active, removed, and reappeared exposures week over week.

Third-party egress is opt-in per run: the breach and broker modules send your email addresses,
full name and city to XposedOrNot, Hudson Rock, HIBP and Serper, so they only run with
--allow-third-party (or PRIVACY_OSINT_ALLOW_THIRD_PARTY=1 for a scheduled sweep you set up
yourself). Without it the sweep runs the local and owned-domain modules and reports, under
"third_party_egress", which services would have received which identifiers.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import _op_helper
import privacy_mcp as pm
import privacy_importer as pi
import privacy_reconciler as pr

UA = "Antigravity-PrivacyCounsel-OSINT/3.0 (+sovereign-self-audit)"

THIRD_PARTY_ENV = "PRIVACY_OSINT_ALLOW_THIRD_PARTY"

BROKER_DORK_BATCHES = [
    ["fastpeoplesearch.com", "truepeoplesearch.com", "cyberbackgroundchecks.com", "usphonebook.com", "familytreenow.com"],
    ["whitepages.com", "spokeo.com", "beenverified.com", "radaris.com", "clustrmaps.com"],
    ["mylife.com", "thatsthem.com", "intelius.com", "peoplefinders.com", "smartbackgroundchecks.com"],
    ["checkpeople.com", "voterrecords.com", "peekyou.com", "zoominfo.com", "rocketreach.co"],
]


def _parse_xposedornot_breaches(raw_breaches: Any) -> List[str]:
    """Normalize both nested 2D ([['A', 'B']]) and flat 1D (['A', 'B']) XposedOrNot responses."""
    breaches: List[str] = []
    if isinstance(raw_breaches, list):
        for item in raw_breaches:
            if isinstance(item, list):
                breaches.extend(str(x) for x in item if x)
            elif isinstance(item, str) and item:
                breaches.append(item)
    return breaches


def run_xposedornot(conn, emails: List[str]) -> Dict[str, Any]:
    out = []
    for idx, em in enumerate(emails):
        if idx > 0:
            time.sleep(1.5)
        url = f"https://api.xposedornot.com/v1/check-email/{urllib.parse.quote(em)}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            breaches = _parse_xposedornot_breaches(data.get("breaches"))
            out.append({"email": em, "breach_count": len(breaches), "sample": breaches[:12]})
            for b in breaches:
                pm.handle_tool(
                    "osint_record_finding",
                    {
                        "source_tool": "xposedornot",
                        "query_target": em,
                        "finding_key": f"breach:{em}:{b}",
                        "status": "active",
                        "severity": "medium",
                        "details": {"breach": b},
                    },
                    conn,
                )
        except urllib.error.HTTPError as he:
            if he.code == 404:
                out.append({"email": em, "breach_count": 0, "status": "clean"})
            else:
                out.append({"email": em, "error": f"HTTP {he.code}"})
        except Exception as exc:
            out.append({"email": em, "error": str(exc)[:120]})
    return {"module": "xposedornot", "results": out}


def run_hudson_rock(conn, emails: List[str]) -> Dict[str, Any]:
    out = []
    for em in emails:
        url = f"https://cavalier.hudsonrock.com/api/json/v2/osint-tools/search-by-email?email={urllib.parse.quote(em)}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            stealers = data.get("stealers") or []
            out.append({"email": em, "stealer_hits": len(stealers), "message": data.get("message", "")})
            if stealers:
                pm.handle_tool(
                    "osint_record_finding",
                    {
                        "source_tool": "hudson_rock",
                        "query_target": em,
                        "finding_key": f"infostealer:{em}",
                        "status": "active",
                        "severity": "critical",
                        "details": {"stealer_hits": len(stealers)},
                    },
                    conn,
                )
        except Exception as exc:
            out.append({"email": em, "error": str(exc)[:120]})
    return {"module": "hudson_rock", "results": out}


def _resolve_maigret_cmd() -> List[str]:
    maigret_bin = shutil.which("maigret")
    if maigret_bin:
        return [maigret_bin]
    uvx_bin = shutil.which("uvx")
    if uvx_bin:
        return [uvx_bin, "maigret"]
    return []


def run_maigret(conn, handles: List[str], top_sites: int = 120) -> Dict[str, Any]:
    base_cmd = _resolve_maigret_cmd()
    if not base_cmd:
        return {"module": "maigret", "status": "skipped", "reason": "Neither maigret nor uvx found in PATH."}
    results = []
    with tempfile.TemporaryDirectory(prefix="privacy_maigret_") as tmpdir:
        for idx, h in enumerate(handles):
            handle_dir = Path(tmpdir) / f"handle_{idx}"
            handle_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                *base_cmd,
                h,
                "--top-sites", str(top_sites),
                "--timeout", "8",
                "--no-progressbar",
                "--folderoutput", str(handle_dir),
                "-J", "simple",
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=90,
                    **_op_helper.subprocess_kwargs(),
                )
            except subprocess.TimeoutExpired:
                results.append({"handle": h, "status": "timeout"})
                continue
            except OSError as exc:
                results.append({"handle": h, "status": "error", "error": str(exc)[:160]})
                continue
            found = []
            for p in handle_dir.glob("*.json"):
                try:
                    data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(data, dict):
                        for site, info in data.items():
                            if isinstance(info, dict):
                                st = info.get("status")
                                is_claimed = (isinstance(st, dict) and st.get("status") == "Claimed") or info.get("url_user")
                                u = info.get("url_user") or (st.get("url") if isinstance(st, dict) else "")
                                if is_claimed and u:
                                    found.append({"site": site, "url": u})
                                    pm.handle_tool(
                                        "osint_record_finding",
                                        {
                                            "source_tool": "maigret",
                                            "query_target": h,
                                            "finding_key": f"maigret:{h}:{site}",
                                            "finding_url": u,
                                            "status": "active",
                                            "severity": "low",
                                            "details": {"site": site},
                                        },
                                        conn,
                                    )
                except Exception:
                    continue
            results.append({"handle": h, "exit_code": proc.returncode, "claimed_sites": len(found), "sample": found[:15]})
    return {"module": "maigret", "results": results}


def run_serper_broker_dorks(conn, full_name: str, city_state: str, api_key_env: str = "SERPER_API_KEY") -> Dict[str, Any]:
    env_var = (api_key_env or "SERPER_API_KEY").strip()
    api_key = (os.environ.get(env_var) or os.environ.get("SERPER_API_KEY") or "").strip()
    if not api_key:
        return {"module": "serper_dork", "status": "skipped", "reason": f"Set {env_var} to enable automated Google broker dorking (~$0.001/query)."}
    if not full_name:
        return {"module": "serper_dork", "status": "skipped", "reason": "Pass --name for broker dorking."}

    hits = []
    for batch in BROKER_DORK_BATCHES:
        site_expr = " OR ".join(f"site:{d}" for d in batch)
        q = f'"{full_name}" "{city_state}" ({site_expr})' if city_state else f'"{full_name}" ({site_expr})'
        req = urllib.request.Request(
            "https://google.serper.dev/search",
            data=json.dumps({"q": q, "num": 20}).encode("utf-8"),
            headers={"X-API-KEY": api_key, "Content-Type": "application/json", "User-Agent": UA},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            for item in data.get("organic") or []:
                link = item.get("link") or ""
                dom = pi.root_domain(pi.norm_domain(link))
                hits.append({"domain": dom, "title": item.get("title", ""), "link": link})
                pm.handle_tool(
                    "osint_record_finding",
                    {
                        "source_tool": "serper_dork",
                        "query_target": full_name,
                        "finding_key": f"broker_dork:{dom}:{link[:120]}",
                        "finding_url": link,
                        "status": "active",
                        "severity": "high",
                        "details": {"title": item.get("title", ""), "snippet": (item.get("snippet") or "")[:200]},
                    },
                    conn,
                )
        except Exception as exc:
            hits.append({"batch_error": str(exc)[:120]})
    return {"module": "serper_dork", "status": "ok", "hits_count": len(hits), "hits": hits[:25]}


def run_hibp(conn, emails: List[str], api_key_env: str = "HIBP_API_KEY") -> Dict[str, Any]:
    env_var = (api_key_env or "HIBP_API_KEY").strip()
    api_key = (os.environ.get(env_var) or os.environ.get("HIBP_API_KEY") or "").strip()
    if not api_key:
        return {"module": "hibp", "status": "skipped", "reason": f"Set {env_var} ($3.50/mo) to enable authenticated HIBP v3 checks."}
    out = []
    for idx, em in enumerate(emails):
        if idx > 0:
            time.sleep(1.5)
        url = f"https://haveibeenpwned.com/api/v3/breachedaccount/{urllib.parse.quote(em)}?truncateResponse=true"
        try:
            req = urllib.request.Request(url, headers={"hibp-api-key": api_key, "user-agent": UA})
            with urllib.request.urlopen(req, timeout=15) as resp:
                breaches = json.loads(resp.read().decode("utf-8", errors="replace"))
            names = [b.get("Name", "") for b in breaches]
            out.append({"email": em, "breach_count": len(names), "sample": names[:12]})
            for bn in names:
                pm.handle_tool(
                    "osint_record_finding",
                    {
                        "source_tool": "hibp",
                        "query_target": em,
                        "finding_key": f"hibp:{em}:{bn}",
                        "status": "active",
                        "severity": "medium",
                        "details": {"breach": bn},
                    },
                    conn,
                )
        except urllib.error.HTTPError as he:
            out.append({"email": em, "breach_count": 0 if he.code == 404 else -1, "http": he.code})
        except Exception as exc:
            out.append({"email": em, "error": str(exc)[:120]})
    return {"module": "hibp", "results": out}


def third_party_allowed(flag: bool) -> bool:
    return bool(flag) or os.environ.get(THIRD_PARTY_ENV, "").strip().lower() in ("1", "true", "yes")


def egress_plan(emails: List[str], full_name: str, city_state: str, serper_env: str, hibp_env: str) -> List[Dict[str, Any]]:
    """Which third-party services a full sweep would send which identifiers to (counts, not values)."""
    plan: List[Dict[str, Any]] = []
    if emails:
        plan.append({"service": "api.xposedornot.com", "sends": f"{len(emails)} email address(es)"})
        plan.append({"service": "cavalier.hudsonrock.com", "sends": f"{len(emails)} email address(es)"})
        if (os.environ.get(hibp_env) or os.environ.get("HIBP_API_KEY") or "").strip():
            plan.append({"service": "haveibeenpwned.com", "sends": f"{len(emails)} email address(es)"})
    if full_name and (os.environ.get(serper_env) or os.environ.get("SERPER_API_KEY") or "").strip():
        plan.append({"service": "google.serper.dev", "sends": "full name" + (" and city/state" if city_state else "")})
    return plan


def main() -> int:
    parser = argparse.ArgumentParser(description="Weekly Sovereign OSINT Sweep v3.0.0")
    parser.add_argument("--data-dir", default=str(pm.DEFAULT_DATA_DIR))
    parser.add_argument("--profile", default=None)
    parser.add_argument("--name", default="")
    parser.add_argument("--city-state", default="")
    parser.add_argument("--emails", nargs="*", default=[])
    parser.add_argument("--handles", nargs="*", default=[])
    parser.add_argument("--domains", nargs="*", default=[])
    parser.add_argument("--run-maigret", action="store_true")
    parser.add_argument("--top-sites", type=int, default=120)
    parser.add_argument(
        "--allow-third-party",
        action="store_true",
        help=f"send emails / name / city to the breach and broker services for this run (or set {THIRD_PARTY_ENV}=1)",
    )
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    profile = pi.load_profile(data_dir, args.profile)
    conn = pm.init_db(data_dir)

    emails = args.emails or profile.get("primary_emails") or []
    handles = args.handles or profile.get("handles") or []
    domains = args.domains or profile.get("owned_domains") or []
    full_name = args.name or profile.get("principal_name") or ""
    juris = profile.get("current_jurisdiction") or {}
    city_state = args.city_state or (f"{juris.get('city', '')} {juris.get('state', '')}".strip())
    paid_cfg = profile.get("osint_paid_apis") or {}
    serper_env = paid_cfg.get("serper_env") or "SERPER_API_KEY"
    hibp_env = paid_cfg.get("hibp_env") or "HIBP_API_KEY"

    report: Dict[str, Any] = {"ran_at": pm.local_now_iso(), "modules": {}}
    allow_egress = third_party_allowed(args.allow_third_party)
    plan = egress_plan(emails, full_name, city_state, serper_env, hibp_env)
    report["third_party_egress"] = {"allowed": allow_egress, "services": plan}
    if plan and not allow_egress:
        report["third_party_egress"]["note"] = (
            f"Skipped: rerun with --allow-third-party (or set {THIRD_PARTY_ENV}=1) to send these identifiers."
        )
    if domains:
        report["modules"]["whois_rdap"] = pr.check_whois_domains(conn, domains)
    if emails and allow_egress:
        report["modules"]["xposedornot"] = run_xposedornot(conn, emails)
        report["modules"]["hudson_rock"] = run_hudson_rock(conn, emails)
        report["modules"]["hibp"] = run_hibp(conn, emails, api_key_env=hibp_env)
    if args.run_maigret and handles:
        report["modules"]["maigret"] = run_maigret(conn, handles, top_sites=args.top_sites)
    if allow_egress:
        report["modules"]["serper_dork"] = run_serper_broker_dorks(conn, full_name, city_state, api_key_env=serper_env)
    report["weekly_diff"] = json.loads(pm.handle_tool("osint_weekly_diff", {"days": 7}, conn)["content"][0]["text"])

    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
