#!/usr/bin/env python3
"""Isolated unit & stdio JSON-RPC tests for Cortex 2.7 Unified Comms (`cortex_comms.py` + `cortex_mcp.py`).

Uses strictly temporary directories, local loopback mock HTTP servers, and fake CLI shims —
zero mutations to live ~/.gemini/cortex, ~/.config/messages-mesh, or ~/.config/fastmail-bridge.
"""
from __future__ import annotations

import http.server
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cortex_comms
import cortex_engine
import cortex_mcp
import safety_guard

# Constructed dynamically so secret scanners never flag test fixtures
FAKE_FM_TOKEN = "fmu1" + "-TestValidToken9876543210"
FAKE_FM_STALE = "fmu1" + "-StaleExpiredToken1111111"


def _seed_messages_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE threads (
            thread_key TEXT PRIMARY KEY, gm_conv_id TEXT, display_name TEXT,
            participants_json TEXT, is_group INTEGER, protocol_hint TEXT,
            bucket TEXT, pinned INTEGER, muted INTEGER, unread_count INTEGER,
            last_msg_ts_ms INTEGER, last_preview TEXT, last_otp_code TEXT,
            draft_text TEXT, draft_source TEXT, draft_updated_ms INTEGER, updated_at_ms INTEGER
        );
        CREATE TABLE messages (
            id TEXT PRIMARY KEY, thread_key TEXT, gm_msg_id TEXT, android_id TEXT,
            direction TEXT, sender_e164 TEXT, sender_name TEXT, protocol TEXT,
            body TEXT, is_otp INTEGER, otp_code TEXT, is_deleted INTEGER, ts_ms INTEGER
        );
        CREATE TABLE media (
            sha256 TEXT PRIMARY KEY, message_id TEXT, filename TEXT, mime_type TEXT,
            local_relpath TEXT, synced_local INTEGER
        );
        CREATE VIRTUAL TABLE messages_fts USING fts5(
            msg_id UNINDEXED, thread_key UNINDEXED, body, sender_name, sender_e164, thread_name
        );
        INSERT INTO threads VALUES (
            'dm:+13605550101', '', 'Alex', '["+13605550101"]', 0, 'rcs', 'people',
            1, 0, 1, 1797390000000, 'Ferry timetable updated for Friday', '', 'On my way!', 'ai',
            1797390001000, 1797390001000
        );
        INSERT INTO messages VALUES (
            'm1', 'dm:+13605550101', '', 'sms:1', 'in', '+13605550101', 'Alex', 'rcs',
            'Ferry timetable updated for Friday departure at 5pm', 0, '', 0, 1797390000000
        );
        INSERT INTO messages VALUES (
            'm2', 'sc:22000', '', 'sms:2', 'in', '22000', 'BankAlert', 'sms',
            'Your security verification code is 742910', 1, '742910', 0, 1797390005000
        );
        INSERT INTO media VALUES (
            'deadbeef1234', 'm1', 'ferry.png', 'image/png', 'ab/deadbeef1234.png', 1
        );
        INSERT INTO messages_fts VALUES (
            'm1', 'dm:+13605550101', 'Ferry timetable updated for Friday departure at 5pm',
            'Alex', '+13605550101', 'Alex'
        );
        INSERT INTO messages_fts VALUES (
            'm2', 'sc:22000', 'Your security verification code is 742910',
            'BankAlert', '22000', 'BankAlert'
        );
        """
    )
    conn.commit()
    conn.close()


def _seed_life_os_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE correspondence_index (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            external_id TEXT NOT NULL,
            thread_id TEXT NOT NULL DEFAULT '',
            timestamp TEXT NOT NULL DEFAULT '',
            sender_or_owner TEXT NOT NULL DEFAULT '',
            recipients TEXT NOT NULL DEFAULT '',
            title_or_subject TEXT NOT NULL DEFAULT '',
            snippet_or_body TEXT NOT NULL DEFAULT '',
            labels_or_path TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            mime_type TEXT NOT NULL DEFAULT '',
            importance_score INTEGER NOT NULL DEFAULT 0,
            category TEXT NOT NULL DEFAULT 'reference_doc',
            triage_status TEXT NOT NULL DEFAULT 'triaged',
            linked_action_slug TEXT NOT NULL DEFAULT '',
            raw_meta_json TEXT NOT NULL DEFAULT '{}',
            ingested_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            UNIQUE(source, external_id)
        );
        CREATE VIRTUAL TABLE correspondence_fts USING fts5(
            source, sender_or_owner, title_or_subject, snippet_or_body, labels_or_path, category,
            content='correspondence_index', content_rowid='id'
        );
        CREATE TRIGGER corr_ai AFTER INSERT ON correspondence_index BEGIN
            INSERT INTO correspondence_fts(rowid, source, sender_or_owner, title_or_subject, snippet_or_body, labels_or_path, category)
            VALUES (new.id, new.source, new.sender_or_owner, new.title_or_subject, new.snippet_or_body, new.labels_or_path, new.category);
        END;
        INSERT INTO correspondence_index(
            source, external_id, thread_id, timestamp, sender_or_owner, title_or_subject, snippet_or_body, url
        ) VALUES (
            'fastmail', 'fm-local-1', 'th-fm-1', '2026-12-20T18:00:00Z',
            'harbor@example.com', 'Ferry reservation confirmed',
            'Your Friday ferry crossing reservation is confirmed for 5pm.', ''
        );
        INSERT INTO correspondence_index(
            source, external_id, thread_id, timestamp, sender_or_owner, title_or_subject, snippet_or_body, url
        ) VALUES (
            'gmail', 'gm-local-1', 'th-gm-1', '2026-12-20T19:00:00Z',
            'tickets@example.com', 'Ferry terminal parking pass',
            'Attached is your prepaid ferry terminal parking pass.',
            'https://mail.google.com/mail/u/0/#all/th-gm-1'
        );
        """
    )
    conn.commit()
    conn.close()


