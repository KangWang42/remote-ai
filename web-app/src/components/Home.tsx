import type { ComponentChildren } from 'preact';
import { useEffect, useMemo, useState } from 'preact/hooks';
import { say } from '../runtime/actions';
import { workAction } from '../runtime/api';
import { remainingLabel, summarizeAllQuotas } from '../runtime/quota';
import { firstLine, taskLabels, taskText, type TaskSnapshot } from '../runtime/taskMessages';
import { canSay, teamToolsFor, type Thread, type ThreadModel } from '../runtime/threads';
import { workSubject } from '../runtime/tidy';
import { formatExactTime, formatRelativeTime } from '../runtime/time';
import { formatNextDue } from '../runtime/timing';
import { OPEN_PROJECT, projectName, teamAnswerFields, toolLabel, toolShort, type DeviceInfo, type TeamCardEntry } from '../runtime/types';
import { groupLabel, leaderMessage, type Group, type WorkItem } from '../runtime/work';
import { Approval, RequestText } from './Approval';
import { ContextMenu, SEP, type MenuItem, type MenuState } from './ContextMenu';
import { LegacyRules } from './LegacyRules';
import { MarkdownView } from './MarkdownView';
import { supplement } from './NewThread';
import { PagedGrid } from './PagedGrid';
import { RobotActions } from './Robots';
import { Dots } from './Sidebar';
import { useWork } from './WorkProvider';

interface Props {
  device: DeviceInfo | null;
  connected: boolean;
  model: ThreadModel;
  menuOf: (item: WorkItem) => MenuItem[];
  onOpen: (t: Thread) => void;
  onOpenTeam: (card: TeamCardEntry) => void;
  onRead: (items: WorkItem[]) => void;
  onAddProject: () => void;
  onSettings: () => void;
  onToast: (text: string, bad?: boolean) => void;
  onChanged: () => void;
}
interface RowProps extends Props {
  item: WorkItem; device: DeviceInfo; online: boolean; now: number;
  picked?: boolean; picking: boolean; onPick: (key: string) => void; onSelect: () => void;
  showMenu: (items: MenuItem[], at: HTMLElement | MouseEvent) => void;
}

/** A piece of a collaboration: what came of it can be read whole, one that failed can be tried again. */
function SubtaskRow({ snapshot: { card, thread }, team, online, device, onOpen, onToast, showMenu }: RowProps & { snapshot: TaskSnapshot; team: string }) {
  const { tidy } = useWork();
  const [busy, setBusy] = useState(false);
  const failed = card.state === 'failed';
  const text = card.state === 'waiting' ? '' : taskText(card).trim();
  const title = firstLine(card.title) || '子任务';
  const again = async (tool = '') => {
    setBusy(true);
    try { await tidy.retry(team, card, tool); onToast(tool ? `已交给 ${toolLabel(tool)}` : '已重试'); }
    catch (err: any) { onToast(err?.message || '没有完成', true); }
    finally { setBusy(false); }
  };
  const others = teamToolsFor(device).filter(tool => tool !== card.tool);
  const head = <>
    <span class="sub-title">{title}</span>
    <span class="sub-state">{toolShort(card.tool)} · {taskLabels[card.state] || card.state}</span>
    {text && <span class="sub-text">{firstLine(text)}</span>}
  </>;
  return <div class="sub-row" data-state={card.state}>
    {text ? <details class="sub-main"><summary>{head}</summary><div class="sub-full"><MarkdownView text={text} /></div></details> : <div class="sub-main sub-plain">{head}</div>}
    <span class="sub-acts">
      {failed && online && team && device.features?.includes('teams-v2') && <>
        <button type="button" class="mini-btn" disabled={busy} onClick={() => void again()}>重试</button>
        {!!others.length && <button type="button" class="mini-btn" aria-haspopup="menu" disabled={busy}
          onClick={e => showMenu(others.map(tool => ({ label: toolLabel(tool), run: () => void again(tool) })), e.currentTarget)}>换 AI</button>}
      </>}
      {thread && <button type="button" class="mini-btn quiet" onClick={() => onOpen(thread)}>打开</button>}
    </span>
  </div>;
}

