"""Portable tests for shell-launched worker discovery."""
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from task_links import TaskLinks


class ExecLinks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.a, self.b = str(uuid.uuid4()), str(uuid.uuid4())
        self.owner = self.home / 'owner'
        self.call = dict(type='assistant', timestamp='2026-12-28T09:23:25Z', message=dict(content=[
            dict(type='tool_use', name='Bash', id='run', input=dict(command='launch(){ ( codex exec -C "$d" & ); }'))]))
        self.result = dict(type='user', timestamp='2026-12-28T09:23:55Z', message=dict(content=[
            dict(type='tool_result', tool_use_id='run', content='session id: ' + self.a + '\n' +
                 json.dumps(dict(type='thread.started', thread_id=self.b)))]))

    def append(self, path, *rows):
        with path.open('a', encoding='utf8') as out:
            for row in rows:
                out.write(json.dumps(row) + '\n')

    def worker(self, session, name, source='exec'):
        self.append(self.home / session, dict(type='session_meta', timestamp='2026-12-28T09:23:32Z', payload=dict(
            id=session, source=source, originator='codex_exec', cwd='/work/' + name, timestamp='2026-12-28T09:23:29Z')))

    def scan(self, *parents):
        index = TaskLinks(self.home)
        for name in (*parents, self.a, self.b):
            path = self.home / name
            index.inspect('claude' if name in parents else 'codex', name, 'test', path, path.stat())
        index.backfill(lambda: None)
        index.worker.join(5)
        self.assertFalse(index.worker.is_alive())
        return TaskLinks(self.home)

    def test_parallel(self):
        self.worker(self.a, 'garden')
        self.worker(self.b, 'mail')
        self.append(self.owner, self.call)
        self.assertIsNone(self.scan('owner').of('codex', self.a))
        self.append(self.owner, self.result)
        self.append(self.home / self.b, dict(type='response_item', payload=dict(role='assistant', content='已完成检查')),
                    dict(type='event_msg', timestamp='2026-12-28T09:24:00Z', payload=dict(type='task_complete')))
        index = self.scan('owner')
        self.assertEqual(index.of('codex', self.a, True)['state'], 'running')
        self.assertEqual(index.of('codex', self.a)['state'], 'history')
        child = index.of('codex', self.b)
        self.assertEqual((child['parent_session'], child['title'], child['state'], child['said']),
                         ('owner', 'mail', 'completed', '已完成检查'))
        self.assertEqual(child['ended'] - child['started'], 31000)
        self.append(self.home / 'duplicate', self.call, self.result)
        self.assertIsNone(self.scan('owner', 'duplicate').of('codex', self.a))

    def test_no_guess(self):
        self.worker(self.a, 'garden', 'cli')
        self.worker(self.b, 'mail')
        self.append(self.owner, dict(self.call, timestamp='2026-12-28T09:23:30Z'), self.result)
        self.assertIsNone(self.scan('owner').of('codex', self.b))
        self.append(self.owner, self.call, self.result)
        self.assertIsNone(self.scan('owner').of('codex', self.a))

    def test_redirects(self):
        command = 'for t in A B; do (codex exec -C "/work/test" "执行 TASK_$t.md" < /dev/null > codex_$t.log 2>&1 &) ; done'
        self.call['message']['content'][0]['input']['command'] = command
        self.result['message']['content'][0]['content'] = ''
        self.worker(self.a, 'test')
        self.worker(self.b, 'test')
        self.append(self.owner, self.call)
        self.assertIsNone(self.scan('owner').of('codex', self.a))
        self.append(self.owner, self.result)
        self.assertIsNone(self.scan('owner').of('codex', self.b))
        for session, task in [(self.a, 'A'), (self.b, 'B')]:
            self.append(self.home / session, dict(type='response_item', payload=dict(role='user', content=[
                dict(type='input_text', text=f'执行 TASK_{task}.md')])))
        index = self.scan('owner')
        for session, task in [(self.a, 'A'), (self.b, 'B')]:
            child = index.of('codex', session, True)
            self.assertEqual((child['title'], child['parent_session']), (f'TASK_{task}.md', 'owner'))
            self.assertNotIn('signature', child)
        self.assertNotIn('codex_$t.log', (self.home / 'task-links.json').read_text('utf8'))
        self.append(self.home / 'duplicate', self.call, self.result)
        self.assertIsNone(self.scan('owner', 'duplicate').of('codex', self.a))

    def test_resume_preserves_launch(self):
        self.worker(self.a, 'garden')
        self.worker(self.b, 'mail')
        self.append(self.owner, self.call, self.result, dict(self.call, timestamp='2026-12-28T09:23:39Z'), self.result)
        self.assertEqual(self.scan('owner').of('codex', self.a)['parent_session'], 'owner')

    def test_same_request_cannot_identify_two_workers(self):
        self.call['message']['content'][0]['input']['command'] = 'codex exec -C /work/test "verify" > out.log'
        self.result['message']['content'][0]['content'] = ''
        self.append(self.owner, self.call, self.result)
        for session in [self.a, self.b]:
            self.worker(session, 'test')
            self.append(self.home / session, dict(type='response_item', payload=dict(role='user', content='verify')))
        index = self.scan('owner')
        self.assertIsNone(index.of('codex', self.a))
        self.assertIsNone(index.of('codex', self.b))
