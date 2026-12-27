"""Durable links between delegated conversations, independent of the processes running them."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time


def internal(text):
    return isinstance(text, str) and text.lstrip().startswith(('【子任务结果】', '【子任务提问】', '【派工方补充】', '【用户补充】', '【只读请教】'))


def first_request(rows, strip):
    for row in rows:
        if row.get('isSidechain') or row.get('isMeta'):
            continue
        message = row.get('message') if row.get('type') == 'user' else row.get('payload')
        if row.get('operation') == 'enqueue':
            parts = row.get('content')
        elif isinstance(message, dict) and message.get('role') == 'user':
            parts = message.get('content')
        else:
            continue
        for part in parts if isinstance(parts, list) else [parts]:
            text = strip(part.get('text') if isinstance(part, dict) else part).strip()
            if text.startswith('【只读请教】同一项目里的另一位 AI（'):
                return text
            if text and not internal(text) and not text.startswith(('# AGENTS.md', '<')):
                return text
    return ''


def digest(text):
    return hashlib.sha256(text.strip().replace('\r\n', '\n').encode('utf8', 'replace')).hexdigest()


def assignment(text):
    if not re.match(r'^【子任务】[^\r\n]{1,64} 在另一段对话里把这项工作派给你。', text):
        return ''
    task = text.partition('要求：')[2].strip()
    return re.split(r'\r?\n\r?\n(?=## 前置工作的结果|你负责的文件：|## 同一文件夹|只做检查和建议|你在这个项目的独立|请自己完成，不要再派出)', task)[0].strip() or '子任务'


def collect(row, found, waiting, receipts):
    if row.get('type') in ('assistant', 'user'):
        blocks = row['message']['content']
    elif row.get('type') == 'response_item':
        blocks = [row['payload']]
    else:
        return
    if not isinstance(blocks, list):
        return
    for block in blocks:
        if block.get('type') in ('tool_result', 'function_call_output'):
            key = block.get('tool_use_id') or block.get('call_id')
            match = re.search(r'(?:已派出子任务|子任务已排队) ([a-f0-9]{8})（', str(block.get('content') or block.get('output')))
            if match and key in waiting:
                receipts[waiting.pop(key)] = match[1]
        elif block.get('type') in ('tool_use', 'function_call') and block.get('name', '').endswith('delegate_task'):
            args = block.get('input') or json.loads(block['arguments'])
            if isinstance(args.get('task'), str):
                task = digest(args['task'])
                found.add(task)
                key = block.get('id') if block.get('type') == 'tool_use' else block.get('call_id')
                if isinstance(key, str):
                    waiting[key] = task


def last_reply(row):
    message = row.get('message') or row.get('payload')
    if not isinstance(message, dict) or (row.get('type') != 'assistant' and message.get('role') != 'assistant'):
        return ''
    text = message.get('content', '')
    if isinstance(text, list):
        text = ' '.join(p['text'] for p in text if isinstance(p,dict) and isinstance(p.get('text'),str))
    return ' '.join(text.split())[:200] if isinstance(text,str) else ''


def valid(row):
    if not isinstance(row, dict) or type(row.get('at')) is not int:
        return False
    if not isinstance(row.get('calls', []), list) or not all(isinstance(h, str) for h in row.get('calls', [])):
        return False
    if not isinstance(row.get('request', ''), str) or type(row.get('offset', 0)) is not int or row.get('offset',0) < 0:
        return False
    for key in ('waiting', 'receipts'):
        values = row.get(key, {})
        if not isinstance(values, dict) or not all(isinstance(v, str) for v in values.values()):
            return False
    link = row.get('child')
    if link is None:
        return not row.get('request') and not row.get('recorded')
    if not isinstance(link,dict) or not isinstance(link.get('task_id'), str):
        return False
    for field in ('title','said','parent_tool','parent_session','state'):
        if link.get(field) is None:
            link[field] = {'title':'子任务','state':'history'}.get(field, '')
        if not isinstance(link[field],str):
            return False
    return True


class TaskLinks:
    def __init__(self, folder=None, chains=None):
        self.path = Path(folder, 'task-links.json') if folder else None
        self.chains = chains
        self.lock = threading.Lock()
        self.entries, self.pending, self.cards = {}, {}, {}
        self.worker = None
        self.checked = {}
        self.read_bytes = 0
        self.last_saved = 0
        if self.path:
            try:
                if self.path.stat().st_size > 16 << 20:
                    raise ValueError()
                data = json.loads(self.path.read_text('utf8'))
                for key, row in data.items():
                    if len(self.entries) >= 2000:
                        break
                    if ':' not in key or not valid(row):
                        raise ValueError()
                    link = row.get('child') or {}
                    if link.get('state') in ('queued', 'running', 'waiting'):
                        link['state'] = 'interrupted'
                    self.entries[key] = row
            except OSError:
                pass
            except (ValueError, AttributeError, RecursionError):
                self.entries.clear()
                try:
                    shutil.copyfile(self.path, str(self.path) + '.bad')
                except OSError:
                    pass

    def _save(self):
        if not self.path:
            return
        # Entries in the current snapshot must survive eviction from the disk index.
        saved = self.entries
        if len(saved) > 2000:
            saved = dict(sorted(saved.items(), key=lambda p: p[1]['at'], reverse=True)[:2000])
        tmp = None
        try:
            with tempfile.NamedTemporaryFile('w', dir=self.path.parent, delete=False, encoding='utf8') as out:
                tmp = out.name
                json.dump(saved, out, ensure_ascii=False)
            os.replace(tmp, self.path)
            self.last_saved = time.monotonic()
        except OSError:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def card(self, parent, card):
        if card.get('terminal') and card.get('task_id') and card.get('kind') != 'consult':
            with self.lock:
                self.cards[card['terminal']] = (parent, card.copy())

    def bind(self, child, terminals):
        with self.lock:
            if not child.session or child.id not in self.cards:
                return
            giver, card = self.cards[child.id]
            parent = terminals.get(giver)
            row = self.entries.setdefault(child.tool + ':' + child.session, dict(at=time.time_ns()))
            link = {k: card[k] for k in ('task_id', 'title', 'started', 'ended', 'state') if k in card}
            link['said'] = (card.get('said') or card.get('error') or '')[:200]
            if parent and parent.session:
                link.update(parent_tool=parent.tool, parent_session=parent.session)
            elif (row.get('child') or {}).get('parent_session'):
                link.update(parent_tool=row['child']['parent_tool'], parent_session=row['child']['parent_session'])
            else:
                return
            del self.cards[child.id]
            row.update(at=time.time_ns(), recorded=True, child=link)
            self._save()

    def of(self, tool, session):
        if not session:
            return None
        turns = self.chains.turns_of(tool, session) if self.chains else [dict(tool=tool, session=session)]
        with self.lock:
            for turn in reversed(turns):
                link = self.entries.get(turn['tool'] + ':' + turn['session'], {}).get('child')
                if link:
                    break
            else:
                return None
        if self.chains and link.get('parent_session') and link.get('parent_tool'):
            last = self.chains.turns_of(link['parent_tool'], link['parent_session'])[-1]
            return dict(link, parent_tool=last['tool'], parent_session=last['session'])
        return link.copy()

    def inspect(self, tool, session, first, path=None, info=None):
        key = tool + ':' + session
        task = assignment(first) if first else None
        with self.lock:
            row = self.entries.setdefault(key, dict(at=time.time_ns()))
            if path:
                stamp = [info.st_mtime_ns, info.st_size]
                if row.get('stamp') != stamp and time.monotonic() >= self.checked.get(key, 0):
                    self.pending[key] = path, stamp
            if first and row.get('child') and not row.get('recorded') and (not task or row.get('request') != digest(task)):
                row.pop('child')
                row.pop('request', None)
            if task and not row.get('child'):
                row.update(request=digest(task), child=dict(title=' '.join(task.split())[:60], task_id=session, state='history'))
        return self.of(tool, session)

    def backfill(self, changed):
        with self.lock:
            if not self.pending or (self.worker and self.worker.is_alive()):
                return
            batch, self.pending = self.pending, {}
            self.worker = threading.Thread(target=self._index, args=(batch, changed), daemon=True)
            self.worker.start()

    def _scan(self, key, path, stamp):
        with self.lock:
            prior = self.entries.get(key, {}).copy()
        if not prior or prior.get('stamp') == stamp:
            return False
        with open(path, 'rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            head = stream.read(512)
            self.read_bytes += len(head)
            base = prior.get('size', 0)
            resume = (type(base) is int and 0 <= base <= size and prior.get('offset', 0) <= size
                      and prior.get('head') == hashlib.sha256(head[:base]).hexdigest())
            found = set(prior.get('calls', [])) if resume else set()
            waiting = prior.get('waiting', {}).copy() if resume else {}
            receipts = prior.get('receipts', {}).copy() if resume else {}
            worker = prior.get('child') and not prior.get('recorded')
            summary = (prior.get('child') or {}).get('said', '') if resume else ''
            offset = prior.get('offset', 0) if resume else 0
            stream.seek(offset)
            while stream.tell() < size:
                line = stream.readline(size - stream.tell())
                self.read_bytes += len(line)
                if not line.endswith(b'\n'):
                    break
                offset = stream.tell()
                if len(line) > 2 << 20 or not (b'delegate_task' in line or waiting and (b'tool_result' in line or b'function_call_output' in line)
                                              or worker and b'"assistant"' in line):
                    continue
                try:
                    row = json.loads(line)
                    collect(row, found, waiting, receipts)
                    if worker:
                        summary = last_reply(row) or summary
                except (AttributeError, KeyError, ValueError, TypeError, RecursionError):
                    continue
        with self.lock:
            row = self.entries.get(key)
            if not row:
                return False
            self.checked[key] = time.monotonic() + 10
            if self.pending.get(key) == (path, stamp):
                self.pending.pop(key)
            row.update(calls=sorted(found)[:100], stamp=stamp, size=size, head=hashlib.sha256(head).hexdigest(), offset=offset,
                       waiting=dict(list(waiting.items())[-100:]), receipts=dict(list(receipts.items())[-100:]))
            dirty = (not resume or row['calls'] != prior.get('calls') or row['waiting'] != prior.get('waiting')
                     or row['receipts'] != prior.get('receipts'))
            if worker and not row.get('recorded'):
                dirty |= row['child'].get('said') != summary
                row['child']['said'] = summary
            if prior.get('offset') != offset:
                row['at'] = stamp[0]
                dirty |= time.monotonic() - self.last_saved >= 60
            return dirty

    def _index(self, batch, changed):
        try:
            os.nice(5)  # Linux niceness applies to this thread.
        except (AttributeError, OSError):
            pass
        dirty = False
        for key, (path, stamp) in batch.items():
            try:
                dirty |= self._scan(key, path, stamp)
            except OSError:
                continue
        with self.lock:
            parents = {}
            for key, row in self.entries.items():
                for h in row.get('calls', []):
                    parents.setdefault(h, set()).add(key)
            for key, row in self.entries.items():
                if not row.get('child') or row.get('recorded'):
                    continue
                hits = parents.get(row.get('request'), set()) - {key}
                owner = hits.pop() if len(hits) == 1 else ':'
                tool, session = owner.split(':', 1)
                task_id = self.entries.get(owner, {}).get('receipts', {}).get(row.get('request'), key.split(':', 1)[1])
                row['child'].update(parent_tool=tool, parent_session=session, task_id=task_id)
            if dirty:
                self._save()
        changed()
