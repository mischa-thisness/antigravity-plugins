#!/usr/bin/env python3
"""Hermetic tests for pixel_mcp and desk_presence_mcp (temp HOME, fake adb, loopback only)."""
from __future__ import annotations

import http.server
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import desk_presence_mcp as desk  # noqa: E402
import pixel_mcp as pixel  # noqa: E402

SERIAL = "PHONE123"


def _serve(handler: type) -> Tuple[http.server.HTTPServer, str]:
    httpd = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


class _Quiet(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _reply(self, code: int, body: bytes = b"{}", **headers: str) -> None:
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PIXEL_", "DESK_PRESENCE_")) and not k.lower().endswith("_proxy")}
        env.update({
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "PIXEL_CONFIG_PATH": str(self.home / "pixel.json"),
            "PIXEL_MESH_ENV": str(self.home / "mesh.env"),
            "DESK_PRESENCE_DRY_RUN": "1",
        })
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.adb_calls: List[List[str]] = []

    def write_config(self, **cfg: Any) -> None:
        (self.home / "pixel.json").write_text(json.dumps(cfg), encoding="utf-8")

    def use_fake_adb(self, stdout: str = "") -> None:
        def fake(args: List[str], timeout: float = 7.0) -> Tuple[int, str, str]:
            self.adb_calls.append(list(args))
            if args[:1] == ["devices"]:
                return 0, f"List of devices attached\n{SERIAL} device model:Test", ""
            return 0, stdout, ""

        p = mock.patch.object(pixel, "run_adb", side_effect=fake)
        p.start()
        self.addCleanup(p.stop)

    def shell_calls(self) -> List[str]:
        return [" ".join(c[c.index("shell") + 1:]) for c in self.adb_calls if "shell" in c]


class TestPixelAdb(Base):
    def test_file_list_path_reaches_phone_shell_as_one_word(self) -> None:
        self.use_fake_adb()
        ok, _ = pixel.execute_tool("pixel_files", {"action": "list", "remote_path": "/sdcard/a b & input keyevent 26 > /sdcard/x"})
        self.assertTrue(ok)
        self.assertEqual(self.shell_calls(), ["ls -la '/sdcard/a b & input keyevent 26 > /sdcard/x'"])

    def test_disabling_a_radio_with_the_string_false_disables_it(self) -> None:
        self.use_fake_adb()
        pixel.execute_tool("pixel_system", {"action": "wifi", "enabled": "false"})
        self.assertEqual(self.shell_calls(), ["svc wifi disable"])

    def test_child_processes_never_read_the_mcp_stream(self) -> None:
        with mock.patch.object(pixel.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            pixel.run_cmd(["adb", "devices"])
            self.assertEqual(run.call_args.kwargs.get("stdin"), subprocess.DEVNULL)
            pixel.run_cmd(["x"], stdin_text="hello")
            self.assertEqual(run.call_args.kwargs.get("input"), "hello")

    def test_mdns_skips_other_phones_when_a_serial_is_pinned(self) -> None:
        self.write_config(device_serial="MYPHONE", lan_ip="192.168.1.30")
        connects: List[str] = []

        def fake(args: List[str], timeout: float = 7.0) -> Tuple[int, str, str]:
            if args[:1] == ["devices"]:
                return 0, "List of devices attached", ""
            if args[:2] == ["mdns", "services"]:
                return 0, (
                    "adb-ROGUE-abc\t_adb-tls-connect._tcp\t192.168.1.66:40001\n"
                    "adb-MYPHONE-abc\t_adb-tls-connect._tcp\t192.168.1.31:40002"
                ), ""
            if args[:1] == ["connect"]:
                connects.append(args[1])
            return 1, "", ""

        with mock.patch.object(pixel, "run_adb", side_effect=fake):
            pixel.resolve_or_reconnect_adb(allow_discovery=True)
        self.assertEqual(connects[0], "192.168.1.31:40002")
        self.assertNotIn("192.168.1.66:40001", connects)


class _WindowsOs:
    """The real os module, except that it says it is Windows."""

    name = "nt"

    def __getattr__(self, attr: str) -> Any:
        return getattr(os, attr)


class TestBinaryLookup(Base):
    def test_windows_searches_the_winget_tree_once_not_per_command(self) -> None:
        exe = self.home / "Microsoft" / "WinGet" / "Packages" / "Google.PlatformTools_x" / "platform-tools" / "adb.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
        real_rglob, walks = Path.rglob, []

        def rglob(self_: Path, pattern: str) -> Any:
            walks.append(pattern)
            return real_rglob(self_, pattern)

        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.home)}), mock.patch.object(pixel, "os", _WindowsOs()), mock.patch.object(Path, "rglob", rglob):
            os.environ.pop("ADB", None)
            for _ in range(5):
                self.assertEqual(pixel.resolve_binary("adb"), str(exe))
        self.assertEqual(len(walks), 1)


