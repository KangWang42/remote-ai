/* 自动任务: standing work one AI does by itself at its time, in a conversation it begins for it, and may share out to
   other AIs (docs/PROTOCOL.md, `robots`). The computer keeps the robots, runs them and remembers what came of it; this
   draws them for 代理任务 (together.js) and sets them in sheets (ui/sheet.js, ui/timing.js).

   RemoteRobots.connect(actions, drawn)   given the page's RemoteWork (ui/work.js) and what draws the list anew, once;
                                          then load, card, begin, show, … */
(() => {
  'use strict';
  const page = window.RemoteCliPage, { el, TOOLS, api, newId, toast } = page;
  const kit = window.RemoteSheet.ui, timing = window.RemoteTiming, defaults = window.RemoteTeamDefaults, words = window.RemoteRobotWords;
  const mark = window.RemoteWork.mark, tint = tool => ['claude', 'agy'].includes(tool) ? tool : 'codex';
  let robots = null, failure = '', actions = null, redraw = () => {}, catalog = null;
  const changing = new Set();

  const work = (action, more) => api('api/work', Object.assign({ id: newId(), action }, more));
  const supported = () => page.has('robots');
  const hasV2 = () => page.has('robots-v2');
  // Several projects need both ends of it: an earlier computer with robots-v2 would silently keep only the first.
  const manyProjects = () => hasV2() && window.RemoteTeams.manyProjects();
  const autoProjects = () => hasV2() && window.RemoteTeams.autoProjects();
  const projectsOf = r => window.RemoteTeams.projectsOf(r);
  // the AIs that can be a robot, and be given work by one: those this computer can hold a chat with
  const tools = () => actions.freshTools({ dir: true });
  const due = r => r.on && r.next > 0;
  const atWork = r => r.state === 'running' || r.state === 'confirm';
  const modelSaid = r => [r.model && defaults.modelLabel(r.tool, r.model, catalog), r.effort && defaults.effortTag(r.effort)].filter(Boolean).join(' · ');
  const pressed = name => { if (!page.usable()) { toast('电脑离线，暂时不能' + name); return false; } if (!supported()) { toast('电脑端版本不支持自动任务，请更新电脑端'); return false; } return true; };

  // ---- what the computer keeps
  async function load() {
    if (!supported()) { robots = null; failure = ''; return; }
    try { robots = (await work('robots')).robots || []; failure = ''; }
    catch (error) { failure = error.message; }
  }
  const keep = one => { if (one && robots) robots = robots.some(r => r.id === one.id) ? robots.map(r => r.id === one.id ? one : r) : robots.concat(one); };
  const changed = async () => { await load(); redraw(); };
  // what is given of one when it is saved: what its owner chose, not how it stands
  const itemOf = r => Object.assign({ id: r.id, name: r.name.trim() || words.title(r.text), tool: r.tool, model: r.model || '', effort: r.effort || '', text: r.text.trim(),
    // what the computer found by itself (`auto_dir`) is not a choice of its owner's; a list is told whenever it had one,
    // also for one project: without it the computer keeps the list it has
    ...(r.auto_dir && autoProjects() ? { auto_dir: true } : { dir: projectsOf(r)[0] || '', ...(manyProjects() && r.dirs ? { dirs: projectsOf(r) } : {}), ...(autoProjects() ? { auto_dir: false } : {}) }),
    ...(hasV2() ? { check: r.read ? '' : (r.check || '').trim(), failover: r.failover !== false, autonomy: r.autonomy || 'auto' } : {}),
    read: !!r.read, quiet: !!r.quiet, keep: !!r.keep, crew: r.read ? [] : (r.crew || []).filter(tool => tool !== r.tool) }, timing.given(r));

  // ---- the conversation of a run
  const sessionOf = run => ((page.data || {}).sessions || []).find(s => run.session && s.id === run.session);
  const openTerminal = run => ((page.data || {}).terminals || []).find(t => t.id === run.terminal && page.running(t));
  const canOpen = run => !!run && !!(openTerminal(run) || sessionOf(run));
  function openRun(sheet, run) {
    const terminal = openTerminal(run), session = sessionOf(run);
    if (!terminal && !session) return toast('这段对话已不在列表里');
    if (terminal) { sheet.close(null, true); return page.open(terminal.id, 'chat'); }
    sheet.close(null); page.openSession(session);
  }

  // ---- in the list
  function card(r) {
    const run = r.last, busy = atWork(r);
    const pill = r.state === 'confirm' ? ['confirm', '等你确认'] : busy ? ['busy', '执行中'] : due(r) ? ['starting', '下次 ' + timing.when(r.next)] : ['ended', r.kind === 'once' && r.runs ? '已执行' : '已停用'];
    const meta = el('span', { className: 'meta' }, el('span', { className: 'pill ' + pill[0], textContent: pill[1] }), r.kind === 'once' ? '' : el('span', { textContent: timing.howOften(r) }));
    if (hasV2() && !r.read && r.check) meta.append(el('span', { className: 'chip', textContent: '先预检' }));
    const flip = kit.toggle(r.on, (on, button) => switchOn(r, button), r.on ? '停用' : '启用');
    flip.disabled = changing.has(r.id);
    return el('li', { className: 'card rule' + (due(r) || busy ? '' : ' off') }, el('button', { type: 'button', className: 'open', onclick: () => show(r) },
      el('span', { className: 'tool plain rs-tint-' + tint(r.tool), html: kit.icon(mark(r.tool), 20) }),
      el('span', { className: 'text' }, el('b', { textContent: r.name }), meta,
        el('span', { className: 'peek' + (run && run.state === 'failed' ? ' failed' : ''), textContent: run && run.state !== 'running' ? timing.ago(run.ended || run.at) + ' · ' + run.note : TOOLS[r.tool] }), window.RemoteTeams.projectTags(projectsOf(r), 2, r.auto_dir))),
      el('span', { className: 'switch' }, flip));
  }
  async function switchOn(r, button) {
    if (!pressed('更改自动任务')) { button.setAttribute('aria-checked', String(r.on)); return; }
    if (changing.has(r.id)) return;
    if (!r.on && r.kind === 'once' && r.at <= Date.now()) { button.setAttribute('aria-checked', 'false'); return edit(null, r); }
    changing.add(r.id); button.disabled = true;
    try { keep((await work('robot_set', { item: itemOf(Object.assign({}, r, { on: !r.on })) })).robot); }
    catch (error) { toast(error.message); }
    finally { changing.delete(r.id); await changed(); }
  }

  async function retry(r, button) {
    if (!pressed('重试') || changing.has(r.id) || atWork(r)) return;
    changing.add(r.id);
    button.disabled = true;
    try {
      keep((await work('robot_run', { robot: r.id })).robot);
      page.refresh();
      toast('已提交重试');
    } catch (error) { toast(error.message); }
    finally { changing.delete(r.id); await changed(); button.disabled = false; }
  }

  // ---- one of them: how it stands, what it does, what came of its runs
  function show(robot) {
    if (!pressed('打开自动任务')) return;
    const state = { runs: null, error: '', busy: false, timer: 0 };
    const now = () => (robots || []).find(r => r.id === robot.id) || robot;
    const read = async p => {
      try { const [listed, kept] = await Promise.all([work('robots'), work('robot_runs', { robot: robot.id })]); robots = listed.robots || []; state.runs = kept.runs || []; state.error = ''; }
      catch (error) { state.error = error.message; }
      if (p.sheet.gone) return;
      redraw(); p.refresh();
      clearTimeout(state.timer);
      if (atWork(now())) state.timer = setTimeout(() => { if (!p.sheet.gone) read(p); }, 5000);
    };
    window.RemoteSheet.open({ title: robot.name, build(p) {
      const r = now(), run = r.last, busy = atWork(r);
      if (state.runs === null && !state.busy) { state.busy = true; read(p).finally(() => { state.busy = false; }); }
      p.title = r.name;
      p.body.append(kit.who({ icon: mark(r.tool), tint: tint(r.tool), title: [TOOLS[r.tool], modelSaid(r)].filter(Boolean).join(' · '), line: (projectsOf(r).join('、') || window.RemoteTeams.projectLine(r)) + ' · ' + timing.howOften(r) }));
      if (busy) p.body.append(kit.summary(r.state === 'confirm' ? '等你确认' : '正在执行，' + timing.ago(run.at) + '开始', '', r.state === 'confirm' ? 'hand' : 'spark'));
      else if (due(r)) p.body.append(kit.summary('下次：' + timing.when(r.next)));
      p.body.append(kit.section('要做的事', kit.group(kit.row({ label: r.text, wrap: true, id: 'robot-words' }))));
      if (r.crew && r.crew.length) p.body.append(kit.section('可以指挥', kit.group(...r.crew.map(tool => kit.row({ icon: mark(tool), tint: tint(tool), label: TOOLS[tool] || tool })))));
      const runs = state.runs || [];
      if (state.error && state.runs === null) p.body.append(kit.summary(state.error, 'bad'), kit.group(kit.row({ icon: 'refresh', tint: 'muted', label: '重新读取', act: () => read(p) })));
      else if (state.runs === null) p.body.append(kit.loading());
      else p.body.append(kit.section('执行记录', runs.length ? kit.group(...runs.map(one => kit.row({
        icon: one.state === 'done' ? 'tick' : one.state === 'running' ? 'spark' : one.state === 'failed' ? 'close' : one.state === 'stopped' ? 'stop' : 'clock',
        tint: one.state === 'done' ? 'good' : one.state === 'failed' ? 'look' : one.state === 'running' ? 'codex' : 'muted',
        label: words.line(one), wrap: true,
        detail: timing.when(one.at) + (one.trigger === 'hand' ? ' · 手动' : '') + (one.times > 1 ? ' · 共 ' + one.times + ' 次' : ''),
        go: one.state === 'skipped' ? undefined : () => p.sheet.push(runPage(one)), act: undefined }))) : kit.empty('还没有执行过')));
      if (busy) {
        if (canOpen(run)) p.foot.append(...kit.go('打开对话', async () => openRun(p.sheet, run), { id: 'robot-open' }).nodes);
        p.foot.append(...kit.go('停止', async () => { await work('robot_stop', { robot: r.id }); await read(p); }, { busy: '正在停止…', kind: 'danger', id: 'robot-stop' }).nodes);
      } else {
        const run = kit.go('立即执行', async () => { keep((await work('robot_run', { robot: r.id })).robot); page.refresh(); await read(p); }, { busy: '正在启动…', id: 'robot-run' });
        p.foot.append(run.said, el('div', { className: 'rs-pair' }, kit.go('编辑', async () => edit(p, r), { kind: 'quiet', id: 'robot-edit' }).button, run.button));
      }
    } }, robot.name);
  }
  function runPage(run) {
    return { title: timing.when(run.at), build(p) {
      p.body.append(kit.summary(words.states[run.state] + (run.ended > run.at ? ' · 用时 ' + lasted(run.ended - run.at) : ''), run.state === 'failed' ? 'bad' : '', run.state === 'done' ? 'tick' : 'clock'));
      const box = el('div', { className: 'robot-result' });
      if (run.result) { box.append(page.markdownNode(run.result)); page.loadMarkdown().then(() => { if (box.isConnected) box.replaceChildren(page.markdownNode(run.result)); }); p.body.append(box); }
      else if (run.state !== 'running' && run.state !== 'quiet') p.body.append(kit.note(run.note));
      if (canOpen(run)) p.foot.append(...kit.go('打开对话', async () => openRun(p.sheet, run), { id: 'robot-run-open' }).nodes);
    } };
  }
  const lasted = ms => { const s = Math.max(1, Math.round(ms / 1000)); return s < 60 ? s + ' 秒' : s < 3600 ? Math.round(s / 60) + ' 分钟' : Math.floor(s / 3600) + ' 小时 ' + Math.round(s % 3600 / 60) + ' 分钟'; };

  // ---- setting one
  /* A new one begins from an example or from nothing. */
  function begin(seed) {
    if (!pressed('设置自动任务')) return;
    const offered = tools(), projects = page.data.device.workspaces || [];
    if (!offered.length) return toast('电脑上没有可以执行自动任务的 AI');
    if (!projects.length) { toast('请先添加一个项目'); return page.go('projects', true); }
    const fresh = () => ({ id: newId(), name: '', tool: offered[0], model: '', effort: '', ...(autoProjects() ? { dir: '', auto_dir: true } : { dir: projects.includes(page.project) ? page.project : projects.length === 1 ? projects[0] : '' }), text: '', read: false, quiet: false, keep: false, crew: [] });
    if (seed?.text) return form(null, null, { ...fresh(), text: seed.text, ...(projectsOf(seed).length ? { dir: projectsOf(seed)[0], auto_dir: false, ...(seed.dirs?.length > 1 ? { dirs: seed.dirs } : {}) } : {}), autonomy: seed.autonomy });
    const others = offered.slice(1), icons = ['lines', 'play', 'eye', 'many', 'eye', 'clock'];
    window.RemoteSheet.open({ title: '让 AI 自动做什么', build(p) {
      p.body.append(kit.group(...words.examples.map((one, n) => {
        if ((one.crew && !others.length) || (one.precheck && !hasV2())) return null;
        return kit.row({ icon: icons[n] || 'spark', tint: 'codex', label: one.name, detail: one.hint, id: 'robot-example-' + n, go: () => form(p, null, words.begin(fresh(), one, others)) });
      }).filter(Boolean)),
        kit.group(kit.row({ icon: 'plus', tint: 'muted', label: '自己写', id: 'robot-blank', go: () => form(p, null, fresh()) })));
    } });
  }
  /* from: the page of a sheet it is opened from (it goes back there), or null for a sheet of its own */
  function edit(from, known) { if (pressed('设置自动任务')) form(from, known, known); }
  function form(from, known, given) {
    const r = Object.assign({}, given, timing.begin(known), { crew: (given.crew || []).slice() });
    if (r.auto_dir) { r.dir = ''; delete r.dirs; }
    let confirmRemove = false;
    const made = {
      title: known ? '编辑自动任务' : '新建自动任务',
      build(p) {
        const v2 = hasV2();
        if (r.read || !v2) r.check = '';
        const others = tools().filter(tool => tool !== r.tool), offered = tools().includes(r.tool) ? tools() : [r.tool].concat(tools());
        const whole = el('p', { className: 'robot-whole', role: 'status' });
        const say = () => { whole.textContent = words.sentence({ ...r, dir: r.auto_dir ? '自动匹配的项目' : projectsOf(r).join('、') }, timing.howOften(r), tool => TOOLS[tool] || tool); };
        const named = tool => [tool, TOOLS[tool] || tool];
        const text = kit.area({ id: 'robot-text', value: r.text, placeholder: '例如：检查昨天的改动，把问题列出来', max: 4000, rows: 4, label: '要做的事', autofocus: !r.text }, value => { r.text = value; drawProject(); name.placeholder = words.title(value) || '名称'; });
        const projectSaid = () => r.auto_dir ? window.RemoteTeams.autoLabel(r.text) : projectsOf(r).length > 1 ? projectsOf(r).length + ' 个项目' : r.dir || '请选择';
        const project = kit.row({ icon: 'folder', tint: 'file', id: 'robot-dir', label: '项目', value: projectSaid(), go: () => p.sheet.push(projectPage(r)) });
        const drawProject = () => { project.querySelector('.rs-value').textContent = projectSaid(); };
        const name = kit.input({ id: 'robot-name', value: r.name, placeholder: words.title(r.text) || '名称', max: 40, label: '名称' });
        name.addEventListener('input', () => { r.name = name.value; });
        p.body.append(kit.section('要做的事', text),
          kit.section('谁来做', [kit.chips(offered.map(named), { chosen: r.tool, label: '谁来做' }, tool => { Object.assign(r, words.chosen(r, tool)); p.refresh(); }), kit.group(
            page.has('teams-models') ? kit.row({ icon: 'sliders', tint: 'muted', id: 'robot-model', label: '模型', value: modelSaid(r) || '工具默认', go: () => p.sheet.push(modelPage(r)) }) : null,
            project)]));
        if (others.length && !r.read) p.body.append(kit.section('可以指挥', kit.chips(others.map(named), { chosen: r.crew, multi: true, label: '可以指挥' }, crew => { r.crew = crew; say(); })));
        if (v2) p.body.append(window.RemoteTeams.autonomyField(r));
        p.body.append(...timing.fields(p, r, { id: 'robot', title: '什么时候做', next: '下次执行', days: page.has('schedule-days'), toast, changed: say }));
        if (v2 && !r.read) {
          const example = 'if exist alert.txt (exit /b 0) else (exit /b 1)';
          const check = kit.input({ id: 'robot-check', value: r.check || '', max: 400, label: '条件预检命令（选填）', placeholder: '命令返回 0 才唤醒 AI，例如 ' + example });
          check.addEventListener('input', () => { r.check = check.value; say(); });
          p.body.append(kit.section('条件预检命令（选填）', check, '仅填写可信命令。返回 0 才唤醒 AI。可用 ' + example + ' 检查项目中是否存在 alert.txt。'));
        }
        p.body.append(kit.section('其他', [kit.group(
          kit.row({ label: '只看，不改文件', id: 'robot-read', end: kit.toggle(r.read, on => { r.read = on; if (on) { r.crew = []; r.check = ''; } p.refresh(); }, '只看，不改文件') }),
          v2 ? kit.row({ label: '额度用尽自动换 AI', id: 'robot-failover', end: kit.toggle(r.failover !== false, on => { r.failover = on; }, '额度用尽自动换 AI') }) : null,
          kit.row({ label: '有新情况才提醒我', id: 'robot-quiet', end: kit.toggle(r.quiet, on => { r.quiet = on; }, '有新情况才提醒我') }),
          kit.row({ label: '每次接着同一段对话', id: 'robot-keep', end: kit.toggle(r.keep, on => { r.keep = on; }, '每次接着同一段对话') })), name]));
        say();
        const save = kit.go('保存', async () => {
          if (!r.text.trim()) { text.box.focus(); throw new Error('请写下要做的事'); }
          if (!r.dir && !r.auto_dir) throw new Error('请选择项目');
          if (!known && projectsOf(r).some(dir => !(page.data.device.workspaces || []).includes(dir))) throw new Error('原项目已不可用，请重新选择项目');
          timing.check(r, known);
          keep((await work('robot_set', { item: itemOf(r) })).robot);
          toast('已保存'); if (known && p.sheet.stack.length > 1) p.sheet.goBack(); else p.sheet.close('saved'); changed();
        }, { busy: '正在保存…', id: 'robot-save' });
        if (known) {
          const remove = kit.go('删除', async () => {
            if (!confirmRemove) { confirmRemove = true; remove.button.relabel('确认删除'); setTimeout(() => { confirmRemove = false; if (remove.button.isConnected) remove.button.relabel('删除'); }, 4000); return; }
            await work('robot_remove', { robot: known.id });
            if (robots) robots = robots.filter(one => one.id !== known.id);
            p.sheet.close('removed'); toast('已删除'); changed();
          }, { busy: '正在删除…', kind: 'danger', id: 'robot-remove' });
          p.foot.append(whole, save.said, remove.said, el('div', { className: 'rs-pair' }, remove.button, save.button));
        } else p.foot.append(whole, ...save.nodes);
      }
    };
    return from ? from.sheet.push(made) : window.RemoteSheet.open(made);
  }
  const projectPage = r => window.RemoteTeams.projectsPage({ value: projectsOf(r), multi: manyProjects(), auto: autoProjects(), changed: dirs => {
    r.dir = dirs[0] || '';
    r.auto_dir = autoProjects() && !dirs.length;
    if (manyProjects()) r.dirs = dirs; else delete r.dirs;
  } });
  // its model, and how hard it thinks
  function modelPage(r) {
    let asked = false;
    return { title: (TOOLS[r.tool] || r.tool) + ' 的模型', build(p) {
      if (!asked) { asked = true; window.RemoteTeams.loadModels(false, r.tool).then(found => { catalog = found || {}; if (!p.sheet.gone) p.refresh(); }); }
      if (!catalog) { p.body.append(kit.loading()); return; }
      const list = (catalog[r.tool] || []).slice(), chosen = list.find(m => m.id === r.model);
      if (r.model && !chosen) list.push({ id: r.model, label: r.model, efforts: r.effort ? [r.effort] : [] });
      p.body.append(kit.group(...[{ id: '', label: '工具默认' }].concat(list).map(m => kit.row({ label: m.label, checked: m.id === (r.model || ''), act: () => { r.model = m.id; if (r.effort && !(m.efforts || []).includes(r.effort)) r.effort = ''; p.refresh(); } }))));
      const efforts = ((chosen || list.find(m => m.isDefault) || {}).efforts || []).slice();
      if (r.effort && !efforts.includes(r.effort)) efforts.push(r.effort);
      if (efforts.length) p.body.append(kit.section('思考深度', kit.chips([['', '工具默认']].concat(efforts.map(e => [e, defaults.effortLabel(e)])), { chosen: r.effort || '' }, effort => { r.effort = effort; })));
      p.foot.append(kit.go('完成', async () => p.sheet.goBack(), { id: 'robot-model-done' }).button);
    } };
  }

  window.RemoteRobots = {
    connect(given, drawn) { actions = given; redraw = drawn; }, supported, autoProjects, load, show, begin, card, retry, atWork,
    signature: () => [robots, [...changing], hasV2()],
    count: () => robots && robots.length ? (robots.some(atWork) ? robots.filter(atWork).length + ' 个执行中 / ' : '') + robots.length + ' 个' : '',
    status: () => failure ? '读取失败，请重试；显示上次读取的自动任务。' : robots === null ? '正在读取自动任务…' : robots.length ? '' : '还没有自动任务。到时间由 AI 自己开始做，并把结果发到手机。',
    get robots() { return robots; }, get failure() { return failure; }
  };
})();
