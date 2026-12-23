/**
 * Single source of truth for provider capabilities, tool catalog, and the
 * 11-state unified agent attention priority across all Remote AI surfaces.
 */

export interface ProviderCapabilitiesV2 {
  /** Can steer an in-flight turn without cancelling it. */
  steering: boolean;
  /** Accepts queued follow-ups natively while a turn is active. */
  queuedInput: boolean;
  /** Supports native conversation fork without re-injecting text summary. */
  nativeFork: boolean;
  /** Supports rolling back provider conversation state in lockstep with Git checkpoints. */
  conversationRollback: boolean;
  /** Can switch model inside a live session without restarting the process. */
  modelHotSwitch: boolean;
  /** Supports reasoning / effort tier selection. */
  effortControl: boolean;
  /** Emits structured proposed-plan cards natively. */
  planCard: boolean;
  /** Emits structured native subagent status / child tasks. */
  subagents: boolean;
  /** Supports interactive MCP Apps frames. */
  mcpApps: boolean;
  /** Exposes native subscription/rate-limit usage readings. */
  nativeUsage: boolean;
}

export type TransportFamily = 'claude' | 'codex' | 'pi' | 'acp' | 'pty';

export interface ToolCatalogEntry {
  id: string;
  label: string;
  short: string;
  mono: string;
  family: TransportFamily;
  chatFeature: string;
  color: string;
  lightBg: string;
  lightFg: string;
  darkBg: string;
  darkFg: string;
  capabilities: ProviderCapabilitiesV2;
}

const DEFAULT_PTY_CAPS: ProviderCapabilitiesV2 = {
  steering: false,
  queuedInput: false,
  nativeFork: false,
  conversationRollback: false,
  modelHotSwitch: false,
  effortControl: false,
  planCard: false,
  subagents: false,
  mcpApps: false,
  nativeUsage: false,
};

const ACP_BASE_CAPS: ProviderCapabilitiesV2 = {
  steering: false,
  queuedInput: false,
  nativeFork: false,
  conversationRollback: false,
  modelHotSwitch: true,
  effortControl: false,
  planCard: false,
  subagents: false,
  mcpApps: false,
  nativeUsage: false,
};

export const TOOL_CATALOG_V2: Readonly<Record<string, ToolCatalogEntry>> = {
  claude: {
    id: 'claude',
    label: 'Claude Code',
    short: 'Claude',
    mono: 'CC',
    family: 'claude',
    chatFeature: 'chat',
    color: '#a9441d',
    lightBg: '#fbe9e1',
    lightFg: '#a9441d',
    darkBg: '#3a2318',
    darkFg: '#f7b593',
    capabilities: {
      steering: false,
      queuedInput: true,
      nativeFork: true,
      conversationRollback: false,
      modelHotSwitch: true,
      effortControl: true,
      planCard: true,
      subagents: true,
      mcpApps: true,
      nativeUsage: true,
    },
  },
  codex: {
    id: 'codex',
    label: 'Codex',
    short: 'Codex',
    mono: 'CX',
    family: 'codex',
    chatFeature: 'chat',
    color: '#1d4fbf',
    lightBg: '#e6eefd',
    lightFg: '#1d4fbf',
    darkBg: '#17284a',
    darkFg: '#9dbbf7',
    capabilities: {
      steering: true,
      queuedInput: true,
      nativeFork: true,
      conversationRollback: true,
      modelHotSwitch: true,
      effortControl: true,
      planCard: true,
      subagents: true,
      mcpApps: true,
      nativeUsage: true,
    },
  },
  agy: {
    id: 'agy',
    label: 'Antigravity CLI',
    short: 'Agy',
    mono: 'AG',
    family: 'acp',
    chatFeature: 'chat-agy',
    color: '#5536c9',
    lightBg: '#ece8fd',
    lightFg: '#5536c9',
    darkBg: '#261d4a',
    darkFg: '#bca9f8',
    capabilities: {
      ...ACP_BASE_CAPS,
      effortControl: true,
      subagents: true,
      nativeUsage: true,
    },
  },
  gemini: {
    id: 'gemini',
    label: 'Gemini CLI',
    short: 'Gemini',
    mono: 'GM',
    family: 'acp',
    chatFeature: 'chat-gemini',
    color: '#2445c8',
    lightBg: '#e8efff',
    lightFg: '#2445c8',
    darkBg: '#1a2748',
    darkFg: '#9ab8ff',
    capabilities: { ...ACP_BASE_CAPS, nativeUsage: true },
  },
  opencode: {
    id: 'opencode',
    label: 'OpenCode',
    short: 'OpenCode',
    mono: 'OC',
    family: 'acp',
    chatFeature: 'chat-opencode',
    color: '#15803d',
    lightBg: '#e6f6ec',
    lightFg: '#15803d',
    darkBg: '#153224',
    darkFg: '#86efac',
    capabilities: { ...ACP_BASE_CAPS, nativeUsage: true },
  },
  cursor: {
    id: 'cursor',
    label: 'Cursor Agent',
    short: 'Cursor',
    mono: 'CS',
    family: 'acp',
    chatFeature: 'chat-cursor',
    color: '#6d28d9',
    lightBg: '#f1eaff',
    lightFg: '#6d28d9',
    darkBg: '#2b1f48',
    darkFg: '#d4b8ff',
    capabilities: { ...ACP_BASE_CAPS, planCard: true, nativeUsage: true },
  },
  qoder: {
    id: 'qoder',
    label: 'Qoder',
    short: 'Qoder',
    mono: 'QD',
    family: 'pty',
    chatFeature: '',
    color: '#2445c8',
    lightBg: '#eef1ff',
    lightFg: '#2445c8',
    darkBg: '#1b2548',
    darkFg: '#9dbbf7',
    capabilities: DEFAULT_PTY_CAPS,
  },
  cline: {
    id: 'cline',
    label: 'Cline',
    short: 'Cline',
    mono: 'CL',
    family: 'acp',
    chatFeature: 'chat-cline',
    color: '#7c3aed',
    lightBg: '#f3e8ff',
    lightFg: '#7c3aed',
    darkBg: '#2d1b4e',
    darkFg: '#d8b4fe',
    capabilities: { ...ACP_BASE_CAPS },
  },
  pi: {
    id: 'pi',
    label: 'Pi',
    short: 'Pi',
    mono: 'PI',
    family: 'pi',
    chatFeature: 'chat-pi',
    color: '#9a5b00',
    lightBg: '#fef3c7',
    lightFg: '#9a5b00',
    darkBg: '#3b2a10',
    darkFg: '#fcd34d',
    capabilities: {
      ...ACP_BASE_CAPS,
      steering: true,
    },
  },
  omp: {
    id: 'omp',
    label: 'OMP',
    short: 'OMP',
    mono: 'OM',
    family: 'acp',
    chatFeature: 'chat-omp',
    color: '#9a5b00',
    lightBg: '#fef3c7',
    lightFg: '#9a5b00',
    darkBg: '#3b2a10',
    darkFg: '#fcd34d',
    capabilities: { ...ACP_BASE_CAPS },
  },
  kiro: {
    id: 'kiro',
    label: 'Kiro CLI',
    short: 'Kiro',
    mono: 'KR',
    family: 'acp',
    chatFeature: 'chat-kiro',
    color: '#9333ea',
    lightBg: '#f5e8ff',
    lightFg: '#9333ea',
    darkBg: '#321c47',
    darkFg: '#e0b3ff',
    capabilities: { ...ACP_BASE_CAPS },
  },
  copilot: {
    id: 'copilot',
    label: 'Copilot CLI',
    short: 'Copilot',
    mono: 'CP',
    family: 'acp',
    chatFeature: 'chat-copilot',
    color: '#0b7a96',
    lightBg: '#e5f5f9',
    lightFg: '#0b7a96',
    darkBg: '#15303a',
    darkFg: '#8cd8eb',
    capabilities: { ...ACP_BASE_CAPS, nativeUsage: true },
  },
  shell: {
    id: 'shell',
    label: 'PowerShell 终端',
    short: 'Shell',
    mono: 'SH',
    family: 'pty',
    chatFeature: '',
    color: '#5b6270',
    lightBg: '#eef0f5',
    lightFg: '#3f4756',
    darkBg: '#2a2f3d',
    darkFg: '#c5ccd9',
    capabilities: DEFAULT_PTY_CAPS,
  },
};

