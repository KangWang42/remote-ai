import '../../../web/ui/tool-policy.js';
import '../../../web/ui/robot-words.js';
import type { Timing } from './timing';

export interface RouteEntry {
  kind: 'lan' | 'tailscale' | 'tunnel' | 'own' | 'public' | string;
  url: string;
  priority: number;
  label?: string;
  requires_local_auth?: boolean;
}

export interface ProjectEntry {
  name: string;
  path?: string;
  fixed?: boolean;
}

export interface CandidateEntry {
  name: string;
  path: string;
  tools?: string[];
  kinds?: string[];
}

export interface QuotaWindow {
  name: string;
  used: number;
  resets: number;
  group?: string;
}

export interface QuotaBilling {
  type: 'api' | 'credits' | string;
  balance?: string | number;
  unit?: string;
  unlimited?: boolean;
}

export interface QuotaEntry {
  tool: string;
  at: number;
  windows: QuotaWindow[];
  why?: string;
  billing?: QuotaBilling | null;
  note?: string;
  plan?: string;
}

export const autonomyLabels = { auto: '全托管', semi: '半托管', manual: '手动' } as const;
export type Autonomy = keyof typeof autonomyLabels;

export interface WorkSession { tool: string; session: string; terminal?: string }

/** A piece of work the leader gave out (docs/PROTOCOL.md, `tasks` of a team). */
export interface TeamTask {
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
  result?: string;
  said?: string;
}

export interface Team extends TeamCardEntry {
  members?: Record<string, string>;
  member_sessions?: Record<string, { id: string; tool: string }>;
  awaited?: string[];
  failed?: Record<string, string>;
  candidates?: Array<{ tool: string; summary?: string }>;
  picked?: string;
  tasks?: TeamTask[];
  log?: Array<{ at: number; who: string; text: string }>;
}

export interface TeamCardEntry {
  title?: string;
  status?: 'waiting' | 'running' | 'paused' | 'failed' | 'done';
  retry_at?: number;
  archived?: boolean;
  merged?: Array<{ id: string; title: string; state: string }>;
  leader?: WorkSession;
  former?: WorkSession[];
  id: string;
  mode: string;
  phase?: string;
  goal: string;
  dir: string;
  /** Every project of a task that spans several; `dir` is the first of them. */
  dirs?: string[];
  /** The computer chooses the projects from the goal; `dirs` is empty until it has. */
  auto_dir?: boolean;
  state: string;
  round?: number;
  rounds?: number;
  confirm?: boolean;
  note?: string;
  updated?: number;
  tools?: string[];
  roster?: Array<{ role: string; tool: string }>;
  autonomy?: Autonomy;
  task_counts?: { running: number; waiting: number; failed: number; done: number; total: number };
  waiting_question?: { task_id: string; ask_id?: string; title: string; tool: string; question: string; choices: string[] };
}

/** One task may work in this many projects. */
export const MOST_PROJECTS = 8;

interface InProjects { dir: string; dirs?: string[]; auto_dir?: boolean }

export function projectsOf(item: InProjects): string[] {
  return item.dirs?.length ? item.dirs : item.dir && !item.auto_dir ? [item.dir] : [];
}

export const AUTO_PROJECT = '自动选项目';
/** A task, or standing work, whose projects are found as it goes and that has none yet. */
export const OPEN_PROJECT = '项目待定';
/** Whether the computer finds the projects of a task by itself, and of a robot. */
export const autoProjects = (features: string[]) => features.includes('teams-auto-dir');
export const autoRobotProjects = (features: string[]) => autoProjects(features) && features.includes('robots-v2');

export const projectName = (dir: string) => dir.split(/[\\/]/).pop() || dir;

/** The project a goal belongs to, as far as its words tell: the same rules as `TaskProjects` of the computer, which also
 *  knows the folders inside the projects and has the last word. Several `dirs`: it stays open between them. */