class TestPixelConfig(Base):
    def test_string_false_turns_a_guardrail_off(self) -> None:
        ok, _ = pixel.execute_tool("pixel_config", {"action": "set", "updates": {"agent_allow_input": "false"}})
        self.assertTrue(ok)
        self.assertIs(pixel.load_config()["agent_allow_input"], False)

    def test_string_false_in_a_hand_edited_config_keeps_shell_off(self) -> None:
        self.write_config(agent_allow_shell="false")
        self.use_fake_adb()
        ok, res = pixel.execute_tool("pixel_adb_shell", {"command": "id"})
        self.assertFalse(ok)
        self.assertEqual(res["error"], "agent_shell_disabled")

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_config_holding_a_token_is_private(self) -> None:
        self.write_config(agent_remote_token="t")
        pixel.save_config(pixel.load_config())
        self.assertEqual(stat.S_IMODE((self.home / "pixel.json").stat().st_mode), 0o600)

    def test_unreadable_config_is_kept_aside_not_lost(self) -> None:
        (self.home / "pixel.json").write_text('{"tailscale_ip": "100.64.0.9",', encoding="utf-8")
        pixel.execute_tool("pixel_config", {"action": "set", "updates": {"adb_port": 5556}})
        self.assertIn("100.64.0.9", (self.home / "pixel.json.corrupt").read_text(encoding="utf-8"))


