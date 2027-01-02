import { useEffect, useState } from 'preact/hooks';
import { Approval, RequestText } from './Approval';
import { workAction } from '../runtime/api';
import { pickHealthyPeerTool, remainingLabel, summarizeAllQuotas } from '../runtime/quota';
import { formatExactTime } from '../runtime/time';
import { formatNextDue } from '../runtime/timing';
import type { Thread, ThreadModel } from '../runtime/threads';
import { projectName, teamAnswerFields, toolBadgeStyle, toolMeta, toolShort, type DeviceInfo, type TeamCardEntry } from '../runtime/types';
import { taskText, taskLabels, firstLine } from '../runtime/taskMessages';
import { say } from '../runtime/actions';
import { canSay } from '../runtime/threads';
import { leaderMessage, groupLabel, workGroups, type Group, type WorkItem } from '../runtime/work';
import { LegacyRules } from './LegacyRules';
import { PagedGrid } from './PagedGrid';
import { RobotActions } from './Robots';
import { supplement } from './NewThread';
import { useWork } from './WorkProvider';

interface Props {
  device: DeviceInfo | null;
  connected: boolean;
  model: ThreadModel;
  onOpen: (t: Thread) => void;
  onOpenTeam: (card: TeamCardEntry) => void;
  onAddProject: () => void;
  onSettings: () => void;
  onToast: (text: string, bad?: boolean) => void;
  onChanged: () => void;
}

