/* Regression checks for thread categorization, ordering, and read-state transitions across console and classic web. */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import esbuild from '../web-app/node_modules/esbuild/lib/main.js';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

const bundled = await esbuild.build({
  entryPoints: [path.join(root, 'web-app/src/runtime/threads.ts')],
  bundle: true,
  format: 'esm',
  write: false,
  platform: 'neutral',
});
const code = bundled.outputFiles[0].text;
const mod = await import('data:text/javascript;base64,' + Buffer.from(code, 'utf8').toString('base64'));
const { buildThreads, canRestart, loadSeen, saveSeen, DONE_MAX_AGE_MS } = mod;

const NOW = 1_750_000_000_000;
const device = {
  online: true,
  enabled: true,
  environment_id: '0123456789abcdef0123456789abcdef',
  workspaces: ['alpha', 'beta'],
  tools: ['claude', 'codex'],
};

{
  const parent = {tool:'claude',id:'a',title:'报告',dir:'alpha',updated:NOW};
  const child = {tool:'codex',id:'b',title:'核对数字',dir:'alpha',updated:NOW,
    child:{parent_tool:'claude',parent_session:'a',task_id:'abcd1234',state:'completed',said:'总计无误'}};
  const orphan = {...child,id:'c',child:{...child.child,parent_session:'missing'}};
  const m = buildThreads(device, [], [parent,child,orphan], {}, {}, NOW);
  assert.equal(m.all.length,1,'history must not promote delegated tasks');
  assert.equal(m.orphans.length,1);
  assert.equal(m.search('核对数字')[0].parentThread?.title,'报告');
  assert.equal(m.search('总计无误').length,2);
  const t = {id:'parent',state:'running',status:'idle',session:'a',tool:'claude',dir:'alpha',form:'chat'};
  const task = {...t,id:'child',parent:t.id,task:'abcd1234',status:'confirm',tool:'codex',session:'b'};
  const live = buildThreads(device, [t,task], [parent,child], {}, {}, NOW);
  assert.equal(live.all.length,1);
  assert.equal(live.urgent[0].terminal.id,'parent');
  assert.equal(live.byTerminal.get('child').parentThread,live.urgent[0]);
  assert.equal(live.urgent[0].waitingTask,live.byTerminal.get('child').key);
  const oldRelay = buildThreads(device, [], [parent,{...child,child:undefined,kind:'子任务'}], {}, {}, NOW);
  assert.equal(oldRelay.orphans.length,1);
  assert.equal(oldRelay.search('').length,1);
  const oldComputer = buildThreads(device, [t,task], [parent], {}, {}, NOW);
  assert.equal(oldComputer.all.length,1);
  assert.equal(oldComputer.urgent[0].waitingTask,oldComputer.byTerminal.get('child').key);
}

// 1. Retained idle Codex Desktop sessions (now: false, status: 'waiting') must never flood "已完成" on fresh login.
{
  const records = Array.from({ length: 12 }, (_, i) => ({
    id: `019a0000-0000-7000-8000-0000000000${String(i).padStart(2, '0')}`,
    tool: 'codex',
    dir: 'alpha',
    folder: '',
    title: `旧桌面对话 ${i}`,
    updated: NOW - (i + 1) * 3600_000,
    live: true,
    now: false,
    status: 'waiting',
    origin: 'Codex 桌面版',
    transport: 'codex-desktop',
    reach: ['say'],
  }));
  const model = buildThreads(device, [], records, {}, {}, NOW);
  assert.equal(model.done.length, 0, 'retained Codex Desktop idle conversations must not enter done');
  assert.equal(model.urgent.length, 0, 'retained Codex Desktop idle conversations must not enter urgent');
  assert.equal(model.running.length, 0, 'retained Codex Desktop idle conversations must not enter running');
  assert.equal(model.open.length, 12, 'retained Codex Desktop idle conversations belong in open');
}

// 2. Codex Desktop ready channel (transport === 'codex-desktop', status === 'waiting') does not pretend to be done,
// while a genuine active hook waiting reply does, and clears once seen.
{
  const records = [
    {
      id: '11111111-1111-1111-1111-111111111111',
      tool: 'codex',
      dir: 'alpha',
      folder: '',
      title: '桌面版就绪对话',
      updated: NOW - 60_000,
      live: true,
      now: true,
      status: 'waiting',
      origin: 'Codex 桌面版',
      transport: 'codex-desktop',
      reach: ['say'],
    },
    {
      id: '22222222-2222-2222-2222-222222222222',
      tool: 'claude',
      dir: 'alpha',
      folder: '',
      title: '钩子等待回复',
      updated: NOW - 60_000,
      live: true,
      now: true,
      status: 'waiting',
      origin: '命令行',
      transport: 'hook',
      reach: ['say'],
    },
  ];
  const m1 = buildThreads(device, [], records, {}, {}, NOW);
  assert.deepEqual(m1.done.map((t) => t.title), ['钩子等待回复']);
  assert.deepEqual(m1.open.map((t) => t.title), ['桌面版就绪对话']);
  const m2 = buildThreads(device, [], records, { 'claude:22222222-2222-2222-2222-222222222222': NOW }, {}, NOW);
  assert.equal(m2.done.length, 0, 'marking hook waiting thread seen clears done');
}

