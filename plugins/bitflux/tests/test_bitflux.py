#!/usr/bin/env python3
"""Hermetic unit and hygiene test suite for Bitflux (`bitflux` v2.4.0)."""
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
import claude_telemetry as cl_tel  # noqa: E402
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
        self.assertIn("sync_peer", sw["inputSchema"]["properties"]["action"]["enum"])
        self.assertIn("triUltraSwarmMatrix", html)
        self.assertIn("cuExpiryRadarCard", html)
        self.assertIn("watchdogBanner", html)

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
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(core, "SHARED_CACHE_DIR", pathlib.Path(td)), \
                mock.patch.object(core, "_get_gcloud_access_token", side_effect=fake_token):
            res = core._collect_bigquery_billing("gcloud", gcloud_info, credits_cfg, force=True)
        self.assertEqual(captured.get("account"), "u1@example.com")
        self.assertEqual(res.get("account"), "u1@example.com")

    def test_sleeping_peer_fast_fail_circuit_breaker(self) -> None:
        core._SLEEPING_PEERS.clear()
        peer_meta = {"url": "https://sleeping-peer.example.invalid:8443"}
        with mock.patch("socket.create_connection", side_effect=OSError("timed out")) as m_conn:
            ok1, why1 = core._is_peer_reachable("sleep-host", peer_meta, timeout=0.1)
            self.assertFalse(ok1)
            self.assertIn("sleeping", why1)
            self.assertEqual(m_conn.call_count, 1)
            # Second call within TTL must hit circuit breaker cache with zero new socket calls
            ok2, why2 = core._is_peer_reachable("sleep-host", peer_meta, timeout=0.1)
            self.assertFalse(ok2)
            self.assertIn("circuit-breaker", why2)
            self.assertEqual(m_conn.call_count, 1)
        core._SLEEPING_PEERS.clear()

    def test_colab_log_bloat_guard_trims_preserving_tail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log_f = pathlib.Path(td) / "colab.log"
            filler = ("2026-12-01 INFO filler line " + ("x" * 180) + "\n") * 2000
            tail_json = '{"currentBalance": 4994.19, "eligibleGpus": ["H100", "G4", "A100", "L4", "T4"]}\n'
            log_f.write_text(filler + tail_json, encoding="utf-8")
            self.assertGreater(log_f.stat().st_size, 250_000)

            res = core.guard_colab_log_bloat(log_f, max_bytes=200_000, keep_bytes=80_000, force=True)
            self.assertTrue(res["trimmed"])
            self.assertGreater(res["freed_mb"], 0.0)
            self.assertLessEqual(log_f.stat().st_size, 80_000)
            content = log_f.read_text(encoding="utf-8")
            self.assertIn('"eligibleGpus": ["H100", "G4", "A100", "L4", "T4"]', content)

    def test_idle_gpu_watchdog_flags_gpu_and_exempts_cpu_high_ram(self) -> None:
        now_dt = dt.datetime(2026, 12, 17, 18, 0, 0, tzinfo=dt.timezone.utc)
        now_ts = now_dt.timestamp()
        idle_45m = (now_dt - dt.timedelta(minutes=45)).isoformat().replace("+00:00", "Z")
        idle_120m = (now_dt - dt.timedelta(minutes=120)).isoformat().replace("+00:00", "Z")
        sessions = [
            {
                "name": "exp-orphan-g4",
                "endpoint": "m-g4-1",
                "hardware": "G4",
                "variant": "GPU",
                "est_cu_hr": 10.05,
                "est_usd_hr": 1.01,
                "account_slot": "secondary",
                "account_badge": "U2",
                "host": "win-host",
                "last_exec_at": idle_45m,
            },
            {
                "name": "physproof-gut-pci",
                "endpoint": "m-cpu-1",
                "hardware": "CPU",
                "variant": "DEFAULT",
                "est_cu_hr": 0.26,
                "est_usd_hr": 0.03,
                "account_slot": "primary",
                "account_badge": "U1",
                "host": "win-host",
                "last_exec_at": idle_120m,
            },
            {
                "name": "exp-active-h100",
                "endpoint": "m-h100-1",
                "hardware": "H100",
                "variant": "GPU",
                "est_cu_hr": 14.50,
                "est_usd_hr": 1.45,
                "account_slot": "tertiary",
                "account_badge": "U3",
                "host": "win-host",
                "last_exec_at": idle_45m,
            },
        ]
        active_procs = [{"pid": 999, "command": "python run.py -s exp-active-h100"}]
        wd = core.evaluate_idle_gpu_watchdog(
            sessions,
            [],
            active_procs,
            {"colab": {"idle_gpu_warn_min": 30}},
            now_ts=now_ts,
            notify=False,
        )
        self.assertTrue(wd["has_alerts"])
        self.assertEqual(wd["ignored_cpu_sessions"], 1)
        self.assertEqual(wd["monitored_gpu_sessions"], 2)
        self.assertEqual(len(wd["alerts"]), 1)
        self.assertEqual(wd["alerts"][0]["session"], "exp-orphan-g4")
        self.assertEqual(wd["alerts"][0]["severity"], "critical")

    def test_90_day_cu_expiry_radar_and_zero_pii_surplus_budget(self) -> None:
        today = dt.date(2026, 12, 17)
        by_slot = {
            "primary": {"slot": "primary", "badge": "U1", "authenticated": True, "balance_cu": 4994.19, "monthly_cu_grant": 2500.0, "active_sessions_count": 1, "live_burn_cu_hr": 0.26},
            "secondary": {"slot": "secondary", "badge": "U2", "authenticated": True, "balance_cu": 2500.0, "monthly_cu_grant": 2500.0, "active_sessions_count": 0, "live_burn_cu_hr": 0.0},
            "tertiary": {"slot": "tertiary", "badge": "U3", "authenticated": True, "balance_cu": 2500.0, "monthly_cu_grant": 2500.0, "active_sessions_count": 0, "live_burn_cu_hr": 0.0},
        }
        radar = core.compute_colab_expiry_radar(by_slot, core.DEFAULT_CREDITS_CONFIG, today=today)
        self.assertEqual(radar["recommended_burn_slot"], "primary")
        self.assertEqual(radar["recommended_burn_badge"], "U1")
        self.assertEqual(radar["daily_sustainable_cu"], 250.0)
        self.assertEqual(radar["next_expiry_date"], "2027-01-21")
        self.assertEqual(radar["days_until_next_expiry"], 35)
        self.assertAlmostEqual(radar["next_expiry_cu"], 2494.19, places=2)
        self.assertGreater(radar["next_expiry_gpu_hours"]["g4_hours"], 200.0)

        with tempfile.TemporaryDirectory() as td:
            out_f = pathlib.Path(td) / "surplus_budget.json"
            tr = {
                "colab": {
                    "balance_cu": 9994.19,
                    "equiv_usd": 999.42,
                    "total_monthly_cu_grant": 7500.0,
                    "authenticated_slots": ["primary", "secondary", "tertiary"],
                    "total_slots_configured": 3,
                    "live_burn_cu_hr": 0.26,
                    "by_slot": by_slot,
                    "expiry_radar": radar,
                }
            }
            written = core.write_surplus_budget_file(tr, {}, target_path=out_f)
            self.assertEqual(written, out_f)
            raw = out_f.read_text(encoding="utf-8")
            self.assertNotIn("@", raw)
            data = json.loads(raw)
            self.assertTrue(data["zero_pii"])
            self.assertEqual(data["idle_pools_ready_for_parallel_gpu"], ["U2", "U3"])
            self.assertEqual(data["recommended_cli_flag"], "--slot u1")

    def test_bitflux_colab_zero_flag_autostream_and_gcp_guard_plan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_telem = pathlib.Path(td) / "compute_telem.py"
            fake_telem.write_text("# stub\n", encoding="utf-8")
            cmd, env_ovr, mode = bf_colab.build_colab_invocation(
                "u2",
                ["exec", "-s", "physproof-w3", "-f", "build.py"],
                colab_bin="colab",
                telem_script=fake_telem,
            )
            self.assertEqual(mode, "physproof_autostream:secondary")
            self.assertEqual(cmd[1], str(fake_telem))
            self.assertIn("colab-exec", cmd)
            self.assertIn("--slot", cmd)
            self.assertIn("u2", cmd)
            self.assertEqual(env_ovr.get("BITFLUX_AUTOSTREAM_ACTIVE"), "1")

            # Non-PhysProof sessions must NOT be intercepted
            self.assertIsNone(bf_colab.parse_autostream_exec_args(["exec", "-s", "pt-nb09-optix", "-f", "render.py"]))
            # Explicit --no-stream opts out cleanly
            self.assertIsNone(bf_colab.parse_autostream_exec_args(["exec", "-s", "physproof-w3", "-f", "build.py"], no_stream=True))

        plan = bf_colab.build_gcp_guard_plan("u2", "my-gcp-project-u2", "012345-ABCDEF-678901")
        self.assertEqual(plan["gcloud_config"], "ultra-secondary")
        self.assertTrue(any("--budget-amount=1USD" in c for _, c in plan["commands"]))
        self.assertTrue(any("billing_export" in " ".join(c) for _, c in plan["commands"]))

    def test_tri_ultra_multi_slot_gcloud_ledger_aggregation(self) -> None:
        colab_info = {"authenticated": True, "balance_cu": 9994.0, "usage_rate_cu_hr": 0.26, "total_slots_configured": 3, "authenticated_slots": ["primary", "secondary", "tertiary"], "by_slot": {}}
        gcloud_info = {
            "authenticated": True,
            "account": "u3@example.com",
            "project": "proj-u3",
            "live_vm_burn_usd_hr": 0.0,
            "bigquery_billing": {"enabled": True, "status": "live", "total_promo_credits_used_usd": 87.30, "mtd_gross_usd": 87.30},
            "bigquery_billing_by_slot": {
                "secondary": {"enabled": True, "status": "live", "total_promo_credits_used_usd": 12.50, "mtd_gross_usd": 12.50},
                "tertiary": {"enabled": True, "status": "awaiting_first_export", "total_promo_credits_used_usd": 0.0},
            },
            "by_slot": {
                "primary": {"slot": "primary", "badge": "U1", "label": "ULTRA 1", "config_name": "default", "is_active": False, "account": "u1@example.com", "credentialed": True, "project": "proj-u1", "projects": ["proj-u1"], "open_billing_accounts_count": 2, "credit_claim_status": "active_billing", "potential_monthly_grant_usd": 100.0},
                "secondary": {"slot": "secondary", "badge": "U2", "label": "ULTRA 2", "config_name": "ultra-secondary", "is_active": False, "account": "u2@example.com", "credentialed": True, "project": "proj-u2", "projects": ["proj-u2"], "open_billing_accounts_count": 1, "credit_claim_status": "active_billing", "potential_monthly_grant_usd": 100.0},
                "tertiary": {"slot": "tertiary", "badge": "U3", "label": "ULTRA 3", "config_name": "ultra-tertiary", "is_active": True, "account": "u3@example.com", "credentialed": True, "project": "proj-u3", "projects": ["proj-u3"], "open_billing_accounts_count": 1, "credit_claim_status": "active_billing", "potential_monthly_grant_usd": 100.0},
            },
        }
        credits_cfg = {
            "colab": {"plan_name": "Google AI Ultra", "cu_usd_rate": 0.10, "monthly_cu_grant": 2500.0},
            "gcloud": {
                "currency": "USD",
                "console_verified": {"verified_at": "2026-11-30T00:00:00Z", "total_remaining_usd": 110.0, "credits": []},
                "auto_accrual": {"enabled": False},
                "bigquery_billing": {"enabled": True, "project_id": "proj-u1"},
                "slot_ledgers": {
                    "secondary": {"billing_account_id": "000002-000002-000002", "project_id": "proj-u2", "console_verified": {"verified_at": "2026-12-17T00:00:00Z", "total_remaining_usd": 100.0, "credits": []}},
                    "tertiary": {"billing_account_id": "000003-000003-000003", "project_id": "proj-u3", "console_verified": {"verified_at": "2026-12-17T00:00:00Z", "total_remaining_usd": 100.0, "credits": []}},
                },
            },
        }
        tr = core.compute_treasury(colab_info, gcloud_info, credits_cfg)
        self.assertEqual(tr["gcloud"]["claimed_slots_count"], 3)
        self.assertEqual(tr["gcloud"]["claimable_slots_count"], 0)
        self.assertAlmostEqual(tr["gcloud"]["remaining_usd"], 210.20, places=2)
        self.assertAlmostEqual(tr["gcloud"]["by_slot"]["primary"]["remaining_usd"], 22.70, places=2)
        self.assertAlmostEqual(tr["gcloud"]["by_slot"]["secondary"]["remaining_usd"], 87.50, places=2)
        self.assertAlmostEqual(tr["gcloud"]["by_slot"]["tertiary"]["remaining_usd"], 100.0, places=2)
        self.assertAlmostEqual(tr["combined"]["total_usd_equiv"], 1209.60, places=2)

    def test_claude_module_jsonl_dedup_oauth_rollover_and_portfolio(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            proj_dir = tmp / "projects" / "-home-demo-Projects-demo-repo"
            proj_dir.mkdir(parents=True)
            now = dt.datetime.now(dt.timezone.utc)
            t1 = (now - dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            t2 = (now - dt.timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ")

            # Streaming chunks for msg_1 repeat usage twice; deduplication must NOT double count!
            lines = [
                json.dumps({
                    "type": "assistant",
                    "sessionId": "sess-aaa-111",
                    "timestamp": t1,
                    "message": {
                        "id": "msg_1",
                        "model": "claude-sonnet-4-5-20250929",
                        "usage": {
                            "input_tokens": 1000,
                            "cache_creation_input_tokens": 4000,
                            "cache_read_input_tokens": 20000,
                            "output_tokens": 200,
                        },
                    },
                }),
                json.dumps({
                    "type": "assistant",
                    "sessionId": "sess-aaa-111",
                    "timestamp": t1,
                    "message": {
                        "id": "msg_1",
                        "model": "claude-sonnet-4-5-20250929",
                        "usage": {
                            "input_tokens": 1000,
                            "cache_creation_input_tokens": 4000,
                            "cache_read_input_tokens": 20000,
                            "output_tokens": 600,
                        },
                    },
                }),
                json.dumps({
                    "type": "assistant",
                    "sessionId": "sess-aaa-111",
                    "timestamp": t2,
                    "message": {
                        "id": "msg_2",
                        "model": "claude-opus-4-6-20260101",
                        "usage": {
                            "input_tokens": 2000,
                            "cache_creation_input_tokens": 0,
                            "cache_read_input_tokens": 50000,
                            "output_tokens": 1000,
                        },
                    },
                }),
            ]
            (proj_dir / "sess-aaa-111.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

            tok = cl_tel.scan_claude_local_usage(tmp, now=now)
            w5 = tok["windows"]["5h"]
            self.assertEqual(w5["calls"], 2)
            self.assertEqual(w5["input"], 3000)
            self.assertEqual(w5["cache_write"], 4000)
            self.assertEqual(w5["cache_read"], 70000)
            self.assertEqual(w5["output"], 1600)
            self.assertEqual(w5["total"], 78600)
            self.assertGreater(w5["cache_hit_pct"], 90.0)
            self.assertEqual(tok["by_project"][0]["key"], "demo-repo")
            self.assertEqual(len(tok["by_model"]), 2)
            self.assertEqual(cl_tel.format_claude_model_label("claude-opus-4-6-20260101"), "Claude Opus 4.6")

            # Verify OAuth quota normalization & deterministic post-reset 100% rollover
            past_5h = (now - dt.timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
            fut_7d = (now + dt.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
            norm = cl_tel._normalize_oauth_usage_payload(
                {
                    "five_hour": {"utilization": 82.5, "resets_at": past_5h},
                    "seven_day": {"utilization": 34.0, "resets_at": fut_7d},
                    "seven_day_opus": {"utilization": 12.0, "resets_at": fut_7d},
                    "extra_usage": {"is_enabled": True, "monthly_limit": 50, "used_credits": 4.2, "utilization": 8.4},
                },
                status="live",
                fetched_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                subscription_type="max",
                rate_limit_tier="default_claude_max_20x",
                now=now,
            )
            self.assertTrue(norm["five_hour"]["auto_reset"])
            self.assertEqual(norm["five_hour"]["remaining_pct"], 100.0)
            self.assertEqual(norm["seven_day"]["remaining_pct"], 66.0)
            self.assertEqual(norm["seven_day_opus"]["remaining_pct"], 88.0)
            self.assertTrue(norm["extra_usage"]["is_enabled"])

            # Verify unified Tri-Ultra + Claude Subscription Portfolio & urgent renewal detection
            today = dt.date(2026, 12, 21)
            plan = cl_tel._inferred_plan_meta(
                {"plan_tier": "max_20x", "monthly_cost_usd": 200.0, "billing_day": 25, "subscription_status": "active"},
                norm,
                today=today,
            )
            port = cl_tel.build_subscription_portfolio(
                plan,
                credits_cfg=core.DEFAULT_CREDITS_CONFIG,
                analytics_accounts=[],
                today=today,
            )
            by_id = {it["id"]: it for it in port["items"]}
            self.assertEqual(by_id["primary"]["next_renewal_date"], "2026-12-23")
            self.assertTrue(by_id["primary"]["urgent"])
            self.assertEqual(by_id["secondary"]["next_renewal_date"], "2027-01-15")
            self.assertEqual(by_id["tertiary"]["next_renewal_date"], "2027-01-16")
            self.assertEqual(by_id["claude"]["next_renewal_date"], "2026-12-25")
            self.assertTrue(by_id["claude"]["urgent"])

            # Verify MCP tools & UI HTML Claude integration
            tool_names = {t["name"] for t in mcp_srv.TOOLS}
            self.assertIn("cloud_claude_status", tool_names)
            self.assertIn("cloud_configure_claude", tool_names)
            open_t = next(t for t in mcp_srv.TOOLS if t["name"] == "open_cloud_hub")
            self.assertIn("claude", open_t["inputSchema"]["properties"]["tab"]["enum"])
            html = mcp_srv._load_ui_html()
            self.assertIn('id="pane-claude"', html)
            self.assertIn("renderClaudeTab", html)
            self.assertIn("claude_vault", html)

            # Verify Cowork scratch project label & ~/.claude.json non-PII plan auto-detection
            self.assertEqual(
                cl_tel.decode_claude_project_name(
                    "-home-user-.config-Claude-scratch-workspaces-a3a250d4-scratch-2026-12-21"
                ),
                "Claude Cowork Scratch",
            )
            fake_cj = tmp / ".claude.json"
            fake_cj.write_text(
                json.dumps({
                    "oauthAccount": {
                        "billingType": "stripe_subscription",
                        "organizationType": "claude_max",
                        "organizationRateLimitTier": "default_claude_max_20x",
                        "hasExtraUsageEnabled": True,
                        "subscriptionCreatedAt": "2025-06-25T22:07:05Z",
                    },
                    "cachedExtraUsageDisabledReason": "out_of_credits",
                }),
                encoding="utf-8",
            )
            meta = cl_tel._read_claude_account_profile_meta(fake_cj)
            self.assertEqual(meta["rate_limit_tier"], "default_claude_max_20x")
            self.assertEqual(meta["inferred_billing_day"], 25)
            self.assertTrue(meta["has_extra_usage_enabled"])

    def test_bitflux_mcp_claude_toolset_fail_closed(self) -> None:
        import subprocess
        reqs = "\n".join(
            json.dumps(m)
            for m in [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "cloud_switch_account", "arguments": {"action": "status"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "open_cloud_hub", "arguments": {}}},
            ]
        ) + "\n"
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "cloud_hub_mcp.py"), "--toolset", "claude"],
            input=reqs,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        resps = {r["id"]: r["result"] for r in (json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip())}
        offered = {t["name"] for t in resps[2]["tools"]}
        self.assertEqual(offered, set(mcp_srv.CLAUDE_TOOLSET_ALLOWLIST))
        self.assertNotIn("cloud_switch_account", offered)
        self.assertNotIn("cloud_configure_credits", offered)
        self.assertNotIn("open_cloud_hub", offered)
        self.assertTrue(resps[3]["isError"])
        self.assertIn("disabled in --toolset claude", resps[3]["content"][0]["text"])
        self.assertTrue(resps[4]["isError"])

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
