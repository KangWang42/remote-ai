"""Tests for agent-linux/ownership.py: when a conversation a program on this computer holds
open may be ended from the phone, and that nothing is ended by its name alone.

    python3 -m unittest discover -s agent-linux -p "test_*.py"
"""
import os
import subprocess
import sys
import time
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import agent  # noqa: E402
import ownership  # noqa: E402


def proc(pid, ppid=1, argv=None, cwd="/work", comm="", state="S", start=None):
    """One process as /proc would tell it, for a test."""
    argv = [str(one) for one in (argv or [])]
    return ownership.Proc(pid, ppid, state, str(start if start is not None else pid * 100),
                          argv, comm or (os.path.basename(argv[0]) if argv else "x"), cwd)


def procs(*ones):
    return {one.pid: one for one in ones}


class Names(unittest.TestCase):
    def test_flag_and_equals_forms(self):
        argv = ["opencode", "-s", "ses_1", "--session-id=abc", "--resume", "def", "x"]
        self.assertEqual(sorted(ownership.names(argv)), ["abc", "def", "ses_1"])

    def test_no_session_named(self):
        self.assertEqual(ownership.names(["claude", "--model", "opus"]), [])

    def test_shared_service(self):
        for argv in (["codex", "app-server"], ["qoder", "--acp"], ["claude", "mcp-server"],
                     ["opencode", "--mode", "rpc"], ["x", "acp"]):
            self.assertTrue(ownership.shared_service(argv), argv)
        self.assertFalse(ownership.shared_service(["opencode", "-s", "ses_1"]))
        self.assertFalse(ownership.shared_service(["codex", "--mode", "full"]))


class Verdict(unittest.TestCase):
    def check(self, procs_, tool, session, folder, pid, evidence="arg", holders=None, self_pid=99999):
        return ownership.verdict(procs_, tool, session, folder, pid, evidence, holders, self_pid)

    def test_single_verified_holder_is_taken(self):
        one = proc(100, argv=["/usr/bin/opencode", "-s", "ses_1"], cwd="/work")
        got = self.check(procs(one), "opencode", "SES_1", "/work", 100, "arg", [100])
        self.assertTrue(got["can_takeover"])
        self.assertEqual((got["pid"], got["start"]), (100, "10000"))

    def test_record_evidence_needs_no_flag(self):
        one = proc(100, argv=["claude"], comm="claude", cwd="/work")
        got = self.check(procs(one), "claude", "11111111-2222-3333-4444-555555555555", "/work", 100, "record", [100])
        self.assertTrue(got["can_takeover"])

    def test_shared_daemon_is_refused(self):
        one = proc(100, argv=["codex", "app-server"], comm="codex", cwd="/work")
        got = self.check(procs(one), "codex", "s-1", "/work", 100, "fd", [100])
        self.assertFalse(got["can_takeover"])
        self.assertIn("共用", got["takeover_reason"])

    def test_two_independent_holders_are_refused(self):
        one, two = proc(100, argv=["claude"], comm="claude"), proc(200, argv=["claude"], comm="claude")
        got = self.check(procs(one, two), "claude", "s-1", "/work", 100, "record", [100, 200])
        self.assertFalse(got["can_takeover"])
        self.assertIn("多个程序", got["takeover_reason"])

    def test_wrapper_and_child_are_one_holder(self):
        one = proc(100, argv=["claude"], comm="claude")
        two = proc(101, ppid=100, argv=["node", "claude.js"], comm="node")
        got = self.check(procs(one, two), "claude", "s-1", "/work", 100, "record", [100, 101])
        self.assertTrue(got["can_takeover"])
        self.assertEqual(got["pid"], 100)              # the outer one is ended, its child with it

    def test_a_program_that_left_is_refused(self):
        got = self.check({}, "claude", "s-1", "/work", 100, "record", [100])
        self.assertFalse(got["can_takeover"])
        self.assertIn("退出", got["takeover_reason"])

    def test_no_holder_at_all_is_refused(self):
        got = self.check({}, "claude", "s-1", "/work", 0, "record", [])
        self.assertFalse(got["can_takeover"])

    def test_another_tool_is_not_this_conversation(self):
        one = proc(100, argv=["python3", "tool.py"], comm="python3", cwd="/work")
        got = self.check(procs(one), "claude", "s-1", "/work", 100, "record", [100])
        self.assertFalse(got["can_takeover"])
        self.assertFalse(got["ownership_known"])

    def test_another_folder_is_unknown(self):
        one = proc(100, argv=["claude"], comm="claude", cwd="/elsewhere")
        got = self.check(procs(one), "claude", "s-1", "/work", 100, "record", [100])
        self.assertFalse(got["can_takeover"])
        self.assertFalse(got["ownership_known"])

    def test_this_agent_and_its_ancestors_are_refused(self):
        one = proc(200, argv=["claude"], comm="claude")
        me = proc(300, ppid=200, argv=["python3", "agent.py"])
        got = self.check(procs(one, me), "claude", "s-1", "/work", 200, "record", [200], self_pid=300)
        self.assertFalse(got["can_takeover"])
        self.assertIn("本程序", got["takeover_reason"])

    def test_flag_of_another_conversation_is_refused(self):
        one = proc(100, argv=["opencode", "-s", "ses_2"], cwd="/work")
        got = self.check(procs(one), "opencode", "ses_1", "/work", 100, "arg", [100])
        self.assertFalse(got["can_takeover"])
        self.assertIn("没有使用", got["takeover_reason"])

    def test_a_record_naming_another_conversation_is_refused(self):
        one = proc(100, argv=["claude", "--resume", "other"], comm="claude", cwd="/work")
        got = self.check(procs(one), "claude", "s-1", "/work", 100, "record", [100])
        self.assertFalse(got["can_takeover"])
        self.assertIn("另一段", got["takeover_reason"])

    def test_bare_pi_is_unknown(self):
        one = proc(100, argv=["pi"], comm="pi", cwd="/work")
        got = self.check(procs(one), "pi", "s-1", "/work", 100, "bare", [100])
        self.assertFalse(got["can_takeover"])
        self.assertFalse(got["ownership_known"])

    def test_a_zombie_holds_nothing(self):
        one = proc(100, argv=["claude"], comm="claude", state="Z")
        got = self.check(procs(one), "claude", "s-1", "/work", 100, "record", [100])
        self.assertFalse(got["can_takeover"])


