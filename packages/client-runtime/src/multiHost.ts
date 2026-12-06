import {
  AGENT_ATTENTION_PRIORITY,
  isActionTodoState,
  isActiveExecutionState,
  rollupAttentionState,
  type AgentAttentionState,
} from '../../contracts/src/capabilities.ts';

export interface HostSummary {
  id: string;
  name: string;
  baseUrl: string;
  environmentId: string;
  online: boolean;
  enabled: boolean;
  version?: string;
  hostPubB64?: string;
  e2eeLatched?: boolean;
  error?: string;
}

export interface HostThreadSummary {
  hostId: string;
  hostName: string;
  key: string;
  title: string;
  tool: string;
  project: string;
  attention: AgentAttentionState;
  unread: boolean;
  updatedAt: number;
  preview: string;
}

/**
 * Multi-Host Registry shared across Desktop, Web, Android & iOS.
 * Aggregates attention states, action todos, and host health without letting
 * one unreachable host fail or block other connected computers.
 */
export class MultiHostRegistry {
  private hosts = new Map<string, HostSummary>();
  private threadsByHost = new Map<string, HostThreadSummary[]>();
  private listeners = new Set<() => void>();

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  }

  private emit(): void {
    for (const fn of this.listeners) fn();
  }

  upsertHost(host: HostSummary): void {
    this.hosts.set(host.id, { ...host });
    this.emit();
  }

  removeHost(hostId: string): void {
    const changed = this.hosts.delete(hostId) || this.threadsByHost.delete(hostId);
    if (changed) this.emit();
  }

  setHostThreads(hostId: string, threads: HostThreadSummary[]): void {
    this.threadsByHost.set(hostId, threads.slice());
    this.emit();
  }

  listHosts(): HostSummary[] {
    return Array.from(this.hosts.values());
  }

  /** Aggregated threads across all hosts sorted by 11-state attention urgency then recency. */
  aggregatedThreads(): HostThreadSummary[] {
    const all: HostThreadSummary[] = [];
    for (const list of this.threadsByHost.values()) all.push(...list);
    all.sort((a, b) => {
      const ra = AGENT_ATTENTION_PRIORITY[a.attention] ?? 10;
      const rb = AGENT_ATTENTION_PRIORITY[b.attention] ?? 10;
      if (ra !== rb) return ra - rb;
      return b.updatedAt - a.updatedAt;
    });
    return all;
  }

  /** Counts split cleanly into Action Todos (immune to Mark-All-Read) vs News (unread completions). */
  attentionCounts(): { todos: number; news: number; working: number; highest: AgentAttentionState } {
    const all = this.aggregatedThreads();
    let todos = 0;
    let news = 0;
    let working = 0;
    const states: AgentAttentionState[] = [];
    for (const t of all) {
      states.push(t.attention);
      if (isActionTodoState(t.attention)) todos++;
      else if (isActiveExecutionState(t.attention)) working++;
      else if (t.unread && t.attention === 'done') news++;
    }
    return { todos, news, working, highest: rollupAttentionState(states) };
  }
}

/**
 * Prevents sidebar row jumping between consecutive continuation runs:
 * keeps a thread in the Working shelf for 2000ms after leaving `working`,
 * EXCEPT when an action-todo state (waiting/blocked/permission/failed) arrives,
 * which immediately pierces the grace window so the user sees it at once.
 */
export class WorkingExitGraceTracker {
  private readonly graceMs: number;
  private lastWorkingAt = new Map<string, number>();

  constructor(graceMs = 2000) {
    this.graceMs = graceMs;
  }

  classifyShelf(threadKey: string, state: AgentAttentionState, nowMs: number): 'needs_you' | 'working' | 'other' {
    if (isActionTodoState(state)) {
      this.lastWorkingAt.delete(threadKey);
      return 'needs_you';
    }
    if (isActiveExecutionState(state)) {
      this.lastWorkingAt.set(threadKey, nowMs);
      return 'working';
    }
    const last = this.lastWorkingAt.get(threadKey);
    if (last !== undefined && nowMs - last < this.graceMs) {
      return 'working';
    }
    this.lastWorkingAt.delete(threadKey);
    return 'other';
  }
}
