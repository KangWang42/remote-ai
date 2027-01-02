import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import * as act from '../runtime/actions';
import { fetchTeamModels, opId, workAction } from '../runtime/api';
import { isChatTool, teamToolsFor } from '../runtime/threads';
import { AUTO_PROJECT, MOST_PROJECTS, OPEN_PROJECT, TOOL_CATALOG, autoProjectLabel, autoProjects, autonomyLabels, projectFields, projectName, toolPolicy, toolBadgeStyle, toolLabel, toolMeta, type Autonomy, type DeviceInfo, type TeamCardEntry, type ToolModelOption } from '../runtime/types';
import { normalizeMs } from '../runtime/time';
import { workTitle } from '../runtime/work';
import { projectsOf } from '../runtime/types';
import { SelectPopover } from './SelectPopover';

type Mode = 'full' | 'edit' | 'read';
interface TeamAttempt { id: string; goal: string; payload: string }
export interface NewThreadDraft {
  dir: string;
  dirs?: string[];
  autoDir?: boolean;
  tool: string;
  text: string;
  model: string;
  effort: string;
  mode?: Mode;
  worktree: boolean;
  branch: string;
  together: boolean;
  teamMode: TeamMode;
  advanced?: boolean;
  teamAttempt?: TeamAttempt;
  leader: string;
  autoRoster?: boolean;
  autonomy?: Autonomy;
  rules?: string;
  members?: string[];
  writer: string;
  reviewer: string;
  reviewers?: string[];
  racers?: string[];
  rounds: number;
}

interface Props {
  draft: { current: Partial<NewThreadDraft> | null };
  onBack: () => void;
  device: DeviceInfo | null;
  dir: string;
  onAddProject: () => void;
  onStarted: (terminal: string) => void;
  onTeamStarted: (team: string) => void;
}

type TeamMode = 'lead' | 'review' | 'compare' | 'panel';
const ADD = '\u0000add';
export const PROJECT_UNAVAILABLE = '原项目已不可用，请重新选择项目';

type Duplicate = Pick<TeamCardEntry, 'id' | 'title' | 'status'>;

export async function supplement(id: string, text: string) {
  const { team } = await workAction<{ team?: TeamCardEntry }>('team_say', { team: id, text });
  if (team?.id !== id) throw new Error('未能确认送达，请查看原任务');
  if (['paused', 'failed'].includes(team.state)) throw new Error(team.note || '原任务已暂停，请查看原任务');
}

/** Keep the operation id on uncertain delivery. A duplicate response is never a successful start. */
export function useTeamStart(text: string, device: DeviceInfo | null, saved?: TeamAttempt) {
  const [duplicate, setDuplicate] = useState<Duplicate>();
  const attempt = useRef(saved);
  useLayoutEffect(() => {
    if (attempt.current?.goal !== text.trim()) attempt.current = undefined;
    setDuplicate(undefined);
  }, [text]);
  const startTeam = async (plan: Pick<TeamCardEntry, 'mode' | 'goal'> & ReturnType<typeof projectFields> & { tools: string[] }, separate = false) => {
    const server = device?.features?.includes('teams-status');
    if (!server && !separate) {
      const dirs = plan.dirs || (plan.dir ? [plan.dir] : []);
      const match = device?.team_cards?.find(c => !c.archived &&
        (!['done', 'stopped', 'failed'].includes(c.state) || Date.now() - normalizeMs(c.updated) < 86400000) &&
        (!dirs.length || !projectsOf(c).length || projectsOf(c).some(d => dirs.includes(d))) && RemoteWork.sameGoal(plan.goal, c.goal));
      if (match) {
        setDuplicate({ id: match.id, title: match.title || workTitle(match.goal), status: match.status });
        return;
      }
    }
    const request = { ...plan, ...(server ? { duplicate: separate ? 'separate' : 'ask' } : {}) };
    const payload = JSON.stringify(request);
    if (attempt.current?.payload !== payload) attempt.current = { id: opId(), goal: plan.goal, payload };
    const item = { id: attempt.current.id, ...request };
    const made = await workAction<{ team?: TeamCardEntry; duplicate?: Duplicate }>('team_start', { item });
    attempt.current = undefined;
    setDuplicate(made.duplicate);
    if (!made.duplicate) return made.team || { dir: '', ...item, state: 'running' };
  };
  return { attempt, startTeam, duplicate, setDuplicate };
}

