"""The tasks a conversation gives out (agent-linux/delegations.py) with stand-in conversations, and the task tools
peers.py offers: the same cases as tests/DelegationsCheck.cs on Windows."""
import os
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

import tool_policy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import closer  # noqa: E402
import delegations  # noqa: E402
import peers  # noqa: E402
import task_links  # noqa: E402


class Stand:
    def __init__(self):
        self.states, self.said, self.stopped, self.closed, self.answered, self.cards, self.last = {}, [], [], [], [], [], None
        self.stuck = set()          # conversations whose closing fails
        self.next, self.children, self.installed, self.used = 0, [], ["claude", "codex", "cline", "nope"], {}

    def hands(self):
        def begin(one):
            if one["tool"] == "nope":
                raise delegations.Refused("电脑上没有安装 nope")
            self.last = one
            self.next += 1
            child = one["terminal"]
            self.children.append(child)
            self.states[child] = "busy"
            return {"terminal": child, "worktree": "/wt/" + child if one["worktree"] else "", "branch": ""}

        def say(terminal, words):
            if not self.states.get(terminal):
                raise RuntimeError("ended")
            self.said.append((terminal, words))

        def close(terminal):
            self.closed.append(terminal)
            if terminal in self.stuck:
                raise OSError("拒绝访问")
            self.states[terminal] = ""

        def card(terminal, shown):
            self.cards.append(shown)
            # (a task whose turn ended is heard once its conversation rests)
            if shown["state"] in ("completed", "failed", "cancelled") and self.states.get(shown["terminal"]) == "busy":
                self.states[shown["terminal"]] = "idle"

        def answer(terminal, ask, decision):
            self.answered.append("%s %s %s" % (terminal, ask, decision))
            return self.states.get(terminal) == "confirm"

        return delegations.Hands(policy=tool_policy.Policy(os.path.join(tempfile.gettempdir(), "absent-policy"), lambda tool: sys.executable),
                                 begin=begin, state_of=lambda t: self.states.get(t, ""), say=say, stop=self.stopped.append, close=close,
                                 answer=answer, card=card, label=peers.peers_label,
                                 session_of=lambda t: "s-" + t, available=lambda parent: self.installed,
                                 limits=lambda tool: [{"name": "five_hour", "used": self.used.get(tool, 0)}])


