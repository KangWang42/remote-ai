/* What is done with a conversation beyond talking to it, from wherever it is looked at (its menu on the conversation
   and terminal pages, and 协作 on the list page): forwarding context to another open conversation, swapping a member
   within a collaboration task, promoting to collaboration, and scheduled questions. The computer does them
   (docs/PROTOCOL.md, `/api/work`: brief, handoff, schedules, team_*); these are the pages of a sheet (ui/sheet.js).
   When something is due is ui/timing.js, shared with the robots.

   new RemoteWork({ base, toast, data, reload, list?, sayable? })
     base     where api/ and chat/ lie from this page ('' or '../')
     data()   what the computer listed last ({device, sessions, terminals}), or null; reload() asks anew
     list()   the conversations to choose from, as conversations() makes them (the list page has its own words) */
(() => {
  'use strict';
  const { ui } = window.RemoteSheet, { el } = ui;
  const { when, ago, howOften, daysSaid, nextOf } = window.RemoteTiming;
  const TOOLS = { claude: 'Claude Code', codex: 'Codex', agy: 'Antigravity CLI', gemini: 'Gemini CLI', opencode: 'OpenCode', cursor: 'Cursor', cline: 'Cline', kiro: 'Kiro CLI', copilot: 'GitHub Copilot', pi: 'Pi', omp: 'OMP', qoder: 'Qoder', shell: '终端' };
  const NEW_TOOLS = ['claude', 'codex', 'agy', 'gemini', 'opencode', 'cursor', 'cline', 'kiro', 'copilot', 'pi', 'omp'];
  // a tool's mark and colour in the sheet: its own where it has one
  const mark = tool => ['claude', 'codex', 'agy'].includes(tool) ? tool : 'chat';
  const tint = tool => ['claude', 'agy'].includes(tool) ? tool : 'codex';
  const chatCapable = (work, tool) => work.has('chat') && (tool === 'claude' || tool === 'codex' || work.has('chat-' + tool));
  const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
  const ASKS = ['继续', '汇报一下当前进展和下一步', '运行测试，修复失败的用例', '总结今天完成的工作'];
  const NOTES = ['接着完成剩下的工作', '先检查已做的改动，再继续', '只总结进展和下一步，不改代码'];

  class RemoteWork {
    constructor(options) {
      this.o = options;
      this.base = options.base || '';
      this.toast = options.toast || (() => {});
    }
    get data() { return this.o.data(); }
    has(feature) { const data = this.data; return !!data && (data.device.features || []).includes(feature); }
    usable() { const data = this.data; return !!data && data.device.online !== false && data.device.enabled !== false; }
    async api(path, payload) {
      const reply = await fetch(this.base + path, payload === undefined ? { credentials: 'same-origin', cache: 'no-store' }
        : { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      let body = {};
      try { body = await reply.json(); } catch (error) { /* not JSON */ }
      if (reply.status === 401) throw new Error('请重新输入访问密码');
      if (!reply.ok) throw new Error(body.error || '请求失败（' + reply.status + '）');
      return body;
    }
    work(action, more) { return this.api('api/work', Object.assign({ id: newId(), action }, more)); }
    // an operation on terminals, asked again until the computer has done it
    async terminal(payload) {
      const op = Object.assign({ id: newId() }, payload);
      let result = await this.api('api/terminal', op);
      for (let n = 0; n < 62 && result.state === 'queued'; n++) {
        await new Promise(done => setTimeout(done, n < 3 ? 150 : 400));
        result = await this.api('api/terminal', op);
      }
      if (payload.replace_empty && (result.state === 'queued' || result.result?.unconfirmed))
        throw Object.assign(new Error(result.error || '切换结果尚未确认，请刷新查看'), { terminal: result.terminal });
      if (result.error) throw new Error(result.error);
      if (result.state === 'queued') throw Object.assign(new Error('电脑没有响应，请确认电脑端程序在运行'), { queued: true });
      return result;
    }
    // The conversations to choose from: each with what runs it and where, whether it is open (a program on the
    // computer has it, or one of the phone's terminals), and whether something can be said to it now.
    list() {
      if (this.o.list) return this.o.list();
      const data = this.data || {}, terminals = {};
      (data.terminals || []).forEach(t => { if (t.state === 'running' || t.state === 'starting') terminals[t.id] = t; });
      return (data.sessions || []).map(s => {
        const t = terminals[s.terminal] || null;
        return { id: s.id, tool: s.tool, s, t, open: !!t || !!s.live, title: t ? t.title : s.title, place: s.dir || '',
          where: (TOOLS[s.tool] || s.tool) + (t ? t.form === 'chat' ? ' · 手机对话' : ' · 手机终端' : s.live ? ' · 电脑上开着' : ''), at: t ? t.phase_at || t.created : s.updated };
      }).sort((a, b) => (b.open - a.open) || b.at - a.at);
    }
    sayable(c) {
      if (this.o.sayable) return this.o.sayable(c);
      if (c.t) return c.t.phase !== 'confirm' && c.t.status !== 'confirm';
      const s = c.s;
      return !!s.live && !s.ask && (s.ways ? !!s.ways.say : Array.isArray(s.reach) && s.reach.includes('say'));
    }
    find(id) { return this.list().find(c => c.id === id) || null; }
    takersOf(id) { return this.list().filter(c => c.open && c.id !== id && this.sayable(c)); }
    ready(what) {
      if (!this.data) return '正在读取电脑上的对话，请稍候';
      if (!this.usable()) return '电脑离线，暂时不能' + what;
      if (!this.has('work')) return '电脑端版本不支持' + what + '，请更新电脑端';
      return '';
    }
    // Reads the computer's list once more, for a page that was opened before it changed.
    async fresh() { try { await this.o.reload(); } catch (error) { /* the last list stays */ } }
    // The collaboration task a phone's terminal is a member of, and its role there: { team, role, tool } or null.
    async member(terminal) {
      const listed = ((this.data || {}).terminals || []).find(t => t.id === terminal);
      if (!terminal || !listed || !listed.team || !this.has('teams-v2')) return null;
      const team = ((await this.work('teams')).teams || []).find(t => t.id === listed.team);
      const role = team && Object.keys(team.members || {}).find(r => team.members[r] === terminal);
      if (!role || !['running', 'paused', 'done', 'stopped'].includes(team.state)) return null;
      return { team, role, tool: listed.tool };
    }
    // The AIs a member's work can be handed to in its task: those advertised via `<tool>-team`, falling back to chat tools.
    teamTools() {
      const device = (this.data || {}).device || {};
      const feats = device.features || [];
      const flagged = (device.tools || []).filter(tool => RemoteToolPolicy.visible(device, tool) && feats.includes(tool + '-team'));
      return flagged.length ? flagged : NEW_TOOLS.filter(tool => RemoteToolPolicy.visible(device, tool) && (device.tools || []).includes(tool) && chatCapable(this, tool));
    }

    // ================= forwarding context to another open conversation (or swapping a collaboration member)
    /* from: { id (the conversation), tool, title, dir, terminal (the phone's that runs it, if one does) } */
    handoff(sheetOrNull, from) {
      const work = this;
      const state = { to: '', note: '', loaded: false, member: undefined };
      const page = {
        title: '转发给其他对话',
        build(p) {
          if (!state.loaded) {
            state.loaded = true;
            work.fresh().then(() => work.member(from.terminal)).then(member => { state.member = member; }, () => { state.member = null; }).then(p.refresh);
          }
          // a member of a collaboration task is handed over within it: the task goes on with the AI that takes over
          if (state.member) { p.title = '在协作中换 AI'; work.teamHandoffPage(state.member, state).build(p); return; }
          if (from.terminal && state.member === undefined) { p.body.append(ui.loading(), ui.loading()); return; }
          const listed = work.find(from.id);
          const takers = work.takersOf(from.id);
          const offers = takers.map(c => ({ key: c.id, c, tool: c.tool, label: c.title || TOOLS[c.tool], detail: c.where + (c.place ? ' · ' + c.place : ''), tint: tint(c.tool), icon: mark(c.tool) }));
          offers.sort((a, b) => (a.tool === from.tool) - (b.tool === from.tool));
          if (!offers.some(o => o.key === state.to)) state.to = (offers.find(o => o.tool && o.tool !== from.tool) || offers[0] || {}).key || '';
          const chosen = offers.find(o => o.key === state.to);

          p.body.append(ui.who({ icon: mark(from.tool), tint: tint(from.tool), title: from.title || TOOLS[from.tool], line: '从 ' + (TOOLS[from.tool] || from.tool) + (from.dir ? ' · ' + from.dir : '') }));
          const why = work.ready('转发');
          if (why) { p.body.append(ui.summary(why, 'bad', 'hand')); return; }
          if (!listed) { p.body.append(ui.summary(work.data ? '这段对话还没有可以转发的内容，先发一条消息' : '正在读取…', work.data ? 'bad' : '', 'hand')); return; }
          if (!offers.length) {
            p.body.append(ui.summary('现在没有其他开着的对话可接收；想换另一个 AI 继续，请直接在对话右下角切换', 'bad', 'hand'));
            return;
          }
          const rows = offers.map(o => ui.row({ icon: o.icon, tint: o.tint, label: o.label, detail: o.detail, checked: o.key === state.to, act: () => { state.to = o.key; p.refresh(); } }));
          p.body.append(ui.section('发给', ui.group(...rows)));
          const note = ui.area({ id: 'handoff-note', value: state.note, placeholder: '补充说明（可不填）', max: 1000, rows: 3, label: '补充说明' }, value => { state.note = value; });
          p.body.append(ui.section('补充说明', [note, ui.chips(NOTES.map(n => [n, n]), {}, words => {
            const box = note.box, next = box.value.trim() ? box.value.trim() + '\n' + words : words;
            if (next.length > 1000) return;
            box.value = state.note = next; note.grow(); box.focus();
          })]));
          if (work.has('brief')) p.body.append(ui.group(ui.row({ icon: 'chat', tint: 'muted', label: '预览转发内容', detail: '最初和最近的要求、最后的回答和最近的操作', go: () => p.sheet.push(work.briefPage(from, () => state.note)) })));
          const label = !chosen ? '转发' : '转发给“' + chosen.label + '”';
          const go = ui.go(label, async () => {
            const target = offers.find(o => o.key === state.to);
            if (!target) throw new Error('请选择接收的对话');
            await work.work('handoff', { from: from.id, to: target.key, note: state.note.trim() });
            p.sheet.close({ to: target.key, title: target.label });
            work.toast('已转发给“' + target.label + '”');
          }, { busy: '正在转发…', id: 'handoff-go' });
          p.foot.append(...go.nodes);
        }
      };
      return sheetOrNull ? sheetOrNull.push(page) : window.RemoteSheet.open(page);
    }
    // The chat-capable tools available in the conversation's project (used by the bottom-right AI switcher).
    freshTools(from) {
      const device = (this.data || {}).device || {};
      return from.dir && this.has('chat') ? NEW_TOOLS.filter(tool => RemoteToolPolicy.visible(device, tool) && (device.tools || []).includes(tool) && chatCapable(this, tool)) : [];
    }
    // Display only. Automatic selection uses the original numeric readings.
    quotaLeft(tool) { return RemoteWork.quotaLeft(this.data?.device, tool); }
    static quotaLeft(device, tool) {
      const q = device?.quotas?.find(one => one.tool === tool);
      const all = (q && q.windows) || [], main = all.filter(w => !w.group);
      const pool = (main.length ? main : all).filter(w => !(q.at < w.resets * 1000 && w.resets * 1000 <= Date.now()));
      if (!pool.length) return null;
      const left = Math.min(...pool.map(w => Math.max(0, Math.min(100, 100 - (Number(w.used) || 0)))));
      return left > 0 && left < 1 ? '<1' : Math.round(left);
    }
    // A team member's work given to another AI in the same task (`team_swap`): it takes over with the task's record and
    // the folder's changes, and the conversation that takes over is shown in place of this one.
    teamHandoffPage(member, state) {
      const work = this, { team, role } = member;
      return { build(p) {
        const tools = work.teamTools().filter(tool => tool !== member.tool);
        const named = role === 'leader' ? '领队' : /^member-\d$/.test(role) ? '成员 ' + role.slice(7) : role === 'writer' ? '写手' : role === 'reviewer' ? '审查' : '成员';
        p.body.append(ui.who({ icon: mark(member.tool), tint: tint(member.tool), title: team.goal || '协作任务', line: '协作 · ' + named + ' · ' + (TOOLS[member.tool] || member.tool) }));
        if (!['running', 'paused'].includes(team.state)) { p.body.append(ui.summary('协作任务已结束，在协作页发新要求后再换 AI', 'bad', 'hand')); return; }
        if (!tools.length) { p.body.append(ui.summary('电脑上没有可以接手的其它 AI', 'bad', 'hand')); return; }
        if (!tools.includes(state.to)) state.to = tools[0];
        p.body.append(ui.section('在协作中交给', ui.group(...tools.map(tool => ui.row({ icon: mark(tool), tint: tint(tool), label: [TOOLS[tool], RemoteToolPolicy.summary(work.data.device, tool)].filter(Boolean).join(' · '), checked: tool === state.to, act: () => { state.to = tool; p.refresh(); } })))));
        const note = ui.area({ id: 'handoff-note', value: state.note, placeholder: '补充说明（可不填）', max: 1000, rows: 3, label: '补充说明' }, value => { state.note = value; });
        p.body.append(ui.section('补充说明', note));
        const go = ui.go('交给 ' + TOOLS[state.to] + ' 接手', async () => {
          const payload = { team: team.id, role, tool: state.to };
          if (state.note.trim()) payload.note = state.note.trim();
          const done = await work.work('team_swap', payload);
          const next = done.team && done.team.members ? done.team.members[role] || done.team.members[state.to] : '';
          p.sheet.close(null, true);
          work.toast('已在协作中交给 ' + TOOLS[state.to]);
          const isChat = NEW_TOOLS.includes(state.to) && chatCapable(work, state.to);
          if (next) location.replace(work.base + (isChat ? 'chat/' : 'terminal/') + '?id=' + encodeURIComponent(next) + '&team=' + encodeURIComponent(team.id));
        }, { busy: '正在交接…', id: 'handoff-go' });
        p.foot.append(...go.nodes);
      } };
    }
    // what a forward message says, read before it is sent
    briefPage(from, note) {
      const work = this, state = { text: null, error: '', asked: '' };
      return {
        title: '转发内容',
        build(p) {
          const words = note();
          if (state.asked !== words) {
            state.asked = words; state.text = null; state.error = '';
            work.work('brief', { from: from.id, note: words.trim() }).then(answer => { state.text = String(answer.text || ''); }, error => { state.error = error.message; }).then(p.refresh);
          }
          if (state.error) p.body.append(ui.summary(state.error, 'bad', 'chat'));
          else if (state.text === null) p.body.append(ui.loading(), ui.loading());
          else p.body.append(el('pre', { className: 'rs-preview', textContent: state.text }), ui.note(state.text.length + ' 字 · 由电脑从对话记录整理'));
        }
      };
    }

    // ================= questions asked at a time
    /* The questions set for one conversation, to switch on and off, to change, and to add to. */
    schedules(sheetOrNull, of) {
      const work = this, state = { items: null, error: '', loading: false, changing: new Set() };
      const load = async p => {
        if (state.loading) return;
        state.loading = true;
        try { state.items = ((await work.work('schedules')).schedules || []).filter(s => s.session === of.id); state.error = ''; }
        catch (error) { state.error = error.message; }
        state.loading = false;
        p.refresh();
      };
      const page = {
        title: '定时提问',
        build(p) {
          const why = work.ready('设置定时提问');
          if (why) { p.body.append(ui.summary(why, 'bad')); return; }
          if (!work.find(of.id)) { p.body.append(ui.summary('这段对话还没有内容，先发一条消息再设置', 'bad')); return; }
          if (state.items === null || page.stale) { page.stale = false; load(p); }
          if (state.error && state.items === null) {
            p.body.append(ui.summary(state.error, 'bad'), ui.group(ui.row({ icon: 'refresh', tint: 'muted', label: '重新读取', act: () => load(p) })));
            return;
          }
          if (state.items === null) { p.body.append(ui.loading(), ui.loading()); return; }
          const add = () => p.sheet.push(work.scheduleEditor(null, { session: of.id, title: of.title, tool: of.tool }, () => { page.stale = true; }));
          if (!state.items.length) {
            p.body.append(el('div', { className: 'rs-empty' }, el('p', { textContent: '到时间由电脑替你发出，手机可以离线' })));
          } else {
            p.body.append(ui.section('这段对话', ui.group(...state.items.map(s => {
              const due = s.on && s.next > 0;
              const flip = ui.toggle(s.on, async (on, button) => {
                if (s.kind === 'once' && on && s.at <= Date.now()) { button.setAttribute('aria-checked', 'false'); return p.sheet.push(work.scheduleEditor(s, { session: of.id }, () => { page.stale = true; })); }
                button.disabled = true;
                try { const saved = await work.work('schedule_set', { item: work.itemOf(Object.assign({}, s, { on })) }); Object.assign(s, saved.schedule || { on }); }
                catch (error) { button.setAttribute('aria-checked', String(!on)); work.toast(error.message); }
                p.refresh();
              }, s.on ? '停用' : '启用');
              return ui.row({ icon: 'clock', tint: due ? 'time' : 'muted', label: s.text, detail: howOften(s) + (due ? ' · 下次 ' + when(s.next) : s.kind === 'once' && s.last ? ' · 已问过' : ' · 已停用'), end: flip, wrap: true, go: () => p.sheet.push(work.scheduleEditor(s, { session: of.id }, () => { page.stale = true; })) });
            }))));
          }
          p.foot.append(ui.go('新建定时提问', async () => add(), { id: 'schedule-add' }).button);
        }
      };
      return sheetOrNull ? sheetOrNull.push(page) : window.RemoteSheet.open(page);
    }
    // what the computer is given of one (the fields it keeps)
    itemOf(s) { return Object.assign({ id: s.id, session: s.session, text: s.text }, window.RemoteTiming.given(s)); }
    /* known: one that is set (to change); fresh: { session, title, tool } for a new one (session '' lets it be
       chosen here). saved(): told when it was saved or removed. */
    scheduleEditor(known, fresh, saved) {
      const work = this;
      const s = Object.assign({ id: newId(), session: '', title: '', tool: '', text: '' }, known || fresh, window.RemoteTiming.begin(known));
      let confirmRemove = false;
      return {
        title: known ? '编辑定时提问' : '新建定时提问',
        build(p) {
          const why = work.ready('设置定时提问');
          if (why) { p.body.append(ui.summary(why, 'bad')); return; }
          // the conversation it is for: chosen here where it was not given
          if (!fresh || !fresh.session || fresh.choose) {
            const c = work.find(s.session);
            p.body.append(ui.section('对话', ui.group(ui.row({ icon: c ? mark(c.tool) : 'chat', tint: c ? tint(c.tool) : 'muted', id: 'schedule-session',
              label: c ? c.title : s.session ? s.title || '已不在列表里的对话' : '选择对话', detail: c ? c.where : '', go: () => p.sheet.push(work.pickPage('选择对话', work.list().filter(one => one.open || one.id === s.session), [s.session], picked => { s.session = picked[0]; const one = work.find(s.session); if (one) { s.title = one.title; s.tool = one.tool; } p.sheet.goBack(); })) }))));
          }
          const text = ui.area({ id: 'schedule-text', value: s.text, placeholder: '到时间要问的话', max: 2000, rows: 3, label: '要问的话', autofocus: !known }, value => { s.text = value; });
          p.body.append(ui.section('要问的话', [text, ui.chips(ASKS.map(a => [a, a]), {}, words => {
            const box = text.box; box.value = s.text = box.value.trim() ? box.value.trim() + '\n' + words : words; text.grow(); box.focus();
          })]));

          p.body.append(...window.RemoteTiming.fields(p, s, { id: 'schedule', next: '下次提问', days: work.has('schedule-days'), toast: work.toast }));
          if (known) {
            const last = known.last;
            p.body.append(ui.group(ui.row({ label: '启用', end: ui.toggle(s.on, on => { s.on = on; }, '启用') })),
              last ? ui.note('上次 ' + ago(last.at) + ' · ' + last.note + (known.runs ? ' · 共 ' + known.runs + ' 次' : ''), last.ok ? '' : 'bad') : '');
          }
          const save = ui.go('保存', async () => {
            if (!s.session) throw new Error('请选择对话');
            if (!s.text.trim()) { text.box.focus(); throw new Error('请写下要问的话'); }
            window.RemoteTiming.check(s, known);
            await work.work('schedule_set', { item: work.itemOf(Object.assign({}, s, { text: s.text.trim() })) });
            if (saved) saved('saved');
            work.toast('已保存');
            if (p.sheet.stack.length > 1) p.sheet.goBack(); else p.sheet.close('saved');
          }, { busy: '正在保存…', id: 'schedule-save' });
          p.foot.append(...save.nodes);
          if (known) {
            const remove = ui.go('删除', async () => {
              if (!confirmRemove) { confirmRemove = true; remove.button.relabel('再按一次删除'); setTimeout(() => { confirmRemove = false; if (remove.button.isConnected) remove.button.relabel('删除'); }, 4000); return; }
              await work.work('schedule_remove', { schedule: known.id });
              if (saved) saved('removed');
              work.toast('已删除');
              if (p.sheet.stack.length > 1) p.sheet.goBack(); else p.sheet.close('removed');
            }, { busy: '正在删除…', kind: 'danger', id: 'schedule-remove' });
            p.foot.append(...remove.nodes);
          }
        }
      };
    }

    // ================= promoting a conversation into a collaboration task
    /* from: { id (session), tool, title, dir, terminal } */
    promotePage(from, onStarted) {
      const work = this;
      const defaults = window.RemoteTeamDefaults || null;
      const ROUNDS = [1, 2, 3, 5, 10];
      const RULES_KEY = 'remotecli.team.rules';
      const savedRules = () => { try { return localStorage.getItem(RULES_KEY) || ''; } catch { return ''; } };
      const keepRules = text => { try { if (text) localStorage.setItem(RULES_KEY, text); else localStorage.removeItem(RULES_KEY); } catch { } };
      const { goals, resume } = window.RemotePromotion;
      const presets = { ...goals };
      if (from.draft && from.draft.length <= 4000) presets['使用输入框草稿'] = from.draft;
      const state = {
        id: newId(),
        mode: work.has('teams-panel') ? 'panel' : 'lead',
        autoRoster: true,
        goal: goals['接着完善'],
        rules: savedRules(),
        rounds: 3,
        members: [],
        reviewer: '',
        reviewers: null,
        loaded: false
      };
      return {
        title: '转为协作',
        build(p) {
          if (!state.loaded) {
            state.loaded = true;
            work.fresh().then(p.refresh);
          }
          const why = work.ready('转为协作');
          const tools = work.teamTools();
          const automatic = tools.filter(t => RemoteToolPolicy.automatic(work.data.device, t));
          const remaining = tool => work.quotaLeft(tool);
          const named = tools.map(tool => { const left = remaining(tool); return [tool, [TOOLS[tool], RemoteToolPolicy.summary(work.data.device, tool)].filter(Boolean).join(' · ') + (left === null ? '' : ' · 剩 ' + left + '%')]; });

          p.body.append(ui.who({
            icon: mark(from.tool), tint: tint(from.tool),
            title: from.title || TOOLS[from.tool] || '对话',
            line: (state.mode === 'panel' ? '当前对话将担任主笔 · ' : state.mode === 'review' ? '当前对话将担任写手 · ' : '当前对话将担任领队 · ') + (TOOLS[from.tool] || from.tool) + (from.dir ? ' · ' + from.dir : '')
          }));
          if (why) { p.body.append(ui.summary(why, 'bad', 'spark')); return; }
          if (!work.has('teams-promote')) { p.body.append(ui.summary('电脑端或中转版本较旧，不支持将对话转为协作，请更新后再试', 'bad', 'spark')); return; }
          if (!from.dir) { p.body.append(ui.summary('这段对话不在项目里，无法转为协作', 'bad', 'spark')); return; }
          if (!tools.includes(from.tool)) { p.body.append(ui.summary((TOOLS[from.tool] || from.tool) + ' 暂不支持参与协作', 'bad', 'spark')); return; }

          if (!state.reviewer || !tools.includes(state.reviewer)) {
            state.reviewer = automatic.find(t => t !== from.tool) || '';
          }
          if (!state.members.length) {
            state.members = automatic.filter(t => t !== from.tool).slice(0, 2);
          }

          const modeChoices = tools.length >= 2 ? [['lead', '分工协作'], ['review', '写审']] : [['lead', '分工协作']];
          if (tools.length >= 2 && work.has('teams-panel')) modeChoices.push(['panel', '会审']);
          if (!modeChoices.some(([k]) => k === state.mode)) state.mode = 'lead';
          const modeHint = state.mode === 'lead'
            ? '当前对话担任领队，保留已有上下文，把工作派给合适的 AI 并负责收尾'
            : state.mode === 'panel' ? '各自按相同要求只读审查，意见收齐后回到当前对话。主笔按授权修改，改后自动复审。'
            : '当前对话担任写手继续完成，另一个 AI 只读审查并给出修改意见';
          p.body.append(ui.section('方式', ui.seg(modeChoices, state.mode, value => {
            state.mode = value;
            p.refresh();
          }, { label: '方式', full: true }), modeHint));

          const goal = ui.area({ id: 'promote-goal', value: state.goal, placeholder: '要协作完成什么（可补充要求或约束）', max: 4000, rows: 3, label: '目标' }, value => { state.goal = value; });
          const shortcuts = el('div', { className: 'rs-chips' }, ...Object.entries(presets).map(([title, text]) =>
            el('button', { type: 'button', className: 'rs-chip', textContent: title, onclick: () => {
              goal.box.value = text;
              goal.box.dispatchEvent(new Event('input'));
            } })));
          p.body.append(ui.section('共同要求', [shortcuts, goal], (from.terminal ? '' : '确认后恢复原对话。') +
            '电脑会从可读取的对话记录提取背景摘要。可补充稿件路径和本轮重点。每个成员单独消耗额度。'));

          if (state.mode === 'lead') {
            p.body.append(ui.section('组队方式', ui.seg([['auto', '自动组队'], ['manual', '指定成员']], state.autoRoster ? 'auto' : 'manual', value => {
              state.autoRoster = value === 'auto';
              p.refresh();
            }, { label: '组队方式', full: true })));
            if (!state.autoRoster) {
              const memberRows = state.members.map((tool, idx) => { const left = remaining(tool); return ui.row({
                icon: mark(tool), tint: tint(tool),
                label: '执行成员 ' + (idx + 1) + ' · ' + [TOOLS[tool], RemoteToolPolicy.summary(work.data.device, tool)].filter(Boolean).join(' · '),
                detail: left !== null ? '剩余额度 ' + left + '%' : '点击切换工具',
                end: state.members.length > 1 ? el('button', {
                  type: 'button', className: 'rs-mini', textContent: '移除',
                  onclick: e => { e.stopPropagation(); state.members.splice(idx, 1); p.refresh(); }
                }) : '',
                act: () => {
                  const nextIdx = (tools.indexOf(tool) + 1) % tools.length;
                  state.members[idx] = tools[nextIdx];
                  p.refresh();
                }
              }); });
              const memberNodes = [ui.group(...memberRows)];
              if (state.members.length < 3) {
                memberNodes.push(ui.group(ui.row({
                  icon: 'plus', tint: 'muted', id: 'promote-member-add',
                  label: '添加执行成员（' + state.members.length + ' / 3）',
                  act: () => {
                    const nextTool = tools.find(t => t !== from.tool && !state.members.includes(t)) || tools[0];
                    state.members.push(nextTool);
                    p.refresh();
                  }
                })));
              }
              p.body.append(ui.section('执行成员', memberNodes, '点成员行可切换工具；同账号共用额度'));
            }
          } else {
            if (state.mode === 'panel') {
              if (!state.reviewers) state.reviewers = automatic.filter(t => t !== from.tool).concat(automatic.filter(t => t === from.tool)).slice(0, 2);
              p.body.append(ui.section('独立审查', ui.chips(named, { chosen: state.reviewers, multi: true, label: '会审成员' }, value => { state.reviewers = value; }), '选 2 至 3 个工具。与主笔用同一工具时，另开只读对话。'));
            } else p.body.append(ui.section('审查', ui.chips(named, { chosen: state.reviewer, label: '审查的 AI' }, value => { state.reviewer = value; }), '审查的 AI 以只读方式运行'));
            p.body.append(ui.section('最多几轮', ui.seg(ROUNDS.map(n => [n, n + ' 轮']), state.rounds, value => { state.rounds = value; }, { label: '轮数', full: true })));
          }

          const rules = ui.area({ id: 'promote-rules', value: state.rules, placeholder: '选填：分工偏好或额外约束（自动记住）', max: 1000, rows: 2, label: '分工偏好' }, value => { state.rules = value; });
          p.body.append(ui.section('分工偏好（选填）', rules));

          const go = ui.go('转为协作', async () => {
            const text = state.goal.trim();
            if (!text) { goal.box.focus(); throw new Error('请写下要协作完成什么'); }
            const trimmedRules = state.rules.trim();
            keepRules(trimmedRules);
            const savedPrefs = defaults ? defaults.readPrefs() : { models: {}, efforts: {} };
            const defaultModel = tool => work.has('teams-models') && savedPrefs.models && savedPrefs.models[tool] ? savedPrefs.models[tool] : '';
            const defaultEffort = tool => work.has('teams-effort') && savedPrefs.efforts && savedPrefs.efforts[tool] ? savedPrefs.efforts[tool] : '';
            let item;
            if (state.mode === 'lead') {
              const roster = [{ role: 'leader', tool: from.tool, model: '' }];
              if (!state.autoRoster) {
                if (!state.members.length) throw new Error('请选择执行成员');
                state.members.slice(0, 3).forEach((tool, idx) => {
                  const entry = { role: 'member-' + (idx + 1), tool, model: defaultModel(tool) };
                  const eff = defaultEffort(tool);
                  if (eff) entry.effort = eff;
                  roster.push(entry);
                });
              }
              item = { id: state.id, mode: 'lead', dir: from.dir, goal: text, tools: roster.map(r => r.tool), roster, from_terminal: from.terminal };
              if (state.autoRoster) item.auto_roster = true;
            } else {
              if (state.mode === 'review' && !state.reviewer) throw new Error('请选择审查工具');
              const reviewers = state.mode === 'panel' ? state.reviewers : [state.reviewer];
              if (state.mode === 'panel' && (reviewers.length < 2 || reviewers.length > 3)) throw new Error('请选择 2 至 3 个审查工具');
              item = { id: state.id, mode: state.mode, dir: from.dir, goal: text, tools: [from.tool, ...reviewers], rounds: state.rounds, from_terminal: from.terminal };
              for (const tool of reviewers) {
                if (state.mode === 'panel' && tool === from.tool) continue;
                const rm = defaultModel(tool), re = defaultEffort(tool);
                if (rm) (item.models ||= {})[tool] = rm;
                if (re) (item.efforts ||= {})[tool] = re;
              }
            }
            if (trimmedRules) item.rules = trimmedRules;
            if (!from.terminal) {
              from.terminal = await resume(payload => work.terminal(payload), { session: from.id, tool: from.tool, dir: from.dir });
              item.from_terminal = from.terminal;
            }
            const made = await work.work('team_start', { item });
            p.sheet.close(made.team || true, true);
            work.toast('已转为协作任务');
            if (onStarted) onStarted(made.team || null);
          }, { busy: '正在开启协作…', id: 'promote-go' });
          p.foot.append(...go.nodes);
        }
      };
    }

    // ================= choosing conversations
    /* A page of conversations to choose one (or, `multi`, several) of. picked(ids) is told the choice. */
    pickPage(title, list, chosen, picked, { multi, note } = {}) {
      const choice = new Set((chosen || []).filter(Boolean));
      return {
        title,
        build(p) {
          if (!list.length) { p.body.append(ui.empty('没有开着的对话')); return; }
          const groups = [['开着的', list.filter(c => c.open)], ['其它', list.filter(c => !c.open)]].filter(([, l]) => l.length);
          groups.forEach(([name, l]) => p.body.append(ui.section(groups.length > 1 ? name : '', ui.group(...l.map(c => ui.row({
            icon: c.tool === 'shell' ? 'term' : mark(c.tool), tint: tint(c.tool),
            label: c.title || TOOLS[c.tool], detail: c.where + (c.place ? ' · ' + c.place : ''), checked: choice.has(c.id), disabled: !!c.unavailable,
            act: () => {
              if (!multi) { choice.clear(); choice.add(c.id); return picked([c.id], p.sheet); }
              if (choice.has(c.id)) choice.delete(c.id); else choice.add(c.id);
              picked([...choice], p.sheet); p.refresh();
            } }))))));
          if (note) p.body.append(ui.note(note));
        }
      };
    }
  }
  /* For a page that does not list the computer's conversations itself (a conversation's, a terminal's): what the
     computer lists is asked for when a sheet needs it, and kept for a while. */
  RemoteWork.forPage = (base, toast) => {
    let data = null, asked = 0, asking = null;
    const reload = () => {
      if (!asking) asking = fetch(base + 'api/terminal', { credentials: 'same-origin', cache: 'no-store' }).then(reply => reply.ok ? reply.json() : null)
        .then(fresh => { if (fresh && fresh.device) { data = fresh; asked = Date.now(); } return data; }).catch(() => data).finally(() => { asking = null; });
      return asking;
    };
    const work = new RemoteWork({ base, toast, data: () => data, reload });
    work.ensure = () => data && Date.now() - asked < 15000 ? Promise.resolve(data) : reload();
    return work;
  };
  RemoteWork.howOften = howOften;
  RemoteWork.when = when;
  RemoteWork.nextOf = nextOf;
  RemoteWork.daysSaid = daysSaid;
  RemoteWork.TOOLS = TOOLS;
  RemoteWork.mark = mark;
  window.RemoteWork = RemoteWork;
})();
