"""End-to-end and unit tests for Wire Protocol v2 (`relay/rpc_v2.py` + `/api/rpc/ws`)."""

from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import struct
import tempfile
import threading
import time
import unittest
import urllib.request

import rpc_v2
import server
import websocket


def _ws_connect(port: int, path: str, token: str, extra_headers: dict[str, str] | None = None):
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
    lines = [
        f"GET {path} HTTP/1.1",
        f"Host: 127.0.0.1:{port}",
        f"Origin: http://127.0.0.1:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        "Sec-WebSocket-Version: 13",
        f"Sec-WebSocket-Key: {key}",
        f"Authorization: Bearer {token}",
    ]
    for k, v in (extra_headers or {}).items():
        lines.append(f"{k}: {v}")
    lines.append("")
    lines.append("")
    sock.sendall("\r\n".join(lines).encode("ascii"))
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("EOF during handshake")
        buf += chunk
    head, rest = buf.split(b"\r\n\r\n", 1)
    head_text = head.decode("ascii", errors="replace")
    status = int(head_text.splitlines()[0].split()[1])
    headers = {}
    for line in head_text.splitlines()[1:]:
        if ":" in line:
            hk, hv = line.split(":", 1)
            headers[hk.strip().lower()] = hv.strip()
    return sock, status, headers, bytearray(rest)


def _ws_send(sock: socket.socket, text: str) -> None:
    payload = text.encode("utf-8")
    mask = secrets.token_bytes(4)
    length = len(payload)
    if length < 126:
        header = bytes([0x81, 0x80 | length])
    elif length <= 65535:
        header = bytes([0x81, 0x80 | 126]) + struct.pack("!H", length)
    else:
        header = bytes([0x81, 0x80 | 127]) + struct.pack("!Q", length)
    masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    sock.sendall(header + mask + masked)


def _ws_recv(sock: socket.socket, leftover: bytearray) -> str:
    def read_exact(n: int) -> bytes:
        while len(leftover) < n:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("EOF")
            leftover.extend(chunk)
        out = bytes(leftover[:n])
        del leftover[:n]
        return out

    while True:
        b1, b2 = read_exact(2)
        opcode = b1 & 0x0F
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", read_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", read_exact(8))[0]
        data = read_exact(length)
        if opcode == 9:  # ping -> pong
            mask = secrets.token_bytes(4)
            masked = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            sock.sendall(bytes([0x8A, 0x80 | len(data)]) + mask + masked)
            continue
        if opcode == 10:
            continue
        if opcode == 8:
            raise ConnectionError("WS closed")
        return data.decode("utf-8")


