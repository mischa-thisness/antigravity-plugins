#!/usr/bin/env python3
"""Hermetic unit and hygiene test suite for Bitflux (`bitflux` v2.2.0)."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

PLUGIN_DIR = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bitflux_colab as bf_colab  # noqa: E402
import cloud_hub_core as core  # noqa: E402
import cloud_hub_mcp as mcp_srv  # noqa: E402
import cloud_quota_analytics as cta  # noqa: E402


class TestBitfluxV2(unittest.TestCase):
    def test_colab_region_regex_handles_all_proxy_shards(self) -> None:
        cases = {
            "https://8080-m-hm-use1c0-1e2sqgvy9coqw-c.us-east1.prod.r.colab.dev": "us-east1",
            "https://8080-m-hm-usw4a0-3f9q8dihujf6y-a.us-west4.prod.r.colab.dev": "us-west4",
            "https://8080-m-hm-euw4b0-30adg84f92xlw-b.europe-west4.prod.r.colab.dev": "europe-west4",
        }
        for url, expected in cases.items():
            m = core.COLAB_REGION_RE.search(url)
            self.assertIsNotNone(m, f"Failed matching region in {url}")
            assert m is not None
            self.assertEqual(m.group(1).lower(), expected)
            self.assertIn(expected, core.CLOUD_REGION_LABELS)

    def test_global_sessions_json_infers_project_from_session_name(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_sessions = pathlib.Path(td) / "colab-cli" / "sessions.json"
            fake_sessions.parent.mkdir(parents=True)
            fake_sessions.write_text(
                json.dumps({
                    "physproof-w2": {
                        "endpoint": "m-hm-usw4a0-test",
                        "url": "https://8080-m-hm-usw4a0-test-c.us-west4.prod.r.colab.dev",
                        "machine_shape": "HIGH_RAM",
                        "variant": "DEFAULT",
                        "kernel_id": "61efd3ed-49cf-41d9",
                        "session_id": "46a8ee74-0000",
                        "last_execution": ["/tmp/remote_delta_build.py", None, "2026-12-15 11:00:00"],
                    }
                }),
                encoding="utf-8",
            )
            with mock.patch.object(core, "COLAB_SESSIONS_FILE", fake_sessions), \
                 mock.patch.object(core, "_watched_project_roots", return_value=[]):
                ep_map = core._scan_colab_state_files({})
            meta = ep_map["m-hm-usw4a0-test"]
            self.assertEqual(meta["project"], "PhysProof")
            self.assertEqual(meta["region"], "us-west4")
            self.assertEqual(meta["runner_script"], "remote_delta_build.py")
            self.assertEqual(meta["kernel_id_short"], "61efd3ed")

    def test_dual_account_interval_attribution_and_post_reset_rollover(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            db_p = tmp / "analytics.db"
            con = sqlite3.connect(str(db_p))
            con.executescript(
                """
                CREATE TABLE token_sessions (
                    conversation_id TEXT PRIMARY KEY,
                    workspace TEXT,
                    category TEXT,
                    title TEXT
                );
                CREATE TABLE token_events (
                    conversation_id TEXT,
                    step_index INTEGER,
                    step_type TEXT,
                    host TEXT,
                    surface TEXT,
                    model TEXT,
                    input_tokens INTEGER,
                    cache_read_tokens INTEGER,
                    output_tokens INTEGER,
                    tool_calls_count INTEGER,
                    ts TEXT
                );
                """
            )
            now = dt.datetime.now(dt.timezone.utc)
            t_u1 = (now - dt.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
            t_switch2 = (now - dt.timedelta(hours=1, minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
            t_u2 = (now - dt.timedelta(minutes=50)).strftime("%Y-%m-%dT%H:%M:%SZ")
            t_switch3 = (now - dt.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
            t_u3 = (now - dt.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")

            con.execute("INSERT INTO token_sessions VALUES ('c1', 'PhysProof', 'Interactive Chat', 'Proof Run')")
            con.execute("INSERT INTO token_sessions VALUES ('c2', '(No Workspace)', 'Interactive Chat', 'Scratch')")
            con.execute(
                "INSERT INTO token_events VALUES ('c1', 1, 'PLANNER_RESPONSE', 'host-a', 'app', 'gemini-4-neon-xhigh', 20000, 300000, 2000, 4, ?)",
                (t_u1,),
            )
            con.execute(
                "INSERT INTO token_events VALUES ('c1', 2, 'PLANNER_RESPONSE', 'host-a', 'app', 'gemini-4-carbon-high', 10000, 150000, 1500, 2, ?)",
                (t_u2,),
            )
            con.execute(
                "INSERT INTO token_events VALUES ('c2', 1, 'PLANNER_RESPONSE', 'host-a', 'app', 'gemini-4-neon-xhigh', 30000, 90000, 3000, 1, ?)",
                (t_u2,),
            )
            con.execute(
                "INSERT INTO token_events VALUES ('c1', 3, 'PLANNER_RESPONSE', 'host-a', 'app', 'gemini-4-neon-xhigh', 15000, 200000, 2500, 3, ?)",
                (t_u3,),
            )
            con.commit()
            con.close()

            intervals = {
                "host-a": [
                    {"slot": "primary", "start": "2026-01-01T00:00:00Z", "end": t_switch2},
                    {"slot": "secondary", "start": t_switch2, "end": t_switch3},
                    {"slot": "tertiary", "start": t_switch3, "end": ""},
                ]
            }
            colab_sessions = [{"name": "physproof-w1", "project": "PhysProof", "est_cu_hr": 0.26}]
            with mock.patch.object(cta, "COMMAND_DECK_DB", db_p), \
                 mock.patch.object(cta, "_refresh_command_deck_index_fast", return_value=None):
                tok = cta._query_token_db(intervals, colab_sessions, [])

            w5 = tok["windows"]["5h"]
            self.assertEqual(w5["u1_total"], 322000)
            self.assertEqual(w5["u2_total"], 161500 + 123000)
            self.assertEqual(w5["u3_total"], 217500)
            self.assertEqual(w5["calls"], 4)

            phys = next(p for p in tok["by_project"] if p["key"] == "PhysProof")
            self.assertEqual(phys["active_colab_vms"], 1)
            self.assertAlmostEqual(phys["colab_cu_hr"], 0.26)
            self.assertEqual(phys["u1_total"], 322000)
            self.assertEqual(phys["u2_total"], 161500)
            self.assertEqual(phys["u3_total"], 217500)

            # Verify deterministic post-reset 100% rollover and Tri-Ultra (U1/U2/U3) cards
            past_5h = (now - dt.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
            fut_7d = (now + dt.timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
            ledger = {
                "slots": {
                    "primary": {
                        "badge": "U1",
                        "label": "Primary Ultra",
                        "weekly_left_pct": 6.0,
                        "weekly_reset": fut_7d,
                        "five_h_left_pct": 42.0,
                        "five_h_reset": past_5h,
                    },
                    "secondary": {
                        "badge": "U2",
                        "label": "Secondary Ultra",
                        "weekly_left_pct": 12.0,
                        "weekly_reset": fut_7d,
                        "five_h_left_pct": 18.0,
                        "five_h_reset": fut_7d,
                    },
                    "tertiary": {
                        "badge": "U3",
                        "label": "Tertiary Ultra",
                        "weekly_left_pct": 98.0,
                        "weekly_reset": fut_7d,
                        "five_h_left_pct": 95.0,
                        "five_h_reset": fut_7d,
                    },
                }
            }
            acct_def = {"primary_reserve_pct": 2.0, "slots": ledger["slots"]}
            cards = cta._enrich_account_cards(ledger, acct_def, {"nodes": {}}, tok, {}, {}, {})
            self.assertEqual([c["badge"] for c in cards], ["U1", "U2", "U3"])
            u1_card = next(c for c in cards if c["slot"] == "primary")
            u3_card = next(c for c in cards if c["slot"] == "tertiary")
            self.assertEqual(u1_card["usable_weekly_left_pct"], 4.0)
            self.assertEqual(u1_card["five_h_left_pct"], 100.0)
            self.assertTrue(u1_card["five_h_auto_reset"])
            self.assertEqual(u3_card["tokens_5h"], 217500)

            sugs = cta._build_smart_suggestions(cards, tok, {"sessions": colab_sessions}, {}, {"colab": {"balance_cu": 5000, "live_burn_cu_hr": 0.26}}, {"nodes": {}})
            self.assertGreaterEqual(len(sugs), 4)

    def test_mcp_ui_resource_and_sprites_bundle(self) -> None:
        html = mcp_srv._load_ui_html()
        self.assertIn("data:image/webp;base64,", html)
        self.assertIn("ultra_vault_u3", html)
        self.assertIn("Interactive Multi-Ultra Token &amp; Cloud Compute Flow Map", html)
        self.assertIn("GLOSSARY_ITEMS", html)
        self.assertLess(len(html.encode("utf-8")), 2 * 1024 * 1024)
        self.assertEqual(mcp_srv.SERVER_NAME, "bitflux_cloud")
        self.assertEqual(mcp_srv.APP_URI, "ui://bitflux/app.html")
        tool_names = {t["name"] for t in mcp_srv.TOOLS}
        self.assertIn("cloud_token_analytics", tool_names)
        self.assertIn("open_cloud_hub", tool_names)
        sw = next(t for t in mcp_srv.TOOLS if t["name"] == "cloud_switch_account")
        self.assertIn("tertiary", sw["inputSchema"]["properties"]["target"]["enum"])
        self.assertIn("start_colab_adc_login", sw["inputSchema"]["properties"]["action"]["enum"])

    def test_tri_ultra_colab_and_gcloud_treasury_accounting(self) -> None:
        colab_info = {
            "authenticated": True,
            "account": "u1@example.com",
            "balance_cu": 6994.3,
            "usage_rate_cu_hr": 10.31,
            "total_slots_configured": 3,
            "authenticated_slots": ["primary", "secondary"],
            "pending_auth_slots": ["tertiary"],
            "eligible_gpus": ["H100", "G4", "A100", "L4", "T4"],
            "eligible_tpus": ["V6E1", "V5E1"],
            "by_slot": {
                "primary": {
                    "slot": "primary", "badge": "U1", "label": "ULTRA 1", "email": "u1@example.com",
                    "authenticated": True, "auth_mode": "oauth2_keyring", "source": "live_api",
                    "balance_cu": 4994.3, "monthly_cu_grant": 2000.0, "usage_rate_cu_hr": 0.26,
                    "active_assignments_count": 1, "sessions": [{"name": "physproof-gut-pci"}],
                    "eligible_gpus": ["H100", "G4", "A100", "L4", "T4"], "eligible_tpus": ["V6E1"],
                },
                "secondary": {
                    "slot": "secondary", "badge": "U2", "label": "ULTRA 2", "email": "u2@example.com",
                    "authenticated": True, "auth_mode": "adc_isolated", "source": "live_api",
                    "balance_cu": 2000.0, "monthly_cu_grant": 2000.0, "usage_rate_cu_hr": 10.05,
                    "active_assignments_count": 1, "sessions": [{"name": "exp-ctrl-4d"}],
                    "eligible_gpus": ["H100", "G4", "A100", "L4", "T4"], "eligible_tpus": ["V6E1"],
                },
                "tertiary": {
                    "slot": "tertiary", "badge": "U3", "label": "ULTRA 3", "email": "u3@example.com",
                    "authenticated": False, "auth_mode": "unlinked", "source": "needs_colab_auth",
                    "balance_cu": None, "monthly_cu_grant": 2000.0, "usage_rate_cu_hr": 0.0,
                    "active_assignments_count": 0, "sessions": [],
                    "eligible_gpus": ["H100", "G4", "A100", "L4", "T4"], "eligible_tpus": ["V6E1"],
                },
            },
        }
        gcloud_info = {
            "authenticated": True,
            "account": "u2@example.com",
            "project": "",
            "live_vm_burn_usd_hr": 0.0,
            "bigquery_billing": {"enabled": True, "status": "live", "total_promo_credits_used_usd": 86.72, "mtd_gross_usd": 86.72},
            "by_slot": {
                "primary": {"slot": "primary", "badge": "U1", "label": "ULTRA 1", "config_name": "default", "is_active": False, "account": "u1@example.com", "credentialed": True, "project": "my-gcp-project", "projects": ["my-gcp-project"], "open_billing_accounts_count": 2, "credit_claim_status": "active_billing", "potential_monthly_grant_usd": 100.0, "running_vms_count": 0, "live_vm_burn_usd_hr": 0.0},
                "secondary": {"slot": "secondary", "badge": "U2", "label": "ULTRA 2", "config_name": "ultra-secondary", "is_active": True, "account": "u2@example.com", "credentialed": True, "project": "", "projects": [], "open_billing_accounts_count": 0, "credit_claim_status": "claimable_100_mo", "potential_monthly_grant_usd": 100.0, "running_vms_count": 0, "live_vm_burn_usd_hr": 0.0},
                "tertiary": {"slot": "tertiary", "badge": "U3", "label": "ULTRA 3", "config_name": "ultra-tertiary", "is_active": False, "account": "u3@example.com", "credentialed": False, "project": "", "projects": [], "open_billing_accounts_count": 0, "credit_claim_status": "needs_gcloud_login", "potential_monthly_grant_usd": 100.0, "running_vms_count": 0, "live_vm_burn_usd_hr": 0.0},
            },
        }
        credits_cfg = {
            "colab": {"plan_name": "Google AI Ultra", "cu_usd_rate": 0.10, "monthly_cu_grant": 2000.0},
            "gcloud": {
                "currency": "USD",
                "console_verified": {"verified_at": "2026-11-30T00:00:00Z", "total_remaining_usd": 110.0, "credits": []},
                "auto_accrual": {"enabled": False},
                "bigquery_billing": {"enabled": True, "project_id": "my-gcp-project"},
            },
        }
        tr = core.compute_treasury(colab_info, gcloud_info, credits_cfg)
        self.assertAlmostEqual(tr["colab"]["balance_cu"], 6994.3)
        self.assertAlmostEqual(tr["colab"]["total_monthly_cu_grant"], 6000.0)
        self.assertEqual(tr["colab"]["authenticated_slots"], ["primary", "secondary"])
        self.assertEqual(tr["colab"]["pending_auth_slots"], ["tertiary"])
        self.assertIn("secondary", tr["colab"]["by_slot"])
        self.assertAlmostEqual(tr["gcloud"]["remaining_usd"], 23.28, places=2)
        self.assertAlmostEqual(tr["gcloud"]["potential_tri_ultra_monthly_usd"], 300.0)
        self.assertEqual(tr["gcloud"]["by_slot"]["secondary"]["remaining_usd"], 0.0)
        self.assertEqual(tr["gcloud"]["by_slot"]["secondary"]["credit_claim_status"], "claimable_100_mo")

        # Verify bitflux-colab slot auto-selection picks highest CU balance slot
        chosen, _ = bf_colab.select_best_slot(colab_info)
        self.assertEqual(chosen, "primary")

    def test_bigquery_pins_owning_account_even_when_u2_is_active(self) -> None:
        captured: dict[str, str] = {}

        def fake_token(gcloud_bin: str, force: bool = False, account: str = "") -> str:
            captured["account"] = account
            return ""

        gcloud_info = {
            "authenticated": True,
            "account": "u2@example.com",
            "project": "",
            "configurations": [
                {"name": "default", "slot": "primary", "account": "u1@example.com", "project": "my-gcp-project", "credentialed": True, "is_active": False},
                {"name": "ultra-secondary", "slot": "secondary", "account": "u2@example.com", "project": "", "credentialed": True, "is_active": True},
            ],
            "by_slot": {
                "primary": {"account": "u1@example.com", "credentialed": True, "projects": ["my-gcp-project"]},
                "secondary": {"account": "u2@example.com", "credentialed": True, "projects": []},
            },
        }
        credits_cfg = {"gcloud": {"bigquery_billing": {"enabled": True, "project_id": "my-gcp-project", "dataset": "billing_export"}}}
        with mock.patch.object(core, "_get_gcloud_access_token", side_effect=fake_token):
            res = core._collect_bigquery_billing("gcloud", gcloud_info, credits_cfg, force=True)
        self.assertEqual(captured.get("account"), "u1@example.com")
        self.assertEqual(res.get("account"), "u1@example.com")

    def test_zero_pii_and_no_hardcoded_user_paths(self) -> None:
        forbidden = re.compile(
            r"(@gmail\.com|abba\.chiasm|chiasm\.abba|C:\\Users\\[A-Za-z]|/Users/[A-Za-z]|100\.124\.|100\.79\.|whsec_[0-9A-Za-z]{8,}|crsr_[0-9A-Za-z]{8,})",
            re.IGNORECASE,
        )
        for p in PLUGIN_DIR.rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts or p.suffix in (".png", ".jpg", ".webp", ".pyc"):
                continue
            txt = p.read_text(encoding="utf-8", errors="replace")
            m = forbidden.search(txt)
            self.assertIsNone(m, f"Forbidden PII / hardcoded user path in {p.relative_to(PLUGIN_DIR)}: {m.group(0) if m else ''}")


if __name__ == "__main__":
    unittest.main()
