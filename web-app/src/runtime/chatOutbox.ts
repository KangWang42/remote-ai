import { useEffect, useState } from 'preact/hooks';
import { API_BASE, ApiError, opId } from './api';
import { say, stop } from './actions';
import type { Thread } from './threads';
import type { ChatMessageItem } from './types';

export type PendingState = 'waiting' | 'paused' | 'sending' | 'sent' | 'unknown';

export class UnknownDelivery extends Error {
  constructor(readonly operation: string) {
    super('送达结果未知，请先检查对话');
  }
}

export interface PendingMessage {
  id: string;
  terminal: string;
  text: string;
  pictures: string[];
  state: PendingState;
  createdAt?: number;
  session?: string;
  tool?: string;
}

export function canSteer(t: Thread) {
  return t.runtime === 'chat' && ['codex', 'claude', 'pi'].includes(t.tool);
}

const DUPLICATE_ENQUEUE_WINDOW_MS = 1500;

function mergeItems(list: PendingMessage[]): { text: string; pictures: string[] } {
  const text = list
    .map((p) => p.text.trim())
    .filter(Boolean)
    .join('\n\n');
  const pictures = Array.from(new Set(list.flatMap((p) => p.pictures || [])));
  return { text, pictures };
}

class ChatOutbox {
  private key = '';
  private listeners = new Set<() => void>();
  private flushing = new Set<string>();
  private stopping = new Set<string>();
  private editing = new Set<string>();
  private phases = new Map<string, { state: string; seq: number }>();
  items: PendingMessage[] = [];

  constructor() {
    window.addEventListener('storage', (e) => {
      if (e.key !== this.key) return;
      // A second console can edit, pause or dispatch the same durable batch.
      const local = this.items.filter(p => p.state === 'sending' || p.state === 'sent');
      const active = new Set(local.map(p => p.id));
      this.items = [...this.readStored().filter(p => !active.has(p.id)), ...local];
      this.notify();
    });
  }

  private readStored(): PendingMessage[] {
    try {
      const stored: PendingMessage[] = JSON.parse(localStorage.getItem(this.key) || '[]');
      return stored.map(p => p.state === 'sending' ? { ...p, state: 'unknown' } : p);
    } catch { return []; }
  }

  connect(environment: string) {
    const key = `rcli-console-pending:${API_BASE}:${environment}`;
    if (this.key === key) return;
    this.key = key;
    this.items = this.readStored();
    this.phases.clear();
    try {
      const legacy = 'rcli-console-pending';
      const stored: PendingMessage[] = JSON.parse(sessionStorage.getItem(key) || sessionStorage.getItem(legacy) || '[]');
      if (stored.length) {
        const known = new Set(this.items.map(p => p.id));
        const recovered = stored.filter(p => p.terminal && !known.has(p.id)).map(p => ({
          ...p, state: p.state === 'waiting' || p.state === 'paused' ? p.state : 'unknown' as const,
        }));
        this.save([...this.items, ...recovered]);
        sessionStorage.removeItem(legacy);
      }
    } catch { /* No stored messages. */ }
    this.notify();
  }

  // Only reattach unsent drafts to the exact same tool and session. A new terminal
  // needs an explicit send: the original turn may have ended during a restart.
  restore(threads: Thread[]) {
    let changed = false;
    const next = this.items.map((p) => {
      if (p.state !== 'waiting' && p.state !== 'paused') return p;
      const current = threads.find(t => t.terminal?.id === p.terminal);
      if (current?.runtime === 'chat') return p;
      const replacement = p.session && threads.find(t => t.runtime === 'chat' && t.tool === p.tool &&
        t.session.toLowerCase() === p.session!.toLowerCase());
      if (!replacement && (!current || p.state === 'paused')) return p;
      changed = true;
      return { ...p, terminal: replacement ? replacement.terminal!.id : p.terminal, state: 'paused' as const };
    });
    if (changed) this.save(next);
  }

  observe(terminal: string, state: string, seq: number) {
    const old = this.phases.get(terminal);
    if (old && old.seq > seq) return;
    this.phases.set(terminal, { state, seq });
    if (this.hasWaiting(terminal) && (old?.state !== state || state === 'idle')) this.notify();
  }

  idle(t: Thread) {
    const term = t.terminal;
    if (!term || t.runtime !== 'chat' || term.state !== 'running' || t.needs === 'confirm') return false;
    if (this.editing.has(term.id) || this.stopping.has(term.id) || this.flushing.has(term.id)) return false;
    const live = this.phases.get(term.id);
    if (live && live.seq >= term.seq) return live.state === 'idle';
    return !t.busy && (term.phase === 'idle' || term.phase === 'done' || term.status === 'idle' && !term.phase);
  }

