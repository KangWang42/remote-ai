/* Agent 代理任务: several AIs at one piece of work on this computer (agent-windows/Teams.cs, docs/PROTOCOL.md `/api/work`
   "teams"). 写审: one writes, another reviews read-only (optionally discussing read-only first). 领队: one gives
   pieces of the work to the AIs best placed for them; each piece is a conversation of its own, listed with how it
   stands (`tasks` of the team), and its result goes back to the leader as it ends. 比稿: 2–3 AIs work in
   parallel inside isolated Git worktrees so the owner can compare diffs side by side and merge one. Each task opens
   as a chronological timeline with a persistent bottom composer to interject mid-run or continue after completion. */
(() => {
  'use strict';
  const page = window.RemoteCliPage, { el, svg, TOOLS, api, newId, toast } = page;
  const kit = window.RemoteSheet.ui;
  const TEAM = svg('<circle cx="8" cy="8.500" r="2.800"/><circle cx="16.500" cy="8.500" r="2.800"/><path d="M3.500 18.500c.6-3 2.400-4.500 4.500-4.500s3.900 1.500 4.500 4.500M12 18.500c.6-3 2.400-4.500 4.500-4.500s3.900 1.500 4.500 4.500"/>');
  const MODES = { review: '写审', panel: '会审', lead: '分工协作', compare: '比稿' }, ROUNDS = [1, 2, 3, 5, 10];
  const autonomy = { auto: '全托管', semi: '半托管', manual: '手动' };
  const autonomyField = plan => kit.section('自治档位', kit.seg(Object.entries(autonomy), plan.autonomy || 'auto',
    value => { plan.autonomy = value; }, { label: '自治档位', full: true }));
  // in the record: what is no one's words
  const META = ['目标', '结果', '切换', '成员', '验收'];
  const ROLES = { writer: '写手', reviewer: '审查', leader: '领队', user: '你' };
  const SHORT = { claude: 'CC', codex: 'CX', agy: 'AG', opencode: 'OC', qoder: 'QD', cline: 'CL', pi: 'PI', omp: 'OM', user: '你' };
  const TONE = { claude: 'n-cc', codex: 'n-cx', agy: 'n-ag', opencode: 'n-oc', qoder: 'n-qd', cline: 'n-cl', pi: 'n-pi', omp: 'n-pi', user: 'n-me' };
  const toneOf = tool => TONE[tool] || 'n-cx';
  const defaults = window.RemoteTeamDefaults;
  const EFFORT_LABELS = (defaults && defaults.EFFORT_LABELS) || { none: '无（none）', minimal: '极低（minimal）', low: '低（low）', medium: '中（medium）', high: '高（high）', xhigh: '极高（xhigh）', max: '最高（max）', ultra: '极致（ultra）' };
  const effortTag = level => defaults ? defaults.effortTag(level) : '思考 · ' + ((EFFORT_LABELS[String(level || '').trim().toLowerCase()] || '').replace(/（.*）/, '') || '默认');

  const STAGE_PAUSE_ICON = '<svg viewBox="0 0 12 12" width="10" height="10" fill="currentColor" aria-hidden="true"><rect x="2.5" y="2" width="2.4" height="8" rx="1"/><rect x="7.1" y="2" width="2.4" height="8" rx="1"/></svg>';
  // the colour of the state dot on the detail menu, matching the header's badge (badgeInfo)
  const TONE_DOT = { busy: 'var(--busy-dot, var(--busy))', confirm: 'var(--bad)', good: 'var(--good-dot, var(--good))', starting: 'var(--accent)', ended: 'var(--muted)' };
  let teams = null, failure = '', loading = null, activeSync = null, loadEpoch = 0;
  let modelCatalog = null, modelError = '', modelLoading = false, modelPromise = null;
  const mdCache = new Map();
  const isRichReady = () => !!(window.marked && window.DOMPurify);
  function renderRichBody(text, className) {
    if (page.markdownNode && isRichReady()) {
      const node = page.markdownNode(text, mdCache);
      node.className = className + ' ' + node.className;
      return node;
    }
    return el('p', { className, textContent: text || '' });
  }

  const work = (action, more) => api('api/work', Object.assign({ id: newId(), action }, more));
  const hasV2 = () => page.has('teams-v2');
  const hasModels = () => page.has('teams-models');
  const hasRoster = () => page.has('teams-roster');
  const hasAutonomy = mode => mode !== 'compare' && page.has('teams-autonomy');
  const hasEffort = () => page.has('teams-effort');
  const roundsOf = team => (team && team.rounds) || 3;
  // A computer names the tools that can be members (features `<tool>-team`); one that says
  // nothing about it offers the chat trio, matching earlier Windows versions.
  const able = () => {
    const device = (page.data && page.data.device) || {};
    const feats = device.features || [];
    const tools = (device.tools || []).filter(tool => tool !== 'shell' && policy.visible(device, tool));
    const flagged = tools.filter(tool => feats.includes(tool + '-team'));
    // Keep the same order as the console's teamToolsFor. The device's advertised
    // order is the shared preference used by automatic dispatch.
    return flagged.length ? flagged : tools.filter(tool => page.chatOk(tool));
  };
  const PHASE_LABELS = new Map([['discuss', '讨论方案'], ['members', '成员在做'], ['inspect', '独立审查'], ['edit', '主笔汇总'], ['brief', '交接中']]);
  const phaseLabel = phase => PHASE_LABELS.get(phase) || '';
  const titleOf = team => team.title || RemoteWork.title(team.goal);
  const statusOf = (team, confirm) => RemoteWork.team({ ...team,
    confirm: confirm || team.confirm || team.state === 'confirm' || team.tasks?.some(t => t.confirm || t.state === 'waiting') });
  const isActive = team => ['running', 'waiting', 'paused'].includes(statusOf(team));
  // A piece of work the leader gave out stands in the detail as a member does; its number is its role.
  const TASK_STATES = { queued: ['排队', 'pause'], running: ['进行中', 'busy'], waiting: ['等回答', 'ask'], completed: ['已完成', 'done'], failed: ['没做成', 'fail'], cancelled: ['已停止', 'hist'] };
  const tasksOf = team => team && team.mode === 'lead' && Array.isArray(team.tasks) ? team.tasks : [];
  const taskOf = (team, role) => tasksOf(team).find(t => t.task_id === role) || null;
  const taskOpen = task => task.state === 'running' || task.state === 'waiting' || task.state === 'queued';
  const deviceCards = () => page.data?.device?.team_cards || [];
  // The overview can change between two reads of the full team list.
  function listed() {
    const fullById = new Map((teams || []).map(t => [t.id, t]));
    if (!deviceCards().length) return [...fullById.values()];
    const all = new Map();
    for (const card of deviceCards()) {
      const full = fullById.get(card.id);
      all.set(card.id, { ...full, ...card });
    }
    return [...all.values()];
  }
  function members(team) {
    const rows = memberRolesOf(team).map(role => {
      const session = sessionOf(team, role), task = taskOf(team, role);
      return { role: task ? '子任务' : roleTitle(role) || '成员', title: task && taskTitle(task), tool: toolOf(team, role),
        session: session?.id, terminal: terminalOf(team, role), taskId: task?.task_id || '',
        task: task || null, state: task?.state || '', result: task?.result || task?.said || task?.note || task?.question || '' };
    }).filter(m => m.session || m.terminal || m.title);
    if (team.leader) rows.unshift({ ...team.leader, role: '领队' });
    for (const m of team.former || []) rows.push({ ...m, role: '前任领队' });
    return rows;
  }
  const answering = new Set(), answered = new Map();
  const taskKey = (team, task) => team.id + '/' + task.task_id;
  const questionId = task => task.ask_id || JSON.stringify([task.question, task.choices]);
  // An overview may already show the next question, even for a task absent from the last detail.
  // Never attach an earlier question's options to a new ask_id.
  function reportedQuestions(team) {
    const card = deviceCards().find(c => c.id === team.id);
    const count = card?.task_counts?.waiting;
    if (card && ['done', 'stopped', 'failed'].includes(card.state)) return [];
    if (count === 0 && !card?.waiting_question) return [];
    const q = card?.waiting_question || team.waiting_question;
    const waiting = new Map(tasksOf(team).filter(t => t.state === 'waiting').map(t => [t.task_id, t]));
    const pending = [];
    if (q?.task_id) {
      const task = waiting.get(q.task_id);
      const same = task && (!q.ask_id || !task.ask_id || q.ask_id === task.ask_id) &&
        (!q.question || !task.question || q.question === task.question);
      pending.push({ ...(same ? task : {}), ...q, ask_id: q.ask_id || task?.ask_id,
        choices: q.choices?.length ? q.choices : same ? task.choices : [] });
      waiting.delete(q.task_id);
    }
    for (const task of waiting.values()) {
      if (count != null && pending.length >= count) break;
      pending.push(task);
    }
    return pending;
  }
  function questions(team) {
    return reportedQuestions(team).filter(task => answered.get(taskKey(team, task)) !== questionId(task));
  }
  const waitingWithoutDetails = team => team.task_counts?.waiting > 0 && !reportedQuestions(team).length;
  // The projects a piece of work is in (`dirs`, from a computer that can take several; `dir` is the first of them).
  const MOST_PROJECTS = 8;
  const manyProjects = () => page.has('teams-multi-dir');
  // With `auto_dir` the computer finds them from the goal: none are listed until it has.
  const AUTO_PROJECT = '自动选项目';
  const autoProjects = () => page.has('teams-auto-dir');
  const projectsOf = item => item && item.dirs && item.dirs.length ? item.dirs : item && item.dir && !item.auto_dir ? [item.dir] : [];
  // No project at all is only given where the computer can choose.
  const projectFields = dirs => !dirs.length && autoProjects() ? { auto_dir: true } : dirs.length > 1 ? { dir: dirs[0], dirs: dirs.slice() } : { dir: dirs[0] || '' };
  const projectName = dir => dir.split(/[\\/]/).pop() || dir;
  const projectLine = item => { const dirs = projectsOf(item); return dirs.length > 1 ? projectName(dirs[0]) + ' 等 ' + dirs.length + ' 个项目' : dirs[0] || (item && item.auto_dir ? AUTO_PROJECT : ''); };
  // The projects a goal names. The longest name takes its words, so `app` is not also found in `app-server`.
  function matchProjects(text) {
    let rest = text.toLowerCase();
    const found = [];
    ((page.data.device || {}).workspaces || []).flatMap(dir => [dir, projectName(dir)].map(word => ({ dir, word: word.toLowerCase() })))
      .sort((a, b) => b.word.length - a.word.length)
      .forEach(({ dir, word }) => { if (!found.includes(dir) && rest.includes(word)) { found.push(dir); rest = rest.split(word).join('\n'); } });
    return found;
  }
  // What stands for the project while the computer is to choose: a hint only, the choice stays with the computer.
  function autoLabel(text) {
    const found = matchProjects(text || '');
    return !found.length ? AUTO_PROJECT : '自动 · ' + (found.length === 1 ? projectName(found[0]) : found.length + ' 个项目');
  }
  function projectTags(dirs, most = 2, auto = false) {
    if (!dirs.length) return auto ? el('span', { className: 'proj-tags' }, el('span', { className: 'proj-tag', textContent: AUTO_PROJECT })) : '';
    return el('span', { className: 'proj-tags', title: dirs.join('、') }, ...dirs.slice(0, most).map(dir => el('span', { className: 'proj-tag', textContent: projectName(dir) })),
      dirs.length > most ? el('span', { className: 'proj-tag more', textContent: '+' + (dirs.length - most) }) : '');
  }
  // A page of a sheet that chooses the project, or several (`multi`), or leaves it to the computer (`auto`: none chosen);
  // `changed` is told at each press.
  function projectsPage({ value, multi, auto, changed }) {
    let chosen = value.slice(0, multi ? MOST_PROJECTS : 1);
    const leave = p => p.sheet.stack.length > 1 ? p.sheet.goBack() : p.sheet.close('chosen');
    return { title: '选择项目', build(p) {
      const projects = page.data.device.workspaces || [], first = projects.slice(0, MOST_PROJECTS);
      const set = next => { chosen = next; changed(chosen.slice()); if (multi) p.refresh(); else leave(p); };
      const rows = chosen.filter(dir => !projects.includes(dir)).concat(projects).map(dir => {
        const on = chosen.includes(dir), gone = !projects.includes(dir);
        const row = kit.row({ icon: 'folder', tint: 'file', label: dir, detail: gone ? '已不可用' : '', checked: on, act: () => {
          if (!multi) return gone ? toast('这个项目已不可用') : set([dir]);
          if (!on && chosen.length >= MOST_PROJECTS) return toast('最多选 ' + MOST_PROJECTS + ' 个项目');
          set(on ? chosen.filter(one => one !== dir) : chosen.concat(dir));
        } });
        if (multi) row.setAttribute('role', 'checkbox');
        return row;
      });
      if (auto) p.body.append(kit.group(kit.row({ icon: 'spark', tint: 'agy', id: 'projects-auto', label: AUTO_PROJECT, detail: '按任务内容自动匹配 1 个或多个项目', checked: !chosen.length,
        act: () => { chosen = []; changed([]); leave(p); } })));
      if (multi) p.body.append(el('div', { className: 'projects-head' }, el('div', {}, el('span', { role: 'status', textContent: '已选 ' + chosen.length + ' 个' }), el('small', { textContent: '可单选或多选（最多 ' + MOST_PROJECTS + ' 个）' })),
        el('button', { type: 'button', textContent: projects.length > MOST_PROJECTS ? '选前 ' + MOST_PROJECTS + ' 个' : '全选', disabled: first.every(dir => chosen.includes(dir)), onclick: () => set(first) }),
        el('button', { type: 'button', textContent: '清空', disabled: !chosen.length, onclick: () => set([]) })));
      p.body.append(kit.group(...rows));
      if (multi) p.foot.append(kit.go('完成', async () => leave(p), { id: 'projects-done' }).button);
    } };
  }
  const taskTitle = task => String(task.title || '').split(' · ')[0] || '子任务';
  const terminalOf = (team, role) => { const task = taskOf(team, role); return task ? task.terminal || '' : (team.members || {})[role] || ''; };
  const sessionOf = (team, role) => {
    const task = taskOf(team, role);
    return task ? (task.session ? { id: task.session, tool: task.tool } : null) : (team.member_sessions || {})[role] || null;
  };
  const rosterOf = team => Array.isArray(team && team.roster)
    ? team.roster.filter(r => r && typeof r.role === 'string' && r.role && typeof r.tool === 'string' && r.tool)
    : [];
  const rosterEntry = (team, role) => {
    if (!role) return null;
    const clean = role.startsWith('discuss:') ? role.slice(8) : role;
    return rosterOf(team).find(r => r.role === role || r.role === clean) || null;
  };
  const roleTitle = role => {
    if (!role) return '';
    if (ROLES[role]) return ROLES[role];
    const m = /^member-(\d+)$/.exec(role);
    return m ? '执行成员 ' + m[1] : '';
  };
  const summarizeTools = list => {
    const counts = new Map();
    list.forEach(t => counts.set(t, (counts.get(t) || 0) + 1));
    return [...counts.entries()].map(([t, n]) => (TOOLS[t] || t) + (n > 1 ? ' ×' + n : '')).join('、');
  };
  const toolOf = (team, role) => {
    if (!role) return '';
    const entry = taskOf(team, role) || rosterEntry(team, role);
    if (entry) return entry.tool;
    const ms = team && team.member_sessions && team.member_sessions[role];
    if (ms && ms.tool) return ms.tool;
    if (role.startsWith('discuss:')) return role.slice(8);
    if (role === 'writer' || role === 'leader') return (team && team.tools && team.tools[0]) || '';
    if (role === 'reviewer') return (team && team.tools && team.tools[1]) || '';
    return role;
  };
  const modelOf = (team, role) => {
    const entry = taskOf(team, role) || rosterEntry(team, role);
    if (entry) return String(entry.model || entry.default_model || '').trim();
    const tool = toolOf(team, role);
    return String((team && team.models && team.models[tool]) || '').trim();
  };
  const effortOf = (team, role) => {
    const entry = taskOf(team, role) || rosterEntry(team, role);
    if (entry) return String(entry.effort || '').trim().toLowerCase();
    const tool = toolOf(team, role);
    return String((team && team.efforts && team.efforts[tool]) || '').trim().toLowerCase();
  };
  const roleName = (team, role) => {
    if (role === 'user') return '你';
    if (META.includes(role)) return role;
    const task = taskOf(team, role);
    if (task) return taskTitle(task);
    if (role.startsWith('discuss:')) {
      const inner = role.slice(8), tool = toolOf(team, role), title = roleTitle(inner);
      return '讨论 · ' + (title ? title + ' · ' : '') + (TOOLS[tool] || tool);
    }
    const tool = toolOf(team, role);
    if (team && team.mode === 'panel') return (role === 'writer' ? '主笔 · ' : '审查 · ') + (TOOLS[tool] || tool);
    if (team && team.mode === 'compare') return '候选 · ' + (TOOLS[tool] || tool);
    const title = roleTitle(role);
    return (title ? title + ' · ' : '执行成员 · ') + (TOOLS[tool] || tool);
  };
  const who = team => {
    const roster = rosterOf(team);
    if (team && team.mode === 'lead' && roster.length) {
      const leader = roster.find(r => r.role === 'leader') || roster[0];
      const rest = roster.filter(r => r !== leader).map(r => r.tool);
      const leadName = TOOLS[leader.tool] || leader.tool || '';
      return rest.length ? leadName + ' 带 ' + summarizeTools(rest) : leadName + (team.auto_roster ? ' 自动组队' : '');
    }
    const list = (team && team.tools) || [];
    if (team && team.mode === 'panel') return (TOOLS[list[0]] || list[0]) + ' 主笔 · ' + summarizeTools(list.slice(1)) + ' 独立审查';
    if (team && team.mode === 'review') return (TOOLS[list[0]] || list[0] || '') + ' 写 · ' + (TOOLS[list[1]] || list[1] || '') + ' 审';
    if (team && team.mode === 'compare') return list.map(t => TOOLS[t] || t).join(' vs ');
    return (TOOLS[list[0]] || list[0] || '') + (list.length > 1 ? ' 带 ' + summarizeTools(list.slice(1)) : team && team.auto_roster ? ' 自动组队' : '');
  };

  const normalizeModels = raw => defaults ? defaults.normalizeModels(raw) : {};
  async function loadModels(force, selected) {
    const tool = policy.selected(page.data.device, selected);
    if (!hasModels() || !page.usable()) return modelCatalog;
    if (!force && modelCatalog && (!tool || modelCatalog[tool]) && !modelError) return modelCatalog;
    if (modelPromise) {
      await modelPromise;
      return tool || force ? loadModels(force, selected) : modelCatalog;
    }
    modelLoading = true;
    modelError = '';
    modelPromise = (async () => {
      try {
        const res = await work('team_models', { ...(tool ? { tool } : {}), ...(force ? { refresh: true } : {}) });
        if (tool && !res.models?.[tool]) throw new Error('请更新电脑端和中转');
        modelCatalog = { ...modelCatalog, ...normalizeModels(res.models) };
        modelError = '';
      } catch (error) {
        modelError = (error && error.message) || '无法读取模型列表';
      } finally {
        modelLoading = false;
        modelPromise = null;
      }
      return modelCatalog;
    })();
    return modelPromise;
  }
  function modelLabel(tool, id) {
    const clean = String(id || '').trim();
    if (!clean) return '默认';
    const list = (modelCatalog && modelCatalog[tool]) || [];
    const found = list.find(item => item.id === clean);
    return found ? found.label : clean;
  }
  function effortLabel(level) {
    const clean = String(level || '').trim().toLowerCase();
    if (!clean) return '工具默认';
    return EFFORT_LABELS[clean] || clean;
  }
  function modelEntry(tool, modelId) {
    const list = (modelCatalog && modelCatalog[tool]) || [];
    const clean = String(modelId || '').trim();
    if (clean) return list.find(item => item.id === clean) || null;
    return list.find(item => item.isDefault) || null;
  }
  function effortListFor(tool, modelId) {
    const item = modelEntry(tool, modelId);
    return item && Array.isArray(item.efforts) ? item.efforts : [];
  }
  function reconcileModel(tool, modelId) {
    const clean = String(modelId || '').trim();
    if (!clean || !hasModels()) return '';
    if (!modelCatalog) return clean;
    const list = modelCatalog[tool] || [];
    return list.some(item => item.id === clean) ? clean : '';
  }
  function reconcileEffort(tool, modelId, effortId) {
    const clean = String(effortId || '').trim().toLowerCase();
    if (!clean || !hasEffort()) return '';
    if (!modelCatalog) return clean;
    return effortListFor(tool, modelId).includes(clean) ? clean : '';
  }
  function modelOptions(tool, selected) {
    const list = (modelCatalog && modelCatalog[tool]) || [];
    const options = [['', '工具默认']].concat(list.map(item => [item.id, item.label]));
    const clean = String(selected || '').trim();
    if (clean && !list.some(item => item.id === clean)) options.push([clean, clean]);
    return options;
  }
  function effortOptions(tool, modelId, selected) {
    const list = effortListFor(tool, modelId);
    const options = [['', '工具默认']].concat(list.map(level => [level, effortLabel(level)]));
    const clean = String(selected || '').trim().toLowerCase();
    if (clean && !list.includes(clean)) options.push([clean, effortLabel(clean)]);
    return options;
  }
  function makeModelSelect({ id, tool, value, ariaLabel, className, disabled, onchange }) {
    const options = disabled ? [['', '工具默认']] : modelOptions(tool, value);
    const select = el('select', { id, className: className || 'team-model-select', 'aria-label': ariaLabel, disabled: !!disabled },
      ...options.map(([val, label]) => el('option', { value: val, textContent: label, selected: val === (disabled ? '' : value) })));
    if (!disabled) select.addEventListener('change', () => onchange(select.value));
    return select;
  }
  function makeEffortSelect({ id, tool, model, value, ariaLabel, className, disabled, onchange }) {
    const options = disabled ? [['', '工具默认']] : effortOptions(tool, model, value);
    const select = el('select', { id, className: className || 'team-slot-select', 'aria-label': ariaLabel, disabled: !!disabled },
      ...options.map(([val, label]) => el('option', { value: val, textContent: label, selected: val === (disabled ? '' : value) })));
    if (!disabled) select.addEventListener('change', () => onchange(select.value));
    return select;
  }
  function plannedRoles(team) {
    if (!team) return [];
    if (team.mode === 'lead') return ['leader'];
    const roster = rosterOf(team);
    if (roster.length) return roster.map(r => r.role);
    const list = team.tools || [];
    if (team.mode === 'panel') return ['writer', ...list.slice(1)];
    if (team.mode === 'review') return list.length >= 2 ? ['writer', 'reviewer'] : ['writer'];
    return list.slice();
  }
  function memberRolesOf(team) {
    const seen = new Set(), out = [];
    const add = role => { if (role && !seen.has(role)) { seen.add(role); out.push(role); } };
    plannedRoles(team).forEach(add);
    Object.keys((team && team.members) || {}).forEach(add);
    Object.keys((team && team.member_sessions) || {}).forEach(add);
    // what is at work first, then what is over, the latest first
    const given = tasksOf(team);
    given.filter(taskOpen).concat(given.filter(t => !taskOpen(t)).reverse()).forEach(t => add(t.task_id));
    return out;
  }

  // A removed task leaves the list at once; a reading begun before it was removed is not taken.
  function forgetTeam(id) {
    loadEpoch++;
    for (const key of answered.keys()) if (key.startsWith(id + '/')) answered.delete(key);
    if (Array.isArray(teams)) teams = teams.filter(team => team && team.id !== id);
  }
  // Resolves true only when the computer's list was read and taken: a task missing from it is gone. A reading that
  // failed, was not possible, or was overtaken by a removal leaves the list as it was and says nothing about any task.
  function load() {
    if (!page.has('teams') || !page.usable()) return Promise.resolve(false);
    if (!loading) loading = read().finally(() => { loading = null; });
    return loading;
  }
  async function read() {
    const epoch = loadEpoch;
    try {
      const latest = (await work('teams')).teams || [];
      failure = '';
      if (epoch !== loadEpoch) return false;
      teams = latest;
      // A later identical question without an ask_id must be answerable after the old one has cleared.
      if (answered.size) {
        const waiting = new Set(teams.flatMap(team => reportedQuestions(team).map(task => taskKey(team, task))));
        for (const key of answered.keys()) if (!waiting.has(key)) answered.delete(key);
      }
      return true;
    }
    catch (error) { failure = error.message; return false; }
  }

  // Ignore a list read that began before a successful write.
  async function reloadTeams() {
    loadEpoch++;
    if (loading) await loading;
    return load();
  }

  function answers(team, task, refresh) {
    if (!page.has('teams-answer') || !task?.task_id || !Array.isArray(task.choices) || !task.choices.length) return '';
    const key = taskKey(team, task), askId = task.ask_id, question = questionId(task);
    const error = el('small', { role: 'alert', hidden: true });
    const group = el('div', { className: 'team-answers', role: 'group', ariaLabel: task.question || '选择回答' });
    const disable = busy => group.querySelectorAll('button').forEach(b => { b.disabled = busy; });
    async function answer(index) {
      if (!group.isConnected || answering.has(key) || answered.get(key) === question) return;
      const latest = (teams || []).find(t => t.id === team.id) || team;
      const current = questions(latest).find(t => t.task_id === task.task_id);
      if (!page.has('teams-answer') || !current || questionId(current) !== question || current.choices?.[index] !== task.choices[index]) {
        disable(true);
        error.textContent = '问题已更新，请查看最新问题';
        error.hidden = false;
        if (refresh) refresh();
        if (activeSync) activeSync();
        return;
      }
      answering.add(key);
      disable(true);
      error.hidden = true;
      try {
        if (!page.usable()) throw new Error('电脑离线，暂时无法回答');
        const result = await work('team_answer', { team: team.id, task: task.task_id, answer: String(index + 1),
          ...(askId ? { ask_id: askId } : {}) });
        answered.set(key, question);
        const fresh = await reloadTeams();
        if (!fresh && result.team && teams) teams = teams.map(t => t.id === team.id ? result.team : t);
        if (refresh) refresh();
        if (activeSync) activeSync();
        page.refresh();
        if (!fresh && !result.team) throw new Error('已回答，任务状态未能刷新，请重新读取');
      } catch (err) {
        error.textContent = err.message;
        error.hidden = false;
      } finally {
        answering.delete(key);
        disable(answered.get(key) === question);
      }
    }
    task.choices.forEach((choice, index) => {
      group.append(el('button', { type: 'button', textContent: choice, onclick: () => answer(index) }));
    });
    group.append(error);
    return group;
  }

  const remaining = tool => {
    const left = page.WorkActions.quotaLeft(page.data.device, tool);
    return left === null ? '' : ' · 剩 ' + left + '%';
  };
  const policy = window.RemoteToolPolicy;
  const namedTools = tools => tools.map(tool => [tool, [TOOLS[tool], policy.summary(page.data.device, tool)].filter(Boolean).join(' · ') + remaining(tool)]);

  const RULES_KEY = 'remotecli.team.rules';
  const LEADER_KEY = 'remotecli.team.leader';
  const savedRules = () => { try { return localStorage.getItem(RULES_KEY) || ''; } catch { return ''; } };
  const keepRules = text => { try { if (text) localStorage.setItem(RULES_KEY, text); else localStorage.removeItem(RULES_KEY); } catch { } };
  const savedLeader = () => {
    try {
      const raw = JSON.parse(localStorage.getItem(LEADER_KEY) || 'null');
      return raw && typeof raw === 'object' ? raw : null;
    } catch { return null; }
  };
  const keepLeader = prefs => {
    try {
      if (prefs && prefs.tool) localStorage.setItem(LEADER_KEY, JSON.stringify({ tool: prefs.tool, model: prefs.model || '', effort: prefs.effort || '', autoRoster: !!prefs.autoRoster }));
      else localStorage.removeItem(LEADER_KEY);
    } catch { }
  };

  // ---- a new one
  const autoAvailable = tool => policy.automatic(page.data.device, tool) && page.WorkActions.quotaLeft(page.data.device, tool) !== 0;
  const preferredLeader = (automatic, restored) => restored && automatic.includes(restored.tool)
    ? restored.tool : automatic[0] || '';
  const compatible = (team, dirs) => !dirs.length || !projectsOf(team).length || projectsOf(team).some(d => dirs.includes(d));
  function candidates(dirs) {
    return listed().filter(t => !RemoteWork.shelved({ archived: t.archived, status: statusOf(t) }) && compatible(t, dirs))
      .map(t => ({ id: t.id, goal: t.goal, title: titleOf(t), status: statusOf(t), at: 1000 * (t.updated || t.created || 0) }));
  }
  async function startTeam(item, separate) {
    if (page.has('teams-status')) item.duplicate = separate ? 'separate' : 'ask';
    else if (!separate) {
      const duplicate = candidates(projectsOf(item)).find(t => RemoteWork.sameGoal(item.goal, t.goal));
      if (duplicate) return { duplicate };
    }
    return work('team_start', { item });
  }
  /** What a leader that waits for its owner is told at one press. */
  function approvals(team) {
    if (!hasV2() || team.mode !== 'lead' || team.phase !== 'decision') return '';
    const receipts = RemoteWork.ANSWERS.map(() => newId());     // the same number when a press is tried again
    const row = el('div', { className: 'answers' }, ...RemoteWork.ANSWERS.map(([label, text], i) => el('button', { type: 'button', className: i ? 'no' : 'yes', textContent: label, onclick: async () => {
      const all = [...row.children]; all.forEach(b => { b.disabled = true; });
      try { await supplement(team, text, receipts[i]); }
      catch (error) { toast(error.message); all.forEach(b => { b.disabled = false; }); }
    } })));
    return row;
  }
  async function supplement(target, text, id) {
    const result = await work('team_say', { id, team: target.id, text });
    if (result.team?.id !== target.id) throw new Error('未能确认送达，请查看原任务');
    toast(result.queued ? '排队中' : '已送达');
    await reloadTeams(); await page.refresh();
  }
  async function dispatch({ id, goal, dirs, autonomy, leader: requested, separate, context }) {
    const address = window.RemoteFollowUp.address(goal);
    if (address) {
      await window.RemoteFollowUp.send(address, work, deviceCards(), page.has('teams') && hasV2());
      toast('已发送到原目标');
      await reloadTeams();
      page.refresh();
      return;
    }
    const automatic = able().filter(autoAvailable);
    if (!requested && !automatic.length) throw new Error('没有可自动使用的 AI，请先检查电脑端的 AI 设置');
    const tool = requested || preferredLeader(automatic, savedLeader());
    if (!able().includes(tool)) throw new Error('领队不可用，请重新选择');
    const model = hasModels() && defaults ? defaults.resolveModel(tool, modelCatalog) : '';
    const effort = hasEffort() && defaults ? defaults.resolveEffort(tool, model, modelCatalog) : '';
    const leader = { role: 'leader', tool, model };
    if (effort) leader.effort = effort;
    const item = { id, goal, ...projectFields(dirs), mode: 'lead', auto_roster: true, tools: [tool], roster: [leader] };
    if (hasAutonomy(item.mode)) item.autonomy = autonomy;
    if (context) item.context = context;
    const rules = savedRules().trim();
    if (rules) item.rules = rules;
    const made = await startTeam(item, separate || !!context);
    if (made.duplicate) return made.duplicate;
    if (made.team) teams = [made.team, ...(teams || []).filter(t => t.id !== made.team.id)];
    await Promise.all([reloadTeams(), page.refresh()]);
    page.redraw();
  }

  function begin(seed = {}) {
    if (!page.usable()) return toast('电脑离线，暂时不能开始');
    if (!page.has('teams')) return toast('这台电脑的电脑端不支持 任务，请更新电脑端');
    const tools = able(), projects = (page.data.device.workspaces || []);
    const rosterSupported = hasRoster();
    if (rosterSupported ? tools.length < 1 : tools.length < 2) {
      return toast(rosterSupported
        ? '需要这台电脑有至少一个可参与 任务的 AI 工具'
        : '需要这台电脑有至少两个可参与 任务的 AI 工具');
    }
    if (!projects.length) return toast('请先添加一个项目');
    const savedPrefs = defaults ? defaults.readPrefs() : { models: {}, efforts: {} };
    const defaultModelFor = tool => (hasModels() && defaults) ? defaults.resolveModel(tool, modelCatalog, savedPrefs) : '';
    const defaultEffortFor = (tool, modelId) => (hasEffort() && defaults) ? defaults.resolveEffort(tool, modelId, modelCatalog, savedPrefs) : '';

    const automatic = tools.filter(autoAvailable);
    const defaultWriter = automatic.includes('claude') ? 'claude' : automatic[0] || '';
    const defaultReviewer = automatic.includes('agy') && defaultWriter !== 'agy' ? 'agy' : automatic.find(t => t !== defaultWriter) || '';
    const restored = savedLeader();
    const restoredTool = restored && automatic.includes(restored.tool) ? restored.tool : '';
    const defaultLeader = seed.leader || preferredLeader(automatic, restored);
    let leaderExplicit = !!seed.leader;
    const defaultMembers = automatic.filter(t => t !== defaultLeader);
    const plan = {
      id: newId(), mode: rosterSupported && (seed.leader || tools.length < 2 || projectsOf(seed).length > 1 || (seed.auto_dir && autoProjects())) ? 'lead' : 'review', goal: seed.goal || '', rules: savedRules(), discuss: false,
      dirs: projectsOf(seed).length ? projectsOf(seed) : projects.length === 1 && !autoProjects() ? [projects[0]] : [], autonomy: seed.autonomy || 'auto',
      writer: defaultWriter, reviewer: defaultReviewer, leader: defaultLeader,
      reviewers: automatic.filter(t => t !== defaultWriter).concat(defaultWriter).filter(Boolean).slice(0, 2),
      members: defaultMembers,
      autoRoster: restoredTool && typeof restored.autoRoster === 'boolean' ? restored.autoRoster : hasRoster(),
      leaderModel: '', leaderCustomModel: false,
      leaderEffort: '', leaderCustomEffort: false,
      rosterMembers: defaultMembers.slice(0, 2).map(tool => ({ tool, model: '', effort: '', customModel: false, customEffort: false })),
      compareTools: automatic.slice(0, 3),
      modelOverrides: {},
      effortOverrides: {},
      moreOpen: false,
      rounds: 3,
    };

    const effectiveToolModel = tool => {
      if (!hasModels()) return '';
      if (Object.prototype.hasOwnProperty.call(plan.modelOverrides, tool)) return reconcileModel(tool, plan.modelOverrides[tool]);
      return defaultModelFor(tool);
    };
    const effectiveToolEffort = (tool, modelId) => {
      if (!hasEffort()) return '';
      const m = modelId === undefined ? effectiveToolModel(tool) : modelId;
      if (Object.prototype.hasOwnProperty.call(plan.effortOverrides, tool)) return reconcileEffort(tool, m, plan.effortOverrides[tool]);
      return defaultEffortFor(tool, m);
    };
    const effectiveLeaderModel = () => !hasModels() ? '' : plan.leaderCustomModel ? reconcileModel(plan.leader, plan.leaderModel) : defaultModelFor(plan.leader);
    const effectiveLeaderEffort = modelId => {
      if (!hasEffort()) return '';
      const m = modelId === undefined ? effectiveLeaderModel() : modelId;
      return plan.leaderCustomEffort ? reconcileEffort(plan.leader, m, plan.leaderEffort) : defaultEffortFor(plan.leader, m);
    };
    const effectiveSlotModel = slot => !hasModels() ? '' : slot.customModel ? reconcileModel(slot.tool, slot.model) : defaultModelFor(slot.tool);
    const effectiveSlotEffort = (slot, modelId) => {
      if (!hasEffort()) return '';
      const m = modelId === undefined ? effectiveSlotModel(slot) : modelId;
      return slot.customEffort ? reconcileEffort(slot.tool, m, slot.effort) : defaultEffortFor(slot.tool, m);
    };

    let beginSheet = null, rosterBox = null, moreHost = null;
    // Only a leader finds the projects by itself; the other ways need one, and the only one there is needs no asking.
    const mayAuto = () => plan.mode === 'lead' && autoProjects();
    const dirsNow = () => plan.mode === 'lead' && manyProjects() ? plan.dirs
      : (plan.dirs.length || mayAuto() || projects.length > 1 ? plan.dirs : projects).slice(0, 1);
    function activeRoleRows() {
      if (plan.mode === 'panel') return [...new Set([plan.writer, ...plan.reviewers])].map(tool => ({
        role: tool !== plan.writer ? '审查' : plan.reviewers.includes(tool) ? '主笔 / 审查' : '主笔', tool
      }));
      if (plan.mode === 'review') {
        if (plan.writer === plan.reviewer) return [{ role: '写手 / 审查', tool: plan.writer }];
        return [{ role: '写手', tool: plan.writer }, { role: '审查', tool: plan.reviewer }];
      }
      if (plan.mode === 'lead') {
        return [{ role: '领队', tool: plan.leader }].concat(plan.members.map(t => ({ role: '执行成员', tool: t })));
      }
      return plan.compareTools.slice(0, 3).map(t => ({ role: '候选', tool: t }));
    }
    function syncCatalogDefaults() {
      if (plan.leaderCustomModel) plan.leaderModel = reconcileModel(plan.leader, plan.leaderModel);
      if (plan.leaderCustomEffort) plan.leaderEffort = reconcileEffort(plan.leader, effectiveLeaderModel(), plan.leaderEffort);
      plan.rosterMembers.forEach(slot => {
        if (slot.customModel) slot.model = reconcileModel(slot.tool, slot.model);
        if (slot.customEffort) slot.effort = reconcileEffort(slot.tool, effectiveSlotModel(slot), slot.effort);
      });
      Object.keys(plan.modelOverrides).forEach(tool => { plan.modelOverrides[tool] = reconcileModel(tool, plan.modelOverrides[tool]); });
      Object.keys(plan.effortOverrides).forEach(tool => { plan.effortOverrides[tool] = reconcileEffort(tool, effectiveToolModel(tool), plan.effortOverrides[tool]); });
      if (modelError) plan.moreOpen = true;
    }
    function hasOneShotOverride() {
      if (plan.mode === 'lead' && hasRoster()) {
        if (plan.leaderCustomModel || plan.leaderCustomEffort) return true;
        return !plan.autoRoster && plan.rosterMembers.some(s => s.customModel || s.customEffort);
      }
      const activeTools = [...new Set(activeRoleRows().map(r => r.tool))];
      return activeTools.some(t => Object.prototype.hasOwnProperty.call(plan.modelOverrides, t) || Object.prototype.hasOwnProperty.call(plan.effortOverrides, t));
    }
    function moreSummaryLine() {
      if (modelError) return '模型列表读取失败，点此重试或使用工具默认';
      if (modelLoading && !modelCatalog) return '正在读取模型目录，默认按设置与推荐配置';
      if (!hasModels()) return '先讨论、分工偏好等高级选项';
      const shortE = level => (defaults && defaults.shortEffortLabel ? defaults.shortEffortLabel(level) : level);
      if (plan.mode === 'lead' && hasRoster()) {
        const lm = effectiveLeaderModel(), le = effectiveLeaderEffort(lm);
        const parts = ['领队 ' + modelLabel(plan.leader, lm) + (le ? '·' + shortE(le) : '')];
        if (!plan.autoRoster) {
          plan.rosterMembers.forEach((slot, idx) => {
            const sm = effectiveSlotModel(slot), se = effectiveSlotEffort(slot, sm);
            parts.push('成员' + (idx + 1) + ' ' + modelLabel(slot.tool, sm) + (se ? '·' + shortE(se) : ''));
          });
        }
        return parts.join(' / ');
      }
      const uniqueTools = [...new Set(activeRoleRows().map(r => r.tool))];
      return uniqueTools.map(tool => {
        const m = effectiveToolModel(tool), e = effectiveToolEffort(tool, m);
        return modelLabel(tool, m) + (e ? '·' + shortE(e) : '');
      }).join(' / ');
    }
    let requestedTool = '';
    function modelNoticeNodes(onRetry) {
      const nodes = [];
      if (modelLoading && !modelCatalog) {
        nodes.push(kit.note('正在读取可用模型与思考深度，也可直接开始'));
      }
      if (modelError) {
        nodes.push(el('div', { className: 'team-models-error', role: 'alert' },
          el('span', { textContent: '模型列表加载失败：' + modelError + '（仍可使用工具默认）' }),
          el('button', {
            type: 'button', id: 'team-models-retry', className: 'team-models-retry',
            textContent: modelLoading ? '读取中…' : '重试', disabled: modelLoading,
            onclick: () => { loadModels(true, requestedTool).then(() => { syncCatalogDefaults(); onRetry(); }); onRetry(); }
          })));
      }
      return nodes;
    }
    function selectedTool(tool) {
      if (!policy.selected(page.data.device, tool)) return;
      requestedTool = tool;
      loadModels(false, tool).then(() => { syncCatalogDefaults(); refreshAllSections(); });
    }
    function makeToolSelect({ id, value, ariaLabel, onchange }) {
      const options = namedTools(tools);
      if (!value) options.unshift(['', '请选择工具']);
      const select = el('select', { id, className: 'team-slot-select', 'aria-label': ariaLabel },
        ...options.map(([val, label]) => el('option', { value: val, textContent: label, selected: val === value })));
      select.addEventListener('change', () => { onchange(select.value); selectedTool(select.value); });
      return select;
    }
    function makeField(labelText, control) {
      return el('div', { className: 'team-field' },
        el('label', { htmlFor: control.id, textContent: labelText }),
        control);
    }
    function slotBadgeSummary(tool, modelId, effortId) {
      if (!hasModels()) return '';
      const chips = [el('span', { textContent: modelLabel(tool, modelId) })];
      if (hasEffort() && effortId) chips.push(el('span', { className: 'effort', textContent: effortTag(effortId) }));
      return el('div', { className: 'team-slot-summary' }, ...chips);
    }
    function refreshAllSections() {
      renderRoster();
      renderMore();
    }
    function renderRoster() {
      if (!rosterBox) return;
      if (plan.mode !== 'lead' || !hasRoster()) { rosterBox.replaceChildren(); return; }
      const sections = [];
      const lm = effectiveLeaderModel(), le = effectiveLeaderEffort(lm);
      const leaderToolSel = makeToolSelect({
        id: 'team-roster-tool-leader',
        value: plan.leader,
        ariaLabel: '领队工具',
        onchange: val => {
          plan.leader = val;
          leaderExplicit = true;
          plan.leaderCustomModel = false; plan.leaderModel = '';
          plan.leaderCustomEffort = false; plan.leaderEffort = '';
          refreshAllSections();
        }
      });
      const leaderSlot = el('div', { className: 'team-slot team-leader-slot' },
        el('div', { className: 'team-slot-head' },
          el('span', { className: 'dot ' + toneOf(plan.leader), textContent: SHORT[plan.leader] || 'AI' }),
          el('b', { textContent: '领队' })),
        el('div', { className: 'team-slot-fields single' }, makeField('工具', leaderToolSel)),
        slotBadgeSummary(plan.leader, lm, le));
      sections.push(kit.section('领队', kit.group(leaderSlot)));

      if (!plan.autoRoster) {
        const memberRows = plan.rosterMembers.map((slot, idx) => {
          const role = 'member-' + (idx + 1), label = '执行成员 ' + (idx + 1);
          const sm = effectiveSlotModel(slot), se = effectiveSlotEffort(slot, sm);
          const toolSel = makeToolSelect({
            id: 'team-roster-tool-' + role,
            value: slot.tool,
            ariaLabel: label + '工具',
            onchange: val => {
              slot.tool = val;
              slot.customModel = false; slot.model = '';
              slot.customEffort = false; slot.effort = '';
              refreshAllSections();
            }
          });
          const onRemove = plan.rosterMembers.length > 1 ? () => { plan.rosterMembers.splice(idx, 1); refreshAllSections(); } : null;
          return el('div', { className: 'team-slot' },
            el('div', { className: 'team-slot-head' },
              el('span', { className: 'dot ' + toneOf(slot.tool), textContent: SHORT[slot.tool] || 'AI' }),
              el('b', { textContent: label }),
              onRemove ? el('button', { type: 'button', id: 'team-roster-remove-' + role, className: 'team-slot-remove', 'aria-label': '移除' + label, textContent: '移除', onclick: onRemove }) : ''),
            el('div', { className: 'team-slot-fields single' }, makeField('工具', toolSel)),
            slotBadgeSummary(slot.tool, sm, se));
        });
        const memberNodes = [kit.group(...memberRows)];
        if (plan.rosterMembers.length < 3) {
          memberNodes.push(el('button', {
            type: 'button', id: 'team-roster-add', className: 'team-roster-add',
            textContent: '＋ 添加执行成员（' + plan.rosterMembers.length + ' / 3）',
            onclick: () => {
              if (plan.rosterMembers.length >= 3) return;
              const usedTools = new Set([plan.leader].concat(plan.rosterMembers.map(s => s.tool)));
              const nextTool = tools.find(t => !usedTools.has(t)) || tools[0];
              plan.rosterMembers.push({ tool: nextTool, model: '', effort: '', customModel: false, customEffort: false });
              selectedTool(nextTool);
              refreshAllSections();
            }
          }));
        }
        sections.push(kit.section('执行成员', memberNodes, '可重复使用同一工具，同账号共用额度'));
      }
      rosterBox.replaceChildren(...sections);
    }

    function buildMoreModelsSection() {
      const modelsOn = hasModels(), effortOn = hasEffort();
      if (!modelsOn && !(plan.mode === 'lead' && hasRoster())) return null;
      const nodes = modelsOn ? modelNoticeNodes(refreshAllSections) : [];
      if (plan.mode === 'lead' && hasRoster()) {
        const slots = [];
        const lm = effectiveLeaderModel(), le = effectiveLeaderEffort(lm);
        const leaderEfforts = effortListFor(plan.leader, lm);
        const leaderEffortSelectable = effortOn && (leaderEfforts.length > 0 || (!!le && !modelCatalog));
        const leaderModelSel = makeModelSelect({
          id: 'team-roster-model-leader', tool: plan.leader, value: modelsOn ? lm : '',
          className: 'team-slot-select', ariaLabel: '领队模型', disabled: !modelsOn,
          onchange: val => {
            plan.leaderCustomModel = true; plan.leaderModel = val;
            if (plan.leaderCustomEffort) plan.leaderEffort = reconcileEffort(plan.leader, val, plan.leaderEffort);
            refreshAllSections();
          }
        });
        const leaderEffortSel = makeEffortSelect({
          id: 'team-roster-effort-leader', tool: plan.leader, model: lm, value: leaderEffortSelectable ? le : '',
          className: 'team-slot-select', ariaLabel: '领队思考深度', disabled: !leaderEffortSelectable,
          onchange: val => { plan.leaderCustomEffort = true; plan.leaderEffort = val; refreshAllSections(); }
        });
        slots.push(el('div', { className: 'team-slot' },
          el('div', { className: 'team-slot-head' },
            el('span', { className: 'dot ' + toneOf(plan.leader), textContent: SHORT[plan.leader] || 'AI' }),
            el('b', { textContent: '领队 · ' + (TOOLS[plan.leader] || plan.leader) })),
          el('div', { className: 'team-slot-fields' },
            makeField('模型', leaderModelSel),
            makeField('思考深度', leaderEffortSel))));

        if (!plan.autoRoster) {
          plan.rosterMembers.forEach((slot, idx) => {
            const role = 'member-' + (idx + 1), label = '执行成员 ' + (idx + 1);
            const sm = effectiveSlotModel(slot), se = effectiveSlotEffort(slot, sm);
            const efforts = effortListFor(slot.tool, sm);
            const effortSelectable = effortOn && (efforts.length > 0 || (!!se && !modelCatalog));
            const modelSel = makeModelSelect({
              id: 'team-roster-model-' + role, tool: slot.tool, value: modelsOn ? sm : '',
              className: 'team-slot-select', ariaLabel: label + '模型', disabled: !modelsOn,
              onchange: val => {
                slot.customModel = true; slot.model = val;
                if (slot.customEffort) slot.effort = reconcileEffort(slot.tool, val, slot.effort);
                refreshAllSections();
              }
            });
            const effortSel = makeEffortSelect({
              id: 'team-roster-effort-' + role, tool: slot.tool, model: sm, value: effortSelectable ? se : '',
              className: 'team-slot-select', ariaLabel: label + '思考深度', disabled: !effortSelectable,
              onchange: val => { slot.customEffort = true; slot.effort = val; refreshAllSections(); }
            });
            slots.push(el('div', { className: 'team-slot' },
              el('div', { className: 'team-slot-head' },
                el('span', { className: 'dot ' + toneOf(slot.tool), textContent: SHORT[slot.tool] || 'AI' }),
                el('b', { textContent: label + ' · ' + (TOOLS[slot.tool] || slot.tool) })),
              el('div', { className: 'team-slot-fields' },
                makeField('模型', modelSel),
                makeField('思考深度', effortSel))));
          });
        }
        nodes.push(kit.group(...slots));
        const note = !modelsOn
          ? '当前电脑端或中转版本较旧，不支持设置模型和思考深度，将使用工具默认'
          : !effortOn
          ? '当前电脑端或中转版本较旧，不支持设置思考深度，将使用工具默认（更新后可调整）'
          : '仅覆盖本次任务的模型与思考深度；不改动设置中的长期默认值';
        return kit.section('本次模型与思考深度', nodes, note);
      }

      if (!modelsOn) return null;
      const roles = activeRoleRows();
      const seenTools = new Set();
      const rows = [];
      roles.forEach(({ role, tool }) => {
        if (!tool || seenTools.has(tool)) return;
        seenTools.add(tool);
        const chosen = effectiveToolModel(tool);
        const chosenEffort = effectiveToolEffort(tool, chosen);
        const efforts = effortListFor(tool, chosen);
        const effortSelectable = effortOn && (efforts.length > 0 || (!!chosenEffort && !modelCatalog));
        const modelSel = makeModelSelect({
          id: 'team-model-' + tool, tool, value: chosen,
          className: 'team-slot-select',
          ariaLabel: role + '（' + (TOOLS[tool] || tool) + '）模型',
          onchange: val => {
            plan.modelOverrides[tool] = val;
            if (Object.prototype.hasOwnProperty.call(plan.effortOverrides, tool)) {
              plan.effortOverrides[tool] = reconcileEffort(tool, val, plan.effortOverrides[tool]);
            }
            refreshAllSections();
          }
        });
        const fields = [makeField('模型', modelSel)];
        if (effortOn) {
          fields.push(makeField('思考深度', makeEffortSelect({
            id: 'team-effort-' + tool, tool, model: chosen, value: effortSelectable ? chosenEffort : '',
            className: 'team-slot-select',
            ariaLabel: role + '（' + (TOOLS[tool] || tool) + '）思考深度',
            disabled: !effortSelectable,
            onchange: val => { plan.effortOverrides[tool] = val; refreshAllSections(); }
          })));
        }
        rows.push(el('div', { className: 'team-slot' },
          el('div', { className: 'team-slot-head' },
            el('span', { className: 'dot ' + toneOf(tool), textContent: SHORT[tool] || 'AI' }),
            el('b', { textContent: role + ' · ' + (TOOLS[tool] || tool) })),
          el('div', { className: 'team-model-row-controls' + (fields.length === 1 ? ' single' : '') }, ...fields)));
      });
      if (rows.length) nodes.push(kit.group(...rows));
      const note = !effortOn
        ? '仅覆盖本次任务的模型；更新电脑端与中转后支持调整思考深度'
        : '仅覆盖本次任务的模型与思考深度；不改动设置中的长期默认值';
      return kit.section('本次模型与思考深度', nodes, note);
    }

    function renderMore() {
      if (!moreHost) return;
      const overridden = hasOneShotOverride();
      const toggleBtn = el('button', {
        type: 'button', id: 'team-more-toggle', className: 'team-more-toggle',
        ariaExpanded: String(!!plan.moreOpen),
        onclick: () => { plan.moreOpen = !plan.moreOpen; renderMore(); }
      },
        el('span', { className: 'team-more-copy' },
          el('b', { textContent: '更多（更改本次模型与偏好）' }),
          el('small', { textContent: moreSummaryLine() })),
        overridden ? el('span', { className: 'team-more-pill', textContent: '本次已改' }) : '',
        el('span', { className: 'team-more-chev', ariaHidden: 'true', textContent: '▾' }));

      const panelChildren = [];
      const modelsSection = buildMoreModelsSection();
      if (modelsSection) panelChildren.push(modelsSection);
      if (hasModels()) {
        panelChildren.push(el('div', { className: 'team-more-links' },
          el('small', { textContent: '想长期修改默认模型或思考深度？' }),
          el('button', {
            type: 'button', id: 'team-defaults-link', className: 'team-more-link',
            textContent: '前往设置',
            onclick: () => { if (beginSheet) beginSheet.close(null, true); location.href = 'computer/#part-team-defaults'; }
          })));
      }
      if (['lead', 'review'].includes(plan.mode) && hasV2() && !(plan.mode === 'lead' && hasRoster() && plan.autoRoster)) {
        const discussToggle = kit.toggle(plan.discuss, on => { plan.discuss = on; }, '先议后写');
        discussToggle.id = 'team-discuss';
        panelChildren.push(kit.group(kit.row({ icon: 'chat', tint: 'agy', label: '先讨论再动手', detail: '先由各 AI 只读分析方案并汇总共识，再开始改代码', end: discussToggle })));
      }
      const rules = kit.area({ id: 'team-rules', value: plan.rules, placeholder: '选填：写下成员分工和审查要求', max: 1000, rows: 2, label: '分工偏好' }, value => { plan.rules = value; });
      panelChildren.push(kit.section('分工偏好（选填）', rules));

      const panel = el('div', { id: 'team-more-panel', className: 'team-more-panel', hidden: !plan.moreOpen }, ...panelChildren);
      moreHost.replaceChildren(el('div', { className: 'team-more-card' }, toggleBtn, panel));
    }

    if (hasModels()) {
      loadModels(true).then(() => { if (beginSheet && !beginSheet.gone) { syncCatalogDefaults(); refreshAllSections(); } });
    }
    const advanced = { title: '更多选项', build(p) {
      const modeHint = plan.mode === 'review' ? '一个写，另一个只读审查；审查意见交回去改，直到通过'
        : plan.mode === 'panel' ? '同一要求发给多位 AI 独立审查。主笔汇总意见，按授权修改后自动复审。'
        : plan.mode === 'lead' ? '领队把工作交给合适的 AI，每做完一份就接着推进，最后由它检查收尾'
        : '2–3 个 AI 在独立 Git worktree 副本中并行完成，互不干扰，做完后并排对比改动、任选一个合并';
      const modeKeys = hasV2() && tools.length >= 2 ? Object.keys(MODES).filter(k => k !== 'panel' || page.has('teams-panel')) : tools.length >= 2 ? ['review', 'lead'] : ['lead'];
      p.body.append(kit.section('方式', kit.seg(modeKeys.map(key => [key, MODES[key]]), plan.mode, value => {
        plan.mode = value;
        p.refresh();
      }, { label: '方式', full: true }), modeHint));
      const goal = kit.area({ id: 'team-goal', value: plan.goal, placeholder: plan.mode === 'panel' ? '写明文件和要求，例如核对论文与审稿回复，修正明确错误，结论变更先问我' : '要完成什么', max: 4000, rows: 4, label: '目标' }, value => { plan.goal = value; drawWhere(); });
      p.body.append(kit.section('目标', goal));
      const several = plan.mode === 'lead' && manyProjects();
      let drawWhere = () => {};
      if (mayAuto()) {
        const said = () => { const dirs = dirsNow(); return !dirs.length ? autoLabel(plan.goal) : dirs.length > 1 ? dirs.length + ' 个项目' : dirs[0]; };
        const row = kit.row({ icon: 'folder', tint: 'file', id: 'team-projects', label: '项目', value: said(),
          go: () => p.sheet.push(projectsPage({ value: dirsNow(), multi: several, auto: true, changed: dirs => { plan.dirs = dirs; } })) });
        drawWhere = () => { row.querySelector('.rs-value').textContent = said(); };
        p.body.append(kit.group(row));
      } else {
        const where = kit.chips(projects.map(name => [name, name]), { chosen: several ? dirsNow() : dirsNow()[0] || '', multi: several, label: '项目' }, value => {
          if (several && value.length > MOST_PROJECTS) { where.pick(plan.dirs); return toast('最多选 ' + MOST_PROJECTS + ' 个项目'); }
          plan.dirs = several ? value : [value];
        });
        p.body.append(kit.section(several ? '项目（可多选）' : '项目', where));
      }
      if (hasAutonomy(plan.mode)) p.body.append(autonomyField(plan));
      const named = namedTools(tools);
      if (plan.mode === 'panel') {
        rosterBox = null;
        p.body.append(kit.section('主笔', kit.chips(named, { chosen: plan.writer, label: '主笔' }, value => { plan.writer = value; selectedTool(value); renderMore(); })));
        p.body.append(kit.section('独立审查', kit.chips(named, { chosen: plan.reviewers, multi: true, label: '会审成员' }, value => { value.filter(t => !plan.reviewers.includes(t)).forEach(selectedTool); plan.reviewers = value; renderMore(); }), '选 2 至 3 个工具。与主笔用同一工具时，另开只读对话。'));
      } else if (plan.mode === 'review') {
        rosterBox = null;
        p.body.append(kit.section('写', kit.chips(named, { chosen: plan.writer, label: '写的 AI' }, value => {
          plan.writer = value; selectedTool(value);
          if (plan.reviewer === value && tools.length > 1) { plan.reviewer = automatic.find(t => t !== value) || ''; p.refresh(); return; }
          renderMore();
        })));
        p.body.append(kit.section('审查', kit.chips(named, { chosen: plan.reviewer, label: '审查的 AI' }, value => { plan.reviewer = value; selectedTool(value); renderMore(); }), '审查的 AI 以只读方式运行'));
      } else if (plan.mode === 'lead') {
        if (hasRoster()) {
          p.body.append(kit.section('组队方式', kit.seg([['auto', '自动组队'], ['manual', '指定成员']], plan.autoRoster ? 'auto' : 'manual', value => {
            plan.autoRoster = value === 'auto';
            p.refresh();
          }, { label: '组队方式', full: true })));
          rosterBox = el('div', { className: 'team-roster-host' });
          p.body.append(rosterBox);
          renderRoster();
        } else {
          rosterBox = null;
          p.body.append(kit.section('领队', kit.chips(named, { chosen: plan.leader, label: '领队' }, value => { plan.leader = value; leaderExplicit = true; selectedTool(value); plan.members = plan.members.filter(t => t !== value); p.refresh(); })));
          p.body.append(kit.section('执行成员', kit.chips(named.filter(([tool]) => tool !== plan.leader), { chosen: plan.members, multi: true, label: '执行成员' }, value => { value.filter(t => !plan.members.includes(t)).forEach(selectedTool); plan.members = value; renderMore(); }), '领队按任务和剩余额度按需派工，避免多人改同一批文件'));
        }
      } else {
        rosterBox = null;
        p.body.append(kit.section('参与比稿的 AI', kit.chips(named, { chosen: plan.compareTools, multi: true, label: '比稿 AI' }, value => { value.filter(t => !plan.compareTools.includes(t)).forEach(selectedTool); plan.compareTools = value; renderMore(); }), '至少选 2 个不同 AI；要求项目目录是已有提交的 Git 仓库'));
      }
      if (plan.mode === 'review' || plan.mode === 'panel') {
        p.body.append(kit.section('最多几轮', kit.seg(ROUNDS.map(n => [n, n + ' 轮']), plan.rounds, value => { plan.rounds = value; }, { label: '轮数', full: true })));
      }
      moreHost = el('div', { className: 'team-more-host' });
      p.body.append(moreHost);
      renderMore();

      const go = kit.go('开始', async () => {
        if (!plan.goal.trim()) { goal.box.focus(); throw new Error('请写下要完成什么'); }
        const dirs = dirsNow();
        if (!dirs.length && !mayAuto()) throw new Error('请选择项目');
        if (dirs.some(dir => !(page.data.device.workspaces || []).includes(dir))) throw new Error('原项目已不可用，请重新选择项目');
        if (activeRoleRows().some(row => !row.tool)) throw new Error('请选择 AI 工具');
        const trimmedRules = plan.rules.trim();
        keepRules(trimmedRules);
        let item;
        if (plan.mode === 'lead' && hasRoster()) {
          const leaderModel = effectiveLeaderModel();
          const leaderEffort = effectiveLeaderEffort(leaderModel);
          const leaderEntry = { role: 'leader', tool: plan.leader, model: leaderModel };
          if (leaderEffort) leaderEntry.effort = leaderEffort;
          const roster = [leaderEntry];
          if (!plan.autoRoster) {
            if (!plan.rosterMembers.length) throw new Error('请至少保留一个执行成员，或改用自动组队');
            plan.rosterMembers.slice(0, 3).forEach((slot, idx) => {
              const sm = effectiveSlotModel(slot);
              const se = effectiveSlotEffort(slot, sm);
              const entry = { role: 'member-' + (idx + 1), tool: slot.tool, model: sm };
              if (se) entry.effort = se;
              roster.push(entry);
            });
          }
          if (leaderExplicit) keepLeader({ tool: plan.leader, autoRoster: plan.autoRoster });
          item = { id: plan.id, mode: 'lead', ...projectFields(dirs), goal: plan.goal.trim(), tools: roster.map(r => r.tool), roster };
          if (plan.autoRoster) item.auto_roster = true;
          if (plan.discuss && !plan.autoRoster) item.discuss = true;
        } else {
          const chosen = plan.mode === 'review' ? [plan.writer, plan.reviewer]
            : plan.mode === 'panel' ? [plan.writer, ...plan.reviewers]
            : plan.mode === 'lead' ? [plan.leader].concat(plan.members)
            : plan.compareTools.slice(0, 3);
          if (plan.mode === 'lead' && chosen.length < 2) throw new Error('请至少选一个执行成员');
          if (plan.mode === 'panel' && (chosen.length < 3 || chosen.length > 4)) throw new Error('请选择 2 至 3 个审查工具');
          if (plan.mode === 'compare' && chosen.length < 2) throw new Error('并行比稿请至少选 2 个 AI');
          item = { id: plan.id, mode: plan.mode, ...projectFields(dirs), goal: plan.goal.trim(), tools: chosen };
          if (plan.mode === 'review' || plan.mode === 'panel') item.rounds = plan.rounds;
          if (hasModels()) {
            const chosenModels = {};
            const chosenEfforts = {};
            [...new Set(chosen)].forEach(tool => {
              const val = effectiveToolModel(tool);
              if (val) chosenModels[tool] = val;
              if (hasEffort()) {
                const eff = effectiveToolEffort(tool, val);
                if (eff) chosenEfforts[tool] = eff;
              }
            });
            if (Object.keys(chosenModels).length) item.models = chosenModels;
            if (Object.keys(chosenEfforts).length) item.efforts = chosenEfforts;
          }
          if (plan.discuss && ['review', 'lead'].includes(plan.mode)) item.discuss = true;
        }
        if (hasAutonomy(plan.mode)) item.autonomy = plan.autonomy;
        if (trimmedRules) item.rules = trimmedRules;
        if (seed.context) item.context = seed.context;
        const finish = async separate => {
          const made = await startTeam(item, separate || !!seed.context);
          if (made.duplicate) {
            const target = made.duplicate, receipt = newId();
            p.sheet.push({ title: '新任务', build(q) {
              q.body.append(kit.summary('好像在说「' + target.title + '」'));
              const follow = kit.go('补充到原任务', async () => { await supplement(target, item.goal, receipt); q.sheet.close('sent'); });
              const create = kit.go('仍然新建', () => finish(true));
              q.foot.append(...follow.nodes, ...create.nodes);
            } });
            return;
          }
          p.sheet.close('started'); toast('已开始');
          await reloadTeams(); page.refresh();
          if (made.team) show(made.team);
        };
        await finish(false);
      }, { busy: '正在开始…', id: 'team-start' });
      p.foot.append(...go.nodes);
    } };
    beginSheet = window.RemoteSheet.open(advanced);
    return beginSheet;
  }

  // ---- one: full-screen collaboration detail (stage & member status first, scrollable activity log, preserved reading position)
  function show(known) {
    let confirmDiscard = false, sending = false, busyAct = false, actionBar = null;
    let pictures = [];        // the pictures picked for the next message; they stay while the menu is open
    let currentTeam = (teams || []).find(t => t.id === known.id) || known;
    let draftText = '', targetRole = '', activeCandidate = (currentTeam.tools && currentTeam.tools[0]) || '';
    const expanded = new Set();
    let streamBox = null, overviewBox = null, compareBox = null, activityBox = null, activityHead = null, streamList = null, jumpBtn = null;
    let footBox = null, bodyScroll = null, activeSheet = null, activePage = null, lastKey = '', lastLogCount = (currentTeam.log || []).length, lastLogTail = '', unreadLogs = 0;
    let removed = false;

    function closeRemoved(notify) {
      if (removed) return;
      removed = true;
      forgetTeam(known.id);
      if (page.closeReader) page.closeReader();
      if (activeSheet && !activeSheet.gone) activeSheet.close('removed');
      if (notify) toast('协作任务已删除');
      page.refresh();
    }

    function inspectMember(team, role, terminals) {
      const task = taskOf(team, role), tid = terminalOf(team, role);
      const t = tid ? terminals.find(one => one.id === tid) : null;
      const liveTerm = t && page.running(t) ? t : null;
      const ms = sessionOf(team, role);
      const tool = toolOf(team, role);
      const sessionRef = (ms && ms.id) ? { id: ms.id, tool: ms.tool || tool }
        : (t && t.session ? { id: t.session, tool: t.tool || tool } : null);
      const isRunning = team.state === 'running';
      const isPaused = team.state === 'paused';
      const isEnded = team.state === 'done' || team.state === 'stopped' || team.state === 'failed';
      const awaited = (team.awaited || []).includes(role);
      const active = task ? task.state === 'running' : isRunning && awaited;
      const waitingResume = isPaused && awaited;
      const asking = !!liveTerm && (page.phaseOf(liveTerm) === 'confirm' || !!liveTerm.ask) || !!task && task.state === 'waiting';
      const askText = task && task.question ? task.question : liveTerm ? (liveTerm.ask || (liveTerm.asks || []).join('\n') || (asking ? '需要你确认后才能继续' : '')) : '';
      const rawFailed = !task && !!(team.failed && (team.failed[role] || (team.mode !== 'panel' && team.failed[tool])));
      const failed = rawFailed && !active;
      const canOpen = !!liveTerm || !!sessionRef || !!t;
      const route = liveTerm ? 'live' : sessionRef ? 'history' : t ? 'terminal' : 'none';
      let statusText = '待开始', statusTone = 'idle';
      if (asking) { statusText = '等你确认'; statusTone = 'ask'; }
      else if (task) [statusText, statusTone] = TASK_STATES[task.state] || TASK_STATES.cancelled;
      else if (active) {
        statusText = team.phase === 'discuss' ? '讨论中' : '进行中';
        statusTone = 'busy';
      }
      else if (failed) { statusText = '已中断'; statusTone = 'fail'; }
      else if (waitingResume) { statusText = '待继续'; statusTone = 'pause'; }
      else if (liveTerm) { statusText = '当前对话'; statusTone = 'live'; }
      else if (sessionRef) { statusText = '查看历史'; statusTone = 'hist'; }
      else if (t) { statusText = '已结束'; statusTone = 'hist'; }
      else if (isEnded) { statusText = '未参与'; statusTone = 'idle'; }
      const said = task ? task.close_error || task.note || task.error || task.said || '' : '';
      return { role, task, said, tid, t, liveTerm, ms, sessionRef, tool, active, waitingResume, asking, askText, failed, canOpen, route, statusText, statusTone };
    }

    const terminalSig = t => {
      const terminals = (page.data && page.data.terminals) || [];
      return memberRolesOf(t).map(role => {
        const tid = terminalOf(t, role);
        const term = tid ? terminals.find(one => one.id === tid) : null;
        return term ? [role, term.id, term.state, term.phase || '', term.status || '', term.form || '', term.session || '', term.ask || '', (term.asks || []).length] : [role, tid, ''];
      });
    };
    const logSigOf = t => {
      const log = (t && t.log) || [];
      const first = log[0], tail = log[log.length - 1];
      return [log.length, first ? first.at : 0, tail ? tail.at : 0, tail ? tail.who : '', tail ? (tail.text || '').length : 0];
    };
    const keyOf = t => JSON.stringify([
      t.title, t.status, t.retry_at, t.former, t.archived, t.state, t.phase, t.tasks || null, questions(t), page.has('teams-answer'), hasAutonomy(t.mode), t.autonomy,
      t.round, t.rounds, t.note, t.picked, t.tools,
      t.models || null, t.efforts || null, t.roster || null, !!t.auto_roster,
      t.awaited, t.members, t.member_sessions || null, t.failed, t.confirm || null,
      t._loading || false, t._error || '',
      logSigOf(t),
      terminalSig(t),
      page.usable(), !!modelCatalog, modelError,
      (t.candidates || []).map(c => [c.tool, c.stat, c.ready, (c.diff || '').length])
    ]);

    function updateTeamLocal(updated) {
      if (!updated) return;
      currentTeam = updated;
      if (Array.isArray(teams)) {
        const idx = teams.findIndex(t => t.id === updated.id);
        if (idx >= 0) teams[idx] = updated; else teams.unshift(updated);
      }
    }

    async function hydrate() {
      if (!page.usable() || !page.has('teams')) return;
      const fresh = await load();
      if (!activeSheet || activeSheet.gone) return;
      const latest = (teams || []).find(t => t.id === known.id);
      if (latest) {
        const wasLoading = !!currentTeam._loading;
        currentTeam = latest;
        lastKey = keyOf(latest);
        const atTop = !bodyScroll || bodyScroll.scrollTop <= 16;
        renderStream(wasLoading && atTop ? 'top' : 'preserve');
        renderFoot();
      } else if (currentTeam._loading) {
        currentTeam = Object.assign({}, currentTeam, { _loading: false, _error: fresh ? '这个 任务已不存在' : failure || '没有读到 任务，请重试' });
        lastKey = keyOf(currentTeam);
        renderStream('preserve');
        renderFoot();
      } else if (fresh) {
        closeRemoved(true);
      }
    }

    function openMember(info) {
      if (!info || !info.canOpen) return;
      if (info.liveTerm) {
        page.open(info.liveTerm.id, info.liveTerm.form || 'terminal', { team: currentTeam.id });
        return;
      }
      if (info.sessionRef && info.sessionRef.id) {
        if (!page.usable()) { toast('电脑离线，暂时无法查看历史对话'); return; }
        if (page.has('peek')) {
          const found = ((page.data && page.data.sessions) || []).find(s => s.id === info.sessionRef.id && (!info.sessionRef.tool || s.tool === info.sessionRef.tool));
          const target = found || { id: info.sessionRef.id, tool: info.sessionRef.tool || info.tool, dir: currentTeam.dir || '', title: roleName(currentTeam, info.role), live: false, updated: Date.now() };
          page.takeOver(target, { team: currentTeam.id });
          return;
        }
        if (info.t) {
          page.open(info.t.id, info.t.form || 'terminal', { team: currentTeam.id });
          return;
        }
        toast('当前电脑端版本不支持查看历史对话');
        return;
      }
      if (info.t) {
        page.open(info.t.id, info.t.form || 'terminal', { team: currentTeam.id });
      }
    }

    function badgeInfo(team, pendingAsks) {
      const status = statusOf(team, pendingAsks.length);
      return [RemoteWork.label(status, team), { waiting: 'confirm', failed: 'confirm', done: 'good' }[status] || 'busy'];
    }

    const canContinue = team => hasV2() && team.state !== 'failed' && !(team.mode === 'compare' && team.state === 'done');
    function acceptance(team) {
      const result = (team.log || []).slice().reverse().find(step =>
        ['leader', '结果', '验收'].includes(step.who) && step.text?.trim() && !/^(开始|收到)：/.test(step.text));
      const revise = () => {
        const input = footBox.querySelector('#team-say-input');
        const prompt = '请按以下意见修改并重新验收：';
        if (!input) {
          // Merged comparisons have no worktrees to continue in. Older computers lack team_say.
          activeSheet.close();
          begin({ goal: prompt + '\n原任务：' + team.goal, dirs: projectsOf(team), auto_dir: team.auto_dir, autonomy: team.autonomy });
          return;
        }
        if (!input.value.trim()) {
          input.value = prompt;
          input.dispatchEvent(new Event('input', { bubbles: true }));
        }
        input.focus();
        input.setSelectionRange(input.value.length, input.value.length);
      };
      return el('section', { className: 'team-acceptance', ariaLabel: '验收操作' },
        el('b', { textContent: '验收操作' }),
        el('p', { textContent: result?.text || team.note || '任务已完成，请核对活动记录。' }),
        el('div', null,
          el('button', { type: 'button', textContent: page.has('teams-status') && !team.archived ? '通过并归档' : '返回', onclick: async e => {
            const button = e.currentTarget;
            if (page.has('teams-status') && !team.archived) {
              button.disabled = true;
              try { await work('team_archive', { team: team.id, on: true }); await reloadTeams(); await page.refresh(); }
              catch (error) { button.disabled = false; return toast(error.message); }
            }
            activeSheet.close();
          } }),
          el('button', { type: 'button', textContent: canContinue(team) ? '打回修改' : '新建任务修改', onclick: revise })));
    }

    function buildStageSteps(team) {
      const renderTrack = (roundTag, stages, ariaLabel) => {
        const list = el('ol', { className: 'team-pipeline' }, ...stages.map(([label, state], idx) =>
          el('li', { className: 'team-stage' + (state ? ' ' + state : '') },
            el('span', state === 'pause'
              ? { className: 'stage-node', ariaHidden: 'true', html: STAGE_PAUSE_ICON }
              : { className: 'stage-node', ariaHidden: 'true', textContent: state === 'done' ? '✓' : state === 'fail' ? '!' : String(idx + 1) }),
            el('span', { className: 'stage-label team-step' + (state ? ' ' + state : ''), textContent: label }))
        ));
        return el('div', { className: 'team-round-steps', id: 'team-round-steps', ariaLabel },
          el('div', { className: 'team-round-meta' }, el('span', { className: 'team-round-tag', textContent: roundTag })),
          list);
      };
      const round = team.round || 1, rounds = roundsOf(team);
      const awaited = team.awaited || [];
      if (team.mode === 'panel') {
        const reviewing = ['inspect', 'brief'].includes(team.phase);
        const active = team.state === 'running' ? 'active' : team.state === 'paused' ? 'pause' : '';
        const count = team.tools.length - 1;
        return renderTrack('第 ' + round + ' / ' + rounds + ' 轮', [
          [team.phase === 'inspect' ? `独立审查 ${count - awaited.length}/${count}` : '独立审查', reviewing ? active : 'done'],
          [team.phase === 'decision' ? '等你决定' : '主笔汇总', reviewing ? '' : team.state === 'done' ? 'done' : active]
        ], '会审进度');
      }
      if (team.mode === 'review') {
        const hasDiscuss = !!team.discuss || team.phase === 'discuss';
        let discussState = '', writeState = '', reviewState = '', passState = '';
        if (team.state === 'done') {
          discussState = writeState = reviewState = passState = 'done';
        } else if (team.phase === 'discuss') {
          discussState = team.state === 'running' ? 'active' : 'pause';
        } else if (awaited.includes('reviewer')) {
          discussState = writeState = 'done';
          reviewState = team.state === 'running' ? 'active' : team.state === 'paused' ? 'pause' : '';
        } else if (team.state === 'running') {
          discussState = 'done'; writeState = 'active';
        } else if (team.state === 'paused') {
          discussState = 'done'; writeState = 'pause';
        }
        const stages = [];
        if (hasDiscuss) stages.push([phaseLabel('discuss'), discussState]);
        stages.push(['写手实现', writeState], ['只读审查', reviewState], ['审查通过', passState]);
        return renderTrack('第 ' + round + ' / ' + rounds + ' 轮', stages, '本轮进度');
      }
      if (team.mode === 'compare') {
        const runState = team.state === 'running' ? 'active' : team.state === 'failed' ? 'fail' : 'done';
        const pickState = team.state === 'choose' ? 'active' : team.state === 'done' ? 'done' : '';
        const endState = team.state === 'done' ? 'done' : '';
        return renderTrack('并行比稿', [
          ['独立实现', runState],
          ['对比选稿', pickState],
          [team.picked ? '已采纳' : '已结束', endState]
        ], '比稿进度');
      }
      return null;
    }

    function updateJump() {
      if (!jumpBtn || !bodyScroll) return;
      const distBottom = bodyScroll.scrollHeight - bodyScroll.scrollTop - bodyScroll.clientHeight;
      if (distBottom < 48) unreadLogs = 0;
      const showNew = unreadLogs > 0 && distBottom >= 48;
      jumpBtn.hidden = !showNew;
      if (showNew) jumpBtn.textContent = unreadLogs > 1 ? unreadLogs + ' 条新记录' : '有新记录';
    }

    function scrollToLatest(smooth) {
      if (!bodyScroll) return;
      unreadLogs = 0;
      updateJump();
      const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      bodyScroll.scrollTo({ top: bodyScroll.scrollHeight, behavior: smooth && !reduce ? 'smooth' : 'auto' });
    }

    function renderStream(scrollMode) {
      if (!streamBox || !overviewBox || !compareBox || !activityBox || !activityHead || !streamList) return;
      const mode = scrollMode === true ? 'bottom' : scrollMode === false || !scrollMode ? 'preserve' : scrollMode;
      const team = currentTeam;
      const terminals = (page.data && page.data.terminals) || [];

      // Capture reading position anchor before any DOM mutation so polling never jolts the reader.
      const prevScrollTop = bodyScroll ? bodyScroll.scrollTop : 0;
      const scrolledDown = prevScrollTop > 16;
      const distFromBottom = bodyScroll ? bodyScroll.scrollHeight - prevScrollTop - bodyScroll.clientHeight : 0;
      const wasAtBottom = scrolledDown && distFromBottom < 52;
      let anchorKey = '', anchorEl = null, anchorOffset = 0;
      if (mode === 'preserve' && scrolledDown && !wasAtBottom && bodyScroll) {
        const viewTop = bodyScroll.getBoundingClientRect().top;
        for (const node of streamList.children) {
          const rect = node.getBoundingClientRect();
          if (rect.bottom > viewTop + 8) {
            anchorKey = node.dataset.msgKey || '';
            anchorOffset = rect.top - viewTop;
            break;
          }
        }
        if (!anchorKey && !activityBox.hidden) {
          anchorEl = activityBox;
          anchorOffset = activityBox.getBoundingClientRect().top - viewTop;
        }
      }

      const memberKeys = memberRolesOf(team);
      const memberInfos = memberKeys.map(role => inspectMember(team, role, terminals));
      const waiting = questions(team);
      const pendingAsks = memberInfos.filter(info => info.asking && info.task?.state !== 'waiting' && !waiting.some(task => task.task_id === info.role));
      for (const task of waiting) {
        const info = memberInfos.find(m => m.role === task.task_id);
        pendingAsks.push({ ...info, role: task.task_id, task, askText: task.question || info?.askText });
      }
      // Each fact is said once: the state in the header's badge, the round and phase on the stage track, who works
      // on it beside the goal (without repeating the status dot), each member with its model on its card.
      const badge = badgeInfo(team, pendingAsks);
      if (activePage && activePage.setHeader) {
        activePage.setHeader({ title: titleOf(team), subtitle: '', badge: badge[0], tone: badge[1] });
      }
      const canResume = team.state === 'paused' && team.phase !== 'decision';
      const action = (id, textContent, onclick, disabled = false) => el('button', { type: 'button', id, textContent, onclick, disabled });
      const focus = () => footBox.querySelector('#team-say-input')?.focus();
      actionBar.replaceChildren(action('team-add', '补充', focus, !canContinue(team)),
        action('team-swap', '换 AI', () => activeSheet.push(swapPage()), !canSwap(team)),
        team.state === 'running' ? action('team-stop', '停止', () => act('team_stop', { state: 'stopped' }, '已停止')) :
          action('team-resume', '继续', canResume ? resume : focus, !canResume && !canContinue(team)),
        action('team-menu', '更多', () => activeSheet.push(menuPage())));
      const overviewParts = [];
      const identity = el('details', { className: 'team-goal', open: !!overviewBox.querySelector('.team-goal[open]') },
        el('summary', { textContent: [projectLine(team), who(team), '完整目标'].filter(Boolean).join(' · ') }),
        el('p', { textContent: team.goal }));
      if (hasAutonomy(team.mode)) identity.append(el('span', { className: 'chip team-autonomy', textContent: autonomy[team.autonomy] || autonomy.auto }));
      const heroParts = [identity];
      if (projectsOf(team).length > 1) heroParts.push(projectTags(projectsOf(team), MOST_PROJECTS));
      if (team.state === 'done') heroParts.push(acceptance(team));
      const stageBar = buildStageSteps(team);
      if (stageBar) heroParts.push(stageBar);
      if (team.state !== 'paused' && team.state !== 'done' && team.note) {
        heroParts.push(kit.summary(team.note, team.state === 'failed' ? 'bad' : '', 'clock'));
      }
      overviewParts.push(el('section', { className: 'team-hero', ariaLabel: '阶段与任务概览' }, ...heroParts));

      if (team.state === 'paused' && team.phase === 'decision' && team.mode === 'lead') {
        overviewParts.push(el('div', { id: 'team-decision', className: 'team-ask-banner', role: 'alert' },
          el('div', { className: 'copy' }, el('b', { textContent: '等我拍板' }),
            el('p', { textContent: RemoteWork.asked(outcome(team)) || team.note || '' })),
          approvals(team)));
      } else if (team.state === 'paused') {
        overviewParts.push(el('div', { id: 'team-pause-reason', className: 'team-pause-banner', role: 'status' },
          el('b', { textContent: team.retry_at ? new Date(team.retry_at * 1000).toTimeString().slice(0, 5) + ' 自动继续' : '暂停' }),
          el('p', { textContent: team.note || '' })));
      }

      if (pendingAsks.length) {
        pendingAsks.slice().reverse().forEach(info => {
          overviewParts.unshift(el('div', { className: 'team-ask-banner', role: 'alert' },
            el('div', { className: 'copy' },
              el('b', { textContent: (info.task ? taskTitle(info.task) : roleName(team, info.role)) + ' · 等我拍板' }),
              el('small', { textContent: info.askText })),
            el('button', { type: 'button', className: 'go', disabled: !info.canOpen, onclick: () => openMember(info) }, '去处理'),
            answers(team, info.task)));
        });
      }

      const roster = rosterOf(team);
      const showModels = hasModels() || !!(team.models && Object.keys(team.models).length) || roster.some(r => r.model);
      const showEfforts = hasEffort() || !!(team.efforts && Object.keys(team.efforts).length) || roster.some(r => r.effort);
      if (memberInfos.length) {
        const liveCount = memberInfos.filter(m => m.liveTerm).length;
        const histCount = memberInfos.filter(m => !m.liveTerm && m.canOpen).length;
        const memberHint = liveCount && histCount ? liveCount + ' 个对话中 · ' + histCount + ' 个可查历史'
          : liveCount ? liveCount + ' 个进行中对话 · 点击查看'
          : histCount ? histCount + ' 个历史对话可查看'
          : '等待成员开始';
        const given = tasksOf(team), going = given.filter(taskOpen).length, ended = given.filter(t => t.state === 'completed').length;
        const workHint = [going ? going + ' 项在做' : '', ended ? ended + ' 项已完成' : ''].filter(Boolean).join(' · ');
        const chips = memberInfos.map(info => {
          const modelId = modelOf(team, info.role);
          const effortId = effortOf(team, info.role);
          const showRoleEffort = !!effortId || (info.role === 'leader' && team.mode === 'lead' && showEfforts);
          const tags = [];
          // which project a piece is in, where the whole work is in more than the one
          if (info.task?.dir && (projectsOf(team).length > 1 || info.task.dir !== team.dir)) tags.push(projectTags([info.task.dir]));
          if (info.task) tags.push(el('span', { textContent: TOOLS[info.tool] || info.tool }));
          if (showModels) tags.push(el('span', { className: 'model', textContent: modelLabel(info.tool, modelId) }));
          if (showRoleEffort) tags.push(el('span', { className: 'effort', textContent: effortTag(effortId) }));
          return el('button', {
            type: 'button',
            id: 'member-' + info.role.replace(/[^a-z0-9_-]/gi, '_'),
            className: 'team-chip' + (info.active ? ' busy' : '') + (info.asking ? ' ask' : '') + (info.failed ? ' fail' : '') + (info.canOpen ? ' openable' : ''),
            'data-route': info.route,
            disabled: !info.canOpen,
            onclick: () => openMember(info)
          },
            el('span', { className: 'dot ' + toneOf(info.tool), textContent: SHORT[info.tool] || 'AI' }),
            el('span', { className: 'member-main' },
              el('span', { className: 'name', textContent: roleName(team, info.role) }),
              tags.length ? el('span', { className: 'member-tags' }, ...tags) : '',
              info.said ? el('span', { className: 'member-said', textContent: info.said }) : ''),
            el('span', { className: 'member-tail' },
              el('small', { className: 'status-tag ' + info.statusTone, textContent: info.statusText }),
              info.canOpen ? el('span', { className: 'member-chev', ariaHidden: 'true', html: page.ICON.chev }) : ''));
        });
        overviewParts.push(el('section', { className: 'team-members-wrap', ariaLabel: '成员状态' },
          el('div', { className: 'team-subhead' },
            el('h3', { textContent: given.length ? '分工' : '成员' }),
            el('span', { textContent: given.length ? workHint : memberHint })),
          el('div', { className: 'team-members', ariaLabel: '成员对话' }, ...chips)));
      }

      for (const m of team.former || []) overviewParts.push(kit.row({ label: '前任领队 · ' + (TOOLS[m.tool] || m.tool),
        go: () => page.openMember(m, team) }));
      if (team._loading) {
        overviewParts.push(kit.note('正在读取任务详情…'));
      } else if (team._error) {
        overviewParts.push(el('div', { className: 'team-models-error', role: 'alert' },
          el('span', { textContent: team._error }),
          el('button', { type: 'button', className: 'team-models-retry', textContent: '重试', onclick: () => { currentTeam = Object.assign({}, currentTeam, { _loading: true, _error: '' }); renderStream('preserve'); hydrate(); } })));
      }
      overviewBox.replaceChildren(...overviewParts);

      // Parallel compare candidates viewer & merge picker
      if (team.mode === 'compare' && Array.isArray(team.candidates) && team.candidates.length) {
        if (!team.candidates.some(c => c.tool === activeCandidate)) activeCandidate = team.candidates[0].tool;
        const chosen = team.candidates.find(c => c.tool === activeCandidate) || team.candidates[0];
        const tabs = team.candidates.map(c => el('button', {
          type: 'button', id: 'compare-tab-' + c.tool,
          className: 'team-tab' + (c.tool === chosen.tool ? ' on' : '') + (team.picked === c.tool ? ' picked' : ''),
          onclick: () => { activeCandidate = c.tool; renderStream('preserve'); }
        }, (TOOLS[c.tool] || c.tool) + (team.picked === c.tool ? ' · 已采纳' : '')));

        const cardBody = [
          el('div', { className: 'team-compare-head' },
            el('b', { textContent: TOOLS[chosen.tool] || chosen.tool }),
            el('span', { className: 'stat', textContent: chosen.stat || ((team.awaited || []).includes(chosen.tool) ? '正在完成…' : '暂无改动') })),
          chosen.summary ? renderRichBody(chosen.summary, 'team-compare-summary') : '',
          chosen.diff ? el('pre', { className: 'team-diff', textContent: chosen.diff }) : el('p', { className: 'team-diff-empty', textContent: (team.awaited || []).includes(chosen.tool) ? '正在独立 worktree 中生成方案…' : '没有文件改动' })
        ];

        const canPick = team.state !== 'running' && chosen.ready;
        if (canPick) {
          const pickRow = el('div', { className: 'team-pick-row' },
            el('button', {
              type: 'button', id: 'team-pick-winner', className: 'rs-go',
              onclick: async () => {
                if (busyAct) return;
                busyAct = true;
                try {
                  const res = await work('team_pick', { team: team.id, tool: chosen.tool });
                  updateTeamLocal(res.team);
                  toast('已合并 ' + (TOOLS[chosen.tool] || chosen.tool) + ' 的方案');
                  await load(); currentTeam = (teams || []).find(t => t.id === known.id) || currentTeam;
                  renderStream('preserve'); renderFoot(); page.refresh();
                } catch (err) { toast(err.message); }
                finally { busyAct = false; }
              }
            }, '合并 ' + (TOOLS[chosen.tool] || chosen.tool) + ' 方案到主目录'),
            el('button', {
              type: 'button', id: 'team-pick-discard', className: 'rs-go quiet',
              onclick: async () => {
                if (busyAct) return;
                if (!confirmDiscard) { confirmDiscard = true; toast('再点一次放弃全部方案并清理工作区'); setTimeout(() => { confirmDiscard = false; }, 4000); return; }
                busyAct = true; confirmDiscard = false;
                try {
                  const res = await work('team_pick', { team: team.id, tool: '' });
                  updateTeamLocal(res.team);
                  toast('已放弃全部候选方案');
                  await load(); currentTeam = (teams || []).find(t => t.id === known.id) || currentTeam;
                  renderStream('preserve'); renderFoot(); page.refresh();
                } catch (err) { toast(err.message); }
                finally { busyAct = false; }
              }
            }, '放弃全部'));
          cardBody.push(pickRow);
        }
        compareBox.hidden = false;
        compareBox.replaceChildren(el('section', { className: 'team-compare', id: 'team-compare' }, el('div', { className: 'team-tabs', role: 'tablist' }, ...tabs), el('div', { className: 'team-compare-card' }, ...cardBody)));
      } else {
        compareBox.hidden = true;
        compareBox.replaceChildren();
      }

      // Structured collaboration workflow timeline (oldest -> newest) with incremental DOM reuse
      const log = team.log || [];
      const tailSig = log.length ? (log[log.length - 1].at + ':' + log[log.length - 1].who + ':' + (log[log.length - 1].text || '').length) : '';
      let addedLogs = 0;
      if (mode === 'preserve' && log.length) {
        if (log.length > lastLogCount) addedLogs = log.length - lastLogCount;
        else if (lastLogTail && tailSig && tailSig !== lastLogTail) addedLogs = 1;
      }
      lastLogCount = log.length;
      lastLogTail = tailSig;

      const memberByRole = new Map(memberInfos.map(info => [info.role, info]));
      const isSystemPulse = step => {
        const t = String(step.text || '').trim();
        return (t.startsWith('开始：') || t.startsWith('收到：')) && step.who !== 'user' && !META.includes(step.who);
      };
      const classifyStep = step => {
        if (step.who === '目标') return { kind: 'goal', tag: '目标', stage: '任务起点' };
        if (step.who === '切换') return { kind: 'switch', tag: '流程切换', stage: '' };
        if (step.who === '成员') return { kind: 'switch', tag: '分工进展', stage: '' };
        if (step.who === '结果' && team.mode === 'panel') return { kind: 'outcome', tag: '会审进展', stage: '' };
        if (step.who === '结果') return { kind: 'outcome', tag: '最终结论', stage: team.mode === 'lead' ? '' : '任务完成' };
        if (step.who === 'user') return { kind: 'mine', tag: '你的补充', stage: '' };
        if (isSystemPulse(step)) {
          const isRecv = String(step.text || '').trim().startsWith('收到：');
          return { kind: 'event', tag: isRecv ? '收到指令' : '已派发任务', stage: '' };
        }
        if (step.who.startsWith('discuss:')) return { kind: 'discuss', tag: '方案讨论', stage: '方案讨论' };
        if (step.who === 'leader') return { kind: 'lead', tag: '领队回复', stage: '' };
        if (team.mode === 'panel') return step.who === 'writer' ? { kind: 'work', tag: '主笔回复', stage: '' } : { kind: 'review', tag: '独立意见', stage: '' };
        if (step.who === 'writer') return { kind: 'work', tag: '写手交付', stage: '写手实现' };
        if (step.who === 'reviewer') return { kind: 'review', tag: '审阅意见', stage: '只读审查' };
        if (team.mode === 'compare') return { kind: 'work', tag: '候选方案', stage: '独立实现' };
        return { kind: 'work', tag: '成员交付', stage: '成员执行' };
      };

      const flowKeyCount = log.filter(s => !isSystemPulse(s)).length;
      if (!currentTeam._flowMode) currentTeam._flowMode = 'all';
      const flowMode = currentTeam._flowMode;

      activityBox.hidden = !log.length;
      if (log.length) {
        const showFilter = log.length > flowKeyCount && flowKeyCount > 0;
        const filterGroup = showFilter ? el('div', { className: 'team-flow-tabs', role: 'group', ariaLabel: '记录视图' },
          el('button', { type: 'button', className: 'team-flow-tab' + (flowMode === 'key' ? ' on' : ''), ariaPressed: String(flowMode === 'key'), textContent: '流程视图', onclick: () => { currentTeam._flowMode = 'key'; renderStream('preserve'); } }),
          el('button', { type: 'button', className: 'team-flow-tab' + (flowMode === 'all' ? ' on' : ''), ariaPressed: String(flowMode === 'all'), textContent: '全部 ' + log.length, onclick: () => { currentTeam._flowMode = 'all'; renderStream('preserve'); } })) : '';
        activityHead.replaceChildren(
          el('h3', { textContent: '任务进展' }),
          !showFilter ? el('span', { className: 'team-activity-count', textContent: log.length + ' 步' }) : '',
          filterGroup,
          log.length >= 3 ? el('button', { type: 'button', className: 'team-to-latest', textContent: '跳到最新', onclick: () => scrollToLatest(true) }) : ''
        );

        const existing = new Map();
        Array.from(streamList.children).forEach(node => {
          if (node.dataset && node.dataset.msgKey) existing.set(node.dataset.msgKey, node);
        });
        const occ = new Map();
        let roundSeen = 0, lastStage = '';
        const nextNodes = [];
        for (const step of log) {
          const isUser = step.who === 'user', isMeta = META.includes(step.who);
          const tool = isUser ? 'user' : isMeta ? '' : toolOf(team, step.who);
          const baseKey = step.at + ':' + step.who;
          const seq = occ.get(baseKey) || 0;
          occ.set(baseKey, seq + 1);
          const key = baseKey + ':' + seq;
          const meta = classifyStep(step);
          if (flowMode === 'key' && meta.kind === 'event') continue;

          // Infer round heading when a new dispatch/write cycle begins
          let stageBanner = '';
          if (meta.kind === 'work' && step.who === 'writer') {
            roundSeen++;
            stageBanner = '第 ' + roundSeen + ' 轮 · ' + meta.stage;
          } else if (meta.stage && meta.stage !== lastStage && meta.kind !== 'goal') {
            stageBanner = meta.stage;
          }
          if (meta.stage) lastStage = meta.stage;

          const { text: bodyText, names: shotNames } = RemoteAttach.split(step.text || '');
          const compactEvent = meta.kind === 'event';
          const long = !compactEvent && (bodyText.length > 420 || bodyText.split('\n').length > 10);
          const open = compactEvent ? expanded.has(key) : (!long || expanded.has(key));
          const agoText = page.ago(step.at);
          const labelText = roleName(team, step.who);
          const memberLink = !isUser && !isMeta ? memberByRole.get(step.who) : null;
          const canJumpMember = !!(memberLink && memberLink.canOpen);
          const useMarkdown = !isUser && !compactEvent && step.who !== '目标' && step.who !== '切换';
          const richNow = useMarkdown && isRichReady();
          const sig = JSON.stringify([meta.kind, meta.tag, stageBanner, labelText, tool, agoText, step.text || '', open, long, richNow, canJumpMember]);
          const reused = existing.get(key);
          if (reused && reused.dataset.msgSig === sig) { nextNodes.push(reused); continue; }

          if (meta.kind === 'switch') {
            const li = el('li', { className: 'team-msg switch' },
              el('span', { className: 'switch-dot', ariaHidden: 'true' }),
              el('span', { className: 'switch-text', textContent: step.text || '' }),
              el('span', { className: 'at', textContent: agoText }));
            li.dataset.msgKey = key; li.dataset.msgSig = sig;
            nextNodes.push(li);
            continue;
          }

          if (compactEvent) {
            const summaryLine = bodyText.replace(/^(开始|收到)：\s*/, '').replace(/\s+/g, ' ').trim();
            const li = el('li', { className: 'team-msg compact' + (open ? ' expanded' : '') },
              el('button', {
                type: 'button', className: 'compact-row',
                onclick: () => { if (expanded.has(key)) expanded.delete(key); else expanded.add(key); renderStream('preserve'); }
              },
                el('span', { className: 'badge ' + toneOf(tool), textContent: SHORT[tool] || 'AI' }),
                el('span', { className: 'compact-who', textContent: labelText }),
                el('span', { className: 'action-tag subtle', textContent: meta.tag }),
                el('span', { className: 'compact-preview', textContent: summaryLine }),
                el('span', { className: 'at', textContent: agoText })),
              open ? el('p', { className: 'body compact-full', textContent: bodyText }) : '');
            li.dataset.msgKey = key; li.dataset.msgSig = sig;
            nextNodes.push(li);
            continue;
          }

          const contentNodes = [];
          if (stageBanner) contentNodes.push(el('div', { className: 'team-stage-pill', textContent: stageBanner }));
          contentNodes.push(el('div', { className: 'head' },
            !isMeta ? el('span', { className: 'badge ' + (isUser ? 'n-me' : toneOf(tool)), textContent: SHORT[tool] || 'AI' }) : '',
            el('b', { textContent: labelText }),
            el('span', { className: 'action-tag kind-' + meta.kind, textContent: meta.tag }),
            canJumpMember ? el('button', { type: 'button', className: 'team-msg-open', textContent: '查看对话', onclick: () => openMember(memberLink) }) : '',
            el('span', { className: 'at', textContent: agoText })));

          if (bodyText) {
            contentNodes.push(useMarkdown
              ? renderRichBody(bodyText, 'body' + (open ? '' : ' clamp'))
              : el('p', { className: 'body' + (open ? '' : ' clamp'), textContent: bodyText }));
          }
          if (shotNames.length) contentNodes.push(RemoteAttach.shots(shotNames, { dir: team.dir, from: 'terminal' }));
          if (long) {
            contentNodes.push(el('button', {
              type: 'button', className: 'more-btn', textContent: open ? '收起' : '展开全文',
              onclick: () => { if (expanded.has(key)) expanded.delete(key); else expanded.add(key); renderStream('preserve'); }
            }));
          }
          const li = el('li', { className: 'team-msg kind-' + meta.kind + (isUser ? ' mine' : isMeta ? ' meta' : '') }, ...contentNodes);
          li.dataset.msgKey = key;
          li.dataset.msgSig = sig;
          nextNodes.push(li);
        }

        let cursor = streamList.firstChild;
        for (const node of nextNodes) {
          if (node === cursor) cursor = cursor.nextSibling;
          else streamList.insertBefore(node, cursor);
        }
        while (cursor) { const next = cursor.nextSibling; cursor.remove(); cursor = next; }
      } else {
        streamList.replaceChildren();
      }

      if (bodyScroll) {
        if (mode === 'top') {
          bodyScroll.scrollTop = 0;
          unreadLogs = 0;
          updateJump();
        } else if (mode === 'bottom') {
          unreadLogs = 0;
          updateJump();
          bodyScroll.scrollTop = bodyScroll.scrollHeight;
        } else {
          if (wasAtBottom && addedLogs > 0) {
            unreadLogs = 0;
            updateJump();
            bodyScroll.scrollTop = bodyScroll.scrollHeight;
          } else if (scrolledDown) {
            if (addedLogs > 0) unreadLogs += addedLogs;
            updateJump();
            if (anchorKey) {
              const target = Array.from(streamList.children).find(n => n.dataset.msgKey === anchorKey);
              if (target) {
                const delta = (target.getBoundingClientRect().top - bodyScroll.getBoundingClientRect().top) - anchorOffset;
                if (Math.abs(delta) > 0.5) bodyScroll.scrollTop += delta;
              }
            } else if (anchorEl && anchorEl.isConnected) {
              const delta = (anchorEl.getBoundingClientRect().top - bodyScroll.getBoundingClientRect().top) - anchorOffset;
              if (Math.abs(delta) > 0.5) bodyScroll.scrollTop += delta;
            }
          } else {
            // Stay at top viewing stage & member status; never yank the user down to the bottom.
            if (addedLogs > 0) unreadLogs += addedLogs;
            updateJump();
            bodyScroll.scrollTop = prevScrollTop;
          }
        }
      }
    }

    const isRosterLeadOf = team => team.mode === 'lead' && (rosterOf(team).length > 0 || hasRoster());
    const canSwap = team => hasV2() && !['compare', 'panel'].includes(team.mode) && (team.state === 'running' || team.state === 'paused') && able().length >= (isRosterLeadOf(team) ? 1 : 2);

    // 换 AI 接手: a page of the detail's sheet, reached from its menu (it takes the menu's place, so it goes back to the detail)
    function swapPage() {
      const team = currentTeam, tools = able();
      const isRosterLead = isRosterLeadOf(team);
      const roleChoices = team.mode === 'lead'
        ? [['leader', '领队 · ' + (TOOLS[toolOf(team, 'leader')] || toolOf(team, 'leader'))]].concat(tasksOf(team).filter(t => t.state !== 'completed').map(t => [t.task_id, taskTitle(t) + ' · ' + (TOOLS[t.tool] || t.tool)]))
        : [['writer', '写手 · ' + (TOOLS[team.tools[0]] || team.tools[0])], ['reviewer', '审查 · ' + (TOOLS[team.tools[1]] || team.tools[1])]];
      const currentOf = r => toolOf(team, r);
      const failedAwaited = (team.awaited || []).find(r => team.failed && (team.failed[r] || team.failed[currentOf(r)]));
      const stuck = tasksOf(team).filter(t => t.state !== 'completed').sort((a, b) => taskOpen(a) - taskOpen(b))[0];
      const initialRole = failedAwaited || (stuck && !(team.awaited || []).includes('leader') && stuck.task_id) || ((team.awaited || []).find(r => roleChoices.some(([k]) => k === r))) || roleChoices[0][0];
      const initialTool = tools.find(t => t !== currentOf(initialRole)) || tools[0];
      const keptModels = Object.assign({}, team.models || {});
      const modelForChoice = (role, tool) => tool === currentOf(role) ? modelOf(team, role) : (keptModels[tool] || '');
      const effortForChoice = (role, tool, model) => tool === currentOf(role) ? reconcileEffort(tool, model, effortOf(team, role)) : '';
      const initialModel = modelForChoice(initialRole, initialTool);
      const state = { role: initialRole, tool: initialTool, model: initialModel, effort: effortForChoice(initialRole, initialTool, initialModel), models: keptModels, note: '' };
      let swapModelBox = null;
      function renderSwapModel() {
        if (!swapModelBox) return;
        if (!hasModels()) { swapModelBox.replaceChildren(); return; }
        const nodes = [];
        if (modelLoading && !modelCatalog) nodes.push(kit.note('正在读取可用模型…'));
        if (modelError) {
          nodes.push(el('div', { className: 'team-models-error', role: 'alert' },
            el('span', { textContent: '模型列表加载失败：' + modelError + '（仍可使用工具默认模型）' }),
            el('button', {
              type: 'button', id: 'team-swap-models-retry', className: 'team-models-retry',
              textContent: modelLoading ? '读取中…' : '重试', disabled: modelLoading,
              onclick: () => { loadModels(true, state.tool).then(renderSwapModel); renderSwapModel(); }
            })));
        }
        const rows = [];
        const sel = makeModelSelect({
          id: 'team-swap-model',
          tool: state.tool,
          value: state.model,
          ariaLabel: '接手 AI 的模型',
          onchange: val => {
            state.model = val;
            state.models[state.tool] = val;
            state.effort = reconcileEffort(state.tool, val, state.effort);
            renderSwapModel();
          }
        });
        rows.push(kit.row({ icon: state.tool, tint: state.tool, label: '模型', detail: TOOLS[state.tool] || state.tool, end: sel }));
        if (state.role === 'leader' && hasEffort()) {
          const efforts = effortListFor(state.tool, state.model);
          const selectable = efforts.length > 0 || (!!state.effort && !modelCatalog);
          const effortSel = makeEffortSelect({
            id: 'team-swap-effort',
            tool: state.tool,
            model: state.model,
            value: selectable ? state.effort : '',
            className: 'team-model-select',
            ariaLabel: '领队思考深度',
            disabled: !selectable,
            onchange: val => { state.effort = val; }
          });
          rows.push(kit.row({ icon: 'spark', tint: state.tool, label: '思考深度', detail: selectable ? '按 CLI 目录' : '工具默认', end: effortSel }));
        }
        nodes.push(kit.group(...rows));
        swapModelBox.replaceChildren(kit.section(state.role === 'leader' && hasEffort() ? '接手模型与思考深度' : '接手模型', nodes, '不选则使用该工具默认配置'));
      }
      function loadSwapModels() {
        if (!hasModels()) return;
        const tool = state.tool;
        loadModels(false, tool).then(() => {
          if (!activeSheet || activeSheet.gone || tool !== state.tool) return;
          state.effort = reconcileEffort(tool, state.model, state.effort);
          renderSwapModel();
        });
      }
      loadSwapModels();
      return { title: '换 AI 接手', build(p) {
        if (actionBar) actionBar.hidden = true;
        p.body.append(kit.section(team.mode === 'lead' ? '要转交的工作' : '要替换的角色', kit.chips(roleChoices, { chosen: state.role, label: '替换角色' }, val => {
          state.role = val;
          if (!isRosterLead && state.tool === currentOf(val)) {
            state.tool = tools.find(t => t !== currentOf(val)) || tools[0];
            loadSwapModels();
          }
          state.model = modelForChoice(state.role, state.tool);
          state.effort = effortForChoice(state.role, state.tool, state.model);
          p.refresh();
        })));
        const choices = namedTools(isRosterLead ? tools : tools.filter(t => t !== currentOf(state.role)));
        p.body.append(kit.section('交给哪个 AI 继续', kit.chips(choices, { chosen: state.tool, label: '接手 AI' }, val => {
          state.tool = val;
          loadSwapModels();
          state.model = modelForChoice(state.role, val);
          state.effort = effortForChoice(state.role, val, state.model);
          renderSwapModel();
        }), '会带上当前工作区改动和原任务上下文继续执行'));
        if (hasModels()) {
          swapModelBox = el('div', { className: 'team-models-host' });
          p.body.append(swapModelBox);
          renderSwapModel();
        } else {
          swapModelBox = null;
        }
        const noteBox = kit.area({ id: 'team-swap-note', value: state.note, placeholder: '选填：给接手 AI 的补充说明', max: 1000, rows: 2, label: '补充说明' }, val => { state.note = val; });
        p.body.append(kit.section('补充说明（选填）', noteBox));
        const go = kit.go('交给它继续', async () => {
          const payload = { team: currentTeam.id, role: state.role, tool: state.tool };
          if (hasModels() && (state.model || (isRosterLead && modelOf(team, state.role)))) payload.model = state.model;
          if (hasEffort() && state.role === 'leader') {
            const cleanEffort = reconcileEffort(state.tool, state.model, state.effort);
            if (cleanEffort || effortOf(team, state.role)) payload.effort = cleanEffort;
          }
          if (state.note.trim()) payload.note = state.note.trim();
          const res = await work('team_swap', payload);
          updateTeamLocal(res.team);
          lastKey = keyOf(currentTeam);
          toast('已交给 ' + (TOOLS[state.tool] || state.tool) + ' 接手');
          p.sheet.goBack();
          page.refresh();
        }, { busy: '正在切换…', id: 'team-swap-go' });
        p.foot.append(...go.nodes);
      } };
    }

    // 重启成员: a member's tool started anew on the same conversation (after its account changed or its quota came
    // back), with the model and effort it goes on with; the task goes on where it waited for it
    const restartable = team => memberRolesOf(team).filter(role => !taskOf(team, role) && (terminalOf(team, role) || sessionOf(team, role)));
    const canRestart = team => hasV2() && !['compare', 'panel'].includes(team.mode) && (team.state === 'running' || team.state === 'paused')
      && restartable(team).length > 0;
    function restartPage() {
      const team = currentTeam;
      const roles = restartable(team);
      const failedOrAwaited = (team.awaited || []).find(r => roles.includes(r));
      const state = { role: failedOrAwaited || roles[0], model: null, effort: '' };
      const label = role => roleName(team, role);
      return { title: team.mode === 'lead' ? '重启领队' : '重启成员', build(p) {
        if (actionBar) actionBar.hidden = true;
        const tool = toolOf(team, state.role);
        p.body.append(kit.section('成员', kit.chips(roles.map(role => [role, label(role)]), { chosen: state.role, label: '重启的成员' }, value => {
          state.role = value; state.model = null; state.effort = ''; p.refresh();
        })));
        if (hasModels()) {
          if (!modelCatalog && !modelError) loadModels().then(() => { if (activeSheet && !activeSheet.gone) p.refresh(); });
          const current = modelOf(team, state.role);
          const select = makeModelSelect({ id: 'team-restart-model', tool, value: state.model === null ? current : state.model, ariaLabel: '模型',
            onchange: value => { state.model = value; state.effort = reconcileEffort(tool, value, state.effort); p.refresh(); } });
          const rows = [kit.row({ icon: tool, tint: tool, label: '模型', detail: TOOLS[tool] || tool, end: select })];
          const efforts = effortListFor(tool, state.model === null ? current : state.model);
          if (hasEffort() && efforts.length) rows.push(kit.row({ icon: 'spark', tint: tool, label: '思考深度',
            end: makeEffortSelect({ id: 'team-restart-effort', tool, model: state.model === null ? current : state.model, value: state.effort || effortOf(team, state.role), ariaLabel: '思考深度', onchange: value => { state.effort = value; } }) }));
          p.body.append(kit.section('接着使用', kit.group(...rows)));
        }
        const go = kit.go('重启', async () => {
          const payload = { team: team.id, role: state.role, tool };
          if (state.model !== null) payload.model = state.model;
          if (hasEffort() && state.effort && state.effort !== effortOf(team, state.role)) payload.effort = state.effort;
          const res = await work('team_swap', payload);
          updateTeamLocal(res.team);
          lastKey = keyOf(currentTeam);
          toast('已重启' + label(state.role));
          p.sheet.goBack();
          page.refresh();
        }, { busy: '正在重启…', id: 'team-restart-go' });
        p.foot.append(...go.nodes);
      } };
    }

    // whom a message goes to, named short for the composer's one line (the member cards name each in full)
    function targetOptions(team) {
      if (team.mode === 'panel') return [['', '整组会审']];
      const first = ['', team.mode === 'compare' ? '全部候选' : '自动分配'];
      if (team.mode === 'lead') return [['', '领队']].concat(tasksOf(team).filter(taskOpen).map(t => [t.task_id, taskTitle(t).slice(0, 12)]));
      return [first].concat(team.mode === 'review' ? [['writer', '写手'], ['reviewer', '审查']] : (team.tools || []).map(t => [t, TOOLS[t] || t]));
    }

    // What is done to the task as a whole, refreshed from the computer afterwards.
    async function act(action, after, said) {
      if (busyAct) return;
      busyAct = true;
      try {
        const res = await work(action, { team: currentTeam.id });
        if (res && res.team) updateTeamLocal(res.team);
        await load();
        currentTeam = (teams || []).find(t => t.id === known.id) || Object.assign({}, currentTeam, after);
        lastKey = keyOf(currentTeam);
        renderStream('preserve'); renderFoot(); page.refresh(); toast(said);
      }
      catch (err) { toast(err.message); } finally { busyAct = false; }
    }
    const resume = () => act('team_resume', { state: 'running', note: '' }, '已继续');

    // The menu at the top right: what is done seldom, or cannot be taken back (removing asks first).
    function menuPage() {
      return { title: '任务', build(p) {
        if (actionBar) actionBar.hidden = true;
        const team = currentTeam, terminals = (page.data && page.data.terminals) || [];
        const asks = memberRolesOf(team).map(role => inspectMember(team, role, terminals)).filter(info => info.asking);
        const badge = badgeInfo(team, asks);
        p.body.append(kit.who({ icon: 'spark', tint: 'agy', title: team.goal || '任务', line: (MODES[team.mode] || '任务') + (projectLine(team) ? ' · ' + projectLine(team) : '') + ' · ' + badge[0], state: TONE_DOT[badge[1]] || '' }));
        const rows = [];
        if (canRestart(team)) rows.push(kit.row({ id: 'team-restart', icon: 'refresh', tint: 'muted', label: team.mode === 'lead' ? '重启领队' : '重启成员', go: () => p.sheet.replace(restartPage()) }));
        if (page.has('teams-status') && team.state !== 'running') rows.push(kit.row({ id: 'team-archive', icon: 'folder',
          label: team.archived ? '取消归档' : '归档', act: async () => {
            await work('team_archive', { team: team.id, on: !team.archived });
            p.sheet.close(); await reloadTeams(); page.refresh();
          } }));
        if (rows.length) p.body.append(kit.group(...rows));
        if (team.state !== 'running') {
          p.body.append(kit.group(kit.row({ id: 'team-remove', label: '删除', danger: true, act: () => p.sheet.push(kit.confirm({
            title: '删除 任务', text: '会关闭它打开的领队和成员对话，聊天记录仍在历史中。', label: '删除', kind: 'danger', busy: '正在删除…',
            act: async () => {
              await work('team_remove', { team: currentTeam.id });
              closeRemoved(false);
              await load();
              page.refresh();
              toast('已删除');
            }
          })) })));
        }
      } };
    }

    // The foot is a full-width input with a compact bottom bar (picture attach, inline recipient pill, and send/继续).
    // Tapping the recipient pill opens an inline chip row inside the card instead of a native <select> dialog.
    function renderFoot() {
      if (!footBox) return;
      const team = currentTeam, v2 = hasV2();
      const canSay = canContinue(team);
      const paused = team.state === 'paused';

      let hint = footBox.querySelector('.team-upgrade-hint');
      if (!v2 && team.state !== 'failed') {
        if (!hint) { hint = el('p', { className: 'team-upgrade-hint', textContent: '当前电脑端版本较旧，更新电脑端后支持中途补充说明、换 AI 接手与继续下一轮' }); footBox.append(hint); }
      } else if (hint) { hint.remove(); }

      let form = footBox.querySelector('#team-say-form');
      if (!canSay) {
        if (form) { form.picker.tray.remove(); form.remove(); }
        return;
      }

      const placeholder = team.mode === 'panel' && team.phase === 'decision' ? '回复主笔，例如只改第 1、3 条'
        : team.mode === 'panel' && team.state === 'running' ? '补充要求，下一步生效'
        : team.state === 'running' ? '插话补充或纠正'
        : paused ? '补充说明并继续'
        : team.state === 'choose' ? '对候选方案提意见'
        : '新要求，接着做';
      const targets = targetOptions(team);

      if (form) {
        const input = form.querySelector('#team-say-input');
        const hadFocus = document.activeElement === input;
        if (input.placeholder !== placeholder) input.placeholder = placeholder;
        form.syncTargets(targets);
        form.picker.allowFiles = page.has('file-attachments');
        form.picker.enabled = page.has('attachments') && !!team.dir;
       
        if (hadFocus) input.focus();
        return;
      }

      let targetOpen = false;
      const chevIcon = '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>';
      const input = el('textarea', {
        id: 'team-say-input', rows: 1, maxLength: 4000, value: draftText, placeholder, ariaLabel: '向 任务发消息'
      });
      const grow = () => { input.style.height = 'auto'; input.style.height = Math.min(140, Math.max(38, input.scrollHeight)) + 'px'; };
      const targetTray = el('div', { id: 'team-target-tray', className: 'team-target-tray', role: 'listbox', ariaLabel: '选择发送对象', hidden: true });
      const targetText = el('span', { className: 'team-target-label' });
      const targetBtn = el('button', {
        type: 'button', id: 'team-say-target', className: 'team-target',
        'aria-label': '发送对象', 'aria-expanded': 'false', 'aria-controls': 'team-target-tray',
        onclick: () => setTargetOpen(!targetOpen)
      }, targetText, el('span', { className: 'team-target-chev', 'aria-hidden': 'true', html: chevIcon }));
      const setTargetOpen = open => {
        targetOpen = !!open;
        targetTray.hidden = !targetOpen;
        targetBtn.setAttribute('aria-expanded', String(targetOpen));
      };
      const syncTargets = list => {
        targetBtn.hidden = currentTeam.mode === 'panel';
        const sig = JSON.stringify(list);
        if (!list.some(([v]) => v === targetRole)) targetRole = '';
        const chosen = list.find(([v]) => v === targetRole) || list[0] || ['', '自动分配'];
        targetBtn.dataset.value = chosen[0];
        targetBtn.classList.toggle('pinned', !!chosen[0]);
        targetText.textContent = chosen[0] ? '发给 · ' + chosen[1] : chosen[1];
        if (targetTray.dataset.sig !== sig || targetTray.dataset.selected !== chosen[0]) {
          targetTray.dataset.sig = sig;
          targetTray.dataset.selected = chosen[0];
          targetTray.replaceChildren(...list.map(([val, label]) => el('button', {
            type: 'button',
            className: 'team-target-chip' + (val === chosen[0] ? ' on' : ''),
            role: 'option',
            'aria-selected': String(val === chosen[0]),
            'data-value': val,
            textContent: label,
            onclick: () => {
              targetRole = val;
              setTargetOpen(false);
              syncTargets(list);
            }
          })));
        }
      };
      const toolsBox = el('div', { className: 'team-composer-tools' }, targetBtn);
      const sendBtn = el('button', { type: 'submit', id: 'team-say-send', className: 'team-send', textContent: '发送' });
      const bar = el('div', { className: 'team-composer-bar' }, toolsBox, sendBtn);
      form = el('form', { id: 'team-say-form', className: 'team-composer' }, input, targetTray, bar);
      form.syncTargets = syncTargets;
      input.addEventListener('input', () => { draftText = input.value; grow(); });
      input.addEventListener('keydown', event => {
        if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); form.requestSubmit(); }
      });
      form.addEventListener('keydown', event => {
        if (event.key === 'Escape' && targetOpen) { event.preventDefault(); event.stopPropagation(); setTargetOpen(false); targetBtn.focus(); }
      });
      form.addEventListener('submit', async event => {
        event.preventDefault();
        const text = input.value.trim(), picker = form.picker;
        if ((!text && !picker.count) || sending) return;
        setTargetOpen(false);
        sending = true; sendBtn.disabled = true; sendBtn.textContent = '发送中';
        try {
          const attachments = await picker.upload(done => { sendBtn.textContent = done + '%'; });
          sendBtn.textContent = '发送中';
          const payload = { team: currentTeam.id, text };
          if (targetRole) payload.target = targetRole;
          if (attachments.length) payload.attachments = attachments;
          const res = await work('team_say', payload);
          draftText = ''; input.value = ''; grow(); picker.clear();
          updateTeamLocal(res.team);
          lastKey = keyOf(currentTeam);
          renderStream('bottom'); renderFoot(); page.refresh();
          toast(res.queued ? '排队中' : '已送达');
        } catch (err) { toast(err.message); }
        finally { sending = false; sendBtn.disabled = false; sendBtn.textContent = '发送'; }
      });
      footBox.append(form);
      form.picker = new RemoteAttach.Picker({ form, before: null, dir: () => currentTeam.dir, toast, changed: () => { pictures = form.picker.items; } });
      toolsBox.prepend(form.picker.button);
      form.picker.items = pictures;
      form.picker.allowFiles = page.has('file-attachments');
      form.picker.enabled = page.has('attachments') && !!team.dir;
      form.picker.draw();
      grow();
    }

    let builtOnce = false;
    const sheet = window.RemoteSheet.open({ full: true, title: titleOf(known), build(p) {
      activeSheet = p.sheet;
      activePage = p;
      currentTeam = (teams || []).find(t => t.id === known.id) || currentTeam;
      lastKey = keyOf(currentTeam);
      bodyScroll = p.sheet.body;
      if (!actionBar) {
        actionBar = el('div', { className: 'task-actions' });
        p.sheet.top.append(actionBar);
      }
      actionBar.hidden = false;
      overviewBox = el('div', { className: 'team-overview' });
      compareBox = el('div', { className: 'team-compare-slot', hidden: true });
      activityHead = el('div', { className: 'team-activity-head' });
      streamList = el('ol', { className: 'team-stream', id: 'team-stream' });
      activityBox = el('section', { className: 'team-activity', ariaLabel: '活动记录', hidden: true }, activityHead, streamList);
      jumpBtn = el('button', { type: 'button', id: 'team-jump-latest', className: 'team-jump-latest', hidden: true, onclick: () => scrollToLatest(true) });
      streamBox = el('div', { className: 'team-view' }, overviewBox, el('div', { className: 'team-main' }, compareBox, activityBox, jumpBtn));
      p.body.append(streamBox);
      footBox = p.foot;
      const initialMode = builtOnce ? 'preserve' : 'top';
      builtOnce = true;
      renderStream(initialMode);
      renderFoot();
    } }, '任务');

    const onBodyScroll = () => updateJump();
    if (bodyScroll) bodyScroll.addEventListener('scroll', onBodyScroll, { passive: true });

    const syncLocal = () => {
      if (sheet.gone || activeSheet && activeSheet.stack.length > 1) return;
      const latest = (teams || []).find(t => t.id === known.id);
      if (latest) currentTeam = latest;
      const key = keyOf(currentTeam);
      if (key !== lastKey) {
        lastKey = key;
        renderStream('preserve');
        renderFoot();
      }
    };
    activeSync = syncLocal;

    async function poll() {
      if (sheet.gone || document.hidden) return;
      if (!isActive(currentTeam)) {
        syncLocal();
        return;
      }
      const fresh = await load();
      if (sheet.gone) return;
      const latest = (teams || []).find(t => t.id === known.id);
      if (!latest) {
        if (fresh && !currentTeam._loading) closeRemoved(true);
        return;
      }
      const key = keyOf(latest);
      if (key !== lastKey) {
        currentTeam = latest;
        lastKey = key;
        if (activeSheet && activeSheet.stack.length === 1) {
          renderStream('preserve');
          renderFoot();
        }
        page.refresh();
      }
    }

    if (currentTeam._loading || !teams || page.tab !== 'together') hydrate();
    if (page.loadMarkdown && !isRichReady()) {
      page.loadMarkdown().then(ok => { if (ok && !sheet.gone && activeSheet && activeSheet.stack.length === 1) renderStream('preserve'); });
    }
    if (hasModels() && !modelCatalog && !modelLoading) {
      loadModels().then(() => { if (!sheet.gone && activeSheet && activeSheet.stack.length === 1) renderStream('preserve'); });
    }

    const onVisible = () => { if (!document.hidden && !sheet.gone) poll(); };
    page.markLooked([known.id]);
    document.addEventListener('visibilitychange', onVisible);
    const timer = setInterval(poll, 3500);
    if (sheet && sheet.result && sheet.result.finally) {
      sheet.result.finally(() => {
        clearInterval(timer);
        page.markLooked([known.id]);
        document.removeEventListener('visibilitychange', onVisible);
        if (bodyScroll) bodyScroll.removeEventListener('scroll', onBodyScroll);
        if (activeSync === syncLocal) activeSync = null;
      });
    }
  }

  function open(id, fallback) {
    if (!id) return;
    const found = (teams || []).find(t => t.id === id);
    if (found) { show(found); return; }
    const stub = Object.assign({
      id, dir: '', goal: '任务', mode: 'review', state: 'running', phase: '', note: '',
      tools: [], models: {}, awaited: [], members: {}, log: [], round: 1, rounds: undefined
    }, fallback || {}, { _loading: true, _error: '' });
    show(stub);
  }

  function outcome(team) {
    return (team.log || []).slice().reverse().find(step => ['leader', '结果', '验收'].includes(step.who) && step.text?.trim() && !/^(开始|收到)：/.test(step.text))?.text || team.last || team.note || '';
  }
  window.RemoteTeams = { TEAM, outcome, phaseLabel, members, titleOf, statusOf, able, matchProjects, load, loadModels, begin, dispatch, candidates, supplement, approvals, autonomy, autonomyField, manyProjects, autoProjects, autoLabel, projectLine, projectsOf, projectFields, projectTags, projectsPage, listed, questions, waitingWithoutDetails, answers, show, open, sync: () => { if (activeSync) activeSync(); }, get teams() { return teams; }, get failure() { return failure; } };
})();