export function findProjects(text: string, projects: string[]): { dirs: string[]; creates: boolean } {
  interface Mention { dir: string; word: string; sure: boolean; stated?: boolean }
  const bare = (name: string) => name.replace(/^(?:\d+[\s\-_.、·]+)+/, '');
  const sure: Mention[] = projects.flatMap((dir) => [dir, projectName(dir)].flatMap((name) => {
    const plain = bare(name);
    return plain === name || plain.length < 2 || COMMON_NAMES.test(plain) ? [name] : [name, plain];
  }).map((word) => ({ dir, word: word.toLowerCase(), sure: true })));
  // the Chinese part of a mixed name (GPT反代: 反代) may stand for every project that has it in its name
  const parts = projects.map(bare).flatMap((name) => (name.match(/[\u4e00-\u9fff]{2,}/g) || []).filter((part) => part !== name && !COMMON_NAMES.test(part)));
  const maybe: Mention[] = [...new Set(parts)].flatMap((word) => projects.filter((dir) => bare(dir).includes(word)).map((dir) => ({ dir, word, sure: false })));

  // the longest word takes its place in the text, so `app` is not also found in `app-server`
  let rest = text.toLowerCase();
  const found: Mention[] = [];
  for (const list of [sure, maybe]) {
    for (const word of [...new Set(list.map((m) => m.word))].sort((a, b) => b.length - a.length)) {
      if (!word.trim()) continue;
      const literal = word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const whole = (/^[a-z\d]/.test(word) ? '(^|[^a-z\\d])' : '()') + literal + (/[a-z\d]$/.test(word) ? '(?![a-z\\d])' : '');
      if (!new RegExp(whole).test(rest)) continue;
      const stated = new RegExp(`${whole}[\\s」』”"'’]*(?:这个|那个)?(?:项目|仓库|工程)`).test(rest);
      found.push(...list.filter((m) => m.word === word).map((m) => ({ ...m, stated })));
      rest = rest.replace(new RegExp(whole, 'g'), '$1\n');
    }
  }
  const named = [...new Set(found.filter((m) => m.sure || m.stated).map((m) => m.dir))];
  if (named.length === 1 && found.some((m) => m.stated)) return { dirs: named, creates: false };
  const dirs = [...new Set(found.map((m) => m.dir))];
  // Only the computer can weigh weak name fragments against local conversations and service folders.
  if (!named.length && projects.length > 1 && dirs.length === 1) return { dirs: [], creates: false };
  const creates = !dirs.length && NEW_PROJECT.test(text);
  return { dirs: dirs.length || creates || projects.length !== 1 ? dirs : projects, creates };
}
const COMMON_NAMES = new RegExp('^(?:项目|代码|源码|文档|测试|数据|工具|脚本|资料|备份|网站|网页|android|api|apps?|assets|backend|backup|bin|build|clients?|common|config|core|css|dashboard|data|dist|docs?|examples'
  + '|frontend|hooks|images|img|include|ios|js|libs?|logs?|main|node_modules|obj|out|output|packages|pages?|panel|plugins|public|relay|results|runtime|schema|scripts?|secrets|servers?|services?|shared|site|skills'
  + '|src|static|styles|target|temp|templates|tests?|themes|tmp|tools?|utils|vendor|web)$', 'i');
const NEW_PROJECT = /(?:新建|创建|新开)(?:一个|个)?[^\s，。,.；;、]{0,16}项目(?=$|[\s，。,.；;、：:]|用|来|叫|名|并|放)/;

/** What the picker says while the computer is to choose: the project it finds, those it cannot tell apart, or that one
 *  has to be chosen. The computer takes no task whose project stays open. */
export function autoProjectLabel(text: string, projects: string[]): string {
  if (!text.trim()) return AUTO_PROJECT;
  const { dirs, creates } = findProjects(text, projects);
  if (creates) return '自动 · 新建项目';
  if (dirs.length === 1) return `自动 · ${projectName(dirs[0])}`;
  return !dirs.length ? '由电脑匹配项目' : `需要选择 · ${dirs.length > 2 ? `${dirs.length} 个可能的项目` : dirs.map(projectName).join('、')}`;
}

