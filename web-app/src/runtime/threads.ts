import { normalizeMs } from './time';
import { toolPolicy, toolLabel, toolShort, type DeviceInfo, type SessionEntry, type TeamCardEntry, type TerminalEntry } from './types';

/**
 * One conversation, wherever it runs. A conversation is its tool and its id in that tool; the terminals the computer
 * runs it in and the record it keeps of it are two views of the same thing and are shown as one. How it runs now:
 *   chat      this program runs it in its tool's structured mode (a Remote AI conversation)
 *   screen    this program runs it on its tool's own screen (a terminal)
 *   elsewhere a program of the computer's own has it open (the user's terminal, a desktop app)
 *   idle      nobody has it open: its record, which a message goes on with
 * Shell terminals are not conversations: they belong to a project and are listed apart.
 */
export const DONE_MAX_AGE_MS = 24 * 60 * 60 * 1000;

export const CHAT_TOOL_FEATURES: Record<string, string> = {
  claude: 'chat',
  codex: 'chat',
  agy: 'chat-agy',
  gemini: 'chat-gemini',
  opencode: 'chat-opencode',
  cursor: 'chat-cursor',
  cline: 'chat-cline',
  kiro: 'chat-kiro',
  copilot: 'chat-copilot',
  pi: 'chat-pi',
  omp: 'chat-omp',
};

export function isChatTool(tool: string, features?: readonly string[]): boolean {
  const req = CHAT_TOOL_FEATURES[tool];
  if (!req) return false;
  if (!features) return true;
  return features.includes('chat') && features.includes(req);
}

export function teamToolsFor(device: DeviceInfo | null): string[] {
  const tools = (device?.tools || []).filter(tool => tool !== 'shell' && toolPolicy.visible(device, tool));
  const features = device?.features || [];
  const flagged = tools.filter(tool => features.includes(`${tool}-team`));
  return flagged.length ? flagged : tools.filter(tool => isChatTool(tool, features));
}

export function promotionBlock(t: Thread, device: DeviceInfo | null): string {
  if (t.team) return '这段对话已在协作中';
  if (!device?.online || !device.enabled) return '请先连接电脑并开启远控';
  if (!device.features?.includes('teams-promote')) return '请更新支持转为协作的电脑端和中转';
  if (!t.project || !device.workspaces.includes(t.project)) return '请先关联项目文件夹';
  if (t.runtime === 'elsewhere') return '请先接管到这里';
  if (t.runtime === 'screen') return '请先切换到对话界面';
  if (t.worktree) return '当前在独立工作区，协作成员无法读取同一份文件';
  if (device.max_mode === 'read' || t.terminal?.mode === 'read') return '只读对话不能担任主笔或领队';
  if (t.runtime === 'idle' && (!t.session || !isChatTool(t.tool, device.features))) return '这段对话无法继续';
  const tools = teamToolsFor(device);
  if (!tools.includes(t.tool) || tools.length < 2) return '需要当前 AI 和另一款支持协作的工具';
  return '';
}

export type Runtime = 'chat' | 'screen' | 'elsewhere' | 'idle';
export type Needs = 'confirm' | 'failed' | 'done' | null;
export type ThreadBucket = 'attention' | 'running' | 'open' | 'saved';

export function threadBucket(t: Thread): ThreadBucket {
  if (t.needs === 'confirm' || t.needs === 'failed') return 'attention';
  if (t.busy || t.activeTasks) return 'running';
  if (t.needs === 'done') return 'attention';
  if (t.runtime !== 'idle') return 'open';
  return 'saved';
}

export function isRunningThread(t: Thread): boolean {
  return !t.waitingTask && (t.busy || !!t.activeTasks);
}

export function isOpenIdleThread(t: Thread): boolean {
  return t.runtime !== 'idle' && !t.busy && !t.activeTasks;
}