function WorkRow(p: RowProps) {
  const { item, device, online, model, now, picking, picked, onOpen, onOpenTeam, onToast, onChanged } = p;
  const { reload } = useWork();
  const [expanded, setExpanded] = useState(false);
  const [reply, setReply] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { team, robot, thread, status, requests, subtasks } = item;
  // (put away, unless something in it is at work or asks)
  const away = RemoteWork.shelved(item);
  const waiting = status === 'waiting' && !away;
  const question = team?.waiting_question || subtasks.find(s => s.card.state === 'waiting' && s.card.choices?.length)?.card;
  const canAnswer = online && team && question?.task_id && question.question?.trim() && question.choices?.length && question.choices.every(c => c?.trim()) && device.features?.includes('teams-answer');
  const canReply = online && !away && (team
    ? device.features?.includes('teams-v2') && !requests.length && (!question || canAnswer)
    : thread && !requests.length && canSay(thread).ok);
  const invoke = async (action: string, data: Record<string, unknown> = {}) => {
    if (!online || busy) return;
    setBusy(true);
    try {
      if (thread) await say(thread, String(data.text));
      else if (team && action === 'team_say') await supplement(team.id, String(data.text));
      else if (team) await workAction(action, { team: team.id, ...data });
      onToast('已送达');
      setReply(null);
      onChanged();
    } catch (err: any) { onToast(err.message || '操作失败', true); }
    finally { setBusy(false); }
  };
  const open = () => team ? onOpenTeam(team) : thread ? onOpen(thread) : setExpanded(!expanded);
  const settled = subtasks.filter(({ card }) => ['completed', 'done'].includes(card.state)).length;
  const due = item.retry_at && status === 'paused' ? `${formatExactTime(item.retry_at).slice(11, 16)} 自动继续`
    : robot?.next && status === 'scheduled' ? `下次 ${formatNextDue(robot.next)}` : '';
  const progress = [due || (robot && !robot.on && status === 'paused' ? '已停用' : ''),
    waiting ? '' : item.progress].filter(Boolean).join(' · ') || (status && !waiting ? RemoteWork.label(status, team) : '');
  const project = item.project ? projectName(item.project) : team?.auto_dir || robot?.auto_dir ? OPEN_PROJECT : '';
  const failed = subtasks.filter(s => s.card.state === 'failed');
  const shown = away ? [] : expanded ? subtasks : status === 'done' ? [] : failed;
  const menu = (): MenuItem[] => [...(canReply && !waiting ? [{ label: '补充…', run: () => setReply('') }] : []), ...(robot ? [{ label: '记录与设置', run: () => setExpanded(true) }] : []), ...p.menuOf(item), SEP, { label: '多选', run: () => (p.onSelect(), p.onPick(item.key)) }];
  const time = item.at ? formatRelativeTime(item.at, now) : '';
  return <article class={`work-row${picked ? ' picked' : ''}${waiting ? ' asks' : ''}`} data-work={item.key} data-status={away ? 'archived' : status || 'quiet'}>
    <div class="work-line" onContextMenu={e => { if (!picking) { e.preventDefault(); p.showMenu(menu(), e); } }}>
      {picking ? <span class={`row-check${picked ? ' on' : ''}`} aria-hidden="true">{picked ? '✓' : ''}</span>
        : <span class="state-dot" aria-hidden="true" />}
      <button type="button" class="work-open" aria-pressed={picking ? !!picked : undefined} title={item.title}
        onClick={() => picking ? p.onPick(item.key) : open()}>{item.title}</button>
      <span class="work-progress">{subtasks.length > 0 && <button type="button" class="sub-toggle" aria-expanded={expanded}
        disabled={picking} onClick={() => setExpanded(!expanded)}>子任务 {settled}/{subtasks.length}<i aria-hidden="true">›</i></button>}<span>{progress}</span></span>
      <span class="work-where">{project}</span>
      <span class="work-who">{item.tool && toolShort(item.tool)}</span>
      <time class="work-time" title={item.at ? formatExactTime(item.at) : undefined}>{time}</time>
      <span class="row-end">
        {item.fresh && !picking && <button type="button" class="row-quick-act" onClick={() => p.onRead([item])}>已读</button>}
        {!picking && <button type="button" class="row-more" aria-label={`${item.title}：更多操作`} aria-haspopup="menu" onClick={e => p.showMenu(menu(), e.currentTarget)}><Dots /></button>}
      </span>
    </div>
    {waiting && !picking && <>
      {requests.map(t => <div class="work-ask" key={`${t.key}:${t.terminal?.id}:${t.terminal?.seq}:${t.record?.ask?.id}`}>
        <Approval thread={t} online={online} onOpen={onOpen} onChanged={() => { onChanged(); void reload(); }} /></div>)}
      {(question || !requests.length) && <div class="work-ask"><div class="work-actions">
        <RequestText text={question?.question || (team && team.phase === 'decision' ? leaderMessage(team) : team?.note) || ''} />
        {canAnswer && question?.choices?.map((choice, i) =>
          <button key={i} type="button" class="btn quiet" disabled={busy} onClick={() => void invoke('team_answer', teamAnswerFields(question, i))}>{choice}</button>)}
        {!question && canReply && team?.mode === 'lead' && team.phase === 'decision' && RemoteWork.ANSWERS.map(([label, text], i) =>
          <button key={label} type="button" class={`btn ${i ? 'quiet' : 'primary'}`} disabled={busy} onClick={() => void invoke('team_say', { text })}>{label}</button>)}
        {canReply && reply === null && <button type="button" class="link-btn" disabled={busy} onClick={() => setReply('')}>补充…</button>}
        {!canAnswer && !canReply && <button type="button" class="btn primary" onClick={open}>{team ? '去答复' : '去确认'}</button>}
      </div></div>}
    </>}
    {reply !== null && <form class="work-reply" onSubmit={e => {
      e.preventDefault();
      if (reply.trim()) void invoke('team_say', { text: reply.trim() });
    }}><input autoFocus aria-label="补充" maxLength={4000} value={reply} onInput={e => setReply(e.currentTarget.value)}
      onKeyDown={e => { if (e.key === 'Escape') setReply(null); }} />
      <button type="button" class="btn quiet" onClick={() => setReply(null)}>取消</button>
      <button class="btn primary" disabled={!online || busy || !reply.trim()}>发送</button></form>}
    {!!shown.length && !picking && <div class="work-subs" aria-label="子任务">
      {shown.map(s => <SubtaskRow key={s.card.task_id} {...p} snapshot={s} team={team?.mode === 'lead' ? team.id : ''} />)}
    </div>}
    {expanded && robot && <div class="work-subs"><RobotActions robot={robot} device={device} threads={model.all} online={online} reload={reload} onOpen={onOpen} onToast={onToast} onChanged={onChanged} /></div>}
  </article>;
}

