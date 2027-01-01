import { useEffect, useRef, useState } from 'preact/hooks';
import { fetchOverview, workAction } from '../runtime/api';
import { teamToolsFor } from '../runtime/threads';
import { formatExactTime, formatRelativeTime } from '../runtime/time';
import { autonomyLabels, projectsOf, taskProject, teamAnswerFields, toolBadgeStyle, toolLabel, toolMeta, type Autonomy } from '../runtime/types';
import { Composer } from './Composer';
import { ContextMenu, type MenuState } from './ContextMenu';
import { Dialog } from './Dialog';
import { MarkdownView } from './MarkdownView';
import { ProjectTags } from './NewThread';
import { Dots } from './Sidebar';

/** A piece of work the leader gave out (docs/PROTOCOL.md, `tasks` of a team). */
interface TeamTask {
  task_id: string;
  ask_id?: string;
  tool: string;
  title: string;
  state: string;
  /** Which of the task's projects it works in, where there are several. */
  dir?: string;
  terminal?: string;
  session?: string;
  note?: string;
  error?: string;
  question?: string;
  close_error?: string;
  choices?: string[];
  said?: string;
}

interface Team {
  id: string;
  dir: string;
  dirs?: string[];
  auto_dir?: boolean;
  mode: string;
  goal: string;
  state: string;
  autonomy?: Autonomy;
  roster?: Array<{ role: string; tool: string }>;
  note?: string;
  phase?: string;
  round?: number;
  rounds?: number;
  tools?: string[];
  members?: Record<string, string>;
  member_sessions?: Record<string, { id: string; tool: string }>;
  awaited?: string[];
  failed?: Record<string, string>;
  candidates?: Array<{ tool: string; summary?: string }>;
  picked?: string;
  tasks?: TeamTask[];
  log?: Array<{ at: number; who: string; text: string }>;
}

interface Props {
  id: string;
  features: string[];
  onOpenMember: (tool: string, session: string, terminal: string) => void;
  onGone: () => void;
  onChanged: () => void;
}

const MODE: Record<string, string> = { lead: '分工', review: '写审', compare: '比稿', panel: '会审' };
const STATE: Record<string, string> = { running: '进行中', choose: '待选方案', paused: '已暂停', done: '已完成', stopped: '已停止', failed: '出错' };

const TASK_STATE: Record<string, string> = { queued: '排队', running: '进行中', waiting: '等回答', completed: '已完成', failed: '没做成', cancelled: '已停止' };
const isOpen = (task: TeamTask) => task.state === 'running' || task.state === 'waiting' || task.state === 'queued';

function inferTool(team: Team, role: string): string {
  const seat = team.member_sessions?.[role];
  if (seat?.tool) return seat.tool;
  const member = team.roster?.find((r) => r.role === role);
  if (member) return member.tool;
  if (role.startsWith('discuss:')) return role.slice(8);
  if (role === 'writer' || role === 'leader') return team.tools?.[0] || '';
  if (role === 'reviewer') return team.tools?.[1] || team.tools?.[0] || '';
  return role;
}

function roleName(role: string): string {
  if (role === 'user') return '你';
  if (role === 'leader') return '领队';
  if (role === 'writer') return '写';
  if (role === 'reviewer') return '审';
  const m = /^member-(\d)$/.exec(role);
  return m ? `成员 ${m[1]}` : role;
}

function Report({ text }: { text: string }) {
  const [expanded, setExpanded] = useState(false);
  const long = text.length > 360 || text.split('\n').length > 7;
  return (
    <div class="team-report">
      {long && !expanded ? <div class="report-preview">{text.slice(0, 360)}</div> : <MarkdownView text={text} />}
      {long && <button type="button" class="link-btn" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        {expanded ? '收起' : '展开全文'}
      </button>}
    </div>
  );
}

interface SwapTarget { role: string; tool: string; title: string }

function SwapDialog({ target, onClose, onPick }: { target: SwapTarget; onClose: () => void; onPick: (tool: string) => void }) {
  const [tools, setTools] = useState<string[] | null>(null);
  const [problem, setProblem] = useState('');
  useEffect(() => {
    const abort = new AbortController();
    fetchOverview(0, 0, abort.signal).then(({ device }) => {
      const available = teamToolsFor(device || null);
      if (!abort.signal.aborted) setTools(['claude', 'codex', 'agy'].filter((tool) => tool !== target.tool && available.includes(tool)));
    }).catch((err) => {
      if (!abort.signal.aborted) setProblem(err?.message || '读取可用 AI 失败');
    });
    return () => abort.abort();
  }, [target]);
  return (
    <Dialog title={target.role === 'leader' ? '换领队 AI' : '换 AI 接手'} onClose={onClose}>
      <div class="swap-options">
        <strong>{target.title} · 当前由 {toolLabel(target.tool)} 负责</strong>
        {problem ? <span class="auto-bad" role="alert">{problem}</span> : !tools ? '正在读取可用 AI…' : !tools.length ? '没有其他可用的 AI' : (
          <div class="decision-actions">
            {tools.map((tool) => <button key={tool} type="button" class="btn quiet" onClick={() => onPick(tool)}>{toolLabel(tool)}</button>)}
          </div>
        )}
      </div>
    </Dialog>
  );
}

/** An Agent task: what it is to do, who is in it and how far they are, and telling it more. */
export function TeamView(props: Props) {
  return <TeamDetail key={props.id} {...props} />;
}