export interface Thread {
  child?: SessionEntry['child'];
  parentThread?: Thread;
  waitingTask?: string;
  activeTasks?: number;
  key: string;
  /** Canonical logical thread id when linked across AI/model switches (empty when standalone). */
  threadId?: string;
  /** Ordered AI/model transitions in this conversation when switched in-place. */
  chain?: Array<{ tool: string; model?: string }>;
  tool: string;
  session: string;
  title: string;
  project: string;
  folder: string;
  branch: string;
  worktree: string;
  runtime: Runtime;
  busy: boolean;
  needs: Needs;
  at: number;
  preview: string;
  pinned: boolean;
  team: string;
  terminal: TerminalEntry | null;
  record: SessionEntry | null;
  /** Where it is open, in words: 对话 / 终端 / Codex 桌面版 … */
  place: string;
}

export interface ProjectGroup {
  name: string;
  threads: Thread[];
  teams: TeamCardEntry[];
  pinned: boolean;
  urgent: number;
  done: number;
  attention: number;
  busy: number;
  open: number;
  latestAt: number;
}

export interface ThreadModel {
  all: Thread[];
  /** Put away by the owner (`hidden`); in no other list. */
  archived: Thread[];
  orphans: Thread[];
  byKey: Map<string, Thread>;
  byTerminal: Map<string, Thread>;
  search: ReturnType<typeof threadSearchIndex>;
  /** Needs immediate decision or action (confirm / recent unread error). */
  urgent: Thread[];
  /** Recently finished conversations not yet viewed by the user. */
  done: Thread[];
  /** Combined unread/needs list (`urgent` followed by `done`). */
  attention: Thread[];
  /** Actively running right now (busy / generating / tool executing), excluding confirm items. */
  running: Thread[];
  /** Opened in chat, terminal, or another desktop window, currently idle waiting for input. */
  open: Thread[];
  /** Closed / saved history conversations. */
  saved: Thread[];
  projects: ProjectGroup[];
  /** Conversations open in folders that are no project. */
  loose: Thread[];
  shells: TerminalEntry[];
}

const LIVE = (t: TerminalEntry) => t.state === 'running' || t.state === 'starting';

