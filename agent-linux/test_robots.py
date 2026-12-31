"""Robots that work by themselves at their time (agent-linux/robots.py) with stand-in conversations: the same cases as
tests/RobotsCheck.cs on Windows."""
import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import robots  # noqa: E402

A, B = "a" * 32, "b" * 32
DAY = datetime.datetime(2026, 12, 30, 8, 0).timestamp()         # a Wednesday
MINUTE, HOUR = 60, 3600


class Stand:
    """The agent as a robot sees it: what it was asked to do, and how the conversations stand."""

    def __init__(self):
        self.begun, self.said, self.closed, self.stopped, self.states, self.owing, self.refuses, self.held = [], [], [], [], {}, set(), "", ""

    def hands(self):
        def begin(one):
            if self.refuses:
                raise RuntimeError(self.refuses)
            self.begun.append(one)
            self.states[one["terminal"]] = "busy"

        def say(terminal, words):
            self.said.append((terminal, words))
            self.states[terminal] = "busy"

        def close(terminal):
            self.closed.append(terminal)
            self.states.pop(terminal, None)

        return robots.Hands(begin=begin, holding=lambda tool, session: self.held, say=say, state_of=lambda t: self.states.get(t, ""),
                            session_of=lambda t: "session-of-" + t[:4], pending=lambda t: t in self.owing, stop=self.stopped.append,
                            close=close, label=lambda tool: tool.title())


def item(key, **more):
    return dict({"id": key * 32, "name": "晨检", "tool": "codex", "dir": "shop", "text": "检查昨天的提交", "kind": "daily", "time": "09:00", "on": True}, **more)