/** The project of one piece of work, told where the whole has others beside it. */
export function taskProject(whole: InProjects, task: { dir?: string }): string[] {
  const all = projectsOf(whole);
  return task.dir && !(all.length === 1 && all[0] === task.dir) ? [task.dir] : [];
}

/** `dirs` is only sent for several projects, so a computer that knows one project is asked as before. */
export function projectFields(dirs: string[], auto = false): { dir?: string; dirs?: string[]; auto_dir?: boolean } {
  return auto ? { auto_dir: true } : { dir: dirs[0] || '', ...(dirs.length > 1 ? { dirs } : {}) };
}

export function teamAnswerFields({ task_id, ask_id }: { task_id: string; ask_id?: string }, index: number) {
  return { task: task_id, answer: String(index + 1), ...(ask_id ? { ask_id } : {}) };
}

export interface RobotRun {
  at: number;
  ended: number;
  state: 'running' | 'done' | 'quiet' | 'failed' | 'stopped' | 'skipped';
  trigger: 'time' | 'hand';
  tool: string;
  session: string;
  terminal: string;
  note: string;
  times: number;
  result?: string;
}

/** What its owner chooses of a robot beside its time. */
export type RobotDraft = Pick<RobotEntry, 'id' | 'name' | 'tool' | 'model' | 'effort' | 'dir' | 'dirs' | 'auto_dir' | 'text' | 'read' | 'quiet' | 'keep' | 'crew' | 'check' | 'failover' | 'autonomy'>;
export interface RobotExample { name: string; hint: string; text: string; quiet?: boolean; read?: boolean; crew?: boolean; precheck?: boolean }

export interface RobotEntry extends Timing {
  id: string;
  name: string;
  tool: string;
  model: string;
  effort: string;
  dir: string;
  dirs?: string[];
  auto_dir?: boolean;
  text: string;
  read: boolean;
  quiet: boolean;
  keep: boolean;
  crew: string[];
  check?: string;
  failover?: boolean;
  autonomy?: Autonomy;
  state: 'idle' | 'running' | 'confirm';
  runs: number;
  last: RobotRun | null;
}

export interface ScheduleEntry extends Timing {
  id: string;
  tool: string;
  session: string;
  title?: string;
  text: string;
  runs?: number;
  last?: { at: number; ok: boolean; note?: string } | null;
}

export interface ChainEntry {
  id: string;
  from: string;
  from_tool: string;
  from_title?: string;
  to: string;
  to_tool: string;
  to_title?: string;
  text: string;
  left: number;
  rounds: number;
  runs?: number;
  last?: { at: number; ok: boolean; note?: string } | null;
}

export interface LimitStatus {
  tool: string;
  state: 'paused' | 'waiting' | 'switching' | 'failed';
  run: string;
  resets: number;
  suggest: string;
  remaining: number;
  auto: boolean;
  target: string;
  error: string;
}

export type ToolMode = 'auto' | 'manual' | 'off';
export type ToolState = 'missing' | 'signed_out' | 'ready';
export type ToolPolicy = Record<string, { mode: ToolMode; state: ToolState }>;

declare global {
  var RemoteRobotWords: {
    states: Record<RobotRun['state'], string>;
    briefs: { name: string; autonomy: Autonomy; text: string; later?: boolean }[];
    examples: RobotExample[];
    line(run: RobotRun): string;
    title(text: string): string;
    sentence(robot: RobotDraft, often: string, label: (tool: string) => string): string;
    begin<T extends RobotDraft>(robot: T, example: RobotExample, others: string[]): T;
    chosen<T extends RobotDraft>(robot: T, tool: string): T;
  };
  var RemoteToolPolicy: {
    limitText(limit: LimitStatus, label: (tool: string) => string): string;
    modes: Record<ToolMode, string>;
    states: Record<ToolState, string>;
    visible(device: DeviceInfo | null, tool: string): boolean;
    automatic(device: DeviceInfo | null, tool: string): boolean;
    summary(device: DeviceInfo | null, tool: string): string;
    selected(device: DeviceInfo | null, tool: string): string;
  };
}
export const toolPolicy = globalThis.RemoteToolPolicy;
export const robotWords = globalThis.RemoteRobotWords;