class RpcV2UnitTest(unittest.TestCase):
    def test_split_and_reassemble_utf8_boundaries(self) -> None:
        payload = "前" + ("🎉中" * 80) + "后"
        parts = rpc_v2.split_wire_frame(payload, max_bytes=32)
        self.assertGreater(len(parts), 5)
        asm = rpc_v2.WireFrameAssembler()
        pongs = 0
        got = None
        for p in parts:
            self.assertLessEqual(len(p.encode("utf-8")), 32)
            complete, need_pong = asm.feed(p)
            if need_pong:
                pongs += 1
            if complete is not None:
                got = complete
        self.assertEqual(pongs, len(parts) - 1)
        self.assertEqual(got, payload)

    def test_coalescer_merges_streaming_and_enforces_backpressure(self) -> None:
        c = rpc_v2.ThreadLiveCoalescer(max_items=10, max_bytes=512)
        c.push({"t": "more", "id": "m1", "text": "hello "})
        c.push({"t": "more", "id": "m1", "text": "world"})
        c.push({"t": "turn", "end": "done"})
        c.push({"t": "more", "id": "m1", "text": "next"})
        drained = c.drain()
        self.assertEqual(len(drained), 3)
        self.assertEqual(drained[0]["text"], "hello world")
        self.assertEqual(drained[1]["t"], "turn")
        self.assertEqual(drained[2]["text"], "next")

        with self.assertRaises(BufferError):
            c.push({"t": "more", "id": "big", "text": "x" * 600})

    def test_e2ee_broker_header_and_backpressure_states(self) -> None:
        broker = rpc_v2.E2eeRelayBroker()
        broker.register_host_key("A" * 44)
        self.assertTrue(broker.is_latched())
        hello_obj = {"v": 2, "t": "e2ee_hello", "clientEphemeralPubB64": "B" * 44, "clientNonceB64": "C" * 44, "suites": ["aes-256-gcm"], "transport": "relay"}
        hdr = base64.urlsafe_b64encode(json.dumps(hello_obj).encode("utf-8")).decode("ascii").rstrip("=")
        parsed = broker.admit_client_hello("c1", hdr)
        self.assertEqual(parsed["t"], "e2ee_hello")
        self.assertEqual(broker.account_queued("c1", 300 * 1024, now=10.0), "pause")
        self.assertEqual(broker.account_queued("c1", 1024, now=21.0), "drop")
        broker.close_conn("c1")

    def test_sidebar_feed_selective_domains_and_noop_fast_path(self) -> None:
        feed = rpc_v2.SidebarFeed()
        ov = {
            "device": {"online": True, "enabled": True, "version": "2.4.4", "tools": ["claude"], "features": ["chat"]},
            "terminals": [{"id": "a" * 32, "state": "running", "status": "busy", "said": "step 1"}],
            "sessions": [{"id": "11111111-2222-4333-8444-555555555555", "tool": "claude", "title": "t1"}],
        }
        bell1 = feed.update_from_overview(ov)
        self.assertIsNotNone(bell1)
        rev1 = feed.revision
        # Identical overview triggers zero revision bumps.
        self.assertIsNone(feed.update_from_overview(ov))
        self.assertEqual(feed.revision, rev1)
        # Selective domain update leaves untouched domains (like sessions) intact.
        ov2 = {
            "device": {},
            "terminals": [{"id": "a" * 32, "state": "running", "status": "idle", "said": "step 2"}],
            "sessions": [],
        }
        bell2 = feed.update_from_overview(ov2, domains=("terminals", "activity"))
        self.assertIsNotNone(bell2)
        self.assertEqual(set(bell2["domains"]), {"terminals", "activity"})
        snap = feed.read_page(since_rev=0)
        sessions_item = next(p for p in snap["patches"] if p["domain"] == "sessions")
        self.assertIn("claude:11111111-2222-4333-8444-555555555555", sessions_item["replace"])

    def test_relay_overview_encoded_cache_and_invalidation(self) -> None:
        import gzip
        import relay as relay_mod
        with tempfile.TemporaryDirectory() as tmp:
            r = relay_mod.Relay(os.path.join(tmp, "terminals.json"))
            inst = secrets.token_hex(16)
            sessions = [
                {"id": f"{i:08x}-1111-4222-8333-{i:012x}", "tool": "claude", "dir": "demo", "title": f"会话 {i}", "updated": 1000 + i}
                for i in range(40)
            ]
            r.agent({
                "info": {"instance": inst, "enabled": True, "tools": ["claude"], "features": ["chat", "chat-agy", "claude-desktop-open", "codex-team"], "workspaces": ["demo"]},
                "sessions": sessions,
            }, now=1000.0)
            b1, gz1 = r.overview_encoded(want_gzip=True, now=1001.0)
            b2, gz2 = r.overview_encoded(want_gzip=True, now=1002.0)
            self.assertTrue(gz1 and gz2)
            self.assertIs(b1, b2)
            decoded = json.loads(gzip.decompress(b1).decode("utf-8"))
            self.assertEqual(decoded["device"]["online"], True)
            self.assertIn("chat-agy", decoded["device"]["features"])
            self.assertIn("codex-team", decoded["device"]["features"])
            # Online expiry (>25s) invalidates cache automatically.
            b3, gz3 = r.overview_encoded(want_gzip=True, now=1030.0)
            self.assertIsNot(b1, b3)
            decoded3 = json.loads((gzip.decompress(b3) if gz3 else b3).decode("utf-8"))
            self.assertEqual(decoded3["device"]["online"], False)
            # Matching rev returns tiny unchanged sentinel without gzip.
            unchanged, is_gz = r.overview_encoded(rev=decoded["rev"], want_gzip=True, now=1002.0)
            self.assertFalse(is_gz)
            self.assertEqual(json.loads(unchanged.decode("utf-8"))["unchanged"], True)