class _MockJmapServer:
    """Tiny local RFC 8620/8621 JMAP mock server supporting 401 refresh and all 7 Fastmail tools."""

    def __init__(self, valid_token: str = FAKE_FM_TOKEN) -> None:
        self.valid_token = valid_token
        self.calls: List[Dict[str, Any]] = []
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_json(self, code: int, obj: Any) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _authed(self) -> bool:
                return self.headers.get("Authorization") == f"Bearer {parent.valid_token}"

            def do_GET(self) -> None:
                if self.path == "/jmap/session":
                    if not self._authed():
                        self._send_json(401, {"error": "unauthorized"})
                        return
                    host, port = self.server.server_address[:2]
                    self._send_json(
                        200,
                        {
                            "username": "user@example.com",
                            "apiUrl": f"http://{host}:{port}/jmap/api",
                            "primaryAccounts": {"urn:ietf:params:jmap:mail": "u-acct-1"},
                            "accounts": {"u-acct-1": {"name": "user@example.com"}},
                            "capabilities": {
                                "urn:ietf:params:jmap:core": {},
                                "urn:ietf:params:jmap:mail": {},
                                "urn:ietf:params:jmap:submission": {},
                            },
                        },
                    )
                    return
                self._send_json(404, {"error": "not_found"})

            def do_POST(self) -> None:
                if self.path != "/jmap/api":
                    self._send_json(404, {"error": "not_found"})
                    return
                if not self._authed():
                    self._send_json(401, {"error": "unauthorized"})
                    return
                cl = int(self.headers.get("Content-Length") or 0)
                req_data = json.loads(self.rfile.read(cl).decode("utf-8"))
                parent.calls.append(req_data)
                responses: List[Any] = []
                for mname, margs, cid in req_data.get("methodCalls", []):
                    if mname == "Mailbox/get":
                        responses.append(
                            [
                                "Mailbox/get",
                                {
                                    "list": [
                                        {"id": "mb-inbox", "name": "Inbox", "role": "inbox", "unreadEmails": 2, "totalEmails": 12},
                                        {"id": "mb-drafts", "name": "Drafts", "role": "drafts", "unreadEmails": 0, "totalEmails": 1},
                                        {"id": "mb-archive", "name": "Archive", "role": "archive", "unreadEmails": 0, "totalEmails": 40},
                                        {"id": "mb-trash", "name": "Trash", "role": "trash", "unreadEmails": 0, "totalEmails": 0},
                                        {"id": "mb-trips", "name": "Trips", "role": None, "unreadEmails": 0, "totalEmails": 3},
                                    ]
                                },
                                cid,
                            ]
                        )
                    elif mname == "Identity/get":
                        responses.append(
                            [
                                "Identity/get",
                                {"list": [{"id": "id1", "name": "Mischa", "email": "user@example.com"}]},
                                cid,
                            ]
                        )
                    elif mname == "Email/query":
                        responses.append(["Email/query", {"ids": ["fm-live-9", "fm-local-1"]}, cid])
                    elif mname == "Thread/get":
                        responses.append(["Thread/get", {"list": [{"id": "th-fm-9", "emailIds": ["fm-live-9"]}]}, cid])
                    elif mname == "Email/get":
                        if margs.get("fetchHTMLBodyValues"):
                            responses.append(
                                [
                                    "Email/get",
                                    {
                                        "list": [
                                            {
                                                "id": "fm-live-9",
                                                "threadId": "th-fm-9",
                                                "messageId": ["<m9@example.com>"],
                                                "subject": "Live Ferry Alert",
                                                "from": [{"name": "WSDOT", "email": "alerts@example.com"}],
                                                "to": [{"email": "user@example.com"}],
                                                "cc": [],
                                                "receivedAt": "2026-12-21T10:00:00Z",
                                                "keywords": {"$seen": True},
                                                "textBody": [],
                                                "htmlBody": [{"partId": "h1"}],
                                                "bodyValues": {
                                                    "h1": {
                                                        "value": "<style>body{color:red}</style><p>Ferry boarding &amp; gates open at <b>4:45pm</b>.</p>"
                                                    }
                                                },
                                            }
                                        ]
                                    },
                                    cid,
                                ]
                            )
                        else:
                            responses.append(
                                [
                                    "Email/get",
                                    {
                                        "list": [
                                            {
                                                "id": "fm-live-9",
                                                "threadId": "th-fm-9",
                                                "subject": "Live Ferry Alert",
                                                "from": [{"name": "WSDOT", "email": "alerts@example.com"}],
                                                "to": [{"email": "user@example.com"}],
                                                "receivedAt": "2026-12-21T10:00:00Z",
                                                "preview": "Ferry boarding opens at 4:45pm.",
                                                "keywords": {},
                                                "mailboxIds": {"mb-inbox": True},
                                            },
                                            {
                                                "id": "fm-local-1",
                                                "threadId": "th-fm-1",
                                                "subject": "Ferry reservation confirmed",
                                                "from": [{"email": "harbor@example.com"}],
                                                "to": [{"email": "user@example.com"}],
                                                "receivedAt": "2026-12-20T18:00:00Z",
                                                "preview": "Live copy of ferry reservation.",
                                                "keywords": {"$seen": True},
                                                "mailboxIds": {"mb-inbox": True},
                                            },
                                        ]
                                    },
                                    cid,
                                ]
                            )
                    elif mname == "Email/set":
                        if margs.get("create"):
                            responses.append(
                                ["Email/set", {"created": {"d1": {"id": "draft-42", "threadId": "th-draft-42"}}}, cid]
                            )
                        else:
                            upd = {eid: None for eid in (margs.get("update") or {}).keys()}
                            responses.append(["Email/set", {"updated": upd, "notUpdated": {}}, cid])
                self._send_json(200, {"methodResponses": responses})

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.srv.server_address[1]
        self.session_url = f"http://127.0.0.1:{self.port}/jmap/session"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()


