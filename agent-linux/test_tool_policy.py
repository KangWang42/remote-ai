import json
import os
import time
import threading
import sys
import tempfile
import unittest
from unittest.mock import patch

import agent
import crew
import tool_policy


class ToolPolicyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        with patch.object(agent, 'find_tool', return_value=sys.executable):
            self.bot = agent.Agent(self.folder, '')
        self.addCleanup(self.bot.peers.dispose_all)
        self.policy = self.bot.policy

    def test_agy_quota_display_only(self):
        bot = self.bot
        bot.server, bot.token, bot.paired = 'http://127.0.0.1', 'fake', True
        with patch.object(agent, 'read_config', return_value={'Server': bot.server, 'RemoteEnabled': True}), \
                patch.object(bot.http, 'post', return_value=(200, b'{}')), \
                patch.object(agent, 'find_tool', return_value=sys.executable), \
                patch.object(bot.quotas, 'ask_agy') as ask:
            called = threading.Event()
            ask.side_effect = lambda _: called.set()
            bot.report()
            self.assertTrue(called.wait(2))
            bot.report()
            ask.assert_called_once_with(sys.executable)
            self.assertTrue(598 < bot.next_agy_ask - time.time() <= 600)
            self.assertNotIn('agy', bot.chat_tools_available())

    def test_report_and_automatic_scope(self):
        bot = self.bot
        bot.server, bot.token, bot.paired = 'http://127.0.0.1', 'fake', True
        with patch.object(agent, 'read_config', return_value={'Server': bot.server}), \
                patch.object(bot.http, 'post', return_value=(200, b'{}')) as post:
            bot.report()
        info = post.call_args.args[1]['info']
        self.assertEqual(info['tools'], list(agent.CHAIN_TOOLS) + ['shell'])
        self.assertEqual(set(info['tool_policy']), set(agent.CHAIN_TOOLS))
        self.assertEqual(bot.chat_tools_available(), list(agent.CHAIN_TOOLS))
        self.assertEqual(bot.crew_of('ordinary'), ['claude', 'codex'])
        self.policy.change('pi', 'off')
        self.assertNotIn('pi', bot.chat_tools_available())

    def test_terminal_only_tools_cannot_receive_ordinary_delegations(self):
        for name in ('opencode', 'pi'):
            self.policy.change(name, 'auto')
        self.assertEqual(self.bot.crew_of('ordinary'), ['claude', 'codex'])
        self.policy.change('codex', 'off')
        self.policy.observe('claude', 'failed', 'login required')
        self.assertEqual(self.bot.crew_of('ordinary'), [])

    def test_failed_policy_write_cleans_temporary_file(self):
        self.policy.change('pi', 'auto')
        files = set(os.listdir(self.folder))
        for target in ('json.dump', 'os.replace'):
            with self.subTest(target=target), patch(target, side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    self.policy.change('pi', 'off')
                self.assertEqual(set(os.listdir(self.folder)), files)
                self.assertEqual(self.policy.mode('pi'), 'auto')
                self.assertEqual(tool_policy.Policy(self.folder, self.policy.find).mode('pi'), 'auto')

    def test_chat_observes_login_and_success(self):
        with patch.object(agent.ClaudeChat, 'start'):
            chat = self.bot.open_peer_chat('claude', sys.executable, self.folder)
        chat.turn_ended('failed', 'login required')
        self.assertEqual(self.policy.state('claude'), 'signed_out')
        self.assertFalse(self.policy.allows('claude', True))
        self.assertEqual(self.policy.require('claude'), sys.executable)
        chat.turn_ended('done')
        self.assertTrue(self.policy.allows('claude', True))

    def test_user_roster(self):
        rows = [{'role': 'leader', 'tool': 'claude'}, {'role': 'member-1', 'tool': 'opencode'}]
        self.assertEqual(self.bot.teams.read_roster(rows)[1]['tool'], 'opencode')
        with open(self.bot.teams.file, 'w', encoding='utf-8') as stream:
            json.dump([dict(id='a' * 24, mode='lead', state='paused', tools=['claude', 'opencode'],
                            members={'leader': 'lead'}, roster=rows)], stream)
        self.bot.teams.load()
        team = self.bot.teams.items[0]
        self.assertIn('OpenCode', self.bot.teams.leader_first(team))
        self.assertEqual(self.bot.crew_of('lead'), ['opencode'])
        task = dict(parent='lead', tried=[], kind='build', parent_tool='claude')
        self.assertEqual(self.bot.delegations._pick(task), 'opencode')
        self.policy.change('codex', 'off')
        self.assertIsNone(self.bot.teams.fallback_tool(team, 'claude'))
        self.policy.change('opencode', 'off')
        self.assertEqual(self.bot.crew_of('lead'), [])
        self.assertNotIn('OpenCode', self.bot.teams.leader_first(team))

    def test_settings_without_terminal(self):
        cfg = {'RemoteEnabled': True}
        change = dict(id='c' * 32, at=time.time(), action='settings_change', name='tool_opencode', value='off')
        self.bot.execute(change, cfg, {})
        read = dict(id='d' * 32, at=time.time(), action='settings_read')
        self.bot.execute(read, cfg, {})
        for op in (change, read):
            receipt = self.bot.completed[op['id']]
            self.assertEqual(receipt['result']['tool_policy']['opencode']['mode'], 'off')
        self.assertNotIn('opencode', self.bot.chat_tools_available())

    def test_broken_shim_and_no_candidates(self):
        launcher = os.path.join(self.folder, 'shim.cmd')
        with open(launcher, 'w', encoding='utf-8') as stream:
            stream.write(r'"%dp0%\node_modules\sample\bin.js"')
        os.chmod(launcher, 0o755)
        self.assertFalse(tool_policy.installed(launcher))
        self.policy.change('claude', 'off')
        self.policy.observe('codex', 'failed', 'not logged in')
        self.assertEqual(self.bot.crew_of('ordinary'), [])
        with patch.object(self.bot.delegations.hands, 'begin') as begin:
            answer = self.bot.delegations.start('ordinary', 'claude', {'task': 'test'})
            self.assertFalse(answer['ok'])
            self.assertIn('自己完成', answer['error'])
            begin.assert_not_called()

    def test_invalid_modes(self):
        for text in ('[1]', '{', 'null', '{"codex":[], "other":"auto", "pi":"manual"}'):
            with self.subTest(text=text):
                with open(self.policy.path, 'w', encoding='utf-8') as stream:
                    stream.write(text)
                policy = tool_policy.Policy(self.folder, lambda tool: sys.executable)
                self.assertEqual(policy.mode('codex'), 'auto')
                self.assertNotIn('other', policy.modes)

    def test_unknown_and_threshold(self):
        self.assertEqual(crew.pick('build', '', ['codex', 'claude'], {'codex': None, 'claude': 85}.get, lambda _: 0), 'claude')
        self.assertTrue(self.bot.teams.is_exhausted([{'used': 99.5}]))
        self.assertFalse(self.bot.teams.is_exhausted([{'used': 99.4}]))
        self.assertFalse(self.bot.teams.is_exhausted([{'used': 100, 'resets': 1}]))