// 3. Running tasks always rank above done/failed, and projects with running tasks rank above projects with only done.
{
  const terminals = [
    {
      id: 'a'.repeat(32),
      tool: 'claude',
      dir: 'alpha',
      folder: '',
      title: '已完成对话',
      state: 'running',
      phase: 'idle',
      done: true,
      created: NOW - 5_000,
      phase_at: NOW - 1_000,
      seq: 1,
    },
    {
      id: 'b'.repeat(32),
      tool: 'codex',
      dir: 'beta',
      folder: '',
      title: '进行中对话',
      state: 'running',
      phase: 'busy',
      created: NOW - 10_000,
      phase_at: NOW - 2_000,
      seq: 1,
    },
    {
      id: 'c'.repeat(32),
      tool: 'claude',
      dir: 'alpha',
      folder: '',
      title: '同项目进行中',
      state: 'running',
      phase: 'busy',
      created: NOW - 10_000,
      phase_at: NOW - 3_000,
      seq: 1,
    },
    {
      id: 'd'.repeat(32),
      tool: 'claude',
      dir: 'beta',
      folder: '',
      title: '待确认对话',
      state: 'running',
      phase: 'confirm',
      ask: '允许执行命令？',
      created: NOW - 10_000,
      phase_at: NOW - 4_000,
      seq: 1,
    },
  ];
  const m = buildThreads(device, terminals, [], {}, {}, NOW);
  assert.deepEqual(
    m.all.map((t) => t.title),
    ['待确认对话', '进行中对话', '同项目进行中', '已完成对话'],
    'confirm -> running -> done order',
  );
  // In a single project (alpha), running sorts ahead of done.
  const alpha = m.projects.find((p) => p.name === 'alpha');
  assert.deepEqual(alpha.threads.map((t) => t.title), ['同项目进行中', '已完成对话']);

  // Project with running work ranks above project with only done work.
  const mProj = buildThreads(
    device,
    [terminals[0], terminals[1]],
    [],
    {},
    {},
    NOW,
  );
  assert.deepEqual(mProj.projects.map((p) => p.name), ['beta', 'alpha']);
}

// 4. Read-state durability: key migration t:<id> -> <tool>:<session>, relay seen_at, and 24h staleness cutoff.
{
  const tid = 'e'.repeat(32);
  const sid = '33333333-3333-3333-3333-333333333333';
  const term = {
    id: tid,
    tool: 'claude',
    dir: 'alpha',
    folder: '',
    title: '命名后的对话',
    state: 'running',
    phase: 'idle',
    done: true,
    session: sid,
    created: NOW - 20_000,
    phase_at: NOW - 5_000,
    seq: 2,
  };
  // Seen recorded under old key `t:<tid>` before session was assigned still clears done.
  const mMigrated = buildThreads(device, [term], [], { [`t:${tid}`]: NOW - 4_000 }, {}, NOW);
  assert.equal(mMigrated.done.length, 0, 'seen under t:<terminalId> carries over after session id arrives');
  assert.equal(mMigrated.open.length, 1);

  // Relay seen_at >= phase_at clears done even with empty client seen map.
  const mServerSeen = buildThreads(device, [{ ...term, seen_at: NOW - 5_000 }], [], {}, {}, NOW);
  assert.equal(mServerSeen.done.length, 0, 'server seen_at clears done on fresh login');
  assert.equal(mServerSeen.open.length, 1);

  // Old done terminal (> 24h) does not flood done on fresh login.
  const mStale = buildThreads(
    device,
    [{ ...term, created: NOW - DONE_MAX_AGE_MS - 60_000, phase_at: NOW - DONE_MAX_AGE_MS - 1_000 }],
    [],
    {},
    {},
    NOW,
  );
  assert.equal(mStale.done.length, 0, 'stale done terminal >24h falls back to open');
  assert.equal(mStale.open.length, 1);
}

