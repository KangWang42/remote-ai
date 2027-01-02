/* 新建对话: where a new conversation begins, and with which AI. One list: an AI the computer runs as a conversation
   (Claude Code, Codex, Antigravity, through the tool's structured mode, shown as a conversation, chat/) is begun as
   one, and can be shown on its tool's own screen later from the conversation's menu; on a computer that runs none,
   the desktop app of Codex or of Claude, which opens with the first words in its box. The other tools, and the
   shell, begin as terminals. A held press on a conversation's tool on a project's page opens its desktop app on the
   computer instead, where the computer offers that. A project's page offers them for that project (`draw`); 任务, and
   the app's own lists, for every project (`anywhere`). */
(() => {
  'use strict';
  const page = window.RemoteCliPage, { $, el, ICON, TOOLS, api, newId, toast, openSheet } = page;
  const APPS = { codex: 'Codex', claude: 'Claude', agy: 'Antigravity', gemini: 'Gemini', opencode: 'OpenCode', cursor: 'Cursor', cline: 'Cline', kiro: 'Kiro', copilot: 'Copilot', pi: 'Pi', omp: 'OMP' };
  const CHAT_ORDER = ['codex', 'claude', 'agy', 'gemini', 'opencode', 'cursor', 'cline', 'kiro', 'copilot', 'pi', 'omp'];
  // what the computer offers: conversations (app) and terminals (term). Where the computer runs no
  // conversation of a tool, 应用 opens that tool's desktop app on the computer instead.
  const policy = window.RemoteToolPolicy;
  const desktop = tool => policy.visible(page.data.device, tool) && page.has(tool + '-desktop-open');
  const viaShell = 'agy-shell';
  function offered() {
    const device = page.data.device;
    const term = Object.keys(TOOLS).filter(tool => (device.tools || []).includes(tool) && policy.visible(device, tool));
    // Before 1.7.14 the relay discarded agy even when the Windows agent advertised it.
    const version = /^1\.(\d+)\.(\d+)$/.exec(page.relayVersion);
    const oldRelay = version && (+version[1] < 7 || (+version[1] === 7 && +version[2] < 14));
    if (oldRelay && device.shell === 'PowerShell' && term.includes('shell') && !term.includes('agy')) {
      term.splice(term.indexOf('shell'), 0, viaShell);
    }
    const chatApps = CHAT_ORDER.filter(tool => page.chatOk(tool) && policy.visible(device, tool));
    return { app: chatApps.length ? chatApps : ['codex', 'claude', 'agy'].filter(tool => desktop(tool)), term };
  }
  // a desktop app is named as one, beside the same tool's terminal
  function named(kind, tool) {
    if (kind === 'desk') return APPS[tool] + ' 桌面版';
    if (tool === 'agy' || tool === viaShell) return kind === 'app' && !page.chatOk('agy') && desktop('agy') ? APPS.agy + ' 桌面版' : APPS.agy;
    return kind !== 'app' ? TOOLS[tool] : page.chatOk(tool) ? APPS[tool] : APPS[tool] + ' 桌面版';
  }
  const tile = (kind, tool, props) => {
    const icon = tool === viaShell ? 'agy' : tool;
    return el('button', Object.assign({ type: 'button' }, props), el('span', { className: 'tool ' + icon, html: ICON[icon] || ICON.mark }), el('span', { textContent: [named(kind, tool), policy.summary(page.data.device, tool)].filter(Boolean).join(' · ') }));
  };
  // Resolves with whether the page goes on with what began (a conversation's or a terminal's page), as everything
  // here does: where it does not, a page that the app opened for this is left for the app's list again.
  async function begin(kind, tool, project, params) {
    if (tool === viaShell) {
      return page.startAgyShell(project);
    }
    if (kind === 'desk') return inApp(tool, project, params?.text);
    return kind !== 'app' ? page.start(tool, project, undefined, false, false, undefined, params) : page.chatOk(tool) ? page.chat(tool, project, undefined, false, undefined, params) : inApp(tool, project, params?.text);
  }

  // What can be begun, one list: { tool, kind } with kind 'app' (a conversation, or the tool's desktop app), 'desk'
  // (the desktop app beside that tool's conversation) or 'term'.
  // The conversations first, then the terminals, the shell last. A tool begun as a conversation has no terminal of
  // its own here (the conversation can be shown on its screen); one whose desktop app is offered keeps its terminal.
  function choices(has) {
    const terms = has.term.filter(tool => !(has.app.includes(tool) && page.chatOk(tool)));
    return has.app.map(tool => ({ tool, kind: 'app' })).concat(
      has.app.filter(tool => page.chatOk(tool) && desktop(tool)).map(tool => ({ tool, kind: 'desk' })),
      terms.filter(tool => tool !== 'shell').map(tool => ({ tool, kind: 'term' })), terms.filter(tool => tool === 'shell').map(tool => ({ tool, kind: 'term' })));
  }
  const keyOf = one => one.kind + ':' + one.tool;

  function draw(project) {
    const box = $('begin');
    box.replaceChildren(el('button', { type: 'button', className: 'solid wide', disabled: !page.usable(), textContent: '新任务',
      onclick: () => anywhere(project) }));
  }

  async function anywhere(project = page.project, timed = false) {
    if (!page.usable()) { toast('电脑离线，暂时不能新建'); return false; }
    const editor = composer(project, timed, 'new');
    const sheet = RemoteSheet.open({ title: '新任务', build(p) { editor.update(p.sheet); p.body.append(editor.form); } });
    return !!(await sheet.result) || !!RemoteSheet.current;
  }

  // One draft per open sheet or dispatch tab. Subpages reuse the form, including the receipt for retries.
  function composer(project = '', timed = false, prefix = 'new') {
    const teams = RemoteTeams, robots = RemoteRobots, timing = RemoteTiming;
    const id = name => prefix + '-' + name;
    const button = (name, textContent, onclick) => el('button', { id: id(name), type: 'button', textContent, onclick });
    const select = (name, label, values) => el('select', { id: id(name), ariaLabel: label, onchange: () => { duplicate = selectedFollow = null; update(); } },
      ...values.map(([value, textContent]) => el('option', { value, textContent })));
    const projects = () => page.data.device.workspaces || [];
    const chatTools = () => offered().app.filter(page.chatOk);
    let sheet, duplicate, last, busy = false, picked = project ? [project] : [], selectedFollow = null;
    const method = select('method', '安排方式', []);
    let offers = '';
    // what the computer can do is read after the page is drawn, and changes when it is updated
    function offer() {
      const list = [...(page.has('teams') ? [['', '自动安排'], ...teams.able().map(t => [t, (TOOLS[t] || t) + ' 领队'])] : []), ['chat', '只开一个对话']];
      const now = JSON.stringify(list);
      if (now === offers) return;
      const kept = method.options.length > 1 && method.value;
      offers = now;
      method.replaceChildren(...list.map(([value, textContent]) => el('option', { value, textContent })));
      method.value = list.some(([value]) => value === kept) ? kept : list[0][0];
    }
    const level = select('autonomy', '自治档位', Object.entries(teams.autonomy));
    const when = select('when', '执行时间', [['now', '现在'], ['later', '定时']]);
    if (timed) when.value = 'later';
    const goal = el('textarea', { id: id('goal'), rows: 3, maxLength: 4000, placeholder: '一句话说清要做什么', ariaLabel: '任务内容',
      oninput: () => { duplicate = null; selectedFollow = null; update(); } });
    const examples = el('div', { className: 'task-examples' }, ...RemoteRobotWords.examples.map((ex, n) => button('example-' + n, ex.name, () => {
      goal.value = ex.text; goal.dispatchEvent(new Event('input')); goal.focus();
    })));
    const chat = () => method.value === 'chat';
    const later = () => when.value === 'later';
    const auto = () => later() ? robots.autoProjects() : chat() || teams.autoProjects();
    const dirs = () => picked.length || auto() ? picked : projects().slice(0, 1);
    const choose = button('project', '', () => {
      if (!projects().length) return toast('请先添加一个项目');
      const picker = teams.projectsPage({ value: dirs(), multi: !chat() && teams.manyProjects(), auto: auto(),
        changed: value => { picked = value; duplicate = selectedFollow = null; update(); } });
      if (sheet) sheet.push(picker); else RemoteSheet.open(picker);
    });
    const time = timing.begin(), fields = el('div', { className: 'task-timing' });
    function showTime() {
      fields.replaceChildren(...timing.fields({ refresh: showTime }, time, { id: id('time'), next: '下次执行', days: page.has('schedule-days'), toast }));
    }
    function match() {
      const text = goal.value.trim();
      if (!text || later() || RemoteFollowUp.address(text)) return null;
      if (duplicate) return { kind: 'same', items: [duplicate] };
      const chats = page.things().filter(x => !x.team && !x.robot && !x.twice && !x.hidden && x.tool !== 'shell' &&
        (!dirs().length || dirs().includes(x.project)) && (x.live || x.s)).sort((a,b) => b.at - a.at).slice(0, 30);
      return RemoteWork.about(text, [...teams.candidates(dirs()), ...chats].sort((a,b) => (b.at || 0) - (a.at || 0)));
    }
    const hint = el('p', { className: 'task-match', role: 'status' });
    const choices = el('div', { className: 'task-match-choices', hidden: true });
    const send = button('send', '开始', () => submit(false));
    const supplement = button('supplement', '补充到原任务', () => submit(false, 'supplement'));
    const separate = button('separate', '仍然新建', () => submit(true));
    const more = button('more', '更多选项 ›', async () => {
      try {
        if (later()) return robots.begin(draft(), sheet);
        const seed = draft();
        await advancedChat(seed, sheet);
      } catch (error) { toast(error.message); }
    });
    const form = el('form', { className: 'task-compose', id: id('dispatch'), ariaLabel: '新任务', onsubmit: e => { e.preventDefault(); submit(false); } },
      goal, examples, hint, choices, el('div', { className: 'task-options' }, choose, method, level, when), fields,
      el('div', { className: 'task-submit' }, more, supplement, separate, send));
    function update(parent) {
      if (parent) sheet = parent;
      offer();
      const found = match(), item = found?.items?.[0], status = RemoteWork.label(item?.status);
      hint.hidden = !found;
      hint.textContent = found?.kind === 'follow' ? '这是说哪一件？' : found ? '好像在说「' + (item?.title || '原任务') + '」' + (found.kind === 'like' ? '，可以补充到原任务' : status ? '（' + status + '）' : '') : '';
      choices.replaceChildren();
      choices.hidden = found?.kind !== 'follow';
      if (found?.kind === 'follow') found.items.slice(0, 3).forEach(candidate => {
        const picked = selectedFollow === candidateKey(candidate);
        choices.append(el('button', { type: 'button', className: 'choice', ariaPressed: String(picked), textContent: (candidate.title || '原任务') + (candidate.status ? ' · ' + RemoteWork.label(candidate.status) : ''), onclick: () => { selectedFollow = candidateKey(candidate); update(); } }));
      });
      examples.hidden = !!goal.value;
      choose.textContent = (dirs().length > 1 ? dirs().length + ' 个项目' : dirs()[0] || teams.autoLabel(goal.value)) + ' ▾';
      when.hidden = !robots.supported();
      level.hidden = chat() || !page.has(later() ? 'robots-v2' : 'teams-autonomy');
      fields.hidden = !later();
      if (later() && !fields.childElementCount) showTime();
      const selected = targetOf(found);
      supplement.hidden = found?.kind !== 'like';
      separate.hidden = !found || found.kind === 'like';
      separate.textContent = found?.kind === 'follow' ? '新建任务' : '仍然新建';
      send.textContent = busy ? '发送中…' : selected && found.kind !== 'like' ? '补充到原任务' : later() ? '保存' : RemoteFollowUp.address(goal.value) ? '发送到原目标' : '开始';
      for (const node of form.elements) node.disabled = busy || !page.usable();
      if (found?.kind === 'follow' && !selected) send.disabled = true;
    }
    function candidateKey(x) { return x.s || x.t ? x.tool + ':' + (x.s?.id || x.t.id) : 'team:' + x.id; }
    function targetOf(found) {
      return found?.kind === 'follow' ? found.items.find(x => candidateKey(x) === selectedFollow) : found?.items[0];
    }
    function draft() {
      const value = { ...time, dirs: dirs(), goal: goal.value.trim(), auto_dir: !dirs().length, autonomy: level.value, leader: chat() ? '' : method.value };
      const key = JSON.stringify([value, method.value, when.value]);
      if (!last || last.key !== key) last = { key, id: newId(), receipt: newId() };
      return { ...value, id: last.id };
    }
    async function submit(force, action = 'main') {
      if (busy || !page.usable()) return;
      const data = draft(), text = data.goal, found = match();
      const target = !force && (action === 'supplement' || found?.kind !== 'like') ? targetOf(found) : null;
      if (!force && found?.kind === 'follow' && !target) return;
      busy = true; update();
      try {
        if (!text && (!chat() || later())) throw new Error('请先写下要做的事');
        if (target) {
          if (target.s || target.t) {
            if (target.status === 'waiting') throw new Error('请先处理原对话的确认请求');
            if (!target.live && target.s && page.chatOk(target.tool)) {
              if (!await page.chat(target.tool, target.project, target.s.id, false, null, { text, operation: last.receipt })) return;
            } else { await page.sayTo({ ...target, id: target.s?.id }, text, last.receipt); toast('已送达'); }
          } else await teams.supplement(target, text, last.receipt);
        } else if (!later() && RemoteFollowUp.address(text)) {
          await teams.dispatch(data);
        } else {
          if (!projects().length) { sheet?.close('projects'); page.go('projects', true); return toast('请先添加一个项目'); }
          if (data.dirs.some(dir => !projects().includes(dir))) throw new Error('原项目已不可用，请重新选择项目');
          if (chat() && data.dirs.length > 1) throw new Error('请选择一个项目');
          if (later()) await robots.schedule(data);
          else if (chat()) {
            if (!chatTools().length) return advancedChat(data);
            const tool = chatTools().find(t => 'app:' + t === page.saved('newtool', '')) || chatTools()[0];
            const dir = data.dirs[0] || teams.matchProjects(text)[0] || projects()[0];
            if (!await page.chat(tool, dir, null, false, null, { text, operation: last.receipt })) return;
          } else if (!page.has('teams-roster')) return teams.begin(data, sheet);
          else {
            duplicate = await teams.dispatch({ ...data, separate: force });
            if (duplicate) return;
          }
        }
        const started = !target && !later() && !chat() && !RemoteFollowUp.address(text);
        goal.value = ''; picked = []; duplicate = last = selectedFollow = null;
        sheet?.close('sent', chat() && !later() || !!target?.s && !target.live);
        if (started) {
          if (sheet) await sheet.result;
          page.go('tasks');
          document.querySelector(`[data-team="${data.id}"]`)?.scrollIntoView({ block: 'nearest' });
        }
      } catch (error) { toast(error.message); }
      finally { busy = false; update(); }
    }
    goal.onkeydown = e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) { e.preventDefault(); submit(false); } };
    update();
    return { form, update };
  }

  // ---- model catalog cache for the visual parameter bar inside 新建对话
  let modelCatalog = null;
  let modelAsking = 0;
  async function loadModels(force, selected) {
    const d = window.RemoteTeamDefaults;
    if (!d || !page.has('teams-models') || !page.usable()) return;
    const tool = policy.selected(page.data.device, selected);
    const body = { id: newId(), action: 'team_models' };
    if (tool) body.tool = tool;
    if (force) body.refresh = true;
    modelAsking++;
    try {
      const res = await api('api/work', body);
      if (tool && !res.models?.[tool]) return toast('请更新电脑端和中转后再读取模型');
      modelCatalog = { ...modelCatalog, ...d.normalizeModels(res.models) };
    } catch {
      if (tool) toast('未读到模型，请检查连接');
    } finally {
      modelAsking--;
    }
  }

  // ---- for every project: the kinds, the tools of the one that stands open, optional visual parameters, and the projects.
  // The tool used last stays chosen, so that a press on a project begins.
  async function advancedChat(seed, sheet) {
    if (!page.usable()) { toast('电脑离线，暂时不能新建'); return false; }
    const data = page.data, has = offered(), d = window.RemoteTeamDefaults;
    const latest = name => Math.max(0, ...(data.terminals || []).filter(t => t.dir === name).map(t => t.created || 0), ...(data.sessions || []).filter(s => s.dir === name).map(s => s.updated || 0));
    const names = (data.device.workspaces || []).slice().sort((a, b) => latest(b) - latest(a));
    if (!has.app.length && !has.term.length) { toast('电脑上没有可用的工具'); return false; }
    // a conversation begins in a project: without one, the page of projects is shown, where one is added
    if (!names.length) { toast('请先添加一个项目'); page.go('projects', true); return true; }
    const picked = await openSheet((form, finish) => {
      const tools = el('div', { className: 'tools', role: 'group', ariaLabel: '工具' });
      const paramBox = el('div', { className: 'begin-params', hidden: true });
      let tool = '', kind = 'app', paramsOpen = false;
      const overrides = {};
      const maxMode = (data.device && data.device.max_mode) || '';
      const configurable = t => CHAT_ORDER.includes(t) && (page.has('teams-models') || page.has('chat-params'));
      const stateFor = t => {
        if (!overrides[t]) {
          const base = d ? d.savedParams(t, maxMode) : {};
          overrides[t] = { model: base.model || '', effort: base.effort || '', mode: base.mode || '' };
        }
        return overrides[t];
      };
      const drawParams = () => {
        if (!d || kind === 'desk' || !configurable(tool) || (kind === 'app' && !page.chatOk(tool))) { paramBox.hidden = true; return; }
        paramBox.hidden = false;
        const st = stateFor(tool);
        const list = (modelCatalog && modelCatalog[tool]) || [];
        if (st.model && list.length && !list.some(m => m.id === st.model)) {
          st.model = '';
          st.effort = '';
        }
        const entry = d.modelEntry(tool, st.model, modelCatalog);
        const defaultEntry = list.find(m => m.isDefault);
        const efforts = entry && Array.isArray(entry.efforts) ? entry.efforts : [];
        if (st.effort && efforts.length && !efforts.includes(st.effort)) st.effort = '';
        const summary = [
          st.model ? d.modelLabel(tool, st.model, modelCatalog) : (defaultEntry ? '默认 · ' + defaultEntry.label : '默认模型'),
          st.effort ? '思考 ' + d.shortEffortLabel(st.effort) : '',
          st.mode && tool !== 'agy' ? d.modeLabel(st.mode, true) : ''
        ].filter(Boolean).join(' · ');
        const hasCustom = !!(st.model || st.effort || (st.mode && tool !== 'agy'));
        const headBtn = el('button', {
          type: 'button', className: 'begin-params-toggle' + (hasCustom ? ' active' : ''),
          'aria-expanded': String(paramsOpen),
          onclick: () => { paramsOpen = !paramsOpen; if (paramsOpen) loadModels(false, tool).then(() => { if ($('sheet').open) drawParams(); }); drawParams(); }
        }, el('span', { className: 'begin-params-label', textContent: '运行参数' }),
          el('span', { className: 'begin-params-val', textContent: summary }),
          el('span', { className: 'begin-params-chev', textContent: paramsOpen ? '收起 ▴' : '调整 ▾' }));
        const parts = [headBtn];
        if (paramsOpen) {
          const panel = el('div', { className: 'begin-params-panel' });
          if (page.has('teams-models')) panel.append(el('button', { type: 'button', className: 'begin-chip', textContent: '刷新模型',
            onclick: () => loadModels(true, tool).then(drawParams) }));
          if (list.length) {
            const mChips = el('div', { className: 'begin-chips', role: 'group', ariaLabel: '模型' },
              ...[['', '工具默认']].concat(list.map(m => [m.id, m.label])).map(([id, label]) =>
                el('button', {
                  type: 'button', className: 'begin-chip', 'aria-pressed': String(st.model === id),
                  textContent: label,
                  onclick: () => { st.model = id; st.effort = ''; drawParams(); }
                })));
            panel.append(el('div', { className: 'begin-param-row' }, el('span', { className: 'begin-param-k', textContent: '模型' }), mChips));
          } else if (modelAsking) {
            panel.append(el('p', { className: 'begin-param-hint', textContent: '正在读取电脑端可用模型…' }));
          }
          if (efforts.length && page.has('teams-effort')) {
            const eChips = el('div', { className: 'begin-chips', role: 'group', ariaLabel: '思考深度' },
              ...[['', '默认']].concat(efforts.map(e => [e, d.shortEffortLabel(e)])).map(([val, label]) =>
                el('button', {
                  type: 'button', className: 'begin-chip', 'aria-pressed': String(st.effort === val),
                  textContent: label,
                  onclick: () => { st.effort = val; drawParams(); }
                })));
            panel.append(el('div', { className: 'begin-param-row' }, el('span', { className: 'begin-param-k', textContent: '思考深度' }), eChips));
          }
          if (tool !== 'agy' && page.has('chat-params')) {
            const allowed = d.MODE_ORDER.filter(m => d.modeAllowed(m, maxMode));
            const mdChips = el('div', { className: 'begin-chips', role: 'group', ariaLabel: '权限模式' },
              ...[['', '跟随电脑']].concat(allowed.map(m => [m, d.MODE_LABELS[m]])).map(([val, label]) =>
                el('button', {
                  type: 'button', className: 'begin-chip', 'aria-pressed': String(st.mode === val),
                  textContent: label,
                  onclick: () => { st.mode = val; drawParams(); }
                })));
            panel.append(el('div', { className: 'begin-param-row' }, el('span', { className: 'begin-param-k', textContent: '权限模式' }), mdChips));
          }
          parts.push(panel);
        }
        paramBox.replaceChildren(...parts);
      };
      const show = () => {
        const options = choices(has), kept = page.saved('newtool', '');
        const chosen = options.find(one => keyOf(one) === kept) || options[0];
        tool = chosen.tool; kind = chosen.kind;
        tools.replaceChildren(...options.map(one => tile(one.kind, one.tool, { ariaPressed: String(one === chosen), onclick: event => {
          tool = one.tool; kind = one.kind; page.keep('newtool', keyOf(one));
          tools.querySelectorAll('button').forEach(button => button.setAttribute('aria-pressed', String(button === event.currentTarget)));
          if (policy.selected(data.device, tool)) loadModels(false, tool).then(drawParams);
          drawParams();
        } })));
        drawParams();
      };
      show();
      // Older computers rely on a forced refresh when reopening a cached catalog.
      if (page.has('teams-models')) loadModels(!page.has('tool-policy') && !!modelCatalog)
        .then(() => { if ($('sheet').open) drawParams(); });
      form.append(el('div', { className: 'head' }, el('h3', { textContent: '对话与终端' })), tools, paramBox,
        page.has('teams') ? el('button', { type: 'button', className: 'choice', id: 'add-team', textContent: '分工协作、写审与比稿 ›', onclick: () => finish({ team: true }) }) : '',
        el('p', { className: 'quiet', textContent: '选择项目后创建' }),
        el('div', { className: 'anywhere folders' }, ...names.sort((a,b) => Number(seed.dirs.includes(b)) - Number(seed.dirs.includes(a))).map(name => el('button', { type: 'button', className: 'choice', onclick: () => {
          const st = configurable(tool) ? stateFor(tool) : null;
          const params = st ? Object.assign({}, st.model ? { model: st.model } : {}, st.effort ? { effort: st.effort } : {}, st.mode && tool !== 'agy' ? { mode: st.mode } : {}) : undefined;
          finish({ kind, tool, name, params });
        } },
          el('span', { className: 'tool folder', html: ICON.folder }), el('span', { textContent: name }), el('span', { className: 'chev', html: ICON.chev })))));
    });
    if (!picked) return false;
    if (picked.team) { RemoteTeams.begin(seed, sheet); return false; }
    if (seed.goal && picked.kind === 'term') { toast('请用对话发送任务内容'); return false; }
    return begin(picked.kind, picked.tool, picked.name, { ...picked.params, text: seed.goal, operation: seed.id });
  }

  // ---- in an application
  // Direct desktop apps (Antigravity) create a live conversation and optionally send the first words right away;
  // draft-handoff apps (Codex, Claude) open the project with the draft in their box and enter once sent on the computer.
  // An answer that was lost is asked for again under the same operation id so the application is not opened twice.
  async function inApp(tool, project, value = '') {
    const app = APPS[tool] || tool;
    const direct = tool === 'agy';
    const entered = await openSheet((form, finish) => {
      const draft = el('textarea', {
        id: 'desktop-draft', value, rows: 4, maxLength: direct ? 8000 : 1000,
        placeholder: direct ? '输入第一句话（可留空仅新建）' : '第一句话',
        ariaLabel: '第一句话', autocapitalize: 'off', spellcheck: false
      });
      const status = el('p', { role: 'status', 'aria-live': 'polite', className: 'quiet' });
      let operation = null;
      const labelOf = () => direct ? (draft.value.trim() ? '在 ' + app + ' 中新建并发送' : '在 ' + app + ' 中新建') : '在 ' + app + ' 中打开';
      const button = el('button', { type: 'button', className: 'choice solid', textContent: labelOf(), onclick: async () => {
        if (button.disabled) return;
        if (!operation) operation = { id: newId(), action: 'app_open', tool, dir: project, draft: draft.value };
        button.disabled = true; draft.readOnly = true;
        status.textContent = direct ? '正在 ' + app + ' 中创建对话…' : '正在交给电脑上的 ' + app + '…';
        try {
          let answer = await api('api/terminal', operation);
          for (let n = 0; n < 60 && answer.state === 'queued' && status.isConnected && $('sheet').open; n++) {
            await new Promise(resolve => setTimeout(resolve, 400));
            answer = await api('api/terminal', operation);
          }
          if (answer.state === 'queued') throw new Error('暂未收到结果，请查询同一次操作，或先检查电脑上的应用。');
          if (answer.error) { status.textContent = answer.error; button.textContent = '操作未确认'; return; }
          const result = answer.result || {};
          if (direct && result.status === 'created' && result.session) {
            status.textContent = result.message || (result.sent ? '已在 ' + app + ' 中新建并发送，正在进入对话…' : '已在 ' + app + ' 中新建，正在进入对话…');
            button.textContent = '正在进入对话…';
            try { await page.refresh(); } catch (error) { /* synthetic session still opens */ }
            if (!status.isConnected || !$('sheet').open) return;
            const found = (page.data && page.data.sessions || []).find(s => s.id === result.session && s.tool === tool);
            const sent = result.sent === true, text = draft.value.trim();
            const synthetic = {
              id: result.session, tool, dir: project, folder: '',
              title: text ? text.slice(0, 60) : app + ' · ' + project,
              updated: Date.now(), live: true, now: true, host: 'shared',
              origin: app + ' 桌面版', kind: app + ' 桌面版',
              status: sent ? 'busy' : 'waiting',
              reach: sent ? ['say', 'stop', 'answer'] : ['say'],
              transport: tool + '-desktop',
              ways: { say: tool + '-desktop', stop: sent ? tool + '-desktop' : '', answer: tool + '-desktop', end: '' },
              why: {}, can_takeover: false
            };
            finish({ session: found || synthetic });
            return;
          }
          const validUnknown = result.status === 'unknown' && (result.sent === false || (direct && result.sent === null));
          if (!(result.status === 'handed_off' && result.sent === false) && !validUnknown) throw new Error('未收到可确认的桌面操作结果，请查询同一次操作。');
          status.textContent = result.message || '请在电脑上检查 ' + app + '，内容尚未发送。';
          button.textContent = result.status === 'handed_off' ? '在电脑上发送后开始' : '结果未知，请检查电脑';
          if (result.status !== 'handed_off') return;
          const watch = setInterval(() => {
            if (!status.isConnected || !$('sheet').open) return clearInterval(watch);
            const came = (page.data.sessions || []).find(s => s.opened === operation.id);
            if (!came) return;
            clearInterval(watch);
            finish({ session: came });
          }, 1000);
        } catch (error) {
          status.textContent = error.message;
          button.textContent = '查询本次操作结果'; button.disabled = false;
        }
      } });
      draft.addEventListener('input', () => { if (!operation) button.textContent = labelOf(); });
      draft.addEventListener('keydown', event => { if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) { event.preventDefault(); button.click(); } });
      const fallback = !direct && page.chatOk(tool)
        ? el('button', { type: 'button', className: 'choice desktop-fallback', textContent: '改为在手机直接新建（同步历史）', onclick: () => finish({ fallbackChat: true }) })
        : '';
      form.append(el('h3', { textContent: app + ' · ' + project }), draft, button, status, fallback);
      // Leaving the sheet does not take back what was handed to the computer.
      setTimeout(() => { const cancel = form.querySelector('.cancel'); if (cancel) cancel.textContent = '返回'; }, 0);
    });
    if (entered && entered.fallbackChat) return page.chat(tool, project);
    return entered && entered.session ? page.takeOver(entered.session) : false;
  }

  page.begin = { draw, anywhere, composer };
})();