/** What the page lists: the states, conversations with nothing to tell, and what has just finished. */
type Shelf = Group | 'quiet' | 'fresh';
const OPEN: Shelf[] = ['waiting', 'running', 'fresh', 'failed', 'paused'];
const FOLDED: Shelf[] = ['done', 'scheduled', 'quiet', 'archived'];

export function Home(props: Props) {
  const { device, connected, model, onOpen, onToast, onChanged } = props;
  const { groups, quiet, counts, errors, reload, loading, items, tidy } = useWork();
  const [filter, setFilter] = useState<Group>();
  const [unfolded, setUnfolded] = useState<Record<string, boolean>>({});
  const [picked, setPicked] = useState<Set<string> | null>(null);
  const [menu, setMenu] = useState<MenuState | null>(null);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    if (!picked) return;
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape' && !e.defaultPrevented) { e.preventDefault(); setPicked(null); } };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [!picked]);
  const chosen = useMemo(() => picked ? items.filter(i => picked.has(i.key)) : [], [picked, items]);
  if (!device) return <div class="boot" role="status">正在读取任务…</div>;
  const online = connected && device.online;
  const quotas = summarizeAllQuotas(device, now);
  const fresh = groups.get('done')!.filter(i => i.fresh), finished = groups.get('done')!.filter(i => !i.fresh);
  const rowsOf = (key: Shelf) => key === 'quiet' ? quiet : key === 'fresh' ? fresh : key === 'done' ? finished : groups.get(key)!;
  const pick = (key: string) => setPicked(prev => {
    const next = new Set(prev || []);
    if (!next.delete(key)) next.add(key);
    return next;
  });
  const pickAll = (rows: WorkItem[]) => setPicked(prev => {
    const next = new Set(prev || []), all = rows.every(i => next.has(i.key));
    for (const i of rows) if (all) next.delete(i.key); else next.add(i.key);
    return next;
  });
  const showMenu: RowProps['showMenu'] = (list, at) => {
    const box = at instanceof HTMLElement ? at.getBoundingClientRect() : null;
    setMenu({ items: list, x: box ? box.right - 190 : (at as MouseEvent).clientX, y: box ? box.bottom + 4 : (at as MouseEvent).clientY });
  };
  const row = (item: WorkItem) => <WorkRow key={item.key} {...props} device={device} online={online} now={now} item={item}
    picking={!!picked} picked={picked?.has(item.key)} onPick={pick} onSelect={() => setPicked(new Set())} showMenu={showMenu} />;
  const act = (key: Shelf): ComponentChildren => {
    const rows = rowsOf(key);
    if (!rows.length) return null;
    if (picked) return <button type="button" class="link-btn" onClick={() => pickAll(rows)}>{rows.every(i => picked.has(i.key)) ? '取消全选' : '全选'}</button>;
    if (key === 'fresh') return <button type="button" class="link-btn" onClick={() => props.onRead(rows)}>全部已读</button>;
    return key === 'done' && <button type="button" class="link-btn" disabled={!online} onClick={() => tidy.archive(rows.map(workSubject))}>全部归档</button>;
  };
  const list = (rows: WorkItem[]) => <PagedGrid items={rows} render={row} pageSize={20} className="work-list" />;
  const name = (key: Shelf) => key === 'quiet' ? '历史对话' : key === 'fresh' ? '刚完成' : key === 'done' && fresh.length ? '其他已完成' : groupLabel(key);
  const section = (key: Shelf) => {
    const rows = rowsOf(key);
    if (!rows.length) return null;
    return <section class="work-group" key={key} data-group={key}>
      <div class="group-head"><h2>{name(key)}</h2>{act(key)}</div>
      <div class="work-panel">{list(rows)}</div>
    </section>;
  };
  const folds = FOLDED.filter(key => rowsOf(key).length);
  const busy = OPEN.some(key => rowsOf(key).length);
  const clear = (act: 'archive' | 'remove') => async () => {
    const list = chosen.map(workSubject);
    if (act === 'archive') tidy.archive(list); else await tidy.remove(list);
    if (list.some(one => tidy.hides(one.key))) setPicked(null);
  };
  return <main class="home" data-console-idle={filter || picked ? 'keep' : undefined}>
    <div class="home-inner">
      <header class="home-head">
        <h1>任务</h1>
        {!!items.length && <button type="button" class="link-btn" onClick={() => setPicked(picked ? null : new Set())}>{picked ? '取消' : '多选'}</button>}
      </header>
      <div class="state-strip" role="group" aria-label="任务筛选">
        {RemoteWork.STATES.map(key => <button key={key} type="button" data-status={key} class={`${key === filter ? 'on' : ''}${counts[key] ? '' : ' none'}`} aria-pressed={key === filter}
          onClick={() => setFilter(key === filter ? undefined : key)}><span>{groupLabel(key)}</span><b>{counts[key]}</b></button>)}
      </div>
      {!online ? <div class="home-offline" role="status">{connected ? '电脑已离线' : '正在重新连接电脑'}<button type="button" class="link-btn" onClick={onChanged}>立即重连</button></div>
        : !!errors.length && <div class="home-error" role="alert">{errors.join('、')}读取失败，显示上次读取的内容<button type="button" class="link-btn" disabled={loading} onClick={reload}>重试</button></div>}
      {filter ? groups.get(filter)!.length ? (filter === 'done' ? ['fresh', 'done'] as Shelf[] : [filter]).map(section) : <p class="work-empty">没有{groupLabel(filter)}的任务</p> : <>
        {OPEN.map(section)}
        {!busy && <p class="work-empty">现在没有要处理的任务</p>}
        {!!folds.length && <div class="work-panel work-folds">{folds.map(key => <section key={key} data-group={key} class="work-group">
          <div class="fold-head">
            <button type="button" aria-expanded={!!unfolded[key]} onClick={() => setUnfolded(prev => ({ ...prev, [key]: !prev[key] }))}>
              <i aria-hidden="true">›</i>{name(key)}<b>{rowsOf(key).length}</b></button>
            {act(key)}
          </div>
          {unfolded[key] && list(rowsOf(key))}
        </section>)}</div>}
      </>}
      {!device.workspaces?.length && <button type="button" class="btn primary" onClick={props.onAddProject}>添加项目文件夹</button>}
      {!!quotas.length && <button type="button" class="home-quota-strip" aria-label="AI 额度与重置时间，打开设置" onClick={props.onSettings}>
        {quotas.map(q => <span class={`hq-item is-${q.level}`} key={q.tool} title={q.resetText || q.why}>
          <b>{toolShort(q.tool)}</b>
          {q.hasWindows && <span class="hq-bar" aria-hidden="true"><i style={{ width: `${Math.max(0, Math.min(100, q.remaining))}%` }} /></span>}
          <span class="hq-text">{q.hasWindows ? `${q.windowLabel}${q.level === 'exhausted' ? '已用完' : `剩 ${remainingLabel(q.remaining)}`}` : q.awaitingReset ? '等待更新' : q.billingText || q.why || '额度未知'}{(q.shortReset || q.resetText) && ` · ${q.shortReset || q.resetText}`}</span>
        </span>)}
      </button>}
      <LegacyRules features={device.features || []} online={online} model={model} onOpen={onOpen} onToast={onToast} now={now} />
    </div>
    {picked && <div class="pick-bar" role="region" aria-label="多选操作">
      <span>已选 {chosen.length} 项</span>
      <button type="button" class="btn quiet" disabled={!online || !chosen.some(i => !i.archived && !RemoteTidy.why.archive(workSubject(i)))} onClick={clear('archive')}>归档</button>
      <button type="button" class="btn quiet is-danger" disabled={!online || !chosen.length} onClick={clear('remove')}>删除</button>
      <button type="button" class="link-btn" onClick={() => setPicked(null)}>完成</button>
    </div>}
    {menu && <ContextMenu {...menu} onClose={() => setMenu(null)} />}
  </main>;
}