export interface DeviceInfo {
  limit_auto?: boolean;
  /** Permission requests of conversations with full permission are answered with yes by themselves. */
  auto_approve?: boolean;
  /** Finished work is put away after this many days; 0: never by itself. */
  auto_archive?: number;
  tool_policy?: ToolPolicy;
  online: boolean;
  enabled: boolean;
  version?: string;
  newer?: string;
  environment_id?: string;
  shell?: string;
  max_mode?: string;
  workspaces: string[];
  tools: string[];
  features?: string[];
  projects?: ProjectEntry[];
  candidates?: CandidateEntry[];
  quotas?: QuotaEntry[];
  team_cards?: TeamCardEntry[];
  routes?: RouteEntry[];
}

export interface TaskLink {
  result?: string;
  note?: string;
  question?: string;
  error?: string;
  parent_tool?: string;
  parent_session?: string;
  task_id: string;
  title?: string;
  state: string;
  said?: string;
  started?: number;
  ended?: number;
}

export interface TerminalEntry {
  robot?: string;
  child?: TaskLink;
  limit?: LimitStatus;
  empty?: boolean;
  replaces?: string;
  id: string;
  tool: string;
  dir: string;
  folder: string;
  title: string;
  state: 'starting' | 'running' | 'closed' | string;
  phase?: 'starting' | 'busy' | 'confirm' | 'idle' | 'ended' | 'failed' | string;
  status?: string;
  working_mode?: 'monitoring' | 'compacting' | '' | string;
  outcome?: 'done' | 'stopped' | 'failed' | '' | string;
  stale?: boolean;
  form?: 'chat' | '' | string;
  session?: string;
  seq: number;
  created: number;
  phase_at?: number;
  seen_at?: number;
  done?: boolean;
  said?: string;
  ask?: string;
  asks?: string[];
  error?: string;
  exit_code?: number;
  model?: string;
  effort?: string;
  mode?: string;
  team?: string;
  worktree?: string;
  branch?: string;
  /** Canonical logical conversation id shared across in-place AI/model switches. */
  thread_id?: string;
  /** Ordered AI/model transitions in this logical conversation when switched in-place. */
  chain?: Array<{ tool: string; model?: string }>;
  /** A task another conversation gave out: that conversation's terminal, and the task's id. */
  parent?: string;
  task?: string;
}

export interface SessionAsk {
  risk?: string;
  risk_reason?: string;
  id: string;
  text: string;
  kind?: string;
  options?: Array<{ id: string; label: string; detail?: string }>;
}

export interface SessionOrganize {
  title?: string;
  original_title?: string;
  manual_title?: string;
  summary?: string;
  tags?: string[];
  follow_up?: boolean;
  state?: string;
  error?: string;
  model?: string;
}

export interface SessionEntry {
  robot?: string;
  child?: TaskLink;
  id: string;
  tool: string;
  dir: string;
  folder: string;
  title: string;
  organize?: SessionOrganize | null;
  updated: number;
  live: boolean;
  now?: boolean;
  status?: string;
  host?: string;
  origin?: string;
  kind?: string;
  activity?: string;
  pinned?: boolean;
  hidden?: boolean;
  can_takeover?: boolean;
  takeover_reason?: string;
  reach?: string[] | null;
  queued?: Array<{ id: string; text: string; state: 'queued' | 'sending' | 'paused'; at: number }>;
  ask?: SessionAsk | null;
  last?: string;
  team?: string;
  /** Canonical logical conversation id shared across in-place AI/model switches. */
  thread_id?: string;
  /** Ordered AI/model transitions in this logical conversation when switched in-place. */
  chain?: Array<{ tool: string; model?: string }>;
  transport?: string;
  turn?: string;
  ways?: Record<string, string> | null;
  why?: Record<string, string> | null;
}