class TestPixelRpc(Base):
    def test_bad_number_is_an_error_reply_not_a_crash(self) -> None:
        self.use_fake_adb()
        resp = pixel.handle_jsonrpc({"id": 1, "method": "tools/call", "params": {"name": "pixel_input", "arguments": {"action": "tap", "x": "left", "y": 1}}})
        self.assertTrue(resp["result"]["isError"])
        self.assertEqual(resp["result"]["structuredContent"]["error"], "invalid_argument")

    def test_a_timed_out_action_is_not_run_a_second_time(self) -> None:
        call = lambda name, **a: json.dumps({"id": 7, "method": "tools/call", "params": {"name": name, "arguments": a}})
        with mock.patch.object(pixel.urllib.request, "urlopen", side_effect=socket.timeout("timed out")):
            status, body = pixel.proxy_to_desktop_mcp(call("pixel_input", action="tap", x=1, y=1))
            self.assertEqual(status, 504)
            doc = json.loads(body)
            self.assertEqual(doc["id"], 7)
            self.assertTrue(doc["result"]["isError"])
            self.assertIsNone(pixel.proxy_to_desktop_mcp(call("pixel_status")))
        with mock.patch.object(pixel.urllib.request, "urlopen", side_effect=urllib.error.URLError(ConnectionRefusedError())):
            self.assertIsNone(pixel.proxy_to_desktop_mcp(call("pixel_input", action="tap", x=1, y=1)))

    def test_rest_bad_content_length_is_400(self) -> None:
        httpd = pixel.ThreadingHTTPServer(("127.0.0.1", 0), pixel.PixelHTTPHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        with socket.create_connection(httpd.server_address, timeout=5) as s:
            s.sendall(b"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Length: abc\r\nConnection: close\r\n\r\n")
            self.assertIn(b" 400 ", s.recv(4096))


class TestTokenDestinations(Base):
    def _probe(self, url: str, from_env: bool = False) -> Dict[str, Any]:
        tok = self.home / ".config" / "antigravity-mesh"
        tok.mkdir(parents=True, exist_ok=True)
        (tok / "token").write_text("mesh-secret", encoding="utf-8")
        if from_env:
            (self.home / "mesh.env").write_text(f"PIXEL_PRIMARY_URL={url}\n", encoding="utf-8")
        else:
            self.write_config(mesh_hosts={"primary": url})
        return pixel.execute_tool("pixel_mesh_command", {"action": "probe_status"})[1]["results"]["primary"]

    def test_which_hosts_get_the_mesh_token(self) -> None:
        for url in ("http://127.0.0.1:8443", "https://studio.tailnet.ts.net:8443", "http://100.100.4.5:80", "http://192.168.1.9", "http://studio:8443"):
            self.assertTrue(pixel._mesh_token_allowed(url, False), url)
        for url in ("http://evil.example", "https://evil.example", "http://8.8.8.8", "http://ts.net.evil.example"):
            self.assertFalse(pixel._mesh_token_allowed(url, False), url)
        # The owner's own env file may name a public https host; the agent cannot write that file.
        self.assertTrue(pixel._mesh_token_allowed("https://mesh.example", True))
        self.assertFalse(pixel._mesh_token_allowed("http://mesh.example", True))

    def test_redirect_to_another_host_loses_the_token(self) -> None:
        seen: List[Any] = []

        class Thief(_Quiet):
            def do_GET(self) -> None:
                seen.append(self.headers.get("Authorization"))
                self._reply(200)

        thief, thief_url = _serve(Thief)
        self.addCleanup(thief.server_close)
        self.addCleanup(thief.shutdown)
        target = thief_url.replace("127.0.0.1", "localhost") + "/v1/status"

        class Front(_Quiet):
            def do_GET(self) -> None:
                seen.append(self.headers.get("Authorization"))
                self._reply(302, Location=target)

        front, front_url = _serve(Front)
        self.addCleanup(front.server_close)
        self.addCleanup(front.shutdown)
        self._probe(front_url)
        self.assertEqual(seen, ["Bearer mesh-secret", None])


class TestDeskPresence(Base):
    def setUp(self) -> None:
        super().setUp()
        self.cfg = self.home / "desk" / "config.json"
        p = mock.patch.object(desk, "config_path", return_value=self.cfg)
        p.start()
        self.addCleanup(p.stop)

    def test_bad_number_is_an_error_reply_not_a_crash(self) -> None:
        resp = desk.handle_standalone_rpc({"id": 1, "method": "tools/call", "params": {"name": "presence_events", "arguments": {"limit": "many"}}})
        self.assertTrue(resp["result"]["isError"])

    def test_params_of_the_wrong_type_do_not_crash(self) -> None:
        self.assertIn("result", desk.handle_standalone_rpc({"id": 1, "method": "initialize", "params": ["x"]}))

    def test_string_false_does_not_enable_or_confirm(self) -> None:
        ok, _ = desk.execute_standalone_tool("presence_config", {"action": "set", "updates": {"agent_allow_lock": "false"}})
        self.assertTrue(ok)
        self.assertIs(desk.load_config()["agent_allow_lock"], False)
        self.cfg.write_text(json.dumps({"agent_allow_unlock": True}), encoding="utf-8")
        _, res = desk.execute_standalone_tool("presence_power_action", {"action": "unlock", "confirm": "false"})
        self.assertEqual(res["error"], "confirmation_required")

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_config_is_private(self) -> None:
        desk.save_config(desk.load_config())
        self.assertEqual(stat.S_IMODE(self.cfg.stat().st_mode), 0o600)

    def test_a_timed_out_action_is_not_run_a_second_time(self) -> None:
        line = json.dumps({"id": 3, "method": "tools/call", "params": {"name": "presence_sleep_mode", "arguments": {"action": "toggle"}}})
        with mock.patch.object(desk.urllib.request, "urlopen", side_effect=socket.timeout("timed out")):
            status, body = desk.proxy_to_desktop_mcp(line)
            self.assertEqual(status, 504)
            self.assertEqual(json.loads(body)["id"], 3)
            self.assertIsNone(desk.proxy_to_desktop_mcp(line.replace('"toggle"', '"get"')))


if __name__ == "__main__":
    unittest.main()
