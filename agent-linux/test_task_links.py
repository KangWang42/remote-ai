import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import uuid

import agent


class TaskHistory(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        env = patch.dict(os.environ, CLAUDE_CONFIG_DIR=self.home)
        env.start()
        self.addCleanup(env.stop)
        self.folder = Path(self.home, "projects", re.sub("[^a-zA-Z0-9]", "-", self.home))
        self.folder.mkdir(parents=True)

    def write(self, text, *extra):
        path = self.folder / (str(uuid.uuid4()) + '.jsonl')
        lines = [dict(type="user", message=dict(role="user", content=text)), *extra]
        path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in lines), 'utf8')
        return path

    def test_first_request(self):
        self.assertEqual(agent.claude_title(self.write("初始要求", dict(lastPrompt="【子任务结果】交回"))), "初始要求")
        self.assertEqual(agent.claude_title(self.write("初始要求", dict(customTitle="用户改名"), dict(aiTitle="自动标题"))), "用户改名")

    def test_main_budget(self):
        store = agent.Sessions()
        for i in range(15):
            self.write("主对话 %d" % i)
        for i in range(25):
            self.write("【子任务】Codex 在另一段对话里把这项工作派给你。你看不到那段对话，下面就是全部要求：\n\n检查 %d" % i)
        self.write("【只读请教】同一项目里的另一位 AI（Codex）向你请教以下问题。")
        with patch.object(store, '_claude_open', return_value={}):
            found = store._claude({'demo': self.home}, [], {})
        self.assertEqual(sum(s['title'].startswith('主对话') for s in found), 15)
        self.assertEqual(sum('child' in s for s in found), 25)
        self.assertEqual(len(found), 40)

    def test_finished_exec_in_own_folder(self):
        sid = str(uuid.uuid4())
        owner = self.write('启动后台检查',
            dict(type='assistant', timestamp='2026-12-28T09:23:25Z', message=dict(content=[
                dict(type='tool_use', name='Bash', id='start', input=dict(command='codex exec "检查"'))])),
            dict(type='user', timestamp='2026-12-28T09:23:55Z', message=dict(content=[
                dict(type='tool_result', tool_use_id='start', content='session id: ' + sid)])))
        path = Path(self.home, 'sessions', 'rollout-' + sid + '.jsonl')
        path.parent.mkdir()
        rows = [dict(type='session_meta', timestamp='2026-12-28T09:23:30Z', payload=dict(
                    id=sid, cwd='/home/test/garden', source='exec', originator='codex_exec')),
                dict(type='response_item', payload=dict(type='message', role='assistant',
                     content=[dict(type='output_text', text='检查通过')])),
                dict(type='event_msg', timestamp='2026-12-28T09:24:00Z', payload=dict(type='task_complete'))]
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows), 'utf8')
        store = agent.Sessions(links=agent.TaskLinks(self.home))
        with patch.dict(os.environ, CODEX_HOME=self.home), patch.object(store, '_codex_open', return_value={}):
            store.links.inspect('claude', owner.stem, '启动后台检查', owner, owner.stat())
            self.assertFalse(store._codex({}, [], {}))
            store.links.backfill(lambda: None)
            store.links.worker.join(3)
            store.found = store._codex({}, [], {})
            child, = store.found
            self.assertEqual((child['title'], child['child']['state'], child['dir']), ('garden', 'completed', ''))
            self.assertIn('检查通过', str(store.read(sid, 'codex', '', {})['messages']))

    def test_ownership(self):
        from types import SimpleNamespace
        owner = self.write('主对话', dict(type='assistant',message=dict(content=[dict(type='tool_use',name='delegate_task',id='act',input=dict(task='核对'))])),
                           dict(type='user',message=dict(content=[dict(type='tool_result',tool_use_id='act',content='已派出子任务 abcd1234（Claude Code · 核对）。')])))
        path = self.write('【子任务】Codex 在另一段对话里把这项工作派给你。下面就是全部要求：\n\n核对', dict(type='assistant', message=dict(content='结果一致。')))
        history = agent.Handovers(self.home)
        links = agent.TaskLinks(self.home, history)
        links.inspect('claude', 'owner', agent.opening(owner), owner, owner.stat())
        links.inspect('claude', 'worker', agent.opening(path), path, path.stat())
        self.assertTrue(links.of('claude', 'worker'))
        links.backfill(lambda: None)
        links.worker.join(3)
        link = agent.TaskLinks(self.home, history).of('claude', 'worker')
        self.assertEqual((link['parent_session'], link['task_id'], link.get('said')), ('owner','abcd1234','结果一致。'))
        links.inspect('claude','other',agent.opening(owner),owner,owner.stat())
        links.backfill(lambda: None)
        links.worker.join(3)
        self.assertFalse(links.of('claude','worker')['parent_session'])
        task = SimpleNamespace(id='t',tool='claude',session='worker')
        links.card('parent',dict(terminal='t',task_id='abcdef01',state='running',title='核对'))
        links.bind(task, {'parent':SimpleNamespace(tool='claude', session='owner')})
        links.card('parent',dict(terminal='t',task_id='abcdef01',state='completed',title='核对',said='已核对'))
        links.bind(task,{})
        history.add('codex','next','claude','owner','【子任务结果】测试')
        self.assertFalse(history.title('codex','next'))
        link = agent.TaskLinks(self.home,history).of('claude','worker')
        self.assertEqual((link['parent_session'], link['state'], link['said']),('next','completed','已核对'))
        links.path.write_text('{','utf8')
        self.assertIsNone(agent.TaskLinks(self.home).of('claude','worker'))

    def test_eviction_and_corruption(self):
        path = Path(self.home, 'task-links.json')
        path.write_text(json.dumps({'agy:test':dict(at=0,child=dict(title=None,said=None,task_id='abcd1234'))}))
        link = agent.TaskLinks(self.home).of('agy','test')
        self.assertEqual((link['title'],link['said']),('子任务',''))
        for bad in (None, [], 123):
            path.write_text(json.dumps({'agy:test':dict(at=0,recorded=True,child=bad)}))
            self.assertFalse(agent.TaskLinks(self.home).of('agy','test'))
            self.assertEqual(path.read_bytes(), Path(str(path)+'.bad').read_bytes())
        links = agent.TaskLinks(self.home)
        prompt = '【子任务】Codex 在另一段对话里把这项工作派给你。下面就是全部要求：核对'
        for i in range(2001):
            links.inspect('claude',str(i),prompt)
        links._save()
        self.assertTrue(links.of('claude','0'))
        links = agent.TaskLinks(self.home)
        self.assertEqual(len(links.entries),2000)
        self.assertIsNone(links.of('claude','0'))
        self.assertTrue(links.inspect('claude','0',prompt))

    def test_complete_lines(self):
        path = self.write('主对话')
        call = json.dumps(dict(type='assistant',message=dict(content=[dict(type='tool_use',name='delegate_task',input=dict(task='核对'))]))) + '\n'
        def scan():
            links = agent.TaskLinks(self.home)
            links.inspect('claude','owner','主对话',path,path.stat())
            links.backfill(lambda:None)
            links.worker.join(3)
            return links.entries['claude:owner']['calls']
        with path.open('a',encoding='utf8') as out:
            out.write(call[:20])
        self.assertFalse(scan())
        with path.open('a',encoding='utf8') as out:
            out.write(call[20:])
        self.assertTrue(scan())
        path.write_bytes(b'x'*900+b'\n')
        self.assertFalse(scan())

    def test_incremental(self):
        path = self.folder / 'large.jsonl'
        path.write_bytes((b'a'*1023 + b'\n')*20480)
        links = agent.TaskLinks(self.home)
        def inspect():
            links.inspect('claude', 'owner', '检查', path, path.stat())
            links.backfill(lambda: None)
            links.worker.join(3)
        inspect()
        initial = links.read_bytes
        self.assertGreaterEqual(initial, 20 << 20)
        with path.open('ab') as out:
            out.write(b'{}\n')
        inspect()
        self.assertEqual(links.read_bytes, initial)
        for i in range(8):
            with path.open('ab') as out:
                out.write(b'b'*4095 + b'\n')
            links = agent.TaskLinks(self.home)
            inspect()
            self.assertLess(links.read_bytes, 8192)
        print('20 MiB scan:', initial, 'bytes; last 4 KiB append:',links.read_bytes, 'bytes')
        stamp = links.path.stat().st_mtime_ns
        inspect()
        self.assertEqual(links.path.stat().st_mtime_ns,stamp)
        links.path.write_text('{',encoding='utf8')
        agent.TaskLinks(self.home)
        self.assertEqual(Path(str(links.path)+'.bad').read_text('utf8'),'{')