function WorkCard({ item, device, online, model, onOpen, onOpenTeam, onToast, onChanged }: Props & { item: WorkItem; online: boolean; device: DeviceInfo }) {
  const { reload } = useWork();
  const [expanded, setExpanded] = useState(false);
  const [reply, setReply] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { team, robot, thread, children, status, requests } = item;
  const taskChildren = item.subtasks;
  const memberChildren = children.filter(t => !t.child && !taskChildren.some(s => s.thread === t));
  const question = team?.waiting_question || taskChildren.find(s => s.card.state === 'waiting' && s.card.choices?.length)?.card;
  const canAnswer = online && team && question?.task_id && question.question?.trim() && question.choices?.length && question.choices.every(c => c?.trim()) && device.features?.includes('teams-answer');
  const canReply = online && (team
    ? device.features?.includes('teams-v2') && !requests.length && (!question || canAnswer)
    : thread && status !== 'waiting' && canSay(thread).ok);
  const invoke = async (action: string, data = {}) => {
    if (!online || busy) return;
    setBusy(true);
    try {
      if (thread) await say(thread, reply!.trim());
      else if (team && action === 'team_say') await supplement(team.id, (data as { text: string }).text);
      else if (team) await workAction(action, { team: team.id, ...data });
      onToast(action === 'team_resume' ? '已继续' : '已送达');
      setReply(null);
      onChanged();
    } catch (err: any) { onToast(err.message || '操作失败', true); }
    finally { setBusy(false); }
  };
  const open = () => team ? onOpenTeam(team) : thread ? onOpen(thread) : setExpanded(!expanded);
  const taskDone = taskChildren.filter(({card}) => ['completed','done'].includes(card.state)).length;
  const taskTotal = taskChildren.length;
  const due = item.retry_at && status === 'paused' ? `${formatExactTime(item.retry_at).slice(11, 16)} 自动继续`
    : robot?.next && status === 'scheduled' ? `下次 ${formatNextDue(robot.next)}` : '';
  const progress = (robot && due && item.progress ? `${due} · ${item.progress}` : due) || (robot && !robot.on && status === 'paused' ? '已停用' : '') || (status !== 'waiting' && item.progress) || (status && RemoteWork.label(status, team));
  const who = item.tool && toolShort(item.tool);
  const waiting = status === 'waiting';
  const taskProgress = taskTotal ? `${taskDone}/${taskTotal} 完成` : '';
  return <article class="home-list-card work-card" data-work={item.key}>
    <div class="work-line">
      <button class="work-open" onClick={open}>
        <span class="work-title"><strong>{item.title}</strong><span>{projectName(item.project)}</span></span>
        <span class="work-progress">{[taskProgress, who, progress].filter(Boolean).join(' · ')}</span>
      </button>
      {team && status === 'paused' && !item.archived && <button class="link-btn" disabled={!online || busy} onClick={() => void invoke('team_resume')}>继续</button>}
      {!waiting && canReply && <button class="link-btn" disabled={busy} onClick={() => setReply(reply === null ? '' : null)}>补充</button>}
      {!!(memberChildren.length || robot || taskTotal > 3) && <button class="work-toggle" aria-label="成员与子任务" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? '▾' : '›'}</button>}
    </div>
    {waiting && requests.map(t => <Approval key={`${t.key}:${t.terminal?.id}:${t.terminal?.seq}:${t.record?.ask?.id}`}
      thread={t} online={online} onOpen={onOpen} onChanged={() => { onChanged(); void reload(); }} />)}
    {waiting && (question || !requests.length) && <div class="work-actions">
      <RequestText text={question?.question || (team && team.phase === 'decision' ? leaderMessage(team) : team?.note) || ''} />
      {canAnswer && question?.choices?.map((choice, i) =>
        <button key={i} class="btn quiet" disabled={busy} onClick={() => void invoke('team_answer', teamAnswerFields(question, i))}>{choice}</button>)}
      {!question && canReply && team?.mode === 'lead' && team.phase === 'decision' && RemoteWork.ANSWERS.map(([label, text], i) =>
        <button key={label} class={`btn ${i ? 'quiet' : 'primary'}`} disabled={busy} onClick={() => void invoke('team_say', { text })}>{label}</button>)}
      {canReply && <button class="link-btn" disabled={busy} onClick={() => setReply(reply === null ? '' : null)}>补充…</button>}
      {!canAnswer && <button class="link-btn" onClick={open}>打开查看</button>}
    </div>}
      {reply !== null && <form class="work-reply" onSubmit={e => {
        e.preventDefault();
        if (reply.trim()) void invoke('team_say', { text: reply.trim() });
      }}><input autoFocus aria-label="补充" maxLength={4000} value={reply} onInput={e => setReply(e.currentTarget.value)} />
        <button class="btn primary" disabled={!online || busy || !reply.trim()}>发送</button></form>}
    {!!taskChildren.length && <div class="work-subtasks" aria-label="子任务">
      {taskChildren.slice(0, expanded ? undefined : 3).map(({card, thread: child}) => {
        const summary = firstLine(taskText(card));
        const target = child || model.byTerminal.get(card.terminal);
        return <button key={card.task_id} type="button" data-state={card.state} onClick={() => target ? onOpen(target) : open()}>
          <span class="work-subtask-title">{firstLine(card.title) || '子任务'}</span>
          <span class="work-subtask-state">{toolShort(card.tool)} · {taskLabels[card.state] || card.state}</span>
          {summary && card.state !== 'waiting' && <span class="work-subtask-summary">{summary}</span>}
        </button>;
      })}
      {!expanded && taskTotal > 3 && <button type="button" class="work-subtasks-more" onClick={() => setExpanded(true)}>还有 {taskTotal - 3} 个</button>}
    </div>}
    {expanded && <div class="work-children">
      {robot && <RobotActions robot={robot} device={device} threads={model.all} online={online} reload={reload} onOpen={onOpen} onToast={onToast} onChanged={onChanged} />}
      {memberChildren.map(t => <button key={t.key} onClick={() => onOpen(t)}>
        <span class="tool-mark" style={toolBadgeStyle(t.tool)}>{toolMeta(t.tool).mono}</span>
        <span>{[team?.former?.some(f => f.session === t.session && f.tool === t.tool) ? '前任领队' : toolShort(t.tool), firstLine(t.title), firstLine(t.preview)].filter(Boolean).join(' · ')}</span>
      </button>)}
    </div>}
  </article>;
}