class Ending(unittest.TestCase):
    def test_end_asks_first_and_confirms_it_left(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            time.sleep(0.05)
            seen = ownership.processes()
            self.assertIn(child.pid, seen)
            ok, why = ownership.end(seen, child.pid, seen[child.pid].start, grace=3.0, force=2.0)
            self.assertTrue(ok, why)
            child.wait(timeout=5)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

    def test_a_reused_pid_is_never_signalled(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            time.sleep(0.05)
            seen = ownership.processes()
            ok, why = ownership.end(seen, child.pid, "not-this-start", grace=1.0, force=1.0)
            self.assertFalse(ok)
            self.assertIn("退出", why)
            self.assertIsNone(child.poll())            # still running: nothing was sent
        finally:
            child.kill()
            child.wait()

    def test_nothing_at_all_is_not_ended(self):
        ok, _ = ownership.end({}, 1, "1")
        self.assertFalse(ok)


class SessionsEntry(unittest.TestCase):
    """The scan's entry carries what the phone needs: ways.end, can_takeover, the reason."""

    def entry(self, session, tool, live, owner=None, procs_=None, folder="/work"):
        sessions = agent.Sessions()
        sessions.procs = procs_ or {}
        info = SimpleNamespace(st_mtime=1000.0, st_size=0)
        return sessions, sessions._entry(session, tool, "proj", "title", info, live, folder, owner=owner)

    def test_live_verified_holder_is_takeable(self):
        one = proc(100, argv=["claude"], comm="claude", cwd="/work")
        sessions, got = self.entry("s-1", "claude", True, owner={
            "pid": 100, "start": "10000", "evidence": "record", "folder": "/work", "holders": [100]},
            procs_=procs(one))
        self.assertTrue(got["live"])
        self.assertTrue(got["can_takeover"])
        self.assertEqual(got["ways"]["end"], "process")
        self.assertIsNone(got["why"])
        self.assertEqual(sessions.owners["claude\ns-1"]["pid"], 100)

    def test_live_shared_daemon_is_listed_open_but_not_ended(self):
        one = proc(100, argv=["codex", "app-server"], comm="codex", cwd="/work")
        sessions, got = self.entry("s-1", "codex", True, owner={
            "pid": 100, "start": "10000", "evidence": "fd", "folder": "/work", "holders": [100]},
            procs_=procs(one))
        self.assertTrue(got["live"])
        self.assertFalse(got["can_takeover"])
        self.assertEqual(got["ways"]["end"], "")
        self.assertIn("共用", got["why"]["end"])
        self.assertNotIn("codex\ns-1", sessions.owners)

    def test_not_live_has_no_ways(self):
        _, got = self.entry("s-1", "claude", False)
        self.assertFalse(got["live"])
        self.assertIsNone(got["ways"])
        self.assertEqual(got["takeover_reason"], "")


class EndExternal(unittest.TestCase):
    """session_end re-checks /proc and refuses every path that is not the verified holder."""

    def sessions_with(self, procs_, evidence="record", folder="/work", pid=100):
        sessions = agent.Sessions()
        sessions.procs = procs_
        sessions.owners["claude\ns-1"] = {"pid": pid, "start": "10000", "evidence": evidence,
                                         "folder": folder, "holders": [pid]}
        sessions.found = [{"id": "s-1", "tool": "claude", "live": True, "now": True, "host": "cli",
                           "can_takeover": True, "takeover_reason": "",
                           "ways": {"say": "", "stop": "", "answer": "", "end": "process"}, "why": None}]
        return sessions

    def test_no_verified_holder_is_refused(self):
        sessions = agent.Sessions()
        with self.assertRaises(agent.OpError) as caught:
            sessions.end_external("claude", "s-1")
        self.assertIn("刷新", str(caught.exception))

    def test_a_program_that_left_is_refused(self):
        sessions = self.sessions_with(procs(proc(100, argv=["claude"], comm="claude")))
        with mock.patch.object(ownership, "processes", return_value={}):
            with self.assertRaises(agent.OpError) as caught:
                sessions.end_external("claude", "s-1")
        self.assertIn("退出", str(caught.exception))

    def test_a_late_second_owner_is_refused(self):
        one = proc(100, argv=["claude"], comm="claude")
        # it took the conversation up after the scan: its command line names it now
        two = proc(200, argv=["claude", "--resume", "s-1"], comm="claude")
        sessions = self.sessions_with(procs(one))
        with mock.patch.object(ownership, "processes", return_value=procs(one, two)):
            with self.assertRaises(agent.OpError) as caught:
                sessions.end_external("claude", "s-1")
        self.assertIn("多个程序", str(caught.exception))

    def test_a_daemon_that_took_it_over_is_refused(self):
        sessions = self.sessions_with(procs(proc(100, argv=["claude"], comm="claude")))
        daemon = proc(100, argv=["claude", "app-server"], comm="claude")
        with mock.patch.object(ownership, "processes", return_value=procs(daemon)):
            with self.assertRaises(agent.OpError) as caught:
                sessions.end_external("claude", "s-1")
        self.assertIn("共用", str(caught.exception))

    def test_the_verified_holder_is_ended_and_the_list_follows(self):
        one = proc(100, argv=["claude"], comm="claude")
        sessions = self.sessions_with(procs(one))
        with mock.patch.object(ownership, "processes", return_value=procs(one)), \
                mock.patch.object(ownership, "end", return_value=(True, "")) as ended:
            self.assertTrue(sessions.end_external("claude", "s-1"))
        ended.assert_called_once()
        self.assertEqual(ended.call_args[0][1:], (100, "10000"))
        self.assertNotIn("claude\ns-1", sessions.owners)
        self.assertFalse(sessions.found[0]["live"])
        self.assertIsNone(sessions.found[0]["ways"])

    def test_a_program_that_will_not_leave_is_an_error(self):
        one = proc(100, argv=["claude"], comm="claude")
        sessions = self.sessions_with(procs(one))
        with mock.patch.object(ownership, "processes", return_value=procs(one)), \
                mock.patch.object(ownership, "end", return_value=(False, "程序没有退出，请稍后重试")):
            with self.assertRaises(agent.OpError) as caught:
                sessions.end_external("claude", "s-1")
        self.assertIn("没有退出", str(caught.exception))
        self.assertTrue(sessions.found[0]["live"])     # the list still says it is open


if __name__ == "__main__":
    unittest.main()
