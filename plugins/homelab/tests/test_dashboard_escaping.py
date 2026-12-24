#!/usr/bin/env python3
"""Text from a peer or a device goes into the dashboard's HTML, so it must pass through esc() first."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parent.parent / "scripts" / "dashboard_ui.html"

# Passed on by the hub exactly as the other side sent it (peer daemons, sensor API, error replies).
REMOTE = re.compile(
    r"\b(?:(?:sh|ns|uf)State\.error|st\.(?:last_hour|errors_24h|inbound_24h|outbound_24h)|(?:j|det|ch)\.pid|s\.session_pid"
    r"|b\.(?:count|avg_interval_s)|e\.(?:upload_pct|tx_mb|rx_mb)|base\.ioc_cidrs|res\.loadavg|f\.size_kb|mp\.telemetry\.battery_level)\b"
)
# Places where a value is only tested, not printed.
TESTED = re.compile(r"^\s*(?:\?|!=|&&|\) \?)")


class TestDashboardEscaping(unittest.TestCase):
    def test_remote_values_in_markup_are_escaped(self) -> None:
        bare = []
        for number, line in enumerate(HTML.read_text(encoding="utf-8").splitlines(), 1):
            if "${" not in line or not re.search(r"<[a-z]", line):
                continue
            for m in REMOTE.finditer(line):
                before = line[: m.start()]
                if not TESTED.match(line[m.end():]) and not re.search(r"\besc\(\(?$", before):
                    bare.append(f"{number}: {m.group(0)}")
        self.assertEqual(bare, [])


if __name__ == "__main__":
    unittest.main()
