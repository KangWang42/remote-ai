const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const script = path => fs.readFileSync(require.resolve('../web/' + path), 'utf8');
const source = { id: 'old', form: 'chat', state: 'running', tool: 'agy', dir: 'demo', status: 'idle', seq: 1 };
const view = data => ({ chunks: [{ seq: 1, data }] });
const idle = '{"t":"state","state":"idle","empty":true}\n';

function switcher() {
  const context = { window: { confirm: () => false }, setTimeout: queueMicrotask };
  vm.runInNewContext(script('ui/chat-switch.js'), context);
  return context.window.RemoteChatSwitch;
}

for (const tool of ['claude', 'pi']) {
  test(tool + ' explicit initialization allows guarded close', async () => {
    let polls = 0;
    const api = {
      read: async id => view(id === 'old' || polls < 2 ? idle : idle + '{"t":"ready"}\n'),
      overview: async () => {
        polls++;
        return { device: { features: [] }, terminals: [source, { ...source, tool, id: 'new' }] };
      },
      send: async op => {
        if (op.action === 'close') {
          assert.equal(op.terminal, 'old');
          assert.equal(op.if_empty, true);
          assert.ok(polls >= 3);
        }
        return { terminal: 'new' };
      },
    };
    assert.equal(await switcher()(source, { tool }, false, api), 'new');
  });
  test(tool + ' idle before failed handshake keeps original', async () => {
    const closed = [];
    let polls = 0;
    const api = {
      read: async () => view(idle),
      overview: async () => ({ device: { features: [] }, terminals: [source,
        { ...source, tool, id: 'new', state: ++polls > 1 ? 'closed' : 'running' }] }),
      send: async op => op.action === 'close' ? closed.push(op.terminal) : { terminal: 'new' },
    };
    await assert.rejects(switcher()(source, { tool }, false, api));
    assert.deepEqual(closed, ['new']);
  });
}

for (const [from, to] of [['agy', 'claude'], ['agy', 'pi'], ['claude', 'agy']]) {
  test(`legacy ${from} to ${to} does not require an unavailable ready event`, async () => {
    const old = { ...source, tool: from };
    const closed = [];
    const api = {
      read: async () => view('{"t":"state","state":"idle"}\n'),
      overview: async () => ({
        device: { features: [] },
        terminals: [old, { ...old, id: 'new', tool: to, status: 'idle' }],
      }),
      send: async op => {
        if (op.action === 'close') closed.push(op.terminal);
        return { terminal: 'new' };
      },
      confirm: async () => true,
    };
    assert.equal(await switcher()(old, { tool: to }, false, api), 'new');
    assert.deepEqual(closed, ['old']);
  });
}

test('new computer on a legacy relay keeps the old draft until the successor is ready', async () => {
  const closed = [];
  const api = {
    read: async () => view('{"t":"state","state":"idle","empty":true}\n'),
    overview: async () => ({
      device: { features: ['chat-empty'] },
      terminals: [
        { ...source, empty: true },
        { ...source, id: 'new', tool: 'claude', status: 'idle' },
      ],
    }),
    send: async op => {
      if (op.action === 'close') closed.push(op.terminal);
      return { terminal: 'new' };
    },
  };
  await assert.rejects(
    switcher()({ ...source, empty: true }, { tool: 'claude' }, false, api),
    /启动失败|启动/
  );
  assert.deepEqual(closed, ['new']);
});

test('a refreshed overview advertising chat-empty requires initialization even after a legacy prompt', async () => {
  const closed = [];
  const api = {
    confirm: async () => true,
    read: async () => view('{"t":"state","state":"idle"}\n'),
    overview: async () => ({ device: { features: ['chat-empty'] }, terminals: [
      { ...source, empty: true }, { ...source, id: 'new', tool: 'pi', empty: true },
    ] }),
    send: async op => op.action === 'close' ? closed.push(op.terminal) : { terminal: 'new' },
  };
  await assert.rejects(switcher()(source, { tool: 'pi' }, false, api), /启动/);
  assert.deepEqual(closed, ['new']);
});

