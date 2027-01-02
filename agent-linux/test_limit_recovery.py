"""Real Linux chat drivers with two local JSON-lines stand-ins and no PTY."""
import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from types import SimpleNamespace
import limit_recovery as limits

import agent


def clean_folder(path):
    """A stand-in's last write can land while the temp folder is being removed."""
    attempts = 25
    for attempt in range(1, attempts + 1):
        try:
            shutil.rmtree(path)
            return
        except OSError as error:
            if error.errno != errno.ENOTEMPTY or attempt == attempts:
                raise
            time.sleep(.02)


class RecoveryRules(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.journal = limits.Journal(folder.name)
        self.chat = SimpleNamespace(tool="codex", session="session-id", limit_session="session-id", closed=False,
                                    status="idle", asks={}, asking="", auto_hop=False, closing_at=None, stopped_request=-1, request_number=1)
        self.row = dict(state="paused", resets=0, tried=False, run="r", tool="codex", prompt="继续", at=1)

    def test_new_automatic_and_saved_false(self):
        self.assertTrue(self.journal.automatic)
        self.journal.set_automatic(False)
        self.assertFalse(limits.Journal(os.path.dirname(self.journal.path)).automatic)

    def test_known_remaining_then_reset_then_pause(self):
        data = {"codex": [dict(used=100, resets=100), dict(used=100, resets=600, group="extra")], "claude": []}
        quotas = SimpleNamespace(of=data.get)
        policy = SimpleNamespace(allows=lambda t, auto: True)
        self.assertEqual(limits.automatic_action(self.chat, self.row, 10), "")
        self.row["resets"] = limits.reset_at(quotas, "codex", 10)
        self.assertEqual(self.row["resets"], 100)
        self.assertEqual(limits.best(policy, quotas, data, "codex"), ("", 0))
        self.assertEqual(limits.automatic_action(self.chat, self.row, 10), "wait")
        data["claude"] = [dict(used=24)]
        self.row["suggest"], remaining = limits.best(policy, quotas, data, "codex")
        self.assertEqual((self.row["suggest"], remaining), ("claude", 76))
        self.assertEqual(limits.automatic_action(self.chat, self.row, 10), "switch")

    def test_no_replay_hop_stop_or_pending(self):
        self.row.update(suggest="claude", resets=100)
        for change in (dict(asks={"ask": {}}), dict(asking="许可"), dict(status="confirm"), dict(auto_hop=True), dict(stopped_request=1)):
            chat = SimpleNamespace(**dict(vars(self.chat), **change))
            self.assertEqual(limits.automatic_action(chat, self.row, 10), "")
        for change in (dict(fired=True), dict(tried=True), dict(state="switching")):
            self.assertEqual(limits.automatic_action(self.chat, dict(self.row, **change), 10), "")

    def test_user_stop_and_disabling_automatic_wait(self):
        self.row.update(state="waiting", auto_wait=True)
        self.journal.put(self.chat, self.row)
        self.journal.set_automatic(False)
        self.assertIsNone(self.journal.waiting(self.chat))
        self.row.update(state="waiting", auto_wait=False)
        self.journal.set_automatic(False)
        self.assertIs(self.journal.waiting(self.chat), self.row)
        self.assertTrue(self.journal.stop(self.chat))
        self.assertTrue(limits.blocked(self.chat))
        self.assertIsNone(self.journal.waiting(self.chat))


class LimitChecks(unittest.TestCase):
    def start_patch(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def setUp(self):
        # Python 3.9 detaches TemporaryDirectory's finalizer before the first deletion.
        self.root = tempfile.mkdtemp()
        self.addCleanup(clean_folder, self.root)
        self.tid = uuid.uuid4().hex
        self.project = os.path.join(self.root, "project")
        os.mkdir(self.project)
        self.log = Path(self.root, "turns.jsonl")
        self.cfg = dict(RemoteEnabled=True, RemoteMaxMode="full")
        self.dirs = {"demo": self.project}
        self.start_patch(patch.dict(os.environ, LIMIT_CASE="hard", STANDIN_PROMPT_LOG=str(self.log),
                                    GIT_CEILING_DIRECTORIES=self.root, PYTHONUTF8="1"))
        self.start_patch(patch.object(agent, "read_config", return_value=self.cfg))
        self.start_patch(patch.object(agent, "find_tool", return_value=sys.executable))
        self.start_patch(patch.object(agent, "tool_tmpdir", return_value=(None, False)))
        real_run = agent.Chat.run
        launcher = str(Path(__file__).resolve().parents[1] / "tests/chat_standin.py")

        def run(chat, argv):
            real_run(chat, [sys.executable, "-B", launcher, chat.tool, *argv[1:]])
            self.addCleanup(cleanup, chat)

        def kill(chat):
            if chat.proc.poll() is None:
                chat.proc.terminate()
            chat.proc.wait(timeout=3)

        def cleanup(chat):
            kill(chat)
            chat.dispose()

        self.start_patch(patch.object(agent.Chat, "run", run))
        self.start_patch(patch.object(agent.Chat, "kill", kill))
        self.bot = agent.Agent(self.root, "")
        self.bot.handover_silence = .6
        self.ask_claude = self.start_patch(patch.object(self.bot.quotas, "ask_claude"))
        self.start_patch(patch.object(agent.Chat, "begin_close", kill))
        self.addCleanup(self.bot.peers.dispose_all)
        self.start_patch(patch.object(self.bot.projects, "all", return_value=self.dirs))
        self.start_patch(patch.object(self.bot.peers, "offer", return_value=None))
        self.reset = int(time.time()) + 60
        for tool, used in (("claude", 100), ("codex", 18)):
            self.bot.quotas.note(tool, [dict(name="five_hour", used=used, resets=self.reset)])
        self.assertFalse(self.op("start", tool="claude", dir="demo", form="chat", mode="edit"))
        self.old = self.bot.terminals[self.tid]

    def op(self, action, **values):
        key = uuid.uuid4().hex
        with self.bot.work:
            self.bot.execute(dict(values, action=action, id=key, terminal=self.tid, at=time.time()), self.cfg, self.dirs)
            return self.bot.completed[key]["error"]

    def wait(self, check):
        until = time.monotonic() + 8
        while not check() and time.monotonic() < until:
            time.sleep(.02)
        self.assertTrue(check())

    def pause(self, how="hard"):
        self.assertFalse(self.op("say", text="limit-test-" + how + " finish work sk-test-1234567890abcdef"))
        self.wait(lambda: self.old.outcome)
        self.wait(lambda: self.bot.limits.view(self.old).get("state") == "paused")
        return self.bot.limits.view(self.old)["run"]

    def switch(self, case):
        os.environ["LIMIT_CASE"] = case
        run = self.pause()
        self.assertFalse(self.op("limit", choice="switch", run=run, tool="codex"))
        self.wait(lambda: self.bot.limits.view(self.old).get("state") != "switching")
        return self.bot.terminals[self.tid]

    def test_thinking(self):
        chat = self.switch("thinking")
        self.assertIsNot(chat, self.old)
        self.assertEqual(chat.status, "busy")
        self.assertFalse(self.bot.marks.has("replaced", "codex", chat.session))
        self.wait(lambda: chat.outcome == "done")
        self.assertIn("接着处理", chat.said_last)

    def test_read_first(self):
        chat = self.switch("read-first")
        self.assertIsNot(chat, self.old)
        self.assertEqual(chat.status, "busy")
        self.wait(lambda: chat.outcome == "done")

    def test_ordinary_prose(self):
        chat = self.switch("prose")
        self.assertIsNot(chat, self.old)
        self.assertEqual(chat.status, "busy")
        self.wait(lambda: chat.outcome == "done")

    def test_approval_first(self):
        chat = self.switch("approve")
        self.assertEqual(chat.status, "confirm")
        self.assertIn("git diff", chat.asking)
        self.assertFalse(self.op("answer", ask=next(iter(chat.asks)), decision="allow"))
        self.wait(lambda: chat.outcome == "done")
        self.assertIn("接着处理", chat.said_last)

    def test_inactivity(self):
        self.assertIs(self.switch("silent"), self.old)
        self.assertIn("没有输出", self.bot.limits.view(self.old)["error"])
        self.assertFalse(self.op("say", text="继续"))

    def test_partial_notices(self):
        self.assertIs(self.switch("split"), self.old)
        session = json.loads(self.log.read_text("utf8").splitlines()[-1])["session"]
        self.assertTrue(self.bot.marks.has("replaced", "codex", session))

    def test_thought_limit(self):
        self.assertIs(self.switch("thought-limit"), self.old)

    def test_idle_clock(self):
        self.assertIsNot(self.switch("activity"), self.old)

    def test_stop(self):
        self.cancel_transfer("stop")
        self.assertEqual(self.bot.limits.view(self.old)["state"], "paused")
        self.assertFalse(self.op("say", text="继续"))

    def test_close(self):
        self.cancel_transfer("close")
        self.wait(lambda: self.old.closed)
        self.assertIsNone(self.bot.limits.get(self.old))

    def cancel_transfer(self, action):
        os.environ["LIMIT_CASE"] = "silent"
        self.assertFalse(self.op("limit", choice="switch", run=self.pause(), tool="codex"))
        self.wait(lambda: Path(self.project, "waiting").exists())
        self.assertFalse(self.op(action))
        self.wait(lambda: not self.bot.replacing and not self.bot.limits.folders)
        self.assertIs(self.bot.terminals[self.tid], self.old)

    def test_default_auto_wait_and_stop(self):
        self.bot.quotas.of = lambda tool: [dict(name="five_hour", used=100, resets=self.reset)] if tool == "claude" else []
        self.pause()
        with self.bot.work:
            self.bot.recover_limits(self.cfg, self.dirs, time.time())
        self.assertTrue(self.bot.limits.waiting(self.old)["auto_wait"])
        self.assertFalse(self.op("stop"))
        self.pump(1)
        self.assertEqual(self.old.request_number, 1)

    def test_default_auto_wait_resumes_once(self):
        self.bot.quotas.of = lambda tool: [dict(name="five_hour", used=100, resets=self.reset)] if tool == "claude" else []
        self.pause()
        with self.bot.work:
            self.bot.recover_limits(self.cfg, self.dirs, time.time())
        self.pump(1)
        self.pump(2)
        self.assertEqual(self.old.request_number, 2)
        self.assertTrue(self.old.auto_hop)

    def test_refresh(self):
        self.bot.limits.set_automatic(False)
        self.bot.quotas.note("claude", [dict(name="five_hour", used=95, resets=self.reset)])
        self.pause()
        self.wait(lambda: self.ask_claude.called)
        self.assertEqual(self.bot.limits.view(self.old)["resets"], 0)
        self.bot.quotas.note("claude", [dict(name="five_hour", used=100, resets=self.reset)])
        self.bot.quotas.note("codex", [dict(name="five_hour", used=30, resets=self.reset)])
        with self.bot.work:
            for _ in range(2):
                self.bot.recover_limits(self.cfg, self.dirs, time.time())
        row = self.bot.limits.view(self.old)
        self.assertEqual((row["resets"], row["remaining"]), (self.reset, 70))
        self.ask_claude.assert_called_once()

    def test_codex_refresh(self):
        self.bot.next_codex_ask = self.reset
        chat = self.switch("auto-second")
        self.wait(lambda: self.bot.limits.view(chat).get("resets", 0) > self.reset)
        self.assertEqual(chat.tool, "codex")
        self.assertEqual(self.bot.limits.view(chat)["state"], "paused")

    def test_save_failure(self):
        with tempfile.TemporaryDirectory() as data:
            journal = agent.limits.Journal(data)
            for point in ("json.dump", "os.replace"):
                with patch(point, side_effect=OSError), self.assertRaises(OSError):
                    journal.save()
                self.assertEqual(os.listdir(data), [])

    def test_soft_switch(self):
        run = self.pause("soft")
        self.assertEqual(self.bot.limits.view(self.old)["remaining"], 82)
        self.assertFalse(self.op("limit", choice="switch", run=run, tool="codex"))
        self.assertTrue(self.op("limit", choice="switch", run=run, tool="codex"))
        self.wait(lambda: self.bot.terminals[self.tid] is not self.old)
        self.assertEqual(self.bot.terminals[self.tid].mode, "edit")
        prompt = json.loads(self.log.read_text("utf8").splitlines()[-1])["text"]
        self.assertTrue(agent.is_handover_message(prompt))
        self.assertIn("git diff", prompt)
        self.assertIn("未创建", prompt)
        self.assertNotIn("1234567890abcdef", prompt)

    def test_second_limit_returns(self):
        os.environ["LIMIT_CASE"] = "second"
        run = self.pause()
        self.assertFalse(self.op("limit", choice="switch", run=run, tool="codex"))
        self.wait(lambda: self.bot.limits.view(self.old).get("state") == "failed")
        self.assertIs(self.bot.terminals[self.tid], self.old)
        self.assertFalse(self.op("say", text="继续"))
        self.wait(lambda: self.old.outcome == "done")
        self.assertFalse(self.bot.limits.view(self.old))

    def test_wait_once(self):
        run = self.pause()
        self.assertFalse(self.op("limit", choice="wait", run=run))
        journal = type(self.bot.limits)(self.root)
        self.assertEqual(journal.view(self.old)["state"], "waiting")
        with self.bot.work:
            for _ in range(2):
                self.bot.recover_limits(self.cfg, self.dirs, self.reset)
        self.wait(lambda: self.old.outcome == "done")
        self.assertEqual(sum(json.loads(r)["text"] == "继续" for r in self.log.read_text("utf8").splitlines()), 1)

    def arm(self):
        self.assertFalse(self.op("limit", choice="wait", run=self.pause()))

    def pump(self, delay=0):
        with self.bot.work:
            self.bot.recover_limits(self.cfg, self.dirs, self.reset + delay)

    def test_wait_until_free(self):
        self.arm()
        self.bot.limits.folders.add(self.project)
        self.pump()
        self.bot.limits.folders.clear()
        self.old.status = 'busy'
        self.pump(1)
        saved = agent.limits.Journal(self.root).view(self.old)
        self.assertEqual((saved["state"], saved["resets"]), ("waiting", self.reset))
        self.old.status = 'idle'
        self.pump(2)
        self.pump(3)
        self.wait(lambda: self.old.outcome == 'done')
        self.assertEqual(self.old.request_number, 2)

    def test_wait_after_failed_transfer(self):
        self.assertIs(self.switch("second"), self.old)
        row = self.bot.limits.get(self.old)
        self.assertFalse(self.op("limit", choice="wait", run=row["run"]))
        self.assertEqual((row["target"], row["error"]), ("", ""))
        with patch.object(self.old, "say", side_effect=agent.OpError("failed")) as send:
            self.pump()
            self.pump(1)
        send.assert_called_once()
        self.assertEqual((row["state"], row["target"]), ("failed", ""))
        self.assertTrue(agent.limits.Journal(self.root).get(self.old)["fired"])

    def test_wait_cancelled(self):
        self.arm()
        self.bot.policy.change("claude", "off")
        self.pump()
        row = self.bot.limits.get(self.old)
        self.assertEqual(row["state"], "failed")
        self.assertTrue(row["error"])

    def test_idle_before_handshake(self):
        self.arm()
        self.old.opened.clear()
        self.pump()
        self.assertEqual(self.old.request_number, 1)
        self.assertEqual(self.bot.limits.view(self.old)["state"], "waiting")
        self.old.opened.set()
        self.pump(1)
        self.assertEqual(self.old.request_number, 2)

    def test_wait_expired_while_busy(self):
        self.arm()
        self.old.status = "busy"
        self.pump(agent.limits.DAY + 1)
        self.assertIn("24", self.bot.limits.get(self.old)["error"])

    def test_wait_changed_session(self):
        self.arm()
        row = self.bot.limits.get(self.old)
        self.old.session, self.old.status = "", "starting"
        self.pump()
        self.assertEqual(row["state"], "waiting")
        self.old.session, self.old.status = str(uuid.uuid4()), "idle"
        self.pump(1)
        self.assertEqual(row["state"], "failed")
        self.assertTrue(row["error"])

    def test_wait_in_worktree(self):
        self.old.dir = os.path.join(self.bot.worktrees.root_dir, "independent")
        os.makedirs(self.old.dir)
        self.arm()
        self.pump()
        self.assertEqual(self.old.request_number, 2)

    def test_switch_in_worktree(self):
        self.old.dir = os.path.join(self.bot.worktrees.root_dir, "independent")
        os.makedirs(self.old.dir)
        chat = self.switch("hard")
        self.assertIsNot(chat, self.old)
        self.assertEqual(chat.dir, self.old.dir)

    def test_handoff_note(self):
        chat = self.switch("hard")
        self.assertEqual(json.loads(chat.pending[0])["text"], "已交给 Codex")

    def test_resume_with_first_text(self):
        self.arm()
        self.bot.terminals.pop(self.tid).kill()
        self.tid = uuid.uuid4().hex
        with patch.object(self.bot, 'known_now', return_value=dict(live=False)), \
                patch.object(self.bot.sessions, 'line_messages', return_value=([], False)):
            self.assertFalse(self.op("start", tool="claude", dir="demo", form="chat",
                                     session=self.old.session, text="只处理新的要求"))
        self.assertIsNone(self.bot.limits.get(self.bot.terminals[self.tid]))

    def test_child_legacy_handoff(self):
        self.pause()
        self.bot.limits.clear(self.old)
        self.tid = uuid.uuid4().hex
        with patch.object(self.bot, 'task_of', return_value='task'), \
                patch.object(self.bot.sessions, 'line_messages', return_value=([], False)):
            self.assertFalse(self.op("start", tool="codex", dir="demo", form="chat", text="check",
                                     from_tool="claude", **{"from": self.old.session}))
        self.assertIn(self.tid, self.bot.terminals)

    def test_auto(self):
        self.assertFalse(self.op("settings_change", name="limit_auto", value=True))
        self.pause()
        with self.bot.work:
            self.bot.recover_limits(self.cfg, self.dirs, time.time())
        self.wait(lambda: self.bot.terminals[self.tid].tool == "codex")

    def test_team_not_individual(self):
        with patch.object(self.bot.teams, "team_of", return_value="team"), patch.object(self.bot.teams, "turned") as called:
            self.assertFalse(self.op("say", text="limit-test-hard"))
            self.wait(lambda: called.called)
            self.assertFalse(self.bot.limits.view(self.old))

    def test_rate_limit(self):
        self.assertFalse(self.op("say", text="limit-test-rate-only"))
        self.wait(lambda: self.old.outcome)
        time.sleep(.25)
        self.assertFalse(self.bot.limits.view(self.old))


class CheckpointTests(unittest.TestCase):
    def test_prune_only_owned_refs(self):
        with tempfile.TemporaryDirectory() as tmp:
            def git(*args, commands=None):
                return subprocess.check_output(["git", "-C", tmp, *args], input=commands, text=True).strip()

            git("init", "-q")
            git("-c", "core.hooksPath=" + os.devnull, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "commit", "--allow-empty", "--no-gpg-sign", "-qm", "initial")
            Path(tmp, "pending.txt").write_text("pending edit", encoding="utf-8")
            root = "refs/remote-ai/checkpoints/"
            refs = [root + "limit-%032x" % i for i in range(26)]
            other = [root + "manual", root + "auto-1", root + "limit-foreign"]
            head = git("rev-parse", "HEAD")
            for ref in refs + other:
                subprocess.run(["git", "-C", tmp, "update-ref", ref, head], check=True)
            result = limits.snapshot(tmp)
            self.assertIn("pending.txt", result)
            newest = result.split()[1]
            self.assertEqual(git("show", newest + ":pending.txt"), "pending edit")
            self.assertEqual(set(git("for-each-ref", "--format=%(refname)", root).splitlines()),
                             set(refs[2:] + other + [newest]))
            self.assertFalse(git("diff", "--cached", "--name-only"))


class FolderCleanupChecks(unittest.TestCase):
    def test_a_transient_writer_does_not_fail_teardown(self):
        with tempfile.TemporaryDirectory() as parent:
            root = Path(tempfile.mkdtemp(dir=parent))
            rmdir = os.rmdir

            def late_write(path, **kwargs):
                if remove.call_count == 1:
                    (root / "late").touch()
                return rmdir(path, **kwargs)

            with patch("os.rmdir", side_effect=late_write) as remove:
                clean_folder(root)
            self.assertEqual(remove.call_count, 2)
            self.assertFalse(root.exists())

    def test_a_persistent_error_is_not_swallowed(self):
        error = OSError(errno.ENOTEMPTY, "Directory not empty")
        with patch("shutil.rmtree", side_effect=error) as remove, patch("time.sleep") as sleep:
            with self.assertRaises(OSError) as caught:
                clean_folder("busy")
        self.assertIs(caught.exception, error)
        self.assertEqual(remove.call_count, 25)
        self.assertEqual(sleep.call_count, 24)

    def test_other_errors_fail_immediately(self):
        with patch("shutil.rmtree", side_effect=PermissionError) as remove, patch("time.sleep") as sleep:
            with self.assertRaises(PermissionError):
                clean_folder("denied")
        remove.assert_called_once_with("denied")
        sleep.assert_not_called()
