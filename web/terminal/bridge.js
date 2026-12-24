/* Connects the terminal page to the relay from a browser: reading output, sending input, and the page's menu.
   Inside the Android app, window.RemoteCliNative adds system speech recognition and status-bar colour. The page of a
   conversation run through its tool's structured mode (chat/) is connected by it too: it sets window.TerminalUI to
   itself, and says so by window.ChatPage; a terminal that turns out to be such a conversation is shown there. */
(() => {
  'use strict';
  const id = new URLSearchParams(location.search).get('id') || '';
  const hasTerminalId = /^[a-f0-9]{16,32}$/.test(id);
  const standbySession = !hasTerminalId && window.ChatPage ? (new URLSearchParams(location.search).get('session') || '') : '';
  const native = window.RemoteCliNative || null;
  // Inside the app the look is the app's own, the same for every computer; a browser keeps it per address.
  // The terminal may have a skin of its own there ("termskin"); without one it follows the app's.
  const LOOK = { skin: 'termskin', font: 'font', spacing: 'spacing', cursor: 'cursor', renderer: 'renderer' };
  const store = {
    get(key, fallback) {
      if (native && native.pref && LOOK[key]) { const chosen = native.pref(LOOK[key]) || (key === 'skin' ? native.pref('skin') : ''); if (chosen) return chosen; }
      try { return localStorage.getItem('rcli-' + key) || fallback; } catch (error) { return fallback; }
    },
    set(key, value) {
      if (native && native.setPref && LOOK[key]) native.setPref(LOOK[key], value);
      try { localStorage.setItem('rcli-' + key, value); } catch (error) { /* private window */ }
    } };
  const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
  const ui = () => window.TerminalUI;
  function inputState(state, op, message = '') {
    if (typeof ui().inputState === 'function') ui().inputState(state, op, message);
    else if (message) ui().inputError(message, state === 'retrying' ? '' : op.data || '', op);
  }
  const home = () => { location.replace('../'); };      // the list is one step back, not one more page
  // Opened from a collaboration task's member chip, back leads to that team; from the app's workbench, back there.
  const searchParams = new URLSearchParams(location.search);
  const fromBench = searchParams.get('from') === 'bench';
  const returnList = /^[a-f0-9]{32}$/.test(searchParams.get('returnList') || '') ? searchParams.get('returnList') : '';
  const fromTeam = /^[a-f0-9]{16,32}$/.test(searchParams.get('team') || '') ? searchParams.get('team') : '';
  const returnTab = ['tasks', 'projects', 'together', 'me'].includes(searchParams.get('returnTab') || '') ? searchParams.get('returnTab') : '';
  const rawReturnProject = (searchParams.get('returnProject') || '').trim();
  const returnProject = rawReturnProject && rawReturnProject.length <= 120 ? rawReturnProject : '';
  const teamQuery = () => {
    let tail = fromBench ? '&from=bench' : '';
    if (fromTeam) tail += '&team=' + encodeURIComponent(fromTeam);
    if (returnProject) tail += '&returnProject=' + encodeURIComponent(returnProject);
    else if (returnTab) tail += '&returnTab=' + encodeURIComponent(returnTab);
    if (returnList) tail += '&returnList=' + returnList;
    return tail;
  };
  const leave = () => {
    // a task opened from the card in the conversation that gave it out goes back to that conversation
    if (new URLSearchParams(location.search).get('from') === 'task' && history.length > 1) { history.back(); return; }
    if (fromTeam) {
      let target = '../?' + (returnProject ? 'project=' + encodeURIComponent(returnProject) : 'tab=' + (returnTab || 'together'))
        + '&do=team&item=' + encodeURIComponent(fromTeam);
      if (fromBench) target += '&from=bench';
      location.replace(target);
      return;
    }
    if (fromBench && native && native.home) native.home();
    else if (returnList) location.replace('../?backList=' + returnList);
    else home();
  };
  // Quick tunnels buffer SSE; a held JSON response is delivered without that delay.
  let after = 0, terminal = null, loaded = false, streamed = !location.hostname.endsWith('.trycloudflare.com'), failures = 0, reader = null, run = 0, fetching = false, gone = false;
  let socketMode = typeof WebSocket === 'function', everSocket = false, socket = null, socketTimer = null;
  let retryStep = 0, retryTimer = null;
  const link = { transport: socketMode ? 'websocket' : streamed ? 'sse' : 'http', state: 'connecting', reconnects: 0, lastLatency: null, everConnected: false };
  let lastLinkReport = '', latencyTimer = null, latencyReader = null, latencyRun = 0;

  function scheduleRead(delay) {
    clearTimeout(retryTimer);
    retryTimer = setTimeout(() => { retryTimer = null; read(); }, delay);
  }
  function nextRetryDelay() {
    const delay = Math.min(10000, 1500 * Math.pow(2, retryStep));
    retryStep = Math.min(retryStep + 1, 3);
    return delay;
  }

  function reportLink() {
    const target = ui();
    if (!target || typeof target.connection !== 'function') return;
    const info = { transport: link.transport, state: link.state, reconnects: link.reconnects, lastLatency: link.lastLatency };
    const key = JSON.stringify(info);
    if (key === lastLinkReport) return;
    lastLinkReport = key;
    target.connection(info);
  }
  function startLink(transport) {
    link.transport = transport;
    if (link.state !== 'connected' && link.state !== 'reconnecting') link.state = 'connecting';
    reportLink();
  }
  function connectedLink(transport) {
    link.transport = transport;
    link.state = 'connected';
    link.everConnected = true;
    retryStep = 0;
    reportLink();
    if (!latencyReader && latencyTimer === null) measureLatency();
  }
  function lostLink() {
    if (link.state === 'connected') link.reconnects++;
    link.state = link.everConnected ? 'reconnecting' : 'connecting';
    pauseLatency();
    reportLink();
  }
  function offlineLink() {
    link.state = 'offline';
    pauseLatency();
    reportLink();
  }
  function pauseLatency() {
    latencyRun++;
    clearTimeout(latencyTimer); latencyTimer = null;
    if (latencyReader) { latencyReader.abort(); latencyReader = null; }
  }
  // This endpoint responds immediately. Output long-polls deliberately wait and cannot measure a round trip.
  async function measureLatency() {
    if (gone || document.hidden || link.state !== 'connected') return;
    const mine = latencyRun, startedAt = Date.now(), control = new AbortController();
    latencyReader = control;
    const timer = setTimeout(() => control.abort(), 5000);
    try {
      const reply = await fetch('../api/session', { credentials: 'same-origin', cache: 'no-store', signal: control.signal });
      const result = await reply.json();
      if (mine !== latencyRun) return;
      if (reply.ok && result.signed_in) { link.lastLatency = Math.max(0, Date.now() - startedAt); reportLink(); }
      else if (reply.ok && result.signed_in === false) { offlineLink(); home(); }
    } catch (error) { /* the output connection, not a measurement, determines whether the terminal is connected */ }
    finally {
      clearTimeout(timer);
      if (mine === latencyRun) {
        latencyReader = null;
        latencyTimer = setTimeout(() => { latencyTimer = null; measureLatency(); }, 20000);
      }
    }
  }

  async function post(payload) {
    const control = new AbortController(), timer = setTimeout(() => control.abort(), 20000);
    try {
      const reply = await fetch('../api/terminal', { method: 'POST', credentials: 'same-origin', signal: control.signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      let body = {};
      try { body = await reply.json(); } catch (error) { /* not JSON */ }
      if (reply.status === 401) { home(); throw new Error('请重新输入访问密码'); }
      return { status: reply.status, body };
    } finally { clearTimeout(timer); }
  }

  // ---- output: a WebSocket, then a kept-open response or held requests when needed
  function receive(item, pushed = false) {
    if (item.terminal && item.terminal.form === 'chat' && !window.ChatPage) { gone = true; hangUp(); location.replace('../chat/' + location.search); return; }
    terminal = item.terminal;
    if (streamed || pushed) after = item.after;
    ui().receive(item);
  }
  function resetPending() {
    for (const op of queue) { clearTimeout(op.timer); op.inFlight = false; if (op.sent) inputState('retrying', op); }
  }
  function connectSocket() {
    if (gone || !loaded || document.hidden || socket) return;
    const mine = ++run;
    startLink('websocket');
    const startedAt = Date.now();
    let channel;
    try { channel = new WebSocket(new URL('../api/terminal/ws?terminal=' + id + '&after=' + after, location.href).href.replace(/^http/, 'ws')); }
    catch (error) { socketMode = false; return read(); }
    socket = channel;
    let got = false;
    function failed(event) {
      if (mine !== run) return;
      clearTimeout(socketTimer);
      // The relay renews an established socket after an hour with a normal "going away" close.
      if (!(got && event && event.code === 1001 && Date.now() - startedAt >= 3500000)) lostLink();
      run++; socket = null; resetPending();
      if (event && event.code === 1008) return home();
      // An older relay or a proxy without WebSocket support uses the HTTP interfaces.
      if (!got) socketMode = false;
      if (!document.hidden) scheduleRead(got ? 300 : 0);
      flush();
    }
    channel.onclose = failed;
    socketTimer = setTimeout(() => { if (!got && mine === run) { failed(); channel.close(); } }, 4000);
    channel.onopen = () => { if (mine === run) flush(); };
    channel.onmessage = event => {
      if (mine !== run) return;
      let item;
      try { item = JSON.parse(event.data); } catch (error) { channel.close(); return; }
      if (item.t === 'out') { got = true; everSocket = true; clearTimeout(socketTimer); connectedLink('websocket'); receive(item, true); }
      else if (item.t === 'ack') {
        const at = queue.findIndex(op => op.id === item.id);
        if (at < 0) return;
        const op = queue[at];
        clearTimeout(op.timer);
        if (item.status >= 500) { socketMode = false; channel.close(); return; }
        queue.splice(at, 1);
        if (item.status !== 200 || item.state === 'error') ui().inputError(item.error || '操作没有执行', op.data || '', op);
        else inputState('accepted', op);
        flush();
      }
    };
  }
  function problem() { ui().error('读取失败，正在重连；电脑上的终端会继续运行'); }
  async function stream() {
    if (gone || !loaded || reader || document.hidden) return;
    const mine = ++run;
    startLink('sse');
    const startedAt = Date.now();
    let got = 0, status = 0, completed = false;
    const control = new AbortController();
    reader = control;
    let buffered = false;
    const firstLineTimer = setTimeout(() => { if (!got) { buffered = true; control.abort(); } }, 4000);
    try {
      const reply = await fetch('../api/terminal/stream?terminal=' + id + '&after=' + after, { credentials: 'same-origin', signal: control.signal, headers: { Accept: 'text/event-stream' } });
      status = reply.status;
      if (status === 200 && reply.body) {
        const body = reply.body.getReader(), text = new TextDecoder();
        let rest = '';
        for (;;) {
          const { value, done } = await body.read();
          if (done || mine !== run) { completed = done; break; }
          rest += text.decode(value, { stream: true });
          let at;
          while ((at = rest.indexOf('\n')) >= 0) {
            const line = rest.slice(0, at); rest = rest.slice(at + 1);
            if (line.startsWith('data:')) { got++; clearTimeout(firstLineTimer); if (got === 1) connectedLink('sse'); receive(JSON.parse(line.slice(5))); }
          }
        }
      } else if (status === 400) { let body = {}; try { body = await reply.json(); } catch (error) { /* not JSON */ } ui().error(body.error || '终端已不存在'); gone = true; }
    } catch (error) { /* reconnect below */ }
    clearTimeout(firstLineTimer);
    if (mine !== run) return;
    reader = null;
    if (gone) { offlineLink(); return; }
    if (status === 401) return home();
    failures = got ? 0 : buffered ? 2 : failures + 1;
    if (!(got && completed && Date.now() - startedAt >= 50000)) lostLink();
    if (failures >= 2) { streamed = false; return held(); }
    if (!got) problem();
    if (!document.hidden) scheduleRead(got ? 30 : nextRetryDelay());
  }
  async function held() {
    if (gone || !loaded || fetching || document.hidden) return;
    fetching = true;
    startLink('http');
    const mine = ++run, control = new AbortController();
    reader = control;
    const timer = setTimeout(() => control.abort(), 30000);
    try {
      const reply = await fetch('../api/terminal?terminal=' + id + '&after=' + after + '&wait=20', { credentials: 'same-origin', signal: control.signal });
      if (mine !== run) return;
      if (reply.status === 401) return home();
      const item = await reply.json();
      if (mine !== run) return;
      if (!reply.ok) throw new Error(item.error || '');
      fetching = false; reader = null;
      connectedLink('http');
      receive(item);
    } catch (error) { if (mine === run) { fetching = false; reader = null; lostLink(); problem(); if (!document.hidden) scheduleRead(nextRetryDelay()); } }
    finally { clearTimeout(timer); }
  }
  function read() { if (!hasTerminalId) return; if (socketMode) connectSocket(); else if (streamed) stream(); else held(); }
  function hangUp() {
    run++; fetching = false; clearTimeout(socketTimer); clearTimeout(retryTimer); retryTimer = null; pauseLatency();
    if (socket) { socket.close(); socket = null; resetPending(); }
    if (reader) { reader.abort(); reader = null; }
    if (document.hidden) { link.state = 'paused'; reportLink(); }
  }
  function resume() {
    if (gone || !loaded || document.hidden) return;
    retryStep = 0;
    // A brief outage during backgrounding or Wi-Fi/5G handoff should not lock the session off WebSocket forever.
    if (everSocket && !socketMode) socketMode = true;
    read();
  }
  document.addEventListener('visibilitychange', () => { if (document.hidden) hangUp(); else resume(); });
  if (typeof addEventListener === 'function') addEventListener('online', () => {
    if (gone || !loaded || document.hidden) return;
    retryStep = 0;
    if (everSocket && !socketMode) socketMode = true;
    if (link.state !== 'connected' || (everSocket && link.transport !== 'websocket')) { hangUp(); read(); }
  });

  // ---- input: ordered WebSocket messages; HTTP fallback sends one request at a time
  const queue = [];
  let sending = false;
  function enqueue(op) {
    Object.assign(op, { id: op.id || newId(), terminal: id });
    op.at = Date.now();
    const last = queue[queue.length - 1];
    if (last && !last.sent && op.action === 'input' && last.action === 'input' && last.data.length + op.data.length <= 8000) last.data += op.data;
    else queue.push(op);
    flush();
  }
  async function flush() {
    if (sending || !queue.length) return;
    if (socketMode) {
      if (!socket || socket.readyState !== WebSocket.OPEN) return;
      for (const op of [...queue]) {
        if (op.inFlight) continue;
        if (Date.now() - op.at > 110000) { queue.splice(queue.indexOf(op), 1); inputState(op.sent ? 'unknown' : 'rejected', op, '发送超时，请确认终端画面后重试'); continue; }
        op.sent = true; op.inFlight = true;
        const { at, sent, inFlight, timer, ...payload } = op;
        const channel = socket;
        try { channel.send(JSON.stringify(payload)); }
        catch (error) { channel.close(); return; }
        op.timer = setTimeout(() => { if (socket === channel) channel.close(); }, 20000);
      }
      return;
    }
    const op = queue[0];
    if (Date.now() - op.at > 110000) { queue.shift(); inputState(op.sent ? 'unknown' : 'rejected', op, '发送超时，请确认终端画面后重试'); return flush(); }
    sending = true; op.sent = true;
    let message = '', again = false;
    try {
      const { at, sent, inFlight, timer, ...payload } = op;
      const { status, body } = await post(payload);
      if (status !== 200 || body.state === 'error') { message = body.error || '操作没有执行'; again = status >= 500; }
    } catch (error) { again = true; message = '发送失败，正在重连'; }
    sending = false;
    if (!again) queue.shift();
    if (again) inputState('retrying', op, message);
    else if (message) ui().inputError(message, op.data || '', op);
    else inputState('accepted', op);
    if (again) setTimeout(flush, 1000); else flush();
  }

  // ---- menu: what the terminal is, what is done with its conversation (handed to another AI, asked at a time), its
  // name, and how it is shown. Each opens as a page of the same sheet (../ui/sheet.js, ../ui/work.js).
  const TOOLS = { claude: 'Claude Code', codex: 'Codex', agy: 'Antigravity CLI', opencode: 'OpenCode', qoder: 'Qoder', cline: 'Cline', pi: 'Pi', omp: 'OMP', shell: '终端' };
  let work = null;
  const say = text => { const t = ui(); if (t && t.notice) t.notice(text); else if (t) t.error(text); };
  const worker = () => work || (work = window.RemoteWork.forPage('../', say));
  async function again() {
    // (an Antigravity CLI conversation is gone on with as a conversation; its screen in a terminal is not)
    if (!terminal || terminal.state !== 'closed' || terminal.tool === 'shell' || (terminal.tool === 'agy' && terminal.form !== 'chat')) return;
    const start = { action: 'start', id: newId(), tool: terminal.tool, dir: terminal.dir };
    if (terminal.session) start.session = terminal.session;
    start.history = false;
    if (terminal.form === 'chat') start.form = 'chat';
    try {
      const { status, body } = await post(start);
      if (status !== 200) throw new Error(body.error || '没有打开');
      location.replace('?id=' + body.terminal + teamQuery());
    } catch (error) { ui().error(error.message); }
  }
  // The files of the project this terminal works in. The terminal goes on running on the computer; the back arrow
  // of the file pages, or the phone's back key, leads here again.
  function files() { if (terminal) location.href = '../files/?dir=' + encodeURIComponent(terminal.dir) + '&from=terminal'; }
  const agyShell = t => {
    if (!t || t.tool !== 'shell') return false;
    if (/^Antigravity CLI(?:\s|$|·)/.test(t.title || '')) return true;
    try { const list = JSON.parse(sessionStorage.getItem('agy-shell-ids') || '[]'); return Array.isArray(list) && list.includes(t.id); } catch (error) { return false; }
  };
  const displayTool = t => !t ? 'shell' : agyShell(t) ? 'agy' : t.tool;
  const of = () => ({ id: terminal.session || '', tool: terminal.tool, title: terminal.title || TOOLS[displayTool(terminal)], dir: terminal.dir || '', terminal: id });
  // a conversation of a tool the computer knows how to hand over and ask: Claude Code and Codex (and on Linux a few more)
  const talks = () => !!terminal && !['shell', 'agy'].includes(displayTool(terminal));
  function menuPage() {
    const kit = window.RemoteSheet.ui;
    let refreshed = false;
    return { title: '终端', build(p) {
      if (!refreshed && talks()) {
        refreshed = true;
        worker().fresh().then(p.refresh);
      }
      const shown = displayTool(terminal);
      const closed = terminal.state === 'closed', glyph = shown === 'claude' || shown === 'codex' || shown === 'agy' ? shown : 'term';
      const tint = shown === 'claude' ? 'claude' : shown === 'agy' ? 'agy' : shown === 'shell' ? 'good' : 'codex';
      const transportLabels = { websocket: 'WebSocket', sse: 'SSE', http: 'HTTP' };
      const connSummary = closed ? '已结束' : link.state === 'connected'
        ? ('已连接 · ' + (transportLabels[link.transport] || link.transport) + (Number.isFinite(link.lastLatency) ? ' ' + Math.round(Math.max(0, link.lastLatency)) + 'ms' : '') + (link.reconnects > 0 ? ' · 重连 ' + link.reconnects + ' 次' : ''))
        : link.state === 'reconnecting' ? '正在重连' : link.state === 'offline' ? '已断开' : '正在连接';
      p.body.append(kit.who({ icon: glyph, tint, title: terminal.title || TOOLS[shown] || '终端',
        line: (TOOLS[shown] || shown) + (terminal.dir ? ' · ' + terminal.dir : '') + ' · ' + connSummary, state: closed ? 'var(--muted)' : link.state === 'connected' ? 'var(--good)' : link.state === 'offline' ? 'var(--bad)' : 'var(--busy)' }));
      const why = !talks() ? '终端里没有 AI 对话' : !terminal.session ? '对话开始后才能使用' : '';
      p.body.append(kit.tiles([
        { id: 'menu-schedule', icon: 'clock', tint: 'time', label: '定时提问', why: why || (closed ? '终端已结束，先继续这个对话' : ''), say, act: () => worker().schedules(p.sheet, of()) },
        { id: 'menu-files', icon: 'folder', tint: 'file', label: '项目文件', say, act: () => { p.sheet.close(null, true); files(); } },
        { id: 'menu-copy', icon: 'copy', tint: 'copy', label: '选择文字', say, act: () => { p.sheet.close(null); ui().selectText(); } }]));
      const rows = [kit.row({ icon: 'pen', tint: 'muted', label: '重命名', value: terminal.title || '', go: () => p.sheet.push(renamePage()) })];
      if (talks() && terminal.session && worker().has('work') && worker().takersOf(terminal.session).length > 0) {
        rows.push(kit.row({ icon: 'hand', tint: 'muted', id: 'menu-forward', label: '转发给其他对话', detail: '把当前进展摘要发给另一段开着的对话', go: () => worker().handoff(p.sheet, of()) }));
      }
      if (closed && talks()) rows.push(kit.row({ icon: 'play', tint: 'good', label: terminal.session ? '继续这个对话' : '重新新建对话', act: () => { p.sheet.close(null, true); again(); } }));
      // the same conversation as a chat again: the computer ends this screen and goes on with it in one step (`reopen`)
      if (!closed && (shown === 'claude' || shown === 'codex') && worker().has('reopen')) rows.push(kit.row({ icon: 'chat', tint: shown, label: '以对话方式继续',
        detail: terminal.session ? '' : '对话开始后才能切换', act: async () => {
          if (!terminal.session) return;
          p.sheet.close(null, true);
          try {
            const { status, body } = await post({ action: 'start', id: newId(), tool: terminal.tool, dir: terminal.dir, form: 'chat', reopen: id });
            if (status !== 200) throw new Error(body.error || '没有切换');
            location.replace('../chat/?id=' + body.terminal + teamQuery());
          } catch (error) { ui().error(error.message); }
        } }));
      p.body.append(kit.section('终端', kit.group(...rows)));
      const skins = window.RemoteCliSkins, follows = !!(native && native.pref && native.setPref) && !native.pref('termskin');
      const storedSkin = store.get('skin', 'paper');
      const skin = skins[storedSkin] || skins.paper, dom = store.get('renderer', 'webgl') === 'dom';
      const skinLabel = follows ? '跟随 App' : storedSkin === 'auto' ? '跟随系统' : skin.name;
      const t = ui(), sizes = t.fontSizes ? t.fontSizes() : [];
      const show = [kit.row({ icon: 'look', tint: 'look', label: '外观', value: skinLabel, go: () => p.sheet.push(lookPage()) })];
      if (sizes.length) show.push(kit.row({ label: '字号', end: kit.stepper(t.fontSize(), { min: sizes[0], max: sizes[sizes.length - 1], step: sizes[1] - sizes[0], label: '字号' }, size => t.setFontSize(size)) }));
      show.push(kit.row({ label: '行距', end: kit.seg(t.spacings().map(s => [s.key, s.name]), (t.spacings().find(s => s.current) || {}).key, key => { store.set('spacing', key); t.setSpacing(key); }, { label: '行距' }) }));
      if (t.cursors && t.setCursorStyle) show.push(kit.row({ label: '光标', end: kit.seg(t.cursors().map(c => [c.key, c.name]), (t.cursors().find(c => c.current) || {}).key, key => t.setCursorStyle(key), { label: '光标' }) }));
      show.push(kit.row({ label: '兼容绘制', detail: '画面空白或花屏时打开', end: kit.toggle(dom, on => { store.set('renderer', on ? 'dom' : 'webgl'); setTimeout(() => location.reload(), 220); }, '兼容绘制') }));
      p.body.append(kit.section('显示', kit.group(...show)));
      if (!closed) p.body.append(kit.group(kit.row({ label: '结束终端', danger: true, act: () => p.sheet.push(kit.confirm({ title: '结束终端', text: '正在运行的任务会被中断。对话保存在电脑上，可以从历史对话继续。', label: '结束终端', kind: 'danger', act: sheet => { sheet.close(null); enqueue({ action: 'close' }); } })) })));
    } };
  }
  function renamePage() {
    const kit = window.RemoteSheet.ui;
    return { title: '重命名', build(p) {
      const box = kit.input({ id: 'terminal-name', value: terminal.title || '', max: 60, label: '终端名称' });
      setTimeout(() => { box.focus(); box.select(); }, 280);
      const save = kit.go('保存', async () => {
        const title = box.value.trim();
        if (!title) throw new Error('请写下名称');
        const { status, body } = await post({ action: 'rename', id: newId(), terminal: id, title });
        if (status !== 200) throw new Error(body.error || '没有保存');
        terminal.title = title;
        p.sheet.goBack();
      }, { busy: '正在保存…', id: 'rename-save' });
      box.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); save.button.click(); } });
      p.body.append(box);
      p.foot.append(...save.nodes);
    } };
  }
  function lookPage() {
    const kit = window.RemoteSheet.ui;
    return { title: '终端外观', build(p) {
      const skins = window.RemoteCliSkins, canFollow = !!(native && native.pref && native.setPref), follows = canFollow && !native.pref('termskin');
      const currentKey = store.get('skin', 'paper');
      const list = Object.keys(skins).map(key => { const k = skins[key]; return { key, name: k.name, bg: k.t.background, bubble: (k.chat && k.chat.userBg) || k.accentSoft, termBg: k.t.background, ink: k.t.foreground, muted: k.muted, accent: k.accent, current: !follows && key === currentKey }; });
      list.unshift({ key: 'auto', name: '跟随系统', follow: true, current: !follows && currentKey === 'auto' });
      if (canFollow) list.unshift({ key: 'app', name: '跟随 App', follow: true, current: follows });
      p.body.append(kit.swatches(list, key => {
        if (key === 'app') { native.setPref('termskin', 'app'); ui().setSkin(store.get('skin', 'paper')); return; }
        store.set('skin', key); ui().setSkin(key);
      }));
    } };
  }
  function menu() {
    if (!terminal) return;
    if (!window.RemoteSheet) return;
    // what the computer offers decides some rows (`reopen`): its list is read first, once in a while
    const open = () => window.RemoteSheet.open(menuPage(), '终端选项');
    if (talks()) worker().ensure().then(open, open); else open();
  }

  // ---- speech: the app's system recognizer, else the browser's where it has one
  window.RemoteCliDictated = text => ui().dictated(String(text || ''));
  function voice() {
    if (native && native.voice) return native.voice();
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) return ui().error('这个浏览器没有语音识别，请用输入法的语音键');
    const listener = new Recognition();
    listener.lang = navigator.language || 'zh-CN';
    listener.onresult = event => ui().dictated(event.results[0][0].transcript);
    listener.onerror = () => ui().error('没有听清，请再试一次或用输入法的语音键');
    listener.start();
  }

  window.ProjectTerminal = {
    ready() { loaded = true; reportLink(); if (!hasTerminalId) { if (standbySession) return; return home(); } read(); },
    rendered(cursor) { if (socketMode || streamed) return; after = Number(cursor) || after; setTimeout(read, 0); },
    close: leave,
    voice,
    skin: () => store.get('skin', 'paper'),
    renderer: () => store.get('renderer', 'webgl'),
    spacing: () => store.get('spacing', 'cozy'),
    cursor: () => store.get('cursor', 'block'),
    saveCursor(style) { if (['block', 'bar', 'underline'].includes(style)) store.set('cursor', style); },
    chrome(color) {
      if (!/^#[0-9a-fA-F]{6}$/.test(color)) return;
      let meta = document.querySelector('meta[name="theme-color"]');
      if (!meta) { meta = document.createElement('meta'); meta.name = 'theme-color'; document.head.append(meta); }
      meta.content = color;
      if (native && native.chrome) native.chrome(color);
    },
    input(data) { if (data && data.length <= 16000) enqueue({ action: 'input', data }); },
    // any other operation on this terminal (a conversation's say, stop, answer, close); its id is kept where it has one
    send(op) { enqueue(Object.assign({}, op)); },
    post,
    resize(size) { try { const s = JSON.parse(size); enqueue({ action: 'resize', cols: s.cols, rows: s.rows }); } catch (error) { /* ignore */ } },
    menu,
    files,
    again,
    teamQuery,
    fontSize: () => Number(store.get('font', '13')),
    saveFontSize(size) { if (size >= 9 && size <= 20) store.set('font', String(size)); }
  };
})();
