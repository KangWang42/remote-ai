import { createContext, type ComponentChildren } from 'preact';
import { useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import { opId, terminalOp, workAction } from '../runtime/api';
import { followAddress, followUp } from '../runtime/followUp';
import { Dialog } from './Dialog';
import { pickHealthyPeerTool, remainingLabel, summarizeAllQuotas } from '../runtime/quota';
import { formatExactTime, formatRelativeTime, getRecencyTier } from '../runtime/time';
import { formatNextDue, formatTimingRule, timingItem } from '../runtime/timing';
import { useAutomations } from '../runtime/useAutomations';
import { PagedGrid } from './PagedGrid';
import { canArchive, canEnd, canStop, isChatTool, runtimeLabel, teamToolsFor, type Thread, type ThreadModel } from '../runtime/threads';
import {
  autoProjectLabel,
  autoProjects,
  autoRobotProjects,
  autonomyLabels,
  projectFields,
  projectsOf,
  teamAnswerFields,
  teamNeedsAttention,
  toolPolicy,
  toolBadgeStyle,
  toolLabel,
  toolMeta,
  type Autonomy,
  type ChainEntry,
  type DeviceInfo,
  type RobotEntry,
  type ScheduleEntry,
  type TeamCardEntry,
} from '../runtime/types';
import { ChainDialog, ScheduleDialog, automatableThreads } from './AutomationModals';
import { RobotDialog, Robots, atWork, manyProjects } from './Robots';
import { leadPlan, PROJECT_UNAVAILABLE, ProjectPicker, ProjectTags, useTeamStart } from './NewThread';

export type HomeView = 'all' | 'history' | 'attention' | 'running' | 'hub';

interface Props {
  device: DeviceInfo | null;
  connected: boolean;
  model: ThreadModel;
  view: HomeView;
  picked: Record<string, boolean>;
  onView: (view: HomeView) => void;
  onOpen: (t: Thread) => void;
  onPick: (t: Thread, range: boolean, order?: string[]) => void;
  onPickMany: (keys: string[]) => void;
  onClearPicked: () => void;
  onBatchAction: (action: 'stop' | 'read' | 'archive' | 'end', threads: Thread[]) => void;
  onMenu: (t: Thread, e: MouseEvent) => void;
  onOpenTeam: (card: TeamCardEntry) => void;
  onNew: (dir?: string) => void;
  onNewTeam: (dir?: string) => void;
  onAddProject: () => void;
  onSettings?: () => void;
  onSeenAll?: () => void;
  onToast?: (text: string, bad?: boolean) => void;
  onChanged?: () => void;
}

const NEED_STATUS: Record<string, { label: string; cls: string }> = {
  confirm: { label: '等你确认', cls: 'st-bad' },
  failed: { label: '出错了', cls: 'st-bad' },
  done: { label: '已完成', cls: 'st-good' },
};

const TEAM_MODE: Record<string, string> = { lead: '分工', review: '写审', panel: '会审', compare: '多方比稿', discuss: '讨论' };
const TEAM_STATE: Record<string, { label: string; cls: string; pulse?: boolean }> = {
  running: { label: '进行中', cls: 'st-busy', pulse: true },
  choose: { label: '待选方案', cls: 'st-bad' },
  paused: { label: '已暂停', cls: 'st-idle' },
  done: { label: '已完成', cls: 'st-good' },
  stopped: { label: '已停止', cls: 'st-idle' },
  failed: { label: '出错', cls: 'st-bad' },
};

const robotRank = (robot: RobotEntry) => atWork(robot) ? 2 : robot.on ? 1 : 0;

const robotActive = (r: RobotEntry) => r.on || atWork(r);
const robotPending = (r: RobotEntry) => r.state === 'confirm' || r.last?.state === 'failed';
const TaskContext = createContext<ReturnType<typeof useAutomations> | null>(null);

/** One snapshot per computer, including when the dialog saves from an open chat. */
export function TaskProvider({ device, online, home, children }: {
  device: DeviceInfo | null; online: boolean; home: boolean; children: ComponentChildren;
}) {
  const tasks = useAutomations(device, online);
  const wasHome = useRef(home);
  useEffect(() => {
    if (home && !wasHome.current) void tasks.reload();
    wasHome.current = home;
  }, [home, tasks.reload]);
  return <TaskContext.Provider value={tasks}>{children}</TaskContext.Provider>;
}

export function useRobotStatus() {
  const { robots } = useContext(TaskContext)!;
  return { active: robots.filter(robotActive).length, pending: robots.some(robotPending) };
}

const templates = [
  { name: '全局跟进', mode: 'lead', autonomy: 'auto', prefix: '查看本机所有正在进行的对话和任务进展，汇总卡点并帮我接着推进。重点：' },
  { name: '多项目并行', mode: 'lead', autonomy: 'auto', prefix: '同时跟进多个项目，按项目拆分推进并分别汇总结果：\n' },
  { name: '多线开发', mode: 'lead', autonomy: 'auto', prefix: '请并行开发以下功能，补齐测试并汇总改动、证据、回滚点和未验证项。\n' },
  { name: '文档审查', mode: 'lead', autonomy: 'semi', prefix: '请分别审查内容、证据和表述，列出原文位置与修改建议，等我确认后再改。\n' },
  { name: '好价巡检', mode: 'robot', autonomy: 'auto', prefix: '请定时巡检以下目标，发现好价或状态变化时附来源和时间提醒我。\n' },
] as const;
type DispatchMode = 'lead' | 'single' | 'robot';

/** Keep the dialog mounted while closed so a failed draft retains its operation ID. */
export function QuickDispatch({ device, model, online, dialog, onOpenTeam, onStarted, onSaved }: {
  dialog?: { open: boolean; project?: string; close: () => void };
  device: DeviceInfo;
  model: ThreadModel;
  online: boolean;
  onOpenTeam: Props['onOpenTeam'];
  onStarted: (terminal: string) => void;
  onSaved: (message: string) => void;
}) {
  const { reload } = useContext(TaskContext)!;
  // undefined until something is chosen: the computer finds the projects from the words, or, where it cannot or one AI
  // is to do it, the open conversation's project stands in (`pinned` once something is written)
  const [picked, setPicked] = useState<string[]>();
  const [pinned, setPinned] = useState('');
  const [selected, setSelected] = useState('');
  const [leader, setLeader] = useState('');
  const chatAttempt = useRef<{ payload: string; id: string }>();
  const [mode, setMode] = useState<DispatchMode>('lead');
  const [autonomy, setAutonomy] = useState<Autonomy>('auto');
  const [text, setText] = useState('');
  const { startTeam } = useTeamStart(text);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [scheduling, setScheduling] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);

  const features = device.features || [];
  const chats = (device.tools || []).filter((t) => isChatTool(t, features) && toolPolicy.visible(device, t));
  const available = teamToolsFor(device);
  const chosenLeader = available.includes(leader) ? leader : '';
  const teamTools = [
    ...(chosenLeader ? [chosenLeader] : []),
    ...available.filter((t) => t !== chosenLeader && toolPolicy.automatic(device, t)),
  ];
  const canLead = features.includes('teams') && teamTools.length >= (features.includes('teams-roster') ? 1 : 2);
  const canSchedule = features.includes('robots') && chats.length > 0;
  const single = mode === 'single' || (mode === 'lead' && !canLead);
  const showAutonomy = !single && features.includes(mode === 'robot' ? 'robots-v2' : 'teams-autonomy');
  const tool = chats.includes(selected) ? selected : chats.find((t) => toolPolicy.automatic(device, t)) || '';

  const projects = device.workspaces || [];
  const preferred = dialog?.project || '';
  const fallback = projects.includes(preferred) ? preferred : projects[0] || '';
  const multi = !single && (mode === 'robot' ? manyProjects(features) : features.includes('teams-multi-dir'));
  const canAuto = !single && (mode === 'robot' ? autoRobotProjects(features) : autoProjects(features));
  const auto = canAuto && !picked?.length;
  const standing = pinned || fallback;
  const chosen = auto ? [] : picked ?? (standing ? [standing] : []);
  const dirs = multi ? chosen : chosen.slice(0, 1);
  const projectMissing = dirs.some((dir) => !projects.includes(dir));
  const address = mode !== 'robot' ? followAddress(text) : null;
  const idle = !online || (!projects.length && !dirs.length);
  const blocked = !online ? '电脑离线，连接后可派任务' : address ? '' : idle ? '请先添加项目文件夹' : !dirs.length && !auto ? '请选择项目'
    : single && !chats.length ? '没有可用的对话工具' : mode === 'robot' && !canSchedule ? '当前电脑不支持自动任务' : '';
  const disabled = busy || !!blocked || !text.trim() || (!address && (projectMissing || (single && !tool)));
  const error = !address && projectMissing ? PROJECT_UNAVAILABLE : problem;

  // Pin the default once there is a draft. Opening an empty dialog in a new chat follows that chat.
  useLayoutEffect(() => {
    if (!auto && !picked && !pinned && fallback && (!dialog || text)) setPinned(fallback);
    if (projectMissing && scheduling) setScheduling(false);
  }, [!!dialog, text, auto, picked, pinned, fallback, projectMissing, scheduling]);
  useLayoutEffect(() => {
    if (dialog?.open && !scheduling) input.current?.focus();
  }, [dialog?.open, scheduling]);
  if (dialog && !dialog.open) return text ? <span hidden data-console-idle={busy ? 'busy' : 'keep'} /> : null;

  const finish = () => {
    setText('');
    chatAttempt.current = undefined;
    if (dialog) {
      setPicked(undefined);
      setPinned('');
      setLeader('');
      setMode('lead');
      setAutonomy('auto');
      dialog.close();
    }
  };
  const submit = async () => {
    if (disabled || scheduling) return;
    const goal = text.trim();
    setProblem('');
    if (mode === 'robot') return setScheduling(true);
    setBusy(true);
    try {
      if (address) {
        await followUp(address, model, device);
        finish();
        void reload();
        onSaved('已发送到原目标');
      } else if (single) {
        const payload = JSON.stringify([dirs[0], tool, goal]);
        if (chatAttempt.current?.payload !== payload) chatAttempt.current = { payload, id: opId() };
        const { terminal } = await terminalOp({ id: chatAttempt.current.id, action: 'start', history: false, form: 'chat', dir: dirs[0], tool, text: goal });
        finish();
        onStarted(terminal);
      } else {
        const team = await startTeam({ mode: 'lead', goal, ...projectFields(dirs, auto), ...leadPlan(features, teamTools.slice(0, 4), true, autonomy) });
        finish();
        onOpenTeam(team);
      }
    } catch (err: any) {
      setProblem(err?.message || '没有派出，请重试');
    } finally {
      setBusy(false);
    }
  };
  const fill = (template: (typeof templates)[number]) => {
    const old = templates.find((item) => text.startsWith(item.prefix));
    const next = template.prefix + text.slice(old?.prefix.length || 0);
    if (next.length > 4000) return setProblem('添加模板后超过 4000 字，请精简任务内容');
    setProblem('');
    setText(next);
    setMode(template.mode);
    setAutonomy(template.autonomy);
    input.current?.focus();
  };

  const scheduleDialog = scheduling && !projectMissing && (
    <RobotDialog device={device} editing={null} initial={{ ...projectFields(dirs, auto), text: text.trim(), ...(showAutonomy ? { autonomy } : {}) }}
      onClose={() => setScheduling(false)} onSaved={(message) => { setScheduling(false); finish(); void reload(); onSaved(message); }} />
  );
  const form = (
    <section class="quick-dispatch" aria-label="派任务" data-console-idle={busy ? 'busy' : text ? 'keep' : undefined}
      onKeyDown={(e) => {
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) {
          e.preventDefault();
          void submit();
        }
      }}>
      <div class="dispatch-card">
        <textarea ref={input} rows={dialog ? 4 : 3} maxLength={4000} aria-label="任务内容" disabled={busy || idle}
          placeholder="要 Agent 完成什么？也可输入「继续对话“标题”，补充要求」" value={text} onInput={(e) => {
            setText(e.currentTarget.value);
            setProblem('');
          }} />
        <fieldset class="dispatch-options" disabled={busy || idle}>
          <ProjectPicker multi={multi} auto={canAuto ? autoProjectLabel(text, projects) : undefined} value={dirs} projects={projects} disabled={busy || idle}
            onChange={(next) => { setPicked(canAuto && !next.length ? undefined : next); setProblem(''); }} />
          <select class="tool-select" aria-label="执行方式" value={mode} onChange={(e) => setMode(e.currentTarget.value as DispatchMode)}>
            <option value="lead">立即执行</option>
            <option value="robot" disabled={!canSchedule}>定时巡检</option>
            <option value="single">单 AI</option>
          </select>
          {showAutonomy && (
            <select class="tool-select" aria-label="自治档位" value={autonomy} onChange={(e) => setAutonomy(e.currentTarget.value as Autonomy)}>
              {Object.entries(autonomyLabels).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
            </select>
          )}
          {single && (
            <select class="tool-select" aria-label="AI 工具" value={tool} onChange={(e) => setSelected(e.currentTarget.value)}>
              {!tool && <option value="">选择 AI</option>}
              {chats.map((t) => <option value={t} key={t}>{toolLabel(t)}</option>)}
            </select>
          )}
          {mode === 'lead' && canLead && (
            <select class="tool-select" aria-label="指定领队" value={chosenLeader} onChange={(e) => setLeader(e.currentTarget.value)}>
              <option value="">自动选领队</option>
              {available.map((t) => <option value={t} key={t}>{toolLabel(t)}</option>)}
            </select>
          )}
          <button type="button" class="btn primary" title="Ctrl+Enter" disabled={disabled} onClick={submit}>
            {busy ? '正在派出…' : address ? '发送到原目标' : mode === 'robot' ? '设置时间' : '派给 Agent'}
          </button>
        </fieldset>
      </div>
      {error ? <span class="dispatch-note auto-bad" role="alert">{error}</span> : address ?
        <span class="dispatch-note" role="status">{address.kind === 'invalid' ? '请核对目标编号或标题引号' : `跟进「${address.value}」，沿用原项目和执行方式`}</span> : blocked || (mode === 'lead' && single) ?
        <span class="dispatch-note" role="status">{blocked || '当前无法自动组队，将新建单 AI 对话'}</span> : null}
      <div class="dispatch-templates" role="group" aria-label="常用模板">
        {templates.filter((t) => t.name !== '多项目并行' || features.includes('teams-multi-dir') || autoProjects(features)).map((t) => (
          <button type="button" class="dispatch-template" key={t.name} disabled={busy || idle || (t.mode === 'robot' && !canSchedule)}
            onClick={() => fill(t)}>{t.name}</button>
        ))}
      </div>
    </section>
  );
  if (!dialog) return <>{form}{scheduleDialog}</>;
  return scheduleDialog || <Dialog title="派任务" wide onClose={dialog.close}>{form}</Dialog>;
}