/**
 * 11-state unified agent attention priority (lower rank = higher urgency).
 * Derived from Orca's agent-list-status + T3 Code's Needs-You/Working split.
 */
export type AgentAttentionState =
  | 'waiting'
  | 'blocked'
  | 'permission'
  | 'failed'
  | 'unconfirmed'
  | 'working'
  | 'monitoring'
  | 'interrupted'
  | 'unverifiable'
  | 'done'
  | 'idle';

export const AGENT_ATTENTION_PRIORITY: Readonly<Record<AgentAttentionState, number>> = {
  waiting: 0,
  blocked: 1,
  permission: 2,
  failed: 3,
  unconfirmed: 4,
  working: 5,
  monitoring: 6,
  interrupted: 7,
  unverifiable: 8,
  done: 9,
  idle: 10,
};

/** True when the state requires explicit human action and must be immune to "Mark all read". */
export function isActionTodoState(state: AgentAttentionState): boolean {
  return state === 'waiting' || state === 'blocked' || state === 'permission' || state === 'failed';
}

/** True when the state represents active execution (subject to working exit grace unless bypassed). */
export function isActiveExecutionState(state: AgentAttentionState): boolean {
  return state === 'working' || state === 'monitoring';
}

/**
 * Aggregates a parent container's (project/worktree/team) summary attention state
 * from its own state plus all collapsed children by choosing the highest urgency rank.
 */
export function rollupAttentionState(states: ReadonlyArray<AgentAttentionState>): AgentAttentionState {
  let best: AgentAttentionState = 'idle';
  let bestRank = AGENT_ATTENTION_PRIORITY.idle;
  for (const s of states) {
    const rank = AGENT_ATTENTION_PRIORITY[s] ?? AGENT_ATTENTION_PRIORITY.idle;
    if (rank < bestRank) {
      best = s;
      bestRank = rank;
    }
  }
  return best;
}

export function resolveToolEntry(tool: string): ToolCatalogEntry {
  return Object.prototype.hasOwnProperty.call(TOOL_CATALOG_V2, tool)
    ? TOOL_CATALOG_V2[tool]
    : TOOL_CATALOG_V2.shell;
}

export function supportsStructuredChat(tool: string, advertisedFeatures: ReadonlyArray<string>): boolean {
  const entry = resolveToolEntry(tool);
  if (!entry.chatFeature) return false;
  if (!advertisedFeatures.includes('chat')) return false;
  return entry.chatFeature === 'chat' || advertisedFeatures.includes(entry.chatFeature);
}
