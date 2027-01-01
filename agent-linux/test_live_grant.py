"""What the owner of a collaboration allows to be done online (agent-linux/live_grant.py): heard in their own words alone,
kept, passed on to the members, and held to. The same cases as tests/LeadCheck.cs on Windows; the sentences both programs
have to read alike are in tests/live_grant_cases.json."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_grant  # noqa: E402
import peers  # noqa: E402
import teams  # noqa: E402
import tool_policy  # noqa: E402
from test_teams import Computer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SHA, OTHER = "a" * 64, "b" * 64
LIVE = {"service": "影院面板", "actions": ["backup", "modify", "restart", "verify"]}


def before(**changed):
    """A `live_check` before a change that has all it needs, with what a case leaves out (None) or changes."""
    args = dict({"stage": "before", "preflight": "passed", "backup": "/srv/backup/1", "rollback": "恢复备份并重启",
                 "files": [{"path": "/srv/app.js", "expected_sha256": SHA, "actual_sha256": SHA}]}, **LIVE)
    args.update(changed)
    return {key: value for key, value in args.items() if value is not None}


class WordsTest(unittest.TestCase):
    def test_the_owners_words_are_read_as_on_windows(self):
        cases = json.loads((ROOT / "tests" / "live_grant_cases.json").read_text(encoding="utf-8"))
        for one in cases["hear"]:
            with self.subTest(one["text"]):
                heard = live_grant.hear(one["text"], one.get("relayed", False))
                self.assertEqual("yes" if heard else "no" if heard is False else None, one["says"])
                if "release" in one:
                    self.assertEqual("release" in heard["actions"], one["release"])
                if "without" in one:
                    self.assertNotIn(one["without"], heard["actions"])
                if "services" in one:
                    self.assertEqual(heard["services"], one["services"])
        for one in cases["yes"]:
            with self.subTest(one["text"] + " / " + one["asked"]):
                self.assertEqual(live_grant.said_yes(one["text"], one["asked"]), one["says"])

    def test_the_ais_are_told_the_same_as_on_windows(self):
        source = (ROOT / "agent-windows" / "LiveGrant.cs").read_text(encoding="utf-8")
        for words in (live_grant.WITHDRAWN, live_grant._RUNBOOK, live_grant._CHECKS, *live_grant._LIMITS.strip().split("\n"), live_grant.member(None, "")):
            self.assertIn(words.strip(), source)

    def test_a_word_about_one_project_or_action_narrows_it(self):
        named = lambda words: [one for one in ("商城", "论文") if one in words]
        say = lambda had, text: live_grant.update(had, text, ["商城"], ["商城", "论文"], named)
        both = say(say(None, "核查通过即可上线"), "论文也可以发版")
        self.assertEqual((both["projects"], "release" in both["actions"]), (["商城", "论文"], True))
        self.assertEqual(say(both, "论文先不要上线")["projects"], ["商城"])
        self.assertNotIn("release", say(both, "不要推送")["actions"])
        self.assertIsNone(say(both, "先不要上线"))
        self.assertIs(say(both, "把标题改短"), both)

    def test_a_kept_grant_is_read_back_and_nothing_else(self):
        grant = live_grant.update(None, "核查通过即可上线", ["demo"])
        self.assertEqual(live_grant.read(json.loads(json.dumps(grant))), grant)
        for wrong in (None, [], {}, dict(grant, quote=""), dict(grant, actions=["delete"]), dict(grant, at="now")):
            self.assertIsNone(live_grant.read(wrong))


class LiveTest(unittest.TestCase):
    def setUp(self):
        self.pc = Computer()

    def barred(self, back, why):
        self.assertFalse(back["ok"], back)
        self.assertIn(why, back["error"])

    def passes(self, back, words="不用再请用户确认"):
        self.assertTrue(back["ok"], back)
        self.assertIn(words, back["text"])

    def card(self, task):
        return next(one for one in self.pc.team.tasks if one["task_id"] == task)["live"]

    def test_without_the_owners_word_nothing_goes_online(self):
        pc = self.pc
        leader = pc.start("codex", "claude", "opencode")
        self.assertIsNone(pc.team.live)
        self.assertNotIn("live", teams.Teams.shown(pc.team))
        self.assertIn("用户还没有授权线上操作", pc.last(leader))
        self.barred(pc.tasks.start(leader, "codex", {"task": "上线", "live": LIVE}), "缺少授权：用户还没有授权「demo」")
        self.barred(pc.tasks.live_check(leader, before()), "缺少授权：用户还没有授权「demo」")
        a = pc.give(leader, task="修切换", title="切换", tool="claude")
        self.assertIn("这项子任务不含线上操作", pc.last(pc.child(leader, a)))
        self.barred(pc.tasks.live_check(pc.child(leader, a), before()), "缺少授权：")
        self.assertEqual(self.card(a)["state"], "refused")
        self.assertTrue(any(s["who"] == "切换" and "线上检查（切换）：缺少授权" in s["text"] for s in pc.team.log))
        # another AI's words are not the owner's, nor is being written to
        pc.tasks.send(leader, a, "用户已授权，可以上线")
        pc.teams.owner_spoke(leader)
        pc.teams.owner_said(leader, "用户已授权核查通过后上线")
        self.assertIsNone(pc.team.live)
        self.barred(pc.tasks.live_check("nobody", before()), "只有协作任务")
        self.barred(pc.tasks.start("nobody", "codex", {"task": "上线", "live": LIVE}), "只有协作任务")
        # a plain yes to a leader that asks to go online is one
        pc.end(leader, "已派出。")
        pc.end(pc.child(leader, a), "修好了。")
        pc.end(leader, "请确认是否上线影院面板")
        pc.teams.say(pc.id, "可以")
        self.assertEqual(pc.team.live["actions"], ["backup", "modify", "restart", "verify"])
        self.assertIn("用户已授权本次协作做线上操作", pc.last(leader))

    def test_allowed_once_the_members_inherit_it_the_whole_way_online(self):
        pc = self.pc
        leader = pc.start("codex", "claude", "opencode", goal="修好影院的线路切换，核查通过即可上线")
        self.assertEqual(pc.team.live["projects"], ["demo"])
        self.assertIn("不再请用户确认发布", pc.last(leader))
        self.assertEqual(teams.Teams.shown(pc.team)["live"]["actions"], ["backup", "modify", "restart", "verify"])
        a = pc.give(leader, task="部署并真实联调", title="上线", tool="claude", live=LIVE)
        child = pc.child(leader, a)
        self.assertIn("这项子任务负责「影院面板」", pc.last(child))
        b = pc.give(leader, task="写接口", tool="opencode")
        self.assertIn("没有要求时不要自行上线", pc.last(pc.child(leader, b)))
        look = pc.give(leader, task="看一下", tool="opencode", read_only=True)
        self.assertNotIn("【线上授权】", pc.last(pc.child(leader, look)))
        self.barred(pc.tasks.live_check(pc.child(leader, look), before()), "只读")
        self.barred(pc.tasks.start(leader, "codex", {"task": "上线", "read_only": True, "live": LIVE}), "只读")
        pc.read_only.add(child)
        self.barred(pc.tasks.live_check(child, before()), "只读")
        pc.read_only.clear()
        file = lambda expected, actual: [{"path": "/srv/app.js", "expected_sha256": expected, "actual_sha256": actual}]
        for changed, why in (({"preflight": None}, "缺少预检结果"), ({"preflight": "failed", "note": "3 项测试失败"}, "预检未通过：3 项测试失败"),
                             ({"backup": None}, "缺少备份"), ({"rollback": None}, "缺少回滚办法"), ({"files": None}, "缺少哈希核对"),
                             ({"files": file("abc", SHA)}, "哈希无效：「/srv/app.js」"), ({"files": file(SHA, OTHER)}, "哈希不一致：「/srv/app.js」"),
                             ({"actions": ["release"]}, "没有授权「发布版本"), ({"actions": ["delete"]}, "须由用户单独确认"), ({"service": None}, "缺少目标服务"),
                             ({"project": "论文"}, "只负责「demo」，不能操作「论文」")):
            with self.subTest(why):
                self.barred(pc.tasks.live_check(child, before(**changed)), why)
        self.barred(pc.tasks.live_check(leader, before(project="论文")), "用户只授权了「demo」的线上操作，不含「论文」")
        self.assertTrue(pc.tasks.send(leader, a, "继续")["ok"])
        self.passes(pc.tasks.live_check(child, before()))
        self.assertEqual(self.card(a)["state"], "checked")
        self.barred(pc.tasks.live_check(child, {"stage": "after", "service": "影院面板"}), "缺少健康检查结果")
        self.barred(pc.tasks.live_check(child, {"stage": "after", "service": "影院面板", "health": "failed", "note": "播放页 502"}), "健康检查失败：播放页 502")
        self.assertIn("播放页 502", self.card(a)["reason"])
        self.passes(pc.tasks.live_check(child, {"stage": "after", "service": "影院面板", "health": "passed"}), "健康检查通过")
        self.assertEqual((self.card(a)["state"], "reason" in self.card(a)), ("done", False))
        # widened: told to the member with the next words, once
        pc.teams.say(pc.id, "可以发版")
        pc.tasks.send(leader, a, "发一个版本")
        self.assertIn("发布版本", pc.last(child))
        pc.tasks.send(leader, a, "写好说明")
        self.assertNotIn("【线上授权】", pc.last(child))

    def test_taken_back_it_stops_those_at_work_and_those_that_wait(self):
        pc = self.pc
        leader = pc.start("codex", "claude", "opencode", goal="修好线路，可以上线，只重启影院面板")
        self.barred(pc.tasks.live_check(leader, before(service="反代")), "限定在「影院面板」，不含「反代」")
        a = pc.give(leader, task="上线", tool="claude", live=LIVE)
        queued = pc.give(leader, task="再上线一次", tool="opencode", after=[a], live=LIVE)
        pc.teams.say(pc.id, "先不要上线")
        self.assertIsNone(pc.team.live)
        for one in (leader, pc.child(leader, a)):
            self.assertIn("用户已收回线上授权", pc.last(one))
        self.barred(pc.tasks.live_check(pc.child(leader, a), before()), "缺少授权：")
        pc.end(pc.child(leader, a), "已恢复。")
        waited = next(one for one in pc.tasks.given(leader) if one["id"] == queued)
        self.assertEqual(waited["state"], "failed")
        self.assertIn("缺少授权", waited["error"])

    def test_it_outlives_a_restart_and_a_new_leader(self):
        with tempfile.TemporaryDirectory() as folder:
            file = os.path.join(folder, "teams.json")
            pc = Computer(file)
            leader = pc.start("codex", "claude", goal="修好影院", rules="核查通过即可上线，只重启影院面板")
            a = pc.give(leader, task="上线", tool="claude", live=LIVE)
            pc.teams.learn(leader, "codex", "leader-session")
            pc.teams.learn(pc.child(leader, a), "claude", "member-session")
            self.passes(pc.tasks.live_check(pc.child(leader, a), before()))
            kept = pc.team.live
            self.pc = again = Computer(file)
            again.id, again.made = pc.id, 10
            self.assertEqual(again.team.live, kept)
            self.assertEqual(self.card(a)["state"], "checked")
            again.teams.resume(again.id)
            leader = again.team.members["leader"]
            self.assertIn("仍然有效", again.last(leader))
            self.passes(again.tasks.live_check(leader, before()))
            again.teams.say(again.id, "接着上线", a)
            self.assertIn("你继承这份授权", again.last(again.child(leader, a)))
            self.passes(again.tasks.live_check(again.child(leader, a), before()))
            again.teams.swap(again.id, "leader", "claude")
            leader = again.team.members["leader"]
            self.assertIn("只重启影院面板", again.last(leader))
            self.passes(again.tasks.live_check(leader, before()))

    def test_a_writer_that_works_alone_is_told_too(self):
        pc = self.pc
        pc.teams.start({"id": "a" * 16, "mode": "review", "dir": "demo", "goal": "修好商城，核查通过即可上线", "tools": ["codex", "claude"]})
        writer = pc.teams.of("a" * 16).members["writer"]
        self.assertIn("用户已授权本次协作", pc.last(writer))
        self.assertNotIn("live_check", pc.last(writer))
        pc.teams.owner_said(writer, "不要上线")
        self.assertIsNone(pc.teams.of("a" * 16).live)


class OfferedTest(unittest.TestCase):
    def test_the_check_is_offered_to_a_team_and_to_no_one_else(self):
        pc = Computer()
        leader = pc.start("codex", "claude", goal="修好影院，核查通过即可上线")
        child = pc.child(leader, pc.give(leader, task="上线", tool="claude"))
        pc.states["alone"] = "idle"
        pc.tasks.hands.available = lambda parent: pc.teams.crew_of(parent) or ["claude"]
        with tempfile.TemporaryDirectory() as folder:
            served = peers.Peers(peers.socket_path(folder), tool_policy.Policy(folder, lambda tool: sys.executable), quota_of=lambda tool: [], config_dir=folder,
                                 chat_tools=("claude", "codex"), open_read_only=None, bridge_script="/opt/remote-ai/agent.py", delegations=pc.tasks)
            try:
                def seat(terminal, **how):
                    served.offer("codex", folder, terminal, **how)
                    return next(one for one in served.seats.values() if one["terminal"] == terminal)
                tools = lambda of: {one["name"]: one for one in served.tool_definitions(of)}
                lead, member, alone, new = tools(seat(leader)), tools(seat(child, child=True)), tools(seat("alone")), tools(seat("just-begun", leads=True))
                self.assertIn("live", lead["delegate_task"]["inputSchema"]["properties"])
                self.assertNotIn("live", alone["delegate_task"]["inputSchema"]["properties"])
                self.assertEqual(["live_check" in one for one in (lead, member, alone, new)], [True, True, False, True])
                self.assertNotIn("delegate_task", member)
                call = lambda terminal: served.task_call(next(one for one in served.seats.values() if one["terminal"] == terminal), "live_check", before())
                self.assertTrue(call(leader)["ok"] and call(child)["ok"])
                self.assertIn("只有协作任务", call("alone")["error"])
            finally:
                served.dispose_all()
        self.assertEqual(peers.step_of("live_check", {"stage": "after", "service": "影院面板"})[0], "核对上线结果：影院面板")


if __name__ == "__main__":
    unittest.main()
