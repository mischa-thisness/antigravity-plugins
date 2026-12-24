#!/usr/bin/env python3
"""The hub's stdio loop: one slow tool or one broken collector must not take the dashboard down."""
from __future__ import annotations

import io
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import homelab_hub_mcp as hub  # noqa: E402


def call(req_id: int, name: str, **args) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "method": "tools/call", "params": {"name": name, "arguments": args}}


class TestStdioLoop(unittest.TestCase):
    def serve(self, messages: list, handle) -> list:
        """Run main() over the messages; returns the responses in the order they were written."""
        stdin = mock.Mock(buffer=io.BytesIO("".join(json.dumps(m) + "\n" for m in messages).encode()))
        stdout = mock.Mock(buffer=io.BytesIO())
        with mock.patch.object(hub.sys, "stdin", stdin), mock.patch.object(hub.sys, "stdout", stdout), mock.patch.object(
            hub, "handle_tool", handle
        ):
            self.assertEqual(hub.main(), 0)
        return [json.loads(line) for line in stdout.buffer.getvalue().splitlines()]

    def test_dashboard_is_answered_while_a_long_tool_runs(self) -> None:
        polled = threading.Event()

        def handle(name, args):
            if name == "peer_exec":
                self.assertTrue(polled.wait(5), "the poll had to wait for peer_exec")
            elif name == "netops_snapshot":
                polled.set()
            return {"tool": name}

        out = self.serve(
            [call(1, "peer_exec"), call(2, "netops_snapshot"), {"jsonrpc": "2.0", "id": 3, "method": "ping"}], handle
        )
        self.assertEqual(sorted(m["id"] for m in out), [1, 2, 3])
        self.assertEqual({m["id"]: m["result"] for m in out}[1], {"tool": "peer_exec"})

    def test_actions_still_run_one_at_a_time_in_order(self) -> None:
        log: list = []

        def handle(name, args):
            log.append(("start", args["n"]))
            time.sleep(0.02 if args["n"] == 1 else 0)
            log.append(("end", args["n"]))
            return {}

        out = self.serve([call(n, "peer_exec" if n % 2 else "peer_write_file", n=n) for n in (1, 2, 3)], handle)
        self.assertEqual(log, [(w, n) for n in (1, 2, 3) for w in ("start", "end")])
        self.assertEqual([m["id"] for m in out], [1, 2, 3])

    def test_failing_tool_and_odd_messages(self) -> None:
        def handle(name, args):
            raise RuntimeError("boom")

        out = self.serve([["not", "an", "object"], 5, call(1, "peer_exec"), {"id": 2, "method": "nope"}], handle)
        by_id = {m["id"]: m for m in out}
        self.assertTrue(by_id[1]["result"]["isError"])
        self.assertEqual(by_id[2]["error"]["code"], -32601)


class TestUnifiedSnapshot(unittest.TestCase):
    def test_one_broken_collector_leaves_the_rest(self) -> None:
        good = {"summary": {}, "posture": {}, "zima": {}}
        with mock.patch.object(hub.core, "build_full_snapshot", return_value=good), mock.patch.object(
            hub.mesh_mod, "get_safe_mesh_snapshot", return_value={"peers": {"a": {}}}
        ), mock.patch.object(hub.sh_mod, "collect_smart_home", side_effect=KeyError("states")), mock.patch.object(
            hub.ns_mod, "collect_net_sensor", side_effect=ValueError("bad json")
        ), mock.patch.object(hub.unifi_mod, "collect_unifi_switch", side_effect=TypeError("x")):
            snap = hub._collect_unified_snapshot()
        self.assertEqual(snap["mesh"], {"peers": {"a": {}}})
        for key in ("smart_home", "net_sensor", "unifi_switch"):
            with self.subTest(key=key):
                self.assertEqual((snap[key]["enabled"], snap[key]["online"]), (True, False))
                self.assertTrue(snap[key]["error"])


if __name__ == "__main__":
    unittest.main()