export function AutonomyPicker({ value, onChange }: { value: Autonomy; onChange: (value: Autonomy) => void }) {
  return (
    <div class="seg" role="group" aria-label="自治档位">
      {(Object.keys(autonomyLabels) as Autonomy[]).map((id) => (
        <button key={id} type="button" class={id === value ? 'on' : ''} aria-pressed={id === value} onClick={() => onChange(id)}>
          {autonomyLabels[id]}
        </button>
      ))}
    </div>
  );
}

/** The projects something works in, the first ones by name and the rest as a number; `auto`: they are found as it goes
 *  (a text says what is known of them until then). */
export function ProjectTags({ dirs, auto, max = 2 }: { dirs: string[]; auto?: boolean | string; max?: number }) {
  if (!dirs.length) return auto ? <span class="proj-tags"><span class="proj-tag">{auto === true ? OPEN_PROJECT : auto}</span></span> : null;
  const more = dirs.length - max;
  return (
    <span class="proj-tags" title={dirs.join('、')}>
      {dirs.slice(0, max).map((dir) => <span key={dir} class="proj-tag">{projectName(dir)}</span>)}
      {more > 0 && <span class="proj-tag is-more">+{more}</span>}
    </span>
  );
}

/**
 * Which project the work is in, or which ones (`multi`). The list opens in the browser's top layer, so neither a
 * dialog nor a scrolled page cuts it off. A chosen project that is gone stays listed until it is taken out.
 * `auto` is given where the computer can choose by itself: what the button says while none is chosen here.
 */
export function ProjectPicker({ value, projects, multi, auto, disabled, onChange, onAdd }: {
  value: string[];
  projects: string[];
  multi: boolean;
  auto?: string;
  disabled?: boolean;
  onChange: (dirs: string[]) => void;
  onAdd?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState('');
  const host = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const gone = value.filter((dir) => !projects.includes(dir));
  const options = useMemo(() => [...gone, ...projects].filter((dir) => dir.toLowerCase().includes(filter.trim().toLowerCase())), [gone.join('|'), projects, filter]);
  const names = value.map((dir) => projectName(dir) + (projects.includes(dir) ? '' : '（不可用）'));
  const label = !value.length ? auto || '选择项目' : value.length === 1 ? names[0] : `${value.length} 个项目`;
  const all = projects.slice(0, MOST_PROJECTS);

  const close = (refocus: boolean) => {
    setOpen(false);
    setFilter('');
    if (refocus) trigger.current?.focus();
  };
  const choose = (dir: string) => {
    if (!multi) {
      onChange([dir]);
      return close(true);
    }
    onChange(value.includes(dir) ? value.filter((one) => one !== dir) : [...value, dir]);
  };

  useLayoutEffect(() => {
    const pop = menu.current;
    if (!open || !pop) return;
    const place = () => {
      const box = trigger.current!.getBoundingClientRect();
      const below = innerHeight - box.bottom - 14, above = box.top - 14;
      const up = below < 240 && above > below;
      pop.style.maxHeight = `${Math.min(auto ? 440 : 380, Math.max(120, up ? above : below))}px`;
      pop.style.left = `${Math.max(10, Math.min(box.left, innerWidth - pop.offsetWidth - 10))}px`;
      pop.style.top = `${up ? box.top - pop.offsetHeight - 6 : box.bottom + 6}px`;
    };
    const outside = (e: Event) => { if (!host.current?.contains(e.target as Node)) close(false); };
    pop.showPopover?.();
    place();
    (pop.querySelector<HTMLElement>('input') || pop.querySelector<HTMLElement>('.project-option.on') || pop.querySelector<HTMLElement>('.project-option'))?.focus({ preventScroll: true });
    addEventListener('resize', place);
    addEventListener('scroll', place, true);
    document.addEventListener('pointerdown', outside);
    document.addEventListener('focusin', outside);
    return () => {
      removeEventListener('resize', place);
      removeEventListener('scroll', place, true);
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('focusin', outside);
    };
  }, [open]);

  const onKey = (e: KeyboardEvent) => {
    if (!open || e.isComposing) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      close(true);
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const items = [...menu.current!.querySelectorAll<HTMLElement>('.project-option:enabled')];
      const at = items.indexOf(document.activeElement as HTMLElement);
      items[(at + (e.key === 'ArrowDown' ? 1 : at < 0 ? 0 : -1) + items.length) % items.length]?.focus();
    }
  };

  return (
    <div ref={host} class={`project-picker cselect${open ? ' is-open' : ''}`} onKeyDown={onKey}>
      <button ref={trigger} type="button" class="tool-select project-trigger" disabled={disabled} aria-haspopup="listbox" aria-expanded={open}
        aria-label={`项目：${names.join('、') || auto || '未选择'}`} title={names.join('、') || auto} onClick={() => (open ? close(false) : setOpen(true))}>
        <svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true">
          <path d="M2.8 6.2c0-.9.7-1.6 1.6-1.6h3.2l1.7 1.9h6.3c.9 0 1.6.7 1.6 1.6v6c0 .9-.7 1.6-1.6 1.6H4.4c-.9 0-1.6-.7-1.6-1.6z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
        </svg>
        <span class="project-label">{label}</span>
      </button>
      {open && (
        <div ref={menu} class="project-menu" popover="manual">
          {auto && (
            <button type="button" class={`project-option project-auto${value.length ? '' : ' on'}`} aria-pressed={!value.length}
              onClick={() => { onChange([]); close(true); }}>
              <span><strong>{AUTO_PROJECT}</strong><small>电脑结合项目名、目录和对话标题匹配，不明确时再选择</small></span>
              <span class="project-check is-one" aria-hidden="true">{value.length ? '' : '✓'}</span>
            </button>
          )}
          {multi && <p class="project-menu-note">可单选或多选（最多 {MOST_PROJECTS} 个）</p>}
          {multi && (
            <div class="project-menu-head">
              <span role="status">已选 {value.length} 个</span>
              <button type="button" class="link-btn" disabled={all.every((dir) => value.includes(dir))} onClick={() => onChange(all)}>
                {projects.length > MOST_PROJECTS ? `选前 ${MOST_PROJECTS} 个` : '全选'}
              </button>
              <button type="button" class="link-btn" disabled={!value.length} onClick={() => onChange([])}>清空</button>
            </div>
          )}
          {projects.length >= 7 && (
            <input type="search" class="cselect-search" aria-label="筛选项目" placeholder="筛选项目…" autoComplete="off" spellcheck={false}
              value={filter} onInput={(e) => setFilter(e.currentTarget.value)} />
          )}
          <div class="project-options" role="listbox" aria-label="项目" aria-multiselectable={multi}>
            {options.map((dir) => {
              const on = value.includes(dir), missing = !projects.includes(dir);
              return (
                <button key={dir} type="button" role="option" aria-selected={on} data-value={dir} class={`project-option${on ? ' on' : ''}`}
                  disabled={missing ? !multi : !on && multi && value.length >= MOST_PROJECTS} onClick={() => choose(dir)}>
                  <span class={multi ? 'project-check' : 'project-check is-one'} aria-hidden="true">{on ? '✓' : ''}</span>
                  <span>{dir}{missing ? '（不可用）' : ''}</span>
                </button>
              );
            })}
            {!options.length && <span class="cselect-empty" role="status">没有匹配的项目</span>}
          </div>
          {onAdd && <button type="button" class="link-btn project-add" onClick={() => { close(true); onAdd(); }}>添加文件夹…</button>}
        </div>
      )}
    </div>
  );
}