test('partial JSON is not a draft verdict', async () => {
  assert.equal(await switcher()(source, { tool: 'pi' }, false, { read: async () => view(idle + '{"t":') }), '');
});

test('a late replacement is followed after a timeout', async () => {
  let calls = 0;
  const id = await switcher()({ ...source, empty: true }, { tool: 'codex' }, true, {
    send: async () => { throw Object.assign(new Error('timeout'), { terminal: 'new' }); },
    overview: async () => ({ terminals: ++calls < 2 ? [source] : [{ ...source, id: 'new', replaces: 'old', tool: 'codex' }] }),
  });
  assert.equal(id, 'new');
});

test('injected confirmation for legacy draft and worktree', async () => {
  const questions = [];
  const api = {
    confirm: async text => { questions.push(text); return true; },
    read: async id => view(id === 'old' ? '{"t":"state","state":"idle"}\n' : idle),
    overview: async () => ({ device: { features: [] }, terminals: [source,
      { ...source, id: 'new', tool: 'codex', session: 'started' }] }),
    send: async () => ({ terminal: 'new' }),
  };
  assert.equal(await switcher()({ ...source, worktree: 'branch' }, { tool: 'codex' }, false, api), 'new');
  assert.equal(questions.length, 2);
});

// Exercise the page's own draft handlers with storage, picker drawing and network isolated.
function phone(scope, storage = new Map()) {
  const page = script('chat/chat.js');
  const slice = (from, to) => page.slice(page.indexOf(from), page.indexOf(to, page.indexOf(from)));
  const context = {
    window: {}, location: { pathname: '/chat/' }, terminal: { ...source, id: scope ? '' : 'old', empty: false },
    draftScope: scope || 'old', work: { ensure: () => Promise.reject(), has: () => true },
    $() {}, toast() {}, stands() {}, handingOver: false, startingChat: false, RemoteChatSwitch: async () => '',
    sessionStorage: { getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v), removeItem: k => storage.delete(k) },
  };
  for (const file of ['conversation.js', 'ui/attachment-names.js', 'ui/attach.js'])
    vm.runInNewContext(script(file), context);
  Object.assign(context, context.window);
  const { Picker } = context.RemoteAttach;
  context.RemoteAttach.Picker = class extends Picker {
    constructor(options) {
      return Object.assign(Object.create(Picker.prototype), { items: [], draw: options.changed });
    }
  };
  vm.runInNewContext(slice('let sendingPictures', 'function chatTail')
    + slice('async function reopen(', 'async function inTerminal(') + '\nthis.tray = picker;', context);
  return context;
}
const file = '20261227-123456-abcdef-test.txt';

test('retrying work.ensure restores one copy once', async () => {
  const p = phone('', new Map([['rcli-draft:/chat/:old:attachments', JSON.stringify([file, file])]]));
  p.canPicture();
  await Promise.resolve();
  p.canPicture();
  assert.equal(p.tray.items.length, 1);
});

test('standby sessions do not share attachments', () => {
  const storage = new Map();
  phone('s:claude:first', storage).tray.restore([file]);
  const next = phone('s:claude:second', storage);
  next.canPicture();
  assert.equal(next.tray.items.length, 0);
  const first = phone('s:claude:first', storage);
  first.canPicture();
  assert.equal(first.tray.items.length, 1);
});

test('same-tool model change blocks send during upload', async () => {
  const p = phone();
  p.tray.restore([file]);
  let locked;
  p.tray.upload = async () => { locked = p.handingOver; throw new Error('upload'); };
  await assert.rejects(p.reopen('chat', { model: 'other' }), /upload/);
  assert.equal(locked, true);
  assert.equal(p.handingOver, false);
});
