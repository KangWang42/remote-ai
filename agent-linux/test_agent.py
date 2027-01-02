"""Tests for the Linux agent: pure-logic unit tests, and an end-to-end test that runs the
real relay (../relay/server.py) with a real agent subprocess and speaks the viewer protocol
to it, the way the phone does.

    python3 -m unittest discover -s agent-linux -p "test_*.py"
"""
import base64
import errno
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import agent  # noqa: E402

PASSWORD = "unit-test-password-8f2c"

# Raw pty output interleaves echo, prompts and redraw escapes; match on the plain text.
ANSI = re.compile(r"\x1b\[[0-9;?<=>]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|\r")


def plain(text):
    return ANSI.sub("", text)


def request(method, url, payload=None, token=None, timeout=10):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read().decode("utf-8") or "{}")


def stat_mode(path):
    return os.stat(path).st_mode & 0o777


def prompted(text):
    """A shell prompt has arrived: `$` for a person, `#` for root."""
    return "$" in plain(text) or "#" in plain(text)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def fake_policy():
    return agent.tool_policy.Policy(os.path.join(tempfile.gettempdir(), "absent-policy"), lambda tool: sys.executable)


class Pure(unittest.TestCase):
    """The pieces that need no network and no processes."""

    def test_document_and_image_in_one_prompt(self):
        with tempfile.TemporaryDirectory() as root:
            directory = ".remote-ai/attachments/"
            os.makedirs(os.path.join(root, directory))
            document = directory + "20261129-003442-abcdef-会议记录.txt"
            image = directory + "20261129-003442-012abc.png"
            for relative in (document, image):
                with open(os.path.join(root, relative), "wb") as stream:
                    stream.write(b"data")
            items = agent.read_attachments(root, [document, image])
            shown = agent.attachment_text("总结", items)
            self.assertIn("附件：" + os.path.join(root, document), shown)
            self.assertIsNone(items[0]["data"])
            self.assertEqual([item["type"] for item in agent.claude_content(shown, items)], ["text", "image"])
            self.assertEqual([item["type"] for item in agent.codex_content(shown, items)], ["text", "localImage"])

    def test_normal_folder(self):
        self.assertEqual(agent.normal_folder("/home/you/demo "), "/home/you/demo")
        self.assertEqual(agent.normal_folder("/a/./b/../c"), "/a/c")
        for bad in ("demo", "relative/path", "/tmp/*", "", "/x" * 130, "/home/\x01"):
            with self.assertRaises(agent.OpError):
                agent.normal_folder(bad)

    def test_tidy(self):
        self.assertEqual(agent.tidy("  a<b>bad</b>c  "), "a bad c")
        self.assertEqual(agent.tidy("x\x01y"), "x y")
        self.assertEqual(len(agent.tidy("长" * 50, 40)), 40)
        self.assertTrue(agent.tidy("长" * 50, 40).endswith("…"))

    def test_parse_dirs(self):
        tmp = tempfile.mkdtemp()
        self.assertEqual(agent.parse_dirs({}), {})
        dirs = agent.parse_dirs({"RemoteDirs": ["名字=" + tmp, "bad", "=x", "d={" + tmp + "}"]})
        self.assertEqual(dirs, {"名字": tmp})
        dicts = agent.parse_dirs({"RemoteDirs": [{"name": "n", "path": tmp}, {"name": "gone", "path": "/no/such"}]})
        self.assertEqual(dicts, {"n": tmp})

    def test_check_op(self):
        good = {"id": secrets.token_hex(16), "terminal": secrets.token_hex(16), "at": time.time()}
        self.assertEqual(agent.check_op(good)[0], good["id"])
        with self.assertRaises(agent.OpError):
            agent.check_op({"id": "XYZ", "at": time.time()})
        with self.assertRaises(agent.OpError):
            agent.check_op({"id": secrets.token_hex(16), "at": time.time() - 500})
        with self.assertRaises(agent.OpError):
            agent.check_op({"id": secrets.token_hex(16), "at": "not-a-number"})
        # project operations carry no terminal
        self.assertEqual(agent.check_op({"id": secrets.token_hex(8), "at": time.time()},
                                        need_terminal=False)[1], "")

    def test_a_nan_stamp_is_not_a_fresh_operation(self):
        with self.assertRaises(agent.OpError):
            agent.check_op({"id": secrets.token_hex(16), "at": float("nan")}, need_terminal=False)

    def test_a_failed_handoff_does_not_burn_a_round(self):
        path = os.path.join(tempfile.mkdtemp(), "chains.json")
        chains = agent.Chains(path)
        key = secrets.token_hex(16)
        chains.items = [{"id": key, "from": "a" * 32, "from_tool": "claude", "from_title": "one",
                         "to": "b" * 32, "to_tool": "codex", "to_title": "two", "text": "接着",
                         "left": 3, "rounds": 3, "runs": 0, "last_at": 0, "last_ok": False, "last_note": ""}]
        chains.seen[key] = {"updated": 1, "armed": None}
        chains.done(key, False, "这段对话没有在手机打开的终端里运行", time.time())
        self.assertEqual(chains.items[0]["left"], 3)
        self.assertEqual(chains.items[0]["runs"], 1)
        chains.items[0]["left"] = 1
        chains.done(key, True, "", time.time())
        self.assertNotIn(key, chains.seen)      # an exhausted rule leaves nothing behind

    def test_rules_saved_without_their_fields_are_ignored(self):
        folder = tempfile.mkdtemp()
        with open(os.path.join(folder, "chains.json"), "w", encoding="utf-8") as stream:
            json.dump([{"id": secrets.token_hex(16)}, 3], stream)
        self.assertEqual(agent.Chains(os.path.join(folder, "chains.json")).items, [])
        with open(os.path.join(folder, "schedules.json"), "w", encoding="utf-8") as stream:
            json.dump([{"id": secrets.token_hex(16), "time": "ab"}], stream)
        self.assertEqual(agent.Schedules(os.path.join(folder, "schedules.json")).items, [])

    def test_an_upload_never_replaces_a_file_created_in_between(self):
        folder = tempfile.mkdtemp()
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            tmp = ".remoteai-upload-test.tmp"
            with open(os.path.join(folder, tmp), "wb") as stream:
                stream.write(b"fresh")
            with mock.patch.object(agent.os, "link", side_effect=OSError(errno.EXDEV, "no hard links")):
                agent.publish_upload(tmp, "name.txt", fd)
                with open(os.path.join(folder, tmp), "wb") as stream:
                    stream.write(b"second")
                with self.assertRaises(agent.OpError):
                    agent.publish_upload(tmp, "name.txt", fd)
            with open(os.path.join(folder, "name.txt"), "rb") as stream:
                self.assertEqual(stream.read(), b"fresh")
        finally:
            os.close(fd)

    def test_a_sweep_is_marked_under_the_lock_and_taken_once(self):
        live = agent.Live.__new__(agent.Live)
        live.swept, live.needs_sweep = False, False
        live.closing_at, live.closed, live.fd = time.time() - 4, False, -1
        with mock.patch.object(agent.Live, "kill_leftovers") as swept:
            live.escalate()
            self.assertEqual(swept.call_count, 0)   # the sweep belongs outside the state lock
        self.assertTrue(live.take_sweep())
        self.assertFalse(live.take_sweep())

    def test_a_pid_that_was_reused_is_not_killed(self):
        with mock.patch.object(agent.os, "kill") as killed:
            agent.kill_if_started(os.getpid(), "0")     # a number that is somebody else's now
            self.assertEqual(killed.call_count, 0)
            agent.kill_if_started(os.getpid(), agent.started_at(os.getpid()))
            self.assertEqual(killed.call_count, 1)

    def test_process_identity_uses_starttime_not_virtual_memory_size(self):
        # Fields 1..23: pid, comm, state ... starttime, vsize. Include ')' in comm.
        original = "4242 (fixture ) process) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 111 4096"
        with mock.patch("builtins.open", mock.mock_open(read_data=original)):
            self.assertEqual(agent.started_at(4242), "111")
        for stat, should_kill in ((original.replace("111 4096", "222 4096"), False),
                                  (original.replace("111 4096", "111 8192"), True)):
            with self.subTest(stat=stat), mock.patch("builtins.open", mock.mock_open(read_data=stat)), \
                    mock.patch.object(agent.os, "kill") as killed:
                agent.kill_if_started(4242, "111")
                self.assertEqual(killed.called, should_kill)

    def test_descendant_sweep_records_starttime(self):
        live = agent.Live.__new__(agent.Live)
        live.pid, live.tty = 4241, None
        stat = "4242 (child) S 4241 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 111 4096"
        with mock.patch.object(agent.glob, "glob", return_value=["/proc/4242/stat"]), \
                mock.patch("builtins.open", mock.mock_open(read_data=stat)), \
                mock.patch.object(agent.os, "kill") as killed:
            live.kill_leftovers()
            killed.assert_called_once_with(4242, agent.signal.SIGKILL)

    def test_chat_sweep_is_initialized_and_deferred(self):
        # The external CLI is not started; use the real Chat constructor and lifecycle.
        with mock.patch.object(agent.Chat, "start", create=True):
            chat = agent.Chat("c" * 32, "p", "/tmp", "claude", "unused", lambda: None, "", False, "full", fake_policy())
        agent.seal(chat)
        self.assertFalse(chat.take_sweep())
        chat.closing_at = time.time() - 4
        with mock.patch.object(agent.Chat, "kill_leftovers") as killed:
            chat.escalate()
            killed.assert_not_called()
        self.assertTrue(chat.take_sweep())
        self.assertFalse(chat.take_sweep())

    def test_a_noisy_terminal_drops_its_oldest_pending_text(self):
        live = agent.Live.__new__(agent.Live)
        live.lock, live.pending, live.pending_bytes = threading.Lock(), [], 0
        for _ in range(40):
            live.add_pending("字" * 100000)
        self.assertLessEqual(live.pending_bytes, agent.PENDING_BYTES + 100000)
        self.assertLess(len(live.pending), 40)

    def test_osc_7501_status_and_probe_on_live_pending(self):
        live = agent.Live.__new__(agent.Live)
        live.lock, live.pending, live.pending_bytes = threading.Lock(), [], 0
        written = []
        live.write = written.append
        live.add_pending("\x1b]7501;?\x07")
        self.assertEqual(written, [agent.OSC7501_QUERY_REPLY])
        live.add_pending("\x1b]7501;state=working\x1b\\")
        self.assertEqual(live.status, "busy")
        live.add_pending("\x1b]7501;state=blocked:kind=permission:msg=QWxsb3cgcm0=\x07")
        self.assertEqual(live.status, "confirm")
        self.assertEqual(live.osc_status.ask, "Allow rm")
        live.add_pending("\x1b]7501;state=done\x07")
        self.assertEqual(live.status, "idle")

    def test_osc_title_and_status_adjudicator_on_live(self):
        live = agent.Live.__new__(agent.Live)
        live.lock, live.pending, live.pending_bytes, live.tool = threading.Lock(), [], 0, "gemini"
        live.add_pending("\x1b]0;\u2726 Gemini CLI\x07")
        self.assertEqual(live.status, "busy")
        live.add_pending("\x1b]2;\u270b Gemini CLI\x1b\\")
        self.assertEqual(live.status, "confirm")
        live.add_pending("\x1b]0;\u25c7 Gemini CLI\x07")
        self.assertEqual(live.status, "idle")
        # Hook overrides title; stale decay triggers after 30m silence
        adj = agent.StatusAdjudicator("agy")
        adj.observe_hook("busy", 1000)
        adj.observe_osc7501("confirm", "Run rm", 1500)
        res = adj.resolve(1500)
        self.assertEqual((res["status"], res["source"], res["stale"]), ("confirm", "osc7501", False))
        self.assertTrue(adj.resolve(1500 + agent.STATUS_STALE_AFTER_MS + 1)["stale"])

    def test_a_reply_that_is_not_an_object_is_nothing(self):
        self.assertEqual(agent.reply_object(b"[]"), {})
        self.assertEqual(agent.reply_object(b"null"), {})
        self.assertEqual(agent.reply_object(b"not json"), {})
        self.assertEqual(agent.reply_object(b'{"token": "abc"}'), {"token": "abc"})
        self.assertEqual(agent.operations(b'{"operations": [{"id": "a"}, 3]}'), [{"id": "a"}])

    def test_login_ignores_a_reply_that_is_not_an_object(self):
        agent_ = agent.Agent.__new__(agent.Agent)
        agent_.server = "http://127.0.0.1:8722"
        agent_.password = "x"
        agent_.http = type("FakeHttp", (), {"post": lambda self, url, payload: (200, b"[]")})()
        agent_.next_login, agent_.unreachable, agent_.warned_plain, agent_.token = 0.0, False, True, ""
        self.assertFalse(agent_.login())

    def test_a_lost_token_can_log_in_at_once(self):
        agent_ = agent.Agent.__new__(agent.Agent)
        agent_.token, agent_.next_login = "t" * 40, time.time() + 60
        agent_.lost_token()
        self.assertEqual(agent_.token, "")
        self.assertLessEqual(agent_.next_login, time.time())

    def test_a_broken_tool_store_does_not_hide_the_other_conversations(self):
        sessions = agent.Sessions()
        entry = {"id": "a" * 32, "tool": "claude", "dir": "", "folder": "/tmp", "kind": "终端",
                 "title": "one", "updated": int(time.time() * 1000), "live": False, "pinned": False}
        sessions._claude = lambda dirs, terminals, offers: [dict(entry)]
        sessions._claude_folders = lambda dirs, offers: None
        sessions._codex = lambda dirs, terminals, offers: []
        sessions._opencode = lambda dirs, terminals: []
        sessions._qoder = lambda dirs, terminals: (_ for _ in ()).throw(AttributeError("bad store"))
        sessions._pi = lambda dirs, terminals: []
        sessions._cline = lambda dirs, terminals: []
        self.assertEqual([s["id"] for s in sessions.scan({}, [])], [entry["id"]])
        self.assertEqual(sessions.version, 1)

    def test_a_scan_with_nothing_to_look_at_still_wakes_the_waiters(self):
        agent_ = agent.Agent.__new__(agent.Agent)
        agent_.scan_want, agent_.scan_done = ({}, []), 0
        agent_.scanned, agent_.sessions = threading.Condition(), agent.Sessions()
        agent_.scan_once()
        self.assertEqual(agent_.scan_done, 1)

    def test_the_terminal_still_works_when_the_pts_cannot_be_named(self):
        with tempfile.NamedTemporaryFile() as stream:
            self.assertIsNone(agent.pts_device(stream.fileno()))

    def test_private_address_reads_ipv6_literals(self):
        self.assertTrue(agent.private_address("http://[::1]:8722"))
        self.assertTrue(agent.private_address("http://[fc00::1]:8722"))
        self.assertTrue(agent.private_address("http://[fe80::1]:8722"))
        self.assertFalse(agent.private_address("http://[2001:4860:4860::8888]:8722"))

    def test_seal_chunks(self):
        live = agent.Live.__new__(agent.Live)     # no process: only the buffer parts
        live.id = "t" * 32
        live.lock = __import__("threading").Lock()
        live.pending, live.output, live.seq, live.out_bytes = [], [], 0, 0
        live.pending.append("字" * 20000)          # 20000 chars -> a 12000 and a 8000 piece
        agent.seal(live)
        self.assertEqual([len(c["data"]) for c in live.output], [12000, 8000])
        self.assertEqual([c["seq"] for c in live.output], [1, 2])
        self.assertEqual("".join(c["data"] for c in live.output), "字" * 20000)
        self.assertEqual(live.pending, [])

    def test_dispose_waits_for_inflight_read(self):
        import codecs
        import threading
        from unittest import mock

        reading, release, attempted = threading.Event(), threading.Event(), threading.Event()
        acquired = []
        lock = threading.Lock()

        class ObservedLock:
            def __enter__(self):
                if threading.current_thread().name == "dispose-check":
                    immediate = lock.acquire(False)
                    acquired.append(immediate)
                    attempted.set()
                    if immediate:
                        return self
                lock.acquire()
                return self

            def __exit__(self, *args):
                lock.release()

        live = agent.Live.__new__(agent.Live)
        live.fd, other = os.pipe()
        live.lock, live.stopping, live.drained = ObservedLock(), False, False
        live.pending, live.decoder, live.wake = [], codecs.getincrementaldecoder("utf-8")(), lambda: None

        def read(fd, size):
            reading.set()
            if not release.wait(5):
                raise OSError("read test timed out")
            return b""

        reader = threading.Thread(target=live._read)
        disposer = threading.Thread(target=live.dispose, name="dispose-check")
        try:
            with mock.patch.object(agent.select, "select", return_value=([live.fd], [], [])), \
                    mock.patch.object(agent.os, "read", side_effect=read):
                reader.start()
                try:
                    self.assertTrue(reading.wait(3), "reader reached the descriptor")
                    disposer.start()
                    self.assertTrue(attempted.wait(3), "dispose attempted the same lock")
                    self.assertEqual(acquired, [False], "dispose must not recycle a descriptor being read")
                finally:
                    release.set()
                    reader.join(5)
                    if disposer.ident is not None:
                        disposer.join(5)
            self.assertFalse(reader.is_alive() or disposer.is_alive())
            self.assertTrue(live.drained and live.stopping)
            self.assertEqual(live.fd, -1)
        finally:
            live.dispose()
            os.close(other)

    def test_qoder_read_mode(self):
        self.assertEqual(agent.tool_argv("qoder", "qoder", "", False, "read", False),
                         ["qoder", "--permission-mode", "plan"])

    def test_output_batch_limits(self):
        import threading
        def fake(data, count):
            live = agent.Live.__new__(agent.Live)
            live.id = "t" * 32
            live.lock = threading.Lock()
            live.pending = []
            live.output = [{"terminal": live.id, "seq": n, "data": data} for n in range(1, count + 1)]
            live.seq = count
            return live
        # many small pieces: the piece count is what stops the batch — 30 per terminal,
        # as the Windows agent also only seals 30 of each into one report
        lives = [fake("x" * 100, 40) for _ in range(6)]
        batch = agent.output_batch(lives)
        self.assertEqual(len(batch), agent.BATCH_CHUNKS)
        # few huge pieces: the encoded bytes are what stop it
        batch = agent.output_batch([fake("x" * 400000, 3)])
        self.assertLess(len(batch), 3)
        self.assertLessEqual(sum(len(json.dumps(c, ensure_ascii=False).encode()) for c in batch),
                             agent.BATCH_BYTES)

    def test_projects_change(self):
        import threading
        root = tempfile.mkdtemp()
        data = tempfile.mkdtemp()
        projects = agent.Projects(data)
        cfg = {"RemoteDirs": ["固定=" + root]}
        terminals = {}

        def live_for(name):                       # as start_terminal makes it: name and folder
            t = agent.Live.__new__(agent.Live)
            t.project, t.dir, t.closed = name, root + "/" + name, True
            return t

        terminals["a"] = live_for("手机")
        os.makedirs(root + "/手机")
        projects.change({"path": root + "/手机", "name": "手机"}, "project_add", cfg, terminals)
        self.assertEqual([i["name"] for i in projects.own], ["手机"])
        # a running terminal blocks removal
        terminals["a"].closed = False
        with self.assertRaises(agent.OpError):
            projects.change({"name": "手机"}, "project_remove", cfg, terminals)
        terminals["a"].closed = True
        projects.change({"name": "手机", "to": "改名"}, "project_rename", cfg, terminals)
        self.assertEqual(projects.own[0]["name"], "改名")
        # the terminal follows the rename, so removal is still held back while it runs
        self.assertEqual(terminals["a"].project, "改名")
        terminals["a"].closed = False
        with self.assertRaises(agent.OpError):
            projects.change({"name": "改名"}, "project_remove", cfg, terminals)
        terminals["a"].closed = True
        # a fixed project cannot be touched from the phone
        with self.assertRaises(agent.OpError):
            projects.change({"name": "固定"}, "project_remove", cfg, terminals)
        # create makes the folder; a second folder with the same basename gets a numbered name
        os.makedirs(root + "/子")
        projects.change({"path": root + "/新建", "create": True}, "project_add", cfg, terminals)
        projects.change({"path": root + "/子/新建", "create": True}, "project_add", cfg, terminals)
        self.assertTrue(os.path.isdir(root + "/新建"))
        self.assertEqual([i["name"] for i in projects.own], ["改名", "新建", "新建 2"])
        projects.change({"name": "新建 2"}, "project_remove", cfg, terminals)
        # persistence across a fresh instance
        again = agent.Projects(data)
        self.assertEqual([i["name"] for i in again.own], ["改名", "新建"])

    def test_files(self):
        root = tempfile.mkdtemp()
        outside = tempfile.mkdtemp()
        os.makedirs(root + "/子/深")
        with open(root + "/子/文件.bin", "wb") as stream:
            stream.write(b"x" * (agent.FILE_PIECE + 10))
        with open(root + "/.hidden", "w") as stream:
            stream.write("h")
        with open(outside + "/secret", "w") as stream:
            stream.write("s")
        os.symlink(outside, root + "/link")
        os.symlink(outside + "/secret", root + "/子/leak")
        os.mkfifo(root + "/pipe")
        listed = agent.files(root, "", "file_list", 0)
        names = {e["name"]: e for e in listed["entries"]}
        self.assertEqual(listed["path"], "")
        self.assertEqual(set(names), {"子", ".hidden", "link", "pipe"})
        self.assertTrue(names["子"]["dir"] and names[".hidden"]["hidden"] and not names["子"]["hidden"])
        inner = agent.files(root, "子/", "file_list", 0)
        self.assertEqual(inner["path"], "子")
        self.assertEqual({e["name"]: e["size"] for e in inner["entries"]}["文件.bin"], agent.FILE_PIECE + 10)
        # a file comes in pieces; the second piece ends it
        first = agent.files(root, "子/文件.bin", "file_read", 0)
        self.assertEqual((len(base64.b64decode(first["data"])), first["end"], first["size"]),
                         (agent.FILE_PIECE, False, agent.FILE_PIECE + 10))
        rest = agent.files(root, "子/文件.bin", "file_read", agent.FILE_PIECE)
        self.assertEqual((base64.b64decode(rest["data"]), rest["end"]), (b"x" * 10, True))
        # nothing outside the project, by name or through a link; no pipe that would hold the agent
        for path, action in (("../x", "file_list"), ("子/../../x", "file_read"), ("link", "file_list"),
                             ("link/secret", "file_read"), ("子/leak", "file_read"), ("pipe", "file_read"),
                             ("子", "file_read"), ("子/文件.bin", "file_list"), ("没有", "file_read")):
            with self.assertRaises(agent.OpError, msg=path):
                agent.files(root, path, action, 0)
        with self.assertRaises(agent.OpError):
            agent.files(root, ".hidden", "file_read", 5)
        # a file named without its folder, as answers name them, is found by that name: nearest first, no links followed
        os.makedirs(root + "/另/子")
        with open(root + "/另/子/文件.bin", "w") as stream:
            stream.write("x")
        os.makedirs(root + "/node_modules/子")
        with open(root + "/node_modules/子/文件.bin", "w") as stream:
            stream.write("x")
        self.assertEqual(agent.find_file(root, "文件.bin"), {"found": ["子/文件.bin", "另/子/文件.bin"], "more": False})
        self.assertEqual(agent.find_file(root, "另\\子\\文件.BIN")["found"], ["另/子/文件.bin"])
        self.assertEqual(agent.find_file(root, "secret")["found"], [])
        # a link that never resolves is no file to name, and does not stop the walk of the others
        os.symlink(root + "/loop", root + "/loop")
        self.assertEqual(agent.find_file(root, "文件.bin")["found"], ["子/文件.bin", "另/子/文件.bin"])
        self.assertEqual(agent.find_file(root, "loop")["found"], [])
        for given in ("", "../x", "a//b"):
            with self.assertRaises(agent.OpError, msg=given):
                agent.find_file(root, given)

    def test_tool_argv(self):
        sid = "11111111-2222-3333-4444-555555555555"
        self.assertEqual(agent.tool_argv("claude", "/b/claude", sid, False, "", True), ["/b/claude", "--session-id", sid])
        self.assertEqual(agent.tool_argv("claude", "/b/claude", sid, False, "read", False),
                         ["/b/claude", "--resume", sid, "--permission-mode", "plan"])
        self.assertEqual(agent.tool_argv("claude", "/b/claude", "", True, "edit", False),
                         ["/b/claude", "--resume", "--permission-mode", "acceptEdits"])
        self.assertEqual(agent.tool_argv("codex", "/b/codex", sid, False, "", False), ["/b/codex", "resume", sid])
        self.assertEqual(agent.tool_argv("codex", "/b/codex", "", False, "read", False), ["/b/codex", "-s", "read-only"])
        self.assertEqual(agent.tool_argv("opencode", "/b/opencode", "ses_abc123", False, "", False),
                         ["/b/opencode", "--session", "ses_abc123"])
        self.assertEqual(agent.tool_argv("opencode", "/b/opencode", "", True, "edit", False),
                         ["/b/opencode", "--continue", "--auto"])
        self.assertEqual(agent.tool_argv("opencode", "/b/opencode", "", False, "read", False), ["/b/opencode"])
        self.assertEqual(agent.tool_argv("qoder", "/b/qoder", sid, False, "", True), ["/b/qoder", "--session-id", sid])
        self.assertEqual(agent.tool_argv("qoder", "/b/qoder", sid, False, "read", False),
                         ["/b/qoder", "--resume", sid, "--permission-mode", "plan"])
        self.assertEqual(agent.tool_argv("qoder", "/b/qoder", "", True, "edit", False),
                         ["/b/qoder", "--continue", "--permission-mode", "accept_edits"])
        self.assertEqual(agent.tool_argv("cline", "/b/cline", "1792116013202_ffehs", False, "", False),
                         ["/b/cline", "--id", "1792116013202_ffehs"])
        self.assertEqual(agent.tool_argv("cline", "/b/cline", "", False, "read", False), ["/b/cline", "--plan"])
        self.assertEqual(agent.tool_argv("cline", "/b/cline", "", False, "", False), ["/b/cline"])
        self.assertEqual(agent.tool_argv("pi", "/b/pi", sid, False, "", True), ["/b/pi", "--session-id", sid])
        self.assertEqual(agent.tool_argv("pi", "/b/pi", sid, False, "", False), ["/b/pi", "--session", sid])
        self.assertEqual(agent.tool_argv("pi", "/b/pi", "", True, "", False), ["/b/pi", "--continue"])
        self.assertEqual(agent.tool_argv("pi", "/b/pi", "", False, "", False), ["/b/pi"])
        self.assertTrue(agent.session_id_ok("pi", sid))
        self.assertTrue(agent.session_id_ok("opencode", "ses_ebd8614d0ffe4Z18FfuXFMXIFJ"))
        self.assertTrue(agent.session_id_ok("qoder", sid))
        self.assertTrue(agent.session_id_ok("cline", "1792116013202_ffehs"))
        self.assertFalse(agent.session_id_ok("cline", sid))
        self.assertFalse(agent.session_id_ok("opencode", sid))
        self.assertTrue(agent.session_id_ok("claude", sid))

    def test_sessions(self):
        home = tempfile.mkdtemp()
        project = tempfile.mkdtemp() + "/我的 项目"
        os.makedirs(project)
        saved = os.path.join(home, ".claude", "projects", re.sub("[^a-zA-Z0-9]", "-", project))
        os.makedirs(saved)
        named, asked, empty, codex, helper = (str(uuid.uuid4()) for _ in range(5))
        with open(os.path.join(saved, named + ".jsonl"), "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "user", "message": {"role": "user", "content": "第一句"}}) + "\n")
            stream.write(json.dumps({"type": "ai-title", "aiTitle": "修好 登录", "sessionId": named}) + "\n")
        with open(os.path.join(saved, asked + ".jsonl"), "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "user", "isMeta": True, "message": {"role": "user", "content": "meta"}}) + "\n")
            stream.write(json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "帮我看看"}]}}) + "\n")
        with open(os.path.join(saved, empty + ".jsonl"), "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "mode", "mode": "x"}) + "\n")
        with open(os.path.join(saved, "not-a-conversation.jsonl"), "w") as stream:
            stream.write("{}\n")
        rollouts = os.path.join(home, ".codex", "sessions", "2026", "10", "09")
        os.makedirs(rollouts)
        with open(os.path.join(rollouts, "rollout-2026-10-09T10-00-00-%s.jsonl" % codex), "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "session_meta", "payload": {"id": codex, "cwd": project}}) + "\n")
        with open(os.path.join(rollouts, "rollout-2026-10-09T10-00-01-%s.jsonl" % helper), "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "session_meta", "payload": {"id": helper, "cwd": project, "parent_thread_id": codex}}) + "\n")
        with open(os.path.join(home, ".codex", "session_index.jsonl"), "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"id": codex, "thread_name": "部署脚本"}) + "\n")
        sessions = agent.Sessions()
        sessions.home = home
        before = os.environ.pop("CODEX_HOME", None)
        try:
            found = {s["id"]: s for s in sessions.scan({"项目": project, "别的": "/no/such"}, [])}
        finally:
            if before is not None:
                os.environ["CODEX_HOME"] = before
        self.assertEqual(set(found), {named, asked, codex})
        self.assertEqual((found[named]["title"], found[named]["tool"], found[named]["dir"], found[named]["live"]),
                         ("修好 登录", "claude", "项目", False))
        self.assertEqual(found[asked]["title"], "帮我看看")
        self.assertEqual((found[codex]["title"], found[codex]["tool"]), ("部署脚本", "codex"))
        self.assertIsNotNone(sessions.known(named, "claude", "项目"))
        self.assertIsNone(sessions.known(named, "codex", "项目"))

        # what was said, for the phone to look at before it does anything to the program
        with open(os.path.join(saved, named + ".jsonl"), "a", encoding="utf-8") as stream:
            for row in (
                {"type": "user", "message": {"role": "user", "content": "<system-reminder>不给人看</system-reminder>"}},
                {"type": "user", "isSidechain": True, "message": {"role": "user", "content": "子任务"}},
                {"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "text", "text": "我先看看登录的代码。"},
                    {"type": "tool_use", "name": "Bash", "input": {"command": "grep -rn login src"}}]}},
                {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "很长的输出"}]}},
                {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "长" * 3000}]}},
            ):
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        dirs = {"项目": project}
        got = sessions.read(named, "claude", "项目", dirs)
        self.assertEqual(got["title"], "修好 登录")
        self.assertEqual([(m["role"], m["text"][:14]) for m in got["messages"]], [
            ("user", "第一句"), ("assistant", "我先看看登录的代码。"), ("tool", "Bash：grep -rn "), ("assistant", "长" * 14)])
        self.assertEqual(len(got["messages"][-1]["text"]), agent.SAID_CHARS)
        self.assertFalse(got["more"])
        # A conversation at work is mostly things done. What was said between them is given all the same: the forty
        # are counted of what was said; of a long run of things done the last thirty, with how many came before.
        # What a tool gave back is long, and is passed over unread (here it is not even whole JSON).
        busy = os.path.join(home, "busy.jsonl")
        says = lambda text: json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}, ensure_ascii=False)
        does = lambda n: json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "step %d" % n}}]}})
        back = '{"type":"user","message":{"role":"user","content":[{"tool_use_id":"t","type":"tool_result","content":"' + "x" * 9000
        lines = [json.dumps({"type": "user", "message": {"role": "user", "content": "开始吧"}}, ensure_ascii=False), says("先看看现状。")]
        for n in range(1, 46):
            lines += [does(n), back]
        lines.append(says("找到原因了。"))
        for n in range(46, 51):
            lines += [does(n), back]
        lines.append(says("改好了。"))
        with open(busy, "w", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
        work = agent.said(busy, "claude")
        shown = ["%s:%s" % (m["role"], m["text"]) for m in work["messages"]]
        self.assertEqual((len(shown), shown[:4], shown[32:34], shown[-1], work["more"]),
                         (40, ["user:开始吧", "assistant:先看看现状。", "tool:更早的 15 个操作", "tool:Bash：step 16"], ["tool:Bash：step 45", "assistant:找到原因了。"], "assistant:改好了。", True))
        self.assertEqual(agent.talk([], 40, 30), [])
        # What the tool said of its work between its steps (the summary Claude Code keeps of its thinking, where it
        # keeps one) is given; a step is told by what it is for, where the tool says so.
        silent = os.path.join(home, "silent.jsonl")
        part = lambda piece: json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [piece]}}, ensure_ascii=False)
        with open(silent, "w", encoding="utf-8") as stream:
            stream.write("\n".join([json.dumps({"type": "user", "message": {"role": "user", "content": "比一下两个版本"}}, ensure_ascii=False),
                                    part({"type": "thinking", "thinking": "", "signature": "x"}),
                                    part({"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "python compare.py", "description": "对比 4.0 和 2.0 的结果"}}),
                                    json.dumps({"type": "user", "message": {"role": "user", "content": [{"tool_use_id": "t1", "type": "tool_result", "content": "step 1 same\nstep 3 differs\n"}]}}),
                                    part({"type": "thinking", "thinking": "已对比：差别在第三步。"}),
                                    part({"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": "step3.R"}}),
                                    # what came back is long, and its row is not read: its first lines are taken all the same
                                    '{"type":"user","message":{"role":"user","content":[{"tool_use_id":"t2","type":"tool_result","content":[{"type":"text","text":"     1\\tlibrary(\\"dplyr\\")\\n     2\\t# \\u4e2d\\n' + "".join("     %d\\tx <- %d\\n" % (n, n) for n in range(3, 400)) + '"}]}]}}',
                                    part({"type": "thinking", "thinking": "想" * 700}),
                                    part({"type": "text", "text": "差别在第三步。"})]) + "\n")
        shown = ["%s:%s" % (m["role"], m["text"] if len(m["text"]) < 30 else len(m["text"])) for m in agent.said(silent, "claude")["messages"]]
        self.assertEqual(shown, ["user:比一下两个版本", "tool:Bash：对比 4.0 和 2.0 的结果", "thought:已对比：差别在第三步。", "tool:Read：step3.R", "thought:%d" % agent.SAID_NOTED, "assistant:差别在第三步。"])
        # a step as a terminal would show it: the command itself where it is told by what it is for, and the first lines of what came back
        steps = [m for m in agent.said(silent, "claude")["messages"] if m["role"] == "tool"]
        self.assertEqual((steps[0].get("detail"), steps[0].get("result")), ("python compare.py", "step 1 same\nstep 3 differs"))
        self.assertEqual((steps[1].get("detail"), steps[1].get("result")), (None, '     1\tlibrary("dplyr")\n     2\t# 中\n     3\tx <- 3\n     4\tx <- 4\n     5\tx <- 5\n     6\tx <- 6\n…'))
        self.assertEqual((agent.first("a\n" + "x" * 300 + "\nb"), agent.first(" \n\n"), agent.begins('{"type":"tool_result"}', 1)), ("a\n" + "x" * 200 + "…\nb", "", ""))
        # Codex's steps by what they were, as it notes them for its own window; the calls that only wrap them are passed over
        stepped = os.path.join(home, "stepped.jsonl")
        item = lambda **noted: json.dumps({"type": "event_msg", "payload": {"type": "item_completed", "item": noted}}, ensure_ascii=False)
        with open(stepped, "w", encoding="utf-8") as stream:
            stream.write("\n".join([json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "比一下"}]}}, ensure_ascii=False),
                                    json.dumps({"type": "response_item", "payload": {"type": "reasoning", "summary": [{"type": "summary_text", "text": "**对比两个版本**"}]}}, ensure_ascii=False),
                                    json.dumps({"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "input": "x"}}),
                                    item(type="CommandExecution", command=["sh", "-c", "Rscript compare.R"], parsed_cmd=[{"type": "unknown", "cmd": "Rscript compare.R"}]),
                                    item(type="CommandExecution", command=["cat", "a.R"], parsed_cmd=[{"type": "read", "cmd": "cat a.R", "name": "a.R", "path": "/work/a.R"}]),
                                    item(type="CommandExecution", command=["git", "status"], parsed_cmd=[], aggregated_output="fatal: not a git repository\n", exit_code=128),
                                    item(type="FileChange", changes={"/work/a.R": {"type": "update"}, "/work/src/b.R": {"type": "add"}}),
                                    json.dumps({"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input", "arguments": "{}"}}),
                                    json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "差别在第三步。"}]}}, ensure_ascii=False)]) + "\n")
        self.assertEqual(["%s:%s" % (m["role"], m["text"]) for m in agent.said(stepped, "codex")["messages"]],
                         ["user:比一下", "thought:**对比两个版本**", "tool:运行：Rscript compare.R", "tool:读取：a.R", "tool:运行：git status", "tool:修改：a.R、b.R", "tool:request_user_input", "assistant:差别在第三步。"])
        self.assertEqual(agent.said(stepped, "codex")["messages"][4].get("result"), "（退出码 128）\nfatal: not a git repository")
        with open(os.path.join(rollouts, "rollout-2026-10-09T10-00-00-%s.jsonl" % codex), "a", encoding="utf-8") as stream:
            for payload in (
                {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "规则"}]},
                {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>x</environment_context>"},
                                                                 {"type": "input_text", "text": "部署一下"}]},
                {"type": "function_call", "name": "shell", "arguments": "{}"},
                {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "部署好了"}]},
            ):
                stream.write(json.dumps({"type": "response_item", "payload": payload}, ensure_ascii=False) + "\n")
        before = os.environ.pop("CODEX_HOME", None)
        try:
            got = sessions.read(codex, "codex", "项目", dirs)
        finally:
            if before is not None:
                os.environ["CODEX_HOME"] = before
        self.assertEqual([(m["role"], m["text"]) for m in got["messages"]],
                         [("user", "部署一下"), ("tool", "shell"), ("assistant", "部署好了")])
        for wrong in ((named, "codex", "项目"), (empty, "claude", "项目"), ("not-an-id", "claude", "项目"), (named, "claude", "别的")):
            with self.assertRaises(agent.OpError):
                sessions.read(*wrong, dirs)

    def test_opencode_sessions(self):
        home = tempfile.mkdtemp()
        project = tempfile.mkdtemp() + "/项目"
        os.makedirs(project)
        data = tempfile.mkdtemp()                      # stands in for XDG_DATA_HOME
        os.makedirs(os.path.join(data, "opencode"))
        con = sqlite3.connect(os.path.join(data, "opencode", "opencode.db"))
        con.execute("create table project (id text, worktree text)")
        con.execute("create table session_v2 (id text, project_id text, directory text, title text, "
                    "time_updated integer, time_archived text)")
        con.execute("create table session_message (id text, session_id text, type text, seq integer, data text)")
        con.execute("insert into project values ('p1', ?)", (project,))
        con.execute("insert into session_v2 values (?, 'p1', ?, '修登录', 1792107587487, null)", ("ses_" + "a" * 26, project))
        con.execute("insert into session_v2 values (?, 'p1', ?, '', 1792100000000, null)", ("ses_" + "b" * 26, project))
        con.execute("insert into session_v2 values (?, 'p1', ?, '归档的', 1792100000000, 'x')", ("ses_" + "c" * 26, project))
        con.executemany("insert into session_message values (?, ?, ?, ?, ?)", [
            ("m1", "ses_" + "a" * 26, "user", 1, json.dumps({"time": {"created": 1}, "text": "登录报错"})),
            ("m2", "ses_" + "a" * 26, "assistant", 2, json.dumps({"time": {"created": 2}, "content": [
                {"type": "reasoning", "text": "先想"}, {"type": "text", "text": "看一下登录代码"}]})),
        ])
        con.commit()
        con.close()
        sessions = agent.Sessions()
        sessions.home = home
        before = os.environ.get("XDG_DATA_HOME")
        os.environ["XDG_DATA_HOME"] = data
        try:
            found = {s["id"]: s for s in sessions.scan({"项目": project, "别的": "/no/such"}, [])}
            got = sessions.read("ses_" + "a" * 26, "opencode", "项目", {"项目": project})
        finally:
            if before is None:
                os.environ.pop("XDG_DATA_HOME", None)
            else:
                os.environ["XDG_DATA_HOME"] = before
        self.assertEqual(set(found), {"ses_" + "a" * 26, "ses_" + "b" * 26})       # the archived one is out
        self.assertEqual((found["ses_" + "a" * 26]["title"], found["ses_" + "a" * 26]["tool"],
                          found["ses_" + "a" * 26]["dir"], found["ses_" + "a" * 26]["live"]),
                         ("修登录", "opencode", "项目", False))
        self.assertTrue(found["ses_" + "b" * 26]["title"].startswith("Opencode 对话 "))
        self.assertEqual(got["title"], "修登录")
        self.assertEqual([(m["role"], m["text"]) for m in got["messages"]],
                         [("user", "登录报错"), ("assistant", "看一下登录代码")])

    def test_qoder_sessions(self):
        home = tempfile.mkdtemp()
        project = tempfile.mkdtemp() + "/项目"
        os.makedirs(project)
        saved = os.path.join(home, ".qoder", "projects", re.sub("[^a-zA-Z0-9]", "-", project))
        os.makedirs(os.path.join(saved, "11111111-2222-3333-4444-555555555555"))
        os.makedirs(os.path.join(saved, "aaaaaaaa-0000-0000-0000-000000000001"))
        with open(os.path.join(saved, "aaaaaaaa-0000-0000-0000-000000000001.jsonl"), "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "workspace-directories", "sessionId":
                                     "aaaaaaaa-0000-0000-0000-000000000001", "directories": [project]}) + "\n")
            stream.write(json.dumps({"type": "user", "message": {"role": "user", "content": [
                {"type": "text", "text": "第一行\n第二行"}]}}) + "\n")
            stream.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "想"},
                {"type": "text", "text": "部署好了"},
                {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}}) + "\n")
        with open(os.path.join(saved, "11111111-2222-3333-4444-555555555555", "state.json"), "w",
                  encoding="utf-8") as stream:
            json.dump({"sessionId": "11111111-2222-3333-4444-555555555555", "updatedAt":
                       "2026-10-09T03:54:27.349Z", "data": {}, "items": {},
                       "workspaceDirectories": [project]}, stream)
        sessions = agent.Sessions()
        sessions.home = home
        found = {s["id"]: s for s in sessions.scan({"项目": project, "别的": "/no/such"}, [])}
        self.assertEqual(set(found), {"aaaaaaaa-0000-0000-0000-000000000001", "11111111-2222-3333-4444-555555555555"})
        self.assertEqual((found["aaaaaaaa-0000-0000-0000-000000000001"]["title"],
                          found["aaaaaaaa-0000-0000-0000-000000000001"]["tool"],
                          found["aaaaaaaa-0000-0000-0000-000000000001"]["dir"]),
                         ("第一行", "qoder", "项目"))
        self.assertTrue(found["11111111-2222-3333-4444-555555555555"]["title"].startswith("Qoder 对话 "))
        self.assertEqual(found["11111111-2222-3333-4444-555555555555"]["updated"],
                         agent.iso_ms("2026-10-09T03:54:27.349Z"))     # the store's own stamp, in UTC
        got = sessions.read("aaaaaaaa-0000-0000-0000-000000000001", "qoder", "项目", {"项目": project})
        self.assertEqual([(m["role"], m["text"]) for m in got["messages"]],
                         [("user", "第一行\n第二行"), ("thought", "想"), ("assistant", "部署好了"), ("tool", "Bash：ls")])

    def test_pi_slug(self):
        # the folder names as found on a machine that runs pi
        self.assertEqual(agent.pi_slug("/home/doro"), "--home-doro--")
        self.assertEqual(agent.pi_slug("/data/tmp/opencode"), "--data-tmp-opencode--")
        self.assertEqual(agent.pi_slug("/tmp"), "--tmp--")

    def test_pi_sessions(self):
        home = tempfile.mkdtemp()
        project = tempfile.mkdtemp() + "/项目"
        os.makedirs(project)
        session = "aaaaaaaa-0000-0000-8000-000000000001"     # a UUIDv7-shaped id no real pi of this machine holds
        # the folder is named the way pi names it: leading slash gone, only slashes and colons
        # become single dashes, wrapped in double dashes -- anything else, like 项目, stays put
        saved = os.path.join(home, ".pi", "agent", "sessions", agent.pi_slug(project))
        os.makedirs(saved)
        def row(what):
            return json.dumps(dict(what, timestamp="2026-10-24T03:04:05.000Z")) + "\n"
        with open(os.path.join(saved, "2026-10-24T03-04-05-000Z_%s.jsonl" % session), "w", encoding="utf-8") as stream:
            stream.write(row({"type": "session", "version": 3, "id": session, "cwd": project}))
            stream.write(row({"type": "message", "message": {"role": "user", "content": [
                {"type": "text", "text": "第一行\n第二行"}]}}))
            stream.write(row({"type": "message", "message": {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "想"},
                {"type": "text", "text": "部署好了"},
                {"type": "toolCall", "id": "c1", "name": "bash", "arguments": {"command": "ls"}}]}}))
            stream.write(row({"type": "message", "message": {"role": "toolResult", "toolCallId": "c1", "content": [
                {"type": "text", "text": "一个文件"}]}}))
            stream.write(row({"type": "message", "message": {"role": "system", "content": "pi 自己的话"}}))
        other = "bbbbbbbb-0000-0000-8000-000000000002"
        with open(os.path.join(saved, "2026-10-24T04-04-05-000Z_%s.jsonl" % other), "w", encoding="utf-8") as stream:
            stream.write(row({"type": "session", "version": 3, "id": other, "cwd": project}))
        sessions = agent.Sessions()
        sessions.home = home
        found = {s["id"]: s for s in sessions.scan({"项目": project}, [])}
        self.assertEqual(found[session]["tool"], "pi")
        self.assertEqual(found[session]["title"], "第一行")
        self.assertEqual(found[session]["dir"], "项目")
        self.assertTrue(found[other]["title"].startswith("Pi 对话 "))
        got = sessions.read(session, "pi", "项目", {"项目": project})
        self.assertEqual([(m["role"], m["text"]) for m in got["messages"]],
                         [("user", "第一行\n第二行"), ("thought", "想"), ("assistant", "部署好了"), ("tool", "bash：ls")])
        self.assertEqual(got["messages"][-1]["result"], "一个文件")

    def wait_pi_argv0(self, proc):
        """the stand-in pi is python execing sleep under the name pi; wait for that to show"""
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                with open("/proc/%d/cmdline" % proc.pid, "rb") as stream:
                    if stream.read().split(b"\0")[0] == b"pi":
                        return True
            except OSError:
                pass
            time.sleep(0.05)
        return False

    def test_pi_holds_named_conversation(self):
        # a pi that was told which conversation to take (`pi --session <id>`) holds exactly that
        # one, and never the newest of its folder; before this, a bare pi on the computer stole
        # the newest -- the phone's own fresh conversation -- and left it unusable to the phone
        home = tempfile.mkdtemp()
        project = tempfile.mkdtemp()
        saved = os.path.join(home, ".pi", "agent", "sessions", agent.pi_slug(project))
        os.makedirs(saved)
        named, latest = "cccccccc-0000-0000-8000-000000000001", "cccccccc-0000-0000-8000-000000000002"
        for at, session in enumerate((named, latest)):
            path = os.path.join(saved, "2026-10-24T03-04-05-00%dZ_%s.jsonl" % (at, session))
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(json.dumps({"type": "session", "version": 3, "id": session, "cwd": project}) + "\n")
            os.utime(path, (time.time() - 100 + at * 60,) * 2)
        proc = subprocess.Popen(["python3", "-c",
                                 "import os; os.execv('/usr/bin/python3', "
                                 "['pi', '-c', 'import time; time.sleep(600)', '--session', %r])" % named],
                                stdout=subprocess.DEVNULL)
        try:
            self.assertTrue(self.wait_pi_argv0(proc), "the stand-in pi did not start")
            sessions = agent.Sessions()
            sessions.home = home
            found = {s["id"]: s for s in sessions.scan({"p": project}, [])}
            self.assertTrue(found[named]["live"], "the pi naming a conversation holds it")
            self.assertFalse(found[latest]["live"], "the folder's newest is not the naming pi's conversation")
        finally:
            proc.kill()
            proc.wait()

    def test_pi_bare_takes_only_what_it_opened(self):
        # a bare pi (started without naming one) stands for a conversation of its folder only
        # where that was worked on after the pi itself started -- not for older kept ones
        home = tempfile.mkdtemp()
        project = tempfile.mkdtemp()
        saved = os.path.join(home, ".pi", "agent", "sessions", agent.pi_slug(project))
        os.makedirs(saved)
        old = "dddddddd-0000-0000-8000-000000000001"
        path = os.path.join(saved, "2026-10-24T03-04-05-000Z_%s.jsonl" % old)
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "session", "version": 3, "id": old, "cwd": project}) + "\n")
        os.utime(path, (time.time() - 1000,) * 2)
        proc = subprocess.Popen(["python3", "-c", "import os; os.execvp('sleep', ['pi', 'infinity'])"], cwd=project)
        try:
            self.assertTrue(self.wait_pi_argv0(proc), "the stand-in pi did not start")
            sessions = agent.Sessions()
            sessions.home = home
            found = {s["id"]: s for s in sessions.scan({"p": project}, [])}
            self.assertFalse(found[old]["live"], "a bare pi does not claim a conversation older than itself")
            fresh = "dddddddd-0000-0000-8000-000000000002"
            path = os.path.join(saved, "2026-10-24T03-04-06-000Z_%s.jsonl" % fresh)
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(json.dumps({"type": "session", "version": 3, "id": fresh, "cwd": project}) + "\n")
            found = {s["id"]: s for s in sessions.scan({"p": project}, [])}
            self.assertTrue(found[fresh]["live"], "the bare pi took up the newest conversation of its folder")
            self.assertFalse(found[old]["live"])
        finally:
            proc.kill()
            proc.wait()

    def test_cline_sessions(self):
        home = tempfile.mkdtemp()
        project = tempfile.mkdtemp() + "/项目"
        os.makedirs(project)
        data = tempfile.mkdtemp()                      # stands in for CLINE_HOME
        os.makedirs(os.path.join(data, "data", "db"))
        session = "1700000000000_fixture"        # an id no real cline of this machine holds
        search = sqlite3.connect(os.path.join(data, "data", "db", "session-search.db"))
        search.execute("create table session_search (session_id text, document_id text, ordinal integer, "
                       "role text, started_at text, workspace_root text, title text, content text)")
        search.executemany("insert into session_search values (?, ?, ?, ?, ?, ?, ?, ?)", [
            (session, "d1", 1, "session", "2026-10-16T02:00:13.210Z", project, "评估 CI 建构", ""),
            (session, "d2", 2, "user", "2026-10-16T02:00:13.210Z", project, "",
             'text\n<user_input mode="act">评估 CI 建构是否可以替代本地</user_input>'),
            (session, "d3", 3, "assistant", "2026-10-16T02:00:14.000Z", project, "",
             'text\n正在清点本地占用。\ntool_use\ncall_01\nrun_commands\npwd'),
            (session, "d4", 4, "user", "2026-10-16T02:00:15.000Z", project, "",
             "tool_result\ncall_01\n/home/doro"),
        ])
        search.commit()
        search.close()
        runs = sqlite3.connect(os.path.join(data, "data", "db", "sessions.db"))
        runs.execute("create table sessions (session_id text, source text, pid integer, started_at text, "
                     "ended_at text, exit_code integer, status text, status_lock integer, interactive integer, provider text)")
        runs.execute("insert into sessions values (?, 'cli', 999999999, ?, null, null, 'idle', 0, 1, 'cline')",
                     (session, "2026-10-16T02:00:13.210Z"))     # a pid no linux can have: dead, not reused
        runs.commit()
        runs.close()
        sessions = agent.Sessions()
        sessions.home = home
        before = os.environ.get("CLINE_HOME")
        os.environ["CLINE_HOME"] = data
        try:
            found = {s["id"]: s for s in sessions.scan({"项目": project, "别的": "/no/such"}, [])}
            got = sessions.read(session, "cline", "项目", {"项目": project})
        finally:
            if before is None:
                os.environ.pop("CLINE_HOME", None)
            else:
                os.environ["CLINE_HOME"] = before
        self.assertEqual(set(found), {session})
        self.assertEqual((found[session]["title"], found[session]["tool"], found[session]["dir"],
                          found[session]["live"]), ("评估 CI 建构", "cline", "项目", False))
        self.assertEqual(found[session]["updated"], agent.iso_ms("2026-10-16T02:00:15.000Z"))
        self.assertEqual(got["title"], "评估 CI 建构")
        self.assertEqual([(m["role"], m["text"]) for m in got["messages"]],
                         [("user", "评估 CI 建构是否可以替代本地"), ("assistant", "正在清点本地占用。")])

    def test_archive_settings_operation(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            pc = agent.Agent.__new__(agent.Agent)
            pc.completed, pc.reported = {}, set()
            pc.auto_archive = agent.auto_archive.AutoArchive(folder)
            pc.auto_approve = agent.auto_approve.AutoApprove(folder)
            pc.policy = SimpleNamespace(report=lambda: {})
            pc.limits = SimpleNamespace(automatic=True)
            changed = []
            pc.teams = SimpleNamespace(apply_archive_policy=lambda: changed.append(pc.auto_archive.days))
            for value, days in ((None, 1), ("0", 0), ("3", 3), ("7", 7), (None, 7)):
                op = dict(id=uuid.uuid4().hex, at=time.time(), action="settings_read")
                if value is not None:
                    op.update(action="settings_change", name="auto_archive", value=value)
                pc.execute(op, {"RemoteEnabled": True}, {})
                receipt = pc.completed[op["id"]]
                self.assertEqual(receipt["error"], "")
                self.assertEqual(receipt["result"]["auto_archive"], days)
                self.assertIs(type(receipt["result"]["auto_archive"]), int)
            self.assertEqual(changed, [0, 3, 7])
            self.assertTrue(pc.auto_approve.on)      # until the owner turns it off
            for value, error in ((False, ""), (True, ""), ("yes", "请选择是否自动同意")):
                op = dict(id=uuid.uuid4().hex, at=time.time(), action="settings_change", name="auto_approve", value=value)
                pc.execute(op, {"RemoteEnabled": True}, {})
                self.assertEqual(pc.completed[op["id"]]["error"], error)
                if not error:
                    self.assertIs(agent.auto_approve.AutoApprove(folder).on, value)
            kept = agent.auto_approve.AutoApprove(folder)
            self.assertTrue(kept.on)
            self.assertEqual([kept.allows(mode, kind) for mode, kind in (("", "command"), ("full", "tool"), ("edit", "command"),
                                                                        ("read", "tool"), ("full", "question"), ("full", "plan"))],
                             [True, True, False, False, False, False])

    def test_marks_retain_two_thousand_of_each_kind(self):
        with tempfile.TemporaryDirectory() as folder:
            marks = agent.Marks(folder)
            for kind in agent.MARKS:
                marks.kept[kind] = ["codex:" + str(i) for i in range(1999)]
                marks.set(kind, "codex", "1999", True)
            kept = agent.Marks(folder)
            for kind in agent.MARKS:
                self.assertEqual(len(kept.kept[kind]), 2000)
                self.assertTrue(kept.has(kind, "codex", "0") and kept.has(kind, "codex", "1999"))

    def test_marks_are_kept_by_tool_and_conversation(self):
        data = tempfile.mkdtemp()
        one = str(uuid.uuid4())
        marks = agent.Marks(data)
        self.assertFalse(marks.has("pinned", "claude", one))
        self.assertFalse(os.path.exists(os.path.join(data, "conversation-marks.json")))     # nothing is written until something is said
        self.assertTrue(marks.set("pinned", "claude", one, True))
        self.assertFalse(marks.set("pinned", "claude", one, True))                          # said again, nothing changes
        self.assertEqual((marks.has("pinned", "claude", one), marks.has("hidden", "claude", one), marks.has("pinned", "codex", one)), (True, False, False))
        marks.set("hidden", "codex", one, True)
        again = agent.Marks(data)                                                         # another start of the agent
        self.assertTrue(again.has("pinned", "claude", one) and again.has("hidden", "codex", one))
        self.assertEqual(os.stat(os.path.join(data, "conversation-marks.json")).st_mode & 0o777, 0o600)
        self.assertTrue(again.set("pinned", "claude", one, False))
        self.assertEqual((agent.Marks(data).has("pinned", "claude", one), agent.Marks(data).has("hidden", "codex", one)), (False, True))
        with self.assertRaises(agent.OpError):
            marks.set("starred", "claude", one, True)
        for n in range(agent.MAX_MARKS + 5):                                              # the ones marked longest ago give way
            again.set("hidden", "claude", "s%d" % n, True)
        full = agent.Marks(data)
        self.assertEqual((full.has("hidden", "claude", "s0"), full.has("hidden", "claude", "s%d" % (agent.MAX_MARKS + 4)), full.has("hidden", "codex", one)), (False, True, False))
        for broken in ("not json", "[1, 2]", '{"pinned": "claude:x", "hidden": [3, null, "claude:kept"]}'):
            with open(os.path.join(data, "conversation-marks.json"), "w", encoding="utf-8") as stream:
                stream.write(broken)
            read = agent.Marks(data)
            self.assertEqual((read.has("pinned", "claude", "x"), read.has("hidden", "claude", "kept")), (False, "kept" in broken), broken)
            self.assertTrue(read.set("pinned", "codex", one, True) and agent.Marks(data).has("pinned", "codex", one))

    def test_conversations_open_outside_every_project_and_marked_ones(self):
        home, data = tempfile.mkdtemp(), tempfile.mkdtemp()
        project = tempfile.mkdtemp() + "/项目"
        os.makedirs(project)
        apart, passing = "/srv/读书 笔记", "/tmp/rcli-scratch"        # folders that are no projects; the second is the system's own
        inside, outside, silent, scratch, codex_out, codex_idle, old = (str(uuid.uuid4()) for _ in range(7))

        def claude(folder, session, title, at, **said):
            saved = os.path.join(home, ".claude", "projects", re.sub("[^a-zA-Z0-9]", "-", folder))
            os.makedirs(saved, exist_ok=True)
            path = os.path.join(saved, session + ".jsonl")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(json.dumps(dict({"type": "user", "message": {"role": "user", "content": title}}, **said), ensure_ascii=False) + "\n" if title else "{}\n")
            os.utime(path, (at, at))

        claude(project, inside, "项目里的对话", 1000)
        claude(project, old, "更早的对话", 500)
        claude(apart, outside, "整理读书笔记", 2000)
        claude(apart, silent, "", 2000)                   # open, and nothing said in it yet
        claude(passing, scratch, "临时的", 2000)
        # folders with conversations that nothing has open: one used in a terminal, one that is gone since
        quiet, gone, edited = "/srv/old-notes", "/srv/removed", "/srv/edited"
        claude(quiet, str(uuid.uuid4()), "旧笔记", 1500, cwd=quiet, entrypoint="cli")
        claude(gone, str(uuid.uuid4()), "删掉的", 1800, cwd=gone, entrypoint="cli")
        rollouts = os.path.join(home, ".codex", "sessions", "2026", "10", "11")
        os.makedirs(rollouts)
        files = {}
        for session, folder in ((codex_out, apart + "/"), (codex_idle, apart)):
            files[session] = os.path.join(rollouts, "rollout-2026-10-11T10-00-00-%s.jsonl" % session)
            with open(files[session], "w", encoding="utf-8") as stream:
                stream.write(json.dumps({"type": "session_meta", "payload": {"id": session, "cwd": folder}}, ensure_ascii=False) + "\n")
        with open(os.path.join(rollouts, "rollout-2026-10-11T09-00-00-%s.jsonl" % uuid.uuid4()), "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "session_meta", "payload": {"cwd": edited, "originator": "codex_vscode"}}) + "\n")
        os.utime(stream.name, (1700, 1700))
        marks = agent.Marks(data)
        marks.set("pinned", "claude", old, True)
        marks.set("hidden", "claude", inside, True)
        sessions = agent.Sessions(marks)
        sessions.home = home
        # which conversations a program has open is read from /proc; here it is said
        open_claude = {outside: (apart, 4000001), silent: (apart, 4000002),
                       scratch: (passing, 4000003), inside: (project, 4000004)}
        sessions._claude_open = lambda terminals: {session: {"folder": folder, "pid": pid, "holders": [pid]}
                                                   for session, (folder, pid) in open_claude.items()}
        sessions._codex_open = lambda root: {files[codex_out]: [4000005]}
        sessions.exists = lambda folder: folder != gone
        before = os.environ.pop("CODEX_HOME", None)
        try:
            found = sessions.scan({"项目": project}, [])
            by = {s["id"]: s for s in found}
            # those a program has open elsewhere are listed without a project, with their folder; not one in which
            # nothing was said, not one in the system's folder for passing things, not one that nothing has open
            self.assertEqual(set(by), {inside, old, outside, codex_out})
            self.assertEqual([(by[s]["dir"], by[s]["folder"], by[s]["live"], by[s]["tool"]) for s in (outside, codex_out)],
                             [("", apart, True, "claude"), ("", apart, True, "codex")])
            self.assertEqual((by[inside]["dir"], by[inside]["folder"], by[inside]["live"]), ("项目", "", True))
            self.assertEqual([(by[s]["pinned"], by[s]["hidden"]) for s in (inside, old, outside)], [(False, True), (True, False), (False, False)])
            # the ones that are open and the pinned one come first, whatever their age
            self.assertEqual({s["id"] for s in found[:3]} | {found[3]["id"]}, set(by))
            self.assertTrue(all(s["live"] or s["pinned"] for s in found))
            # the folders that are no projects and have conversations are offered, to make projects of: the ones in
            # use first, each with by what it is used; not the system's folder, not one that is gone
            self.assertEqual([(c["path"], c["name"], c["live"], c["tools"], c["kinds"]) for c in sessions.candidates],
                             [(apart, "读书 笔记", True, "claude codex", ["终端"]), (edited, "edited", False, "codex", ["编辑器"]), (quiet, "old-notes", False, "claude", ["终端"])])
            self.assertEqual([c["updated"] for c in sessions.candidates[1:]], [1700000, 1500000])
            # every project is told with the tools and by what its folder is used; each conversation with by what it was started
            self.assertEqual(sessions.told([{"name": "项目", "path": project}, {"name": "空", "path": "/srv/empty"}]),
                             [{"name": "项目", "path": project, "tools": "claude", "kinds": ["终端"]}, {"name": "空", "path": "/srv/empty", "tools": "", "kinds": []}])
            self.assertEqual({entry["kind"] for entry in found}, {"终端"})
            # a page that follows a conversation is given it anew only when its file has changed
            first = sessions.read(outside, "claude", "", {"项目": project})
            self.assertEqual(sessions.read(outside, "claude", "", {"项目": project}, first["stamp"]), {"same": True, "stamp": first["stamp"], "title": "整理读书笔记", "status": ""})
            self.assertIn("messages", sessions.read(outside, "claude", "", {"项目": project}, "1.1"))
            # a saved conversation of a project is put away: Claude Code's into the trash with a note of where it lay,
            # Codex's by Codex's own archive; not one a program has open, not one that is unknown; its marks go with it
            before_data = os.environ.get("XDG_DATA_HOME")
            os.environ["XDG_DATA_HOME"] = os.path.join(home, "share")
            try:
                saved_file = os.path.join(home, ".claude", "projects", re.sub("[^a-zA-Z0-9]", "-", project), old + ".jsonl")
                os.makedirs(saved_file[:-6])
                self.assertTrue(marks.has("pinned", "claude", old))
                for wrong in ((inside, "claude"), (outside, "claude"), (str(uuid.uuid4()), "claude"), ("x", "claude")):
                    with self.assertRaises(agent.OpError):
                        sessions.delete(*wrong, {"项目": project}, [])
                sessions.delete(old, "claude", {"项目": project}, [])
                trashed = os.path.join(home, "share", "Trash")
                self.assertFalse(os.path.exists(saved_file) or os.path.exists(saved_file[:-6]))
                self.assertEqual(sorted(os.listdir(os.path.join(trashed, "files"))), sorted([old, old + ".jsonl"]))
                with open(os.path.join(trashed, "info", old + ".jsonl.trashinfo"), encoding="utf-8") as stream:
                    self.assertIn("Path=" + agent.quote(saved_file), stream.read())
                self.assertFalse(marks.has("pinned", "claude", old))
                self.assertNotIn(old, [s["id"] for s in sessions.found])
            finally:
                if before_data is None:
                    del os.environ["XDG_DATA_HOME"]
                else:
                    os.environ["XDG_DATA_HOME"] = before_data
            found = sessions.scan({"项目": project}, [])
            by = {s["id"]: s for s in found}
            # it is read where it is; one of a project is read by its project as before
            self.assertEqual(sessions.read(outside, "claude", "", {"项目": project})["messages"], [{"role": "user", "text": "整理读书笔记"}])
            self.assertEqual(sessions.read(codex_out, "codex", "", {"项目": project})["messages"], [])
            for wrong in ((inside, "claude", ""), (scratch, "claude", ""), (outside, "codex", "")):
                with self.assertRaises(agent.OpError):
                    sessions.read(*wrong, {"项目": project})
            # once its folder is a project it is one of that project's
            joined = {s["id"]: s for s in sessions.scan({"项目": project, "笔记": apart}, [])}
            self.assertEqual([(joined[s]["dir"], joined[s]["folder"]) for s in (outside, codex_out, codex_idle)], [("笔记", ""), ("笔记", ""), ("笔记", "")])
            self.assertEqual([c["path"] for c in sessions.candidates], [edited, quiet])
        finally:
            if before is not None:
                os.environ["CODEX_HOME"] = before
        for folder, said in ((apart, True), ("/", False), ("relative/x", False), ("/tmp", False), ("/var/tmp/x", False), ("/tmpfiles", True), ("", False), (None, False), ("/a\nb", False)):
            self.assertEqual(agent.elsewhere(folder), said, folder)

    def test_the_owners_work_in_numbers(self):
        import datetime
        home = tempfile.mkdtemp()
        claude, codex = os.path.join(home, "claude"), os.path.join(home, "codex")
        today = datetime.datetime.combine(datetime.date.today(), datetime.time())
        utc = lambda local: datetime.datetime.fromtimestamp(local.timestamp(), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        later = lambda start, seconds: utc(start + datetime.timedelta(seconds=seconds))
        row = lambda **fields: json.dumps(fields, separators=(",", ":"))
        # Claude Code: two prompts yesterday in one conversation. The first is answered after 4 s and worked on for
        # 90 s (a step and what it gave back belong to the turn); its answer is noted in two rows and counted once.
        a = today - datetime.timedelta(days=1) + datetime.timedelta(hours=9)
        usage = {"input_tokens": 100, "cache_creation_input_tokens": 30, "cache_read_input_tokens": 70, "output_tokens": 40}
        os.makedirs(os.path.join(claude, "projects", "-work-shop"))
        with open(os.path.join(claude, "projects", "-work-shop", "11111111-2222-3333-4444-555555555555.jsonl"), "w", encoding="utf-8") as stream:
            stream.write("\n".join([
                row(type="user", isSidechain=False, cwd="/work/shop", message={"role": "user", "content": "fix it"}, timestamp=utc(a)),
                row(type="assistant", isSidechain=False, message={"id": "msg_one", "role": "assistant", "content": [{"type": "text", "text": "looking"}], "usage": usage}, timestamp=later(a, 4)),
                row(type="assistant", isSidechain=False, message={"id": "msg_one", "role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}], "usage": usage}, timestamp=later(a, 5)),
                row(type="user", isSidechain=False, message={"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}, timestamp=later(a, 60)),
                row(type="assistant", isSidechain=False, message={"id": "msg_two", "role": "assistant", "content": [{"type": "text", "text": "done"}],
                                                                  "usage": {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 200, "output_tokens": 5}}, timestamp=later(a, 90)),
                row(type="user", isMeta=True, message={"role": "user", "content": "a note of its own"}, timestamp=later(a, 95)),
                row(type="user", isSidechain=True, message={"role": "user", "content": "a helper's"}, timestamp=later(a, 96)),
                row(type="user", isSidechain=False, message={"role": "user", "content": "and the tests"}, timestamp=later(a, 7200)),
                row(type="assistant", isSidechain=False, message={"id": "msg_three", "role": "assistant", "content": [{"type": "text", "text": "ok"}],
                                                                  "usage": {"input_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 2}}, timestamp=later(a, 7210)),
            ]) + "\n")
        # Codex: one turn today, 30 s long, first answered after 3 s, two requests with their tokens
        b = today + datetime.timedelta(hours=8)
        os.makedirs(os.path.join(codex, "sessions", "2026", "10", "13"))
        count = lambda given, cached, written: {"type": "token_count", "info": {"total_token_usage": {"input_tokens": 9000, "output_tokens": 900},
                                                "last_token_usage": {"input_tokens": given, "cached_input_tokens": cached, "output_tokens": written, "total_tokens": given + written}, "model_context_window": 1}}
        with open(os.path.join(codex, "sessions", "2026", "10", "13", "rollout-2026-10-13T08-00-00-66666666-7777-8888-9999-000000000000.jsonl"), "w", encoding="utf-8") as stream:
            stream.write("\n".join([
                row(timestamp=utc(b), type="session_meta", payload={"id": "66666666-7777-8888-9999-000000000000", "cwd": "/notes/thesis"}),
                row(timestamp=later(b, 1), type="event_msg", payload={"type": "task_started", "turn_id": "t", "started_at": 1}),
                row(timestamp=later(b, 4), type="response_item", payload={"type": "reasoning"}),
                row(timestamp=later(b, 9), type="event_msg", payload=count(1000, 600, 50)),
                row(timestamp=later(b, 20), type="event_msg", payload=count(2000, 1500, 70)),
                row(timestamp=later(b, 31), type="event_msg", payload={"type": "task_complete", "turn_id": "t", "started_at": 1, "duration_ms": 30000}),
            ]) + "\n")
        stats = agent.Stats(lambda: claude, lambda: codex)
        named = lambda folder: "web-shop" if folder.endswith("shop") else os.path.basename(folder)
        read = stats.read(7, named)
        days = read["days"]
        self.assertEqual((len(days), days[6]["date"], [d["prompts"] for d in days[:5]]), (7, datetime.date.today().isoformat(), [0] * 5))
        self.assertEqual({k: days[5][k] for k in ("prompts", "sessions", "active", "in", "out", "cached", "wait")},
                         {"prompts": 2, "sessions": 1, "active": 100, "in": 111, "out": 47, "cached": 300, "wait": 7.0})
        self.assertEqual({k: days[6][k] for k in ("prompts", "active", "in", "out", "cached", "wait")},
                         {"prompts": 1, "active": 30, "in": 900, "out": 120, "cached": 2100, "wait": 3.0})
        self.assertEqual({t["name"]: (t["prompts"], t["tokens"]) for t in read["tools"]}, {"claude": (2, 158), "codex": (1, 1020)})
        self.assertEqual([(x["name"], x["prompts"], x["active"]) for x in read["projects"]], [("web-shop", 2, 100), ("thesis", 1, 30)])
        self.assertEqual((read["hours"][9], read["hours"][11], read["hours"][8], sum(read["hours"])), (1, 1, 1, 3))
        self.assertEqual([d["prompts"] for d in stats.read(1, named)["days"]], [1])

    def test_the_work_records_stay_within_their_budget(self):
        import datetime
        home = tempfile.mkdtemp()
        claude, codex = os.path.join(home, "claude"), os.path.join(home, "codex")
        today = datetime.datetime.combine(datetime.date.today(), datetime.time())
        utc = lambda local: datetime.datetime.fromtimestamp(local.timestamp(), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        later = lambda start, seconds: utc(start + datetime.timedelta(seconds=seconds))
        row = lambda **fields: json.dumps(fields, separators=(",", ":"))
        at = today + datetime.timedelta(hours=9)
        os.makedirs(os.path.join(claude, "projects", "-work-shop"))
        # six conversations of the same day: the room the records may take is small, so the
        # oldest go before new ones are kept — and are read anew when they are asked for
        for number in range(6):
            name = "%08d-1111-2222-3333-444455556666" % number
            with open(os.path.join(claude, "projects", "-work-shop", name + ".jsonl"), "w", encoding="utf-8") as stream:
                stream.write("\n".join([
                    row(type="user", isSidechain=False, cwd="/work/shop", message={"role": "user", "content": "q"}, timestamp=utc(at)),
                    row(type="assistant", isSidechain=False, message={"id": "msg_one", "role": "assistant",
                                                                      "content": [{"type": "text", "text": "a"}],
                                                                      "usage": {"input_tokens": 1, "output_tokens": 1}}, timestamp=later(at, 3)),
                ]) + "\n")
        stats = agent.Stats(lambda: claude, lambda: codex)
        budget = agent.RECORDS_BYTES
        try:
            agent.RECORDS_BYTES = 1000        # a small room: the records are counted by what they hold
            read = stats.read(1, lambda folder: "shop")
            self.assertEqual(len(stats.records), 2, sorted(stats.records))
            self.assertLessEqual(stats.kept, 1000)
            self.assertEqual([d["prompts"] for d in read["days"]], [6])     # every conversation still counts
            self.assertEqual(read["days"][0]["wait"], 3.0)
        finally:
            agent.RECORDS_BYTES = budget

    def test_questions_asked_at_a_time_and_a_conversation_handed_over(self):
        import datetime
        data = tempfile.mkdtemp()
        path = os.path.join(data, "schedules.json")
        kept = agent.Schedules(path)
        now = datetime.datetime.combine(datetime.date.today(), datetime.time(10)).timestamp()
        session = "11111111-2222-3333-4444-555555555555"
        item = lambda key, kind, **more: dict({"id": key * 32, "tool": "claude", "session": session, "title": "甲", "text": "进展如何？", "kind": kind,
                                               "time": "09:30", "minutes": 30, "at": int((now + 1200) * 1000)}, **more)
        self.assertEqual(kept.set(item("a", "daily"), now)["next"], int((now - 1800 + 86400) * 1000))     # past that today, so tomorrow
        self.assertEqual((kept.set(item("b", "every"), now)["next"], kept.set(item("c", "once"), now)["next"]), (int((now + 1800) * 1000), int((now + 1200) * 1000)))
        for wrong, why in ((item("d", "once", at=int((now - 60) * 1000)), "现在之后"), (item("d", "every", minutes=2), "5 分钟"), (item("d", "daily", text=" "), "1 至 2000"),
                           (item("d", "daily", time="9:30"), "09:30"), (item("d", "weekly"), "重复方式")):
            with self.assertRaisesRegex(agent.OpError, why):
                kept.set(wrong, now)
        self.assertEqual((len(kept.all()), kept.due(now + 600)), (3, []))
        self.assertEqual([one["id"][0] for one in kept.due(now + 1500)], ["c"])        # the single one: asked once, then off
        kept.done("c" * 32, False, "这段对话没有在手机打开的终端里运行", now + 1500)
        again = {one["id"][0]: one for one in agent.Schedules(path).all()}             # kept in the data folder, read anew
        self.assertEqual((again["c"]["on"], again["c"]["next"], again["c"]["runs"], again["c"]["last"]["ok"]), (False, 0, 1, False))
        self.assertEqual([one["id"][0] for one in kept.due(now + 1900)], ["b"])
        self.assertEqual(agent.Schedules(path).all()[1]["next"], int((now + 1900 + 1800) * 1000))
        self.assertEqual(stat_mode(path), 0o600)
        self.assertTrue(kept.remove("a" * 32) and not kept.remove("a" * 32))
        # a daily one on some days of the week: the first of them from then on (1 Monday to 7 Sunday)
        today = datetime.datetime.fromtimestamp(now).isoweekday()
        later = [(today + 2 - 1) % 7 + 1]
        shown = agent.Schedules.shown(kept.set(dict(item("9", "daily"), days=later + later), now))
        self.assertEqual((shown["days"], datetime.datetime.fromtimestamp(shown["next"] / 1000).isoweekday()), (later, later[0]))
        self.assertEqual(agent.Schedules.shown(kept.set(dict(item("9", "daily"), days=list(range(1, 8))), now))["days"], [])      # all seven: every day
        self.assertEqual(agent.Schedules.shown(kept.set(dict(item("9", "every"), days=[1]), now))["days"], [])
        for wrong in ([0], [8], ["x"], [True]):
            with self.assertRaisesRegex(agent.OpError, "星期"):
                kept.set(dict(item("9", "daily"), days=wrong), now)
        kept.set(dict(item("9", "daily"), days=[1, 3]), now)
        self.assertEqual(next(one for one in agent.Schedules(path).all() if one["id"] == "9" * 32)["days"], [1, 3])      # kept as it was set
        kept.remove("9" * 32)

        # what is said to a conversation is typed into the terminal of the phone's that runs it
        class Typed:
            closed, tool, status = False, "claude", "idle"

            def __init__(self):
                self.id, self.got, self.session, self.dir = "t", [], session.upper(), data

            def write(self, text):
                self.got.append(text)

        one = agent.Agent(data, "p")
        one.schedules = kept
        other = "66666666-7777-8888-9999-000000000000"
        one.sessions.found = [{"id": session, "tool": "claude", "dir": "项目", "title": "甲", "live": True}, {"id": other, "tool": "codex", "dir": "", "title": "乙", "live": False}]
        one.sessions.read = lambda *asked: {"messages": [{"role": "user", "text": "先做第一步"}, {"role": "tool", "text": "Bash：运行测试", "result": "2 failed\n1 passed"}, {"role": "tool", "text": "读取版本"}, {"role": "assistant", "text": "第一步做完了"},
                                                          {"role": "user", "text": "再做第二步"}, {"role": "assistant", "text": "第二步也做完了"}]}
        with self.assertRaisesRegex(agent.OpError, "手机打开的终端"):
            one.owner_work("work_handoff", {"from": session, "from_tool": "claude", "to": other, "to_tool": "codex", "note": ""}, {})
        typed = one.terminals["t"] = Typed()
        answer = one.owner_work("work_handoff", {"from": other, "from_tool": "codex", "to": session, "to_tool": "claude", "note": "看一下边界情况"}, {})
        self.assertEqual((answer["status"], answer["note"]), ("accepted", "已发到手机终端"))
        said = typed.got[0]
        self.assertIn("原对话 ID：" + other, said)
        self.assertIn("返回摘录：2 failed\n  1 passed\n- 读取版本\n  记录中没有返回内容", said)
        self.assertTrue(said.startswith("\x1b[200~【对话交接】下面是我在另一段对话里的进展（Codex，“乙”），请接着处理。") and said.endswith("\x1b[201~\r"), said)
        for part in ("我最初的要求：\n先做第一步", "我最近的要求：\n再做第二步", "它最后的回答：\n第二步也做完了", "它最近做的操作：\n- Bash：运行测试", "我的补充：\n看一下边界情况"):
            self.assertIn(part, said)
        with self.assertRaisesRegex(agent.OpError, "同一段"):
            one.owner_work("work_handoff", {"from": session, "from_tool": "claude", "to": session, "to_tool": "claude"}, {})
        # what a hand-over says, without saying it: to be read first, or to begin a new conversation with
        brief = one.owner_work("work_brief", {"from": other, "from_tool": "codex", "note": "看一下边界情况"}, {})
        self.assertEqual((brief["tool"], brief["dir"], brief["title"], len(typed.got)), ("codex", "", "乙", 1))
        self.assertEqual(brief["text"], said[len("\x1b[200~"):-len("\x1b[201~\r")])
        with self.assertRaisesRegex(agent.OpError, "没有找到"):
            one.owner_work("work_brief", {"from": "99999999-7777-8888-9999-000000000000", "from_tool": "codex"}, {})
        # a question that is due is typed there too, and how it went is kept
        shown = one.owner_work("work_schedule_set", {"item": item("e", "every", title="")}, {})["schedule"]
        self.assertEqual((shown["title"], shown["on"], shown["last"]), ("甲", True, None))
        one.ask(time.time() + 1801)
        self.assertEqual(typed.got[1], "\x1b[200~进展如何？\x1b[201~\r")
        asked = next(s for s in one.owner_work("work_schedules", {}, {})["schedules"] if s["id"] == "e" * 32)
        self.assertEqual((asked["runs"], asked["last"]["ok"], asked["last"]["note"]), (1, True, "已发到手机终端"))
        with self.assertRaisesRegex(agent.OpError, "没有找到"):
            one.owner_work("work_schedule_set", {"item": item("f", "daily", session="99999999-7777-8888-9999-000000000000")}, {})

    def test_qr_code(self):
        text = "remotecli://connect?u=https%3A%2F%2Fa-b-c-d.trycloudflare.com&p=3AasQ_tDwOpmumz1aqxb6znL&n=ubuntu"
        code = agent.qr_code(text)
        size = len(code)
        self.assertEqual((size - 17) % 4, 0)
        self.assertTrue(all(len(row) == size for row in code))
        ring = [[True] * 7, [True] + [False] * 5 + [True]] + [[True, False, True, True, True, False, True]] * 3 \
            + [[True] + [False] * 5 + [True], [True] * 7]
        for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):       # the three corner marks
            self.assertEqual([row[left:left + 7] for row in code[top:top + 7]], ring)
        self.assertEqual(agent.qr_code(text), code)
        self.assertNotEqual(agent.qr_code(text + "x"), code)
        self.assertIsNone(agent.qr_code("x" * 214))
        drawn = agent.qr_text(code).rstrip("\n").split("\n")
        self.assertEqual(len(drawn), (size + 6 + 1) // 2)
        try:                                # read back where OpenCV is at hand
            import cv2
            import numpy
        except ImportError:
            return
        wide = [[False] * (size + 8)] * 4 + [[False] * 4 + row + [False] * 4 for row in code] + [[False] * (size + 8)] * 4
        image = numpy.array([[0 if cell else 255 for cell in row] for row in wide], dtype=numpy.uint8).repeat(8, 0).repeat(8, 1)
        self.assertEqual(cv2.QRCodeDetector().detectAndDecode(image)[0], text)

    def test_read_password_not_generated(self):
        self.assertEqual(agent.read_password(tempfile.mkdtemp()), "")
        data = tempfile.mkdtemp()
        agent.write_private(os.path.join(data, "password.txt"), PASSWORD + "\n")
        self.assertEqual(agent.read_password(data), PASSWORD)


class EndToEnd(unittest.TestCase):
    """The real relay on 127.0.0.1, the real agent as a subprocess, this test as the phone."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="rcli-e2e-")
        cls.project = os.path.join(cls.tmp, "项目")
        os.makedirs(cls.project)
        port = free_port()
        cls.relay_data = os.path.join(cls.tmp, "relay")
        cls.base = "http://127.0.0.1:%d" % port
        cls.relay = subprocess.Popen(
            [sys.executable, os.path.join(REPO, "relay", "server.py"),
             "--host", "127.0.0.1", "--port", str(port), "--data", cls.relay_data,
             "--web", os.path.join(REPO, "web")],
            env={**os.environ, "RCLI_PASSWORD": PASSWORD},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.wait_tcp(port)
        agent_data = os.path.join(cls.tmp, "agent")
        os.makedirs(agent_data)
        with open(os.path.join(agent_data, "config.json"), "w", encoding="utf-8") as stream:
            json.dump({"Server": cls.base, "RemoteEnabled": True, "Name": "e2e-ubuntu",
                       "RemoteDirs": ["项目=" + cls.project]}, stream)
        # A home of its own, with a stand-in for Claude Code that says how it was started,
        # and one conversation saved for the project.
        cls.home = os.path.join(cls.tmp, "home")
        tools = os.path.join(cls.home, ".local", "bin")
        os.makedirs(tools)
        with open(os.path.join(tools, "claude"), "w") as stream:
            stream.write("#!/bin/sh\necho \"STANDIN_CLAUDE[$*]\"\nexec sleep 600\n")
        os.chmod(os.path.join(tools, "claude"), 0o755)
        # and one for opencode, where its own installer puts it
        other = os.path.join(cls.home, ".opencode", "bin")
        os.makedirs(other)
        with open(os.path.join(other, "opencode"), "w") as stream:
            stream.write("#!/bin/sh\necho \"STANDIN_OPENCODE[$*]\"\nexec sleep 600\n")
        os.chmod(os.path.join(other, "opencode"), 0o755)
        cls.saved = "0a1b2c3d-1111-2222-3333-444455556666"
        saved = os.path.join(cls.home, ".claude", "projects", re.sub("[^a-zA-Z0-9]", "-", cls.project))
        os.makedirs(saved)
        with open(os.path.join(saved, cls.saved + ".jsonl"), "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "user", "message": {"role": "user", "content": "上次说到哪了"}}, ensure_ascii=False) + "\n")
            stream.write(json.dumps({"type": "ai-title", "aiTitle": "上次的对话", "sessionId": cls.saved}) + "\n")
        with open(os.path.join(cls.project, "说明.txt"), "w", encoding="utf-8") as stream:
            stream.write("文件内容 e2e\n")
        cls.agent_log = open(os.path.join(cls.tmp, "agent.log"), "wb")
        cls.agent = subprocess.Popen(cls.agent_command(agent_data),
                                     env={**os.environ, "RCLI_PASSWORD": PASSWORD, "HOME": cls.home,
                                          # a PATH of the system's own: the stand-ins above are what
                                          # find_tool must see, not whatever this machine has installed
                                          "PATH": "/usr/local/bin:/usr/bin:/bin"},
                                     stdout=subprocess.DEVNULL, stderr=cls.agent_log)
        cls.token = request("POST", cls.base + "/api/login", {"password": PASSWORD})[1]["token"]
        view = None
        deadline = time.time() + 30
        while time.time() < deadline:
            status, view = request("GET", cls.base + "/api/terminal", token=cls.token)
            if status == 200 and view.get("device", {}).get("online") \
                    and "项目" in view.get("device", {}).get("workspaces", []):
                return
            time.sleep(0.3)
        raise AssertionError("agent did not come online: %r" % view)

    @classmethod
    def agent_command(cls, agent_data):
        """What spawns the agent under test; overridden by the Rust contract test."""
        return [sys.executable, os.path.join(HERE, "agent.py"), "--data", agent_data]

    @classmethod
    def wait_tcp(cls, port):
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    return
            except OSError:
                time.sleep(0.1)
        raise AssertionError("relay did not start")

    @classmethod
    def tearDownClass(cls):
        for process in (cls.agent, cls.relay):
            if process.poll() is None:
                process.terminate()
        for process in (cls.agent, cls.relay):
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        cls.agent_log.close()
        with open(os.path.join(cls.tmp, "agent.log"), encoding="utf-8", errors="replace") as stream:
            refused = [line for line in stream if "失败" in line or "拒绝" in line]
        if refused:                     # what the agent itself said, when a step went wrong
            sys.stderr.write("agent: " + "agent: ".join(refused))
        import shutil
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def overview(self):
        status, view = request("GET", self.base + "/api/terminal", token=self.token)
        self.assertEqual(status, 200)
        return view

    def poll(self, what, until, seconds=20, step=0.3):
        deadline = time.time() + seconds
        while time.time() < deadline:
            value = what()
            if until(value):
                return value
            time.sleep(step)
        raise AssertionError("timed out waiting for %r, last: %r" % (until, value))

    def op(self, payload):
        payload = {"id": secrets.token_hex(16), **payload}
        status, result = request("POST", self.base + "/api/terminal", payload, token=self.token)
        self.assertEqual(status, 200, result)
        return result

    def test_00_sixteen_terminals_can_run_and_a_closed_slot_can_be_reused(self):
        terminals = []
        start = {"action": "start", "tool": "shell", "dir": "项目"}

        def running():
            return {term["id"] for term in self.overview()["terminals"] if term["state"] == "running"}

        try:
            for _ in range(16):
                terminals.append(self.op(start)["terminal"])
            self.poll(running, lambda ids: ids == set(terminals), seconds=40)
            status, body = request("POST", self.base + "/api/terminal", {"id": secrets.token_hex(16), **start}, token=self.token)
            self.assertEqual((status, body["error"]), (400, "最多同时运行 16 个终端，请先结束一个"))
            self.op({"action": "close", "terminal": terminals[0]})
            self.poll(running, lambda ids: ids == set(terminals[1:]))
            terminals[0] = self.op(start)["terminal"]
            self.poll(running, lambda ids: ids == set(terminals))
        finally:
            for terminal in running().intersection(terminals):
                self.op({"action": "close", "terminal": terminal})
            self.poll(running, lambda ids: not ids.intersection(terminals))

    def test_end_to_end(self):
        # 1. start a shell in the project and wait for its prompt to arrive
        started = self.op({"action": "start", "tool": "shell", "dir": "项目"})
        self.assertEqual(started["state"], "queued", started)
        terminal = started["terminal"]
        after, text = 0, ""
        deadline = time.time() + 40
        while time.time() < deadline:
            status, view = request("GET", "%s/api/terminal?terminal=%s&after=%d&wait=2"
                                   % (self.base, terminal, after), token=self.token)
            self.assertEqual(status, 200, view)
            for chunk in view["chunks"]:
                text += chunk["data"]
                after = chunk["seq"]
            if prompted(text):
                break
        self.assertTrue(prompted(text), "no shell prompt arrived")
        self.assertEqual(self.overview()["terminals"][0]["state"], "running")

        # 2. text round trip: the phone types, the shell answers
        self.op({"action": "input", "terminal": terminal, "data": "echo E2EOK_$((21*2))\n"})
        deadline = time.time() + 30
        while time.time() < deadline and "E2EOK_42" not in plain(text):
            status, view = request("GET", "%s/api/terminal?terminal=%s&after=%d&wait=2"
                                   % (self.base, terminal, after), token=self.token)
            for chunk in view.get("chunks", []):
                text += chunk["data"]
                after = chunk["seq"]
            time.sleep(0.2)
        self.assertIn("E2EOK_42", plain(text), "the shell never answered")

        # 3. resize reaches the program (the pty's winsize is what the shell reports);
        # the probe is typed once, the shell runs it when it gets to it
        self.op({"action": "resize", "terminal": terminal, "cols": 100, "rows": 30})
        self.op({"action": "input", "terminal": terminal,
                 "data": "python3 -c \"import shutil;print('COLS_'+str(shutil.get_terminal_size().columns))\"\n"})
        deadline = time.time() + 40
        while time.time() < deadline and "COLS_100" not in plain(text):
            status, view = request("GET", "%s/api/terminal?terminal=%s&after=%d&wait=2"
                                   % (self.base, terminal, after), token=self.token)
            for chunk in view.get("chunks", []):
                text += chunk["data"]
                after = chunk["seq"]
            time.sleep(0.3)
        self.assertIn("COLS_100", plain(text), "resize did not reach the terminal")

        # 4. a graceful exit is reported with its code
        self.op({"action": "input", "terminal": terminal, "data": "exit\n"})
        view = self.poll(lambda: self.overview(),
                         lambda v: v["terminals"] and v["terminals"][0]["state"] == "closed")
        self.assertEqual(view["terminals"][0].get("exit_code"), 0)

        # 5. projects added from the phone appear as workspaces, rename and remove follow
        fresh = os.path.join(self.tmp, "新建项目")
        self.op({"action": "project_add", "path": fresh, "name": "新增", "create": True})
        self.poll(lambda: self.overview(), lambda v: "新增" in v["device"]["workspaces"])
        self.assertTrue(os.path.isdir(fresh), "the agent did not create the folder")
        self.op({"action": "project_rename", "name": "新增", "to": "改名"})
        self.poll(lambda: self.overview(),
                  lambda v: "改名" in v["device"]["workspaces"] and "新增" not in v["device"]["workspaces"])
        self.op({"action": "project_remove", "name": "改名"})
        self.poll(lambda: self.overview(), lambda v: "改名" not in v["device"]["workspaces"])

        # 6. the owner's work in numbers, asked for as the phone's page asks: the last seven days, today the last
        self.assertIn("work", self.overview()["device"]["features"])
        # the phone can offer a roster here: choosing tools for the roles works.
        # Model/effort picks are not yet wired into the Linux tools' command
        # lines, so those two flags must not be advertised (the phone would
        # offer controls whose choices are silently ignored).
        self.assertIn("teams-roster", self.overview()["device"]["features"])
        for flag in ("teams-models", "teams-effort"):
            self.assertNotIn(flag, self.overview()["device"]["features"])
        status, numbers = request("POST", self.base + "/api/work", {"id": secrets.token_hex(16), "action": "stats", "days": 7}, token=self.token, timeout=40)
        self.assertEqual((status, numbers.get("ready"), len(numbers.get("days", [])), len(numbers.get("hours", []))), (200, True, 7, 24), numbers)
        self.assertEqual(numbers["days"][-1]["date"], time.strftime("%Y-%m-%d"))
        # and passing on when a conversation stops is offered here too: without the tools' hooks a
        # finished turn is seen by the source's record growing and then going quiet (the rule set,
        # fired and taken down is its own test below)
        self.assertIn("chains", self.overview()["device"]["features"])
        status, offered = request("POST", self.base + "/api/work", {"id": secrets.token_hex(16), "action": "chains"}, token=self.token)
        self.assertEqual((status, offered.get("chains")), (200, []), offered)

        # 6. a folder that is not a project never becomes a terminal: the relay refuses it
        # at the door (the agent checks again itself, but this request cannot even reach it)
        status, refused = request("POST", self.base + "/api/terminal",
                                  {"id": secrets.token_hex(16), "action": "start",
                                   "tool": "shell", "dir": "其他"}, token=self.token)
        self.assertEqual(status, 400)
        self.assertIn("工具或目录", refused["error"])

        # 7. the files of a project, through the relay: a listing, a file, and a refusal
        device = self.overview()["device"]
        self.assertIn("files", device.get("features", []))
        status, listed = self.file({"action": "file_list", "dir": "项目", "path": ""})
        self.assertEqual(status, 200, listed)
        self.assertIn("说明.txt", [e["name"] for e in listed["entries"]])
        status, piece = self.file({"action": "file_read", "dir": "项目", "path": "说明.txt", "offset": 0})
        self.assertEqual(status, 200, piece)
        self.assertEqual(base64.b64decode(piece["data"]).decode("utf-8"), "文件内容 e2e\n")
        self.assertTrue(piece["end"])
        status, refused = self.file({"action": "file_read", "dir": "项目", "path": "../agent/config.json"})
        self.assertEqual(status, 400)
        self.assertIn("项目文件夹", refused["error"])

        # 8. a tool installed for this user is offered and started; a new Claude Code
        # conversation is named by the agent, so the terminal knows it at once
        self.assertIn("claude", device["tools"])       # the stand-in; what else is here is the machine's own
        self.assertIn("shell", device["tools"])
        new = self.op({"action": "start", "tool": "claude", "dir": "项目"})["terminal"]
        shown = self.read_until(new, "STANDIN_CLAUDE[")
        named = re.search(r"STANDIN_CLAUDE\[--session-id ([0-9a-f-]{36})\]", shown)
        self.assertIsNotNone(named, shown)
        view = self.poll(lambda: self.overview(),
                         lambda v: any(t["id"] == new and t.get("session") == named.group(1) for t in v["terminals"]))

        # 9. a saved conversation is listed with its name and continued by its id (waited for:
        # the agent's first scan of the tools' stores may still be under way)
        self.poll(lambda: self.overview(), lambda v: any(s["id"] == self.saved for s in v.get("sessions", [])))
        view = self.overview()
        self.assertEqual([(s["id"], s["title"], s["tool"], s["dir"]) for s in view["sessions"]],
                         [(self.saved, "上次的对话", "claude", "项目")])
        self.assertIn("peek", device.get("features", []))
        status, looked = request("POST", self.base + "/api/conversation", {"id": secrets.token_hex(16), "session": self.saved},
                                 token=self.token, timeout=30)
        self.assertEqual(status, 200, looked)
        self.assertEqual((looked["title"], looked["messages"]), ("上次的对话", [{"role": "user", "text": "上次说到哪了"}]))
        # it is pinned from the phone, and the computer keeps that: its own later lists say so too
        self.assertIn("marks", device.get("features", []))
        self.assertEqual((view["sessions"][0]["pinned"], view["sessions"][0]["hidden"], view["sessions"][0]["folder"]), (False, False, ""))
        status, marked = request("POST", self.base + "/api/conversation", {"id": secrets.token_hex(16), "session": self.saved, "action": "mark", "pinned": True},
                                 token=self.token, timeout=30)
        self.assertEqual((status, marked), (200, {}))
        self.assertTrue(self.overview()["sessions"][0]["pinned"])
        time.sleep(12)                  # the agent lists its conversations anew at least every ten seconds
        self.assertEqual((self.overview()["sessions"][0]["pinned"], self.overview()["sessions"][0]["hidden"]), (True, False))
        status, marked = request("POST", self.base + "/api/conversation", {"id": secrets.token_hex(16), "session": self.saved, "action": "mark", "pinned": False, "hidden": True},
                                 token=self.token, timeout=30)
        self.assertEqual((status, marked), (200, {}))
        self.poll(lambda: self.overview(), lambda v: (v["sessions"][0]["pinned"], v["sessions"][0]["hidden"]) == (False, True))
        request("POST", self.base + "/api/conversation", {"id": secrets.token_hex(16), "session": self.saved, "action": "mark", "hidden": False}, token=self.token, timeout=30)
        again = self.op({"action": "start", "tool": "claude", "dir": "项目", "session": self.saved})["terminal"]
        self.assertIn("STANDIN_CLAUDE[--resume %s]" % self.saved, self.read_until(again, "STANDIN_CLAUDE["))
        for terminal in (new, again):
            self.op({"action": "close", "terminal": terminal})
        self.poll(lambda: self.overview(),
                  lambda v: all(t["state"] == "closed" for t in v["terminals"] if t["id"] in (new, again)))

    def file(self, payload):
        return request("POST", self.base + "/api/files", {"id": secrets.token_hex(16), **payload},
                       token=self.token, timeout=30)

    def test_a_tool_beyond_the_first_three_is_started_and_closed(self):
        # the phone offers every tool the agent reports: one beyond claude/codex/shell
        # passes the door, gets the agent-named conversation, and ends for good
        view = self.poll(lambda: self.overview(),
                         lambda v: "opencode" in v["device"].get("tools", []))
        started = self.op({"action": "start", "tool": "opencode", "dir": "项目"})
        self.assertEqual(started["state"], "queued", started)
        terminal = started["terminal"]
        shown = self.read_until(terminal, "STANDIN_OPENCODE[")
        named = re.search(r"STANDIN_OPENCODE\[--session (ses_[a-z0-9]{26})\]", shown)
        self.assertIsNotNone(named, shown)
        view = self.poll(lambda: self.overview(),
                         lambda v: any(t["id"] == terminal and t.get("session") == named.group(1)
                                       for t in v["terminals"]))
        self.assertEqual(next(t for t in view["terminals"] if t["id"] == terminal)["state"], "running")
        self.op({"action": "close", "terminal": terminal})
        self.poll(lambda: self.overview(),
                  lambda v: any(t["id"] == terminal and t["state"] == "closed" for t in v["terminals"]))

    def test_a_conversation_is_reopened_the_other_way(self):
        # the saved conversation on Claude Code's own screen, then as a chat: the screen's terminal ends first,
        # and the chat goes on with the same conversation, which the list then shows once, as the chat
        started = self.op({"action": "start", "tool": "claude", "dir": "项目", "session": self.saved})
        screen = started["terminal"]
        self.read_until(screen, "STANDIN_CLAUDE[")
        self.poll(lambda: self.overview(), lambda v: any(t["id"] == screen and t["state"] == "running" and t.get("session") == self.saved for t in v["terminals"]))
        reopened = self.op({"action": "start", "tool": "claude", "dir": "项目", "form": "chat", "reopen": screen})
        chat = reopened["terminal"]
        try:
            view = self.poll(lambda: self.overview(), lambda v: any(t["id"] == chat and t["state"] == "running" for t in v["terminals"]))
            listed = [t for t in view["terminals"] if t.get("session") == self.saved]
            self.assertEqual([(t["id"], t.get("form")) for t in listed], [(chat, "chat")])
            with self.assertRaises(AssertionError):                 # it is a chat already
                self.op({"action": "start", "tool": "claude", "dir": "项目", "form": "chat", "reopen": chat})
        finally:
            self.op({"action": "close", "terminal": chat})
        self.poll(lambda: self.overview(), lambda v: any(t["id"] == chat and t["state"] == "closed" for t in v["terminals"]))

    def test_a_conversation_is_cold_restarted_in_place(self):
        # v2 cold restart: restart:true keeps the way the conversation is shown, ends its process and
        # begins it again on the same saved conversation. It must not fall through to the view-switch
        # refusal (the same view is the point of a restart).
        self.poll(lambda: self.overview(),
                  lambda v: any(s.get("id") == self.saved for s in v.get("sessions", [])))
        started = self.op({"action": "start", "tool": "claude", "dir": "项目", "session": self.saved})
        screen = started["terminal"]
        self.assertIn("STANDIN_CLAUDE[--resume %s]" % self.saved, self.read_until(screen, "STANDIN_CLAUDE["))
        self.poll(lambda: self.overview(),
                  lambda v: any(t["id"] == screen and t["state"] == "running" and t.get("session") == self.saved
                                for t in v["terminals"]))
        restarted = self.op({"action": "start", "tool": "claude", "dir": "项目", "reopen": screen, "restart": True})
        again = restarted["terminal"]
        try:
            # the same conversation, a new process: resumed rather than refused as an existing view
            self.assertIn("STANDIN_CLAUDE[--resume %s]" % self.saved, self.read_until(again, "STANDIN_CLAUDE["))
            view = self.poll(lambda: self.overview(),
                             lambda v: any(t["id"] == again and t["state"] == "running" for t in v["terminals"]))
            self.assertFalse(any(t["id"] == screen and t["state"] == "running" for t in view["terminals"]))
            self.assertEqual([t["id"] for t in view["terminals"] if t.get("session") == self.saved], [again])
        finally:
            self.op({"action": "close", "terminal": again})
        self.poll(lambda: self.overview(), lambda v: any(t["id"] == again and t["state"] == "closed" for t in v["terminals"]))

    def test_close_kills_what_the_program_left_behind(self):
        # a background task that made a session of its own is past a kill of the process
        # group: closing the terminal takes it too, or it holds the screen open for ever
        leftover = os.path.join(self.home, ".local", "bin", "leftover")
        with open(leftover, "w") as stream:
            stream.write("#!/bin/sh\nexec sleep 617\n")
        os.chmod(leftover, 0o755)
        started = self.op({"action": "start", "tool": "shell", "dir": "项目"})
        terminal = started["terminal"]
        after, text = 0, ""
        deadline = time.time() + 20
        while time.time() < deadline and not prompted(text):
            status, view = request("GET", "%s/api/terminal?terminal=%s&after=%d&wait=2"
                                   % (self.base, terminal, after), token=self.token)
            for chunk in view.get("chunks", []):
                text += chunk["data"]
                after = chunk["seq"]
            time.sleep(0.2)
        self.assertTrue(prompted(text), "no shell prompt arrived")
        self.op({"action": "input", "terminal": terminal, "data": "setsid %s & echo LEFTOVER_UP\n" % leftover})
        deadline = time.time() + 10
        while time.time() < deadline and "LEFTOVER_UP" not in plain(text):
            status, view = request("GET", "%s/api/terminal?terminal=%s&after=%d&wait=2"
                                   % (self.base, terminal, after), token=self.token)
            for chunk in view.get("chunks", []):
                text += chunk["data"]
                after = chunk["seq"]
            time.sleep(0.2)
        self.assertIn("LEFTOVER_UP", plain(text), "the background task never reported: %r" % plain(text))
        deadline = time.time() + 10
        while time.time() < deadline and not self.leftovers():
            time.sleep(0.2)
        self.assertTrue(self.leftovers(), "the background task did not start: %r" % plain(text))
        self.op({"action": "close", "terminal": terminal})
        self.poll(lambda: self.overview(),
                  lambda v: any(t["id"] == terminal and t["state"] == "closed" for t in v["terminals"]))
        deadline = time.time() + 10
        while time.time() < deadline and self.leftovers():
            time.sleep(0.2)
        self.assertFalse(self.leftovers(), "the background task outlived the terminal")

    def leftovers(self):
        """The background tasks this test started, by the sleep they are in."""
        found = []
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % entry, "rb") as stream:
                    command = stream.read().decode("utf-8", "replace").replace("\x00", " ")
            except OSError:
                continue
            if "sleep 617" in command:
                found.append(entry)
        return found

    def read_until(self, terminal, marker, seconds=30):
        after, text = 0, ""
        deadline = time.time() + seconds
        while time.time() < deadline and not (marker in plain(text) and "]" in plain(text).split(marker, 1)[1]):
            status, view = request("GET", "%s/api/terminal?terminal=%s&after=%d&wait=2"
                                   % (self.base, terminal, after), token=self.token)
            for chunk in view.get("chunks", []):
                text += chunk["data"]
                after = chunk["seq"]
        return plain(text)

    def test_file_upload(self):
        # the whole phone flow through /api/files: start, one or two chunks, finish, and
        # the content is read back by file_read; the refusals the docs promise hold
        device = self.overview()["device"]
        if "file-upload" not in device.get("features", []):
            self.skipTest("the agent under test does not take uploads yet")

        def call(action, **extra):
            payload = {"id": secrets.token_hex(16), "action": action, "dir": "项目",
                       "path": extra.pop("path", "上传样例.txt"), "upload": secrets.token_hex(16)}
            payload.update(extra)
            return request("POST", self.base + "/api/files", payload, token=self.token)

        content = "上传的内容 e2e — ünïcode\n".encode("utf-8")
        half = len(content) // 2
        encoded = base64.b64encode(content).decode("ascii")
        upload = secrets.token_hex(16)
        status, answer = call("file_upload_start", path="上传样例.txt", size=len(content), upload=upload)
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer, {"offset": 0})
        status, answer = call("file_upload_chunk", path="上传样例.txt", upload=upload, offset=0,
                              data=base64.b64encode(content[:half]).decode("ascii"))
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer, {"offset": half})
        status, answer = call("file_upload_chunk", path="上传样例.txt", upload=upload, offset=half,
                              data=base64.b64encode(content[half:]).decode("ascii"))
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer, {"offset": len(content)})
        status, answer = call("file_upload_finish", path="上传样例.txt", upload=upload)
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer, {"offset": len(content)})
        status, piece = request("POST", self.base + "/api/files",
                                {"id": secrets.token_hex(16), "action": "file_read", "dir": "项目",
                                 "path": "上传样例.txt", "offset": 0}, token=self.token)
        self.assertEqual(status, 200, piece)
        self.assertEqual(base64.b64decode(piece["data"]), content)
        self.assertTrue(piece["end"])

        # an existing file is refused at the start; a name that appears while the upload
        # is in flight is never replaced at the last moment either
        status, refused = call("file_upload_start", path="上传样例.txt", size=4)
        self.assertEqual(status, 400, refused)
        self.assertIn("已有同名", refused["error"])
        upload2 = secrets.token_hex(16)
        status, answer = call("file_upload_start", path="后来出现的.txt", size=3, upload=upload2)
        self.assertEqual(status, 200, answer)
        status, answer = call("file_upload_chunk", path="后来出现的.txt", upload=upload2, offset=0, data="YWJj")
        self.assertEqual(status, 200, answer)
        with open(os.path.join(self.project, "后来出现的.txt"), "w", encoding="utf-8") as stream:
            stream.write("别人先写了")
        status, refused = call("file_upload_finish", path="后来出现的.txt", upload=upload2)
        self.assertEqual(status, 400, refused)
        self.assertIn("已有同名", refused["error"])
        status, kept = request("POST", self.base + "/api/files",
                               {"id": secrets.token_hex(16), "action": "file_read", "dir": "项目",
                                "path": "后来出现的.txt", "offset": 0}, token=self.token)
        self.assertEqual(base64.b64decode(kept["data"]).decode("utf-8"), "别人先写了")

        # shape and progress are checked: offset mismatch, an incomplete finish, a bad
        # path, a missing folder; cancelling frees the name and removes the temp file,
        # and cancelling an unknown id is harmless
        upload3 = secrets.token_hex(16)
        status, answer = call("file_upload_start", path="错位.bin", size=8, upload=upload3)
        self.assertEqual(status, 200, answer)
        status, refused = call("file_upload_chunk", path="错位.bin", upload=upload3, offset=4, data="AAAA")
        self.assertEqual(status, 400, refused)
        self.assertIn("上传位置或长度不一致", refused["error"])
        status, refused = call("file_upload_finish", path="错位.bin", upload=upload3)
        self.assertEqual(status, 400, refused)
        self.assertIn("文件尚未完整上传", refused["error"])
        status, refused = call("file_upload_start", path="../逃逸.txt", size=4)
        self.assertEqual(status, 400, refused)
        status, refused = call("file_upload_start", path="没有的文件夹/内.txt", size=4)
        self.assertEqual(status, 400, refused)
        self.assertIn("目标文件夹", refused["error"])
        status, answer = call("file_upload_cancel", path="错位.bin", upload=upload3)
        self.assertEqual(status, 200, answer)
        status, answer = call("file_upload_cancel", path="错位.bin", upload=secrets.token_hex(16))
        self.assertEqual(status, 200, answer)
        status, answer = call("file_upload_start", path="错位.bin", size=8, upload=secrets.token_hex(16))
        self.assertEqual(status, 200, answer)
        listing = request("POST", self.base + "/api/files",
                          {"id": secrets.token_hex(16), "action": "file_list", "dir": "项目",
                           "path": "", "offset": 0}, token=self.token)[1]
        temps = [e["name"] for e in listing["entries"] if e["name"].startswith(".remoteai-upload-")]
        # the upload that was just started still holds exactly one temp file; the cancelled
        # and refused ones have left nothing behind
        self.assertEqual(len(temps), 1, temps)

    def test_a_chain_passes_work_on(self):
        # the whole phone flow through /api/work: a rule is set between two conversations the
        # computer lists, the source's record grows and goes quiet, and what it said last, with
        # the owner's words, is typed into the conversation that takes over — run in one of our
        # terminals. The shape errors the relay checks are asked for as well.
        if "chains" not in self.overview()["device"].get("features", []):
            self.skipTest("the agent under test does not pass work on yet")

        def work(action, **extra):
            payload = {"id": secrets.token_hex(16), "action": action}
            payload.update(extra)
            return request("POST", self.base + "/api/work", payload, token=self.token)

        # the taker: the fixture's saved conversation, running in a terminal of ours
        self.poll(lambda: self.overview(), lambda v: any(s["id"] == self.saved for s in v.get("sessions", [])))
        started = self.op({"action": "start", "tool": "claude", "dir": "项目", "session": self.saved})
        taker_terminal = started["terminal"]
        def tidy():
            # the fixture is shared with the other tests of the class: what this one made up
            # is taken away again, also when an assertion below fails
            try:
                self.op({"action": "close", "terminal": taker_terminal})
                self.poll(lambda: self.overview(),
                          lambda v: any(t["id"] == taker_terminal and t["state"] == "closed" for t in v["terminals"]),
                          seconds=15)
            except AssertionError:
                pass
            for rule in work("chains")[1].get("chains", []):
                work("chain_remove", chain=rule["id"])
        self.addCleanup(tidy)
        self.poll(lambda: self.overview(),
                  lambda v: any(t["id"] == taker_terminal and t["state"] == "running" for t in v["terminals"]))
        # the source: a second saved conversation of the same project
        source = "0b1c2d3e-1111-2222-3333-444455556666"
        folder = os.path.join(self.home, ".claude", "projects", re.sub("[^a-zA-Z0-9]", "-", self.project))
        record = os.path.join(folder, source + ".jsonl")
        def write_record(rows):
            with open(record, "w", encoding="utf-8") as stream:
                for row in rows:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        write_record([{"type": "user", "message": {"role": "user", "content": "实现功能"}},
                      {"type": "assistant", "message": {"role": "assistant", "content": "实现完成，共三处改动"}}])
        self.addCleanup(os.remove, record)
        self.poll(lambda: self.overview(), lambda v: any(s["id"] == source for s in v.get("sessions", [])))

        # shape errors: a conversation that is not there, and one passed to itself
        status, refused = work("chain_set", item={"id": secrets.token_hex(16), "from": "0c1d2e3f-1111-2222-3333-444455556666",
                                                  "to": self.saved, "text": "审查", "rounds": 1})
        self.assertEqual(status, 400, refused)
        status, refused = work("chain_set", item={"id": secrets.token_hex(16), "from": self.saved, "to": self.saved,
                                                  "text": "审查", "rounds": 1})
        self.assertEqual(status, 400, refused)
        # the rule itself
        rule = secrets.token_hex(16)
        status, answer = work("chain_set", item={"id": rule, "from": source, "to": self.saved,
                                                 "text": "审查上述改动", "rounds": 2})
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["chain"]["left"], 2)
        status, listed = work("chains")
        self.assertEqual(status, 200, listed)
        self.assertTrue(any(c["id"] == rule for c in listed["chains"]))

        # the source's turn: the record grows, then stays quiet (its stamp is set just past the
        # agent's quiet window, so the waiting is the scan's, not the clock's). The agent must
        # have taken its first look at the rule before the growth, or the grown state would be
        # its baseline: two report cycles are enough for that.
        time.sleep(2.5)
        write_record([{"type": "user", "message": {"role": "user", "content": "实现功能"}},
                      {"type": "assistant", "message": {"role": "assistant", "content": "实现完成，共三处改动"}},
                      {"type": "assistant", "message": {"role": "assistant", "content": "又补充了一处改动"}}])
        older = time.time() - (agent.CHAIN_QUIET + 10)
        os.utime(record, (older, older))

        # what the taker's screen shows: the passing-on, typed into its terminal
        after, seen = 0, ""
        deadline = time.time() + 40
        while time.time() < deadline and "【接力】" not in plain(seen):
            status, view = request("GET", "%s/api/terminal?terminal=%s&after=%d&wait=2"
                                   % (self.base, taker_terminal, after), token=self.token)
            for chunk in view.get("chunks", []):
                seen += chunk["data"]
                after = chunk["seq"]
        self.assertIn("【接力】", plain(seen), "the passing-on never reached the taker's terminal")
        self.assertIn("审查上述改动", plain(seen))
        # one round is spent, one is left; the rule tells how the passing-on went
        self.poll(lambda: work("chains")[1], lambda w: any(c["id"] == rule and c["runs"] == 1 and c["left"] == 1
                                                           and c["last"] and c["last"]["ok"] for c in w["chains"]))
        status, gone = work("chain_remove", chain=rule)
        self.assertEqual(status, 200, gone)
        self.assertFalse(any(c["id"] == rule for c in work("chains")[1]["chains"]))


class InputNeverHolds(unittest.TestCase):
    """A program that has stopped reading must not hold the agent: input is refused after
    a short wait, and the terminal can still be ended."""

    def test_program_that_does_not_read(self):
        code = "import time, tty; tty.setraw(0); print('RAW', flush=True); time.sleep(120)"
        live = agent.Live("a" * 32, "p", tempfile.mkdtemp(), 80, 24, [sys.executable, "-c", code], lambda: None)
        try:
            deadline = time.time() + 15
            while time.time() < deadline and "RAW" not in "".join(live.pending):
                time.sleep(0.05)
            self.assertIn("RAW", "".join(live.pending))
            started, refused = time.monotonic(), ""
            for _ in range(40):                     # far more than a terminal's input buffer holds
                try:
                    live.write("x" * 16000)
                except agent.OpError as error:
                    refused = str(error)
                    break
            self.assertIn("没有读取输入", refused)
            self.assertLess(time.monotonic() - started, 3 * agent.WRITE_WAIT)
            live.begin_close()
            deadline = time.time() + 5
            while time.time() < deadline and not live.closed:
                time.sleep(0.05)
            self.assertTrue(live.closed)
        finally:
            live.kill()
            live.dispose()


class ToolTmpdir(unittest.TestCase):
    """A tool's child unpacks its runtime in a TMPDIR of its own, unless one is already set well."""

    CODE = ("import os\n"
            "p = os.environ.get('TMPDIR', '')\n"
            "print('TMP=' + p)\n"
            "print('MODE=%o' % (os.stat(p).st_mode & 0o777) if p else 'MODE=')\n"
            "print('WRITE=%d' % os.access(p, os.W_OK) if p else 'WRITE=')\n"
            "print('DONE', flush=True)\n")

    def setUp(self):
        self.sandbox = tempfile.mkdtemp(prefix="rcli-tooltmp-")
        self.runtime = os.path.join(self.sandbox, "run")
        os.makedirs(self.runtime, mode=0o700)

    def tearDown(self):
        shutil.rmtree(self.sandbox, ignore_errors=True)

    @staticmethod
    def value(text, key):
        for line in text.splitlines():
            if line.startswith(key + "="):
                return line[len(key) + 1:]
        return None

    def live_text(self, tool):
        live = agent.Live("c" * 32, "p", tempfile.mkdtemp(), 80, 24,
                          [sys.executable, "-c", self.CODE], lambda: None, tool=tool)
        try:
            deadline = time.time() + 10
            text = ""
            while time.time() < deadline and "DONE" not in text:
                time.sleep(0.05)
                text = plain("".join(live.pending))
            return text
        finally:
            live.begin_close()
            deadline = time.time() + 5
            while time.time() < deadline and not live.closed:
                time.sleep(0.05)
            live.kill()
            live.dispose()

    def wait_gone(self, path):
        deadline = time.time() + 5
        while time.time() < deadline and os.path.exists(path):
            time.sleep(0.05)
        return not os.path.exists(path)

    def test_a_tool_child_gets_a_private_tmpdir(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.runtime}, clear=False):
            os.environ.pop("TMPDIR", None)
            text = self.live_text("codex")
        path = self.value(text, "TMP")
        self.assertTrue(path and path.startswith(os.path.join(self.runtime, "remote-cli-tmp") + os.sep), text)
        self.assertEqual(self.value(text, "MODE"), "700", text)
        self.assertEqual(self.value(text, "WRITE"), "1", text)
        self.assertTrue(self.wait_gone(path), "the tool's TMPDIR was left behind")

    def test_a_shell_is_left_as_it_was(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.runtime}, clear=False):
            os.environ.pop("TMPDIR", None)
            text = self.live_text("shell")
        self.assertEqual(self.value(text, "TMP"), "", text)
        self.assertFalse(os.path.exists(os.path.join(self.runtime, "remote-cli-tmp")))
        outside = os.path.join(self.sandbox, "outside")
        os.makedirs(outside)
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.runtime, "TMPDIR": outside}, clear=False):
            text = self.live_text("shell")
        self.assertEqual(self.value(text, "TMP"), outside, text)

    def test_an_outside_tmpdir_is_kept(self):
        outside = os.path.join(self.sandbox, "outside")
        os.makedirs(outside)
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.runtime, "TMPDIR": outside}, clear=False):
            text = self.live_text("cline")
        self.assertEqual(self.value(text, "TMP"), outside, text)
        self.assertFalse(os.path.exists(os.path.join(self.runtime, "remote-cli-tmp")))

    def test_a_broken_outside_tmpdir_is_passed_over(self):
        gone = os.path.join(self.sandbox, "gone")
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.runtime, "TMPDIR": gone}, clear=False):
            text = self.live_text("opencode")
        path = self.value(text, "TMP")
        self.assertTrue(path and path.startswith(os.path.join(self.runtime, "remote-cli-tmp") + os.sep), text)
        self.assertFalse(os.path.exists(gone), "an outside TMPDIR must not be created")

    def test_the_cache_is_used_when_the_runtime_dir_is_gone(self):
        home = os.path.join(self.sandbox, "home")
        os.makedirs(home)
        with mock.patch.dict(os.environ, {"HOME": home}, clear=False):
            os.environ.pop("XDG_RUNTIME_DIR", None)
            os.environ.pop("TMPDIR", None)
            text = self.live_text("qoder")
        path = self.value(text, "TMP")
        base = os.path.join(home, ".cache", "remote-cli", "tmp")
        self.assertTrue(path and path.startswith(base + os.sep), text)
        self.assertEqual(self.value(text, "MODE"), "700", text)

    def chat_fixture(self):
        with mock.patch.object(agent.Chat, "start", create=True):
            return agent.Chat("d" * 32, "demo", self.sandbox, "codex", sys.executable, lambda: None,
                              "", False, "read", fake_policy())

    def test_failed_exit_event_still_reaps_and_cleans_the_chat(self):
        chat = self.chat_fixture()
        chat.tool_tmp, chat.tool_tmp_ours = tempfile.mkdtemp(dir=self.sandbox), True
        chat.proc = mock.Mock(stdout=[])
        chat.proc.wait.return_value = 0
        with mock.patch.object(chat, "event", side_effect=RuntimeError("broken event")):
            with self.assertRaisesRegex(RuntimeError, "broken event"):
                chat._read()
        chat.proc.wait.assert_called_once_with()
        self.assertTrue(chat.closed and chat.drained)
        self.assertTrue(chat.opened.is_set() and chat.handover_ready.is_set())
        self.assertTrue(self.wait_gone(chat.tool_tmp))

    def test_a_chat_child_gets_a_tmpdir_too(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.runtime}, clear=False):
            os.environ.pop("TMPDIR", None)
            chat = self.chat_fixture()
            mark = os.path.join(chat.dir, "tmpdir.txt")
            code = "import os; open(%r, 'w').write(os.environ.get('TMPDIR', ''))" % mark
            try:
                chat.run([sys.executable, "-c", code])
                deadline = time.time() + 10
                while time.time() < deadline and not (chat.closed and os.path.exists(mark)):
                    time.sleep(0.05)
                with open(mark, encoding="utf-8") as stream:
                    path = stream.read()
                self.assertTrue(path.startswith(os.path.join(self.runtime, "remote-cli-tmp") + os.sep), path)
                self.assertTrue(self.wait_gone(path), "the chat's TMPDIR was left behind")
            finally:
                chat.dispose()


class Chats(unittest.TestCase):
    """A conversation run through its tool's structured mode, for both tools, against the stand-ins that speak their
    protocols (tests/chat_standin.py): the first words given back with the phone's number, the answer in pieces, a step
    that asks first and is allowed, one that is stopped while it runs, and the end."""

    def events(self, chat):
        with chat.lock:
            text = "".join(chat.pending)
        return [json.loads(line) for line in text.split("\n") if line.strip()]

    def test_permission_suggestions(self):
        chat = object.__new__(agent.ClaudeChat)
        offered, answered = [], []
        chat.ask = lambda *args, **kwargs: offered.append(args)
        chat.respond = lambda *args: answered.append(args)
        for command, valid in (("npm test *", True), ("mv *.csv backup/", False)):
            with self.subTest(command=command):
                suggestion = {"type": "addRules", "behavior": "allow", "destination": "localSettings",
                              "rules": [{"toolName": "Bash", "ruleContent": command}]}
                m = {"request_id": "test-permission", "request": {"subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": command},
                     "permission_suggestions": [suggestion, {"type": "setMode", "mode": "acceptEdits", "destination": "userSettings"}]}}
                chat.permission(m)
                self.assertEqual(offered[-1][4], valid)
                if valid:
                    self.assertIn(agent.claude_permissions.detail(suggestion), offered[-1][3])
                    chat.reply({"request": m}, "always")
                    self.assertEqual(answered[-1][1]["updatedPermissions"], [suggestion])
                else:
                    with self.assertRaises(agent.OpError):
                        chat.reply({"request": m}, "always")
                chat.reply({"request": m}, "allow")
                self.assertEqual(answered[-1][1]["behavior"], "allow")
                self.assertNotIn("updatedPermissions", answered[-1][1])

    def until(self, chat, test, what, seconds=20):
        deadline = time.time() + seconds
        while time.time() < deadline:
            found = [e for e in self.events(chat) if test(e)]
            if found:
                return found[-1]
            time.sleep(0.05)
        self.fail("waited in vain for %s: %s" % (what, self.events(chat)[-6:]))

    def test_both_tools(self):
        for tool in ("claude", "codex"):
            with self.subTest(tool=tool):
                folder = tempfile.mkdtemp()
                launcher = os.path.join(folder, tool)
                with open(launcher, "w", encoding="utf-8") as stream:
                    stream.write('#!/bin/sh\nexec "%s" "%s" %s "$@"\n' % (sys.executable, os.path.join(REPO, "tests", "chat_standin.py"), tool))
                os.chmod(launcher, 0o755)
                chat = agent.open_chat("c" * 32, "p", folder, tool, launcher, lambda: None, "", False, "full", fake_policy())
                try:
                    self.until(chat, lambda e: e["t"] == "session", "its id")
                    chat.say("帮我检查一下金额", "f" * 32)
                    mine = self.until(chat, lambda e: e["t"] == "item" and e["kind"] == "user", "the first words")
                    self.assertEqual((mine["text"], mine["op"]), ("帮我检查一下金额", "f" * 32))
                    ask = self.until(chat, lambda e: e["t"] == "ask", "what it asks")
                    self.assertEqual([o["id"] for o in ask["options"]], ["allow", "always", "deny"])
                    self.assertIn("echo chat-ok", chat.asking)
                    self.assertEqual(chat.status, "confirm")
                    with self.assertRaises(agent.OpError):
                        chat.answer(ask["id"], "maybe")
                    chat.answer(ask["id"], "allow")
                    with self.assertRaises(agent.OpError):
                        chat.answer(ask["id"], "allow")         # answered once
                    self.until(chat, lambda e: e["t"] == "done" and e["ok"], "the step's end")
                    self.until(chat, lambda e: e["t"] == "turn" and e["end"] == "done", "the end of the turn")
                    words = [e for e in self.events(chat) if e["t"] == "item" and e["kind"] == "text"][0]
                    self.assertEqual("".join(e.get("text", "") for e in self.events(chat) if e.get("id") == words["id"] and e["t"] in ("item", "more")), "我先看看。")
                    self.assertIn("chat-ok", chat.said_last)
                    with self.assertRaises(agent.OpError):
                        chat.write("y\r")
                    # stopped while a step runs
                    chat.say("慢慢部署", "")
                    ask = self.until(chat, lambda e: e["t"] == "ask" and e["id"] != ask["id"], "the slow step's question")
                    chat.answer(ask["id"], "always")
                    time.sleep(0.4)
                    chat.stop_turn()
                    self.until(chat, lambda e: e["t"] == "turn" and e["end"] == "stopped", "the stopped turn")
                    deadline = time.time() + 5
                    while time.time() < deadline and chat.status != "idle":
                        time.sleep(0.05)
                    self.assertEqual(chat.status, "idle")
                    with self.assertRaises(agent.OpError):
                        chat.stop_turn()
                    chat.begin_close()
                    deadline = time.time() + 8
                    while time.time() < deadline and not chat.closed:
                        chat.escalate()
                        time.sleep(0.05)
                    self.assertTrue(chat.closed)
                finally:
                    chat.kill()
                    chat.dispose()


class ChatEventChecks(unittest.TestCase):
    """An ask says whether what it asks is dangerous and never shows a long prompt whole; a failed
    turn says what kind of failure it was and never passes a token or a terminal escape on; the
    outcome of the last turn and the busy sub-mode go out as the Windows program names them."""

    def events(self, chat):
        with chat.lock:
            text = "".join(chat.pending)
        return [json.loads(line) for line in text.split("\n") if line.strip()]

    def last(self, chat, kind):
        return [e for e in self.events(chat) if e["t"] == kind][-1]

    def claude(self):
        class Stub(agent.ClaudeChat):
            def start(self, launcher, session, resume, mode):
                self.message, self.streamed, self.blocks, self.steps, self.said_here, self.requests = "", set(), {}, {}, [], 0
                self.status = "idle"

            def send(self, message):
                self.sent = getattr(self, "sent", []) + [message]

        return Stub("c" * 32, "demo", "/tmp/demo", "claude", "/usr/bin/claude", lambda: None, "", False, "full", fake_policy())

    def codex(self):
        class Stub(agent.CodexChat):
            def start(self, launcher, session, resume, mode):
                self.next, self.waiting, self.turn, self.early, self.thoughts = 0, {}, "", [], set()
                self.status = "idle"

            def send(self, message):
                self.sent = getattr(self, "sent", []) + [message]

        return Stub("d" * 32, "demo", "/tmp/demo", "codex", "/usr/bin/codex", lambda: None, "", False, "full", fake_policy())

    def tool_ask(self, chat, name, given):
        chat.received({"type": "control_request", "request_id": secrets.token_hex(4),
                       "request": {"subtype": "can_use_tool", "tool_name": name, "input": given}})
        return self.last(chat, "ask")

    def test_a_dangerous_command_is_marked_and_a_plain_one_is_not(self):
        chat = self.claude()
        ask = self.tool_ask(chat, "Bash", {"command": "rm -rf build"})
        self.assertEqual((ask["risk"], ask["risk_reason"], ask["command"]), ("high", "包含强制递归删除命令", "rm -rf build"))
        self.assertNotIn("preview", ask)                        # it fits: nothing to trim
        self.assertEqual(ask["text"], "rm -rf build")
        self.assertIn("rm -rf build", chat.asking)

        plain = self.tool_ask(chat, "Bash", {"command": "npm test"})
        self.assertEqual(plain["command"], "npm test")
        for absent in ("risk", "risk_reason", "preview"):
            self.assertNotIn(absent, plain)

    def test_an_edit_ask_carries_no_command_or_risk(self):
        chat = self.claude()
        ask = self.tool_ask(chat, "Edit", {"file_path": "src/main.py", "old_string": "a", "new_string": "b"})
        self.assertEqual(ask["kind"], "tool")
        self.assertEqual(ask["text"], "src/main.py")
        for absent in ("risk", "risk_reason", "command", "preview"):
            self.assertNotIn(absent, ask)

    def test_a_long_command_says_it_is_cut_before_it_is_expanded(self):
        chat = self.claude()
        command = "\n".join("echo %d" % n for n in range(6))
        ask = self.tool_ask(chat, "Bash", {"command": command})
        self.assertEqual(ask["text"], command)
        self.assertEqual(ask["preview"], "\n".join("echo %d" % n for n in range(4)) + "…")
        self.assertNotIn("risk", ask)

    def test_a_failed_turn_is_classified_and_its_token_never_passes(self):
        chat = self.claude()
        token = "sk-abcdefghijklmnop1234"
        chat.received({"type": "result", "subtype": "error_during_execution", "is_error": True,
                       "result": "\x1b[31minvalid api key\x1b[0m " + token})
        turn = self.last(chat, "turn")
        self.assertEqual((turn["end"], turn["failure_kind"]), ("failed", "auth"))
        self.assertIn("登录凭据已失效或未认证", turn["error"])
        self.assertIn("[REDACTED]", turn["error_detail"])
        self.assertTrue(turn["error"].endswith("（请在电脑端重新登录该工具后再试）"))
        self.assertNotIn("\x1b", turn["error"])
        self.assertNotIn(token, json.dumps(self.events(chat), ensure_ascii=False))
        self.assertEqual(chat.outcome, "failed")

    def test_an_unknown_failure_keeps_its_error_but_no_kind(self):
        chat = self.claude()
        chat.received({"type": "result", "subtype": "error_during_execution", "is_error": True,
                       "result": "something odd happened"})
        turn = self.last(chat, "turn")
        self.assertEqual((turn["end"], turn["error"]), ("failed", "工具出错，没有完成这一轮"))
        self.assertEqual(turn["error_detail"], "something odd happened")
        self.assertNotIn("failure_kind", turn)

    def test_blank_member_and_chat_never_open_or_send(self):
        chat = self.claude()
        with self.assertRaisesRegex(agent.OpError, "空"):
            chat.say("  \n")
        self.assertEqual(chat.request_number, 0)
        self.assertFalse(getattr(chat, "sent", []))
        pc = agent.Agent.__new__(agent.Agent)
        with self.assertRaisesRegex(agent.OpError, "空"):
            pc.begin_member_in("claude", "demo", "  ", False)
        with self.assertRaisesRegex(agent.OpError, "空"):
            pc.say_to_member_with_attachments("missing", "  ")
        with self.assertRaisesRegex(agent.delegations_mod.Refused, "空"):
            pc.begin_task({"words": "  "})
        chat.say("", attachments=[{"reference": "文件 example.txt", "media": ""}])
        self.assertEqual((chat.request_number, len(chat.sent)), (1, 1))
        chat.item("one", "user", "继续\n\n【中断的子任务】task_id=12345678\n【名单结束】")
        self.assertEqual(self.last(chat, "item")["text"], "继续")

    def test_a_done_turn_has_no_failure_kind(self):
        chat = self.claude()
        chat.received({"type": "result", "subtype": "success", "is_error": False, "result": "done"})
        turn = self.last(chat, "turn")
        self.assertEqual(turn["end"], "done")
        self.assertNotIn("failure_kind", turn)
        self.assertNotIn("error", turn)
        self.assertEqual(chat.outcome, "done")

    def test_a_stopped_turn_says_so(self):
        chat = self.claude()
        chat.halting = True
        chat.received({"type": "result", "subtype": "error_during_execution", "is_error": True,
                       "result": "interrupted"})
        turn = self.last(chat, "turn")
        self.assertEqual(turn["end"], "stopped")
        self.assertNotIn("failure_kind", turn)
        self.assertNotIn("error", turn)
        self.assertEqual(chat.outcome, "stopped")

    def test_a_turn_cut_short_by_an_exit_names_its_code(self):
        chat = self.claude()
        chat.turn_ended("failed", "", 9)
        turn = self.last(chat, "turn")
        self.assertEqual((turn["end"], turn["failure_kind"]), ("failed", "process_crash"))
        self.assertEqual(turn["error"], "工具进程意外退出（代码 9）（可以重试或重新打开对话）")
        self.assertEqual(chat.outcome, "failed")

    def test_background_work_says_monitoring_until_it_is_over(self):
        chat = self.claude()
        chat.received({"type": "result", "subtype": "success", "is_error": False, "result": "lead done"})
        self.assertEqual(chat.outcome, "done")
        self.assertEqual(chat.working_mode, "")
        chat.received({"type": "system", "subtype": "background_tasks_changed", "tasks": [{"task_id": "tests"}]})
        chat.received({"type": "result", "subtype": "success", "is_error": False, "result": "lead done"})
        state = self.last(chat, "state")
        self.assertEqual((state["state"], state["working_mode"]), ("busy", "monitoring"))
        self.assertEqual(chat.working_mode, "monitoring")
        chat.received({"type": "system", "subtype": "background_tasks_changed", "tasks": [{"ambient": True}]})
        chat.received({"type": "result", "subtype": "success", "is_error": False})
        self.assertEqual((chat.status, chat.working_mode, chat.outcome), ("idle", "", "done"))
        self.assertNotIn("working_mode", self.last(chat, "state"))

    def test_codex_compaction_precedes_echo_and_clears_on_completion_or_stop(self):
        chat = self.codex()
        item = {"type": "contextCompaction", "id": "compact-1"}
        chat.received({"method": "turn/started", "params": {"turn": {"id": "turn-1"}}})
        chat.received({"method": "item/started", "params": {"item": item}})
        self.assertEqual(self.last(chat, "state")["working_mode"], "compacting")
        self.assertEqual(agent.chat_fields(chat)["working_mode"], "compacting")
        chat.received({"method": "item/completed", "params": {"item": item}})
        self.assertEqual((chat.status, chat.working_mode), ("busy", ""))
        self.assertNotIn("working_mode", self.last(chat, "state"))
        chat.received({"method": "item/started", "params": {"item": dict(item, id="compact-2")}})
        chat.received({"method": "turn/completed", "params": {"turn": {"id": "turn-1", "status": "interrupted"}}})
        self.assertEqual((chat.status, chat.working_mode, chat.outcome), ("idle", "", "stopped"))

    def test_codex_turns_are_done_stopped_or_failed_and_never_monitor(self):
        chat = self.codex()
        chat.received({"method": "turn/started", "params": {"turn": {"id": "turn-1"}}})
        self.assertEqual((chat.status, chat.working_mode), ("busy", ""))
        self.assertNotIn("working_mode", self.last(chat, "state"))
        chat.received({"method": "turn/completed", "params": {"turn": {"id": "turn-1", "status": "completed"}}})
        turn = self.last(chat, "turn")
        self.assertEqual((turn["end"], chat.outcome), ("done", "done"))
        chat.received({"method": "turn/started", "params": {"turn": {"id": "turn-2"}}})
        chat.received({"method": "turn/completed", "params": {"turn": {"id": "turn-2", "status": "interrupted"}}})
        self.assertEqual(self.last(chat, "turn")["end"], "stopped")
        self.assertEqual(chat.outcome, "stopped")
        chat.received({"method": "turn/started", "params": {"turn": {"id": "turn-3"}}})
        chat.received({"method": "turn/completed", "params": {"turn": {"id": "turn-3", "status": "failed",
                                                                     "error": {"message": "model not found: gpt-99"}}}})
        turn = self.last(chat, "turn")
        self.assertEqual((turn["end"], turn["failure_kind"]), ("failed", "model_unavailable"))
        self.assertEqual(chat.outcome, "failed")

    def codex_working(self):
        """A conversation whose turn `turn-1` is at work, and what a thread sends it."""
        chat = self.codex()
        chat.known("main")
        chat.begin_turn("开始", "s1")
        def tell(thread, method, **params):
            chat.received({"method": method, "params": dict(params, **({"threadId": thread} if thread else {}))})
        chat.received({"id": chat.sent[-1]["id"], "result": {"turn": {"id": "turn-1"}}})
        tell("main", "turn/started", turn={"id": "turn-1"})
        return chat, tell

    def test_codex_subagent_threads_leave_the_turn_alone(self):
        chat, tell = self.codex_working()
        tell("child", "turn/started", turn={"id": "child-1"})
        self.assertEqual(chat.turn, "turn-1")
        tell("child", "item/started", item={"type": "agentMessage", "id": "c1", "text": ""})
        tell("child", "item/agentMessage/delta", itemId="c1", delta="子线程输出")
        tell("child", "item/reasoning/summaryTextDelta", itemId="c2", delta="子线程思考")
        tell("child", "item/commandExecution/outputDelta", itemId="c3", delta="子线程命令")
        tell("child", "item/completed", item={"type": "agentMessage", "id": "c1", "text": "子线程输出"})
        tell("child", "error", error={"message": "子线程出错"})
        tell("child", "turn/completed", turn={"id": "child-1", "status": "completed"})
        self.assertEqual((chat.turn, chat.status), ("turn-1", "busy"))
        chat.send_turn("补充", "s2", None)
        steer = chat.sent[-1]
        self.assertEqual((steer["method"], steer["params"]["threadId"], steer["params"]["expectedTurnId"]), ("turn/steer", "main", "turn-1"))
        chat.stop_turn()
        self.assertEqual(chat.sent[-1]["params"], {"threadId": "main", "turnId": "turn-1"})
        tell("main", "item/completed", item={"type": "agentMessage", "id": "m1", "text": "主轮输出"})
        tell("main", "turn/completed", turn={"id": "turn-1", "status": "failed", "error": {"message": "主轮出错"}})
        events = self.events(chat)
        self.assertEqual([one["end"] for one in events if one["t"] == "turn"], ["failed"])
        self.assertNotIn("子线程", json.dumps(events, ensure_ascii=False))
        self.assertEqual((chat.turn, chat.status), ("", "idle"))

    def test_codex_subagent_requests_are_asked_and_answered(self):
        chat, tell = self.codex_working()
        request = {"method": "item/commandExecution/requestApproval", "params": {"threadId": "child", "command": "ls"}}
        chat.received(dict(request, id=71))
        chat.answer(next(iter(chat.asks)), "allow")
        self.assertEqual(chat.sent[-1], {"id": 71, "result": {"decision": "accept"}})
        self.assertEqual(chat.status, "busy")
        # settled elsewhere: withdrawn, whichever thread it was of
        chat.received(dict(request, id=72))
        tell("child", "serverRequest/resolved", requestId=72)
        self.assertEqual((chat.asks, chat.status), ({}, "busy"))
        # still waiting when the main turn ends: answered later, the conversation waits for the user again
        chat.received(dict(request, id=73))
        tell("main", "turn/completed", turn={"id": "turn-1", "status": "completed"})
        self.assertEqual(chat.status, "confirm")
        chat.answer(next(iter(chat.asks)), "deny")
        self.assertEqual((chat.sent[-1], chat.status), ({"id": 73, "result": {"decision": "decline"}}, "idle"))
        # but not while the next turn is on its way
        chat.received(dict(request, id=74))
        chat.begin_turn("下一句", "s3")
        chat.answer(next(iter(chat.asks)), "deny")
        self.assertEqual(chat.status, "busy")

    def test_codex_events_without_a_thread_and_before_the_thread_is_known(self):
        chat, tell = self.codex_working()
        # older events name no thread: they are the conversation's, except the end of a turn that is not its own
        tell("", "turn/completed", turn={"id": "child-1", "status": "completed"})
        self.assertEqual((chat.turn, chat.status), ("turn-1", "busy"))
        tell("", "item/completed", item={"type": "agentMessage", "id": "m1", "text": "旧事件"})
        self.assertEqual(self.last(chat, "set")["text"], "旧事件")
        tell("", "turn/completed", turn={"id": "turn-1", "status": "completed"})
        self.assertEqual((self.last(chat, "turn")["end"], chat.status), ("done", "idle"))
        # a saved conversation is known by the id it is gone on with before Codex answers; a new one has no turn yet
        chat = self.codex()
        chat.received({"method": "turn/started", "params": {"threadId": "child", "turn": {"id": "child-1"}}})
        self.assertEqual(chat.turn, "")
        chat.session = "main"
        chat.received({"method": "turn/started", "params": {"threadId": "child", "turn": {"id": "child-1"}}})
        self.assertEqual(chat.turn, "")
        chat.received({"method": "turn/started", "params": {"threadId": "main", "turn": {"id": "turn-1"}}})
        self.assertEqual(chat.turn, "turn-1")

    def test_the_report_carries_outcome_and_working_mode_for_a_conversation_only(self):
        chat = self.claude()
        self.assertEqual(agent.chat_fields(chat),
                         {"form": "chat", "said": "", "ask": "", "outcome": "", "working_mode": "",
                          "empty": True, "mode": "full", "model": "", "effort": ""})
        chat.ask("r", "command", "运行命令", "ls", False)
        chat.turn_ended("done")
        fields = agent.chat_fields(chat)
        self.assertEqual((fields["outcome"], fields["working_mode"]), ("done", ""))
        self.assertIn("ls", fields["ask"])
        self.assertEqual(agent.chat_fields(object()), {})        # a plain terminal adds none


class InstallerTests(unittest.TestCase):
    def test_the_installer_copies_every_module_the_agent_imports(self):
        """An installed agent has no repository around it: a module imported but not copied would
        stop it at its first line. Every .py beside agent.py that it imports must be copied."""
        with open(os.path.abspath(agent.__file__), encoding="utf-8") as stream:
            source = stream.read()
        with open(os.path.join(HERE, "install.sh"), encoding="utf-8") as stream:
            script = stream.read()
        imported = re.findall(r"^import ([A-Za-z_]\w*)(?: as \w+)?$", source, re.M)
        local = sorted(name for name in imported if os.path.exists(os.path.join(HERE, name + ".py")))
        self.assertIn("chat_checks", local)
        self.assertIn("ownership", local)
        for name in local:
            with self.subTest(module=name):
                self.assertIn('cp "$repo/agent-linux/%s.py" "$share/%s.py"' % (name, name), script)


class SingletonLock(unittest.TestCase):
    """A second agent on the same data directory must refuse to start (exit 3)."""

    def run_second(self, command_for):
        import fcntl
        data = tempfile.mkdtemp()
        lock = open(os.path.join(data, "agent.lock"), "w")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            proc = subprocess.run(command_for(data), capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 3)
            self.assertIn("已有 agent", proc.stderr.decode("utf-8"))
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()

    def test_python_second_instance_exits_3(self):
        self.run_second(lambda data: [sys.executable, os.path.join(HERE, "agent.py"), "--data", data])


class EnvILocaleFallback(unittest.TestCase):
    """A bare service environment (no LANG) must still yield a UTF-8 locale in the pty."""

    def test_envi_locale_fallback(self):
        tmp = tempfile.mkdtemp(prefix="rcli-envi-")
        project = os.path.join(tmp, "p")
        os.makedirs(project)
        port = free_port()
        base = "http://127.0.0.1:%d" % port
        relay_log = open(os.path.join(tmp, "relay.log"), "w")
        relay = subprocess.Popen(
            [sys.executable, os.path.join(REPO, "relay", "server.py"), "--host", "127.0.0.1",
             "--port", str(port), "--data", os.path.join(tmp, "relay"), "--web", os.path.join(REPO, "web")],
            env={**os.environ, "RCLI_PASSWORD": PASSWORD},
            stdout=subprocess.DEVNULL, stderr=relay_log)
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    break
            except OSError:
                time.sleep(0.1)
        agent = None
        try:
            agent_data = os.path.join(tmp, "agent")
            os.makedirs(agent_data)
            with open(os.path.join(agent_data, "config.json"), "w", encoding="utf-8") as stream:
                json.dump({"Server": base, "RemoteEnabled": True, "RemoteDirs": ["p=" + project]}, stream)
            # a bare service environment: no LANG, no LC_*
            agent = subprocess.Popen(
                [sys.executable, os.path.join(HERE, "agent.py"), "--data", agent_data],
                env={"RCLI_PASSWORD": PASSWORD, "HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin"},
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            token = request("POST", base + "/api/login", {"password": PASSWORD})[1]["token"]
            deadline = time.time() + 30
            while time.time() < deadline:
                view = request("GET", base + "/api/terminal", token=token)[1]
                if view.get("device", {}).get("online"):
                    break
                time.sleep(0.3)
            started = request("POST", base + "/api/terminal",
                              {"id": secrets.token_hex(16), "action": "start", "tool": "shell", "dir": "p"},
                              token=token)[1]
            self.assertIn("terminal", started, started)
            terminal, after, text = started["terminal"], 0, ""
            deadline = time.time() + 30
            while time.time() < deadline and not prompted(text):
                view = request("GET", "%s/api/terminal?terminal=%s&after=%d&wait=2"
                               % (base, terminal, after), token=token)[1]
                for chunk in view.get("chunks", []):
                    text += chunk["data"]
                    after = chunk["seq"]
                time.sleep(0.2)
            request("POST", base + "/api/terminal", {"id": secrets.token_hex(16), "action": "input",
                      "terminal": terminal, "data": "locale | head -1; echo 中文兜底\n"}, token=token)
            deadline = time.time() + 20
            while time.time() < deadline and not ("LANG=" in plain(text) and plain(text).count("中文兜底") >= 2):
                view = request("GET", "%s/api/terminal?terminal=%s&after=%d&wait=2"
                               % (base, terminal, after), token=token)[1]
                for chunk in view.get("chunks", []):
                    text += chunk["data"]
                    after = chunk["seq"]
                time.sleep(0.2)
            p = plain(text)
            self.assertIn("中文兜底", p, "Chinese echo broken")
            self.assertIn("LANG=C.UTF-8", p, "locale fallback did not reach the pty")
        finally:
            for process in (agent, relay):
                if process is not None and process.poll() is None:
                    process.terminate()
            for process in (agent, relay):
                if process is not None:
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
            relay_log.close()
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


class TeamsQuiet(unittest.TestCase):
    """A team member on a pty tool has no turn events of its own: its turn is over when its
    conversation record has gone quiet after growing (agent.Agent.teams_step)."""

    def _bot(self, store):
        live = agent.Live.__new__(agent.Live)
        live.closed, live.session, live.tool, live.dir, live.project = False, "s1", "opencode", "/tmp/demo", "demo"
        bot = agent.Agent.__new__(agent.Agent)
        bot.teams = store
        bot.delegations = agent.delegations_mod.Delegations(None)
        bot.work = threading.RLock()
        bot.team_seen = {}
        bot.team_seen_lock = threading.Lock()
        bot.terminals = {"t1": live}

        class Sessions:
            found = [{"tool": "opencode", "id": "s1", "updated": int((time.time() - 60) * 1000)}]

            @staticmethod
            def read(session, tool, dir_name, dirs):
                return {"messages": [{"role": "assistant", "text": "第一轮完成了"}]}

        bot.sessions = Sessions
        return bot

    def _team(self, store):
        team = agent.teams.Team()
        team.id, team.dir, team.mode, team.goal = "b" * 24, "demo", "review", "写一个加法函数"
        team.tools = ["claude", "opencode"]
        team.state = "running"
        team.members = {"reviewer": "t1"}
        team.awaited = ["reviewer"]
        store.items = [team]
        return team

    def _store(self, said, begun):
        return agent.teams.Teams(os.path.join(tempfile.mkdtemp(), "teams.json"), agent.teams.Hands(
            policy=fake_policy(),
            begin_in=lambda tool, dir_name, words, read, folder=None: begun.append(
                (tool, dir_name, read, words)) or "t%d" % (len(begun) + 1),
            say=lambda terminal, words: said.append((terminal, words)),
            stop=lambda terminal: None, changes=lambda dir_name: "",
            available=lambda: ["claude", "opencode"]))

    def test_a_growing_then_quiet_record_ends_the_turn_with_its_last_answer(self):
        said, begun = [], []
        store = self._store(said, begun)
        team = self._team(store)
        bot = self._bot(store)
        now = time.time()
        bot.sessions.found[0]["updated"] = int((now - 2) * 1000)
        bot.teams_step({"demo": "/tmp"}, now)
        self.assertEqual(said, [])
        self.assertEqual(store.of(team.id).state, "running")

        bot.sessions.found[0]["updated"] = int((now - 60) * 1000)
        bot.teams_step({"demo": "/tmp"}, now)
        self.assertEqual(said, [])
        self.assertEqual(store.of(team.id).state, "running")

        bot.teams_step({"demo": "/tmp"}, now)
        self.assertEqual(store.of(team.id).state, "running")
        self.assertEqual([one[0] for one in begun], ["claude"])
        self.assertIn("审查意见", begun[0][3])

    def test_fresh_dispatched_pty_member_completes_even_after_single_fast_write(self):
        said, begun = [], []
        store = self._store(said, begun)
        team = self._team(store)
        bot = self._bot(store)
        bot.team_seen["t1"] = {"updated": 0, "armed": 0}
        now = time.time()
        bot.sessions.found[0]["updated"] = int((now - 60) * 1000)
        bot.teams_step({"demo": "/tmp"}, now)
        self.assertEqual(begun, [])
        bot.teams_step({"demo": "/tmp"}, now)
        self.assertEqual([one[0] for one in begun], ["claude"])

    def test_a_record_still_growing_does_not_end_the_turn(self):
        said, begun = [], []
        store = self._store(said, begun)
        team = self._team(store)
        bot = self._bot(store)
        now = time.time()
        bot.sessions.found[0]["updated"] = int((now - 5) * 1000)
        bot.teams_step({"demo": "/tmp"}, now)
        bot.sessions.found[0]["updated"] = int((now - 2) * 1000)
        bot.teams_step({"demo": "/tmp"}, now)
        self.assertEqual(said, [])
        self.assertEqual(begun, [])
        self.assertEqual(store.of(team.id).state, "running")


class AgentTeamsAndChatIntegration(unittest.TestCase):
    """Integration checks for Agent.execute() team ops, lock re-entrancy, error propagation,
    Chat MCP/quota wiring, streamed turn_words collection, and read-only auto_ask."""

    def patch_projects(self, bot, cfg, dirs):
        for patcher in (mock.patch.object(agent, "read_config", return_value=cfg),
                        mock.patch.object(bot.projects, "all", return_value=dirs)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_slow_replace_does_not_block_report_or_lose_say(self):
        began = threading.Event()
        opened = []

        class Local(agent.ClaudeChat):
            def run(self, argv):
                pass

            def send(self, message):
                if message.get("type") == "control_request" and self.model == "slow":
                    opened.append(self)
                    began.set()
                    threading.Timer(10, self.ready).start()

            def kill(self):
                self.closed = True

            def dispose(self):
                pass

        with tempfile.TemporaryDirectory() as root, mock.patch.object(agent, "find_tool", return_value=sys.executable), \
                mock.patch.object(agent, "ClaudeChat", Local):
            bot = agent.Agent(root, "")
            dirs, cfg = {"demo": root}, {"RemoteEnabled": True}
            self.patch_projects(bot, cfg, dirs)
            old, other, new = (uuid.uuid4().hex for _ in range(3))
            start = dict(tool="claude", dir="demo", form="chat", mode="read")
            for key in (old, other):
                bot.start_terminal(start, dirs, key)

            def command(action, key, **kw):
                return dict(action=action, id=uuid.uuid4().hex, terminal=key, at=time.time(), **kw)

            def send(op):
                with bot.work:
                    bot.execute(op, cfg, dirs)
                    return bot.completed.get(op["id"], {}).get("error")

            op = command("start", new, **start, model="slow", replace_empty=True, reopen=old)
            worker = threading.Thread(target=send, args=(op,))
            worker.start()
            self.assertTrue(began.wait(2))
            then = time.monotonic()
            bot.report()
            beat = time.monotonic() - then
            say = send(command("say", other, text="other"))
            stop = send(command("stop", other))
            elapsed = time.monotonic() - then
            send(op)
            conflict = send(dict(op, id=uuid.uuid4().hex, terminal=uuid.uuid4().hex))
            first = send(command("say", old, text="first message"))
            worker.join()
            while op["id"] not in bot.completed and time.monotonic() - then < 16:
                time.sleep(.02)
            print("report %.3fs, say + stop by %.3fs" % (beat, elapsed))
            self.assertLess(elapsed, 1)
            self.assertEqual((say, stop, first), ("", "", ""))
            self.assertTrue(conflict and bot.completed[op["id"]]["error"])
            self.assertEqual(len(opened), 1)
            self.assertTrue(opened[0].closed)
            self.assertEqual(set(bot.terminals), {old, other})
            self.assertEqual(bot.terminals[old].recent[0]["text"], "first message")

    def test_replace_starting_chat_then_continue_before_scan(self):
        class Local:
            def run(self, argv):
                self.argv = argv

            def send(self, message):
                if message.get("method") == "thread/start":
                    self.params = message["params"]
                    if self.model == "refused":
                        self.state("ended")
                    else:
                        self.received({"id": message["id"], "result": {"thread": {"id": str(uuid.uuid4())}}})
                if message.get("type") == "control_request":
                    self.received({"type": "control_response", "response": {
                        "request_id": message["request_id"], "subtype": "success"}})
                if message.get("type") == "user":
                    self.question = message["message"]["content"]

            def kill(self):
                self.closed = True

            def dispose(self):
                pass

        class Claude(Local, agent.ClaudeChat):
            pass

        class Codex(Local, agent.CodexChat):
            pass

        with tempfile.TemporaryDirectory() as root, mock.patch.object(agent, "find_tool", return_value=sys.executable), \
                mock.patch.object(agent, "ClaudeChat", Claude), mock.patch.object(agent, "CodexChat", Codex):
            bot = agent.Agent(root, "")
            dirs = {"demo": root}
            cfg = {"RemoteEnabled": True}
            self.patch_projects(bot, cfg, dirs)

            def replace(request, terminal):
                op = dict(request, id=uuid.uuid4().hex, terminal=terminal, action="start", at=time.time())
                with bot.work:
                    bot.execute(op, cfg, dirs)
                until = time.monotonic() + 3
                while op["id"] not in bot.completed and time.monotonic() < until:
                    time.sleep(.01)
                receipt = bot.completed[op["id"]]
                if receipt["error"]:
                    raise agent.OpError(receipt["error"])
                return receipt["result"]

            old, new, last = (uuid.uuid4().hex for _ in range(3))
            bot.start_terminal(dict(tool="claude", dir="demo", form="chat", mode="read"), dirs, old)
            source = bot.terminals[old]
            self.assertTrue(source.session and source.empty)
            # Claude Code begins with Opus where no model was chosen; a named one stays, Codex has its own default
            self.assertEqual(source.model, "opus")
            for asked, expected in ((dict(tool="claude", model=""), "opus"), (dict(tool="claude", model="sonnet"), "sonnet"), (dict(tool="codex"), "")):
                other = uuid.uuid4().hex
                bot.start_terminal(dict(asked, dir="demo", form="chat", mode="read"), dirs, other)
                self.assertEqual(bot.terminals.pop(other).model, expected)
            switch = dict(tool="codex", dir="demo", form="chat", reopen=old, replace_empty=True,
                          model="gpt-6.2-astra", effort="high")
            for bad in (dict(restart=True), dict(session=source.session), dict(worktree=True), dict(model="refused"),
                        dict(model="invalid ?"), dict(mode="bad"), dict(effort="!")):
                with self.assertRaises(agent.OpError):
                    replace(dict(switch, **bad), new)
                self.assertFalse(source.closed)
            for missing in (False, True):
                bot.policy.change('codex', 'manual' if missing else 'off')
                with mock.patch.object(bot.policy, 'find', return_value=None if missing else sys.executable):
                    with self.assertRaisesRegex(agent.OpError, '未安装' if missing else '停用'):
                        replace(switch, new)
                self.assertFalse(source.closed)
                self.assertEqual(list(bot.terminals), [old])
            bot.policy.observe('codex', 'failed', 'login required')
            source.session, source.status = "", "starting"
            self.assertEqual(replace(switch, new), {"replaced_empty": True})
            self.assertEqual(list(bot.terminals), [new])
            chat = bot.terminals[new]
            self.assertTrue(source.closed and chat.empty)
            self.assertEqual(chat.params, {"cwd": root, "sandbox": "read-only", "model": "gpt-6.2-astra",
                                           "config": {"model_reasoning_effort": "high"}})
            previous = chat
            replace(dict(switch, reopen=new, effort="medium"), old)
            self.assertTrue(agent.Marks(root).has("replaced", "codex", previous.session))
            chat = bot.terminals[old]
            self.assertEqual(chat.effort, "medium")
            self.assertFalse(os.path.exists(os.path.join(root, "handovers.json")))
            chat.say("first request")
            chat.item("a", "text", "first answer")
            chat.turn_ended("done")
            chat.state("idle")
            self.assertFalse(agent.chat_fields(chat)["empty"])
            with self.assertRaises(agent.OpError):
                replace(dict(switch, reopen=old), last)
            bot.start_terminal(dict(tool="claude", dir="demo", form="chat", from_tool="codex",
                                    text="continue", **{"from": chat.session}), dirs, last)
            prompt = bot.terminals[last].question
            for part in ("【对话交接】", "first request", "first answer", "continue"):
                self.assertIn(part, prompt)
            self.assertEqual(list(bot.terminals), [last])

    def test_member_resume_forwards_session_and_rejects_busy_or_missing_records(self):
        bot = agent.Agent.__new__(agent.Agent)
        bot.data, bot.work, bot.terminals = "", threading.RLock(), {}
        bot.projects, bot.policy, bot.sessions, bot.peers = mock.Mock(), mock.Mock(), mock.Mock(), mock.Mock()
        bot.projects.all.return_value = {"demo": "/tmp/demo"}
        bot.sessions.open_outside.return_value = False
        bot.open_member = mock.Mock()
        session = str(uuid.uuid4())
        with mock.patch.object(agent, "read_config", return_value={"RemoteEnabled": True}):
            bot.begin_member_in("codex", "demo", "继续", True, session=session)
            self.assertEqual(bot.open_member.call_args.args[5:9], (session, True, "read", None))
            bot.open_member.reset_mock()
            with self.assertRaises(agent.OpError):
                bot.begin_member_in("codex", "demo", "继续", False, session="invalid")
            bot.sessions.open_outside.return_value = True
            with self.assertRaises(agent.OpError):
                bot.begin_member_in("codex", "demo", "继续", False, session=session)
            bot.sessions.open_outside.return_value = False
            bot.sessions.read_folder.side_effect = agent.OpError("missing")
            with self.assertRaises(agent.OpError):
                bot.begin_member_in("opencode", "demo", "继续", False, session="ses_0123456789abcdef")
            bot.open_member.assert_not_called()
            bot.begin_member_in("codex", "demo", "新任务", False, leads=True)
            self.assertEqual(bot.open_member.call_args.args[5:7], ("", False))
            bot.begin_member_in("claude", "demo", "新任务", False, leads=True, model="opus")
            self.assertEqual(bot.open_member.call_args.kwargs["model"], "opus")
            self.assertFalse(bot.peers.offer.call_args.kwargs["child"])

    def test_work_team_actions_route_without_deadlock_and_preserve_errors(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bot = agent.Agent.__new__(agent.Agent)
        bot.data = tmp.name
        bot.work = threading.RLock()
        bot.completed = {}
        bot.reported = set()
        bot.terminals = {}
        bot.team_seen = {}
        bot.team_seen_lock = threading.Lock()
        bot.teams_version = 0
        bot.wakeup = threading.Event()
        bot.last_activity = 0.0
        bot.soon = False
        bot.sessions = agent.Sessions()
        bot.worktrees = agent.worktrees.Worktrees(os.path.join(tmp.name, "worktrees"))
        opened = []

        def fake_begin_in(tool, dir_name, words, read, folder_override=None, model=""):
            with bot.work:
                term_id = uuid.uuid4().hex
                live = agent.Live.__new__(agent.Live)
                live.id, live.project, live.dir, live.tool = term_id, dir_name, folder_override or "/tmp/demo", tool
                live.session, live.status, live.closed, live.closing_at = "", "idle", False, None
                live.model, live.created = model, int(time.time() * 1000)
                live.begin_close = lambda: setattr(live, "closed", True)
                bot.terminals[term_id] = live
                opened.append(term_id)
                return term_id

        bot.teams = agent.teams.Teams(
            os.path.join(tmp.name, "teams.json"),
            agent.teams.Hands(
                policy=fake_policy(),
                begin_in=fake_begin_in,
                say=lambda terminal, words: None,
                stop=lambda terminal: None,
                close=bot.close_member,
                changes=lambda dir_name: "",
                available=lambda: ["claude", "opencode"]),
            error_types=(agent.OpError, agent.teams.OpError, agent.worktrees.OpError, ValueError))
        bot.teams.changed = bot._on_teams_changed

        cfg = {"RemoteEnabled": True}
        dirs = {"demo": "/tmp/demo"}
        now = time.time()
        team_id = "d" * 24
        with bot.work:
            bot.execute({"id": "1" * 24, "action": "work_team_start", "at": now,
                         "item": {"id": team_id, "mode": "review", "dir": "demo",
                                  "goal": "测试协作", "tools": ["claude", "opencode"], "rounds": 2}}, cfg, dirs)
        ack = bot.completed["1" * 24]
        self.assertEqual(ack["error"], "")
        self.assertEqual(ack["result"]["team"]["id"], team_id)
        self.assertEqual(len(opened), 1)
        # Reopening an active team member is refused.
        member_live = bot.terminals[opened[0]]
        self.assertEqual((member_live.tool, member_live.model), ("claude", "opus"))
        member_live.session = str(uuid.uuid4())
        with self.assertRaises(agent.OpError):
            bot.reopening({"reopen": opened[0], "form": "chat"}, "claude", "demo")
        # teams.OpError propagates its own Chinese message through Agent.execute().
        with bot.work:
            bot.execute({"id": "2" * 24, "action": "work_team_remove", "at": now, "team": team_id}, cfg, dirs)
        self.assertIn("请先停止", bot.completed["2" * 24]["error"])
        # Stopping then removing succeeds and closes the member terminal.
        with bot.work:
            bot.execute({"id": "3" * 24, "action": "work_team_stop", "at": now, "team": team_id}, cfg, dirs)
            bot.execute({"id": "4" * 24, "action": "work_team_remove", "at": now, "team": team_id}, cfg, dirs)
        self.assertEqual(bot.completed["3" * 24]["error"], "")
        self.assertEqual(bot.completed["4" * 24]["error"], "")
        self.assertTrue(bot.terminals[opened[0]].closed)

    def test_claude_chat_keeps_mcp_collects_streamed_words_quotas_and_readonly_auto_ask(self):
        sent = []
        heard = []
        done = threading.Event()
        noted = []

        class StubClaude(agent.ClaudeChat):
            def start(self, launcher, session, resume, mode):
                self.message, self.streamed, self.blocks, self.steps, self.said_here, self.requests = "", set(), {}, {}, [], 0
                self.status = "idle"

            def send(self, message):
                sent.append(message)

        mcp = agent.peers_mod.McpServer("remote_ai", "python3", ["agent.py"], "/tmp/mcp.json")
        chat = StubClaude("a" * 32, "demo", "/tmp/demo", "claude", "/usr/bin/claude", lambda: None, "", False, "read", fake_policy(), mcp=mcp)
        self.assertIs(chat.mcp, mcp)
        chat.quotas_note = lambda tool, windows: noted.append((tool, windows))
        chat.turned = lambda how, said: (heard.append((how, said)), done.set())

        chat.received({"type": "rate_limit_event", "rate_limit_info": {
            "unifiedWindows": {"five_hour": {"utilization": 0.35, "resetsAt": 1790000000}}}})
        self.assertEqual(len(noted), 1)
        self.assertEqual(noted[0][0], "claude")
        self.assertEqual(round(noted[0][1][0]["used"]), 35)

        # Built-in MCP ask_ai is auto-allowed without prompting the user.
        chat.received({"type": "control_request", "request_id": "req-mcp",
                       "request": {"subtype": "can_use_tool", "tool_name": "mcp__remote_ai__ask_ai",
                                   "input": {"tool": "codex", "question": "check"}}})
        self.assertEqual(sent[-1]["response"]["response"]["behavior"], "allow")

        # What the owner has answered with yes by itself is not asked; a question still is.
        step = {"type": "control_request", "request_id": "req-own", "request": {"subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "rm -rf build"}}}
        chat.approves = lambda kind: kind == "tool"
        chat.received(step)
        self.assertEqual((sent[-1]["response"]["request_id"], sent[-1]["response"]["response"]["behavior"], chat.asks), ("req-own", "allow", {}))
        chat.received({"type": "control_request", "request_id": "req-question", "request": {"subtype": "can_use_tool", "tool_name": "AskUserQuestion",
                       "input": {"questions": [{"question": "哪一种？", "options": [{"label": "甲"}, {"label": "乙"}]}]}}})
        self.assertEqual(len(chat.asks), 1)
        chat.asks.clear()
        chat.approves = None

        # Read-only auto_ask allows Read and denies Edit.
        chat.auto_ask = True
        chat.received({"type": "control_request", "request_id": "req-read",
                       "request": {"subtype": "can_use_tool", "tool_name": "Read", "input": {"file_path": "a.py"}}})
        self.assertEqual(sent[-1]["response"]["response"]["behavior"], "allow")
        chat.received({"type": "control_request", "request_id": "req-edit",
                       "request": {"subtype": "can_use_tool", "tool_name": "Edit", "input": {"file_path": "a.py"}}})
        self.assertEqual(sent[-1]["response"]["response"]["behavior"], "deny")

        # Streamed text deltas populate turn_words on turn_ended.
        chat.received({"type": "stream_event", "event": {"type": "message_start", "message": {"id": "m1"}}})
        chat.received({"type": "stream_event", "event": {"type": "content_block_start", "index": 0,
                                                         "content_block": {"type": "text", "text": ""}}})
        chat.received({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                                         "delta": {"type": "text_delta", "text": "REVIEW: PASS\n"}}})
        chat.received({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                                         "delta": {"type": "text_delta", "text": "没有问题"}}})
        chat.received({"type": "system", "subtype": "background_tasks_changed", "tasks": [{"task_id": "tests"}]})
        chat.received({"type": "result", "subtype": "success", "is_error": False})
        self.assertEqual(chat.status, "busy")
        self.assertFalse(done.is_set())
        chat.received({"type": "system", "subtype": "background_tasks_changed",
                       "tasks": [{"ambient": True}, {"awaited": True}]})
        chat.received({"type": "result", "subtype": "success", "is_error": False})
        self.assertTrue(done.wait(3))
        self.assertEqual(chat.status, "idle")
        self.assertEqual(heard[-1], ("done", "REVIEW: PASS\n没有问题"))

        # Error text on failure reaches turned() so quota failover works.
        done.clear()
        chat.received({"type": "result", "subtype": "error_during_execution", "is_error": True,
                       "result": "hit your limit"})
        self.assertTrue(done.wait(3))
        self.assertEqual(heard[-1][0], "failed")
        self.assertIn("hit your limit", heard[-1][1])

    def test_codex_chat_collects_delta_settled_words_quotas_and_readonly_commands(self):
        sent = []
        heard = []
        done = threading.Event()
        noted = []

        class StubCodex(agent.CodexChat):
            def start(self, launcher, session, resume, mode):
                self.next, self.waiting, self.turn, self.early, self.thoughts = 0, {}, "", [], set()
                self.status = "idle"

            def send(self, message):
                sent.append(message)

        chat = StubCodex("b" * 32, "demo", "/tmp/demo", "codex", "/usr/bin/codex", lambda: None, "", False, "read", fake_policy())
        chat.quotas_note = lambda tool, windows: noted.append((tool, windows))
        chat.turned = lambda how, said: (heard.append((how, said)), done.set())
        chat.auto_ask = True

        # Read-only commandActions allowed; mutating command and fileChange denied.
        chat.requested(1, "item/commandExecution/requestApproval",
                       {"commandActions": [{"type": "read", "command": "cat a.py"}]})
        self.assertEqual(sent[-1]["result"]["decision"], "accept")
        chat.requested(2, "item/commandExecution/requestApproval",
                       {"commandActions": [{"type": "unknown", "command": "rm -rf foo"}]})
        self.assertEqual(sent[-1]["result"]["decision"], "decline")
        chat.requested(3, "item/fileChange/requestApproval", {"reason": "edit"})
        self.assertEqual(sent[-1]["result"]["decision"], "decline")

        # Quota push updates quotas_note.
        chat.received({"method": "account/rateLimits/updated", "params": {
            "rateLimits": {"primary": {"usedPercent": 55, "windowDurationMins": 300, "resetsAt": 1790000000}}}})
        self.assertEqual(len(noted), 1)
        self.assertEqual(noted[0][1][0]["name"], "five_hour")

        # Agent message deltas & completed settlement reach turned().
        chat.received({"method": "turn/started", "params": {"turn": {"id": "turn-1"}}})
        chat.received({"method": "item/started", "params": {"item": {"type": "agentMessage", "id": "a1", "text": ""}}})
        chat.received({"method": "item/agentMessage/delta", "params": {"itemId": "a1", "delta": "ASSIGN opencode: "}})
        chat.received({"method": "item/agentMessage/delta", "params": {"itemId": "a1", "delta": "实现功能"}})
        chat.received({"method": "item/completed", "params": {"item": {"type": "agentMessage", "id": "a1", "text": "ASSIGN opencode: 实现功能"}}})
        chat.received({"method": "turn/completed", "params": {"turn": {"id": "turn-1", "status": "completed"}}})
        self.assertTrue(done.wait(3))
        self.assertEqual(heard[-1], ("done", "ASSIGN opencode: 实现功能"))


class HandoversTests(unittest.TestCase):
    def test_handover_store_threads_migration_and_split_visits(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "data")
            os.makedirs(data)

            store = agent.Handovers(data)
            s1 = "11111111-2222-3333-4444-555555555555"
            s2 = "019a0000-0000-7000-8000-000000000002"
            s3 = "22222222-3333-4444-5555-666666666666"
            other = "33333333-4444-5555-6666-777777777777"
            self.assertTrue(store.add("codex", s2, "claude", s1, "最初的标题"))
            # Switch back to Claude(s1), then back to Codex(s2) again: A -> B -> A -> B
            self.assertTrue(store.add("claude", s1, "codex", s2, "忽略新标题"))
            self.assertEqual(store.title("claude", s1), "最初的标题")
            self.assertFalse(store.gone_on("claude", s1))
            self.assertTrue(store.gone_on("codex", s2))
            self.assertEqual(store.previous_session("claude", s1, "codex"), s2)
            self.assertTrue(store.add("codex", s2, "claude", s1, "忽略"))
            self.assertEqual(
                store.turns_of("codex", s2),
                [{"tool": "claude", "session": s1}, {"tool": "codex", "session": s2},
                 {"tool": "claude", "session": s1}, {"tool": "codex", "session": s2}],
            )
            self.assertTrue(store.gone_on("claude", s1))
            self.assertFalse(store.gone_on("codex", s2))
            self.assertEqual(store.previous_session("codex", s2, "claude"), s1)
            # Adjacent repeat, branch from non-tail, and cross-thread collision are rejected.
            self.assertFalse(store.add("codex", s2, "codex", s2, "self"))
            self.assertFalse(store.add("claude", s3, "claude", s1, "non-tail"))
            self.assertFalse(store.add("claude", s1, "claude", other, "collision"))
            reloaded = agent.Handovers(data)
            self.assertEqual(reloaded.title("codex", s2), "最初的标题")
            self.assertEqual(len(reloaded.turns_of("codex", s2)), 4)

            # v1 `links` JSON migrates cleanly into v2 `threads`.
            v1_dir = os.path.join(tmp, "v1")
            os.makedirs(v1_dir)
            with open(os.path.join(v1_dir, "handovers.json"), "w", encoding="utf-8") as fp:
                json.dump({"links": [
                    {"tool": "codex", "session": s2, "from_tool": "claude", "from": s1, "title": "旧版标题"},
                    {"tool": "claude", "session": s3, "from_tool": "codex", "from": s2, "title": "二段标题"},
                ]}, fp, ensure_ascii=False)
            migrated = agent.Handovers(v1_dir)
            self.assertEqual(migrated.title("claude", s3), "旧版标题")
            self.assertEqual(
                migrated.turns_of("claude", s3),
                [{"tool": "claude", "session": s1}, {"tool": "codex", "session": s2}, {"tool": "claude", "session": s3}],
            )
            self.assertTrue(migrated.gone_on("codex", s2))
            self.assertEqual(migrated.previous_session("claude", s3, "claude"), s1)

            # split_visits edge cases + helpers
            self.assertEqual(agent.strip_handover_ask("【对话交接】摘要\n\n【现在的要求】\n继续做"), "继续做")
            self.assertEqual(agent.strip_handover_ask("普通问题"), "普通问题")
            m0 = {"role": "user", "text": "普通问题"}
            a0 = {"role": "assistant", "text": "回答0"}
            m1 = {"role": "user", "text": "【对话交接】上段\n\n【现在的要求】\n回切"}
            a1 = {"role": "assistant", "text": "回答1"}
            m2 = {"role": "user", "text": "【对话交接】再切\n\n【现在的要求】\n再回"}
            self.assertEqual(agent.split_visits([m0, a0, m1, a1], 2, False), [[m0, a0], [m1, a1]])
            self.assertEqual(agent.split_visits([m0, a0], 2, False, False), [[m0, a0], []])
            self.assertEqual(agent.split_visits([m1, a1], 2, False, False), [[], [m1, a1]])
            self.assertEqual(agent.split_visits([m1, a1], 2, True, True), [[], [m1, a1]])
            self.assertEqual(agent.split_visits([m1, a1], 2, True, False), [[m1, a1], []])
            self.assertEqual(agent.split_visits([m0, m1, m2], 2, False), [[m0], [m1, m2]])

    def test_handover_sessions_round_trip_recall_delta_and_stamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "data")
            home = os.path.join(tmp, "home")
            proj = os.path.join(tmp, "proj")
            os.makedirs(data)
            os.makedirs(proj)

            store = agent.Handovers(data)
            s1 = "11111111-2222-3333-4444-555555555555"
            s2 = "019a0000-0000-7000-8000-000000000002"
            store.add("codex", s2, "claude", s1, "结算页问题")

            cdir = os.path.join(home, ".claude", "projects", re.sub("[^a-zA-Z0-9]", "-", proj))
            xdir = os.path.join(home, ".codex", "sessions", "2026", "11", "27")
            os.makedirs(cdir)
            os.makedirs(xdir)
            cfile = os.path.join(cdir, s1 + ".jsonl")
            xfile = os.path.join(xdir, "rollout-2026-11-27T10-00-00-" + s2 + ".jsonl")
            with open(cfile, "w", encoding="utf-8") as fp:
                fp.write(json.dumps({"type": "user", "message": {"role": "user", "content": "结算页小数错了"}}, ensure_ascii=False) + "\n")
                fp.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "已定位到格式函数。"}]}}, ensure_ascii=False) + "\n")
                fp.write(json.dumps({"type": "ai-title", "aiTitle": "结算页问题", "sessionId": s1}, ensure_ascii=False) + "\n")
            with open(xfile, "w", encoding="utf-8") as fp:
                fp.write(json.dumps({"type": "session_meta", "payload": {"id": s2, "cwd": proj}}, ensure_ascii=False) + "\n")
                fp.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"text": "【对话交接】摘要\n\n【现在的要求】\n继续检查优惠券"}]}}, ensure_ascii=False) + "\n")
                fp.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"text": "优惠券也改好了。"}]}}, ensure_ascii=False) + "\n")

            sessions = agent.Sessions(None, store)
            sessions.home = home
            found = sessions.scan({"demo": proj}, [])
            self.assertEqual([(s["tool"], s["id"], s["title"]) for s in found], [("codex", s2, "结算页问题")])

            # Switch back from Codex(s2) to Claude(s1): delta contains only Codex(s2)'s turn.
            delta, between = sessions.delta_messages(s2, "codex", "claude", s1, "demo", {"demo": proj})
            self.assertEqual(between, ["codex"])
            self.assertEqual([m["role"] for m in delta], ["user", "assistant"])
            rbrief = agent.resume_handover(found[0], between, delta)
            self.assertTrue(rbrief.startswith("【对话交接】上面你暂停之后，我切到 Codex"))
            self.assertIn("这段期间我的要求：\n继续检查优惠券", rbrief)
            self.assertIn("对方最后的回答：\n优惠券也改好了。", rbrief)
            self.assertNotIn("结算页小数错了", rbrief)

            # Complete round-trip: Claude(s1) gets visit 1 appended and becomes active in scan.
            with open(cfile, "a", encoding="utf-8") as fp:
                fp.write(json.dumps({"type": "user", "message": {"role": "user", "content": rbrief + "\n\n【现在的要求】\n回到 Claude 汇总确认"}}, ensure_ascii=False) + "\n")
                fp.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "已汇总确认。"}]}}, ensure_ascii=False) + "\n")
            store.add("claude", s1, "codex", s2, "结算页问题")
            found2 = sessions.scan({"demo": proj}, [])
            self.assertEqual([(s["tool"], s["id"], s["title"]) for s in found2], [("claude", s1, "结算页问题")])

            msgs, _ = sessions.line_messages(s1, "claude", "demo", {"demo": proj})
            self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "switch", "user", "assistant", "switch", "user", "assistant"])
            self.assertEqual(msgs[2], {"role": "switch", "tool": "codex", "text": "Codex"})
            self.assertEqual(msgs[5], {"role": "switch", "tool": "claude", "text": "Claude Code"})
            self.assertEqual(msgs[1]["text"], "已定位到格式函数。")
            self.assertEqual(msgs[4]["text"], "优惠券也改好了。")
            self.assertEqual(msgs[7]["text"], "已汇总确认。")

            read1 = sessions.read(s1, "claude", "demo", {"demo": proj})
            same_check = sessions.read(s1, "claude", "demo", {"demo": proj}, since=read1["stamp"])
            self.assertTrue(same_check.get("same"))
            # Touching the earlier Codex file invalidates the combined multi-file stamp.
            with open(xfile, "a", encoding="utf-8") as fp:
                fp.write(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"text": "补充一条备注"}]}}, ensure_ascii=False) + "\n")
            read2 = sessions.read(s1, "claude", "demo", {"demo": proj}, since=read1["stamp"])
            self.assertFalse(read2.get("same"))
            self.assertNotEqual(read2["stamp"], read1["stamp"])

            # Delta for switching from Claude(s1) back to Codex(s2) now includes only Claude's visit 1.
            delta_back, between_back = sessions.delta_messages(s1, "claude", "codex", s2, "demo", {"demo": proj})
            self.assertEqual(between_back, ["claude"])
            self.assertEqual([m["text"] for m in delta_back if m["role"] == "assistant"], ["已汇总确认。"])


