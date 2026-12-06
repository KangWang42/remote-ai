"""End-to-end checks for v2 core components:
1. `agent-linux/pty_host.py`: `pty-bridge-v1` framed protocol, 4 MiB UTF-8-safe replay buffer,
   `CMD_FENCED_WRITE` monotonic barrier, and zero-downtime `CMD_HANDOVER` across daemon reconnects.
2. `tools/rcli.py`: scriptable CLI calling live WS RPC v2 (`overview.get`, `sidebar.read`, `review.*`).
3. Public relay spaces (`/c/<20-hex>/`): advertises `e2ee_default: true` and blocks plaintext
   WS RPC v2 downgrade with HTTP 426 once the host latches `host_pub_b64`.
"""
import base64
import http.client
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent-linux"))
sys.path.insert(0, str(ROOT / "tools"))

import pty_host  # noqa: E402
import rcli  # noqa: E402


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PtyHostBridgeTests(unittest.TestCase):
    def test_replay_ring_buffer_preserves_utf8_boundaries(self):
        ring = pty_host.ReplayRingBuffer(max_bytes=4096)
        payload = ("你好世界RemoteAI" * 600).encode("utf-8")
        ring.append(payload)
        snap, truncated = ring.snapshot()
        self.assertTrue(truncated)
        self.assertLessEqual(len(snap), 4096)
        decoded = snap.decode("utf-8")  # must not raise UnicodeDecodeError
        self.assertIn("RemoteAI", decoded)

    def test_fenced_write_and_zero_downtime_handover(self):
        server = pty_host.PtyHostServer(host="127.0.0.1", port=0)
        server.start()
        try:
            c1 = pty_host.PtyBridgeClient("127.0.0.1", server.port, server.token)
            script = "import sys\nfor line in sys.stdin:\n  print('ECHO:' + line.strip(), flush=True)\n  if 'QUIT' in line: break\n"
            created = c1.create("sess-1", [sys.executable, "-u", "-c", script], replay_bytes=65536)
            self.assertTrue(created["ok"])

            # Monotonic write fence accepts seq=1 and rejects stale seq=1
            ack1 = c1.fenced_write("sess-1", 1, b"FIRST_LINE\n")
            self.assertEqual(ack1["fence_seq"], 1)
            with self.assertRaises(RuntimeError):
                c1.fenced_write("sess-1", 1, b"STALE\n")

            # Wait briefly for child output to enter replay ring
            deadline = time.time() + 5.0
            snap = b""
            while time.time() < deadline and b"ECHO:FIRST_LINE" not in snap:
                snap, _ = c1.replay("sess-1")
                time.sleep(0.05)
            self.assertIn(b"ECHO:FIRST_LINE", snap)

            # Simulate daemon restart: second controller connects and issues CMD_HANDOVER
            c2 = pty_host.PtyBridgeClient("127.0.0.1", server.port, server.token)
            sessions = c2.handover()
            self.assertIn("sess-1", sessions)
            c1.close()

            # Child process MUST still be alive and respond to seq=2 on the new controller!
            c2.fenced_write("sess-1", 2, b"AFTER_HANDOVER\n")
            c2.fenced_write("sess-1", 3, b"QUIT\n")
            deadline = time.time() + 5.0
            snap2 = b""
            while time.time() < deadline and b"ECHO:AFTER_HANDOVER" not in snap2:
                snap2, _ = c2.replay("sess-1")
                time.sleep(0.05)
            self.assertIn(b"ECHO:FIRST_LINE", snap2)
            self.assertIn(b"ECHO:AFTER_HANDOVER", snap2)
            c2.kill("sess-1")
            c2.close()
        finally:
            server.close()


class RcliAndPublicE2eePolicyTests(unittest.TestCase):
    def test_rcli_ws_rpc_v2_and_public_space_e2ee_latch(self):
        port = free_port()
        with tempfile.TemporaryDirectory(prefix="rcli-v2-core-") as td:
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            proc = subprocess.Popen(
                [
                    sys.executable,
                    str(ROOT / "relay" / "server.py"),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--data",
                    td,
                    "--web",
                    str(ROOT / "web"),
                    "--public",
                ],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                # Wait for public relay readiness and allocate a computer space via POST /api/space
                deadline = time.time() + 10.0
                space_prefix = ""
                password = ""
                while time.time() < deadline:
                    try:
                        c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                        c.request(
                            "POST",
                            "/api/space",
                            json.dumps({}),
                            {"Content-Type": "application/json"},
                        )
                        r = c.getresponse()
                        body = json.loads(r.read().decode("utf-8") or "{}")
                        c.close()
                        if r.status == 200 and body.get("space") and body.get("password"):
                            space_prefix = body["space"].rstrip("/")
                            password = body["password"]
                            break
                    except OSError:
                        time.sleep(0.15)
                self.assertTrue(space_prefix.startswith("/c/"), f"Failed to create public space: {space_prefix}")

                base_url = f"http://127.0.0.1:{port}{space_prefix}"
                client = rcli.RcliClient(base_url, password=password)

                # 1. Public space discovery advertises e2ee_default=True
                disc = client.discovery()
                self.assertTrue(disc.get("e2ee_default"), disc)
                self.assertIn("rpc-v2", disc.get("capabilities", []))

                # 2. Before host latches a key, WS RPC v2 works seamlessly via rcli
                ov = client.rpc_call("overview.get", {})
                self.assertIn("device", ov)
                added = client.rpc_call(
                    "review.upsert",
                    {"note": {"project": "demo", "worktree": "", "filePath": "a.py", "lineNumber": 12, "body": "fix null check"}},
                )
                self.assertEqual(added["note"]["filePath"], "a.py")
                listed = client.rpc_call("review.list", {"project": "demo", "worktree": ""})
                self.assertEqual(len(listed["notes"]), 1)

                # 3. Host agent latches its X25519 static key via /api/terminal/agent
                host_pub = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request(
                    "POST",
                    f"{space_prefix}/api/terminal/agent",
                    json.dumps({
                        "info": {
                            "instance": secrets.token_hex(16),
                            "version": "1.41.1",
                            "enabled": True,
                            "workspaces": ["demo"],
                            "tools": ["shell"],
                            "host_pub_b64": host_pub,
                        },
                        "terminals": [],
                        "acks": [],
                    }),
                    {"Content-Type": "application/json", "Authorization": f"Bearer {client.token}"},
                )
                r = c.getresponse()
                r.read()
                c.close()
                self.assertEqual(r.status, 200)

                disc2 = client.discovery()
                self.assertTrue(disc2.get("e2ee_latched"), disc2)
                self.assertEqual(disc2.get("host_pub_b64"), host_pub)

                # 4. Once latched on a public space, plaintext /api/rpc/ws MUST be blocked with 426!
                with self.assertRaises(RuntimeError) as ctx:
                    client.rpc_call("overview.get", {})
                self.assertIn("426", str(ctx.exception))
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                for s in (proc.stdout, proc.stderr):
                    if s is not None:
                        s.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