export function Home(props: Props) {
  const { device, connected, model, onOpen, onToast, onChanged } = props;
  const { groups, counts, errors, reload, loading } = useWork();
  const [board, setBoard] = useState(false);
  const [filter, setFilter] = useState<Group>();
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);
  if (!device) return <div class="boot" role="status">正在读取任务…</div>;
  const online = connected && device.online;
  const quotas = summarizeAllQuotas(device, now);
  const hot = quotas.find(q => ['critical', 'exhausted'].includes(q.level));
  const peer = hot && pickHealthyPeerTool(hot.tool, device, now);
  const card = (item: WorkItem) => <WorkCard key={item.key} {...props} device={device} online={online} item={item} />;
  const section = (key: Group) => {
    const rows = groups.get(key)!;
    const title = <span class="home-sec-head"><span>{groupLabel(key)}</span><span class="sec-count">{counts[key]}</span></span>;
    const content = rows.length ? <PagedGrid items={rows} render={card} className="work-list" /> : null;
    if (!rows.length && !board && !filter) return null;     // (the figures above say so already)
    return <section class="home-sec work-group" key={key} data-group={key}>
      {!board && !filter && ['scheduled', 'archived'].includes(key)
        ? <details><summary>{title}</summary>{content}</details> : <><h2>{title}</h2>{content}</>}
    </section>;
  };
  return <main class="home" data-console-idle={filter || board ? 'keep' : undefined}>
    <div class="home-inner">
      <header class="home-head">
        <div class="home-head-text"><h1>任务</h1></div>
        <div class="seg" role="group" aria-label="任务视图">
          {['列表', '看板'].map((name, i) => <button key={name} class={board === !!i ? 'on' : ''} aria-pressed={board === !!i} onClick={() => setBoard(!!i)}>{name}</button>)}
        </div>
      </header>
      <div class="home-kpi-strip" role="group" aria-label="任务筛选">
        {RemoteWork.STATES.map(key => <button key={key} data-status={key} class={`kpi-cell${key === filter ? ' is-on' : ''}`} aria-pressed={key === filter}
          onClick={() => setFilter(key === filter ? undefined : key)}>
          <span class="kpi-label">{groupLabel(key)}</span><strong class="kpi-val">{counts[key]}</strong>
        </button>)}
      </div>
      {!online ? <div class="home-offline" role="status">{connected ? '电脑已离线' : '正在重新连接电脑'}<button class="link-btn" onClick={onChanged}>立即重连</button></div>
        : !!errors.length && <div class="home-error" role="alert">{errors.join('、')}读取失败，显示上次读取的内容<button class="link-btn" disabled={loading} onClick={reload}>重试</button></div>}
      <div class={board ? 'work-board' : 'work-sections'} tabIndex={board ? 0 : undefined}>
        {filter ? section(filter) : board ? workGroups.map(section) : <>
          {workGroups.filter(key => key !== 'scheduled' && key !== 'archived').map(section)}
          {!!(counts.scheduled + counts.archived) && <div class="home-list-card work-history">{section('scheduled')}{section('archived')}</div>}
        </>}
      </div>
      {!device.workspaces?.length && <button class="btn primary" onClick={props.onAddProject}>添加项目文件夹</button>}
      {!!quotas.length && <div class="home-quota-strip" aria-label="AI 额度与重置时间" tabIndex={0}>
        {quotas.map(q => <span class={`hq-item is-${q.level}`} key={q.tool} title={q.resetText || q.why}>
          <b>{toolShort(q.tool)}</b>{q.hasWindows ? q.level === 'exhausted' ? '已用完' : `剩 ${remainingLabel(q.remaining)}` : q.awaitingReset ? '等待更新' : q.billingText || q.why || '额度未知'} {q.shortReset || q.resetText}
        </span>)}
        {peer && <span>建议改用 {peer.label}</span>}
        <button class="link-btn" onClick={props.onSettings}>额度详情</button>
      </div>}
      <LegacyRules features={device.features || []} online={online} model={model} onOpen={onOpen} onToast={onToast} now={now} />
    </div>
  </main>;
}