class RpcV2EndToEndTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.web = os.path.join(self.tmp.name, "web")
        os.makedirs(self.web, exist_ok=True)
        self.srv = server.make_server("127.0.0.1", 0, self.tmp.name, self.web, password="test-password-123456")
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.token = self._login()
        self.instance = secrets.token_hex(16)
        self._post("/api/terminal/agent", {
            "info": {
                "instance": self.instance,
                "enabled": True,
                "version": "2.0.0",
                "workspaces": ["demo"],
                "tools": ["claude", "codex", "shell"],
                "features": ["chat", "git", "worktree", "file-find", "routes"],
                "projects": [{"name": "demo", "path": "D:\\demo", "fixed": True}],
                "host_pub_b64": "H" * 44,
            },
            "terminals": [],
            "sessions": [],
        })

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def _login(self) -> str:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/login",
            data=json.dumps({"password": "test-password-123456"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))["token"]

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _rpc_call(self, sock, buf, method: str, params: dict | None = None) -> tuple[dict, list[dict]]:
        req_id = secrets.token_hex(8)
        _ws_send(sock, json.dumps({"t": "req", "id": req_id, "method": method, "params": params or {}}))
        pushes = []
        asm = rpc_v2.WireFrameAssembler()
        while True:
            raw = _ws_recv(sock, buf)
            complete, need_pong = asm.feed(raw)
            if need_pong:
                _ws_send(sock, json.dumps({"t": "pong", "ts": int(time.time() * 1000), "virtual": True}))
                continue
            assert complete is not None
            msg = json.loads(complete)
            if msg.get("t") == "res" and msg.get("id") == req_id:
                return msg, pushes
            pushes.append(msg)

    def test_multiplexed_ws_rpc_e2ee_header_zero_poll_and_command_hub(self) -> None:
        hello_obj = {
            "v": 2,
            "t": "e2ee_hello",
            "clientEphemeralPubB64": "E" * 44,
            "clientNonceB64": "N" * 44,
            "suites": ["aes-256-gcm"],
            "transport": "direct",
        }
        hello_hdr = base64.urlsafe_b64encode(json.dumps(hello_obj).encode("utf-8")).decode("ascii").rstrip("=")
        sock, status, headers, buf = _ws_connect(
            self.port,
            "/api/rpc/ws",
            self.token,
            extra_headers={"X-Rcli-E2ee-Hello": hello_hdr},
        )
        try:
            self.assertEqual(status, 101)
            self.assertEqual(headers.get("x-rcli-e2ee-attached"), "1")

            # 1. Subscribe sidebar feed and verify initial snapshot.
            sb_res, _ = self._rpc_call(sock, buf, "sidebar.subscribe", {"sub": "sb1", "sinceRev": 0})
            self.assertTrue(sb_res["ok"])
            self.assertEqual(sb_res["result"]["initial"]["kind"], "snapshot")

            # 2. Zero-poll terminal.op: start chat and have agent ack asynchronously.
            op_id = secrets.token_hex(16)
            tid_holder: list[str] = []

            def agent_ack() -> None:
                time.sleep(0.15)
                pulled = self._post("/api/terminal/agent/pull", {"instance": self.instance, "wait": 2})
                ops = pulled.get("operations") or []
                self.assertTrue(any(o.get("id") == op_id for o in ops))
                tid = ops[0]["terminal"]
                tid_holder.append(tid)
                self._post("/api/terminal/agent", {
                    "info": {"instance": self.instance, "enabled": True, "workspaces": ["demo"], "tools": ["claude"], "features": ["chat", "git"]},
                    "terminals": [{"id": tid, "tool": "claude", "dir": "demo", "form": "chat", "state": "running", "status": "busy", "created": int(time.time() * 1000)}],
                    "acks": [{"id": op_id, "error": ""}],
                    "output": [
                        {"terminal": tid, "seq": 1, "data": json.dumps({"t": "item", "id": "step1", "kind": "step", "name": "Bash", "detail": "pytest"}) + "\n"},
                        {"terminal": tid, "seq": 2, "data": json.dumps({"t": "out", "id": "step1", "text": "line-" * 200 + "\n"}) + "\n"},
                        {"terminal": tid, "seq": 3, "data": json.dumps({"t": "done", "id": "step1", "ok": True}) + "\n"},
                    ],
                })

            t_agent = threading.Thread(target=agent_ack, daemon=True)
            t_agent.start()
            op_res, _ = self._rpc_call(sock, buf, "terminal.op", {"id": op_id, "action": "start", "tool": "claude", "dir": "demo", "form": "chat"})
            t_agent.join(timeout=5)
            self.assertTrue(op_res["ok"])
            self.assertEqual(op_res["result"]["state"], "done")
            tid = op_res["result"]["terminal"]

            # 3. Thread history window strips heavy command output & supports detach gap paging.
            hist_res, _ = self._rpc_call(sock, buf, "thread.history", {"terminal": tid, "anchor": 0, "limit": 1, "detach": True})
            self.assertTrue(hist_res["ok"])
            self.assertIsNotNone(hist_res["result"]["gap"])
            self.assertEqual(hist_res["result"]["gap"]["omittedCount"], 2)

            full_hist, _ = self._rpc_call(sock, buf, "thread.history", {"terminal": tid, "limit": 10})
            self.assertTrue(full_hist["ok"])
            self.assertIn('"output_omitted":true', full_hist["result"]["items"][1]["data"])
            previous, _ = self._rpc_call(sock, buf, "thread.history", {"terminal": tid, "beforeSeq": 3, "limit": 1})
            self.assertEqual([c["seq"] for c in previous["result"]["items"]], [2])
            self.assertTrue(previous["result"]["has_more"])
            self.assertEqual(previous["result"]["after"], 3)
            oldest, _ = self._rpc_call(sock, buf, "thread.history", {"terminal": tid, "beforeSeq": 2})
            self.assertEqual([c["seq"] for c in oldest["result"]["items"]], [1])
            self.assertFalse(oldest["result"]["has_more"])

            # 4. Out-of-band CommandOutputHub delivers the full settled output on demand.
            co_res, pushes = self._rpc_call(sock, buf, "commandOutput.subscribe", {"sub": "co1", "terminal": tid, "itemId": "step1"})
            self.assertTrue(co_res["ok"])
            got_settled = None
            for p in pushes:
                if p.get("sub") == "co1":
                    got_settled = p["data"]
            deadline = time.time() + 3
            while got_settled is None and time.time() < deadline:
                msg = json.loads(_ws_recv(sock, buf))
                if msg.get("sub") == "co1":
                    got_settled = msg["data"]
            self.assertIsNotNone(got_settled)
            self.assertEqual(got_settled["kind"], "settled")
            self.assertIn("line-line-", got_settled["text"])

            # 5. Host-persisted review notes CRUD + sentAt reset on edit.
            up1, _ = self._rpc_call(sock, buf, "review.upsert", {"dir": "demo", "filePath": "a.ts", "lineNumber": 12, "body": "fix null check"})
            note_id = up1["result"]["note"]["id"]
            self._rpc_call(sock, buf, "review.markSent", {"ids": [note_id]})
            lst1, _ = self._rpc_call(sock, buf, "review.list", {"dir": "demo"})
            self.assertTrue(lst1["result"]["notes"][0].get("sentAt"))

            # Editing body resets sentAt so it re-enters pending batch.
            self._rpc_call(sock, buf, "review.upsert", {"id": note_id, "dir": "demo", "filePath": "a.ts", "lineNumber": 12, "body": "fix null check + add test"})
            lst2, _ = self._rpc_call(sock, buf, "review.list", {"dir": "demo"})
            self.assertIsNone(lst2["result"]["notes"][0].get("sentAt"))
        finally:
            sock.close()

    def test_send_split_atomic_across_concurrent_threads(self) -> None:
        s1, s2 = socket.socketpair() if hasattr(socket, "socketpair") else (None, None)
        if s1 is None:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            s1 = socket.create_connection(("127.0.0.1", srv.getsockname()[1]), timeout=5)
            s2, _ = srv.accept()
            srv.close()
        try:
            s1.settimeout(5)
            s2.settimeout(5)
            conn = websocket.Connection(s1.makefile("rb"), s1, compression=None)
            total_msgs = 8
            errors: list[Exception] = []

            def sender(tag: str) -> None:
                try:
                    for i in range(total_msgs // 2):
                        conn.send_split(
                            {"t": "push", "sub": tag, "seq": i, "blob": (tag * 18000)},
                            rpc_v2.split_wire_frame,
                        )
                except Exception as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=sender, args=("A",))
            t2 = threading.Thread(target=sender, args=("B",))
            t1.start()
            t2.start()

            buf = bytearray()
            asm = rpc_v2.WireFrameAssembler()
            decoded: list[dict] = []
            while len(decoded) < total_msgs:
                raw = _ws_recv(s2, buf)
                complete, _ = asm.feed(raw)
                if complete is not None:
                    decoded.append(json.loads(complete))
            t1.join(timeout=5)
            t2.join(timeout=5)
            self.assertEqual(errors, [])
            self.assertEqual(len(decoded), total_msgs)
            self.assertEqual(sorted(m["sub"] for m in decoded), ["A"] * (total_msgs // 2) + ["B"] * (total_msgs // 2))
        finally:
            s1.close()
            s2.close()

    def test_recent_turns_paging_resume_and_confirmation(self) -> None:
        tid = secrets.token_hex(16)
        info = {"instance": self.instance, "enabled": True, "workspaces": ["demo"], "tools": ["claude"], "features": ["chat"]}
        terminal = {"id": tid, "tool": "claude", "dir": "demo", "form": "chat", "state": "running",
                    "status": "idle", "phase": "idle", "created": int(time.time() * 1000)}
        chunks = [
            {"terminal": tid, "seq": seq, "data": json.dumps({
                "t": "item", "id": f"m{seq}", "kind": "user" if seq % 2 else "text", "text": str(seq),
            }) + "\n"} for seq in range(101, 141)
        ]
        self._post("/api/terminal/agent", {"info": info, "terminals": [terminal], "output": chunks})
        sock, status, _, buf = _ws_connect(self.port, "/api/rpc/ws", self.token)
        try:
            self.assertEqual(status, 101)

            def subscribe(sub, after):
                response, _ = self._rpc_call(sock, buf, "thread.subscribe", {
                    "terminal": tid, "sub": sub, "after": after, "recentTurns": True,
                })
                self.assertTrue(response["ok"])
                return response["result"]["initial"]

            recent = subscribe("recent", 0)
            self.assertTrue(recent["reset"])
            self.assertEqual(recent["first_seq"], 101)
            self.assertEqual([c["seq"] for c in recent["chunks"]], list(range(121, 141)))
            page, _ = self._rpc_call(sock, buf, "thread.history", {"terminal": tid, "beforeSeq": 121})
            self.assertEqual([c["seq"] for c in page["result"]["items"]], list(range(101, 121)))
            self.assertFalse(page["result"]["has_more"])
            resumed = subscribe("resumed", 105)
            self.assertFalse(resumed["reset"])
            self.assertEqual(resumed["chunks"][0]["seq"], 106)
            self._post("/api/terminal/agent", {"info": info, "terminals": [dict(terminal, phase="confirm", status="confirm")]})
            pending = subscribe("waiting", 0)
            self.assertEqual(pending["chunks"][0]["seq"], 101)
        finally:
            sock.close()

    def test_large_thread_subscribe_strict_order_and_stream_rollover(self) -> None:
        tid = secrets.token_hex(16)
        # Push >230 KiB across 20 chunks so `_overview` splits across multiple 180 KB batches
        # AND each batch exceeds the 48 KiB wire split threshold.
        chunks = []
        for seq in range(1, 20):
            ev = {"t": "item", "id": f"m{seq}", "kind": "text", "text": f"chunk-{seq}-" + ("x" * 12000)}
            chunks.append({"terminal": tid, "seq": seq, "data": json.dumps(ev) + "\n"})
        chunks.append({"terminal": tid, "seq": 20, "data": json.dumps({"t": "state", "state": "idle", "at": 2000}) + "\n"})
        self._post("/api/terminal/agent", {
            "info": {"instance": self.instance, "enabled": True, "workspaces": ["demo"], "tools": ["claude"], "features": ["chat"]},
            "terminals": [{"id": tid, "tool": "claude", "dir": "demo", "form": "chat", "state": "running", "status": "idle", "phase": "idle", "created": int(time.time() * 1000)}],
            "output": chunks,
        })

        sock, status, _, buf = _ws_connect(self.port, "/api/rpc/ws", self.token)
        try:
            self.assertEqual(status, 101)
            res, early_pushes = self._rpc_call(
                sock,
                buf,
                "thread.subscribe",
                {"sub": "th-big", "terminal": tid, "after": 0, "_streamSeconds": 0.15},
            )
            self.assertTrue(res["ok"])
            # Strict ordering: zero `thread.update` push may arrive before `res(initial)`.
            self.assertEqual([p for p in early_pushes if p.get("sub") == "th-big"], [])

            seen_seqs = [c["seq"] for c in (res["result"]["initial"].get("chunks") or [])]
            self.assertTrue(seen_seqs and seen_seqs[0] == 1 and seen_seqs[-1] < 20, seen_seqs)

            # Drain remaining initial catch-up batches until seq 20 arrives cleanly.
            asm = rpc_v2.WireFrameAssembler()
            deadline = time.time() + 5
            while max(seen_seqs) < 20 and time.time() < deadline:
                raw = _ws_recv(sock, buf)
                complete, need_pong = asm.feed(raw)
                if need_pong:
                    _ws_send(sock, json.dumps({"t": "pong", "ts": int(time.time() * 1000), "virtual": True}))
                    continue
                assert complete is not None
                msg = json.loads(complete)
                if msg.get("t") == "push" and msg.get("sub") == "th-big":
                    for c in msg["data"].get("chunks") or []:
                        seen_seqs.append(c["seq"])
            self.assertEqual(seen_seqs, list(range(1, 21)))

            # Wait past `_streamSeconds=0.15` rollover, then publish seq 21 and verify live push still works!
            time.sleep(0.3)
            self._post("/api/terminal/agent", {
                "info": {"instance": self.instance, "enabled": True, "workspaces": ["demo"], "tools": ["claude"], "features": ["chat"]},
                "terminals": [{"id": tid, "tool": "claude", "dir": "demo", "form": "chat", "state": "running", "status": "idle", "phase": "idle", "created": int(time.time() * 1000)}],
                "output": [{"terminal": tid, "seq": 21, "data": json.dumps({"t": "item", "id": "m21", "kind": "text", "text": "after-rollover"}) + "\n"}],
            })
            deadline = time.time() + 5
            while 21 not in seen_seqs and time.time() < deadline:
                raw = _ws_recv(sock, buf)
                complete, need_pong = asm.feed(raw)
                if need_pong:
                    _ws_send(sock, json.dumps({"t": "pong", "ts": int(time.time() * 1000), "virtual": True}))
                    continue
                assert complete is not None
                msg = json.loads(complete)
                if msg.get("t") == "push" and msg.get("sub") == "th-big":
                    for c in msg["data"].get("chunks") or []:
                        seen_seqs.append(c["seq"])
            self.assertIn(21, seen_seqs)
        finally:
            sock.close()


if __name__ == "__main__":
    unittest.main()
