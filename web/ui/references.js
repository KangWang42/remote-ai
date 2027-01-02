/* 关联对话与任务: stateless selector & serializer so one sentence on the Agent page can reference
   any combination of existing conversations and collaborations across workspaces. */
(() => {
  'use strict';

  const MAX_CONTEXT = 5600;
  const MAX_ROBOT_TEXT = 4000;

  function candidates(page, teams) {
    const data = page.data || {};
    const terminals = {};
    (data.terminals || []).forEach(t => { if (page.running(t)) terminals[t.id] = t; });
    const out = [];
    const seen = new Set();

    // Active / recent collaborations first
    const listedTeams = (teams && typeof teams.listed === 'function' ? teams.listed() : []) || [];
    for (const team of listedTeams) {
      if (!team || !team.id) continue;
      const status = teams.statusOf ? teams.statusOf(team) : (team.status || '');
      if (team.archived && status !== 'waiting' && status !== 'running') continue;
      const key = 'team:' + team.id;
      if (seen.has(key)) continue;
      seen.add(key);
      const dirs = teams.projectsOf ? teams.projectsOf(team) : (team.dir ? [team.dir] : []);
      out.push({
        key,
        kind: 'team',
        id: team.id,
        tool: (team.tools && team.tools[0]) || '',
        title: (teams.titleOf ? teams.titleOf(team) : team.title || team.goal || '协作任务').trim(),
        project: (teams.projectLine ? teams.projectLine(team) : dirs[0] || ''),
        projects: dirs,
        status,
        waiting: status === 'waiting',
        open: status === 'running' || status === 'waiting' || status === 'paused',
        sayable: false,
        at: 1000 * (team.updated || team.created || 0),
        team
      });
    }

    // Open & recent conversations across all workspaces (excluding shell and child team sessions)
    const teamSessions = new Set();
    for (const team of listedTeams) {
      if (team.member_sessions) Object.values(team.member_sessions).forEach(m => { if (m && m.id) teamSessions.add(m.id); });
      if (Array.isArray(team.tasks)) team.tasks.forEach(tk => { if (tk && tk.session) teamSessions.add(tk.session); });
    }
    const sessions = (data.sessions || []).slice().sort((a, b) => (b.updated || 0) - (a.updated || 0));
    for (const s of sessions) {
      if (!s || !s.id || s.tool === 'shell' || s.team || teamSessions.has(s.id)) continue;
      const t = s.terminal ? terminals[s.terminal] || null : null;
      const open = !!t || !!s.live;
      const waiting = t ? page.phaseOf(t) === 'confirm' : !!s.ask;
      const sayable = open && (t ? page.phaseOf(t) !== 'confirm' : !!page.wayOf(s, 'say') && !s.ask);
      const key = 'session:' + s.tool + ':' + s.id;
      if (seen.has(key)) continue;
      seen.add(key);
      const title = (t ? t.title : s.title) || s.dir || '对话';
      const project = s.dir || page.base(s.folder) || '';
      const status = waiting ? 'waiting' : (t && page.phaseOf(t) === 'busy') || s.status === 'busy' ? 'running' : open ? 'done' : '';
      out.push({
        key,
        kind: 'session',
        id: s.id,
        tool: s.tool,
        title: String(title).trim(),
        project,
        projects: s.dir ? [s.dir] : [],
        status,
        waiting,
        open,
        sayable,
        at: t ? (t.phase_at || t.created || 0) : (s.updated || 0),
        s,
        t
      });
      if (out.length >= 80) break;
    }

    return out.sort((a, b) => (Number(b.open) - Number(a.open)) || (b.at - a.at));
  }

  function refreshSelection(page, teams, selected) {
    if (!selected.length) return [];
    const live = new Map(candidates(page, teams).map(c => [c.key, c]));
    return selected.map(item => live.get(item.key) || item);
  }

  function projectsOf(refs, validWorkspaces) {
    const allowed = Array.isArray(validWorkspaces) ? new Set(validWorkspaces) : null;
    const dirs = [];
    for (const r of refs || []) {
      for (const d of (r.projects || (r.project ? [r.project] : []))) {
        if (!d || (allowed && !allowed.has(d)) || dirs.includes(d)) continue;
        dirs.push(d);
      }
    }
    return dirs;
  }

  function formatLine(r, TOOLS) {
    const toolName = (TOOLS && TOOLS[r.tool]) || r.tool || '';
    const statusLabel = r.status && window.RemoteWork ? window.RemoteWork.label(r.status) : '';
    const parts = [
      r.kind === 'team' ? '[协作] team_id=' + r.id : '[对话] session=' + r.id + (toolName ? '（' + toolName + '）' : ''),
      r.project || '',
      r.title || ''
    ].filter(Boolean);
    return '- ' + parts.join(' · ') + (statusLabel ? '（' + statusLabel + '）' : '');
  }

  function formatContext(refs, TOOLS) {
    if (!refs || !refs.length) return '';
    const header = '以下为本次用户明确关联的对象（请先用 list_conversations / read_conversation 核对相关进展再统筹行动；需要跟进原对话或协作时，按当前自治档位使用 send_to_conversation 或 delegate_task）：';
    const lines = [header];
    let total = header.length;
    for (const r of refs) {
      const line = formatLine(r, TOOLS);
      if (total + line.length + 1 > MAX_CONTEXT) break;
      lines.push(line);
      total += line.length + 1;
    }
    return lines.join('\n');
  }

  function appendToRobotText(goal, refs, TOOLS) {
    const base = String(goal || '').trim();
    if (!refs || !refs.length) return base;
    const block = '\n\n关联对象（执行时请先核对相关对话/任务进展）：\n' + refs.map(r => formatLine(r, TOOLS)).join('\n');
    const combined = base + block;
    return combined.length <= MAX_ROBOT_TEXT ? combined : combined.slice(0, MAX_ROBOT_TEXT);
  }

  function openPicker(page, teams, selected, onChange) {
    const kit = window.RemoteSheet.ui;
    const { el, TOOLS } = page;
    const list = candidates(page, teams);
    const chosen = new Map((selected || []).map(item => [item.key, item]));
    let query = '';

    window.RemoteSheet.open({
      title: '关联对话或任务',
      build(p) {
        const searchBox = kit.input({
          id: 'ref-search',
          value: query,
          placeholder: '搜索对话、任务或项目',
          label: '搜索对话、任务或项目'
        });
        const listHost = el('div', { className: 'ref-picker-list' });
        const summary = el('p', { className: 'rs-note' });
        let confirmBtn = null, clearBtn = null;

        const updateFoot = () => {
          const n = chosen.size;
          summary.textContent = n ? '已关联 ' + n + ' 个对象（可跨项目多选）' : '选择要连接的对话或任务，可跨项目多选';
          if (confirmBtn) confirmBtn.textContent = n ? '关联 ' + n + ' 个对象' : '完成';
          if (clearBtn) clearBtn.hidden = !n;
        };

        const renderList = () => {
          const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
          const filtered = terms.length
            ? list.filter(c => {
                const hay = [c.title, c.project, (TOOLS && TOOLS[c.tool]) || c.tool, c.kind === 'team' ? '协作' : '对话'].join(' ').toLowerCase();
                return terms.every(w => hay.includes(w));
              })
            : list;
          if (!filtered.length) {
            listHost.replaceChildren(kit.empty(list.length ? '没有匹配的对话或任务' : '电脑上还没有可关联的对话或任务'));
            return;
          }
          const rows = filtered.map(c => {
            const checked = chosen.has(c.key);
            const icon = c.kind === 'team' ? 'spark' : (c.tool === 'claude' || c.tool === 'codex' || c.tool === 'agy' ? c.tool : 'chat');
            const tint = c.kind === 'team' ? 'agy' : (c.tool === 'claude' ? 'claude' : c.tool === 'agy' ? 'agy' : 'codex');
            const statusText = c.status && window.RemoteWork ? window.RemoteWork.label(c.status) : (c.open ? '已打开' : '历史');
            const detail = [c.kind === 'team' ? '协作' : ((TOOLS && TOOLS[c.tool]) || c.tool), c.project, statusText].filter(Boolean).join(' · ');
            const row = kit.row({
              icon,
              tint,
              label: c.title,
              detail,
              checked,
              act: () => {
                if (chosen.has(c.key)) chosen.delete(c.key);
                else chosen.set(c.key, c);
                renderList();
                updateFoot();
              }
            });
            row.setAttribute('role', 'checkbox');
            return row;
          });
          listHost.replaceChildren(kit.group(...rows));
        };

        searchBox.addEventListener('input', () => {
          query = searchBox.value;
          renderList();
        });

        p.body.append(searchBox, summary, listHost);
        clearBtn = el('button', {
          type: 'button',
          className: 'rs-go quiet',
          textContent: '清空',
          onclick: () => { chosen.clear(); renderList(); updateFoot(); }
        });
        confirmBtn = el('button', {
          type: 'button',
          className: 'rs-go',
          id: 'ref-picker-done',
          onclick: () => {
            onChange([...chosen.values()]);
            p.sheet.close('picked');
          }
        });
        p.foot.append(el('div', { className: 'rs-pair' }, clearBtn, confirmBtn));
        renderList();
        updateFoot();
      }
    }, '关联对话或任务');
  }

  window.RemoteReferences = { candidates, refreshSelection, projectsOf, formatContext, appendToRobotText, openPicker };
})();
