"""Standalone thin PTY bridge host (`pty-bridge-v1`) inspired by Orca's Rust `pty-host`.

Design goals:
- Isolates live child PTYs from the control daemon so daemon restarts never kill running CLIs.
- Bounded 4 MiB UTF-8-safe circular replay buffer (`ReplayRingBuffer`) restores screen history
  instantly on reconnect.
- `CMD_FENCED_WRITE` enforces monotonic sequence barriers so concurrent input / paste bursts
  never interleave out of order.
- `CMD_HANDOVER` atomically detaches the previous controller stream and promotes a new one
  without dropping buffered output or closing the PTY.

Zero external dependencies (Python stdlib only), multi-instance (zero module-level state).
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
from collections import deque

PROTOCOL_VERSION = "pty-bridge-v1"
HEADER_FMT = "!IHH"  # u32be payload_len, u16be opcode, u16be flags
HEADER_SIZE = struct.calcsize(HEADER_FMT)
MAX_FRAME_BYTES = 1024 * 1024
DEFAULT_REPLAY_BYTES = 4 * 1024 * 1024

# Client -> Host opcodes
CMD_AUTH = 1
CMD_CREATE = 2
CMD_WRITE = 3
CMD_FENCED_WRITE = 4
CMD_RESIZE = 5
CMD_REPLAY = 6
CMD_HANDOVER = 7
CMD_KILL = 8

# Host -> Client opcodes
EVT_ACK = 101
EVT_DATA = 102
EVT_EXIT = 103
EVT_ERROR = 104


def encode_frame(opcode: int, payload: bytes, flags: int = 0) -> bytes:
    if len(payload) > MAX_FRAME_BYTES:
        raise ValueError("pty-bridge frame exceeds 1 MiB")
    return struct.pack(HEADER_FMT, len(payload), opcode, flags) + payload


def read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("pty-bridge connection closed")
        buf.extend(chunk)
    return bytes(buf)


def decode_frame(sock: socket.socket) -> tuple[int, int, bytes]:
    hdr = read_exact(sock, HEADER_SIZE)
    length, opcode, flags = struct.unpack(HEADER_FMT, hdr)
    if length > MAX_FRAME_BYTES:
        raise ValueError("pty-bridge frame exceeds maximum length")
    payload = read_exact(sock, length) if length else b""
    return opcode, flags, payload


def _utf8_safe_trim_prefix(data: bytes, keep_bytes: int) -> bytes:
    """Slices the trailing `keep_bytes` without splitting a multi-byte UTF-8 sequence."""
    if len(data) <= keep_bytes:
        return data
    tail = data[-keep_bytes:]
    # Advance past up to 3 UTF-8 continuation bytes (10xxxxxx) at the start of the slice.
    skip = 0
    while skip < min(3, len(tail)) and (tail[skip] & 0xC0) == 0x80:
        skip += 1
    return tail[skip:]


class ReplayRingBuffer:
    """Bounded UTF-8-safe circular byte buffer (default 4 MiB) for reconnect replay."""

    def __init__(self, max_bytes: int = DEFAULT_REPLAY_BYTES):
        self._max_bytes = max(4096, int(max_bytes))
        self._lock = threading.Lock()
        self._chunks: deque[bytes] = deque()
        self._size = 0
        self._truncated = False

    def append(self, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            if len(data) >= self._max_bytes:
                self._chunks.clear()
                trimmed = _utf8_safe_trim_prefix(data, self._max_bytes)
                self._chunks.append(trimmed)
                self._size = len(trimmed)
                self._truncated = True
                return
            self._chunks.append(data)
            self._size += len(data)
            while self._size > self._max_bytes and self._chunks:
                head = self._chunks.popleft()
                self._size -= len(head)
                self._truncated = True

    def snapshot(self) -> tuple[bytes, bool]:
        with self._lock:
            raw = b"".join(self._chunks)
            return _utf8_safe_trim_prefix(raw, self._max_bytes), self._truncated

    @property
    def size_bytes(self) -> int:
        with self._lock:
            return self._size


class ManagedPtyProcess:
    """Single isolated child process + 4 MiB replay buffer + monotonic write fence."""

    def __init__(self, session_id: str, cmd: list[str], cwd: str, cols: int = 80, rows: int = 24, replay_bytes: int = DEFAULT_REPLAY_BYTES):
        self.session_id = session_id
        self.cmd = list(cmd)
        self.cwd = cwd
        self.cols = cols
        self.rows = rows
        self.replay = ReplayRingBuffer(replay_bytes)
        self._lock = threading.Lock()
        self._fence_seq = 0
        self._exit_code: int | None = None
        self._closed = False
        self._master_fd: int | None = None
        self._proc: subprocess.Popen | None = None
        self._subscribers: list[callable] = []

    def start(self) -> None:
        if os.name == "posix":
            import pty
            import fcntl
            import termios

            master_fd, slave_fd = pty.openpty()
            self._master_fd = master_fd
            winsize = struct.pack("HHHH", self.rows, self.cols, 0, 0)
            try:
                fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)
            except OSError:
                pass
            self._proc = subprocess.Popen(
                self.cmd,
                cwd=self.cwd or None,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                close_fds=True,
                start_new_session=True,
            )
            os.close(slave_fd)
            threading.Thread(target=self._read_posix_loop, daemon=True).start()
        else:
            # Cross-platform pipe fallback on Windows for portable testing/bridging.
            self._proc = subprocess.Popen(
                self.cmd,
                cwd=self.cwd or None,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
            )
            threading.Thread(target=self._read_pipe_loop, daemon=True).start()
        threading.Thread(target=self._wait_exit_loop, daemon=True).start()

    def attach(self, on_event) -> None:
        with self._lock:
            self._subscribers.append(on_event)

    def detach(self, on_event) -> None:
        with self._lock:
            self._subscribers = [s for s in self._subscribers if s is not on_event]

    def write(self, data: bytes, fence_seq: int | None = None) -> int:
        with self._lock:
            if self._closed or self._proc is None:
                raise RuntimeError("PTY session is closed")
            if fence_seq is not None:
                if fence_seq <= self._fence_seq:
                    raise ValueError(f"stale fence_seq {fence_seq} <= {self._fence_seq}")
                self._fence_seq = fence_seq
            if self._master_fd is not None:
                os.write(self._master_fd, data)
            elif self._proc.stdin is not None:
                self._proc.stdin.write(data)
                self._proc.stdin.flush()
            return self._fence_seq

    def resize(self, cols: int, rows: int) -> None:
        self.cols = max(1, int(cols))
        self.rows = max(1, int(rows))
        if self._master_fd is not None and os.name == "posix":
            import fcntl
            import termios

            winsize = struct.pack("HHHH", self.rows, self.cols, 0, 0)
            try:
                fcntl.ioctl(self._master_fd, termios.TIOCSWINSZ, winsize)
            except OSError:
                pass

    def kill(self) -> None:
        with self._lock:
            self._closed = True
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
        if self._master_fd is not None:
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._master_fd = None

    def _broadcast(self, opcode: int, payload: bytes) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for fn in subs:
            try:
                fn(opcode, payload)
            except Exception:
                pass

    def _read_posix_loop(self) -> None:
        while self._master_fd is not None:
            try:
                data = os.read(self._master_fd, 8192)
                if not data:
                    break
                self.replay.append(data)
                self._broadcast(EVT_DATA, json.dumps({"session": self.session_id}).encode("utf-8") + b"\x00" + data)
            except OSError:
                break

    def _read_pipe_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        while True:
            try:
                data = self._proc.stdout.read(4096)
                if not data:
                    break
                self.replay.append(data)
                self._broadcast(EVT_DATA, json.dumps({"session": self.session_id}).encode("utf-8") + b"\x00" + data)
            except OSError:
                break

    def _wait_exit_loop(self) -> None:
        assert self._proc is not None
        code = self._proc.wait()
        with self._lock:
            self._exit_code = code
            self._closed = True
        self._broadcast(EVT_EXIT, json.dumps({"session": self.session_id, "exit_code": code}).encode("utf-8"))


class PtyHostServer:
    """Multi-instance standalone PTY bridge server supporting zero-downtime daemon handover."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0, token: str | None = None):
        self.host = host
        self.token = token or secrets.token_hex(24)
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((host, port))
        self._sock.listen(16)
        self.port = self._sock.getsockname()[1]
        self._lock = threading.Lock()
        self._sessions: dict[str, ManagedPtyProcess] = {}
        self._active_controller: socket.socket | None = None
        self._active_callback = None
        self._stopped = threading.Event()
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)

    def start(self) -> None:
        self._accept_thread.start()

    def close(self) -> None:
        self._stopped.set()
        try:
            self._sock.close()
        except OSError:
            pass
        with self._lock:
            sessions = list(self._sessions.values())
            ctrl = self._active_controller
            self._active_controller = None
        if ctrl is not None:
            try:
                ctrl.close()
            except OSError:
                pass
        for s in sessions:
            s.kill()

    def _accept_loop(self) -> None:
        self._sock.settimeout(0.25)
        while not self._stopped.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve_client, args=(conn,), daemon=True).start()

    def _serve_client(self, conn: socket.socket) -> None:
        send_lock = threading.Lock()

        def send_evt(opcode: int, payload: bytes) -> None:
            with send_lock:
                conn.sendall(encode_frame(opcode, payload))

        authed = False
        try:
            while not self._stopped.is_set():
                opcode, _flags, payload = decode_frame(conn)
                if opcode == CMD_AUTH:
                    req = json.loads(payload.decode("utf-8"))
                    if hmac.compare_digest(str(req.get("token") or ""), self.token):
                        authed = True
                        send_evt(EVT_ACK, json.dumps({"ok": True, "protocol": PROTOCOL_VERSION}).encode("utf-8"))
                    else:
                        send_evt(EVT_ERROR, json.dumps({"error": "unauthorized"}).encode("utf-8"))
                        return
                    continue
                if not authed:
                    send_evt(EVT_ERROR, json.dumps({"error": "auth_required"}).encode("utf-8"))
                    return

                if opcode == CMD_CREATE:
                    req = json.loads(payload.decode("utf-8"))
                    sid = str(req.get("session") or secrets.token_hex(8))
                    proc = ManagedPtyProcess(
                        sid,
                        req["cmd"],
                        req.get("cwd", ""),
                        int(req.get("cols", 80)),
                        int(req.get("rows", 24)),
                        int(req.get("replay_bytes", DEFAULT_REPLAY_BYTES)),
                    )
                    with self._lock:
                        self._sessions[sid] = proc
                        proc.attach(send_evt)
                        self._active_controller = conn
                        self._active_callback = send_evt
                    proc.start()
                    send_evt(EVT_ACK, json.dumps({"ok": True, "session": sid}).encode("utf-8"))

                elif opcode in (CMD_WRITE, CMD_FENCED_WRITE):
                    sep = payload.index(b"\x00")
                    meta = json.loads(payload[:sep].decode("utf-8"))
                    raw = payload[sep + 1:]
                    sid = str(meta.get("session") or "")
                    fence = int(meta["fence_seq"]) if opcode == CMD_FENCED_WRITE else None
                    with self._lock:
                        proc = self._sessions.get(sid)
                    if not proc:
                        send_evt(EVT_ERROR, json.dumps({"error": "unknown_session"}).encode("utf-8"))
                    else:
                        try:
                            seq = proc.write(raw, fence_seq=fence)
                            send_evt(EVT_ACK, json.dumps({"ok": True, "fence_seq": seq}).encode("utf-8"))
                        except (ValueError, RuntimeError) as err:
                            send_evt(EVT_ERROR, json.dumps({"error": str(err)}).encode("utf-8"))

                elif opcode == CMD_RESIZE:
                    req = json.loads(payload.decode("utf-8"))
                    with self._lock:
                        proc = self._sessions.get(str(req.get("session") or ""))
                    if proc:
                        proc.resize(int(req.get("cols", 80)), int(req.get("rows", 24)))
                    send_evt(EVT_ACK, json.dumps({"ok": True}).encode("utf-8"))

                elif opcode == CMD_REPLAY:
                    req = json.loads(payload.decode("utf-8"))
                    with self._lock:
                        proc = self._sessions.get(str(req.get("session") or ""))
                    if not proc:
                        send_evt(EVT_ERROR, json.dumps({"error": "unknown_session"}).encode("utf-8"))
                    else:
                        snap, truncated = proc.replay.snapshot()
                        meta = json.dumps({"ok": True, "session": proc.session_id, "truncated": truncated}).encode("utf-8")
                        send_evt(EVT_ACK, meta + b"\x00" + snap)

                elif opcode == CMD_HANDOVER:
                    # Detach previous daemon controller cleanly without killing any live PTYs!
                    with self._lock:
                        old_cb = self._active_callback
                        old_ctrl = self._active_controller
                        for proc in self._sessions.values():
                            if old_cb is not None:
                                proc.detach(old_cb)
                            proc.attach(send_evt)
                        self._active_controller = conn
                        self._active_callback = send_evt
                        active_ids = list(self._sessions.keys())
                    if old_ctrl is not None and old_ctrl is not conn:
                        try:
                            old_ctrl.close()
                        except OSError:
                            pass
                    send_evt(EVT_ACK, json.dumps({"ok": True, "sessions": active_ids}).encode("utf-8"))

                elif opcode == CMD_KILL:
                    req = json.loads(payload.decode("utf-8"))
                    sid = str(req.get("session") or "")
                    with self._lock:
                        proc = self._sessions.pop(sid, None)
                    if proc:
                        proc.kill()
                    send_evt(EVT_ACK, json.dumps({"ok": True}).encode("utf-8"))
        except (EOFError, OSError, ValueError, KeyError):
            pass
        finally:
            with self._lock:
                for proc in self._sessions.values():
                    proc.detach(send_evt)
                if self._active_controller is conn:
                    self._active_controller = None
                    self._active_callback = None
            try:
                conn.close()
            except OSError:
                pass