  edit(terminal: string) {
    this.editing.add(terminal);
    return () => { this.editing.delete(terminal); this.notify(); };
  }

  update(id: string, text: string) {
    this.save(this.items.map(p => p.id === id ? { ...p, text } : p));
  }

  isStopping(terminal: string) {
    return this.stopping.has(terminal);
  }

  async interrupt(thread: Thread, next?: 'batch' | { text: string; pictures: string[] }, group: 'waiting' | 'paused' = 'waiting') {
    const terminal = thread.terminal!.id;
    if (this.stopping.has(terminal) || this.flushing.has(terminal)) throw new Error('正在处理上一次发送，请稍候');
    this.stopping.add(terminal);
    const batch = this.items.filter(p => p.terminal === terminal && p.state === group);
    this.notify();
    try {
      try {
        await stop(thread);
      } catch (e) {
        if (!(e instanceof ApiError && e.message.includes('没有在执行'))) throw e;
      }
      if (next === 'batch') {
        await this.flush(thread, [group], new Set(batch.map(p => p.id)));
      } else {
        this.pauseWaiting(terminal);
        if (next) await this.sendNow(thread, next.text, next.pictures);
      }
    } finally {
      this.stopping.delete(terminal);
      this.notify();
    }
  }

  subscribe(listener: () => void) {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  private notify() {
    this.listeners.forEach((fn) => fn());
  }

  private save(items: PendingMessage[]) {
    const previous = this.items;
    this.items = items;
    try {
      // Only write changed items so receipts in this tab cannot restore another tab's removed drafts.
      const durable = new Map(this.readStored().map(p => [p.id, p]));
      const current = new Set(items.map(p => p.id));
      for (const p of previous) if (!current.has(p.id)) durable.delete(p.id);
      for (const p of items) {
        if (previous.includes(p)) continue;
        if (p.state === 'sent') durable.delete(p.id);
        else durable.set(p.id, p);
      }
      if (durable.size) localStorage.setItem(this.key, JSON.stringify([...durable.values()]));
      else localStorage.removeItem(this.key);
      sessionStorage.removeItem(this.key);
    } catch {
      try { sessionStorage.setItem(this.key, JSON.stringify(items)); } catch { /* In memory only. */ }
    }
    this.notify();
  }

  remove(ids: Set<string>) {
    if (this.items.some((p) => ids.has(p.id))) this.save(this.items.filter((p) => !ids.has(p.id)));
  }

  mark(ids: Set<string>, state: PendingState) {
    if (this.items.some((p) => ids.has(p.id) && p.state !== state))
      this.save(this.items.map((p) => (ids.has(p.id) ? { ...p, state } : p)));
  }

  hasWaiting(terminal: string): boolean {
    return this.items.some((p) => p.terminal === terminal && p.state === 'waiting');
  }

  /** Queues a follow-up locally while a turn runs so stacked messages can be merged and sent in one turn. */
  enqueue(thread: Thread, text: string, pictures: string[]) {
    const terminal = thread.terminal!.id;
    const now = Date.now();
    const picKey = pictures.join('\n');
    const dup = this.items.find(
      (p) =>
        p.terminal === terminal &&
        p.state === 'waiting' &&
        p.text === text &&
        p.pictures.join('\n') === picKey &&
        typeof p.createdAt === 'number' &&
        now - p.createdAt < DUPLICATE_ENQUEUE_WINDOW_MS,
    );
    if (dup) return dup.id;
    const id = opId();
    this.save([...this.items, { id, terminal, tool: thread.tool, session: thread.session, text, pictures: [...pictures], state: 'waiting', createdAt: now }]);
    return id;
  }

  /** Idempotently retries an uncertain delivery reusing its exact original operation ID. */
  async retryUnknown(thread: Thread, id: string): Promise<void> {
    const item = this.items.find((p) => p.id === id && p.state === 'unknown');
    if (!item || item.terminal !== thread.terminal?.id || thread.runtime !== 'chat') return;
    this.mark(new Set([id]), 'sending');
    try {
      await say(thread, item.text, item.pictures, id);
      if (this.items.some((p) => p.id === id)) this.mark(new Set([id]), 'sent');
    } catch (e) {
      if (!this.items.some((p) => p.id === id)) return;
      this.mark(new Set([id]), 'unknown');
      if (e instanceof ApiError && e.status < 500) throw e;
      throw new Error('重试后送达结果仍未知，请先检查对话');
    }
  }

  /** Pauses waiting messages (e.g. when user clicks Stop) so they never auto-fire before a new instruction. */
  pauseWaiting(terminal: string) {
    const ids = new Set(this.items.filter((p) => p.terminal === terminal && p.state === 'waiting').map((p) => p.id));
    if (ids.size) this.mark(ids, 'paused');
  }

  clearDrafts(terminal: string, states: Array<'waiting' | 'paused'> = ['waiting', 'paused']) {
    const allowed = new Set<PendingState>(states);
    const ids = new Set(this.items.filter((p) => p.terminal === terminal && allowed.has(p.state)).map((p) => p.id));
    if (ids.size) this.remove(ids);
  }

  /** Sends one prompt immediately to the backend chat driver. */
  async sendNow(thread: Thread, text: string, pictures: string[]) {
    const terminal = thread.terminal!.id;
    if (
      this.items.some(
        (p) =>
          p.terminal === terminal &&
          (p.state === 'sending' || p.state === 'sent') &&
          p.text === text &&
          p.pictures.join('\n') === pictures.join('\n'),
      )
    ) {
      throw new Error('这条消息仍在等待确认，请先查看发送状态');
    }
    const id = opId();
    this.save([...this.items, { id, terminal, text, pictures: [...pictures], state: 'sending', createdAt: Date.now() }]);
    try {
      await say(thread, text, pictures, id);
      if (this.items.some((p) => p.id === id)) this.mark(new Set([id]), 'sent');
    } catch (e) {
      if (!this.items.some((p) => p.id === id)) return; // The echo arrived before the HTTP result.
      if (e instanceof ApiError && e.status < 500) {
        this.remove(new Set([id]));
        throw e;
      }
      this.mark(new Set([id]), 'unknown');
      throw new UnknownDelivery(id);
    }
  }

  /** Merges all waiting (or paused) messages for a terminal into one prompt and dispatches them in a single turn. */
  async flush(thread: Thread, states: Array<'waiting' | 'paused'> = ['waiting'], selected?: Set<string>): Promise<boolean> {
    const terminal = thread.terminal?.id;
    if (!terminal || thread.runtime !== 'chat' || this.flushing.has(terminal)) return false;
    const allowed = new Set<PendingState>(states);
    const batch = this.items.filter((p) => p.terminal === terminal && allowed.has(p.state) && (!selected || selected.has(p.id)));
    if (batch.length === 0) return false;

    const merged = mergeItems(batch);
    const batchIds = new Set(batch.map((p) => p.id));
    if (!merged.text && merged.pictures.length === 0) {
      this.remove(batchIds);
      return false;
    }

    this.flushing.add(terminal);
    const id = batch[0].id;
    const withoutBatch = this.items.filter((p) => !batchIds.has(p.id));
    this.save([...withoutBatch, { id, terminal, text: merged.text, pictures: merged.pictures, state: 'sending', createdAt: Date.now() }]);
    try {
      await say(thread, merged.text, merged.pictures, id);
      if (this.items.some((p) => p.id === id)) this.mark(new Set([id]), 'sent');
      return true;
    } catch (e) {
      if (!this.items.some((p) => p.id === id)) return true; // Echo already arrived.
      if (e instanceof ApiError && e.status < 500) {
        // Restore items as paused so the user never loses stacked prompts on rejection.
        const restored = batch.map((p) => ({ ...p, id: p.id === id ? opId() : p.id, state: 'paused' as const }));
        this.save([...this.items.filter((p) => p.id !== id), ...restored]);
        throw e;
      }
      this.mark(new Set([id]), 'unknown');
      throw new Error('送达结果未知，请先检查对话');
    } finally {
      this.flushing.delete(terminal);
      if (this.hasWaiting(terminal)) this.notify();
    }
  }
}

export const chatOutbox = new ChatOutbox();

export function usePending(terminal: string, messages: ChatMessageItem[]) {
  const [, refresh] = useState(0);
  useEffect(() => chatOutbox.subscribe(() => refresh((n) => n + 1)), []);
  useEffect(() => {
    if (terminal && chatOutbox.items.length) {
      const echoed = new Set<string>();
      for (const m of messages) {
        if (m.role !== 'user') continue;
        if (m.op) echoed.add(m.op);
        if (m.ops) m.ops.forEach((op) => echoed.add(op));
      }
      if (echoed.size) chatOutbox.remove(echoed);
    }
  }, [terminal, messages]);
  return chatOutbox.items.filter((p) => p.terminal === terminal);
}