class ClosingTest(unittest.TestCase):
    """When a task's conversation is closed, and when it stays (tests/DelegationsCheck.cs Closing)."""

    def setUp(self):
        self.stand = Stand()
        self.hands = self.stand.hands()
        self.tasks = delegations.Delegations(self.hands)
        self.tasks.closer.retry = 0
        self.stand.states["parent"] = "idle"

    def give(self, words="做"):
        back = self.tasks.start("parent", "codex", {"tool": "claude", "task": words})
        self.assertTrue(back["ok"], back)
        return back["task_id"]

    def of(self, task_id):
        return next(t for t in self.tasks.given("parent") if t["id"] == task_id)

    def end(self, task_id, how="done", said="好了"):
        child = self.of(task_id)["child"]
        self.stand.states[child] = "idle"
        self.tasks.turned(child, how, said)
        self.sweep()
        self.stand.states["parent"] = "idle"
        return child

    def sweep(self, times=1):
        for _ in range(times):
            self.tasks.sweep()

    def test_full_terminal_queues_before_worktree_and_starts_once(self):
        begin = self.hands.begin
        self.hands.begin = mock.Mock(side_effect=delegations.NoTerminal())
        result = self.tasks.start("parent", "codex", dict(tool="claude", task="改接口", isolation="worktree"))
        self.assertEqual((result["state"], result["note"]), ("queued", "等空闲终端"))
        self.sweep(3)
        self.assertEqual(self.stand.children, [])
        self.assertEqual(self.hands.begin.call_count, 4)
        self.hands.begin = begin
        self.sweep(2)
        self.assertTrue(self.stand.last["worktree"])
        self.assertEqual(len(self.stand.children), 1)
        self.assertEqual(self.of(result["task_id"])["state"], "running")

    def test_full_terminal_preserves_followup_and_session(self):
        task = self.give()
        child = self.end(task)
        begin = self.hands.begin
        self.hands.begin = mock.Mock(side_effect=delegations.NoTerminal())
        self.assertEqual(self.tasks.send("parent", task, "补充甲")["state"], "queued")
        self.tasks.send("parent", task, "补充乙")
        self.sweep(2)
        self.hands.begin = begin
        self.sweep(2)
        self.assertEqual(self.stand.last["session"], "s-" + child)
        for text in ("补充甲", "补充乙"):
            self.assertEqual(self.stand.last["words"].count(text), 1)
        self.assertEqual(self.of(task)["state"], "running")
        self.assertEqual(len(self.stand.children), 2)

    def test_report_receipt_matches_content(self):
        task = self.give()
        self.hands.delivery_allowed = lambda _: False
        self.end(task)
        self.tasks.reports_sent("parent", {task: "旧内容"})
        self.assertTrue(self.tasks.pending("parent"))
        self.tasks.reports_sent("parent", self.tasks.pending_reports("parent"))
        self.assertFalse(self.tasks.pending("parent"))
        self.assertFalse(self.tasks.retries)

    def test_what_a_result_leaves_open(self):
        for said in ("结果如下。\n\n需要用户决定：导出用 CSV 还是 Excel", "TEAM: WAIT\n请确认方案", "阻塞：缺少登录凭据", "改好了。要不要也改手机页？",
                     "已改完，待用户确认后再删除旧文件。"):
            self.assertTrue(delegations.undecided(said), said)
        for said in ("全部通过。\n改动文件：a.cs", "已完成，无需用户确认。", "没有需要用户决定的事。", "需要用户决定的事：无。", "## 需要用户决定\n无",
                     "阻塞：无。已完成", "未验证：真实手机"):
            self.assertFalse(delegations.undecided(said), said)

    def test_sweep_during_freed_or_after_automatic_close(self):
        for closed in (False, True):
            task = self.give()
            old = self.end(task, "done" if closed else "failed", "已结束")
            freed = self.tasks._freed
            def interleave(one):
                held = freed(one)
                self.tasks.sweep()
                return held
            with mock.patch.object(self.tasks, "_freed", side_effect=interleave):
                self.assertTrue(self.tasks.send("parent", task, "补个测试")["ok"])
            self.assertEqual(self.of(task)["state"], "running")
            self.assertIn("补个测试", self.stand.last["words"])
            self.assertEqual(self.stand.last["session"], "s-" + old)

    def test_cancel_during_launch_never_begins(self):
        task = self.give()
        self.end(task, "failed", "构建失败")
        with mock.patch.object(self.tasks, "_freed", side_effect=lambda _: self.tasks.cancel("parent", task) and None):
            self.assertFalse(self.tasks.send("parent", task, "补个测试")["ok"])
        self.assertEqual((self.of(task)["state"], len(self.stand.children)), ("cancelled", 1))

    def test_empty_dispatch_and_send_make_no_turn(self):
        self.assertFalse(self.tasks.start("parent", "codex", {"tool": "claude", "task": " \t\n"})["ok"])
        self.assertFalse(self.stand.children)
        task = self.give()
        self.assertFalse(self.tasks.send("parent", task, "  \t")["ok"])
        self.assertEqual((len(self.stand.children), self.stand.said), (1, []))

    def test_transient_retry_without_session_and_permission_refusal(self):
        self.hands.session_of = lambda _: ""
        task = self.give("保留原要求")
        self.end(task, "failed", "Empty prompt")
        self.assertEqual(self.stand.last["session"], "")
        self.assertIn("保留原要求", self.stand.last["words"])
        self.assertIn("先看已有改动", self.stand.last["words"])
        self.end(task, "failed", "permission denied")
        self.assertEqual((self.of(task)["state"], len(self.stand.children)), ("failed", 2))

    def test_closed_once_told_and_gone_on_with(self):
        task = self.give()
        first = self.end(task)
        self.assertEqual(self.stand.closed, [first])
        self.assertTrue(self.of(task)["closed"] and self.stand.cards[-1]["closed"])
        self.tasks.status("parent", task)
        self.tasks.turned(first, "done", "又说一遍")
        self.sweep()
        self.assertEqual((len(self.stand.closed), len(self.stand.said)), (1, 1))
        self.assertTrue(self.tasks.send("parent", task, "再补一处")["ok"])
        self.assertEqual(self.stand.last["session"], "s-" + first)
        self.sweep()
        self.assertEqual(len(self.stand.closed), 1)
        self.assertEqual(self.stand.states[self.of(task)["child"]], "busy")
        self.end(task)
        self.assertEqual(len(self.stand.closed), 2)

    def test_what_stays_open(self):
        failed, stopped, left, mine, asking = (self.give(str(n)) for n in range(5))
        self.stand.states["parent"] = "busy"
        own = self.of(mine)["child"]
        self.stand.states[own] = "idle"
        self.tasks.turned(own, "done", "好了")
        self.tasks.owner_spoke(own)
        self.stand.states["parent"] = "idle"
        self.end(failed, "failed", "构建失败")
        self.end(stopped, "stopped", "")
        self.end(left, "done", "需要用户决定：保留哪一版")
        self.stand.states[self.of(asking)["child"]] = "confirm"
        self.tasks.asked(self.of(asking)["child"], "ask", "question", "", "用哪个", ["甲", "乙"])
        self.sweep(4)
        self.assertEqual(self.stand.closed, [])
        self.assertEqual(self.of(asking)["state"], "waiting")

    def test_one_program_for_one_conversation(self):
        task = self.give()
        first = self.end(task, "failed", "构建失败")
        self.stand.states[first] = "busy"
        self.assertIn("正在使用", self.tasks.send("parent", task, "再试")["error"])
        self.assertEqual((self.of(task)["state"], self.stand.closed), ("failed", []))
        self.stand.states[first] = "idle"
        self.assertTrue(self.tasks.send("parent", task, "再试")["ok"])
        self.assertEqual((self.stand.closed, self.stand.last["session"]), ([first], "s-" + first))
        self.tasks.cancel("parent", task)
        self.assertTrue(self.of(task)["closed"] and self.of(task)["session"])
        self.assertTrue(self.tasks.send("parent", task, "还是做")["ok"])

    def test_one_that_does_not_close_is_told(self):
        task = self.give()
        self.stand.stuck.add(self.of(task)["child"])
        child = self.end(task)
        self.sweep(6)
        self.assertEqual(len(self.stand.closed), closer.MOST_TRIES)
        self.assertFalse(self.of(task)["closed"])
        self.assertIn("未能关闭：拒绝访问", self.stand.cards[-1]["close_error"])
        self.assertNotIn("closed", self.stand.cards[-1])
        self.assertIn("未能关闭", self.tasks.said(delegations.STATUS, self.tasks.status("parent", task)))
        begun = len(self.stand.children)
        with mock.patch.object(delegations, "CLOSE_WAIT", 0):
            self.assertIn("没有关闭", self.tasks.send("parent", task, "再来")["error"])
        self.assertEqual(len(self.stand.children), begun)
        self.stand.states[child] = ""
        self.sweep()
        self.assertTrue(self.of(task)["closed"])
        self.assertNotIn("close_error", self.stand.cards[-1])

    def test_not_before_it_was_told_nor_without_a_number(self):
        say, number = self.hands.say, [""]
        self.hands.session_of = lambda terminal: number[0]
        self.hands.say = mock.Mock(side_effect=RuntimeError("busy"))
        task = self.give()
        with mock.patch.object(delegations, "DELIVERY_RETRY", 0):
            self.end(task)
            self.assertEqual((self.stand.closed, self.of(task)["delivered"], self.of(task)["close_error"]), ([], False, ""))
            self.assertTrue(self.tasks.pending("parent"))
            self.hands.say = say
            self.sweep()
        self.assertEqual(len(self.stand.said), 1)
        self.assertIn("会话编号", self.of(task)["close_error"])
        self.assertEqual(self.stand.closed, [])
        number[0] = "known"
        self.sweep()
        self.assertEqual((len(self.stand.closed), self.of(task)["session"], self.of(task)["close_error"]), (1, "known", ""))

    def test_an_older_card_does_not_come_after_a_newer_one(self):
        """The giver is told, and the conversation closed, on another thread while the card of its end is on its way."""
        card, raced = self.hands.card, []

        def slow(terminal, shown):
            if not raced and shown["state"] == "completed":
                raced.append(threading.Thread(target=self.tasks.turned, args=("parent", "done", ""), daemon=True))
                raced[0].start()
                raced[0].join(10)
                self.assertFalse(raced[0].is_alive())
            card(terminal, shown)

        self.hands.card = slow
        task = self.give()
        child = self.of(task)["child"]
        self.stand.states[child] = "idle"
        self.tasks.turned(child, "done", "好了")
        self.assertTrue(raced and self.of(task)["closed"])
        self.assertEqual([shown.get("closed", False) for shown in self.stand.cards if shown["state"] == "completed"], [False, True])