class PtyBridgeClient:
    """Thin client speaking `pty-bridge-v1` to `PtyHostServer`."""

    def __init__(self, host: str, port: int, token: str):
        self._sock = socket.create_connection((host, port), timeout=5.0)
        self._sock.settimeout(5.0)
        self._sock.sendall(encode_frame(CMD_AUTH, json.dumps({"token": token}).encode("utf-8")))
        op, _, payload = decode_frame(self._sock)
        if op != EVT_ACK:
            raise RuntimeError(f"pty-host auth failed: {payload!r}")

    def _call(self, opcode: int, payload: bytes) -> tuple[int, bytes]:
        self._sock.sendall(encode_frame(opcode, payload))
        while True:
            op, _, data = decode_frame(self._sock)
            if op in (EVT_ACK, EVT_ERROR):
                return op, data

    def create(self, session: str, cmd: list[str], cwd: str = "", cols: int = 80, rows: int = 24, replay_bytes: int = DEFAULT_REPLAY_BYTES) -> dict:
        op, data = self._call(CMD_CREATE, json.dumps({"session": session, "cmd": cmd, "cwd": cwd, "cols": cols, "rows": rows, "replay_bytes": replay_bytes}).encode("utf-8"))
        if op != EVT_ACK:
            raise RuntimeError(data.decode("utf-8", errors="replace"))
        return json.loads(data.decode("utf-8"))

    def fenced_write(self, session: str, fence_seq: int, raw: bytes) -> dict:
        payload = json.dumps({"session": session, "fence_seq": fence_seq}).encode("utf-8") + b"\x00" + raw
        op, data = self._call(CMD_FENCED_WRITE, payload)
        if op != EVT_ACK:
            raise RuntimeError(data.decode("utf-8", errors="replace"))
        return json.loads(data.decode("utf-8"))

    def replay(self, session: str) -> tuple[bytes, bool]:
        op, data = self._call(CMD_REPLAY, json.dumps({"session": session}).encode("utf-8"))
        if op != EVT_ACK:
            raise RuntimeError(data.decode("utf-8", errors="replace"))
        sep = data.index(b"\x00")
        meta = json.loads(data[:sep].decode("utf-8"))
        return data[sep + 1:], bool(meta.get("truncated"))

    def handover(self) -> list[str]:
        op, data = self._call(CMD_HANDOVER, b"{}")
        if op != EVT_ACK:
            raise RuntimeError(data.decode("utf-8", errors="replace"))
        return list(json.loads(data.decode("utf-8")).get("sessions") or [])

    def kill(self, session: str) -> None:
        self._call(CMD_KILL, json.dumps({"session": session}).encode("utf-8"))

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass
