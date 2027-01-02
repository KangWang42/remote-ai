"""The teams orchestration on this machine (agent-linux/teams.py): the ways of working,
turn handling, cards/grouping, cleanup, and persistence."""
import os
import json
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import auto_archive
import task_goals
import sys
import tempfile
import unittest
from unittest import mock

import tool_policy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import delegations  # noqa: E402
import teams  # noqa: E402


class FakeHands:
    def __init__(self, tools=("claude", "codex", "opencode", "qoder", "cline", "pi")):
        self.opened, self.said, self.stopped, self.closed_terms = [], [], [], []
        self.changes_text = ""
        self.policy = tool_policy.Policy(os.path.join(tempfile.gettempdir(), "absent-policy"), lambda tool: sys.executable)
        self.available_tools = list(tools)
        self.count = 0
        self.limits = None
        self.worktrees_created = []
        self.worktrees_cleaned = []
        self.applied = []
        self.fail_open = None

    tasks, leads = None, ("claude", "codex")

    def begin_in(self, tool, dir_name, words, read, folder_override=None, leads=False, session="", model=""):
        if self.fail_open:
            raise self.fail_open
        self.count += 1
        terminal = "t%d" % self.count
        self.opened.append({"tool": tool, "dir": dir_name, "words": words, "read": read,
                            "folder": folder_override, "terminal": terminal, "session": session, "model": model})
        return terminal

    def say(self, terminal, words):
        self.said.append((terminal, words))

    def stop(self, terminal):
        self.stopped.append(terminal)

    def close(self, terminal):
        self.closed_terms.append(terminal)

    def changes(self, dir_name):
        return self.changes_text

    def available(self):
        return list(self.available_tools)

    def make_worktree(self, dir_name, team_id, tool):
        path = "/tmp/wt/%s/%s" % (team_id, tool)
        self.worktrees_created.append((dir_name, team_id, tool, path))
        return {"path": path, "base_commit": "abc123"}

    def worktree_diff(self, path, base_commit):
        return "diff for " + path

    def worktree_stat(self, path, base_commit):
        return "1 个文件改动：" + os.path.basename(path)

    def apply_worktree(self, dir_name, path, base_commit):
        self.applied.append((dir_name, path, base_commit))
        return "1 个文件改动：app.py"

    def clean_worktrees(self, dir_name, team_id):
        self.worktrees_cleaned.append((dir_name, team_id))


class CustomError(Exception):
    pass


class TeamsTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.hands = FakeHands()
        self.file = os.path.join(self.folder.name, "teams.json")
        self.teams = teams.Teams(self.file, self.hands, error_types=(teams.OpError, CustomError, ValueError))

    def tearDown(self):
        self.folder.cleanup()

    def item(self, mode="review", tools=("claude", "opencode"), **extra):
        item = {"id": "a" * 24, "mode": mode, "dir": "demo", "goal": "写一个加法函数", "tools": list(tools),
                "rounds": 3}
        item.update(extra)
        return item

    def opened_terminal(self, at):
        return self.hands.opened[at]["terminal"]

    def test_missing_or_rejected_session_never_restarts_fresh(self):
        team = self.teams.start(self.item())
        writer = team.members["writer"]
        attempts = []
        begin = self.hands.begin_in

        def unavailable(*args):
            raise teams.OpError("gone")

        def reject(*args, **kwargs):
            attempts.append(kwargs.get("session"))
            raise teams.OpError("resume failed")

        self.hands.say, self.hands.begin_in = unavailable, reject
        again = teams.Teams(self.file, self.hands)
        again.resume(team.id)
        self.assertEqual(attempts, [])
        self.assertIn("原会话编号", again.of(team.id).note)
        again.learn(writer, "claude", "writer-session")
        paused = again.say(team.id, "继续核对")
        self.assertEqual(attempts, ["writer-session"])
        self.assertEqual((paused.state, paused.awaited, paused.members["writer"]), ("paused", ["writer"], writer))
        self.assertIn("resume failed", paused.note)
        self.hands.begin_in = begin
        retry = teams.Teams(self.file, self.hands)
        retry.resume(team.id)
        self.assertEqual((retry.of(team.id).state, self.hands.opened[-1]["session"]), ("running", "writer-session"))

    def test_same_tool_restart_needs_the_original_session(self):
        team = self.teams.start(self.item())
        writer = team.members["writer"]
        with self.assertRaisesRegex(teams.OpError, "原会话编号"):
            self.teams.swap(team.id, "writer", "claude")
        self.teams.learn(writer, "claude", "writer-session")
        self.hands.state_of = lambda terminal: "confirm"
        with self.assertRaisesRegex(teams.OpError, "仍在使用"):
            self.teams.swap(team.id, "writer", "claude")
        self.assertEqual((len(self.hands.opened), self.hands.stopped), (1, []))
        self.hands.state_of = lambda terminal: ""
        resumed = self.teams.swap(team.id, "writer", "claude")
        self.assertEqual((resumed.state, self.hands.opened[-1]["session"]), ("running", "writer-session"))

    def test_a_review_team_begins_with_the_writer_and_hands_the_review_to_the_second(self):
        team = self.teams.start(self.item())
        self.assertEqual(team.state, "running")
        self.assertEqual(len(self.hands.opened), 1)
        first = self.hands.opened[0]
        self.assertEqual((first["tool"], first["dir"], first["read"]), ("claude", "demo", False))
        self.assertIn("写一个加法函数", first["words"])
        self.teams.turned(first["terminal"], "done", "我加了 add 函数")
        self.assertEqual(len(self.hands.opened), 2)
        second = self.hands.opened[1]
        self.assertEqual((second["tool"], second["read"]), ("opencode", True))
        self.assertIn("REVIEW: PASS", second["words"])
        self.assertIn("我加了 add 函数", second["words"])
        self.teams.turned(second["terminal"], "done", "REVIEW: PASS")
        self.assertEqual(self.teams.of(team.id).state, "done")

    def finished(self, last):
        """A review of one round whose reviewer said `last`; and how its two conversations stand."""
        states = {}
        self.hands.close = lambda terminal: (self.hands.closed_terms.append(terminal), states.__setitem__(terminal, ""))
        team = self.teams.start(self.item(rounds=1))
        for at, said in enumerate(("写好了", last)):
            terminal = self.opened_terminal(at)
            self.teams.learn(terminal, ("claude", "opencode")[at], "12345678-1111-4111-8111-00000000000%d" % at)
            states[terminal] = "idle"
            self.teams.turned(terminal, "done", said)
            self.assertEqual(self.hands.closed_terms, [])
        self.assertEqual(self.teams.of(team.id).state, "done")
        return team.id, states

    def test_members_of_a_passed_review_are_closed(self):
        team, states = self.finished("REVIEW: PASS")
        self.teams.sweep(states.get)
        self.teams.sweep(states.get)
        self.assertEqual(sorted(self.hands.closed_terms), sorted(states))

    def test_members_stay_where_points_are_open_or_the_owner_wrote(self):
        _, states = self.finished("REVIEW: CHANGES\n1. 漏了边界")
        self.teams.sweep(states.get)
        self.assertEqual(self.hands.closed_terms, [])

    def test_a_member_its_owner_wrote_to_stays_and_one_that_does_not_close_is_said(self):
        team, states = self.finished("REVIEW: PASS")
        self.teams.closer.retry = 0
        self.hands.close = mock.Mock(side_effect=OSError("拒绝访问"))
        self.teams.owner_spoke(self.opened_terminal(0))
        for _ in range(6):
            self.teams.sweep(states.get)
        self.assertEqual([one.args[0] for one in self.hands.close.call_args_list], [self.opened_terminal(1)] * 3)
        said = [step["text"] for step in self.teams.of(team).log if "未能关闭" in step["text"]]
        self.assertEqual(len(said), 1)
        self.assertIn("拒绝访问", said[0])

    def test_changes_verdict_starts_the_next_round_and_rounds_run_out(self):
        team = self.teams.start(self.item(rounds=2))
        writer = self.opened_terminal(0)
        self.teams.turned(writer, "done", "第一轮")
        reviewer = self.opened_terminal(1)
        self.teams.turned(reviewer, "done", "REVIEW: CHANGES\n第一行有问题")
        self.assertEqual(self.teams.of(team.id).round, 2)
        self.assertEqual(len(self.hands.opened), 2)
        self.assertEqual(self.hands.said[-1][0], writer)
        self.assertIn("审查意见", self.hands.said[-1][1])
        self.teams.turned(writer, "done", "改好了")
        self.assertEqual(self.hands.said[-1][0], reviewer)
        self.teams.turned(reviewer, "done", "REVIEW: CHANGES\n还有问题")
        self.assertEqual(self.teams.of(team.id).state, "done")
        self.assertIn("最后一轮", self.teams.of(team.id).note)

    def test_short_quota_done_reply_triggers_failure_handling(self):
        self.hands.available_tools = ["claude", "opencode"]
        team = self.teams.start(self.item())
        writer = self.opened_terminal(0)
        self.teams.turned(writer, "done", "You have hit your limit for this window.")
        one = self.teams.of(team.id)
        self.assertEqual(one.state, "paused")
        self.assertEqual(one.failed.get("claude"), "额度已用尽")

    def test_compare_keeps_summaries_stats_and_diffs_distinct_and_picks_winner(self):
        team = self.teams.start(self.item(mode="compare", tools=("codex", "opencode"), rounds=1))
        self.assertEqual(len(self.hands.opened), 2)
        self.assertEqual(self.hands.opened[0]["folder"], "/tmp/wt/%s/codex" % team.id)
        self.assertEqual(self.hands.opened[1]["folder"], "/tmp/wt/%s/opencode" % team.id)
        self.teams.turned(self.opened_terminal(0), "done", "Codex 方案说明")
        self.teams.turned(self.opened_terminal(1), "done", "OpenCode 方案说明")
        ready = self.teams.of(team.id)
        self.assertEqual(ready.state, "choose")
        self.assertEqual(ready.summaries["codex"], "Codex 方案说明")
        self.assertEqual(ready.stats["codex"], "1 个文件改动：codex")
        self.assertIn("diff for", ready.diffs["codex"])
        self.assertNotEqual(ready.summaries["codex"], ready.diffs["codex"])
        self.assertNotEqual(ready.diffs["codex"], ready.stats["codex"])
        shown = teams.Teams.shown(ready)
        by_tool = {c["tool"]: c for c in shown["candidates"]}
        self.assertEqual(by_tool["opencode"]["summary"], "OpenCode 方案说明")
        self.assertIn("diff for", by_tool["opencode"]["diff"])
        picked = self.teams.pick(team.id, "opencode")
        self.assertEqual(picked.state, "done")
        self.assertEqual(picked.picked, "opencode")
        self.assertEqual(len(self.hands.applied), 1)
        self.assertEqual(len(self.hands.worktrees_cleaned), 1)

    def test_the_owner_interjects_into_the_awaited_member(self):
        team = self.teams.start(self.item())
        writer = self.opened_terminal(0)
        self.teams.say(team.id, "记得写测试")
        self.assertEqual(self.hands.said[-1][0], writer)
        self.assertIn("【用户插话】", self.hands.said[-1][1])

    def test_swap_replaces_a_paused_writer_and_reopens_it(self):
        self.hands.available_tools = ["claude", "opencode"]
        team = self.teams.start(self.item())
        writer = self.opened_terminal(0)
        self.teams.turned(writer, "failed", "额度已用尽")
        self.assertEqual(self.teams.of(team.id).state, "paused")
        self.teams.swap(team.id, "writer", "opencode", "换个试试")
        self.assertEqual(self.teams.of(team.id).tools[0], "opencode")
        self.assertIn(writer, self.hands.stopped)
        self.assertEqual(self.hands.opened[-1]["tool"], "opencode")
        self.assertIn("接手", self.hands.opened[-1]["words"])

    def test_closed_awaited_member_pauses_cleanly(self):
        team = self.teams.start(self.item())
        writer = self.opened_terminal(0)
        self.teams.closed(writer)
        one = self.teams.of(team.id)
        self.assertEqual(one.state, "paused")
        self.assertIn("中断", one.note)

    def test_cards_learn_and_remove_closes_opened_terminals(self):
        team = self.teams.start(self.item())
        writer = self.opened_terminal(0)
        self.teams.learn(writer, "claude", "11111111-2222-3333-4444-555555555555")
        self.assertEqual(self.teams.team_of(writer), team.id)
        self.assertEqual(self.teams.team_of_session("claude", "11111111-2222-3333-4444-555555555555"), team.id)
        shown = teams.Teams.shown(self.teams.of(team.id))
        self.assertEqual(shown["member_sessions"]["writer"],
                         {"id": "11111111-2222-3333-4444-555555555555", "tool": "claude"})
        cards = self.teams.cards(asking=lambda term: term == writer)
        self.assertEqual(len(cards), 1)
        self.assertTrue(cards[0]["confirm"])
        self.assertEqual(cards[0]["tools"], ["claude", "opencode"])
        with self.assertRaises(teams.OpError):
            self.teams.remove(team.id)
        self.teams.stop(team.id)
        self.assertTrue(self.teams.remove(team.id))
        self.assertIn(writer, self.hands.closed_terms)
        self.assertIsNone(self.teams.of(team.id))

    def test_teams_survive_a_restart_and_a_running_one_pauses(self):
        team = self.teams.start(self.item())
        self.teams.learn(self.opened_terminal(0), "claude", "11111111-2222-3333-4444-555555555555")
        again = teams.Teams(self.file, self.hands)
        loaded = again.of(team.id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.state, "paused")
        self.assertIn("重新启动", loaded.note)
        self.assertEqual(loaded.sessions["writer"]["tool"], "claude")

    def test_custom_error_type_message_is_preserved_when_open_fails(self):
        self.hands.fail_open = CustomError("最多同时运行 16 个终端")
        team = self.teams.start(self.item())
        self.assertEqual(team.state, "failed")
        self.assertIn("最多同时运行 16 个终端", team.note)


    def test_shared_goal_examples(self):
        cases = json.loads((Path(__file__).resolve().parents[1] / "tests/work_state_cases.json").read_text("utf8"))
        for goal, title in cases["title"]:
            self.assertEqual(task_goals.title(goal), title)
        for a, b, same in cases["same"]:
            self.assertEqual(task_goals.same(a, b), same)
        self.assertEqual(task_goals.title("🌏" * 26), "🌏" * 19 + "…")

    def test_duplicate_under_lock_and_source_promotion(self):
        def start(n):
            source = SimpleNamespace(id="source-" + str(n), project="demo", tool="claude", session="session-" + str(n), model="", effort="")
            return self.teams.start_result(self.item(id="%016x" % n, duplicate="ask", from_terminal=source.id), source)
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(start, range(20)))
        self.assertEqual((len(self.teams.items), len(self.hands.said)), (1, 1))
        self.assertEqual(sum("duplicate" in r for r in results), 19)
        first = self.teams.items[0]
        self.assertEqual(self.teams.start(self.item(id="f"*16)).id, first.id)
        self.assertEqual(self.teams.start_result(self.item(id="e"*16, goal="写一个 加法函数！", duplicate="ask"))["duplicate"]["id"], first.id)
        self.assertNotEqual(self.teams.start(self.item(id="d"*16, duplicate="separate")).id, first.id)
        self.assertNotEqual(self.teams.start(self.item(id="c"*16, dir="elsewhere", duplicate="ask")).id, first.id)

    def test_legacy_merge_and_panel_restart(self):
        rows = [self.item(id="%016x" % i, state=state, updated=int(time.time()), created=i)
                for i, state in enumerate(("stopped", "running", "running"))]
        rows.append(self.item(mode="panel", id="f"*16, state="running", awaited=["writer"], goal="会审", retry_at=1))
        Path(self.file).write_text(json.dumps(rows), encoding="utf8")
        loaded = teams.Teams(self.file, self.hands)
        self.assertTrue(loaded.of(rows[0]["id"]).archived)
        self.assertIn("重复", loaded.of(rows[1]["id"]).note)
        self.assertEqual(loaded.of(rows[2]["id"]).merged[0]["id"], rows[0]["id"])
        panel = loaded.of(rows[3]["id"])
        self.assertEqual((panel.state, panel.retry_at, panel.restart_due), ("paused", 0, False))
        loaded.stable = 0
        loaded.sweep(lambda _: "")
        self.assertFalse(self.hands.opened)

    def test_archive_days_and_reload(self):
        policy = auto_archive.AutoArchive(self.folder.name)
        self.assertEqual(policy.days, 1)
        self.hands.auto_archive_days = lambda: policy.days
        for value in ("1", "3", "7", "0"):
            policy.set(value)
            self.assertEqual(auto_archive.AutoArchive(self.folder.name).days, int(value))
        for invalid in (True, 1, "01", "2", None):
            with self.assertRaises(ValueError):
                policy.set(invalid)
        one = self.teams.start(self.item())
        self.teams.stop(one.id)
        self.teams.items[0].finished_at = int(time.time()) - 4 * 86400
        self.teams.save()
        store = teams.Teams(self.file, self.hands)
        self.assertFalse(store.items[0].archived)
        policy.set("7")
        store.apply_archive_policy()
        self.assertFalse(store.items[0].archived)
        policy.set("3")
        store.apply_archive_policy()
        self.assertTrue(store.items[0].archived)

    def test_archive_and_remove_states(self):
        for state in ("paused", "failed", "done", "stopped"):
            one = self.teams.start(self.item())
            with self.assertRaisesRegex(teams.OpError, "进行"):
                self.teams.archive(one.id, True)
            with self.assertRaisesRegex(teams.OpError, "进行"):
                self.teams.remove(one.id)
            self.teams.items[0].state = state
            self.teams.archive(one.id, True)
            self.assertTrue(self.teams.of(one.id).archived)
            self.assertTrue(self.teams.remove(one.id))

    def test_archive_and_retain(self):
        store = teams.Teams("", self.hands)
        for n in range(60):
            t = store.start(self.item(id="%016x" % n, duplicate="separate"))
            store.stop(t.id)
        with self.assertRaisesRegex(teams.OpError, "60"):
            store.start(self.item())
        for t in store.items:
            t.finished_at = int(time.time()) - 86500
        self.assertEqual(len(store.cards()), 30)
        self.assertEqual(len(store.listed()), 30)
        self.assertTrue(all(t.archived for t in store.items))
        new = store.start(self.item())
        self.assertEqual((len(store.items), len(store.cards())), (60, 31))
        with self.assertRaises(teams.OpError):
            store.archive(new.id, True)
        store.stop(new.id)
        store.archive(new.id, True)
        store.archive(new.id, False)
        self.assertFalse(store.of(new.id).archived)

    def test_archive_refused_or_reversed_for_active_members(self):
        t = self.teams.start(self.item(mode="lead"))
        self.teams.stop(t.id)
        for state in ("running", "waiting"):
            current = self.teams.items[0]
            current.tasks = []
            self.teams.archive(t.id, True)
            self.teams.board(t.lead, dict(task_id="abc", title="继续", tool="claude", state=state))
            current.finished_at = 1
            card = self.teams.cards()[0]
            self.assertFalse(card["archived"])
            self.assertEqual(card["status"], state)
            with self.assertRaises(teams.OpError):
                self.teams.archive(t.id, True)


class RosterTest(unittest.TestCase):
    """Who leads and who works, as the phone sets it."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.hands = FakeHands()
        self.file = os.path.join(self.folder.name, "teams.json")
        self.teams = teams.Teams(self.file, self.hands)
        self.item = {"id": "b" * 24, "mode": "lead", "dir": "demo", "goal": "写加法",
                     "tools": ["codex", "opencode"], "rounds": 3}

    def tearDown(self):
        self.folder.cleanup()

    def test_roster_rows_are_checked_and_kept(self):
        given = dict(self.item, roster=[
            {"role": "leader", "tool": "codex", "model": "gpt-5.1-codex", "effort": "high"},
            {"role": "member-1", "tool": "opencode", "model": "", "effort": "medium"}])
        team = self.teams.start(given)
        self.assertEqual(team.tools, ["codex", "opencode"])
        self.assertEqual(team.models["codex"], "gpt-5.1-codex")
        self.assertEqual(team.efforts["opencode"], "medium")
        self.assertEqual(teams.Team.from_json(team.to_json()).models, team.models)
        self.assertEqual(teams.Team.from_json(team.to_json()).efforts, team.efforts)

    def test_an_invalid_roster_is_refused(self):
        bad = [
            [{"role": "member-1", "tool": "opencode", "model": "", "effort": ""}],
            [{"role": "leader", "tool": "codex", "model": "", "effort": ""},
             {"role": "leader", "tool": "opencode", "model": "", "effort": ""}],
            [{"role": "leader", "tool": "codex", "model": "", "effort": ""},
             {"role": "member-1", "tool": "", "model": "", "effort": ""}],
            [{"role": "leader", "tool": "codex", "model": "bad name!", "effort": ""},
             {"role": "member-1", "tool": "opencode", "model": "", "effort": ""}],
            [{"role": "leader", "tool": "codex", "model": "", "effort": "very high"},
             {"role": "member-1", "tool": "opencode", "model": "", "effort": ""}],
        ]
        for rows in bad:
            with self.subTest(rows=rows), self.assertRaises(teams.OpError):
                self.teams.start(dict(self.item, roster=rows))

    def test_model_and_effort_accept_only_safe_names(self):
        self.assertTrue(teams.model_ok(""))
        self.assertTrue(teams.model_ok("models/gemini-3-pro"))
        self.assertTrue(teams.model_ok("sonnet[1m]"))
        self.assertFalse(teams.model_ok("gpt 5; rm -rf /"))
        self.assertTrue(teams.effort_ok(""))
        self.assertTrue(teams.effort_ok("xhigh"))
        self.assertFalse(teams.effort_ok("VERY HIGH"))

    def test_auto_roster_accepts_a_leader_only_phone_roster(self):
        # The phone sends one leader row plus auto_roster when it asks the
        # computer to pick the members; this is not the manual two-role case.
        given = dict(self.item, roster=[{"role": "leader", "tool": "codex", "model": "", "effort": ""}],
                     auto_roster=True)
        team = self.teams.start(given)
        self.assertEqual(team.tools, ["codex"])
        self.assertEqual(team.state, "running")

    def test_a_roster_tool_must_be_one_this_computer_has(self):
        rows = [{"role": "leader", "tool": "codex", "model": "", "effort": ""},
                {"role": "member-1", "tool": "not-a-tool", "model": "", "effort": ""}]
        with self.assertRaises(teams.OpError):
            self.teams.start(dict(self.item, roster=rows))

    def test_a_non_list_roster_is_refused_not_ignored(self):
        with self.assertRaises(teams.OpError):
            self.teams.start(dict(self.item, roster={"role": "leader", "tool": "codex"}))

    def test_metadata_reaches_the_phone_and_survives_a_restart(self):
        given = dict(self.item, roster=[
            {"role": "leader", "tool": "codex", "model": "gpt-5.1-codex", "effort": "high"},
            {"role": "member-1", "tool": "opencode", "model": "", "effort": "medium"}],
            context="只用标准库")
        team = self.teams.start(given)
        shown = teams.Teams.shown(team)
        for key in ("roster", "auto_roster", "models", "efforts", "context"):
            self.assertIn(key, shown)
        cards = {card["id"]: card for card in self.teams.cards()}
        self.assertEqual(cards[team.id]["models"], team.models)
        again = teams.Teams(self.file, FakeHands()).of(team.id)
        self.assertEqual(again.context, "只用标准库")


class Computer:
    """One computer: its conversations (all played), with the teams and the tasks wired as agent.py wires them."""

    def __init__(self, file="", installed=("claude", "codex", "opencode")):
        self.states, self.tools, self.words, self.stopped, self.closed, self.used = {}, {}, [], [], [], {}
        self.installed, self.made = list(installed), 0
        self.task_sessions, self.task_models, self.models = [], [], []
        limits = lambda tool: [{"name": "five_hour", "used": self.used[tool]}] if tool in self.used else []

        def begin(one):
            self.task_sessions.append(one.get("session", ""))
            self.task_models.append(one["model"])
            if not self.state_of(one["parent"]):
                raise delegations.Refused("原对话已结束")
            self.open(one["terminal"], one["tool"], one["read"], one["words"])
            return {"terminal": one["terminal"], "project": "demo", "root": "/tmp/demo", "folder": "/tmp/demo", "mode": "read" if one["read"] else "full"}

        def told(terminal, words):
            self.say(terminal, words)
            self.teams.told(terminal)

        policy = tool_policy.Policy(os.path.join(tempfile.gettempdir(), "absent-policy"), lambda tool: sys.executable)
        self.tasks = delegations.Delegations(delegations.Hands(policy=policy,
            begin=begin, state_of=self.state_of, say=told, stop=self.stopped.append, close=self.close, answer=lambda *_: True,
            card=lambda terminal, card: self.teams.board(terminal, card), session_of=lambda terminal: "session-" + terminal,
            available=lambda parent: self.teams.crew_of(parent), limits=limits))

        self.sessions = []

        def lead(tool, dir_name, words, read, folder=None, leads=False, session="", model=""):
            self.sessions.append(session)
            self.models.append(model)
            self.made += 1
            self.open("lead%d" % self.made, tool, read, words)
            return "lead%d" % self.made

        self.teams = teams.Teams(file, teams.Hands(policy=policy,
            begin_in=lead, say=self.say, stop=self.stopped.append, close=self.close, changes=lambda name: "M cart.js",
            available=lambda: self.installed, limits=limits, tasks=self.tasks, leads=("claude", "codex")))

    def open(self, terminal, tool, read, words):
        self.states[terminal], self.tools[terminal] = "busy", tool + (":read" if read else "")
        self.words.append((terminal, words))

    def state_of(self, terminal):
        return self.states.get(terminal, "")

    def say(self, terminal, words):
        if not self.state_of(terminal):
            raise RuntimeError("ended")
        self.states[terminal] = "busy"
        self.words.append((terminal, words))

    def close(self, terminal):
        self.closed.append(terminal)
        self.states[terminal] = ""

    def end(self, terminal, said, how="done"):
        """A turn ends, heard in the order the agent hears it."""
        self.states[terminal] = "idle"
        self.teams.turned(terminal, how, said)
        self.tasks.turned(terminal, how, said)

    def give(self, leader, **args):
        back = self.tasks.start(leader, "codex", args)
        assert back["ok"], back
        return back["task_id"]

    def child(self, leader, task):
        return next(one["child"] for one in self.tasks.given(leader) if one["id"] == task)

    def last(self, terminal):
        return next(words for one, words in reversed(self.words) if one == terminal)

    def start(self, *tools, **extra):
        self.id = teams.os.urandom(8).hex()
        return self.teams.start(dict({"id": self.id, "mode": "lead", "dir": "demo", "goal": "修好购物车", "tools": list(tools)}, **extra)).members["leader"]

    @property
    def team(self):
        return self.teams.of(self.id)


class LeadTest(unittest.TestCase):
    """分工协作 from its start to its end (the same cases as tests/LeadCheck.cs on Windows)."""

    def setUp(self):
        self.pc = Computer()

    def test_each_result_reaches_the_leader_as_it_comes_and_its_last_turn_ends_it(self):
        pc = self.pc
        leader = pc.start("codex", "claude", "opencode", rules="界面交给 Claude", rounds=4)
        first = pc.last(leader)
        for part in ("修好购物车", "delegate_task", "references", "项目相对路径", "界面交给 Claude", "Claude Code、OpenCode",
                     "子代理不算成员", "逐项核对"):
            self.assertIn(part, first)
        self.assertNotIn("ASSIGN", first)
        self.assertEqual((pc.team.rounds, pc.team.awaited), (0, ["leader"]))
        a, b = pc.give(leader, task="写接口", title="接口", tool="claude"), pc.give(leader, task="做页面", title="页面", tool="opencode")
        self.assertIn("claude、opencode", pc.tasks.start(leader, "codex", {"task": "x", "tool": "codex"})["error"])
        pc.end(leader, "已派出两项。")
        self.assertEqual((pc.team.state, pc.team.phase, pc.team.awaited, len(pc.team.tasks)), ("running", "members", [], 2))
        self.assertEqual(pc.teams.team_of(pc.child(leader, a)), pc.id)
        pc.end(pc.child(leader, a), "接口写好了，测试通过。")
        self.assertIn("接口写好了", pc.last(leader))
        self.assertIn("还有 1 个", pc.last(leader))
        self.assertEqual((pc.team.phase, pc.team.awaited), ("", ["leader"]))
        # sent back to the same one while the other goes on
        self.assertTrue(pc.tasks.send(leader, a, "空购物车返回 500，请修")["ok"])
        pc.end(pc.child(leader, b), "页面做好了。")
        self.assertNotIn("页面做好了", pc.last(leader))
        pc.end(leader, "接口返工中。")
        self.assertIn("页面做好了", pc.last(leader))
        pc.end(leader, "等接口。")
        self.assertEqual(pc.team.phase, "members")
        pc.end(pc.child(leader, a), "已修好，补了测试。")
        pc.end(leader, "购物车修好了，12 项测试通过。")
        self.assertEqual(pc.team.state, "done")
        self.assertIn("12 项测试通过", pc.team.note)
        self.assertTrue(any("完成「接口" in step["text"] for step in pc.team.log))
        self.assertTrue(any("接着做" in step["text"] for step in pc.team.log))
        self.assertEqual(len(teams.Teams.shown(pc.team)["tasks"]), 2)
        pc.teams.say(pc.id, "再加一个清空按钮")
        self.assertIn("清空按钮", pc.last(leader))
        pc.end(leader, "加好了。")
        self.assertEqual(pc.team.state, "done")
        pc.states[leader] = "busy"
        pc.teams.sweep(pc.state_of)
        self.assertEqual(pc.team.state, "running")

    def test_members_close_once_told_and_the_leader_a_while_after_the_end(self):
        pc = self.pc
        look = lambda: [(pc.tasks.sweep(), pc.teams.sweep(pc.state_of)) for _ in range(3)]
        leader = pc.start("codex", "claude")
        pc.teams.learn(leader, "codex", "leader-session")
        a, b = pc.give(leader, task="写接口", title="接口"), pc.give(leader, task="写页面", title="页面")
        one, two = pc.child(leader, a), pc.child(leader, b)
        pc.end(one, "接口好了")
        look()
        self.assertEqual(pc.closed, [])                 # (the leader is at work: not told yet)
        pc.end(leader, "等页面。")
        look()
        self.assertEqual((pc.closed, pc.state_of(two), pc.state_of(leader)), ([one], "busy", "busy"))
        self.assertTrue(next(task for task in pc.team.tasks if task["task_id"] == a)["closed"])
        pc.end(two, "构建失败", "failed")
        pc.end(leader, "页面先不做，接口好了。")
        pc.states[leader] = "idle"
        pc.teams.turned(leader, "done", "页面先不做，接口好了。")
        look()
        self.assertEqual((pc.team.state, pc.closed, pc.state_of(two)), ("done", [one], "idle"))
        with mock.patch.object(teams, "LINGERS", 0):
            look()
            self.assertEqual((pc.closed, pc.state_of(two), pc.team.state), ([one, leader], "idle", "done"))
            pc.teams.say(pc.id, "接口再加一个字段", a)
            back = pc.team.members["leader"]
            self.assertEqual((pc.last(back), pc.team.phase), ("", "members"))
            pc.states[back] = "idle"
            look()
            pc.end(pc.child(back, a), "字段加好了")
            self.assertIn("字段加好了", pc.last(back))
            look()
        self.assertEqual((pc.sessions[-1], pc.task_sessions[-1], len(pc.closed)), ("leader-session", "session-" + one, 3))

    def test_who_may_lead_and_who_may_work(self):
        pc = self.pc
        with self.assertRaises(teams.OpError):
            pc.start("opencode", "claude")
        leader = pc.start("codex", auto_roster=True, roster=[{"role": "leader", "tool": "codex"}])
        self.assertIn("按工作类型和剩余额度选 AI", pc.last(leader))
        self.assertEqual(pc.teams.crew_of(leader), ["claude", "codex"])
        self.assertIsNone(pc.teams.crew_of("someone"))
        look = pc.give(leader, task="查用法", kind="research")
        self.assertEqual(pc.tools[pc.child(leader, look)], "claude:read")

    def test_the_owner_speaks_to_a_member_gives_its_work_away_and_stops(self):
        pc = self.pc
        leader = pc.start("codex", "claude", "opencode")
        a = pc.give(leader, task="写接口", title="接口", tool="claude")
        child, heard = pc.child(leader, a), len(pc.words)
        pc.end(leader, "已派出。")
        pc.teams.say(pc.id, "用 REST 就行", a)
        self.assertIn("用 REST 就行", pc.last(child))
        self.assertEqual(len(pc.words), heard + 1)
        pc.teams.swap(pc.id, a, "opencode", "前端也看一下")
        following = pc.child(leader, a)
        self.assertIn(child, pc.closed)
        self.assertEqual(pc.tools[following], "opencode")
        for part in ("转交给你", "写接口", "前端也看一下"):
            self.assertIn(part, pc.last(following))
        self.assertEqual((pc.team.state, pc.team.phase), ("running", "members"))
        pc.teams.stop(pc.id)
        self.assertEqual((pc.team.state, pc.team.tasks[0]["state"]), ("stopped", "cancelled"))
        pc.teams.say(pc.id, "接着做吧")
        self.assertIn("没做完就停了", pc.last(leader))
        self.assertNotIn("cut", teams.Teams.shown(pc.team)["tasks"][0])
        pc.teams.say(pc.id, "快一点")
        self.assertNotIn("没做完就停了", pc.last(leader))
        with self.assertRaises(teams.OpError):
            pc.teams.say(pc.id, "继续", "ffffffff")
        pc.end(leader, "", "stopped")
        self.assertEqual(pc.team.state, "paused")
        pc.teams.resume(pc.id)
        self.assertTrue(pc.last(leader).startswith(teams.GO_ON))

    def test_same_ai_swap_restarts_failed_task_without_a_session(self):
        pc = self.pc
        leader = pc.start("codex", "claude")
        task_id = pc.give(leader, task="写接口", title="接口", tool="claude")
        child = pc.child(leader, task_id)
        pc.end(leader, "已派出")
        pc.tasks.hands.session_of = lambda _: ""
        pc.end(child, "工具启动失败", "failed")
        with self.assertRaisesRegex(teams.OpError, "会话编号"):
            pc.teams.say(pc.id, "再试", task_id)
        old_count = len(pc.words)
        resumed = pc.teams.swap(pc.id, task_id, "claude")
        self.assertEqual(resumed.state, "running")
        self.assertGreater(len(pc.words), old_count)
        self.assertNotEqual(pc.child(leader, task_id), child)
        self.assertIn("接手", pc.last(pc.child(leader, task_id)))
        self.assertIn("写接口", pc.last(pc.child(leader, task_id)))
        self.assertEqual(pc.task_sessions, ["", ""])
        self.assertEqual(pc.task_models[0], pc.task_models[1])

    def test_failed_member_with_session_and_leader_interruption(self):
        pc = self.pc
        leader = pc.start("codex", "claude")
        task = pc.give(leader, task="写接口", title="接口", tool="claude")
        child = pc.child(leader, task)
        pc.end(child, "构建失败", "failed")
        pc.teams.say(pc.id, "再试", task)
        self.assertEqual(pc.task_sessions[-1], "session-" + child)
        self.assertIn("再试", pc.last(pc.child(leader, task)))
        pc.end(leader, "", "stopped")
        pc.teams.say(pc.id, "继续")
        self.assertIn("task_id=" + task, pc.last(leader))
        self.assertIn("用户没有取消的，用 task_send 续派原任务", pc.last(leader))
        pc.teams.say(pc.id, "下一条")
        self.assertNotIn(task, pc.last(leader))

    def test_auto_dir_saved_cards_only_count_started_projects(self):
        pc = self.pc
        leader = pc.start("codex", "claude")
        team = pc.teams.items[0]
        team.auto_dir = True
        self.assertEqual(pc.teams.cards()[0]["dirs"], [])
        for title in ("检查", "复核"):
            pc.give(leader, task=title, tool="claude")
        self.assertEqual(pc.teams.cards()[0]["dirs"], ["demo"])
        self.assertEqual(teams.Team.from_json(team.to_json()).dirs, ["demo"])

    def test_a_leader_closed_or_out_of_quota_leaves_its_members_at_work(self):
        pc = self.pc
        leader = pc.start("codex", "claude")
        a = pc.give(leader, task="写接口", title="接口", tool="claude")
        child = pc.child(leader, a)
        pc.end(leader, "已派出。")
        pc.teams.learn(leader, "codex", "leader-session")
        pc.states[leader] = ""
        pc.teams.closed(leader)
        pc.tasks.sweep()
        self.assertEqual((pc.team.state, pc.team.tasks[0]["state"]), ("paused", "running"))
        pc.teams.resume(pc.id)
        second = pc.team.members["leader"]
        self.assertNotEqual(second, leader)
        self.assertEqual(pc.sessions, ["", "leader-session"])
        self.assertEqual(pc.last(second), teams.GO_ON)
        pc.end(second, "You've hit your usage limit.")
        third = pc.team.members["leader"]
        self.assertEqual((pc.tools[third], pc.team.state), ("claude", "running"))
        pc.end(third, "等接口。")
        pc.end(child, "接口好了")
        self.assertIn("接口好了", pc.last(third))
        pc.teams.swap(pc.id, "leader", "codex")
        self.assertEqual(pc.tools[pc.team.members["leader"]], "codex")
        with self.assertRaises(teams.OpError):
            pc.teams.swap(pc.id, "leader", "opencode")

    def test_async_resume_failure_does_not_switch_to_a_new_leader(self):
        pc = self.pc
        leader = pc.start("codex", "claude")
        pc.teams.learn(leader, "codex", "leader-session")
        pc.states[leader] = ""
        resumed = pc.teams.say(pc.id, "继续检查").members["leader"]
        pc.end(resumed, "resume rejected", "failed")
        self.assertEqual(pc.sessions, ["", "leader-session"])
        self.assertEqual((pc.team.state, pc.team.awaited), ("paused", ["leader"]))
        self.assertEqual(pc.team.sessions["leader"]["id"], "leader-session")

    def test_kept_over_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            file = os.path.join(folder, "teams.json")
            pc = Computer(file)
            leader = pc.start("codex", "claude")
            pc.teams.learn(leader, "codex", "leader-session")
            a = pc.give(leader, task="写接口", title="接口")
            pc.teams.learn(pc.child(leader, a), "claude", "12345678-2222-4222-8222-123456789abc")
            pc.end(leader, "已派出。")
            again = Computer(file)
            again.id = pc.id
            self.assertEqual((again.team.state, again.team.awaited, again.team.tasks[0]["state"]), ("paused", ["leader"], "cancelled"))
            self.assertEqual(again.team.tasks[0]["session"], "12345678-2222-4222-8222-123456789abc")
            self.assertEqual(again.teams.team_of_session("claude", "12345678-2222-4222-8222-123456789abc"), pc.id)
            again.teams.resume(pc.id)
            self.assertEqual(again.sessions, ["leader-session"])
            back = again.team.members["leader"]
            self.assertIn("没做完就停了", again.last(back))
            again.end(back, "全部完成。")
            self.assertEqual(Computer(file).teams.of(pc.id).state, "done")
        # one kept by a version that worked in rounds: its leader goes on without them
        old = teams.Team.from_json({"id": "c" * 24, "mode": "lead", "state": "paused", "phase": "verify", "rounds": 3, "awaited": ["opencode"], "tools": ["codex", "opencode"]})
        self.assertEqual((old.rounds, old.phase, old.awaited), (0, "", ["leader"]))

    def test_claude_code_leads_with_opus_also_after_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            file = os.path.join(folder, "teams.json")
            pc = Computer(file)
            leader = pc.start("claude", "codex")
            pc.teams.learn(leader, "claude", "leader-session")
            self.assertEqual((pc.models, pc.team.models), (["opus"], {"claude": "opus"}))
            again = Computer(file)
            again.id = pc.id
            again.teams.resume(pc.id)
            self.assertEqual((again.sessions, again.models), (["leader-session"], ["opus"]))

    def test_restored_lead_task_can_continue_by_task_id_with_same_session(self):
        with tempfile.TemporaryDirectory() as folder:
            file = os.path.join(folder, "teams.json")
            pc = Computer(file)
            leader = pc.start("codex", "claude")
            pc.teams.learn(leader, "codex", "leader-session")
            task_id = pc.give(leader, task="写接口", title="接口")
            child = pc.child(leader, task_id)
            pc.teams.learn(child, "claude", "child-session")
            child_session = "session-" + child
            pc.end(leader, "已派出")
            pc.end(child, "接口完成")
            self.assertEqual(pc.tasks.given(leader)[0].get("_binding", {}).get("session"), child_session)
            again = Computer(file)
            again.id = pc.id
            self.assertIn(task_id, again.team.bindings)
            self.assertEqual(again.team.bindings[task_id].get("session"), child_session)
            self.assertEqual({k: again.team.bindings[task_id].get(k) for k in ("team", "parent_tool", "parent_session", "terminal", "tool", "project", "root", "folder", "mode")},
                             {"team": pc.id, "parent_tool": "codex", "parent_session": "leader-session", "terminal": child, "tool": "claude",
                              "project": "demo", "root": "/tmp/demo", "folder": "/tmp/demo", "mode": "full"})
            again.teams.resume(pc.id)
            back = again.team.members["leader"]
            again.teams.say(pc.id, "continue same task", task_id)
            self.assertFalse(again.tasks.send("wrong-parent", task_id, "越权续派")["ok"])
            restored = again.tasks.given(back)
            self.assertEqual(len(restored), 1)
            self.assertEqual(restored[0]["id"], task_id)
            continued = restored[0]["child"]
            self.assertEqual(again.task_sessions[-1], child_session)
            self.assertEqual((pc.task_models, again.task_models), (["opus"], ["opus"]))
            self.assertEqual(again.models, [""])            # (Codex leads, with its own default)
            again.teams.say(pc.id, "continue same task again", task_id)
            self.assertEqual(again.tasks.given(back)[0]["child"], continued)
            self.assertEqual(len(again.tasks.given(back)), 1)
            again.end(continued, "续做完成")
            self.assertEqual(len(again.tasks.given(back)), 1)
            self.assertEqual(again.tasks.given(back)[0]["id"], task_id)


    def waiting(self, pc):
        leader = pc.start("codex", "claude")
        pc.teams.learn(leader, "codex", "leader-session")
        key = pc.give(leader, task="写接口", title="接口")
        pc.end(leader, "TEAM: WAIT\n请决定方案甲还是乙？")
        return leader, key, pc.child(leader, key)

    def test_wait_survives_restart_and_answers_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "teams.json")
            pc = Computer(path)
            leader, key, child = self.waiting(pc)
            pc.end(child, "成员已经完成接口")
            for _ in range(8):
                pc.tasks.sweep()
            self.assertNotIn(leader, pc.tasks.retries)
            self.assertNotIn("成员已经完成接口", pc.last(leader))
            self.assertIn("成员已经完成接口", pc.teams.cards()[0]["note"])
            again = Computer(path)
            again.id = pc.id
            self.assertEqual((again.team.status, again.team.phase), ("waiting", "decision"))
            again.teams.say(pc.id, "选择方案甲")
            words = again.last(again.team.lead)
            for value in ("选择方案甲", "成员已经完成接口", "【子任务结果】"):
                self.assertEqual(words.count(value), 1)
            self.assertFalse(again.team.deferred)
            again.end(again.team.lead, "完成")
            again.tasks.sweep()
            self.assertEqual(again.team.state, "done")

    def test_failed_write_keeps_results(self):
        pc = self.pc
        leader, key, child = self.waiting(pc)
        pc.end(child, "保存结果甲")
        with mock.patch.object(pc.teams.hands, "say", side_effect=OSError), self.assertRaises(teams.OpError):
            pc.teams.say(pc.id, "我选甲")
        self.assertIn(key, pc.team.deferred)
        self.assertEqual(pc.team.status, "waiting")
        pc.teams.say(pc.id, "我选乙")
        pc.end(leader, "完成")
        self.assertEqual(sum(words.count("保存结果甲") for tid, words in pc.words if tid == leader), 1)
        self.assertFalse(pc.team.deferred)
        self.assertFalse(pc.tasks.pending(leader))

    def test_closed_leader_does_not_cancel_child_and_restart_does_not_reply(self):
        for model in (None, "other-model"):
            pc = Computer()
            leader, key, child = self.waiting(pc)
            pc.close(leader)
            pc.teams.closed(leader)
            pc.tasks.sweep()
            self.assertEqual(pc.team.tasks[0]["state"], "running")
            pc.end(child, "子任务交回")
            self.assertIn(key, pc.team.deferred)
            pc.teams.swap(pc.id, "leader", "codex", model=model)
            self.assertEqual(pc.models[-1], model or "")
            self.assertEqual(pc.last(pc.team.lead), "")
            self.assertEqual(pc.team.status, "waiting")
            pc.teams.resume(pc.id)
            self.assertEqual(pc.last(pc.team.lead).count("子任务交回"), 1)

    def test_new_leader_knows_question_without_approving_it(self):
        pc = self.pc
        leader, key, child = self.waiting(pc)
        pc.end(child, "交接的结果")
        new = pc.teams.swap(pc.id, "leader", "claude").lead
        self.assertEqual(pc.last(new).count("交接的结果"), 1)
        self.assertIn("请决定方案甲还是乙", pc.last(new))
        self.assertIn("用户尚未答复", pc.last(new))
        pc.end(new, "已收到")
        self.assertEqual(pc.team.status, "waiting")
        pc.teams.say(pc.id, "按甲执行")
        self.assertNotIn("交接的结果", pc.last(new))
        pc.end(new, "已完成")
        self.assertEqual(pc.team.status, "done")

    def test_member_question_while_waiting_does_not_answer_leader(self):
        pc = self.pc
        leader, key, child = self.waiting(pc)
        pc.states[child] = "confirm"
        pc.tasks.asked(child, "new", "question", "哪种？", "", ["甲", "乙"])
        self.assertEqual(pc.teams.cards()[0]["waiting_question"]["ask_id"], "new")
        with self.assertRaises(teams.OpError):
            pc.teams.answer(pc.id, key, "1", "old")
        pc.teams.answer(pc.id, key, "2", "new")
        self.assertEqual(pc.team.phase, "decision")
        pc.end(child, "是乙")
        self.assertIn(key, pc.team.deferred)
        self.assertFalse(pc.tasks.retries)

    def test_failed_member_does_not_replace_leader(self):
        pc = self.pc
        leader = pc.start("codex", "claude")
        team = pc.teams.items[0]
        team.awaited.append("member-1")
        pc.teams.handle_failure(team, "member-1", "额度已用尽")
        self.assertEqual((team.state, team.lead, team.awaited), ("running", leader, ["leader"]))
        self.assertEqual(team.failed, {"member-1": "额度已用尽"})
        self.assertIn("【成员失败】", pc.last(leader))

    def test_continuation_once_then_handover_and_wait(self):
        pc = self.pc
        leader = pc.start("codex", "claude")
        report = "TEAM: CONTINUE\n还需核查测试"
        pc.end(leader, report)
        pc.teams.sweep(lambda _: "confirm")
        self.assertNotIn("【自动续接】", pc.last(leader))
        for _ in range(2):
            pc.teams.sweep(pc.state_of)
        self.assertEqual(sum("【自动续接】" in words for _, words in pc.words), 1)
        self.assertIn("不是用户的回复", pc.last(leader))
        pc.end(leader, report)
        self.assertNotEqual(pc.team.lead, leader)
        pc.end(pc.team.lead, report)
        self.assertEqual(pc.team.status, "waiting")

    def test_unmarked_retries_are_bounded_and_finished_is_done(self):
        pc = Computer(installed=("codex", "opencode"))
        leader = pc.start("codex", "opencode")
        for _ in range(3):
            pc.end(leader, "")
            pc.teams.sweep(pc.state_of)
        self.assertEqual(pc.team.status, "waiting")
        pc.teams.resume(pc.id)
        pc.end(leader, "已完成，测试通过")
        self.assertEqual(pc.team.state, "done")

    def test_restart_claim_is_not_replayed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "teams.json")
            pc = Computer(path)
            leader = pc.start("codex", "claude")
            pc.teams.learn(leader, "codex", "leader-session")
            again = Computer(path)
            again.id = pc.id
            self.assertTrue(again.team.restart_due)
            with mock.patch.object(teams.time, "time", return_value=time.time()+20):
                again.teams.sweep(again.state_of)
            self.assertEqual(again.sessions, ["leader-session"])
            self.assertTrue(again.team.sent_auto)
            self.assertEqual(Computer(path).teams.of(pc.id).status, "waiting")

    def test_leader_retry_uses_latest_primary_reset_and_respects_stop(self):
        pc = self.pc
        leader = pc.start("codex", "claude")
        now = int(time.time())
        pc.teams.hands.limits = lambda tool: [dict(used=100, resets=now+n, group=g) for n, g in ((10, ""), (20, ""), (50, "extra"))]
        pc.end(leader, "You've hit your usage limit.")
        self.assertEqual(pc.teams.cards()[0]["retry_at"], now+20)
        with mock.patch.object(teams.time, "time", return_value=now+21):
            pc.teams.sweep(pc.state_of)
        self.assertEqual((pc.team.lead, pc.team.retries), (leader, 1))
        pc.end(leader, "You've hit your usage limit.")
        pc.teams.stop(pc.id)
        self.assertEqual((pc.team.retry_at, pc.team.state), (0, "stopped"))

    def test_named_member_switch_keeps_task_id_and_notifies_leader(self):
        pc = self.pc
        leader = pc.start("codex", "claude", roster=[dict(role="leader", tool="codex"),
            dict(role="member-1", tool="claude"), dict(role="member-2", tool="codex", model="second")])
        key = pc.give(leader, task="实现", tool="claude")
        pc.end(leader, "等成员")
        pc.end(pc.child(leader, key), "You've hit your usage limit.")
        self.assertEqual((pc.team.tasks[0]["tool"], pc.team.tasks[0]["model"]), ("codex", "second"))
        self.assertIn("【成员切换】", pc.last(leader))
        self.assertTrue(pc.tasks.pending(leader))
        pc.end(leader, "等成员")
        pc.end(pc.child(leader, key), "实现完成")
        self.assertIn("实现完成", pc.last(leader))

    def test_member_quota_retry_after_restart_with_original_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "teams.json")
            pc = Computer(path)
            leader = pc.start("codex", "claude")
            pc.teams.learn(leader, "codex", "leader-session")
            key = pc.give(leader, task="实现", tool="claude")
            child = pc.child(leader, key)
            pc.end(leader, "已派出")
            pc.end(child, "You've hit your usage limit.")
            self.assertGreater(pc.team.due, time.time())
            again = Computer(path)
            again.id = pc.id
            with mock.patch.object(teams.time, "time", return_value=pc.team.due+1):
                again.teams.sweep(again.state_of)
                again.tasks.sweep()
                again.tasks.sweep()
            self.assertEqual(again.task_sessions, ["session-" + child])
            self.assertEqual(again.team.tasks[0]["task_id"], key)
            self.assertEqual(again.team.tasks[0]["state"], "running")

    def test_former_leader_and_child_bind_to_current_recipient(self):
        pc = self.pc
        leader = pc.start("codex", "claude")
        pc.teams.learn(leader, "codex", "former-session")
        key = pc.give(leader, task="核对")
        child = pc.child(leader, key)
        pc.teams.learn(child, "claude", "member-session")
        old = pc.teams.resolve(pc.id, "codex", "former-session")
        new = pc.teams.swap(pc.id, "leader", "claude").lead
        pc.teams.learn(new, "claude", "current-session")
        with self.assertRaises(teams.OpError):
            pc.teams.forward(old, "失效批准")
        route = pc.teams.resolve(pc.id, "codex", "former-session")
        pc.teams.forward(route, "允许发布到线上")
        self.assertIn("【Agent 代理跟进】", pc.last(new))
        self.assertEqual(pc.teams.cards()[0]["former"], [dict(tool="codex", session="former-session")])
        route = pc.teams.resolve(pc.id, "claude", "member-session")
        pc.teams.forward(route, "再核对一次")
        self.assertIn("再核对一次", pc.last(child))
        pc.teams.asked(child)
        self.assertIsNone(pc.teams.resolve(pc.id, "codex", "former-session"))

    def test_manual_requires_exact_single_approval(self):
        pc = self.pc
        leader = pc.start("codex", "claude", autonomy="manual")
        self.assertFalse(pc.teams.permit_send(leader, "原地址与原文"))
        pc.end(leader, "TEAM: WAIT\n请批准")
        pc.teams.say(pc.id, "确认发送")
        self.assertTrue(pc.teams.permit_send(leader, "原地址与原文"))
        self.assertFalse(pc.teams.permit_send(leader, "原地址与原文"))
        pc.end(leader, "TEAM: WAIT\n再次确认")
        pc.teams.resume(pc.id)
        self.assertFalse(pc.teams.permit_send(leader, "改变内容"))
        pc.end(leader, "TEAM: CONTINUE")
        self.assertEqual(pc.team.state, "paused")


if __name__ == "__main__":
    unittest.main()
