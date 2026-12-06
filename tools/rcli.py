"""Scriptable Remote AI CLI (`rcli`) speaking WS RPC v2 (`/api/rpc/ws`) with HTTP v1 fallback.

Examples:
    python tools/rcli.py --url http://127.0.0.1:8722 --password <pw> status
    python tools/rcli.py --url http://127.0.0.1:8722 --password <pw> threads --json
    python tools/rcli.py --url http://127.0.0.1:8722 --password <pw> review list --project my-app
    python tools/rcli.py --url http://127.0.0.1:8722 --password <pw> rpc overview.get '{}'
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import secrets
import socket
import ssl
import struct
import sys
from urllib.parse import urlsplit

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class RcliClient:
    """Multi-instance Remote AI CLI client (zero global mutable state)."""

    def __init__(self, base_url: str, password: str = "", token: str = ""):
        self.base_url = base_url.rstrip("/")
        self.password = password
        self.token = token
        parsed = urlsplit(self.base_url)
        self.scheme = parsed.scheme or "http"
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or (443 if self.scheme == "https" else 80)
        self.prefix = parsed.path.rstrip("/")

    def _http_conn(self) -> http.client.HTTPConnection:
        if self.scheme == "https":
            return http.client.HTTPSConnection(self.host, self.port, timeout=20)
        return http.client.HTTPConnection(self.host, self.port, timeout=20)

    def _request_json(self, method: str, path: str, body: dict | None = None) -> dict:
        conn = self._http_conn()
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, self.prefix + path, raw, headers)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8") or "{}")
            if resp.status >= 400:
                raise RuntimeError(data.get("error") or f"HTTP {resp.status}")
            return data
        finally:
            conn.close()

    def login(self) -> str:
        if self.token:
            return self.token
        res = self._request_json("POST", "/api/login", {"password": self.password})
        token = str(res.get("token") or "")
        if not token:
            raise RuntimeError("登录响应缺少 token")
        self.token = token
        return token

    def discovery(self) -> dict:
        return self._request_json("GET", "/.well-known/remote-ai")

    def rpc_call(self, method: str, params: dict | None = None) -> dict:
        """Executes a single WS RPC v2 call over `/api/rpc/ws` (masked RFC 6455 client)."""
        self.login()
        raw_sock = socket.create_connection((self.host, self.port), timeout=15)
        sock = (
            ssl.create_default_context().wrap_socket(raw_sock, server_hostname=self.host)
            if self.scheme == "https"
            else raw_sock
        )
        try:
            key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
            host_hdr = f"{self.host}:{self.port}" if self.port not in (80, 443) else self.host
            origin = f"{self.scheme}://{host_hdr}"
            req = (
                f"GET {self.prefix}/api/rpc/ws HTTP/1.1\r\n"
                f"Host: {host_hdr}\r\n"
                f"Origin: {origin}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n"
                f"Authorization: Bearer {self.token}\r\n\r\n"
            ).encode("ascii")
            sock.sendall(req)

            hdr_buf = bytearray()
            while b"\r\n\r\n" not in hdr_buf:
                chunk = sock.recv(4096)
                if not chunk:
                    raise RuntimeError("WebSocket handshake closed unexpectedly")
                hdr_buf.extend(chunk)
            sep = hdr_buf.index(b"\r\n\r\n")
            status_line = hdr_buf[:sep].split(b"\r\n", 1)[0].decode("ascii", errors="replace")
            if "101" not in status_line:
                raise RuntimeError(f"WS RPC 升级失败：{status_line}")
            leftover = bytes(hdr_buf[sep + 4:])

            req_id = secrets.token_hex(6)
            frame_payload = json.dumps({"t": "req", "id": req_id, "method": method, "params": params or {}}).encode("utf-8")
            sock.sendall(_ws_client_frame(frame_payload))

            buf = bytearray(leftover)
            parts: list[str] = []
            while True:
                opcode, msg_bytes, buf = _ws_read_frame(sock, buf)
                if opcode == 9:  # ping -> pong
                    sock.sendall(_ws_client_frame(msg_bytes, opcode=10))
                    continue
                if opcode == 8:
                    raise RuntimeError("WebSocket closed before RPC response")
                if opcode != 1:
                    continue
                text = msg_bytes.decode("utf-8")
                if text.startswith("S") and ":" in text[:8]:
                    # Wire split frame `S<idx>/<total>:<chunk>`
                    head, body = text.split(":", 1)
                    parts.append(body)
                    idx_s, tot_s = head[1:].split("/", 1)
                    if int(idx_s) + 1 < int(tot_s):
                        sock.sendall(_ws_client_frame(json.dumps({"t": "pong", "virtual": True}).encode("utf-8")))
                        continue
                    text = "".join(parts)
                    parts.clear()
                obj = json.loads(text)
                if obj.get("t") == "res" and obj.get("id") == req_id:
                    if not obj.get("ok"):
                        err = obj.get("error") or {}
                        raise RuntimeError(err.get("message") or "RPC 执行失败")
                    return obj.get("result") or {}
        finally:
            try:
                sock.close()
            except OSError:
                pass


def _ws_client_frame(payload: bytes, opcode: int = 1) -> bytes:
    mask = secrets.token_bytes(4)
    length = len(payload)
    out = bytearray([0x80 | opcode])
    if length < 126:
        out.append(0x80 | length)
    elif length < 65536:
        out.append(0x80 | 126)
        out.extend(struct.pack("!H", length))
    else:
        out.append(0x80 | 127)
        out.extend(struct.pack("!Q", length))
    out.extend(mask)
    out.extend(bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
    return bytes(out)


def _ws_read_frame(sock: socket.socket, buf: bytearray) -> tuple[int, bytes, bytearray]:
    def need(n: int) -> None:
        while len(buf) < n:
            chunk = sock.recv(4096)
            if not chunk:
                raise EOFError("WebSocket stream closed")
            buf.extend(chunk)

    need(2)
    b0, b1 = buf[0], buf[1]
    opcode = b0 & 0x0F
    length = b1 & 0x7F
    pos = 2
    if length == 126:
        need(4)
        length = struct.unpack("!H", bytes(buf[2:4]))[0]
        pos = 4
    elif length == 127:
        need(10)
        length = struct.unpack("!Q", bytes(buf[2:10]))[0]
        pos = 10
    need(pos + length)
    data = bytes(buf[pos:pos + length])
    del buf[:pos + length]
    return opcode, data, buf


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rcli", description="Remote AI scriptable CLI (WS RPC v2)")
    parser.add_argument("--url", default=os.environ.get("RCLI_URL", "http://127.0.0.1:8722"), help="Relay or local direct URL")
    parser.add_argument("--password", default=os.environ.get("RCLI_PASSWORD", ""), help="Access password")
    parser.add_argument("--token", default=os.environ.get("RCLI_TOKEN", ""), help="Existing session token")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show discovery, capabilities, routes and host online state")
    p_threads = sub.add_parser("threads", help="List live terminals and saved conversations")
    p_threads.add_argument("--json", action="store_true")

    p_run = sub.add_parser("run", help="Start a chat turn via zero-poll terminal.op")
    p_run.add_argument("project")
    p_run.add_argument("tool")
    p_run.add_argument("prompt")

    p_send = sub.add_parser("send", help="Send a follow-up message to a live terminal")
    p_send.add_argument("terminal")
    p_send.add_argument("text")

    p_rev = sub.add_parser("review", help="Manage host-persisted code review notes")
    p_rev.add_argument("op", choices=["list", "add", "delete"])
    p_rev.add_argument("--project", default="")
    p_rev.add_argument("--worktree", default="")
    p_rev.add_argument("--file", default="")
    p_rev.add_argument("--line", type=int, default=0)
    p_rev.add_argument("--body", default="")
    p_rev.add_argument("--id", default="")

    p_rpc = sub.add_parser("rpc", help="Invoke any WS RPC v2 method directly")
    p_rpc.add_argument("method")
    p_rpc.add_argument("params", nargs="?", default="{}")

    args = parser.parse_args(argv)
    client = RcliClient(args.url, password=args.password, token=args.token)

    if args.cmd == "status":
        disc = client.discovery()
        out = {"discovery": disc}
        if args.password or args.token:
            out["overview"] = client.rpc_call("overview.get", {})
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "threads":
        ov = client.rpc_call("overview.get", {})
        if args.json:
            print(json.dumps({"terminals": ov.get("terminals", []), "sessions": ov.get("sessions", [])}, ensure_ascii=False, indent=2))
        else:
            for t in ov.get("terminals", []):
                print(f"[live] {t.get('id')} {t.get('tool')} ({t.get('state')}) {t.get('dir')}: {t.get('title')}")
            for s in ov.get("sessions", []):
                print(f"[saved] {s.get('tool')}:{s.get('id')} {s.get('dir')}: {s.get('title')}")
        return 0

    if args.cmd == "run":
        res = client.rpc_call("terminal.op", {"action": "start", "dir": args.project, "tool": args.tool, "form": "chat", "text": args.prompt})
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "send":
        res = client.rpc_call("terminal.op", {"action": "say", "terminal": args.terminal, "text": args.text})
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "review":
        if args.op == "list":
            res = client.rpc_call("review.list", {"project": args.project, "worktree": args.worktree})
        elif args.op == "add":
            res = client.rpc_call("review.upsert", {"note": {"project": args.project, "worktree": args.worktree, "filePath": args.file, "lineNumber": args.line, "body": args.body}})
        else:
            res = client.rpc_call("review.delete", {"ids": [args.id]})
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "rpc":
        res = client.rpc_call(args.method, json.loads(args.params))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
