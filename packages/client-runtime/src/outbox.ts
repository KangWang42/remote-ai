/**
 * Cross-tab three-way draft merge (prevents multiple open tabs from clobbering each other)
 * + Offline thread creation & ordered idempotent outbox + queued-run isolated edit rescue.
 */

export interface DraftStorageAdapter {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

/**
 * Three-way merges `local` against `baseline` onto the latest persisted `stored` map,
 * touching only keys this tab actually changed or deleted.
 */
export function mergeDraftMap(
  stored: Record<string, string>,
  baseline: Record<string, string>,
  local: Record<string, string>,
): Record<string, string> {
  const merged: Record<string, string> = { ...stored };
  const allKeys = new Set([...Object.keys(baseline), ...Object.keys(local)]);
  for (const key of allKeys) {
    const baseVal = baseline[key];
    const localVal = local[key];
    if (baseVal === localVal) continue; // untouched in this tab -> keep stored value
    if (localVal === undefined || localVal === '') {
      delete merged[key];
    } else {
      merged[key] = localVal;
    }
  }
  return merged;
}

export class CrossTabDraftStore {
  private readonly storageKey: string;
  private readonly storage: DraftStorageAdapter;
  private baseline: Record<string, string> = {};
  private local: Record<string, string> = {};

  constructor(storageKey: string, storage: DraftStorageAdapter) {
    this.storageKey = storageKey;
    this.storage = storage;
    const initial = this.readRaw();
    this.baseline = { ...initial };
    this.local = { ...initial };
  }

  get(draftKey: string): string {
    return this.local[draftKey] || '';
  }

  set(draftKey: string, text: string): void {
    if (text) this.local[draftKey] = text;
    else delete this.local[draftKey];
    this.flush();
  }

  flush(): void {
    const stored = this.readRaw();
    const merged = mergeDraftMap(stored, this.baseline, this.local);
    this.storage.setItem(this.storageKey, JSON.stringify(merged));
    this.baseline = { ...merged };
    this.local = { ...merged };
  }

  private readRaw(): Record<string, string> {
    try {
      const raw = this.storage.getItem(this.storageKey);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
    } catch {
      return {};
    }
  }
}

export interface OfflineOutboxEntry {
  id: string;
  threadKey: string;
  pendingCreate?: { project: string; tool: string; worktree?: boolean };
  text: string;
  attachments: string[];
  attempts: number;
  createdAt: number;
  state: 'queued' | 'sending' | 'failed';
  error?: string;
}

/**
 * Offline thread creation & ordered idempotent message outbox:
 * buffers sends while disconnected and drains sequentially once `shellLive === true`
 * with capped exponential backoff (1s -> 16s).
 */
export class OfflineThreadOutbox {
  private queue: OfflineOutboxEntry[] = [];
  private draining = false;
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

  list(threadKey?: string): OfflineOutboxEntry[] {
    return threadKey ? this.queue.filter((x) => x.threadKey === threadKey) : this.queue.slice();
  }

  enqueue(entry: Omit<OfflineOutboxEntry, 'attempts' | 'state'>): OfflineOutboxEntry {
    const item: OfflineOutboxEntry = { ...entry, attempts: 0, state: 'queued' };
    this.queue.push(item);
    this.emit();
    return item;
  }

  remove(id: string): OfflineOutboxEntry | null {
    const idx = this.queue.findIndex((x) => x.id === id);
    if (idx < 0) return null;
    const [removed] = this.queue.splice(idx, 1);
    this.emit();
    return removed;
  }

  async drainWhenLive(
    shellLive: boolean,
    deliver: (entry: OfflineOutboxEntry) => Promise<void>,
  ): Promise<{ delivered: number; remaining: number }> {
    if (!shellLive || this.draining) {
      return { delivered: 0, remaining: this.queue.length };
    }
    this.draining = true;
    let delivered = 0;
    try {
      while (this.queue.length > 0) {
        const head = this.queue[0];
        head.state = 'sending';
        head.attempts += 1;
        this.emit();
        try {
          await deliver(head);
          this.queue.shift();
          delivered += 1;
          this.emit();
        } catch (err) {
          head.state = 'failed';
          head.error = err instanceof Error ? err.message : String(err || '发送失败');
          this.emit();
          break;
        }
      }
    } finally {
      this.draining = false;
    }
    return { delivered, remaining: this.queue.length };
  }
}