export interface OverviewSnapshot {
  rev?: number;
  unchanged?: boolean;
  online?: boolean;
  device?: DeviceInfo;
  terminals?: TerminalEntry[];
  sessions?: SessionEntry[];
}

export interface ChatChunk {
  seq: number;
  data: string;
}

export interface ChatMessageItem {
  id: string;
  op?: string;
  ops?: string[];
  role: 'user' | 'assistant' | 'tool' | 'thought' | 'note' | 'ask' | 'error' | 'switch' | 'task' | 'relayed';
  tool?: string;
  /** role `task`: a task this conversation gave out, as its last `task` event says it stands. */
  task?: TaskCard;
  description?: string;
  text: string;
  title?: string;
  detail?: string;
  output?: string;
  status?: string;
  at?: number;
  askId?: string;
  risk?: 'high' | 'normal';
  riskReason?: string;
  command?: string;
  preview?: string;
  failureKind?: string;
  options?: Array<{ id: string; label: string; detail?: string }>;
}

export interface TaskCard {
  model?: string;
  default_model?: string;
  effort?: string;
  session?: string;
  dir?: string;
  ask_id?: string;
  choices?: string[];
  references?: string[];
  record?: { key: string; session: string; project: string; folder: string };
  result?: string;
  kind?: string;
  task_id: string;
  tool: string;
  title: string;
  state: 'running' | 'waiting' | 'completed' | 'failed' | 'cancelled' | string;
  terminal: string;
  started?: number;
  ended?: number;
  said?: string;
  error?: string;
  question?: string;
  note?: string;
  /** Its conversation is closed; or, where it should be, why it is not. */
  closed?: boolean;
  close_error?: string;
  worktree?: string;
}

export interface GitFileSummary {
  path: string;
  status: 'M' | 'A' | 'D' | 'R' | '?' | string;
  staged: boolean;
  unstaged: boolean;
  additions: number;
  deletions: number;
  binary: boolean;
}

export interface WorktreeSummary {
  id: string;
  branch: string;
  head: string;
  main: boolean;
  managed: boolean;
  locked: boolean;
}

export interface GitStatusResponse {
  is_repo: boolean;
  branch: string;
  head: string;
  ahead: number;
  behind: number;
  worktree: string;
  files: GitFileSummary[];
  worktrees: WorktreeSummary[];
}

export interface GitFileDiffResponse {
  path: string;
  diff: string;
  truncated: boolean;
  binary: boolean;
  additions: number;
  deletions: number;
}

export interface GitBranchEntry {
  name: string;
  head: string;
  updated: number;
  subject: string;
  current: boolean;
}

export interface GitCheckpointEntry {
  ref: string;
  commit: string;
  at: number;
  label: string;
}

export interface ProjectScriptEntry {
  name: string;
  command: string;
  detail: string;
  source: string;
}

export interface ToolModelOption {
  id: string;
  name?: string;
  label?: string;
  efforts?: string[];
  defaultEffort?: string;
  isDefault?: boolean;
}

export interface FileEntry {
  name: string;
  dir: boolean;
  kind?: 'dir' | 'file';
  size?: number;
  modified?: number;
  hidden?: boolean;
}

export interface FilePreviewTarget {
  dir: string;
  path: string;
  name: string;
}


export interface ToolMeta {
  id: string;
  label: string;
  short: string;
  mono: string;
  color: string;
  lightBg: string;
  lightFg: string;
  darkBg: string;
  darkFg: string;
  supportsChat: boolean;
}