class LeadWiring(unittest.TestCase):
    """A leader and its members through the agent itself: the task tools offered to the leader's conversation, a member
    run as a conversation and one in a terminal, and each result told as its turn ends (agent.Agent.heard)."""

    class Spoken(agent.Chat):
        """A conversation without its tool's program: what is said to it is kept."""

        def __init__(self, terminal_id, project, cwd, tool, launcher, wake, session, resume, mode, policy, mcp=None, model="", effort=""):
            self.id, self.project, self.dir, self.tool, self.session, self.status = terminal_id, project, cwd, tool, session, "idle"
            self.mode, self.mcp, self.resume, self.words, self.cards = mode, mcp, resume, [], []
            self.model, self.effort = model, effort
            self.gate, self.closed, self.closing_at, self.created = threading.RLock(), False, None, 0
            self.limit_failure = self.halting = False
            self.asks, self.request_number = {}, 1
            self.turned = self.on_ask = self.on_session = self.on_close = None

        def say(self, text, attachments=None):
            self.status = "busy"
            self.words.append(text)

        def event(self, **card):
            self.cards.append(card)

        def stop_turn(self):
            pass

        def begin_close(self):
            self.closed = True

        def ends(self, said, how="done"):
            self.status = "idle"
            self.turned(how, said)

    class Typed(agent.Live):
        def __init__(self, terminal_id, project, cwd, cols, rows, argv, wake, tool="", session=""):
            self.id, self.project, self.dir, self.tool, self.session = terminal_id, project, cwd, tool, session
            self.argv, self.closed, self.closing_at, self.created, self.status, self.brackets = argv, False, None, 0, "", False
            self.last_out_at, self.typed, self.on_close = 1.0, [], None

        def write(self, data):
            self.typed.append(data)

        def begin_close(self):
            self.closed = True

    def played(self):
        """The program with one project, its conversations played; and the project's folder."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        place = os.path.join(folder.name, "demo")
        os.makedirs(place)
        for name, stand in (("read_config", lambda _: {"RemoteEnabled": True}), ("open_chat", self.Spoken), ("Live", self.Typed), ("find_tool", lambda tool: sys.executable if tool in ("claude", "codex", "opencode") else None)):
            before = getattr(agent, name)
            setattr(agent, name, stand)
            self.addCleanup(setattr, agent, name, before)
        bot = agent.Agent(folder.name, "")
        self.addCleanup(bot.peers.dispose_all)
        bot.projects.all = lambda cfg: {"demo": place}
        return bot, place

    def test_a_robot_begins_its_conversation_and_commands_another_ai(self):
        bot, place = self.played()
        dirs = {"demo": place}
        ask = lambda chat, name, **args: bot.peers.handle_request({"op": "task", "token": chat.mcp.args[-1], "name": name, "args": args})
        item = {"id": "a" * 32, "name": "夜间分工", "tool": "codex", "dir": "demo", "text": "做完第一件待办。", "kind": "daily", "time": "03:00", "crew": ["claude"], "on": True}
        with self.assertRaisesRegex(agent.OpError, "目录未获允许"):
            bot.owner_work("work_robot_set", {"item": dict(item, dir="other")}, dirs)
        self.assertEqual(bot.owner_work("work_robot_set", {"item": item}, dirs)["robot"]["state"], "idle")
        self.assertEqual(bot.owner_work("work_robot_run", {"robot": item["id"]}, dirs)["robot"]["state"], "running")
        with self.assertRaisesRegex(agent.OpError, "正在执行"):
            bot.owner_work("work_robot_run", {"robot": item["id"]}, dirs)
        shown = lambda: bot.owner_work("work_robots", {}, dirs)["robots"][0]
        chat = bot.terminals[shown()["last"]["terminal"]]
        self.assertIn("做完第一件待办。", chat.words[0])
        self.assertIn("delegate_task", chat.words[0])
        # only whom its owner named may be given work, and the run waits for what was given out
        self.assertTrue(ask(chat, "delegate_task", task="写接口", title="接口", tool="claude")["ok"])
        member = next(live for live in bot.terminals.values() if live is not chat)
        self.assertEqual((chat.model, member.model), ("", "opus"))      # (Codex keeps its own default)
        chat.ends("已派出。")
        self.assertEqual(shown()["state"], "running")
        member.ends("接口好了")
        self.assertIn("接口好了", chat.words[-1])
        chat.ends("待办已完成，接口通过检查。")
        run = bot.owner_work("work_robot_runs", {"robot": item["id"]}, dirs)["runs"][0]
        self.assertEqual((shown()["state"], run["state"], run["result"], chat.closed), ("idle", "done", "待办已完成，接口通过检查。", False))
        # one with nothing to tell closes its conversation; the one left open before goes too
        bot.owner_work("work_robot_set", {"item": dict(item, crew=[], quiet=True, read=True)}, dirs)
        bot.owner_work("work_robot_run", {"robot": item["id"]}, dirs)
        again = bot.terminals[shown()["last"]["terminal"]]
        self.assertTrue(chat.closed)
        self.assertNotIn("delegate_task", again.words[0])
        again.ends("NO_REPLY")
        self.assertEqual((shown()["last"]["state"], again.closed), ("quiet", True))
        bot.owner_work("work_robot_remove", {"robot": item["id"]}, dirs)
        self.assertEqual(bot.owner_work("work_robots", {}, dirs)["robots"], [])

    def test_child_pty_exit_resumes_original_assignment(self):
        bot, place = self.played()
        team = bot.owner_work("work_team_start", {"item": {"id": "d" * 24, "mode": "lead", "dir": "demo", "goal": "核对项目",
                                                          "tools": ["codex", "opencode"]}}, {"demo": place})["team"]
        leader = bot.terminals[team["members"]["leader"]]
        reply = bot.delegations.start(leader.id, "codex", {"tool": "opencode", "task": "核对原始要求"})
        self.assertTrue(reply["ok"], reply)
        old = bot.terminals[reply["terminal"]]
        old.closed = True
        bot.teams_step({"demo": place}, time.time())
        task = bot.delegations.given(leader.id)[0]
        self.assertEqual(task["state"], "running")
        self.assertNotEqual(task["child"], old.id)
        self.assertEqual(bot.terminals[task["child"]].session, old.session)
        self.assertEqual(task["interruptions"], 1)

    def test_a_leader_gives_work_to_a_conversation_and_to_a_terminal(self):
        bot, place = self.played()
        team = bot.owner_work("work_team_start", {"item": {"id": "d" * 24, "mode": "lead", "dir": "demo", "goal": "修好购物车",
                                                           "tools": ["codex", "claude", "opencode"]}}, {"demo": place})["team"]
        leader = bot.terminals[team["members"]["leader"]]
        ask = lambda chat, name, **args: bot.peers.handle_request({"op": "task", "token": chat.mcp.args[-1], "name": name, "args": args})
        offered = next(t for t in bot.peers.handle_request({"op": "list", "token": leader.mcp.args[-1]})["tools"] if t["name"] == "delegate_task")
        self.assertEqual(offered["inputSchema"]["properties"]["tool"]["enum"], ["claude", "opencode"])
        for tool in ("claude", "opencode"):
            self.assertTrue(ask(leader, "delegate_task", task="做 " + tool, title=tool, tool=tool)["ok"])
        shown = lambda: bot.owner_work("work_teams", {}, {})["teams"][0]
        first, second = (bot.terminals[task["terminal"]] for task in shown()["tasks"])
        self.assertIn("不能派出子任务", ask(first, "delegate_task", task="再派")["error"])
        self.assertEqual(bot.task_of(first.id, "parent"), leader.id)
        self.assertEqual((leader.model, first.model), ("", "opus"))
        leader.ends("已派出。")
        self.assertEqual((shown()["state"], shown()["phase"]), ("running", "members"))
        first.ends("接口好了")
        self.assertIn("接口好了", leader.words[-1])
        self.assertTrue(first.closed)
        self.assertEqual((shown()["phase"], leader.cards[-1]["state"]), ("", "completed"))
        leader.ends("等另一位。")
        # the member in a terminal: its record grows, then is quiet
        now = time.time()
        bot.sessions.updated_in_folder = lambda session, tool, cwd: int((now - 60) * 1000)
        bot.sessions.read_folder = lambda session, tool, cwd: ({"messages": [{"role": "assistant", "text": "页面好了"}]}, None)
        bot.teams_step({"demo": place}, now)
        bot.teams_step({"demo": place}, now)
        self.assertIn("页面好了", leader.words[-1])
        self.assertTrue(second.closed)
        # more for the first: in the conversation it had
        done = next(task for task in shown()["tasks"] if task["tool"] == "claude")
        self.assertTrue(ask(leader, "task_send", task_id=done["task_id"], message="补测试")["ok"])
        again = bot.terminals[next(task["child"] for task in bot.delegations.given(leader.id) if task["tool"] == "claude")]
        self.assertEqual((again.resume, again.session, again.model), (True, first.session, "opus"))
        self.assertIn("补测试", again.words[0])
        again.ends("补好了")
        leader.ends("看过页面了。")
        self.assertEqual((shown()["state"], "补好了" in leader.words[-1]), ("running", True))
        leader.ends("都好了，检查通过。")
        self.assertEqual((shown()["state"], shown()["note"]), ("done", "都好了，检查通过。"))


if __name__ == "__main__":
    unittest.main()


class TeamsQuiet(unittest.TestCase):
    """A team member on a pty tool has no turn events of its own: its turn is over when its
    conversation record has gone quiet after growing (agent.Agent.teams_step)."""

    def _bot(self, store, said, begun):
        live = agent.Live.__new__(agent.Live)
        live.closed, live.session, live.tool, live.project = False, "s1", "opencode", "demo"
        bot = agent.Agent.__new__(agent.Agent)
        bot.teams = store
        bot.delegations = agent.delegations_mod.Delegations(None)
        bot.robots = agent.robots.Robots(os.path.join(tempfile.mkdtemp(), "robots.json"), None, None)
        bot.team_seen = {}
        bot.team_seen_lock = threading.RLock()
        bot.terminals = {"t1": live}
        bot.work = threading.RLock()

        class Sessions:
            found = [{"tool": "opencode", "id": "s1", "updated": int((time.time() - 60) * 1000)}]

            @staticmethod
            def read(session, tool, dir_name, dirs):
                return {"messages": [{"role": "assistant", "text": "第一轮完成了"}]}

        bot.sessions = Sessions
        return bot

    def _team(self, store):
        team = agent.teams.Team()
        team.id, team.dir, team.mode, team.goal = "b" * 24, "demo", "review", "写一个加法函数"
        team.tools = ["claude", "opencode"]
        team.state = "running"
        team.members = {"reviewer": "t1"}
        team.awaited = ["reviewer"]
        store.items = [team]
        return team

    def _store(self, said, begun):
        return agent.teams.Teams(os.path.join(tempfile.mkdtemp(), "teams.json"), agent.teams.Hands(
            policy=fake_policy(),
            begin_in=lambda tool, dir_name, words, read, folder=None, model="": begun.append(
                (tool, dir_name, read, words, model)) or "t%d" % (len(begun)),
            say=lambda terminal, words: said.append((terminal, words)),
            stop=lambda terminal: None, changes=lambda dir_name: "",
            available=lambda: ["claude", "opencode"]))

    def test_a_team_without_a_chosen_project_is_refused(self):
        """Only Windows finds the project by itself: here nothing may begin in some project the owner did not choose."""
        said, begun = [], []
        store = self._store(said, begun)
        item = {"id": "c" * 24, "mode": "review", "goal": "在线观影", "tools": ["claude", "opencode"]}
        with self.assertRaisesRegex(agent.teams.OpError, "请选择项目"):
            store.start(dict(item, auto_dir=True))
        self.assertEqual((begun, store.items), ([], []))
        store.start(dict(item, dir="demo", auto_dir=False))
        self.assertEqual([one[1] for one in begun], ["demo"])

    def test_a_growing_then_quiet_record_ends_the_turn_with_its_last_answer(self):
        said, begun = [], []
        store = self._store(said, begun)
        team = self._team(store)
        bot = self._bot(store, said, begun)
        now = time.time()
        bot.sessions.found[0]["updated"] = int((now - 2) * 1000)
        bot.teams_step({"demo": "/tmp"}, now)                   # first look: a baseline, nothing yet
        self.assertEqual(said, [])
        self.assertEqual(store.of(team.id).state, "running")

        # it wrote once more, and its record has been quiet for longer than the turn window
        bot.sessions.found[0]["updated"] = int((now - 60) * 1000)
        bot.teams_step({"demo": "/tmp"}, now)
        self.assertEqual(said, [])
        self.assertEqual(store.of(team.id).state, "running")

        bot.teams_step({"demo": "/tmp"}, now)                   # still quiet: the turn is over
        self.assertEqual(store.of(team.id).state, "running")    # the review now goes to the writer
        self.assertEqual([(one[0], one[4]) for one in begun], [("claude", "opus")])  # the writer is begun anew for round 2
        self.assertIn("审查意见", begun[0][3])

    def test_a_record_still_growing_does_not_end_the_turn(self):
        said, begun = [], []
        store = self._store(said, begun)
        team = self._team(store)
        bot = self._bot(store, said, begun)
        now = time.time()
        bot.sessions.found[0]["updated"] = int((now - 5) * 1000)
        bot.teams_step({"demo": "/tmp"}, now)                   # first look
        bot.sessions.found[0]["updated"] = int((now - 2) * 1000)
        bot.teams_step({"demo": "/tmp"}, now)                   # it grew again: the turn is at hand
        self.assertEqual(said, [])
        self.assertEqual(begun, [])
        self.assertEqual(store.of(team.id).state, "running")
