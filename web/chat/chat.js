/* A conversation that the computer runs through its tool's structured mode (Claude Code's stream-json, Codex's
   app-server; docs/PROTOCOL.md, "Chats"). To the relay it is a terminal whose output is not a screen but the
   conversation's events, one JSON object a line: what is said as it is written, each step as it starts with what it
   prints and how it ended, what it asks, how it stands. This page draws them as a conversation and sends what is
   said, a stop and an answer straight to the tool. ../terminal/bridge.js keeps the connection, as for a terminal. */
(() => {
  'use strict';
  window.ChatPage = true;
  const $ = id => document.getElementById(id);
  const native = window.RemoteCliNative || null;
  const bridge = () => window.ProjectTerminal;
  const TOOLS = { claude: 'Claude Code', codex: 'Codex', agy: 'Antigravity CLI', gemini: 'Gemini CLI', opencode: 'OpenCode', cursor: 'Cursor', cline: 'Cline', kiro: 'Kiro CLI', copilot: 'GitHub Copilot', pi: 'Pi', omp: 'OMP' };
  const CHAT_TOOLS = Object.keys(TOOLS);
  const iconOf = tool => ['claude', 'codex', 'agy'].includes(tool) ? tool : 'spark';
  const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');

  // ---- the look: the app's, as on the list pages (app.js)
  const LOOK = ['skin', 'text', 'readfont', 'readsize', 'readline'];
  const saved = (key, fallback) => {
    if (native && native.pref && LOOK.includes(key)) { const chosen = native.pref(key); if (chosen) return chosen; }
    try { return localStorage.getItem('rcli-' + key) || fallback; } catch (error) { return fallback; }
  };
  const keep = (key, value) => {
    if (native && native.setPref && LOOK.includes(key)) native.setPref(key, value);
    try { localStorage.setItem('rcli-' + key, value); } catch (error) { /* private window */ }
  };
  const TEXT = { small: '14px', normal: '15.5px', large: '17px', larger: '19px' };
  const READ = {
    readfont: [{ sans: 'inherit', serif: '"Noto Serif SC", "Source Han Serif SC", "Songti SC", SimSun, serif', mono: 'ui-monospace, "Cascadia Mono", Consolas, monospace' }, 'sans', '--read-font'],
    readsize: [{ small: '.84rem', normal: '.95rem', large: '1.04rem', larger: '1.18rem' }, 'normal', '--read-size'],
    readline: [{ tight: '1.45', normal: '1.62', loose: '1.9' }, 'normal', '--read-line'] };
  function paint() {
    const skin = window.RemoteCliPaint(saved('skin', 'paper'));
    Object.keys(READ).forEach(key => { const [choices, usual, name] = READ[key]; document.documentElement.style.setProperty(name, choices[saved(key, usual)] || choices[usual]); });
    document.documentElement.style.fontSize = TEXT[saved('text', 'normal')] || TEXT.normal;
    const shade = (skin.chat && skin.chat.bg) || skin.bg || skin.t.background;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = shade;
    if (native && native.chrome) native.chrome(shade);
    if (window.RemoteCliPainted) window.RemoteCliPainted();
  }
  if (window.RemoteCliOnSystemTheme) window.RemoteCliOnSystemTheme(paint);

  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    Object.keys(props || {}).forEach(key => {
      if (key === 'html') node.innerHTML = props.html;
      else if (key.startsWith('aria')) node.setAttribute('aria-' + key.slice(4).toLowerCase(), props[key]);
      else node[key] = props[key];
    });
    children.forEach(child => { if (child !== '' && child != null) node.append(child); });
    return node;
  }
  let toastTimer = 0;
  function toast(text) {
    const box = $('toast');
    clearTimeout(toastTimer);
    box.textContent = text; box.hidden = !text;
    if (text) toastTimer = setTimeout(() => { box.hidden = true; }, 3200);
  }
  const base = path => String(path || '').split(/[\\/]/).filter(Boolean).pop() || '';
  // how long it has been at work, in words: 35 秒, 2 分 05 秒, 1 小时 03 分
  const worked = ms => {
    const s = Math.max(0, Math.floor(ms / 1000)), two = n => String(n).padStart(2, '0');
    return s >= 3600 ? Math.floor(s / 3600) + ' 小时 ' + two(Math.floor(s / 60) % 60) + ' 分' : s >= 60 ? Math.floor(s / 60) + ' 分 ' + two(s % 60) + ' 秒' : s + ' 秒';
  };
  // when a message was said: the hour on the day itself, the date before it on another
  const clockOf = at => {
    if (!at) return '';
    const d = new Date(at), now = new Date(), two = n => String(n).padStart(2, '0');
    const hour = two(d.getHours()) + ':' + two(d.getMinutes());
    return d.toDateString() === now.toDateString() ? hour : (d.getMonth() + 1) + '/' + d.getDate() + ' ' + hour;
  };
  const icon = (name, size) => RemoteSheet.ui.icon(name, size);

  // ---- Markdown, as the conversation window sets it: no links, pictures, forms or styles of its own
  let rich = null;
  const need = name => new Promise((done, failed) => document.head.append(el('script', { src: '../files/vendor/' + name, onload: done, onerror: failed })));
  function richText() {
    if (!rich) rich = Promise.all([need('marked.min.js'), need('purify.min.js')]).then(() => !!(window.marked && window.DOMPurify), () => false);
    return rich;
  }
  let canRich = false;
  function setText(node, text, writing) {
    reader.paint(node, () => renderText(node, text, writing));
  }
  function renderText(node, text, writing) {
    const mode = canRich && !(writing && text.length > 24000);
    if (node.readText === text && node.readRich === mode) return;
    node.readText = text; node.readRich = mode;
    // a long answer is set as plain text while it is written, and in full once it is
    node.classList.toggle('md', mode);
    node.classList.toggle('plain', !mode);
    if (!mode) { node.style.whiteSpace = 'pre-wrap'; node.textContent = text; return; }
    node.style.whiteSpace = '';
    node.innerHTML = DOMPurify.sanitize(RemoteReplyMarkdown.parse(text),
      { FORBID_TAGS: ['style', 'form', 'button', 'textarea', 'select', 'input', 'img', 'iframe', 'video', 'audio'], FORBID_ATTR: ['style', 'src'] });
    RemoteReplyMarkdown.typeset(node);
    RemoteReplyMarkdown.codeHeads(node);
    node.querySelectorAll('table').forEach(table => { const wrap = el('div', { className: 'wide' }); table.replaceWith(wrap); wrap.append(table); });
    // links are not followed from here: one to a file of the project opens it in the project's files, any other is its words
    node.querySelectorAll('a').forEach(a => {
      const path = inProject(a.getAttribute('href') || '');
      a.replaceWith(path ? fileRef(a.textContent, path) : el('span', { textContent: a.textContent }));
    });
    node.querySelectorAll(':not(pre) > code').forEach(code => {
      const path = namesFile(code.textContent) && inProject(code.textContent);
      if (!path) return;
      // an absolute path is shown as the project names it, with the line it points to
      if (/^([A-Za-z]:)?[\\/]/.test(code.textContent)) code.textContent = path + (/(:\d+){1,2}$/.exec(code.textContent) || [''])[0];
      code.classList.add('file-ref'); code.dataset.path = path; code.title = path;
      code.prepend(el('span', { className: 'file-mark', html: icon('file', 14) }));
    });
  }
  // Inline code that is a file: a path with a folder in it ('src/a.js:12'), or a bare name of a common kind of file
  // ('README.md'), but not the name of a library ('Node.js').
  const KINDS = /\.(md|txt|js|mjs|cjs|ts|tsx|jsx|py|r|rmd|qmd|ipynb|cs|java|kt|swift|go|rs|c|h|cpp|json|ya?ml|toml|csv|tsv|xlsx?|docx?|pptx?|pdf|html?|css|sh|ps1|bat|sql|xml|log|tex|bib)(:\d+){0,2}$/i;
  const namesFile = words => /^[^\s`'"<>|*?]+$/.test(words) && !/^[a-z][\w+.-]*:\/\//i.test(words) &&
    (/[\\/][^\\/]/.test(words) || (KINDS.test(words) && !/^[A-Z][a-z]+\.js$/.test(words)));
  // A path the answer names, as the project's files page finds it ('src/a.js'), or '' where it is not in the project.
  function inProject(given) {
    if (!terminal || !terminal.dir) return '';
    let path = String(given).trim().replace(/^file:\/\/\/?/, '').replace(/#L?\d.*$/, '').replace(/:\d+(:\d+)?$/, '').replace(/\\/g, '/');
    try { path = decodeURIComponent(path); } catch (error) { /* as written */ }
    if (!path || /^[a-z][\w+.-]*:\/\//i.test(path) || /^(mailto|tel|data|javascript):/i.test(path) || path.startsWith('#')) return '';
    const folder = String(terminal.folder || projectRoot).replace(/\\/g, '/').replace(/\/+$/, '');
    if (/^([A-Za-z]:)?\//.test(path)) {
      if (!folder || path.toLowerCase().indexOf(folder.toLowerCase() + '/') !== 0) return '';
      path = path.slice(folder.length + 1);
    }
    path = path.replace(/^\.\//, '');
    return path && !path.split('/').includes('..') && !path.endsWith('/') ? path : '';
  }
  // Where the project lies on the computer, from its list of projects: absolute paths in answers are read against it.
  let projectRoot = '';
  function knowRoot(data) {
    const found = data && terminal && terminal.dir ? ((data.device && data.device.projects) || []).find(p => p.name === terminal.dir) : null;
    if (!found || !found.path || found.path === projectRoot) return;
    projectRoot = found.path;
    reader.change(() => said.querySelectorAll('.text.md').forEach(node => {
      const text = node.readText;
      if (typeof text !== 'string') return;
      node.readText = null;
      renderText(node, text, node.classList.contains('writing'));
    }));
  }
  function fileRef(text, path) {
    const ref = el('span', { className: 'file-ref', title: path }, el('span', { className: 'file-mark', html: icon('file', 14) }), text || base(path));
    ref.dataset.path = path;
    return ref;
  }
  function openFile(path) {
    const at = path.lastIndexOf('/');
    location.href = '../files/?dir=' + encodeURIComponent(terminal.dir) + '&from=terminal' + (at > 0 ? '&path=' + encodeURIComponent(path.slice(0, at)) : '') + '&file=' + encodeURIComponent(path.slice(at + 1));
  }

  const CHAT_FEATURES = {
    claude: 'chat', codex: 'chat', agy: 'chat-agy',
    gemini: 'chat-gemini', opencode: 'chat-opencode', cursor: 'chat-cursor',
    cline: 'chat-cline', kiro: 'chat-kiro', copilot: 'chat-copilot', pi: 'chat-pi', omp: 'chat-omp'
  };
  const chatFeatureOk = (tool, dev) => {
    if (!tool || !CHAT_TOOLS.includes(tool)) return false;
    if (!dev) return true;
    const features = dev.features || [];
    const req = CHAT_FEATURES[tool] || 'chat';
    if (!features.includes('chat') || !features.includes(req)) return false;
    return !Array.isArray(dev.tools) || dev.tools.includes(tool);
  };
  const urlParams = new URLSearchParams(location.search);
  const idParam = urlParams.get('id') || '';
  const standbySessionParam = !/^[a-f0-9]{16,32}$/.test(idParam) ? (urlParams.get('session') || '').trim() : '';
  const standbyToolParam = standbySessionParam ? (urlParams.get('tool') || '').trim() : '';
  const standbyDirParam = standbySessionParam ? (urlParams.get('dir') || '').trim() : '';
  const standbyTitleParam = standbySessionParam ? (urlParams.get('title') || '').trim() : '';
  let standbyMode = !!standbySessionParam, standbyCanChat = chatFeatureOk(standbyToolParam, null), startingChat = false, standbyMetaPromise = null;
  // ---- what was said: the items by their id, in the order they came
  const said = $('said');
  const childBar = $('child-bar'), childBarSummary = $('child-bar-summary'), childList = $('child-list'), parentBar = $('parent-bar');
  const reader = new RemoteConversation.Reader(said);
  const draftScope = standbyMode ? 's:' + standbyToolParam + ':' + standbySessionParam : idParam;
  const draft = new RemoteConversation.Draft(location.pathname + ':' + draftScope);
  const deliveryStore = scope => new RemoteConversation.Draft(scope.key + ':delivery');
  const pendingStore = deliveryStore(draft);
  let terminal = null, device = { online: true }, rest = '', items = new Map(), asks = new Map();
  let state = 'starting', workingMode = '', since = 0, compactSince = 0, lastEnd = '', writing = '', lastError = '', drawn = false;
  const mine = new Map();        // what was written here and not given back yet, by the number it was sent under
  try {
    const pending = JSON.parse(pendingStore.get() || '[]');
    if (Array.isArray(pending)) pending.forEach(p => {
      if (p && /^[a-f0-9]{32}$/.test(p.id) && typeof p.text === 'string' && typeof p.draft === 'string' && p.draft.length <= 8000) {
        const pictures = Array.isArray(p.pictures) ? p.pictures.filter(name => RemoteAttach.NAME.test(name)).slice(0, RemoteAttach.MOST) : [];
        mine.set(p.id, { id: p.id, text: p.text, draft: p.draft, pictures, sentAt: p.sentAt, state: ['accepted', 'rejected'].includes(p.state) ? p.state : 'unknown', error: p.error || '', node: null });
      }
    });
  } catch (error) { /* an unreadable receipt does not prevent the conversation from loading */ }
  function saveMine() {
    const rows = Array.from(mine.values(), ({ id, text, draft, pictures, sentAt, state, error }) => ({ id, text, draft, pictures, sentAt, state, error }));
    pendingStore.set(rows.length ? JSON.stringify(rows) : '');
  }
  const OUT_MOST = 200000;

  function clear() {
    items = new Map(); asks = new Map(); rest = ''; writing = ''; lastEnd = '';
    state = 'starting'; workingMode = ''; since = compactSince = 0; lastError = ''; lastSeenPhase = '';
    reader.deferred.clear();
    lastWords = null; blankTurn = false;
    tasks.clear();
    dirty.clear();
    expandedAsks.clear();
    answering.clear();
    $('asks').replaceChildren();
    $('asks').hidden = true;
    said.replaceChildren();
    mine.forEach(p => { p.node = null; });
    if (childBar) childBar.hidden = true;
    if (parentBar) parentBar.hidden = true;
  }
  // What the user said: the words, then the pictures the computer named in lines of their own (ui/attach.js).
  const HANDOVER_SEP = '\n\n【现在的要求】\n';
  function shownUserText(text) {
    const raw = String(text || '');
    if (!raw.startsWith('【对话交接】')) return raw;
    const at = raw.indexOf(HANDOVER_SEP);
    return at >= 0 ? raw.slice(at + HANDOVER_SEP.length) : raw;
  }
  // What Remote AI brought back from the tasks this conversation gave out: folded, it is not the user's words.
  const RELAYED = /^【子任务(结果|提问)】/;
  function relayedNode(text) {
    const kind = RELAYED.exec(text)[1];
    const body = el('div', { className: 'text md', hidden: true });
    const head = el('button', { type: 'button', ariaExpanded: 'false' }, el('span', { className: 'mark', ariaHidden: 'true', html: icon('many', 16) }),
      el('span', { className: 'what', textContent: kind === '结果' ? '子任务的结果已送回' : '子任务在等回答' }), chev());
    let expanded = false;
    const show = open => {
      if (open && !body.readText) setText(body, text, false);
      body.hidden = !open; head.setAttribute('aria-expanded', String(open)); node.classList.toggle('shut', !open);
    };
    const node = el('div', { className: 'relayed shut' }, head, body);
    node.findText = text;
    if (kind === '结果') {
      const parts = text.split(/^## 子任务 ([a-f0-9]{8})（/gm);
      node.results = parts.filter((_, i) => i % 2).map((id, i) => ({ id, text: parts[2*i+2].split('\n').slice(1).join('\n').trim() }));
    }
    node.showMatch = active => show(active || expanded);
    head.onclick = () => { expanded = body.hidden; show(expanded); };
    return node;
  }
  // Keep a small anchor at each delivery. A prepended history page may move the
  // first anchor, while the latest delivery still supplies the displayed result.
  function joinResults() {
    if (!tasks.size) return;
    const first = new Map(), latest = new Map();
    for (const node of said.querySelectorAll('.relayed, [data-returned]')) {
      if (!node.results?.length || !node.results.every(r => tasks.has(r.id))) continue;
      let anchor = node;
      if (!node.hasAttribute('data-returned')) {
        anchor = el('span', { hidden: true });
        anchor.dataset.returned = '1'; anchor.results = node.results;
        node.replaceWith(anchor);
      }
      for (const result of anchor.results) {
        if (!first.has(result.id)) first.set(result.id, anchor);
        latest.set(result.id, result.text);
      }
    }
    for (const step of said.querySelectorAll('.step:not([data-task])')) {
      if (!/^(派给 |派出子任务)/.test(step.querySelector('.what')?.textContent || '')) continue;
      const words = step.textContent, id = words.match(/[a-f0-9]{8}/)?.[0];
      const matches = id ? [id] : [...tasks].filter(([, c]) => c.event.title && words.includes(c.event.title)).map(([key]) => key);
      if (matches.length !== 1 || !tasks.has(matches[0])) continue;
      const card = tasks.get(matches[0]);
      step.dataset.task = matches[0]; step.hidden = true;
      if (!first.has(matches[0])) step.after(card.node, card.details);
    }
    for (const [id, anchor] of first) {
      const card = tasks.get(id);
      if (card.anchor !== anchor) {
        anchor.before(card.node, card.details);
        card.anchor = anchor;
      }
      const text = latest.get(id);
      if (card.result !== text && card.open) { card.result = text; showResult(card); }
      card.result = text;
      if (text && !card.event.said) card.line.textContent = text.split('\n')[0];
    }
    const group = said.querySelector('.past-tasks');
    if (group) {
      const count = group.querySelectorAll('.task').length;
      if (count) { group.firstChild.textContent = '较早的子任务 ' + count + ' 个'; if (group !== said.firstElementChild) said.prepend(group); }
      else group.remove();
    }
  }
  function visitTask(record, id) {
    const query = id ? { id } : record ? { session: record.id, tool: record.tool, dir: record.dir, title: record.title } : {};
    if (!Object.keys(query).length) return;
    location.href = '?' + new URLSearchParams({ ...query, from: 'task' });
  }
  async function showResult(card) {
    const e = card.event;
    const body = card.body;
    const read = e.record && (!card.result || card.result.includes('task_status'));
    setText(body, read ? '正在读取…' : card.result || e.said || e.error || '暂无结果', false);
    if (read) {
      try {
        const reply = await work.api('api/conversation', { id: newId(), session: e.record.id });
        const last = reply.messages?.slice().reverse().find(m => m.role === 'assistant' && m.text);
        if (card.event !== e) return;
        setText(body, last?.text || card.result || e.said || '暂无结果', false);
      } catch (_) { setText(body, card.result || e.said || '暂时读不到结果', false); }
    }
  }
  function restoreTasks(data) {
    if (!terminal || !data) return;
    if (terminal.session !== watchedParent) {
      watchedParent = terminal.session;
      watchTasksUntil = Date.now() + 30000;
    }
    const records = data.sessions || [], live = data.terminals || [];
    const own = records.find(s => s.id === terminal.session && s.tool === terminal.tool);
    const link = terminal.child || own?.child;
    piece = link || null;
    if (link || terminal.parent || own?.kind === '子任务') {
      const parent = records.find(s => s.id === link?.parent_session && s.tool === link?.parent_tool);
      const t = live.find(t => t.id === terminal.parent || (t.session && t.session === link?.parent_session && t.tool === link.parent_tool));
      if (parentBar) {
        parentBar.hidden = !t && !parent;
        parentBar.textContent = t || parent ? '返回 ' + ((t?.title || parent?.title || '').replace(/^【协作任务[^】]*】\s*(?:目标\s*[:：])?\s*/, '') || '主对话') : '返回主对话';
        parentBar.onclick = () => visitTask(parent, t?.id);
      }
    } else if (parentBar) parentBar.hidden = true;
    if (!terminal.session) return;
    for (const s of records) {
      const c = s.child;
      if (!c || c.parent_session !== terminal.session || c.parent_tool !== terminal.tool) continue;
      const card = tasks.get(c.task_id);
      const prior = card?.event;
      if (prior?.record && prior.record.updated === s.updated && prior.state === c.state &&
          prior.said === c.said && prior.title === s.title && prior.record.terminal === s.terminal) continue;
      taskCard({ id: 'task-' + c.task_id, ...c, tool: s.tool, title: s.title,
        ...(card?.streamed ? prior : null), record: s });
      if (card?.open && !card.streamed) showResult(card);
    }
    joinResults();
    stands();
  }
  const tasks = new Map();
  const TASK_STATES = { history: '历史记录', interrupted: '已中断', queued: '排队', running: '进行中', waiting: '等回答', completed: '已完成', failed: '未完成', cancelled: '已停止' };
  function taskTime(card) {
    const e = card.event;
    const end = e.ended || (['running', 'queued', 'waiting'].includes(e.state) && Date.now());
    card.state.textContent = (TASK_STATES[e.state] || e.state) + (end && e.started ? ' · ' + worked(end - e.started) : '');
  }
  function childLabel(state) {
    return { waiting: '等回答', running: '运行中', queued: '排队中', completed: '已完成', done: '已完成', failed: '失败', cancelled: '已停止', interrupted: '已中断', paused: '暂停' }[state] || state || '已安排';
  }
  function childCards() {
    return Array.from(tasks.values()).filter(card => {
      const e = card.event || {};
      return !!e.task_id && e.kind !== 'consult';
    });
  }
  function childResultText(card) {
    const e = card.event || {};
    return e.state === 'completed' ? (e.close_error || e.said || e.note || '已完成') : e.state === 'waiting' ? (e.question || e.note || '等待回答') : (e.said || e.note || e.error || (e.state === 'running' ? '正在处理' : childLabel(e.state)));
  }
  async function childDetail(card, detail) {
    const e = card.event || {};
    let text = childResultText(card);
    if (e.record && e.state === 'completed') {
      try {
        const reply = await work.api('api/conversation', { id: newId(), session: e.record.id });
        text = reply.messages?.slice().reverse().find(m => m.role === 'assistant' && m.text)?.text || text;
      } catch (_) { /* keep the cached progress */ }
    }
    setText(detail, text, false);
  }
  function renderChildBar() {
    if (!childBar || !childList) return;
    const cards = childCards();
    if (!cards.length) { childBar.hidden = true; childList.replaceChildren(); return; }
    const rank = { waiting: 0, failed: 1, running: 2, queued: 3, paused: 4, completed: 5, cancelled: 6, interrupted: 6 };
    cards.sort((a, b) => (rank[a.event.state] ?? 7) - (rank[b.event.state] ?? 7));
    const stands = new Map();
    for (const c of cards) { const label = childLabel(c.event.state); stands.set(label, (stands.get(label) || 0) + 1); }
    childBarSummary.textContent = ['子任务 ' + cards.length, ...[...stands].map(([label, n]) => label + ' ' + n)].join(' · ');
    const signature = JSON.stringify(cards.map(({ event: e }) => [e.task_id, e.state, e.title, e.tool, e.terminal, e.record?.id, e.record?.terminal, e.closed, e.session, childResultText({ event: e })]));
    if (childList.childElementCount && childList.dataset.signature === signature) return;
    childList.dataset.signature = signature;
    const oldOpen = new Map(Array.from(childList.querySelectorAll('.child-task')).map(n => [n.dataset.taskId, { open: n.querySelector('.child-task-detail')?.hidden === false }]));
    childList.replaceChildren(...cards.map(card => {
      const e = card.event, title = e.title || '子任务';
      const row = el('div', { className: 'child-task', role: 'listitem' }); row.dataset.taskId = e.task_id;
      const open = el('button', { type: 'button', className: 'child-task-open',
        onclick: () => visitTask(e.record || (e.session && { id: e.session, tool: e.tool, title, dir: terminal.dir }), e.record?.terminal || (!e.closed && e.terminal)) },
        el('span', { className: 'child-task-title', textContent: title }),
        el('span', { className: 'child-task-meta', textContent: (TOOLS[e.tool] || e.tool || 'AI') + ' · ' + childLabel(e.state) + ' · ' + childResultText(card).split(/\r?\n/)[0] }));
      const detail = el('div', { className: 'child-task-detail', hidden: !oldOpen.get(String(e.task_id))?.open });
      const toggle = el('button', { type: 'button', className: 'child-task-expand', ariaLabel: '展开结果', ariaExpanded: String(!detail.hidden), textContent: '⌄',
        onclick: event => { event.stopPropagation(); const next = detail.hidden; detail.hidden = !next; toggle.setAttribute('aria-expanded', String(next)); if (next) childDetail(card, detail); } });
      row.append(open, toggle, detail);
      if (!detail.hidden) childDetail(card, detail);
      return row;
    }));
    childBar.hidden = false;
  }

  function taskCard(e) {
    const key = e.task_id || e.id;
    let card = tasks.get(key);
    if (!card) {
      card = { node: el('button', { type: 'button', className: 'task' }), mark: el('span', { ariaHidden: 'true' }),
        title: el('b'), line: el('span', { className: 'line' }), state: el('span', { className: 'state' }) };
      card.node.append(card.mark, el('span', { className: 'body' }, card.title, card.line), card.state, chev());
      tasks.set(key, card);
      // the card takes the place of the step that gave the task out: it says the same, and more
      const step = !e.record && e.kind !== 'consult' && Array.from(said.querySelectorAll('.step:not([data-task])')).reverse().find(n => /^(派给 |派出子任务)/.test((n.querySelector('.what') || {}).textContent || ''));
      if (step) { step.dataset.task = e.id; step.after(card.node); step.hidden = true; }
      else if (e.record && !['running', 'waiting', 'queued'].includes(e.state)) {
        let group = said.querySelector('.past-tasks');
        if (!group) {
          group = el('details', { className: 'past-tasks' }, el('summary', {}));
          said.prepend(group);
        }
        group.append(card.node);
      } else intoSteps(said, card.node);
    }
    if (!e.record) card.streamed = true;
    if (card.event?.record && !e.record) e = { ...e, record: card.event.record };
    card.event = e;
    card.node.dataset.kind = e.kind || 'task';
    if (e.kind !== 'consult' && !card.body) {
      card.body = el('div', { className: 'text md' });
      const jump = el('button', { type: 'button', className: 'task-jump', textContent: '打开子任务记录',
        onclick: () => visitTask(card.event.record, card.event.record?.terminal || (!card.event.record && card.event.terminal)) });
      card.references = el('div');
      card.details = el('div', { className: 'task-details', hidden: true }, card.references, card.body, jump);
      card.node.after(card.details);
      card.jump = jump;
    }
    if (card.jump) card.jump.hidden = !e.record && !e.terminal;
    if (card.references) card.references.textContent = Array.isArray(e.references) && e.references.length
      ? '只读参考文件：' + e.references.join('、') : '';
    card.node.setAttribute('aria-expanded', String(!!card.open));
    card.node.onclick = () => {
      card.open = !card.open;
      if (e.kind === 'consult') return taskCard(e);
      card.node.setAttribute('aria-expanded', String(card.open));
      card.details.hidden = !card.open;
      if (card.open) showResult(card);
    };
    if (card.tool !== e.tool) {       // (another AI may take the task over)
      card.tool = e.tool;
      card.mark.className = 'mark tool-' + (CHAT_TOOLS.includes(e.tool) ? e.tool : 'other');
      card.mark.innerHTML = icon(iconOf(e.tool), 16);
    }
    card.node.dataset.state = e.state;
    card.title.textContent = (e.tool === 'agy' ? 'AGY' : TOOLS[e.tool] || e.tool) + ' · ' + (e.title || '子任务');
    card.line.textContent = e.state === 'completed' ? (e.close_error || e.said || '已交回结果') : e.state === 'waiting' ? '在等回答：' + (e.question || '') : e.state === 'running' ? (e.note || e.said || (e.worktree ? '在独立工作树里进行' : '正在进行')) : (e.said || e.note || e.error || '展开查看结果');
    if (e.kind === 'consult') {
      card.node.setAttribute('aria-expanded', String(!!card.open));
      if (card.open) card.line.textContent = e.question + '\n\n' + card.line.textContent;
    }
    taskTime(card);
    renderChildBar();
  }
  const shotsOf = names => RemoteAttach.shots(names, { base: '../', dir: terminal ? terminal.dir : '', from: 'terminal' });
  function userNode(text) {
    const { text: words, names } = RemoteAttach.split(text);
    if (!names.length) return el('div', { className: 'user', textContent: text });
    return el('div', { className: 'user with-shots' }, words ? el('span', { className: 'words', textContent: words }) : '', shotsOf(names));
  }
  // Under a message: when it was said, and a button that copies its words.
  function metaNode(text, at, mineSide) {
    const copy = el('button', { type: 'button', className: 'copy', ariaLabel: '复制', html: icon('copy', 16), onclick: async () => {
      const done = await RemoteSheet.copy(text);
      toast(done ? '已复制' : '没能复制，请长按选择文字');
    } });
    const when = clockOf(at);
    return el('div', { className: 'meta' + (mineSide ? ' mine' : '') }, mineSide && when ? el('time', { textContent: when }) : '', copy, !mineSide && when ? el('time', { textContent: when }) : '');
  }
  // The answer of a turn ends with its meta line: once, after the last words the turn said.
  function endTurn(item) {
    if (!item || !item.node || item.metaNode || !item.text.trim()) return;
    item.metaNode = metaNode(item.text, item.at, false);
    item.node.after(item.metaNode);
  }

  // ---- the steps and thoughts between the words: one row each in a list, its icon saying what kind of step it is.
  // A row at work stands open with what it prints; a finished one is its name only, opened by a tap.
  const STEP_ICONS = [
    [/^(Read|NotebookRead|读取)$/, 'eye'], [/^(Edit|MultiEdit|Write|NotebookEdit|edit|修改)$/, 'pen'],
    [/^(Grep|Glob|LS|search|WebSearch|搜索)$/, 'search'], [/^WebFetch$/, 'globe'], [/^TodoWrite$/, 'many'],
    [/^(Bash|BashOutput|KillShell|KillBash|shell|运行)$/, 'term']];
  const STEP_WORDS = { Read: '读取', NotebookRead: '读取', Edit: '修改', MultiEdit: '修改', Write: '写入', NotebookEdit: '修改', Grep: '搜索', Glob: '查找文件', LS: '列出', WebSearch: '搜索网页', WebFetch: '打开网页', Bash: '运行', TodoWrite: '更新待办' };
  function stepLook(item) {
    const named = /^([A-Za-z_]+|读取|修改|搜索|运行)：/.exec(item.text);
    const prefix = named ? named[1] : '';
    const kind = [item.name, prefix].reduce((got, name) => got || (name && (STEP_ICONS.find(([test]) => test.test(name)) || [])[1]), '');
    const words = STEP_WORDS[prefix] ? STEP_WORDS[prefix] + ' ' + item.text.slice(prefix.length + 1) : item.text;
    return { icon: kind || (item.detail ? 'term' : 'spark'), words };
  }
  // A step or thought goes into the list just above it, or begins one.
  function intoSteps(parent, node) {
    let list = parent.lastElementChild;
    if (!list || !list.classList.contains('steps')) { list = el('div', { className: 'steps' }); parent.append(list); }
    list.append(node);
  }
  const chev = () => el('span', { className: 'chev', ariaHidden: 'true', html: icon('chev', 14) });
  // Successful steps collapse by default; explicit reading choices survive subsequent output.
  function stepNode(item) {
    const look = stepLook(item);
    const what = el('span', { className: 'what', textContent: look.words }), more = el('span', { className: 'more' });
    const head = el('button', { type: 'button', ariaExpanded: 'true' }, el('span', { className: 'mark', ariaHidden: 'true', html: icon(look.icon, 16) }), what, more, chev());
    // (the command is shown where the step is named by what it is for; a path it is named by is not said twice)
    const code = el('code', { textContent: item.detail || '', hidden: !item.detail || item.text.includes(item.detail) });
    const out = el('pre', { hidden: true });
    const node = el('div', { className: 'step run' }, head, code, out);
    node.dataset.kind = look.icon;
    head.onclick = () => { item.open = !stepOpen(item); item.findOpen = false; reader.change(() => drawStep(item)); };
    node.showMatch = active => { item.findOpen = active; drawStep(item); };
    Object.assign(item, { node, what, more, code, outNode: out, out: item.out || '' });
    return node;
  }
  const stepOpen = item => item.findOpen || (item.open === undefined ? item.state !== 'ok' : item.open);
  function drawStep(item) {
    const output = item.out.replace(/\s+$/, '');
    const open = stepOpen(item), end = open && !item.findOpen && item.state === 'run' &&
      item.outNode.scrollHeight - item.outNode.scrollTop - item.outNode.clientHeight < 40;
    item.node.className = 'step ' + item.state + (open ? '' : ' shut');
    item.node.firstChild.setAttribute('aria-expanded', String(open));
    item.outNode.hidden = !open || !output;
    reader.paint(item.outNode, () => { if (item.outNode.textContent !== output) item.outNode.textContent = output; });
    const label = item.state === 'fail' ? '未完成' : '';
    if (item.more.textContent !== label) item.more.textContent = label;
    if (end && !reader.selected(item.outNode) && !item.outNode.hidden) item.outNode.scrollTop = item.outNode.scrollHeight;
  }
  // A thought: open while it is written, then its first line, opened by a tap.
  function thoughtNode(item) {
    const what = el('span', { className: 'what' });
    const head = el('button', { type: 'button', ariaExpanded: 'false' }, el('span', { className: 'mark', ariaHidden: 'true', html: icon('think', 16) }), what, chev());
    const node = el('div', { className: 'thought' }, head);
    head.onclick = () => { item.open = !thoughtOpen(item); item.findOpen = false; reader.change(() => drawThought(item)); };
    node.showMatch = active => { item.findOpen = active; drawThought(item); };
    Object.assign(item, { node, what });
    drawThought(item);
    return node;
  }
  const thoughtOpen = item => item.findOpen || (item.open === undefined ? !!item.id && item.id === writing : item.open);
  function drawThought(item) {
    const open = thoughtOpen(item), words = item.text.trim();
    item.node.hidden = !words;
    item.node.classList.toggle('shut', !open);
    item.node.firstChild.setAttribute('aria-expanded', String(open));
    reader.paint(item.what, () => { if (item.what.textContent !== words) item.what.textContent = words; });
  }
  let lastWords = null;      // the last words of the turn at work, which get its meta line when it ends
  // A turn that was begun with nothing to say (up to v2.12.0 a follow-up could lose its words) is not shown, nor its end.
  let blankTurn = false;
  function add(e) {
    if (e.kind === 'user' && !(e.text || '').trim()) { blankTurn = true; return null; }
    if (e.kind === 'user') blankTurn = false;
    let node;
    const item = { id: e.id, kind: e.kind, text: e.text || '', detail: e.detail || '', name: e.name || '', at: e.at || 0, state: 'run', out: '' };
    if (e.kind === 'user') {
      // what this page sent comes back from the tool: the bubble(s) that waited for it are that message now
      const ackOps = Array.isArray(e.ops) && e.ops.length ? e.ops : (e.op ? [e.op] : []);
      let changed = false;
      ackOps.forEach(op => {
        const waiting = op && mine.get(op);
        if (waiting) { acknowledge(waiting); mine.delete(op); changed = true; if (waiting.node) waiting.node.remove(); }
      });
      if (changed) saveMine();
      endTurn(lastWords); lastWords = null;
      item.shown = shownUserText(item.text);
      node = RELAYED.test(item.shown) ? relayedNode(item.shown) : userNode(item.shown);
    } else if (e.kind === 'text') {
      node = el('div', { className: 'text md' });
      setText(node, item.text, true);
      lastWords = item;
    } else if (e.kind === 'thought') {
      node = thoughtNode(item);
    } else if (e.kind === 'step') {
      node = stepNode(item);
      drawStep(item);
    } else {
      node = el('div', { className: 'note', textContent: item.text });
    }
    item.node = item.node || node;
    items.set(e.id, item);
    if (e.kind === 'step' || e.kind === 'thought') intoSteps(said, node);
    else said.append(node);
    if (e.kind === 'user' && !RELAYED.test(item.shown)) said.append(metaNode(item.shown, item.at, true));
    if (e.kind === 'text' || e.kind === 'thought') write(e.id);
    else if (writing) write('');
    return item;
  }
  // the item that is being written: marked so, until another one is, or the turn ends
  function write(id) {
    const before = items.get(writing);
    writing = id;
    if (before && before.node) {
      before.node.classList.remove('writing');
      if (before.kind === 'text') setText(before.node, before.text, false);
      else if (before.kind === 'thought') drawThought(before);
    }
    const now = items.get(id);
    if (now && now.node) now.node.classList.add('writing');
  }
  // what came for an item this page has not seen (its beginning was before what the relay still keeps)
  const found = (id, kind) => items.get(id) || add({ id, kind, text: '' });
  const dirty = new Set();
  // receive() already groups each batch in one reader change.
  function redraw() {
    dirty.forEach(item => {
      if (item.kind === 'step') drawStep(item);
      else if (item.kind === 'text') setText(item.node, item.text, item.id === writing);
      else if (item.kind === 'thought') drawThought(item);
      else item.node.textContent = item.text;
    });
    dirty.clear();
  }
  function earlier(messages, more, showDivide = true) {
    // what was said before it was gone on with here: above, as the conversation's window shows it
    const box = document.createDocumentFragment();
    if (more) box.append(el('p', { className: 'earlier', textContent: '更早的内容在电脑上' }));
    let words = null;      // the last answer before the next message, which gets the meta line
    const close = () => { if (words) words.node.after(metaNode(words.text, 0, false)); words = null; };
    (messages || []).filter(m => m.role !== 'user' || (m.text || '').trim()).forEach(m => {
      if (m.role === 'user') { const shown = shownUserText(m.text); close(); if (RELAYED.test(shown)) box.append(relayedNode(shown)); else box.append(userNode(shown), metaNode(shown, 0, true)); }
      else if (m.role === 'switch') {
        close();
        const t = m.tool || '';
        const mark = el('span', { className: 'switch-mark tool-' + (['claude', 'codex', 'agy'].includes(t) ? t : 'codex'), html: icon(iconOf(t), 14), ariaHidden: 'true' });
        box.append(el('p', { className: 'divide switch' }, mark, el('span', { textContent: '以下由 ' + (m.text || TOOLS[t] || t) + ' 继续' })));
      }
      else if (m.role === 'assistant') { const node = el('div', { className: 'text md' }); setText(node, m.text, false); box.append(node); if (m.text.trim()) words = { node, text: m.text }; }
      else if (m.role === 'thought') intoSteps(box, thoughtNode({ kind: 'thought', text: m.text || '' }));
      else if (m.role === 'tool') {
        const item = { kind: 'step', text: m.text, detail: m.detail || '', state: 'ok', out: m.result || '' };
        intoSteps(box, stepNode(item)); drawStep(item);
      }
    });
    close();
    if (showDivide && messages && messages.length && messages[messages.length - 1].role !== 'switch') box.append(el('p', { className: 'divide', textContent: '在手机上继续' }));
    said.prepend(box);
  }
  function apply(e) {
    switch (e.t) {
      case 'state': {
        const at = e.at || Date.now();
        if (state !== 'busy' || e.state !== 'busy' || e.working_mode === 'monitoring') since = at;
        state = e.state;
        workingMode = state === 'busy' && e.working_mode ? String(e.working_mode) : '';
        compactSince = workingMode === 'compacting' ? at : 0;
        if (state !== 'busy' && state !== 'confirm') write('');
        break;
      }
      case 'history': earlier(e.messages, e.more); break;
      case 'item': add(e); break;
      case 'more': { const item = found(e.id, 'text'); item.text += e.text; if (writing !== e.id) write(e.id); dirty.add(item); break; }
      case 'set': { const item = found(e.id, 'text'); item.text = e.text; dirty.add(item); break; }
      case 'out': {
        const item = found(e.id, 'step');
        item.out += e.text;
        if (item.out.length > OUT_MOST) item.out = '…\n' + item.out.slice(-OUT_MOST);
        dirty.add(item); break;
      }
      case 'done': {
        const item = found(e.id, 'step');
        item.state = e.ok ? 'ok' : 'fail';
        if (e.result && !item.out) item.out = e.result;
        dirty.add(item); break;
      }
      case 'ask': asks.set(e.id, e); drawAsks(); break;
      case 'answered': asks.delete(e.id); answering.delete(e.id); expandedAsks.delete(e.id); drawAsks(); break;
      case 'turn':
        write('');
        endTurn(lastWords); lastWords = null;
        if (blankTurn) { blankTurn = false; break; }
        lastEnd = e.end;
        if (e.end === 'stopped') said.append(el('div', { className: 'note', textContent: '已停止' }));
        else if (e.end === 'failed') {
          const words = RemoteTrouble(e.error), raw = e.error_detail || (words !== (e.error || '').trim() ? e.error : '');
          said.append(el('div', { className: 'note bad', textContent: words ? '没有完成：' + words : '没有完成' }));
          if (raw) said.append(el('details', { className: 'note raw' }, el('summary', { textContent: '原始信息' }), el('span', { textContent: raw })));
        }
        break;
      case 'task': taskCard(e); break;
      case 'note': said.append(el('div', { className: 'note', textContent: e.text })); break;
    }
  }

  // ---- what it asks, above the box
  const answering = new Set();
  const expandedAsks = new Set();
  function drawAsks() {
    const box = $('asks');
    box.replaceChildren(...Array.from(asks.values()).map(ask => {
      const answers = el('div', { className: 'answers' });
      (ask.options || []).forEach(option => answers.append(el('button', {
        type: 'button', textContent: option.label, disabled: answering.has(ask.id),
        className: option.id === 'allow' || option.id.startsWith('choice:') ? 'yes' : option.id === 'deny' ? 'no' : '',
        onclick: () => {
          answering.add(ask.id);
          answers.querySelectorAll('button').forEach(b => { b.disabled = true; });
          bridge().send({ action: 'answer', ask: ask.id, decision: option.id });
        } })));
      const highRisk = ask.risk === 'high';
      const head = el('div', { className: 'ask-head' },
        el('b', { textContent: ask.title || '请确认' }),
        highRisk ? el('span', { className: 'ask-risk', textContent: '高风险' }) : '');
      const reason = highRisk && ask.risk_reason ? el('p', { className: 'ask-risk-note', textContent: ask.risk_reason }) : '';
      const hasPreview = !!(ask.preview && ask.text && ask.preview !== ask.text);
      const isExpanded = expandedAsks.has(ask.id);
      const bodyText = hasPreview && !isExpanded ? ask.preview : (ask.text || '');
      const toggle = hasPreview ? el('button', {
        type: 'button', className: 'ask-more',
        textContent: isExpanded ? '收起完整内容' : '展开完整内容',
        onclick: () => {
          if (expandedAsks.has(ask.id)) expandedAsks.delete(ask.id);
          else expandedAsks.add(ask.id);
          drawAsks();
        }
      }) : '';
      return el('div', { className: 'ask' + (highRisk ? ' is-risk' : '') }, head, reason, bodyText ? el('pre', { textContent: bodyText }) : '', toggle, answers);
    }));
    box.hidden = !asks.size;
    stands();
  }

  const canLazyResume = () => !!terminal && terminal.state === 'closed' && !!terminal.session && (standbyMode ? standbyCanChat : CHAT_TOOLS.includes(terminal.tool));
  // ---- how it stands, in one line above the box: at work and for how long, asking, waiting, ended
  function stands() {
    const active = [...tasks.values()].filter(c => c.event.kind !== 'consult' && ['running', 'waiting', 'queued'].includes(c.event.state));
    const oneTool = active.length && active.every(c => c.tool === active[0].tool) ? active[0].tool : '';
    const name = oneTool === 'agy' ? 'AGY' : (TOOLS[oneTool] || '').replace(/ (CLI|Code)$/, '');
    const children = active.length ? `${active.length} 个${name ? ` ${name} ` : ''}子任务` : '';
    const ended = terminal && terminal.state === 'closed', line = $('stands');
    const lazy = canLazyResume();
    const kind = startingChat ? 'starting' : ended ? 'ended' : !device.online ? 'off' : terminal && terminal.state === 'starting' ? 'starting' : state;
    line.className = kind;
    $('standing').textContent = startingChat
      ? '正在启动并发送…'
      : kind === 'busy'
        ? (workingMode === 'compacting' ? '正在压缩上下文' : workingMode === 'monitoring' ? (children ? '等待 ' + children : '等待后台任务') : '已工作')
        : kind === 'ended'
          ? (lazy ? (standbyMode ? '未启动 · 发消息即继续' : '对话已结束 · 发消息即继续') : '对话已结束')
          : ({ off: '电脑离线', starting: '正在启动', confirm: '等你确认', idle: children ? '等待 ' + children : idleLabel() }[kind] || '');
    $('clock').textContent = kind === 'busy' && since ? worked(Date.now() - (compactSince || since)) : '';
    // the round button at the end: a stop while it works and nothing is written, the arrow otherwise
    const working = kind === 'busy' || kind === 'confirm', typed = !!$('box').value.trim() || !!(picker && picker.count);
    $('stop').hidden = !working;
    $('send').hidden = working && !typed && !sendingPictures && !handingOver && !startingChat;
    $('send').classList.toggle('ready', typed);
    $('again').hidden = !(ended && terminal.session && !lazy);
    drawParams(ended && !lazy);
    drawLimit();
    $('write').hidden = !!(ended && !lazy);
    $('go').hidden = !!limitOf() || partOf() || !(kind === 'idle' && (lastEnd === 'stopped' || lastEnd === 'failed') && !typed && !pendingSwitch);
    $('send').disabled = kind === 'off' || handingOver || startingChat || limitOf()?.state === 'switching';
    $('send').classList.toggle('going', sendingPictures || handingOver || startingChat);
  }
  // a piece of another conversation's work: whoever gave it out takes care of it when it stops short
  let piece = null;
  const partOf = () => !!(piece || terminal?.parent || terminal?.task);
  function idleLabel() {
    if (partOf() && (lastEnd === 'failed' || lastEnd === 'stopped')) return ['failed', 'cancelled'].includes(piece?.state) ? '未完成，已交回主对话' : '中断了，会自动接着做';
    return { done: '本轮已完成', stopped: '已停止', failed: '本轮未完成' }[lastEnd] || '等你的消息';
  }
  // The model button at the end of the box: the active (or staged) tool's icon, tinted when customized or switching AI.
  let paramsDrawn = '', pendingSwitch = null, handingOver = false;
  function setPendingSwitch(next) {
    pendingSwitch = next && terminal && next.tool && next.tool !== terminal.tool ? next : null;
    stands();
    if (pendingSwitch) setTimeout(() => box.focus(), 60);
  }
  function limitOf() {
    if (!terminal?.dir || terminal.team || terminal.task || terminal.parent || terminal.state !== 'running' || !work.has('limit-handover')) return null;
    return terminal.limit;
  }
  async function chooseLimit(choice, tool = '', model = '', effort = '') {
    const limit = limitOf();
    if (!limit || !device.online || (limit.state === 'switching') !== (choice === 'stop')) return;
    const buttons = $('limit-bar').querySelectorAll('button');
    buttons.forEach(b => { b.disabled = true; });
    try {
      await work.terminal(choice === 'stop' ? { action: 'stop', terminal: terminal.id, run: limit.run }
        : { action: 'limit', terminal: terminal.id, run: limit.run, choice,
        ...(choice === 'switch' ? { tool, model, effort } : {}) });
      setPendingSwitch(null);
    } finally { buttons.forEach(b => { b.disabled = !device.online; }); }
  }
  function drawLimit() {
    const bar = $('limit-bar'), limit = limitOf();
    bar.hidden = !limit;
    if (!limit) { delete bar.dataset.limit; return; }
    const signature = JSON.stringify([limit, device.tool_policy, terminal.id, device.online, limit.resets * 1000 > Date.now()]);
    if (bar.dataset.limit && bar.dataset.signature === signature) return;
    bar.dataset.signature = signature;
    bar.dataset.limit = limit.state;
    const title = document.createElement('strong');
    title.textContent = RemoteToolPolicy.limitText(limit, key => TOOLS[key] || 'AI');
    bar.replaceChildren(title);
    const add = (label, choice) => {
      const button = document.createElement('button');
      button.type = 'button'; button.textContent = label; button.dataset.choice = choice;
      button.disabled = !device.online;
      button.onclick = () => choice === 'other' ? $('params-btn').click()
        : chooseLimit(choice, limit.suggest).catch(err => toast(err.message || '没有完成，请重试'));
      bar.append(button);
    };
    if (limit.state === 'waiting') return add('取消', 'cancel');
    if (limit.state === 'switching') return add('停止转交', 'stop');
    if (limit.suggest && RemoteToolPolicy.automatic(device, limit.suggest)) add('交给 ' + (TOOLS[limit.suggest] || 'AI'), 'switch');
    add('换其他', 'other');
    if (limit.resets * 1000 > Date.now()) add('重置后继续', 'wait');
  }
  function drawParams(ended) {
    const button = $('params-btn'), bar = $('switch-bar');
    const baseTool = terminal && CHAT_TOOLS.includes(terminal.tool) ? terminal.tool : '';
    const tool = pendingSwitch && !ended ? pendingSwitch.tool : baseTool;
    button.hidden = !tool || ended;
    if (bar) {
      const showBar = !!(pendingSwitch && !ended);
      bar.hidden = !showBar;
      if (showBar) {
        const d = window.RemoteTeamDefaults;
        const mLabel = pendingSwitch.model ? (d ? d.modelLabel(pendingSwitch.tool, pendingSwitch.model, modelCatalog) : pendingSwitch.model) : '';
        bar.className = 'tool-' + (['claude', 'codex', 'agy'].includes(pendingSwitch.tool) ? pendingSwitch.tool : 'codex');
        $('switch-bar-icon').innerHTML = icon(iconOf(pendingSwitch.tool), 16);
        $('switch-bar-text').textContent = '下一条由 ' + (TOOLS[pendingSwitch.tool] || pendingSwitch.tool) + (mLabel ? ' · ' + mLabel : '') + ' 继续';
      }
      box.placeholder = showBar ? '发消息，由 ' + (TOOLS[pendingSwitch.tool] || pendingSwitch.tool) + ' 继续' : canLazyResume() ? '发消息以继续这段对话' : '发消息';
    }
    if (button.hidden) return;
    const label = pendingSwitch ? ('下一条由 ' + (TOOLS[pendingSwitch.tool] || pendingSwitch.tool) + ' 继续') : paramsSummary();
    button.className = 'tool-' + (['claude', 'codex', 'agy'].includes(tool) ? tool : 'codex') + (label || pendingSwitch ? ' custom' : '');
    button.setAttribute('aria-label', (TOOLS[tool] || tool) + ' · ' + (label || '默认模型'));
    button.title = label || TOOLS[tool];
    const model = (pendingSwitch || terminal).model;
    const name = model && window.RemoteTeamDefaults ? RemoteTeamDefaults.modelLabel(tool, model, modelCatalog) : model;
    if ($('model-label').textContent !== (name || TOOLS[tool] || tool)) $('model-label').textContent = name || TOOLS[tool] || tool;
    if (paramsDrawn !== tool) { $('params-icon').innerHTML = icon(iconOf(tool), 18); paramsDrawn = tool; }
  }
  function teamUrl(teamId) {
    const fromBench = new URLSearchParams(location.search).get('from') === 'bench';
    return '../?tab=together&do=team&item=' + encodeURIComponent(teamId) + (fromBench ? '&from=bench' : '');
  }
  function openTeam(teamId) {
    if (!teamId) return;
    location.href = teamUrl(teamId);
  }
  function header() {
    if (!terminal) return;
    $('title').textContent = terminal.title || TOOLS[terminal.tool] || '对话';
    document.title = terminal.title || 'Remote AI';
    const d = window.RemoteTeamDefaults, model = terminal.model ? (d ? d.modelLabel(terminal.tool, terminal.model, modelCatalog) : terminal.model) : '';
    $('where-text').textContent = [TOOLS[terminal.tool] || terminal.tool, model, terminal.dir || base(terminal.folder)].filter(Boolean).join(' · ');
    $('dot').className = device.online ? 'on' : 'off';
    $('files').hidden = !terminal.dir;
    renderChildBar();
    canPicture();
    ensureModelCatalog();
    if (terminal.error && terminal.error !== lastError) { lastError = terminal.error; if (drawn) toast(terminal.error); }
  }
  let modelCatalog = null, modelCatalogAsked = false;
  function ensureModelCatalog() {
    if (modelCatalogAsked || !terminal) return;
    modelCatalogAsked = true;
    work.ensure().then(() => {
      stands();
      if (window.RemoteRestart && window.RemoteRestart.models && work.has('teams-models')) {
        return window.RemoteRestart.models(work).then(cat => { modelCatalog = cat; header(); stands(); });
      }
    }, () => { modelCatalogAsked = false; });
  }
  function paramsSummary() {
    if (!terminal) return '';
    const d = window.RemoteTeamDefaults;
    const parts = [];
    if (terminal.model) parts.push(d ? d.modelLabel(terminal.tool, terminal.model, modelCatalog) : terminal.model);
    if (terminal.effort) parts.push('思考 ' + (d ? d.shortEffortLabel(terminal.effort) : terminal.effort));
    if (terminal.mode && terminal.mode !== 'full' && terminal.tool !== 'agy') parts.push(d ? d.modeLabel(terminal.mode, true) : terminal.mode);
    return parts.join(' · ');
  }

  // ---- reading: the stay at the end while one is there
  const atEnd = () => reader.atEnd();
  const toEnd = () => { said.scrollTop = said.scrollHeight; $('latest').hidden = true; };
  said.addEventListener('scroll', () => { $('latest').hidden = atEnd(); }, { passive: true });
  said.addEventListener('click', event => {
    const ref = event.target.closest('.file-ref');
    if (ref && !reader.selected(ref)) openFile(ref.dataset.path || ref.title);
  });
  $('latest').onclick = () => said.scrollTo({ top: said.scrollHeight, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  $('questions').onclick = async () => {
    const prompts = said.querySelectorAll('.user:not(.going)');
    if (!prompts.length) return toast('还没有已发送的提问');
    const { ui } = RemoteSheet;
    const target = await RemoteSheet.open({ title: '我的提问', build(p) {
      const list = ui.group();
      let end = prompts.length;
      function earlier() {
        const start = Math.max(0, end - 20);
        while (end > start) {
          const node = prompts[--end];
          const words = (node.querySelector('.words') || node).textContent.trim();
          list.append(ui.row({ id: 'question-' + end, label: `${end + 1}. ${words.slice(0, 80) || '附件'}`,
            go: () => p.sheet.close(node) }));
        }
        if (end) {
          const more = ui.row({ label: '更早的提问', go: () => { more.remove(); earlier(); } });
          list.append(more);
        }
      }
      earlier();
      p.body.append(list);
    } }).result;
    if (target && said.contains(target)) target.scrollIntoView({ block: 'start' });
  };

  // ---- what the bridge gives: the terminal, and the pieces of its output
  let lastSeenAck = '', lastSeenPhase = '';
  function markSeen() {
    if (!terminal || !terminal.id || document.hidden) return;
    const phaseAt = Number(terminal.phase_at) || 0;
    const key = terminal.id + ':' + phaseAt;
    const phase = key + ':' + terminal.phase + ':' + !!terminal.done;
    if (lastSeenPhase === phase) return;
    lastSeenPhase = phase;
    if (!phaseAt && !terminal.done && terminal.phase !== 'done') lastSeenAck = '';
    const stamp = Math.max(phaseAt, Number(terminal.created) || 0, Date.now());
    try {
      const map = JSON.parse(localStorage.getItem('rcli-seen') || '{}') || {};
      if ((Number(map[terminal.id]) || 0) < stamp) {
        map[terminal.id] = stamp;
        localStorage.setItem('rcli-seen', JSON.stringify(map));
      }
    } catch (error) { /* private window */ }
    if (native && native.seen) native.seen(terminal.id, String(Math.floor(stamp)));
    if ((terminal.done || terminal.phase === 'done') && lastSeenAck !== key) {
      lastSeenAck = key;
      fetch('../api/terminal', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(Object.assign({ id: newId(), action: 'seen', terminal: terminal.id }, phaseAt > 0 ? { at: Math.floor(phaseAt) } : {})),
        keepalive: true
      }).catch(() => {});
    }
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) markSeen(); });

  let restoredSession;
  function receive(item) {
    reader.change(() => {
    if (item.device) device = item.device;
    if (item.reset) clear();
    terminal = item.terminal || terminal;
    (item.chunks || []).forEach(chunk => {
      rest += chunk.data;
      let at;
      while ((at = rest.indexOf('\n')) >= 0) {
        const line = rest.slice(0, at); rest = rest.slice(at + 1);
        if (!line.trim()) continue;
        let e;
        try { e = JSON.parse(line); } catch (error) { continue; }
        apply(e);
      }
    });
    redraw();
    mine.forEach(p => { if (!p.node) { p.node = bubble(p); said.append(p.node); } });
    header(); stands(); markSeen();
    joinResults();
    if (!drawn || item.reset || (terminal?.session && terminal.session !== restoredSession)) {
      restoredSession = terminal?.session;
      work.ensure().then(restoreTasks, () => {});
    }
    if (!drawn && !said.children.length) said.append(el('p', { className: 'empty', textContent: '发一句话开始' }));
    else if (said.children.length > 1) said.querySelectorAll('.empty').forEach(node => node.remove());
    drawn = true;
    }, !drawn);
  }

  // ---- what is written here
  const box = $('box');
  box.value = draft.get();
  function receiptLabel(p) {
    const labels = { queued: '正在送达', retrying: '连接中断，正在确认送达', accepted: workingMode === 'compacting' ? '已提交，等待压缩完成' : '已提交，等待回执', unknown: '送达结果未知，请先检查对话', rejected: '没有送出：' + (p.error || '') };
    return (labels[p.state] || labels.queued) + (p.sentAt && ['queued', 'retrying', 'accepted'].includes(p.state) ? ' · ' + worked(Date.now() - p.sentAt) : '');
  }
  function bubble(p) {
    const pictures = p.pictures || [];
    const node = el('div', { className: 'user going' + (pictures.length ? ' with-shots' : '') + (p.state === 'rejected' || p.state === 'unknown' ? ' failed' : '') },
      pictures.length ? (p.text ? el('span', { className: 'words', textContent: p.text }) : '') : p.text,
      pictures.length ? shotsOf(pictures) : '',
      el('small', { textContent: receiptLabel(p) }));
    if (p.state === 'rejected' || p.state === 'unknown') node.append(el('button', { type: 'button', textContent: p.state === 'unknown' ? '检查后重新编辑' : '重新编辑', onclick: () => {
      const restore = () => {
        if ((box.value.trim() && box.value !== p.draft) || (p.pictures && p.pictures.length && picker.count)) return toast('输入框里还有未发送的内容，请先处理');
        box.value = p.draft; draft.set(box.value); grow(); box.focus(); p.node.remove(); mine.delete(p.id); saveMine();
        if (p.pictures && p.pictures.length) picker.restore(p.pictures);
        stands();
      };
      if (p.state === 'unknown') RemoteSheet.confirm({ title: '重新编辑这条消息', text: '电脑可能已经收到，请先检查对话。再次发送会作为一条新消息。', label: '已检查，重新编辑', act: sheet => { sheet.close(true); restore(); } });
      else restore();
    } }));
    return node;
  }
  function acknowledge(p) {
    draft.clear(p.draft);
    if (box.value === p.draft) { box.value = ''; grow(); }
  }
  const sameMessage = (p, text, pictures) => p.text === text && (p.pictures || []).join() === pictures.join();
  function say(text, paths) {
    const original = text, attachments = paths || [], pictures = attachments.map(path => path.split('/').pop());
    text = text.trim();
    if ((!text && !attachments.length) || !terminal || terminal.state === 'closed') return false;
    if (Array.from(mine.values()).some(p => sameMessage(p, text, pictures))) { toast('这条消息正在确认送达，请先查看它的状态'); return false; }
    const p = { id: newId(), text, draft: original, pictures, sentAt: Date.now(), state: 'queued' };
    draft.set(box.value);
    mine.set(p.id, p);
    saveMine();
    said.querySelectorAll('.empty').forEach(node => node.remove());
    p.node = bubble(p); said.append(p.node); toEnd();
    const op = { id: p.id, action: 'say', text };
    if (attachments.length) op.attachments = attachments;
    bridge().send(op);
    return true;
  }
  const grow = () => {
    const prevScroll = box.scrollTop;
    box.style.height = 'auto';
    box.style.height = Math.min(160, box.scrollHeight + 2) + 'px';
    if (prevScroll && box.scrollTop !== prevScroll) box.scrollTop = prevScroll;
    stands();
  };
  box.addEventListener('input', () => { draft.set(box.value); grow(); });
  box.addEventListener('focus', () => {
    const keepEnd = atEnd();
    setTimeout(() => {
      if (document.activeElement === box && keepEnd) toEnd();
    }, 220);
  });
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', () => {
      if (document.activeElement === box && atEnd()) toEnd();
    }, { passive: true });
  }
  box.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || !(event.ctrlKey || event.metaKey) || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat) $('write').requestSubmit();
  });
  // The picture button, shown where the computer takes pictures with a message and the conversation is in a project.
  let sendingPictures = false, pictureAsked = false, picturesRestored = false;
  const attachmentDraft = id => new RemoteConversation.Draft(location.pathname + ':' + (id || draftScope) + ':attachments');
  const picker = new RemoteAttach.Picker({ form: $('write'), before: $('questions'), base: '../', dir: () => terminal ? terminal.dir : '', toast, changed() {
    const uploaded = picker.items.filter(item => item.sent).map(item => item.name);
    if (terminal) attachmentDraft(terminal.id).set(uploaded.length ? JSON.stringify(uploaded) : '');
    stands();
  } });
  async function prepareSwitch() {
    if (picker.count) await picker.upload(() => {});
  }
  function followReplacement(id) {
    new RemoteConversation.Draft(location.pathname + ':' + id).set(box.value);
    const previous = attachmentDraft(draftScope);
    if (picker.count || previous.get()) attachmentDraft(id).set(picker.count ? JSON.stringify(picker.names) : previous.get());
    previous.set('');
    draft.clear(box.value);
    location.replace('?id=' + encodeURIComponent(id) + chatTail());
    return true;
  }
  async function recoverReplacement(text) {
    if (!standbyMode && !handingOver && !sendingPictures) {
      try {
        const data = await work.api('api/terminal');
        const next = data.terminals.find(t => t.replaces === idParam && t.state !== 'closed');
        if (next) return followReplacement(next.id);
      } catch { /* The bridge will reconnect. */ }
    }
    toast(text);
  }
  function canPicture() {
    if (pictureAsked || !terminal) return;
    pictureAsked = true;
    if (!picturesRestored) {
      picturesRestored = true;
      const saved = attachmentDraft(terminal.id);
      try { if (saved.get()) picker.restore(JSON.parse(saved.get())); }
      catch { saved.set(''); }
    }
    work.ensure().then(data => { knowRoot(data); picker.allowFiles = !!data?.device.features?.includes('file-attachments'); picker.enabled = !!(data && terminal.dir && (data.device.features || []).includes('attachments')); }, () => { pictureAsked = false; });
  }
  function chatTail() {
    return bridge().teamQuery ? bridge().teamQuery() : (urlParams.get('from') === 'bench' ? '&from=bench' : '');
  }
  async function lazyStartAndSend(rawText, paths) {
    const words = String(rawText || '').trim();
    const attachments = paths || [];
    if (standbyMode && standbyMetaPromise) { try { await standbyMetaPromise; } catch (error) { /* handled below */ } }
    if ((!words && !attachments.length) || !canLazyResume() || startingChat) return;
    if (device.online === false) return toast('电脑离线，暂时无法启动');
    if (pendingSwitch && attachments.length) return toast('换 AI 的第一条消息暂不支持附件，请先发送文字');
    startingChat = true; stands();
    const pictures = attachments.map(path => path.split('/').pop());
    const pendingNode = el('div', { className: 'user going' + (pictures.length ? ' with-shots' : '') },
      pictures.length ? (words ? el('span', { className: 'words', textContent: words }) : '') : words,
      pictures.length ? shotsOf(pictures) : '',
      el('small', { textContent: '正在启动并发送…' }));
    said.querySelectorAll('.empty').forEach(node => node.remove());
    said.append(pendingNode); toEnd();
    try {
      let started;
      if (pendingSwitch) {
        const payload = { action: 'start', tool: pendingSwitch.tool, dir: terminal.dir || '', form: 'chat', from: terminal.session, from_tool: terminal.tool, text: words };
        if (pendingSwitch.model) payload.model = pendingSwitch.model;
        if (pendingSwitch.effort) payload.effort = pendingSwitch.effort;
        started = await work.terminal(payload);
      } else {
        const payload = { action: 'start', tool: terminal.tool, dir: terminal.dir || '', session: terminal.session, history: false, form: 'chat' };
        if (terminal.model) payload.model = terminal.model;
        if (terminal.effort) payload.effort = terminal.effort;
        if (terminal.mode && terminal.tool !== 'agy') payload.mode = terminal.mode;
        if (attachments.length) {
          started = await work.terminal(payload);
          const id = newId(), sentAt = Date.now();
          try {
            await work.terminal({ id, action: 'say', terminal: started.terminal, text: words, attachments });
          } catch (error) {
            if (!error.queued) throw error;
            // The chat is already running. Carry this attempt to its page so a late
            // user echo can reconcile it without starting the conversation again.
            const next = new RemoteConversation.Draft(location.pathname + ':' + started.terminal);
            const store = deliveryStore(next);
            const receipt = JSON.stringify([{ id, text: words, draft: rawText, pictures, sentAt, state: 'unknown' }]);
            try { sessionStorage.setItem(store.key, receipt); }
            catch { throw new Error('送达结果未知，请先检查对话'); }
          }
        } else {
          payload.text = words;
          started = await work.terminal(payload);
        }
      }
      draft.clear(rawText);
      if (picker && attachments.length) picker.clear();
      pendingSwitch = null;
      location.replace('?id=' + encodeURIComponent(started.terminal) + chatTail());
    } catch (error) {
      pendingNode.remove();
      toast(error.message || '启动失败');
    } finally {
      startingChat = false; stands();
    }
  }
  async function loadStandby() {
    if (!standbyMode) return;
    terminal = {
      id: '',
      tool: standbyToolParam,
      dir: standbyDirParam,
      folder: '',
      session: standbySessionParam,
      title: standbyTitleParam || TOOLS[standbyToolParam] || '对话',
      form: 'chat',
      state: 'closed',
      model: '',
      effort: '',
      mode: '',
      standby: true
    };
    header(); stands();
    const renderHistory = async () => {
      said.replaceChildren(el('p', { className: 'note', textContent: '正在读取对话…' }));
      try {
        const reply = await work.api('api/conversation', { id: newId(), session: terminal.session });
        said.replaceChildren();
        if (reply.messages && reply.messages.length) {
          earlier(reply.messages, reply.more, false);
          toEnd();
        } else {
          said.append(el('p', { className: 'empty', textContent: '这段对话暂无可读内容，发一句话继续' }));
        }
        drawn = true;
        stands();
      } catch (error) {
        const retry = el('button', { type: 'button', className: 'ask-more', textContent: '重试读取', onclick: renderHistory });
        said.replaceChildren(el('div', { className: 'note bad', textContent: error.message || '读不到这段对话' }), retry);
      }
    };
    const syncMeta = standbyMetaPromise = work.ensure().then(data => {
      if (!data) return;
      device = data.device || device;
      knowRoot(data);
      const live = (data.terminals || []).find(t =>
        t.session === terminal.session && (!terminal.tool || t.tool === terminal.tool) &&
        (t.state === 'running' || t.state === 'starting') && t.form === 'chat');
      if (live) {
        location.replace('?id=' + encodeURIComponent(live.id) + chatTail());
        return;
      }
      const listed = (data.sessions || []).find(s => s.id === terminal.session && (!terminal.tool || s.tool === terminal.tool));
      if (listed) {
        terminal.tool = listed.tool || terminal.tool;
        terminal.dir = listed.dir || '';
        terminal.folder = listed.folder || '';
        terminal.team = listed.team || '';
        terminal.title = (listed.organize && listed.organize.title) || listed.title || terminal.title;
      }
      standbyCanChat = chatFeatureOk(terminal.tool, device);
      pictureAsked = false;
      header(); stands();
    }, () => {});
    await Promise.all([syncMeta, renderHistory()]);
    restoreTasks(work.data);
  }
  async function handoverSend(words, target) {
    if (!words || !terminal || terminal.state === 'closed') return;
    handingOver = true; stands();
    try {
      const payload = { action: 'start', tool: target.tool, dir: terminal.dir, form: 'chat', from: terminal.session, from_tool: terminal.tool, text: words };
      if (target.model) payload.model = target.model;
      if (target.effort) payload.effort = target.effort;
      const started = await work.terminal(payload);
      draft.clear(box.value);
      pendingSwitch = null;
      location.replace('?id=' + encodeURIComponent(started.terminal) + chatTail());
    } catch (error) {
      toast(error.message || '切换失败');
    } finally {
      handingOver = false; stands();
    }
  }
  $('write').addEventListener('submit', async event => {
    event.preventDefault();
    if (sendingPictures || handingOver || startingChat) return;
    if (!box.value.trim() && !picker.count) return box.focus();
    if (canLazyResume()) {
      if (picker.count) {
        if (pendingSwitch) return toast('换 AI 的第一条消息暂不支持附件，请先发送文字');
        sendingPictures = true; stands();
        try {
          const paths = await picker.upload(done => { $('send-done').hidden = false; $('send-done').textContent = done + '%'; });
          sendingPictures = false; $('send-done').hidden = true; stands();
          await lazyStartAndSend(box.value, paths);
        } catch (error) {
          sendingPictures = false; $('send-done').hidden = true; stands();
          toast(error.message);
        }
        return;
      }
      await lazyStartAndSend(box.value, []);
      return;
    }
    if (pendingSwitch && terminal && terminal.state !== 'closed') {
      if (picker.count) return toast('换 AI 的第一条消息暂不支持附件，请先发送文字');
      if (state === 'busy' || state === 'confirm') return toast('请等这一轮结束后再切换 AI');
      return handoverSend(box.value.trim(), pendingSwitch);
    }
    if (!picker.count) { say(box.value); grow(); return; }
    if (!terminal || terminal.state === 'closed') return;
    if (Array.from(mine.values()).some(p => sameMessage(p, box.value.trim(), picker.names))) return toast('这条消息正在确认送达，请先查看它的状态');
    sendingPictures = true; stands();
    try {
      const paths = await picker.upload(done => { $('send-done').hidden = false; $('send-done').textContent = done + '%'; });
      if (say(box.value, paths)) picker.clear();
      grow();
    } catch (error) { toast(error.message); }
    finally { sendingPictures = false; $('send-done').hidden = true; stands(); }
  });
  if ($('switch-cancel')) $('switch-cancel').onclick = () => setPendingSwitch(null);
  $('go').onclick = () => { if (canLazyResume()) lazyStartAndSend('继续', []); else say('继续'); };
  $('stop').onclick = () => { $('stop').disabled = true; bridge().send({ action: 'stop' }); setTimeout(() => { $('stop').disabled = false; }, 2500); };
  $('again').onclick = () => {
    if (standbyMode && terminal) { reopen('').catch(err => toast(err.message)); return; }
    bridge().again();
  };
  $('back').onclick = () => bridge().close();
  $('files').onclick = () => { if (terminal && terminal.dir) location.href = '../files/?dir=' + encodeURIComponent(terminal.dir) + '&from=terminal'; };
  $('params-btn').onclick = () => {
    if (!terminal) return;
    if (!device.online) return toast('电脑离线');
    if (limitOf()?.state === 'switching') return toast('正在转交，请稍候');
    work.ensure();
    RemoteSheet.open(RemoteSwitch.page(work, of(), {
      reopen: choice => {
        if (limitOf()) {
          if (!choice.tool && (!choice.model || choice.model === terminal.model)) throw new Error('请选择其他 AI 或模型');
          return chooseLimit('switch', choice.tool || terminal.tool, choice.model, choice.effort);
        }
        if (canLazyResume()) {
          if (choice.tool) return setPendingSwitch(choice);
          terminal.model = choice.model || '';
          terminal.effort = choice.effort || '';
          if (choice.mode !== undefined) terminal.mode = choice.mode || '';
          header(); stands();
          toast('已选择，发消息时生效');
          return Promise.resolve();
        }
        return reopen('chat', choice);
      },
      stage: setPendingSwitch,
      pending: pendingSwitch,
      busy: () => state === 'busy' || state === 'confirm' || sendingPictures || handingOver || mine.size ? '这一轮结束后再切换' : ''
    }), '切换 AI 与模型');
  };

  // The same conversation in a new terminal of the phone's: closed here, and gone on with there once the computer has
  // let it go. `form`: 'chat' to go on with it as a conversation (restarted: its tool started anew, `more` the model,
  // effort and permission mode it goes on with), '' in a terminal's screen.
  async function reopen(form, more = {}) {
    if (handingOver || sendingPictures || startingChat) return;
    handingOver = true; stands();
    try { return await changeTerminal(form, more); }
    finally { handingOver = false; stands(); }
  }
  async function changeTerminal(form, more) {
    const { tool, dir, session, id: was } = terminal;
    const tail = () => bridge().teamQuery ? bridge().teamQuery() : (new URLSearchParams(location.search).get('from') === 'bench' ? '&from=bench' : '');
    if (form !== 'chat' && !['claude', 'codex'].includes(tool)) throw new Error('这个工具不支持切换到终端界面');
    if (form === 'chat' && terminal.state !== 'closed' && 'model' in more && !more.restart) {
      const id = await RemoteChatSwitch(terminal, { tool, ...more }, work.has('chat-empty'), {
        send: op => work.terminal(op), overview: () => work.api('api/terminal'),
        read: id => work.api('api/terminal?terminal=' + id + '&after=0'), prepare: prepareSwitch,
        confirm: text => RemoteSheet.confirm({ title: '切换 AI', text, label: '切换', act: sheet => sheet.close(true) }).result
      });
      if (id) return followReplacement(id);
      if (more.tool && more.tool !== tool) {
        if (!work.has('handover') || !terminal.session) throw new Error('请更新电脑端和中转后再交接对话');
        return setPendingSwitch(more);
      }
    }
    if (form === 'chat' && terminal.state !== 'closed' && 'model' in more && work.has('chat-model') && work.has('reopen')) {
      const { model, effort, mode } = more;
      await prepareSwitch();
      const started = await work.terminal({
        action: 'start', tool, dir, form, reopen: was, model, effort: effort || '',
        ...(mode && mode !== terminal.mode ? { mode } : {})
      });
      return followReplacement(started.terminal);
    }
    // shown the other way as it is: the computer ends this one and goes on with it in one step (`reopen`)
    if (!Object.keys(more).length && form !== 'chat' && session && terminal.state !== 'closed' && work.has('reopen') && (tool === 'claude' || tool === 'codex')) {
      const { status, body } = await bridge().post({ action: 'start', id: newId(), tool, dir, reopen: was });
      if (status !== 200) throw new Error(body.error || '没有打开');
      location.replace('../terminal/?id=' + body.terminal + tail());
      return;
    }
    if (terminal.state !== 'closed') {
      bridge().send({ action: 'close' });
      for (let n = 0; n < 40; n++) {
        await new Promise(done => setTimeout(done, 500));
        try {
          const list = await (await fetch('../api/terminal', { credentials: 'same-origin', cache: 'no-store' })).json();
          const listed = session ? (list.sessions || []).find(s => s.id === session && s.tool === tool) : null;
          const open = (list.terminals || []).some(t => t.id === was && (t.state === 'running' || t.state === 'starting'));
          if (!open && (!session || !listed || !listed.live)) break;
        } catch (error) { /* asked again */ }
      }
    }
    const start = Object.assign({ action: 'start', id: newId(), tool, dir, history: false }, session ? { session } : {}, form ? { form } : {}, more);
    const { status, body } = await bridge().post(start);
    if (status !== 200) throw new Error(body.error || '没有打开');
    location.replace((form === 'chat' ? '?id=' : '../terminal/?id=') + body.terminal + tail());
  }
  async function inTerminal() {
    toast('正在转到终端…');
    try { await reopen(''); } catch (error) { toast(error.message); }
  }
  // ---- the menu: what the conversation is, what is done with it (handed to another AI, asked at a time), its
  // name, and how it is read. Each opens as a page of the same sheet (../ui/sheet.js, ../ui/work.js).
  const work = RemoteWork.forPage('../', toast);
  const skinList = () => {
    const cur = saved('skin', 'paper');
    const items = Object.keys(window.RemoteCliSkins).map(key => { const k = window.RemoteCliSkins[key]; return { key, name: k.name, bg: (k.chat && k.chat.bg) || k.bg || k.t.background, bubble: (k.chat && k.chat.userBg) || k.accentSoft, termBg: k.t.background, ink: k.t.foreground, muted: k.muted, accent: k.accent, current: key === cur }; });
    items.unshift({ key: 'auto', name: '跟随系统', follow: true, current: cur === 'auto' });
    return items;
  };
  const READING = {
    text: ['字号', [['small', '小'], ['normal', '标准'], ['large', '大'], ['larger', '特大']], 'normal'],
    readline: ['行距', [['tight', '紧凑'], ['normal', '标准'], ['loose', '宽松']], 'normal'],
    readfont: ['字体', [['sans', '默认'], ['serif', '衬线'], ['mono', '等宽']], 'sans'] };
  const STATE = { busy: ['正在执行', 'var(--busy)'], confirm: ['等你确认', 'var(--bad)'], starting: ['正在启动', 'var(--accent)'], idle: ['等你的消息', 'var(--good)'], ended: ['已结束', 'var(--muted)'] };
  const of = () => ({ limit: limitOf(), id: terminal.session || '', empty: terminal.empty, tool: terminal.tool, title: terminal.title || TOOLS[terminal.tool], dir: terminal.dir || '', terminal: terminal.id, model: terminal.model || '', effort: terminal.effort || '', mode: terminal.mode || '' });
  function menuPage() {
    const { ui } = RemoteSheet;
    let refreshed = false;
    return { title: '对话', build(p) {
      if (!refreshed) {
        refreshed = true;
        work.fresh().then(p.refresh);
      }
      const ended = terminal.state === 'closed', kind = ended ? 'ended' : terminal.state === 'starting' ? 'starting' : state;
      const [label, colour] = STATE[kind] || STATE.idle;
      const standing = kind === 'idle' ? idleLabel() : label;
      p.body.append(ui.who({ icon: ['claude', 'agy'].includes(terminal.tool) ? terminal.tool : 'codex', tint: ['claude', 'agy'].includes(terminal.tool) ? terminal.tool : 'codex', title: terminal.title || TOOLS[terminal.tool] || '对话',
        line: (TOOLS[terminal.tool] || terminal.tool) + (terminal.dir ? ' · ' + terminal.dir : '') + ' · ' + (device.online ? standing : '电脑离线'), state: device.online ? colour : 'var(--bad)' }));
      const noSession = terminal.session ? '' : '发出第一条消息后才能使用';
      p.body.append(ui.tiles([
        { id: 'menu-schedule', icon: 'clock', tint: 'time', label: '定时提问', why: noSession || (ended ? '对话已结束，先继续这段对话' : ''), say: toast, act: () => work.schedules(p.sheet, of()) },
        { id: 'menu-files', icon: 'folder', tint: 'file', label: '项目文件', why: terminal.dir ? '' : '这段对话不在项目里', say: toast, act: () => { p.sheet.close(null, true); location.href = '../files/?dir=' + encodeURIComponent(terminal.dir) + '&from=terminal'; } },
        { id: 'menu-copy', icon: 'copy', tint: 'copy', label: '复制全文', say: toast, act: async () => { p.sheet.close(null); toast(await RemoteSheet.copy(said.innerText.trim()) ? '已复制整段对话' : '没能复制，请长按选择文字'); } }]));
      const rows = [];
      if (terminal.team) {
        rows.push(ui.row({ icon: 'relay', tint: 'agy', id: 'menu-team', label: '查看任务', value: '已加入', go: () => { p.sheet.close(null, true); openTeam(terminal.team); } }));
      } else if (terminal.session && work.has('work') && work.takersOf(terminal.session).length > 0) {
        rows.push(ui.row({ icon: 'hand', tint: 'muted', id: 'menu-forward', label: '转发给其他对话', detail: '把当前进展摘要发给另一段开着的对话', go: () => work.handoff(p.sheet, of()) }));
      }
      if (!ended && (work.has('teams-models') || work.has('chat-params'))) {
        rows.push(ui.row({ icon: 'sliders', tint: 'codex', id: 'menu-params', label: '模型与参数', value: paramsSummary() || '默认', go: () => p.sheet.push(RemoteRestart.paramsPage(work, of(), choice => reopen('chat', choice))) }));
      } else if (canLazyResume() && (work.has('teams-models') || work.has('chat-params'))) {
        rows.push(ui.row({ icon: 'sliders', tint: 'codex', id: 'menu-params', label: '模型与参数', value: paramsSummary() || '默认', go: () => p.sheet.push(RemoteRestart.paramsPage(work, of(), choice => {
          terminal.model = choice.model || ''; terminal.effort = choice.effort || '';
          if (choice.mode !== undefined) terminal.mode = choice.mode || '';
          header(); stands(); toast('已选择，发消息时生效'); return Promise.resolve();
        })) }));
      }
      if (!standbyMode) rows.push(ui.row({ icon: 'pen', tint: 'muted', label: '重命名', value: terminal.title || '', go: () => p.sheet.push(renamePage()) }));
      if (terminal.session && !standbyMode) rows.push(ui.row({ icon: 'refresh', tint: 'muted', label: '重启对话', go: () => p.sheet.push(RemoteRestart.page(work, of(), choice => reopen('chat', choice))) }));
      if (terminal.session && terminal.dir && ['claude', 'codex'].includes(terminal.tool) && !terminal.empty && !terminal.team) rows.push(ui.row({ icon: 'term', tint: 'muted', label: '在终端界面中继续', go: () => p.sheet.push(ui.confirm({ title: '在终端界面中继续', text: '同一段对话改在 ' + (TOOLS[terminal.tool] || terminal.tool) + ' 自己的终端界面里继续，之后可以再换回对话。', label: '在终端界面中继续', busy: '正在转到终端…', act: async sheet => { sheet.close(null, true); await inTerminal(); } })) }));
      if (ended && terminal.session && !standbyMode) rows.push(ui.row({ icon: 'play', tint: 'good', label: '继续这段对话', act: () => { p.sheet.close(null, true); bridge().again(); } }));
      p.body.append(ui.section('对话', ui.group(...rows)));
      const chosenSkin = saved('skin', 'paper');
      const skin = window.RemoteCliSkins[chosenSkin] || window.RemoteCliSkins.paper;
      p.body.append(ui.section('阅读', ui.group(ui.row({ icon: 'look', tint: 'look', label: '外观', value: chosenSkin === 'auto' ? '跟随系统' : skin.name, go: () => p.sheet.push(lookPage()) }),
        ...Object.keys(READING).map(key => { const [name, choices, usual] = READING[key]; return ui.row({ label: name, end: ui.seg(choices, saved(key, usual), value => { keep(key, value); reader.change(paint); }, { label: name }) }); }))));
      if (!ended) p.body.append(ui.group(ui.row({ label: '结束对话', danger: true, act: () => p.sheet.push(ui.confirm({ title: '结束对话', text: '正在执行的会被中断。对话保存在电脑上，之后可以继续。', label: '结束对话', kind: 'danger', act: sheet => { sheet.close(null); bridge().send({ action: 'close' }); } })) })));
    } };
  }
  function renamePage() {
    const { ui } = RemoteSheet;
    return { title: '重命名', build(p) {
      const box = ui.input({ id: 'chat-name', value: terminal.title || '', max: 60, label: '对话名称' });
      setTimeout(() => { box.focus(); box.select(); }, 280);
      const save = ui.go('保存', async () => {
        const title = box.value.trim();
        if (!title) throw new Error('请写下名称');
        const { status, body } = await bridge().post({ action: 'rename', id: newId(), terminal: terminal.id, title });
        if (status !== 200) throw new Error(body.error || '没有保存');
        terminal.title = title; header();
        p.sheet.goBack();
      }, { busy: '正在保存…', id: 'rename-save' });
      box.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); save.button.click(); } });
      p.body.append(box);
      p.foot.append(...save.nodes);
    } };
  }
  function lookPage() {
    const { ui } = RemoteSheet;
    return { title: '外观', build(p) {
      p.body.append(ui.swatches(skinList(), key => { keep('skin', key); paint(); }), ui.note('对 App 的所有页面生效'));
    } };
  }
  $('menu').onclick = () => {
    if (!terminal) return;
    work.ensure();
    RemoteSheet.open(menuPage(), '对话选项');
  };

  // ---- what the bridge asks of this page
  window.TerminalUI = {
    receive,
    error: recoverReplacement,
    connection(info) {
      const link = $('link');
      link.hidden = info.state === 'connected' || info.state === 'paused' || (info.state === 'connecting' && !info.reconnects);
      link.textContent = info.state === 'offline' ? '连接已断开，已显示的内容和草稿保留' : '正在重新连接，已显示的内容和草稿保留…';
    },
    inputState(state, op, message) {
      const p = op && mine.get(op.id);
      if (!p) { if (message) toast(message); return; }
      p.state = state; p.error = message || '';
      saveMine();
      if (state === 'accepted') acknowledge(p);
      if (p.node) reader.change(() => { const next = bubble(p); p.node.replaceWith(next); p.node = next; });
    },
    inputError(message, typed, op) {
      if (op && op.action === 'say' && mine.has(op.id)) {
        window.TerminalUI.inputState('rejected', op, message);
        return;
      }
      if (op && op.action === 'answer') { answering.delete(op.ask); drawAsks(); }
      toast(message);
    },
    dictated: text => {
      const val = box.value;
      const hasPos = typeof box.selectionStart === 'number' && typeof box.selectionEnd === 'number';
      const start = hasPos ? box.selectionStart : val.length, end = hasPos ? box.selectionEnd : val.length;
      const before = val.slice(0, start), after = val.slice(end);
      const gap = /[A-Za-z0-9]$/.test(before) && /^[A-Za-z0-9]/.test(text) ? ' ' : '';
      const inserted = gap + text;
      box.value = before + inserted + after;
      const caret = before.length + inserted.length;
      if (hasPos) try { box.setSelectionRange(caret, caret); } catch (error) { /* unfocused */ }
      draft.set(box.value); grow();
    },
    skins: () => [], spacings: () => [], screenText: () => said.innerText
  };
  // External shell workers have no chat task event. Reuse the overview's cache and
  // in-flight request, including a short grace period for a late index update.
  let watchedParent, watchTasksUntil = 0, checkingTasks = false;
  setInterval(() => {
    if (document.hidden) return;
    if (terminal?.session && ['claude', 'codex'].includes(terminal.tool) && work.has('task-links')) {
      if (state === 'busy' || [...tasks.values()].some(c => c.event.state === 'running' && !c.streamed))
        watchTasksUntil = Date.now() + 30000;
      if (watchTasksUntil > Date.now() && !checkingTasks) {
        checkingTasks = true;
        const previous = work.data;
        work.ensure().then(data => { if (data !== previous) restoreTasks(data); }).finally(() => { checkingTasks = false; });
      }
    }
    if ($('stands').className === 'busy') $('clock').textContent = worked(Date.now() - (compactSince || since));
    mine.forEach(p => { if (p.node && p.sentAt && !p.node.classList.contains('failed')) p.node.querySelector('small').textContent = receiptLabel(p); });
    tasks.forEach(card => { if (!card.event.ended && card.node.isConnected) taskTime(card); });
  }, 1000);
  paint();
  grow();
  document.addEventListener('DOMContentLoaded', async () => {
    canRich = await richText();
    if (bridge()) bridge().ready();
    if (standbyMode) await loadStandby();
  });
})();
