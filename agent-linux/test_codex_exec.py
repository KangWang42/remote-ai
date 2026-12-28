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