/** Older teams-only hosts require a fixed tools list and reject roster entries. */
export function leadPlan(features: string[], tools: string[], automatic: boolean, autonomy: Autonomy, rules = '') {
  const auto_roster = automatic && features.includes('teams-roster');
  const chosen = auto_roster ? tools.slice(0, 1) : tools;
  if (!chosen[0]) throw new Error('请选择领队');
  if (!auto_roster && chosen.length < 2) throw new Error('至少选一个执行成员');
  return {
    tools: chosen, rules: rules.trim(),
    ...(features.includes('teams-autonomy') ? { autonomy } : {}),
    ...(features.includes('teams-roster') ? {
      auto_roster,
      roster: chosen.map((tool, i) => ({ role: i ? `member-${i}` : 'leader', tool })),
    } : {}),
  };
}

/**
 * Begins a conversation: what to do is the main thing on the page; where (project), with which AI and how widely
 * it may work sit on one line above it. An AI that has a chat mode is begun as a chat (it can be shown on its own
 * screen later); one that has none runs on its screen. "Agent 代理任务" gives the work to several AIs instead.
 */
export function NewThread({ draft, onBack, device, dir: initialDir, onAddProject, onStarted, onTeamStarted }: Props) {
  const features = device?.features || [];
  const workspaces = device?.workspaces || [];
  const tools = (device?.tools || []).filter((t) => t !== 'shell' && toolPolicy.visible(device, t));
  const chatTools = tools.filter((t) => isChatTool(t, features));
  const teamTools = teamToolsFor(device);
  const params = features.includes('chat-params');
  const roster = features.includes('teams-roster');
  const teams = features.includes('teams') && teamTools.length >= (roster ? 1 : 2);

  const saved = draft.current;
  const [selectedDirs, setDirs] = useState<string[]>(() => {
    const first = initialDir || saved?.dir || workspaces[0];
    return saved?.dirs?.length && saved.dirs[0] === first ? saved.dirs : first ? [first] : [];
  });
  const [selected, setTool] = useState(saved?.tool || '');
  const tool = tools.includes(selected) ? selected : tools.includes('claude') ? 'claude' : tools[0] || '';
  const [text, setText] = useState(saved?.text || '');
  const { attempt, startTeam, duplicate, setDuplicate } = useTeamStart(text, device, saved?.teamAttempt);
  const [model, setModel] = useState(saved?.model || '');
  const [depth, setEffort] = useState(saved?.effort || '');
  const [requestedMode, setMode] = useState<Mode | undefined>(saved?.mode);
  const limit = device?.max_mode === 'read' || device?.max_mode === 'edit' ? device.max_mode : 'full';
  const allowed = (id: Mode) => id === 'read' || limit === 'full' || id === limit;
  const mode = requestedMode && allowed(requestedMode) ? requestedMode : limit;
  // Remember a tighter limit even if the computer later raises it.
  useEffect(() => {
    if (params && mode !== requestedMode) setMode(mode);
  }, [params, mode, requestedMode]);
  const [worktree, setWorktree] = useState(saved?.worktree || false);
  const [branch, setBranch] = useState(saved?.branch || '');
  const [catalog, setCatalog] = useState<Record<string, ToolModelOption[]>>({});
  const [wantTeam, setTogether] = useState(saved?.together || false);
  const together = wantTeam && teams;
  const automatic = teamTools.filter((t) => toolPolicy.automatic(device, t));
  const [advanced, setAdvanced] = useState(saved?.advanced ?? false);
  const needsMembers = !roster || !automatic.length;
  const expanded = advanced || needsMembers;
  const [teamMode, setTeamMode] = useState<TeamMode>(saved?.teamMode || 'lead');
  const multi = together && teamMode === 'lead' && features.includes('teams-multi-dir');
  const canAuto = together && teamMode === 'lead' && autoProjects(features);
  // until a project is chosen here, the computer finds it from the goal; the other ways of working need one
  const [autoDir, setAutoDir] = useState(saved?.autoDir ?? true);
  const auto = canAuto && autoDir;
  const dirs = auto ? [] : multi ? selectedDirs : selectedDirs.slice(0, 1);
  const dir = dirs[0] || '';
  const projectMissing = dirs.some((one) => !workspaces.includes(one));
  const [selectedLeader, setLeader] = useState(saved?.leader || '');
  useLayoutEffect(() => setDuplicate(undefined), [selectedDirs, wantTeam, teamMode, autoDir]);
  const [autoRoster, setAutoRoster] = useState(saved?.autoRoster ?? true);
  const automaticRoster = roster && autoRoster;
  const [autonomy, setAutonomy] = useState<Autonomy>(saved?.autonomy || 'auto');
  const [rules, setRules] = useState(saved?.rules || '');
  const [selectedMembers, setMembers] = useState(saved?.members);
  const [selectedWriter, setWriter] = useState(saved?.writer || '');
  const [selectedReviewer, setReviewer] = useState(saved?.reviewer || '');
  const [selectedReviewers, setReviewers] = useState(saved?.reviewers);
  const [rounds, setRounds] = useState(saved?.rounds || 3);
  const flexibleRounds = teamMode === 'panel' || (teamMode === 'review' && features.includes('teams-flex-rounds'));
  const [selectedRacers, setRacers] = useState(saved?.racers);
  const leader = teamTools.includes(selectedLeader) ? selectedLeader : automatic[0] || '';
  const writer = teamTools.includes(selectedWriter) ? selectedWriter : automatic[0] || '';
  const reviewer = teamTools.includes(selectedReviewer) ? selectedReviewer : automatic[1] || '';
  const available = (t: string) => teamTools.includes(t);
  const members = selectedMembers?.filter(available) ?? automatic.filter((t) => t !== leader).slice(0, 1);
  const reviewers = selectedReviewers?.filter(available) ?? [...automatic.slice(1), ...automatic.slice(0, 1)].slice(0, 2);
  const racers = selectedRacers?.filter(available) ?? automatic.slice(0, 2);
  const crew = [leader, ...members.filter((m) => m !== leader)];
  const summary = teamMode === 'compare' ? `并行比稿 · ${racers.length} 个 AI`
    : teamMode === 'panel' ? `会审 · ${reviewers.length} 位审查员 · 最多 ${rounds} 轮`
    : teamMode === 'review' ? `写审 · 最多 ${flexibleRounds ? rounds : 3} 轮`
    : [selectedLeader && `领队 ${toolLabel(leader)}`, !automaticRoster && `手动分工 · ${crew.length} 个 AI`,
      rules.trim() && '已设分工偏好'].filter(Boolean).join(' · ');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const blocked = projectMissing ? PROJECT_UNAVAILABLE
    : together && teamMode === 'panel' && !features.includes('teams-panel') ? '当前电脑不支持会审，请重新选择方式' : '';
  const chooseDirs = (next: string[]) => {
    setAutoDir(canAuto && !next.length);
    if (next.length || !canAuto) setDirs(next);
    setProblem('');
  };
  const resetPlan = () => {
    setTeamMode('lead');
    setLeader('');
    setMembers(undefined);
    setAutoRoster(true);
    setRules('');
    setWriter('');
    setReviewer('');
    setReviewers(undefined);
    setRacers(undefined);
    setRounds(3);
    setProblem('');
  };
  const box = useRef<HTMLTextAreaElement | null>(null);
  const lastLoadedAt = useRef(0);
  const refreshModels = (force = false, target = '') => {
    if (!params && !features.includes('teams-models')) return;
    fetchTeamModels(force, target)
      .then((next) => {
        lastLoadedAt.current = Date.now();
        setCatalog((old) => ({ ...old, ...next }));
      })
      .catch(() => { if (target) setProblem('未读到模型，请检查连接并更新电脑端和中转'); });
  };

  useEffect(() => {
    if (initialDir && initialDir !== selectedDirs[0]) setDirs([initialDir]);
  }, [initialDir]);
  useEffect(() => {
    if (!selectedDirs.length && workspaces[0]) setDirs([workspaces[0]]);
  }, [workspaces.join('|')]);
  useEffect(() => {
    box.current?.focus();
  }, []);
  useEffect(() => {
    if (!params) return;
    refreshModels(false);
    const onFocus = () => {
      if (Date.now() - lastLoadedAt.current > 3000) refreshModels(false);
    };
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [params]);
  const chooseTool = (next: string) => {
    const target = toolPolicy.selected(device, next);
    if (target) refreshModels(false, target);
    if (next === tool) return;
    setTool(next);
    setModel('');
    setEffort('');
  };
  useEffect(() => {
    const list = catalog[tool] || [];
    if (model && list.length > 0 && !list.some((m) => m.id === model)) {
      setModel('');
      setEffort('');
    }
  }, [catalog, tool, model]);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(Math.max(el.scrollHeight, 120), 360)}px`;
  }, [text]);

  const asChat = chatTools.includes(tool);
  const models = catalog[tool] || [];
  const defaultModel = models.find((m) => m.isDefault);
  const activeEntry = models.find((m) => (model ? m.id === model : m.isDefault));
  const efforts = activeEntry?.efforts || (tool === 'claude' || tool === 'codex' ? ['low', 'medium', 'high'] : []);

  const effort = efforts.includes(depth) ? depth : '';
  useEffect(() => {
    if (depth && activeEntry && !effort) setEffort('');
  }, [activeEntry, depth, effort]);
  // Keep drafts in this console window only. Opening the overview unmounts this component.
  useLayoutEffect(() => {
    draft.current = {
      dir: selectedDirs[0] || '', dirs: selectedDirs, autoDir, tool, text, model, effort: depth, mode: device && params ? mode : requestedMode, worktree, branch,
      together: wantTeam, teamMode, advanced, teamAttempt: attempt.current, rounds, leader: selectedLeader, writer, reviewer, autoRoster, autonomy, rules,
      members: selectedMembers, reviewers: selectedReviewers, racers: selectedRacers,
    };
  });

  const start = async (separate = false) => {
    if (busy || blocked) return;
    if (!dir && !auto) {
      setProblem('先选一个项目');
      return;
    }
    setBusy(true);
    setProblem('');
    try {
      if (together) {
        const goal = text.trim();
        if (!goal) throw new Error('写下要几个 AI 一起完成什么');
        if (duplicate && !separate) {
          await supplement(duplicate.id, goal);
          draft.current = null;
          onTeamStarted(duplicate.id);
          return;
        }
        const chosen =
          teamMode === 'panel' ? [writer, ...reviewers] : teamMode === 'review' ? [writer, reviewer] : teamMode === 'lead' ? crew : racers;
        if (chosen.some((t) => !t)) throw new Error('请选择 AI 工具');
        if (teamMode === 'compare' && chosen.length < 2) throw new Error('比稿至少选 2 个 AI');
        if (teamMode === 'panel' && reviewers.length < 2) throw new Error('请选择 2 至 3 个审查工具');
        const team = await startTeam({
          mode: teamMode, ...projectFields(dirs, auto), goal,
          ...(teamMode === 'lead' ? leadPlan(features, chosen, automaticRoster, autonomy, rules) : { tools: chosen }),
          ...(flexibleRounds ? { rounds } : teamMode === 'review' ? { rounds: 3 } : {}),
        }, separate);
        if (!team) { setBusy(false); return; }
        draft.current = null;
        onTeamStarted(team.id);
        return;
      }
      if (!tool) throw new Error('这台电脑上还没有可用的 AI 工具');
      const terminal = await act.begin({
        tool,
        dir,
        text: asChat ? text.trim() : '',
        screen: !asChat,
        ...(params ? { model, effort, mode } : {}),
        worktree: worktree && features.includes('worktree'),
        branch: branch.trim(),
      });
      draft.current = null;
      onStarted(terminal);
    } catch (err: any) {
      const reason = err?.message || '';
      if (!navigator.onLine || /failed to fetch|networkerror|load failed/i.test(reason)) {
        setProblem('连接中断，请检查网络后重试');
      } else if (/ENOENT|CreateProcess error=2\b/i.test(reason)) {
        setProblem(`找不到 ${toolLabel(tool)}，请在电脑上检查安装和命令路径`);
      } else {
        setProblem(/^(?:\w*Error:|Traceback)|\n\s*at /i.test(reason) ? '启动失败，请在电脑上检查工具后重试' : reason || '启动失败，请重试');
      }
      setBusy(false);
    }
  };

  const projectOptions = [
    ...workspaces.map((w) => ({ value: w, label: w, sub: device?.projects?.find((p) => p.name === w)?.path })),
    { value: ADD, label: '添加文件夹…' },
  ];
  const toolOptions = tools.map((t) => ({
    value: t,
    label: [toolLabel(t), toolPolicy.summary(device, t)].filter(Boolean).join(' · '),
    sub: chatTools.includes(t) ? undefined : '在终端里运行',
    badge: toolMeta(t).mono,
    badgeStyle: toolBadgeStyle(t),
  }));

  const toggleIn = (list: string[], t: string, set: (v: string[]) => void, most: number) =>
    set(list.includes(t) ? list.filter((x) => x !== t) : [...list, t].slice(-most));

  return (
    <main class="new-page">
      <div class="new-inner">
        <div class="new-head-row">
          <button type="button" class="link-btn new-back" onClick={onBack}>
            ← 返回任务
          </button>
        </div>
        <h1 class="new-title">新任务</h1>
        <div class="new-line">
          <div class="new-field">
            <span>项目</span>
            {(multi || canAuto) && workspaces.length ? (
              <ProjectPicker multi={multi} auto={canAuto ? autoProjectLabel(text, workspaces) : undefined} value={dirs} projects={workspaces}
                onAdd={onAddProject} onChange={chooseDirs} />
            ) : workspaces.length ? (
              <SelectPopover
                label="项目"
                value={dir}
                placeholder={projectMissing ? `${dir}（不可用）` : undefined}
                options={projectOptions}
                onChange={(v) => {
                  if (v === ADD) return onAddProject();
                  chooseDirs([v]);
                }}
              />
            ) : (
              <button type="button" class="btn quiet" onClick={onAddProject}>
                添加项目文件夹
              </button>
            )}
          </div>
          {!together && tools.length > 0 && (
            <label class="new-field">
              <span>AI</span>
              <SelectPopover label="AI 工具" value={tool} options={toolOptions} onChange={chooseTool} />
            </label>
          )}
          {teams && (
            <div class="new-field">
              <span>方式</span>
              <div class="seg">
                <button type="button" class={!together ? 'on' : ''} onClick={() => setTogether(false)}>
                  一个 AI
                </button>
                <button type="button" class={together ? 'on' : ''} onClick={() => setTogether(true)}>
                  多个 AI
                </button>
              </div>
            </div>
          )}
          {together && teamMode === 'lead' && features.includes('teams-autonomy') && (
            <div class="new-field">
              <span>自治档位</span>
              <AutonomyPicker value={autonomy} onChange={setAutonomy} />
            </div>
          )}
        </div>

        <form
          class="new-box"
          onSubmit={(e) => {
            e.preventDefault();
            start();
          }}
        >
          {asChat || together ? (
            <textarea
              ref={box}
              value={text}
              maxLength={together ? 4000 : undefined}
              aria-label={together ? '任务目标' : '对话内容'}
              placeholder={together ? '写下一句话目标，也可以补充要求和验收标准' : `要 ${toolLabel(tool)} 做什么（可以先不写，直接开始）`}
              onInput={(e) => setText((e.target as HTMLTextAreaElement).value)}
              onKeyDown={(e) => {
                if (!e.isComposing && e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                  e.preventDefault();
                  start();
                }
              }}
            />
          ) : !tool ? (
            <div class="new-screen-note" role="status">
              {device?.online ? '未检测到 AI 工具，请在电脑上安装后刷新' : '请先连接电脑'}
            </div>
          ) : (
            <div class="new-screen-note">{toolLabel(tool)} 没有对话方式，会在它自己的终端界面里开始。</div>
          )}

          {!together && tool && (
            <div class="new-opts">
              {params && (
                <div class="seg small" title="它能改动多少">
                  {(
                    [
                      ['full', '完整权限'],
                      ['edit', '自动改文件'],
                      ['read', '只读'],
                    ] as const
                  ).map(([id, label]) => (
                    <button key={id} type="button" class={mode === id ? 'on' : ''} disabled={!allowed(id)}
                      title={allowed(id) ? undefined : '超出电脑允许的权限'} onClick={() => setMode(id)}>
                      {label}
                    </button>
                  ))}
                </div>
              )}
              {params && models.length > 0 && (
                <SelectPopover
                  compact
                  label="模型"
                  value={model}
                  options={[
                    { value: '', label: defaultModel ? `默认模型 · ${defaultModel.label || defaultModel.id}` : '默认模型' },
                    ...models.map((m) => ({ value: m.id, label: m.label || m.id })),
                  ]}
                  onOpen={() => refreshModels(false, toolPolicy.selected(device, tool))}
                  onChange={setModel}
                />
              )}
              {params && asChat && features.includes('teams-models') && (
                <button type="button" class="btn" onClick={() => refreshModels(true, toolPolicy.selected(device, tool))}>刷新模型</button>
              )}
              {params && efforts.length > 0 && (
                <SelectPopover
                  compact
                  label="思考深度"
                  value={effort}
                  options={[{ value: '', label: '默认思考深度' }, ...efforts.map((e) => ({ value: e, label: `思考 ${e}` }))]}
                  onChange={setEffort}
                />
              )}
              {features.includes('worktree') && (
                <label class="check" title="在独立的 Git 工作区里改动，不影响项目目录，做完再合并">
                  <input type="checkbox" checked={worktree} onChange={() => setWorktree((v) => !v)} />
                  <span>独立工作区</span>
                </label>
              )}
              {worktree && (
                <input
                  class="new-branch"
                  type="text"
                  placeholder="分支名（可不填）"
                  value={branch}
                  onInput={(e) => setBranch((e.target as HTMLInputElement).value)}
                />
              )}
            </div>
          )}

          {(blocked || problem) && <div class="banner bad" role="alert">{blocked || problem}</div>}

          {duplicate && <strong>好像在说「{duplicate.title}」</strong>}
          <div class="new-foot">
            <span class="muted small">{asChat || together ? 'Ctrl+Enter 开始' : ''}</span>
            <span class="grow" />
            <button type="button" class="btn quiet" onClick={() => { draft.current = null; onBack(); }}>
              取消
            </button>
            {duplicate && <button type="button" class="link-btn" disabled={busy} onClick={() => void start(true)}>仍然新建</button>}
            <button type="submit" class="btn primary" disabled={busy || !!blocked || (!dir && !auto) || (!together && !tool)}>
              {busy ? '正在开始…' : duplicate ? '补充到原任务' : '开始'}
            </button>
          </div>
        </form>

        {together && !needsMembers && (
          <div class="team-advanced-row">
            <button type="button" class="team-advanced" aria-expanded={expanded} onClick={() => setAdvanced(!advanced)}>
              <span>{!expanded && summary ? `高级方式 · 已选：${summary}` : <>高级方式（写审 / {features.includes('teams-panel') && '会审 / '}比稿 / 手动指定成员）</>}</span>
              <span aria-hidden="true">{expanded ? '▾' : '▸'}</span>
            </button>
            {!expanded && summary && (
              <button type="button" class="btn quiet small team-reset" disabled={busy} onClick={resetPlan}>恢复自动分工</button>
            )}
          </div>
        )}
        {together && expanded && (
          <div class="team-plan">
            <div class="team-mode-bar">
              <div class="seg">
                {(
                  [
                    ['lead', '分工', '领队拆分任务，成员各做一部分'],
                    ['review', '写审', '一个写，一个审，轮流改到通过'],
                    ['panel', '会审', '按相同要求独立审查，主笔汇总修改后自动复审'],
                    ['compare', '比稿', '几个 AI 各做一版，比较后选用'],
                  ] as Array<[TeamMode, string, string]>
                ).filter(([id]) => id !== 'panel' || features.includes('teams-panel')).map(([id, label, hint]) => (
                  <button key={id} type="button" class={teamMode === id ? 'on' : ''} title={hint} onClick={() => setTeamMode(id)}>
                    {label}
                  </button>
                ))}
              </div>
              <span class="team-mode-hint">
                {teamMode === 'lead'
                  ? '领队拆分任务，成员各做一部分'
                  : teamMode === 'panel' ? '选 2 至 3 个工具独立审查，主笔按授权修改后自动复审'
                  : teamMode === 'review'
                    ? '一个写，一个审，轮流改到通过'
                    : '几个 AI 各做一版，比较后选用'}
              </span>
            </div>
            {teamMode === 'lead' && (
              <div class="team-row">
                <span class="team-k">领队</span>
                <ToolChips device={device} tools={teamTools} on={[leader]} pick={(t) => setLeader(t)} />
                <span class="team-k">成员</span>
                <div class="crew-options">
                  {roster && (
                    <label class="check">
                      <input type="checkbox" checked={autoRoster} onChange={() => setAutoRoster(!autoRoster)} />
                      自动组队
                    </label>
                  )}
                  {!automaticRoster && (
                    <ToolChips
                      device={device}
                      tools={teamTools.filter((t) => t !== leader)}
                      on={members}
                      pick={(t) => toggleIn(members.filter((m) => m !== leader), t, setMembers, 3)}
                    />
                  )}
                </div>
                <label class="field team-rules">
                  <span>分工偏好 / 验收要求（选填）</span>
                  <input type="text" maxLength={1000} value={rules} placeholder="例如，开发和测试分开，交付时附测试结果和回滚点"
                    onInput={(e) => setRules(e.currentTarget.value)} />
                </label>
              </div>
            )}
            {(teamMode === 'panel' || teamMode === 'review') && (
              <div class="team-row">
                <span class="team-k">{teamMode === 'panel' ? '主笔' : '写'}</span>
                <ToolChips device={device} tools={teamTools} on={[writer]} pick={setWriter} />
                <span class="team-k">{teamMode === 'panel' ? '只读审查' : '审'}</span>
                {teamMode === 'panel'
                  ? <ToolChips device={device} tools={teamTools} on={reviewers} pick={(t) => toggleIn(reviewers, t, setReviewers, 3)} />
                  : <ToolChips device={device} tools={teamTools} on={[reviewer]} pick={setReviewer} />}
                {flexibleRounds && (
                  <>
                    <span class="team-k">最多轮数</span>
                    <div class="seg">
                      {[1, 2, 3, 5, 10].map(n => <button key={n} type="button" class={rounds === n ? 'on' : ''} aria-pressed={rounds === n} onClick={() => setRounds(n)}>{n} 轮</button>)}
                    </div>
                  </>
                )}
              </div>
            )}
            {teamMode === 'compare' && (
              <div class="team-row">
                <span class="team-k">参与</span>
                <ToolChips device={device} tools={teamTools} on={racers} pick={(t) => toggleIn(racers, t, setRacers, 3)} />
              </div>
            )}
          </div>
        )}
      </div>
    </main>
  );
}

export function ToolChips({ device, tools, on, pick }: { device: DeviceInfo | null; tools: string[]; on: string[]; pick: (t: string) => void }) {
  return (
    <span class="chips">
      {tools.map((t) => (
        <button key={t} type="button" aria-pressed={on.includes(t)} class={`chip${on.includes(t) ? ' on' : ''}`} onClick={() => pick(t)}>
          <span class="tool-mark tiny" style={toolBadgeStyle(t)}>
            {TOOL_CATALOG[t]?.mono || t}
          </span>
          {[toolLabel(t), toolPolicy.summary(device, t)].filter(Boolean).join(' · ')}
        </button>
      ))}
    </span>
  );
}