class DelegationsTest(unittest.TestCase):
    def setUp(self):
        self.stand = Stand()
        self.tasks = delegations.Delegations(self.stand.hands())
        self.stand.states["parent"] = "busy"

    def start(self, **args):
        back = self.tasks.start("parent", "codex", args)
        self.assertTrue(back["ok"], back)
        return back["task_id"]

    def child(self, task_id):
        return next(t["child"] for t in self.tasks.given("parent") if t["id"] == task_id)

    def test_refused(self):
        self.assertFalse(self.tasks.start("parent", "codex", {"tool": "claude"})["ok"])
        self.assertIn("isolation", self.tasks.start("parent", "codex", {"tool": "claude", "task": "x", "isolation": "copy"})["error"])
        self.assertIn("未安装", self.tasks.start("parent", "codex", {"tool": "nope", "task": "x"})["error"])
        self.assertEqual(self.stand.next, 0)

    def test_reference_paths(self):
        for bad in ("../outside.png", r"C:\outside.png", "/outside.png", "refs/a\nb.html", "https://example.org/a.png", "auth.json"):
            refused = self.tasks.start("parent", "codex", {"task": "比对首页", "references": [bad]})
            self.assertFalse(refused["ok"])
            self.assertNotIn(bad, refused["error"])
        self.assertEqual(self.stand.next, 0)
        refs = [r".\refs\首页.png", "refs/page.html", "refs/首页.png"]
        review = self.start(tool="claude", kind="review", task="比对首页", references=refs)
        status = self.tasks.status("parent", review)
        self.assertTrue(status["read"])
        self.assertNotIn("files", status)
        self.assertIn("只读参考文件", self.stand.last["words"])
        self.assertIn("- refs/首页.png\n- refs/page.html", self.stand.last["words"])
        self.assertEqual(task_links.assignment(self.stand.last["words"]), "比对首页")
        self.assertEqual(self.stand.cards[-1]["references"], ["refs/首页.png", "refs/page.html"])
        with tempfile.TemporaryDirectory() as folder:
            links = task_links.TaskLinks(folder)
            links.card("parent", self.stand.cards[-1])
            links.bind(SimpleNamespace(id=self.child(review), tool="claude", session="review"),
                       {"parent": SimpleNamespace(tool="codex", session="owner")})
            restored = task_links.TaskLinks(folder).of("claude", "review")
            self.assertEqual(restored["references"], status["references"])
            self.assertEqual(restored["parent_session"], "owner")
        self.assertIn("refs/page.html", self.tasks.said(delegations.STATUS, status))
        for path in ("a.css", "b.css"):
            task = self.start(tool="claude", task="修改样式", files=[path], references=refs)
            self.assertEqual(self.tasks.status("parent", task)["state"], "running")

    def test_results_told_after_a_busy_turn_together(self):
        back = self.tasks.start("parent", "codex", {"tool": "claude", "task": "核对 docs/a.md 的条文\n第二行", "title": "核证公开法条"})
        a = back["task_id"]
        self.assertTrue(self.stand.last["words"].startswith("【子任务】Codex") and "不要再派出子任务" in self.stand.last["words"])
        self.assertIn("不要查询或等待", self.tasks.said(delegations.DELEGATE, back))
        self.assertEqual((self.stand.cards[-1]["state"], self.stand.cards[-1]["id"]), ("running", "task-" + a))
        b = self.start(tool="cline", task="复核界面文字", isolation="worktree")
        self.assertTrue(self.stand.last["worktree"])
        self.assertEqual(self.tasks.of(self.stand.children[1])["id"], b)
        self.tasks.turned(self.stand.children[0], "done", "结论：条文一致。")
        self.assertEqual(self.stand.said, [])
        self.assertEqual(self.stand.closed, [])             # (not told yet: the conversation stays until it is)
        self.assertEqual(self.stand.cards[-1]["said"], "结论：条文一致。")
        self.tasks.turned(self.stand.children[1], "failed", "构建失败：缺少依赖")
        self.stand.states["parent"] = "idle"
        self.tasks.turned("parent", "done", "")
        self.assertEqual(len(self.stand.said), 1)
        told = self.stand.said[0][1]
        for part in ("【子任务结果】", "不是用户的新要求", "## 子任务 %s（Claude Code · 核证公开法条 · opus）已完成" % a, "结论：条文一致", "失败：构建失败", "独立工作树 /wt/" + self.stand.children[1]):
            self.assertIn(part, told)
        status = self.tasks.status("parent", a)
        self.assertEqual(status["state"], "completed")
        self.assertIn("条文一致", status["result"])
        self.assertFalse(self.tasks.status("other", a)["ok"])

    def test_long_result_pointed_to_and_idle_told_at_once(self):
        c, d, e = self.start(tool="claude", task="短"), self.start(tool="claude", task="长"), self.start(tool="claude", task="还在做")
        self.tasks.turned(self.child(c), "done", "短结果")
        self.tasks.turned(self.child(d), "done", "长" * delegations.RESULT_CHARS)
        self.stand.states["parent"] = "idle"
        self.tasks.turned("parent", "done", "")
        told = self.stand.said[-1][1]
        self.assertIn("短结果", told)
        self.assertIn("用 task_status 读取（task_id: %s）" % d, told)
        self.assertIn("还有 1 个子任务没有结束", told)
        self.tasks.turned(self.child(e), "done", "做完了")
        self.assertIn("做完了", self.stand.said[-1][1])

    def test_questions(self):
        q = self.start(tool="codex", task="选方案")
        child = self.child(q)
        self.stand.states[child] = "confirm"
        self.stand.states["parent"] = "idle"
        self.tasks.asked(child, "ask-1", "tool", "运行命令", "rm x", [])
        self.assertEqual(self.stand.said, [])
        self.tasks.asked(child, "ask-2", "question", "用哪种格式？", "", ["CSV", "Excel"])
        self.assertTrue(self.stand.said[-1][1].startswith("【子任务提问】") and "1. CSV；2. Excel" in self.stand.said[-1][1])
        self.assertIn("1 至 2", self.tasks.answer("parent", q, "3")["error"])
        self.assertTrue(self.tasks.answer("parent", q, "excel")["ok"])
        self.assertEqual(self.stand.answered[-1], child + " ask-2 choice:1")
        self.assertFalse(self.tasks.answer("parent", q, "1")["ok"])

    def test_stop_cancel_sweep_bound(self):
        s = self.start(tool="claude", task="会被停")
        self.tasks.turned("parent", "stopped", "")
        self.assertIn(self.child(s), self.stand.stopped)
        self.assertEqual(self.tasks.status("parent", s)["state"], "cancelled")
        x = self.start(tool="claude", task="取消我")
        self.assertEqual(self.tasks.cancel("parent", x, "不需要了")["state"], "cancelled")
        notice = self.tasks.interrupted_notice("parent")
        self.assertIn(s, notice)
        self.assertIn("会被停", notice)
        self.assertIn("用 task_send 续派原任务", notice)
        self.assertNotIn(x, notice)
        self.assertFalse(self.tasks.interrupted_notice("parent"))
        y = self.start(tool="claude", task="会意外结束")
        self.stand.states[self.child(y)] = ""
        self.stand.states["parent"] = "idle"
        for _ in range(2):
            old = self.child(y)
            self.tasks.sweep()
            self.assertEqual(self.tasks.status("parent", y)["state"], "running")
            self.assertFalse(self.stand.said)
            self.assertIn("【自动续接】", self.stand.last["words"])
            self.assertIn("会意外结束", self.stand.last["words"])
            self.assertEqual(self.stand.last["session"], "s-" + old)
            self.stand.states[self.child(y)] = ""
        self.tasks.sweep()
        self.assertEqual(self.tasks.status("parent", y)["state"], "failed")
        self.assertIn("子任务的对话已经结束", self.stand.said[-1][1])
        for n in range(delegations.MOST_OPEN):
            self.start(tool="claude", task="并行 %d" % n)
        self.assertEqual(sum(1 for t in self.tasks.given("parent") if t["state"] == "running"), delegations.MOST_RUNNING)
        self.assertIn("task_cancel", self.tasks.start("parent", "codex", {"tool": "claude", "task": "多一个"})["error"])
        self.stand.states["parent"] = ""
        self.tasks.sweep()
        self.assertTrue(all(t["state"] in ("cancelled", "completed", "failed") for t in self.tasks.given("parent")))
        self.tasks.sweep()
        self.assertEqual(self.tasks.given("parent"), [])


    def test_who_does_it(self):
        def tool(**args):
            self.start(task="x", **args)
            return self.stand.last["tool"]
        self.stand.installed = ["claude", "codex", "cline", "opencode"]
        self.assertEqual(tool(kind="ui"), "claude")
        self.assertEqual(tool(kind="build"), "codex")
        self.assertEqual(tool(kind="review"), "claude")         # another than the giver looks first
        self.assertTrue(self.stand.last["read"])
        self.stand.used.update(claude=100, cline=85)
        self.assertEqual(tool(kind="write"), "codex")          # one is out, one nearly
        self.assertIn("kind", self.tasks.start("parent", "codex", {"task": "x", "kind": "magic"})["error"])
        self.assertIn("仅限手动", self.tasks.start("parent", "codex", {"task": "x", "tool": "pi"})["error"])
        self.stand.used = {one: 100 for one in self.stand.installed}
        self.assertIn("自己完成", self.tasks.start("parent", "codex", {"task": "x"})["error"])

    def test_out_of_quota_replaced_only_where_chosen_here(self):
        chosen = self.start(kind="build", task="实现导出", title="导出")
        first = self.child(chosen)
        self.tasks.turned(first, "done", "You've hit your usage limit.")
        self.assertIn(first, self.stand.closed)
        self.assertEqual((self.stand.last["tool"], self.stand.cards[-1]["state"]), ("claude", "running"))
        self.assertIn("额度用尽", self.stand.last["words"])
        self.assertIn("实现导出", self.stand.last["words"])
        named = self.start(tool="codex", task="点名做")
        self.tasks.turned(self.child(named), "done", "You've hit your usage limit.")
        self.assertEqual(self.tasks.status("parent", named)["state"], "failed")

    def test_claude_code_begins_with_opus_unless_a_model_is_named(self):
        plain = self.start(tool="claude", task="改接口")
        self.assertEqual((self.stand.last["model"], self.stand.cards[-1]["model"]), ("opus", "opus"))
        named = self.start(tool="claude", task="小改", model="sonnet")
        self.assertEqual(self.stand.last["model"], "sonnet")
        self.start(tool="codex", task="核对")
        self.assertEqual(self.stand.last["model"], "")
        for one, model in ((plain, "opus"), (named, "sonnet")):
            self.tasks.turned(self.child(one), "done", "好了")
            self.assertTrue(self.tasks.send("parent", one, "再补一处")["ok"])
            self.assertEqual((self.stand.last["model"], bool(self.stand.last["session"])), (model, True))
        self.assertTrue(self.tasks.swap("parent", named, "codex")["ok"])
        self.assertEqual(self.stand.last["model"], "")
        self.assertTrue(self.tasks.swap("parent", named, "claude")["ok"])
        self.assertEqual(self.stand.last["model"], "opus")
        opened = self.stand.next
        self.assertIn("模型名称无效", self.tasks.start("parent", "codex", {"tool": "claude", "task": "x", "model": "a b"})["error"])
        self.assertIn("可以指定模型", self.tasks.start("parent", "codex", {"tool": "cline", "task": "x", "model": "opus"})["error"])
        self.assertEqual(self.stand.next, opened)

    def test_goes_on_with_the_tools_own_model_where_only_opus_is_out(self):
        for how, said in (("done", "You've hit your Opus limit · resets 3pm"), ("failed", "There's an issue with the selected model (opus). It may not exist.")):
            one = self.start(tool="claude", task="写导出")
            first = self.child(one)
            self.tasks.turned(first, how, said)
            self.assertNotEqual(self.child(one), first)
            self.assertEqual((self.stand.last["tool"], self.stand.last["model"]), ("claude", ""))
            self.assertIn("写导出", self.stand.last["words"])
            self.tasks.turned(self.child(one), "done", "写好了")
            self.assertIn("默认模型 opus 不可用或额度已用完", self.tasks.said(delegations.STATUS, self.tasks.status("parent", one)))
            self.tasks.send("parent", one, "再补一处")
            self.assertEqual(self.stand.last["model"], "")
        named, whole = self.start(tool="claude", task="写", model="opus"), self.start(tool="claude", task="写")
        self.tasks.turned(self.child(named), "failed", "You've hit your Opus limit")
        self.tasks.turned(self.child(whole), "failed", "You've hit your usage limit.")
        self.assertEqual([self.tasks.status("parent", one)["state"] for one in (named, whole)], ["failed", "failed"])

    def test_order_and_files(self):
        a = self.start(tool="codex", task="写接口", title="接口", files=["src/api/"])
        b = self.start(tool="claude", task="改接口文案", title="文案", files="./src/api/text.py")
        c = self.start(tool="claude", task="写页面", title="页面", after=[a])
        d = self.start(tool="cline", task="看一眼", files=["src/api"], read_only=True)
        state = lambda one: next(t for t in self.tasks.given("parent") if t["id"] == one)
        self.assertEqual([state(k)["state"] for k in (a, b, c, d)], ["running", "queued", "queued", "running"])
        self.assertIn("同样的文件", state(b)["note"])
        self.assertIn("子任务已排队", self.tasks.said(delegations.DELEGATE, self.tasks._shown(self.tasks.tasks[c])))
        self.assertIn("还在排队", self.tasks.said(delegations.SEND, self.tasks.send("parent", c, "记得 100% 覆盖")))
        self.tasks.turned(self.child(a), "done", "接口：GET /cart")
        self.assertEqual([state(k)["state"] for k in (b, c)], ["running", "running"])
        self.assertIn("## 前置工作的结果：接口", self.stand.last["words"])
        self.assertIn("GET /cart", self.stand.last["words"])
        self.assertIn("记得 100% 覆盖", self.stand.last["words"])
        self.assertIn("同时在做的工作", self.stand.last["words"])
        e = self.start(tool="claude", task="收尾", after=[c])
        self.tasks.turned(self.child(c), "failed", "构建失败")
        self.assertEqual(state(e)["state"], "failed")
        self.assertIn("没有完成", self.tasks.start("parent", "codex", {"tool": "claude", "task": "x", "after": [c]})["error"])

    def test_reference_paths_are_read_only_and_reach_member(self):
        reference = self.start(
            tool="claude",
            task="按参考页面样式完成",
            references=["./.agents/skills/remote-ai-ui/references/station/reference.json", "docs/ui-reference.html"],
        )
        task = next(t for t in self.tasks.given("parent") if t["id"] == reference)
        self.assertEqual(
            task["references"],
            [".agents/skills/remote-ai-ui/references/station/reference.json", "docs/ui-reference.html"],
        )
        self.assertIn("只读参考文件", self.stand.last["words"])
        self.assertIn(".agents/skills/remote-ai-ui/references/station/reference.json", self.stand.last["words"])
        self.assertIn("docs/ui-reference.html", self.stand.last["words"])
        self.assertIn("只读参考文件", self.tasks.said(delegations.DELEGATE, self.tasks.status("parent", reference)))
        for bad in (
            ["../outside.html"],
            [".env.example"],
            ["secrets/auth.json"],
            ["references/no-extension"],
            ["references/a?.png"],
        ):
            self.assertFalse(
                self.tasks.start("parent", "codex", {"tool": "claude", "task": "x", "references": bad})["ok"],
                bad,
            )

    def test_gone_on_with_in_the_same_conversation(self):
        a = self.start(tool="claude", task="写接口")
        first = self.child(a)
        self.assertEqual(self.tasks.send("parent", a, "用 REST")["how"], "told")
        self.assertIn("用 REST", self.stand.said[-1][1])
        self.tasks.turned(first, "done", "测试还在跑，稍后汇报")
        self.assertEqual(self.stand.said[-1], (first, delegations.KEEP_AT_IT))
        self.tasks.turned(first, "done", "写好了")
        self.assertEqual(self.tasks.send("parent", a, "补测试")["how"], "reopened")
        self.assertEqual(self.stand.last["session"], "s-" + first)
        self.assertNotIn("【子任务】", self.stand.last["words"])
        self.assertTrue(self.tasks.pending("parent"))
        self.tasks.adopt("parent", "other", "claude")
        self.assertFalse(self.tasks.pending("parent"))
        self.assertEqual(self.tasks.given("other")[0]["parent_tool"], "claude")

    def test_missing_session_cannot_silently_start_a_fresh_conversation(self):
        self.tasks.hands.session_of = lambda terminal: ""
        task_id = self.start(task="检查", tool="claude")
        self.tasks.turned(self.child(task_id), "done", "已检查")
        refused = self.tasks.send("parent", task_id, "继续检查")
        self.assertFalse(refused["ok"])
        self.assertIn("会话编号", refused["error"])
        self.assertEqual(self.stand.next, 1)
        self.assertEqual(self.tasks.status("parent", task_id)["state"], "completed")

    def test_explicit_follow_up_never_allocates_another_task(self):
        task_id = self.start(task="写接口", tool="claude")
        child = self.child(task_id)
        follow = self.tasks.start("parent", "codex", dict(task="用 REST", session="s-" + child))
        self.assertEqual((follow["task_id"], follow["how"]), (task_id, "told"))
        self.assertIn("已转告", self.tasks.said(delegations.DELEGATE, follow))
        for key in ("task_id", "session", "team_id"):
            self.assertFalse(self.tasks.start("parent", "codex", {"task": "继续", key: "missing"})["ok"])
        self.assertFalse(self.tasks.start("other", "codex", dict(task="继续", task_id=task_id))["ok"])
        self.assertEqual(self.stand.next, 1)
        self.tasks.cancel("parent", task_id)
        self.assertEqual(task_id, self.start(task_id=task_id, task="继续"))
        self.assertEqual(self.stand.last["session"], "s-" + child)
        self.tasks.turned(self.child(task_id), "done", "写好了")
        self.assertEqual(task_id, self.start(task_id=task_id, task="补测试"))
        self.assertEqual(len(self.tasks.given("parent")), 1)

    def test_progress_or_result(self):
        for said in ("测试正在运行，等它结束后再汇报", "I'll report once it finishes", "Checking the build now"):
            self.assertTrue(delegations.progress(said), said)
        for said in ("阻塞：缺少依赖，正在等待用户", "测试全部通过", "The run was still running, and then it passed", "正在运行的服务不受影响，已完成"):
            self.assertFalse(delegations.progress(said), said)


class TaskToolsTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.begun = []

        def begin(one):
            self.begun.append(one)
            return {"terminal": "child-%d" % len(self.begun)}

        hands = delegations.Hands(policy=tool_policy.Policy(os.path.join(tempfile.gettempdir(), "absent-policy"), lambda tool: sys.executable),
                                 begin=begin, state_of=lambda t: "busy", say=lambda t, w: None, stop=lambda t: None, close=lambda t: None,
                                  answer=lambda t, a, d: False, card=lambda t, c: None, label=peers.peers_label)
        self.peers = peers.Peers("", hands.policy, config_dir=self.folder.name, chat_tools=("claude", "codex"),
                                 bridge_script="/opt/remote-ai/agent.py", delegations=delegations.Delegations(hands))

    def tearDown(self):
        self.peers.dispose_all()
        self.folder.cleanup()

    def seat_token(self, server):
        return server.args[-1]

    def test_offered_to_a_conversation_not_to_a_task(self):
        giver = self.peers.offer("claude", self.folder.name, "a" * 32)
        child = self.peers.offer("codex", self.folder.name, "b" * 32, child=True)
        self.assertTrue(giver.can_delegate)
        self.assertFalse(child.can_delegate)
        for seat in (giver, child):
            hints = self.peers.handle_request({"op": "instructions", "token": self.seat_token(seat)})["instructions"]
            self.assertEqual("delegate_task" in hints, seat == giver)
            self.assertEqual("task_send" in hints, seat == giver)
            self.assertEqual("references" in hints, seat == giver)
        names = [t["name"] for t in self.peers.handle_request({"op": "list", "token": self.seat_token(giver)})["tools"]]
        self.assertEqual(set(names), {"ask_ai", "ask_result", "delegate_task", "task_send", "task_status", "task_cancel", "task_answer"})
        delegate = next(t for t in self.peers.handle_request({"op": "list", "token": self.seat_token(giver)})["tools"] if t["name"] == "delegate_task")
        self.assertEqual(delegate["inputSchema"]["properties"]["references"]["type"], "array")
        about = delegate["description"]
        self.assertIn("references", about)
        self.assertIn("不要查询或等待", about)
        self.assertIn("简单的活自己做", about)
        self.assertIn("子代理不算派工", about)
        names = [t["name"] for t in self.peers.handle_request({"op": "list", "token": self.seat_token(child)})["tools"]]
        self.assertEqual(names, ["ask_ai", "ask_result"])
        said = self.peers.handle_request({"op": "task", "token": self.seat_token(giver), "name": "delegate_task", "args": {"tool": "codex", "task": "实现导出", "title": "实现导出"}})
        self.assertTrue(said["ok"] and "已派出子任务" in said["text"] and "Codex · 实现导出" in said["text"], said)
        self.assertEqual(self.begun[0]["parent"], "a" * 32)
        refused = self.peers.handle_request({"op": "task", "token": self.seat_token(child), "name": "delegate_task", "args": {"tool": "claude", "task": "再派"}})
        self.assertIn("不能派出子任务", refused["error"])

    def test_steps_named(self):
        self.assertEqual(peers.own_tool("mcp__remote_ai__delegate_task"), "delegate_task")
        self.assertEqual(peers.own_tool("Bash"), "")
        self.assertEqual(peers.step_of("delegate_task", {"tool": "agy", "task": "复核界面文字"}), ("派给 Antigravity CLI：复核界面文字", "复核界面文字"))
        self.assertEqual(peers.step_of("delegate_task", {"kind": "ui", "task": "复核界面文字"})[0], "派出子任务：复核界面文字")


if __name__ == "__main__":
    unittest.main()
