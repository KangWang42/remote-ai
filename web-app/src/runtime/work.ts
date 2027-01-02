import '../../../web/ui/work-state.js';
import { firstLine, taskSnapshot, type TaskSnapshot } from './taskMessages';
import { normalizeMs } from './time';
import type { Thread, ThreadModel } from './threads';
import { projectsOf, type RobotEntry, type TeamCardEntry, type Team, type WorkSession } from './types';

export type Status = NonNullable<TeamCardEntry['status']> | 'scheduled';
export type Group = Status | 'archived';
export interface WorkItem {
  key: string;
  title: string;
  goal?: string;
  project: string;
  tool: string;
  progress: string;
  status: Status | null; // A quiet conversation stays in project history only.
  archived: boolean;
  /** Archived for its age alone: nothing on the computer to undo. */
  aged?: boolean;
  /** Finished and not looked at since: it stands by itself until it is. */
  fresh?: boolean;
  retry_at?: number;
  at: number;
  children: Thread[];
  subtasks: TaskSnapshot[];
  requests: Thread[];
  team?: Team;
  robot?: RobotEntry;
  thread?: Thread;
}

declare global {
  var RemoteWork: {
    ANSWERS: [string, string][];
    asked(text: string): string;
    STATES: NonNullable<TeamCardEntry['status']>[];
    label(status: Status, card?: { state: string }): string;
    team(card: Pick<TeamCardEntry, 'state'> & Partial<TeamCardEntry>): Status;
    robot(robot: RobotEntry): Status;
    chat(thread: Thread & { open?: boolean }): Status | null;
    fresh(status: Status | null, at: number, seen: number | undefined, now: number): boolean;
    said(text?: string): string;
    aged(status: Status | null, at: number, days: number, now: number): boolean;
    counts(items: WorkItem[]): Record<Group, number>;
    title(goal: string): string;
    about<T extends { title: string; goal?: string }>(text: string, items: T[]): { kind: 'same' | 'follow' | 'like'; items: T[] } | null;
    sameGoal(a: string, b: string): boolean;
    shelved(item: { archived?: boolean; status?: string | null }): boolean;
  };
}
const workGroups: Group[] = ['waiting', 'running', 'failed', 'paused', 'scheduled', 'done', 'archived'];
/** An open conversation whose turn is over is finished work. One that a program on the computer has open counts where
 *  that program waits for a message. */
const turnOver = (t: Thread) => t.runtime === 'chat' || t.runtime === 'screen' || (t.runtime === 'elsewhere' && t.record?.status === 'waiting'
  && t.record.now !== false && Array.isArray(t.record.reach) && t.record.transport !== 'codex-desktop');
const chatStatus = (t: Thread) => RemoteWork.chat({ ...t, open: turnOver(t) });
/** Under which a task's being looked at is kept among the read marks. */
export const teamSeenKey = (id: string) => `team:${id}`;
export const groupLabel = (group: Group) => group === 'archived' ? '已归档' : RemoteWork.label(group);