// 5. Routine background-restart closed terminals are not treated as urgent errors, and newer saved records clear old errors.
{
  const sid = '44444444-4444-4444-4444-444444444444';
  const terminals = [
    {
      id: '1'.repeat(32),
      tool: 'claude',
      dir: 'alpha',
      folder: '',
      title: '重启关闭的终端',
      state: 'closed',
      phase: 'ended',
      error: '电脑后台已重启，请从历史对话恢复',
      created: NOW - 60_000,
      phase_at: NOW - 30_000,
      seq: 1,
    },
    {
      id: '2'.repeat(32),
      tool: 'codex',
      dir: 'alpha',
      folder: '',
      title: '曾经出错但后来继续过',
      state: 'closed',
      phase: 'failed',
      exit_code: 1,
      session: sid,
      created: NOW - 120_000,
      phase_at: NOW - 100_000,
      seq: 1,
    },
    {
      id: '3'.repeat(32),
      tool: 'codex',
      dir: 'alpha',
      folder: '',
      title: '刚出错的终端',
      state: 'closed',
      phase: 'failed',
      exit_code: 2,
      created: NOW - 20_000,
      phase_at: NOW - 10_000,
      seq: 1,
    },
  ];
  const records = [
    {
      id: sid,
      tool: 'codex',
      dir: 'alpha',
      folder: '',
      title: '曾经出错但后来继续过',
      updated: NOW - 10_000,
      live: false,
    },
  ];
  const m = buildThreads(device, terminals, records, {}, {}, NOW);
  assert.deepEqual(m.urgent.map((t) => t.title), ['刚出错的终端']);
  assert.equal(m.done.length, 0);
}

// 6. saveSeen evicts by lowest timestamp (not insertion order) and merges with native bridge.
{
  const store = new Map();
  let nativeSaved = '';
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
  globalThis.RemoteCliNative = {
    seenMap: () => JSON.stringify({ 't:from-native': NOW }),
    saveSeenMap: (json) => { nativeSaved = json; },
  };
  const big = { 't:hot-old-key': NOW + 999 };
  for (let i = 0; i < 420; i++) big[`t:item-${i}`] = NOW - 1000 + i;
  saveSeen(big, device.environment_id);
  const loaded = loadSeen(device.environment_id);
  assert.equal(loaded['t:hot-old-key'], NOW + 999, 'recently updated old key must survive eviction');
  assert.equal(loaded['t:from-native'], NOW, 'native seenMap merges across route origins');
  assert.ok(nativeSaved.includes('t:hot-old-key'), 'saveSeen syncs back to native bridge');
  assert.equal(loaded['t:item-0'], undefined, 'oldest timestamp entries are evicted first');
}