class RobotsTest(unittest.TestCase):
    def setUp(self):
        self.now = DAY
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = os.path.join(self.folder.name, "robots.json")
        self.anew()

    def anew(self):
        self.stand = Stand()
        self.robots = robots.Robots(self.path, self.stand.hands(), ("claude", "codex"), clock=lambda: self.now)

    def step(self, now):
        self.now = now
        self.robots.step()

    def of(self, key):
        return next(one for one in self.robots.all() if one["id"] == key)

    def end(self, terminal, said, how="done"):
        self.robots.turned(terminal, how, said)
        if terminal in self.stand.states:
            self.stand.states[terminal] = "idle"

    def test_what_is_refused(self):
        for wrong, said in (({"name": " "}, "名称"), ({"text": ""}, "要做的事"), ({"dir": ""}, "项目"), ({"tool": "shell"}, "工具"), ({"crew": ["shell"]}, "工具"),
                            ({"kind": "x"}, "重复方式"), ({"time": "9:00"}, "09:30"), ({"read": True, "crew": ["claude"]}, "只读"), ({"days": [8]}, "星期")):
            with self.assertRaisesRegex(robots.Refused, said):
                self.robots.set(item("a", **wrong))
        self.assertEqual(self.robots.all(), [])

    def test_a_run_from_its_time_to_its_result(self):
        self.robots.set(item("a", tool="claude", crew=["codex"]))
        self.step(DAY + 59 * MINUTE)
        self.assertEqual(self.stand.begun, [])
        self.step(DAY + 60 * MINUTE)
        self.step(DAY + 61 * MINUTE)
        self.assertEqual(len(self.stand.begun), 1)
        first = self.stand.begun[0]
        terminal = first["terminal"]
        self.assertEqual((first["tool"], first["dir"], first["read"], first["commands"], first["session"]), ("claude", "shop", False, True, ""))
        for words in ("检查昨天的提交", "codex（Codex）", "delegate_task"):
            self.assertIn(words, first["words"])
        self.assertNotIn(robots.NOTHING, first["words"])
        self.assertEqual((self.robots.crew_of(terminal), self.robots.crew_of("other")), (["codex"], None))
        self.stand.states[terminal] = "confirm"
        self.assertEqual(self.of(A)["state"], "confirm")
        self.stand.owing.add(terminal)
        self.robots.turned(terminal, "done", "已交给 Codex。")
        self.assertNotEqual(self.of(A)["state"], "idle")            # what it gave out is at work
        self.stand.owing.clear()
        self.robots.turned(terminal, "done", "测试正在运行，完成后汇报。")
        self.assertEqual((len(self.stand.said), self.of(A)["state"]), (1, "running"))       # no result: sent back
        self.end(terminal, "## 结论：**3 处**需要修改\n\n细节")
        self.assertEqual((self.of(A)["last"]["state"], self.of(A)["last"]["note"]), ("done", "结论：3 处需要修改"))
        self.assertIn("细节", self.robots.runs(A)[0]["result"])
        self.assertEqual(self.stand.closed, [])                      # left open for an answer
        self.step(DAY + 25 * HOUR + HOUR)                            # an hour late: begun, with the last result
        self.assertIn("3 处", self.stand.begun[1]["words"])
        self.assertIn(terminal, self.stand.closed)
        self.robots.stop(A)
        for act, said in ((self.robots.remove, "先停止"), (self.robots.run_now, "正在执行")):
            with self.assertRaisesRegex(robots.Refused, said):
                act(A)
        self.end(self.stand.begun[1]["terminal"], "", "stopped")
        self.assertEqual(self.of(A)["last"]["state"], "stopped")
        self.step(DAY + 48 * HOUR + 15 * HOUR)                       # later than half a day: let pass, and said so
        self.assertEqual((len(self.stand.begun), self.of(A)["last"]["state"]), (2, "skipped"))
        self.assertEqual(self.of(A)["next"], int((DAY + 73 * HOUR) * 1000))

    def test_nothing_to_tell_and_one_conversation(self):
        self.robots.set(item("b", kind="every", minutes=5, quiet=True, keep=True, read=True))
        for n in (5, 10, 15):
            self.step(DAY + n * MINUTE)
        self.assertEqual(len(self.stand.begun), 1)
        self.assertIn(robots.NOTHING, self.stand.begun[0]["words"])
        self.assertEqual([(run["state"], run["times"]) for run in self.robots.runs(B)], [("running", 1), ("skipped", 2)])
        first = self.stand.begun[0]["terminal"]
        self.robots.turned(first, "done", "`NO_REPLY`\n")
        self.assertEqual((self.of(B)["last"]["state"], self.stand.closed), ("quiet", [first]))
        self.assertEqual([robots.is_nothing(one) for one in ("NO_REPLY.md 已更新", "", "**NO_REPLY**。")], [False, False, True])
        self.step(DAY + 20 * MINUTE)
        self.assertEqual(self.stand.begun[1]["session"], "session-of-" + first[:4])
        held = self.stand.held = self.stand.begun[1]["terminal"]
        self.end(held, "有一处变化")
        self.step(DAY + 25 * MINUTE)
        self.assertEqual((len(self.stand.begun), self.stand.said[-1][0], held in self.stand.closed), (2, held, False))
        self.robots.turned(held, "done", "Individual quota reached")
        self.assertEqual(self.of(B)["last"]["state"], "failed")

    def test_what_did_not_begin_and_what_stays_open(self):
        self.robots.set(item("a", on=False))
        self.step(DAY + 24 * HOUR)
        self.assertEqual(self.stand.begun, [])
        self.stand.refuses = "没有空位"
        with self.assertRaisesRegex(robots.Refused, "没有空位"):
            self.robots.run_now(A)
        self.assertEqual(self.of(A)["last"]["note"], "没有空位")
        self.stand.refuses = ""
        self.robots.run_now(A)
        self.assertIn("手动", self.stand.begun[0]["words"])
        self.stand.states.clear()
        self.robots.step()
        self.assertEqual(self.of(A)["last"]["state"], "failed")
        for spoken in (False, True):
            self.robots.run_now(A)
            terminal = self.stand.begun[-1]["terminal"]
            self.end(terminal, "好了")
            if spoken:
                self.robots.owner_spoke(terminal)
            self.step(self.now + 31 * MINUTE)
            self.assertEqual(terminal in self.stand.closed, not spoken)

    def test_three_at_once(self):
        for key in "abcd":
            self.robots.set(item(key))
        self.step(DAY + HOUR)
        self.assertEqual(len(self.stand.begun), 3)
        self.end(self.stand.begun[0]["terminal"], "好了")
        self.step(DAY + HOUR + 5 * MINUTE)
        self.assertEqual(len(self.stand.begun), 4)

    def test_kept_on_disk(self):
        self.robots.set(item("a"))
        self.robots.run_now(A)
        cut = self.stand.begun[0]["terminal"]
        self.anew()
        self.stand.states[cut] = "idle"
        self.robots.step()
        self.assertEqual(self.of(A)["last"]["state"], "failed")
        self.assertIn("中断", self.of(A)["last"]["note"])
        self.robots.remove(A)
        self.assertIn(cut, self.stand.closed)
        self.anew()
        self.assertEqual(self.robots.all(), [])
        Path(self.path).write_text('[{"id": 5}, 7, {"id": "%s", "kind": "daily", "crew": null, "history": [3]}]' % A, encoding="utf-8")
        self.anew()
        self.assertEqual([one["id"] for one in self.robots.all()], [A])       # hand-edited: what can be read is


if __name__ == "__main__":
    unittest.main()