/** Only prose belongs in a summary. The original command and its output stay in the conversation. */
function brief(text?: string) {
  const line = text?.trim().split(/\r?\n/, 1)[0].trim();
  if (!line || /[`{};$|]|=>|\w+\(.*\)|(?:^|\s)(?:--?\w+|\w+\s*=)|^[>+#@/]|^[A-Z]:[\\/]|^(?:bash|sh|cmd|pwsh|powershell|git|npm|npx|pnpm|yarn|python\d*|node|echo|cat|cd|ls|rm|curl|sudo|cargo|go|docker|make|const|let|var|import|from|def|class|function|return|select|update|insert|delete|drop|run_command|shell|exec)\b/i.test(line)) return '';
  return line;
}
export const workTitle = (text: string) => RemoteWork.title(text || '未命名任务');
const sessionKey = (tool: string, session?: string) => session ? `${tool}:${session.toLowerCase()}` : '';

export function leaderMessage(team: Team) {
  const last = team.log?.slice().reverse().find(s => s.who === 'leader' && s.text?.trim() && !/^(开始|收到)：/.test(s.text));
  return RemoteWork.asked(last?.text || '') || team.note || '';
}
export function workSubtasks(team: Team | undefined, children: Thread[]) {
  const tasks = [...(team?.tasks || [])];
  if (team?.waiting_question) tasks.push({ ...team.waiting_question, state: 'waiting' });
  return taskSnapshot([], children, tasks);
}

/** Map conversations to their owner before classifying anything, regardless of project or list order. */
export function buildWork(cards: Team[], robots: RobotEntry[], model: ThreadModel, days = 1, gone?: { hides(key: string): boolean }, seen: Record<string, number> = {}) {
  const now = Date.now();
  const teams = new Map<string, WorkItem>(), jobs = new Map<string, WorkItem>();
  const owner = new Map<string, WorkItem>(), sessions = new Map<string, WorkItem>();
  const link = (ref: WorkSession | null | undefined, item: WorkItem) => {
    if (ref?.session) sessions.set(sessionKey(ref.tool || item.tool, ref.session), item);
    const t = ref?.terminal && model.byTerminal.get(ref.terminal);
    if (t) owner.set(t.key, item);
  };
  for (const card of cards) {
    const old = teams.get(card.id);
    if (old && old.at >= normalizeMs(card.updated)) continue;
    teams.set(card.id, {
      key: `team:${card.id}`, team: card, goal: card.goal, title: card.title || workTitle(card.goal),
      status: RemoteWork.team(card), archived: !!card.archived, retry_at: card.retry_at, at: normalizeMs(card.updated),
      project: projectsOf(card)[0] || card.dir || '', tool: card.leader?.tool || card.tools?.[0] || card.roster?.[0]?.tool || '',
      progress: brief(card.note), children: [], subtasks: [], requests: [],
    });
  }
  for (const item of teams.values()) {
    for (const ref of item.team!.former || []) link(ref, item);
    link(item.team!.leader, item);
    for (const [role, seat] of Object.entries(item.team!.member_sessions || {})) link({tool: seat.tool, session: seat.id, terminal: item.team!.members?.[role]}, item);
    for (const task of item.team!.tasks || []) link({...task, session:task.session || ''}, item);
  }
  const folded = new Set([...teams.values()].flatMap(item => (item.team!.merged || []).map(m => m.id)));
  for (const robot of robots) {
    const at = normalizeMs(robot.last?.ended || robot.last?.at);
    if (jobs.has(robot.id) && jobs.get(robot.id)!.at >= at) continue;
    jobs.set(robot.id, {
      key: `robot:${robot.id}`, robot, title: workTitle(robot.name || robot.text), status: RemoteWork.robot(robot),
      project: projectsOf(robot)[0] || '', tool: robot.last?.tool || robot.tool, progress: brief(robot.last?.note),
      archived: false, at, children: [], subtasks: [], requests: [],
    });
  }
  for (const item of jobs.values()) link(item.robot!.last, item);
  let items = [...teams.values(), ...jobs.values()];
  const lookup = (t: Thread) => teams.get(t.team) || jobs.get(t.terminal?.robot || t.record?.robot || '') || owner.get(t.key) || sessions.get(sessionKey(t.tool, t.session));
  for (const t of [...model.all, ...model.archived]) {
    const put = !!t.record?.hidden && model.byKey.get(t.key) === t && !t.terminal;
    let item = lookup(t);
    if (!item) {
      if (folded.has(t.team) || t.terminal?.robot || t.record?.robot) continue;     // a deleted task leaves its conversations to be found here
      const limit = t.terminal?.limit;
      item = { retry_at: limit?.state === 'waiting' ? limit.resets : undefined, key: t.key, thread: t, title: workTitle(t.title), project: t.project, tool: t.tool, progress: brief(t.preview),
        status: put ? 'done' : chatStatus(t), archived: put, at: t.at, children: [], subtasks: [], requests: [] };
      items.push(item);
    } else item.children.push(t);
    owner.set(t.key, item);
  }
  for (const t of model.byKey.values()) {
    if (t.child) {
      const item = (t.parentThread && owner.get(t.parentThread.key)) || lookup(t) || sessions.get(sessionKey(t.child.parent_tool || '', t.child.parent_session));
      if (!item) continue;
      item.children.push(t);
      owner.set(t.key, item);
    }
    const item = owner.get(t.key);
    if (!item) continue;
    if (t.needs === 'confirm' && (!t.waitingTask || t.terminal?.ask || t.terminal?.phase === 'confirm' || t.record?.ask)) {
      item.requests.push(t);
    }
  }
  const groups = new Map<Group, WorkItem[]>(workGroups.map(key => [key, []]));
  const candidates: WorkItem[] = [];
  if (gone) items = items.filter(item => !gone.hides(item.key));
  items.sort((a, b) => Number(!!b.thread?.pinned) - Number(!!a.thread?.pinned) || b.at - a.at);
  for (const item of items) {
    const team = item.team;
    item.subtasks = workSubtasks(team, item.children);
    const confirm = item.requests.length > 0 || item.subtasks.some(t => t.card.state === 'waiting');
    if (confirm) {
      if (team) item.status = RemoteWork.team({ ...team, confirm });
      else if (item.robot) item.status = RemoteWork.robot({ ...item.robot, state: 'confirm' });
      else if (item.thread) item.status = chatStatus({ ...item.thread, needs: 'confirm' });
    } else if (team && item.archived && item.status !== 'waiting' && item.children.some(c => c.busy)) {
      item.status = RemoteWork.team({ ...team, state: 'running', status: undefined });
    }
    if (team && item.status === 'done') item.progress = RemoteWork.said(firstLine(leaderMessage(team)));
    if (item.thread && item.status === 'done') item.progress = RemoteWork.said(firstLine(item.thread.preview));
    if (item.thread && !item.archived && !item.thread.pinned && RemoteWork.aged(item.status, item.at, days, now)) item.archived = item.aged = true;
    if (RemoteWork.shelved(item)) { groups.get('archived')!.push(item); continue; }
    if (item.status) groups.get(item.status)!.push(item);
    if (item.team || item.thread) candidates.push(item);
    if (item.team && !item.progress) {
      const doing = item.children.find(t => t.busy && brief(t.preview));
      if (doing) { item.progress = brief(doing.preview); item.tool = doing.tool; }
      else if (item.status === 'running') {
        const active = item.subtasks.find(s => s.card.state === 'running')?.card;
        if (active) { item.progress = brief(active.note || active.said || active.title); item.tool = active.tool; }
      }
    }
  }
  for (const item of items) item.fresh = item.status === 'done' && !item.archived && (item.team
    ? item.team.state !== 'stopped' && RemoteWork.fresh(item.status, item.at, seen[teamSeenKey(item.team.id)], now) : item.thread?.needs === 'done');
  let recent = 0;
  // Conversations with nothing to tell: no state, no figure, still to be found and cleared away.
  const quiet = items.filter(item => item.thread && !item.status && !item.archived);
  return { items, groups, quiet, owner, counts: RemoteWork.counts(items),
    candidates: candidates.filter(item => !item.archived).sort((a,b) => b.at - a.at).filter(item => item.team || recent++ < 100) };
}