class _MockMessagesdServer:
    """Minimal local messagesd HTTP API mock."""

    def __init__(self) -> None:
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send(self, code: int, obj: Any) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if self.path.startswith("/v1/status"):
                    self._send(200, {"ok": True, "node_name": "test-node", "active_leader": "test-node", "is_leader": True, "stats": {"messages_total": 5}})
                    return
                if self.path.startswith("/v1/search"):
                    self._send(
                        200,
                        {
                            "ok": True,
                            "count": 1,
                            "messages": [
                                {
                                    "id": "live-m99",
                                    "thread_key": "dm:+13605559999",
                                    "thread_name": "Sam",
                                    "sender_name": "Sam",
                                    "direction": "in",
                                    "protocol": "rcs",
                                    "ts_ms": 1797400000000,
                                    "body": "Live messagesd ferry ping",
                                }
                            ],
                        },
                    )
                    return
                self._send(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:
                cl = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(cl).decode("utf-8")) if cl else {}
                if self.path == "/v1/draft":
                    self._send(200, {"ok": True, "staged": True, "thread_key": body.get("thread_key")})
                    return
                self._send(200, {"ok": True})

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.srv.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()


class TestCortexUnifiedComms(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cortex_dir = self.root / "cortex"
        self.cortex_dir.mkdir()
        self.msg_dir = self.root / "messages-mesh"
        self.msg_dir.mkdir()
        (self.msg_dir / "media").mkdir()
        self.msg_cfg_path = self.root / "messages_config.json"
        self.msg_cfg_path.write_text(
            json.dumps({"listen_addr": "127.0.0.1:1", "data_dir": str(self.msg_dir), "peers": []}),
            encoding="utf-8",
        )
        self.fm_token_file = self.root / "fastmail_jmap_token"
        self.orig_env = dict(os.environ)
        os.environ["CORTEX_NO_SYNC"] = "1"
        os.environ["CORTEX_DIR"] = str(self.cortex_dir)
        os.environ["MESSAGES_MESH_DATA_DIR"] = str(self.msg_dir)
        os.environ["MESSAGES_MESH_CONFIG"] = str(self.msg_cfg_path)
        os.environ["FASTMAIL_TOKEN_FILE"] = str(self.fm_token_file)
        os.environ.pop("FASTMAIL_API_TOKEN", None)
        os.environ.pop("FASTMAIL_SESSION_URL", None)
        os.environ["GMAIL_CLI_BIN"] = "disabled"
        os.environ.pop("LIFE_OS_DB", None)
        cortex_comms.reset_fastmail_cache()
        if os.name == "nt":
            self._run_fake_scripts_with_python()

    def _run_fake_scripts_with_python(self) -> None:
        """Windows ignores the #! line, so start the stand-in commands through this Python."""
        real_run = subprocess.run

        def run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(cmd, list) and str(cmd[0]).endswith(".py"):
                cmd = [sys.executable, *cmd]
            return real_run(cmd, *args, **kwargs)

        patcher = mock.patch.object(subprocess, "run", run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self.orig_env)
        cortex_comms.reset_fastmail_cache()
        self.tmp.cleanup()

    def _write_fake_script(self, name: str, py_body: str) -> Path:
        p = self.root / name
        p.write_text(f"#!{sys.executable}\n{py_body}\n", encoding="utf-8")
        if os.name != "nt":
            p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return p

    def test_tool_and_safety_guard_registration(self) -> None:
        by_name = {t["name"]: t for t in cortex_mcp.TOOLS}
        expected_messages = {
            "open_messages_hub", "messages_status", "messages_list_threads", "messages_get_thread",
            "messages_list_messages", "messages_search", "messages_search_contacts", "messages_get_otp",
            "messages_send", "messages_stage_draft", "messages_start_chat", "messages_react",
            "messages_update_thread", "messages_download_media", "messages_sync_now", "messages_failover_control",
        }
        expected_fastmail = {
            "fastmail_status", "fastmail_configure_token", "fastmail_list_mailboxes",
            "fastmail_search", "fastmail_read_thread", "fastmail_create_draft", "fastmail_triage",
        }
        self.assertTrue(expected_messages.issubset(by_name.keys()))
        self.assertTrue(expected_fastmail.issubset(by_name.keys()))
        self.assertIn("cortex_comms_search", by_name)

        # Only cortex_recall & memory_search are eager (alwaysLoad); all 24 comms tools stay lazy
        for tname in expected_messages | expected_fastmail | {"cortex_comms_search"}:
            self.assertFalse(by_name[tname].get("_meta", {}).get("antigravity/alwaysLoad", False), f"{tname} should be lazy")

        open_msg = by_name["open_messages_hub"]
        self.assertEqual(open_msg["_meta"]["ui"]["resourceUri"], "ui://cortex/messages.html")
        self.assertEqual(
            open_msg["_meta"]["com.google.antigravity/ui"]["entrypoints"],
            [{"type": "aux_pane", "title": "Messages"}, {"type": "global", "title": "Messages"}],
        )

        # cortex_recall exposes include_comms & limit_comms
        recall_props = by_name["cortex_recall"]["inputSchema"]["properties"]
        self.assertIn("include_comms", recall_props)
        self.assertIn("limit_comms", recall_props)

        # Safety guard auto-approves read-only comms tools, never mutating send/triage/draft tools
        for ro in ("cortex_comms_search", "messages_search", "messages_get_otp", "fastmail_search", "fastmail_read_thread", "open_messages_hub"):
            self.assertIn(ro, safety_guard.CORTEX_READ_ONLY_TOOLS)
        for rw in ("messages_send", "messages_stage_draft", "fastmail_create_draft", "fastmail_triage", "fastmail_configure_token"):
            self.assertNotIn(rw, safety_guard.CORTEX_READ_ONLY_TOOLS)

    def test_messages_offline_sqlite_and_live_http(self) -> None:
        _seed_messages_db(self.msg_dir / "messages.db")
        cfg = cortex_comms.load_messages_config()

        st, err = cortex_comms.dispatch_messages_tool("messages_status", {}, cfg=cfg)
        self.assertFalse(err)
        self.assertTrue(st["offline_fallback"])
        self.assertEqual(st["stats"]["messages_total"], 2)

        sr, err = cortex_comms.dispatch_messages_tool("messages_search", {"query": "Ferry"}, cfg=cfg)
        self.assertFalse(err)
        self.assertEqual(sr["count"], 1)
        self.assertIn("Friday", sr["messages"][0]["body"])

        lm, err = cortex_comms.dispatch_messages_tool("messages_list_messages", {"thread_key": "dm:+13605550101"}, cfg=cfg)
        self.assertFalse(err)
        self.assertEqual(lm["thread"]["display_name"], "Alex")
        self.assertEqual(lm["thread"]["draft_text"], "On my way!")

        # The code in this database is old: offline, like the daemon, only the last 15 minutes count by default.
        otp, err = cortex_comms.dispatch_messages_tool("messages_get_otp", {"sender": "BankAlert"}, cfg=cfg)
        self.assertFalse(otp["found"])
        any_age = 100 * 365 * 86400
        otp, err = cortex_comms.dispatch_messages_tool("messages_get_otp", {"sender": "BankAlert", "max_age_s": any_age}, cfg=cfg)
        self.assertFalse(err)
        self.assertTrue(otp["found"])
        self.assertEqual(otp["otp_code"], "742910")

        contacts, err = cortex_comms.dispatch_messages_tool("messages_search_contacts", {"query": "Alex"}, cfg=cfg)
        self.assertFalse(err)
        self.assertEqual(contacts["count"], 1)

        med, err = cortex_comms.dispatch_messages_tool("messages_download_media", {"sha256": "deadbeef1234"}, cfg=cfg)
        self.assertFalse(err)
        self.assertTrue(med["local_path"].endswith("deadbeef1234.png"))

        hub, err = cortex_comms.dispatch_messages_tool("open_messages_hub", {"bucket": "people"}, cfg=cfg)
        self.assertFalse(err)
        self.assertEqual(len(hub["threads"]), 1)

        # Tier-1 live HTTP messagesd server
        mock_srv = _MockMessagesdServer()
        try:
            self.msg_cfg_path.write_text(
                json.dumps({"listen_addr": mock_srv.base_url, "data_dir": str(self.msg_dir), "peers": []}),
                encoding="utf-8",
            )
            live_st, err = cortex_comms.dispatch_messages_tool("messages_status", {})
            self.assertFalse(err)
            self.assertTrue(live_st["is_leader"])
            draft_res, err = cortex_comms.dispatch_messages_tool("messages_stage_draft", {"thread_key": "dm:+13605550101", "text": "Draft"})
            self.assertFalse(err)
            self.assertTrue(draft_res["staged"])
        finally:
            mock_srv.close()

    def test_fastmail_jmap_tools_and_401_refresh(self) -> None:
        jmap = _MockJmapServer(valid_token=FAKE_FM_TOKEN)
        try:
            os.environ["FASTMAIL_SESSION_URL"] = jmap.session_url
            # Seed stale token locally + fake `op` returning the fresh token on 401 refresh!
            self.fm_token_file.write_text(FAKE_FM_STALE + "\n", encoding="utf-8")
            fake_op = self._write_fake_script(
                "fake_op.py",
                f"import sys\nif sys.argv[1:2] == ['read']:\n    print({FAKE_FM_TOKEN!r})\nelse:\n    print('{{}}')\n",
            )
            os.environ["OP_BIN"] = str(fake_op)

            # 1. fastmail_status hits 401 on stale token -> auto-refreshes via op -> caches fresh token
            st, err = cortex_comms.dispatch_fastmail_tool("fastmail_status", {})
            self.assertFalse(err)
            self.assertTrue(st["connected"])
            self.assertEqual(st["accountId"], "u-acct-1")
            self.assertEqual(self.fm_token_file.read_text(encoding="utf-8").strip(), FAKE_FM_TOKEN)

            # 2. fastmail_list_mailboxes
            mbs, err = cortex_comms.dispatch_fastmail_tool("fastmail_list_mailboxes", {})
            self.assertFalse(err)
            self.assertTrue(any(m["role"] == "inbox" for m in mbs))

            # 3. fastmail_search
            emails, err = cortex_comms.dispatch_fastmail_tool("fastmail_search", {"text": "Ferry", "limit": 5})
            self.assertFalse(err)
            self.assertEqual(len(emails), 2)

            # 4. fastmail_read_thread strips HTML cleanly
            thread, err = cortex_comms.dispatch_fastmail_tool("fastmail_read_thread", {"thread_id": "th-fm-9"})
            self.assertFalse(err)
            self.assertEqual(thread[0]["bodySource"], "html-stripped")
            self.assertIn("Ferry boarding & gates open at 4:45pm.", thread[0]["body"])
            self.assertNotIn("<style>", thread[0]["body"])

            # 5. fastmail_create_draft
            draft, err = cortex_comms.dispatch_fastmail_tool(
                "fastmail_create_draft",
                {"to": ["dest@example.com"], "subject": "Hi", "body_text": "Hello world"},
            )
            self.assertFalse(err)
            self.assertTrue(draft["created"])
            self.assertEqual(draft["draftId"], "draft-42")
            self.assertEqual(draft["from"][0]["name"], "Mischa")

            # 6. fastmail_triage (move by case-insensitive mailbox_name)
            tr, err = cortex_comms.dispatch_fastmail_tool(
                "fastmail_triage",
                {"email_ids": ["fm-live-9"], "action": "move", "mailbox_name": "trips"},
            )
            self.assertFalse(err)
            self.assertTrue(tr["ok"])
            self.assertEqual(tr["targetMailbox"]["id"], "mb-trips")

            # 7. fastmail_configure_token verifies prefix & writes without echoing secret
            cfg_res, err = cortex_comms.dispatch_fastmail_tool("fastmail_configure_token", {"token": FAKE_FM_TOKEN})
            self.assertFalse(err)
            self.assertTrue(cfg_res["configured"])
            self.assertNotIn(FAKE_FM_TOKEN, json.dumps(cfg_res))
        finally:
            jmap.close()

    def test_unified_comms_search_and_cortex_recall(self) -> None:
        _seed_messages_db(self.msg_dir / "messages.db")
        _seed_life_os_db(self.cortex_dir / "life_os.db")
        jmap = _MockJmapServer(valid_token=FAKE_FM_TOKEN)
        try:
            os.environ["FASTMAIL_SESSION_URL"] = jmap.session_url
            self.fm_token_file.write_text(FAKE_FM_TOKEN + "\n", encoding="utf-8")
            fake_gmail = self._write_fake_script(
                "fake_gmail.py",
                """import json, sys
print(json.dumps([
    {"id": "gm-live-7", "threadId": "th-gm-7", "subject": "Ferry weather advisory", "from": "marine@example.com", "snippet": "Calm seas for Friday ferry"},
    {"id": "gm-local-1", "threadId": "th-gm-1", "subject": "Ferry terminal parking pass", "snippet": "Duplicate should dedupe"}
]))
""",
            )
            os.environ["GMAIL_CLI_BIN"] = str(fake_gmail)

            # 1. Direct cortex_comms_search across all 3 channels
            res = cortex_comms.search_comms(self.cortex_dir, "Ferry", limit=5)
            self.assertEqual(len(res["messages"]), 1)
            self.assertEqual(res["messages"][0]["source"], "messages_db")
            # Fastmail merged live JMAP + local life_os.db deduplicated (fm-live-9 + fm-local-1 = 2)
            self.assertEqual(len(res["fastmail"]), 2)
            self.assertEqual({e["id"] for e in res["fastmail"]}, {"fm-live-9", "fm-local-1"})
            # Gmail merged live CLI + local life_os.db deduplicated by thread_id (th-gm-7 + th-gm-1 = 2)
            self.assertEqual(len(res["gmail"]), 2)
            self.assertEqual({e["thread_id"] for e in res["gmail"]}, {"th-gm-7", "th-gm-1"})
            self.assertEqual(res["total_hits"], 5)

            # 2. Channel subset + live_fallback=False
            local_only = cortex_comms.search_comms(
                self.cortex_dir, "Ferry", channels=["fastmail"], limit=5, live_fallback=False
            )
            self.assertEqual(len(local_only["messages"]), 0)
            self.assertEqual(len(local_only["fastmail"]), 1)
            self.assertEqual(local_only["fastmail"][0]["source"], "life_os_db")

            # 3. Embedded inside cortex_recall (include_comms=True vs False)
            conn = cortex_engine.init_cortex_db(self.cortex_dir)
            try:
                cortex_mcp.handle_tool(
                    "memory_store",
                    {"title": "Ferry booking note", "content": "Always arrive 20 minutes early for the Friday ferry.", "category": "fact"},
                    self.cortex_dir,
                    conn,
                )
                rec_with = cortex_mcp.handle_tool(
                    "cortex_recall", {"query": "Ferry", "include_comms": True, "limit_comms": 5}, self.cortex_dir, conn
                )["structuredContent"]
                self.assertIn("comms", rec_with)
                self.assertGreaterEqual(len(rec_with["memories"]), 1)
                self.assertEqual(len(rec_with["comms"]["messages"]), 1)
                self.assertGreaterEqual(len(rec_with["comms"]["fastmail"]), 1)
                self.assertGreaterEqual(len(rec_with["comms"]["gmail"]), 1)

                rec_without = cortex_mcp.handle_tool(
                    "cortex_recall", {"query": "Ferry", "include_comms": False}, self.cortex_dir, conn
                )["structuredContent"]
                self.assertNotIn("comms", rec_without)
            finally:
                conn.close()
        finally:
            jmap.close()

    def test_graceful_degradation_when_offline_missing_or_slow(self) -> None:
        # Everything missing/offline: no messages.db, unreachable messagesd, no life_os.db, no Fastmail token, failing gmail CLI
        bad_gmail = self._write_fake_script("bad_gmail.py", "import sys\nsys.stderr.write('no credentials found')\nsys.exit(1)\n")
        os.environ["GMAIL_CLI_BIN"] = str(bad_gmail)

        t0 = time.perf_counter()
        res = cortex_comms.search_comms(self.cortex_dir, "nonexistent", limit=5)
        dt = time.perf_counter() - t0
        self.assertEqual(res["total_hits"], 0)
        self.assertLess(dt, 2.5)
        self.assertEqual(res["channel_status"]["fastmail"]["live_status"], "unconfigured")
        self.assertIn("unavailable", res["channel_status"]["gmail"]["live_status"])

        # Slow gmail CLI respects strict timeout bound without stalling
        slow_gmail = self._write_fake_script("slow_gmail.py", "import time\ntime.sleep(5)\n")
        os.environ["GMAIL_CLI_BIN"] = str(slow_gmail)
        t1 = time.perf_counter()
        res2 = cortex_comms.search_comms(self.cortex_dir, "Ferry", channels=["gmail"], limit=5, live_timeout=0.5)
        dt2 = time.perf_counter() - t1
        self.assertLess(dt2, 2.0)
        self.assertEqual(res2["channel_status"]["gmail"]["live_status"], "timeout")

    def test_stdio_jsonrpc_end_to_end_smoke(self) -> None:
        _seed_messages_db(self.msg_dir / "messages.db")
        _seed_life_os_db(self.cortex_dir / "life_os.db")
        jmap = _MockJmapServer(valid_token=FAKE_FM_TOKEN)
        try:
            self.fm_token_file.write_text(FAKE_FM_TOKEN + "\n", encoding="utf-8")
            env = dict(os.environ)
            env["FASTMAIL_SESSION_URL"] = jmap.session_url
            env["PYTHONUTF8"] = "1"

            proc = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(SCRIPTS_DIR / "cortex_mcp.py"), "--cortex-dir", str(self.cortex_dir)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            assert proc.stdin is not None and proc.stdout is not None

            def rpc(req: Dict[str, Any]) -> Dict[str, Any]:
                proc.stdin.write((json.dumps(req) + "\n").encode("utf-8"))
                proc.stdin.flush()
                line = proc.stdout.readline()
                assert line, f"EOF; stderr={proc.stderr.read().decode('utf-8', errors='replace') if proc.stderr else ''}"
                return json.loads(line.decode("utf-8"))

            try:
                init = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
                self.assertEqual(init["result"]["serverInfo"]["version"], "2.7.0")

                tlist = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
                tnames = {t["name"] for t in tlist}
                for req_t in ("cortex_recall", "cortex_comms_search", "open_messages_hub", "messages_search", "fastmail_status"):
                    self.assertIn(req_t, tnames)

                rlist = rpc({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})["result"]["resources"]
                uris = {r["uri"] for r in rlist}
                self.assertIn("ui://cortex/hub.html", uris)
                self.assertIn("ui://cortex/messages.html", uris)

                # Both canonical and legacy Messages Hub URIs serve HTML
                for uri in ("ui://cortex/messages.html", "ui://messages-mesh/app.html"):
                    rread = rpc({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": uri}})
                    self.assertIn("<title>Messages</title>", rread["result"]["contents"][0]["text"])
                    self.assertEqual(rread["result"]["contents"][0]["uri"], uri)

                # Live tool calls over stdio
                fm_st = rpc({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "fastmail_status", "arguments": {}}})
                self.assertFalse(fm_st["result"].get("isError", False))
                self.assertTrue(fm_st["result"]["structuredContent"]["connected"])

                cs = rpc({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "cortex_comms_search", "arguments": {"query": "Ferry"}}})
                self.assertFalse(cs["result"].get("isError", False))
                self.assertGreaterEqual(cs["result"]["structuredContent"]["total_hits"], 3)

                rc = rpc({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "cortex_recall", "arguments": {"query": "Ferry"}}})
                self.assertFalse(rc["result"].get("isError", False))
                self.assertIn("comms", rc["result"]["structuredContent"])
                self.assertEqual(len(rc["result"]["structuredContent"]["comms"]["messages"]), 1)
            finally:
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream:
                        try:
                            stream.close()
                        except Exception:
                            pass
                proc.wait(timeout=5)
        finally:
            jmap.close()


if __name__ == "__main__":
    unittest.main()