// 7. Classic web ordering and chat seen guards.
{
  const html = fs.readFileSync(path.join(root, 'web/index.html'), 'utf8');
  const appJs = fs.readFileSync(path.join(root, 'web/app.js'), 'utf8');
  const chatJs = fs.readFileSync(path.join(root, 'web/chat/chat.js'), 'utf8');
  const companionJs = fs.readFileSync(path.join(root, 'web/terminal/companion.js'), 'utf8');
  const groups = [...html.matchAll(/<section id="([^"]+)" class="(?:work|fold)-group"/g)].map(match => match[1]);
  assert.deepEqual(groups.slice(0, 8), ['needs', 'active', 'fresh', 'failed', 'paused', 'done-fold', 'scheduled-fold', 'archived-fold'],
    'phone tasks show decisions first, then running, just finished, failed and paused work before the folded lists');
  assert.match(appJs, /markTerminalsSeen\(/, 'classic web marks terminals seen on open and clear-all');
  assert.doesNotMatch(appJs, /seen\(\)\[t\.id\] !== t\.phase_at/, 'classic web must not use strict != timestamp check');
  assert.match(chatJs, /function markSeen\(\)/, 'web/chat/chat.js must mark opened chat terminals seen');
  assert.match(chatJs, /action: 'seen'/, 'web/chat/chat.js must notify relay action=seen');
  assert.doesNotMatch(companionJs, /seen\[t\.id\] !== t\.phase_at/, 'companion.js must use monotonic seen check');
}

// 8. canRestart gates cold-restarting live idle chat/screen processes safely.
{
  const idleChat = { runtime: 'chat', terminal: { id: 'a'.repeat(32) }, busy: false, needs: null, team: '' };
  assert.equal(canRestart(idleChat, ['reopen']).ok, true);
  assert.equal(canRestart({ ...idleChat, busy: true }, ['reopen']).ok, false);
  assert.equal(canRestart({ ...idleChat, needs: 'confirm' }, ['reopen']).ok, false);
  assert.equal(canRestart({ ...idleChat, runtime: 'screen' }, ['reopen']).ok, true);
  assert.equal(canRestart({ ...idleChat, runtime: 'idle', terminal: null }, ['reopen']).ok, false);
  assert.equal(canRestart({ ...idleChat, runtime: 'elsewhere', terminal: null }, ['reopen']).ok, false);
  assert.equal(canRestart({ ...idleChat, team: 'team1' }, ['reopen']).ok, false);
  assert.equal(canRestart({ ...idleChat, team: 'team1' }, ['reopen', 'teams-v2']).ok, true);
}

// Search across fields shares the sorted thread objects, scoped to one snapshot.
{
  const rows = [
    { id: 'a', title: 'ReadMe 细节', folder: 'D:/Repo/Tools', dir: 'alpha', tool: 'claude', last: 'Output LOG', updated: NOW },
    { id: 'b', title: 'readme', folder: 'D:/Docs', dir: 'beta', tool: 'codex', last: 'Version', updated: NOW - 1000 },
  ];
  const terminal = { id: 'd'.repeat(32), tool: 'codex', state: 'running', session: 'b', dir: 'beta', title: 'README', created: NOW };
  const model = buildThreads(device, [terminal], rows, {}, {}, NOW);
  assert.equal(model.byTerminal.get(terminal.id), model.byKey.get('codex:b'));
  assert.equal(model.byTerminal.get(terminal.id).record, rows[1]);
  assert.deepEqual(model.search('ReAdMe'), model.all);
  assert.deepEqual(model.search(' readME   CLAUDE    log     Alpha   d:/repo   细节 '), [model.byKey.get('claude:a')]);
  assert.deepEqual(model.search('readMe', 1), [model.all[0]]);
  assert.deepEqual(model.search('', 0), []);
  assert.deepEqual(model.search('beta alpha'), []);
  const replacement = buildThreads(device, [], [{ ...rows[0], last: '新预览' }], {}, {}, NOW);
  assert.equal(replacement.search('output').length, 0);
  assert.equal(replacement.search('新预览').length, 1);
  assert.equal(model.search('output').length, 1);
}

// Logical thread deduplication across AI/model switches & legacy split records:
// closed Claude terminal + stale Claude session + active Codex terminal sharing thread_id merge into ONE thread.
{
  const sidA = '11111111-2222-4333-8444-aaaaaaaaaaaa';
  const sidB = '22222222-3333-4444-8555-bbbbbbbbbbbb';
  const tid = `claude:${sidA}`;
  const chain = [{ tool: 'claude', model: 'opus' }, { tool: 'codex', model: 'gpt-5.4' }];
  const oldClosed = {
    id: 'a'.repeat(32), tool: 'claude', dir: 'alpha', folder: 'D:/alpha',
    title: '优化 Remote AI', state: 'closed', phase: 'ended', form: 'chat',
    session: sidA, thread_id: tid, created: NOW - 60000, phase_at: NOW - 30000, seq: 5,
  };
  const activeCodex = {
    id: 'b'.repeat(32), tool: 'codex', dir: 'alpha', folder: 'D:/alpha',
    title: '优化 Remote AI', state: 'running', phase: 'busy', status: 'busy', form: 'chat',
    session: sidB, model: 'gpt-5.4', thread_id: tid, chain, created: NOW - 10000, phase_at: NOW, seq: 9,
  };
  const legacyClaudeRecord = {
    id: sidA, tool: 'claude', dir: 'alpha', folder: 'D:/alpha',
    title: '优化 Remote AI', updated: NOW - 30000, live: false, pinned: true, thread_id: tid,
  };
  const activeCodexRecord = {
    id: sidB, tool: 'codex', dir: 'alpha', folder: 'D:/alpha',
    title: '优化 Remote AI', updated: NOW, live: true, status: 'busy', thread_id: tid, chain,
  };
  const model = buildThreads(device, [oldClosed, activeCodex], [legacyClaudeRecord, activeCodexRecord], {}, {}, NOW);
  assert.equal(model.all.length, 1, 'split segments must merge into exactly one logical thread');
  const only = model.all[0];
  assert.equal(only.key, tid);
  assert.equal(only.tool, 'codex');
  assert.equal(only.session, sidB);
  assert.equal(only.busy, true);
  assert.equal(only.pinned, true, 'root pin flag preserved across merge');
  assert.equal(only.chain.length, 2);
  assert.equal(model.byTerminal.get(oldClosed.id), only);
  assert.equal(model.byTerminal.get(activeCodex.id), only);
}

// Organized titles override raw session titles and stay searchable by original title, summary and tags.
{
  const records = [
    {
      id: '33333333-3333-3333-3333-333333333333',
      tool: 'codex',
      dir: 'alpha',
      folder: '',
      title: '这个UI还是好丑啊',
      organize: {
        title: '优化 · 任务页折叠布局',
        original_title: '这个UI还是好丑啊',
        summary: '收拢待处理与历史折叠卡并统一间距',
        tags: ['任务页', '折叠卡'],
      },
      updated: NOW - 30_000,
      live: false,
    },
  ];
  const model = buildThreads(device, [], records, {}, {}, NOW);
  assert.equal(model.all[0].title, '优化 · 任务页折叠布局');
  assert.equal(model.search('折叠卡').length, 1);
  assert.equal(model.search('好丑').length, 1);
}

const tasksBundle = await esbuild.build({entryPoints:[path.join(root,'web-app/src/runtime/taskMessages.ts')],bundle:true,format:'esm',write:false});
const { taskMessages, taskSnapshot } = await import('data:text/javascript;base64,'+Buffer.from(tasksBundle.outputFiles[0].text).toString('base64'));
const workers = Array.from({length:10}, (_,i) => ({tool:'claude',key:`w${i}`,title:`校验${i}`,child:{task_id:`0000000${i}`,state:'completed'}}));
const returned = (i, text) => ({role:'relayed',id:`r${text}`,text:`【子任务结果】\n## 子任务 0000000${i}（Claude · 校验${i}）已完成\n${text}`});
const last = {role:'assistant',id:'end',text:'最新回复'};
const recent = [returned(0,'新结果'),last];
const part = taskMessages(recent,workers);
assert.equal(part.at(-1),last,'older workers should never follow the latest answer');
assert.equal(part.length,2);
const steps = [{role:'tool',id:'step',title:'派给 Claude',output:'已派出子任务 00000009（Claude）'}];
const full = taskMessages([returned(0,'原结果'),...steps,...workers.slice(1,9).map((_,i)=>returned(i+1,String(i))),...recent],workers);
assert.equal(full.length,11);
assert.equal(full[0].task.result,'新结果');
assert.equal(full[1].task.task_id,'00000009');
assert.equal(full.at(-1),last);
assert.equal(new Set(full.slice(0,10).map(x=>x.task.task_id)).size,10);
const merged = taskSnapshot([
  { role:'task', id:'event', text:'', task:{ task_id:'00000000', title:'事件标题', tool:'claude', state:'completed', terminal:'', kind:'delegate' } },
  returned(0,'持久化结果'),
], [{ tool:'codex', key:'saved', title:'保存的子对话', child:{ task_id:'00000000', state:'running', said:'旧进展' } }]);
assert.equal(merged.length, 1, 'event and saved child with same task_id must merge');
assert.equal(merged[0].card.result, '持久化结果');
assert.equal(merged[0].card.title, '事件标题');
assert.equal(merged[0].thread.key, 'saved');
const stale = taskSnapshot([{role:'task',task:{task_id:'00000000',state:'running'}}],workers);
assert.equal(stale.find(x => x.card.task_id === '00000000').card.state,'completed','saved completion survives an old event');
const parserBundle = await esbuild.build({entryPoints:[path.join(root,'web-app/src/runtime/chatParser.ts')],bundle:true,format:'esm',write:false});
const { ChatTimelineReducer } = await import('data:text/javascript;base64,'+Buffer.from(parserBundle.outputFiles[0].text).toString('base64'));
const parse = (...events) => new ChatTimelineReducer().reset([{seq:1,data:events.map(ev=>JSON.stringify(ev)+'\n').join('')}]);
for (const name of ['mcp__remote_ai__delegate_task','remote_ai_delegate_task','delegate_task']) {
  const items = parse({t:'item',kind:'step',name,id:'call'}, {t:'task',task_id:'aa123456',id:'task',state:'completed'});
  assert.deepEqual(items.map(x=>x.role), ['task'], name);
}
for (const name of ['Bash', 'PowerShell']) {
  const event = {t:'item',kind:'step',name,detail:'git status --short'};
  assert.equal(parse({...event, text:name+'：检查状态'})[0].description, '检查状态');
  assert.equal(parse({...event, text:name+'：git status'})[0].description, undefined);
  assert.equal(parse({...event, description:'读取状态'})[0].description, '读取状态');
}
console.log('console_threads_check: threads, 10 tasks, saved results, delegation names and tool descriptions passed');
