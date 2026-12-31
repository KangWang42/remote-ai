/* 代理任务: work given to Agents, and conversations working together. One conversation's progress can be forwarded to another open conversation;
   one question can be put to several at once; when a conversation stops, what it said last goes on to another (接力);
   a question can be asked of a conversation at a set time; an AI does standing work by itself at its time (自动任务,
   robots.js); and several AIs do one piece of work together (Agent 代理任务, teams.js). The computer keeps the rules and does the passing on (docs/PROTOCOL.md, `/api/work`); this draws them,
   and sets them in sheets (ui/sheet.js; forwarding and scheduled questions are ui/work.js, shared with each
   conversation's own menu). */
(() => {
  'use strict';
  const page = window.RemoteCliPage, { $, el, svg, ICON, TOOLS, api, newId, toast } = page;
  const kit = window.RemoteSheet.ui;
  const box = $('together'), APP = 'codex-desktop', MOST_ROUNDS = [1, 2, 3, 5, 10];
  const CLOCK = svg('<circle cx="12" cy="12" r="8.6"/><path d="M12 7.300V12l3.1 2"/>');
  const TUNE = svg('<path d="M4 8h9M17 8h3M4 16h3M11 16h9"/><circle cx="15" cy="8" r="2"/><circle cx="9" cy="16" r="2"/>');
  const HAND = svg('<path d="M4 8.500h11.500M12 5l3.500 3.500L12 12M20 15.500H8.500M12 12l-3.500 3.500L12 19"/>'), MANY = svg('<path d="M4.500 6.500h15M4.500 12h15M4.500 17.500h9"/><circle cx="18" cy="17.500" r="1.6"/>');
  const TEMPLATES = [['审查改动', '审查上述改动，指出影响正确性和使用体验的问题，并给出具体修改建议。'], ['补充测试', '根据上述实现补充有意义的测试，验证关键行为和失败路径。'], ['整理文档', '根据上述工作更新使用说明，写清功能、操作步骤和必要限制。']];
  let chains = null, schedules = null, asked = 0, asking = false, reload = false;
  const failures = { chains: '', schedules: '' }, changing = new Set();

  const work = (action, more) => api('api/work', Object.assign({ id: newId(), action }, more));

  // ---- the conversations there are to choose from
  // Every conversation the computer lists: under the name its terminal has where one of the phone's runs it, by what
  // it runs and where, and whether it is open (a program on the computer has it, or a terminal of the phone's).
  function conversations() {
    const data = page.data || {}, terminals = {};
    (data.terminals || []).forEach(t => { if (page.running(t)) terminals[t.id] = t; });
    return (data.sessions || []).map(s => {
      const t = terminals[s.terminal] || null;
      return { id: s.id, tool: s.tool, s, t, open: !!t || !!s.live, title: t ? t.title : s.title, place: s.dir || page.base(s.folder),
        where: t ? TOOLS[s.tool] + (t.form === 'chat' ? ' · 手机对话' : ' · 手机终端') : page.whereOf({ s, tool: s.tool, live: !!s.live }), at: t ? t.phase_at || t.created : s.updated };
    }).sort((a, b) => (b.open - a.open) || b.at - a.at);
  }
  // whether something can be said to it now: a terminal that asks nothing, a conversation its tool lets be told
  const sayable = c => c.t ? page.phaseOf(c.t) !== 'confirm' : !!page.wayOf(c.s, 'say') && !c.s.ask;
  const titled = (id, kept) => { const now = page.data ? conversations().find(c => c.id === id) : null; return now ? now.title : kept || '已不在列表里的对话'; };
  const actions = new window.RemoteWork({ base: '', toast, data: () => page.data, reload: () => page.refresh(), list: conversations, sayable });
  const robots = window.RemoteRobots, teams = window.RemoteTeams;
  robots.connect(actions, () => draw());
  const ready = what => {
    if (!page.usable()) { toast('电脑离线，暂时不能' + what); return false; }
    if (!page.has('work')) { toast('电脑端版本不支持' + what + '，请更新电脑端'); return false; }
    return true;
  };
  const glyph = c => c && (c.tool === 'claude' || c.tool === 'codex') ? c.tool : 'chat';
  const tint = c => c && c.tool === 'claude' ? 'claude' : 'codex';
  const fromOf = c => ({ id: c.id, tool: c.tool, title: c.title, dir: (c.s && c.s.dir) || '' });

  // ---- forwarding one conversation's summary to another open conversation (ui/work.js)
  const hasTakers = id => actions.takersOf(id).length > 0;
  async function handoff(from) {
    if (!ready('转发')) return;
    if (from) {
      const c = conversations().find(one => one.id === from.id);
      return actions.handoff(null, c ? fromOf(c) : { id: from.id, tool: from.tool, title: from.title, dir: from.dir || '' });
    }
    const all = conversations();
    if (!all.length) return toast('电脑上还没有对话');
    window.RemoteSheet.open(actions.pickPage('转发哪段对话', all, [], (ids, sheet) => { const c = all.find(one => one.id === ids[0]); actions.handoff(sheet, fromOf(c)); }));
  }

  // ---- one question put to several conversations at once
  async function sayTo(c, text) {
    if (c.t) {
      const op = { id: newId(), action: 'say', terminal: c.t.id, text };
      let result = await api('api/terminal', op);
      for (let n = 0; n < 40 && result.state === 'queued'; n++) { await new Promise(done => setTimeout(done, n < 3 ? 150 : 400)); result = await api('api/terminal', op); }
      if (result.error) throw new Error(result.error);
      if (result.state === 'queued') throw new Error('电脑没有响应');
      return;
    }
    const payload = { id: newId(), session: c.id, action: 'say', text };
    if (page.wayOf(c.s, 'say') === APP) payload.transport = APP;
    const result = await api('api/conversation', payload);
    if (result.status === 'unknown') throw new Error('结果未知，请查看这段对话');
  }
  function askMany() {
    if (!page.usable()) return toast('电脑离线，暂时不能发送');
    const list = conversations().filter(c => c.open && sayable(c));
    if (!list.length) return toast('没有可以发消息的对话');
    const state = { chosen: new Set(), text: '', results: new Map(), done: false };
    window.RemoteSheet.open({ title: '同时提问', build(p) {
      const rows = list.map(c => {
        const result = state.results.get(c.id);
        const row = kit.row({ icon: glyph(c), tint: tint(c), label: c.title, wrap: !!result, detail: result ? result.text : c.where + (c.place ? ' · ' + c.place : ''), checked: state.chosen.has(c.id), id: 'many-' + c.id,
          act: () => { if (state.done) return; if (state.chosen.has(c.id)) state.chosen.delete(c.id); else state.chosen.add(c.id); p.refresh(); } });
        row.setAttribute('role', 'checkbox');
        if (result) row.querySelector('small').className = result.ok ? 'ok' : 'failed';
        return row;
      });
      const sent = [...state.results.values()].filter(r => r.ok).length;
      p.body.append(kit.section('发给', kit.group(...rows), state.done ? '已发送 ' + sent + ' / ' + state.results.size + ' 段。没有发出的，请查看后再单独发送，避免重复。' : '已选 ' + state.chosen.size + ' 段对话'));
      const text = kit.area({ id: 'many-text', value: state.text, placeholder: '要问的话', max: 8000, rows: 3, label: '要问的话' }, value => { state.text = value; });
      if (state.done) text.box.readOnly = true;
      p.body.append(kit.section('问题', text));
      const go = kit.go(state.done ? '完成' : state.chosen.size ? '发给 ' + state.chosen.size + ' 段对话' : '发送', async () => {
        if (state.done) return p.sheet.close(sent);
        const chosen = list.filter(c => state.chosen.has(c.id)), words = state.text.trim();
        if (!chosen.length) throw new Error('请选择要问的对话');
        if (!words) { text.box.focus(); throw new Error('请写下要问的话'); }
        await Promise.all(chosen.map(async c => {
          try { await sayTo(c, words); state.results.set(c.id, { ok: true, text: '已发送' }); }
          catch (error) { state.results.set(c.id, { ok: false, text: error.message }); }
        }));
        const fine = chosen.filter(c => state.results.get(c.id).ok).length;
        if (fine === chosen.length) { p.sheet.close(fine); toast('已发给 ' + fine + ' 段对话'); page.refresh(); return; }
        // where one could not be told, the sheet stays to say which and why
        state.done = true; p.refresh();
      }, { busy: '正在发送…', id: 'many-send' });
      p.foot.append(...go.nodes);
    } }, '同时提问');
  }

  // ---- 接力: when one conversation stops, what it said last goes to another, with these words
  function editChain(known) {
    if (!ready('设置接力')) return;
    if (!page.has('chains')) return toast('这台电脑的电脑端不支持接力');
    const open = conversations().filter(c => c.open);
    if (!known && open.length < 2) {
      const tools = (((page.data || {}).device || {}).tools || []).filter(t => t !== 'shell').map(t => TOOLS[t] || t);
      return toast('先在这台电脑上打开两段对话' + (tools.length ? '（' + tools.join('、') + '）' : '') + '，再回来添加接力');
    }
    // the same number when a save is tried again, so that a lost answer does not make two rules
    const rule = known ? { id: known.id, from: known.from, to: known.to, text: known.text, rounds: known.rounds }
      : { id: newId(), from: open.length === 2 ? open[0].id : '', to: open.length === 2 ? open[1].id : '', text: '', rounds: 1 };
    let confirmRemove = false;
    // one that is set stays in the choice, also when its conversation is not open now
    const offered = side => {
      const id = rule[side];
      return !id || open.some(c => c.id === id) ? open : open.concat(conversations().find(c => c.id === id) || { id, title: (known && known[side + '_title']) || '原对话', where: '当前未打开', unavailable: true });
    };
    const named = (id, side) => { const c = conversations().find(one => one.id === id); return c ? c : id ? { id, title: (known && known[side + '_title']) || '原对话', where: '当前未打开' } : null; };
    window.RemoteSheet.open({ title: known ? '编辑接力' : '添加接力', build(p) {
      const side = (key, label) => {
        const c = named(rule[key], key);
        return kit.row({ icon: c ? glyph(c) : 'chat', tint: c ? tint(c) : 'muted', id: 'chain-' + key, label: c ? c.title : '选择' + label, detail: c ? label + ' · ' + c.where : '', wrap: true,
          go: () => p.sheet.push(actions.pickPage(label, offered(key), [rule[key]], ids => { rule[key] = ids[0]; p.sheet.goBack(); })) });
      };
      p.body.append(kit.section('对话', kit.group(side('from', '来源'), side('to', '接手')), '来源完成一轮后，把它最后的回答和下面的要求发给接手的对话'));
      const text = kit.area({ id: 'chain-text', value: rule.text, placeholder: '要接手的对话做什么', max: 1000, rows: 3, label: '要接手的对话做什么' }, value => { rule.text = value; });
      p.body.append(kit.section('让接手的对话做什么', [text, kit.chips(TEMPLATES.map(([label, words]) => [words, label]), {}, words => {
        const next = text.box.value.trim() ? text.box.value.trim() + '\n' + words : words;
        if (next.length > 1000) return toast('要求最多 1000 字，请先精简已有内容');
        text.box.value = rule.text = next; text.grow(); text.box.focus();
      })]));
      p.body.append(kit.section('最多自动转交', kit.seg(MOST_ROUNDS.map(n => [n, n + ' 次']), rule.rounds, value => { rule.rounds = value; }, { label: '次数', full: true }), '每次转交用掉一次；改动后保存会重新计数'));
      if (known && known.last) p.body.append(kit.note('上次 ' + page.ago(known.last.at) + ' · ' + known.last.note, known.last.ok ? '' : 'bad'));
      const save = kit.go('保存', async () => {
        if (!rule.from || !rule.to) throw new Error('请选择两段对话');
        if (rule.from === rule.to) throw new Error('不能接力给同一段对话');
        if (!rule.text.trim()) { text.box.focus(); throw new Error('请写下要接手的对话做什么'); }
        await work('chain_set', { item: { id: rule.id, from: rule.from, to: rule.to, text: rule.text.trim(), rounds: rule.rounds } });
        p.sheet.close('saved'); toast('已保存'); load(true);
      }, { busy: '正在保存…', id: 'chain-save' });
      p.foot.append(...save.nodes);
      if (known) {
        const remove = kit.go('删除', async () => {
          if (!confirmRemove) { confirmRemove = true; remove.button.relabel('再按一次删除'); setTimeout(() => { confirmRemove = false; if (remove.button.isConnected) remove.button.relabel('删除'); }, 4000); return; }
          await work('chain_remove', { chain: known.id });
          p.sheet.close('removed'); toast('已删除'); load(true);
        }, { busy: '正在删除…', kind: 'danger', id: 'chain-remove' });
        p.foot.append(...remove.nodes);
      }
    } }, known ? '编辑接力' : '添加接力');
  }

  // ---- a question asked at a time (ui/work.js)
  function editSchedule(known) {
    if (!ready('设置定时提问')) return;
    const open = conversations().filter(c => c.open);
    if (!known && !open.length) return toast('需要一段开着的对话');
    const only = !known && open.length === 1 ? open[0] : null;
    window.RemoteSheet.open(actions.scheduleEditor(known || null, known ? null : { session: only ? only.id : '', title: only ? only.title : '', tool: only ? only.tool : '', choose: true }, () => load(true)));
  }
  // switched off or on from its card; a single one whose time has passed is given a new time in its sheet
  async function flipSchedule(s, button) {
    if (!ready('更改定时提问')) { button.setAttribute('aria-checked', String(s.on)); return; }
    if (changing.has(s.id)) return;
    if (!s.on && s.kind === 'once' && s.at <= Date.now()) { button.setAttribute('aria-checked', 'false'); return editSchedule(s); }
    changing.add(s.id); button.disabled = true;
    try { await work('schedule_set', { item: actions.itemOf(Object.assign({}, s, { on: !s.on })) }); }
    catch (error) { toast(error.message); }
    finally { changing.delete(s.id); await load(true); draw(); }
  }

  // ---- what is kept on the computer, read and drawn
  async function load(now) {
    if (asking) { if (now) reload = true; return; }
    if (!page.data || !page.usable() || !page.has('work')) return;
    if (!now && Date.now() - asked < 3000) return;
    asking = true;
    try {
      // (接力 needs the tools' own word that a conversation has stopped: a computer says whether it has that)
      const [first, second] = await Promise.allSettled([page.has('chains') ? work('chains') : { chains: [] }, work('schedules'), window.RemoteTeams.load(), robots.load()]);
      if (first.status === 'fulfilled') { chains = first.value.chains || []; failures.chains = ''; }
      else failures.chains = first.reason.message;
      if (second.status === 'fulfilled') { schedules = second.value.schedules || []; failures.schedules = ''; }
      else failures.schedules = second.reason.message;
    } catch (error) { failures.chains = failures.schedules = error.message; }
    asking = false; asked = Date.now();
    if (reload) { reload = false; return load(true); }
    draw(); launchWanted();
  }
  const how = last => el('span', { className: last.ok ? '' : 'failed', textContent: page.ago(last.at) + ' · ' + last.note });
  function chainCard(c) {
    const meta = el('span', { className: 'meta' }, el('span', { className: 'pill ' + (c.left > 0 ? 'starting' : 'ended'), textContent: c.left > 0 ? '还剩 ' + c.left + ' 次' : '已用完' }),
      el('span', { textContent: TOOLS[c.from_tool] + ' → ' + TOOLS[c.to_tool] }), c.last ? how(c.last) : '');
    return el('li', { className: 'card rule' }, el('button', { type: 'button', className: 'open', onclick: () => editChain(c) },
      el('span', { className: 'tool plain', html: ICON.together }),
      el('span', { className: 'text' }, el('b', { textContent: titled(c.from, c.from_title) + ' → ' + titled(c.to, c.to_title) }), meta, el('span', { className: 'peek', textContent: c.text })),
      el('span', { className: 'chev', html: ICON.chev })));
  }
  function scheduleCard(s) {
    const due = s.on && s.next > 0;
    const meta = el('span', { className: 'meta' }, el('span', { className: 'pill ' + (due ? 'starting' : 'ended'), textContent: due ? '下次 ' + window.RemoteWork.when(s.next) : s.kind === 'once' && s.last ? '已问过' : '已停用' }),
      s.kind === 'once' ? '' : el('span', { textContent: window.RemoteWork.howOften(s) }));
    const flip = kit.toggle(s.on, (on, button) => flipSchedule(s, button), s.on ? '停用' : '启用');
    flip.disabled = changing.has(s.id);
    return el('li', { className: 'card rule' + (due ? '' : ' off') }, el('button', { type: 'button', className: 'open', onclick: () => editSchedule(s) },
      el('span', { className: 'tool plain', html: CLOCK }),
      el('span', { className: 'text' }, el('b', { textContent: s.text }), meta, el('span', { className: 'peek', textContent: TOOLS[s.tool] + ' · ' + titled(s.session, s.title) + (s.last ? ' · 上次 ' + page.ago(s.last.at) + ' ' + s.last.note : '') }))),
      el('span', { className: 'switch' }, flip));
  }
  const adding = (label, act, id) => el('li', { className: 'card add' }, el('button', { type: 'button', className: 'open', id, onclick: act, html: ICON.plus + '<span>' + label + '</span>' }));

  const parts = {};
  const act = (id, label, icon, run, name = label) => el('button', { type: 'button', id, className: 'act', ariaLabel: name, onclick: run },
    el('span', { className: 'tool', html: icon }), el('small', { textContent: label }));
  // What is to be done, where, and how freely: one card. Its one button gives it to the Agents.
  // The projects chosen here. Until there are any the computer finds them from the words; where it cannot, the open
  // project stands in, and stays once something is written.
  let picked = null;
  const mayAuto = () => page.has('teams') ? teams.autoProjects() : robots.autoProjects();
  const projectsNow = () => {
    const projects = (page.data.device || {}).workspaces || [];
    if (mayAuto()) return picked || [];
    const dirs = picked || [projects.includes(page.project) ? page.project : projects[0]].filter(Boolean);
    return teams.manyProjects() ? dirs : dirs.slice(0, 1);
  };
  const goneProjects = () => projectsNow().filter(dir => !(page.data.device.workspaces || []).includes(dir));
  function quickDispatch() {
    const goal = el('textarea', { id: 'quick-goal', rows: 2, maxLength: 4000, ariaLabel: '任务内容', placeholder: '要 Agent 完成什么？', oninput: () => {
      send.textContent = window.RemoteFollowUp.address(goal.value) ? '发送到原目标' : '派给 Agent';
      if (mayAuto()) drawProject(); else if (!picked && goal.value) picked = projectsNow();
      goal.style.height = 'auto'; goal.style.height = goal.scrollHeight + 'px';
    } });
    const send = el('button', { type: 'submit', id: 'quick-send', textContent: '派给 Agent' });
    const levels = Object.keys(teams.autonomy);
    const level = parts.level = el('button', { type: 'button', id: 'quick-autonomy', value: 'auto', textContent: teams.autonomy.auto,
      title: '切换自治档位', onclick: () => {
        level.value = levels[(levels.indexOf(level.value) + 1) % levels.length];
        level.textContent = teams.autonomy[level.value];
      } });
    parts.projectName = el('span');
    parts.project = el('button', { type: 'button', id: 'quick-project', onclick: () => {
      if (!(page.data.device.workspaces || []).length) { toast('请先添加一个项目'); return page.go('projects', true); }
      window.RemoteSheet.open(teams.projectsPage({ value: projectsNow(), multi: teams.manyProjects(), auto: mayAuto(), changed: dirs => { picked = mayAuto() && !dirs.length ? null : dirs; drawDispatch(page.usable()); } }));
    } }, el('span', { className: 'glyph', html: ICON.folder }), parts.projectName);
    const seed = () => ({ dirs: projectsNow(), auto_dir: mayAuto() && !projectsNow().length, goal: goal.value.trim(), autonomy: level.hidden ? 'auto' : level.value });
    const beginRobot = () => {
      const { goal: text, dirs, autonomy } = seed();
      return robots.begin(text ? { text, ...teams.projectFields(dirs), autonomy } : undefined);
    };
    parts.addRobot = act('add-robot', '定时执行', CLOCK, beginRobot, '新建自动任务');
    parts.addTeam = act('add-team', '高级方式', TUNE, () => teams.begin(seed()), '用高级方式新建 Agent 任务');
    const form = el('form', { id: 'quick-dispatch', ariaLabel: '派任务' }, goal,
      el('div', { className: 'dispatch-options' }, parts.project, level, send));
    // Retrying the same request after a lost reply must not start a second team.
    let last = null;
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (send.disabled || !ready('派任务')) return;
      const draft = seed();
      if (!draft.goal) { goal.focus(); return toast('请先写下要做的事'); }
      const follow = window.RemoteFollowUp.address(draft.goal);
      if (!follow) {
        if (!draft.dirs.length && !draft.auto_dir) return toast((page.data.device.workspaces || []).length ? '请选择项目' : '请先添加一个项目');
        if (goneProjects().length) return toast('原项目已不可用，请重新选择项目');
        if (!page.has('teams')) return beginRobot();
        if (!page.has('teams-roster')) return teams.begin(draft);
      }
      const key = JSON.stringify(draft);
      if (last?.key !== key) last = { key, id: newId() };
      send.disabled = goal.readOnly = true;
      send.textContent = '正在派出…';
      try {
        await teams.dispatch({ ...draft, id: last.id });
        goal.value = ''; goal.style.height = '';
        last = picked = null;
        draw();
      } catch (error) { toast(error.message); }
      finally { send.disabled = goal.readOnly = false; send.textContent = goal.value && follow ? '发送到原目标' : '派给 Agent'; }
    });
    goal.addEventListener('keydown', event => {
      if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) { event.preventDefault(); form.requestSubmit(); }
    });
    parts.goal = goal;
    return el('div', { className: 'dispatch' }, form, el('div', { className: 'dispatch-more collaboration-actions' }, parts.addRobot, parts.addTeam));
  }

  function drawDispatch(online) {
    parts.addTeam.hidden = !page.has('teams');
    parts.addRobot.hidden = !robots.supported();
    parts.level.hidden = !page.has(parts.addTeam.hidden ? 'robots-v2' : 'teams-autonomy');
    parts.quick.hidden = !online || (parts.addTeam.hidden && parts.addRobot.hidden);
    drawProject();
  }
  function drawProject() {
    const dirs = projectsNow(), auto = mayAuto() && teams.autoLabel(parts.goal.value), gone = goneProjects().length > 0, names = dirs.map(dir => dir.split(/[\\/]/).pop());
    parts.projectName.textContent = !dirs.length ? auto || '选择项目' : (dirs.length > 1 ? dirs.length + ' 个项目' : names[0]) + (gone ? '（不可用）' : '');
    parts.project.classList.toggle('gone', gone);
    parts.project.ariaLabel = '项目：' + (names.join('、') || auto || '未选择') + (gone ? '，有项目不可用' : '');
  }

  function decision(title, status, note, open, ...actions) {
    return el('li', { className: 'decision' },
      el('button', { type: 'button', className: 'decision-open', onclick: open },
        el('b', { textContent: title }), el('span', { textContent: status }), el('span', { className: 'chev', html: ICON.chev })),
      note ? el('p', { textContent: note }) : '', ...actions);
  }
  // The conversations beside the tasks, as the list of 任务 knows them (`things`: each once, members of a task and
  // subtasks with what they belong to). One that a robot at work holds is told by the robot.
  function ordinary() {
    const runs = (robots.robots || []).filter(robots.atWork).map(r => r.last || {});
    const held = x => runs.some(run => (run.terminal && x.t?.id === run.terminal) || (run.session && (x.s?.id || x.t?.session) === run.session));
    return page.things().filter(x => !x.team && !x.twice && x.tool !== 'shell' && !held(x));
  }
  const waits = x => !!x.confirmChild || x.live && x.phase === 'confirm';
  const works = x => !waits(x) && !x.t?.team && !x.s?.team && (!!x.workers || x.live && ['busy', 'starting'].includes(x.phase));
  const openThing = x => x.t ? page.open(x.t.id, x.t.form) : page.openSession(x.s);
  function busyCard(x) {
    const phase = x.live && x.phase === 'starting' ? '正在启动' : x.live && x.phase === 'busy' ? '正在执行' : x.workers + ' 个子任务进行中';
    return el('li', { className: 'card rule' }, el('button', { type: 'button', className: 'open', onclick: () => openThing(x) },
      el('span', { className: 'tool plain rs-tint-' + (x.tool === 'agy' ? 'agy' : tint(x)), html: kit.icon(window.RemoteWork.mark(x.tool), 20) }),
      el('span', { className: 'text' }, el('b', { textContent: x.title }),
        el('span', { className: 'meta' }, el('span', { className: 'pill busy', textContent: phase }), el('span', { textContent: page.whereOf(x) })),
        teams.projectTags(x.place ? [x.place] : [])),
      el('span', { className: 'chev', html: ICON.chev })));
  }
  function drawBusy(list) {
    const busy = page.usable() ? list.filter(works) : [];
    parts.busy.hidden = !busy.length;
    parts.busyCount.textContent = busy.length + ' 段';
    fill(parts.busyList, busy.map(busyCard), JSON.stringify(busy.map(x => [x.t?.id, x.s?.id, x.title, x.phase, x.workers, x.place, page.whereOf(x)])));
  }
  function drawDecisions(list, talks) {
    const cards = [], signature = [page.has('teams-answer')];
    for (const team of parts.working.hidden ? [] : list) {
      const pending = teams.questions(team);
      const open = () => teams.show(team);
      if (pending.length) {
        signature.push([team.id, team.goal, pending]);
        for (const task of pending) {
          const options = teams.answers(team, task, draw);
          cards.push(decision(team.goal, options ? '等你回答' : '查看问题', [task.title, task.question].filter(Boolean).join(' · '), open, options));
        }
      } else if (team.confirm || ['confirm', 'paused', 'choose', 'failed'].includes(team.state) || teams.waitingWithoutDetails(team)) {
        const status = teams.waitingWithoutDetails(team) ? '查看问题' : teams.stateInfo(team)[0];
        const note = typeof team.confirm === 'string' ? team.confirm : team.confirm?.text || team.confirm?.ask || team.note;
        signature.push([team.id, team.goal, status, note]);
        cards.push(decision(team.goal, status, note, open));
      }
    }
    for (const robot of parts.standing.hidden ? [] : robots.robots || []) {
      const confirm = robot.state === 'confirm';
      if (!confirm && (robots.atWork(robot) || robot.last?.state !== 'failed')) continue;
      const retry = !confirm && el('button', { type: 'button', className: 'robot-retry', textContent: '重试',
        onclick: event => robots.retry(robot, event.currentTarget) });
      signature.push([robot.id, robot.name, robot.state, robot.last?.note]);
      cards.push(decision(robot.name, confirm ? '等你确认' : '执行失败', robot.last?.note, () => robots.show(robot), retry));
    }
    for (const x of talks.filter(waits)) {
      const c = x.confirmChild || x, asked = c.t ? c.t.asks?.join('\n') || c.t.ask : c.s.ask?.text;
      const note = [x.confirmChild && '子任务：' + c.title, asked || page.whereOf(c)].filter(Boolean).join('\n');
      signature.push([c.t?.id, c.s?.id, x.title, note]);
      cards.push(decision(x.title, '等你确认', note, () => openThing(c)));
    }
    parts.decisions.hidden = !cards.length;
    parts.decisionCount.textContent = cards.length + ' 项';
    fill(parts.pending, cards, JSON.stringify(signature));
  }

  function build() {
    parts.quick = quickDispatch();
    parts.pending = el('ul');
    parts.decisionCount = el('p');
    parts.decisions = el('section', { id: 'needs-decision', hidden: true },
      el('div', { className: 'section-head' }, el('h2', { textContent: '待我拍板' }), parts.decisionCount), parts.pending);
    parts.busyList = el('ul', { className: 'cards' }); parts.busyCount = el('p');
    parts.busy = el('section', { id: 'busy-talks', hidden: true },
      el('div', { className: 'section-head' }, el('h2', { textContent: '进行中的对话' }), parts.busyCount), parts.busyList);
    parts.notice = el('section', { className: 'notice plain', hidden: true });
    parts.chains = el('ul', { className: 'cards' }); parts.schedules = el('ul', { className: 'cards' });
    parts.chainCount = el('p'); parts.scheduleCount = el('p');
    parts.chainStatus = el('p', { className: 'hint', role: 'status' }); parts.scheduleStatus = el('p', { className: 'hint', role: 'status' });
    parts.passing = el('section', { id: 'chains' }, el('div', { className: 'section-head' }, el('h2', { textContent: '自动接力' }), parts.chainCount), parts.chainStatus, parts.chains);
    parts.teams = el('ul', { className: 'cards' }); parts.teamCount = el('p'); parts.teamStatus = el('p', { className: 'hint', role: 'status' });
    parts.working = el('section', { id: 'teams' }, el('div', { className: 'section-head' }, el('h2', { textContent: 'Agent 任务' }), parts.teamCount), parts.teamStatus, parts.teams);
    parts.robots = el('ul', { className: 'cards' }); parts.robotCount = el('p'); parts.robotStatus = el('p', { className: 'hint', role: 'status' });
    parts.standing = el('section', { id: 'robots' }, el('div', { className: 'section-head' }, el('h2', { textContent: '自动任务' }), parts.robotCount), parts.robotStatus, parts.robots);
    const more = el('section', { id: 'more-tools' },
      el('h2', { textContent: '对话工具' }),
      el('div', { className: 'tool-links collaboration-actions' },
        act('handoff', '转发对话', HAND, () => handoff(), '转发给其他对话'),
        act('ask-many', '同时提问', MANY, askMany),
        act('add-schedule', '定时提问', CLOCK, () => editSchedule()),
        act('add-chain', '自动接力', ICON.together, () => editChain())));
    parts.asking = el('section', { id: 'schedules' }, el('div', { className: 'section-head' }, el('h2', { textContent: '定时提问' }), parts.scheduleCount), parts.scheduleStatus, parts.schedules);
    parts.lists = el('div', null, parts.decisions, parts.busy, parts.working, parts.standing, parts.asking, parts.passing, more);
    box.append(parts.quick, parts.notice, parts.lists);
  }
  function fill(list, cards, signature) {
    if (list.dataset.signature === signature) return;
    list.dataset.signature = signature;
    list.replaceChildren(...cards);
  }
  function draw() {
    if (!parts.lists) build();
    $('heading').textContent = 'Agent';
    const supported = page.has('work'), online = page.usable();
    if (supported && online && Date.now() - asked > 15000) load();
    const errors = Object.entries(failures).filter(([, error]) => error).map(([key, error]) => (key === 'chains' ? '接力：' : '定时提问：') + error).join('；');
    const notice = !online ? ['电脑暂时离线', '恢复连接后会刷新规则。已读取的内容仅供查看。'] : !supported ? ['需要更新电脑端', '接力、定时提问和转发由电脑端执行，这台电脑的版本还没有这些功能。'] : errors ? ['部分内容未能刷新', errors + '。已有内容保留。'] : null;
    parts.notice.hidden = !notice;
    if (notice) parts.notice.replaceChildren(el('b', { textContent: notice[0] }), el('span', { textContent: notice[1] }), online && supported ? el('button', { type: 'button', textContent: asking ? '正在重试…' : '重新读取', disabled: asking, onclick: () => load(true) }) : '');
    parts.lists.hidden = !supported;
    // the rules of earlier versions take room only where there are some; what adds one is among the tools below
    parts.passing.hidden = !page.has('chains') || !(chains?.length || failures.chains);
    parts.asking.hidden = !(schedules?.length || failures.schedules);
    parts.working.hidden = !page.has('teams');
    parts.standing.hidden = !robots.supported();
    drawDispatch(online);
    const list = teams.listed();
    const talks = ordinary();
    drawDecisions(list, talks);
    drawBusy(talks);
    const robotsFirst = robots.robots?.some(robots.atWork) && !list.some(t => t.state === 'running');
    const first = robotsFirst ? parts.standing : parts.working;
    if (parts.busy.nextElementSibling !== first) parts.busy.after(first);
    fill(parts.teams, teams.cards(list), JSON.stringify([list, page.data.device.tools, page.data.device.features]));
    parts.teamCount.textContent = teams.count(); parts.teamStatus.textContent = teams.status(); parts.teamStatus.hidden = !parts.teamStatus.textContent;
    // (the minute is part of what a card is known by: "3 分钟前" and "下次 今天 14:30" move on)
    const tick = Math.floor(Date.now() / 60000), names = (page.data.sessions || []).map(s => s.id + s.title).join();
    fill(parts.chains, (chains || []).map(chainCard).concat(adding('添加接力', () => editChain(), 'chain-new')), JSON.stringify([chains, tick, names]));
    fill(parts.schedules, (schedules || []).map(scheduleCard).concat(adding('添加定时提问', () => editSchedule(), 'schedule-new')), JSON.stringify([schedules, tick, names, [...changing]]));
    const ordered = (robots.robots || []).slice().sort((a, b) => robots.atWork(b) - robots.atWork(a));
    fill(parts.robots, ordered.map(robots.card).concat(adding('添加自动任务', () => robots.begin(), 'robot-new')), JSON.stringify([robots.signature(), tick, page.data.device.tools]));
    parts.robotCount.textContent = robots.count(); parts.robotStatus.textContent = robots.status(); parts.robotStatus.hidden = !parts.robotStatus.textContent;
    parts.chainCount.textContent = chains && chains.length ? chains.filter(c => c.left > 0).length + ' 条待触发 / ' + chains.length + ' 条' : '';
    parts.scheduleCount.textContent = schedules && schedules.length ? schedules.filter(s => s.on && s.next > 0).length + ' 个待执行 / ' + schedules.length + ' 个' : '';
    parts.chainStatus.textContent = failures.chains ? '读取失败，请重试；显示上次读取的规则。' : '';
    parts.scheduleStatus.textContent = failures.schedules ? '读取失败，请重试；显示上次读取的安排。' : '';
    parts.chainStatus.hidden = !parts.chainStatus.textContent; parts.scheduleStatus.hidden = !parts.scheduleStatus.textContent;
    launchWanted();
  }

  // ?do=<name> comes from the app's own 代理任务, which lists every computer: what was pressed there is begun here at
  // once, on this computer. (?newchain=1 is how the app of an earlier version asks for a new rule.)
  const DO = { handoff: () => handoff(), many: askMany, chain: () => editChain(), schedule: () => editSchedule(), team: () => window.RemoteTeams.begin(), robot: () => robots.begin() };
  const asks = new URLSearchParams(location.search);
  let wanted = asks.get('do') || (asks.get('newchain') === '1' ? 'chain' : '');
  const wantedItem = asks.get('item');
  function launchWanted() {
    if (!wanted || page.tab !== 'together' || !page.usable()) return;
    const action = wanted;
    if (!DO[action]) { wanted = ''; return; }
    const kept = { chain: () => [chains, failures.chains, editChain], schedule: () => [schedules, failures.schedules, editSchedule], robot: () => [robots.robots, robots.failure, robots.show],
      team: () => [window.RemoteTeams.teams, window.RemoteTeams.failure, window.RemoteTeams.show] }[action];
    if (wantedItem && kept) {
      const [list, failed, show] = kept();
      if (list === null || asking || failed) return;
      wanted = '';
      const known = list.find(item => item.id === wantedItem);
      if (!known) return toast(action === 'team' ? '这个 Agent 任务已不存在，请刷新列表' : '这条安排已不存在，请刷新列表');
      show(known);
    } else { wanted = ''; DO[action](); }
  }
  page.view('together', { open: () => {
    load();
    launchWanted();
  }, draw, handoff, hasTakers });
})();