/** What a conversation is doing; nothing for one that only lies saved, whose time says the rest. */
function threadStatus(t: Thread): { label: string; cls: string; pulse?: boolean } | null {
  if (t.waitingTask) return { label: '子任务等待确认', cls: NEED_STATUS.confirm.cls };
  if (t.activeTasks) return { label: `${t.activeTasks} 个子任务进行中`, cls: 'st-busy', pulse: true };
  if (t.needs && NEED_STATUS[t.needs]) return NEED_STATUS[t.needs];
  if (t.busy) return { label: '正在执行', cls: 'st-busy', pulse: true };
  if (t.runtime !== 'idle') return { label: runtimeLabel(t) || '已打开', cls: 'st-open' };
  return null;
}

/** The overview (what to go on with, what waits, open conversations) and, as `hub`, the page of Agent tasks. */
export function Home({
  device,
  connected,
  model,
  view,
  picked,
  onView,
  onOpen,
  onPick: pickThread,
  onPickMany,
  onClearPicked,
  onBatchAction,
  onMenu,
  onOpenTeam,
  onNew,
  onNewTeam,
  onAddProject,
  onSettings,
  onSeenAll,
  onToast,
  onChanged,
}: Props) {
  const [selectMode, setSelectMode] = useState(false);
  const [pendingTerminal, setPendingTerminal] = useState('');
  const [acting, setActing] = useState('');
  const [now, setNow] = useState(() => Date.now());
  const home = useRef<HTMLElement>(null);
  const online = connected && !!device?.online;
  const { schedules, chains, robots, loading: autoLoading, errors, reload: loadAutomations } = useContext(TaskContext)!;
  const [scheduleModal, setScheduleModal] = useState<{ open: boolean; editing: ScheduleEntry | null }>({
    open: false,
    editing: null,
  });
  const [chainModal, setChainModal] = useState<{ open: boolean; editing: ChainEntry | null }>({
    open: false,
    editing: null,
  });

  const features = device?.features || [];
  const hasWork = features.includes('work');
  const hasChains = features.includes('chains');
  const hasRobots = features.includes('robots');
  const canTeam = features.includes('teams') && teamToolsFor(device).length >= (features.includes('teams-roster') ? 1 : 2);
  const teamCards = device?.team_cards || [];
  const pendingTeams = teamCards.filter(teamNeedsAttention);
  // the rest of them, those at work first: one waiting for an answer is in the queue above them
  const settledTeams = teamCards.filter((t) => !teamNeedsAttention(t)).sort((a, b) => Number(b.state === 'running') - Number(a.state === 'running'));
  const pendingRobots = robots.filter(robotPending);
  const extraCount = pendingTeams.length + pendingRobots.length;
  // Conversations beside the tasks. One a task or a robot at work stands for is told there; where a task does not say
  // that it waits, the question of its member is still shown.
  const ofRobot = (t: Thread) => robots.some((r) => atWork(r) && !!r.last
    && ((!!r.last.terminal && t.terminal?.id === r.last.terminal) || (!!r.last.session && t.session === r.last.session)));
  const askingThreads = model.urgent.filter((t) => t.needs === 'confirm' && !ofRobot(t) && !pendingTeams.some((team) => team.id === t.team));
  const busyThreads = online ? model.running.filter((t) => !t.team && !ofRobot(t)) : [];
  const working = robots.some(atWork);

  useEffect(() => {
    // Robots polls running jobs itself while mounted in the hub.
    if (!online || !hasRobots || (view === 'hub' && working)) return;
    if (view !== 'all' && view !== 'attention' && view !== 'hub') return;
    const refresh = () => { if (!document.hidden && !autoLoading) void loadAutomations(); };
    const timer = window.setInterval(refresh, working ? 5000 : 30000);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [online, hasRobots, view, working, autoLoading, loadAutomations]);

  useEffect(() => {
    if (!pendingTerminal) return;
    const thread = model.byTerminal.get(pendingTerminal);
    if (thread) {
      setPendingTerminal('');
      onOpen(thread);
    } else {
      const timer = window.setTimeout(() => setPendingTerminal(''), 10000);
      return () => window.clearTimeout(timer);
    }
  }, [pendingTerminal, model.byTerminal]);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);

  useLayoutEffect(() => {
    if (home.current) home.current.scrollTop = 0;
  }, [view]);

  const urgent = model.urgent;
  const doneThreads = model.done;
  const attention = model.attention;
  const running = model.running;
  const openThreads = model.open;
  const active = useMemo(() => [...running, ...doneThreads, ...openThreads], [running, doneThreads, openThreads]);
  const recent = useMemo(() => model.saved.slice(0, 10), [model.saved]);
  const runningTeams = teamCards.filter((t) => t.state === 'running' && !teamNeedsAttention(t));
  const quotaSummaries = useMemo(() => summarizeAllQuotas(device, now), [device?.quotas, now]);
  const hotQuota = quotaSummaries.find((q) => q.level === 'exhausted' || q.level === 'critical') || null;
  const hotFallback = useMemo(
    () => (hotQuota ? pickHealthyPeerTool(hotQuota.tool, device, now) : null),
    [hotQuota?.tool, device, now],
  );

  const pickedThreads = useMemo(() => model.all.filter((t) => picked[t.key]), [model.all, picked]);
  const pickingActive = selectMode || pickedThreads.length > 0;
  const stoppableCount = useMemo(() => pickedThreads.filter((t) => canStop(t).ok).length, [pickedThreads]);
  const archivableCount = useMemo(() => pickedThreads.filter((t) => canArchive(t).ok).length, [pickedThreads]);
  const endableCount = useMemo(() => pickedThreads.filter((t) => canEnd(t).ok).length, [pickedThreads]);
  const automatableCount = useMemo(() => hasWork || hasChains ? automatableThreads(model.all).length : 0, [model.all, hasWork, hasChains]);

  const visibleThreadsForBatch = useMemo(() => {
    if (view === 'attention') return attention;
    if (view === 'running') return running;
    if (view === 'history') return model.all;
    if (view === 'all') return [...urgent, ...active, ...recent];
    return [];
  }, [view, model.all, attention, urgent, running, active, recent]);

  const toggleView = (next: HomeView) => onView(view === next ? 'all' : next);
  const onPick = (t: Thread, range: boolean) => pickThread(t, range, range ? visibleThreadsForBatch.map((item) => item.key) : undefined);

  const exitSelectMode = () => {
    setSelectMode(false);
    onClearPicked();
  };

  const toggleScheduleOn = async (s: ScheduleEntry) => {
    const nextOn = !s.on;
    const postponedOnce = nextOn && s.kind === 'once' && !((s.at || 0) > Date.now());
    const at = (s.at || 0) > Date.now() ? s.at : Date.now() + 30 * 60 * 1000;
    const item = { id: s.id, session: s.session, text: s.text, ...timingItem({ ...s, at, on: nextOn }) };
    try {
      await workAction('schedule_set', { item });
      await loadAutomations();
      onToast?.(
        postponedOnce
          ? '已重新启用定时提问（原时间已过，已顺延至 30 分钟后）'
          : nextOn
            ? '已启用定时提问'
            : '已暂停定时提问',
      );
    } catch (err: any) {
      onToast?.(err?.message || '更新定时提问失败', true);
    }
  };

  const removeSchedule = async (s: ScheduleEntry) => {
    if (!window.confirm('删除这个定时提问？')) return;
    try {
      await workAction('schedule_remove', { schedule: s.id });
      await loadAutomations();
      onToast?.('已删除定时提问');
    } catch (err: any) {
      onToast?.(err?.message || '删除定时提问失败', true);
    }
  };

  const removeChain = async (c: ChainEntry) => {
    if (!window.confirm('删除这条对话接力规则？')) return;
    try {
      await workAction('chain_remove', { chain: c.id });
      await loadAutomations();
      onToast?.('已删除对话接力');
    } catch (err: any) {
      onToast?.(err?.message || '删除对话接力失败', true);
    }
  };

  const resolveItem = async (action: string, payload: { team: string; task?: string; answer?: string; ask_id?: string } | { robot: string }, message: string) => {
    if (acting || !online) return;
    setActing('team' in payload ? payload.team : payload.robot);
    try {
      await workAction(action, payload);
      if ('robot' in payload) await loadAutomations();
      onToast?.(message);
      onChanged?.();
    } catch (err: any) {
      onToast?.(err?.message || '操作失败', true);
    } finally {
      setActing('');
    }
  };

  const openSessionThread = (tool: string, session: string) => {
    const found = model.byKey.get(`${tool}:${session}`) || model.all.find((t) => t.session === session);
    if (found) onOpen(found);
    else onToast?.('在当前列表中未找到该对话，可能已被归档', true);
  };

  const card = (t: Thread) => {
    const meta = toolMeta(t.tool);
    const tier = getRecencyTier(t.at, now);
    const status = threadStatus(t);
    const place = runtimeLabel(t);
    const exact = formatExactTime(t.at);
    const isPicked = !!picked[t.key];
    const accentCls = t.needs ? `acc-${t.needs}` : '';

    return (
      <div
        key={t.key}
        role="button"
        tabIndex={0}
        class={`home-card ${accentCls}${isPicked ? ' is-picked' : ''}${pickingActive ? ' is-selecting' : ''}`}
        onClick={(e) => {
          if (pickingActive || e.ctrlKey || e.metaKey || e.shiftKey) onPick(t, e.shiftKey);
          else onOpen(model.byKey.get(t.waitingTask || '') || t);
        }}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget || e.isComposing) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            if (pickingActive || e.ctrlKey || e.metaKey || e.shiftKey) onPick(t, e.shiftKey);
            else onOpen(model.byKey.get(t.waitingTask || '') || t);
          }
        }}
        onContextMenu={(e) => {
          e.preventDefault();
          onMenu(t, e);
        }}
      >
        <div class="hc-head">
          <button
            type="button"
            class={`hc-check${isPicked ? ' on' : ''}`}
            aria-label={isPicked ? '取消选择' : '选择对话'}
            aria-pressed={isPicked}
            onClick={(e) => {
              e.stopPropagation();
              onPick(t, (e as MouseEvent).shiftKey);
            }}
          >
            {isPicked ? '✓' : ''}
          </button>
          <span class="tool-mark hc-mark" style={toolBadgeStyle(t.tool)} title={meta.label}>
            {meta.mono}
          </span>
          <span class="hc-title" title={t.title}>
            {t.title}
          </span>
          {status && (
            <span class={`hc-status ${status.cls}${status.pulse ? ' is-pulse' : ''}`}>
              <span class="hc-dot" aria-hidden="true" />
              {status.label}
            </span>
          )}
        </div>

        <p class={`hc-body${t.preview ? '' : ' is-empty'}`}>
          {t.preview || (t.runtime === 'idle' ? `在 ${t.project || meta.short} 中继续这段对话` : `${meta.label} · ${place || '进行中'}`)}
        </p>

        <div class="hc-foot">
          <span class="hc-where" title={t.folder || t.project}>
            <span class="hc-proj">{t.project || t.folder.split(/[\\/]/).pop() || '未归项目'}</span>
            {place && <span class="hc-sep">·</span>}
            {place && <span>{place}</span>}
            {t.branch && <span class="hc-branch">{t.branch}</span>}
          </span>
          <span class={`hc-time is-${tier}`} title={exact || undefined}>
            {formatRelativeTime(t.at, now)}
          </span>
        </div>
      </div>
    );
  };

  const compactRow = (t: Thread) => {
    const meta = toolMeta(t.tool);
    const exact = formatExactTime(t.at);
    const isPicked = !!picked[t.key];
    return (
      <div
        key={t.key}
        role="button"
        tabIndex={0}
        class={`home-list-row${isPicked ? ' is-picked' : ''}${pickingActive ? ' is-selecting' : ''}`}
        onClick={(e) => {
          if (pickingActive || e.ctrlKey || e.metaKey || e.shiftKey) onPick(t, e.shiftKey);
          else onOpen(model.byKey.get(t.waitingTask || '') || t);
        }}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget || e.isComposing) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            if (pickingActive || e.ctrlKey || e.metaKey || e.shiftKey) onPick(t, e.shiftKey);
            else onOpen(model.byKey.get(t.waitingTask || '') || t);
          }
        }}
        onContextMenu={(e) => {
          e.preventDefault();
          onMenu(t, e);
        }}
      >
        <button
          type="button"
          class={`hc-check${isPicked ? ' on' : ''}`}
          aria-label={isPicked ? '取消选择' : '选择对话'}
          aria-pressed={isPicked}
          onClick={(e) => {
            e.stopPropagation();
            onPick(t, (e as MouseEvent).shiftKey);
          }}
        >
          {isPicked ? '✓' : ''}
        </button>
        <span class="tool-mark" style={toolBadgeStyle(t.tool)} title={meta.label}>
          {meta.mono}
        </span>
        <span class="hl-main">
          <span class="hl-title">{t.title}</span>
          {t.preview && <span class="hl-preview">{t.preview}</span>}
        </span>
        <span class="hl-proj">{t.project || t.folder.split(/[\\/]/).pop() || ''}</span>
        <span class="hl-time" title={exact || undefined}>
          {formatRelativeTime(t.at, now)}
        </span>
      </div>
    );
  };

  const teamCard = (c: TeamCardEntry) => {
    const question = c.waiting_question;
    const st = c.confirm || question || c.task_counts?.waiting
      ? { label: '等你确认', cls: 'st-bad', pulse: false }
      : TEAM_STATE[c.state] || { label: c.state, cls: 'st-idle', pulse: false };
    const toolsList = c.tools && c.tools.length > 0 ? c.tools : (c.roster || []).map((r) => r.tool);
    return (
      <div
        key={`team:${c.id}`}
        role="button"
        tabIndex={0}
        class={`auto-card team-card${teamNeedsAttention(c) ? ' acc-confirm' : ''}`}
        onClick={() => onOpenTeam(c)}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget || e.isComposing) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onOpenTeam(c);
          }
        }}
      >
        <div class="hc-head">
          <span class="tool-mark team-mark hc-mark">代</span>
          <span class="hc-title" title={c.goal}>
            {c.goal || 'Agent 任务'}
          </span>
          <span class={`hc-status ${st.cls}${st.pulse ? ' is-pulse' : ''}`}>
            <span class="hc-dot" aria-hidden="true" />
            {st.label}
          </span>
        </div>

        {question ? (
          <div class="decision-question">
            <span class="muted">{question.title} · {toolLabel(question.tool)}</span>
            <p>{question.question}</p>
            <div class="decision-actions">
              {features.includes('teams-answer') && question.choices?.map((choice, index) => (
                <button key={`${question.ask_id || question.task_id}:${index}`} type="button" class="btn quiet small" disabled={!online || !!acting} onClick={(e) => {
                  e.stopPropagation();
                  void resolveItem('team_answer', { team: c.id, ...teamAnswerFields(question, index) }, '已回复子任务');
                }}>{choice}</button>
              ))}
            </div>
          </div>
        ) : (
          c.note && <p class="hc-body">{c.note}</p>
        )}

        <div class="hc-foot">
          <span class="hc-where">
            <ProjectTags dirs={projectsOf(c)} auto={c.auto_dir} />
            <span>{TEAM_MODE[c.mode] || c.mode}{c.rounds ? ` · 第 ${c.round || 1}/${c.rounds} 轮` : ''}</span>
            {toolsList.length > 0 && (
              <span class="team-tools-inline">
                {toolsList.slice(0, 4).map((t, i) => (
                  <span key={`${t}:${i}`} class="tool-mark tiny" style={toolBadgeStyle(t)} title={toolLabel(t)}>
                    {toolMeta(t).mono}
                  </span>
                ))}
              </span>
            )}
          </span>
          <span class="auto-card-acts">
            {(c.state === 'paused' && c.phase !== 'decision' && !question) || (c.state === 'running' && !teamNeedsAttention(c)) ? (
              <button
                type="button"
                class="link-btn"
                disabled={!online || !!acting}
                onClick={(e) => {
                  e.stopPropagation();
                  const stop = c.state === 'running';
                  void resolveItem(stop ? 'team_stop' : 'team_resume', { team: c.id }, stop ? '已停止 Agent 任务' : '已继续 Agent 任务');
                }}
              >
                {c.state === 'running' ? '停止' : '继续'}
              </button>
            ) : teamNeedsAttention(c) && <button type="button" class="link-btn" onClick={(e) => {
              e.stopPropagation();
              onOpenTeam(c);
            }}>{c.state === 'choose' ? '查看方案' : '打开回复'}</button>}
            <span class="hc-time">{c.updated ? formatRelativeTime(c.updated, now) : ''}</span>
          </span>
        </div>
      </div>
    );
  };

  const robotDecision = (r: RobotEntry) => {
    const run = r.last;
    const thread = run && (model.byTerminal.get(run.terminal) || model.byKey.get(`${run.tool}:${run.session}`) ||
      model.all.find((t) => run.session && t.session === run.session && t.tool === (run.tool || r.tool)));
    const retry = run?.state === 'failed' && !atWork(r);
    return (
      <div class="auto-card acc-confirm" key={`robot:${r.id}`}>
        <div class="hc-head">
          <span class="tool-mark hc-mark" style={toolBadgeStyle(r.tool)}>{toolMeta(r.tool).mono}</span>
          <span class="hc-title" title={r.name}>{r.name}</span>
          {features.includes('robots-v2') && !r.read && r.check && <span class="check-tag">带预检</span>}
          <span class="hc-status st-bad">{retry ? '上次失败' : r.state === 'confirm' ? '等你确认' : '重试中'}</span>
        </div>
        <p class="hc-body">{run?.note || r.text}</p>
        <div class="hc-foot">
          <span class="hc-where"><ProjectTags dirs={projectsOf(r)} auto={r.auto_dir && autoProjectLabel(r.text, device?.workspaces || [])} /><span>自动任务</span></span>
          <span class="auto-card-acts">
            {retry && <button type="button" class="link-btn" disabled={!online || !!acting}
              onClick={() => resolveItem('robot_run', { robot: r.id }, '已开始重试')}>立即重试</button>}
            <button type="button" class="link-btn" onClick={() => thread ? onOpen(thread) : view === 'hub' ? robotList.current?.scrollIntoView() : onView('hub')}>
              {thread ? '打开对话' : '查看任务'}
            </button>
          </span>
        </div>
      </div>
    );
  };

  const attentionSection = () => {
    const threads = view === 'hub' ? askingThreads : view === 'attention' ? attention : urgent;
    const count = threads.length + extraCount;
    if (!count && view !== 'attention') return null;
    return (
      <section class="home-sec decision-queue">
        <div class="home-sec-head">
          <h2>待我拍板</h2>
          <span class={`sec-count${threads.some((t) => t.needs !== 'done') || extraCount ? ' is-bad' : ''}`}>{count}</span>
          {onSeenAll && threads.some((t) => t.needs === 'done' || t.needs === 'failed') && (
            <button type="button" class="link-btn sec-act" onClick={onSeenAll}>全部已读</button>
          )}
        </div>
        {extraCount > 0 && <PagedGrid className="auto-grid" pageSize={view === 'hub' ? 2 : 4} items={[...pendingTeams, ...pendingRobots]}
          render={(item) => 'mode' in item ? teamCard(item) : robotDecision(item)} />}
        {threads.length > 0 && <PagedGrid key={view} items={threads} render={card} />}
        {!count && <div class="home-empty-card">当前没有等待确认或未读的对话和任务。</div>}
      </section>
    );
  };

  const scheduleCard = (s: ScheduleEntry) => {
    const meta = toolMeta(s.tool);
    return (
      <div key={s.id} class={`auto-card${s.on ? '' : ' is-muted'}`}>
        <div class="hc-head">
          <span class="tool-mark hc-mark" style={toolBadgeStyle(s.tool)} title={meta.label}>
            {meta.mono}
          </span>
          <span class="hc-title" title={s.title || s.session}>
            {s.title || `${toolLabel(s.tool)} 对话`}
          </span>
          <span class={`hc-status ${s.on ? 'st-open' : 'st-idle'}`}>
            <span class="hc-dot" aria-hidden="true" />
            {!online ? '待同步' : s.on ? formatNextDue(s.next, now) : '已停用'}
          </span>
        </div>

        <p class="hc-body" title={s.text}>
          {s.text}
        </p>

        <div class="hc-foot">
          <span class="hc-where">
            <span class="hc-proj">{formatTimingRule(s)}</span>
            {s.runs ? (
              <>
                <span class="hc-sep">·</span>
                <span>已执行 {s.runs} 次</span>
              </>
            ) : null}
            {s.last ? (
              <>
                <span class="hc-sep">·</span>
                <span class={s.last.ok ? 'auto-ok' : 'auto-bad'} title={s.last.at ? formatExactTime(s.last.at) : undefined}>
                  {s.last.ok ? '上次成功' : s.last.note || '上次失败'}
                  {s.last.at ? ` (${formatRelativeTime(s.last.at, now)})` : ''}
                </span>
              </>
            ) : null}
          </span>
          <span class="auto-card-acts">
            <button type="button" class="link-btn" onClick={() => openSessionThread(s.tool, s.session)}>
              打开对话
            </button>
            <button type="button" class="link-btn" disabled={!online} onClick={() => toggleScheduleOn(s)}>
              {s.on ? '停用' : '启用'}
            </button>
            <button type="button" class="link-btn" disabled={!online} onClick={() => setScheduleModal({ open: true, editing: s })}>
              编辑
            </button>
            <button type="button" class="link-btn danger-link" disabled={!online} onClick={() => removeSchedule(s)}>
              删除
            </button>
          </span>
        </div>
      </div>
    );
  };

  const chainCard = (c: ChainEntry) => {
    const active = c.left > 0;
    return (
      <div key={c.id} class={`auto-card${active ? '' : ' is-muted'}`}>
        <div class="hc-head">
          <span class="tool-mark tiny" style={toolBadgeStyle(c.from_tool)} title={toolLabel(c.from_tool)}>
            {toolMeta(c.from_tool).mono}
          </span>
          <span class="hc-title chain-flow" title={`${c.from_title || c.from} → ${c.to_title || c.to}`}>
            {c.from_title || '起点对话'} <span class="chain-arrow">→</span> {c.to_title || '目标对话'}
          </span>
          <span class={`hc-status ${active ? 'st-open' : 'st-idle'}`}>
            <span class="hc-dot" aria-hidden="true" />
            {active ? `剩 ${c.left}/${c.rounds} 轮` : '已完成'}
          </span>
        </div>

        <p class="hc-body" title={c.text}>
          {c.text}
        </p>

        <div class="hc-foot">
          <span class="hc-where">
            <span class="hc-proj">
              {toolLabel(c.from_tool)} → {toolLabel(c.to_tool)}
            </span>
            {c.runs ? (
              <>
                <span class="hc-sep">·</span>
                <span>已触发 {c.runs} 次</span>
              </>
            ) : null}
            {c.last ? (
              <>
                <span class="hc-sep">·</span>
                <span class={c.last.ok ? 'auto-ok' : 'auto-bad'} title={c.last.at ? formatExactTime(c.last.at) : undefined}>
                  {c.last.ok ? '上次成功' : c.last.note || '上次失败'}
                  {c.last.at ? ` (${formatRelativeTime(c.last.at, now)})` : ''}
                </span>
              </>
            ) : null}
          </span>
          <span class="auto-card-acts">
            <button type="button" class="link-btn" onClick={() => openSessionThread(c.from_tool, c.from)}>
              看起点
            </button>
            <button type="button" class="link-btn" disabled={!online} onClick={() => setChainModal({ open: true, editing: c })}>
              编辑
            </button>
            <button type="button" class="link-btn danger-link" disabled={!online} onClick={() => removeChain(c)}>
              删除
            </button>
          </span>
        </div>
      </div>
    );
  };

  const hub = view === 'hub';
  const robotList = useRef<HTMLDivElement>(null);
  const legacyCount = (hasWork ? schedules.length : 0) + (hasChains ? chains.length : 0);
  const legacyName = hasWork && hasChains ? '定时提问与接力' : hasWork ? '定时提问' : '对话接力';
  const empty = online && view === 'all' && !errors.length && !model.all.length && !teamCards.length && !schedules.length && !chains.length && !robots.length;
  const filters: { view: HomeView; label: string; count: number; tone: string }[] = [
    { view: 'attention', label: '待处理', count: attention.length + extraCount, tone: urgent.length || extraCount ? 'bad' : 'done' },
    { view: 'running', label: '运行中', count: running.length, tone: 'busy' },
    { view: 'history', label: '全部', count: model.all.length, tone: '' },
  ];
  const nextThread = urgent[0] || doneThreads[0] || running[0] || openThreads[0] || recent[0];
  const hasTeams = canTeam || teamCards.length > 0;
  const hasTasks = hasTeams || hasWork || hasChains || hasRobots;
  const status = (label: string, count: number) => !online ? '待同步' : errors.includes(label) ? '读取失败' : autoLoading && !count ? '读取中…' : count;

  if (!device) return <div class="boot" role="status">正在读取对话…</div>;

  return (
    <main ref={home} class={hub ? 'home home-hub' : 'home'} data-console-idle={pickingActive ? 'keep' : undefined}>
      <div class="home-inner">
        {!empty && (
          <>
            <header class="home-head">
              <div class="home-head-text">
                <h1>{hub ? 'Agent' : '工作台'}</h1>
              </div>
              {!hub && (
                <div class="home-head-acts">
                  <button
                    type="button"
                    class={`btn quiet small${pickingActive ? ' is-on' : ''}`}
                    onClick={() => (pickingActive ? exitSelectMode() : setSelectMode(true))}
                  >
                    {pickingActive ? '退出多选' : '多选'}
                  </button>
                  {hasTasks && <button type="button" class="btn quiet small" onClick={() => onView('hub')}>派任务</button>}
                  <button type="button" class="btn primary" onClick={() => onNew()}>新建对话</button>
                </div>
              )}
            </header>

            {!online ? (
              <div class="home-offline" role="status">
                <span>{connected ? '电脑已离线' : '正在重新连接电脑'}，连接恢复后将自动更新对话和任务。</span>
                <button type="button" class="link-btn" onClick={onChanged}>
                  立即重连
                </button>
              </div>
            ) : errors.length > 0 && (
              <div class="home-error" role="alert">
                <span>{errors.join('、')}读取失败{(errors.includes('定时提问') && schedules.length) || (errors.includes('对话接力') && chains.length) || (errors.includes('自动任务') && robots.length) ? '，显示上次读取的内容' : ''}</span>
                <button type="button" class="link-btn" disabled={autoLoading || !device.online} onClick={loadAutomations}>
                  {autoLoading ? '正在重试…' : '重试'}
                </button>
              </div>
            )}

          </>
        )}
        {hub && (
          <QuickDispatch device={device} model={model} online={online}
            onOpenTeam={(team) => { onOpenTeam(team); onChanged?.(); }}
            onStarted={(terminal) => { setPendingTerminal(terminal); onChanged?.(); onToast?.('已新建对话'); }}
            onSaved={(message) => onToast?.(message)} />
        )}
        {empty ? (
          <div class="welcome">
            <img class="brand-mark big" src="../apple-touch-icon.png" alt="" />
            <h1>欢迎使用 Remote AI</h1>
            <p>在一个工作台里集中管理电脑上的 AI 编程对话、Agent 与自动任务，手机扫码也能随时查看和接管。</p>
            <div class="welcome-steps">
              <div class="welcome-step">
                <span class="step-num">1</span>
                <strong>添加项目文件夹</strong>
                <span>选择你平时写代码的目录，左侧会自动归类它的全部对话与改动。</span>
              </div>
              <div class="welcome-step">
                <span class="step-num">2</span>
                <strong>新建对话或派任务</strong>
                <span>支持 Claude Code、Codex 等工具，可随时切换模型或让多个 AI 分工写审。</span>
              </div>
              <div class="welcome-step">
                <span class="step-num">3</span>
                <strong>手机端随时跟进</strong>
                <span>离开电脑后在手机上查看进度、批准权限或直接补充下一句要求。</span>
              </div>
            </div>
            <div class="row-btns center">
              <button type="button" class="btn primary" onClick={() => onNew()} disabled={!(device?.workspaces || []).length}>
                新建对话
              </button>
              <button type="button" class="btn quiet" onClick={onAddProject}>
                添加项目文件夹
              </button>
              {onSettings && (
                <button type="button" class="btn quiet" onClick={onSettings}>
                  手机扫码连接
                </button>
              )}
            </div>
          </div>
        ) : (
          <>
            {view === 'all' && nextThread && !pickingActive && (
              <button type="button" class="resume-thread" onClick={() => onOpen(model.byKey.get(nextThread.waitingTask || '') || nextThread)}>
                <span class="resume-icon" aria-hidden="true">
                  <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M5 6l6 6-6 6M13 18h6" />
                  </svg>
                </span>
                <span class="resume-info">
                  <span>{nextThread.waitingTask ? '子任务等待确认' : nextThread.needs === 'confirm' ? '等待你确认' : nextThread.needs === 'failed' ? '查看错误' : nextThread.needs === 'done' ? '查看回复' : nextThread.busy ? '查看进度' : '继续对话'} · {toolLabel(nextThread.tool)}{nextThread.project && ` / ${nextThread.project}`}</span>
                  <strong>{nextThread.title}</strong>
                </span>
                <span class="resume-go">打开 <span aria-hidden="true">→</span></span>
              </button>
            )}

            {!hub && (
              <div class="home-kpi-strip" role="group" aria-label="总览筛选">
                {filters.map((item) => (
                  <button
                    key={item.view}
                    type="button"
                    aria-pressed={view === item.view}
                    class={`kpi-cell${item.count && item.tone ? ` has-${item.tone}` : ''}${view === item.view ? ' is-on' : ''}`}
                    onClick={() => toggleView(item.view)}
                  >
                    <span class="kpi-label">
                      {item.count > 0 && item.tone && <span class="kpi-dot" aria-hidden="true" />}
                      {item.label}
                    </span>
                    <strong class="kpi-val">{item.count}</strong>
                  </button>
                ))}
              </div>
            )}

            {!hub && quotaSummaries.length > 0 && (
              <section class={`home-quota-strip${hotQuota ? ` is-${hotQuota.level}` : ''}`} aria-label="AI 额度与重置时间">
                <div class="hq-items">
                  {quotaSummaries.map((q) => (
                    <div
                      key={q.tool}
                      class={`hq-item is-${q.level}`}
                      title={
                        q.hasWindows
                          ? `${q.label}（${q.windowLabel}）：已用 ${q.used}%${q.resetText ? ` · ${q.resetText}` : ''}${q.billingText ? ` · ${q.billingText}` : ''}`
                          : `${q.label}：${q.billingText || q.why || '暂无额度窗口'}`
                      }
                    >
                      <span class="tool-mark tiny" style={toolBadgeStyle(q.tool)} aria-hidden="true">
                        {toolMeta(q.tool).mono}
                      </span>
                      <span class="hq-meta">
                        <span class="hq-top">
                          <strong>{toolMeta(q.tool).short}</strong>
                          <span class="hq-pct">
                            {q.hasWindows
                              ? q.level === 'exhausted'
                                ? '已用完'
                                : q.remaining < 1 ? '剩余不足 1%' : `剩 ${remainingLabel(q.remaining)}`
                              : q.awaitingReset ? '等待更新' : q.billingText || '未读到'}
                          </span>
                        </span>
                        {q.hasWindows && (
                          <span class="hq-bar" aria-hidden="true">
                            <span style={{ width: `${Math.min(100, q.used)}%` }} />
                          </span>
                        )}
                        {(q.shortReset || q.billingText || q.why) && (
                          <span class="hq-reset">
                            {q.hasWindows ? (q.shortReset || q.billingText) : q.awaitingReset ? q.shortReset : q.why}
                          </span>
                        )}
                      </span>
                    </div>
                  ))}
                </div>
                {hotQuota && (
                  <div class="hq-alert">
                    <span>
                      {hotQuota.label} {hotQuota.level === 'exhausted' ? '额度已用完' : hotQuota.remaining < 1 ? '剩余不足 1%' : `余量不足 (${remainingLabel(hotQuota.remaining)})`}
                      {hotQuota.resetText ? ` · ${hotQuota.resetText}` : ''}
                      {hotFallback ? ` · 建议改用 ${hotFallback.label}${hotFallback.remaining !== null ? `（剩余${remainingLabel(hotFallback.remaining)}）` : ''}` : ''}
                    </span>
                    {onSettings && (
                      <button type="button" class="link-btn" onClick={onSettings}>
                        额度详情
                      </button>
                    )}
                  </div>
                )}
              </section>
            )}

            {!hub && pickingActive && (
              <div class="home-batch-bar" role="region" aria-label="批量操作">
                <span class="batch-count">已选 {pickedThreads.length} 个对话</span>
                {visibleThreadsForBatch.length > 0 && (
                  <button
                    type="button"
                    class="link-btn"
                    onClick={() => {
                      const allSelected = visibleThreadsForBatch.every((t) => picked[t.key]);
                      if (allSelected) onClearPicked();
                      else onPickMany(visibleThreadsForBatch.map((t) => t.key));
                    }}
                  >
                    {visibleThreadsForBatch.every((t) => picked[t.key]) ? '取消全选' : `全选当前 (${visibleThreadsForBatch.length})`}
                  </button>
                )}
                <span class="grow" />
                <button
                  type="button"
                  class="btn quiet small"
                  disabled={stoppableCount === 0}
                  onClick={() => onBatchAction('stop', pickedThreads)}
                >
                  停止{stoppableCount > 0 ? ` (${stoppableCount})` : ''}
                </button>
                <button
                  type="button"
                  class="btn quiet small"
                  disabled={pickedThreads.length === 0}
                  onClick={() => onBatchAction('read', pickedThreads)}
                >
                  标为已读
                </button>
                <button
                  type="button"
                  class="btn quiet small"
                  disabled={archivableCount === 0}
                  onClick={() => onBatchAction('archive', pickedThreads)}
                >
                  归档{archivableCount > 0 ? ` (${archivableCount})` : ''}
                </button>
                <button
                  type="button"
                  class="btn quiet small is-danger"
                  disabled={endableCount === 0}
                  onClick={() => onBatchAction('end', pickedThreads)}
                >
                  结束{endableCount > 0 ? ` (${endableCount})` : ''}
                </button>
                <button type="button" class="link-btn" onClick={exitSelectMode}>
                  完成
                </button>
              </div>
            )}

            {hub ? (
              <>
                {attentionSection()}
                {busyThreads.length > 0 && (
                  <section class="home-sec hub-threads">
                    <div class="home-sec-head">
                      <h2>进行中的对话</h2>
                      <span class="sec-count">{busyThreads.length}</span>
                    </div>
                    <PagedGrid items={busyThreads} pageSize={6} render={card} />
                  </section>
                )}
                <div class="hub-lists">
                  {hasTeams && (
                    <section class="home-sec hub-teams">
                      <div class="home-sec-head">
                        <h2>Agent 任务</h2>
                        <span class="sec-count">{settledTeams.length}</span>
                        {canTeam && <button type="button" class="link-btn sec-act" disabled={!online} onClick={() => onNewTeam()}>高级新建</button>}
                      </div>
                      {settledTeams.length ? (
                        <PagedGrid className="auto-grid" items={settledTeams} render={(team) => teamCard(team)} />
                      ) : <div class="home-empty-card">{teamCards.length ? '没有其他 Agent 任务' : '还没有 Agent 任务'}</div>}
                    </section>
                  )}
                  {hasRobots && (
                    <div ref={robotList} class="hub-robots">
                      <Robots
                        robots={[...robots].sort((a, b) => robotRank(b) - robotRank(a))}
                        device={device}
                        threads={model.all}
                        online={online}
                        loading={autoLoading}
                        failed={errors.includes('自动任务')}
                        now={now}
                        count={status('自动任务', robots.length)}
                        reload={loadAutomations}
                        onOpen={onOpen}
                        onToast={onToast}
                        onChanged={onChanged}
                      />
                    </div>
                  )}
                  {!hasTasks && <div class="home-empty-card">当前电脑仅支持单 AI 对话。</div>}
                </div>
                {(hasWork || hasChains) && (
                  <details class="legacy-rules">
                    <summary>旧版{legacyName}{legacyCount > 0 ? ` (${legacyCount})` : ''}</summary>
                    {hasWork && (
                      <section class="home-sec legacy-schedules">
                        <div class="home-sec-head">
                          <h2>定时提问任务</h2>
                          <span class="sec-count">{status('定时提问', schedules.length)}</span>
                          <button
                            type="button"
                            class="link-btn sec-act"
                            disabled={!online || autoLoading}
                            onClick={() => loadAutomations()}
                          >
                            {autoLoading ? '刷新中…' : '刷新'}
                          </button>
                          <button
                            type="button"
                            class="btn primary small"
                            disabled={!online || automatableCount === 0}
                            onClick={() => setScheduleModal({ open: true, editing: null })}
                          >
                            新建定时
                          </button>
                        </div>
                        {schedules.length > 0 ? (
                          <PagedGrid key="schedules" className="auto-grid" items={schedules} render={scheduleCard} />
                        ) : !online || errors.includes('定时提问') || autoLoading ? null : (
                          <div class="home-empty-card">
                            <span>还没有定时提问，可按天、按星期、固定间隔或单次定时向对话发消息。</span>
                            <button
                              type="button"
                              class="link-btn"
                              disabled={automatableCount === 0}
                              onClick={() => setScheduleModal({ open: true, editing: null })}
                            >
                              新建第一个定时提问
                            </button>
                          </div>
                        )}
                      </section>
                    )}
                    {hasChains && (
                      <section class="home-sec legacy-chains">
                        <div class="home-sec-head">
                          <h2>对话接力规则</h2>
                          <span class="sec-count">{status('对话接力', chains.length)}</span>
                          <button
                            type="button"
                            class="link-btn sec-act"
                            disabled={!online || autoLoading}
                            onClick={() => loadAutomations()}
                          >
                            {autoLoading ? '刷新中…' : '刷新'}
                          </button>
                          <button
                            type="button"
                            class="btn primary small"
                            disabled={!online || automatableCount < 2}
                            onClick={() => setChainModal({ open: true, editing: null })}
                          >
                            新建接力
                          </button>
                        </div>
                        {chains.length > 0 ? (
                          <PagedGrid key="chains" className="auto-grid" items={chains} render={chainCard} />
                        ) : !online || errors.includes('对话接力') || autoLoading ? null : (
                          <div class="home-empty-card">
                            <span>还没有对话接力，可设置某段对话完成一轮后自动把回复交给另一段对话继续处理。</span>
                            <button
                              type="button"
                              class="link-btn"
                              disabled={automatableCount < 2}
                              onClick={() => setChainModal({ open: true, editing: null })}
                            >
                              新建第一条接力
                            </button>
                          </div>
                        )}
                      </section>
                    )}
                  </details>
                )}
              </>
            ) : view === 'attention' ? (
              attentionSection()
            ) : view === 'running' ? (
              <section class="home-sec">
                <div class="home-sec-head">
                  <h2>正在运行</h2>
                  <span class="sec-count is-busy">{running.length}</span>
                </div>
                {running.length ? (
                  <PagedGrid key="running" items={running} render={card} />
                ) : (
                  <div class="home-empty-card">
                    <span>当前没有正在执行的对话。</span>
                    <button type="button" class="link-btn" onClick={() => onNew()}>
                      新建一段对话
                    </button>
                  </div>
                )}
              </section>
            ) : view === 'history' ? (
              <section class="home-sec">
                <div class="home-sec-head">
                  <h2>全部对话</h2>
                  <span class="sec-count">{visibleThreadsForBatch.length}</span>
                  <button type="button" class="link-btn sec-act" onClick={() => onView('all')}>返回总览</button>
                </div>
                {visibleThreadsForBatch.length ? (
                  <PagedGrid key={view} items={visibleThreadsForBatch} render={card} />
                ) : (
                  <div class="home-empty-card">还没有保存的对话。</div>
                )}
              </section>
            ) : (
              <>
                {attentionSection()}

                {hasTasks && (
                  <button type="button" class="hub-summary" onClick={() => onView('hub')}>
                    <strong>Agent</strong>
                    {hasTeams && <span>{runningTeams.length} 个进行中</span>}
                    {hasRobots && <span>自动任务 {status('自动任务', robots.filter(robotActive).length)}</span>}
                    {legacyCount > 0 && <span>旧版规则 {legacyCount}</span>}
                    <span class="hub-go" aria-hidden="true">›</span>
                  </button>
                )}

                {active.length > 0 && (
                  <section class="home-sec">
                    <div class="home-sec-head">
                      <h2>活跃对话</h2>
                      <span class="sec-count">{active.length}</span>
                      {onSeenAll && doneThreads.length > 0 && (
                        <button type="button" class="link-btn sec-act" onClick={onSeenAll}>全部已读</button>
                      )}
                    </div>
                    <PagedGrid key="active" items={active} render={card} pageSize={8} />
                  </section>
                )}

                {recent.length > 0 && (
                  <section class="home-sec">
                    <div class="home-sec-head">
                      <h2>最近对话</h2>
                      {model.saved.length > recent.length && (
                        <button type="button" class="link-btn sec-act" onClick={() => onView('history')}>全部对话</button>
                      )}
                    </div>
                    <div class="home-list-card">{recent.map(compactRow)}</div>
                  </section>
                )}
              </>
            )}
          </>
        )}
      </div>

      {hasWork && scheduleModal.open && (
        <ScheduleDialog
          threads={model.all}
          features={features}
          editing={scheduleModal.editing}
          onClose={() => setScheduleModal({ open: false, editing: null })}
          onSaved={() => {
            setScheduleModal({ open: false, editing: null });
            loadAutomations();
            onToast?.('定时提问已保存');
          }}
        />
      )}

      {hasChains && chainModal.open && (
        <ChainDialog
          threads={model.all}
          editing={chainModal.editing}
          onClose={() => setChainModal({ open: false, editing: null })}
          onSaved={() => {
            setChainModal({ open: false, editing: null });
            loadAutomations();
            onToast?.('对话接力已保存');
          }}
        />
      )}
    </main>
  );
}
