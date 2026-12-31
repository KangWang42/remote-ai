"""Durable links between delegated conversations, independent of the processes running them."""
import hashlib
from datetime import datetime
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
    return re.split(r'\r?\n\r?\n(?=## 只读参考文件|## 前置工作的结果|你负责的文件：|## 同一文件夹|只做检查和建议|你在这个项目的独立|请自己完成，不要再派出)', task)[0].strip() or '子任务'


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


def event_time(row):
    return int(datetime.fromisoformat(row['timestamp'].replace('Z', '+00:00')).timestamp() * 1000)


LAUNCH = re.compile(r'(?:^|[;&|(\n])\s*(?:nohup\s+)?codex(?:\.exe|\.cmd)?\s+exec(?=\s|$)', re.I)


def directory_hash(path):
    return digest(path.rstrip('/')) if path.startswith('/') and not re.search(r'[$`]', path) else ''


def redirect_hints(command, cwd, bash):
    """Match literal launch arguments without opening redirected files or evaluating shell code."""
    if len(command) > 65536:
        return
    for i, launch in enumerate(LAUNCH.finditer(command)):
        if i >= 16:
            break
        args = re.split(r'[\n;&|]', command[launch.end():launch.end()+8192], maxsplit=1)[0]
        prompt = re.search(r'''\s(?:"([^"`\r\n]{1,4096})"|'([^'\r\n]{1,4096})')\s*(?:<\s*/dev/null\s*)?[12]?>{1,2}\s*[^>\s]''', args)
        if not prompt:
            continue
        directory = re.search(r'''(?:^|\s)(?:-C|--cd)(?:\s+|=)(?:"([^"]+)"|'([^']+)'|([^\s"']+))(?=\s|$)''', args[:prompt.start()])
        if not directory and re.search(r'(?:^|[;&|(\n])\s*cd\s|(?:-C|--cd)[\s=]', command):
            continue
        folder = directory_hash(next(filter(None, directory.groups())) if directory else cwd)
        if not folder:
            continue
        text = prompt[1] or prompt[2]
        if prompt[2] or '$' not in text:
            yield digest(folder + '\n' + text.strip())
        elif bash:
            loop = re.search(r'\bfor\s+([A-Za-z_]\w*)\s+in\s+([A-Za-z0-9_. -]{1,256});\s*do\s*$', command[:launch.start()])
            if loop:
                for value in loop[2].split()[:16]:
                    expanded = re.sub(r'\$(?:\{' + loop[1] + r'\}|' + loop[1] + r'(?!\w))', value, text)
                    if '$' not in expanded:
                        yield digest(folder + '\n' + expanded.strip())


def exec_receipts(row, pending, launches, hints, redirects):
    """Use only the result of the shell call that ran Codex, never quoted transcripts."""
    blocks = row['message']['content']
    if not isinstance(blocks, list):
        return
    for block in blocks:
        if row['type'] == 'assistant' and block.get('type') == 'tool_use' and block.get('name') in ('Bash', 'PowerShell'):
            command = block['input']['command']
            if LAUNCH.search(command):
                call = block['id']
                if isinstance(call, str) and 0 < len(call) <= 160 and len(pending) < 100:
                    pending[call] = event_time(row)
                    keys = list(redirect_hints(command, row.get('cwd', ''), block['name'] == 'Bash'))[:16]
                    if keys:
                        hints[call] = keys
        elif row['type'] == 'user' and block.get('type') == 'tool_result':
            call = block.get('tool_use_id')
            start = pending.pop(call, None)
            keys = hints.pop(call, [])
            if not start or block.get('is_error'):
                continue
            end = event_time(row)
            if end < start:
                continue
            output = block['content']
            if isinstance(output, list):
                output = '\n'.join(p.get('text', '') for p in output if isinstance(p, dict))
            for line in output.splitlines():
                line = line.strip()
                if line.lower().startswith('session id:'):
                    session = line[11:].strip()
                elif line.startswith('{') and '"thread.started"' in line:
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    session = item.get('thread_id', '') if item.get('type') == 'thread.started' else ''
                else:
                    continue
                if re.fullmatch(r'[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}', session, re.I):
                    keys = []
                    # A later resume must not overwrite the original launch window.
                    launches.setdefault(session.lower(), [start, end])
                    if len(launches) > 100:
                        del launches[next(iter(launches))]
            for key in keys:
                redirects[key] = [start, min(start + 120000, end + 10000)]
                if len(redirects) > 100:
                    del redirects[next(iter(redirects))]