/** One line of what was said, for a list: without the Markdown marks the tools write. */
function plain(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/[*`]+/g, '')
    .replace(/^[#>\s]+/gm, '')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
}

export function threadKey(tool: string, session: string, terminalId: string, threadId = ''): string {
  const cleanTid = threadId ? threadId.trim().toLowerCase() : '';
  if (cleanTid) return cleanTid;
  return session ? `${tool}:${session.toLowerCase()}` : `t:${terminalId}`;
}

/** Each snapshot owns its index so a renamed conversation or a new preview is immediately searchable. */
export function threadSearchIndex(threads: Thread[]) {
  const titleLower: string[] = new Array(threads.length);
  const text: string[] = new Array(threads.length);
  return (query: string, limit = Infinity) => {
    const trimmed = query.trim().toLowerCase();
    if (!trimmed) return threads.slice(0, limit);
    const terms = trimmed.split(/\s+/);
    const single = terms.length === 1;
    const first = terms[0];
    const found: Thread[] = [];
    for (let i = 0; i < threads.length && found.length < limit; i++) {
      const t = threads[i];
      if (single) {
        const tl = titleLower[i] ?? (titleLower[i] = t.title.toLowerCase());
        if (tl.includes(first)) {
          found.push(t);
          continue;
        }
      }
      const fields =
        text[i] ??
        (text[i] = [
          titleLower[i] ?? (titleLower[i] = t.title.toLowerCase()),
          t.record?.organize?.original_title,
          t.record?.organize?.summary,
          ...(t.record?.organize?.tags || []),
          t.project, t.folder, t.preview, t.child?.said, t.child?.title, t.parentThread?.title, t.tool, toolLabel(t.tool),
        ]
          .join('\n')
          .toLowerCase());
      if (single ? fields.includes(first) : terms.every((term) => fields.includes(term))) found.push(t);
    }
    return found;
  };
}

export function buildThreads(
  device: DeviceInfo | null,
  terminals: TerminalEntry[],
  records: SessionEntry[],
  seen: Record<string, number>,
  pinnedProjects: Record<string, boolean>,
  now = Date.now(),
): ThreadModel {
  const byKey = new Map<string, Thread>();
  const bySessionKey = new Map<string, Thread>();
  const byTerminal = new Map<string, Thread>();
  const shells: TerminalEntry[] = [];

  // Map record metadata ahead of time so a terminal and its record always share the same canonical thread_id.
  const recordBySession = new Map<string, SessionEntry>();
  for (const s of records) {
    if (s.id) recordBySession.set(`${s.tool}:${s.id.toLowerCase()}`, s);
  }

  // Terminals first: a running one is how its conversation runs now; of ended ones the relay keeps the last.
  const ordered = [...terminals].sort((a, b) => Number(LIVE(b)) - Number(LIVE(a)) || b.created - a.created);
  for (const t of ordered) {
    if (t.tool === 'shell') {
      if (LIVE(t)) shells.push(t);
      continue;
    }
    const skey = t.session ? `${t.tool}:${t.session.toLowerCase()}` : '';
    const rec = skey ? recordBySession.get(skey) : undefined;
    const canonicalTid = (t.thread_id || rec?.thread_id || '').trim().toLowerCase();
    const key = threadKey(t.tool, t.session || '', t.id, canonicalTid);
    const existing = byKey.get(key) || (skey ? bySessionKey.get(skey) : undefined);
    if (existing) {
      byTerminal.set(t.id, existing);
      continue;
    }
    const seenAt = Math.max(seen[key] || 0, skey ? seen[skey] || 0 : 0, seen[`t:${t.id}`] || 0, normalizeMs(t.seen_at));
    const thread = fromTerminal(key, t, seenAt, now);
    if (canonicalTid) thread.threadId = canonicalTid;
    if (t.chain?.length) thread.chain = t.chain;
    else if (rec?.chain?.length) thread.chain = rec.chain;
    byKey.set(key, thread);
    if (skey) bySessionKey.set(skey, thread);
    byTerminal.set(t.id, thread);
  }

  const put: SessionEntry[] = [];
  for (const s of records) {
    if (s.hidden) { if (!s.child && s.kind !== '子任务') put.push(s); continue; }
    const skey = `${s.tool}:${s.id.toLowerCase()}`;
    const canonicalTid = (s.thread_id || '').trim().toLowerCase();
    const key = threadKey(s.tool, s.id, '', canonicalTid);
    const known = byKey.get(key) || bySessionKey.get(skey);
    const seenAt = Math.max(seen[key] || 0, seen[skey] || 0, known?.terminal ? seen[`t:${known.terminal.id}`] || 0 : 0);
    if (known) {
      // Only attach/apply record if it belongs to the active segment (or the terminal is ended), so a superseded
      // source record never overwrites an active handed-over terminal's status/tool.
      const sameSegment = known.tool === s.tool && known.session.toLowerCase() === s.id.toLowerCase();
      if (sameSegment) {
        known.record = s;
        if (!known.team && s.team) known.team = s.team;
        if (s.pinned) known.pinned = true;
        if (known.runtime === 'idle' || (known.terminal && !LIVE(known.terminal))) applyRecord(known, s, seenAt, now);
        if (s.organize?.title) known.title = named(s.organize.title) || known.title;
        else if (!known.title || known.title === toolShort(known.tool)) known.title = named(s.title) || known.title;
      } else {
        if (!known.pinned && s.pinned) known.pinned = true;
        if (!known.title || known.title === toolShort(known.tool)) known.title = named(s.organize?.title || s.title) || known.title;
      }
      if (!known.chain?.length && s.chain?.length) known.chain = s.chain;
      bySessionKey.set(skey, known);
      continue;
    }
    const thread = blank(key, s.tool, s.id);
    if (canonicalTid) thread.threadId = canonicalTid;
    if (s.chain?.length) thread.chain = s.chain;
    thread.record = s;
    thread.title = named(s.organize?.title || s.title) || toolShort(s.tool);
    thread.project = s.dir || '';
    thread.folder = s.folder || '';
    thread.pinned = Boolean(s.pinned);
    thread.team = s.team || '';
    applyRecord(thread, s, seenAt, now);
    byKey.set(key, thread);
    bySessionKey.set(skey, thread);
  }

  // Put away by the owner: kept apart from every list, still to be opened, brought back or deleted.
  const archived: Thread[] = [];
  for (const s of put) {
    const canonicalTid = (s.thread_id || '').trim().toLowerCase();
    const key = threadKey(s.tool, s.id, '', canonicalTid);
    if (byKey.has(key) || bySessionKey.has(`${s.tool}:${s.id.toLowerCase()}`)) continue;
    const thread = blank(key, s.tool, s.id);
    thread.record = s;
    thread.title = named(s.organize?.title || s.title) || toolShort(s.tool);
    thread.project = s.dir || '';
    thread.folder = s.folder || '';
    thread.team = s.team || '';
    applyRecord(thread, s, Infinity, now);
    thread.preview = plain(thread.preview);
    archived.push(thread);
  }

  // Resolve the durable edge after merging records and terminals. Keep children addressable by key.
  const tasks: Thread[] = [];
  for (const t of byKey.values()) {
    const live = t.terminal;
    t.child = live?.child || t.record?.child;
    if (!t.child && (live?.parent || live?.task || t.record?.kind === '子任务')) {
      t.child = { task_id: live?.task || t.session || t.key, state: t.busy ? 'running' : 'history' };
    }
    if (t.child) tasks.push(t);
  }
  for (const task of tasks) {
    const link = task.child!;
    const parent = bySessionKey.get(`${link.parent_tool}:${link.parent_session?.toLowerCase()}`) || byTerminal.get(task.terminal?.parent || '');
    if (!parent || parent.child) continue;
    task.parentThread = parent;
    if (task.needs === 'confirm') {
      parent.needs = 'confirm';
      parent.waitingTask = task.key;
    }
    if (task.busy || task.needs === 'confirm' || (task.runtime === 'chat' && link.state === 'running')) {
      parent.activeTasks = (parent.activeTasks || 0) + 1;
    }
  }
  const all = [...byKey.values()].filter((t) => !t.child).sort(order);
  const orphans = tasks.filter((t) => !t.parentThread).sort(order);
  const search = threadSearchIndex([...all, ...tasks]);
  const urgent: Thread[] = [];
  const running: Thread[] = [];
  const done: Thread[] = [];
  const open: Thread[] = [];
  const saved: Thread[] = [];

  const groups = new Map<string, ProjectGroup>();
  const group = (name: string) => {
    let g = groups.get(name);
    if (!g) {
      g = { name, threads: [], teams: [], pinned: Boolean(pinnedProjects[name]), urgent: 0, done: 0, attention: 0, busy: 0, open: 0, latestAt: 0 };
      groups.set(name, g);
    }
    return g;
  };
  for (const p of device?.projects || []) group(p.name);
  for (const name of device?.workspaces || []) group(name);
  const loose: Thread[] = [];
  for (const t of all) {
    t.preview = plain(t.preview);
    if (t.needs === 'confirm' || t.needs === 'failed') urgent.push(t);
    else if (t.busy || t.activeTasks) running.push(t);
    else if (t.needs === 'done') done.push(t);
    else if (t.runtime !== 'idle') open.push(t);
    else saved.push(t);
    if (!t.project) {
      if (t.runtime !== 'idle' || t.needs) loose.push(t);
      continue;
    }
    const g = group(t.project);
    g.threads.push(t);
    if (t.needs === 'confirm' || t.needs === 'failed') {
      g.urgent++;
      g.attention++;
    } else if (t.needs === 'done') {
      g.done++;
      g.attention++;
    }
    if (!t.waitingTask && (t.busy || t.activeTasks)) g.busy++;
    else if (!t.waitingTask && t.runtime !== 'idle') g.open++;
    g.latestAt = Math.max(g.latestAt, t.at);
  }
  for (const card of device?.team_cards || []) {
    if (card.dir) group(card.dir).teams.push(card);
  }
  const projects = [...groups.values()].sort(
    (a, b) =>
      Number(b.pinned) - Number(a.pinned) ||
      b.urgent - a.urgent ||
      b.busy - a.busy ||
      b.done - a.done ||
      b.open - a.open ||
      b.latestAt - a.latestAt,
  );

  for (const t of archived) byKey.set(t.key, t);

  return {
    all, archived, orphans, byKey, byTerminal, search: (q, limit) => q.trim() ? search(q, limit) : all.slice(0, limit), urgent, done, attention: [...urgent, ...done],
    running, open, saved, projects, loose, shells,
  };
}

function blank(key: string, tool: string, session: string): Thread {
  return {
    key,
    tool,
    session,
    title: '',
    project: '',
    folder: '',
    branch: '',
    worktree: '',
    runtime: 'idle',
    busy: false,
    needs: null,
    at: 0,
    preview: '',
    pinned: false,
    team: '',
    terminal: null,
    record: null,
    place: '',
  };
}

function isFresh(at: number, now: number): boolean {
  return at <= 1e12 || now <= 0 || now - at <= DONE_MAX_AGE_MS;
}

/** A leader's conversation begins with the words for the program; its name is the goal after them. */
const named = (title?: string) => (title || '').replace(/^【协作任务[^】]*】\s*(?:目标\s*[:：])?\s*/, '');

function fromTerminal(key: string, t: TerminalEntry, seenAt: number, now: number): Thread {
  const thread = blank(key, t.tool, t.session || '');
  thread.terminal = t;
  thread.title = named(t.title) || toolShort(t.tool);
  thread.project = t.dir || '';
  thread.folder = t.folder || '';
  thread.branch = t.branch || '';
  thread.worktree = t.worktree || '';
  thread.team = t.team || '';
  const phaseAt = normalizeMs(t.phase_at);
  thread.at = Math.max(phaseAt, normalizeMs(t.created));
  const chat = t.form === 'chat';
  if (LIVE(t)) {
    thread.runtime = chat ? 'chat' : 'screen';
    thread.place = chat ? '对话' : '终端';
    const asking = (t.ask || '').trim().length > 0 || t.phase === 'confirm' || t.status === 'confirm';
    thread.busy = !asking && (t.phase === 'busy' || t.status === 'busy' || t.state === 'starting');
    const finishedAt = phaseAt || thread.at;
    const unread = isFresh(finishedAt, now) && (finishedAt > 0 ? finishedAt > seenAt : seenAt <= 0);
    if (asking) thread.needs = 'confirm';
    else if (!thread.busy && (t.phase === 'done' || t.done) && unread) thread.needs = 'done';
    thread.preview = asking ? (t.ask || '').trim() : (t.said || '').trim();
  } else {
    thread.place = '';
    const restartNotice = t.phase === 'ended' && /已重启|重启前/.test(t.error || '');
    const failed =
      t.phase === 'failed' ||
      (t.exit_code !== undefined && t.exit_code !== 0) ||
      (Boolean(t.error) && !restartNotice);
    if (failed && isFresh(thread.at, now) && (thread.at > 0 ? thread.at > seenAt : seenAt <= 0)) thread.needs = 'failed';
    thread.preview = failed ? t.error || `程序异常退出（代码 ${t.exit_code}）` : (t.said || '').trim();
  }
  return thread;
}

/** What the computer's record says of a conversation no terminal of this program runs now. */
function applyRecord(thread: Thread, s: SessionEntry, seenAt: number, now: number) {
  const at = normalizeMs(s.updated);
  const prevAt = thread.at;
  thread.at = Math.max(thread.at, at);
  if (s.live) {
    thread.runtime = 'elsewhere';
    thread.place = s.origin || s.kind || '电脑上';
    const inUse = s.now !== false;
    const asking = Boolean(s.ask) || (inUse && s.status === 'confirm');
    thread.busy = !asking && inUse && s.status === 'busy';
    // Only a live hook-held conversation actively waiting for a reply (not retained desktop sessions with
    // now === false or codex-desktop's ready channel status) surfaces as an unread completion.
    const waitingHook =
      inUse &&
      s.status === 'waiting' &&
      s.transport !== 'codex-desktop' &&
      Array.isArray(s.reach) &&
      isFresh(at, now) &&
      at > seenAt;
    thread.needs = asking ? 'confirm' : waitingHook ? 'done' : null;
    thread.preview = asking && s.ask?.text ? s.ask.text : (s.last || thread.preview || '').trim();
  } else {
    thread.runtime = 'idle';
    thread.busy = false;
    if (thread.needs && at > prevAt) thread.needs = null;
    if (!thread.preview) thread.preview = (s.last || '').trim();
  }
}

function rankOf(t: Thread): number {
  if (t.needs === 'confirm') return 0;
  if (t.busy) return 1;
  if (t.needs === 'failed') return 2;
  if (t.needs === 'done') return 3;
  if (t.runtime !== 'idle') return 4;
  return 5;
}

function order(a: Thread, b: Thread): number {
  const ra = rankOf(a);
  const rb = rankOf(b);
  if (ra !== rb) return ra - rb;
  if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
  return b.at - a.at;
}

// ---- what can be done with a conversation now, and why not

export interface Ability {
  ok: boolean;
  why?: string;
}

const yes: Ability = { ok: true };
const no = (why: string): Ability => ({ ok: false, why });

export function canSay(t: Thread): Ability {
  if (t.runtime === 'chat') return t.needs === 'confirm' ? no('先回答它的确认请求') : yes;
  if (t.runtime === 'screen') return no('在终端里直接输入');
  if (t.runtime === 'idle') return isChatTool(t.tool) ? yes : no('这个工具只能在终端里继续');
  const s = t.record;
  const ways = s?.ways || {};
  const reach = Array.isArray(s?.reach) ? s!.reach! : [];
  if (ways.say || reach.includes('say') || s?.transport === 'codex-desktop' || s?.transport === 'agy-desktop') return yes;
  return no(s?.why?.say || '电脑上的这个窗口不接收外来消息，可以接管到这里继续');
}

export function canStop(t: Thread): Ability {
  if (!t.busy) return no('没有在执行');
  if (t.runtime === 'chat') return yes;
  if (t.runtime === 'screen') return no('在终端里按 Esc 或 Ctrl+C');
  const s = t.record;
  if (s?.ways?.stop || (Array.isArray(s?.reach) && s!.reach!.includes('stop')) || s?.transport) return yes;
  return no(s?.why?.stop || '这个窗口不接受外来的停止');
}

export function canEnd(t: Thread): Ability {
  if (t.runtime === 'chat' || t.runtime === 'screen') return yes;
  if (t.runtime === 'elsewhere') {
    const s = t.record;
    return s?.ways?.end === 'process' || s?.can_takeover ? yes : no(s?.takeover_reason || '无法确认是哪个程序打开了它');
  }
  return no('没有在运行');
}

/** Showing a conversation the other way: 'chat' or 'screen', or why it cannot be. */
export function canReopen(t: Thread, features: string[]): Ability & { to?: 'chat' | 'screen' } {
  if (!['claude', 'codex'].includes(t.tool)) return no('只有 Claude Code 和 Codex 能切换');
  if (t.runtime === 'idle') return { ok: true, to: 'screen' };
  if (t.runtime === 'elsewhere') return no('它开在电脑的其它窗口里');
  if (!features.includes('reopen')) return no('电脑端版本较旧，请更新');
  if (!t.session) return no('发一条消息后才能切换');
  if (t.team) return no('协作任务中的对话不能切换');
  if (t.busy || t.needs === 'confirm') return no('等这一轮结束或先停止');
  return { ok: true, to: t.runtime === 'chat' ? 'screen' : 'chat' };
}

/** Restarting a live conversation process in-place to reload cold-loaded configs (MCP, skills, rules, env). */
export function canRestart(t: Thread, features: string[]): Ability {
  if (t.runtime === 'idle') return no('未打开的对话发送消息时会自动重新启动进程');
  if (t.runtime === 'elsewhere') return no('开在电脑其它窗口的对话请先接管到这里');
  if (!t.terminal) return no('这段对话没有可重启的后台进程');
  if (t.busy) return no('正在执行中，请等这一轮结束或先停止');
  if (t.needs === 'confirm') return no('请先回答它的确认请求');
  if (t.team && !features.includes('teams-v2')) return no('电脑端版本较旧，请更新');
  return yes;
}

export function canTakeOver(t: Thread): Ability {
  if (t.runtime !== 'elsewhere') return no('');
  return t.record?.can_takeover ? yes : no(t.record?.takeover_reason || '无法确认是哪个程序打开了它');
}

/** Whether sending a message can seamlessly take over an idle external CLI into a Remote AI chat. */
export function canAutoTakeOver(t: Thread, features?: string[]): boolean {
  if (t.runtime !== 'elsewhere') return false;
  if (canSay(t).ok) return false;
  if (t.busy || t.needs === 'confirm') return false;
  if (!t.record?.can_takeover || t.record?.ask) return false;
  return isChatTool(t.tool, features);
}

/** Other open conversations that can receive a forwarded summary from `from`. */
export function forwardTargets(from: Thread, threads: Thread[]): Thread[] {
  return threads.filter((t) => t.key !== from.key && t.session && t.runtime !== 'idle' && t.runtime !== 'screen' && canSay(t).ok);
}

export function canHandOff(t: Thread, features: string[], threads?: Thread[]): Ability {
  if (!features.includes('work')) return no('电脑端版本较旧，请更新');
  if (!t.session) return no(t.team ? '发一条消息后才能换 AI' : '发一条消息后才能转发');
  if (!t.record && !t.team) return no('电脑还没有列出这段对话，稍后再试');
  if (!t.team && threads && forwardTargets(t, threads).length === 0) return no('没有其他开着的对话可接收');
  return yes;
}

export function canArchive(t: Thread): Ability {
  return t.runtime === 'idle' && t.record ? yes : no('只能归档没有运行的对话');
}

export function runtimeLabel(t: Thread): string {
  if (t.runtime === 'chat') return '对话';
  if (t.runtime === 'screen') return '终端';
  if (t.runtime === 'elsewhere') return t.place || '电脑上';
  return '';
}

// ---- seen and pinned, kept on this computer's browser

const SEEN_KEY = 'rcli-console-seen-v2';
const PINNED_KEY = 'rcli-console-pinned-projects-v1';

function loadMap<T>(key: string): Record<string, T> {
  try {
    const parsed = JSON.parse(localStorage.getItem(key) || '{}');
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function saveMap(key: string, map: Record<string, unknown>) {
  try {
    const entries = Object.entries(map);
    localStorage.setItem(key, JSON.stringify(entries.length > 400 ? Object.fromEntries(entries.slice(-300)) : map));
  } catch {
    // storage full or blocked: the marks last as long as the page
  }
}

function mergeSeenMaps(...sources: Array<Record<string, unknown> | null | undefined>): Record<string, number> {
  const merged: Record<string, number> = {};
  for (const src of sources) {
    if (!src || typeof src !== 'object') continue;
    for (const [k, raw] of Object.entries(src)) {
      const n = typeof raw === 'number' ? raw : Number(raw);
      if (Number.isFinite(n) && n > 0) merged[k] = Math.max(merged[k] || 0, n);
    }
  }
  return merged;
}

function trimSeenMap(map: Record<string, number>): Record<string, number> {
  const entries = Object.entries(map).filter(([, v]) => Number.isFinite(v) && v > 0);
  if (entries.length <= 400) return Object.fromEntries(entries);
  entries.sort((a, b) => a[1] - b[1]);
  return Object.fromEntries(entries.slice(-300));
}

function loadNativeSeen(): Record<string, number> {
  try {
    const raw = (globalThis as any).RemoteCliNative?.seenMap?.();
    if (!raw || typeof raw !== 'string') return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

export function loadSeen(envId = ''): Record<string, number> {
  const scoped = envId ? loadMap<number>(`${SEEN_KEY}:${envId}`) : {};
  return mergeSeenMaps(loadMap<number>(SEEN_KEY), scoped, loadNativeSeen());
}

export function saveSeen(map: Record<string, number>, envId = '') {
  const trimmed = trimSeenMap(map);
  const encoded = JSON.stringify(trimmed);
  try {
    localStorage.setItem(SEEN_KEY, encoded);
    if (envId) localStorage.setItem(`${SEEN_KEY}:${envId}`, encoded);
  } catch {
    // storage full or blocked: the marks last as long as the page
  }
  try {
    (globalThis as any).RemoteCliNative?.saveSeenMap?.(encoded);
  } catch {
    // optional native bridge
  }
}

export const loadPinned = () => loadMap<boolean>(PINNED_KEY);
export const savePinned = (map: Record<string, boolean>) => saveMap(PINNED_KEY, map);