function TeamDetail({ id, features, onOpenMember, onGone, onChanged }: Props) {
  const [team, setTeam] = useState<Team | null>(null);
  const [problem, setProblem] = useState('');
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState(false);
  const [target, setTarget] = useState('leader');
  const [insert, setInsert] = useState<{ nonce: number; text: string; mode: 'return' } | null>(null);
  const [swap, setSwap] = useState<SwapTarget | null>(null);
  const root = useRef<HTMLElement>(null);
  const candidates = useRef<HTMLElement>(null);
  const request = useRef(0);
  const [menu, setMenu] = useState<MenuState | null>(null);
  const terminalState = team ? ['done', 'stopped', 'failed'].includes(team.state) : false;

  const load = async () => {
    const version = ++request.current;
    try {
      const res = await workAction<{ teams?: Team[] }>('teams');
      if (request.current !== version) return;
      const found = (res.teams || []).find((t) => t.id === id);
      if (!found) onGone();
      else {
        setTeam(found);
        setProblem('');
      }
    } catch (err: any) {
      if (request.current === version) setProblem(err?.message || '读不到 Agent 任务');
    }
  };

  useEffect(() => () => { request.current++; }, []);

  useEffect(() => {
    let alive = true;
    let inFlight = false;
    const poll = async (force = false) => {
      if (!alive || inFlight) return;
      if (!force && document.hidden) return;
      inFlight = true;
      try {
        await load();
      } finally {
        inFlight = false;
      }
    };
    poll(true);
    const intervalMs = terminalState ? 15000 : 3000;
    const timer = window.setInterval(() => poll(false), intervalMs);
    const onVis = () => {
      if (!document.hidden) poll(false);
    };
    document.addEventListener('visibilitychange', onVis);
    return () => {
      alive = false;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVis);
    };
  }, [id, terminalState]);

  const doWork = async (action: string, more: Record<string, unknown> = {}) => {
    if (busy) return;
    setBusy(true);
    setActionError('');
    try {
      await workAction(action, { team: id, ...more });
      if (action === 'team_remove') onGone();
      else if (root.current) await load();
      onChanged();
    } catch (err: any) {
      setActionError(err?.message || '没有完成');
    } finally {
      setBusy(false);
    }
  };

  if (!team) return <main class="thread">{problem ? <div class="banner bad">{problem}</div> : <div class="pane-empty">正在读取 Agent 任务…</div>}</main>;

  const running = team.state === 'running';
  const lead = team.mode === 'lead';
  const controls = features.includes('teams-v2');
  const canAnswer = features.includes('teams-answer');
  const compare = team.mode === 'compare';
  const choosing = team.state === 'choose';
  const canSend = controls && !(compare && (team.state === 'done' || team.state === 'stopped'));
  const leader = inferTool(team, 'leader');
  const panel = team.mode === 'panel';
  const decision = team.phase === 'decision' && team.state === 'paused';
  const name = (role: string) => panel && role === 'writer' ? '主笔' : panel && team.tools?.includes(role) ? `审查 · ${toolLabel(role)}` : roleName(role);
  const tasks = team.tasks || [];
  const waiting = tasks.filter((task) => task.state === 'waiting');
  const openTask = (task: TeamTask) => onOpenMember(task.tool, task.session || '', task.terminal || '');
  const direct = (task: TeamTask) => {
    setTarget(task.task_id);
    root.current?.querySelector<HTMLTextAreaElement>('[data-composer-input]')?.focus();
  };
  const log = (team.log || []).slice().sort((a, b) => a.at - b.at);
  const review = team.state === 'done' || choosing;
  const recent = review ? log.slice().reverse() : [];
  const report = recent.find((step) =>
    step.who === (lead ? 'leader' : 'writer') && step.text.trim() && !/^(开始|收到)：/.test(step.text));
  const summary = report?.text || team.note || recent.find((step) => step.who === '结果')?.text;
  // what is at work first, then what is over, the latest first
  const work = tasks.filter(isOpen).concat(tasks.filter((t) => !isOpen(t)).reverse());
  const members = Object.entries(team.members || {}).filter(([role]) => team.mode !== 'lead' || role === 'leader');

  return (
    <main ref={root} class="thread team-detail">
      <header class="thread-head">
        <div class="head-main">
          <span class="tool-mark team-mark">代</span>
          <h1 class="head-title" title={team.goal}>
            {team.goal || 'Agent 任务'}
          </h1>
          {waiting.length ? <span class="head-state st-bad">等你确认</span>
            : <span class={`chip soft st-${team.state}`}>{STATE[team.state] || team.state}</span>}
        </div>
        <div class="head-meta">
          <span class="chip soft">{MODE[team.mode] || team.mode}</span>
          {!compare && features.includes('teams-autonomy') && team.autonomy && <span class="chip soft">{autonomyLabels[team.autonomy]}</span>}
          <ProjectTags dirs={projectsOf(team)} auto={team.auto_dir} max={3} />
          {(team.mode === 'review' || panel) && team.rounds ? (
            <span class="chip soft">
              第 {team.round || 1} / {team.rounds} 轮
            </span>
          ) : null}
          {panel && running && <span class="chip soft">{team.phase === 'inspect' ? '独立审查' : team.phase === 'brief' ? '交接中' : '主笔汇总'}</span>}
        </div>
        <div class="head-actions">
          {running ? (
            <button type="button" class="btn quiet small" disabled={busy} onClick={() => doWork('team_stop')}>
              停止
            </button>
          ) : team.state === 'paused' && !decision ? (
            <button type="button" class="btn quiet small" disabled={busy} onClick={() => doWork('team_resume')}>
              继续
            </button>
          ) : null}
          <button
            type="button"
            class="icon-btn"
            title="更多"
            disabled={busy}
            onClick={(e) =>
              setMenu({
                x: (e as MouseEvent).clientX,
                y: (e as MouseEvent).clientY,
                items: [
                  ...(lead && controls ? [
                    { label: '换领队 AI', run: () => setSwap({ role: 'leader', tool: leader, title: '领队' }) },
                    { label: '重启领队', hint: toolLabel(leader), run: () => {
                      if (window.confirm(`用 ${toolLabel(leader)} 重新启动领队对话？`)) void doWork('team_swap', { role: 'leader', tool: leader });
                    } },
                  ] : []),
                  {
                    label: '删除 Agent 任务',
                    danger: true,
                    disabled: running ? '先停止' : false,
                    run: () => window.confirm('删除这个 Agent 任务？成员的对话记录会保留。') && doWork('team_remove'),
                  },
                ],
              })
            }
          >
            <Dots />
          </button>
        </div>
      </header>

      {problem && <div class="banner bad">{problem}</div>}
      {actionError && <div class="banner bad" role="alert">{actionError}</div>}

      <div class="team-body">
        {waiting.map((task) => (
          <section key={task.task_id} class="team-decision decision-question">
            <strong>待你拍板 · {task.title} · {toolLabel(task.tool)}</strong>
            <ProjectTags dirs={taskProject(team, task)} />
            <p>{task.question || task.note || '请查看子对话并回复。'}</p>
            <div class="decision-actions">
              {canAnswer && task.choices?.map((choice, index) => (
                <button type="button" key={`${task.ask_id || task.task_id}:${index}`} class="btn quiet small" disabled={busy}
                  onClick={() => doWork('team_answer', teamAnswerFields(task, index))}>{choice}</button>
              ))}
              {lead && controls && (!canAnswer || !task.choices?.length) && <button type="button" class="link-btn" onClick={() => direct(task)}>定向回复</button>}
              <button type="button" class="link-btn" disabled={!task.session && !task.terminal} onClick={() => openTask(task)}>查看子对话</button>
            </div>
          </section>
        ))}
        {review && (
          <section class="team-accept">
            <div class="accept-heading">
              <h2>一屏验收</h2>
              <div class="decision-actions">
                {canSend && <button type="button" class="btn quiet small" onClick={() => {
                  setTarget('leader');
                  setInsert({ nonce: Date.now(), text: '请按以下意见修改：', mode: 'return' });
                }}>打回修改</button>}
                {choosing ? (
                  compare && !!team.candidates?.length && <button type="button" class="btn primary small" onClick={() => {
                    candidates.current?.focus({ preventScroll: true });
                    candidates.current?.scrollIntoView({ block: 'start' });
                  }}>查看候选方案</button>
                ) : <button type="button" class="btn primary small" onClick={onGone}>通过并结束</button>}
              </div>
            </div>
            <div class="accept-guide">核对结果、证据、回滚点和未验证项</div>
            {summary ? <MarkdownView text={summary.replace(/^【(结果|改动与证据|证据|回滚点|未验证项?)】/gm, '**【$1】** ')} /> :
              <span class="muted">暂无汇报，请查看下方进展。</span>}
            {choosing && <span class="muted">请在下方对比方案，点击“选用这一版”后合并。</span>}
          </section>
        )}
        {team.note && (!review || summary !== team.note) && <div class="banner">{team.note}</div>}
        <section class="team-sec">
          <h2>{team.mode === 'lead' ? '分工' : '成员'}</h2>
          <div class="team-members">
            {members.map(([role, terminal]) => {
              const seat = team.member_sessions?.[role];
              const tool = inferTool(team, role);
              const waiting = (team.awaited || []).includes(role);
              const failed = team.failed?.[panel ? role : tool];
              return (
                <button
                  key={role}
                  type="button"
                  class="member"
                  disabled={!seat && !terminal}
                  onClick={() => onOpenMember(tool, seat?.id || '', terminal)}
                >
                  <span class="tool-mark" style={toolBadgeStyle(tool)}>
                    {toolMeta(tool).mono}
                  </span>
                  <span class="member-text">
                    <strong>{panel && role !== 'writer' ? '只读审查' : name(role)}</strong>
                    <span>
                      {toolLabel(tool)}
                      {failed ? ` · ${failed}` : waiting && running ? ' · 正在做' : ''}
                    </span>
                  </span>
                </button>
              );
            })}
            {work.map((task) => {
              const trouble = task.question || task.error || task.close_error || task.note;
              return <div key={task.task_id} class={`task-member${task.state === 'failed' ? ' is-failed' : ''}`}>
                <button type="button" class="member" disabled={!task.session && !task.terminal} onClick={() => openTask(task)}>
                  <span class="tool-mark" style={toolBadgeStyle(task.tool)}>{toolMeta(task.tool).mono}</span>
                  <span class="member-text">
                    <strong title={task.title}>{task.title.split(' · ')[0]}</strong>
                    <ProjectTags dirs={taskProject(team, task)} />
                    <span title={trouble || task.said || ''}>
                      {toolLabel(task.tool)} · {TASK_STATE[task.state] || task.state}
                      {trouble ? ` · ${trouble}` : ''}
                    </span>
                  </span>
                </button>
                {lead && controls && (
                  <div class="decision-actions">
                    <button type="button" class="link-btn" onClick={() => direct(task)}>定向发消息</button>
                    <button type="button" class="link-btn" disabled={busy}
                      onClick={() => setSwap({ role: task.task_id, tool: task.tool, title: task.title })}>换 AI 接手</button>
                  </div>
                )}
              </div>;
            })}
          </div>
        </section>

        {compare && (team.candidates || []).length > 0 && (
          <section ref={candidates} tabIndex={-1} class="team-sec">
            <h2>各自的方案</h2>
            {(team.candidates || []).map((c) => (
              <div key={c.tool} class={`candidate${team.picked === c.tool ? ' on' : ''}`}>
                <div class="candidate-head">
                  <span class="tool-mark" style={toolBadgeStyle(c.tool)}>
                    {toolMeta(c.tool).mono}
                  </span>
                  <strong>{toolLabel(c.tool)}</strong>
                  <span class="grow" />
                  {choosing && controls ? (
                    <button type="button" class="btn quiet small" disabled={busy || team.picked === c.tool} onClick={() => doWork('team_pick', { tool: c.tool })}>
                      {team.picked === c.tool ? '已选用' : '选用这一版'}
                    </button>
                  ) : team.picked === c.tool && <span class="chip soft">已选用</span>}
                </div>
                {c.summary && <Report text={c.summary} />}
              </div>
            ))}
          </section>
        )}

        <section class="team-sec">
          <h2>进展</h2>
          <ol class="team-log">
            {log.map((step, i) => (
              <li key={`${step.at}:${i}`}>
                <span class="log-who">{name(step.who)}</span>
                <Report text={step.text} />
                <span class="log-at" title={formatExactTime(step.at)}>
                  {formatRelativeTime(step.at)}
                </span>
              </li>
            ))}
          </ol>
        </section>
      </div>

      {lead && controls && (
        <label class="team-target">
          发给：
          <select aria-label="发送目标" value={target} onChange={(e) => setTarget(e.currentTarget.value)}>
            <option value="leader">领队（全局）</option>
            {tasks.map((task) => <option key={task.task_id} value={task.task_id}>{task.title} · {toolLabel(task.tool)}</option>)}
            {target !== 'leader' && !tasks.some((t) => t.task_id === target) && <option value={target} disabled>子任务已移除，请重新选择</option>}
          </select>
        </label>
      )}
      {canSend && (
        <Composer
          draftKey={`rcli-draft:team:${id}`}
          insert={insert}
          placeholder={lead && target !== 'leader' ? '给选中的子任务发送消息' : decision ? '请回复确认，例如只改第 1、3 条' : running ? panel ? '补充要求，下一步生效' : '对整个任务补充要求' : '发新的要求，AI 会接着做'}
          key={id}
          allowFiles={features.includes('file-attachments')}
          attachmentDir={features.includes('attachments') ? team.dir : ''}
          busy={false}
          canStop={false}
          onSend={async (text, attachments) => {
            if (lead && target !== 'leader' && !tasks.some((t) => t.task_id === target)) throw new Error('请选择发送目标');
            await workAction('team_say', { team: id, text, ...(lead ? { target } : {}), ...(attachments.length ? { attachments } : {}) });
            if (root.current) void load();
            onChanged();
          }}
          onStop={async () => {}}
        />
      )}
      {swap && <SwapDialog target={swap} onClose={() => setSwap(null)} onPick={(tool) => {
        setSwap(null);
        void doWork('team_swap', { role: swap.role, tool });
      }} />}
      {menu && <ContextMenu {...menu} onClose={() => setMenu(null)} />}
    </main>
  );
}