def exec_worker(row, key, worker):
    p = row['payload']
    if (row['type'] == 'session_meta' and p.get('source') == 'exec' and p.get('originator') == 'codex_exec'
            and key == 'codex:' + p['id'] and 'parent_thread_id' not in p):
        title = Path(p['cwd']).name[:60] or 'Codex 命令行任务'
        worker.update(started=event_time(p if p.get('timestamp') else row), title=title, folder_hash=directory_hash(p['cwd']),
                      state='history', task_id=p['id'])
    elif worker and row['type'] == 'event_msg':
        if p.get('type') == 'task_started':
            worker.update(ended=0, state='history')
        elif p.get('type') in ('task_complete', 'turn_aborted'):
            worker.update(ended=event_time(row), state='completed' if p['type'] == 'task_complete' else 'interrupted')
    elif worker and row['type'] == 'response_item':
        if p.get('role') == 'user' and worker.get('folder_hash') and not worker.get('signature'):
            meta = row.get('metadata') or {}
            if 'history_sequence' in meta and 'user_input_order' not in meta:
                return
            request = first_request([row], lambda text: text or '')
            if request:
                worker['signature'] = digest(worker['folder_hash'] + '\n' + request)
                task = re.search(r'\bTASK[_-][A-Za-z0-9_-]{1,40}\.md\b', request, re.I)
                if task:
                    worker['title'] = task[0]
        text = last_reply(row)
        if text:
            worker['said'] = text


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
    for name in ('shell', 'launches', 'exec', 'hints', 'redirects'):
        if not isinstance(row.get(name, {}), dict):
            return False
    if not all(type(v) is int for v in row.get('shell', {}).values()):
        return False
    if not all(isinstance(v, list) and len(v) <= 16 and all(isinstance(s, str) for s in v)
               for v in row.get('hints', {}).values()):
        return False
    if not all(isinstance(v, list) and len(v) == 2 and all(type(t) is int for t in v)
               for field in ('launches', 'redirects') for v in row.get(field, {}).values()):
        return False
    trace = row.get('exec')
    if trace and (type(trace.get('started')) is not int or not isinstance(trace.get('title'), str)
                  or not isinstance(trace.get('task_id'), str) or not isinstance(trace.get('signature', ''), str)
                  or not isinstance(trace.get('folder_hash', ''), str)):
        return False
    link = row.get('child')
    if link is None:
        return not row.get('request') and not row.get('recorded')
    if not isinstance(link,dict) or not isinstance(link.get('task_id'), str):
        return False
    if not isinstance(link.get('references', []), list) or not all(isinstance(s, str) for s in link.get('references', [])):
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
        self.executions = {}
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
        self._match_exec()

    def _match_exec(self):
        matched, inferred, candidates = {}, {}, {}
        for child, row in self.entries.items():
            trace = row.get('exec') or {}
            if child.startswith('codex:') and trace.get('signature'):
                candidates.setdefault(trace['signature'], []).append((child, trace['started']))
        for key, row in self.entries.items():
            if not key.startswith('claude:'):
                continue
            for hint, (start, end) in row.get('redirects', {}).items():
                hits = [child for child, at in candidates.get(hint, []) if start <= at <= end]
                if len(hits) == 1:
                    inferred[hits[0]] = key.split(':', 1)[1] if hits[0] not in inferred else None
            for session, (start, end) in row.get('launches', {}).items():
                child = 'codex:' + session
                trace = self.entries.get(child, {}).get('exec')
                if trace and start <= trace['started'] <= end:
                    matched[child] = key.split(':', 1)[1] if child not in matched else None
        self.executions = {**inferred, **matched}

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
            link = {k: card[k] for k in ('task_id', 'title', 'started', 'ended', 'state', 'references') if k in card}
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

    def of(self, tool, session, live=False):
        if not session:
            return None
        turns = self.chains.turns_of(tool, session) if self.chains else [dict(tool=tool, session=session)]
        with self.lock:
            for turn in reversed(turns):
                link = self.entries.get(turn['tool'] + ':' + turn['session'], {}).get('child')
                if link:
                    break
            else:
                key = tool + ':' + session
                parent = self.executions.get(key)
                trace = self.entries.get(key, {}).get('exec')
                if not parent or not trace:
                    return None
                link = dict(trace, parent_tool='claude', parent_session=parent)
                link.pop('signature', None)
                link.pop('folder_hash', None)
                if live and not link.get('ended'):
                    link['state'] = 'running'
        if self.chains and link.get('parent_session') and link.get('parent_tool'):
            last = self.chains.turns_of(link['parent_tool'], link['parent_session'])[-1]
            return dict(link, parent_tool=last['tool'], parent_session=last['session'])
        return link.copy()

    def inspect(self, tool, session, first, path=None, info=None, trace=True):
        key = tool + ':' + session
        task = assignment(first) if first else None
        with self.lock:
            row = self.entries.setdefault(key, dict(at=time.time_ns()))
            if path:
                stamp = [info.st_mtime_ns, info.st_size]
                if trace and tool in ('codex', 'claude'):
                    stamp.append('exec2')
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
            resume = (isinstance(prior.get('stamp'), list) and prior['stamp'][2:] == stamp[2:]
                      and type(base) is int and 0 <= base <= size and prior.get('offset', 0) <= size
                      and prior.get('head') == hashlib.sha256(head[:base]).hexdigest())
            found = set(prior.get('calls', [])) if resume else set()
            waiting = prior.get('waiting', {}).copy() if resume else {}
            receipts = prior.get('receipts', {}).copy() if resume else {}
            shell, launches, trace, hints, redirects = (prior.get(k, {}).copy() if resume else {}
                                                       for k in ('shell', 'launches', 'exec', 'hints', 'redirects'))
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
                if len(line) > 2 << 20:
                    continue
                launch = key.startswith('claude:') and (b'"tool_use"' in line and b'codex' in line.lower() or shell and b'"tool_result"' in line)
                execution = stamp[-1] == 'exec2' and key.startswith('codex:') and (b'"session_meta"' in line or trace and
                             (b'"assistant"' in line or not trace.get('signature') and b'"user"' in line
                              or any(e in line for e in (b'"task_started"', b'"task_complete"', b'"turn_aborted"'))))
                if not (launch or execution or b'delegate_task' in line or waiting and (b'tool_result' in line or b'function_call_output' in line)
                                              or worker and b'"assistant"' in line):
                    continue
                try:
                    row = json.loads(line)
                    if launch and row.get('type') in ('assistant', 'user'):
                        exec_receipts(row, shell, launches, hints, redirects)
                    if execution:
                        exec_worker(row, key, trace)
                    collect(row, found, waiting, receipts)
                    if worker:
                        summary = last_reply(row) or summary
                except (AttributeError, KeyError, ValueError, TypeError, RecursionError, OverflowError, OSError):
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
            for name, data in [('shell', shell), ('launches', launches), ('exec', trace), ('hints', hints), ('redirects', redirects)]:
                if data != prior.get(name, {}):
                    row[name] = data
                    dirty = True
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
            self._match_exec()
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
