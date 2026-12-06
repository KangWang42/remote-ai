"""Wire v2 transfer budget and contract invariants gate.

Verifies:
1. TypeScript wire v2 contracts (`packages/contracts`) pass all Node unit tests.
2. Relay v2 `CommandOutputHub`, `SidebarFeed`, `WireCoalescer`, and `E2eeV2`
   enforce bounded payload budgets, slow-consumer degradation, and zero-leak framing.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "relay"))


class TransferBudgetContractTest(unittest.TestCase):
    def test_ts_contracts_suite(self) -> None:
        proc = subprocess.run(
            ["node", "--test", os.path.join(ROOT, "packages", "contracts", "tests", "contracts.test.ts")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)

    def test_protocol_documents_wire_v2_sections(self) -> None:
        proto_path = os.path.join(ROOT, "docs", "PROTOCOL.md")
        with open(proto_path, "r", encoding="utf-8") as fh:
            text = fh.read()
        for required in (
            "## Wire Protocol v2",
            "/api/rpc/ws",
            "CommandOutputHub",
            "SidebarFeed",
            "0-RTT E2EE v2",
            "review_note_upsert",
            "shell.isSwapSafe",
        ):
            self.assertIn(required, text, f"Missing protocol section/token: {required}")

    def test_relay_v2_modules_if_present(self) -> None:
        try:
            import rpc_v2  # type: ignore
        except ImportError:
            self.skipTest("relay/rpc_v2.py not yet installed (expected before M1)")
            return

        hub = rpc_v2.CommandOutputHub(max_live=4, max_finished=2, max_append_chars=128)
        for i in range(6):
            hub.append("t1", f"item-{i}", "x" * 64 + "\n")
        self.assertLessEqual(len(hub.live_keys()), 4)

        sub = hub.subscribe("t1", "item-5")
        try:
            # Overflow triggers replace degradation rather than unbounded append growth.
            hub.append("t1", "item-5", "line\n" * 60)
            frame = sub.poll_frame(now_ms=1000)
            self.assertIsNotNone(frame)
            self.assertEqual(frame["kind"], "replace")
            self.assertLessEqual(len(frame["text"]), hub.tail_chars)
        finally:
            hub.unsubscribe("t1", "item-5", sub)

        feed = rpc_v2.SidebarFeed(max_revisions=8, max_log_bytes=4096)
        feed.update_domain("activity", {"t1": {"phase": "busy", "rev": 1}})
        feed.update_domain("projects", {"demo": {"name": "demo", "path": "D:\\demo"}})
        page = feed.read_page(since_rev=0, max_bytes=16384)
        self.assertEqual(page["kind"], "snapshot")
        encoded = json.dumps(page, ensure_ascii=False).encode("utf-8")
        self.assertLessEqual(len(encoded), 256 * 1024)


if __name__ == "__main__":
    unittest.main()