/** Matches Android Kit.java & web/app.css pastel squircle identity families. */
export const TOOL_CATALOG: Record<string, ToolMeta> = {
  claude: { id: 'claude', label: 'Claude Code', short: 'Claude', mono: 'CC', color: '#a9441d', lightBg: '#fbe9e1', lightFg: '#a9441d', darkBg: '#3a2318', darkFg: '#f7b593', supportsChat: true },
  codex: { id: 'codex', label: 'Codex', short: 'Codex', mono: 'CX', color: '#1d4fbf', lightBg: '#e6eefd', lightFg: '#1d4fbf', darkBg: '#17284a', darkFg: '#9dbbf7', supportsChat: true },
  agy: { id: 'agy', label: 'Antigravity CLI', short: 'Agy', mono: 'AG', color: '#5536c9', lightBg: '#ece8fd', lightFg: '#5536c9', darkBg: '#261d4a', darkFg: '#bca9f8', supportsChat: true },
  gemini: { id: 'gemini', label: 'Gemini CLI', short: 'Gemini', mono: 'GM', color: '#2445c8', lightBg: '#e8efff', lightFg: '#2445c8', darkBg: '#1a2748', darkFg: '#9ab8ff', supportsChat: false },
  opencode: { id: 'opencode', label: 'OpenCode', short: 'OpenCode', mono: 'OC', color: '#15803d', lightBg: '#e6f6ec', lightFg: '#15803d', darkBg: '#153224', darkFg: '#86efac', supportsChat: false },
  cursor: { id: 'cursor', label: 'Cursor Agent', short: 'Cursor', mono: 'CS', color: '#6d28d9', lightBg: '#f1eaff', lightFg: '#6d28d9', darkBg: '#2b1f48', darkFg: '#d4b8ff', supportsChat: false },
  qoder: { id: 'qoder', label: 'Qoder', short: 'Qoder', mono: 'QD', color: '#2445c8', lightBg: '#eef1ff', lightFg: '#2445c8', darkBg: '#1b2548', darkFg: '#9dbbf7', supportsChat: false },
  cline: { id: 'cline', label: 'Cline', short: 'Cline', mono: 'CL', color: '#7c3aed', lightBg: '#f3e8ff', lightFg: '#7c3aed', darkBg: '#2d1b4e', darkFg: '#d8b4fe', supportsChat: false },
  pi: { id: 'pi', label: 'Pi', short: 'Pi', mono: 'PI', color: '#9a5b00', lightBg: '#fef3c7', lightFg: '#9a5b00', darkBg: '#3b2a10', darkFg: '#fcd34d', supportsChat: false },
  omp: { id: 'omp', label: 'OMP', short: 'OMP', mono: 'OM', color: '#9a5b00', lightBg: '#fef3c7', lightFg: '#9a5b00', darkBg: '#3b2a10', darkFg: '#fcd34d', supportsChat: true },
  kiro: { id: 'kiro', label: 'Kiro CLI', short: 'Kiro', mono: 'KR', color: '#9333ea', lightBg: '#f5e8ff', lightFg: '#9333ea', darkBg: '#321c47', darkFg: '#e0b3ff', supportsChat: false },
  copilot: { id: 'copilot', label: 'Copilot CLI', short: 'Copilot', mono: 'CP', color: '#0b7a96', lightBg: '#e5f5f9', lightFg: '#0b7a96', darkBg: '#15303a', darkFg: '#8cd8eb', supportsChat: false },
  shell: { id: 'shell', label: 'PowerShell 终端', short: 'Shell', mono: 'SH', color: '#5b6270', lightBg: '#eef0f5', lightFg: '#3f4756', darkBg: '#2a2f3d', darkFg: '#c5ccd9', supportsChat: false },
};

export function toolMeta(tool: string): ToolMeta {
  return TOOL_CATALOG[tool] || TOOL_CATALOG.shell;
}

export function toolLabel(tool: string): string {
  return TOOL_CATALOG[tool]?.label || tool;
}

export function toolShort(tool: string): string {
  return TOOL_CATALOG[tool]?.short || tool;
}

export function toolColor(tool: string): string {
  return TOOL_CATALOG[tool]?.color || '#5b6270';
}

export function toolBadgeStyle(tool: string): Record<string, string> {
  const m = toolMeta(tool);
  return {
    '--tb-lbg': m.lightBg,
    '--tb-lfg': m.lightFg,
    '--tb-dbg': m.darkBg,
    '--tb-dfg': m.darkFg,
  };
}
